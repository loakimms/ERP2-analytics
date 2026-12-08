import json
import os
import unittest
from datetime import date, datetime
from decimal import Decimal

os.environ.setdefault("ANALYTICS_TESTING", "1")

import sales_channel_split
import test_menu_sync_api as base
from db import (
    NaverCommerceProductSalesDaily,
    NaverSearchAdCampaignStatusSnapshot,
    SessionLocal,
    engine,
    init_db,
    migrate_searchad_status_snapshot,
)
from menu_sync_collection import export_collection_sync_selection, import_collection_sync_bundle
from menu_sync_summary import build_menu_sync_summary, key_hash_value
from schemas import MenuSyncTableSelection

D1 = date(2026, 11, 16)
D2 = date(2026, 11, 17)
SALES = "naver_commerce_product_sales_daily"
SALES_FILE = "menus/sales_purchase/naver_commerce_product_sales_daily.json"


def _sales(day, source, product_id, amount="10"):
    return NaverCommerceProductSalesDaily(
        date=day, product_id=product_id, source=source, order_count=1, quantity=1, amount=Decimal(amount)
    )


def _table(summary, menu_id, table_name):
    menu = next(item for item in summary.menus if item.menu_id == menu_id)
    return next(item for item in menu.tables if item.table_name == table_name)


class TestMenuSyncSummary(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        sales_channel_split.create_tables_for_tests(engine)
        migrate_searchad_status_snapshot(engine)
        self._clear()

    def tearDown(self) -> None:
        self._clear()

    def _clear(self) -> None:
        with SessionLocal() as db:
            for model in (NaverCommerceProductSalesDaily, NaverSearchAdCampaignStatusSnapshot):
                db.query(model).delete(synchronize_session=False)
            db.commit()

    def _summary(self, db, menu_ids, **kwargs):
        return build_menu_sync_summary(
            db, menu_ids=menu_ids, date_from=kwargs.get("date_from", D1), date_to=kwargs.get("date_to", D2),
            include_undated=kwargs.get("include_undated", False), protected_menu_ids=kwargs.get("protected", ()),
        )

    def test_units_are_per_day_and_group_and_independent_of_insert_order(self) -> None:
        with SessionLocal() as db:
            db.add_all([_sales(D1, "togle_dispatch", 1), _sales(D1, "togle_dispatch", 2), _sales(D2, "coupang_wing", 1)])
            db.commit()
            first = _table(self._summary(db, ["sales_purchase"]), "sales_purchase", SALES)
            db.query(NaverCommerceProductSalesDaily).delete(synchronize_session=False)
            db.add_all([_sales(D2, "coupang_wing", 1, "999"), _sales(D1, "togle_dispatch", 2), _sales(D1, "togle_dispatch", 1)])
            db.commit()
            second = _table(self._summary(db, ["sales_purchase"]), "sales_purchase", SALES)
        self.assertTrue(first.grouped)
        units = {(u.d, tuple(u.g)): (u.n, u.h) for u in first.units}
        self.assertEqual(set(units), {(D1, ("togle_dispatch",)), (D2, ("coupang_wing",))})
        self.assertEqual(units[(D1, ("togle_dispatch",))][0], 2)
        # The fingerprint covers keys, so a changed amount with the same keys and order does not change it.
        self.assertEqual(units, {(u.d, tuple(u.g)): (u.n, u.h) for u in second.units})

    def test_missing_key_changes_fingerprint(self) -> None:
        with SessionLocal() as db:
            db.add_all([_sales(D1, "togle_dispatch", 1), _sales(D1, "togle_dispatch", 2)])
            db.commit()
            full = _table(self._summary(db, ["sales_purchase"]), "sales_purchase", SALES).units[0]
            db.query(NaverCommerceProductSalesDaily).filter(NaverCommerceProductSalesDaily.product_id == 2).delete()
            db.commit()
            partial = _table(self._summary(db, ["sales_purchase"]), "sales_purchase", SALES).units[0]
        self.assertEqual((full.n, partial.n), (2, 1))
        self.assertNotEqual(full.h, partial.h)

    def test_key_hash_matches_documented_rule(self) -> None:
        same = key_hash_value("2026-11-16\x1f1\x1ftogle_dispatch")
        self.assertEqual(same, key_hash_value("2026-11-16\x1f1\x1ftogle_dispatch"))
        self.assertNotEqual(key_hash_value("2026-11-16\x1f1\x1fa"), key_hash_value("2026-11-16\x1f1\x1f\\N"))
        self.assertTrue(-(2**63) <= same < 2**63)

    def test_timestamp_table_uses_kst_day(self) -> None:
        with SessionLocal() as db:
            for stamp in (datetime(2026, 11, 16, 14, 30), datetime(2026, 11, 16, 15, 30)):  # 23:30 / 00:30 KST
                db.add(NaverSearchAdCampaignStatusSnapshot(customer_id="1", ncc_campaign_id="c", observed_at=stamp, campaign_name="A", status="ELIGIBLE"))
            db.commit()
            table = _table(self._summary(db, ["ads_performance"]), "ads_performance", "naver_searchad_campaign_status_snapshot")
        self.assertEqual(sorted((u.d, u.n) for u in table.units), [(D1, 1), (D2, 1)])

    def test_review_menus_are_not_diffable_and_protection_is_reported(self) -> None:
        with SessionLocal() as db:
            summary = self._summary(db, ["review_qna", "sales_purchase"], protected=["review_qna"])
        menus = {menu.menu_id: menu for menu in summary.menus}
        self.assertFalse(menus["review_qna"].diffable)
        self.assertTrue(menus["review_qna"].import_protected)
        self.assertTrue(menus["sales_purchase"].diffable)
        self.assertTrue(menus["sales_purchase"].date_scoped)

    def test_dated_menu_requires_range_and_undated_tables_are_opt_in(self) -> None:
        with SessionLocal() as db:
            with self.assertRaises(ValueError):
                build_menu_sync_summary(db, menu_ids=["sales_purchase"], date_from=None, date_to=None, include_undated=False)
            without = {t.table_name for t in _table_menu(self._summary(db, ["sales_purchase"]), "sales_purchase").tables}
            with_undated = {t.table_name for t in _table_menu(self._summary(db, ["sales_purchase"], include_undated=True), "sales_purchase").tables}
        self.assertNotIn("naver_commerce_product_order_detail", without)
        self.assertIn("naver_commerce_product_order_detail", with_undated)

    def test_selection_export_only_returns_selected_slices(self) -> None:
        with SessionLocal() as db:
            db.add_all([_sales(D1, "togle_dispatch", 1), _sales(D1, "coupang_wing", 1), _sales(D2, "togle_dispatch", 1)])
            db.commit()
            _summary, files = export_collection_sync_selection(
                db, "sales_purchase",
                [MenuSyncTableSelection(menu_id="sales_purchase", table_name=SALES, dates=[D1], groups=[["coupang_wing"]])],
            )
            rows = json.loads(files[SALES_FILE])
            other = json.loads(files["menus/sales_purchase/naver_commerce_order_daily.json"]) if "menus/sales_purchase/naver_commerce_order_daily.json" in files else []
        self.assertEqual([(r["date"], r["source"]) for r in rows], [("2026-11-16", "coupang_wing")])
        self.assertEqual(other, [])

    def test_selection_export_round_trip_fills_only_the_gap(self) -> None:
        with SessionLocal() as db:
            db.add_all([_sales(D1, "togle_dispatch", 1), _sales(D2, "togle_dispatch", 1)])
            db.commit()
            _summary, files = export_collection_sync_selection(
                db, "sales_purchase", [MenuSyncTableSelection(menu_id="sales_purchase", table_name=SALES, dates=[D2], groups=[["togle_dispatch"]])]
            )
            db.query(NaverCommerceProductSalesDaily).filter(NaverCommerceProductSalesDaily.date == D2).delete()
            db.commit()
            import_collection_sync_bundle(db, "sales_purchase", files)
            days = sorted(r.date for r in db.query(NaverCommerceProductSalesDaily).all())
        self.assertEqual(days, [D1, D2])

    def test_selection_rejects_paging_on_group_table_and_missing_dates(self) -> None:
        with SessionLocal() as db:
            with self.assertRaises(ValueError):
                export_collection_sync_selection(
                    db, "sales_purchase", [MenuSyncTableSelection(menu_id="sales_purchase", table_name=SALES, dates=[D1], offset=0, limit=10)]
                )
            with self.assertRaises(ValueError):
                export_collection_sync_selection(db, "sales_purchase", [MenuSyncTableSelection(menu_id="sales_purchase", table_name=SALES)])
            with self.assertRaises(ValueError):
                export_collection_sync_selection(db, "sales_purchase", [MenuSyncTableSelection(menu_id="sales_purchase", table_name="no_such_table", dates=[D1])])

    def test_selection_paging_on_plain_table_covers_rows_once(self) -> None:
        with SessionLocal() as db:
            for minute in range(5):
                db.add(NaverSearchAdCampaignStatusSnapshot(customer_id="1", ncc_campaign_id="c", observed_at=datetime(2026, 11, 16, 3, minute), campaign_name="A", status="ELIGIBLE"))
            db.commit()
            seen = []
            for offset in (0, 2, 4):
                _summary, files = export_collection_sync_selection(
                    db, "ads_performance",
                    [MenuSyncTableSelection(menu_id="ads_performance", table_name="naver_searchad_campaign_status_snapshot", dates=[D1], offset=offset, limit=2)],
                )
                seen.extend(r["observed_at"] for r in json.loads(files["menus/ads_performance/naver_searchad_campaign_status_snapshot.json"]))
        self.assertEqual(len(seen), 5)
        self.assertEqual(len(set(seen)), 5)


def _table_menu(summary, menu_id):
    return next(item for item in summary.menus if item.menu_id == menu_id)


class TestMenuSyncSummaryEndpoint(unittest.TestCase):
    setUp = base.TestMenuSyncApi.setUp
    tearDown = base.TestMenuSyncApi.tearDown
    _auth_headers = base.TestMenuSyncApi._auth_headers
    _clear_collection_jobs = base.TestMenuSyncApi._clear_collection_jobs
    _clear_qna_tables = base.TestMenuSyncApi._clear_qna_tables
    _seed_qna_tables = base.TestMenuSyncApi._seed_qna_tables
    _clear_review_tables = base.TestMenuSyncApi._clear_review_tables
    _seed_review_tables = base.TestMenuSyncApi._seed_review_tables
    _clear_tracking_tables = base.TestMenuSyncApi._clear_tracking_tables
    _seed_tracking_tables = base.TestMenuSyncApi._seed_tracking_tables

    def test_summary_endpoint_reports_nas_protection(self) -> None:
        os.environ["ANALYTICS_RUNTIME_ROLE"] = "nas"
        try:
            res = self.client.post(
                "/menu-sync/summary", headers=self._auth_headers(),
                json={"menu_ids": ["review_qna", "product_tracking"], "date_from": "2026-11-16", "date_to": "2026-11-17", "include_undated": True},
            )
        finally:
            os.environ.pop("ANALYTICS_RUNTIME_ROLE", None)
        self.assertEqual(res.status_code, 200, msg=res.text)
        body = res.json()
        menus = {menu["menu_id"]: menu for menu in body["menus"]}
        self.assertEqual(body["summary_version"], "menu_sync_summary_v1")
        self.assertTrue(menus["review_qna"]["import_protected"])
        self.assertFalse(menus["review_qna"]["diffable"])
        self.assertTrue(menus["product_tracking"]["diffable"])
        decides = {t["table_name"]: t["decides"] for t in menus["product_tracking"]["tables"]}
        self.assertFalse(decides["naver_product_rank_daily"])

    def test_summary_endpoint_rejects_missing_range_for_dated_menu(self) -> None:
        res = self.client.post("/menu-sync/summary", headers=self._auth_headers(), json={"menu_ids": ["sales_purchase"]})
        self.assertEqual(res.status_code, 400, msg=res.text)

    def test_summary_endpoint_requires_auth(self) -> None:
        res = self.client.post("/menu-sync/summary", json={"menu_ids": ["sales_purchase"], "date_from": "2026-11-16", "date_to": "2026-11-17"})
        self.assertIn(res.status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()
