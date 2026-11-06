import unittest
from datetime import date, datetime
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

PRODUCT_URL = "https://smartstore.naver.com/testmall/products/9901"
RANGE = {"product_url": PRODUCT_URL, "date_from": "2024-03-01", "date_to": "2024-03-31"}


class ReviewWorkflowStageAndRecheckTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        self.client = TestClient(main.app)
        with SessionLocal() as db:
            db.query(AnalyticsJobRun).delete(synchronize_session=False)
            db.query(ReviewReplyDraftRevision).delete(synchronize_session=False)
            db.query(ReviewReplyFeedbackKnowledge).delete(synchronize_session=False)
            db.query(NaverReviewReplyRaw).delete(synchronize_session=False)
            db.query(ReviewReplyDraft).delete(synchronize_session=False)
            db.query(NaverReviewRaw).delete(synchronize_session=False)
            db.commit()
        self._seed()

    def _review(self, db, key: str, *, rating: float = 5.0, reply_exists: bool = False, collect: str | None = None) -> None:
        db.add(
            NaverReviewRaw(
                review_key=key,
                product_url=PRODUCT_URL,
                review_id_original=key,
                review_written_at=date(2024, 3, 15),
                rating=rating,
                review_text=f"{key} 리뷰 본문",
                reviewer_masked_id="user****",
                text_hash=f"hash-{key}",
                reply_exists_flag=reply_exists,
                reply_collect_status=collect,
            )
        )

    def _draft(self, db, key: str, status: str, *, published: bool = False) -> ReviewReplyDraft:
        row = ReviewReplyDraft(
            draft_id=f"draft-{key}",
            review_key=key,
            status=status,
            draft_text=f"{key} 답글 초안",
            model_name="gpt-test",
            prompt_version="review_reply_v3",
            published_at=datetime(2024, 3, 20) if published else None,
        )
        db.add(row)
        return row

    def _ai(self, db, row: ReviewReplyDraft, verdict: str) -> None:
        main._record_review_reply_ai_review(
            db,
            row,
            stage=review_reply_v3.AI_REVIEW_STAGE,
            source=f"ai_review_v1:{verdict}::gpt-test:seed",
        )

    def _seed(self) -> None:
        with SessionLocal() as db:
            self._review(db, "new")
            self._review(db, "rejected")
            self._draft(db, "rejected", "rejected")
            self._review(db, "waiting")
            self._draft(db, "waiting", "generated")
            self._review(db, "pass")
            self._review(db, "hold", rating=2.0)
            self._review(db, "unavailable")
            self._review(db, "stale")
            self._review(db, "approved_hold")
            self._review(db, "posted_erp2", reply_exists=True, collect="done")
            self._review(db, "posted_existing", reply_exists=True, collect="pending")
            db.add(NaverReviewReplyRaw(review_key="posted_erp2", reply_text="ERP2가 게시한 답글"))
            db.flush()
            self._ai(db, self._draft(db, "pass", "generated"), "PASS")
            self._ai(db, self._draft(db, "hold", "generated"), "HOLD")
            self._ai(db, self._draft(db, "unavailable", "generated"), "UNAVAILABLE")
            stale = self._draft(db, "stale", "generated")
            self._ai(db, stale, "HOLD")
            stale.draft_text = "관리자가 고친 새 문장"
            self._ai(db, self._draft(db, "approved_hold", "approved"), "HOLD")
            self._ai(db, self._draft(db, "posted_erp2", "approved", published=True), "HOLD")
            db.commit()

    def _workbench(self, **params):
        resp = self.client.get("/reviews/workbench", params={**RANGE, **params})
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        return resp.json()

    def test_each_review_is_counted_in_exactly_one_workflow_stage(self) -> None:
        body = self._workbench()
        dashboard = body["dashboard"]
        stages = {item["review_key"]: item["workflow_stage"] for item in body["items"]}
        self.assertEqual(
            stages,
            {
                "new": "unwritten",
                "rejected": "unwritten",
                "waiting": "ai_review_waiting",
                "stale": "ai_review_waiting",
                "pass": "approval_waiting",
                "hold": "ai_review_hold",
                "unavailable": "ai_review_hold",
                "approved_hold": "approved",
                "posted_erp2": "posted",
                "posted_existing": "posted",
            },
        )
        self.assertEqual(dashboard["unwritten_count"], 2)
        self.assertEqual(dashboard["rewrite_needed_count"], 1)
        self.assertEqual(dashboard["ai_review_waiting_count"], 2)
        self.assertEqual(dashboard["ai_review_hold_count"], 2)
        self.assertEqual(dashboard["approval_waiting_count"], 1)
        self.assertEqual(dashboard["approved_count"], 1)
        self.assertEqual(dashboard["posted_count"], 2)
        self.assertEqual(dashboard["posted_erp2_count"], 1)
        self.assertEqual(dashboard["posted_existing_count"], 1)
        self.assertEqual(dashboard["posted_enrichment_count"], 1)
        stage_total = sum(
            dashboard[name]
            for name in ("unwritten_count", "ai_review_waiting_count", "ai_review_hold_count", "approval_waiting_count", "approved_count", "posted_count")
        )
        self.assertEqual(stage_total, dashboard["total_reviews"])
        sources = {item["review_key"]: item["posted_source"] for item in body["items"] if item["workflow_stage"] == "posted"}
        self.assertEqual(sources, {"posted_erp2": "erp2", "posted_existing": "existing"})

    def test_stage_filter_and_rating_filter_share_the_same_scope(self) -> None:
        held = self._workbench(status_filter="ai_review_hold")
        self.assertEqual(sorted(item["review_key"] for item in held["items"]), ["hold", "unavailable"])
        low = self._workbench(status_filter="ai_review_hold", rating_filters=["2"])
        self.assertEqual([item["review_key"] for item in low["items"]], ["hold"])
        self.assertEqual(low["dashboard"]["ai_review_hold_count"], 1)
        self.assertEqual(low["dashboard"]["total_reviews"], 1)

    def test_bulk_preview_rechecks_only_unapproved_held_drafts_and_approves_only_pass(self) -> None:
        with patch("main.require_role_level", return_value=["superadmin"]):
            resp = self.client.get("/reviews/reply-bulk-stage/preview", params={**RANGE, "status_filter": "all"})
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        body = resp.json()
        self.assertEqual(body["ai_recheck_count"], 2)
        self.assertEqual(body["approve_count"], 1)
        with SessionLocal() as db:
            snapshot = main._build_review_bulk_stage_snapshot(db, product_url=PRODUCT_URL, date_from=date(2024, 3, 1), date_to=date(2024, 3, 31))
        self.assertEqual(sorted(snapshot["ai_recheck_draft_ids"]), ["draft-hold", "draft-unavailable"])
        self.assertEqual(list(snapshot["approve_draft_ids"]), ["draft-pass"])

    def test_ai_recheck_job_records_verdicts_without_approving_or_posting(self) -> None:
        with SessionLocal() as db:
            before = {row.draft_id: (row.status, row.published_at, row.draft_text) for row in db.query(ReviewReplyDraft).all()}
            revisions_before = db.query(ReviewReplyDraftRevision).count()

        def fake_review(db, items):
            return {
                str(item["draft_id"]): {
                    "verdict": "PASS" if item["draft_id"] == "draft-unavailable" else "HOLD",
                    "codes": [] if item["draft_id"] == "draft-unavailable" else ["HEALTH_SAFETY"],
                    "reason": "recheck",
                    "model": "gpt-5.5",
                }
                for item in items
            }

        targets = ["draft-hold", "draft-unavailable", "draft-approved_hold", "draft-posted_erp2", "draft-pass", "draft-stale"]
        with patch("main._review_reply_ai_review_many", side_effect=fake_review) as reviewer:
            main._run_review_reply_bulk_stage_job(
                job_id="job-ai-recheck-test",
                run_date=date(2024, 3, 31),
                stage="ai_recheck",
                filtered_total=len(targets),
                target_ids=targets,
                product_url=PRODUCT_URL,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )
        reviewed = sorted(item["draft_id"] for call in reviewer.call_args_list for item in call.args[1])
        self.assertEqual(reviewed, ["draft-hold", "draft-unavailable"])

        with SessionLocal() as db:
            after = {row.draft_id: (row.status, row.published_at, row.draft_text) for row in db.query(ReviewReplyDraft).all()}
            self.assertEqual(after, before)
            self.assertEqual(db.query(ReviewReplyDraftRevision).count(), revisions_before + 2)
        body = self._workbench()
        stages = {item["review_key"]: item["workflow_stage"] for item in body["items"]}
        self.assertEqual(stages["unavailable"], "approval_waiting")
        self.assertEqual(stages["hold"], "ai_review_hold")
        self.assertEqual(stages["approved_hold"], "approved")
        self.assertEqual(stages["posted_erp2"], "posted")
        with patch("main.require_role_level", return_value=["superadmin"]):
            status = self.client.get("/reviews/reply-bulk-stage/status", params={"job_id": "job-ai-recheck-test"}).json()
        self.assertEqual(status["succeeded"], 1)
        self.assertEqual(status["held"], 1)
        self.assertEqual(status["skipped"], 4)
        self.assertIn("자동 승인·게시 없음", status["detail"])
        self.assertIn("검증 기준", status["detail"])


if __name__ == "__main__":
    unittest.main()
