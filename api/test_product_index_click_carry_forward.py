import unittest
from datetime import date, timedelta

import main
from db import CreativeOrganicDerived, NaverAdCreativeDaily, SessionLocal, init_db

BASE_URL = "https://smartstore.naver.com/testmall/products/999000000777"
OTHER_URL = "https://smartstore.naver.com/testmall/products/999000000778"
D_TO = date(2026, 10, 19)


def _creative(d0: date, creative_id: str, clicks: int = 2) -> NaverAdCreativeDaily:
    return NaverAdCreativeDaily(
        date=d0,
        campaign_name="CAMP",
        adgroup_name="GRP",
        creative_id=creative_id,
        device="ALL",
        creative_name=creative_id,
        product_title="상관없는 소재명",
        impressions=100,
        clicks=clicks,
        conversions=1,
        cost=0,
        revenue=0,
        ctr=0.0,
        cpc=0.0,
        cvr=0.0,
        roas=0.0,
        source="test",
    )


def _derived(d0: date, creative_id: str, url: str) -> CreativeOrganicDerived:
    return CreativeOrganicDerived(
        date=d0,
        campaign_name="CAMP",
        adgroup_name="GRP",
        creative_id=creative_id,
        device="ALL",
        matched_product_url=url,
        match_status="matched",
        match_rule="test",
        algo_version="test",
    )


class ProductIndexClickCarryForwardTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        with SessionLocal() as db:
            db.query(NaverAdCreativeDaily).delete(synchronize_session=False)
            db.query(CreativeOrganicDerived).delete(synchronize_session=False)
            db.commit()

    def _sum(self) -> dict:
        with SessionLocal() as db:
            return main._sum_ads_metrics_7d_for_product(db, product_url=BASE_URL, title=None, date_to=D_TO)

    def test_missing_derived_dates_use_latest_mapping(self) -> None:
        mapping_day = D_TO - timedelta(days=7)
        with SessionLocal() as db:
            db.add(_creative(mapping_day, "cr-1"))
            db.add(_derived(mapping_day, "cr-1", BASE_URL))
            for i in range(7):
                db.add(_creative(D_TO - timedelta(days=i), "cr-1"))
            db.commit()

        ads = self._sum()

        self.assertEqual(ads["rows"], 7)
        self.assertEqual(ads["clicks"], 14)
        self.assertEqual(ads["conversions"], 7)
        self.assertEqual(ads["impressions"], 700)
        self.assertTrue(str(ads["source"]).startswith("creative_derived+carry_forward("), ads["source"])
        self.assertIn(f"map={mapping_day.isoformat()}", ads["source"])

    def test_dates_with_derived_rows_keep_real_zero_for_unmatched_product(self) -> None:
        with SessionLocal() as db:
            for i in range(7):
                d0 = D_TO - timedelta(days=i)
                db.add(_creative(d0, "cr-1"))
                db.add(_creative(d0, "cr-2"))
                db.add(_derived(d0, "cr-2", OTHER_URL))
                if i == 6:
                    db.add(_derived(d0, "cr-1", BASE_URL))
            db.commit()

        ads = self._sum()

        self.assertEqual(ads["rows"], 1)
        self.assertEqual(ads["clicks"], 2)
        self.assertEqual(ads["source"], "creative_derived")

    def test_partial_gap_only_fills_missing_dates(self) -> None:
        with SessionLocal() as db:
            for i in range(7):
                d0 = D_TO - timedelta(days=i)
                db.add(_creative(d0, "cr-1", clicks=3))
                if i >= 4:
                    db.add(_derived(d0, "cr-1", BASE_URL))
            db.commit()

        ads = self._sum()

        self.assertEqual(ads["rows"], 7)
        self.assertEqual(ads["clicks"], 21)
        self.assertIn("days=4", ads["source"])

    def test_click_score_no_longer_zero_when_mapping_table_stopped(self) -> None:
        mapping_day = D_TO - timedelta(days=7)
        with SessionLocal() as db:
            db.add(_creative(mapping_day, "cr-1"))
            db.add(_derived(mapping_day, "cr-1", BASE_URL))
            for i in range(7):
                db.add(_creative(D_TO - timedelta(days=i), "cr-1"))
            db.commit()

        ads = self._sum()
        score = main._score_click_proxy(C=ads["clicks"], V=ads["conversions"], CTR=ads["ctr"], CTR_cat_avg=0.0)

        self.assertGreater(score, 0)


if __name__ == "__main__":
    unittest.main()
