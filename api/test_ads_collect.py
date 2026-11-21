import os
import json
import unittest
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


class AdsCollectTest(unittest.TestCase):
    def _clear_searchad_caches(self) -> None:
        import sys

        main_mod = sys.modules.get("main")
        if main_mod is None:
            return
        for name in (
            "_SEARCHAD_META_CACHE",
            "_SEARCHAD_META_LIGHT_CACHE",
            "_SEARCHAD_KEYWORDS_BY_ADGROUP_CACHE",
            "_SEARCHAD_ADS_BY_ADGROUP_CACHE",
        ):
            cache = getattr(main_mod, name, None)
            if isinstance(cache, dict):
                cache.clear()

    def setUp(self) -> None:
        self._clear_searchad_caches()

    def tearDown(self) -> None:
        self._clear_searchad_caches()

    @patch.dict(
        os.environ,
        {
            "NAVER_AD_API_KEY": "adkey",
            "NAVER_AD_API_SECRET": "adsec",
            "NAVER_AD_CUSTOMER_ID": "1234567",
            "NAVER_AD_API_BASE": "https://api.searchad.naver.com",
        },
        clear=False,
    )
    @patch("main.upsert_searchword_daily_from_df")
    @patch("main.upsert_keyword_daily_from_df")
    @patch("main.requests.get")
    @patch("main.requests.post")
    def test_collect_searchad_daily_keyword_and_searchword(
        self,
        mock_post: MagicMock,
        mock_get: MagicMock,
        mock_upsert_kw: MagicMock,
        mock_upsert_sw: MagicMock,
    ) -> None:
        """
        - /stat-reports(키워드/검색어) 호출 결과를 캠페인/광고그룹/키워드명으로 매핑하고
          DB upsert 함수에 DataFrame을 전달하는지 검증한다.
        """
        from main import _collect_searchad_daily

        job_to_download: dict[str, str] = {
            "job-ad": "/download-ad",
            "job-conv": "/download-conv",
            "job-search": "/download-search",
        }

        # --- GET: /ncc/campaigns, /ncc/adgroups, /ncc/keywords, /stat-reports/{id}, downloadUrl ---
        def get_side_effect(url: str, *args, **kwargs):
            # Naver SearchAd는 base+uri 형태로 호출될 수 있음
            if url.endswith("/ncc/campaigns"):
                r = MagicMock()
                r.status_code = 200
                r.json.return_value = [{"nccCampaignId": "cmp-1", "name": "CAMP1"}]
                return r
            if url.endswith("/ncc/adgroups"):
                r = MagicMock()
                r.status_code = 200
                r.json.return_value = [{"nccAdgroupId": "grp-1", "nccCampaignId": "cmp-1", "name": "GRP1"}]
                return r
            if url.endswith("/ncc/keywords"):
                # query param nccAdgroupId=grp-1
                r = MagicMock()
                r.status_code = 200
                r.json.return_value = [{"nccKeywordId": "kwd-1", "keyword": "헤나"}]
                return r

            # poll/download (단순화): status=BUILT + downloadUrl 제공
            if "/stat-reports/" in url and not url.endswith("/download-ad") and not url.endswith("/download-conv") and not url.endswith("/download-search"):
                r = MagicMock()
                r.status_code = 200
                job_id = url.rsplit("/", 1)[-1]
                r.json.return_value = {"status": "BUILT", "downloadUrl": job_to_download.get(job_id, "/download-ad")}
                return r

            if url.endswith("/download-ad"):
                # AD(14 columns): (unused), device, impressions, clicks, cost(ex VAT), (unused), (unused)
                r = MagicMock()
                r.status_code = 200
                r.text = "\t".join(
                    [
                        "20251210",
                        "1234567",
                        "cmp-1",
                        "grp-1",
                        "kwd-1",
                        "nad-x",
                        "biz-x",
                        "0",
                        "P",
                        "100",
                        "10",
                        "1000",
                        "0",
                        "0",
                    ]
                )
                return r

            if url.endswith("/download-conv"):
                # AD_CONVERSION(13 columns): convType 기반
                r = MagicMock()
                r.status_code = 200
                r.text = "\t".join(
                    [
                        "20251210",
                        "1234567",
                        "cmp-1",
                        "grp-1",
                        "kwd-1",
                        "nad-x",
                        "biz-x",
                        "0",
                        "P",
                        "0",
                        "purchase",
                        "1",
                        "5000",
                    ]
                )
                return r

            if url.endswith("/download-search"):
                # SEARCH도 내부 파서/DF 변환만 타는지 확인(단순 1행)
                r = MagicMock()
                r.status_code = 200
                r.text = "\t".join(
                    [
                        "20251210",
                        "1234567",
                        "cmp-1",
                        "grp-1",
                        "kwd-1",
                        "nad-x",
                        "biz-x",
                        "0",
                        "P",
                        "100",
                        "10",
                        "1000",
                        "0",
                        "0",
                    ]
                )
                return r

            # unknown
            r = MagicMock()
            r.status_code = 404
            r.json.return_value = {}
            r.text = ""
            return r

        mock_get.side_effect = get_side_effect

        # --- POST: /stat-reports (키워드, 검색어 각각 1회) ---
        def post_side_effect(url: str, *args, **kwargs):
            r = MagicMock()
            if url.endswith("/stat-reports"):
                r.status_code = 200
                # downloadUrl은 없고 jobId만 주는 케이스
                body = kwargs.get("json") or {}
                tp = str(body.get("reportTp") or "")
                if tp == "AD_CONVERSION":
                    r.json.return_value = {"reportJobId": "job-conv"}
                elif tp == "SEARCH":
                    r.json.return_value = {"reportJobId": "job-search"}
                else:
                    r.json.return_value = {"reportJobId": "job-ad"}
                return r
            r.status_code = 404
            r.json.return_value = {}
            return r

        mock_post.side_effect = post_side_effect

        # upsert 함수는 "레코드 수"를 반환하도록 가정
        mock_upsert_kw.return_value = 1
        mock_upsert_sw.return_value = 1

        out = _collect_searchad_daily("2025-12-10", kinds=("keyword", "searchword"))
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("date"), "2025-12-10")
        self.assertEqual(int(out.get("insertedKeyword", 0)), 1)
        self.assertEqual(int(out.get("insertedSearchword", 0)), 1)

        # upsert 호출 시 DF에 핵심 컬럼이 포함되는지 확인
        self.assertTrue(mock_upsert_kw.called)
        args_kw, kwargs_kw = mock_upsert_kw.call_args
        df_kw = args_kw[0]
        self.assertIn("캠페인", df_kw.columns)
        self.assertIn("광고 그룹", df_kw.columns)
        self.assertIn("키워드", df_kw.columns)
        self.assertIn("노출수", df_kw.columns)
        self.assertIn("총비용(원)", df_kw.columns)
        self.assertIn("전환매출액(원)", df_kw.columns)

        self.assertTrue(mock_upsert_sw.called)
        args_sw, kwargs_sw = mock_upsert_sw.call_args
        df_sw = args_sw[0]
        self.assertIn("검색어", df_sw.columns)
        self.assertIn("캠페인", df_sw.columns)

    def test_upload_searchword_csv_normalize(self) -> None:
        """
        UI 검색어 CSV(대표 컬럼: 캠페인/광고그룹/검색어/노출수/클릭수/총비용(VAT포함,원)/전환수/전환매출액(원))가
        API 내부 정규화로 '총비용(원)' 등을 생성하는지 검증한다.
        """
        from main import _normalize_ui_searchword_csv_to_df
        import pandas as pd

        df = pd.DataFrame(
            [
                {
                    "캠페인": "C1",
                    "캠페인유형": "쇼핑검색",
                    "광고그룹": "G1",
                    "검색어": "헤나염색",
                    "키워드": "헤나염색약",
                    "노출수": "1000",
                    "클릭수": "50",
                    "총비용(VAT포함,원)": "12,345",
                    "전환수": "3",
                    "전환매출액(원)": "55,000",
                }
            ]
        )
        out = _normalize_ui_searchword_csv_to_df(df, date_ymd="2025-12-30")
        self.assertFalse(out.empty)
        self.assertIn("검색어", out.columns)
        self.assertIn("키워드", out.columns)
        self.assertIn("캠페인유형", out.columns)
        # UI 보고서의 '키워드' 컬럼을 보존해야 한다.
        self.assertEqual(str(out.iloc[0].get("검색어")), "헤나염색")
        self.assertEqual(str(out.iloc[0].get("키워드")), "헤나염색약")
        self.assertEqual(str(out.iloc[0].get("캠페인유형")), "쇼핑검색")
        self.assertIn("총비용(원)", out.columns)
        self.assertEqual(int(out.iloc[0]["총비용(원)"]), 12345)

    @patch.dict(
        os.environ,
        {
            "NAVER_AD_API_KEY": "adkey",
            "NAVER_AD_API_SECRET": "adsec",
            "NAVER_AD_CUSTOMER_ID": "1234567",
            "NAVER_AD_API_BASE": "https://api.searchad.naver.com",
        },
        clear=False,
    )
    @patch("main.upsert_searchword_daily_from_df")
    @patch("main.upsert_keyword_daily_from_df")
    @patch("main._collect_searchad_status_snapshot")
    @patch("main.requests.get")
    @patch("main.requests.post")
    def test_collect_searchad_daily_empty_searchword_is_completed_report(
        self,
        mock_post: MagicMock,
        mock_get: MagicMock,
        mock_status_snapshot: MagicMock,
        mock_upsert_kw: MagicMock,
        mock_upsert_sw: MagicMock,
    ) -> None:
        from main import _collect_searchad_daily

        mock_status_snapshot.return_value = {"ok": True, "campaigns": 1, "adgroups": 1}
        job_to_download: dict[str, str] = {
            "job-ad": "/download-ad",
            "job-conv": "/download-conv",
            "job-search": "/download-search",
        }

        def get_side_effect(url: str, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            if url.endswith("/ncc/campaigns"):
                r.json.return_value = [{"nccCampaignId": "cmp-1", "name": "CAMP1"}]
                return r
            if url.endswith("/ncc/adgroups"):
                r.json.return_value = [{"nccAdgroupId": "grp-1", "nccCampaignId": "cmp-1", "name": "GRP1"}]
                return r
            if "/stat-reports/" in url and not url.endswith("/download-ad") and not url.endswith("/download-conv") and not url.endswith("/download-search"):
                job_id = url.rsplit("/", 1)[-1]
                r.json.return_value = {"status": "BUILT", "downloadUrl": job_to_download.get(job_id, "/download-ad")}
                return r
            if url.endswith("/download-ad"):
                r.text = "\t".join(["20251210", "1234567", "cmp-1", "grp-1", "kwd-1", "nad-x", "biz-x", "0", "P", "10", "1", "1000", "0", "0"])
                return r
            if url.endswith("/download-conv"):
                r.text = ""
                return r
            if url.endswith("/download-search"):
                r.text = ""
                return r
            r.status_code = 404
            r.json.return_value = {}
            r.text = ""
            return r

        def post_side_effect(url: str, *args, **kwargs):
            r = MagicMock()
            if url.endswith("/stat-reports"):
                r.status_code = 200
                tp = str((kwargs.get("json") or {}).get("reportTp") or "")
                if tp == "AD_CONVERSION":
                    r.json.return_value = {"reportJobId": "job-conv"}
                elif tp == "SEARCH":
                    r.json.return_value = {"reportJobId": "job-search"}
                else:
                    r.json.return_value = {"reportJobId": "job-ad"}
                return r
            r.status_code = 404
            r.json.return_value = {}
            return r

        mock_get.side_effect = get_side_effect
        mock_post.side_effect = post_side_effect
        mock_upsert_kw.return_value = 1
        mock_upsert_sw.return_value = 0

        out = _collect_searchad_daily("2025-12-10", kinds=("keyword", "searchword"))

        self.assertTrue(out.get("ok"))
        self.assertEqual(int(out.get("insertedKeyword") or 0), 1)
        self.assertEqual(int(out.get("insertedSearchword") or 0), 0)
        self.assertEqual(out.get("report_completion_by_kind", {}).get("searchword"), True)
        self.assertIn("naver_ad_searchword_daily", out.get("normal_empty_tables") or [])

    def test_ads_daily_normal_empty_table_does_not_become_partial(self) -> None:
        from main import _collection_apply_persistence_status

        persisted = {
            "rows_total": 21,
            "rows_by_table": {
                "naver_ad_keyword_daily": 13,
                "naver_ad_searchword_daily": 0,
                "naver_ad_creative_daily": 8,
            },
            "checked_tables": [
                "naver_ad_keyword_daily",
                "naver_ad_searchword_daily",
                "naver_ad_creative_daily",
            ],
            "empty_tables": ["naver_ad_searchword_daily"],
            "missing_tables": ["naver_ad_searchword_daily"],
            "empty_dates_by_table": {"naver_ad_searchword_daily": ["2025-12-10"]},
            "missing_dates_by_table": {"naver_ad_searchword_daily": ["2025-12-10"]},
            "normal_empty_tables": ["naver_ad_searchword_daily"],
        }

        status, error = _collection_apply_persistence_status("ads_daily", "SUCCESS", 21, persisted)

        self.assertEqual(status, "SUCCESS")
        self.assertIsNone(error)
        self.assertEqual(persisted.get("verification_status"), "complete")
        self.assertEqual(persisted.get("verification_reason"), "ads_daily_report_completion_verified")

    def test_merge_ads_results_promotes_processed_normal_empty_completion(self) -> None:
        from datetime import date

        from main import _collection_merge_ads_results

        out = _collection_merge_ads_results(
            [
                {
                    "ok": True,
                    "date_from": "2026-11-19",
                    "date_to": "2026-11-20",
                    "insertedKeyword": 0,
                    "insertedSearchword": 0,
                    "insertedCreative": 0,
                    "processed": [
                        {
                            "ok": True,
                            "date": "2026-11-19",
                            "insertedSearchword": 0,
                            "report_completion_by_kind": {"searchword": True},
                            "normal_empty_tables": ["naver_ad_searchword_daily"],
                        },
                        {
                            "ok": True,
                            "date": "2026-11-20",
                            "insertedSearchword": 0,
                            "report_completion_by_kind": {"searchword": True},
                            "normal_empty_tables": ["naver_ad_searchword_daily"],
                        },
                    ],
                    "errors": [],
                },
                {
                    "ok": True,
                    "date_from": "2026-11-19",
                    "date_to": "2026-11-20",
                    "insertedKeyword": 29,
                    "insertedSearchword": 0,
                    "insertedCreative": 17,
                    "report_completion_by_kind": {"keyword": True, "creative": True},
                    "errors": [],
                },
            ],
            date(2026, 11, 19),
            date(2026, 11, 20),
        )

        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("report_completion_by_kind"), {"searchword": True, "keyword": True, "creative": True})
        self.assertIn("naver_ad_searchword_daily", out.get("normal_empty_tables") or [])

    def test_merge_ads_results_keeps_partial_when_one_processed_date_fails(self) -> None:
        from datetime import date

        from main import _collection_merge_ads_results, _collection_result_status

        out = _collection_merge_ads_results(
            [
                {
                    "ok": True,
                    "insertedKeyword": 0,
                    "insertedSearchword": 0,
                    "insertedCreative": 0,
                    "processed": [
                        {
                            "ok": True,
                            "date": "2026-11-18",
                            "insertedSearchword": 0,
                            "report_completion_by_kind": {"searchword": True},
                            "normal_empty_tables": ["naver_ad_searchword_daily"],
                            "errors": [],
                        },
                        {
                            "ok": False,
                            "date": "2026-11-20",
                            "insertedSearchword": 0,
                            "report_completion_by_kind": {"searchword": False},
                            "errors": ["searchword_collect_failed: upstream_error"],
                        },
                    ],
                    "errors": [],
                }
            ],
            date(2026, 11, 18),
            date(2026, 11, 20),
        )

        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("report_completion_by_kind"), {"searchword": False})
        self.assertNotIn("naver_ad_searchword_daily", out.get("normal_empty_tables") or [])
        self.assertEqual(_collection_result_status(out), "PARTIAL")
        self.assertTrue(out.get("errors"))

    def test_ads_daily_confirmed_empty_searchword_dates_are_not_pending(self) -> None:
        from main import _collection_ads_daily_confirmed_empty_dates_from_jobs

        row = SimpleNamespace(
            task_id="ads_daily",
            status="SUCCESS",
            date_from=date(2026, 11, 19),
            date_to=date(2026, 11, 20),
            target_date=date(2026, 11, 20),
            finished_at=datetime(2026, 11, 21, 10, 1, 30),
            started_at=datetime(2026, 11, 21, 9, 55, 8),
            detail_json=json.dumps(
                {
                    "date_from": "2026-11-19",
                    "date_to": "2026-11-20",
                    "report_completion_by_kind": {"searchword": True, "creative": True},
                    "normal_empty_tables": ["naver_ad_searchword_daily"],
                    "db_persistence": {
                        "completion_verified": True,
                        "verification_reason": "ads_daily_report_completion_verified",
                        "normal_empty_tables": ["naver_ad_searchword_daily"],
                        "report_completion_by_kind": {"searchword": True, "creative": True},
                    },
                }
            ),
        )

        out = _collection_ads_daily_confirmed_empty_dates_from_jobs(
            [row],
            date(2026, 11, 19),
            date(2026, 11, 20),
            "naver_ad_searchword_daily",
        )

        self.assertEqual(out.get("confirmed_empty_dates"), ["2026-11-19", "2026-11-20"])

    @patch.dict(
        os.environ,
        {
            "NAVER_AD_API_KEY": "adkey",
            "NAVER_AD_API_SECRET": "adsec",
            "NAVER_AD_CUSTOMER_ID": "1234567",
            "NAVER_AD_API_BASE": "https://api.searchad.naver.com",
        },
        clear=False,
    )
    @patch("main.requests.post")
    def test_searchad_stat_report_10004_recent_metric_absent_is_confirmed_empty(self, mock_post: MagicMock) -> None:
        from datetime import datetime, timedelta

        from main import _searchad_fetch_report_rows, _searchad_rows_confirmed_empty

        recent_ymd = (datetime.utcnow() + timedelta(hours=9)).strftime("%Y-%m-%d")
        r = MagicMock()
        r.status_code = 400
        r.text = '{"code":10004,"message":"선택하신 조건에 지표가 확인되지 않습니다. 보고서 항목이나 기간을 조정하세요.","status":"BAD_REQUEST"}'
        mock_post.return_value = r

        rows = _searchad_fetch_report_rows(
            report_tp="AD",
            date_ymd=recent_ymd,
            levels=["keyword"],
            fields=["impCnt", "clkCnt"],
        )

        self.assertEqual(list(rows), [])
        self.assertTrue(_searchad_rows_confirmed_empty(rows))

    @patch.dict(
        os.environ,
        {
            "NAVER_AD_API_KEY": "adkey",
            "NAVER_AD_API_SECRET": "adsec",
            "NAVER_AD_CUSTOMER_ID": "1234567",
            "NAVER_AD_API_BASE": "https://api.searchad.naver.com",
        },
        clear=False,
    )
    @patch("main.requests.post")
    def test_searchad_stat_report_10004_out_of_window_remains_error(self, mock_post: MagicMock) -> None:
        from datetime import datetime, timedelta

        from fastapi import HTTPException
        from main import _searchad_fetch_report_rows

        old_ymd = (datetime.utcnow() + timedelta(hours=9) - timedelta(days=60)).strftime("%Y-%m-%d")
        r = MagicMock()
        r.status_code = 400
        r.text = '{"code":10004,"message":"선택하신 조건에 지표가 확인되지 않습니다. 보고서 항목이나 기간을 조정하세요.","status":"BAD_REQUEST"}'
        mock_post.return_value = r

        with self.assertRaises(HTTPException) as ctx:
            _searchad_fetch_report_rows(
                report_tp="AD",
                date_ymd=old_ymd,
                levels=["keyword"],
                fields=["impCnt", "clkCnt"],
            )
        self.assertEqual(ctx.exception.status_code, 502)

    @patch.dict(
        os.environ,
        {
            "NAVER_AD_API_KEY": "adkey",
            "NAVER_AD_API_SECRET": "adsec",
            "NAVER_AD_CUSTOMER_ID": "1234567",
            "NAVER_AD_API_BASE": "https://api.searchad.naver.com",
        },
        clear=False,
    )
    @patch("main.upsert_creative_daily_from_df")
    @patch("main.upsert_searchword_daily_from_df")
    @patch("main.upsert_keyword_daily_from_df")
    @patch("main._collect_searchad_status_snapshot")
    @patch("main.requests.get")
    @patch("main.requests.post")
    def test_collect_searchad_daily_all_10004_confirmed_empty_is_success(
        self,
        mock_post: MagicMock,
        mock_get: MagicMock,
        mock_status_snapshot: MagicMock,
        mock_upsert_kw: MagicMock,
        mock_upsert_sw: MagicMock,
        mock_upsert_creative: MagicMock,
    ) -> None:
        from datetime import datetime, timedelta

        from main import _collect_searchad_daily

        target_ymd = (datetime.utcnow() + timedelta(hours=9)).strftime("%Y-%m-%d")
        mock_status_snapshot.return_value = {"ok": True, "campaigns": 39, "adgroups": 544}

        def get_side_effect(url: str, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            if url.endswith("/ncc/campaigns"):
                r.json.return_value = [{"nccCampaignId": "cmp-1", "name": "CAMP1"}]
                return r
            if url.endswith("/ncc/adgroups"):
                r.json.return_value = [{"nccAdgroupId": "grp-1", "nccCampaignId": "cmp-1", "name": "GRP1"}]
                return r
            r.status_code = 404
            r.json.return_value = {}
            r.text = ""
            return r

        def post_side_effect(url: str, *args, **kwargs):
            r = MagicMock()
            if url.endswith("/stat-reports"):
                r.status_code = 400
                r.text = '{"code":10004,"message":"선택하신 조건에 지표가 확인되지 않습니다. 보고서 항목이나 기간을 조정하세요.","status":"BAD_REQUEST"}'
                return r
            r.status_code = 404
            r.json.return_value = {}
            return r

        mock_get.side_effect = get_side_effect
        mock_post.side_effect = post_side_effect
        mock_upsert_kw.return_value = 0
        mock_upsert_sw.return_value = 0
        mock_upsert_creative.return_value = 0

        out = _collect_searchad_daily(target_ymd, kinds=("keyword", "searchword", "creative"))

        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("errors"), [])
        self.assertEqual(out.get("report_completion_by_kind"), {"keyword": True, "searchword": True, "creative": True})
        self.assertEqual(
            sorted(out.get("normal_empty_tables") or []),
            sorted(["naver_ad_keyword_daily", "naver_ad_searchword_daily", "naver_ad_creative_daily"]),
        )

    @patch("main._searchad_creds")
    @patch("main._searchad_get")
    def test_collect_searchad_status_snapshot_stores_campaign_and_adgroup(self, mock_get: MagicMock, mock_creds: MagicMock) -> None:
        from db import (
            NaverSearchAdAdgroupStatusSnapshot,
            NaverSearchAdCampaignStatusSnapshot,
            SessionLocal,
            init_db,
            migrate_searchad_status_snapshot,
        )
        from main import _collect_searchad_status_snapshot

        init_db()
        migrate_searchad_status_snapshot()
        with SessionLocal() as db:
            db.query(NaverSearchAdAdgroupStatusSnapshot).delete()
            db.query(NaverSearchAdCampaignStatusSnapshot).delete()
            db.commit()

        mock_creds.return_value = ("key", "sec", "1234567")

        def get_side_effect(uri: str, *args, **kwargs):
            r = MagicMock()
            r.status_code = 200
            if uri == "/ncc/campaigns":
                r.json.return_value = [
                    {
                        "nccCampaignId": "cmp-1",
                        "name": "CAMP1",
                        "userLock": True,
                        "status": "PAUSED",
                        "statusReason": "CAMPAIGN_USER_LOCK",
                    }
                ]
                return r
            if uri == "/ncc/adgroups":
                r.json.return_value = [
                    {
                        "nccAdgroupId": "grp-1",
                        "nccCampaignId": "cmp-1",
                        "name": "GRP1",
                        "userLock": False,
                        "status": "ELIGIBLE",
                        "statusReason": "OK",
                    }
                ]
                return r
            r.status_code = 404
            r.json.return_value = {}
            return r

        mock_get.side_effect = get_side_effect

        out = _collect_searchad_status_snapshot()

        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("campaigns"), 1)
        self.assertEqual(out.get("adgroups"), 1)
        with SessionLocal() as db:
            campaign = db.query(NaverSearchAdCampaignStatusSnapshot).one()
            adgroup = db.query(NaverSearchAdAdgroupStatusSnapshot).one()
            self.assertEqual(campaign.status, "PAUSED")
            self.assertEqual(campaign.user_lock, True)
            self.assertEqual(adgroup.ncc_campaign_id, "cmp-1")
            self.assertEqual(adgroup.campaign_name, "CAMP1")


if __name__ == "__main__":
    unittest.main()


