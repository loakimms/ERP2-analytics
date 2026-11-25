import io
import unittest
import zipfile
from unittest.mock import patch

from fastapi import HTTPException

import main

CONVERSION = ["구매완료 수", "구매완료 전환매출액"]
CREATIVE_HEADERS = ["광고 소재 이름", "광고 소재 ID", "광고 그룹 이름", "광고 그룹 ID", "캠페인 이름", "캠페인 ID", "기간"] + CONVERSION
CAMPAIGN_HEADERS = ["캠페인 이름", "캠페인 ID", "기간", "게재 위치", "연령 및 성별"] + CONVERSION
ASSET_GROUP_HEADERS = ["애셋 그룹 이름", "애셋 그룹 ID", "캠페인 이름", "캠페인 ID", "기간"] + CONVERSION


def _csv(headers: list[str]) -> bytes:
    row = []
    for h in headers:
        if h == "기간":
            row.append("2026.11.24.")
        elif h.endswith("ID"):
            row.append("1001")
        elif h in CONVERSION:
            row.append("1")
        else:
            row.append("x")
    return (",".join(headers) + "\n" + ",".join(row) + "\n").encode("utf-8-sig")


def _zip(headers: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("result.csv", _csv(headers))
    return buf.getvalue()


class GfaReportUnitDetectTest(unittest.TestCase):
    def test_detects_each_report_unit(self):
        self.assertEqual(main._gfa_detect_report_unit(CREATIVE_HEADERS), "CREATIVE")
        self.assertEqual(main._gfa_detect_report_unit(CAMPAIGN_HEADERS), "CAMPAIGN")
        self.assertEqual(main._gfa_detect_report_unit(ASSET_GROUP_HEADERS), "ASSET_GROUP")
        self.assertIsNone(main._gfa_detect_report_unit(["기간"] + CONVERSION))


class GfaReportUnitGuardTest(unittest.TestCase):
    def test_matching_units_parse(self):
        for unit, headers in (("CREATIVE", CREATIVE_HEADERS), ("CAMPAIGN", CAMPAIGN_HEADERS), ("ASSET_GROUP", ASSET_GROUP_HEADERS)):
            with self.subTest(unit=unit):
                rows = main._gfa_parse_report_csv(_csv(headers), ad_unit=unit)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["date"], "2026-11-24")

    def test_mismatched_unit_is_rejected_before_any_write(self):
        cases = (
            ("CAMPAIGN", CREATIVE_HEADERS, "CREATIVE"),
            ("ASSET_GROUP", CAMPAIGN_HEADERS, "CAMPAIGN"),
            ("CREATIVE", CAMPAIGN_HEADERS, "CAMPAIGN"),
            ("CREATIVE", ASSET_GROUP_HEADERS, "ASSET_GROUP"),
        )
        for unit, headers, detected in cases:
            with self.subTest(unit=unit, detected=detected), patch.object(main, "upsert_gfa_daily_records") as upsert:
                with self.assertRaises(HTTPException) as ctx:
                    main._gfa_upload_report_bytes("ReportDownload_x.zip", _zip(headers), source=main._gfa_source_for_ad_unit(unit), ad_unit=unit)
                self.assertEqual(ctx.exception.status_code, 422)
                self.assertIn(f"expected={unit} detected={detected}", str(ctx.exception.detail))
                upsert.assert_not_called()

    def test_matching_upload_writes_with_unit_source(self):
        with patch.object(main, "upsert_gfa_daily_records", return_value=1) as upsert:
            out = main._gfa_upload_report_bytes("ReportDownload_x.zip", _zip(CAMPAIGN_HEADERS), source=main._gfa_source_for_ad_unit("CAMPAIGN"), ad_unit="CAMPAIGN")
        self.assertTrue(out["ok"])
        upsert.assert_called_once()
        self.assertEqual(upsert.call_args.kwargs["source"], main.GFA_CONVERSION_COMPLETE_SOURCE_CAMPAIGN)

    def test_undetermined_unit_is_rejected_before_any_write(self):
        headers = ["기간", "소재"] + CONVERSION
        self.assertIsNone(main._gfa_detect_report_unit(headers))
        for unit in ("CREATIVE", "CAMPAIGN", "ASSET_GROUP"):
            with self.subTest(unit=unit), patch.object(main, "upsert_gfa_daily_records") as upsert:
                with self.assertRaises(HTTPException) as ctx:
                    main._gfa_upload_report_bytes("ReportDownload_x.zip", _zip(headers), source=main._gfa_source_for_ad_unit(unit), ad_unit=unit)
                self.assertEqual(ctx.exception.status_code, 422)
                self.assertIn(f"gfa_report_unit_undetermined: expected={unit}", str(ctx.exception.detail))
                upsert.assert_not_called()


if __name__ == "__main__":
    unittest.main()
