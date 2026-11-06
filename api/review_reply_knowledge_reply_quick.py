"""Quick content confirmation of a historical reply (답글 내용 간편 확인, form QUICK_CONFIRM_V1).

The record is the unchanged review_reply_knowledge_validation row (APPROVED, the four answers "yes"). The four
questions are kept and each is answered by the admin's own tick; nothing here fills an answer. The form is accepted
only against an isolated test database until it is approved for operation. What the quick form changes, and only for
a submission that names it:

- the judgement note is optional for an APPROVED record whose four answers are all "yes" (HOLD / EXCLUDED / OUTDATED
  keep the required note, and the legacy form keeps every existing rule);
- it is refused (QUICK_REVIEW_NOT_ALLOWED) for a reply whose claims carry an efficacy / safety / symptom / labelling
  risk, an automatically blocked statement, an owner-decision hold, an official-value conflict candidate, a reply
  policy violation, a pending revalidation, or when the claim analysis cannot be read or does not cover the reply
  (fail closed). Those replies go through the existing detailed form.

Content approval never approves a product fact: the unit fact validations, Gate B and claim approvals are separate
records and are not read or written here.
"""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_claim_risk as risk_module

QUICK_FORM = "QUICK_CONFIRM_V1"
REVIEW_FORMS = (QUICK_FORM,)

S_HIGH_RISK = "HIGH_RISK_CLAIM"
S_BLOCKED = "BLOCKED_CLAIM"
S_OWNER_HOLD = "OWNER_DECISION_HOLD"
S_OFFICIAL_CONFLICT = "OFFICIAL_CONFLICT_CANDIDATE"
S_POLICY_VIOLATION = "REPLY_POLICY_VIOLATION"
S_REVALIDATION = "REVALIDATION_REQUIRED"
S_ANALYSIS_UNAVAILABLE = "CLAIM_ANALYSIS_UNAVAILABLE"
STRICT_REASONS = (S_HIGH_RISK, S_BLOCKED, S_OWNER_HOLD, S_OFFICIAL_CONFLICT, S_POLICY_VIOLATION, S_REVALIDATION,
                  S_ANALYSIS_UNAVAILABLE)


def precheck(ctx: ca.Context, item: dict) -> dict:
    """Read-only summary of what the existing checks found in one reply, and whether the quick form may be used."""
    reasons: list[str] = []
    codes: set[str] = set()
    units = []
    if item.get("policy_violations"):
        reasons.append(S_POLICY_VIOLATION)
    if item.get("revalidation_required"):
        reasons.append(S_REVALIDATION)
    reg = ctx.registry
    kid = item["knowledge_id"]
    if not reg.get("available") or kid not in reg["by_knowledge"]:
        reasons.append(S_ANALYSIS_UNAVAILABLE)
    else:
        for key in reg["by_knowledge"][kid]:
            unit = reg["units"][key]
            mine = [m for m in unit["members"] if m["knowledge_id"] == kid]
            for m in mine:
                r = risk_module.assess(unit, member=m)
                for c in r["categories"]:
                    if c["level"] == risk_module.LEVEL_INFO:
                        continue
                    codes.add(c["code"])
                    if c["level"] == risk_module.LEVEL_AUTO_BLOCK:
                        reasons.append(S_BLOCKED)
                    elif c["level"] == risk_module.LEVEL_OWNER_OR_OFFICIAL:
                        reasons.append(S_HIGH_RISK)
                    elif c["code"] == "OFFICIAL_CONFLICT_CANDIDATE":
                        reasons.append(S_OFFICIAL_CONFLICT)
            if unit.get("conflict_status") == "CONFLICT_CANDIDATE":
                reasons.append(S_OFFICIAL_CONFLICT)
            if any(ctx.question_state(q)["status"] == "REGISTRATION_HOLD" for q in unit.get("policy_links") or []):
                reasons.append(S_OWNER_HOLD)
            units.append({"unit_key": key, "claim_type": unit.get("claim_type"), "products": unit.get("products"),
                          "aspects": unit.get("aspects"), "claims": len(mine)})
    reasons = [r for r in STRICT_REASONS if r in reasons]
    facts = item.get("unit_fact_counts") or {}
    return {
        "knowledge_id": item["knowledge_id"],
        "route": "STRICT" if reasons else "QUICK",
        "strict_reasons": reasons,
        "risk_codes": sorted(codes),
        "claim_units": units,
        "claims": sum(u["claims"] for u in units),
        "fact_candidates": facts.get("candidates"),
        "content_approval_is_not_fact_approval": True,
    }


def form_available(db: Session) -> dict:
    """QUICK_CONFIRM_V1 is a new submission form; until it is approved for operation it is accepted only against an
    isolated test database (the legacy form and its operational setting are unchanged)."""
    target = ca.isolated_target(db.get_bind().url)
    return {"form": QUICK_FORM, "available": bool(target.get("isolated")), "write_target": target}


def check_quick_submission(db: Session, item: dict, content_validation: str, answers: dict) -> None:
    """Server-side gate for QUICK_CONFIRM_V1: isolated target, approval only, every answer an explicit "yes", quick
    route only."""
    if not form_available(db)["available"]:
        raise HTTPException(status_code=409, detail="QUICK_FORM_ISOLATED_ONLY")
    if content_validation != "APPROVED":
        raise HTTPException(status_code=400, detail="quick_form_approval_only")
    if any(answers.get(f) != "yes" for f in ("reply_appropriate", "guidance_accurate", "currently_valid", "reference_worthy")):
        raise HTTPException(status_code=400, detail="approval_requires_all_yes")
    pc = precheck(ca.Context(db), item)
    if pc["route"] != "QUICK":
        raise HTTPException(status_code=409, detail={"code": "QUICK_REVIEW_NOT_ALLOWED", "strict_reasons": pc["strict_reasons"]})


def register_reply_quick_routes(app, *, get_db_dep, load_corpus, private_view, require_validator) -> None:
    @app.get("/reviews/reply-knowledge/reply-quick-review/{knowledge_id}", response_model=dict)
    def reply_quick_precheck(knowledge_id: str, request: Request, response: Response, db: Session = Depends(get_db_dep)):
        require_validator(request)
        item = next((x for x in load_corpus(db)["items"] if x["knowledge_id"] == knowledge_id), None)
        if item is None:
            raise HTTPException(status_code=404, detail="knowledge_item_not_found")
        return private_view(request, response, precheck(ca.Context(db), item) | {"quick_form": form_available(db)})
