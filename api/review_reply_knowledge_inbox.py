"""Knowledge inbox (지식 검토함, Owner 2026-12-09): one simple lane per approval unit for the admin screen.

Owner direction (2026-12-09): the knowledge is collected from C/S review replies, Q&A answers and the standard usage
guide app. Greetings, thanks and agreement with a customer review are not knowledge and must not reach the admin; the
admin reviews only knowledge whose sources disagree, and approves the rest straight from the list.

Lanes (exactly one per unit, first match wins):

- DECIDED: a whole-unit decision is stored (only known where the approval store is configured).
- NOT_KNOWLEDGE: every readable source sentence reads as a greeting / thanks / empathy / agreement line and none
  carries a product fact (number, usage step, caution, safety / medical / ingredient / certification word, shipping
  or exchange fact, link), or is a link piece / a few words without a fact (Owner 2026-12-10: "youtube.",
  "https://www.", "좋은 인연"). Auto excluded from review; listed apart so the admin can still look. Nothing is deleted.
- CONFLICT: the sources disagree: an official guide value differs (usage guide app), other replies of the same topic
  state another value (substantive or not yet verifiable), member replies give different result colors, or the
  existing checks report a conflicting variant. Only this lane needs an admin judgement.
- CAUTION: no conflict, but a rule-detected high-risk expression (auto-block or owner/official-required category:
  efficacy, safety assurance, body symptom, ad labeling, unapproved color result, narrowed stop guidance).
  Approvable from the list after opening the detail.
- READY: everything else. Approvable from the list.

Read only. The lanes never write, approve or exclude anything; saving an approval goes to the single approval store,
which is the NAS operational DB (local writes are refused by design).
"""
from __future__ import annotations

import re
import threading

import review_reply_knowledge_claim_approval as ca
import review_reply_knowledge_claim_risk as risk_module
import review_reply_knowledge_conflict_check as conflict_check

LANE_DECIDED = "DECIDED"
LANE_NOT_KNOWLEDGE = "NOT_KNOWLEDGE"
LANE_CONFLICT = "CONFLICT"
LANE_CAUTION = "CAUTION"
LANE_READY = "READY"
LANES = (LANE_CONFLICT, LANE_CAUTION, LANE_READY, LANE_NOT_KNOWLEDGE, LANE_DECIDED)

# points: why a unit sits in its lane (shown to the admin in plain words by the screen)
P_OFFICIAL_DIFFERS = "OFFICIAL_VALUE_DIFFERS"
P_PEER_DIFFERS = "OTHER_REPLIES_DIFFER"
P_PEER_UNVERIFIED = "OTHER_REPLIES_MAY_DIFFER"
P_MEMBER_RESULT = "SAME_GROUP_RESULT_DIFFERS"
P_CHECK_CONFLICT = "CHECK_CONFLICTING_VARIANT"
P_SOCIAL = "GREETING_OR_AGREEMENT"
# Owner 2026-12-10: "youtube.", "https://www.", "좋은 인연" are not knowledge (sentence splitting breaks links at dots).
P_FRAGMENT = "LINK_OR_FRAGMENT"
P_OFFICIAL_MATCH = "OFFICIAL_VALUE_MATCHES"
P_PRACTICE_ONLY = "REPLIES_ONLY"

_CONFLICT_CHECK_CODES = {"CLAIM_APPROVAL_CONFLICTS_OFFICIAL", "CLAIM_APPROVAL_CONFLICTING_VARIANT", "EVIDENCE_CONFLICTED"}
CAUTION_LEVELS = (risk_module.LEVEL_AUTO_BLOCK, "OWNER_OR_OFFICIAL_REQUIRED")
SENTENCES_CHECKED = 3

# A product fact, a usage step, a caution, a safety / medical / ingredient / certification statement, a shipping or
# exchange fact or a pointer to other content. Product names alone do not count ("브라운 헤나 사용해 주셔서 감사합니다"
# is a thank-you), unlike the stricter board NON_CLAIM check.
HARD_FACT = re.compile("|".join((
    r"\d",
    r"바르|발라|도포|헹구|헹궈|섞|개어|개서|감싸|방치|씻|샴푸\s*(전|후)|말리|말려|미온수|물에|물과|비율",
    r"패치|테스트|알레르기|자극|가려|간지|따가|따끔|붉어|발진|중단|피부과|주의|부작용|트러블",
    r"안전|무자극|치료|탈모|발모|질환|임산|임신|모유|아토피|민감",
    r"성분|원료|추출|함유|화학|무첨가|첨가물|실리콘|PPD|유기농|인증|오가닉|에코서트|USDA|COSMOS|검출|시험|실험|허가",
    r"시간|분\s*(정도|간|동안|이상)|일\s*(후|뒤|간|정도|이상)|주기|간격|전날|다음\s*날|다음날|당일|이틀|며칠",
    r"배송|발송|출고|택배|교환|반품|환불|재고|품절|입고|주문",
    r"보장|확실|반드시|무조건|효능|개선|완화|최고|최상위|유일",
    r"http|www|youtube|링크|영상|QR|상세\s*페이지",
    # 2026-12-10: keeping "염색이" as a fact; excluding it moved real usage sentences ("염색이 잘되오니") out.
    r"색이|색상|컬러|발색|진하|연하|어둡|밝아|밝게|물들|착색|흰머리|새치",
)))
_STAR_REQUEST = re.compile(r"별점\s*\d+\s*점")
# Greeting, thanks, empathy, apology, wish, or agreement with what the customer said.
SOCIAL = re.compile("|".join((
    r"감사|고맙|감동|기쁩|기쁘|기뻐|반갑|반가|축하|행복|쾌유|쾌차|기원|안녕하세요|명절|새해|복\s*많이",
    r"바랍니다|바라겠|바래요|되시길|되길|좋겠습니다|부탁드|애용|노력하겠|보답|최선|기다리겠|찾아뵐|되겠습니다|드리겠습니다",
    r"안타깝|아쉬|속상|사과드|죄송|불편하셨|불편을\s*드|공감|뿌듯|영광|힘이\s*(납|됩|나)|응원",
    r"효과를\s*보셨|보셨다니|셨군요|셨다니|셨다고|하셨네요|좋으셨|마음에\s*드셨|만족하셨|만족해\s*주|좋게\s*봐|좋아해\s*주",
    r"맞습니다|맞아요|그렇습니다|그렇죠|정말\s*좋|다행|칭찬|좋은\s*말씀|소중한|정성|리뷰|후기|말씀",
    r"도움\s*드리고\s*싶|도와\s*드리고\s*싶|함께\s*하겠|힘내세요",
    # Owner 2026-12-10 additions: welcome, bond, see-you-again, self introduction, filler "참고하시구요"
    r"환영|인연|뵙기|뵙겠|기대합니다|기대하겠|수자타\s*헤나\s*입니다|참고하시구요|참고하시고요|참고하겠습니다",
)))


# Link pieces and other ASCII tokens carry no knowledge once a sentence splitter has cut the link apart.
_ASCII_TOKEN = re.compile(r"https?://\S*|www\.\S*|[A-Za-z0-9_%=&.:/?#+\-~]+")
_HANGUL = re.compile(r"[가-힣]")
FRAGMENT_HANGUL_MIN = 6


def is_fragment_sentence(text: str) -> bool:
    """A link piece ("youtube.", "https://www.", "v=XZGUrnn9TBc") or a few words without any product fact
    ("좋은 인연", "구매", "+ 헤어캡"). Archived rule: only greeting lines were auto excluded (2026-12-09)."""
    if not (text or "").strip():
        return False
    body = _ASCII_TOKEN.sub(" ", text)
    letters = len(_HANGUL.findall(body))
    if letters < 2:
        return True
    return letters < FRAGMENT_HANGUL_MIN and not HARD_FACT.search(text)


def is_social_sentence(text: str) -> bool:
    body = _STAR_REQUEST.sub("", text or "")
    return bool(body.strip()) and bool(SOCIAL.search(body)) and not HARD_FACT.search(body)


def _readable(excerpts: dict[str, dict], unit: dict) -> list[str]:
    out = []
    for m in unit.get("members") or []:
        ex = excerpts.get(ca._member_ref(m)) or {}
        if ex.get("status") == "OK" and ex.get("text"):
            out.append(ex["text"])
        if len(out) >= SENTENCES_CHECKED:
            break
    return out


def official_conflicts(ctx: ca.Context, unit: dict) -> list[dict]:
    aspects = {a for a in unit.get("aspects") or [] if a in ca.VALUE_ASPECTS}
    if not aspects or not unit.get("values"):
        return []
    return ca.official_value_conflicts(ctx, unit, aspects)


def caution_codes(unit: dict, risk: dict | None = None) -> list[str]:
    risk = risk or risk_module.assess(unit)
    aspects = set(unit.get("aspects") or [])
    return sorted({c["code"] for c in risk["categories"] if c["level"] in CAUTION_LEVELS and set(c["aspects"]) & aspects})


def conflict_points(ctx: ca.Context, unit: dict, triage: dict, differences: list[str]) -> list[str]:
    points = []
    if official_conflicts(ctx, unit):
        points.append(P_OFFICIAL_DIFFERS)
    # UNVERIFIED (a peer could not be read, e.g. a recipe for another desired color) is not a disagreement: it is
    # shown as a note on the unit's own lane (Owner 2026-12-09: only real conflicts reach the admin)
    if conflict_check.assess(ctx, unit)["status"] == conflict_check.SUBSTANTIVE:
        points.append(P_PEER_DIFFERS)
    if "RESULT" in differences:
        points.append(P_MEMBER_RESULT)
    check = triage.get("check") or {}
    if check.get("ok") is False and check.get("code") in _CONFLICT_CHECK_CODES and P_OFFICIAL_DIFFERS not in points:
        points.append(P_CHECK_CONFLICT)
    return points


def lane_for(ctx: ca.Context, unit: dict, row: dict, triage: dict, sentences: list[str]) -> tuple[str, list[str]]:
    if row.get("decided"):
        return LANE_DECIDED, []
    if sentences and all(is_social_sentence(s) or is_fragment_sentence(s) for s in sentences):
        return LANE_NOT_KNOWLEDGE, [P_FRAGMENT if all(is_fragment_sentence(s) for s in sentences) else P_SOCIAL]
    differences = (triage.get("bundle") or {}).get("member_differences") or []
    points = conflict_points(ctx, unit, triage, differences)
    if points:
        return LANE_CONFLICT, points
    note = [P_PEER_UNVERIFIED] if conflict_check.assess(ctx, unit)["status"] == conflict_check.UNVERIFIED else []
    codes = caution_codes(unit)
    if codes:
        return LANE_CAUTION, codes + note
    evidence = {e["type"] for e in (triage.get("payload") or {}).get("evidence") or []}
    return LANE_READY, ([P_OFFICIAL_MATCH] if ca.EV_OFFICIAL in evidence else [P_PRACTICE_ONLY]) + note


_LOCK = threading.Lock()
_CACHE: dict = {"key": None, "rows": None}


def inbox_rows(ctx: ca.Context, records: list[dict], queue_rows, queue_triage, queue_key) -> list[dict]:
    """Lane of every unit (cached with the simple-review queue key)."""
    key = queue_key(ctx, records)
    with _LOCK:
        if _CACHE["key"] == key:
            return _CACHE["rows"]
    rows = queue_rows(ctx, records)
    triages = queue_triage(ctx, records)
    units = ctx.registry["units"]
    members = [m for r in rows for m in (units[r["unit_key"]]["members"] or [])[:SENTENCES_CHECKED]]
    excerpts = ca.source_excerpts(ctx.db, members) if members else {}
    out = []
    for r in rows:
        unit = units[r["unit_key"]]
        sentences = _readable(excerpts, unit)
        triage = triages.get(r["unit_key"]) or {}
        lane, points = lane_for(ctx, unit, r, triage, sentences)
        kinds = {"review": 0, "qna": 0}
        for m in unit["members"]:
            kinds["review" if m["knowledge_id"].startswith("rrk:") else "qna"] += 1
        out.append({"unit_key": r["unit_key"], "lane": lane, "points": points, "statement": sentences[0] if sentences else None,
                    "products": list(unit.get("products") or []), "member_count": r["member_count"],
                    "source_replies": r["source_replies"], "source_kinds": kinds, "claim_type": unit.get("claim_type"),
                    "values": list(unit.get("values") or []), "result_colors": list(unit.get("result_colors") or []),
                    "list_approvable": lane in (LANE_READY, LANE_CAUTION, LANE_CONFLICT) and list_approvable(triage)})
    out.sort(key=lambda x: (LANES.index(x["lane"]), -(x["member_count"] or 0), x["unit_key"]))
    with _LOCK:
        _CACHE.update({"key": key, "rows": out})
    return out


_NORMALIZE = re.compile(r"[\s★☆※~^!?.,'\"“”‘’()\[\]:;·…ㅎㅋㅠㅜ-]+")


def statement_key(row: dict) -> str:
    """Identical source sentences (ignoring spaces, marks and emoticons) are shown as one row."""
    text = _NORMALIZE.sub("", row.get("statement") or "")
    return text or "unit:" + row["unit_key"]


def grouped(rows: list[dict]) -> list[dict]:
    """One row per lane + identical sentence. A row lists every unit it stands for; a decision is still recorded per
    unit (the screen sends each unit key)."""
    out: dict[tuple, dict] = {}
    for r in rows:
        key = (r["lane"], statement_key(r))
        g = out.get(key)
        if g is None:
            g = out[key] = dict(r) | {"unit_keys": [], "points": list(r["points"]), "products": list(r["products"]),
                                      "member_count": 0, "source_replies": 0,
                                      "source_kinds": {"review": 0, "qna": 0}, "approvable_unit_keys": []}
        g["unit_keys"].append(r["unit_key"])
        if r.get("list_approvable"):
            g["approvable_unit_keys"].append(r["unit_key"])
        g["member_count"] += r["member_count"] or 0
        g["source_replies"] += r["source_replies"] or 0
        for k in ("review", "qna"):
            g["source_kinds"][k] += r["source_kinds"][k]
        g["points"] = g["points"] + [p for p in r["points"] if p not in g["points"]]
        g["products"] = g["products"] + [p for p in r["products"] if p not in g["products"]]
    rows_out = list(out.values())
    for g in rows_out:
        g["list_approvable"] = bool(g["approvable_unit_keys"])
    rows_out.sort(key=lambda g: (LANES.index(g["lane"]), -g["member_count"], g["unit_keys"][0]))
    return rows_out


LIST_OK = "OK"
LIST_NEEDS_DETAIL = "NEEDS_DETAILED_REVIEW"
LIST_NOT_APPROVABLE = "NOT_APPROVABLE"
LIST_NOTE = "목록 승인: 관리자가 지식 검토함 목록에서 확인 항목을 모두 확인하고 승인함"


def list_approvable(triage: dict | None) -> bool:
    return bool(triage and triage.get("payload") and (triage.get("check") or {}).get("ok") is True)


def list_approval_payload(unit: dict, triage: dict | None, lane: str | None) -> dict:
    """The request a list approval sends through the single write path (Owner 2026-12-09: approving from the list
    records every confirmation item of the unit as confirmed by the admin). Units the simple triage sends to the
    detailed review, and units outside the approvable lanes, are not sent."""
    if lane not in (LANE_READY, LANE_CAUTION, LANE_CONFLICT):
        return {"status": LIST_NOT_APPROVABLE}
    if not list_approvable(triage):
        return {"status": LIST_NEEDS_DETAIL, "code": ((triage or {}).get("check") or {}).get("code")}
    conf = triage["confirmations"]
    p = dict(triage["payload"])
    if conf.get("expert_review"):
        p["expert_review"] = {k: True for k in conf["expert_review"]}
    p["risk_review"] = {c: {i: True for i in items} for c, items in (conf.get("risk_review") or {}).items()}
    p["note"] = LIST_NOTE
    # one request per unit version and supersede point: pressing twice stores once
    p["request_id"] = "inbox:" + ca._sha(f"{unit['unit_key']}:{unit['unit_sha256']}:{p.get('supersedes_record_id')}")[:32]
    return {"status": LIST_OK, "payload": p}


ACTION_APPROVE = "APPROVE"
ACTION_EXCLUDE = "EXCLUDE"
ACTION_HOLD = "HOLD"
# Owner 2026-12-09 ("구현 진행"): the admin approves an opened row after reading the whole sentence, the other replies
# and the guide; locked aspects are held and a partial approval is stated in the admin's own words.
ACTION_ADMIN_APPROVE = "ADMIN_APPROVE"
ACTIONS = (ACTION_APPROVE, ACTION_EXCLUDE, ACTION_HOLD, ACTION_ADMIN_APPROVE)
# reasons the inbox offers (subset of the contract's lists, Owner 2026-12-09 stage 1)
INBOX_EXCLUSION_REASONS = ("INCORRECT", "NOT_PRODUCT_KNOWLEDGE", "CUSTOMER_EXPERIENCE_ONLY", "OUTSIDE_SCOPE", "DUPLICATE")
INBOX_HOLD_REASONS = ("EVIDENCE_CONFLICTED", "OWNER_DECISION_REQUIRED", "RISK_REVIEW_PENDING", "CONDITION_UNRESOLVED",
                      "PRODUCT_UNRESOLVED", "EVIDENCE_MISSING")
DECISION_NOTE = {ACTION_EXCLUDE: "검토함 제외", ACTION_HOLD: "검토함 보류", ACTION_ADMIN_APPROVE: "검토함 관리자 승인"}


def decision_payload(ctx: ca.Context, unit: dict, records: list[dict], action: str, reason: str, note: str = "") -> dict:
    """A whole-unit HOLD or EXCLUDED record (no evidence needed by the contract) sent through the single write path.
    Any unit may be held or excluded, whatever its lane (Owner 2026-12-09 stage 1: decide conflicts in the row)."""
    import review_reply_knowledge_simple_review as sr

    if action == ACTION_EXCLUDE and reason not in INBOX_EXCLUSION_REASONS:
        return {"status": "INVALID_REASON"}
    if action == ACTION_HOLD and reason not in INBOX_HOLD_REASONS:
        return {"status": "INVALID_REASON"}
    aspects = list(unit.get("aspects") or [])
    p = {
        "approval_unit_key": unit["unit_key"], "target_kind": ca.TARGET_UNIT, "claim_ref": None,
        "decision": ca.EXCLUDED if action == ACTION_EXCLUDE else ca.HOLD,
        "approved_aspects": [], "held_aspects": aspects if action == ACTION_HOLD else [],
        "excluded_aspects": aspects if action == ACTION_EXCLUDE else [],
        "products": list(unit["products"]), "condition_key": unit["condition_key"],
        "supersedes_record_id": sr._supersedes(unit, records),
        "seen": {"unit_sha256": unit["unit_sha256"], "k2_records_digest_sha256": ctx.digest["sha256"]},
        "note": (DECISION_NOTE[action] + (": " + note.strip() if note and note.strip() else ""))[:500],
    }
    if action == ACTION_EXCLUDE:
        p["exclusion_reason"] = reason
    else:
        p["hold_reason"] = reason
    p["request_id"] = "inbox:" + ca._sha(f"{action}:{reason}:{unit['unit_key']}:{unit['unit_sha256']}:{p['supersedes_record_id']}")[:32]
    return {"status": LIST_OK, "payload": p}


def admin_approval_payload(ctx: ca.Context, unit: dict, records: list[dict], statement: str = "", note: str = "") -> dict:
    """Admin approval of one opened unit through the unchanged contract (dry run first)."""
    import review_reply_knowledge_simple_review as sr

    out = sr.admin_payload(ctx, unit, records, statement)
    if not out["ok"]:
        return {"status": LIST_NOT_APPROVABLE, "code": out["code"], "plan": out["plan"]}
    p = dict(out["payload"])
    p["note"] = (DECISION_NOTE[ACTION_ADMIN_APPROVE] + (": " + note.strip() if note and note.strip() else ""))[:500]
    p["request_id"] = "inbox:" + ca._sha(f"{ACTION_ADMIN_APPROVE}:{unit['unit_key']}:{unit['unit_sha256']}:"
                                         f"{p['supersedes_record_id']}:{statement.strip()}")[:32]
    return {"status": LIST_OK, "payload": p, "plan": out["plan"]}


def admin_plan_view(ctx: ca.Context, unit: dict, records: list[dict]) -> dict:
    """What the opened row's approve button would do: approve as is, approve with the admin's sentence, or why not."""
    import review_reply_knowledge_simple_review as sr

    out = sr.admin_payload(ctx, unit, records, "")
    plan = out["plan"]
    if out["ok"]:
        return plan | {"available": True, "needs_statement": False, "code": None}
    if out["code"] == "APPROVED_STATEMENT_REQUIRED":
        return plan | {"available": True, "needs_statement": True, "code": None}
    return plan | {"available": False, "code": out["code"]}


def reset_cache() -> None:
    with _LOCK:
        _CACHE.update({"key": None, "rows": None})


def lane_counts(rows: list[dict], decisions_known: bool) -> dict:
    counts = {lane: 0 for lane in LANES}
    for r in rows:
        counts[r["lane"]] += 1
    if not decisions_known:
        counts[LANE_DECIDED] = None
    return counts


def _entry(ctx: ca.Context, entry_key: str) -> dict | None:
    for s in ctx.fact_registry["sources"].values():
        for e in s.get("entries") or []:
            if e.get("entry_key") == entry_key:
                return {"entry_key": entry_key, "source_id": s.get("source_id") or s.get("sourceId"),
                        "statement": e.get("statement"), "original_text": e.get("original_text"),
                        "products": e.get("products")}
    return None


def unit_detail(ctx: ca.Context, unit: dict, row: dict, peer_view) -> dict:
    """What the admin needs to decide one unit: the original sentences, the usage guide app entries that differ or
    match, other replies that state another value, and the high-risk expressions found."""
    members = (unit.get("members") or [])[:5]
    excerpts = ca.source_excerpts(ctx.db, members) if members else {}
    originals = [{"kind": "review" if m["knowledge_id"].startswith("rrk:") else "qna",
                  "excerpt": excerpts.get(ca._member_ref(m))} for m in members]
    differing = []
    for c in official_conflicts(ctx, unit):
        for key, values in c["entries"].items():
            e = _entry(ctx, key)
            if e:
                differing.append(e | {"reply_value": c["value"], "guide_values": values})
    matching = []
    for cand in ca.evidence_candidates(ctx, unit):
        if cand.get("usability") != ca.USABLE:
            continue
        e = _entry(ctx, cand["entry_key"])
        if e and not any(d["entry_key"] == e["entry_key"] for d in differing):
            matching.append(e)
        if len(matching) >= 3:
            break
    return {"unit_key": unit["unit_key"], "lane": row["lane"], "points": row["points"], "originals": originals,
            "member_count": len(unit.get("members") or []), "products": list(unit.get("products") or []),
            "values": list(unit.get("values") or []), "result_colors": list(unit.get("result_colors") or []),
            "guide_differs": differing, "guide_related": matching, "other_replies": peer_view(ctx, unit),
            "caution_codes": caution_codes(unit)}
