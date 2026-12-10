"""Knowledge page overview (Owner 2026-12-10, after OPC-20261210-CONFLICTS).

Reply knowledge is excluded from approval, so the page now leads with what the AI actually uses: the confirmed guide
units (official usage guide + owner decisions), then the conflict topics and how each was decided. Read-only: nothing
here writes, and the confirmed list is the same set the reply generator loads.
"""

from __future__ import annotations

import json
from pathlib import Path

import review_reply_generation_v3 as v3

# Conflict-lane claim types -> the owner question that settled them (docs/sujata-ai-knowledge/
# OWNER_DECISION_QUESTIONS_CONFLICT_20261210.md). EXCHANGE_RETURN needs no decision: each case goes to the C/S center.
DECISION_TOPICS: tuple[dict, ...] = (
    {"claim_type": "MIXING_RATIO", "label": "레드·브라운 비율", "question": "Q1", "record": "OPC-20261210-CONFLICTS",
     "decision": "레드 3 : 브라운 7을 공식 비율로 추가(붉은기가 살짝 있는 자연스러운 갈색)"},
    {"claim_type": "COLOR_RESULT", "label": "결과 색상", "question": "Q2", "record": "OPC-20261210-CONFLICTS",
     "decision": "흰머리에 브라운만 쓰면 연한 갈색 정도, 검은머리는 색 변화가 거의 없음, 검정색은 안 되고 진한 갈색까지"},
    {"claim_type": "USAGE_DURATION", "label": "사용 시간", "question": "Q3", "record": "OPC-20261210-CONFLICTS",
     "decision": "레드·브라운은 3시간 넘게 두지 않음, 암라·내추럴은 40분~1시간, 호호바 오일 사용 예시는 쓰지 않음"},
    {"claim_type": "USAGE_INTERVAL", "label": "사용 간격", "question": "Q4", "record": "OPC-20261210-CONFLICTS",
     "decision": "펌 전후 2~3주, 레드 후 브라운은 당일 또는 다음 날, 다시 염색은 보통 2~6주(개인차)"},
    {"claim_type": "SAFETY_CAUTION", "label": "안전 주의(패치 테스트·임산부)", "question": "Q5", "record": "OPC-20261210-CONFLICTS",
     "decision": "패치 테스트 48시간, 패치 테스트 제공·알레르기가 있으면 미개봉 상품 반품"},
    {"claim_type": "STORAGE", "label": "보관(레드 숙성·남은 반죽)", "question": "Q6", "record": "OPC-20261210-CONFLICTS",
     "decision": "레드 숙성 실온 1~3시간·냉장 8~12시간(권장), 남은 반죽은 냉동 보관 후 실온에서 해동"},
    {"claim_type": "EXCHANGE_RETURN", "label": "교환·반품", "question": None, "record": None,
     "decision": "결정 불필요: 건마다 고객센터에서 개별 상담"},
)

# Fact type -> screen group. Order is the screen order.
FACT_GROUPS: tuple[tuple[str, str, frozenset], ...] = (
    ("ratio", "비율·배합", frozenset({"RATIO", "MIXED_APPLICATION", "MIXING_RULE", "SEQUENTIAL_APPLICATION"})),
    ("color", "결과 색상", frozenset({"COLOR_RESULT", "VARIABILITY_PRINCIPLE"})),
    ("duration", "사용 시간", frozenset({"STANDARD_DURATION", "CONDITIONAL_DURATION_ADJUSTMENT"})),
    ("interval", "사용 간격", frozenset({"USAGE_INTERVAL"})),
    ("method", "사용 방법", frozenset({"PROCEDURE_STEP", "PROCEDURE_ORDER", "RINSE", "APPLICATION_TIP", "USAGE_AMOUNT",
                                    "COMPANION_USAGE", "RECOMMENDATION"})),
    ("caution", "주의·안전", frozenset({"CAUTION", "CONDITION", "SKIN_STAINING", "LIMITATION", "RESTRICTION",
                                    "APPLICABILITY_CONDITION"})),
    ("storage", "보관", frozenset({"STORAGE"})),
    ("product", "제품·원료", frozenset({"PRODUCT_DESCRIPTION", "INGREDIENT_COMPOSITION", "CERTIFICATION"})),
    ("service", "운영 안내", frozenset({"SERVICE_POLICY"})),
)
OTHER_GROUP = ("other", "기타")


def _group_of(fact_type: str | None) -> tuple[str, str]:
    for key, label, types in FACT_GROUPS:
        if fact_type in types:
            return key, label
    return OTHER_GROUP


def _raw_units(path: Path) -> dict[str, dict]:
    """unitKey -> {record, source_kind, status} from the guide file itself."""
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for source in data.get("sources") or []:
        conf = source.get("confirmation") or {}
        source_record = conf.get("recordId") or source.get("sourceVersion")
        operator = str(source.get("authorityClass") or "").startswith("OPERATOR_CONFIRMED")
        for unit in source.get("units") or []:
            out[str(unit.get("unitKey"))] = {
                "record": unit.get("applicabilityRecord") or (source_record if operator else None),
                "source_kind": "OWNER_DECISION" if operator else "OFFICIAL_GUIDE",
                "status": unit.get("applicabilityStatus"),
                "text": unit.get("originalText"),
                "products": unit.get("products") or [],
                "fact_type": unit.get("factType"),
                "basis": unit.get("applicabilityBasis"),
            }
    return out


def confirmed_overview(path: Path = v3.GUIDE_PATH) -> dict:
    units = v3.load_guide_units(path)
    raw = _raw_units(path)
    facts = []
    for u in units:
        meta = raw.get(u["unit_key"], {})
        key, label = _group_of(u["fact_type"])
        facts.append({"unit_key": u["unit_key"], "fact_type": u["fact_type"], "group": key, "group_label": label,
                      "text": u["text"], "products": list(u["products"]), "official": bool(u["official"]),
                      "source_kind": meta.get("source_kind") or "OFFICIAL_GUIDE", "record": meta.get("record")})
    used = {u["unit_key"] for u in units}
    held = [{"unit_key": k, "text": m["text"], "products": m["products"], "status": m["status"], "basis": m["basis"],
             "group": _group_of(m["fact_type"])[0], "group_label": _group_of(m["fact_type"])[1]}
            for k, m in raw.items() if k not in used and m["status"] in v3.GUIDE_UNIT_HOLD_STATUSES]
    order = [g[0] for g in FACT_GROUPS] + [OTHER_GROUP[0]]
    groups = []
    for key in order:
        items = [f for f in facts if f["group"] == key]
        if items:
            groups.append({"group": key, "label": items[0]["group_label"], "count": len(items)})
    with path.open("rb") as fh:
        import hashlib

        sha = hashlib.sha256(fh.read()).hexdigest()
    return {"facts": facts, "groups": groups, "held": held, "guide_sha256": sha}


def decision_topics(conflict_rows: list[dict], grouped_rows: list[dict]) -> list[dict]:
    """Conflict-lane counts per topic (units, sentences, source replies) with the owner decision that settled it."""
    out = []
    known = {t["claim_type"] for t in DECISION_TOPICS}
    for topic in DECISION_TOPICS:
        ct = topic["claim_type"]
        units = [r for r in conflict_rows if r.get("claim_type") == ct]
        sentences = [g for g in grouped_rows if g.get("claim_type") == ct]
        out.append(topic | {
            "units": len(units), "sentences": len(sentences),
            "source_replies": sum(int(g.get("source_replies") or 0) for g in sentences),
            "status": "DECIDED" if topic["record"] else "NO_DECISION_NEEDED",
        })
    rest = [r for r in conflict_rows if r.get("claim_type") not in known]
    if rest:
        sentences = [g for g in grouped_rows if g.get("claim_type") not in known]
        out.append({"claim_type": "OTHER", "label": "기타", "question": None, "record": None, "decision": None,
                    "units": len(rest), "sentences": len(sentences),
                    "source_replies": sum(int(g.get("source_replies") or 0) for g in sentences), "status": "OPEN"})
    return out
