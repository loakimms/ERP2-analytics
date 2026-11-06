"""HR-01 gate wiring: generation QA, auto approve, human example selection and the publish path."""

import unittest
from unittest.mock import patch

from db import SessionLocal

import main
import review_reply_generation_v3 as v3
import test_review_reply_generation_v3 as base
from review_reply_knowledge import AUTHORSHIP_LIKELY_HUMAN

NARROWED_REPLY = (
    "안녕하세요 고객님, 불편하셨겠어요. 가려움이 일시적인 것이 아니라고 판단되신다면 사용을 중단해 주세요. 감사합니다."
)
NORMAL_REPLY = (
    "안녕하세요 고객님, 불편하셨겠어요. 이상이 느껴지시면 즉시 사용을 중단하시고, 증상이 계속되면 전문의와 상담해 주세요."
)


class SafetyStopQualityTest(unittest.TestCase):
    def test_quality_blocks_narrowed_stop_condition(self) -> None:
        quality = v3.check_reply_quality(NARROWED_REPLY, "두피가 좀 가려웠어요", 4)
        self.assertIn("SAFETY_STOP_CONDITION_NARROWED", quality["blocking"])
        self.assertFalse(quality["ok"])

    def test_quality_keeps_normal_stop_guidance(self) -> None:
        quality = v3.check_reply_quality(NORMAL_REPLY, "두피가 좀 가려웠어요", 4)
        self.assertNotIn("SAFETY_STOP_CONDITION_NARROWED", quality["blocking"])

    def test_self_judgment_is_warning_only(self) -> None:
        quality = v3.check_reply_quality("알러지라고 판단되시면 사용을 중단하셔야 하십니다.", "좋아요", 5)
        self.assertNotIn("SAFETY_STOP_CONDITION_NARROWED", quality["blocking"])
        self.assertIn("SAFETY_STOP_SELF_JUDGMENT", quality["warnings"])

    def test_auto_approve_rejects_narrowed_reply_when_the_review_reports_a_reaction(self) -> None:
        for review in ("두피가 좀 가려웠어요", "바르고 나서 좀 불편했어요"):
            verdict = v3.evaluate_auto_approve(
                rating=5, review_text=review, draft_text=NARROWED_REPLY, draft_status="generated", prompt_version=v3.PROMPT_VERSION
            )
            self.assertFalse(verdict["eligible"], msg=review)
            self.assertIn("SAFETY_STOP_CONDITION_NARROWED", verdict["quality"]["blocking"], msg=review)

    def test_general_caution_is_held_even_without_a_reported_reaction(self) -> None:
        caution = "안녕하세요 고객님, 소중한 후기 감사합니다. 피부가 예민하시다면 사용을 중단하시고 피부 상태를 확인해 주세요. 감사합니다."
        quality = v3.check_reply_quality(caution, "향이 좋아요", 5)
        self.assertIn("SAFETY_STOP_CONDITION_NARROWED", quality["blocking"])
        self.assertNotIn("SAFETY_STOP_CONDITION_GENERAL", quality["warnings"])
        self.assertTrue(v3.stop_guidance_blocking(caution, "향이 좋아요"))
        self.assertTrue(v3.stop_guidance_blocking(caution, "따끔거려요"))
        self.assertIsNotNone(v3.rule_gate_hold(caution, "향이 좋아요", 5))
        keep_using = "안녕하세요 고객님. 가려움은 일시적인 현상이니 계속 사용하셔도 괜찮습니다."
        self.assertTrue(v3.stop_guidance_blocking(keep_using, "향이 좋아요"))

    def test_human_examples_skip_narrowed_past_replies(self) -> None:
        fake = {
            "results": [
                {"knowledge_id": "bad", "authorship": AUTHORSHIP_LIKELY_HUMAN, "past_review_text": "가려워요", "past_reply_text": NARROWED_REPLY, "policy_violations": []},
                {"knowledge_id": "ok", "authorship": AUTHORSHIP_LIKELY_HUMAN, "past_review_text": "가려워요", "past_reply_text": NORMAL_REPLY, "policy_violations": []},
            ],
            "query_analysis": {},
        }
        with patch.object(v3, "retrieve", return_value=fake):
            picked, meta = v3.select_human_examples([], review_key="rk", review_text="가려워요", product_title="헤나", rating=4)
        self.assertEqual([p["knowledge_id"] for p in picked], ["ok"])
        self.assertEqual(meta["skipped"].get("SAFETY_STOP_CONDITION_NARROWED"), 1)


class SafetyStopPublishGateDbTest(base._DbTestBase):
    def test_admin_approved_narrowed_draft_cannot_be_submitted(self) -> None:
        self._draft("d-narrow", self._review("narrow", rating=2.0, text="가려웠어요"), text=NARROWED_REPLY)
        self._draft("d-normal", self._review("normal", rating=2.0, text="가려웠어요"), text=NORMAL_REPLY)
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            narrow = main._build_review_reply_submit_context(db, draft_id="d-narrow")
            normal = main._build_review_reply_submit_context(db, draft_id="d-normal")
        self.assertFalse(bool(narrow["can_submit"]))
        self.assertIn("safety_stop_condition_narrowed", narrow["blockers"])
        self.assertTrue(bool(normal["can_submit"]))
        self.assertNotIn("safety_stop_condition_narrowed", normal["blockers"])
        self.assertIn("즉시 중단", main._describe_review_reply_submit_blocker("safety_stop_condition_narrowed"))

    def test_publish_gate_blocks_a_general_caution_even_when_no_reaction_was_reported(self) -> None:
        caution = "안녕하세요 고객님, 감사합니다. 피부가 예민할 경우에는 사용을 중단하시고 피부 상태를 확인해 주세요."
        self._draft("d-caution", self._review("caution", rating=2.0, text="향이 좋아요"), text=caution)
        self._draft("d-reacted", self._review("reacted", rating=2.0, text="따끔거려요"), text=caution)
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            general = main._build_review_reply_submit_context(db, draft_id="d-caution")
            reacted = main._build_review_reply_submit_context(db, draft_id="d-reacted")
        self.assertIn("safety_stop_condition_narrowed", general["blockers"])
        self.assertIn("safety_stop_condition_narrowed", reacted["blockers"])

    def test_bulk_stage_submit_skips_narrowed_draft(self) -> None:
        self._draft("d-stage-narrow", self._review("stage-narrow", text="가려웠어요"), text=NARROWED_REPLY)
        self._draft("d-stage-ok", self._review("stage-ok"), text=NORMAL_REPLY)
        submitted: list[str] = []

        def fake_submit(db, *, draft_row, review_row):
            submitted.append(draft_row.draft_id)
            return main.ReviewReplyDraftSubmitResponse.model_construct(ok=True)

        p1, p2, p3 = self._ready_patches()
        with p1, p2, p3, patch("main._submit_review_reply_and_sync", side_effect=fake_submit), patch(
            "main._save_review_reply_bulk_stage_job_state", return_value=None
        ), patch("main._is_review_reply_bulk_stage_cancel_requested", return_value=False):
            main._run_review_reply_bulk_stage_job(
                job_id="stage-safety",
                run_date=main._today_kst(),
                stage="submit",
                filtered_total=2,
                target_ids=["d-stage-narrow", "d-stage-ok"],
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )
        self.assertEqual(submitted, ["d-stage-ok"])

    def test_existing_reply_sync_is_not_blocked(self) -> None:
        key = self._review("synced", reply_exists_flag=True, reply_text="이미 등록된 답글")
        self._draft("d-synced", key, text=NARROWED_REPLY)
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            ctx = main._build_review_reply_submit_context(db, draft_id="d-synced")
        self.assertNotIn("safety_stop_condition_narrowed", ctx["blockers"])


if __name__ == "__main__":
    unittest.main()
