import json
import unittest
from datetime import timedelta

from db import SessionLocal, TrackedProductIndexScoreDaily, TrackedProductKeyword, TrackedProductMeta, TrackedProductPageDaily
from main import PRODUCT_INDEX_DAILY_RECALC_DAYS, CollectionRunPayload, _collection_execute_task, _today_kst


BASE_URL = "https://smartstore.naver.com/testmall/products/999000000081"


class TestProductIndexDailyCollectionRecalc(unittest.TestCase):
    def setUp(self) -> None:
        today = _today_kst()
        with SessionLocal() as db:
            db.query(TrackedProductIndexScoreDaily).filter(TrackedProductIndexScoreDaily.product_url == BASE_URL).delete(synchronize_session=False)
            db.query(TrackedProductMeta).filter(TrackedProductMeta.product_url == BASE_URL).delete(synchronize_session=False)
            db.query(TrackedProductPageDaily).filter(TrackedProductPageDaily.product_url == BASE_URL).delete(synchronize_session=False)
            db.query(TrackedProductKeyword).filter(TrackedProductKeyword.product_url == BASE_URL).delete(synchronize_session=False)
            db.add(TrackedProductKeyword(product_url=BASE_URL, keyword="재계산 테스트", is_active=True))
            db.add(TrackedProductMeta(product_url=BASE_URL, title="재계산 테스트 상품", category1="C1", category2="C2", category3="C3"))
            for i in range(PRODUCT_INDEX_DAILY_RECALC_DAYS):
                db.add(
                    TrackedProductPageDaily(
                        date=today - timedelta(days=i),
                        product_url=BASE_URL,
                        title="재계산 테스트 상품",
                        wish_count=20,
                        registered_date=today - timedelta(days=100),
                        recent_purchase_7d_count=5,
                        recent_purchase_status="collected",
                        http_status=200,
                        error=None,
                    )
                )
            db.add(
                TrackedProductIndexScoreDaily(
                    date=today - timedelta(days=5),
                    product_url=BASE_URL,
                    final_score=0,
                    inputs_json=json.dumps({"stale": True}),
                )
            )
            db.commit()

    def test_daily_collection_recalculates_recent_window(self) -> None:
        today = _today_kst()
        result = _collection_execute_task("product_index_daily", CollectionRunPayload(), run_mode="schedule")

        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(result["date_to"], today.isoformat())
        self.assertEqual(result["date_from"], (today - timedelta(days=PRODUCT_INDEX_DAILY_RECALC_DAYS - 1)).isoformat())
        self.assertGreaterEqual(int(result["rows_written"]), PRODUCT_INDEX_DAILY_RECALC_DAYS)

        with SessionLocal() as db:
            rows = db.query(TrackedProductIndexScoreDaily).filter(TrackedProductIndexScoreDaily.product_url == BASE_URL).all()
            dates = {r.date for r in rows}
            stale = next(r for r in rows if r.date == today - timedelta(days=5))
        self.assertEqual(dates, {today - timedelta(days=i) for i in range(PRODUCT_INDEX_DAILY_RECALC_DAYS)})
        self.assertNotIn('"stale"', str(stale.inputs_json or ""))

    def test_daily_collection_runs_again_on_same_day(self) -> None:
        first = _collection_execute_task("product_index_daily", CollectionRunPayload(), run_mode="manual")
        second = _collection_execute_task("product_index_daily", CollectionRunPayload(), run_mode="schedule")
        self.assertEqual(first["status"], "SUCCESS")
        self.assertEqual(second["status"], "SUCCESS")
        self.assertGreaterEqual(int(second["analyzed"]), PRODUCT_INDEX_DAILY_RECALC_DAYS)


if __name__ == "__main__":
    unittest.main()
