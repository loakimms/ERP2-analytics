"""Simple review V1: read-only triage over the unchanged claim-approval contract (TEST_ONLY K1/K2 fixtures)."""
import unittest

import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_simple_review as sr
from db import SessionLocal, engine
from test_review_reply_knowledge_claim_approval import (
    ADMIN,
    L_BROWN,
    L_RED,
    MARKETING,
    U_BROWN_PALE,
    U_EFFICACY,
    U_RATIO_2_8,
    U_RATIO_3_7,
    U_RATIO_5_5,
    U_STOP_NARROWED,
    U_STORAGE,
    U_TRACE_INCOMPLETE,
    URL,
    ClaimApprovalApiBase,
    _code,
)

BASE = "/reviews/reply-knowledge/simple-review"


class SimpleReviewTest(ClaimApprovalApiBase):
    def unit(self, unit_key, headers=ADMIN):
        r = self.client.get(f"{BASE}/units/{unit_key}", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ticked(self, simple, request_id):
        p = dict(simple["payload"], request_id=request_id)
        conf = simple["confirmations"]
        if conf["expert_review"]:
            p["expert_review"] = {k: True for k in conf["expert_review"]}
        p["risk_review"] = {c: {i: True for i in items} for c, items in conf["risk_review"].items()}
        return p

    def test_official_entry_with_k2_is_reuse_and_saves_through_the_unchanged_contract(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        s = self.unit(U_RATIO_5_5)["simple"]
        self.assertEqual(s["triage"], sr.REUSE, s)
        self.assertEqual({e["type"] for e in s["payload"]["evidence"]}, {ca.EV_OFFICIAL})
        self.assertEqual(s["confirmations"]["expert_review"], [])
        self.assertTrue(s["check"]["assumed_human_confirmations"])
        if s["confirmations"]["risk_review"]:
            r = self.client.post(URL, json=dict(s["payload"], request_id="sr_unticked"), headers=ADMIN)
            self.assertEqual((r.status_code, _code(r)), (400, "RISK_REVIEW_INCOMPLETE"), r.text)
        r = self.client.post(URL, json=self.ticked(s, "sr_reuse"), headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        rec = r.json()["claim_approval"]
        self.assertEqual(rec["evidence_types"], [ca.EV_OFFICIAL])
        self.assertIsNone(rec["expert_review"])
        queue = self.client.get(f"{BASE}/queue", params={"triage": sr.REUSE, "state": "DECIDED"}, headers=ADMIN).json()
        self.assertIn(U_RATIO_5_5, [x["unit_key"] for x in queue["items"]])

    def test_without_k2_the_same_unit_needs_practice_review_and_the_admin_ticks(self):
        s = self.unit(U_RATIO_5_5)["simple"]
        self.assertNotEqual(s["triage"], sr.REUSE)
        if s["triage"] == sr.PRACTICE:
            self.assertEqual(s["confirmations"]["expert_review"], list(ca.EXPERT_REVIEW_ITEMS))
            r = self.client.post(URL, json=dict(s["payload"], request_id="sr_no_ticks"), headers=ADMIN)
            self.assertEqual((r.status_code, _code(r)), (400, "EXPERT_REVIEW_INCOMPLETE"), r.text)

    def test_high_risk_conflict_and_owner_hold_units_go_to_detailed_review(self):
        for unit_key in (U_RATIO_2_8, U_EFFICACY, U_STOP_NARROWED, U_TRACE_INCOMPLETE, U_RATIO_3_7, U_BROWN_PALE):
            s = self.unit(unit_key)["simple"]
            self.assertEqual(s["triage"], sr.DETAILED, unit_key)
            self.assertIsNone(s["payload"], unit_key)
            self.assertIn(s["suggested_hold_reason"], ca.HOLD_REASONS, unit_key)
        self.assertIn(sr.R_LOCKED_ASPECT, self.unit(U_RATIO_2_8)["simple"]["reasons"])
        self.assertIn(sr.R_BUNDLE_UNTRACEABLE, self.unit(U_TRACE_INCOMPLETE)["simple"]["reasons"])

    def test_triage_endpoints_never_write_and_need_a_knowledge_admin(self):
        before = self.records()
        self.client.get(f"{BASE}/summary", headers=ADMIN)
        for t in sr.TRIAGES:
            r = self.client.get(f"{BASE}/queue", params={"triage": t}, headers=ADMIN)
            self.assertEqual(r.status_code, 200, r.text)
        self.unit(U_RATIO_5_5)
        self.assertEqual(self.records(), before)
        for path in ("/summary", "/queue", f"/units/{U_RATIO_5_5}"):
            self.assertEqual(self.client.get(BASE + path, headers=MARKETING).status_code, 403, path)
        self.assertEqual(self.client.get(f"{BASE}/queue", params={"triage": "X"}, headers=ADMIN).status_code, 400)

    def test_summary_counts_every_unit_once(self):
        s = self.client.get(f"{BASE}/summary", headers=ADMIN).json()
        self.assertEqual(sum(v["undecided"] + v["decided"] for v in s["by_triage"].values()), len(self.reg["units"]))
        self.assertEqual(s["total"], len(self.reg["units"]))

    def test_official_entry_is_never_linked_when_the_value_is_not_matched_exactly(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        with SessionLocal() as db:
            ctx = ca.Context(db)
            records = ca.load_records(db)
            unit = self.reg["units"][U_RATIO_5_5]
            self.assertEqual(sr.triage_unit(ctx, unit, records)["triage"], sr.REUSE)
            for change in ({"values": []}, {"values": ["RATIO=1:9"]}, {"condition_key": "DYE_INSUFFICIENT"}, {"mode": "SEQUENTIAL"}):
                t = sr.triage_unit(ctx, dict(unit, **change), records)
                self.assertNotEqual(t["triage"], sr.REUSE, change)
                self.assertNotIn(ca.EV_OFFICIAL, {e["type"] for e in (t["payload"] or {}).get("evidence") or []}, change)

    def test_a_duration_or_color_on_practice_alone_needs_detailed_review(self):
        with SessionLocal() as db:
            ctx = ca.Context(db)
            records = ca.load_records(db)
            unit = dict(self.reg["units"][U_RATIO_5_5], conflict_status="NONE")
            for aspect in sr.PRACTICE_LOCKED_ASPECTS:
                t = sr.triage_unit(ctx, dict(unit, aspects=[aspect], values=[]), records)
                self.assertEqual((t["triage"], t["reasons"]), (sr.DETAILED, [sr.R_UNAPPROVED_DURATION_COLOR]), aspect)
                self.assertIsNone(t["payload"])

    def keys(self, triage, state):
        q = self.client.get(f"{BASE}/queue", params={"triage": triage, "state": state}, headers=ADMIN).json()
        return [x["unit_key"] for x in q["items"]]

    def test_a_held_claim_blocks_the_bulk_approval_and_stays_undecided(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        unit = self.reg["units"][U_RATIO_5_5]
        claim_ref = ca._member_ref(unit["members"][0])
        self.ok(self.body(U_RATIO_5_5, "HOLD", claim_ref=claim_ref, hold_reason="RISK_REVIEW_PENDING"))
        detail = self.unit(U_RATIO_5_5)
        s = detail["simple"]
        self.assertEqual((s["triage"], s["payload"]), (sr.DETAILED, None))
        self.assertIn(sr.R_CLAIM_DECISION_DIFFERS, s["reasons"])
        self.assertEqual((s["bundle"]["claim_level_decided"], s["bundle"]["claim_level_held_or_excluded"]), (1, 1))
        self.assertEqual(detail["detail"]["state"]["claims_decided"], 1)
        self.assertIn(U_RATIO_5_5, self.keys(sr.DETAILED, "UNDECIDED"))
        self.assertNotIn(U_RATIO_5_5, self.keys(sr.REUSE, "DECIDED"))

    def test_a_same_scope_claim_approval_is_kept_and_the_bulk_record_covers_every_member(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        unit = self.reg["units"][U_RATIO_5_5]
        claim_ref = ca._member_ref(unit["members"][0])
        s = self.unit(U_RATIO_5_5)["simple"]
        claim = dict(self.ticked(s, "sr_claim_same"), target_kind=ca.TARGET_CLAIM, claim_ref=claim_ref, supersedes_record_id=ca.ROOT)
        self.ok(claim)
        detail = self.unit(U_RATIO_5_5)
        s = detail["simple"]
        self.assertEqual(s["triage"], sr.REUSE, s["reasons"])
        self.assertEqual((s["bundle"]["claim_level_same"], s["bundle"]["claim_level_held_or_excluded"]), (1, 0))
        self.assertIn(U_RATIO_5_5, self.keys(sr.REUSE, "UNDECIDED"))
        before = self.records()
        saved = self.ok(self.ticked(s, "sr_unit_after_claim"))
        after = self.records()
        self.assertEqual(len(after), len(before) + 1)
        for rec in before:
            self.assertIn(rec, after)
        self.assertEqual(len(saved["member_claims"]), s["bundle"]["claims_in_record"])
        self.assertEqual(s["bundle"]["claims_in_record"], len(unit["members"]))
        self.assertIn(U_RATIO_5_5, self.keys(sr.REUSE, "DECIDED"))

    def test_members_that_differ_block_the_bulk_approval(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        unit = self.reg["units"][U_RATIO_5_5]
        m0 = unit["members"][0]
        self.assertEqual(sr.member_differences(dict(unit, members=[dict(m0, assertion_role="COMPANY_GUIDANCE"),
                                                                   dict(m0, assertion_role=ca.UNSPECIFIED)]), {}), [])
        changes = {
            "ASSERTION_ROLE": [dict(m0, assertion_role="COMPANY_GUIDANCE"), dict(m0, assertion_role="CUSTOMER_EXPERIENCE_ECHO")],
            "CONDITION": [dict(m0, condition={"status": "NOT_STATED"}), dict(m0, condition={"status": "RESTORED"})],
            "TRACE": [dict(m0), dict(m0, answer_sha256=None)],
            "MEMBER_RISK": [dict(m0), dict(m0, context_flags=["EFFICACY_EXPRESSION"])],
        }
        with SessionLocal() as db:
            ctx = ca.Context(db)
            records = ca.load_records(db)
            self.assertEqual(sr.triage_unit(ctx, unit, records)["triage"], sr.REUSE)
            for kind, members in changes.items():
                t = sr.triage_unit(ctx, dict(unit, members=members), records, {})
                self.assertEqual(t["triage"], sr.DETAILED, kind)
                self.assertIn(sr.R_BUNDLE_MIXED, t["reasons"], kind)
                self.assertIn(kind, t["bundle"]["member_differences"], kind)
            admin = {"k1": {"products": ["A"]}, "k2": {"products": ["B"]}}
            t = sr.triage_unit(ctx, dict(unit, members=[dict(m0, claim_keys=["k1"]), dict(m0, claim_keys=["k2"])]), records, admin)
            self.assertIn("PRODUCTS", t["bundle"]["member_differences"])

    def from_groups(self, simple, ticked, request_id):
        conf = simple["confirmations"]
        expert = {k: False for k in conf["expert_review"]}
        risk = {c: {i: False for i in items} for c, items in conf["risk_review"].items()}
        for g in conf["groups"]:
            for c in g["covers"]:
                if c["kind"] == "expert":
                    expert[c["item"]] = g["id"] in ticked
                else:
                    risk[c["code"]][c["item"]] = g["id"] in ticked
        p = dict(simple["payload"], request_id=request_id, risk_review=risk)
        if expert:
            p["expert_review"] = expert
        return p

    def test_confirmation_groups_cover_every_required_field_exactly_once(self):
        for with_k2 in (False, True):
            if with_k2:
                self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
            s = self.unit(U_RATIO_5_5)["simple"]
            if s["triage"] == sr.DETAILED:
                continue
            conf = s["confirmations"]
            required = [("expert", None, k) for k in conf["expert_review"]] + [
                ("risk", c, i) for c, items in conf["risk_review"].items() for i in items]
            covered = [(x["kind"], x.get("code"), x["item"]) for g in conf["groups"] for x in g["covers"]]
            self.assertEqual(sorted(covered, key=str), sorted(required, key=str))
            self.assertEqual(len(covered), len(set(covered)))
            ids = [g["id"] for g in conf["groups"]]
            ok = self.client.post(URL + "/verify", json=self.from_groups(s, set(ids), f"sr_g_all_{with_k2}"), headers=ADMIN).json()
            self.assertTrue(ok["ok"], ok)
            for gid in ids:
                r = self.client.post(URL + "/verify", json=self.from_groups(s, set(ids) - {gid}, f"sr_g_{gid}"), headers=ADMIN)
                self.assertFalse(r.status_code == 200 and r.json().get("ok"), gid)

    def test_only_identical_or_fully_stated_items_share_a_tick(self):
        conf = {"expert_review": list(ca.EXPERT_REVIEW_ITEMS),
                "risk_review": {"CONDITION_NOT_STATED": ["source_context", "products", "usage_step", "condition_absent", "evidence_basis", "conflict_safety"],
                                "SEQUENCE_INTERVAL": ["source_context", "sequence_order", "interval_value", "evidence_basis"]}}
        practice = sr.confirmation_groups(conf, [{"type": ca.EV_EXPERT, "aspects": ["RATIO"]}])
        mixed = sr.confirmation_groups(conf, [{"type": ca.EV_OFFICIAL, "aspects": ["RATIO"]}, {"type": ca.EV_EXPERT, "aspects": ["INTERVAL"]}])
        by = {g["id"]: g for g in practice}
        self.assertEqual(by["risk:source_context"]["merge"], sr.MERGE_IDENTICAL)
        self.assertEqual(len(by["risk:source_context"]["covers"]), 2)
        self.assertEqual(by["combined:evidence_basis"]["merge"], sr.MERGE_COMBINED)
        self.assertIn({"kind": "expert", "item": "basis"}, by["combined:evidence_basis"]["covers"])
        self.assertIn({"kind": "expert", "item": "conflict"}, by["combined:conflict_safety"]["covers"])
        for k in ("safety", "consistency"):
            self.assertIn(f"expert:{k}", by)
            self.assertEqual(by[f"expert:{k}"]["covers"], [{"kind": "expert", "item": k}])
        self.assertEqual(len(practice), 10)
        mixed_by = {g["id"]: g for g in mixed}
        self.assertIn("expert:basis", mixed_by)
        self.assertIn("risk:evidence_basis", mixed_by)
        self.assertNotIn("combined:evidence_basis", mixed_by)

    def test_dry_run_assumption_is_not_stored(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        with SessionLocal() as db:
            ctx = ca.Context(db)
            t = sr.triage_unit(ctx, self.reg["units"][U_RATIO_5_5], ca.load_records(db))
        self.assertNotIn("risk_review", t["payload"])
        self.assertNotIn("expert_review", t["payload"])


class BoardTest(ClaimApprovalApiBase):
    """One-flow board: four statuses (+ excluded) from stored unit-level records and the triage; never writes."""

    unit = SimpleReviewTest.unit

    def board(self):
        r = self.client.get(f"{BASE}/board", headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def items(self, status, hold_kind=None, limit=100):
        params = {"status": status, "limit": limit} | ({"hold_kind": hold_kind} if hold_kind else {})
        r = self.client.get(f"{BASE}/board/items", params=params, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def status_of(self, unit_key):
        return self.unit(unit_key)["board"]

    def test_every_unit_has_exactly_one_status_and_reading_never_writes(self):
        before = self.records()
        b = self.board()
        cards = b["cards"]
        self.assertEqual(sum(cards[s]["units"] for s in sr.BOARD_STATUSES), len(self.reg["units"]))
        self.assertEqual(b["total_units"], len(self.reg["units"]))
        self.assertEqual(sum(cards[sr.ST_HOLD]["by_kind"].values()), cards[sr.ST_HOLD]["units"])
        self.assertEqual((cards[sr.ST_VERIFIED]["units"], cards[sr.ST_REVIEW]["units"]), (0, 0))
        self.assertTrue(b["decisions_known"])
        for s in sr.BOARD_STATUSES:
            self.items(s)
        self.assertEqual(self.records(), before)

    def test_pending_is_only_what_the_existing_checks_accept(self):
        pending = {i["unit_key"]: i for i in self.items(sr.ST_PENDING)["items"]}
        self.assertTrue(pending)
        self.assertTrue(all(i["triage"] in (sr.REUSE, sr.PRACTICE) for i in pending.values()))
        for unit_key in (U_RATIO_2_8, U_EFFICACY, U_TRACE_INCOMPLETE, U_RATIO_3_7):
            self.assertNotIn(unit_key, pending)
            self.assertEqual(self.status_of(unit_key)["status"], sr.ST_HOLD, unit_key)
        self.assertEqual(self.status_of(U_RATIO_2_8)["hold_kind"], sr.HOLD_BLOCKED)
        self.assertEqual(self.status_of(U_TRACE_INCOMPLETE)["hold_kind"], sr.HOLD_JUDGEMENT)

    def test_statuses_follow_stored_unit_records(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        self.assertEqual(self.status_of(U_STORAGE)["status"], sr.ST_PENDING)
        self.ok(self.body(U_STORAGE, evidence=[self.expert(["STORAGE"])]))
        self.ok(self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])]))
        self.ok(self.body(U_RATIO_3_7, ca.HOLD, hold_reason="EVIDENCE_MISSING"))
        self.ok(self.body(U_EFFICACY, ca.EXCLUDED, exclusion_reason="OUTSIDE_SCOPE"))
        self.assertEqual(self.status_of(U_STORAGE), {"status": sr.ST_VERIFIED, "hold_kind": None, "decisions_known": True})
        self.assertEqual(self.status_of(U_RATIO_3_7)["hold_kind"], sr.HOLD_ADMIN)
        self.assertEqual(self.status_of(U_EFFICACY)["status"], sr.ST_EXCLUDED)
        verified = [i["unit_key"] for i in self.items(sr.ST_VERIFIED)["items"]]
        self.assertEqual(sorted(verified), sorted([U_STORAGE, U_RATIO_5_5]))
        self.assertNotIn(U_STORAGE, [i["unit_key"] for i in self.items(sr.ST_PENDING)["items"]])
        self.assertEqual([i["unit_key"] for i in self.items(sr.ST_HOLD, sr.HOLD_ADMIN)["items"]], [U_RATIO_3_7])
        # an approval whose source reply changed needs a new judgement; the stored record is unchanged
        kid = self.reg["units"][U_RATIO_5_5]["members"][0]["knowledge_id"]
        self.hashes[kid] = "f" * 64
        self.assertEqual(self.status_of(U_RATIO_5_5)["status"], sr.ST_REVIEW)
        b = self.board()["cards"]
        self.assertEqual((b[sr.ST_VERIFIED]["units"], b[sr.ST_REVIEW]["units"], b[sr.ST_EXCLUDED]["units"]), (1, 1, 1))
        self.assertEqual(b[sr.ST_HOLD]["by_kind"][sr.HOLD_ADMIN], 1)
        self.assertEqual(len(self.records()), 4)

    def test_a_claim_level_decision_alone_never_counts_as_verified(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        unit = self.reg["units"][U_RATIO_5_5]
        self.ok(self.body(U_RATIO_5_5, claim_ref=ca._member_ref(unit["members"][0]),
                          evidence=[self.official("html:ratio:red_brown", ["RATIO"])]))
        self.assertNotEqual(self.status_of(U_RATIO_5_5)["status"], sr.ST_VERIFIED)
        self.assertEqual(self.board()["cards"][sr.ST_VERIFIED]["units"], 0)

    def test_missing_store_is_not_counted_as_zero(self):
        ca.ReviewReplyKnowledgeClaimApproval.__table__.drop(engine, checkfirst=True)
        self.addCleanup(ca.migrate_claim_approval, engine)
        b = self.board()
        self.assertFalse(b["decisions_known"])
        for s in sr.RECORD_STATUSES:
            self.assertIsNone(b["cards"][s], s)
        self.assertIsNone(b["cards"][sr.ST_HOLD]["by_kind"][sr.HOLD_ADMIN])
        self.assertGreater(b["cards"][sr.ST_PENDING]["units"], 0)
        self.assertIsNone(self.items(sr.ST_VERIFIED)["total"])
        self.assertIsNone(self.items(sr.ST_HOLD, sr.HOLD_ADMIN)["total"])
        self.assertFalse(self.status_of(U_STORAGE)["decisions_known"])

    def test_held_units_carry_a_display_class_and_the_board_states_its_basis(self):
        before = self.records()
        b = self.board()
        hold = b["cards"][sr.ST_HOLD]
        self.assertEqual(set(hold["by_kind"]), set(sr.HOLD_KINDS))
        self.assertEqual(sum(hold["detail"][sr.HOLD_NON_CLAIM].values()), hold["by_kind"][sr.HOLD_NON_CLAIM])
        self.assertEqual(b["basis"]["source"], "RUNTIME_RULES")
        self.assertTrue(b["basis"]["computed_at"])
        for kind in sr.HOLD_KINDS:
            listed = self.items(sr.ST_HOLD, kind)
            if kind != sr.HOLD_ADMIN:
                self.assertEqual(listed["total"], hold["by_kind"][kind], kind)
            for i in listed["items"]:
                self.assertEqual(i["hold_kind"], kind)
                if kind != sr.HOLD_ADMIN:
                    self.assertEqual(sr._CLASS_HOLD_KIND[i["board_class"]["class"]], kind)
        self.assertEqual(self.records(), before)

    def test_board_is_admin_only_and_filters_are_checked(self):
        for path in ("/board", "/board/items"):
            self.assertEqual(self.client.get(BASE + path, headers=MARKETING).status_code, 403, path)
            self.assertEqual(self.client.get(BASE + path).status_code, 401, path)
        for params in ({"status": "X"}, {"status": sr.ST_PENDING, "hold_kind": sr.HOLD_ADMIN}, {"status": sr.ST_HOLD, "hold_kind": "X"}):
            self.assertEqual(self.client.get(f"{BASE}/board/items", params=params, headers=ADMIN).status_code, 400, params)


class AnalysisSnapshotTest(ClaimApprovalApiBase):
    """Offline analysis counts: read-only, bound to the registry content, never a board status or approval."""

    def bundled_registry(self):
        reg = ca.load_unit_registry(ca.SOURCES_DIR / ca.REGISTRY_FILE)
        self.assertTrue(reg["available"])
        return reg

    def test_bundled_snapshot_matches_the_bundled_registry_and_is_never_an_approval(self):
        s = sr.analysis_snapshot(self.bundled_registry())
        self.assertTrue(s["available"], s)
        self.assertFalse(s["runtime_connected"])
        self.assertFalse(s["is_approval"])
        self.assertEqual(sum(c["units"] for c in s["classes"]), s["total_units"])
        self.assertEqual(s["total_units"], len(self.bundled_registry()["units"]))
        self.assertEqual([c["id"] for c in s["classes"]], ["1_OFFICIAL_EVIDENCE_LINKED", "2_PRACTICE_AUTO_CANDIDATE",
                                                          "4_REAL_CONFLICT_OWNER", "5_HIGH_RISK_SCOPE_DECISION",
                                                          "3_EVIDENCE_LACKING", "6_NOT_KNOWLEDGE"])

    def test_counts_are_withheld_when_the_registry_changed_or_the_file_is_unusable(self):
        reg = self.bundled_registry() | {"content_sha256": "0" * 64}
        s = sr.analysis_snapshot(reg)
        self.assertFalse(s["available"])
        self.assertEqual(s["reason"], "REGISTRY_CHANGED")
        self.assertNotIn("classes", s)
        self.assertEqual(sr.analysis_snapshot(self.bundled_registry(), ca.SOURCES_DIR / "missing.json")["reason"],
                         "SNAPSHOT_UNAVAILABLE")

    def test_endpoint_is_admin_only_and_reading_never_writes(self):
        before = self.records()
        r = self.client.get(f"{BASE}/analysis-snapshot", headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["is_approval"])
        self.assertEqual(self.client.get(f"{BASE}/analysis-snapshot", headers=MARKETING).status_code, 403)
        self.assertEqual(self.client.get(f"{BASE}/analysis-snapshot").status_code, 401)
        self.assertEqual(self.records(), before)


if __name__ == "__main__":
    unittest.main()
