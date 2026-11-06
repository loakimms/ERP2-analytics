import hashlib
import io
import json
import os
import unittest
import zipfile
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

import main
from db import (
    CollectionJobEvent,
    CollectionJobRun,
    NaverCommerceProductOrderRaw,
    NaverCommerceProductSalesDaily,
    NaverSmartstorePurchaseKeywordDaily,
    NaverSmartstoreVisitPathDaily,
    SessionLocal,
    init_db,
)

MENU = "sales_purchase"
VISIT_TABLE = "naver_smartstore_visit_path_daily"
VISIT_FILE = f"menus/{MENU}/{VISIT_TABLE}.json"
PURCHASE_FILE = f"menus/{MENU}/naver_smartstore_purchase_keyword_daily.json"
SALES_FILE = f"menus/{MENU}/naver_commerce_product_sales_daily.json"
DAY1 = date(2026, 3, 2)
DAY2 = date(2026, 3, 3)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestMenuSyncVisitPathCompat(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["REQUIRE_FIREBASE_AUTH"] = "1"
        os.environ["AUTH_TEST_MODE"] = "1"
        os.environ["FIREBASE_PROJECT_ID"] = "test-project"
        init_db()
        self._orig_derived = main._trigger_derived_tasks_after_menu_sync
        main._trigger_derived_tasks_after_menu_sync = lambda tables: []
        self.client = TestClient(main.app)
        self._clear()
        self._seed()

    def tearDown(self) -> None:
        main._trigger_derived_tasks_after_menu_sync = self._orig_derived
        self._clear()
        for key in ("REQUIRE_FIREBASE_AUTH", "AUTH_TEST_MODE", "FIREBASE_PROJECT_ID"):
            os.environ.pop(key, None)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": "Bearer test-ops_admin"}

    def _clear(self) -> None:
        with SessionLocal() as db:
            for model in (
                CollectionJobEvent,
                CollectionJobRun,
                NaverCommerceProductOrderRaw,
                NaverCommerceProductSalesDaily,
                NaverSmartstorePurchaseKeywordDaily,
                NaverSmartstoreVisitPathDaily,
            ):
                db.query(model).delete(synchronize_session=False)
            db.commit()

    def _seed(self) -> None:
        with SessionLocal() as db:
            for day in (DAY1, DAY2):
                db.add(NaverCommerceProductSalesDaily(date=day, product_id=1001, source="commerce_orders", order_count=2, quantity=3, amount=Decimal("30000")))
                db.add(NaverSmartstorePurchaseKeywordDaily(date=day, product_id=1001, channel_group="검색", channel_name="네이버", keyword="샴푸", payments=Decimal("1.5"), amount=Decimal("15000")))
                db.add(NaverSmartstoreVisitPathDaily(date=day, row_type="DAILY_TOTAL", path_level1="전체", path_level2="전체", path_level3="전체", visit_count=Decimal("100"), payment_count=Decimal("3"), sales_amount=Decimal("30000")))
                db.add(NaverSmartstoreVisitPathDaily(date=day, row_type="PATH_DETAIL", path_level1="검색", path_level2="네이버", path_level3="통합검색", visit_count=Decimal("40"), payment_count=Decimal("1"), sales_amount=Decimal("10000")))
            db.commit()

    def _export_entries(self) -> dict[str, bytes]:
        res = self.client.post(
            "/menu-sync/export",
            headers=self._headers(),
            json={"menu_ids": [MENU], "target_dates": [DAY1.isoformat(), DAY2.isoformat()]},
        )
        self.assertEqual(res.status_code, 200, msg=res.text)
        with zipfile.ZipFile(io.BytesIO(bytes(res.content)), "r") as zf:
            return {name: zf.read(name) for name in zf.namelist()}

    @staticmethod
    def _manifest(entries: dict[str, bytes]) -> dict:
        return json.loads(entries["manifest.json"].decode("utf-8"))

    @staticmethod
    def _with_manifest(entries: dict[str, bytes], manifest: dict) -> dict[str, bytes]:
        out = dict(entries)
        out["manifest.json"] = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        return out

    def _as_old_source(self, entries: dict[str, bytes]) -> dict[str, bytes]:
        """Same shape as a bundle produced by a build whose sales_purchase menu has no visit-path table."""
        manifest = self._manifest(entries)
        manifest["checksums"].pop(VISIT_FILE, None)
        for menu in manifest["menu_summaries"]:
            menu["tables"] = [t for t in menu["tables"] if t["table_name"] != VISIT_TABLE]
        manifest["source_image_tag"] = "analytics_20261023_174726"
        out = self._with_manifest(entries, manifest)
        out.pop(VISIT_FILE, None)
        return out

    def _import(self, entries: dict[str, bytes]):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        return self.client.post(
            "/menu-sync/import",
            headers=self._headers(),
            files={"file": ("bundle.zip", buf.getvalue(), "application/zip")},
        )

    def _counts(self) -> dict[str, int]:
        with SessionLocal() as db:
            return {
                "sales": db.query(NaverCommerceProductSalesDaily).count(),
                "purchase": db.query(NaverSmartstorePurchaseKeywordDaily).count(),
                "visit": db.query(NaverSmartstoreVisitPathDaily).count(),
            }

    def _clear_base_tables(self) -> None:
        with SessionLocal() as db:
            db.query(NaverCommerceProductSalesDaily).delete(synchronize_session=False)
            db.query(NaverSmartstorePurchaseKeywordDaily).delete(synchronize_session=False)
            db.commit()

    def _clear_all_seeded(self) -> None:
        self._clear_base_tables()
        with SessionLocal() as db:
            db.query(NaverSmartstoreVisitPathDaily).delete(synchronize_session=False)
            db.commit()

    # case 1
    def test_old_source_bundle_imports_base_tables_and_skips_visit_path(self) -> None:
        bundle = self._as_old_source(self._export_entries())
        self._clear_all_seeded()

        res = self._import(bundle)
        self.assertEqual(res.status_code, 200, msg=res.text)
        body = res.json()
        self.assertEqual(body["sync_status"], "SUCCESS_WITH_SKIPPED_DATASET")
        self.assertEqual(body["skipped_datasets"], [VISIT_TABLE])
        self.assertEqual(body["source_image_tag"], "analytics_20261023_174726")
        tables = {t["table_name"]: t for t in body["imported_tables"]}
        self.assertEqual(tables[VISIT_TABLE]["skipped_reason"], "SKIPPED_UNSUPPORTED_SOURCE")
        self.assertEqual(tables[VISIT_TABLE]["row_count"], 0)
        self.assertIsNone(tables["naver_commerce_product_sales_daily"]["skipped_reason"])
        self.assertEqual(tables["naver_commerce_product_sales_daily"]["row_count"], 2)
        self.assertEqual(tables["naver_smartstore_purchase_keyword_daily"]["row_count"], 2)

        detail = json.loads(body["detail"])
        self.assertEqual(detail["sync_status"], "SUCCESS_WITH_SKIPPED_DATASET")
        self.assertEqual(detail["skipped_datasets"][0]["reason"], "SKIPPED_UNSUPPORTED_SOURCE")
        self.assertEqual(detail["source"]["source_image_tag"], "analytics_20261023_174726")
        reconciled = {item["task_id"] for item in detail["collection_reconciled"]}
        self.assertIn("purchase_keywords", reconciled)
        self.assertNotIn("store_visit_path", reconciled)
        self.assertEqual(self._counts(), {"sales": 2, "purchase": 2, "visit": 0})

    # case 2
    def test_new_source_bundle_imports_all_tables(self) -> None:
        bundle = self._export_entries()
        self._clear_all_seeded()

        res = self._import(bundle)
        self.assertEqual(res.status_code, 200, msg=res.text)
        body = res.json()
        self.assertEqual(body["sync_status"], "SUCCESS")
        self.assertEqual(body["skipped_datasets"], [])
        tables = {t["table_name"]: t for t in body["imported_tables"]}
        self.assertEqual(tables[VISIT_TABLE]["row_count"], 4)
        self.assertIsNone(tables[VISIT_TABLE]["skipped_reason"])
        self.assertEqual(self._counts(), {"sales": 2, "purchase": 2, "visit": 4})
        reconciled = {item["task_id"] for item in json.loads(body["detail"])["collection_reconciled"]}
        self.assertIn("store_visit_path", reconciled)

    # case 3
    def test_new_source_bundle_missing_visit_file_is_blocked(self) -> None:
        bundle = self._export_entries()
        bundle.pop(VISIT_FILE)
        self._clear_all_seeded()

        res = self._import(bundle)
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertIn(f"missing_required_file:{VISIT_FILE}", res.text)
        self.assertEqual(self._counts(), {"sales": 0, "purchase": 0, "visit": 0})

    def test_declared_visit_table_without_checksum_or_file_is_blocked(self) -> None:
        bundle = self._export_entries()
        manifest = self._manifest(bundle)
        manifest["checksums"].pop(VISIT_FILE)
        bundle = self._with_manifest(bundle, manifest)
        bundle.pop(VISIT_FILE)
        self._clear_all_seeded()

        res = self._import(bundle)
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertIn(f"missing_required_file:{VISIT_FILE}", res.text)
        self.assertEqual(self._counts(), {"sales": 0, "purchase": 0, "visit": 0})

    def test_missing_menu_summary_is_not_treated_as_old_source(self) -> None:
        bundle = self._as_old_source(self._export_entries())
        manifest = self._manifest(bundle)
        manifest["menu_summaries"] = []
        bundle = self._with_manifest(bundle, manifest)
        self._clear_all_seeded()

        res = self._import(bundle)
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertIn(f"missing_required_file:{VISIT_FILE}", res.text)
        self.assertEqual(self._counts(), {"sales": 0, "purchase": 0, "visit": 0})

    # case 4
    def _replace_file(self, bundle: dict[str, bytes], file_name: str, data: bytes) -> dict[str, bytes]:
        manifest = self._manifest(bundle)
        manifest["checksums"][file_name] = _sha(data)
        out = self._with_manifest(bundle, manifest)
        out[file_name] = data
        return out

    def test_corrupt_visit_json_is_blocked_before_any_insert(self) -> None:
        bundle = self._replace_file(self._export_entries(), VISIT_FILE, b"{not json")
        self._clear_all_seeded()

        res = self._import(bundle)
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertIn(f"invalid_json:{VISIT_FILE}", res.text)
        self.assertEqual(self._counts(), {"sales": 0, "purchase": 0, "visit": 0})

    def test_visit_rows_schema_mismatch_is_blocked(self) -> None:
        rows = json.loads(self._export_entries()[VISIT_FILE].decode("utf-8"))
        for row in rows:
            row.pop("date", None)
        bundle = self._replace_file(self._export_entries(), VISIT_FILE, json.dumps(rows).encode("utf-8"))
        self._clear_all_seeded()

        res = self._import(bundle)
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertIn(f"invalid_rows:{VISIT_FILE}:0:date", res.text)
        self.assertEqual(self._counts(), {"sales": 0, "purchase": 0, "visit": 0})

    def test_visit_rows_not_objects_is_blocked(self) -> None:
        bundle = self._replace_file(self._export_entries(), VISIT_FILE, b"[1, 2]")
        self._clear_all_seeded()

        res = self._import(bundle)
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertIn(f"invalid_rows:{VISIT_FILE}:0:not_object", res.text)

    def test_corrupt_visit_file_with_stale_checksum_is_blocked(self) -> None:
        bundle = self._export_entries()
        bundle[VISIT_FILE] = b"[]"
        res = self._import(bundle)
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertIn(f"checksum_mismatch:{VISIT_FILE}", res.text)

    # case 5
    def test_old_source_missing_base_file_is_still_blocked(self) -> None:
        bundle = self._as_old_source(self._export_entries())
        manifest = self._manifest(bundle)
        manifest["checksums"].pop(PURCHASE_FILE)
        for menu in manifest["menu_summaries"]:
            menu["tables"] = [t for t in menu["tables"] if t["file_name"] != PURCHASE_FILE]
        bundle = self._with_manifest(bundle, manifest)
        bundle.pop(PURCHASE_FILE)
        self._clear_all_seeded()

        res = self._import(bundle)
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertIn(f"missing_required_file:{PURCHASE_FILE}", res.text)
        self.assertEqual(self._counts(), {"sales": 0, "purchase": 0, "visit": 0})

    def test_new_source_missing_base_file_is_still_blocked(self) -> None:
        bundle = self._export_entries()
        bundle.pop(SALES_FILE)
        res = self._import(bundle)
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertIn(f"missing_required_file:{SALES_FILE}", res.text)

    # case 6
    def test_old_source_bundle_keeps_local_visit_path_rows(self) -> None:
        bundle = self._as_old_source(self._export_entries())
        self._clear_base_tables()
        with SessionLocal() as db:
            before = {
                (r.date, r.row_type, r.path_level3): (r.visit_count, r.sales_amount)
                for r in db.query(NaverSmartstoreVisitPathDaily).all()
            }
        self.assertEqual(len(before), 4)

        res = self._import(bundle)
        self.assertEqual(res.status_code, 200, msg=res.text)
        with SessionLocal() as db:
            after = {
                (r.date, r.row_type, r.path_level3): (r.visit_count, r.sales_amount)
                for r in db.query(NaverSmartstoreVisitPathDaily).all()
            }
        self.assertEqual(after, before)
        self.assertEqual(self._counts(), {"sales": 2, "purchase": 2, "visit": 4})

    # case 7
    def test_reimporting_old_source_bundle_is_idempotent(self) -> None:
        bundle = self._as_old_source(self._export_entries())
        self._clear_base_tables()

        first = self._import(bundle)
        self.assertEqual(first.status_code, 200, msg=first.text)
        second = self._import(bundle)
        self.assertEqual(second.status_code, 200, msg=second.text)
        body = second.json()
        self.assertEqual(body["sync_status"], "SUCCESS_WITH_SKIPPED_DATASET")
        self.assertEqual(sum(t["row_count"] for t in body["imported_tables"]), 0)
        self.assertEqual(self._counts(), {"sales": 2, "purchase": 2, "visit": 4})

    # case 8 (receiver side of this build): bundles from this build declare visit-path for old receivers to ignore
    def test_new_export_declares_visit_path_in_manifest(self) -> None:
        manifest = self._manifest(self._export_entries())
        summary = next(m for m in manifest["menu_summaries"] if m["menu_id"] == MENU)
        self.assertIn(VISIT_TABLE, [t["table_name"] for t in summary["tables"]])
        self.assertIn(VISIT_FILE, manifest["checksums"])


if __name__ == "__main__":
    unittest.main()
