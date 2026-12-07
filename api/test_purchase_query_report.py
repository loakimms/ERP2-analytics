import io
import unittest
import zipfile
from datetime import timedelta
from unittest.mock import patch
from xml.sax.saxutils import escape


def _xlsx(rows: list[list[object]]) -> bytes:
    sheet_rows: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        cells: list[str] = []
        for c_idx, value in enumerate(row):
            col = ""
            n = c_idx + 1
            while n:
                n, rem = divmod(n - 1, 26)
                col = chr(65 + rem) + col
            ref = f"{col}{r_idx}"
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>')
        sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        + "".join(sheet_rows)
        + "</sheetData></worksheet>"
    )
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as blob:
        blob.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        blob.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="QUERY" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        blob.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        blob.writestr("xl/worksheets/sheet1.xml", sheet)
    return bio.getvalue()


HEADER = ["날짜", "경로(1단계)", "검색어", "방문수", "상품결제건수", "구매전환율", "판매금액(총)", "상품결제단가"]
SAMPLE_ROWS = [
    HEADER,
    ["2026-11-09", "전체", "전체", 210, 23, 11.0, 931000, 40478],
    ["2026-11-09", "네이버 광고", "헤나염색약", 71, 5, 7.0, 190000, 38000],
    ["2026-11-09", "네이버 검색", "헤나염색약", 33, 2, 6.1, 86000, 43000],
    ["2026-11-09", "네이버 광고", "천연염색약", 21, 0, 0.0, 0, 0],
    ["2026-11-09", "네이버 광고", "수자타헤나", 18, 4, 22.2, 172000, 43000],
    ["2026-11-09", "네이버 검색", "수자타헤나", 14, 5, 35.7, 200000, 40000],
    ["2026-11-09", "네이버 광고", "새치염색약", 14, 0, 0.0, 0, 0],
    ["2026-11-09", "네이버 광고", "헤나염색", 11, 3, 27.3, 97000, 32333],
    ["2026-11-09", "네이버 검색", "헤나", 9, 2, 22.2, 112000, 56000],
    ["2026-11-09", "네이버 광고", "헤나", 8, 1, 12.5, 60000, 60000],
    ["2026-11-09", "네이버 광고", "천연헤나염색약", 6, 0, 0.0, 0, 0],
    ["2026-11-09", "네이버 광고", "수자타헤나염색", 5, 1, 20.0, 14000, 14000],
]
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class PurchaseQueryParseTest(unittest.TestCase):
    def test_parse_sample_splits_daily_total_and_query_detail(self) -> None:
        from purchase_query_report import parse_purchase_query_xlsx

        parsed = parse_purchase_query_xlsx(_xlsx(SAMPLE_ROWS))
        self.assertEqual(parsed["errors"], [])
        self.assertEqual(parsed["counts"]["data_rows"], 12)
        self.assertEqual(parsed["counts"]["daily_total"], 1)
        self.assertEqual(parsed["counts"]["query_detail"], 11)
        self.assertEqual(parsed["totals"]["query_detail"]["visit_count"], 210)
        self.assertEqual(parsed["totals"]["query_detail"]["payment_count"], 23)
        self.assertEqual(parsed["totals"]["query_detail"]["sales_amount_gross"], 931000)
        self.assertEqual(parsed["totals"]["daily_total"], parsed["totals"]["query_detail"])

    def test_parse_query_only_workbook_without_path_column(self) -> None:
        from purchase_query_report import parse_purchase_query_xlsx

        rows = [
            ["날짜", "검색어", "방문수", "상품결제건수", "구매전환율", "판매금액(총)", "상품결제단가"],
            ["2026-11-09", "전체", 237, 24, 10.1, 945000, 39375],
            ["2026-11-09", "헤나염색약", 106, 7, 6.6, 276000, 39429],
            ["2026-11-09", "수자타헤나", 33, 9, 27.3, 372000, 41333],
            ["2026-11-09", "천연염색약", 25, 0, 0, 0, 0],
            ["2026-11-09", "헤나", 17, 3, 17.6, 172000, 57333],
            ["2026-11-09", "새치염색약", 14, 0, 0, 0, 0],
            ["2026-11-09", "헤나염색", 12, 3, 25, 97000, 32333],
            ["2026-11-09", "수지타헤나", 7, 1, 14.3, 14000, 14000],
            ["2026-11-09", "천연헤나염색약", 7, 0, 0, 0, 0],
            ["2026-11-09", "천연염색", 6, 0, 0, 0, 0],
            ["2026-11-09", "수자타헤나염색", 5, 1, 20, 14000, 14000],
            ["2026-11-09", "천연헤나", 5, 0, 0, 0, 0],
        ]
        parsed = parse_purchase_query_xlsx(_xlsx(rows))
        self.assertEqual(parsed["errors"], [])
        self.assertEqual(parsed["counts"]["daily_total"], 1)
        self.assertEqual(parsed["counts"]["query_detail"], 11)
        self.assertTrue(all(r["path_level1"] == "전체" for r in parsed["rows"]))
        self.assertEqual(parsed["totals"]["query_detail"]["visit_count"], 237)
        self.assertEqual(parsed["totals"]["query_detail"]["payment_count"], 24)
        self.assertEqual(parsed["totals"]["query_detail"]["sales_amount_gross"], 945000)

    def test_parse_rejects_sum_mismatch_and_duplicate_detail(self) -> None:
        from purchase_query_report import parse_purchase_query_xlsx

        broken = [list(r) for r in SAMPLE_ROWS]
        broken[2][3] = 70
        self.assertTrue(any("검색어 상세 합계와 일별 전체가 다릅니다" in e for e in parse_purchase_query_xlsx(_xlsx(broken))["errors"]))

        dup = [list(r) for r in SAMPLE_ROWS] + [["2026-11-09", "네이버 광고", "헤나염색약", 0, 0, 0, 0, 0]]
        self.assertTrue(any("중복" in e for e in parse_purchase_query_xlsx(_xlsx(dup))["errors"]))


class PurchaseQueryCollectionMappingTest(unittest.TestCase):
    def setUp(self) -> None:
        from db import NaverSmartstoreSearchQueryDaily, NaverSmartstoreSearchQueryProductDaily, SessionLocal, init_db

        init_db()
        with SessionLocal() as db:
            db.query(NaverSmartstoreSearchQueryDaily).delete()
            db.query(NaverSmartstoreSearchQueryProductDaily).delete()
            db.commit()

    def tearDown(self) -> None:
        from db import NaverSmartstoreSearchQueryDaily, NaverSmartstoreSearchQueryProductDaily, SessionLocal

        with SessionLocal() as db:
            db.query(NaverSmartstoreSearchQueryDaily).delete()
            db.query(NaverSmartstoreSearchQueryProductDaily).delete()
            db.commit()

    def test_purchase_keywords_task_uses_search_query_contract(self) -> None:
        from datetime import date
        import main

        self.assertEqual(main._page_metrics_task_id_for_mode("purchase_search_query_cdp"), "purchase_keywords")
        self.assertIn("naver_smartstore_search_query_daily", main.COLLECTION_TASK_REGISTRY["purchase_keywords"]["target_tables"])
        self.assertEqual(main.COLLECTION_TABLE_DATE_COLUMNS["naver_smartstore_search_query_daily"], "date")
        url = main._purchase_keywords_cdp_url(date(2026, 11, 9))  # type: ignore[attr-defined]
        self.assertIn("store-analytics/query", url)
        self.assertIn("analyticsQueryDateFrom=2026-11-09", url)
        self.assertIn("analyticsQueryDateTo=2026-11-09", url)

    def test_pending_summary_reports_empty_query_table_as_missing_dates(self) -> None:
        import main
        from db import SessionLocal

        target = main._purchase_search_query_latest_collectable_date()
        expected_from = main._purchase_search_query_scan_start(target)
        expected_count = (target - expected_from).days + 1
        with SessionLocal() as db:
            pending = main._collection_pending_summary(db, "purchase_keywords")

        self.assertTrue(pending["has_pending"])
        self.assertEqual(pending["missing_date_count"], expected_count)
        self.assertEqual(pending["missing_segments"], [[expected_from.isoformat(), target.isoformat()]])
        self.assertEqual(pending["date_from"], expected_from.isoformat())
        self.assertIn("naver_smartstore_search_query_daily", pending["missing_dates_by_table"])
        self.assertNotIn("collection_errors", pending)

    def test_pending_summary_keeps_pre_existing_gap_after_later_dates_are_saved(self) -> None:
        import main
        from db import NaverSmartstoreSearchQueryDaily, SessionLocal

        target = main._purchase_search_query_latest_collectable_date()
        expected_from = main._purchase_search_query_scan_start(target)
        with SessionLocal() as db:
            for row_type, keyword, visits in [
                ("DAILY_TOTAL", "전체", 10),
                ("QUERY_DETAIL", "헤나", 10),
            ]:
                db.add(
                    NaverSmartstoreSearchQueryDaily(
                        date=target,
                        row_type=row_type,
                        path_level1="전체",
                        search_keyword=keyword,
                        source="smartstore_query_cdp",
                        visit_count=visits,
                        payment_count=0,
                        sales_amount_gross=0,
                    )
                )
            db.commit()
            pending = main._collection_pending_summary(db, "purchase_keywords")

        self.assertTrue(pending["has_pending"])
        self.assertEqual(pending["missing_segments"], [[expected_from.isoformat(), target.isoformat()]])
        self.assertEqual(pending["date_from"], expected_from.isoformat())

    def test_pending_summary_requires_daily_total_and_query_detail(self) -> None:
        import main
        from db import NaverSmartstoreSearchQueryDaily, SessionLocal

        target = main._purchase_search_query_latest_collectable_date()
        first_day = main._purchase_search_query_scan_start(target)
        expected_count = (target - first_day).days + 1
        with SessionLocal() as db:
            db.add(
                NaverSmartstoreSearchQueryDaily(
                    date=first_day,
                    row_type="DAILY_TOTAL",
                    path_level1="전체",
                    search_keyword="전체",
                    source="smartstore_query_cdp",
                    visit_count=0,
                    payment_count=0,
                    sales_amount_gross=0,
                )
            )
            db.commit()
            pending = main._collection_pending_summary(db, "purchase_keywords")

        self.assertTrue(pending["has_pending"])
        self.assertEqual(pending["missing_date_count"], expected_count)
        self.assertEqual(pending["missing_segments"], [[first_day.isoformat(), target.isoformat()]])

        with SessionLocal() as db:
            db.add(
                NaverSmartstoreSearchQueryDaily(
                    date=first_day,
                    row_type="QUERY_DETAIL",
                    path_level1="전체",
                    search_keyword="헤나",
                    source="smartstore_query_cdp",
                    visit_count=1,
                    payment_count=0,
                    sales_amount_gross=0,
                )
            )
            db.commit()
            pending = main._collection_pending_summary(db, "purchase_keywords")

        self.assertTrue(pending["has_pending"])
        self.assertEqual(pending["missing_date_count"], expected_count)
        self.assertEqual(pending["missing_segments"], [[first_day.isoformat(), target.isoformat()]])

        with SessionLocal() as db:
            db.add(
                NaverSmartstoreSearchQueryDaily(
                    date=first_day,
                    row_type="QUERY_DETAIL",
                    path_level1="네이버 검색",
                    search_keyword="헤나",
                    source="smartstore_query_cdp",
                    visit_count=1,
                    payment_count=0,
                    sales_amount_gross=0,
                )
            )
            db.commit()
            pending = main._collection_pending_summary(db, "purchase_keywords")

        self.assertTrue(pending["has_pending"])
        self.assertEqual(pending["missing_date_count"], expected_count)

        from db import NaverSmartstoreSearchQueryProductDaily

        with SessionLocal() as db:
            for row_type, product_no, keyword in [("DAILY_TOTAL", "", ""), ("QUERY_DETAIL", "4743750201", "헤나")]:
                db.add(
                    NaverSmartstoreSearchQueryProductDaily(
                        date=first_day,
                        row_type=row_type,
                        channel_product_no=product_no,
                        search_keyword=keyword,
                        source="smartstore_query_cdp",
                        visit_count=1,
                        payment_count=0,
                        sales_amount_gross=0,
                    )
                )
            db.commit()
            pending = main._collection_pending_summary(db, "purchase_keywords")

        self.assertTrue(pending["has_pending"])
        self.assertEqual(pending["missing_date_count"], expected_count - 1)
        self.assertEqual(pending["missing_segments"], [[(first_day + timedelta(days=1)).isoformat(), target.isoformat()]])

    def test_pending_summary_reports_calculation_error_instead_of_zero_missing(self) -> None:
        import main
        from db import SessionLocal

        with SessionLocal() as db:
            with patch("main._collection_purchase_keyword_missing_by_table", side_effect=RuntimeError("boom")):
                pending = main._collection_pending_summary(db, "purchase_keywords")

        self.assertTrue(pending["has_pending"])
        self.assertEqual(pending["missing_date_count"], 0)
        self.assertEqual(pending["collection_status"], "error")
        self.assertIn("naver_smartstore_search_query_daily", pending["collection_errors"])
        self.assertIn("naver_smartstore_search_query_product_daily", pending["collection_errors"])

    def test_purchase_keyword_run_rejects_dates_after_latest_collectable(self) -> None:
        import main

        latest = main._purchase_search_query_latest_collectable_date()
        payload = main.CollectionRunPayload(
            mode="manual",
            force=True,
            date_from=latest + timedelta(days=1),
            date_to=latest + timedelta(days=1),
        )

        result = main._collection_execute_task("purchase_keywords", payload, run_mode="manual")

        self.assertFalse(result["queued"])
        self.assertEqual(result["reason"], "no_collectable_purchase_keyword_cdp_dates")
        self.assertEqual(result["latest_collectable_date"], latest.isoformat())


class PurchaseQueryUploadApiTest(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient
        from db import NaverSmartstoreSearchQueryDaily, SessionLocal
        import main

        main.init_db()
        with SessionLocal() as s:
            s.query(NaverSmartstoreSearchQueryDaily).delete()
            s.commit()
        self.client = TestClient(main.app)

    def _upload(self, rows: list[list[object]], name: str = "query_20261109-20261109.xlsx"):
        return self.client.post(
            "/purchase/keywords/query/upload?expected_date_from=2026-11-09&expected_date_to=2026-11-09",
            files={"file": (name, _xlsx(rows), XLSX_MIME)},
        )

    def test_upload_stores_query_rows_and_dashboard_without_double_counting(self) -> None:
        res = self._upload(SAMPLE_ROWS)
        self.assertEqual(res.status_code, 200, msg=res.text)
        body = res.json()
        self.assertEqual(body["inserted_total"], 11)
        self.assertEqual(body["counts"]["daily_total"], 1)
        self.assertEqual(body["counts"]["query_detail"], 11)
        self.assertEqual(len(body["file_sha256"]), 64)

        daily = self.client.get("/purchase/keywords/query/daily?date_from=2026-11-09&date_to=2026-11-09")
        self.assertEqual(daily.status_code, 200, msg=daily.text)
        self.assertEqual(daily.json()["total"], 11)

        totals = self.client.get("/purchase/keywords/query/daily?date_from=2026-11-09&date_to=2026-11-09&row_type=DAILY_TOTAL")
        self.assertEqual(totals.status_code, 200, msg=totals.text)
        self.assertEqual(totals.json()["total"], 1)

        dash = self.client.get("/purchase/keywords/query/dashboard?date_from=2026-11-09&date_to=2026-11-09")
        self.assertEqual(dash.status_code, 200, msg=dash.text)
        self.assertEqual(dash.json()["totals"]["visit_count"], 210)
        self.assertEqual(dash.json()["totals"]["payment_count"], 23)
        self.assertEqual(dash.json()["totals"]["sales_amount_gross"], 931000)

    def test_reupload_same_file_and_modified_file_replace_snapshot(self) -> None:
        self.assertEqual(self._upload(SAMPLE_ROWS).status_code, 200)
        self.assertEqual(self._upload(SAMPLE_ROWS).status_code, 200)
        daily = self.client.get("/purchase/keywords/query/daily?date_from=2026-11-09&date_to=2026-11-09")
        self.assertEqual(daily.json()["total"], 11)

        modified = [list(r) for r in SAMPLE_ROWS]
        modified[1][6] = 932000
        modified[2][6] = 191000
        self.assertEqual(self._upload(modified, name="query_20261109-20261109_modified.xlsx").status_code, 200)
        dash = self.client.get("/purchase/keywords/query/dashboard?date_from=2026-11-09&date_to=2026-11-09")
        self.assertEqual(dash.json()["totals"]["sales_amount_gross"], 932000)
        self.assertEqual(self.client.get("/purchase/keywords/query/daily?date_from=2026-11-09&date_to=2026-11-09").json()["total"], 11)

    def test_integrity_failure_and_corrupt_file_do_not_replace_existing_rows(self) -> None:
        self.assertEqual(self._upload(SAMPLE_ROWS).status_code, 200)

        broken = [list(r) for r in SAMPLE_ROWS]
        broken[1][3] = 999
        res = self._upload(broken, name="query_broken.xlsx")
        self.assertEqual(res.status_code, 400, msg=res.text)

        corrupt = self.client.post(
            "/purchase/keywords/query/upload?expected_date_from=2026-11-09&expected_date_to=2026-11-09",
            files={"file": ("broken.xlsx", b"not-xlsx", XLSX_MIME)},
        )
        self.assertEqual(corrupt.status_code, 400, msg=corrupt.text)

        dash = self.client.get("/purchase/keywords/query/dashboard?date_from=2026-11-09&date_to=2026-11-09")
        self.assertEqual(dash.json()["totals"]["visit_count"], 210)
        self.assertEqual(dash.json()["totals"]["sales_amount_gross"], 931000)

    def test_insert_failure_rolls_back_delete(self) -> None:
        self.assertEqual(self._upload(SAMPLE_ROWS).status_code, 200)
        modified = [list(r) for r in SAMPLE_ROWS]
        modified[1][6] = 932000
        modified[2][6] = 191000
        with patch("sqlalchemy.orm.Session.bulk_insert_mappings", side_effect=RuntimeError("insert failed")):
            with self.assertRaises(RuntimeError):
                self._upload(modified, name="query_insert_failure.xlsx")

        dash = self.client.get("/purchase/keywords/query/dashboard?date_from=2026-11-09&date_to=2026-11-09")
        self.assertEqual(dash.json()["totals"]["visit_count"], 210)
        self.assertEqual(dash.json()["totals"]["sales_amount_gross"], 931000)


if __name__ == "__main__":
    unittest.main()
