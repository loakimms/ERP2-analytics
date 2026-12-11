"""2026-12-11: keyword monthly volume refreshes travel through product_tracking menu sync (newer rows only)."""

import os
import unittest
from datetime import datetime

import test_menu_sync_api as base
from db import SessionLocal, TrackedProductManualKeyword
from menu_sync_collection_status import TABLE_TO_COLLECTION_TASKS

PRODUCT_URL = "https://smartstore.naver.com/example/products/1001"
KEYWORD = "탈모 샴푸 추천"


class MenuSyncKeywordVolumeTest(unittest.TestCase):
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

    def tearDown(self) -> None:
        os.environ.pop("ANALYTICS_RUNTIME_ROLE", None)
        base.TestMenuSyncApi.tearDown(self)

    def _export_tracking(self) -> bytes:
        # The seed keyword row says volume 3400, updated 2026-01-03 08:00.
        res = self.client.post(
            "/menu-sync/export",
            headers=self._auth_headers(),
            json={"menu_ids": ["product_tracking"], "target_dates": ["2026-01-02", "2026-01-03"]},
        )
        self.assertEqual(res.status_code, 200, msg=res.text)
        return bytes(res.content)

    def _set_receiver_row(self, volume: int, updated_at: datetime) -> None:
        with SessionLocal() as db:
            row = db.query(TrackedProductManualKeyword).filter_by(product_url=PRODUCT_URL, keyword=KEYWORD).one()
            row.monthly_search_volume = volume
            row.monthly_search_volume_label = str(volume)
            row.updated_at = updated_at
            db.commit()

    def _receiver_row(self) -> TrackedProductManualKeyword:
        with SessionLocal() as db:
            row = db.query(TrackedProductManualKeyword).filter_by(product_url=PRODUCT_URL, keyword=KEYWORD).one()
            db.expunge(row)
            return row

    def _manual_keyword_summary(self, res) -> dict:
        self.assertEqual(res.status_code, 200, msg=res.text)
        tables = [t for t in res.json()["imported_tables"] if t["table_name"] == "tracked_product_manual_keyword"]
        self.assertEqual(len(tables), 1)
        return tables[0]

    def test_local_receiver_takes_newer_volume_and_updated_at(self) -> None:
        bundle = self._export_tracking()
        self._set_receiver_row(1000, datetime(2026, 1, 1, 8, 0, 0))

        summary = self._manual_keyword_summary(self._import_bundle(bundle))

        row = self._receiver_row()
        self.assertEqual(row.monthly_search_volume, 3400)
        self.assertEqual(row.monthly_search_volume_label, "3400")
        self.assertEqual(row.updated_at.replace(tzinfo=None), datetime(2026, 1, 3, 8, 0, 0))
        self.assertEqual(summary["updated_row_count"], 1)
        self.assertEqual(summary["inserted_row_count"], 0)

    def test_local_receiver_keeps_its_own_row_when_it_is_newer(self) -> None:
        bundle = self._export_tracking()
        self._set_receiver_row(5000, datetime(2026, 1, 5, 8, 0, 0))

        summary = self._manual_keyword_summary(self._import_bundle(bundle))

        row = self._receiver_row()
        self.assertEqual(row.monthly_search_volume, 5000)
        self.assertEqual(summary["updated_row_count"], 0)

    def test_nas_receiver_stays_insert_only(self) -> None:
        bundle = self._export_tracking()
        self._set_receiver_row(1000, datetime(2026, 1, 1, 8, 0, 0))
        os.environ["ANALYTICS_RUNTIME_ROLE"] = "nas"

        summary = self._manual_keyword_summary(self._import_bundle(bundle))

        row = self._receiver_row()
        self.assertEqual(row.monthly_search_volume, 1000)
        self.assertEqual(summary["updated_row_count"], 0)

    def test_keyword_volume_rows_count_as_keyword_volumes_daily_receipt(self) -> None:
        self.assertEqual(TABLE_TO_COLLECTION_TASKS["tracked_product_manual_keyword"], ("keyword_volumes_daily",))


if __name__ == "__main__":
    unittest.main()
