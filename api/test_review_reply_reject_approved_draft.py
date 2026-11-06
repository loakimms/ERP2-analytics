import unittest
from datetime import date, datetime
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
from db import (
    NaverReviewRaw,
    NaverReviewReplyRaw,
    ReviewReplyDraft,
    ReviewReplyDraftRevision,
    SessionLocal,
    init_db,
)

PRODUCT_URL = "https://smartstore.naver.com/testmall/products/9904"


class ReviewReplyRejectApprovedDraftTest(unittest.TestCase):
    """An approved draft that was never published can be sent back for an AI rewrite; published / failed drafts cannot."""

    def setUp(self) -> None:
        init_db()
        self.client = TestClient(main.app)
        with SessionLocal() as db:
            for model in (ReviewReplyDraftRevision, NaverReviewReplyRaw, ReviewReplyDraft, NaverReviewRaw):
                db.query(model).delete(synchronize_session=False)
            db.commit()
        role = patch("main.require_role_level", return_value=["superadmin"])
        role.start()
        self.addCleanup(role.stop)

    def _seed(self, key: str, status: str, *, published: bool = False) -> str:
        draft_id = f"draft-{key}"
        with SessionLocal() as db:
            db.add(
                NaverReviewRaw(
                    review_key=key,
                    product_url=PRODUCT_URL,
                    review_id_original=f"id-{key}",
                    review_written_at=date(2024, 5, 15),
                    rating=4.0,
                    review_text="눈주위에 거품만 묻어도 따끔거려요.",
                    reviewer_masked_id="user****",
                    text_hash=f"hash-{key}",
                    reply_collect_status="not_needed",
                )
            )
            db.add(
                ReviewReplyDraft(
                    draft_id=draft_id,
                    review_key=key,
                    status=status,
                    draft_text="사용 중 불편함이 계속된다면 사용을 중단하시고 피부 상태를 확인해보시는 것을 권장드립니다.",
                    approved_text="사용 중 불편함이 계속된다면 사용을 중단하시고 피부 상태를 확인해보시는 것을 권장드립니다." if status == "approved" else None,
                    model_name="gpt-test",
                    prompt_version="review_reply_v3",
                    published_at=datetime(2024, 5, 16, 3, 0, 0) if published else None,
                )
            )
            db.commit()
        return draft_id

    def _reject(self, draft_id: str):
        return self.client.post(
            "/reviews/reply-drafts/status",
            json={
                "draft_id": draft_id,
                "status": "rejected",
                "rejection_comment": "따가움이 있으면 즉시 사용을 중단하고, 증상이 계속되면 전문의 상담을 안내",
                "analyze_rejection": False,
            },
        )

    def _status(self, draft_id: str) -> str:
        with SessionLocal() as db:
            return str(db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == draft_id).one().status)

    def test_unpublished_approved_draft_can_be_rejected_and_rewritten(self) -> None:
        draft_id = self._seed("approved_unpublished", "approved")

        resp = self._reject(draft_id)

        self.assertEqual(resp.status_code, 200, msg=resp.text)
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == draft_id).one()
            self.assertEqual(row.status, "rejected")
            self.assertIn("즉시 사용을 중단", str(row.rejection_comment or ""))
            self.assertIsNone(row.published_at)

        with patch("main._generate_review_reply_draft_for_row", return_value=main.ReviewReplyDraftResponse(
            ok=True, review_key="approved_unpublished", draft_id="draft-new", draft_text="새 초안", status="generated",
        )) as generate:
            rewrite = self.client.post("/reviews/reply-drafts/rewrite-from-rejection", json={"draft_id": draft_id})
        self.assertEqual(rewrite.status_code, 200, msg=rewrite.text)
        kwargs = generate.call_args.kwargs
        self.assertTrue(kwargs["force_regenerate"])
        self.assertIn("즉시 사용을 중단", kwargs["rejection_comment"])
        self.assertIn("계속된다면", kwargs["rejected_reply"])

    def test_rejected_draft_is_no_longer_a_publish_target(self) -> None:
        draft_id = self._seed("approved_then_rejected", "approved")
        self.assertEqual(self._reject(draft_id).status_code, 200)
        with SessionLocal() as db:
            ctx = main._build_review_reply_submit_context(db, draft_id=draft_id)
        self.assertFalse(ctx["can_submit"])
        self.assertIn("draft_status_not_approved", ctx["blockers"])

    def test_published_approved_draft_cannot_be_rejected(self) -> None:
        draft_id = self._seed("approved_published", "approved", published=True)

        resp = self._reject(draft_id)

        self.assertEqual(resp.status_code, 409, msg=resp.text)
        self.assertIn("draft_status_transition_not_allowed", resp.text)
        self.assertEqual(self._status(draft_id), "approved")

    def test_failed_draft_still_cannot_be_rejected_or_approved(self) -> None:
        draft_id = self._seed("failed", "failed")

        self.assertEqual(self._reject(draft_id).status_code, 409)
        approve = self.client.post("/reviews/reply-drafts/status", json={"draft_id": draft_id, "status": "approved"})
        self.assertEqual(approve.status_code, 409)
        self.assertEqual(self._status(draft_id), "failed")


if __name__ == "__main__":
    unittest.main()
