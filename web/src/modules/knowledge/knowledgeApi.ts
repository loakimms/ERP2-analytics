import { useCallback, useEffect, useState } from 'react';

export type KnowledgeGet = <T>(url: string, config?: Record<string, any>) => Promise<{ data: T }>;
export type KnowledgePost = <T>(url: string, body: unknown) => Promise<{ data: T }>;

export const KNOWLEDGE_BASE = '/reviews/reply-knowledge';

export type KnowledgePermission = { authenticated: boolean; can_validate: boolean; role: string | null; required_role: string };

export type KnowledgeSummary = {
	total: number;
	invalid: number;
	valid: number;
	authorship: Record<string, number>;
	tiers: Record<string, number>;
	content_validation_of_human_reference_tiers: Record<string, number>;
	unknown_with_knowhow: number;
	revalidation_required?: number;
	extraction_version?: string;
	corpus_version?: string;
	use_authority_scope_total?: number;
	use_authority_counts?: Record<string, number>;
	use_authority_formula?: Record<string, string>;
	reply_reference_eligible?: number;
	generator_fact_eligible?: number;
	unit_fact_scope_units?: number;
	unit_fact_status_counts?: Record<string, number>;
	unit_generator_fact_eligible?: number;
	retrieval_status?: string;
	validation_write_enabled: boolean;
	queue_filters?: string[];
};

export type KnowhowUnit = {
	sentence: string;
	originalText?: string;
	knowledgeType?: string;
	isKnowledgeCandidate?: boolean;
	product?: string[] | string;
	condition?: string;
	analysisLabel?: string;
	generatorFactEligible?: boolean;
	factValidation?: { status: string } | null;
};

export type ValidationRecord = {
	validation_id: string;
	content_validation: string;
	reply_appropriate: string | null;
	guidance_accurate: string | null;
	currently_valid: string | null;
	reference_worthy: string | null;
	note: string | null;
	reviewer_role?: string | null;
	created_at: string | null;
};

export type KnowledgeItem = {
	knowledge_id: string;
	product_title: string | null;
	product_group: string;
	rating: number | null;
	review_written_at: string | null;
	review_text: string;
	reply_text: string;
	authorship: string;
	tier: string;
	knowhow_items: KnowhowUnit[];
	analysis_labels?: string[];
	content_validation: string;
	revalidation_required?: boolean;
	current_use_authority?: string;
	reply_reference_eligible?: boolean;
	generator_fact_eligible?: boolean;
	fact_ineligible_reasons?: string[];
	unit_fact_counts?: { candidates: number; status: Record<string, number>; generator_fact_eligible: number } | null;
	validation_history?: ValidationRecord[];
	extraction_version?: string;
};

export type QueueResponse = { total: number; offset: number; limit: number; items: KnowledgeItem[]; validation_write_enabled: boolean };

export type ClaimEvidence = { source_id: string; entry_key: string };

export type Claim = {
	claim_key: string;
	analysis_label: string;
	quote: string;
	canonical_key?: string | null;
	analysis_class: string;
	content_class?: string;
	downgrade_reasons?: string[];
	target_product?: string | null;
	products?: string[];
	numbers?: string | null;
	target_color?: string | null;
	condition?: string | null;
	analysis_note?: string | null;
	suggested_evidence?: ClaimEvidence[];
	official_color_labels?: string[];
	integrity?: string;
	verifiable?: boolean;
	factValidation?: { status: string; resolution?: string; historyCount?: number } | null;
};

export type ClaimParent = {
	parent_unit_key: string;
	claim_count: number;
	verified_claim_count: number;
	unit_verified_blocked?: boolean;
	claims: Claim[];
};

export type ClaimsResponse = { available: boolean; version?: string; parents: ClaimParent[]; claim_history?: unknown[] };

export type ApplicabilitySummary = {
	total: number;
	queue_total: number;
	by_priority: Record<string, number>;
	by_entry_state: Record<string, number>;
	usable_entries: number;
};

export type ApplicabilityResponse = { contract_version?: string; summary: ApplicabilitySummary };

export type PolicyCard = {
	question_id: string;
	title: string;
	question: string;
	conflict_summary: string;
	guide_conflict: boolean;
	products: string[];
	linked_reply_count: number;
	state: string;
	history_count: number;
	latest: { decision: string; decision_text: string; created_at?: string | null } | null;
	registration_hold?: { code: string; approved: string; unresolved: string; not_approved: string } | null;
};

export type PolicyCardsResponse = {
	available: boolean;
	artifact_version: string;
	pending_count: number;
	counts: Record<string, number>;
	cards: PolicyCard[];
	auto_verified?: boolean;
	generator_connected?: boolean;
	policy_write_enabled?: boolean;
};

export type AiUsageStatus = {
	observed_at: string;
	review_reply_generation: {
		knowledge_gate: { mode: string; reason: string | null; release_id: string | null };
		official_guide_units: 'AS_LOADED' | 'RELEASE_FILTERED' | 'GENERATION_BLOCKED';
		applicability_and_policy_records_applied: boolean;
		past_reply_examples: {
			role: string;
			authorship: string[];
			max_examples: number;
			content_approval_required: boolean;
			approved_reply_ranking_boost?: boolean;
			excluded_content_validation: string[];
		};
	};
	k6_runtime_connected: boolean;
	policy_store_configured: boolean;
	validation_write_enabled: boolean;
	policy_write_enabled: boolean;
};

export type Permission = { authenticated: boolean; can_validate: boolean; role: string | null; required_role: string };

export type KnowledgeErrorKind = 'NOT_CONFIGURED' | 'UNAVAILABLE' | 'UNAUTHENTICATED' | 'FORBIDDEN' | 'NOT_FOUND' | 'SERVER' | 'NETWORK';

export type KnowledgeError = { kind: KnowledgeErrorKind; status: number | null; code: string | null };

export function classifyKnowledgeError(error: any): KnowledgeError {
	const status = Number(error?.response?.status || 0) || null;
	const detail = error?.response?.data?.detail;
	const code = typeof detail === 'string' ? detail : typeof detail?.code === 'string' ? detail.code : null;
	if (status === null) return { kind: 'NETWORK', status, code: null };
	if (status === 503 && code === 'POLICY_STORE_NOT_CONFIGURED') return { kind: 'NOT_CONFIGURED', status, code };
	if (status === 503) return { kind: 'UNAVAILABLE', status, code };
	if (status === 401) return { kind: 'UNAUTHENTICATED', status, code };
	if (status === 403) return { kind: 'FORBIDDEN', status, code };
	if (status === 404) return { kind: 'NOT_FOUND', status, code };
	return { kind: 'SERVER', status, code: status >= 500 ? null : code };
}

export const ERROR_MESSAGES: Record<KnowledgeErrorKind, { title: string; guide: string }> = {
	NOT_CONFIGURED: {
		title: '정책 데이터 미구성',
		guide: '이 환경에는 정책 결정 저장소가 아직 만들어지지 않았습니다. "결정 0건"이 아니라 집계 대상 자체가 없는 상태입니다. 저장소 구성은 별도 승인 후 진행합니다.',
	},
	UNAVAILABLE: { title: '현재 확인 불가', guide: '기준 자료를 불러올 수 없어 표시하지 않았습니다. 잠시 후 다시 시도하세요.' },
	UNAUTHENTICATED: { title: '로그인이 필요합니다', guide: '로그인 후 다시 시도하세요.' },
	FORBIDDEN: { title: '권한이 없습니다', guide: '이 항목은 운영 관리자(ops_admin) 이상만 볼 수 있습니다.' },
	NOT_FOUND: { title: '현재 확인 불가', guide: '연결된 서버가 이 조회 기능을 아직 제공하지 않습니다(서버 업데이트 필요).' },
	SERVER: { title: '서버 오류', guide: '예상하지 못한 서버 오류입니다. 정상 상태로 간주하지 말고 운영 담당자에게 알려 주세요.' },
	NETWORK: { title: '서버에 연결할 수 없습니다', guide: '네트워크 또는 서버 기동 상태를 확인하세요.' },
};

export type Resource<T> = {
	status: 'loading' | 'ok' | 'error';
	data: T | null;
	error: KnowledgeError | null;
	fetchedAt: Date | null;
	reload: () => void;
};

export function useKnowledgeResource<T>(get: KnowledgeGet, url: string | null, params?: Record<string, any>): Resource<T> {
	const [state, setState] = useState<Omit<Resource<T>, 'reload'>>({ status: 'loading', data: null, error: null, fetchedAt: null });
	const [nonce, setNonce] = useState(0);
	const paramsKey = JSON.stringify(params || {});
	useEffect(() => {
		if (!url) return;
		let alive = true;
		setState((s) => ({ ...s, status: 'loading', error: null }));
		get<T>(url, params ? { params } : undefined)
			.then((res) => alive && setState({ status: 'ok', data: res.data, error: null, fetchedAt: new Date() }))
			.catch((err) => alive && setState({ status: 'error', data: null, error: classifyKnowledgeError(err), fetchedAt: new Date() }));
		return () => {
			alive = false;
		};
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [get, url, paramsKey, nonce]);
	const reload = useCallback(() => setNonce((n) => n + 1), []);
	return { ...state, reload };
}

export const label = (map: Record<string, string>, key: string | null | undefined) => (key ? map[key] || key : '-');

export const fmt = (n: number | null | undefined) => (typeof n === 'number' ? n.toLocaleString('ko-KR') : '-');

export const formatKst = (value: Date | string | null | undefined) => {
	if (!value) return '-';
	const d = typeof value === 'string' ? new Date(value) : value;
	return Number.isNaN(d.getTime())
		? String(value)
		: d.toLocaleString('ko-KR', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
};

export const PRODUCT_LABELS: Record<string, string> = { HENNA: '헤나', HAIR_PACK: '헤어팩', SHAMPOO: '샴푸', JOJOBA: '호호바 오일' };

export const PRODUCT_CODE_LABELS: Record<string, string> = {
	P_HENNA_RED: '레드 헤나',
	P_HENNA_BROWN: '브라운 헤나',
	P_HENNA_NATURAL: '내추럴 헤나',
	P_AMLA: '암라',
	P_JOJOBA_OIL: '호호바 오일',
	P_ESSENTIAL_OIL: '에센셜 오일',
	P_SHAMPOO_BEER_YEAST: '맥주효모 샴푸',
	P_SHAMPOO_RED_COLLAGEN: '레드 콜라겐 샴푸',
	P_HAIRPACK_DAMAGE_CARE: '데미지 케어 헤어팩',
	P_HAIRPACK_DEEP_CLEAN: '딥 클린 헤어팩',
	P_HAIRPACK_VOLUME_UP: '볼륨 업 헤어팩',
	P_HAIRPACK_SCALP_CARE: '스칼프 케어 헤어팩',
	FAM_HENNA_POWDER: '헤나 파우더 (제품 미특정)',
	FAM_HERB_HAIRPACK: '허브 헤어팩 (제품 미특정)',
	UNKNOWN: '제품 미확인',
};

export const productNames = (codes: string[] | null | undefined): string =>
	(codes || []).length ? (codes || []).map((c) => PRODUCT_CODE_LABELS[c] || c).join(', ') : '제품 미확인';

const SOURCE_KIND_LABELS: Array<[RegExp, string]> = [
	[/^rrk:naver_review:(\d+)$/, '답글'],
	[/^product:(\d+)$/, '상품 문의'],
	[/^customer:(\d+)$/, '고객 문의'],
];

/** "rrk:naver_review:N" -> "답글 N", "product:N" -> "상품 문의 N", "customer:N" -> "고객 문의 N". */
export const sourceNumber = (knowledgeId: string | null | undefined): string => {
	const k = String(knowledgeId || '');
	for (const [rx, name] of SOURCE_KIND_LABELS) {
		const m = rx.exec(k);
		if (m) return `${name} ${m[1]}`;
	}
	return k || '-';
};

export const CONTENT_VALIDATION_LABELS: Record<string, string> = {
	PENDING: '검토 전',
	APPROVED: '답글 내용 승인',
	HOLD: '보류',
	EXCLUDED: '제외',
	OUTDATED: '현재 무효',
};

export const USE_AUTHORITY_LABELS: Record<string, string> = {
	EXCLUDED_INVALID_REPLY: '무효 답글',
	AI_ORIGIN_REFERENCE: 'AI 출처 답글',
	HISTORICAL_REPLY_ORIGINAL: '과거 응대 원문',
	EXTRACTED_KNOWLEDGE: '추출만 됨 (미검증)',
	VALIDATION_STALE_REPLY_CHANGED: '원문 변경으로 기존 검토 미적용',
	APPROVED_HISTORICAL_REFERENCE: '답글 승인 · 응대 참고용',
	APPROVED_NOT_CURRENTLY_VALID: '승인됐으나 현재 유효성 미확인',
	REVALIDATION_REQUIRED: '재검토 필요',
	VALIDATION_HOLD: '보류',
	VALIDATION_EXCLUDED: '제외',
	VALIDATION_OUTDATED: '현재 무효',
	VALIDATED_KNOWLEDGE: '항목별 사실 확인 완료',
};

export const AUTHORSHIP_LABELS: Record<string, string> = {
	HUMAN_CONFIRMED: '사람 작성 확인',
	LIKELY_HUMAN: '사람 작성 추정',
	UNKNOWN: '작성자 불명',
	AI_CONFIRMED: 'AI 작성 확인',
	AI_HUMAN_EDITED: 'AI 작성 후 사람 수정',
	LIKELY_AI: 'AI 작성 추정',
	INVALID: '무효',
};

export const CLAIM_CLASS_LABELS: Record<string, string> = {
	VERIFY_CANDIDATE: '공식 근거 대조 후보',
	PARTIAL: '일부만 공식 근거와 대응',
	PENDING: '공식 근거 부족',
	CONFLICT: '공식 근거와 충돌 가능',
};

export const CLAIM_INTEGRITY_LABELS: Record<string, string> = {
	OK: '원문과 일치',
	PARENT_UNIT_NOT_CURRENT: '상위 항목이 바뀜 (검증 불가)',
	REPLY_CHANGED: '답글 원문이 바뀜 (검증 불가)',
	CLAIM_TEXT_MISMATCH: '주장 문장·위치 불일치 (검증 불가)',
};

export const FACT_STATUS_LABELS: Record<string, string> = {
	PENDING: '사실 확인 전',
	VERIFIED: '공식 근거로 확인',
	HOLD: '보류',
	REJECTED: '공식 근거와 불일치',
	OUTDATED: '현재 무효',
};

export const ENTRY_STATE_LABELS: Record<string, string> = {
	APPROVED: '적용 승인',
	PARTIALLY_APPROVED: '일부 제품만 승인',
	PENDING: '검토 전',
	HOLD: '보류',
	REVOKED: '승인 철회',
	APPROVED_LEGACY: '이전 기준 승인',
};

export const POLICY_STATE_LABELS: Record<string, string> = {
	PENDING: '결정 대기',
	CURRENT: '결정 유효',
	REEVALUATION_REQUIRED: '재판정 필요',
	POLICY_SOURCE_MISSING: '공식 근거 누락(보류)',
};

export const POLICY_DECISION_LABELS: Record<string, string> = {
	GUIDE_STANDARD: '공식 가이드 기준 적용',
	HUMAN_SUPPLEMENT: '사람 답글의 보충 설명 인정',
	NEEDS_EVIDENCE: '추가 근거 확인 필요',
	EXCLUDE_EXPRESSION: '현재 표현 사용 제외',
};

export const QUEUE_FILTER_LABELS: Record<string, string> = {
	all_candidates: '전문 안내 포함 전체',
	unknown_knowhow: '작성자 불명 중 전문 안내 포함',
	provisional_knowhow: '사람 작성 추정 중 전문 안내 포함',
	provisional_all: '사람 작성 추정 전체',
	revalidation_required: '재검토 필요 (의미가 달라진 승인 답글)',
};

export type RiskCategory = { code: string; level: string; aspects: string[]; signals: { source: string; code: string }[]; rule: string };
export type UnitRisk = { overall: string; categories: RiskCategory[]; high_risk: boolean; not_detected_is_not_safe: boolean };

export type ApprovalUnitSummary = {
	unit_key: string;
	n0_group_id: string | null;
	n0_group_kind: string;
	group_trace_complete: boolean;
	claim_type: string;
	products: string[];
	guide_products: string[] | null;
	condition_key: string;
	values: string[];
	detected_modality: string;
	detected_assertion_role: string;
	aspects: string[];
	policy_links: string[] | null;
	registration_hold_links: string[] | null;
	conflict_status: string | null;
	conflict_peer_count?: number | null;
	distinct_source_count: number | null;
	member_count: number;
	unit_sha256?: string;
	condition_status?: string;
	condition_restorations?: { source: string; condition_ref: string; condition_class?: string }[];
	product_scope?: { status: string; source: string | null; listing_ids: string[]; listing_candidates: string[] } | null;
	assertion_role_counts?: Record<string, number>;
	author_identities?: string[];
	admin_relation_flags?: string[];
	risk_overall?: string;
	approval_state?: string | null;
	unit_decided?: boolean | null;
	claims_decided?: number | null;
	scope_qualifiers?: string[];
	preview?: SourceExcerpt | null;
	focus_knowledge_id?: string | null;
};

export type ApprovalMember = {
	claim_ref: string;
	knowledge_id: string;
	trace_complete: boolean;
	condition: { status: string; source?: string; condition_ref?: string } | null;
	assertion_role: string | null;
	author_identity: string | null;
	context_flags: string[];
	scope_qualifiers?: string[];
	source_excerpt?: SourceExcerpt;
};

export type SourceExcerpt = { status: string; before?: string; text?: string; after?: string };

export type ApprovedExpression = {
	source: 'ORIGINAL' | 'REVISED';
	original_refs: { knowledge_id: string; span: number[] | null }[];
	revised_statement: string | null;
	revision_reason: string | null;
	condition_limit: string | null;
	excluded_qualifiers: string[];
};

export type WriteTarget = {
	isolated: boolean;
	reason: string | null;
	environment: string;
	backend: string;
	allowed?: boolean;
	mode?: 'ISOLATED_TEST' | 'NAS_OPERATIONAL' | null;
};

export const OPERATIONAL_ENVIRONMENT = 'NAS_OPERATIONAL';

export const WRITE_TARGET_REASON_LABELS: Record<string, string> = {
	ENVIRONMENT_NOT_ISOLATED: '격리 테스트 환경이 아님',
	DATABASE_NOT_ISOLATED: '격리 테스트 DB가 아님',
	DATABASE_NOT_POSTGRESQL: '운영 지식 DB(PostgreSQL)가 아님',
	OPERATIONAL_APPROVAL_MISSING: '운영 저장 승인 번호 없음',
	OPERATIONAL_AUTH_NOT_ENFORCED: '실제 로그인 강제·테스트 모드 해제 조건 미충족',
	TARGET_DB_NOT_DECLARED: '운영 대상 DB 식별값 미지정',
	DATABASE_IDENTITY_UNAVAILABLE: 'DB 식별값을 읽을 수 없음',
	DATABASE_IDENTITY_MISMATCH: '지정된 운영 지식 DB와 다른 DB',
	K2_REFERENCE_MISSING: '공식 근거 기준 해시 미지정',
	K2_REFERENCE_MISMATCH: '공식 근거 기준 해시 불일치',
	CLAIM_WRITER_DB_NOT_CONFIGURED: '승인 저장 전용 DB 계정 미설정',
	CLAIM_WRITER_DB_NOT_POSTGRESQL: '승인 저장 전용 연결이 운영 DB 형식이 아님',
	CLAIM_WRITER_DB_UNAVAILABLE: '승인 저장 전용 DB 계정 연결 실패',
	CLAIM_WRITER_STORE_NOT_VISIBLE: '승인 저장 전용 계정에서 승인 기록 테이블이 보이지 않음',
	CLAIM_WRITER_IS_SUPERUSER: '승인 저장 전용 계정이 관리자 권한 계정임',
	CLAIM_WRITER_PRIVILEGE_TOO_BROAD: '승인 저장 전용 계정 권한이 필요 이상으로 넓음',
	CLAIM_WRITER_PRIVILEGE_MISSING: '승인 저장 전용 계정에 조회·추가 권한 없음',
	CLAIM_WRITER_DB_MISMATCH: '승인 저장 전용 계정이 다른 DB에 연결됨',
	CLAIM_WRITER_DB_NOT_ISOLATED: '격리 시험에서 전용 계정 DB가 격리 DB가 아님',
};

export const writeTargetAllowed = (t: WriteTarget | undefined) => (t ? (t.allowed ?? t.isolated) : false);

export type ClaimApprovalRecord = {
	approval_id: string;
	decision: string;
	target_kind: string;
	target_claim_ref: string | null;
	products: string[];
	approved_aspects: string[];
	held_aspects: string[];
	excluded_aspects: string[];
	hold_reason: string | null;
	created_at: string | null;
	derived?: { state: string; stale_reasons?: string[] };
	approved_statement?: string | null;
	approved_expression?: ApprovedExpression | null;
	exclusion_reason?: string | null;
	evidence?: { type: string; source_id?: string; entry_key?: string; question_id?: string; aspects?: string[] }[];
	evidence_types?: string[];
	risk_review?: Record<string, string[]> | null;
	note?: string | null;
	reviewer_role?: string | null;
	member_claims?: unknown[];
};

export type ClaimApprovalVerify = {
	ok: boolean;
	code?: string;
	detail?: unknown;
	would_supersede?: string;
	write_enabled?: boolean;
	write_target?: WriteTarget;
	scope?: {
		target_kind: string;
		claim_ref: string | null;
		products: string[];
		condition_key: string;
		decision: string;
		approved_aspects: string[];
		held_aspects: string[];
		excluded_aspects: string[];
		member_count: number;
		approved_expression?: ApprovedExpression | null;
		exclusion_reason?: string | null;
		hold_reason?: string | null;
		scope_qualifiers?: string[];
	};
};

export type ClaimApprovalSaved = { ok: boolean; duplicate: boolean; claim_approval: ClaimApprovalRecord; release_state: string; ai_usage: string };

export const CONDITION_STATUS_LABELS: Record<string, string> = {
	STATED: '조건 명시',
	NOT_STATED: '조건 없음 (원문 그대로 · 관리자 확인)',
	RESTORED: '조건 복원 (기존 자료 근거 · 관리자 확인)',
	CONTEXT_AMBIGUOUS: '조건 미확정 (문맥에 조건 있음 · 연결 불가)',
	INCONSISTENT: '조건 불일치 (주장마다 다름)',
};

export const PRODUCT_SCOPE_LABELS: Record<string, string> = {
	RESOLVED: '제품 확정',
	FAMILY_ONLY: '제품군까지만 확인',
	UNRESOLVED: '제품 미확정',
};

export const ASSERTION_ROLE_LABELS: Record<string, string> = {
	COMPANY_GUIDANCE: '회사 안내',
	CUSTOMER_EXPERIENCE_ECHO: '고객 경험 인용',
	CONDITIONAL_EXPECTATION: '조건부 예상',
	UNSPECIFIED: '역할 미확정',
};

export const AUTHOR_IDENTITY_LABELS: Record<string, string> = {
	HUMAN_CONFIRMED: '사람 작성 확인',
	COMPANY_POSTED_NO_AI_DRAFT: '회사 게시 · AI 초안 없음',
	LIKELY_HUMAN: '사람 작성 추정',
	AI_GENERATED_OR_EDITED: 'AI 작성·수정',
	UNKNOWN: '작성자 불명',
};

export const DECISION_LABELS: Record<string, string> = {
	APPROVED: '승인',
	APPROVED_WITH_LIMIT: '제한 승인',
	HOLD: '보류',
	EXCLUDED: '사용 제외',
	REVOKED: '승인 철회',
};

export const HOLD_REASON_LABELS: Record<string, string> = {
	POLICY_NOT_REGISTERED: '정책 미등록',
	PRODUCT_UNRESOLVED: '제품 미확정',
	CONDITION_UNRESOLVED: '조건 미확정',
	EVIDENCE_MISSING: '근거 없음',
	ROLE_UNCLASSIFIED: '진술 역할 미확정',
	OWNER_DECISION_REQUIRED: '소유자 결정 필요',
	EVIDENCE_CONFLICTED: '근거 충돌',
	EVIDENCE_ENV_MISMATCH: '근거 환경 불일치',
	RISK_REVIEW_PENDING: '위험 검토 대기',
};

export const MODALITY_LABELS: Record<string, string> = { OPTION: '선택 가능', REQUIRED: '필수', PREFERRED: '권장', COMPARATIVE: '비교' };

export const CLAIM_APPROVAL_ERROR_LABELS: Record<string, string> = {
	CLAIM_APPROVAL_HOLD_ONLY: '미확정 범위(조건·제품)가 포함되어 승인할 수 없습니다. 보류 또는 사용 제외만 가능합니다.',
	CLAIM_APPROVAL_RISK_BLOCKED: '고위험 자동 차단 범위입니다. 승인할 수 없습니다.',
	CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER: '고위험 항목은 공식 근거 또는 소유자 결정이 있어야 승인할 수 있습니다.',
	CLAIM_APPROVAL_CONFLICTS_POLICY: '등록된 정책 결정(K1)과 충돌합니다. 승인할 수 없습니다.',
	CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE: '정책 결정의 적용 범위 밖입니다.',
	CLAIM_APPROVAL_IN_UNRESOLVED_POLICY_SCOPE: '정책이 아직 결정되지 않은 범위입니다(D06·D07 등). 보류만 가능합니다.',
	CLAIM_APPROVAL_CONFLICTS_OFFICIAL: '공식 근거의 값과 다릅니다.',
	CLAIM_APPROVAL_CONFLICTING_VARIANT: '같은 조건·표현으로 이미 다른 값이 승인되어 있습니다.',
	CLAIM_APPROVAL_DUPLICATE_FACT: '같은 사실이 다른 승인 단위에서 이미 승인되어 있습니다(중복 저장 방지).',
	ADMIN_N0_RELATION_UNCONFIRMED: '관리자 분해 주장과 N0 주장의 대응이 1:1이 아닙니다. 개별 주장 단위로만 검토하세요.',
	TRACE_INCOMPLETE: '묶음 추적이 불완전합니다. 개별 주장 단위로만 승인할 수 있습니다.',
	EXPRESSION_SCOPE_MISMATCH: '탐지된 표현(필수/선택·진술 역할)과 선택한 표현 범위가 다릅니다.',
	EXPRESSION_SCOPE_UNSPECIFIED: '표현 범위가 확정되지 않아 제한 승인만 가능합니다.',
	CUSTOMER_EXPERIENCE_NOT_PRODUCT_FACT: '고객 경험 인용은 제품 사실로 승인할 수 없습니다(제한 승인만 가능).',
	EXPERT_PRACTICE_AUTHOR_UNVERIFIED: '작성자가 확인되지 않은 답글은 실무 근거로 쓸 수 없습니다.',
	CLAIM_APPROVAL_STALE_VIEW: '다른 판정이 먼저 저장되었거나 화면이 오래되었습니다. 새로고침 후 다시 확인하세요.',
	APPROVAL_UNIT_CHANGED: '승인 단위가 바뀌었습니다(지문 불일치). 새로고침 후 다시 확인하세요.',
	CLAIM_APPROVAL_REQUEST_ID_REUSED: '같은 요청 번호로 다른 내용이 이미 저장되었습니다.',
	POLICY_STORE_NOT_CONFIGURED: '정책 결정 저장소가 구성되지 않아 소유자 결정 근거를 확인할 수 없습니다.',
	CLAIM_APPROVAL_STORE_NOT_CONFIGURED: '승인 저장소가 구성되지 않았습니다.',
	CLAIM_APPROVAL_TARGET_NOT_ISOLATED: '격리 테스트 환경이 아니어서 저장할 수 없습니다.',
	CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED: '운영 지식 DB 저장 보안 조건이 충족되지 않아 저장하지 않았습니다.',
	BUNDLE_MEMBERS_DIFFER: '묶음 안의 주장끼리 제품·조건·역할·근거 범위·위험이 달라 일괄 승인할 수 없습니다. 주장별로 검토하세요.',
	CLAIM_DECISION_DIFFERS: '이 묶음에 주장별로 따로 저장된 다른 판정이 있어 일괄 승인할 수 없습니다. 주장별로 검토하세요.',
	claim_approval_write_not_enabled: '승인 쓰기 스위치가 꺼져 있습니다.',
	EVIDENCE_ENV_MISMATCH: '근거 환경 지문이 일치하지 않습니다.',
	RISK_REVIEW_INCOMPLETE: '확인 항목을 모두 체크해야 승인할 수 있습니다. 확인할 수 없는 항목이 있으면 보류하세요.',
	EXPERT_REVIEW_INCOMPLETE: '실무 근거 확인 항목 4개를 모두 체크하세요.',
	NOTE_REQUIRED: '철회 사유를 입력하세요.',
	APPROVED_STATEMENT_REQUIRED: '승인 문장을 입력하세요.',
	EVIDENCE_REQUIRED: '승인 근거를 선택하세요.',
	ASPECT_EVIDENCE_MISSING: '승인 측면마다 근거가 필요합니다.',
	DECISION_ASPECT_MISMATCH: '판정과 측면 선택이 맞지 않습니다(제한 승인은 보류·제외 측면 필요).',
	CLAIM_APPROVAL_REPLY_EXCEPTED_BY_DECISION: '소유자가 이 답글을 결정 적용에서 제외했습니다. 승인할 수 없습니다(주장 자체가 틀렸다는 뜻은 아님).',
	CLAIM_APPROVAL_OUTSIDE_DECISION_SCOPE: '소유자 결정에 없는 값·선호·범위 표현이 포함되어 있습니다. 결정된 범위만 승인할 수 있습니다.',
	OWNER_DECISION_SCOPE_UNMAPPED: '소유자 결정 문장이 바뀌어 승인 범위를 확인할 수 없습니다. 보류하세요.',
	CLAIM_APPROVAL_ORIGINAL_CARRIES_UNAPPROVED_SCOPE: '원문에 승인하지 않는 내용(보류·제외한 측면, 결과 색상 조건 등)이 포함되어 원문 그대로는 승인할 수 없습니다. 승인하는 내용만 남긴 문장으로 수정하세요.',
	CLAIM_APPROVAL_LIMIT_REQUIRED: '승인하지 않는 조건이 있어 "제한 승인"만 가능합니다.',
	CLAIM_APPROVAL_REVISION_OUT_OF_SCOPE: '수정 문장이 원래 주장보다 범위를 넓힙니다(색상·새 값·범위 표현). 원래 범위 안에서만 수정하세요.',
	ORIGINAL_EXPRESSION_HAS_REVISION: '원문 그대로 승인할 때는 수정 문장을 넣지 않습니다.',
	APPROVAL_UNIT_REGISTRY_UNAVAILABLE: '검토 목록 자료를 불러올 수 없습니다. 잠시 후 다시 시도하세요.',
	ASPECT_NOT_IN_UNIT: '이 주장에 없는 내용을 판정하려 했습니다. 화면을 새로 고친 뒤 다시 판정하세요.',
	ASPECT_SCOPE_INCOMPLETE: '모든 내용(측면)에 승인·보류·사용 제외 중 하나를 정해야 합니다.',
	ASPECT_SCOPE_OVERLAP: '같은 내용을 승인과 보류(또는 제외)에 동시에 넣을 수 없습니다.',
	CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OWNER_DECISION: '고위험 내용은 소유자 결정이 있어야 승인할 수 있습니다. 보류하고 소유자 결정을 요청하세요.',
	CLAIM_APPROVAL_SCOPE_OVERLAP: '같은 주장에 이미 다른 판정 기록이 있습니다. 이력을 확인하고 필요하면 철회 후 다시 판정하세요.',
	CLAIM_TRACE_MISSING: '이 주장의 원문 위치를 확인할 수 없어 개별 승인이 불가합니다. 보류하세요.',
	CONDITION_SCOPE_MISMATCH: '판정한 조건이 이 주장의 조건과 다릅니다. 화면을 새로 고친 뒤 다시 판정하세요.',
	EVIDENCE_ASPECT_NOT_APPROVED: '선택한 근거가 승인하지 않은 내용을 근거로 들고 있습니다. 승인 범위 안의 근거만 선택하세요.',
	EVIDENCE_ASPECT_NOT_IN_UNIT: '선택한 근거가 이 주장과 다른 내용을 다룹니다.',
	EVIDENCE_ASPECT_NOT_SUPPORTED: '이 공식 가이드 항목은 승인하려는 내용을 다루지 않습니다. 다른 근거를 고르거나 보류하세요.',
	EVIDENCE_DOES_NOT_STATE_CLAIM: '공식 근거에 이 주장 내용이 적혀 있지 않습니다. 보류하세요.',
	EVIDENCE_DOES_NOT_STATE_VALUE: '공식 근거에 이 주장의 값(비율·시간 등)이 적혀 있지 않습니다. 값이 같은 근거를 고르거나 보류하세요.',
	EVIDENCE_ENTRY_NOT_FOUND: '선택한 공식 가이드 항목을 찾을 수 없습니다. 화면을 새로 고치세요.',
	EVIDENCE_PRODUCT_NOT_APPROVED: '이 공식 가이드 항목은 아직 제품별 적용 승인(공식 근거 확인)이 안 되어 근거로 쓸 수 없습니다. 해당 근거를 빼거나, 먼저 공식 근거 확인을 마치세요.',
	EVIDENCE_PRODUCT_NOT_COVERED: '공식 근거가 이 주장의 제품을 모두 다루지 않습니다. 제품이 맞는 근거를 고르거나 보류하세요.',
	EVIDENCE_PRODUCT_UNMAPPED: '공식 근거의 제품을 확인할 수 없습니다. 보류하세요.',
	EVIDENCE_TYPE_INVALID: '근거 종류가 올바르지 않습니다. 화면을 새로 고치세요.',
	EXCLUSION_REASON_ONLY_FOR_EXCLUDED: '제외 사유는 사용 제외를 고를 때만 입력합니다.',
	EXPERT_TRACE_INCOMPLETE: '원문 위치가 확인되지 않은 주장은 실무 근거만으로 승인할 수 없습니다.',
	EXPRESSION_ONLY_FOR_APPROVAL: '승인 문장·조건 제한은 승인할 때만 입력합니다.',
	HOLD_REASON_NOT_OBSERVED: '선택한 보류 사유가 현재 상태와 맞지 않습니다. 다른 보류 사유를 고르세요.',
	HOLD_REASON_ONLY_FOR_HOLD: '보류 사유는 보류를 고를 때만 입력합니다.',
	HOLD_REASON_REQUIRED: '보류 사유를 고르세요.',
	INVALID_DECISION: '판정 종류가 올바르지 않습니다. 화면을 새로 고치세요.',
	INVALID_FIELD: '입력값 형식이 올바르지 않습니다. 화면을 새로 고친 뒤 다시 시도하세요.',
	INVALID_TARGET_KIND: '판정 대상이 올바르지 않습니다. 화면을 새로 고치세요.',
	OWNER_DECISION_NOT_CURRENT: '소유자 결정이 최신 상태가 아닙니다(변경·대체됨). 화면을 새로 고친 뒤 다시 확인하세요.',
	OWNER_DECISION_NOT_LINKED: '이 주장과 연결되지 않은 소유자 결정입니다.',
	PRODUCT_OUT_OF_UNIT_SCOPE: '이 주장에 없는 제품까지 승인하려 했습니다.',
	PRODUCTS_REQUIRED: '대상 제품이 확인되지 않아 저장할 수 없습니다.',
	REVOKE_REQUIRES_APPROVAL: '철회할 승인 기록이 없습니다.',
	REVISION_REASON_REQUIRED: '표현을 수정한 이유를 입력하세요.',
	EXPRESSION_SOURCE_REQUIRED: '원문 그대로 승인할지, 표현을 수정할지 선택하세요.',
	EXCLUSION_REASON_REQUIRED: '사용 제외 사유를 선택하세요.',
	CONDITION_LIMIT_TEXT_REQUIRED: '조건 제한 내용을 입력하세요.',
	CONDITION_LIMIT_ONLY_WITH_LIMIT: '조건 제한은 "제한 승인"에서만 쓸 수 있습니다.',
};

export type ApprovalUnitList = {
	registry: { version: string; counts: Record<string, any> | null };
	store_configured: boolean;
	total: number;
	offset: number;
	limit: number;
	items: ApprovalUnitSummary[];
};

export type EvidenceCandidate = {
	source_id: string;
	entry_key: string;
	kind: string;
	aspects: string[];
	statement: string | null;
	usability: string;
	conflict: { code: string } | null;
	unit_values_stated?: string[];
};

/** Why an official entry cannot back this claim, or null when it can. */
export const evidenceBlock = (e: EvidenceCandidate): string | null =>
	e.conflict
		? '제품 적용 충돌 — 근거로 사용 불가'
		: e.usability !== 'USABLE'
			? '제품별 공식 근거 승인 전 — 근거로 사용 불가'
			: null;

export type ApprovalScopeState = { approval_id: string; state: string; decision: string; stale_reasons: string[]; products: string[]; target_kind: string; target_claim_ref: string | null };

export type ApprovalUnitDetail = {
	unit: ApprovalUnitSummary;
	risk: UnitRisk;
	evidence_candidates: EvidenceCandidate[];
	policy: { question_id: string; status: string; decision_id?: string | null; decision_text?: string | null; question_aspects?: string[] }[];
	review_checklists?: Record<string, string[]>;
	source_excerpt_limit?: number;
	group_unit_count: number;
	members?: ApprovalMember[];
	member_risk?: Record<string, UnitRisk>;
	history: ClaimApprovalRecord[] | null;
	state: { scopes: ApprovalScopeState[]; approval_state: string; unit_decided?: boolean; claims_decided?: number } | null;
	store_configured: boolean;
	write_enabled: boolean;
	write_target?: WriteTarget;
	k2_records_digest_sha256?: string;
	release: { state: string; ai_usage: string; reason: string };
};

export type ClaimApprovalSummary = {
	registry_available: boolean;
	registry_counts: Record<string, any> | null;
	store_configured: boolean;
	write_enabled: boolean;
	write_target?: WriteTarget;
	release_state: string;
	ai_usage: string;
	k5_release_v1_includes_claim_approvals: boolean;
	claim_approval_counts: Record<string, number> | null;
	record_count: number | null;
	risk_counts?: Record<string, number> | null;
};

export const CLAIM_TYPE_LABELS: Record<string, string> = {
	OTHER_INFO: '기타 안내',
	COLOR_RESULT: '염색 결과 색상',
	SAFETY_CAUTION: '안전·주의',
	EFFICACY_CLAIM: '효능 표현',
	USAGE_PROCEDURE: '사용 절차',
	ORDER_SHIPPING: '주문·배송',
	MIXING_RATIO: '배합 비율',
	EXCHANGE_RETURN: '교환·반품',
	CUSTOMER_GUIDANCE: '고객 안내',
	USAGE_INTERVAL: '사용 간격',
	INGREDIENT: '성분',
	PURCHASE_GUIDE: '구매 안내',
	CERTIFICATION_CLAIM: '인증 표현',
	USAGE_DURATION: '방치 시간',
	USAGE_AMOUNT: '사용량',
	PRODUCT_DESCRIPTION: '제품 설명',
	STORAGE: '보관',
};

export const SCOPE_QUALIFIER_LABELS: Record<string, string> = {
	RESULT_COLOR_CONDITION: '결과 색상 조건 포함 ("붉게 나오면" 등)',
	VALUE_RANGE_QUALIFIER: '범위 표현 포함 ("2시간 이상" 등)',
	PREFERENCE: '선호 표현 포함 ("더 추천" 등)',
};

export const SOURCE_EXCERPT_LABELS: Record<string, string> = {
	SOURCE_NOT_STORED: '이 환경에 원문이 저장되어 있지 않습니다.',
	SOURCE_CHANGED: '원문이 추출 이후 바뀌어 표시하지 않습니다(재검토 필요).',
	SPAN_MISSING: '원문 위치 정보가 없어 표시할 수 없습니다.',
	NOT_LOADED: '원문 미리보기는 앞쪽 주장만 불러옵니다. 개별 주장을 선택하세요.',
};

export const EXCLUSION_REASON_LABELS: Record<string, string> = {
	NOT_PRODUCT_KNOWLEDGE: '제품 지식이 아님 (인사·감사 등)',
	CUSTOMER_EXPERIENCE_ONLY: '고객 경험 인용일 뿐임',
	INCORRECT: '내용이 틀림',
	OUTSIDE_SCOPE: '수자타 AI 사용 범위 밖',
	DUPLICATE: '다른 주장과 중복',
};

export const EVIDENCE_TYPE_LABELS: Record<string, string> = {
	OFFICIAL_K2: '공식 가이드',
	OWNER_K1: '소유자 결정',
	EXPERT_PRACTICE: '실무 근거(관리자 확인)',
	ADMIN_JUDGEMENT: '관리자 판단(승인 이유 기록)',
};

export const REVIEWER_ROLE_LABELS: Record<string, string> = { super_admin: '최고 관리자', ops_admin: '운영 관리자' };

export const REVIEW_CODE_LABELS: Record<string, string> = {
	CONDITION_NOT_STATED: '조건이 적혀 있지 않은 주장',
	CONDITION_RESTORED: '앞 문장에서 조건을 복원한 주장',
	CONDITION_INHERITED: '앞 문장의 조건을 이어받은 주장',
	CONTEXT_DEPENDENT: '문맥(색상 목표 등)에 따라 달라지는 주장',
	SEQUENCE_INTERVAL: '사용 순서·간격이 있는 주장',
	OFFICIAL_CONFLICT_CANDIDATE: '공식 가이드와 다를 수 있는 주장',
	N0_RISK_DIAGNOSTIC: '자동 위험 신호가 있는 주장',
};

export const CHECKLIST_ITEM_LABELS: Record<string, string> = {
	source_context: '원문 앞뒤 문맥을 확인했다',
	products: '대상 제품이 맞다',
	usage_step: '사용 단계(언제 하는 일인지)가 맞다',
	condition_absent: '조건 없이도 항상 맞는 내용이다',
	evidence_basis: '선택한 근거가 이 내용을 뒷받침한다',
	conflict_safety: '공식 가이드·안전 안내와 충돌하지 않는다',
	restored_condition: '복원된 조건이 원문과 같다',
	context_excluded: '문맥 조건은 승인 범위에서 뺐다',
	sequence_order: '사용 순서가 맞다',
	interval_value: '간격·시간 값이 맞다',
	official_compared: '공식 가이드 값과 비교했다',
	condition_difference: '가이드와 다른 점은 조건 차이로 설명된다',
	risk_signal_reviewed: '위험 신호를 확인했다',
};

export const EXPERT_REVIEW_LABELS: Record<string, string> = {
	basis: '실제 상담에서 쓰는 근거가 있다',
	consistency: '다른 답글과 내용이 일관된다',
	conflict: '공식 가이드·소유자 결정과 충돌하지 않는다',
	safety: '안전에 영향을 주지 않는다',
};

/** Why an aspect cannot be approved and what resolves it (shown next to the blocked aspect). */
export const BLOCK_HELP: Record<string, { reason: string; resolve: string }> = {
	STOP_GUIDANCE_NARROWED: { reason: '사용 중단 안내를 좁히는 표현입니다.', resolve: '공식 안전 안내 문구로만 안내합니다(승인 대상 아님).' },
	UNAPPROVED_COLOR_RESULT: { reason: '결과 색상은 소유자 결정(D06·D07)이 보류 중입니다.', resolve: '소유자가 색상 기준을 결정한 뒤 다시 검토합니다.' },
	EFFICACY: { reason: '효능 표현은 광고 기준상 자동 차단됩니다.', resolve: '공식 근거가 있는 표현으로 바꾸거나 사용 제외합니다.' },
	SAFETY_ASSURANCE: { reason: '안전 보장 표현은 자동 차단됩니다.', resolve: '공식 안전 안내 문구만 사용합니다.' },
	BODY_SYMPTOM_SENSITIVE: { reason: '신체 증상 관련 내용입니다.', resolve: '공식 가이드 또는 소유자 결정이 필요합니다.' },
	AD_LABELING_EXPRESSION: { reason: '광고·표시 기준에 걸리는 표현입니다.', resolve: '표현을 바꾸거나 사용 제외합니다.' },
	PRODUCT_UNRESOLVED: { reason: '어느 제품에 대한 말인지 확정되지 않았습니다.', resolve: '제품 정보가 확인된 뒤 다시 검토합니다.' },
	CONDITION_UNRESOLVED: { reason: '문맥에 조건이 있지만 어느 조건인지 연결되지 않았습니다.', resolve: '보류하고, 조건이 확인된 주장만 따로 승인합니다.' },
	OFFICIAL_CONFLICT_CANDIDATE: { reason: '공식 가이드 값과 다를 수 있습니다.', resolve: '공식 가이드와 비교해 조건 차이인지 확인합니다.' },
	TRACE_INCOMPLETE: { reason: '원본 묶음 추적이 불완전합니다.', resolve: '단위 전체가 아니라 개별 주장을 선택해 검토합니다.' },
};

/** Risk codes at OWNER_OR_OFFICIAL_REQUIRED level: approvable only on official / owner evidence. */
export const EVIDENCE_REQUIRED_REASONS: Record<string, string> = {
	EFFICACY: '효능 표현은 공식 근거가 있어야 안내할 수 있습니다.',
	BODY_SYMPTOM_SENSITIVE: '신체 증상 관련 내용입니다.',
	SAFETY_ASSURANCE: '안전 관련 표현입니다.',
	AD_LABELING_EXPRESSION: '광고·표시 기준에 걸릴 수 있는 표현입니다.',
};

export const RISK_QUEUES: { id: string; label: string; help: string }[] = [
	{ id: 'ADMIN_REVIEW', label: '관리자 검토', help: '확인 항목을 체크하면 승인할 수 있습니다' },
	{ id: 'NOT_DETECTED', label: '위험 미탐지', help: '근거만 확인하면 됩니다(안전 확정은 아님)' },
	{ id: 'OWNER_OR_OFFICIAL_REQUIRED', label: '근거 필요', help: '공식 가이드나 소유자 결정이 있어야 합니다' },
	{ id: 'HOLD_ONLY', label: '보류 전용', help: '조건·제품이 미확정이라 보류·제외만 가능합니다' },
	{ id: 'AUTO_BLOCK', label: '고위험 차단', help: '승인할 수 없는 표현이 포함되어 있습니다' },
];

export const RISK_LEVEL_LABELS: Record<string, string> = {
	AUTO_BLOCK: '고위험 자동 차단',
	HOLD_ONLY: '미확정 (보류·제외만 가능)',
	OWNER_OR_OFFICIAL_REQUIRED: '공식 근거 또는 소유자 결정 필요',
	ADMIN_REVIEW: '관리자 검토 필요',
	INFO: '참고',
	NOT_DETECTED: '탐지 안 됨 (안전 확정 아님)',
};

export const APPROVAL_STATE_LABELS: Record<string, string> = {
	UNDECIDED: '판정 전',
	APPROVED: '승인',
	APPROVED_WITH_LIMIT: '제한 승인',
	HOLD: '보류',
	EXCLUDED: '사용 제외',
	REVOKED: '승인 철회',
	REVIEW_REQUIRED: '재검토 필요',
	STALE_MEMBER: '재검토 필요 (주장 변경)',
	STALE_UNIT: '재검토 필요 (단위 변경)',
	STALE_EVIDENCE: '재검토 필요 (근거 변경)',
	STALE_POLICY: '재검토 필요 (정책 변경)',
};

export const ASPECT_LABELS: Record<string, string> = {
	RATIO: '배합 비율',
	DURATION: '방치 시간',
	INTERVAL: '사용 간격',
	AMOUNT: '사용량',
	NUMERIC: '수치',
	RESULT_COLOR: '결과 색상',
	PROCEDURE: '사용 절차',
	CAUTION: '주의 사항',
	INGREDIENT: '성분',
	STATEMENT: '일반 안내',
	STORAGE: '보관',
	EFFICACY: '효능 표현',
	CERTIFICATION: '인증·검사',
};

export const RELEASE_STATE_LABELS: Record<string, string> = { NOT_RELEASED: '릴리스 미반영' };
export const AI_USAGE_LABELS: Record<string, string> = { MEASUREMENT_UNAVAILABLE: '실제 사용 측정 불가' };

export type SimpleTriage = 'REUSE_EXISTING' | 'PRACTICE_REVIEW' | 'DETAILED_REVIEW';

export type ConfirmationCover = { kind: 'expert' | 'risk'; code?: string; item: string };
export type ConfirmationGroup = { id: string; item: string; merge: 'SINGLE' | 'IDENTICAL_ITEM' | 'COMBINED_SENTENCE'; covers: ConfirmationCover[] };

export type SimpleConfirmations = {
	expert_review: string[];
	risk_review: Record<string, string[]>;
	expression_choice: boolean;
	groups?: ConfirmationGroup[];
	/** Isolated preview only: items settled by the machine product check instead of a tick. */
	machine_confirmed?: string[];
};

export type BundlePreview = {
	claims_in_record: number;
	source_replies: number;
	distinct_source_count: number | null;
	products: string[];
	condition_key: string;
	condition_status: string | null;
	aspects: string[];
	claim_level_decided: number;
	claim_level_same: number;
	claim_level_held_or_excluded: number;
	claim_level_other: number;
	member_differences: string[];
};

export type SimpleReviewResult = {
	unit_key: string;
	risk_overall: string;
	bundle?: BundlePreview;
	triage: SimpleTriage;
	reasons: string[];
	suggested_hold_reason: string | null;
	locked_codes?: string[];
	check: { ok: boolean; code: string | null; detail: unknown; assumed_human_confirmations?: boolean } | null;
	payload: Record<string, any> | null;
	confirmations: SimpleConfirmations | null;
	expression: { modality: string; assertion_role: string; modality_detected: boolean; role_detected: boolean } | null;
};

export type SimpleReviewUnit = { simple: SimpleReviewResult; detail: ApprovalUnitDetail };

export type SimpleQueueItem = {
	unit_key: string;
	triage: SimpleTriage;
	reasons: string[];
	risk_overall: string;
	approval_state: string;
	member_count: number;
	products: string[];
	claim_type: string;
	aspects: string[];
	distinct_source_count: number | null;
	evidence_types: string[];
	preview?: SourceExcerpt | null;
};

export type SimpleQueue = { triage: SimpleTriage; state: string; total: number; offset: number; limit: number; items: SimpleQueueItem[]; store_configured: boolean; write_enabled: boolean; write_target?: WriteTarget };

export type SimpleSummary = {
	by_triage: Record<SimpleTriage, { undecided: number; decided: number }>;
	detailed_reasons: Record<string, number>;
	total: number;
	store_configured: boolean;
	write_enabled: boolean;
	write_target?: WriteTarget;
};

export const SIMPLE_TRIAGES: { id: SimpleTriage; label: string; help: string }[] = [
	{ id: 'REUSE_EXISTING', label: '기존 근거 연결', help: '공식 가이드·책임자 결정과 범위가 일치 — 연결만 확인' },
	{ id: 'PRACTICE_REVIEW', label: '실무 지식 검토', help: '회사 답글에서 반복된 상담 지식 — 승인·제한·보류·제외' },
	{ id: 'DETAILED_REVIEW', label: '상세 검토 필요', help: '충돌·고위험·조건 미확정 — 간편 승인 불가' },
];

export const SIMPLE_REASON_LABELS: Record<string, string> = {
	BUNDLE_UNTRACEABLE: '같은 내용 묶음의 원문 추적이 불완전해 개별 주장으로 검토해야 합니다.',
	CONDITION_UNRESOLVED: '문맥에 조건이 있지만 어느 조건인지 확정되지 않았습니다.',
	OWNER_DECISION_HOLD: '책임자 결정이 보류된 범위(D06·D07 등)에 걸립니다.',
	CONFLICT_CANDIDATE: '같은 주제에서 값이 다른 답글이 있어 공식 근거 없이 판단할 수 없습니다.',
	LOCKED_ASPECT: '승인할 수 없는 내용(제품 미확정·미승인 색상·고위험 표현)이 포함되어 있습니다.',
	COLOR_CONDITION_NEEDS_REVISION: '원문에 결과 색상 조건이 있어 문장을 고쳐야만 승인할 수 있습니다.',
	CHECK_FAILED: '서버 사전 검증에서 승인할 수 없는 사유가 확인되었습니다.',
	UNAPPROVED_DURATION_OR_COLOR: '방치 시간·결과 색상을 공식 근거나 책임자 결정 없이 실무 근거만으로 승인하게 됩니다.',
	BUNDLE_MEMBERS_DIFFER: '같은 내용 묶음 안의 답글끼리 조건·제품·결과·말하는 사람·원문 추적·위험이 서로 달라 한 번에 승인할 수 없습니다.',
	CLAIM_DECISION_DIFFERS: '이 묶음의 일부 주장에 보류·제외 또는 범위가 다른 개별 판정이 있어, 묶음 전체 승인과 맞지 않습니다.',
};

export const MEMBER_DIFFERENCE_LABELS: Record<string, string> = {
	CONDITION: '조건',
	PRODUCTS: '제품',
	RESULT: '결과 색상',
	ASSERTION_ROLE: '말하는 사람의 역할',
	TRACE: '원문 추적',
	MEMBER_RISK: '일부 답글의 위험 표현',
};

/** Shown sentence of a confirmation group whose one tick fills more than one stored field (each states every meaning). */
export const COMBINED_CONFIRMATION_LABELS: Record<string, string> = {
	evidence_basis: '실제 상담에서 쓰는 이 실무 근거가 있고, 그 근거가 이 내용을 뒷받침한다',
	conflict_safety: '공식 가이드·책임자 결정·안전 안내 어느 것과도 충돌하지 않는다',
};

export type BoardStatus = 'PENDING' | 'VERIFIED' | 'HOLD' | 'REVIEW_REQUIRED' | 'EXCLUDED';
export type HoldKind = 'ADMIN_HOLD' | 'NEEDS_JUDGEMENT' | 'BLOCKED' | 'SCOPE_UNRESOLVED' | 'NON_CLAIM';
export type BoardCard = { units: number; claims: number; source_replies: number };
export type ScopeBasis = 'PRODUCT_FAMILY_ONLY' | 'PRODUCT_UNIDENTIFIED' | 'CONDITION_UNRESOLVED';
export type NonClaimBasis = 'CUSTOMER_EXPERIENCE_ECHO' | 'GENERAL_STATEMENT';

export type BoardSummary = {
	cards: {
		PENDING: BoardCard;
		VERIFIED: BoardCard | null;
		HOLD: BoardCard & {
			by_kind: Record<HoldKind, number | null>;
			detail?: { SCOPE_UNRESOLVED: Record<ScopeBasis, number>; NON_CLAIM: Record<NonClaimBasis, number> };
		};
		REVIEW_REQUIRED: BoardCard | null;
		EXCLUDED: BoardCard | null;
	};
	decisions_known: boolean;
	total_units: number;
	total_claims: number;
	basis?: { source: 'RUNTIME_RULES'; registry_content_sha256: string | null; k2_records_digest_sha256: string; computed_at: string };
	store_configured: boolean;
	write_enabled: boolean;
	write_target?: WriteTarget;
	release_state: string;
	ai_usage: string;
};

/** Display class of a held unit (server rules; never an approval or exclusion). */
export type BoardClass = {
	class: 'RISK' | 'NON_CLAIM' | 'SCOPE' | 'JUDGEMENT';
	risk_codes?: string[];
	risk_uncorroborated?: boolean;
	non_claim_basis?: NonClaimBasis;
	scope_basis?: ScopeBasis[];
	non_claim_rejected?: string;
	listing_families: Record<string, number>;
	family_level_type: boolean;
	families_mixed: boolean;
};

export type BoardItem = SimpleQueueItem & {
	status: BoardStatus;
	hold_kind: HoldKind | null;
	source_replies: number;
	board_class?: BoardClass | null;
	quick?: QuickRow;
};

/** Isolated preview only: list-row facts and the unchanged save body for deciding a pending unit from the list. */
export type QuickRow = {
	aspects: string[];
	values: string[];
	condition_status: string | null;
	result_colors: string[];
	approvable: boolean;
	payload?: Record<string, unknown> & { decision: string };
	confirmations?: SimpleConfirmations;
	expression?: { modality: string; assertion_role: string } | null;
	bundle?: { claims_in_record: number; source_replies: number } | null;
	evidence_types?: string[];
	/** Machine results shown instead of ticks; never recorded as an admin confirmation. */
	machine?: { products: 'CONFIRMED' | 'NEEDS_PERSON'; official_values: MachineOfficialCheck['verdict']; conflict: 'NONE' | 'CANDIDATE' };
	/** Product, official value and conflict checks all passed (display class only; the server still verifies the save). */
	simple_ok?: boolean;
	reuse?: ReuseOffer;
};

export type BoardList = {
	status: BoardStatus;
	hold_kind: HoldKind | null;
	group?: string | null;
	total: number | null;
	offset: number;
	limit: number;
	items: BoardItem[];
	store_configured: boolean;
	write_enabled: boolean;
	write_target?: WriteTarget;
};

/** Read-only facts for the review card. Machine checks are shown beside the ticks and never replace one. */
export type MachineProductCheck = { verdict: 'CONFIRMED' | 'NEEDS_PERSON'; reasons: string[]; listing_ids: string[] };
export type MachineOfficialCheck = {
	verdict: 'EXACT_MATCH' | 'DIFFERS' | 'NOT_COMPARABLE' | 'NO_VALUE';
	entries: { source_id: string; entry_key: string; aspects: string[] }[];
	differing: { value: string; entries: Record<string, string[]> }[];
};
export type ConflictPeer = {
	unit_key: string;
	products: string[] | null;
	condition_status: string | null;
	values: string[] | null;
	result_colors: string[] | null;
	member_count: number;
	excerpt: SourceExcerpt | null;
};
export type ReviewView = {
	machine_checks: { products: MachineProductCheck; official_values: MachineOfficialCheck; replaces_admin_ticks: false };
	review_codes: string[];
	same_fact: {
		units: number;
		decisions_known: boolean;
		decided: { unit_key: string; decision: string; created_at: string | null; state: string | null; products: string[] | null }[];
		decided_total: number;
	};
	conflict_peers: { total: number; shown: ConflictPeer[] };
	reuse?: ReuseOffer | null;
};

export type ReuseClass = 'C1' | 'C2' | 'C3' | 'C4' | 'C5';
/** Isolated preview only: an earlier unit-level approval of the same fact offered as a one-click save body. */
export type ReuseOffer = {
	class: ReuseClass;
	peer: { approval_id: string; unit_key: string; decision: string; created_at: string | null } | null;
	offer: Record<string, unknown> | null;
	offer_blocked: string | null;
};
export type ReuseSummary = {
	classes: Record<ReuseClass, number>;
	one_click_candidates: number;
	total_units: number;
	decided_units: number;
	preview_only: true;
};

export const REUSE_CLASS_LABELS: Record<ReuseClass, string> = {
	C1: '같은 내용·같은 문장이 이미 승인됨',
	C2: '같은 내용이 다른 문장으로 이미 승인됨',
	C3: '같은 제품·주장 종류의 다른 값이 승인됨 (참고만)',
	C4: '같은 내용이 보류·제외·철회됨',
	C5: '비교할 기존 승인 없음',
};
export const REUSE_BLOCKED_LABELS: Record<string, string> = {
	ALREADY_DECIDED: '이미 판정된 지식',
	NEEDS_DETAILED_REVIEW: '서버 판정상 상세 검토 필요',
	EARLIER_APPROVAL_LIMITED: '기존 승인이 제한 승인이거나 범위가 좁음',
	EARLIER_TICKS_DO_NOT_COVER: '기존 승인에서 확인한 항목이 이 지식의 확인 항목을 모두 덮지 않음',
	EXPRESSION_NOT_DECIDED: '기존 승인의 표현 범위가 정해지지 않음',
	EXPRESSION_DIFFERS: '기존 승인과 표현 강도가 다름',
	EVIDENCE_DIFFERS: '기존 승인과 근거가 다름',
	EVIDENCE_MISSING: '근거 부족',
	CONFLICT_CANDIDATE: '값이 다른 답글이 있음',
	OWNER_DECISION_HOLD: '책임자 결정 보류 범위',
	PRODUCT_NOT_CONFIRMED: '제품이 자동으로 확정되지 않음',
};

export type BoardUnit = SimpleReviewUnit & {
	board?: { status: BoardStatus; hold_kind: HoldKind | null; decisions_known: boolean };
	review_view?: ReviewView;
};

/** Browsing group of held units (cause · product family · claim type). A list filter only; no group decision. */
export type BoardGroup = { group_key: string; cause: string; families: string[]; claim_type: string | null; units: number; claims: number };
export type BoardGroupList = { status: BoardStatus; hold_kind: HoldKind; total_groups: number; total_units: number; groups: BoardGroup[]; group_decision: false };

export const MACHINE_PRODUCT_REASON_LABELS: Record<string, string> = {
	SCOPE_FAMILY_ONLY: '판매 상품군만 확인됨',
	SCOPE_UNRESOLVED: '판매 상품을 확정하지 못함',
	SCOPE_NONE: '상품 페이지 정보 없음',
	PRODUCT_NOT_SPECIFIC: '특정 제품이 아님',
	MULTIPLE_LISTING_CANDIDATES: '상품 페이지 후보가 여러 개',
	MEMBERS_FROM_DIFFERENT_LISTINGS: '답글들이 서로 다른 상품 페이지에서 옴',
	TEXT_PRODUCTS_DIFFER_FROM_SCOPE: '문장 속 제품과 상품 페이지 제품이 다름',
	MEMBER_PRODUCT_DIFFERENCE: '답글마다 제품이 다름',
};
export const OFFICIAL_CHECK_LABELS: Record<MachineOfficialCheck['verdict'], string> = {
	EXACT_MATCH: '공식 가이드에 같은 값이 그대로 적혀 있음',
	DIFFERS: '공식 가이드 값과 다름',
	NOT_COMPARABLE: '공식 가이드에서 같은 조건의 값을 찾지 못함 (일치로 보지 않음)',
	NO_VALUE: '비교할 수치·값 없음',
};

/** A board list the admin can open: one server status, optionally narrowed to the given hold kinds. */
export type FlowListSpec = { status: BoardStatus; holdKinds: HoldKind[] | null; title: string; desc: string };

/**
 * Operating dashboard cards. Every number comes from the runtime board (stored admin records + the existing server
 * rules); a card without a runtime source shows 미집계. Admin approval and AI usage are shown apart from these cards.
 */
export type FlowCardId = 'NEEDS_REVIEW' | 'RISK_REVIEW' | 'SCOPE_UNRESOLVED' | 'VERIFIED';
export const FLOW_CARDS: { id: FlowCardId; label: string; help: string; list: FlowListSpec }[] = [
	{
		id: 'NEEDS_REVIEW',
		label: '검토 필요',
		help: '서버 규칙으로 해결되지 않은 충돌·책임자 판단과 관리자 보류',
		list: {
			status: 'HOLD',
			holdKinds: ['NEEDS_JUDGEMENT', 'ADMIN_HOLD'],
			title: '검토 필요 목록',
			desc: '값이 다른 답글, 책임자 결정 보류 범위처럼 서버 규칙만으로 정할 수 없는 지식과, 관리자가 보류한 지식입니다.',
		},
	},
	{
		id: 'RISK_REVIEW',
		label: '위험 검토',
		help: '중단 안내 축소·승인되지 않은 염색 결과처럼 고위험 규칙에 걸린 지식',
		list: {
			status: 'HOLD',
			holdKinds: ['BLOCKED'],
			title: '위험 검토 목록 (고위험 규칙 탐지)',
			desc: '고위험 규칙이 탐지한 후보입니다. 위험이 확정된 것은 아니며, 관리자가 내용을 보고 판단해야 합니다.',
		},
	},
	{
		id: 'SCOPE_UNRESOLVED',
		label: '적용 범위 미확정',
		help: '제품군만 확인됐거나 제품·조건이 정해지지 않은 지식',
		list: {
			status: 'HOLD',
			holdKinds: ['SCOPE_UNRESOLVED'],
			title: '적용 범위 미확정 목록',
			desc: '어느 제품(또는 어떤 조건)에 대한 내용인지 정해지지 않아 지금 승인할 수 없는 지식입니다. 고위험으로 판정된 것이 아닙니다.',
		},
	},
	{
		id: 'VERIFIED',
		label: '승인 완료',
		help: '저장된 관리자 승인 기록만 셉니다 (AI 사용 허용과 별개)',
		list: { status: 'VERIFIED', holdKinds: null, title: '승인 완료 목록', desc: '저장된 관리자 승인 기록이 있는 지식입니다. AI 사용 허용과는 별개입니다.' },
	},
];

export const REFERENCE_LISTS: Record<'PENDING' | 'NON_CLAIM' | 'REVIEW_REQUIRED' | 'EXCLUDED', FlowListSpec> = {
	PENDING: { status: 'PENDING', holdKinds: null, title: '자동 검증 통과 · 관리자 승인 대기', desc: '서버 자동 검증을 통과했지만 아직 관리자가 승인하지 않은 지식입니다. 승인된 것이 아닙니다.' },
	NON_CLAIM: {
		status: 'HOLD',
		holdKinds: ['NON_CLAIM'],
		title: '일반 표현 후보 — 인사·감사·고객 경험 공감 (읽기 전용 참고)',
		desc: '독립적인 제품 사실이 없는 인사말·공감 문장 후보입니다. 승인·제외로 기록된 것이 아니며 AI 사용 허용도 아닙니다.',
	},
	REVIEW_REQUIRED: { status: 'REVIEW_REQUIRED', holdKinds: null, title: '재검토 목록', desc: '관리자 결정 뒤 원문·근거·책임자 결정이 바뀌어 다시 판단해야 하는 지식입니다.' },
	EXCLUDED: { status: 'EXCLUDED', holdKinds: null, title: '사용 제외 목록', desc: '관리자가 사용 제외로 기록한 지식입니다.' },
};

export const SCOPE_BASIS_LABELS: Record<ScopeBasis, string> = {
	PRODUCT_FAMILY_ONLY: '제품군만 확인 (SKU 미확정)',
	PRODUCT_UNIDENTIFIED: '제품 확인 실패',
	CONDITION_UNRESOLVED: '조건 미확정',
};
export const NON_CLAIM_BASIS_LABELS: Record<NonClaimBasis, string> = {
	CUSTOMER_EXPERIENCE_ECHO: '고객 경험 공감',
	GENERAL_STATEMENT: '인사·감사 등 일반 문장',
};
export const PRODUCT_FAMILY_LABELS: Record<string, string> = {
	FAM_HENNA_POWDER: '헤나 염색제',
	FAM_HERB_HAIRPACK: '허브 헤어팩',
	FAM_SHAMPOO: '샴푸',
	FAM_JOJOBA_OIL: '호호바 오일',
	FAM_ESSENTIAL_OIL: '에센셜 오일',
	UNKNOWN: '제품군 미확인',
};
export const RISK_CODE_LABELS: Record<string, string> = {
	STOP_GUIDANCE_NARROWED: '사용 중단 안내 축소',
	UNAPPROVED_COLOR_RESULT: '승인되지 않은 염색 결과',
};

/** Offline Evidence-First analysis counts (read-only reference; never a status, approval or AI-usage input). */
export type AnalysisClass = { id: string; units: number; claims: number; unique_claims: number };
export type AnalysisSnapshot = {
	available: boolean;
	reason: 'SNAPSHOT_UNAVAILABLE' | 'SNAPSHOT_INVALID' | 'REGISTRY_CHANGED' | null;
	analysis?: string;
	analysis_label?: string;
	source_file?: string;
	source_file_sha256?: string;
	analysed_at?: string;
	evidence_checked?: string[];
	total_units?: number;
	runtime_connected: false;
	is_approval: false;
	classes?: AnalysisClass[];
};
export const ANALYSIS_CLASS_LABELS: Record<string, string> = {
	'1_OFFICIAL_EVIDENCE_LINKED': '공식 근거 일치',
	'2_PRACTICE_AUTO_CANDIDATE': '회사 실무 근거 검증 후보',
	'4_REAL_CONFLICT_OWNER': '실제 충돌·관리자 판단 후보',
	'5_HIGH_RISK_SCOPE_DECISION': '고위험 범위',
	'3_EVIDENCE_LACKING': '추가 근거 탐색 대상',
	'6_NOT_KNOWLEDGE': '지식 아님',
};
export const ANALYSIS_UNAVAILABLE_TEXT: Record<string, string> = {
	SNAPSHOT_UNAVAILABLE: '분석 스냅샷 파일이 없습니다.',
	SNAPSHOT_INVALID: '분석 스냅샷 형식이 맞지 않습니다.',
	REGISTRY_CHANGED: '분석 당시의 검증 대상 목록과 현재 목록이 달라 건수를 표시하지 않습니다.',
};

/**
 * NAS evidence display contract. Until the NAS Search service connection is approved, every field stays at its
 * pending value; a found location never counts as a verified original or a checked document body.
 */
export type NasEvidenceState = {
	location_candidate: 'NOT_CONNECTED' | 'CANDIDATE_FOUND';
	original_identity: 'UNVERIFIED' | 'VERIFIED';
	body_check: 'NOT_RUN' | 'CHECKED';
	live_connection: 'PENDING' | 'CONNECTED';
};
export const NAS_EVIDENCE_PENDING: NasEvidenceState = {
	location_candidate: 'NOT_CONNECTED',
	original_identity: 'UNVERIFIED',
	body_check: 'NOT_RUN',
	live_connection: 'PENDING',
};
export const NAS_EVIDENCE_ROWS: { key: keyof NasEvidenceState; name: string; text: Record<string, string> }[] = [
	{ key: 'location_candidate', name: '위치 후보', text: { NOT_CONNECTED: '확인 정보 없음 (검색 미연결)', CANDIDATE_FOUND: '위치 후보 확인' } },
	{ key: 'original_identity', name: '원본 동일성', text: { UNVERIFIED: '미검증', VERIFIED: '확인됨' } },
	{ key: 'body_check', name: '본문 검증', text: { NOT_RUN: '미실행', CHECKED: '본문 대조 완료' } },
	{ key: 'live_connection', name: 'NAS 실시간 연결', text: { PENDING: '연결 대기', CONNECTED: '연결됨' } },
];

export const HOLD_KIND_LABELS: Record<HoldKind, string> = {
	ADMIN_HOLD: '관리자 보류',
	NEEDS_JUDGEMENT: '판단 필요 (자동 분류)',
	BLOCKED: '위험 검토 (고위험 규칙 탐지)',
	SCOPE_UNRESOLVED: '적용 범위 미확정',
	NON_CLAIM: '일반 표현 후보',
};

/** What would let the admin approve a unit the server holds now (shown instead of an approve button). */
export const SIMPLE_REASON_RESOLUTION: Record<string, string> = {
	BUNDLE_UNTRACEABLE: '같은 내용의 답글을 하나씩 나눠 확인해야 합니다.',
	CONDITION_UNRESOLVED: '어떤 조건에서의 안내인지 확정해야 합니다.',
	OWNER_DECISION_HOLD: '책임자 결정이 먼저 등록되어야 합니다.',
	CONFLICT_CANDIDATE: '공식 사용설명서 또는 책임자 결정으로 어느 값이 맞는지 정해야 합니다.',
	LOCKED_ASPECT: '공식 근거나 책임자 결정 없이 승인할 수 없는 내용입니다. 문장을 고치거나 범위를 줄여야 합니다.',
	COLOR_CONDITION_NEEDS_REVISION: '결과 색상 조건을 뺀 문장으로 고쳐야 합니다.',
	CHECK_FAILED: '아래 서버 판정 사유를 해결해야 합니다.',
	UNAPPROVED_DURATION_OR_COLOR: '방치 시간·결과 색상을 뒷받침하는 공식 사용설명서 또는 책임자 결정이 필요합니다.',
	BUNDLE_MEMBERS_DIFFER: '조건·제품이 다른 답글을 나눠 확인해야 합니다.',
	CLAIM_DECISION_DIFFERS: '이미 개별 판정된 주장과 맞지 않아, 상세 검토에서 범위를 나눠야 합니다.',
};

/** Simple hold choices; each stores one existing hold reason code (unchanged contract). */
export const SIMPLE_HOLD_CHOICES: { id: string; label: string; code: string }[] = [
	{ id: 'evidence', label: '근거 부족', code: 'EVIDENCE_MISSING' },
	{ id: 'content', label: '내용 확인 필요', code: 'RISK_REVIEW_PENDING' },
	{ id: 'product', label: '제품 불명확', code: 'PRODUCT_UNRESOLVED' },
	{ id: 'condition', label: '조건 불명확', code: 'CONDITION_UNRESOLVED' },
	{ id: 'conflict', label: '기존 근거와 충돌', code: 'EVIDENCE_CONFLICTED' },
	{ id: 'owner', label: '책임자 판단 필요', code: 'OWNER_DECISION_REQUIRED' },
];

export type ReplyQuickPrecheck = {
	knowledge_id: string;
	route: 'QUICK' | 'STRICT';
	strict_reasons: string[];
	risk_codes: string[];
	claim_units: { unit_key: string; claim_type: string; products: string[]; aspects: string[]; claims: number }[];
	claims: number;
	fact_candidates: number | null;
	content_approval_is_not_fact_approval: boolean;
};

export const REPLY_STRICT_REASON_LABELS: Record<string, string> = {
	HIGH_RISK_CLAIM: '효능·안전 보장·신체 증상·광고 표시 표현이 있습니다.',
	BLOCKED_CLAIM: '자동 차단 대상 표현(사용 중단 안내 축소·미승인 색상 결과)이 있습니다.',
	OWNER_DECISION_HOLD: '책임자 결정이 보류된 범위(D06·D07 등)에 걸립니다.',
	OFFICIAL_CONFLICT_CANDIDATE: '공식 가이드 값과 다를 수 있는 내용이 있습니다.',
	REPLY_POLICY_VIOLATION: '답글 작성 정책 위반 표현(AI 서명 문구·구매 압박 등)이 있습니다.',
	REVALIDATION_REQUIRED: '이전 승인 뒤 추출 내용의 의미가 바뀌어 재검증이 필요합니다.',
	CLAIM_ANALYSIS_UNAVAILABLE: '주장 분석 자료를 불러오지 못해 안전을 위해 상세 검토로 보냅니다.',
};

export const REPLY_QUESTIONS: { key: 'reply_appropriate' | 'guidance_accurate' | 'currently_valid' | 'reference_worthy'; statement: string }[] = [
	{ key: 'reply_appropriate', statement: '이 리뷰에 적절하게 답했다' },
	{ key: 'guidance_accurate', statement: '전문 안내 내용이 정확하다' },
	{ key: 'currently_valid', statement: '현재 제품에도 유효한 정보다' },
	{ key: 'reference_worthy', statement: '새 답글 작성 시 참고할 가치가 있다' },
];

/** 지식 검토함 (Owner 2026-12-09): one lane per approval unit; identical sentences are shown as one row. */
export type InboxLane = 'CONFLICT' | 'CAUTION' | 'READY' | 'NOT_KNOWLEDGE' | 'DECIDED';
export type InboxSave = {
	available: boolean;
	reason: string | null;
	store_configured: boolean;
	single_store: string;
	/** Owner 2026-12-10: review / Q&A reply knowledge is excluded from approval (lists stay readable). */
	reply_knowledge_excluded?: boolean;
	exclusion_record?: string | null;
};
export type InboxSummary = {
	lanes: Record<InboxLane, number | null>;
	lane_sentences: Record<InboxLane, number>;
	total: number;
	decisions_known: boolean;
	save: InboxSave;
};
export type InboxRow = {
	unit_key: string;
	unit_keys: string[];
	lane: InboxLane;
	points: string[];
	statement: string | null;
	products: string[];
	member_count: number;
	source_replies: number;
	source_kinds: { review: number; qna: number };
	claim_type: string | null;
	values: string[];
	result_colors: string[];
	list_approvable?: boolean;
	approvable_unit_keys?: string[];
};
export type InboxApproveResult = {
	results: { unit_key: string; status: 'SAVED' | 'DUPLICATE' | 'NEEDS_DETAILED_REVIEW' | 'NOT_APPROVABLE' | 'NOT_FOUND' | 'REJECTED'; code?: string | null }[];
	counts: Record<string, number>;
};
export type InboxItems = { lane: InboxLane; total: number; total_units: number; offset: number; limit: number; items: InboxRow[]; save: InboxSave };
export type InboxGuideEntry = { entry_key: string; source_id: string | null; statement: string | null; original_text: string | null; products: string[] | null; reply_value?: string; guide_values?: string[] };
export type InboxDetail = {
	unit_key: string;
	lane: InboxLane;
	points: string[];
	originals: { kind: 'review' | 'qna'; excerpt: { status: string; text?: string; before?: string; after?: string } | null }[];
	member_count: number;
	products: string[];
	values: string[];
	result_colors: string[];
	guide_differs: InboxGuideEntry[];
	guide_related: InboxGuideEntry[];
	other_replies: unknown;
	caution_codes: string[];
	save: InboxSave;
	/** what the opened row's approve button does (Owner 2026-12-09 admin approval); older servers send none */
	admin_plan?: InboxAdminPlan;
};
export type InboxAdminPlan = {
	available: boolean;
	needs_statement?: boolean;
	code: string | null;
	approved_aspects: string[];
	held_aspects: string[];
};
export const INBOX_ADMIN_BLOCK_TEXT: Record<string, string> = {
	NOTHING_APPROVABLE: '모든 항목이 잠겨 있어 승인할 부분이 없습니다(제품 불명확·고위험 표현 등).',
	CONDITION_UNRESOLVED: '적용 조건(어떤 경우인지)이 원문에서 확정되지 않았습니다.',
	BUNDLE_UNTRACEABLE: '이 지식을 이루는 답글을 모두 추적하지 못했습니다.',
	BUNDLE_MEMBERS_DIFFER: '같은 묶음 안의 답글끼리 내용이 다릅니다.',
	CLAIM_DECISION_DIFFERS: '이 묶음의 일부 답글에 이미 다른 결정이 있습니다.',
	OWNER_DECISION_HOLD: '대표 결정이 보류된 정책 질문에 걸려 있습니다(예: 브라운 단독 결과색).',
	CLAIM_APPROVAL_HIGH_RISK_REQUIRES_OFFICIAL_OR_OWNER: '효능·안전 등 고위험 표현이라 공식 근거나 대표 결정이 필요합니다.',
	CLAIM_APPROVAL_OUTSIDE_POLICY_SCOPE: '연결된 대표 결정이 아직 등록되지 않았거나 그 범위 밖입니다.',
	CLAIM_APPROVAL_CONFLICTS_POLICY: '등록된 대표 결정의 예외에 해당합니다.',
	CLAIM_APPROVAL_CONFLICTS_OFFICIAL: '표준 사용법 앱의 값과 실제로 충돌합니다.',
	EXPERT_PRACTICE_AUTHOR_UNVERIFIED: '답글 작성 주체를 확인할 수 없어 실무 근거로 쓸 수 없습니다.',
};
// refHelp (2026-12-10): shown while review / Q&A reply knowledge is excluded from approval (reference only).
// Owner 2026-12-10 (after OPC-20261210-CONFLICTS): confirmed guide facts and decided conflict topics lead the page.
export type ConfirmedFact = {
	unit_key: string;
	fact_type: string;
	group: string;
	group_label: string;
	text: string;
	products: string[];
	official: boolean;
	source_kind: 'OFFICIAL_GUIDE' | 'OWNER_DECISION';
	record: string | null;
};
export type HeldFact = { unit_key: string; text: string | null; products: string[]; status: string; basis: string | null; group: string; group_label: string };
export type DecisionTopic = {
	claim_type: string;
	label: string;
	question: string | null;
	record: string | null;
	decision: string | null;
	units: number;
	sentences: number;
	source_replies: number;
	status: 'DECIDED' | 'NO_DECISION_NEEDED' | 'OPEN';
};
export type KnowledgeOverview = {
	facts: ConfirmedFact[];
	groups: { group: string; label: string; count: number }[];
	held: HeldFact[];
	topics: DecisionTopic[];
	guide_sha256: string;
	save: InboxSave;
};
export const INBOX_LANES: { id: InboxLane; label: string; help: string; refHelp: string }[] = [
	{ id: 'CONFLICT', label: '충돌 확인 필요', help: '답글·Q&A·표준 사용법 앱의 내용이 서로 다릅니다. 이 탭만 꼭 검토하면 됩니다.', refHelp: '답글·Q&A·표준 사용법 앱의 내용이 서로 다른 문장입니다.' },
	{ id: 'CAUTION', label: '주의 표현', help: '충돌은 없지만 효능·안전·광고 표현이 들어 있습니다. 문장을 읽고 승인합니다.', refHelp: '충돌은 없지만 효능·안전·광고 표현이 들어 있는 문장입니다.' },
	{ id: 'READY', label: '승인 대기', help: '충돌도 주의 표현도 없습니다. 목록에서 골라 한 번에 승인합니다.', refHelp: '충돌도 주의 표현도 없는 문장입니다.' },
	{ id: 'NOT_KNOWLEDGE', label: '지식 아님 (자동 제외)', help: '인사·감사·공감·동의 문장이라 검토에서 뺐습니다. 지운 것은 아니며 확인만 하면 됩니다.', refHelp: '인사·감사·공감·동의 문장이라 지식에서 뺐습니다. 지운 것은 아닙니다.' },
];
export const INBOX_POINT_LABELS: Record<string, string> = {
	OFFICIAL_VALUE_DIFFERS: '표준 사용법 앱과 값이 다름',
	OTHER_REPLIES_DIFFER: '다른 답글과 값이 다름',
	OTHER_REPLIES_MAY_DIFFER: '다른 답글과 비교 불가(참고)',
	SAME_GROUP_RESULT_DIFFERS: '같은 묶음 안에서 결과 색상이 다름',
	CHECK_CONFLICTING_VARIANT: '서로 다른 값이 함께 있음',
	GREETING_OR_AGREEMENT: '인사·감사·동의 문장',
	LINK_OR_FRAGMENT: '링크 조각·짧은 문장 조각',
	OFFICIAL_VALUE_MATCHES: '표준 사용법 앱과 일치',
	REPLIES_ONLY: '답글 근거만 있음',
	EFFICACY: '효능 표현',
	SAFETY_ASSURANCE: '안전 보장 표현',
	BODY_SYMPTOM_SENSITIVE: '신체 증상 관련',
	AD_LABELING_EXPRESSION: '광고·표시 기준 표현',
	UNAPPROVED_COLOR_RESULT: '승인되지 않은 염색 결과',
	STOP_GUIDANCE_NARROWED: '사용 중단 안내 축소',
};
export const INBOX_SAVE_REASON_TEXT = '승인 저장은 NAS에서만 됩니다';
// Owner 2026-12-10: "리뷰 답글과 Q&A 답글의 지식은 제외를 하고 진행하는 것이 현재는 맞는 것 같다".
export const REPLY_KNOWLEDGE_EXCLUDED = 'REPLY_KNOWLEDGE_EXCLUDED';
export const REPLY_EXCLUDED_TITLE = '리뷰·Q&A 답글에서 뽑은 지식은 승인 대상에서 제외했습니다 (2026-12-10 결정)';
export const REPLY_EXCLUDED_BODY =
	'답글은 고객 한 명에게 맞춘 대화라 일반 사실과 구분하기 어려워 승인하지 않습니다. 답글 생성은 공식 사용법 가이드와 사장님 결정 기록만 사실 근거로 쓰고, 과거 답글은 말투 참고로만 씁니다. 아래 목록은 지우지 않고 참고용으로 남겨 두었습니다.';
export const isReplyKnowledgeExcluded = (save?: InboxSave | null): boolean =>
	!!save && (save.reply_knowledge_excluded === true || save.reason === REPLY_KNOWLEDGE_EXCLUDED);
export const saveOffText = (save?: InboxSave | null): string => (isReplyKnowledgeExcluded(save) ? REPLY_EXCLUDED_TITLE : INBOX_SAVE_REASON_TEXT);

// 막힌 지식 (Owner 2026-12-10): blocked knowledge by group, approved with the admin's written reason.
export type BlockedGroup = {
	group: string;
	label: string;
	admin_reason_allowed: boolean;
	units: number;
	replies: number;
	approvable_units: number;
	approvable_replies: number;
};
export type BlockedSummary = { groups: BlockedGroup[]; total: number; reason_min: number; save: InboxSave };
export type BlockedRow = {
	unit_key: string;
	group: string;
	existing_code: string;
	judgement_ok: boolean;
	judgement_code: string | null;
	approved_aspects: string[];
	held_aspects: string[];
	needs_statement: boolean;
	products: string[];
	claim_type: string | null;
	aspects: string[];
	replies: number;
	statement: string | null;
	text: string | null;
};
export type BlockedItems = { group: string; label: string; total: number; offset: number; limit: number; items: BlockedRow[]; save: InboxSave };
export const BLOCKED_GROUP_HELP: Record<string, string> = {
	// 2026-12-10: dropped the trailing "원문을 읽고 맞는 내용이면 이유를 적어 승인합니다." (the approve step is shown by the screen itself)
	PRODUCT_UNRESOLVED: '여러 제품을 함께 말하거나 제품명이 없어 어느 제품 지식인지 자동으로 정할 수 없습니다.',
	CONDITION_UNRESOLVED: '답글 앞뒤 문맥의 조건(모발 상태·원하는 색 등)을 자동으로 붙이지 못했습니다. 조건 없이도 맞는 말인지 확인합니다.',
	BUNDLE_MEMBERS_DIFFER: '같은 문장으로 묶인 답글들의 조건·제품·역할이 조금씩 다릅니다. 함께 승인해도 되는지 확인합니다.',
	N0_RELATION_UNCONFIRMED: '자동 분해 결과와 관리자 분해 결과의 관계를 확인하지 못했습니다.',
	AUTHOR_UNVERIFIED: '답글 작성자(회사 답글 여부)를 확인하지 못해 실무 근거로 자동 인정하지 않았습니다.',
	OWNER_DECISION_SCOPE: '대표 결정이 아직 등록되지 않았거나 이 문장을 다 덮지 않습니다.',
	NO_OFFICIAL_COLOR_OR_TIME: '결과 색상·사용 시간을 공식 사용법이나 대표 결정이 직접 확인하지 않습니다.',
	OTHER_CHECK: '자동 확인에서 걸렸습니다. 원문을 보고 판단합니다.',
	SAFETY_ASPECTS_HELD: '효능·신체 증상 같은 고위험 항목은 보류하고, 나머지만 관리자 문장으로 승인합니다.',
	SAFETY_BLOCKED: '효능·안전 보장·신체 증상·인증 표현처럼 공식 근거나 대표 결정이 있어야 하는 내용입니다. 관리자 이유로는 승인하지 않습니다.',
	OFFICIAL_CONFLICT: '표준 사용법 앱의 값과 다릅니다. 가이드를 고치거나 제외합니다.',
	OWNER_DECISION_HOLD: '대표 결정이 보류 중인 내용(예: 브라운 단독 결과색)입니다.',
	TRACE_INCOMPLETE: '원문 답글을 끝까지 추적할 수 없어 승인 기록을 남길 수 없습니다.',
	APPROVAL_RECORD_CONFLICT: '이미 저장된 다른 승인 기록과 겹치거나 다릅니다.',
};
export const BLOCKED_REFUSAL_TEXT: Record<string, string> = {
	ADMIN_JUDGEMENT_REASON_REQUIRED: '승인 이유가 짧습니다',
	APPROVED_STATEMENT_REQUIRED: '보류 항목이 있어 승인 문장을 직접 써야 합니다',
	SAFETY_ONLY: '안전 차단 항목만 있어 승인할 수 없습니다',
	CLAIM_APPROVAL_CONFLICTS_OFFICIAL: '표준 사용법 앱과 값이 다릅니다',
	OWNER_DECISION_HOLD: '대표 결정 보류 중입니다',
	TRACE_INCOMPLETE: '원문 추적이 안 됩니다',
	CLAIM_APPROVAL_REVISION_OUT_OF_SCOPE: '승인 문장에 승인하지 않는 내용(색상·값·범위 표현)이 들어 있습니다',
};
