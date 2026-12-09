"""Canonical claim values for Phase 2B claim approval.

One implementation is shared by the offline approval-unit registry builder and the approval validator, so a unit value
and an official guide statement are compared in the same form (e.g. "레드 20% + 브라운 80%" == RED:BROWN=1:4).
Values never carry free text: unrecognised text is replaced by a short hash.
"""
from __future__ import annotations

import hashlib
import math
import re

ASPECT_RATIO = "RATIO"
ASPECT_DURATION = "DURATION"
ASPECT_INTERVAL = "INTERVAL"
ASPECT_AMOUNT = "AMOUNT"
ASPECT_NUMERIC = "NUMERIC"

_UNIT = {
    "시간": "HOURS", "분": "MINUTES", "일": "DAYS", "주": "WEEKS", "개월": "MONTHS", "g": "GRAMS", "그램": "GRAMS",
    "ml": "ML", "봉": "PACKS", "포": "PACKS", "회": "TIMES", "번": "TIMES", "%": "PERCENT",
}
_PREFIX_ASPECT = {
    "HOURS": ASPECT_DURATION, "MINUTES": ASPECT_DURATION,
    "DAYS": ASPECT_INTERVAL, "WEEKS": ASPECT_INTERVAL, "MONTHS": ASPECT_INTERVAL, "INTERVAL_TERM": ASPECT_INTERVAL,
    "GRAMS": ASPECT_AMOUNT, "ML": ASPECT_AMOUNT, "PACKS": ASPECT_AMOUNT,
}
_LABEL = (("레드", "RED"), ("브라운", "BROWN"), ("내추럴", "NATURAL"), ("암라", "AMLA"), ("헤어팩", "HAIRPACK"), ("헤나", "HENNA"))
_TERM = (("SAME_DAY", re.compile(r"당일|같은\s*날")), ("NEXT_DAY", re.compile(r"다음\s*날|익일|하루\s*(?:뒤|후)")))
_PAIR_RE = re.compile(r"([가-힣A-Za-z]*)\s*(\d{1,3})\s*%?\s*(?:[:：대+]|\s)\s*([가-힣A-Za-z]*)\s*(\d{1,3})\s*%?")
_RANGE_RE = re.compile(r"^(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\s*(\S+)$")


def _short(text: str) -> str:
    return "txt:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def _num(x) -> str:
    f = float(x)
    return str(int(f)) if f.is_integer() else str(f)


def _label(text: str) -> str | None:
    for ko, code in _LABEL:
        if ko in (text or ""):
            return code
    return None


def ratio_value(a: int, b: int, la: str | None, lb: str | None) -> str:
    if (la, lb) == ("BROWN", "RED"):
        a, b, la, lb = b, a, "RED", "BROWN"
    g = math.gcd(a, b) or 1
    head = f"{la}:{lb}" if la and lb else "UNLABELED"
    return f"{head}={a // g}:{b // g}"


def _ratio_from_text(text: str) -> str | None:
    m = _PAIR_RE.search(text)
    if not m:
        return None
    return ratio_value(int(m.group(2)), int(m.group(4)), _label(m.group(1)), _label(m.group(3)))


def _quantity(kind_min, kind_max, unit: str) -> str | None:
    code = _UNIT.get(str(unit or "").strip())
    if code is None:
        return None
    lo, hi = _num(kind_min), _num(kind_max if kind_max is not None else kind_min)
    return f"{code}={lo}" if lo == hi else f"{code}={lo}-{hi}"


def _term(text: str) -> str:
    found = [code for code, rx in _TERM if rx.search(text or "")]
    return "INTERVAL_TERM=" + ("+".join(found) if found else _short(str(text)))


def canonical_value(v) -> str:
    if isinstance(v, dict):
        kind = str(v.get("kind") or "")
        text = str(v.get("text") or "")
        if kind == "RATIO":
            return _ratio_from_text(text) or "RATIO=" + _short(text)
        if kind == "INTERVAL_TERM":
            return _term(text)
        if v.get("min") is not None:
            q = _quantity(v.get("min"), v.get("max"), v.get("unit"))
            if q:
                return q
        return f"{kind or 'VALUE'}={_short(text)}"
    s = str(v)
    if re.match(r"^(?:[A-Z]+:[A-Z]+|UNLABELED)=\d+:\d+$", s) or re.match(r"^HOURS=\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?$", s):
        return s
    head, _, tail = s.partition("=")
    if head == "INTERVAL_TERM":
        return _term(tail)
    if head in ("AMOUNT", "RANGE", "INTERVAL", "VALUE"):
        m = _RANGE_RE.match(tail)
        if m:
            q = _quantity(m.group(1), m.group(2), m.group(3))
            if q:
                return q
    if s.startswith("RATIO:"):
        return _ratio_from_text(s[6:]) or "RATIO=" + _short(s)
    return _short(s) if len(s) > 40 or re.search(r"[가-힣]", s) else s


def value_aspect(value: str) -> str:
    head = value.split("=", 1)[0]
    if ":" in head or head in ("UNLABELED", "RATIO"):
        return ASPECT_RATIO
    return _PREFIX_ASPECT.get(head, ASPECT_NUMERIC)


def values_in_text(text: str) -> set[str]:
    """Canonical values an official statement states, for evidence-value matching."""
    out: set[str] = set()
    t = str(text or "")
    for m in re.finditer(r"(레드|브라운|내추럴|암라|헤어팩|헤나)\s*(\d{1,3})\s*%\s*\+?\s*(레드|브라운|내추럴|암라|헤어팩|헤나)\s*(\d{1,3})\s*%", t):
        out.add(ratio_value(int(m.group(2)), int(m.group(4)), _label(m.group(1)), _label(m.group(3))))
    for m in re.finditer(r"(레드|브라운|내추럴|암라)\s*(\d{1,3})\s*[:：대]\s*(레드|브라운|내추럴|암라)\s*(\d{1,3})", t):
        out.add(ratio_value(int(m.group(2)), int(m.group(4)), _label(m.group(1)), _label(m.group(3))))
    if re.search(r"레드\s*100\s*%", t):
        out.add("RED:BROWN=1:0")
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(?:~|-|∼)\s*(\d+(?:\.\d+)?)\s*(시간|분|일|주|개월|g|ml)", t):
        q = _quantity(m.group(1), m.group(2), m.group(3))
        if q:
            out.add(q)
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(시간|분|일|주|개월|g|ml)", t):
        q = _quantity(m.group(1), m.group(1), m.group(2))
        if q:
            out.add(q)
    for code, rx in _TERM:
        if rx.search(t):
            out.add(f"INTERVAL_TERM={code}")
    return out


# Owner 2026-12-09 (docs/sujata-ai-knowledge/OWNER_DECISION_COLOR_MIXING_20261209.md, 사용 시간): henna waiting time
# is not fixed; it is at least 2 hours and 2-3 hours depending on the person. Such a duration is the guide's 2 hours,
# not another value.
HENNA_DURATION_MIN_HOURS = 2.0
HENNA_DURATION_MAX_HOURS = 3.0


def henna_duration_ok(value: str) -> bool:
    m = re.match(r"^HOURS=(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?$", str(value or ""))
    if not m:
        return False
    lo = float(m.group(1))
    hi = float(m.group(2)) if m.group(2) else lo
    return HENNA_DURATION_MIN_HOURS <= lo <= hi <= HENNA_DURATION_MAX_HOURS


def value_stated(value: str, stated: set[str]) -> bool:
    if value in stated:
        return True
    if value.startswith("INTERVAL_TERM="):
        parts = value.split("=", 1)[1].split("+")
        return all(f"INTERVAL_TERM={p}" in stated for p in parts)
    return False
