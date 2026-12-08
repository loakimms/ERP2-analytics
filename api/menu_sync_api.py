from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime
from typing import Callable

from fastapi import Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from admin_users import require_role_level
from menu_sync_registry import (
    build_menu_sync_inventory,
    build_bundle_readme,
    build_menu_sync_bundle,
    build_menu_sync_summary_for_request,
    import_menu_sync_bundle,
    list_menu_sync_items,
    parse_and_validate_bundle,
)
from menu_sync_collection_status import reconcile_collection_jobs_after_menu_sync_import
from schemas import (
    MenuSyncExportRequest,
    MenuSyncInventoryRequest,
    MenuSyncInventoryResponse,
    MenuSyncImportResponse,
    MenuSyncMenusResponse,
    MenuSyncPreviewResponse,
    MenuSyncSummaryRequest,
    MenuSyncSummaryResponse,
)


def _filename_for_bundle(menu_ids: list[str]) -> str:
    safe_ids = "_".join(menu_ids)
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    return f"menu_sync_{safe_ids}_{ts}.zip"


def _build_zip_bytes(manifest, files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", manifest.model_dump_json(indent=2))
        zf.writestr("README.txt", build_bundle_readme(manifest))
        for file_name, data in files.items():
            zf.writestr(file_name, data)
    return buf.getvalue()


def _read_zip_entries(raw: bytes) -> dict[str, bytes]:
    try:
        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            return {name: zf.read(name) for name in zf.namelist()}
    except Exception as exc:
        raise ValueError(f"invalid_zip:{exc}") from exc


def _import_counts(imported_tables: list) -> dict[str, int]:
    counts = {"source": 0, "processed": 0, "inserted": 0, "updated": 0, "unchanged": 0, "deleted": 0, "excluded": 0, "blocked": 0, "skipped": 0, "failed": 0}
    for table in imported_tables:
        source = int(table.source_row_count or 0)
        counts["source"] += source
        if table.blocked_reason:
            counts["blocked"] += source
            continue
        if table.skipped_reason:
            counts["skipped"] += source
            continue
        counts["processed"] += int(table.row_count or 0)
        counts["inserted"] += int(table.inserted_row_count if table.inserted_row_count is not None else table.row_count or 0)
        counts["updated"] += int(table.updated_row_count or 0)
        counts["unchanged"] += int(table.unchanged_row_count or 0)
        counts["deleted"] += int(table.deleted_row_count or 0)
        counts["excluded"] += int(table.excluded_row_count or 0)
    return counts


def register_menu_sync_routes(app, *, get_db_dep, after_import: Callable[[list], list[str]] | None = None) -> None:
    @app.get("/menu-sync/menus", response_model=MenuSyncMenusResponse)
    def menu_sync_menus(request: Request):
        require_role_level(request, minimum="ops_admin")
        return MenuSyncMenusResponse(ok=True, menus=list_menu_sync_items())

    @app.post("/menu-sync/preview", response_model=MenuSyncPreviewResponse)
    def menu_sync_preview(
        payload: MenuSyncExportRequest,
        request: Request,
        db: Session = Depends(get_db_dep),
    ):
        require_role_level(request, minimum="ops_admin")
        try:
            manifest, _files = build_menu_sync_bundle(db, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return MenuSyncPreviewResponse(ok=True, manifest=manifest)

    @app.post("/menu-sync/inventory", response_model=MenuSyncInventoryResponse)
    def menu_sync_inventory(
        payload: MenuSyncInventoryRequest,
        request: Request,
        db: Session = Depends(get_db_dep),
    ):
        require_role_level(request, minimum="ops_admin")
        try:
            return build_menu_sync_inventory(
                db,
                menu_id=payload.menu_id,
                date_from=payload.date_from,
                date_to=payload.date_to,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/menu-sync/summary", response_model=MenuSyncSummaryResponse)
    def menu_sync_summary(
        payload: MenuSyncSummaryRequest,
        request: Request,
        db: Session = Depends(get_db_dep),
    ):
        require_role_level(request, minimum="ops_admin")
        try:
            return build_menu_sync_summary_for_request(db, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/menu-sync/export")
    def menu_sync_export(
        payload: MenuSyncExportRequest,
        request: Request,
        db: Session = Depends(get_db_dep),
    ):
        require_role_level(request, minimum="ops_admin")
        try:
            manifest, files = build_menu_sync_bundle(db, payload)
            body = _build_zip_bytes(manifest, files)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        filename = _filename_for_bundle(manifest.menus)
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
        return StreamingResponse(io.BytesIO(body), media_type="application/zip", headers=headers)

    @app.post("/menu-sync/import", response_model=MenuSyncImportResponse)
    async def menu_sync_import(
        request: Request,
        file: UploadFile = File(...),
        db: Session = Depends(get_db_dep),
    ):
        require_role_level(request, minimum="ops_admin")
        try:
            raw = await file.read()
            entries = _read_zip_entries(raw)
            manifest, validated_entries = parse_and_validate_bundle(entries)
            imported_tables = import_menu_sync_bundle(db, manifest, validated_entries)
            written_tables = [
                table for table in imported_tables if not table.blocked_reason and not table.skipped_reason
            ]
            collection_reconciled = reconcile_collection_jobs_after_menu_sync_import(
                db,
                manifest=manifest,
                imported_tables=written_tables,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        protected_skipped = [
            {"table_name": table.table_name, "source_row_count": table.source_row_count, "reason": table.blocked_reason}
            for table in imported_tables
            if table.blocked_reason
        ]
        skipped_datasets = [
            {"table_name": table.table_name, "file_name": table.file_name, "reason": table.skipped_reason}
            for table in imported_tables
            if table.skipped_reason
        ]
        sync_status = "SUCCESS_WITH_SKIPPED_DATASET" if skipped_datasets else "SUCCESS"
        source_info = {
            "source_image_tag": manifest.source_image_tag,
            "source_api_version": manifest.source_api_version,
            "schema_version": manifest.schema_version,
        }
        if skipped_datasets:
            print(
                "[menu-sync] import "
                + sync_status
                + " skipped="
                + ",".join(f"{item['table_name']}:{item['reason']}" for item in skipped_datasets)
                + f" source_image_tag={manifest.source_image_tag or '-'}"
                + f" source_api_version={manifest.source_api_version or '-'}"
            )
        counts = _import_counts(imported_tables)
        print(
            "[menu-sync] import "
            + sync_status
            + f" menus={','.join(manifest.menus)}"
            + "".join(f" {key}={value}" for key, value in counts.items())
            + " collection_status=unchanged"
        )
        derived_tasks: list[str] = []
        if after_import is not None:
            try:
                derived_tasks = list(after_import(written_tables) or [])
            except Exception as exc:
                print(f"[menu-sync] after_import hook failed: {exc}")
        return MenuSyncImportResponse(
            ok=True,
            menus=manifest.menus,
            imported_tables=imported_tables,
            detail=json.dumps(
                {
                    "generated_at": manifest.generated_at.isoformat(),
                    "menus": manifest.menus,
                    "collection_reconciled": collection_reconciled,
                    "collection_status_policy": "unchanged_by_menu_sync",
                    "counts": counts,
                    "derived_tasks_started": derived_tasks,
                    "protected_skipped": protected_skipped,
                    "sync_status": sync_status,
                    "skipped_datasets": skipped_datasets,
                    "source": source_info,
                },
                ensure_ascii=False,
            ),
            sync_status=sync_status,
            skipped_datasets=[item["table_name"] for item in skipped_datasets],
            source_image_tag=manifest.source_image_tag,
            source_api_version=manifest.source_api_version,
            counts=counts,
        )
