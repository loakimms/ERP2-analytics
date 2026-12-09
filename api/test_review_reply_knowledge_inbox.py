"""지식 검토함 (Owner 2026-12-09): lanes, sentence rule and read-only endpoints over the TEST_ONLY fixtures."""
import os
import unittest

import review_reply_knowledge_inbox as inbox
from unittest import mock

from test_review_reply_knowledge_claim_approval import ADMIN, MARKETING, U_RATIO_5_5, ClaimApprovalApiBase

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

    def test_list_approval_writes_nothing_while_the_nas_store_is_not_available(self):
        with mock.patch.dict(os.environ, {inbox.ca.WRITE_ENV: "0"}):
            r = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5]}, headers=ADMIN)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["detail"]["code"], "INBOX_APPROVE_SAVE_NOT_AVAILABLE")
        self.assertEqual(self.client.post(f"{BASE}/approve", json={"unit_keys": []}, headers=ADMIN).status_code, 400)
        self.assertIn(self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5]}, headers=MARKETING).status_code, (401, 403))
        # where saving is available the list approval is still not connected (NAS store step) and writes nothing
        r = self.client.post(f"{BASE}/approve", json={"unit_keys": [U_RATIO_5_5]}, headers=ADMIN)
        self.assertIn(r.status_code, (409, 501), r.text)

    def test_invalid_lane_and_reader_role(self):
        self.assertEqual(self.client.get(f"{BASE}/items", params={"lane": "X"}, headers=ADMIN).status_code, 400)
        self.assertIn(self.client.get(BASE, headers=MARKETING).status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()
