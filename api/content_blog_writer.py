from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Any

import requests
from sqlalchemy.orm import Session

from content_blog_planner import CTA_TYPES, RESTRICTED_BYPASS_HINTS, STATUS_PASS, _catalogs
from content_blog_profiles import FAKE_EXPERIENCE_PHRASES, find_phrase_hits
from settings_store import get_api_settings


WRITER_VERSION = "blog_professional_writer_v1"
DRAFT_VERSION = "blog_professional_draft_v1"
WRITER_PROMPT_VERSION = "blog_professional_writer_prompt_v1"
WRITER_MODEL_DEFAULT = "gpt-5.5"
GENERATION_VERSION = "blog_v2"
SEO_KEYWORD_ORIGIN = "MODEL_DERIVED_CONTENT_KEYWORDS"

STATUS_HOLD = "HOLD"
STATUS_WRITER_FAILED = "WRITER_FAILED"

CODE_WRITER_FAILED = "WRITER_FAILED"
CODE_WRITER_OUTPUT_REJECTED = "WRITER_OUTPUT_REJECTED"
CODE_INVALID_SOURCE_REFERENCE = "INVALID_SOURCE_REFERENCE"
CODE_PLANNER_STRUCTURE_VIOLATION = "PLANNER_STRUCTURE_VIOLATION"
CODE_FAQ_BOUNDARY = "FAQ_BOUNDARY_VIOLATION"
CODE_FAKE_EXPERIENCE = "FAKE_EXPERIENCE_GENERATION"
CODE_RESTRICTED_CLAIM_LEAKAGE = "RESTRICTED_CLAIM_LEAKAGE"
CODE_GENERAL_KNOWLEDGE_LEAKAGE = "GENERAL_KNOWLEDGE_LEAKAGE"
CODE_SCHEMA_INVALID = "WRITER_SCHEMA_INVALID"

INTERNAL_TOKENS = (
    "PLANNING_INFERENCE",
    "MODEL_DERIVED",
    "FACT_SOURCE",
    "GENERAL_KNOWLEDGE",
    "sf_product_",
    "sf_detail_",
    "sf_insight_",
    "EV-full",
    "AP-full",
    "IN-full",
)

SCIENCE_LEAK_HINTS = ("로소니아", "왁스 에스터", "lawsone", "임상 시험", "시험 성적")

HARD_SELL_CTA = ("지금 바로 구매", "놓치면 손해", "무조건 써보")


class BlogWriterError(RuntimeError):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}:{message}" if message else code)
        self.code = code
        self.detail = message


def serialize_blog_professional_draft(draft: dict[str, Any]) -> str:
    return json.dumps(draft, ensure_ascii=False, sort_keys=True)


def visible_blog_draft_text(draft: dict[str, Any]) -> str:
    return _public_text(draft)


def clean_blog_v2_paragraph(value: Any) -> str:
    """Collapse intra-paragraph whitespace without joining separate paragraphs."""
    text = str(value or "").replace("\x00", " ").replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return " ".join(line for line in lines if line).strip()


def preserve_blog_v2_paragraphs(value: Any) -> list[str]:
    if isinstance(value, list):
        items = value
    elif value is None:
        items = []
    else:
        items = re.split(r"\n\s*\n", str(value).replace("\r\n", "\n"))
    out: list[str] = []
    for item in items:
        paragraph = clean_blog_v2_paragraph(item)
        if paragraph:
            out.append(paragraph)
    return out


def to_legacy_blog_preview(draft: dict[str, Any]) -> dict[str, Any]:
    """Optional adapter for future editor display. Not used by production generate."""
    lead = draft.get("lead") if isinstance(draft.get("lead"), dict) else {}
    intro = "\n\n".join(
        preserve_blog_v2_paragraphs(
            [lead.get("problemHook"), lead.get("coreSummary"), lead.get("readerBenefit")]
        )
    )
    sections = []
    for section in draft.get("sections") or []:
        if not isinstance(section, dict):
            continue
        paragraphs = preserve_blog_v2_paragraphs(section.get("paragraphs"))
        sections.append(
            {
                "heading": section.get("heading"),
                "body": "\n\n".join(paragraphs),
                "paragraphs": paragraphs,
                "image": None,
                "image_status": section.get("imageStatus") or "PENDING",
            }
        )
    return {
        "title": draft.get("selectedTitle"),
        "title_candidates": [item.get("title") for item in draft.get("titleCandidates") or [] if isinstance(item, dict)],
        "intro": intro,
        "sections": sections,
        "faq": draft.get("faq") or [],
        "cta": (draft.get("cta") or {}).get("text"),
        "seo_keywords": draft.get("seoKeywords") or [],
    }


def write_blog_professional_draft(
    db: Session | None = None,
    *,
    blog_context: dict[str, Any],
    intent_analysis: dict[str, Any] | None = None,
    content_plan: dict[str, Any] | None = None,
    planner_result: dict[str, Any] | None = None,
    raw_draft: dict[str, Any] | None = None,
) -> dict[str, Any]:
    intent_analysis, content_plan = _resolve_plan_inputs(intent_analysis, content_plan, planner_result)
    catalogs = _catalogs(blog_context)
    try:
        raw = raw_draft if isinstance(raw_draft, dict) else _writer_raw_output(db, blog_context, intent_analysis, content_plan, catalogs)
    except BlogWriterError:
        raise
    except Exception as exc:
        raise BlogWriterError(CODE_WRITER_FAILED, str(exc)[:800]) from exc
    if not isinstance(raw, dict):
        raise BlogWriterError(CODE_WRITER_FAILED, "writer_json_not_object")
    return validate_blog_professional_draft(
        blog_context,
        intent_analysis,
        content_plan,
        raw,
        catalogs=catalogs,
        model=_active_writer_model(),
    )


def validate_blog_professional_draft(
    blog_context: dict[str, Any],
    intent_analysis: dict[str, Any],
    content_plan: dict[str, Any],
    raw: dict[str, Any],
    *,
    catalogs: dict[str, Any] | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    catalogs = catalogs or _catalogs(blog_context)
    issues: list[dict[str, Any]] = []
    warnings: list[str] = [_text(item) for item in _as_list(raw.get("draftWarnings")) if _text(item)]
    draft = _normalize_draft(raw, intent_analysis, content_plan, catalogs, issues, warnings)
    public_text = _public_text(draft)
    _check_section_integrity(draft, content_plan, issues)
    _check_faq_boundary(draft, content_plan, issues)
    _check_source_references(draft, content_plan, catalogs, issues)
    _check_restricted_and_experience(public_text, catalogs, issues)
    _check_general_knowledge(public_text, catalogs, issues)
    _check_internal_tokens(public_text, issues)
    _check_title_preservation(draft, issues)
    source_usage = _source_usage(draft, content_plan)
    draft["sourceUsage"] = source_usage
    draft["seoKeywordOrigin"] = SEO_KEYWORD_ORIGIN
    draft["writerProvenance"] = {
        "writerVersion": WRITER_VERSION,
        "generationVersion": GENERATION_VERSION,
        "plannerVersion": str(content_plan.get("version") or "blog_content_plan_v1"),
        "contextVersion": str(blog_context.get("version") or "blog_generation_context_v1"),
        "promptVersion": WRITER_PROMPT_VERSION,
        "model": model or _active_writer_model(),
        "generatedAt": datetime.now(timezone.utc).isoformat(),
    }
    if source_usage.get("unusedPlannedFacts"):
        warnings.append("UNUSED_PLANNED_FACTS")
    if not catalogs["facts"]:
        warnings.append("SPARSE_SOURCE")
    if not content_plan.get("coreAnswer"):
        warnings.append("LIMITED_CORE_ANSWER")
    deduped: list[str] = []
    for item in warnings:
        if item and item not in deduped:
            deduped.append(item)
    draft["draftWarnings"] = deduped
    code = _primary_issue_code(issues)
    return {
        "status": STATUS_HOLD if code else STATUS_PASS,
        "code": code,
        "issues": issues,
        "draft": draft,
        "rawAccepted": code is None,
    }


def _resolve_plan_inputs(
    intent_analysis: dict[str, Any] | None,
    content_plan: dict[str, Any] | None,
    planner_result: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if isinstance(planner_result, dict):
        if planner_result.get("status") != STATUS_PASS:
            raise BlogWriterError(CODE_WRITER_FAILED, "planner_result_not_pass")
        intent_analysis = planner_result.get("intentAnalysis") if isinstance(planner_result.get("intentAnalysis"), dict) else intent_analysis
        content_plan = planner_result.get("contentPlan") if isinstance(planner_result.get("contentPlan"), dict) else content_plan
    if not isinstance(intent_analysis, dict) or not isinstance(content_plan, dict):
        raise BlogWriterError(CODE_WRITER_FAILED, "intent_analysis_and_content_plan_required")
    return intent_analysis, content_plan


def _text(value: Any) -> str:
    return " ".join(str(value or "").replace("\x00", " ").split()).strip()


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _issue(code: str, message: str, *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    item = {"code": code, "message": message}
    if extra:
        item.update(extra)
    return item


def _primary_issue_code(issues: list[dict[str, Any]]) -> str | None:
    if not issues:
        return None
    priority = (
        CODE_INVALID_SOURCE_REFERENCE,
        CODE_PLANNER_STRUCTURE_VIOLATION,
        CODE_FAQ_BOUNDARY,
        CODE_FAKE_EXPERIENCE,
        CODE_RESTRICTED_CLAIM_LEAKAGE,
        CODE_GENERAL_KNOWLEDGE_LEAKAGE,
        CODE_WRITER_OUTPUT_REJECTED,
        CODE_SCHEMA_INVALID,
    )
    codes = [str(item.get("code") or "") for item in issues]
    for code in priority:
        if code in codes:
            return code
    return codes[0]


def _api_setting(db: Session, name: str) -> str:
    value = str(get_api_settings(db, [name]).get(name, "") or "").strip()
    return value or str(os.getenv(name) or "").strip()


def _active_writer_model() -> str:
    return str(os.getenv("CONTENT_WRITER_MODEL") or WRITER_MODEL_DEFAULT).strip()


def _writer_raw_output(
    db: Session | None,
    blog_context: dict[str, Any],
    intent_analysis: dict[str, Any],
    content_plan: dict[str, Any],
    catalogs: dict[str, Any],
) -> dict[str, Any]:
    if os.getenv("CONTENT_BLOG_WRITER_TEST_FIXTURE") == "1" or os.getenv("CONTENT_WRITER_TEST_FIXTURE") == "1":
        return _fixture_writer_output(blog_context, intent_analysis, content_plan, catalogs)
    if db is None:
        raise BlogWriterError(CODE_WRITER_FAILED, "writer_db_required_for_llm")
    return _call_writer_llm(db, blog_context, intent_analysis, content_plan, catalogs)


def _call_writer_llm(
    db: Session,
    blog_context: dict[str, Any],
    intent_analysis: dict[str, Any],
    content_plan: dict[str, Any],
    catalogs: dict[str, Any],
) -> dict[str, Any]:
    key = _api_setting(db, "OPENAI_API_KEY")
    if not key:
        raise BlogWriterError(CODE_WRITER_FAILED, "OPENAI_API_KEY not configured")
    model = _active_writer_model()
    payload: dict[str, Any] = {
        "model": model,
        "messages": _writer_messages(blog_context, intent_analysis, content_plan, catalogs),
        "response_format": {"type": "json_object"},
    }
    if model.startswith("gpt-5"):
        # Keep writer budget above planner; gpt-5.5 reasoning can consume several thousand tokens first.
        payload["max_completion_tokens"] = 16000
    else:
        payload["temperature"] = 0.3
        payload["max_tokens"] = 5000
    resp = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json=payload,
        timeout=300,
    )
    if int(resp.status_code) != 200:
        raise BlogWriterError(CODE_WRITER_FAILED, f"openai_writer_error:{resp.status_code}:{str(resp.text or '')[:800]}")
    content = (((resp.json() or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    try:
        parsed = json.loads(str(content).strip())
    except Exception as exc:
        raise BlogWriterError(CODE_WRITER_FAILED, "openai_writer_invalid_json") from exc
    if not isinstance(parsed, dict):
        raise BlogWriterError(CODE_WRITER_FAILED, "openai_writer_json_not_object")
    return parsed


def _writer_messages(
    blog_context: dict[str, Any],
    intent_analysis: dict[str, Any],
    content_plan: dict[str, Any],
    catalogs: dict[str, Any],
) -> list[dict[str, str]]:
    schema = {
        "titleCandidates": [{"title": "string", "angle": "HOW_TO"}],
        "selectedTitle": "string",
        "lead": {"problemHook": "string", "coreSummary": "string", "readerBenefit": "string"},
        "sections": [
            {
                "sectionId": "S1",
                "heading": "string",
                "paragraphs": ["string", "string"],
                "bullets": [],
                "sourceRefs": ["sf_..."],
                "evidenceRefs": [],
                "imageStatus": "PENDING",
            }
        ],
        "faq": [{"question": "string", "answer": "string", "sourceRefs": []}],
        "conclusion": {"summaryPoints": ["string"], "actionGuidance": "string", "closingQuestion": "string"},
        "cta": {"type": "CHECK_PRODUCT_INFO", "text": "string"},
        "seoKeywords": ["string"],
        "draftWarnings": [],
    }
    return [
        {
            "role": "system",
            "content": (
                "당신은 블로그 본문을 작성하는 전문 에디터다. 검색 의도를 다시 분석하거나 새 사실을 만들지 않는다. "
                "우선순위: FACT ACCURACY, SOURCE BOUNDARY, SEARCH INTENT, PROFESSIONAL INFORMATION VALUE, CONTENT PLAN, READABILITY, BRAND, SEO. "
                "SEO NEVER OVERRIDES FACT. SEO NEVER CREATES EXPERIENCE. SEO NEVER CREATES EVIDENCE. SEO NEVER CREATES PRODUCT CLAIMS. "
                "각 섹션은 Planner sectionId를 유지하고, 해당 섹션의 factsToUse/evidenceToUse/sourceRefs만 사용한다. "
                "새 섹션, 새 FAQ, 새 비교, 새 효능, 새 수치, 일반지식을 추가하지 않는다. "
                "한 섹션을 한 문단으로 쓰지 말고 paragraphs 배열로 나눈다. "
                "본문에 sf_, EV-, AP-, IN-, PLANNING_INFERENCE 같은 내부 식별자를 쓰지 않는다. "
                "직접 써보니, 제가 사용해 보니 같은 허위 경험을 만들지 않는다. "
                "알아보도록 하겠습니다, 현대 사회에서, 결론적으로 말하자면 같은 AI 상투 표현을 쓰지 않는다. "
                "restrictedClaims와 unsupportedTopics를 본문 사실로 되살리지 않고 우회 표현도 만들지 않는다. "
                "구매를 강요하는 CTA를 만들지 않는다. JSON만 반환한다."
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {
                    "task": "Convert the approved content plan into a professional Korean blog draft.",
                    "blogGenerationContext": blog_context,
                    "intentAnalysis": intent_analysis,
                    "contentPlan": content_plan,
                    "validFactIds": list(catalogs["factById"].keys()),
                    "validEvidenceIds": sorted(catalogs["evidenceIds"]),
                    "restrictedTerms": catalogs["restrictedTerms"],
                    "allowGeneralKnowledge": catalogs["allowGeneralKnowledge"],
                    "required_output_schema": schema,
                },
                ensure_ascii=False,
            ),
        },
    ]


def _normalize_draft(
    raw: dict[str, Any],
    intent_analysis: dict[str, Any],
    content_plan: dict[str, Any],
    catalogs: dict[str, Any],
    issues: list[dict[str, Any]],
    warnings: list[str],
) -> dict[str, Any]:
    planned_titles = content_plan.get("workingTitleCandidates") if isinstance(content_plan.get("workingTitleCandidates"), list) else []
    title_candidates = []
    for item in _as_list(raw.get("titleCandidates") or raw.get("title_candidates")):
        if isinstance(item, dict) and _text(item.get("title")):
            title_candidates.append(
                {
                    "title": _text(item.get("title")),
                    "angle": _text(item.get("angle")) or None,
                    "primaryIntent": _text(item.get("primaryIntent") or intent_analysis.get("primaryIntent")) or None,
                }
            )
        elif _text(item):
            title_candidates.append({"title": _text(item), "angle": None, "primaryIntent": intent_analysis.get("primaryIntent")})
    if not title_candidates:
        for item in planned_titles:
            if isinstance(item, dict) and _text(item.get("title")):
                title_candidates.append(
                    {
                        "title": _text(item.get("title")),
                        "angle": _text(item.get("angle")) or None,
                        "primaryIntent": _text(item.get("primaryIntent")) or intent_analysis.get("primaryIntent"),
                    }
                )
                warnings.append("TITLE_CANDIDATES_FALLBACK_TO_PLAN")
    selected = _text(raw.get("selectedTitle") or raw.get("selected_title"))
    if not selected and title_candidates:
        selected = title_candidates[0]["title"]
    lead_raw = raw.get("lead") if isinstance(raw.get("lead"), dict) else {}
    core_answer = _text(content_plan.get("coreAnswer"))
    lead = {
        "problemHook": clean_blog_v2_paragraph(lead_raw.get("problemHook") or content_plan.get("coreQuestion")),
        "coreSummary": clean_blog_v2_paragraph(lead_raw.get("coreSummary") or core_answer or "확인된 제품 정보 범위에서만 정리합니다."),
        "readerBenefit": clean_blog_v2_paragraph(lead_raw.get("readerBenefit") or content_plan.get("readerBenefit")),
    }
    planned_sections = {str(item.get("sectionId")): item for item in _as_list(content_plan.get("sections")) if isinstance(item, dict)}
    sections = []
    for item in _as_list(raw.get("sections")):
        if not isinstance(item, dict):
            continue
        section_id = _text(item.get("sectionId") or item.get("section_id"))
        if not section_id:
            issues.append(_issue(CODE_SCHEMA_INVALID, "sectionId is required"))
            continue
        if section_id not in planned_sections:
            issues.append(_issue(CODE_PLANNER_STRUCTURE_VIOLATION, "writer created a section not in the plan", extra={"sectionId": section_id}))
            continue
        planned = planned_sections[section_id]
        paragraphs = preserve_blog_v2_paragraphs(item.get("paragraphs") or item.get("body"))
        if not paragraphs:
            issues.append(_issue(CODE_SCHEMA_INVALID, "section paragraphs are required", extra={"sectionId": section_id}))
        sections.append(
            {
                "sectionId": section_id,
                "heading": _text(item.get("heading") or planned.get("headingIntent") or planned.get("userQuestion")),
                "paragraphs": paragraphs,
                "bullets": [clean_blog_v2_paragraph(value) for value in _as_list(item.get("bullets")) if clean_blog_v2_paragraph(value)],
                "sourceRefs": [_text(ref) for ref in _as_list(item.get("sourceRefs") or item.get("source_refs")) if _text(ref)],
                "evidenceRefs": [_text(ref) for ref in _as_list(item.get("evidenceRefs") or item.get("evidence_refs")) if _text(ref)],
                "imageStatus": "PENDING",
            }
        )
    conclusion_raw = raw.get("conclusion") if isinstance(raw.get("conclusion"), dict) else {}
    cta_raw = raw.get("cta") if isinstance(raw.get("cta"), dict) else {}
    planned_cta = content_plan.get("ctaPlan") if isinstance(content_plan.get("ctaPlan"), dict) else {}
    cta_type = _text(cta_raw.get("type") or planned_cta.get("type")).upper() or "NONE"
    if cta_type not in CTA_TYPES:
        cta_type = "NONE"
    cta_text = _text(cta_raw.get("text"))
    if any(token in cta_text for token in HARD_SELL_CTA):
        issues.append(_issue(CODE_WRITER_OUTPUT_REJECTED, "hard-sell CTA is not allowed"))
        cta_text = _text(planned_cta.get("intent"))
    faq = _normalize_faq(raw, content_plan, issues)
    seo = [_text(item) for item in _as_list(raw.get("seoKeywords") or raw.get("seo_keywords")) if _text(item)]
    if not seo:
        keyword_plan = intent_analysis.get("keywordPlan") if isinstance(intent_analysis.get("keywordPlan"), dict) else {}
        seo = [_text(keyword_plan.get("primaryKeyword"))] if _text(keyword_plan.get("primaryKeyword")) else []
        seo.extend(_text(item) for item in _as_list(keyword_plan.get("relatedKeywords")) if _text(item))
    return {
        "version": DRAFT_VERSION,
        "titleCandidates": title_candidates,
        "selectedTitle": selected,
        "lead": lead,
        "sections": sections,
        "faq": faq,
        "conclusion": {
            "summaryPoints": [clean_blog_v2_paragraph(item) for item in _as_list(conclusion_raw.get("summaryPoints")) if clean_blog_v2_paragraph(item)],
            "actionGuidance": clean_blog_v2_paragraph(conclusion_raw.get("actionGuidance") or (content_plan.get("conclusionPlan") or {}).get("judgmentCriteria")),
            "closingQuestion": clean_blog_v2_paragraph(conclusion_raw.get("closingQuestion") or (content_plan.get("conclusionPlan") or {}).get("closingQuestion")),
        },
        "cta": {"type": cta_type, "text": cta_text or None},
        "seoKeywords": seo[:8],
    }


def _normalize_faq(raw: dict[str, Any], content_plan: dict[str, Any], issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    allowed = {
        _text(item.get("question")): item
        for item in _as_list(content_plan.get("faqPlan"))
        if isinstance(item, dict) and _text(item.get("question")) and _text(item.get("status")).upper() == "SUPPORTED"
    }
    out = []
    for item in _as_list(raw.get("faq")):
        if not isinstance(item, dict):
            continue
        question = _text(item.get("question"))
        if not question:
            continue
        if question not in allowed:
            issues.append(_issue(CODE_FAQ_BOUNDARY, "FAQ is outside faqPlan", extra={"question": question}))
            continue
        out.append(
            {
                "question": question,
                "answer": clean_blog_v2_paragraph(item.get("answer")),
                "sourceRefs": [_text(ref) for ref in _as_list(item.get("sourceRefs")) if _text(ref)],
            }
        )
    return out


def _check_section_integrity(draft: dict[str, Any], content_plan: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    planned_ids = [str(item.get("sectionId")) for item in _as_list(content_plan.get("sections")) if isinstance(item, dict)]
    written_ids = [str(item.get("sectionId")) for item in _as_list(draft.get("sections"))]
    extra = [section_id for section_id in written_ids if section_id not in planned_ids]
    if extra:
        issues.append(_issue(CODE_PLANNER_STRUCTURE_VIOLATION, "writer added unplanned sections", extra={"sectionIds": extra}))
    if len(written_ids) != len(set(written_ids)):
        issues.append(_issue(CODE_SCHEMA_INVALID, "duplicate sectionId in writer output"))


def _check_faq_boundary(draft: dict[str, Any], content_plan: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    allowed = {
        _text(item.get("question"))
        for item in _as_list(content_plan.get("faqPlan"))
        if isinstance(item, dict) and _text(item.get("status")).upper() == "SUPPORTED"
    }
    for item in _as_list(draft.get("faq")):
        if _text(item.get("question")) not in allowed:
            issues.append(_issue(CODE_FAQ_BOUNDARY, "FAQ question is not in supported faqPlan"))


def _section_allowed_refs(planned: dict[str, Any]) -> set[str]:
    allowed = set()
    for item in _as_list(planned.get("factsToUse")):
        if isinstance(item, dict):
            allowed.update(filter(None, [_text(item.get("factId")), _text(item.get("sourceRef"))]))
        else:
            allowed.add(_text(item))
    for item in _as_list(planned.get("evidenceToUse")):
        if isinstance(item, dict):
            allowed.add(_text(item.get("evidenceRef") or item.get("evidenceId")))
        else:
            allowed.add(_text(item))
    allowed.update(_text(ref) for ref in _as_list(planned.get("sourceRefs")))
    return {item for item in allowed if item}


def _check_source_references(
    draft: dict[str, Any],
    content_plan: dict[str, Any],
    catalogs: dict[str, Any],
    issues: list[dict[str, Any]],
) -> None:
    planned_by_id = {str(item.get("sectionId")): item for item in _as_list(content_plan.get("sections")) if isinstance(item, dict)}
    valid = set(catalogs["sourceRefs"]) | set(catalogs["factById"].keys()) | set(catalogs["evidenceIds"])
    for section in _as_list(draft.get("sections")):
        planned = planned_by_id.get(str(section.get("sectionId"))) or {}
        allowed = _section_allowed_refs(planned)
        for ref in _as_list(section.get("sourceRefs")) + _as_list(section.get("evidenceRefs")):
            if ref not in valid:
                issues.append(_issue(CODE_INVALID_SOURCE_REFERENCE, "unknown source reference", extra={"ref": ref, "sectionId": section.get("sectionId")}))
            elif allowed and ref not in allowed and ref not in catalogs["factById"] and ref not in catalogs["evidenceIds"]:
                issues.append(_issue(CODE_INVALID_SOURCE_REFERENCE, "source reference is not allocated to this section", extra={"ref": ref, "sectionId": section.get("sectionId")}))
            elif allowed and ref not in allowed:
                # Fact/evidence exists globally but was not allocated to this section.
                issues.append(_issue(CODE_INVALID_SOURCE_REFERENCE, "source reference is not allocated to this section", extra={"ref": ref, "sectionId": section.get("sectionId")}))
    for item in _as_list(draft.get("faq")):
        for ref in _as_list(item.get("sourceRefs")):
            if ref not in valid:
                issues.append(_issue(CODE_INVALID_SOURCE_REFERENCE, "FAQ unknown source reference", extra={"ref": ref}))


def _public_text(draft: dict[str, Any]) -> str:
    parts: list[Any] = [
        draft.get("selectedTitle"),
        *[item.get("title") for item in _as_list(draft.get("titleCandidates"))],
        *list((draft.get("lead") or {}).values()),
        *[section.get("heading") for section in _as_list(draft.get("sections"))],
        *[paragraph for section in _as_list(draft.get("sections")) for paragraph in _as_list(section.get("paragraphs"))],
        *[bullet for section in _as_list(draft.get("sections")) for bullet in _as_list(section.get("bullets"))],
        *[item.get("question") for item in _as_list(draft.get("faq"))],
        *[item.get("answer") for item in _as_list(draft.get("faq"))],
        *list((draft.get("conclusion") or {}).get("summaryPoints") or []),
        (draft.get("conclusion") or {}).get("actionGuidance"),
        (draft.get("conclusion") or {}).get("closingQuestion"),
        (draft.get("cta") or {}).get("text"),
    ]
    return "\n".join(_text(part) for part in parts if part)


def _check_restricted_and_experience(public_text: str, catalogs: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    for term in catalogs["restrictedTerms"]:
        if term and term in public_text:
            issues.append(_issue(CODE_RESTRICTED_CLAIM_LEAKAGE, "restricted claim leaked into draft", extra={"term": term}))
    for hint in RESTRICTED_BYPASS_HINTS:
        if hint in public_text:
            issues.append(_issue(CODE_RESTRICTED_CLAIM_LEAKAGE, "restricted claim bypass leaked into draft", extra={"term": hint}))
    for phrase in find_phrase_hits(public_text, FAKE_EXPERIENCE_PHRASES):
        issues.append(_issue(CODE_FAKE_EXPERIENCE, "unsupported personal experience generated", extra={"phrase": phrase}))


def _check_general_knowledge(public_text: str, catalogs: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    if catalogs["allowGeneralKnowledge"]:
        return
    known = " ".join(_text(item.get("statement")) for item in catalogs["facts"])
    for hint in SCIENCE_LEAK_HINTS:
        if hint in public_text and hint not in known:
            issues.append(_issue(CODE_GENERAL_KNOWLEDGE_LEAKAGE, "source-external scientific claim generated", extra={"term": hint}))


def _check_internal_tokens(public_text: str, issues: list[dict[str, Any]]) -> None:
    for token in INTERNAL_TOKENS:
        if token in public_text:
            issues.append(_issue(CODE_WRITER_OUTPUT_REJECTED, "internal metadata leaked into public copy", extra={"token": token}))
    if re.search(r"\bEV-[A-Za-z0-9-]+", public_text) or re.search(r"\bAP-[A-Za-z0-9-]+", public_text):
        issues.append(_issue(CODE_WRITER_OUTPUT_REJECTED, "internal evidence/appeal id leaked into public copy"))


def _check_title_preservation(draft: dict[str, Any], issues: list[dict[str, Any]]) -> None:
    if not draft.get("selectedTitle"):
        issues.append(_issue(CODE_SCHEMA_INVALID, "selectedTitle is required"))
    if not draft.get("titleCandidates"):
        issues.append(_issue(CODE_SCHEMA_INVALID, "titleCandidates must be preserved"))


def _source_usage(draft: dict[str, Any], content_plan: dict[str, Any]) -> dict[str, Any]:
    facts_used: list[str] = []
    evidence_used: list[str] = []
    for section in _as_list(draft.get("sections")):
        for ref in _as_list(section.get("sourceRefs")):
            if ref not in facts_used:
                facts_used.append(ref)
        for ref in _as_list(section.get("evidenceRefs")):
            if ref not in evidence_used:
                evidence_used.append(ref)
    planned_facts: list[str] = []
    for section in _as_list(content_plan.get("sections")):
        for item in _as_list(section.get("factsToUse")):
            fact_id = _text(item.get("factId") if isinstance(item, dict) else item)
            if fact_id and fact_id not in planned_facts:
                planned_facts.append(fact_id)
    unused = [fact_id for fact_id in planned_facts if fact_id not in facts_used]
    return {
        "factsUsed": facts_used,
        "evidenceUsed": evidence_used,
        "unusedPlannedFacts": unused,
        "unsupportedFactGenerated": False,
    }


def _fixture_writer_output(
    blog_context: dict[str, Any],
    intent_analysis: dict[str, Any],
    content_plan: dict[str, Any],
    catalogs: dict[str, Any],
) -> dict[str, Any]:
    has_source = bool([item for item in catalogs["facts"] if _text(item.get("statement")) not in {"상품명: 제품"}])
    titles = []
    for item in _as_list(content_plan.get("workingTitleCandidates"))[:3]:
        if isinstance(item, dict) and _text(item.get("title")):
            titles.append({"title": _text(item.get("title")), "angle": item.get("angle"), "primaryIntent": item.get("primaryIntent")})
    if not titles:
        titles = [{"title": _text(blog_context.get("topic")) or "확인된 제품 정보", "angle": intent_analysis.get("primaryIntent"), "primaryIntent": intent_analysis.get("primaryIntent")}]
    problem = _text(content_plan.get("coreQuestion") or blog_context.get("audienceProblem") or "사용 전에 확인할 항목이 궁금할 수 있습니다.")
    core = _text(content_plan.get("coreAnswer"))
    if not core:
        core = "현재 확인된 제품 정보 범위에서만 정리합니다. 확인되지 않은 효과는 단정하지 않습니다."
    benefit = _text(content_plan.get("readerBenefit") or "무엇을 확인할 수 있고 무엇을 확인할 수 없는지 구분할 수 있습니다.")
    sections = []
    for planned in _as_list(content_plan.get("sections")):
        if not isinstance(planned, dict):
            continue
        fact_lines = [_text(item.get("statement")) for item in _as_list(planned.get("factsToUse")) if _text(item.get("statement") if isinstance(item, dict) else "")]
        evidence_note = ""
        if planned.get("evidenceToUse") and catalogs["evidence"]:
            snippet = _text(catalogs["evidence"][0].get("statement"))
            if snippet and not any(term and term in snippet for term in catalogs["restrictedTerms"]):
                evidence_note = f"고객 표현 중에는 '{snippet}'와 같은 이야기도 있습니다."
        heading = _text(planned.get("userQuestion") or planned.get("headingIntent") or "확인할 내용")
        if has_source and fact_lines:
            paragraphs = [
                f"{heading.rstrip('?')}에 대해 확인된 정보부터 보겠습니다.",
                f"현재 자료에서 확인되는 내용은 {fact_lines[0]}입니다.",
            ]
            if len(fact_lines) > 1:
                paragraphs.append(f"이어서 {fact_lines[1]} 기준으로 준비하면 됩니다.")
            else:
                paragraphs.append("자료에 없는 시간이나 효과는 임의로 보태지 않습니다.")
            if evidence_note:
                paragraphs.append(evidence_note)
        else:
            paragraphs = [
                f"{heading.rstrip('?')}는 지금 확인된 자료만으로는 자세히 단정하기 어렵습니다.",
                "확인되지 않은 성분 설명이나 효과를 채워 넣지 않고, 알 수 있는 범위만 남깁니다.",
            ]
        sections.append(
            {
                "sectionId": planned.get("sectionId"),
                "heading": heading if heading.endswith("?") or heading.endswith("요") else heading,
                "paragraphs": paragraphs,
                "bullets": fact_lines[1:] if len(fact_lines) > 2 else [],
                "sourceRefs": [
                    _text(item.get("factId") if isinstance(item, dict) else item)
                    for item in _as_list(planned.get("factsToUse"))
                    if _text(item.get("factId") if isinstance(item, dict) else item)
                ],
                "evidenceRefs": [
                    _text(item.get("evidenceRef") if isinstance(item, dict) else item)
                    for item in _as_list(planned.get("evidenceToUse"))
                    if _text(item.get("evidenceRef") if isinstance(item, dict) else item)
                ],
                "imageStatus": "PENDING",
            }
        )
    faq = []
    for item in _as_list(content_plan.get("faqPlan")):
        if not isinstance(item, dict) or _text(item.get("status")).upper() != "SUPPORTED":
            continue
        refs = [_text(ref) for ref in _as_list(item.get("sourceRefs")) if _text(ref)]
        statements = []
        for ref in refs:
            fact = catalogs["factById"].get(ref)
            if fact:
                statements.append(_text(fact.get("statement")))
        answer = "확인된 자료 기준으로만 안내합니다."
        if statements:
            answer = f"{statements[0]} 범위에서 확인하면 됩니다."
        faq.append({"question": _text(item.get("question")), "answer": answer, "sourceRefs": refs})
    cta_type = _text((content_plan.get("ctaPlan") or {}).get("type")).upper() or "NONE"
    cta_text = {
        "CHECK_PRODUCT_INFO": "공식 제품 정보에서 사용 순서를 한 번 더 확인해 보세요.",
        "APPLY_GUIDE": "확인된 순서대로 준비 과정을 맞춰 보세요.",
        "READ_MORE": "관련 안내를 더 살펴보세요.",
        "ASK_EXPERIENCE": "사용 전 궁금한 점을 제품 안내에서 확인해 보세요.",
        "NONE": None,
    }.get(cta_type)
    keyword_plan = intent_analysis.get("keywordPlan") if isinstance(intent_analysis.get("keywordPlan"), dict) else {}
    return {
        "titleCandidates": titles,
        "selectedTitle": titles[0]["title"],
        "lead": {"problemHook": problem, "coreSummary": core, "readerBenefit": benefit},
        "sections": sections,
        "faq": faq,
        "conclusion": {
            "summaryPoints": [
                "확인된 제품 정보 범위만 정리했습니다.",
                "자료에 없는 효과는 단정하지 않았습니다.",
            ],
            "actionGuidance": _text((content_plan.get("conclusionPlan") or {}).get("judgmentCriteria")) or "공식 자료에 있는 항목만 기준으로 삼으면 됩니다.",
            "closingQuestion": _text((content_plan.get("conclusionPlan") or {}).get("closingQuestion")) or "사용 전에 어떤 항목을 더 확인하고 싶으신가요?",
        },
        "cta": {"type": cta_type, "text": cta_text},
        "seoKeywords": [_text(keyword_plan.get("primaryKeyword"))] + [_text(item) for item in _as_list(keyword_plan.get("relatedKeywords")) if _text(item)],
        "draftWarnings": [] if has_source else ["SPARSE_SOURCE"],
    }
