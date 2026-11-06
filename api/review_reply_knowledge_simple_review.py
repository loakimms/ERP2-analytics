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

Never writes and never records a confirmation. The dry run assumes the human checklists are ticked only to reach the
remaining machine checks; the response lists those checklists as still required. Saving goes through the unchanged
POST /claim-approvals with the admin's own ticks.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

import review_reply_knowledge_board_class as board_class
import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_claim_risk as risk_module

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


def human_confirmations(risk: dict, evidence: list[dict]) -> dict:
    codes = risk_module.review_required_codes(risk)
    return {
        "expert_review": list(ca.EXPERT_REVIEW_ITEMS) if any(e["type"] == ca.EV_EXPERT for e in evidence) else [],
        "risk_review": {c: list(risk_module.REVIEW_CHECKLISTS.get(c, risk_module.DEFAULT_CHECKLIST)) for c in codes},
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
                       "check": None, "payload": None, "confirmations": None, "expression": None}
    expr = expression_choice(unit)
    expression = {"modality": expr["modality"], "assertion_role": expr["assertion_role"]}
    evidence = _accepted_evidence(ctx, unit, risk, expression)
    covered = {a for e in evidence for a in e["aspects"]}
    uncovered = [a for a in unit["aspects"] if a not in covered]
    triage = REUSE
    if uncovered:
        # differing variants of the same topic, and durations / colors without an official or owner source, are
        # decided by a person in the detailed review
        held = [r for r, hit in ((R_CONFLICT_CANDIDATE, unit.get("conflict_status") == "CONFLICT_CANDIDATE"),
                                 (R_UNAPPROVED_DURATION_COLOR, bool(set(uncovered) & set(PRACTICE_LOCKED_ASPECTS)))) if hit]
        if held:
            return base | {"triage": DETAILED, "reasons": held, "suggested_hold_reason": SUGGESTED_HOLD[held[0]],
                           "locked_codes": [], "check": None, "payload": None, "confirmations": None, "expression": expr}
        evidence = evidence + [{"type": ca.EV_EXPERT, "aspects": uncovered}]
        triage = PRACTICE
    payload = recommended_payload(ctx, unit, records, evidence)
    confirmations = human_confirmations(risk, evidence)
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


_QUEUE_LOCK = threading.Lock()
_QUEUE: dict = {"key": None, "rows": None}


def _queue_key(ctx: ca.Context, records: list[dict]) -> tuple:
    latest_policy = sorted((q, r.get("decision_id")) for q, r in (ctx.policy_latest or {}).items())
    # a changed source reply makes a stored approval stale (REVIEW_REQUIRED), so the reply hashes are part of the key
    replies = ca._jsha(sorted(ctx.reply_hashes().items())) if records else None
    return (ctx.registry.get("file_sha256"), ctx.digest["sha256"], len(records),
            max((r["approval_id"] for r in records), default=""), tuple(latest_policy), replies)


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
    admin_claims = ca.admin_claims_index()
    for k, unit in ctx.registry["units"].items():
        t = triage_unit(ctx, unit, records, admin_claims)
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
        _QUEUE.update({"key": key, "rows": rows})
    return rows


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


def register_simple_review_routes(app, *, get_db_dep, load_records, require_reader) -> None:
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
        page = [dict(r) for r in rows[offset: offset + limit]]
        firsts = {r["unit_key"]: ctx.registry["units"][r["unit_key"]]["members"][0] for r in page
                  if ctx.registry["units"][r["unit_key"]]["members"]}
        excerpts = ca.source_excerpts(db, list(firsts.values()))
        for r in page:
            m = firsts.get(r["unit_key"])
            r["preview"] = excerpts.get(ca._member_ref(m)) if m else None
        return rk.private_view(request, response, {"status": status, "hold_kind": hold_kind, "total": len(rows), "offset": offset,
                                                   "limit": limit, "items": page} | _store(db))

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
        return rk.private_view(request, response, {"simple": triage_unit(ctx, unit, records or []), "detail": detail | _store(db),
                                                   "board": board})


def summarize(rows: list[dict]) -> dict:
    out = {t: {"undecided": 0, "decided": 0} for t in TRIAGES}
    reasons: dict[str, int] = {}
    for r in rows:
        out[r["triage"]]["decided" if r["decided"] else "undecided"] += 1
        if not r["decided"]:
            for x in r["reasons"]:
                reasons[x] = reasons.get(x, 0) + 1
    return {"by_triage": out, "detailed_reasons": reasons, "total": len(rows)}
