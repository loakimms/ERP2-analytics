"""Phase 2B claim approval (isolated implementation, contract v1.2).

Approval units sit under N0 semantic groups (approval_unit_registry_v1.json: IDs, hashes, spans, codes only). An admin
records an append-only decision per approval scope (unit + products + condition, or one member claim). Approved, held
and excluded aspects are recorded independently; other claims of the same reply are untouched.

What this module never does: create K1 policy decisions, change K2 applicability, change K5 release v1 or its
fingerprints, feed the reply generator / example selector / auto-post, or create its table outside the explicit
migration (claim_approval_migration.py). The write switch REVIEW_KNOWLEDGE_CLAIM_APPROVAL_WRITE_ENABLED defaults OFF.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Body, Depends, HTTPException, Query, Request, Response
from sqlalchemy import Column, DateTime, Index, String, Text, create_engine, text
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session, declarative_base

import review_reply_knowledge_claim_risk as risk_module
import review_reply_knowledge_claim_values as cv
import review_reply_knowledge_policy as policy_module
from review_reply_knowledge_unit_facts import EFFICACY_CONCEPTS, GB_USABLE, _find_entry

SOURCES_DIR = Path(__file__).resolve().parent / "review_reply_knowledge_sources"
REGISTRY_FILE = "approval_unit_registry_v1.json"
GUIDE_FILE = "official_usage_guide_v2.json"
WRITE_ENV = "REVIEW_KNOWLEDGE_CLAIM_APPROVAL_WRITE_ENABLED"
K2_REFERENCE_ENV = "REVIEW_KNOWLEDGE_K2_REFERENCE_SHA256"
ENVIRONMENT_ENV = "ANALYTICS_ENVIRONMENT"
MIGRATION_ID = "phase2b_claim_approval_v2"
ROOT = "ROOT"
MIN_ROLE = "ops_admin"
NOTE_MIN = 5

TARGET_UNIT = "APPROVAL_UNIT"
TARGET_CLAIM = "CLAIM"
APPROVED = "APPROVED"
APPROVED_WITH_LIMIT = "APPROVED_WITH_LIMIT"
HOLD = "HOLD"
EXCLUDED = "EXCLUDED"
REVOKED = "REVOKED"
DECISIONS = (APPROVED, APPROVED_WITH_LIMIT, HOLD, EXCLUDED, REVOKED)
APPROVING = (APPROVED, APPROVED_WITH_LIMIT)
HOLD_REASONS = ("POLICY_NOT_REGISTERED", "PRODUCT_UNRESOLVED", "CONDITION_UNRESOLVED", "EVIDENCE_MISSING",
                "ROLE_UNCLASSIFIED", "OWNER_DECISION_REQUIRED", "EVIDENCE_CONFLICTED", "EVIDENCE_ENV_MISMATCH",
                "RISK_REVIEW_PENDING")
EV_OFFICIAL = "OFFICIAL_K2"
EV_OWNER = "OWNER_K1"
EV_EXPERT = "EXPERT_PRACTICE"
# Owner 2026-12-10 ("막힌 지식을 분류하고, 관리자가 내용을 확인한 뒤 승인 이유를 입력해 승인"): the admin's written
# reason is the basis of an approval the evidence rules alone would not reach. It may stand in for a missing product /
# condition resolution, an unconfirmed N0 relation, differing bundle members (without a riskier member), an unverified
# reply author and an owner decision that is not registered or does not cover the statement. It never overrides a
# safety block: AUTO_BLOCK aspects, high-risk aspects without an official/owner source, an owner hold (D07), a policy
# conflict (reverse order), a conflict with the official guide, an untraceable bundle or another approved record.
# (archived: EVIDENCE_TYPES = (EV_OFFICIAL, EV_OWNER, EV_EXPERT))
EV_ADMIN = "ADMIN_JUDGEMENT"
EVIDENCE_TYPES = (EV_OFFICIAL, EV_OWNER, EV_EXPERT, EV_ADMIN)
ADMIN_REASON_MIN = 10
JUDGEMENT_NEVER_DIFFERENCES = frozenset({"MEMBER_RISK", "TRACE"})
EXPERT_REVIEW_ITEMS = ("basis", "consistency", "conflict", "safety")
EXCLUSION_REASONS = ("NOT_PRODUCT_KNOWLEDGE", "CUSTOMER_EXPERIENCE_ONLY", "INCORRECT", "OUTSIDE_SCOPE", "DUPLICATE")
# how the approved wording relates to the source: ORIGINAL = the claim as written (nothing typed), REVISED = a separate
# corrected/narrowed wording stored next to the untouched source reference
EXPRESSION_ORIGINAL = "ORIGINAL"
EXPRESSION_REVISED = "REVISED"
EXPRESSION_SOURCES = (EXPRESSION_ORIGINAL, EXPRESSION_REVISED)
# parts of the original wording that an approval of the claim's aspects does not cover (registry scope_qualifiers)
QUALIFIER_COLOR_CONDITION = "RESULT_COLOR_CONDITION"
# owner decisions whose text fixes the values they decide; a value outside is not decided (pinned to the decision text)
OWNER_DECISION_VALUES = {
    "D12": {
        "decision_text_sha256": hashlib.sha256(
            "레드 후 브라운은 당일에도 되고 다음날에도 된다. 레드 2시간, 브라운 2시간은 각 단계 사용 시간.".encode("utf-8")).hexdigest(),
        # Owner 2026-12-09: "1~2일 후", "48시간 이내" are the same comparison (waiting after the red dyes darker than
        # continuing the same day) -> inside the decision (archived INTERVAL: SAME_DAY, NEXT_DAY, SAME_DAY+NEXT_DAY)
        "values": {"INTERVAL": {"INTERVAL_TERM=SAME_DAY", "INTERVAL_TERM=NEXT_DAY", "INTERVAL_TERM=SAME_DAY+NEXT_DAY",
                                "DAYS=1", "DAYS=2", "DAYS=1-2"},
                   # Owner 2026-12-09: at least 2 hours, 2-3 hours by person (archived: {"HOURS=2"})
                   "DURATION": {"HOURS=2", "HOURS=2.5", "HOURS=3", "HOURS=2-3", "HOURS=2-2.5", "HOURS=2.5-3"}},
        # Owner 2026-12-09: a color goal ("진한 갈색을 원하면 레드 후 브라운") is a sample-color usage, not a conflict
        # (archived: {"D12_EXCEPTION_COLOR", "D12_EXCEPTION_REVERSE_ORDER"})
        "conflict_flags": {"D12_EXCEPTION_REVERSE_ORDER"},
        # Owner 2026-12-09: next day is recommended (red oxidises first, brown then dyes darker; same as an experienced
        # practitioner) -> a next-day preference is inside the decision (archived: {..OTHER_INTERVAL, ..PREFERENCE})
        # Owner 2026-12-09 (1~2일 / 48시간 이내 included; archived: {"D12_EXCEPTION_OTHER_INTERVAL"})
        "outside_flags": set(),
        # Owner 2026-12-09: "2시간 이상" is within the decision (archived: {"PREFERENCE", "VALUE_RANGE_QUALIFIER"});
        # a range on another value still fails the pinned values above (e.g. HOURS=48)
        "outside_qualifiers": set(),  # Owner 2026-12-09 next-day recommendation (archived: {"PREFERENCE"})
    },
}
REVISION_COLOR_RE = re.compile(r"갈색|흑갈색|붉|오렌지|주황|검정|검은|색상|색감|컬러|진하게|연하게|밝게")
REVISION_QUALIFIER_RE = re.compile(r"\d+\s*(?:시간|분|일|주)\s*(?:이상|이내|안에|내외|넘게|정도|까지|미만|초과)|최대|최소|더\s*추천|더\s*좋|가장\s*좋")
SOURCE_CONTEXT_CHARS = 80
MODALITIES = ("OPTION", "REQUIRED", "PREFERRED", "COMPARATIVE")
ROLE_ECHO = "CUSTOMER_EXPERIENCE_ECHO"
ROLES = ("COMPANY_GUIDANCE", ROLE_ECHO, "CONDITIONAL_EXPECTATION")
UNSPECIFIED = "UNSPECIFIED"
# author identity (who wrote the reply) is independent of the assertion role (who the sentence speaks for)
PRACTICE_AUTHORS = frozenset({"HUMAN_CONFIRMED", "COMPANY_POSTED_NO_AI_DRAFT", "LIKELY_HUMAN"})
ISOLATED_ENVIRONMENT = "ISOLATED_TEST"
ISOLATED_DB_SUFFIX = "_isolated_test"
# The NAS ERP2-Analytics knowledge DB is the single authoritative store; every other environment (local included) is
# refused. Its URL (analytics-db:5432/analytics) equals the local stack's, so the target is pinned by cluster identity.
OPERATIONAL_ENVIRONMENT = "NAS_OPERATIONAL"
TARGET_DB_ID_ENV = "REVIEW_KNOWLEDGE_CLAIM_APPROVAL_TARGET_DB_ID"
OPERATIONAL_APPROVAL_ENV = "REVIEW_KNOWLEDGE_CLAIM_APPROVAL_OPERATIONAL_APPROVAL_ID"
OPERATIONAL_AUTH_ENV = {"REQUIRE_FIREBASE_AUTH": True, "ADMIN_TEST_MODE": False, "AUTH_TEST_MODE": False}
# The approval row is inserted only through a dedicated least-privilege role (SELECT, INSERT on the approval table and
# SELECT on the K2 applicability table), never through the shared API connection. The URL carries a credential.
WRITER_DB_URL_ENV = "REVIEW_KNOWLEDGE_CLAIM_APPROVAL_DB_URL"
WRITER_DEDICATED = "DEDICATED_ROLE"
WRITER_SHARED = "SHARED_SESSION"

USABLE = "USABLE"
EVIDENCE_CONFLICTED = "EVIDENCE_CONFLICTED"
NOT_APPROVED = "NOT_APPROVED"
ENV_RECONCILED = "RECONCILED"
ENV_MISMATCH = "MISMATCH"
ENV_UNRECONCILED = "UNRECONCILED"

STALE_MEMBER = "STALE_MEMBER_CHANGED"
STALE_UNIT = "STALE_UNIT_CHANGED"
STALE_EVIDENCE = "STALE_EVIDENCE_CHANGED"
STALE_POLICY = "STALE_POLICY_CHANGED"
RELEASE_STATE = "NOT_RELEASED"
AI_USAGE = "MEASUREMENT_UNAVAILABLE"

# Guide entry kind -> aspects an official entry of that kind can state. RESULT_COLOR is never stated by a guide color
# label in v1 (owner item: guide color labels as evidence); the current-color caution may cover a color *variance*
# statement that names no color.
ENTRY_KIND_ASPECTS = {
    "ratio": {"RATIO"}, "duration": {"DURATION"}, "conditional_duration": {"DURATION"},
    "sequence_duration": {"DURATION", "PROCEDURE"}, "sequence": {"PROCEDURE", "DURATION"},
    "caution": {"CAUTION", "STATEMENT"}, "amount": {"AMOUNT"}, "procedure": {"PROCEDURE"},
    "procedure_step": {"PROCEDURE"}, "tip": {"PROCEDURE"}, "ingredient": {"INGREDIENT"}, "variant": {"STATEMENT"},
    "recommendation": {"STATEMENT"}, "limitation": {"STATEMENT", "CAUTION"}, "condition": {"STATEMENT"},
    "companion": {"PROCEDURE", "STATEMENT"}, "faq": {"STATEMENT", "PROCEDURE"},
}
VALUE_ASPECTS = {"RATIO", "DURATION", "INTERVAL", "AMOUNT", "NUMERIC"}
# K1 decision scope: aspects a policy question about these guide kinds can decide (RESULT_COLOR never in v1)
POLICY_KIND_ASPECTS = {
    "sequence": {"INTERVAL", "PROCEDURE", "DURATION"}, "sequence_duration": {"INTERVAL", "DURATION", "PROCEDURE"},
    "ratio": {"RATIO"}, "restriction": {"RATIO"}, "duration": {"DURATION"}, "conditional_duration": {"DURATION"},
    "caution": {"CAUTION"}, "faq": {"STATEMENT", "PROCEDURE"}, "procedure": {"PROCEDURE"},
    "procedure_step": {"PROCEDURE"}, "tip": {"PROCEDURE"}, "amount": {"AMOUNT"}, "limitation": {"STATEMENT"},
    "companion": {"PROCEDURE", "STATEMENT"},
}
K1_MODALITIES = {policy_module.DECISION_HUMAN_SUPPLEMENT: {"OPTION"}, policy_module.DECISION_GUIDE_STANDARD: {"OPTION", "REQUIRED"}}
HIGH_RISK_OFFICIAL_COVERABLE = {"EFFICACY", "BODY_SYMPTOM_SENSITIVE"}
# N0 product code -> official guide product / K1 product group (same tables as the registry builder)
GUIDE_LABEL = {
    "P_HENNA_RED": "레드 헤나", "P_HENNA_BROWN": "브라운 헤나",
    "P_HAIRPACK_DAMAGE_CARE": "헤어팩", "P_HAIRPACK_DEEP_CLEAN": "헤어팩", "P_HAIRPACK_VOLUME_UP": "헤어팩",
    "P_HAIRPACK_SCALP_CARE": "헤어팩", "FAM_HERB_HAIRPACK": "헤어팩",
    "P_SHAMPOO_BEER_YEAST": "맥주효모 샴푸", "P_JOJOBA_OIL": "호호바 오일",
}
POLICY_GROUP = {
    "P_HENNA_RED": "HENNA", "P_HENNA_BROWN": "HENNA", "P_HENNA_NATURAL": "HENNA", "FAM_HENNA_POWDER": "HENNA",
    "P_HAIRPACK_DAMAGE_CARE": "HAIR_PACK", "P_HAIRPACK_DEEP_CLEAN": "HAIR_PACK", "P_HAIRPACK_VOLUME_UP": "HAIR_PACK",
    "P_HAIRPACK_SCALP_CARE": "HAIR_PACK", "FAM_HERB_HAIRPACK": "HAIR_PACK",
    "P_SHAMPOO_BEER_YEAST": "SHAMPOO", "P_SHAMPOO_RED_COLLAGEN": "SHAMPOO",
}

ClaimApprovalBase = declarative_base()


class ReviewReplyKnowledgeClaimApproval(ClaimApprovalBase):
    """Append-only claim approval. supersedes_record_id = latest record of the same approval_scope_key seen by the
    admin ("ROOT" first), so two concurrent decisions on one view cannot both be stored."""

    __tablename__ = "review_reply_knowledge_claim_approval"

    approval_id = Column(String, primary_key=True)
    request_id = Column(String, nullable=False)
    request_payload_sha256 = Column(String, nullable=False)
    supersedes_record_id = Column(String, nullable=False)
    target_kind = Column(String, nullable=False)
    approval_unit_key = Column(String, nullable=False)
    target_claim_ref = Column(String, nullable=True)
    n0_group_id = Column(String, nullable=True)
    unit_registry_version = Column(String, nullable=False)
    unit_sha256 = Column(String, nullable=False)
    approval_scope_key = Column(String, nullable=False)
    products_json = Column(Text, nullable=False)
    condition_key = Column(String, nullable=False)
    member_claims_json = Column(Text, nullable=False)
    member_claim_set_sha256 = Column(String, nullable=False)
    decision = Column(String, nullable=False)
    approved_statement = Column(Text, nullable=True)
    approved_expression_json = Column(Text, nullable=True)
    exclusion_reason = Column(String, nullable=True)
    approved_aspects_json = Column(Text, nullable=False)
    held_aspects_json = Column(Text, nullable=False)
    excluded_aspects_json = Column(Text, nullable=False)
    approved_modalities_json = Column(Text, nullable=False)
    approved_roles_json = Column(Text, nullable=False)
    evidence_json = Column(Text, nullable=False)
    evidence_types_json = Column(Text, nullable=False)
    expert_review_json = Column(Text, nullable=True)
    risk_review_json = Column(Text, nullable=True)
    risk_snapshot_json = Column(Text, nullable=False)
    environment = Column(String, nullable=False)
    k2_records_digest = Column(String, nullable=False)
    evidence_env_status = Column(String, nullable=False)
    dependency_fingerprint_json = Column(Text, nullable=False)
    knowledge_basis_json = Column(Text, nullable=False)
    linked_policy_question_id = Column(String, nullable=True)
    hold_reason = Column(String, nullable=True)
    note = Column(Text, nullable=False)
    reviewer_uid = Column(String, nullable=True)
    reviewer_email = Column(String, nullable=True)
    reviewer_role = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (
        Index("ux_rrk_claim_approval_request_id", "request_id", unique=True),
        Index("ux_rrk_claim_approval_chain", "approval_scope_key", "supersedes_record_id", unique=True),
        Index("ix_rrk_claim_approval_unit", "approval_unit_key"),
        Index("ix_rrk_claim_approval_group", "n0_group_id"),
    )


def migrate_claim_approval(bind) -> dict:
    """Creates the claim approval table and its indexes if absent. Never alters or drops. Not called by init_db() or
    API startup; run only through claim_approval_migration.py (isolated test DB) or a test harness."""
    table = ReviewReplyKnowledgeClaimApproval.__table__
    guarded = False
    # one transaction: the table never exists without its append-only triggers (PostgreSQL DDL is transactional)
    with bind.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
            conn.execute(text("SET LOCAL statement_timeout = '60s'"))
        existed = sa_inspect(conn).has_table(table.name)
        ClaimApprovalBase.metadata.create_all(bind=conn, tables=[table], checkfirst=True)
        if conn.dialect.name == "postgresql":
            for stmt in APPEND_ONLY_SQL:
                conn.execute(text(stmt))
            guarded = True
    return {"migration": MIGRATION_ID, "table": table.name, "created": not existed, "append_only_trigger": guarded}


# DB-level append-only guard (PostgreSQL): every UPDATE/DELETE/TRUNCATE on the history table raises, whoever connects.
# Privilege separation (app role with SELECT/INSERT only) is granted by the DBA with privilege_sql().
APPEND_ONLY_SQL = (
    """CREATE OR REPLACE FUNCTION rrk_claim_approval_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'review_reply_knowledge_claim_approval is append-only (%)', TG_OP USING ERRCODE = 'insufficient_privilege';
END $$""",
    """CREATE OR REPLACE TRIGGER trg_rrk_claim_approval_no_update_delete BEFORE UPDATE OR DELETE
ON review_reply_knowledge_claim_approval FOR EACH ROW EXECUTE FUNCTION rrk_claim_approval_append_only()""",
    """CREATE OR REPLACE TRIGGER trg_rrk_claim_approval_no_truncate BEFORE TRUNCATE
ON review_reply_knowledge_claim_approval FOR EACH STATEMENT EXECUTE FUNCTION rrk_claim_approval_append_only()""",
)


def privilege_sql(app_role: str) -> list[str]:
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", app_role):
        raise ValueError("invalid role name")
    t = ReviewReplyKnowledgeClaimApproval.__tablename__
    return [f"REVOKE ALL ON {t} FROM {app_role}", f"GRANT SELECT, INSERT ON {t} TO {app_role}"]


def write_enabled() -> bool:
    return str(os.getenv(WRITE_ENV) or "").strip().lower() in ("1", "true", "yes", "on")


# Owner 2026-12-10 ("리뷰 답글과 Q&A 답글의 지식은 제외를 하고 진행하는 것이 현재는 맞는 것 같다"): every approval unit here
# comes from C/S review replies or Q&A answers, and the rules could not tell which sentences are reusable knowledge, so
# the owner was reviewing them one by one. They are excluded from approval: nothing is saved through the single write
# path while this is on. Nothing is deleted; the lists stay readable as reference, and approving can be reopened by the
# owner. The reply generator never used these units (see the module docstring); product facts come only from the
# official usage guide and the owner decision records. On unless REPLY_EXCLUSION_ENV is explicitly off (tests of the
# write path itself).
REPLY_EXCLUSION_ENV = "REVIEW_KNOWLEDGE_REPLY_SOURCES_EXCLUDED"
REPLY_EXCLUSION_CODE = "REPLY_KNOWLEDGE_EXCLUDED"
REPLY_EXCLUSION_RECORD = "OPC-20261210-REPLY-KNOWLEDGE-EXCLUDED"


def reply_knowledge_excluded() -> bool:
    return str(os.getenv(REPLY_EXCLUSION_ENV) or "").strip().lower() not in ("0", "false", "no", "off")


def isolated_target(url) -> dict:
    """Writes and the migration are allowed only against an isolated test database: ANALYTICS_ENVIRONMENT must be
    ISOLATED_TEST and the database must be sqlite or a PostgreSQL database named *_isolated_test."""
    backend = str(url.get_backend_name() if hasattr(url, "get_backend_name") else "")
    database = str(getattr(url, "database", "") or "")
    environment = str(os.getenv(ENVIRONMENT_ENV) or "").strip()
    reason = None
    if environment != ISOLATED_ENVIRONMENT:
        reason = "ENVIRONMENT_NOT_ISOLATED"
    elif backend == "sqlite":
        reason = None
    elif backend == "postgresql" and database.endswith(ISOLATED_DB_SUFFIX):
        reason = None
    else:
        reason = "DATABASE_NOT_ISOLATED"
    return {"isolated": reason is None, "reason": reason, "environment": environment or UNSPECIFIED, "backend": backend}


def _env_on(name: str) -> bool:
    return str(os.getenv(name) or "").strip().lower() in ("1", "true", "yes", "y", "on")


# Owner 2026-11-23 A안: review simplification is tried only in the isolated preview. Without the flag, or on any database
# that is not an isolated test DB, every check below is the unchanged contract.
PREVIEW_SIMPLIFY_ENV = "REVIEW_KNOWLEDGE_PREVIEW_SIMPLIFY"
MACHINE_CONFIRMED_KEY = "machine_confirmed"


def preview_simplify_enabled(db) -> bool:
    if not _env_on(PREVIEW_SIMPLIFY_ENV) or db is None:
        return False
    return isolated_target(db.get_bind().url)["isolated"]


def machine_confirmed_items(ctx: "Context", unit: dict, risk: dict, target: str,
                            differences: list[str] | None = None) -> list[str]:
    """Checklist items the machine product check settles for a whole-unit decision (preview only)."""
    if target != TARGET_UNIT or not preview_simplify_enabled(getattr(ctx, "db", None)):
        return []
    import review_reply_knowledge_simple_review as simple_review

    if differences is None:
        differences = simple_review.member_differences(unit, admin_claims_index(), risk)
    check = simple_review.machine_product_check(unit, differences)
    return ["products"] if check["verdict"] == simple_review.MACHINE_CONFIRMED else []


def database_identity(bind) -> str | None:
    """sha256 of the PostgreSQL cluster system identifier + database name; None when it cannot be read."""
    if bind.dialect.name != "postgresql":
        return None
    try:
        with bind.connect() as conn:
            sysid, name = conn.execute(text("SELECT system_identifier::text, current_database() FROM pg_control_system()")).one()
    except Exception:
        return None
    return _sha(f"{sysid}:{name}")


_WRITER_ENGINE: dict = {"url": None, "engine": None}
_WRITER_ENGINE_LOCK = threading.Lock()


def _writer_url() -> str:
    return str(os.getenv(WRITER_DB_URL_ENV) or "").strip()


def writer_engine():
    """Engine of the dedicated writer role, or None when the URL is unset or not PostgreSQL. Never logged or returned."""
    raw = _writer_url()
    if not raw:
        return None
    from db import _normalize_db_url

    url = _normalize_db_url(raw)
    if not url.startswith("postgresql"):
        return None
    with _WRITER_ENGINE_LOCK:
        if _WRITER_ENGINE["url"] != url:
            old = _WRITER_ENGINE["engine"]
            _WRITER_ENGINE.update(url=url, engine=create_engine(url, pool_pre_ping=True, pool_size=2, max_overflow=0))
            if old is not None:
                old.dispose()
        return _WRITER_ENGINE["engine"]


def writer_probe(engine) -> dict | None:
    """What the writer connection really is: None when it cannot connect, {} when the approval table is missing."""
    sql = text(
        "SELECT r.rolsuper, r.rolbypassrls, pg_has_role(current_user, c.relowner, 'USAGE'),"
        " has_table_privilege(current_user, c.oid, 'SELECT'), has_table_privilege(current_user, c.oid, 'INSERT'),"
        " has_table_privilege(current_user, c.oid, 'UPDATE'), has_table_privilege(current_user, c.oid, 'DELETE'),"
        " has_table_privilege(current_user, c.oid, 'TRUNCATE'), has_table_privilege(current_user, c.oid, 'TRIGGER'),"
        " has_table_privilege(current_user, c.oid, 'REFERENCES'), s.system_identifier::text, current_database()"
        " FROM pg_roles r, pg_control_system() s, pg_class c"
        " WHERE r.rolname = current_user AND c.oid = to_regclass(:t)")
    try:
        with engine.connect() as conn:
            row = conn.execute(sql, {"t": ReviewReplyKnowledgeClaimApproval.__tablename__}).one_or_none()
    except Exception:
        return None
    if row is None:
        return {}
    keys = ("superuser", "bypass_rls", "owner", "select", "insert", "update", "delete", "truncate", "trigger",
            "references", "system_identifier", "database")
    return dict(zip(keys, row))


def _store_absent(main_bind) -> bool:
    try:
        return not sa_inspect(main_bind).has_table(ReviewReplyKnowledgeClaimApproval.__tablename__)
    except Exception:
        return False


def writer_status(main_bind) -> dict:
    """Gate of the dedicated writer connection; any reason refuses the write (there is no fallback connection)."""
    if not _writer_url():
        return {"configured": False, "reason": "CLAIM_WRITER_DB_NOT_CONFIGURED"}
    engine = writer_engine()
    if engine is None:
        return {"configured": True, "reason": "CLAIM_WRITER_DB_NOT_POSTGRESQL"}
    p = writer_probe(engine)
    if p is None:
        reason = "CLAIM_WRITER_DB_UNAVAILABLE"
    elif not p:
        # no table at all is the store gate's 503 (CLAIM_APPROVAL_STORE_NOT_CONFIGURED); a table the writer cannot see is not
        reason = None if _store_absent(main_bind) else "CLAIM_WRITER_STORE_NOT_VISIBLE"
    elif p["superuser"] or p["bypass_rls"]:
        reason = "CLAIM_WRITER_IS_SUPERUSER"
    elif p["owner"] or any(p[k] for k in ("update", "delete", "truncate", "trigger", "references")):
        reason = "CLAIM_WRITER_PRIVILEGE_TOO_BROAD"
    elif not (p["select"] and p["insert"]):
        reason = "CLAIM_WRITER_PRIVILEGE_MISSING"
    elif _sha(f"{p['system_identifier']}:{p['database']}") != database_identity(main_bind):
        reason = "CLAIM_WRITER_DB_MISMATCH"
    else:
        reason = None
    return {"configured": True, "reason": reason}


def write_target(db: Session, env: dict | None = None) -> dict:
    """Where a claim approval may be written: an isolated test DB, or the declared NAS operational DB when every
    operational gate holds (separate approval id, enforced Firebase auth with test modes off, cluster identity, the
    dedicated writer role, K2 reference reconciled). Anything else is refused, so local and NAS never both hold admin
    decisions. An isolated test DB may use the shared session; the operational DB only the dedicated writer."""
    bind = db.get_bind()
    base = isolated_target(bind.url)
    out = base | {"allowed": base["isolated"], "mode": ISOLATED_ENVIRONMENT if base["isolated"] else None,
                  "writer": None}
    if base["isolated"]:
        if not _writer_url():
            return out | {"writer": WRITER_SHARED}
        reason = writer_status(bind)["reason"]
        if reason is None and not isolated_target(writer_engine().url)["isolated"]:
            reason = "CLAIM_WRITER_DB_NOT_ISOLATED"
        if reason:
            return out | {"allowed": False, "mode": None, "reason": reason}
        return out | {"writer": WRITER_DEDICATED}
    if base["environment"] != OPERATIONAL_ENVIRONMENT:
        return out
    reason = None
    expected = str(os.getenv(TARGET_DB_ID_ENV) or "").strip().lower()
    if base["backend"] != "postgresql":
        reason = "DATABASE_NOT_POSTGRESQL"
    elif not str(os.getenv(OPERATIONAL_APPROVAL_ENV) or "").strip():
        reason = "OPERATIONAL_APPROVAL_MISSING"
    elif any(_env_on(k) != v for k, v in OPERATIONAL_AUTH_ENV.items()):
        reason = "OPERATIONAL_AUTH_NOT_ENFORCED"
    elif not expected:
        reason = "TARGET_DB_NOT_DECLARED"
    else:
        actual = database_identity(bind)
        if actual is None:
            reason = "DATABASE_IDENTITY_UNAVAILABLE"
        elif actual != expected:
            reason = "DATABASE_IDENTITY_MISMATCH"
        else:
            reason = writer_status(bind)["reason"]
    if reason is None:
        env = env or environment_status(k2_digest(db))
        if not env["reference_configured"]:
            reason = "K2_REFERENCE_MISSING"
        elif env["status"] != ENV_RECONCILED:
            reason = "K2_REFERENCE_MISMATCH"
    return out | {"allowed": reason is None, "mode": OPERATIONAL_ENVIRONMENT if reason is None else None,
                  "writer": WRITER_DEDICATED if reason is None else None, "reason": reason}


_WRITE_LOCK = threading.Lock()
# validation reads every approval (cross-unit duplicate facts, conflicts), so approving writes are serialized:
# in-process lock + a PostgreSQL transaction advisory lock for several API workers
WRITE_LOCK_KEY = 0x52524B43


def _serialize_writes(db: Session) -> None:
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": WRITE_LOCK_KEY})


def store_configured(db: Session) -> bool:
    return sa_inspect(db.get_bind()).has_table(ReviewReplyKnowledgeClaimApproval.__tablename__)


def _sha(text_: str) -> str:
    return hashlib.sha256(text_.encode("utf-8")).hexdigest()


def _jsha(obj) -> str:
    return _sha(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _loads(raw, default):
    try:
        return json.loads(raw) if raw else default
    except Exception:
        return default


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


class ApprovalError(Exception):
    def __init__(self, status: int, code: str, detail=None):
        super().__init__(code)
        self.status, self.code, self.detail = status, code, detail

    def http(self) -> HTTPException:
        return HTTPException(status_code=self.status, detail={"code": self.code, "detail": self.detail} if self.detail else self.code)


# ---------------------------------------------------------------- registry

_REG_LOCK = threading.Lock()
_REG_CACHE: dict = {"key": None, "value": None}


def load_unit_registry(path: Path | None = None) -> dict:
    p = path or (SOURCES_DIR / REGISTRY_FILE)
    if not p.is_file():
        return {"available": False}
    st = p.stat()
    key = (str(p), st.st_mtime_ns, st.st_size)
    with _REG_LOCK:
        if _REG_CACHE["key"] == key:
            return _REG_CACHE["value"]
    raw = p.read_bytes()
    body = json.loads(raw.decode("utf-8"))
    units = {u["unit_key"]: u for u in body.get("units") or []}
    by_claim_key: dict[str, list[str]] = {}
    by_n0_claim: dict[str, list[str]] = {}
    by_knowledge: dict[str, list[str]] = {}
    by_group: dict[str, list[str]] = {}
    for u in units.values():
        if u.get("n0_group_id"):
            by_group.setdefault(u["n0_group_id"], []).append(u["unit_key"])
        for m in u["members"]:
            by_knowledge.setdefault(m["knowledge_id"], []).append(u["unit_key"])
            for k in m.get("claim_keys") or []:
                by_claim_key.setdefault(k, []).append(u["unit_key"])
            for c in [m.get("n0_claim_id")] + list(m.get("n0_claim_ids") or []):
                if c:
                    by_n0_claim.setdefault(c, []).append(u["unit_key"])
    value = {
        "available": True, "version": body.get("schema"), "file_sha256": hashlib.sha256(raw).hexdigest(),
        "content_sha256": body.get("registry_content_sha256"), "detector_version": body.get("detector_version"),
        "n0_snapshot": body.get("n0_snapshot"), "counts": body.get("counts") or {}, "inputs": body.get("inputs") or {},
        "units": units, "by_claim_key": by_claim_key, "by_n0_claim": by_n0_claim,
        "by_knowledge": {k: sorted(set(v)) for k, v in by_knowledge.items()}, "by_group": by_group,
    }
    with _REG_LOCK:
        _REG_CACHE.update({"key": key, "value": value})
    return value


def _member_ref(m: dict) -> str:
    return (m.get("claim_keys") or [None])[0] or m.get("n0_claim_id") or ""


def _find_member(unit: dict, ref: str) -> dict | None:
    for m in unit["members"]:
        if ref and (ref == m.get("n0_claim_id") or ref in (m.get("claim_keys") or []) or ref in (m.get("n0_claim_ids") or [])):
            return m
    return None


def _identities(member_claims: list[dict]) -> set[str]:
    """Fact identity of member claims: an admin claim key and the N0 claim(s) it maps to are the same fact."""
    out: set[str] = set()
    for m in member_claims:
        out |= {x for x in [m.get("n0_claim_id"), *(m.get("n0_claim_ids") or []), *(m.get("claim_keys") or [])] if x}
    return out


# ---------------------------------------------------------------- environment / evidence context

def _explicit_not_approved() -> dict[str, str]:
    """Entries a legacy applicability review names as not approved. A later K2 APPROVED on the same entry is a
    record conflict (APPLICABILITY_CONFLICTED), not an approval, until it is resolved."""
    p = SOURCES_DIR / GUIDE_FILE
    if not p.is_file():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    keys = {str(u.get("unitKey")) for s in data.get("sources") or [] for u in s.get("units") or []}
    out = {}
    for r in data.get("applicabilityReviews") or []:
        for item in r.get("notApproved") or []:
            if str(item) in keys:
                out[str(item)] = str(r.get("reviewId") or "")
    return out


def k2_digest(db: Session) -> dict:
    import review_reply_generation_v3 as gen
    from db import ReviewReplyKnowledgeSourceApplicability

    rows = db.query(ReviewReplyKnowledgeSourceApplicability).all()
    return gen.knowledge_records_digest(rows, gen.KNOWLEDGE_GATE_APPLICABILITY_FIELDS)


def environment_status(digest: dict) -> dict:
    ref = str(os.getenv(K2_REFERENCE_ENV) or "").strip().lower()
    status = ENV_UNRECONCILED if not ref else (ENV_RECONCILED if ref == digest["sha256"] else ENV_MISMATCH)
    return {"environment": str(os.getenv(ENVIRONMENT_ENV) or UNSPECIFIED), "k2_records_digest": digest,
            "reference_configured": bool(ref), "status": status}


def current_reply_hashes(db: Session) -> dict[str, str]:
    """knowledge_id -> current reply hash for replies present in this environment's corpus."""
    import review_reply_knowledge_api as rk

    try:
        return {x["knowledge_id"]: x.get("reply_sha256") for x in rk.load_corpus(db)["items"]}
    except Exception:
        return {}


class Context:
    """Read-only state shared by validation, derivation and views (one per request)."""

    def __init__(self, db: Session):
        import review_reply_knowledge_api as rk

        self.db = db
        self.registry = load_unit_registry()
        self.applicability = rk.load_applicability_records(db)
        self.fact_registry = rk.load_fact_registry(db, applicability_records=self.applicability)
        self.not_approved = _explicit_not_approved()
        self.policy_store = rk.policy_store_configured(db)
        self.policy_records = rk.load_policy_records(db) if self.policy_store else None
        self.policy_latest = policy_module.latest_by_question(self.policy_records) if self.policy_records is not None else None
        self.policy_artifact = policy_module.policy_artifact()
        self.digest = k2_digest(db)
        self.env = environment_status(self.digest)
        self._reply_hashes = None

    def reply_hashes(self) -> dict[str, str]:
        if self._reply_hashes is None:
            self._reply_hashes = current_reply_hashes(self.db)
        return self._reply_hashes

    def entry(self, source_id: str, entry_key: str):
        return _find_entry(self.fact_registry, source_id, entry_key)

    def question(self, qid: str) -> dict | None:
        return (self.policy_artifact.get("questions") or {}).get(qid) if self.policy_artifact.get("available") else None

    def question_state(self, qid: str) -> dict:
        q = self.question(qid)
        hold = policy_module.REGISTRATION_HOLDS.get(qid)
        if hold:
            return {"question_id": qid, "status": "REGISTRATION_HOLD", "hold": hold}
        principle = policy_module.OWNER_PRINCIPLES.get(qid)
        if principle:
            return {"question_id": qid, "status": policy_module.OWNER_PRINCIPLE, "principle": principle}
        if self.policy_latest is None:
            return {"question_id": qid, "status": "POLICY_STORE_NOT_CONFIGURED"}
        latest = self.policy_latest.get(qid)
        if latest is None or q is None:
            return {"question_id": qid, "status": "PENDING", "decision_id": None}
        st = policy_module.decision_state(q, latest, self.fact_registry)
        return {"question_id": qid, "status": "REGISTERED" if st["state"] == policy_module.STATE_CURRENT else st["state"],
                "decision_id": latest["decision_id"], "decision": latest["decision"], "products": latest.get("products") or [],
                "condition_key": latest.get("condition_key"), "reasons": st.get("reasons") or []}

    def question_aspects(self, qid: str) -> set[str]:
        q = self.question(qid) or {}
        out: set[str] = set()
        for r in q.get("guide_refs") or []:
            _s, e = _find_entry_any(self.fact_registry, r.get("entry_key"))
            if e:
                out |= POLICY_KIND_ASPECTS.get(e["kind"], set())
        return out


def _find_entry_any(registry: dict, entry_key: str):
    for s in registry["sources"].values():
        for e in s.get("entries") or []:
            if e["entry_key"] == entry_key:
                return s, e
    return None, None


def official_usability(ctx: Context, source: dict, entry: dict, labels: list[str]) -> dict:
    gb = entry.get("gate_b") or {}
    by_product = gb.get("by_product") or {}
    per = {}
    for label in labels:
        st = (by_product.get(label) or {}).get("state")
        per[label] = {"k2_state": st, "record_id": (by_product.get(label) or {}).get("record_id"),
                      "usable": st in GB_USABLE}
    verifying = source.get("status") == "ACTIVE" and entry.get("kind") != "restriction" and entry.get(
        "source_fidelity_status") in (None, "PASS")
    conflicted = entry["entry_key"] in ctx.not_approved and any(v["usable"] for v in per.values())
    if conflicted:
        usability = EVIDENCE_CONFLICTED
    elif verifying and labels and all(v["usable"] for v in per.values()):
        usability = USABLE
    else:
        usability = NOT_APPROVED
    return {"usability": usability, "by_product": per, "entry_sha256": entry.get("entry_sha256"),
            "source_sha256": source.get("sha256"), "verifying_source": verifying,
            "conflict": {"code": "APPLICABILITY_CONFLICTED", "legacy_review_id": ctx.not_approved[entry["entry_key"]]}
            if conflicted else None}


def _entry_text(entry: dict) -> str:
    return " ".join(str(x or "") for x in (entry.get("statement"), entry.get("original_text")))


def evidence_candidates(ctx: Context, unit: dict) -> list[dict]:
    """Official entries whose products cover the unit's guide products and whose kind can state one of its aspects."""
    labels = unit.get("guide_products") or []
    out = []
    if not labels or unit.get("unmapped_products"):
        return out
    for s in ctx.fact_registry["sources"].values():
        for e in s.get("entries") or []:
            kinds = ENTRY_KIND_ASPECTS.get(e["kind"], set())
            if not (kinds & set(unit["aspects"])) or not set(labels) <= set(e.get("products") or []):
                continue
            use = official_usability(ctx, s, e, labels)
            stated = cv.values_in_text(_entry_text(e))
            out.append({
                "source_id": s["source_id"], "entry_key": e["entry_key"], "kind": e["kind"], "aspects": sorted(kinds & set(unit["aspects"])),
                "statement": e.get("statement"), "usability": use["usability"], "by_product": use["by_product"],
                "conflict": use["conflict"], "values_stated": sorted(stated),
                "unit_values_stated": [v for v in unit.get("values") or [] if cv.value_stated(v, stated)],
            })
    return sorted(out, key=lambda x: (x["usability"] != USABLE, x["entry_key"]))


# ---------------------------------------------------------------- validation

def _str_list(payload: dict, key: str) -> list[str]:
    v = payload.get(key)
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ApprovalError(400, "INVALID_FIELD", key)
    return [x.strip() for x in v if x.strip()]


def scope_key(unit_key: str, products: list[str], condition_key: str, claim_ref: str | None) -> str:
    return _sha("|".join([unit_key, claim_ref or "*", ",".join(sorted(products)), condition_key]))


def request_sha256(payload: dict) -> str:
    return _jsha(payload)


def _record_dict(row: ReviewReplyKnowledgeClaimApproval) -> dict:
    return {
        "approval_id": row.approval_id, "request_id": row.request_id, "supersedes_record_id": row.supersedes_record_id,
        "target_kind": row.target_kind, "approval_unit_key": row.approval_unit_key, "target_claim_ref": row.target_claim_ref,
        "n0_group_id": row.n0_group_id, "unit_registry_version": row.unit_registry_version, "unit_sha256": row.unit_sha256,
        "approval_scope_key": row.approval_scope_key, "products": _loads(row.products_json, []),
        "condition_key": row.condition_key, "member_claims": _loads(row.member_claims_json, []),
        "member_claim_set_sha256": row.member_claim_set_sha256, "decision": row.decision,
        "approved_statement": row.approved_statement, "approved_expression": _loads(row.approved_expression_json, None),
        "exclusion_reason": row.exclusion_reason, "approved_aspects": _loads(row.approved_aspects_json, []),
        "held_aspects": _loads(row.held_aspects_json, []), "excluded_aspects": _loads(row.excluded_aspects_json, []),
        "approved_modalities": _loads(row.approved_modalities_json, []), "approved_roles": _loads(row.approved_roles_json, []),
        "evidence": _loads(row.evidence_json, []), "evidence_types": _loads(row.evidence_types_json, []),
        "expert_review": _loads(row.expert_review_json, None), "risk_review": _loads(row.risk_review_json, None),
        "risk_snapshot": _loads(row.risk_snapshot_json, {}), "environment": row.environment,
        "k2_records_digest": row.k2_records_digest, "evidence_env_status": row.evidence_env_status,
        "dependency_fingerprint": _loads(row.dependency_fingerprint_json, {}),
        "knowledge_basis": _loads(row.knowledge_basis_json, {}), "linked_policy_question_id": row.linked_policy_question_id,
        "hold_reason": row.hold_reason, "note": row.note, "reviewer_role": row.reviewer_role,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def load_records(db: Session) -> list[dict]:
    """All records, each scope in supersedes-chain order (oldest first)."""
    chains: dict[str, dict[str, dict]] = {}
    for row in db.query(ReviewReplyKnowledgeClaimApproval).all():
        chains.setdefault(row.approval_scope_key, {})[row.supersedes_record_id] = _record_dict(row)
    out = []
    for chain in chains.values():
        cursor = ROOT
        while cursor in chain:
            out.append(chain[cursor])
            cursor = chain[cursor]["approval_id"]
    return out


def latest_by_scope(records: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in records:
        out[r["approval_scope_key"]] = r
    return out


def value_aspect(unit: dict, value: str) -> str:
    """Same rule as the registry builder: a number inside a safety caution is NUMERIC, not a usage value."""
    return "NUMERIC" if unit.get("claim_type") == "SAFETY_CAUTION" else cv.value_aspect(value)


def _policy_fingerprint(ctx: Context, unit: dict) -> list[dict]:
    out = []
    for qid in unit.get("policy_links") or []:
        st = ctx.question_state(qid)
        out.append({"question_id": qid, "status": st["status"], "decision_id": st.get("decision_id"),
                    "products_overlap": sorted(set(st.get("products") or []) & set(unit.get("policy_product_groups") or []))})
    return out


def _validate_evidence_item(ctx: Context, unit: dict, item: dict, products: list[str], risk: dict, expression: dict,
                            context_flags: list[str], member: dict | None = None) -> dict:
    etype = item.get("type")
    aspects = item.get("aspects")
    if etype not in EVIDENCE_TYPES:
        raise ApprovalError(400, "EVIDENCE_TYPE_INVALID", etype)
    if not isinstance(aspects, list) or not aspects or not set(aspects) <= set(unit["aspects"]):
        raise ApprovalError(400, "EVIDENCE_ASPECT_NOT_IN_UNIT", {"type": etype, "aspects": aspects})
    if etype == EV_OFFICIAL:
        source, entry = ctx.entry(str(item.get("source_id") or ""), str(item.get("entry_key") or ""))
        if entry is None:
            raise ApprovalError(404, "EVIDENCE_ENTRY_NOT_FOUND", item.get("entry_key"))
        unmapped = sorted(p for p in products if p not in GUIDE_LABEL)
        if unmapped:
            raise ApprovalError(409, "EVIDENCE_PRODUCT_UNMAPPED", {"unmapped": unmapped})
        labels = sorted({GUIDE_LABEL[p] for p in products})
        if not set(labels) <= set(entry.get("products") or []):
            raise ApprovalError(409, "EVIDENCE_PRODUCT_NOT_COVERED", {"entry_products": entry.get("products"), "scope": labels})
        use = official_usability(ctx, source, entry, labels)
        if use["usability"] == EVIDENCE_CONFLICTED:
            raise ApprovalError(409, "EVIDENCE_CONFLICTED", use["conflict"])
        if use["usability"] != USABLE:
            raise ApprovalError(409, "EVIDENCE_PRODUCT_NOT_APPROVED", use["by_product"])
        kinds = set(ENTRY_KIND_ASPECTS.get(entry["kind"], set()))
        color_blocked = "RESULT_COLOR" in (risk_module.blocked_aspects(risk, risk_module.LEVEL_AUTO_BLOCK)
                                           | risk_module.blocked_aspects(risk, risk_module.LEVEL_HOLD_ONLY))
        if entry["kind"] in ("caution", "condition") and not unit.get("result_colors") and not color_blocked:
            kinds.add("RESULT_COLOR")
        if not set(aspects) <= kinds:
            raise ApprovalError(409, "EVIDENCE_ASPECT_NOT_SUPPORTED", {"entry_kind": entry["kind"], "aspects": sorted(set(aspects) - kinds)})
        stated = cv.values_in_text(_entry_text(entry))
        missing = [v for v in unit.get("values") or [] if value_aspect(unit, v) in set(aspects) & VALUE_ASPECTS
                   and not cv.value_stated(v, stated)]
        if missing:
            raise ApprovalError(409, "EVIDENCE_DOES_NOT_STATE_VALUE", {"values": missing, "entry_key": entry["entry_key"]})
        for cat in risk["categories"]:
            if cat["level"] != risk_module.LEVEL_OWNER_OR_OFFICIAL or not set(cat["aspects"]) & set(aspects):
                continue
            if cat["code"] not in HIGH_RISK_OFFICIAL_COVERABLE:
                raise ApprovalError(409, "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OWNER_DECISION", cat["code"])
            if cat["code"] == "EFFICACY":
                concepts = {s["code"].removeprefix("EFFICACY_CONCEPT_") for s in cat["signals"] if s["code"].startswith("EFFICACY_CONCEPT_")}
                if any(s["code"] == "EFFICACY_EXPRESSION" for s in cat["signals"]):
                    concepts.add("GENERAL_EFFICACY")
                support = {c: rx2 for c, _rx, rx2 in EFFICACY_CONCEPTS}
                if not concepts or any(not support[c].search(_entry_text(entry)) for c in concepts if c in support):
                    raise ApprovalError(409, "EVIDENCE_DOES_NOT_STATE_CLAIM", {"concepts": sorted(concepts)})
        return {"type": EV_OFFICIAL, "aspects": sorted(aspects), "source_id": source["source_id"], "entry_key": entry["entry_key"],
                "entry_kind": entry["kind"], "entry_content_sha256": use["entry_sha256"], "source_sha256": use["source_sha256"],
                "evidence_usability": use["usability"], "k2_by_product": use["by_product"]}
    if etype == EV_OWNER:
        if ctx.policy_latest is None:
            raise ApprovalError(503, "POLICY_STORE_NOT_CONFIGURED")
        qid = str(item.get("question_id") or "")
        if qid not in (unit.get("policy_links") or []):
            raise ApprovalError(409, "OWNER_DECISION_NOT_LINKED", qid)
        st = ctx.question_state(qid)
        if st["status"] == "REGISTRATION_HOLD":
            raise ApprovalError(409, "CLAIM_APPROVAL_IN_UNRESOLVED_POLICY_SCOPE", {"question_id": qid, "hold": st["hold"]["code"]})
        if st["status"] != "REGISTERED" or st.get("decision_id") != item.get("decision_id"):
            raise ApprovalError(409, "OWNER_DECISION_NOT_CURRENT", {"question_id": qid, "status": st["status"]})
        allowed = ctx.question_aspects(qid)
        if not set(aspects) <= allowed:
            raise ApprovalError(409, "CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE", {"outside_decision_aspects": sorted(set(aspects) - allowed)})
        groups = {POLICY_GROUP.get(p, "?") for p in products}
        if not groups <= set(st.get("products") or []):
            raise ApprovalError(409, "CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE", {"decision_products": st.get("products")})
        members = [member] if member is not None else unit["members"]
        # the decision applies per linked reply: a reply outside the decision's product groups (D12: the hair-pack reply)
        # stays outside even when its decomposed claims name a product inside the scope
        reply_groups = {m["knowledge_id"]: m.get("product_group") for m in (ctx.question(qid) or {}).get("linked_replies") or []}
        outside = [m["knowledge_id"] for m in members if reply_groups.get(m["knowledge_id"]) not in (None, *(st.get("products") or []))]
        if outside:
            raise ApprovalError(409, "CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE", {"out_of_scope_replies": len(outside)})
        if expression["modality"] not in K1_MODALITIES.get(st.get("decision"), set()) and not _owner_preference_ok(
                ctx, qid, unit, members, expression["modality"]):
            raise ApprovalError(409, "CLAIM_APPROVAL_CONFLICTS_POLICY", {"modality": expression["modality"], "decision": st.get("decision")})
        pinned = OWNER_DECISION_VALUES.get(qid)
        if pinned:
            latest = ctx.policy_latest.get(qid) or {}
            if _sha(str(latest.get("decision_text") or "")) != pinned["decision_text_sha256"]:
                raise ApprovalError(409, "OWNER_DECISION_SCOPE_UNMAPPED", {"question_id": qid})
            # the color-condition head is context (CONTEXT_DEPENDENT review), not a K1 exception: APPLIES replies carry it too
            flags = set(context_flags)
            conflicting = sorted(flags & pinned["conflict_flags"])
            if conflicting:
                raise ApprovalError(409, "CLAIM_APPROVAL_CONFLICTS_POLICY", {"policy_exceptions": conflicting})
            qualifiers = {q for m in members for q in m.get("scope_qualifiers") or []}
            values = [v for v in unit.get("values") or [] if value_aspect(unit, v) in set(aspects) & set(pinned["values"])
                      and v not in pinned["values"][value_aspect(unit, v)]
                      and not (qid == "D12" and v in D12_WAIT_HOURS and _wait_hours_stated(ctx, members, v))]
            not_decided = sorted(flags & pinned["outside_flags"]) + sorted(qualifiers & pinned["outside_qualifiers"])
            if values or not_decided:
                raise ApprovalError(409, "CLAIM_APPROVAL_OUTSIDE_DECISION_SCOPE", {"values": values, "not_decided": not_decided})
        excepted = set((ctx.policy_latest.get(qid) or {}).get("exception_knowledge_ids") or [])
        if any(m["knowledge_id"] in excepted for m in members):
            # the owner excluded the whole reply; the claim itself is not judged contradictory
            raise ApprovalError(409, "CLAIM_APPROVAL_REPLY_EXCEPTED_BY_DECISION",
                                {"policy_exception_replies": sum(1 for m in members if m["knowledge_id"] in excepted)})
        return {"type": EV_OWNER, "aspects": sorted(aspects), "question_id": qid, "decision_id": st["decision_id"],
                "decision": st.get("decision"), "decision_products": st.get("products")}
    if etype == EV_ADMIN:
        reason = str(item.get("reason") or "").strip()
        if len(reason) < ADMIN_REASON_MIN:
            raise ApprovalError(400, "ADMIN_JUDGEMENT_REASON_REQUIRED", {"min_chars": ADMIN_REASON_MIN})
        if not (member.get("answer_sha256") if member is not None else unit.get("group_trace_complete")):
            raise ApprovalError(409, "TRACE_INCOMPLETE", {"n0_group_id": unit.get("n0_group_id")})
        for qid in unit.get("policy_links") or []:
            pinned = OWNER_DECISION_VALUES.get(qid)
            conflicting = sorted(set(context_flags) & pinned["conflict_flags"]) if pinned else []
            if conflicting:
                raise ApprovalError(409, "CLAIM_APPROVAL_CONFLICTS_POLICY", {"policy_exceptions": conflicting})
        conflicts = official_value_conflicts(ctx, unit, set(aspects), (member.get("condition") or {}).get("status") if member is not None else None)
        if conflicts:
            raise ApprovalError(409, "CLAIM_APPROVAL_CONFLICTS_OFFICIAL", conflicts)
        codes = [str(c) for c in item.get("block_codes") or [] if isinstance(c, str)][:20]
        return {"type": EV_ADMIN, "aspects": sorted(aspects), "reason": reason[:1000], "block_codes": codes}
    # EXPERT_PRACTICE
    if not (member.get("answer_sha256") if member is not None else unit.get("group_trace_complete")):
        raise ApprovalError(409, "EXPERT_TRACE_INCOMPLETE")
    authors = {member.get("author_identity")} if member is not None else {m.get("author_identity") for m in unit["members"]}
    if not authors & PRACTICE_AUTHORS:
        raise ApprovalError(409, "EXPERT_PRACTICE_AUTHOR_UNVERIFIED", {"author_identities": sorted(a or UNSPECIFIED for a in authors)})
    conflicts = official_value_conflicts(ctx, unit, set(aspects), (member.get("condition") or {}).get("status") if member is not None else None)
    if conflicts:
        raise ApprovalError(409, "CLAIM_APPROVAL_CONFLICTS_OFFICIAL", conflicts)
    return {"type": EV_EXPERT, "aspects": sorted(aspects), "distinct_source_count": unit.get("distinct_source_count"),
            "conflict_status": unit.get("conflict_status")}


# Owner 2026-12-09: after red, brown dyes darker once the red has met the air and oxidised, so the next day is
# recommended (same as an experienced practitioner). A recommendation toward the next day is inside D12; a
# recommendation of the same day is not, and a sentence that cannot be read is not guessed.
OWNER_PREFERENCES = {"D12": {"modalities": {"PREFERRED", "COMPARATIVE"}, "value_part": "NEXT_DAY"}}
# a REQUIRED reading is accepted only when the same reply also says the same day works ("당일에 진행하셔도 되시며")
SAME_DAY_OK_RE = re.compile(r"당일[^.!?\n]{0,25}(?:되|가능|괜찮)")
SAME_DAY_PREFERRED_RE = re.compile(r"당일[^.!?\n]{0,20}(?:더|가장|제일)\s*(?:좋|추천|진하|잘)|당일(?:에|날)?\s*(?:하시는\s*(?:게|것이)\s*)?(?:추천|권장)")


def _owner_preference_ok(ctx: "Context", qid: str, unit: dict, members: list[dict], modality: str) -> bool:
    pref = OWNER_PREFERENCES.get(qid)
    required = modality == "REQUIRED"
    if not pref or (modality not in pref["modalities"] and not required) or not is_henna(unit):
        return False
    terms = [v.split("=", 1)[1] for v in unit.get("values") or [] if v.startswith("INTERVAL_TERM=")]
    later = set(unit.get("values") or []) & (D12_WAIT_DAYS | D12_WAIT_HOURS)  # Owner 2026-12-09: 1~2일 / 48시간 이내
    if not any(pref["value_part"] in t.split("+") for t in terms) and not later:
        return False
    excerpts = source_excerpts(ctx.db, members)
    texts = [(excerpts.get(_member_ref(m)) or {}) for m in members]
    if any(t.get("status") != "OK" for t in texts):
        return False
    if required and not all(SAME_DAY_OK_RE.search(t.get("text") or "") for t in texts):
        return False
    return not any(same_day_preferred(t.get("text") or "") for t in texts)


def same_day_preferred(text: str) -> bool:
    # "당일 또는 다음날(더 추천)" / "당일 보다는 다음날 더 추천" recommend the next day, not the same day
    return any("다음" not in m.group(0) and "보다" not in m.group(0) for m in SAME_DAY_PREFERRED_RE.finditer(text))


# Owner 2026-12-09: whatever wait is written ("다음날", "1~2일 후", "48시간 이내"), it is the comparison with
# continuing the same day. A 24/48-hour value is read as such a wait only when the reply writes it as a wait
# (이내/안에/후/뒤/지나), never as a dyeing time.
D12_WAIT_DAYS = {"DAYS=1", "DAYS=2", "DAYS=1-2"}
D12_WAIT_HOURS = {"HOURS=24", "HOURS=48", "HOURS=24-48"}
WAIT_HOURS_RE = re.compile(r"(24|48)\s*시간\s*(?:이내|안에|안|내|후|뒤|지나|까지)")


def _wait_hours_stated(ctx: "Context", members: list[dict], value: str) -> bool:
    nums = set(re.findall(r"\d+", value.split("=", 1)[1]))
    excerpts = source_excerpts(ctx.db, members)
    texts = [excerpts.get(_member_ref(m)) or {} for m in members]
    if any(t.get("status") != "OK" for t in texts):
        return False
    found = {m.group(1) for t in texts for m in WAIT_HOURS_RE.finditer(t.get("text") or "")}
    return bool(nums) and nums <= found


def is_henna(unit: dict) -> bool:
    products = list(unit.get("products") or [])
    return bool(products) and all(POLICY_GROUP.get(p) == "HENNA" for p in products)


def official_value_conflicts(ctx: Context, unit: dict, aspects: set[str], condition_status: str | None = None) -> list[dict]:
    """Same product + same aspect + an official value that differs. Absence from the guide is not a conflict, and a
    conditional unit is not compared with an unconditional standard."""
    if (condition_status or unit.get("condition_status")) != "NOT_STATED":
        return []
    labels = set(unit.get("guide_products") or [])
    out = []
    for v in unit.get("values") or []:
        a = value_aspect(unit, v)
        if a not in aspects or a not in VALUE_ASPECTS or not labels:
            continue
        prefix = v.split("=", 1)[0]
        stating, differing = [], {}
        for s in ctx.fact_registry["sources"].values():
            if s.get("status") != "ACTIVE":
                continue
            for e in s.get("entries") or []:
                if a not in ENTRY_KIND_ASPECTS.get(e["kind"], set()) or not labels <= set(e.get("products") or []):
                    continue
                if e.get("condition_required"):
                    continue
                same = {x for x in cv.values_in_text(_entry_text(e)) if x.split("=", 1)[0] == prefix}
                if not same:
                    continue
                if cv.value_stated(v, same):
                    stating.append(e["entry_key"])
                else:
                    differing[e["entry_key"]] = sorted(same)
        if differing and not stating and a == "DURATION" and is_henna(unit) and cv.henna_duration_ok(v) and any(
                cv.henna_duration_ok(x) for xs in differing.values() for x in xs):
            continue  # Owner 2026-12-09: a 2-3 hour henna duration is the guide's 2 hours
        if differing and not stating:
            out.append({"value": v, "entries": differing})
    return out


def _check_revision_scope(unit: dict, statement: str, approved: list[str]) -> None:
    """A revised wording may narrow the claim, never widen it: no color result unless RESULT_COLOR is approved, no
    value the unit does not state, no range/preference wording."""
    found = {}
    if "RESULT_COLOR" not in approved:
        found["color_terms"] = sorted(set(REVISION_COLOR_RE.findall(statement)))
    unit_values = set(unit.get("values") or [])
    # a combined interval term ("same day or next day") states each of its parts; restating or narrowing is allowed
    for v in list(unit_values):
        if v.startswith("INTERVAL_TERM=") and "+" in v:
            unit_values.update(f"INTERVAL_TERM={p}" for p in v.split("=", 1)[1].split("+"))
    found["values"] = sorted(v for v in cv.values_in_text(statement)
                             if not cv.value_stated(v, unit_values) or value_aspect(unit, v) not in approved)
    found["qualifiers"] = sorted(q for q in set(REVISION_QUALIFIER_RE.findall(statement))
                                 # Owner 2026-12-09: "2시간 이상" is the henna minimum time, not a widened claim
                                 if not ("DURATION" in approved and is_henna(unit) and re.fullmatch(r"[23]\s*시간\s*이상", q))
                                 # Owner 2026-12-09: "다음날 (더) 추천" — the next day dyes darker after the red oxidises
                                 and not ("INTERVAL" in approved and is_henna(unit) and re.fullmatch(r"더\s*(?:추천|좋)", q))
                                 # Owner 2026-12-09: "1~2일 정도", "48시간 이내" are the same waiting comparison
                                 and not ("INTERVAL" in approved and is_henna(unit) and re.fullmatch(
                                     r"(?:24|48)\s*시간\s*(?:이내|안에|까지)|[12]\s*일\s*(?:이내|정도|까지|안에)", q)))
    found = {k: v for k, v in found.items() if v}
    if found:
        raise ApprovalError(409, "CLAIM_APPROVAL_REVISION_OUT_OF_SCOPE", found)


def validate_request(ctx: Context, payload: dict, *, records: list[dict]) -> dict:
    """Pure validation (no write). Returns the normalized record fields or raises ApprovalError."""
    reg = ctx.registry
    if not reg.get("available"):
        raise ApprovalError(503, "APPROVAL_UNIT_REGISTRY_UNAVAILABLE")
    unit = reg["units"].get(str(payload.get("approval_unit_key") or ""))
    if unit is None:
        raise ApprovalError(404, "approval_unit_not_found")
    target = payload.get("target_kind") or TARGET_UNIT
    if target not in (TARGET_UNIT, TARGET_CLAIM):
        raise ApprovalError(400, "INVALID_TARGET_KIND")
    member = None
    claim_ref = None
    if target == TARGET_CLAIM:
        claim_ref = str(payload.get("claim_ref") or "").strip()
        member = _find_member(unit, claim_ref)
        if member is None:
            raise ApprovalError(404, "claim_not_in_unit")
        # one scope per claim whichever identifier (admin claim key / N0 claim id) the request used
        claim_ref = _member_ref(member)
    decision = payload.get("decision")
    if decision not in DECISIONS:
        raise ApprovalError(400, "INVALID_DECISION")
    # only the inputs an action really needs: a revoke states why; every other note is optional
    note = str(payload.get("note") or "").strip()
    if decision == REVOKED and len(note) < NOTE_MIN:
        raise ApprovalError(400, "NOTE_REQUIRED")
    qualifiers = sorted(set((member.get("scope_qualifiers") if member is not None else unit.get("scope_qualifiers")) or []))
    approved = _str_list(payload, "approved_aspects")
    held = _str_list(payload, "held_aspects")
    excluded = _str_list(payload, "excluded_aspects")
    listed = approved + held + excluded
    if len(listed) != len(set(listed)):
        raise ApprovalError(400, "ASPECT_SCOPE_OVERLAP")
    if set(listed) - set(unit["aspects"]):
        raise ApprovalError(400, "ASPECT_NOT_IN_UNIT", sorted(set(listed) - set(unit["aspects"])))
    if decision in APPROVING and set(listed) != set(unit["aspects"]):
        raise ApprovalError(400, "ASPECT_SCOPE_INCOMPLETE", sorted(set(unit["aspects"]) - set(listed)))
    # contract §2.2: an undetermined detected modality/role cannot be APPROVED; the admin's explicit expression
    # scope is then a limit (APPROVED_WITH_LIMIT only)
    detected_role = (member.get("assertion_role") if member is not None else unit.get("detected_assertion_role")) or UNSPECIFIED
    expression_limited = UNSPECIFIED in (unit.get("detected_modality") or UNSPECIFIED, detected_role) or detected_role == ROLE_ECHO
    if decision == APPROVED and (held or excluded or not approved):
        raise ApprovalError(400, "DECISION_ASPECT_MISMATCH", "APPROVED requires every aspect approved")
    if decision == APPROVED and detected_role == ROLE_ECHO:
        raise ApprovalError(409, "CUSTOMER_EXPERIENCE_NOT_PRODUCT_FACT", "APPROVED_WITH_LIMIT only (kept as experience)")
    if decision == APPROVED and expression_limited:
        raise ApprovalError(409, "EXPRESSION_SCOPE_UNSPECIFIED", "APPROVED_WITH_LIMIT only")
    condition_limit = str((payload.get("condition_limit") or {}).get("text") or "").strip() if isinstance(payload.get("condition_limit"), dict) else ""
    if condition_limit and decision != APPROVED_WITH_LIMIT:
        raise ApprovalError(400, "CONDITION_LIMIT_ONLY_WITH_LIMIT")
    if payload.get("condition_limit") is not None and len(condition_limit) < NOTE_MIN:
        raise ApprovalError(400, "CONDITION_LIMIT_TEXT_REQUIRED")
    # the original wording carries a color-result condition that no aspect approval covers: the approval is limited and
    # the condition is listed as excluded scope
    excluded_qualifiers = [QUALIFIER_COLOR_CONDITION] if (
        QUALIFIER_COLOR_CONDITION in qualifiers and "RESULT_COLOR" not in approved and decision in APPROVING) else []
    if decision == APPROVED and excluded_qualifiers:
        raise ApprovalError(409, "CLAIM_APPROVAL_LIMIT_REQUIRED", {"excluded_qualifiers": excluded_qualifiers})
    if decision == APPROVED_WITH_LIMIT and (not approved or not (held or excluded or expression_limited or condition_limit or excluded_qualifiers)):
        raise ApprovalError(400, "DECISION_ASPECT_MISMATCH", "APPROVED_WITH_LIMIT requires approved and held/excluded aspects")
    if decision not in APPROVING and approved:
        raise ApprovalError(400, "DECISION_ASPECT_MISMATCH", "only APPROVED* may approve aspects")
    hold_reason = payload.get("hold_reason")
    if decision == HOLD and hold_reason not in HOLD_REASONS:
        raise ApprovalError(400, "HOLD_REASON_REQUIRED", list(HOLD_REASONS))
    if decision != HOLD and hold_reason:
        raise ApprovalError(400, "HOLD_REASON_ONLY_FOR_HOLD")
    exclusion_reason = payload.get("exclusion_reason")
    if decision == EXCLUDED and exclusion_reason not in EXCLUSION_REASONS:
        raise ApprovalError(400, "EXCLUSION_REASON_REQUIRED", list(EXCLUSION_REASONS))
    if decision != EXCLUDED and exclusion_reason:
        raise ApprovalError(400, "EXCLUSION_REASON_ONLY_FOR_EXCLUDED")
    statement = str(payload.get("approved_statement") or "").strip() or None
    expression_source = payload.get("expression_source")
    revision_reason = str(payload.get("revision_reason") or "").strip()
    if decision in APPROVING:
        if expression_source not in EXPRESSION_SOURCES:
            raise ApprovalError(400, "EXPRESSION_SOURCE_REQUIRED", list(EXPRESSION_SOURCES))
        if expression_source == EXPRESSION_ORIGINAL and (statement or revision_reason):
            raise ApprovalError(400, "ORIGINAL_EXPRESSION_HAS_REVISION")
        # the original sentence states every aspect of the claim, so it cannot stand for a partial approval
        if expression_source == EXPRESSION_ORIGINAL and (excluded_qualifiers or held or excluded):
            raise ApprovalError(409, "CLAIM_APPROVAL_ORIGINAL_CARRIES_UNAPPROVED_SCOPE",
                                {"excluded_qualifiers": excluded_qualifiers, "unapproved_aspects": sorted(set(held) | set(excluded))})
        if expression_source == EXPRESSION_REVISED and (not statement or len(statement) < NOTE_MIN):
            raise ApprovalError(400, "APPROVED_STATEMENT_REQUIRED")
        if expression_source == EXPRESSION_REVISED and len(revision_reason) < NOTE_MIN:
            raise ApprovalError(400, "REVISION_REASON_REQUIRED")
        if expression_source == EXPRESSION_REVISED:
            _check_revision_scope(unit, statement, approved)
    elif statement or expression_source or revision_reason:
        raise ApprovalError(400, "EXPRESSION_ONLY_FOR_APPROVAL")
    products = _str_list(payload, "products")
    if not products:
        raise ApprovalError(400, "PRODUCTS_REQUIRED")
    if set(products) - set(unit["products"]):
        raise ApprovalError(409, "PRODUCT_OUT_OF_UNIT_SCOPE", sorted(set(products) - set(unit["products"])))
    condition = str(payload.get("condition_key") or "")
    if condition != unit["condition_key"]:
        raise ApprovalError(409, "CONDITION_SCOPE_MISMATCH", unit["condition_key"])

    seen = payload.get("seen") or {}
    if seen.get("unit_sha256") != unit["unit_sha256"]:
        raise ApprovalError(409, "APPROVAL_UNIT_CHANGED", {"unit_sha256": unit["unit_sha256"]})
    skey = scope_key(unit["unit_key"], products, condition, claim_ref)
    latest = latest_by_scope(records).get(skey)
    expected = latest["approval_id"] if latest else ROOT
    if payload.get("supersedes_record_id") != expected:
        raise ApprovalError(409, "CLAIM_APPROVAL_STALE_VIEW", {"latest_record_id": expected})
    if decision == REVOKED and (latest is None or latest["decision"] not in APPROVING):
        raise ApprovalError(409, "REVOKE_REQUIRES_APPROVAL")
    for other in latest_by_scope(records).values():
        if (other["approval_scope_key"] != skey and other["approval_unit_key"] == unit["unit_key"]
                and other["target_claim_ref"] == claim_ref and set(other["products"]) & set(products)
                and other["decision"] in APPROVING and decision in APPROVING):
            raise ApprovalError(409, "CLAIM_APPROVAL_SCOPE_OVERLAP", {"record_id": other["approval_id"]})

    risk = risk_module.assess(unit, member=member)
    expression = payload.get("expression_scope") or {}
    modality = expression.get("modality") or UNSPECIFIED
    role = expression.get("assertion_role") or UNSPECIFIED
    evidence_out: list[dict] = []
    expert_review = None
    risk_review = None
    members = [member] if member is not None else unit["members"]
    linked_q = None
    if decision in APPROVING:
        raw_evidence = payload.get("evidence") if isinstance(payload.get("evidence"), list) else []
        # Owner 2026-12-10: an admin judgement is the whole basis of its record (one item, the admin's reason)
        judgement = any(isinstance(e, dict) and e.get("type") == EV_ADMIN for e in raw_evidence)
        if judgement and len(raw_evidence) != 1:
            raise ApprovalError(400, "ADMIN_JUDGEMENT_ONLY_EVIDENCE")
        if target == TARGET_UNIT and not unit.get("group_trace_complete"):
            raise ApprovalError(409, "TRACE_INCOMPLETE", {"n0_group_id": unit.get("n0_group_id"), "claim_target_allowed": True})
        if target == TARGET_UNIT and unit.get("admin_relation_flags") and not judgement:
            raise ApprovalError(409, "ADMIN_N0_RELATION_UNCONFIRMED", {"flags": unit["admin_relation_flags"], "claim_target_allowed": True})
        if target == TARGET_CLAIM and not member.get("answer_sha256"):
            raise ApprovalError(409, "CLAIM_TRACE_MISSING")
        if target == TARGET_UNIT:
            # one approval record covers every member claim: refused when the members differ, or when it would sit
            # beside a claim-level decision it contradicts (the simple screen's triage, enforced on the write path)
            import review_reply_knowledge_simple_review as simple_review

            differences = simple_review.member_differences(unit, admin_claims_index(), risk)
            if differences and not (judgement and not set(differences) & JUDGEMENT_NEVER_DIFFERENCES):
                raise ApprovalError(409, "BUNDLE_MEMBERS_DIFFER", {"differences": differences, "claim_target_allowed": True})
            claim_level = simple_review.claim_level_records(records, unit["unit_key"])
            if any(not simple_review._same_as_bulk(r, unit) for r in claim_level):
                raise ApprovalError(409, "CLAIM_DECISION_DIFFERS", {"claim_level_records": len(claim_level),
                                                                    "claim_target_allowed": True})
        hold_only = [c for c in risk["categories"] if c["level"] == risk_module.LEVEL_HOLD_ONLY and set(c["aspects"]) & set(approved)]
        if hold_only and not judgement:
            raise ApprovalError(409, "CLAIM_APPROVAL_HOLD_ONLY", [c["code"] for c in hold_only])
        if modality not in MODALITIES or role not in ROLES:
            raise ApprovalError(409, "EXPRESSION_SCOPE_UNSPECIFIED")
        detected = unit.get("detected_modality") or UNSPECIFIED
        if detected != UNSPECIFIED and detected != modality:
            raise ApprovalError(409, "EXPRESSION_SCOPE_MISMATCH", {"detected_modality": detected})
        if detected_role != UNSPECIFIED and detected_role != role:
            raise ApprovalError(409, "EXPRESSION_SCOPE_MISMATCH", {"detected_assertion_role": detected_role})
        mine = _identities([member] if member is not None else unit["members"])
        for other in latest_by_scope(records).values():
            if (other["approval_unit_key"] != unit["unit_key"] and other["decision"] in APPROVING
                    and set(other["approved_aspects"]) & set(approved) and _identities(other["member_claims"]) & mine):
                raise ApprovalError(409, "CLAIM_APPROVAL_DUPLICATE_FACT",
                                    {"record_id": other["approval_id"], "approval_unit_key": other["approval_unit_key"]})
        evidence = payload.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            raise ApprovalError(400, "EVIDENCE_REQUIRED")
        if (unit.get("policy_links") or any(isinstance(e, dict) and e.get("type") == EV_OWNER for e in evidence)) and ctx.policy_latest is None:
            raise ApprovalError(503, "POLICY_STORE_NOT_CONFIGURED")
        requested: dict[str, set] = {}
        for e in evidence:
            for a in (e.get("aspects") or []) if isinstance(e, dict) else []:
                requested.setdefault(a, set()).add(e.get("type"))
        for qid in unit.get("policy_links") or []:
            st = ctx.question_state(qid)
            if st["status"] == "REGISTRATION_HOLD" and (
                    "RESULT_COLOR" in approved or any(EV_OFFICIAL not in requested.get(a, set()) for a in approved)):
                raise ApprovalError(409, "CLAIM_APPROVAL_IN_UNRESOLVED_POLICY_SCOPE", {"question_id": qid, "code": st["hold"]["code"]})
        if any(isinstance(e, dict) and e.get("type") == EV_EXPERT for e in evidence):
            expert_review = payload.get("expert_review") or {}
            if not isinstance(expert_review, dict) or any(expert_review.get(k) is not True for k in EXPERT_REVIEW_ITEMS):
                raise ApprovalError(400, "EXPERT_REVIEW_INCOMPLETE", list(EXPERT_REVIEW_ITEMS))
            expert_review = {k: "CONFIRMED" for k in EXPERT_REVIEW_ITEMS}
        covered: dict[str, set[str]] = {}
        for item in evidence:
            if not isinstance(item, dict):
                raise ApprovalError(400, "EVIDENCE_TYPE_INVALID")
            for a in item.get("aspects") or []:
                if a not in approved:
                    raise ApprovalError(400, "EVIDENCE_ASPECT_NOT_APPROVED", a)
        if any(item.get("type") == EV_OFFICIAL for item in evidence):
            if seen.get("k2_records_digest_sha256") != ctx.digest["sha256"]:
                raise ApprovalError(409, "CLAIM_APPROVAL_STALE_VIEW", "k2_records_digest")
            if ctx.env["status"] == ENV_MISMATCH:
                raise ApprovalError(409, "EVIDENCE_ENV_MISMATCH", {"environment": ctx.env["environment"]})
        for item in evidence:
            flags = (member.get("context_flags") or []) if member is not None else (unit.get("context_flags") or [])
            out = _validate_evidence_item(ctx, unit, item, products, risk, {"modality": modality, "assertion_role": role}, flags, member)
            evidence_out.append(out)
            for a in out["aspects"]:
                covered.setdefault(a, set()).add(out["type"])
        missing = sorted(set(approved) - set(covered))
        if missing:
            raise ApprovalError(400, "ASPECT_EVIDENCE_MISSING", missing)
        blocked = risk_module.blocked_aspects(risk, risk_module.LEVEL_AUTO_BLOCK) & set(approved)
        if blocked:
            raise ApprovalError(409, "CLAIM_APPROVAL_RISK_BLOCKED",
                                [c["code"] for c in risk["categories"] if c["level"] == risk_module.LEVEL_AUTO_BLOCK and set(c["aspects"]) & blocked])
        high = risk_module.blocked_aspects(risk, risk_module.LEVEL_OWNER_OR_OFFICIAL) & set(approved)
        # neither practice nor an admin judgement covers a high-risk aspect (archived: covered.get(a) == {EV_EXPERT})
        expert_only = sorted(a for a in high if not covered.get(a, set()) & {EV_OFFICIAL, EV_OWNER})
        if expert_only:
            raise ApprovalError(409, "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER", expert_only)
        need_review = risk_module.review_required_codes(risk)
        # each review code is a checklist the admin ticks; any unconfirmed item (information insufficient) blocks the
        # approval: the admin holds instead. Typed text never counts as a confirmation.
        rr = payload.get("risk_review") or {}
        machine = set(machine_confirmed_items(ctx, unit, risk, target)) if need_review else set()
        missing_items = {}
        for c in need_review:
            got = rr.get(c) if isinstance(rr, dict) else None
            items = [i for i in risk_module.REVIEW_CHECKLISTS.get(c, risk_module.DEFAULT_CHECKLIST) if i not in machine]
            miss = [i for i in items if not (isinstance(got, dict) and got.get(i) is True)]
            if miss:
                missing_items[c] = miss
        if missing_items:
            raise ApprovalError(400, "RISK_REVIEW_INCOMPLETE", missing_items)
        risk_review = {c: sorted(i for i in risk_module.REVIEW_CHECKLISTS.get(c, risk_module.DEFAULT_CHECKLIST) if i not in machine)
                       for c in need_review} or None
        used = sorted(machine & {i for c in need_review for i in risk_module.REVIEW_CHECKLISTS.get(c, risk_module.DEFAULT_CHECKLIST)})
        if risk_review and used:
            risk_review[MACHINE_CONFIRMED_KEY] = {"items": used, "check": "machine_product_check"}
        for qid in unit.get("policy_links") or []:
            st = ctx.question_state(qid)
            q_aspects = set(approved)
            if st["status"] == "REGISTRATION_HOLD":
                if "RESULT_COLOR" in q_aspects or any(EV_OFFICIAL not in covered.get(a, set()) for a in q_aspects):
                    raise ApprovalError(409, "CLAIM_APPROVAL_IN_UNRESOLVED_POLICY_SCOPE", {"question_id": qid, "code": st["hold"]["code"]})
            elif judgement:
                pass  # Owner 2026-12-10: the admin's reason covers an unregistered / not covering owner decision
            elif st["status"] == "PENDING":
                if any(EV_OFFICIAL not in covered.get(a, set()) for a in q_aspects):
                    raise ApprovalError(409, "CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE", {"question_id": qid})
            elif st["status"] == policy_module.OWNER_PRINCIPLE:
                pass  # the owner settled the question for every linked statement; normal evidence rules apply
            elif st["status"] == "REGISTERED":
                in_scope = q_aspects & ctx.question_aspects(qid)
                if any(not covered.get(a, set()) & {EV_OFFICIAL, EV_OWNER} for a in in_scope):
                    raise ApprovalError(409, "CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE", {"question_id": qid, "aspects": sorted(in_scope)})
                linked_q = linked_q or qid
            else:
                if any(EV_OFFICIAL not in covered.get(a, set()) for a in q_aspects):
                    raise ApprovalError(409, "OWNER_DECISION_NOT_CURRENT", {"question_id": qid, "status": st["status"]})
        conflict = confirmed_conflict(ctx, unit, records, products, set(approved), modality, role)
        if conflict:
            raise ApprovalError(409, "CLAIM_APPROVAL_CONFLICTING_VARIANT", conflict)
    elif decision == HOLD and hold_reason == "EVIDENCE_ENV_MISMATCH" and ctx.env["status"] != ENV_MISMATCH:
        raise ApprovalError(409, "HOLD_REASON_NOT_OBSERVED", ctx.env["status"])

    member_claims = [{"n0_claim_id": m.get("n0_claim_id"), "n0_claim_ids": m.get("n0_claim_ids") or [],
                      "claim_keys": m.get("claim_keys") or [], "knowledge_id": m["knowledge_id"],
                      "reply_sha256": m.get("answer_sha256"), "span": m.get("span"), "quote_sha256": m.get("text_sha256")}
                     for m in members]
    fingerprint = {
        "members": [{"knowledge_id": m["knowledge_id"], "reply_sha256": m["reply_sha256"], "quote_sha256": m["quote_sha256"]} for m in member_claims],
        "unit": {"approval_unit_key": unit["unit_key"], "unit_registry_version": reg["version"],
                 "unit_sha256": unit["unit_sha256"], "member_claim_set_sha256": _jsha(member_claims)},
        "evidence": [{k: e.get(k) for k in ("source_id", "entry_key", "entry_content_sha256", "evidence_usability", "k2_by_product")}
                     for e in evidence_out if e["type"] == EV_OFFICIAL],
        "policy": _policy_fingerprint(ctx, unit),
    }
    return {
        "unit": unit, "target_kind": target, "claim_ref": claim_ref, "scope_key": skey, "supersedes": expected,
        "products": sorted(products), "condition_key": condition, "member_claims": member_claims, "decision": decision,
        "approved_statement": statement if decision in APPROVING and expression_source == EXPRESSION_REVISED else None,
        "approved_expression": {
            "source": expression_source,
            "original_refs": [{"knowledge_id": m["knowledge_id"], "reply_sha256": m["reply_sha256"], "span": m["span"],
                               "quote_sha256": m["quote_sha256"]} for m in member_claims],
            "revised_statement": statement if expression_source == EXPRESSION_REVISED else None,
            "revision_reason": revision_reason or None,
            "condition_limit": condition_limit or None,
            "excluded_qualifiers": excluded_qualifiers,
        } if decision in APPROVING else None,
        "exclusion_reason": exclusion_reason if decision == EXCLUDED else None,
        "approved": approved, "held": held,
        "excluded": excluded, "modalities": [modality] if decision in APPROVING else [],
        "roles": [role] if decision in APPROVING else [], "evidence": evidence_out,
        "evidence_types": sorted({e["type"] for e in evidence_out}), "expert_review": expert_review,
        "risk_review": risk_review, "risk": risk, "fingerprint": fingerprint, "hold_reason": hold_reason, "note": note,
        "linked_policy_question_id": linked_q,
        "knowledge_basis": {"evidence_types": sorted({e["type"] for e in evidence_out}),
                            "distinct_source_count": unit.get("distinct_source_count"),
                            "n0_group_permission": unit.get("n0_group_permission"),
                            "conflict_status": unit.get("conflict_status"),
                            "condition": (member.get("condition") if member is not None else
                                          {"status": unit.get("condition_status"), "restorations": unit.get("condition_restorations") or []}),
                            "detected_assertion_role": detected_role,
                            "author_identities": sorted({m.get("author_identity") or UNSPECIFIED for m in members}),
                            "product_scope": unit.get("product_scope"), "scope_qualifiers": qualifiers},
    }


def confirmed_conflict(ctx: Context, unit: dict, records: list[dict], products: list[str], aspects: set[str],
                       modality: str, role: str) -> dict | None:
    """CONFLICT_CONFIRMED: an approved peer in the same topic with overlapping products, the same known condition and
    the same mode/modality/role whose value, color or polarity differs on an approved aspect."""
    topic = unit.get("conflict_topic_key")
    if not topic or unit.get("condition_status") in risk_module.CONDITION_UNRESOLVED_STATES:
        return None
    for rec in latest_by_scope(records).values():
        if rec["decision"] not in APPROVING or rec["approval_unit_key"] == unit["unit_key"]:
            continue
        peer = ctx.registry["units"].get(rec["approval_unit_key"])
        if not peer or peer.get("conflict_topic_key") != topic or not set(rec["products"]) & set(products):
            continue
        if peer.get("mode") != unit.get("mode") or rec["approved_modalities"] != [modality] or rec["approved_roles"] != [role]:
            continue
        shared = aspects & set(rec["approved_aspects"])
        for a in shared:
            mine = sorted(v for v in unit.get("values") or [] if value_aspect(unit, v) == a)
            theirs = sorted(v for v in peer.get("values") or [] if value_aspect(peer, v) == a)
            if a == "RESULT_COLOR":
                mine, theirs = unit.get("result_colors") or [], peer.get("result_colors") or []
            if (mine and theirs and mine != theirs) or unit.get("polarity") != peer.get("polarity"):
                return {"record_id": rec["approval_id"], "peer_unit_key": peer["unit_key"], "aspect": a}
    return None


# ---------------------------------------------------------------- derived state

def derive_state(ctx: Context, rec: dict) -> dict:
    """Current state of one record from its dependency fingerprint. The stored record is never changed."""
    reasons = []
    fp = rec.get("dependency_fingerprint") or {}
    unit = ctx.registry.get("units", {}).get(rec["approval_unit_key"]) if ctx.registry.get("available") else None
    if unit is None:
        reasons.append(STALE_UNIT)
    else:
        cur_members = [m for m in unit["members"] if rec["target_claim_ref"] is None or _find_member(unit, rec["target_claim_ref"]) is m]
        cur = [{"n0_claim_id": m.get("n0_claim_id"), "n0_claim_ids": m.get("n0_claim_ids") or [],
                "claim_keys": m.get("claim_keys") or [], "knowledge_id": m["knowledge_id"], "reply_sha256": m.get("answer_sha256"),
                "span": m.get("span"), "quote_sha256": m.get("text_sha256")} for m in cur_members]
        if _jsha(cur) != (fp.get("unit") or {}).get("member_claim_set_sha256"):
            reasons.append(STALE_MEMBER)
        elif unit["unit_sha256"] != rec["unit_sha256"]:
            reasons.append(STALE_UNIT)
    hashes = ctx.reply_hashes()
    for m in fp.get("members") or []:
        now = hashes.get(m["knowledge_id"])
        if now is not None and now != m["reply_sha256"] and STALE_MEMBER not in reasons:
            reasons.append(STALE_MEMBER)
    for e in fp.get("evidence") or []:
        source, entry = ctx.entry(e["source_id"], e["entry_key"])
        if entry is None:
            reasons.append(STALE_EVIDENCE)
            break
        use = official_usability(ctx, source, entry, sorted((e.get("k2_by_product") or {}).keys()))
        if use["entry_sha256"] != e["entry_content_sha256"] or use["usability"] != e["evidence_usability"] or {
                k: v["k2_state"] for k, v in use["by_product"].items()} != {k: v["k2_state"] for k, v in (e.get("k2_by_product") or {}).items()}:
            reasons.append(STALE_EVIDENCE)
            break
    policy_unavailable = False
    for p in fp.get("policy") or []:
        st = ctx.question_state(p["question_id"])
        if st["status"] == "POLICY_STORE_NOT_CONFIGURED":
            policy_unavailable = True
            continue
        if st.get("decision_id") != p.get("decision_id") or st["status"] != p["status"]:
            now_overlap = set(st.get("products") or []) & set((unit or {}).get("policy_product_groups") or [])
            if now_overlap or p.get("products_overlap") or st["status"] == "REGISTRATION_HOLD" or p["status"] == "REGISTRATION_HOLD":
                reasons.append(STALE_POLICY)
                break
    return {"state": reasons[0] if reasons else rec["decision"], "decision": rec["decision"], "stale_reasons": reasons,
            "policy_state_unavailable": policy_unavailable, "release_state": RELEASE_STATE, "ai_usage": AI_USAGE}


# ---------------------------------------------------------------- views

def unit_summary(unit: dict) -> dict:
    keep = ("unit_key", "n0_group_id", "n0_group_kind", "n0_group_permission", "n0_group_size", "group_trace_complete",
            "claim_type", "products", "guide_products", "unmapped_products", "policy_product_groups", "condition_key",
            "condition_source", "values", "result_colors", "polarity", "mode", "detected_modality", "detected_assertion_role",
            "aspects", "risk_flags", "context_flags", "policy_links", "registration_hold_links", "conflict_topic_key",
            "conflict_status", "conflict_peer_count", "distinct_source_count", "unit_sha256", "split_n0_claims",
            "condition_status", "condition_restorations", "product_scope", "assertion_role_counts", "author_identities",
            "admin_relation_flags", "scope_qualifiers")
    return {k: unit.get(k) for k in keep} | {"member_count": len(unit["members"])}


_RISK_COUNTS: dict = {"key": None, "value": None}


def _risk_counts(reg: dict) -> dict[str, int]:
    if _RISK_COUNTS["key"] != reg.get("file_sha256"):
        counts: dict[str, int] = {}
        for u in reg["units"].values():
            lv = risk_module.assess(u)["overall"]
            counts[lv] = counts.get(lv, 0) + 1
        _RISK_COUNTS.update({"key": reg.get("file_sha256"), "value": counts})
    return _RISK_COUNTS["value"]


def unit_records(records: list[dict], unit_key: str) -> list[dict]:
    return [r for r in records if r["approval_unit_key"] == unit_key]


def unit_state(ctx: Context, records: list[dict], unit_key: str) -> dict:
    latest = [r for r in latest_by_scope(unit_records(records, unit_key)).values()]
    states = [derive_state(ctx, r) | {"approval_id": r["approval_id"], "products": r["products"], "target_kind": r["target_kind"],
                                      "target_claim_ref": r["target_claim_ref"]} for r in latest]
    return {"scopes": states, "approval_state": _rollup(states),
            "unit_decided": any(s["target_kind"] == TARGET_UNIT for s in states),
            "claims_decided": sum(1 for s in states if s["target_kind"] == TARGET_CLAIM)}


def _rollup(states: list[dict]) -> str:
    if not states:
        return "UNDECIDED"
    names = {s["state"] for s in states}
    for s in (STALE_MEMBER, STALE_UNIT, STALE_EVIDENCE, STALE_POLICY):
        if s in names:
            return "REVIEW_REQUIRED"
    for s in DECISIONS:
        if s in names:
            return s
    return "UNDECIDED"


def _member_view(unit: dict, m: dict, admin_claims: dict[str, dict]) -> dict:
    claims = [admin_claims[k] for k in m.get("claim_keys") or [] if k in admin_claims]
    return {
        "claim_ref": _member_ref(m), "n0_claim_id": m.get("n0_claim_id"), "n0_claim_ids": m.get("n0_claim_ids") or [],
        "claim_keys": m.get("claim_keys") or [], "knowledge_id": m["knowledge_id"], "reply_sha256": m.get("answer_sha256"),
        "span": m.get("span"), "quote_sha256": m.get("text_sha256"), "context_flags": m.get("context_flags") or [],
        "condition_inherited": bool(m.get("condition_inherited")),
        "condition": m.get("condition"), "assertion_role": m.get("assertion_role"), "author_identity": m.get("author_identity"),
        "admin_claims": [{"claim_key": c["claim_key"], "canonical_label": c.get("canonical_key"), "quote": c.get("quote"),
                          "products": c.get("products"), "analysis_class": c.get("analysis_class")} for c in claims],
        "trace_complete": bool(m.get("answer_sha256")), "scope_qualifiers": m.get("scope_qualifiers") or [],
    }


SOURCE_EXCERPT_LIMIT = 30


def source_excerpts(db: Session, members: list[dict]) -> dict[str, dict]:
    """Original wording around each member claim, read from the stored reply / Q&A answer. The text is shown only when
    its sha256 still equals the hash the claim was extracted from."""
    from db import CommerceQnaRaw, NaverReviewReplyRaw

    review_keys, qna_keys = set(), set()
    for m in members:
        kid = m["knowledge_id"]
        if kid.startswith("rrk:"):
            review_keys.add(kid.removeprefix("rrk:"))
        else:
            qna_keys.add(kid)
    texts: dict[str, str | None] = {}
    if review_keys:
        for r in db.query(NaverReviewReplyRaw.review_key, NaverReviewReplyRaw.reply_text).filter(
                NaverReviewReplyRaw.review_key.in_(sorted(review_keys))).all():
            texts["rrk:" + str(r.review_key)] = r.reply_text
    if qna_keys:
        for r in db.query(CommerceQnaRaw.qna_key, CommerceQnaRaw.answer_text).filter(CommerceQnaRaw.qna_key.in_(sorted(qna_keys))).all():
            texts[str(r.qna_key)] = r.answer_text
    out = {}
    for m in members:
        body = texts.get(m["knowledge_id"])
        span = m.get("span") if isinstance(m.get("span"), list) and len(m.get("span")) >= 2 else None
        if body is None:
            out[_member_ref(m)] = {"status": "SOURCE_NOT_STORED"}
        elif _sha(body) != m.get("answer_sha256"):
            out[_member_ref(m)] = {"status": "SOURCE_CHANGED"}
        elif span is None:
            out[_member_ref(m)] = {"status": "SPAN_MISSING"}
        else:
            a, b = int(span[0]), int(span[1])
            out[_member_ref(m)] = {"status": "OK", "before": body[max(0, a - SOURCE_CONTEXT_CHARS):a], "text": body[a:b],
                                   "after": body[b:b + SOURCE_CONTEXT_CHARS]}
    return out


_ADMIN_CLAIMS: dict = {"key": None, "value": None}


def admin_claims_index() -> dict[str, dict]:
    p = SOURCES_DIR / "claim_decomposition_v1.json"
    if not p.is_file():
        return {}
    st = p.stat()
    key = (st.st_mtime_ns, st.st_size)
    if _ADMIN_CLAIMS["key"] != key:
        data = json.loads(p.read_text(encoding="utf-8"))
        _ADMIN_CLAIMS.update({"key": key, "value": {c["claim_key"]: c for c in data.get("claims") or []}})
    return _ADMIN_CLAIMS["value"]


def resolve_knowledge_query(reg: dict, query: str) -> list[str]:
    """Admin search: an exact knowledge id, "naver_review:N", or a bare number that matches any source kind
    (review reply "rrk:naver_review:N", Q&A "product:N" / "customer:N")."""
    q = str(query or "").strip()
    index = reg.get("by_knowledge") or {}
    if q in index:
        return [q]
    if f"rrk:{q}" in index:
        return [f"rrk:{q}"]
    if q.isdigit():
        return sorted(k for k in index if k.rsplit(":", 1)[-1] == q)
    return []


def unit_detail(ctx: Context, unit: dict, records: list[dict], focus_knowledge_id: str | None = None) -> dict:
    admin = admin_claims_index()
    group_units = [unit_summary(ctx.registry["units"][k]) for k in ctx.registry["by_group"].get(unit.get("n0_group_id") or "", [])
                   if k != unit["unit_key"]]
    history = unit_records(records, unit["unit_key"])
    peers = [unit_summary(u) for u in ctx.registry["units"].values()
             if u.get("conflict_topic_key") == unit.get("conflict_topic_key") and u["unit_key"] != unit["unit_key"]
             and unit.get("conflict_status") == "CONFLICT_CANDIDATE"][:20]
    shown = unit["members"][:SOURCE_EXCERPT_LIMIT] + [
        m for m in unit["members"][SOURCE_EXCERPT_LIMIT:] if focus_knowledge_id and m["knowledge_id"] == focus_knowledge_id]
    excerpts = source_excerpts(ctx.db, shown)
    return {
        "unit": unit_summary(unit),
        "members": [_member_view(unit, m, admin) | {"source_excerpt": excerpts.get(_member_ref(m), {"status": "NOT_LOADED"})}
                    for m in unit["members"]],
        "source_excerpt_limit": SOURCE_EXCERPT_LIMIT,
        "risk": risk_module.assess(unit),
        "member_risk": {_member_ref(m): risk_module.assess(unit, member=m) for m in unit["members"]
                        if m.get("context_flags") or m.get("condition_inherited") or m.get("scope_qualifiers")},
        "review_checklists": {c: list(v) for c, v in risk_module.REVIEW_CHECKLISTS.items()},
        "evidence_candidates": evidence_candidates(ctx, unit),
        "policy": [ctx.question_state(q) | {"question_aspects": sorted(ctx.question_aspects(q)),
                                            "decision_text": ((ctx.policy_latest or {}).get(q) or {}).get("decision_text")}
                   for q in unit.get("policy_links") or []],
        "group_units": group_units[:50], "group_unit_count": len(group_units), "conflict_peers": peers,
        "history": [r | {"derived": derive_state(ctx, r)} for r in history],
        "state": unit_state(ctx, records, unit["unit_key"]),
        "environment": ctx.env, "k2_records_digest_sha256": ctx.digest["sha256"],
        "release": {"state": RELEASE_STATE, "ai_usage": AI_USAGE,
                    "reason": "K5 릴리스 v1은 주장 승인을 포함하지 않으며 v2 계약은 아직 없습니다"},
    }


# ---------------------------------------------------------------- routes

def register_claim_approval_routes(app, *, get_db_dep) -> None:
    import review_reply_knowledge_api as rk
    from admin_users import _primary_role, get_claims_from_request, require_role_level

    def _records(db: Session) -> list[dict] | None:
        return load_records(db) if store_configured(db) else None

    def _require_reader(request: Request) -> None:
        # unapproved claims, customer source text and review history are for knowledge administrators only
        require_role_level(request, minimum=MIN_ROLE)

    @app.get("/reviews/reply-knowledge/approval-units", response_model=dict)
    def list_approval_units(
        request: Request, response: Response, db: Session = Depends(get_db_dep),
        claim_type: str | None = Query(None), product: str | None = Query(None), kind: str | None = Query(None),
        policy: str | None = Query(None), risk: str | None = Query(None), conflict: str | None = Query(None),
        state: str | None = Query(None), knowledge_id: str | None = Query(None), admin_only: bool = Query(False),
        offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
    ):
        _require_reader(request)
        ctx = Context(db)
        reg = ctx.registry
        if not reg.get("available"):
            raise HTTPException(status_code=503, detail="APPROVAL_UNIT_REGISTRY_UNAVAILABLE")
        records = _records(db)
        matched = resolve_knowledge_query(reg, knowledge_id) if knowledge_id else []
        keys = sorted({k for kid in matched for k in reg["by_knowledge"][kid]}) if knowledge_id else sorted(reg["units"])
        rows = []
        for k in keys:
            u = reg["units"][k]
            if claim_type and u["claim_type"] != claim_type:
                continue
            if product and product not in u["products"] and product not in (u.get("guide_products") or []):
                continue
            if kind and u.get("n0_group_kind") != kind:
                continue
            if policy and policy not in (u.get("policy_links") or []):
                continue
            if conflict and u.get("conflict_status") != conflict:
                continue
            if admin_only and not any(m.get("claim_keys") for m in u["members"]):
                continue
            r = risk_module.assess(u)
            if risk and r["overall"] != risk:
                continue
            full = unit_state(ctx, records, k) if records is not None else None
            st = full["approval_state"] if full else None
            if state and st != state:
                continue
            rows.append(unit_summary(u) | {"risk_overall": r["overall"], "approval_state": st,
                                           "unit_decided": full["unit_decided"] if full else None,
                                           "claims_decided": full["claims_decided"] if full else None})
        page = rows[offset: offset + limit]
        wanted = set(matched)

        def first_member(row):
            ms = reg["units"][row["unit_key"]]["members"]
            return next((m for m in ms if m["knowledge_id"] in wanted), ms[0] if ms else None) if knowledge_id else (ms[0] if ms else None)

        firsts = {row["unit_key"]: first_member(row) for row in page}
        excerpts = source_excerpts(db, [m for m in firsts.values() if m])
        for row in page:
            m = firsts[row["unit_key"]]
            row["preview"] = excerpts.get(_member_ref(m)) if m else None
            row["focus_knowledge_id"] = m["knowledge_id"] if m and knowledge_id else None
        return rk.private_view(request, response, {
            "registry": {k: reg.get(k) for k in ("version", "file_sha256", "content_sha256", "detector_version", "n0_snapshot", "counts")},
            "store_configured": records is not None, "total": len(rows), "offset": offset, "limit": limit,
            "items": page,
        })

    @app.get("/reviews/reply-knowledge/approval-units/{unit_key}", response_model=dict)
    def get_approval_unit(unit_key: str, request: Request, response: Response, db: Session = Depends(get_db_dep),
                          knowledge_id: str | None = None):
        _require_reader(request)
        ctx = Context(db)
        if not ctx.registry.get("available"):
            raise HTTPException(status_code=503, detail="APPROVAL_UNIT_REGISTRY_UNAVAILABLE")
        unit = ctx.registry["units"].get(unit_key)
        if unit is None:
            raise HTTPException(status_code=404, detail="approval_unit_not_found")
        records = _records(db)
        detail = unit_detail(ctx, unit, records or [], focus_knowledge_id=knowledge_id)
        if records is None:
            detail["history"] = None
            detail["state"] = None
        return rk.private_view(request, response, detail | {"store_configured": records is not None,
                                                            "write_enabled": write_enabled(),
                                                            "write_target": write_target(db, ctx.env)})

    @app.get("/reviews/reply-knowledge/n0-groups/{group_id}", response_model=dict)
    def get_n0_group(group_id: str, request: Request, response: Response, db: Session = Depends(get_db_dep)):
        _require_reader(request)
        reg = load_unit_registry()
        if not reg.get("available"):
            raise HTTPException(status_code=503, detail="APPROVAL_UNIT_REGISTRY_UNAVAILABLE")
        keys = reg["by_group"].get(group_id)
        if not keys:
            raise HTTPException(status_code=404, detail="n0_group_not_found")
        units = [reg["units"][k] for k in keys]
        return rk.private_view(request, response, {
            "n0_group_id": group_id, "group_trace_complete": all(u["group_trace_complete"] for u in units),
            "n0_group_size": units[0].get("n0_group_size"), "units": [unit_summary(u) for u in units],
            "bulk_approval_allowed": all(u["group_trace_complete"] for u in units),
        })

    @app.get("/reviews/reply-knowledge/items/{knowledge_id}/claim-approvals", response_model=dict)
    def get_item_claim_approvals(knowledge_id: str, request: Request, response: Response, db: Session = Depends(get_db_dep)):
        _require_reader(request)
        ctx = Context(db)
        if not ctx.registry.get("available"):
            raise HTTPException(status_code=503, detail="APPROVAL_UNIT_REGISTRY_UNAVAILABLE")
        records = _records(db)
        admin = admin_claims_index()
        claims = []
        for k in ctx.registry["by_knowledge"].get(knowledge_id, []):
            u = ctx.registry["units"][k]
            ust = unit_state(ctx, records, k) if records is not None else None
            for m in u["members"]:
                if m["knowledge_id"] != knowledge_id:
                    continue
                ref = _member_ref(m)
                own = None
                if ust is not None:
                    own = next((s for s in ust["scopes"] if s["target_claim_ref"] in [ref] + (m.get("claim_keys") or []) + [m.get("n0_claim_id")]), None)
                claims.append(_member_view(u, m, admin) | {
                    "unit": unit_summary(u), "unit_approval_state": ust["approval_state"] if ust else None,
                    "claim_approval": own,
                    "effective_state": (own or {}).get("state") or (ust["approval_state"] if ust else None),
                })
        claims.sort(key=lambda c: (c["span"] or [0])[0] if isinstance(c["span"], list) else 0)
        return rk.private_view(request, response, {"knowledge_id": knowledge_id, "store_configured": records is not None,
                                                   "claims": claims, "release_state": RELEASE_STATE, "ai_usage": AI_USAGE})

    @app.get("/reviews/reply-knowledge/claim-approvals/history", response_model=dict)
    def get_claim_approval_history(request: Request, response: Response, db: Session = Depends(get_db_dep),
                                   unit_key: str | None = Query(None), scope_key_: str | None = Query(None, alias="scope_key")):
        _require_reader(request)
        records = _records(db)
        if records is None:
            return rk.private_view(request, response, {"store_configured": False, "records": None})
        ctx = Context(db)
        rows = [r for r in records if (not unit_key or r["approval_unit_key"] == unit_key)
                and (not scope_key_ or r["approval_scope_key"] == scope_key_)]
        return rk.private_view(request, response, {"store_configured": True,
                                                   "records": [r | {"derived": derive_state(ctx, r)} for r in rows]})

    @app.get("/reviews/reply-knowledge/claim-approvals/summary", response_model=dict)
    def get_claim_approval_summary(request: Request, response: Response, db: Session = Depends(get_db_dep)):
        _require_reader(request)
        reg = load_unit_registry()
        records = _records(db)
        out = {"registry_available": reg.get("available", False), "registry_counts": reg.get("counts"),
               "registry_version": reg.get("version"), "write_target": write_target(db),
               "store_configured": records is not None, "write_enabled": write_enabled(),
               "release_state": RELEASE_STATE, "ai_usage": AI_USAGE, "k5_release_v1_includes_claim_approvals": False,
               "risk_counts": _risk_counts(reg) if reg.get("available") else None}
        if records is None:
            return rk.private_view(request, response, out | {"claim_approval_counts": None, "record_count": None})
        ctx = Context(db)
        by_state: dict[str, int] = {}
        for r in latest_by_scope(records).values():
            s = derive_state(ctx, r)["state"]
            by_state[s] = by_state.get(s, 0) + 1
        return rk.private_view(request, response, out | {"claim_approval_counts": by_state, "record_count": len(records),
                                                         "environment": ctx.env})

    def _identity(request: Request):
        roles = require_role_level(request, minimum=MIN_ROLE)
        claims = get_claims_from_request(request)
        uid = str(claims.get("sub") or claims.get("uid") or claims.get("user_id") or "").strip() or None
        email = str(claims.get("email") or "").strip() or None
        if not uid and not email:
            raise HTTPException(status_code=401, detail="reviewer_identity_missing")
        return uid, email, _primary_role(roles)

    @app.post("/reviews/reply-knowledge/claim-approvals/verify", response_model=dict)
    def verify_claim_approval(request: Request, response: Response, payload: dict = Body(default_factory=dict),
                              db: Session = Depends(get_db_dep)):
        """Dry run of every check (evidence, fingerprints, duplicate request, supersede chain). Never writes."""
        _identity(request)
        records = _records(db) or []
        ctx = Context(db)
        request_id = str(payload.get("request_id") or "").strip()
        dup = next((r for r in records if request_id and r["request_id"] == request_id), None)
        try:
            n = validate_request(ctx, payload, records=records)
        except ApprovalError as exc:
            return rk.private_view(request, response, {"ok": False, "status": exc.status, "code": exc.code, "detail": exc.detail,
                                                       "duplicate_request_id": bool(dup), "store_configured": store_configured(db)})
        return rk.private_view(request, response, {
            "ok": True, "duplicate_request_id": bool(dup), "store_configured": store_configured(db),
            "would_supersede": n["supersedes"], "scope_key": n["scope_key"], "evidence": n["evidence"], "risk": n["risk"],
            "dependency_fingerprint": n["fingerprint"], "environment": ctx.env, "write_enabled": write_enabled(),
            "write_target": write_target(db, ctx.env), "scope": {
                "target_kind": n["target_kind"], "claim_ref": n["claim_ref"], "products": n["products"],
                "condition_key": n["condition_key"], "decision": n["decision"], "approved_aspects": n["approved"],
                "held_aspects": n["held"], "excluded_aspects": n["excluded"], "member_count": len(n["member_claims"]),
                "approved_expression": n["approved_expression"], "exclusion_reason": n["exclusion_reason"],
                "hold_reason": n["hold_reason"], "scope_qualifiers": n["knowledge_basis"]["scope_qualifiers"]},
        })

    @app.post("/reviews/reply-knowledge/claim-approvals", response_model=dict)
    def create_claim_approval(request: Request, response: Response, payload: dict = Body(default_factory=dict),
                              db: Session = Depends(get_db_dep)):
        return save_claim_approval(request, response, db, payload)

    def save_claim_approval(request: Request, response: Response, db: Session, payload: dict) -> dict:
        """The single write path (also used by the knowledge inbox list approval): same gates, same validation, same
        dedicated writer, same append-only table."""
        if reply_knowledge_excluded():
            raise HTTPException(status_code=409, detail={"code": REPLY_EXCLUSION_CODE, "record": REPLY_EXCLUSION_RECORD})
        if not write_enabled():
            raise HTTPException(status_code=409, detail="claim_approval_write_not_enabled")
        uid, email, role = _identity(request)
        target = write_target(db)
        if not target["allowed"]:
            code = ("CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED" if target["environment"] == OPERATIONAL_ENVIRONMENT
                    else "CLAIM_APPROVAL_TARGET_NOT_ISOLATED")
            raise HTTPException(status_code=409, detail={"code": code, "detail": target["reason"]})
        if not store_configured(db):
            raise HTTPException(status_code=503, detail="CLAIM_APPROVAL_STORE_NOT_CONFIGURED")
        request_id = str(payload.get("request_id") or "").strip()
        if not request_id:
            raise HTTPException(status_code=400, detail="request_id_required")
        digest = request_sha256(payload)
        if target["writer"] == WRITER_DEDICATED:
            engine = writer_engine()
            if engine is None:
                raise HTTPException(status_code=409, detail={"code": "CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED",
                                                             "detail": "CLAIM_WRITER_DB_NOT_CONFIGURED"})
            wdb = Session(bind=engine)
        elif target["mode"] == ISOLATED_ENVIRONMENT:
            wdb = db
        else:
            raise HTTPException(status_code=409, detail={"code": "CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED",
                                                         "detail": "CLAIM_WRITER_DB_NOT_CONFIGURED"})
        try:
            return _write(request, response, db, wdb, target, payload, request_id, digest, uid, email, role)
        except (OperationalError, ProgrammingError):
            if wdb is db:
                raise
            wdb.rollback()
            raise HTTPException(status_code=503, detail="CLAIM_WRITER_DB_UNAVAILABLE")
        finally:
            if wdb is not db:
                wdb.close()

    def _write(request, response, db, wdb, target, payload, request_id, digest, uid, email, role):
        def _replay() -> dict | None:
            row = wdb.query(ReviewReplyKnowledgeClaimApproval).filter(ReviewReplyKnowledgeClaimApproval.request_id == request_id).one_or_none()
            if row is None:
                return None
            if row.request_payload_sha256 != digest or row.reviewer_uid != uid or row.reviewer_email != email:
                raise HTTPException(status_code=409, detail="CLAIM_APPROVAL_REQUEST_ID_REUSED")
            return rk.private_view(request, response, {"ok": True, "duplicate": True, "claim_approval": _record_dict(row)})

        replay = _replay()
        if replay:
            return replay
        with _WRITE_LOCK:
            _serialize_writes(wdb)
            ctx = Context(db)
            if wdb is not db and k2_digest(wdb)["sha256"] != ctx.digest["sha256"]:
                wdb.rollback()
                raise HTTPException(status_code=409, detail={"code": "CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED",
                                                             "detail": "K2_CHANGED_DURING_WRITE"})
            if target["mode"] == OPERATIONAL_ENVIRONMENT and ctx.env["status"] != ENV_RECONCILED:
                wdb.rollback()
                raise HTTPException(status_code=409, detail={"code": "CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED",
                                                             "detail": "K2_REFERENCE_MISMATCH"})
            try:
                n = validate_request(ctx, payload, records=load_records(wdb))
            except ApprovalError as exc:
                wdb.rollback()
                raise exc.http()
            return _store(request, response, wdb, ctx, n, request_id, digest, uid, email, role, _replay)

    import review_reply_knowledge_simple_review as simple_review

    simple_review.register_simple_review_routes(app, get_db_dep=get_db_dep, load_records=_records, require_reader=_require_reader,
                                                save_approval=save_claim_approval)

    def _store(request, response, db, ctx, n, request_id, digest, uid, email, role, _replay):
        unit = n["unit"]
        row = ReviewReplyKnowledgeClaimApproval(
            approval_id="rca_" + uuid.uuid4().hex, request_id=request_id, request_payload_sha256=digest,
            supersedes_record_id=n["supersedes"], target_kind=n["target_kind"], approval_unit_key=unit["unit_key"],
            target_claim_ref=n["claim_ref"], n0_group_id=unit.get("n0_group_id"), unit_registry_version=ctx.registry["version"],
            unit_sha256=unit["unit_sha256"], approval_scope_key=n["scope_key"], products_json=_dumps(n["products"]),
            condition_key=n["condition_key"], member_claims_json=_dumps(n["member_claims"]),
            member_claim_set_sha256=n["fingerprint"]["unit"]["member_claim_set_sha256"], decision=n["decision"],
            approved_statement=n["approved_statement"],
            approved_expression_json=_dumps(n["approved_expression"]) if n["approved_expression"] else None,
            exclusion_reason=n["exclusion_reason"], approved_aspects_json=_dumps(n["approved"]),
            held_aspects_json=_dumps(n["held"]), excluded_aspects_json=_dumps(n["excluded"]),
            approved_modalities_json=_dumps(n["modalities"]), approved_roles_json=_dumps(n["roles"]),
            evidence_json=_dumps(n["evidence"]), evidence_types_json=_dumps(n["evidence_types"]),
            expert_review_json=_dumps(n["expert_review"]) if n["expert_review"] else None,
            risk_review_json=_dumps(n["risk_review"]) if n["risk_review"] else None,
            risk_snapshot_json=_dumps({"overall": n["risk"]["overall"], "codes": [c["code"] for c in n["risk"]["categories"]]}),
            environment=ctx.env["environment"], k2_records_digest=ctx.digest["sha256"], evidence_env_status=ctx.env["status"],
            dependency_fingerprint_json=_dumps(n["fingerprint"]), knowledge_basis_json=_dumps(n["knowledge_basis"]),
            linked_policy_question_id=n["linked_policy_question_id"], hold_reason=n["hold_reason"], note=n["note"],
            reviewer_uid=uid, reviewer_email=email, reviewer_role=role, created_at=datetime.now(ZoneInfo("Asia/Seoul")),
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            replay = _replay()
            if replay:
                return replay
            raise HTTPException(status_code=409, detail="CLAIM_APPROVAL_STALE_VIEW")
        db.refresh(row)
        rec = _record_dict(row)
        return rk.private_view(request, response, {
            "ok": True, "duplicate": False, "claim_approval": rec, "derived": derive_state(ctx, rec),
            "release_state": RELEASE_STATE, "ai_usage": AI_USAGE, "k1_created": False, "k2_changed": False,
            "generator_connected": False,
        })


__all__ = ["register_claim_approval_routes", "migrate_claim_approval", "ReviewReplyKnowledgeClaimApproval",
           "load_unit_registry", "validate_request", "derive_state", "WRITE_ENV"]
