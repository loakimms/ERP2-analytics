import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import main
import review_reply_generation_v3 as V
from db import NaverReviewRaw, ReviewReplyDraft, ReviewReplyKnowledgeSourceApplicability, SessionLocal
from test_review_reply_generation_v3 import CLEAN_REPLY, _DbTestBase
from test_review_reply_knowledge_gate import RECORD, GateEnvMixin, release_body, write_release


def _applicability_row(rec: dict) -> ReviewReplyKnowledgeSourceApplicability:
    return ReviewReplyKnowledgeSourceApplicability(
        applicability_id=rec["applicability_id"], request_id=rec["request_id"], request_payload_sha256="0" * 64,
        supersedes_record_id=rec["supersedes_record_id"], source_id=rec["source_id"], entry_key=rec["entry_key"],
        entry_kind="caution", entry_content_sha256=rec["entry_content_sha256"], original_text="TEST_ONLY",
        decision=rec["decision"], products_json=rec["products_json"], condition=rec["condition"], note="TEST_ONLY",
        reviewer_role="TEST_ONLY", created_at=datetime(2026, 10, 10, 9, 41, 54, 893600, tzinfo=timezone.utc),
    )


class KnowledgeGateMainTest(GateEnvMixin, _DbTestBase):
    def setUp(self):
        super().setUp()
        self._gate_setup()
        with SessionLocal() as db:
            db.query(ReviewReplyKnowledgeSourceApplicability).delete(synchronize_session=False)
            db.commit()

    def tearDown(self):
        with SessionLocal() as db:
            db.query(ReviewReplyKnowledgeSourceApplicability).delete(synchronize_session=False)
            db.commit()
        self._gate_teardown()

    def _fail_closed(self):
        self._on()
        os.environ[V.KNOWLEDGE_GATE_RELEASE_ENV] = str(self.path.with_name("missing.json"))

    def _active_from_db(self, approved_at: datetime):
        with SessionLocal() as db:
            db.add(_applicability_row(RECORD))
            db.commit()
        write_release(self.path, release_body(self.base, activation={
            "approved_at": approved_at.isoformat(), "approval_ref": "TEST_ONLY", "approved_by_role": "owner"}))
        self._on()
        main._review_reply_knowledge_gate_sync()

    def test_generation_fails_closed_without_model_call(self):
        self._fail_closed()
        key = self._review("gate-fail")
        with patch("main._get_api_setting", return_value="sk-test"), patch("main._post_openai_chat_completion_compatible") as chat:
            resp = self.client.post("/reviews/reply-drafts/generate", json={"review_key": key})
        self.assertEqual(resp.status_code, 502, msg=resp.text)
        self.assertIn("knowledge_gate_fail_closed", resp.text)
        self.assertIn("RELEASE_MISSING", resp.text)
        chat.assert_not_called()
        with SessionLocal() as db:
            self.assertEqual(db.query(ReviewReplyDraft).filter(ReviewReplyDraft.review_key == key).one().status, "failed")

    def test_ai_review_is_unavailable_when_fail_closed(self):
        self._fail_closed()
        key = self._review("gate-ai")
        with SessionLocal() as db, patch("main._get_api_setting", return_value="sk-test"), \
                patch("main._post_openai_chat_completion_compatible") as chat:
            row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == key).one()
            out = main._review_reply_ai_review(db, review_row=row, draft_text=CLEAN_REPLY)
        self.assertEqual(out["verdict"], V.AI_REVIEW_UNAVAILABLE)
        self.assertFalse(V.ai_review_passed(V.ai_review_source(out, out["model"])))
        chat.assert_not_called()

    def test_auto_post_stops_before_seller_center_when_fail_closed(self):
        self._fail_closed()
        with SessionLocal() as db, patch("main._list_review_reply_auto_post_draft_ids", return_value=["d1", "d2"]), \
                patch("main._review_reply_seller_center_ready") as ready, patch("main._build_review_reply_submit_context") as ctx:
            out = main._review_reply_daily_auto_post(db)
        ready.assert_not_called()
        ctx.assert_not_called()
        self.assertEqual((out["posted"], out["blocked"], out["stopped_reason"]), (0, 2, V.KNOWLEDGE_GATE_FAIL_CLOSED_CODE))
        self.assertEqual(out["blocked_reasons"], {f"{V.KNOWLEDGE_GATE_FAIL_CLOSED_CODE}:RELEASE_MISSING": 2})

    def test_bulk_submit_is_blocked_when_fail_closed(self):
        key = self._review("gate-bulk")
        self._draft("draft-bulk", key, status="approved", text=CLEAN_REPLY)
        with SessionLocal() as db:
            off = main._scan_review_reply_bulk_submit_targets(db)
        self.assertNotIn("지식 게이트", str(off["detail"]))
        self._fail_closed()
        with SessionLocal() as db, patch("main._check_review_reply_commerce_api_ready") as commerce:
            snap = main._scan_review_reply_bulk_submit_targets(db)
            self.assertEqual(main._list_review_reply_bulk_submit_target_drafts(db, limit=10), [])
            self.assertEqual(main._count_review_reply_bulk_submit_targets(db), 0)
        commerce.assert_not_called()
        self.assertEqual(snap["eligible_count"], 0)
        self.assertGreaterEqual(snap["candidate_count"], off["candidate_count"])
        self.assertIn("knowledge_gate_fail_closed:RELEASE_MISSING", snap["detail"])
        with patch("main.require_role_level"), patch("main._run_review_reply_bulk_submit_job") as job:
            resp = self.client.post("/reviews/reply-drafts/bulk-submit/start", json={})
        job.assert_not_called()
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        self.assertIn(resp.json()["status"], ("BLOCKED", "SUCCESS"))

    def test_auto_post_flag_off_keeps_existing_path(self):
        with SessionLocal() as db, patch("main._list_review_reply_auto_post_draft_ids", return_value=["d1"]), \
                patch("main._review_reply_seller_center_ready", return_value={"ready": False}) as ready:
            out = main._review_reply_daily_auto_post(db)
        ready.assert_called_once()
        self.assertEqual(out["stopped_reason"], "seller_center_not_ready")
        self.assertNotIn("knowledge_gate", out)

    def test_knowledge_version_records_gate_and_never_raises(self):
        off = main._review_reply_ai_knowledge_version()
        self.assertRegex(off, r"/guide_units=\d+$")
        self._fail_closed()
        self.assertTrue(main._review_reply_ai_knowledge_version().endswith("/gate=FAIL_CLOSED:RELEASE_MISSING"))
        self._active_from_db(datetime.now(timezone.utc) - timedelta(hours=1))
        self.assertRegex(main._review_reply_ai_knowledge_version(), r"/guide_units=\d+/gate=kgr_unittest:[0-9a-f]{12}$")

    def test_db_sync_activates_only_on_matching_records(self):
        self._on()
        write_release(self.path, release_body(self.base))
        main._review_reply_knowledge_gate_sync()
        self.assertEqual(V.knowledge_gate_status()["reason"], "DB_RECORDS_MISMATCH")
        self._active_from_db(datetime.now(timezone.utc))
        self.assertEqual(V.knowledge_gate_status()["mode"], "ACTIVE")
        with SessionLocal() as db:
            db.add(_applicability_row({**RECORD, "applicability_id": "rec-2", "request_id": "req-2", "supersedes_record_id": "rec-1"}))
            db.commit()
        main._review_reply_knowledge_gate_sync()
        self.assertEqual(V.knowledge_gate_status()["reason"], "DB_RECORDS_MISMATCH")
        with self.assertRaises(V.GenerationV3Error):
            V.load_guide_units()

    def _activate(self, approved_at: datetime):
        write_release(self.path, release_body(self.base, activation={
            "approved_at": approved_at.isoformat(), "approval_ref": "TEST_ONLY", "approved_by_role": "owner"}))
        main._review_reply_knowledge_gate_sync()

    def _pass_draft(self, draft_id: str, marker: str = "") -> None:
        key = self._review(f"rev-{draft_id}")
        self._draft(draft_id, key, status="approved", text=CLEAN_REPLY)
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == draft_id).one()
            result = {"verdict": V.AI_REVIEW_PASS, "codes": [], "reason": "ok", **({"knowledge_release": marker} if marker else {})}
            main._record_review_reply_ai_review(db, row, stage=V.AI_REVIEW_STAGE, source=V.ai_review_source(result, "gpt-test"))
            db.commit()

    def _blocker(self, draft_id: str, **kw):
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == draft_id).one()
            return main._review_reply_auto_post_review_blocker(db, row, **kw)

    def test_review_source_unchanged_when_off_and_marked_when_active(self):
        result = {"verdict": V.AI_REVIEW_PASS, "codes": [], "reason": "x" * 500}
        off = V.ai_review_source(result, "gpt-test")
        self.assertEqual(off, f"{V.AI_REVIEW_SOURCE}:{V.AI_REVIEW_PASS}:-:gpt-test:{'x' * 500}"[:400])
        self.assertIsNone(V.ai_review_release_marker(off))
        self.assertEqual(V.knowledge_gate_release_marker(), "")
        self._active_from_db(datetime.now(timezone.utc) - timedelta(hours=1))
        marker = V.knowledge_gate_release_marker()
        self.assertRegex(marker, r"^kgr_unittest@[0-9a-f]{16}$")
        on = V.ai_review_source({**result, "knowledge_release": marker}, "gpt-test")
        self.assertLessEqual(len(on), 400)
        self.assertTrue(V.ai_review_passed(on))
        self.assertEqual(V.ai_review_release_marker(on), marker)

    def test_ai_review_records_the_release_it_ran_under(self):
        key = self._review("gate-mark")
        resp = SimpleNamespace(status_code=200, json=lambda: {
            "model": "gpt-test", "choices": [{"message": {"content": '{"verdict": "PASS", "codes": [], "reason": "ok"}'}}]})
        with SessionLocal() as db, patch("main._get_api_setting", return_value="sk-test"), \
                patch("main._post_openai_chat_completion_compatible", return_value=resp):
            review_row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == key).one()
            off = main._review_reply_ai_review(db, review_row=review_row, draft_text=CLEAN_REPLY)
            self._active_from_db(datetime.now(timezone.utc) - timedelta(hours=1))
            on = main._review_reply_ai_review(db, review_row=review_row, draft_text=CLEAN_REPLY)
        self.assertNotIn("knowledge_release", off)
        self.assertEqual(on["knowledge_release"], V.knowledge_gate_release_marker())

    def test_auto_post_review_contract_scenarios(self):
        self._pass_draft("d-off-era")
        self.assertIsNone(self._blocker("d-off-era"))
        self.assertIsNone(self._blocker("d-off-era", require_ai_pass=False))
        self._active_from_db(datetime.now(timezone.utc) - timedelta(hours=1))
        current = V.knowledge_gate_release_marker()
        self._pass_draft("d-current", current)
        self._pass_draft("d-other", "kgr_other@" + "0" * 16)
        self._draft("d-nopass", self._review("rev-d-nopass"), status="approved", text=CLEAN_REPLY)
        expected = {
            "d-current": None,                                      # B
            "d-off-era": "knowledge_review_version_missing",        # C / E: PASS from before the gate, no version
            "d-other": "knowledge_review_release_mismatch",         # D
            "d-nopass": "ai_review_not_passed",
        }
        for require in (True, False):
            self.assertEqual({d: self._blocker(d, require_ai_pass=require) for d in expected}, expected)
        self._activate(datetime.now(timezone.utc) - timedelta(minutes=5))  # re-activation = new release identity
        self.assertEqual(self._blocker("d-current"), "knowledge_review_release_mismatch")
        self._activate(datetime.now(timezone.utc) + timedelta(hours=1))
        self._pass_draft("d-early", V.knowledge_gate_release_marker())
        self.assertEqual(self._blocker("d-early"), "knowledge_review_before_activation")  # C: PASS before activation time
        self._fail_closed()
        self.assertEqual(self._blocker("d-early"), "knowledge_gate_fail_closed:RELEASE_MISSING")  # F

    def _bulk_scan(self, draft_ids):
        with SessionLocal() as db:
            rows = [db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == d).one() for d in draft_ids]
            cands = [(r, "rid", "https://example.invalid/p", False, None, 5.0, "좋아요", datetime.now()) for r in rows]
            with patch("main._list_review_reply_bulk_submit_candidate_rows", return_value=cands), \
                    patch("main._count_review_reply_bulk_submit_policy_excluded", return_value=0), \
                    patch("main._check_review_reply_commerce_api_ready", return_value={"ready": True}), \
                    patch("main._review_reply_auto_post_gate", return_value={"eligible": True, "reasons": []}), \
                    patch("main._evaluate_review_reply_bulk_submit_candidate", return_value={"can_submit": True, "blockers": []}):
                snap = main._scan_review_reply_bulk_submit_targets(db)
            return sorted(r.draft_id for r in snap["eligible_draft_rows"]), dict(snap["blocker_counts"])

    def _daily(self, draft_id):
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == draft_id).one()
            review_row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == row.review_key).one()
            ctx = {"draft_row": row, "review_row": review_row, "can_submit": True, "blockers": []}
            with patch("main._list_review_reply_auto_post_draft_ids", return_value=[draft_id]), \
                    patch("main._review_reply_seller_center_ready", return_value={"ready": True}), \
                    patch("main._build_review_reply_submit_context", return_value=ctx), \
                    patch("main.review_reply_v3.evaluate_auto_approve", return_value={"eligible": True, "reasons": []}), \
                    patch("main._review_reply_auto_post_gate", return_value={"eligible": True, "reasons": []}), \
                    patch("main._submit_review_reply_and_sync", side_effect=RuntimeError("stop_after_gate")) as submit:
                out = main._review_reply_daily_auto_post(db)
            return submit.called, dict(out["blocked_reasons"])

    def test_daily_and_bulk_apply_the_same_contract(self):
        self._pass_draft("d-off-era")
        self._draft("d-nopass", self._review("rev-d-nopass"), status="approved", text=CLEAN_REPLY)
        off_bulk = self._bulk_scan(["d-off-era", "d-nopass"])
        self.assertEqual(off_bulk, (["d-nopass", "d-off-era"], {}))  # OFF: bulk never required an AI review
        self.assertEqual(self._daily("d-off-era"), (True, {}))
        self.assertEqual(self._daily("d-nopass"), (False, {"ai_review_not_passed": 1}))
        self._active_from_db(datetime.now(timezone.utc) - timedelta(hours=1))
        self._pass_draft("d-current", V.knowledge_gate_release_marker())
        self._pass_draft("d-other", "kgr_other@" + "0" * 16)
        ids = ["d-current", "d-off-era", "d-other", "d-nopass"]
        eligible, blocked = self._bulk_scan(ids)
        self.assertEqual(eligible, ["d-current"])
        self.assertEqual(blocked, {"knowledge_review_version_missing": 1, "knowledge_review_release_mismatch": 1, "ai_review_not_passed": 1})
        daily = {d: self._daily(d) for d in ids}
        self.assertEqual(daily, {
            "d-current": (True, {}),
            "d-off-era": (False, {"knowledge_review_version_missing": 1}),
            "d-other": (False, {"knowledge_review_release_mismatch": 1}),
            "d-nopass": (False, {"ai_review_not_passed": 1}),
        })


if __name__ == "__main__":
    import unittest

    unittest.main()
