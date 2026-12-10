const RULE_LABEL: Record<string, string> = {
	rating_requires_admin_direct: '1~2점 리뷰: 관리자 직접 작성 대상',
	rating_requires_admin_review: '3점 리뷰: 관리자 검토 대상',
	draft_not_v3: '이전 버전으로 생성된 초안',
	draft_empty: '초안 내용 없음',
};

const SENSITIVE_LABEL: Record<string, string> = {
	skin_or_allergy: '피부·알레르기 언급',
	refund_or_dispute: '환불·분쟁 언급',
	severe_complaint: '강한 불만',
	pregnancy_or_nursing: '임신·수유 언급',
	body_reaction: '신체 반응 언급',
};

const QUALITY_LABEL: Record<string, string> = {
	EMPTY_REPLY: '빈 답글',
	POLICY_AI_SIGNATURE_PHRASE: 'AI 상투 문구 사용',
	POLICY_PURCHASE_PRESSURE_CLOSING: '구매 유도 마무리',
	POLICY_REPURCHASE_OVEREMPHASIS: '재구매·꾸준한 사용 표현 검토 필요',
	POLICY_REPURCHASE_NOT_IN_REVIEW: '답글의 재구매·꾸준한 사용 표현이 리뷰에 없음',
	POLICY_REPURCHASE_MULTI_MENTION: '재구매·꾸준한 사용 표현 반복',
	SENTIMENT_MISREAD: '불만 리뷰를 만족으로 해석',
	NON_KOREAN_GLYPH: '한글 외 문자 포함',
	UNVERIFIED_EFFICACY: '판매자가 효능·부작용 없음을 주장',
	UNSUPPORTED_FACT: '고객이 말하지 않은 제품 사실·용도 언급',
	PREGNANCY_MENTION: '임신 관련 언급',
	INTENT_REVERSAL_RISK: '고객 의도를 반대로 해석할 위험',
	COMPARISON_NEEDS_REVIEW: '다른 제품과 비교하는 표현',
	USAGE_ADVICE_NEEDS_REVIEW: '고객이 말한 사용법에 대한 조언',
	DECLINED_METHOD_RECOMMENDED: '고객이 거절한 방법을 다시 권유',
	COMPENSATION_PROMISE: '보상 약속 표현',
	SAFETY_STOP_CONDITION_NARROWED: '사용 중단 안내가 조건부로 좁혀짐',
	SAFETY_BLAME: '고객 탓으로 들릴 수 있는 안전 안내',
	SAFETY_GUIDANCE_MISSING: '피부·신체 반응 리뷰에 안전 안내 없음',
	COMPOSITION_CLAIM_UNVERIFIED: '원료·성분 주장 근거 미확인',
	GUIDE_RATIO_NOT_LISTED: '공식 안내에 없는 배합비',
	RECALL_MENTION: '리콜 등 제품 이슈 언급(불편 사과로 처리)',
};

export type ReviewHoldReasonInput = {
	draft_status?: string | null;
	review_hold_reasons?: string[] | null;
	ai_review_needs_admin_review?: boolean;
	ai_review_verdict?: string | null;
	ai_review_reason?: string | null;
};

export function describeReviewHoldReason(code: string): string {
	if (code.startsWith('sensitive:')) {
		const key = code.slice('sensitive:'.length);
		return `민감 리뷰: ${SENSITIVE_LABEL[key] || key}`;
	}
	if (code.startsWith('quality:')) {
		const key = code.slice('quality:'.length);
		return `품질 검사: ${QUALITY_LABEL[key] || key}`;
	}
	return RULE_LABEL[code] || code;
}

export function describeReviewHoldReasons(item: ReviewHoldReasonInput): string[] {
	if (String(item.draft_status || '') !== 'generated') return [];
	const out: string[] = [];
	if (item.ai_review_needs_admin_review) {
		const label = item.ai_review_verdict === 'UNAVAILABLE' ? 'AI 검증 불가' : 'AI 보류';
		out.push(item.ai_review_reason ? `${label}: ${item.ai_review_reason}` : label);
	}
	for (const code of item.review_hold_reasons || []) {
		const label = describeReviewHoldReason(String(code || '').trim());
		if (label && !out.includes(label)) out.push(label);
	}
	return out;
}
