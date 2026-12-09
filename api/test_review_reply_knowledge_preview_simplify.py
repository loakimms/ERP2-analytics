"""Isolated-preview review simplification (Owner 2026-11-23 A안): machine product check and one-click reuse."""
import os
import unittest
from unittest import mock

import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_conflict_check as cc
import review_reply_knowledge_simple_review as sr
from db import SessionLocal
from test_review_reply_knowledge_claim_approval import ADMIN, L_BROWN, L_RED, U_RATIO_5_5, URL, ClaimApprovalApiBase, _code

BASE = "/reviews/reply-knowledge/simple-review"
PRODUCT_CODE = "CONDITION_NOT_STATED"


class PreviewSimplifyBase(ClaimApprovalApiBase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(sr.conflict_check, "assess", lambda ctx, unit: {"status": cc.NONE, "candidate": False, "peers": []})
        p.start()
        self.addCleanup(p.stop)
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])

    def review_codes(self, codes):
        p = mock.patch.object(ca.risk_module, "review_required_codes", lambda risk: list(codes))
        p.start()
        self.addCleanup(p.stop)

    def machine(self, verdict):
        p = mock.patch.object(sr, "machine_product_check", lambda unit, differences: {"verdict": verdict, "reasons": [], "listing_ids": []})
        p.start()
        self.addCleanup(p.stop)

    def flag(self, on=True):
        env = mock.patch.dict(os.environ, {ca.PREVIEW_SIMPLIFY_ENV: "1" if on else "0"})
        env.start()
        self.addCleanup(env.stop)

    def simple(self, unit_key=U_RATIO_5_5):
        r = self.client.get(f"{BASE}/units/{unit_key}", headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    @staticmethod
    def ticked(s, request_id):
        p = dict(s["payload"], request_id=request_id)
        conf = s["confirmations"]
        if conf["expert_review"]:
            p["expert_review"] = {k: True for k in conf["expert_review"]}
        p["risk_review"] = {c: {i: True for i in items} for c, items in conf["risk_review"].items()}
        return p


class MachineProductCheckTest(PreviewSimplifyBase):
    def test_without_the_flag_products_stays_a_human_tick(self):
        self.review_codes([PRODUCT_CODE])
        self.machine(sr.MACHINE_CONFIRMED)
        s = self.simple()["simple"]
        self.assertIn("products", s["confirmations"]["risk_review"][PRODUCT_CODE])
        self.assertEqual(s["confirmations"]["machine_confirmed"], [])
        body = self.ticked(s, "pv_off")
        body["risk_review"][PRODUCT_CODE]["products"] = False
        r = self.client.post(URL, json=body, headers=ADMIN)
        self.assertEqual((r.status_code, _code(r)), (400, "RISK_REVIEW_INCOMPLETE"), r.text)

    def test_flag_on_an_isolated_db_settles_products_by_the_machine_check(self):
        self.flag()
        self.review_codes([PRODUCT_CODE])
        self.machine(sr.MACHINE_CONFIRMED)
        s = self.simple()["simple"]
        self.assertNotIn("products", s["confirmations"]["risk_review"][PRODUCT_CODE])
        self.assertEqual(s["confirmations"]["machine_confirmed"], ["products"])
        self.assertNotIn("risk:products", [g["id"] for g in s["confirmations"]["groups"]])
        r = self.client.post(URL, json=self.ticked(s, "pv_on"), headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        rr = r.json()["claim_approval"]["risk_review"]
        self.assertNotIn("products", rr[PRODUCT_CODE])
        self.assertEqual(rr[ca.MACHINE_CONFIRMED_KEY], {"items": ["products"], "check": "machine_product_check"})

    def test_a_product_check_that_needs_a_person_keeps_the_tick(self):
        self.flag()
        self.review_codes([PRODUCT_CODE])
        self.machine(sr.MACHINE_NEEDS_PERSON)
        s = self.simple()["simple"]
        self.assertIn("products", s["confirmations"]["risk_review"][PRODUCT_CODE])
        body = self.ticked(s, "pv_person")
        body["risk_review"][PRODUCT_CODE]["products"] = False
        r = self.client.post(URL, json=body, headers=ADMIN)
        self.assertEqual((r.status_code, _code(r)), (400, "RISK_REVIEW_INCOMPLETE"), r.text)

    def test_the_flag_is_ignored_outside_an_isolated_database(self):
        self.flag()
        with SessionLocal() as db:
            self.assertTrue(ca.preview_simplify_enabled(db))
            with mock.patch.dict(os.environ, {ca.ENVIRONMENT_ENV: "LOCAL"}):
                self.assertFalse(ca.preview_simplify_enabled(db))
            with mock.patch.dict(os.environ, {ca.ENVIRONMENT_ENV: ca.OPERATIONAL_ENVIRONMENT}):
                self.assertFalse(ca.preview_simplify_enabled(db))
            self.assertFalse(ca.preview_simplify_enabled(None))

    def test_claim_level_decisions_never_use_the_machine_check(self):
        self.flag()
        self.machine(sr.MACHINE_CONFIRMED)
        with SessionLocal() as db:
            ctx = ca.Context(db)
            unit = self.reg["units"][U_RATIO_5_5]
            self.assertEqual(ca.machine_confirmed_items(ctx, unit, {"categories": []}, ca.TARGET_UNIT, []), ["products"])
            self.assertEqual(ca.machine_confirmed_items(ctx, unit, {"categories": []}, ca.TARGET_CLAIM, []), [])


class ReuseTest(PreviewSimplifyBase):
    def approve_ratio(self):
        s = self.simple()["simple"]
        r = self.client.post(URL, json=self.ticked(s, "pv_seed"), headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["claim_approval"]

    def with_units(self, ctx, *units):
        ctx.registry = dict(ctx.registry, units=dict(ctx.registry["units"], **{u["unit_key"]: u for u in units}))

    def test_classes_follow_the_earlier_unit_decision(self):
        self.flag()
        rec = self.approve_ratio()
        with SessionLocal() as db:
            ctx = ca.Context(db)
            records = ca.load_records(db)
            unit = self.reg["units"][U_RATIO_5_5]
            same_text = dict(unit, unit_key="au1:same_text")
            reworded = dict(unit, unit_key="au1:reworded", members=[dict(m, text_sha256="other") for m in unit["members"]])
            other_value = dict(unit, unit_key="au1:other_value", values=["RATIO=1:9"])
            other_product = dict(unit, unit_key="au1:other_product", products=["P_JOJOBA_OIL"])
            self.with_units(ctx, same_text, reworded, other_value, other_product)
            self.assertEqual(sr.reuse_class(ctx, same_text, records)[0], sr.REUSE_C1)
            cls, peer = sr.reuse_class(ctx, reworded, records)
            self.assertEqual((cls, peer["approval_id"]), (sr.REUSE_C2, rec["approval_id"]))
            self.assertEqual(sr.reuse_class(ctx, other_value, records)[0], sr.REUSE_C3)
            self.assertEqual(sr.reuse_class(ctx, other_product, records)[0], sr.REUSE_C5)
            self.assertEqual(sr.reuse_class(ctx, unit, records)[0], sr.REUSE_C5)

    def test_a_held_fact_is_c4_and_never_offered(self):
        self.flag()
        s = self.simple()["simple"]
        hold = {"request_id": "pv_hold", "approval_unit_key": U_RATIO_5_5, "target_kind": ca.TARGET_UNIT, "claim_ref": None,
                "decision": ca.HOLD, "hold_reason": "RISK_REVIEW_PENDING", "approved_aspects": [],
                "held_aspects": s["payload"]["approved_aspects"], "excluded_aspects": [],
                "products": s["payload"]["products"], "condition_key": s["payload"]["condition_key"],
                "supersedes_record_id": ca.ROOT, "seen": s["payload"]["seen"]}
        r = self.client.post(URL, json=hold, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            ctx = ca.Context(db)
            records = ca.load_records(db)
            unit = self.reg["units"][U_RATIO_5_5]
            clone = dict(unit, unit_key="au1:clone_of_held")
            self.with_units(ctx, clone)
            self.assertEqual(sr.reuse_class(ctx, clone, records)[0], sr.REUSE_C4)
            out = sr.reuse_offer(ctx, clone, records, sr.triage_unit(ctx, clone, records), False)
            self.assertIsNone(out["offer"])

    def test_an_offer_needs_every_gate(self):
        self.flag()
        self.approve_ratio()
        with SessionLocal() as db:
            ctx = ca.Context(db)
            records = ca.load_records(db)
            unit = self.reg["units"][U_RATIO_5_5]
            clone = dict(unit, unit_key="au1:reworded", members=[dict(m, text_sha256="other") for m in unit["members"]])
            self.with_units(ctx, clone)
            triage = sr.triage_unit(ctx, clone, records)
            self.assertEqual(sr.reuse_offer(ctx, clone, records, triage, True)["offer_blocked"], "ALREADY_DECIDED")
            detailed = dict(triage, triage=sr.DETAILED, payload=None, confirmations=None)
            self.assertEqual(sr.reuse_offer(ctx, clone, records, detailed, False)["offer_blocked"], "NEEDS_DETAILED_REVIEW")
            # the clone shares the approved unit's member claims, so the unchanged checks still refuse it
            out = sr.reuse_offer(ctx, clone, records, triage, False)
            self.assertIsNone(out["offer"])
            self.assertIsNotNone(out["offer_blocked"])

    def test_every_gate_of_the_one_click_path(self):
        unit = {"unit_key": "au1:x", "conflict_status": "NONE", "registration_hold_links": [], "members": []}
        payload = {"decision": ca.APPROVED, "evidence": [{"type": ca.EV_OFFICIAL, "source_id": "s", "entry_key": "e", "aspects": ["RATIO"]}],
                   "expression_scope": {"modality": "OPTION", "assertion_role": "COMPANY_GUIDANCE"}}
        triage = {"triage": sr.REUSE, "reasons": [], "payload": payload,
                  "confirmations": {"risk_review": {PRODUCT_CODE: ["source_context"]}, "expert_review": [], "expression_choice": False}}
        peer = {"unlimited": True, "decision": ca.APPROVED, "evidence": sr._evidence_signature(payload["evidence"]),
                "risk_review": {PRODUCT_CODE: ["source_context"]}, "expert_review": None,
                "modalities": ["OPTION"], "roles": ["COMPANY_GUIDANCE"]}
        self.machine(sr.MACHINE_CONFIRMED)
        self.assertIsNone(sr.reuse_block_reason(unit, triage, False, peer, []))
        cases = {
            "ALREADY_DECIDED": dict(decided=True),
            "NEEDS_DETAILED_REVIEW": dict(triage=dict(triage, triage=sr.DETAILED)),
            "CONFLICT_CANDIDATE": dict(unit=dict(unit, conflict_status="CONFLICT_CANDIDATE")),
            "OWNER_DECISION_HOLD": dict(unit=dict(unit, registration_hold_links=[{"question_id": "D06"}])),
            "EVIDENCE_MISSING": dict(triage=dict(triage, payload=dict(payload, evidence=[]))),
            "EARLIER_APPROVAL_LIMITED": dict(peer=dict(peer, unlimited=False)),
            "EVIDENCE_DIFFERS": dict(peer=dict(peer, evidence=sr._evidence_signature([dict(payload["evidence"][0], entry_key="other")]))),
            "EARLIER_TICKS_DO_NOT_COVER": dict(peer=dict(peer, risk_review={})),
            "EXPRESSION_DIFFERS": dict(peer=dict(peer, modalities=["RECOMMENDATION"])),
        }
        for code, change in cases.items():
            args = {"unit": unit, "triage": triage, "decided": False, "peer": peer} | change
            self.assertEqual(sr.reuse_block_reason(args["unit"], args["triage"], args["decided"], args["peer"], []), code, code)
        with mock.patch.object(sr, "machine_product_check", lambda u, d: {"verdict": sr.MACHINE_NEEDS_PERSON, "reasons": [], "listing_ids": []}):
            self.assertEqual(sr.reuse_block_reason(unit, triage, False, peer, []), "PRODUCT_NOT_CONFIRMED")

    def test_no_risky_unit_can_take_the_one_click_path(self):
        self.flag()
        with SessionLocal() as db:
            ctx = ca.Context(db)
            triages = sr.queue_triage(ctx, [])
            passed = 0
            for k, unit in ctx.registry["units"].items():
                t = triages.get(k) or {}
                payload = t.get("payload") or {}
                peer = {"unlimited": True, "decision": payload.get("decision"), "evidence": sr._evidence_signature(payload.get("evidence")),
                        "risk_review": {c: list(i) for c, i in ((t.get("confirmations") or {}).get("risk_review") or {}).items()},
                        "expert_review": {"all": True}, "modalities": [(payload.get("expression_scope") or {}).get("modality")],
                        "roles": [(payload.get("expression_scope") or {}).get("assertion_role")]}
                if sr.reuse_block_reason(unit, t, False, peer) is not None:
                    continue
                passed += 1
                self.assertNotEqual(t["triage"], sr.DETAILED, k)
                self.assertIn(unit.get("conflict_status"), (None, "NONE"), k)
                self.assertFalse(unit.get("registration_hold_links"), k)
                self.assertTrue(payload.get("evidence"), k)
            self.assertGreater(passed, 0)

    def test_a_same_fact_unit_is_saved_with_one_click_through_the_unchanged_contract(self):
        self.flag()
        with SessionLocal() as db:
            ctx = ca.Context(db)
            triages = sr.queue_triage(ctx, [])
            groups = {}
            for k, u in ctx.registry["units"].items():
                t = triages.get(k) or {}
                if (t.get("triage") != sr.DETAILED and not t.get("reasons") and t.get("payload") and t["payload"]["decision"] == ca.APPROVED
                        and u.get("conflict_status") in (None, "NONE") and not u.get("registration_hold_links")):
                    groups.setdefault(sr.reuse_signature(u), []).append(k)
        pairs = [v[:2] for v in groups.values() if len(v) >= 2]
        self.assertTrue(pairs)
        for n, (first, second) in enumerate(pairs[:25]):
            r = self.client.post(URL, json=self.ticked(self.simple(first)["simple"], f"pv_first_{n}"), headers=ADMIN)
            if r.status_code != 200:
                continue
            reuse = self.simple(second)["review_view"]["reuse"]
            if not reuse["offer"]:
                continue
            self.assertIn(reuse["class"], (sr.REUSE_C1, sr.REUSE_C2))
            self.assertEqual(reuse["peer"]["approval_id"], r.json()["claim_approval"]["approval_id"])
            body = dict(reuse["offer"], request_id=f"pv_reuse_{n}")
            saved = self.client.post(URL, json=body, headers=ADMIN)
            self.assertEqual(saved.status_code, 200, saved.text)
            rec = saved.json()["claim_approval"]
            self.assertEqual(rec["approval_unit_key"], second)
            self.assertEqual(rec["note"], sr.REUSE_NOTE_PREFIX + reuse["peer"]["approval_id"])
            self.assertIsNone(self.simple(second)["review_view"]["reuse"]["offer"])
            return
        self.fail("no same-fact pair produced a one-click offer")

    def test_pending_list_rows_carry_the_unchanged_save_body_only_in_the_preview(self):
        items = lambda: self.client.get(f"{BASE}/board/items", params={"status": "PENDING", "limit": 5}, headers=ADMIN).json()["items"]
        self.assertTrue(all("quick" not in it for it in items()))
        self.flag()
        rows = items()
        self.assertTrue(rows)
        it = next(r for r in rows if r["quick"]["approvable"])
        q = it["quick"]
        self.assertEqual(q["payload"]["approval_unit_key"], it["unit_key"])
        self.assertTrue(q["confirmations"]["groups"])
        self.assertEqual(set(q["machine"]), {"products", "official_values", "conflict"})
        self.assertIsInstance(q["simple_ok"], bool)
        if q["simple_ok"]:
            self.assertEqual((q["machine"]["products"], q["machine"]["official_values"], q["machine"]["conflict"]),
                             (sr.MACHINE_CONFIRMED, sr.OFFICIAL_EXACT, "NONE"))
        body = self.ticked({"payload": q["payload"], "confirmations": q["confirmations"]}, "pv_list_row")
        r = self.client.post(URL, json=body, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        unticked = dict(q["payload"], request_id="pv_list_unticked")
        if q["confirmations"]["risk_review"]:
            bad = self.client.post(f"{URL}/verify", json=unticked, headers=ADMIN).json()
            self.assertFalse(bad["ok"])
        self.assertNotIn(it["unit_key"], [x["unit_key"] for x in items()])

    def test_gold_sheet_gate_holds_until_every_row_is_answered_without_errors(self):
        import review_reply_knowledge_gold_check as gold
        self.flag()
        key = U_RATIO_5_5
        blank = {"번호": "1", gold.COL_KEY: key}
        answered = dict(blank, **{gold.COL_PRODUCT_OK: "Y", "CS_사람판단필요(Y/N)": "Y", "CS_정답분류(C1~C5)": "C5"})
        with SessionLocal() as db:
            ctx = ca.Context(db)
            self.assertEqual(gold.check_rows(ctx, [], [blank])["gate"], "HOLD")
            self.assertEqual(gold.check_rows(ctx, [], [dict(blank, **{gold.COL_KEY: "au1:missing"})])["unknown_units"], 1)
            ok = gold.check_rows(ctx, [], [answered])
            self.assertEqual((ok["gate"], sum(ok["errors"].values())), ("PASS", 0), ok)
            bad = gold.check_rows(ctx, [], [dict(answered, **{gold.COL_PRODUCT_OK: "N", "CS_정답분류(C1~C5)": "C1"})])
            self.assertEqual((bad["gate"], bad["errors"]["product_check"], bad["errors"]["reuse_class"]), ("HOLD", 1, 1))

    def test_ticks_of_the_earlier_approval_must_cover_this_unit(self):
        conf = {"risk_review": {PRODUCT_CODE: ["source_context", "products"]}, "expert_review": []}
        peer = {"risk_review": {PRODUCT_CODE: ["source_context", "products"]}, "expert_review": None}
        self.assertTrue(sr._ticks_covered(conf, peer))
        self.assertFalse(sr._ticks_covered(conf, dict(peer, risk_review={PRODUCT_CODE: ["source_context"]})))
        machine = {PRODUCT_CODE: ["source_context"], ca.MACHINE_CONFIRMED_KEY: {"items": ["products"]}}
        self.assertTrue(sr._ticks_covered(conf, dict(peer, risk_review=machine)))
        self.assertFalse(sr._ticks_covered(dict(conf, expert_review=["basis"]), peer))
        self.assertTrue(sr._ticks_covered(dict(conf, expert_review=["basis"]), dict(peer, expert_review={"basis": "CONFIRMED"})))

    def test_summary_is_preview_only_and_counts_every_unit_once(self):
        self.assertEqual(self.client.get(f"{BASE}/reuse-summary", headers=ADMIN).status_code, 404)
        self.assertIsNone(self.simple()["review_view"]["reuse"])
        self.flag()
        self.approve_ratio()
        before = self.records()
        r = self.client.get(f"{BASE}/reuse-summary", headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(sum(body["classes"].values()), len(self.reg["units"]))
        self.assertEqual(body["decided_units"], 1)
        self.assertTrue(body["preview_only"])
        self.assertIn(self.simple()["review_view"]["reuse"]["class"], sr.REUSE_CLASSES)
        self.assertEqual(self.records(), before)


if __name__ == "__main__":
    unittest.main()
