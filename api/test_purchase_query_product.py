import unittest
from datetime import date

from test_purchase_query_report import SAMPLE_ROWS, XLSX_MIME, _xlsx

PRODUCT_HEADER = ["날짜", "채널상품명", "채널상품번호", "검색어", "방문수", "상품결제건수", "구매전환율", "판매금액(총)", "상품결제단가"]
PRODUCT_ROWS = [
    PRODUCT_HEADER,
    ["2026-11-09~2026-11-10", "전체", "전체", "전체", 60, 6, 10.0, 240000, 40000],
    ["2026-11-09", "전체", "전체", "전체", 30, 3, 10.0, 120000, 40000],
    ["2026-11-09", "상품A", "1000000001", "키워드1", 20, 2, 10.0, 80000, 40000],
    ["2026-11-09", "상품A", "1000000001", "키워드2", 4, 0, 0.0, 0, 0],
    ["2026-11-09", "상품B", "1000000002", "키워드1", 6, 1, 16.7, 40000, 40000],
    ["2026-11-10", "전체", "전체", "전체", 30, 3, 10.0, 120000, 40000],
    ["2026-11-10", "상품A", "1000000001", "키워드2", 10, 1, 10.0, 40000, 40000],
    ["2026-11-10", "상품B", "1000000002", "키워드1", 20, 2, 10.0, 80000, 40000],
]


class PurchaseQueryProductParseTest(unittest.TestCase):
    def test_product_file_parses_with_matching_daily_totals(self) -> None:
        from purchase_query_report import QUERY_BASIS_PRODUCT, detect_purchase_query_basis, parse_purchase_query_product_xlsx

        raw = _xlsx(PRODUCT_ROWS)
        self.assertEqual(detect_purchase_query_basis(raw), QUERY_BASIS_PRODUCT)
        parsed = parse_purchase_query_product_xlsx(raw)
        self.assertEqual(parsed["errors"], [])
        self.assertEqual(parsed["counts"]["daily_total"], 2)
        self.assertEqual(parsed["counts"]["query_detail"], 5)
        self.assertEqual(parsed["counts"]["period_total"], 1)
        detail = [r for r in parsed["rows"] if r["row_type"] == "QUERY_DETAIL"]
        self.assertEqual({r["channel_product_no"] for r in detail}, {"1000000001", "1000000002"})
        totals = [r for r in parsed["rows"] if r["row_type"] == "DAILY_TOTAL"]
        self.assertTrue(all(r["channel_product_no"] == "" and r["search_keyword"] == "" for r in totals))

    def test_product_file_rejects_sum_mismatch_and_partial_total_rows(self) -> None:
        from purchase_query_report import parse_purchase_query_product_xlsx

        broken = [list(r) for r in PRODUCT_ROWS]
        broken[3][5] = 9
        self.assertTrue(any("상품별 검색어 상세 합계와 일별 전체가 다릅니다" in e for e in parse_purchase_query_product_xlsx(_xlsx(broken))["errors"]))

        partial = [list(r) for r in PRODUCT_ROWS] + [["2026-11-10", "전체", "전체", "키워드9", 0, 0, 0, 0, 0]]
        self.assertTrue(any("하나만 전체" in e for e in parse_purchase_query_product_xlsx(_xlsx(partial))["errors"]))

    def test_each_parser_refuses_the_other_basis(self) -> None:
        from purchase_query_report import QUERY_BASIS_PATH, detect_purchase_query_basis, parse_purchase_query_product_xlsx, parse_purchase_query_xlsx

        self.assertTrue(any("검색어/채널상품 기준 파일" in e for e in parse_purchase_query_xlsx(_xlsx(PRODUCT_ROWS))["errors"]))
        self.assertEqual(detect_purchase_query_basis(_xlsx(SAMPLE_ROWS)), QUERY_BASIS_PATH)
        self.assertTrue(any("채널상품번호 열이 없습니다" in e for e in parse_purchase_query_product_xlsx(_xlsx(SAMPLE_ROWS))["errors"]))


class PurchaseQueryProductApiTest(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient
        from db import (
            NaverSmartstorePurchaseKeywordDaily,
            NaverSmartstoreSearchQueryDaily,
            NaverSmartstoreSearchQueryProductDaily,
            SessionLocal,
        )
        import main

        main.init_db()
        self.models = (NaverSmartstorePurchaseKeywordDaily, NaverSmartstoreSearchQueryDaily, NaverSmartstoreSearchQueryProductDaily)
        self._clear()
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        self._clear()

    def _clear(self) -> None:
        from db import SessionLocal

        with SessionLocal() as s:
            for model in self.models:
                s.query(model).delete()
            s.commit()

    def _upload(self, rows, *, basis: str | None = None, date_from: str = "2026-11-09", date_to: str = "2026-11-10"):
        url = f"/purchase/keywords/query/upload?source=smartstore_query_cdp&expected_date_from={date_from}&expected_date_to={date_to}"
        if basis:
            url += f"&expected_basis={basis}"
        return self.client.post(url, files={"file": ("query_test.xlsx", _xlsx(rows), XLSX_MIME)})

    def test_product_upload_goes_to_product_table_only(self) -> None:
        from db import NaverSmartstoreSearchQueryDaily, NaverSmartstoreSearchQueryProductDaily, SessionLocal

        res = self._upload(PRODUCT_ROWS, basis="product")
        self.assertEqual(res.status_code, 200, msg=res.text)
        body = res.json()
        self.assertEqual(body["basis"], "product")
        self.assertEqual(body["target_table"], "naver_smartstore_search_query_product_daily")
        self.assertEqual(body["inserted_by_date"], {"2026-11-09": 3, "2026-11-10": 2})
        with SessionLocal() as s:
            self.assertEqual(s.query(NaverSmartstoreSearchQueryProductDaily).count(), 7)
            self.assertEqual(s.query(NaverSmartstoreSearchQueryDaily).count(), 0)

    def test_auto_detect_and_basis_mismatch(self) -> None:
        self.assertEqual(self._upload(PRODUCT_ROWS).json()["basis"], "product")
        mismatch = self._upload(PRODUCT_ROWS, basis="path")
        self.assertEqual(mismatch.status_code, 400, msg=mismatch.text)
        self.assertEqual(mismatch.json()["detail"]["error"], "purchase_query_basis_mismatch")
        path = self._upload(SAMPLE_ROWS, basis="path", date_from="2026-11-09", date_to="2026-11-09")
        self.assertEqual(path.status_code, 200, msg=path.text)
        self.assertEqual(path.json()["basis"], "path")

    def test_purchase_keywords_daily_fills_only_dates_without_legacy_rows(self) -> None:
        from db import NaverSmartstorePurchaseKeywordDaily, SessionLocal

        self.assertEqual(self._upload(PRODUCT_ROWS, basis="product").status_code, 200)
        with SessionLocal() as s:
            s.add(
                NaverSmartstorePurchaseKeywordDaily(
                    date=date(2026, 11, 9),
                    product_id=1000000001,
                    channel_group="",
                    channel_name="",
                    keyword="레거시키워드",
                    category1="대분류",
                    category2="중분류",
                    category3="소분류",
                    product_name="상품A",
                    payments=7,
                    amount=70000,
                    source="smartstore_cdp",
                )
            )
            s.commit()

        rows = self.client.get("/purchase/keywords/daily?date_from=2026-11-09&date_to=2026-11-10&product_id=1000000001").json()
        by_date = {}
        for r in rows:
            by_date.setdefault(r["date"], []).append(r)
        self.assertEqual([r["keyword"] for r in by_date["2026-11-09"]], ["레거시키워드"])
        self.assertEqual([(r["keyword"], r["payments"]) for r in by_date["2026-11-10"]], [("키워드2", 1.0)])
        self.assertEqual(by_date["2026-11-10"][0]["category3"], "소분류")
        self.assertEqual(by_date["2026-11-10"][0]["source"], "smartstore_query_product")

        only_new = self.client.get(
            "/purchase/keywords/daily?date_from=2026-11-09&date_to=2026-11-10&source=smartstore_query_product"
        ).json()
        self.assertEqual(len(only_new), 5)
        self.assertEqual(sum(r["payments"] for r in only_new), 6)

        legacy_only = self.client.get("/purchase/keywords/daily?date_from=2026-11-09&date_to=2026-11-10&source=smartstore_cdp").json()
        self.assertEqual([r["keyword"] for r in legacy_only], ["레거시키워드"])

        category = self.client.get(
            "/purchase/keywords/daily?date_from=2026-11-10&date_to=2026-11-10&category3=소분류"
        ).json()
        self.assertEqual([r["product_id"] for r in category], [1000000001])

    def test_collection_menu_reports_each_basis_separately(self) -> None:
        import main
        from db import NaverSmartstoreSearchQueryDaily, NaverSmartstoreSearchQueryProductDaily, SessionLocal

        path_table = "naver_smartstore_search_query_daily"
        product_table = "naver_smartstore_search_query_product_daily"
        self.assertEqual(main.COLLECTION_TASK_REGISTRY["purchase_keywords"]["target_tables"], [path_table, product_table])
        self.assertEqual(main.COLLECTION_TABLE_DATE_COLUMNS[product_table], "date")

        target = main._purchase_search_query_latest_collectable_date()
        expected_count = (target - main._purchase_search_query_scan_start(target)).days + 1
        with SessionLocal() as db:
            for row_type, level1, keyword in [("DAILY_TOTAL", "전체", "전체"), ("QUERY_DETAIL", "네이버 검색", "키워드1")]:
                db.add(
                    NaverSmartstoreSearchQueryDaily(
                        date=target,
                        row_type=row_type,
                        path_level1=level1,
                        search_keyword=keyword,
                        source="smartstore_query_cdp",
                        visit_count=3,
                        payment_count=0,
                        sales_amount_gross=0,
                    )
                )
            db.commit()
            pending = main._collection_pending_summary(db, "purchase_keywords")
            persisted = main._collection_persistence_summary(db, "purchase_keywords", target, target)

        self.assertEqual(pending["missing_date_count"], expected_count)
        self.assertNotIn(target.isoformat(), pending["missing_dates_by_table"][path_table])
        self.assertIn(target.isoformat(), pending["missing_dates_by_table"][product_table])
        self.assertEqual(persisted["checked_tables"], [path_table, product_table])
        self.assertEqual(persisted["rows_by_table"][path_table], 2)
        self.assertEqual(persisted["empty_dates_by_table"], {product_table: [target.isoformat()]})

        with SessionLocal() as db:
            db.add(
                NaverSmartstoreSearchQueryProductDaily(
                    store_id="default",
                    date=target,
                    row_type="DAILY_TOTAL",
                    channel_product_no="",
                    search_keyword="",
                    source="smartstore_query_cdp",
                    visit_count=0,
                    payment_count=0,
                    sales_amount_gross=0,
                )
            )
            db.commit()
            pending = main._collection_pending_summary(db, "purchase_keywords")
            persisted = main._collection_persistence_summary(db, "purchase_keywords", target, target)

        self.assertEqual(pending["missing_date_count"], expected_count - 1)
        for table in (path_table, product_table):
            self.assertNotIn(target.isoformat(), pending["missing_dates_by_table"].get(table, []))
        self.assertEqual(persisted["empty_dates_by_table"], {})

        coverage = self.client.get("/collection/tasks?include_pending=false").json()["coverage"]["purchase"]
        self.assertEqual(
            [c["table"] for c in coverage],
            ["naver_smartstore_purchase_keyword_daily", path_table, product_table],
        )

    def test_pending_requires_product_rows_after_path_rows(self) -> None:
        import main
        from db import SessionLocal

        self.assertEqual(self._upload(SAMPLE_ROWS, basis="path", date_from="2026-11-09", date_to="2026-11-09").status_code, 200)
        day = date(2026, 11, 9)
        with SessionLocal() as s:
            self.assertIn(day, main._collection_purchase_keyword_missing_source_dates(s, day, day, raise_errors=True))
        self.assertEqual(self._upload(PRODUCT_ROWS, basis="product").status_code, 200)
        with SessionLocal() as s:
            self.assertEqual(main._collection_purchase_keyword_missing_source_dates(s, day, day, raise_errors=True), [])

    def test_basis_status_separates_auto_collection_from_file_upload(self) -> None:
        path_table = "naver_smartstore_search_query_daily"
        product_table = "naver_smartstore_search_query_product_daily"

        before = self.client.get("/collection/tasks?include_pending=false&include_coverage=false").json()["tasks"]
        empty = next(t for t in before if t["task_id"] == "purchase_keywords")["purchase_query_basis"]
        self.assertEqual([b["table"] for b in empty], [path_table, product_table])
        self.assertTrue(all(b["rows"] == 0 and b["auto"] is None and b["upload"] is None for b in empty))

        self.assertEqual(self._upload(SAMPLE_ROWS, basis="path", date_from="2026-11-09", date_to="2026-11-09").status_code, 200)
        res = self.client.post(
            "/purchase/keywords/query/upload?source=smartstore_query_upload&expected_basis=product&expected_date_from=2026-11-09&expected_date_to=2026-11-10",
            files={"file": ("query_test.xlsx", _xlsx(PRODUCT_ROWS), XLSX_MIME)},
        )
        self.assertEqual(res.status_code, 200, msg=res.text)

        tasks = self.client.get("/collection/tasks?include_pending=false&include_coverage=false").json()["tasks"]
        by_table = {b["table"]: b for b in next(t for t in tasks if t["task_id"] == "purchase_keywords")["purchase_query_basis"]}
        path = by_table[path_table]
        self.assertGreater(path["auto"]["rows"], 0)
        self.assertEqual(path["auto"]["max_date"], "2026-11-09")
        self.assertIsNone(path["upload"])
        self.assertEqual(path["rows"], path["auto"]["rows"])

        product = by_table[product_table]
        self.assertIsNone(product["auto"])
        self.assertEqual(product["upload"], {"rows": 7, "min_date": "2026-11-09", "max_date": "2026-11-10"})
        self.assertEqual((product["rows"], product["min_date"], product["max_date"]), (7, "2026-11-09", "2026-11-10"))
        self.assertTrue(all(t.get("purchase_query_basis") is None for t in tasks if t["task_id"] != "purchase_keywords"))


if __name__ == "__main__":
    unittest.main()
