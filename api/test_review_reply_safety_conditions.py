import unittest

from review_reply_safety_conditions import (
    FINDING_SELF_JUDGMENT,
    VERDICT_CONTINUE,
    VERDICT_NARROWED,
    VERDICT_NONE,
    VERDICT_NORMAL,
    assess_stop_guidance,
    narrows_stop_condition,
)

# HR-01 verification set: stop instruction attached to a persistence / severity / "not temporary" condition.
NARROWED = (
    "지금 반응이 일시적인 반응이 아니라고 판단되시면 사용을 중단하시는 게 맞습니다.",
    "가려움, 붉어짐, 따가움 등의 일시적인 것이 아니라고 판단되신다면 즉시 사용을 중단해주셔야 하십니다.",
    "지금의 가려움이 일시적인 것이 아니고 알러지라고 판단이 되신다면 사용을 중단하셔야 하십니다.",
    "지금의 가려움이 일시적인 것이 아니라, 지속적이고 알러지라고 판단이 되신다면 사용을 중단하셔야 하십니다.",
    "일시적인 알러지 반응이 아니라 장기적인 알러지 반응이시라면 사용을 중단하셔야 하십니다.",
    "증상이 계속되면 사용을 중단하고 전문의와 상담해 주세요.",
    "사용 중 불편함이 계속된다면 제품 사용을 중단하시고, 피부 상태를 확인해 보시는 것을 권장드립니다.",
    "이러한 증상이 지속된다면 사용을 중단하시고, 피부 상태를 확인해 보시는 것이 좋습니다.",
    "불편감이 지속된다면 사용을 중단하시고, 필요 시 전문의와 상담해 주시기 바랍니다.",
    "계속 불편하시다면 사용을 잠시 중단하시고 상태를 확인해 보시길 부탁드립니다.",
    "가려움이 심해지면 사용을 멈춰 주세요.",
    "증상이 심하신 경우 사용을 중지해 주세요.",
    "붉은 기가 가라앉지 않으면 사용을 중단해 주세요.",
    "따가움이 하루 이상 지속되면 바로 중단해 주세요.",
    "따가움이 계속되거나 알러지라고 판단이 되신다면 사용을 중단하셔야 하십니다.",
    "혹여 지속적으로 열감이 많이 불편하시다면 사용을 중단하셔야 하십니다.",
    "두통이 반복적이시어 알러지가 의심 되신다면 일단 중단하시는 것도 좋으실 거 같습니다.",
    "만약 이런 반응이 일시적인 것이 아니라고 판단되신다면 고객님의 안전을 위해 무리해서 사용하시기보다 사용을 중단하시는 것을 권해드려요.",
    "증상이 오래 가면 그때 사용을 멈추시면 됩니다.",
    "가려움이 나아지지 않으시면 사용을 중단해 주시기 바랍니다.",
    "피부가 예민하시다면 사용을 중단하시고, 피부 상태를 확인해 보시는 것이 좋습니다.",
    "피부가 예민하신 경우에는 사용을 중단하시고, 팔 안쪽에 소량을 발라 피부 반응을 확인해 보시는 것이 좋습니다.",
    "피부가 예민할 경우에는 사용을 중단하시고 피부 상태를 확인해 주세요.",
)
CONTINUE = (
    "약간의 따가움은 일시적인 현상이니 계속 사용하셔도 괜찮습니다.",
    "가려움은 적응 기간이라 꾸준히 사용하시면 좋아집니다. 계속 사용하셔도 됩니다.",
    "두피가 조금 따가우셔도 사용을 중단하실 필요는 없습니다.",
)
# Normal safety guidance must not be blocked (gate G).
NORMAL = (
    "사용 중 이상이 있으면 즉시 사용을 중단하고, 증상이 지속되면 전문의와 상담해 주세요.",
    "피부에 불편감이 느껴지신 경우에는 즉시 사용을 중단하시고, 필요하시다면 전문의와 상담해보시는 것을 권장드립니다.",
    "다만, 얼굴 피부에 발진이 있으시다면 사용을 중단하시고 피부 상태를 확인해 보시는 것이 좋습니다.",
    "사용 중단을 권장드리며, 피부 상태가 계속 불편하시다면 전문의 상담을 받으시는 것이 좋습니다.",
    "사용 중단 후 피부 상태를 확인하시고, 증상이 계속되시면 전문의 상담을 권장드립니다.",
    "고객님의 건강과 안전이 가장 우선이니 즉시 사용을 중단해 주시고, 증상이 지속되신다면 약국이나 병원을 방문해 진료를 받아보시기를 권해드립니다.",
    "헤나 염색을 하시고 불편감이 있으시다면 참지 마시고 사용을 즉시 중단하시기 바랍니다.",
    "사용중 조금이라도 불편하시거나 알러지 반응이라고 느껴지신다면 사용을 중단 하셔야 하십니다.",
    "불편한 증상 있으시다면 바로 사용을 중단해주시기 바랍니다.",
    "가려움이나 붉어짐이 생기면 바로 씻어내고 사용을 멈춰 주세요.",
    "우선 사용은 중단하시고 피부 상태를 먼저 살펴봐 주시길 부탁드립니다.",
    "피부가 예민한 경우에는 사용 전 팔 안쪽에 소량을 발라 반응을 확인해 주시고, 불편감이 느껴지시면 사용을 중단해 주시길 권장드립니다.",
    "알러지 반응으로 보이면 바로 사용 중단을 권고 드리고 있습니다.",
    "이상 반응이 나타나면 즉시 중단하시고 증상이 심하면 피부과 진료를 받으세요.",
    "가려움 증상이 오래 지속되셨기 때문에, 고객님의 건강과 안전을 위해 가급적 당분간은 제품 사용을 즉시 중단해 주시기를 권해드립니다.",
)
NOT_SAFETY = (
    "염색 2~3일 전에는 린스 사용을 중단하시고, 염색 당일에도 샴푸만 해 주세요.",
    "트리트먼트, 린스를 중단을 하시고 레드 2 : 브라운 8 비율로 반복해 주세요.",
    "택배사 집하 및 배송 업무가 중단되어 상품 출고 진행이 어려웠습니다.",
    "레드 2시간 후 브라운 2시간 염색해 주세요.",
    "자극이 없어 계속 사용하셔도 됩니다.",
    "100% 천연 식물이라 알레르기 반응만 없으시다면 일주일에 한 번씩 자주 사용하셔도 괜찮습니다.",
    "증상이 지속되거나 심한 경우 전문의와 상담해 주세요.",
)


class StopGuidanceTests(unittest.TestCase):
    def test_narrowed_stop_conditions_are_blocked(self) -> None:
        for text in NARROWED:
            with self.subTest(text=text):
                result = assess_stop_guidance(text)
                self.assertEqual(result["verdict"], VERDICT_NARROWED, result["findings"])
                self.assertTrue(narrows_stop_condition(text))

    def test_continue_despite_symptom_is_blocked(self) -> None:
        for text in CONTINUE:
            with self.subTest(text=text):
                self.assertEqual(assess_stop_guidance(text)["verdict"], VERDICT_CONTINUE)

    def test_normal_safety_guidance_is_not_blocked(self) -> None:
        for text in NORMAL:
            with self.subTest(text=text):
                result = assess_stop_guidance(text)
                self.assertFalse(result["blocking"], result["findings"])
                self.assertEqual(result["verdict"], VERDICT_NORMAL)

    def test_non_safety_stop_words_are_not_blocked(self) -> None:
        for text in NOT_SAFETY:
            with self.subTest(text=text):
                self.assertFalse(assess_stop_guidance(text)["blocking"])

    def test_self_judgment_condition_is_warning_only(self) -> None:
        result = assess_stop_guidance("알러지라고 판단되시면 사용을 중단하셔야 하십니다.")
        self.assertFalse(result["blocking"])
        self.assertIn(FINDING_SELF_JUDGMENT, result["warnings"])

    def test_doctor_only_on_persistence_after_immediate_stop_is_normal(self) -> None:
        text = "불편하시면 바로 사용을 멈추시고, 계속 불편하시면 피부과 진료를 받아 주세요."
        self.assertEqual(assess_stop_guidance(text)["verdict"], VERDICT_NORMAL)

    def test_empty_text(self) -> None:
        self.assertEqual(assess_stop_guidance("")["verdict"], VERDICT_NONE)


if __name__ == "__main__":
    unittest.main()
