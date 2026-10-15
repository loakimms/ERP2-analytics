import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

import main
import review_reply_generation_v3 as v3
from db import (
    AnalyticsJobRun,
    CollectionJobRun,
    CollectionTaskConfig,
    ReviewReplyDraftRevision,
    NaverReviewRaw,
    NaverReviewReplyRaw,
    ReviewReplyDraft,
    ReviewReplyFeedbackKnowledge,
    SessionLocal,
    init_db,
)
from review_reply_knowledge import (
    AUTHORSHIP_AI_CONFIRMED,
    AUTHORSHIP_HUMAN_CONFIRMED,
    AUTHORSHIP_LIKELY_AI,
    AUTHORSHIP_LIKELY_HUMAN,
    AUTHORSHIP_UNKNOWN,
)

TODAY = date(2026, 10, 11)
NOW_UTC = datetime(2026, 10, 11, 3, 0, 0)
HUMAN_STYLE_REPLY = "안녕하세요 고객님, 소중한 후기 남겨주셔서 감사합니다. 사용하시면서 불편한 점은 없으셨는지 늘 살피겠습니다."


def _gate(**overrides) -> dict:
    kwargs = dict(
        rating=5.0,
        review_text="향이 은은하고 머릿결이 부드러워졌어요.",
        review_written_at=TODAY - timedelta(days=2),
        draft_status="approved",
        prompt_version=v3.PROMPT_VERSION,
        draft_generated_at=NOW_UTC - timedelta(hours=5),
        draft_text="안녕하세요 고객님, 머릿결이 부드러워지셨다니 저희도 기쁩니다. 은은한 향까지 좋게 봐주셔서 감사합니다.",
        draft_published_at=None,
        reply_exists=False,
        today=TODAY,
        now_utc=NOW_UTC,
    )
    kwargs.update(overrides)
    return v3.evaluate_auto_post(**kwargs)


class AutoPostGateTest(unittest.TestCase):
    def test_recent_positive_v3_draft_is_auto_post_candidate(self) -> None:
        res = _gate()
        self.assertTrue(res["eligible"], msg=res)
        self.assertEqual(res["route"], v3.ROUTE_AUTO_POST_CANDIDATE)

    def test_one_to_three_stars_are_never_auto_post(self) -> None:
        for rating, route in ((1.0, v3.ROUTE_ADMIN_DIRECT), (2.0, v3.ROUTE_ADMIN_DIRECT), (3.0, v3.ROUTE_ADMIN_REVIEW), (None, v3.ROUTE_ADMIN_DIRECT)):
            res = _gate(rating=rating)
            self.assertFalse(res["eligible"], msg=rating)
            self.assertEqual(res["route"], route, msg=rating)

    def test_sensitive_reviews_are_routed_to_admin(self) -> None:
        for text in (
            "쓰고 나서 두피가 따가워요.",
            "알레르기 반응이 올라왔어요.",
            "환불 요청합니다.",
            "최악이에요 다시는 안 삽니다.",
        ):
            res = _gate(review_text=text)
            self.assertFalse(res["eligible"], msg=text)
            self.assertEqual(res["route"], v3.ROUTE_ADMIN_DIRECT, msg=text)
            self.assertIn("sensitive_review", res["reasons"], msg=text)

    def test_negated_skin_words_are_not_sensitive(self) -> None:
        for text in (
            "자극 없어요. 향도 좋아요.",
            "따가움 전혀 없고 순해요.",
            "가려움이 하나도 없어요.",
            "트러블 안 나고 좋네요.",
            "두피 자극이 없어서 재구매했어요.",
            "피부에 자극도 덜한것같아 계속 구매해요.",
            "두피자극이 적고 모발손상이 없어요.",
            "저자극 염색에 좋아요.",
            "가려움증이 없어 신기했어요.",
        ):
            self.assertEqual(v3.detect_sensitive(text), [], msg=text)

    def test_real_irritation_wording_stays_sensitive(self) -> None:
        for text in (
            "향은 좋은데 좀 자극적이에요.",
            "3일 후부터 목과 턱 부분에 가려움증 심해서 안타깝네요.",
            "얼굴에 두드러기와 빨간 반점이 생겼어요.",
            "자극이 심해요.",
        ):
            self.assertIn("skin_or_allergy", v3.detect_sensitive(text), msg=text)

    def test_old_v1_v2_drafts_are_excluded_but_review_age_is_not_limited(self) -> None:
        self.assertIn("draft_not_v3", _gate(prompt_version="review_reply_v2")["reasons"])
        self.assertIn("draft_not_v3", _gate(prompt_version="review_reply_v1")["reasons"])
        self.assertIn("draft_older_than_7d", _gate(draft_generated_at=NOW_UTC - timedelta(days=8))["reasons"])
        self.assertNotIn("review_older_than_30d", _gate(review_written_at=TODAY - timedelta(days=31))["reasons"])
        self.assertNotIn("review_older_than_30d", _gate(review_written_at=None)["reasons"])

    def test_tz_aware_generated_at_is_compared_in_utc(self) -> None:
        aware = datetime(2026, 10, 4, 4, 0, 0, tzinfo=timezone(timedelta(hours=9)))
        self.assertIn("draft_older_than_7d", _gate(draft_generated_at=aware)["reasons"])

    def test_replied_published_unapproved_and_failed_quality_are_blocked(self) -> None:
        self.assertIn("review_already_replied", _gate(reply_exists=True)["reasons"])
        self.assertIn("draft_already_published", _gate(draft_published_at=NOW_UTC)["reasons"])
        self.assertIn("draft_not_approved", _gate(draft_status="generated")["reasons"])
        res = _gate(draft_text="안녕하세요 고객님, 탈모 개선 효과를 보장합니다.")
        self.assertIn("quality_check_failed", res["reasons"])
        self.assertEqual(res["route"], v3.ROUTE_ADMIN_REVIEW)

    def test_seller_center_probe_interpretation_blocks_unknown(self) -> None:
        self.assertEqual(v3.interpret_seller_center_probe({"ok": True, "found": True, "has_comment": True})["state"], v3.SELLER_CENTER_REPLIED)
        self.assertEqual(v3.interpret_seller_center_probe({"ok": True, "found": True, "has_comment": False})["state"], v3.SELLER_CENTER_NOT_REPLIED)
        for raw in (
            {"ok": True, "found": False},
            {"ok": True, "found": False, "truncated": True},
            {"ok": False, "status": 401},
            {"ok": False, "error": "TypeError"},
            {"ok": True, "found": True, "has_comment": None},
            None,
        ):
            self.assertEqual(v3.interpret_seller_center_probe(raw)["state"], v3.SELLER_CENTER_UNKNOWN, msg=raw)

    def test_seller_center_search_request_window(self) -> None:
        self.assertIsNone(v3.seller_center_search_request("", TODAY, TODAY))
        self.assertIsNone(v3.seller_center_search_request("123", None, TODAY))
        req = v3.seller_center_search_request("123", TODAY, TODAY)
        self.assertEqual(req["fromDate"], "2026-10-10T00:00:00.000+09:00")
        self.assertEqual(req["toDate"], "2026-10-11T23:59:59.999+09:00")

    def test_daily_draft_window_is_three_days(self) -> None:
        self.assertEqual(v3.daily_draft_window(TODAY), (date(2026, 10, 9), TODAY))


class ReplyQualityTest(unittest.TestCase):
    def test_orange_complaint_misread_is_blocked(self) -> None:
        review = "색이 너무 오렌지색이에요. 생각보다 밝게 나왔어요."
        bad = v3.check_reply_quality("안녕하세요 고객님, 색상이 마음에 드셨다니 정말 기쁩니다.", review, 4)
        self.assertIn("SENTIMENT_MISREAD", bad["blocking"])
        good = v3.check_reply_quality(
            "안녕하세요 고객님, 생각보다 밝은 오렌지빛으로 나와 아쉬우셨을 것 같습니다. 남겨주신 의견 잘 살펴보겠습니다.",
            review,
            4,
        )
        self.assertNotIn("SENTIMENT_MISREAD", good["blocking"])

    def test_negated_satisfaction_acknowledgement_is_not_misread(self) -> None:
        res = v3.check_reply_quality("안녕하세요 고객님, 오렌지 색상이 마음에 드시지 않으셨군요.", "너무 오렌지이긴 한데요", 4)
        self.assertNotIn("SENTIMENT_MISREAD", res["blocking"])

    def test_blaming_customer_for_skin_reaction_is_blocked(self) -> None:
        review = "이 제품 사용하고 부작용이 처음 생겼어요. 테스트 없이 바로 사용해서 속상하네요."
        self.assertIn("skin_or_allergy", v3.detect_sensitive(review))
        bad = v3.check_reply_quality("불편을 드려 죄송합니다. 다음 번에는 패치 테스트를 통해 안전하게 사용하시길 바랍니다.", review, 1)
        self.assertIn("SAFETY_BLAME", bad["blocking"])
        good = v3.check_reply_quality(
            "불편을 드려 죄송합니다. 우선 사용을 중단하시고 증상이 계속되면 전문의 상담을 받아보시길 권해드립니다.", review, 1
        )
        self.assertNotIn("SAFETY_BLAME", good["blocking"])
        self.assertNotIn("SAFETY_GUIDANCE_MISSING", good["blocking"])
        later = v3.check_reply_quality("죄송합니다. 앞으로는 꼭 테스트 후 사용하시기를 권장드립니다. 사용을 중단해 주세요.", review, 1)
        self.assertIn("SAFETY_BLAME", later["blocking"])
        missing = v3.check_reply_quality("불편을 드려 죄송합니다. 건강한 피부 상태를 되찾으시길 바랍니다.", review, 1)
        self.assertIn("SAFETY_GUIDANCE_MISSING", missing["blocking"])
        msgs = v3.build_messages(
            product_title="수자타 레드 헤나", rating=1, option_text=None, review_text=review, guide={"facts": [], "rules": []}, examples=[]
        )
        self.assertIn("[피부 이상 리뷰]", msgs[1]["content"])

    def test_non_skin_review_has_no_safety_requirement(self) -> None:
        res = v3.check_reply_quality("후기 감사합니다. 머릿결이 좋아지셨다니 기쁩니다.", "자극 없고 머릿결 좋아요", 5)
        self.assertNotIn("SAFETY_GUIDANCE_MISSING", res["blocking"])

    def test_topic_cues_for_negated_wear_and_strong_orange(self) -> None:
        self.assertEqual(v3.guide_topics_for("머릿결이 나빠지지는 않네요"), [])
        self.assertIn("color", v3.guide_topics_for("두시간씩 네시간 동안 방치한거에 비해 오렌지빛이 강해요ㅜ"))
        self.assertNotIn(
            "SENTIMENT_MISREAD", v3.check_reply_quality("마음에 드셨다니 기쁩니다.", "레드가 진하게 잘 나와서 좋아요", 5)["blocking"]
        )

    def test_dwaemnida_form_counts_as_problem(self) -> None:
        self.assertIn("gray", v3.guide_topics_for("새치커버는 전혀 안됩니다"))
        self.assertIn("SENTIMENT_MISREAD", v3.check_reply_quality("새치 커버가 마음에 드셨다니 기쁩니다.", "새치커버는 전혀 안됩니다", 2)["blocking"])

    def test_efficacy_compensation_and_glyph_are_blocked(self) -> None:
        self.assertIn("UNVERIFIED_EFFICACY", v3.check_reply_quality("탈모 개선에 도움 드릴게요.", "좋아요", 5)["blocking"])
        self.assertIn("COMPENSATION_PROMISE", v3.check_reply_quality("바로 환불해 드리겠습니다.", "별로예요", 2)["blocking"])
        self.assertIn("NON_KOREAN_GLYPH", v3.check_reply_quality("감사합니다 顾客님.", "좋아요", 5)["blocking"])

    def test_cs_closing_without_question_is_warning(self) -> None:
        res = v3.check_reply_quality("감사합니다. 궁금한 점이 있으시면 언제든 문의 주세요.", "향이 좋아요.", 5)
        self.assertIn("UNNEEDED_CS_CLOSING", res["warnings"])

    def test_summary_records_missing_examples_and_guide(self) -> None:
        q = v3.check_reply_quality("감사합니다.", "좋아요", 5)
        text = v3.summarize_generation_qa(q, guide={"facts": []}, example_meta={"picked": 0, "picked_authorship": []})
        self.assertIn("review_reply_v3_qa=PASS", text)
        self.assertIn("NO_HUMAN_EXAMPLE", text)
        self.assertIn("NO_GUIDE_PRODUCT", text)
        text2 = v3.summarize_generation_qa(
            q, guide={"products": ["레드 헤나"], "topics": ["time"], "facts": []}, example_meta={"picked": 1, "picked_authorship": ["LIKELY_HUMAN"]}
        )
        self.assertIn("NO_GUIDE_UNIT", text2)
        self.assertIn("guide_topics=time", text2)


class GuideAndExampleTest(unittest.TestCase):
    def test_guide_units_load_and_select_only_matching_products(self) -> None:
        units = v3.load_guide_units()
        self.assertTrue(units)
        guide = v3.select_guide(
            units, product_title="수자타 레드 헤나 염색약 100g", review_text="새치커버가 전혀 안 됩니다. 시간을 더 둬야 하나요?"
        )
        self.assertIn("gray", guide["topics"])
        self.assertIn("time", guide["topics"])
        self.assertTrue(guide["facts"])
        self.assertLessEqual(len(guide["facts"]), v3.MAX_GUIDE_UNITS)
        for unit in guide["facts"] + guide["rules"]:
            self.assertTrue({"레드 헤나", "브라운 헤나"} & set(unit["products"]), msg=unit["unit_key"])
        joined = "\n".join(u["text"] for u in guide["facts"])
        self.assertNotIn("호호바", joined)
        self.assertIn("시간", joined)

    def test_satisfied_review_gets_no_usage_guide(self) -> None:
        units = v3.load_guide_units()
        for text in ("색상도 맘에 들고 자극 없어요. 계속 쓰고 있어요.", "배송도 빠르고 좋아요", "아직 사용 전이라 한달 뒤 후기"):
            guide = v3.select_guide(units, product_title="수자타 레드 헤나", review_text=text)
            self.assertEqual(guide["facts"], [], msg=text)
            msgs = v3.build_messages(
                product_title="수자타 레드 헤나", rating=5, option_text=None, review_text=text, guide=guide, examples=[]
            )
            self.assertIn("사용법 안내가 필요하지 않습니다", msgs[1]["content"], msg=text)

    def test_skin_problem_selects_caution_units(self) -> None:
        guide = v3.select_guide(v3.load_guide_units(), product_title="수자타 브라운 헤나", review_text="사용 후 두피가 가렵고 따가워요")
        self.assertIn("skin", guide["topics"])
        self.assertTrue(any(u["fact_type"] == "CAUTION" for u in guide["facts"]))
        side_effect = v3.select_guide(
            v3.load_guide_units(), product_title="수자타 레드 헤나", review_text="이 제품 사용하고 부작용이 처음 생겼어요."
        )
        self.assertIn("skin", side_effect["topics"])
        self.assertNotIn("first", side_effect["topics"])

    def test_greeting_fragment_is_not_counted_as_sentence(self) -> None:
        reply = "안녕하세요, 고객님! 후기 감사합니다. 머릿결이 좋아지셨다니 기쁩니다. 향도 좋게 봐주셔서 감사합니다. 앞으로도 정성껏 만들겠습니다. 좋은 하루 되세요!"
        self.assertNotIn("TOO_LONG", v3.check_reply_quality(reply, "머릿결 좋아요", 5)["warnings"])

    def test_unknown_product_gets_no_guide_and_explicit_instruction(self) -> None:
        guide = v3.select_guide(v3.load_guide_units(), product_title="알 수 없는 상품")
        self.assertEqual(guide["facts"], [])
        msgs = v3.build_messages(
            product_title="알 수 없는 상품", rating=5, option_text=None, review_text="좋아요",
            guide=guide, examples=[],
        )
        self.assertIn("공식 가이드 항목이 없습니다", msgs[1]["content"])
        self.assertIn("(비슷한 사람 답글 사례 없음)", msgs[1]["content"])
        self.assertNotIn("재구매 환영", msgs[0]["content"] + msgs[1]["content"])

    def test_missing_guide_file_raises_explicit_error(self) -> None:
        with self.assertRaises(v3.GenerationV3Error) as cm:
            v3.load_guide_units(v3.GUIDE_PATH.with_name("missing_guide.json"))
        self.assertEqual(cm.exception.code, "guide_source_missing")

    def _result(self, kid: str, authorship: str, *, violations: list[str] | None = None) -> dict:
        return {
            "knowledge_id": kid,
            "authorship": authorship,
            "past_review_text": f"리뷰 {kid}",
            "past_reply_text": f"답글 {kid}",
            "policy_violations": violations or [],
        }

    def test_examples_prefer_confirmed_human_and_exclude_ai_and_unknown(self) -> None:
        fake = {
            "results": [
                self._result("ai", AUTHORSHIP_AI_CONFIRMED),
                self._result("likely-ai", AUTHORSHIP_LIKELY_AI),
                self._result("unknown", AUTHORSHIP_UNKNOWN),
                self._result("lh1", AUTHORSHIP_LIKELY_HUMAN),
                self._result("hc1", AUTHORSHIP_HUMAN_CONFIRMED),
                self._result("lh-bad", AUTHORSHIP_LIKELY_HUMAN, violations=[v3.RULE_PURCHASE_PRESSURE_CLOSING]),
                self._result("lh2", AUTHORSHIP_LIKELY_HUMAN),
                self._result("lh3", AUTHORSHIP_LIKELY_HUMAN),
            ],
            "query_analysis": {"product_group": "henna"},
        }
        with patch.object(v3, "retrieve", return_value=fake) as mock_retrieve:
            picked, meta = v3.select_human_examples([], review_key="rk", review_text="좋아요", product_title="헤나", rating=5)
        self.assertEqual([p["knowledge_id"] for p in picked], ["hc1", "lh1", "lh2"])
        self.assertEqual(meta["picked"], 3)
        self.assertFalse(mock_retrieve.call_args.kwargs["include_ai_reference"])
        self.assertEqual(mock_retrieve.call_args.kwargs["exclude_review_keys"], {"rk"})
        msgs = v3.build_messages(
            product_title="헤나", rating=5, option_text=None, review_text="좋아요",
            guide={"facts": [], "rules": []}, examples=picked,
        )
        self.assertIn("(사람 작성 확인)", msgs[1]["content"])
        self.assertIn("(사람 작성 추정, 말투·응대 참고용)", msgs[1]["content"])
        self.assertNotIn("리뷰 ai", msgs[1]["content"])

    def test_tone_preset_carries_strength_without_repurchase_push(self) -> None:
        text = v3.render_tone_preset({"level": 6, "name": "사용자정의", "controls": {"closing_strength": 5, "gratitude_intensity": 4}})
        self.assertIn("6단계", text)
        self.assertIn("마무리 5/5", text)
        self.assertIn("재구매 권유는 넣지 않는다", text)
        self.assertEqual(v3.render_tone_preset(None), "")


class _DbTestBase(unittest.TestCase):
    def setUp(self) -> None:
        init_db()
        self.client = TestClient(main.app)
        with SessionLocal() as db:
            db.query(AnalyticsJobRun).delete(synchronize_session=False)
            db.query(ReviewReplyFeedbackKnowledge).delete(synchronize_session=False)
            db.query(NaverReviewReplyRaw).delete(synchronize_session=False)
            db.query(ReviewReplyDraft).delete(synchronize_session=False)
            db.query(NaverReviewRaw).delete(synchronize_session=False)
            db.query(CollectionTaskConfig).filter(
                CollectionTaskConfig.task_id.in_(["reviews_collect", "review_reply_daily_draft"])
            ).delete(synchronize_session=False)
            db.commit()

    def _review(
        self,
        key: str,
        *,
        days_ago: int = 1,
        rating: float = 5.0,
        text: str = "향이 은은하고 좋아요.",
        reply_exists_flag: bool = False,
        reply_collect_status: str | None = None,
        reply_text: str | None = None,
    ) -> str:
        review_key = f"naver_review:{key}"
        with SessionLocal() as db:
            db.add(
                NaverReviewRaw(
                    review_key=review_key,
                    product_url="https://smartstore.naver.com/testmall/products/9001",
                    review_id_original=key,
                    review_written_at=main._today_kst() - timedelta(days=days_ago),
                    rating=rating,
                    review_text=text,
                    text_hash=f"hash-{key}",
                    reply_exists_flag=reply_exists_flag,
                    reply_collect_status=reply_collect_status,
                )
            )
            if reply_text:
                db.add(NaverReviewReplyRaw(review_key=review_key, reply_text=reply_text, reply_written_at=main._today_kst()))
            db.commit()
        return review_key

    def _draft(
        self,
        draft_id: str,
        review_key: str,
        *,
        status: str = "approved",
        prompt_version: str = v3.PROMPT_VERSION,
        generated_days_ago: float = 0.1,
        text: str = "안녕하세요 고객님, 은은한 향을 좋게 봐주셔서 감사합니다.",
        published: bool = False,
    ) -> None:
        with SessionLocal() as db:
            db.add(
                ReviewReplyDraft(
                    draft_id=draft_id,
                    review_key=review_key,
                    status=status,
                    draft_text=text,
                    model_name="gpt-test",
                    prompt_version=prompt_version,
                    generated_at=datetime.now(timezone.utc) - timedelta(days=generated_days_ago),
                    published_at=datetime.now(timezone.utc) if published else None,
                )
            )
            db.commit()

    def _ready_patches(self):
        return (
            patch("main._check_review_reply_commerce_api_ready", return_value={"ready": True, "reason": None}),
            patch("main._check_review_reply_bulk_browser_ready", return_value={"ready": True, "reason": None}),
            patch("main._check_review_reply_browser_ready", return_value={"ready": True, "reason": None}),
        )


class BulkSubmitGateDbTest(_DbTestBase):
    def _scan(self) -> dict:
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            return main._scan_review_reply_bulk_submit_targets(db)

    def test_legacy_approved_drafts_produce_zero_bulk_targets(self) -> None:
        for i in range(25):
            key = self._review(f"legacy-{i}", days_ago=40 + i)
            self._draft(f"legacy-draft-{i}", key, prompt_version="review_reply_v2" if i % 2 else "review_reply_v1", generated_days_ago=30)
        snapshot = self._scan()
        self.assertEqual(snapshot["eligible_count"], 0)
        self.assertEqual(snapshot["policy_excluded_count"], 25)
        self.assertIn("자동 게시 기준", snapshot["detail"])

    def test_bulk_scan_keeps_only_policy_targets(self) -> None:
        ok_key = self._review("ok")
        self._draft("d-ok", ok_key)
        self._draft("d-low", self._review("low", rating=3.0))
        self._draft("d-sensitive", self._review("sens", text="두피가 따갑고 가려워요."))
        self._draft("d-v2", self._review("v2"), prompt_version="review_reply_v2")
        self._draft("d-old", self._review("old", days_ago=45))
        self._draft("d-replied", self._review("replied", reply_exists_flag=True, reply_collect_status="pending"))
        self._draft("d-generated", self._review("gen"), status="generated")
        self._draft("d-published", self._review("pub"), published=True)
        snapshot = self._scan()
        ids = [row.draft_id for row in snapshot["eligible_draft_rows"]]
        self.assertEqual(ids, ["d-ok"])
        self.assertEqual(snapshot["blocker_counts"].get("sensitive_review"), 1)
        self.assertEqual(snapshot["blocker_counts"].get("review_already_replied"), 1)

    def test_admin_single_path_still_allows_low_rating_legacy_draft(self) -> None:
        key = self._review("admin-2star", rating=2.0, text="생각보다 별로였어요.", days_ago=60)
        self._draft("d-admin", key, prompt_version="review_reply_v1", generated_days_ago=60)
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            ctx = main._build_review_reply_submit_context(db, draft_id="d-admin")
            gate = main._review_reply_auto_post_gate(
                draft_row=ctx["draft_row"],
                rating=ctx["review_row"].rating,
                review_text=ctx["review_row"].review_text,
                review_written_at=ctx["review_row"].review_written_at,
                reply_exists=False,
            )
        self.assertTrue(bool(ctx["can_submit"]))
        self.assertFalse(gate["eligible"])
        self.assertEqual(gate["route"], v3.ROUTE_ADMIN_DIRECT)

    def test_published_draft_cannot_be_submitted_again(self) -> None:
        key = self._review("dup")
        self._draft("d-dup", key, published=True)
        p1, p2, p3 = self._ready_patches()
        with SessionLocal() as db, p1, p2, p3:
            ctx = main._build_review_reply_submit_context(db, draft_id="d-dup")
        self.assertFalse(bool(ctx["can_submit"]))
        self.assertIn("draft_already_published", ctx["blockers"])

    def test_bulk_stage_submit_skips_ineligible_drafts(self) -> None:
        self._draft("d-stage-ok", self._review("stage-ok"))
        self._draft("d-stage-low", self._review("stage-low", rating=1.0, text="별로예요"))
        submitted: list[str] = []

        def fake_submit(db, *, draft_row, review_row):
            submitted.append(draft_row.draft_id)
            return main.ReviewReplyDraftSubmitResponse.model_construct(ok=True)

        p1, p2, p3 = self._ready_patches()
        run_date = main._today_kst()
        with p1, p2, p3, patch("main._submit_review_reply_and_sync", side_effect=fake_submit), patch(
            "main._save_review_reply_bulk_stage_job_state", return_value=None
        ), patch("main._is_review_reply_bulk_stage_cancel_requested", return_value=False):
            main._run_review_reply_bulk_stage_job(
                job_id="stage-test",
                run_date=run_date,
                stage="submit",
                filtered_total=2,
                target_ids=["d-stage-ok", "d-stage-low"],
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )
        self.assertEqual(submitted, ["d-stage-ok"])

    def _run_bulk_generate(self, keys: list[str], corpus_patch):
        seen: list = []

        def fake_generate(db, *, review_row, knowledge_items=None, **kwargs):
            seen.append(knowledge_items)
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main.REVIEW_REPLY_BULK_GENERATE_WORKERS", 1), corpus_patch as load, patch(
            "main._generate_review_reply_draft_for_row", side_effect=fake_generate
        ), patch("main._save_review_reply_bulk_stage_job_state", return_value=None), patch(
            "main._is_review_reply_bulk_stage_cancel_requested", return_value=False
        ), patch("builtins.print") as mock_print:
            main._run_review_reply_bulk_stage_job(
                job_id="stage-gen-test",
                run_date=main._today_kst(),
                stage="generate",
                filtered_total=len(keys),
                target_ids=keys,
                product_url=None,
                model=None,
                style_level=3,
                style_controls=None,
                max_pages=1,
            )
        logged = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
        return seen, [m for m in logged if "knowledge corpus preload failed" in m], load.call_count

    def test_bulk_stage_generate_loads_knowledge_corpus_once(self) -> None:
        keys = [self._review("stage-gen-1"), self._review("stage-gen-2"), self._review("stage-gen-3")]
        items = [{"knowledge_id": "k1"}]
        seen, preload_logs, load_calls = self._run_bulk_generate(
            keys, patch("main._load_review_reply_knowledge_corpus", return_value={"items": items})
        )
        self.assertEqual(load_calls, 1)
        self.assertEqual(seen, [items, items, items])
        self.assertEqual(preload_logs, [])

    def test_bulk_stage_generate_corpus_failure_falls_back_per_review(self) -> None:
        keys = [self._review("stage-fb-1"), self._review("stage-fb-2")]
        seen, preload_logs, load_calls = self._run_bulk_generate(
            keys, patch("main._load_review_reply_knowledge_corpus", side_effect=RuntimeError("secret-detail"))
        )
        self.assertEqual(load_calls, 1)
        self.assertEqual(seen, [None, None])
        self.assertEqual(len(preload_logs), 1)
        self.assertIn("RuntimeError", preload_logs[0])
        self.assertNotIn("secret-detail", preload_logs[0])


class FakeSubmitPage:
    def __init__(self, probe_result=None, raise_on_probe: bool = False):
        self.probe_result = probe_result
        self.raise_on_probe = raise_on_probe
        self.eval_scripts: list[str] = []

    def bring_to_front(self):
        return None

    def wait_for_timeout(self, _ms):
        return None

    def evaluate(self, script, _payload=None):
        self.eval_scripts.append(script)
        if script == v3.SELLER_CENTER_SEARCH_JS:
            if self.raise_on_probe:
                raise RuntimeError("probe failed")
            return self.probe_result
        raise AssertionError("submit flow must not reach the reply editor")


class SellerCenterPrecheckTest(_DbTestBase):
    def _submit(self, page: FakeSubmitPage, key_suffix: str = "0"):
        key = self._review(f"precheck-{key_suffix}")
        with SessionLocal() as db:
            review_row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == key).one()
        with patch("main._playwright_enabled", return_value=True), patch("main._use_host_chrome", return_value=True), patch(
            "main._pw_in_worker_thread", return_value=True
        ), patch("main._ensure_pw_context", return_value=object()), patch("main._pw_runtime_mode", return_value="host_cdp"), patch(
            "main._require_existing_seller_review_page", return_value=page
        ), patch("main._ensure_smartstore_review_management_page", return_value=None), patch(
            "main._open_seller_center_review_detail_modal", return_value=True
        ) as modal:
            try:
                return main._submit_review_reply_via_browser(review_row, "초안 본문"), modal
            except HTTPException as exc:
                return exc, modal

    def test_existing_seller_center_reply_returns_sync_without_posting(self) -> None:
        with patch("main._collect_smartstore_admin_reply_candidates_resilient", return_value=([], set())):
            result, modal = self._submit(FakeSubmitPage({"ok": True, "found": True, "has_comment": True, "pages": 1}))
        self.assertIsInstance(result, dict)
        self.assertTrue(result["already_replied"])
        modal.assert_not_called()

    def test_unknown_seller_center_state_blocks_posting(self) -> None:
        for idx, page in enumerate((
            FakeSubmitPage({"ok": False, "status": 401}),
            FakeSubmitPage({"ok": True, "found": False, "truncated": True}),
            FakeSubmitPage(raise_on_probe=True),
        )):
            result, modal = self._submit(page, key_suffix=str(idx))
            self.assertIsInstance(result, HTTPException)
            self.assertEqual(result.status_code, 409)
            self.assertIn("seller_center_reply_check_failed", str(result.detail))
            modal.assert_not_called()
            self.assertIsNone(main._classify_review_reply_terminal_failure(result))


class GenerationV3EndpointTest(_DbTestBase):
    class _FakeResp:
        status_code = 200

        def __init__(self, content: str):
            self._content = content

        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": self._content}}], "model": "gpt-test"}

        @property
        def text(self):
            return "{}"

    def test_guide_failure_saves_failed_v3_draft_without_v2_fallback(self) -> None:
        key = self._review("guide-fail")
        with patch("main._get_api_setting", return_value="sk-test"), patch(
            "main.review_reply_v3.load_guide_units", side_effect=v3.GenerationV3Error("guide_source_missing")
        ), patch("main.requests.post") as mock_post, patch("main._post_openai_chat_completion_compatible") as mock_chat:
            resp = self.client.post("/reviews/reply-drafts/generate", json={"review_key": key})
        self.assertEqual(resp.status_code, 502, msg=resp.text)
        self.assertIn("guide_source_missing", resp.text)
        mock_post.assert_not_called()
        mock_chat.assert_not_called()
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.review_key == key).one()
        self.assertEqual(row.status, "failed")
        self.assertEqual(row.prompt_version, v3.PROMPT_VERSION)
        self.assertIn("v2 프롬프트로 대체하지 않았습니다", row.error_message)

    def test_misread_draft_is_saved_with_hold_qa_and_never_auto_posted(self) -> None:
        key = self._review("orange", rating=4.0, text="색이 너무 오렌지색이에요.")
        captured: list[dict] = []

        def fake_post(*args, **kwargs):
            captured.append(kwargs.get("json") or {})
            return self._FakeResp("안녕하세요 고객님, 색상이 마음에 드셨다니 기쁩니다.")

        with patch("main._get_api_setting", return_value="sk-test"), patch("main.requests.post", side_effect=fake_post):
            resp = self.client.post("/reviews/reply-drafts/generate", json={"review_key": key})
        self.assertEqual(resp.status_code, 200, msg=resp.text)
        self.assertEqual(resp.json()["prompt_version"], v3.PROMPT_VERSION)
        joined = "\n".join(str(m.get("content") or "") for m in captured[0].get("messages") or [])
        self.assertIn("[공식 사용가이드]", joined)
        self.assertIn("너무 오렌지색이다", joined)
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.review_key == key).one()
            self.assertEqual(row.status, "generated")
            self.assertIn("review_reply_v3_qa=HOLD", row.error_message)
            self.assertIn("SENTIMENT_MISREAD", row.error_message)
            row.status = "approved"
            db.commit()
        snapshot = BulkSubmitGateDbTest._scan(self)  # type: ignore[arg-type]
        self.assertEqual(snapshot["eligible_count"], 0)
        self.assertEqual(snapshot["blocker_counts"].get("quality_check_failed"), 1)


class DailyDraftTaskTest(_DbTestBase):
    def test_registry_entry_is_schedule_off_by_default(self) -> None:
        meta = main.COLLECTION_TASK_REGISTRY["review_reply_daily_draft"]
        self.assertEqual(meta["default_schedule_time"], "06:40")
        self.assertFalse(meta["default_schedule_enabled"])
        self.assertEqual(meta["target_tables"], [])
        with SessionLocal() as db:
            cfg = main._collection_task_config(db, "review_reply_daily_draft")
            self.assertFalse(bool(cfg.schedule_enabled))

    def test_targets_only_unreplied_recent_reviews_without_drafts(self) -> None:
        target = self._review("t-new", days_ago=0, rating=2.0, text="별로예요")
        self._review("t-old", days_ago=5)
        self._review("t-flag", reply_exists_flag=True, reply_collect_status="pending")
        self._review("t-text", reply_text=HUMAN_STYLE_REPLY)
        self._review("t-deleted", reply_collect_status="seller_deleted")
        self._draft("t-gen-d", self._review("t-gen"), status="generated")
        self._draft("t-pub-d", self._review("t-pub"), published=True)
        self._draft("t-rej-d", self._review("t-rej"), status="rejected")
        retry = self._review("t-failed")
        self._draft("t-failed-d", retry, status="failed", text="")
        calls: list[str] = []

        def fake_generate(db, *, review_row, **kwargs):
            calls.append(review_row.review_key)
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._generate_review_reply_draft_for_row", side_effect=fake_generate):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(sorted(calls), sorted([target, retry]))
        self.assertEqual(result["status"], "SUCCESS")
        self.assertEqual(result["rows_written"], 2)
        self.assertEqual(result["skipped_existing_draft"], 3)
        self.assertEqual(result["auto_post"], "OFF")

    def test_second_run_does_not_duplicate(self) -> None:
        key = self._review("t-once", days_ago=0)

        def fake_generate(db, *, review_row, **kwargs):
            db.add(
                ReviewReplyDraft(
                    draft_id=f"auto-{review_row.review_key}",
                    review_key=review_row.review_key,
                    status="generated",
                    draft_text="안녕하세요 고객님, 감사합니다.",
                    model_name="gpt-test",
                    prompt_version=v3.PROMPT_VERSION,
                )
            )
            db.commit()
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._generate_review_reply_draft_for_row", side_effect=fake_generate) as gen:
            first = main._run_review_reply_daily_draft(run_mode="manual")
            second = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(gen.call_count, 1)
        self.assertEqual(first["rows_written"], 1)
        self.assertEqual(second["status"], "SKIPPED")
        self.assertEqual(second["skipped_existing_draft"], 1)
        self.assertTrue(key)

    def test_knowledge_corpus_loaded_once_per_run(self) -> None:
        self._review("t-corpus-1", days_ago=0)
        self._review("t-corpus-2", days_ago=0)
        items = [{"knowledge_id": "k1"}]
        seen: list = []

        def fake_generate(db, *, review_row, knowledge_items=None, **kwargs):
            seen.append(knowledge_items)
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._load_review_reply_knowledge_corpus", return_value={"items": items}) as load, patch(
            "main._generate_review_reply_draft_for_row", side_effect=fake_generate
        ), patch("builtins.print") as mock_print:
            result = main._run_review_reply_daily_draft(run_mode="manual")
            self.assertEqual(load.call_count, 1)
            main._run_review_reply_daily_draft(run_mode="manual")
            self.assertEqual(load.call_count, 2)
        self.assertEqual(seen, [items, items, items, items])
        logged = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
        self.assertFalse(any("knowledge corpus preload failed" in m for m in logged))
        self.assertEqual(result["rows_written"], 2)

    def test_knowledge_corpus_load_failure_falls_back_per_review(self) -> None:
        self._review("t-corpus-fail", days_ago=0)
        seen: list = []

        def fake_generate(db, *, review_row, knowledge_items=None, **kwargs):
            seen.append(knowledge_items)
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        self._review("t-corpus-fail-2", days_ago=0)
        with patch("main._load_review_reply_knowledge_corpus", side_effect=RuntimeError("secret-detail")), patch(
            "main._generate_review_reply_draft_for_row", side_effect=fake_generate
        ), patch("builtins.print") as mock_print:
            main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(seen, [None, None])
        logged = [str(c.args[0]) for c in mock_print.call_args_list if c.args]
        preload = [m for m in logged if "knowledge corpus preload failed" in m]
        self.assertEqual(len(preload), 1)
        self.assertIn("RuntimeError", preload[0])
        self.assertNotIn("secret-detail", preload[0])

    def test_failures_are_recorded_not_hidden(self) -> None:
        self._review("t-fail-1", days_ago=0)
        self._review("t-fail-2", days_ago=0)

        def fail_generate(db, *, review_row, **kwargs):
            raise HTTPException(status_code=502, detail="review_reply_v3 생성 준비 실패(guide_source_missing)")

        with patch("main._generate_review_reply_draft_for_row", side_effect=fail_generate):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(result["status"], "FAILED")
        self.assertFalse(result["ok"])
        self.assertEqual(result["failed"], 2)
        self.assertTrue(result["errors"])
        self.assertEqual(main._collection_result_status(result), "FAILED")

    def test_run_all_and_empty_window_are_skipped(self) -> None:
        self._review("t-runall", days_ago=0)
        with patch("main._generate_review_reply_draft_for_row") as gen:
            run_all = main._collection_execute_task(
                "review_reply_daily_draft", main.CollectionRunPayload(), run_mode="run_all_manual"
            )
            gen.assert_not_called()
        self.assertEqual(run_all["status"], "SKIPPED")
        with SessionLocal() as db:
            db.query(NaverReviewRaw).delete(synchronize_session=False)
            db.commit()
        empty = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(empty["status"], "SKIPPED")
        self.assertEqual(empty["rows_written"], 0)


class ReplySyncWindowTest(_DbTestBase):
    def test_window_days_are_clamped(self) -> None:
        self.assertEqual(main._review_reply_sync_window_days({"reply_sync_window_days": 30}), 30)
        self.assertEqual(main._review_reply_sync_window_days({"reply_sync_window_days": 999}), 60)
        self.assertEqual(main._review_reply_sync_window_days({"reply_sync_window_days": "x"}), 0)
        self.assertEqual(main._review_reply_sync_window_days({}), 0)
        self.assertEqual(main._review_reply_sync_window_days(None), 0)

    def _run_reviews_collect(self) -> dict:
        today = main._today_kst()
        captured: list = []

        def fake_create(job):
            captured.append(job)
            return {"job_id": "fake"}

        with patch("main.create_page_metrics_collector_job", side_effect=fake_create):
            result = main._collection_execute_task(
                "reviews_collect", main.CollectionRunPayload(date_from=today, date_to=today), run_mode="manual"
            )
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].date_from, result["date_from"])
        return result

    def test_default_keeps_existing_range(self) -> None:
        result = self._run_reviews_collect()
        self.assertEqual(result["date_from"], main._today_kst().isoformat())

    def test_configured_window_extends_excel_range(self) -> None:
        with SessionLocal() as db:
            cfg = main._collection_task_config(db, "reviews_collect")
            cfg.config_json = json.dumps({"reply_sync_window_days": 30})
            db.commit()
        result = self._run_reviews_collect()
        self.assertEqual(result["date_from"], (main._today_kst() - timedelta(days=29)).isoformat())
        self.assertEqual(result["date_to"], main._today_kst().isoformat())

    def _upsert(self, **item) -> None:
        base = {
            "review_id_original": "sync-1",
            "review_written_at": (main._today_kst() - timedelta(days=20)).isoformat(),
            "rating": 5,
            "review_text": "향이 좋아요 오래 쓰고 있어요",
            "import_source": "smartstore_review_excel",
        }
        base.update(item)
        with SessionLocal() as db:
            main._upsert_review_raw_items(db, product_url="https://smartstore.naver.com/testmall/products/9001", items=[base])
            db.commit()

    def _row(self) -> tuple[NaverReviewRaw, NaverReviewReplyRaw | None]:
        with SessionLocal() as db:
            row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_id_original == "sync-1").one()
            reply = db.query(NaverReviewReplyRaw).filter(NaverReviewReplyRaw.review_key == row.review_key).one_or_none()
            db.expunge_all()
            return row, reply

    def test_resync_never_erases_confirmed_reply(self) -> None:
        self._upsert(reply_exists_flag=True, reply_text=HUMAN_STYLE_REPLY)
        row, reply = self._row()
        self.assertTrue(row.reply_exists_flag)
        self.assertIsNotNone(reply)
        self._upsert(reply_exists_flag=False)
        row, reply = self._row()
        self.assertTrue(row.reply_exists_flag)
        self.assertEqual(row.reply_collect_status, "collected")
        self.assertEqual(reply.reply_text, HUMAN_STYLE_REPLY)

    def test_resync_preserves_terminal_and_manual_status(self) -> None:
        self._upsert(reply_exists_flag=False)
        row, _ = self._row()
        with SessionLocal() as db:
            db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == row.review_key).update(
                {"reply_collect_status": "seller_deleted"}, synchronize_session=False
            )
            db.commit()
        self._upsert(reply_exists_flag=False)
        self.assertEqual(self._row()[0].reply_collect_status, "seller_deleted")
        with SessionLocal() as db:
            db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == row.review_key).update(
                {"reply_collect_status": "manual_completed"}, synchronize_session=False
            )
            db.commit()
        self._upsert(reply_exists_flag=False)
        row2, _ = self._row()
        self.assertEqual(row2.reply_collect_status, "manual_completed")
        self.assertTrue(row2.reply_exists_flag)

    def test_resync_adds_new_reply_signal(self) -> None:
        self._upsert(reply_exists_flag=False)
        self.assertFalse(self._row()[0].reply_exists_flag)
        self._upsert(reply_exists_flag=True)
        row, _ = self._row()
        self.assertTrue(row.reply_exists_flag)
        self.assertEqual(row.reply_collect_status, "pending")


CLEAN_REPLY = "안녕하세요 고객님, 은은한 향을 좋게 봐주셔서 감사합니다. 앞으로도 만족하실 수 있도록 정성껏 준비하겠습니다."


class DailyAutomationConfigTest(unittest.TestCase):
    def test_defaults_keep_auto_approve_and_auto_post_off(self) -> None:
        cfg = v3.normalize_daily_automation_config(None)
        self.assertEqual(
            cfg, {"style_level": 3, "target_ratings": [5, 4, 3, 2, 1], "auto_approve": False, "auto_post": False, "model": None}
        )

    def test_reply_model_accepts_only_known_options(self) -> None:
        for model in v3.REPLY_MODEL_OPTIONS:
            self.assertEqual(v3.normalize_daily_automation_config({"model": model})["model"], model)
        for bad in ("", None, "gpt-unknown", 5):
            self.assertIsNone(v3.normalize_daily_automation_config({"model": bad})["model"], msg=bad)

    def test_invalid_values_are_normalized(self) -> None:
        cfg = v3.normalize_daily_automation_config(
            {"style_level": 9, "target_ratings": [4, "5", 4, 0, 7, "x"], "auto_approve": "on", "auto_post": "no"}
        )
        self.assertEqual(cfg["style_level"], 3)
        self.assertEqual(cfg["target_ratings"], [5, 4])
        self.assertTrue(cfg["auto_approve"])
        self.assertFalse(cfg["auto_post"])
        self.assertEqual(v3.normalize_daily_automation_config({"target_ratings": []})["target_ratings"], [])

    def test_auto_approve_rule_is_fixed_to_four_five_stars_non_sensitive_qa_pass(self) -> None:
        def verdict(**over):
            kwargs = dict(
                rating=5.0,
                review_text="향이 은은하고 좋아요.",
                draft_text=CLEAN_REPLY,
                draft_status="generated",
                prompt_version=v3.PROMPT_VERSION,
            )
            kwargs.update(over)
            return v3.evaluate_auto_approve(**kwargs)

        self.assertTrue(verdict()["eligible"], msg=verdict())
        self.assertTrue(verdict(rating=4.0)["eligible"])
        for rating in (3.0, 2.0, 1.0, None):
            self.assertFalse(verdict(rating=rating)["eligible"], msg=rating)
        sensitive = verdict(review_text="쓰고 나서 두피가 가렵고 알레르기 반응이 생겼어요.")
        self.assertFalse(sensitive["eligible"])
        self.assertIn("sensitive_review", sensitive["reasons"])
        self.assertIn("draft_not_v3", verdict(prompt_version="review_reply_v2")["reasons"])
        self.assertIn("draft_not_generated", verdict(draft_status="approved")["reasons"])
        self.assertIn("quality_check_failed", verdict(draft_text="탈모 개선 효과를 보장합니다.")["reasons"])


class DailyAutomationDbTest(_DbTestBase):
    def setUp(self) -> None:
        super().setUp()
        with SessionLocal() as db:
            db.query(ReviewReplyDraftRevision).delete(synchronize_session=False)
            db.query(CollectionJobRun).filter(
                CollectionJobRun.task_id.in_(["reviews_collect", "review_reply_daily_draft"])
            ).delete(synchronize_session=False)
            db.commit()
        for patcher in (
            patch("main.REVIEW_REPLY_AUTO_POST_INTERVAL_SEC", 0),
            patch("main._review_reply_seller_center_ready", return_value={"ready": True, "reason": "ok"}),
            patch(
                "main._verify_review_reply_post_body",
                return_value={"state": v3.POST_BODY_EXACT_MATCH, "reason": "exact", "body": CLEAN_REPLY},
            ),
            patch("main._review_reply_ai_review_many", side_effect=self._ai_review_many_pass),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    AI_PASS = {"verdict": v3.AI_REVIEW_PASS, "codes": [], "reason": "문제 없음", "model": "gpt-5.5-test"}

    def _ai_review_many_pass(self, db, items):
        return {str(item["draft_id"]): self.AI_PASS for item in items}

    def _config(self, **cfg) -> None:
        resp = self.client.put("/collection/tasks/review_reply_daily_draft/schedule", json={"config": cfg})
        self.assertEqual(resp.status_code, 200, msg=resp.text)

    def _collect_job(self, status: str, *, finished: bool = True) -> str:
        with SessionLocal() as db:
            row = CollectionJobRun(
                task_id="reviews_collect",
                run_mode="schedule",
                source_type="host_cdp",
                status=status,
                started_at=datetime.utcnow(),
                finished_at=datetime.utcnow() if finished else None,
            )
            db.add(row)
            db.commit()
            return str(row.job_id)

    @staticmethod
    def _fake_generate(db, *, review_row, **kwargs):
        draft_id = f"auto-{review_row.review_id_original}"
        row = ReviewReplyDraft(
            draft_id=draft_id,
            review_key=review_row.review_key,
            status="generated",
            draft_text=CLEAN_REPLY,
            model_name="gpt-test",
            prompt_version=v3.PROMPT_VERSION,
            style_level=int(kwargs.get("style_level") or 3),
            generated_at=datetime.now(timezone.utc),
        )
        db.add(row)
        db.commit()
        return main.ReviewReplyDraftResponse.model_construct(generated_now=True, draft_id=draft_id)

    def _revisions(self, draft_id: str) -> list[tuple[str, str]]:
        with SessionLocal() as db:
            rows = db.query(ReviewReplyDraftRevision).filter(ReviewReplyDraftRevision.draft_id == draft_id).all()
            return sorted((str(r.stage), str(r.source)) for r in rows)

    def _status(self, draft_id: str) -> str:
        with SessionLocal() as db:
            return str(db.query(ReviewReplyDraft.status).filter(ReviewReplyDraft.draft_id == draft_id).scalar())

    def _auto_approved_draft(self, draft_id: str, review_key: str, *, ai_review: dict | None = AI_PASS) -> None:
        self._draft(draft_id, review_key, status="approved", text=CLEAN_REPLY)
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == draft_id).one()
            if ai_review is not None:
                main._record_review_reply_ai_review(
                    db, row, stage=v3.AI_REVIEW_STAGE, source=v3.ai_review_source(ai_review, "gpt-5.5-test")
                )
            main._record_review_reply_approval(db, row, source=v3.AUTO_APPROVE_SOURCE)
            db.commit()

    def _submit_ctx(self, db, *, draft_id):
        draft_row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == draft_id).one()
        review_row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == draft_row.review_key).one()
        return {"draft_row": draft_row, "review_row": review_row, "can_submit": True, "blockers": []}

    @staticmethod
    def _submitted(db, *, draft_row, review_row):
        return main.ReviewReplyDraftSubmitResponse(
            draft_id=draft_row.draft_id, review_key=draft_row.review_key, status="completed",
            result_type="submitted", detail="답글이 등록되었습니다.",
        )

    def test_config_is_saved_merged_and_served(self) -> None:
        self._config(style_level=5, target_ratings=[5, 4])
        self._config(auto_approve=True)
        with SessionLocal() as db:
            served = main._collection_serialize_task(db, "review_reply_daily_draft", include_pending=False)["automation_config"]
        self.assertEqual(
            served,
            {
                "style_level": 5,
                "target_ratings": [5, 4],
                "auto_approve": True,
                "auto_post": False,
                "model": None,
                "effective_model": main.OPENAI_DEFAULT_MODEL,
                "model_options": list(v3.REPLY_MODEL_OPTIONS),
            },
        )
        self._config(style_level=99, target_ratings=[3, 9])
        with SessionLocal() as db:
            served = main._collection_serialize_task(db, "review_reply_daily_draft", include_pending=False)["automation_config"]
        self.assertEqual(served["style_level"], 3)
        self.assertEqual(served["target_ratings"], [3])

    def test_style_and_rating_settings_drive_generation(self) -> None:
        self._config(style_level=5, target_ratings=[5])
        self._review("r5", days_ago=0, rating=5.0)
        self._review("r4", days_ago=0, rating=4.0)
        self._review("r1", days_ago=0, rating=1.0)
        calls: list[tuple[str, int]] = []

        def fake(db, *, review_row, **kwargs):
            calls.append((review_row.review_id_original, kwargs.get("style_level")))
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._generate_review_reply_draft_for_row", side_effect=fake):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(calls, [("r5", 5)])
        self.assertEqual(result["style_level"], 5)
        self.assertEqual(result["auto_approve"], "OFF")
        self.assertEqual(result["auto_post"], "OFF")

    def test_saved_reply_model_persists_and_drives_generation(self) -> None:
        self._config(model="gpt-5.4")
        self._config(style_level=4)
        self._config(model="not-a-model")
        with SessionLocal() as db:
            served = main._collection_serialize_task(db, "review_reply_daily_draft", include_pending=False)["automation_config"]
        self.assertIsNone(served["model"])
        self._config(model="gpt-5.4")
        self._config(style_level=2)
        with SessionLocal() as db:
            served = main._collection_serialize_task(db, "review_reply_daily_draft", include_pending=False)["automation_config"]
        self.assertEqual((served["model"], served["effective_model"], served["style_level"]), ("gpt-5.4", "gpt-5.4", 2))
        self._review("rm", days_ago=0, rating=5.0)
        models: list[object] = []

        def fake(db, *, review_row, **kwargs):
            models.append(kwargs.get("model"))
            return main.ReviewReplyDraftResponse.model_construct(generated_now=True)

        with patch("main._generate_review_reply_draft_for_row", side_effect=fake):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(models, ["gpt-5.4"])
        self.assertEqual(result["model"], "gpt-5.4")

    def test_scheduled_run_requires_successful_collect_and_runs_once_per_collect(self) -> None:
        self._review("g1", days_ago=0)
        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate) as gen:
            skipped = main._run_review_reply_daily_draft(run_mode="schedule")
            self.assertEqual(skipped["reason"], "reviews_collect_not_successful_today")
            self._collect_job("FAILED")
            self.assertEqual(main._run_review_reply_daily_draft(run_mode="schedule")["reason"], "reviews_collect_not_successful_today")
            self._collect_job("CLAIMED", finished=False)
            self.assertEqual(main._run_review_reply_daily_draft(run_mode="manual")["reason"], "reviews_collect_in_progress")
            with SessionLocal() as db:
                db.query(CollectionJobRun).delete(synchronize_session=False)
                db.commit()
            collect_id = self._collect_job("SUCCESS")
            first = main._collection_run_task("review_reply_daily_draft", main.CollectionRunPayload(mode="after_collect"), run_mode="after_collect")
            second = main._collection_run_task("review_reply_daily_draft", main.CollectionRunPayload(mode="schedule"), run_mode="schedule")
        self.assertEqual(gen.call_count, 1)
        self.assertEqual(first["result"]["processed_collect_job_id"], collect_id)
        self.assertEqual(second["result"]["reason"], "already_processed_latest_collect")

    def test_after_collect_trigger_only_on_success_with_schedule_on(self) -> None:
        started: list[str] = []

        class FakeThread:
            def __init__(self, target, name=None, daemon=None):
                self.target = target

            def start(self):
                started.append("start")
                self.target()

        with patch("main.threading.Thread", FakeThread), patch("main._collection_run_task") as run_task:
            with SessionLocal() as db:
                job = CollectionJobRun(task_id="reviews_collect", run_mode="schedule", source_type="host_cdp", status="UPLOADING")
                db.add(job)
                db.commit()
                main._collection_finish_job(db, job, status="SUCCESS")
                self.assertEqual(started, [])
                cfg = main._collection_task_config(db, "review_reply_daily_draft")
                cfg.schedule_enabled = True
                db.commit()
                job2 = CollectionJobRun(task_id="reviews_collect", run_mode="schedule", source_type="host_cdp", status="UPLOADING")
                db.add(job2)
                db.commit()
                main._collection_finish_job(db, job2, status="PARTIAL")
                self.assertEqual(started, [])
                job3 = CollectionJobRun(task_id="reviews_collect", run_mode="schedule", source_type="host_cdp", status="UPLOADING")
                db.add(job3)
                db.commit()
                main._collection_finish_job(db, job3, status="SUCCESS")
        self.assertEqual(started, ["start"])
        run_task.assert_called_once()
        self.assertEqual(run_task.call_args.kwargs["run_mode"], "after_collect")

    def test_auto_approve_only_four_five_star_non_sensitive(self) -> None:
        self._config(auto_approve=True)
        self._review("a5", days_ago=0, rating=5.0)
        self._review("a4", days_ago=0, rating=4.0)
        self._review("a4s", days_ago=0, rating=4.0, text="쓰고 나서 두피가 가렵고 알레르기 반응이 생겼어요.")
        self._review("a3", days_ago=0, rating=3.0)
        self._review("a2", days_ago=0, rating=2.0)
        self._review("a1", days_ago=0, rating=1.0)
        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._submit_review_reply_and_sync") as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        submit.assert_not_called()
        self.assertEqual(result["generated"], 6)
        self.assertEqual(result["auto_approval"]["approved"], 2)
        self.assertEqual(result["auto_approval"]["held_for_admin"], 4)
        self.assertEqual(self._status("auto-a5"), "approved")
        self.assertEqual(self._status("auto-a4"), "approved")
        for key in ("a4s", "a3", "a2", "a1"):
            self.assertEqual(self._status(f"auto-{key}"), "generated", msg=key)
        self.assertIn(("APPROVED_REPLY", v3.AUTO_APPROVE_SOURCE), self._revisions("auto-a5"))
        self.assertEqual(result["auto_posting"], {"enabled": False})

    def test_auto_post_on_cannot_bypass_auto_approve_off_or_post_old_drafts(self) -> None:
        self._config(auto_approve=False, auto_post=True)
        self._review("p-new", days_ago=0)
        legacy = self._review("p-legacy", days_ago=0)
        self._draft("legacy-v2", legacy, status="approved", prompt_version="review_reply_v2", text=CLEAN_REPLY)
        manual = self._review("p-manual", days_ago=0)
        self._draft("manual-v3", manual, status="approved", text=CLEAN_REPLY)
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "manual-v3").one()
            main._record_review_reply_approval(db, row)
            db.commit()
        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._submit_review_reply_and_sync") as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        submit.assert_not_called()
        self.assertEqual(result["auto_approval"], {"enabled": False})
        self.assertEqual(result["auto_posting"]["candidates"], 0)
        self.assertEqual(self._status("auto-p-new"), "generated")
        with SessionLocal() as db:
            self.assertEqual(main._list_review_reply_auto_post_draft_ids(db), [])

    def test_auto_post_posts_once_and_never_retries(self) -> None:
        self._config(auto_approve=True, auto_post=True)
        self._review("q5", days_ago=0)
        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            first = main._run_review_reply_daily_draft(run_mode="manual")
            second = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(first["auto_posting"]["posted"], 1)
        self.assertEqual(second["auto_posting"]["candidates"], 0)
        self.assertIn((v3.AUTO_POST_ATTEMPT_STAGE, v3.AUTO_POST_ATTEMPT_SOURCE), self._revisions("auto-q5"))

    def test_failed_or_uncertain_auto_post_is_not_retried(self) -> None:
        self._config(auto_post=True)
        key = self._review("f5", days_ago=0)
        self._auto_approved_draft("f5-d", key)
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=HTTPException(status_code=409, detail="seller_center_reply_check_failed")) as submit:
            first = main._run_review_reply_daily_draft(run_mode="manual")
            second = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(first["auto_posting"]["failed"], 1)
        self.assertEqual(first["status"], "FAILED")
        self.assertEqual(second["auto_posting"]["candidates"], 0)

    def test_server_rule_blocks_low_rating_and_sensitive_even_if_marked_auto_approved(self) -> None:
        self._config(auto_post=True)
        for key, rating, text in (
            ("b3", 3.0, "향이 은은하고 좋아요."),
            ("b1", 1.0, "향이 은은하고 좋아요."),
            ("b5s", 5.0, "쓰고 나서 두피가 가렵고 알레르기 반응이 생겼어요."),
        ):
            self._auto_approved_draft(f"{key}-d", self._review(key, days_ago=0, rating=rating, text=text))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync") as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        submit.assert_not_called()
        self.assertEqual(result["auto_posting"]["blocked"], 3)
        reasons = result["auto_posting"]["blocked_reasons"]
        self.assertIn("rating_requires_admin_review", reasons)
        self.assertIn("rating_requires_admin_direct", reasons)
        self.assertIn("sensitive_review", reasons)

    def test_repeated_failures_stop_auto_post(self) -> None:
        self._config(auto_post=True)
        for i in range(5):
            self._auto_approved_draft(f"c{i}-d", self._review(f"c{i}", days_ago=0))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=HTTPException(status_code=409, detail="browser_host_cdp_not_enabled")) as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(submit.call_count, main.REVIEW_REPLY_AUTO_POST_MAX_CONSECUTIVE_FAILURES)
        self.assertEqual(result["auto_posting"]["stopped_reason"], "consecutive_failures")

    def test_unconfirmed_post_verify_stops_auto_post(self) -> None:
        self._config(auto_post=True)
        for i in range(2):
            self._auto_approved_draft(f"u{i}-d", self._review(f"u{i}", days_ago=0))

        def unconfirmed(db, *, draft_row, review_row):
            return main.ReviewReplyDraftSubmitResponse(
                draft_id=draft_row.draft_id, review_key=draft_row.review_key, status="completed", result_type="submitted",
                detail=f"답글이 등록되었습니다. ({main.REVIEW_REPLY_POST_VERIFY_UNCONFIRMED_MARKER}: has_comment_missing)",
            )

        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=unconfirmed) as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(result["auto_posting"]["stopped_reason"], "post_verify_unconfirmed")

    def test_no_daily_post_cap(self) -> None:
        self._config(auto_post=True)
        for i in range(35):
            self._auto_approved_draft(f"n{i}-d", self._review(f"n{i}", days_ago=0))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(submit.call_count, 35)
        self.assertEqual(result["auto_posting"]["posted"], 35)

    def test_seller_center_not_ready_blocks_run_without_consuming_drafts(self) -> None:
        self._config(auto_post=True)
        self._auto_approved_draft("r0-d", self._review("r0", days_ago=0))
        with patch("main._review_reply_seller_center_ready", return_value={"ready": False, "reason": "seller_review_page_not_open"}), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        submit.assert_not_called()
        self.assertEqual(result["auto_posting"]["stopped_reason"], "seller_center_not_ready")
        self.assertEqual(result["auto_posting"]["failed"], 0)
        self.assertNotEqual(result["status"], "SKIPPED")
        self.assertNotIn(v3.AUTO_POST_ATTEMPT_STAGE, [stage for stage, _ in self._revisions("r0-d")])
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            later = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(later["auto_posting"]["post_body_verified"], 1)

    def _assert_unverified_body_stops_without_retry(self, prefix: str, state: str) -> None:
        self._config(auto_post=True)
        for i in range(2):
            self._auto_approved_draft(f"{prefix}{i}-d", self._review(f"{prefix}{i}", days_ago=0))
        with patch("main._verify_review_reply_post_body", return_value={"state": state, "reason": "x", "body": None}), \
             patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=self._submitted) as submit:
            first = main._run_review_reply_daily_draft(run_mode="manual")
            main._run_review_reply_daily_draft(run_mode="manual")
            main._run_review_reply_daily_draft(run_mode="manual")
        posting = first["auto_posting"]
        self.assertEqual(posting["stopped_reason"], "post_body_not_verified")
        self.assertEqual(posting["post_body_verified"], 0)
        self.assertEqual(first["status"], "PARTIAL")
        # One submit per draft across all runs: the unverified draft is never re-posted.
        self.assertEqual(submit.call_count, 2)
        sources = [src for stage, src in self._revisions(f"{prefix}0-d") if stage == v3.AUTO_POST_RESULT_STAGE]
        self.assertEqual(len(sources), 1)
        self.assertIn(f"post_body:{state}", sources[0])

    def test_post_body_mismatch_stops_without_retry(self) -> None:
        self._assert_unverified_body_stops_without_retry("mm", v3.POST_BODY_CONTENT_MISMATCH)

    def test_post_body_unverifiable_stops_without_retry(self) -> None:
        self._assert_unverified_body_stops_without_retry("uv", v3.POST_BODY_UNVERIFIABLE)

    def test_post_body_wrong_review_stops_without_retry(self) -> None:
        self._assert_unverified_body_stops_without_retry("wr", v3.POST_BODY_WRONG_REVIEW)

    def test_submit_click_uncertain_stops_run_and_records_stage(self) -> None:
        self._config(auto_post=True)
        for i in range(2):
            self._auto_approved_draft(f"k{i}-d", self._review(f"k{i}", days_ago=0))
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=HTTPException(status_code=409, detail="reply_submit_click_uncertain")) as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(result["auto_posting"]["stopped_reason"], "submit_click_uncertain")
        self.assertIn(
            (v3.AUTO_POST_RESULT_STAGE, f"{v3.AUTO_POST_ATTEMPT_SOURCE}:failed:reply_submit_click_uncertain"),
            self._revisions("k0-d"),
        )

    def test_apply_check_failure_records_measurements_and_keeps_attempt(self) -> None:
        self._config(auto_post=True)
        self._auto_approved_draft("t0-d", self._review("t0", days_ago=0))
        exc = HTTPException(
            status_code=409, detail="reply_text_not_applied",
            headers={"X-Reply-Apply-State": "value_length=0;expected_length=52;counter=0"},
        )
        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=exc):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(result["auto_posting"]["failed"], 1)
        revisions = self._revisions("t0-d")
        self.assertIn((v3.AUTO_POST_ATTEMPT_STAGE, v3.AUTO_POST_ATTEMPT_SOURCE), revisions)
        with SessionLocal() as db:
            row = (
                db.query(ReviewReplyDraftRevision)
                .filter(ReviewReplyDraftRevision.draft_id == "t0-d", ReviewReplyDraftRevision.stage == v3.AUTO_POST_RESULT_STAGE)
                .one()
            )
            self.assertTrue(str(row.source).endswith("failed:reply_text_not_applied"))
            self.assertEqual(row.revision_text, "value_length=0;expected_length=52;counter=0")

    def test_ai_review_hold_or_unavailable_keeps_draft_for_admin(self) -> None:
        self._config(auto_approve=True)
        for key in ("ai-pass", "ai-hold", "ai-down", "ai-r3"):
            self._review(key, days_ago=0, rating=3.0 if key == "ai-r3" else 5.0)
        verdicts = {
            "ai-pass": self.AI_PASS,
            "ai-hold": {"verdict": v3.AI_REVIEW_HOLD, "codes": ["INTENT_REVERSAL"], "reason": "의도 반대", "model": "gpt-5.5-test"},
            "ai-down": {"verdict": v3.AI_REVIEW_UNAVAILABLE, "codes": [], "reason": "http_503", "model": "gpt-5.5"},
        }
        reviewed: list[str] = []

        def fake_review_many(db, items):
            out = {}
            for item in items:
                reviewed.append(item["review_row"].review_id_original)
                out[str(item["draft_id"])] = verdicts[item["review_row"].review_id_original]
            return out

        with patch("main._generate_review_reply_draft_for_row", side_effect=self._fake_generate), \
             patch("main._review_reply_ai_review_many", side_effect=fake_review_many), \
             patch("main._submit_review_reply_and_sync") as submit:
            result = main._run_review_reply_daily_draft(run_mode="manual")
        submit.assert_not_called()
        self.assertNotIn("ai-r3", reviewed)  # rule check failed first: no AI call
        approval = result["auto_approval"]
        self.assertEqual((approval["approved"], approval["held_for_admin"]), (1, 3))
        self.assertEqual(approval["ai_review"], {"PASS": 1, "HOLD": 1, "UNAVAILABLE": 1})
        self.assertEqual(approval["held_reasons"]["ai_review_hold"], 1)
        self.assertEqual(approval["held_reasons"]["ai_review:INTENT_REVERSAL"], 1)
        self.assertEqual(approval["held_reasons"]["ai_review_unavailable"], 1)
        self.assertEqual(self._status("auto-ai-pass"), "approved")
        for key in ("ai-hold", "ai-down", "ai-r3"):
            self.assertEqual(self._status(f"auto-{key}"), "generated", msg=key)
        hold_sources = [src for stage, src in self._revisions("auto-ai-hold") if stage == v3.AI_REVIEW_STAGE]
        self.assertEqual(len(hold_sources), 1)
        self.assertTrue(hold_sources[0].startswith("ai_review_v1:HOLD:INTENT_REVERSAL:gpt-5.5-test:"))
        self.assertNotIn("APPROVED_REPLY", [stage for stage, _ in self._revisions("auto-ai-hold")])

    def test_auto_post_requires_ai_pass_for_current_text(self) -> None:
        self._config(auto_post=True)
        self._auto_approved_draft("nr-d", self._review("nr", days_ago=0), ai_review=None)
        self._auto_approved_draft(
            "ho-d", self._review("ho", days_ago=0),
            ai_review={"verdict": v3.AI_REVIEW_HOLD, "codes": ["OTHER"], "reason": "x"},
        )
        self._auto_approved_draft("ed-d", self._review("ed", days_ago=0))
        with SessionLocal() as db:
            row = db.query(ReviewReplyDraft).filter(ReviewReplyDraft.draft_id == "ed-d").one()
            row.draft_text = CLEAN_REPLY + " 추가 문장입니다."
            db.commit()
        self._auto_approved_draft("ok-d", self._review("ok", days_ago=0))
        posted: list[str] = []

        def submitted(db, *, draft_row, review_row):
            posted.append(draft_row.draft_id)
            return self._submitted(db, draft_row=draft_row, review_row=review_row)

        with patch("main._build_review_reply_submit_context", side_effect=self._submit_ctx), \
             patch("main._submit_review_reply_and_sync", side_effect=submitted):
            result = main._run_review_reply_daily_draft(run_mode="manual")
        self.assertEqual(posted, ["ok-d"])
        self.assertEqual(result["auto_posting"]["blocked"], 3)
        self.assertEqual(result["auto_posting"]["blocked_reasons"]["ai_review_not_passed"], 3)
        for draft_id in ("nr-d", "ho-d", "ed-d"):
            self.assertNotIn(v3.AUTO_POST_ATTEMPT_STAGE, [stage for stage, _ in self._revisions(draft_id)], msg=draft_id)


class AiReviewParseTest(unittest.TestCase):
    def test_only_clean_pass_passes(self) -> None:
        cases = (
            ('{"verdict": "PASS", "codes": [], "reason": "문제 없음"}', v3.AI_REVIEW_PASS, []),
            ('```json\n{"verdict": "pass", "codes": []}\n```', v3.AI_REVIEW_PASS, []),
            ('{"verdict": "PASS", "codes": ["TONE"]}', v3.AI_REVIEW_HOLD, ["TONE"]),
            ('{"verdict": "HOLD", "codes": ["UNVERIFIED_EFFICACY", "NEW_CODE"]}', v3.AI_REVIEW_HOLD, ["OTHER", "UNVERIFIED_EFFICACY"]),
            ('{"verdict": "HOLD"}', v3.AI_REVIEW_HOLD, ["OTHER"]),
            ('{"verdict": "MAYBE", "codes": []}', v3.AI_REVIEW_UNAVAILABLE, []),
            ("PASS", v3.AI_REVIEW_UNAVAILABLE, []),
            ("[]", v3.AI_REVIEW_UNAVAILABLE, []),
            ("", v3.AI_REVIEW_UNAVAILABLE, []),
            (None, v3.AI_REVIEW_UNAVAILABLE, []),
        )
        for content, verdict, codes in cases:
            result = v3.parse_ai_review_response(content)
            self.assertEqual((result["verdict"], result["codes"]), (verdict, codes), msg=content)

    def test_batch_response_missing_items_are_unavailable(self) -> None:
        parsed = v3.parse_ai_review_batch_response(
            '{"items":[{"id":"d1","verdict":"PASS","codes":[],"reason":"ok"}]}',
            ["d1", "d2"],
        )
        self.assertEqual(parsed["d1"]["verdict"], v3.AI_REVIEW_PASS)
        self.assertEqual(parsed["d2"]["verdict"], v3.AI_REVIEW_UNAVAILABLE)

    def test_generation_prompt_routes_hard_questions_to_cs_center(self) -> None:
        msgs = v3.build_messages(
            product_title="헤나", rating=4, option_text=None, review_text="탈색한 머리인데 브라운으로 하려면 어떻게 하나요?",
            guide={"facts": [], "rules": []}, examples=[],
        )
        self.assertIn(f"고객센터({v3.COMPANY_PHONE_NUMBER})", msgs[0]["content"])
        self.assertNotIn(v3.CS_CENTER_HOURS, msgs[0]["content"] + msgs[1]["content"])
        self.assertIn("[개별 상담 안내]", msgs[1]["content"])
        long_review = "염색 잘 됐어요. 색이 자연스럽고 냄새도 없어서 만족합니다. " * 6
        for review, expected in (
            ("향이 은은하고 좋아요.", ""),
            (long_review, ""),
            ("사용 후 바로 샴푸해도 되나요?", v3.CS_KIND_QUESTION),
            ("원래 이런 거 맞지요", v3.CS_KIND_QUESTION),
            ("생각보다 색이 너무 빨갛게 나왔어요", v3.CS_KIND_COLOR_MISMATCH),
            ("펌한 머리인데 써도 될까요?", v3.CS_KIND_COMPLEX_HAIR),
            ("붉은기가 올라와서 어떻게 더 어둡게 잡아야하나 고민되네요", v3.CS_KIND_COMPLEX_HAIR),
            ("염색이 잘 안 돼요", v3.CS_KIND_DYE_FAILURE),
        ):
            self.assertEqual(v3.cs_guidance_kind(review), expected, msg=review)
        self.assertFalse(v3.needs_cs_center_guidance("사용 후 바로 샴푸해도 되나요?"))
        self.assertTrue(v3.needs_cs_center_guidance("생각보다 색이 너무 빨갛게 나왔어요"))
        question = v3.build_messages(
            product_title="헤나", rating=5, option_text=None, review_text="사용 후 바로 샴푸해도 되나요?",
            guide={"facts": [], "rules": []}, examples=[],
        )
        self.assertIn("[질문 답변 안내]", question[1]["content"])
        self.assertIn("공식 사용가이드 항목이 없습니다", question[1]["content"])
        self.assertNotIn("[개별 상담 안내]", question[1]["content"])
        answerable = v3.build_messages(
            product_title="헤나", rating=5, option_text=None, review_text="사용 후 바로 샴푸해도 되나요?",
            guide={"facts": [{"unitKey": "html:faq:rinse-shampoo", "text": "샴푸는 다음 날"}], "rules": []}, examples=[],
        )
        self.assertIn("직접 간결하게 답하고, 고객센터는 안내하지 마세요", answerable[1]["content"])
        for review, expected in (
            ("빨갛게는 되는데 브라운으로 한번 더 하는데도 빨갛기만 해요", True),
            ("염색이 잘 안 돼요", True),
            ("색이 금방 빠져요", True),
            ("색조절에 실패했어요", True),
            ("흰머리가 그대로예요", True),
            ("염색 잘 됐어요. 색이 예뻐요", False),
            ("냄새 안 나고 좋아요", False),
        ):
            self.assertEqual(v3.is_dye_failure_complaint(review), expected, msg=review)
        dye = v3.build_messages(
            product_title="헤나", rating=2, option_text=None, review_text="염색이 잘 안 돼요",
            guide={"facts": [], "rules": []}, examples=[],
        )
        self.assertIn("[염색 불만 상담 안내]", dye[1]["content"])
        self.assertNotIn("[개별 상담 안내]", dye[1]["content"])
        for satisfied in ("향이 은은하고 좋아요.", long_review):
            short = v3.build_messages(
                product_title="헤나", rating=5, option_text=None, review_text=satisfied,
                guide={"facts": [], "rules": []}, examples=[],
            )
            self.assertNotIn(v3.COMPANY_PHONE_NUMBER, short[1]["content"])
            self.assertNotIn("상담 안내]", short[1]["content"])

    def test_source_round_trip(self) -> None:
        self.assertTrue(v3.ai_review_passed(v3.ai_review_source({"verdict": "PASS", "codes": [], "reason": "ok"}, "gpt-5.5")))
        self.assertFalse(v3.ai_review_passed(v3.ai_review_source({"verdict": "HOLD", "codes": ["OTHER"]}, "gpt-5.5")))
        self.assertFalse(v3.ai_review_passed(v3.ai_review_source({"verdict": "UNAVAILABLE"}, "gpt-5.5")))
        self.assertFalse(v3.ai_review_passed(None))

    def test_messages_carry_review_reply_guide_and_phone_rule(self) -> None:
        msgs = v3.build_ai_review_messages(
            product_title="헤나", rating=5, option_text="브라운", review_text="붉은색 눌러 주려고 구입함",
            reply_text="붉은색을 원하셔서 구매하셨다니 기쁩니다.", guide={"facts": []},
        )
        self.assertIn(v3.COMPANY_PHONE_NUMBER, msgs[0]["content"])
        self.assertIn(v3.CS_CENTER_HOURS, msgs[0]["content"])
        self.assertIn("INTENT_REVERSAL", msgs[0]["content"])
        self.assertIn("붉은색 눌러 주려고 구입함", msgs[1]["content"])
        self.assertIn("공식 가이드 항목 없음", msgs[1]["content"])


class _FakeResp:
    def __init__(self, status: int, body: object):
        self.status_code = status
        self._body = body
        self.text = str(body)

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class AiReviewCallTest(unittest.TestCase):
    REVIEW = type("R", (), {
        "product_url": "https://smartstore.naver.com/testmall/products/9001", "product_title": "헤나",
        "option_text": None, "review_text": "향이 좋아요", "rating": 5.0,
    })()

    def _call(self, resp=None, *, key="sk-test", exc=None):
        sent: list[dict] = []

        def post(*, api_key, payload, timeout):
            sent.append(payload)
            if exc is not None:
                raise exc
            return resp

        with patch("main._get_api_setting", return_value=key), \
             patch("main._review_reply_product_title", return_value="헤나"), \
             patch("main.review_reply_v3.load_guide_units", return_value=[]), \
             patch("main._post_openai_chat_completion_compatible", side_effect=post):
            return main._review_reply_ai_review(None, review_row=self.REVIEW, draft_text=CLEAN_REPLY), sent

    def test_pass_uses_fixed_reviewer_model(self) -> None:
        body = {"model": "gpt-5.5-2026-04-23", "choices": [{"message": {"content": '{"verdict":"PASS","codes":[],"reason":"ok"}'}}]}
        result, sent = self._call(_FakeResp(200, body))
        self.assertEqual((result["verdict"], result["model"]), (v3.AI_REVIEW_PASS, "gpt-5.5-2026-04-23"))
        self.assertEqual(sent[0]["model"], v3.AI_REVIEW_MODEL)
        self.assertNotIn("temperature", sent[0])
        self.assertEqual(sent[0]["response_format"], {"type": "json_object"})

    def test_failures_are_unavailable_not_pass(self) -> None:
        for kwargs, reason in (
            ({"resp": _FakeResp(503, {})}, "http_503"),
            ({"resp": _FakeResp(200, ValueError("bad"))}, "response_parse_failed"),
            ({"resp": _FakeResp(200, {"choices": [{"message": {"content": "좋습니다"}}]})}, "response_not_json"),
            ({"exc": TimeoutError()}, "request_failed:TimeoutError"),
            ({"key": ""}, "openai_key_missing"),
        ):
            result, _ = self._call(**kwargs)
            self.assertEqual((result["verdict"], result["reason"]), (v3.AI_REVIEW_UNAVAILABLE, reason), msg=reason)


class PostBodyClassificationTest(unittest.TestCase):
    TEXT = "안녕하세요 고객님, 소중한 리뷰 감사합니다."

    def test_classification(self) -> None:
        cases = (
            ({"read_ok": True, "row_count": 1, "body": self.TEXT}, v3.POST_BODY_EXACT_MATCH, "exact"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT.replace(" ", "  ") + "\n"}, v3.POST_BODY_EXACT_MATCH, "whitespace_only"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT.replace(", ", ",\n")}, v3.POST_BODY_EXACT_MATCH, "whitespace_only"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT.replace("감사합니다", "감사 합니다")}, v3.POST_BODY_CONTENT_MISMATCH, "body_differs"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT.replace("소중한 리뷰", "소중한리뷰")}, v3.POST_BODY_CONTENT_MISMATCH, "body_differs"),
            ({"read_ok": True, "row_count": 1, "body": self.TEXT + " 추가"}, v3.POST_BODY_CONTENT_MISMATCH, "body_differs"),
            ({"read_ok": True, "row_count": 2, "body": self.TEXT}, v3.POST_BODY_WRONG_REVIEW, "search_rows_2"),
            ({"read_ok": False, "reason": "reply_field_empty"}, v3.POST_BODY_UNVERIFIABLE, "reply_field_empty"),
            ({}, v3.POST_BODY_UNVERIFIABLE, "body_not_read"),
        )
        for read, state, reason in cases:
            result = v3.classify_post_body(self.TEXT, read)
            self.assertEqual((result["state"], result["reason"]), (state, reason), msg=read)

    def test_68_audit_comparison_is_reproduced(self) -> None:
        # Same rule the 68-post audit applied: exact text, whitespace-insensitive, one search row.
        for text in (CLEAN_REPLY, "안녕하세요, 고객님! 염색이 잘 되셨다니 기쁩니다.\n감사합니다!"):
            self.assertEqual(
                v3.classify_post_body(text, {"read_ok": True, "row_count": 1, "body": text})["state"],
                v3.POST_BODY_EXACT_MATCH,
            )

    def test_body_read_failure_is_unverifiable_not_post_failure(self) -> None:
        review_row = type("R", (), {"review_id_original": "5080000000"})()
        with patch("main._read_seller_center_reply_body", return_value={"read_ok": False, "reason": "seller_review_page_not_open"}):
            result = main._verify_review_reply_post_body(review_row, self.TEXT)
        self.assertEqual(result["state"], v3.POST_BODY_UNVERIFIABLE)
        self.assertEqual(result["reason"], "seller_review_page_not_open")


class SellerCenterReadinessTest(unittest.TestCase):
    def test_readiness_reports_reason_without_raising(self) -> None:
        with patch("main._pw_in_worker_thread", return_value=True), patch("main._playwright_enabled", return_value=False):
            self.assertEqual(main._review_reply_seller_center_ready(), {"ready": False, "reason": "playwright_disabled"})
        with patch("main._pw_in_worker_thread", return_value=True), patch("main._playwright_enabled", return_value=True), \
             patch("main._use_host_chrome", return_value=True), patch("main._ensure_pw_context", return_value=object()), \
             patch("main._pw_runtime_mode", return_value="host_cdp"), \
             patch("main._require_existing_seller_review_page", side_effect=HTTPException(status_code=503, detail="seller_review_page_not_open")):
            self.assertEqual(
                main._review_reply_seller_center_ready(), {"ready": False, "reason": "seller_review_page_not_open"}
            )
        with patch("main._pw_in_worker_thread", return_value=True), patch("main._playwright_enabled", return_value=True), \
             patch("main._use_host_chrome", return_value=True), patch("main._ensure_pw_context", return_value=object()), \
             patch("main._pw_runtime_mode", return_value="host_cdp"), \
             patch("main._require_existing_seller_review_page", return_value=object()), \
             patch("main._ensure_smartstore_review_management_page", return_value=None):
            self.assertEqual(main._review_reply_seller_center_ready(), {"ready": True, "reason": "ok"})


class _FakeLocator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector
        self.first = self

    def click(self, timeout=None):
        if self.selector == "editor" and self.page.fail == "editor_click":
            raise RuntimeError("editor click")
        if self.selector == "submit":
            self.page.submit_clicks += 1
            if self.page.fail == "submit_click":
                raise RuntimeError("submit click")

    def press(self, *_a, **_k):
        return None

    def fill(self, *_a, **_k):
        if self.page.fail == "input":
            raise RuntimeError("fill")

    def blur(self, *_a, **_k):
        return None


class FakeEditorPage(FakeSubmitPage):
    def __init__(self, fail: str):
        super().__init__()
        self.fail = fail
        self.submit_clicks = 0

    def evaluate(self, script, _payload=None):
        return {"ok": True, "editor_selector": "editor", "submit_selector": "submit"}

    def locator(self, selector):
        return _FakeLocator(self, selector)


class SubmitStageCodeTest(_DbTestBase):
    def _run(self, page: FakeEditorPage, applied: dict, key_suffix: str):
        key = self._review(f"stage-{key_suffix}")
        with SessionLocal() as db:
            review_row = db.query(NaverReviewRaw).filter(NaverReviewRaw.review_key == key).one()

        def type_text(*_a, **_k):
            if page.fail == "input":
                raise RuntimeError("type")

        with patch("main._playwright_enabled", return_value=True), patch("main._use_host_chrome", return_value=True), \
             patch("main._pw_in_worker_thread", return_value=True), patch("main._ensure_pw_context", return_value=object()), \
             patch("main._pw_runtime_mode", return_value="host_cdp"), \
             patch("main._require_existing_seller_review_page", return_value=page), \
             patch("main._ensure_smartstore_review_management_page", return_value=None), \
             patch("main._seller_center_review_comment_state", return_value={"state": v3.SELLER_CENTER_NOT_REPLIED}), \
             patch("main._open_seller_center_review_detail_modal", return_value=True), \
             patch("main._type_reply_text_into_editor", side_effect=type_text), \
             patch("main._wait_for_reply_text_applied", return_value=applied), \
             patch("main._wait_for_review_reply_submit_confirmation", return_value={"state": "success"}), \
             patch("main._close_existing_seller_center_review_detail_modal", return_value=None):
            try:
                return main._submit_review_reply_via_browser(review_row, "안녕하세요 고객님, 감사합니다.")
            except HTTPException as exc:
                return exc

    def test_each_step_has_distinct_code(self) -> None:
        ok = {"ok": True, "value": "안녕하세요 고객님, 감사합니다.", "counter": 16}
        for idx, (fail, applied, code) in enumerate((
            ("editor_click", ok, "reply_editor_click_failed"),
            ("input", ok, "reply_text_input_failed"),
            ("", {"ok": False, "value": "", "counter": 0}, "reply_text_not_applied"),
            ("submit_click", ok, "reply_submit_click_uncertain"),
        )):
            page = FakeEditorPage(fail)
            result = self._run(page, applied, str(idx))
            self.assertIsInstance(result, HTTPException, msg=code)
            self.assertEqual(result.detail, code)
            self.assertIsNone(main._classify_review_reply_terminal_failure(result))
            if code == "reply_text_not_applied":
                self.assertEqual(result.headers["X-Reply-Apply-State"], "value_length=0;expected_length=17;counter=0")
                self.assertEqual(page.submit_clicks, 0)

    def test_successful_steps_still_submit_once(self) -> None:
        page = FakeEditorPage("")
        result = self._run(page, {"ok": True, "value": "안녕하세요 고객님, 감사합니다.", "counter": 16}, "ok")
        self.assertIsInstance(result, dict)
        self.assertEqual(page.submit_clicks, 1)


SENSITIVE_POSTED_CASES = (
    ("5080794422", "아주 좋아요 임산부라 구매했어요",
     "안녕하세요, 고객님! 저희 제품을 구매해 주셔서 진심으로 감사합니다. 임산부이신 고객님께서 안전하고 건강한 제품을 선택하신 것에 대해 매우 기쁘게 생각합니다. 앞으로도 만족스러운 사용 경험이 되시길 바랍니다. 좋은 하루 되세요!",
     {"pregnancy_or_nursing", "PREGNANCY_MENTION"}),
    ("5080639961", "머리카락이 가늘고 숱이 많지 않았는데 사용 후 머리카락도 굵어지고 숱도 많아졌어요.",
     "안녕하세요! 소중한 리뷰 남겨주셔서 감사합니다. 머리카락이 굵어지고 숱이 많아졌다는 말씀에 정말 기쁩니다. 고객님께서 만족하신 것 같아 저희도 큰 보람을 느낍니다. 앞으로도 좋은 제품으로 함께할 수 있기를 바랍니다. 감사합니다!",
     {"hair_loss_or_growth", "UNVERIFIED_EFFICACY"}),
    ("5080322560", "이거 쓰면서 지루성 탈모, 비듬 다 고침 색보정 역할이라 블랙이 되진않아도 하얀 새치가 브라운으로 보정되니 새치가없어보입니다 머리숱을 지켜내는것만으로 감사",
     "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 새치가 브라운으로 보정되어 만족스러운 결과를 얻으셨다니 저희도 기쁩니다. 머리숱을 지켜내는 데 도움이 되었다니 정말 다행입니다. 앞으로도 건강한 모발 관리에 도움이 되길 바랍니다. 감사합니다!",
     {"hair_loss_or_growth", "UNVERIFIED_EFFICACY"}),
    ("5080648018", "우선, 염색은 그래도 잘 되었음, 머리결도 좋구~~ 단지, 염색하는 시간이 넘 오래걸리고 ,, 풀냄새가 너무나서,, 머리가아픔ㅋ",
     "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 염색 결과에 만족하셨다니 기쁩니다. 다만, 염색 시간과 풀 냄새로 불편함을 느끼셨다니 안타깝습니다. 천연 성분으로 인해 냄새가 날 수 있지만, 시간이 지나면 완화될 수 있습니다. 앞으로도 좋은 제품으로 보답할 수 있도록 노력하겠습니다. 감사합니다.",
     {"body_reaction", "SAFETY_GUIDANCE_MISSING"}),
    ("5081023273", "붉은색 눌러 주려고 구입함",
     "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 붉은색을 원하셔서 구매하셨다니, 고객님의 기대에 부응할 수 있도록 최선을 다하겠습니다. 사용하시면서 궁금한 점이나 추가로 필요한 정보가 있으시면 언제든지 문의해 주세요. 감사합니다.",
     {"INTENT_REVERSAL_RISK"}),
    ("5080190901", "두번째 구입입니다 일반염색후 시일 지나면 안예쁘게 탈색되는 현상이 없어요",
     "안녕하세요, 고객님! 두 번째 구매에 대한 소중한 리뷰 감사드립니다. 일반 염색 후에도 색상이 잘 유지되어 만족하신 것 같아 기쁩니다. 앞으로도 저희 제품을 통해 좋은 경험을 이어가시길 바랍니다. 감사합니다!",
     {"COMPARISON_NEEDS_REVIEW"}),
    ("5080467318", "시간이 오래걸려 별 하나를 뺐어요. 머리결은 한번만 해도 많이 개선이 되서 만족합니다. 갈색과 레드를 섞어서 한번에 하는것은 색이 잘 안나오니 불편하더라도 레드후 브라운염색을 해야 제대로 색이 나옵니다",
     "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 머리결 개선에 만족하셨다니 기쁩니다. 색상 조합에 대한 조언도 감사드리며, 레드와 브라운의 비율을 조정해 보시면 더 나은 결과를 얻으실 수 있을 것입니다. 사용 중 궁금한 점이 있으시면 언제든지 문의해 주세요. 좋은 하루 되세요!",
     {"USAGE_ADVICE_NEEDS_REVIEW"}),
)

NEGATED_REACTION_POSTED_CASES = (
    ("두피가 민감한 데 아픈 것도 없고 자연스러워요",
     "안녕하세요 고객님! 두피가 민감하신데도 불구하고 저희 헤나 염색약이 편안하게 사용되었다니 정말 기쁩니다. 자연스러운 색감이 마음에 드셨다니 다행입니다. 앞으로도 좋은 제품으로 보답할 수 있도록 노력하겠습니다. 감사합니다."),
    ("샤워후에 몸에 바르고 있는데 흡수력 진짜입니다 요즘같이 건조할때 가렵지 않고 좋아요",
     "안녕하세요 고객님! 호호바오일을 사용해 주셔서 감사합니다. 흡수력이 뛰어나고 건조한 날씨에도 가렵지 않다는 말씀에 저희도 기쁩니다. 앞으로도 고객님의 피부에 도움이 되길 바라며, 좋은 하루 되세요!"),
    ("자극적이지않아서 좋아요. 재구매합니다",
     "안녕하세요, 고객님! 소중한 후기 남겨주셔서 감사합니다. 자극이 없어서 만족하셨다니 정말 기쁘네요. 앞으로도 편안하게 사용하시면서 좋은 경험 이어가시길 바랍니다. 감사합니다!"),
    ("걱정하면서 했는데 생각보다 색깔 마음에 들어요 8*2로 했는데 진갈색톤 피부자극없는거 같아서 다행임",
     "안녕하세요, 고객님! 저희 수자타 헤나 염색약을 사용해주시고 소중한 리뷰 남겨주셔서 감사합니다. 색상이 마음에 드셨다니 정말 기쁩니다. 피부 자극이 없었다고 하셔서 저희도 안심이 되네요. 앞으로도 건강한 염색 경험하시길 바랍니다. 감사합니다!"),
    ("머리가 아프지 않고 냄새도 순해요", CLEAN_REPLY),
)


class SensitiveAutoApproveTest(unittest.TestCase):
    def _evaluate(self, review: str, reply: str, rating: float = 5.0) -> dict:
        return v3.evaluate_auto_approve(
            rating=rating, review_text=review, draft_text=reply, draft_status="generated", prompt_version=v3.PROMPT_VERSION
        )

    def test_flagged_posted_replies_are_held_for_admin(self) -> None:
        for review_id, review, reply, expected in SENSITIVE_POSTED_CASES:
            result = self._evaluate(review, reply)
            self.assertFalse(result["eligible"], msg=review_id)
            codes = set(result["sensitive"]) | set(result["quality"]["blocking"])
            self.assertTrue(expected <= codes, msg=f"{review_id}: {codes}")

    def test_sensitive_review_blocks_even_with_clean_reply(self) -> None:
        for review in ("임신 중이라 천연 제품 찾다가 샀어요", "수유 중에도 써도 되나요", "탈모가 심해서 샀어요", "냄새 때문에 두통이 왔어요"):
            result = self._evaluate(review, CLEAN_REPLY)
            self.assertFalse(result["eligible"], msg=review)
            self.assertIn("sensitive_review", result["reasons"])

    def test_negated_reactions_stay_eligible(self) -> None:
        for review, reply in NEGATED_REACTION_POSTED_CASES:
            result = self._evaluate(review, reply)
            self.assertEqual(result["sensitive"], [], msg=review)
            self.assertTrue(result["eligible"], msg=f"{review}: {result['reasons']} {result['quality']['blocking']}")

    def test_additional_reference_cases_current_state(self) -> None:
        held = self._evaluate(
            "아주 좋아요 임산부라 구매했어요",
            "안녕하세요, 고객님! 소중한 후기 남겨주셔서 감사합니다. 임산부이신데 저희 제품을 선택해 주셔서 정말 기쁩니다. 앞으로도 안전하고 좋은 제품으로 고객님의 기대에 부응할 수 있도록 노력하겠습니다. 좋은 하루 되세요!",
        )
        self.assertFalse(held["eligible"])  # 5080794814
        self.assertIn("PREGNANCY_MENTION", held["quality"]["blocking"])
        # 5080643337: CS phone number in the reply is not a safety check; it stays eligible and is left to admin review.
        phone = self._evaluate(
            "늘 사용하는 제품입니다.",
            "안녕하세요, 고객님. 소중한 리뷰 남겨주셔서 감사합니다. 늘 사용하시는 제품이라니 정말 기쁩니다. 사용하시면서 느끼신 점이나 추가로 공유하고 싶으신 내용이 있으시면 언제든지 고객센터(02-455-1991)나 Q&A로 문의해 주세요. 앞으로도 좋은 제품으로 보답하겠습니다. 감사합니다.",
        )
        self.assertTrue(phone["eligible"], msg=phone["reasons"])

    def test_known_false_positives_current_state(self) -> None:
        # Normal replies currently routed to admin review (observed, not relaxed in this release).
        cases = (
            ("5081260767", "여러 헤나 중 두 번째 구매인데, 다른 헤나보다 색이 예쁘게 들어서 다른 사람들이 예쁘다고 난리네요. 색이 너무 튀지 않아 좋아요.",
             "안녕하세요, 고객님. 다른 헤나보다 색이 자연스럽고 예쁘게 나왔다고 느끼셨다니 정말 기쁩니다. 주변에서도 예쁘다는 칭찬을 들으셨다니 더욱 반갑네요. 소중한 후기 감사합니다.",
             "COMPARISON_NEEDS_REVIEW"),
            ("5080683538", "몇년째 이것만 쓰고있습니다. 화학제품과 달리 순하고 좋아요. 다만 두번씩 염색하기 좀 힘드네요.",
             "안녕하세요, 고객님! 몇 년째 저희 제품을 사랑해주셔서 정말 감사드립니다. 화학 제품 대신 천연 염색약을 선택해주신 점에 대해 기쁘게 생각하며, 염색 과정이 조금 힘드셨다는 말씀도 잘 들었습니다. 감사합니다!",
             "COMPARISON_NEEDS_REVIEW"),
            ("5080652867", "늘 사용하는 제품이예요. 잠시 다른 제품 사용 해 보았는데 역시 수자타가 저에게는 최고네요.",
             "안녕하세요, 고객님! 저희 제품을 늘 애용해 주셔서 정말 감사합니다. 다른 제품을 사용해 보셨다가 다시 수자타로 돌아오신 것에 기쁘게 생각합니다. 좋은 하루 되세요!",
             "COMPARISON_NEEDS_REVIEW"),
            ("5081053137", "염색약 순하고 어렵지않게 잘했는데요 색조절에 실패했어요 1대1정도 섞으니 일케됏어요",
             "안녕하세요, 고객님! 소중한 리뷰 남겨주셔서 감사합니다. 1대1 비율로 섞으셨다면, 붉은색이 강조될 수 있습니다. 브라운 8: 레드 2 비율로 조절해 보시면 더 원하는 색상을 얻으실 수 있을 거예요. 감사합니다!",
             "USAGE_ADVICE_NEEDS_REVIEW"),
        )
        for review_id, review, reply, code in cases:
            result = self._evaluate(review, reply)
            self.assertEqual(result["sensitive"], [], msg=review_id)
            self.assertFalse(result["eligible"], msg=review_id)
            self.assertIn(code, result["quality"]["blocking"], msg=review_id)

    def test_low_ratings_remain_blocked(self) -> None:
        for rating, reason in ((3.0, "rating_requires_admin_review"), (2.0, "rating_requires_admin_direct"), (1.0, "rating_requires_admin_direct")):
            result = self._evaluate("향이 은은하고 좋아요.", CLEAN_REPLY, rating=rating)
            self.assertIn(reason, result["reasons"])


if __name__ == "__main__":
    unittest.main()
