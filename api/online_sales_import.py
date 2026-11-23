"""Online sales Excel parsers for common sales aggregation.

The source files are already privacy-safe aggregate reports:
- Coupang Wing vendor item metrics: option-level period metrics.
- Togle product statistics: daily product/option metrics by mall.
"""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
COUPANG_SOURCE = "coupang_wing"
TOGLE_PRODUCT_STATS_SOURCE = "togle_product_stats"
TOGLE_DISPATCH_SOURCE = "togle_dispatch"
TOGLE_SOURCE = TOGLE_DISPATCH_SOURCE


def _compact(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip().lower()


def _clean_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("\u00a0", " ")).strip()


def _column_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in str(cell_ref or "") if ch.isalpha())
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch.upper()) - 64)
    return max(0, n - 1)


def _shared_strings(blob: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in blob.namelist():
        return []
    root = ET.fromstring(blob.read("xl/sharedStrings.xml"))
    return ["".join((t.text or "") for t in si.findall(".//m:t", NS)) for si in root.findall("m:si", NS)]


def _sheet_rows(blob: zipfile.ZipFile, shared: list[str]) -> list[list[str]]:
    names = blob.namelist()
    sheets = [n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
    if not sheets:
        return []
    name = sorted(sheets)[0]
    root = ET.fromstring(blob.read(name))
    rows: list[list[str]] = []
    for row in root.findall("m:sheetData/m:row", NS):
        cells: dict[int, str] = {}
        for cell in row.findall("m:c", NS):
            ref = str(cell.get("r") or "")
            idx = _column_index(ref) if ref else len(cells)
            kind = str(cell.get("t") or "")
            if kind == "inlineStr":
                value = "".join((t.text or "") for t in cell.findall(".//m:t", NS))
            elif kind == "s":
                node = cell.find("m:v", NS)
                try:
                    value = shared[int(node.text)] if node is not None and node.text else ""
                except Exception:
                    value = ""
            else:
                node = cell.find("m:v", NS)
                value = node.text if node is not None and node.text is not None else ""
            cells[idx] = str(value)
        if cells:
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
    return rows


def read_xlsx_rows(raw: bytes) -> list[list[str]]:
    if not raw:
        return []
    with zipfile.ZipFile(io.BytesIO(raw)) as blob:
        return _sheet_rows(blob, _shared_strings(blob))


def _header_map(row: list[str]) -> dict[str, int]:
    return {_compact(cell): idx for idx, cell in enumerate(row or []) if _compact(cell)}


def _cell(row: list[str], idx: int | None) -> str:
    if idx is None or idx >= len(row):
        return ""
    return _clean_text(row[idx])


def _number(value: object) -> Decimal:
    s = str(value or "").replace(",", "").replace("%", "").strip()
    if not s:
        return Decimal("0")
    m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
    if not m:
        return Decimal("0")
    try:
        return Decimal(m.group(0))
    except Exception:
        return Decimal("0")


def _int(value: object) -> int:
    try:
        return int(_number(value))
    except Exception:
        return 0


def _parse_togle_date(value: object) -> date | None:
    s = _clean_text(value)
    s = s.split(" ")[0] if " " in s else s
    m = re.match(r"^(\d{2,4})[-./](\d{1,2})[-./](\d{1,2})$", s)
    if not m:
        return None
    y = int(m.group(1))
    if y < 100:
        y += 2000
    try:
        return date(y, int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def normalize_external_key(*parts: object) -> str:
    normalized = [_clean_text(p).lower() for p in parts]
    return "|".join(normalized)


def stable_bigint_key(*parts: object) -> int:
    raw = normalize_external_key(*parts)
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    # Keep it inside signed BIGINT positive range.
    value = int.from_bytes(digest[:8], "big") & 0x7FFFFFFFFFFFFFFF
    return value or 1


def parse_coupang_wing_metrics_xlsx(raw: bytes, *, target_date: date | None = None) -> dict:
    rows = read_xlsx_rows(raw)
    if not rows:
        return {"ok": False, "rows": [], "errors": ["empty_xlsx"]}
    header = _header_map(rows[0])
    required = ["옵션id", "옵션명", "상품명", "등록상품id", "카테고리", "매출(원)", "주문", "판매량", "총판매수", "총취소된상품수"]
    missing = [name for name in required if name not in header]
    if missing:
        return {"ok": False, "rows": [], "errors": [f"missing_columns:{','.join(missing)}"]}

    records: list[dict] = []
    errors: list[str] = []
    for row_no, row in enumerate(rows[1:], start=2):
        option_id = _int(_cell(row, header.get("옵션id")))
        if option_id <= 0:
            continue
        option_name = _cell(row, header.get("옵션명"))
        product_name = _cell(row, header.get("상품명"))
        sold_qty = _int(_cell(row, header.get("판매량")))
        total_sold_qty = _int(_cell(row, header.get("총판매수")))
        cancel_qty_raw = _int(_cell(row, header.get("총취소된상품수")))
        cancel_qty = abs(cancel_qty_raw)
        if total_sold_qty and cancel_qty and total_sold_qty - cancel_qty != sold_qty:
            errors.append(f"row{row_no}:quantity_formula_mismatch")
        rec = {
            "date": target_date,
            "product_id": option_id,
            "external_item_key": str(option_id),
            "platform": "coupang",
            "mall_name": "쿠팡",
            "product_name": product_name,
            "option_name": option_name,
            "sales_method_raw": _cell(row, header.get("판매방식")) or None,
            "category_large": _cell(row, header.get("카테고리")) or None,
            "order_count": _int(_cell(row, header.get("주문"))),
            "quantity": sold_qty,
            "amount": float(_number(_cell(row, header.get("매출(원)")))),
            "refund_order_count": 0,
            "refund_quantity": cancel_qty,
            "refund_amount": abs(float(_number(_cell(row, header.get("총취소금액(원)"))))),
            "amount_status": "provided",
        }
        records.append(rec)
    return {"ok": not errors, "rows": records, "errors": errors, "source": TOGLE_PRODUCT_STATS_SOURCE, "basis": "product_stats"}


def parse_togle_product_stats_xlsx(raw: bytes) -> dict:
    rows = read_xlsx_rows(raw)
    if not rows:
        return {"ok": False, "rows": [], "errors": ["empty_xlsx"]}
    header = _header_map(rows[0])
    if {"발송일시", "주문번호", "상품수량", "상품결제금액"}.issubset(set(header.keys())):
        return parse_togle_sent_orders_xlsx(raw)
    required = ["기준일", "쇼핑몰", "쇼핑몰명", "상품명", "출력용상품명", "출력용옵션명", "주문수", "상품수"]
    missing = [name for name in required if name not in header]
    if missing:
        return {"ok": False, "rows": [], "errors": [f"missing_columns:{','.join(missing)}"]}

    records: list[dict] = []
    errors: list[str] = []
    key_by_hash: dict[int, str] = {}
    for row_no, row in enumerate(rows[1:], start=2):
        d0 = _parse_togle_date(_cell(row, header.get("기준일")))
        if d0 is None:
            errors.append(f"row{row_no}:invalid_date")
            continue
        mall_group = _cell(row, header.get("쇼핑몰"))
        mall_name = _cell(row, header.get("쇼핑몰명"))
        product_name = _cell(row, header.get("출력용상품명")) or _cell(row, header.get("상품명"))
        option_name = _cell(row, header.get("출력용옵션명"))
        external_key = normalize_external_key("togle", mall_group, mall_name, product_name, option_name)
        pid = stable_bigint_key("togle", mall_group, mall_name, product_name, option_name)
        prev = key_by_hash.get(pid)
        if prev and prev != external_key:
            errors.append(f"row{row_no}:stable_hash_collision")
            continue
        key_by_hash[pid] = external_key
        records.append(
            {
                "date": d0,
                "product_id": pid,
                "external_item_key": external_key,
                "platform": mall_group or mall_name or "togle",
                "mall_name": mall_name or mall_group or None,
                "product_name": product_name,
                "option_name": option_name,
                "order_count": _int(_cell(row, header.get("주문수"))),
                "quantity": _int(_cell(row, header.get("상품수"))),
                "amount": 0.0,
                "refund_order_count": 0,
                "refund_quantity": 0,
                "refund_amount": 0.0,
                "amount_status": "missing",
            }
        )
    return {"ok": not errors, "rows": records, "errors": errors}


TOGLE_SENT_EXCLUDED_MALL_PATTERNS = (
    re.compile(r"스마트\s*스토어|스마트스토어.*thesujata004", re.I),
    re.compile(r"쿠팡|쿠팡.*A00084013", re.I),
)


def _is_excluded_togle_sent_mall(*values: object) -> bool:
    haystack = " ".join(_clean_text(v) for v in values if _clean_text(v))
    return any(rx.search(haystack) for rx in TOGLE_SENT_EXCLUDED_MALL_PATTERNS)


def parse_togle_sent_orders_xlsx(raw: bytes) -> dict:
    rows = read_xlsx_rows(raw)
    if not rows:
        return {"ok": False, "rows": [], "errors": ["empty_xlsx"]}
    header = _header_map(rows[0])
    required = [
        "쇼핑몰",
        "쇼핑몰분류",
        "발송일시",
        "주문일시",
        "주문번호",
        "상품이름",
        "통합상품명(출력용)",
        "옵션이름",
        "상품수량",
        "상품결제금액",
        "상품번호",
    ]
    missing = [name for name in required if name not in header]
    if missing:
        return {"ok": False, "rows": [], "errors": [f"missing_columns:{','.join(missing)}"]}

    grouped: dict[tuple[date, int], dict] = {}
    order_keys: dict[tuple[date, int], set[str]] = {}
    errors: list[str] = []
    key_by_hash: dict[int, str] = {}
    skipped_excluded = 0
    source_rows_by_date: dict[str, int] = {}
    excluded_rows_by_date: dict[str, int] = {}

    for row_no, row in enumerate(rows[1:], start=2):
        mall_name = _cell(row, header.get("쇼핑몰"))
        mall_group = _cell(row, header.get("쇼핑몰분류"))
        raw_order_date = _parse_togle_date(_cell(row, header.get("주문일시")))
        if raw_order_date is not None:
            raw_ymd = raw_order_date.isoformat()
            source_rows_by_date[raw_ymd] = source_rows_by_date.get(raw_ymd, 0) + 1
        if _is_excluded_togle_sent_mall(mall_name, mall_group):
            skipped_excluded += 1
            if raw_order_date is not None:
                excluded_rows_by_date[raw_ymd] = excluded_rows_by_date.get(raw_ymd, 0) + 1
            continue

        # 출고내역서는 발송완료 화면에서 받지만, 판매 집계 저장일은 주문일자를 기준으로 한다.
        d0 = raw_order_date
        if d0 is None:
            errors.append(f"row{row_no}:invalid_order_date")
            continue

        product_name = _cell(row, header.get("통합상품명(출력용)")) or _cell(row, header.get("상품이름"))
        option_name = _cell(row, header.get("옵션이름"))
        product_no = _cell(row, header.get("상품번호"))
        option_no = _cell(row, header.get("옵션번호"))
        order_no = _cell(row, header.get("주문번호"))
        external_key = normalize_external_key("togle_sent", mall_group, mall_name, product_no, option_no, product_name, option_name)
        pid = stable_bigint_key("togle_sent", mall_group, mall_name, product_no, option_no, product_name, option_name)
        prev = key_by_hash.get(pid)
        if prev and prev != external_key:
            errors.append(f"row{row_no}:stable_hash_collision")
            continue
        key_by_hash[pid] = external_key

        key = (d0, pid)
        cur = grouped.get(key)
        if cur is None:
            cur = {
                "date": d0,
                "product_id": pid,
                "external_item_key": external_key,
                "platform": mall_group or mall_name or "togle",
                "mall_name": mall_name or mall_group or None,
                "product_name": product_name,
                "option_name": option_name,
                "order_count": 0,
                "quantity": 0,
                "amount": 0.0,
                "refund_order_count": 0,
                "refund_quantity": 0,
                "refund_amount": 0.0,
                "amount_status": "provided",
            }
            grouped[key] = cur
            order_keys[key] = set()
        if order_no:
            order_keys[key].add(order_no)
        else:
            cur["order_count"] = int(cur.get("order_count") or 0) + 1
        cur["quantity"] = int(cur.get("quantity") or 0) + _int(_cell(row, header.get("상품수량")))
        cur["amount"] = float(cur.get("amount") or 0.0) + float(_number(_cell(row, header.get("상품결제금액"))))

    for key, orders in order_keys.items():
        if orders:
            grouped[key]["order_count"] = len(orders)

    out = list(grouped.values())
    return {
        "ok": not errors,
        "rows": out,
        "errors": errors,
        "skipped_excluded_rows": skipped_excluded,
        "source_rows_by_date": dict(sorted(source_rows_by_date.items())),
        "excluded_rows_by_date": dict(sorted(excluded_rows_by_date.items())),
        "source": TOGLE_DISPATCH_SOURCE,
        "basis": "order_date",
    }
