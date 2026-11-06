import hashlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import review_reply_generation_v3 as V

RECORD = {
    "applicability_id": "rec-1", "request_id": "req-1", "supersedes_record_id": "ROOT", "source_id": "src",
    "entry_key": "html:x", "entry_content_sha256": "0" * 64, "decision": "APPROVED", "products_json": "[]",
    "condition": None, "created_at": "2026-10-10T09:41:54.8936+00:00",
}


def release_body(base_units, records=(RECORD,), **over):
    digest = V.knowledge_records_digest(list(records), V.KNOWLEDGE_GATE_APPLICABILITY_FIELDS)
    body = {
        "schema": V.KNOWLEDGE_GATE_SCHEMA,
        "release_id": "kgr_unittest",
        "status": V.KNOWLEDGE_GATE_STATUS,
        "activation": {"approved_at": "2026-10-26T00:00:00+00:00", "approval_ref": "TEST_ONLY", "approved_by_role": "owner"},
        "guide_sha256": hashlib.sha256(V.GUIDE_PATH.read_bytes()).hexdigest(),
        "decision_record_count": digest["count"],
        "decision_records_sha256": digest["sha256"],
        "decisions_through": digest["through"],
        "policy_decision_count": 0,
        "policy_decisions_sha256": V.knowledge_records_digest([], V.KNOWLEDGE_GATE_POLICY_FIELDS)["sha256"],
        "units": {u["unit_key"]: {"products": {p: {"state": "APPROVED", "condition": None} for p in u["products"]}} for u in base_units},
    }
    body.update(over)
    return body


def write_release(path: Path, body: dict, body_sha: str | None = None) -> None:
    sha = body_sha or hashlib.sha256(V._gate_canon(body)).hexdigest()
    path.write_text(json.dumps({"body": body, "body_sha256": sha}, ensure_ascii=False), encoding="utf-8")
    V._GATE_CACHE.update(key=None, state=None)


class GateEnvMixin:
    def _gate_setup(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "release.json"
        self.base = V._load_base_guide_units()
        self.env = {k: os.environ.get(k) for k in (V.KNOWLEDGE_GATE_ENV, V.KNOWLEDGE_GATE_RELEASE_ENV)}
        V._GATE_CACHE.update(key=None, state=None)
        V._GATE_DB_RECORDS.update(applicability=None, policy=None)

    def _gate_teardown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        V._GATE_CACHE.update(key=None, state=None)
        V._GATE_DB_RECORDS.update(applicability=None, policy=None)
        self.tmp.cleanup()

    def _on(self):
        os.environ[V.KNOWLEDGE_GATE_ENV] = "on"
        os.environ[V.KNOWLEDGE_GATE_RELEASE_ENV] = str(self.path)


class KnowledgeGateTest(GateEnvMixin, unittest.TestCase):
    def setUp(self):
        self._gate_setup()

    def tearDown(self):
        self._gate_teardown()

    def _active(self, body):
        write_release(self.path, body)
        V.register_knowledge_gate_records([RECORD], None)
        self._on()

    def _unit(self, n_products):
        return next(u for u in self.base if len(u["products"]) >= n_products and "헤어팩" in u["products"])

    def test_flag_off_ignores_valid_release(self):
        write_release(self.path, release_body(self.base))
        V.register_knowledge_gate_records([RECORD], None)
        os.environ.pop(V.KNOWLEDGE_GATE_ENV, None)
        os.environ[V.KNOWLEDGE_GATE_RELEASE_ENV] = str(self.path)
        self.assertEqual(V.knowledge_gate_status()["mode"], "OFF")
        self.assertEqual(V.load_guide_units(), self.base)
        self.assertIsNone(V.knowledge_gate_auto_post_blocker())
        self.assertEqual(V.knowledge_gate_release_marker(), "")
        self.assertIsNone(V.knowledge_gate_review_blocker("", None))
        self.assertEqual(V.knowledge_gate_version_tag(), "")

    def test_all_approved_keeps_every_unit_and_adds_scope_only(self):
        self._active(release_body(self.base))
        status = V.knowledge_gate_status()
        self.assertEqual(status["mode"], "ACTIVE")
        self.assertEqual(V.knowledge_gate_version_tag(), f"gate=kgr_unittest:{status['body_sha256'][:12]}")
        marker = V.knowledge_gate_release_marker()
        self.assertEqual(marker, f"kgr_unittest@{status['body_sha256'][:16]}")
        src = f"AI_REVIEW:PASS:-:m:ok [kgr={marker}]"
        self.assertEqual(V.knowledge_gate_review_blocker(src, datetime(2026, 10, 25, 23, tzinfo=timezone.utc)),
                         "knowledge_review_before_activation")
        self.assertIsNone(V.knowledge_gate_review_blocker(src, datetime(2026, 10, 26, tzinfo=timezone.utc)))
        gated = V.load_guide_units()
        self.assertEqual(len(gated), len(self.base))
        for g, b in zip(gated, self.base):
            self.assertEqual({k: v for k, v in g.items() if k not in ("scope", "basis")}, b)
            self.assertEqual(set(g["scope"]), set(b["products"]))

    def test_partial_revoke_narrows_products_and_label(self):
        unit = self._unit(2)
        body = release_body(self.base)
        body["units"][unit["unit_key"]]["products"]["헤어팩"]["state"] = "REVOKED"
        self._active(body)
        gated = {u["unit_key"]: u for u in V.load_guide_units()}
        self.assertNotIn("헤어팩", gated[unit["unit_key"]]["products"])
        self.assertNotIn(unit["unit_key"], {u["unit_key"] for u in V.product_guide_reference(list(gated.values()), ["헤어팩"])})
        label = V._scope_label(gated[unit["unit_key"]], ["레드 헤나", "헤어팩"])
        self.assertTrue(label.startswith("[적용 제품: "))
        self.assertNotIn("헤어팩", label)

    def test_hold_and_excluded_block_pending_and_unlisted_stay(self):
        a, b = [u for u in self.base if "헤어팩" not in u["products"]][:2]
        body = release_body(self.base)
        for p in a["products"]:
            body["units"][a["unit_key"]]["products"][p]["state"] = "HOLD"
        for p in b["products"]:
            body["units"][b["unit_key"]]["products"][p]["state"] = "PENDING"
        c = self._unit(2)
        body["units"][c["unit_key"]]["products"].pop("헤어팩")
        self._active(body)
        gated = {u["unit_key"]: u for u in V.load_guide_units()}
        self.assertNotIn(a["unit_key"], gated)
        self.assertEqual(gated[b["unit_key"]]["products"], b["products"])
        self.assertIn("헤어팩", gated[c["unit_key"]]["products"])

    def test_condition_and_conflict_label(self):
        unit = self._unit(2)
        body = release_body(self.base)
        body["units"][unit["unit_key"]]["products"]["헤어팩"].update(condition="단독 사용", state=V.KNOWLEDGE_GATE_CONFLICTED)
        self._active(body)
        gated = {u["unit_key"]: u for u in V.load_guide_units()}
        self.assertIn("헤어팩", gated[unit["unit_key"]]["products"])
        self.assertEqual(V._scope_label(gated[unit["unit_key"]], ["헤어팩"]),
                         "[적용 제품: 헤어팩 / 조건: 단독 사용 / 적용성 상충: 확정 근거 아님] ")
        other = [p for p in gated[unit["unit_key"]]["products"] if p != "헤어팩"][0]
        self.assertNotIn("상충", V._scope_label(gated[unit["unit_key"]], [other]))
        self.assertEqual(V._scope_label(self.base[0], ["헤어팩"]), "")

    def test_records_digest_is_source_independent(self):
        class Row:
            pass

        row = Row()
        for k, v in RECORD.items():
            setattr(row, k, v)
        row.created_at = datetime(2026, 10, 10, 9, 41, 54, 893600, tzinfo=timezone.utc)
        f = V.KNOWLEDGE_GATE_APPLICABILITY_FIELDS
        self.assertEqual(V.knowledge_records_digest([row], f), V.knowledge_records_digest([RECORD], f))

    def test_invalid_state_fails_closed_never_falls_back(self):
        b = self.base
        cases = {
            "SCHEMA_MISMATCH": (release_body(b, schema="x"), None, [RECORD], None),
            "BODY_SHA_MISMATCH": (release_body(b), "0" * 64, [RECORD], None),
            "STATUS_NOT_OPERATIONAL": (release_body(b, status="LOCAL_PREP_NOT_OPERATIONAL"), None, [RECORD], None),
            "GUIDE_SHA_MISMATCH": (release_body(b, guide_sha256="f" * 64), None, [RECORD], None),
            "NO_OPERATIONAL_DECISIONS": (release_body(b, decision_record_count=0), None, [RECORD], None),
            "UNIT_COVERAGE_MISMATCH": (release_body(b, units={}), None, [RECORD], None),
            "UNIT_PRODUCTS_MISMATCH": (release_body(b, units={**release_body(b)["units"], b[0]["unit_key"]: {"products": {"없는 제품": {"state": "APPROVED"}}}}), None, [RECORD], None),
            "UNIT_STATE_INVALID": (release_body(b, units={**release_body(b)["units"], b[0]["unit_key"]: {"products": {p: {} for p in b[0]["products"]}}}), None, [RECORD], None),
            "RELEASE_ID_INVALID": (release_body(b, release_id="x"), None, [RECORD], None),
            "ACTIVATION_MISSING": (release_body(b, activation=None), None, [RECORD], None),
            "DB_RECORDS_UNVERIFIED": (release_body(b), None, None, None),
            "DB_RECORDS_MISMATCH": (release_body(b), None, [RECORD, {**RECORD, "applicability_id": "rec-2"}], None),
            "POLICY_RECORDS_MISMATCH": (release_body(b), None, [RECORD], [{"decision_id": "d1", "created_at": "2026-10-11T00:00:00+00:00"}]),
        }
        self._on()
        for reason, (body, bad_sha, records, policy) in cases.items():
            with self.subTest(reason=reason):
                write_release(self.path, body, bad_sha)
                V.register_knowledge_gate_records(records, policy)
                self.assertEqual(V.knowledge_gate_status(), {"active": False, "mode": "FAIL_CLOSED", "reason": reason, "release_id": None})
                with self.assertRaises(V.GenerationV3Error) as cm:
                    V.load_guide_units()
                self.assertEqual((cm.exception.code, cm.exception.detail), (V.KNOWLEDGE_GATE_FAIL_CLOSED_CODE, reason))
                self.assertEqual(V.knowledge_gate_auto_post_blocker(), f"{V.KNOWLEDGE_GATE_FAIL_CLOSED_CODE}:{reason}")
                self.assertEqual(V.knowledge_gate_version_tag(), f"gate=FAIL_CLOSED:{reason}")
        self.path.write_text("{not json", encoding="utf-8")
        V._GATE_CACHE.update(key=None, state=None)
        self.assertEqual(V.knowledge_gate_status()["reason"], "RELEASE_UNREADABLE")
        self.path.unlink()
        self.assertEqual(V.knowledge_gate_status()["reason"], "RELEASE_MISSING")
        with self.assertRaises(V.GenerationV3Error):
            V.load_guide_units()
        os.environ.pop(V.KNOWLEDGE_GATE_RELEASE_ENV)
        self.assertEqual(V.knowledge_gate_status()["reason"], "RELEASE_MISSING")


if __name__ == "__main__":
    unittest.main()
