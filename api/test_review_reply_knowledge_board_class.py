"""Board display classes: rule-detected risk first, then judgement, then non-claim candidates confirmed by wording,
otherwise product / condition scope. A class never approves, excludes or changes a stored decision."""
import unittest

import review_reply_knowledge_board_class as bc

LOCKED = "LOCKED_ASPECT"
NON_CLAIM_REASONS = frozenset({LOCKED, "CONDITION_UNRESOLVED", "BUNDLE_MEMBERS_DIFFER"})


def member(n, listing="L_HENNA_SINGLE", role="COMPANY_GUIDANCE"):
    return {"knowledge_id": f"rrk:naver_review:{n}", "span": [0, 5], "listing_id": listing, "assertion_role": role}


def unit(**over):
    base = {"claim_type": "OTHER_INFO", "aspects": ["STATEMENT"], "products": ["UNKNOWN"], "values": [],
            "condition_status": "NOT_STATED", "risk_flags": [], "context_flags": [],
            "members": [member(1), member(2)]}
    return base | over


def classify(u, reasons=(LOCKED,), differences=()):
    return bc.classify(u, list(reasons), LOCKED, NON_CLAIM_REASONS, list(differences))


def excerpts(u, texts):
    return {bc_ref(m): ({"status": "OK", "text": t} if t is not None else {"status": "SOURCE_CHANGED"})
            for m, t in zip(u["members"], texts)}


def bc_ref(m):
    return m["knowledge_id"]


class BoardClassTest(unittest.TestCase):
    def test_rule_detected_risk_wins_over_every_other_class(self):
        u = unit(claim_type="SAFETY_CAUTION", context_flags=["STOP_GUIDANCE_NARROWED_STOP_CONDITION"])
        c = classify(u)
        self.assertEqual((c["class"], c["risk_codes"]), (bc.RISK, ["STOP_GUIDANCE_NARROWED"]))
        self.assertEqual(classify(u, reasons=("CONFLICT_CANDIDATE",))["class"], bc.RISK)

    def test_an_n0_only_color_result_flag_stays_a_risk_topic(self):
        u = unit(claim_type="COLOR_RESULT", aspects=["RESULT_COLOR"], products=["P_HENNA_BROWN"],
                 risk_flags=["D07_BROWN_ALONE_COLOR_UNAPPROVED"])
        c = classify(u)
        self.assertEqual((c["class"], c["risk_codes"], c["risk_uncorroborated"]), (bc.RISK, ["UNAPPROVED_COLOR_RESULT"], True))
        corroborated = unit(claim_type="COLOR_RESULT", aspects=["RESULT_COLOR"], context_flags=["D07_BROWN_ALONE"])
        self.assertNotIn("risk_uncorroborated", classify(corroborated))

    def test_a_reason_outside_the_locked_aspect_keeps_the_unit_for_judgement(self):
        self.assertEqual(classify(unit(), reasons=("CONFLICT_CANDIDATE",))["class"], bc.JUDGEMENT)

    def test_greeting_and_customer_echo_are_non_claim_candidates(self):
        self.assertEqual(classify(unit())["non_claim_basis"], bc.GENERAL)
        echo = unit(claim_type="EFFICACY_CLAIM", aspects=["EFFICACY"], risk_flags=["COSMETIC_EFFICACY_UNVERIFIED"],
                    context_flags=["EFFICACY_CONCEPT_COLOR"], condition_status="INCONSISTENT",
                    members=[member(1, role=bc.ECHO), member(2, role=bc.ECHO)])
        c = classify(echo, reasons=(LOCKED, "CONDITION_UNRESOLVED"))
        self.assertEqual((c["class"], c["non_claim_basis"]), (bc.NON_CLAIM, bc.ECHO))

    def test_a_product_fact_in_the_registry_never_becomes_non_claim(self):
        for over in ({"values": ["RATIO=5:5"]}, {"aspects": ["STATEMENT", "RATIO"]}, {"claim_type": "CERTIFICATION_CLAIM"},
                     {"context_flags": ["SAFETY_OR_SUPERIORITY_ASSURANCE_EXPRESSION"]},
                     {"members": [member(1), member(2, role="CONDITIONAL_EXPECTATION")]}):
            self.assertEqual(classify(unit(**over))["class"], bc.SCOPE, over)
        # a seller efficacy claim (not an echo of the customer) stays knowledge
        seller = unit(claim_type="EFFICACY_CLAIM", aspects=["EFFICACY"], risk_flags=["COSMETIC_EFFICACY_UNVERIFIED"])
        self.assertEqual(classify(seller)["class"], bc.SCOPE)
        self.assertEqual(classify(unit(), differences=("MEMBER_RISK",))["class"], bc.SCOPE)
        # an owner-decision scope keeps the unit with the knowledge even when the wording is a greeting
        self.assertEqual(classify(unit(), reasons=(LOCKED, "OWNER_DECISION_HOLD"))["class"], bc.SCOPE)

    def test_wording_confirms_only_social_sentences_without_product_facts(self):
        u = unit()
        cls = classify(u)
        for texts in (["새해 복 많이 받으세요^^", "다음에는 별점 5점 부탁드립니다."],
                      ["만족할만한 결과가 나오시면 좋겠습니다.", "항상 애용부탁드립니다."]):
            self.assertEqual(bc.confirm_non_claim(u, cls, excerpts(u, texts), bc_ref)["class"], bc.NON_CLAIM, texts)
        for texts, reason in ((["감사합니다", "저희는 염모제로 허가 받은 상품입니다."], bc.NON_CLAIM_WORDING_FACT),
                              (["감사합니다", "얼굴에 사용은 하지 말아주세요."], bc.NON_CLAIM_WORDING_FACT),
                              (["감사합니다", "택배는 내일 출발합니다."], bc.NON_CLAIM_WORDING_FACT),
                              (["감사합니다", "자주 해주시면 분명 다름을 느끼실 거 같습니다."], bc.NON_CLAIM_WORDING_FACT),
                              (["감사합니다", None], bc.NON_CLAIM_WORDING_UNAVAILABLE)):
            out = bc.confirm_non_claim(u, cls, excerpts(u, texts), bc_ref)
            self.assertEqual((out["class"], out["non_claim_rejected"]), (bc.SCOPE, reason), texts)

    def test_scope_basis_separates_family_only_from_unidentified_and_condition(self):
        self.assertEqual(classify(unit(claim_type="MIXING_RATIO", aspects=["RATIO"]))["scope_basis"], ["PRODUCT_FAMILY_ONLY"])
        lost = unit(claim_type="MIXING_RATIO", aspects=["RATIO"], members=[member(1), member(2, listing="L_UNKNOWN")])
        self.assertEqual(classify(lost)["scope_basis"], ["PRODUCT_UNIDENTIFIED"])
        cond = unit(claim_type="MIXING_RATIO", aspects=["RATIO"], products=["P_HENNA_RED"], condition_status="CONTEXT_AMBIGUOUS")
        self.assertEqual(classify(cond, reasons=(LOCKED, "CONDITION_UNRESOLVED"))["scope_basis"], ["CONDITION_UNRESOLVED"])

    def test_product_families_are_counted_and_mixing_is_flagged(self):
        u = unit(claim_type="CERTIFICATION_CLAIM", members=[member(1), member(2), member(3, listing="L_HAIRPACK")])
        c = classify(u)
        self.assertEqual(c["listing_families"], {"FAM_HENNA_POWDER": 2, "FAM_HERB_HAIRPACK": 1})
        self.assertTrue(c["families_mixed"])
        self.assertFalse(classify(unit())["families_mixed"])


if __name__ == "__main__":
    unittest.main()
