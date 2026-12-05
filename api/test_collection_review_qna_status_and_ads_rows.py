import json
import os
import unittest
import uuid
from datetime import date, datetime

os.environ.setdefault("ANALYTICS_TESTING", "1")

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from db import CollectionJobRun, NaverReviewRaw, SessionLocal, init_db  # noqa: E402
from main import (  # noqa: E402
    _collection_apply_persistence_status,
    _collection_result_rows,
    _finish_orchestration_from_collector,
)


def _persisted(rows_total: int) -> dict:
    return {"rows_total": rows_total, "rows_by_table": {"naver_review_raw": rows_total}}


class ReviewQnaPersistenceStatusTest(unittest.TestCase):
    def test_full_failure_with_existing_rows_is_failed(self) -> None:
        persisted = _persisted(25)
        status, err = _collection_apply_persistence_status("reviews_collect", "PARTIAL", 0, persisted)
        self.assertEqual(status, "FAILED")
        self.assertEqual(err, "no_db_rows_saved")
        self.assertEqual(persisted.get("verification_reason"), "no_db_rows_saved")

    def test_full_failure_without_rows_is_failed(self) -> None:
        status, err = _collection_apply_persistence_status("reviews_collect", "PARTIAL", 0, _persisted(0))
        self.assertEqual((status, err), ("FAILED", "no_db_rows_saved"))

    def test_partial_with_saved_rows_is_partial(self) -> None:
        persisted = _persisted(30)
        status, err = _collection_apply_persistence_status("reviews_collect", "PARTIAL", 5, persisted)
        self.assertEqual((status, err), ("PARTIAL", None))
        self.assertEqual(persisted.get("verification_reason"), "partial_event_rows")

    def test_partial_with_succeeded_items_but_no_new_rows_is_partial(self) -> None:
        persisted = {**_persisted(30), "collector_succeeded_items": 1}
        status, err = _collection_apply_persistence_status("reviews_collect", "PARTIAL", 0, persisted)
        self.assertEqual((status, err), ("PARTIAL", None))

    def test_success_with_new_rows_is_success(self) -> None:
        persisted = _persisted(30)
        status, err = _collection_apply_persistence_status("reviews_collect", "SUCCESS", 5, persisted)
        self.assertEqual((status, err), ("SUCCESS", None))
        self.assertEqual(persisted.get("verification_reason"), "event_rows_verified")

    def test_success_with_only_duplicate_rows_is_success(self) -> None:
        status, err = _collection_apply_persistence_status("reviews_collect", "SUCCESS", 0, _persisted(30))
        self.assertEqual((status, err), ("SUCCESS", None))

    def test_qna_success_and_failure_are_unchanged(self) -> None:
        self.assertEqual(_collection_apply_persistence_status("qna_collect", "SUCCESS", 3, _persisted(10)), ("SUCCESS", None))
        self.assertEqual(_collection_apply_persistence_status("qna_collect", "SUCCESS", 0, _persisted(10)), ("SUCCESS", None))
        self.assertEqual(_collection_apply_persistence_status("qna_collect", "FAILED", 0, _persisted(10)), ("FAILED", None))

    def test_qna_partial_without_saved_rows_ignores_existing_rows(self) -> None:
        self.assertEqual(_collection_apply_persistence_status("qna_collect", "PARTIAL", 0, _persisted(10)), ("FAILED", "no_db_rows_saved"))


class ReviewFinishOrchestrationTest(unittest.TestCase):
    day = date(2026, 12, 3)

    def setUp(self) -> None:
        init_db()
        self.collector_job_id = f"test-collector-{uuid.uuid4()}"
        with SessionLocal() as db:
            db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key.like("test-f01:%")).delete(synchronize_session=False)
            for i in range(3):
                db.add(
                    NaverReviewRaw(
                        review_key=f"test-f01:{i}",
                        product_url="https://smartstore.naver.com/test/products/1",
                        review_written_at=self.day,
                        review_text="기존 리뷰",
                    )
                )
            job = CollectionJobRun(
                task_id="reviews_collect",
                run_mode="manual",
                source_type="collector_pc",
                status="UPLOADING",
                date_from=self.day,
                date_to=self.day,
                detail_json=json.dumps({"collector_job_id": self.collector_job_id}),
            )
            db.add(job)
            db.commit()
            self.run_job_id = job.job_id

    def tearDown(self) -> None:
        with SessionLocal() as db:
            db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key.like("test-f01:%")).delete(synchronize_session=False)
            db.query(CollectionJobRun).filter(CollectionJobRun.job_id == self.run_job_id).delete(synchronize_session=False)
            db.commit()

    def _finish(self, *, saved: int, failed: int, extra: dict, allow_empty_success: bool = False) -> CollectionJobRun:
        with SessionLocal() as db:
            _finish_orchestration_from_collector(
                db,
                job_id=self.collector_job_id,
                task_id="reviews_collect",
                target_from=self.day,
                target_to=self.day,
                public={"job_id": self.collector_job_id, "status": "FAILED"},
                saved=saved,
                failed=failed,
                extra_detail=extra,
                allow_empty_success=allow_empty_success,
            )
            return db.query(CollectionJobRun).filter(CollectionJobRun.job_id == self.run_job_id).one()

    def test_date_failure_over_existing_rows_is_failed_with_real_reason(self) -> None:
        job = self._finish(
            saved=0,
            failed=1,
            extra={"collector_error": "review_date_not_applied", "collector_succeeded_items": 0},
        )
        self.assertEqual(job.status, "FAILED")
        self.assertEqual(job.error, "review_date_not_applied")
        detail = json.loads(job.detail_json)
        self.assertEqual(detail["db_persistence"]["verification_reason"], "no_db_rows_saved")

    def test_explicit_no_reviews_is_success(self) -> None:
        job = self._finish(
            saved=0,
            failed=0,
            extra={"no_reviews_count": 1, "collector_succeeded_items": 1},
            allow_empty_success=True,
        )
        self.assertEqual(job.status, "SUCCESS")
        self.assertIsNone(job.error)


class CollectorJobStatusReadTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        self.collector_job_id = f"test-read-{uuid.uuid4()}"
        with SessionLocal() as db:
            job = CollectionJobRun(
                task_id="reviews_collect",
                run_mode="manual",
                source_type="collector_pc",
                status="FAILED",
                error="no_db_rows_saved",
                date_from=date(2026, 12, 2),
                date_to=date(2026, 12, 5),
                finished_at=datetime(2026, 12, 5, 7, 59, 8),
                detail_json=json.dumps(
                    {
                        "collector_job": {
                            "job_id": self.collector_job_id,
                            "status": "FAILED",
                            "mode": "reviews_excel_cdp",
                            "urls": ["https://sell.smartstore.naver.com/#/review/search"],
                        }
                    }
                ),
            )
            db.add(job)
            db.commit()
            self.run_job_id = job.job_id

    def tearDown(self) -> None:
        with main.PAGE_METRICS_COLLECTOR_JOB_LOCK:
            main.PAGE_METRICS_COLLECTOR_JOBS.pop(self.collector_job_id, None)
        with SessionLocal() as db:
            db.query(CollectionJobRun).filter(CollectionJobRun.job_id == self.run_job_id).delete(synchronize_session=False)
            db.commit()

    def test_status_read_does_not_reopen_finished_failed_run(self) -> None:
        res = TestClient(main.app).get(f"/search-rank/page-metrics/local-collector/jobs/{self.collector_job_id}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "FAILED")
        self.assertNotIn(self.collector_job_id, main.PAGE_METRICS_COLLECTOR_JOBS)
        with SessionLocal() as db:
            row = db.query(CollectionJobRun).filter(CollectionJobRun.job_id == self.run_job_id).one()
            self.assertEqual(row.status, "FAILED")
            self.assertEqual(row.error, "no_db_rows_saved")
            self.assertIsNotNone(row.finished_at)


class CollectionResultRowsTest(unittest.TestCase):
    def test_ads_daily_empty_processed_list_uses_inserted_counts(self) -> None:
        result = {"processed": [], "insertedKeyword": 0, "insertedSearchword": 0, "insertedCreative": 7}
        self.assertEqual(_collection_result_rows(result), 7)

    def test_ads_daily_nonempty_processed_list_uses_inserted_counts(self) -> None:
        result = {"processed": [{"date": "2026-12-03"}], "insertedKeyword": 2, "insertedCreative": 7}
        self.assertEqual(_collection_result_rows(result), 9)

    def test_ads_daily_nothing_inserted_stays_zero(self) -> None:
        result = {"processed": [], "insertedKeyword": 0, "insertedSearchword": 0, "insertedCreative": 0}
        self.assertEqual(_collection_result_rows(result), 0)

    def test_numeric_counts_keep_priority(self) -> None:
        self.assertEqual(_collection_result_rows({"rows_written": 4, "insertedCreative": 7}), 4)
        self.assertEqual(_collection_result_rows({"saved": 0, "insertedCreative": 7}), 0)
        self.assertEqual(_collection_result_rows({"processed": 12}), 12)
        self.assertEqual(_collection_result_rows({"saved_reviews": "3"}), 3)

    def test_fallbacks_are_unchanged(self) -> None:
        self.assertEqual(_collection_result_rows({"fact_rows_by_date": {"2026-12-03": 5, "2026-12-04": 2}}), 7)
        self.assertEqual(_collection_result_rows({"result": {"saved": 6}}), 6)
        self.assertIsNone(_collection_result_rows({"status": "SUCCESS"}))
        self.assertIsNone(_collection_result_rows(None))


if __name__ == "__main__":
    unittest.main()
