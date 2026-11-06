"""Display class of an approval unit the board holds without an admin record.

The simple flow holds a unit (DETAILED_REVIEW) for very different reasons. The board shows them on separate axes:

- RISK: an aspect is AUTO_BLOCK under the existing risk rules (rule-detected risk candidate, not a confirmed risk).
- NON_CLAIM: a customer-experience echo or a greeting / closing line with no product fact signal in the registry
  (no value, result color, ingredient, caution, procedure, assurance or efficacy-concept flag). A candidate only: the
  source text is kept and nothing is approved or excluded.
- SCOPE: the unit is held only because its product or condition is not settled (HOLD_ONLY). The product side tells a
  product family known from the product page apart from a product that could not be identified at all.
- JUDGEMENT: everything else the simple flow cannot decide (conflict, owner decision, untraceable bundle...).

RISK is checked first, so a rule-detected risk never moves to a softer class. The class is display only: approval
validation, triage, stored records and the existing risk levels are unchanged.
"""
from __future__ import annotations

import re

import review_reply_knowledge_claim_risk as risk_module

RISK = "RISK"
NON_CLAIM = "NON_CLAIM"
SCOPE = "SCOPE"
JUDGEMENT = "JUDGEMENT"

ECHO = "CUSTOMER_EXPERIENCE_ECHO"
GENERAL = "GENERAL_STATEMENT"

# product page -> product family (sujata_n0 product_registry_v1 listings). A bundle page can also carry an oil.
LISTING_FAMILY = {
    "L_HENNA_SINGLE": "FAM_HENNA_POWDER",
    "L_HENNA_BUNDLE_2": "FAM_HENNA_POWDER",
    "L_HENNA_BUNDLE_5": "FAM_HENNA_POWDER",
    "L_HENNA_BUNDLE_11": "FAM_HENNA_POWDER",
    "L_HAIRPACK": "FAM_HERB_HAIRPACK",
    "L_SHAMPOO_BEER_YEAST": "FAM_SHAMPOO",
    "L_SHAMPOO_RED_COLLAGEN": "FAM_SHAMPOO",
    "L_JOJOBA_OIL": "FAM_JOJOBA_OIL",
    "L_ESSENTIAL_OIL": "FAM_ESSENTIAL_OIL",
    "L_ESSENTIAL_OIL_SET": "FAM_ESSENTIAL_OIL",
}
UNKNOWN_FAMILY = "UNKNOWN"

# claim types whose statement can hold for a whole product family; any other type needs the product itself
FAMILY_LEVEL_TYPES = frozenset({"OTHER_INFO", "PURCHASE_GUIDE", "PRODUCT_DESCRIPTION", "ORDER_SHIPPING",
                                "EXCHANGE_RETURN", "CUSTOMER_GUIDANCE"})

# risk categories that carry a product fact or a promise; their presence keeps a unit out of NON_CLAIM
_FACT_CATEGORIES = frozenset({"STOP_GUIDANCE_NARROWED", "UNAPPROVED_COLOR_RESULT", "SAFETY_ASSURANCE",
                              "BODY_SYMPTOM_SENSITIVE", "AD_LABELING_EXPRESSION", "OFFICIAL_CONFLICT_CANDIDATE",
                              "SEQUENCE_INTERVAL", "CONTEXT_DEPENDENT"})
_AUTO_BLOCK_CODES = frozenset(code for code, cat in risk_module.CATEGORIES.items()
                              if cat["level"] == risk_module.LEVEL_AUTO_BLOCK)
_ECHO_ASPECTS = frozenset({"STATEMENT", "EFFICACY"})
_ECHO_TYPES = frozenset({"OTHER_INFO", "EFFICACY_CLAIM"})
# context flags an echo may carry: the efficacy concept the customer reported (never an assurance)
_ECHO_CONTEXT_PREFIX = "EFFICACY_CONCEPT_"

# Wording that can carry a product fact, a usage step, a caution, a health / superiority statement or a pointer to
# other content. The registry has no such signal for every sentence, so a NON_CLAIM candidate is confirmed only when
# no member sentence contains any of them. Deliberately broad: a thank-you that names the product stays knowledge.
FACT_WORDING = re.compile("|".join((
    r"\d",                                                         # numbers, times, ratios, years
    r"레드|브라운|내추럴|암라|호호바|헤어팩|허브팩|샴푸|에센셜|헤나|인디고|트리트먼트|린스",  # products
    r"바르|도포|헹구|섞|개어|감싸|방치|씻|말리|물에|미온수|염색\s*(후|전|시|법|력|약)|펌|사용\s*(법|방법|가이드)",
    r"성분|원료|추출|함유|식물|천연|화학|무첨가|첨가물|실리콘",
    r"유기농|인증|오가닉|에코서트|USDA|COSMOS|시험|실험|검출|품질",
    r"보장|확실|반드시|무자극|안전|부작용|개선|치료|탈모|발모|빠짐|질환|두피|모발|머릿결|모근|최고|최상위|건강을\s*위해",
    r"패치|테스트|테스터|알레르기|자극|가려|간지|따가|붉|중단|피부과|주의|마시고|마세요|말아\s*주|사용(을)?\s*하지|사용하지|못하십",
    r"추천|권해|권장|권하|참고|해\s*주셔도|하셔도|해\s*주세요|동봉|http|www|youtube|v=|링크|영상|QR|상세\s*페이지|안내해",
    r"검사|허가|배합|가루|물을|체질|면역|얼룩|버진|백발|자연|향|숨구멍|생산|정품|판매|산소|전체\s*염색|부분\s*염색|텀|숱|넉넉",
    r"수분|유지|컬|로뜨|파마|시술|몸에|건강에|건강을\s*위한|만족도|시간과|파우치|경제적|반복|여러\s*번|모유|입자|발림|윤기|부드러",
    r"푸석|손상|색\s*유지|염색(이|은)?\s*(가능|됩|되지|거의|잘\s*되)|효과(가|는)?\s*(있|좋아|드)|분명|건강한\s*제품|정직",
)))
# A NON_CLAIM sentence must also read as a greeting, thanks, empathy, apology or wish; anything else stays knowledge.
SOCIAL_WORDING = re.compile("|".join((
    r"감사|고맙|감동|힘이\s*(납|됩|나)|기쁩|기쁘|반갑|반가|축하|복\s*많이|행복|쾌유|쾌차|기원|안녕하세요|명절",
    r"바랍니다|바라겠|바래요|되시길|되길|좋겠습니다|부탁드|애용|노력하겠|보답|최선|챙기겠|준비하겠|기다리겠|찾아뵐|되겠습니다",
    r"안타깝|아쉬|속상|사과드|죄송|불편하셨|불편을\s*드|공감|뿌듯|영광|기대|리뷰|후기|말씀|의견|고견|피드백|인연|사랑",
    r"만족할\s*만한\s*효과를\s*보셨|효과를\s*보셨다니|셨군요|셨다니|거\s*같습니다",
)))
# a star-rating request ("별점 5점 부탁드립니다") is a closing line, not a number about the product
_CLOSING_NUMBER = re.compile(r"별점\s*\d+\s*점")
NON_CLAIM_WORDING_FACT = "WORDING_FACT"
NON_CLAIM_WORDING_UNAVAILABLE = "WORDING_UNAVAILABLE"


def wording_check(unit: dict, excerpts: dict[str, dict], member_ref) -> str | None:
    """None when every member sentence is readable, free of FACT_WORDING and reads as SOCIAL_WORDING; otherwise the
    reason it is not."""
    for m in unit.get("members") or []:
        ex = excerpts.get(member_ref(m)) or {}
        if ex.get("status") != "OK":
            return NON_CLAIM_WORDING_UNAVAILABLE
        text = ex.get("text") or ""
        if FACT_WORDING.search(_CLOSING_NUMBER.sub("", text)) or not SOCIAL_WORDING.search(text):
            return NON_CLAIM_WORDING_FACT
    return None


def listing_families(unit: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for m in unit.get("members") or []:
        fam = LISTING_FAMILY.get(m.get("listing_id") or "", UNKNOWN_FAMILY)
        out[fam] = out.get(fam, 0) + 1
    return out


def _roles(unit: dict) -> set[str]:
    return {m.get("assertion_role") or "UNSPECIFIED" for m in unit.get("members") or []}


def non_claim_basis(unit: dict, risk: dict) -> str | None:
    """ECHO / GENERAL when the registry shows no product fact in the unit, otherwise None."""
    if unit.get("values") or unit.get("result_colors"):
        return None
    if {c["code"] for c in risk["categories"]} & _FACT_CATEGORIES:
        return None
    flags = set(unit.get("risk_flags") or []) - {"PRODUCT_UNRESOLVED", "NUMERIC_NOT_IN_OFFICIAL_GUIDE"}
    ctx = set(unit.get("context_flags") or [])
    aspects = set(unit.get("aspects") or [])
    ctype = unit.get("claim_type")
    if _roles(unit) == {ECHO}:
        if ctype in _ECHO_TYPES and aspects <= _ECHO_ASPECTS and flags <= {"COSMETIC_EFFICACY_UNVERIFIED"} \
                and all(f.startswith(_ECHO_CONTEXT_PREFIX) for f in ctx):
            return ECHO
        return None
    if ctype == "OTHER_INFO" and aspects == {"STATEMENT"} and not flags and not ctx \
            and "CONDITIONAL_EXPECTATION" not in _roles(unit):
        return GENERAL
    return None


def scope_basis(unit: dict, risk: dict) -> list[str]:
    """Why the scope is not settled: PRODUCT_FAMILY_ONLY / PRODUCT_UNIDENTIFIED / CONDITION_UNRESOLVED."""
    codes = {c["code"] for c in risk["categories"] if c["level"] == risk_module.LEVEL_HOLD_ONLY}
    out = []
    if "PRODUCT_UNRESOLVED" in codes:
        fams = set(listing_families(unit)) - {UNKNOWN_FAMILY}
        out.append("PRODUCT_FAMILY_ONLY" if fams and UNKNOWN_FAMILY not in listing_families(unit) else "PRODUCT_UNIDENTIFIED")
    if "CONDITION_UNRESOLVED" in codes or unit.get("condition_status") in risk_module.CONDITION_UNRESOLVED_STATES:
        out.append("CONDITION_UNRESOLVED")
    return out


def classify(unit: dict, reasons: list[str], locked_reason: str, non_claim_reasons: frozenset[str],
             member_differences: list[str]) -> dict:
    """Class of a held unit without an admin record. `reasons` are the triage reasons; `locked_reason` is the code the
    triage uses for a HOLD_ONLY / AUTO_BLOCK aspect; a NON_CLAIM candidate has no reason outside `non_claim_reasons`
    (an owner decision, conflict or claim-level decision keeps it with the knowledge) and no member riskier than the
    unit."""
    risk = risk_module.assess(unit)
    aspects = set(unit.get("aspects") or [])
    families = listing_families(unit)
    detail = {"listing_families": families,
              "family_level_type": unit.get("claim_type") in FAMILY_LEVEL_TYPES,
              "families_mixed": len(set(families) - {UNKNOWN_FAMILY}) > 1}
    # an AUTO_BLOCK category held only on an N0 flag (no corroborating rule) is still a risk topic, never a scope gap
    risky = [c for c in risk["categories"] if c["code"] in _AUTO_BLOCK_CODES and set(c["aspects"]) & aspects]
    if risky:
        out = {"class": RISK, "risk_codes": sorted({c["code"] for c in risky})}
        if all(c.get("n0_only_uncorroborated") for c in risky):
            out["risk_uncorroborated"] = True
        return out | detail
    if locked_reason not in reasons:
        return {"class": JUDGEMENT} | detail
    eligible = set(reasons) <= non_claim_reasons and "MEMBER_RISK" not in member_differences
    basis = non_claim_basis(unit, risk) if eligible else None
    if basis:
        return {"class": NON_CLAIM, "non_claim_basis": basis} | detail
    return scope_class(unit, risk, detail)


def scope_class(unit: dict, risk: dict | None = None, detail: dict | None = None, rejected: str | None = None) -> dict:
    risk = risk or risk_module.assess(unit)
    if detail is None:
        families = listing_families(unit)
        detail = {"listing_families": families, "family_level_type": unit.get("claim_type") in FAMILY_LEVEL_TYPES,
                  "families_mixed": len(set(families) - {UNKNOWN_FAMILY}) > 1}
    out = {"class": SCOPE, "scope_basis": scope_basis(unit, risk)} | detail
    if rejected:
        out["non_claim_rejected"] = rejected
    return out


def confirm_non_claim(unit: dict, cls: dict, excerpts: dict[str, dict], member_ref) -> dict:
    """A NON_CLAIM class stands only when the wording check passes; otherwise the unit stays with the knowledge."""
    if cls["class"] != NON_CLAIM:
        return cls
    rejected = wording_check(unit, excerpts, member_ref)
    if rejected is None:
        return cls
    keep = {k: cls[k] for k in ("listing_families", "family_level_type", "families_mixed")}
    return scope_class(unit, detail=keep, rejected=rejected)
