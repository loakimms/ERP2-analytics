import json
import os
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

os.environ.setdefault("ANALYTICS_TESTING", "1")

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from db import CollectionJobRun, NaverCommerceProductSalesDaily, SessionLocal, init_db  # noqa: E402
from main import (  # noqa: E402
    COLLECTION_TOGLE_NO_DATA_ERROR,
    TOGLE_SOURCE,
    CollectionRunPayload,
    _COLLECTION_AUTO_RETRY_ORIGIN,
    _collection_auto_retry_decide,
    _collection_auto_retry_payload,
    _collection_auto_retry_tick,
    _collection_togle_success_empty_dates,
    _togle_item_search_no_data,
)

KST = ZoneInfo("Asia/Seoul")
TASK = "sales_togle_product_stats"
DEVICE = "settings-data-collection:pc-a"
RELEASE_HEADERS = {"X-Analytics-Agent-Version": "2026.12.06-togle-no-data-recheck", "X-Analytics-Agent-Manage-No": "20261206-2300"}
TARGET = date(2026, 12, 5)


def kst(h: int, m: int = 0, d: int = 6) -> datetime:
    return datetime(2026, 12, d, h, m, tzinfo=KST)


def utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc)


def no_data_check(**over) -> dict:
    check = {"state": "no_data", "total_row": 0, "stable": True, "filter_matches": True, "empty_notice": True, "rendered_rows": 0}
    check.update(over)
    return check


def no_data_result(d: date = TARGET, **check_over) -> dict:
    return {
        "url": f"https://www.togle.io/app/orders/process/sent?&analyticsTogleDateFrom={d}&analyticsTogleDateTo={d}",
        "ok": True,
        "metrics": {
            "date_from": d.isoformat(),
            "date_to": d.isoformat(),
            "search_no_data": True,
            "search_total_row": 0,
            "search_check": no_data_check(**check_over),
            "via": "togle_sent_orders_excel_cdp",
        },
    }


def data_result(d: date = TARGET, rows: int = 3) -> dict:
    return {
        "url": f"https://www.togle.io/app/orders/process/sent?&analyticsTogleDateFrom={d}&analyticsTogleDateTo={d}",
        "ok": True,
        "metrics": {
            "date_from": d.isoformat(),
            "date_to": d.isoformat(),
            "download_file": "togle.xlsx",
            "upload_response": {"inserted_by_date": {d.isoformat(): rows}},
            "search_check": {"state": "has_data", "total_row": rows},
            "via": "togle_sent_orders_excel_cdp",
        },
    }


class TogleNoDataSignalTest(unittest.TestCase):
    def test_only_fully_evidenced_zero_counts_as_no_data(self) -> None:
        self.assertTrue(_togle_item_search_no_data(no_data_result()["metrics"]))
        for over in ({"empty_notice": False}, {"filter_matches": False}, {"state": "unconfirmed"}, {"total_row": 2}):
            with self.subTest(over=over):
                self.assertFalse(_togle_item_search_no_data(no_data_result(**over)["metrics"]))
        m = no_data_result()["metrics"]
        m["search_total_row"] = None
        self.assertFalse(_togle_item_search_no_data(m))
        self.assertFalse(_togle_item_search_no_data({**no_data_result()["metrics"], "search_no_data": False}))
        self.assertFalse(_togle_item_search_no_data(data_result()["metrics"]))


class TogleNoDataScheduleTest(unittest.TestCase):
    class Job:
        def __init__(self, run_mode: str = "schedule", started: datetime | None = None):
            self.job_id = f"fake-{uuid.uuid4()}"
            self.task_id = TASK
            self.run_mode = run_mode
            self.started_at = utc(started or kst(11, 30)).replace(tzinfo=None)
            self.target_date = TARGET
            self.date_from = TARGET
            self.date_to = TARGET
            self.error = COLLECTION_TOGLE_NO_DATA_ERROR

    def decide(self, now: datetime, attempt: int = 0, run_mode: str = "schedule"):
        origin = {"root_job_id": "root", "root_date": "2026-12-06", "attempt": attempt} if attempt else None
        return _collection_auto_retry_decide(self.Job(run_mode), "SKIPPED", COLLECTION_TOGLE_NO_DATA_ERROR, {}, origin, now_utc=utc(now))

    def test_hourly_rechecks_then_final_check_right_before_deadline(self) -> None:
        expected = [(0, kst(11, 31), kst(12, 31)), (1, kst(12, 32), kst(13, 32)), (3, kst(14, 33), kst(15, 33)), (4, kst(15, 34), kst(17, 50))]
        for attempt, now, next_at in expected:
            with self.subTest(attempt=attempt):
                rec, status, error = self.decide(now, attempt)
                self.assertEqual((status, error), ("SKIPPED", COLLECTION_TOGLE_NO_DATA_ERROR))
                self.assertEqual((rec["state"], rec["kind"]), ("SCHEDULED", "togle_no_data"))
                self.assertEqual(datetime.fromisoformat(rec["next_retry_at"]), utc(next_at))
        self.assertTrue(self.decide(kst(15, 34), 4)[0]["final_check"])

    def test_late_check_moves_next_recheck_to_final_slot(self) -> None:
        rec, _, _ = self.decide(kst(17, 0), 1)
        self.assertEqual((rec["state"], datetime.fromisoformat(rec["next_retry_at"])), ("SCHEDULED", utc(kst(17, 50))))
        self.assertTrue(rec["final_check"])

    def test_no_time_left_ends_chain(self) -> None:
        rec, status, _ = self.decide(kst(17, 47), 2)
        self.assertEqual(rec["state"], "EXHAUSTED_DEADLINE")
        self.assertEqual(status, "SKIPPED")

    def test_max_attempts_is_never_exceeded(self) -> None:
        rec, _, _ = self.decide(kst(17, 52), 5)
        self.assertEqual(rec["state"], "EXHAUSTED_MAX_ATTEMPTS")
        self.assertNotIn("next_retry_at", rec)

    def test_recheck_targets_the_same_dates(self) -> None:
        payload = _collection_auto_retry_payload(self.Job())
        self.assertEqual((payload.mode, payload.date_from, payload.date_to), ("auto_retry", TARGET, TARGET))

    def test_other_togle_errors_keep_block_h_policy(self) -> None:
        rec, _, _ = _collection_auto_retry_decide(self.Job(), "FAILED", "togle_sent_shop_dialog_not_found", {}, None, now_utc=utc(kst(11, 31)))
        self.assertEqual((rec["state"], rec["reason"]), ("NOT_RETRYABLE", "investigation_required"))
        rec2, _, _ = _collection_auto_retry_decide(self.Job(), "FAILED", "togle_login_retry_exhausted", {}, None, now_utc=utc(kst(11, 31)))
        self.assertEqual((rec2["state"], rec2["reason"]), ("NOT_RETRYABLE", "human_action_required"))


class TogleNoDataEndToEndTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        self.client = TestClient(main.app)
        with main.PAGE_METRICS_COLLECTOR_JOB_LOCK:
            main.PAGE_METRICS_COLLECTOR_JOBS.clear()
        with main.COLLECTOR_AGENT_RELEASES_LOCK:
            main.COLLECTOR_AGENT_RELEASES_SEEN.clear()
        with SessionLocal() as db:
            db.query(CollectionJobRun).filter(CollectionJobRun.task_id == TASK).delete(synchronize_session=False)
            db.query(NaverCommerceProductSalesDaily).filter(NaverCommerceProductSalesDaily.source == TOGLE_SOURCE).delete(synchronize_session=False)
            cfg = main._collection_task_config(db, TASK)
            cfg.enabled = True
            db.add(cfg)
            db.commit()

    def poll(self) -> dict:
        res = self.client.get(f"/search-rank/page-metrics/local-collector/jobs/next?device_id={DEVICE}", headers=RELEASE_HEADERS)
        self.assertEqual(res.status_code, 200, msg=res.text)
        return res.json()

    def run_once(self, results: list[dict], *, now: datetime, run_mode: str = "schedule", origin: dict | None = None, d0: date = TARGET, d1: date = TARGET) -> CollectionJobRun:
        self.poll()
        token = _COLLECTION_AUTO_RETRY_ORIGIN.set(origin) if origin else None
        try:
            out = main._collection_run_task(TASK, CollectionRunPayload(date_from=d0, date_to=d1, collector_device_id=DEVICE, mode=run_mode), run_mode=run_mode)
        finally:
            if token is not None:
                _COLLECTION_AUTO_RETRY_ORIGIN.reset(token)
        self.assertTrue(out.get("ok"), msg=out)
        claimed = self.poll()
        self.assertEqual(claimed.get("mode"), "sales_togle_product_stats_cdp")
        with mock.patch.object(main, "_collection_auto_retry_now", return_value=utc(now)):
            res = self.client.post(
                f"/search-rank/page-metrics/local-collector/jobs/{claimed['job_id']}/results", headers=RELEASE_HEADERS, json={"results": results}
            )
        self.assertEqual(res.status_code, 200, msg=res.text)
        with SessionLocal() as db:
            return db.query(CollectionJobRun).filter(CollectionJobRun.job_id == out["job"]["job_id"]).one()

    def detail(self, row: CollectionJobRun) -> dict:
        return json.loads(row.detail_json)

    def test_first_zero_result_waits_and_schedules_recheck(self) -> None:
        row = self.run_once([no_data_result()], now=kst(11, 32))
        self.assertEqual((row.status, row.error, row.rows_written), ("SKIPPED", COLLECTION_TOGLE_NO_DATA_ERROR, 0))
        d = self.detail(row)
        self.assertEqual((d["auto_retry"]["state"], d["auto_retry"]["kind"]), ("SCHEDULED", "togle_no_data"))
        self.assertEqual(d["db_persistence"]["verification_reason"], "togle_search_no_data")
        self.assertEqual(d["togle_search_no_data"]["dates"], [TARGET.isoformat()])
        with SessionLocal() as db:
            empty = _collection_togle_success_empty_dates(db, TARGET, TARGET)
        self.assertNotIn(TARGET.isoformat(), empty["confirmed_empty_dates"])

    def test_final_zero_check_confirms_no_data(self) -> None:
        origin = {"root_job_id": "root", "root_date": "2026-12-06", "parent_job_id": "p", "attempt": 5}
        row = self.run_once([no_data_result()], now=kst(17, 52), run_mode="auto_retry", origin=origin)
        self.assertEqual((row.status, row.error, row.rows_written), ("SUCCESS", None, 0))
        d = self.detail(row)
        self.assertEqual(d["auto_retry"]["state"], "EXHAUSTED_MAX_ATTEMPTS")
        self.assertTrue(d["auto_retry"]["final_confirmed"])
        self.assertEqual(d["db_persistence"]["verification_reason"], "togle_search_no_data_confirmed")
        self.assertTrue(d["db_persistence"]["completion_verified"])
        with SessionLocal() as db:
            empty = _collection_togle_success_empty_dates(db, TARGET, TARGET)
        self.assertIn(TARGET.isoformat(), empty["confirmed_empty_dates"])

    def test_data_found_on_recheck_is_saved_normally(self) -> None:
        origin = {"root_job_id": "root", "root_date": "2026-12-06", "parent_job_id": "p", "attempt": 2}
        row = self.run_once([data_result(rows=4)], now=kst(13, 35), run_mode="auto_retry", origin=origin)
        self.assertEqual((row.status, row.rows_written), ("SUCCESS", 4))
        self.assertEqual(self.detail(row)["auto_retry"]["state"], "COMPLETED")

    def test_unconfirmed_zero_is_not_treated_as_no_data(self) -> None:
        row = self.run_once([no_data_result(empty_notice=False)], now=kst(11, 32))
        self.assertEqual(row.status, "FAILED")
        self.assertNotEqual(row.error, COLLECTION_TOGLE_NO_DATA_ERROR)

    def test_failed_search_keeps_existing_error_policy(self) -> None:
        failed = {"url": "u", "ok": False, "error": "togle_sent_shop_dialog_not_found", "metrics": {"error": "togle_sent_shop_dialog_not_found", "search_check": {"state": "has_data", "total_row": 5}}}
        row = self.run_once([failed], now=kst(11, 32))
        self.assertEqual((row.status, row.error), ("FAILED", "togle_sent_shop_dialog_not_found"))
        self.assertEqual(self.detail(row)["auto_retry"]["reason"], "investigation_required")

    def test_manual_zero_before_deadline_waits_and_after_deadline_confirms(self) -> None:
        before = self.run_once([no_data_result()], now=kst(14, 0), run_mode="manual")
        self.assertEqual((before.status, before.error), ("SKIPPED", COLLECTION_TOGLE_NO_DATA_ERROR))
        self.assertNotIn("auto_retry", self.detail(before))
        after = self.run_once([no_data_result()], now=kst(21, 30), run_mode="manual")
        self.assertEqual((after.status, after.error), ("SUCCESS", None))
        self.assertTrue(self.detail(after)["togle_search_no_data"]["final_confirmed"])

    def test_zero_result_never_deletes_existing_rows_and_records_mismatch(self) -> None:
        with SessionLocal() as db:
            db.add(NaverCommerceProductSalesDaily(date=TARGET, product_id=101, source=TOGLE_SOURCE, product_name="p", order_count=1, quantity=1, amount=1000))
            db.commit()
        row = self.run_once([no_data_result()], now=kst(11, 32))
        summary = self.detail(row)["togle_search_no_data"]
        self.assertTrue(summary["db_mismatch"])
        self.assertEqual(summary["db_rows_existing"], {TARGET.isoformat(): 1})
        with SessionLocal() as db:
            kept = db.query(NaverCommerceProductSalesDaily).filter(NaverCommerceProductSalesDaily.source == TOGLE_SOURCE, NaverCommerceProductSalesDaily.date == TARGET).count()
        self.assertEqual(kept, 1)

    def test_scheduled_recheck_dispatches_once_and_missed_final_check_is_not_confirmed(self) -> None:
        root = self.run_once([no_data_result()], now=kst(11, 32))
        calls: list = []

        def fake_run(task_id, payload, run_mode="manual", request=None):
            calls.append((payload.date_from, payload.date_to, run_mode, dict(_COLLECTION_AUTO_RETRY_ORIGIN.get() or {})))
            return {"ok": True, "skipped": True, "reason": "in_progress"}

        with mock.patch.object(main, "_collection_run_task", side_effect=fake_run):
            _collection_auto_retry_tick(kst(12, 33))
            _collection_auto_retry_tick(kst(12, 34))
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][:3], (TARGET, TARGET, "auto_retry"))
        self.assertEqual((calls[0][3]["attempt"], calls[0][3]["kind"]), (1, "togle_no_data"))
        with SessionLocal() as db:
            self.assertEqual(json.loads(db.query(CollectionJobRun).filter(CollectionJobRun.job_id == root.job_id).one().detail_json)["auto_retry"]["state"], "SCHEDULED")
        with mock.patch.object(main, "_collection_run_task", side_effect=fake_run):
            _collection_auto_retry_tick(kst(18, 5))
        with SessionLocal() as db:
            row = db.query(CollectionJobRun).filter(CollectionJobRun.job_id == root.job_id).one()
            empty = _collection_togle_success_empty_dates(db, TARGET, TARGET)
        rec = json.loads(row.detail_json)["auto_retry"]
        self.assertEqual((row.status, row.error), ("SKIPPED", COLLECTION_TOGLE_NO_DATA_ERROR))
        self.assertEqual(rec["state"], "EXHAUSTED_DEADLINE")
        self.assertTrue(rec["final_check_missed"])
        self.assertNotIn(TARGET.isoformat(), empty["confirmed_empty_dates"])


if __name__ == "__main__":
    unittest.main()
