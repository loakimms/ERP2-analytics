from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from db import NaverReviewRaw, NaverReviewReplyRaw, ReviewReplyDraft, ReviewReplyFeedbackKnowledge
from menu_sync_common import new_import_stats, order_by_query, serialize_rows, upsert_rows
from review_reply_integrity import is_valid_reply_body
from schemas import MenuSyncMenuSummary, MenuSyncTableSummary


MENU_ID = "review_reply"
MENU_LABEL = "리뷰 관리"
MENU_DESCRIPTION = "리뷰 원문, 판매자 답글 원문, 답글 초안, 피드백 지식 전체"

_FILE_PREFIX = "menus/review_reply"

_PRESERVED_REPLY_STATUSES = {"collected", "manual_completed", "seller_deleted", "seller_blocked"}

_EXPORT_TABLES: list[tuple[str, Any, tuple[str, ...]]] = [
    ("naver_review_raw", NaverReviewRaw, ("review_key",)),
    ("naver_review_reply_raw", NaverReviewReplyRaw, ("review_key",)),
    ("review_reply_draft", ReviewReplyDraft, ("generated_at", "draft_id")),
    ("review_reply_feedback_knowledge", ReviewReplyFeedbackKnowledge, ("created_at", "knowledge_id")),
]


def review_reply_required_files() -> list[str]:
    return [f"{_FILE_PREFIX}/{table_name}.json" for table_name, _model, _keys in _EXPORT_TABLES]


def export_review_reply_bundle(db: Session) -> tuple[MenuSyncMenuSummary, dict[str, bytes]]:
    tables: list[MenuSyncTableSummary] = []
    files: dict[str, bytes] = {}
    for table_name, model, order_fields in _EXPORT_TABLES:
        rows = order_by_query(db, model, order_fields).all()
        serialized = serialize_rows(rows, model)
        file_name = f"{_FILE_PREFIX}/{table_name}.json"
        files[file_name] = json.dumps(serialized, ensure_ascii=False, indent=2).encode("utf-8")
        tables.append(
            MenuSyncTableSummary(
                table_name=table_name,
                file_name=file_name,
                row_count=len(serialized),
            )
        )
    return (
        MenuSyncMenuSummary(
            menu_id=MENU_ID,
            label=MENU_LABEL,
            tables=tables,
        ),
        files,
    )


def _insert_missing_by_id(db: Session, model: Any, rows: list[dict[str, Any]], id_field: str, stats: dict[str, int] | None = None) -> int:
    incoming = {str(item.get(id_field) or "").strip(): item for item in rows if str(item.get(id_field) or "").strip()}
    if not incoming:
        return 0
    id_column = getattr(model, id_field)
    existing: set[str] = set()
    ids = sorted(incoming)
    for start in range(0, len(ids), 500):
        existing.update(str(value or "").strip() for (value,) in db.query(id_column).filter(id_column.in_(ids[start : start + 500])).all())
    missing = [incoming[key] for key in ids if key not in existing]
    return upsert_rows(db, model, missing, (id_field,), stats=stats) if missing else 0


def _keep_receiving_reply_state(db: Session, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = sorted({str(item.get("review_key") or "").strip() for item in rows} - {""})
    existing: dict[str, tuple[bool, str]] = {}
    for start in range(0, len(keys), 500):
        for key, flag, status in (
            db.query(NaverReviewRaw.review_key, NaverReviewRaw.reply_exists_flag, NaverReviewRaw.reply_collect_status)
            .filter(NaverReviewRaw.review_key.in_(keys[start : start + 500]))
            .all()
        ):
            existing[str(key)] = (bool(flag), str(status or "").strip())
    out: list[dict[str, Any]] = []
    for item in rows:
        prev = existing.get(str(item.get("review_key") or "").strip())
        if prev is not None:
            prev_flag, prev_status = prev
            incoming_status = str(item.get("reply_collect_status") or "").strip()
            if prev_flag and not item.get("reply_exists_flag"):
                item = {**item, "reply_exists_flag": True, "reply_collect_status": prev_status or incoming_status}
            elif prev_status in _PRESERVED_REPLY_STATUSES and incoming_status not in _PRESERVED_REPLY_STATUSES:
                item = {**item, "reply_collect_status": prev_status}
        out.append(item)
    return out


def _merge_reply_rows(db: Session, rows: list[dict[str, Any]], stats: dict[str, int] | None = None) -> int:
    incoming = {str(item.get("review_key") or "").strip(): item for item in rows if str(item.get("review_key") or "").strip()}
    if not incoming:
        return 0
    keys = sorted(incoming)
    existing: dict[str, Any] = {}
    for start in range(0, len(keys), 500):
        for key, reply_text in (
            db.query(NaverReviewReplyRaw.review_key, NaverReviewReplyRaw.reply_text)
            .filter(NaverReviewReplyRaw.review_key.in_(keys[start : start + 500]))
            .all()
        ):
            existing[str(key)] = reply_text
    to_write = [
        incoming[key]
        for key in keys
        if key not in existing
        or (not is_valid_reply_body(existing[key]) and is_valid_reply_body(incoming[key].get("reply_text")))
    ]
    return upsert_rows(db, NaverReviewReplyRaw, to_write, ("review_key",), stats=stats) if to_write else 0


def import_review_reply_bundle(db: Session, entries: dict[str, bytes]) -> list[MenuSyncTableSummary]:
    required = set(review_reply_required_files())
    missing = [name for name in required if name not in entries]
    if missing:
        raise ValueError(f"missing_required_file:{missing[0]}")

    decoded: dict[str, list[dict[str, Any]]] = {}
    for file_name in review_reply_required_files():
        try:
            decoded[file_name] = json.loads(entries[file_name].decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"invalid_json:{file_name}:{exc}") from exc

    raw_file = f"{_FILE_PREFIX}/naver_review_raw.json"
    reply_file = f"{_FILE_PREFIX}/naver_review_reply_raw.json"
    draft_file = f"{_FILE_PREFIX}/review_reply_draft.json"
    knowledge_file = f"{_FILE_PREFIX}/review_reply_feedback_knowledge.json"

    review_keys = {str(item.get("review_key") or "").strip() for item in decoded[raw_file]}
    reply_review_keys = {str(item.get("review_key") or "").strip() for item in decoded[reply_file]}
    draft_review_keys = {str(item.get("review_key") or "").strip() for item in decoded[draft_file]}
    if reply_review_keys and not reply_review_keys.issubset(review_keys):
        raise ValueError("invalid_bundle_reference:review_reply_raw")
    if draft_review_keys and not draft_review_keys.issubset(review_keys):
        raise ValueError("invalid_bundle_reference:review_reply_draft")

    draft_ids = {str(item.get("draft_id") or "").strip() for item in decoded[draft_file]}
    knowledge_draft_ids = {str(item.get("source_draft_id") or "").strip() for item in decoded[knowledge_file]}
    if knowledge_draft_ids and not knowledge_draft_ids.issubset(draft_ids):
        raise ValueError("invalid_bundle_reference:review_reply_feedback_knowledge")

    summaries: list[MenuSyncTableSummary] = []

    # A bundle can be older than the receiving DB: confirmed/terminal reply states and
    # existing reply rows on the receiving side are never downgraded or deleted.
    def summary(table_name: str, file_name: str, row_count: int, stats: dict[str, int]) -> MenuSyncTableSummary:
        return MenuSyncTableSummary(
            table_name=table_name,
            file_name=file_name,
            row_count=row_count,
            inserted_row_count=stats["inserted"],
            updated_row_count=stats["updated"],
            unchanged_row_count=stats["unchanged"],
            deleted_row_count=stats["deleted"],
        )

    raw_rows = _keep_receiving_reply_state(db, decoded[raw_file])
    raw_stats = new_import_stats()
    raw_count = upsert_rows(db, NaverReviewRaw, raw_rows, ("review_key",), stats=raw_stats)
    summaries.append(summary("naver_review_raw", raw_file, raw_count, raw_stats))

    reply_rows = decoded[reply_file]
    reply_stats = new_import_stats()
    reply_count = _merge_reply_rows(db, reply_rows, reply_stats)
    summaries.append(summary("naver_review_reply_raw", reply_file, reply_count, reply_stats))

    # Review reply drafts are operational data. A bundle can be older than the
    # receiving DB, so existing drafts are never overwritten; only unseen ids are added.
    draft_rows = decoded[draft_file]
    draft_stats = new_import_stats()
    draft_count = _insert_missing_by_id(db, ReviewReplyDraft, draft_rows, "draft_id", draft_stats)
    summaries.append(summary("review_reply_draft", draft_file, draft_count, draft_stats))

    knowledge_rows = decoded[knowledge_file]
    knowledge_stats = new_import_stats()
    knowledge_count = _insert_missing_by_id(db, ReviewReplyFeedbackKnowledge, knowledge_rows, "knowledge_id", knowledge_stats)
    summaries.append(summary("review_reply_feedback_knowledge", knowledge_file, knowledge_count, knowledge_stats))

    db.commit()
    return summaries
