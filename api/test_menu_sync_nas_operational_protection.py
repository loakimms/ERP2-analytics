import json
import os
import unittest

import test_menu_sync_api as base
from db import (
    CommerceQnaDraft,
    CommerceQnaRaw,
    NaverReviewRaw,
    ReviewReplyDraft,
    SessionLocal,
    TrackedProductPageDaily,
)
from menu_sync_registry import NAS_PROTECTED_BLOCK_REASON

PROTECTED_TABLES = {
    "naver_review_raw",
    "naver_review_reply_raw",
    "review_reply_draft",
    "review_reply_feedback_knowledge",
    "commerce_qna_raw",
    "commerce_qna_draft",
}


class MenuSyncNasOperationalProtectionTest(unittest.TestCase):
    setUp = base.TestMenuSyncApi.setUp
    _auth_headers = base.TestMenuSyncApi._auth_headers
    _clear_collection_jobs = base.TestMenuSyncApi._clear_collection_jobs
    _clear_qna_tables = base.TestMenuSyncApi._clear_qna_tables
    _seed_qna_tables = base.TestMenuSyncApi._seed_qna_tables
    _clear_review_tables = base.TestMenuSyncApi._clear_review_tables
    _seed_review_tables = base.TestMenuSyncApi._seed_review_tables
    _clear_tracking_tables = base.TestMenuSyncApi._clear_tracking_tables
    _seed_tracking_tables = base.TestMenuSyncApi._seed_tracking_tables
    _import_bundle = base.TestMenuSyncApi._import_bundle
    _read_bundle_entries = base.TestMenuSyncApi._read_bundle_entries
    _write_bundle_entries = base.TestMenuSyncApi._write_bundle_entries

    def tearDown(self) -> None:
        os.environ.pop("ANALYTICS_RUNTIME_ROLE", None)
        base.TestMenuSyncApi.tearDown(self)

    def _export(self, menu_ids: list[str], target_dates: list[str] | None = None) -> bytes:
        payload: dict = {"menu_ids": menu_ids}
        if target_dates:
            payload["target_dates"] = target_dates
        res = self.client.post("/menu-sync/export", headers=self._auth_headers(), json=payload)
        self.assertEqual(res.status_code, 200, msg=res.text)
        return bytes(res.content)

    def _counts(self) -> dict[str, int]:
        with SessionLocal() as db:
            return {
                "naver_review_raw": db.query(NaverReviewRaw).count(),
                "review_reply_draft": db.query(ReviewReplyDraft).count(),
                "commerce_qna_raw": db.query(CommerceQnaRaw).count(),
                "commerce_qna_draft": db.query(CommerceQnaDraft).count(),
                "tracked_product_page_daily": db.query(TrackedProductPageDaily).count(),
            }

    def test_nas_import_writes_no_review_or_qna_rows_but_syncs_other_menus(self) -> None:
        bundle = self._export(["review_reply", "review_qna", "product_tracking"], ["2026-01-02", "2026-01-03"])
        expected_tracking = self._counts()["tracked_product_page_daily"]
        self.assertGreater(expected_tracking, 0)
        self._clear_review_tables()
        self._clear_qna_tables()
        self._clear_tracking_tables()
        os.environ["ANALYTICS_RUNTIME_ROLE"] = "nas"

        res = self._import_bundle(bundle)

        self.assertEqual(res.status_code, 200, msg=res.text)
        counts = self._counts()
        self.assertEqual(counts["naver_review_raw"], 0)
        self.assertEqual(counts["review_reply_draft"], 0)
        self.assertEqual(counts["commerce_qna_raw"], 0)
        self.assertEqual(counts["commerce_qna_draft"], 0)
        self.assertEqual(counts["tracked_product_page_daily"], expected_tracking)
        tables = {item["table_name"]: item for item in res.json()["imported_tables"]}
        for name in PROTECTED_TABLES:
            self.assertEqual(tables[name]["blocked_reason"], NAS_PROTECTED_BLOCK_REASON, msg=name)
            self.assertEqual(tables[name]["row_count"], 0, msg=name)
            self.assertGreaterEqual(tables[name]["source_row_count"], 0, msg=name)
        self.assertGreater(tables["naver_review_raw"]["source_row_count"], 0)
        self.assertIsNone(tables["tracked_product_page_daily"]["blocked_reason"])
        self.assertGreater(tables["tracked_product_page_daily"]["row_count"], 0)

    def test_nas_import_never_overwrites_existing_review_or_qna_state(self) -> None:
        bundle = self._export(["review_reply", "review_qna"])
        entries = self._read_bundle_entries(bundle)
        draft_name = "menus/review_reply/review_reply_draft.json"
        drafts = json.loads(entries[draft_name].decode("utf-8"))
        drafts[0]["status"] = "rejected"
        drafts[0]["draft_text"] = "로컬에서 바뀐 문구"
        drafts.append({**drafts[0], "draft_id": "local-only-draft", "status": "generated"})
        entries[draft_name] = json.dumps(drafts, ensure_ascii=False).encode("utf-8")
        manifest = json.loads(entries["manifest.json"].decode("utf-8"))
        manifest["checksums"][draft_name] = base.hashlib.sha256(entries[draft_name]).hexdigest()
        entries["manifest.json"] = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        before = self._counts()
        os.environ["ANALYTICS_RUNTIME_ROLE"] = "nas"

        res = self._import_bundle(self._write_bundle_entries(entries))

        self.assertEqual(res.status_code, 200, msg=res.text)
        self.assertEqual(self._counts(), before)
        with SessionLocal() as db:
            kept = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "review-draft-1001").one()
            self.assertEqual(kept.status, "approved")
            self.assertEqual(kept.draft_text, "구매해 주셔서 감사합니다.")
            self.assertIsNone(db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "local-only-draft").one_or_none())
        self.assertEqual(self.derived_calls[-1], [])

    def test_local_runtime_still_accepts_nas_to_local_review_copy(self) -> None:
        bundle = self._export(["review_reply"])
        self._clear_review_tables()

        res = self._import_bundle(bundle)

        self.assertEqual(res.status_code, 200, msg=res.text)
        self.assertEqual(self._counts()["naver_review_raw"], 1)
        tables = {item["table_name"]: item for item in res.json()["imported_tables"]}
        self.assertIsNone(tables["naver_review_raw"]["blocked_reason"])


if __name__ == "__main__":
    unittest.main()
