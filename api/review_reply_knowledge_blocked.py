"""Blocked knowledge: classification and admin judgement approval (Owner 2026-12-10).

Owner: "현재 막힌 데이터를 먼저 분석하고 분류한 후 해당 메뉴에서 내용을 확인 후 관리자가 승인하는 이유를 입력 후 승인".
Decisions (2026-12-10): every block except a safety block may be approved with the admin's written reason; approval is
by block group in one action with rows the admin unticks left out.

A unit is "blocked" when neither the list approval nor the opened-row admin approval can save it. Its group says why
(the first refusal of the existing path). An admin judgement record (evidence ADMIN_JUDGEMENT, the reason) still goes
through the single validation and save path; it approves only the aspects no safety rule locks and holds the rest.
"""
from __future__ import annotations

import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_claim_risk as risk_module
import review_reply_knowledge_simple_review as sr

# block groups: (label, admin judgement may approve)
G_PRODUCT = "PRODUCT_UNRESOLVED"
G_CONDITION = "CONDITION_UNRESOLVED"
G_BUNDLE = "BUNDLE_MEMBERS_DIFFER"
G_RELATION = "N0_RELATION_UNCONFIRMED"
G_AUTHOR = "AUTHOR_UNVERIFIED"
G_POLICY = "OWNER_DECISION_SCOPE"
G_PRACTICE = "NO_OFFICIAL_COLOR_OR_TIME"
G_OTHER = "OTHER_CHECK"
G_SAFETY_PARTIAL = "SAFETY_ASPECTS_HELD"
G_SAFETY = "SAFETY_BLOCKED"
G_OFFICIAL = "OFFICIAL_CONFLICT"
G_OWNER_HOLD = "OWNER_DECISION_HOLD"
G_TRACE = "TRACE_INCOMPLETE"
G_RECORD = "APPROVAL_RECORD_CONFLICT"
GROUPS = {
    G_PRODUCT: ("제품을 특정할 수 없음", True),
    G_CONDITION: ("사용 조건이 불명확함", True),
    G_BUNDLE: ("같은 묶음 답글끼리 다름", True),
    G_RELATION: ("묶음 관계 미확인", True),
    G_AUTHOR: ("답글 작성자 미확인", True),
    G_POLICY: ("대표 결정 미등록·범위 밖", True),
    G_PRACTICE: ("색상·사용 시간에 공식 근거 없음", True),
    G_OTHER: ("기타 확인 필요", True),
    G_SAFETY_PARTIAL: ("고위험 항목은 보류, 나머지 승인 가능", True),
    G_SAFETY: ("안전 차단(효능·신체 증상·자동 차단)", False),
    G_OFFICIAL: ("공식 사용법과 다름", False),
    G_OWNER_HOLD: ("대표 결정 보류 중", False),
    G_TRACE: ("원문 추적 불가", False),
    G_RECORD: ("기존 승인 기록과 겹침·다름", False),
}
GROUP_ORDER = tuple(GROUPS)

_CODE_GROUP = {
    "CONDITION_UNRESOLVED": G_CONDITION,
    "OWNER_DECISION_HOLD": G_OWNER_HOLD,
    "CLAIM_APPROVAL_IN_UNRESOLVED_POLICY_SCOPE": G_OWNER_HOLD,
    "BUNDLE_MEMBERS_DIFFER": G_BUNDLE,
    "CLAIM_DECISION_DIFFERS": G_RECORD,
    "CLAIM_APPROVAL_CONFLICTING_VARIANT": G_RECORD,
    "CLAIM_APPROVAL_DUPLICATE_FACT": G_RECORD,
    "CLAIM_APPROVAL_SCOPE_OVERLAP": G_RECORD,
    "EXPERT_PRACTICE_AUTHOR_UNVERIFIED": G_AUTHOR,
    "EXPERT_TRACE_INCOMPLETE": G_TRACE,
    "TRACE_INCOMPLETE": G_TRACE,
    "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER": G_SAFETY,
    "CLAIM_APPROVAL_RISK_BLOCKED": G_SAFETY,
    "CLAIM_APPROVAL_CONFLICTS_OFFICIAL": G_OFFICIAL,
    "EVIDENCE_CONFLICTED": G_OFFICIAL,
    "CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE": G_POLICY,
    "CLAIM_APPROVAL_OUTSIDE_DECISION_SCOPE": G_POLICY,
    "OWNER_DECISION_NOT_CURRENT": G_POLICY,
    "CLAIM_APPROVAL_REPLY_EXCEPTED_BY_DECISION": G_POLICY,
    "CLAIM_APPROVAL_HOLD_ONLY": G_PRODUCT,
}
_JUDGEMENT_GROUP = {
    "SAFETY_ONLY": G_SAFETY,
    "BUNDLE_MEMBER_RISK": G_SAFETY,
    "CLAIM_APPROVAL_RISK_BLOCKED": G_SAFETY,
    "CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER": G_SAFETY,
    "CLAIM_APPROVAL_CONFLICTS_POLICY": G_SAFETY,
    "CLAIM_APPROVAL_CONFLICTS_OFFICIAL": G_OFFICIAL,
    "OWNER_DECISION_HOLD": G_OWNER_HOLD,
    "CLAIM_APPROVAL_IN_UNRESOLVED_POLICY_SCOPE": G_OWNER_HOLD,
    "TRACE_INCOMPLETE": G_TRACE,
    "CLAIM_DECISION_DIFFERS": G_RECORD,
    "CLAIM_APPROVAL_CONFLICTING_VARIANT": G_RECORD,
    "CLAIM_APPROVAL_DUPLICATE_FACT": G_RECORD,
    "CLAIM_APPROVAL_SCOPE_OVERLAP": G_RECORD,
}
JUDGEMENT_NOTE ="막힌 지식 관리자 판단 승인"


def judgement_plan(ctx: ca.Context, unit: dict, records: list[dict], admin_claims: dict | None = None) -> dict:
    """What an admin judgement would approve and hold, or why it cannot (no write)."""
    risk = risk_module.assess(unit)
    if not unit.get("group_trace_complete"):
        return {"ok": False, "code": "TRACE_INCOMPLETE", "approved_aspects": [], "held_aspects": list(unit["aspects"])}
    if any(not sr._same_as_bulk(r, unit) for r in sr.claim_level_records(records, unit["unit_key"])):
        return {"ok": False, "code": "CLAIM_DECISION_DIFFERS", "approved_aspects": [], "held_aspects": list(unit["aspects"])}
    claims = ca.admin_claims_index() if admin_claims is None else admin_claims
    if set(sr.member_differences(unit, claims, risk)) & ca.JUDGEMENT_NEVER_DIFFERENCES:
        return {"ok": False, "code": "BUNDLE_MEMBER_RISK", "approved_aspects": [], "held_aspects": list(unit["aspects"])}
    if any(ctx.question_state(q)["status"] == "REGISTRATION_HOLD" for q in unit.get("policy_links") or []):
        return {"ok": False, "code": "OWNER_DECISION_HOLD", "approved_aspects": [], "held_aspects": list(unit["aspects"])}
    safety = (risk_module.blocked_aspects(risk, risk_module.LEVEL_AUTO_BLOCK)
              | risk_module.blocked_aspects(risk, risk_module.LEVEL_OWNER_OR_OFFICIAL))
    held = [a for a in unit["aspects"] if a in safety]
    approved = [a for a in unit["aspects"] if a not in safety]
    if not approved:
        return {"ok": False, "code": "SAFETY_ONLY", "approved_aspects": [], "held_aspects": held}
    colored = False
    if "RESULT_COLOR" not in unit["aspects"]:
        excerpts = ca.source_excerpts(ctx.db, unit["members"])
        colored = any(e.get("status") == "OK" and sr.COLOR_RESULT_TEXT.search(e["text"]) for e in excerpts.values())
    color_condition = ca.QUALIFIER_COLOR_CONDITION in (unit.get("scope_qualifiers") or []) and "RESULT_COLOR" not in unit["aspects"]
    return {"ok": True, "code": None, "approved_aspects": approved, "held_aspects": held,
            "needs_statement": bool(held) or color_condition or colored, "risk": risk}


def judgement_payload(ctx: ca.Context, unit: dict, records: list[dict], reason: str, statement: str = "",
                      block_codes: list[str] | None = None, admin_claims: dict | None = None, note: str = "") -> dict:
    """The admin judgement payload, dry-run against the contract. Returns {ok, code, detail, payload, plan}."""
    plan = judgement_plan(ctx, unit, records, admin_claims)
    view = {k: plan.get(k) for k in ("ok", "code", "approved_aspects", "held_aspects", "needs_statement")}
    if not plan["ok"]:
        return {"ok": False, "code": plan["code"], "detail": None, "payload": None, "plan": view}
    reason = (reason or "").strip()
    statement = (statement or "").strip()
    if len(reason) < ca.ADMIN_REASON_MIN:
        return {"ok": False, "code": "ADMIN_JUDGEMENT_REASON_REQUIRED", "detail": None, "payload": None, "plan": view}
    if plan["needs_statement"] and len(statement) < ca.NOTE_MIN:
        return {"ok": False, "code": "APPROVED_STATEMENT_REQUIRED", "detail": None, "payload": None, "plan": view}
    evidence = [{"type": ca.EV_ADMIN, "aspects": list(plan["approved_aspects"]), "reason": reason,
                 "block_codes": list(block_codes or [])}]
    payload = sr.recommended_payload(ctx, unit, records, evidence)
    payload["approved_aspects"] = list(plan["approved_aspects"])
    payload["held_aspects"] = list(plan["held_aspects"])
    if plan["held_aspects"]:
        payload["decision"] = ca.APPROVED_WITH_LIMIT
    if plan["needs_statement"]:
        payload["decision"] = ca.APPROVED_WITH_LIMIT
        payload["expression_source"] = ca.EXPRESSION_REVISED
        payload["approved_statement"] = statement
        payload["revision_reason"] = "막힌 지식 관리자 판단: 안전 차단 항목은 보류하고 승인할 부분만 다시 씀"
    claims = ca.admin_claims_index() if admin_claims is None else admin_claims
    confirmations = sr.human_confirmations(plan["risk"], evidence, ca.machine_confirmed_items(
        ctx, unit, plan["risk"], ca.TARGET_UNIT, sr.member_differences(unit, claims, plan["risk"])))
    payload["risk_review"] = {c: {i: True for i in items} for c, items in confirmations["risk_review"].items()}
    payload["note"] = (JUDGEMENT_NOTE + ": " + reason + (" / " + note.strip() if note and note.strip() else ""))[:500]
    payload["request_id"] = "blocked:" + ca._sha(f"{unit['unit_key']}:{unit['unit_sha256']}:{payload['supersedes_record_id']}:"
                                                 f"{reason}:{statement}")[:32]
    try:
        ca.validate_request(ctx, payload, records=records)
    except ca.ApprovalError as exc:
        return {"ok": False, "code": exc.code, "detail": exc.detail, "payload": None, "plan": view}
    return {"ok": True, "code": None, "detail": None, "payload": payload, "plan": view}


def _nothing_group(unit: dict) -> str:
    risk = risk_module.assess(unit)
    codes = {c["code"] for c in risk["categories"] if c["level"] == risk_module.LEVEL_HOLD_ONLY}
    if "PRODUCT_UNRESOLVED" in codes:
        return G_PRODUCT
    if "CONDITION_UNRESOLVED" in codes:
        return G_CONDITION
    if any(c["level"] in (risk_module.LEVEL_AUTO_BLOCK, risk_module.LEVEL_OWNER_OR_OFFICIAL) for c in risk["categories"]):
        return G_SAFETY
    return G_PRACTICE  # durations / result colors no official or owner source covers (PRACTICE_LOCKED_ASPECTS)


def classify(ctx: ca.Context, unit: dict, records: list[dict], admin_claims: dict | None = None) -> dict | None:
    """None when the existing paths can approve the unit; otherwise its block group and the judgement outlook."""
    existing = sr.admin_payload(ctx, unit, records, "", admin_claims)
    if existing["ok"] or existing["code"] == "APPROVED_STATEMENT_REQUIRED":
        return None
    code = existing["code"]
    if code == sr.ADMIN_NOTHING_APPROVABLE:
        group = _nothing_group(unit)
    elif code == sr.R_BUNDLE_UNTRACEABLE:
        group = G_TRACE if not unit.get("group_trace_complete") else G_RELATION
    elif code == "CLAIM_APPROVAL_CONFLICTS_POLICY":
        group = G_SAFETY if isinstance(existing["detail"], dict) and existing["detail"].get("policy_exceptions") else G_POLICY
    else:
        group = _CODE_GROUP.get(code, G_OTHER)
    trial = judgement_payload(ctx, unit, records, "분류 확인용 이유입니다", "분류 확인용 승인 문장", [code], admin_claims)
    judgement_ok = trial["ok"]
    if judgement_ok and group == G_SAFETY and (trial["plan"] or {}).get("held_aspects"):
        group = G_SAFETY_PARTIAL
    elif judgement_ok and group == G_SAFETY:
        group = G_OTHER
    if not judgement_ok:
        # what still stops the admin judgement is the real block (a safety block before the product question)
        group = _JUDGEMENT_GROUP.get(trial["code"], group)
    return {"group": group, "existing_code": code, "existing_detail": existing["detail"],
            "judgement_ok": judgement_ok, "judgement_code": None if judgement_ok else trial["code"],
            "judgement_detail": None if judgement_ok else trial["detail"], "plan": trial["plan"]}


# --- cached view of every blocked unit (same cache key as the inbox) ---
import threading as _threading

_LOCK = _threading.Lock()
_CACHE: dict = {"key": None, "rows": None}
ACTIVE_LANES = ("CONFLICT", "CAUTION", "READY")


def reset_cache() -> None:
    with _LOCK:
        _CACHE.update({"key": None, "rows": None})


def blocked_rows(ctx: ca.Context, records: list[dict], inbox_rows: list[dict], key) -> list[dict]:
    with _LOCK:
        if _CACHE["key"] == key and _CACHE["rows"] is not None:
            return _CACHE["rows"]
    claims = ca.admin_claims_index()
    out = []
    for r in inbox_rows:
        if r["lane"] not in ACTIVE_LANES or r.get("list_approvable"):
            continue
        unit = ctx.registry["units"].get(r["unit_key"])
        if unit is None:
            continue
        c = classify(ctx, unit, records, claims)
        if c is None:
            continue
        out.append({"unit_key": unit["unit_key"], "group": c["group"], "existing_code": c["existing_code"],
                    "judgement_ok": c["judgement_ok"], "judgement_code": c["judgement_code"],
                    "approved_aspects": c["plan"].get("approved_aspects") or [],
                    "held_aspects": c["plan"].get("held_aspects") or [],
                    "needs_statement": bool(c["plan"].get("needs_statement")),
                    "products": list(unit["products"]), "claim_type": unit["claim_type"], "aspects": list(unit["aspects"]),
                    "replies": len({m["knowledge_id"] for m in unit["members"]}), "lane": r["lane"],
                    "statement": r.get("statement")})
    with _LOCK:
        _CACHE.update({"key": key, "rows": out})
    return out


def group_summary(rows: list[dict]) -> list[dict]:
    out = []
    for g in GROUP_ORDER:
        rs = [r for r in rows if r["group"] == g]
        if not rs:
            continue
        ok = [r for r in rs if r["judgement_ok"]]
        out.append({"group": g, "label": GROUPS[g][0], "admin_reason_allowed": GROUPS[g][1], "units": len(rs),
                    "replies": sum(r["replies"] for r in rs), "approvable_units": len(ok),
                    "approvable_replies": sum(r["replies"] for r in ok)})
    return out


def page(ctx: ca.Context, rows: list[dict], group: str, offset: int, limit: int) -> dict:
    rs = [r for r in rows if r["group"] == group]
    rs.sort(key=lambda r: (not r["judgement_ok"], -r["replies"]))
    items = rs[offset: offset + limit]
    units = [ctx.registry["units"][r["unit_key"]] for r in items]
    excerpts = ca.source_excerpts(ctx.db, [u["members"][0] for u in units if u["members"]]) if units else {}
    shown = []
    for r, u in zip(items, units):
        e = excerpts.get(ca._member_ref(u["members"][0])) if u["members"] else None
        shown.append(r | {"text": (e or {}).get("text") if (e or {}).get("status") == "OK" else None})
    return {"group": group, "label": GROUPS.get(group, (group, False))[0], "total": len(rs), "offset": offset,
            "limit": limit, "items": shown}
