"""스마트스토어 방문 리포트(경로) 엑셀 파서.

판매자센터 `인사이트 > 방문 리포트`는 커머스 API에 없다.
구매 키워드/리뷰 엑셀과 같이, CDP가 받은 xlsx를 일별 행으로 바꾼다.
"""

from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, timedelta

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
STORE_VISIT_PAGE_URL = "https://sell.smartstore.naver.com/#/insight/store-analytics/visit"
STORE_VISIT_MAX_DAYS = 60


def store_visit_cdp_url(date_from: date, date_to: date) -> str:
    # Host Agent가 해시 쿼리에서 기간을 읽고, 브라우저에는 쿼리를 뺀 방문 리포트로 들어간다.
    return (
        f"{STORE_VISIT_PAGE_URL}"
        f"?analyticsVisitDateFrom={date_from.isoformat()}&analyticsVisitDateTo={date_to.isoformat()}"
    )


def chunk_visit_ranges(date_from: date, date_to: date, *, max_days: int = STORE_VISIT_MAX_DAYS) -> list[tuple[date, date]]:
    """판매자센터 방문 리포트는 한 번에 최대 60일만 선택할 수 있다."""
    if date_to < date_from:
        return []
    span = max(1, int(max_days))
    ranges: list[tuple[date, date]] = []
    cur = date_from
    while cur <= date_to:
        chunk_to = min(date_to, cur + timedelta(days=span - 1))
        ranges.append((cur, chunk_to))
        cur = chunk_to + timedelta(days=1)
    return ranges


def previous_visit_period(date_from: date, date_to: date) -> tuple[date, date]:
    """직전 동일기간: 기간 S~E(N일) → S-N ~ S-1."""
    days = (date_to - date_from).days + 1
    return date_from - timedelta(days=days), date_from - timedelta(days=1)


def missing_visit_dates(present: set[date], date_from: date, date_to: date) -> list[date]:
    out: list[date] = []
    cur = date_from
    while cur <= date_to:
        if cur not in present:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def contiguous_visit_segments(dates: list[date]) -> list[tuple[date, date]]:
    segments: list[tuple[date, date]] = []
    for d in sorted(set(dates)):
        if segments and d == segments[-1][1] + timedelta(days=1):
            segments[-1] = (segments[-1][0], d)
        else:
            segments.append((d, d))
    return segments


def visit_gap_ranges(missing: list[date], *, max_days: int = STORE_VISIT_MAX_DAYS) -> list[tuple[date, date]]:
    """누락 날짜만 연속 구간으로 묶고, 각 구간을 판매자센터 한도(60일)로 다시 나눈다."""
    ranges: list[tuple[date, date]] = []
    for start, end in contiguous_visit_segments(missing):
        ranges.extend(chunk_visit_ranges(start, end, max_days=max_days))
    return ranges


def _compact_header(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip().lower()


def _column_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha())
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch.upper()) - 64)
    return max(0, n - 1)


def _shared_strings(blob: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in blob.namelist():
        return []
    root = ET.fromstring(blob.read("xl/sharedStrings.xml"))
    values: list[str] = []
    for si in root.findall("m:si", NS):
        values.append("".join((t.text or "") for t in si.findall(".//m:t", NS)))
    return values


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
        if not cells:
            rows.append([])
            continue
        width = max(cells) + 1
        rows.append([cells.get(i, "") for i in range(width)])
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
            "path2": exact("경로(2단계)", "경로2단계") or contains("경로(2단계)", "경로2"),
            "path3": exact("경로(3단계)", "경로3단계") or contains("경로(3단계)", "경로3"),
            "visit": exact("방문수", "방문자수", "방문자") or contains("방문수", "방문자"),
            "payment": exact("상품결제건수", "결제건수") or contains("상품결제건수", "결제건수"),
            "rate": exact("구매전환율") or contains("구매전환율", "전환율"),
            "amount": exact("판매금액(총)", "판매금액(원)", "판매금액") or contains("판매금액", reject=("단가", "당가")),
            "unit": exact("상품결제단가", "상품결제당가") or contains("결제단가", "결제당가"),
        }
        if mapping["date"] is None or mapping["visit"] is None:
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


def _path(value: str) -> str:
    return str(value or "").strip()


ROW_TYPE_DAILY_TOTAL = "DAILY_TOTAL"
ROW_TYPE_PATH_DETAIL = "PATH_DETAIL"
TOTAL_LABEL = "전체"
SUM_METRICS = ("visit_count", "payment_count", "sales_amount")


def _metrics(row: list[str], cols: dict[str, int]) -> dict:
    # 구매전환율은 결제건수/방문수라 100%를 넘을 수 있다(방문 1, 결제 2 → 200%). 원본 그대로 둔다.
    return {
        "visit_count": _parse_number(_cell(row, cols.get("visit"))) or 0.0,
        "payment_count": _parse_number(_cell(row, cols.get("payment"))) or 0.0,
        "conversion_rate": _parse_number(_cell(row, cols.get("rate"))),
        "sales_amount": _parse_number(_cell(row, cols.get("amount"))) or 0.0,
        "payment_unit_price": _parse_number(_cell(row, cols.get("unit"))),
    }


def _same(a: float, b: float) -> bool:
    return abs(float(a) - float(b)) <= max(0.5, abs(float(b)) * 1e-9)


def _sum(rows: list[dict]) -> dict[str, float]:
    return {key: float(sum(float(r.get(key) or 0) for r in rows)) for key in SUM_METRICS}


def parse_store_visit_xlsx(raw: bytes, *, query_basis: str = "count") -> dict:
    """
    방문 리포트 xlsx를 행 유형별로 나눠 반환한다.

    - 기간 전체 합계(날짜에 `~`): period_total. 저장하지 않고 검증에만 쓴다.
    - 일별 `전체/전체/전체`: DAILY_TOTAL. 경로 합계와 분리해 저장한다.
    - 그 외: PATH_DETAIL.

    건수 기준에서는 날짜별 PATH_DETAIL 합 = DAILY_TOTAL, DAILY_TOTAL 합 = period_total
    이어야 한다. 어긋나면 errors에 담고 호출자는 저장하지 않는다.
    고객수 기준은 경로 간 중복 고객이 있어 합계 검사를 하지 않는다.
    """
    out: dict = {
        "rows": [],
        "period_total": None,
        "errors": [],
        "counts": {"period_total": 0, "daily_total": 0, "path_detail": 0, "data_rows": 0},
        "totals": {},
    }
    rows_raw = read_xlsx_rows(raw)
    found = _find_header(rows_raw)
    if found is None:
        out["errors"].append("방문 리포트 헤더(날짜, 방문수, 경로)를 찾지 못했습니다.")
        return out
    header_idx, cols = found
    seen: set[tuple] = set()
    rows: list[dict] = []
    for row in rows_raw[header_idx + 1 :]:
        if not any(str(cell or "").strip() for cell in row):
            continue
        raw_date = _cell(row, cols.get("date"))
        out["counts"]["data_rows"] += 1
        if "~" in raw_date or "～" in raw_date:
            out["counts"]["period_total"] += 1
            out["period_total"] = {"range": raw_date, **_metrics(row, cols)}
            continue
        stat_date = _parse_day(raw_date)
        if stat_date is None:
            out["errors"].append(f"날짜를 읽지 못한 행이 있습니다: {raw_date!r}")
            continue
        paths = (
            _path(_cell(row, cols.get("path1"))),
            _path(_cell(row, cols.get("path2"))),
            _path(_cell(row, cols.get("path3"))),
        )
        row_type = ROW_TYPE_DAILY_TOTAL if all(p == TOTAL_LABEL for p in paths) else ROW_TYPE_PATH_DETAIL
        key = (stat_date, *paths)
        if key in seen:
            out["errors"].append(f"같은 날짜/경로 행이 중복되었습니다: {stat_date.isoformat()} {'/'.join(paths)}")
            continue
        seen.add(key)
        rows.append(
            {
                "date": stat_date,
                "row_type": row_type,
                "path_level1": paths[0],
                "path_level2": paths[1],
                "path_level3": paths[2],
                **_metrics(row, cols),
            }
        )
    rows.sort(key=lambda r: (r["date"], r["row_type"] != ROW_TYPE_DAILY_TOTAL, r["path_level1"], r["path_level2"], r["path_level3"]))
    out["rows"] = rows
    totals = [r for r in rows if r["row_type"] == ROW_TYPE_DAILY_TOTAL]
    details = [r for r in rows if r["row_type"] == ROW_TYPE_PATH_DETAIL]
    out["counts"]["daily_total"] = len(totals)
    out["counts"]["path_detail"] = len(details)
    out["totals"] = {"daily_total": _sum(totals), "path_detail": _sum(details)}
    if not rows:
        out["errors"].append("일별 방문 행이 없습니다. 기간 합계만 있는 파일은 저장하지 않습니다.")
        return out
    if out["counts"]["period_total"] > 1:
        out["errors"].append("기간 전체 합계 행이 2개 이상입니다.")
    if query_basis != "count":
        return out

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
                    f"{d.isoformat()} 경로 합계와 일별 전체가 다릅니다: {key} 경로합={detail_sum[key]:g} 전체={float(total[key] or 0):g}"
                )
    period = out["period_total"]
    if period is not None:
        daily_sum = out["totals"]["daily_total"]
        for key in SUM_METRICS:
            if not _same(daily_sum[key], float(period[key] or 0)):
                out["errors"].append(
                    f"일별 전체 합과 기간 전체가 다릅니다: {key} 일별합={daily_sum[key]:g} 기간={float(period[key] or 0):g}"
                )
    return out


def check_visit_expected_range(parsed: dict, date_from: date, date_to: date) -> dict:
    """
    요청한 조회기간과 파일 기간이 같은지 본다.

    판매자센터는 같은 조건으로 만든 엑셀을 재사용하므로 다른 기간 파일이 섞이면 막는다.
    기간 합계 범위가 다르거나 범위 밖 날짜가 있으면 errors, 빠진 날짜는 missing_dates로 돌려준다.
    하루짜리 파일은 판매자센터가 기간 합계 행을 붙이지 않으므로, 그 날짜의 일별 전체 행 1개로 기간을 확인한다.
    """
    errors: list[str] = []
    rows = parsed.get("rows") or []
    file_dates = sorted({r["date"] for r in rows})
    period = parsed.get("period_total") or {}
    raw_range = str(period.get("range") or "")
    parts = re.split(r"[~～]", raw_range)
    if len(parts) == 2:
        got_from, got_to = _parse_day(parts[0]), _parse_day(parts[1])
        if got_from != date_from or got_to != date_to:
            errors.append(f"파일 기간이 요청 기간과 다릅니다: 파일={raw_range.strip()} 요청={date_from.isoformat()}~{date_to.isoformat()}")
    elif not (
        date_from == date_to
        and file_dates == [date_from]
        and sum(1 for r in rows if r["row_type"] == ROW_TYPE_DAILY_TOTAL) == 1
    ):
        errors.append("파일에 기간 전체 합계 행이 없어 요청 기간을 확인할 수 없습니다.")
    outside = [d.isoformat() for d in file_dates if d < date_from or d > date_to]
    if outside:
        errors.append(f"요청 기간 밖 날짜가 있습니다: {', '.join(outside[:10])}")
    expected = {date_from + timedelta(days=i) for i in range((date_to - date_from).days + 1)}
    missing = sorted(d.isoformat() for d in expected - set(file_dates))
    return {"errors": errors, "missing_dates": missing}


def normalize_visit_query_basis(value: str | None) -> str:
    token = re.sub(r"\s+", "", str(value or "")).strip().lower()
    if token in {"count", "건수", "건수로보기"}:
        return "count"
    if token in {"customer", "고객수", "고객수로보기"}:
        return "customer"
    raise ValueError("query_basis는 count(건수) 또는 customer(고객수)여야 합니다.")


def normalize_visit_analysis_basis(value: str | None) -> str:
    token = re.sub(r"\s+", "", str(value or "")).strip().lower()
    if token in {"path", "경로"}:
        return "path"
    raise ValueError("analysis_basis는 path(경로)여야 합니다.")


def normalize_visit_source(value: str | None) -> str:
    token = str(value or "").strip().lower()
    if token in {"smartstore_cdp", "cdp"}:
        return "smartstore_cdp"
    return "visit_upload"
