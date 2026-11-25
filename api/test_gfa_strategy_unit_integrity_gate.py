import json
import os
import unittest
from datetime import date, datetime
from unittest.mock import MagicMock, patch

os.environ.setdefault("ANALYTICS_TESTING", "1")

import main  # noqa: E402
from db import CollectionJobRun, NaverGfaDaily, SessionLocal, init_db  # noqa: E402

T = date(2026, 11, 24)
SRC = {
    "CREATIVE": "gfa_report_upload_conversion_creative",
    "CAMPAIGN": "gfa_report_upload_conversion_campaign",
    "ASSET_GROUP": "gfa_report_upload_conversion_asset_group",
}


def _row(unit: str, creative_id: str, n: int = 0, d: date = T) -> NaverGfaDaily:
    return NaverGfaDaily(
        date=d,
        campaign_id="496745",
        adgroup_id="" if unit == "CAMPAIGN" else "1892379",
        creative_id=creative_id,
        placement=f"p{n}",
        audience="a",
        source=SRC[unit],
        collected_at=datetime(2026, 11, 25, 6, 0),
    )


def _job(job_id: str, status: str, hour: int, *, d: date = T, finished: bool = True) -> CollectionJobRun:
    started = datetime(2026, 11, 25, hour, 0)
    return CollectionJobRun(
        job_id=job_id,
        task_id="gfa_performance_daily",
        run_mode="manual",
        source_type="host_cdp",
        status=status,
        target_date=d,
        date_from=d,
        date_to=d,
        rows_written=0,
        detail_json=json.dumps({}),
        started_at=started,
        finished_at=started if finished else None,
    )


def _missing_from_rows(db, d0, d1, **_kwargs):
    units = {main._gfa_source_to_unit(s) for (s,) in db.query(NaverGfaDaily.source).filter(NaverGfaDaily.date == d0).distinct().all()}
    missing = set(main.GFA_REPORT_REQUIRED_UNITS) - units
    return {d0: missing} if missing else {}


class GfaStrategyUnitIntegrityGateTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        with SessionLocal() as db:
            db.query(NaverGfaDaily).delete()
            db.query(CollectionJobRun).delete()
            db.commit()
        self._patch = patch.object(main, "_collection_gfa_performance_missing_units", side_effect=_missing_from_rows)
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        with SessionLocal() as db:
            db.query(NaverGfaDaily).delete()
            db.query(CollectionJobRun).delete()
            db.commit()

    def _add(self, *objs) -> None:
        with SessionLocal() as db:
            db.add_all(list(objs))
            db.commit()

    def _normal_rows(self) -> list:
        return [
            _row("CREATIVE", "15009844", 1),
            _row("CREATIVE", "15009844", 2),
            _row("CAMPAIGN", "__campaign__:496745", 1),
            _row("ASSET_GROUP", "__asset_group__:1892379", 1),
        ]

    def _integrity(self) -> dict:
        with SessionLocal() as db:
            return main._gfa_strategy_daily_unit_integrity(db, T)

    def test_normal_day_with_success_job_passes(self) -> None:
        self._add(*self._normal_rows(), _job("j1", "SUCCESS", 6))
        out = self._integrity()
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["latestPerformanceJob"]["status"], "SUCCESS")

    def test_wrong_unit_rows_like_20261124_incident_are_blocked(self) -> None:
        self._add(
            _row("CAMPAIGN", "15009844", 1),
            _row("ASSET_GROUP", "__campaign__:496745", 1),
            _row("ASSET_GROUP", "__campaign__:1369060", 2),
            _job("j1", "PARTIAL", 6),
        )
        out = self._integrity()
        self.assertFalse(out["ok"])
        self.assertIn("gfa_required_report_unit_missing=CREATIVE", out["reasons"])
        self.assertEqual(out["unitShapeMismatch"], {"ASSET_GROUP": 2, "CAMPAIGN": 1})
        self.assertIn("gfa_performance_latest_job_partial", out["reasons"])

    def test_campaign_report_saved_as_asset_group_like_nas_20261123_is_blocked(self) -> None:
        rows = [r for r in self._normal_rows() if r.source != SRC["ASSET_GROUP"]]
        wrong = [_row("ASSET_GROUP", f"__asset_group__:{cid}", i) for i, cid in enumerate(("1369060", "1701598", "496745"))]
        for r in wrong:
            r.adgroup_id = ""
        self._add(*rows, *wrong, _job("j1", "SUCCESS", 9))
        out = self._integrity()
        self.assertFalse(out["ok"])
        self.assertEqual(out["unitShapeMismatch"], {"ASSET_GROUP": 3})

    def test_asset_group_report_with_some_empty_adgroup_rows_is_not_blocked(self) -> None:
        extra = _row("ASSET_GROUP", "__asset_group__:", 9)
        extra.adgroup_id = ""
        self._add(*self._normal_rows(), extra, _job("j1", "SUCCESS", 6))
        self.assertTrue(self._integrity()["ok"])

    def test_missing_unit_without_no_data_marker_is_collection_failure(self) -> None:
        rows = [r for r in self._normal_rows() if r.source != SRC["ASSET_GROUP"]]
        self._add(*rows, _job("j1", "SUCCESS", 6))
        out = self._integrity()
        self.assertFalse(out["ok"])
        self.assertEqual(out["missingUnits"], ["ASSET_GROUP"])

    def test_confirmed_no_data_marker_counts_as_normal_zero(self) -> None:
        rows = [r for r in self._normal_rows() if r.source != SRC["ASSET_GROUP"]]
        self._add(*rows, _row("ASSET_GROUP", "__no_data__:asset_group", 0), _job("j1", "SUCCESS", 6))
        out = self._integrity()
        self.assertTrue(out["ok"], out)

    def test_partial_job_blocks_until_later_success(self) -> None:
        self._add(*self._normal_rows(), _job("j1", "PARTIAL", 6))
        self.assertFalse(self._integrity()["ok"])
        self._add(_job("j2", "SUCCESS", 11))
        self.assertTrue(self._integrity()["ok"])

    def test_active_job_for_target_date_blocks(self) -> None:
        self._add(*self._normal_rows(), _job("j1", "SUCCESS", 6), _job("j2", "QUEUED", 10, finished=False))
        out = self._integrity()
        self.assertFalse(out["ok"])
        self.assertIn("gfa_performance_job_active", out["reasons"])

    def test_other_date_job_failure_does_not_block_target_date(self) -> None:
        self._add(*self._normal_rows(), _job("j1", "SUCCESS", 6), _job("j2", "FAILED", 10, d=date(2026, 11, 25)))
        self.assertTrue(self._integrity()["ok"])

    def test_readiness_includes_unit_integrity(self) -> None:
        self._add(_row("CAMPAIGN", "15009844", 1), _job("j1", "PARTIAL", 6))
        with SessionLocal() as db:
            out = main._gfa_strategy_daily_source_readiness(db, T)
        self.assertFalse(out["ready"])
        self.assertFalse(out["unitIntegrity"]["ok"])


class GfaStrategyBatchGateTest(unittest.TestCase):
    def _run(self, *, ready: bool, existing: object | None) -> tuple[dict, MagicMock]:
        latest = MagicMock()
        latest.as_of_date = date(2026, 11, 23)
        latest.period_start = date(2023, 1, 1)
        latest.snapshot_id = "snap_1123"
        session = MagicMock()
        with patch.object(main, "_gfa_strategy_latest_published_snapshot", return_value=latest), \
             patch.object(main, "_gfa_strategy_latest_source_date", return_value=T), \
             patch.object(main, "_gfa_analysis_fingerprint", return_value="fp"), \
             patch.object(main, "_gfa_strategy_daily_source_readiness", return_value={"ready": ready, "unitIntegrity": {"ok": ready}}), \
             patch.object(main, "_gfa_strategy_existing_daily_snapshot", return_value=existing), \
             patch.object(main, "_gfa_strategy_snapshot_to_response", return_value={}), \
             patch.object(main, "_gfa_strategy_publish_pointer") as publish:
            out = main._gfa_run_strategy_daily_batch(session, {"trigger_source": "MANUAL"})
        return out, publish

    def test_not_ready_holds_and_keeps_pointer_even_if_same_fingerprint_snapshot_exists(self) -> None:
        bad = MagicMock()
        bad.snapshot_id = "snap_bad_1124"
        bad.payload_json = "{}"
        out, publish = self._run(ready=False, existing=bad)
        self.assertEqual(out["status"], "HOLD_GFA_STRATEGY_DAILY_SOURCE_READINESS")
        self.assertTrue(out["previous_pointer_preserved"])
        publish.assert_not_called()

    def test_ready_day_republishes_existing_snapshot_as_before(self) -> None:
        good = MagicMock()
        good.snapshot_id = "snap_good_1124"
        good.payload_json = "{}"
        out, publish = self._run(ready=True, existing=good)
        self.assertEqual(out["snapshots"][0]["status"], "ALREADY_PUBLISHED")
        publish.assert_called_once()


if __name__ == "__main__":
    unittest.main()
