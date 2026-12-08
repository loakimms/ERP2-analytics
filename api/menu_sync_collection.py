from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, inspect as sa_inspect, or_
from sqlalchemy.orm import Session, registry as _orm_registry

import sales_channel_split
from db import (
    AdRankDiagnosisDaily,
    NaverSearchAdAdgroupStatusSnapshot,
    NaverSearchAdCampaignStatusSnapshot,
    NaverSmartstoreSearchQueryDaily,
    NaverSmartstoreSearchQueryProductDaily,
    NaverGfaAdgroupInventory,
    NaverGfaCampaignInventory,
    NaverGfaCreativeDetail,
    NaverGfaCreativeMeta,
    NaverGfaDaily,
    NaverAdCreativeDaily,
    NaverAdKeywordDaily,
    NaverAdSearchwordDaily,
    NaverCommerceProductOrderRaw,
    NaverCommerceProductSalesDaily,
    NaverProductRankDaily,
    NaverProductReviewDaily,
    NaverSmartstorePurchaseKeywordDaily,
    NaverSmartstoreVisitPathDaily,
    TrackedProductPageDaily,
    TrackedProductRankDaily,
)
from menu_sync_common import coerce_value, serialize_rows
from schemas import (
    MenuSyncInventoryDayItem,
    MenuSyncInventoryResponse,
    MenuSyncInventoryTableItem,
    MenuSyncManifest,
    MenuSyncMenuSummary,
    MenuSyncTableSelection,
    MenuSyncTableSummary,
)


@dataclass(frozen=True)
class CollectionSyncTable:
    table_name: str
    model: Any
    date_field: str | None
    order_fields: tuple[str, ...]
    # Dataset added after the menu first shipped. A source whose manifest does not declare it for this menu
    # (older build) may omit it; every table without this marker stays strictly required.
    introduced_in: str | None = None
    # Collectors replace these rows as a whole group (e.g. date+source). The receiving side takes a group only
    # when it has none of it; an existing group that differs is left untouched and reported as a conflict,
    # so two different collection snapshots are never mixed or summed.
    group_fields: tuple[str, ...] = ()
    # date_field holds a timestamp; day scope and inventory use the KST calendar day.
    date_is_timestamp: bool = False


class _CoreTableRow:
    def __init__(self, **values: Any) -> None:
        for name, value in values.items():
            setattr(self, name, value)


def _map_core_table(name: str, table: Any) -> Any:
    model = type(name, (_CoreTableRow,), {"__table__": table})
    sales_channel_split_registry.map_imperatively(model, table)
    return model


sales_channel_split_registry = _orm_registry()
SalesChannelSkuDailyRow = _map_core_table("SalesChannelSkuDailyRow", sales_channel_split.channel_daily_table)
NaverCommerceProductOrderDetailRow = _map_core_table(
    "NaverCommerceProductOrderDetailRow", sales_channel_split.order_detail_table
)

KST = timezone(timedelta(hours=9))
SKIPPED_TARGET_SCHEMA_MISSING = "SKIPPED_TARGET_SCHEMA_MISSING"
# Provenance columns differ between two independent collections of the same data; only business values decide a conflict.
_GROUP_COMPARE_IGNORED_COLUMNS = {
    "created_at",
    "updated_at",
    "computed_at",
    "captured_at",
    "collected_at",
    "raw_payload_json",
    "collector_job_id",
    "source_file",
    "source_file_name",
    "source_file_sha256",
    "source_version",
    "source_evidence",
    "reference_file_sha256",
}
_CONFLICT_GROUP_SAMPLE_LIMIT = 50


@dataclass(frozen=True)
class CollectionSyncMenu:
    menu_id: str
    label: str
    description: str
    tables: tuple[CollectionSyncTable, ...]


COLLECTION_SYNC_MENUS: tuple[CollectionSyncMenu, ...] = (
    CollectionSyncMenu(
        menu_id="ads_performance",
        label="광고 성과",
        description="SearchAd 키워드/검색어/소재 일간 성과 데이터",
        tables=(
            CollectionSyncTable("naver_ad_keyword_daily", NaverAdKeywordDaily, "date", ("date", "campaign_name", "adgroup_name", "keyword", "device")),
            CollectionSyncTable("naver_ad_searchword_daily", NaverAdSearchwordDaily, "date", ("date", "campaign_name", "adgroup_name", "searchword", "device")),
            CollectionSyncTable("naver_ad_creative_daily", NaverAdCreativeDaily, "date", ("date", "campaign_name", "adgroup_name", "creative_id", "device")),
            CollectionSyncTable(
                "naver_searchad_campaign_status_snapshot",
                NaverSearchAdCampaignStatusSnapshot,
                "observed_at",
                ("observed_at", "customer_id", "ncc_campaign_id"),
                introduced_in="searchad_status_snapshot_v1",
                date_is_timestamp=True,
            ),
            CollectionSyncTable(
                "naver_searchad_adgroup_status_snapshot",
                NaverSearchAdAdgroupStatusSnapshot,
                "observed_at",
                ("observed_at", "customer_id", "ncc_adgroup_id"),
                introduced_in="searchad_status_snapshot_v1",
                date_is_timestamp=True,
            ),
        ),
    ),
    CollectionSyncMenu(
        menu_id="sales_purchase",
        label="판매/구매 데이터",
        description="Commerce 주문/상품별 매출, SmartStore 구매 키워드, 방문 경로 리포트",
        tables=(
            CollectionSyncTable("naver_commerce_product_order_raw", NaverCommerceProductOrderRaw, "payment_date", ("payment_date", "product_order_id")),
            CollectionSyncTable(
                "naver_commerce_product_sales_daily",
                NaverCommerceProductSalesDaily,
                "date",
                ("date", "product_id", "source"),
                group_fields=("date", "source"),
            ),
            CollectionSyncTable("naver_smartstore_purchase_keyword_daily", NaverSmartstorePurchaseKeywordDaily, "date", ("date", "product_id", "channel_group", "channel_name", "keyword")),
            CollectionSyncTable(
                "naver_smartstore_visit_path_daily",
                NaverSmartstoreVisitPathDaily,
                "date",
                ("date", "row_type", "path_level1", "path_level2", "path_level3", "query_basis", "analysis_basis"),
                introduced_in="store_visit_path_v1",
            ),
            CollectionSyncTable(
                "naver_smartstore_search_query_daily",
                NaverSmartstoreSearchQueryDaily,
                "date",
                ("date", "store_id", "source", "row_type", "path_level1", "search_keyword"),
                introduced_in="smartstore_search_query_v1",
                group_fields=("store_id", "date", "source"),
            ),
            CollectionSyncTable(
                "naver_smartstore_search_query_product_daily",
                NaverSmartstoreSearchQueryProductDaily,
                "date",
                ("date", "store_id", "source", "row_type", "channel_product_no", "search_keyword"),
                introduced_in="smartstore_search_query_product_v1",
                group_fields=("store_id", "date", "source"),
            ),
            CollectionSyncTable(
                "sales_channel_sku_daily",
                SalesChannelSkuDailyRow,
                "date",
                ("date", "source", "channel_code", "channel_raw_value", "external_item_key"),
                introduced_in="sales_channel_split_v1",
                group_fields=("date", "source"),
            ),
            CollectionSyncTable(
                "naver_commerce_product_order_detail",
                NaverCommerceProductOrderDetailRow,
                None,
                ("product_order_id",),
                introduced_in="sales_channel_split_v1",
            ),
        ),
    ),
    CollectionSyncMenu(
        menu_id="search_rank",
        label="검색/쇼핑 순위",
        description="OpenAPI/수기/업로드 기반 상품 순위 스냅샷",
        tables=(
            CollectionSyncTable("tracked_product_rank_daily", TrackedProductRankDaily, "date", ("date", "product_url", "keyword")),
            CollectionSyncTable("naver_product_rank_daily", NaverProductRankDaily, "date", ("date", "keyword", "rank")),
            CollectionSyncTable(
                "ad_rank_diagnosis_daily",
                AdRankDiagnosisDaily,
                "date",
                ("date", "product_url", "keyword", "gender", "age_band", "placement", "time_slot"),
            ),
        ),
    ),
    CollectionSyncMenu(
        menu_id="product_metrics",
        label="상품 상세 메트릭",
        description="상품 상세 CDP 메트릭과 리뷰/평점 일간 스냅샷",
        tables=(
            CollectionSyncTable("tracked_product_page_daily", TrackedProductPageDaily, "date", ("date", "product_url")),
            CollectionSyncTable("naver_product_review_daily", NaverProductReviewDaily, "date", ("date", "keyword", "product_id")),
        ),
    ),
    CollectionSyncMenu(
        menu_id="gfa_performance",
        label="GFA 성과",
        description="GFA 성과보고서 일간 원천 데이터",
        tables=(
            CollectionSyncTable(
                "naver_gfa_performance_daily",
                NaverGfaDaily,
                "date",
                ("date", "source", "campaign_name", "adgroup_name", "creative_id", "placement", "audience"),
                group_fields=("date", "source"),
            ),
        ),
    ),
    CollectionSyncMenu(
        menu_id="gfa_inventory",
        label="GFA 목록/소재 메타",
        description="GFA 캠페인/광고그룹 목록과 소재 분석용 사용자 메타",
        tables=(
            CollectionSyncTable("naver_gfa_campaign_inventory", NaverGfaCampaignInventory, None, ("ad_account_no", "campaign_type", "campaign_key")),
            CollectionSyncTable("naver_gfa_adgroup_inventory", NaverGfaAdgroupInventory, None, ("ad_account_no", "campaign_type", "adgroup_key")),
            CollectionSyncTable("naver_gfa_creative_meta", NaverGfaCreativeMeta, None, ("creative_id",)),
            CollectionSyncTable("naver_gfa_creative_detail", NaverGfaCreativeDetail, None, ("ad_account_no", "campaign_id", "adgroup_id", "creative_id")),
        ),
    ),
)

COLLECTION_SYNC_MENU_BY_ID = {item.menu_id: item for item in COLLECTION_SYNC_MENUS}


SKIPPED_UNSUPPORTED_SOURCE = "SKIPPED_UNSUPPORTED_SOURCE"


def _table_file_name(menu_id: str, table: CollectionSyncTable) -> str:
    return f"menus/{menu_id}/{table.table_name}.json"


def collection_sync_required_files(menu_id: str) -> list[str]:
    menu = _get_menu(menu_id)
    return [_table_file_name(menu.menu_id, table) for table in menu.tables]


def collection_sync_unsupported_tables(menu_id: str, manifest: MenuSyncManifest) -> list[str]:
    """
    Tables the source build does not produce for this menu, judged only from its own manifest:
    the menu summary must exist, and the table must be absent from both the declared table list and checksums.
    Missing files of declared tables are still errors (parse_and_validate_bundle / required-file check).
    """
    menu = _get_menu(menu_id)
    summary = next((item for item in manifest.menu_summaries if item.menu_id == menu.menu_id), None)
    if summary is None:
        return []
    declared = {table.table_name for table in summary.tables}
    unsupported: list[str] = []
    for table in menu.tables:
        if not table.introduced_in or table.table_name in declared:
            continue
        if _table_file_name(menu.menu_id, table) in manifest.checksums:
            continue
        unsupported.append(table.table_name)
    return unsupported


def export_collection_sync_bundle(
    db: Session,
    menu_id: str,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    target_dates: list[date] | None = None,
) -> tuple[MenuSyncMenuSummary, dict[str, bytes]]:
    menu = _get_menu(menu_id)
    scope_from, scope_to, chosen_dates = _resolve_scope(
        date_from=date_from,
        date_to=date_to,
        target_dates=target_dates,
        require_scope=_menu_requires_date_scope(menu),
    )
    tables: list[MenuSyncTableSummary] = []
    files: dict[str, bytes] = {}

    for table in menu.tables:
        if table.introduced_in and not _table_available(db, table):
            continue
        query = db.query(table.model)
        query = _apply_date_scope(query, table, date_from=scope_from, date_to=scope_to, target_dates=chosen_dates)
        order_columns = [getattr(table.model, field) for field in table.order_fields if hasattr(table.model, field)]
        if order_columns:
            query = query.order_by(*order_columns)
        rows = query.all()
        serialized = serialize_rows(rows, table.model)
        file_name = f"menus/{menu.menu_id}/{table.table_name}.json"
        files[file_name] = json.dumps(serialized, ensure_ascii=False, indent=2).encode("utf-8")
        tables.append(MenuSyncTableSummary(table_name=table.table_name, file_name=file_name, row_count=len(serialized)))

    return MenuSyncMenuSummary(menu_id=menu.menu_id, label=menu.label, tables=tables), files


def export_collection_sync_selection(
    db: Session,
    menu_id: str,
    selections: list[MenuSyncTableSelection],
) -> tuple[MenuSyncMenuSummary, dict[str, bytes]]:
    """Export only the selected table/day/group slices; unselected tables are written as empty files."""
    menu = _get_menu(menu_id)
    by_table: dict[str, list[MenuSyncTableSelection]] = defaultdict(list)
    table_names = {table.table_name for table in menu.tables}
    for selection in selections:
        if selection.menu_id != menu.menu_id:
            continue
        if selection.table_name not in table_names:
            raise ValueError(f"unknown_selection_table:{menu.menu_id}:{selection.table_name}")
        by_table[selection.table_name].append(selection)

    tables: list[MenuSyncTableSummary] = []
    files: dict[str, bytes] = {}
    for table in menu.tables:
        if table.introduced_in and not _table_available(db, table):
            continue
        rows: list[Any] = []
        for selection in by_table.get(table.table_name, []):
            rows.extend(_selection_query(db, table, selection).all())
        serialized = serialize_rows(rows, table.model)
        file_name = _table_file_name(menu.menu_id, table)
        files[file_name] = json.dumps(serialized, ensure_ascii=False, indent=2).encode("utf-8")
        tables.append(MenuSyncTableSummary(table_name=table.table_name, file_name=file_name, row_count=len(serialized)))
    return MenuSyncMenuSummary(menu_id=menu.menu_id, label=menu.label, tables=tables), files


def _selection_query(db: Session, table: CollectionSyncTable, selection: MenuSyncTableSelection):
    query = db.query(table.model)
    if table.date_field:
        dates = sorted(set(selection.dates))
        if not dates:
            raise ValueError(f"selection_dates_required:{table.table_name}")
        query = _apply_date_scope(query, table, date_from=None, date_to=None, target_dates=dates)
    elif not selection.whole_table:
        raise ValueError(f"selection_whole_table_required:{table.table_name}")
    if selection.groups:
        group_fields = [field for field in table.group_fields if field != table.date_field]
        if not group_fields:
            raise ValueError(f"selection_groups_unsupported:{table.table_name}")
        clauses = []
        for values in selection.groups:
            if len(values) != len(group_fields):
                raise ValueError(f"selection_group_shape:{table.table_name}")
            column_map = {column.name: column for column in table.model.__table__.columns}
            clauses.append(
                and_(
                    *[
                        getattr(table.model, field).is_(None)
                        if value is None
                        else getattr(table.model, field) == coerce_value(column_map[field], value)
                        for field, value in zip(group_fields, values)
                    ]
                )
            )
        query = query.filter(or_(*clauses))
    if selection.offset is not None or selection.limit is not None:
        if table.group_fields:
            raise ValueError(f"selection_paging_unsupported_for_group_table:{table.table_name}")
        # Pages of one slice must not overlap or skip rows, so the order is the full primary key.
        query = query.order_by(*[getattr(table.model, field) for field in _primary_key_fields(table.model)])
        if selection.offset:
            query = query.offset(selection.offset)
        if selection.limit:
            query = query.limit(selection.limit)
    return query


def import_collection_sync_bundle(
    db: Session,
    menu_id: str,
    entries: dict[str, bytes],
    *,
    unsupported_tables: list[str] | tuple[str, ...] = (),
) -> list[MenuSyncTableSummary]:
    menu = _get_menu(menu_id)
    skip = set(unsupported_tables)
    parsed: list[tuple[CollectionSyncTable, str, list]] = []
    for table in menu.tables:
        if table.table_name in skip:
            continue
        file_name = _table_file_name(menu.menu_id, table)
        try:
            rows = json.loads(entries[file_name].decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"invalid_json:{file_name}:{exc}") from exc
        if not isinstance(rows, list):
            raise ValueError(f"invalid_json_rows:{file_name}")
        if table.introduced_in:
            _validate_introduced_rows(table, file_name, rows)
        parsed.append((table, file_name, rows))

    summaries: list[MenuSyncTableSummary] = []
    for table in menu.tables:
        if table.table_name in skip:
            summaries.append(
                MenuSyncTableSummary(
                    table_name=table.table_name,
                    file_name=_table_file_name(menu.menu_id, table),
                    row_count=0,
                    skipped_reason=SKIPPED_UNSUPPORTED_SOURCE,
                )
            )
            continue
        _table, file_name, rows = next(item for item in parsed if item[0] is table)
        if table.introduced_in and not _table_available(db, table):
            summaries.append(
                MenuSyncTableSummary(
                    table_name=table.table_name,
                    file_name=file_name,
                    row_count=0,
                    skipped_reason=SKIPPED_TARGET_SCHEMA_MISSING,
                )
            )
            continue
        key_fields = _primary_key_fields(table.model)
        if table.group_fields:
            row_count, conflicts = _insert_missing_groups(db, table, rows, key_fields)
            summaries.append(
                MenuSyncTableSummary(
                    table_name=table.table_name,
                    file_name=file_name,
                    row_count=row_count,
                    conflict_group_count=len(conflicts),
                    conflict_groups=conflicts[:_CONFLICT_GROUP_SAMPLE_LIMIT] or None,
                    inserted_row_count=row_count,
                    updated_row_count=0,
                    deleted_row_count=0,
                )
            )
            continue
        row_count = _insert_missing_rows(db, table.model, rows, key_fields, date_table=table)
        summaries.append(
            MenuSyncTableSummary(
                table_name=table.table_name,
                file_name=file_name,
                row_count=row_count,
                inserted_row_count=row_count,
                updated_row_count=0,
                deleted_row_count=0,
            )
        )
    db.commit()
    return summaries


def _validate_introduced_rows(table: CollectionSyncTable, file_name: str, rows: list) -> None:
    column_map = {column.name: column for column in table.model.__table__.columns}
    key_fields = _primary_key_fields(table.model)
    for index, item in enumerate(rows):
        if not isinstance(item, dict):
            raise ValueError(f"invalid_rows:{file_name}:{index}:not_object")
        for field in key_fields:
            try:
                value = coerce_value(column_map[field], item.get(field))
            except Exception as exc:
                raise ValueError(f"invalid_rows:{file_name}:{index}:{field}:{exc}") from exc
            if value is None:
                raise ValueError(f"invalid_rows:{file_name}:{index}:{field}:missing")


def build_collection_sync_inventory(
    db: Session,
    *,
    menu_id: str,
    date_from: date | None = None,
    date_to: date | None = None,
) -> MenuSyncInventoryResponse:
    menu = _get_menu(menu_id)
    scope_from, scope_to, chosen_dates = _resolve_scope(
        date_from=date_from,
        date_to=date_to,
        target_dates=None,
        require_scope=_menu_requires_date_scope(menu),
    )
    tables: list[MenuSyncInventoryTableItem] = []
    for table in menu.tables:
        if table.introduced_in and not _table_available(db, table):
            continue
        query = db.query(table.model)
        query = _apply_date_scope(query, table, date_from=scope_from, date_to=scope_to, target_dates=chosen_dates)
        rows = query.all()
        if not table.date_field:
            tables.append(
                MenuSyncInventoryTableItem(
                    table_name=table.table_name,
                    days=[],
                )
            )
            continue
        grouped: dict[date, list[str]] = defaultdict(list)
        for row in rows:
            day = _row_day(table, getattr(row, table.date_field, None))
            if day is None:
                continue
            grouped[day].append(_row_key(table.model, row))
        tables.append(
            MenuSyncInventoryTableItem(
                table_name=table.table_name,
                days=[
                    MenuSyncInventoryDayItem(date=day, row_count=len(keys), keys=sorted(set(keys)))
                    for day, keys in sorted(grouped.items(), key=lambda item: item[0])
                ],
            )
        )
    return MenuSyncInventoryResponse(ok=True, menu_id=menu_id, date_from=scope_from, date_to=scope_to, tables=tables)


def _get_menu(menu_id: str) -> CollectionSyncMenu:
    menu = COLLECTION_SYNC_MENU_BY_ID.get(str(menu_id or "").strip())
    if not menu:
        raise ValueError(f"unsupported_collection_sync_menu:{menu_id}")
    return menu


def _resolve_scope(
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    target_dates: list[date] | None = None,
    require_scope: bool = True,
) -> tuple[date | None, date | None, list[date]]:
    chosen_dates = sorted({item for item in (target_dates or []) if item is not None})
    if date_from and date_to and date_to < date_from:
        raise ValueError("invalid_date_range")
    if chosen_dates:
        return None, None, chosen_dates
    if not require_scope:
        return None, None, []
    if date_from is None or date_to is None:
        raise ValueError("date_scope_required")
    return date_from, date_to, []


def _menu_requires_date_scope(menu: CollectionSyncMenu) -> bool:
    return any(bool(table.date_field) for table in menu.tables)


def _apply_date_scope(
    query,
    table: CollectionSyncTable,
    *,
    date_from: date | None,
    date_to: date | None,
    target_dates: list[date],
):
    if not table.date_field:
        return query
    column = getattr(table.model, table.date_field)
    if table.date_is_timestamp:
        if target_dates:
            return query.filter(
                or_(*[and_(column >= _kst_day_start(day), column < _kst_day_start(day + timedelta(days=1))) for day in target_dates])
            )
        if date_from is not None:
            query = query.filter(column >= _kst_day_start(date_from))
        if date_to is not None:
            query = query.filter(column < _kst_day_start(date_to + timedelta(days=1)))
        return query
    if target_dates:
        return query.filter(column.in_(target_dates))
    if date_from is not None:
        query = query.filter(column >= date_from)
    if date_to is not None:
        query = query.filter(column <= date_to)
    return query


def _kst_day_start(day: date) -> datetime:
    # Expressed in UTC: SQLite stores timestamps without offset (as UTC), PostgreSQL compares instants.
    return datetime.combine(day, time.min, tzinfo=KST).astimezone(timezone.utc)


def _row_day(table: CollectionSyncTable, value: Any) -> date | None:
    if value is None:
        return None
    if table.date_is_timestamp and isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(KST).date()
    return value


def _table_available(db: Session, table: CollectionSyncTable) -> bool:
    try:
        return bool(sa_inspect(db.get_bind()).has_table(table.model.__table__.name))
    except Exception:
        return False


def _primary_key_fields(model: Any) -> tuple[str, ...]:
    return tuple(column.name for column in model.__table__.primary_key.columns)


def _row_key(model: Any, row: Any) -> str:
    return "|".join(str(getattr(row, field, "") or "") for field in _primary_key_fields(model))


def _insert_missing_rows(
    db: Session,
    model: Any,
    rows: list[dict[str, Any]],
    key_fields: tuple[str, ...],
    *,
    date_table: CollectionSyncTable | None = None,
) -> int:
    if not rows:
        return 0
    column_map = {column.name: column for column in model.__table__.columns}
    deduped: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        key = _normalized_key(coerce_value(column_map[field], item.get(field)) for field in key_fields)
        if any(value is None for value in key):
            continue
        deduped[key] = item
    if not deduped:
        return 0

    query = db.query(*[getattr(model, field) for field in key_fields])
    if date_table is not None and date_table.date_is_timestamp and date_table.date_field:
        stamps = [
            value
            for value in (coerce_value(column_map[date_table.date_field], item.get(date_table.date_field)) for item in deduped.values())
            if isinstance(value, datetime)
        ]
        if stamps:
            column = getattr(model, date_table.date_field)
            query = query.filter(column >= min(stamps), column <= max(stamps))
    elif "date" in column_map:
        dates = sorted(
            {
                coerce_value(column_map["date"], item.get("date"))
                for item in deduped.values()
                if item.get("date") is not None
            }
        )
        if dates:
            query = query.filter(getattr(model, "date").in_(dates))
    elif "payment_date" in column_map:
        dates = sorted(
            {
                coerce_value(column_map["payment_date"], item.get("payment_date"))
                for item in deduped.values()
                if item.get("payment_date") is not None
            }
        )
        if dates:
            query = query.filter(getattr(model, "payment_date").in_(dates))
    existing_keys = {_normalized_key(row) for row in query.all()}

    inserted = 0
    for key, item in deduped.items():
        if key in existing_keys:
            continue
        db.add(model(**_row_payload(model, item)))
        inserted += 1
    return inserted


def _normalized_key(values: Any) -> tuple[Any, ...]:
    out: list[Any] = []
    for value in values:
        if isinstance(value, datetime) and value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        out.append(value)
    return tuple(out)


def _row_payload(model: Any, item: dict[str, Any]) -> dict[str, Any]:
    payload = {}
    for column in model.__table__.columns:
        if column.name not in item:
            continue
        payload[column.name] = coerce_value(column, item.get(column.name))
    return payload


def _comparable(value: Any) -> Any:
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, int) and not isinstance(value, bool):
        return Decimal(value)
    return value


def _insert_missing_groups(
    db: Session,
    table: CollectionSyncTable,
    rows: list[dict[str, Any]],
    key_fields: tuple[str, ...],
) -> tuple[int, list[str]]:
    model = table.model
    column_map = {column.name: column for column in model.__table__.columns}
    compare_columns = [name for name in column_map if name not in _GROUP_COMPARE_IGNORED_COLUMNS]
    incoming: dict[tuple[Any, ...], dict[tuple[Any, ...], dict[str, Any]]] = defaultdict(dict)
    for item in rows:
        if not isinstance(item, dict):
            continue
        key = _normalized_key(coerce_value(column_map[field], item.get(field)) for field in key_fields)
        if any(value is None for value in key):
            continue
        group = tuple(coerce_value(column_map[field], item.get(field)) for field in table.group_fields)
        incoming[group][key] = _row_payload(model, item)
    if not incoming:
        return 0, []

    query = db.query(model)
    if table.date_field and table.date_field in table.group_fields:
        date_index = table.group_fields.index(table.date_field)
        query = query.filter(getattr(model, table.date_field).in_(sorted({group[date_index] for group in incoming})))
    existing_keys: set[tuple[Any, ...]] = set()
    existing_groups: dict[tuple[Any, ...], dict[tuple[Any, ...], Any]] = defaultdict(dict)
    for row in query.all():
        key = _normalized_key(getattr(row, field) for field in key_fields)
        existing_keys.add(key)
        group = tuple(getattr(row, field) for field in table.group_fields)
        if group in incoming:
            existing_groups[group][key] = row

    inserted = 0
    conflicts: list[str] = []
    for group in sorted(incoming, key=lambda item: tuple(str(value) for value in item)):
        items = incoming[group]
        current = existing_groups.get(group)
        label = "|".join(str(value) for value in group)
        if current:
            if not _same_group(current, items, compare_columns):
                conflicts.append(label)
            continue
        if any(key in existing_keys for key in items):
            conflicts.append(label)
            continue
        for payload in items.values():
            db.add(model(**payload))
        inserted += len(items)
    return inserted, conflicts


def _same_group(current: dict[tuple[Any, ...], Any], items: dict[tuple[Any, ...], dict[str, Any]], compare_columns: list[str]) -> bool:
    if set(current) != set(items):
        return False
    for key, payload in items.items():
        row = current[key]
        for name in compare_columns:
            if name not in payload:
                continue
            if _comparable(getattr(row, name, None)) != _comparable(payload.get(name)):
                return False
    return True
