"""Sales channel split (W1 Smartstore delivery attribute, W2 Coupang sales method, W3 ERP read API).

The legacy daily table `naver_commerce_product_sales_daily` keeps its key and values. Channel detail lives in tables
that are created only by `channel_split_migration.py` (never by init_db); when they are absent the legacy collection
paths run unchanged and the ERP routes answer 503.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
from collections import deque
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterable

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    and_,
    delete,
    func,
    inspect as sa_inspect,
    or_,
    select,
    update,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

MIGRATION_ID = "channel_split_v1"

CHANNEL_SPLIT_METADATA = MetaData()

order_detail_table = Table(
    "naver_commerce_product_order_detail",
    CHANNEL_SPLIT_METADATA,
    Column("product_order_id", String, primary_key=True),
    Column("delivery_attribute_type", String, nullable=True),
    Column("product_option", String, nullable=True),
    Column("option_manage_code", String, nullable=True),
    Column("seller_product_code", String, nullable=True),
    Column("item_no", String, nullable=True),
    Column("product_order_status", String, nullable=True),
    Column("claim_type", String, nullable=True),
    Column("claim_status", String, nullable=True),
    Column("captured_at", DateTime(timezone=True), nullable=False),
)

channel_daily_table = Table(
    "sales_channel_sku_daily",
    CHANNEL_SPLIT_METADATA,
    Column("date", Date, primary_key=True),
    Column("source", String, primary_key=True),
    Column("channel_code", String, primary_key=True),
    Column("channel_raw_value", String, primary_key=True),
    Column("external_item_key", String, primary_key=True),
    Column("parent_channel", String, nullable=False),
    Column("classification_status", String, nullable=False),
    Column("item_key_basis", String, nullable=False),
    Column("product_id", BigInteger, nullable=True),
    Column("product_name", String, nullable=True),
    Column("option_name", String, nullable=True),
    Column("order_count", Integer, nullable=False),
    Column("quantity", Integer, nullable=False),
    Column("amount", Numeric(20, 6), nullable=False),
    Column("refund_order_count", Integer, nullable=True),
    Column("refund_quantity", Integer, nullable=True),
    Column("refund_amount", Numeric(20, 6), nullable=True),
    Column("refund_basis", String, nullable=False),
    Column("date_basis", String, nullable=False),
    Column("amount_basis", String, nullable=False),
    Column("source_file_sha256", String, nullable=True),
    Column("source_evidence", String, nullable=True),
    Column("reference_file_sha256", String, nullable=True),
    Column("computed_at", DateTime(timezone=True), nullable=False),
    Index("ix_sales_channel_sku_daily_parent_date", "parent_channel", "date"),
    Index("ix_sales_channel_sku_daily_source_date", "source", "date"),
)

file_import_table = Table(
    "sales_source_file_import",
    CHANNEL_SPLIT_METADATA,
    Column("id", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    Column("source", String, nullable=False),
    Column("target_date_from", Date, nullable=False),
    Column("target_date_to", Date, nullable=False),
    Column("file_sha256", String, nullable=False),
    Column("file_name", String, nullable=True),
    Column("uploaded_at", DateTime(timezone=True), nullable=False),
    Column("parsed_rows", Integer, nullable=False),
    Column("totals_json", Text, nullable=False),
    Column("is_current", Boolean, nullable=False),
    Column("superseded_at", DateTime(timezone=True), nullable=True),
    Index("ix_sales_source_file_import_source_date", "source", "target_date_from"),
)

CHANNEL_SPLIT_TABLES = (order_detail_table, channel_daily_table, file_import_table)

COMMERCE_SOURCE = "commerce_orders"
COUPANG_SOURCE = "coupang_wing"
PARENT_SMARTSTORE = "smartstore"
PARENT_COUPANG = "coupang"
LEGACY_SOURCE_PARENT = {COMMERCE_SOURCE: PARENT_SMARTSTORE, COUPANG_SOURCE: PARENT_COUPANG}

CONFIRMED = "CONFIRMED"
UNCONFIRMED = "UNCONFIRMED"
OTHER_CODE = "OTHER_CODE"

NAVER_DELIVERY_ATTRIBUTE_CODES = {
    "NORMAL": "SS_NORMAL",
    "TODAY": "SS_TODAY",
    "ARRIVAL_GUARANTEE": "SS_ARRIVAL_GUARANTEE",
    "SELLER_GUARANTEE": "SS_SELLER_GUARANTEE",
}
NAVER_OTHER = "SS_OTHER"
NAVER_UNCONFIRMED = "SS_UNCONFIRMED"

COUPANG_SALES_METHOD_CODES = {
    "판매자배송": "CP_SELLER_DELIVERY",
    "로켓그로스": "CP_ROCKET_GROWTH",
}
COUPANG_OTHER = "CP_OTHER"
COUPANG_UNCONFIRMED = "CP_UNCONFIRMED"

GROUP_SS_N_DELIVERY = "SS_N_DELIVERY"
GROUP_SS_GENERAL = "SS_GENERAL"
GROUP_UNCLASSIFIED = "UNCLASSIFIED"
CHANNEL_GROUPS = {
    "SS_ARRIVAL_GUARANTEE": GROUP_SS_N_DELIVERY,
    "SS_NORMAL": GROUP_SS_GENERAL,
    "SS_TODAY": GROUP_SS_GENERAL,
    "CP_ROCKET_GROWTH": "CP_ROCKET_GROWTH",
    "CP_SELLER_DELIVERY": "CP_SELLER_DELIVERY",
}
CHANNEL_GROUP_LABELS = {
    GROUP_SS_N_DELIVERY: "스마트스토어 N배송",
    GROUP_SS_GENERAL: "스마트스토어 판매자발송(일반·오늘출발)",
    "CP_ROCKET_GROWTH": "쿠팡 로켓그로스",
    "CP_SELLER_DELIVERY": "쿠팡 판매자배송",
    GROUP_UNCLASSIFIED: "미분류(관리자 확인 필요)",
}

# ------------------------------------------------------------------------- W3b togle dispatch (other malls)
# Owner decision 2026-12-10: ERP receives the direct sources (Smartstore API, Coupang Wing) plus the togle dispatch
# malls except the direct-channel duplicates (Smartstore, Smartstore N, Coupang, Coupang Rocket Growth; already removed
# by the togle parser) and the ERP-excluded malls below. Analytics' own mall totals keep every mall; only this ERP
# read API applies the exclusion, at query time, without writing anything.
TOGLE_SOURCE = "togle_dispatch"
PARENT_TOGLE = "togle"
TOGLE_OTHER = "TG_OTHER"
TOGLE_AMOUNT_BASIS = "togle_product_payment_amount"
TOGLE_ITEM_KEY_BASIS = "togle_sent_mall_product_option"
ERP_EXCLUDED_TOGLE_MALL_NAMES = ("로아글로벌 주식회사", "R)기타 미용실", "24(연동x)")
_TOGLE_DIRECT_DUPLICATE = re.compile(r"스마트\s*스토어|쿠팡|N\s*배송|로켓\s*그로스", re.I)
TOGLE_MALL_CODES = {
    "R_11번가": "TG_R_11ST",
    "11번가": "TG_11ST",
    "R_G마켓": "TG_R_GMARKET",
    "지마켓": "TG_GMARKET",
    "R_옥션": "TG_R_AUCTION",
    "옥션": "TG_AUCTION",
    "카카오쇼핑": "TG_KAKAO",
    "카페24": "TG_CAFE24",
    "토스쇼핑": "TG_TOSS",
    "화해쇼핑": "TG_HWAHAE",
    "유튜브쇼핑": "TG_YOUTUBE",
}
for _mall, _code in TOGLE_MALL_CODES.items():
    CHANNEL_GROUPS[_code] = _code
    CHANNEL_GROUP_LABELS[_code] = f"토글 {_mall}"
# Owner decision 2026-12-10: the Cafe24 store is the Sujata homepage. Togle named it "한국어 쇼핑몰" (Cafe24 default store
# name) for the first days of the API link (2026-10-18..10-27) and "카페24" afterwards; both are one ERP seller.
# The alias applies only when togle's mall group is 카페24, so another mall with the same generic name is not folded in.
SUJATA_HOMEPAGE_LABEL = "수자타홈페이지"
CHANNEL_GROUP_LABELS["TG_CAFE24"] = f"토글 {SUJATA_HOMEPAGE_LABEL}(카페24)"
TOGLE_GROUP_MALL_ALIASES = {("카페24", "한국어 쇼핑몰"): "TG_CAFE24"}
TOGLE_CHANNEL_DISPLAY = {"TG_CAFE24": SUJATA_HOMEPAGE_LABEL}


def _mall_norm(value: object) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


_EXCLUDED_NORM = {_mall_norm(m) for m in ERP_EXCLUDED_TOGLE_MALL_NAMES}
_TOGLE_CODE_BY_NORM = {_mall_norm(m): c for m, c in TOGLE_MALL_CODES.items()}
_TOGLE_ALIAS_BY_NORM = {(_mall_norm(g), _mall_norm(m)): c for (g, m), c in TOGLE_GROUP_MALL_ALIASES.items()}


def togle_erp_exclusion(mall_name: object, mall_group: object = None) -> str | None:
    """-> None when the togle row goes to ERP, else the reason it is left out."""
    if _mall_norm(mall_name) in _EXCLUDED_NORM:
        return "ERP_EXCLUDED_MALL"
    if _TOGLE_DIRECT_DUPLICATE.search(f"{mall_name or ''} {mall_group or ''}"):
        return "DIRECT_SOURCE_DUPLICATE"
    return None


def togle_channel(mall_name: object, mall_group: object = None) -> tuple[str, str, str]:
    """-> (channel_code, channel_raw_value, classification_status). A mall without an agreed code stays TG_OTHER."""
    raw = _clean(mall_name)
    code = _TOGLE_CODE_BY_NORM.get(_mall_norm(raw)) or _TOGLE_ALIAS_BY_NORM.get((_mall_norm(mall_group), _mall_norm(raw)))
    if code:
        return code, raw, CONFIRMED
    return TOGLE_OTHER, raw, OTHER_CODE


def channel_group(channel_code: str) -> str:
    """ERP-facing grouping; codes without an agreed group (SELLER_GUARANTEE, OTHER, UNCONFIRMED) stay UNCLASSIFIED."""
    return CHANNEL_GROUPS.get(channel_code, GROUP_UNCLASSIFIED)


def channel_group_codes(group: str) -> list[str]:
    return [c for c, g in CHANNEL_GROUPS.items() if g == group]


REFUND_NOT_COLLECTED = "NOT_COLLECTED"
REFUND_WING_TOTAL_CANCEL = "wing_total_cancel"
COMPLETENESS_UNCONFIRMED = "COMPLETENESS_UNCONFIRMED"
SOURCE_FILES_DIFFER = "SOURCE_FILES_DIFFER"
REFUND_NOT_COLLECTED_STATUS = "REFUND_NOT_COLLECTED"
USAGE_ANALYSIS_ONLY = "ANALYSIS_ONLY"

EVIDENCE_EXACT_SOURCE = "EXACT_SOURCE_MATCH"
EVIDENCE_REEXPORT_METRICS = "REEXPORT_METRICS_MATCH"
EVIDENCE_NAS_ZERO_ROW_DIFF = "NAS_METRICS_ZERO_ROW_DIFF"
EVIDENCE_NAS_SNAPSHOT_OPTION = "NAS_SNAPSHOT_OPTION_CLASSIFIED"
EVIDENCE_UNCONFIRMED = "UNCONFIRMED"
_COMPARE_FIELDS = ("order_count", "quantity", "amount", "refund_quantity", "refund_amount")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


# ----------------------------------------------------------------------------------------------- channel codes
def naver_channel(delivery_attribute_type: object) -> tuple[str, str, str]:
    """-> (channel_code, channel_raw_value, classification_status). Unknown codes are never folded into NORMAL."""
    raw = _clean(delivery_attribute_type)
    if not raw:
        return NAVER_UNCONFIRMED, "", UNCONFIRMED
    code = NAVER_DELIVERY_ATTRIBUTE_CODES.get(raw)
    if code:
        return code, raw, CONFIRMED
    return NAVER_OTHER, raw, OTHER_CODE


def coupang_channel(sales_method: object) -> tuple[str, str, str]:
    raw = _clean(sales_method)
    if not raw:
        return COUPANG_UNCONFIRMED, "", UNCONFIRMED
    code = COUPANG_SALES_METHOD_CODES.get(raw.replace(" ", ""))
    if code:
        return code, raw, CONFIRMED
    return COUPANG_OTHER, raw, OTHER_CODE


def channel_code_catalog() -> list[dict]:
    rows = [
        {"parent_channel": PARENT_SMARTSTORE, "source": COMMERCE_SOURCE, "channel_code": c, "raw_value": r, "classification_status": CONFIRMED}
        for r, c in NAVER_DELIVERY_ATTRIBUTE_CODES.items()
    ]
    rows += [
        {"parent_channel": PARENT_SMARTSTORE, "source": COMMERCE_SOURCE, "channel_code": NAVER_OTHER, "raw_value": "(원본값 그대로)", "classification_status": OTHER_CODE},
        {"parent_channel": PARENT_SMARTSTORE, "source": COMMERCE_SOURCE, "channel_code": NAVER_UNCONFIRMED, "raw_value": "", "classification_status": UNCONFIRMED},
    ]
    rows += [
        {"parent_channel": PARENT_COUPANG, "source": COUPANG_SOURCE, "channel_code": c, "raw_value": r, "classification_status": CONFIRMED}
        for r, c in COUPANG_SALES_METHOD_CODES.items()
    ]
    rows += [
        {"parent_channel": PARENT_COUPANG, "source": COUPANG_SOURCE, "channel_code": COUPANG_OTHER, "raw_value": "(원본값 그대로)", "classification_status": OTHER_CODE},
        {"parent_channel": PARENT_COUPANG, "source": COUPANG_SOURCE, "channel_code": COUPANG_UNCONFIRMED, "raw_value": "", "classification_status": UNCONFIRMED},
    ]
    rows += [
        {"parent_channel": PARENT_TOGLE, "source": TOGLE_SOURCE, "channel_code": c, "raw_value": m, "classification_status": CONFIRMED}
        for m, c in TOGLE_MALL_CODES.items()
    ]
    rows += [
        {"parent_channel": PARENT_TOGLE, "source": TOGLE_SOURCE, "channel_code": c, "raw_value": m, "mall_group": g, "classification_status": CONFIRMED}
        for (g, m), c in TOGLE_GROUP_MALL_ALIASES.items()
    ]
    rows += [
        {"parent_channel": PARENT_TOGLE, "source": TOGLE_SOURCE, "channel_code": TOGLE_OTHER, "raw_value": "(토글 쇼핑몰 이름 그대로)", "classification_status": OTHER_CODE},
    ]
    for r in rows:
        r["channel_group"] = channel_group(r["channel_code"])
        r["channel_group_label"] = CHANNEL_GROUP_LABELS[r["channel_group"]]
    return rows


# ------------------------------------------------------------------------------------------------ schema gate
_SCHEMA_CACHE: dict[int, tuple[float, bool]] = {}
_SCHEMA_TTL_SEC = 60.0


def schema_ready(bind: Engine) -> bool:
    key = id(bind)
    now = time.monotonic()
    hit = _SCHEMA_CACHE.get(key)
    if hit and now - hit[0] < _SCHEMA_TTL_SEC:
        return hit[1]
    try:
        insp = sa_inspect(bind)
        ok = all(insp.has_table(t.name) for t in CHANNEL_SPLIT_TABLES)
    except Exception:
        ok = False
    _SCHEMA_CACHE[key] = (now, ok)
    return ok


def reset_schema_cache() -> None:
    _SCHEMA_CACHE.clear()


def create_tables_for_tests(bind: Engine) -> None:
    """Test/sqlite helper only. PostgreSQL targets use channel_split_migration.py."""
    CHANNEL_SPLIT_METADATA.create_all(bind=bind, checkfirst=True)
    reset_schema_cache()


# ------------------------------------------------------------------------------------- W1 naver order detail
_DETAIL_FIELDS = {
    "delivery_attribute_type": "deliveryAttributeType",
    "product_option": "productOption",
    "option_manage_code": "optionManageCode",
    "seller_product_code": "sellerProductCode",
    "item_no": "itemNo",
    "product_order_status": "productOrderStatus",
    "claim_type": "claimType",
    "claim_status": "claimStatus",
}


def _product_order_of(item: dict) -> dict:
    it = item if isinstance(item, dict) else {}
    content = it.get("content") if isinstance(it.get("content"), dict) else {}
    for cand in (it.get("productOrder"), it.get("product_order"), it.get("productOrderInfo"),
                 content.get("productOrder"), content.get("product_order"), content.get("productOrderInfo")):
        if isinstance(cand, dict):
            return cand
    return {}


def extract_commerce_order_details(items: Iterable[dict], *, allowed_ids: set[str] | None = None) -> list[dict]:
    """Allow-list extraction from product order detail items. Address, contact and memo fields are never read."""
    out: dict[str, dict] = {}
    captured = _utcnow()
    for it in items or []:
        po = _product_order_of(it)
        if not po:
            continue
        pid = _clean(po.get("productOrderId") or (it or {}).get("productOrderId"))
        if not pid or (allowed_ids is not None and pid not in allowed_ids):
            continue
        rec = {"product_order_id": pid, "captured_at": captured}
        for col, key in _DETAIL_FIELDS.items():
            v = po.get(key)
            rec[col] = _clean(v) or None if v is not None else None
        if not any(rec[c] for c in _DETAIL_FIELDS):
            continue
        out[pid] = rec
    return list(out.values())


def upsert_commerce_order_details(session: Session, details: list[dict]) -> int:
    if not details:
        return 0
    ids = [d["product_order_id"] for d in details]
    session.execute(delete(order_detail_table).where(order_detail_table.c.product_order_id.in_(ids)))
    session.execute(order_detail_table.insert(), details)
    return len(details)


# ---------------------------------------------------------------------------------------------- SKU item key
def _norm_option(value: object) -> str:
    return re.sub(r"\s+", "", _clean(value)).lower()


def naver_item_key(product_id: int, detail: dict | None) -> tuple[str, str]:
    d = detail or {}
    if _clean(d.get("item_no")):
        return f"{product_id}|item:{_clean(d.get('item_no'))}", "ITEM_NO"
    if _clean(d.get("option_manage_code")):
        return f"{product_id}|omc:{_clean(d.get('option_manage_code'))}", "OPTION_MANAGE_CODE"
    if _norm_option(d.get("product_option")):
        return f"{product_id}|opt:{_norm_option(d.get('product_option'))}", "OPTION_NAME"
    return f"{product_id}|none", "PRODUCT_ONLY"


# ------------------------------------------------------------------------------- W1 naver channel daily rows
def naver_channel_daily_records(target_date: date, raw_rows: Iterable[Any], details: dict[str, dict]) -> list[dict]:
    """Same row selection as the legacy aggregation (product_id > 0); every raw row lands in exactly one channel row."""
    agg: dict[tuple, dict] = {}
    now = _utcnow()
    for r in raw_rows or []:
        try:
            pid = int(getattr(r, "product_id", 0) or 0)
        except Exception:
            pid = 0
        if pid <= 0:
            continue
        po_id = _clean(getattr(r, "product_order_id", ""))
        det = details.get(po_id)
        code, raw_value, status = naver_channel((det or {}).get("delivery_attribute_type"))
        key, basis = naver_item_key(pid, det)
        k = (code, raw_value, key)
        cur = agg.get(k)
        if cur is None:
            cur = {
                "date": target_date, "source": COMMERCE_SOURCE, "channel_code": code, "channel_raw_value": raw_value,
                "external_item_key": key, "parent_channel": PARENT_SMARTSTORE, "classification_status": status,
                "item_key_basis": basis, "product_id": pid, "product_name": None,
                "option_name": _clean((det or {}).get("product_option")) or None,
                "order_count": 0, "quantity": 0, "amount": 0.0,
                "refund_order_count": None, "refund_quantity": None, "refund_amount": None,
                "refund_basis": REFUND_NOT_COLLECTED, "date_basis": "payment_date", "amount_basis": "payment_amount",
                "source_file_sha256": None, "computed_at": now,
            }
            agg[k] = cur
        pn = _clean(getattr(r, "product_name", ""))
        if pn and not cur["product_name"]:
            cur["product_name"] = pn
        cur["order_count"] += 1
        try:
            cur["quantity"] += int(getattr(r, "quantity", 0) or 0)
        except Exception:
            pass
        try:
            cur["amount"] += float(getattr(r, "amount_paid", 0) or 0)
        except Exception:
            pass
    return list(agg.values())


def replace_commerce_daily_with_channels(
    session_factory: Callable[[], Session],
    *,
    target_date: date,
    legacy_records: list[dict],
    raw_rows: list[Any],
    legacy_replace_in_session: Callable[..., int],
) -> int:
    """Legacy daily rows and channel rows are rebuilt from the same raw snapshot in one transaction."""
    ids = [_clean(getattr(r, "product_order_id", "")) for r in raw_rows]
    with session_factory() as s:
        try:
            details: dict[str, dict] = {}
            for i in range(0, len(ids), 500):
                chunk = [x for x in ids[i:i + 500] if x]
                if not chunk:
                    continue
                for row in s.execute(select(order_detail_table).where(order_detail_table.c.product_order_id.in_(chunk))).mappings():
                    details[row["product_order_id"]] = dict(row)
            n = legacy_replace_in_session(s, target_date=target_date, records=legacy_records, source=COMMERCE_SOURCE)
            channel_rows = naver_channel_daily_records(target_date, raw_rows, details)
            _replace_channel_rows(s, target_date, COMMERCE_SOURCE, channel_rows)
            s.commit()
            return n
        except Exception:
            s.rollback()
            raise


def _replace_channel_rows(s: Session, target_date: date, source: str, rows: list[dict]) -> None:
    s.execute(delete(channel_daily_table).where(and_(channel_daily_table.c.date == target_date, channel_daily_table.c.source == source)))
    if rows:
        s.execute(channel_daily_table.insert(), rows)


# --------------------------------------------------------------------------------------- W2 coupang channel
def coupang_channel_daily_records(target_date: date, records: Iterable[dict], file_sha256: str | None, *,
                                  evidence: str = EVIDENCE_EXACT_SOURCE, reference_sha256: str | None = None) -> list[dict]:
    """Rows are parser output for one Wing file. Every parsed row lands in exactly one channel row."""
    agg: dict[tuple, dict] = {}
    now = _utcnow()
    for r in records or []:
        try:
            opt = int(r.get("product_id") or 0)
        except Exception:
            opt = 0
        if opt <= 0:
            continue
        code, raw_value, status = coupang_channel(r.get("sales_method_raw"))
        key = str(opt)
        k = (code, raw_value, key)
        cur = agg.get(k)
        if cur is None:
            cur = {
                "date": target_date, "source": COUPANG_SOURCE, "channel_code": code, "channel_raw_value": raw_value,
                "external_item_key": key, "parent_channel": PARENT_COUPANG, "classification_status": status,
                "item_key_basis": "COUPANG_OPTION_ID", "product_id": opt, "product_name": _clean(r.get("product_name")) or None,
                "option_name": _clean(r.get("option_name")) or None,
                "order_count": 0, "quantity": 0, "amount": 0.0,
                "refund_order_count": 0, "refund_quantity": 0, "refund_amount": 0.0,
                "refund_basis": REFUND_WING_TOTAL_CANCEL, "date_basis": "wing_report_date", "amount_basis": "wing_sales_amount",
                "source_file_sha256": file_sha256, "source_evidence": evidence,
                "reference_file_sha256": reference_sha256 if reference_sha256 is not None else file_sha256, "computed_at": now,
            }
            agg[k] = cur
        cur["order_count"] += int(r.get("order_count") or 0)
        cur["quantity"] += int(r.get("quantity") or 0)
        cur["amount"] += float(r.get("amount") or 0.0)
        cur["refund_order_count"] += int(r.get("refund_order_count") or 0)
        cur["refund_quantity"] += int(r.get("refund_quantity") or 0)
        cur["refund_amount"] += float(r.get("refund_amount") or 0.0)
    return list(agg.values())


def _file_totals(channel_rows: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for r in channel_rows:
        k = f"{r['channel_code']}|{r['channel_raw_value']}"
        t = out.setdefault(k, {"rows": 0, "order_count": 0, "quantity": 0, "amount": 0.0, "refund_quantity": 0, "refund_amount": 0.0})
        t["rows"] += 1
        for f in ("order_count", "quantity", "refund_quantity"):
            t[f] += int(r.get(f) or 0)
        for f in ("amount", "refund_amount"):
            t[f] = round(t[f] + float(r.get(f) or 0.0), 6)
    return dict(sorted(out.items()))


def apply_coupang_upload(
    session_factory: Callable[[], Session],
    *,
    target_date: date,
    records: list[dict],
    file_name: str | None,
    file_sha256: str,
    legacy_replace_in_session: Callable[..., int],
) -> dict:
    """Legacy daily rows, channel rows and the upload record of one Wing file commit together or not at all."""
    channel_rows = coupang_channel_daily_records(target_date, records, file_sha256)
    totals = _file_totals(channel_rows)
    now = _utcnow()
    legacy_rows = []
    for row in records:
        item = {k: v for k, v in row.items() if k != "date"}
        item["source_file_name"] = file_name
        item["source_file_sha256"] = file_sha256
        legacy_rows.append(item)
    with session_factory() as s:
        try:
            n = legacy_replace_in_session(s, target_date=target_date, records=legacy_rows, source=COUPANG_SOURCE)
            _replace_channel_rows(s, target_date, COUPANG_SOURCE, channel_rows)
            s.execute(
                update(file_import_table)
                .where(and_(file_import_table.c.source == COUPANG_SOURCE, file_import_table.c.target_date_from == target_date,
                            file_import_table.c.is_current.is_(True)))
                .values(is_current=False, superseded_at=now)
            )
            s.execute(file_import_table.insert().values(
                source=COUPANG_SOURCE, target_date_from=target_date, target_date_to=target_date, file_sha256=file_sha256,
                file_name=file_name, uploaded_at=now, parsed_rows=len(records), totals_json=json.dumps(totals, ensure_ascii=False, sort_keys=True),
                is_current=True, superseded_at=None,
            ))
            s.commit()
        except Exception:
            s.rollback()
            raise
    return {"legacy_rows": n, "channel_rows": len(channel_rows), "channel_totals": totals}


def backfill_coupang_channel_rows(
    session_factory: Callable[[], Session],
    *,
    target_date: date,
    records: list[dict],
    file_sha256: str,
    legacy_rows: list[dict],
) -> dict:
    """Detail-only restoration from a file whose fingerprint equals the stored legacy fingerprint. Legacy rows are
    read, compared and never written; any total mismatch refuses the write."""
    stored = {str(r.get("source_file_sha256") or "") for r in legacy_rows}
    if stored != {file_sha256}:
        return {"ok": False, "reason": "fingerprint_mismatch"}
    channel_rows = coupang_channel_daily_records(target_date, records, file_sha256)
    diff = _sum_diff(legacy_rows, channel_rows, ("order_count", "quantity", "amount", "refund_quantity", "refund_amount"))
    if any(abs(v) > 0.005 for v in diff.values()):
        return {"ok": False, "reason": "total_mismatch", "diff": diff}
    with session_factory() as s:
        try:
            _replace_channel_rows(s, target_date, COUPANG_SOURCE, channel_rows)
            s.commit()
        except Exception:
            s.rollback()
            raise
    return {"ok": True, "channel_rows": len(channel_rows), "totals": _file_totals(channel_rows), "evidence": EVIDENCE_EXACT_SOURCE}


def _option_metrics(rows: Iterable[Any]) -> dict[int, tuple]:
    out: dict[int, list[float]] = {}
    for r in rows:
        g = r.get if isinstance(r, dict) else (lambda k, _r=r: getattr(_r, k, None))
        cur = out.setdefault(int(g("product_id") or 0), [0.0] * len(_COMPARE_FIELDS))
        for i, f in enumerate(_COMPARE_FIELDS):
            cur[i] += float(g(f) or 0)
    return {k: tuple(round(x, 2) for x in v) for k, v in out.items()}


def backfill_coupang_reexport_rows(
    session_factory: Callable[[], Session],
    *,
    target_date: date,
    records: list[dict],
    file_sha256: str,
    legacy_model: Any,
) -> dict:
    """Detail-only restoration from a re-downloaded Wing file whose fingerprint differs from the stored one.
    Equal option metrics prove the sales amounts, not that the historical file carried the same sales method, so rows
    are stored as REEXPORT_METRICS_MATCH next to the stored fingerprint. Any failed check writes nothing (HOLD)."""
    m = legacy_model
    with session_factory() as s:
        legacy = s.query(m).filter(m.date == target_date, m.source == COUPANG_SOURCE).all()
        if not legacy:
            return {"ok": False, "reason": "legacy_missing"}
        stored = sorted({str(r.source_file_sha256 or "") for r in legacy})
        if file_sha256 in stored:
            return {"ok": False, "reason": "fingerprint_matches_use_exact_path"}
        opts = [int(r.get("product_id") or 0) for r in records or []]
        if not opts or any(o <= 0 for o in opts):
            return {"ok": False, "reason": "invalid_option_id"}
        if len(opts) != len(set(opts)):
            return {"ok": False, "reason": "duplicate_option_rows", "count": len(opts) - len(set(opts))}
        unconfirmed = sum(1 for r in records if coupang_channel(r.get("sales_method_raw"))[2] != CONFIRMED)
        if unconfirmed:
            return {"ok": False, "reason": "sales_method_not_confirmed", "count": unconfirmed}
        mine, theirs = _option_metrics(records), _option_metrics(legacy)
        if set(mine) != set(theirs):
            return {"ok": False, "reason": "option_set_mismatch", "missing": len(set(theirs) - set(mine)), "extra": len(set(mine) - set(theirs))}
        differing = sum(1 for k in mine if mine[k] != theirs[k])
        if differing:
            return {"ok": False, "reason": "option_metrics_mismatch", "count": differing}

        totals = [round(sum(v[i] for v in mine.values()), 2) for i in range(len(_COMPARE_FIELDS))]
        sums = [func.sum(getattr(m, f)) for f in _COMPARE_FIELDS]
        candidates = [d for d, n, *vals in s.execute(
            select(m.date, func.count(), *sums).where(and_(m.source == COUPANG_SOURCE, m.date != target_date)).group_by(m.date)
        ).all() if n == len(mine) and [round(float(v or 0), 2) for v in vals] == totals]
        for d in candidates:
            other = s.query(m).filter(m.date == d, m.source == COUPANG_SOURCE).all()
            if _option_metrics(other) == mine:
                return {"ok": False, "reason": "date_not_unique", "other_dates": 1}

        channel_rows = coupang_channel_daily_records(target_date, records, file_sha256, evidence=EVIDENCE_REEXPORT_METRICS,
                                                     reference_sha256=",".join(stored))
        t = channel_daily_table
        if s.execute(select(func.count()).where(and_(t.c.date == target_date, t.c.source == COUPANG_SOURCE,
                                                     t.c.source_evidence == EVIDENCE_EXACT_SOURCE))).scalar():
            return {"ok": False, "reason": "exact_source_rows_exist"}
        exact = {}
        for pid, code in s.execute(
            select(t.c.product_id, t.c.channel_code).where(and_(
                t.c.source == COUPANG_SOURCE, t.c.source_evidence == EVIDENCE_EXACT_SOURCE, t.c.product_id.in_(sorted(set(opts))),
            )).distinct()
        ).all():
            exact.setdefault(int(pid), set()).add(code)
        conflicts = sum(1 for r in channel_rows if exact.get(r["product_id"]) and r["channel_code"] not in exact[r["product_id"]])
        if conflicts:
            return {"ok": False, "reason": "sales_method_conflict_with_exact_source", "count": conflicts}
        try:
            _replace_channel_rows(s, target_date, COUPANG_SOURCE, channel_rows)
            s.commit()
        except Exception:
            s.rollback()
            raise
    return {"ok": True, "channel_rows": len(channel_rows), "totals": _file_totals(channel_rows), "evidence": EVIDENCE_REEXPORT_METRICS}


def _sum_diff(left: Iterable[Any], right: Iterable[Any], fields: tuple[str, ...]) -> dict:
    def g(r, f):
        v = r.get(f) if isinstance(r, dict) else getattr(r, f, None)
        return float(v or 0)
    return {f: round(sum(g(r, f) for r in left) - sum(g(r, f) for r in right), 6) for f in fields}


# --------------------------------------------------------------------------------------------- W3 ERP access
ERP_TOKEN_ENV = "ANALYTICS_ERP_READ_TOKEN"
ERP_TOKEN_HEADER = "x-analytics-erp-read-token"
COLLECTOR_TOKEN_HEADERS = ("x-analytics-collector-token", "x-erp2-collector-token")
ERP_PATH_PREFIX = "/erp/v1"
ERP_MAX_DAYS = 31
ERP_MAX_LIMIT = 5000
ERP_RATE_PER_MIN = 60

_RATE: dict[str, deque] = {}
_RATE_LOCK = threading.Lock()


def _erp_token() -> str:
    return str(os.getenv(ERP_TOKEN_ENV) or "").strip()


def is_erp_path(path: str) -> bool:
    return path == ERP_PATH_PREFIX or path.startswith(ERP_PATH_PREFIX + "/")


def _header(headers: dict, name: str) -> str:
    for k, v in (headers or {}).items():
        if str(k).lower() == name:
            return str(v or "").strip()
    return ""


def erp_token_valid(headers: dict) -> bool:
    supplied = _header(headers, ERP_TOKEN_HEADER)
    expected = _erp_token()
    return bool(supplied) and bool(expected) and hmac.compare_digest(supplied, expected)


def erp_middleware_decision(method: str, path: str, headers: dict) -> str:
    """allow | not_configured | deny_scope (ERP token outside GET /erp/v1 or wrong) | deny_collector | pass."""
    if _header(headers, ERP_TOKEN_HEADER):
        if method.upper() == "GET" and is_erp_path(path):
            if not _erp_token():
                return "not_configured"
            if erp_token_valid(headers):
                return "allow"
        return "deny_scope"
    if is_erp_path(path) and any(_header(headers, h) for h in COLLECTOR_TOKEN_HEADERS):
        return "deny_collector"
    return "pass"


def _rate_check(key: str) -> None:
    now = time.monotonic()
    with _RATE_LOCK:
        q = _RATE.setdefault(key, deque())
        while q and now - q[0] > 60.0:
            q.popleft()
        if len(q) >= ERP_RATE_PER_MIN:
            raise HTTPException(status_code=429, detail="erp_rate_limited")
        q.append(now)


def reset_rate_limit() -> None:
    with _RATE_LOCK:
        _RATE.clear()


def require_erp_reader(request: Request, role_check: Callable[[Request], Any]) -> str:
    headers = dict(request.headers)
    if _header(headers, ERP_TOKEN_HEADER):
        if not _erp_token():
            raise HTTPException(status_code=503, detail="erp_read_token_not_configured")
        if not erp_token_valid(headers):
            raise HTTPException(status_code=401, detail="erp_read_token_invalid")
        key = "erp:" + hashlib.sha256(_header(headers, ERP_TOKEN_HEADER).encode()).hexdigest()[:16]
    elif any(_header(headers, h) for h in COLLECTOR_TOKEN_HEADERS):
        raise HTTPException(status_code=403, detail="collector_token_not_allowed")
    else:
        role_check(request)
        key = "admin"
    _rate_check(key)
    return key


def _row_hash(row: dict) -> str:
    payload = {k: row.get(k) for k in _HASH_FIELDS}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


_HASH_FIELDS = (
    "date", "date_basis", "source", "parent_channel", "channel_code", "channel_group", "channel_raw_value", "classification_status",
    "external_item_key", "item_key_basis", "product_id", "product_name", "option_name", "order_count", "quantity",
    "amount", "amount_basis", "refund_order_count", "refund_quantity", "refund_amount", "refund_basis",
    "completeness_status", "source_file_sha256", "source_evidence", "reference_file_sha256",
)


def _num(v: Any) -> float | None:
    if v is None:
        return None
    return round(float(v), 2)


def _files_differ_dates(s: Session, date_from: date, date_to: date) -> set[date]:
    rows = s.execute(
        select(file_import_table.c.target_date_from, file_import_table.c.totals_json)
        .where(and_(file_import_table.c.source == COUPANG_SOURCE,
                    file_import_table.c.target_date_from >= date_from, file_import_table.c.target_date_from <= date_to))
    ).all()
    seen: dict[date, set[str]] = {}
    for d, t in rows:
        seen.setdefault(d, set()).add(str(t))
    return {d for d, v in seen.items() if len(v) > 1}


def _completeness(row: dict, differ: set[date]) -> str:
    if row["source"] in (COMMERCE_SOURCE, TOGLE_SOURCE):
        return REFUND_NOT_COLLECTED_STATUS
    if row["date"] in differ:
        return SOURCE_FILES_DIFFER
    return COMPLETENESS_UNCONFIRMED


def _usage(row: dict) -> tuple[bool, list[str]]:
    reasons = []
    if row["classification_status"] != CONFIRMED:
        reasons.append("CHANNEL_NOT_CONFIRMED")
    if channel_group(row["channel_code"]) == GROUP_UNCLASSIFIED:
        reasons.append("CHANNEL_GROUP_UNCLASSIFIED")
    if row["completeness_status"] != "COMPLETE":
        reasons.append(row["completeness_status"])
    return False, reasons


def erp_row(row: dict, differ: set[date]) -> dict:
    out = {
        "date": row["date"].isoformat(),
        "date_basis": row["date_basis"],
        "source": row["source"],
        "parent_channel": row["parent_channel"],
        "channel_code": row["channel_code"],
        "channel_group": channel_group(row["channel_code"]),
        "channel_raw_value": row["channel_raw_value"] or None,
        "classification_status": row["classification_status"],
        "external_item_key": row["external_item_key"],
        "item_key_basis": row["item_key_basis"],
        "product_id": row["product_id"],
        "product_name": row["product_name"],
        "option_name": row["option_name"],
        "order_count": int(row["order_count"] or 0),
        "quantity": int(row["quantity"] or 0),
        "amount": _num(row["amount"]),
        "amount_basis": row["amount_basis"],
        "refund_order_count": None if row["refund_order_count"] is None else int(row["refund_order_count"]),
        "refund_quantity": None if row["refund_quantity"] is None else int(row["refund_quantity"]),
        "refund_amount": _num(row["refund_amount"]),
        "refund_basis": row["refund_basis"],
        "source_file_sha256": row["source_file_sha256"],
        "source_evidence": row.get("source_evidence"),
        "reference_file_sha256": row.get("reference_file_sha256"),
    }
    out["completeness_status"] = _completeness(row, differ)
    eligible, reasons = _usage({**row, "completeness_status": out["completeness_status"]})
    out["usage_level"] = USAGE_ANALYSIS_ONLY
    out["erp_auto_post_eligible"] = eligible
    out["not_eligible_reasons"] = reasons
    out["row_key"] = "|".join([out["date"], out["source"], out["channel_code"], row["channel_raw_value"] or "", out["external_item_key"]])
    out["row_hash"] = _row_hash(out)
    out["computed_at"] = row["computed_at"].isoformat() if row.get("computed_at") else None
    if row["source"] == TOGLE_SOURCE:
        out["mall_name"] = row.get("mall_name")
        out["mall_group"] = row.get("mall_group")
        out["seller_name"] = TOGLE_CHANNEL_DISPLAY.get(out["channel_code"]) or row.get("mall_name")
    return out


def _togle_legacy_rows(s: Session, legacy_model: Any, date_from: date, date_to: date) -> list[Any]:
    m = legacy_model
    return list(s.execute(
        select(m.date, m.product_id, m.platform, m.mall_name, m.external_item_key, m.product_name, m.option_name,
               m.order_count, m.quantity, m.amount, m.source_file_sha256, m.created_at)
        .where(and_(m.date >= date_from, m.date <= date_to, m.source == TOGLE_SOURCE))
    ).all())


def togle_channel_rows(s: Session, legacy_model: Any, date_from: date, date_to: date) -> list[dict]:
    """Togle dispatch rows for ERP in channel-row shape; excluded malls and direct-source duplicates are left out."""
    out = []
    for r in _togle_legacy_rows(s, legacy_model, date_from, date_to):
        if togle_erp_exclusion(r.mall_name, r.platform):
            continue
        code, raw, status = togle_channel(r.mall_name, r.platform)
        out.append({
            "date": r.date, "date_basis": "order_date", "source": TOGLE_SOURCE, "parent_channel": PARENT_TOGLE,
            "channel_code": code, "channel_raw_value": raw, "classification_status": status,
            "external_item_key": r.external_item_key or str(r.product_id), "item_key_basis": TOGLE_ITEM_KEY_BASIS,
            "product_id": r.product_id, "product_name": r.product_name, "option_name": r.option_name,
            "order_count": r.order_count, "quantity": r.quantity, "amount": r.amount, "amount_basis": TOGLE_AMOUNT_BASIS,
            "refund_order_count": None, "refund_quantity": None, "refund_amount": None, "refund_basis": REFUND_NOT_COLLECTED,
            "source_file_sha256": r.source_file_sha256, "source_evidence": None, "reference_file_sha256": None,
            "computed_at": r.created_at, "mall_name": _clean(r.mall_name) or None, "mall_group": _clean(r.platform) or None,
        })
    out.sort(key=lambda x: (x["date"], x["channel_code"], x["channel_raw_value"], x["external_item_key"]))
    return out


def _togle_row_selected(row: dict, *, parent_channel: str | None, channel_codes: list[str] | None, source: str | None,
                        include_unconfirmed: bool, channel_groups: list[str] | None) -> bool:
    if parent_channel and parent_channel != PARENT_TOGLE:
        return False
    if source and source != TOGLE_SOURCE:
        return False
    if channel_codes and row["channel_code"] not in channel_codes:
        return False
    if channel_groups and channel_group(row["channel_code"]) not in channel_groups:
        return False
    if not include_unconfirmed and row["classification_status"] != CONFIRMED:
        return False
    return True


def _validate_range(date_from: date, date_to: date) -> None:
    if date_to < date_from:
        raise HTTPException(status_code=400, detail="invalid_date_range")
    if (date_to - date_from).days + 1 > ERP_MAX_DAYS:
        raise HTTPException(status_code=400, detail=f"date_range_exceeds_{ERP_MAX_DAYS}_days")


def query_channel_sku_sales(
    s: Session, *, date_from: date, date_to: date, parent_channel: str | None, channel_codes: list[str] | None,
    source: str | None, include_unconfirmed: bool, offset: int, limit: int, channel_groups: list[str] | None = None,
    legacy_model: Any = None,
) -> dict:
    t = channel_daily_table
    conds = [t.c.date >= date_from, t.c.date <= date_to]
    if parent_channel:
        conds.append(t.c.parent_channel == parent_channel)
    if channel_codes:
        conds.append(t.c.channel_code.in_(channel_codes))
    if channel_groups:
        grouped = [c for g in channel_groups for c in channel_group_codes(g)]
        if GROUP_UNCLASSIFIED in channel_groups:
            conds.append(or_(t.c.channel_code.in_(grouped), t.c.channel_code.notin_(list(CHANNEL_GROUPS))))
        else:
            conds.append(t.c.channel_code.in_(grouped or ["__none__"]))
    if source:
        conds.append(t.c.source == source)
    if not include_unconfirmed:
        conds.append(t.c.classification_status == CONFIRMED)
    order = (t.c.date, t.c.parent_channel, t.c.source, t.c.channel_code, t.c.channel_raw_value, t.c.external_item_key)
    filters = dict(parent_channel=parent_channel, channel_codes=channel_codes, source=source,
                   include_unconfirmed=include_unconfirmed, channel_groups=channel_groups)
    togle = []
    if legacy_model is not None and (not parent_channel or parent_channel == PARENT_TOGLE) and (not source or source == TOGLE_SOURCE):
        togle = [r for r in togle_channel_rows(s, legacy_model, date_from, date_to) if _togle_row_selected(r, **filters)]
    if not togle:
        rows = [dict(r) for r in s.execute(select(t).where(and_(*conds)).order_by(*order).offset(offset).limit(limit + 1)).mappings()]
    else:
        # Same fixed order as before: within a date the direct rows keep the database order and the togle rows
        # ("togle" sorts after "coupang" and "smartstore") follow.
        direct = [dict(r) for r in s.execute(select(t).where(and_(*conds)).order_by(*order)).mappings()]
        by_date: dict[date, list[dict]] = {}
        for r in togle:
            by_date.setdefault(r["date"], []).append(r)
        merged: list[dict] = []
        for r in direct:
            for d in sorted(k for k in by_date if k < r["date"]):
                merged.extend(by_date.pop(d))
            merged.append(r)
        for d in sorted(by_date):
            merged.extend(by_date[d])
        rows = merged[offset:offset + limit + 1]
    more = len(rows) > limit
    rows = rows[:limit]
    differ = _files_differ_dates(s, date_from, date_to)
    return {
        "ok": True,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "rows": [erp_row(r, differ) for r in rows],
        "next_cursor": str(offset + limit) if more else None,
        "usage_policy": {
            "usage_level": USAGE_ANALYSIS_ONLY,
            "auto_post": "ERP 자동 확정 전표 사용 금지: 분류 확인(CONFIRMED)과 원천 완전성(COMPLETE)이 모두 충족된 행만 향후 별도 승인 후 사용",
            "refund_not_collected": "refund_basis=NOT_COLLECTED 행의 환불값은 null이며 0원이 아니다",
            "naver_amount": "amount_basis=payment_amount 행의 amount는 결제일 기준 결제금액이며 후속 취소·반품이 반영되지 않았다. 확정 순매출이 아니며 쿠팡 amount와 같은 의미로 합산·게시하지 않는다",
            "coupang_amount": "amount_basis=wing_sales_amount 행의 amount는 Wing 매출(원)=총 매출(원)-총 취소 금액(원)으로 이미 취소가 반영된 금액이다. refund_amount를 amount에서 다시 차감하지 않는다",
            "source_evidence": "EXACT_SOURCE_MATCH=운영 집계에 쓰인 원본 파일과 SHA-256 동일, REEXPORT_METRICS_MATCH=다른 재다운로드 파일이며 옵션별 주문·수량·매출·취소수량·취소금액만 운영 집계와 동일(과거 원본의 판매방식과 같다는 직접 증거 아님, reference_file_sha256=운영 기록 파일 지문), NAS_METRICS_ZERO_ROW_DIFF=운영 원본 파일 없음. 재다운로드 파일과 매출 발생 옵션의 5개 지표가 같고 0원 옵션 행만 달라 운영 집계 수치를 그대로 쓰고 판매방식만 연결(source_file_sha256=운영 기록 파일 지문, reference_file_sha256=재다운로드 파일 지문), NAS_SNAPSHOT_OPTION_CLASSIFIED=운영 원본 파일 재현 불가. 운영 집계 수치를 그대로 쓰고 옵션별 고정 판매방식(재다운로드 파일 근거)만 연결한 분류이며 원본 일치가 아니다(2026-11-22)",
            "erp_mapping": "channel_code와 ERP 거래처 연결은 ERP 관리자가 직접 확정한다",
            "channel_group": "스마트스토어는 N배송(SS_N_DELIVERY)과 판매자발송(SS_GENERAL=일반·오늘출발) 두 묶음, N판매자배송(SS_SELLER_GUARANTEE)·기타·미확인은 UNCLASSIFIED",
            "togle_scope": "source=togle_dispatch(parent_channel=togle)는 토글 발송내역 중 스마트스토어·스마트스토어 N배송·쿠팡·쿠팡 로켓그로스(직접 수집과 중복)와 ERP 전송 제외 판매처를 뺀 나머지 쇼핑몰이다. 판매처는 channel_code와 mall_name으로 구분하고, 코드가 정해지지 않은 쇼핑몰은 TG_OTHER(OTHER_CODE, 관리자 확인)로 보낸다. 카페24 분류의 '카페24'와 '한국어 쇼핑몰'은 같은 자사몰이라 TG_CAFE24(seller_name=수자타홈페이지) 하나로 묶고 원래 이름은 mall_name·channel_raw_value에 남긴다",
            "togle_amount": "amount_basis=togle_product_payment_amount 행의 amount는 토글 '상품결제금액' 합계(주문일 기준)이며 수수료·할인 정산과 후속 취소·반품이 반영되지 않았다. refund_basis=NOT_COLLECTED",
            "erp_excluded_mall_names": list(ERP_EXCLUDED_TOGLE_MALL_NAMES),
        },
        "channel_groups": CHANNEL_GROUP_LABELS,
        "erp_excluded_mall_names": list(ERP_EXCLUDED_TOGLE_MALL_NAMES),
    }


def _legacy_totals(s: Session, date_from: date, date_to: date, legacy_model: Any) -> dict[tuple[date, str], dict]:
    m = legacy_model
    rows = s.execute(
        select(m.date, m.source, func.sum(m.order_count), func.sum(m.quantity), func.sum(m.amount),
               func.sum(m.refund_quantity), func.sum(m.refund_amount))
        .where(and_(m.date >= date_from, m.date <= date_to, m.source.in_(list(LEGACY_SOURCE_PARENT))))
        .group_by(m.date, m.source)
    ).all()
    return {(d, src): {"order_count": int(o or 0), "quantity": int(q or 0), "amount": float(a or 0), "refund_quantity": int(rq or 0),
                       "refund_amount": float(ra or 0)} for d, src, o, q, a, rq, ra in rows}


def channel_sales_check(s: Session, *, date_from: date, date_to: date, legacy_model: Any) -> dict:
    """parent total = confirmed + other_code + unconfirmed (each channel row belongs to exactly one bucket)."""
    t = channel_daily_table
    legacy = _legacy_totals(s, date_from, date_to, legacy_model)
    detail_rows = s.execute(
        select(t.c.date, t.c.source, t.c.classification_status, t.c.channel_code,
               func.sum(t.c.order_count), func.sum(t.c.quantity), func.sum(t.c.amount),
               func.sum(t.c.refund_quantity), func.sum(t.c.refund_amount), func.count())
        .where(and_(t.c.date >= date_from, t.c.date <= date_to))
        .group_by(t.c.date, t.c.source, t.c.classification_status, t.c.channel_code)
    ).all()
    detail: dict[tuple[date, str], dict] = {}
    for d, src, status, code, o, q, a, rq, ra, n in detail_rows:
        cur = detail.setdefault((d, src), {"buckets": {}, "channels": {}})
        b = cur["buckets"].setdefault(status, {"order_count": 0, "quantity": 0, "amount": 0.0, "refund_quantity": 0, "refund_amount": 0.0})
        b["order_count"] += int(o or 0)
        b["quantity"] += int(q or 0)
        b["amount"] += float(a or 0)
        b["refund_quantity"] += int(rq or 0)
        b["refund_amount"] += float(ra or 0)
        cur["channels"][code] = {"order_count": int(o or 0), "quantity": int(q or 0), "amount": round(float(a or 0), 2), "rows": int(n)}
        g = cur.setdefault("groups", {}).setdefault(channel_group(code), {"order_count": 0, "quantity": 0, "amount": 0.0})
        g["order_count"] += int(o or 0)
        g["quantity"] += int(q or 0)
        g["amount"] = round(g["amount"] + float(a or 0), 2)
    out = []
    for key in sorted(set(legacy) | set(detail)):
        d, src = key
        lg = legacy.get(key)
        dt = detail.get(key)
        fields = ["order_count", "quantity", "amount"] + (["refund_quantity", "refund_amount"] if src == COUPANG_SOURCE else [])
        rec = {"date": d.isoformat(), "source": src, "parent_channel": LEGACY_SOURCE_PARENT.get(src)}
        if dt is None:
            rec["status"] = "DETAIL_NOT_AVAILABLE"
        else:
            sums = {f: sum(b[f] for b in dt["buckets"].values()) for f in fields}
            rec["confirmed"] = {f: round(dt["buckets"].get(CONFIRMED, {}).get(f, 0), 2) for f in fields}
            rec["other_code"] = {f: round(dt["buckets"].get(OTHER_CODE, {}).get(f, 0), 2) for f in fields}
            rec["unconfirmed"] = {f: round(dt["buckets"].get(UNCONFIRMED, {}).get(f, 0), 2) for f in fields}
            rec["channels"] = dt["channels"]
            rec["channel_groups"] = dt.get("groups", {})
            if lg is None:
                rec["status"] = "LEGACY_MISSING"
            else:
                diff = {f: round(lg[f] - sums[f], 2) for f in fields}
                rec["diff"] = diff
                rec["status"] = "MATCH" if all(abs(v) < 0.005 for v in diff.values()) else "MISMATCH"
        if lg is not None:
            rec["parent_total"] = {f: round(lg[f], 2) for f in fields}
        out.append(rec)
    out.extend(_togle_sales_check(s, legacy_model, date_from, date_to))
    out.sort(key=lambda r: (r["date"], r["source"]))
    return {"ok": True, "date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "rows": out,
            "equation": "parent_total = confirmed + other_code + unconfirmed",
            "togle_equation": "togle parent_total = sent + erp_excluded + direct_duplicate (sent = channel-sku-sales togle 행 합계)",
            "erp_excluded_mall_names": list(ERP_EXCLUDED_TOGLE_MALL_NAMES)}


def _togle_sales_check(s: Session, legacy_model: Any, date_from: date, date_to: date) -> list[dict]:
    fields = ("order_count", "quantity", "amount")
    zero = lambda: {f: 0.0 if f == "amount" else 0 for f in fields}  # noqa: E731
    days: dict[date, dict] = {}
    for r in _togle_legacy_rows(s, legacy_model, date_from, date_to):
        cur = days.setdefault(r.date, {"parent_total": zero(), "sent": zero(), "erp_excluded": zero(), "direct_duplicate": zero(),
                                       "excluded_malls": {}, "channels": {}})
        vals = {"order_count": int(r.order_count or 0), "quantity": int(r.quantity or 0), "amount": float(r.amount or 0)}
        reason = togle_erp_exclusion(r.mall_name, r.platform)
        buckets = [cur["parent_total"]]
        if reason == "ERP_EXCLUDED_MALL":
            buckets.append(cur["erp_excluded"])
            buckets.append(cur["excluded_malls"].setdefault(_clean(r.mall_name), zero()))
        elif reason:
            buckets.append(cur["direct_duplicate"])
        else:
            buckets.append(cur["sent"])
            code = togle_channel(r.mall_name, r.platform)[0]
            buckets.append(cur["channels"].setdefault(code, zero()))
        for b in buckets:
            for f in fields:
                b[f] += vals[f]
    out = []
    for d in sorted(days):
        cur = days[d]
        rnd = lambda v: {f: round(v[f], 2) for f in fields}  # noqa: E731
        diff = {f: round(cur["parent_total"][f] - cur["sent"][f] - cur["erp_excluded"][f] - cur["direct_duplicate"][f], 2) for f in fields}
        out.append({
            "date": d.isoformat(), "source": TOGLE_SOURCE, "parent_channel": PARENT_TOGLE,
            "status": "MATCH" if all(abs(v) < 0.005 for v in diff.values()) else "MISMATCH",
            "parent_total": rnd(cur["parent_total"]), "sent": rnd(cur["sent"]), "erp_excluded": rnd(cur["erp_excluded"]),
            "direct_duplicate": rnd(cur["direct_duplicate"]), "diff": diff,
            "excluded_malls": {k: rnd(v) for k, v in sorted(cur["excluded_malls"].items())},
            "channels": {k: rnd(v) for k, v in sorted(cur["channels"].items())},
        })
    return out


def build_erp_router(*, engine_getter: Callable[[], Engine], session_factory: Callable[[], Session], legacy_model: Any,
                     role_check: Callable[[Request], Any]) -> APIRouter:
    router = APIRouter(prefix=ERP_PATH_PREFIX, tags=["erp"])

    def _guard(request: Request) -> None:
        require_erp_reader(request, role_check)
        if not schema_ready(engine_getter()):
            raise HTTPException(status_code=503, detail="channel_split_schema_not_applied")

    @router.get("/channel-codes")
    def erp_channel_codes(request: Request) -> dict:
        _guard(request)
        return {"ok": True, "codes": channel_code_catalog(), "erp_excluded_mall_names": list(ERP_EXCLUDED_TOGLE_MALL_NAMES)}

    @router.get("/channel-sku-sales")
    def erp_channel_sku_sales(
        request: Request,
        date_from: date,
        date_to: date,
        parent_channel: str | None = Query(None, pattern="^(coupang|smartstore|togle)$"),
        channel_code: list[str] | None = Query(None),
        channel_group: list[str] | None = Query(None),
        source: str | None = Query(None, pattern="^(commerce_orders|coupang_wing|togle_dispatch)$"),
        include_unconfirmed: bool = True,
        cursor: str | None = None,
        limit: int = Query(1000, ge=1, le=ERP_MAX_LIMIT),
    ) -> dict:
        _guard(request)
        _validate_range(date_from, date_to)
        try:
            offset = max(0, int(cursor or 0))
        except ValueError:
            raise HTTPException(status_code=400, detail="invalid_cursor")
        with session_factory() as s:
            return query_channel_sku_sales(s, date_from=date_from, date_to=date_to, parent_channel=parent_channel,
                                           channel_codes=channel_code, source=source, include_unconfirmed=include_unconfirmed,
                                           offset=offset, limit=limit, channel_groups=channel_group, legacy_model=legacy_model)

    @router.get("/channel-sales-check")
    def erp_channel_sales_check(request: Request, date_from: date, date_to: date) -> dict:
        _guard(request)
        _validate_range(date_from, date_to)
        with session_factory() as s:
            return channel_sales_check(s, date_from=date_from, date_to=date_to, legacy_model=legacy_model)

    return router
