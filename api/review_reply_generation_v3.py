"""Review reply generation v3 and the server-side auto-post gate.

- Prompt: official usage guide (product facts) + up to 3 similar past review/reply pairs
  written by people (style and response structure only, never product facts).
- Post-generation QA: existing check_reply_policy + sentiment misread, glyph, efficacy and
  compensation checks.
- Auto-post gate: 4~5 stars, non-sensitive, recent approved v3 draft, QA PASS.
  The seller-center reply check happens at submit time (see interpret_seller_center_probe).

Pure functions only: no DB access and no network calls. Callers persist results.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from review_reply_knowledge import AUTHORSHIP_HUMAN_CONFIRMED, AUTHORSHIP_LIKELY_HUMAN, retrieve
from review_reply_safety_conditions import (
    FINDING_SELF_JUDGMENT,
    _has_symptom,
    assess_stop_guidance,
    narrows_stop_condition,
)
from review_reply_policy_qa import (
    RULE_AI_SIGNATURE_PHRASE,
    RULE_PURCHASE_PRESSURE_CLOSING,
    check_reply_policy,
)

PROMPT_VERSION = "review_reply_v3"
GUIDE_PATH = Path(__file__).resolve().parent / "review_reply_knowledge_sources" / "official_usage_guide_v2.json"
# Registered for review, but never given to either model (neither as a fact nor as an operating rule).
GUIDE_UNIT_HOLD_STATUSES = frozenset({"HOLD_UNRESOLVED"})

MAX_HUMAN_EXAMPLES = 3
RETRIEVE_TOP_K = 40
EXAMPLE_AUTHORSHIP_ORDER = (AUTHORSHIP_HUMAN_CONFIRMED, AUTHORSHIP_LIKELY_HUMAN)
EXAMPLE_EXCLUDED_POLICY_RULES = {RULE_AI_SIGNATURE_PHRASE, RULE_PURCHASE_PRESSURE_CLOSING}

AUTO_POST_MIN_RATING = 4.0
AUTO_POST_MAX_DRAFT_AGE_DAYS = 7
DAILY_DRAFT_LOOKBACK_DAYS = 3

ROUTE_AUTO_POST_CANDIDATE = "AUTO_POST_CANDIDATE"
ROUTE_ADMIN_REVIEW = "ADMIN_REVIEW"
ROUTE_ADMIN_DIRECT = "ADMIN_DIRECT"

SELLER_CENTER_REPLIED = "replied"
SELLER_CENTER_NOT_REPLIED = "not_replied"
SELLER_CENTER_UNKNOWN = "unknown"

AUTO_POST_BLOCKER_LABELS: dict[str, str] = {
    "rating_requires_admin_review": "3점 리뷰는 관리자 검토 후 개별 게시 대상입니다.",
    "rating_requires_admin_direct": "1~2점 또는 평점 미상 리뷰는 관리자가 직접 처리합니다.",
    "sensitive_review": "피부 이상·알레르기·두통 등 신체 반응·임신·수유·탈모·모발 숱·환불·분쟁·심각한 불만 리뷰는 자동 게시에서 제외합니다.",
    "draft_not_v3": "v3 경로로 생성한 초안만 자동 게시 대상입니다(기존 초안 제외).",
    "draft_older_than_7d": "최근 7일 이내에 생성한 초안만 자동 게시 대상입니다.",
    "draft_not_approved": "승인된 초안만 게시할 수 있습니다.",
    "draft_already_published": "이미 게시 기록이 있는 초안입니다.",
    "quality_check_failed": "답글 품질 검사를 통과하지 못했습니다.",
    "review_already_replied": "판매자센터에 이미 답글이 있습니다.",
    "seller_center_reply_check_failed": "판매자센터 답글 존재 여부를 확인하지 못해 게시하지 않았습니다.",
    "safety_stop_condition_narrowed": "피부 이상 시 '즉시 사용 중단' 안내를 '계속되면·심해지면·일시적이 아니면' 같은 조건으로 좁힌 문구가 있어 게시하지 않았습니다. 이상이 있으면 즉시 중단, 증상이 계속되면 전문의 상담으로 고친 뒤 게시하세요.",
    "ai_review_not_passed": "현재 답글 본문에 대한 AI 검수 PASS 기록이 없어 자동 게시하지 않았습니다.",
    "knowledge_review_version_missing": "AI 검수 당시 지식 릴리스 기록이 없는 초안이라 자동 게시하지 않았습니다. 재검수 또는 관리자 확인이 필요합니다.",
    "knowledge_review_release_mismatch": "AI 검수 당시 지식 릴리스가 현재 활성 릴리스와 달라 자동 게시하지 않았습니다. 재검수 또는 관리자 확인이 필요합니다.",
    "knowledge_review_before_activation": "현재 지식 릴리스 활성화 이전의 AI 검수라 자동 게시하지 않았습니다. 재검수 또는 관리자 확인이 필요합니다.",
}

GUIDE_PRODUCT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("헤나", ("레드 헤나", "브라운 헤나")),
    ("헤어팩", ("헤어팩",)),
    ("허브팩", ("헤어팩",)),
    ("호호바", ("호호바 오일",)),
    ("샴푸", ("맥주효모 샴푸",)),
)

# Company main line; publishing it in a reply is intended.
COMPANY_PHONE_NUMBER = "02-455-1991"
CS_CENTER_HOURS = "오전 9시~오후 6시"

SYSTEM_PROMPT = (
    "너는 수자타 스마트스토어의 리뷰 답글 담당자다. 실제 사람 담당자가 쓰듯 자연스럽고 정중한 한국어로 답글 본문만 작성한다.\n"
    "작성 원칙:\n"
    "1) 먼저 고객의 감정(만족·불만·중립)과 핵심 내용을 정확히 파악한다. 불만이나 아쉬움(예: 색이 너무 진하다, 너무 오렌지색이다, 효과를 모르겠다)을 만족이나 칭찬으로 바꿔 읽지 않는다.\n"
    "2) 리뷰에 실제로 적힌 경험·고민·질문에만 답한다. 리뷰에 없는 경험이나 사실을 지어내지 않는다.\n"
    "3) 질문이나 사용법 문제가 있을 때만 [공식 사용가이드]로 정확히 안내한다. 가이드의 제품·조건·시간·비율을 바꾸지 않고, 가이드에 없는 사용법·수치·효능은 쓰지 않는다. 다른 제품의 사용법을 섞지 않는다.\n"
    "4) [과거 답글 사례]는 인사·공감·설명 순서와 말투만 참고한다. 사례 속 제품 설명·효능·수치는 확인된 사실이 아니므로 사용하지 않고, 문장을 그대로 복사하지 않는다.\n"
    "5) 고객이 재구매를 말하지 않았다면 재구매·다음 구매를 권하지 않는다. '재구매 언제든 환영' 같은 상투 문구를 쓰지 않는다.\n"
    "6) '궁금한 점이 있으면 언제든 문의' 같은 안내는 고객이 질문했거나 문제가 해결되지 않았을 때만 한 번 쓴다. 만족 후기에는 쓰지 않는다.\n"
    "   공식 사용가이드로 답할 수 있는 질문은 직접 짧게 답하고 고객센터는 안내하지 않는다. 만족 후기에도 고객센터를 안내하지 않는다. "
    f"염색 결과 불만·예상과 다른 색·복잡한 모발 상태처럼 고객별 판단이 필요한 경우에만 일반 안내 뒤에 고객센터({COMPANY_PHONE_NUMBER}) 전문 상담원 연결을 자연스럽게 안내하고, 추측해서 길게 설명하지 않는다. "
    f"고객센터를 안내할 때는 대표번호({COMPANY_PHONE_NUMBER})를 반드시 함께 쓴다.\n"
    "7) 피부 이상·가려움·따가움·알레르기·부작용은 사용 중단과 피부 상태 확인(필요하면 전문의 상담)을 먼저 안내하고 원인을 단정하지 않는다. 테스트를 하지 않았다거나 사용법이 틀렸다는 식으로 고객 탓을 하지 않고, 보상·환불·교환 약속을 하지 않는다.\n"
    "8) 탈모 예방·개선이나 빠지는 모발 수 감소 같은 의학적 효능을 주장하거나 단정하지 않는다. 고객이 탈모를 말하면 공감하거나 상담을 안내하되 효과를 확인해 주지 않는다.\n"
    "9) 첫인사와 끝인사를 포함해 전체 3~5문장으로 쓴다. 구성은 인사와 감사 1문장, 리뷰 내용에 대한 공감·답변 1~2문장, 필요할 때만 안내 1문장, 끝인사 1문장이다. "
    "끝인사에 '감사합니다'와 '좋은 하루 되세요'를 함께 쓰지 않는다. 과장된 감탄이나 같은 표현의 반복을 피한다.\n"
    "10) 고객이 말하지 않은 효능·안전성(예: 천연 성분이라 안전, 독소 제거)을 덧붙이지 않고, 리뷰에 없는 고객의 피부·모발·건강 상태를 추측하지 않는다. "
    "모발·두피 표현은 [사람 검수 확정 작성 기준]의 승인 표현만, 고객이 그 모발·두피 상태나 경험을 실제로 말했을 때 바꾸거나 넓히지 않고 단정 없이 쓴다. "
    "고객이 모발·두피를 말했다는 이유만으로 다른 효능을 덧붙이지 않는다.\n"
    "11) 옵션명·구성만 적힌 리뷰에는 만족·사용 경험을 지어내지 말고 구매 감사와 짧은 인사만 쓴다.\n"
    "12) 천연 헤나의 시간·비율·색상 기준은 권장 기준점이다. 결과를 보장하지 않고, 고객이 밝힌 다른 사용 경험을 틀렸다고 하지 않는다.\n"
    "13) 리뷰는 고객의 목소리이고 답글은 수자타의 공식 응대다. 고객이 효능·질환·사용법을 말했다고 감사 한 줄로 피하지 말고 리뷰 내용에 맞게 답한다. "
    "고객 경험에는 공감하되 의미를 바꾸지 않는다: 고객의 추측을 제품 사실로, 들은 이야기를 직접 경험으로, 개인의 효과를 모든 사용자의 효과로, "
    "고객의 추천(질환 언급 포함)을 수자타의 공식 효능·추천으로 바꾸지 않는다. "
    "(예: '두피염 있는 분께 추천해요' → '직접 사용하신 경험과 의견을 남겨주셔서 감사합니다'는 가능, '두피염이 있는 분들에게도 효과적인 제품입니다'는 금지)\n"
    "14) 고객이 사용법·배합·시간·제품 특성을 잘못 알고 있거나 앞으로 가이드와 다른 방법을 쓰겠다고 하면, 그 방법을 '좋다'고 동조하거나 권하지 않는다. "
    "필요하면 [공식 사용가이드]의 관련 기준과 개인차를 부드럽게 안내하고, 가이드에 답이 없으면 추측하지 말고 고객센터 상담을 안내한다. 고객이 이미 해 본 경험은 존중한다.\n"
    "15) 가이드에 있는 사용법(단독 사용·사용 시간 등)은 그 방법을 쓸 때의 기준일 뿐, 지금 이 고객에게 권할 근거나 원하는 색의 보장이 아니다. "
    "고객이 겪은 결과·원하는 색·안 하겠다고 한 것을 먼저 본다. 고객이 하지 않겠다고 한 방법은 '원하시면·필요하시면' 같은 조건을 붙여서도 다시 권하거나 안내하지 않는다. "
    "그 방법을 고객이 직접 물었을 때만 공식 기준으로 설명하고, 고객이 잘못 알고 있는 사실은 공식 기준으로 바로잡는다. "
    "그 밖에 고객이 겪은 문제에 가이드가 다른 방법을 안내하면 그 기준을 안내한다.\n"
    "작성 순서: 고객이 실제로 말한 내용 이해 → 감정·질문·불편 파악 → 공감할 부분 구분 → 잘못된 정보·사용법이 있으면 공식 기준으로 교정 → 근거 없는 새 효능·안전 주장 없이 작성. "
    "[사람 검수 확정 작성 기준]을 함께 따른다."
)


class GenerationV3Error(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _collapse(text: object) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


# ---------------------------------------------------------------- official guide

_GUIDE_CACHE: dict[str, object] = {"key": None, "units": None}

# Applicability gate over the official units.
#   OFF          REVIEW_REPLY_KNOWLEDGE_GATE is not "on": units exactly as loaded.
#   ACTIVE       flag on + valid operational release pinned to the running guide file + the operational DB decision
#                records registered by the API (register_knowledge_gate_records) match the release.
#   FAIL_CLOSED  flag on and anything above fails: load_guide_units raises, so generation fails and AI review is
#                UNAVAILABLE, and knowledge_gate_auto_post_blocker() stops auto-post. Never falls back to the
#                unfiltered guide.
KNOWLEDGE_GATE_ENV = "REVIEW_REPLY_KNOWLEDGE_GATE"
KNOWLEDGE_GATE_RELEASE_ENV = "REVIEW_REPLY_KNOWLEDGE_RELEASE_PATH"
KNOWLEDGE_GATE_SCHEMA = "review_reply_knowledge_gate_release_v1"
KNOWLEDGE_GATE_STATUS = "OPERATIONAL_APPROVED"
KNOWLEDGE_GATE_BLOCKING = frozenset({"REVOKED", "HOLD", "EXCLUDED"})
KNOWLEDGE_GATE_CONFLICTED = "APPLICABILITY_CONFLICTED"
KNOWLEDGE_GATE_FAIL_CLOSED_CODE = "knowledge_gate_fail_closed"
KNOWLEDGE_GATE_REVIEW_MARKER_RE = re.compile(r" \[kgr=([^\]\s]+)\]$")
KNOWLEDGE_GATE_APPLICABILITY_FIELDS = (
    "applicability_id", "request_id", "supersedes_record_id", "source_id", "entry_key", "entry_content_sha256",
    "decision", "products_json", "condition", "created_at",
)
KNOWLEDGE_GATE_POLICY_FIELDS = (
    "decision_id", "request_id", "supersedes_record_id", "question_id", "question_sha256", "decision",
    "products_json", "issue_ids_json", "condition_key", "exceptions_json", "linked_refs_json", "created_at",
)
_GATE_CACHE: dict[str, object] = {"key": None, "state": None}
_GATE_DB_RECORDS: dict[str, dict | None] = {"applicability": None, "policy": None}


def _gate_canon(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _gate_ts(value: object) -> str:
    if isinstance(value, datetime):
        dt = value
    else:
        # Postgres JSON trims trailing microsecond zeros; Python < 3.11 fromisoformat needs 3 or 6 digits.
        m = re.match(r"^(.*T\d\d:\d\d:\d\d)(?:\.(\d+))?(.*)$", str(value or "").strip())
        if not m:
            raise ValueError("timestamp")
        dt = datetime.fromisoformat(f"{m.group(1)}.{(m.group(2) or '').ljust(6, '0')[:6]}{m.group(3)}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def knowledge_records_digest(records: list, fields: tuple[str, ...]) -> dict:
    """Source-independent fingerprint of decision rows (ORM objects or dicts), shared by release build and runtime."""
    rows = []
    for r in records:
        get = r.get if isinstance(r, dict) else (lambda k, r=r: getattr(r, k, None))
        rows.append([_gate_ts(get(f)) if f == "created_at" else get(f) for f in fields])
    rows.sort(key=lambda x: str(x[0]))
    return {"count": len(rows), "sha256": hashlib.sha256(_gate_canon(rows)).hexdigest(),
            "through": max((x[-1] for x in rows), default=None)}


def register_knowledge_gate_records(applicability: list | None, policy: list | None = None) -> None:
    """The API passes the operational DB rows before using the guide. None means the table is unreadable/absent."""
    _GATE_DB_RECORDS["applicability"] = None if applicability is None else knowledge_records_digest(applicability, KNOWLEDGE_GATE_APPLICABILITY_FIELDS)
    _GATE_DB_RECORDS["policy"] = None if policy is None else knowledge_records_digest(policy, KNOWLEDGE_GATE_POLICY_FIELDS)


def knowledge_gate_enabled() -> bool:
    return str(os.getenv(KNOWLEDGE_GATE_ENV) or "").strip().lower() == "on"


def _gate_refused(reason: str) -> dict:
    return {"active": False, "mode": "FAIL_CLOSED", "reason": reason, "release_id": None}


def knowledge_gate_state(path: Path = GUIDE_PATH, base_units: list[dict] | None = None) -> dict:
    if not knowledge_gate_enabled():
        return {"active": False, "mode": "OFF", "reason": "FLAG_OFF", "release_id": None}
    release_path = Path(str(os.getenv(KNOWLEDGE_GATE_RELEASE_ENV) or "").strip() or "/nonexistent")
    try:
        rstat, gstat = release_path.stat(), path.stat()
    except OSError:
        return _gate_refused("RELEASE_MISSING")
    key = (str(release_path), rstat.st_mtime_ns, rstat.st_size, str(path), gstat.st_mtime_ns, gstat.st_size,
           json.dumps(_GATE_DB_RECORDS, sort_keys=True))
    if _GATE_CACHE["key"] == key and _GATE_CACHE["state"] is not None:
        return _GATE_CACHE["state"]  # type: ignore[return-value]
    state = _validate_gate_release(release_path, path, base_units if base_units is not None else _load_base_guide_units(path))
    _GATE_CACHE["key"], _GATE_CACHE["state"] = key, state
    return state


def knowledge_gate_status(path: Path = GUIDE_PATH) -> dict:
    """Never raises; for version strings, auto-post and admin display."""
    try:
        state = knowledge_gate_state(path)
    except Exception as exc:
        state = _gate_refused(f"STATE_ERROR:{type(exc).__name__}")
    return {k: v for k, v in state.items() if k != "units"}


def knowledge_gate_auto_post_blocker(path: Path = GUIDE_PATH) -> str | None:
    state = knowledge_gate_status(path)
    return f"{KNOWLEDGE_GATE_FAIL_CLOSED_CODE}:{state['reason']}" if state["mode"] == "FAIL_CLOSED" else None


def knowledge_gate_release_marker(path: Path = GUIDE_PATH) -> str:
    """Identity of the release an AI review ran under; empty unless ACTIVE."""
    state = knowledge_gate_status(path)
    return f"{state['release_id']}@{state['body_sha256'][:16]}" if state["mode"] == "ACTIVE" else ""


def ai_review_release_marker(source: object) -> str | None:
    m = KNOWLEDGE_GATE_REVIEW_MARKER_RE.search(str(source or ""))
    return m.group(1) if m else None


def knowledge_gate_review_blocker(source: object, reviewed_at: datetime | None, path: Path = GUIDE_PATH) -> str | None:
    """Shared auto-post contract for an AI review PASS (daily auto-post, retry, bulk submit). OFF: never blocks."""
    if not knowledge_gate_enabled():
        return None
    state = knowledge_gate_status(path)
    if state["mode"] != "ACTIVE":
        return f"{KNOWLEDGE_GATE_FAIL_CLOSED_CODE}:{state['reason']}"
    marker = ai_review_release_marker(source)
    if not marker:
        return "knowledge_review_version_missing"
    if marker != f"{state['release_id']}@{state['body_sha256'][:16]}":
        return "knowledge_review_release_mismatch"
    cutoff = datetime.fromisoformat(state["activated_at"].replace("Z", "+00:00"))
    if not isinstance(reviewed_at, datetime) or reviewed_at.tzinfo is None or reviewed_at < cutoff:
        return "knowledge_review_before_activation"
    return None


def knowledge_gate_version_tag(path: Path = GUIDE_PATH) -> str:
    state = knowledge_gate_status(path)
    if state["mode"] == "OFF":
        return ""
    if state["mode"] == "FAIL_CLOSED":
        return f"gate=FAIL_CLOSED:{state['reason']}"
    return f"gate={state['release_id']}:{state['body_sha256'][:12]}"


def _validate_gate_release(release_path: Path, guide_path: Path, base_units: list[dict]) -> dict:
    try:
        doc = json.loads(release_path.read_text(encoding="utf-8"))
        body = doc["body"]
    except (OSError, ValueError, KeyError, TypeError):
        return _gate_refused("RELEASE_UNREADABLE")
    if not isinstance(body, dict) or body.get("schema") != KNOWLEDGE_GATE_SCHEMA:
        return _gate_refused("SCHEMA_MISMATCH")
    if hashlib.sha256(_gate_canon(body)).hexdigest() != doc.get("body_sha256"):
        return _gate_refused("BODY_SHA_MISMATCH")
    if body.get("status") != KNOWLEDGE_GATE_STATUS:
        return _gate_refused("STATUS_NOT_OPERATIONAL")
    if body.get("guide_sha256") != hashlib.sha256(guide_path.read_bytes()).hexdigest():
        return _gate_refused("GUIDE_SHA_MISMATCH")
    if not isinstance(body.get("decision_record_count"), int) or body["decision_record_count"] <= 0:
        return _gate_refused("NO_OPERATIONAL_DECISIONS")
    units = body.get("units")
    if not isinstance(units, dict) or set(units) != {u["unit_key"] for u in base_units}:
        return _gate_refused("UNIT_COVERAGE_MISMATCH")
    for u in base_units:
        scope = units[u["unit_key"]].get("products")
        if not isinstance(scope, dict) or not set(scope) <= set(u["products"]):
            return _gate_refused("UNIT_PRODUCTS_MISMATCH")
        if any(not isinstance(v, dict) or not isinstance(v.get("state"), str) for v in scope.values()):
            return _gate_refused("UNIT_STATE_INVALID")
    release_id = body.get("release_id")
    if not isinstance(release_id, str) or not release_id.startswith("kgr_"):
        return _gate_refused("RELEASE_ID_INVALID")
    activation = body.get("activation")
    try:
        activated_at = _gate_ts(activation["approved_at"])
        if not str(activation.get("approval_ref") or "").strip() or not str(activation.get("approved_by_role") or "").strip():
            raise ValueError("activation")
    except (TypeError, KeyError, ValueError):
        return _gate_refused("ACTIVATION_MISSING")
    db_app = _GATE_DB_RECORDS["applicability"]
    if db_app is None:
        return _gate_refused("DB_RECORDS_UNVERIFIED")
    if (db_app["count"], db_app["sha256"], db_app["through"]) != (
        body["decision_record_count"], body.get("decision_records_sha256"), body.get("decisions_through")
    ):
        return _gate_refused("DB_RECORDS_MISMATCH")
    policy_count = body.get("policy_decision_count")
    db_pol = _GATE_DB_RECORDS["policy"]
    if not isinstance(policy_count, int) or policy_count < 0:
        return _gate_refused("POLICY_RECORDS_MISMATCH")
    if policy_count > 0 and (db_pol is None or (db_pol["count"], db_pol["sha256"]) != (policy_count, body.get("policy_decisions_sha256"))):
        return _gate_refused("POLICY_RECORDS_MISMATCH")
    if policy_count == 0 and db_pol is not None and db_pol["count"] > 0:
        return _gate_refused("POLICY_RECORDS_MISMATCH")
    return {"active": True, "mode": "ACTIVE", "reason": "ACTIVE", "release_id": release_id, "body_sha256": doc["body_sha256"],
            "guide_sha256": body["guide_sha256"], "decisions_through": body.get("decisions_through"),
            "activated_at": activated_at, "units": units}


def apply_knowledge_gate(units: list[dict], gate: dict) -> list[dict]:
    """Drops only products whose state is REVOKED/HOLD/EXCLUDED; undecided official units stay. Adds `scope`
    (product -> display condition) and `basis` (product -> release state) for the prompt label; every other unit
    field is unchanged."""
    out = []
    for u in units:
        rel = gate["units"][u["unit_key"]]
        scope = rel.get("products") or {}
        keep = [p for p in u["products"] if (scope.get(p) or {}).get("state") not in KNOWLEDGE_GATE_BLOCKING]
        if not keep:
            continue
        out.append({**u, "products": keep, "scope": {p: (scope.get(p) or {}).get("condition") for p in keep},
                    "basis": {p: (scope.get(p) or {}).get("state") or "PENDING" for p in keep}})
    return out


def load_guide_units(path: Path = GUIDE_PATH) -> list[dict]:
    units = _load_base_guide_units(path)
    gate = knowledge_gate_state(path, units)
    if gate["mode"] == "OFF":
        return units
    if gate["mode"] != "ACTIVE":
        raise GenerationV3Error(KNOWLEDGE_GATE_FAIL_CLOSED_CODE, gate["reason"])
    return apply_knowledge_gate(units, gate)


def _load_base_guide_units(path: Path = GUIDE_PATH) -> list[dict]:
    try:
        stat = path.stat()
    except FileNotFoundError as exc:
        raise GenerationV3Error("guide_source_missing", path.name) from exc
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _GUIDE_CACHE["key"] == key and _GUIDE_CACHE["units"] is not None:
        return list(_GUIDE_CACHE["units"])  # type: ignore[arg-type]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise GenerationV3Error("guide_source_invalid", "json_parse_failed") from exc
    sources = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(sources, list) or not sources:
        raise GenerationV3Error("guide_source_invalid", "sources_missing")
    units: list[dict] = []
    for source in sources:
        for unit in (source or {}).get("units") or []:
            if str((unit or {}).get("applicabilityStatus") or "") in GUIDE_UNIT_HOLD_STATUSES:
                continue
            text = _collapse((unit or {}).get("originalText"))
            products = [str(p) for p in ((unit or {}).get("products") or []) if str(p or "").strip()]
            if not text or not products:
                continue
            units.append(
                {
                    "unit_key": str(unit.get("unitKey") or ""),
                    "fact_type": str(unit.get("factType") or ""),
                    "products": products,
                    "text": text,
                    "official": str(unit.get("sourceFidelityStatus") or "") == "PASS",
                    "source_id": str((source or {}).get("sourceId") or ""),
                }
            )
    if not units:
        raise GenerationV3Error("guide_source_invalid", "no_usable_units")
    _GUIDE_CACHE["key"] = key
    _GUIDE_CACHE["units"] = units
    return list(units)


# Human-confirmed writing standards and superseded feedback live next to the official units (same registry file).
_KNOWLEDGE_CACHE: dict[str, object] = {"key": None, "value": None}
_EMPTY_KNOWLEDGE: dict = {"record_id": None, "standards": [], "superseded": []}


def load_review_knowledge(path: Path = GUIDE_PATH) -> dict:
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        if _KNOWLEDGE_CACHE["key"] == key and _KNOWLEDGE_CACHE["value"] is not None:
            return _KNOWLEDGE_CACHE["value"]  # type: ignore[return-value]
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(_EMPTY_KNOWLEDGE)
    section = data.get("reviewReplyWritingStandards") if isinstance(data, dict) else None
    if not isinstance(section, dict):
        value = dict(_EMPTY_KNOWLEDGE)
    else:
        standards = [
            {
                "rule_id": str(r.get("ruleId") or ""),
                "applies_to": [str(x) for x in (r.get("appliesTo") or [])],
                "text": _collapse(r.get("text")),
            }
            for r in section.get("rules") or []
            if isinstance(r, dict) and _collapse(r.get("text"))
        ]
        superseded = [
            {
                "rule_id": str(r.get("ruleId") or ""),
                "match_all": [re.sub(r"\s+", "", str(x)) for x in (r.get("matchAll") or []) if str(x or "").strip()],
            }
            for r in section.get("supersededFeedback") or []
            if isinstance(r, dict) and r.get("matchAll")
        ]
        value = {"record_id": section.get("recordId"), "standards": standards, "superseded": superseded}
    _KNOWLEDGE_CACHE["key"] = key
    _KNOWLEDGE_CACHE["value"] = value
    return value


def writing_standards_for(stage: str, knowledge: dict | None = None) -> list[str]:
    knowledge0 = knowledge if knowledge is not None else load_review_knowledge()
    return [s["text"] for s in knowledge0.get("standards") or [] if stage in s["applies_to"]]


def filter_superseded_feedback(rules: list[str], knowledge: dict | None = None) -> tuple[list[str], list[str]]:
    """Feedback lines that conflict with the official guide stay in the DB but are not given to either model."""
    knowledge0 = knowledge if knowledge is not None else load_review_knowledge()
    kept: list[str] = []
    dropped: list[str] = []
    for rule in rules or []:
        compact = re.sub(r"\s+", "", str(rule or ""))
        hit = next((s["rule_id"] for s in knowledge0.get("superseded") or [] if all(t in compact for t in s["match_all"])), None)
        if hit:
            dropped.append(hit)
        else:
            kept.append(rule)
    return kept, dropped


def product_guide_reference(units: list[dict], products: list[str]) -> list[dict]:
    """Every official unit for the review's products, for the reviewer to check the reply against."""
    wanted = set(products or [])
    seen: set[str] = set()
    out: list[dict] = []
    for unit in units or []:
        if not unit.get("official") or not (wanted & set(unit.get("products") or [])):
            continue
        if unit["text"] in seen:
            continue
        seen.add(unit["text"])
        out.append(unit)
    return out


def guide_products_for(product_title: object, option_text: object = "") -> list[str]:
    text = f"{_collapse(product_title)} {_collapse(option_text)}"
    out: list[str] = []
    for keyword, products in GUIDE_PRODUCT_KEYWORDS:
        if keyword in text:
            for product in products:
                if product not in out:
                    out.append(product)
    return out


MAX_GUIDE_UNITS = 8

_STAIN_RE = re.compile(r"이염|착색|(?:피부|손|손톱|이마|얼굴|목|귀|두피|헤어\s*라인)(?:에|이|가|도|까지)?\s*(?:색|물|주황|빨갛|노랗)")

# (topic, review cue, fact types, unit text cue). A unit is relevant when the review raises the topic and the
# unit either has one of the fact types or mentions the topic in its own text.
GUIDE_TOPICS: tuple[tuple[str, re.Pattern, frozenset, re.Pattern | None], ...] = (
    # Owner 2026-12-10 (OPC-20261210-CONFLICTS): COLOR_RESULT units (brown alone on gray hair, dark hair, no black) join
    # the gray / color / single-use topics. Archived: those topics had no COLOR_RESULT fact type.
    ("gray", re.compile(r"새치|흰\s*머리|커버"), frozenset({"SEQUENTIAL_APPLICATION", "CONDITIONAL_DURATION_ADJUSTMENT", "VARIABILITY_PRINCIPLE", "COLOR_RESULT"}), re.compile(r"흰머리|새치")),
    ("color", re.compile(r"색상|색깔|색이|컬러|오렌지|주황|붉|빨갛|빨간|브라운|갈색|레드|검정|검게|까맣|진하|연하|톤"),
     frozenset({"RATIO", "SEQUENTIAL_APPLICATION", "MIXED_APPLICATION", "PRODUCT_DESCRIPTION", "RESTRICTION", "VARIABILITY_PRINCIPLE", "COLOR_RESULT"}), re.compile(r"현재\s*색|컬러")),
    # A single-product plan is answered with the single-use time, the two-step guide and individual variation together.
    ("single_use", re.compile(r"(?:브라운|레드)\s*(?:만|단독|하나만)|(?:그냥|안\s*섞(?:고)?)\s*(?:브라운|레드)|단독(?:으로)?\s*(?:사용|쓰|하|해)"),
     frozenset({"SEQUENTIAL_APPLICATION", "VARIABILITY_PRINCIPLE", "COLOR_RESULT"}), re.compile(r"단독\s*사용|브라운만")),
    ("time", re.compile(r"시간|방치|오래\s*(?:두|둬|놔)|몇\s*분"), frozenset({"STANDARD_DURATION", "CONDITIONAL_DURATION_ADJUSTMENT", "VARIABILITY_PRINCIPLE"}), None),
    ("stain", _STAIN_RE, frozenset({"SKIN_STAINING"}), None),
    ("amount", re.compile(r"몇\s*(?:개|봉|포|팩)|양이|양을|부족|모자라|길이"), frozenset({"USAGE_AMOUNT"}), None),
    ("procedure", re.compile(r"반죽|바르|발라|도포|섞|물\s*(?:을|양)|마요|캡|랩|어떻게|방법|사용법|순서"),
     frozenset({"PROCEDURE_ORDER", "PROCEDURE_STEP", "APPLICATION_TIP", "MIXING_RULE"}), None),
    ("rinse", re.compile(r"샴푸|헹|물\s*빠|(?<!나)빠져|(?<!나)빠지|씻"), frozenset({"RINSE"}), re.compile(r"샴푸|헹")),
    ("bleach", re.compile(r"탈색|염색모|하이라이트|브릿지"), frozenset(), re.compile(r"탈색|하이라이트")),
    # 2026-12-10: the 48-hour patch test unit (opc5:caution:patch-48h) answers skin worries too. Archived unit cue: r"민감|불편감|중단".
    ("skin", re.compile(r"두피|피부|민감|가려|따가|자극|알러지|알레르기|트러블|패치"), frozenset(), re.compile(r"민감|불편감|중단|패치")),
    ("first", re.compile(r"처음|첫\s*(?:사용|구매)|입문"), frozenset(), re.compile(r"처음|패치")),
    # 2026-12-10: '남은 반죽' / '남은 가루' match as one cue so the leftover-paste unit and the powder unit are told apart.
    # Archived cue: r"보관|남은|남으면|남아서|냉동|냉장|숙성|해동|곰팡|미리\s*(?:반죽|개어|만들)"
    ("storage", re.compile(r"보관|남은\s*(?:반죽|가루)|남은|남으면|남아서|냉동|냉장|숙성|해동|곰팡|미리\s*(?:반죽|개어|만들)"), frozenset({"STORAGE"}), None),
    ("ingredient", re.compile(r"성분|원료|화학|식물성|유기농|오가닉|방부제|첨가물"), frozenset({"INGREDIENT_COMPOSITION", "CERTIFICATION"}), None),
    # Owner 2026-12-10 (OPC-20261210-CONFLICTS): perm gap, red-then-brown gap and re-dye cycle.
    ("interval", re.compile(r"펌|파마|매직|간격|주기|얼마나\s*자주|자주|며칠|몇\s*(?:주|일)|다음\s*날|다음날|이틀|당일"),
     frozenset({"USAGE_INTERVAL"}), None),
    # Owner 2026-12-10 (OPC-20261210-CONFLICTS Q5-2): patch test provided, allergy return of unopened items.
    # Allergy / patch-test cues only: a plain exchange or refund request is a C/S case, not this policy.
    ("service", re.compile(r"패치\s*테스트|테스트\s*(?:용|샘플|키트)|알러지|알레르기"), frozenset({"SERVICE_POLICY"}), None),
    # Owner 2026-12-10 (OPC-20261210-FACTS): a customer who raises pregnancy or nursing gets the owner-chosen pregnancy sentence.
    ("pregnancy", re.compile(r"임산부|임신|임부|수유|모유|태아|산모"), frozenset(), re.compile(r"임신")),
)

_GUIDE_NEED_RE = re.compile(
    r"안\s*(?:되|돼|됩|됐|됨|나|납|났|들|먹)|않|못|덜|(?<!나)빠져|(?<!나)빠지|부족|모자라|어렵|어려|헷갈|걱정|아쉽|아쉬|별로|실망"
    r"|생각보다|다르|이상|부작용|강해|강하|진해|ㅜ|ㅠ"
)


def guide_topics_for(review_text: object) -> list[str]:
    """Usage guidance only when the review raises a problem, a worry or a question."""
    text = _collapse(review_text)
    sensitive_skin = "skin_or_allergy" in detect_sensitive(text)
    stain = _STAIN_RE.search(text)
    if not (sensitive_skin or stain or _GUIDE_NEED_RE.search(text) or _QUESTION_RE.search(text) or _COMPLAINT_RE.search(text)):
        return []
    topics = []
    for name, cue, _types, _unit_cue in GUIDE_TOPICS:
        if name == "skin":
            if sensitive_skin:
                topics.append(name)
        elif name == "first" and sensitive_skin:
            continue
        elif cue.search(text):
            topics.append(name)
    return topics


REVIEW_COMPANION_PRODUCTS: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"호호바"), "호호바 오일"),
    (re.compile(r"맥주\s*효모|효모\s*샴푸"), "맥주효모 샴푸"),
)
_COMPANION_FACT_TYPES = frozenset({"COMPANION_USAGE", "PRODUCT_DESCRIPTION"})


def companion_products_for(review_text: object, products: list[str]) -> list[str]:
    """Guide products the customer says they used alongside the purchased product."""
    text = _collapse(review_text)
    return [p for cue, p in REVIEW_COMPANION_PRODUCTS if cue.search(text) and p not in products]


# (method, review cue, reply cue). The reply cue is what bringing the method up again looks like.
_DECLINABLE_METHODS: tuple[tuple[str, re.Pattern, re.Pattern], ...] = (
    ("브라운", re.compile(r"브라운|갈색"), re.compile(r"브라운|갈색")),
    ("레드", re.compile(r"레드"), re.compile(r"레드")),
    ("섞어 쓰기", re.compile(r"섞"), re.compile(r"섞|혼합")),
    ("2단계 염색", re.compile(r"2\s*단계|두\s*단계|두\s*번|순차"), re.compile(r"2\s*단계|두\s*단계|순차|레드\s*(?:후|다음|사용\s*후)")),
    ("호호바 오일", re.compile(r"호호바"), re.compile(r"호호바")),
    ("맥주효모 샴푸", re.compile(r"맥주\s*효모|효모\s*샴푸"), re.compile(r"맥주\s*효모|효모\s*샴푸")),
)
_DECLINE_RE = re.compile(
    r"안\s*(?:해|사|써)도\s*(?:될|되|괜찮)|안\s*(?:할|쓸|살)\s*(?:거|것|생각|예정|래)|안\s*(?:하|쓰|사)려|필요\s*없|생략|안\s*섞"
)
_REVIEW_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?\n]*")
_DECLINE_LOOKBACK = 40


def declined_methods(review_text: object) -> list[str]:
    """Methods the customer said they will not do and did not ask about. A reply must not bring them up again,
    not even behind '원하시면'."""
    sentences = [m.group(0) for m in _REVIEW_SENTENCE_RE.finditer(_collapse(review_text))]
    found: list[str] = []
    for sentence in sentences:
        for decline in _DECLINE_RE.finditer(sentence):
            window = sentence[max(0, decline.start() - _DECLINE_LOOKBACK): decline.end()]
            nearest = max(
                ((m.start(), label) for label, cue, _reply in _DECLINABLE_METHODS for m in cue.finditer(window)),
                default=None,
            )
            if nearest and nearest[1] not in found:
                found.append(nearest[1])
    cues = {label: cue for label, cue, _reply in _DECLINABLE_METHODS}
    return [
        label for label in found
        if not any(_QUESTION_RE.search(s) and cues[label].search(s) for s in sentences)
    ]


_METHOD_FACT_TYPES = frozenset({
    "RATIO", "SEQUENTIAL_APPLICATION", "MIXED_APPLICATION", "MIXING_RULE", "STANDARD_DURATION",
    "CONDITIONAL_DURATION_ADJUSTMENT", "PRODUCT_DESCRIPTION", "USAGE_AMOUNT", "COMPANION_USAGE", "APPLICATION_TIP",
    # 2026-12-10: result-color units ('흰머리에 브라운만 사용하면 ...') steer toward that product, so a declined product drops them too.
    "COLOR_RESULT",
})


def _offers_declined_method(unit: dict, declined: list[str]) -> bool:
    reply_cues = [cue for label, _cue, cue in _DECLINABLE_METHODS if label in declined]
    return unit["fact_type"] in _METHOD_FACT_TYPES and any(cue.search(unit["text"]) for cue in reply_cues)


def select_guide(units: list[dict], *, product_title: object, option_text: object = "", review_text: object = "") -> dict:
    products = guide_products_for(product_title, option_text)
    companions = companion_products_for(review_text, products)
    companion_facts = [
        u for u in units
        if u["official"] and u["fact_type"] in _COMPANION_FACT_TYPES and set(companions) & set(u["products"])
    ]
    products = products + companions
    wanted = set(products) - set(companions)
    topics = guide_topics_for(review_text)
    topic_defs = [t for t in GUIDE_TOPICS if t[0] in topics]
    scored: list[tuple[int, int, dict]] = []
    for order, unit in enumerate(units):
        if not (wanted & set(unit["products"])):
            continue
        score = sum(1 for topic in topic_defs if _unit_matches_topic(unit, topic))
        if score:
            scored.append((score, order, unit))
    scored.sort(key=lambda x: (-x[0], x[1]))
    relevant = [unit for _score, _order, unit in scored]
    declined = declined_methods(review_text)
    if declined:
        companion_facts = [u for u in companion_facts if not _offers_declined_method(u, declined)]
        relevant = [u for u in relevant if not _offers_declined_method(u, declined)]
    official = [u for u in relevant if u["official"]]
    facts = companion_facts + _cover_topics(
        official, topic_defs, max(0, MAX_GUIDE_UNITS - len(companion_facts)), _collapse(review_text), keep_ratio=not declined
    )
    rules = [u for u in relevant if not u["official"]][:2]
    return {"products": products, "topics": topics, "facts": facts, "rules": rules, "declined": declined}


def _unit_matches_topic(unit: dict, topic: tuple) -> bool:
    _name, _cue, types, unit_cue = topic
    return unit["fact_type"] in types or (unit_cue is not None and unit_cue.search(unit["text"]) is not None)


# Cautions a review already cued are kept ahead of further steps or ratios when the unit limit is reached.
_GUARDED_FACT_TYPES = frozenset({"CAUTION", "CONDITION", "SKIN_STAINING"})
# A review that talks about a ratio or mixing keeps the guide's ratio units ahead of the cautions.
_RATIO_TALK_RE = re.compile(r"\d\s*(?::|대)\s*\d|비율|배합|혼합|섞")
_RATIO_FACT_TYPES = frozenset({"RATIO", "MIXED_APPLICATION"})


def _cover_topics(ranked: list[dict], topic_defs: list[tuple], limit: int, review: str, *, keep_ratio: bool = True) -> list[dict]:
    """Top units by score, except that every raised topic keeps its best unit: a broad topic (e.g. the procedure
    steps a storage question also cues) must not use up the limit and drop the only units answering another.
    A topic's best unit is one sharing the customer's cue word ('보관', '숙성'), else its highest ranked unit."""
    picked: set[int] = set()
    for topic in topic_defs:
        if len(picked) >= limit:
            break
        matching = [i for i, u in enumerate(ranked) if _unit_matches_topic(u, topic)]
        words = {m.group(0) for m in topic[1].finditer(review)}
        # 2026-12-10: the unit sharing the most cue words wins ('남은 반죽' + '보관' beats '보관' alone); ties keep rank order.
        # Archived: shared = [i for i in matching if any(w in ranked[i]["text"] for w in words)]
        hits = {i: sum(1 for w in words if w in ranked[i]["text"]) for i in matching}
        shared = sorted((i for i in matching if hits[i]), key=lambda i: -hits[i])
        best = (shared or matching or [None])[0]
        if best is not None:
            picked.add(best)
    if keep_ratio and _RATIO_TALK_RE.search(review):
        for i, unit in enumerate(ranked):
            if len(picked) >= limit:
                break
            if unit["fact_type"] in _RATIO_FACT_TYPES:
                picked.add(i)
    for i, unit in enumerate(ranked):
        if len(picked) >= limit:
            break
        if unit["fact_type"] in _GUARDED_FACT_TYPES:
            picked.add(i)
    for i in range(len(ranked)):
        if len(picked) >= limit:
            break
        picked.add(i)
    return [ranked[i] for i in sorted(picked)]


# ---------------------------------------------------------------- human examples


def select_human_examples(
    items: list[dict],
    *,
    review_key: str,
    review_text: str,
    product_title: str,
    rating: object,
    k: int = MAX_HUMAN_EXAMPLES,
) -> tuple[list[dict], dict]:
    res = retrieve(
        items,
        review_text=review_text or "",
        product_title=product_title or "",
        rating=rating,
        top_k=RETRIEVE_TOP_K,
        include_ai_reference=False,
        exclude_review_keys={review_key} if review_key else None,
    )
    by_authorship: dict[str, list[dict]] = {a: [] for a in EXAMPLE_AUTHORSHIP_ORDER}
    skipped: Counter[str] = Counter()
    for one in res.get("results") or []:
        authorship = str(one.get("authorship") or "")
        if authorship not in by_authorship:
            skipped[authorship or "NONE"] += 1
            continue
        if EXAMPLE_EXCLUDED_POLICY_RULES & set(one.get("policy_violations") or []):
            skipped["POLICY_VIOLATION"] += 1
            continue
        if not _collapse(one.get("past_review_text")) or not _collapse(one.get("past_reply_text")):
            skipped["EMPTY_TEXT"] += 1
            continue
        if narrows_stop_condition(one.get("past_reply_text")):
            skipped["SAFETY_STOP_CONDITION_NARROWED"] += 1
            continue
        by_authorship[authorship].append(one)
    picked = [one for a in EXAMPLE_AUTHORSHIP_ORDER for one in by_authorship[a]][: max(0, int(k))]
    meta = {
        "retrieved": len(res.get("results") or []),
        "human_confirmed_available": len(by_authorship[AUTHORSHIP_HUMAN_CONFIRMED]),
        "likely_human_available": len(by_authorship[AUTHORSHIP_LIKELY_HUMAN]),
        "picked": len(picked),
        "picked_authorship": [str(one.get("authorship")) for one in picked],
        "picked_knowledge_ids": [one.get("knowledge_id") for one in picked],
        "skipped": dict(skipped),
        "product_group": (res.get("query_analysis") or {}).get("product_group"),
    }
    return picked, meta


# ---------------------------------------------------------------- prompt


_TONE_CONTROL_LABELS = {
    "greeting_density": "인사",
    "gratitude_intensity": "감사",
    "empathy_intensity": "공감",
    "detail_depth": "설명",
    "closing_strength": "마무리",
}


def render_tone_preset(preset: dict | None) -> str:
    """Admin-selected tone strength only; v2 style corpus phrases and type guides are not carried over."""
    preset0 = dict(preset or {})
    if not preset0:
        return ""
    lines = [f"- 스타일 강도: {int(preset0.get('level') or 3)}단계 ({_collapse(preset0.get('name')) or '균형형'})"]
    controls = {k: v for k, v in dict(preset0.get("controls") or {}).items() if k in _TONE_CONTROL_LABELS}
    if controls:
        lines.append(
            "- 세부 톤 강도: "
            + ", ".join(f"{_TONE_CONTROL_LABELS[k]} {int(v)}/5" for k, v in controls.items())
        )
    if int(controls.get("gratitude_intensity") or 0) >= 4 or int(controls.get("empathy_intensity") or 0) >= 4:
        lines.append("- 감사/공감 표현을 더 풍부하게 넣되 과장하지 않는다.")
    detail = int(controls.get("detail_depth") or 0)
    if detail and detail <= 2:
        lines.append("- 장황한 설명은 줄이고 핵심만 짧게 답한다.")
    if int(controls.get("closing_strength") or 0) >= 4:
        lines.append("- 마무리 인사는 한 문장으로 하되, 요청하지 않은 재구매 권유는 넣지 않는다.")
    return "\n".join(lines)


def build_messages(
    *,
    product_title: str | None,
    rating: object,
    option_text: str | None,
    review_text: str,
    guide: dict,
    examples: list[dict],
    feedback_rules: list[str] | None = None,
    rejection_comment: str | None = None,
    rejection_summary: str | None = None,
    rewrite_guidance: list[str] | None = None,
    tone_preset: dict | None = None,
    rejected_reply: str | None = None,
) -> list[dict]:
    try:
        rating0 = f"{float(rating):.1f}" if rating is not None else "-"
    except (TypeError, ValueError):
        rating0 = "-"
    tone_text = render_tone_preset(tone_preset)
    tone_text = f"\n\n[말투 강도] (작성 원칙이 우선)\n{tone_text}" if tone_text else ""
    wanted = guide.get("products") or []
    guide_lines = [f"- {_scope_label(u, wanted)}{u['text']}" for u in guide.get("facts") or []]
    guide_lines += [f"- (운영 원칙) {_scope_label(u, wanted)}{u['text']}" for u in guide.get("rules") or []]
    if guide_lines:
        guide_text = "\n".join(guide_lines)
    elif guide.get("products"):
        guide_text = "- 이 리뷰에는 사용법 안내가 필요하지 않습니다. 사용법·시간·비율·효능 안내를 하지 마세요."
    else:
        guide_text = "- 이 상품에 해당하는 공식 가이드 항목이 없습니다. 사용법·시간·비율·효능 안내를 하지 마세요."
    example_blocks = []
    for i, ex in enumerate(examples, 1):
        label = "사람 작성 확인" if ex.get("authorship") == AUTHORSHIP_HUMAN_CONFIRMED else "사람 작성 추정, 말투·응대 참고용"
        example_blocks.append(
            f"[사례 {i}] ({label})\n고객 리뷰: {_collapse(ex.get('past_review_text'))}\n담당자 답글: {_collapse(ex.get('past_reply_text'))}"
        )
    example_text = "\n\n".join(example_blocks) if example_blocks else "(비슷한 사람 답글 사례 없음)"
    standards = writing_standards_for("generation")
    standards_text = (
        "\n\n[사람 검수 확정 작성 기준] (공식 사용가이드 다음으로 우선)\n" + "\n".join(f"- {s}" for s in standards) if standards else ""
    )
    feedback = [str(x or "").strip() for x in (feedback_rules or []) if str(x or "").strip()]
    feedback_text = (
        "\n\n[운영자 피드백 규칙] (공식 가이드와 작성 원칙이 우선)\n" + "\n".join(feedback) if feedback else ""
    )
    rejection_lines = []
    if _collapse(rejected_reply):
        rejection_lines.append(f"- 반려된 답글: {_collapse(rejected_reply)[:600]}")
    if _collapse(rejection_comment):
        rejection_lines.append(f"- 관리자 반려 사유: {_collapse(rejection_comment)}")
    if _collapse(rejection_summary):
        rejection_lines.append(f"- 핵심 문제: {_collapse(rejection_summary)}")
    guidance = [str(x or "").strip() for x in (rewrite_guidance or []) if str(x or "").strip()]
    if guidance:
        rejection_lines.append(f"- 재작성 지침: {' / '.join(guidance[:3])}")
    if rejection_lines:
        rejection_lines.append("- 반려된 답글에서 지적한 권유·표현은 다시 쓰지 않는다.")
    if _collapse(rejection_comment):
        rejection_lines.append("- 핵심 문제·재작성 지침이 관리자 반려 사유와 다르면 관리자 반려 사유를 따른다.")
        rejection_lines.append(
            "- 관리자가 부적절하다고 한 권유는 조건·말투를 바꿔서도 다시 권하지 않는다. 고객이 말한 계획은 존중하되 "
            "공식 가이드의 관련 기준·개인차·고객센터 상담으로 답한다. 이 반려 사유는 이 리뷰의 재작성에만 적용한다."
        )
    rejection_text = "\n\n[직전 반려 피드백]\n" + "\n".join(rejection_lines) if rejection_lines else ""
    safety_text = (
        "\n\n[피부 이상 리뷰]\n- 공감 다음 문장에서 바로 사용 중단과 피부 상태 확인(증상이 계속되면 전문의 상담)을 안내하세요."
        "\n- 고객은 이미 증상을 겪었으므로 '예민하시다면', '계속되면', '심해지면'처럼 사용 중단에 조건을 붙이지 마세요."
        "\n- 테스트 여부나 사용 방법을 지적하지 말고, 원인을 단정하지 마세요."
        "\n- 의료적 판단은 전문의 상담으로 안내하고, 고객센터는 제품 사용에 대한 추가 안내가 필요할 때만 덧붙이세요."
        if "skin_or_allergy" in detect_sensitive(review_text)
        else ""
    )
    declined = declined_methods(review_text)
    declined_text = (
        "\n\n[고객이 하지 않겠다고 한 방법]\n- " + ", ".join(declined)
        + "\n- 이 방법은 '원하시면', '필요하시면', '더 진한 색을 원하실 때' 같은 조건을 붙여서도 다시 권하거나 안내하지 마세요. 고객의 결정은 존중하는 공감으로만 답하세요."
        if declined
        else ""
    )
    cs_line = (
        f"'고객님의 모발 상태와 원하시는 색상에 따라 안내가 달라질 수 있어, 고객센터({COMPANY_PHONE_NUMBER})로 문의해 주시면 "
        "전문 상담원이 자세하게 안내해 드리겠습니다'"
    )
    cs_kind = cs_guidance_kind(review_text)
    if cs_kind == CS_KIND_DYE_FAILURE:
        cs_text = (
            "\n\n[염색 불만 상담 안내]\n- 염색이 잘 안 된 원인은 모발 상태·사용 방법·제품 조합 등 경우가 매우 다양해서 고객 상태를 먼저 확인해야 합니다."
            "\n- 순서: 아쉬움에 공감 → 공식 사용가이드에 있는 일반 안내(가이드에 해당 내용이 없으면 '모발 상태와 사용 방법에 따라 결과가 달라질 수 있다' 수준으로만) → "
            f"{cs_line}와 같은 뜻으로 전문 상담원 연결 안내(문장은 자연스럽게 바꿔도 됩니다)."
            "\n- 원인을 단정하거나 추측하지 말고, 가이드에 없는 비율·시간·방법은 쓰지 마세요."
        )
    elif cs_kind in (CS_KIND_COLOR_MISMATCH, CS_KIND_COMPLEX_HAIR):
        cs_text = (
            "\n\n[개별 상담 안내]\n- 이 리뷰는 예상과 다른 발색이나 고객별 모발 상태(탈색·펌·기존 염색 등)에 따라 답이 달라지는 내용입니다."
            "\n- 공감 → 공식 사용가이드로 확인되는 일반 안내 → 개인별 판단이 필요한 부분만 "
            f"{cs_line}와 같은 뜻으로 전문 상담원 연결 안내. 고객이 결과에 만족했다면 상담 안내는 생략하세요."
            "\n- 개인별 결과를 확정하거나 원인을 추측하지 마세요."
        )
    elif cs_kind == CS_KIND_QUESTION and not guide.get("facts"):
        cs_text = (
            "\n\n[질문 답변 안내]\n- 이 질문에 답할 공식 사용가이드 항목이 없습니다. 유통기한·성분·보관·사용법 등을 추측해서 답하지 마세요."
            f"\n- 질문에 공감한 뒤 고객센터({COMPANY_PHONE_NUMBER})로 문의해 주시면 전문 상담원이 정확히 안내해 드리겠다고 안내하세요."
        )
    elif cs_kind == CS_KIND_QUESTION:
        cs_text = (
            "\n\n[질문 답변 안내]\n- 공식 사용가이드에 답이 있는 질문은 가이드 내용으로 직접 간결하게 답하고, 고객센터는 안내하지 마세요."
            f"\n- 가이드에 답이 없거나 고객별 판단이 필요한 질문만 추측하지 말고 고객센터({COMPANY_PHONE_NUMBER}) 전문 상담원 연결을 안내하세요."
        )
    else:
        cs_text = ""
    user = (
        "아래 리뷰에 대한 판매자 답글을 작성해줘.\n"
        f"- 상품명: {_collapse(product_title) or '상품명 미상'}\n"
        f"- 평점: {rating0}\n"
        f"- 옵션: {_collapse(option_text) or '-'}\n"
        f"- 리뷰 본문: {_collapse(review_text)}\n\n"
        f"[공식 사용가이드]\n{guide_text}\n\n"
        f"[과거 답글 사례]\n{example_text}"
        f"{safety_text}{declined_text}{cs_text}{standards_text}{tone_text}{feedback_text}{rejection_text}\n\n"
        "[출력 전 확인]\n"
        "- 고객이 말하지 않은 효능·안전(천연 성분이라 안전, 독소 제거, 순하니 안심)을 쓰지 않았는가\n"
        "- 두피·모발 표현은 고객이 그 상태·경험을 말했을 때 승인 표현 그대로만 썼는가, 탈모 예방·개선이나 빠지는 모발 수 감소를 주장하지 않았는가\n"
        "- [공식 사용가이드]에 없는 보관·숙성·원료·인증 내용이나 가이드에 없는 배합 비율을 판매자 안내로 쓰지 않았는가\n"
        "- 시간·비율·사용법에 '최소', '반드시', '~하시면 더 좋은 결과를 얻으실 수 있습니다' 같은 보장 표현이 없는가\n"
        "- 고객이 쓴 가이드 밖 사용법을 '좋은 방법·좋은 팁·좋은 선택'이라고 승인하거나 권하지 않았는가\n"
        "- 옵션명·구성만 있는 리뷰라면 사용·염색·만족 경험을 언급하지 않았는가\n"
        "- 리뷰에 없는 고객의 상태·사용 목적을 추측하지 않았는가\n"
        "- 고객의 추측·들은 말·개인 효과·추천을 수자타의 사실·효능·추천으로 바꾸지 않았는가\n"
        "- 고객이 잘못 알고 있거나 앞으로 쓰겠다는 가이드 밖 방법에 동조하거나 권하지 않았는가\n\n"
        "출력은 답글 본문만 작성해줘."
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


# ---------------------------------------------------------------- sensitive reviews

_SKIN_RE = re.compile(
    r"가려|가렵|따가|따갑|따끔|따꿈|따금|화끈|쓰라|쓰리|붉어|빨개|발진|두드러기|뾰루지|트러블|진물|부어|부었|붓기|염증"
    r"|알러지|알레르기|알르레기|자극|화상|부작용|피부\s*(?:가|이)?\s*(?:뒤집|올라|일어)|두피\s*(?:가|에)?\s*(?:아프|아파|통증|상처)"
    # Whole stems ("간지럽", not "간지") so "간지럽지 않아요" reaches the negation check.
    r"|간지럽|간지러|간질|근지럽|근지러|건지럽|건지러|아리(?!송|따)|아려|아린|아림"
    r"|(?<!마음이 )(?<!마음이)(?<!마음 )(?<!마음)(?:아프|아파(?!트)|아픈|아팠)"
    r"|뽀루지|부기|붓고|열감|열이\s*나|옻|후끈|얼얼"
)
_DISPUTE_RE = re.compile(r"환불|반품|교환|신고|소비자\s*원|고발|고소|사기|보상|배상|클레임")
_SEVERE_RE = re.compile(
    r"최악|불량|하자|이물|곰팡|벌레|썩|다시는\s*안|절대\s*(?:안|사지)|속았|거짓말|어이없|화가\s*나|짜증|실망\s*(?:스럽|이에|했)"
)
_NEG_SUFFIX = r"(?:움증|움|거림|감|적|반응|증상|증|같은\s*(?:거|건|것)|\s*(?:것|거|건))?\s*(?:이지|이|가|은|는|도|지|지도|지는|지가)?"
_NEG_AFTER_RE = re.compile(
    r"^" + _NEG_SUFFIX + r"\s*(?:전혀|하나도|하나|1도|일도|거의|별로|아예|딱히|훨씬|많이|좀|조금)?\s*"
    r"(?:없|않|덜|적(?:어|고|은|게|다|었|네|음|더)|안\s*(?:나|생|느껴|일어|올라|되|돼))"
)
_NEG_BEFORE_RE = re.compile(r"(?:(?:^|\s)(?:전혀\s*|하나도\s*)?안\s*|저\s*)$")
_PREGNANCY_RE = re.compile(r"임산부|임신|임부|수유|모유|태아|출산|산모")
# Owner 2026-12-10 (OPC-20261210-FACTS, HV14): pregnancy may be answered only when the customer raised it, with the patch test,
# and never as a safety assertion.
_PREGNANCY_ASSERTION_RE = re.compile(
    r"(?:임산부|임신|수유|산모|아이)[^.!?\n]{0,12}(?:안전|안심|문제\s*(?:없|되지\s*않)|괜찮|무해)|안전한\s*제품|부작용\s*(?:이\s*)?없"
)
_BODY_REACTION_RE = re.compile(
    r"두통|머리\s*(?:가|도)?\s*(?:아프|아파|아픔|띵|지끈)|어지러|어지럽|메스꺼|구역질|구토"
    r"|숨\s*(?:이|쉬기)?\s*(?:막|답답)|눈\s*(?:이)?\s*(?:따가|맵|아프|아파)"
)
_HAIR_LOSS_REVIEW_RE = re.compile(
    r"탈모|발모|숱(?:이|도)?\s*(?:많아|늘|풍성|생기|많이\s*났)"
    r"|(?:머리카락|머리칼|모발)(?:이|도)?\s*(?:굵어|두꺼워|새로\s*나|나기\s*시작)|잔머리(?:가|도)?\s*(?:나|났|생)"
    r"|빠지는\s*머리|(?:머리카락|머리칼|머리)(?:이|가|도)?\s*(?:많이\s*)?빠지"
)


# Owner 2026-12-10 (OPC-20261210-REPLY-RULES line 2): "따갑거나 가렵지 않아서 좋습니다" is a positive message; the first word of
# a '~거나 / ~고 / ~며' chain shares the negation of the next one.
_SKIN_CHAIN_RE = re.compile(r"^[가-힣]{0,3}?(?:거나|고|며|든지|나)\s*(?:(?:두피|피부)\s*(?:가|도|이)?\s*)?")


def _skin_mention_negated(text: str, match: re.Match, _depth: int = 0) -> bool:
    if _NEG_AFTER_RE.search(text[match.end() : match.end() + 16]):
        return True
    if _NEG_BEFORE_RE.search(text[max(0, match.start() - 8) : match.start()]):
        return True
    chain = _SKIN_CHAIN_RE.match(text[match.end() : match.end() + 14])
    if chain and _depth < 3:
        nxt = _SKIN_RE.match(text, match.end() + chain.end())
        if nxt:
            return _skin_mention_negated(text, nxt, _depth + 1)
    return False


_REDNESS_WORDS = ("붉어", "빨개")
_HAIR_COLOR_CONTEXT_RE = re.compile(r"색|컬러|발색|염색|레드|브라운|헤나|머리|모발|섞")
_BODY_PART_RE = re.compile(r"피부|두피|얼굴|이마|목|귀|손|눈|팔|헤어\s*라인")


def _redness_is_hair_color(text: str, match: re.Match) -> bool:
    """'붉어요' after a dye result describes the hair color, not a skin reaction."""
    if match.group(0) not in _REDNESS_WORDS:
        return False
    clause = re.split(r"[.!?,~\n]", text[: match.start()])[-1]
    return bool(_HAIR_COLOR_CONTEXT_RE.search(clause)) and not _BODY_PART_RE.search(clause)


_OTHER_DYE_ALLERGY_CONTEXT_RE = re.compile(r"(?:다른|타사|기존|일반|시중|화학)\s*(?:염색약|염모제|염색|제품)|화학\s*제품")
_CURRENT_PRODUCT_REACTION_CONTEXT_RE = re.compile(
    r"(?:이\s*제품|제품|수자타|헤나|사용\s*(?:후|하고|해\s*보니)|바르(?:고|니)|염색\s*(?:후|하고))"
)
_TROUBLE_CARE_POSITIVE_RE = re.compile(
    r"트러블\s*(?:케어|관리|완화|진정|개선|예방)?[^.!?\n]{0,16}(?:좋|만족|도움|괜찮|편하|잘\s*맞)"
    r"|(?:좋|만족|도움|괜찮|편하|잘\s*맞)[^.!?\n]{0,16}트러블\s*(?:케어|관리|완화|진정|개선|예방)?"
)
_REACTION_OCCURRENCE_AFTER_RE = re.compile(r"(?:생기|났|나|올라|올라오|심해|번지|뒤집|일어|발생|유발|반응)")
_STRONG_REACTION_OCCURRENCE_AFTER_RE = re.compile(r"(?:생기|났|올라|올라오|심해|번지|뒤집|일어|발생|유발|반응)")
_CURRENT_PRODUCT_POSITIVE_CONTRAST_RE = re.compile(
    r"(?:헤나|수자타|이\s*제품|제품)[^.!?\n]{0,36}"
    r"(?:괜찮|편안|좋|잘\s*맞|자극\s*없|가렵지\s*않|아프지\s*않|통증\s*없|불편(?:함)?\s*없|부담\s*없)"
)


def _skin_mention_is_contextual_non_reaction(text: str, match: re.Match) -> bool:
    """Drop word-only false positives while keeping actual current-product reactions blocked."""
    word = match.group(0)
    start = max(0, match.start() - 34)
    end = min(len(text), match.end() + 34)
    window = text[start:end]
    sentence = re.split(r"[.!?\n]", text[: match.start()])[-1] + text[match.start() : end]
    if re.search(r"알러지|알레르기|알르레기", word):
        before = text[start: match.start()]
        after = text[match.end(): end]
        if _OTHER_DYE_ALLERGY_CONTEXT_RE.search(before) and not _STRONG_REACTION_OCCURRENCE_AFTER_RE.search(after):
            return True
    if re.search(r"아프|아파|아픈|아팠|자극|따가|따갑|통증|불편", word):
        before = text[start: match.start()]
        after = text[match.end(): end]
        if _OTHER_DYE_ALLERGY_CONTEXT_RE.search(before) and _CURRENT_PRODUCT_POSITIVE_CONTRAST_RE.search(after):
            return True
    if "트러블" in word:
        if _TROUBLE_CARE_POSITIVE_RE.search(sentence) and not _REACTION_OCCURRENCE_AFTER_RE.search(sentence):
            return True
    return False


def detect_sensitive(review_text: object) -> list[str]:
    text = _collapse(review_text)
    found: list[str] = []
    if any(
        not _skin_mention_negated(text, m)
        and not _redness_is_hair_color(text, m)
        and not _skin_mention_is_contextual_non_reaction(text, m)
        for m in _SKIN_RE.finditer(text)
    ):
        found.append("skin_or_allergy")
    if _DISPUTE_RE.search(text):
        found.append("refund_or_dispute")
    if _SEVERE_RE.search(text):
        found.append("severe_complaint")
    if _PREGNANCY_RE.search(text):
        found.append("pregnancy_or_nursing")
    if any(not _skin_mention_negated(text, m) for m in _BODY_REACTION_RE.finditer(text)):
        found.append("body_reaction")
    if _HAIR_LOSS_REVIEW_RE.search(text):
        found.append("hair_loss_or_growth")
    return found


# ---------------------------------------------------------------- post-generation QA

_COMPLAINT_RE = re.compile(
    r"너무\s*(?:진|어둡|검|까맣|빨갛|붉|오렌지|주황|밝|노랗|연하)|색(?:이|깔이|상이)?\s*(?:이상|안\s*나|별로|다르)"
    r"|별로|실망|아쉽|아쉬|불만|안\s*(?:돼|되|됩|됐|됨)|효과(?:가|를|는)?\s*(?:없|못|모르)|모르겠|못\s*느끼|최악|후회"
    r"|(?:오렌지|주황|붉은|빨간|레드)\s*(?:빛|색|기)?\s*(?:이|가)?\s*(?:강|너무)"
)
_SAFETY_GUIDANCE_RE = re.compile(r"중단|멈추|멈춰|전문의|피부과|병원|진료|상담")
_ASSUMED_SATISFACTION_RE = re.compile(
    r"마음에\s*(?:드셨|드신|드셔|들어\s*하|드시)|만족(?:하셨|스러우셨|해\s*주셔|하신다니|하셨다니)|좋아해\s*주셔|좋으셨다니|흡족"
)
_ACKNOWLEDGE_RE = re.compile(
    r"아쉬|불편|죄송|속상|안타깝|진하게\s*느끼|원하시던|기대와\s*다르|기대에\s*미치지|만족스럽지\s*못|마음에\s*(?:들지|드시지)\s*않"
)
_SAFETY_BLAME_RE = re.compile(
    r"(?:다음\s*(?:번|에)|앞으로(?:는)?)[^.!?]{0,30}테스트|테스트[^.!?]{0,15}(?:없이|안\s*하|하지\s*않|하셨어야|하셨더라면|후\s*사용)"
    r"|사용\s*방법[^.!?]{0,10}(?:잘못|틀리)"
)
_NON_KOREAN_GLYPH_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
_EFFICACY_RE = re.compile(
    r"탈모\s*(?:가|를)?\s*(?:개선|치료|예방|완화)|발모|치료\s*효과|완치|효과\s*(?:를|가)?\s*보장|100\s*%\s*(?:효과|만족)|부작용\s*(?:이|은)?\s*(?:전혀\s*)?없"
)
_HAIR_EFFICACY_REPLY_RE = re.compile(
    r"탈모|발모|숱(?:이|도)?\s*(?:많아|늘|풍성)|머리숱(?:을)?\s*지켜|(?:머리카락|머리칼|모발)(?:이|도)?\s*(?:굵어|두꺼워)"
)
# Seller claims added 2026-11-03. Each is held unless the sentence restates what the customer wrote.
_HAIR_COUNT_CLAIM_RE = re.compile(
    r"(?:빠지는|탈락(?:하는)?)\s*(?:모발|머리카락|머리칼|머리)(?:\s*(?:수|양))?(?:이|가|을|를|의)?\s*(?:감소|줄|개선)"
)
_SAFETY_ASSURANCE_RE = re.compile(
    r"누구나\s*(?:안심|안전)|(?:아이|아기|어린이)(?:도|들도)\s*(?:안심|안전|사용\s*가능|쓰셔도)"
    r"|(?:천연|자연|식물)\s*(?:유래\s*)?(?:성분|원료|제품)?[^.!?]{0,24}(?:안전|안심|부작용|자극|순하)"
    r"|(?:안전|안심)(?:한|하게|합니다)\s*(?:제품|성분|원료)"
)
_SAFETY_ASSURANCE_STEM_RE = re.compile(r"안전|안심|부작용|자극|순하")
_SCALP_HEALTH_CLAIM_RE = re.compile(
    r"두피\s*(?:건강|환경|상태)[^.!?]{0,18}(?:도움|개선|보호|관리|좋아지|회복)"
    r"|(?:두피염|피부염|염증|질환)[^.!?]{0,18}(?:효과|도움|개선|완화|치료)"
)
_SCALP_HEALTH_STEM_RE = re.compile(r"두피\s*(?:건강|환경|상태)|두피염|피부염|염증|질환")
_COMPOSITION_CLAIM_RE = re.compile(
    r"(?:헨나|헤나)\s*(?:가루|성분|원료|함량)?\s*(?:이|가|은|는)?\s*100\s*%|100\s*%\s*(?:헨나|헤나)(?=\s*(?:가루|성분|원료|제품|입니다|이에요|예요|로|만))"
    r"|100\s*%\s*(?:호호바|오일|호호바\s*오일|천연|유기농|식물성)"
)
_UNSUPPORTED_REPLY_FACT_RE = re.compile(r"최신\s*제조|제조\s*상품|최근\s*제조")
_UNMENTIONED_USE_PURPOSE_RE = re.compile(r"튼살")
# Archived 2026-12-18: r"^[^.!?]{0,16}(?:셨다니|었다니|았다니|였다니|셨군요|셨네요|셨다는|다고\s*(?:하셨|말씀)|문의\s*주)"
# 2026-12-18 owner request: "부작용 없이 사용하셨다고 남겨주셔서" restates the customer too.
_RESTATED_TAIL_RE = re.compile(
    r"^[^.!?]{0,16}(?:셨다니|었다니|았다니|였다니|셨군요|셨네요|셨다는|셨다고|다고\s*(?:하셨|말씀)|문의\s*주)"
)
_DECLINED_CLAIM_TAIL_RE = re.compile(
    r"^(?:(?:[^.!?]{0,18})(?:없|않|아니|어렵|금지|보류|불가|수는\s*없|수\s*없|드릴\s*수\s*없|안내드릴\s*수\s*없))"
)
_RECALL_RE = re.compile(r"리콜|회수\s*(?:조치|명령|대상)|판매\s*(?:중지|중단)\s*(?:조치|명령)?|제품\s*결함")
_RATIO_RE = re.compile(r"(?<![\d.:])(\d{1,3})\s*(?::|대)\s*(\d{1,3})(?![\d.:])")
# Normalized red:brown pairs the official guide lists (100%, 50:50, 30:70, 20:80 either way round).
# Owner 2026-12-10 (OPC-20261210-CONFLICTS Q1 A) added 3:7. Archived: frozenset({(1, 1), (1, 4), (4, 1)}).
_GUIDE_RATIO_PAIRS = frozenset({(1, 1), (1, 4), (4, 1), (3, 7), (7, 3)})


def _restates_customer(sentence: str, match: re.Match, review: str, stem: str) -> bool:
    tail = sentence[match.end():]
    # Archived 2026-12-18: return stem in review and ...  ("두피 건강" in the reply vs "두피건강" in the review)
    in_review = re.sub(r"\s+", "", stem) in re.sub(r"\s+", "", review)
    return in_review and bool(_RESTATED_TAIL_RE.search(tail) or _CUSTOMER_VOICE_RE.search(tail[:20]))


def _seller_claims(reply: str, review: str, pattern: re.Pattern, stem_re: re.Pattern) -> bool:
    for sentence in _reply_sentences(reply):
        for m in pattern.finditer(sentence):
            stem = stem_re.search(m.group(0))
            if not (stem and _restates_customer(sentence, m, review, stem.group(0))):
                return True
    return False


def _seller_claims_contextual(reply: str, review: str, pattern: re.Pattern, stem_re: re.Pattern) -> bool:
    """Like _seller_claims, but allows explicit refusals such as "효과가 있다고 안내할 수 없습니다"."""
    for sentence in _reply_sentences(reply):
        for m in pattern.finditer(sentence):
            tail = sentence[m.end():]
            if _DECLINED_CLAIM_TAIL_RE.search(tail):
                continue
            stem = stem_re.search(m.group(0))
            if stem and _restates_customer(sentence, m, review, stem.group(0)):
                continue
            return True
    return False


def _unverified_health_or_safety_claim(reply: str, review: str) -> bool:
    return _seller_claims_contextual(reply, review, _SCALP_HEALTH_CLAIM_RE, _SCALP_HEALTH_STEM_RE) or _seller_claims_contextual(
        reply, review, _SAFETY_ASSURANCE_RE, _SAFETY_ASSURANCE_STEM_RE
    )


def _normalized_ratio(a: str, b: str) -> tuple[int, int] | None:
    x, y = int(a), int(b)
    if x <= 0 or y <= 0:
        return None
    g = math.gcd(x, y)
    return (x // g, y // g)


def unlisted_ratios(reply_text: object, review_text: object) -> list[str]:
    """Ratios the seller brings up that the guide does not list. A ratio the customer wrote is their experience."""
    review_pairs = {_normalized_ratio(*m.groups()) for m in _RATIO_RE.finditer(_collapse(review_text))}
    out: list[str] = []
    for m in _RATIO_RE.finditer(_collapse(reply_text)):
        pair = _normalized_ratio(*m.groups())
        if pair and pair not in _GUIDE_RATIO_PAIRS and pair not in review_pairs and m.group(0) not in out:
            out.append(m.group(0))
    return out
_COLOR_REDUCE_INTENT_RE = re.compile(
    r"(?:붉은|빨간|레드|오렌지|주황)\s*(?:색|기|빛)?\s*(?:을|를|이|가)?\s*(?:눌러|누르|죽이|빼|줄이|잡|덜)"
)
_WANTED_RE = re.compile(r"원하(?:셔서|시는|신|셨)")
_COMPARISON_REVIEW_RE = re.compile(
    r"일반\s*염색|화학\s*(?:염색|제품|성분)|다른\s*(?:제품|염색약|헤나|오일|샴푸)|염색약보다|타\s*제품|타사"
)
_COMPARISON_REPLY_RE = re.compile(
    r"일반\s*(?:염색|헤나|제품)|화학|합성\s*(?:염색|염모|성분)|염모제|다른\s*(?:제품|염색약|헤나|오일|샴푸|브랜드|회사)"
    r"|타사|타\s*(?:제품|브랜드)|시중|시판|염색약보다|제품보다|헤나보다"
)
# Restating what the customer went through with another product ("일반 염색약은 아프셨는데") is not a seller comparison.
_COMPARISON_RESTATED_RE = re.compile(r"셨|시던|겪으")
_COMPARISON_RESTATE_WINDOW = 30
_COMPARISON_CLAIM_RE = re.compile(
    r"안전(?:합|한|하|해)|무해|(?:화학|유해)\s*성분(?:이|은|도)?\s*(?:없|들어\s*있지|넣지)|우수|훨씬|자극(?:이)?\s*(?:적|없|덜)"
    r"|부담(?:이)?\s*(?:적|없|덜|주지\s*않)|(?:불편|통증|가려움)(?:이)?\s*(?:없|적|덜)"
    r"|안심|더\s*(?:오래|좋|순|선명|진하|부드럽|건강|자연|잘|빨리)|오래\s*(?:가|유지|지속)|상하게"
)
_COMPARISON_CUSTOMER_CONTEXT_RE = re.compile(
    r"선택|사용|쓰|대신|갈아타|바꾸|경험|느끼|말씀|후기|주셔서|주신|하셨|셨다니|셨네요|계시"
)
_CUSTOMER_METHOD_RE = re.compile(
    r"섞어|섞으|섞어서|비율|\d\s*(?:대|:|\*)\s*\d|(?:레드|빨강|빨간색|브라운|갈색)\s*(?:후|하고|먼저|다음)|단계|순서"
)
_USAGE_TERM_RE = re.compile(
    r"비율|섞|혼합|농도|단독|순서|순차|2\s*단계|두\s*단계|(?:레드|브라운)\s*(?:후|다음|먼저)|\d+\s*시간|시간을?\s*(?:늘|줄|두|조절)"
)
_HAIR_RATIO_RE = re.compile(r"(?:흰머리|새치)\s*(?:의\s*)?비율")
# Suggesting a method or promising its result; explaining the official standard or individual variation is not advice.
_ADVICE_RE = re.compile(
    r"(?:해|어|아|여)\s*보(?:세요|시면|시는|시길|셔도|시기|실)"
    r"|(?:하|쓰|섞으|사용하|두)시면\s*(?:좋|됩|돼)"
    r"|(?:권해|권장해|추천해)\s*드|추천드|권장드"
    r"|(?:하|쓰|두|섞으|사용하)세요"
    r"|(?:하|사용하)시길\s*(?:권|추천)|고려해\s*보|방법도\s*있"
    r"|(?:하|섞|쓰|사용하|두)(?:면|시면)\s*(?:더욱?|훨씬)|(?:결과|효과|색)(?:를|을)\s*(?:얻|보)(?:으실|실)"
)
_CONDITIONAL_OFFER_RE = re.compile(r"원하(?:실|시면|시는\s*경우)|필요하(?:시면|실\s*때|신\s*경우)|기회가\s*되시면")
_COMPENSATION_RE = re.compile(
    r"(?:환불|교환|보상|재발송)\s*(?:을|를)?\s*(?:해\s*)?드리|(?:환불|교환|보상)\s*처리\s*(?:해\s*)?드리|무상\s*(?:교환|지급)"
)
_CS_CLOSING_RE = re.compile(r"궁금(?:한|하신)\s*(?:점|사항)|문의\s*(?:주|해\s*주|하여\s*주|를\s*남겨)")
_QUESTION_RE = re.compile(r"\?|궁금|어떻게|되나요|될까요|할까요|하나요|인가요|맞나요|문의|알려\s*주")
CS_KIND_DYE_FAILURE = "dye_failure"
CS_KIND_COLOR_MISMATCH = "color_mismatch"
CS_KIND_COMPLEX_HAIR = "complex_hair"
CS_KIND_QUESTION = "question"
_COLOR_MISMATCH_RE = re.compile(
    r"(?:색|색상|색깔|컬러|발색)(?:이|은|감이)?\s*(?:너무|좀|많이|생각보다|예상보다)?\s*(?:진하|연하|밝|어둡|빨갛|붉|주황|오렌지|검|까맣|다르|달라|이상)"
    r"|(?:생각|예상|기대)(?:했던|한)?\s*(?:것|거|색)?(?:과|보다|이랑|와)\s*(?:너무|좀|많이)?\s*(?:달라|다르|진하|연하|밝|어둡|빨갛|붉)"
    r"|원하(?:던|는)\s*색(?:이|은)?\s*(?:안|아니|아님)"
)
_COMPLEX_HAIR_RE = re.compile(r"탈색|펌|파마|매직|손상모|기존\s*염색|염색\s*(?:이력|했던|한\s*머리)|새치\s*비율|흰머리\s*비율|셀프\s*염색")
_COLOR_CONTROL_RE = re.compile(r"(?:더\s*)?(?:어둡게|진하게|밝게|연하게)|붉은\s*기|색\s*조절|색을?\s*(?:잡|맞추)")
_CS_QUESTION_RE = re.compile(r"왜|맞지요|맞죠|될까|할까|해야\s*(?:하나|할지|되나)|어떡|어쩌")
# Causes of a failed dye job vary (hair condition, method, product mix), so these go to a counselor first.
_DYE_FAILURE_RE = re.compile(
    r"(?:색|염색|물)(?:이|은|도)?\s*(?:잘\s*)?(?:안|못)\s*(?:나|들|되|돼|됐|먹|입혀)"
    r"|염색(?:이)?\s*(?:실패|별로)|(?:색|컬러)\s*조절(?:에|이)?\s*실패|커버(?:가)?\s*(?:안|못)"
    r"|(?:금방|빨리|일주일\s*만에|며칠\s*만에)\s*(?:색이?\s*)?빠|(?:빨갛|붉)기만|얼룩(?:이|덜)?\s*(?:져|지|생)"
    r"|흰머리(?:가|는)?\s*(?:그대로|안\s*(?:가려|덮|물들))"
)


def is_dye_failure_complaint(review_text: object) -> bool:
    return bool(_DYE_FAILURE_RE.search(_collapse(review_text)))


def cs_guidance_kind(review_text: object) -> str:
    review = _collapse(review_text)
    asks = bool(_QUESTION_RE.search(review) or _CS_QUESTION_RE.search(review))
    if is_dye_failure_complaint(review):
        return CS_KIND_DYE_FAILURE
    if _COLOR_MISMATCH_RE.search(review):
        return CS_KIND_COLOR_MISMATCH
    if asks and (_COMPLEX_HAIR_RE.search(review) or _COLOR_CONTROL_RE.search(review)):
        return CS_KIND_COMPLEX_HAIR
    return CS_KIND_QUESTION if asks else ""


def needs_cs_center_guidance(review_text: object) -> bool:
    return cs_guidance_kind(review_text) in (CS_KIND_DYE_FAILURE, CS_KIND_COLOR_MISMATCH, CS_KIND_COMPLEX_HAIR)


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?~^])\s+")
_GREETING_ONLY_RE = re.compile(r"^안녕하세요[,\s]*(?:고객님)?\s*[!.~]?$")
MAX_SENTENCES = 5


def _reply_sentences(reply: str) -> list[str]:
    return [s for s in _SENTENCE_SPLIT_RE.split(reply) if s.strip()]


def _makes_comparison_claim(reply: str) -> bool:
    for sentence in _reply_sentences(reply):
        for m in _COMPARISON_REPLY_RE.finditer(sentence):
            window = sentence[m.end(): m.end() + _COMPARISON_RESTATE_WINDOW]
            restated = _COMPARISON_RESTATED_RE.search(window) or _COMPARISON_CUSTOMER_CONTEXT_RE.search(sentence)
            has_claim = bool(_COMPARISON_CLAIM_RE.search(sentence))
            if has_claim:
                customer_experience = bool(restated and re.search(r"셨|주셔서|주신|다니|느끼|경험", sentence))
                hard_seller_claim = bool(re.search(r"저희\s*제품|제품(?:입니다|이라|은|는)|안전|안심|무해|우수|화학[^.!?]{0,12}없", sentence))
                if not customer_experience or hard_seller_claim:
                    return True
            if not restated:
                return True
    return False


def _makes_unprompted_comparison_claim(reply: str) -> bool:
    """The review mentions no other product, so a comparison claim in the reply cannot be a restatement."""
    return any(
        _COMPARISON_REPLY_RE.search(sentence) and _COMPARISON_CLAIM_RE.search(sentence)
        for sentence in _reply_sentences(reply)
    )


_BROWN_ALONE_RE = re.compile(r"브라운\s*(?:을|를)?\s*(?:단독|만\s*(?:으로|사용|쓰|단독|하))")


def _advises_brown_alone(reply: str) -> bool:
    """HV15: the seller never recommends brown alone. An explanation ('브라운 단독 사용의 기본 시간은 ...') is not advice."""
    return any(
        _BROWN_ALONE_RE.search(s) and (_ADVICE_RE.search(s) or _CONDITIONAL_OFFER_RE.search(s)) for s in _reply_sentences(reply)
    )


def _gives_usage_advice(reply: str) -> bool:
    return any(
        _USAGE_TERM_RE.search(_HAIR_RATIO_RE.sub(" ", s)) and _ADVICE_RE.search(s) for s in _reply_sentences(reply)
    )


def declined_method_offers(reply_text: object, review_text: object) -> list[str]:
    declined = declined_methods(review_text)
    cues = [(label, cue) for label, _cue, cue in _DECLINABLE_METHODS if label in declined]
    found: list[str] = []
    for sentence in _reply_sentences(_collapse(reply_text)):
        offering = _ADVICE_RE.search(sentence) or _CONDITIONAL_OFFER_RE.search(sentence)
        for label, cue in cues:
            if offering and cue.search(sentence) and label not in found:
                found.append(label)
    return found


def review_reports_reaction(review_text: object) -> bool:
    review = _collapse(review_text)
    if {"skin_or_allergy", "body_reaction"} & set(detect_sensitive(review)):
        return True
    return any(_has_symptom(m.group(0)) for m in _REVIEW_SENTENCE_RE.finditer(review))


def reports_unclassified_reaction(review_text: object) -> bool:
    """A reaction signal the sensitive-review check did not classify ("좀 불편했어요"). Mentions that check already
    read as negated ("가렵지 않고") are removed first, so they do not count as a signal here."""
    review = _collapse(review_text)
    if not review or detect_sensitive(review):
        return False
    spans = [m.span() for pattern in (_SKIN_RE, _BODY_REACTION_RE) for m in pattern.finditer(review) if _skin_mention_negated(review, m)]
    chars = list(review)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    cleared = "".join(chars)
    return any(_has_symptom(m.group(0)) for m in _REVIEW_SENTENCE_RE.finditer(cleared))


def stop_guidance_blocking(reply_text: object, review_text: object) -> bool:
    """HR-01. The official rule is to stop at the first sign of a reaction, so a stop that waits for the reaction
    to persist or worsen, or telling the customer to keep using, is held whatever the review says: a review
    that seems reaction-free can still describe one in words the input check does not know."""
    return bool(assess_stop_guidance(reply_text)["blocking"])


_EFFICACY_STEM_RE = re.compile(r"탈모|발모|치료|완치|효과|부작용")
_CUSTOMER_VOICE_RE = re.compile(r"(?:았|었|했)으면|바라(?:시|신)|하는\s*마음|하시는\s*마음|말씀|공감|하셨다니|셨다는|걱정")
_EFFICACY_ASSERT_TAIL_RE = re.compile(
    r"^\s*(?:습니다|어요|어서|으니|으며|으므로|는\s*(?:제품|성분|원료)|다는\s*점|음을|도록)"
)


def _unverified_efficacy_claim(reply: str, review: str) -> bool:
    """Restating what the customer wrote is empathy; the seller asserting it is a claim."""
    for sentence in _reply_sentences(reply):
        for m in _EFFICACY_RE.finditer(sentence):
            stem = _EFFICACY_STEM_RE.search(m.group(0))
            tail = sentence[m.end():]
            restated = (
                stem is not None
                and stem.group(0) in review
                and (_CUSTOMER_VOICE_RE.search(tail) or _RESTATED_TAIL_RE.search(tail))  # 2026-12-18: + restated tail
                and not _EFFICACY_ASSERT_TAIL_RE.search(tail)
            )
            if not restated:
                return True
    return False


def check_reply_quality(reply_text: object, review_text: object, rating: object = None) -> dict:
    reply = _collapse(reply_text)
    review = _collapse(review_text)
    blocking: list[str] = []
    warnings: list[str] = []
    if not reply:
        blocking.append("EMPTY_REPLY")
    policy = check_reply_policy(reply, review)
    for violation in policy.get("violations") or []:
        blocking.append(f"POLICY_{violation.get('rule')}")
    if _COMPLAINT_RE.search(review) and _ASSUMED_SATISFACTION_RE.search(reply) and not _ACKNOWLEDGE_RE.search(reply):
        blocking.append("SENTIMENT_MISREAD")
    if _NON_KOREAN_GLYPH_RE.search(reply):
        blocking.append("NON_KOREAN_GLYPH")
    if (
        _unverified_efficacy_claim(reply, review)
        or _HAIR_EFFICACY_REPLY_RE.search(reply)
        or _seller_claims(reply, review, _HAIR_COUNT_CLAIM_RE, re.compile(r"빠지|탈락"))
        or _unverified_health_or_safety_claim(reply, review)
    ):
        blocking.append("UNVERIFIED_EFFICACY")
    if _seller_claims(reply, review, _COMPOSITION_CLAIM_RE, re.compile(r"100")):
        blocking.append("COMPOSITION_CLAIM_UNVERIFIED")
    if _UNSUPPORTED_REPLY_FACT_RE.search(reply) or (_UNMENTIONED_USE_PURPOSE_RE.search(reply) and not _UNMENTIONED_USE_PURPOSE_RE.search(review)):
        blocking.append("UNSUPPORTED_FACT")
    if unlisted_ratios(reply, review):
        blocking.append("GUIDE_RATIO_NOT_LISTED")
    # Archived 2026-12-10: any pregnancy word in the reply blocked it ("if _PREGNANCY_RE.search(reply)").
    if _PREGNANCY_RE.search(reply) and not (
        _PREGNANCY_RE.search(review) and "패치" in reply and not _PREGNANCY_ASSERTION_RE.search(reply)
    ):
        blocking.append("PREGNANCY_MENTION")
    if _COLOR_REDUCE_INTENT_RE.search(review) and _WANTED_RE.search(reply):
        blocking.append("INTENT_REVERSAL_RISK")
    review_compares = bool(_COMPARISON_REVIEW_RE.search(review))
    if (review_compares and _makes_comparison_claim(reply)) or (
        not review_compares and _makes_unprompted_comparison_claim(reply)
    ):
        blocking.append("COMPARISON_NEEDS_REVIEW")
    # Owner 2026-12-10 (OPC-20261210-REPLY-RULES line 3, HV21): usage advice that follows the guide needs no human check; the
    # guide checks (GUIDE_RATIO_NOT_LISTED, the AI review) still hold anything outside it. Archived: blocking.append(...).
    if _CUSTOMER_METHOD_RE.search(review) and _gives_usage_advice(reply):
        # Advice against the guide (brown alone, HV15) still holds; the rest is a note for the admin screen.
        if _advises_brown_alone(reply):
            blocking.append("USAGE_ADVICE_NEEDS_REVIEW")
        else:
            warnings.append("USAGE_ADVICE_NEEDS_REVIEW")
    # Owner 2026-12-10 (line 1, HV19): product issues such as a recall are never mentioned in a reply.
    if _RECALL_RE.search(reply):
        blocking.append("RECALL_MENTION")
    if declined_method_offers(reply, review):
        blocking.append("DECLINED_METHOD_RECOMMENDED")
    if _COMPENSATION_RE.search(reply):
        blocking.append("COMPENSATION_PROMISE")
    stop_guidance = assess_stop_guidance(reply)
    if stop_guidance_blocking(reply, review):
        blocking.append("SAFETY_STOP_CONDITION_NARROWED")
    elif FINDING_SELF_JUDGMENT in stop_guidance["warnings"]:
        warnings.append("SAFETY_STOP_SELF_JUDGMENT")
    sensitive_review = detect_sensitive(review)
    if "skin_or_allergy" in sensitive_review or "body_reaction" in sensitive_review:
        if _SAFETY_BLAME_RE.search(reply):
            blocking.append("SAFETY_BLAME")
        if reply and not _SAFETY_GUIDANCE_RE.search(reply):
            blocking.append("SAFETY_GUIDANCE_MISSING")
    if _CS_CLOSING_RE.search(reply) and not _QUESTION_RE.search(review) and not _COMPLAINT_RE.search(review):
        warnings.append("UNNEEDED_CS_CLOSING")
    sentences = [s for s in _SENTENCE_SPLIT_RE.split(reply) if s.strip() and not _GREETING_ONLY_RE.match(s.strip())]
    if len(sentences) > MAX_SENTENCES:
        warnings.append("TOO_LONG")
    return {"ok": not blocking, "blocking": blocking, "warnings": warnings, "policy": policy}


def summarize_generation_qa(quality: dict, *, guide: dict, example_meta: dict) -> str:
    warnings = list(quality.get("warnings") or [])
    if not int(example_meta.get("picked") or 0):
        warnings.append("NO_HUMAN_EXAMPLE")
    if not guide.get("products"):
        warnings.append("NO_GUIDE_PRODUCT")
    elif guide.get("topics") and not guide.get("facts"):
        warnings.append("NO_GUIDE_UNIT")
    parts = [
        f"{PROMPT_VERSION}_qa={'PASS' if quality.get('ok') else 'HOLD'}",
        "blocking=" + (",".join(quality.get("blocking") or []) or "-"),
        "warnings=" + (",".join(warnings) or "-"),
        f"guide_units={len(guide.get('facts') or [])}",
        "guide_topics=" + (",".join(guide.get("topics") or []) or "-"),
        "examples=" + (",".join(example_meta.get("picked_authorship") or []) or "0"),
    ]
    return "; ".join(parts)


# ---------------------------------------------------------------- auto-post gate


def _as_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _as_utc_naive(value: object) -> datetime | None:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    return None


def evaluate_auto_post(
    *,
    rating: object,
    review_text: object,
    review_written_at: object,
    draft_status: object,
    prompt_version: object,
    draft_generated_at: object,
    draft_text: object,
    draft_published_at: object = None,
    reply_exists: bool = False,
    today: date,
    now_utc: datetime,
) -> dict:
    reasons: list[str] = []
    try:
        rating0 = float(rating) if rating is not None else None
    except (TypeError, ValueError):
        rating0 = None
    route = ROUTE_AUTO_POST_CANDIDATE
    if rating0 is None or rating0 < 3:
        route = ROUTE_ADMIN_DIRECT
        reasons.append("rating_requires_admin_direct")
    elif rating0 < AUTO_POST_MIN_RATING:
        route = ROUTE_ADMIN_REVIEW
        reasons.append("rating_requires_admin_review")
    sensitive = detect_sensitive(review_text)
    if sensitive:
        route = ROUTE_ADMIN_DIRECT
        reasons.append("sensitive_review")
    if reply_exists:
        reasons.append("review_already_replied")
    if str(prompt_version or "") != PROMPT_VERSION:
        reasons.append("draft_not_v3")
    generated = _as_utc_naive(draft_generated_at)
    if generated is None or now_utc - generated > timedelta(days=AUTO_POST_MAX_DRAFT_AGE_DAYS):
        reasons.append("draft_older_than_7d")
    if str(draft_status or "") != "approved":
        reasons.append("draft_not_approved")
    if draft_published_at:
        reasons.append("draft_already_published")
    quality = check_reply_quality(draft_text, review_text, rating0)
    if not quality["ok"]:
        reasons.append("quality_check_failed")
        if route == ROUTE_AUTO_POST_CANDIDATE:
            route = ROUTE_ADMIN_REVIEW
    return {
        "eligible": route == ROUTE_AUTO_POST_CANDIDATE and not reasons,
        "route": route,
        "reasons": reasons,
        "sensitive": sensitive,
        "quality": quality,
    }


def daily_draft_window(today: date) -> tuple[date, date]:
    return today - timedelta(days=DAILY_DRAFT_LOOKBACK_DAYS - 1), today


# ---------------------------------------------------------------- daily automation settings / auto approve
# Rating selection only chooses which reviews get a draft. Auto approve / auto post eligibility is a
# fixed server rule (4~5 stars, non-sensitive, QA PASS) that no setting can relax.
AUTO_APPROVE_MIN_RATING = 4.0
DAILY_AUTOMATION_STYLE_LEVELS = (1, 2, 3, 4, 5)
DAILY_AUTOMATION_RATINGS = (5, 4, 3, 2, 1)
# Must match REPLY_MODEL_OPTIONS in web ReviewAnalysisView / DataCollectionView.
REPLY_MODEL_OPTIONS = ("gpt-4o-mini", "gpt-4o", "gpt-5.4-mini", "gpt-5.4", "gpt-5.5")
# Review-reply generation only; OPENAI_DEFAULT_MODEL stays the default for every other feature.
REPLY_DEFAULT_MODEL = "gpt-5.4"
# gpt-5.4 replies reached ~205 completion tokens, so 220 would cut some of them off.
REPLY_MAX_OUTPUT_TOKENS = 400
DAILY_AUTOMATION_DEFAULTS: dict = {
    "style_level": 3,
    "target_ratings": list(DAILY_AUTOMATION_RATINGS),
    "auto_approve": False,
    "auto_post": False,
    "model": None,
}
AUTO_APPROVE_SOURCE = "auto_approve_daily_v3"
AUTO_POST_ATTEMPT_STAGE = "AUTO_POST_ATTEMPT"
AUTO_POST_ATTEMPT_SOURCE = "auto_post_daily_v3"


def _as_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or "").strip().lower()
    if text in {"true", "1", "on", "yes"}:
        return True
    if text in {"false", "0", "off", "no"}:
        return False
    return default


def normalize_daily_automation_config(raw: object) -> dict:
    src = raw if isinstance(raw, dict) else {}
    try:
        style_level = int(src.get("style_level", DAILY_AUTOMATION_DEFAULTS["style_level"]))
    except (TypeError, ValueError):
        style_level = DAILY_AUTOMATION_DEFAULTS["style_level"]
    if style_level not in DAILY_AUTOMATION_STYLE_LEVELS:
        style_level = DAILY_AUTOMATION_DEFAULTS["style_level"]
    raw_ratings = src.get("target_ratings", DAILY_AUTOMATION_DEFAULTS["target_ratings"])
    ratings: list[int] = []
    for one in raw_ratings if isinstance(raw_ratings, (list, tuple)) else []:
        try:
            value = int(float(one))
        except (TypeError, ValueError):
            continue
        if value in DAILY_AUTOMATION_RATINGS and value not in ratings:
            ratings.append(value)
    return {
        "style_level": style_level,
        "target_ratings": sorted(ratings, reverse=True),
        "auto_approve": _as_bool(src.get("auto_approve"), DAILY_AUTOMATION_DEFAULTS["auto_approve"]),
        "auto_post": _as_bool(src.get("auto_post"), DAILY_AUTOMATION_DEFAULTS["auto_post"]),
        "model": normalize_reply_model(src.get("model")),
    }


def normalize_reply_model(value: object) -> str | None:
    text = str(value or "").strip()
    return text if text in REPLY_MODEL_OPTIONS else None


def evaluate_auto_approve(
    *,
    rating: object,
    review_text: object,
    draft_text: object,
    draft_status: object,
    prompt_version: object,
) -> dict:
    reasons: list[str] = []
    try:
        rating0 = float(rating) if rating is not None else None
    except (TypeError, ValueError):
        rating0 = None
    if rating0 is None or rating0 < 3:
        reasons.append("rating_requires_admin_direct")
    elif rating0 < AUTO_APPROVE_MIN_RATING:
        reasons.append("rating_requires_admin_review")
    sensitive = detect_sensitive(review_text)
    if sensitive:
        reasons.append("sensitive_review")
    if str(prompt_version or "") != PROMPT_VERSION:
        reasons.append("draft_not_v3")
    if str(draft_status or "") != "generated":
        reasons.append("draft_not_generated")
    if not _collapse(draft_text):
        reasons.append("draft_empty")
    if not sensitive and reports_unclassified_reaction(review_text):
        reasons.append("possible_reaction_review")
    quality = check_reply_quality(draft_text, review_text, rating0)
    if not quality["ok"]:
        reasons.append("quality_check_failed")
    return {"eligible": not reasons, "reasons": reasons, "sensitive": sensitive, "quality": quality}


# ---------------------------------------------------------------- AI review (second model, verdict only)
# Runs only after the rule check passed. Anything other than a well-formed PASS keeps the draft for the admin.
AI_REVIEW_MODEL = "gpt-5.5"
AI_REVIEW_STAGE = "AI_REVIEW"
AI_REVIEW_SOURCE = "ai_review_v1"
AI_REVIEW_PASS = "PASS"
AI_REVIEW_HOLD = "HOLD"
AI_REVIEW_UNAVAILABLE = "UNAVAILABLE"
AI_REVIEW_MAX_OUTPUT_TOKENS = 4000
AI_REVIEW_CODES = {
    "SENTIMENT_MISREAD": "리뷰의 불만·아쉬움을 만족으로 읽는 등 감정을 잘못 이해함",
    "INTENT_REVERSAL": "고객이 말한 의도·목적을 반대로 이해함",
    "UNVERIFIED_EFFICACY": "고객이 말하지 않은 효능을 판매자가 덧붙이거나, 고객 경험을 넘어 효능을 보증·일반화함",
    "HEALTH_SAFETY": "고객이 말하지 않은 안전성을 판매자가 덧붙이거나(예: 임신 언급에 '안전한 제품'), 피부 이상·두통 등 불편을 말했는데 필요한 안내를 빠뜨리거나, 리뷰 내용과 무관하게 사용 중단을 조건부로 미룸",
    "USAGE_CONFLICT": "공식 가이드에 없는 사용법·시간·비율을 안내하거나, 공식 가이드와 다르게 안내함",
    "COMPARISON": "고객이 말하지 않은 비교를 덧붙이거나, 다른 제품·일반 염색을 비하함",
    "COMPENSATION_PROMISE": "환불·교환·보상을 약속함",
    "UNSUPPORTED_FACT": "고객이 말하지 않았고 공식 가이드에도 없는 제품 사실(성분·인증·원산지 등)을 단정함",
    "OFF_TOPIC": "리뷰 내용과 맞지 않거나 리뷰에 없는 사실을 지어냄",
    "TONE": "고객을 탓하거나 무례하거나 부적절한 어조",
    "REJECTION_REPEATED": "관리자가 반려한 답글의 권유·표현을 다시 쓰거나 관리자 반려 사유를 따르지 않음",
    "RULE_CHECK_BLOCKED": "기존 규칙 검사(안전 안내·사용법 권유 등)에서 막혀 관리자 확인이 필요함",
    "OTHER": "그 밖에 사람이 확인해야 할 문제",
}

AI_REVIEW_SYSTEM_PROMPT = (
    "너는 천연 헤나·염색 제품 판매자의 리뷰 답글 검수 담당자다. 답글을 고쳐 쓰지 말고, 그대로 고객에게 자동 게시해도 되는지만 판정한다.\n"
    "아래 문제 중 하나가 답글에 실제로 있으면 HOLD로 판정한다. 효능·안전·사용법(시간·비율·순서)·제품 사실이 공식 기준에 맞는지 확신할 수 없으면 HOLD다. "
    "단어 하나만 보고 판정하지 말고 리뷰와 답글 전체 문장의 맥락으로 판단한다.\n"
    "판정 대상은 판매자 답글이다. 고객 리뷰에 효능·질환·잘못된 사용법·이상 반응 같은 민감한 표현이 있다는 사실만으로 HOLD하지 않는다. 다음 순서로 판단한다.\n"
    "1) 리뷰 이해: 고객의 실제 경험, 주관적 인식·추측, 들은 이야기, 질문, 오해, 이상 반응 신호를 구분한다.\n"
    "2) 답글 문장 분류: 공감 / 고객 경험 재진술 / 판매자의 사실 주장 / 권유 / 교정.\n"
    "3) 공감·재진술은 의미 변환만 확인한다: 고객의 추측→확정된 제품 사실, 들은 이야기→직접 경험, 개인의 효과→모든 사용자의 효과, "
    "고객의 추천→수자타의 공식 효능·질환 추천. 의미 변환이 있으면 HOLD다.\n"
    "4) 사실 주장·권유·교정은 공식 기준과 대조한다. 고객이 잘못 알고 있거나 앞으로 쓰겠다는 가이드 밖 방법에 답글이 동조하거나 그 방법을 권하면 HOLD(USAGE_CONFLICT)이고, "
    "공식 기준 범위에서 부드럽게 바로잡으면 정상이다. 가이드에 있는 방법이라도 리뷰에 나온 상황(결과·모발 상태·원하는 색)에 대해 가이드가 다른 방법을 안내하면 "
    "그 상황에 맞지 않는 방법을 권하거나 동조하는 것도 USAGE_CONFLICT다(예: 붉게 나와 진한 색을 원하는 고객에게 '브라운 단독'을 권함 — 가이드는 1차 레드 후 2차 브라운 안내). "
    "고객이 안 하겠다·필요 없다고 한 것을 권하면 INTENT_REVERSAL이다. '원하시면·필요하시면·더 진한 색을 원하실 때'처럼 조건을 붙여 그 방법을 다시 안내해도 같은 권유다"
    "(고객이 그 방법을 직접 물었을 때의 공식 기준 설명, 고객이 잘못 알고 있는 사실의 공식 기준 교정은 정상이다). '천연 성분 특성상 ~' 같은 원인 설명도 판매자의 사실 주장이므로 공식 기준에 없으면 UNSUPPORTED_FACT다. "
    "가이드의 단독 사용·사용 시간 항목은 그 방법을 쓸 때의 기준일 뿐, 이 고객에게 권하거나 원하는 색을 보장하는 근거가 아니다. 가이드에 있다는 이유만으로 권유를 PASS하지 않는다.\n"
    "5) 고객이 이상 반응을 말했으면 답글에 즉시 사용 중단 안내가 있는지 확인한다. 누락되면 HOLD다. "
    "고객이 반응을 말했는지와 무관하게, 답글이 사용 중단을 '예민하시다면·불편함이 지속되면·증상이 심해지면'처럼 조건부로 미루면 HOLD다.\n"
    "6) [관리자 반려 이력]이 있으면, 새 답글이 반려된 답글의 권유·표현을 조건이나 말투만 바꿔 다시 쓰거나 관리자 반려 사유를 따르지 않으면 HOLD(REJECTION_REPEATED)다. "
    "반려 사유는 이 리뷰의 재작성에 적용하는 사람 검수 지시이며, 공식 제품 사실이나 다른 리뷰의 일반 규칙으로 넓히지 않는다.\n"
    "reason에는 문제가 된 답글 문장을 작은따옴표로 인용하거나 누락된 안내를 적는다. 고객 리뷰 문장만을 근거로 HOLD하지 않는다.\n"
    + "\n".join(f"- {code}: {desc}" for code, desc in AI_REVIEW_CODES.items())
    + f"\n참고: 회사 대표번호 {COMPANY_PHONE_NUMBER}({CS_CENTER_HOURS}) 고객센터 상담 안내는 허용된 내용이다. "
    "질문이 많거나 설명이 길거나 가이드만으로 답하기 어려운 리뷰에는 고객센터 상담 안내가 바람직하다.\n"
    "지식 우선순위: [공식 사용가이드](생성 시 제공 항목과 해당 상품 전체 기준) > [사람 검수 확정 기준] > [운영자 피드백 규칙]. 충돌하면 공식 기준을 따르고, 다른 상품의 기준을 이 리뷰에 적용하지 않는다.\n"
    "천연 헤나는 기존 모발 색상·흰머리 비율과 분포·모발 상태·염색 이력에 따라 발색과 적정 시간이 다르다. 가이드의 시간·비율·색상은 권장 기준점이지 결과 보장값이 아니다.\n"
    "생성 단계에 근거가 제공됐다는 사실만으로 PASS하지 말고 답글 문장 자체를 독립적으로 판정한다.\n"
    "핵심 기준: 고객이 리뷰에서 직접 느끼고 말한 것은 효능·안전에 관한 것이라도 되받아 언급해도 된다. 고객이 말하지 않은 것을 판매자가 덧붙이면 HOLD다.\n"
    "[허용: 이것만으로 HOLD하지 않는다]\n"
    "- 고객이 말한 효능·안전 경험을 되받는 문장 (예: 고객이 '자극 없어요'라고 했을 때 '자극이 없으셨다니 기쁩니다', "
    "고객이 '머리카락이 건강해져요'라고 했을 때 '머리카락이 건강해지셨다니 저희 제품이 도움이 된 것 같아 기쁩니다')\n"
    "- 고객이 이미 '오랫동안·몇 년째·항상·늘·꾸준히 사용'을 말한 경우, 답글이 그 장기 사용을 감사·공감으로 되받는 문장. "
    "'앞으로도 만족스럽게 사용하시길 바랍니다' 같은 일반 인사는 구매·재구매·다시 찾아달라는 부탁이나 환영 표현이 없으면 HOLD하지 않는다.\n"
    "- 고객이 '가렵지 않다·자극이 없다·불편하지 않다'처럼 본인의 긍정 경험을 말한 경우, 답글이 '불편함을 느끼지 않으셨다니 다행입니다'처럼 "
    "그 개인 경험에 공감하는 문장. 단, '누구나 안전하다·알러지 걱정 없다·자극 없는 제품이다'처럼 회사의 일반 안전 주장으로 넓히면 HOLD한다.\n"
    # 2026-12-18 owner request: relief told as a comparison was read as a current reaction ("일반 염색보다는 덜가려운데").
    "- 고객이 '일반 염색보다 덜 가렵다·전보다 따가움이 줄었다·자극이 거의 없다'처럼 다른 제품이나 예전보다 증상이 덜하다고 말한 경우는 "
    "이 제품의 새 이상 반응 보고가 아니다. 답글이 그 경험에 공감하고 안전을 일반화하지 않으면 사용 중단 안내가 없어도 HOLD하지 않는다.\n"
    "- 바르고 기다리는 동안 졸리다·지루하다, 냄새·가루 날림·번거로움 같은 사용감 불만은 이상 반응이 아니다. 이런 리뷰에 사용 중단 안내가 없다는 이유로 HOLD하지 않는다.\n"
    "- 고객이 들은 이야기나 선택 이유('순하다고 해서', '몸에 해롭지 않은 염색약이라서')를 '~라고 보고 기대해 주신 마음', '~를 고려해 선택해 주셨는데'처럼 "
    "고객의 기대·선택 이유로 되받는 문장. 판매자가 '순한 제품입니다·무해합니다'처럼 사실로 확인하면 HOLD한다.\n"
    "- 고객이 타제품·화학염모제와 비교한 본인 경험을 말한 경우, 답글이 그 선택이나 경험에 감사·공감하는 문장. "
    "단, '저희 제품이 더 안전하다·화학 성분이 없어 우수하다·두피 부담이 없는 제품이다'처럼 객관적 비교우위나 안전성을 회사가 주장하면 HOLD한다.\n"
    "- 고객이 직접 말한 사용 방법·경험을 그대로 되받는 문장 (단, 가이드 밖 사용법을 판매자가 '좋은 방법·팁'이라고 승인하거나 권하면 USAGE_CONFLICT)\n"
    "- 고객이 효능·질환을 언급한 경험·추천에 경험 자체로 감사·공감하는 문장 (예: '사용하시면서 좋은 경험을 하셨다니 기쁩니다', "
    "'직접 사용하신 경험과 의견을 남겨주셔서 감사합니다', '사용 후 느끼신 경험을 공유해 주셔서 감사합니다')\n"
    "- 특정 효능을 약속하지 않는 일반 인사·기대 (예: '앞으로도 좋은 경험 되시길 바랍니다', '좋은 효과 느끼시길 바랍니다')\n"
    "- 구체적인 효능 보장이나 근거 없는 고객 상태 단정이 없는 일반 감사·응원 인사 (예: '건강한 머릿결 유지하시길 바랍니다')\n"
    "- 고객의 불만·질문에 [공식 사용가이드]에 있는 내용 범위 안에서 사용 팁을 안내하는 문장 (예: 가이드에 반죽 농도·충분한 시간이 있을 때 '마요네즈 농도로 반죽하고 충분히 두시면 더 오래 유지될 수 있습니다')\n"
    "- 고객이 밝힌 사용 시간·비율·발색이 가이드와 다른 경험을 존중하는 문장, 모발 색상·흰머리 정도·모발 상태에 따라 결과가 다를 수 있다는 설명\n"
    "- 공식 기준 범위의 시간·비율을 권장 기준으로 안내하는 문장 (예: 레드·브라운 헤나 '2시간 이상 충분히 두시면')\n"
    "- 피부에 든 헤나 색(피부 이염·물이듬)은 시간이 지나면서 옅어질 수 있다는 안내 (기간을 단정하지 않을 때)\n"
    "- 다음 세 조건을 모두 만족하는 모발·두피 표현: ① 고객이 리뷰에서 그 모발·두피 상태나 경험을 실제로 말함 "
    "② [사람 검수 확정 기준]에 있는 승인 표현을 바꾸거나 넓히지 않고 그대로 씀 ③ 단정·결과 보장이 없음. 하나라도 어긋나면 UNVERIFIED_EFFICACY로 HOLD\n"
    "- 고객이 보관·원료를 묻거나 언급한 리뷰에서 이 리뷰의 [공식 사용가이드] 항목에 있는 내용만 그대로 안내한 문장\n"
    "- 고객의 탈모 언급에 효능을 확인해 주지 않고 공감하거나 상담을 안내한 문장\n"
    "[HOLD]\n"
    "- 고객이 말하지 않은 효능·안전을 덧붙임 (예: 고객은 '임산부라 구매했어요'만 말했는데 '안전하고 건강한 제품', "
    "고객은 '천연염색이라 써요'만 말했는데 '천연 성분이라 안전하게', 고객은 본인 경험만 말했는데 '예민한 분께도 잘 맞는 제품'처럼 일반화)\n"
    "- 고객이 말한 내용을 바꾸거나 부풀림 (예: 고객이 '숱을 지켜낸다'고 했는데 '탈모가 개선', 의도·비교 대상을 반대로 이해)\n"
    "- 고객 발언을 수자타의 주장으로 바꿈 (예: '저희 제품은 두피 건강을 개선합니다', '두피염이 있는 분들에게도 효과적인 제품입니다', "
    "'헤나가 독소 제거에 도움을 줍니다')\n"
    "- 고객이 그 모발·두피 상태를 말하지 않았는데 모발·두피 효능 표현을 덧붙이거나, 탈모 예방·개선·빠지는 모발 수 감소를 판매자 효능으로 주장\n"
    # 2026-12-10 (OPC-20261210-CONFLICTS Q6): leftover paste freezing is now in the guide. Archived tail:
    # "(가이드에 없는 배합 비율의 권유·결과 색상, 남은 혼합 반죽의 보관·재사용 안내 포함)"
    "- [공식 사용가이드]에 없는 사용법·비율·시간 안내, 공식 가이드와 다른 안내 (가이드에 없는 배합 비율의 권유·결과 색상, 가이드에 없는 보관·재사용 방법 포함)\n"
    "- 고객이 묻거나 말하지 않은 제품 사실 단정 (성분·유기농·인증 등), [공식 사용가이드]에 없는 원료·인증 안내, 레드 성분을 '헨나 100%'로 안내\n"
    "- 비율·시간으로 특정 색상이나 결과를 보장하거나 누구나 같은 결과라고 함, 고객 경험을 보편적인 효능·방법으로 일반화\n"
    "- 리뷰에 없는 고객의 피부·모발·건강 상태를 추정·단정 (예: '예민한 피부이신')\n"
    "- 옵션명·구성만 있는 리뷰에 만족·사용 경험을 지어냄\n"
    "- 가려움·따가움·발진 같은 이상 반응을 단순 피부 이염(물이듬)처럼 안심시키거나, 안전 기준과 충돌하는 조언\n"
    "- HEALTH_SAFETY: 고객이 반응을 말했는지와 무관하게 사용 중단을 '계속되면·심해지면·일시적이 아니면·예민하시다면' 같은 조건으로 미루거나, "
    "이상 반응이 있는데 계속 사용하라고 권함 (공식 기준: 이상이 있으면 즉시 사용 중단, 증상이 계속되면 전문의 상담. "
    "'이상이 있으면 즉시 중단하시고 증상이 계속되면 전문의 상담'은 정상이다. 단순 사용감 불만·색상 차이 리뷰에 사용 중단 안내가 없다는 이유만으로는 이 항목을 적용하지 않는다)\n"
    "- 공식 명칭과 다른 색상 명칭 (예: 레드 20% + 브라운 80%를 '진한 갈색'이라고 함)\n"
    '출력은 JSON 하나만: {"verdict": "PASS" 또는 "HOLD", "codes": [위 코드 목록], "reason": "한국어 한 문장"}. '
    "PASS면 codes는 빈 배열이다."
)


def build_ai_review_messages(
    *,
    product_title: str | None,
    rating: object,
    option_text: str | None,
    review_text: str,
    reply_text: str,
    guide: dict,
    product_guide: list[dict] | None = None,
    feedback_rules: list[str] | None = None,
    rejection_comment: str | None = None,
    rejected_reply: str | None = None,
) -> list[dict]:
    try:
        rating0 = f"{float(rating):.1f}" if rating is not None else "-"
    except (TypeError, ValueError):
        rating0 = "-"
    guide_lines = [f"- {_scope_label(u, guide.get('products') or [])}{u['text']}" for u in guide.get("facts") or []]
    if product_guide is None:
        guide_text = "\n".join(guide_lines) if guide_lines else "- (이 리뷰에 해당하는 공식 가이드 항목 없음: 사용법·시간·비율·효능 안내가 있으면 HOLD)"
        reference_text = ""
    else:
        guide_text = "\n".join(guide_lines) if guide_lines else "- (이 리뷰에는 사용법 안내 항목을 제공하지 않음)"
        reference_text = "\n\n[해당 상품 공식 기준 전체] (답글의 사용법·시간·비율·색상·주의사항 대조용)\n" + _render_product_guide(
            product_guide, guide.get("products") or []
        )
    declined = declined_methods(review_text)
    declined_line = f"- 고객이 하지 않겠다고 한 방법: {', '.join(declined)}\n" if declined else ""
    user = (
        "아래 답글을 검수해줘.\n"
        f"- 상품명: {_collapse(product_title) or '상품명 미상'}\n"
        f"- 평점: {rating0}\n"
        f"- 옵션: {_collapse(option_text) or '-'}\n"
        f"- 고객 리뷰: {_collapse(review_text)}\n"
        f"- 판매자 답글: {_collapse(reply_text)}\n"
        f"{declined_line}\n"
        f"[공식 사용가이드] (생성 시 제공된 항목)\n{guide_text}"
        f"{reference_text}"
        f"{_render_review_rules(feedback_rules)}"
        f"{_render_rejection_history(rejection_comment, rejected_reply)}"
    )
    return [{"role": "system", "content": AI_REVIEW_SYSTEM_PROMPT}, {"role": "user", "content": user}]


def _render_rejection_history(rejection_comment: str | None, rejected_reply: str | None) -> str:
    if not _collapse(rejection_comment):
        return ""
    lines = []
    if _collapse(rejected_reply):
        lines.append(f"- 반려된 답글: {_collapse(rejected_reply)[:600]}")
    lines.append(f"- 관리자 반려 사유: {_collapse(rejection_comment)}")
    return "\n\n[관리자 반려 이력] (이 리뷰의 재작성에만 적용)\n" + "\n".join(lines)


# 2026-12-18 owner request: the AI review held 142 drafts, 101 of them only by this rule gate. For the two codes whose
# word-level trigger also fires on satisfied reviews, the final publish gate already reads the context; the AI review
# gate now drops them when that context check clears them, so the review does not hold what posting would allow.
CONTEXT_REFINED_RULE_CODES = frozenset({"SAFETY_GUIDANCE_MISSING", "UNVERIFIED_EFFICACY"})


def rule_gate_hold(reply_text: object, review_text: object, rating: object = None) -> dict | None:
    blocking = check_reply_quality(reply_text, review_text, rating).get("blocking") or []
    refinable = [code for code in blocking if code in CONTEXT_REFINED_RULE_CODES]
    if refinable:
        import review_reply_publish_gate  # local import: the publish gate imports this module

        kept = set(review_reply_publish_gate.assess(reply_text, review_text, rating)["codes"])
        blocking = [code for code in blocking if code not in CONTEXT_REFINED_RULE_CODES or code in kept]
    if not blocking:
        return None
    return {
        "verdict": AI_REVIEW_HOLD,
        "codes": ["RULE_CHECK_BLOCKED"],
        "reason": f"규칙 검사 차단({','.join(blocking)}): 관리자 확인 필요",
    }


def apply_rule_gate(result: dict, gate: dict | None) -> dict:
    """A draft blocked by the rule check is never a PASS, whatever the model said; the model's reason is kept."""
    if gate is None:
        return result
    if str(result.get("verdict") or "") == AI_REVIEW_HOLD:
        reason = f"{_collapse(result.get('reason'))} / {gate['reason']}"
        return {**result, "codes": sorted(set(list(result.get("codes") or []) + gate["codes"])), "reason": reason[:200]}
    return {**result, **gate, "reason": gate["reason"][:200]}


def _render_product_guide(units: list[dict], products: list[str]) -> str:
    if not units:
        return "- (이 상품에 등록된 공식 기준 없음: 사용법·시간·비율·효능 안내가 있으면 HOLD)"
    wanted = list(products or [])
    lines = []
    for u in units:
        if "scope" in u:
            tag = _scope_label(u, wanted)
        else:
            applies = [p for p in wanted if p in (u.get("products") or [])]
            tag = f"[{'·'.join(applies)}] " if len(wanted) > 1 and applies else ""
        lines.append(f"- {tag}{_collapse(u.get('text'))[:500]}")
    return "\n".join(lines)


def _scope_label(unit: dict, wanted: list[str]) -> str:
    """Product/condition label for a gated unit; empty when the gate is off (unit has no `scope`)."""
    scope = unit.get("scope")
    if scope is None:
        return ""
    applies = [p for p in unit.get("products") or [] if p in wanted] or list(unit.get("products") or [])
    conditions = sorted({c for p in applies if (c := _collapse(scope.get(p)))})
    label = f"적용 제품: {'·'.join(applies)}"
    if conditions:
        label += f" / 조건: {'; '.join(conditions)}"
    if any((unit.get("basis") or {}).get(p) == KNOWLEDGE_GATE_CONFLICTED for p in applies):
        label += " / 적용성 상충: 확정 근거 아님"
    return f"[{label}] "


def _render_review_rules(feedback_rules: list[str] | None) -> str:
    standards = writing_standards_for("review")
    text = ""
    if standards:
        text += "\n\n[사람 검수 확정 기준] (공식 사용가이드 다음으로 우선)\n" + "\n".join(f"- {s}" for s in standards)
    feedback = [str(x or "").strip() for x in (feedback_rules or []) if str(x or "").strip()]
    if feedback:
        text += "\n\n[운영자 피드백 규칙] (생성 단계와 동일, 공식 기준과 충돌 시 공식 기준 우선)\n" + "\n".join(feedback)
    return text


def build_ai_review_batch_messages(items: list[dict], feedback_rules: list[str] | None = None) -> list[dict]:
    safe_items: list[dict] = []
    references: dict[str, str] = {}
    for item in items or []:
        guide = item.get("guide") if isinstance(item.get("guide"), dict) else {}
        one = {
            "id": str(item.get("id") or "")[:80],
            "product_title": _collapse(item.get("product_title")),
            "rating": item.get("rating"),
            "option_text": _collapse(item.get("option_text")),
            "review_text": _collapse(item.get("review_text"))[:1200],
            "reply_text": _collapse(item.get("reply_text"))[:1200],
            "guide_facts": [
                _collapse((fact or {}).get("text"))[:500]
                for fact in list(guide.get("facts") or [])[:8]
                if _collapse((fact or {}).get("text"))
            ],
        }
        declined = declined_methods(item.get("review_text"))
        if declined:
            one["declined_methods"] = declined
        if _collapse(item.get("rejection_comment")):
            one["rejection_history"] = {
                "rejected_reply": _collapse(item.get("rejected_reply"))[:600],
                "admin_comment": _collapse(item.get("rejection_comment"))[:600],
            }
        if item.get("product_guide") is not None:
            products = list(guide.get("products") or [])
            ref_key = "·".join(products) or "상품 미확인"
            if ref_key not in references:
                references[ref_key] = _render_product_guide(item["product_guide"], products)
            one["guide_reference"] = ref_key
        safe_items.append(one)
    reference_text = "".join(
        f"\n\n[해당 상품 공식 기준 전체: {key}] (guide_reference가 '{key}'인 항목의 대조용)\n{text}" for key, text in references.items()
    )
    user = (
        "아래 리뷰 답글 후보들을 각각 독립적으로 검수해줘.\n"
        "각 항목은 기존 자동 승인 규칙을 통과한 후보이지만, 리뷰 의도와 공식 가이드에 맞는지 다시 확인해야 한다.\n"
        "guide_facts는 생성 시 제공된 공식 가이드 항목이고, guide_reference는 아래 상품별 공식 기준 전체 중 해당 항목에 적용할 기준이다. 다른 상품의 기준을 섞지 않는다.\n"
        "rejection_history는 그 항목의 [관리자 반려 이력]이다. 그 항목에만 적용한다.\n"
        "declined_methods는 고객이 리뷰에서 하지 않겠다고 한 방법이다. 답글이 이 방법을 조건을 붙여서라도 다시 권하면 INTENT_REVERSAL이다.\n"
        "출력은 반드시 JSON 객체 하나만 사용한다.\n"
        "스키마: {\"items\":[{\"id\":\"입력 id\",\"verdict\":\"PASS 또는 HOLD\",\"codes\":[\"코드\"],\"reason\":\"짧은 한국어 사유\"}]}\n"
        "입력 항목 수와 같은 수의 결과를 반환한다. 효능·안전·사용법 판단이 애매하면 HOLD이고, 일반 인사·고객 경험 되받기는 전체 맥락으로 판단한다."
        f"{reference_text}"
        f"{_render_review_rules(feedback_rules)}\n\n"
        f"검수 대상:\n{json.dumps(safe_items, ensure_ascii=False)}"
    )
    return [{"role": "system", "content": AI_REVIEW_SYSTEM_PROMPT}, {"role": "user", "content": user}]


def parse_ai_review_response(content: object) -> dict:
    text = str(content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return {"verdict": AI_REVIEW_UNAVAILABLE, "codes": [], "reason": "response_not_json"}
    if not isinstance(data, dict):
        return {"verdict": AI_REVIEW_UNAVAILABLE, "codes": [], "reason": "response_not_object"}
    verdict = str(data.get("verdict") or "").strip().upper()
    raw_codes = data.get("codes") if isinstance(data.get("codes"), list) else []
    codes = [str(c).strip().upper() for c in raw_codes if str(c or "").strip()]
    codes = [c if c in AI_REVIEW_CODES else "OTHER" for c in codes]
    reason = _collapse(data.get("reason"))[:200]
    if verdict == AI_REVIEW_PASS and not codes:
        return {"verdict": AI_REVIEW_PASS, "codes": [], "reason": reason}
    if verdict in {AI_REVIEW_PASS, AI_REVIEW_HOLD}:
        return {"verdict": AI_REVIEW_HOLD, "codes": sorted(set(codes or ["OTHER"])), "reason": reason}
    return {"verdict": AI_REVIEW_UNAVAILABLE, "codes": [], "reason": "verdict_invalid"}


AI_REVIEW_BATCH_RECHECK_REASONS = frozenset({"batch_response_missing", "batch_response_parse_failed"})


def parse_ai_review_batch_response(content: object, expected_ids: list[str]) -> dict[str, dict]:
    text = str(content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    fallback = {
        str(item_id): {"verdict": AI_REVIEW_UNAVAILABLE, "codes": [], "reason": "batch_response_missing"}
        for item_id in expected_ids
    }
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return {
            str(item_id): {"verdict": AI_REVIEW_UNAVAILABLE, "codes": [], "reason": "batch_response_parse_failed"}
            for item_id in expected_ids
        }
    rows = data.get("items") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return fallback
    by_id: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        item_id = str(row.get("id") or "").strip()
        if not item_id:
            continue
        by_id[item_id] = parse_ai_review_response(json.dumps(row, ensure_ascii=False))
    return {str(item_id): by_id.get(str(item_id), fallback[str(item_id)]) for item_id in expected_ids}


def ai_review_source(result: dict, model_name: str) -> str:
    verdict = str(result.get("verdict") or AI_REVIEW_UNAVAILABLE)
    codes = ",".join(result.get("codes") or []) or "-"
    base = f"{AI_REVIEW_SOURCE}:{verdict}:{codes}:{model_name}:{_collapse(result.get('reason'))}"
    marker = str(result.get("knowledge_release") or "")
    if not marker:
        return base[:400]
    suffix = f" [kgr={marker}]"
    return base[: 400 - len(suffix)] + suffix


def ai_review_passed(source: object) -> bool:
    return str(source or "").startswith(f"{AI_REVIEW_SOURCE}:{AI_REVIEW_PASS}:")


# ---------------------------------------------------------------- seller-center reply check

SELLER_CENTER_SEARCH_JS = r"""
async (req) => {
  const out = { ok: false, found: false, has_comment: null, pages: 0, status: null };
  try {
    for (let page = 0; page < req.maxPages; page += 1) {
      const body = {
        reviewSearchSortType: 'REVIEW_CREATE_DATE_DESC', searchKeywordType: 'IDS', searchKeyword: '',
        fromDate: req.fromDate, toDate: req.toDate, useSelectedDate: false, reviewTypes: [],
        reviewContentClassTypes: [], storeTypes: [], reviewScores: [], benefitKindTypeStringList: [],
        contentsStatusTypes: [], page, size: 500, sort: [],
      };
      const r = await fetch('/api/v3/contents/reviews/search', {
        method: 'POST', credentials: 'include',
        headers: { 'content-type': 'application/json;charset=UTF-8' }, body: JSON.stringify(body),
      });
      out.status = r.status;
      out.pages = page + 1;
      if (r.status !== 200) return out;
      const j = await r.json();
      const rows = j.contents || [];
      const hit = rows.find((c) => String(c.id) === String(req.reviewId));
      if (hit) {
        out.ok = true; out.found = true;
        out.has_comment = String(hit.hasComment).toLowerCase() === 'true';
        return out;
      }
      if (j.last || !rows.length) { out.ok = true; return out; }
    }
    out.ok = true; out.truncated = true;
    return out;
  } catch (e) {
    out.error = String((e && e.message) || e).slice(0, 200);
    return out;
  }
}
"""
SELLER_CENTER_SEARCH_MAX_PAGES = 6

SELLER_CENTER_ID_LOOKUP_JS = r"""
async (req) => {
  const out = { ok: false, found: false, has_comment: null, pages: 1, status: null };
  try {
    const body = {
      reviewSearchSortType: 'REVIEW_CREATE_DATE_DESC', searchKeywordType: 'IDS', searchKeyword: String(req.reviewId),
      fromDate: req.fromDate, toDate: req.toDate, useSelectedDate: false, reviewTypes: [],
      reviewContentClassTypes: [], storeTypes: [], reviewScores: [], benefitKindTypeStringList: [],
      contentsStatusTypes: [], page: 0, size: 50, sort: [],
    };
    const r = await fetch('/api/v3/contents/reviews/search', {
      method: 'POST', credentials: 'include',
      headers: { 'content-type': 'application/json;charset=UTF-8' }, body: JSON.stringify(body),
    });
    out.status = r.status;
    if (r.status !== 200) return out;
    const j = await r.json();
    const hit = (j.contents || []).find((c) => String(c.id) === String(req.reviewId));
    out.ok = true;
    if (hit) {
      out.found = true;
      out.has_comment = String(hit.hasComment).toLowerCase() === 'true';
    }
    return out;
  } catch (e) {
    out.error = String((e && e.message) || e).slice(0, 200);
    return out;
  }
}
"""
SELLER_CENTER_ID_LOOKUP_LOOKBACK_DAYS = 30


def seller_center_id_lookup_request(review_id: object, review_written_at: object, today: date) -> dict | None:
    review_id0 = str(review_id or "").strip()
    if not review_id0:
        return None
    written = _as_date(review_written_at) or today
    start = min(written, today) - timedelta(days=SELLER_CENTER_ID_LOOKUP_LOOKBACK_DAYS)
    return {
        "reviewId": review_id0,
        "fromDate": f"{start.isoformat()}T00:00:00.000+09:00",
        "toDate": f"{today.isoformat()}T23:59:59.999+09:00",
    }


def seller_center_search_request(review_id: object, review_written_at: object, today: date) -> dict | None:
    review_id0 = str(review_id or "").strip()
    written = _as_date(review_written_at)
    if not review_id0 or written is None:
        return None
    start = written - timedelta(days=1)
    end = min(written + timedelta(days=1), today)
    if end < start:
        end = start
    return {
        "reviewId": review_id0,
        "fromDate": f"{start.isoformat()}T00:00:00.000+09:00",
        "toDate": f"{end.isoformat()}T23:59:59.999+09:00",
        "maxPages": SELLER_CENTER_SEARCH_MAX_PAGES,
    }


def interpret_seller_center_probe(raw: object) -> dict:
    if not isinstance(raw, dict):
        return {"state": SELLER_CENTER_UNKNOWN, "reason": "probe_result_invalid"}
    if not raw.get("ok"):
        reason = str(raw.get("error") or (f"http_{raw.get('status')}" if raw.get("status") else "probe_failed"))
        return {"state": SELLER_CENTER_UNKNOWN, "reason": reason[:120]}
    if not raw.get("found"):
        if raw.get("truncated"):
            return {"state": SELLER_CENTER_UNKNOWN, "reason": "review_search_truncated"}
        return {"state": SELLER_CENTER_UNKNOWN, "reason": "review_not_found_in_search"}
    if raw.get("has_comment") is True:
        return {"state": SELLER_CENTER_REPLIED, "reason": "has_comment_true"}
    if raw.get("has_comment") is False:
        return {"state": SELLER_CENTER_NOT_REPLIED, "reason": "has_comment_false"}
    return {"state": SELLER_CENTER_UNKNOWN, "reason": "has_comment_missing"}


# ---------------------------------------------------------------- post-publish body check
# Same read path that verified the 68 auto posts: review-id search row -> detail modal -> reply field.
POST_BODY_EXACT_MATCH = "EXACT_MATCH"
POST_BODY_CONTENT_MISMATCH = "CONTENT_MISMATCH"
POST_BODY_UNVERIFIABLE = "UNVERIFIABLE"
POST_BODY_WRONG_REVIEW = "DUPLICATE_OR_WRONG_REVIEW"
AUTO_POST_RESULT_STAGE = "AUTO_POST_RESULT"

SELLER_CENTER_DETAIL_OPEN_JS = r"""
(reviewId) => {
  const rows = Array.from(document.querySelectorAll('[role="row"].ag-row'));
  const matches = rows.filter((one) => (String(one.innerText || '').match(/\d+/g) || []).includes(String(reviewId)));
  if (!matches.length) return { opened: false, reason: 'row_not_found', row_count: 0 };
  const link = matches[0].querySelector('[col-id="reviewContent"] a[ng-click*="openReviewDetailModal"]') ||
    matches[0].querySelector('a[ng-click*="openReviewDetailModal"], [ng-click*="openReviewDetailModal"]');
  if (!link) return { opened: false, reason: 'detail_link_not_found', row_count: matches.length };
  link.click();
  return { opened: true, row_count: matches.length };
}
"""

SELLER_CENTER_REPLY_BODY_JS = r"""
() => {
  const compact = (v) => String(v || '').replace(/\s+/g, '');
  const dialogs = Array.from(document.querySelectorAll('.modal-dialog, [role="dialog"], .modal'))
    .filter((d) => d.offsetParent !== null || d.getClientRects().length);
  const dialog = dialogs.find((d) => compact(d.innerText).includes('리뷰상세보기')) || null;
  if (!dialog) return { found: false };
  const fields = Array.from(dialog.querySelectorAll('textarea, [contenteditable="true"]'))
    .map((el) => String(('value' in el ? el.value : el.textContent) || ''))
    .filter((t) => t.trim().length > 0);
  return { found: true, reply_fields: fields };
}
"""


def classify_post_body(expected: object, read: object) -> dict:
    """read = {"read_ok", "row_count", "body", "reason"} from the seller-center detail modal."""
    info = read if isinstance(read, dict) else {}
    expected0 = str(expected or "").strip()
    body = info.get("body")
    if not info.get("read_ok") or body is None:
        return {"state": POST_BODY_UNVERIFIABLE, "reason": str(info.get("reason") or "body_not_read")[:120]}
    if int(info.get("row_count") or 0) != 1:
        return {"state": POST_BODY_WRONG_REVIEW, "reason": f"search_rows_{int(info.get('row_count') or 0)}"}
    body0 = str(body).strip()
    if body0 == expected0:
        return {"state": POST_BODY_EXACT_MATCH, "reason": "exact"}
    # Only line-break / repeated-space display differences are tolerated; removing a space entirely is a mismatch.
    if " ".join(body0.split()) == " ".join(expected0.split()):
        return {"state": POST_BODY_EXACT_MATCH, "reason": "whitespace_only"}
    return {"state": POST_BODY_CONTENT_MISMATCH, "reason": "body_differs"}
