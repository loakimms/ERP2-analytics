import json
import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
import review_reply_generation_v3 as review_reply_v3
from db import (
    AnalyticsJobRun,
    NaverReviewRaw,
    NaverReviewReplyRaw,
    ReviewReplyDraft,
    ReviewReplyDraftRevision,
    ReviewReplyFeedbackKnowledge,
    SessionLocal,
    init_db,
)
from review_reply_lineage import STAGE_APPROVED_REPLY as APPROVED

PRODUCT_URL = "https://smartstore.naver.com/testmall/products/9902"
RANGE = {"product_url": PRODUCT_URL, "date_from": "2024-04-01", "date_to": "2024-04-30"}


class ReviewReplyBulkStatusPersistenceTest(unittest.TestCase):
    """Bulk approve/reject must report exactly the rows that are committed, re-read through a new session."""

    def setUp(self) -> None:
        init_db()
        self.client = TestClient(main.app)
        with SessionLocal() as db:
            for model in (
                AnalyticsJobRun,
                ReviewReplyDraftRevision,
                ReviewReplyFeedbackKnowledge,
                NaverReviewReplyRaw,
                ReviewReplyDraft,
                NaverReviewRaw,
            ):
                db.query(model).delete(synchronize_session=False)
            db.commit()

    def _seed(self, statuses: dict[str, str], *, ai: dict[str, str] | None = None) -> None:
        with SessionLocal() as db:
            for key, status in statuses.items():
                db.add(
                    NaverReviewRaw(
                        review_key=key,
                        product_url=PRODUCT_URL,
                        review_id_original=key,
                        review_written_at=date(2024, 4, 15),
                        rating=5.0,
                        review_text=f"{key} 리뷰 본문",
                        reviewer_masked_id="user****",
                        text_hash=f"hash-{key}",
                        reply_exists_flag=False,
                    )
                )
                db.add(
                    ReviewReplyDraft(
                        draft_id=f"draft-{key}",
                        review_key=key,
                        status=status,
                        draft_text=f"{key} 답글 초안",
                        model_name="gpt-test",
                        prompt_version="review_reply_v3",
                    )
                )
            db.flush()
            for key, verdict in (ai or {}).items():
                row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == f"draft-{key}").one()
                main._record_review_reply_ai_review(
                    db, row, stage=review_reply_v3.AI_REVIEW_STAGE, source=f"ai_review_v1:{verdict}::gpt-test:seed"
                )
            db.commit()

    def _run(self, stage: str, keys: list[str], job_id: str) -> dict:
        targets = [f"draft-{key}" for key in keys]
        main._run_review_reply_bulk_stage_job(
            job_id=job_id,
            run_date=date(2024, 4, 30),
            stage=stage,
            filtered_total=len(targets),
            target_ids=targets,
            product_url=PRODUCT_URL,
            model=None,
            style_level=3,
            style_controls=None,
            max_pages=1,
        )
        return self._job(job_id)

    def _job(self, job_id: str) -> dict:
        with SessionLocal() as db:
            row = db.query(AnalyticsJobRun).filter(AnalyticsJobRun.job_name == main._review_reply_bulk_stage_job_name(job_id)).one()
            return {"status": row.status, **json.loads(row.detail)}

    def _stored(self) -> dict[str, ReviewReplyDraft]:
        with SessionLocal() as db:
            rows = db.query(ReviewReplyDraft).all()
            db.expunge_all()
        return {row.draft_id: row for row in rows}

    def _approved_revisions(self) -> dict[str, int]:
        with SessionLocal() as db:
            rows = db.query(ReviewReplyDraftRevision.draft_id).filter(ReviewReplyDraftRevision.stage == APPROVED).all()
        counts: dict[str, int] = {}
        for (draft_id,) in rows:
            counts[draft_id] = counts.get(draft_id, 0) + 1
        return counts

    def _assert_job_matches_db(self, job: dict, target_status: str, keys: list[str]) -> None:
        stored = self._stored()
        persisted = sum(1 for key in keys if stored[f"draft-{key}"].status == target_status)
        self.assertEqual(job["succeeded"], persisted, msg=job)
        self.assertEqual(job["processed"], len(keys), msg=job)
        self.assertEqual(job["succeeded"] + job["failed"] + job["skipped"], job["processed"], msg=job)

    def test_single_approval_is_persisted(self) -> None:
        self._seed({"a": "generated"})
        job = self._run("approve", ["a"], "job-one")
        stored = self._stored()["draft-a"]
        self.assertEqual(stored.status, "approved")
        self.assertIsNotNone(stored.approved_at)
        self.assertEqual(stored.approved_text, "a 답글 초안")
        self.assertEqual(self._approved_revisions(), {"draft-a": 1})
        self.assertEqual((job["status"], job["succeeded"], job["failed"], job["skipped"]), ("SUCCESS", 1, 0, 0))
        self._assert_job_matches_db(job, "approved", ["a"])

    def test_every_approval_including_the_last_is_persisted(self) -> None:
        keys = ["a", "b", "c"]
        self._seed({key: "generated" for key in keys})
        job = self._run("approve", keys, "job-three")
        stored = self._stored()
        self.assertEqual([stored[f"draft-{key}"].status for key in keys], ["approved"] * 3)
        self.assertEqual(stored["draft-c"].status, "approved")
        self.assertEqual(self._approved_revisions(), {f"draft-{key}": 1 for key in keys})
        self.assertEqual((job["status"], job["succeeded"], job["pending_targets"]), ("SUCCESS", 3, 0))
        self._assert_job_matches_db(job, "approved", keys)

    def test_failed_draft_rolls_back_alone_and_job_is_partial(self) -> None:
        keys = ["a", "b", "c"]
        self._seed({key: "generated" for key in keys})
        real_apply = main._apply_review_reply_draft_status_change

        def apply_then_fail_on_b(db, **kwargs):
            row = real_apply(db, **kwargs)
            if kwargs["draft_id"] == "draft-b":
                db.flush()
                raise RuntimeError("simulated write failure")
            return row

        with patch("main._apply_review_reply_draft_status_change", side_effect=apply_then_fail_on_b):
            job = self._run("approve", keys, "job-partial")
        stored = self._stored()
        self.assertEqual(stored["draft-a"].status, "approved")
        self.assertEqual(stored["draft-b"].status, "generated")
        self.assertIsNone(stored["draft-b"].approved_at)
        self.assertEqual(stored["draft-c"].status, "approved")
        self.assertEqual(self._approved_revisions(), {"draft-a": 1, "draft-c": 1})
        self.assertEqual((job["status"], job["succeeded"], job["failed"], job["skipped"]), ("PARTIAL", 2, 1, 0))
        self.assertIn("simulated write failure", job["detail"])
        self._assert_job_matches_db(job, "approved", keys)

    def test_bulk_rejection_is_persisted_with_rejection_history(self) -> None:
        keys = ["a", "b", "c"]
        self._seed({key: "generated" for key in keys})
        job = self._run("reject", keys, "job-reject")
        stored = self._stored()
        for key in keys:
            row = stored[f"draft-{key}"]
            self.assertEqual(row.status, "rejected")
            self.assertEqual(row.rejection_comment, "슈퍼관리자 일괄 반려")
            self.assertIn("bulk_rejected", row.rejection_analysis_json)
            self.assertIsNotNone(row.rejection_analyzed_at)
        with SessionLocal() as db:
            history = main._get_review_reply_rejection_history_counts(db, keys)
        self.assertEqual({key: history.get(key, 0) > 0 for key in keys}, {key: True for key in keys})
        self.assertEqual(self._approved_revisions(), {})
        self.assertEqual((job["status"], job["succeeded"]), ("SUCCESS", 3))
        self._assert_job_matches_db(job, "rejected", keys)

    def test_only_skipped_targets_are_not_reported_as_success(self) -> None:
        keys = ["a", "b"]
        self._seed({key: "approved" for key in keys})
        job = self._run("approve", keys, "job-skip")
        self.assertEqual((job["status"], job["succeeded"], job["skipped"], job["failed"]), ("FAILED", 0, 2, 0))
        self.assertIn("DB에 저장된 건이 없습니다", job["detail"])
        self.assertIn("already_approved x2", job["detail"])
        self.assertEqual(self._approved_revisions(), {})
        self.assertEqual(job["processed"], 2)
        self.assertEqual({row.status for row in self._stored().values()}, {"approved"})

    def test_rerun_does_not_duplicate_history_or_count_success_twice(self) -> None:
        keys = ["a", "b"]
        self._seed({key: "generated" for key in keys})
        first = self._run("approve", keys, "job-first")
        approved_at = {key: self._stored()[f"draft-{key}"].approved_at for key in keys}
        second = self._run("approve", keys, "job-second")
        self.assertEqual((first["status"], first["succeeded"]), ("SUCCESS", 2))
        self.assertEqual((second["status"], second["succeeded"], second["skipped"]), ("FAILED", 0, 2))
        self.assertEqual(self._approved_revisions(), {"draft-a": 1, "draft-b": 1})
        self.assertEqual({key: self._stored()[f"draft-{key}"].approved_at for key in keys}, approved_at)
        self.assertEqual(self._job("job-first")["succeeded"], 2)

    def test_reject_does_not_touch_already_approved_drafts(self) -> None:
        self._seed({"a": "approved", "b": "generated"})
        job = self._run("reject", ["a", "b"], "job-mixed")
        stored = self._stored()
        self.assertEqual((stored["draft-a"].status, stored["draft-b"].status), ("approved", "rejected"))
        self.assertIsNone(stored["draft-a"].rejection_comment)
        self.assertEqual((job["status"], job["succeeded"], job["skipped"]), ("PARTIAL", 1, 1))

    def test_bulk_approve_endpoint_only_approves_ai_pass_and_workbench_counts_match(self) -> None:
        self._seed(
            {"pass1": "generated", "pass2": "generated", "hold": "generated", "waiting": "generated"},
            ai={"pass1": "PASS", "pass2": "PASS", "hold": "HOLD"},
        )
        with patch("main.require_role_level", return_value=["superadmin"]):
            before = self.client.get("/reviews/workbench", params=RANGE).json()["dashboard"]
            resp = self.client.post("/reviews/reply-bulk-stage/start", json={**RANGE, "stage": "approve", "status_filter": "all"})
            self.assertEqual(resp.status_code, 200, msg=resp.text)
            job_id = resp.json()["job_id"]
            status = self.client.get("/reviews/reply-bulk-stage/status", params={"job_id": job_id}).json()
            after = self.client.get("/reviews/workbench", params=RANGE).json()["dashboard"]
        stored = self._stored()
        self.assertEqual(
            {key: stored[f"draft-{key}"].status for key in ("pass1", "pass2", "hold", "waiting")},
            {"pass1": "approved", "pass2": "approved", "hold": "generated", "waiting": "generated"},
        )
        self.assertEqual((status["status"], status["succeeded"], status["failed"], status["skipped"]), ("SUCCESS", 2, 0, 0))
        self.assertEqual(before["approval_waiting_count"], 2)
        self.assertEqual(after["approval_waiting_count"], 0)
        self.assertEqual(after["approved_count"] - before["approved_count"], status["succeeded"])
        self.assertEqual(after["ai_review_hold_count"], before["ai_review_hold_count"])


if __name__ == "__main__":
    unittest.main()
