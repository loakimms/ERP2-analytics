import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main
import review_reply_knowledge_api
import review_reply_knowledge_policy as policy
from db import ReviewReplyKnowledgePolicyDecision, engine, init_db, migrate_k1_policy_decision

ADMIN = {"Authorization": "Bearer test-ops_admin"}
MARKETING = {"Authorization": "Bearer test-marketing"}
CARDS = "/reviews/reply-knowledge/policy-questions"
POST = "/reviews/reply-knowledge/policy-decisions"
STATUS = "/reviews/reply-knowledge/ai-usage-status"


def _drop_policy_table() -> None:
    ReviewReplyKnowledgePolicyDecision.__table__.drop(engine, checkfirst=True)


class PolicyStoreGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        migrate_k1_policy_decision()
        self.client = TestClient(main.app)
        self.addCleanup(migrate_k1_policy_decision)
        for target in ("_product_info_rows", "load_applicability_records"):
            p = patch.object(review_reply_knowledge_api, target, lambda db: [])
            p.start()
            self.addCleanup(p.stop)
        env = patch.dict(os.environ, {"AUTH_TEST_MODE": "1"})
        env.start()
        self.addCleanup(env.stop)
        review_reply_knowledge_api._CACHE.update({"key": None, "corpus": None})

    def _detail(self, resp) -> object:
        return resp.json().get("detail")

    def test_configured_store_serves_cards(self) -> None:
        resp = self.client.get(CARDS, headers=ADMIN)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(len(resp.json()["cards"]), 13)

    def test_missing_table_is_explicit_not_zero_decisions(self) -> None:
        _drop_policy_table()
        cards = self.client.get(CARDS, headers=ADMIN)
        self.assertEqual(cards.status_code, 503)
        self.assertEqual(self._detail(cards), review_reply_knowledge_api.POLICY_STORE_NOT_CONFIGURED)
        self.assertNotIn("cards", cards.json())
        detail = self.client.get(f"{CARDS}/D12", headers=ADMIN)
        self.assertEqual((detail.status_code, self._detail(detail)), (503, "POLICY_STORE_NOT_CONFIGURED"))
        self.assertEqual(self.client.get(f"{CARDS}/D99", headers=ADMIN).status_code, 404)

    def test_missing_table_keeps_auth_contract(self) -> None:
        _drop_policy_table()
        qid = next(iter(policy.prepared_decisions()["by_question"]))
        prepared = f"{CARDS}/{qid}/prepared-decision"
        self.assertEqual(self.client.get(prepared).status_code, 401)
        self.assertEqual(self.client.get(prepared, headers=MARKETING).status_code, 403)
        self.assertEqual(self._detail(self.client.get(prepared, headers=ADMIN)), "POLICY_STORE_NOT_CONFIGURED")
        self.assertEqual(self._detail(self.client.post(POST, json={}, headers=ADMIN)), "knowledge_policy_write_not_enabled")
        with patch.dict(os.environ, {"REVIEW_KNOWLEDGE_POLICY_WRITE_ENABLED": "1"}):
            self.assertEqual(self.client.post(POST, json={}).status_code, 401)
            self.assertEqual(self.client.post(POST, json={}, headers=MARKETING).status_code, 403)
            resp = self.client.post(POST, json={}, headers=ADMIN)
            self.assertEqual((resp.status_code, self._detail(resp)), (503, "POLICY_STORE_NOT_CONFIGURED"))

    def test_unexpected_db_error_is_not_hidden(self) -> None:
        client = TestClient(main.app, raise_server_exceptions=False)
        with patch.object(review_reply_knowledge_api, "load_policy_records", side_effect=RuntimeError("relation boom")):
            resp = client.get(CARDS, headers=ADMIN)
        self.assertEqual(resp.status_code, 500)
        self.assertNotIn("relation boom", resp.text)

    def test_ai_usage_status_reports_gate_off(self) -> None:
        with patch.dict(os.environ, {"REVIEW_REPLY_KNOWLEDGE_GATE": "off"}):
            view = self.client.get(STATUS, headers=ADMIN).json()
        gen = view["review_reply_generation"]
        self.assertEqual(gen["knowledge_gate"]["mode"], "OFF")
        self.assertEqual(gen["official_guide_units"], "AS_LOADED")
        self.assertFalse(gen["applicability_and_policy_records_applied"])
        self.assertFalse(gen["past_reply_examples"]["content_approval_required"])
        self.assertFalse(view["k6_runtime_connected"])
        self.assertTrue(view["policy_store_configured"])
        _drop_policy_table()
        self.assertFalse(self.client.get(STATUS, headers=ADMIN).json()["policy_store_configured"])
        self.assertEqual(self.client.get(STATUS).status_code, 401)
        self.assertEqual(self.client.get(STATUS, headers=MARKETING).status_code, 403)


if __name__ == "__main__":
    unittest.main()
