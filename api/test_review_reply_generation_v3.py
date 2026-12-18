import hashlib
import json
import unittest
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import main
import review_reply_generation_v3 as v3
from review_reply_safety_conditions import narrows_stop_condition
from review_reply_policy_qa import RULE_PURCHASE_PRESSURE_CLOSING, RULE_REPURCHASE_OVEREMPHASIS, check_reply_policy
from db import (
    AnalyticsJobRun,
    CollectionJobRun,
    CollectionTaskConfig,
    ReviewReplyDraftRevision,
    NaverReviewRaw,
    NaverReviewReplyRaw,
    ReviewReplyDraft,
    ReviewReplyFeedbackKnowledge,
    SessionLocal,
    init_db,
)
from review_reply_knowledge import (
    AUTHORSHIP_AI_CONFIRMED,
    AUTHORSHIP_HUMAN_CONFIRMED,
    AUTHORSHIP_LIKELY_AI,
    AUTHORSHIP_LIKELY_HUMAN,
    AUTHORSHIP_UNKNOWN,
)

TODAY = date(2026, 10, 11)
NOW_UTC = datetime(2026, 10, 11, 3, 0, 0)
HUMAN_STYLE_REPLY = "안녕하세요 고객님, 소중한 후기 남겨주셔서 감사합니다. 사용하시면서 불편한 점은 없으셨는지 늘 살피겠습니다."


def _gate(**overrides) -> dict:
    kwargs = dict(
        rating=5.0,
        review_text="향이 은은하고 머릿결이 부드러워졌어요.",
        review_written_at=TODAY - timedelta(days=2),
        draft_status="approved",
        prompt_version=v3.PROMPT_VERSION,
        draft_generated_at=NOW_UTC - timedelta(hours=5),
        draft_text="안녕하세요 고객님, 머릿결이 부드러워지셨다니 저희도 기쁩니다. 은은한 향까지 좋게 봐주셔서 감사합니다.",
        draft_published_at=None,
        reply_exists=False,
        today=TODAY,
        now_utc=NOW_UTC,
    )
    kwargs.update(overrides)
    return v3.evaluate_auto_post(**kwargs)


class AutoPostGateTest(unittest.TestCase):
    def test_recent_positive_v3_draft_is_auto_post_candidate(self) -> None:
        res = _gate()
        self.assertTrue(res["eligible"], msg=res)
        self.assertEqual(res["route"], v3.ROUTE_AUTO_POST_CANDIDATE)

    def test_one_to_three_stars_are_never_auto_post(self) -> None:
        for rating, route in ((1.0, v3.ROUTE_ADMIN_DIRECT), (2.0, v3.ROUTE_ADMIN_DIRECT), (3.0, v3.ROUTE_ADMIN_REVIEW), (None, v3.ROUTE_ADMIN_DIRECT)):
            res = _gate(rating=rating)
            self.assertFalse(res["eligible"], msg=rating)
            self.assertEqual(res["route"], route, msg=rating)

    def test_sensitive_reviews_are_routed_to_admin(self) -> None:
        for text in (
            "쓰고 나서 두피가 따가워요.",
            "알레르기 반응이 올라왔어요.",
            "환불 요청합니다.",
            "최악이에요 다시는 안 삽니다.",
        ):
            res = _gate(review_text=text)
            self.assertFalse(res["eligible"], msg=text)
            self.assertEqual(res["route"], v3.ROUTE_ADMIN_DIRECT, msg=text)
            self.assertIn("sensitive_review", res["reasons"], msg=text)

    def test_negated_skin_words_are_not_sensitive(self) -> None:
        for text in (
            "자극 없어요. 향도 좋아요.",
            "따가움 전혀 없고 순해요.",
            "가려움이 하나도 없어요.",
            "트러블 안 나고 좋네요.",
            "두피 자극이 없어서 재구매했어요.",
            "피부에 자극도 덜한것같아 계속 구매해요.",
            "두피자극이 적고 모발손상이 없어요.",
            "저자극 염색에 좋아요.",
            "가려움증이 없어 신기했어요.",
        ):
            self.assertEqual(v3.detect_sensitive(text), [], msg=text)

    def test_real_irritation_wording_stays_sensitive(self) -> None:
        for text in (
            "향은 좋은데 좀 자극적이에요.",
            "3일 후부터 목과 턱 부분에 가려움증 심해서 안타깝네요.",
            "얼굴에 두드러기와 빨간 반점이 생겼어요.",
            "자극이 심해요.",
        ):
            self.assertIn("skin_or_allergy", v3.detect_sensitive(text), msg=text)

    def test_old_v1_v2_drafts_are_excluded_but_review_age_is_not_limited(self) -> None:
        self.assertIn("draft_not_v3", _gate(prompt_version="review_reply_v2")["reasons"])
        self.assertIn("draft_not_v3", _gate(prompt_version="review_reply_v1")["reasons"])
        self.assertIn("draft_older_than_7d", _gate(draft_generated_at=NOW_UTC - timedelta(days=8))["reasons"])
        self.assertNotIn("review_older_than_30d", _gate(review_written_at=TODAY - timedelta(days=31))["reasons"])
        self.assertNotIn("review_older_than_30d", _gate(review_written_at=None)["reasons"])

    def test_tz_aware_generated_at_is_compared_in_utc(self) -> None:
        aware = datetime(2026, 10, 4, 4, 0, 0, tzinfo=timezone(timedelta(hours=9)))
        self.assertIn("draft_older_than_7d", _gate(draft_generated_at=aware)["reasons"])

    def test_replied_published_unapproved_and_failed_quality_are_blocked(self) -> None:
        self.assertIn("review_already_replied", _gate(reply_exists=True)["reasons"])
        self.assertIn("draft_already_published", _gate(draft_published_at=NOW_UTC)["reasons"])
        self.assertIn("draft_not_approved", _gate(draft_status="generated")["reasons"])
        res = _gate(draft_text="안녕하세요 고객님, 탈모 개선 효과를 보장합니다.")
        self.assertIn("quality_check_failed", res["reasons"])
        self.assertEqual(res["route"], v3.ROUTE_ADMIN_REVIEW)

    def test_seller_center_probe_interpretation_blocks_unknown(self) -> None:
        self.assertEqual(v3.interpret_seller_center_probe({"ok": True, "found": True, "has_comment": True})["state"], v3.SELLER_CENTER_REPLIED)
        self.assertEqual(v3.interpret_seller_center_probe({"ok": True, "found": True, "has_comment": False})["state"], v3.SELLER_CENTER_NOT_REPLIED)
        for raw in (
            {"ok": True, "found": False},
            {"ok": True, "found": False, "truncated": True},
            {"ok": False, "status": 401},
            {"ok": False, "error": "TypeError"},
            {"ok": True, "found": True, "has_comment": None},
            None,
        ):
            self.assertEqual(v3.interpret_seller_center_probe(raw)["state"], v3.SELLER_CENTER_UNKNOWN, msg=raw)

    def test_bulk_summary_reports_deleted_review_completions_separately(self) -> None:
        text = main._format_review_reply_existing_sync_summary(
            existing_reply_completed=0, existing_reply_enrichment=0, terminal_completed=8
        )
        self.assertEqual(text, "삭제·블라인드 리뷰 완료 8건")

    def test_seller_center_id_lookup_request_window(self) -> None:
        self.assertIsNone(v3.seller_center_id_lookup_request("", TODAY, TODAY))
        req = v3.seller_center_id_lookup_request("4990050103", date(2026, 6, 2), date(2026, 10, 20))
        self.assertEqual(req["reviewId"], "4990050103")
        self.assertTrue(req["fromDate"].startswith("2026-05-03"))
        self.assertTrue(req["toDate"].startswith("2026-10-20"))

    def test_seller_center_search_request_window(self) -> None:
        self.assertIsNone(v3.seller_center_search_request("", TODAY, TODAY))
        self.assertIsNone(v3.seller_center_search_request("123", None, TODAY))
        req = v3.seller_center_search_request("123", TODAY, TODAY)
        self.assertEqual(req["fromDate"], "2026-10-10T00:00:00.000+09:00")
        self.assertEqual(req["toDate"], "2026-10-11T23:59:59.999+09:00")

    def test_daily_draft_window_is_three_days(self) -> None:
        self.assertEqual(v3.daily_draft_window(TODAY), (date(2026, 10, 9), TODAY))


class ReplyQualityTest(unittest.TestCase):
    def test_orange_complaint_misread_is_blocked(self) -> None:
        review = "색이 너무 오렌지색이에요. 생각보다 밝게 나왔어요."
        bad = v3.check_reply_quality("안녕하세요 고객님, 색상이 마음에 드셨다니 정말 기쁩니다.", review, 4)
        self.assertIn("SENTIMENT_MISREAD", bad["blocking"])
        good = v3.check_reply_quality(
            "안녕하세요 고객님, 생각보다 밝은 오렌지빛으로 나와 아쉬우셨을 것 같습니다. 남겨주신 의견 잘 살펴보겠습니다.",
            review,
            4,
        )
        self.assertNotIn("SENTIMENT_MISREAD", good["blocking"])

    def test_negated_satisfaction_acknowledgement_is_not_misread(self) -> None:
        res = v3.check_reply_quality("안녕하세요 고객님, 오렌지 색상이 마음에 드시지 않으셨군요.", "너무 오렌지이긴 한데요", 4)
        self.assertNotIn("SENTIMENT_MISREAD", res["blocking"])

    def test_blaming_customer_for_skin_reaction_is_blocked(self) -> None:
        review = "이 제품 사용하고 부작용이 처음 생겼어요. 테스트 없이 바로 사용해서 속상하네요."
        self.assertIn("skin_or_allergy", v3.detect_sensitive(review))
        bad = v3.check_reply_quality("불편을 드려 죄송합니다. 다음 번에는 패치 테스트를 통해 안전하게 사용하시길 바랍니다.", review, 1)
        self.assertIn("SAFETY_BLAME", bad["blocking"])
        good = v3.check_reply_quality(
            "불편을 드려 죄송합니다. 우선 사용을 중단하시고 증상이 계속되면 전문의 상담을 받아보시길 권해드립니다.", review, 1
        )
        self.assertNotIn("SAFETY_BLAME", good["blocking"])
        self.assertNotIn("SAFETY_GUIDANCE_MISSING", good["blocking"])
        later = v3.check_reply_quality("죄송합니다. 앞으로는 꼭 테스트 후 사용하시기를 권장드립니다. 사용을 중단해 주세요.", review, 1)
        self.assertIn("SAFETY_BLAME", later["blocking"])
        missing = v3.check_reply_quality("불편을 드려 죄송합니다. 건강한 피부 상태를 되찾으시길 바랍니다.", review, 1)
        self.assertIn("SAFETY_GUIDANCE_MISSING", missing["blocking"])
        msgs = v3.build_messages(
            product_title="수자타 레드 헤나", rating=1, option_text=None, review_text=review, guide={"facts": [], "rules": []}, examples=[]
        )
        self.assertIn("[피부 이상 리뷰]", msgs[1]["content"])

    def test_non_skin_review_has_no_safety_requirement(self) -> None:
        res = v3.check_reply_quality("후기 감사합니다. 머릿결이 좋아지셨다니 기쁩니다.", "자극 없고 머릿결 좋아요", 5)
        self.assertNotIn("SAFETY_GUIDANCE_MISSING", res["blocking"])

    def test_topic_cues_for_negated_wear_and_strong_orange(self) -> None:
        self.assertEqual(v3.guide_topics_for("머릿결이 나빠지지는 않네요"), [])
        self.assertIn("color", v3.guide_topics_for("두시간씩 네시간 동안 방치한거에 비해 오렌지빛이 강해요ㅜ"))
        self.assertNotIn(
            "SENTIMENT_MISREAD", v3.check_reply_quality("마음에 드셨다니 기쁩니다.", "레드가 진하게 잘 나와서 좋아요", 5)["blocking"]
        )

    def test_dwaemnida_form_counts_as_problem(self) -> None:
        self.assertIn("gray", v3.guide_topics_for("새치커버는 전혀 안됩니다"))
        self.assertIn("SENTIMENT_MISREAD", v3.check_reply_quality("새치 커버가 마음에 드셨다니 기쁩니다.", "새치커버는 전혀 안됩니다", 2)["blocking"])

    def test_efficacy_compensation_and_glyph_are_blocked(self) -> None:
        self.assertIn("UNVERIFIED_EFFICACY", v3.check_reply_quality("탈모 개선에 도움 드릴게요.", "좋아요", 5)["blocking"])
        self.assertIn("COMPENSATION_PROMISE", v3.check_reply_quality("바로 환불해 드리겠습니다.", "별로예요", 2)["blocking"])
        self.assertIn("NON_KOREAN_GLYPH", v3.check_reply_quality("감사합니다 顾客님.", "좋아요", 5)["blocking"])

    def test_cs_closing_without_question_is_warning(self) -> None:
        res = v3.check_reply_quality("감사합니다. 궁금한 점이 있으시면 언제든 문의 주세요.", "향이 좋아요.", 5)
        self.assertIn("UNNEEDED_CS_CLOSING", res["warnings"])

    def test_summary_records_missing_examples_and_guide(self) -> None:
        q = v3.check_reply_quality("감사합니다.", "좋아요", 5)
        text = v3.summarize_generation_qa(q, guide={"facts": []}, example_meta={"picked": 0, "picked_authorship": []})
        self.assertIn("review_reply_v3_qa=PASS", text)
        self.assertIn("NO_HUMAN_EXAMPLE", text)
        self.assertIn("NO_GUIDE_PRODUCT", text)
        text2 = v3.summarize_generation_qa(
            q, guide={"products": ["레드 헤나"], "topics": ["time"], "facts": []}, example_meta={"picked": 1, "picked_authorship": ["LIKELY_HUMAN"]}
        )
        self.assertIn("NO_GUIDE_UNIT", text2)
        self.assertIn("guide_topics=time", text2)


class GuideAndExampleTest(unittest.TestCase):
    def test_guide_units_load_and_select_only_matching_products(self) -> None:
        units = v3.load_guide_units()
        self.assertTrue(units)
        guide = v3.select_guide(
            units, product_title="수자타 레드 헤나 염색약 100g", review_text="새치커버가 전혀 안 됩니다. 시간을 더 둬야 하나요?"
        )
        self.assertIn("gray", guide["topics"])
        self.assertIn("time", guide["topics"])
        self.assertTrue(guide["facts"])
        self.assertLessEqual(len(guide["facts"]), v3.MAX_GUIDE_UNITS)
        for unit in guide["facts"] + guide["rules"]:
            self.assertTrue({"레드 헤나", "브라운 헤나"} & set(unit["products"]), msg=unit["unit_key"])
        joined = "\n".join(u["text"] for u in guide["facts"])
        self.assertNotIn("호호바", joined)
        self.assertIn("시간", joined)

    def test_satisfied_review_gets_no_usage_guide(self) -> None:
        units = v3.load_guide_units()
        for text in ("색상도 맘에 들고 자극 없어요. 계속 쓰고 있어요.", "배송도 빠르고 좋아요", "아직 사용 전이라 한달 뒤 후기"):
            guide = v3.select_guide(units, product_title="수자타 레드 헤나", review_text=text)
            self.assertEqual(guide["facts"], [], msg=text)
            msgs = v3.build_messages(
                product_title="수자타 레드 헤나", rating=5, option_text=None, review_text=text, guide=guide, examples=[]
            )
            self.assertIn("사용법 안내가 필요하지 않습니다", msgs[1]["content"], msg=text)

    def test_skin_problem_selects_caution_units(self) -> None:
        guide = v3.select_guide(v3.load_guide_units(), product_title="수자타 브라운 헤나", review_text="사용 후 두피가 가렵고 따가워요")
        self.assertIn("skin", guide["topics"])
        self.assertTrue(any(u["fact_type"] == "CAUTION" for u in guide["facts"]))
        side_effect = v3.select_guide(
            v3.load_guide_units(), product_title="수자타 레드 헤나", review_text="이 제품 사용하고 부작용이 처음 생겼어요."
        )
        self.assertIn("skin", side_effect["topics"])
        self.assertNotIn("first", side_effect["topics"])

    def test_greeting_fragment_is_not_counted_as_sentence(self) -> None:
        reply = "안녕하세요, 고객님! 후기 감사합니다. 머릿결이 좋아지셨다니 기쁩니다. 향도 좋게 봐주셔서 감사합니다. 앞으로도 정성껏 만들겠습니다. 좋은 하루 되세요!"
        self.assertNotIn("TOO_LONG", v3.check_reply_quality(reply, "머릿결 좋아요", 5)["warnings"])

    def test_unknown_product_gets_no_guide_and_explicit_instruction(self) -> None:
        guide = v3.select_guide(v3.load_guide_units(), product_title="알 수 없는 상품")
        self.assertEqual(guide["facts"], [])
        msgs = v3.build_messages(
            product_title="알 수 없는 상품", rating=5, option_text=None, review_text="좋아요",
            guide=guide, examples=[],
        )
        self.assertIn("공식 가이드 항목이 없습니다", msgs[1]["content"])
        self.assertIn("(비슷한 사람 답글 사례 없음)", msgs[1]["content"])
        self.assertNotIn("재구매 환영", msgs[0]["content"] + msgs[1]["content"])

    def test_missing_guide_file_raises_explicit_error(self) -> None:
        with self.assertRaises(v3.GenerationV3Error) as cm:
            v3.load_guide_units(v3.GUIDE_PATH.with_name("missing_guide.json"))
        self.assertEqual(cm.exception.code, "guide_source_missing")

    def _result(self, kid: str, authorship: str, *, violations: list[str] | None = None) -> dict:
        return {
            "knowledge_id": kid,
            "authorship": authorship,
            "past_review_text": f"리뷰 {kid}",
            "past_reply_text": f"답글 {kid}",
            "policy_violations": violations or [],
        }

    def test_examples_prefer_confirmed_human_and_exclude_ai_and_unknown(self) -> None:
        fake = {
            "results": [
                self._result("ai", AUTHORSHIP_AI_CONFIRMED),
                self._result("likely-ai", AUTHORSHIP_LIKELY_AI),
                self._result("unknown", AUTHORSHIP_UNKNOWN),
                self._result("lh1", AUTHORSHIP_LIKELY_HUMAN),
                self._result("hc1", AUTHORSHIP_HUMAN_CONFIRMED),
                self._result("lh-bad", AUTHORSHIP_LIKELY_HUMAN, violations=[v3.RULE_PURCHASE_PRESSURE_CLOSING]),
                self._result("lh2", AUTHORSHIP_LIKELY_HUMAN),
                self._result("lh3", AUTHORSHIP_LIKELY_HUMAN),
            ],
            "query_analysis": {"product_group": "henna"},
        }
        with patch.object(v3, "retrieve", return_value=fake) as mock_retrieve:
            picked, meta = v3.select_human_examples([], review_key="rk", review_text="좋아요", product_title="헤나", rating=5)
        self.assertEqual([p["knowledge_id"] for p in picked], ["hc1", "lh1", "lh2"])
        self.assertEqual(meta["picked"], 3)
        self.assertFalse(mock_retrieve.call_args.kwargs["include_ai_reference"])
        self.assertEqual(mock_retrieve.call_args.kwargs["exclude_review_keys"], {"rk"})
        msgs = v3.build_messages(
            product_title="헤나", rating=5, option_text=None, review_text="좋아요",
            guide={"facts": [], "rules": []}, examples=picked,
        )
        self.assertIn("(사람 작성 확인)", msgs[1]["content"])
        self.assertIn("(사람 작성 추정, 말투·응대 참고용)", msgs[1]["content"])
        self.assertNotIn("리뷰 ai", msgs[1]["content"])

    def test_tone_preset_carries_strength_without_repurchase_push(self) -> None:
        text = v3.render_tone_preset({"level": 6, "name": "사용자정의", "controls": {"closing_strength": 5, "gratitude_intensity": 4}})
        self.assertIn("6단계", text)
        self.assertIn("마무리 5/5", text)
        self.assertIn("재구매 권유는 넣지 않는다", text)
        self.assertEqual(v3.render_tone_preset(None), "")


class _DbTestBase(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        self.client = TestClient(main.app)
        with SessionLocal() as db:
            db.query(AnalyticsJobRun).delete(synchronize_session=False)
            db.query(ReviewReplyFeedbackKnowledge).delete(synchronize_session=False)
            db.query(NaverReviewReplyRaw).delete(synchronize_session=False)
            db.query(ReviewReplyDraft).delete(synchronize_session=False)
            db.query(NaverReviewRaw).delete(synchronize_session=False)
            db.query(CollectionTaskConfig).filter(
                CollectionTaskConfig.task_id.in_(["reviews_collect", "review_reply_daily_draft"])
            ).delete(synchronize_session=False)
            db.commit()

    def _review(
        self,
        key: str,
        *,
        days_ago: int = 1,
        rating: float = 5.0,
        text: str = "향이 은은하고 좋아요.",
        reply_exists_flag: bool = False,
        reply_collect_status: str | None = None,
        reply_text: str | None = None,
    ) -> str:
        review_key = f"naver_review:{key}"
        with SessionLocal() as db:
            db.add(
                NaverReviewRaw(
                    review_key=review_key,
                    product_url="https://smartstore.naver.com/testmall/products/9001",
                    review_id_original=key,
                    review_written_at=main._today_kst() - timedelta(days=days_ago),
                    rating=rating,
                    review_text=text,
                    text_hash=f"hash-{key}",
                    reply_exists_flag=reply_exists_flag,
                    reply_collect_status=reply_collect_status,
                )
            )
            if reply_text:
                db.add(NaverReviewReplyRaw(review_key=review_key, reply_text=reply_text, reply_written_at=main._today_kst()))
            db.commit()
        return review_key

    def _draft(
        self,
        draft_id: str,
        review_key: str,
        *,
        status: str = "approved",
        prompt_version: str = v3.PROMPT_VERSION,
        generated_days_ago: float = 0.1,
        text: str = "안녕하세요 고객님, 은은한 향을 좋게 봐주셔서 감사합니다.",
        published: bool = False,
    ) -> None:
        with SessionLocal() as db:
            db.add(
                ReviewReplyDraft(
                    draft_id=draft_id,
                    review_key=review_key,
                    status=status,
                    draft_text=text,
                    model_name="gpt-test",
                    prompt_version=prompt_version,
                    generated_at=datetime.now(timezone.utc) - timedelta(days=generated_days_ago),
                    published_at=datetime.now(timezone.utc) if published else None,
                )
            )
            db.commit()

    def _ready_patches(self):
        return (
            patch("main._check_review_reply_commerce_api_ready", return_value={"ready": True, "reason": None}),
            patch("main._check_review_reply_bulk_browser_ready", return_value={"ready": True, "reason": None}),
            patch("main._check_review_reply_browser_ready", return_value={"ready": True, "reason": None}),
        )


class BulkSubmitGateDbTest(_DbTestBase):
    def _scan(self) -> dict:
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            return main._scan_review_reply_bulk_submit_targets(db)

    def test_legacy_approved_drafts_produce_zero_bulk_targets(self) -> None:
        for i in range(25):
            key = self._review(f"legacy-{i}", days_ago=40 + i)
            self._draft(f"legacy-draft-{i}", key, prompt_version="review_reply_v2" if i % 2 else "review_reply_v1", generated_days_ago=30)
        snapshot = self._scan()
        self.assertEqual(snapshot["eligible_count"], 0)
        self.assertEqual(snapshot["policy_excluded_count"], 25)
        self.assertIn("자동 게시 기준", snapshot["detail"])

    def test_bulk_scan_keeps_only_policy_targets(self) -> None:
        ok_key = self._review("ok")
        self._draft("d-ok", ok_key)
        self._draft("d-low", self._review("low", rating=3.0))
        self._draft("d-sensitive", self._review("sens", text="두피가 따갑고 가려워요."))
        self._draft("d-v2", self._review("v2"), prompt_version="review_reply_v2")
        self._draft("d-old", self._review("old", days_ago=45))
        self._draft("d-replied", self._review("replied", reply_exists_flag=True, reply_collect_status="pending"))
        self._draft("d-generated", self._review("gen"), status="generated")
        self._draft("d-published", self._review("pub"), published=True)
        self._draft("d-stale-draft", self._review("stale"), generated_days_ago=8)
        snapshot = self._scan()
        ids = [row.draft_id for row in snapshot["eligible_draft_rows"]]
        self.assertEqual(ids, ["d-ok", "d-old"])
        self.assertEqual(snapshot["blocker_counts"].get("sensitive_review"), 1)
        self.assertEqual(snapshot["blocker_counts"].get("review_already_replied"), 1)

    def test_admin_single_path_still_allows_low_rating_legacy_draft(self) -> None:
        key = self._review("admin-2star", rating=2.0, text="생각보다 별로였어요.", days_ago=60)
        self._draft("d-admin", key, prompt_version="review_reply_v1", generated_days_ago=60)
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            ctx = main._build_review_reply_submit_context(db, draft_id="d-admin")
            gate = main._review_reply_auto_post_gate(
                draft_row=ctx["draft_row"],
                rating=ctx["review_row"].rating,
                review_text=ctx["review_row"].review_text,
                review_written_at=ctx["review_row"].review_written_at,
                reply_exists=False,
            )
        self.assertTrue(bool(ctx["can_submit"]))
        self.assertFalse(gate["eligible"])
        self.assertEqual(gate["route"], v3.ROUTE_ADMIN_DIRECT)

    def test_published_draft_cannot_be_submitted_again(self) -> None:
        key = self._review("dup")
        self._draft("d-dup", key, published=True)
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            ctx = main._build_review_reply_submit_context(db, draft_id="d-dup")
        self.assertFalse(bool(ctx["can_submit"]))
        self.assertIn("draft_already_published", ctx["blockers"])

    def test_bulk_stage_submit_uses_admin_reviewed_drafts_without_auto_policy_gate(self) -> None:
        self._draft("d-stage-ok", self._review("stage-ok"))
        self._draft("d-stage-low", self._review("stage-low", rating=1.0, text="별로예요"))
        submitted: list[str] = []

        def fake_submit(db, *, draft_row, review_row):
            submitted.append(draft_row.draft_id)
            return main.ReviewReplyDraftSubmitResponse.model_construct(ok=True)

        p1, p2, p3 = self._ready_patches()
        run_date = main._today_kst()
        with p1, p2, p3, patch("main._submit_review_reply_and_sync", side_effect=fake_submit), patch(
            "main._save_review_reply_bulk_stage_job_state", return_value=None
        ), patch("main._is_review_reply_bulk_stage_cancel_requested", return_value=False):
            main._run_review_reply_bulk_stage_job(
                job_id="stage-test",
                run_date=run_date,
                stage="submit",
                filtered_total=2,
                target_ids=["d-stage-ok", "d-stage-low"],
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )
        self.assertEqual(submitted, ["d-stage-ok", "d-stage-low"])

    def test_bulk_stage_submit_finishes_failed_when_all_targets_fail(self) -> None:
        self._draft("d-stage-fail-1", self._review("stage-fail-1"))
        self._draft("d-stage-fail-2", self._review("stage-fail-2"))

        def fake_submit(db, *, draft_row, review_row):
            raise RuntimeError("cdp_playwright_connect_failed")

        p1, p2, p3 = self._ready_patches()
        run_date = main._today_kst()
        with p1, p2, p3, patch("main._submit_review_reply_and_sync", side_effect=fake_submit), patch(
            "main._is_review_reply_bulk_stage_cancel_requested", return_value=False
        ):
            main._run_review_reply_bulk_stage_job(
                job_id="stage-fail-test",
                run_date=run_date,
                stage="submit",
                filtered_total=2,
                target_ids=["d-stage-fail-1", "d-stage-fail-2"],
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )

        with SessionLocal() as db:
            row = (
                db.query(AnalyticsJobRun)
                .filter(AnalyticsJobRun.job_name == "review-reply-bulk-stage:stage-fail-test")
                .one()
            )
            detail = json.loads(row.detail or "{}")
        self.assertEqual(row.status, "FAILED")
        self.assertIsNotNone(row.finished_at)
        self.assertEqual(detail["processed"], 2)
        self.assertEqual(detail["failed"], 2)
        self.assertIn("cdp_playwright_connect_failed", detail["detail"])

    def test_seller_center_search_uses_new_react_layout_first(self) -> None:
        # 2026-12-17: the review page moved to React (/contents/review/search) without vm.searchForm.
        class FakePage:
            def __init__(self, results):
                self.results = list(results)
                self.scripts: list[str] = []

            def evaluate(self, script, arg=None):
                self.scripts.append(script)
                return self.results.pop(0)

            def wait_for_timeout(self, _ms):
                pass

        page = FakePage([{"layout": "new", "ok": True}])
        self.assertTrue(main._seller_center_search_review_id(page, "5129910731"))
        self.assertEqual(page.scripts, [main.SELLER_CENTER_NEW_LAYOUT_SEARCH_JS])

        page = FakePage([{"layout": "new", "ok": False, "reason": "keyword_type_not_review_id"}])
        self.assertFalse(main._seller_center_search_review_id(page, "5129910731"))
        self.assertEqual(len(page.scripts), 1)

        # old Angular layout: falls back to the archived vm.searchForm path (reset + search)
        page = FakePage([{"layout": "old"}, False, True])
        self.assertTrue(main._seller_center_search_review_id(page, "5129910731"))
        self.assertEqual(len(page.scripts), 3)
        self.assertIn('vm.searchForm', page.scripts[2])

    def test_submit_result_falls_back_to_seller_center_api_when_no_popup(self) -> None:
        not_detected = {"state": "error", "reason": "reply_submit_confirmation_not_detected", "detail": "x"}
        row = object()

        with patch("main._wait_for_review_reply_submit_confirmation", return_value={"state": "success", "detail": "ok"}), patch(
            "main._seller_center_review_comment_state"
        ) as api_mock:
            self.assertEqual(main._await_review_reply_submit_result(None, row)["state"], "success")
            api_mock.assert_not_called()

        with patch("main._wait_for_review_reply_submit_confirmation", return_value=not_detected), patch(
            "main._seller_center_review_comment_state", return_value={"state": v3.SELLER_CENTER_REPLIED}
        ):
            result = main._await_review_reply_submit_result(None, row)
        self.assertEqual(result["state"], "success")
        self.assertEqual(result["verified_by"], "seller_center_api")

        with patch("main._wait_for_review_reply_submit_confirmation", return_value=not_detected) as wait_mock, patch(
            "main._seller_center_review_comment_state", return_value={"state": v3.SELLER_CENTER_NOT_REPLIED}
        ) as api_mock:
            result = main._await_review_reply_submit_result(None, row)
        self.assertEqual(result["reason"], "reply_submit_confirmation_not_detected")
        self.assertEqual(wait_mock.call_count, 2)
        self.assertEqual(api_mock.call_count, 2)

    def test_bulk_stage_submit_stops_on_first_missing_review_page(self) -> None:
        # 2026-12-17: without an open seller-center review tab, NAS failed 1237 targets one by one.
        for idx in range(3):
            self._draft(f"d-stage-nopage-{idx}", self._review(f"stage-nopage-{idx}"))
        calls: list[str] = []

        def fake_submit(db, *, draft_row, review_row):
            calls.append(draft_row.draft_id)
            raise RuntimeError("Playwright worker task failed: 503: seller_review_page_not_open")

        p1, p2, p3 = self._ready_patches()
        run_date = main._today_kst()
        with p1, p2, p3, patch("main._submit_review_reply_and_sync", side_effect=fake_submit), patch(
            "main._is_review_reply_bulk_stage_cancel_requested", return_value=False
        ):
            main._run_review_reply_bulk_stage_job(
                job_id="stage-nopage-test",
                run_date=run_date,
                stage="submit",
                filtered_total=3,
                target_ids=[f"d-stage-nopage-{idx}" for idx in range(3)],
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )

        with SessionLocal() as db:
            row = (
                db.query(AnalyticsJobRun)
                .filter(AnalyticsJobRun.job_name == "review-reply-bulk-stage:stage-nopage-test")
                .one()
            )
            detail = json.loads(row.detail or "{}")
            statuses = {
                one.draft_id: one.status
                for one in db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id.like("d-stage-nopage-%")).all()
            }
        self.assertEqual(len(calls), 1)
        self.assertEqual(row.status, "FAILED")
        self.assertIsNotNone(row.finished_at)
        self.assertEqual(detail["processed"], 1)
        self.assertEqual(detail["failed"], 1)
        self.assertEqual(detail["pending_targets"], 2)
        self.assertIn("리뷰 관리 화면", detail["detail"])
        self.assertIn("남은 2건은 시도하지 않았습니다", detail["detail"])
        self.assertEqual(set(statuses.values()), {"approved"})

    def test_bulk_stage_submit_reports_why_a_draft_was_not_posted(self) -> None:
        # 2026-12-17: NAS showed "완료" with skipped 1 and no reason for a draft blocked by the mandatory safety check.
        self._draft("d-stage-skipwhy", self._review("stage-skipwhy"))
        blocked_ctx = {"can_submit": False, "blockers": ["mandatory_safety_blocked", "browser_host_cdp_not_enabled"]}
        run_date = main._today_kst()
        with patch("main._build_review_reply_submit_context", return_value=blocked_ctx), patch(
            "main._submit_review_reply_and_sync"
        ) as submit_mock, patch("main._is_review_reply_bulk_stage_cancel_requested", return_value=False):
            main._run_review_reply_bulk_stage_job(
                job_id="stage-skipwhy-test",
                run_date=run_date,
                stage="submit",
                filtered_total=1,
                target_ids=["d-stage-skipwhy"],
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )

        with SessionLocal() as db:
            row = (
                db.query(AnalyticsJobRun)
                .filter(AnalyticsJobRun.job_name == "review-reply-bulk-stage:stage-skipwhy-test")
                .one()
            )
            detail = json.loads(row.detail or "{}")
        submit_mock.assert_not_called()
        self.assertEqual(detail["skipped"], 1)
        self.assertIn("게시하지 않은 건: 필수 안전 검사 미통과", detail["detail"])
        self.assertIn("1건", detail["detail"])
        self.assertEqual(main._review_reply_submit_skip_reason(["browser_host_cdp_not_enabled", "review_already_replied"]),
                         main._describe_review_reply_submit_blocker("review_already_replied"))

    def test_seller_center_ready_reports_login_page_and_keeps_worker_error_text(self) -> None:
        # 2026-12-18: NAS showed "(사유: RuntimeError)" while the collector Chrome only had the commerce login page.
        class FakePage:
            def __init__(self, url):
                self.url = url

        class FakeCtx:
            pages = [FakePage("https://ads.naver.com/manage"), FakePage("https://accounts.commerce.naver.com/login?url=x")]

        with patch("main._playwright_enabled", return_value=True), patch("main._use_host_chrome", return_value=True), patch(
            "main._pw_in_worker_thread", return_value=True
        ), patch("main._ensure_pw_context", return_value=FakeCtx()), patch("main._pw_runtime_mode", return_value="host_cdp"):
            out = main._review_reply_seller_center_ready()
        self.assertEqual(out, {"ready": False, "reason": "seller_center_login_required"})
        self.assertIn("로그인이 필요합니다", main._review_reply_seller_center_not_ready_detail("승인 답글 자동 게시", out["reason"]))

        with patch("main._playwright_enabled", return_value=True), patch("main._use_host_chrome", return_value=True), patch(
            "main._run_in_pw_worker",
            side_effect=RuntimeError("Playwright worker task failed: 503: seller_review_page_not_open"),
        ):
            out = main._review_reply_seller_center_ready()
        self.assertEqual(out["reason"], "seller_review_page_not_open")

        with patch("main._run_in_pw_worker", side_effect=RuntimeError("Playwright worker task failed: boom")):
            out = main._review_reply_seller_center_ready()
        self.assertEqual(out["reason"], "RuntimeError: Playwright worker task failed: boom")

    def test_seller_center_ready_opens_review_page_when_none_is_open(self) -> None:
        # 2026-12-18 owner request: auto post opens the review management page itself, as review collection does.
        class FakePage:
            def __init__(self, url):
                self.url = url

        class FakeCtx:
            def __init__(self):
                self.pages = [FakePage("https://ads.naver.com/manage")]

        def _go_review(page):
            page.url = "https://sell.smartstore.naver.com/#/review/search"

        def _go_login(page):
            page.url = "https://accounts.commerce.naver.com/login?url=x"

        for ensure, expected in ((_go_review, {"ready": True, "reason": "ok", "opened_review_page": True}),
                                 (_go_login, {"ready": False, "reason": "seller_center_login_required"})):
            ctx = FakeCtx()

            def _new_page(c, ctx=ctx):
                page = FakePage("about:blank")
                c.pages.append(page)
                return page

            with patch("main._playwright_enabled", return_value=True), patch("main._use_host_chrome", return_value=True), patch(
                "main._pw_in_worker_thread", return_value=True
            ), patch("main._ensure_pw_context", return_value=ctx), patch("main._pw_runtime_mode", return_value="host_cdp"), patch(
                "main._pw_new_page", side_effect=_new_page
            ) as new_page, patch("main._ensure_smartstore_review_management_page", side_effect=ensure):
                out = main._review_reply_seller_center_ready()
            self.assertEqual(out, expected)
            self.assertEqual(new_page.call_count, 1)

        ctx = FakeCtx()
        ctx.pages.append(FakePage("https://sell.smartstore.naver.com/#/review/search"))
        with patch("main._playwright_enabled", return_value=True), patch("main._use_host_chrome", return_value=True), patch(
            "main._pw_in_worker_thread", return_value=True
        ), patch("main._ensure_pw_context", return_value=ctx), patch("main._pw_runtime_mode", return_value="host_cdp"), patch(
            "main._pw_new_page"
        ) as new_page, patch("main._ensure_smartstore_review_management_page"):
            out = main._review_reply_seller_center_ready()
        self.assertEqual(out["ready"], True)
        new_page.assert_not_called()

    def test_bulk_stage_submit_start_refuses_without_review_page(self) -> None:
        self._draft("d-stage-start-nopage", self._review("stage-start-nopage"))
        client = TestClient(main.app)
        with patch("main.require_role_level", return_value=["superadmin"]), patch(
            "main._check_review_reply_commerce_api_ready", return_value={"ready": True, "reason": None}
        ), patch(
            "main._check_review_reply_bulk_browser_ready", return_value={"ready": True, "reason": None}
        ), patch(
            "main._review_reply_bulk_stage_cdp_preflight", return_value={"ok": True}
        ), patch(
            "main._review_reply_seller_center_ready",
            return_value={"ready": False, "reason": "seller_review_page_not_open"},
        ), patch("main._run_review_reply_bulk_stage_job", return_value=None) as run_mock:
            resp = client.post("/reviews/reply-bulk-stage/start", json={"stage": "submit", "status_filter": "all"})

        self.assertEqual(resp.status_code, 200, msg=resp.text)
        body = resp.json()
        self.assertFalse(body["scheduled"])
        self.assertEqual(body["status"], "FAILED")
        self.assertIn("시작하지 않았습니다", body["detail"])
        self.assertIn("리뷰 관리 화면", body["detail"])
        run_mock.assert_not_called()
        # 2026-12-18: the refusal is kept as a finished job so the reason survives a screen refresh.
        with patch("main.require_role_level", return_value=["superadmin"]):
            status = client.get("/reviews/reply-bulk-stage/status")
        self.assertEqual(status.status_code, 200, msg=status.text)
        self.assertEqual(status.json()["status"], "FAILED")
        self.assertIn("리뷰 관리 화면", status.json()["detail"])

    def test_bulk_stage_cdp_preflight_reports_playwright_timeout(self) -> None:
        class FakeResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self, _size):
                return b"{}"

        class FakePlaywright:
            def __enter__(self):
                raise TimeoutError("connect_over_cdp_timeout")

            def __exit__(self, exc_type, exc, tb):
                return False

        with patch("main.urllib.request.urlopen", return_value=FakeResponse()), patch(
            "main.sync_playwright", return_value=FakePlaywright()
        ):
            result = main._review_reply_bulk_stage_cdp_preflight("http://192.168.0.28:9223")

        self.assertFalse(result["ok"])
        self.assertEqual(result["url"], "http://192.168.0.28:9223")
        self.assertTrue(str(result["reason"]).startswith("cdp_playwright_connect_failed:"))

    def test_cdp_close_unresponsive_pages_closes_only_hung_pages(self) -> None:
        # 2026-12-17: a hung seller-center tab made connect_over_cdp time out on NAS auto-post.
        class FakeResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self, *_args):
                return json.dumps(
                    {"webSocketDebuggerUrl": "ws://127.0.0.1:9223/devtools/browser/abc"}
                ).encode("utf-8")

        targets = [
            {"targetId": "ok", "type": "page", "url": "https://ok.example/"},
            {"targetId": "hung", "type": "page", "url": "https://sell.smartstore.naver.com/contents/review/search"},
            {"targetId": "dialog", "type": "page", "url": "https://dialog.example/"},
            {"targetId": "sw", "type": "service_worker", "url": "chrome-extension://x/bg.js"},
        ]
        closed_ids: list[str] = []
        seen_urls: list[str] = []

        class FakeWs:
            def __init__(self):
                self.queue: list[str] = []

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def send(self, raw):
                msg = json.loads(raw)
                mid, method, params, sid = msg["id"], msg["method"], msg.get("params") or {}, msg.get("sessionId")
                if method == "Target.getTargets":
                    self.queue.append(json.dumps({"id": mid, "result": {"targetInfos": targets}}))
                elif method == "Target.attachToTarget":
                    self.queue.append(json.dumps({"id": mid, "result": {"sessionId": "s-" + params["targetId"]}}))
                elif method == "Runtime.evaluate":
                    if sid == "s-ok":
                        self.queue.append(json.dumps({"id": mid, "result": {"result": {"value": 1}}}))
                elif method == "Page.enable":
                    if sid == "s-dialog":
                        self.queue.append(
                            json.dumps({"method": "Page.javascriptDialogOpening", "sessionId": sid, "params": {}})
                        )
                        self.queue.append(json.dumps({"id": mid, "result": {}}))
                elif method == "Target.closeTarget":
                    closed_ids.append(params["targetId"])
                    self.queue.append(json.dumps({"id": mid, "result": {"success": True}}))
                else:
                    self.queue.append(json.dumps({"id": mid, "result": {}}))

            def recv(self, timeout=None):
                if self.queue:
                    return self.queue.pop(0)
                raise TimeoutError()

        def fake_connect(url, **_kwargs):
            seen_urls.append(url)
            return FakeWs()

        with patch("main.urllib.request.urlopen", return_value=FakeResponse()), patch(
            "websockets.sync.client.connect", side_effect=fake_connect
        ):
            result = main._cdp_close_unresponsive_pages(
                "http://192.168.0.28:9223/json/version", probe_timeout_sec=0.05
            )

        self.assertIsNone(result["error"])
        self.assertEqual(result["checked"], 3)
        self.assertEqual(closed_ids, ["hung"])
        self.assertEqual([x["target_id"] for x in result["closed"]], ["hung"])
        self.assertEqual([x["target_id"] for x in result["kept_dialog"]], ["dialog"])
        self.assertTrue(seen_urls[0].startswith("ws://192.168.0.28:9223/"))

    def test_bulk_stage_cdp_preflight_cleans_hung_pages_before_connect(self) -> None:
        class FakeResponse:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self, *_args):
                return b"{}"

        order: list[str] = []

        class FakeBrowser:
            contexts: list = []

            def close(self):
                pass

        class FakeChromium:
            def connect_over_cdp(self, url, timeout=None):
                order.append("connect")
                return FakeBrowser()

        class FakePw:
            chromium = FakeChromium()

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        def fake_cleanup(url, **_kwargs):
            order.append("cleanup")
            return {"checked": 2, "closed": [{"target_id": "hung", "url": "x"}], "kept_dialog": [], "error": None}

        with patch("main.urllib.request.urlopen", return_value=FakeResponse()), patch(
            "main.sync_playwright", return_value=FakePw()
        ), patch("main._cdp_close_unresponsive_pages", side_effect=fake_cleanup):
            result = main._review_reply_bulk_stage_cdp_preflight("http://192.168.0.28:9223")

        self.assertTrue(result["ok"])
        self.assertEqual(order, ["cleanup", "connect"])
        self.assertEqual(result["closed_unresponsive_pages"], 1)

    def test_bulk_stage_ai_review_records_verdict_without_status_change(self) -> None:
        key = self._review("stage-ai")
        self._draft("d-stage-ai", key, status="generated")

        def fake_review_many(db, items):
            return {
                str(item["draft_id"]): {
                    "verdict": v3.AI_REVIEW_PASS,
                    "codes": [],
                    "reason": "문제 없음",
                    "model": "gpt-5.5-test",
                }
                for item in items
            }

        with patch("main._review_reply_ai_review_many", side_effect=fake_review_many), patch(
            "main._save_review_reply_bulk_stage_job_state", return_value=None
        ), patch("main._is_review_reply_bulk_stage_cancel_requested", return_value=False):
            main._run_review_reply_bulk_stage_job(
                job_id="stage-ai-test",
                run_date=main._today_kst(),
                stage="ai_review",
                filtered_total=1,
                target_ids=["d-stage-ai"],
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )

        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "d-stage-ai").one()
            rev = (
                db.query(ReviewReplyDraftRevision)
                .filter(ReviewReplyDraftRevision.draft_id == "d-stage-ai")
                .filter(ReviewReplyDraftRevision.stage == v3.AI_REVIEW_STAGE)
                .one_or_none()
            )
            self.assertEqual(row.status, "generated")
            self.assertIsNotNone(rev)
            self.assertTrue(str(rev.source).startswith("ai_review_v1:PASS:"))

    def test_bulk_stage_ai_review_runs_batches_in_parallel(self) -> None:
        import threading
        import time as _time

        ids = []
        for i in range(20):
            key = self._review(f"stage-par-{i}")
            self._draft(f"d-stage-par-{i}", key, status="generated")
            ids.append(f"d-stage-par-{i}")
        active = {"now": 0, "max": 0}
        lock = threading.Lock()

        def fake_review_many(db, items):
            with lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            _time.sleep(0.3)
            with lock:
                active["now"] -= 1
            return {str(it["draft_id"]): {"verdict": v3.AI_REVIEW_PASS, "codes": [], "reason": "ok", "model": "t"} for it in items}

        saved: list[dict] = []
        with patch("main._review_reply_ai_review_many", side_effect=fake_review_many), patch(
            "main._save_review_reply_bulk_stage_job_state", side_effect=lambda **kw: saved.append(kw)
        ), patch("main._is_review_reply_bulk_stage_cancel_requested", return_value=False), patch(
            "main.REVIEW_REPLY_AI_REVIEW_BATCH_SIZE", 8
        ), patch("main.REVIEW_REPLY_AI_REVIEW_WORKERS", 3):
            main._run_review_reply_bulk_stage_job(
                job_id="stage-par", run_date=main._today_kst(), stage="ai_review", filtered_total=20, target_ids=ids,
                product_url=None, model=None, style_level=3, style_controls=None, max_pages=1,
            )
        self.assertGreater(active["max"], 1)
        self.assertIn("첫 묶음", saved[0]["detail"])
        final = saved[-1]
        self.assertEqual((final["processed"], final["succeeded"]), (20, 20))
        with SessionLocal() as db:
            n = (
                db.query(ReviewReplyDraftRevision)
                .filter(ReviewReplyDraftRevision.draft_id.in_(ids), ReviewReplyDraftRevision.stage == v3.AI_REVIEW_STAGE)
                .count()
            )
        self.assertEqual(n, 20)

    def _run_bulk_generate(self, keys: list[str], corpus_patch):
        seen: list = []

        def fake_generate(db, *, review_row, knowledge_items=None, **kwargs):
            seen.append(knowledge_items)
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main.REVIEW_REPLY_BULK_GENERATE_WORKERS", 1), corpus_patch as load, patch(
            "main._generate_review_reply_draft_for_row", side_effect=fake_generate
        ), patch("main._save_review_reply_bulk_stage_job_state", return_value=None), patch(
            "main._is_review_reply_bulk_stage_cancel_requested", return_value=False
        ), patch("builtins.print") as mock_print:
            main._run_review_reply_bulk_stage_job(
                job_id="stage-gen-test",
                run_date=main._today_kst(),
                stage="generate",
                filtered_total=len(keys),
                target_ids=keys,
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )
        logged = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
        return seen, [m for m in logged if "knowledge corpus preload failed" in m], load.call_count

    def test_bulk_stage_generate_loads_knowledge_corpus_once(self) -> None:
        keys = [self._review("stage-gen-1"), self._review("stage-gen-2"), self._review("stage-gen-3")]
        items = [{"knowledge_id": "k1"}]
        seen, preload_logs, load_calls = self._run_bulk_generate(
            keys, patch("main._load_review_reply_knowledge_corpus", return_value={"items": items})
        )
        self.assertEqual(load_calls, 1)
        self.assertEqual(seen, [items, items, items])
        self.assertEqual(preload_logs, [])

    def test_bulk_stage_generate_corpus_failure_falls_back_per_review(self) -> None:
        keys = [self._review("stage-fb-1"), self._review("stage-fb-2")]
        seen, preload_logs, load_calls = self._run_bulk_generate(
            keys, patch("main._load_review_reply_knowledge_corpus", side_effect=RuntimeError("secret-detail"))
        )
        self.assertEqual(load_calls, 1)
        self.assertEqual(seen, [None, None])
        self.assertEqual(len(preload_logs), 1)
        self.assertIn("RuntimeError", preload_logs[0])
        self.assertNotIn("secret-detail", preload_logs[0])


class FakeSubmitPage:
    def __init__(self, probe_result=None, raise_on_probe: bool = False, lookup_result=None):
        self.probe_result = probe_result
        self.raise_on_probe = raise_on_probe
        self.lookup_result = lookup_result
        self.eval_scripts: list[str] = []

    def bring_to_front(self):
        return None

    def wait_for_timeout(self, _ms):
        return None

    def evaluate(self, script, _payload=None):
        self.eval_scripts.append(script)
        if script == v3.SELLER_CENTER_SEARCH_JS:
            if self.raise_on_probe:
                raise RuntimeError("probe failed")
            return self.probe_result
        if script == v3.SELLER_CENTER_ID_LOOKUP_JS:
            return self.lookup_result
        raise AssertionError("submit flow must not reach the reply editor")


class SellerCenterPrecheckTest(_DbTestBase):
    def _submit(self, page: FakeSubmitPage, key_suffix: str = "0"):
        key = self._review(f"precheck-{key_suffix}")
        with SessionLocal() as db:
            review_row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == key).one()
        with patch("main._playwright_enabled", return_value=True), patch("main._use_host_chrome", return_value=True), patch(
            "main._pw_in_worker_thread", return_value=True
        ), patch("main._ensure_pw_context", return_value=object()), patch("main._pw_runtime_mode", return_value="host_cdp"), patch(
            "main._require_existing_seller_review_page", return_value=page
        ), patch("main._ensure_smartstore_review_management_page", return_value=None), patch(
            "main._open_seller_center_review_detail_modal", return_value=True
        ) as modal:
            try:
                return main._submit_review_reply_via_browser(review_row, "초안 본문"), modal
            except HTTPException as exc:
                return exc, modal

    def test_existing_seller_center_reply_returns_sync_without_posting(self) -> None:
        with patch("main._collect_smartstore_admin_reply_candidates_resilient", return_value=([], set())):
            result, modal = self._submit(FakeSubmitPage({"ok": True, "found": True, "has_comment": True, "pages": 1}))
        self.assertIsInstance(result, dict)
        self.assertTrue(result["already_replied"])
        modal.assert_not_called()

    def test_unknown_seller_center_state_blocks_posting(self) -> None:
        for idx, page in enumerate((
            FakeSubmitPage({"ok": False, "status": 401}),
            FakeSubmitPage({"ok": True, "found": False, "truncated": True}),
            FakeSubmitPage(raise_on_probe=True),
        )):
            result, modal = self._submit(page, key_suffix=str(idx))
            self.assertIsInstance(result, HTTPException)
            self.assertEqual(result.status_code, 409)
            self.assertIn("seller_center_reply_check_failed", str(result.detail))
            modal.assert_not_called()
            self.assertIsNone(main._classify_review_reply_terminal_failure(result))

    def _submit_missing_from_search(self, key_suffix: str, lookup_result, modal_opened: bool = False):
        key = self._review(f"precheck-missing-{key_suffix}")
        with SessionLocal() as db:
            review_row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == key).one()
        page = FakeSubmitPage({"ok": True, "found": False, "pages": 1}, lookup_result=lookup_result)
        with patch("main._playwright_enabled", return_value=True), patch("main._use_host_chrome", return_value=True), patch(
            "main._pw_in_worker_thread", return_value=True
        ), patch("main._ensure_pw_context", return_value=object()), patch("main._pw_runtime_mode", return_value="host_cdp"), patch(
            "main._require_existing_seller_review_page", return_value=page
        ), patch("main._ensure_smartstore_review_management_page", return_value=None), patch(
            "main._open_seller_center_review_detail_modal", return_value=modal_opened
        ) as modal, patch("main._collect_smartstore_admin_reply_candidates_resilient", return_value=([], set())):
            try:
                return main._submit_review_reply_via_browser(review_row, "초안 본문"), modal, page
            except HTTPException as exc:
                return exc, modal, page

    def test_review_missing_from_id_lookup_completes_as_deleted_without_modal(self) -> None:
        result, modal, page = self._submit_missing_from_search("gone", {"ok": True, "found": False, "status": 200})
        self.assertIsInstance(result, HTTPException)
        self.assertEqual(result.status_code, 404)
        self.assertEqual(result.detail, "seller_review_not_found")
        self.assertEqual(main._classify_review_reply_terminal_failure(result), "seller_review_deleted")
        self.assertIn(v3.SELLER_CENTER_ID_LOOKUP_JS, page.eval_scripts)
        modal.assert_not_called()

    def test_existing_review_with_unopened_modal_is_not_marked_deleted(self) -> None:
        result, modal, _page = self._submit_missing_from_search(
            "alive", {"ok": True, "found": True, "has_comment": False, "status": 200}, modal_opened=False
        )
        self.assertIsInstance(result, HTTPException)
        self.assertEqual(result.status_code, 409)
        self.assertEqual(result.detail, "seller_review_detail_modal_not_opened")
        self.assertIsNone(main._classify_review_reply_terminal_failure(result))
        modal.assert_called_once()

    def test_id_lookup_failure_or_existing_reply_never_marks_deleted(self) -> None:
        failed, modal, _page = self._submit_missing_from_search("lookup-401", {"ok": False, "status": 401})
        self.assertIsInstance(failed, HTTPException)
        self.assertEqual(failed.status_code, 409)
        self.assertIsNone(main._classify_review_reply_terminal_failure(failed))
        modal.assert_not_called()
        replied, modal2, _page2 = self._submit_missing_from_search(
            "replied", {"ok": True, "found": True, "has_comment": True, "status": 200}
        )
        self.assertIsInstance(replied, dict)
        self.assertTrue(replied["already_replied"])
        modal2.assert_not_called()


class GenerationV3EndpointTest(_DbTestBase):
    class _FakeResp:
        status_code = 200

        def __init__(self, content: str):
            self._content = content

        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": self._content}}], "model": "gpt-test"}

        @property
        def text(self):
            return "{}"

    def test_guide_failure_saves_failed_v3_draft_without_v2_fallback(self) -> None:
        key = self._review("guide-fail")
        with patch("main._get_api_setting", return_value="sk-test"), patch(
            "main.review_reply_v3.load_guide_units", side_effect=v3.GenerationV3Error("guide_source_missing")
        ), patch("main.requests.post") as mock_post, patch("main._post_openai_chat_completion_compatible") as mock_chat:
            resp = self.client.post("/reviews/reply-drafts/generate", json={"review_key": key})
        self.assertEqual(resp.status_code, 502, msg=resp.text)
        self.assertIn("guide_source_missing", resp.text)
        mock_post.assert_not_called()
        mock_chat.assert_not_called()
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.review_key == key).one()
        self.assertEqual(row.status, "failed")
        self.assertEqual(row.prompt_version, v3.PROMPT_VERSION)
        self.assertIn("v2 프롬프트로 대체하지 않았습니다", row.error_message)

    def test_misread_draft_is_saved_with_hold_qa_and_never_auto_posted(self) -> None:
        key = self._review("orange", rating=4.0, text="색이 너무 오렌지색이에요.")
        captured: list[dict] = []

        def fake_post(*args, **kwargs):
            captured.append(kwargs.get("json") or {})
            return self._FakeResp("안녕하세요 고객님, 색상이 마음에 드셨다니 기쁩니다.")

        with patch("main._get_api_setting", return_value="sk-test"), patch("main.requests.post", side_effect=fake_post):
            resp = self.client.post("/reviews/reply-drafts/generate", json={"review_key": key})
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        self.assertEqual(resp.json()["prompt_version"], v3.PROMPT_VERSION)
        joined = "\n".join(str(m.get("content") or "") for m in captured[0].get("messages") or [])
        self.assertIn("[공식 사용가이드]", joined)
        self.assertIn("너무 오렌지색이다", joined)
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.review_key == key).one()
            self.assertEqual(row.status, "generated")
            self.assertIn("review_reply_v3_qa=HOLD", row.error_message)
            self.assertIn("SENTIMENT_MISREAD", row.error_message)
            row.status = "approved"
            db.commit()
        snapshot = BulkSubmitGateDbTest._scan(self)  # type: ignore[arg-type]
        self.assertEqual(snapshot["eligible_count"], 0)
        self.assertEqual(snapshot["blocker_counts"].get("quality_check_failed"), 1)


class DailyDraftTaskTest(_DbTestBase):
    def test_registry_entry_is_schedule_off_by_default(self) -> None:
        meta = main.COLLECTION_TASK_REGISTRY["review_reply_daily_draft"]
        self.assertEqual(meta["default_schedule_time"], "06:40")
        self.assertFalse(meta["default_schedule_enabled"])
        self.assertEqual(meta["target_tables"], [])
        with SessionLocal() as db:
            cfg = main._collection_task_config(db, "review_reply_daily_draft")
            self.assertFalse(bool(cfg.schedule_enabled))

    def test_targets_only_unreplied_recent_reviews_without_drafts(self) -> None:
        target = self._review("t-new", days_ago=0, rating=2.0, text="별로예요")
        self._review("t-old", days_ago=5)
        self._review("t-flag", reply_exists_flag=True, reply_collect_status="pending")
        self._review("t-text", reply_text=HUMAN_STYLE_REPLY)
        self._review("t-deleted", reply_collect_status="seller_deleted")
        self._draft("t-gen-d", self._review("t-gen"), status="generated")
        self._draft("t-pub-d", self._review("t-pub"), published=True)
        self._draft("t-rej-d", self._review("t-rej"), status="rejected")
        retry = self._review("t-failed")
        self._draft("t-failed-d", retry, status="failed", text="")
        calls: list[str] = []

        def fake_generate(db, *, review_row, **kwargs):
            calls.append(review_row.review_key)
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._generate_review_reply_draft_for_row", side_effect=fake_generate):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(sorted(calls), sorted([target, retry]))
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(result["rows_written"], 2)
        self.assertEqual(result["skipped_existing_draft"], 3)
        self.assertEqual(result["auto_post"], "OFF")

    def test_second_run_does_not_duplicate(self) -> None:
        key = self._review("t-once", days_ago=0)

        def fake_generate(db, *, review_row, **kwargs):
            db.add(
                ReviewReplyDraft(
                    draft_id=f"auto-{review_row.review_key}",
                    review_key=review_row.review_key,
                    status="generated",
                    draft_text="안녕하세요 고객님, 감사합니다.",
                    model_name="gpt-test",
                    prompt_version=v3.PROMPT_VERSION,
                )
            )
            db.commit()
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._generate_review_reply_draft_for_row", side_effect=fake_generate) as gen:
            first = main._run_review_reply_daily_draft(run_mode="manual")
            second = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(gen.call_count, 1)
        self.assertEqual(first["rows_written"], 1)
        self.assertEqual(second["status"], "SKIPPED")
        self.assertEqual(second["skipped_existing_draft"], 1)
        self.assertTrue(key)

    def test_knowledge_corpus_loaded_once_per_run(self) -> None:
        self._review("t-corpus-1", days_ago=0)
        self._review("t-corpus-2", days_ago=0)
        items = [{"knowledge_id": "k1"}]
        seen: list = []

        def fake_generate(db, *, review_row, knowledge_items=None, **kwargs):
            seen.append(knowledge_items)
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._load_review_reply_knowledge_corpus", return_value={"items": items}) as load, patch(
            "main._generate_review_reply_draft_for_row", side_effect=fake_generate
        ), patch("builtins.print") as mock_print:
            result = main._run_review_reply_daily_draft(run_mode="manual")
            self.assertEqual(load.call_count, 1)
            main._run_review_reply_daily_draft(run_mode="manual")
            self.assertEqual(load.call_count, 2)
        self.assertEqual(seen, [items, items, items, items])
        logged = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
        self.assertFalse(any("knowledge corpus preload failed" in m for m in logged))
        self.assertEqual(result["rows_written"], 2)

    def test_knowledge_corpus_load_failure_falls_back_per_review(self) -> None:
        self._review("t-corpus-fail", days_ago=0)
        seen: list = []

        def fake_generate(db, *, review_row, knowledge_items=None, **kwargs):
            seen.append(knowledge_items)
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        self._review("t-corpus-fail-2", days_ago=0)
        with patch("main._load_review_reply_knowledge_corpus", side_effect=RuntimeError("secret-detail")), patch(
            "main._generate_review_reply_draft_for_row", side_effect=fake_generate
        ), patch("builtins.print") as mock_print:
            main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(seen, [None, None])
        logged = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
        preload = [m for m in logged if "knowledge corpus preload failed" in m]
        self.assertEqual(len(preload), 1)
        self.assertIn("RuntimeError", preload[0])
        self.assertNotIn("secret-detail", preload[0])

    def test_failures_are_recorded_not_hidden(self) -> None:
        self._review("t-fail-1", days_ago=0)
        self._review("t-fail-2", days_ago=0)

        def fail_generate(db, *, review_row, **kwargs):
            raise HTTPException(status_code=502, detail="review_reply_v3 생성 준비 실패(guide_source_missing)")

        with patch("main._generate_review_reply_draft_for_row", side_effect=fail_generate):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(result["status"], "FAILED")
        self.assertFalse(result["ok"])
        self.assertEqual(result["failed"], 2)
        self.assertTrue(result["errors"])
        self.assertEqual(main._collection_result_status(result), "FAILED")

    def test_run_all_and_empty_window_are_skipped(self) -> None:
        self._review("t-runall", days_ago=0)
        with patch("main._generate_review_reply_draft_for_row") as gen:
            run_all = main._collection_execute_task(
                "review_reply_daily_draft", main.CollectionRunPayload(), run_mode="run_all_manual"
            )
            gen.assert_not_called()
        self.assertEqual(run_all["status"], "SKIPPED")
        with SessionLocal() as db:
            db.query(NaverReviewRaw).delete(synchronize_session=False)
            db.commit()
        empty = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(empty["status"], "SKIPPED")
        self.assertEqual(empty["rows_written"], 0)


class ReplySyncWindowTest(_DbTestBase):
    def test_window_days_are_clamped(self) -> None:
        self.assertEqual(main._review_reply_sync_window_days({"reply_sync_window_days": 30}), 30)
        self.assertEqual(main._review_reply_sync_window_days({"reply_sync_window_days": 999}), 60)
        self.assertEqual(main._review_reply_sync_window_days({"reply_sync_window_days": "x"}), 0)
        self.assertEqual(main._review_reply_sync_window_days({}), 0)
        self.assertEqual(main._review_reply_sync_window_days(None), 0)

    def _run_reviews_collect(self) -> dict:
        today = main._today_kst()
        captured: list = []

        def fake_create(job):
            captured.append(job)
            return {"job_id": "fake"}

        with patch("main.create_page_metrics_collector_job", side_effect=fake_create):
            result = main._collection_execute_task(
                "reviews_collect", main.CollectionRunPayload(date_from=today, date_to=today), run_mode="manual"
            )
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].date_from, result["date_from"])
        return result

    def test_default_keeps_existing_range(self) -> None:
        result = self._run_reviews_collect()
        self.assertEqual(result["date_from"], main._today_kst().isoformat())

    def test_configured_window_extends_excel_range(self) -> None:
        with SessionLocal() as db:
            cfg = main._collection_task_config(db, "reviews_collect")
            cfg.config_json = json.dumps({"reply_sync_window_days": 30})
            db.commit()
        result = self._run_reviews_collect()
        self.assertEqual(result["date_from"], (main._today_kst() - timedelta(days=29)).isoformat())
        self.assertEqual(result["date_to"], main._today_kst().isoformat())

    def _upsert(self, **item) -> None:
        base = {
            "review_id_original": "sync-1",
            "review_written_at": (main._today_kst() - timedelta(days=20)).isoformat(),
            "rating": 5,
            "review_text": "향이 좋아요 오래 쓰고 있어요",
            "import_source": "smartstore_review_excel",
        }
        base.update(item)
        with SessionLocal() as db:
            main._upsert_review_raw_items(db, product_url="https://smartstore.naver.com/testmall/products/9001", items=[base])
            db.commit()

    def _row(self) -> tuple[NaverReviewRaw, NaverReviewReplyRaw | None]:
        with SessionLocal() as db:
            row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_id_original == "sync-1").one()
            reply = db.query(NaverReviewReplyRaw).filter(NaverReviewReplyRaw.review_key == row.review_key).one_or_none()
            db.expunge_all()
            return row, reply

    def test_resync_never_erases_confirmed_reply(self) -> None:
        self._upsert(reply_exists_flag=True, reply_text=HUMAN_STYLE_REPLY)
        row, reply = self._row()
        self.assertTrue(row.reply_exists_flag)
        self.assertIsNotNone(reply)
        self._upsert(reply_exists_flag=False)
        row, reply = self._row()
        self.assertTrue(row.reply_exists_flag)
        self.assertEqual(row.reply_collect_status, "collected")
        self.assertEqual(reply.reply_text, HUMAN_STYLE_REPLY)

    def test_resync_preserves_terminal_and_manual_status(self) -> None:
        self._upsert(reply_exists_flag=False)
        row, _ = self._row()
        with SessionLocal() as db:
            db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == row.review_key).update(
                {"reply_collect_status": "seller_deleted"}, synchronize_session=False
            )
            db.commit()
        self._upsert(reply_exists_flag=False)
        self.assertEqual(self._row()[0].reply_collect_status, "seller_deleted")
        with SessionLocal() as db:
            db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == row.review_key).update(
                {"reply_collect_status": "manual_completed"}, synchronize_session=False
            )
            db.commit()
        self._upsert(reply_exists_flag=False)
        row2, _ = self._row()
        self.assertEqual(row2.reply_collect_status, "manual_completed")
        self.assertTrue(row2.reply_exists_flag)

    def test_resync_adds_new_reply_signal(self) -> None:
        self._upsert(reply_exists_flag=False)
        self.assertFalse(self._row()[0].reply_exists_flag)
        self._upsert(reply_exists_flag=True)
        row, _ = self._row()
        self.assertTrue(row.reply_exists_flag)
        self.assertEqual(row.reply_collect_status, "pending")


CLEAN_REPLY = "안녕하세요 고객님, 은은한 향을 좋게 봐주셔서 감사합니다. 앞으로도 만족하실 수 있도록 정성껏 준비하겠습니다."


class DailyAutomationConfigTest(unittest.TestCase):
    def test_defaults_keep_auto_approve_and_auto_post_off(self) -> None:
        cfg = v3.normalize_daily_automation_config(None)
        self.assertEqual(
            cfg, {"style_level": 3, "target_ratings": [5, 4, 3, 2, 1], "auto_approve": False, "auto_post": False, "model": None}
        )

    def test_reply_model_accepts_only_known_options(self) -> None:
        for model in v3.REPLY_MODEL_OPTIONS:
            self.assertEqual(v3.normalize_daily_automation_config({"model": model})["model"], model)
        for bad in ("", None, "gpt-unknown", 5):
            self.assertIsNone(v3.normalize_daily_automation_config({"model": bad})["model"], msg=bad)

    def test_invalid_values_are_normalized(self) -> None:
        cfg = v3.normalize_daily_automation_config(
            {"style_level": 9, "target_ratings": [4, "5", 4, 0, 7, "x"], "auto_approve": "on", "auto_post": "no"}
        )
        self.assertEqual(cfg["style_level"], 3)
        self.assertEqual(cfg["target_ratings"], [5, 4])
        self.assertTrue(cfg["auto_approve"])
        self.assertFalse(cfg["auto_post"])
        self.assertEqual(v3.normalize_daily_automation_config({"target_ratings": []})["target_ratings"], [])

    def test_auto_approve_rule_is_fixed_to_four_five_stars_non_sensitive_qa_pass(self) -> None:
        def verdict(**over):
            kwargs = dict(
                rating=5.0,
                review_text="향이 은은하고 좋아요.",
                draft_text=CLEAN_REPLY,
                draft_status="generated",
                prompt_version=v3.PROMPT_VERSION,
            )
            kwargs.update(over)
            return v3.evaluate_auto_approve(**kwargs)

        self.assertTrue(verdict()["eligible"], msg=verdict())
        self.assertTrue(verdict(rating=4.0)["eligible"])
        for rating in (3.0, 2.0, 1.0, None):
            self.assertFalse(verdict(rating=rating)["eligible"], msg=rating)
        sensitive = verdict(review_text="쓰고 나서 두피가 가렵고 알레르기 반응이 생겼어요.")
        self.assertFalse(sensitive["eligible"])
        self.assertIn("sensitive_review", sensitive["reasons"])
        self.assertIn("draft_not_v3", verdict(prompt_version="review_reply_v2")["reasons"])
        self.assertIn("draft_not_generated", verdict(draft_status="approved")["reasons"])
        self.assertIn("quality_check_failed", verdict(draft_text="탈모 개선 효과를 보장합니다.")["reasons"])


class DailyAutomationDbTest(_DbTestBase):
    def setUp(self) -> None:
        super().setUp()
        with SessionLocal() as db:
            db.query(ReviewReplyDraftRevision).delete(synchronize_session=False)
            db.query(CollectionJobRun).filter(
                CollectionJobRun.task_id.in_(["reviews_collect", "review_reply_daily_draft"])
            ).delete(synchronize_session=False)
            db.commit()
        for patcher in (
            patch("main.REVIEW_REPLY_AUTO_POST_INTERVAL_SEC", 0),
            patch("main._review_reply_seller_center_ready", return_value={"ready": True, "reason": "ok"}),
            patch(
                "main._verify_review_reply_post_body",
                return_value={"state": v3.POST_BODY_EXACT_MATCH, "reason": "exact", "body": CLEAN_REPLY},
            ),
            patch("main._review_reply_ai_review_many", side_effect=self._ai_review_many_pass),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    AI_PASS = {"verdict": v3.AI_REVIEW_PASS, "codes": [], "reason": "문제 없음", "model": "gpt-5.5-test"}

    def _ai_review_many_pass(self, db, items):
        return {str(item["draft_id"]): self.AI_PASS for item in items}

    def _config(self, **cfg) -> None:
        resp = self.client.put("/collection/tasks/review_reply_daily_draft/schedule", json={"config": cfg})
        self.assertEqual(resp.status_code, 200, msg=resp.text)

    def _collect_job(self, status: str, *, finished: bool = True) -> str:
        with SessionLocal() as db:
            row = CollectionJobRun(
                task_id="reviews_collect",
                run_mode="schedule",
                source_type="host_cdp",
                status=status,
                started_at=datetime.utcnow(),
                finished_at=datetime.utcnow() if finished else None,
            )
            db.add(row)
            db.commit()
            return str(row.job_id)

    @staticmethod
    def _fake_generate(db, *, review_row, **kwargs):
        draft_id = f"auto-{review_row.review_id_original}"
        row = ReviewReplyDraft(
            draft_id=draft_id,
            review_key=review_row.review_key,
            status="generated",
            draft_text=CLEAN_REPLY,
            model_name="gpt-test",
            prompt_version=v3.PROMPT_VERSION,
            style_level=int(kwargs.get("style_level") or 3),
            generated_at=datetime.now(timezone.utc),
        )
        db.add(row)
        db.commit()
        return main.ReviewReplyDraftResponse.model_construct(generated_now=True, draft_id=draft_id)

    def _revisions(self, draft_id: str) -> list[tuple[str, str]]:
        with SessionLocal() as db:
            rows = db.query(ReviewReplyDraftRevision).filter(ReviewReplyDraftRevision.draft_id == draft_id).all()
            return sorted((str(r.stage), str(r.source)) for r in rows)

    def _status(self, draft_id: str) -> str:
        with SessionLocal() as db:
            return str(db.query(ReviewReplyDraft.status).filter(ReviewReplyDraft.draft_id == draft_id).scalar())

    def _auto_approved_draft(
        self, draft_id: str, review_key: str, *, ai_review: dict | None = AI_PASS, text: str = CLEAN_REPLY
    ) -> None:
        self._draft(draft_id, review_key, status="approved", text=text)
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == draft_id).one()
            if ai_review is not None:
                main._record_review_reply_ai_review(
                    db, row, stage=v3.AI_REVIEW_STAGE, source=v3.ai_review_source(ai_review, "gpt-5.5-test")
                )
            main._record_review_reply_approval(db, row, source=v3.AUTO_APPROVE_SOURCE)
            db.commit()

    def _submit_ctx(self, db, *, draft_id):
        draft_row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == draft_id).one()
        review_row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == draft_row.review_key).one()
        return {"draft_row": draft_row, "review_row": review_row, "can_submit": True, "blockers": []}

    @staticmethod
    def _submitted(db, *, draft_row, review_row):
        return main.ReviewReplyDraftSubmitResponse(
            draft_id=draft_row.draft_id, review_key=draft_row.review_key, status="completed",
            result_type="submitted", detail="답글이 등록되었습니다.",
        )

    def _collector_run(self, draft_ids: list[str], scope_token: str | None = None, *, direct_cdp_wrapper: bool = True) -> dict:
        """Host Agent entry for one server-issued scope. Daily runs queue posting to the collector PC and only for
        drafts generated and auto-approved in that run, so already-approved drafts reach posting only this way."""
        ids = list(draft_ids)
        token = scope_token or main._register_review_reply_daily_auto_post_scope(ids)
        patches = [
            patch("main._valid_collector_worker_token", return_value=True),
            patch("main._collector_agent_release", return_value=("test-release", "test")),
            patch("main._collector_release_supports", return_value=True),
            patch("main._host_cdp_override_url_from_request", return_value=self.CLIENT_CDP),
            patch("main._probe_cdp_json_version_sync", return_value=True),
        ]
        if direct_cdp_wrapper:
            patches.append(patch("main._with_pw_cdp_url_override", side_effect=lambda url, fn, *a, **k: fn(*a, **k)))
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            resp = self.client.post("/reviews/reply-drafts/daily-auto-post/run", json={"draft_ids": ids, "scope_token": token})
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        return resp.json()

    def test_config_is_saved_merged_and_served(self) -> None:
        self._config(style_level=5, target_ratings=[5, 4])
        self._config(auto_approve=True)
        with SessionLocal() as db:
            served = main._collection_serialize_task(db, "review_reply_daily_draft", include_pending=False)["automation_config"]
        self.assertEqual(
            served,
            {
                "style_level": 5,
                "target_ratings": [5, 4],
                "auto_approve": True,
                "auto_post": False,
                "model": None,
                "effective_model": v3.REPLY_DEFAULT_MODEL,
                "model_options": list(v3.REPLY_MODEL_OPTIONS),
            },
        )
        self._config(style_level=99, target_ratings=[3, 9])
        with SessionLocal() as db:
            served = main._collection_serialize_task(db, "review_reply_daily_draft", include_pending=False)["automation_config"]
        self.assertEqual(served["style_level"], 3)
        self.assertEqual(served["target_ratings"], [3])

    def test_style_and_rating_settings_drive_generation(self) -> None:
        self._config(style_level=5, target_ratings=[5])
        self._review("r5", days_ago=0, rating=5.0)
        self._review("r4", days_ago=0, rating=4.0)
        self._review("r1", days_ago=0, rating=1.0)
        calls: list[tuple[str, int]] = []

        def fake(db, *, review_row, **kwargs):
            calls.append((review_row.review_id_original, kwargs.get("style_level")))
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._generate_review_reply_draft_for_row", side_effect=fake):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(calls, [("r5", 5)])
        self.assertEqual(result["style_level"], 5)
        self.assertEqual(result["auto_approve"], "OFF")
        self.assertEqual(result["auto_post"], "OFF")

    def test_saved_reply_model_persists_and_drives_generation(self) -> None:
        self._config(model="gpt-5.4")
        self._config(style_level=4)
        self._config(model="not-a-model")
        with SessionLocal() as db:
            served = main._collection_serialize_task(db, "review_reply_daily_draft", include_pending=False)["automation_config"]
        self.assertIsNone(served["model"])
        self._config(model="gpt-5.4")
        self._config(style_level=2)
        with SessionLocal() as db:
            served = main._collection_serialize_task(db, "review_reply_daily_draft", include_pending=False)["automation_config"]
        self.assertEqual((served["model"], served["effective_model"], served["style_level"]), ("gpt-5.4", "gpt-5.4", 2))
        self._review("rm", days_ago=0, rating=5.0)
        models: list[object] = []

        def fake(db, *, review_row, **kwargs):
            models.append(kwargs.get("model"))
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._generate_review_reply_draft_for_row", side_effect=fake):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(models, ["gpt-5.4"])
        self.assertEqual(result["model"], "gpt-5.4")

    def test_scheduled_run_requires_successful_collect_and_runs_once_per_collect(self) -> None:
        self._review("g1", days_ago=0)
        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate) as gen:
            skipped = main._run_review_reply_daily_draft(run_mode="schedule")
            self.assertEqual(skipped["reason"], "reviews_collect_not_successful_today")
            self._collect_job("FAILED")
            self.assertEqual(main._run_review_reply_daily_draft(run_mode="schedule")["reason"], "reviews_collect_not_successful_today")
            self._collect_job("CLAIMED", finished=False)
            self.assertEqual(main._run_review_reply_daily_draft(run_mode="manual")["reason"], "reviews_collect_in_progress")
            with SessionLocal() as db:
                db.query(CollectionJobRun).delete(synchronize_session=False)
                db.commit()
            collect_id = self._collect_job("SUCCESS")
            first = main._collection_run_task("review_reply_daily_draft", main.CollectionRunPayload(mode="after_collect"), run_mode="after_collect")
            second = main._collection_run_task("review_reply_daily_draft", main.CollectionRunPayload(mode="schedule"), run_mode="schedule")
        self.assertEqual(gen.call_count, 1)
        self.assertEqual(first["result"]["processed_collect_job_id"], collect_id)
        self.assertEqual(second["result"]["reason"], "already_processed_latest_collect")

    def test_after_collect_trigger_only_on_success_with_schedule_on(self) -> None:
        started: list[str] = []

        class FakeThread:
            def __init__(self, target, name=None, daemon=None):
                self.target = target

            def start(self):
                started.append("start")
                self.target()

        with patch("main.threading.Thread", FakeThread), patch("main._collection_run_task") as run_task:
            with SessionLocal() as db:
                job = CollectionJobRun(task_id="reviews_collect", run_mode="schedule", source_type="host_cdp", status="UPLOADING")
                db.add(job)
                db.commit()
                main._collection_finish_job(db, job, status="SUCCESS")
                self.assertEqual(started, [])
                cfg = main._collection_task_config(db, "review_reply_daily_draft")
                cfg.schedule_enabled = True
                db.commit()
                job2 = CollectionJobRun(task_id="reviews_collect", run_mode="schedule", source_type="host_cdp", status="UPLOADING")
                db.add(job2)
                db.commit()
                main._collection_finish_job(db, job2, status="PARTIAL")
                self.assertEqual(started, [])
                job3 = CollectionJobRun(task_id="reviews_collect", run_mode="schedule", source_type="host_cdp", status="UPLOADING")
                db.add(job3)
                db.commit()
                main._collection_finish_job(db, job3, status="SUCCESS")
        self.assertEqual(started, ["start"])
        run_task.assert_called_once()
        self.assertEqual(run_task.call_args.kwargs["run_mode"], "after_collect")

    def test_auto_approve_only_four_five_star_non_sensitive(self) -> None:
        self._config(auto_approve=True)
        self._review("a5", days_ago=0, rating=5.0)
        self._review("a4", days_ago=0, rating=4.0)
        self._review("a4s", days_ago=0, rating=4.0, text="쓰고 나서 두피가 가렵고 알레르기 반응이 생겼어요.")
        self._review("a3", days_ago=0, rating=3.0)
        self._review("a2", days_ago=0, rating=2.0)
        self._review("a1", days_ago=0, rating=1.0)
        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._submit_review_reply_and_sync") as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        submit.assert_not_called()
        self.assertEqual(result["generated"], 6)
        self.assertEqual(result["auto_approval"]["approved"], 2)
        self.assertEqual(result["auto_approval"]["held_for_admin"], 4)
        self.assertEqual(self._status("auto-a5"), "approved")
        self.assertEqual(self._status("auto-a4"), "approved")
        for key in ("a4s", "a3", "a2", "a1"):
            self.assertEqual(self._status(f"auto-{key}"), "generated", msg=key)
        self.assertIn(("APPROVED_REPLY", v3.AUTO_APPROVE_SOURCE), self._revisions("auto-a5"))
        self.assertEqual(result["auto_posting"], {"enabled": False})

    def test_auto_post_on_cannot_bypass_auto_approve_off_or_post_old_drafts(self) -> None:
        self._config(auto_approve=False, auto_post=True)
        self._review("p-new", days_ago=0)
        legacy = self._review("p-legacy", days_ago=0)
        self._draft("legacy-v2", legacy, status="approved", prompt_version="review_reply_v2", text=CLEAN_REPLY)
        manual = self._review("p-manual", days_ago=0)
        self._draft("manual-v3", manual, status="approved", text=CLEAN_REPLY)
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "manual-v3").one()
            main._record_review_reply_approval(db, row)
            db.commit()
        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._submit_review_reply_and_sync") as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        submit.assert_not_called()
        self.assertEqual(result["auto_approval"], {"enabled": False})
        self.assertEqual(result["auto_posting"]["candidates"], 0)
        self.assertEqual(self._status("auto-p-new"), "generated")
        with SessionLocal() as db:
            self.assertEqual(main._list_review_reply_auto_post_draft_ids(db), [])

    def test_auto_post_posts_once_and_never_retries(self) -> None:
        self._config(auto_approve=True, auto_post=True)
        self._review("q5", days_ago=0)
        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            first = main._run_review_reply_daily_draft(run_mode="manual")
            queued = first["auto_posting"]
            self.assertEqual(queued["stopped_reason"], "collector_pc_queued")
            self.assertEqual(queued["candidates"], 1)
            submit.assert_not_called()
            posted = self._collector_run(["auto-q5"], queued["scope_token"])
            second = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(posted["auto_posting"]["posted"], 1)
        self.assertEqual(second["auto_posting"]["candidates"], 0)
        self.assertIn((v3.AUTO_POST_ATTEMPT_STAGE, v3.AUTO_POST_ATTEMPT_SOURCE), self._revisions("auto-q5"))

    def test_failed_or_uncertain_auto_post_is_not_retried(self) -> None:
        self._config(auto_post=True)
        key = self._review("f5", days_ago=0)
        self._auto_approved_draft("f5-d", key)
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=HTTPException(status_code=409, detail="seller_center_reply_check_failed")) as submit:
            first = self._collector_run(["f5-d"])
            second = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(first["auto_posting"]["failed"], 1)
        self.assertEqual(first["status"], "FAILED")
        self.assertEqual(second["auto_posting"]["candidates"], 0)

    def test_server_rule_blocks_low_rating_and_sensitive_even_if_marked_auto_approved(self) -> None:
        self._config(auto_post=True)
        for key, rating, text in (
            ("b3", 3.0, "향이 은은하고 좋아요."),
            ("b1", 1.0, "향이 은은하고 좋아요."),
            ("b5s", 5.0, "쓰고 나서 두피가 가렵고 알레르기 반응이 생겼어요."),
        ):
            self._auto_approved_draft(f"{key}-d", self._review(key, days_ago=0, rating=rating, text=text))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync") as submit:
            result = self._collector_run(["b3-d", "b1-d", "b5s-d"])
        submit.assert_not_called()
        self.assertEqual(result["auto_posting"]["blocked"], 3)
        reasons = result["auto_posting"]["blocked_reasons"]
        self.assertIn("rating_requires_admin_review", reasons)
        self.assertIn("rating_requires_admin_direct", reasons)
        self.assertIn("sensitive_review", reasons)

    def test_repeated_failures_stop_auto_post(self) -> None:
        self._config(auto_post=True)
        for i in range(5):
            self._auto_approved_draft(f"c{i}-d", self._review(f"c{i}", days_ago=0))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=HTTPException(status_code=409, detail="browser_host_cdp_not_enabled")) as submit:
            result = self._collector_run([f"c{i}-d" for i in range(5)])
        self.assertEqual(submit.call_count, main.REVIEW_REPLY_AUTO_POST_MAX_CONSECUTIVE_FAILURES)
        self.assertEqual(result["auto_posting"]["stopped_reason"], "consecutive_failures")

    def test_unconfirmed_post_verify_stops_auto_post(self) -> None:
        self._config(auto_post=True)
        for i in range(2):
            self._auto_approved_draft(f"u{i}-d", self._review(f"u{i}", days_ago=0))

        def unconfirmed(db, *, draft_row, review_row):
            return main.ReviewReplyDraftSubmitResponse(
                draft_id=draft_row.draft_id, review_key=draft_row.review_key, status="completed", result_type="submitted",
                detail=f"답글이 등록되었습니다. ({main.REVIEW_REPLY_POST_VERIFY_UNCONFIRMED_MARKER}: has_comment_missing)",
            )

        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=unconfirmed) as submit:
            result = self._collector_run(["u0-d", "u1-d"])
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(result["auto_posting"]["stopped_reason"], "post_verify_unconfirmed")

    def test_no_daily_post_cap(self) -> None:
        self._config(auto_post=True)
        for i in range(35):
            self._auto_approved_draft(f"n{i}-d", self._review(f"n{i}", days_ago=0))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            result = self._collector_run([f"n{i}-d" for i in range(35)])
        self.assertEqual(submit.call_count, 35)
        self.assertEqual(result["auto_posting"]["posted"], 35)

    def test_seller_center_not_ready_blocks_run_without_consuming_drafts(self) -> None:
        self._config(auto_post=True)
        self._auto_approved_draft("r0-d", self._review("r0", days_ago=0))
        with patch("main._review_reply_seller_center_ready", return_value={"ready": False, "reason": "seller_review_page_not_open"}), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            result = self._collector_run(["r0-d"])
        submit.assert_not_called()
        self.assertEqual(result["auto_posting"]["stopped_reason"], "seller_center_not_ready")
        self.assertEqual(result["auto_posting"]["failed"], 0)
        self.assertNotEqual(result["status"], "SKIPPED")
        self.assertNotIn(v3.AUTO_POST_ATTEMPT_STAGE, [stage for stage, _ in self._revisions("r0-d")])
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            later = self._collector_run(["r0-d"])
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(later["auto_posting"]["post_body_verified"], 1)

    CLIENT_CDP = "http://192.168.0.28:9223"

    def test_client_cdp_override_reaches_ready_submit_and_verify(self) -> None:
        self._config(auto_approve=True, auto_post=True)
        self._review("cdp", days_ago=0)
        wrapped: list[tuple[str, str]] = []

        def fake_override(url, fn, *args, **kwargs):
            kind = "submit" if fn is main._submit_review_reply_and_sync else "verify" if fn is main._verify_review_reply_post_body else "other"
            wrapped.append((url, kind))
            return fn(*args, **kwargs)

        with patch("main._review_reply_seller_center_ready", return_value={"ready": True, "reason": "ok"}) as ready, \
             patch("main._with_pw_cdp_url_override", side_effect=fake_override), \
             patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted):
            result = main._run_review_reply_daily_draft(run_mode="manual", cdp_url_override=self.CLIENT_CDP)
        ready.assert_called_once_with(self.CLIENT_CDP)
        self.assertEqual(wrapped, [(self.CLIENT_CDP, "submit"), (self.CLIENT_CDP, "verify")])
        self.assertEqual(result["auto_posting"]["posted"], 1)
        self.assertEqual(result["auto_posting"]["post_body_verified"], 1)
        self.assertEqual(result["seller_center_cdp"], "client_pc")

    def test_without_client_cdp_daily_run_defers_posting_to_collector_pc(self) -> None:
        self._config(auto_approve=True, auto_post=True)
        self._review("srv", days_ago=0)
        with patch("main._review_reply_seller_center_ready", return_value={"ready": True, "reason": "ok"}) as ready, \
             patch("main._with_pw_cdp_url_override") as override, \
             patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        ready.assert_not_called()
        override.assert_not_called()
        submit.assert_not_called()
        self.assertEqual(result["auto_posting"]["stopped_reason"], "collector_pc_queued")
        self.assertEqual(result["auto_posting"]["candidates"], 1)
        self.assertEqual(result["auto_posting"]["posted"], 0)
        self.assertEqual(result["seller_center_cdp"], "server_default")
        self.assertEqual(self._status("auto-srv"), "approved")
        self.assertNotIn(v3.AUTO_POST_ATTEMPT_STAGE, [stage for stage, _ in self._revisions("auto-srv")])

    def test_single_task_endpoint_returns_saved_reply_model(self) -> None:
        self._config(model="gpt-5.4")
        resp = self.client.get("/collection/tasks/review_reply_daily_draft")
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        task = resp.json()["task"]
        self.assertEqual(task["task_id"], "review_reply_daily_draft")
        self.assertEqual(task["automation_config"]["effective_model"], "gpt-5.4")
        self.assertEqual(self.client.get("/collection/tasks/no_such_task").status_code, 404)

    def test_run_endpoint_passes_client_cdp_only_when_auto_post_is_on(self) -> None:
        captured: list[tuple[str, object]] = []

        def fake_run(*, run_mode, cdp_url_override=None, auto_post_collector_device_id=None):
            captured.append((run_mode, cdp_url_override))
            return {"ok": True, "status": "SKIPPED", "reason": "test_stub", "rows_written": 0}

        with patch("main._run_review_reply_daily_draft", side_effect=fake_run), \
             patch("main._host_cdp_override_url_from_request", return_value=self.CLIENT_CDP) as derive:
            self._config(auto_post=False)
            off = self.client.post("/collection/tasks/review_reply_daily_draft/run", json={"force": True})
            self._config(auto_post=True)
            on = self.client.post(
                "/collection/tasks/review_reply_daily_draft/run",
                json={"force": True},
                headers={"x-erp2-client-ip": "192.168.0.28"},
            )
        self.assertEqual(off.status_code, 200, msg=off.text)
        self.assertEqual(on.status_code, 200, msg=on.text)
        self.assertEqual(captured, [("manual", None), ("manual", self.CLIENT_CDP)])
        derive.assert_called_once()
        self.assertEqual(derive.call_args.kwargs["explicit_ip"], "192.168.0.28")

    def test_stage_progress_is_written_to_the_running_job(self) -> None:
        self._config(auto_approve=True, auto_post=True)
        self._review("g1", days_ago=0)
        self._review("g2", days_ago=0)
        seen: list[tuple[str, dict | None]] = []

        def snapshot(label: str) -> None:
            with SessionLocal() as db:
                job = main._collection_find_active_job(db, "review_reply_daily_draft")
                detail = main._collection_json_loads(job.detail_json) if job is not None else None
                seen.append((label, (detail or {}).get("daily_progress") if isinstance(detail, dict) else None))

        def gen(db, *, review_row, **kwargs):
            snapshot("generate")
            return self._fake_generate(db, review_row=review_row, **kwargs)

        def ai_review(db, items):
            snapshot("ai_review")
            return self._ai_review_many_pass(db, items)

        def submit(db, *, draft_row, review_row):
            snapshot("submit")
            return self._submitted(db, draft_row=draft_row, review_row=review_row)

        with patch("main._generate_review_reply_draft_for_row", side_effect=gen), \
             patch("main._review_reply_ai_review_many", side_effect=ai_review), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=submit), \
             patch("main._host_cdp_override_url_from_request", return_value=self.CLIENT_CDP), \
             patch("main._with_pw_cdp_url_override", side_effect=lambda url, fn, *a, **k: fn(*a, **k)):
            resp = self.client.post("/collection/tasks/review_reply_daily_draft/run", json={"force": True})
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        labels = [label for label, _ in seen]
        self.assertEqual(labels, ["generate", "generate", "ai_review", "submit", "submit"])
        progress = [p for _, p in seen]
        self.assertEqual(
            {k: progress[0][k] for k in ("stage", "stage_index", "stage_count", "current", "total")},
            {"stage": "generate", "stage_index": 1, "stage_count": 3, "current": 0, "total": 2},
        )
        self.assertEqual(progress[1]["current"], 1)
        self.assertEqual(progress[1]["counts"]["generated"], 1)
        self.assertEqual((progress[2]["stage"], progress[2]["current"], progress[2]["total"]), ("approve", 0, 2))
        self.assertEqual((progress[3]["stage"], progress[3]["stage_index"], progress[3]["current"], progress[3]["total"]), ("post", 3, 0, 2))
        self.assertEqual((progress[4]["current"], progress[4]["counts"]["posted"]), (1, 1))
        final = resp.json()["job"]["detail"]
        self.assertNotIn("daily_progress", final)
        self.assertEqual(final["generated"], 2)
        self.assertEqual(final["auto_approval"]["approved"], 2)
        self.assertEqual(final["auto_posting"]["posted"], 2)

    def _assert_unverified_body_stops_without_retry(self, prefix: str, state: str) -> None:
        self._config(auto_post=True)
        for i in range(2):
            self._auto_approved_draft(f"{prefix}{i}-d", self._review(f"{prefix}{i}", days_ago=0))
        with patch("main._verify_review_reply_post_body", return_value={"state": state, "reason": "x", "body": None}), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            first = self._collector_run([f"{prefix}0-d", f"{prefix}1-d"])
            self._collector_run([f"{prefix}1-d"])
            main._run_review_reply_daily_draft(run_mode="manual")
        posting = first["auto_posting"]
        self.assertEqual(posting["stopped_reason"], "post_body_not_verified")
        self.assertEqual(posting["post_body_verified"], 0)
        self.assertEqual(first["status"], "PARTIAL")
        # One submit per draft across all runs: the unverified draft is never re-posted.
        self.assertEqual(submit.call_count, 2)
        sources = [src for stage, src in self._revisions(f"{prefix}0-d") if stage == v3.AUTO_POST_RESULT_STAGE]
        self.assertEqual(len(sources), 1)
        self.assertIn(f"post_body:{state}", sources[0])

    def test_post_body_mismatch_stops_without_retry(self) -> None:
        self._assert_unverified_body_stops_without_retry("mm", v3.POST_BODY_CONTENT_MISMATCH)

    def test_post_body_unverifiable_stops_without_retry(self) -> None:
        self._assert_unverified_body_stops_without_retry("uv", v3.POST_BODY_UNVERIFIABLE)

    def test_post_body_wrong_review_stops_without_retry(self) -> None:
        self._assert_unverified_body_stops_without_retry("wr", v3.POST_BODY_WRONG_REVIEW)

    def test_submit_click_uncertain_stops_run_and_records_stage(self) -> None:
        self._config(auto_post=True)
        for i in range(2):
            self._auto_approved_draft(f"k{i}-d", self._review(f"k{i}", days_ago=0))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=HTTPException(status_code=409, detail="reply_submit_click_uncertain")) as submit:
            result = self._collector_run(["k0-d", "k1-d"])
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(result["auto_posting"]["stopped_reason"], "submit_click_uncertain")
        self.assertIn(
            (v3.AUTO_POST_RESULT_STAGE, f"{v3.AUTO_POST_ATTEMPT_SOURCE}:failed:reply_submit_click_uncertain"),
            self._revisions("k0-d"),
        )

    def test_apply_check_failure_records_measurements_and_keeps_attempt(self) -> None:
        self._config(auto_post=True)
        self._auto_approved_draft("t0-d", self._review("t0", days_ago=0))
        exc = HTTPException(
            status_code=409, detail="reply_text_not_applied",
            headers={"X-Reply-Apply-State": "value_length=0;expected_length=52;counter=0"},
        )
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=exc):
            result = self._collector_run(["t0-d"])
        self.assertEqual(result["auto_posting"]["failed"], 1)
        revisions = self._revisions("t0-d")
        self.assertIn((v3.AUTO_POST_ATTEMPT_STAGE, v3.AUTO_POST_ATTEMPT_SOURCE), revisions)
        with SessionLocal() as db:
            row = (
                db.query(ReviewReplyDraftRevision)
                .filter(ReviewReplyDraftRevision.draft_id == "t0-d", ReviewReplyDraftRevision.stage == v3.AUTO_POST_RESULT_STAGE)
                .one()
            )
            self.assertTrue(str(row.source).endswith("failed:reply_text_not_applied"))
            self.assertEqual(row.revision_text, "value_length=0;expected_length=52;counter=0")

    def test_ai_review_hold_or_unavailable_keeps_draft_for_admin(self) -> None:
        self._config(auto_approve=True)
        for key in ("ai-pass", "ai-hold", "ai-down", "ai-r3"):
            self._review(key, days_ago=0, rating=3.0 if key == "ai-r3" else 5.0)
        verdicts = {
            "ai-pass": self.AI_PASS,
            "ai-hold": {"verdict": v3.AI_REVIEW_HOLD, "codes": ["INTENT_REVERSAL"], "reason": "의도 반대", "model": "gpt-5.5-test"},
            "ai-down": {"verdict": v3.AI_REVIEW_UNAVAILABLE, "codes": [], "reason": "http_503", "model": "gpt-5.5"},
        }
        reviewed: list[str] = []

        def fake_review_many(db, items):
            out = {}
            for item in items:
                reviewed.append(item["review_row"].review_id_original)
                out[str(item["draft_id"])] = verdicts[item["review_row"].review_id_original]
            return out

        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._review_reply_ai_review_many", side_effect=fake_review_many), \
             patch("main._submit_review_reply_and_sync") as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        submit.assert_not_called()
        self.assertNotIn("ai-r3", reviewed)  # rule check failed first: no AI call
        approval = result["auto_approval"]
        self.assertEqual((approval["approved"], approval["held_for_admin"]), (1, 3))
        self.assertEqual(approval["ai_review"], {"PASS": 1, "HOLD": 1, "UNAVAILABLE": 1})
        self.assertEqual(approval["held_reasons"]["ai_review_hold"], 1)
        self.assertEqual(approval["held_reasons"]["ai_review:INTENT_REVERSAL"], 1)
        self.assertEqual(approval["held_reasons"]["ai_review_unavailable"], 1)
        self.assertEqual(self._status("auto-ai-pass"), "approved")
        for key in ("ai-hold", "ai-down", "ai-r3"):
            self.assertEqual(self._status(f"auto-{key}"), "generated", msg=key)
        hold_sources = [src for stage, src in self._revisions("auto-ai-hold") if stage == v3.AI_REVIEW_STAGE]
        self.assertEqual(len(hold_sources), 1)
        self.assertTrue(hold_sources[0].startswith("ai_review_v1:HOLD:INTENT_REVERSAL:gpt-5.5-test:"))
        self.assertNotIn("APPROVED_REPLY", [stage for stage, _ in self._revisions("auto-ai-hold")])

    def test_auto_post_requires_ai_pass_for_current_text(self) -> None:
        self._config(auto_post=True)
        self._auto_approved_draft("nr-d", self._review("nr", days_ago=0), ai_review=None)
        self._auto_approved_draft(
            "ho-d", self._review("ho", days_ago=0),
            ai_review={"verdict": v3.AI_REVIEW_HOLD, "codes": ["OTHER"], "reason": "x"},
        )
        self._auto_approved_draft("ed-d", self._review("ed", days_ago=0))
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "ed-d").one()
            row.draft_text = CLEAN_REPLY + " 추가 문장입니다."
            db.commit()
        self._auto_approved_draft("ok-d", self._review("ok", days_ago=0))
        posted: list[str] = []

        def submitted(db, *, draft_row, review_row):
            posted.append(draft_row.draft_id)
            return self._submitted(db, draft_row=draft_row, review_row=review_row)

        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=submitted):
            result = self._collector_run(["nr-d", "ho-d", "ed-d", "ok-d"])
        self.assertEqual(posted, ["ok-d"])
        self.assertEqual(result["auto_posting"]["blocked"], 3)
        self.assertEqual(result["auto_posting"]["blocked_reasons"]["ai_review_not_passed"], 3)
        for draft_id in ("nr-d", "ho-d", "ed-d"):
            self.assertNotIn(v3.AUTO_POST_ATTEMPT_STAGE, [stage for stage, _ in self._revisions(draft_id)], msg=draft_id)

    def test_seller_comparison_claim_never_reaches_submit(self) -> None:
        self._config(auto_post=True)
        claim = "안녕하세요, 고객님. 시중 염색약보다 자극이 적어 안심하고 쓰실 수 있습니다. 감사합니다."
        held = {"verdict": v3.AI_REVIEW_HOLD, "codes": ["UNVERIFIED_EFFICACY"], "reason": "x"}
        self._auto_approved_draft("cr-d", self._review("cr", days_ago=0, text="염색 잘 됐어요."), text=claim)
        self._auto_approved_draft("ca-d", self._review("ca", days_ago=0, text="염색 잘 됐어요."), text=claim, ai_review=held)
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            # AI review passed, the first rule check still holds the claim.
            by_rule = self._collector_run(["cr-d"])
            # First rule check bypassed: the pre-post AI review hold still stops it.
            with patch("main.review_reply_v3.evaluate_auto_approve", return_value={"eligible": True, "reasons": []}), \
                 patch("main._review_reply_auto_post_gate", return_value={"eligible": True, "reasons": []}):
                by_ai = self._collector_run(["ca-d"])
        submit.assert_not_called()
        self.assertEqual(by_rule["auto_posting"]["blocked"], 1)
        self.assertEqual(by_ai["auto_posting"]["blocked"], 1)
        self.assertEqual(by_ai["auto_posting"]["blocked_reasons"].get("ai_review_not_passed"), 1)
        for draft_id in ("cr-d", "ca-d"):
            self.assertNotIn(v3.AUTO_POST_ATTEMPT_STAGE, [stage for stage, _ in self._revisions(draft_id)], msg=draft_id)

    def test_collector_cdp_worker_keeps_submit_failure_classification(self) -> None:
        # Real _with_pw_cdp_url_override / Playwright worker, as on the production collector path.
        self._config(auto_post=True)
        for i in range(2):
            self._auto_approved_draft(f"w{i}-d", self._review(f"w{i}", days_ago=0))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=HTTPException(status_code=409, detail="reply_submit_click_uncertain")) as submit:
            result = self._collector_run(["w0-d", "w1-d"], direct_cdp_wrapper=False)
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(result["auto_posting"]["stopped_reason"], "submit_click_uncertain")
        self.assertIn(
            (v3.AUTO_POST_RESULT_STAGE, f"{v3.AUTO_POST_ATTEMPT_SOURCE}:failed:reply_submit_click_uncertain"),
            self._revisions("w0-d"),
        )

    def test_collector_worker_failures_stop_run_with_classified_cause(self) -> None:
        self._config(auto_post=True)
        cases = {
            "fs": (HTTPException(status_code=409, detail="reply_submit_failed"), "submit_failed", "reply_submit_failed"),
            "fc": (HTTPException(status_code=503, detail="browser_host_cdp_not_enabled"), "chrome_not_connected", "browser_host_cdp_not_enabled"),
            "ft": (TimeoutError("page.click: Timeout 30000ms exceeded"), "worker_timeout", "TimeoutError"),
            "fu": (ValueError("secret-token=abc user=홍길동"), "unexpected", "ValueError"),
        }
        for prefix, (raised, cause, code) in cases.items():
            ids = [f"{prefix}{i}-d" for i in range(2)]
            for i, draft_id in enumerate(ids):
                self._auto_approved_draft(draft_id, self._review(f"{prefix}{i}", days_ago=0))
            with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
                 patch("main._submit_review_reply_and_sync", side_effect=raised) as submit:
                result = self._collector_run(ids, direct_cdp_wrapper=False)
            posting = result["auto_posting"]
            self.assertEqual(submit.call_count, 1, msg=prefix)
            self.assertEqual(posting["stopped_reason"], "unexpected_error", msg=prefix)
            self.assertEqual(posting["stop_cause"], cause, msg=prefix)
            self.assertEqual(posting["errors"], {code: 1}, msg=prefix)
            sources = [src for stage, src in self._revisions(ids[0]) if stage == v3.AUTO_POST_RESULT_STAGE]
            self.assertEqual(sources, [f"{v3.AUTO_POST_ATTEMPT_SOURCE}:failed:{code}"], msg=prefix)
            self.assertNotIn(v3.AUTO_POST_ATTEMPT_STAGE, [stage for stage, _ in self._revisions(ids[1])], msg=prefix)
        with SessionLocal() as db:
            stored = " ".join(
                f"{r.source} {r.revision_text or ''}" for r in db.query(ReviewReplyDraftRevision).all()
            )
        for leaked in ("Traceback", "Playwright worker task failed", "secret-token", "홍길동"):
            self.assertNotIn(leaked, stored)

    def test_recorded_failure_codes_drop_page_and_exception_text(self) -> None:
        self._config(auto_post=True)
        cases = (
            ("reply_submit_runtime_failed: Playwright worker task failed: locator.fill 홍길동 token=abc123\nTraceback", "reply_submit_runtime_failed"),
            ("reply_submit_failed: 금칙어 '홍길동 010-1234-5678'이 포함되어 등록할 수 없습니다.", "reply_submit_failed"),
            ("mandatory_safety_blocked:SAFETY_GUIDANCE_MISSING,CUSTOMER_BLAME", "mandatory_safety_blocked:SAFETY_GUIDANCE_MISSING,CUSTOMER_BLAME"),
            ("고객 홍길동 님 처리 실패", "http_409"),
        )
        n = 0
        for detail, expected in cases:
            for direct in (True, False):
                n += 1
                draft_id = f"ec{n}-d"
                self._auto_approved_draft(draft_id, self._review(f"ec{n}", days_ago=0))
                with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
                     patch("main._submit_review_reply_and_sync", side_effect=HTTPException(status_code=409, detail=detail)):
                    result = self._collector_run([draft_id], direct_cdp_wrapper=direct)
                self.assertEqual(result["auto_posting"]["errors"], {expected: 1}, msg=(detail, direct))
                sources = [src for stage, src in self._revisions(draft_id) if stage == v3.AUTO_POST_RESULT_STAGE]
                self.assertEqual(sources, [f"{v3.AUTO_POST_ATTEMPT_SOURCE}:failed:{expected}"], msg=(detail, direct))
        with SessionLocal() as db:
            stored = " ".join(f"{r.source} {r.revision_text or ''}" for r in db.query(ReviewReplyDraftRevision).all())
        for leaked in ("홍길동", "token=", "010-1234", "Traceback", "금칙어", "Playwright"):
            self.assertNotIn(leaked, stored)

    def test_post_body_check_worker_failure_stops_as_unverified(self) -> None:
        self._config(auto_post=True)
        for i in range(2):
            self._auto_approved_draft(f"vt{i}-d", self._review(f"vt{i}", days_ago=0))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit, \
             patch("main._verify_review_reply_post_body", side_effect=TimeoutError("read timed out")):
            result = self._collector_run(["vt0-d", "vt1-d"], direct_cdp_wrapper=False)
        posting = result["auto_posting"]
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(posting["stopped_reason"], "post_body_not_verified")
        self.assertEqual(posting["stop_cause"], "post_body_not_verified")
        self.assertEqual(posting["post_body_verified"], 0)
        sources = [src for stage, src in self._revisions("vt0-d") if stage == v3.AUTO_POST_RESULT_STAGE]
        self.assertEqual(len(sources), 1)
        self.assertIn(f"post_body:{v3.POST_BODY_UNVERIFIABLE}:verify_worker_timeout:TimeoutError", sources[0])

    def test_same_collector_scope_rerun_never_resubmits_attempted_draft(self) -> None:
        self._config(auto_post=True)
        unconfirmed = lambda db, *, draft_row, review_row: main.ReviewReplyDraftSubmitResponse(  # noqa: E731
            draft_id=draft_row.draft_id, review_key=draft_row.review_key, status="completed", result_type="submitted",
            detail=f"답글이 등록되었습니다. {main.REVIEW_REPLY_POST_VERIFY_UNCONFIRMED_MARKER}",
        )
        outcomes = {
            "sf": HTTPException(status_code=409, detail="reply_submit_failed"),
            "su": HTTPException(status_code=409, detail="reply_submit_click_uncertain"),
            "sb": self._submitted,
            "sv": unconfirmed,
        }
        for prefix, outcome in outcomes.items():
            draft_id = f"{prefix}-d"
            self._auto_approved_draft(draft_id, self._review(prefix, days_ago=0))
            token = main._register_review_reply_daily_auto_post_scope([draft_id])
            with patch("main._verify_review_reply_post_body", return_value={"state": v3.POST_BODY_UNVERIFIABLE, "reason": "x", "body": None}), \
                 patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
                 patch("main._submit_review_reply_and_sync", side_effect=outcome) as submit:
                self._collector_run([draft_id], token)
                again = self._collector_run([draft_id], token)
                third = self._collector_run([draft_id])
            self.assertEqual(submit.call_count, 1, msg=prefix)
            for rerun in (again, third):
                self.assertEqual(rerun["auto_posting"]["candidates"], 0, msg=prefix)
                self.assertEqual(rerun["auto_posting"]["posted"] + rerun["auto_posting"]["failed"], 0, msg=prefix)

    def test_attempt_left_by_interrupted_run_is_not_resubmitted(self) -> None:
        # Process stopped after the attempt row was committed and before any outcome was recorded.
        self._config(auto_post=True)
        self._auto_approved_draft("ir-d", self._review("ir", days_ago=0))
        token = main._register_review_reply_daily_auto_post_scope(["ir-d"])
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "ir-d").one()
            main._record_review_reply_auto_post_attempt(
                db, row, stage=v3.AUTO_POST_ATTEMPT_STAGE, source=v3.AUTO_POST_ATTEMPT_SOURCE
            )
            db.commit()
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            result = self._collector_run(["ir-d"], token)
        submit.assert_not_called()
        self.assertEqual(result["auto_posting"]["candidates"], 0)

    def test_second_posting_run_is_refused_while_one_is_running(self) -> None:
        self._config(auto_post=True)
        for i in range(2):
            self._auto_approved_draft(f"cc{i}-d", self._review(f"cc{i}", days_ago=0))
        token = main._register_review_reply_daily_auto_post_scope(["cc0-d", "cc1-d"])
        concurrent: list[dict] = []

        def submit_while_second_run_arrives(db, *, draft_row, review_row):
            if not concurrent:
                with SessionLocal() as other_db:
                    concurrent.append(main._review_reply_daily_auto_post(
                        other_db, cdp_url_override=self.CLIENT_CDP, draft_ids_override=["cc0-d", "cc1-d"]
                    ))
            return self._submitted(db, draft_row=draft_row, review_row=review_row)

        with patch("main._verify_review_reply_post_body", return_value={"state": v3.POST_BODY_EXACT_MATCH, "reason": "", "body": None}), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main.time.sleep"), \
             patch("main._submit_review_reply_and_sync", side_effect=submit_while_second_run_arrives) as submit:
            first = self._collector_run(["cc0-d", "cc1-d"], token)
        self.assertEqual(concurrent[0]["stopped_reason"], "auto_post_already_running")
        self.assertEqual(concurrent[0]["posted"] + concurrent[0]["failed"], 0)
        self.assertEqual(first["auto_posting"]["posted"], 2)
        self.assertEqual(submit.call_count, 2)
        self.assertFalse(main.REVIEW_REPLY_DAILY_AUTO_POST_RUN_LOCK.locked())


class AiReviewParseTest(unittest.TestCase):
    def test_only_clean_pass_passes(self) -> None:
        cases = (
            ('{"verdict": "PASS", "codes": [], "reason": "문제 없음"}', v3.AI_REVIEW_PASS, []),
            ('```json\n{"verdict": "pass", "codes": []}\n```', v3.AI_REVIEW_PASS, []),
            ('{"verdict": "PASS", "codes": ["TONE"]}', v3.AI_REVIEW_HOLD, ["TONE"]),
            ('{"verdict": "HOLD", "codes": ["UNVERIFIED_EFFICACY", "NEW_CODE"]}', v3.AI_REVIEW_HOLD, ["OTHER", "UNVERIFIED_EFFICACY"]),
            ('{"verdict": "HOLD"}', v3.AI_REVIEW_HOLD, ["OTHER"]),
            ('{"verdict": "MAYBE", "codes": []}', v3.AI_REVIEW_UNAVAILABLE, []),
            ("PASS", v3.AI_REVIEW_UNAVAILABLE, []),
            ("[]", v3.AI_REVIEW_UNAVAILABLE, []),
            ("", v3.AI_REVIEW_UNAVAILABLE, []),
            (None, v3.AI_REVIEW_UNAVAILABLE, []),
        )
        for content, verdict, codes in cases:
            result = v3.parse_ai_review_response(content)
            self.assertEqual((result["verdict"], result["codes"]), (verdict, codes), msg=content)

    def test_batch_response_missing_items_are_unavailable(self) -> None:
        parsed = v3.parse_ai_review_batch_response(
            '{"items":[{"id":"d1","verdict":"PASS","codes":[],"reason":"ok"}]}',
            ["d1", "d2"],
        )
        self.assertEqual(parsed["d1"]["verdict"], v3.AI_REVIEW_PASS)
        self.assertEqual(parsed["d2"]["verdict"], v3.AI_REVIEW_UNAVAILABLE)

    def test_generation_prompt_routes_hard_questions_to_cs_center(self) -> None:
        msgs = v3.build_messages(
            product_title="헤나", rating=4, option_text=None, review_text="탈색한 머리인데 브라운으로 하려면 어떻게 하나요?",
            guide={"facts": [], "rules": []}, examples=[],
        )
        self.assertIn(f"고객센터({v3.COMPANY_PHONE_NUMBER})", msgs[0]["content"])
        self.assertNotIn(v3.CS_CENTER_HOURS, msgs[0]["content"] + msgs[1]["content"])
        self.assertIn("[개별 상담 안내]", msgs[1]["content"])
        long_review = "염색 잘 됐어요. 색이 자연스럽고 냄새도 없어서 만족합니다. " * 6
        for review, expected in (
            ("향이 은은하고 좋아요.", ""),
            (long_review, ""),
            ("사용 후 바로 샴푸해도 되나요?", v3.CS_KIND_QUESTION),
            ("원래 이런 거 맞지요", v3.CS_KIND_QUESTION),
            ("생각보다 색이 너무 빨갛게 나왔어요", v3.CS_KIND_COLOR_MISMATCH),
            ("펌한 머리인데 써도 될까요?", v3.CS_KIND_COMPLEX_HAIR),
            ("붉은기가 올라와서 어떻게 더 어둡게 잡아야하나 고민되네요", v3.CS_KIND_COMPLEX_HAIR),
            ("염색이 잘 안 돼요", v3.CS_KIND_DYE_FAILURE),
        ):
            self.assertEqual(v3.cs_guidance_kind(review), expected, msg=review)
        self.assertFalse(v3.needs_cs_center_guidance("사용 후 바로 샴푸해도 되나요?"))
        self.assertTrue(v3.needs_cs_center_guidance("생각보다 색이 너무 빨갛게 나왔어요"))
        question = v3.build_messages(
            product_title="헤나", rating=5, option_text=None, review_text="사용 후 바로 샴푸해도 되나요?",
            guide={"facts": [], "rules": []}, examples=[],
        )
        self.assertIn("[질문 답변 안내]", question[1]["content"])
        self.assertIn("공식 사용가이드 항목이 없습니다", question[1]["content"])
        self.assertNotIn("[개별 상담 안내]", question[1]["content"])
        answerable = v3.build_messages(
            product_title="헤나", rating=5, option_text=None, review_text="사용 후 바로 샴푸해도 되나요?",
            guide={"facts": [{"unitKey": "html:faq:rinse-shampoo", "text": "샴푸는 다음 날"}], "rules": []}, examples=[],
        )
        self.assertIn("직접 간결하게 답하고, 고객센터는 안내하지 마세요", answerable[1]["content"])
        for review, expected in (
            ("빨갛게는 되는데 브라운으로 한번 더 하는데도 빨갛기만 해요", True),
            ("염색이 잘 안 돼요", True),
            ("색이 금방 빠져요", True),
            ("색조절에 실패했어요", True),
            ("흰머리가 그대로예요", True),
            ("염색 잘 됐어요. 색이 예뻐요", False),
            ("냄새 안 나고 좋아요", False),
        ):
            self.assertEqual(v3.is_dye_failure_complaint(review), expected, msg=review)
        dye = v3.build_messages(
            product_title="헤나", rating=2, option_text=None, review_text="염색이 잘 안 돼요",
            guide={"facts": [], "rules": []}, examples=[],
        )
        self.assertIn("[염색 불만 상담 안내]", dye[1]["content"])
        self.assertNotIn("[개별 상담 안내]", dye[1]["content"])
        for satisfied in ("향이 은은하고 좋아요.", long_review):
            short = v3.build_messages(
                product_title="헤나", rating=5, option_text=None, review_text=satisfied,
                guide={"facts": [], "rules": []}, examples=[],
            )
            self.assertNotIn(v3.COMPANY_PHONE_NUMBER, short[1]["content"])
            self.assertNotIn("상담 안내]", short[1]["content"])

    def test_source_round_trip(self) -> None:
        self.assertTrue(v3.ai_review_passed(v3.ai_review_source({"verdict": "PASS", "codes": [], "reason": "ok"}, "gpt-5.5")))
        self.assertFalse(v3.ai_review_passed(v3.ai_review_source({"verdict": "HOLD", "codes": ["OTHER"]}, "gpt-5.5")))
        self.assertFalse(v3.ai_review_passed(v3.ai_review_source({"verdict": "UNAVAILABLE"}, "gpt-5.5")))
        self.assertFalse(v3.ai_review_passed(None))

    def test_messages_carry_review_reply_guide_and_phone_rule(self) -> None:
        msgs = v3.build_ai_review_messages(
            product_title="헤나", rating=5, option_text="브라운", review_text="붉은색 눌러 주려고 구입함",
            reply_text="붉은색을 원하셔서 구매하셨다니 기쁩니다.", guide={"facts": []},
        )
        self.assertIn(v3.COMPANY_PHONE_NUMBER, msgs[0]["content"])
        self.assertIn(v3.CS_CENTER_HOURS, msgs[0]["content"])
        self.assertIn("INTENT_REVERSAL", msgs[0]["content"])
        self.assertIn("붉은색 눌러 주려고 구입함", msgs[1]["content"])
        self.assertIn("공식 가이드 항목 없음", msgs[1]["content"])


class _FakeResp:
    def __init__(self, status: int, body: object):
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class AiReviewCallTest(unittest.TestCase):
    REVIEW = type("R", (), {
        "product_url": "https://smartstore.naver.com/testmall/products/9001", "product_title": "헤나",
        "option_text": None, "review_text": "향이 좋아요", "rating": 5.0,
    })()

    def _call(self, resp=None, *, key="sk-test", exc=None):
        sent: list[dict] = []

        def post(*, api_key, payload, timeout):
            sent.append(payload)
            if exc is not None:
                raise exc
            return resp

        with patch("main._get_api_setting", return_value=key), \
             patch("main._review_reply_product_title", return_value="헤나"), \
             patch("main.review_reply_v3.load_guide_units", return_value=[]), \
             patch("main._build_review_reply_feedback_rules", return_value=[]), \
             patch("main._post_openai_chat_completion_compatible", side_effect=post):
            return main._review_reply_ai_review(None, review_row=self.REVIEW, draft_text=CLEAN_REPLY), sent

    def test_pass_uses_fixed_reviewer_model(self) -> None:
        body = {"model": "gpt-5.5-2026-04-23", "choices": [{"message": {"content": '{"verdict":"PASS","codes":[],"reason":"ok"}'}}]}
        result, sent = self._call(_FakeResp(200, body))
        self.assertEqual((result["verdict"], result["model"]), (v3.AI_REVIEW_PASS, "gpt-5.5-2026-04-23"))
        self.assertEqual(sent[0]["model"], v3.AI_REVIEW_MODEL)
        self.assertNotIn("temperature", sent[0])
        self.assertEqual(sent[0]["response_format"], {"type": "json_object"})

    def test_failures_are_unavailable_not_pass(self) -> None:
        for kwargs, reason in (
            ({"resp": _FakeResp(503, {})}, "http_503"),
            ({"resp": _FakeResp(200, ValueError("bad"))}, "response_parse_failed"),
            ({"resp": _FakeResp(200, {"choices": [{"message": {"content": "좋습니다"}}]})}, "response_not_json"),
            ({"exc": TimeoutError()}, "request_failed:TimeoutError"),
            ({"key": ""}, "openai_key_missing"),
        ):
            result, _ = self._call(**kwargs)
            self.assertEqual((result["verdict"], result["reason"]), (v3.AI_REVIEW_UNAVAILABLE, reason), msg=reason)


class PostBodyClassificationTest(unittest.TestCase):
    TEXT = "안녕하세요 고객님, 소중한 리뷰 감사합니다."

    def test_classification(self) -> None:
        cases = (
            ({"read_ok": True, "row_count": 1, "body": self.TEXT}, v3.POST_BODY_EXACT_MATCH, "exact"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT.replace(" ", "  ") + "\n"}, v3.POST_BODY_EXACT_MATCH, "whitespace_only"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT.replace(", ", ",\n")}, v3.POST_BODY_EXACT_MATCH, "whitespace_only"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT.replace("감사합니다", "감사 합니다")}, v3.POST_BODY_CONTENT_MISMATCH, "body_differs"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT.replace("소중한 리뷰", "소중한리뷰")}, v3.POST_BODY_CONTENT_MISMATCH, "body_differs"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT + " 추가"}, v3.POST_BODY_CONTENT_MISMATCH, "body_differs"),
            ({"read_ok": True, "row_count": 2, "body": self.TEXT}, v3.POST_BODY_WRONG_REVIEW, "search_rows_2"),
            ({"read_ok": False, "reason": "reply_field_empty"}, v3.POST_BODY_UNVERIFIABLE, "reply_field_empty"),
            ({}, v3.POST_BODY_UNVERIFIABLE, "body_not_read"),
        )
        for read, state, reason in cases:
            result = v3.classify_post_body(self.TEXT, read)
            self.assertEqual((result["state"], result["reason"]), (state, reason), msg=read)

    def test_68_audit_comparison_is_reproduced(self) -> None:
        # Same rule the 68-post audit applied: exact text, whitespace-insensitive, one search row.
        for text in (CLEAN_REPLY, "안녕하세요, 고객님! 염색이 잘 되셨다니 기쁩니다.\n감사합니다!"):
            self.assertEqual(
                v3.classify_post_body(text, {"read_ok": True, "row_count": 1, "body": text})["state"],
                v3.POST_BODY_EXACT_MATCH,
            )

    def test_body_read_failure_is_unverifiable_not_post_failure(self) -> None:
        review_row = type("R", (), {"review_id_original": "5080000000"})()
        with patch("main._read_seller_center_reply_body", return_value={"read_ok": False, "reason": "seller_review_page_not_open"}):
            result = main._verify_review_reply_post_body(review_row, self.TEXT)
        self.assertEqual(result["state"], v3.POST_BODY_UNVERIFIABLE)
        self.assertEqual(result["reason"], "seller_review_page_not_open")


class SellerCenterReadinessTest(unittest.TestCase):
    def test_readiness_reports_reason_without_raising(self) -> None:
        with patch("main._pw_in_worker_thread", return_value=True), patch("main._playwright_enabled", return_value=False):
            self.assertEqual(main._review_reply_seller_center_ready(), {"ready": False, "reason": "playwright_disabled"})
        with patch("main._pw_in_worker_thread", return_value=True), patch("main._playwright_enabled", return_value=True), \
             patch("main._use_host_chrome", return_value=True), patch("main._ensure_pw_context", return_value=object()), \
             patch("main._pw_runtime_mode", return_value="host_cdp"), \
             patch("main._pw_new_page", side_effect=HTTPException(status_code=503, detail="seller_review_page_not_open")):
            # Archived 2026-12-18: patched _require_existing_seller_review_page; readiness now opens the page itself.
            self.assertEqual(
                main._review_reply_seller_center_ready(), {"ready": False, "reason": "seller_review_page_not_open"}
            )
        with patch("main._pw_in_worker_thread", return_value=True), patch("main._playwright_enabled", return_value=True), \
             patch("main._use_host_chrome", return_value=True), patch("main._ensure_pw_context", return_value=object()), \
             patch("main._pw_runtime_mode", return_value="host_cdp"), \
             patch("main._find_existing_seller_review_page", return_value=object()), \
             patch("main._ensure_smartstore_review_management_page", return_value=None):
            self.assertEqual(
                main._review_reply_seller_center_ready(), {"ready": True, "reason": "ok", "opened_review_page": False}
            )


class _FakeLocator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector
        self.first = self

    def click(self, timeout=None):
        if self.selector == "editor" and self.page.fail == "editor_click":
            raise RuntimeError("editor click")
        if self.selector == "submit":
            self.page.submit_clicks += 1
            if self.page.fail == "submit_click":
                raise RuntimeError("submit click")

    def press(self, *_a, **_k):
        return None

    def fill(self, *_a, **_k):
        if self.page.fail == "input":
            raise RuntimeError("fill")

    def blur(self, *_a, **_k):
        return None


class FakeEditorPage(FakeSubmitPage):
    def __init__(self, fail: str):
        super().__init__()
        self.fail = fail
        self.submit_clicks = 0

    def evaluate(self, script, _payload=None):
        return {"ok": True, "editor_selector": "editor", "submit_selector": "submit"}

    def locator(self, selector):
        return _FakeLocator(self, selector)


class SubmitStageCodeTest(_DbTestBase):
    def _run(self, page: FakeEditorPage, applied: dict, key_suffix: str):
        key = self._review(f"stage-{key_suffix}")
        with SessionLocal() as db:
            review_row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == key).one()

        def type_text(*_a, **_k):
            if page.fail == "input":
                raise RuntimeError("type")

        with patch("main._playwright_enabled", return_value=True), patch("main._use_host_chrome", return_value=True), \
             patch("main._pw_in_worker_thread", return_value=True), patch("main._ensure_pw_context", return_value=object()), \
             patch("main._pw_runtime_mode", return_value="host_cdp"), \
             patch("main._require_existing_seller_review_page", return_value=page), \
             patch("main._ensure_smartstore_review_management_page", return_value=None), \
             patch("main._seller_center_review_comment_state", return_value={"state": v3.SELLER_CENTER_NOT_REPLIED}), \
             patch("main._open_seller_center_review_detail_modal", return_value=True), \
             patch("main._type_reply_text_into_editor", side_effect=type_text), \
             patch("main._wait_for_reply_text_applied", return_value=applied), \
             patch("main._wait_for_review_reply_submit_confirmation", return_value={"state": "success"}), \
             patch("main._close_existing_seller_center_review_detail_modal", return_value=None):
            try:
                return main._submit_review_reply_via_browser(review_row, "안녕하세요 고객님, 감사합니다.")
            except HTTPException as exc:
                return exc

    def test_each_step_has_distinct_code(self) -> None:
        ok = {"ok": True, "value": "안녕하세요 고객님, 감사합니다.", "counter": 16}
        for idx, (fail, applied, code) in enumerate((
            ("editor_click", ok, "reply_editor_click_failed"),
            ("input", ok, "reply_text_input_failed"),
            ("", {"ok": False, "value": "", "counter": 0}, "reply_text_not_applied"),
            ("submit_click", ok, "reply_submit_click_uncertain"),
        )):
            page = FakeEditorPage(fail)
            result = self._run(page, applied, str(idx))
            self.assertIsInstance(result, HTTPException, msg=code)
            self.assertEqual(result.detail, code)
            self.assertIsNone(main._classify_review_reply_terminal_failure(result))
            if code == "reply_text_not_applied":
                self.assertEqual(result.headers["X-Reply-Apply-State"], "value_length=0;expected_length=17;counter=0")
                self.assertEqual(page.submit_clicks, 0)

    def test_successful_steps_still_submit_once(self) -> None:
        page = FakeEditorPage("")
        result = self._run(page, {"ok": True, "value": "안녕하세요 고객님, 감사합니다.", "counter": 16}, "ok")
        self.assertIsInstance(result, dict)
        self.assertEqual(page.submit_clicks, 1)


SENSITIVE_POSTED_CASES = (
    ("5080794422", "아주 좋아요 임산부라 구매했어요",
     "안녕하세요, 고객님! 저희 제품을 구매해 주셔서 진심으로 감사합니다. 임산부이신 고객님께서 안전하고 건강한 제품을 선택하신 것에 대해 매우 기쁘게 생각합니다. 앞으로도 만족스러운 사용 경험이 되시길 바랍니다. 좋은 하루 되세요!",
     {"pregnancy_or_nursing", "PREGNANCY_MENTION"}),
    ("5080639961", "머리카락이 가늘고 숱이 많지 않았는데 사용 후 머리카락도 굵어지고 숱도 많아졌어요.",
     "안녕하세요! 소중한 리뷰 남겨주셔서 감사합니다. 머리카락이 굵어지고 숱이 많아졌다는 말씀에 정말 기쁩니다. 고객님께서 만족하신 것 같아 저희도 큰 보람을 느낍니다. 앞으로도 좋은 제품으로 함께할 수 있기를 바랍니다. 감사합니다!",
     {"hair_loss_or_growth", "UNVERIFIED_EFFICACY"}),
    ("5080322560", "이거 쓰면서 지루성 탈모, 비듬 다 고침 색보정 역할이라 블랙이 되진않아도 하얀 새치가 브라운으로 보정되니 새치가없어보입니다 머리숱을 지켜내는것만으로 감사",
     "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 새치가 브라운으로 보정되어 만족스러운 결과를 얻으셨다니 저희도 기쁩니다. 머리숱을 지켜내는 데 도움이 되었다니 정말 다행입니다. 앞으로도 건강한 모발 관리에 도움이 되길 바랍니다. 감사합니다!",
     {"hair_loss_or_growth", "UNVERIFIED_EFFICACY"}),
    ("5080648018", "우선, 염색은 그래도 잘 되었음, 머리결도 좋구~~ 단지, 염색하는 시간이 넘 오래걸리고 ,, 풀냄새가 너무나서,, 머리가아픔ㅋ",
     "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 염색 결과에 만족하셨다니 기쁩니다. 다만, 염색 시간과 풀 냄새로 불편함을 느끼셨다니 안타깝습니다. 천연 성분으로 인해 냄새가 날 수 있지만, 시간이 지나면 완화될 수 있습니다. 앞으로도 좋은 제품으로 보답할 수 있도록 노력하겠습니다. 감사합니다.",
     {"body_reaction", "SAFETY_GUIDANCE_MISSING"}),
    ("5081023273", "붉은색 눌러 주려고 구입함",
     "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 붉은색을 원하셔서 구매하셨다니, 고객님의 기대에 부응할 수 있도록 최선을 다하겠습니다. 사용하시면서 궁금한 점이나 추가로 필요한 정보가 있으시면 언제든지 문의해 주세요. 감사합니다.",
     {"INTENT_REVERSAL_RISK"}),
    ("5080190901", "두번째 구입입니다 일반염색후 시일 지나면 안예쁘게 탈색되는 현상이 없어요",
     "안녕하세요, 고객님! 두 번째 구매에 대한 소중한 리뷰 감사드립니다. 일반 염색 후에도 색상이 잘 유지되어 만족하신 것 같아 기쁩니다. 앞으로도 저희 제품을 통해 좋은 경험을 이어가시길 바랍니다. 감사합니다!",
     {"COMPARISON_NEEDS_REVIEW"}),
)

# Owner 2026-12-10 (OPC-20261210-REPLY-RULES line 3, HV21): usage advice no longer needs a human check, so this posted case
# moved out of SENSITIVE_POSTED_CASES; the rule check now only notes it.
USAGE_ADVICE_POSTED_CASES = (
    ("5080467318", "시간이 오래걸려 별 하나를 뺐어요. 머리결은 한번만 해도 많이 개선이 되서 만족합니다. 갈색과 레드를 섞어서 한번에 하는것은 색이 잘 안나오니 불편하더라도 레드후 브라운염색을 해야 제대로 색이 나옵니다",
     "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 머리결 개선에 만족하셨다니 기쁩니다. 색상 조합에 대한 조언도 감사드리며, 레드와 브라운의 비율을 조정해 보시면 더 나은 결과를 얻으실 수 있을 것입니다. 사용 중 궁금한 점이 있으시면 언제든지 문의해 주세요. 좋은 하루 되세요!",
     {"USAGE_ADVICE_NEEDS_REVIEW"}),
)

NEGATED_REACTION_POSTED_CASES = (
    ("두피가 민감한 데 아픈 것도 없고 자연스러워요",
     "안녕하세요 고객님! 두피가 민감하신데도 불구하고 저희 헤나 염색약이 편안하게 사용되었다니 정말 기쁩니다. 자연스러운 색감이 마음에 드셨다니 다행입니다. 앞으로도 좋은 제품으로 보답할 수 있도록 노력하겠습니다. 감사합니다."),
    ("샤워후에 몸에 바르고 있는데 흡수력 진짜입니다 요즘같이 건조할때 가렵지 않고 좋아요",
     "안녕하세요 고객님! 호호바오일을 사용해 주셔서 감사합니다. 흡수력이 뛰어나고 건조한 날씨에도 가렵지 않다는 말씀에 저희도 기쁩니다. 앞으로도 고객님의 피부에 도움이 되길 바라며, 좋은 하루 되세요!"),
    ("자극적이지않아서 좋아요. 재구매합니다",
     "안녕하세요, 고객님! 소중한 후기 남겨주셔서 감사합니다. 자극이 없어서 만족하셨다니 정말 기쁘네요. 앞으로도 편안하게 사용하시면서 좋은 경험 이어가시길 바랍니다. 감사합니다!"),
    ("걱정하면서 했는데 생각보다 색깔 마음에 들어요 8*2로 했는데 진갈색톤 피부자극없는거 같아서 다행임",
     "안녕하세요, 고객님! 저희 수자타 헤나 염색약을 사용해주시고 소중한 리뷰 남겨주셔서 감사합니다. 색상이 마음에 드셨다니 정말 기쁩니다. 피부 자극이 없었다고 하셔서 저희도 안심이 되네요. 앞으로도 건강한 염색 경험하시길 바랍니다. 감사합니다!"),
    ("머리가 아프지 않고 냄새도 순해요", CLEAN_REPLY),
)


class SensitiveAutoApproveTest(unittest.TestCase):
    def _evaluate(self, review: str, reply: str, rating: float = 5.0) -> dict:
        return v3.evaluate_auto_approve(
            rating=rating, review_text=review, draft_text=reply, draft_status="generated", prompt_version=v3.PROMPT_VERSION
        )

    def test_flagged_posted_replies_are_held_for_admin(self) -> None:
        for review_id, review, reply, expected in SENSITIVE_POSTED_CASES:
            result = self._evaluate(review, reply)
            self.assertFalse(result["eligible"], msg=review_id)
            codes = set(result["sensitive"]) | set(result["quality"]["blocking"])
            self.assertTrue(expected <= codes, msg=f"{review_id}: {codes}")

    def test_sensitive_review_blocks_even_with_clean_reply(self) -> None:
        for review in ("임신 중이라 천연 제품 찾다가 샀어요", "수유 중에도 써도 되나요", "탈모가 심해서 샀어요", "냄새 때문에 두통이 왔어요"):
            result = self._evaluate(review, CLEAN_REPLY)
            self.assertFalse(result["eligible"], msg=review)
            self.assertIn("sensitive_review", result["reasons"])

    def test_negated_reactions_stay_eligible(self) -> None:
        for review, reply in NEGATED_REACTION_POSTED_CASES:
            result = self._evaluate(review, reply)
            self.assertEqual(result["sensitive"], [], msg=review)
            self.assertTrue(result["eligible"], msg=f"{review}: {result['reasons']} {result['quality']['blocking']}")

    def test_additional_reference_cases_current_state(self) -> None:
        held = self._evaluate(
            "아주 좋아요 임산부라 구매했어요",
            "안녕하세요, 고객님! 소중한 후기 남겨주셔서 감사합니다. 임산부이신데 저희 제품을 선택해 주셔서 정말 기쁩니다. 앞으로도 안전하고 좋은 제품으로 고객님의 기대에 부응할 수 있도록 노력하겠습니다. 좋은 하루 되세요!",
        )
        self.assertFalse(held["eligible"])  # 5080794814
        self.assertIn("PREGNANCY_MENTION", held["quality"]["blocking"])
        # 5080643337: CS phone number in the reply is not a safety check; it stays eligible and is left to admin review.
        phone = self._evaluate(
            "늘 사용하는 제품입니다.",
            "안녕하세요, 고객님. 소중한 리뷰 남겨주셔서 감사합니다. 늘 사용하시는 제품이라니 정말 기쁩니다. 사용하시면서 느끼신 점이나 추가로 공유하고 싶으신 내용이 있으시면 언제든지 고객센터(02-455-1991)나 Q&A로 문의해 주세요. 앞으로도 좋은 제품으로 보답하겠습니다. 감사합니다.",
        )
        self.assertTrue(phone["eligible"], msg=phone["reasons"])

    def test_guide_usage_advice_is_a_warning_only(self) -> None:
        for review_id, review, reply, code in USAGE_ADVICE_POSTED_CASES:
            quality = v3.check_reply_quality(reply, review)
            self.assertNotIn("USAGE_ADVICE_NEEDS_REVIEW", quality["blocking"], msg=review_id)
            self.assertIn("USAGE_ADVICE_NEEDS_REVIEW", quality["warnings"], msg=review_id)

    def test_known_false_positives_current_state(self) -> None:
        # Normal replies currently routed to admin review (observed, not relaxed in this release).
        cases = (
            ("5081053137", "염색약 순하고 어렵지않게 잘했는데요 색조절에 실패했어요 1대1정도 섞으니 일케됏어요",
             "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 1대1 비율로 섞으셨다면, 붉은색이 강조될 수 있습니다. 브라운 8: 레드 2 비율로 조절해 보시면 더 원하는 색상을 얻으실 수 있을 거예요. 감사합니다!",
             "USAGE_ADVICE_NEEDS_REVIEW"),
        )
        # Archived 2026-12-10: this case was routed to admin review (blocking). Since OPC-20261210-REPLY-RULES line 3 (HV21)
        # guide ratio advice (2:8) is a warning only.
        for review_id, review, reply, code in cases:
            result = self._evaluate(review, reply)
            self.assertEqual(result["sensitive"], [], msg=review_id)
            self.assertNotIn(code, result["quality"]["blocking"], msg=review_id)
            self.assertIn(code, result["quality"]["warnings"], msg=review_id)
        # Restating the customer's own comparison is allowed.
        restated = (
            ("5081260767", "여러 헤나 중 두 번째 구매인데, 다른 헤나보다 색이 예쁘게 들어서 다른 사람들이 예쁘다고 난리네요. 색이 너무 튀지 않아 좋아요.",
             "안녕하세요, 고객님. 다른 헤나보다 색이 자연스럽고 예쁘게 나왔다고 느끼셨다니 정말 기쁩니다. 주변에서도 예쁘다는 칭찬을 들으셨다니 더욱 반갑네요. 소중한 후기 감사합니다."),
            ("5080652867", "늘 사용하는 제품이예요. 잠시 다른 제품 사용 해 보았는데 역시 수자타가 저에게는 최고네요.",
             "안녕하세요, 고객님! 저희 제품을 늘 애용해 주셔서 정말 감사합니다. 다른 제품을 사용해 보셨다가 다시 수자타로 돌아오신 것에 기쁘게 생각합니다. 좋은 하루 되세요!"),
        )
        for review_id, review, reply in restated:
            self.assertNotIn("COMPARISON_NEEDS_REVIEW", self._evaluate(review, reply)["quality"]["blocking"], msg=review_id)
        # 2d745a3: restating the customer's own choice is allowed; the reply makes no seller safety/superiority claim.
        chosen = self._evaluate(
            "몇년째 이것만 쓰고있습니다. 화학제품과 달리 순하고 좋아요. 다만 두번씩 염색하기 좀 힘드네요.",
            "안녕하세요, 고객님! 몇 년째 저희 제품을 사랑해주셔서 정말 감사드립니다. 화학 제품 대신 천연 염색약을 선택해주신 점에 대해 기쁘게 생각하며, 염색 과정이 조금 힘드셨다는 말씀도 잘 들었습니다. 감사합니다!",
        )
        self.assertEqual(chosen["sensitive"], [], msg="5080683538")
        self.assertNotIn("COMPARISON_NEEDS_REVIEW", chosen["quality"]["blocking"], msg="5080683538")
        self.assertTrue(chosen["eligible"], msg=f"5080683538: {chosen['reasons']} {chosen['quality']['blocking']}")

    def test_comparison_restatement_vs_seller_claim_matrix(self) -> None:
        comparing = "몇년째 이것만 쓰고있습니다. 화학제품과 달리 순하고 좋아요. 다만 두번씩 염색하기 좀 힘드네요."
        general = "염색 잘 됐어요. 색도 예쁘고 좋아요."
        itchy = "다른 제품은 가려웠는데 이건 가려움이 없어서 계속 써요."
        allowed = (
            (comparing, "안녕하세요, 고객님. 화학제품과 달리 순하게 느끼셨다니 기쁩니다. 두 번 염색이 번거로우셨다는 말씀도 잘 들었습니다. 감사합니다."),
            (comparing, "안녕하세요, 고객님. 오랫동안 화학 제품 대신 저희 헤나를 써 주셨다니 감사합니다. 번거로우셨던 점도 잘 알겠습니다."),
            (comparing, "안녕하세요, 고객님. 일반 염색약보다 순하게 느끼셨다니 기쁩니다. 감사합니다."),
            (comparing, "안녕하세요, 고객님. 화학 염색약 대신 저희 헤나를 계속 선택해 주셔서 감사합니다."),
            (itchy, "안녕하세요, 고객님. 다른 제품과 달리 가려움이 없으셨다니 다행입니다. 감사합니다."),
            (itchy, "안녕하세요, 고객님. 다른 제품 쓰실 때 불편하셨는데 편하게 쓰고 계시다니 다행입니다. 감사합니다."),
            (general, "안녕하세요, 고객님. 다른 제품도 함께 사랑해 주셔서 감사합니다."),
        )
        for review, reply in allowed:
            result = self._evaluate(review, reply)
            self.assertNotIn("COMPARISON_NEEDS_REVIEW", result["quality"]["blocking"], msg=reply)
            if review != itchy:  # itching is a sensitive review held by the safety-guidance rule, not this one
                self.assertTrue(result["eligible"], msg=f"{reply}: {result['reasons']} {result['quality']['blocking']}")
        blocked = (
            (comparing, "안녕하세요, 고객님. 저희 헤나는 화학 염색약과 달리 순하고 안전한 제품입니다. 감사합니다."),
            (comparing, "안녕하세요, 고객님. 일반 염색약과 달리 화학 성분이 없어 두피에 안전합니다. 감사합니다."),
            (comparing, "안녕하세요, 고객님. 헤나는 일반 염색약보다 훨씬 순하고 두피에 부담이 없습니다. 감사합니다."),
            (comparing, "안녕하세요, 고객님. 시중 염색약보다 자극이 적어 안심하고 쓰실 수 있습니다. 감사합니다."),
            (comparing, "안녕하세요, 고객님. 화학 염색약은 두피를 상하게 하지만 저희 제품은 그렇지 않습니다. 감사합니다."),
            (comparing, "안녕하세요, 고객님. 화학제품 대신 선택해주셔서 감사합니다. 화학 염색약보다 저희 제품이 훨씬 안전합니다."),
            (general, "안녕하세요, 고객님. 저희 헤나는 화학 염색약과 달리 순하고 안전한 제품입니다. 감사합니다."),
            (general, "안녕하세요, 고객님. 일반 염색약보다 두피에 훨씬 안전합니다. 감사합니다."),
            (general, "안녕하세요, 고객님. 타사 제품보다 발색이 더 오래가는 제품입니다. 감사합니다."),
            # Same-meaning variants of the three claims that used to pass.
            (comparing, "안녕하세요, 고객님. 시판 염색약보다 자극이 덜해서 안심하셔도 됩니다. 감사합니다."),
            (comparing, "안녕하세요, 고객님. 시중 제품들보다 훨씬 순해요. 감사합니다."),
            (comparing, "안녕하세요, 고객님. 다른 염색약과 비교해 두피 부담이 적습니다. 감사합니다."),
            (general, "안녕하세요, 고객님. 타 브랜드 제품보다 색이 오래 유지됩니다. 감사합니다."),
            (general, "안녕하세요, 고객님. 일반 헤나보다 발색이 더 선명합니다. 감사합니다."),
            (general, "안녕하세요, 고객님. 합성 염모제와 달리 두피에 무해합니다. 감사합니다."),
            (general, "안녕하세요, 고객님. 화학 성분이 없어 시중 염색약보다 안심하고 쓰실 수 있어요. 감사합니다."),
            (general, "안녕하세요, 고객님. 다른 브랜드 헤나보다 더 좋은 원료를 씁니다. 감사합니다."),
            (itchy, "안녕하세요, 고객님. 저희 제품은 다른 제품과 달리 가려움이 없는 안전한 제품입니다. 감사합니다."),
        )
        passed_through = [
            f"{reply} | review={review}" for review, reply in blocked if self._evaluate(review, reply)["eligible"]
        ]
        self.assertEqual(passed_through, [])

    def test_low_ratings_remain_blocked(self) -> None:
        for rating, reason in ((3.0, "rating_requires_admin_review"), (2.0, "rating_requires_admin_direct"), (1.0, "rating_requires_admin_direct")):
            result = self._evaluate("향이 은은하고 좋아요.", CLEAN_REPLY, rating=rating)
            self.assertIn(reason, result["reasons"])


# Feedback lines as stored on NAS (review_reply_feedback_knowledge, 5 active rows, 2026-04).
NAS_FEEDBACK_RULES = [
    "- 문제: 늘 사용하던 제품입니다. => 늘 사용하시던 제품인데 만족을 드리지 못한 점 있다면 죄송합니다. / 재발 방지: 리뷰 내용은 불만족하다는 내용이 없음.",
    "- 문제: 다른 제품(타사의 제품) 사용 시 가려움이 있어서 이 제품(자사의 제품)을 계속 사용하고 있다는 리뷰 / 재발 방지: 전체 내용의 흐름을 분석한다.",
    "- 문제: 색상 조합의 문제점 - 4:6은 붉은색을 줄이고 브라운을 진하게 톤업을 하기 위한 배합 비율이 아니다. 진한 배합비율은 브라운 8: 레드 2이다"
    " / 재발 방지: 색상 조합의 문제점 - 4:6은 붉은색을 줄이고 브라운을 진하게 톤업을 하기 위한 배합 비율이 아니다. 진한 배합비율은 브라운 8: 레드 2이다.",
]
# Reviews from the 2026-10-21 AI review job (job 1b652cebcc3c25be) that were held.
HOLD_STAIN_REVIEW = "재구매하여 사용하고 있어요. 염색 후 피부에 이염이 있는데 몇번 감으니 없어지긴 하네요."
HOLD_RATIO_REVIEW = "레드랑 브라운이랑 7:3? 8:2? 섞고 3시간인가있었는데 붉어요 다음에는 안섞고 그냥 브라운해야겠어요"
HOLD_OPTION_ONLY_REVIEW = "선택1: 레드1+브라운1"


class HumanVerifiedKnowledgeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.data = json.loads(v3.GUIDE_PATH.read_text(encoding="utf-8"))
        self.units = v3.load_guide_units()
        self.by_key = {u["unit_key"]: u for u in self.units}

    def test_operator_decisions_are_registered_in_existing_guide_registry(self) -> None:
        source = next(s for s in self.data["sources"] if s["sourceId"] == "operator_confirmed_review_knowledge")
        self.assertEqual(source["confirmation"]["approvalStatus"], "APPROVED")
        record = source["confirmation"]["statementVerbatim"]
        for unit in source["units"]:
            for quote in unit["sourceLocation"]["quotes"]:
                self.assertEqual(record[quote["recordLine"] - 1], quote["text"])
            self.assertTrue(self.by_key[unit["unitKey"]]["official"])
            self.assertEqual(self.by_key[unit["unitKey"]]["products"], ["레드 헤나", "브라운 헤나"])
        gate_b_keys = {s["unitKey"] for r in self.data["applicabilityReviews"] for s in r["scope"]}
        self.assertFalse({u["unitKey"] for u in source["units"]} & gate_b_keys)
        self.assertIn("연한 갈색 / 레드 20% + 브라운 80%", self.by_key["html:ratio:natural_brown"]["text"])
        self.assertIn("브라운 8 : 레드 2는 브라운 80% + 레드 20%", self.by_key["opc2:ratio:light-brown-name"]["text"])
        self.assertIn("'연한 갈색'", self.by_key["opc2:ratio:light-brown-name"]["text"])
        self.assertIn("권장 기준점", self.by_key["opc2:variability:henna-result"]["text"])
        self.assertIn("자극·알레르기 반응과 구분", self.by_key["opc2:caution:skin-staining"]["text"])

    def test_detox_claim_is_not_official_and_needs_substantiation(self) -> None:
        self.assertFalse(any("독소" in u["text"] for u in self.units if u["official"]))
        hv07 = next(r for r in self.data["reviewReplyWritingStandards"]["rules"] if r["ruleId"] == "HV07")
        self.assertEqual(hv07["decision"], "NEEDS_SUBSTANTIATION")

    def test_conflicting_feedback_is_dropped_but_others_kept(self) -> None:
        kept, dropped = v3.filter_superseded_feedback(NAS_FEEDBACK_RULES)
        self.assertEqual(kept, NAS_FEEDBACK_RULES[:2])
        self.assertEqual(dropped, ["SFB-20261021-01"])
        kept, dropped = v3.filter_superseded_feedback(["- 문제: 브라운 8 레드 2는 진한 갈색이 나온다"])
        self.assertEqual((kept, dropped), ([], ["SFB-20261021-01"]))

    def test_stage_specific_standards(self) -> None:
        gen = v3.writing_standards_for("generation")
        rev = v3.writing_standards_for("review")
        shared = [s for s in gen if s in rev]
        self.assertTrue(any("'연한 갈색'" in s for s in shared))
        self.assertTrue(any("독소 제거에 도움" in s for s in shared))
        self.assertTrue(any("옵션명·구성만" in s for s in shared))
        self.assertTrue(any("독립적으로 판정" in s for s in rev) and not any("독립적으로 판정" in s for s in gen))
        self.assertTrue(any("건강한 머릿결 유지하시길" in s for s in rev) and not any("건강한 머릿결 유지하시길" in s for s in gen))

    def test_generation_and_review_get_the_same_official_knowledge(self) -> None:
        guide = v3.select_guide(self.units, product_title="수자타 헤나 레드", review_text=HOLD_RATIO_REVIEW)
        reference = v3.product_guide_reference(self.units, guide["products"])
        fact_keys = [u["unit_key"] for u in guide["facts"]]
        self.assertIn("opc2:variability:henna-result", fact_keys)
        self.assertTrue(set(fact_keys) <= {u["unit_key"] for u in reference})
        gen = v3.build_messages(
            product_title="수자타 헤나 레드", rating=5, option_text=None, review_text=HOLD_RATIO_REVIEW,
            guide=guide, examples=[], feedback_rules=NAS_FEEDBACK_RULES[:2],
        )[1]["content"]
        review = v3.build_ai_review_messages(
            product_title="수자타 헤나 레드", rating=5, option_text=None, review_text=HOLD_RATIO_REVIEW,
            reply_text=CLEAN_REPLY, guide=guide, product_guide=reference, feedback_rules=NAS_FEEDBACK_RULES[:2],
        )[1]["content"]
        for fact in guide["facts"]:
            self.assertIn(fact["text"], gen)
            self.assertIn(fact["text"], review)
        for unit in reference:
            self.assertIn(unit["text"][:500], review)
        for rule in NAS_FEEDBACK_RULES[:2]:
            self.assertIn(rule, gen)
            self.assertIn(rule, review)
        self.assertIn("[사람 검수 확정 작성 기준]", gen)
        self.assertIn("[사람 검수 확정 기준]", review)
        self.assertNotIn("진한 배합비율", gen + review)

    def test_review_reference_keeps_products_apart(self) -> None:
        items = []
        for draft_id, title, text in (("d1", "수자타 헤나 브라운", "색이 생각보다 붉어요"), ("d2", "수자타 허브 헤어팩", "향이 좋아요")):
            guide = v3.select_guide(self.units, product_title=title, review_text=text)
            items.append({
                "id": draft_id, "product_title": title, "rating": 5, "option_text": None, "review_text": text,
                "reply_text": CLEAN_REPLY, "guide": guide, "product_guide": v3.product_guide_reference(self.units, guide["products"]),
            })
        content = v3.build_ai_review_batch_messages(items, feedback_rules=[])[1]["content"]
        sections = {
            part.split("]", 1)[0]: part.split("검수 대상:")[0]
            for part in content.split("[해당 상품 공식 기준 전체: ")[1:]
        }
        self.assertEqual(set(sections), {"레드 헤나·브라운 헤나", "헤어팩"})
        self.assertIn("염색약 - 2시간", sections["레드 헤나·브라운 헤나"])
        self.assertNotIn("헤어팩 - 1시간", sections["레드 헤나·브라운 헤나"])
        self.assertIn("헤어팩 - 1시간", sections["헤어팩"])
        self.assertNotIn("염색약 - 2시간", sections["헤어팩"])
        payload = json.loads(content.split("검수 대상:\n", 1)[1])
        self.assertEqual([p["guide_reference"] for p in payload], ["레드 헤나·브라운 헤나", "헤어팩"])

    def test_skin_staining_fact_only_for_staining_reviews(self) -> None:
        stain = v3.select_guide(self.units, product_title="수자타 헤나 레드", review_text=HOLD_STAIN_REVIEW)
        self.assertIn("opc2:caution:skin-staining", [u["unit_key"] for u in stain["facts"]])
        for satisfied in ("머리 색이 잘 물들었어요 좋아요", "향이 은은하고 좋아요."):
            guide = v3.select_guide(self.units, product_title="수자타 헤나 레드", review_text=satisfied)
            self.assertEqual(guide["facts"], [], msg=satisfied)

    def test_option_only_review_gets_no_usage_guide_and_no_invented_experience_rule(self) -> None:
        guide = v3.select_guide(self.units, product_title="수자타 헤나", review_text=HOLD_OPTION_ONLY_REVIEW)
        self.assertEqual(guide["facts"], [])
        content = v3.build_messages(
            product_title="수자타 헤나", rating=4, option_text=None, review_text=HOLD_OPTION_ONLY_REVIEW, guide=guide, examples=[],
        )[1]["content"]
        self.assertIn("사용법 안내가 필요하지 않습니다", content)
        self.assertIn("옵션명·구성만 적힌 리뷰", content)

    def test_reviewer_prompt_judges_context_not_single_words(self) -> None:
        system = v3.AI_REVIEW_SYSTEM_PROMPT
        self.assertNotIn("조금이라도", system)
        self.assertIn("단어 하나만 보고 판정하지 말고", system)
        self.assertIn("'건강한 머릿결 유지하시길 바랍니다'", system)
        self.assertIn("권장 기준점이지 결과 보장값이 아니다", system)
        self.assertIn("옵션명·구성만 있는 리뷰에 만족·사용 경험을 지어냄", system)
        self.assertIn("'진한 갈색'", system)
        self.assertIn("근거가 제공됐다는 사실만으로 PASS하지 말고", system)
        batch = v3.build_ai_review_batch_messages([{"id": "d1", "review_text": "좋아요", "reply_text": CLEAN_REPLY, "guide": {}}])[1]["content"]
        self.assertNotIn("판단이 애매하면 HOLD다.", batch)
        self.assertIn("효능·안전·사용법 판단이 애매하면 HOLD", batch)
        generation = v3.SYSTEM_PROMPT
        self.assertIn("독소 제거", generation)
        self.assertIn("옵션명·구성만 적힌 리뷰", generation)
        self.assertIn("권장 기준점", generation)

    def test_reviewer_holds_narrowed_stop_guidance_like_the_publish_gate(self) -> None:
        narrowed = "사용 중 불편함이 계속된다면 사용을 중단하시고 피부 상태를 확인해보시는 것을 권장드립니다."
        normal = "이상이 있으면 즉시 사용을 중단하시고, 증상이 계속되면 전문의와 상담해 주세요."
        rule = "고객이 반응을 말했는지와 무관하게 사용 중단을 '계속되면·심해지면·일시적이 아니면·예민하시다면' 같은 조건으로 미루거나"
        single = v3.build_ai_review_messages(
            product_title="수자타 헤나", rating=3, option_text=None, review_text="눈주위에 거품만 묻어도 따꿈거려요.",
            reply_text=narrowed, guide={"facts": [], "topics": [], "products": []},
        )[0]["content"]
        batch = v3.build_ai_review_batch_messages([{"id": "d1", "review_text": "따가워요", "reply_text": narrowed, "guide": {}}])[0]["content"]
        for system in (single, batch):
            self.assertIn("- HEALTH_SAFETY: ", system)
            self.assertIn(rule, system)
            self.assertIn("단순 사용감 불만·색상 차이 리뷰에 사용 중단 안내가 없다는 이유만으로는 이 항목을 적용하지 않는다", system)
        # The reviewer's examples must agree with the HR-01 publish gate.
        self.assertTrue(narrows_stop_condition(narrowed))
        self.assertFalse(narrows_stop_condition(normal))
        quality = v3.check_reply_quality(CLEAN_REPLY.replace("감사합니다.", narrowed, 1), "눈주위에 거품만 묻어도 따꿈거려요.", 3)
        self.assertIn("SAFETY_STOP_CONDITION_NARROWED", quality["blocking"])
        color_only = v3.check_reply_quality(CLEAN_REPLY, "생각보다 색이 연하게 나왔어요", 3)
        self.assertNotIn("SAFETY_STOP_CONDITION_NARROWED", color_only["blocking"])


class OwnerDecisions20261103Test(unittest.TestCase):
    """Owner decisions OPC-20261103-0618: generation, checklist, AI review and knowledge selection share one scope."""

    # Owner 2026-12-10 (OPC-20261210-ORGANIC): organic-certified moved from HOLD to VERIFIED with USDA NOP / NPOP evidence.
    # Archived: HOLD_KEYS also held "opc3:ingredient:organic-certified".
    # Owner 2026-12-10 (OPC-20261210-FACTS): plant-100 moved from HOLD to VERIFIED with the per-product full ingredient lists.
    # Archived: HOLD_KEYS also held "opc3:ingredient:plant-100".
    HOLD_KEYS = {"opc3:storage:red-aging", "opc3:storage:leftover-paste"}
    VERIFIED_KEYS = {"opc3:storage:brown-no-aging", "opc3:storage:powder", "opc3:ingredient:organic-certified", "opc3:ingredient:plant-100"}

    def setUp(self) -> None:
        self.data = json.loads(v3.GUIDE_PATH.read_text(encoding="utf-8"))
        self.units = v3.load_guide_units()
        self.by_key = {u["unit_key"]: u for u in self.units}
        self.rules = {r["ruleId"]: r for r in self.data["reviewReplyWritingStandards"]["rules"]}
        self.source = next(s for s in self.data["sources"] if s["sourceId"] == "operator_confirmed_owner_decisions")

    def _keys(self, title: str, review: str) -> list[str]:
        return [u["unit_key"] for u in v3.select_guide(self.units, product_title=title, review_text=review)["facts"]]

    def test_owner_decisions_are_a_separate_verbatim_source(self) -> None:
        record = self.source["confirmation"]["statementVerbatim"]
        self.assertEqual(self.source["confirmation"]["recordId"], "OPC-20261103-0618")
        self.assertEqual(self.source["confirmation"]["recordSha256"], hashlib.sha256("\n".join(record).encode("utf-8")).hexdigest())
        for unit in self.source["units"]:
            for quote in unit["sourceLocation"]["quotes"]:
                self.assertEqual(record[quote["recordLine"] - 1], quote["text"])
            self.assertNotIn("맥주효모 샴푸", unit["products"])
            self.assertTrue(unit["applicabilityBasis"])
        gate_b_keys = {s["unitKey"] for r in self.data["applicabilityReviews"] for s in r["scope"]}
        self.assertFalse({u["unitKey"] for u in self.source["units"]} & gate_b_keys)
        self.assertEqual(self.data["reviewReplyWritingStandards"]["supersedesRecordId"], "HVS-20261021-1431")

    def test_unresolved_units_never_reach_either_model(self) -> None:
        status = {u["unitKey"]: u["applicabilityStatus"] for u in self.source["units"]}
        self.assertEqual({k for k, s in status.items() if s == "HOLD_UNRESOLVED"}, self.HOLD_KEYS)
        self.assertEqual({k for k, s in status.items() if s == "VERIFIED_CONSISTENT"}, self.VERIFIED_KEYS)
        self.assertFalse(self.HOLD_KEYS & set(self.by_key))
        self.assertTrue(self.VERIFIED_KEYS <= set(self.by_key))
        self.assertNotIn("헤어팩", self.by_key["opc3:storage:powder"]["products"])
        self.assertNotIn("상온", self.by_key["opc3:storage:powder"]["text"])
        self.assertIn("지퍼팩", self.by_key["opc3:storage:powder"]["text"])
        brown_basis = next(u for u in self.source["units"] if u["unitKey"] == "opc3:storage:brown-no-aging")["applicabilityBasis"]
        self.assertIn("인디고페라엽가루 54%", brown_basis)
        for product in ("레드 헤나", "브라운 헤나", "헤어팩", "호호바 오일"):
            reference = {u["unit_key"] for u in v3.product_guide_reference(self.units, [product])}
            self.assertFalse(self.HOLD_KEYS & reference, msg=product)
        for review in ("남은 반죽은 어떻게 보관하나요?", "숙성은 냉장에서 하나요?", "화학성분이 들어있나요?", "유기농 인증 원료인가요?"):
            guide = v3.select_guide(self.units, product_title="수자타 헤나 레드", review_text=review)
            self.assertFalse(self.HOLD_KEYS & {u["unit_key"] for u in guide["facts"] + guide["rules"]}, msg=review)

    def test_organic_owner_record_is_verbatim_and_amends_hv17(self) -> None:
        rec = next(r for r in self.data["reviewReplyWritingStandards"]["amendmentRecords"] if r["recordId"] == "OPC-20261210-ORGANIC")
        self.assertEqual(rec["recordSha256"], hashlib.sha256("\n".join(rec["statementVerbatim"]).encode("utf-8")).hexdigest())
        self.assertNotIn("유기농", self.rules["HV17"]["text"])
        self.assertIn("유기농 인증 범위", self.rules["HV17"]["archivedText"])
        self.assertIn("최상위", self.rules["HV18"]["text"])
        unit = self.by_key["opc3:ingredient:organic-certified"]
        self.assertEqual(set(unit["products"]), {"레드 헤나", "브라운 헤나"})
        for product in ("헤어팩", "호호바 오일"):
            self.assertNotIn("opc3:ingredient:organic-certified", {u["unit_key"] for u in v3.product_guide_reference(self.units, [product])})

    def test_owner_facts_20261210_are_verbatim_and_hold_conflicts(self) -> None:
        src = next(s for s in self.data["sources"] if s["sourceId"] == "operator_confirmed_owner_decisions_20261210")
        record = src["confirmation"]["statementVerbatim"]
        self.assertEqual(src["confirmation"]["recordSha256"], hashlib.sha256("\n".join(record).encode("utf-8")).hexdigest())
        status = {}
        for unit in src["units"]:
            for quote in unit["sourceLocation"]["quotes"]:
                self.assertEqual(record[quote["recordLine"] - 1], quote["text"])
            self.assertNotIn("맥주효모 샴푸", unit["products"])
            status[unit["unitKey"]] = unit["applicabilityStatus"]
        self.assertEqual(status, {
            "opc4:duration:herb-pack": "VERIFIED_CONSISTENT",
            "opc4:duration:jojoba-none": "VERIFIED_CONSISTENT",
            # Archived: HOLD_UNRESOLVED until OPC-20261210-CONFLICTS line 6 (owner applied today's aging times).
            "opc4:storage:red-aging-time": "VERIFIED_CONSISTENT",
            "opc4:caution:pregnancy": "VERIFIED_CONSISTENT",  # Archived: HOLD_UNRESOLVED until the owner chose wording 1 (2026-12-10)
        })
        self.assertIn("40분~1시간", self.by_key["opc4:duration:herb-pack"]["text"])
        self.assertIn("opc4:storage:red-aging-time", self.by_key)  # Archived: assertNotIn while held
        self.assertIn("패치 테스트", self.by_key["opc4:caution:pregnancy"]["text"])
        self.assertIn(record[5].split('"')[1], self.by_key["opc4:caution:pregnancy"]["text"])
        # Archived: HV14 banned '임산부·아이도 사용 가능' until OPC-20261210-FACTS lines 5-6.
        self.assertIn("임산부·아이도 사용 가능", self.rules["HV14"]["archivedTexts"][-1]["text"])
        self.assertIn("고객이 먼저 말하거나 물었을 때만", self.rules["HV14"]["text"])
        self.assertNotIn("화학성분", self.rules["HV17"]["text"])
        self.assertIn("레드 숙성", self.rules["HV17"]["text"])
        # Archived: archivedTexts[-1]["replacedBy"] was OPC-20261210-FACTS until OPC-20261210-CONFLICTS amended HV17.
        self.assertEqual(self.rules["HV17"]["archivedTexts"][-2]["replacedBy"], "OPC-20261210-FACTS")
        self.assertEqual(self.rules["HV17"]["archivedTexts"][-1]["replacedBy"], "OPC-20261210-CONFLICTS")

    def test_owner_conflict_decisions_20261210_are_verbatim_and_reach_generation(self) -> None:
        src = next(s for s in self.data["sources"] if s["sourceId"] == "operator_confirmed_owner_decisions_20261210_conflicts")
        conf = src["confirmation"]
        record = conf["statementVerbatim"]
        self.assertEqual(conf["recordId"], "OPC-20261210-CONFLICTS")
        self.assertEqual(record[0], "Q1 - A")
        self.assertEqual(record[5], "Q6 - 숙성은 오늘 정한 내용 적용, 반죽된 것은 냉동 보관 후 실온에서 해동하여 사용")
        self.assertEqual(conf["recordSha256"], hashlib.sha256("\n".join(record).encode("utf-8")).hexdigest())
        for unit in src["units"]:
            for quote in unit["sourceLocation"]["quotes"]:
                self.assertEqual(record[quote["recordLine"] - 1], quote["text"])
            self.assertEqual(unit["applicabilityStatus"], "VERIFIED_CONSISTENT")
            self.assertIn(unit["unitKey"], self.by_key)
            self.assertNotIn("맥주효모 샴푸", unit["products"])
        amend = next(r for r in self.data["reviewReplyWritingStandards"]["amendmentRecords"] if r["recordId"] == "OPC-20261210-CONFLICTS")
        self.assertEqual(amend["recordSha256"], conf["recordSha256"])
        self.assertIn("3:7", self.rules["HV15"]["text"])
        self.assertIn("3시간 넘게 두지 않음", self.rules["HV04"]["text"])
        self.assertIn("실온에서 해동", self.rules["HV17"]["text"])
        self.assertIn("냉동", self.by_key["opc5:storage:leftover-frozen"]["text"])
        self.assertIn("48시간", self.by_key["opc5:caution:patch-48h"]["text"])

    def test_owner_reply_rules_20261210(self) -> None:
        rec = next(r for r in self.data["reviewReplyWritingStandards"]["amendmentRecords"] if r["recordId"] == "OPC-20261210-REPLY-RULES")
        self.assertEqual(rec["recordSha256"], hashlib.sha256("\n".join(rec["statementVerbatim"]).encode("utf-8")).hexdigest())
        self.assertTrue({"HV19", "HV20", "HV21"} <= set(self.rules))
        for stage in ("generation", "review"):
            standards = " ".join(v3.writing_standards_for(stage))
            self.assertIn("불편을 드려서 죄송합니다", standards)
        # line 1: recall never mentioned
        recall = "브라운 리콜 이슈로 기다리게 해드린 점도 너그럽게 봐주셔서 감사드립니다."
        self.assertIn("RECALL_MENTION", v3.check_reply_quality(recall, "브라운 리콜이슈가 있지만 기다립니다", 5)["blocking"])
        self.assertNotIn("RECALL_MENTION", v3.check_reply_quality("기다리시게 해서 불편을 드려 죄송합니다.", "브라운 리콜이슈가 있지만 기다립니다", 5)["blocking"])
        # line 2: positive no-irritation messages need no safety guidance
        for review in ("두피가 따갑거나 가렵지 않아서 좋습니다.", "따갑고 가렵지 않아요", "가렵거나 따갑지 않았어요"):
            self.assertNotIn("skin_or_allergy", v3.detect_sensitive(review), review)
            self.assertNotIn("SAFETY_GUIDANCE_MISSING", v3.check_reply_quality("편안하게 사용하셨다니 기쁩니다.", review, 5)["blocking"], review)
        for review in ("두피가 따갑고 가려워요", "따갑거나 가려우면 어떻게 하나요", "가렵고 따가웠어요"):
            self.assertIn("skin_or_allergy", v3.detect_sensitive(review), review)
        # line 3: guide usage advice is a warning, not a hold
        advice = v3.check_reply_quality("레드 30%+브라운 70%로 섞어 사용해 보세요.", "브라운은 새치가 잘 안 돼서 레드랑 섞어서 써요", 5)
        self.assertNotIn("USAGE_ADVICE_NEEDS_REVIEW", advice["blocking"])
        self.assertIn("USAGE_ADVICE_NEEDS_REVIEW", advice["warnings"])
        self.assertIn("GUIDE_RATIO_NOT_LISTED", v3.check_reply_quality("레드 6:4로 섞어 사용해 보세요.", "섞어서 써요", 5)["blocking"])

    def test_conflict_decisions_selection_and_ratio_gate(self) -> None:
        self.assertIn("opc5:ratio:red3-brown7", self._keys("수자타 헤나", "레드 3 브라운 7 비율로 섞으면 어떤 색이 되나요?"))
        self.assertIn("opc5:storage:leftover-frozen", self._keys("수자타 헤나 레드", "남은 반죽은 어떻게 보관하나요?"))
        self.assertIn("opc4:storage:red-aging-time", self._keys("수자타 헤나 레드", "숙성은 얼마나 해야 하나요?"))
        self.assertIn("opc5:interval:perm", self._keys("수자타 헤나 레드", "펌하고 나서 바로 염색해도 되나요?"))
        self.assertIn("opc5:interval:redye", self._keys("수자타 헤나 브라운", "얼마나 자주 염색해야 하나요?"))
        self.assertIn("opc5:color:brown-alone-gray", self._keys("수자타 헤나 브라운", "흰머리에 브라운만 써도 되나요?"))
        self.assertIn("opc5:service:patch-test-allergy-return", self._keys("수자타 헤나 레드", "알레르기가 걱정되는데 패치 테스트 할 수 있나요?"))
        self.assertNotIn("opc5:service:patch-test-allergy-return", self._keys("수자타 헤나 레드", "교환하고 싶어요"))
        self.assertEqual(v3.unlisted_ratios("레드 3:브라운 7로 섞어 보세요.", "색이 예뻐요"), [])
        self.assertEqual(v3.unlisted_ratios("레드 6:4로 섞어 보세요.", "색이 예뻐요"), ["6:4"])

    def test_pregnancy_question_gets_owner_sentence_and_gate_allows_only_that_form(self) -> None:
        self.assertIn("opc4:caution:pregnancy", self._keys("수자타 헤나 레드", "임신 중인데 사용해도 되나요?"))
        self.assertNotIn("opc4:caution:pregnancy", self._keys("수자타 헤나 레드", "색이 너무 연하게 나왔어요 ㅠ"))
        owner = self.by_key["opc4:caution:pregnancy"]["text"]
        review = "임신 중인데 사용해도 되나요?"
        self.assertNotIn("PREGNANCY_MENTION", v3.check_reply_quality("안녕하세요, 고객님. " + owner + " 감사합니다.", review, 5)["blocking"])
        for reply in (
            "임산부도 안전하게 사용하실 수 있습니다.",
            "임신 중에도 사용하셔도 괜찮습니다.",
            "식물성 원료라 임신 중에도 사용하시는 분들이 있습니다.",
        ):
            self.assertIn("PREGNANCY_MENTION", v3.check_reply_quality(reply, review, 5)["blocking"], msg=reply)
        self.assertIn("PREGNANCY_MENTION", v3.check_reply_quality(owner, "색이 예뻐요", 5)["blocking"])

    def test_storage_questions_get_the_verified_units_and_keep_cautions(self) -> None:
        self.assertIn("opc3:storage:brown-no-aging", self._keys("수자타 헤나 브라운", "브라운도 숙성해서 써야 하나요?"))
        self.assertIn("opc3:storage:powder", self._keys("수자타 헤나 레드", "남은 가루는 어떻게 보관하나요?"))
        self.assertEqual(self._keys("수자타 헤나 레드", "천연 원료라 좋아요"), [])
        caution = "두피가 따끔거려요. 남은 가루는 어떻게 보관하나요? 바르는 순서도 알려주세요"
        guide = v3.select_guide(self.units, product_title="수자타 헤나 레드", review_text=caution)
        self.assertLessEqual(len(guide["facts"]), v3.MAX_GUIDE_UNITS)
        keys = {u["unit_key"] for u in guide["facts"]}
        self.assertIn("opc3:storage:powder", keys)
        self.assertIn("html:caution:sensitive", keys)
        aging = self._keys("수자타 헤나 브라운", "브라운도 숙성해서 써야 하나요?")
        self.assertTrue({"opc3:storage:brown-no-aging", "html:caution:current-color"} <= set(aging), aging)

    def test_ratio_reviews_keep_the_guide_ratio_units(self) -> None:
        ratio_types = ("RATIO", "MIXED_APPLICATION")
        for review in ("레드 8 브라운 2로 섞었는데 너무 붉어요", "레드랑 브라운 비율을 어떻게 해야 갈색이 되나요?"):
            guide = v3.select_guide(self.units, product_title="수자타 헤나", review_text=review)
            keys = {u["unit_key"] for u in guide["facts"]}
            self.assertTrue({"html:ratio:natural_brown", "opc2:ratio:light-brown-name"} <= keys, (review, keys))
            self.assertLessEqual(len(guide["facts"]), v3.MAX_GUIDE_UNITS)
        plain = v3.select_guide(self.units, product_title="수자타 헤나", review_text="색이 너무 붉게 나왔어요")
        self.assertIn("html:caution:current-color", {u["unit_key"] for u in plain["facts"]})
        declined = v3.select_guide(self.units, product_title="수자타 헤나", review_text=HOLD_RATIO_REVIEW)
        self.assertFalse(any(u["fact_type"] in ratio_types for u in declined["facts"]))
        for name in guide["topics"]:
            topic = next(t for t in v3.GUIDE_TOPICS if t[0] == name)
            if any(v3._unit_matches_topic(u, topic) for u in self.units if u["official"] and "레드 헤나" in u["products"]):
                self.assertTrue(any(v3._unit_matches_topic(u, topic) for u in guide["facts"]), msg=name)

    def test_generation_checklist_and_review_share_the_three_conditions(self) -> None:
        for stage in ("generation", "review"):
            standards = " ".join(v3.writing_standards_for(stage))
            self.assertIn("① 고객이 리뷰에서 그 모발·두피 상태나 경험을 실제로 말했다", standards)
            self.assertIn("고객이 모발·두피를 말했다는 이유만으로 다른 효능을 덧붙이지 않는다", standards)
            self.assertIn("탈모 예방·개선·치료나 빠지는 모발 수 감소를 판매자 효능으로 주장하지 않는다", standards)
            self.assertNotIn("'탈모' 단어를 쓰지 않는다", standards)
            # Archived: "가이드에 없는 비율(예: 3:7)" until OPC-20261210-CONFLICTS Q1 A made 3:7 a guide ratio.
            self.assertIn("(레드 100%, 5:5, 3:7, 2:8)만", standards)
            self.assertIn("'헨나 100%'로 안내하지 않는다", standards)
            self.assertIn("고객이 물으면 고객센터 상담을 안내한다", standards)
        self.assertIn("실제로 말했을 때 바꾸거나 넓히지 않고 단정 없이 쓴다", v3.SYSTEM_PROMPT)
        self.assertNotIn("'탈모' 단어와", v3.SYSTEM_PROMPT)
        checklist = v3.build_messages(
            product_title="수자타 헤나", rating=5, option_text=None, review_text="좋아요", guide={"products": []}, examples=[],
        )[1]["content"]
        self.assertIn("승인 표현 그대로만 썼는가, 탈모 예방·개선이나 빠지는 모발 수 감소를 주장하지 않았는가", checklist)
        self.assertIn("가이드에 없는 배합 비율을 판매자 안내로 쓰지 않았는가", checklist)
        review = v3.AI_REVIEW_SYSTEM_PROMPT
        self.assertIn("① 고객이 리뷰에서 그 모발·두피 상태나 경험을 실제로 말함", review)
        self.assertIn("하나라도 어긋나면 UNVERIFIED_EFFICACY로 HOLD", review)
        self.assertNotIn("'탈모' 단어", review)
        self.assertIn("previousText", self.rules["HV06"])

    def test_seller_claims_are_held_and_customer_restatements_are_not(self) -> None:
        held = (
            ("머릿결이 좋아졌어요", "빠지는 모발 수 감소에 도움이 됩니다.", "UNVERIFIED_EFFICACY"),
            ("머릿결이 좋아졌어요", "누구나 안심하고 쓰실 수 있어요.", "UNVERIFIED_EFFICACY"),
            ("머릿결이 좋아졌어요", "아이도 안심하고 쓰셔도 됩니다.", "UNVERIFIED_EFFICACY"),
            ("머리가 덜 빠져요", "탈모 예방에 좋은 제품입니다.", "UNVERIFIED_EFFICACY"),
            ("색이 예뻐요", "레드는 헨나 100% 제품입니다.", "COMPOSITION_CLAIM_UNVERIFIED"),
            ("색이 예뻐요", "100% 헤나 가루라 안심하셔도 됩니다.", "COMPOSITION_CLAIM_UNVERIFIED"),
            # Archived: 3:7 was the unlisted example until OPC-20261210-CONFLICTS Q1 A made it a guide ratio.
            ("색이 예뻐요", "레드와 브라운을 6:4로 섞으시면 자연스러운 갈색이 나옵니다.", "GUIDE_RATIO_NOT_LISTED"),
            ("색이 예뻐요", "6대4 비율도 추천드립니다.", "GUIDE_RATIO_NOT_LISTED"),
        )
        for review, reply, code in held:
            self.assertIn(code, v3.check_reply_quality(f"안녕하세요 고객님. {reply}", review, 5)["blocking"], msg=reply)
        allowed = (
            ("머릿결이 좋아졌어요", "모발을 코팅하고 보호하고 손상모 개선에 도움이 되는 제품입니다."),
            ("모근이 튼튼해진 느낌", "모근에 영양을 공급하여 모근 건강에 도움이 됩니다."),
            ("빠지는 머리카락이 줄었어요", "빠지는 머리카락이 줄었다니 다행입니다."),
            ("아이도 안심하고 쓴대요", "아이도 안심하고 쓰셨다니 기쁩니다."),
            ("헤나 100% 제품이라 샀어요", "헤나 100% 제품을 찾으셨다니 감사합니다."),
            ("레드랑 브라운 3:7로 했어요", "3:7로 섞어 쓰셨다니 색이 마음에 드셨으면 좋겠습니다."),
            ("색이 예뻐요", "레드와 브라운을 1:1로 섞는 방법도 공식 가이드에 있습니다."),
            ("색이 예뻐요", "헤나 가루 100g 두 봉이면 어깨 길이에 넉넉합니다."),
            ("색이 예뻐요", "고객센터에서 1:1 상담도 도와드립니다."),
            ("색이 예뻐요", "모발 수와 굵기에 따라 필요한 양이 다를 수 있습니다."),
        )
        for review, reply in allowed:
            blocking = v3.check_reply_quality(f"안녕하세요 고객님. {reply}", review, 5)["blocking"]
            self.assertFalse({"UNVERIFIED_EFFICACY", "COMPOSITION_CLAIM_UNVERIFIED", "GUIDE_RATIO_NOT_LISTED"} & set(blocking), msg=(reply, blocking))


class SellerResponseFocusTest(unittest.TestCase):
    def test_reaction_typos_are_detected_and_hair_redness_is_not_a_skin_reaction(self) -> None:
        for text in ("눈주위에 거품만 묻어도 따꿈거려요.", "두피가 따끔거려요", "바르고 나니 따가움이 있어요", "사용 후 자극이나 발진이 생겼어요",
                     "두피가 붉어졌어요", "염색 후 얼굴이 빨개졌어요"):
            self.assertIn("skin_or_allergy", v3.detect_sensitive(text), msg=text)
        for text in (HOLD_RATIO_REVIEW, "색이 생각보다 붉어요", "레드로 했더니 머리가 너무 붉어요"):
            self.assertNotIn("skin_or_allergy", v3.detect_sensitive(text), msg=text)
        self.assertNotIn("skin", v3.guide_topics_for(HOLD_RATIO_REVIEW))

    def test_generation_separates_customer_words_from_seller_claims(self) -> None:
        system = v3.SYSTEM_PROMPT
        self.assertIn("답글은 수자타의 공식 응대", system)
        self.assertIn("고객의 추천(질환 언급 포함)을 수자타의 공식 효능·추천으로 바꾸지 않는다", system)
        self.assertIn("그 방법을 '좋다'고 동조하거나 권하지 않는다", system)
        self.assertIn("작성 순서:", system)
        content = v3.build_messages(
            product_title="수자타 헤나", rating=5, option_text=None, review_text="좋아요", guide={"products": []}, examples=[],
        )[1]["content"]
        self.assertIn("수자타의 사실·효능·추천으로 바꾸지 않았는가", content)
        self.assertNotIn("[직전 반려 피드백]", content)

    def test_rewrite_keeps_admin_rejection_over_analysis_summary(self) -> None:
        content = v3.build_messages(
            product_title="수자타 헤나", rating=5, option_text=None, review_text=HOLD_RATIO_REVIEW, guide={"products": []}, examples=[],
            rejection_comment="브라운만 단독으로 할 경우 개인에 따라 염색이 잘 안되는 경우가 많다.",
            rejection_summary="고객의 개인적인 경험을 고려하지 않은 조언",
        )[1]["content"]
        section = content.split("[직전 반려 피드백]", 1)[1]
        self.assertIn("- 관리자 반려 사유: 브라운만 단독으로", section)
        self.assertIn("반려된 답글에서 지적한 권유·표현은 다시 쓰지 않는다", section)
        self.assertIn("관리자 반려 사유를 따른다", section)

    def test_reviewer_judges_the_seller_reply_not_the_customer_review(self) -> None:
        system = v3.AI_REVIEW_SYSTEM_PROMPT
        self.assertIn("판정 대상은 판매자 답글이다", system)
        self.assertIn("민감한 표현이 있다는 사실만으로 HOLD하지 않는다", system)
        self.assertIn("공감 / 고객 경험 재진술 / 판매자의 사실 주장 / 권유 / 교정", system)
        self.assertIn("고객의 추천→수자타의 공식 효능·질환 추천", system)
        self.assertIn("'직접 사용하신 경험과 의견을 남겨주셔서 감사합니다'", system)
        self.assertIn("'두피염이 있는 분들에게도 효과적인 제품입니다'", system)
        self.assertIn("고객 리뷰 문장만을 근거로 HOLD하지 않는다", system)
        batch = v3.build_ai_review_batch_messages([{"id": "d1", "review_text": "좋아요", "reply_text": CLEAN_REPLY, "guide": {}}])[0]["content"]
        self.assertEqual(batch, system)


class ContextualKnowledgeAndHumanFeedbackTest(unittest.TestCase):
    BROWN_REVIEW = "레드랑 브라운이랑 7:3? 8:2? 섞고 3시간인가있었는데 붉어요 다음에는 안섞고 그냥 브라운해야겠어요"
    JOJOBA_REVIEW = "염색후 모발이 너무 뻣뻣했는데 호호바오일 두방울 바르니 괜찮아요"

    def test_jojoba_companion_guide_follows_the_review_not_only_the_title(self) -> None:
        units = v3.load_guide_units()
        guide = v3.select_guide(units, product_title="새치 헤나 염색약 천연 염색약 가루", review_text=self.JOJOBA_REVIEW)
        self.assertIn("호호바 오일", guide["products"])
        texts = " ".join(u["text"] for u in guide["facts"])
        self.assertIn("헤어라인에 미리 바르거나 마무리 보습용", texts)
        self.assertTrue(all(u["official"] for u in guide["facts"]))
        reference = " ".join(u["text"] for u in v3.product_guide_reference(units, guide["products"]))
        self.assertIn("마무리 보습", reference)
        plain = v3.select_guide(units, product_title="새치 헤나 염색약", review_text="샴푸 몇 번 하니 물 빠짐이 줄었어요")
        self.assertNotIn("맥주효모 샴푸", plain["products"])
        self.assertEqual(v3.companion_products_for(self.JOJOBA_REVIEW, ["호호바 오일"]), [])

    def test_single_product_plan_gets_two_step_guide_and_variation_together(self) -> None:
        guide = v3.select_guide(v3.load_guide_units(), product_title="새치 헤나 염색약 천연 염색약 가루", review_text=self.BROWN_REVIEW)
        self.assertIn("single_use", guide["topics"])
        texts = [u["text"] for u in guide["facts"]]
        self.assertTrue(any("브라운 단독 사용: 2시간" in t for t in texts))
        self.assertTrue(any("1차 레드" in t and "2차 브라운" in t for t in texts))
        self.assertTrue(any("동일 제품이라도 사용자에 따라" in t for t in texts))
        self.assertNotIn("single_use", v3.guide_topics_for("레드랑 브라운 섞어서 했는데 색이 생각보다 진해요"))

    def test_rule_gate_holds_narrowed_stop_and_usage_advice(self) -> None:
        stop = v3.rule_gate_hold(
            "따끔거리셨다니 걱정됩니다. 따가움이 지속된다면 사용을 중단하시고 전문의와 상담하세요.", "눈주위에 거품만 묻어도 따꿈거려요.", 5.0
        )
        self.assertEqual(stop["verdict"], v3.AI_REVIEW_HOLD)
        self.assertEqual(stop["codes"], ["RULE_CHECK_BLOCKED"])
        self.assertIn("SAFETY_STOP_CONDITION_NARROWED", stop["reason"])
        usage = v3.rule_gate_hold("브라운 단독 사용 시 염색 시간을 충분히 두시는 것을 권장드립니다.", self.BROWN_REVIEW, 4.0)
        self.assertIn("USAGE_ADVICE_NEEDS_REVIEW", usage["reason"])
        self.assertIsNone(v3.rule_gate_hold("자극 없이 쓰셨다니 기쁩니다. 좋은 하루 되세요.", "자극없어서 좋아요.", 5.0))

    def test_rejection_history_reaches_generation_and_both_review_paths(self) -> None:
        guide = {"products": ["브라운 헤나"], "topics": [], "facts": [], "rules": []}
        rejected = "다음 번에는 브라운을 단독으로 사용하시면 더욱 만족스러운 결과를 얻으실 수 있을 것입니다."
        comment = "브라운만 단독으로 할 경우 개인에 따라 염색이 잘 안되는 경우가 많다."
        gen = v3.build_messages(
            product_title="헤나", rating=4.0, option_text=None, review_text=self.BROWN_REVIEW, guide=guide, examples=[],
            rejection_comment=comment, rejected_reply=rejected,
        )[1]["content"]
        self.assertIn(f"- 반려된 답글: {rejected}", gen)
        self.assertIn("조건·말투를 바꿔서도 다시 권하지 않는다", gen)
        self.assertIn("이 리뷰의 재작성에만 적용", gen)
        one = v3.build_ai_review_messages(
            product_title="헤나", rating=4.0, option_text=None, review_text=self.BROWN_REVIEW, reply_text="답글", guide=guide,
            rejection_comment=comment, rejected_reply=rejected,
        )[1]["content"]
        self.assertIn("[관리자 반려 이력]", one)
        self.assertIn(comment, one)
        none = v3.build_ai_review_messages(
            product_title="헤나", rating=4.0, option_text=None, review_text=self.BROWN_REVIEW, reply_text="답글", guide=guide,
        )[1]["content"]
        self.assertNotIn("[관리자 반려 이력]", none)
        batch = v3.build_ai_review_batch_messages([
            {"id": "a", "review_text": self.BROWN_REVIEW, "reply_text": "답글", "guide": guide,
             "rejection_comment": comment, "rejected_reply": rejected},
            {"id": "b", "review_text": "좋아요", "reply_text": "감사합니다", "guide": guide},
        ])[1]["content"]
        items = json.loads(batch.split("검수 대상:\n", 1)[1])
        self.assertEqual(items[0]["rejection_history"]["admin_comment"], comment)
        self.assertNotIn("rejection_history", items[1])
        self.assertIn("REJECTION_REPEATED", v3.AI_REVIEW_SYSTEM_PROMPT)
        self.assertIn("가이드에 있다는 이유만으로 권유를 PASS하지 않는다", v3.AI_REVIEW_SYSTEM_PROMPT)
        self.assertIn("지금 이 고객에게 권할 근거나 원하는 색의 보장이 아니다", v3.SYSTEM_PROMPT)

    def test_ai_review_many_never_passes_rule_blocked_drafts_and_keeps_the_model_reason(self) -> None:
        from types import SimpleNamespace

        reaction = SimpleNamespace(review_text="눈주위에 거품만 묻어도 따꿈거려요.", rating=5.0)
        clean_review = SimpleNamespace(review_text="자극없어서 좋아요.", rating=5.0)
        narrowed = "따가움이 지속된다면 사용을 중단하시고 전문의와 상담하세요."
        items = [
            {"draft_id": "model-pass", "row": None, "review_row": reaction, "draft_text": narrowed},
            {"draft_id": "model-hold", "row": None, "review_row": reaction, "draft_text": narrowed},
            {"draft_id": "clean", "row": None, "review_row": clean_review, "draft_text": "자극 없이 쓰셨다니 기쁩니다."},
        ]
        model_out = {
            "model-pass": {"verdict": "PASS", "codes": [], "reason": "문제 없음", "model": "gpt-5.5"},
            "model-hold": {"verdict": "HOLD", "codes": ["HEALTH_SAFETY"], "reason": "'따가움이 지속된다면 사용을 중단하시고'는 조건부", "model": "gpt-5.5"},
            "clean": {"verdict": "PASS", "codes": [], "reason": "", "model": "gpt-5.5"},
        }
        with patch("main._review_reply_ai_review_models", return_value=dict(model_out)) as models:
            out = main._review_reply_ai_review_many(None, items)
        self.assertEqual([one["rejection"] for one in models.call_args.args[1]], [{}, {}, {}])
        self.assertEqual(out["model-pass"]["verdict"], v3.AI_REVIEW_HOLD)
        self.assertEqual(out["model-pass"]["codes"], ["RULE_CHECK_BLOCKED"])
        self.assertIn("SAFETY_STOP_CONDITION_NARROWED", out["model-pass"]["reason"])
        self.assertEqual(out["model-hold"]["codes"], ["HEALTH_SAFETY", "RULE_CHECK_BLOCKED"])
        self.assertIn("'따가움이 지속된다면 사용을 중단하시고'", out["model-hold"]["reason"])
        self.assertTrue(v3.ai_review_source(out["model-pass"], "gpt-5.5").startswith("ai_review_v1:HOLD:RULE_CHECK_BLOCKED:gpt-5.5:"))
        self.assertEqual(out["clean"]["verdict"], "PASS")


class SellerResponseSituationFitTest(unittest.TestCase):
    def test_reviewer_checks_guide_method_fits_review_situation(self):
        prompt = v3.AI_REVIEW_SYSTEM_PROMPT
        self.assertIn("리뷰에 나온 상황(결과·모발 상태·원하는 색)", prompt)
        self.assertIn("'브라운 단독'을 권함", prompt)
        self.assertIn("안 하겠다·필요 없다고 한 것을 권하면 INTENT_REVERSAL", prompt)
        self.assertIn("원인 설명도 판매자의 사실 주장", prompt)


class AiReviewBatchRetryTest(unittest.TestCase):
    def _row(self, text: str):
        return type("R", (), {
            "product_url": "https://smartstore.naver.com/testmall/products/9001", "product_title": "수자타 헤나",
            "option_text": None, "review_text": text, "rating": 5.0,
        })()

    def test_missing_batch_item_is_rechecked_individually_and_never_passed_by_default(self) -> None:
        items = [
            {"draft_id": "d1", "review_row": self._row("향이 좋아요"), "draft_text": CLEAN_REPLY},
            {"draft_id": "d2", "review_row": self._row("호호바오일 감사해요"), "draft_text": CLEAN_REPLY},
        ]
        sent: list[dict] = []
        body = {"model": "gpt-5.5-test", "choices": [{"message": {"content": '{"items":[{"id":"d1","verdict":"PASS","codes":[],"reason":"ok"}]}'}}]}
        single = {"verdict": v3.AI_REVIEW_HOLD, "codes": ["OTHER"], "reason": "re-checked", "model": "gpt-5.5-test"}
        with patch("main._get_api_setting", return_value="sk-test"), \
             patch("main._review_reply_product_title", return_value="수자타 헤나"), \
             patch("main._build_review_reply_feedback_rules", return_value=["- 문제: x / 재발 방지: y"]), \
             patch("main._post_openai_chat_completion_compatible", side_effect=lambda **kw: sent.append(kw["payload"]) or _FakeResp(200, body)), \
             patch("main._review_reply_ai_review", return_value=single) as one:
            results = main._review_reply_ai_review_many(None, items)
        self.assertEqual(results["d1"]["verdict"], v3.AI_REVIEW_PASS)
        self.assertEqual(results["d2"], single)
        one.assert_called_once()
        self.assertEqual(one.call_args.kwargs["review_row"].review_text, "호호바오일 감사해요")
        self.assertEqual(one.call_args.kwargs["feedback_rules"], ["- 문제: x / 재발 방지: y"])
        user = sent[0]["messages"][1]["content"]
        self.assertIn("[해당 상품 공식 기준 전체: 레드 헤나·브라운 헤나]", user)
        self.assertIn("- 문제: x / 재발 방지: y", user)
        self.assertIn("[사람 검수 확정 기준]", user)

    def test_unparseable_batch_answer_rechecks_every_item_individually(self) -> None:
        items = [
            {"draft_id": "d1", "review_row": self._row("향이 좋아요"), "draft_text": CLEAN_REPLY},
            {"draft_id": "d2", "review_row": self._row("발색 좋아요"), "draft_text": CLEAN_REPLY},
        ]
        body = {"model": "gpt-5.5-test", "choices": [{"message": {"content": '{"items":[{"id":"d1",'}}]}
        single = {"verdict": v3.AI_REVIEW_UNAVAILABLE, "codes": [], "reason": "response_parse_failed", "model": "gpt-5.5-test"}
        with patch("main._get_api_setting", return_value="sk-test"), \
             patch("main._review_reply_product_title", return_value="수자타 헤나"), \
             patch("main._build_review_reply_feedback_rules", return_value=[]), \
             patch("main._post_openai_chat_completion_compatible", return_value=_FakeResp(200, body)), \
             patch("main._review_reply_ai_review", return_value=single) as one:
            results = main._review_reply_ai_review_many(None, items)
        self.assertEqual(one.call_count, 2)
        self.assertEqual(results["d1"]["verdict"], v3.AI_REVIEW_UNAVAILABLE)
        self.assertEqual(results["d2"]["verdict"], v3.AI_REVIEW_UNAVAILABLE)


class AiReviewStateDbTest(_DbTestBase):
    def test_unavailable_is_not_current_so_only_it_is_rechecked(self) -> None:
        cases = (
            ("pass", {"verdict": v3.AI_REVIEW_PASS, "codes": [], "reason": "ok"}, True),
            ("hold", {"verdict": v3.AI_REVIEW_HOLD, "codes": ["OTHER"], "reason": "x"}, True),
            ("unavailable", {"verdict": v3.AI_REVIEW_UNAVAILABLE, "codes": [], "reason": "batch_response_missing"}, False),
        )
        for key, result, current in cases:
            review_key = self._review(f"state-{key}")
            self._draft(f"draft-{key}", review_key, status="generated", text=CLEAN_REPLY)
            with SessionLocal() as db:
                row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == f"draft-{key}").one()
                main._record_review_reply_ai_review(db, row, stage=v3.AI_REVIEW_STAGE, source=v3.ai_review_source(result, "gpt-5.5-test"))
                db.commit()
                self.assertEqual(main._review_reply_has_current_ai_review(db, row), current, msg=key)
                self.assertFalse(main._review_reply_ai_review_passed(db, row) and key != "pass", msg=key)
                row.draft_text = CLEAN_REPLY + " 수정"
                self.assertFalse(main._review_reply_has_current_ai_review(db, row), msg=key)

    def test_feedback_rules_skip_superseded_rows_without_changing_them(self) -> None:
        with SessionLocal() as db:
            for i, (summary, rule) in enumerate((
                ("색상 조합의 문제점", "4:6은 톤업 배합이 아니다. 진한 배합비율은 브라운 8: 레드 2이다."),
                ("타사 제품 가려움 리뷰를 자사 불만으로 읽음", "전체 내용의 흐름을 분석한다."),
            )):
                db.add(ReviewReplyFeedbackKnowledge(
                    knowledge_id=f"fk-{i}", source_draft_id=f"src-{i}", status="active", problem_type="manual_feedback",
                    problem_summary=summary, prevention_rule=rule,
                ))
            db.commit()
            rules = main._build_review_reply_feedback_rules(db, limit=8)
            self.assertEqual(len(rules), 1)
            self.assertIn("타사 제품 가려움", rules[0])
            self.assertEqual(
                db.query(ReviewReplyFeedbackKnowledge).filter(ReviewReplyFeedbackKnowledge.status == "active").count(), 2
            )

    def test_rejection_analysis_is_saved_as_candidate_and_not_given_to_models(self) -> None:
        analysis = {"global_rule_candidate": {
            "problem_type": "usage", "problem_summary": "브라운 단독 권유",
            "prevention_rule": "브라운 단독 사용을 권하지 않는다.",
        }}
        with SessionLocal() as db:
            db.add(ReviewReplyFeedbackKnowledge(
                knowledge_id="fk-active", source_draft_id="src-active", status="active", problem_type="manual_feedback",
                problem_summary="기존 확정 규칙", prevention_rule="고객 경험을 존중한다.",
            ))
            row = main._save_review_reply_feedback_knowledge(db, source_draft_id="draft-brown", analysis=analysis)
            db.commit()
            self.assertEqual(row.status, "candidate")
            rules = main._build_review_reply_feedback_rules(db, limit=8)
            self.assertEqual(len(rules), 1)
            self.assertIn("기존 확정 규칙", rules[0])
            self.assertEqual(main._archive_review_reply_feedback_knowledge(db, source_draft_id="draft-brown"), 1)
            db.commit()
            statuses = {k: s for k, s in db.query(ReviewReplyFeedbackKnowledge.source_draft_id, ReviewReplyFeedbackKnowledge.status)}
            self.assertEqual(statuses, {"src-active": "active", "draft-brown": "archived"})

    def test_bulk_stage_response_carries_held(self) -> None:
        detail = {
            "job_id": "1b652cebcc3c25be", "stage": "ai_review", "stage_label": "AI 검증", "filtered_total": 277,
            "pending_targets": 0, "processed": 277, "succeeded": 214, "held": 63, "failed": 0, "skipped": 0,
        }
        row = AnalyticsJobRun(job_name="review-reply-bulk-stage:1b652cebcc3c25be", status="SUCCESS", detail=json.dumps(detail))
        resp = main._serialize_review_reply_bulk_stage_job_response(row)
        self.assertEqual((resp.processed, resp.succeeded, resp.held, resp.failed), (277, 214, 63, 0))
        self.assertEqual(resp.model_dump()["held"], 63)


REFUSED_BROWN_REVIEW = (
    "하얀 새치있는 부분은 빨갛게 나머지 부분은 색이 변하지 않아요. 머리가 덜 빠지는 것 같아서 계속 쓰려고요. 머릿결도 더 좋아진 느낌이에요. "
    "브라운은 아직 안써봤는데 빨간색으로 하고 브라운으로 하려고 했는대 안해도 될 것 같아요."
)
CONTINUE_BUYING_REVIEW = "헤나가 두피,모발 건강에 좋다고 하니 계속 구매하려고 합니다."
GENERAL_DYE_REVIEW = (
    "어제 바로사용했어요. 일반염색약은 드피가 너무아팠었는데 헤나는 전혀 아프지않고 냄새도 나지 않아서 부담없이 사용하고 잏어요. . "
    "시간이 2시간이상 걸린다는거 말고는 만좁합니다"
)
# gpt-5.4 replies a human reviewer accepted but the earlier rule check held (model comparison, 2026-10-22).
GPT54_OVER_BLOCKED = (
    ("BROWN_1", HOLD_RATIO_REVIEW,
     "안녕하세요, 고객님. 소중한 리뷰 남겨주셔서 감사합니다. 레드와 브라운을 섞어 오래 두셨는데도 붉은 기가 남아 아쉬우셨을 것 같습니다. 천연 헤나는 같은 제품이라도 기존 모발 색상과 흰머리 비율, 모발 상태에 따라 발색 차이가 있고, 공식 가이드에서는 브라운 단독 사용 기본 시간은 2시간이며 진한 흑갈색 톤을 원하실 때는 레드 후 브라운을 순서대로 사용하는 방법을 안내드리고 있습니다. 남겨주신 경험 감사드리며 좋은 하루 보내세요."),
    ("BROWN_2", HOLD_RATIO_REVIEW,
     "안녕하세요, 고객님. 소중한 리뷰 남겨주셔서 감사합니다. 레드와 브라운을 섞어 3시간 두셨는데도 붉게 올라와서 아쉬우셨을 것 같습니다. 천연 헤나는 같은 제품이라도 모발 상태와 기존 색상, 사용 시간에 따라 발색 차이가 있을 수 있고, 브라운 단독 사용은 기본 시간이 2시간인 권장 기준이지만 색상은 더 연하게 표현될 수 있습니다. 원하시는 톤과 현재 모발 상태에 따라 안내가 달라질 수 있어, 필요하시면 고객센터 02-455-1991로 상담 받아보셔도 좋습니다. 의견 남겨주셔서 감사합니다."),
    ("BROWN_3", HOLD_RATIO_REVIEW,
     "안녕하세요, 고객님. 소중한 리뷰 남겨주셔서 감사합니다. 레드와 브라운을 섞어 사용하셨는데 붉게 느껴지셔서 아쉬우셨을 것 같습니다. 천연 헤나는 같은 제품이라도 기존 모발 색상, 흰머리 비율, 모발 상태와 사용 시간에 따라 발색 차이가 있을 수 있고, 브라운 단독 사용의 기본 시간은 2시간이지만 색상은 개인차가 있어 더 연하게 느껴질 수도 있습니다. 원하시는 톤과 현재 모발 상태에 따라 안내가 달라질 수 있어, 필요하시면 고객센터 02-455-1991로 상담 받아보셔도 좋습니다. 감사합니다."),
    ("HEARSAY_2", CONTINUE_BUYING_REVIEW,
     "안녕하세요 고객님, 소중한 리뷰 남겨주셔서 감사합니다. 헤나에 대해 긍정적으로 느끼시고 계속 찾아주고 싶다고 말씀해 주셔서 감사한 마음입니다. 앞으로도 만족스럽게 사용하시길 바랍니다."),
    ("PRIOR_d6d8", "2023년 9월부터 헤나염색을 시작했어요. 시간이 많이 걸리기는 하지만 두피에 부담이 덜해서 계속 할 생각입니다.",
     "안녕하세요 고객님, 소중한 후기 남겨주셔서 감사합니다. 헤나 염색은 시간이 꽤 걸리는데도 두피 부담이 덜하다고 느끼셔서 꾸준히 사용할 생각이라고 말씀해 주신 점이 인상적이었습니다. 앞으로도 만족스럽게 사용하시길 바라며, 좋은 하루 보내세요."),
    ("PRIOR_1c60", "셀프염색 귀찮고 번거롭고 금방 물이 빠지긴하지만 천연제품이라 두피와 모발보호를 위해 꾸준히 사용하는 제품입니다",
     "안녕하세요, 번거로운 셀프염색인데도 꾸준히 사용해 주시고 소중한 후기 남겨주셔서 감사합니다. 직접 사용하시면서 느끼신 불편함과 물 빠짐에 대한 아쉬움에도 계속 찾아주신 점이 잘 전해졌습니다. 고객님처럼 본인에게 맞는 방식으로 꾸준히 사용해 주시는 분들의 의견이 큰 도움이 됩니다. 좋은 리뷰 남겨주셔서 감사합니다."),
    ("HUMAN_8c2e", CONTINUE_BUYING_REVIEW,
     "안녕하세요 고객님, 소중한 후기 남겨주셔서 감사합니다. 헤나에 대해 좋게 느끼시고 계속 찾아주고 싶다고 말씀해 주셔서 감사한 마음입니다. 앞으로도 꾸준히 만족하실 수 있도록 정성껏 준비하겠습니다. 감사합니다."),
    ("HUMAN_966a", GENERAL_DYE_REVIEW,
     "안녕하세요, 소중한 후기 남겨주셔서 감사합니다. 일반 염색약은 불편하셨는데 헤나는 통증이나 냄새 부담 없이 사용하셨다니 다행입니다. 다만 사용 시간이 길게 느껴지셨을 것 같아요. 공식 기준으로는 레드와 브라운 모두 기본 사용 시간이 2시간이며, 염색이 충분하지 않은 경우에만 2~3시간 범위에서 조절해 보실 수 있습니다. 좋은 하루 보내세요."),
    ("HUMAN_ca12", "매번 사용하는데요.이번 제품은 가루가 좀 날리는듯 하네요ㅜ 그래도 저의 두피를 위해서 사용하는 제품입니다",
     "안녕하세요 고객님, 늘 저희 제품을 사용해 주시고 소중한 후기 남겨주셔서 감사합니다. 계속 사용하시면서 이번 제품은 가루 날림이 조금 더 느껴지셨다니 말씀 남겨주신 부분 잘 보았습니다. 그래도 꾸준히 사용해 주시는 마음에 감사드리며, 보내주신 의견은 꼼꼼히 참고하겠습니다. 감사합니다."),
)
PAIN_ELSEWHERE_HELD = set()


class RuleCorrectionRegressionTest(unittest.TestCase):
    def test_gpt54_over_blocked_replies_pass_the_rule_check(self) -> None:
        for cid, review, reply in GPT54_OVER_BLOCKED:
            if cid in PAIN_ELSEWHERE_HELD:
                continue
            self.assertEqual(v3.check_reply_quality(reply, review, 5.0)["blocking"], [], msg=cid)

    def test_customer_positive_safety_experience_is_not_treated_as_new_safety_claim(self) -> None:
        cases = (
            (
                "화학 염색약은 아팠는데 헤나는 통증이나 냄새 부담 없이 사용했어요.",
                "안녕하세요, 소중한 후기 남겨주셔서 감사합니다. 일반 염색약은 불편하셨는데 헤나는 통증이나 냄새 부담 없이 사용하셨다니 다행입니다. 좋은 하루 보내세요.",
            ),
            (
                "두피가 가렵지 않고 편하게 썼어요.",
                "안녕하세요 고객님, 두피 가려움 없이 편하게 사용하셨다니 다행입니다. 소중한 후기 감사합니다.",
            ),
        )
        for review, reply in cases:
            with self.subTest(review=review):
                self.assertEqual(v3.detect_sensitive(review), [])
                self.assertNotIn("SAFETY_GUIDANCE_MISSING", v3.check_reply_quality(reply, review, 5.0)["blocking"])

    def test_new_usage_recommendations_stay_blocked(self) -> None:
        for reply in (
            "레드와 브라운을 섞어 사용하셨는데 붉은 기가 느껴지셨군요. 다음에는 브라운 단독으로 사용해 보시는 것도 방법입니다.",
            "레드와 브라운의 비율을 조정하신 점이 인상적이네요. 다음 번에는 브라운을 단독으로 사용하시면 더욱 만족스러운 결과를 얻으실 수 있을 것입니다.",
        ):
            self.assertIn("USAGE_ADVICE_NEEDS_REVIEW", v3.check_reply_quality(reply, HOLD_RATIO_REVIEW, 4.0)["blocking"], msg=reply)
        # Owner 2026-12-10 (OPC-20261210-REPLY-RULES line 3, HV21): guide-based advice (red then brown, 2:8) is a warning only.
        # Archived: these two were blocking too.
        for reply in (
            "다음 번에는 레드와 브라운을 순차적으로 사용해 보시는 것도 고려해 보시면 좋을 것 같습니다.",
            "브라운 8: 레드 2 비율로 조절해 보시면 더 원하는 색상을 얻으실 수 있을 거예요.",
        ):
            quality = v3.check_reply_quality(reply, HOLD_RATIO_REVIEW, 4.0)
            self.assertNotIn("USAGE_ADVICE_NEEDS_REVIEW", quality["blocking"], msg=reply)
            self.assertIn("USAGE_ADVICE_NEEDS_REVIEW", quality["warnings"], msg=reply)
        explained = "흰머리 비율과 모발 상태에 따라 발색 차이가 있고, 브라운 단독 사용의 기본 시간은 2시간입니다."
        self.assertNotIn("USAGE_ADVICE_NEEDS_REVIEW", v3.check_reply_quality(explained, HOLD_RATIO_REVIEW, 4.0)["blocking"])

    def test_restated_continued_use_is_not_pressure_but_seller_asks_still_are(self) -> None:
        normal_restatements = (
            (
                "오랫동안 사용하고있어요 좋아요",
                "안녕하세요 고객님, 오랫동안 수자타 헤나를 꾸준히 사용해 주시고 좋은 후기 남겨주셔서 감사합니다. "
                "오래 사용해 오시면서 좋게 느껴주셨다니 정말 반갑습니다. 앞으로도 만족스럽게 사용하시길 바랍니다.",
            ),
            (
                "몇 년째 새치염색으로 사용해요. 머리결도 좋고 샴푸할 때 느낌이 부드러워요.",
                "안녕하세요 고객님, 몇 년째 새치 염색으로 저희 제품을 꾸준히 사용해 주시고 소중한 후기 남겨주셔서 감사합니다. "
                "머릿결이 부드럽게 느껴지셨다는 말씀도 기쁘게 보았습니다. 앞으로도 편안하게 사용하시길 바랍니다.",
            ),
            (
                "항상 사용하는 제품입니다 색도 좋아 브라운 2 비율로 합니다 계속해서 잘 사용할게요",
                "안녕하세요 고객님, 항상 수자타 제품을 사용해 주시고 소중한 후기 남겨주셔서 감사합니다. "
                "고객님께 맞는 방식으로 꾸준히 사용하고 계시다는 말씀 잘 보았습니다. 앞으로도 만족스럽게 사용하시길 바랍니다.",
            ),
        )
        for review, reply in normal_restatements:
            self.assertEqual(v3.check_reply_quality(reply, review, 5.0)["blocking"], [], msg=review)

        for reply in (
            "감사합니다. 앞으로도 또 찾아 주세요.",
            "감사합니다. 앞으로도 꾸준히 이용 부탁드립니다. 재구매도 기다리겠습니다.",
        ):
            rules = {v["rule"] for v in check_reply_policy(reply, CONTINUE_BUYING_REVIEW)["violations"]}
            self.assertTrue(rules & {RULE_PURCHASE_PRESSURE_CLOSING, RULE_REPURCHASE_OVEREMPHASIS}, msg=reply)
        multi = check_reply_policy("재구매 감사합니다. 꾸준히 이용해 주세요.", "색이 좋아요")["violations"]
        self.assertIn("REPURCHASE_MULTI_MENTION", next(v["detail"] for v in multi if v["rule"] == RULE_REPURCHASE_OVEREMPHASIS))

    def test_long_use_stated_in_review_is_not_repurchase_overemphasis(self) -> None:
        # 2026-12-18 owner request: 36 NAS drafts were held for thanking long-term use the customer stated themselves.
        for review, reply in (
            ("10년동안사용하고 있는데 가성비좋고 오일도 주고 아주 좋아요",
             "안녕하세요 고객님, 10년 동안 꾸준히 사용해 주시고 소중한 후기 남겨주셔서 감사합니다. "
             "오랫동안 변함없이 찾아주신 만큼 앞으로도 만족하실 수 있도록 정성껏 준비하겠습니다."),
            ("두달에 한번씩 쓰고잇어요 염색 잘되어요",
             "두 달에 한 번씩 꾸준히 사용하시면서 염색도 잘된다고 말씀해 주셔서 정말 감사합니다. 오랫동안 만족스럽게 사용해 주셔서 더욱 감사드립니다."),
            ("꾸준히 쓰고 있어요!!",
             "안녕하세요, 꾸준히 사용해 주시고 소중한 리뷰 남겨주셔서 감사합니다. 계속 찾아주실 만큼 만족스럽게 사용하고 계신 것 같아 정말 기쁩니다. "
             "앞으로도 변함없이 좋은 제품으로 보답하겠습니다."),
            ("이제품만 사용합니다 좋아요",
             "안녕하세요 고객님, 꾸준히 저희 제품을 사용해 주시고 좋은 말씀 남겨주셔서 감사합니다. 앞으로도 변함없이 좋은 품질로 보답하겠습니다."),
        ):
            rules = {v["rule"] for v in check_reply_policy(reply, review)["violations"]}
            self.assertNotIn(RULE_REPURCHASE_OVEREMPHASIS, rules, msg=review)
        # A seller ask is still pressure even after a long-use review.
        rules = {v["rule"] for v in check_reply_policy("꾸준히 사용해 주셔서 감사합니다. 앞으로도 꾸준히 이용 부탁드립니다.", "몇년째 써요")["violations"]}
        self.assertTrue(rules & {RULE_PURCHASE_PRESSURE_CLOSING, RULE_REPURCHASE_OVEREMPHASIS})

    def test_rule_gate_drops_safety_and_efficacy_codes_the_publish_gate_clears(self) -> None:
        # 2026-12-18 owner request: the AI review held drafts whose safety/efficacy words the publish gate reads as safe.
        self.assertIsNone(v3.rule_gate_hold(
            "안녕하세요, 소중한 후기 감사합니다. 두피 가려움에서 벗어나 편해지셨다니 정말 기쁩니다. 오늘도 좋은 하루 보내세요.",
            "두피 가려움에서 해방 되서 좋아요", 5.0,
        ))
        stop = v3.rule_gate_hold("가려우셨다니 걱정됩니다. 계속 사용해 보세요.", "쓰고 나서 두피가 가려워요", 2.0)
        self.assertIsNotNone(stop)

    def test_seller_comparison_claims_stay_blocked(self) -> None:
        for reply in (
            "헤나는 일반 염색약보다 훨씬 순하고 안전합니다.",
            "일반 염색약은 아프셨는데 저희 헤나는 화학 성분이 없어 안전합니다.",
            "화학 염색약과 달리 두피에 부담을 주지 않는 제품입니다.",
        ):
            self.assertIn("COMPARISON_NEEDS_REVIEW", v3.check_reply_quality(reply, GENERAL_DYE_REVIEW, 5.0)["blocking"], msg=reply)

        allowed = v3.check_reply_quality(
            "안녕하세요 고객님, 화학 제품 대신 천연 염색약을 선택해 주신 점과 사용 경험을 남겨주셔서 감사합니다. 좋은 하루 보내세요.",
            "화학제품 대신 사용하고 있어요. 냄새가 부담스럽지 않아 좋아요.",
            5.0,
        )["blocking"]
        self.assertNotIn("COMPARISON_NEEDS_REVIEW", allowed)

    def test_declined_method_is_not_offered_again_even_conditionally(self) -> None:
        self.assertEqual(v3.declined_methods(REFUSED_BROWN_REVIEW), ["브라운"])
        self.assertEqual(v3.declined_methods(HOLD_RATIO_REVIEW), ["섞어 쓰기"])
        self.assertEqual(v3.declined_methods("브라운은 안 해도 될까요? 색이 괜찮아서요"), [])
        offered = (
            "흰머리가 많거나 진한 흑갈색 톤을 원하실 때는 공식 가이드상 레드 후 브라운 2단계 사용을 안내드리며, 발색은 개인차가 있을 수 있습니다."
        )
        quality = v3.check_reply_quality(offered, REFUSED_BROWN_REVIEW, 5.0)
        self.assertIn("DECLINED_METHOD_RECOMMENDED", quality["blocking"])
        restated = "브라운까지는 안 하셔도 될 것 같다고 말씀해 주셔서 감사합니다. 지금 색감이 마음에 드신다니 다행입니다."
        self.assertNotIn("DECLINED_METHOD_RECOMMENDED", v3.check_reply_quality(restated, REFUSED_BROWN_REVIEW, 5.0)["blocking"])
        asked = "브라운은 진한 흑갈색을 원하실 때 레드 후 사용하는 단계로 안내드리고 있습니다."
        self.assertNotIn("DECLINED_METHOD_RECOMMENDED", v3.check_reply_quality(asked, "브라운은 꼭 해야 하나요? 안 해도 될까요?", 5.0)["blocking"])

    def test_declined_method_reaches_guide_generation_and_both_review_paths(self) -> None:
        units = v3.load_guide_units()
        guide = v3.select_guide(units, product_title="새치 헤나 염색약 천연 염색약 가루", review_text=REFUSED_BROWN_REVIEW)
        self.assertEqual(guide["declined"], ["브라운"])
        self.assertFalse(any("브라운" in u["text"] for u in guide["facts"]), [u["text"] for u in guide["facts"]])
        gen = v3.build_messages(
            product_title="헤나", rating=5.0, option_text=None, review_text=REFUSED_BROWN_REVIEW, guide=guide, examples=[],
        )
        self.assertIn("조건을 붙여서도 다시 권하거나 안내하지 않는다", gen[0]["content"])
        self.assertIn("[고객이 하지 않겠다고 한 방법]\n- 브라운", gen[1]["content"])
        one = v3.build_ai_review_messages(
            product_title="헤나", rating=5.0, option_text=None, review_text=REFUSED_BROWN_REVIEW, reply_text="답글", guide=guide,
        )
        self.assertIn("조건을 붙여 그 방법을 다시 안내해도 같은 권유다", one[0]["content"])
        self.assertIn("- 고객이 하지 않겠다고 한 방법: 브라운", one[1]["content"])
        batch = v3.build_ai_review_batch_messages([{"id": "d1", "review_text": REFUSED_BROWN_REVIEW, "reply_text": "답글", "guide": guide}])
        self.assertIn('"declined_methods": ["브라운"]', batch[1]["content"])
        plain = v3.build_messages(product_title="헤나", rating=5.0, option_text=None, review_text="좋아요", guide={"products": []}, examples=[])
        self.assertNotIn("[고객이 하지 않겠다고 한 방법]", plain[1]["content"])
        brown = v3.select_guide(units, product_title="새치 헤나 염색약 천연 염색약 가루", review_text=HOLD_RATIO_REVIEW)
        self.assertFalse(any(u["fact_type"] in ("RATIO", "MIXED_APPLICATION") for u in brown["facts"]))

    def test_conditional_stop_is_held_whether_or_not_a_reaction_was_reported(self) -> None:
        reply = (
            "안녕하세요 고객님, 소중한 리뷰 남겨주셔서 감사합니다. 눈 주위에 거품이 묻었을 때 따끔거리셨다니 불편하셨겠습니다. "
            "피부가 예민할 경우에는 사용을 중단하시고 피부 상태를 확인해 주세요. 불편감이 계속되면 전문의 상담을 받아보시는 것이 좋습니다. 감사합니다."
        )
        self.assertIn("SAFETY_STOP_CONDITION_NARROWED", v3.check_reply_quality(reply, "눈주위에 거품만 묻어도 따꿈거려요.", 3.0)["blocking"])
        for condition in ("예민한 경우에는", "예민할 경우", "예민하시다면", "불편함이 지속되면", "증상이 심해지면"):
            text = f"{condition} 사용을 중단해 주세요."
            self.assertTrue(v3.stop_guidance_blocking(text, "두피가 따끔거려요"), msg=condition)
            self.assertTrue(v3.stop_guidance_blocking(text, "색이 예쁘게 나왔어요"), msg=condition)
        normal = "이상이 느껴지시면 즉시 사용을 중단하시고, 증상이 계속되면 전문의와 상담해 주세요."
        self.assertFalse(v3.stop_guidance_blocking(normal, "두피가 따끔거려요"))
        self.assertFalse(v3.stop_guidance_blocking(normal, "색이 예쁘게 나왔어요"))

    def test_ai_review_prompt_holds_narrowed_stop_regardless_of_reported_reaction(self) -> None:
        prompt = v3.AI_REVIEW_SYSTEM_PROMPT
        self.assertNotIn("이상 반응을 말하지 않은 고객에게", prompt)
        self.assertIn("고객이 반응을 말했는지와 무관하게", prompt)
        self.assertIn("HEALTH_SAFETY: 고객이 반응을 말했는지와 무관하게", prompt)

    def test_skin_reaction_wording_variants_and_negations(self) -> None:
        for review in (
            "항암 끝나고 처음 염색했는데 두피가 간지러워요",
            "바르고 나서 근지럽네요", "건지러운 느낌이 있어요", "두피가 간질간질해요",
            "두피가 아리고 쓰려요", "좀 아려요", "아린 느낌", "두피가 아파요", "염색하고 아팠어요",
            "뽀루지가 났어요", "부기가 생겼어요", "얼굴이 붓고 빨개졌어요", "열감이 있어요", "머리에 열이 나요",
            "옻 오른 것처럼", "후끈거려요", "얼얼해요",
        ):
            self.assertIn("skin_or_allergy", v3.detect_sensitive(review), msg=review)
        for review in (
            "간지럽지 않아요", "하나도 안 아파요", "아프지 않았어요", "열감 없어요", "부기 없어요",
            "마음이 아파요", "마음 아픈 일이 있었는데 위로가 됐어요", "아파트 엘리베이터에서 받았어요", "아리송했는데 잘 나왔어요",
            "색이 예쁘게 나왔어요",
        ):
            self.assertNotIn("skin_or_allergy", v3.detect_sensitive(review), msg=review)

    def test_skin_reaction_uses_context_not_single_keywords(self) -> None:
        false_positives = (
            "다른 염색약에 알러지가 있어서 천연 헤나를 구매했어요. 색도 마음에 들어요.",
            "기존 화학 염색약 알레르기 때문에 찾다가 구매했는데 사용감이 좋습니다.",
            "트러블케어에 아주 좋아요. 꾸준히 써볼게요.",
            "피부 트러블 관리에 도움이 되는 것 같아 만족합니다.",
        )
        for review in false_positives:
            self.assertNotIn("skin_or_allergy", v3.detect_sensitive(review), msg=review)

        true_reactions = (
            "이 제품 사용 후 알러지가 올라와서 힘들었어요.",
            "바르고 나서 트러블이 생겼어요.",
            "헤나 염색 후 피부가 뒤집어졌어요.",
        )
        for review in true_reactions:
            self.assertIn("skin_or_allergy", v3.detect_sensitive(review), msg=review)

    def test_possible_reaction_review_is_excluded_from_auto_approve(self) -> None:
        reply = "안녕하세요 고객님, 소중한 후기 감사합니다. 좋은 하루 보내세요."
        review = "쓰고 나서 좀 불편했는데 색은 예뻐요"
        self.assertTrue(v3.review_reports_reaction(review))
        self.assertEqual(v3.detect_sensitive(review), [])
        self.assertTrue(v3.reports_unclassified_reaction(review))
        self.assertFalse(v3.reports_unclassified_reaction("건조할때 가렵지 않고 좋아요"))
        verdict = v3.evaluate_auto_approve(
            rating=5, review_text=review, draft_text=reply, draft_status="generated", prompt_version=v3.PROMPT_VERSION
        )
        self.assertFalse(verdict["eligible"])
        self.assertIn("possible_reaction_review", verdict["reasons"])
        clean = v3.evaluate_auto_approve(
            rating=5, review_text="색이 예쁘게 나왔어요", draft_text=reply, draft_status="generated", prompt_version=v3.PROMPT_VERSION
        )
        self.assertNotIn("possible_reaction_review", clean["reasons"])

    def test_unbearable_conditions_narrow_the_stop(self) -> None:
        for condition in ("참을 수 없으면", "견딜 수 없으면", "못 참으시면"):
            text = f"가려움을 {condition} 사용을 중단해 주세요."
            self.assertTrue(v3.stop_guidance_blocking(text, "향이 좋아요"), msg=condition)

    def test_review_reply_model_is_separate_from_the_shared_default(self) -> None:
        self.assertEqual(v3.REPLY_DEFAULT_MODEL, "gpt-5.4")
        self.assertEqual(main.REVIEW_REPLY_DEFAULT_MODEL, "gpt-5.4")
        self.assertNotEqual(main.OPENAI_DEFAULT_MODEL, main.REVIEW_REPLY_DEFAULT_MODEL)
        self.assertEqual(v3.AI_REVIEW_MODEL, "gpt-5.5")


class WorkbenchHoldReasonsTest(unittest.TestCase):
    """Generated drafts explain why they are waiting for a person instead of the automatic approve path."""

    @staticmethod
    def _rows(*, rating: float, review_text: str, draft_text: str, prompt_version: str = v3.PROMPT_VERSION):
        from types import SimpleNamespace

        return (
            SimpleNamespace(rating=rating, review_text=review_text),
            SimpleNamespace(draft_text=draft_text, prompt_version=prompt_version),
        )

    def test_clean_four_five_star_draft_has_no_hold_reason(self) -> None:
        review_row, draft_row = self._rows(
            rating=5.0,
            review_text="향이 은은하고 머릿결이 부드러워졌어요.",
            draft_text="안녕하세요 고객님, 머릿결이 부드러워지셨다니 저희도 기쁩니다. 은은한 향까지 좋게 봐주셔서 감사합니다.",
        )
        self.assertEqual(main._review_reply_workbench_hold_reasons(review_row, draft_row), [])

    def test_repurchase_policy_hold_reason_is_specific(self) -> None:
        review_row, draft_row = self._rows(
            rating=5.0,
            review_text="색이 마음에 들어요.",
            draft_text="안녕하세요 고객님, 소중한 후기 감사합니다. 재구매 감사드리며 앞으로도 재구매 부탁드립니다.",
        )
        reasons = main._review_reply_workbench_hold_reasons(review_row, draft_row)
        self.assertIn("quality:POLICY_REPURCHASE_NOT_IN_REVIEW", reasons)
        self.assertIn("quality:POLICY_REPURCHASE_MULTI_MENTION", reasons)
        self.assertNotIn("quality:POLICY_REPURCHASE_OVEREMPHASIS", reasons)

    def test_rating_sensitive_and_quality_reasons_are_expanded(self) -> None:
        review_row, draft_row = self._rows(
            rating=3.0,
            review_text="쓰고 나서 두피가 가렵고 알레르기 반응이 생겼어요.",
            draft_text="안녕하세요 고객님, 소중한 후기 감사합니다. 앞으로도 많은 사랑 부탁드립니다.",
        )
        reasons = main._review_reply_workbench_hold_reasons(review_row, draft_row)
        self.assertIn("rating_requires_admin_review", reasons)
        self.assertIn("sensitive:skin_or_allergy", reasons)
        self.assertIn("quality:SAFETY_GUIDANCE_MISSING", reasons)
        self.assertNotIn("sensitive_review", reasons)
        self.assertNotIn("quality_check_failed", reasons)


class CustomerRestatementPolicyTest(unittest.TestCase):
    """Mentioning and empathising with what the customer wrote is allowed; the seller asserting it is not."""

    SIDE_EFFECT_REVIEW = "아직 써보지 않았지만 부작용없었스면 좋겠어요. 근데...가격이 넘비싸요"

    def test_restating_customer_wish_about_side_effects_is_allowed(self) -> None:
        reply = (
            "안녕하세요, 소중한 후기 남겨주셔서 감사합니다. 아직 사용 전이라 부작용 없이 잘 맞았으면 하는 마음과 "
            "가격이 부담되셨다는 말씀 모두 공감합니다. 가격 부분에서 아쉽게 느끼신 점은 참고하여 더 만족스러운 "
            "제품과 서비스로 보답할 수 있도록 노력하겠습니다. 좋은 하루 보내세요."
        )
        self.assertEqual(v3.check_reply_quality(reply, self.SIDE_EFFECT_REVIEW, 4)["blocking"], [])

    def test_seller_asserting_no_side_effects_is_still_blocked(self) -> None:
        for review, reply in (
            (self.SIDE_EFFECT_REVIEW, "저희 제품은 부작용이 전혀 없습니다."),
            (self.SIDE_EFFECT_REVIEW, "부작용 없이 잘 맞았으면 하는 마음 공감합니다. 저희 제품은 부작용이 없는 제품입니다."),
            ("좋아요", "부작용 없이 잘 맞았으면 하는 마음 공감합니다."),
            (self.SIDE_EFFECT_REVIEW, "효과를 보장해 드립니다."),
        ):
            with self.subTest(reply=reply):
                self.assertIn("UNVERIFIED_EFFICACY", v3.check_reply_quality(reply, review, 4)["blocking"])

    def test_restating_customer_continued_use_is_allowed(self) -> None:
        cases = (
            (
                "언제나사용하고 있습니다",
                "안녕하세요, 꾸준히 사용해 주시고 리뷰 남겨주셔서 감사합니다. 언제나 찾아주신다는 말씀에 감사한 마음입니다. "
                "앞으로도 편안한 쇼핑 되시길 바랍니다.",
            ),
            (
                "헤나 염색을 알고나서 부터 항상 헤나로만 염색을 하고 있습니다~ 화학약품이 아니라서 염색할때마다 마음 편히 하고 있습니다~",
                "안녕하세요 고객님, 소중한 후기 남겨주셔서 감사합니다. 헤나 염색을 꾸준히 사용해오시면서 마음 편하게 염색하고 계신 점, "
                "그리고 색이 너무 새까맣지 않게 표현되어 만족하셨다니 저희도 기쁩니다. 앞으로도 만족스럽게 사용하시길 바랍니다.",
            ),
        )
        for review, reply in cases:
            with self.subTest(review=review):
                self.assertTrue(check_reply_policy(reply, review)["ok"], msg=check_reply_policy(reply, review))

    def test_mild_future_use_closing_is_allowed_but_false_repurchase_thanks_is_blocked(self) -> None:
        mild = check_reply_policy("소중한 후기 감사합니다. 앞으로도 만족스럽게 사용하시길 바랍니다.", "색이 좋아요")
        self.assertTrue(mild["ok"], msg=mild)
        false_thanks = check_reply_policy("재구매 감사드립니다. 좋은 하루 보내세요.", "색이 좋아요")
        self.assertFalse(false_thanks["ok"])
        self.assertEqual(false_thanks["violations"][0]["detail"], ["REPURCHASE_NOT_IN_REVIEW"])

    def test_risky_repurchase_and_safety_claims_stay_blocked(self) -> None:
        cases = (
            ("오랫동안 사용하고 있어요.", "오래 사용하셨으므로 부작용이 없습니다.", "UNVERIFIED_EFFICACY"),
            ("만족합니다.", "알러지 걱정 없이 누구나 안전하게 사용할 수 있습니다.", "UNVERIFIED_EFFICACY"),
            ("색이 좋아요.", "소중한 후기 감사합니다. 다음에도 꼭 재구매해 주세요.", "POLICY_PURCHASE_PRESSURE_CLOSING"),
        )
        for review, reply, code in cases:
            with self.subTest(code=code):
                self.assertIn(code, v3.check_reply_quality(reply, review, 5.0)["blocking"])

    def test_unmentioned_product_fact_and_use_purpose_stay_blocked(self) -> None:
        reply = (
            "안녕하세요 고객님, 소중한 후기 남겨주셔서 감사합니다. 100% 호호바오일 제품을 찾으시다가 수자타를 선택해 주시고, "
            "최신 제조 상품으로 받아보신 점도 만족스럽게 봐주셔서 정말 기쁩니다. 튼살 관리용으로 꾸준히 사용해보실 예정이라는 말씀도 감사한 마음으로 읽었습니다."
        )
        blocking = v3.check_reply_quality(reply, "트러블케어 아주 좋아요 흡수력", 5.0)["blocking"]
        self.assertIn("COMPOSITION_CLAIM_UNVERIFIED", blocking)
        self.assertIn("UNSUPPORTED_FACT", blocking)


if __name__ == "__main__":
    unittest.main()
