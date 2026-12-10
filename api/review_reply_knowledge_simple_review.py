"""Simple review (관리자 간편 검토 V1): read-only triage of approval units.

Each unit is sorted into one of three review kinds by running the existing claim-approval validation as a dry run on
a recommended full-scope approval:

- REUSE_EXISTING: every aspect is covered by a usable official guide entry (K2) or a registered owner decision (K1)
  that the existing evidence checks accept for these products, condition and wording. No practice evidence needed.
- PRACTICE_REVIEW: the remaining aspects rest on company practice (EXPERT_PRACTICE) and the existing checks accept it.
- DETAILED_REVIEW: anything the simple flow cannot express (partial scope, revised wording, unresolved condition,
  owner-decision hold, conflict candidate, high-risk aspect, untraceable bundle, member claims that differ from each
  other (condition, products, result, speaker role, trace, member risk), a claim-level decision that one bulk record
  would contradict, a duration or result color without an official / owner source) or any check that fails.

REUSE links an official entry only on an exact match (unconditional unit and entry, same application mode, every
extracted value written in the entry); everything else is left to the admin in the detailed form.

The evidence link and the conflict check run independently and both results are returned (`linked_evidence`,
`conflict`). A linked entry does not skip the conflict check: a substantive or unverifiable conflict
(review_reply_knowledge_conflict_check) holds the unit whatever the link covers; a candidate whose every peer is shown
not to conflict is released. A result color written in a member sentence but not extracted as an aspect is held
apart from the linked aspects (UNEXTRACTED_RESULT_COLOR).

Never writes and never records a confirmation. The dry run assumes the human checklists are ticked only to reach the
remaining machine checks; the response lists those checklists as still required. Saving goes through the unchanged
POST /claim-approvals with the admin's own ticks.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Body, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

import re

import review_reply_knowledge_board_class as board_class
import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_claim_risk as risk_module
import review_reply_knowledge_conflict_check as conflict_check

REUSE = "REUSE_EXISTING"
PRACTICE = "PRACTICE_REVIEW"
DETAILED = "DETAILED_REVIEW"
TRIAGES = (REUSE, PRACTICE, DETAILED)

# DETAILED_REVIEW reasons found before any dry run (structural: the one-click scope cannot express them)
R_BUNDLE_UNTRACEABLE = "BUNDLE_UNTRACEABLE"
R_CONDITION_UNRESOLVED = "CONDITION_UNRESOLVED"
R_OWNER_DECISION_HOLD = "OWNER_DECISION_HOLD"
R_CONFLICT_CANDIDATE = "CONFLICT_CANDIDATE"
R_LOCKED_ASPECT = "LOCKED_ASPECT"
R_COLOR_CONDITION = "COLOR_CONDITION_NEEDS_REVISION"
R_CHECK_FAILED = "CHECK_FAILED"
R_UNAPPROVED_DURATION_COLOR = "UNAPPROVED_DURATION_OR_COLOR"
R_BUNDLE_MIXED = "BUNDLE_MEMBERS_DIFFER"
R_CLAIM_DECISION_DIFFERS = "CLAIM_DECISION_DIFFERS"
R_CONFLICT_SUBSTANTIVE = "CONFLICT_SUBSTANTIVE"
R_UNEXTRACTED_COLOR = "UNEXTRACTED_RESULT_COLOR"
# a dye result color stated in a sentence ("진한 갈색으로 염색이 잘 되실") is a separate claim from a linked duration
_COLOR_WORDS = (r"(?:진한|짙은|연한|밝은|어두운|자연스러운|선명한)?\s*(?:흑갈색|적갈색|갈색|브라운\s*빛|브라운\s*색|붉은\s*빛|붉은\s*색|"
                r"빨간\s*색|주황\s*빛|주황\s*색|오렌지\s*빛|오렌지\s*색|와인\s*빛|와인\s*색|검은\s*색|검정\s*색|흑색|흑발|구릿빛|밤색|미색)")
COLOR_RESULT_TEXT = re.compile(_COLOR_WORDS + r"\s*(?:으로|로|빛으로|색으로)?\s*(?:염색|발색|물들|나오|나와|나옵|표현|커버|덮|변하|바뀌)")
# a duration or a result color resting on company practice alone is never approved from the simple screen
PRACTICE_LOCKED_ASPECTS = ("DURATION", "RESULT_COLOR")

# Confirmation groups (D1). One tick fills several stored fields only when the shown sentence states every one of
# their meanings: the same checklist item under several risk codes (identical wording), or a combined sentence that
# contains both original statements. EXPERT "safety" (no effect on safety) is not implied by "no conflict with the
# safety guidance" and always stays a separate tick. "basis" joins "evidence_basis" only when the practice evidence
# is the only evidence, so "the selected evidence" and "the practice evidence" are the same thing.
MERGE_SINGLE = "SINGLE"
MERGE_IDENTICAL = "IDENTICAL_ITEM"
MERGE_COMBINED = "COMBINED_SENTENCE"
COMBINED_WITH_EXPERT = {"evidence_basis": "basis", "conflict_safety": "conflict"}
COMBINED_REQUIRES_PRACTICE_ONLY = ("evidence_basis",)

# the suggested hold reason when the admin holds a DETAILED unit from the simple screen (still the admin's choice)
SUGGESTED_HOLD = {
    R_CONDITION_UNRESOLVED: "CONDITION_UNRESOLVED",
    R_OWNER_DECISION_HOLD: "POLICY_NOT_REGISTERED",
    R_CONFLICT_CANDIDATE: "EVIDENCE_CONFLICTED",
    R_CONFLICT_SUBSTANTIVE: "EVIDENCE_CONFLICTED",
    R_UNEXTRACTED_COLOR: "RISK_REVIEW_PENDING",
    R_LOCKED_ASPECT: "RISK_REVIEW_PENDING",
    R_COLOR_CONDITION: "RISK_REVIEW_PENDING",
    R_BUNDLE_UNTRACEABLE: "EVIDENCE_MISSING",
    R_UNAPPROVED_DURATION_COLOR: "OWNER_DECISION_REQUIRED",
    R_BUNDLE_MIXED: "RISK_REVIEW_PENDING",
    R_CLAIM_DECISION_DIFFERS: "RISK_REVIEW_PENDING",
}
CHECK_FAILED_HOLD = {
    "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER": "OWNER_DECISION_REQUIRED",
    "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OWNER_DECISION": "OWNER_DECISION_REQUIRED",
    "CLAIM_APPROVAL_IN_UNRESOLVED_POLICY_SCOPE": "POLICY_NOT_REGISTERED",
    "CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE": "OWNER_DECISION_REQUIRED",
    "OWNER_DECISION_NOT_CURRENT": "POLICY_NOT_REGISTERED",
    "EXPERT_PRACTICE_AUTHOR_UNVERIFIED": "EVIDENCE_MISSING",
    "EXPERT_TRACE_INCOMPLETE": "EVIDENCE_MISSING",
    "CLAIM_APPROVAL_CONFLICTS_OFFICIAL": "EVIDENCE_CONFLICTED",
    "CLAIM_APPROVAL_CONFLICTING_VARIANT": "EVIDENCE_CONFLICTED",
    "EVIDENCE_CONFLICTED": "EVIDENCE_CONFLICTED",
    "EVIDENCE_ENV_MISMATCH": "EVIDENCE_ENV_MISMATCH",
}


def _scope_flags(unit: dict) -> list[str]:
    return list(unit.get("context_flags") or [])


def _locked_aspects(risk: dict) -> set[str]:
    return risk_module.blocked_aspects(risk, risk_module.LEVEL_AUTO_BLOCK) | risk_module.blocked_aspects(risk, risk_module.LEVEL_HOLD_ONLY)


def _structural_reasons(ctx: ca.Context, unit: dict, risk: dict) -> list[str]:
    reasons = []
    if not unit.get("group_trace_complete") or unit.get("admin_relation_flags"):
        reasons.append(R_BUNDLE_UNTRACEABLE)
    if unit.get("condition_status") in risk_module.CONDITION_UNRESOLVED_STATES:
        reasons.append(R_CONDITION_UNRESOLVED)
    if any(ctx.question_state(q)["status"] == "REGISTRATION_HOLD" for q in unit.get("policy_links") or []):
        reasons.append(R_OWNER_DECISION_HOLD)
    if _locked_aspects(risk) & set(unit["aspects"]):
        reasons.append(R_LOCKED_ASPECT)
    if ca.QUALIFIER_COLOR_CONDITION in (unit.get("scope_qualifiers") or []) and "RESULT_COLOR" not in unit["aspects"]:
        reasons.append(R_COLOR_CONDITION)
    return reasons


def member_differences(unit: dict, admin_claims: dict[str, dict], unit_risk: dict | None = None) -> list[str]:
    """Ways the member claims of a unit differ from each other or from the unit (one bulk record must not cover them).
    MEMBER_RISK: a member is riskier than the unit itself (a high-risk unit is already reported by its own reason)."""
    ms = unit["members"]
    unit_risk = unit_risk or risk_module.assess(unit)
    unit_locked = _locked_aspects(unit_risk)
    out = []
    if len({(m.get("condition") or {}).get("status") for m in ms}) > 1:
        out.append("CONDITION")
    products = {tuple(sorted(p)) for m in ms for k in m.get("claim_keys") or [] if (p := (admin_claims.get(k) or {}).get("products"))}
    if len(products) > 1:
        out.append("PRODUCTS")
    if len(set(unit.get("result_colors") or [])) > 1:
        out.append("RESULT")
    # an unspecified role is decided by the admin for the whole record (limited approval); two stated roles conflict
    if len({m.get("assertion_role") for m in ms if m.get("assertion_role") not in (None, "", ca.UNSPECIFIED)}) > 1:
        out.append("ASSERTION_ROLE")
    if any(not m.get("answer_sha256") for m in ms):
        out.append("TRACE")
    for m in ms:
        mr = risk_module.assess(unit, member=m)
        if (mr["high_risk"] and not unit_risk["high_risk"]) or (_locked_aspects(mr) - unit_locked) & set(unit["aspects"]):
            out.append("MEMBER_RISK")
            break
    return out


def claim_level_records(records: list[dict], unit_key: str) -> list[dict]:
    return [r for r in ca.latest_by_scope(ca.unit_records(records, unit_key)).values() if r["target_kind"] == ca.TARGET_CLAIM]


def _same_as_bulk(rec: dict, unit: dict) -> bool:
    """A claim-level decision a full-unit approval would not contradict: approved, same aspects, original wording."""
    return (rec["decision"] in (ca.APPROVED, ca.APPROVED_WITH_LIMIT) and sorted(rec["approved_aspects"]) == sorted(unit["aspects"])
            and not rec["held_aspects"] and not rec["excluded_aspects"] and not rec.get("approved_statement"))


def bundle_preview(unit: dict, claim_records: list[dict], differences: list[str]) -> dict:
    """What one bulk decision on the unit records: every member claim, with the claim-level decisions it sits beside."""
    same = sum(1 for r in claim_records if _same_as_bulk(r, unit))
    held = sum(1 for r in claim_records if r["decision"] in (ca.HOLD, ca.EXCLUDED))
    return {"claims_in_record": len(unit["members"]), "source_replies": len({m["knowledge_id"] for m in unit["members"]}),
            "distinct_source_count": unit.get("distinct_source_count"), "products": list(unit["products"]),
            "condition_key": unit["condition_key"], "condition_status": unit.get("condition_status"),
            "aspects": list(unit["aspects"]), "claim_level_decided": len(claim_records), "claim_level_same": same,
            "claim_level_held_or_excluded": held, "claim_level_other": len(claim_records) - same - held,
            "member_differences": differences}


def confirmation_groups(confirmations: dict, evidence: list[dict]) -> list[dict]:
    """Ticks shown to the admin; each stored field belongs to exactly one group (see MERGE_* above)."""
    practice_only = bool(evidence) and all(e["type"] == ca.EV_EXPERT for e in evidence)
    by_item: dict[str, dict] = {}
    groups: list[dict] = []
    for code in sorted(confirmations["risk_review"]):
        for item in confirmations["risk_review"][code]:
            g = by_item.get(item)
            if g is None:
                g = by_item[item] = {"id": f"risk:{item}", "item": item, "merge": MERGE_SINGLE, "covers": []}
                groups.append(g)
            g["covers"].append({"kind": "risk", "code": code, "item": item})
    for g in groups:
        if len(g["covers"]) > 1:
            g["merge"] = MERGE_IDENTICAL
    expert_only = []
    for k in confirmations["expert_review"]:
        target = next((i for i, e in COMBINED_WITH_EXPERT.items() if e == k), None)
        g = by_item.get(target) if target else None
        if g is not None and (target not in COMBINED_REQUIRES_PRACTICE_ONLY or practice_only):
            g.update({"id": f"combined:{target}", "merge": MERGE_COMBINED})
            g["covers"].append({"kind": "expert", "item": k})
        else:
            expert_only.append({"id": f"expert:{k}", "item": k, "merge": MERGE_SINGLE, "covers": [{"kind": "expert", "item": k}]})
    return groups + expert_only


def expression_choice(unit: dict) -> dict:
    """Detected wording, or the defaults of the detailed form when undetected. An undetected wording is the admin's
    choice and makes the approval a limited one (contract §2.2)."""
    modality = unit.get("detected_modality") or ca.UNSPECIFIED
    role = unit.get("detected_assertion_role") or ca.UNSPECIFIED
    return {"modality": modality if modality != ca.UNSPECIFIED else "OPTION",
            "assertion_role": role if role != ca.UNSPECIFIED else "COMPANY_GUIDANCE",
            "modality_detected": modality != ca.UNSPECIFIED, "role_detected": role != ca.UNSPECIFIED}


UNCONDITIONAL_KEYS = ("NONE", "NONE_STATED")
UNSTATED_MODES = ("", "unspecified", "unknown")


def _condition_matches(ctx: ca.Context, unit: dict, candidate: dict) -> bool:
    """No mapping between unit condition keys and guide condition texts exists, so only the unconditional case is
    matched automatically: an unconditional unit and an entry without a required condition, same application mode.
    A non-required entry condition (e.g. the desired color of a recipe) describes the recommendation, not a
    precondition."""
    _source, entry = ctx.entry(candidate["source_id"], candidate["entry_key"])
    if entry is None or unit.get("condition_key") not in UNCONDITIONAL_KEYS:
        return False
    if entry.get("condition_required") or entry.get("condition_patterns"):
        return False
    modes = {str(m).lower() for m in entry.get("application_modes") or []}
    mode = str(unit.get("mode") or "").lower()
    if not modes or mode in modes:
        return True
    # a mixing ratio is a mixed application by definition, unless the reply states another mode
    return entry.get("kind") == "ratio" and modes == {"mixed"} and mode in UNSTATED_MODES


def _value_matched_aspects(ctx: ca.Context, unit: dict, candidate: dict) -> list[str]:
    """Aspects an official entry states exactly: same (unconditional) condition and value aspects whose extracted unit
    values are all written in the entry. Anything else is never linked here; the admin can still link the entry in the
    detailed form."""
    if not _condition_matches(ctx, unit, candidate):
        return []
    stated = set(candidate.get("unit_values_stated") or [])
    out = []
    for a in candidate["aspects"]:
        if a not in unit["aspects"] or a not in ca.VALUE_ASPECTS:
            continue
        values = [v for v in unit.get("values") or [] if ca.value_aspect(unit, v) == a]
        if values and all(v in stated for v in values):
            out.append(a)
    return out


def _accepted_evidence(ctx: ca.Context, unit: dict, risk: dict, expression: dict) -> list[dict]:
    """Official / owner evidence items that match the unit exactly and that the existing per-item checks accept."""
    products = list(unit["products"])
    flags = _scope_flags(unit)
    out = []
    candidates = [{"type": ca.EV_OFFICIAL, "source_id": c["source_id"], "entry_key": c["entry_key"],
                   "aspects": _value_matched_aspects(ctx, unit, c)}
                  for c in ca.evidence_candidates(ctx, unit) if c["usability"] == ca.USABLE]
    for qid in unit.get("policy_links") or []:
        st = ctx.question_state(qid)
        if st["status"] == "REGISTERED" and st.get("decision_id"):
            aspects = sorted(ctx.question_aspects(qid) & set(unit["aspects"]))
            if aspects:
                candidates.append({"type": ca.EV_OWNER, "question_id": qid, "decision_id": st["decision_id"], "aspects": aspects})
    for item in candidates:
        if not item["aspects"]:
            continue
        try:
            ca._validate_evidence_item(ctx, unit, item, products, risk, expression, flags)
        except ca.ApprovalError:
            continue
        out.append(item)
    return out


def _supersedes(unit: dict, records: list[dict]) -> str:
    skey = ca.scope_key(unit["unit_key"], list(unit["products"]), unit["condition_key"], None)
    latest = ca.latest_by_scope(records).get(skey)
    return latest["approval_id"] if latest else ca.ROOT


def recommended_payload(ctx: ca.Context, unit: dict, records: list[dict], evidence: list[dict]) -> dict:
    """Full-scope unit approval with the detected wording and the given evidence. Human checklists are NOT included."""
    expr = expression_choice(unit)
    limited = not (expr["modality_detected"] and expr["role_detected"]) or expr["assertion_role"] == ca.ROLE_ECHO
    return {
        "approval_unit_key": unit["unit_key"], "target_kind": ca.TARGET_UNIT, "claim_ref": None,
        "decision": ca.APPROVED_WITH_LIMIT if limited else ca.APPROVED,
        "approved_aspects": list(unit["aspects"]), "held_aspects": [], "excluded_aspects": [],
        "products": list(unit["products"]), "condition_key": unit["condition_key"],
        "supersedes_record_id": _supersedes(unit, records),
        "seen": {"unit_sha256": unit["unit_sha256"], "k2_records_digest_sha256": ctx.digest["sha256"]},
        "expression_source": ca.EXPRESSION_ORIGINAL,
        "expression_scope": {"modality": expr["modality"], "assertion_role": expr["assertion_role"]},
        "evidence": evidence,
    }


def human_confirmations(risk: dict, evidence: list[dict], machine: list[str] | tuple = ()) -> dict:
    codes = risk_module.review_required_codes(risk)
    return {
        "expert_review": list(ca.EXPERT_REVIEW_ITEMS) if any(e["type"] == ca.EV_EXPERT for e in evidence) else [],
        "risk_review": {c: [i for i in risk_module.REVIEW_CHECKLISTS.get(c, risk_module.DEFAULT_CHECKLIST) if i not in machine]
                        for c in codes},
        "machine_confirmed": sorted({i for c in codes for i in risk_module.REVIEW_CHECKLISTS.get(c, risk_module.DEFAULT_CHECKLIST)}
                                    & set(machine)),
    }


def _dry_run(ctx: ca.Context, payload: dict, records: list[dict], confirmations: dict) -> tuple[bool, str | None, object]:
    trial = dict(payload)
    if confirmations["expert_review"]:
        trial["expert_review"] = {k: True for k in confirmations["expert_review"]}
    trial["risk_review"] = {c: {i: True for i in items} for c, items in confirmations["risk_review"].items()}
    try:
        ca.validate_request(ctx, trial, records=records)
    except ca.ApprovalError as exc:
        return False, exc.code, exc.detail
    return True, None, None


def triage_unit(ctx: ca.Context, unit: dict, records: list[dict], admin_claims: dict[str, dict] | None = None) -> dict:
    risk = risk_module.assess(unit)
    reasons = _structural_reasons(ctx, unit, risk)
    differences = member_differences(unit, ca.admin_claims_index() if admin_claims is None else admin_claims, risk)
    claim_records = claim_level_records(records, unit["unit_key"])
    if differences:
        reasons.append(R_BUNDLE_MIXED)
    if any(not _same_as_bulk(r, unit) for r in claim_records):
        reasons.append(R_CLAIM_DECISION_DIFFERS)
    base = {"unit_key": unit["unit_key"], "risk_overall": risk["overall"], "bundle": bundle_preview(unit, claim_records, differences)}
    if reasons:
        return base | {"triage": DETAILED, "reasons": reasons, "suggested_hold_reason": SUGGESTED_HOLD[reasons[0]],
                       "locked_codes": sorted({c["code"] for c in risk["categories"]
                                               if c["level"] in (risk_module.LEVEL_AUTO_BLOCK, risk_module.LEVEL_HOLD_ONLY)}),
                       "check": None, "payload": None, "confirmations": None, "expression": None,
                       "linked_evidence": None, "conflict": None}
    expr = expression_choice(unit)
    expression = {"modality": expr["modality"], "assertion_role": expr["assertion_role"]}
    evidence = _accepted_evidence(ctx, unit, risk, expression)
    conflict = conflict_check.assess(ctx, unit)
    base = base | {"linked_evidence": list(evidence), "conflict": conflict}
    covered = {a for e in evidence for a in e["aspects"]}
    uncovered = [a for a in unit["aspects"] if a not in covered]
    # a conflict holds the unit whatever the evidence covers; durations / colors without an official or owner source
    # are decided by a person in the detailed review
    held = []
    if conflict["status"] == conflict_check.SUBSTANTIVE:
        held.append(R_CONFLICT_SUBSTANTIVE)
    elif conflict["status"] == conflict_check.UNVERIFIED:
        held.append(R_CONFLICT_CANDIDATE)
    if set(uncovered) & set(PRACTICE_LOCKED_ASPECTS):
        held.append(R_UNAPPROVED_DURATION_COLOR)
    colored = []
    if "RESULT_COLOR" not in unit["aspects"]:
        excerpts = ca.source_excerpts(ctx.db, unit["members"])
        colored = [ref for ref, e in excerpts.items() if e.get("status") == "OK" and COLOR_RESULT_TEXT.search(e["text"])]
    if colored:
        held.append(R_UNEXTRACTED_COLOR)
        base = base | {"separate_review": {"claim": "RESULT_COLOR", "member_refs": colored}}
    if held:
        return base | {"triage": DETAILED, "reasons": held, "suggested_hold_reason": SUGGESTED_HOLD[held[0]],
                       "locked_codes": [], "check": None, "payload": None, "confirmations": None, "expression": expr}
    triage = REUSE
    if uncovered:
        evidence = evidence + [{"type": ca.EV_EXPERT, "aspects": uncovered}]
        triage = PRACTICE
    payload = recommended_payload(ctx, unit, records, evidence)
    confirmations = human_confirmations(risk, evidence, ca.machine_confirmed_items(ctx, unit, risk, ca.TARGET_UNIT, differences))
    ok, code, detail = _dry_run(ctx, payload, records, confirmations)
    if not ok:
        return base | {"triage": DETAILED, "reasons": [R_CHECK_FAILED], "suggested_hold_reason": CHECK_FAILED_HOLD.get(code, "RISK_REVIEW_PENDING"),
                       "locked_codes": [], "check": {"ok": False, "code": code, "detail": detail}, "payload": None,
                       "confirmations": None, "expression": expr}
    confirmations["expression_choice"] = not (expr["modality_detected"] and expr["role_detected"])
    confirmations["groups"] = confirmation_groups(confirmations, evidence)
    return base | {"triage": triage, "reasons": [], "suggested_hold_reason": None,
                   "check": {"ok": True, "code": None, "detail": None, "assumed_human_confirmations": True},
                   "payload": payload, "confirmations": confirmations, "expression": expr}


# Inbox admin approval (Owner 2026-12-09, "부분 승인 먼저"): the admin has seen the other replies and the guide in the
# inbox, so a peer-reply conflict no longer stops the approval. Aspects the risk rules lock (AUTO_BLOCK / HOLD_ONLY) or
# that no official / owner source covers (durations, colors) are held; the rest is approved. A partial approval states
# only the approved part in the admin's own words, because the contract refuses the original sentence for it. The
# approval contract itself is unchanged: every payload goes through the same validation and save path.
ADMIN_BLOCKING = (R_BUNDLE_UNTRACEABLE, R_CONDITION_UNRESOLVED, R_OWNER_DECISION_HOLD, R_BUNDLE_MIXED, R_CLAIM_DECISION_DIFFERS)
ADMIN_REVISION_REASON = "검토함 관리자 승인: 위험·미승인 항목은 보류하고 승인할 부분만 다시 씀"
ADMIN_NOTHING_APPROVABLE = "NOTHING_APPROVABLE"


def admin_plan(ctx: ca.Context, unit: dict, records: list[dict], admin_claims: dict[str, dict] | None = None) -> dict:
    """What an admin approval of the unit would approve and hold, or why it cannot (no write, no dry run)."""
    risk = risk_module.assess(unit)
    reasons = _structural_reasons(ctx, unit, risk)
    if member_differences(unit, ca.admin_claims_index() if admin_claims is None else admin_claims, risk):
        reasons.append(R_BUNDLE_MIXED)
    if any(not _same_as_bulk(r, unit) for r in claim_level_records(records, unit["unit_key"])):
        reasons.append(R_CLAIM_DECISION_DIFFERS)
    blocking = [r for r in reasons if r in ADMIN_BLOCKING]
    if blocking:
        return {"ok": False, "code": blocking[0], "approved_aspects": [], "held_aspects": list(unit["aspects"])}
    expr = expression_choice(unit)
    expression = {"modality": expr["modality"], "assertion_role": expr["assertion_role"]}
    evidence = _accepted_evidence(ctx, unit, risk, expression)
    covered = {a for e in evidence for a in e["aspects"]}
    practice_locked = set(PRACTICE_LOCKED_ASPECTS)
    if any(c["code"] == "SAMPLE_MIX_COLOR" for c in risk["categories"]):
        # Owner 2026-12-09: the color of a red/brown mix is a sample color the admin may approve from the whole sentence
        practice_locked.discard("RESULT_COLOR")
    held = sorted((_locked_aspects(risk) | {a for a in practice_locked if a not in covered}) & set(unit["aspects"]))
    approved = [a for a in unit["aspects"] if a not in held]
    if not approved:
        return {"ok": False, "code": ADMIN_NOTHING_APPROVABLE, "approved_aspects": [], "held_aspects": held}
    colored = False
    if "RESULT_COLOR" not in unit["aspects"]:
        excerpts = ca.source_excerpts(ctx.db, unit["members"])
        colored = any(e.get("status") == "OK" and COLOR_RESULT_TEXT.search(e["text"]) for e in excerpts.values())
    # the original sentence can stand only for a full approval that carries no extra color statement
    needs_statement = bool(held) or R_COLOR_CONDITION in reasons or colored
    ev = [dict(e, aspects=[a for a in e["aspects"] if a in approved]) for e in evidence]
    ev = [e for e in ev if e["aspects"]]
    uncovered = [a for a in approved if a not in covered]
    if uncovered:
        ev.append({"type": ca.EV_EXPERT, "aspects": uncovered})
    return {"ok": True, "code": None, "approved_aspects": approved, "held_aspects": held,
            "needs_statement": needs_statement, "evidence": ev, "risk": risk, "expression": expr}


def admin_payload(ctx: ca.Context, unit: dict, records: list[dict], statement: str = "",
                  admin_claims: dict[str, dict] | None = None) -> dict:
    """The admin approval payload with every confirmation ticked (Owner 2026-12-09 "모두 확인으로 기록"), dry-run
    against the unchanged contract. Returns {ok, code, detail, payload, plan}."""
    plan = admin_plan(ctx, unit, records, admin_claims)
    view = {k: plan.get(k) for k in ("ok", "code", "approved_aspects", "held_aspects", "needs_statement")}
    if not plan["ok"]:
        return {"ok": False, "code": plan["code"], "detail": None, "payload": None, "plan": view}
    statement = (statement or "").strip()
    if plan["needs_statement"] and len(statement) < ca.NOTE_MIN:
        return {"ok": False, "code": "APPROVED_STATEMENT_REQUIRED", "detail": None, "payload": None, "plan": view}
    payload = recommended_payload(ctx, unit, records, plan["evidence"])
    payload["approved_aspects"] = list(plan["approved_aspects"])
    payload["held_aspects"] = list(plan["held_aspects"])
    if plan["held_aspects"]:
        payload["decision"] = ca.APPROVED_WITH_LIMIT
    if plan["needs_statement"]:
        payload["decision"] = ca.APPROVED_WITH_LIMIT
        payload["expression_source"] = ca.EXPRESSION_REVISED
        payload["approved_statement"] = statement
        payload["revision_reason"] = ADMIN_REVISION_REASON
    confirmations = human_confirmations(plan["risk"], plan["evidence"],
                                        ca.machine_confirmed_items(ctx, unit, plan["risk"], ca.TARGET_UNIT,
                                                                   member_differences(unit, ca.admin_claims_index() if admin_claims is None else admin_claims, plan["risk"])))
    if confirmations["expert_review"]:
        payload["expert_review"] = {k: True for k in confirmations["expert_review"]}
    payload["risk_review"] = {c: {i: True for i in items} for c, items in confirmations["risk_review"].items()}
    try:
        ca.validate_request(ctx, payload, records=records)
    except ca.ApprovalError as exc:
        return {"ok": False, "code": exc.code, "detail": exc.detail, "payload": None, "plan": view}
    return {"ok": True, "code": None, "detail": None, "payload": payload, "plan": view}


_QUEUE_LOCK = threading.Lock()
_QUEUE: dict = {"key": None, "rows": None, "triage": None}


def _queue_key(ctx: ca.Context, records: list[dict]) -> tuple:
    latest_policy = sorted((q, r.get("decision_id")) for q, r in (ctx.policy_latest or {}).items())
    # a changed source reply makes a stored approval stale (REVIEW_REQUIRED), so the reply hashes are part of the key
    replies = ca._jsha(sorted(ctx.reply_hashes().items())) if records else None
    return (ctx.registry.get("file_sha256"), ctx.digest["sha256"], len(records),
            max((r["approval_id"] for r in records), default=""), tuple(latest_policy), replies,
            ca.preview_simplify_enabled(ctx.db))


def _unit_scope_state(scopes: list[dict]) -> str:
    """State of the whole-unit decisions only. A stale approval needs a new judgement (REVIEW_REQUIRED); a stale hold or
    exclusion keeps its decision, since nothing was approved."""
    unit_scopes = [s for s in scopes if s["target_kind"] == ca.TARGET_UNIT]
    if any(s["stale_reasons"] and s["decision"] in ca.APPROVING for s in unit_scopes):
        return "REVIEW_REQUIRED"
    return ca._rollup([s | {"state": s["decision"]} for s in unit_scopes])


def queue_rows(ctx: ca.Context, records: list[dict]) -> list[dict]:
    """Triage of every unit (cached per registry / K2 / approval records / policy state)."""
    key = _queue_key(ctx, records)
    with _QUEUE_LOCK:
        if _QUEUE["key"] == key:
            return _QUEUE["rows"]
    rows = []
    triages = {}
    admin_claims = ca.admin_claims_index()
    for k, unit in ctx.registry["units"].items():
        t = triage_unit(ctx, unit, records, admin_claims)
        triages[k] = t
        st = ca.unit_state(ctx, records, k) if records else {"approval_state": "UNDECIDED", "unit_decided": False, "claims_decided": 0, "scopes": []}
        # a unit stays in the simple queue until the whole unit is decided; single-claim decisions do not cover the rest
        rows.append({"unit_key": k, "triage": t["triage"], "reasons": t["reasons"], "risk_overall": t["risk_overall"],
                     "approval_state": st["approval_state"], "decided": st["unit_decided"],
                     "unit_scope_state": _unit_scope_state(st["scopes"]),
                     "source_replies": len({m["knowledge_id"] for m in unit["members"]}),
                     "claims_decided": st["claims_decided"], "member_count": len(unit["members"]), "products": unit["products"],
                     "claim_type": unit["claim_type"], "aspects": unit["aspects"],
                     "distinct_source_count": unit.get("distinct_source_count"),
                     "evidence_types": sorted({e["type"] for e in (t["payload"] or {}).get("evidence") or []}),
                     "board_class": board_class.classify(unit, t["reasons"], R_LOCKED_ASPECT, NON_CLAIM_REASONS,
                                                         t["bundle"]["member_differences"])
                     if t["triage"] == DETAILED else None})
    candidates = [r for r in rows if (r["board_class"] or {}).get("class") == board_class.NON_CLAIM]
    if candidates:
        excerpts = ca.source_excerpts(ctx.db, [m for r in candidates for m in ctx.registry["units"][r["unit_key"]]["members"]])
        for r in candidates:
            r["board_class"] = board_class.confirm_non_claim(ctx.registry["units"][r["unit_key"]], r["board_class"], excerpts,
                                                             ca._member_ref)
    with _QUEUE_LOCK:
        _QUEUE.update({"key": key, "rows": rows, "triage": triages})
    return rows


def queue_triage(ctx: ca.Context, records: list[dict]) -> dict[str, dict]:
    """Triage result per unit, from the same cache as queue_rows."""
    queue_rows(ctx, records)
    with _QUEUE_LOCK:
        return _QUEUE["triage"] or {}


QUEUE_STATES = ("UNDECIDED", "DECIDED", "ALL")

# One-flow board (관리자 지식 검증 현황): every approval unit has exactly one status, derived only from the stored
# unit-level approval records (current derived state) and the triage above. AI risk counts are never used as statuses.
ST_PENDING = "PENDING"            # no unit-level decision and the existing checks accept a full-scope approval
ST_VERIFIED = "VERIFIED"          # current unit-level approval (APPROVED / APPROVED_WITH_LIMIT) that is not stale
ST_HOLD = "HOLD"                  # admin hold / revoke, or not approvable now (see HOLD_KINDS)
ST_REVIEW = "REVIEW_REQUIRED"     # a unit-level decision whose evidence, members or policy changed since
ST_EXCLUDED = "EXCLUDED"          # admin excluded from use; counted apart from the four cards
BOARD_STATUSES = (ST_PENDING, ST_VERIFIED, ST_HOLD, ST_REVIEW, ST_EXCLUDED)
HOLD_ADMIN = "ADMIN_HOLD"         # stored HOLD / REVOKED record
HOLD_JUDGEMENT = "NEEDS_JUDGEMENT"  # no record; the simple flow cannot approve it (conflict, owner decision, trace...)
HOLD_BLOCKED = "BLOCKED"          # no record; an aspect is AUTO_BLOCK under the risk rules (rule-detected risk candidate)
HOLD_SCOPE = "SCOPE_UNRESOLVED"   # no record; held only because the product or condition is not settled (HOLD_ONLY)
HOLD_NON_CLAIM = "NON_CLAIM"      # no record; echo / greeting / closing line without a product fact signal (candidate)
HOLD_KINDS = (HOLD_ADMIN, HOLD_JUDGEMENT, HOLD_BLOCKED, HOLD_SCOPE, HOLD_NON_CLAIM)
_CLASS_HOLD_KIND = {board_class.RISK: HOLD_BLOCKED, board_class.SCOPE: HOLD_SCOPE, board_class.NON_CLAIM: HOLD_NON_CLAIM,
                    board_class.JUDGEMENT: HOLD_JUDGEMENT}
# reasons a NON_CLAIM candidate may still carry: the HOLD_ONLY scope itself and member differences in that scope
NON_CLAIM_REASONS = frozenset({R_LOCKED_ASPECT, R_CONDITION_UNRESOLVED, R_BUNDLE_MIXED})
# statuses that exist only as stored records: unknown (not zero) while the approval store is not configured
RECORD_STATUSES = (ST_VERIFIED, ST_REVIEW, ST_EXCLUDED)


def board_status(row: dict) -> tuple[str, str | None]:
    if row["decided"]:
        st = row.get("unit_scope_state")
        if st == "REVIEW_REQUIRED":
            return ST_REVIEW, None
        if st in ca.APPROVING:
            return ST_VERIFIED, None
        if st == ca.EXCLUDED:
            return ST_EXCLUDED, None
        return ST_HOLD, HOLD_ADMIN
    if row["triage"] != DETAILED:
        return ST_PENDING, None
    return ST_HOLD, _CLASS_HOLD_KIND[row["board_class"]["class"]]


def board_summary(ctx: ca.Context, rows: list[dict], store_configured: bool) -> dict:
    units = ctx.registry["units"]
    acc = {s: {"units": 0, "claims": 0, "replies": set()} for s in BOARD_STATUSES}
    hold_kinds = {k: 0 for k in HOLD_KINDS}
    hold_detail = {HOLD_SCOPE: {b: 0 for b in ("PRODUCT_FAMILY_ONLY", "PRODUCT_UNIDENTIFIED", "CONDITION_UNRESOLVED")},
                   HOLD_NON_CLAIM: {board_class.ECHO: 0, board_class.GENERAL: 0}}
    for r in rows:
        status, kind = board_status(r)
        a = acc[status]
        a["units"] += 1
        a["claims"] += r["member_count"] or 0
        a["replies"].update(m["knowledge_id"] for m in units[r["unit_key"]]["members"])
        if kind:
            hold_kinds[kind] += 1
        if kind == HOLD_SCOPE:
            for b in r["board_class"]["scope_basis"]:
                hold_detail[HOLD_SCOPE][b] += 1
        elif kind == HOLD_NON_CLAIM:
            hold_detail[HOLD_NON_CLAIM][r["board_class"]["non_claim_basis"]] += 1
    cards = {s: {"units": a["units"], "claims": a["claims"], "source_replies": len(a["replies"])} for s, a in acc.items()}
    if not store_configured:
        for s in RECORD_STATUSES:
            cards[s] = None
        hold_kinds[HOLD_ADMIN] = None
    cards[ST_HOLD] = cards[ST_HOLD] | {"by_kind": hold_kinds, "detail": hold_detail}
    return {"cards": cards, "decisions_known": store_configured, "total_units": len(rows),
            "total_claims": sum(r["member_count"] or 0 for r in rows),
            "basis": {"source": "RUNTIME_RULES", "registry_content_sha256": ctx.registry.get("content_sha256"),
                      "k2_records_digest_sha256": ctx.digest["sha256"],
                      "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}}


def _board_sort(r: dict, kind: str | None) -> tuple:
    return (HOLD_KINDS.index(kind) if kind else 0, TRIAGES.index(r["triage"]), -(r["member_count"] or 0), r["unit_key"])


def board_items(rows: list[dict], status: str, hold_kind: str | None) -> list[dict]:
    out = []
    for r in rows:
        st, kind = board_status(r)
        if st == status and (hold_kind is None or kind == hold_kind):
            out.append((_board_sort(r, kind), r | {"status": st, "hold_kind": kind}))
    return [r for _k, r in sorted(out, key=lambda x: x[0])]


# Browsing groups of held units (same cause, product family and claim type). A group is a filter for the list only:
# there is no group decision, and every unit is still decided on its own.
def board_group(row: dict, kind: str | None) -> dict:
    bc = row.get("board_class") or {}
    if kind == HOLD_SCOPE:
        cause = "+".join(bc.get("scope_basis") or []) or HOLD_SCOPE
    elif kind == HOLD_BLOCKED:
        cause = "+".join(bc.get("risk_codes") or []) or HOLD_BLOCKED
    elif kind == HOLD_NON_CLAIM:
        cause = bc.get("non_claim_basis") or HOLD_NON_CLAIM
    elif kind == HOLD_JUDGEMENT:
        cause = (row.get("reasons") or [HOLD_JUDGEMENT])[0]
    else:
        cause = kind or row["triage"]
    families = sorted(bc.get("listing_families") or {})
    ident = {"cause": cause, "families": families, "claim_type": row.get("claim_type")}
    return ident | {"group_key": "bg1:" + ca._sha(json.dumps(ident, sort_keys=True, ensure_ascii=False))[:16]}


def board_groups(rows: list[dict], status: str, hold_kind: str | None) -> list[dict]:
    groups: dict[str, dict] = {}
    for r in board_items(rows, status, hold_kind):
        g = board_group(r, r["hold_kind"])
        acc = groups.setdefault(g["group_key"], g | {"units": 0, "claims": 0})
        acc["units"] += 1
        acc["claims"] += r["member_count"] or 0
    return sorted(groups.values(), key=lambda g: (-g["units"], g["group_key"]))


# Review card facts (read-only). Machine checks are shown next to the admin ticks and never replace one: the Owner
# allowed only a Shadow test of these two items (2026-11-22 D-2); the ticks, payload and validation are unchanged.
MACHINE_CONFIRMED = "CONFIRMED"
MACHINE_NEEDS_PERSON = "NEEDS_PERSON"
OFFICIAL_EXACT = "EXACT_MATCH"
OFFICIAL_DIFFERS = "DIFFERS"
OFFICIAL_NOT_COMPARABLE = "NOT_COMPARABLE"
OFFICIAL_NO_VALUE = "NO_VALUE"
CONFLICT_PEERS_SHOWN = 3
SAME_FACT_SHOWN = 5


def machine_product_check(unit: dict, differences: list[str]) -> dict:
    """CONFIRMED only when every independent product signal agrees; any disagreement is listed for the admin."""
    why = []
    scope = unit.get("product_scope") or {}
    products = set(unit.get("products") or [])
    if scope.get("status") != "RESOLVED":
        why.append(f"SCOPE_{scope.get('status') or 'NONE'}")
    if not products or any(p.startswith("FAM_") or p == "UNKNOWN" for p in products):
        why.append("PRODUCT_NOT_SPECIFIC")
    if len(scope.get("listing_candidates") or []) > 1:
        why.append("MULTIPLE_LISTING_CANDIDATES")
    if len({m.get("listing_id") for m in unit.get("members") or [] if m.get("listing_id")}) > 1:
        why.append("MEMBERS_FROM_DIFFERENT_LISTINGS")
    text_products = set(unit.get("n0_products") or [])
    if text_products and text_products != products:
        why.append("TEXT_PRODUCTS_DIFFER_FROM_SCOPE")
    if "PRODUCTS" in differences:
        why.append("MEMBER_PRODUCT_DIFFERENCE")
    return {"verdict": MACHINE_NEEDS_PERSON if why else MACHINE_CONFIRMED, "reasons": why,
            "listing_ids": sorted({m.get("listing_id") for m in unit.get("members") or [] if m.get("listing_id")})}


def machine_official_check(ctx: ca.Context, unit: dict) -> dict:
    """EXACT_MATCH: every value aspect is written exactly in an official entry and no entry states another value.
    Absence from the guide is NOT_COMPARABLE, never a match."""
    value_aspects = [a for a in unit["aspects"] if a in ca.VALUE_ASPECTS]
    if not value_aspects or not unit.get("values"):
        return {"verdict": OFFICIAL_NO_VALUE, "entries": [], "differing": []}
    conflicts = ca.official_value_conflicts(ctx, unit, set(value_aspects))
    if conflicts:
        return {"verdict": OFFICIAL_DIFFERS, "entries": [], "differing": conflicts}
    matched, entries = set(), []
    for cand in ca.evidence_candidates(ctx, unit):
        hit = _value_matched_aspects(ctx, unit, cand)
        if hit:
            matched |= set(hit)
            entries.append({"source_id": cand["source_id"], "entry_key": cand["entry_key"], "aspects": hit})
    if set(value_aspects) - matched:
        return {"verdict": OFFICIAL_NOT_COMPARABLE, "entries": entries, "differing": []}
    return {"verdict": OFFICIAL_EXACT, "entries": entries, "differing": []}


def fact_signature(unit: dict) -> tuple:
    return (unit.get("claim_type"), tuple(sorted(unit.get("products") or [])), unit.get("condition_key"),
            tuple(sorted(unit.get("values") or [])), tuple(sorted(unit.get("result_colors") or [])),
            unit.get("polarity"), tuple(sorted(unit.get("aspects") or [])))


_FACT_INDEX: dict = {"key": None, "value": None}


def _fact_index(ctx: ca.Context) -> dict[tuple, list[str]]:
    units = ctx.registry["units"]
    key = (ctx.registry.get("file_sha256"), id(units), len(units))
    if _FACT_INDEX["key"] != key:
        index: dict[tuple, list[str]] = {}
        for k, u in ctx.registry["units"].items():
            index.setdefault(fact_signature(u), []).append(k)
        _FACT_INDEX.update({"key": key, "value": index})
    return _FACT_INDEX["value"]


def same_fact_units(ctx: ca.Context, unit: dict, records: list[dict] | None) -> dict:
    """Other units stating the same fact (type, products, condition, values, colors, polarity, aspects) and their
    latest whole-unit decisions. Shown for comparison only; nothing is reused or approved from it."""
    others = [k for k in _fact_index(ctx).get(fact_signature(unit), []) if k != unit["unit_key"]]
    decided = []
    if records is not None:
        for k in others:
            latest = [r for r in ca.latest_by_scope(ca.unit_records(records, k)).values() if r["target_kind"] == ca.TARGET_UNIT]
            for r in latest:
                decided.append({"unit_key": k, "decision": r["decision"], "created_at": r.get("created_at"),
                                "state": ca.derive_state(ctx, r).get("state"), "products": r.get("products")})
    decided.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return {"units": len(others), "decisions_known": records is not None, "decided": decided[:SAME_FACT_SHOWN],
            "decided_total": len(decided)}


# Reuse of an earlier whole-unit decision (isolated preview only, Owner 2026-11-23 A안).
# C1: an approved unit of the same fact with an identical source sentence; C2: same fact, other wording;
# C3: an approved unit of the same claim type and products whose condition or value differs; C4: the same fact was held,
# excluded or revoked; C5: nothing decided to compare with. A one-click offer exists only for an undecided C1/C2 unit the
# simple flow can approve, when the earlier approval is current, unlimited, original wording, and its ticks cover every
# tick this unit asks for. The offer is this unit's own payload and goes through validate_request like any decision.
REUSE_C1, REUSE_C2, REUSE_C3, REUSE_C4, REUSE_C5 = "C1", "C2", "C3", "C4", "C5"
REUSE_CLASSES = (REUSE_C1, REUSE_C2, REUSE_C3, REUSE_C4, REUSE_C5)
REUSE_NOTE_PREFIX = "PREVIEW_REUSE_FROM:"
_NOT_REUSABLE = (ca.HOLD, ca.EXCLUDED, ca.REVOKED)
_REUSE_INDEX: dict = {"key": None, "value": None}


def reuse_signature(unit: dict) -> tuple:
    """Same fact plus how it is said and what it depends on (Owner 2026-11-27: product, condition, claim, value,
    expression strength, qualifiers/exceptions and policy links must all match before an earlier approval is reused)."""
    return fact_signature(unit) + (
        unit.get("mode"), unit.get("detected_modality"), unit.get("detected_assertion_role"),
        json.dumps(unit.get("scope_qualifiers") or [], sort_keys=True, ensure_ascii=False),
        json.dumps(unit.get("policy_links") or [], sort_keys=True, ensure_ascii=False))


def _evidence_signature(evidence: list[dict] | None) -> list:
    return sorted(json.dumps({k: e.get(k) for k in ("type", "source_id", "entry_key", "question_id", "decision_id")}
                             | {"aspects": sorted(e.get("aspects") or [])}, sort_keys=True) for e in evidence or [])


def _family_signature(unit: dict) -> tuple:
    return (unit.get("claim_type"), tuple(sorted(unit.get("products") or [])))


def _reuse_index(ctx: ca.Context, records: list[dict]) -> dict:
    key = _queue_key(ctx, records)
    if _REUSE_INDEX["key"] == key:
        return _REUSE_INDEX["value"]
    units = ctx.registry["units"]
    by_fact: dict[tuple, list[dict]] = {}
    by_family: dict[tuple, list[dict]] = {}
    for r in ca.latest_by_scope(records).values():
        u = units.get(r["approval_unit_key"])
        if r["target_kind"] != ca.TARGET_UNIT or u is None:
            continue
        expr = r.get("approved_expression") or {}
        info = {"approval_id": r["approval_id"], "unit_key": r["approval_unit_key"], "decision": r["decision"],
                "current": ca.derive_state(ctx, r)["state"] == r["decision"], "created_at": r.get("created_at"),
                "quotes": {m.get("quote_sha256") for m in r.get("member_claims") or []} - {None},
                "risk_review": r.get("risk_review") or {}, "expert_review": r.get("expert_review"),
                "modalities": r.get("approved_modalities") or [], "roles": r.get("approved_roles") or [],
                "evidence": _evidence_signature(r.get("evidence")),
                "unlimited": (expr.get("source") == ca.EXPRESSION_ORIGINAL and not expr.get("condition_limit")
                              and not expr.get("excluded_qualifiers") and not r.get("held_aspects")
                              and not r.get("excluded_aspects"))}
        by_fact.setdefault(reuse_signature(u), []).append(info)
        by_family.setdefault(_family_signature(u), []).append(info)
    value = {"by_fact": by_fact, "by_family": by_family}
    _REUSE_INDEX.update({"key": key, "value": value})
    return value


def reuse_class(ctx: ca.Context, unit: dict, records: list[dict]) -> tuple[str, dict | None]:
    index = _reuse_index(ctx, records)
    peers = [p for p in index["by_fact"].get(reuse_signature(unit), []) if p["unit_key"] != unit["unit_key"]]
    blocked = [p for p in peers if p["decision"] in _NOT_REUSABLE]
    if blocked:
        return REUSE_C4, blocked[0]
    approved = sorted((p for p in peers if p["decision"] in ca.APPROVING and p["current"]),
                      key=lambda p: str(p["created_at"] or ""), reverse=True)
    if approved:
        mine = {m.get("text_sha256") for m in unit["members"]} - {None}
        same_text = [p for p in approved if p["quotes"] & mine]
        return (REUSE_C1, same_text[0]) if same_text else (REUSE_C2, approved[0])
    family = [p for p in index["by_family"].get(_family_signature(unit), [])
              if p["unit_key"] != unit["unit_key"] and p["decision"] in ca.APPROVING and p["current"]]
    if family:
        return REUSE_C3, family[0]
    return REUSE_C5, None


def _ticks_covered(confirmations: dict, peer: dict) -> bool:
    peer_risk = peer["risk_review"] or {}
    peer_machine = set((peer_risk.get(ca.MACHINE_CONFIRMED_KEY) or {}).get("items") or [])
    for code, items in confirmations["risk_review"].items():
        done = set(peer_risk.get(code) or []) | peer_machine
        if any(i not in done for i in items):
            return False
    return not confirmations["expert_review"] or bool(peer["expert_review"])


def reuse_block_reason(unit: dict, triage: dict, decided: bool, peer: dict, differences: list | None = None) -> str | None:
    """Why a same-fact unit may not take the one-click path; None only when every gate passes. High risk, conflicts,
    owner-decision holds, missing evidence and unresolved product or condition always go to the normal review."""
    conf, payload = triage.get("confirmations"), triage.get("payload")
    if decided:
        return "ALREADY_DECIDED"
    if triage.get("triage") == DETAILED or not payload or not conf or triage.get("reasons"):
        return "NEEDS_DETAILED_REVIEW"
    if unit.get("conflict_status") not in (None, "NONE"):
        return "CONFLICT_CANDIDATE"
    if unit.get("registration_hold_links"):
        return "OWNER_DECISION_HOLD"
    if not payload.get("evidence"):
        return "EVIDENCE_MISSING"
    if differences is None:
        differences = member_differences(unit, ca.admin_claims_index(), risk_module.assess(unit))
    if machine_product_check(unit, differences)["verdict"] != MACHINE_CONFIRMED:
        return "PRODUCT_NOT_CONFIRMED"
    if not peer["unlimited"] or peer["decision"] != payload["decision"]:
        return "EARLIER_APPROVAL_LIMITED"
    if peer.get("evidence") != _evidence_signature(payload.get("evidence")):
        return "EVIDENCE_DIFFERS"
    if not _ticks_covered(conf, peer):
        return "EARLIER_TICKS_DO_NOT_COVER"
    if conf.get("expression_choice"):
        if not (peer["modalities"] and peer["roles"]):
            return "EXPRESSION_NOT_DECIDED"
    else:
        scope = payload.get("expression_scope") or {}
        if peer["modalities"] != [scope.get("modality")] or peer["roles"] != [scope.get("assertion_role")]:
            return "EXPRESSION_DIFFERS"
    return None


def reuse_offer(ctx: ca.Context, unit: dict, records: list[dict], triage: dict, decided: bool) -> dict:
    cls, peer = reuse_class(ctx, unit, records)
    out = {"class": cls, "peer": None if peer is None else {k: peer[k] for k in ("approval_id", "unit_key", "decision", "created_at")},
           "offer": None, "offer_blocked": None}
    if cls not in (REUSE_C1, REUSE_C2):
        return out
    reason = reuse_block_reason(unit, triage, decided, peer)
    conf, payload = triage.get("confirmations"), triage.get("payload")
    if reason:
        return out | {"offer_blocked": reason}
    body = dict(payload)
    body["risk_review"] = {c: {i: True for i in items} for c, items in conf["risk_review"].items()}
    if conf["expert_review"]:
        body["expert_review"] = {k: True for k in conf["expert_review"]}
    if conf.get("expression_choice"):
        body["expression_scope"] = {"modality": peer["modalities"][0], "assertion_role": peer["roles"][0]}
    body["note"] = REUSE_NOTE_PREFIX + peer["approval_id"]
    try:
        ca.validate_request(ctx, body, records=records)
    except ca.ApprovalError as exc:
        return out | {"offer_blocked": exc.code}
    return out | {"offer": body}


def quick_row(ctx: ca.Context, unit: dict, records: list[dict], row: dict) -> dict:
    """Isolated preview list row: what the admin confirms and the unchanged save body, so a pending unit can be decided
    from the list. Ticks still come from the admin; the server checks the body again on verify and save."""
    base = {"aspects": unit.get("aspects") or [], "values": unit.get("values") or [],
            "condition_status": unit.get("condition_status"), "result_colors": unit.get("result_colors") or []}
    if row["status"] != ST_PENDING:
        return base | {"approvable": False}
    t = triage_unit(ctx, unit, records)
    conf = t.get("confirmations")
    if t.get("triage") == DETAILED or not t.get("payload") or not conf:
        return base | {"approvable": False}
    conf = dict(conf, groups=conf.get("groups") or confirmation_groups(conf, t["payload"].get("evidence") or []))
    differences = member_differences(unit, ca.admin_claims_index(), risk_module.assess(unit))
    machine = {"products": machine_product_check(unit, differences)["verdict"],
               "official_values": machine_official_check(ctx, unit)["verdict"],
               "conflict": "NONE" if unit.get("conflict_status") in (None, "NONE") else "CANDIDATE"}
    simple_ok = (machine["products"] == MACHINE_CONFIRMED and machine["official_values"] == OFFICIAL_EXACT
                 and machine["conflict"] == "NONE" and t["payload"]["decision"] == ca.APPROVED
                 and not conf.get("expert_review") and not unit.get("registration_hold_links") and not t.get("reasons"))
    return base | {"approvable": True, "payload": t["payload"], "confirmations": conf,
                   "expression": t.get("expression"), "bundle": t.get("bundle"), "evidence_types": sorted(
                       {e.get("type") for e in t["payload"].get("evidence") or []} - {None}),
                   "machine": machine, "simple_ok": simple_ok,
                   "reuse": reuse_offer(ctx, unit, records, t, False)}


def reuse_summary(ctx: ca.Context, records: list[dict]) -> dict:
    """C1~C5 counts over every unit, and how many undecided C1/C2 units the simple flow could approve (candidates; the
    one-click offer itself is checked again when a unit is opened)."""
    triages = queue_triage(ctx, records)
    decided = {r["unit_key"]: r["decided"] for r in queue_rows(ctx, records)}
    counts = {c: 0 for c in REUSE_CLASSES}
    candidates = 0
    for k, unit in ctx.registry["units"].items():
        cls, peer = reuse_class(ctx, unit, records)
        counts[cls] += 1
        if cls in (REUSE_C1, REUSE_C2) and reuse_block_reason(unit, triages.get(k) or {}, bool(decided.get(k)), peer) is None:
            candidates += 1
    return {"classes": counts, "one_click_candidates": candidates, "total_units": len(ctx.registry["units"]),
            "decided_units": sum(1 for v in decided.values() if v), "preview_only": True}


def conflict_peer_view(ctx: ca.Context, unit: dict) -> dict:
    """Units of the same conflict topic that state another value or color, with one source excerpt each."""
    if unit.get("conflict_status") != "CONFLICT_CANDIDATE":
        return {"total": 0, "shown": []}
    mine = (set(unit.get("values") or []), set(unit.get("result_colors") or []))
    peers = [u for u in ctx.registry["units"].values()
             if u.get("conflict_topic_key") == unit.get("conflict_topic_key") and u["unit_key"] != unit["unit_key"]
             and (set(u.get("values") or []), set(u.get("result_colors") or [])) != mine]
    peers.sort(key=lambda u: (-len(u["members"]), u["unit_key"]))
    shown = peers[:CONFLICT_PEERS_SHOWN]
    firsts = {u["unit_key"]: u["members"][0] for u in shown if u["members"]}
    excerpts = ca.source_excerpts(ctx.db, list(firsts.values())) if firsts else {}
    return {"total": len(peers), "shown": [
        {"unit_key": u["unit_key"], "products": u.get("products"), "condition_status": u.get("condition_status"),
         "values": u.get("values"), "result_colors": u.get("result_colors"), "member_count": len(u["members"]),
         "excerpt": excerpts.get(ca._member_ref(firsts[u["unit_key"]])) if u["unit_key"] in firsts else None}
        for u in shown]}


def review_view(ctx: ca.Context, unit: dict, records: list[dict] | None) -> dict:
    risk = risk_module.assess(unit)
    differences = member_differences(unit, ca.admin_claims_index(), risk)
    return {"machine_checks": {"products": machine_product_check(unit, differences),
                               "official_values": machine_official_check(ctx, unit),
                               "replaces_admin_ticks": False},
            "review_codes": risk_module.review_required_codes(risk),
            "same_fact": same_fact_units(ctx, unit, records),
            "conflict_peers": conflict_peer_view(ctx, unit)}


ANALYSIS_SNAPSHOT_FILE = "evidence_analysis_snapshot_v1.json"


def analysis_snapshot(registry: dict, path: Path | None = None) -> dict:
    """Read-only offline analysis counts, shown apart from the board. Never a status, approval or AI-usage input. The
    counts are withheld unless the snapshot was computed against the registry content now loaded."""
    p = path or (ca.SOURCES_DIR / ANALYSIS_SNAPSHOT_FILE)
    try:
        body = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"available": False, "reason": "SNAPSHOT_UNAVAILABLE"}
    if body.get("schema") != "evidence_analysis_snapshot_v1" or not isinstance(body.get("classes"), list):
        return {"available": False, "reason": "SNAPSHOT_INVALID"}
    meta = {k: body.get(k) for k in ("analysis", "analysis_label", "source_file", "source_file_sha256", "analysed_at",
                                     "evidence_checked", "total_units")}
    meta |= {"runtime_connected": False, "is_approval": False}
    if not registry.get("content_sha256") or body.get("registry_content_sha256") != registry.get("content_sha256"):
        return {"available": False, "reason": "REGISTRY_CHANGED"} | meta
    return {"available": True, "reason": None, "classes": body["classes"]} | meta


def register_simple_review_routes(app, *, get_db_dep, load_records, require_reader, save_approval=None) -> None:
    import review_reply_knowledge_api as rk

    base = "/reviews/reply-knowledge/simple-review"

    def _ctx(db: Session):
        ctx = ca.Context(db)
        if not ctx.registry.get("available"):
            raise HTTPException(status_code=503, detail="APPROVAL_UNIT_REGISTRY_UNAVAILABLE")
        return ctx

    def _store(db: Session) -> dict:
        return {"store_configured": ca.store_configured(db), "write_enabled": ca.write_enabled(),
                "write_target": ca.write_target(db)}

    @app.get(base + "/summary", response_model=dict)
    def simple_review_summary(request: Request, response: Response, db: Session = Depends(get_db_dep)):
        require_reader(request)
        ctx = _ctx(db)
        records = load_records(db)
        rows = queue_rows(ctx, records or [])
        return rk.private_view(request, response, summarize(rows) | _store(db) | {"release_state": ca.RELEASE_STATE, "ai_usage": ca.AI_USAGE})

    @app.get(base + "/queue", response_model=dict)
    def simple_review_queue(request: Request, response: Response, db: Session = Depends(get_db_dep),
                            triage: str = Query(REUSE), state: str = Query("UNDECIDED"),
                            offset: int = Query(0, ge=0), limit: int = Query(30, ge=1, le=100)):
        require_reader(request)
        if triage not in TRIAGES or state not in QUEUE_STATES:
            raise HTTPException(status_code=400, detail="invalid_queue_filter")
        ctx = _ctx(db)
        records = load_records(db)
        rows = [r for r in queue_rows(ctx, records or []) if r["triage"] == triage and (
            state == "ALL" or r["decided"] == (state == "DECIDED"))]
        rows.sort(key=lambda r: (-(r["member_count"] or 0), r["unit_key"]))
        page = [dict(r) for r in rows[offset: offset + limit]]
        firsts = {r["unit_key"]: ctx.registry["units"][r["unit_key"]]["members"][0] for r in page
                  if ctx.registry["units"][r["unit_key"]]["members"]}
        excerpts = ca.source_excerpts(db, list(firsts.values()))
        for r in page:
            m = firsts.get(r["unit_key"])
            r["preview"] = excerpts.get(ca._member_ref(m)) if m else None
        return rk.private_view(request, response, {"triage": triage, "state": state, "total": len(rows), "offset": offset,
                                                   "limit": limit, "items": page} | _store(db))

    @app.get(base + "/board", response_model=dict)
    def simple_review_board(request: Request, response: Response, db: Session = Depends(get_db_dep)):
        require_reader(request)
        ctx = _ctx(db)
        records = load_records(db)
        rows = queue_rows(ctx, records or [])
        return rk.private_view(request, response, board_summary(ctx, rows, records is not None) | _store(db)
                               | {"release_state": ca.RELEASE_STATE, "ai_usage": ca.AI_USAGE})

    @app.get(base + "/analysis-snapshot", response_model=dict)
    def simple_review_analysis_snapshot(request: Request, response: Response):
        require_reader(request)
        return rk.private_view(request, response, analysis_snapshot(ca.load_unit_registry()))

    @app.get(base + "/board/items", response_model=dict)
    def simple_review_board_items(request: Request, response: Response, db: Session = Depends(get_db_dep),
                                  status: str = Query(ST_PENDING), hold_kind: str | None = Query(None),
                                  group: str | None = Query(None, max_length=40),
                                  offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
        require_reader(request)
        if status not in BOARD_STATUSES or (hold_kind is not None and (status != ST_HOLD or hold_kind not in HOLD_KINDS)):
            raise HTTPException(status_code=400, detail="invalid_board_filter")
        ctx = _ctx(db)
        records = load_records(db)
        if records is None and (status in RECORD_STATUSES or hold_kind == HOLD_ADMIN):
            return rk.private_view(request, response, {"status": status, "hold_kind": hold_kind, "total": None, "offset": offset,
                                                       "limit": limit, "items": []} | _store(db))
        rows = board_items(queue_rows(ctx, records or []), status, hold_kind)
        if group:
            rows = [r for r in rows if board_group(r, r["hold_kind"])["group_key"] == group]
        page = [dict(r) for r in rows[offset: offset + limit]]
        firsts = {r["unit_key"]: ctx.registry["units"][r["unit_key"]]["members"][0] for r in page
                  if ctx.registry["units"][r["unit_key"]]["members"]}
        excerpts = ca.source_excerpts(db, list(firsts.values()))
        for r in page:
            m = firsts.get(r["unit_key"])
            r["preview"] = excerpts.get(ca._member_ref(m)) if m else None
        if records is not None and ca.preview_simplify_enabled(db):
            for r in page:
                r["quick"] = quick_row(ctx, ctx.registry["units"][r["unit_key"]], records, r)
        return rk.private_view(request, response, {"status": status, "hold_kind": hold_kind, "group": group, "total": len(rows),
                                                   "offset": offset, "limit": limit, "items": page} | _store(db))

    @app.get(base + "/board/groups", response_model=dict)
    def simple_review_board_groups(request: Request, response: Response, db: Session = Depends(get_db_dep),
                                   status: str = Query(ST_HOLD), hold_kind: str | None = Query(None),
                                   limit: int = Query(30, ge=1, le=200)):
        require_reader(request)
        if status != ST_HOLD or hold_kind is None or hold_kind not in HOLD_KINDS or hold_kind == HOLD_ADMIN:
            raise HTTPException(status_code=400, detail="invalid_board_filter")
        ctx = _ctx(db)
        records = load_records(db)
        groups = board_groups(queue_rows(ctx, records or []), status, hold_kind)
        return rk.private_view(request, response, {"status": status, "hold_kind": hold_kind, "total_groups": len(groups),
                                                   "total_units": sum(g["units"] for g in groups), "groups": groups[:limit],
                                                   "group_decision": False} | _store(db))

    @app.get(base + "/units/{unit_key}", response_model=dict)
    def simple_review_unit(unit_key: str, request: Request, response: Response, db: Session = Depends(get_db_dep)):
        require_reader(request)
        ctx = _ctx(db)
        unit = ctx.registry["units"].get(unit_key)
        if unit is None:
            raise HTTPException(status_code=404, detail="approval_unit_not_found")
        records = load_records(db)
        detail = ca.unit_detail(ctx, unit, records or [])
        if records is None:
            detail["history"] = None
            detail["state"] = None
        row = next(r for r in queue_rows(ctx, records or []) if r["unit_key"] == unit_key)
        status, kind = board_status(row)
        board = {"status": status, "hold_kind": kind, "decisions_known": records is not None}
        simple = triage_unit(ctx, unit, records or [])
        view = review_view(ctx, unit, records)
        view["reuse"] = (reuse_offer(ctx, unit, records, simple, row["decided"])
                         if records is not None and ca.preview_simplify_enabled(db) else None)
        return rk.private_view(request, response, {"simple": simple, "detail": detail | _store(db),
                                                   "board": board, "review_view": view})

    # --- 지식 검토함 (Owner 2026-12-09): lanes for the simplified admin screen ---
    import review_reply_knowledge_inbox as inbox

    _SAVE_CACHE: dict = {"at": 0.0, "value": None}

    def _save_state(db: Session, fresh: bool = False) -> dict:
        """Shown on every inbox screen; the full gate (writer probe, K2 digest) is re-read at most once a minute for
        display. The write path itself always re-checks every gate."""
        import time as _time

        now = _time.monotonic()
        cached = _SAVE_CACHE["value"]
        if (not fresh and cached is not None and now - _SAVE_CACHE["at"] < 60
                and cached.get("reply_knowledge_excluded") == ca.reply_knowledge_excluded()):
            return cached
        value = _save_state_now(db)
        _SAVE_CACHE.update({"at": now, "value": value})
        return value

    def _save_state_now(db: Session) -> dict:
        target = ca.write_target(db)
        configured = ca.store_configured(db)
        excluded = ca.reply_knowledge_excluded()
        available = bool(not excluded and ca.write_enabled() and target.get("allowed") and configured)
        if available:
            reason = None
        elif excluded:
            # Owner 2026-12-10: review / Q&A reply knowledge is excluded from approval (ca.REPLY_EXCLUSION_RECORD).
            reason = ca.REPLY_EXCLUSION_CODE
        elif not ca.write_enabled():
            reason = "WRITE_SWITCH_OFF"
        elif not target.get("allowed"):
            reason = target.get("reason") or "TARGET_NOT_ALLOWED"
        else:
            reason = "STORE_NOT_CONFIGURED"
        return {"available": available, "reason": reason, "store_configured": configured,
                "single_store": ca.OPERATIONAL_ENVIRONMENT, "reply_knowledge_excluded": excluded,
                "exclusion_record": ca.REPLY_EXCLUSION_RECORD if excluded else None}

    def _inbox(ctx: ca.Context, records: list[dict] | None) -> list[dict]:
        return inbox.inbox_rows(ctx, records or [], queue_rows, queue_triage, _queue_key)

    def _warm_inbox() -> None:
        """Compute the lanes once in the background at API start so the first screen does not wait for it."""
        import os as _os

        if str(_os.getenv("ANALYTICS_TESTING") or "").strip():
            return
        try:
            from db import SessionLocal

            with SessionLocal() as db:
                ctx = ca.Context(db)
                if ctx.registry.get("available"):
                    _inbox(ctx, load_records(db))
                    _save_state(db)
        except Exception:
            pass

    threading.Thread(target=_warm_inbox, name="knowledge-inbox-warm", daemon=True).start()

    @app.get(base + "/inbox", response_model=dict)
    def knowledge_inbox(request: Request, response: Response, db: Session = Depends(get_db_dep)):
        require_reader(request)
        ctx = _ctx(db)
        records = load_records(db)
        rows = _inbox(ctx, records)
        sentences = {lane: len(inbox.grouped([r for r in rows if r["lane"] == lane])) for lane in inbox.LANES}
        return rk.private_view(request, response, {"lanes": inbox.lane_counts(rows, records is not None), "total": len(rows),
                                                   "lane_sentences": sentences,
                                                   "decisions_known": records is not None, "save": _save_state(db)})

    @app.get(base + "/inbox/overview", response_model=dict)
    def knowledge_inbox_overview(request: Request, response: Response, db: Session = Depends(get_db_dep)):
        """Owner 2026-12-10: confirmed guide facts first, then the conflict topics and how each was decided."""
        import review_reply_knowledge_confirmed as confirmed

        require_reader(request)
        ctx = _ctx(db)
        records = load_records(db)
        conflict = [r for r in _inbox(ctx, records) if r["lane"] == inbox.LANE_CONFLICT]
        return rk.private_view(request, response, confirmed.confirmed_overview()
                               | {"topics": confirmed.decision_topics(conflict, inbox.grouped(conflict)),
                                  "save": _save_state(db)})

    @app.get(base + "/inbox/items", response_model=dict)
    def knowledge_inbox_items(request: Request, response: Response, db: Session = Depends(get_db_dep),
                              lane: str = Query(inbox.LANE_CONFLICT), offset: int = Query(0, ge=0),
                              limit: int = Query(20, ge=1, le=100)):
        require_reader(request)
        if lane not in inbox.LANES:
            raise HTTPException(status_code=400, detail="invalid_inbox_lane")
        ctx = _ctx(db)
        records = load_records(db)
        units = [r for r in _inbox(ctx, records) if r["lane"] == lane]
        rows = inbox.grouped(units)
        return rk.private_view(request, response, {"lane": lane, "total": len(rows), "total_units": len(units),
                                                   "offset": offset, "limit": limit,
                                                   "items": rows[offset: offset + limit], "save": _save_state(db)})

    @app.get(base + "/inbox/units/{unit_key}", response_model=dict)
    def knowledge_inbox_unit(unit_key: str, request: Request, response: Response, db: Session = Depends(get_db_dep)):
        require_reader(request)
        ctx = _ctx(db)
        unit = ctx.registry["units"].get(unit_key)
        if unit is None:
            raise HTTPException(status_code=404, detail="approval_unit_not_found")
        records = load_records(db)
        row = next(r for r in _inbox(ctx, records) if r["unit_key"] == unit_key)
        return rk.private_view(request, response, inbox.unit_detail(ctx, unit, row, conflict_peer_view)
                               | {"save": _save_state(db), "admin_plan": inbox.admin_plan_view(ctx, unit, records or [])})

    @app.post(base + "/inbox/approve", response_model=dict)
    def knowledge_inbox_approve(request: Request, response: Response, payload: dict = Body(default_factory=dict),
                                db: Session = Depends(get_db_dep)):
        """List approval (Owner 2026-12-09): approving a row from the list records that the admin confirmed every
        confirmation item of that unit. Each unit goes through the single write path (same gates, validation, writer
        and table); a unit that needs the detailed review is not saved and is reported back."""
        require_reader(request)
        keys = payload.get("unit_keys")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) and k for k in keys) or len(keys) > 200:
            raise HTTPException(status_code=400, detail="unit_keys_required")
        action = str(payload.get("action") or inbox.ACTION_APPROVE)
        reason = str(payload.get("reason") or "")
        note = str(payload.get("note") or "")
        statement = str(payload.get("statement") or "")
        if action not in inbox.ACTIONS:
            raise HTTPException(status_code=400, detail="invalid_inbox_action")
        if action == inbox.ACTION_EXCLUDE and reason not in inbox.INBOX_EXCLUSION_REASONS:
            raise HTTPException(status_code=400, detail={"code": "EXCLUSION_REASON_REQUIRED", "allowed": list(inbox.INBOX_EXCLUSION_REASONS)})
        if action == inbox.ACTION_HOLD and reason not in inbox.INBOX_HOLD_REASONS:
            raise HTTPException(status_code=400, detail={"code": "HOLD_REASON_REQUIRED", "allowed": list(inbox.INBOX_HOLD_REASONS)})
        save = _save_state(db, fresh=True)
        if not save["available"] or save_approval is None:
            raise HTTPException(status_code=409, detail={"code": "INBOX_APPROVE_SAVE_NOT_AVAILABLE", "reason": save["reason"],
                                                         "single_store": save["single_store"]})
        ctx = _ctx(db)
        records = load_records(db) or []
        triages = queue_triage(ctx, records)
        lanes = {r["unit_key"]: r["lane"] for r in _inbox(ctx, records)}
        results = []
        for key in dict.fromkeys(keys):
            unit = ctx.registry["units"].get(key)
            t = triages.get(key) if unit else None
            if unit is None:
                results.append({"unit_key": key, "status": "NOT_FOUND"})
                continue
            if action == inbox.ACTION_APPROVE:
                item = inbox.list_approval_payload(unit, t, lanes.get(key))
            elif lanes.get(key) == inbox.LANE_DECIDED:
                item = {"status": inbox.LIST_NOT_APPROVABLE}
            elif action == inbox.ACTION_ADMIN_APPROVE:
                item = inbox.admin_approval_payload(ctx, unit, records, statement, note)
            else:
                item = inbox.decision_payload(ctx, unit, records, action, reason, note)
            if item["status"] != inbox.LIST_OK:
                results.append({"unit_key": key, "status": item["status"], "code": item.get("code")})
                continue
            try:
                out = save_approval(request, Response(), db, item["payload"])
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, dict) else {"code": exc.detail}
                if exc.status_code in (401, 403):
                    raise
                results.append({"unit_key": key, "status": "REJECTED", "code": detail.get("code"), "detail": detail.get("detail")})
                continue
            results.append({"unit_key": key, "status": "DUPLICATE" if out.get("duplicate") else "SAVED"})
        if any(r["status"] in ("SAVED", "DUPLICATE") for r in results):
            with _QUEUE_LOCK:
                _QUEUE.update({"key": None, "rows": None, "triage": None})
            inbox.reset_cache()
            import review_reply_knowledge_blocked as _blocked_mod
            _blocked_mod.reset_cache()
        counts: dict[str, int] = {}
        for r in results:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        return rk.private_view(request, response, {"results": results, "counts": counts})

    # --- 막힌 지식 (Owner 2026-12-10): blocked units by group, approved with the admin's written reason ---
    import review_reply_knowledge_blocked as blocked

    def _blocked(ctx: ca.Context, records: list[dict] | None) -> list[dict]:
        recs = records or []
        return blocked.blocked_rows(ctx, recs, _inbox(ctx, recs), _queue_key(ctx, recs))

    @app.get(base + "/inbox/blocked", response_model=dict)
    def knowledge_inbox_blocked(request: Request, response: Response, db: Session = Depends(get_db_dep)):
        require_reader(request)
        ctx = _ctx(db)
        rows = _blocked(ctx, load_records(db))
        return rk.private_view(request, response, {"groups": blocked.group_summary(rows), "total": len(rows),
                                                   "reason_min": ca.ADMIN_REASON_MIN, "save": _save_state(db)})

    @app.get(base + "/inbox/blocked/items", response_model=dict)
    def knowledge_inbox_blocked_items(request: Request, response: Response, db: Session = Depends(get_db_dep),
                                      group: str = Query(...), offset: int = Query(0, ge=0),
                                      limit: int = Query(50, ge=1, le=200)):
        require_reader(request)
        if group not in blocked.GROUPS:
            raise HTTPException(status_code=400, detail="invalid_blocked_group")
        ctx = _ctx(db)
        rows = _blocked(ctx, load_records(db))
        return rk.private_view(request, response, blocked.page(ctx, rows, group, offset, limit) | {"save": _save_state(db)})

    @app.post(base + "/inbox/blocked/approve", response_model=dict)
    def knowledge_inbox_blocked_approve(request: Request, response: Response, payload: dict = Body(default_factory=dict),
                                        db: Session = Depends(get_db_dep)):
        """Admin judgement approval of blocked units (one reason for the selected rows; a row whose approval needs the
        admin's own sentence takes it from `statements`). Every unit goes through the single write path."""
        require_reader(request)
        keys = payload.get("unit_keys")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) and k for k in keys) or len(keys) > 200:
            raise HTTPException(status_code=400, detail="unit_keys_required")
        reason = str(payload.get("reason") or "").strip()
        if len(reason) < ca.ADMIN_REASON_MIN:
            raise HTTPException(status_code=400, detail={"code": "ADMIN_JUDGEMENT_REASON_REQUIRED", "min_chars": ca.ADMIN_REASON_MIN})
        statements = payload.get("statements") if isinstance(payload.get("statements"), dict) else {}
        note = str(payload.get("note") or "")
        save = _save_state(db, fresh=True)
        if not save["available"] or save_approval is None:
            raise HTTPException(status_code=409, detail={"code": "INBOX_APPROVE_SAVE_NOT_AVAILABLE", "reason": save["reason"],
                                                         "single_store": save["single_store"]})
        ctx = _ctx(db)
        records = load_records(db) or []
        current = {r["unit_key"]: r for r in _blocked(ctx, records)}
        claims = ca.admin_claims_index()
        results = []
        for key in dict.fromkeys(keys):
            unit = ctx.registry["units"].get(key)
            row = current.get(key)
            if unit is None or row is None:
                results.append({"unit_key": key, "status": "NOT_BLOCKED"})
                continue
            out = blocked.judgement_payload(ctx, unit, records, reason, str(statements.get(key) or ""),
                                            [row["existing_code"]], claims, note)
            if not out["ok"]:
                results.append({"unit_key": key, "status": inbox.LIST_NOT_APPROVABLE, "code": out["code"], "detail": out["detail"]})
                continue
            try:
                saved = save_approval(request, Response(), db, out["payload"])
            except HTTPException as exc:
                detail = exc.detail if isinstance(exc.detail, dict) else {"code": exc.detail}
                if exc.status_code in (401, 403):
                    raise
                results.append({"unit_key": key, "status": "REJECTED", "code": detail.get("code"), "detail": detail.get("detail")})
                continue
            results.append({"unit_key": key, "status": "DUPLICATE" if saved.get("duplicate") else "SAVED"})
        if any(r["status"] in ("SAVED", "DUPLICATE") for r in results):
            with _QUEUE_LOCK:
                _QUEUE.update({"key": None, "rows": None, "triage": None})
            inbox.reset_cache()
            blocked.reset_cache()
        counts: dict[str, int] = {}
        for r in results:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        return rk.private_view(request, response, {"results": results, "counts": counts})

    def _warm_blocked() -> None:
        import os as _os

        if str(_os.getenv("ANALYTICS_TESTING") or "").strip():
            return
        try:
            from db import SessionLocal

            with SessionLocal() as db:
                ctx = ca.Context(db)
                if ctx.registry.get("available"):
                    _blocked(ctx, load_records(db))
        except Exception:
            pass

    threading.Thread(target=_warm_blocked, name="knowledge-blocked-warm", daemon=True).start()

    @app.get(base + "/reuse-summary", response_model=dict)
    def simple_review_reuse_summary(request: Request, response: Response, db: Session = Depends(get_db_dep)):
        require_reader(request)
        if not ca.preview_simplify_enabled(db):
            raise HTTPException(status_code=404, detail="preview_simplify_not_enabled")
        ctx = _ctx(db)
        records = load_records(db)
        if records is None:
            raise HTTPException(status_code=503, detail="CLAIM_APPROVAL_STORE_NOT_CONFIGURED")
        return rk.private_view(request, response, reuse_summary(ctx, records))


def summarize(rows: list[dict]) -> dict:
    out = {t: {"undecided": 0, "decided": 0} for t in TRIAGES}
    reasons: dict[str, int] = {}
    for r in rows:
        out[r["triage"]]["decided" if r["decided"] else "undecided"] += 1
        if not r["decided"]:
            for x in r["reasons"]:
                reasons[x] = reasons.get(x, 0) + 1
    return {"by_triage": out, "detailed_reasons": reasons, "total": len(rows)}
