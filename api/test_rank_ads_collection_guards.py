import json
import os
import unittest
from datetime import date, datetime
from pathlib import Path

os.environ.setdefault("ANALYTICS_TESTING", "1")

import main  # noqa: E402
from db import CollectionJobRun, SessionLocal, init_db  # noqa: E402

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

    def test_no_product_cards_triggers_block_reason(self) -> None:
        job = _job("r3", "rank_openapi", status="PARTIAL", run_mode="schedule", d0=self.T, d1=self.T, started=datetime(2026, 11, 24, 5), rows=0, error="failed_keywords=3 stopped=mobile_search_no_product_cards consecutive=3")
        self.assertEqual(main._rank_openapi_block_reason_from_job(job), "shopping_rank_blocked_or_unreadable")


HOST_AGENT_PATH = Path(main.__file__).resolve().parent.parent / "tools" / "host-agent.ps1"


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
        m = re.search(r"const isLexicalThemeSource = \(v\) => /(.+?)/i\.test", text)
        self.assertIsNotNone(m)
        pattern = re.compile(m.group(1), re.I)
        for value in ("lexical", "lex:1", "lex:56"):
            self.assertTrue(pattern.match(value), value)
        for value in ("", "ad", "lexicalx", "plex:1"):
            self.assertFalse(pattern.match(value), value)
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
