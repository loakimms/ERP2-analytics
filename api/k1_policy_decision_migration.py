"""K1 policy decision table migration (explicit, approval-gated).

Dry run (default) only reports the target and whether the table exists. Creating it requires both
--apply and --expect-host matching the ANALYTICS_DB_URL host, so a mistyped target cannot be migrated.

  python k1_policy_decision_migration.py --expect-host <db host>            # dry run
  python k1_policy_decision_migration.py --expect-host <db host> --apply    # create if absent
"""
from __future__ import annotations

import argparse
import json
import sys
from urllib.parse import urlparse


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect-host", required=True)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    import db
    from sqlalchemy import inspect

    host = urlparse(db.DATABASE_URL.replace("+psycopg", "")).hostname
    if host != a.expect_host:
        print(json.dumps({"ok": False, "reason": "host_mismatch", "db_host": host}))
        return 2
    table = db.ReviewReplyKnowledgePolicyDecision.__tablename__
    exists = inspect(db.engine).has_table(table)
    if not a.apply:
        print(json.dumps({"ok": True, "mode": "dry_run", "db_host": host, "table": table, "exists": exists}))
        return 0
    print(json.dumps({"ok": True, "mode": "apply", "db_host": host, **db.migrate_k1_policy_decision()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
