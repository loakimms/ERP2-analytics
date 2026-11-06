import os
import unittest
from unittest.mock import patch

import review_reply_knowledge_reply_quick as reply_quick
from db import ReviewReplyKnowledgeUnitFactValidation, ReviewReplyKnowledgeValidation, SessionLocal
from test_review_reply_data_integrity import _DbTestBase

KID = "rrk:naver_review:300"
ALL_YES = {"reply_appropriate": "yes", "guidance_accurate": "yes", "currently_valid": "yes", "reference_worthy": "yes"}
WRITE_ENV = {"REVIEW_KNOWLEDGE_VALIDATION_WRITE_ENABLED": "1", "AUTH_TEST_MODE": "1", "ANALYTICS_ENVIRONMENT": "ISOLATED_TEST"}
ADMIN = {"Authorization": "Bearer test-ops_admin"}


def _unit(key: str, claim_type: str = "USAGE_RATIO", **extra) -> dict:
    return {"unit_key": key, "claim_type": claim_type, "products": ["HENNA_NATURAL_BROWN"], "aspects": ["RATIO"],
            "risk_flags": [], "context_flags": [], "condition_status": "STATED", "scope_qualifiers": [], "policy_links": [],
            "conflict_status": None, "members": [{"knowledge_id": KID, "context_flags": [], "condition": {"status": "STATED"}}]} | extra


class _Ctx:
    def __init__(self, units: list[dict] | None):
        self.registry = {"available": False} if units is None else {
            "available": True, "units": {u["unit_key"]: u for u in units},
            "by_knowledge": {KID: [u["unit_key"] for u in units]}}

    def question_state(self, qid: str) -> dict:
        return {"status": "REGISTRATION_HOLD" if qid in ("D06", "D07") else "REGISTERED"}


class ReplyQuickReviewTest(_DbTestBase):
    def setUp(self) -> None:
        super().setUp()
        self._insert_review("naver_review:300", "300", status="collected",
                            reply_text="물은 8:2 비율로 섞고 2시간 방치해 주세요.", review_text="물 비율이 궁금해요")

    def _post(self, body: dict, token: str = "test-ops_admin"):
        return self.client.post("/reviews/reply-knowledge/validations", json=body, headers={"Authorization": f"Bearer {token}"})

    def _with(self, units):
        return patch.object(reply_quick.ca, "Context", lambda db: _Ctx(units))

    def _rows(self):
        with SessionLocal() as db:
            return db.query(ReviewReplyKnowledgeValidation).all()

    def test_legacy_form_keeps_every_rule(self) -> None:
        base = {"knowledge_id": KID, "content_validation": "APPROVED"}
        with patch.dict(os.environ, WRITE_ENV), self._with([_unit("au1:a")]):
            self.assertEqual(self._post({**base, **ALL_YES}).json()["detail"], "validation_note_required")
            for state in ("HOLD", "EXCLUDED", "OUTDATED"):
                self.assertEqual(self._post({"knowledge_id": KID, "content_validation": state}).json()["detail"], "validation_note_required")
        self.assertEqual(self._rows(), [])

    def test_quick_form_requires_each_answer_explicitly(self) -> None:
        base = {"knowledge_id": KID, "content_validation": "APPROVED", "review_form": reply_quick.QUICK_FORM}
        with patch.dict(os.environ, WRITE_ENV), self._with([_unit("au1:a")]):
            self.assertEqual(self._post({**base}).json()["detail"], "approval_requires_all_answers")
            for field in ALL_YES:
                missing = {k: v for k, v in ALL_YES.items() if k != field}
                self.assertEqual(self._post({**base, **missing}).json()["detail"], "approval_requires_all_answers", msg=field)
                for value in ("no", "unsure"):
                    self.assertEqual(self._post({**base, **ALL_YES, field: value}).json()["detail"], "approval_requires_all_yes")
            self.assertEqual(self._post({**base, **ALL_YES, "note": "짧음"}).json()["detail"], "validation_note_required")
            for state in ("HOLD", "EXCLUDED", "OUTDATED"):
                resp = self._post({**base, "content_validation": state, "note": "현재 기준 확인 필요"})
                self.assertEqual((resp.status_code, resp.json()["detail"]), (400, "quick_form_approval_only"))
            self.assertEqual(self._post({**base, **ALL_YES, "review_form": "ANY"}).json()["detail"], "invalid_review_form")
        self.assertEqual(self._rows(), [])

    def test_quick_approval_is_the_same_record_without_a_note_and_approves_no_fact(self) -> None:
        with patch.dict(os.environ, WRITE_ENV), self._with([_unit("au1:a")]):
            pc = self.client.get(f"/reviews/reply-knowledge/reply-quick-review/{KID}", headers=ADMIN).json()
            self.assertEqual((pc["route"], pc["strict_reasons"], pc["claims"]), ("QUICK", [], 1))
            resp = self._post({"knowledge_id": KID, "content_validation": "APPROVED", "review_form": reply_quick.QUICK_FORM, **ALL_YES})
            self.assertEqual(resp.status_code, 200, msg=resp.text)
            detail = self.client.get(f"/reviews/reply-knowledge/items/{KID}", headers=ADMIN).json()
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r.content_validation, r.note), ("APPROVED", None))
        self.assertEqual({k: getattr(r, k) for k in ALL_YES}, ALL_YES)
        self.assertEqual(detail["content_validation"], "APPROVED")
        self.assertFalse(detail["generator_fact_eligible"])
        self.assertIn("NO_UNIT_FACT_VALIDATION_RECORD", detail["fact_ineligible_reasons"])
        with SessionLocal() as db:
            self.assertEqual(db.query(ReviewReplyKnowledgeUnitFactValidation).count(), 0)

    def test_quick_form_is_refused_for_strict_replies_and_writes_nothing(self) -> None:
        cases = {
            "HIGH_RISK_CLAIM": [_unit("au1:e", "EFFICACY_CLAIM")],
            "OWNER_DECISION_HOLD": [_unit("au1:d", policy_links=["D07"])],
            "OFFICIAL_CONFLICT_CANDIDATE": [_unit("au1:c", conflict_status="CONFLICT_CANDIDATE")],
            "BLOCKED_CLAIM": [_unit("au1:s", context_flags=["STOP_GUIDANCE_NARROWED_STOP_CONDITION"],
                                    members=[{"knowledge_id": KID, "context_flags": ["STOP_GUIDANCE_NARROWED_STOP_CONDITION"],
                                              "condition": {"status": "STATED"}}])],
            "CLAIM_ANALYSIS_UNAVAILABLE": None,
        }
        body = {"knowledge_id": KID, "content_validation": "APPROVED", "review_form": reply_quick.QUICK_FORM, **ALL_YES}
        with patch.dict(os.environ, WRITE_ENV):
            for reason, units in cases.items():
                with self._with(units):
                    pc = self.client.get(f"/reviews/reply-knowledge/reply-quick-review/{KID}", headers=ADMIN).json()
                    self.assertEqual(pc["route"], "STRICT", msg=reason)
                    self.assertIn(reason, pc["strict_reasons"])
                    resp = self._post(body)
                    self.assertEqual(resp.status_code, 409, msg=reason)
                    self.assertEqual(resp.json()["detail"]["code"], "QUICK_REVIEW_NOT_ALLOWED")
                    self.assertIn(reason, resp.json()["detail"]["strict_reasons"])
                    legacy = self._post({k: v for k, v in body.items() if k != "review_form"} | {"note": "상세 검토로 확인함"})
                    self.assertEqual(legacy.status_code, 200, msg=reason)
        self.assertEqual(len(self._rows()), len(cases))
        self.assertTrue(all(r.note == "상세 검토로 확인함" for r in self._rows()))

    def test_reply_missing_from_the_claim_analysis_is_not_quick(self) -> None:
        ctx = _Ctx([_unit("au1:a")])
        ctx.registry["by_knowledge"] = {}
        body = {"knowledge_id": KID, "content_validation": "APPROVED", "review_form": reply_quick.QUICK_FORM, **ALL_YES}
        with patch.dict(os.environ, WRITE_ENV), patch.object(reply_quick.ca, "Context", lambda db: ctx):
            pc = self.client.get(f"/reviews/reply-knowledge/reply-quick-review/{KID}", headers=ADMIN).json()
            self.assertEqual((pc["route"], pc["strict_reasons"], pc["claims"]), ("STRICT", ["CLAIM_ANALYSIS_UNAVAILABLE"], 0))
            self.assertEqual(self._post(body).status_code, 409)
        self.assertEqual(self._rows(), [])

    def test_quick_form_is_isolated_only_and_the_legacy_form_is_unaffected(self) -> None:
        body = {"knowledge_id": KID, "content_validation": "APPROVED", **ALL_YES}
        env = {**WRITE_ENV, "ANALYTICS_ENVIRONMENT": "PRODUCTION"}
        with patch.dict(os.environ, env), self._with([_unit("au1:a")]):
            pc = self.client.get(f"/reviews/reply-knowledge/reply-quick-review/{KID}", headers=ADMIN).json()
            self.assertFalse(pc["quick_form"]["available"])
            resp = self._post({**body, "review_form": reply_quick.QUICK_FORM})
            self.assertEqual((resp.status_code, resp.json()["detail"]), (409, "QUICK_FORM_ISOLATED_ONLY"))
            self.assertEqual(self._rows(), [])
            self.assertEqual(self._post({**body, "note": "현재 상세페이지와 대조 확인"}).status_code, 200)
        self.assertEqual(len(self._rows()), 1)

    def test_reply_policy_violation_goes_to_the_detailed_form(self) -> None:
        self._insert_review("naver_review:310", "310", status="collected",
                            reply_text="감사합니다. 재구매도 언제든 환영합니다.", review_text="색이 좋아요")
        with patch.dict(os.environ, WRITE_ENV), patch.object(reply_quick.ca, "Context", lambda db: _Ctx([])):
            pc = self.client.get("/reviews/reply-knowledge/reply-quick-review/rrk:naver_review:310", headers=ADMIN).json()
        self.assertEqual(pc["route"], "STRICT")
        self.assertIn("REPLY_POLICY_VIOLATION", pc["strict_reasons"])

    def test_precheck_needs_ops_admin_and_never_writes(self) -> None:
        with patch.dict(os.environ, WRITE_ENV), self._with([_unit("au1:a")]):
            self.assertEqual(self.client.get(f"/reviews/reply-knowledge/reply-quick-review/{KID}",
                                             headers={"Authorization": "Bearer test-marketing"}).status_code, 403)
            self.assertEqual(self.client.get("/reviews/reply-knowledge/reply-quick-review/rrk:none", headers=ADMIN).status_code, 404)
        self.assertEqual(self._rows(), [])


if __name__ == "__main__":
    unittest.main()
