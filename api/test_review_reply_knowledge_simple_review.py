"""Simple review V1: read-only triage over the unchanged claim-approval contract (TEST_ONLY K1/K2 fixtures)."""
import unittest
from unittest import mock

import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_conflict_check as cc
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

    def without_conflict(self):
        """The 5:5 fixture unit has an unconditioned 3:7 peer that no guide entry states, so the conflict check holds
        it; tests of the K2 save contract set the conflict result aside."""
        p = mock.patch.object(sr.conflict_check, "assess", lambda ctx, unit: {"status": cc.NONE, "candidate": False, "peers": []})
        p.start()
        self.addCleanup(p.stop)

    def test_official_entry_with_k2_is_reuse_and_saves_through_the_unchanged_contract(self):
        self.without_conflict()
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
        # Owner 2026-12-09: the sample color is no longer locked; the admin judges the color (no official basis)
        self.assertIn(sr.R_UNAPPROVED_DURATION_COLOR, self.unit(U_RATIO_2_8)["simple"]["reasons"])
        self.assertIn(sr.R_LOCKED_ASPECT, self.unit(U_BROWN_PALE)["simple"]["reasons"])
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
        self.without_conflict()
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
        self.without_conflict()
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
        self.without_conflict()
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
        self.without_conflict()
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        with SessionLocal() as db:
            ctx = ca.Context(db)
            t = sr.triage_unit(ctx, self.reg["units"][U_RATIO_5_5], ca.load_records(db))
        self.assertNotIn("risk_review", t["payload"])
        self.assertNotIn("expert_review", t["payload"])

    def test_a_linked_official_entry_does_not_skip_the_conflict_check(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        with SessionLocal() as db:
            ctx = ca.Context(db)
            t = sr.triage_unit(ctx, self.reg["units"][U_RATIO_5_5], ca.load_records(db))
        self.assertEqual(t["triage"], sr.DETAILED)
        self.assertTrue(set(t["reasons"]) & {sr.R_CONFLICT_CANDIDATE, sr.R_CONFLICT_SUBSTANTIVE}, t["reasons"])
        self.assertIsNone(t["payload"])
        self.assertEqual([e["entry_key"] for e in t["linked_evidence"]], ["html:ratio:red_brown"])
        self.assertTrue(t["conflict"]["candidate"])
        self.assertIn(t["conflict"]["status"], cc.BLOCKING)

    def test_a_peer_ratio_written_in_a_usable_guide_entry_is_an_official_variant(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        self.k2("html:ratio:natural_brown", [L_RED, L_BROWN])
        with SessionLocal() as db:
            ctx = ca.Context(db)
            peers = cc.assess(ctx, self.reg["units"][U_RATIO_5_5])["peers"]
        by_value = {tuple(p["values"]): p for p in peers}
        self.assertEqual(by_value[("RED:BROWN=1:4",)]["basis"], "OFFICIAL_VARIANT")
        self.assertEqual(by_value[("RED:BROWN=1:4",)]["status"], cc.PEER_AGREES)
        self.assertIn(by_value[("RED:BROWN=3:7",)]["status"], cc.BLOCKING)

    def test_value_roles_read_the_wording_next_to_the_number(self):
        self.assertEqual(cc.value_roles("HOURS=48", ["레드로 염색하신 후 48시간 안에 해주셔야 진한 갈색으로"]), [cc.ROLE_INTERVAL_WINDOW])
        self.assertEqual(cc.value_roles("HOURS=4", ["레드 2시간 후 바로 브라운 2시간까지, 총 4시간 동안"]), [cc.ROLE_TOTAL])
        self.assertEqual(cc.value_roles("DAYS=2-3", ["색상은 2~3일 정도 자리를 잡고 연하시면"]), [cc.ROLE_SETTLING])
        self.assertEqual(cc.value_roles("HOURS=3", ["그 후에 브라운 2시간~길게는 3시간까지"]), [cc.ROLE_SAME_KIND])
        self.assertEqual(cc.value_roles("HOURS=48", ["48시간 안에 하시고, 48시간 두셔도 됩니다"]), [cc.ROLE_INTERVAL_WINDOW, cc.ROLE_SAME_KIND])
        self.assertIsNone(cc.value_roles("HOURS=2-3", ["2시간~길게는 3시간"]))
        self.assertIsNone(cc.value_pattern("RED:BROWN=1:4"))

    def duration_pair(self, peer_values, peer_text):
        base = self.reg["units"][U_RATIO_5_5]
        m0 = base["members"][0]
        unit = dict(base, unit_key="uA", claim_type="USAGE_DURATION", aspects=["DURATION"], values=["HOURS=2"],
                    conflict_status="CONFLICT_CANDIDATE", conflict_topic_key="t:test")
        peer = dict(unit, unit_key="uB", values=peer_values, members=[dict(m0, knowledge_id="kB")])
        texts = {ca._member_ref(m): {"status": "OK", "text": peer_text} for m in peer["members"]}
        return unit, peer, texts

    def conflict_of(self, unit, peer, texts):
        with SessionLocal() as db:
            ctx = ca.Context(db)
            ctx.registry = dict(ctx.registry, units={"uA": unit, "uB": peer})
            with mock.patch.object(ca, "source_excerpts", lambda db, members: {k: v for k, v in texts.items()}):
                return cc.assess(ctx, unit)

    def test_only_a_same_kind_differing_value_is_a_substantive_conflict(self):
        unit, peer, texts = self.duration_pair(["HOURS=48"], "레드 후 최대 48시간 안에 해주셔야 브라운이 본연의 색을")
        self.assertEqual(self.conflict_of(unit, peer, texts)["status"], cc.NOT_SUBSTANTIVE)
        unit, peer, texts = self.duration_pair(["HOURS=2", "HOURS=3"], "레드 2시간~길게는 3시간까지")
        # Owner 2026-12-09: henna time is at least 2 hours, 2-3 hours by person; 2 h vs 3 h is not a conflict
        self.assertEqual(self.conflict_of(unit, peer, texts)["status"], cc.NOT_SUBSTANTIVE)
        unit, peer, texts = self.duration_pair(["HOURS=4"], "레드 4시간 이상 두셔야 합니다")
        self.assertEqual(self.conflict_of(unit, peer, texts)["status"], cc.SUBSTANTIVE)
        unit, peer, texts = self.duration_pair(["HOURS=4"], "레드 4시간 이상 두셔야 합니다")
        self.assertEqual(self.conflict_of(unit, peer, {})["status"], cc.UNVERIFIED)
        self.assertEqual(self.conflict_of(dict(unit, conflict_status="NONE"), peer, texts)["status"], cc.NONE)

    def test_an_unextracted_result_color_is_held_apart_from_the_linked_aspects(self):
        self.without_conflict()
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        unit = self.reg["units"][U_RATIO_5_5]
        colored = {ca._member_ref(m): {"status": "OK", "text": "섞어 쓰시면 진한 갈색으로 염색이 잘 되실 거 같습니다"} for m in unit["members"][:1]}
        with SessionLocal() as db:
            ctx = ca.Context(db)
            records = ca.load_records(db)
            self.assertEqual(sr.triage_unit(ctx, unit, records)["triage"], sr.REUSE)
            with mock.patch.object(ca, "source_excerpts", lambda db, members: colored):
                t = sr.triage_unit(ctx, unit, records)
        self.assertEqual((t["triage"], t["reasons"]), (sr.DETAILED, [sr.R_UNEXTRACTED_COLOR]))
        self.assertEqual(t["separate_review"], {"claim": "RESULT_COLOR", "member_refs": list(colored)})
        self.assertEqual([e["entry_key"] for e in t["linked_evidence"]], ["html:ratio:red_brown"])
        self.assertIsNone(t["payload"])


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
        # Owner 2026-12-09: a sample-color sentence needs the admin's judgement, it is not blocked
        self.assertEqual(self.status_of(U_RATIO_2_8)["hold_kind"], sr.HOLD_JUDGEMENT)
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


class BoardGroupTest(ClaimApprovalApiBase):
    """Held units browsed by cause / product family / claim type: a list filter only, never a group decision."""

    items = BoardTest.items

    def groups(self, hold_kind):
        r = self.client.get(f"{BASE}/board/groups", params={"hold_kind": hold_kind, "limit": 200}, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_groups_partition_each_held_list_and_filter_it_exactly(self):
        before = self.records()
        for kind in (sr.HOLD_SCOPE, sr.HOLD_JUDGEMENT, sr.HOLD_BLOCKED, sr.HOLD_NON_CLAIM):
            g = self.groups(kind)
            listed = self.items(sr.ST_HOLD, kind)
            self.assertFalse(g["group_decision"])
            self.assertEqual(g["total_units"], listed["total"], kind)
            self.assertEqual(len({x["group_key"] for x in g["groups"]}), g["total_groups"], kind)
            filtered_total = 0
            for grp in g["groups"]:
                r = self.client.get(f"{BASE}/board/items", headers=ADMIN,
                                    params={"status": sr.ST_HOLD, "hold_kind": kind, "group": grp["group_key"], "limit": 100})
                self.assertEqual(r.status_code, 200, r.text)
                body = r.json()
                self.assertEqual(body["total"], grp["units"], grp)
                for i in body["items"]:
                    self.assertEqual(i["hold_kind"], kind)
                    self.assertEqual(sr.board_group(i, kind)["group_key"], grp["group_key"])
                    self.assertEqual(i["claim_type"], grp["claim_type"])
                filtered_total += body["total"]
            self.assertEqual(filtered_total, listed["total"], kind)
        self.assertEqual(self.records(), before)

    def test_unknown_group_lists_nothing_and_filters_are_checked(self):
        r = self.client.get(f"{BASE}/board/items", headers=ADMIN, params={"status": sr.ST_HOLD, "hold_kind": sr.HOLD_SCOPE, "group": "bg1:none"})
        self.assertEqual((r.status_code, r.json()["total"]), (200, 0))
        for params in ({"status": sr.ST_PENDING, "hold_kind": sr.HOLD_SCOPE}, {"hold_kind": sr.HOLD_ADMIN}, {}, {"hold_kind": "X"}):
            self.assertEqual(self.client.get(f"{BASE}/board/groups", params=params, headers=ADMIN).status_code, 400, params)
        self.assertEqual(self.client.get(f"{BASE}/board/groups", params={"hold_kind": sr.HOLD_SCOPE}, headers=MARKETING).status_code, 403)
        self.assertEqual(self.client.get(f"{BASE}/board/groups", params={"hold_kind": sr.HOLD_SCOPE}).status_code, 401)

    def test_group_identity_is_cause_family_and_claim_type(self):
        row = {"triage": sr.DETAILED, "reasons": [sr.R_LOCKED_ASPECT], "claim_type": "SAFETY_CAUTION",
               "board_class": {"class": "SCOPE", "scope_basis": ["PRODUCT_FAMILY_ONLY"], "listing_families": {"FAM_HENNA_POWDER": 2}}}
        g = sr.board_group(row, sr.HOLD_SCOPE)
        self.assertEqual((g["cause"], g["families"], g["claim_type"]), ("PRODUCT_FAMILY_ONLY", ["FAM_HENNA_POWDER"], "SAFETY_CAUTION"))
        for change in ({"claim_type": "OTHER_INFO"},
                       {"board_class": dict(row["board_class"], listing_families={"FAM_HERB_HAIRPACK": 1})},
                       {"board_class": dict(row["board_class"], scope_basis=["CONDITION_UNRESOLVED"])}):
            self.assertNotEqual(sr.board_group(dict(row, **change), sr.HOLD_SCOPE)["group_key"], g["group_key"], change)


class ReviewViewTest(ClaimApprovalApiBase):
    """Review card facts: read-only, shown beside the unchanged ticks; machine checks never replace one."""

    unit = SimpleReviewTest.unit

    def test_unit_response_adds_read_only_facts_and_keeps_the_ticks_and_payload(self):
        before = self.records()
        body = self.unit(U_RATIO_5_5)
        view = body["review_view"]
        self.assertFalse(view["machine_checks"]["replaces_admin_ticks"])
        self.assertIn(view["machine_checks"]["products"]["verdict"], (sr.MACHINE_CONFIRMED, sr.MACHINE_NEEDS_PERSON))
        with SessionLocal() as db:
            ctx = ca.Context(db)
            expected = sr.triage_unit(ctx, self.reg["units"][U_RATIO_5_5], ca.load_records(db))
        self.assertEqual(body["simple"]["confirmations"], expected["confirmations"])
        self.assertEqual(body["simple"]["payload"], expected["payload"])
        self.assertEqual(self.records(), before)

    def test_product_check_confirms_only_when_every_signal_agrees(self):
        base = {"products": ["P_HENNA_RED"], "n0_products": ["P_HENNA_RED"],
                "product_scope": {"status": "RESOLVED", "listing_ids": ["L_HENNA_SINGLE"], "listing_candidates": []},
                "members": [{"listing_id": "L_HENNA_SINGLE"}, {"listing_id": "L_HENNA_SINGLE"}]}
        self.assertEqual(sr.machine_product_check(base, [])["verdict"], sr.MACHINE_CONFIRMED)
        cases = {
            "SCOPE_FAMILY_ONLY": dict(base, product_scope=dict(base["product_scope"], status="FAMILY_ONLY")),
            "PRODUCT_NOT_SPECIFIC": dict(base, products=["FAM_HENNA_POWDER"], n0_products=[]),
            "MULTIPLE_LISTING_CANDIDATES": dict(base, product_scope=dict(base["product_scope"], listing_candidates=["a", "b"])),
            "MEMBERS_FROM_DIFFERENT_LISTINGS": dict(base, members=[{"listing_id": "L_HENNA_SINGLE"}, {"listing_id": "L_HENNA_BUNDLE_2"}]),
            "TEXT_PRODUCTS_DIFFER_FROM_SCOPE": dict(base, n0_products=["P_HENNA_BROWN"]),
        }
        for reason, unit in cases.items():
            out = sr.machine_product_check(unit, [])
            self.assertEqual(out["verdict"], sr.MACHINE_NEEDS_PERSON, reason)
            self.assertIn(reason, out["reasons"], reason)
        self.assertIn("MEMBER_PRODUCT_DIFFERENCE", sr.machine_product_check(base, ["PRODUCTS"])["reasons"])

    def test_official_check_is_exact_only_when_the_value_is_written(self):
        with SessionLocal() as db:
            ctx = ca.Context(db)
            unit = self.reg["units"][U_RATIO_5_5]
            self.assertEqual(sr.machine_official_check(ctx, unit)["verdict"], sr.OFFICIAL_EXACT)
            self.assertEqual(sr.machine_official_check(ctx, dict(unit, values=[]))["verdict"], sr.OFFICIAL_NO_VALUE)
            for change in ({"values": ["RATIO=1:9"]}, {"condition_key": "DYE_INSUFFICIENT"}, {"mode": "SEQUENTIAL"}):
                self.assertNotEqual(sr.machine_official_check(ctx, dict(unit, **change))["verdict"], sr.OFFICIAL_EXACT, change)

    def test_same_fact_lists_identical_signatures_and_their_unit_decisions_only(self):
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        self.ok(self.body(U_RATIO_5_5, evidence=[self.official("html:ratio:red_brown", ["RATIO"])]))
        with SessionLocal() as db:
            ctx = ca.Context(db)
            records = ca.load_records(db)
            unit = self.reg["units"][U_RATIO_5_5]
            clone = dict(unit, unit_key="au1:clone")
            ctx.registry = dict(ctx.registry, units=dict(ctx.registry["units"], **{"au1:clone": clone}))
            seen = sr.same_fact_units(ctx, clone, records)
            self.assertGreaterEqual(seen["units"], 1)
            self.assertIn(U_RATIO_5_5, [d["unit_key"] for d in seen["decided"]])
            self.assertTrue(seen["decisions_known"])
            self.assertFalse(sr.same_fact_units(ctx, clone, None)["decisions_known"])
            self.assertEqual(sr.same_fact_units(ctx, clone, None)["decided"], [])
            other = dict(clone, unit_key="au1:other", values=["RATIO=1:9"])
            self.assertNotIn(U_RATIO_5_5, [d["unit_key"] for d in sr.same_fact_units(ctx, other, records)["decided"]])

    def test_conflict_peers_state_another_value_or_color(self):
        conflicted = [u for u in self.reg["units"].values() if u.get("conflict_status") == "CONFLICT_CANDIDATE"]
        self.assertTrue(conflicted)
        with SessionLocal() as db:
            ctx = ca.Context(db)
            for unit in conflicted:
                view = sr.conflict_peer_view(ctx, unit)
                self.assertLessEqual(len(view["shown"]), sr.CONFLICT_PEERS_SHOWN)
                for p in view["shown"]:
                    peer = ctx.registry["units"][p["unit_key"]]
                    self.assertEqual(peer["conflict_topic_key"], unit["conflict_topic_key"])
                    self.assertNotEqual((set(peer.get("values") or []), set(peer.get("result_colors") or [])),
                                        (set(unit.get("values") or []), set(unit.get("result_colors") or [])))
            calm = dict(conflicted[0], conflict_status="NONE")
            self.assertEqual(sr.conflict_peer_view(ctx, calm), {"total": 0, "shown": []})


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
