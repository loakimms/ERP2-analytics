import json
import unittest
from datetime import date, timedelta
from types import SimpleNamespace

from db import (
    NaverCommerceProductSalesDaily,
    NaverSmartstorePurchaseKeywordDaily,
    SessionLocal,
    TrackedProductIndexScoreDaily,
    TrackedProductMeta,
    TrackedProductPageDaily,
    TrackedProductSalesManual,
)
from main import (
    PRODUCT_INDEX_WISH_STALE_DAYS,
    ProductIndexAnalyzeRequest,
    _apply_page_metrics_seed_fallback,
    _product_index_commerce_sales_qty,
    _product_index_wish_from_page_rows,
    analyze_product_index,
)

PID = 999000000091
BASE_URL = f"https://smartstore.naver.com/testmall/products/{PID}"
CATALOG_ID = 88800000091
TARGET = date(2031, 3, 1)


def _page_row(d: date, wish: int | None) -> TrackedProductPageDaily:
    return TrackedProductPageDaily(
        date=d,
        product_url=BASE_URL,
        title="실판매 테스트 상품",
        price=10000,
        review_count=100,
        rating=4.8,
        wish_count=wish,
        registered_date=TARGET - timedelta(days=300),
        recent_purchase_status="not_visible",
        http_status=200,
    )


class TestProductIndexRealSalesAndWish(unittest.TestCase):
    def setUp(self) -> None:
        with SessionLocal() as db:
            for model in (TrackedProductIndexScoreDaily, TrackedProductMeta, TrackedProductPageDaily, TrackedProductSalesManual):
                db.query(model).filter(model.product_url == BASE_URL).delete(synchronize_session=False)
            db.query(NaverCommerceProductSalesDaily).filter(NaverCommerceProductSalesDaily.product_id == PID).delete(synchronize_session=False)
            db.query(NaverSmartstorePurchaseKeywordDaily).filter(NaverSmartstorePurchaseKeywordDaily.product_id.in_([PID, CATALOG_ID])).delete(
                synchronize_session=False
            )
            db.add(TrackedProductMeta(product_url=BASE_URL, title="실판매 테스트 상품", product_id_catalog=CATALOG_ID, category1="C1"))
            db.add(TrackedProductSalesManual(product_url=BASE_URL, expected_sales_7d=120))
            for i in range(PRODUCT_INDEX_WISH_STALE_DAYS + 2):
                db.add(_page_row(TARGET - timedelta(days=i), 740))
            db.commit()

    def _add_commerce(self, days: int, qty_per_day: int) -> None:
        with SessionLocal() as db:
            # Commerce lands a day late: last loaded date is TARGET - 1.
            for i in range(1, days + 1):
                db.add(NaverCommerceProductSalesDaily(date=TARGET - timedelta(days=i), product_id=PID, source="commerce_orders", quantity=qty_per_day, order_count=qty_per_day))
            db.commit()

    def _analyze_inputs(self, target: date) -> dict:
        with SessionLocal() as db:
            analyze_product_index(ProductIndexAnalyzeRequest(product_url=BASE_URL, target_date=target), db=db)
            row = db.query(TrackedProductIndexScoreDaily).filter(TrackedProductIndexScoreDaily.product_url == BASE_URL, TrackedProductIndexScoreDaily.date == target).one()
            return json.loads(row.inputs_json or "{}")

    def test_commerce_sales_replace_stale_manual_sales(self) -> None:
        self._add_commerce(days=40, qty_per_day=3)
        inputs = self._analyze_inputs(TARGET)
        self.assertEqual(inputs["sales_7d"], 21)
        self.assertEqual(inputs["sales_30d"], 90)
        self.assertTrue(inputs["sources"]["sales_7d"].startswith("commerce_sales("))
        self.assertIn((TARGET - timedelta(days=1)).isoformat(), inputs["sources"]["sales_7d"])
        self.assertTrue(inputs["sources"]["sales_30d"].startswith("commerce_sales("))

    def test_manual_sales_used_only_without_commerce_and_labeled_with_date(self) -> None:
        old_target = date(2019, 6, 1)
        with SessionLocal() as db:
            db.add(_page_row(old_target, None))
            db.commit()
        inputs = self._analyze_inputs(old_target)
        self.assertEqual(inputs["sales_7d"], 120)
        self.assertRegex(inputs["sources"]["sales_7d"], r"^sales_manual\(\d{4}-\d{2}-\d{2}\)$")

    def test_purchase_upload_matches_url_product_id_not_only_catalog_id(self) -> None:
        old_target = date(2019, 6, 1)
        with SessionLocal() as db:
            db.add(_page_row(old_target, None))
            for i in range(5):
                db.add(NaverSmartstorePurchaseKeywordDaily(date=old_target - timedelta(days=i), product_id=PID, keyword=f"kw{i}", payments=4, amount=0))
            db.commit()
        inputs = self._analyze_inputs(old_target)
        self.assertEqual(inputs["sales_30d"], 20)
        self.assertEqual(inputs["sources"]["sales_30d"], f"purchase_upload(pid={PID},rows=5)")

    def test_other_sales_sources_are_not_double_counted(self) -> None:
        self._add_commerce(days=40, qty_per_day=3)
        with SessionLocal() as db:
            for i in range(1, 41):
                db.add(NaverCommerceProductSalesDaily(date=TARGET - timedelta(days=i), product_id=PID, source="bizdata_stats", quantity=100, order_count=100))
            db.commit()
            res = _product_index_commerce_sales_qty(db, product_url=BASE_URL, date_to=TARGET, days=7)
        self.assertEqual(res["qty"], 21)
        self.assertEqual(res["rows"], 7)

    def test_competitor_product_without_commerce_history_is_not_zero_sales(self) -> None:
        self._add_commerce(days=40, qty_per_day=3)
        with SessionLocal() as db:
            res = _product_index_commerce_sales_qty(db, product_url="https://smartstore.naver.com/other/products/999000000099", date_to=TARGET, days=7)
        self.assertIsNone(res)

    def test_long_identical_wish_run_is_reported_as_not_collected(self) -> None:
        inputs = self._analyze_inputs(TARGET)
        self.assertIsNone(inputs["wishes"])
        oldest = TARGET - timedelta(days=PRODUCT_INDEX_WISH_STALE_DAYS + 1)
        self.assertEqual(inputs["sources"]["wishes"], f"not_collected(same=740,since<={oldest.isoformat()})")

    def test_changing_wish_is_used(self) -> None:
        rows = [SimpleNamespace(date=TARGET - timedelta(days=i), wish_count=700 + i) for i in range(20)]
        self.assertEqual(_product_index_wish_from_page_rows(rows, target_date=TARGET), (700, "page_metrics"))

    def test_identical_run_inside_window_reports_exact_start(self) -> None:
        rows = [SimpleNamespace(date=TARGET - timedelta(days=i), wish_count=(740 if i < 20 else 700)) for i in range(25)]
        wish, src = _product_index_wish_from_page_rows(rows, target_date=TARGET)
        self.assertIsNone(wish)
        self.assertEqual(src, f"not_collected(same=740,since={(TARGET - timedelta(days=19)).isoformat()})")

    def test_old_last_wish_is_not_collected(self) -> None:
        last = TARGET - timedelta(days=PRODUCT_INDEX_WISH_STALE_DAYS)
        rows = [SimpleNamespace(date=TARGET, wish_count=None), SimpleNamespace(date=last, wish_count=500)]
        wish, src = _product_index_wish_from_page_rows(rows, target_date=TARGET)
        self.assertIsNone(wish)
        self.assertEqual(src, f"not_collected(last=500@{last.isoformat()})")

    def test_seed_fallback_keeps_registered_date_but_not_wish(self) -> None:
        with SessionLocal() as db:
            out = _apply_page_metrics_seed_fallback(db, BASE_URL, {"wish_count": None, "registered_date": None})
        self.assertIsNone(out["wish_count"])
        self.assertEqual(out["registered_date"], TARGET - timedelta(days=300))


if __name__ == "__main__":
    unittest.main()
