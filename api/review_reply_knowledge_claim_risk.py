"""Phase 2B claim risk assessment.

N0 risk flags are detection input only. Each category combines them with the existing safety rules that the registry
builder ran on the claim text (stop guidance, efficacy/comparison expressions, unofficial-claim guards, B' D06/D07/D12
context detectors), the claim type, and the unit's product/condition scope. A category applies to specific aspects, so
an unapproved color result never blocks the ratio of the same sentence (and never turns into a ratio approval).

"Not detected" is not "safe": a unit without categories is shown as such and still goes through evidence checks.
Absence from the official guide is never a risk category (NUMERIC_NOT_IN_OFFICIAL_GUIDE is informational).
"""
from __future__ import annotations

LEVEL_AUTO_BLOCK = "AUTO_BLOCK"                     # 고위험 자동 차단: no approval of the affected aspects
LEVEL_OWNER_OR_OFFICIAL = "OWNER_OR_OFFICIAL_REQUIRED"  # 관리자 단독(EXPERT_PRACTICE) 승인 불가
LEVEL_HOLD_ONLY = "HOLD_ONLY"                       # 미확정: HOLD/EXCLUDED only
LEVEL_ADMIN_REVIEW = "ADMIN_REVIEW"                 # 관리자 검토 필요: explicit acknowledgement required
LEVEL_INFO = "INFO"
LEVEL_NOT_DETECTED = "NOT_DETECTED"
LEVEL_ORDER = (LEVEL_AUTO_BLOCK, LEVEL_HOLD_ONLY, LEVEL_OWNER_OR_OFFICIAL, LEVEL_ADMIN_REVIEW, LEVEL_INFO, LEVEL_NOT_DETECTED)

ALL_ASPECTS = "*"
UNCERTAIN_PRODUCTS = frozenset({"UNKNOWN", "FAM_HENNA_POWDER"})
# Claim types whose meaning does not depend on a usage condition / on which product was bought. Every other type
# (usage numbers, procedure, color, caution, efficacy, unclassified OTHER_INFO) needs its condition stated or confirmed.
CONDITION_NOT_REQUIRED_TYPES = frozenset({"ORDER_SHIPPING", "EXCHANGE_RETURN", "CUSTOMER_GUIDANCE", "PURCHASE_GUIDE",
                                          "PRODUCT_DESCRIPTION", "INGREDIENT", "CERTIFICATION_CLAIM", "STORAGE"})
PRODUCT_NOT_REQUIRED_TYPES = frozenset({"ORDER_SHIPPING", "EXCHANGE_RETURN", "CUSTOMER_GUIDANCE"})
CONDITION_UNRESOLVED_STATES = frozenset({"CONTEXT_AMBIGUOUS", "INCONSISTENT"})
# Claim types whose meaning does not depend on a usage condition / on which product was bought. Every other type
# (usage numbers, procedure, color, caution, efficacy, unclassified OTHER_INFO) needs its condition stated or confirmed.
CONDITION_NOT_REQUIRED_TYPES = frozenset({"ORDER_SHIPPING", "EXCHANGE_RETURN", "CUSTOMER_GUIDANCE", "PURCHASE_GUIDE",
                                          "PRODUCT_DESCRIPTION", "INGREDIENT", "CERTIFICATION_CLAIM", "STORAGE"})
PRODUCT_NOT_REQUIRED_TYPES = frozenset({"ORDER_SHIPPING", "EXCHANGE_RETURN", "CUSTOMER_GUIDANCE"})
CONDITION_UNRESOLVED_STATES = frozenset({"CONTEXT_AMBIGUOUS", "INCONSISTENT"})

# code: (level, aspects affected, N0 flags, context flags (exact or prefix*), claim types, existing rule reference)
CATEGORIES: dict[str, dict] = {
    "STOP_GUIDANCE_NARROWED": {
        "level": LEVEL_AUTO_BLOCK, "aspects": ALL_ASPECTS,
        "n0": ("HR01_STOP_CONDITION_NARROWED",),
        "ctx": ("STOP_GUIDANCE_NARROWED_STOP_CONDITION", "STOP_GUIDANCE_CONTINUE_DESPITE_SYMPTOM"),
        "types": (), "rule": "review_reply_safety_conditions.assess_stop_guidance (BLOCKING_VERDICTS)",
    },
    # Owner 2026-12-09 (docs/sujata-ai-knowledge/OWNER_DECISION_COLOR_MIXING_20261209.md): red and brown henna are mixed
    # to the color each customer wants; guide ratios / red-then-brown are sample colors and other ratios (3:7) are not
    # wrong. A ratio or color-goal statement of a red/brown mix is therefore read as a whole sentence by the admin
    # (SAMPLE_MIX_COLOR, ADMIN_REVIEW) instead of being auto-blocked. Brown alone (D07) stays undecided and blocked.
    "UNAPPROVED_COLOR_RESULT": {
        "level": LEVEL_AUTO_BLOCK, "aspects": ("RESULT_COLOR",),
        "n0": ("D07_BROWN_ALONE_COLOR_UNAPPROVED",),
        "ctx": ("D07_*", "UNOFFICIAL_COLOR_OUTCOME"),
        "types": (), "rule": "B' D07 detectors + REGISTRATION_HOLDS not_approved + UNOFFICIAL_CLAIM_GUARDS",
    },
    "SAMPLE_MIX_COLOR": {
        "level": LEVEL_ADMIN_REVIEW, "aspects": ("RESULT_COLOR", "RATIO", "INTERVAL", "DURATION", "PROCEDURE"),
        "n0": ("D06_RATIO_3_7_UNAPPROVED",),
        "ctx": ("D06_*", "D12_EXCEPTION_COLOR"),
        "types": (), "rule": "Owner 2026-12-09: mixing ratios and colors are samples; the admin reads the whole sentence "
                             "(individual difference, wanted color) before approving",
    },
    "EFFICACY": {
        "level": LEVEL_OWNER_OR_OFFICIAL, "aspects": ALL_ASPECTS,
        "n0": ("COSMETIC_EFFICACY_UNVERIFIED", "MEDICAL_OR_EFFICACY_UNVERIFIED"),
        "ctx": ("EFFICACY_EXPRESSION", "EFFICACY_CONCEPT_*"),
        "types": ("EFFICACY_CLAIM",), "rule": "generation _EFFICACY_RE/_HAIR_EFFICACY_REPLY_RE + unit_facts EFFICACY_CONCEPTS",
    },
    "SAFETY_ASSURANCE": {
        "level": LEVEL_OWNER_OR_OFFICIAL, "aspects": ALL_ASPECTS,
        "n0": ("SAFETY_ASSURANCE_UNVERIFIED",),
        "ctx": ("SAFETY_OR_SUPERIORITY_ASSURANCE_EXPRESSION",),
        "types": (), "rule": "generation _COMPARISON_CLAIM_RE",
    },
    "BODY_SYMPTOM_SENSITIVE": {
        "level": LEVEL_OWNER_OR_OFFICIAL, "aspects": ALL_ASPECTS,
        "n0": ("HR01_REFERRAL_ONLY_NARROWED", "STOP_REQUIRES_SELF_JUDGMENT"),
        "ctx": ("STOP_GUIDANCE_SELF_JUDGMENT",),
        "types": ("SAFETY_CAUTION",), "rule": "HR01 / assess_stop_guidance FINDING_SELF_JUDGMENT",
    },
    "AD_LABELING_EXPRESSION": {
        "level": LEVEL_OWNER_OR_OFFICIAL, "aspects": ALL_ASPECTS,
        "n0": ("CERTIFICATION_OR_PURITY_UNVERIFIED", "INGREDIENT_ATTRIBUTION_UNVERIFIED"),
        "ctx": (), "types": ("CERTIFICATION_CLAIM",), "rule": "N0 certification/ingredient attribution",
    },
    "PRODUCT_UNRESOLVED": {
        "level": LEVEL_HOLD_ONLY, "aspects": ALL_ASPECTS,
        "n0": ("PRODUCT_UNRESOLVED",), "ctx": (), "types": (),
        "rule": "contract v1.2 §2.3: no specific product (N0 PRODUCT_UNRESOLVED, multi-product listing, family mention). "
                "Not applied to claim types that are not product specific (PRODUCT_NOT_REQUIRED_TYPES)",
    },
    "CONDITION_UNRESOLVED": {
        "level": LEVEL_HOLD_ONLY, "aspects": ALL_ASPECTS, "n0": (), "ctx": (), "types": (),
        "rule": "contract v1.2 §5.2: a condition exists in the surrounding source but cannot be attached "
                "(CONTEXT_AMBIGUOUS) or the members of the unit disagree (INCONSISTENT)",
    },
    "CONDITION_NOT_STATED": {
        "level": LEVEL_ADMIN_REVIEW, "aspects": ALL_ASPECTS, "n0": (), "ctx": (), "types": (),
        "rule": "no condition in the claim, its admin decomposition or the previous claim; the approval scope is the "
                "statement as made (no condition), confirmed by the admin. Never widened to other conditions",
    },
    "CONDITION_RESTORED": {
        "level": LEVEL_ADMIN_REVIEW, "aspects": ALL_ASPECTS, "n0": (), "ctx": (), "types": (),
        "rule": "condition restored from an existing source (admin decomposition, or the previous N0 claim when N0 "
                "resolved the product from that sentence); the admin confirms the restored condition",
    },
    "OFFICIAL_CONFLICT_CANDIDATE": {
        "level": LEVEL_ADMIN_REVIEW, "aspects": ALL_ASPECTS,
        "n0": ("OFFICIAL_GUIDE_CONFLICT_CANDIDATE",), "ctx": (), "types": (),
        "rule": "N0 detection input (candidate only). An actual value conflict with an active official entry is "
                "blocked by official_value_conflicts() (CLAIM_APPROVAL_CONFLICTS_OFFICIAL)",
    },
    "CONDITION_INHERITED": {
        "level": LEVEL_ADMIN_REVIEW, "aspects": ALL_ASPECTS, "n0": (), "ctx": ("CONDITION_INHERITED",), "types": (),
        "rule": "N0 condition_inherited_from_split: the condition came from a neighbouring sentence",
    },
    "SEQUENCE_INTERVAL": {
        "level": LEVEL_ADMIN_REVIEW, "aspects": ("INTERVAL", "DURATION", "PROCEDURE"),
        "n0": ("D12_SEQUENTIAL_INTERVAL_UNAPPROVED",),
        "ctx": ("D12_EXCEPTION_OTHER_INTERVAL", "D12_EXCEPTION_PREFERENCE", "D12_EXCEPTION_REVERSE_ORDER",
                "UNOFFICIAL_SEQUENCE_INTERVAL"),
        "types": (), "rule": "B' D12 exceptions + UNOFFICIAL_SEQUENCE_INTERVAL (K1 D12 scope check applies)",
    },
    "CONTEXT_DEPENDENT": {
        "level": LEVEL_ADMIN_REVIEW, "aspects": ALL_ASPECTS,
        "n0": ("CONTEXT_DEPENDENT", "TIME_SENSITIVE_OPERATION"),
        "ctx": ("D12_EXCEPTION_CTX_COLOR_CONDITION_HEAD", "D06_COLOR_GOAL_HEAD", "SCOPE_RESULT_COLOR_CONDITION"),
        "types": (), "rule": "N0 context flags + B' color-goal head",
    },
    "N0_RISK_DIAGNOSTIC": {
        "level": LEVEL_ADMIN_REVIEW, "aspects": ALL_ASPECTS, "n0": (), "ctx": (), "types": (),
        "rule": "N0 left the claim ungrouped (EXCLUDED/RISK_DIAGNOSTIC); detection result, not a final decision",
    },
    "NUMERIC_NOT_IN_GUIDE": {
        "level": LEVEL_INFO, "aspects": (), "n0": ("NUMERIC_NOT_IN_OFFICIAL_GUIDE",), "ctx": (), "types": (),
        "rule": "informational only: absence from the guide is not a risk",
    },
}

# Aspect relevance of N0 flags that were attached to a coarser N0 claim: only the matching aspect is affected.
_N0_ASPECT_SCOPE = {
    "D06_RATIO_3_7_UNAPPROVED": ("RESULT_COLOR", "RATIO"),
    "D07_BROWN_ALONE_COLOR_UNAPPROVED": ("RESULT_COLOR",),
    "D12_SEQUENTIAL_INTERVAL_UNAPPROVED": ("INTERVAL",),
}


def _match(pattern: str, flag: str) -> bool:
    return flag.startswith(pattern[:-1]) if pattern.endswith("*") else flag == pattern


def assess(unit: dict, *, member: dict | None = None) -> dict:
    """Risk categories for a unit (or one member claim of it). Pure function of registry values."""
    n0 = set(unit.get("risk_flags") or [])
    if member is None:
        ctx = set(unit.get("context_flags") or [])
        inherited = any(m.get("condition_inherited") for m in unit.get("members") or [])
        condition = unit.get("condition_status")
    else:
        ctx = set(member.get("context_flags") or [])
        inherited = bool(member.get("condition_inherited"))
        condition = (member.get("condition") or {}).get("status")
    ctx |= {"SCOPE_" + q for q in ((member if member is not None else unit).get("scope_qualifiers") or [])}
    ctype = unit.get("claim_type")
    if inherited:
        ctx.add("CONDITION_INHERITED")
    aspects = list(unit.get("aspects") or [])
    out = []
    for code, cat in CATEGORIES.items():
        level = cat["level"]
        signals = []
        for f in sorted(n0):
            if f in cat["n0"]:
                scope = _N0_ASPECT_SCOPE.get(f)
                if scope and not set(scope) & set(aspects):
                    continue
                signals.append({"source": "N0_FLAG", "code": f})
        for f in sorted(ctx):
            if any(_match(p, f) for p in cat["ctx"]):
                signals.append({"source": "EXISTING_RULE", "code": f})
        if unit.get("claim_type") in cat["types"]:
            signals.append({"source": "CLAIM_TYPE", "code": unit["claim_type"]})
        if code == "PRODUCT_UNRESOLVED":
            if ctype in PRODUCT_NOT_REQUIRED_TYPES:
                signals = []
            else:
                unresolved = sorted(set(unit.get("products") or ["UNKNOWN"]) & UNCERTAIN_PRODUCTS)
                if unresolved:
                    scope = (unit.get("product_scope") or {}).get("status") or "UNRESOLVED"
                    signals.append({"source": "UNIT_SCOPE", "code": f"PRODUCT_{scope}:" + ",".join(unresolved)})
        if code == "CONDITION_UNRESOLVED" and condition in CONDITION_UNRESOLVED_STATES:
            signals.append({"source": "UNIT_SCOPE", "code": f"CONDITION_{condition}"})
        if code == "CONDITION_NOT_STATED" and condition == "NOT_STATED" and ctype not in CONDITION_NOT_REQUIRED_TYPES:
            signals.append({"source": "UNIT_SCOPE", "code": "CONDITION_NOT_STATED"})
        if code == "CONDITION_RESTORED" and condition == "RESTORED":
            signals.append({"source": "UNIT_SCOPE", "code": "CONDITION_RESTORED"})
        if level == LEVEL_AUTO_BLOCK and signals and all(s["source"] == "N0_FLAG" for s in signals):
            # N0 flag without a matching existing safety rule: the affected scope is held, not lowered to a warning
            level = LEVEL_HOLD_ONLY
        if code == "N0_RISK_DIAGNOSTIC" and str(unit.get("n0_group_kind")) in ("ADMIN_SUBCLAIM", "DECOMP_ONLY"):
            signals.append({"source": "N0_GROUPING", "code": str(unit.get("n0_group_permission") or "N0_UNLINKED")})
        if not signals:
            continue
        affected = aspects if cat["aspects"] == ALL_ASPECTS else [a for a in aspects if a in cat["aspects"]]
        if level != LEVEL_INFO and not affected:
            continue
        entry = {"code": code, "level": level, "aspects": affected, "signals": signals, "rule": cat["rule"]}
        if level != cat["level"]:
            entry["n0_only_uncorroborated"] = True
        out.append(entry)
    levels = [c["level"] for c in out if c["level"] != LEVEL_INFO]
    overall = next((lv for lv in LEVEL_ORDER if lv in levels), LEVEL_NOT_DETECTED)
    return {
        "overall": overall,
        "categories": out,
        "high_risk": any(c["level"] in (LEVEL_AUTO_BLOCK, LEVEL_OWNER_OR_OFFICIAL) for c in out),
        "not_detected_is_not_safe": overall == LEVEL_NOT_DETECTED,
    }


def blocked_aspects(risk: dict, level: str) -> set[str]:
    return {a for c in risk["categories"] if c["level"] == level for a in c["aspects"]}


# What the admin confirms for each ADMIN_REVIEW code. CONDITION_NOT_STATED is not proof that no condition exists: the
# admin confirms the source context, products, usage step, that the claim truly has no condition, the evidence and
# conflicts/safety limits. Any item left unconfirmed blocks approval.
REVIEW_CHECKLISTS: dict[str, tuple[str, ...]] = {
    "CONDITION_NOT_STATED": ("source_context", "products", "usage_step", "condition_absent", "evidence_basis", "conflict_safety"),
    "CONDITION_RESTORED": ("source_context", "restored_condition", "products", "evidence_basis"),
    "CONDITION_INHERITED": ("source_context", "restored_condition", "products", "evidence_basis"),
    "CONTEXT_DEPENDENT": ("source_context", "context_excluded", "products"),
    "SEQUENCE_INTERVAL": ("source_context", "sequence_order", "interval_value", "evidence_basis"),
    "OFFICIAL_CONFLICT_CANDIDATE": ("official_compared", "condition_difference", "conflict_safety"),
    "N0_RISK_DIAGNOSTIC": ("source_context", "risk_signal_reviewed", "conflict_safety"),
    "SAMPLE_MIX_COLOR": ("source_context", "products", "conflict_safety"),
}
DEFAULT_CHECKLIST: tuple[str, ...] = ("source_context", "conflict_safety")


def review_required_codes(risk: dict) -> list[str]:
    return sorted(c["code"] for c in risk["categories"] if c["level"] == LEVEL_ADMIN_REVIEW)


# ## Archived (Owner 2026-12-09 superseded): UNAPPROVED_COLOR_RESULT before the sample-color decision
# "UNAPPROVED_COLOR_RESULT": {"level": LEVEL_AUTO_BLOCK, "aspects": ("RESULT_COLOR",),
#     "n0": ("D06_RATIO_3_7_UNAPPROVED", "D07_BROWN_ALONE_COLOR_UNAPPROVED"),
#     "ctx": ("D06_*", "D07_*", "UNOFFICIAL_COLOR_OUTCOME", "D12_EXCEPTION_COLOR"), ...}
# _N0_ASPECT_SCOPE["D06_RATIO_3_7_UNAPPROVED"] = ("RESULT_COLOR",)
