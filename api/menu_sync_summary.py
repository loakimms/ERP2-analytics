from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Text, and_, case, cast, func, literal
from sqlalchemy.dialects.postgresql import BIT
from sqlalchemy.orm import Session

from menu_sync_collection import (
    COLLECTION_SYNC_MENU_BY_ID,
    CollectionSyncTable,
    _primary_key_fields,
    _table_available,
)
from menu_sync_tracking import (
    MENU_ID as PRODUCT_TRACKING_MENU_ID,
    _DATE_TABLES as TRACKING_DATE_TABLES,
    _REFERENCE_TABLES as TRACKING_REFERENCE_TABLES,
)
from schemas import (
    MenuSyncSummaryMenu,
    MenuSyncSummaryResponse,
    MenuSyncSummaryTable,
    MenuSyncSummaryUnit,
)

SUMMARY_VERSION = "menu_sync_summary_v1"
KST = timezone(timedelta(hours=9))
# Key text: every key column as text, NULL as \N, joined by the unit separator. Dates are ISO days and
# timestamps are UTC "YYYY-MM-DD HH:MM:SS.ffffff", so both databases produce the same text for the same row.
_KEY_SEPARATOR = "\x1f"
_NULL_TOKEN = "\\N"
_STREAM_BATCH = 5000
# product_tracking exports this table filtered by tracked keywords/products, so its full-table fingerprint
# cannot converge through that menu; search_rank carries it in full and decides for it.
_TRACKING_NON_DECIDING_TABLES = {"naver_product_rank_daily"}


@dataclass(frozen=True)
class SummaryTableSpec:
    table_name: str
    model: Any
    key_fields: tuple[str, ...]
    date_field: str | None
    date_is_timestamp: bool = False
    group_fields: tuple[str, ...] = ()
    decides: bool = True
    introduced: bool = False


def summary_specs_for_menu(menu_id: str) -> list[SummaryTableSpec] | None:
    """Tables a menu imports by key (insert-missing), with the key fields the import compares. None: not diffable."""
    menu = COLLECTION_SYNC_MENU_BY_ID.get(menu_id)
    if menu is not None:
        return [_collection_spec(table) for table in menu.tables]
    if menu_id == PRODUCT_TRACKING_MENU_ID:
        specs = [
            SummaryTableSpec(name, model, tuple(keys), None)
            for name, model, keys, _ignored in TRACKING_REFERENCE_TABLES
        ]
        specs.extend(
            SummaryTableSpec(name, model, tuple(keys), "date", decides=name not in _TRACKING_NON_DECIDING_TABLES)
            for name, model, keys in TRACKING_DATE_TABLES
        )
        return specs
    return None


def _collection_spec(table: CollectionSyncTable) -> SummaryTableSpec:
    group_fields = tuple(field for field in table.group_fields if field != table.date_field)
    return SummaryTableSpec(
        table_name=table.table_name,
        model=table.model,
        key_fields=_primary_key_fields(table.model),
        date_field=table.date_field,
        date_is_timestamp=table.date_is_timestamp,
        group_fields=group_fields if table.group_fields else (),
        introduced=bool(table.introduced_in),
    )


def build_menu_sync_summary(
    db: Session,
    *,
    menu_ids: list[str],
    date_from: date | None,
    date_to: date | None,
    include_undated: bool,
    protected_menu_ids: Iterable[str] = (),
    runtime_role: str | None = None,
) -> MenuSyncSummaryResponse:
    if date_from and date_to and date_to < date_from:
        raise ValueError("invalid_date_range")
    protected = set(protected_menu_ids)
    menus: list[MenuSyncSummaryMenu] = []
    for menu_id in menu_ids:
        specs = summary_specs_for_menu(menu_id)
        if specs is None:
            menus.append(
                MenuSyncSummaryMenu(menu_id=menu_id, date_scoped=False, diffable=False, import_protected=menu_id in protected)
            )
            continue
        date_scoped = any(spec.date_field for spec in specs)
        if date_scoped and (date_from is None or date_to is None):
            raise ValueError("date_scope_required")
        tables: list[MenuSyncSummaryTable] = []
        for spec in specs:
            if not spec.date_field and not include_undated:
                continue
            available = _table_available(db, _AvailabilityProbe(spec.model)) if spec.introduced else True
            units = summarize_table(db, spec, date_from=date_from, date_to=date_to) if available else []
            tables.append(
                MenuSyncSummaryTable(
                    table_name=spec.table_name,
                    available=available,
                    date_scoped=bool(spec.date_field),
                    grouped=bool(spec.group_fields),
                    decides=spec.decides,
                    units=units,
                )
            )
        menus.append(
            MenuSyncSummaryMenu(
                menu_id=menu_id,
                date_scoped=date_scoped,
                diffable=True,
                import_protected=menu_id in protected,
                tables=tables,
            )
        )
    return MenuSyncSummaryResponse(
        ok=True,
        summary_version=SUMMARY_VERSION,
        runtime_role=runtime_role,
        date_from=date_from,
        date_to=date_to,
        menus=menus,
    )


class _AvailabilityProbe:
    def __init__(self, model: Any) -> None:
        self.model = model


def summarize_table(db: Session, spec: SummaryTableSpec, *, date_from: date | None, date_to: date | None) -> list[MenuSyncSummaryUnit]:
    if db.get_bind().dialect.name == "postgresql":
        return _summarize_sql(db, spec, date_from=date_from, date_to=date_to)
    return _summarize_stream(db, spec, date_from=date_from, date_to=date_to)


def _columns(spec: SummaryTableSpec, names: tuple[str, ...]) -> list[Any]:
    return [getattr(spec.model, name) for name in names]


def _scope_filters(spec: SummaryTableSpec, date_from: date | None, date_to: date | None) -> list[Any]:
    if not spec.date_field:
        return []
    column = getattr(spec.model, spec.date_field)
    filters: list[Any] = []
    if spec.date_is_timestamp:
        if date_from is not None:
            filters.append(column >= _kst_day_start(date_from))
        if date_to is not None:
            filters.append(column < _kst_day_start(date_to + timedelta(days=1)))
        return filters
    if date_from is not None:
        filters.append(column >= date_from)
    if date_to is not None:
        filters.append(column <= date_to)
    return filters


def _kst_day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=KST).astimezone(timezone.utc)


def _sql_text(column: Any) -> Any:
    column_type = column.type
    if isinstance(column_type, DateTime):
        value = func.timezone("UTC", column) if column_type.timezone else column
        text = func.to_char(value, "YYYY-MM-DD HH24:MI:SS.US")
    elif isinstance(column_type, Date):
        text = func.to_char(column, "YYYY-MM-DD")
    elif isinstance(column_type, Boolean):
        text = case((column.is_(None), None), (column.is_(True), literal("t")), else_=literal("f"))
    else:
        text = cast(column, Text)
    return func.coalesce(text, literal(_NULL_TOKEN))


def _sql_day(spec: SummaryTableSpec) -> Any:
    column = getattr(spec.model, spec.date_field)
    if spec.date_is_timestamp:
        return cast(func.timezone("Asia/Seoul", column), Date)
    return cast(column, Date)


def _summarize_sql(db: Session, spec: SummaryTableSpec, *, date_from: date | None, date_to: date | None) -> list[MenuSyncSummaryUnit]:
    key_text = func.concat_ws(literal(_KEY_SEPARATOR), *[_sql_text(column) for column in _columns(spec, spec.key_fields)])
    key_hash = cast(cast(func.concat(literal("x"), func.substr(func.md5(key_text), 1, 16)), BIT(64)), BigInteger)
    group_columns = _columns(spec, spec.group_fields)
    dimensions: list[Any] = []
    if spec.date_field:
        dimensions.append(_sql_day(spec).label("d"))
    dimensions.extend(column.label(f"g{index}") for index, column in enumerate(group_columns))
    query = db.query(*dimensions, func.count().label("n"), func.sum(key_hash).label("h")).select_from(spec.model)
    filters = _scope_filters(spec, date_from, date_to)
    if filters:
        query = query.filter(and_(*filters))
    if dimensions:
        query = query.group_by(*[item.element for item in dimensions])
    units: list[MenuSyncSummaryUnit] = []
    for row in query.all():
        count = int(row.n or 0)
        if count <= 0:
            continue
        units.append(
            MenuSyncSummaryUnit(
                d=row.d if spec.date_field else None,
                g=[_group_value(getattr(row, f"g{index}")) for index in range(len(group_columns))] if group_columns else None,
                n=count,
                h=str(int(row.h or 0)),
            )
        )
    return _sorted_units(units)


def _summarize_stream(db: Session, spec: SummaryTableSpec, *, date_from: date | None, date_to: date | None) -> list[MenuSyncSummaryUnit]:
    key_columns = _columns(spec, spec.key_fields)
    group_columns = _columns(spec, spec.group_fields)
    extra = [getattr(spec.model, spec.date_field)] if spec.date_field else []
    query = db.query(*key_columns, *group_columns, *extra)
    filters = _scope_filters(spec, date_from, date_to)
    if filters:
        query = query.filter(and_(*filters))
    key_count = len(key_columns)
    group_count = len(group_columns)
    counts: dict[tuple, int] = defaultdict(int)
    sums: dict[tuple, int] = defaultdict(int)
    for row in query.execution_options(stream_results=True).yield_per(_STREAM_BATCH):
        values = tuple(row)
        key_text = _KEY_SEPARATOR.join(_python_text(value) for value in values[:key_count])
        groups = tuple(_group_value(value) for value in values[key_count : key_count + group_count])
        day = _python_day(spec, values[-1]) if spec.date_field else None
        unit_key = (day, groups)
        counts[unit_key] += 1
        sums[unit_key] += key_hash_value(key_text)
    units = [
        MenuSyncSummaryUnit(d=day, g=list(groups) if group_count else None, n=counts[(day, groups)], h=str(sums[(day, groups)]))
        for (day, groups) in counts
    ]
    return _sorted_units(units)


def key_hash_value(key_text: str) -> int:
    value = int(hashlib.md5(key_text.encode("utf-8")).hexdigest()[:16], 16)
    return value - (1 << 64) if value >= (1 << 63) else value


def _python_text(value: Any) -> str:
    if value is None:
        return _NULL_TOKEN
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.strftime("%Y-%m-%d %H:%M:%S.%f")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "t" if value else "f"
    return str(value)


def _python_day(spec: SummaryTableSpec, value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if spec.date_is_timestamp:
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            return value.astimezone(KST).date()
        return value.date()
    return value


def _group_value(value: Any) -> str | None:
    return None if value is None else _python_text(value)


def _sorted_units(units: list[MenuSyncSummaryUnit]) -> list[MenuSyncSummaryUnit]:
    return sorted(units, key=lambda unit: (unit.d.isoformat() if unit.d else "", [item or "" for item in (unit.g or [])]))
