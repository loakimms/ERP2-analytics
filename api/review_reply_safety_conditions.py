"""HR-01: detects replies that make stopping use conditional on symptoms persisting or worsening.

Official guidance: stop using the product as soon as discomfort or an abnormal reaction appears; see a
specialist if symptoms persist. A reply narrows that rule when the stop instruction itself is attached to a
persistence / severity / "not temporary" condition, or when it tells the customer to keep using despite a
reaction. The check is clause based: the qualifier must sit in the condition clause that governs the stop
verb, so "이상이 있으면 즉시 중단하고, 증상이 지속되면 전문의 상담" stays normal.
"""

from __future__ import annotations

import re

VERDICT_NARROWED = "NARROWED_STOP_CONDITION"
VERDICT_CONTINUE = "CONTINUE_DESPITE_SYMPTOM"
VERDICT_NORMAL = "NORMAL_STOP_GUIDANCE"
VERDICT_NONE = "NO_STOP_GUIDANCE"
BLOCKING_VERDICTS = (VERDICT_NARROWED, VERDICT_CONTINUE)
# Warning only (owner decision pending): stop depends on the customer concluding it is an allergy.
FINDING_SELF_JUDGMENT = "STOP_REQUIRES_SELF_JUDGMENT"

_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?\n]*")
_STOP_RE = re.compile(r"(?:사용\s*(?:을|를)?\s*)?(?:즉시\s*|바로\s*|곧바로\s*)?(?:중단|중지|멈추|멈춰|멈춤|그만\s*(?:두|하|쓰))")
_STOP_NEGATED_RE = re.compile(r"(?:중단|중지|멈추|멈춰|그만\s*(?:두|하|쓰))\s*(?:하실|할)?\s*(?:필요(?:는|가)?\s*없|하지\s*않으셔도|안\s*하셔도)")
_CONDITION_END_RE = re.compile(r"(?:시|으시|하시|되시|되|하|이|이시|라|이라|다|으)?(?:면|다면|라면|신다면|시면|으면)(?=[\s,]|$)|경우(?:에는|엔|에|라면)?|때(?!문)(?:에는|는)?|시에는?")
# Quotative "~라고/~다고" and "아니고" continue the same condition, so they are not clause boundaries.
_CLAUSE_BOUNDARY_RE = re.compile(r"(?:,|그리고|또한|다만|하지만|그러나|만약)\s*|(?<=[가-힣])(?<![라다니])(?:고|며)\s+|(?<=[가-힣])(?:지만|는데|는데요|니까)\s+")
_ACTION_RE = re.compile(r"전문의|피부과|병원|진료|상담|받으|하시고|해\s*주시고|드리고")
_NARROWING_RE = re.compile(
    r"계속\s*(?:되|돼|됐|될|된|됨|해서|하여|하면|하시|나타|있|남|불편|가렵|가려|따가|아프|아파)"
    r"|지속\s*(?:되|돼|됐|될|된|됨|적|해서|하면|하)"
    r"|오래\s*(?:가|지속|계속|남)|오랫동안\s*(?:지속|계속)"
    r"|심하|심해|심할|심한|심각"
    r"|가라앉지|가시지|사라지지|나아지지|없어지지|좋아지지|진정되지|낫지|개선되지"
    r"|일시적[^.!?,]{0,14}?(?:이|이지)?\s*(?:아니|않)"
    r"|장기적|반복적|반복\s*(?:되|돼|된|해서|하여)|주기적"
    r"|악화"
    r"|\d+\s*(?:시간|일|주)\s*(?:이상|넘게|넘어|지나도|후에도|이\s*지나도)"
    r"|며칠|하루\s*(?:이상|넘게|지나도)|참기\s*(?:어렵|힘들)|견디기\s*(?:어렵|힘들)"
    r"|참을\s*수\s*없|견딜\s*수\s*없|못\s*참으"
    r"|예민(?:하|한|할|하신|하시)"
)
_SYMPTOM_RE = re.compile(
    r"가려|가렵|따가|따끔|자극|트러블|발진|두드러기|붉어|붉게\s*(?:올라|부)|부어|붓|화끈|열감|진물|통증|따갑|쓰라"
    r"|알러지|알레르기|이상\s*(?:반응|증상|이|이\s*있|을\s*느끼)|반응|불편|증상|두통|어지러"
)
_SELF_JUDGMENT_RE = re.compile(r"(?:알러지|알레르기)[^.!?]{0,8}(?:라고|이라고|로)\s*(?:판단|생각|추측|의심|확인)")
_ONSET_RE = re.compile(r"조금이라도|불편(?:하시|함|감)[^.!?]{0,6}(?:느끼|있|생기)|이상(?:이|을)?\s*(?:느끼|있|생기)|발진|가려움이\s*(?:있|생기)")
_CONTINUE_RE = re.compile(
    r"(?:계속|그대로|꾸준히)\s*(?:사용|쓰|염색|바르)\s*(?:하셔도|해도|하시면|하셔야|해\s*주셔도|해주셔도|하시는\s*것도)"
    r"|사용\s*(?:하셔도|해도)\s*(?:괜찮|무방|문제\s*없)"
    r"|일시적(?:인)?\s*(?:현상|반응|증상)(?:이니|이므로|이라|이에요|입니다|일\s*수|이기)"
    r"|자연스러운\s*(?:현상|반응)|명현\s*(?:현상|반응)|적응\s*(?:기간|과정)"
)
_CONTINUE_NEGATED_RE = re.compile(r"계속\s*(?:사용|쓰|염색)\s*(?:하지|하시지|마|말)")
_SYMPTOM_ABSENT_RE = re.compile(
    r"(?:(?:알레르기|알러지|피부)\s*)?(?:자극|트러블|부작용|반응|불편|증상|이상|알레르기|알러지)\s*(?:이|은|가|도|만)?\s*(?:전혀\s*)?(?:없|적|덜|않)"
)


def _has_symptom(sentence: str) -> bool:
    return bool(_SYMPTOM_RE.search(_SYMPTOM_ABSENT_RE.sub(" ", sentence)))


def _sentences(text: str) -> list[str]:
    return [m.group(0).strip() for m in _SENTENCE_RE.finditer(text or "") if m.group(0).strip()]


def _governing_condition(sentence: str, stop_start: int) -> str | None:
    """Condition clause that directly governs the stop verb: the text between the last clause boundary
    before the condition ending and the stop verb. None when the stop is unconditional."""
    prefix = sentence[:stop_start]
    ends = list(_CONDITION_END_RE.finditer(prefix))
    if not ends:
        return None
    last_end = ends[-1]
    if len(prefix) - last_end.end() > 45:
        return None
    head = prefix[: last_end.end()]
    # Cut only after a clause that is complete on its own (its own condition or action), so
    # "일시적인 것이 아니라, 지속적이고 ~라면" stays one condition.
    cut = 0
    for b in _CLAUSE_BOUNDARY_RE.finditer(head):
        if b.end() >= last_end.start():
            break
        segment = head[cut:b.start()]
        if _CONDITION_END_RE.search(segment) or _STOP_RE.search(segment) or _ACTION_RE.search(segment):
            cut = b.end()
    return head[cut:].strip(" ,")


def assess_stop_guidance(text: object) -> dict:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    findings: list[dict] = []
    has_normal = False
    for sentence in _sentences(value):
        for stop in _STOP_RE.finditer(sentence):
            if _STOP_NEGATED_RE.match(sentence, stop.start()) or _STOP_NEGATED_RE.search(sentence[stop.start(): stop.end() + 20]):
                findings.append({"type": VERDICT_CONTINUE, "sentence": sentence, "condition": None, "qualifier": "STOP_NOT_NEEDED"})
                continue
            condition = _governing_condition(sentence, stop.start())
            qualifier = _NARROWING_RE.search(condition) if condition else None
            if qualifier:
                findings.append({"type": VERDICT_NARROWED, "sentence": sentence, "condition": condition, "qualifier": qualifier.group(0)})
                continue
            has_normal = True
            self_judgment = _SELF_JUDGMENT_RE.search(condition) if condition else None
            if self_judgment and not _ONSET_RE.search(condition):
                findings.append({"type": FINDING_SELF_JUDGMENT, "sentence": sentence, "condition": condition, "qualifier": self_judgment.group(0)})
        if _CONTINUE_RE.search(sentence) and _has_symptom(sentence) and not _CONTINUE_NEGATED_RE.search(sentence):
            findings.append({"type": VERDICT_CONTINUE, "sentence": sentence, "condition": None, "qualifier": _CONTINUE_RE.search(sentence).group(0)})
    types = {f["type"] for f in findings}
    if VERDICT_NARROWED in types:
        verdict = VERDICT_NARROWED
    elif VERDICT_CONTINUE in types:
        verdict = VERDICT_CONTINUE
    elif has_normal:
        verdict = VERDICT_NORMAL
    else:
        verdict = VERDICT_NONE
    return {
        "verdict": verdict,
        "blocking": verdict in BLOCKING_VERDICTS,
        "warnings": sorted({f["type"] for f in findings} - set(BLOCKING_VERDICTS)),
        "findings": findings,
    }


def narrows_stop_condition(text: object) -> bool:
    return assess_stop_guidance(text)["blocking"]
