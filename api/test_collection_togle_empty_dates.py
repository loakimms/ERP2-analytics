import json
import os
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

os.environ.setdefault("ANALYTICS_TESTING", "1")

from db import CollectionJobRun, NaverCommerceProductSalesDaily, SessionLocal, init_db  # noqa: E402
from main import (  # noqa: E402
    TOGLE_NO_MISSING_DEFAULT_MODE,
    _collection_apply_persistence_status,
    _collection_missing_default_payload,
    _collection_pending_summary,
    CollectionRunPayload,
)


TODAY = date(2026, 11, 16)
EMPTY_START = date(2026, 7, 20)
TOGLE_START = date(2026, 8, 14)


def days(a: date, b: date) -> list[date]:
    out: list[date] = []
    cur = a
    while cur <= b:
        out.append(cur)
        cur += timedelta(days=1)
    return out


class TogleConfirmedEmptyDatesTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        self._reset_db()

    def tearDown(self) -> None:
        self._reset_db()

    def _reset_db(self) -> None:
        with SessionLocal() as db:
            db.query(CollectionJobRun).delete()
            db.query(NaverCommerceProductSalesDaily).delete()
            db.commit()

    def _seed_confirmed_empty_job(self, *, status: str = "SUCCESS", error: str | None = None) -> None:
        no_data = [d.isoformat() for d in days(EMPTY_START, date(2026, 8, 12))]
        excluded = ["2026-08-13"]
        detail = {
            "collector_job": {
                "date_from": EMPTY_START.isoformat(),
                "date_to": date(2026, 8, 13).isoformat(),
                "last_result": {
                    "metrics": {
                        "upload_response": {
                            "inserted_by_date": {},
                            "no_data_dates": no_data,
                            "excluded_only_dates": excluded,
                            "confirmed_empty_dates": no_data + excluded,
                        }
                    }
                },
            }
        }
        with SessionLocal() as db:
            db.add(
                CollectionJobRun(
                    job_id="togle-empty-ok",
                    task_id="sales_togle_product_stats",
                    run_mode="schedule",
                    source_type="host_cdp",
                    status=status,
                    target_date=date(2026, 8, 13),
                    date_from=EMPTY_START,
                    date_to=date(2026, 8, 13),
                    rows_written=0,
                    detail_json=json.dumps(detail),
                    error=error,
                )
            )
            db.commit()

    def _seed_togle_job(
        self,
        *,
        d0: date,
        d1: date | None = None,
        finished_day: date,
        job_id: str,
        rows_written: int = 1,
        confirmed_empty_dates: list[str] | None = None,
    ) -> None:
        d1 = d1 or d0
        upload_response = {
            "inserted_by_date": {} if rows_written <= 0 else {d0.isoformat(): rows_written},
            "inserted_total": rows_written,
            "confirmed_empty_dates": confirmed_empty_dates or [],
        }
        detail = {
            "collector_job": {
                "date_from": d0.isoformat(),
                "date_to": d1.isoformat(),
                "last_result": {
                    "metrics": {
                        "upload_response": upload_response,
                    }
                },
            }
        }
        finished_at = datetime(finished_day.year, finished_day.month, finished_day.day, 11, 30, tzinfo=ZoneInfo("Asia/Seoul"))
        with SessionLocal() as db:
            db.add(
                CollectionJobRun(
                    job_id=job_id,
                    task_id="sales_togle_product_stats",
                    run_mode="schedule",
                    source_type="host_cdp",
                    status="SUCCESS",
                    target_date=d0,
                    date_from=d0,
                    date_to=d1,
                    rows_written=rows_written,
                    detail_json=json.dumps(detail),
                    started_at=finished_at,
                    finished_at=finished_at,
                )
            )
            db.commit()

    def _seed_rows(self, *, missing_togle_date: date | None = None, missing_togle_dates: set[date] | None = None) -> None:
        missing = set(missing_togle_dates or set())
        if missing_togle_date is not None:
            missing.add(missing_togle_date)
        with SessionLocal() as db:
            # 다른 source의 과거 행이 있으면 scan_start가 119일 전까지 내려간다.
            db.add(
                NaverCommerceProductSalesDaily(
                    date=EMPTY_START,
                    product_id=900000,
                    source="commerce_orders",
                    product_name="naver",
                    order_count=1,
                    quantity=1,
                    amount=1,
                )
            )
            for idx, d in enumerate(days(TOGLE_START, TODAY)):
                if d in missing:
                    continue
                db.add(
                    NaverCommerceProductSalesDaily(
                        date=d,
                        product_id=100000 + idx,
                        source="togle_dispatch",
                        product_name="togle",
                        platform="togle",
                        mall_name="mall",
                        order_count=1,
                        quantity=1,
                        amount=10,
                    )
                )
            db.commit()

    def test_confirmed_empty_dates_do_not_create_default_togle_job(self) -> None:
        self._seed_confirmed_empty_job()
        self._seed_rows()
        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                pending = _collection_pending_summary(db, "sales_togle_product_stats")
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))
        self.assertFalse(pending["has_pending"])
        self.assertEqual(payload.mode, TOGLE_NO_MISSING_DEFAULT_MODE)

    def test_failed_no_db_rows_saved_with_confirmed_empty_dates_is_counted(self) -> None:
        self._seed_confirmed_empty_job(status="FAILED", error="no_db_rows_saved")
        self._seed_rows()
        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                pending = _collection_pending_summary(db, "sales_togle_product_stats")
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))
        self.assertFalse(pending["has_pending"])
        self.assertEqual(payload.mode, TOGLE_NO_MISSING_DEFAULT_MODE)

    def test_togle_missing_scan_starts_from_togle_source_not_other_sales_sources(self) -> None:
        self._seed_rows()
        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                pending = _collection_pending_summary(db, "sales_togle_product_stats")
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))
        self.assertFalse(pending["has_pending"])
        self.assertEqual(payload.mode, TOGLE_NO_MISSING_DEFAULT_MODE)

    def test_togle_default_collection_does_not_include_today(self) -> None:
        self._seed_rows(missing_togle_date=TODAY)
        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                pending = _collection_pending_summary(db, "sales_togle_product_stats")
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))
        self.assertFalse(pending["has_pending"])
        self.assertEqual(payload.mode, TOGLE_NO_MISSING_DEFAULT_MODE)

    def test_actual_missing_date_is_kept_without_confirmed_empty_prefix(self) -> None:
        missing = date(2026, 9, 10)
        self._seed_confirmed_empty_job()
        self._seed_rows(missing_togle_date=missing)
        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))
        self.assertEqual(payload.date_from, missing)
        self.assertEqual(payload.date_to, missing)

    def test_non_contiguous_missing_dates_advance_after_first_segment_is_filled(self) -> None:
        first = date(2026, 9, 10)
        second = date(2026, 9, 12)
        self._seed_confirmed_empty_job()
        self._seed_rows(missing_togle_dates={first, second})
        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))
        self.assertEqual(payload.date_from, first)
        self.assertEqual(payload.date_to, first)

        with SessionLocal() as db:
            db.add(
                NaverCommerceProductSalesDaily(
                    date=first,
                    product_id=919191,
                    source="togle_dispatch",
                    product_name="togle-filled",
                    platform="togle",
                    mall_name="mall",
                    order_count=1,
                    quantity=1,
                    amount=10,
                )
            )
            db.commit()

        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))
        self.assertEqual(payload.date_from, second)
        self.assertEqual(payload.date_to, second)

    def test_togle_same_day_success_is_rechecked_next_day(self) -> None:
        target = TODAY - timedelta(days=1)
        self._seed_confirmed_empty_job()
        self._seed_rows()
        self._seed_togle_job(d0=target, finished_day=target, job_id="togle-same-day-partial", rows_written=4)

        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))

        self.assertEqual(payload.date_from, target)
        self.assertEqual(payload.date_to, target)

    def test_togle_next_day_success_finalizes_date_once(self) -> None:
        target = TODAY - timedelta(days=1)
        self._seed_confirmed_empty_job()
        self._seed_rows()
        self._seed_togle_job(d0=target, finished_day=target, job_id="togle-same-day-partial", rows_written=4)
        self._seed_togle_job(d0=target, finished_day=TODAY, job_id="togle-next-day-final", rows_written=41)

        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))

        self.assertEqual(payload.mode, TOGLE_NO_MISSING_DEFAULT_MODE)

    def test_togle_same_day_confirmed_empty_is_rechecked_next_day(self) -> None:
        target = TODAY - timedelta(days=1)
        self._seed_confirmed_empty_job()
        self._seed_rows(missing_togle_date=target)
        self._seed_togle_job(
            d0=target,
            finished_day=target,
            job_id="togle-same-day-empty",
            rows_written=0,
            confirmed_empty_dates=[target.isoformat()],
        )

        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="schedule"))

        self.assertEqual(payload.date_from, target)
        self.assertEqual(payload.date_to, target)

    def test_collector_failure_recorded_as_success_is_not_confirmed_empty(self) -> None:
        target = TODAY - timedelta(days=1)
        self._seed_confirmed_empty_job()
        self._seed_rows(missing_togle_date=target)
        finished_at = datetime(TODAY.year, TODAY.month, TODAY.day, 11, 0, 35, tzinfo=ZoneInfo("Asia/Seoul"))
        detail = {
            "collector_job": {
                "status": "FAILED",
                "date_from": target.isoformat(),
                "date_to": target.isoformat(),
                "error": "failed=1",
                "last_result": {
                    "ok": False,
                    "error": "cdp_command_timeout:Input.dispatchMouseEvent",
                    "metrics": {"error": "cdp_command_timeout:Input.dispatchMouseEvent"},
                },
            },
            "saved": 0,
            "failed": 1,
        }
        with SessionLocal() as db:
            db.add(
                CollectionJobRun(
                    job_id="togle-collector-failed",
                    task_id="sales_togle_product_stats",
                    run_mode="schedule",
                    source_type="host_cdp",
                    status="SUCCESS",
                    target_date=target,
                    date_from=target,
                    date_to=target,
                    rows_written=0,
                    detail_json=json.dumps(detail),
                    error="cdp_command_timeout:Input.dispatchMouseEvent",
                    started_at=finished_at,
                    finished_at=finished_at,
                )
            )
            db.commit()

        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                pending = _collection_pending_summary(db, "sales_togle_product_stats")
                payload = _collection_missing_default_payload(db, "sales_togle_product_stats", CollectionRunPayload(mode="manual"))

        self.assertTrue(pending["has_pending"])
        self.assertEqual(payload.date_from, target)
        self.assertEqual(payload.date_to, target)

    def test_collector_failure_with_no_rows_finishes_failed(self) -> None:
        self.assertEqual(_collection_apply_persistence_status("sales_togle_product_stats", "PARTIAL", 0, {}), ("FAILED", None))
        self.assertEqual(_collection_apply_persistence_status("sales_togle_product_stats", "SUCCESS", 0, {}), ("SUCCESS", None))
        self.assertEqual(_collection_apply_persistence_status("sales_togle_product_stats", "PARTIAL", 5, {}), ("SUCCESS", None))

    def test_togle_force_keeps_selected_date(self) -> None:
        selected = date(2026, 9, 1)
        self._seed_confirmed_empty_job()
        self._seed_rows()

        with patch("main._today_kst", return_value=TODAY):
            with SessionLocal() as db:
                payload = _collection_missing_default_payload(
                    db,
                    "sales_togle_product_stats",
                    CollectionRunPayload(mode="manual", force=True, date_from=selected, date_to=selected),
                )

        self.assertEqual(payload.date_from, selected)
        self.assertEqual(payload.date_to, selected)


if __name__ == "__main__":
    unittest.main()
