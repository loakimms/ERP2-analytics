"""Phase 2B claim approval table migration (explicit, isolated-test only until separately approved).

Dry run (default) only reports the target and whether the table exists. Applying requires --apply and an
--expect-host / --expect-url-scheme that match ANALYTICS_DB_URL. A target that is not isolated (ANALYTICS_ENVIRONMENT
ISOLATED_TEST + sqlite or a PostgreSQL database named *_isolated_test) is refused unless all of these hold:
CLAIM_APPROVAL_MIGRATION_APPROVAL_ID names a separately approved operational migration, ANALYTICS_ENVIRONMENT is
NAS_OPERATIONAL, and the PostgreSQL cluster identity equals REVIEW_KNOWLEDGE_CLAIM_APPROVAL_TARGET_DB_ID.

  python claim_approval_migration.py --expect-url-scheme sqlite                 # dry run
  python claim_approval_migration.py --expect-url-scheme sqlite --apply         # isolated test DB only
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from urllib.parse import urlparse

APPROVAL_ENV = "CLAIM_APPROVAL_MIGRATION_APPROVAL_ID"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expect-url-scheme", required=True)
    ap.add_argument("--expect-host", default=None)
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    import db
    from sqlalchemy import inspect

    from review_reply_knowledge_claim_approval import (
        ENVIRONMENT_ENV,
        OPERATIONAL_ENVIRONMENT,
        TARGET_DB_ID_ENV,
        ReviewReplyKnowledgeClaimApproval,
        database_identity,
        isolated_target,
        migrate_claim_approval,
    )

    url = urlparse(db.DATABASE_URL.replace("+psycopg", "").replace("+pysqlite", ""))
    scheme, host = url.scheme, url.hostname
    if scheme != a.expect_url_scheme or (a.expect_host is not None and host != a.expect_host):
        print(json.dumps({"ok": False, "reason": "target_mismatch", "scheme": scheme, "db_host": host}))
        return 2
    table = ReviewReplyKnowledgeClaimApproval.__tablename__
    exists = inspect(db.engine).has_table(table)
    target = isolated_target(db.engine.url)
    expected_id = str(os.getenv(TARGET_DB_ID_ENV) or "").strip().lower()
    identity_matches = bool(expected_id) and database_identity(db.engine) == expected_id
    if not a.apply:
        print(json.dumps({"ok": True, "mode": "dry_run", "scheme": scheme, "db_host": host, "table": table, "exists": exists,
                          "isolated_target": target["isolated"], "operational_identity_matches": identity_matches}))
        return 0
    if not target["isolated"]:
        reason = None
        if not str(os.getenv(APPROVAL_ENV) or "").strip():
            reason = "operational_migration_not_approved"
        elif str(os.getenv(ENVIRONMENT_ENV) or "").strip() != OPERATIONAL_ENVIRONMENT:
            reason = "environment_not_operational"
        elif not identity_matches:
            reason = "database_identity_mismatch"
        if reason:
            print(json.dumps({"ok": False, "reason": reason, "scheme": scheme, "db_host": host, "isolation": target["reason"]}))
            return 3
    print(json.dumps({"ok": True, "mode": "apply", "scheme": scheme, "db_host": host, **migrate_claim_approval(db.engine)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
