import os
import time
import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
from db import CollectionJobRun, SessionLocal

APPROVED = ("2026.11.12-purchase-query-path-basis", "20261112-1810")
ONLINE_SALES_PREVIOUS_APPROVED = ("2026.11.19-coupang-xauth-submit-fix", "20261119-1545")
ONLINE_SALES_DOM_APPROVED = ("2026.11.20-coupang-xauth-dom-login-fix", "20261120-0938")
ONLINE_SALES_WAIT_APPROVED = ("2026.11.20-coupang-xauth-dom-wait-fix", "20261120-1308")
ONLINE_SALES_APPROVED = ("2026.11.27-input-tab-front", "20261127-1500")
DEVICE = "settings-data-collection:pc-a"
VISIT_URL = "https://sell.smartstore.naver.com/#/bizadvisor/marketing?analyticsVisitDateFrom=2026-10-01&analyticsVisitDateTo=2026-10-01"


def _release_headers(version: str | None, manage_no: str | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    if version is not None:
        headers["X-Analytics-Agent-Version"] = version
    if manage_no is not None:
        headers["X-Analytics-Agent-Manage-No"] = manage_no
    return headers


APPROVED_HEADERS = _release_headers(*APPROVED)
LEGACY_HEADERS: dict[str, str] = {}  # 1310 / 2310 / previous 1300 send no release headers


class CollectorCapabilityGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(main.app)
        with main.PAGE_METRICS_COLLECTOR_JOB_LOCK:
            main.PAGE_METRICS_COLLECTOR_JOBS.clear()
        with main.COLLECTOR_AGENT_RELEASES_LOCK:
            main.COLLECTOR_AGENT_RELEASES_SEEN.clear()
        with SessionLocal() as s:
            s.query(CollectionJobRun).delete()
            cfg = main._collection_task_config(s, "store_visit_path")
            cfg.enabled = True
            s.commit()

    def _poll(self, headers: dict[str, str], device: str = DEVICE) -> dict:
        res = self.client.get(f"/search-rank/page-metrics/local-collector/jobs/next?device_id={device}", headers=headers)
        self.assertEqual(res.status_code, 200, msg=res.text)
        return res.json()

    def _run_visit(self, device: str | None = DEVICE, mode: str = "manual") -> dict:
        payload = main.CollectionRunPayload(
            date_from=date(2026, 10, 1), date_to=date(2026, 10, 1), collector_device_id=device, mode=mode
        )
        return main._collection_run_task("store_visit_path", payload, run_mode=mode)

    def _queued_modes(self) -> list[str]:
        with main.PAGE_METRICS_COLLECTOR_JOB_LOCK:
            return [str(j.get("mode")) for j in main.PAGE_METRICS_COLLECTOR_JOBS.values() if j.get("status") in {"QUEUED", "RETRYING"}]

    def _create_collector_job(self, mode: str, url: str, device: str | None = DEVICE) -> dict:
        res = self.client.post(
            "/search-rank/page-metrics/local-collector/jobs",
            json={"urls": [url], "mode": mode, "created_by_device_id": device},
        )
        self.assertEqual(res.status_code, 200, msg=res.text)
        return res.json()

    def _assert_capability_skip(self, out: dict) -> None:
        self.assertEqual(out["result"]["reason"], "UNSUPPORTED_AGENT_CAPABILITY")
        self.assertEqual(out["job"]["status"], "SKIPPED")
        self.assertEqual(out["job"]["error"], "UNSUPPORTED_AGENT_CAPABILITY")
        self.assertNotIn("store_visit_path_cdp", self._queued_modes())

    def _assert_collector_job_skipped(self, collector_job_id: str) -> None:
        res = self.client.get(f"/search-rank/page-metrics/local-collector/jobs/{collector_job_id}")
        self.assertEqual(res.status_code, 200, msg=res.text)
        self.assertEqual(res.json()["status"], "SKIPPED")
        self.assertEqual(res.json()["error"], "UNSUPPORTED_AGENT_CAPABILITY")
        self.assertNotIn("store_visit_path_cdp", self._queued_modes())

    # 1 / 3: legacy agents (no release headers) never get a visit job created
    def test_legacy_agent_blocks_visit_job_creation(self) -> None:
        self._poll(LEGACY_HEADERS)
        out = self._run_visit()
        self._assert_capability_skip(out)
        self.assertEqual(out["result"]["agent_capability"]["reason"], "agent_release_missing")
        self.assertEqual(out["result"]["agent_capability"]["stage"], "create")

    # 5: no worker seen at all
    def test_unknown_agent_blocks_visit_job_creation(self) -> None:
        out = self._run_visit()
        self._assert_capability_skip(out)
        self.assertEqual(out["result"]["agent_capability"]["reason"], "agent_release_unknown")

    # 5: tampered / unregistered / numerically "newer" releases are not approved
    def test_tampered_and_unregistered_releases_are_blocked(self) -> None:
        for headers in (
            _release_headers(APPROVED[0], None),
            _release_headers(None, APPROVED[1]),
            _release_headers(APPROVED[0] + " ", "20261112-1810;drop"),
            _release_headers(APPROVED[0], "20261024-1931"),
            _release_headers("2026.10.22-store-visit-path-excel", "20261022-2310"),
            _release_headers("2026.10.24-local-admin-update-only", "20261024-1300"),
            _release_headers("2099.12.31-future", "20991231-9999"),
        ):
            with self.subTest(headers=headers):
                with SessionLocal() as s:
                    s.query(CollectionJobRun).delete()
                    s.commit()
                self._poll(headers)
                self._assert_capability_skip(self._run_visit())

    # 4: approved release gets the visit job created and dispatched
    def test_approved_release_creates_and_receives_visit_job(self) -> None:
        self._poll(APPROVED_HEADERS)
        out = self._run_visit()
        self.assertTrue(out["result"]["queued"])
        self.assertEqual(out["job"]["status"], "QUEUED")
        job = self._poll(APPROVED_HEADERS)
        self.assertEqual(job["mode"], "store_visit_path_cdp")
        self.assertEqual(job["status"], "CLAIMED")

    def test_latest_host_agent_supports_online_sales_cdp_jobs(self) -> None:
        headers = _release_headers(*ONLINE_SALES_APPROVED)
        self._create_collector_job("sales_coupang_wing_metrics_cdp", "https://wing.coupang.com/tenants/business-insight/sales-analysis", DEVICE)
        self._create_collector_job("sales_togle_product_stats_cdp", "https://www.togle.io/app/orders/process/sent", DEVICE)

        coupang = self._poll(headers)
        self.assertEqual(coupang["mode"], "sales_coupang_wing_metrics_cdp")
        self.assertEqual(coupang["status"], "CLAIMED")

        togle = self._poll(headers)
        self.assertEqual(togle["mode"], "sales_togle_product_stats_cdp")
        self.assertEqual(togle["status"], "CLAIMED")

    def test_scoped_collector_job_is_not_claimed_by_shared_worker_id(self) -> None:
        headers = _release_headers(*ONLINE_SALES_APPROVED)
        scoped_device = "settings-data-collection:192.168.0.50:browser-a"
        shared_worker = "settings-data-collection:192.168.0.50"
        self._create_collector_job("sales_togle_product_stats_cdp", "https://www.togle.io/app/orders/process/sent", scoped_device)

        shared = self._poll(headers, device=shared_worker)
        self.assertEqual(shared["status"], "EMPTY")
        self.assertIsNone(shared["job_id"])

        scoped = self._poll(headers, device=scoped_device)
        self.assertEqual(scoped["mode"], "sales_togle_product_stats_cdp")
        self.assertEqual(scoped["status"], "CLAIMED")

    def test_previous_host_agent_still_supports_online_sales_cdp_jobs(self) -> None:
        headers = _release_headers(*ONLINE_SALES_PREVIOUS_APPROVED)
        self._create_collector_job("sales_coupang_wing_metrics_cdp", "https://wing.coupang.com/tenants/business-insight/sales-analysis", DEVICE)
        self._create_collector_job("sales_togle_product_stats_cdp", "https://www.togle.io/app/orders/process/sent", DEVICE)

        coupang = self._poll(headers)
        self.assertEqual(coupang["mode"], "sales_coupang_wing_metrics_cdp")
        self.assertEqual(coupang["status"], "CLAIMED")

        togle = self._poll(headers)
        self.assertEqual(togle["mode"], "sales_togle_product_stats_cdp")
        self.assertEqual(togle["status"], "CLAIMED")

    def test_dom_host_agent_still_supports_online_sales_cdp_jobs(self) -> None:
        headers = _release_headers(*ONLINE_SALES_DOM_APPROVED)
        self._create_collector_job("sales_coupang_wing_metrics_cdp", "https://wing.coupang.com/tenants/business-insight/sales-analysis", DEVICE)
        self._create_collector_job("sales_togle_product_stats_cdp", "https://www.togle.io/app/orders/process/sent", DEVICE)

        coupang = self._poll(headers)
        self.assertEqual(coupang["mode"], "sales_coupang_wing_metrics_cdp")
        self.assertEqual(coupang["status"], "CLAIMED")

        togle = self._poll(headers)
        self.assertEqual(togle["mode"], "sales_togle_product_stats_cdp")
        self.assertEqual(togle["status"], "CLAIMED")

    def test_wait_fix_host_agent_still_supports_online_sales_cdp_jobs(self) -> None:
        headers = _release_headers(*ONLINE_SALES_WAIT_APPROVED)
        self._create_collector_job("sales_coupang_wing_metrics_cdp", "https://wing.coupang.com/tenants/business-insight/sales-analysis", DEVICE)

        coupang = self._poll(headers)
        self.assertEqual(coupang["mode"], "sales_coupang_wing_metrics_cdp")
        self.assertEqual(coupang["status"], "CLAIMED")

    # 7: agent swapped to a legacy build while the job waits -> re-checked at dispatch
    def test_agent_change_while_queued_is_rechecked_at_dispatch(self) -> None:
        self._poll(APPROVED_HEADERS)
        out = self._run_visit()
        self.assertTrue(out["result"]["queued"])
        collector_job_id = out["result"]["collector_job"]["job_id"]

        legacy = self._poll(LEGACY_HEADERS)
        self.assertEqual(legacy["status"], "EMPTY")
        self.assertIsNone(legacy["job_id"])
        with SessionLocal() as s:
            row = s.query(CollectionJobRun).filter(CollectionJobRun.job_id == out["job"]["job_id"]).one()
            self.assertEqual(row.status, "SKIPPED")
            self.assertEqual(row.error, "UNSUPPORTED_AGENT_CAPABILITY")
            self.assertIn('"stage": "dispatch"', row.detail_json)
        self._assert_collector_job_skipped(collector_job_id)
        self.assertEqual(self._poll(APPROVED_HEADERS)["status"], "EMPTY")

    # 2: legacy agent keeps receiving its existing collector jobs
    def test_legacy_agent_still_receives_existing_jobs(self) -> None:
        self._create_collector_job("page_metrics", "https://smartstore.naver.com/example/products/1001")
        job = self._poll(LEGACY_HEADERS)
        self.assertEqual(job["mode"], "page_metrics")
        self.assertEqual(job["status"], "CLAIMED")

    def test_legacy_agent_skips_visit_job_and_takes_next_supported_job(self) -> None:
        self._create_collector_job("store_visit_path_cdp", VISIT_URL)
        self._create_collector_job("purchase_keywords_cdp", "https://sell.smartstore.naver.com/#/bizadvisor/purchase")
        job = self._poll(LEGACY_HEADERS)
        self.assertEqual(job["mode"], "purchase_keywords_cdp")
        self.assertNotIn("store_visit_path_cdp", self._queued_modes())

    # 8: visit job injected through the raw collector API is still never delivered to a legacy agent
    def test_direct_api_visit_job_is_not_dispatched_to_legacy_agent(self) -> None:
        created = self._create_collector_job("store_visit_path_cdp", VISIT_URL)
        self.assertEqual(self._poll(LEGACY_HEADERS)["status"], "EMPTY")
        self._assert_collector_job_skipped(created["job_id"])
        self.assertEqual(self._poll(APPROVED_HEADERS)["status"], "EMPTY")

    def test_untargeted_visit_job_waits_for_capable_worker(self) -> None:
        created = self._create_collector_job("store_visit_path_cdp", VISIT_URL, device=None)
        self.assertEqual(self._poll(LEGACY_HEADERS)["status"], "EMPTY")
        self.assertIn("store_visit_path_cdp", self._queued_modes())
        job = self._poll(APPROVED_HEADERS)
        self.assertEqual(job["job_id"], created["job_id"])

    # 9: results for a visit job are refused unless sent by an approved release (no page-metrics substitute)
    def test_visit_job_results_from_legacy_agent_are_refused(self) -> None:
        created = self._create_collector_job("store_visit_path_cdp", VISIT_URL)
        body = {"results": [{"url": VISIT_URL, "ok": True, "metrics": {"title": "page", "review_count": 1}}]}
        for path in ("results", "partial-results"):
            res = self.client.post(
                f"/search-rank/page-metrics/local-collector/jobs/{created['job_id']}/{path}", json=body, headers=LEGACY_HEADERS
            )
            self.assertEqual(res.status_code, 409, msg=res.text)
            self.assertEqual(res.json()["detail"], "UNSUPPORTED_AGENT_CAPABILITY")

    # 7 / schedule + retry paths share the same guard
    def test_schedule_and_retry_paths_are_blocked_for_legacy_agent(self) -> None:
        self._poll(LEGACY_HEADERS)
        for mode, payload in (
            ("schedule", main.CollectionRunPayload(mode="schedule")),
            ("retry_incomplete", main.CollectionRunPayload(mode="retry_incomplete", retry_incomplete=True)),
        ):
            with self.subTest(mode=mode):
                out = main._collection_run_task("store_visit_path", payload, run_mode=mode)
                self._assert_capability_skip(out)

    # 6: run-all reports partial execution instead of silently dropping the visit task
    def test_run_all_reports_capability_skip_as_partial(self) -> None:
        self._poll(LEGACY_HEADERS)
        with patch.object(main, "_collection_run_all_task_ids", return_value=["store_visit_path"]):
            res = self.client.post("/collection/run-all", json={"date_from": "2026-10-01", "date_to": "2026-10-01", "collector_device_id": DEVICE})
        self.assertEqual(res.status_code, 200, msg=res.text)
        body = res.json()
        self.assertTrue(body["partial"])
        self.assertEqual(body["capability_skipped_task_ids"], ["store_visit_path"])
        self.assertEqual(body["capability_skipped_reason"], "UNSUPPORTED_AGENT_CAPABILITY")
        self.assertFalse(body["retry"]["attempted"])
        self.assertNotIn("store_visit_path_cdp", self._queued_modes())

    def test_browser_event_without_release_does_not_erase_worker_release(self) -> None:
        self._poll(APPROVED_HEADERS)
        res = self.client.post(
            "/search-rank/page-metrics/local-collector/prototype-events",
            json={"job_id": "", "device_id": DEVICE, "url": "", "status": "READY", "note": "browser"},
        )
        self.assertEqual(res.status_code, 200, msg=res.text)
        self.assertTrue(self._run_visit()["result"]["queued"])

    def test_stale_release_record_is_treated_as_unknown(self) -> None:
        self._poll(APPROVED_HEADERS)
        with main.COLLECTOR_AGENT_RELEASES_LOCK:
            main.COLLECTOR_AGENT_RELEASES_SEEN[DEVICE]["seen_at"] = time.time() - main.COLLECTOR_AGENT_RELEASE_SEEN_TTL_SECONDS - 5
        out = self._run_visit()
        self._assert_capability_skip(out)
        self.assertEqual(out["result"]["agent_capability"]["reason"], "agent_release_unknown")


class CollectorCapabilityAuthTest(unittest.TestCase):
    # 6: authentication still runs before any capability decision
    def setUp(self) -> None:
        os.environ["REQUIRE_FIREBASE_AUTH"] = "1"
        os.environ["AUTH_TEST_MODE"] = "1"
        os.environ["FIREBASE_PROJECT_ID"] = "test-project"
        self.client = TestClient(main.app)

    def tearDown(self) -> None:
        for key in ("REQUIRE_FIREBASE_AUTH", "AUTH_TEST_MODE", "FIREBASE_PROJECT_ID"):
            os.environ.pop(key, None)

    def test_release_headers_without_auth_are_rejected(self) -> None:
        res = self.client.get(f"/search-rank/page-metrics/local-collector/jobs/next?device_id={DEVICE}", headers=APPROVED_HEADERS)
        self.assertEqual(res.status_code, 401, msg=res.text)

    def test_wrong_collector_token_is_rejected(self) -> None:
        res = self.client.get(
            f"/search-rank/page-metrics/local-collector/jobs/next?device_id={DEVICE}",
            headers={**APPROVED_HEADERS, "X-Analytics-Collector-Token": "wrong"},
        )
        self.assertEqual(res.status_code, 401, msg=res.text)


if __name__ == "__main__":
    unittest.main()

