"""SearchAd status snapshot table migration (explicit, approval-gated).

Dry run (default) reports the target DB and whether the two tables already exist.
Creating them requires --apply plus target confirmation flags, so a mistyped target
cannot be migrated accidentally.

  python searchad_status_snapshot_migration.py --expect-host <db host>
  python searchad_status_snapshot_migration.py --expect-host <db host> --print-sql
  python searchad_status_snapshot_migration.py --expect-host <db host> --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from urllib.parse import urlparse


def _table_sql(db, *, dialect_name: str | None = None) -> list[str]:
    from sqlalchemy.dialects import postgresql, sqlite
    from sqlalchemy.schema import CreateIndex, CreateTable

    tables = [
        db.NaverSearchAdCampaignStatusSnapshot.__table__,
        db.NaverSearchAdAdgroupStatusSnapshot.__table__,
    ]
    if dialect_name == "postgresql":
        dialect = postgresql.dialect()
    elif dialect_name == "sqlite":
        dialect = sqlite.dialect()
    else:
        dialect = db.engine.dialect

    statements: list[str] = []
    for table in tables:
        statements.append(str(CreateTable(table).compile(dialect=dialect)).strip() + ";")
        for index in table.indexes:
            statements.append(str(CreateIndex(index).compile(dialect=dialect)).strip() + ";")
    return statements


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect-host", default=None)
    ap.add_argument("--expect-url-scheme", default=None)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--print-sql", action="store_true")
    ap.add_argument("--sql-dialect", choices=["engine", "postgresql", "sqlite"], default="engine")
    a = ap.parse_args(argv)

    import db
    from sqlalchemy import inspect

    url = urlparse(db.DATABASE_URL.replace("+psycopg", "").replace("+pysqlite", ""))
    scheme, host = url.scheme, url.hostname
    if a.expect_url_scheme is not None and scheme != a.expect_url_scheme:
        print(json.dumps({"ok": False, "reason": "scheme_mismatch", "scheme": scheme, "db_host": host}, ensure_ascii=False))
        return 2
    if a.expect_host is not None and host != a.expect_host:
        print(json.dumps({"ok": False, "reason": "host_mismatch", "scheme": scheme, "db_host": host}, ensure_ascii=False))
        return 2
    if a.expect_url_scheme is None and a.expect_host is None:
        print(json.dumps({"ok": False, "reason": "target_confirmation_required", "scheme": scheme, "db_host": host}, ensure_ascii=False))
        return 2

    tables = [
        db.NaverSearchAdCampaignStatusSnapshot.__tablename__,
        db.NaverSearchAdAdgroupStatusSnapshot.__tablename__,
    ]
    exists = {table: inspect(db.engine).has_table(table) for table in tables}
    payload: dict = {
        "ok": True,
        "mode": "apply" if a.apply else "dry_run",
        "migration": db.SEARCHAD_STATUS_SNAPSHOT_MIGRATION_ID,
        "scheme": scheme,
        "db_host": host,
        "tables": exists,
    }
    if a.print_sql:
        dialect_name = None if a.sql_dialect == "engine" else a.sql_dialect
        payload["sql"] = _table_sql(db, dialect_name=dialect_name)
    if not a.apply:
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    payload.update(db.migrate_searchad_status_snapshot(db.engine))
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
