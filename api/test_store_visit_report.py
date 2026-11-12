import io
import os
import time
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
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
            '<sheets><sheet name="VISIT" sheetId="1" r:id="rId1"/></sheets></workbook>',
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


HEADER = ["날짜", "경로(1단계)", "경로(2단계)", "경로(3단계)", "방문수", "상품결제건수", "구매전환율", "판매금액(총)", "상품결제단가"]
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# 2일치. 일별 전체 = 경로 합, 기간 전체 = 일별 전체 합. 방문 1 / 결제 2 / 전환율 200% 행 포함.
CONSISTENT = [
    HEADER,
    ["2026-07-01~2026-07-02", "전체", "전체", "전체", 31, 5, 16.1, "5.5E3", 1100],
    ["2026-07-01", "전체", "전체", "전체", 11, 3, 27.3, 3000, 1000],
    ["2026-07-01", "네이버 광고", "검색 광고", "파워링크", 10, 1, 10, 1000, 1000],
    ["2026-07-01", "네이버 서비스", "네이버 페이", "-", 1, 2, 200, 2000, 1000],
    ["2026-07-02", "전체", "전체", "전체", 20, 2, 10, 2500, 1250],
    ["2026-07-02", "직유입", "-", "-", 20, 2, 10, 2500, 1250],
]


def _sample_path() -> Path | None:
    raw = str(os.getenv("STORE_VISIT_SAMPLE_XLSX") or "").strip()
    if not raw:
        return None
    p = Path(raw)
    return p if p.exists() else None


class StoreVisitParseTest(unittest.TestCase):
    def test_splits_period_daily_total_and_path_detail(self) -> None:
        from store_visit_report import parse_store_visit_xlsx

        parsed = parse_store_visit_xlsx(_xlsx(CONSISTENT))
        self.assertEqual(parsed["errors"], [])
        self.assertEqual(parsed["counts"], {"period_total": 1, "daily_total": 2, "path_detail": 3, "data_rows": 6})
        self.assertEqual(parsed["totals"]["path_detail"], parsed["totals"]["daily_total"])
        self.assertEqual(parsed["totals"]["path_detail"]["visit_count"], 31)
        pay = next(r for r in parsed["rows"] if r["path_level2"] == "네이버 페이")
        self.assertEqual((pay["visit_count"], pay["payment_count"], pay["conversion_rate"]), (1, 2, 200))
        self.assertEqual(pay["row_type"], "PATH_DETAIL")

    def test_rejects_detail_sum_mismatch_and_duplicates(self) -> None:
        from store_visit_report import parse_store_visit_xlsx

        broken = [list(r) for r in CONSISTENT]
        broken[3][4] = 9
        parsed = parse_store_visit_xlsx(_xlsx(broken))
        self.assertTrue(any("경로 합계와 일별 전체가 다릅니다" in e for e in parsed["errors"]))

        dup = [list(r) for r in CONSISTENT] + [["2026-07-02", "직유입", "-", "-", 0, 0, 0, 0, 0]]
        self.assertTrue(any("중복" in e for e in parse_store_visit_xlsx(_xlsx(dup))["errors"]))

        no_total = [r for r in CONSISTENT if not (r[0] == "2026-07-02" and r[1] == "전체")]
        self.assertTrue(any("일별 전체 합계 행이 없습니다" in e for e in parse_store_visit_xlsx(_xlsx(no_total))["errors"]))

        period_off = [list(r) for r in CONSISTENT]
        period_off[1][4] = 30
        self.assertTrue(any("기간 전체" in e for e in parse_store_visit_xlsx(_xlsx(period_off))["errors"]))

    def test_expected_range_check(self) -> None:
        from store_visit_report import check_visit_expected_range, parse_store_visit_xlsx

        parsed = parse_store_visit_xlsx(_xlsx(CONSISTENT))
        self.assertEqual(check_visit_expected_range(parsed, date(2026, 7, 1), date(2026, 7, 2)), {"errors": [], "missing_dates": []})
        wider = check_visit_expected_range(parsed, date(2026, 7, 1), date(2026, 7, 3))
        self.assertTrue(any("요청 기간과 다릅니다" in e for e in wider["errors"]))
        self.assertEqual(wider["missing_dates"], ["2026-07-03"])
        narrower = check_visit_expected_range(parsed, date(2026, 7, 2), date(2026, 7, 2))
        self.assertTrue(any("기간 밖 날짜" in e for e in narrower["errors"]))
        no_period = parse_store_visit_xlsx(_xlsx([r for r in CONSISTENT if "~" not in str(r[0])]))
        self.assertTrue(check_visit_expected_range(no_period, date(2026, 7, 1), date(2026, 7, 2))["errors"])

    def test_single_day_file_without_period_row_is_accepted(self) -> None:
        from store_visit_report import check_visit_expected_range, parse_store_visit_xlsx

        one_day = [HEADER] + [r for r in CONSISTENT[1:] if r[0] == "2026-07-02"]
        parsed = parse_store_visit_xlsx(_xlsx(one_day))
        self.assertEqual(parsed["errors"], [])
        self.assertIsNone(parsed["period_total"])
        self.assertEqual(check_visit_expected_range(parsed, date(2026, 7, 2), date(2026, 7, 2)), {"errors": [], "missing_dates": []})
        self.assertTrue(any("기간 밖 날짜" in e for e in check_visit_expected_range(parsed, date(2026, 7, 1), date(2026, 7, 1))["errors"]))
        self.assertTrue(any("기간 전체 합계 행이 없어" in e for e in check_visit_expected_range(parsed, date(2026, 7, 1), date(2026, 7, 2))["errors"]))
        no_total = parse_store_visit_xlsx(_xlsx([HEADER, ["2026-07-02", "직유입", "-", "-", 20, 2, 10, 2500, 1250]]), query_basis="customer")
        self.assertTrue(any("기간 전체 합계 행이 없어" in e for e in check_visit_expected_range(no_total, date(2026, 7, 2), date(2026, 7, 2))["errors"]))

    def test_customer_basis_skips_sum_checks(self) -> None:
        from store_visit_report import parse_store_visit_xlsx

        broken = [list(r) for r in CONSISTENT]
        broken[3][4] = 9
        self.assertEqual(parse_store_visit_xlsx(_xlsx(broken), query_basis="customer")["errors"], [])

    def test_previous_period_and_gap_ranges(self) -> None:
        from store_visit_report import missing_visit_dates, previous_visit_period, visit_gap_ranges

        self.assertEqual(previous_visit_period(date(2026, 9, 24), date(2026, 10, 23)), (date(2026, 8, 25), date(2026, 9, 23)))
        self.assertEqual(previous_visit_period(date(2026, 1, 1), date(2026, 1, 7)), (date(2025, 12, 25), date(2025, 12, 31)))
        self.assertEqual(previous_visit_period(date(2026, 3, 1), date(2026, 3, 1)), (date(2026, 2, 28), date(2026, 2, 28)))
        present = {date(2026, 7, 2), date(2026, 7, 5)}
        missing = missing_visit_dates(present, date(2026, 7, 1), date(2026, 7, 6))
        self.assertEqual([d.day for d in missing], [1, 3, 4, 6])
        self.assertEqual(
            visit_gap_ranges(missing),
            [(date(2026, 7, 1), date(2026, 7, 1)), (date(2026, 7, 3), date(2026, 7, 4)), (date(2026, 7, 6), date(2026, 7, 6))],
        )
        long_gap = missing_visit_dates(set(), date(2026, 1, 1), date(2026, 3, 31))
        self.assertEqual(len(visit_gap_ranges(long_gap)), 2)

    def test_60_day_chunks_have_no_gap_or_overlap(self) -> None:
        from store_visit_report import chunk_visit_ranges, store_visit_cdp_url

        start = date(2026, 1, 1)
        for span in (1, 59, 60, 61, 119, 120, 121, 365):
            end = start + timedelta(days=span - 1)
            ranges = chunk_visit_ranges(start, end)
            self.assertEqual(ranges[0][0], start)
            self.assertEqual(ranges[-1][1], end)
            for (a0, a1), (b0, _b1) in zip(ranges, ranges[1:]):
                self.assertEqual(b0, a1 + timedelta(days=1))
            self.assertTrue(all((r1 - r0).days + 1 <= 60 for r0, r1 in ranges))
            self.assertEqual(sum((r1 - r0).days + 1 for r0, r1 in ranges), span)
        url = store_visit_cdp_url(date(2026, 7, 1), date(2026, 8, 29))
        self.assertIn("store-analytics/visit", url)
        self.assertIn("analyticsVisitDateFrom=2026-07-01&analyticsVisitDateTo=2026-08-29", url)

    def test_sample_workbook_totals(self) -> None:
        from store_visit_report import parse_store_visit_xlsx

        sample = _sample_path()
        if sample is None:
            self.skipTest("STORE_VISIT_SAMPLE_XLSX not set")
        parsed = parse_store_visit_xlsx(sample.read_bytes())
        self.assertEqual(parsed["errors"], [])
        self.assertEqual(parsed["counts"], {"period_total": 1, "daily_total": 30, "path_detail": 548, "data_rows": 579})
        detail = parsed["totals"]["path_detail"]
        self.assertEqual(detail["visit_count"], 24384)
        self.assertEqual(detail["payment_count"], 1343)
        self.assertEqual(detail["sales_amount"], 46050100)
        self.assertEqual(parsed["totals"]["daily_total"], detail)
        over_100 = [r for r in parsed["rows"] if (r["conversion_rate"] or 0) > 100]
        self.assertTrue(any(r["visit_count"] == 1 and r["payment_count"] == 2 and r["conversion_rate"] == 200 for r in over_100))


class StoreVisitUploadApiTest(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient

        from db import NaverSmartstoreVisitPathDaily, SessionLocal
        import main

        with SessionLocal() as s:
            s.query(NaverSmartstoreVisitPathDaily).delete()
            s.commit()
        # Visit-path jobs are only created once a worker presenting an approved release has been seen.
        with main.COLLECTOR_AGENT_RELEASES_LOCK:
            main.COLLECTOR_AGENT_RELEASES_SEEN.clear()
            main.COLLECTOR_AGENT_RELEASES_SEEN["settings-data-collection"] = {
                "release": ("2026.11.12-purchase-query-path-basis", "20261112-1810"),
                "seen_at": time.time(),
            }
        self.client = TestClient(main.app)

    def _upload(self, rows: list[list[object]], name: str = "visit.xlsx", query: str = "?source=smartstore_cdp"):
        return self.client.post(f"/store-visit/path/upload{query}", files={"file": (name, _xlsx(rows), XLSX_MIME)})

    def _list(self, row_type: str = "PATH_DETAIL") -> dict:
        res = self.client.get(f"/store-visit/path/daily?date_from=2026-07-01&date_to=2026-07-02&row_type={row_type}")
        self.assertEqual(res.status_code, 200, msg=res.text)
        return res.json()

    def test_upload_stores_row_types_separately_and_list_never_doubles(self) -> None:
        res = self._upload(CONSISTENT, name="visit_20260701-20260702.xlsx")
        self.assertEqual(res.status_code, 200, msg=res.text)
        body = res.json()
        self.assertEqual(body["inserted_by_date"], {"2026-07-01": 2, "2026-07-02": 1})
        self.assertEqual(body["counts"]["daily_total"], 2)
        self.assertEqual(len(body["file_sha256"]), 64)

        detail = self._list()
        self.assertEqual(detail["total"], 3)
        self.assertTrue(all(r["row_type"] == "PATH_DETAIL" for r in detail["rows"]))
        self.assertEqual(sum(r["visit_count"] for r in detail["rows"]), 31)
        self.assertEqual(detail["rows"][0]["source_file"], "visit_20260701-20260702.xlsx")
        self.assertEqual(detail["rows"][0]["source_file_sha256"], body["file_sha256"])
        pay = next(r for r in detail["rows"] if r["path_level2"] == "네이버 페이")
        self.assertEqual(pay["conversion_rate"], 200.0)

        totals = self._list("DAILY_TOTAL")
        self.assertEqual(totals["total"], 2)
        self.assertEqual(sum(r["visit_count"] for r in totals["rows"]), 31)

    def test_rerun_same_file_does_not_duplicate(self) -> None:
        self.assertEqual(self._upload(CONSISTENT).status_code, 200)
        self.assertEqual(self._upload(CONSISTENT).status_code, 200)
        detail = self._list()
        self.assertEqual(detail["total"], 3)
        self.assertEqual(sum(r["visit_count"] for r in detail["rows"]), 31)

    def test_integrity_failure_keeps_existing_rows(self) -> None:
        self.assertEqual(self._upload(CONSISTENT).status_code, 200)
        broken = [list(r) for r in CONSISTENT]
        broken[3][4] = 999
        res = self._upload(broken)
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()["detail"]["error"], "store_visit_integrity_failed")
        detail = self._list()
        self.assertEqual(sum(r["visit_count"] for r in detail["rows"]), 31)

    def test_insert_failure_rolls_back_delete(self) -> None:
        self.assertEqual(self._upload(CONSISTENT).status_code, 200)
        changed = [list(r) for r in CONSISTENT]
        with patch("sqlalchemy.orm.Session.bulk_insert_mappings", side_effect=RuntimeError("insert failed")):
            with self.assertRaises(RuntimeError):
                self._upload(changed)
        detail = self._list()
        self.assertEqual(detail["total"], 3)
        self.assertEqual(sum(r["visit_count"] for r in detail["rows"]), 31)

    def test_expected_range_mismatch_is_rejected_and_keeps_rows(self) -> None:
        self.assertEqual(self._upload(CONSISTENT).status_code, 200)
        changed = [list(r) for r in CONSISTENT]
        changed[2][4] = 12
        changed[3][4] = 11
        changed[1][4] = 32
        res = self._upload(changed, query="?source=smartstore_cdp&expected_date_from=2026-07-02&expected_date_to=2026-07-04")
        self.assertEqual(res.status_code, 400, msg=res.text)
        self.assertEqual(res.json()["detail"]["error"], "store_visit_range_mismatch")
        self.assertEqual(sum(r["visit_count"] for r in self._list()["rows"]), 31)

        ok = self._upload(CONSISTENT, query="?source=smartstore_cdp&expected_date_from=2026-07-01&expected_date_to=2026-07-02")
        self.assertEqual(ok.status_code, 200, msg=ok.text)

        half = self._upload(CONSISTENT, query="?source=smartstore_cdp&expected_date_from=2026-07-01")
        self.assertEqual(half.status_code, 400)

    def test_single_day_cdp_file_without_period_row_is_saved(self) -> None:
        one_day = [HEADER] + [r for r in CONSISTENT[1:] if r[0] == "2026-07-02"]
        res = self._upload(one_day, name="visit_20260702-20260702.xlsx", query="?source=smartstore_cdp&expected_date_from=2026-07-02&expected_date_to=2026-07-02")
        self.assertEqual(res.status_code, 200, msg=res.text)
        self.assertEqual(res.json()["inserted_by_date"], {"2026-07-02": 1})
        self.assertEqual(sum(r["visit_count"] for r in self._list()["rows"]), 20)

    def test_upload_rejects_file_without_visit_header(self) -> None:
        res = self._upload([["상품ID", "키워드"], ["1", "헤나"]], name="purchase.xlsx")
        self.assertEqual(res.status_code, 400)

    def test_sample_workbook_upload_matches_reference_totals(self) -> None:
        sample = _sample_path()
        if sample is None:
            self.skipTest("STORE_VISIT_SAMPLE_XLSX not set")
        res = self.client.post(
            "/store-visit/path/upload?source=smartstore_cdp",
            files={"file": (sample.name, sample.read_bytes(), XLSX_MIME)},
        )
        self.assertEqual(res.status_code, 200, msg=res.text)
        self.assertEqual(res.json()["inserted_total"], 548)
        listed = self.client.get("/store-visit/path/daily?date_from=2025-06-30&date_to=2025-07-29").json()
        self.assertEqual(listed["total"], 548)
        self.assertEqual(sum(r["visit_count"] for r in listed["rows"]), 24384)
        self.assertEqual(sum(r["payment_count"] for r in listed["rows"]), 1343)
        self.assertEqual(sum(r["sales_amount"] for r in listed["rows"]), 46050100)

    def test_collection_task_queues_60_day_chunks(self) -> None:
        import main

        self.assertEqual(main._page_metrics_task_id_for_mode("store_visit_path_cdp"), "store_visit_path")
        self.assertEqual(main.COLLECTION_TASK_REGISTRY["store_visit_path"]["default_schedule_time"], "10:30")
        out = main._collection_execute_task(
            "store_visit_path",
            main.CollectionRunPayload(date_from=date(2026, 7, 1), date_to=date(2026, 9, 1)),
        )
        self.assertTrue(out["queued"])
        self.assertEqual(out["chunk_count"], 2)
        urls = out["collector_job"]["urls"]
        self.assertIn("analyticsVisitDateFrom=2026-07-01&analyticsVisitDateTo=2026-08-29", urls[0])
        self.assertIn("analyticsVisitDateFrom=2026-08-30&analyticsVisitDateTo=2026-09-01", urls[1])

    def test_schedule_is_off_by_default(self) -> None:
        from db import SessionLocal
        import main

        with SessionLocal() as s:
            cfg = main._collection_task_config(s, "store_visit_path")
            self.assertFalse(cfg.schedule_enabled)
            self.assertEqual(cfg.schedule_time, "10:30")

    def test_analysis_splits_row_types_and_uses_previous_period(self) -> None:
        self.assertEqual(self._upload(CONSISTENT).status_code, 200)
        res = self.client.get("/store-visit/path/analysis?date_from=2026-07-02&date_to=2026-07-03")
        self.assertEqual(res.status_code, 200, msg=res.text)
        body = res.json()
        cur, cmp_ = body["current"], body["compare"]
        self.assertEqual((cmp_["date_from"], cmp_["date_to"]), ("2026-06-30", "2026-07-01"))
        self.assertEqual(cur["status"], "partial")
        self.assertEqual(cur["missing_dates"], ["2026-07-03"])
        self.assertEqual(cur["collected_days"], 1)
        self.assertEqual(sum(r["visit_count"] for r in cur["rows"]), 20)
        self.assertEqual(sum(r["visit_count"] for r in cur["daily_totals"]), 20)
        self.assertEqual(sum(r["visit_count"] for r in cmp_["rows"]), 11)
        self.assertEqual(cmp_["missing_dates"], ["2026-06-30"])
        self.assertEqual(body["data_bounds"]["max_date"], "2026-07-02")
        self.assertFalse(body["collection"]["schedule_enabled"])
        self.assertIsNone(body["collection"]["next_run_at"])

        default = self.client.get("/store-visit/path/analysis").json()
        self.assertEqual((default["current"]["date_from"], default["current"]["date_to"]), ("2026-06-03", "2026-07-02"))
        self.assertEqual((default["compare"]["date_from"], default["compare"]["date_to"]), ("2026-05-04", "2026-06-02"))

        empty = self.client.get("/store-visit/path/analysis?date_from=2026-05-01&date_to=2026-05-03").json()
        self.assertEqual(empty["current"]["status"], "empty")
        self.assertEqual(empty["current"]["rows"], [])

        too_long = self.client.get("/store-visit/path/analysis?date_from=2025-01-01&date_to=2026-07-02")
        self.assertEqual(too_long.status_code, 400)

    def _run_through_scheduler_path(self, payload, run_mode: str) -> dict:
        from db import CollectionJobRun, SessionLocal
        import main

        with SessionLocal() as s:
            s.query(CollectionJobRun).filter(CollectionJobRun.task_id == "store_visit_path").delete()
            cfg = main._collection_task_config(s, "store_visit_path")
            cfg.enabled = True
            s.commit()
        return main._collection_run_task("store_visit_path", payload, run_mode=run_mode)

    def test_scheduler_path_keeps_the_7_day_window_when_older_data_exists(self) -> None:
        # 기존 데이터(07-01~02) 이후 긴 공백이 있어도 예약은 최근 7일 누락분만, 재시도는 60일 누락분만 받는다.
        import main

        self.assertEqual(self._upload(CONSISTENT).status_code, 200)
        with patch.object(main, "_today_kst", return_value=date(2026, 7, 20)):
            sched = self._run_through_scheduler_path(main.CollectionRunPayload(mode="schedule"), "schedule")["result"]
            self.assertTrue(sched["gap_fill"])
            self.assertEqual((sched["date_from"], sched["date_to"]), ("2026-07-13", "2026-07-19"))
            self.assertEqual(sched["chunk_ranges"], [["2026-07-13", "2026-07-19"]])
            self.assertEqual(sched["scan_window"]["lookback_days"], 7)

            retry = self._run_through_scheduler_path(main.CollectionRunPayload(mode="retry_incomplete", retry_incomplete=True), "retry_incomplete")["result"]
            self.assertTrue(retry["gap_fill"])
            self.assertEqual(retry["chunk_ranges"], [["2026-05-21", "2026-06-30"], ["2026-07-03", "2026-07-19"]])
            self.assertNotIn("2026-07-01", retry["missing_dates"])
            self.assertNotIn("2026-07-02", retry["missing_dates"])

            explicit = self._run_through_scheduler_path(
                main.CollectionRunPayload(mode="manual", date_from=date(2026, 7, 1), date_to=date(2026, 7, 2)), "manual"
            )["result"]
            self.assertFalse(explicit["gap_fill"])
            self.assertEqual(explicit["chunk_ranges"], [["2026-07-01", "2026-07-02"]])

    def test_schedule_and_retry_collect_only_missing_dates(self) -> None:
        import main

        self.assertTrue(main.COLLECTION_TASK_REGISTRY["store_visit_path"]["supports_retry_incomplete"])
        self.assertEqual(self._upload(CONSISTENT).status_code, 200)
        with patch.object(main, "_today_kst", return_value=date(2026, 7, 4)):
            out = main._collection_execute_task("store_visit_path", main.CollectionRunPayload(mode="schedule"), run_mode="schedule")
            self.assertTrue(out["gap_fill"])
            self.assertEqual(out["chunk_ranges"], [["2026-06-27", "2026-06-30"], ["2026-07-03", "2026-07-03"]])
            self.assertNotIn("2026-07-01", out["missing_dates"])
            urls = out["collector_job"]["urls"]
            self.assertEqual(len(urls), 2)

            manual = main._collection_execute_task("store_visit_path", main.CollectionRunPayload(mode="manual"), run_mode="manual")
            self.assertFalse(manual["gap_fill"])
            self.assertEqual(manual["chunk_ranges"], [["2026-07-03", "2026-07-03"]])

            explicit = main._collection_execute_task(
                "store_visit_path",
                main.CollectionRunPayload(mode="retry_incomplete", retry_incomplete=True, date_from=date(2026, 7, 1), date_to=date(2026, 7, 2)),
                run_mode="manual",
            )
            self.assertFalse(explicit["gap_fill"])

            retry = main._collection_execute_task("store_visit_path", main.CollectionRunPayload(mode="retry_incomplete", retry_incomplete=True), run_mode="manual")
            self.assertTrue(retry["gap_fill"])
            self.assertEqual(retry["date_from"], "2026-05-05")
            self.assertEqual(len(retry["missing_dates"]), 58)

        full = {date(2026, 6, 27) + timedelta(days=i) for i in range(7)}
        with patch.object(main, "_today_kst", return_value=date(2026, 7, 4)), patch.object(main, "_store_visit_present_dates", return_value=full):
            skipped_with_window = main._collection_execute_task("store_visit_path", main.CollectionRunPayload(mode="schedule"), run_mode="schedule")
        self.assertEqual(skipped_with_window["scan_window"]["lookback_days"], 7)
        self.assertEqual((skipped_with_window["scan_window"]["date_from"], skipped_with_window["scan_window"]["date_to"]), ("2026-06-27", "2026-07-03"))
        with patch.object(main, "_today_kst", return_value=date(2026, 7, 4)), patch.object(main, "_store_visit_present_dates", return_value=full):
            skipped = main._collection_execute_task("store_visit_path", main.CollectionRunPayload(mode="schedule"), run_mode="schedule")
        self.assertEqual(skipped["status"], "SKIPPED")
        self.assertEqual(skipped["reason"], "store_visit_no_missing_dates")

