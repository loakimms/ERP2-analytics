import json
import os
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal

os.environ.setdefault("ANALYTICS_TESTING", "1")

import sales_channel_split
from db import (
    NaverCommerceProductSalesDaily,
    NaverGfaDaily,
    NaverSearchAdCampaignStatusSnapshot,
    NaverSmartstoreSearchQueryDaily,
    SessionLocal,
    engine,
    init_db,
    migrate_searchad_status_snapshot,
)
from menu_sync_collection import (
    NaverCommerceProductOrderDetailRow,
    SKIPPED_TARGET_SCHEMA_MISSING,
    SalesChannelSkuDailyRow,
    export_collection_sync_bundle,
    import_collection_sync_bundle,
)
from menu_sync_registry import build_menu_sync_bundle, import_menu_sync_bundle
from schemas import MenuSyncExportRequest

D1 = date(2026, 11, 16)
D2 = date(2026, 11, 17)


def _by_name(summaries):
    return {item.table_name: item for item in summaries}


class TestMenuSyncCollectionGroups(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        sales_channel_split.create_tables_for_tests(engine)
        migrate_searchad_status_snapshot(engine)
        self._clear()

    def tearDown(self) -> None:
        self._clear()

    def _clear(self) -> None:
        with SessionLocal() as db:
            for model in (
                NaverCommerceProductSalesDaily,
                NaverSmartstoreSearchQueryDaily,
                NaverGfaDaily,
                NaverSearchAdCampaignStatusSnapshot,
                SalesChannelSkuDailyRow,
                NaverCommerceProductOrderDetailRow,
            ):
                db.query(model).delete(synchronize_session=False)
            db.commit()

    def _sales(self, day, source, product_id, amount):
        return NaverCommerceProductSalesDaily(
            date=day, product_id=product_id, source=source, order_count=1, quantity=1, amount=Decimal(amount)
        )

    def _channel(self, day, source, key, amount):
        return SalesChannelSkuDailyRow(
            date=day, source=source, channel_code="CP_ROCKET", channel_raw_value="raw", external_item_key=key,
            parent_channel="coupang", classification_status="CONFIRMED", item_key_basis="OPTION_ID",
            order_count=1, quantity=1, amount=Decimal(amount), refund_basis="NOT_COLLECTED", date_basis="d",
            amount_basis="a", computed_at=datetime(2026, 11, 18, tzinfo=timezone.utc),
        )

    def _export(self, menu_id):
        _summary, files = export_collection_sync_bundle(db=self._db, menu_id=menu_id, date_from=D1, date_to=D2)
        return files

    def test_existing_group_with_different_values_is_kept_and_reported(self) -> None:
        with SessionLocal() as db:
            db.add_all([self._sales(D1, "togle_dispatch", 1, "1000"), self._sales(D1, "togle_dispatch", 2, "500")])
            db.add(self._sales(D2, "togle_dispatch", 1, "700"))
            db.commit()
            self._db = db
            files = self._export("sales_purchase")
            # receiving side: D1 collected earlier with other values, D2 missing
            db.query(NaverCommerceProductSalesDaily).delete(synchronize_session=False)
            db.add(self._sales(D1, "togle_dispatch", 1, "800"))
            db.commit()
            summaries = _by_name(import_collection_sync_bundle(db, "sales_purchase", files))

            rows = {(r.date, r.product_id): r.amount for r in db.query(NaverCommerceProductSalesDaily).all()}
        self.assertEqual(rows, {(D1, 1): Decimal("800"), (D2, 1): Decimal("700")})
        sales = summaries["naver_commerce_product_sales_daily"]
        self.assertEqual(sales.row_count, 1)
        self.assertEqual(sales.conflict_group_count, 1)
        self.assertEqual(sales.conflict_groups, ["2026-11-16|togle_dispatch"])

    def test_identical_group_is_not_a_conflict(self) -> None:
        with SessionLocal() as db:
            db.add(self._sales(D1, "coupang_wing", 1, "1000"))
            db.commit()
            self._db = db
            files = self._export("sales_purchase")
            summaries = _by_name(import_collection_sync_bundle(db, "sales_purchase", files))
        self.assertEqual(summaries["naver_commerce_product_sales_daily"].row_count, 0)
        self.assertEqual(summaries["naver_commerce_product_sales_daily"].conflict_group_count, 0)

    def test_channel_rows_and_order_detail_sync(self) -> None:
        with SessionLocal() as db:
            db.add_all([self._channel(D1, "coupang_wing", "11", "100"), self._channel(D1, "coupang_wing", "12", "0")])
            db.add(self._channel(D2, "coupang_wing", "11", "50"))
            db.add(NaverCommerceProductOrderDetailRow(
                product_order_id="PO-1", delivery_attribute_type="TODAY", captured_at=datetime(2026, 11, 24, tzinfo=timezone.utc)
            ))
            db.commit()
            self._db = db
            files = self._export("sales_purchase")
            self.assertIn("menus/sales_purchase/sales_channel_sku_daily.json", files)
            self.assertIn("menus/sales_purchase/naver_commerce_product_order_detail.json", files)
            # receiving side has a different snapshot of D1 (one key only) and nothing else
            db.query(SalesChannelSkuDailyRow).delete(synchronize_session=False)
            db.query(NaverCommerceProductOrderDetailRow).delete(synchronize_session=False)
            db.add(self._channel(D1, "coupang_wing", "11", "100"))
            db.commit()
            summaries = _by_name(import_collection_sync_bundle(db, "sales_purchase", files))
            channel = sorted((r.date, r.external_item_key) for r in db.query(SalesChannelSkuDailyRow).all())
            details = [r.product_order_id for r in db.query(NaverCommerceProductOrderDetailRow).all()]
        self.assertEqual(channel, [(D1, "11"), (D2, "11")])
        self.assertEqual(summaries["sales_channel_sku_daily"].conflict_groups, ["2026-11-16|coupang_wing"])
        self.assertEqual(details, ["PO-1"])

    def test_search_query_groups_by_store_date_source(self) -> None:
        with SessionLocal() as db:
            db.add(NaverSmartstoreSearchQueryDaily(store_id="s1", date=D1, source="smartstore_query_cdp", search_keyword="헤나", visit_count=3))
            db.add(NaverSmartstoreSearchQueryDaily(store_id="s1", date=D1, source="smartstore_query_upload", search_keyword="헤나", visit_count=3))
            db.commit()
            self._db = db
            files = self._export("sales_purchase")
            db.query(NaverSmartstoreSearchQueryDaily).filter(NaverSmartstoreSearchQueryDaily.source == "smartstore_query_cdp").delete()
            db.commit()
            summaries = _by_name(import_collection_sync_bundle(db, "sales_purchase", files))
            sources = sorted(r.source for r in db.query(NaverSmartstoreSearchQueryDaily).all())
        self.assertEqual(sources, ["smartstore_query_cdp", "smartstore_query_upload"])
        self.assertEqual(summaries["naver_smartstore_search_query_daily"].row_count, 1)

    def test_gfa_group_is_refused_when_its_keys_exist_under_another_source(self) -> None:
        base = dict(date=D1, campaign_id="c1", adgroup_id="", creative_id="__campaign__:c1", placement="p", audience="a")
        with SessionLocal() as db:
            db.add(NaverGfaDaily(**base, source="gfa_report_upload_conversion_campaign", cost=100))
            db.commit()
            self._db = db
            files = self._export("gfa_performance")
            db.query(NaverGfaDaily).delete(synchronize_session=False)
            db.add(NaverGfaDaily(**base, source="gfa_report_upload_traffic_campaign", cost=40))
            db.commit()
            summaries = _by_name(import_collection_sync_bundle(db, "gfa_performance", files))
            rows = [(r.source, r.cost) for r in db.query(NaverGfaDaily).all()]
        self.assertEqual(rows, [("gfa_report_upload_traffic_campaign", 40)])
        self.assertEqual(summaries["naver_gfa_performance_daily"].conflict_group_count, 1)

    def test_status_snapshot_keeps_every_observation_and_uses_kst_day(self) -> None:
        # SQLite keeps timestamps as naive UTC
        late_kst = datetime(2026, 11, 17, 14, 30)  # 2026-11-17 23:30 KST
        next_kst = datetime(2026, 11, 17, 15, 30)  # 2026-11-18 00:30 KST
        with SessionLocal() as db:
            for stamp in (late_kst, next_kst):
                db.add(NaverSearchAdCampaignStatusSnapshot(customer_id="1", ncc_campaign_id="cmp", observed_at=stamp, campaign_name="A", status="ELIGIBLE"))
            db.commit()
            self._db = db
            files = self._export("ads_performance")
            exported = json.loads(files["menus/ads_performance/naver_searchad_campaign_status_snapshot.json"])
            self.assertEqual(len(exported), 1)
            db.query(NaverSearchAdCampaignStatusSnapshot).filter(NaverSearchAdCampaignStatusSnapshot.observed_at == late_kst).delete()
            db.add(NaverSearchAdCampaignStatusSnapshot(
                customer_id="1", ncc_campaign_id="cmp", observed_at=datetime(2026, 11, 17, 3, 0), campaign_name="A", status="PAUSED"
            ))
            db.commit()
            import_collection_sync_bundle(db, "ads_performance", files)
            import_collection_sync_bundle(db, "ads_performance", files)
            count = db.query(NaverSearchAdCampaignStatusSnapshot).count()
        self.assertEqual(count, 3)

    def test_older_sender_without_new_tables_is_skipped(self) -> None:
        with SessionLocal() as db:
            db.add(self._sales(D1, "commerce_orders", 1, "10"))
            db.commit()
            manifest, files = build_menu_sync_bundle(
                db, MenuSyncExportRequest(menu_ids=["sales_purchase"], date_from=D1, date_to=D2)
            )
            new_tables = {"naver_smartstore_search_query_daily", "sales_channel_sku_daily", "naver_commerce_product_order_detail"}
            for menu in manifest.menu_summaries:
                menu.tables = [t for t in menu.tables if t.table_name not in new_tables]
            for name in list(files):
                if any(name.endswith(f"/{t}.json") for t in new_tables):
                    files.pop(name)
                    manifest.checksums.pop(name)
            db.query(NaverCommerceProductSalesDaily).delete(synchronize_session=False)
            db.commit()
            summaries = _by_name(import_menu_sync_bundle(db, manifest, files))
        self.assertEqual(summaries["naver_commerce_product_sales_daily"].row_count, 1)
        for name in new_tables:
            self.assertEqual(summaries[name].skipped_reason, "SKIPPED_UNSUPPORTED_SOURCE")

    def test_receiver_without_new_schema_skips_table(self) -> None:
        with SessionLocal() as db:
            db.add(self._channel(D1, "coupang_wing", "11", "100"))
            db.commit()
            self._db = db
            files = self._export("sales_purchase")
        sales_channel_split.channel_daily_table.drop(bind=engine)
        try:
            with SessionLocal() as db:
                summaries = _by_name(import_collection_sync_bundle(db, "sales_purchase", files))
                _summary, exported = export_collection_sync_bundle(db=db, menu_id="sales_purchase", date_from=D1, date_to=D2)
        finally:
            sales_channel_split.create_tables_for_tests(engine)
        self.assertEqual(summaries["sales_channel_sku_daily"].skipped_reason, SKIPPED_TARGET_SCHEMA_MISSING)
        self.assertNotIn("menus/sales_purchase/sales_channel_sku_daily.json", exported)


if __name__ == "__main__":
    unittest.main()
