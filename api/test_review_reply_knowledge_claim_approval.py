"""Phase 2B claim approval: contract v1.2 tests (T1-T10, S1-S8, A1-A7) + isolation/guard checks.

Real unit/claim IDs from approval_unit_registry_v1 (N0 nas_20261021_28a17869eb5e + claim_decomposition_v1) and
contract_test_fixtures_v1_1. K1/K2 rows are TEST_ONLY fixtures in the in-memory test DB. No model call, no network.
"""
import copy
import hashlib
import inspect
import json
import os
import re
import unittest
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

import claim_approval_migration
import main
import review_reply_generation_v3 as V
import review_reply_knowledge_api as rk
import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_claim_risk as risk
import review_reply_knowledge_policy as policy
from db import (
    ReviewReplyKnowledgePolicyDecision,
    ReviewReplyKnowledgeSourceApplicability,
    ReviewReplyKnowledgeValidation,
    SessionLocal,
    engine,
    init_db,
    migrate_k1_policy_decision,
)
from review_reply_knowledge_unit_facts import load_official_source_registry

ADMIN = {"Authorization": "Bearer test-ops_admin"}
MARKETING = {"Authorization": "Bearer test-marketing"}
URL = "/reviews/reply-knowledge/claim-approvals"
UNITS = "/reviews/reply-knowledge/approval-units"
NOTE = "TEST_ONLY 검토 기록"
RED, BROWN, HAIRPACK = "P_HENNA_RED", "P_HENNA_BROWN", "FAM_HERB_HAIRPACK"
L_RED, L_BROWN, L_PACK = "레드 헤나", "브라운 헤나", "헤어팩"
EXPERT_REVIEW = {"basis": True, "consistency": True, "conflict": True, "safety": True}

U_RATIO_2_8 = "au1:06c60c61cac6d69c63496de9"
U_COLOR_2_8 = "au1:f1906c2c2afda844ea8ef077"
U_RATIO_5_5 = "au1:e9afc73a3f772ea642088505"
U_RATIO_3_7 = "au1:fa0ca0ff05bb2d0c3c6b4d20"
U_BROWN_PALE = "au1:fa1a2f2eb13ed7ed8f3d21d1"
U_D12_INTERVAL = "au1:3a6953284a76da5eaf5e1576"
U_D12_NEXTDAY_REQUIRED = "au1:465e43b4a6d04638abcb7c9d"
U_CURRENT_COLOR = "au1:a021084fa0fe886f75fa2186"
U_CURRENT_COLOR_UNRESOLVED = "au1:5788a7c989dfe945f6d42529"
U_RATIO_1_4_SPLIT = "au1:d8fc3332121bbbf1caec2a44"
U_STORAGE = "au1:00d997500d917c0a182b262b"
U_CAUTION_48H = "au1:65ad3e956ecd458c429b6899"
U_PACK_1H = "au1:016cb3261ab7da194e00128e"
U_PROCEDURE_NOT_IN_GUIDE = "au1:26a89954d8aa867f5af12e5e"
U_EFFICACY = "au1:2e43842846774e2ba7c9b3da"
U_STOP_NARROWED = "au1:ee0558ac5096b8b0fc766280"
U_TRACE_INCOMPLETE = "au1:61ee106138574b9941c98eb7"
T1_GROUPS = ("sg:073270d63bda8d23", "sg:bdcaf0b8c2233d6d", "sg:cffabec88fc5569b", "sg:9a202c324b82c616", "sg:3df98333a83b39c3")
T2_GROUP = "sg:fbcf1dc32a0fd4cd"
T7_GROUP = "sg:68fd6222d716dfee"
T7_EMPTY_GROUPS = ("sg:0003f030d6067f3f", "sg:04f004645066869d", "sg:0757eade285437f3")
T3_REPLY = "rrk:naver_review:4875000316"
CK_RATIO_2_8 = "rcl:a7dab161a60bb8c603d29784d518133b"
CK_COLOR_2_8 = "rcl:7ae3dd12b3857059808bf47086b0a048"


def _code(resp):
    d = resp.json().get("detail")
    return d.get("code") if isinstance(d, dict) else d


class RegistryTest(unittest.TestCase):
    """Registry built offline from N0 + admin decomposition (IDs, hashes, spans and codes only)."""

    @classmethod
    def setUpClass(cls):
        cls.reg = ca.load_unit_registry()
        cls.raw = (ca.SOURCES_DIR / ca.REGISTRY_FILE).read_text(encoding="utf-8")

    def test_registry_links_every_n0_claim_group_and_admin_claim(self):
        c = self.reg["counts"]
        self.assertTrue(self.reg["available"])
        self.assertEqual((c["n0_claims"], c["n0_groups"], c["trace_incomplete_groups"]), (19197, 5800, 74))
        self.assertEqual(c["n0_grouped_claims_present"] + c["n0_ungrouped_claims"], 19197)
        self.assertEqual((c["decomp_claims"], c["decomp_claims_in_units"]), (898, 898))
        self.assertEqual(c["units"], len(self.reg["units"]))
        self.assertEqual(c["member_rows"], sum(len(u["members"]) for u in self.reg["units"].values()))
        self.assertEqual(self.reg["n0_snapshot"], "nas_20261021_28a17869eb5e")
        for u in self.reg["units"].values():
            self.assertRegex(u["unit_key"], r"^au1:[0-9a-f]{24}$")
            if u["n0_group_kind"] not in ("ADMIN_SUBCLAIM", "DECOMP_ONLY"):
                self.assertIn(u["unit_key"], self.reg["by_group"][u["n0_group_id"]])

    def test_registry_has_no_customer_text(self):
        body = json.loads(self.raw)
        self.assertFalse(body["contains_original_text"])
        labels = set(ca.GUIDE_LABEL.values())
        hangul = set(re.findall(r'"([^"]*[가-힣][^"]*)"', self.raw))
        self.assertLessEqual(hangul, labels)

    def test_T1_mixed_products_split_into_units_under_one_group(self):
        for gid in T1_GROUPS:
            units = [self.reg["units"][k] for k in self.reg["by_group"][gid]]
            self.assertGreaterEqual(len(units), 2, gid)
            self.assertEqual(len({tuple(u["products"]) for u in units}), len(units), gid)
            self.assertEqual({u["n0_group_id"] for u in units}, {gid})

    def test_T2_conditions_split_and_unknown_is_not_unconditional(self):
        units = [self.reg["units"][k] for k in self.reg["by_group"][T2_GROUP]]
        self.assertGreater(len({u["condition_key"] for u in units}), 1)
        by_status = {}
        for u in self.reg["units"].values():
            by_status.setdefault(u["condition_status"], []).append(u)
        self.assertEqual(set(by_status), {"NOT_STATED", "STATED", "RESTORED", "CONTEXT_AMBIGUOUS", "INCONSISTENT"})
        for status in ("CONTEXT_AMBIGUOUS", "INCONSISTENT"):
            for u in by_status[status]:
                hold = [x["code"] for x in risk.assess(u)["categories"] if x["level"] == risk.LEVEL_HOLD_ONLY]
                self.assertIn("CONDITION_UNRESOLVED", hold, u["unit_key"])
        for u in by_status["NOT_STATED"]:
            codes = risk.review_required_codes(risk.assess(u))
            self.assertEqual("CONDITION_NOT_STATED" in codes, u["claim_type"] not in risk.CONDITION_NOT_REQUIRED_TYPES, u["unit_key"])
        for u in by_status["RESTORED"]:
            self.assertIn("CONDITION_RESTORED", risk.review_required_codes(risk.assess(u)))
            for r in u["condition_restorations"]:
                self.assertIn(r["source"], ("ADMIN_DECOMPOSITION", "N0_PREVIOUS_CLAIM"))
                self.assertRegex(r["condition_ref"], r"^(adm|txt):[0-9a-f]{12}$")

    def test_risk_is_per_aspect_and_absence_from_guide_is_not_risk(self):
        r = risk.assess(self.reg["units"][U_RATIO_2_8])
        # Owner 2026-12-09 (OWNER_DECISION_COLOR_MIXING_20261209.md): mixing ratios and colors are samples; the ratio-with-color
        # sentence is read by the admin (SAMPLE_MIX_COLOR) instead of being auto-blocked
        self.assertEqual(risk.blocked_aspects(r, risk.LEVEL_AUTO_BLOCK), set())
        self.assertIn("SAMPLE_MIX_COLOR", risk.review_required_codes(r))
        info = [x for x in r["categories"] if x["code"] == "NUMERIC_NOT_IN_GUIDE"]
        self.assertTrue(all(x["level"] == risk.LEVEL_INFO for x in info))
        plain = risk.assess(self.reg["units"][U_STORAGE])
        self.assertEqual(plain["overall"], risk.LEVEL_NOT_DETECTED)
        self.assertTrue(plain["not_detected_is_not_safe"])
        self.assertEqual(risk.assess(self.reg["units"][U_STOP_NARROWED])["overall"], risk.LEVEL_AUTO_BLOCK)


class ClaimApprovalApiBase(unittest.TestCase):
    # Owner 2026-12-10 excluded review / Q&A reply knowledge from approval; these tests exercise the write path itself,
    # so they switch the exclusion off explicitly (archived: ENV = {ca.WRITE_ENV: "1", "AUTH_TEST_MODE": "1"}).
    ENV = {ca.WRITE_ENV: "1", "AUTH_TEST_MODE": "1", ca.REPLY_EXCLUSION_ENV: "0"}

    def setUp(self):
        init_db()
        migrate_k1_policy_decision()
        ca.migrate_claim_approval(engine)
        with SessionLocal() as db:
            for model in (ca.ReviewReplyKnowledgeClaimApproval, ReviewReplyKnowledgePolicyDecision,
                          ReviewReplyKnowledgeSourceApplicability, ReviewReplyKnowledgeValidation):
                db.query(model).delete(synchronize_session=False)
            db.commit()
        for target, value in ((rk, "_product_info_rows"),):
            p = patch.object(target, value, lambda db: [])
            p.start()
            self.addCleanup(p.stop)
        self.hashes = {}
        p = patch.object(ca, "current_reply_hashes", lambda db: dict(self.hashes))
        p.start()
        self.addCleanup(p.stop)
        env = patch.dict(os.environ, self.ENV)
        env.start()
        self.addCleanup(env.stop)
        for k in (ca.K2_REFERENCE_ENV, ca.ENVIRONMENT_ENV):
            os.environ.pop(k, None)
        os.environ[ca.ENVIRONMENT_ENV] = ca.ISOLATED_ENVIRONMENT
        rk._CACHE.update({"key": None, "corpus": None})
        self.client = TestClient(main.app)
        self.reg = ca.load_unit_registry()
        self.facts = load_official_source_registry(product_info_rows=[])
        self._t = datetime(2026, 10, 1, tzinfo=timezone.utc)

    # ---------------------------------------------------------------- fixtures
    def _tick(self):
        self._t += timedelta(seconds=1)
        return self._t

    def k2(self, entry_key, labels, decision="APPROVED"):
        s, e = ca._find_entry_any(self.facts, entry_key)
        with SessionLocal() as db:
            prev = (db.query(ReviewReplyKnowledgeSourceApplicability)
                    .filter(ReviewReplyKnowledgeSourceApplicability.entry_key == entry_key)
                    .order_by(ReviewReplyKnowledgeSourceApplicability.created_at.desc()).first())
            rid = "k2t_" + uuid.uuid4().hex[:12]
            db.add(ReviewReplyKnowledgeSourceApplicability(
                applicability_id=rid, request_id=rid, request_payload_sha256="0" * 64,
                supersedes_record_id=prev.applicability_id if prev else "ROOT", source_id=s["source_id"],
                source_sha256=s.get("sha256"), entry_key=entry_key, entry_kind=e["kind"],
                entry_content_sha256=e["entry_sha256"], original_text="TEST_ONLY", decision=decision,
                products_json=json.dumps(labels, ensure_ascii=False), condition=None, note="TEST_ONLY",
                reviewer_role="TEST_ONLY", created_at=self._tick()))
            db.commit()
        return rid

    def k1_d12(self, supersedes="ROOT", decision_id=None):
        d = policy.load_prepared_decisions()["by_question"]["D12"]
        did = decision_id or "pdt_" + uuid.uuid4().hex[:12]
        with SessionLocal() as db:
            db.add(ReviewReplyKnowledgePolicyDecision(
                decision_id=did, request_id=did, request_payload_sha256="0" * 64, supersedes_record_id=supersedes,
                question_id="D12", question_version=str(d.get("question_version") or "TEST"),
                question_sha256=d["question_sha256"], decision=d["decision"], decision_text=d["decision_text"],
                products_json=json.dumps(d["products"]), issue_ids_json=json.dumps(d["issue_ids"]),
                condition_key=d["condition_key"], exceptions_json=json.dumps(d["exception_knowledge_ids"]),
                evidence_json="[]", linked_refs_json="{}", note="TEST_ONLY", reviewer_role="TEST_ONLY",
                created_at=self._tick()))
            db.commit()
        return did

    def official(self, entry_key, aspects):
        s, _e = ca._find_entry_any(self.facts, entry_key)
        return {"type": ca.EV_OFFICIAL, "source_id": s["source_id"], "entry_key": entry_key, "aspects": list(aspects)}

    @staticmethod
    def owner(question_id, decision_id, aspects):
        return {"type": ca.EV_OWNER, "question_id": question_id, "decision_id": decision_id, "aspects": list(aspects)}

    @staticmethod
    def expert(aspects):
        return {"type": ca.EV_EXPERT, "aspects": list(aspects)}

    # ---------------------------------------------------------------- request helpers
    def digest(self):
        with SessionLocal() as db:
            return ca.k2_digest(db)["sha256"]

    def records(self):
        with SessionLocal() as db:
            return ca.load_records(db)

    def latest(self, skey):
        rec = ca.latest_by_scope(self.records()).get(skey)
        return rec["approval_id"] if rec else "ROOT"

    def body(self, unit_key, decision=None, *, approved=None, held=(), excluded=(), evidence=(),
             products=None, claim_ref=None, modality=None, role=None, hold_reason=None,
             expert_review=None, risk_review=True, request_id=None, supersedes=None, condition_key=None,
             expression=None, exclusion_reason=None):
        unit = self.reg["units"][unit_key]
        if modality is None:
            modality = unit["detected_modality"] if unit["detected_modality"] != "UNSPECIFIED" else "OPTION"
        member = ca._find_member(unit, claim_ref) if claim_ref else None
        detected_role = (member["assertion_role"] if member else unit["detected_assertion_role"]) or "UNSPECIFIED"
        if role is None:
            role = detected_role if detected_role != "UNSPECIFIED" else "COMPANY_GUIDANCE"
        products = list(products if products is not None else unit["products"])
        held, excluded = list(held), list(excluded)
        color_cond = ca.QUALIFIER_COLOR_CONDITION in ((member or unit).get("scope_qualifiers") or [])
        if decision is None:
            limited = "UNSPECIFIED" in (unit["detected_modality"], detected_role) or detected_role == ca.ROLE_ECHO
            color_limited = color_cond and "RESULT_COLOR" not in [a for a in unit["aspects"] if a not in held and a not in excluded]
            decision = ca.APPROVED_WITH_LIMIT if (held or excluded or limited or color_limited) else ca.APPROVED
        if decision in ca.APPROVING:
            if approved is None:
                approved = [a for a in unit["aspects"] if a not in held and a not in excluded]
        else:
            approved = list(approved or [])
            if not held and not excluded:
                held = list(unit["aspects"])
        cond = unit["condition_key"] if condition_key is None else condition_key
        skey = ca.scope_key(unit_key, products, cond, ca._member_ref(member) if member else None)
        p = {
            "request_id": request_id or "cat_" + uuid.uuid4().hex, "approval_unit_key": unit_key,
            "target_kind": ca.TARGET_CLAIM if claim_ref else ca.TARGET_UNIT, "claim_ref": claim_ref,
            "decision": decision, "note": NOTE, "approved_aspects": approved, "held_aspects": held,
            "excluded_aspects": excluded, "products": products, "condition_key": cond,
            "supersedes_record_id": self.latest(skey) if supersedes is None else supersedes,
            "seen": {"unit_sha256": unit["unit_sha256"], "k2_records_digest_sha256": self.digest()},
        }
        if decision in ca.APPROVING:
            if expression is None:
                partial = bool(held or excluded) or (color_cond and "RESULT_COLOR" not in approved)
                expression = ca.EXPRESSION_REVISED if partial else ca.EXPRESSION_ORIGINAL
            p.update(expression_source=expression, expression_scope={"modality": modality, "assertion_role": role},
                     evidence=list(evidence))
            if expression == ca.EXPRESSION_REVISED:
                p.update(approved_statement="TEST 표준 문장", revision_reason="TEST 결과 조건 제외")
            if any(e["type"] == ca.EV_EXPERT for e in evidence):
                p["expert_review"] = dict(EXPERT_REVIEW if expert_review is None else expert_review)
            if risk_review:
                p["risk_review"] = {c: {i: True for i in risk.REVIEW_CHECKLISTS.get(c, risk.DEFAULT_CHECKLIST)}
                                    for c in risk.review_required_codes(risk.assess(unit, member=member))}
        if decision == ca.EXCLUDED:
            p["exclusion_reason"] = exclusion_reason or "OUTSIDE_SCOPE"
        if hold_reason:
            p["hold_reason"] = hold_reason
        return p

    def post(self, payload, headers=ADMIN):
        return self.client.post(URL, json=payload, headers=headers)

    def ok(self, payload):
        r = self.post(payload)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["claim_approval"]

    def refused(self, payload, status, code):
        r = self.post(payload)
        self.assertEqual(r.status_code, status, r.text)
        self.assertEqual(_code(r), code, r.text)
        return r

    def detail(self, unit_key, headers=ADMIN):
        r = self.client.get(f"{UNITS}/{unit_key}", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def state(self, unit_key):
        return self.detail(unit_key)["state"]["approval_state"]

    def k2_rows_sha(self):
        with SessionLocal() as db:
            rows = db.query(ReviewReplyKnowledgeSourceApplicability).all()
            return len(rows), V.knowledge_records_digest(rows, V.KNOWLEDGE_GATE_APPLICABILITY_FIELDS)["sha256"]

    def k1_rows_sha(self):
        with SessionLocal() as db:
            rows = db.query(ReviewReplyKnowledgePolicyDecision).all()
            return len(rows), V.knowledge_records_digest(rows, V.KNOWLEDGE_GATE_POLICY_FIELDS)["sha256"]

    def approve_ratio_2_8(self, claim_ref=CK_RATIO_2_8):
        self.k2("html:ratio:natural_brown", [L_RED, L_BROWN])
        return self.ok(self.body(U_RATIO_2_8, held=["RESULT_COLOR"], claim_ref=claim_ref,
                                 evidence=[self.official("html:ratio:natural_brown", ["RATIO"])]))

    def d12_clean_member(self, unit_key=U_D12_INTERVAL):
        excepted = set(policy.load_prepared_decisions()["by_question"]["D12"]["exception_knowledge_ids"])
        for m in self.reg["units"][unit_key]["members"]:
            flags = m.get("context_flags") or []
            if m["knowledge_id"] not in excepted and not any(
                    f.startswith("D12_EXCEPTION_") and not f.startswith("D12_EXCEPTION_CTX_") for f in flags):
                return ca._member_ref(m)
        self.fail("no D12 member outside the K1 exceptions")


class ContractCoreTest(ClaimApprovalApiBase):
    def test_T1_other_product_unit_stays_undecided(self):
        keys = self.reg["by_group"][T1_GROUPS[0]]
        self.ok(self.body(keys[0], ca.HOLD, hold_reason="PRODUCT_UNRESOLVED"))
        self.assertEqual(self.state(keys[0]), ca.HOLD)
        for k in keys[1:]:
            self.assertEqual(self.state(k), "UNDECIDED")

    def test_T2_condition_scope_is_not_propagated(self):
        units = [self.reg["units"][k] for k in self.reg["by_group"][T2_GROUP]]
        a = next(u for u in units if u["condition_key"] == "NONE_STATED")
        others = [u for u in units if u["condition_key"] != a["condition_key"]]
        self.refused(self.body(a["unit_key"], ca.HOLD, hold_reason="CONDITION_UNRESOLVED",
                               condition_key=others[0]["condition_key"]), 409, "CONDITION_SCOPE_MISMATCH")
        self.ok(self.body(a["unit_key"], ca.HOLD, hold_reason="OWNER_DECISION_REQUIRED"))
        for u in others:
            self.assertEqual(self.state(u["unit_key"]), "UNDECIDED")

    def test_T3_partial_approval_leaves_other_claims_of_the_reply_unchanged(self):
        rec = self.approve_ratio_2_8()
        self.assertEqual((rec["approved_aspects"], rec["held_aspects"]), (["RATIO"], ["RESULT_COLOR"]))
        r = self.client.get(f"/reviews/reply-knowledge/items/{T3_REPLY}/claim-approvals", headers=ADMIN).json()
        states = [c["effective_state"] for c in r["claims"]]
        self.assertGreater(len(states), 10)
        self.assertEqual(states.count(ca.APPROVED_WITH_LIMIT), 1)
        self.assertEqual(states.count("UNDECIDED"), len(states) - 1)
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.state(U_COLOR_2_8), "UNDECIDED")

    def test_T4_unapproved_color_never_becomes_a_ratio_approval(self):
        self.k2("html:ratio:natural_brown", [L_RED, L_BROWN])
        ev = [self.official("html:ratio:natural_brown", ["RATIO"])]
        self.refused(self.body(U_RATIO_2_8, approved=["RATIO", "RESULT_COLOR"], held=["RESULT_COLOR"], evidence=ev), 400,
                     "ASPECT_SCOPE_OVERLAP")
        # Owner 2026-12-09 (OWNER_DECISION_COLOR_MIXING_20261209.md): mixing ratios and colors are samples: D06 no longer narrows the
        # scope; an expert basis for the color still needs a verified reply author
        self.refused(self.body(U_RATIO_2_8, approved=["RATIO", "RESULT_COLOR"],
                               evidence=ev + [self.expert(["RESULT_COLOR"])]), 409, "EXPERT_PRACTICE_AUTHOR_UNVERIFIED")
        rec = self.ok(self.body(U_RATIO_2_8, held=["RESULT_COLOR"], evidence=ev))
        self.assertEqual(rec["held_aspects"], ["RESULT_COLOR"])
        self.assertEqual(self.state(U_COLOR_2_8), "UNDECIDED")

    def test_T5_d12_option_is_not_turned_into_required(self):
        did = self.k1_d12()
        before = self.k1_rows_sha()
        ev = [self.owner("D12", did, ["INTERVAL"])]
        # the bulk unit links the hair-pack reply: the reply product scope is checked before any value
        self.refused(self.body(U_D12_INTERVAL, evidence=ev), 409, "CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE")
        ref = self.d12_clean_member()
        self.refused(self.body(U_D12_INTERVAL, claim_ref=ref, evidence=ev, modality="REQUIRED"), 409, "EXPRESSION_SCOPE_MISMATCH")
        rec = self.ok(self.body(U_D12_INTERVAL, claim_ref=ref, evidence=ev, modality="OPTION"))
        self.assertEqual((rec["approved_modalities"], rec["linked_policy_question_id"]), (["OPTION"], "D12"))
        req = self.reg["units"][U_D12_NEXTDAY_REQUIRED]
        self.assertEqual(req["detected_modality"], "REQUIRED")
        self.refused(self.body(U_D12_NEXTDAY_REQUIRED, evidence=ev, modality="REQUIRED"), 409, "CLAIM_APPROVAL_CONFLICTS_POLICY")
        self.refused(self.body(U_D12_NEXTDAY_REQUIRED, evidence=ev, modality="OPTION"), 409, "EXPRESSION_SCOPE_MISMATCH")
        self.assertEqual(self.state(U_D12_NEXTDAY_REQUIRED), "UNDECIDED")
        self.assertEqual(self.k1_rows_sha(), before)

    def test_T6_confirmed_conflict_blocks_only_same_condition_modality_role(self):
        a, b = self.reg["units"][U_RATIO_1_4_SPLIT], self.reg["units"][U_RATIO_5_5]
        self.assertEqual(a["conflict_topic_key"], b["conflict_topic_key"])
        self.k2("html:ratio:natural_brown", [L_RED, L_BROWN])
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        self.ok(self.body(U_RATIO_1_4_SPLIT, evidence=[self.official("html:ratio:natural_brown", ["RATIO"])]))
        ev = [self.official("html:ratio:red_brown", ["RATIO"])]
        r = self.refused(self.body(U_RATIO_5_5, evidence=ev), 409, "CLAIM_APPROVAL_CONFLICTING_VARIANT")
        self.assertEqual(r.json()["detail"]["detail"]["aspect"], "RATIO")
        self.ok(self.body(U_RATIO_5_5, evidence=ev, role="CONDITIONAL_EXPECTATION"))
        unknown = dict(b, condition_status="CONTEXT_AMBIGUOUS")
        with SessionLocal() as db:
            self.assertIsNone(ca.confirmed_conflict(ca.Context(db), unknown, self.records(), [RED, BROWN], {"RATIO"},
                                                    "OPTION", "COMPANY_GUIDANCE"))

    def test_T7_trace_incomplete_group_blocks_bulk_but_not_traced_claim(self):
        g = self.client.get(f"/reviews/reply-knowledge/n0-groups/{T7_GROUP}", headers=ADMIN).json()
        self.assertFalse(g["bulk_approval_allowed"])
        for gid in T7_EMPTY_GROUPS:
            self.assertEqual(self.client.get(f"/reviews/reply-knowledge/n0-groups/{gid}", headers=ADMIN).status_code, 404)
        unit = self.reg["units"][U_TRACE_INCOMPLETE]
        self.assertFalse(unit["group_trace_complete"])
        ev = [self.expert(unit["aspects"])]
        self.refused(self.body(U_TRACE_INCOMPLETE, evidence=ev), 409, "TRACE_INCOMPLETE")
        ref = ca._member_ref(unit["members"][0])
        self.assertTrue(unit["members"][0]["answer_sha256"])
        rec = self.ok(self.body(U_TRACE_INCOMPLETE, claim_ref=ref, evidence=ev))
        self.assertEqual(rec["target_kind"], ca.TARGET_CLAIM)

    def test_T8_unresolved_policy_scope_is_hold_only(self):
        # Owner 2026-12-09 (OWNER_DECISION_COLOR_MIXING_20261209.md): mixing ratios and colors are samples, 3:7 is not wrong: D06 is an
        # owner principle, so only the normal evidence rules remain
        self.refused(self.body(U_RATIO_3_7, held=["RESULT_COLOR"], evidence=[self.expert(["RATIO"])]), 409,
                     "EXPERT_PRACTICE_AUTHOR_UNVERIFIED")
        self.ok(self.body(U_RATIO_3_7, ca.HOLD, hold_reason="POLICY_NOT_REGISTERED"))
        pale = self.reg["units"][U_BROWN_PALE]
        self.assertIn("D07", pale["policy_links"])
        self.refused(self.body(U_BROWN_PALE, evidence=[self.expert(pale["aspects"])]), 409,
                     "CLAIM_APPROVAL_IN_UNRESOLVED_POLICY_SCOPE")
        self.ok(self.body(U_BROWN_PALE, ca.HOLD, hold_reason="POLICY_NOT_REGISTERED"))
        ReviewReplyKnowledgePolicyDecision.__table__.drop(engine, checkfirst=True)
        self.addCleanup(migrate_k1_policy_decision)
        self.refused(self.body(U_RATIO_3_7, held=["RESULT_COLOR"], evidence=[self.expert(["RATIO"])]), 503,
                     "POLICY_STORE_NOT_CONFIGURED")

    def test_T9_content_approvals_stay_separate(self):
        kids = sorted({m["knowledge_id"] for m in self.reg["units"][U_RATIO_5_5]["members"]})[:53]
        with SessionLocal() as db:
            for i, kid in enumerate((kids * 2)[:53]):
                db.add(ReviewReplyKnowledgeValidation(validation_id=f"v{i}", knowledge_id=kid, review_key=kid.split(":", 1)[1],
                                                      content_validation="APPROVED", note="TEST_ONLY", reviewer_role="TEST_ONLY"))
            db.commit()

        def snap():
            with SessionLocal() as db:
                rows = db.query(ReviewReplyKnowledgeValidation).order_by(ReviewReplyKnowledgeValidation.validation_id).all()
                return len(rows), hashlib.sha256(json.dumps([(r.validation_id, r.knowledge_id, r.content_validation) for r in rows]).encode()).hexdigest()

        before = snap()
        self.assertEqual(before[0], 53)
        self.assertEqual(self.state(U_RATIO_5_5), "UNDECIDED")
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        self.ok(self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])]))
        self.assertEqual(snap(), before)
        s = self.client.get(f"{URL}/summary", headers=ADMIN).json()
        self.assertEqual((s["record_count"], s["claim_approval_counts"]), (1, {ca.APPROVED_WITH_LIMIT: 1}))

    def test_T10_approval_is_not_a_release_activation(self):
        gate_before = V.knowledge_gate_status()
        usage_before = self.client.get("/reviews/reply-knowledge/ai-usage-status", headers=ADMIN).json()
        k1, k2 = self.k1_rows_sha(), None
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        k2 = self.k2_rows_sha()
        r = self.post(self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])]))
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual((j["release_state"], j["ai_usage"], j["k1_created"], j["k2_changed"], j["generator_connected"]),
                         ("NOT_RELEASED", "MEASUREMENT_UNAVAILABLE", False, False, False))
        self.assertEqual(V.knowledge_gate_status(), gate_before)
        usage_after = self.client.get("/reviews/reply-knowledge/ai-usage-status", headers=ADMIN).json()
        stamp = {k for k, v in usage_before.items() if isinstance(v, str) and re.match(r"^\d{4}-\d\d-\d\dT", v)}
        self.assertEqual({k: v for k, v in usage_after.items() if k not in stamp}, {k: v for k, v in usage_before.items() if k not in stamp})
        self.assertEqual((self.k1_rows_sha(), self.k2_rows_sha()), (k1, k2))
        self.assertNotIn("claim_approval", inspect.getsource(V))
        self.assertEqual(self.detail(U_RATIO_5_5)["release"]["state"], "NOT_RELEASED")


class ContractSupportTest(ClaimApprovalApiBase):
    def test_S1_unresolved_product_is_hold_only_and_never_widened(self):
        u = self.reg["units"][U_CURRENT_COLOR_UNRESOLVED]
        self.assertEqual(u["products"], ["UNKNOWN"])
        self.refused(self.body(U_CURRENT_COLOR_UNRESOLVED, evidence=[self.expert(u["aspects"])]), 409, "CLAIM_APPROVAL_HOLD_ONLY")
        self.refused(self.body(U_CURRENT_COLOR_UNRESOLVED, ca.HOLD, hold_reason="PRODUCT_UNRESOLVED", products=[RED, BROWN]), 409,
                     "PRODUCT_OUT_OF_UNIT_SCOPE")
        self.ok(self.body(U_CURRENT_COLOR_UNRESOLVED, ca.HOLD, hold_reason="PRODUCT_UNRESOLVED"))

    def test_S2_resolved_current_color_approved_only_for_k2_products(self):
        ev = [self.official("html:caution:current-color", ["RESULT_COLOR"])]
        ref = ca._member_ref(self.reg["units"][U_CURRENT_COLOR]["members"][0])
        self.k2("html:caution:current-color", [L_RED])
        self.refused(self.body(U_CURRENT_COLOR, claim_ref=ref, evidence=ev), 409, "EVIDENCE_PRODUCT_NOT_APPROVED")
        self.k2("html:caution:current-color", [L_RED, L_BROWN])
        self.refused(self.body(U_CURRENT_COLOR, claim_ref=ref, evidence=ev, products=[RED, BROWN, HAIRPACK]), 409,
                     "PRODUCT_OUT_OF_UNIT_SCOPE")
        self.assertEqual(self.reg["units"][U_CURRENT_COLOR]["admin_relation_flags"], ["ADMIN_CLAIM_MULTI_N0"])
        self.refused(self.body(U_CURRENT_COLOR, evidence=ev), 409, "ADMIN_N0_RELATION_UNCONFIRMED")
        rec = self.ok(self.body(U_CURRENT_COLOR, claim_ref=ref, evidence=ev))
        self.assertEqual(rec["products"], [BROWN, RED])

    def test_S3_policy_supersede_marks_only_linked_approvals_stale(self):
        did = self.k1_d12()
        ref = self.d12_clean_member()
        d12 = self.ok(self.body(U_D12_INTERVAL, claim_ref=ref, evidence=[self.owner("D12", did, ["INTERVAL"])]))
        ratio = self.approve_ratio_2_8()
        self.k1_d12(supersedes=did)
        h = {r["approval_id"]: r["derived"] for r in self.client.get(f"{URL}/history", headers=ADMIN).json()["records"]}
        self.assertEqual(h[d12["approval_id"]]["state"], ca.STALE_POLICY)
        self.assertEqual(h[ratio["approval_id"]]["state"], ca.APPROVED_WITH_LIMIT)
        self.assertEqual(len(self.records()), 2)

    def test_S4_reply_hash_change_marks_only_affected_approvals(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        a = self.ok(self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])]))
        b = self.ok(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        kid = self.reg["units"][U_RATIO_5_5]["members"][0]["knowledge_id"]
        self.assertNotIn(kid, {m["knowledge_id"] for m in self.reg["units"][U_STORAGE]["members"]})
        self.hashes[kid] = "f" * 64
        h = {r["approval_id"]: r for r in self.client.get(f"{URL}/history", headers=ADMIN).json()["records"]}
        self.assertEqual(h[a["approval_id"]]["derived"]["state"], ca.STALE_MEMBER)
        self.assertEqual(h[b["approval_id"]]["derived"]["state"], ca.APPROVED)
        self.assertEqual(h[a["approval_id"]]["decision"], ca.APPROVED_WITH_LIMIT)
        self.assertEqual(self.state(U_RATIO_5_5), "REVIEW_REQUIRED")

    def test_S5_idempotent_replay_and_single_write_per_view(self):
        p = self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])])
        first = self.ok(p)
        again = self.post(p)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertTrue(again.json()["duplicate"])
        self.assertEqual(again.json()["claim_approval"]["approval_id"], first["approval_id"])
        self.refused(dict(p, note=NOTE + " 변경"), 409, "CLAIM_APPROVAL_REQUEST_ID_REUSED")
        stale = self.body(U_STORAGE, ca.HOLD, hold_reason="RISK_REVIEW_PENDING", supersedes="ROOT")
        self.refused(stale, 409, "CLAIM_APPROVAL_STALE_VIEW")
        race = self.body(U_STORAGE, ca.HOLD, hold_reason="RISK_REVIEW_PENDING", supersedes="ROOT")
        with patch.object(ca, "load_records", lambda db: []):
            self.refused(race, 409, "CLAIM_APPROVAL_STALE_VIEW")
        self.assertEqual(len(self.records()), 1)

    def test_S6_reviewer_identity_never_in_get_responses(self):
        self.ok(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        for path in (f"{URL}/history", f"{UNITS}/{U_STORAGE}",
                     f"/reviews/reply-knowledge/items/{self.reg['units'][U_STORAGE]['members'][0]['knowledge_id']}/claim-approvals"):
            text = self.client.get(path, headers=ADMIN).text
            self.assertNotIn("reviewer_uid", text, path)
            self.assertNotIn("reviewer_email", text, path)
            self.assertNotIn("@", text, path)

    def test_knowledge_management_reads_are_admin_only(self):
        self.ok(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        kid = self.reg["units"][U_STORAGE]["members"][0]["knowledge_id"]
        paths = (UNITS, f"{UNITS}/{U_STORAGE}", f"/reviews/reply-knowledge/n0-groups/{T7_GROUP}",
                 f"/reviews/reply-knowledge/items/{kid}/claim-approvals", f"{URL}/history", f"{URL}/summary",
                 "/reviews/reply-knowledge/ai-usage-status")
        for path in paths:
            self.assertEqual(self.client.get(path).status_code, 401, path)
            for token in ("test-marketing", "test-sales", "test-accounting", "test-user"):
                self.assertEqual(self.client.get(path, headers={"Authorization": f"Bearer {token}"}).status_code, 403, (path, token))
            self.assertEqual(self.client.get(path, headers=ADMIN).status_code, 200, path)
            self.assertEqual(self.client.get(path, headers={"Authorization": "Bearer test-superadmin"}).status_code, 200, path)
        # the shared review Q&A read API keeps its existing access
        self.assertEqual(self.client.get("/reviews/reply-knowledge/summary", headers=MARKETING).status_code, 200)

    def test_S7_example_selection_is_unchanged_by_approvals(self):
        fake = {"results": [{"knowledge_id": T3_REPLY, "authorship": V.AUTHORSHIP_HUMAN_CONFIRMED, "past_review_text": "r",
                             "past_reply_text": "a", "policy_violations": []}], "query_analysis": {"product_group": "henna"}}

        def pick():
            with patch.object(V, "retrieve", return_value=copy.deepcopy(fake)):
                return V.select_human_examples([], review_key="rk", review_text="좋아요", product_title="헤나", rating=5)

        before = pick()
        self.approve_ratio_2_8()
        self.assertEqual(pick(), before)
        self.assertNotIn("claim_approval", inspect.getsource(V.select_human_examples))

    def test_S8_missing_store_is_null_not_zero(self):
        ca.ReviewReplyKnowledgeClaimApproval.__table__.drop(engine, checkfirst=True)
        self.addCleanup(ca.migrate_claim_approval, engine)
        s = self.client.get(f"{URL}/summary", headers=ADMIN).json()
        self.assertEqual((s["store_configured"], s["claim_approval_counts"], s["record_count"]), (False, None, None))
        d = self.detail(U_STORAGE)
        self.assertEqual((d["store_configured"], d["history"], d["state"]), (False, None, None))
        lst = self.client.get(UNITS, params={"limit": 3}, headers=ADMIN).json()
        self.assertTrue(all(i["approval_state"] is None for i in lst["items"]))
        self.refused(self.body(U_STORAGE, ca.HOLD, hold_reason="EVIDENCE_MISSING", supersedes="ROOT"), 503,
                     "CLAIM_APPROVAL_STORE_NOT_CONFIGURED")
        init_db()
        with SessionLocal() as db:
            self.assertFalse(ca.store_configured(db))


class ContractV12Test(ClaimApprovalApiBase):
    def test_A1_unlinked_low_risk_expert_knowledge_without_k1_store(self):
        u = self.reg["units"][U_STORAGE]
        self.assertEqual(u["policy_links"], [])
        with patch.object(rk, "policy_store_configured", lambda db: False):
            rec = self.ok(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        self.assertEqual(rec["evidence_types"], [ca.EV_EXPERT])
        self.assertEqual(sorted(rec["expert_review"]), sorted(ca.EXPERT_REVIEW_ITEMS))

    def test_A2_expert_review_items_are_required(self):
        review = {k: v for k, v in EXPERT_REVIEW.items() if k != "consistency"}
        self.refused(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])], expert_review=review), 400, "EXPERT_REVIEW_INCOMPLETE")

    def test_A3_unresolved_d06_color_scope(self):
        # Owner 2026-12-09 (OWNER_DECISION_COLOR_MIXING_20261209.md): mixing ratios and colors are samples: no unresolved D06 scope
        self.refused(self.body(U_COLOR_2_8, evidence=[self.expert(["RESULT_COLOR"])]), 409, "EXPERT_PRACTICE_AUTHOR_UNVERIFIED")
        self.ok(self.body(U_COLOR_2_8, ca.HOLD, hold_reason="OWNER_DECISION_REQUIRED"))

    def test_A4_high_risk_caution_needs_official_and_only_the_recommendation(self):
        u = self.reg["units"][U_CAUTION_48H]
        self.assertEqual((u["claim_type"], u["aspects"], u["values"]), ("SAFETY_CAUTION", ["CAUTION", "NUMERIC"], ["HOURS=48"]))
        self.refused(self.body(U_CAUTION_48H, evidence=[self.expert(["CAUTION", "NUMERIC"])]), 409,
                     "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER")
        hold = self.ok(self.body(U_CAUTION_48H, ca.HOLD, hold_reason="RISK_REVIEW_PENDING"))
        self.k2("html:caution:patch-test", [L_RED, L_BROWN, L_PACK])
        self.refused(self.body(U_CAUTION_48H, evidence=[self.official("html:caution:patch-test", ["CAUTION", "NUMERIC"])]), 409,
                     "EVIDENCE_ASPECT_NOT_SUPPORTED")
        rec = self.ok(self.body(U_CAUTION_48H, held=["NUMERIC"], evidence=[self.official("html:caution:patch-test", ["CAUTION"])]))
        self.assertEqual((rec["supersedes_record_id"], rec["approved_aspects"], rec["held_aspects"]),
                         (hold["approval_id"], ["CAUTION"], ["NUMERIC"]))

    def test_A5_conflicted_official_entry_is_hold_only(self):
        self.k2("html:duration:pack", [L_PACK])
        before = self.k2_rows_sha()
        guide_sha = hashlib.sha256((ca.SOURCES_DIR / ca.GUIDE_FILE).read_bytes()).hexdigest()
        cand = {c["entry_key"]: c for c in self.detail(U_PACK_1H)["evidence_candidates"]}
        self.assertEqual(cand["html:duration:pack"]["usability"], ca.EVIDENCE_CONFLICTED)
        self.assertEqual(cand["html:duration:pack"]["conflict"]["code"], "APPLICABILITY_CONFLICTED")
        self.refused(self.body(U_PACK_1H, evidence=[self.official("html:duration:pack", ["DURATION"])]), 409, "EVIDENCE_CONFLICTED")
        self.ok(self.body(U_PACK_1H, ca.HOLD, hold_reason="EVIDENCE_CONFLICTED"))
        self.assertEqual(self.k2_rows_sha(), before)
        self.assertEqual(hashlib.sha256((ca.SOURCES_DIR / ca.GUIDE_FILE).read_bytes()).hexdigest(), guide_sha)

    def test_A6_environment_fingerprint_mismatch_affects_only_official_evidence(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        os.environ[ca.K2_REFERENCE_ENV] = "f" * 64
        ev = [self.official("html:ratio:red_brown", ["RATIO"])]
        self.refused(self.body(U_RATIO_5_5, evidence=ev), 409, "EVIDENCE_ENV_MISMATCH")
        self.ok(self.body(U_RATIO_5_5, ca.HOLD, hold_reason="EVIDENCE_ENV_MISMATCH"))
        self.ok(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        os.environ[ca.K2_REFERENCE_ENV] = self.digest()
        self.refused(self.body(U_PROCEDURE_NOT_IN_GUIDE, ca.HOLD, hold_reason="EVIDENCE_ENV_MISMATCH"), 409, "HOLD_REASON_NOT_OBSERVED")
        rec = self.ok(self.body(U_RATIO_5_5, evidence=ev))
        self.assertEqual(rec["evidence_env_status"], ca.ENV_RECONCILED)

    def test_A7_absent_from_guide_is_not_a_conflict(self):
        u = self.reg["units"][U_PROCEDURE_NOT_IN_GUIDE]
        with SessionLocal() as db:
            self.assertEqual(ca.official_value_conflicts(ca.Context(db), u, set(u["aspects"])), [])
        self.ok(self.body(U_PROCEDURE_NOT_IN_GUIDE, evidence=[self.expert(u["aspects"])], modality="PREFERRED"))
        with SessionLocal() as db:
            ctx = ca.Context(db)
            clash = next(x for x in self.reg["units"].values()
                         if x["group_trace_complete"] and not x["policy_links"] and x["claim_type"] == "USAGE_DURATION"
                         and risk.assess(x)["overall"] in (risk.LEVEL_NOT_DETECTED, risk.LEVEL_ADMIN_REVIEW)
                         and ca.official_value_conflicts(ctx, x, set(x["aspects"])))
        self.refused(self.body(clash["unit_key"], evidence=[self.expert(clash["aspects"])],
                               modality=clash["detected_modality"] if clash["detected_modality"] != "UNSPECIFIED" else "OPTION"),
                     409, "CLAIM_APPROVAL_CONFLICTS_OFFICIAL")


class GuardTest(ClaimApprovalApiBase):
    def test_write_switch_defaults_off(self):
        os.environ.pop(ca.WRITE_ENV)
        r = self.post(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        self.assertEqual((r.status_code, _code(r)), (409, "claim_approval_write_not_enabled"))
        self.assertEqual(self.records(), [])

    def test_auth_and_permission(self):
        p = self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])])
        self.assertEqual(self.client.post(URL, json=p).status_code, 401)
        self.assertEqual(self.post(p, headers=MARKETING).status_code, 403)
        self.assertEqual(self.client.post(f"{URL}/verify", json=p, headers=MARKETING).status_code, 403)
        self.assertEqual(self.records(), [])

    def test_verify_is_a_dry_run(self):
        p = self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])])
        r = self.client.post(f"{URL}/verify", json=p, headers=ADMIN).json()
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.records(), [])
        bad = self.client.post(f"{URL}/verify", json=self.body(U_EFFICACY, evidence=[self.expert(["EFFICACY"])]), headers=ADMIN).json()
        self.assertEqual((bad["ok"], bad["code"]), (False, "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER"))

    def test_no_high_risk_bypass(self):
        self.refused(self.body(U_EFFICACY, evidence=[self.expert(["EFFICACY"])]), 409, "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER")
        self.k2("html:caution:patch-test", [L_RED, L_BROWN, L_PACK])
        self.refused(self.body(U_STOP_NARROWED, modality="REQUIRED", evidence=[self.official("html:caution:patch-test", ["CAUTION"])]),
                     409, "CLAIM_APPROVAL_RISK_BLOCKED")
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        self.assertIn("N0_RISK_DIAGNOSTIC", risk.review_required_codes(risk.assess(self.reg["units"][U_RATIO_5_5])))
        self.refused(self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])], risk_review=False), 400,
                     "RISK_REVIEW_INCOMPLETE")

    def test_undetermined_expression_cannot_be_fully_approved(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        self.refused(self.body(U_RATIO_5_5, ca.APPROVED, evidence=[self.official("html:ratio:red_brown", ["RATIO"])]), 409,
                     "EXPRESSION_SCOPE_UNSPECIFIED")

    def test_fingerprint_mismatches_are_refused(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        p = self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])])
        self.refused(dict(p, seen=dict(p["seen"], k2_records_digest_sha256="0" * 64)), 409, "CLAIM_APPROVAL_STALE_VIEW")
        self.refused(dict(p, seen=dict(p["seen"], unit_sha256="0" * 64)), 409, "APPROVAL_UNIT_CHANGED")
        self.refused(dict(p, evidence=[self.owner("D12", "pd-missing", ["RATIO"])]), 409, "OWNER_DECISION_NOT_LINKED")

    def test_k2_and_unit_changes_mark_review_required(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        a = self.ok(self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])]))
        b = self.ok(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        self.k2("html:ratio:red_brown", [L_RED], decision="HOLD")
        h = {r["approval_id"]: r["derived"]["state"] for r in self.client.get(f"{URL}/history", headers=ADMIN).json()["records"]}
        self.assertEqual((h[a["approval_id"]], h[b["approval_id"]]), (ca.STALE_EVIDENCE, ca.APPROVED))
        changed = copy.deepcopy(self.reg)
        changed["units"][U_STORAGE]["unit_sha256"] = "0" * 64
        with patch.object(ca, "load_unit_registry", lambda path=None: changed):
            h = {r["approval_id"]: r["derived"]["state"] for r in self.client.get(f"{URL}/history", headers=ADMIN).json()["records"]}
        self.assertEqual(h[b["approval_id"]], ca.STALE_UNIT)

    def test_revoke_supersedes_and_keeps_history(self):
        rec = self.ok(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        self.refused(self.body(U_PROCEDURE_NOT_IN_GUIDE, ca.REVOKED), 409, "REVOKE_REQUIRES_APPROVAL")
        rev = self.ok(self.body(U_STORAGE, ca.REVOKED))
        self.assertEqual(rev["supersedes_record_id"], rec["approval_id"])
        self.assertEqual(self.state(U_STORAGE), ca.REVOKED)
        self.assertEqual([r["decision"] for r in self.records()], [ca.APPROVED, ca.REVOKED])

    def test_migration_script_is_explicit_and_test_db_only(self):
        scheme = engine.url.get_backend_name()
        other = "postgresql" if scheme == "sqlite" else "sqlite"
        self.assertEqual(claim_approval_migration.main(["--expect-url-scheme", scheme]), 0)
        self.assertEqual(claim_approval_migration.main(["--expect-url-scheme", other, "--apply"]), 2)
        self.assertEqual(claim_approval_migration.main(["--expect-url-scheme", scheme, "--apply"]), 0)
        os.environ.pop(ca.ENVIRONMENT_ENV)
        self.assertEqual(claim_approval_migration.main(["--expect-url-scheme", scheme, "--apply"]), 3)
        self.assertNotIn("claim_approval", inspect.getsource(init_db))
        self.assertNotIn("migrate_claim_approval", inspect.getsource(main))

    def test_ui_contract_values(self):
        d = self.detail(U_STORAGE)
        self.assertEqual((d["release"]["state"], d["release"]["ai_usage"], d["write_enabled"]), ("NOT_RELEASED", "MEASUREMENT_UNAVAILABLE", True))
        self.assertNotIn("AI 사용 중", json.dumps(d, ensure_ascii=False))


U_SUB_CURRENT_COLOR = "au1:6eaff29ab4e31c3e024f4433"
U_ECHO = "au1:040f076151537db2f0764437"
U_AUTHOR_UNKNOWN = "au1:0eccc707d0d69426ec79a3de"
U_CONTEXT_AMBIGUOUS = "au1:01f9f688d1ee93e45c8ad13e"
U_N0_ONLY_COLOR = "au1:5e551dec1309bb209438fb5b"
D12_ASPECTS = {"INTERVAL", "DURATION", "PROCEDURE"}


class Phase2BUsabilityTest(ClaimApprovalApiBase):
    def test_condition_status_is_a_review_signal_not_unconditional_approval(self):
        u = self.reg["units"][U_CONTEXT_AMBIGUOUS]
        self.assertEqual(u["condition_status"], "CONTEXT_AMBIGUOUS")
        self.refused(self.body(U_CONTEXT_AMBIGUOUS, evidence=[self.expert(u["aspects"])]), 409, "CLAIM_APPROVAL_HOLD_ONLY")
        self.ok(self.body(U_CONTEXT_AMBIGUOUS, ca.HOLD, hold_reason="CONDITION_UNRESOLVED"))
        t = self.reg["units"][U_TRACE_INCOMPLETE]
        self.assertEqual(t["condition_status"], "NOT_STATED")
        ref = ca._member_ref(t["members"][0])
        self.assertIn("CONDITION_NOT_STATED", risk.review_required_codes(risk.assess(t, member=t["members"][0])))
        self.refused(self.body(U_TRACE_INCOMPLETE, claim_ref=ref, evidence=[self.expert(t["aspects"])], risk_review=False), 400,
                     "RISK_REVIEW_INCOMPLETE")
        rec = self.ok(self.body(U_TRACE_INCOMPLETE, claim_ref=ref, evidence=[self.expert(t["aspects"])]))
        self.assertEqual(rec["knowledge_basis"]["condition"]["status"], "NOT_STATED")
        self.assertEqual(rec["condition_key"], t["condition_key"])

    def test_assertion_role_and_author_identity_are_separate(self):
        echo = self.reg["units"][U_ECHO]
        self.assertEqual((echo["detected_assertion_role"], echo["author_identities"]),
                         ("CUSTOMER_EXPERIENCE_ECHO", ["COMPANY_POSTED_NO_AI_DRAFT"]))
        ev = [self.expert(echo["aspects"])]
        self.refused(self.body(U_ECHO, ca.APPROVED, evidence=ev), 409, "CUSTOMER_EXPERIENCE_NOT_PRODUCT_FACT")
        self.refused(self.body(U_ECHO, evidence=ev, role="COMPANY_GUIDANCE"), 409, "EXPRESSION_SCOPE_MISMATCH")
        rec = self.ok(self.body(U_ECHO, evidence=ev))
        self.assertEqual((rec["decision"], rec["approved_roles"]), (ca.APPROVED_WITH_LIMIT, ["CUSTOMER_EXPERIENCE_ECHO"]))
        storage = self.reg["units"][U_STORAGE]
        self.refused(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])], role="CONDITIONAL_EXPECTATION"), 409,
                     "EXPRESSION_SCOPE_MISMATCH")
        self.assertEqual(storage["detected_assertion_role"], "COMPANY_GUIDANCE")
        unknown = self.reg["units"][U_AUTHOR_UNKNOWN]
        self.assertEqual((unknown["author_identities"], unknown["detected_assertion_role"]), (["UNKNOWN"], "COMPANY_GUIDANCE"))
        self.refused(self.body(U_AUTHOR_UNKNOWN, evidence=[self.expert(unknown["aspects"])]), 409, "EXPERT_PRACTICE_AUTHOR_UNVERIFIED")
        self.assertEqual(self.state(U_AUTHOR_UNKNOWN), "UNDECIDED")

    def test_registry_role_and_author_counts(self):
        c = self.reg["counts"]
        self.assertEqual(sum(c["author_identity_members"].values()), sum(c["assertion_role_members"].values()))
        self.assertNotIn("HUMAN_CONFIRMED", c["author_identity_members"])
        unknown_author_roles = Counter(m["assertion_role"] for u in self.reg["units"].values() for m in u["members"]
                                       if m.get("author_identity") == "UNKNOWN")
        self.assertGreater(sum(v for k, v in unknown_author_roles.items() if k != "UNSPECIFIED"), 0)

    def test_claim_ref_aliases_share_one_scope(self):
        rec = self.approve_ratio_2_8(claim_ref=CK_RATIO_2_8)
        member = ca._find_member(self.reg["units"][U_RATIO_2_8], CK_RATIO_2_8)
        self.assertEqual(rec["target_claim_ref"], ca._member_ref(member))
        alias = self.body(U_RATIO_2_8, held=["RESULT_COLOR"], claim_ref=member["n0_claim_id"], supersedes="ROOT",
                          evidence=[self.official("html:ratio:natural_brown", ["RATIO"])])
        self.refused(alias, 409, "CLAIM_APPROVAL_STALE_VIEW")
        self.assertEqual(len(self.records()), 1)

    def test_admin_and_n0_units_never_store_the_same_fact_twice(self):
        ev = [self.official("html:caution:current-color", ["RESULT_COLOR"])]
        self.k2("html:caution:current-color", [L_RED, L_BROWN])
        first = self.reg["units"][U_CURRENT_COLOR]["members"][0]
        self.ok(self.body(U_CURRENT_COLOR, claim_ref=ca._member_ref(first), evidence=ev))
        sub = self.reg["units"][U_SUB_CURRENT_COLOR]
        self.assertEqual(sub["n0_group_kind"], "ADMIN_SUBCLAIM")
        twin = next(m for m in sub["members"] if ca._identities([m]) & ca._identities([first]))
        self.refused(self.body(U_SUB_CURRENT_COLOR, claim_ref=ca._member_ref(twin), evidence=ev), 409, "CLAIM_APPROVAL_DUPLICATE_FACT")
        self.refused(self.body(U_SUB_CURRENT_COLOR, evidence=ev), 409, "CLAIM_APPROVAL_DUPLICATE_FACT")
        other = next(m for m in sub["members"] if not ca._identities([m]) & ca._identities([first]))
        r = self.client.post(f"{URL}/verify", json=self.body(U_SUB_CURRENT_COLOR, claim_ref=ca._member_ref(other), evidence=ev),
                             headers=ADMIN).json()
        self.assertNotEqual(r.get("code"), "CLAIM_APPROVAL_DUPLICATE_FACT")
        self.ok(self.body(U_SUB_CURRENT_COLOR, ca.HOLD, hold_reason="OWNER_DECISION_REQUIRED"))
        c = self.reg["counts"]
        self.assertEqual((c["decomp_claims_n0_linked"], c["decomp_claims_multi_n0"], c["decomp_claims_unlinked"]), (896, 4, 2))
        flagged = [u for u in self.reg["units"].values() if u["admin_relation_flags"]]
        self.assertEqual(Counter(f for u in flagged for f in u["admin_relation_flags"]),
                         Counter(c["admin_relation_units"]))

    def test_n0_only_color_block_is_held_not_lowered(self):
        u = self.reg["units"][U_N0_ONLY_COLOR]
        cat = next(x for x in risk.assess(u)["categories"] if x["code"] == "UNAPPROVED_COLOR_RESULT")
        self.assertEqual((cat["level"], cat["aspects"], cat.get("n0_only_uncorroborated")), (risk.LEVEL_HOLD_ONLY, ["RESULT_COLOR"], True))
        self.refused(self.body(U_N0_ONLY_COLOR, evidence=[self.expert(u["aspects"])]), 409, "CLAIM_APPROVAL_HOLD_ONLY")
        levels = Counter()
        for x in self.reg["units"].values():
            r = risk.assess(x)
            levels[r["overall"]] += 1
            for c in r["categories"]:
                if c.get("n0_only_uncorroborated"):
                    levels["n0_only"] += 1
                    self.assertEqual((c["code"], c["level"]), ("UNAPPROVED_COLOR_RESULT", risk.LEVEL_HOLD_ONLY))
        # Owner 2026-12-09 (OWNER_DECISION_COLOR_MIXING_20261209.md): mixing ratios and colors are samples: D06 colors left AUTO_BLOCK
        # (179 -> 43); a D07 N0 flag that only D06 context used to corroborate is now held (4 -> 5)
        self.assertEqual((levels[risk.LEVEL_AUTO_BLOCK], levels["n0_only"]), (43, 5))

    def test_write_target_must_be_isolated(self):
        from sqlalchemy.engine import make_url
        s = self.client.get(f"{URL}/summary", headers=ADMIN).json()
        self.assertEqual((s["write_target"]["isolated"], s["write_target"]["environment"]), (True, ca.ISOLATED_ENVIRONMENT))
        self.assertFalse(ca.isolated_target(make_url("postgresql+psycopg://u:p@localhost:5442/analytics"))["isolated"])
        self.assertTrue(ca.isolated_target(make_url("postgresql+psycopg://u:p@127.0.0.1:5432/phase2b_isolated_test"))["isolated"])
        os.environ[ca.ENVIRONMENT_ENV] = "PRODUCTION"
        self.assertEqual(ca.isolated_target(make_url("postgresql+psycopg://u:p@127.0.0.1:5432/phase2b_isolated_test"))["reason"],
                         "ENVIRONMENT_NOT_ISOLATED")
        r = self.post(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        self.assertEqual((r.status_code, _code(r)), (409, "CLAIM_APPROVAL_TARGET_NOT_ISOLATED"))
        self.assertEqual(self.records(), [])


class D12RegressionTest(ClaimApprovalApiBase):
    def test_d12_33_applies_29_exceptions_1_out_of_product_scope(self):
        did = self.k1_d12()
        q = policy.policy_artifact()["questions"]["D12"]
        d = policy.load_prepared_decisions()["by_question"]["D12"]
        excepted = set(d["exception_knowledge_ids"])
        group = {m["knowledge_id"]: m["product_group"] for m in q["linked_replies"]}
        kind = {k: ("OUT_OF_SCOPE_PRODUCT" if g != "HENNA" else "EXCEPTION" if k in excepted else "APPLIES") for k, g in group.items()}
        self.assertEqual(Counter(kind.values()), Counter(d["expected_applications"]))
        before = self.k1_rows_sha()
        outcome = {}
        # Owner 2026-12-09: the "1~2일 후" reply now applies; its recommendation is read from the reply text
        moved = "rrk:naver_review:4889445960"
        real_excerpts = ca.source_excerpts
        moved_text = ("레드 하고 물로만 헹구시어 바로 브라운 당일에 진행하셔도 되시며, "
                      "레드 후 1~2일 정도 후 브라운 염색해주셔도 좋습니다.")

        def excerpts(db, members):
            out = real_excerpts(db, members)
            for m in members:
                if m["knowledge_id"] == moved:
                    out[ca._member_ref(m)] = {"status": "OK", "text": moved_text}
            return out
        patcher = patch.object(ca, "source_excerpts", excerpts)
        patcher.start()
        self.addCleanup(patcher.stop)
        for u in self.reg["units"].values():
            if "D12" not in u["policy_links"]:
                continue
            for m in u["members"]:
                if m["knowledge_id"] not in kind:
                    continue
                ref = ca._member_ref(m)
                approved = sorted(set(u["aspects"]) & D12_ASPECTS)
                held = [a for a in u["aspects"] if a not in approved]
                if approved:
                    p = self.body(u["unit_key"], approved=approved, held=held, claim_ref=ref,
                                  evidence=[self.owner("D12", did, approved)])
                    r = self.client.post(f"{URL}/verify", json=p, headers=ADMIN).json()
                    outcome.setdefault(m["knowledge_id"], set()).add("OK" if r["ok"] else r["code"])
                for forbidden in ("RESULT_COLOR",):
                    if forbidden in u["aspects"]:
                        p = self.body(u["unit_key"], approved=[forbidden], excluded=[a for a in u["aspects"] if a != forbidden],
                                      claim_ref=ref, evidence=[self.owner("D12", did, [forbidden])])
                        r = self.client.post(f"{URL}/verify", json=p, headers=ADMIN).json()
                        self.assertFalse(r["ok"], (u["unit_key"], ref))
        self.assertEqual(set(outcome), set(kind))
        by_kind = {}
        for k, codes in outcome.items():
            by_kind.setdefault(kind[k], []).append(codes)
        self.assertEqual({k: len(v) for k, v in by_kind.items()}, dict(d["expected_applications"]))
        # an owner-excepted reply is refused as excepted (the claim itself is not judged contradictory) unless the claim
        # really deviates (other value / preference / range -> outside the decision; color / reverse order -> conflict)
        exception_codes = {"CLAIM_APPROVAL_REPLY_EXCEPTED_BY_DECISION", "CLAIM_APPROVAL_OUTSIDE_DECISION_SCOPE",
                           "CLAIM_APPROVAL_CONFLICTS_POLICY"}
        for codes in by_kind["EXCEPTION"]:
            self.assertNotIn("OK", codes)
            self.assertTrue(codes <= exception_codes, codes)
        self.assertIn("CLAIM_APPROVAL_REPLY_EXCEPTED_BY_DECISION", set().union(*by_kind["EXCEPTION"]))
        # Owner 2026-12-09: "2시간 이상" ranges are inside the decision, so no remaining exception fails on scope alone
        for codes in by_kind["OUT_OF_SCOPE_PRODUCT"]:
            self.assertEqual(codes, {"CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE"})
        self.assertEqual(set().union(*by_kind["APPLIES"]), {"OK"})
        self.assertEqual(self.k1_rows_sha(), before)
        self.assertEqual(self.records(), [])

    def test_d12_never_approves_preference_reverse_order_or_other_interval(self):
        did = self.k1_d12()
        seen = Counter()
        for u in self.reg["units"].values():
            for m in u["members"]:
                flags = {f for f in m.get("context_flags") or [] if f in (
                    # Owner 2026-12-09: a next-day preference is inside D12 now (archived: also D12_EXCEPTION_PREFERENCE)
                    # Owner 2026-12-09: 1~2일 / 48시간 이내 are inside D12 too (archived: also D12_EXCEPTION_OTHER_INTERVAL)
                    "D12_EXCEPTION_REVERSE_ORDER",)}
                if not flags or "D12" not in u["policy_links"]:
                    continue
                approved = sorted(set(u["aspects"]) & D12_ASPECTS) or ["INTERVAL"]
                p = self.body(u["unit_key"], approved=approved, held=[a for a in u["aspects"] if a not in approved],
                              claim_ref=ca._member_ref(m), evidence=[self.owner("D12", did, approved)])
                r = self.client.post(f"{URL}/verify", json=p, headers=ADMIN).json()
                self.assertFalse(r["ok"], (u["unit_key"], sorted(flags)))
                seen.update(flags)
        # no linked unit carries a reverse order today; the flag itself must stay a conflict
        self.assertIn("D12_EXCEPTION_REVERSE_ORDER", ca.OWNER_DECISION_VALUES["D12"]["conflict_flags"])


class AdminFlowTest(ClaimApprovalApiBase):
    """Admin UI flow: confirm the original claim without rewriting it; type only for a revision/limit."""

    def color_condition_member(self):
        d = policy.load_prepared_decisions()["by_question"]["D12"]
        excepted = set(d["exception_knowledge_ids"])
        henna = {m["knowledge_id"] for m in policy.policy_artifact()["questions"]["D12"]["linked_replies"] if m["product_group"] == "HENNA"}
        for u in self.reg["units"].values():
            if "D12" not in u["policy_links"] or "RESULT_COLOR" in u["aspects"] or not set(u["aspects"]) & {"DURATION", "INTERVAL"}:
                continue
            for m in u["members"]:
                if (ca.QUALIFIER_COLOR_CONDITION in (m.get("scope_qualifiers") or []) and m["knowledge_id"] in henna
                        and m["knowledge_id"] not in excepted and not {f for f in m.get("context_flags") or []
                                                                       if f.startswith("D12_EXCEPTION_") and "_CTX_" not in f}):
                    return u, m
        self.fail("no D12 claim carrying a color-result condition")

    def test_original_claim_is_approved_without_any_typed_text(self):
        p = self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])])
        p.pop("note")
        self.assertEqual(p["expression_source"], ca.EXPRESSION_ORIGINAL)
        self.assertNotIn("approved_statement", p)
        rec = self.ok(p)
        self.assertEqual(rec["approved_expression"]["source"], ca.EXPRESSION_ORIGINAL)
        self.assertIsNone(rec["approved_statement"])
        self.assertTrue(rec["approved_expression"]["original_refs"])
        bad = self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])])
        bad["approved_statement"] = "TEST 다른 문장"
        self.refused(bad, 400, "ORIGINAL_EXPRESSION_HAS_REVISION")

    def test_color_condition_needs_limit_and_a_narrowing_revision(self):
        did = self.k1_d12()
        u, m = self.color_condition_member()
        ref = ca._member_ref(m)
        approved = sorted(set(u["aspects"]) & D12_ASPECTS)
        held = [a for a in u["aspects"] if a not in approved]
        ev = [self.owner("D12", did, approved)]
        mk = lambda **kw: self.body(u["unit_key"], approved=approved, held=held, claim_ref=ref, evidence=ev, **kw)
        self.refused(mk(expression=ca.EXPRESSION_ORIGINAL), 409, "CLAIM_APPROVAL_ORIGINAL_CARRIES_UNAPPROVED_SCOPE")
        if not held:
            r = self.post(mk(decision=ca.APPROVED))
            self.assertIn(_code(r), {"CLAIM_APPROVAL_LIMIT_REQUIRED", "EXPRESSION_SCOPE_UNSPECIFIED"}, r.text)
        p = mk()
        p["approved_statement"] = "붉은 색이 나오면 브라운을 2시간 더 바릅니다"
        self.refused(p, 409, "CLAIM_APPROVAL_REVISION_OUT_OF_SCOPE")
        p = mk()
        p["approved_statement"] = "브라운은 2시간 이상 두면 더 좋습니다"
        self.refused(p, 409, "CLAIM_APPROVAL_REVISION_OUT_OF_SCOPE")
        rec = self.ok(mk())
        self.assertEqual(rec["decision"], ca.APPROVED_WITH_LIMIT)
        self.assertEqual(rec["approved_expression"]["excluded_qualifiers"], [ca.QUALIFIER_COLOR_CONDITION])

    def test_d12_limited_approval_keeps_color_preference_and_required_unapproved(self):
        did = self.k1_d12()
        u, m = self.color_condition_member()
        ref = ca._member_ref(m)
        approved = sorted(set(u["aspects"]) & D12_ASPECTS)
        held = [a for a in u["aspects"] if a not in approved]
        self.assertTrue(approved)
        ev = [self.owner("D12", did, approved)]
        k1_before, k2_before = self.k1_rows_sha(), self.digest()
        usage_before = self.client.get("/reviews/reply-knowledge/ai-usage-status", headers=ADMIN).json()
        others = [k for k in self.reg["units"] if k != u["unit_key"]][:200]
        for modality in ("REQUIRED", "PREFERRED"):
            r = self.post(self.body(u["unit_key"], approved=approved, held=held, claim_ref=ref, evidence=ev, modality=modality))
            self.assertEqual(r.status_code, 409, (modality, r.text))
        r = self.post(self.body(u["unit_key"], approved=["RESULT_COLOR"], held=[a for a in u["aspects"] if a != "RESULT_COLOR"],
                                claim_ref=ref, evidence=[self.owner("D12", did, ["RESULT_COLOR"])]))
        self.assertIn(r.status_code, (400, 409), r.text)
        self.assertEqual(self.records(), [])
        rec = self.ok(self.body(u["unit_key"], approved=approved, held=held, claim_ref=ref, evidence=ev, modality="OPTION"))
        self.assertEqual(rec["decision"], ca.APPROVED_WITH_LIMIT)
        self.assertTrue(set(rec["approved_aspects"]) <= D12_ASPECTS)
        self.assertNotIn("RESULT_COLOR", rec["approved_aspects"])
        self.assertEqual(rec["approved_modalities"], ["OPTION"])
        self.assertEqual(rec["approved_expression"]["excluded_qualifiers"], [ca.QUALIFIER_COLOR_CONDITION])
        self.assertEqual(rec["linked_policy_question_id"], "D12")
        self.assertEqual(len(self.records()), 1)
        self.assertEqual((self.k1_rows_sha(), self.digest()), (k1_before, k2_before))
        self.assertEqual({k: self.state(k) for k in others}, {k: "UNDECIDED" for k in others})
        usage_after = self.client.get("/reviews/reply-knowledge/ai-usage-status", headers=ADMIN).json()
        self.assertEqual((usage_after["review_reply_generation"], usage_after["k6_runtime_connected"]),
                         (usage_before["review_reply_generation"], False))

    def test_revision_may_restate_or_narrow_a_combined_interval_term(self):
        unit = {"values": ["INTERVAL_TERM=SAME_DAY+NEXT_DAY"], "aspects": ["INTERVAL"]}
        ca._check_revision_scope(unit, "레드 헤나 후 브라운 헤나는 당일 또는 다음날 사용할 수 있습니다.", ["INTERVAL"])
        ca._check_revision_scope(unit, "레드 헤나 후 브라운 헤나는 다음날 사용할 수 있습니다.", ["INTERVAL"])
        with self.assertRaises(ca.ApprovalError) as e:
            ca._check_revision_scope(unit, "레드 헤나 후 브라운 헤나는 3일 뒤 사용할 수 있습니다.", ["INTERVAL"])
        self.assertEqual(e.exception.code, "CLAIM_APPROVAL_REVISION_OUT_OF_SCOPE")

    def test_partial_approval_cannot_keep_the_original_sentence(self):
        u = next(x for x in self.reg["units"].values()
                 if set(x["aspects"]) >= {"RATIO", "RESULT_COLOR"} and x["products"] and "UNKNOWN" not in x["products"])
        p = self.body(u["unit_key"], held=["RESULT_COLOR"], expression=ca.EXPRESSION_ORIGINAL)
        r = self.refused(p, 409, "CLAIM_APPROVAL_ORIGINAL_CARRIES_UNAPPROVED_SCOPE")
        self.assertEqual(r.json()["detail"]["detail"]["unapproved_aspects"], ["RESULT_COLOR"])

    def test_list_says_when_only_some_claims_of_a_unit_are_decided(self):
        u = next(x for x in self.reg["units"].values() if len(x["members"]) > 1 and x["members"][0].get("answer_sha256"))
        ref = ca._member_ref(u["members"][0])
        self.ok(self.body(u["unit_key"], ca.HOLD, claim_ref=ref, hold_reason="EVIDENCE_MISSING"))
        kid = u["members"][0]["knowledge_id"]
        row = next(r for r in self.client.get(UNITS, params={"knowledge_id": kid}, headers=ADMIN).json()["items"]
                   if r["unit_key"] == u["unit_key"])
        self.assertEqual((row["approval_state"], row["unit_decided"], row["claims_decided"]), (ca.HOLD, False, 1))

    def test_search_by_bare_number_finds_every_source_kind(self):
        index = self.reg["by_knowledge"]
        qna = next(k for k in index if k.startswith(("customer:", "product:")))
        reply = next(k for k in index if k.startswith("rrk:naver_review:"))
        for kid in (qna, reply):
            number = kid.rsplit(":", 1)[-1]
            self.assertIn(kid, ca.resolve_knowledge_query(self.reg, number))
            self.assertEqual(ca.resolve_knowledge_query(self.reg, kid), [kid])
        self.assertEqual(ca.resolve_knowledge_query(self.reg, reply.removeprefix("rrk:")), [reply])
        self.assertEqual(ca.resolve_knowledge_query(self.reg, "no-such-id"), [])
        number = qna.rsplit(":", 1)[-1]
        r = self.client.get(UNITS, params={"knowledge_id": number}, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["items"])
        self.assertTrue(all(row["focus_knowledge_id"].endswith(":" + number) for row in r.json()["items"]))

    def test_risk_review_is_a_checklist_not_free_text(self):
        t = self.reg["units"][U_TRACE_INCOMPLETE]
        ref = ca._member_ref(t["members"][0])
        p = self.body(U_TRACE_INCOMPLETE, claim_ref=ref, evidence=[self.expert(t["aspects"])])
        p["risk_review"]["CONDITION_NOT_STATED"]["condition_absent"] = False
        r = self.refused(p, 400, "RISK_REVIEW_INCOMPLETE")
        self.assertEqual(r.json()["detail"]["detail"], {"CONDITION_NOT_STATED": ["condition_absent"]})
        p["risk_review"]["CONDITION_NOT_STATED"] = "TEST 확인했습니다"
        self.refused(p, 400, "RISK_REVIEW_INCOMPLETE")
        self.assertEqual(self.records(), [])

    def test_exclude_needs_a_reason_and_revoke_needs_a_note(self):
        p = self.body(U_STORAGE, ca.EXCLUDED, excluded=list(self.reg["units"][U_STORAGE]["aspects"]))
        p.pop("exclusion_reason")
        self.refused(p, 400, "EXCLUSION_REASON_REQUIRED")
        rec = self.ok(self.body(U_STORAGE, ca.EXCLUDED, excluded=list(self.reg["units"][U_STORAGE]["aspects"]),
                                exclusion_reason="CUSTOMER_EXPERIENCE_ONLY"))
        self.assertEqual(rec["exclusion_reason"], "CUSTOMER_EXPERIENCE_ONLY")
        p = self.body(U_STORAGE, ca.REVOKED)
        p["note"] = ""
        self.refused(p, 400, "NOTE_REQUIRED")

    def test_detail_shows_checklists_and_source_status_without_text_when_not_stored(self):
        d = self.detail(U_STORAGE)
        self.assertIn("CONDITION_NOT_STATED", d["review_checklists"])
        self.assertEqual({m["source_excerpt"]["status"] for m in d["members"][:ca.SOURCE_EXCERPT_LIMIT]}, {"SOURCE_NOT_STORED"})
        s = self.client.get(f"{URL}/summary", headers=ADMIN).json()
        self.assertEqual(sum(s["risk_counts"].values()), len(self.reg["units"]))


if __name__ == "__main__":
    unittest.main()
