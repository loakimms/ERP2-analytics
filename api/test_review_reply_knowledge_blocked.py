"""막힌 지식 (Owner 2026-12-10): block groups and admin judgement approval with a written reason (TEST_ONLY fixtures)."""
import json
import unittest

import review_reply_knowledge_blocked as bk
import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_inbox as inbox
import review_reply_knowledge_simple_review as sr
from test_review_reply_knowledge_claim_approval import ADMIN, MARKETING, ClaimApprovalApiBase
from db import SessionLocal

BASE = "/reviews/reply-knowledge/simple-review/inbox/blocked"
REASON = "원문 답글 전체를 읽고 제품과 조건을 확인함"


class BlockedApiTest(ClaimApprovalApiBase):
    def setUp(self):
        super().setUp()
        sr._QUEUE.update({"key": None, "rows": None, "triage": None})
        inbox.reset_cache()
        bk.reset_cache()

    def summary(self) -> dict:
        r = self.client.get(BASE, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def rows(self, group: str) -> list[dict]:
        r = self.client.get(f"{BASE}/items", params={"group": group, "limit": 200}, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["items"]

    def first(self, pred) -> dict | None:
        for g in self.summary()["groups"]:
            for row in self.rows(g["group"]):
                if pred(row):
                    return row
        return None

    def test_groups_cover_every_blocked_unit_and_safety_groups_take_no_reason(self):
        s = self.summary()
        self.assertEqual(sum(g["units"] for g in s["groups"]), s["total"])
        self.assertTrue(s["groups"])
        self.assertEqual(s["reason_min"], ca.ADMIN_REASON_MIN)
        for g in s["groups"]:
            self.assertIn(g["group"], bk.GROUPS)
            if not g["admin_reason_allowed"]:
                self.assertEqual(g["approvable_units"], 0, g)
        for g in (bk.G_SAFETY, bk.G_OFFICIAL, bk.G_OWNER_HOLD, bk.G_TRACE):
            self.assertFalse(bk.GROUPS[g][1], g)

    def test_a_reason_is_required_and_the_record_keeps_it(self):
        row = self.first(lambda r: r["judgement_ok"] and not r["needs_statement"])
        if row is None:
            self.skipTest("no approvable blocked fixture")
        short = self.client.post(f"{BASE}/approve", json={"unit_keys": [row["unit_key"]], "reason": "확인함"}, headers=ADMIN)
        self.assertEqual(short.status_code, 400)
        r = self.client.post(f"{BASE}/approve", json={"unit_keys": [row["unit_key"]], "reason": REASON}, headers=ADMIN)
        self.assertEqual(r.json()["results"][0]["status"], "SAVED", r.json())
        with SessionLocal() as db:
            rec = db.query(ca.ReviewReplyKnowledgeClaimApproval).filter_by(approval_unit_key=row["unit_key"]).one()
        self.assertIn(rec.decision, ca.APPROVING)
        self.assertIn(ca.EV_ADMIN, json.loads(rec.evidence_types_json))
        evidence = json.loads(rec.evidence_json)
        self.assertEqual(evidence[0]["reason"], REASON)
        self.assertEqual(evidence[0]["block_codes"], [row["existing_code"]])
        self.assertIn(REASON, rec.note)
        bk.reset_cache()
        keys = {x["unit_key"] for g in self.summary()["groups"] for x in self.rows(g["group"])}
        self.assertNotIn(row["unit_key"], keys)

    def test_safety_and_official_conflict_rows_are_never_saved(self):
        for group, code in ((bk.G_SAFETY, "SAFETY_ONLY"), (bk.G_OFFICIAL, "CLAIM_APPROVAL_CONFLICTS_OFFICIAL"),
                            (bk.G_OWNER_HOLD, "OWNER_DECISION_HOLD"), (bk.G_TRACE, "TRACE_INCOMPLETE")):
            rows = self.rows(group)
            if not rows:
                continue
            r = self.client.post(f"{BASE}/approve", json={"unit_keys": [rows[0]["unit_key"]], "reason": REASON}, headers=ADMIN)
            res = r.json()["results"][0]
            self.assertEqual((res["status"], res["code"]), (inbox.LIST_NOT_APPROVABLE, code), res)

    def test_a_held_safety_aspect_needs_the_admin_sentence(self):
        row = self.first(lambda r: r["judgement_ok"] and r["held_aspects"])
        if row is None:
            self.skipTest("no partial safety fixture")
        r = self.client.post(f"{BASE}/approve", json={"unit_keys": [row["unit_key"]], "reason": REASON}, headers=ADMIN)
        self.assertEqual(r.json()["results"][0]["code"], "APPROVED_STATEMENT_REQUIRED")

    def test_unknown_units_bad_group_and_reader_role(self):
        r = self.client.post(f"{BASE}/approve", json={"unit_keys": ["nope"], "reason": REASON}, headers=ADMIN)
        self.assertEqual(r.json()["results"][0]["status"], "NOT_BLOCKED")
        self.assertEqual(self.client.get(f"{BASE}/items", params={"group": "X"}, headers=ADMIN).status_code, 400)
        self.assertIn(self.client.get(BASE, headers=MARKETING).status_code, (401, 403))


class JudgementContractTest(ClaimApprovalApiBase):
    """The contract keeps every safety rule for an ADMIN_JUDGEMENT record."""

    def setUp(self):
        super().setUp()
        bk.reset_cache()

    def blocked(self):
        with SessionLocal() as db:
            ctx = ca.Context(db)
            rows = bk.blocked_rows(ctx, [], inbox.inbox_rows(ctx, [], sr.queue_rows, sr.queue_triage, sr._queue_key), "t")
        return rows

    def payload(self, ctx, unit, reason=REASON):
        ev = [{"type": ca.EV_ADMIN, "aspects": list(unit["aspects"]), "reason": reason, "block_codes": []}]
        p = sr.recommended_payload(ctx, unit, [], ev)
        risk = ca.risk_module.assess(unit)
        p["risk_review"] = {c: {i: True for i in ca.risk_module.REVIEW_CHECKLISTS.get(c, ca.risk_module.DEFAULT_CHECKLIST)}
                            for c in ca.risk_module.review_required_codes(risk)}
        return p

    def refused(self, ctx, p, codes):
        with self.assertRaises(ca.ApprovalError) as cm:
            ca.validate_request(ctx, p, records=[])
        self.assertIn(cm.exception.code, codes, cm.exception.detail)

    def test_reason_length_single_item_and_safety_blocks(self):
        rows = self.blocked()
        ok = next((r for r in rows if r["judgement_ok"] and not r["needs_statement"] and not r["held_aspects"]), None)
        safe = next((r for r in rows if r["group"] == bk.G_SAFETY), None)
        with SessionLocal() as db:
            ctx = ca.Context(db)
            if ok:
                unit = ctx.registry["units"][ok["unit_key"]]
                self.refused(ctx, self.payload(ctx, unit, reason="짧음"), {"ADMIN_JUDGEMENT_REASON_REQUIRED"})
                mixed = self.payload(ctx, unit)
                mixed["evidence"] = mixed["evidence"] + [{"type": ca.EV_EXPERT, "aspects": list(unit["aspects"])}]
                self.refused(ctx, mixed, {"ADMIN_JUDGEMENT_ONLY_EVIDENCE"})
                ca.validate_request(ctx, self.payload(ctx, unit), records=[])
            if safe:
                unit = ctx.registry["units"][safe["unit_key"]]
                self.refused(ctx, self.payload(ctx, unit), {"CLAIM_APPROVAL_RISK_BLOCKED",
                                                           "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER",
                                                           "CLAIM_APPROVAL_IN_UNRESOLVED_POLICY_SCOPE",
                                                           "BUNDLE_MEMBERS_DIFFER", "EXPRESSION_SCOPE_UNSPECIFIED",
                                                           "CLAIM_APPROVAL_LIMIT_REQUIRED", "CLAIM_APPROVAL_CONFLICTS_OFFICIAL"})
        self.assertTrue(ok or safe)


if __name__ == "__main__":
    unittest.main()
