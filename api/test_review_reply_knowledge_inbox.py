"""지식 검토함 (Owner 2026-12-09): lanes, sentence rule and read-only endpoints over the TEST_ONLY fixtures."""
import os
import unittest

import review_reply_knowledge_inbox as inbox
from unittest import mock

import review_reply_knowledge_simple_review as sr
from test_review_reply_knowledge_claim_approval import ADMIN, L_BROWN, L_RED, MARKETING, U_BROWN_PALE, U_RATIO_5_5, ClaimApprovalApiBase
from db import SessionLocal

BASE = "/reviews/reply-knowledge/simple-review/inbox"


class SocialSentenceTest(unittest.TestCase):
    def test_greetings_thanks_and_agreement_are_not_knowledge(self):
        for text in (
            "만족할만한 효과를 보셨다니 정말 기쁩니다.",
            "소중한 리뷰 남겨주셔서 진심으로 감사드립니다.",
            "브라운 헤나 사용해 주셔서 감사합니다.",
            "고객님 말씀처럼 정말 좋으셨다니 저희도 뿌듯합니다.",
            "앞으로도 더 노력하겠습니다. 별점 5점 부탁드립니다!",
            "불편을 드려 죄송합니다.",
        ):
            self.assertTrue(inbox.is_social_sentence(text), text)

    def test_a_fact_inside_a_friendly_sentence_stays_knowledge(self):
        for text in (
            "감사합니다. 레드는 2시간 정도 두시면 됩니다.",
            "항상 고객님들의 건강을 위해 최상위 유기농 제품으로 품질 유지하고 있습니다.",
            "감사합니다. 당일 또는 다음날 발송됩니다.",
            "사용 전 패치 테스트 부탁드립니다.",
            "흰머리 커버가 잘 되셨다니 기쁩니다.",
            "브라운(쪽빛을 내는 식물)",
            "당일 또는 다음날",
        ):
            self.assertFalse(inbox.is_social_sentence(text), text)

    def test_empty_text_is_not_social(self):
        self.assertFalse(inbox.is_social_sentence(""))
        self.assertFalse(inbox.is_social_sentence("별점 5점"))


class FragmentSentenceTest(unittest.TestCase):
    """Owner 2026-12-10: link pieces and few-word fragments are not knowledge."""

    def test_link_pieces_and_short_fragments(self):
        for text in ("youtube.", "https://www.", "naver.", "v=XZGUrnn9TBc https://www.", "https://smartstore.",
                     "com/thesujata/products/11043833896", "좋은 인연", "구매", "+ 헤어캡", "이벤트 의견"):
            self.assertTrue(inbox.is_fragment_sentence(text), text)

    def test_short_facts_and_real_sentences_stay(self):
        for text in ("브라운8 레드2 비율로", "레드 2시간", ") 100% 천연입니다.", "동봉된 패치 테스트를", "브라운(쪽빛을 내는 식물)",
                     "v=XZGUrnn9TBc 사용가이드 동영상 링크 보내드리오니 참고 부탁드립니다.",
                     "최근 삼푸가 리뉴얼 되어 출시되었습니다.", ""):
            self.assertFalse(inbox.is_fragment_sentence(text), text)

    def test_owner_examples_are_not_knowledge(self):
        for text in ("재구매를 언제든지 환영합니다!", "또 뵙기를 기대합니다!", "수자타 헤나입니다."):
            self.assertTrue(inbox.is_social_sentence(text) or inbox.is_fragment_sentence(text), text)
        self.assertFalse(inbox.is_social_sentence("색이 진하게 나옵니다. 감사합니다."))
        # a usage hint with 염색이 stays knowledge
        self.assertFalse(inbox.is_social_sentence("모발의 수분과 반죽의 수분이 적당하시면 염색이 잘되오니 참고 부탁드립니다."))

    def test_lane(self):
        self.assertEqual(inbox.lane_for(None, {"aspects": []}, {}, {}, ["youtube.", "https://www."]),
                         (inbox.LANE_NOT_KNOWLEDGE, [inbox.P_FRAGMENT]))
        self.assertEqual(inbox.lane_for(None, {"aspects": []}, {}, {}, ["youtube.", "구매해 주셔서 정말 감사합니다"]),
                         (inbox.LANE_NOT_KNOWLEDGE, [inbox.P_SOCIAL]))


class LaneOrderTest(unittest.TestCase):
    unit = {"unit_key": "u", "aspects": ["STATEMENT"], "members": []}

    def lane(self, sentences, conflict=(), caution=(), decided=False, evidence=()):
        with mock.patch.object(inbox, "conflict_points", lambda *a: list(conflict)),                 mock.patch.object(inbox, "caution_codes", lambda *a: list(caution)):
            triage = {"payload": {"evidence": [{"type": t} for t in evidence]}}
            return inbox.lane_for(None, self.unit, {"decided": decided}, triage, sentences)

    def test_first_match_wins(self):
        self.assertEqual(self.lane(["감사합니다"], decided=True)[0], inbox.LANE_DECIDED)
        # a greeting is excluded even when a rule flags it (e.g. an echoed efficacy word)
        self.assertEqual(self.lane(["효과를 보셨다니 기쁩니다"], caution=["EFFICACY"]), (inbox.LANE_NOT_KNOWLEDGE, [inbox.P_SOCIAL]))
        self.assertEqual(self.lane(["레드는 2시간"], conflict=[inbox.P_PEER_DIFFERS], caution=["EFFICACY"])[0], inbox.LANE_CONFLICT)
        self.assertEqual(self.lane(["레드는 2시간"], caution=["SAFETY_ASSURANCE"]), (inbox.LANE_CAUTION, ["SAFETY_ASSURANCE"]))
        self.assertEqual(self.lane(["레드는 2시간"], evidence=["OFFICIAL_K2"]), (inbox.LANE_READY, [inbox.P_OFFICIAL_MATCH]))
        self.assertEqual(self.lane(["레드는 2시간"]), (inbox.LANE_READY, [inbox.P_PRACTICE_ONLY]))

    def test_unreadable_sources_are_never_auto_excluded(self):
        self.assertEqual(self.lane([])[0], inbox.LANE_READY)
        self.assertEqual(self.lane(["감사합니다", "레드는 2시간"])[0], inbox.LANE_READY)


class InboxApiTest(ClaimApprovalApiBase):
    def test_every_unit_has_one_lane_and_saving_is_reported_unavailable_off_the_nas_store(self):
        r = self.client.get(BASE, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        lanes = body["lanes"]
        self.assertEqual(set(lanes), set(inbox.LANES))
        self.assertEqual(sum(v for v in lanes.values() if v is not None), body["total"])
        self.assertIn("available", body["save"])
        self.assertEqual(body["save"]["single_store"], "NAS_OPERATIONAL")

    def test_items_are_filtered_by_lane_and_carry_points(self):
        for lane in inbox.LANES:
            r = self.client.get(f"{BASE}/items", params={"lane": lane, "limit": 100}, headers=ADMIN)
            self.assertEqual(r.status_code, 200, r.text)
            for it in r.json()["items"]:
                self.assertEqual(it["lane"], lane)
                self.assertIn("points", it)
                self.assertIn("source_kinds", it)

    def lanes(self):
        inbox._CACHE.update({"key": None, "rows": None})
        lane_of = {}
        for lane in inbox.LANES:
            for it in self.client.get(f"{BASE}/items", params={"lane": lane, "limit": 100}, headers=ADMIN).json()["items"]:
                for k in it["unit_keys"]:
                    lane_of[k] = it
        return lane_of

    def test_unverifiable_peer_is_a_note_and_a_substantive_peer_is_a_conflict(self):
        it = self.lanes()[U_RATIO_5_5]
        self.assertNotEqual(it["lane"], inbox.LANE_CONFLICT, it)
        self.assertIn(inbox.P_PEER_UNVERIFIED, it["points"])
        with mock.patch.object(inbox.conflict_check, "assess",
                               lambda ctx, unit: {"status": inbox.conflict_check.SUBSTANTIVE, "candidate": True, "peers": []}):
            it = self.lanes()[U_RATIO_5_5]
        self.assertEqual(it["lane"], inbox.LANE_CONFLICT, it)
        self.assertIn(inbox.P_PEER_DIFFERS, it["points"])
        inbox._CACHE.update({"key": None, "rows": None})

    def test_unit_detail_lists_originals_and_other_replies(self):
        r = self.client.get(f"{BASE}/units/{U_RATIO_5_5}", headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(d["unit_key"], U_RATIO_5_5)
        self.assertTrue(d["originals"])
        self.assertIn("guide_differs", d)
        self.assertIn("other_replies", d)
        self.assertEqual(self.client.get(f"{BASE}/units/nope", headers=ADMIN).status_code, 404)

    def test_list_approval_is_refused_while_saving_is_not_available(self):
        with mock.patch.dict(os.environ, {inbox.ca.WRITE_ENV: "0"}):
            r = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5]}, headers=ADMIN)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["detail"]["code"], "INBOX_APPROVE_SAVE_NOT_AVAILABLE")
        self.assertEqual(self.client.post(f"{BASE}/approve", json={"unit_keys": []}, headers=ADMIN).status_code, 400)
        self.assertIn(self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5]}, headers=MARKETING).status_code, (401, 403))

    def test_list_approval_saves_through_the_single_write_path_once(self):
        # the 5:5 fixture is simple-approvable once K2 states it and the unverifiable peer is set aside
        p = mock.patch.object(inbox.conflict_check, "assess", lambda ctx, unit: {"status": inbox.conflict_check.NONE, "candidate": False, "peers": []})
        p.start()
        self.addCleanup(p.stop)
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        sr._QUEUE.update({"key": None, "rows": None, "triage": None})
        inbox.reset_cache()
        r = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5, "nope"]}, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        by = {x["unit_key"]: x for x in r.json()["results"]}
        self.assertEqual(by[U_RATIO_5_5]["status"], "SAVED", by)
        self.assertEqual(by["nope"]["status"], "NOT_FOUND")
        with SessionLocal() as db:
            rows = db.query(inbox.ca.ReviewReplyKnowledgeClaimApproval).filter_by(approval_unit_key=U_RATIO_5_5).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].note, inbox.LIST_NOTE)
        self.assertTrue(rows[0].request_id.startswith("inbox:"))
        # the unit is now decided: it leaves the open lanes; pressing again stores nothing new
        lane = self.lanes()[U_RATIO_5_5]["lane"]
        self.assertEqual(lane, inbox.LANE_DECIDED)
        again = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5]}, headers=ADMIN).json()["results"][0]
        self.assertIn(again["status"], ("NOT_APPROVABLE", "DUPLICATE"), again)

    def test_a_conflicting_unit_can_be_excluded_or_held_from_the_row(self):
        # the 5:5 fixture needs the detailed review: it cannot be list-approved but it can be excluded
        r = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5], "action": "EXCLUDE", "reason": "INCORRECT",
                                                     "note": "사용법 앱 5:5 기준이 맞음"}, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["results"][0]["status"], "SAVED", r.json())
        with SessionLocal() as db:
            rows = db.query(inbox.ca.ReviewReplyKnowledgeClaimApproval).filter_by(approval_unit_key=U_RATIO_5_5).all()
        self.assertEqual([(x.decision, x.exclusion_reason) for x in rows], [("EXCLUDED", "INCORRECT")])
        self.assertIn("사용법 앱 5:5 기준이 맞음", rows[0].note)
        self.assertEqual(self.lanes()[U_RATIO_5_5]["lane"], inbox.LANE_DECIDED)
        # a decided unit is not decided again from the inbox
        again = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5], "action": "HOLD", "reason": "EVIDENCE_CONFLICTED"}, headers=ADMIN)
        self.assertEqual(again.json()["results"][0]["status"], inbox.LIST_NOT_APPROVABLE)

    def test_admin_approves_an_opened_conflicting_row_through_the_unchanged_contract(self):
        # Owner 2026-12-09: the admin reads the whole sentence, the other replies and the guide, then approves; a peer
        # conflict no longer stops it, locked aspects are held and a partial approval is restated by the admin
        self.k2("html:ratio:red_brown", [L_RED, L_BROWN])
        sr._QUEUE.update({"key": None, "rows": None, "triage": None})
        inbox.reset_cache()
        d = self.client.get(f"{BASE}/units/{U_RATIO_5_5}", headers=ADMIN).json()
        plan = d["admin_plan"]
        self.assertTrue(plan["available"], plan)
        self.assertIn("RATIO", plan["approved_aspects"])
        body = {"unit_keys": [U_RATIO_5_5], "action": "ADMIN_APPROVE", "note": "다른 답글과 비교함"}
        if plan["needs_statement"]:
            short = self.client.post(f"{BASE}/approve", json=body, headers=ADMIN).json()["results"][0]
            self.assertEqual((short["status"], short["code"]), (inbox.LIST_NOT_APPROVABLE, "APPROVED_STATEMENT_REQUIRED"))
            body["statement"] = "레드와 브라운을 5:5 비율로 섞어 사용합니다."
        r = self.client.post(f"{BASE}/approve", json=body, headers=ADMIN)
        self.assertEqual(r.json()["results"][0]["status"], "SAVED", r.json())
        with SessionLocal() as db:
            row = db.query(inbox.ca.ReviewReplyKnowledgeClaimApproval).filter_by(approval_unit_key=U_RATIO_5_5).one()
        self.assertIn(row.decision, ("APPROVED", "APPROVED_WITH_LIMIT"))
        self.assertIn("검토함 관리자 승인", row.note)
        self.assertEqual(self.lanes()[U_RATIO_5_5]["lane"], inbox.LANE_DECIDED)

    def test_admin_approval_explains_a_unit_that_stays_locked(self):
        d = self.client.get(f"{BASE}/units/{U_BROWN_PALE}", headers=ADMIN)
        if d.status_code == 404:
            self.skipTest("brown-alone fixture not in the inbox")
        plan = d.json()["admin_plan"]
        self.assertFalse(plan["available"] and not plan["held_aspects"], plan)
        self.assertNotIn("RESULT_COLOR", plan["approved_aspects"])

    def test_hold_needs_a_known_reason(self):
        bad = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5], "action": "HOLD", "reason": "X"}, headers=ADMIN)
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5], "action": "DELETE"}, headers=ADMIN).status_code, 400)
        r = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5], "action": "HOLD", "reason": "EVIDENCE_CONFLICTED"}, headers=ADMIN)
        self.assertEqual(r.json()["results"][0]["status"], "SAVED", r.json())
        with SessionLocal() as db:
            row = db.query(inbox.ca.ReviewReplyKnowledgeClaimApproval).filter_by(approval_unit_key=U_RATIO_5_5).one()
        self.assertEqual((row.decision, row.hold_reason), ("HOLD", "EVIDENCE_CONFLICTED"))

    def test_detailed_review_units_are_not_saved_from_the_list(self):
        r = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5]}, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["results"][0]["status"], inbox.LIST_NEEDS_DETAIL, r.json())

    def test_invalid_lane_and_reader_role(self):
        self.assertEqual(self.client.get(f"{BASE}/items", params={"lane": "X"}, headers=ADMIN).status_code, 400)
        self.assertIn(self.client.get(BASE, headers=MARKETING).status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()


class HennaDurationOwnerDecisionTest(unittest.TestCase):
    """Owner 2026-12-09: henna time is not fixed; at least 2 hours, 2-3 hours depending on the person."""

    def test_two_to_three_hours_is_the_guide_time(self):
        import review_reply_knowledge_claim_values as cv
        for v in ("HOURS=2", "HOURS=2.5", "HOURS=3", "HOURS=2-3"):
            self.assertTrue(cv.henna_duration_ok(v), v)
        for v in ("HOURS=1", "HOURS=4", "HOURS=1-2", "HOURS=2-4", "HOURS=48", "MINUTES=120", "DAYS=2"):
            self.assertFalse(cv.henna_duration_ok(v), v)

    def test_a_minimum_time_wording_is_allowed_in_an_admin_sentence_for_henna_only(self):
        ca = inbox.ca
        henna = {"products": ["P_HENNA_RED"], "values": ["HOURS=2"], "aspects": ["DURATION"]}
        ca._check_revision_scope(henna, "레드는 2시간 이상 둡니다", ["DURATION"])
        with self.assertRaises(ca.ApprovalError):
            ca._check_revision_scope(henna, "레드는 최대 2시간 둡니다", ["DURATION"])
        with self.assertRaises(ca.ApprovalError):
            ca._check_revision_scope(dict(henna, products=["P_HAIRPACK_DAMAGE_CARE"]), "2시간 이상 둡니다", ["DURATION"])

    def test_only_a_same_day_recommendation_is_read_as_one(self):
        """Owner 2026-12-09: the next day is recommended (red oxidises first, then brown dyes darker)."""
        ca = inbox.ca
        for t in ("당일 또는 다음날(더 추천)", "당일 보다는 다음날 더 추천드리는데", "레드 후 다음날 브라운이 더 진하게 됩니다"):
            self.assertFalse(ca.same_day_preferred(t), t)
        for t in ("당일에 하시는 게 더 좋습니다", "당일 바로 하시는 것이 가장 잘 됩니다", "당일 추천드립니다"):
            self.assertTrue(ca.same_day_preferred(t), t)

    def test_a_24_or_48_hour_value_is_a_wait_only_when_written_as_one(self):
        """Owner 2026-12-09: "1~2일 후", "48시간 이내" are the same waiting comparison as the next day."""
        ca = inbox.ca
        rx = ca.WAIT_HOURS_RE
        for t in ("레드 후 48시간 이내 브라운", "24시간 후 브라운", "최대 48시간 안에 해주셔야"):
            self.assertTrue(rx.search(t), t)
        for t in ("레드는 48시간 두세요", "24시간 염색"):
            self.assertFalse(rx.search(t), t)
        self.assertTrue({"DAYS=1", "DAYS=2", "DAYS=1-2"} <= ca.OWNER_DECISION_VALUES["D12"]["values"]["INTERVAL"])
        self.assertEqual(ca.OWNER_DECISION_VALUES["D12"]["outside_flags"], set())


class ReplyKnowledgeExclusionTest(ClaimApprovalApiBase):
    """Owner 2026-12-10: knowledge taken from review replies and Q&A answers is excluded from approval. The lists stay
    readable as reference; nothing is saved through the single write path while the exclusion is on (the default)."""

    def setUp(self):
        super().setUp()
        os.environ.pop(inbox.ca.REPLY_EXCLUSION_ENV, None)

    def test_exclusion_is_on_by_default_and_only_an_explicit_off_lifts_it(self):
        self.assertTrue(inbox.ca.reply_knowledge_excluded())
        for value in ("", "1", "on", "yes"):
            with mock.patch.dict(os.environ, {inbox.ca.REPLY_EXCLUSION_ENV: value}):
                self.assertTrue(inbox.ca.reply_knowledge_excluded(), value)
        for value in ("0", "off", "false", "no"):
            with mock.patch.dict(os.environ, {inbox.ca.REPLY_EXCLUSION_ENV: value}):
                self.assertFalse(inbox.ca.reply_knowledge_excluded(), value)

    def test_screens_report_the_exclusion_and_stay_readable(self):
        for path in (BASE, f"{BASE}/blocked"):
            r = self.client.get(path, headers=ADMIN)
            self.assertEqual(r.status_code, 200, r.text)
            save = r.json()["save"]
            self.assertFalse(save["available"], path)
            self.assertEqual(save["reason"], "REPLY_KNOWLEDGE_EXCLUDED", path)
            self.assertTrue(save["reply_knowledge_excluded"], path)
            self.assertEqual(save["exclusion_record"], "OPC-20261210-REPLY-KNOWLEDGE-EXCLUDED", path)
        r = self.client.get(f"{BASE}/items", params={"lane": inbox.LANE_CONFLICT, "limit": 5}, headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)

    def test_no_approval_is_saved_through_any_path(self):
        r = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5]}, headers=ADMIN)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["detail"]["reason"], "REPLY_KNOWLEDGE_EXCLUDED")
        r = self.client.post(f"{BASE}/blocked/approve", json={"unit_keys": [U_RATIO_5_5], "reason": "원문을 모두 읽고 승인합니다"},
                             headers=ADMIN)
        self.assertEqual(r.status_code, 409, r.text)
        r = self.client.post("/reviews/reply-knowledge/claim-approvals", json={"request_id": "excl-1"}, headers=ADMIN)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["detail"]["code"], "REPLY_KNOWLEDGE_EXCLUDED")
        with SessionLocal() as db:
            self.assertEqual(db.query(inbox.ca.ReviewReplyKnowledgeClaimApproval).count(), 0)


class KnowledgeOverviewTest(ClaimApprovalApiBase):
    """Owner 2026-12-10: the page leads with the confirmed guide facts the generator uses and the decided topics."""

    def test_overview_lists_the_generator_facts_and_decided_topics(self):
        import review_reply_generation_v3 as v3
        import review_reply_knowledge_confirmed as confirmed

        r = self.client.get(f"{BASE}/overview", headers=ADMIN)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual({f["unit_key"] for f in body["facts"]}, {u["unit_key"] for u in v3.load_guide_units()})
        by_key = {f["unit_key"]: f for f in body["facts"]}
        self.assertEqual(by_key["opc5:ratio:red3-brown7"]["record"], "OPC-20261210-CONFLICTS")
        self.assertEqual(by_key["opc5:ratio:red3-brown7"]["group"], "ratio")
        self.assertEqual(by_key["opc5:ratio:red3-brown7"]["source_kind"], "OWNER_DECISION")
        self.assertEqual(sum(g["count"] for g in body["groups"]), len(body["facts"]))
        held = {h["unit_key"] for h in body["held"]}
        self.assertIn("opc3:storage:leftover-paste", held)
        self.assertFalse(held & set(by_key))
        topics = {t["claim_type"]: t for t in body["topics"]}
        for ct in ("MIXING_RATIO", "COLOR_RESULT", "USAGE_DURATION", "USAGE_INTERVAL", "SAFETY_CAUTION", "STORAGE"):
            self.assertEqual(topics[ct]["status"], "DECIDED", ct)
        self.assertEqual(topics["EXCHANGE_RETURN"]["status"], "NO_DECISION_NEEDED")
        self.assertEqual(len(body["guide_sha256"]), 64)
        self.assertEqual(confirmed._group_of("SERVICE_POLICY"), ("service", "운영 안내"))
        self.assertEqual(self.client.get(f"{BASE}/overview").status_code in (401, 403), True)
