import json
import os
import unittest
from datetime import date, datetime, timedelta
from unittest import mock
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ.setdefault("ANALYTICS_TESTING", "1")

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
from db import CollectionJobEvent, CollectionJobRun, SessionLocal, init_db  # noqa: E402

SEARCHWORD = "naver_ad_searchword_daily"
D = date(2026, 11, 23)


def _job(job_id: str, task_id: str, *, status: str, run_mode: str, d0: date, d1: date, started: datetime, rows: int | None, detail: dict | None = None, error: str | None = None) -> CollectionJobRun:
    return CollectionJobRun(
        job_id=job_id,
        task_id=task_id,
        run_mode=run_mode,
        source_type="server_api",
        status=status,
        target_date=d1,
        date_from=d0,
        date_to=d1,
        rows_written=rows,
        detail_json=json.dumps(detail or {}),
        error=error,
        started_at=started,
        finished_at=started,
    )


class AdsDailySkipExistingConfirmedEmptyTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        with SessionLocal() as db:
            db.query(CollectionJobRun).delete()
            db.commit()

    tearDown = setUp

    def _persisted(self) -> dict:
        return {
            "date_from": D.isoformat(),
            "date_to": D.isoformat(),
            "checked_tables": ["naver_ad_keyword_daily", SEARCHWORD, "naver_ad_creative_daily"],
            "rows_total": 17,
            "rows_by_table": {"naver_ad_keyword_daily": 10, SEARCHWORD: 0, "naver_ad_creative_daily": 7},
            "empty_tables": [SEARCHWORD],
            "missing_tables": [SEARCHWORD],
            "empty_dates_by_table": {SEARCHWORD: [D.isoformat()]},
            "missing_dates_by_table": {SEARCHWORD: [D.isoformat()]},
        }

    def _seed_schedule_confirmed(self) -> None:
        detail = {
            "date_from": "2026-11-19",
            "date_to": D.isoformat(),
            "normal_empty_tables": [SEARCHWORD],
            "report_completion_by_kind": {"keyword": True, "searchword": True, "creative": True},
            "db_persistence": {
                "normal_empty_tables": [SEARCHWORD],
                "report_completion_by_kind": {"keyword": True, "searchword": True, "creative": True},
                "completion_verified": True,
                "verification_reason": "ads_daily_report_completion_verified",
            },
        }
        with SessionLocal() as db:
            db.add(_job("ads-sched", "ads_daily", status="SUCCESS", run_mode="schedule", d0=date(2026, 11, 19), d1=D, started=datetime(2026, 11, 23, 20, 40), rows=51, detail=detail))
            db.commit()

    def test_manual_skip_existing_run_uses_prior_confirmed_empty_searchword(self) -> None:
        self._seed_schedule_confirmed()
        persisted = self._persisted()
        with SessionLocal() as db:
            tables = main._collection_ads_daily_prior_confirmed_empty_tables(db, persisted, set())
        self.assertEqual(tables, [SEARCHWORD])
        persisted["normal_empty_tables"] = tables
        persisted["report_completion_by_kind"] = {"creative": True}
        status, error = main._collection_apply_persistence_status("ads_daily", "SUCCESS", 7, persisted)
        self.assertEqual((status, error), ("SUCCESS", None))

    def test_without_prior_confirmation_stays_partial(self) -> None:
        persisted = self._persisted()
        with SessionLocal() as db:
            tables = main._collection_ads_daily_prior_confirmed_empty_tables(db, persisted, set())
        self.assertEqual(tables, [])
        status, error = main._collection_apply_persistence_status("ads_daily", "SUCCESS", 7, persisted)
        self.assertEqual(status, "PARTIAL")
        self.assertEqual(error, f"empty_target_tables={SEARCHWORD}")


class RankOpenapiAnomalyRetryTest(unittest.TestCase):
    T = date(2026, 11, 24)
    ANOMALY = "rank_exposure_anomaly exposed=0,baseline=185,baseline_date=2026-11-23,drop=100.00%"

    def setUp(self) -> None:
        init_db()
        with SessionLocal() as db:
            db.query(CollectionJobRun).delete()
            db.commit()

    tearDown = setUp

    def _add(self, job_id: str, status: str, hour: int, rows: int | None, error: str | None = None) -> None:
        with SessionLocal() as db:
            db.add(_job(job_id, "rank_openapi", status=status, run_mode="schedule", d0=self.T, d1=self.T, started=datetime(2026, 11, 24, hour, 0), rows=rows, error=error))
            db.commit()

    def test_empty_retry_success_does_not_clear_anomaly(self) -> None:
        self._add("r1", "PARTIAL", 5, 679, self.ANOMALY)
        self._add("r2", "SUCCESS", 9, None)
        with SessionLocal() as db:
            self.assertTrue(main._rank_openapi_latest_run_has_exposure_anomaly(db, self.T))
            self.assertEqual(main._rank_openapi_failed_dates(db, date_from=self.T, date_to=self.T), [self.T])

    def test_saved_recollection_clears_failed_date(self) -> None:
        self._add("r1", "PARTIAL", 5, 679, self.ANOMALY)
        self._add("r2", "SUCCESS", 10, 679)
        with SessionLocal() as db:
            self.assertFalse(main._rank_openapi_latest_run_has_exposure_anomaly(db, self.T))
            self.assertEqual(main._rank_openapi_failed_dates(db, date_from=self.T, date_to=self.T), [])

    def test_failure_after_success_marks_failed(self) -> None:
        self._add("r1", "SUCCESS", 5, 679)
        self._add("r2", "FAILED", 10, 0, "failed=1")
        with SessionLocal() as db:
            self.assertEqual(main._rank_openapi_failed_dates(db, date_from=self.T, date_to=self.T), [self.T])

    def _history_statuses(self) -> dict[str, str | None]:
        history = main.ProductRankHistory(
            dates=[self.T],
            series=[
                main.ProductRankSeries(keyword="미노출키워드", series=[main.ProductRankPoint(date=self.T, rank=0)]),
                main.ProductRankSeries(keyword="노출키워드", series=[main.ProductRankPoint(date=self.T, rank=5)]),
            ],
        )
        with SessionLocal() as db:
            out = main._attach_rank_failure_dates(history, db, date_from=self.T, date_to=self.T)
        return {s.keyword: s.series[0].status for s in out.series} | {"__failed__": ",".join(d.isoformat() for d in out.failed_dates or [])}

    def test_partial_day_keeps_saved_zero_rank_as_not_exposed(self) -> None:
        self._add("r1", "PARTIAL", 18, 674, None)
        self._add("r2", "PARTIAL", 21, 0, "failed=1")
        st = self._history_statuses()
        self.assertEqual(st["__failed__"], self.T.isoformat())
        self.assertIsNone(st["미노출키워드"])
        self.assertIsNone(st["노출키워드"])

    def test_exposure_anomaly_rows_mark_zero_rank_unreliable(self) -> None:
        self._add("r1", "PARTIAL", 5, 679, self.ANOMALY)
        self._add("r2", "FAILED", 14, 0, "no_db_rows_saved")
        st = self._history_statuses()
        self.assertEqual(st["미노출키워드"], "collection_failed")
        self.assertIsNone(st["노출키워드"])

    def test_saved_recollection_after_anomaly_restores_not_exposed(self) -> None:
        self._add("r1", "PARTIAL", 5, 679, self.ANOMALY)
        self._add("r2", "PARTIAL", 18, 674, None)
        st = self._history_statuses()
        self.assertEqual(st["__failed__"], self.T.isoformat())
        self.assertIsNone(st["미노출키워드"])

    def test_no_product_cards_triggers_block_reason(self) -> None:
        job = _job("r3", "rank_openapi", status="PARTIAL", run_mode="schedule", d0=self.T, d1=self.T, started=datetime(2026, 11, 24, 5), rows=0, error="failed_keywords=3 stopped=mobile_search_no_product_cards consecutive=3")
        self.assertEqual(main._rank_openapi_block_reason_from_job(job), "shopping_rank_blocked_or_unreadable")


HOST_AGENT_PATH = Path(main.__file__).resolve().parent.parent / "tools" / "host-agent.ps1"


class RankCaptchaConfirmedResumeTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        with SessionLocal() as db:
            db.query(CollectionJobEvent).delete()
            db.query(CollectionJobRun).delete()
            db.commit()

    tearDown = setUp

    def _seed_block(self, job_id: str, *, minutes_ago: int, error: str, detail: dict | None = None) -> None:
        finished = datetime.now(ZoneInfo("Asia/Seoul")).replace(tzinfo=None) - timedelta(minutes=minutes_ago)
        today = main._today_kst()
        with SessionLocal() as db:
            db.add(_job(job_id, "rank_openapi", status="FAILED", run_mode="manual", d0=today, d1=today, started=finished, rows=0, detail=detail, error=error))
            db.commit()

    def _seed_keyword_reads(self, job_id: str, *, minutes_ago: int, count: int, cards: int = 40) -> None:
        base = datetime.now(ZoneInfo("Asia/Seoul")).replace(tzinfo=None) - timedelta(minutes=minutes_ago)
        with SessionLocal() as db:
            for i in range(count):
                note = f"mobile_organic_keyword_done {i + 1}/359: rows=1 visible=0 ranked=0 cards={cards} source=next_data"
                db.add(
                    CollectionJobEvent(
                        job_id=job_id, task_id="rank_openapi", level="INFO", status="RUNNING", message="host agent progress",
                        detail_json=json.dumps({"note": note}), created_at=base + timedelta(seconds=10 * i),
                    )
                )
            db.commit()

    def _cooldown(self) -> dict | None:
        with SessionLocal() as db:
            return main._rank_openapi_cooldown_state(db, target_date=main._today_kst())

    def _run(self, *, mode: str = "retry_incomplete", confirmed: bool = True, role_error: int | None = None):
        def fake_role(request, *, minimum):
            if role_error:
                raise main.HTTPException(status_code=role_error, detail="forbidden")
            return ["ops_admin"]

        body = {"mode": mode, "force": False, "retry_incomplete": mode == "retry_incomplete", "captcha_resolved_confirmed": confirmed}
        with mock.patch.object(main, "require_role_level", side_effect=fake_role), mock.patch.object(
            main, "_collection_execute_task", return_value={"ok": True, "status": "SUCCESS", "rows_written": 0}
        ) as execute:
            res = TestClient(main.app).post("/collection/tasks/rank_openapi/run", json=body)
        return res, execute

    def _new_jobs(self, *existing: str) -> list[CollectionJobRun]:
        with SessionLocal() as db:
            return db.query(CollectionJobRun).filter(~CollectionJobRun.job_id.in_(list(existing))).all()

    def test_unattended_captcha_block_keeps_six_hour_cooldown(self) -> None:
        self._seed_block("cap1", minutes_ago=30, error="no_db_rows_saved", detail={"collector_job": {"error": "stopped=mobile_search_restricted_or_captcha"}})
        state = self._cooldown()
        assert state is not None
        self.assertEqual(state["block_kind"], "captcha")
        self.assertTrue(state["resolvable_by_admin_confirm"])
        self.assertGreater(state["remaining_seconds"], 5 * 3600)
        res, execute = self._run(confirmed=False)
        self.assertEqual(res.status_code, 409, msg=res.text)
        execute.assert_not_called()

    def test_admin_confirmed_manual_resume_runs_once_and_keeps_records(self) -> None:
        self._seed_block("cap_old", minutes_ago=60, error="mobile_search_restricted_or_captcha")
        self._seed_block("cap_new", minutes_ago=20, error="no_db_rows_saved", detail={"collector_job": {"error": "stopped=mobile_search_restricted_or_captcha"}})
        res, execute = self._run()
        self.assertEqual(res.status_code, 200, msg=res.text)
        execute.assert_called_once()
        jobs = self._new_jobs("cap_old", "cap_new")
        self.assertEqual(len(jobs), 1)
        with SessionLocal() as db:
            self.assertEqual(db.query(CollectionJobRun).filter(CollectionJobRun.job_id.in_(["cap_old", "cap_new"])).count(), 2)
            ev = db.query(CollectionJobEvent).filter(CollectionJobEvent.job_id == jobs[0].job_id, CollectionJobEvent.status == "CAPTCHA_RESOLVED_CONFIRMED").one()
            detail = json.loads(ev.detail_json)
        self.assertEqual(sorted(b["job_id"] for b in detail["ignored_blocks"]), ["cap_new", "cap_old"])
        self.assertEqual(detail["confirmer_roles"], ["ops_admin"])

    def test_schedule_never_uses_captcha_confirmation(self) -> None:
        self._seed_block("cap1", minutes_ago=30, error="mobile_search_restricted_or_captcha")
        res, execute = self._run(mode="schedule")
        self.assertEqual(res.status_code, 409, msg=res.text)
        execute.assert_not_called()
        self.assertIsNotNone(self._cooldown())

    def test_non_admin_confirmation_is_rejected(self) -> None:
        self._seed_block("cap1", minutes_ago=30, error="mobile_search_restricted_or_captcha")
        res, execute = self._run(role_error=403)
        self.assertEqual(res.status_code, 403, msg=res.text)
        execute.assert_not_called()
        self.assertEqual(self._new_jobs("cap1"), [])

    def test_http_restriction_without_later_normal_reads_stays_blocked_and_hides_confirm(self) -> None:
        self._seed_block("cap1", minutes_ago=20, error="mobile_search_restricted_or_captcha")
        self._seed_block("http1", minutes_ago=40, error="mobile_search_restricted_or_captcha http_418")
        state = self._cooldown()
        assert state is not None
        self.assertFalse(state["resolvable_by_admin_confirm"])
        self.assertEqual(state["admin_confirm_blocker"]["last_job_id"], "http1")
        self.assertIn("관리자 확인으로도 재개할 수 없습니다", state["message"])
        res, execute = self._run()
        self.assertEqual(res.status_code, 409, msg=res.text)
        self.assertEqual(res.json()["detail"]["block_kind"], "http_restriction")
        self.assertIn("HTTP 접근 제한", res.json()["detail"]["message"])
        execute.assert_not_called()

    def test_http_restriction_followed_by_normal_reads_is_resumable_by_admin(self) -> None:
        self._seed_block("http1", minutes_ago=190, error="mobile_search_restricted_or_captcha http_418")
        self._seed_block("cap1", minutes_ago=135, error="mobile_search_restricted_or_captcha")
        self._seed_keyword_reads("ok_job", minutes_ago=130, count=10)
        state = self._cooldown()
        assert state is not None
        self.assertEqual(state["block_kind"], "captcha")
        self.assertTrue(state["resolvable_by_admin_confirm"])
        res, execute = self._run()
        self.assertEqual(res.status_code, 200, msg=res.text)
        execute.assert_called_once()
        with SessionLocal() as db:
            self.assertEqual(db.query(CollectionJobRun).filter(CollectionJobRun.job_id.in_(["http1", "cap1"])).count(), 2)
            ev = db.query(CollectionJobEvent).filter(CollectionJobEvent.status == "CAPTCHA_RESOLVED_CONFIRMED").one()
            ignored = {b["job_id"]: b for b in json.loads(ev.detail_json)["ignored_blocks"]}
        self.assertEqual(set(ignored), {"http1", "cap1"})
        self.assertEqual(ignored["http1"]["normal_access_evidence"]["keywords_read"], 10)
        self.assertEqual(ignored["http1"]["normal_access_evidence"]["job_ids"], ["ok_job"])

    def test_too_few_or_empty_reads_are_not_normal_access_evidence(self) -> None:
        self._seed_block("http1", minutes_ago=60, error="mobile_search_restricted_or_captcha http_418")
        self._seed_keyword_reads("few", minutes_ago=50, count=2)
        self._seed_keyword_reads("empty", minutes_ago=40, count=5, cards=0)
        state = self._cooldown()
        assert state is not None
        self.assertFalse(state["resolvable_by_admin_confirm"])
        res, execute = self._run()
        self.assertEqual(res.status_code, 409, msg=res.text)
        execute.assert_not_called()

    def test_reads_before_http_restriction_do_not_count(self) -> None:
        self._seed_keyword_reads("before", minutes_ago=90, count=10)
        self._seed_block("http1", minutes_ago=60, error="mobile_search_restricted_or_captcha http_418")
        state = self._cooldown()
        assert state is not None
        self.assertFalse(state["resolvable_by_admin_confirm"])

    def test_new_captcha_after_confirmation_blocks_again(self) -> None:
        self._seed_block("cap_old", minutes_ago=60, error="mobile_search_restricted_or_captcha")
        confirmed_at = datetime.now(ZoneInfo("Asia/Seoul")) - timedelta(minutes=10)
        self._seed_block("cap_after", minutes_ago=1, error="mobile_search_restricted_or_captcha")
        with SessionLocal() as db:
            state = main._rank_openapi_cooldown_state(db, target_date=main._today_kst(), admin_confirmed_at=confirmed_at)
        assert state is not None
        self.assertEqual(state["last_job_id"], "cap_after")
        self.assertIn("새 캡차", state["message"])

    def test_new_http_restriction_after_confirmation_blocks_again(self) -> None:
        self._seed_block("http_old", minutes_ago=120, error="mobile_search_restricted_or_captcha http_418")
        self._seed_keyword_reads("ok_job", minutes_ago=100, count=10)
        confirmed_at = datetime.now(ZoneInfo("Asia/Seoul")) - timedelta(minutes=10)
        self._seed_block("http_new", minutes_ago=1, error="mobile_search_restricted_or_captcha http_429")
        with SessionLocal() as db:
            state = main._rank_openapi_cooldown_state(db, target_date=main._today_kst(), admin_confirmed_at=confirmed_at)
        assert state is not None
        self.assertEqual(state["last_job_id"], "http_new")


@unittest.skipUnless(HOST_AGENT_PATH.exists(), "tools/host-agent.ps1 is not part of the api image")
class HostAgentNoCardGuardSourceTest(unittest.TestCase):
    def test_host_agent_treats_no_product_cards_as_failure(self) -> None:
        text = HOST_AGENT_PATH.read_text(encoding="utf-8-sig", errors="ignore")
        self.assertIn("error: 'mobile_search_no_product_cards'", text)
        self.assertIn("if (allLexicalCardIds.size === 0)", text)
        self.assertIn("$noCardStopThreshold = 3", text)
        self.assertIn("[403, 418, 429].includes(navStatus)", text)
        self.assertIn("접속이\\s*일시적으로\\s*제한", text)
        self.assertIn('$keywordErr -like "*mobile_search_restricted_or_captcha*"', text)

    def test_host_agent_accepts_numbered_lexical_theme_source(self) -> None:
        import re

        text = HOST_AGENT_PATH.read_text(encoding="utf-8-sig", errors="ignore")
        m = re.search(r"const lexicalThemeToken = /(.+?)/i;", text)
        self.assertIsNotNone(m)
        self.assertIn("String(v || '').split(',').some((token) => lexicalThemeToken.test(token.trim()))", text)
        pattern = re.compile(m.group(1), re.I)

        def is_lexical(value: str) -> bool:
            return any(pattern.match(token.strip()) for token in value.split(","))

        for value in ("lexical", "lex:1", "lex:56", "lex:1,vec:1", "vec:3, lex:2"):
            self.assertTrue(is_lexical(value), value)
        for value in ("", "ad", "lexicalx", "plex:1", "vec:2", "vec:1,vec:2"):
            self.assertFalse(is_lexical(value), value)
        self.assertNotIn("all\\?)/i.test(name)", text)

    def _organic_block(self) -> str:
        text = HOST_AGENT_PATH.read_text(encoding="utf-8-sig", errors="ignore")
        start = text.index('if ($mode -eq "shopping_rank_mobile_organic_cdp")')
        end = text.index('if ($mode -eq "shopping_rank_cdp")', start)
        return text[start:end]

    def test_mobile_organic_searches_through_search_input_not_query_url(self) -> None:
        block = self._organic_block()
        self.assertIn("Invoke-MobileOrganicSearchSubmit -Page $page -Keyword $keyword", block)
        self.assertNotIn('search/all?query=" + [Uri]::EscapeDataString($keyword)', block)
        self.assertNotIn("Invoke-CdpNavigateOnPage -Page $page -url $url", block)
        self.assertNotIn("Ensure-CdpPageTarget -port $CdpPort -startUrl $url", block)

    def _fn(self, name: str) -> str:
        text = HOST_AGENT_PATH.read_text(encoding="utf-8-sig", errors="ignore")
        start = text.index("function " + name)
        end = text.index("\nfunction ", start + 10)
        return text[start:end]

    def test_first_keyword_of_each_session_enters_through_integrated_search(self) -> None:
        block = self._organic_block()
        self.assertIn("$sessionEntryDone = $false", block)
        entry = block.index("Invoke-MobileOrganicIntegratedSearchEntry -Page $page -Keyword $keyword")
        done = block.index("$sessionEntryDone = $true")
        submit = block.index("Invoke-MobileOrganicSearchSubmit -Page $page -Keyword $keyword")
        self.assertLess(entry, done)
        self.assertLess(done, submit)
        self.assertLess(block.index("$sessionEntryDone = $false"), block.index("foreach ($entry in $keywords)"))
        self.assertIn("agent={1}/{2} entry=integrated_search", block)

    def test_integrated_entry_clicks_shopping_tab_without_url_fallback(self) -> None:
        fn = self._fn("Invoke-MobileOrganicIntegratedSearchEntry")
        self.assertIn("Invoke-CdpNavigateOnPage -Page $Page -url $script:MobileOrganicEntryUrl", fn)
        self.assertEqual(fn.count("Invoke-CdpNavigateOnPage"), 1)
        self.assertIn("Invoke-MobileOrganicSearchSubmit -Page $Page -Keyword $Keyword", fn)
        self.assertIn("compact(a.innerText) !== '쇼핑'", fn)
        self.assertIn("u.hostname === 'msearch.shopping.naver.com'", fn)
        self.assertIn("normalize(u.searchParams.get('query')) === normalize(expected)", fn)
        self.assertIn("reason: 'mobile_entry_shopping_tab_not_found'", fn)
        self.assertIn("reason: 'mobile_search_restricted_or_captcha'", fn)
        self.assertIn("[403, 418, 429].includes(navStatus)", fn)
        self.assertIn("Invoke-CdpTrustedMouseClickOnPage -Page $Page -X ([double](Get-MetricValue $tab \"x\"))", fn)
        self.assertNotIn("search/all?query=", fn)

    def test_integrated_entry_failure_stops_collection(self) -> None:
        block = self._organic_block()
        self.assertIn('throw ("mobile_entry_failed " + $entryReason)', block)
        self.assertIn('if ((Get-MetricValue $entryResult "fatal") -eq $true) { throw $entryReason }', block)
        stop = block.index('$keywordErr -like "mobile_entry_failed*"')
        self.assertLess(block.index('$keywordErr -like "*mobile_search_restricted_or_captcha*"'), stop)
        self.assertLess(stop, block.index("$consecutiveSearchFailures += 1"))

    def test_search_submit_refinds_real_input_behind_fake_search_box(self) -> None:
        fn = self._fn("Invoke-MobileOrganicSearchSubmit")
        self.assertIn("const onTop = (el) =>", fn)
        self.assertIn("visible(el) && onTop(el)", fn)
        refocus = fn.index("$focusExpression")
        self.assertLess(refocus, fn.index("Set-CdpFocusedInputTextOnPage -Page $Page -Text $Keyword"))

    def test_search_submit_checks_typed_keyword_and_stops_on_captcha(self) -> None:
        text = HOST_AGENT_PATH.read_text(encoding="utf-8-sig", errors="ignore")
        start = text.index("function Invoke-MobileOrganicSearchSubmit")
        end = text.index("\nfunction ", start + 10)
        fn = text[start:end]
        self.assertIn("reason: 'mobile_search_restricted_or_captcha'", fn)
        self.assertIn("[403, 418, 429].includes(navStatus)", fn)
        self.assertIn("mobile_search_input_value_mismatch", fn)
        self.assertLess(fn.index("mobile_search_input_value_mismatch"), fn.index("Submit-CdpFocusedInputOnPage -Page $Page"))
        self.assertNotIn("Wait-HostChromeHumanActionOrCancel", fn)

    def test_mobile_organic_rejects_stale_or_different_search_data(self) -> None:
        block = self._organic_block()
        self.assertIn("error: 'mobile_search_stale_result_data'", block)
        self.assertIn("router.components[router.route]", block)
        self.assertIn("blobs.length = 0;", block)
        self.assertIn("error: 'mobile_search_param_mismatch'", block)
        self.assertIn("String(searchParam.sort) !== 'rel'", block)
        self.assertIn("Number(searchParam.pagingIndex || 1) !== 1", block)
        self.assertIn("const ready = isSearchUrl && queryMatches && dataFresh", block)
        self.assertIn("normalize(new URL(name).searchParams.get('query')) === normalize(plan.keyword)", block)

    def test_mobile_organic_stops_after_repeated_search_ui_failures(self) -> None:
        block = self._organic_block()
        self.assertIn("$searchFailureStopThreshold = 3", block)
        self.assertIn("mobile_search_ui_failed consecutive=", block)
        self.assertIn('$keywordErr -like "*mobile_search_restricted_or_captcha*"', block)
        self.assertLess(block.index('$keywordErr -like "*mobile_search_restricted_or_captcha*"'), block.index("$consecutiveSearchFailures += 1"))


if __name__ == "__main__":
    unittest.main()
