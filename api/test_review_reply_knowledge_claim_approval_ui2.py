"""UI-2: NAS single-store write gate, server-side bundle guard and the decision lifecycle (TEST_ONLY fixtures)."""
import contextlib
import copy
import io
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy.engine import make_url

import claim_approval_migration
import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_simple_review as sr
from db import SessionLocal
from test_review_reply_knowledge_claim_approval import (
    ADMIN,
    L_BROWN,
    L_RED,
    MARKETING,
    U_RATIO_5_5,
    U_STORAGE,
    URL,
    UNITS,
    ClaimApprovalApiBase,
    _code,
)

DB_ID = "a" * 64
OPERATIONAL_OK = {
    ca.ENVIRONMENT_ENV: ca.OPERATIONAL_ENVIRONMENT,
    ca.OPERATIONAL_APPROVAL_ENV: "TEST_ONLY_APPROVAL",
    ca.TARGET_DB_ID_ENV: DB_ID,
    "REQUIRE_FIREBASE_AUTH": "1",
    "ADMIN_TEST_MODE": "0",
    ca.REPLY_EXCLUSION_ENV: "0",  # 2026-12-10: write-path tests switch the reply knowledge exclusion off
}
RECONCILED = {"reference_configured": True, "status": ca.ENV_RECONCILED}
WRITER_OK = {"configured": True, "reason": None}
WRITER_URL_TEST_ONLY = "postgresql+psycopg://claim_writer:TEST_ONLY_SECRET@127.0.0.1:1/ui2_isolated_test"
GATE_KEYS = (ca.ENVIRONMENT_ENV, ca.OPERATIONAL_APPROVAL_ENV, ca.TARGET_DB_ID_ENV,
             "REQUIRE_FIREBASE_AUTH", "ADMIN_TEST_MODE", "AUTH_TEST_MODE")


def _db(url):
    u = make_url(url)
    bind = SimpleNamespace(url=u, dialect=SimpleNamespace(name=u.get_backend_name()))
    return SimpleNamespace(get_bind=lambda: bind)


NAS_DB = _db("postgresql+psycopg://u:p@analytics-db:5432/analytics")


class WriteTargetGateTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {})
        env.start()
        self.addCleanup(env.stop)
        for k in GATE_KEYS:
            os.environ.pop(k, None)
        ident = patch.object(ca, "database_identity", lambda bind: DB_ID)
        ident.start()
        self.addCleanup(ident.stop)
        writer = patch.object(ca, "writer_status", lambda bind: WRITER_OK)
        writer.start()
        self.addCleanup(writer.stop)

    def target(self, db=NAS_DB, env=RECONCILED, **overrides):
        os.environ.update(OPERATIONAL_OK)
        for k, v in overrides.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return ca.write_target(db, env)

    def test_local_or_unset_environment_never_writes(self):
        for value in (None, "", "LOCAL", "PRODUCTION"):
            t = self.target(**{ca.ENVIRONMENT_ENV: value})
            self.assertEqual((t["allowed"], t["mode"], t["reason"]), (False, None, "ENVIRONMENT_NOT_ISOLATED"), value)

    def test_isolated_mode_needs_an_isolated_database(self):
        t = self.target(**{ca.ENVIRONMENT_ENV: ca.ISOLATED_ENVIRONMENT})
        self.assertEqual((t["allowed"], t["reason"]), (False, "DATABASE_NOT_ISOLATED"))
        t = self.target(_db("postgresql+psycopg://u:p@127.0.0.1:5432/ui2_isolated_test"), **{ca.ENVIRONMENT_ENV: ca.ISOLATED_ENVIRONMENT})
        self.assertEqual((t["allowed"], t["mode"]), (True, ca.ISOLATED_ENVIRONMENT))

    def test_operational_target_needs_every_gate(self):
        t = self.target()
        self.assertEqual((t["allowed"], t["mode"], t["reason"]), (True, ca.OPERATIONAL_ENVIRONMENT, None))
        cases = [
            ({ca.OPERATIONAL_APPROVAL_ENV: None}, RECONCILED, "OPERATIONAL_APPROVAL_MISSING"),
            ({"REQUIRE_FIREBASE_AUTH": "0"}, RECONCILED, "OPERATIONAL_AUTH_NOT_ENFORCED"),
            ({"REQUIRE_FIREBASE_AUTH": None}, RECONCILED, "OPERATIONAL_AUTH_NOT_ENFORCED"),
            ({"ADMIN_TEST_MODE": "1"}, RECONCILED, "OPERATIONAL_AUTH_NOT_ENFORCED"),
            ({"AUTH_TEST_MODE": "1"}, RECONCILED, "OPERATIONAL_AUTH_NOT_ENFORCED"),
            ({ca.TARGET_DB_ID_ENV: None}, RECONCILED, "TARGET_DB_NOT_DECLARED"),
            ({ca.TARGET_DB_ID_ENV: "b" * 64}, RECONCILED, "DATABASE_IDENTITY_MISMATCH"),
            ({}, {"reference_configured": False, "status": "UNRECONCILED"}, "K2_REFERENCE_MISSING"),
            ({}, {"reference_configured": True, "status": "MISMATCH"}, "K2_REFERENCE_MISMATCH"),
            ({}, {"reference_configured": True, "status": "UNRECONCILED"}, "K2_REFERENCE_MISMATCH"),
        ]
        for overrides, env, reason in cases:
            os.environ.pop("AUTH_TEST_MODE", None)
            t = self.target(env=env, **overrides)
            self.assertEqual((t["allowed"], t["mode"], t["reason"]), (False, None, reason), overrides)
        with patch.object(ca, "database_identity", lambda bind: None):
            self.assertEqual(self.target()["reason"], "DATABASE_IDENTITY_UNAVAILABLE")
        self.assertEqual(self.target(_db("sqlite:///x.db"))["reason"], "DATABASE_NOT_POSTGRESQL")

    def test_current_local_runtime_settings_are_refused_even_when_labelled_operational(self):
        t = self.target(REQUIRE_FIREBASE_AUTH="0", ADMIN_TEST_MODE="1")
        self.assertEqual((t["allowed"], t["reason"]), (False, "OPERATIONAL_AUTH_NOT_ENFORCED"))


class DatabaseIdentityTest(unittest.TestCase):
    def test_non_postgresql_and_unreadable_identity_are_none(self):
        self.assertIsNone(ca.database_identity(SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))))

        def boom():
            raise RuntimeError("no connection")
        self.assertIsNone(ca.database_identity(SimpleNamespace(dialect=SimpleNamespace(name="postgresql"), connect=boom)))


class Ui2ApiTest(ClaimApprovalApiBase):
    def storage(self, decision=None, **kw):
        return self.body(U_STORAGE, decision, evidence=[self.expert(["STORAGE"])] if decision in (None, *ca.APPROVING) else (), **kw)

    def test_operational_label_on_a_test_database_is_refused_and_nothing_is_written(self):
        os.environ[ca.ENVIRONMENT_ENV] = ca.OPERATIONAL_ENVIRONMENT
        r = self.post(self.storage())
        self.assertEqual((r.status_code, _code(r)), (409, "CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED"), r.text)
        self.assertEqual(r.json()["detail"]["detail"], "DATABASE_NOT_POSTGRESQL")
        s = self.client.get(f"{URL}/summary", headers=ADMIN).json()["write_target"]
        self.assertEqual((s["allowed"], s["mode"]), (False, None))
        self.assertEqual(self.records(), [])

    def test_operational_write_rechecks_k2_inside_the_write_lock(self):
        granted = {"isolated": False, "allowed": True, "mode": ca.OPERATIONAL_ENVIRONMENT, "reason": None,
                   "environment": ca.OPERATIONAL_ENVIRONMENT, "backend": "postgresql", "writer": ca.WRITER_DEDICATED}
        shared_engine = SessionLocal().get_bind()
        with patch.object(ca, "write_target", lambda db, env=None: granted), \
                patch.object(ca, "writer_engine", lambda: shared_engine):
            r = self.post(self.storage())
        self.assertEqual((r.status_code, _code(r)), (409, "CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED"), r.text)
        self.assertEqual(r.json()["detail"]["detail"], "K2_REFERENCE_MISMATCH")
        self.assertEqual(self.records(), [])

    def test_switch_off_blocks_even_an_isolated_target(self):
        os.environ.pop(ca.WRITE_ENV)
        r = self.post(self.storage())
        self.assertEqual((r.status_code, _code(r)), (409, "claim_approval_write_not_enabled"))
        self.assertEqual(self.records(), [])

    def test_auth_roles_and_reviewer_identity(self):
        p = self.storage()
        for path in ("", "/verify"):
            self.assertEqual(self.client.post(URL + path, json=p).status_code, 401, path)
            self.assertEqual(self.client.post(URL + path, json=p, headers=MARKETING).status_code, 403, path)
        for path in ("/summary", "/history"):
            self.assertEqual(self.client.get(URL + path).status_code, 401, path)
            self.assertEqual(self.client.get(URL + path, headers=MARKETING).status_code, 403, path)
            self.assertEqual(self.client.get(URL + path, headers=ADMIN).status_code, 200, path)
        self.assertEqual(self.records(), [])
        rec = self.ok(p)
        with SessionLocal() as db:
            row = db.query(ca.ReviewReplyKnowledgeClaimApproval).filter_by(approval_id=rec["approval_id"]).one()
            self.assertTrue(row.reviewer_uid or row.reviewer_email)
            self.assertEqual(row.reviewer_role, "ops_admin")

    def test_decision_lifecycle_reload_and_append_only_history(self):
        usage_before = self.client.get("/reviews/reply-knowledge/ai-usage-status", headers=ADMIN).json()
        steps = [(ca.HOLD, {"hold_reason": "RISK_REVIEW_PENDING"}), (None, {}), (ca.REVOKED, {}),
                 (ca.EXCLUDED, {}), (None, {})]
        seen, prev = [], ca.ROOT
        for decision, kw in steps:
            rec = self.ok(self.storage(decision, **kw))
            self.assertEqual(rec["supersedes_record_id"], prev)
            self.assertEqual(self.state(U_STORAGE), rec["decision"])
            records = self.records()
            for old in seen:
                self.assertIn(old, records)
            seen, prev = records, rec["approval_id"]
        self.assertEqual([r["decision"] for r in seen], [ca.HOLD, ca.APPROVED, ca.REVOKED, ca.EXCLUDED, ca.APPROVED])
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        limited = self.ok(self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])]))
        self.assertEqual(limited["decision"], ca.APPROVED_WITH_LIMIT)
        self.assertEqual(self.state(U_RATIO_5_5), ca.APPROVED_WITH_LIMIT)
        usage_after = self.client.get("/reviews/reply-knowledge/ai-usage-status", headers=ADMIN).json()
        stamp = {k for k, v in usage_before.items() if isinstance(v, str) and v[:4].isdigit() and "T" in v}
        self.assertEqual({k: v for k, v in usage_after.items() if k not in stamp},
                         {k: v for k, v in usage_before.items() if k not in stamp})

    def test_duplicate_request_and_stale_screen(self):
        p = self.storage(request_id="ui2_dup")
        first = self.ok(p)
        again = self.post(p)
        self.assertEqual((again.status_code, again.json()["duplicate"], again.json()["claim_approval"]["approval_id"]),
                         (200, True, first["approval_id"]))
        self.refused(dict(p, note="TEST_ONLY 다른 내용"), 409, "CLAIM_APPROVAL_REQUEST_ID_REUSED")
        self.refused(self.storage(ca.HOLD, hold_reason="RISK_REVIEW_PENDING", supersedes=ca.ROOT), 409, "CLAIM_APPROVAL_STALE_VIEW")
        self.assertEqual(len(self.records()), 1)

    def test_changed_unit_needs_a_new_review(self):
        rec = self.ok(self.storage())
        old_screen = self.storage(ca.HOLD, hold_reason="RISK_REVIEW_PENDING")
        changed = copy.deepcopy(self.reg)
        changed["units"][U_STORAGE]["unit_sha256"] = "0" * 64
        with patch.object(ca, "load_unit_registry", lambda path=None: changed):
            h = {r["approval_id"]: r["derived"]["state"] for r in self.client.get(f"{URL}/history", headers=ADMIN).json()["records"]}
            self.assertEqual(h[rec["approval_id"]], ca.STALE_UNIT)
            self.refused(old_screen, 409, "APPROVAL_UNIT_CHANGED")
            self.reg = changed
            again = self.ok(self.storage())
        self.assertEqual(again["supersedes_record_id"], rec["approval_id"])


class BundleGuardTest(ClaimApprovalApiBase):
    def mixed(self, change):
        changed = copy.deepcopy(self.reg)
        unit = changed["units"][U_RATIO_5_5]
        unit["members"] = [unit["members"][0], dict(unit["members"][1], **change), *unit["members"][2:]]
        p = patch.object(ca, "load_unit_registry", lambda path=None: changed)
        p.start()
        self.addCleanup(p.stop)
        self.reg = changed
        return unit

    def test_members_that_differ_are_refused_by_the_server_and_claims_stay_open(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        ev = [self.official("html:ratio:red_brown", ["RATIO"])]
        self.assertGreater(len(self.reg["units"][U_RATIO_5_5]["members"]), 1)
        unit = self.mixed({"condition": {"status": "RESTORED"}})
        p = self.body(U_RATIO_5_5, evidence=ev)
        v = self.client.post(f"{URL}/verify", json=p, headers=ADMIN).json()
        self.assertEqual((v["ok"], v["code"]), (False, "BUNDLE_MEMBERS_DIFFER"), v)
        r = self.refused(p, 409, "BUNDLE_MEMBERS_DIFFER")
        detail = r.json()["detail"]["detail"]
        self.assertIn("CONDITION", detail["differences"])
        self.assertTrue(detail["claim_target_allowed"])
        self.assertEqual(self.records(), [])
        rec = self.ok(self.body(U_RATIO_5_5, evidence=ev, claim_ref=ca._member_ref(unit["members"][0])))
        self.assertEqual(rec["target_kind"], ca.TARGET_CLAIM)

    def test_a_claim_level_hold_blocks_the_unit_approval_on_the_server(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        unit = self.reg["units"][U_RATIO_5_5]
        self.ok(self.body(U_RATIO_5_5, ca.HOLD, claim_ref=ca._member_ref(unit["members"][0]), hold_reason="RISK_REVIEW_PENDING"))
        r = self.refused(self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])]), 409,
                         "CLAIM_DECISION_DIFFERS")
        self.assertEqual(r.json()["detail"]["detail"]["claim_level_records"], 1)
        self.assertEqual(len(self.records()), 1)

    def test_hold_and_exclusion_of_a_mixed_bundle_stay_allowed(self):
        self.mixed({"condition": {"status": "RESTORED"}})
        self.ok(self.body(U_RATIO_5_5, ca.HOLD, hold_reason="OWNER_DECISION_REQUIRED"))
        self.assertEqual(self.state(U_RATIO_5_5), ca.HOLD)

    def test_no_registry_unit_with_differing_members_passes_a_bulk_approval(self):
        admin = ca.admin_claims_index()
        mixed = sorted(k for k, u in self.reg["units"].items()
                       if len(u["members"]) > 1 and sr.member_differences(u, admin, None))
        self.assertTrue(mixed)
        codes = {}
        for k in mixed:
            unit = self.reg["units"][k]
            p = self.body(k, evidence=[self.expert(unit["aspects"])])
            v = self.client.post(f"{URL}/verify", json=p, headers=ADMIN).json()
            self.assertFalse(v.get("ok"), k)
            codes[v.get("code")] = codes.get(v.get("code"), 0) + 1
        self.assertEqual(self.records(), [])
        self.assertEqual(sum(codes.values()), len(mixed))
        print(json.dumps({"mixed_units": len(mixed), "refusal_codes": codes}))


class WriterConnectionGateTest(unittest.TestCase):
    """The dedicated writer role: least privilege, same database, no fallback to the shared API connection."""

    def setUp(self):
        env = patch.dict(os.environ, {})
        env.start()
        self.addCleanup(env.stop)
        for k in (*GATE_KEYS, ca.WRITER_DB_URL_ENV):
            os.environ.pop(k, None)

    def probe(self, **overrides):
        p = {"superuser": False, "bypass_rls": False, "owner": False, "select": True, "insert": True, "update": False,
             "delete": False, "truncate": False, "trigger": False, "references": False,
             "system_identifier": "1", "database": "analytics"}
        return p | overrides

    def status(self, probe, main_id=None):
        os.environ[ca.WRITER_DB_URL_ENV] = WRITER_URL_TEST_ONLY
        main_id = main_id or ca._sha("1:analytics")
        with patch.object(ca, "writer_probe", lambda engine: probe), \
                patch.object(ca, "database_identity", lambda bind: main_id):
            return ca.writer_status(NAS_DB)["reason"]

    def test_unset_or_non_postgresql_writer_is_refused(self):
        self.assertEqual(ca.writer_status(NAS_DB)["reason"], "CLAIM_WRITER_DB_NOT_CONFIGURED")
        os.environ[ca.WRITER_DB_URL_ENV] = "sqlite:///writer.db"
        self.assertEqual(ca.writer_status(NAS_DB)["reason"], "CLAIM_WRITER_DB_NOT_POSTGRESQL")

    def test_writer_must_be_a_least_privilege_role_on_the_same_database(self):
        self.assertIsNone(self.status(self.probe()))
        cases = [
            (None, "CLAIM_WRITER_DB_UNAVAILABLE"),
            ({}, "CLAIM_WRITER_STORE_NOT_VISIBLE"),
            (self.probe(superuser=True), "CLAIM_WRITER_IS_SUPERUSER"),
            (self.probe(bypass_rls=True), "CLAIM_WRITER_IS_SUPERUSER"),
            (self.probe(owner=True), "CLAIM_WRITER_PRIVILEGE_TOO_BROAD"),
            (self.probe(update=True), "CLAIM_WRITER_PRIVILEGE_TOO_BROAD"),
            (self.probe(delete=True), "CLAIM_WRITER_PRIVILEGE_TOO_BROAD"),
            (self.probe(truncate=True), "CLAIM_WRITER_PRIVILEGE_TOO_BROAD"),
            (self.probe(trigger=True), "CLAIM_WRITER_PRIVILEGE_TOO_BROAD"),
            (self.probe(insert=False), "CLAIM_WRITER_PRIVILEGE_MISSING"),
            (self.probe(select=False), "CLAIM_WRITER_PRIVILEGE_MISSING"),
            (self.probe(database="other"), "CLAIM_WRITER_DB_MISMATCH"),
        ]
        for probe, reason in cases:
            self.assertEqual(self.status(probe), reason, probe)

    def test_operational_target_refuses_every_writer_failure(self):
        os.environ.update(OPERATIONAL_OK)
        with patch.object(ca, "database_identity", lambda bind: DB_ID):
            for reason in ("CLAIM_WRITER_DB_NOT_CONFIGURED", "CLAIM_WRITER_DB_UNAVAILABLE", "CLAIM_WRITER_IS_SUPERUSER",
                           "CLAIM_WRITER_PRIVILEGE_TOO_BROAD", "CLAIM_WRITER_DB_MISMATCH"):
                with patch.object(ca, "writer_status", lambda bind, r=reason: {"configured": True, "reason": r}):
                    t = ca.write_target(NAS_DB, RECONCILED)
                self.assertEqual((t["allowed"], t["mode"], t["writer"], t["reason"]), (False, None, None, reason))
            with patch.object(ca, "writer_status", lambda bind: WRITER_OK):
                t = ca.write_target(NAS_DB, RECONCILED)
        self.assertEqual((t["allowed"], t["mode"], t["writer"], t["reason"]),
                         (True, ca.OPERATIONAL_ENVIRONMENT, ca.WRITER_DEDICATED, None))

    def test_isolated_target_with_a_writer_needs_an_isolated_writer_database(self):
        os.environ[ca.ENVIRONMENT_ENV] = ca.ISOLATED_ENVIRONMENT
        iso = _db("postgresql+psycopg://u:p@127.0.0.1:5432/ui2_isolated_test")
        self.assertEqual(ca.write_target(iso)["writer"], ca.WRITER_SHARED)
        os.environ[ca.WRITER_DB_URL_ENV] = "postgresql+psycopg://w:TEST_ONLY_SECRET@127.0.0.1:1/analytics"
        with patch.object(ca, "writer_status", lambda bind: WRITER_OK):
            t = ca.write_target(iso)
        self.assertEqual((t["allowed"], t["reason"]), (False, "CLAIM_WRITER_DB_NOT_ISOLATED"))


class WriterNoFallbackApiTest(ClaimApprovalApiBase):
    GRANTED = {"isolated": False, "allowed": True, "mode": ca.OPERATIONAL_ENVIRONMENT, "reason": None,
               "environment": ca.OPERATIONAL_ENVIRONMENT, "backend": "postgresql"}

    def storage(self):
        return self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])])

    def test_operational_target_without_the_dedicated_writer_never_uses_the_shared_connection(self):
        with patch.object(ca, "write_target", lambda db, env=None: self.GRANTED | {"writer": None}):
            r = self.post(self.storage())
        self.assertEqual((r.status_code, _code(r)), (409, "CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED"), r.text)
        self.assertEqual(r.json()["detail"]["detail"], "CLAIM_WRITER_DB_NOT_CONFIGURED")
        self.assertEqual(self.records(), [])

    def test_unreachable_writer_fails_the_save_without_fallback_or_credential_leak(self):
        from sqlalchemy import create_engine
        dead = create_engine(WRITER_URL_TEST_ONLY, pool_pre_ping=True, connect_args={"connect_timeout": 2})
        self.addCleanup(dead.dispose)
        with patch.object(ca, "write_target", lambda db, env=None: self.GRANTED | {"writer": ca.WRITER_DEDICATED}), \
                patch.object(ca, "writer_engine", lambda: dead):
            r = self.post(self.storage())
        self.assertEqual((r.status_code, r.json()["detail"]), (503, "CLAIM_WRITER_DB_UNAVAILABLE"), r.text)
        self.assertNotIn("TEST_ONLY_SECRET", r.text)
        self.assertNotIn("claim_writer", r.text)
        self.assertEqual(self.records(), [])


class MigrationGateTest(ClaimApprovalApiBase):
    def run_migration(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = claim_approval_migration.main(list(args))
        return code, json.loads(out.getvalue().strip().splitlines()[-1])

    def test_non_isolated_apply_needs_approval_operational_environment_and_identity(self):
        from db import engine
        scheme = engine.url.get_backend_name()
        os.environ.pop(ca.ENVIRONMENT_ENV)
        code, out = self.run_migration("--expect-url-scheme", scheme, "--apply")
        self.assertEqual((code, out["reason"]), (3, "operational_migration_not_approved"))
        os.environ[claim_approval_migration.APPROVAL_ENV] = "TEST_ONLY"
        code, out = self.run_migration("--expect-url-scheme", scheme, "--apply")
        self.assertEqual((code, out["reason"]), (3, "environment_not_operational"))
        os.environ[ca.ENVIRONMENT_ENV] = ca.OPERATIONAL_ENVIRONMENT
        os.environ[ca.TARGET_DB_ID_ENV] = DB_ID
        code, out = self.run_migration("--expect-url-scheme", scheme, "--apply")
        self.assertEqual((code, out["reason"]), (3, "database_identity_mismatch"))
        code, out = self.run_migration("--expect-url-scheme", scheme)
        self.assertEqual((code, out["mode"], out["operational_identity_matches"]), (0, "dry_run", False))


if __name__ == "__main__":
    unittest.main()
