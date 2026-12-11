from __future__ import annotations

import json
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from db import AppSetting
from schemas import MenuSyncManifest, MenuSyncTableSummary

KST = ZoneInfo("Asia/Seoul")
# app_settings key prefix for "this collection task received rows through menu sync".
# A receipt is display-only: it never creates collection_job_run rows, so auto-retry and
# partial/waiting states stay with the collector.
MENU_SYNC_RECEIPT_KEY_PREFIX = "menu_sync_receipt:"


TABLE_TO_COLLECTION_TASKS: dict[str, tuple[str, ...]] = {
    "naver_commerce_product_order_raw": ("sales_orders",),
    "naver_commerce_product_sales_daily": ("sales_orders",),
    "naver_smartstore_purchase_keyword_daily": ("purchase_keywords",),
    "naver_smartstore_search_query_daily": ("purchase_keywords",),
    "naver_smartstore_search_query_product_daily": ("purchase_keywords",),
    "naver_smartstore_visit_path_daily": ("store_visit_path",),
    "naver_ad_keyword_daily": ("ads_daily",),
    "naver_ad_searchword_daily": ("ads_daily", "ads_searchword_daily"),
    "naver_ad_creative_daily": ("ads_daily", "ads_creative_report_daily"),
    "naver_gfa_performance_daily": ("gfa_performance_daily",),
    "naver_gfa_campaign_inventory": ("gfa_campaign_inventory",),
    "naver_gfa_adgroup_inventory": ("gfa_adgroup_inventory",),
    "naver_gfa_creative_detail": ("gfa_creative_detail",),
    "tracked_product_rank_daily": ("rank_openapi",),
    "tracked_product_page_daily": ("page_metrics_cdp",),
    "naver_product_review_daily": ("page_metrics_cdp", "review_daily_backfill"),
    "tracked_product_index_score_daily": ("product_index_daily",),
    "ad_rank_diagnosis_daily": ("ad_rank_diagnosis_cdp",),
    "naver_review_raw": ("reviews_collect", "review_reply_backfill"),
    "naver_review_reply_raw": ("review_reply_backfill",),
    "commerce_qna_raw": ("qna_collect",),
    # 2026-12-11: keyword volume refreshes travel through product_tracking sync (newer rows only).
    "tracked_product_manual_keyword": ("keyword_volumes_daily",),
}

# Run mode of the synthetic collection_job_run rows older releases wrote after a menu sync import.
# Those rows are a sync trace, not a collector result, and must not count as collection success.
MENU_SYNC_RUN_MODE = "menu_sync"


def _written_row_count(summary: MenuSyncTableSummary) -> int:
    if summary.inserted_row_count is not None:
        return max(0, int(summary.inserted_row_count or 0)) + max(0, int(summary.updated_row_count or 0))
    return max(0, int(summary.row_count or 0))


def _manifest_target_range(manifest: MenuSyncManifest) -> tuple[date, date]:
    dates = sorted({item for item in (manifest.target_dates or []) if item is not None})
    if dates:
        return dates[0], dates[-1]
    if manifest.date_from and manifest.date_to:
        return manifest.date_from, manifest.date_to
    if manifest.date_from:
        return manifest.date_from, manifest.date_from
    if manifest.date_to:
        return manifest.date_to, manifest.date_to
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()
    return today, today


def reconcile_collection_jobs_after_menu_sync_import(
    db: Session,
    *,
    manifest: MenuSyncManifest,
    imported_tables: list[MenuSyncTableSummary],
) -> list[dict]:
    """
    Report which collection tasks received rows from a menu sync import.

    Menu sync completion is not collection completion: no collection_job_run is written, so
    partial / waiting / auto-retry states stay with the collector. Date coverage in the
    collection hub is computed from the stored rows, so synced rows still show up there.
    """
    task_tables: dict[str, dict[str, int]] = {}
    for summary in imported_tables:
        written = _written_row_count(summary)
        if written <= 0:
            continue
        for task_id in TABLE_TO_COLLECTION_TASKS.get(summary.table_name, ()):
            task_tables.setdefault(task_id, {})[summary.table_name] = written
    if not task_tables:
        return []
    date_from, date_to = _manifest_target_range(manifest)
    results = [
        {
            "task_id": task_id,
            "collection_status": "unchanged",
            "rows_written": sum(rows_by_table.values()),
            "rows_by_table": rows_by_table,
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
        }
        for task_id, rows_by_table in sorted(task_tables.items())
    ]
    try:
        record_menu_sync_receipts(db, results)
    except Exception as exc:  # The receipt is a display hint; never fail the import over it.
        db.rollback()
        print(f"[menu-sync] receipt record failed: {exc}")
    return results


def _parse_receipt(value: str | None) -> dict | None:
    try:
        data = json.loads(value or "")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("synced_at") else None


def _receipt_kst_date(receipt: dict) -> date | None:
    try:
        synced = datetime.fromisoformat(str(receipt.get("synced_at")))
    except (TypeError, ValueError):
        return None
    if synced.tzinfo is None:
        synced = synced.replace(tzinfo=timezone.utc)
    return synced.astimezone(KST).date()


def record_menu_sync_receipts(db: Session, results: list[dict], *, now: datetime | None = None) -> None:
    """Store, per collection task, when menu sync last delivered rows. Same-day imports accumulate."""
    if not results:
        return
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    today = now_utc.astimezone(KST).date()
    for item in results:
        key = MENU_SYNC_RECEIPT_KEY_PREFIX + str(item["task_id"])
        row = db.query(AppSetting).filter(AppSetting.key == key).one_or_none()
        previous = _parse_receipt(row.value if row is not None else None)
        receipt = {
            "synced_at": now_utc.isoformat(),
            "date_from": item["date_from"],
            "date_to": item["date_to"],
            "rows_written": int(item["rows_written"]),
        }
        if previous is not None and _receipt_kst_date(previous) == today:
            receipt["date_from"] = min(str(previous.get("date_from") or receipt["date_from"]), receipt["date_from"])
            receipt["date_to"] = max(str(previous.get("date_to") or receipt["date_to"]), receipt["date_to"])
            receipt["rows_written"] += int(previous.get("rows_written") or 0)
        value = json.dumps(receipt, ensure_ascii=False)
        if row is None:
            db.add(AppSetting(key=key, value=value))
        else:
            row.value = value
            row.updated_at = now_utc
    db.commit()


def read_today_menu_sync_receipt(db: Session, task_id: str, *, today: date | None = None) -> dict | None:
    """The task's menu sync receipt if it was recorded today (KST), else None."""
    row = db.query(AppSetting).filter(AppSetting.key == MENU_SYNC_RECEIPT_KEY_PREFIX + str(task_id)).one_or_none()
    receipt = _parse_receipt(row.value if row is not None else None)
    if receipt is None:
        return None
    target = today or datetime.now(KST).date()
    return receipt if _receipt_kst_date(receipt) == target else None
