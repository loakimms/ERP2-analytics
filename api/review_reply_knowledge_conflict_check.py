"""Conflict check for approval units, kept apart from the official / owner evidence link.

A registry CONFLICT_CANDIDATE only says that another unit of the same conflict topic carries a different value. This
module looks at those peers and sorts each one:

- AGREES: no peer value of a shared value aspect differs from the unit's values, or every differing value is written
  in an official guide entry that is usable for the peer's products (an official variant, e.g. a ratio the guide
  gives for another desired color).
- NOT_SUBSTANTIVE: every differing value plays another role in the peer's own sentences, read from the original
  wording next to the number (a window before the next step "48시간 안에", a total "총 4시간", a settling period
  "2~3일 정도 자리를 잡고"). Every occurrence of the value in every peer sentence must show that role.
- SUBSTANTIVE: a differing value used as the same kind of value (e.g. "2시간" against "길게는 3시간").
- UNVERIFIED: the peer cannot be read (no stored sentence, changed reply, unparsed value, non-value aspect only).

The unit status is SUBSTANTIVE if any peer is, else UNVERIFIED if any peer is, else NOT_SUBSTANTIVE (NONE without a
candidate). SUBSTANTIVE and UNVERIFIED both stop the simple flow; only a candidate whose every peer is AGREES or
NOT_SUBSTANTIVE is released. The check never approves anything and never writes.
"""
from __future__ import annotations

import re

import review_reply_knowledge_claim_approval as ca
from review_reply_knowledge_claim_values import henna_duration_ok, value_stated, values_in_text

NONE = "NONE"
NOT_SUBSTANTIVE = "NOT_SUBSTANTIVE"
SUBSTANTIVE = "SUBSTANTIVE"
UNVERIFIED = "UNVERIFIED"
BLOCKING = (SUBSTANTIVE, UNVERIFIED)

PEER_AGREES = "AGREES"

ROLE_INTERVAL_WINDOW = "INTERVAL_WINDOW"
ROLE_TOTAL = "TOTAL"
ROLE_SETTLING = "SETTLING_PERIOD"
ROLE_SAME_KIND = "SAME_KIND"

_UNIT_WORDS = {"HOURS": "시간", "MINUTES": "분", "DAYS": "일", "WEEKS": "주"}
_AFTER_WINDOW = re.compile(r"^\s*(?:정도\s*)?(?:안에|이내|내에|안으로|안쪽)")
_BEFORE_TOTAL = re.compile(r"(?:총|합계|합쳐서|모두\s*합쳐)\s*$")
_AFTER_SETTLING = re.compile(r"^\s*(?:정도\s*)?(?:자리를?\s*잡|자리\s*잡|안정|정착)")
_CONTEXT_BEFORE = 12

_TOPIC_INDEX: dict = {"key": None, "index": None}


def _topic_index(ctx: ca.Context) -> dict[str, list[str]]:
    key = (ctx.registry.get("file_sha256"), id(ctx.registry["units"]), len(ctx.registry["units"]))
    if _TOPIC_INDEX["key"] != key:
        index: dict[str, list[str]] = {}
        for k, u in ctx.registry["units"].items():
            if u.get("conflict_topic_key"):
                index.setdefault(u["conflict_topic_key"], []).append(k)
        _TOPIC_INDEX.update({"key": key, "index": index})
    return _TOPIC_INDEX["index"]


def value_pattern(value: str) -> re.Pattern | None:
    """Surface pattern of a time value such as HOURS=2 or DAYS=2-3; None for anything else (never guessed)."""
    m = re.fullmatch(r"([A-Z]+)=(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?", value or "")
    if not m or m.group(1) not in _UNIT_WORDS:
        return None
    word = _UNIT_WORDS[m.group(1)]
    num = re.escape(m.group(2))
    if m.group(3):
        num += r"\s*[~\-]\s*" + re.escape(m.group(3))
    return re.compile(r"(?<![\d.~\-])" + num + r"\s*" + word)


def value_roles(value: str, texts: list[str]) -> list[str] | None:
    """Role of every occurrence of the value in the texts; None when the value cannot be located."""
    pat = value_pattern(value)
    if pat is None:
        return None
    roles = []
    for t in texts:
        for m in pat.finditer(t):
            before, after = t[max(0, m.start() - _CONTEXT_BEFORE):m.start()], t[m.end():]
            if _AFTER_WINDOW.match(after):
                roles.append(ROLE_INTERVAL_WINDOW)
            elif _BEFORE_TOTAL.search(before):
                roles.append(ROLE_TOTAL)
            elif _AFTER_SETTLING.match(after):
                roles.append(ROLE_SETTLING)
            else:
                roles.append(ROLE_SAME_KIND)
    return roles or None


def _value_aspects(unit: dict) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for v in unit.get("values") or []:
        out.setdefault(ca.value_aspect(unit, v), set()).add(v)
    return out


def _official_values(ctx: ca.Context, peer: dict) -> set[str]:
    """Values written in usable guide entries that apply to the peer as stated: an entry with a required condition
    ("염색이 잘 되지 않는 경우 2~3시간") never sanctions an unconditioned peer value, and the application mode must match."""
    out: set[str] = set()
    mode = str(peer.get("mode") or "").lower()
    for c in ca.evidence_candidates(ctx, peer):
        if c["usability"] != ca.USABLE:
            continue
        _source, entry = ctx.entry(c["source_id"], c["entry_key"])
        if entry is None or entry.get("condition_required") or entry.get("condition_patterns"):
            continue
        modes = {str(m).lower() for m in entry.get("application_modes") or []}
        if modes and mode not in modes and not (entry.get("kind") == "ratio" and modes == {"mixed"} and mode in ("", "unspecified", "unknown")):
            continue
        out |= set(values_in_text(ca._entry_text(entry)))
    return out


def _peer_texts(ctx: ca.Context, peer: dict) -> list[str] | None:
    excerpts = ca.source_excerpts(ctx.db, peer["members"])
    texts = []
    for m in peer["members"]:
        e = excerpts.get(ca._member_ref(m)) or {}
        if e.get("status") != "OK":
            return None
        texts.append(e["text"])
    return texts


def _peer_result(ctx: ca.Context, unit: dict, peer: dict) -> dict:
    mine = _value_aspects(unit)
    theirs = _value_aspects(peer)
    shared = (set(mine) & set(theirs)) & ca.VALUE_ASPECTS
    out = {"unit_key": peer["unit_key"], "values": list(peer.get("values") or []), "differing": []}
    if not shared:
        status = UNVERIFIED if set(unit["aspects"]) & set(peer["aspects"]) else PEER_AGREES
        return out | {"status": status, "basis": "NO_SHARED_VALUE_ASPECT"}
    differing = sorted(v for a in shared for v in theirs[a] if v not in mine[a])
    if ca.is_henna(unit) and ca.is_henna(peer):
        # Owner 2026-12-09: henna time is at least 2 hours, 2-3 hours by person; 2 h vs 3 h is not a conflict
        # Owner 2026-12-09: same day or next day are both right (next day recommended); not an interval conflict
        same_or_next = {"INTERVAL_TERM=SAME_DAY", "INTERVAL_TERM=NEXT_DAY", "INTERVAL_TERM=SAME_DAY+NEXT_DAY",
                        "DAYS=1", "DAYS=2", "DAYS=1-2"}  # Owner 2026-12-09: 1~2일 후 is the same comparison
        if (mine.get("INTERVAL") or set()) and (mine.get("INTERVAL") or set()) <= same_or_next:
            differing = [v for v in differing if not (ca.value_aspect(peer, v) == "INTERVAL" and v in same_or_next)]
        mine_d = mine.get("DURATION") or set()
        if mine_d and all(henna_duration_ok(x) for x in mine_d):
            differing = [v for v in differing if not (ca.value_aspect(peer, v) == "DURATION" and henna_duration_ok(v))]
    if not differing:
        return out | {"status": PEER_AGREES, "basis": "SAME_VALUES"}
    official = _official_values(ctx, peer)
    if all(value_stated(v, official) for v in differing):
        return out | {"status": PEER_AGREES, "basis": "OFFICIAL_VARIANT",
                      "differing": [{"value": v, "roles": None} for v in differing]}
    texts = _peer_texts(ctx, peer)
    if texts is None:
        return out | {"status": UNVERIFIED, "basis": "PEER_SENTENCE_UNREADABLE",
                      "differing": [{"value": v, "roles": None} for v in differing]}
    status = NOT_SUBSTANTIVE
    details = []
    for v in differing:
        roles = value_roles(v, texts)
        details.append({"value": v, "roles": roles})
        if roles is None:
            status = UNVERIFIED if status != SUBSTANTIVE else status
        elif ROLE_SAME_KIND in roles:
            status = SUBSTANTIVE
    return out | {"status": status, "basis": "VALUE_ROLE", "differing": details}


def assess(ctx: ca.Context, unit: dict) -> dict:
    """Conflict status of one unit, independent of any evidence link (cached per context)."""
    if unit.get("conflict_status") != "CONFLICT_CANDIDATE":
        return {"status": NONE, "candidate": False, "peers": []}
    cache = ctx.__dict__.setdefault("_conflict_check_cache", {})
    if unit["unit_key"] in cache:
        return cache[unit["unit_key"]]
    units = ctx.registry["units"]
    peers = [_peer_result(ctx, unit, units[k]) for k in _topic_index(ctx).get(unit.get("conflict_topic_key"), [])
             if k != unit["unit_key"] and k in units]
    statuses = {p["status"] for p in peers}
    if not peers:
        status = UNVERIFIED
    elif SUBSTANTIVE in statuses:
        status = SUBSTANTIVE
    elif UNVERIFIED in statuses:
        status = UNVERIFIED
    else:
        status = NOT_SUBSTANTIVE
    result = {"status": status, "candidate": True, "peers": peers}
    cache[unit["unit_key"]] = result
    return result
