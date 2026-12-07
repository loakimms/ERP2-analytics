"""SmartStore query report parser for purchase keyword renewal.

The `store-analytics/query` workbook is search-query performance data, not the
old product-level purchase keyword report. This module keeps that contract
separate from `NaverSmartstorePurchaseKeywordDaily`.
"""

from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, timedelta

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
SEARCH_QUERY_PAGE_URL = "https://sell.smartstore.naver.com/#/insight/store-analytics/query"
SEARCH_QUERY_SOURCE_VERSION = "smartstore_store_analytics_query_v1"

SEARCH_QUERY_PRODUCT_SOURCE_VERSION = "smartstore_store_analytics_query_product_v1"

ROW_TYPE_DAILY_TOTAL = "DAILY_TOTAL"
ROW_TYPE_QUERY_DETAIL = "QUERY_DETAIL"
ROW_TYPE_PERIOD_TOTAL = "PERIOD_TOTAL"
TOTAL_LABEL = "전체"
SUM_METRICS = ("visit_count", "payment_count", "sales_amount_gross")

QUERY_BASIS_PATH = "path"
QUERY_BASIS_PRODUCT = "product"
QUERY_BASIS_LABELS = {QUERY_BASIS_PATH: "검색어/경로", QUERY_BASIS_PRODUCT: "검색어/채널상품"}


def search_query_cdp_url(date_from: date, date_to: date) -> str:
    return (
        f"{SEARCH_QUERY_PAGE_URL}"
        f"?analyticsQueryDateFrom={date_from.isoformat()}&analyticsQueryDateTo={date_to.isoformat()}"
    )


def _compact_header(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip().lower()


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
    name = "xl/worksheets/sheet1.xml"
    names = blob.namelist()
    if name not in names:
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


def _find_header(rows: list[list[str]]) -> tuple[int, dict[str, int]] | None:
    for idx, row in enumerate(rows[:20]):
        headers = [_compact_header(cell) for cell in row]
        if not any(h in {"날짜", "일자", "date"} for h in headers):
            continue
        if not any(h in {"검색어", "query", "searchkeyword", "keyword"} for h in headers):
            continue
        if not any("방문" in h for h in headers):
            continue

        def exact(*names: str) -> int | None:
            wanted = {_compact_header(name) for name in names}
            for pos, header in enumerate(headers):
                if header in wanted:
                    return pos
            return None

        def contains(*names: str, reject: tuple[str, ...] = ()) -> int | None:
            needles = [_compact_header(name) for name in names]
            blocked = tuple(_compact_header(name) for name in reject)
            for pos, header in enumerate(headers):
                if any(block and block in header for block in blocked):
                    continue
                if any(needle and needle in header for needle in needles):
                    return pos
            return None

        mapping = {
            "date": exact("날짜", "일자", "date"),
            "path1": exact("경로(1단계)", "경로1단계") or contains("경로(1단계)", "경로1"),
            "query": exact("검색어", "query", "search keyword", "keyword") or contains("검색어", "키워드"),
            "visit": exact("방문수", "방문자수", "방문자") or contains("방문수", "방문자"),
            "payment": exact("상품결제건수", "결제건수") or contains("상품결제건수", "결제건수"),
            "rate": exact("구매전환율") or contains("구매전환율", "전환율"),
            "amount": exact("판매금액(총)", "판매금액(원)", "판매금액") or contains("판매금액", reject=("단가", "당가")),
            "unit": exact("상품결제단가", "상품결제당가") or contains("결제단가", "결제당가"),
            "product_no": exact("채널상품번호", "상품번호"),
            "product_name": exact("채널상품명", "상품명"),
        }
        if mapping["date"] is None or mapping["query"] is None or mapping["visit"] is None:
            continue
        return idx, {key: pos for key, pos in mapping.items() if pos is not None}
    return None


def _cell(row: list[str], pos: int | None) -> str:
    if pos is None or pos >= len(row):
        return ""
    return str(row[pos] or "").strip()


def _parse_day(value: str) -> date | None:
    text = str(value or "").strip()
    if not text or "~" in text or "～" in text:
        return None
    match = re.search(r"(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", text)
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _parse_number(value: str) -> float | None:
    text = str(value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        match = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", text)
        if not match:
            return None
        try:
            number = float(match.group(0))
        except ValueError:
            return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _same(a: float, b: float) -> bool:
    return abs(float(a) - float(b)) <= max(0.5, abs(float(b)) * 1e-9)


def _safe_rate(payment_count: float, visit_count: float) -> float | None:
    if float(visit_count or 0) == 0:
        return None
    return float(payment_count or 0) / float(visit_count or 0) * 100.0


def _safe_unit_price(sales_amount: float, payment_count: float) -> float | None:
    if float(payment_count or 0) == 0:
        return None
    return float(sales_amount or 0) / float(payment_count or 0)


def _metrics(row: list[str], cols: dict[str, int]) -> dict:
    visit_count = _parse_number(_cell(row, cols.get("visit"))) or 0.0
    payment_count = _parse_number(_cell(row, cols.get("payment"))) or 0.0
    sales_amount = _parse_number(_cell(row, cols.get("amount"))) or 0.0
    return {
        "visit_count": visit_count,
        "payment_count": payment_count,
        "conversion_rate": _parse_number(_cell(row, cols.get("rate"))),
        "sales_amount_gross": sales_amount,
        "payment_unit_price": _parse_number(_cell(row, cols.get("unit"))),
        "calculated_conversion_rate": _safe_rate(payment_count, visit_count),
        "calculated_payment_unit_price": _safe_unit_price(sales_amount, payment_count),
    }


def _sum(rows: list[dict]) -> dict[str, float]:
    return {key: float(sum(float(r.get(key) or 0) for r in rows)) for key in SUM_METRICS}


def _value_mismatch(raw: float | None, calculated: float | None, *, tolerance: float) -> bool:
    if raw is None or calculated is None:
        return False
    return abs(float(raw) - float(calculated)) > tolerance


def parse_purchase_query_xlsx(raw: bytes) -> dict:
    out: dict = {
        "rows": [],
        "period_total": None,
        "errors": [],
        "warnings": [],
        "counts": {"period_total": 0, "daily_total": 0, "query_detail": 0, "data_rows": 0},
        "totals": {},
        "source_version": SEARCH_QUERY_SOURCE_VERSION,
    }
    try:
        rows_raw = read_xlsx_rows(raw)
    except Exception as exc:
        out["errors"].append(f"엑셀 파일을 읽지 못했습니다: {exc}")
        return out
    found = _find_header(rows_raw)
    if found is None:
        out["errors"].append("검색어 리포트 헤더(날짜, 검색어, 방문수)를 찾지 못했습니다.")
        return out

    header_idx, cols = found
    if cols.get("product_no") is not None:
        out["errors"].append("검색어/채널상품 기준 파일입니다. 검색어/경로 데이터로 저장하지 않습니다.")
        return out
    seen: set[tuple] = set()
    rows: list[dict] = []
    for row in rows_raw[header_idx + 1 :]:
        if not any(str(cell or "").strip() for cell in row):
            continue
        raw_date = _cell(row, cols.get("date"))
        out["counts"]["data_rows"] += 1
        metrics = _metrics(row, cols)
        if "~" in raw_date or "～" in raw_date:
            out["counts"]["period_total"] += 1
            out["period_total"] = {"range": raw_date, **metrics}
            continue
        stat_date = _parse_day(raw_date)
        if stat_date is None:
            out["errors"].append(f"날짜를 읽지 못한 행이 있습니다: {raw_date!r}")
            continue
        path1 = str(_cell(row, cols.get("path1")) or "").strip() if cols.get("path1") is not None else TOTAL_LABEL
        query = str(_cell(row, cols.get("query")) or "").strip()
        if not path1 or not query:
            out["errors"].append(f"경로 또는 검색어가 비어 있습니다: 날짜={stat_date.isoformat()} 경로={path1!r} 검색어={query!r}")
            continue
        row_type = ROW_TYPE_DAILY_TOTAL if path1 == TOTAL_LABEL and query == TOTAL_LABEL else ROW_TYPE_QUERY_DETAIL
        key = (stat_date, row_type, path1, query)
        if key in seen:
            out["errors"].append(f"같은 날짜/경로/검색어 행이 중복되었습니다: {stat_date.isoformat()} {path1}/{query}")
            continue
        seen.add(key)
        if _value_mismatch(metrics.get("conversion_rate"), metrics.get("calculated_conversion_rate"), tolerance=0.15):
            out["warnings"].append(f"{stat_date.isoformat()} {path1}/{query} 구매전환율 원본과 재계산값이 다릅니다.")
        if _value_mismatch(metrics.get("payment_unit_price"), metrics.get("calculated_payment_unit_price"), tolerance=1.0):
            out["warnings"].append(f"{stat_date.isoformat()} {path1}/{query} 상품결제단가 원본과 재계산값이 다릅니다.")
        rows.append(
            {
                "date": stat_date,
                "row_type": row_type,
                "path_level1": path1,
                "search_keyword": query,
                **metrics,
            }
        )

    rows.sort(key=lambda r: (r["date"], r["row_type"] != ROW_TYPE_DAILY_TOTAL, r["path_level1"], r["search_keyword"]))
    out["rows"] = rows
    totals = [r for r in rows if r["row_type"] == ROW_TYPE_DAILY_TOTAL]
    details = [r for r in rows if r["row_type"] == ROW_TYPE_QUERY_DETAIL]
    out["counts"]["daily_total"] = len(totals)
    out["counts"]["query_detail"] = len(details)
    out["totals"] = {"daily_total": _sum(totals), "query_detail": _sum(details)}

    if not rows:
        out["errors"].append("일별 검색어 성과 행이 없습니다. 기간 합계만 있는 파일은 저장하지 않습니다.")
        return out
    if out["counts"]["period_total"] > 1:
        out["errors"].append("기간 전체 합계 행이 2개 이상입니다.")

    dates = sorted({r["date"] for r in rows})
    total_by_date = {r["date"]: r for r in totals}
    for d in dates:
        total = total_by_date.get(d)
        if total is None:
            out["errors"].append(f"{d.isoformat()} 일별 전체 합계 행이 없습니다.")
            continue
        detail_sum = _sum([r for r in details if r["date"] == d])
        for key in SUM_METRICS:
            if not _same(detail_sum[key], float(total[key] or 0)):
                out["errors"].append(
                    f"{d.isoformat()} 검색어 상세 합계와 일별 전체가 다릅니다: {key} 상세합={detail_sum[key]:g} 전체={float(total[key] or 0):g}"
                )
    return out


def detect_purchase_query_basis(raw: bytes) -> str | None:
    try:
        found = _find_header(read_xlsx_rows(raw))
    except Exception:
        return None
    if found is None:
        return None
    return QUERY_BASIS_PRODUCT if found[1].get("product_no") is not None else QUERY_BASIS_PATH


def parse_purchase_query_product_xlsx(raw: bytes) -> dict:
    """검색어/채널상품 기준 파일. 날짜별 전체 행과 상품×검색어 상세 합계가 같아야 저장한다."""
    out: dict = {
        "rows": [],
        "period_total": None,
        "errors": [],
        "warnings": [],
        "counts": {"period_total": 0, "daily_total": 0, "query_detail": 0, "data_rows": 0},
        "totals": {},
        "source_version": SEARCH_QUERY_PRODUCT_SOURCE_VERSION,
    }
    try:
        rows_raw = read_xlsx_rows(raw)
    except Exception as exc:
        out["errors"].append(f"엑셀 파일을 읽지 못했습니다: {exc}")
        return out
    found = _find_header(rows_raw)
    if found is None:
        out["errors"].append("검색어 리포트 헤더(날짜, 검색어, 방문수)를 찾지 못했습니다.")
        return out
    header_idx, cols = found
    if cols.get("product_no") is None:
        out["errors"].append("채널상품번호 열이 없습니다. 검색어/채널상품 기준으로 받은 파일이 아닙니다.")
        return out

    seen: set[tuple] = set()
    rows: list[dict] = []
    for row in rows_raw[header_idx + 1 :]:
        if not any(str(cell or "").strip() for cell in row):
            continue
        raw_date = _cell(row, cols.get("date"))
        out["counts"]["data_rows"] += 1
        metrics = _metrics(row, cols)
        if "~" in raw_date or "～" in raw_date:
            out["counts"]["period_total"] += 1
            out["period_total"] = {"range": raw_date, **metrics}
            continue
        stat_date = _parse_day(raw_date)
        if stat_date is None:
            out["errors"].append(f"날짜를 읽지 못한 행이 있습니다: {raw_date!r}")
            continue
        product_no = _cell(row, cols.get("product_no"))
        product_name = _cell(row, cols.get("product_name"))
        query = _cell(row, cols.get("query"))
        if not product_no or not query:
            out["errors"].append(f"채널상품번호 또는 검색어가 비어 있습니다: 날짜={stat_date.isoformat()}")
            continue
        is_total_product = product_no == TOTAL_LABEL
        is_total_query = query == TOTAL_LABEL
        if is_total_product != is_total_query:
            out["errors"].append(f"상품과 검색어 중 하나만 전체인 행은 지원하지 않습니다: 날짜={stat_date.isoformat()}")
            continue
        if not is_total_product and not product_no.isdigit():
            out["errors"].append(f"채널상품번호가 숫자가 아닙니다: 날짜={stat_date.isoformat()}")
            continue
        row_type = ROW_TYPE_DAILY_TOTAL if is_total_product else ROW_TYPE_QUERY_DETAIL
        key = (stat_date, row_type, product_no, query)
        if key in seen:
            out["errors"].append(f"같은 날짜/상품/검색어 행이 중복되었습니다: {stat_date.isoformat()}")
            continue
        seen.add(key)
        rows.append(
            {
                "date": stat_date,
                "row_type": row_type,
                "channel_product_no": "" if is_total_product else product_no,
                "channel_product_name": "" if is_total_product else product_name,
                "search_keyword": "" if is_total_query else query,
                **metrics,
            }
        )

    rows.sort(key=lambda r: (r["date"], r["row_type"] != ROW_TYPE_DAILY_TOTAL, r["channel_product_no"], r["search_keyword"]))
    out["rows"] = rows
    totals = [r for r in rows if r["row_type"] == ROW_TYPE_DAILY_TOTAL]
    details = [r for r in rows if r["row_type"] == ROW_TYPE_QUERY_DETAIL]
    out["counts"]["daily_total"] = len(totals)
    out["counts"]["query_detail"] = len(details)
    out["totals"] = {"daily_total": _sum(totals), "query_detail": _sum(details)}

    if not rows:
        out["errors"].append("일별 상품별 검색어 행이 없습니다. 기간 합계만 있는 파일은 저장하지 않습니다.")
        return out
    if out["counts"]["period_total"] > 1:
        out["errors"].append("기간 전체 합계 행이 2개 이상입니다.")
    total_by_date = {r["date"]: r for r in totals}
    for d in sorted({r["date"] for r in rows}):
        total = total_by_date.get(d)
        if total is None:
            out["errors"].append(f"{d.isoformat()} 일별 전체 합계 행이 없습니다.")
            continue
        detail_sum = _sum([r for r in details if r["date"] == d])
        for key in SUM_METRICS:
            if not _same(detail_sum[key], float(total[key] or 0)):
                out["errors"].append(
                    f"{d.isoformat()} 상품별 검색어 상세 합계와 일별 전체가 다릅니다: {key} 상세합={detail_sum[key]:g} 전체={float(total[key] or 0):g}"
                )
    return out


def check_purchase_query_expected_range(parsed: dict, date_from: date, date_to: date) -> dict:
    errors: list[str] = []
    period = parsed.get("period_total") or {}
    raw_range = str(period.get("range") or "")
    parts = re.split(r"[~～]", raw_range)
    if len(parts) == 2:
        got_from, got_to = _parse_day(parts[0]), _parse_day(parts[1])
        if got_from != date_from or got_to != date_to:
            errors.append(f"파일 기간이 요청 기간과 다릅니다: 파일={raw_range.strip()} 요청={date_from.isoformat()}~{date_to.isoformat()}")
    file_dates = sorted({r["date"] for r in parsed.get("rows") or []})
    outside = [d.isoformat() for d in file_dates if d < date_from or d > date_to]
    if outside:
        errors.append(f"요청 기간 밖 날짜가 있습니다: {', '.join(outside[:10])}")
    expected = {date_from + timedelta(days=i) for i in range((date_to - date_from).days + 1)}
    missing = sorted(d.isoformat() for d in expected - set(file_dates))
    if missing:
        errors.append(f"요청 기간 중 파일에 없는 날짜가 있습니다: {', '.join(missing[:10])}")
    return {"errors": errors, "missing_dates": missing}

