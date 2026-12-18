"""Final publish gate: the mandatory-safety subset of the existing reply rule check, run on the exact text being posted.

Customer-safety and medical-claim codes cannot be cleared by an ordinary approval; quality and policy holds stay an
admin judgement. Codes always come from review_reply_generation_v3.check_reply_quality, so the gate never adds a code
the rule check did not raise. For two codes whose word-level trigger also fires on satisfied reviews, the gate reads
the context before making the code a hard block:

- SAFETY_GUIDANCE_MISSING stays mandatory when the review reports a current reaction, when a reaction-prone customer
  has no established use of the product (undecided cases stay blocked), or when the reply itself asserts the product
  is safe. A past reaction to another product, a negated mention or a long-time allergic user is not a current report.
- UNVERIFIED_EFFICACY stays mandatory when the reply turns a hair or efficacy statement into the seller's claim.
  Restating what the customer wrote, or the product name "맥주효모 탈모 샴푸", is not a claim on its own.

The generation QA, auto approve and auto post decisions keep using the unrefined check, so their HOLDs are unchanged.
"""

import re

import review_reply_generation_v3 as review_reply_v3

MANDATORY_SAFETY_CODES = frozenset(
    {
        "EMPTY_REPLY",
        "SAFETY_STOP_CONDITION_NARROWED",
        "SAFETY_BLAME",
        "SAFETY_GUIDANCE_MISSING",
        "UNVERIFIED_EFFICACY",
        "PREGNANCY_MENTION",
    }
)
BLOCKER_MANDATORY_SAFETY = "mandatory_safety_blocked"
BLOCKER_LABELS: dict[str, str] = {
    BLOCKER_MANDATORY_SAFETY: (
        "피부 이상 안내 누락·고객 탓·의학적 효능 단정 등 필수 안전 검사를 통과하지 못해 게시하지 않았습니다. "
        "답글을 고친 뒤 다시 검수하고 게시하세요."
    ),
}

REACTION_CURRENT = "CURRENT"
REACTION_NEGATED = "NEGATED"
REACTION_OTHER_PRODUCT = "OTHER_PRODUCT"
REACTION_DISPOSITION = "DISPOSITION"

_CLAUSE_SPLIT_RE = re.compile(
    r"([.!?\n]+|(?:[는은인든운한런된졌했었았웠였]데|지만|다가|그런데|근데|하지만|그래도)\s*)"
)
_PAST_CONTRAST_RE = re.compile(r"[었았웠였했]는데|[었았웠였했]지만|[었았웠였]다가")
_RELIEF_RE = re.compile(
    r"없|않|안\s*(?:나|생|느껴|일어|올라|되|돼)|덜|적(?:어|고|은|게|다|었|네|음|더|습)|괜찮|벗어|해방"
    r"|참을\s*필요|걱정\s*(?:없|안|을\s*덜)|편안|순하|순해|무난|문제\s*(?:없|안)"
)
_RELIEF_BEFORE_RE = re.compile(r"(?:안|못|전혀|하나도|없이)\s*$")
# 2026-12-18 owner request (AI hold re-check): improvement, worry and "not the kind" wording is not a current reaction.
# "가려움증에 많은 도움을 받았습니다", "트러블이 잘 나는편은 아닌게", "따가울까 가려울까 하는 염려가 사라져서".
# "완화" is left out on purpose: "따가움은 샴푸하면 금방 완화 됩니다" still reports a sting.
# "아닌/아니" only as "잘 나는 편은 아닌": "흑갈색아닌", "난리도 아니네요" follow a real reaction. "사라지고 있어요" is still
# going on, so only the finished "사라졌" counts.
_RELIEF_EXTRA_RE = re.compile(r"도움|사라졌|나아졌|좋아졌|편(?:은|이)?\s*아니|편(?:은|이)?\s*아닌")
_WORRY_RE = re.compile(r"^\S{0,2}까[^.!?]{0,20}(?:염려|걱정|두려|무서)")
# "유분이 넘 많은 제품은 가끔 피부에 트러블이" is a general remark about heavy products, not this one.
_GENERIC_OTHER_PRODUCT_TOPIC_RE = re.compile(
    r"(?:많은|강한|센|진한|무거운|독한|자극적인)\s*(?:제품|화장품|오일|크림|염색약)\s*(?:은|는|들은|들)"
)
# A reaction-prone customer who says they already used it and liked it is not undecided.
_USED_THIS_RE = re.compile(
    r"사용하는데|쓰는데|사용\s*중|쓰는\s*중|써\s*보니|쓰니까|쓰니\s|사용해\s*보니|사용하니|해\s*보니|하고\s*나니"
    r"|만족|강추|좋아요|좋네요|좋았|좋습니다|괜찮았|괜찮네|괜찮아요|잘\s*맞"
)
# A reaction that did happen ("알러지가 일주일뒤에 나타나 피부과 다니며 고생") keeps a reaction-prone review undecided.
_REACTION_HAPPENED_RE = re.compile(
    r"나타나|나타났|올라왔|올라와서|일어났|고생|피부과|병원|진물|부었|붓고|약간\s*영향|영향은\s*있"
    # "염색약과 같이 두피 알르레기가 있기는 한데 어쩔수가 없나봅시다" — still there with this product too.
    r"|있기는\s*한데|있긴\s*한데|어쩔\s*수가?\s*없|같이\s*(?:두피\s*)?알[러레르]"
)
_ALLERGY_WORD_RE = re.compile(r"^알[러레르]")
_NOT_USED_YET_RE = re.compile(r"사용\s*전|미사용|아직\s*(?:안|못)\s*(?:써|사용|해)|써\s*보고|사용해\s*보고")
_ENUMERATION_RE = re.compile(r"거나|이나|든지")
_OTHER_PRODUCT_RE = re.compile(
    # 2026-12-18: typo "디른데품은 머리가려웠어요" and "딴 제품" added.
    r"다른|디른|딴\s*(?:제품|거|건|염색)|일반|기존|시중|미용실|화학|기성|타사|염색\s*제품|염색샴푸|예전|과거|이전|전에는|전엔|그동안"
    r"|\d+\s*년\s*(?:전|동안)|(?:헤나|수자타|이\s*제품)\s*로\s*(?:돌아|바꿔|바꾼|바꾸|갈아|정착)|돌아\s*(?:섰|왔)|바꿨"
)
_DISPOSITION_RE = re.compile(
    r"체질|피부라|피부여서|피부(?:가|이)?\s*(?:예민|민감|약)|예민|민감"
    # Archived 2026-12-18: r"|알[러레르]+지\s*(?:가|때문|땜|로|도|있|피부|체질|반응이\s*(?:있|심))"
    # 2026-12-18: "알레르기" spelled with 기 was read as a current reaction ("두피 알레르기로 헤나 사용하는데 좋아요").
    r"|알[러레르]+[지기]\s*(?:가|때문|땜|로|도|있|피부|체질|반응이\s*(?:있|심))"
)
_ESTABLISHED_USE_RE = re.compile(
    r"(?:\d+|몇|한|두|세|수)\s*년\s*(?:째|동안|이상|넘게|전부터|가까이)|년째|오래(?:전|\s*사용|\s*써|동안|된)|오랫동안"
    r"|늘\s*(?:사용|쓰|구매)|항상\s*(?:사용|쓰|구매)|계속\s*(?:사용|쓰)(?:고|는|중|하고)|사용\s*중|쓰는\s*중|쓰고\s*있"
    r"|사용하고\s*있|정착|재구매|또\s*(?:구매|주문|샀)|다시\s*(?:주문|구매|찾)|이것만|이\s*제품만|만\s*써|만\s*쓰"
)
# A reaction belongs to another brand only when all three hold: the clause is about a named product that is not
# this one, the reaction is told in the past tense, and the review then says the customer switched to this product.
_NAMED_PRODUCT_TOPIC_RE = re.compile(r"(\S{1,8}?)\s*(?:헤나|염색약|염색제|제품)\s*(?:는|은)\s")
_THIS_PRODUCT_PREFIX_RE = re.compile(r"수자타|^(?:이|이번|여기|저희|본|해당|그|요|이\s*집)$")
_PAST_REACTION_RE = re.compile(r"(?:었|았|였|웠)(?:습니다|어요|다|고|는데|지만)")
_SWITCHED_TO_THIS_RE = re.compile(
    r"(?:그러다가?|그래서|이후|그\s*뒤|그\s*후)[^.!?]{0,30}(?:수자타|이\s*제품|여기\s*제품)"
    r"|수자타[^.!?]{0,20}(?:알게|바꾸|바꿔|바꿨|구매|구입|찾|정착)"
)
# 2026-12-17 owner correction: "염색약에 알러지 있어서 천연 헤나염색하는데 만족" is an allergy to ordinary (other
# brand) dye; the customer chose henna because of it. A sensitivity aimed at a dye that is not named as henna or
# Sujata, followed by the customer turning to henna or natural dye, is another product's reaction, not a disposition.
_DYE_ALLERGY_TARGET_RE = re.compile(
    r"(?P<pre>\S{0,8})\s*(?:염[색새]약|염색제|화학\s*염색|새치\s*염색약)\s*(?:에|에는|엔|에도|에\s*대한|으로|에\s*대해)?\s*$"
)
_HENNA_OR_THIS_RE = re.compile(r"헤나|수자타|천연|이\s*제품")
_NEXT_CLAUSE_HENNA_RE = re.compile(r"\s*[^.!?]{0,12}?(?:천연\s*헤나|천연\s*염색|헤나|수자타)")
# 2026-12-17 owner request (NAS review 5130155136): "그냥 염색 약은 두피가 따끔거리는데 요건 좋아요" compares ordinary
# dye with this one. "그냥/보통 염색약" used as the topic (은/는/엔/쓰면/하면) names ordinary dye, not this product.
_PLAIN_DYE_TOPIC_RE = re.compile(
    r"(?:그냥|보통|평범한|흔한)\s*염[색새]\s*(?:약|제)\s*(?:은|는|들은|들|엔|에는|쓰면|하면|으로\s*하면|로\s*하면|만\s*하면)"
)
_TURNED_TO_HENNA_RE = re.compile(
    # Archived 2026-12-18: r"(?:있어서|있어|있고|때문에|땜에|라서|여서|이라|해서)[^.!?]{0,20}(?:헤나|천연\s*염색|수자타|이\s*제품)"
    # 2026-12-18: "염색약 알러지가 심한데 천연헤나 역시 좋아요" — contrast endings (심한데/있지만) also lead to henna.
    r"(?:있어서|있어|있고|때문에|땜에|라서|여서|이라|해서|[한인는있]데|지만|으로|로)[^.!?]{0,20}(?:헤나|천연\s*염색|천연\s*헤나|수자타|이\s*제품)"
)
# "흰머리를 가려줘야" is covering grey hair, not itching ("가려워").
# Archived 2026-12-18: _COVER_SENSE_RE = re.compile(r"^[주줘지져진]")
# 2026-12-18: "새치가 잘 가려집니다", "더 진하게 가려졌습니다" are covering too.
_COVER_SENSE_RE = re.compile(r"^[주줘지져진졌집짐]")
# Archived 2026-12-18: r"셨다니|셨다는|신다니|시다니|말씀|느끼셨|느끼신|받으셨|전해주|하셨군요|모르시|드셨다니"
# 2026-12-18: "긍정적으로 느껴주셔서", "~ 것 같다는 점까지 나눠주셔서", "~ 사용하셨다고" are restatements too.
_CUSTOMER_VOICE_RE = re.compile(
    r"셨다니|셨다는|셨다고|신다니|시다니|말씀|느끼셨|느끼신|느껴\s*주|받으셨|전해\s*주|나눠\s*주|남겨\s*주|하셨군요|모르시|드셨다니"
)
_SELLER_SAFETY_ASSERT_RE = re.compile(
    r"(?:천연|자연|식물)\s*(?:유래\s*)?(?:성분|원료|제품)[^.!?]{0,25}(?:자극|안전|순하|순한|부작용|보호|편안)"
    r"|(?:자극|부작용)\s*(?:이|은)?\s*(?:없는|적은)\s*(?:제품|성분)|안전(?:한|합니다)\s*(?:제품|성분)|두피를\s*보호"
)
_PRODUCT_NAME_HAIR_RE = re.compile(r"(?:맥주\s*효모\s*)?탈모\s*샴푸")
_SELLER_EFFICACY_CUE_RE = re.compile(
    r"효과|도움(?:이|을)?\s*(?:되|드|주|받)|저희\s*제품|덕분|개선|건강(?:에|한|을|하게)|보호|지켜(?:드|주)|좋아지|회복"
)
_REPLY_EFFICACY_CLAIM_RE = re.compile(
    r"효과적|효과가\s*(?:있|좋)|효과를\s*(?:주|드리|보실)|탈모\s*(?:에|를)?\s*(?:도움|개선|예방|완화)"
)


def _clauses(review: str) -> list[tuple[str, str]]:
    parts = _CLAUSE_SPLIT_RE.split(review)
    out: list[tuple[str, str]] = []
    for i in range(0, len(parts), 2):
        clause = parts[i]
        delim = parts[i + 1] if i + 1 < len(parts) else ""
        if clause.strip():
            out.append((clause, delim))
    return out


def _reaction_of_named_other_product(clause: str, match: re.Match, later_text: str) -> bool:
    topic = _NAMED_PRODUCT_TOPIC_RE.search(clause[: match.start()])
    if not topic or _THIS_PRODUCT_PREFIX_RE.search(topic.group(1)):
        return False
    return bool(_PAST_REACTION_RE.search(clause[match.end():])) and bool(_SWITCHED_TO_THIS_RE.search(later_text))


def _allergy_to_other_dye(clause: str, match: re.Match, later_text: str) -> bool:
    target = _DYE_ALLERGY_TARGET_RE.search(clause[: match.start()])
    if not target or _HENNA_OR_THIS_RE.search(target.group("pre") or ""):
        return False
    if _TURNED_TO_HENNA_RE.search(clause[match.end():] + " " + later_text):
        return True
    # The clause splitter consumes "심한데/있는데"; the next clause then opens with the henna the customer turned to.
    return bool(_NEXT_CLAUSE_HENNA_RE.match(later_text))


def _mention_kind(clause: str, match: re.Match, *, delim: str, next_clause: str, later_text: str = "") -> str | None:
    if match.group(0).startswith("가려") and _COVER_SENSE_RE.search(clause[match.end():]):
        return None
    if review_reply_v3._redness_is_hair_color(clause, match):
        return None
    after = clause[match.end():]
    window = after[:40] if _ENUMERATION_RE.search(after[:40]) else after[:20]
    if (
        review_reply_v3._skin_mention_negated(clause, match)
        or _RELIEF_RE.search(window)
        or _RELIEF_BEFORE_RE.search(clause[max(0, match.start() - 6): match.start()])
        or _RELIEF_EXTRA_RE.search(window)
        or _WORRY_RE.search(after)
    ):
        return REACTION_NEGATED
    if (
        _OTHER_PRODUCT_RE.search(clause)
        or _reaction_of_named_other_product(clause, match, later_text)
        or _allergy_to_other_dye(clause, match, later_text)
        or _PLAIN_DYE_TOPIC_RE.search(clause[: match.start()])
        or _GENERIC_OTHER_PRODUCT_TOPIC_RE.search(clause[: match.start()])
    ):
        return REACTION_OTHER_PRODUCT
    if _PAST_CONTRAST_RE.search(clause[-2:] + delim) and (_RELIEF_RE.search(next_clause) or _OTHER_PRODUCT_RE.search(next_clause)):
        return REACTION_OTHER_PRODUCT
    if _DISPOSITION_RE.search(clause):
        return REACTION_DISPOSITION
    return REACTION_CURRENT


def review_reaction_status(review_text: object) -> dict:
    """CURRENT_REACTION, UNDECIDED (reaction-prone customer without established use) or NO_CURRENT_REACTION."""
    review = review_reply_v3._collapse(review_text)
    clauses = _clauses(review)
    kinds: list[str] = []
    disposition_words: list[str] = []
    for idx, (clause, delim) in enumerate(clauses):
        next_clause = clauses[idx + 1][0] if idx + 1 < len(clauses) else ""
        later_text = " ".join(c for c, _ in clauses[idx + 1:])
        for pattern in (review_reply_v3._SKIN_RE, review_reply_v3._BODY_REACTION_RE):
            for m in pattern.finditer(clause):
                kind = _mention_kind(clause, m, delim=delim, next_clause=next_clause, later_text=later_text)
                if kind:
                    kinds.append(kind)
                    if kind == REACTION_DISPOSITION:
                        disposition_words.append(m.group(0))
    if REACTION_CURRENT in kinds:
        status = "CURRENT_REACTION"
    # Archived 2026-12-18: elif REACTION_DISPOSITION in kinds and not _ESTABLISHED_USE_RE.search(review):
    elif (
        REACTION_DISPOSITION in kinds
        and not _ESTABLISHED_USE_RE.search(review)
        and (
            # Only an allergy-prone customer who says they used it and liked it, with no reaction that happened, is
            # cleared. A symptom word read as disposition ("민감해서 … 가끔 가렵기도") stays undecided.
            _NOT_USED_YET_RE.search(review)
            or _REACTION_HAPPENED_RE.search(review)
            or not _USED_THIS_RE.search(review)
            or not all(_ALLERGY_WORD_RE.search(word) for word in disposition_words)
        )
    ):
        status = "UNDECIDED"
    else:
        status = "NO_CURRENT_REACTION"
    return {"status": status, "mentions": kinds}


def _seller_asserts_safety(reply: str) -> bool:
    return any(
        _SELLER_SAFETY_ASSERT_RE.search(s) and not _CUSTOMER_VOICE_RE.search(s)
        for s in review_reply_v3._reply_sentences(reply)
    )


def guidance_required(reply_text: object, review_text: object) -> tuple[bool, str]:
    reply = review_reply_v3._collapse(reply_text)
    status = review_reaction_status(review_text)["status"]
    if status == "CURRENT_REACTION":
        return True, "review_reports_current_reaction"
    if status == "UNDECIDED":
        return True, "reaction_prone_customer_without_established_use"
    if _seller_asserts_safety(reply):
        return True, "reply_asserts_product_safety"
    return False, "no_current_reaction_and_no_seller_safety_claim"


def efficacy_claimed(reply_text: object, review_text: object) -> tuple[bool, str]:
    reply = review_reply_v3._collapse(reply_text)
    review = review_reply_v3._collapse(review_text)
    if review_reply_v3._unverified_efficacy_claim(reply, review):
        return True, "efficacy_or_side_effect_claim"
    if review_reply_v3._unverified_health_or_safety_claim(reply, review):
        return True, "unverified_health_or_safety_claim"
    named_only = False
    for sentence in review_reply_v3._reply_sentences(reply):
        stripped = _PRODUCT_NAME_HAIR_RE.sub(" ", sentence)
        if not review_reply_v3._HAIR_EFFICACY_REPLY_RE.search(stripped):
            named_only = named_only or bool(review_reply_v3._HAIR_EFFICACY_REPLY_RE.search(sentence))
            continue
        if _SELLER_EFFICACY_CUE_RE.search(stripped):
            return True, "reply_attributes_hair_benefit"
        if not (_CUSTOMER_VOICE_RE.search(stripped) and review_reply_v3._HAIR_LOSS_REVIEW_RE.search(review)):
            return True, "hair_benefit_not_a_restatement"
    if named_only and _REPLY_EFFICACY_CLAIM_RE.search(_PRODUCT_NAME_HAIR_RE.sub(" ", reply)):
        return True, "product_name_with_efficacy_claim"
    return False, "restatement_or_product_name_only"


def assess(reply_text: object, review_text: object, rating: object = None) -> dict:
    quality = review_reply_v3.check_reply_quality(reply_text, review_text, rating)
    raised = [code for code in quality.get("blocking") or [] if code in MANDATORY_SAFETY_CODES]
    codes: list[str] = []
    reasons: dict[str, str] = {}
    for code in raised:
        if code == "SAFETY_GUIDANCE_MISSING":
            keep, reasons[code] = guidance_required(reply_text, review_text)
        elif code == "UNVERIFIED_EFFICACY":
            keep, reasons[code] = efficacy_claimed(reply_text, review_text)
        else:
            keep = True
        if keep:
            codes.append(code)
    return {"codes": codes, "raised": raised, "reasons": reasons, "quality_blocking": list(quality.get("blocking") or [])}


def mandatory_safety_codes(reply_text: object, review_text: object, rating: object = None) -> list[str]:
    return assess(reply_text, review_text, rating)["codes"]
