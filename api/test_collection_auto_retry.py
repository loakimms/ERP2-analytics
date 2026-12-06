import json
import os
import unittest
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

os.environ.setdefault("ANALYTICS_TESTING", "1")

import main  # noqa: E402
from db import CollectionJobRun, SessionLocal, init_db  # noqa: E402
from main import (  # noqa: E402
    COLLECTION_AUTO_RETRY_TASKS,
    PageMetricsCollectorResultItem,
    _COLLECTION_AUTO_RETRY_ORIGIN,
    _collection_auto_retry_decide,
    _collection_auto_retry_payload,
    _collection_auto_retry_summary,
    _collection_auto_retry_tick,
    _collection_create_job,
    _collection_finish_job,
    _collection_task_config,
    _collection_wants_ad_rank_retry_incomplete,
    _collector_results_source_date_not_open,
    _finish_orchestration_from_collector,
    CollectionRunPayload,
)

KST = ZoneInfo("Asia/Seoul")


def kst(y: int, m: int, d: int, hh: int, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=KST)


def naive_utc(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def visit_not_open_item(pick_from: str = "date_disabled", pick_to: str = "date_disabled") -> PageMetricsCollectorResultItem:
    return PageMetricsCollectorResultItem(
        url="https://example.invalid/visit",
        ok=False,
        error="date_filter_required",
        metrics={
            "via": "smartstore_visit_path_excel_cdp",
            "error": "date_filter_required",
            "detail_error": "date_pick_failed",
            "stage_log": ["visit_frame_ready", f"pick_from:{pick_from}", f"pick_to:{pick_to}"],
        },
    )


def review_item(start: str, end: str, error: str = "review_date_not_applied") -> PageMetricsCollectorResultItem:
    return PageMetricsCollectorResultItem(
        url="https://example.invalid/review",
        ok=False,
        error=error,
        metrics={"error": error, "stage_log": [f"review_calendar_start:{start}", f"review_calendar_end:{end}"]},
    )


class FakeJob:
    def __init__(self, task_id: str, run_mode: str = "schedule", started: datetime | None = None, target: date | None = None):
        self.job_id = f"fake-{uuid.uuid4()}"
        self.task_id = task_id
        self.run_mode = run_mode
        self.started_at = naive_utc(started or kst(2026, 12, 6, 7, 5))
        self.target_date = target or date(2026, 12, 5)
        self.date_from = self.target_date
        self.date_to = self.target_date


class SourceDateNotOpenSignalTest(unittest.TestCase):
    def test_visit_path_disabled_dates_are_not_open(self) -> None:
        sig = _collector_results_source_date_not_open("store_visit_path", [visit_not_open_item()])
        self.assertEqual(sig, {"failed_items": 1, "not_open_items": 1, "all_failed_not_open": True})

    def test_one_disabled_one_ok_is_not_open(self) -> None:
        sig = _collector_results_source_date_not_open("purchase_keywords", [visit_not_open_item("ok", "date_disabled")])
        self.assertTrue(sig and sig["all_failed_not_open"])

    def test_real_calendar_failure_is_not_source_wait(self) -> None:
        self.assertIsNone(_collector_results_source_date_not_open("store_visit_path", [visit_not_open_item("calendar_nav_unavailable", "date_disabled")]))
        self.assertIsNone(_collector_results_source_date_not_open("store_visit_path", [visit_not_open_item("date_input_missing", "ok")]))

    def test_mixed_failures_are_not_all_not_open(self) -> None:
        other = PageMetricsCollectorResultItem(url="u", ok=False, error="search_button_not_found", metrics={"error": "search_button_not_found"})
        sig = _collector_results_source_date_not_open("store_visit_path", [visit_not_open_item(), other])
        self.assertEqual(sig, {"failed_items": 2, "not_open_items": 1, "all_failed_not_open": False})

    def test_review_calendar_disabled_signal(self) -> None:
        sig = _collector_results_source_date_not_open("reviews_collect", [review_item("ok", "date_disabled")])
        self.assertTrue(sig and sig["all_failed_not_open"])
        self.assertIsNone(_collector_results_source_date_not_open("reviews_collect", [review_item("ok", "ok")]))
        self.assertIsNone(_collector_results_source_date_not_open("reviews_collect", [review_item("ok", "date_disabled", "review_date_inputs_not_found")]))

    def test_other_tasks_never_get_source_wait(self) -> None:
        self.assertIsNone(_collector_results_source_date_not_open("sales_togle_product_stats", [visit_not_open_item()]))


class AutoRetryDecisionTest(unittest.TestCase):
    now = naive_utc(kst(2026, 12, 6, 7, 10)).replace(tzinfo=timezone.utc)

    def decide(self, job, status, error, detail=None, origin=None, now=None):
        return _collection_auto_retry_decide(job, status, error, detail or {}, origin, now_utc=now or self.now)

    def test_source_date_not_open_first_result_is_scheduled_skip(self) -> None:
        rec, status, error = self.decide(FakeJob("store_visit_path"), "SKIPPED", "source_date_not_open")
        self.assertEqual((status, error), ("SKIPPED", "source_date_not_open"))
        self.assertEqual(rec["state"], "SCHEDULED")
        self.assertEqual(rec["kind"], "source_date_not_open")
        self.assertEqual(rec["attempt"], 0)
        self.assertEqual(datetime.fromisoformat(rec["next_retry_at"]), self.now + timedelta(minutes=60))
        self.assertEqual(datetime.fromisoformat(rec["deadline_at"]), kst(2026, 12, 6, 18))

    def test_max_attempts_turns_wait_into_timeout_failure(self) -> None:
        origin = {"root_job_id": "root", "root_date": "2026-12-06", "attempt": 5}
        rec, status, error = self.decide(FakeJob("purchase_keywords", "auto_retry"), "SKIPPED", "source_date_not_open", origin=origin)
        self.assertEqual(rec["state"], "EXHAUSTED_MAX_ATTEMPTS")
        self.assertEqual((status, error), ("FAILED", "source_date_not_open_timeout"))
        self.assertEqual(rec["root_job_id"], "root")

    def test_deadline_stops_scheduling(self) -> None:
        late = kst(2026, 12, 6, 17, 30).astimezone(timezone.utc)
        rec, status, error = self.decide(FakeJob("reviews_collect"), "SKIPPED", "source_date_not_open", now=late)
        self.assertEqual(rec["state"], "EXHAUSTED_DEADLINE")
        self.assertEqual((status, error), ("FAILED", "source_date_not_open_timeout"))

    def test_ad_rank_incomplete_units_are_retryable(self) -> None:
        rec, status, _ = self.decide(FakeJob("ad_rank_diagnosis_cdp", target=date(2026, 12, 6)), "PARTIAL", "ad_rank_search_units_incomplete=383/384,failed=1,missing=0")
        self.assertEqual(status, "PARTIAL")
        self.assertEqual((rec["state"], rec["kind"]), ("SCHEDULED", "ad_rank_incomplete_units"))

    def test_server_retry_after_is_respected(self) -> None:
        rec, _, _ = self.decide(
            FakeJob("ad_rank_diagnosis_cdp"), "PARTIAL", "ad_rank_search_units_incomplete=1/2", detail={"retry_after_seconds": 7200}
        )
        self.assertEqual(rec["wait_seconds"], 7200)

    def test_human_action_errors_are_excluded(self) -> None:
        detail = {"collector_job": {"last_result": {"metrics": {"error": "captcha_detected"}}}}
        rec, _, _ = self.decide(FakeJob("ad_rank_diagnosis_cdp"), "PARTIAL", "ad_rank_search_units_incomplete=10/384", detail=detail)
        self.assertEqual((rec["state"], rec["reason"]), ("NOT_RETRYABLE", "human_action_required"))
        rec2, _, _ = self.decide(FakeJob("reviews_collect"), "FAILED", "login_required")
        self.assertEqual(rec2["state"], "NOT_RETRYABLE")
        rec3, _, _ = self.decide(FakeJob("sales_togle_product_stats"), "CANCELLED", "user_cancelled")
        self.assertEqual(rec3["state"], "NOT_RETRYABLE")

    def test_togle_only_confirmed_transient_errors(self) -> None:
        rec, _, _ = self.decide(FakeJob("sales_togle_product_stats"), "FAILED", "togle_sent_shop_dialog_not_found")
        self.assertEqual((rec["state"], rec["reason"]), ("NOT_RETRYABLE", "investigation_required"))
        rec2, _, _ = self.decide(FakeJob("sales_togle_product_stats"), "FAILED", "cdp_command_timeout:Input.dispatchMouseEvent")
        self.assertEqual((rec2["state"], rec2["kind"]), ("SCHEDULED", "togle_transient_ui"))
        rec3, _, _ = self.decide(FakeJob("sales_togle_product_stats"), "FAILED", "togle_sent_shop_confirm_not_found")
        self.assertEqual(rec3["state"], "SCHEDULED")

    def test_generic_failures_are_not_retried(self) -> None:
        rec, status, error = self.decide(FakeJob("store_visit_path"), "FAILED", "no_db_rows_saved")
        self.assertEqual(rec["state"], "NOT_RETRYABLE")
        self.assertEqual((status, error), ("FAILED", "no_db_rows_saved"))

    def test_manual_runs_and_other_tasks_keep_existing_behavior(self) -> None:
        self.assertEqual(self.decide(FakeJob("store_visit_path", "manual"), "SKIPPED", "source_date_not_open")[0], None)
        self.assertEqual(self.decide(FakeJob("ads_daily"), "PARTIAL", "x")[0], None)
        self.assertEqual(self.decide(FakeJob("store_visit_path"), "SUCCESS", None)[0], None)

    def test_success_after_retry_completes_chain(self) -> None:
        origin = {"root_job_id": "root", "root_date": "2026-12-06", "attempt": 2}
        rec, status, _ = self.decide(FakeJob("ad_rank_diagnosis_cdp", "auto_retry"), "SUCCESS", None, origin=origin)
        self.assertEqual((rec["state"], rec["attempt"], status), ("COMPLETED", 2, "SUCCESS"))

    def test_retry_payloads_select_missing_only_paths(self) -> None:
        ad = _collection_auto_retry_payload(FakeJob("ad_rank_diagnosis_cdp", target=date(2026, 12, 6)))
        self.assertTrue(_collection_wants_ad_rank_retry_incomplete(ad))
        self.assertEqual(ad.date, date(2026, 12, 6))
        visit = _collection_auto_retry_payload(FakeJob("store_visit_path"))
        self.assertEqual((visit.mode, visit.date, visit.date_from, visit.date_to), ("auto_retry", None, None, None))
        review = _collection_auto_retry_payload(FakeJob("reviews_collect"))
        self.assertEqual((review.date_from, review.date_to), (date(2026, 12, 5), date(2026, 12, 5)))


class AutoRetryDbTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        with SessionLocal() as db:
            db.query(CollectionJobRun).filter(CollectionJobRun.task_id.in_(sorted(COLLECTION_AUTO_RETRY_TASKS))).delete(synchronize_session=False)
            db.commit()
            for task_id in COLLECTION_AUTO_RETRY_TASKS:
                cfg = _collection_task_config(db, task_id)
                cfg.enabled = True
                db.add(cfg)
            db.commit()

    def add_job(self, task_id: str, *, status: str, run_mode: str = "schedule", started: datetime, error: str | None = None, detail: dict | None = None, finished: bool = True, target: date = date(2026, 12, 5)) -> str:
        job_id = str(uuid.uuid4())
        with SessionLocal() as db:
            db.add(
                CollectionJobRun(
                    job_id=job_id,
                    task_id=task_id,
                    run_mode=run_mode,
                    source_type="host_cdp",
                    status=status,
                    target_date=target,
                    date_from=target,
                    date_to=target,
                    rows_written=0,
                    detail_json=json.dumps(detail or {}),
                    error=error,
                    started_at=naive_utc(started),
                    finished_at=naive_utc(started + timedelta(minutes=2)) if finished else None,
                )
            )
            db.commit()
        return job_id

    def scheduled_detail(self, next_at: datetime, *, kind: str = "source_date_not_open", attempt: int = 0, root_date: str = "2026-12-06") -> dict:
        return {
            "auto_retry": {
                "state": "SCHEDULED",
                "kind": kind,
                "attempt": attempt,
                "root_job_id": "root-x",
                "root_date": root_date,
                "max_attempts": 5,
                "deadline_at": datetime.fromisoformat(f"{root_date}T18:00:00+09:00").isoformat(),
                "next_retry_at": next_at.astimezone(timezone.utc).isoformat(),
            }
        }

    def get(self, job_id: str) -> CollectionJobRun:
        with SessionLocal() as db:
            return db.query(CollectionJobRun).filter(CollectionJobRun.job_id == job_id).one()

    def auto_retry_of(self, job_id: str) -> dict:
        return json.loads(self.get(job_id).detail_json)["auto_retry"]

    def fake_run(self, calls: list):
        def run(task_id, payload, run_mode="manual", request=None):
            calls.append((task_id, payload, run_mode, _COLLECTION_AUTO_RETRY_ORIGIN.get()))
            with SessionLocal() as db:
                job = _collection_create_job(db, task_id=task_id, payload=payload, source_type="host_cdp", run_mode=run_mode)
                job = _collection_finish_job(db, job, status="QUEUED", detail={"collector_job": {"job_id": "c1"}})
                return {"ok": True, "job": {"job_id": job.job_id}}

        return run

    def test_finish_orchestration_records_source_wait_and_schedule(self) -> None:
        collector_id = f"collector-{uuid.uuid4()}"
        job_id = self.add_job(
            "store_visit_path", status="UPLOADING", started=kst(2026, 12, 6, 7, 5), finished=False, detail={"collector_job": {"job_id": collector_id}}
        )
        with SessionLocal() as db, mock.patch.object(main, "_collection_auto_retry_now", return_value=kst(2026, 12, 6, 7, 10).astimezone(timezone.utc)):
            _finish_orchestration_from_collector(
                db,
                job_id=collector_id,
                task_id="store_visit_path",
                target_from=date(2026, 12, 5),
                target_to=date(2026, 12, 5),
                public={"job_id": collector_id, "status": "FAILED"},
                saved=0,
                failed=1,
                extra_detail={"source_date_not_open": _collector_results_source_date_not_open("store_visit_path", [visit_not_open_item()])},
            )
        row = self.get(job_id)
        self.assertEqual((row.status, row.error, row.rows_written), ("SKIPPED", "source_date_not_open", 0))
        rec = json.loads(row.detail_json)["auto_retry"]
        self.assertEqual((rec["state"], rec["kind"], rec["attempt"]), ("SCHEDULED", "source_date_not_open", 0))

    def test_real_failure_with_rows_stays_failed(self) -> None:
        collector_id = f"collector-{uuid.uuid4()}"
        job_id = self.add_job(
            "store_visit_path", status="UPLOADING", started=kst(2026, 12, 6, 7, 5), finished=False, detail={"collector_job": {"job_id": collector_id}}
        )
        with SessionLocal() as db:
            _finish_orchestration_from_collector(
                db,
                job_id=collector_id,
                task_id="store_visit_path",
                target_from=date(2026, 12, 5),
                target_to=date(2026, 12, 5),
                public={"job_id": collector_id, "status": "FAILED"},
                saved=0,
                failed=1,
                extra_detail={"source_date_not_open": None},
            )
        row = self.get(job_id)
        self.assertEqual(row.status, "FAILED")
        self.assertNotEqual(row.error, "source_date_not_open")

    def test_tick_dispatches_once_with_origin_and_no_duplicates(self) -> None:
        root = self.add_job("store_visit_path", status="SKIPPED", error="source_date_not_open", started=kst(2026, 12, 6, 7, 5), detail=self.scheduled_detail(kst(2026, 12, 6, 8, 5)))
        calls: list = []
        with mock.patch.object(main, "_collection_run_task", side_effect=self.fake_run(calls)):
            actions = _collection_auto_retry_tick(kst(2026, 12, 6, 8, 6))
            self.assertIn({"task_id": "store_visit_path", "action": "dispatched", "attempt": 1}, actions)
            _collection_auto_retry_tick(kst(2026, 12, 6, 8, 7))
            _collection_auto_retry_tick(kst(2026, 12, 6, 9, 30))
        self.assertEqual(len(calls), 1)
        task_id, payload, run_mode, origin = calls[0]
        self.assertEqual((task_id, run_mode, payload.mode), ("store_visit_path", "auto_retry", "auto_retry"))
        self.assertEqual((origin["attempt"], origin["root_job_id"], origin["parent_job_id"]), (1, "root-x", root))
        self.assertEqual(self.auto_retry_of(root)["state"], "DISPATCHED")

    def test_retry_chain_attempt_carries_to_finished_job(self) -> None:
        token = _COLLECTION_AUTO_RETRY_ORIGIN.set({"root_job_id": "root-y", "root_date": "2026-12-06", "parent_job_id": "p", "attempt": 2})
        try:
            with SessionLocal() as db:
                job = _collection_create_job(
                    db, task_id="ad_rank_diagnosis_cdp", payload=CollectionRunPayload(mode="retry_incomplete", date=date(2026, 12, 6)), source_type="host_cdp", run_mode="auto_retry"
                )
                job = _collection_finish_job(db, job, status="QUEUED", detail={"collector_job": {"job_id": "c"}})
        finally:
            _COLLECTION_AUTO_RETRY_ORIGIN.reset(token)
        with SessionLocal() as db:
            job = db.query(CollectionJobRun).filter(CollectionJobRun.job_id == job.job_id).one()
            job = _collection_finish_job(db, job, status="PARTIAL", error="ad_rank_search_units_incomplete=383/384,failed=1", detail={"saved": 3})
        detail = json.loads(job.detail_json)
        self.assertEqual(detail["auto_retry_origin"]["attempt"], 2)
        self.assertEqual(detail["auto_retry"]["attempt"], 2)
        self.assertEqual(detail["auto_retry"]["root_job_id"], "root-y")

    def test_manual_success_cancels_pending_retry(self) -> None:
        root = self.add_job("ad_rank_diagnosis_cdp", status="PARTIAL", error="ad_rank_search_units_incomplete=383/384", started=kst(2026, 12, 6, 6), detail=self.scheduled_detail(kst(2026, 12, 6, 7), kind="ad_rank_incomplete_units"))
        manual = self.add_job("ad_rank_diagnosis_cdp", status="SUCCESS", run_mode="retry_incomplete", started=kst(2026, 12, 6, 6, 30))
        calls: list = []
        with mock.patch.object(main, "_collection_run_task", side_effect=self.fake_run(calls)):
            _collection_auto_retry_tick(kst(2026, 12, 6, 7, 1))
        self.assertEqual(calls, [])
        rec = self.auto_retry_of(root)
        self.assertEqual((rec["state"], rec["cancelled_by_job_id"]), ("CANCELLED_BY_SUCCESS", manual))

    def test_active_job_blocks_dispatch(self) -> None:
        root = self.add_job("purchase_keywords", status="SKIPPED", error="source_date_not_open", started=kst(2026, 12, 6, 5, 20), detail=self.scheduled_detail(kst(2026, 12, 6, 6, 20)))
        self.add_job("purchase_keywords", status="QUEUED", run_mode="manual", started=kst(2026, 12, 6, 6, 0), finished=False)
        calls: list = []
        with mock.patch.object(main, "_collection_run_task", side_effect=self.fake_run(calls)):
            actions = _collection_auto_retry_tick(kst(2026, 12, 6, 6, 21))
        self.assertEqual(calls, [])
        self.assertIn({"task_id": "purchase_keywords", "action": "waiting_active_job"}, actions)
        self.assertEqual(self.auto_retry_of(root)["state"], "SCHEDULED")

    def test_deadline_after_restart_converts_wait_to_timeout(self) -> None:
        root = self.add_job("reviews_collect", status="SKIPPED", error="source_date_not_open", started=kst(2026, 12, 6, 16, 50), detail=self.scheduled_detail(kst(2026, 12, 6, 17, 50)))
        main.COLLECTION_SCHEDULER_LAST_RUN.clear()
        calls: list = []
        with mock.patch.object(main, "_collection_run_task", side_effect=self.fake_run(calls)):
            _collection_auto_retry_tick(kst(2026, 12, 6, 18, 5))
        self.assertEqual(calls, [])
        row = self.get(root)
        self.assertEqual((row.status, row.error), ("FAILED", "source_date_not_open_timeout"))
        self.assertEqual(json.loads(row.detail_json)["auto_retry"]["state"], "EXHAUSTED_DEADLINE")

    def test_previous_day_record_survives_date_change(self) -> None:
        root = self.add_job(
            "ad_rank_diagnosis_cdp",
            status="PARTIAL",
            error="ad_rank_search_units_incomplete=383/384",
            started=datetime.now(KST) - timedelta(days=1),
            detail={"auto_retry": {"state": "EXHAUSTED_DEADLINE", "kind": "ad_rank_incomplete_units", "root_date": (datetime.now(KST) - timedelta(days=1)).date().isoformat()}},
        )
        with SessionLocal() as db:
            summary = _collection_auto_retry_summary(db, "ad_rank_diagnosis_cdp")
            task = main._collection_serialize_task(db, "ad_rank_diagnosis_cdp", include_pending=False)
        self.assertEqual((summary["job_id"], summary["state"]), (root, "EXHAUSTED_DEADLINE"))
        self.assertEqual(summary["job_error"], "ad_rank_search_units_incomplete=383/384")
        self.assertEqual(task["auto_retry"]["job_id"], root)

    def test_nothing_left_to_collect_completes_chain(self) -> None:
        root = self.add_job("ad_rank_diagnosis_cdp", status="PARTIAL", error="ad_rank_search_units_incomplete=383/384", started=kst(2026, 12, 6, 6), detail=self.scheduled_detail(kst(2026, 12, 6, 7), kind="ad_rank_incomplete_units"))

        def run(task_id, payload, run_mode="manual", request=None):
            return {"ok": True, "skipped": True, "reason": "togle_no_missing_dates_after_confirmed_empty"}

        with mock.patch.object(main, "_collection_run_task", side_effect=run):
            _collection_auto_retry_tick(kst(2026, 12, 6, 7, 1))
        self.assertEqual(self.auto_retry_of(root)["state"], "COMPLETED")

    def test_in_progress_race_keeps_schedule(self) -> None:
        root = self.add_job("store_visit_path", status="SKIPPED", error="source_date_not_open", started=kst(2026, 12, 6, 7, 5), detail=self.scheduled_detail(kst(2026, 12, 6, 8, 5)))

        def run(task_id, payload, run_mode="manual", request=None):
            return {"ok": True, "skipped": True, "reason": "in_progress", "job": {"job_id": "other"}}

        with mock.patch.object(main, "_collection_run_task", side_effect=run):
            _collection_auto_retry_tick(kst(2026, 12, 6, 8, 6))
        self.assertEqual(self.auto_retry_of(root)["state"], "SCHEDULED")


if __name__ == "__main__":
    unittest.main()
