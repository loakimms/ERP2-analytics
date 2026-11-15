import io
import unittest
import zipfile
from datetime import date
from xml.sax.saxutils import escape

import main
from db import NaverCommerceProductSalesDaily, SessionLocal, init_db
from online_sales_import import (
    parse_coupang_wing_metrics_xlsx,
    parse_togle_sent_orders_xlsx,
    parse_togle_product_stats_xlsx,
    stable_bigint_key,
)


def _xlsx(rows: list[list[object]]) -> bytes:
    sheet_rows: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        cells: list[str] = []
        for c_idx, value in enumerate(row):
            col = ""
            n = c_idx + 1
            while n:
                n, rem = divmod(n - 1, 26)
                col = chr(65 + rem) + col
            ref = f"{col}{r_idx}"
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>')
        sheet_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
    sheet = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        + "".join(sheet_rows)
        + "</sheetData></worksheet>"
    )
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as blob:
        blob.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        blob.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="SALES" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        blob.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        blob.writestr("xl/worksheets/sheet1.xml", sheet)
    return bio.getvalue()


class OnlineSalesImportTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        with SessionLocal() as s:
            s.query(NaverCommerceProductSalesDaily).delete(synchronize_session=False)
            s.commit()

    def test_coupang_parser_maps_net_quantity_and_cancel_quantity(self) -> None:
        raw = _xlsx(
            [
                ["옵션 ID", "옵션명", "상품명", "등록상품ID", "카테고리", "판매방식", "매출(원)", "주문", "판매량", "방문자", "조회", "장바구니", "구매전환율", "아이템위너 비율(%)", "총 매출(원)", "총 판매수", "총 취소 금액(원)", "총 취소된 상품수", "즉시 취소된 상품수"],
                [75339144348, "레드3+브라운2", "수자타 5개", 12135112349, "뷰티", "판매자배송", 900000, 15, 15, 320, 447, 19, "3.36%", 99.7, 960000, 16, -60000, -1, -1],
            ]
        )
        parsed = parse_coupang_wing_metrics_xlsx(raw, target_date=date(2026, 11, 13))
        self.assertTrue(parsed["ok"], parsed.get("errors"))
        row = parsed["rows"][0]
        self.assertEqual(row["product_id"], 75339144348)
        self.assertEqual(row["quantity"], 15)
        self.assertEqual(row["refund_quantity"], 1)
        self.assertEqual(row["amount"], 900000.0)
        self.assertEqual(row["amount_status"], "provided")

    def test_togle_parser_uses_file_date_and_stable_hash(self) -> None:
        raw = _xlsx(
            [
                ["기준일", "쇼핑몰", "쇼핑몰명", "상품명", "출력용 상품명", "출력용 옵션명", "주문수", "상품수"],
                ["26-11-13", "카페24", "카페24 ", "헤나", "헤나", "색상=브라운", 4, 5],
            ]
        )
        parsed = parse_togle_product_stats_xlsx(raw)
        self.assertTrue(parsed["ok"], parsed.get("errors"))
        row = parsed["rows"][0]
        self.assertEqual(row["date"], date(2026, 11, 13))
        self.assertEqual(row["product_id"], stable_bigint_key("togle", "카페24", "카페24", "헤나", "색상=브라운"))
        self.assertEqual(row["platform"], "카페24")
        self.assertEqual(row["quantity"], 5)
        self.assertEqual(row["amount"], 0.0)
        self.assertEqual(row["amount_status"], "missing")

    def test_togle_sent_orders_parser_uses_paid_amount_and_excludes_direct_sources(self) -> None:
        raw = _xlsx(
            [
                [
                    "회사명",
                    "쇼핑몰",
                    "쇼핑몰 분류",
                    "발송일시",
                    "결제 일시",
                    "주문번호",
                    "운송장번호",
                    "주문일시",
                    "상품이름",
                    "통합상품명",
                    "통합상품명(출력용)",
                    "옵션이름",
                    "상품수량",
                    "상품금액",
                    "상품결제금액",
                    "주문금액",
                    "상품번호",
                    "옵션번호",
                ],
                ["", "카페24", "카페24", "2026/11/13 17:32:32", "", "O-1", "", "2026/11/12 10:11:12", "헤나", "헤나 레드", "헤나 레드", "레드", 1, 14000, 12000, 12000, 15, ""],
                ["", "카페24", "카페24", "2026/11/13 17:33:32", "", "O-1", "", "2026/11/12 10:11:12", "헤나", "헤나 레드", "헤나 레드", "레드", 2, 28000, 24000, 24000, 15, ""],
                ["", "쿠팡(A00084013)", "쿠팡", "2026/11/13 17:34:32", "", "O-2", "", "2026/11/12 10:11:12", "샴푸", "샴푸", "샴푸", "본품", 1, 10000, 10000, 10000, 30, ""],
                ["", "스마트스토어", "스마트 스토어", "2026/11/13 17:35:32", "", "O-3", "", "2026/11/12 10:11:12", "오일", "오일", "오일", "본품", 1, 10000, 10000, 10000, 31, ""],
                ["", "쿠팡", "쿠팡", "2026/11/13 17:36:32", "", "O-4", "", "2026/11/12 10:11:12", "팩", "팩", "팩", "본품", 1, 10000, 10000, 10000, 32, ""],
                ["", "로아글로벌 주식회사", "기타몰", "2026/11/13 17:37:32", "", "O-5", "", "2026/11/12 10:11:12", "로아상품", "로아상품", "로아상품", "본품", 1, 7000, 7000, 7000, 40, ""],
                ["", "R)기타 미용실", "기타몰", "2026/11/13 17:38:32", "", "O-6", "", "2026/11/12 10:11:12", "미용실상품", "미용실상품", "미용실상품", "본품", 1, 8000, 8000, 8000, 41, ""],
            ]
        )
        parsed = parse_togle_sent_orders_xlsx(raw)
        self.assertTrue(parsed["ok"], parsed.get("errors"))
        self.assertEqual(parsed.get("basis"), "order_date")
        self.assertEqual(parsed.get("skipped_excluded_rows"), 3)
        self.assertEqual(len(parsed["rows"]), 3)
        by_name = {row["product_name"]: row for row in parsed["rows"]}
        row = by_name["헤나 레드"]
        self.assertEqual(row["date"], date(2026, 11, 12))
        self.assertEqual(row["quantity"], 3)
        self.assertEqual(row["order_count"], 1)
        self.assertEqual(row["amount"], 36000.0)
        self.assertEqual(row["amount_status"], "provided")
        self.assertIn("로아상품", by_name)
        self.assertIn("미용실상품", by_name)

    def test_sales_import_records_replace_by_source_without_touching_commerce_orders(self) -> None:
        d = date(2026, 11, 13)
        main._sales_import_records_by_date(
            [
                {
                    "date": d,
                    "product_id": 111,
                    "product_name": "네이버상품",
                    "order_count": 1,
                    "quantity": 1,
                    "amount": 1000,
                }
            ],
            source="commerce_orders",
            source_file_name=None,
            source_file_sha256=None,
        )
        main._sales_import_records_by_date(
            [
                {
                    "date": d,
                    "product_id": 222,
                    "platform": "coupang",
                    "mall_name": "쿠팡",
                    "option_name": "옵션",
                    "external_item_key": "222",
                    "product_name": "쿠팡상품",
                    "order_count": 2,
                    "quantity": 2,
                    "amount": 2000,
                    "amount_status": "provided",
                }
            ],
            source="coupang_wing",
            source_file_name="coupang.xlsx",
            source_file_sha256="a" * 64,
        )
        with SessionLocal() as s:
            rows = s.query(NaverCommerceProductSalesDaily).order_by(NaverCommerceProductSalesDaily.source).all()
        self.assertEqual({r.source for r in rows}, {"commerce_orders", "coupang_wing"})
        coupang = [r for r in rows if r.source == "coupang_wing"][0]
        self.assertEqual(coupang.platform, "coupang")
        self.assertEqual(coupang.option_name, "옵션")
        self.assertEqual(coupang.source_file_sha256, "a" * 64)


if __name__ == "__main__":
    unittest.main()
