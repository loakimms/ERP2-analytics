import unittest
import uuid
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

import main
from db import CollectionJobEvent, CollectionJobRun, SessionLocal, init_db


def _detail(owner_pmc: str | None, *, mention: str | None = None, mode: str = "review_reply_backfill_cdp", **extra) -> str:
    detail: dict = dict(extra)
    if owner_pmc:
        detail["collector_job"] = {"job_id": owner_pmc, "mode": mode, "urls": ["https://example.invalid/"], "status": "CLAIMED"}
    if mention:
        detail["note"] = f"references {mention}"
    return main._collection_json_dumps(detail)


class CollectorOrchestrationLookupTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        with SessionLocal() as db:
            db.query(CollectionJobEvent).delete(synchronize_session=False)
            db.query(CollectionJobRun).delete(synchronize_session=False)
            db.commit()
        with main.PAGE_METRICS_COLLECTOR_JOB_LOCK:
            main.PAGE_METRICS_COLLECTOR_JOBS.clear()

    def _row(
        self,
        detail_json: str,
        *,
        task_id: str = "review_reply_backfill",
        status: str = "PARTIAL",
        minutes_ago: float = 5,
        finished: bool = True,
        error: str | None = None,
    ) -> str:
        job_id = str(uuid.uuid4())
        started = datetime.utcnow() - timedelta(minutes=minutes_ago)
        with SessionLocal() as db:
            db.add(
                CollectionJobRun(
                    job_id=job_id,
                    task_id=task_id,
                    run_mode="auto_continue",
                    source_type="host_cdp",
                    status=status,
                    detail_json=detail_json,
                    error=error,
                    started_at=started,
                    finished_at=(started + timedelta(minutes=1)) if finished else None,
                )
            )
            db.commit()
        return job_id

    def _find(self, pmc: str, *, active_only: bool = False) -> str | None:
        with SessionLocal() as db:
            row = main._find_orchestration_job_for_collector(db, pmc, active_only=active_only)
            return row.job_id if row is not None else None

    # Lookup priority 1: active owner first.
    def test_active_owner_is_preferred_over_newer_finished_match(self):
        active = self._row(_detail("pmc_live"), status="CLAIMED", minutes_ago=30, finished=False)
        self._row(_detail("pmc_other", mention="pmc_live"), minutes_ago=1)
        self.assertEqual(self._find("pmc_live"), active)
        self.assertEqual(self._find("pmc_live", active_only=True), active)

    # Lookup priority 2: finished owner inside the lookback window (late events/results).
    def test_late_event_finds_recently_finished_owner(self):
        finished = self._row(_detail("pmc_done"), status="PARTIAL", minutes_ago=3)
        self.assertEqual(self._find("pmc_done"), finished)
        self.assertIsNone(self._find("pmc_done", active_only=True))

    def test_non_owner_mention_is_never_returned(self):
        self._row(_detail("pmc_other", mention="pmc_ghost"), minutes_ago=1)
        self._row(_detail("pmc_other2", mention="pmc_ghost"), status="CLAIMED", finished=False)
        self.assertIsNone(self._find("pmc_ghost"))
        self.assertIsNone(self._find("pmc_ghost", active_only=True))

    def test_owner_behind_many_newer_mentions_is_found(self):
        owner = self._row(_detail("pmc_deep"), minutes_ago=600)
        for i in range(30):
            self._row(_detail(f"pmc_noise_{i}", mention="pmc_deep"), minutes_ago=10 + i)
        self.assertEqual(self._find("pmc_deep"), owner)

    def test_active_owner_behind_many_active_mentions_is_found(self):
        owner = self._row(_detail("pmc_deep_live"), status="CLAIMED", minutes_ago=600, finished=False)
        for i in range(25):
            self._row(_detail(f"pmc_noise_live_{i}", mention="pmc_deep_live"), status="CLAIMED", minutes_ago=10 + i, finished=False)
        self.assertEqual(self._find("pmc_deep_live", active_only=True), owner)

    def test_owner_older_than_lookback_is_not_scanned(self):
        days = main.COLLECTOR_ORCHESTRATION_LOOKBACK_DAYS
        self._row(_detail("pmc_ancient"), minutes_ago=(days + 1) * 24 * 60)
        self.assertIsNone(self._find("pmc_ancient"))
        recent = self._row(_detail("pmc_edge"), minutes_ago=(days - 1) * 24 * 60)
        self.assertEqual(self._find("pmc_edge"), recent)

    def test_empty_job_id_returns_none(self):
        self._row(_detail("pmc_any"), minutes_ago=1)
        self.assertIsNone(self._find(""))
        self.assertIsNone(self._find("   "))

    def test_in_memory_mode_scopes_finished_lookup_to_its_task(self):
        owner = self._row(_detail("pmc_scoped"), task_id="review_reply_backfill", minutes_ago=3)
        with main.PAGE_METRICS_COLLECTOR_JOB_LOCK:
            main.PAGE_METRICS_COLLECTOR_JOBS["pmc_scoped"] = {"job_id": "pmc_scoped", "mode": "review_reply_backfill_cdp"}
        self.assertEqual(self._find("pmc_scoped"), owner)
        with main.PAGE_METRICS_COLLECTOR_JOB_LOCK:
            main.PAGE_METRICS_COLLECTOR_JOBS["pmc_scoped"] = {"job_id": "pmc_scoped", "mode": "ad_rank_diagnosis_cdp"}
        self.assertIsNone(self._find("pmc_scoped"))

    def test_mode_to_task_mapping_for_other_collectors(self):
        cases = {
            "page_metrics": "page_metrics_cdp",
            "ad_rank_diagnosis_cdp": "ad_rank_diagnosis_cdp",
            "shopping_rank_cdp": "rank_openapi",
            "reviews_excel_cdp": "reviews_collect",
            "gfa_performance_report_cdp": "gfa_performance_daily",
        }
        for mode, task in cases.items():
            pmc = f"pmc_{task}"
            owner = self._row(_detail(pmc, mode=mode), task_id=task, minutes_ago=3)
            with main.PAGE_METRICS_COLLECTOR_JOB_LOCK:
                main.PAGE_METRICS_COLLECTOR_JOBS[pmc] = {"job_id": pmc, "mode": mode}
            self.assertEqual(self._find(pmc), owner, mode)

    # Restart / daily reset / cancel paths that rely on the lookup.
    def test_api_restart_reclaimed_job_is_found_as_active(self):
        owner = self._row(_detail("pmc_restart", api_restart_pending=True), status="CLAIMED", minutes_ago=120, finished=False)
        self.assertEqual(self._find("pmc_restart", active_only=True), owner)
        restored = None
        with SessionLocal() as db:
            restored = main._restore_collector_job_into_memory(db, "pmc_restart")
        self.assertIsNotNone(restored)
        self.assertEqual(restored["job_id"], "pmc_restart")

    def test_daily_reset_cancelled_job_is_reopened_for_late_results(self):
        owner = self._row(_detail("pmc_reset"), status="CANCELLED", minutes_ago=600, error="daily_reset")
        with SessionLocal() as db:
            restored = main._restore_collector_job_into_memory(db, "pmc_reset")
        self.assertIsNotNone(restored)
        with SessionLocal() as db:
            row = db.get(CollectionJobRun, owner)
            self.assertEqual(row.status, "CLAIMED")
            self.assertIsNone(row.finished_at)

    def test_user_cancelled_job_restores_as_cancelled(self):
        self._row(_detail("pmc_cancel"), status="CANCELLED", minutes_ago=30, error="user_cancelled")
        with SessionLocal() as db:
            restored = main._restore_collector_job_into_memory(db, "pmc_cancel")
        self.assertIsNotNone(restored)
        self.assertEqual(restored["status"], "CANCELLED")

    def test_prototype_event_for_finished_job_is_recorded_on_owner(self):
        owner = self._row(_detail("pmc_evt"), minutes_ago=2)
        self._row(_detail("pmc_evt_other", mention="pmc_evt"), minutes_ago=1)
        client = TestClient(main.app)
        res = client.post(
            "/search-rank/page-metrics/local-collector/prototype-events",
            json={"job_id": "pmc_evt", "device_id": "test", "url": None, "status": "DONE", "note": "late"},
        )
        self.assertEqual(res.status_code, 200)
        with SessionLocal() as db:
            events = db.query(CollectionJobEvent).filter(CollectionJobEvent.message == "collector browser event: DONE").all()
        self.assertEqual([e.job_id for e in events], [owner])


if __name__ == "__main__":
    unittest.main()
