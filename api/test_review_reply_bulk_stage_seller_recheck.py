import unittest
from contextlib import ExitStack, contextmanager
from datetime import date
from unittest.mock import patch

from fastapi import HTTPException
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

class _FakeSellerCenterPage:
    """Answers the seller-center review search JS with canned raw results per review id."""

    def __init__(self, probes: dict[str, dict]) -> None:
        self.probes = probes
        self.calls: list[tuple[str, str]] = []

    def evaluate(self, js, request):
        kind = "lookup" if js is review_reply_v3.SELLER_CENTER_ID_LOOKUP_JS else "search"
        review_id = str((request or {}).get("reviewId") or "")
        self.calls.append((kind, review_id))
        raw = (self.probes.get(review_id) or {}).get(kind, {"ok": False, "error": f"no_{kind}_fixture"})
        if isinstance(raw, Exception):
            raise raw
        return raw


PRODUCT_URL = "https://smartstore.naver.com/testmall/products/9903"
RANGE = {"product_url": PRODUCT_URL, "date_from": "2024-05-01", "date_to": "2024-05-31"}
READY = {"ready": True, "reason": None}


class ReviewReplyBulkStageSellerRecheckTest(unittest.TestCase):
    """'답글 본문 보강' only counts missing reply bodies; approved-but-unverified replies are '게시 전 판매자센터 재확인'."""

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
        self._patches = [
            patch("main.require_role_level", return_value=["superadmin"]),
            patch("main._check_review_reply_commerce_api_ready", return_value=READY),
            patch("main._check_review_reply_bulk_browser_ready", return_value=READY),
            patch("main._review_reply_bulk_stage_cdp_preflight", return_value={"ok": True}),
        ]
        for one in self._patches:
            one.start()
        self.addCleanup(lambda: [one.stop() for one in self._patches])
        self._seed()

    def _review(self, db, key: str, *, collect: str | None = None, exists: bool = False) -> None:
        db.add(
            NaverReviewRaw(
                review_key=key,
                product_url=PRODUCT_URL,
                review_id_original=f"id-{key}",
                review_written_at=date(2024, 5, 15),
                rating=5.0,
                review_text=f"{key} 리뷰 본문",
                reviewer_masked_id="user****",
                text_hash=f"hash-{key}",
                reply_exists_flag=exists,
                reply_collect_status=collect,
            )
        )

    def _draft(self, db, key: str, status: str) -> None:
        db.add(
            ReviewReplyDraft(
                draft_id=f"draft-{key}",
                review_key=key,
                status=status,
                draft_text=f"{key} 답글 초안",
                approved_text=f"{key} 답글 초안" if status == "approved" else None,
                model_name="gpt-test",
                prompt_version="review_reply_v3",
            )
        )

    def _seed(self) -> None:
        with SessionLocal() as db:
            self._review(db, "appr_new", collect=None)
            self._review(db, "appr_not_needed", collect="not_needed")
            self._review(db, "appr_verified", collect="verified_absent")
            for key in ("appr_new", "appr_not_needed", "appr_verified"):
                self._draft(db, key, "approved")
            self._review(db, "enrich", collect="pending", exists=True)
            self._review(db, "done", collect="collected", exists=True)
            db.add(NaverReviewReplyRaw(review_key="done", reply_text="이미 게시된 답글"))
            self._review(db, "unwritten")
            db.commit()

    @contextmanager
    def _seller_center(self, probes: dict[str, dict], *, cdp_error: bool = False):
        page = _FakeSellerCenterPage(probes)
        require_page = (
            patch("main._require_existing_seller_review_page", side_effect=HTTPException(status_code=503, detail="browser_host_cdp_not_enabled"))
            if cdp_error
            else patch("main._require_existing_seller_review_page", return_value=page)
        )
        with ExitStack() as stack:
            for one in (
                patch("main._playwright_enabled", return_value=True),
                patch("main._use_host_chrome", return_value=True),
                patch("main._ensure_pw_context", return_value=object()),
                patch("main._pw_runtime_mode", return_value="host_cdp"),
                patch("main._ensure_smartstore_review_management_page", return_value=None),
                require_page,
            ):
                stack.enter_context(one)
            yield page

    def _preview(self, **extra) -> dict:
        resp = self.client.get("/reviews/reply-bulk-stage/preview", params={**RANGE, "status_filter": "all", **extra})
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        return resp.json()

    def _workbench(self, status_filter: str = "all") -> dict:
        resp = self.client.get("/reviews/workbench", params={**RANGE, "status_filter": status_filter})
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        return resp.json()

    def _start(self, stage: str) -> dict:
        resp = self.client.post("/reviews/reply-bulk-stage/start", json={**RANGE, "stage": stage, "status_filter": "all"})
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        job_id = resp.json().get("job_id")
        if not job_id:
            return resp.json()
        return self.client.get("/reviews/reply-bulk-stage/status", params={"job_id": job_id}).json()

    def _review_row(self, key: str) -> NaverReviewRaw:
        with SessionLocal() as db:
            row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == key).one()
            db.expunge(row)
        return row

    def _drafts(self) -> dict[str, ReviewReplyDraft]:
        with SessionLocal() as db:
            rows = db.query(ReviewReplyDraft).all()
            db.expunge_all()
        return {row.review_key: row for row in rows}

    def test_preview_separates_body_backfill_from_seller_recheck(self) -> None:
        preview = self._preview()
        self.assertEqual(preview["backfill_count"], 1)
        self.assertEqual(preview["seller_recheck_count"], 2)
        self.assertEqual(preview["submit_count"], 3)
        self.assertEqual(preview["approve_count"], 0)
        dashboard = self._workbench()["dashboard"]
        self.assertEqual(dashboard["approved_count"], 3)
        self.assertEqual(dashboard["enrichment_target_count"], 1)
        self.assertEqual(dashboard["completed_count"], 1)
        self.assertEqual(main.REVIEW_REPLY_BULK_STAGE_LABELS["seller_recheck"], "게시 전 판매자센터 재확인")
        self.assertEqual(main.REVIEW_REPLY_BULK_STAGE_LABELS["backfill"], "답글 본문 보강")

    def test_list_filters_show_only_each_stage_targets(self) -> None:
        recheck = {item["review_key"] for item in self._workbench("seller_recheck")["items"]}
        enrich = {item["review_key"] for item in self._workbench("enrichment_target")["items"]}
        approved = {item["review_key"] for item in self._workbench("approved")["items"]}
        self.assertEqual(recheck, {"appr_new", "appr_not_needed"})
        self.assertEqual(enrich, {"enrich"})
        self.assertEqual(approved, {"appr_new", "appr_not_needed", "appr_verified"})
        filtered = self._preview(status_filter="seller_recheck")
        self.assertEqual((filtered["filtered_total"], filtered["seller_recheck_count"], filtered["backfill_count"]), (2, 2, 0))
        self.assertIn("게시 전 판매자센터 재확인 대상", filtered["filter_summary"])

    def test_backfill_stage_only_targets_missing_reply_bodies(self) -> None:
        seen: list[list[str]] = []

        def fake_collect(*, max_pages, max_items, target_review_ids):
            seen.append(sorted(target_review_ids))
            return [{"review_id_original": "id-enrich", "reply_text": "판매자센터 답글 본문", "reply_written_at": date(2024, 5, 16)}]

        with patch("main._collect_smartstore_admin_reply_candidates", side_effect=fake_collect):
            job = self._start("backfill")
        self.assertEqual(seen, [["id-enrich"]])
        self.assertEqual((job["status"], job["succeeded"], job["failed"]), ("SUCCESS", 1, 0))
        self.assertEqual(self._review_row("appr_new").reply_collect_status, None)
        self.assertEqual(self._review_row("appr_not_needed").reply_collect_status, "not_needed")
        self.assertEqual(self._review_row("enrich").reply_collect_status, "collected")

    def test_seller_recheck_records_found_reply_and_verified_absence_without_posting(self) -> None:
        seen: list[list[str]] = []

        def fake_collect(*, max_pages, max_items, target_review_ids):
            seen.append(sorted(target_review_ids))
            return [{"review_id_original": "id-appr_new", "reply_text": "판매자센터에 이미 있던 답글", "reply_written_at": date(2024, 5, 16)}]

        with patch("main._collect_smartstore_admin_reply_candidates", side_effect=fake_collect), self._seller_center(
            {"id-appr_not_needed": {"search": {"ok": True, "found": False}, "lookup": {"ok": True, "found": True, "has_comment": False}}}
        ) as page:
            job = self._start("seller_recheck")
        self.assertEqual(sorted(one for batch in seen for one in batch), ["id-appr_new", "id-appr_not_needed"])
        self.assertEqual(page.calls, [("search", "id-appr_not_needed"), ("lookup", "id-appr_not_needed")])
        self.assertEqual((job["status"], job["stage_label"]), ("SUCCESS", "게시 전 판매자센터 재확인"))
        self.assertEqual((job["succeeded"], job["skipped"], job["failed"]), (1, 1, 0))
        self.assertIn("기존 답글 확인 1건, 답글 없음 확인 1건, 확인 실패 0건", job["detail"])
        found = self._review_row("appr_new")
        self.assertEqual((found.reply_exists_flag, found.reply_collect_status), (True, "collected"))
        self.assertEqual(self._review_row("appr_not_needed").reply_collect_status, "verified_absent")
        drafts = self._drafts()
        self.assertEqual({key: row.status for key, row in drafts.items()}, {k: "approved" for k in drafts})
        self.assertTrue(all(row.published_at is None for row in drafts.values()))
        after = self._preview()
        self.assertEqual((after["seller_recheck_count"], after["backfill_count"]), (0, 1))
        dashboard = self._workbench()["dashboard"]
        self.assertEqual((dashboard["approved_count"], dashboard["completed_count"]), (2, 2))

    def test_seller_recheck_probe_found_reply_without_body_is_not_absence(self) -> None:
        with patch("main._collect_smartstore_admin_reply_candidates", return_value=[]), self._seller_center(
            {
                "id-appr_new": {"search": {"ok": True, "found": True, "has_comment": True}},
                "id-appr_not_needed": {"search": {"ok": True, "found": True, "has_comment": False}},
            }
        ):
            job = self._start("seller_recheck")
        self.assertEqual((job["status"], job["succeeded"], job["skipped"], job["failed"]), ("SUCCESS", 1, 1, 0))
        replied = self._review_row("appr_new")
        self.assertEqual((replied.reply_exists_flag, replied.reply_collect_status), (True, "pending"))
        self.assertEqual(self._review_row("appr_not_needed").reply_collect_status, "verified_absent")
        after = self._preview()
        self.assertEqual((after["seller_recheck_count"], after["backfill_count"]), (0, 2))
        self.assertEqual({row.status for row in self._drafts().values()}, {"approved"})

    def test_unconfirmed_seller_center_results_never_record_verified_absent(self) -> None:
        both = ("id-appr_new", "id-appr_not_needed")
        scenarios = {
            "review_not_found": {"search": {"ok": True, "found": False}, "lookup": {"ok": True, "found": False}},
            "partial_pages_truncated": {"search": {"ok": True, "found": False, "truncated": True, "pages": 6}},
            "http_error": {"search": {"ok": False, "status": 500}},
            "timeout": {"search": TimeoutError("probe timed out")},
            "has_comment_missing": {"search": {"ok": True, "found": True, "has_comment": None}},
            "cdp_error": "cdp_error",
        }
        for name, scenario in scenarios.items():
            with self.subTest(scenario=name):
                probe_map = {} if scenario == "cdp_error" else {one: scenario for one in both}
                with patch("main._collect_smartstore_admin_reply_candidates", return_value=[]), self._seller_center(
                    probe_map, cdp_error=scenario == "cdp_error"
                ):
                    job = self._start("seller_recheck")
                self.assertEqual((job["status"], job["succeeded"], job["skipped"], job["failed"]), ("FAILED", 0, 0, 2), msg=job)
                self.assertIn("확인 실패 2건", job["detail"])
                for key in ("appr_new", "appr_not_needed"):
                    row = self._review_row(key)
                    self.assertEqual((row.reply_exists_flag, row.reply_collect_status), (False, "failed"))
                preview = self._preview()
                self.assertEqual((preview["seller_recheck_count"], preview["submit_count"]), (2, 3))
                self.assertEqual({row.status for row in self._drafts().values()}, {"approved"})

    def test_seller_recheck_per_review_timeout_is_not_treated_as_verified_absence(self) -> None:
        def timed_out(*, max_pages, target_review_ids, cdp_url_override=None):
            return [], set(target_review_ids)

        with patch("main._collect_smartstore_admin_reply_candidates_resilient", side_effect=timed_out):
            job = self._start("seller_recheck")
        self.assertEqual((job["status"], job["succeeded"], job["skipped"], job["failed"]), ("FAILED", 0, 0, 2))
        self.assertIn("확인 실패 2건", job["detail"])
        for key in ("appr_new", "appr_not_needed"):
            self.assertEqual(self._review_row(key).reply_collect_status, "failed")
        self.assertEqual(self._preview()["seller_recheck_count"], 2)
        self.assertEqual({row.status for row in self._drafts().values()}, {"approved"})

    def test_seller_recheck_lookup_error_leaves_rows_unchanged(self) -> None:
        for error in (
            HTTPException(status_code=503, detail="browser_host_cdp_not_enabled"),
            TimeoutError("seller center slow"),
        ):
            with self.subTest(error=type(error).__name__):

                def broken_collect(*, max_pages, max_items, target_review_ids, _error=error):
                    raise _error

                with patch("main._collect_smartstore_admin_reply_candidates", side_effect=broken_collect):
                    job = self._start("seller_recheck")
                self.assertEqual((job["status"], job["succeeded"], job["skipped"]), ("FAILED", 0, 0))
                self.assertEqual(self._review_row("appr_new").reply_collect_status, None)
                self.assertEqual(self._review_row("appr_not_needed").reply_collect_status, "not_needed")
                preview = self._preview()
                self.assertEqual((preview["seller_recheck_count"], preview["submit_count"]), (2, 3))
                self.assertEqual({row.status for row in self._drafts().values()}, {"approved"})


if __name__ == "__main__":
    unittest.main()
