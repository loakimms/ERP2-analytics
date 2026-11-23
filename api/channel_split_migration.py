"""channel_split_v1 migration (explicit, never run by init_db or API startup).

Dry run (default) reports the target and which tables exist. --apply runs FORWARD_SQL, --rollback runs ROLLBACK_SQL,
--print-sql prints both without connecting. --apply/--rollback require --expect-host to match ANALYTICS_DB_URL and an
isolated target (ANALYTICS_ENVIRONMENT=ISOLATED_TEST and a PostgreSQL database named *_isolated_test) unless
CHANNEL_SPLIT_MIGRATION_APPROVAL_ID names a separately approved operational change.

--rollback only drops tables that hold no rows: the guard locks the three tables and raises inside the same transaction
(also when ROLLBACK_SQL is run by hand), so backfilled data is never dropped by this tool. Once rows exist, an API
problem is handled by returning to the previous API image (it ignores these tables) and a damaged database by a
separately approved restore of a verified backup.

  python channel_split_migration.py --print-sql
  python channel_split_migration.py --expect-host <db host>
  python channel_split_migration.py --expect-host <db host> --apply
  python channel_split_migration.py --expect-host <db host> --rollback
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from urllib.parse import urlparse

APPROVAL_ENV = "CHANNEL_SPLIT_MIGRATION_APPROVAL_ID"

FORWARD_SQL = """
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

CREATE TABLE IF NOT EXISTS naver_commerce_product_order_detail (
    product_order_id VARCHAR PRIMARY KEY,
    delivery_attribute_type VARCHAR,
    product_option VARCHAR,
    option_manage_code VARCHAR,
    seller_product_code VARCHAR,
    item_no VARCHAR,
    product_order_status VARCHAR,
    claim_type VARCHAR,
    claim_status VARCHAR,
    captured_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS sales_channel_sku_daily (
    date DATE NOT NULL,
    source VARCHAR NOT NULL,
    channel_code VARCHAR NOT NULL,
    channel_raw_value VARCHAR NOT NULL,
    external_item_key VARCHAR NOT NULL,
    parent_channel VARCHAR NOT NULL,
    classification_status VARCHAR NOT NULL,
    item_key_basis VARCHAR NOT NULL,
    product_id BIGINT,
    product_name VARCHAR,
    option_name VARCHAR,
    order_count INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    amount NUMERIC(20, 6) NOT NULL,
    refund_order_count INTEGER,
    refund_quantity INTEGER,
    refund_amount NUMERIC(20, 6),
    refund_basis VARCHAR NOT NULL,
    date_basis VARCHAR NOT NULL,
    amount_basis VARCHAR NOT NULL,
    source_file_sha256 VARCHAR,
    source_evidence VARCHAR,
    reference_file_sha256 VARCHAR,
    computed_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (date, source, channel_code, channel_raw_value, external_item_key)
);
CREATE INDEX IF NOT EXISTS ix_sales_channel_sku_daily_parent_date ON sales_channel_sku_daily (parent_channel, date);
CREATE INDEX IF NOT EXISTS ix_sales_channel_sku_daily_source_date ON sales_channel_sku_daily (source, date);

CREATE TABLE IF NOT EXISTS sales_source_file_import (
    id BIGSERIAL PRIMARY KEY,
    source VARCHAR NOT NULL,
    target_date_from DATE NOT NULL,
    target_date_to DATE NOT NULL,
    file_sha256 VARCHAR NOT NULL,
    file_name VARCHAR,
    uploaded_at TIMESTAMPTZ NOT NULL,
    parsed_rows INTEGER NOT NULL,
    totals_json TEXT NOT NULL,
    is_current BOOLEAN NOT NULL,
    superseded_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS ix_sales_source_file_import_source_date ON sales_source_file_import (source, target_date_from);
"""

ROLLBACK_BLOCKED = "channel_split_rollback_blocked_tables_not_empty"

ROLLBACK_SQL = """
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$
DECLARE
    t text;
    found boolean;
BEGIN
    FOREACH t IN ARRAY ARRAY['sales_source_file_import', 'sales_channel_sku_daily', 'naver_commerce_product_order_detail'] LOOP
        IF to_regclass(t) IS NOT NULL THEN
            EXECUTE 'LOCK TABLE ' || quote_ident(t) || ' IN ACCESS EXCLUSIVE MODE';
            EXECUTE 'SELECT EXISTS (SELECT 1 FROM ' || quote_ident(t) || ')' INTO found;
            IF found THEN
                RAISE EXCEPTION 'channel_split_rollback_blocked_tables_not_empty (%)', t;
            END IF;
        END IF;
    END LOOP;
END
$$;

DROP TABLE IF EXISTS sales_source_file_import;
DROP TABLE IF EXISTS sales_channel_sku_daily;
DROP TABLE IF EXISTS naver_commerce_product_order_detail;
"""


def statements(sql: str) -> list[str]:
    """Split on ';' outside $$ bodies."""
    out, buf, in_body = [], [], False
    for part in re.split(r"(\$\$|;)", sql):
        if part == "$$":
            in_body = not in_body
            buf.append(part)
        elif part == ";" and not in_body:
            stmt = "".join(buf).strip()
            if stmt:
                out.append(stmt)
            buf = []
        else:
            buf.append(part)
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect-host")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    mode.add_argument("--print-sql", action="store_true")
    a = ap.parse_args(argv)
    if a.print_sql:
        print("-- forward\n" + FORWARD_SQL.strip() + "\n\n-- rollback\n" + ROLLBACK_SQL.strip())
        return 0
    if not a.expect_host:
        ap.error("--expect-host is required")
    import db
    from sqlalchemy import inspect, text

    import sales_channel_split as cs

    url = urlparse(db.DATABASE_URL.replace("+psycopg", ""))
    host, dbname = url.hostname, (url.path or "").lstrip("/")
    if host != a.expect_host or url.scheme != "postgresql":
        print(json.dumps({"ok": False, "reason": "target_mismatch", "db_host": host, "scheme": url.scheme}))
        return 2
    insp = inspect(db.engine)
    before = {t.name: insp.has_table(t.name) for t in cs.CHANNEL_SPLIT_TABLES}
    with db.engine.connect() as conn:
        has_rows = {name: bool(conn.execute(text(f"SELECT EXISTS (SELECT 1 FROM {name})")).scalar()) for name, ok in before.items() if ok}
    isolated = os.getenv("ANALYTICS_ENVIRONMENT") == "ISOLATED_TEST" and dbname.endswith("_isolated_test")
    approval = str(os.getenv(APPROVAL_ENV) or "").strip()
    base = {"migration": cs.MIGRATION_ID, "db_host": host, "db_name": dbname, "isolated": isolated, "tables_before": before,
            "tables_with_rows": has_rows}
    if not (a.apply or a.rollback):
        print(json.dumps({"ok": True, "mode": "dry_run", **base}))
        return 0
    if not isolated and not approval:
        print(json.dumps({"ok": False, "reason": "operational_migration_not_approved", **base}))
        return 3
    try:
        with db.engine.begin() as conn:
            for stmt in statements(FORWARD_SQL if a.apply else ROLLBACK_SQL):
                conn.execute(text(stmt))
    except Exception as e:
        if ROLLBACK_BLOCKED not in str(e):
            raise
        print(json.dumps({"ok": False, "reason": ROLLBACK_BLOCKED, **base}))
        return 4
    cs.reset_schema_cache()
    insp = inspect(db.engine)
    after = {t.name: insp.has_table(t.name) for t in cs.CHANNEL_SPLIT_TABLES}
    print(json.dumps({"ok": True, "mode": "apply" if a.apply else "rollback", "approval_id": approval or None, **base, "tables_after": after}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
