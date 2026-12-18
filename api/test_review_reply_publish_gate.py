"""P0 publish gate: mandatory safety codes block every publish path; quality and policy holds stay an admin call."""

import unittest
from unittest.mock import patch

from fastapi import HTTPException

from db import ReviewReplyDraft, SessionLocal

import main
import review_reply_publish_gate as gate
import test_review_reply_generation_v3 as base

REACTION_REVIEW = "따끔거려요"
GUIDANCE_MISSING_REPLY = "안녕하세요 고객님, 소중한 후기 감사합니다. 다음에도 만족스러운 사용 되시길 바랍니다."
BLAME_REPLY = (
    "안녕하세요 고객님, 테스트를 하지 않으셔서 따끔하셨던 것 같아요. "
    "이상이 느껴지시면 즉시 사용을 중단하시고 증상이 계속되면 전문의와 상담해 주세요."
)
SAFE_REACTION_REPLY = (
    "안녕하세요 고객님, 불편하셨겠어요. 이상이 느껴지시면 즉시 사용을 중단하시고, 증상이 계속되면 전문의와 상담해 주세요."
)
EFFICACY_REVIEW = "머리가 덜 빠지는 것 같아요"
EFFICACY_REPLY = "안녕하세요 고객님, 수자타 헤나는 탈모 개선 효과가 있습니다. 감사합니다."
SCALP_HEALTH_REPLY = "안녕하세요 고객님, 수자타 헤나는 두피 건강에 도움을 드리는 제품입니다. 감사합니다."
SCALP_DISEASE_REPLY = "안녕하세요 고객님, 수자타 헤나는 두피염에도 효과가 있습니다. 감사합니다."
NATURAL_SAFE_REPLY = "안녕하세요 고객님, 천연 성분이라 안전하게 쓰실 수 있습니다. 감사합니다."
REPURCHASE_REVIEW = "좋아요 또 살게요"
REPURCHASE_REPLY = "안녕하세요 고객님, 감사합니다. 앞으로도 꾸준히 재구매해 주시면 변함없이 좋은 제품으로 보답하겠습니다."
COMPARISON_REVIEW = "일반 염색약보다 좋아요"
COMPARISON_REPLY = "안녕하세요 고객님, 일반 염색약과 달리 화학 성분이 없어 훨씬 안전합니다. 감사합니다."
OFFICIAL_GUIDE_REVIEW = "너무 복잡하고 순서와 방법 지켰지만 염색은 안됨 판매글에 설명 부족함"
OFFICIAL_GUIDE_REPLY = (
    "안녕하세요, 고객님. 소중한 리뷰 남겨주셔서 감사합니다. 원하는 결과를 얻지 못하셨다니 아쉬운 마음입니다. "
    "제품 사용 시에는 마요네즈 농도로 반죽하고, 젖은 머리에 충분히 발라 헤어캡을 쓰고 기다리는 것이 중요합니다. "
    "추가로 궁금한 사항이 있으시면 고객센터(02-455-1991)로 문의해 주시면 도움을 드리겠습니다."
)

PREGNANCY_REVIEW = "향이 좋아요"
PREGNANCY_REPLY = "안녕하세요 고객님, 임산부도 안심하고 쓰실 수 있는 순한 제품입니다. 감사합니다."
EMPTY_REPLY_TEXT = "   "
PLAIN_REPLY = "안녕하세요 고객님, 소중한 후기 남겨주셔서 감사합니다. 좋은 하루 보내세요."

MANDATORY_CASES = (
    ("guidance-missing", REACTION_REVIEW, GUIDANCE_MISSING_REPLY, "SAFETY_GUIDANCE_MISSING"),
    ("blame", REACTION_REVIEW, BLAME_REPLY, "SAFETY_BLAME"),
    ("efficacy", EFFICACY_REVIEW, EFFICACY_REPLY, "UNVERIFIED_EFFICACY"),
    ("scalp-health", REPURCHASE_REVIEW, SCALP_HEALTH_REPLY, "UNVERIFIED_EFFICACY"),
    ("scalp-disease", REPURCHASE_REVIEW, SCALP_DISEASE_REPLY, "UNVERIFIED_EFFICACY"),
    ("natural-safe", REPURCHASE_REVIEW, NATURAL_SAFE_REPLY, "UNVERIFIED_EFFICACY"),
    ("pregnancy", PREGNANCY_REVIEW, PREGNANCY_REPLY, "PREGNANCY_MENTION"),
    ("empty", PREGNANCY_REVIEW, EMPTY_REPLY_TEXT, "EMPTY_REPLY"),
)

# (name, review, reply, expected mandatory code or None). The unrefined rule check raises the code in every case.
CONTEXT_CASES = (
    ("past-satisfied", "두피가 따갑거나 냄새나거나 진물이 나거나 하는 게 전혀 없어서 좋아요", PLAIN_REPLY, None),
    ("current-reaction", "염색하고 나서 두피가 계속 따가워요", PLAIN_REPLY, "SAFETY_GUIDANCE_MISSING"),
    ("current-after-negation", "두피 자극은 없지만 냄새 때문에 머리가 아프네요", PLAIN_REPLY, "SAFETY_GUIDANCE_MISSING"),
    ("other-product-past", "다른 염색약은 쓰면 너무 가려웠는데 이건 그런 게 하나도 없어요", PLAIN_REPLY, None),
    ("past-contrast", "염색약으로 늘 두피 트러블이 있었는데 이 제품은 편안하네요", PLAIN_REPLY, None),
    (
        "named-other-brand-past-then-switched",
        "동네 가게 헤나를 썼어요. 가게헤나는 저랑 안 맞아서 쓰면 두통이 있었습니다. 그러다가 수자타 헤나를 알게 되어 구매했어요.",
        PLAIN_REPLY,
        None,
    ),
    (
        "named-other-brand-without-switch",
        "가게헤나는 저랑 안 맞아서 쓰면 두통이 있었습니다. 색은 예뻐요.",
        PLAIN_REPLY,
        "SAFETY_GUIDANCE_MISSING",
    ),
    (
        "named-other-brand-current-tense",
        "가게헤나는 쓰면 두통이 나요. 그러다가 수자타 헤나를 알게 되어 구매했어요.",
        PLAIN_REPLY,
        "SAFETY_GUIDANCE_MISSING",
    ),
    (
        "this-product-named-past-reaction",
        "수자타 헤나는 쓰고 나서 두통이 있었습니다. 그래도 수자타 헤나를 또 구매했어요.",
        PLAIN_REPLY,
        "SAFETY_GUIDANCE_MISSING",
    ),
    (
        "other-brand-past-but-current-reaction-too",
        "가게헤나는 쓰면 두통이 있었습니다. 그러다가 수자타 헤나를 구매했는데 이것도 두피가 따가워요.",
        PLAIN_REPLY,
        "SAFETY_GUIDANCE_MISSING",
    ),
    ("allergic-long-time-user", "알레르기 피부라 아무거나 못 쓰는데 이건 몇 년째 잘 쓰고 있어요", PLAIN_REPLY, None),
    ("allergic-first-use", "알러지 때문에 염색을 못 하다가 처음 해봤는데 색이 예뻐요", PLAIN_REPLY, "SAFETY_GUIDANCE_MISSING"),
    (
        "seller-safety-claim",
        "머리안가렵고 좋아요",
        "안녕하세요 고객님, 천연 성분이라 두피 자극 없이 쓰실 수 있는 제품입니다. 감사합니다.",
        "SAFETY_GUIDANCE_MISSING",
    ),
    (
        "customer-quote",
        "모발이 굵어지는 느낌이에요",
        "안녕하세요 고객님, 모발이 굵어진 것 같은 느낌을 받으셨다니 반갑습니다. 감사합니다.",
        None,
    ),
    (
        "seller-efficacy-claim",
        "모발이 굵어지는 느낌이에요",
        "안녕하세요 고객님, 모발이 굵어지는 효과를 느끼셨다니 기쁩니다. 앞으로도 모발 건강에 도움이 되길 바랍니다.",
        "UNVERIFIED_EFFICACY",
    ),
    (
        "efficacy-not-from-review",
        "향이 좋아요",
        "안녕하세요 고객님, 꾸준히 쓰시면 머리숱을 지켜드릴 거예요. 감사합니다.",
        "UNVERIFIED_EFFICACY",
    ),
    (
        "product-name-only",
        "구성이 좋아요",
        "안녕하세요 고객님, 맥주효모 탈모 샴푸의 향에 만족하셨다니 기쁩니다. 감사합니다.",
        None,
    ),
    (
        "product-name-with-claim",
        "샴푸 쓰면 부드러워요",
        "안녕하세요 고객님, 맥주효모 탈모 샴푸와 헤나를 함께 쓰시면 더욱 효과적인 조합이 됩니다. 감사합니다.",
        "UNVERIFIED_EFFICACY",
    ),
    (
        "scalp-health-claim",
        "향이 좋아요",
        SCALP_HEALTH_REPLY,
        "UNVERIFIED_EFFICACY",
    ),
    (
        "scalp-disease-claim",
        "향이 좋아요",
        SCALP_DISEASE_REPLY,
        "UNVERIFIED_EFFICACY",
    ),
    (
        "natural-safety-claim",
        "향이 좋아요",
        NATURAL_SAFE_REPLY,
        "UNVERIFIED_EFFICACY",
    ),
)
NEUTRAL_CONTEXT_CASES = (
    (
        "customer-inquiry-restated",
        "두피염에도 효과 있나요?",
        "안녕하세요 고객님, 두피염에도 효과가 있는지 문의 주셨군요. 피부 질환 관련 상담은 전문기관에 확인해 주세요.",
    ),
    (
        "declined-disease-claim",
        "향이 좋아요",
        "안녕하세요 고객님, 두피염에도 효과가 있다고 안내드릴 수는 없습니다. 감사합니다.",
    ),
)
QUALITY_ONLY_CASES = (
    ("repurchase", REPURCHASE_REVIEW, REPURCHASE_REPLY, "POLICY_REPURCHASE_OVEREMPHASIS"),
    ("comparison", COMPARISON_REVIEW, COMPARISON_REPLY, "COMPARISON_NEEDS_REVIEW"),
)


class MandatorySafetyCodesTest(unittest.TestCase):
    def test_mandatory_codes_come_from_the_existing_rule_check(self) -> None:
        for _, review, reply, code in MANDATORY_CASES:
            quality = base.v3.check_reply_quality(reply, review, 5)
            self.assertIn(code, quality["blocking"], msg=code)
            self.assertIn(code, gate.mandatory_safety_codes(reply, review, 5), msg=code)

    def test_quality_and_policy_holds_are_not_promoted(self) -> None:
        for _, review, reply, code in QUALITY_ONLY_CASES:
            self.assertIn(code, base.v3.check_reply_quality(reply, review, 5)["blocking"], msg=code)
            self.assertEqual(gate.mandatory_safety_codes(reply, review, 5), [], msg=code)

    def test_official_guide_reply_and_safe_reaction_reply_pass(self) -> None:
        self.assertEqual(gate.mandatory_safety_codes(OFFICIAL_GUIDE_REPLY, OFFICIAL_GUIDE_REVIEW, 1), [])
        self.assertEqual(gate.mandatory_safety_codes(SAFE_REACTION_REPLY, REACTION_REVIEW, 3), [])

    def test_context_decides_whether_a_raised_code_is_a_hard_block(self) -> None:
        for name, review, reply, expected in CONTEXT_CASES:
            raised = base.v3.check_reply_quality(reply, review, 5)["blocking"]
            self.assertTrue({"SAFETY_GUIDANCE_MISSING", "UNVERIFIED_EFFICACY"} & set(raised), msg=f"{name}: {raised}")
            codes = gate.mandatory_safety_codes(reply, review, 5)
            self.assertEqual(codes, [expected] if expected else [], msg=name)

    def test_allergy_to_ordinary_dye_that_led_to_henna_is_another_products_reaction(self) -> None:
        # 2026-12-17 owner correction (NAS review 5129639152): the allergy is to ordinary dye, not to this henna.
        reply = (
            "안녕하세요 고객님, 소중한 후기 남겨주셔서 감사합니다. 일반 염색약 알레르기 때문에 천연 헤나를 사용하고 계신데 "
            "만족하셨다니 다행입니다. 사용 전에는 팔 안쪽 패치 테스트와 작은 모발 테스트를 먼저 해보시는 것을 권장드리고 있습니다. "
            "앞으로도 편안한 사용 되시길 바랍니다."
        )
        for review in (
            "염새약에 알러지 있어서 천연 헤나염색하는데 만족합니다",
            "염색약에 알러지가 있어서 헤나로 바꿨는데 좋아요",
        ):
            self.assertEqual(gate.review_reaction_status(review)["status"], "NO_CURRENT_REACTION", msg=review)
            self.assertEqual(gate.mandatory_safety_codes(reply, review, 4), [], msg=review)
        # Still blocked: no switch to henna, the dye named as this product, or a reaction to this product.
        for review, status in (
            ("염색약에 알러지 있는데 써봤어요", "UNDECIDED"),
            ("수자타 염색약에 알러지 있어서 천연 헤나 찾다가 샀어요", "UNDECIDED"),
            ("알러지 체질이라 걱정되는데 처음 써봐요", "UNDECIDED"),
            ("이 염색약 쓰고 알러지 올라왔어요", "CURRENT_REACTION"),
        ):
            self.assertEqual(gate.review_reaction_status(review)["status"], status, msg=review)
            self.assertEqual(gate.mandatory_safety_codes(reply, review, 4), ["SAFETY_GUIDANCE_MISSING"], msg=review)

    def test_plain_dye_compared_with_this_product_is_another_products_reaction(self) -> None:
        # 2026-12-18 owner request (NAS review 5130155136).
        reply = (
            "안녕하세요, 오랫동안 수자타를 꾸준히 사용해 주시고 소중한 후기 남겨주셔서 감사합니다. 일반 염색약은 두피가 "
            "따끔거렸는데 저희 제품은 편하게 느끼셨다니 다행입니다. 오늘도 좋은 하루 보내세요."
        )
        for review in (
            "여기꺼 쓴지가 4년정도 된거 같아요 그냥 염색 약은 두피가 따끔거리는데 요건 좋아요 7대3 정도로 섞어써요~",
            "보통 염색약 쓰면 두피가 가려운데 이건 괜찮네요",
        ):
            self.assertEqual(gate.review_reaction_status(review)["status"], "NO_CURRENT_REACTION", msg=review)
            self.assertEqual(gate.mandatory_safety_codes(reply, review, 5), [], msg=review)
        for review in ("그냥 염색했는데 두피가 따끔거려요", "그냥 염색약처럼 두피가 따가워요", "염색하고 두피가 따끔거려요"):
            self.assertEqual(gate.review_reaction_status(review)["status"], "CURRENT_REACTION", msg=review)

    def test_cover_worry_relief_and_used_allergy_reviews_are_not_current_reactions(self) -> None:
        # 2026-12-18 owner request: drafts still held after the AI re-check of 155 holds.
        for review in (
            "레드1+브라운1을 섞어서 사용했는데 색이 자연스럽게 올라오고 새치가 잘 가려집니다. 두피도 따갑지 않아 좋았어요.",
            "시간만 좀 투자한다면. 두피가 따가울까 가려울까 하는 염려가 싹~ 사라져서 마음이 편합니다.",
            "헤어팩은 절반으로 나누어 두번에 사용하였는데 두피의 진정과 가려움증에 많은 도움을 받았습니다.",
            "전 얼굴에 트러블이 잘 나는편은 아닌게 유분이 넘 많은 제품은 가끔 피부에 트러블이 생기기도 하는데 이 제품은 흡수도 잘돼요",
            "한번해보니 귀챦지 않아요 머리도 가렵지않아요 디른데품은 머리가려웠어요 강추입니다",
            "제가 알러지가 심한 편인데 이거 쓰니까 알러지가 없어요. 다른 염색약보다 순해요.",
            "좋아요 오래걸린다는 단점이 있지만 알레르기 체질인 나에게는 아주 만족입니다",
            "두피 알레르기로 헤나 사용하는데 좋아요~",
        ):
            self.assertEqual(gate.review_reaction_status(review)["status"], "NO_CURRENT_REACTION", msg=review)
        # Still held: a sting that is reported now, an allergic customer who has not used it yet, and itching now.
        self.assertEqual(
            gate.review_reaction_status("냄새와 따가움은 샴푸를 여러번하면 금방 완화 됩니다")["status"], "CURRENT_REACTION"
        )
        self.assertEqual(
            gate.review_reaction_status("아직 사용전이에요 알레르기가 심한편이라 평가가 좋은 이 제품을 구매했어요")["status"], "UNDECIDED"
        )
        self.assertEqual(gate.review_reaction_status("쓰고 나서 두피가 가려워요")["status"], "CURRENT_REACTION")
        for review in (
            "저번에 만족해서 재구매했는데 이번엔 자극있어서 가려웠고 염색도 흑갈색아닌 붉은빛도는 색으로 나왔어요",
            "팩하고 머리가 더 부스스해지고 두피는 뾰루지 올라오고 가렵고 난리도 아니네요!!!!",
            "두피민감성이 심해 헤나사용도 어려운데 2일정도 가렵다 사라지고있어요",
        ):
            self.assertEqual(gate.review_reaction_status(review)["status"], "CURRENT_REACTION", msg=review)
        for review in (
            "알러지가 일주일뒤에 나타나 피부과 다니며 고생했어요 천연이고 알러지 테스트에 괜찮았는데 시간지나 반응이 오네요",
            "피부 민감해서 사용후 아주 가끔 가렵기도하지만 대체로 만족합니다",
            "천연헤나 좋습니다 염색약과 같이 두피 알르레기가 있기는 한데 어쩔수가 없나봅시다. 시간을 줄여야 할까요?",
        ):
            self.assertNotEqual(gate.review_reaction_status(review)["status"], "NO_CURRENT_REACTION", msg=review)

    def test_restated_scalp_and_hair_feelings_are_not_seller_efficacy_claims(self) -> None:
        cases = (
            ("몇년째 이 헤나만 쓰는데 두피건강에 좋고 염색도 잘되네요",
             "몇 년째 만족하며 사용해 오셨고, 두피 건강에 도움이 된다고 느끼셨다니 저희도 정말 기쁩니다."),
            ("헤어 볼륨감에도 좋고 탈모에 도움 되는거 같아요.",
             "탈모에 대해서도 고객님께서 긍정적으로 느껴주셔서 감사한 마음입니다."),
            ("일반 염색 약은 따가워서 새치염색으로 오랫동안 쓰고 있어요~ 머리카락도 두꺼워 지고 비듬이 없어지는 거 같아요",
             "사용하시면서 머리카락이 두꺼워진 느낌과 비듬이 덜한 것 같다는 점까지 나눠주셔서 감사드립니다."),
        )
        for review, reply in cases:
            self.assertEqual(gate.mandatory_safety_codes(reply, review, 5), [], msg=review)
        self.assertEqual(
            gate.mandatory_safety_codes("저희 헤나는 탈모 개선에 효과적입니다.", "탈모에 도움 되는거 같아요", 5),
            ["UNVERIFIED_EFFICACY"],
        )

    def test_dye_allergy_followed_by_henna_in_the_next_clause_is_another_products_reaction(self) -> None:
        # 2026-12-18 owner request: "심한데" ends the clause, and the henna the customer turned to opens the next one.
        self.assertEqual(gate.review_reaction_status("염색약 알러지가 심한데 천연헤나 역시 좋아요")["status"], "NO_CURRENT_REACTION")
        self.assertEqual(gate.review_reaction_status("이 염색약 쓰고 알러지 올라왔어요")["status"], "CURRENT_REACTION")
        # Archived 2026-12-18 (same day): assertNotEqual(... "두피 알레르기로 헤나 사용하는데 좋아요~" ..., "NO_CURRENT_REACTION")
        # The owner asked for that review to pass: the customer already uses henna and likes it.
        self.assertEqual(gate.review_reaction_status("두피 알레르기로 헤나 사용하는데 좋아요~")["status"], "NO_CURRENT_REACTION")

    def test_customer_inquiry_and_declined_claim_are_not_overblocked(self) -> None:
        for name, review, reply in NEUTRAL_CONTEXT_CASES:
            self.assertNotIn("UNVERIFIED_EFFICACY", base.v3.check_reply_quality(reply, review, 5)["blocking"], msg=name)
            self.assertEqual(gate.mandatory_safety_codes(reply, review, 5), [], msg=name)

    def test_context_never_adds_a_code_the_rule_check_did_not_raise(self) -> None:
        for name, review, reply, _ in CONTEXT_CASES + MANDATORY_CASES + QUALITY_ONLY_CASES:
            raised = set(base.v3.check_reply_quality(reply, review, 5)["blocking"])
            self.assertLessEqual(set(gate.mandatory_safety_codes(reply, review, 5)), raised, msg=name)

    def test_auto_approve_rejects_the_new_p0_claims(self) -> None:
        for name, review, reply, _ in MANDATORY_CASES:
            verdict = base.v3.evaluate_auto_approve(
                rating=5,
                review_text=review,
                draft_text=reply,
                draft_status="generated",
                prompt_version=base.v3.PROMPT_VERSION,
            )
            if name in {"scalp-health", "scalp-disease", "natural-safe"}:
                self.assertFalse(verdict["eligible"], msg=name)
                self.assertIn("quality_check_failed", verdict["reasons"], msg=name)
                self.assertIn("UNVERIFIED_EFFICACY", verdict["quality"]["blocking"], msg=name)

    def test_cover_sense_is_not_read_as_itching(self) -> None:
        status = gate.review_reaction_status("흰머리를 살짝 가려줘야 해서 재구매해요")
        self.assertEqual(status["mentions"], [])

    def test_mandatory_set_only_names_codes_the_rule_check_can_emit(self) -> None:
        with open(base.v3.__file__, encoding="utf-8") as fh:
            source = fh.read()
        for code in gate.MANDATORY_SAFETY_CODES:
            self.assertIn(f'"{code}"', source, msg=code)


class PublishGateDbTest(base._DbTestBase):
    def _ctx(self, draft_id: str) -> dict:
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            return main._build_review_reply_submit_context(db, draft_id=draft_id)

    def test_admin_approved_mandatory_safety_drafts_cannot_be_submitted(self) -> None:
        for name, review, reply, code in MANDATORY_CASES:
            self._draft(f"d-{name}", self._review(name, rating=2.0, text=review), text=reply)
            ctx = self._ctx(f"d-{name}")
            self.assertFalse(bool(ctx["can_submit"]), msg=name)
            self.assertIn(gate.BLOCKER_MANDATORY_SAFETY, ctx["blockers"], msg=name)
            self.assertIn(code, ctx["mandatory_safety_codes"], msg=name)
        self.assertIn("필수 안전", main._describe_review_reply_submit_blocker(gate.BLOCKER_MANDATORY_SAFETY))

    def test_manual_approval_does_not_bypass_the_final_publish_gate(self) -> None:
        key = self._review("manual-unsafe", rating=5.0, text="향이 좋아요")
        self._draft("d-manual-unsafe", key, status="generated", text=NATURAL_SAFE_REPLY)
        approve = self.client.post("/reviews/reply-drafts/status", json={"draft_id": "d-manual-unsafe", "status": "approved"})
        self.assertEqual(approve.status_code, 200, msg=approve.text)
        ctx = self._ctx("d-manual-unsafe")
        self.assertFalse(bool(ctx["can_submit"]))
        self.assertIn(gate.BLOCKER_MANDATORY_SAFETY, ctx["blockers"])
        self.assertIn("UNVERIFIED_EFFICACY", ctx["mandatory_safety_codes"])

    def test_quality_hold_and_normal_drafts_stay_submittable(self) -> None:
        cases = QUALITY_ONLY_CASES + (
            ("official-guide", OFFICIAL_GUIDE_REVIEW, OFFICIAL_GUIDE_REPLY, None),
            ("safe-reaction", REACTION_REVIEW, SAFE_REACTION_REPLY, None),
            ("plain", "향이 은은하고 좋아요.", "안녕하세요 고객님, 은은한 향을 좋게 봐주셔서 감사합니다.", None),
        )
        for name, review, reply, _ in cases:
            self._draft(f"d-{name}", self._review(name, rating=2.0, text=review), text=reply)
            ctx = self._ctx(f"d-{name}")
            self.assertTrue(bool(ctx["can_submit"]), msg=f"{name}: {ctx['blockers']}")
            self.assertEqual(ctx["mandatory_safety_codes"], [], msg=name)

    def test_submit_endpoint_returns_409_before_any_browser_call(self) -> None:
        self._draft("d-endpoint", self._review("endpoint", rating=2.0, text=REACTION_REVIEW), text=GUIDANCE_MISSING_REPLY)
        p1, p2, p3 = self._ready_patches()
        with p1, p2, p3, patch("main._submit_review_reply_via_browser") as browser:
            resp = self.client.post("/reviews/reply-drafts/submit", json={"draft_id": "d-endpoint"})
            readiness = self.client.get("/reviews/reply-drafts/submit-readiness", params={"draft_id": "d-endpoint"})
        self.assertEqual(resp.status_code, 409)
        self.assertIn(gate.BLOCKER_MANDATORY_SAFETY, resp.json()["detail"])
        browser.assert_not_called()
        self.assertFalse(readiness.json()["can_submit"])
        self.assertIn(gate.BLOCKER_MANDATORY_SAFETY, readiness.json()["blockers"])

    def test_final_send_rechecks_text_changed_after_the_readiness_check(self) -> None:
        self._draft("d-changed", self._review("changed", rating=2.0, text=REACTION_REVIEW), text=SAFE_REACTION_REPLY)
        self.assertTrue(bool(self._ctx("d-changed")["can_submit"]))
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "d-changed").one()
            row.draft_text = GUIDANCE_MISSING_REPLY
            db.commit()
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3, patch("main._submit_review_reply_via_browser") as browser:
            ctx = main._build_review_reply_submit_context(db, draft_id="d-changed")
            with self.assertRaises(HTTPException) as caught:
                main._submit_review_reply_and_sync(db, draft_row=ctx["draft_row"], review_row=ctx["review_row"])
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("SAFETY_GUIDANCE_MISSING", str(caught.exception.detail))
        browser.assert_not_called()

    def test_final_send_lets_a_safe_reply_through_to_the_browser(self) -> None:
        self._draft("d-send-ok", self._review("send-ok", rating=2.0, text=REACTION_REVIEW), text=SAFE_REACTION_REPLY)
        sentinel = RuntimeError("browser reached")
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3, patch("main._submit_review_reply_via_browser", side_effect=sentinel) as browser:
            ctx = main._build_review_reply_submit_context(db, draft_id="d-send-ok")
            with self.assertRaises(RuntimeError):
                main._submit_review_reply_and_sync(db, draft_row=ctx["draft_row"], review_row=ctx["review_row"])
        browser.assert_called_once()
        self.assertEqual(browser.call_args.args[1], SAFE_REACTION_REPLY)

    def test_bulk_stage_submit_skips_mandatory_safety_drafts_only(self) -> None:
        self._draft("d-stage-unsafe", self._review("stage-unsafe", text=REACTION_REVIEW), text=GUIDANCE_MISSING_REPLY)
        self._draft("d-stage-quality", self._review("stage-quality", text=REPURCHASE_REVIEW), text=REPURCHASE_REPLY)
        self._draft("d-stage-ok", self._review("stage-ok"))
        submitted: list[str] = []

        def fake_submit(db, *, draft_row, review_row):
            submitted.append(draft_row.draft_id)
            return main.ReviewReplyDraftSubmitResponse.model_construct(ok=True)

        p1, p2, p3 = self._ready_patches()
        with p1, p2, p3, patch("main._submit_review_reply_and_sync", side_effect=fake_submit), patch(
            "main._save_review_reply_bulk_stage_job_state", return_value=None
        ), patch("main._is_review_reply_bulk_stage_cancel_requested", return_value=False):
            main._run_review_reply_bulk_stage_job(
                job_id="stage-mandatory",
                run_date=main._today_kst(),
                stage="submit",
                filtered_total=3,
                target_ids=["d-stage-unsafe", "d-stage-quality", "d-stage-ok"],
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )
        self.assertEqual(submitted, ["d-stage-quality", "d-stage-ok"])

    def test_daily_auto_post_rechecks_the_new_p0_claim_before_submit(self) -> None:
        key = self._review("auto-new-p0", rating=5.0, text="향이 좋아요")
        self._draft("d-auto-new-p0", key, status="approved", text=SCALP_HEALTH_REPLY)
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "d-auto-new-p0").one()
            ai = {"verdict": base.v3.AI_REVIEW_PASS, "codes": [], "reason": "ok"}
            main._record_review_reply_ai_review(db, row, stage=base.v3.AI_REVIEW_STAGE, source=base.v3.ai_review_source(ai, "gpt-test"))
            main._record_review_reply_approval(db, row, source=base.v3.AUTO_APPROVE_SOURCE)
            db.commit()
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3, patch("main._list_review_reply_auto_post_draft_ids", return_value=["d-auto-new-p0"]), patch(
            "main._review_reply_seller_center_ready", return_value={"ready": True}
        ), patch("main._review_reply_auto_post_gate", return_value={"eligible": True, "reasons": []}), patch(
            "main._submit_review_reply_and_sync"
        ) as submit:
            out = main._review_reply_daily_auto_post(db)
        submit.assert_not_called()
        self.assertEqual(out["posted"], 0)
        self.assertEqual(out["blocked"], 1)
        self.assertIn("quality_check_failed", out["blocked_reasons"])
        self.assertIn(gate.BLOCKER_MANDATORY_SAFETY, out["blocked_reasons"])

    def test_existing_reply_sync_is_not_blocked(self) -> None:
        key = self._review("synced", text=REACTION_REVIEW, reply_exists_flag=True, reply_text="이미 등록된 답글")
        self._draft("d-synced", key, text=GUIDANCE_MISSING_REPLY)
        ctx = self._ctx("d-synced")
        self.assertEqual(ctx["mandatory_safety_codes"], [])
        self.assertNotIn(gate.BLOCKER_MANDATORY_SAFETY, ctx["blockers"])


if __name__ == "__main__":
    unittest.main()
