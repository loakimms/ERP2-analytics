import unittest
from datetime import date, timedelta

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


class PurchaseQueryBasisIndependentCollectionTest(unittest.TestCase):
    """Block M3: 날짜마다 비어 있는 기준만 수집하고, 한 기준의 실패를 다른 기준과 분리한다."""

    PATH_TABLE = "naver_smartstore_search_query_daily"
    PRODUCT_TABLE = "naver_smartstore_search_query_product_daily"

    def setUp(self) -> None:
        from fastapi.testclient import TestClient
        from db import CollectionJobRun, NaverSmartstoreSearchQueryDaily, NaverSmartstoreSearchQueryProductDaily
        import main

        main.init_db()
        self.models = (NaverSmartstoreSearchQueryDaily, NaverSmartstoreSearchQueryProductDaily)
        self._clear()
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        self._clear()

    def _clear(self) -> None:
        from db import CollectionJobRun, SessionLocal

        with SessionLocal() as s:
            for model in self.models:
                s.query(model).delete()
            s.query(CollectionJobRun).filter(CollectionJobRun.job_id.like("m3test_%")).delete(synchronize_session=False)
            s.commit()

    def _upload(self, rows, *, basis: str, date_from: str, date_to: str, source: str = "smartstore_query_cdp"):
        res = self.client.post(
            f"/purchase/keywords/query/upload?source={source}&expected_basis={basis}&expected_date_from={date_from}&expected_date_to={date_to}",
            files={"file": ("query_test.xlsx", _xlsx(rows), XLSX_MIME)},
        )
        self.assertEqual(res.status_code, 200, msg=res.text)
        return res.json()

    def _add_path_no_visit_day(self, day: date) -> None:
        from db import NaverSmartstoreSearchQueryDaily, SessionLocal

        with SessionLocal() as s:
            s.add(
                NaverSmartstoreSearchQueryDaily(
                    date=day,
                    row_type="DAILY_TOTAL",
                    path_level1="전체",
                    search_keyword="전체",
                    source="smartstore_query_cdp",
                    visit_count=0,
                    payment_count=0,
                    sales_amount_gross=0,
                )
            )
            s.commit()

    def _queue(self, date_from: date, date_to: date) -> tuple[dict, list]:
        import main
        from unittest import mock

        created: list = []

        def fake_create(payload):
            created.append(payload)
            return {"job_id": "pmc_m3test", "status": "QUEUED"}

        with mock.patch.object(main, "create_page_metrics_collector_job", side_effect=fake_create):
            out = main._collection_execute_task(
                "purchase_keywords", main.CollectionRunPayload(date_from=date_from, date_to=date_to), run_mode="manual"
            )
        return out, created

    def test_job_requests_only_missing_bases_per_date(self) -> None:
        # 11-09: 두 기준 완료, 11-10: 경로만 누락, 11-11: 두 기준 누락, 11-12: 채널상품만 누락(경로는 정상 무실적)
        self._upload(SAMPLE_ROWS, basis="path", date_from="2026-11-09", date_to="2026-11-09")
        self._upload(PRODUCT_ROWS, basis="product", date_from="2026-11-09", date_to="2026-11-10")
        self._add_path_no_visit_day(date(2026, 11, 12))

        out, created = self._queue(date(2026, 11, 9), date(2026, 11, 12))
        self.assertTrue(out["queued"], msg=out)
        self.assertEqual(
            out["bases_by_date"],
            {"2026-11-10": ["path"], "2026-11-11": ["path", "product"], "2026-11-12": ["product"]},
        )
        self.assertEqual(out["basis_day_counts"], {"path": 2, "product": 2})
        self.assertEqual(len(created), 1)
        urls = created[0].urls
        # 기준마다 이어진 부족 날짜를 한 기간으로 받는다: 경로 11-10~11-11, 채널상품 11-11~11-12
        self.assertEqual(len(urls), 2)
        self.assertTrue(urls[0].endswith("analyticsQueryDateFrom=2026-11-10&analyticsQueryDateTo=2026-11-11&analyticsQueryBases=path"))
        self.assertTrue(urls[1].endswith("analyticsQueryDateFrom=2026-11-11&analyticsQueryDateTo=2026-11-12&analyticsQueryBases=product"))
        self.assertEqual(
            out["query_ranges"],
            [
                {"date_from": "2026-11-10", "date_to": "2026-11-11", "bases": ["path"]},
                {"date_from": "2026-11-11", "date_to": "2026-11-12", "bases": ["product"]},
            ],
        )
        self.assertEqual(created[0].params, {"bases_by_date": out["bases_by_date"], "query_ranges": out["query_ranges"]})

    def test_query_ranges_split_at_60_days_and_saved_dates(self) -> None:
        import main

        start = date(2026, 8, 1)
        days = [start + timedelta(days=i) for i in range(130)]
        saved_gap = start + timedelta(days=100)
        missing = {d: ["path", "product"] for d in days if d != saved_gap}
        missing[start + timedelta(days=129)] = ["product"]
        ranges = main._purchase_keywords_query_ranges(missing)
        self.assertEqual(
            [(a.isoformat(), b.isoformat(), bases) for a, b, bases in ranges],
            [
                ("2026-08-01", "2026-09-29", ["path", "product"]),
                ("2026-09-30", "2026-11-08", ["path", "product"]),
                ("2026-11-10", "2026-12-07", ["path"]),
                ("2026-11-10", "2026-12-08", ["product"]),
            ],
        )
        for a, b, _ in ranges:
            self.assertLessEqual((b - a).days + 1, main.PURCHASE_SEARCH_QUERY_MAX_RANGE_DAYS)

    def test_basis_results_count_every_date_of_a_range(self) -> None:
        import main

        item = main.PageMetricsCollectorResultItem
        results = [
            item(url="u1", ok=True, metrics={"date_from": "2026-11-01", "date_to": "2026-11-03", "basis": "path", "upload_response": {"inserted_total": 9}}),
            item(url="u2", ok=False, error="excel_download_not_started", metrics={"date_from": "2026-11-01", "date_to": "2026-11-02", "basis": "product"}),
        ]
        out = main._purchase_query_basis_results(results)
        self.assertEqual(out["path"]["succeeded_dates"], ["2026-11-01", "2026-11-02", "2026-11-03"])
        self.assertEqual(out["product"]["failed_dates"], ["2026-11-01", "2026-11-02"])

    def test_all_complete_queues_nothing(self) -> None:
        self._upload(SAMPLE_ROWS, basis="path", date_from="2026-11-09", date_to="2026-11-09")
        self._upload(PRODUCT_ROWS, basis="product", date_from="2026-11-09", date_to="2026-11-10")
        out, created = self._queue(date(2026, 11, 9), date(2026, 11, 9))
        self.assertFalse(out["queued"])
        self.assertEqual(out["reason"], "no_missing_purchase_keyword_cdp_dates")
        self.assertEqual(created, [])

    def test_path_no_visit_day_is_complete_but_daily_total_with_visits_is_not(self) -> None:
        import main
        from db import NaverSmartstoreSearchQueryDaily, SessionLocal

        quiet, busy = date(2026, 11, 20), date(2026, 11, 21)
        self._add_path_no_visit_day(quiet)
        with SessionLocal() as s:
            s.add(
                NaverSmartstoreSearchQueryDaily(
                    date=busy, row_type="DAILY_TOTAL", path_level1="전체", search_keyword="전체",
                    source="smartstore_query_cdp", visit_count=5, payment_count=0, sales_amount_gross=0,
                )
            )
            s.commit()
            missing = main._collection_purchase_keyword_missing_by_table(s, quiet, busy, raise_errors=True)
        self.assertEqual(missing[self.PATH_TABLE], [busy])
        self.assertEqual(missing[self.PRODUCT_TABLE], [quiet, busy])

    def test_basis_results_keep_one_basis_failure_separate(self) -> None:
        import main

        item = main.PageMetricsCollectorResultItem
        results = [
            item(url="u1", ok=False, error="analysis_basis_not_found", metrics={"date_from": "2026-11-10", "basis": "path", "error": "analysis_basis_not_found"}),
            item(url="u1", ok=True, metrics={"date_from": "2026-11-10", "basis": "product", "upload_response": {"inserted_total": 5}}),
            item(url="u2", ok=True, metrics={"date_from": "2026-11-11", "basis": "path", "upload_response": {"inserted_total": 7}}),
            item(url="u2", ok=False, error="excel_download_not_started", metrics={"date_from": "2026-11-11", "basis": "product"}),
        ]
        out = main._purchase_query_basis_results(results)
        self.assertEqual(out["path"]["succeeded_dates"], ["2026-11-11"])
        self.assertEqual(out["path"]["failed_dates"], ["2026-11-10"])
        self.assertEqual(out["path"]["saved_rows"], 7)
        self.assertEqual(out["product"]["succeeded_dates"], ["2026-11-10"])
        self.assertEqual(out["product"]["failed_dates"], ["2026-11-11"])
        self.assertEqual(out["product"]["saved_rows"], 5)

    def test_auto_retry_targets_basis_failure_but_not_common_human_action(self) -> None:
        import main

        def detail(errors: list[str]) -> dict:
            return {
                "basis_results": {
                    "path": {"succeeded_dates": ["2026-11-11"], "failed_dates": [], "errors": []},
                    "product": {"succeeded_dates": [], "failed_dates": ["2026-11-11"], "errors": errors},
                }
            }

        kind, reason = main._collection_auto_retry_classify("purchase_keywords", "PARTIAL", "failed=1", detail(["excel_download_not_started"]))
        self.assertEqual((kind, reason), ("purchase_query_basis_incomplete", "purchase_query_basis_incomplete"))
        kind, _ = main._collection_auto_retry_classify("purchase_keywords", "FAILED", "failed=1", detail(["excel_download_not_started"]))
        self.assertEqual(kind, "purchase_query_basis_incomplete")
        kind, reason = main._collection_auto_retry_classify("purchase_keywords", "PARTIAL", "failed=1", detail(["captcha_required"]))
        self.assertEqual((kind, reason), (None, "human_action_required"))
        kind, reason = main._collection_auto_retry_classify("purchase_keywords", "FAILED", "login_wait_timeout", detail([]))
        self.assertEqual((kind, reason), (None, "human_action_required"))
        kind, reason = main._collection_auto_retry_classify("purchase_keywords", "FAILED", "failed=1", {})
        self.assertEqual((kind, reason), (None, "not_retryable_error"))
        self.assertEqual(main._collection_auto_retry_classify("purchase_keywords", "SUCCESS", None, {}), (None, "success"))

    def test_retry_after_partial_collects_only_the_failed_basis(self) -> None:
        # 경로는 저장, 채널상품은 실패한 날짜를 다시 실행하면 채널상품만 요청하고 저장된 경로는 건드리지 않는다.
        from db import NaverSmartstoreSearchQueryDaily, SessionLocal

        self._upload(SAMPLE_ROWS, basis="path", date_from="2026-11-09", date_to="2026-11-09")
        with SessionLocal() as s:
            before = s.query(NaverSmartstoreSearchQueryDaily).count()
        out, created = self._queue(date(2026, 11, 9), date(2026, 11, 9))
        self.assertEqual(out["bases_by_date"], {"2026-11-09": ["product"]})
        self.assertTrue(created[0].urls[0].endswith("&analyticsQueryBases=product"))
        with SessionLocal() as s:
            self.assertEqual(s.query(NaverSmartstoreSearchQueryDaily).count(), before)

    def test_recollection_replaces_same_source_and_reads_each_row_once(self) -> None:
        from db import NaverSmartstoreSearchQueryProductDaily, SessionLocal

        self._upload(PRODUCT_ROWS, basis="product", date_from="2026-11-09", date_to="2026-11-10")
        self._upload(PRODUCT_ROWS, basis="product", date_from="2026-11-09", date_to="2026-11-10")
        with SessionLocal() as s:
            self.assertEqual(s.query(NaverSmartstoreSearchQueryProductDaily).count(), 7)
        # 엑셀 업로드분은 출처별로 따로 보관되지만, 조회는 같은 날짜·상품·검색어를 한 번만 센다.
        self._upload(PRODUCT_ROWS, basis="product", date_from="2026-11-09", date_to="2026-11-10", source="smartstore_query_upload")
        rows = self.client.get("/purchase/keywords/daily?date_from=2026-11-09&date_to=2026-11-10&source=smartstore_query_product").json()
        self.assertEqual(len(rows), 5)
        self.assertEqual(sum(r["payments"] for r in rows), 6)

    def test_card_status_reports_before_window_gap_and_last_run_per_basis(self) -> None:
        import json
        from datetime import datetime, timezone
        from db import CollectionJobRun, NaverSmartstoreSearchQueryProductDaily, SessionLocal
        import main

        from datetime import timedelta

        start = main.PURCHASE_SEARCH_QUERY_COLLECTION_START_DATE
        early = start - timedelta(days=10)
        with SessionLocal() as s:
            s.add(
                NaverSmartstoreSearchQueryProductDaily(
                    store_id="default", date=early, row_type="DAILY_TOTAL", channel_product_no="", search_keyword="",
                    source="smartstore_query_upload", visit_count=0, payment_count=0, sales_amount_gross=0,
                )
            )
            older = {"path": {"succeeded_dates": ["2026-11-09"], "failed_dates": [], "saved_rows": 3}, "product": {"succeeded_dates": ["2026-11-09"], "failed_dates": [], "saved_rows": 4}}
            newer = {"path": {"succeeded_dates": ["2026-11-10"], "failed_dates": [], "saved_rows": 9}, "product": {"succeeded_dates": [], "failed_dates": [], "saved_rows": 0}}
            for job_id, results, finished in (
                ("m3test_old", older, datetime(2026, 11, 11, 1, 0, tzinfo=timezone.utc)),
                ("m3test_new", newer, datetime(2026, 11, 12, 1, 0, tzinfo=timezone.utc)),
            ):
                s.add(
                    CollectionJobRun(
                        job_id=job_id, task_id="purchase_keywords", run_mode="schedule", source_type="collector",
                        status="SUCCESS", detail_json=json.dumps({"basis_results": results}), finished_at=finished,
                    )
                )
            s.commit()

        tasks = self.client.get("/collection/tasks?include_pending=false&include_coverage=false").json()["tasks"]
        by_table = {b["table"]: b for b in next(t for t in tasks if t["task_id"] == "purchase_keywords")["purchase_query_basis"]}
        total = (start - early).days
        self.assertEqual(by_table[self.PATH_TABLE]["basis"], "path")
        self.assertEqual(by_table[self.PATH_TABLE]["before_window"]["missing_days"], total)
        self.assertEqual(by_table[self.PRODUCT_TABLE]["before_window"]["missing_days"], total - 1)
        # 최근 작업이 경로만 받았어도 채널상품의 마지막 기록은 그 이전 작업에서 찾는다.
        self.assertEqual(by_table[self.PATH_TABLE]["last_run"]["job_id"], "m3test_new")
        self.assertEqual(by_table[self.PATH_TABLE]["last_run"]["saved_rows"], 9)
        self.assertEqual(by_table[self.PRODUCT_TABLE]["last_run"]["job_id"], "m3test_old")
        self.assertEqual(by_table[self.PRODUCT_TABLE]["last_run"]["saved_rows"], 4)


if __name__ == "__main__":
    unittest.main()
