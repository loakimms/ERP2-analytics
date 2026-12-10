import React from 'react';
import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { KnowledgeManagementView, type KnowledgeTabId } from './KnowledgeManagementView';
import { classifyKnowledgeError, evidenceBlock, productNames, sourceNumber, type AiUsageStatus, type KnowledgeGet, type PolicyCard } from './knowledgeApi';

describe('knowledge display helpers', () => {
	it('names the source of a claim by kind and number', () => {
		expect(sourceNumber('rrk:naver_review:4875000316')).toBe('답글 4875000316');
		expect(sourceNumber('customer:326016402')).toBe('고객 문의 326016402');
		expect(sourceNumber('product:630774969')).toBe('상품 문의 630774969');
	});

	it('shows product names instead of internal codes', () => {
		expect(productNames(['P_HENNA_BROWN', 'P_HENNA_RED'])).toBe('브라운 헤나, 레드 헤나');
		expect(productNames(['UNKNOWN'])).toBe('제품 미확인');
		expect(productNames([])).toBe('제품 미확인');
	});

	it('blocks official entries that are conflicted or not yet approved per product', () => {
		const base = { source_id: 's', entry_key: 'k', kind: 'ratio', aspects: ['RATIO'], statement: null };
		expect(evidenceBlock({ ...base, usability: 'USABLE', conflict: null })).toBeNull();
		expect(evidenceBlock({ ...base, usability: 'NOT_APPROVED', conflict: null })).toContain('승인 전');
		expect(evidenceBlock({ ...base, usability: 'EVIDENCE_CONFLICTED', conflict: { code: 'X' } })).toContain('충돌');
	});
});

const SUMMARY = {
	total: 1000,
	invalid: 100,
	valid: 900,
	authorship: {},
	tiers: {},
	content_validation_of_human_reference_tiers: { PENDING: 70, APPROVED: 53, HOLD: 3 },
	unknown_with_knowhow: 5,
	use_authority_scope_total: 39,
	unit_fact_scope_units: 44,
	unit_fact_status_counts: { PENDING: 43, VERIFIED: 1 },
	reply_reference_eligible: 49,
	validation_write_enabled: true,
};
const APPLICABILITY = { summary: { total: 68, queue_total: 61, by_priority: {}, by_entry_state: { APPROVED: 31, PENDING: 32 }, usable_entries: 34 } };
const card = (id: string, over: Partial<PolicyCard> = {}): PolicyCard => ({
	question_id: id,
	title: `질문 ${id}`,
	question: '질문',
	conflict_summary: `${id} 충돌 요약`,
	guide_conflict: true,
	products: ['HENNA'],
	linked_reply_count: 2,
	state: 'PENDING',
	history_count: 0,
	latest: null,
	...over,
});
const POLICY = {
	available: true,
	artifact_version: 'policy_questions_v1',
	pending_count: 3,
	counts: { PENDING: 3, CURRENT: 1 },
	cards: [
		card('D01'),
		card('D06', { registration_hold: { code: 'POLICY_SCOPE_UNRESOLVED', approved: '승인 범위', unresolved: '미해결 범위', not_approved: '미승인 범위' } }),
		card('D07'),
		card('D12', { state: 'CURRENT', latest: { decision: 'GUIDE_STANDARD', decision_text: '공식 가이드 기준', created_at: '2026-10-20T00:00:00Z' } }),
	],
};
const AI_USAGE: AiUsageStatus = {
	observed_at: '2026-10-29T12:00:00+09:00',
	review_reply_generation: {
		knowledge_gate: { mode: 'OFF', reason: 'FLAG_OFF', release_id: null },
		official_guide_units: 'AS_LOADED',
		applicability_and_policy_records_applied: false,
		past_reply_examples: {
			role: 'TONE_AND_RESPONSE_EXAMPLES',
			authorship: ['HUMAN_CONFIRMED', 'LIKELY_HUMAN'],
			max_examples: 3,
			content_approval_required: false,
			approved_reply_ranking_boost: true,
			excluded_content_validation: ['EXCLUDED', 'OUTDATED'],
		},
	},
	k6_runtime_connected: false,
	policy_store_configured: true,
	validation_write_enabled: true,
	policy_write_enabled: false,
};
const ITEM = {
	knowledge_id: 'rrk:naver_review:1',
	product_title: '헤나',
	product_group: 'HENNA',
	rating: 5,
	review_written_at: '2026-09-01',
	review_text: '고객 리뷰 본문',
	reply_text: '판매자 답글 본문',
	authorship: 'LIKELY_HUMAN',
	authorship_evidence: 'reply_style',
	policy_violations: [],
	tier: 'PROVISIONAL_HUMAN_REFERENCE',
	knowhow_items: [{ sentence: '안내', topics: ['TIME'], facts: [], requires_current_fact_verification: false, current_validity: 'UNVERIFIED_REQUIRES_CURRENT_FACT_CHECK' }],
	content_validation: 'APPROVED',
	current_use_authority: 'APPROVED_HISTORICAL_REFERENCE',
	validation_history: [],
};
const CLAIMS = {
	available: true,
	parents: [
		{
			parent_unit_key: 'ruf:1',
			claim_count: 1,
			verified_claim_count: 0,
			claims: [
				{
					claim_key: 'rcl:1',
					analysis_label: 'U001-C01',
					quote: '레드 2 : 브라운 8',
					analysis_class: 'CONFLICT',
					products: ['레드 헤나'],
					integrity: 'OK',
					suggested_evidence: [{ source_id: 'sujata_usage_guide_html', entry_key: 'html:ratio:x' }],
					factValidation: { status: 'PENDING' },
				},
			],
		},
	],
};
const SOURCES = { registry_version: 'v2', sources: [{ source_id: 'sujata_usage_guide_html', authority_class: 'OFFICIAL', entries: [{ entry_key: 'html:ratio:x', statement: '가이드 비율 문장', products: [] }] }] };

const card0 = { units: 0, claims: 0, source_replies: 0 };
const BOARD_FIXTURE = {
	cards: { PENDING: card0, VERIFIED: card0, HOLD: { ...card0, by_kind: { ADMIN_HOLD: 0, NEEDS_JUDGEMENT: 0, BLOCKED: 0 } }, REVIEW_REQUIRED: card0, EXCLUDED: card0 },
	decisions_known: true,
	total_units: 0,
	total_claims: 0,
	store_configured: true,
	write_enabled: false,
	release_state: 'NOT_RELEASED',
	ai_usage: 'MEASUREMENT_UNAVAILABLE',
};

const httpError = (status: number, detail?: unknown) => Object.assign(new Error(`Request failed with status code ${status}`), { response: { status, data: detail === undefined ? 'Internal Server Error' : { detail } } });

const INBOX_SAVE_OFF = { available: false, reason: 'WRITE_SWITCH_OFF', store_configured: false, single_store: 'NAS_OPERATIONAL' };
const OVERVIEW_FIXTURE = {
	facts: [
		{ unit_key: 'opc5:ratio:red3-brown7', fact_type: 'RATIO', group: 'ratio', group_label: '비율·배합', text: '붉은기가 살짝 있는 자연스러운 갈색 / 레드 30% + 브라운 70%', products: ['레드 헤나', '브라운 헤나'], official: true, source_kind: 'OWNER_DECISION', record: 'OPC-20261210-CONFLICTS' },
		{ unit_key: 'opc4:duration:herb-pack', fact_type: 'STANDARD_DURATION', group: 'duration', group_label: '사용 시간', text: '헤어팩은 40분~1시간', products: ['헤어팩'], official: true, source_kind: 'OWNER_DECISION', record: 'OPC-20261210-FACTS' },
	],
	groups: [{ group: 'ratio', label: '비율·배합', count: 1 }, { group: 'duration', label: '사용 시간', count: 1 }],
	held: [{ unit_key: 'opc3:storage:leftover-paste', text: '남은 반죽은 냉동 보관', products: ['레드 헤나'], status: 'HOLD_UNRESOLVED', basis: '대체됨', group: 'storage', group_label: '보관' }],
	topics: [
		{ claim_type: 'MIXING_RATIO', label: '레드·브라운 비율', question: 'Q1', record: 'OPC-20261210-CONFLICTS', decision: '레드 3 : 브라운 7 추가', units: 31, sentences: 31, source_replies: 129, status: 'DECIDED' },
		{ claim_type: 'EXCHANGE_RETURN', label: '교환·반품', question: null, record: null, decision: '결정 불필요', units: 4, sentences: 4, source_replies: 4, status: 'NO_DECISION_NEEDED' },
	],
	guide_sha256: 'a'.repeat(64),
	save: INBOX_SAVE_OFF,
};
const INBOX_SUMMARY_FIXTURE = { lanes: { CONFLICT: 0, CAUTION: 0, READY: 0, NOT_KNOWLEDGE: 0, DECIDED: null }, lane_sentences: { CONFLICT: 0, CAUTION: 0, READY: 0, NOT_KNOWLEDGE: 0, DECIDED: 0 }, total: 0, decisions_known: false, save: INBOX_SAVE_OFF };
function makeGet(overrides: Record<string, () => Promise<unknown>> = {}, seen: unknown[] = []): KnowledgeGet {
	const routes: Record<string, () => Promise<unknown>> = {
		'/reviews/reply-knowledge/permission': async () => ({ authenticated: true, can_validate: true, role: 'ops_admin', required_role: 'ops_admin' }),
		'/reviews/reply-knowledge/summary': async () => SUMMARY,
		'/reviews/reply-knowledge/source-applicability': async () => APPLICABILITY,
		'/reviews/reply-knowledge/policy-questions': async () => POLICY,
		'/reviews/reply-knowledge/ai-usage-status': async () => AI_USAGE,
		'/reviews/reply-knowledge/queue': async () => ({ total: 1, offset: 0, limit: 20, items: [ITEM], validation_write_enabled: true }),
		[`/reviews/reply-knowledge/items/${encodeURIComponent(ITEM.knowledge_id)}`]: async () => ITEM,
		[`/reviews/reply-knowledge/items/${encodeURIComponent(ITEM.knowledge_id)}/claims`]: async () => CLAIMS,
		'/reviews/reply-knowledge/official-sources': async () => SOURCES,
		'/reviews/reply-knowledge/simple-review/board': async () => BOARD_FIXTURE,
		'/reviews/reply-knowledge/simple-review/board/items': async () => ({ status: 'PENDING', hold_kind: null, total: 0, offset: 0, limit: 20, items: [], store_configured: true, write_enabled: false }),
		'/reviews/reply-knowledge/simple-review/inbox': async () => INBOX_SUMMARY_FIXTURE,
		'/reviews/reply-knowledge/simple-review/inbox/overview': async () => OVERVIEW_FIXTURE,
		'/reviews/reply-knowledge/simple-review/inbox/items': async () => ({ lane: 'CONFLICT', total: 0, total_units: 0, offset: 0, limit: 20, items: [], save: INBOX_SAVE_OFF }),
		...overrides,
	};
	return (async (url: string, config?: Record<string, any>) => {
		seen.push({ url, params: config?.params });
		const route = routes[url];
		if (!route) throw httpError(404, 'not_found');
		return { data: await route() };
	}) as KnowledgeGet;
}

const renderView = (get: KnowledgeGet, initialTab: KnowledgeTabId = 'status') =>
	render(<KnowledgeManagementView apiBaseUrl="" getOverride={get} initialTab={initialTab} initialReviewMode="claims" />);

describe('KnowledgeManagementView', () => {
	it('leads with the confirmed facts and decided topics, product filter and reply lists below (Owner 2026-12-10)', async () => {
		render(<KnowledgeManagementView apiBaseUrl="" getOverride={makeGet()} />);
		expect(await screen.findByTestId('km-confirmed')).toHaveTextContent('확정 지식 2');
		expect(screen.getByTestId('km-confirmed-fact-opc5:ratio:red3-brown7')).toHaveTextContent('대표 결정 OPC-20261210-CONFLICTS');
		expect(screen.getByTestId('km-confirmed-held')).toHaveTextContent('보류 중 (답글 AI가 쓰지 않음) 1');
		expect(screen.getByTestId('km-topic-MIXING_RATIO')).toHaveTextContent('결정됨');
		expect(screen.getByTestId('km-topic-EXCHANGE_RETURN')).toHaveTextContent('결정 불필요');
		expect(screen.getByTestId('km-topics')).toHaveTextContent('모든 주제가 정리됐습니다');
		fireEvent.click(screen.getByTestId('km-confirmed-product-헤어팩'));
		expect(screen.queryByTestId('km-confirmed-fact-opc5:ratio:red3-brown7')).toBeNull();
		expect(screen.getByTestId('km-confirmed-fact-opc4:duration:herb-pack')).toBeInTheDocument();
		expect(await screen.findByTestId('km-inbox')).toBeInTheDocument();
	});

	it('shows only an admin-only notice to a non-admin and loads no knowledge data', async () => {
		const seen: { url: string }[] = [];
		renderView(
			makeGet({ '/reviews/reply-knowledge/permission': async () => ({ authenticated: true, can_validate: false, role: 'marketing', required_role: 'ops_admin' }) }, seen),
		);
		expect(await screen.findByTestId('km-permission-denied')).toHaveTextContent('지식 관리자 전용 화면입니다');
		expect(screen.queryByRole('button', { name: '검토 및 승인' })).not.toBeInTheDocument();
		await new Promise((r) => setTimeout(r, 20));
		expect(seen.map((c) => c.url)).toEqual(['/reviews/reply-knowledge/permission']);
	});

	it('asks for login when the permission check is unauthenticated', async () => {
		const seen: { url: string }[] = [];
		renderView(makeGet({ '/reviews/reply-knowledge/permission': async () => Promise.reject(httpError(401, 'unauthorized')) }, seen));
		expect(await screen.findByText('로그인이 필요합니다')).toBeInTheDocument();
		expect(seen.map((c) => c.url)).toEqual(['/reviews/reply-knowledge/permission']);
	});

	it('shows five Korean sub screens with text+check selection', async () => {
		renderView(makeGet());
		for (const name of ['지식 현황', '지식 후보', '검토 및 승인', '충돌 및 예외', '릴리스 및 AI 활용']) {
			expect(await screen.findByRole('button', { name })).toBeInTheDocument();
		}
		const current = screen.getByRole('button', { name: '지식 현황' });
		expect(current).toHaveAttribute('aria-pressed', 'true');
		expect(within(current).getByText('선택됨')).toBeInTheDocument();
		expect(within(current).getByText('✓')).toBeInTheDocument();
		expect(screen.getByText('주장별 승인 저장은 격리 테스트 환경에서만 동작')).toBeInTheDocument();
	});

	it('keeps each stage separate with basis and never presents a total', async () => {
		renderView(makeGet());
		const stage4 = await screen.findByTestId('km-stage-4');
		await waitFor(() => expect(within(stage4).getByText('53개')).toBeInTheDocument());
		expect(within(stage4).getByText(/답글 전체에 대한 승인/)).toBeInTheDocument();
		for (const label of ['출처', '기준 시각', '집계 단위', '계산 조건']) expect(within(stage4).getByText(label)).toBeInTheDocument();
		expect(screen.getByTestId('km-stage-3-pending')).toHaveTextContent('집계 기능 준비 중');
		expect(screen.getByTestId('km-stage-6-pending')).toHaveTextContent('집계 기능 준비 중');
		expect(screen.queryByText(/합계|총 지식/)).not.toBeInTheDocument();
		const stage9 = screen.getByTestId('km-stage-9');
		await waitFor(() => expect(within(stage9).getByText('꺼짐 (활성 릴리스 없음)')).toBeInTheDocument());
		expect(within(screen.getByTestId('km-stage-10')).getByText('반영 안 함')).toBeInTheDocument();
	});

	it('distinguishes the missing policy store from zero decisions', async () => {
		renderView(makeGet({ '/reviews/reply-knowledge/policy-questions': async () => Promise.reject(httpError(503, 'POLICY_STORE_NOT_CONFIGURED')) }), 'conflicts');
		expect(await screen.findByTestId('km-error-NOT_CONFIGURED')).toHaveTextContent('정책 데이터 미구성');
		expect(screen.getByTestId('km-error-NOT_CONFIGURED')).toHaveTextContent('"결정 0건"이 아니라');
		expect(screen.queryByText(/결정 대기 0/)).not.toBeInTheDocument();
	});

	it('hides raw server errors and maps auth errors', async () => {
		const rawLeak = Object.assign(new Error('psycopg.errors.UndefinedTable relation does not exist'), { response: { status: 500, data: 'psycopg.errors.UndefinedTable' } });
		renderView(makeGet({ '/reviews/reply-knowledge/policy-questions': async () => Promise.reject(rawLeak) }), 'conflicts');
		expect(await screen.findByTestId('km-error-SERVER')).toHaveTextContent('서버 오류');
		expect(screen.queryByText(/UndefinedTable|psycopg/)).not.toBeInTheDocument();
		expect(classifyKnowledgeError(httpError(401, 'auth_required')).kind).toBe('UNAUTHENTICATED');
		expect(classifyKnowledgeError(httpError(403, 'forbidden')).kind).toBe('FORBIDDEN');
		expect(classifyKnowledgeError(httpError(503, 'POLICY_QUESTIONS_UNAVAILABLE')).kind).toBe('UNAVAILABLE');
		expect(classifyKnowledgeError(new Error('Network Error')).kind).toBe('NETWORK');
	});

	it('shows unknown AI usage as currently unavailable on an older server', async () => {
		renderView(makeGet({ '/reviews/reply-knowledge/ai-usage-status': async () => Promise.reject(httpError(404, 'Not Found')) }), 'release');
		expect(await screen.findByTestId('km-error-NOT_FOUND')).toHaveTextContent('현재 확인 불가');
	});

	it('pins D12/D06/D07 and does not mark a registered decision as AI-used while the gate is off', async () => {
		renderView(makeGet(), 'conflicts');
		for (const id of ['D12', 'D06', 'D07']) expect(await screen.findByTestId(`km-policy-${id}`)).toBeInTheDocument();
		expect(screen.queryByTestId('km-policy-D01')).not.toBeInTheDocument();
		expect(screen.getByTestId('km-policy-D12-ai')).toHaveTextContent('사용 안 함 (지식 게이트 꺼짐)');
		expect(within(screen.getByTestId('km-policy-D06')).getByText(/등록 보류/)).toBeInTheDocument();
	});

	it('reports K5 OFF, K6 not connected, unapproved tone examples and disabled release saving', async () => {
		renderView(makeGet(), 'release');
		const table = await screen.findByRole('table', { name: '리뷰 AI 지식 사용 상태' });
		expect(within(table).getByText('꺼짐')).toBeInTheDocument();
		expect(within(table).getByText('운영 연결 안 됨')).toBeInTheDocument();
		expect(within(table).getByText('답글 생성에 반영하지 않음')).toBeInTheDocument();
		expect(within(table).getByText('승인 전 답글도 사용될 수 있음')).toBeInTheDocument();
		expect(within(table).getByText(/원본 그대로 사용/)).toBeInTheDocument();
		expect(screen.getByRole('button', { name: '새 릴리스 만들기' })).toBeDisabled();
		expect(screen.getByRole('button', { name: '릴리스 활성화' })).toBeDisabled();
	});

	it('opens the existing reply content review from a candidate and saves through the existing validation API', async () => {
		const calls: { url: string; body: any }[] = [];
		const post = (async (url: string, body: unknown) => {
			calls.push({ url, body });
			return { data: {} };
		}) as any;
		render(<KnowledgeManagementView apiBaseUrl="" getOverride={makeGet()} postOverride={post} initialTab="candidates" />);
		fireEvent.click(await screen.findByRole('button', { name: /검토 열기/ }));
		expect(screen.getByRole('button', { name: '답글 내용 검토' })).toHaveAttribute('aria-pressed', 'true');
		expect(await screen.findByText('판매자 답글 본문')).toBeInTheDocument();
		expect(screen.getByText('과거 답글 (원문, 수정 불가)')).toBeInTheDocument();
		expect(screen.getByText(/주장별 승인과 다른 종류의 판정/)).toBeInTheDocument();
		expect(screen.queryByLabelText('knowledge-queue-list')).not.toBeInTheDocument();
		const approve = screen.getByRole('button', { name: '승인' });
		expect(approve).toBeDisabled();
		for (const radio of document.querySelectorAll<HTMLInputElement>('input[type="radio"][value="yes"]')) fireEvent.click(radio);
		fireEvent.change(screen.getByLabelText('knowledge-validation-note'), { target: { value: '공식 가이드와 대조함' } });
		expect(approve).not.toBeDisabled();
		fireEvent.click(approve);
		await waitFor(() => expect(calls.map((c) => c.url)).toEqual(['/reviews/reply-knowledge/validations']));
		expect(calls[0]!.body).toMatchObject({ knowledge_id: ITEM.knowledge_id, content_validation: 'APPROVED', reply_appropriate: 'yes' });
		fireEvent.click(screen.getByRole('button', { name: '지식 후보' }));
		expect(await screen.findByRole('button', { name: /검토 열기/ })).toHaveAttribute('aria-pressed', 'true');
	});

	it('filters candidates by review state and product group', async () => {
		const seen: { url: string; params?: any }[] = [];
		renderView(makeGet({}, seen), 'candidates');
		await screen.findByRole('button', { name: /검토 열기/ });
		fireEvent.change(screen.getByLabelText('답글 검토 상태'), { target: { value: 'PENDING' } });
		fireEvent.change(screen.getByLabelText('제품군'), { target: { value: 'HENNA' } });
		await waitFor(() =>
			expect(seen).toContainEqual({
				url: '/reviews/reply-knowledge/queue',
				params: { queue_filter: 'all_candidates', content_validation: 'PENDING', product_group: 'HENNA', limit: 20, offset: 0 },
			}),
		);
	});

	it('places product applicability, owner policy decisions and the retrieval test inside knowledge management', async () => {
		const seen: { url: string }[] = [];
		renderView(
			makeGet(
				{
					'/reviews/reply-knowledge/source-applicability': async () => ({ ...APPLICABILITY, entries: [], queue: [], items: [] }),
					'/reviews/reply-knowledge/policy-questions': async () => POLICY,
				},
				seen,
			),
			'review',
		);
		fireEvent.click(await screen.findByRole('button', { name: '제품별 적용성' }));
		expect(await screen.findByText('공식 사용가이드 현재 적용성 확인 (Gate B)')).toBeInTheDocument();
		fireEvent.click(screen.getByRole('button', { name: '충돌 및 예외' }));
		fireEvent.click(await screen.findByRole('button', { name: '책임자 정책 결정' }));
		expect(await screen.findByText('가이드 우선 정책 결정')).toBeInTheDocument();
		fireEvent.click(screen.getByRole('button', { name: '릴리스 및 AI 활용' }));
		expect(await screen.findByText('유사 과거 응대 검색 시험')).toBeInTheDocument();
		expect(seen.some((c) => c.url.startsWith('http'))).toBe(false);
	});
});

const UNIT = {
	unit_key: 'au1:test-unit',
	n0_group_id: 'sg:test',
	n0_group_kind: 'EXACT_TEXT',
	group_trace_complete: false,
	claim_type: 'MIX_RATIO',
	products: ['FAM_TEST'],
	guide_products: ['테스트 제품'],
	condition_key: 'UNKNOWN',
	values: ['RATIO:1:1'],
	detected_modality: 'UNSPECIFIED',
	detected_assertion_role: 'UNSPECIFIED',
	aspects: ['RATIO'],
	policy_links: ['D06'],
	registration_hold_links: ['D06'],
	conflict_status: null,
	distinct_source_count: 1,
	member_count: 2,
};
const CLAIM_SUMMARY = {
	registry_available: true,
	registry_counts: { units: 12, groups: 7, trace_incomplete_groups: 1 },
	store_configured: true,
	write_enabled: false,
	release_state: 'NOT_RELEASED',
	ai_usage: 'MEASUREMENT_UNAVAILABLE',
	k5_release_v1_includes_claim_approvals: false,
	claim_approval_counts: {},
	record_count: 0,
};
const UNIT_DETAIL = {
	unit: UNIT,
	risk: { overall: 'HOLD_ONLY', high_risk: false, not_detected_is_not_safe: false, categories: [{ code: 'PRODUCT_UNRESOLVED', level: 'HOLD_ONLY', aspects: ['RATIO'], signals: [], rule: 'r' }] },
	evidence_candidates: [{ source_id: 's', entry_key: 'html:test', kind: 'ratio', aspects: ['RATIO'], statement: '테스트 가이드 문장', usability: 'NOT_USABLE', conflict: { code: 'APPLICABILITY_CONFLICTED' } }],
	policy: [{ question_id: 'D06', status: 'REGISTRATION_HOLD' }],
	group_unit_count: 0,
	history: [],
	state: { scopes: [], approval_state: 'UNDECIDED' },
	store_configured: true,
	write_enabled: false,
	release: { state: 'NOT_RELEASED', ai_usage: 'MEASUREMENT_UNAVAILABLE', reason: 'r' },
};

function makeUnitGet(seen: unknown[] = []): KnowledgeGet {
	return makeGet({
		'/reviews/reply-knowledge/claim-approvals/summary': async () => CLAIM_SUMMARY,
		'/reviews/reply-knowledge/approval-units': async () => ({ registry: { version: 'v1', counts: null }, store_configured: true, total: 1, offset: 0, limit: 20, items: [{ ...UNIT, risk_overall: 'HOLD_ONLY', approval_state: 'UNDECIDED' }] }),
		[`/reviews/reply-knowledge/approval-units/${encodeURIComponent(UNIT.unit_key)}`]: async () => UNIT_DETAIL,
	}, seen);
}

describe('KnowledgeClaimApprovalView', () => {
	it('stays available next to the simple review, never claims AI use and keeps the release unreflected', async () => {
		renderView(makeUnitGet(), 'review');
		expect(await screen.findByRole('button', { name: '검토 및 승인' })).toHaveAttribute('aria-pressed', 'true');
		expect(screen.getByRole('button', { name: '주장별 승인' })).toHaveAttribute('aria-pressed', 'true');
		expect(screen.getByRole('button', { name: '답글 내용 검토' })).toHaveAttribute('aria-pressed', 'false');
		expect(screen.getByRole('button', { name: '제품별 적용성' })).toHaveAttribute('aria-pressed', 'false');
		const summary = await screen.findByTestId('km-claim-summary');
		expect(within(summary).getByText('AI 미사용 · 릴리스 미반영')).toBeInTheDocument();
		expect(summary).toHaveTextContent('릴리스 미반영');
		expect(summary).toHaveTextContent('실제 사용 측정 불가');
		expect(summary).toHaveTextContent('쓰기 스위치 꺼짐');
		expect(screen.queryByText(/AI 사용 중/)).not.toBeInTheDocument();
	});

	it('shows risk, trace and policy limits and keeps every decision disabled while the switch is off', async () => {
		renderView(makeUnitGet(), 'review');
		fireEvent.click(await screen.findByRole('button', { name: `단위 보기 ${UNIT.unit_key}` }));
		const detail = await screen.findByTestId('km-unit-detail');
		expect(within(detail).getByTestId('km-bulk-blocked')).toHaveTextContent('원본 묶음 추적이 불완전합니다');
		expect(detail).toHaveTextContent('소유자 결정 D06');
		expect(detail).toHaveTextContent('결정 보류 중 — 근거로 사용 불가');
		expect(within(detail).getAllByText('미확정 (보류·제외만 가능)').length).toBeGreaterThan(0);
		expect(within(detail).getByTestId('km-block-RATIO')).toHaveTextContent('해결 방법: 제품 정보가 확인된 뒤 다시 검토합니다');
		expect(within(detail).getByText(/제품 적용 충돌 — 근거로 사용 불가/)).toBeInTheDocument();
		expect(within(detail).getByRole('checkbox', { name: /공식 근거 테스트 가이드 문장/ })).toBeDisabled();
		expect(within(detail).getByTestId('km-unit-state')).toHaveTextContent('판정 전');
		expect(within(detail).getByRole('radio', { name: '승인' })).toBeDisabled();
		expect(within(detail).getByText(`단위 키: ${UNIT.unit_key}`)).not.toBeVisible();
		expect(within(detail).getByTestId('km-save-blocked')).toHaveTextContent('승인 쓰기 스위치 꺼짐');
		expect(within(detail).getByRole('button', { name: '저장' })).toBeDisabled();
		expect(screen.queryByText(/AI 사용 중/)).not.toBeInTheDocument();
	});

	it('passes the risk filter to the server', async () => {
		const seen: unknown[] = [];
		renderView(makeUnitGet(seen), 'review');
		fireEvent.click(await screen.findByRole('button', { name: /^고위험 차단/ }));
		await waitFor(() => expect(seen).toContainEqual({ url: '/reviews/reply-knowledge/approval-units', params: { offset: 0, limit: 20, risk: 'AUTO_BLOCK' } }));
	});
});

const ISO_UNIT = {
	...UNIT,
	unit_key: 'au1:iso',
	group_trace_complete: true,
	products: ['P_HENNA_RED'],
	guide_products: ['레드 헤나'],
	condition_key: 'NONE',
	detected_modality: 'OPTION',
	detected_assertion_role: 'COMPANY_GUIDANCE',
	aspects: ['RATIO', 'RESULT_COLOR'],
	policy_links: [],
	registration_hold_links: [],
	member_count: 1,
	unit_sha256: 'u'.repeat(64),
	condition_status: 'NOT_STATED',
	condition_restorations: [],
	product_scope: { status: 'RESOLVED', source: 'N0_LISTING_REGISTRY', listing_ids: [], listing_candidates: [] },
	author_identities: ['LIKELY_HUMAN'],
	admin_relation_flags: [],
};
const ISO_RISK = {
	overall: 'AUTO_BLOCK',
	high_risk: true,
	not_detected_is_not_safe: false,
	categories: [
		{ code: 'UNAPPROVED_COLOR_RESULT', level: 'AUTO_BLOCK', aspects: ['RESULT_COLOR'], signals: [], rule: 'r' },
		{ code: 'CONDITION_NOT_STATED', level: 'ADMIN_REVIEW', aspects: ['RATIO', 'RESULT_COLOR'], signals: [], rule: 'r' },
	],
};
const isoDetail = (over: Record<string, unknown> = {}) => ({
	...UNIT_DETAIL,
	unit: ISO_UNIT,
	risk: ISO_RISK,
	members: [
		{
			claim_ref: 'rrk:naver_review:9#c1',
			knowledge_id: 'rrk:naver_review:9',
			trace_complete: true,
			condition: { status: 'NOT_STATED' },
			assertion_role: 'COMPANY_GUIDANCE',
			author_identity: 'LIKELY_HUMAN',
			context_flags: [],
			scope_qualifiers: [],
			source_excerpt: { status: 'OK', before: '고객님 ', text: '레드와 브라운은 2:8로 섞어 주세요.', after: ' 감사합니다' },
		},
	],
	member_risk: {},
	review_checklists: { CONDITION_NOT_STATED: ['source_context', 'products', 'usage_step', 'condition_absent', 'evidence_basis', 'conflict_safety'] },
	evidence_candidates: [{ source_id: 'sujata_usage_guide_html', entry_key: 'html:ratio:x', kind: 'ratio', aspects: ['RATIO'], statement: '가이드 비율 문장', usability: 'USABLE', conflict: null }],
	policy: [],
	write_enabled: true,
	write_target: { isolated: true, reason: null, environment: 'ISOLATED_TEST', backend: 'postgresql' },
	k2_records_digest_sha256: 'k'.repeat(64),
	...over,
});
const VERIFY_OK = {
	ok: true,
	scope: { target_kind: 'APPROVAL_UNIT', claim_ref: null, products: ['P_HENNA_RED'], condition_key: 'NONE', decision: 'APPROVED_WITH_LIMIT', approved_aspects: ['RATIO'], held_aspects: ['RESULT_COLOR'], excluded_aspects: [], member_count: 1 },
};
const SAVED_RECORD = { approval_id: 'rca_1', decision: 'APPROVED_WITH_LIMIT', target_kind: 'APPROVAL_UNIT', target_claim_ref: null, products: ['P_HENNA_RED'], approved_aspects: ['RATIO'], held_aspects: ['RESULT_COLOR'], excluded_aspects: [], hold_reason: null, created_at: '2026-10-30T01:00:00Z', derived: { state: 'APPROVED_WITH_LIMIT' } };

type PostCall = { url: string; body: any };
function isoSetup({ detail = isoDetail(), verify = async () => VERIFY_OK as unknown, save }: { detail?: any; verify?: (body: any) => Promise<unknown>; save?: (body: any) => Promise<unknown> } = {}) {
	const calls: PostCall[] = [];
	let current = detail;
	const get = makeGet({
		'/reviews/reply-knowledge/claim-approvals/summary': async () => ({ ...CLAIM_SUMMARY, write_enabled: true, write_target: current.write_target }),
		'/reviews/reply-knowledge/approval-units': async () => ({ registry: { version: 'v1', counts: null }, store_configured: true, total: 1, offset: 0, limit: 20, items: [{ ...current.unit, risk_overall: current.risk.overall, approval_state: 'UNDECIDED' }] }),
		[`/reviews/reply-knowledge/approval-units/${encodeURIComponent(ISO_UNIT.unit_key)}`]: async () => current,
	});
	const post = (async (url: string, body: unknown) => {
		calls.push({ url, body });
		if (url.endsWith('/verify')) return { data: await verify(body) };
		const res = save
			? await save(body)
			: { ok: true, duplicate: false, claim_approval: SAVED_RECORD, release_state: 'NOT_RELEASED', ai_usage: 'MEASUREMENT_UNAVAILABLE' };
		current = { ...current, history: [SAVED_RECORD] };
		return { data: res };
	}) as any;
	render(<KnowledgeManagementView apiBaseUrl="" getOverride={get} postOverride={post} initialTab="review" initialReviewMode="claims" />);
	return calls;
}

function checkAll(form: HTMLElement, code: string) {
	for (const box of within(within(form).getByTestId(`km-checklist-${code}`)).getAllByRole('checkbox')) fireEvent.click(box);
}

async function openIsoUnit() {
	fireEvent.click(await screen.findByRole('button', { name: `단위 보기 ${ISO_UNIT.unit_key}` }));
	return await screen.findByTestId('km-decision-form');
}

function fillLimitedApproval(form: HTMLElement) {
	fireEvent.click(within(form).getByRole('radio', { name: '승인' }));
	expect(within(form).getByRole('checkbox', { name: /공식 근거 가이드 비율 문장/ })).toBeChecked();
	checkAll(form, 'CONDITION_NOT_STATED');
}

describe('KnowledgeClaimDecisionForm (isolated save flow)', () => {
	it('marks the isolated test environment and blocks saving outside it', async () => {
		isoSetup({ detail: isoDetail({ write_target: { isolated: false, reason: 'DATABASE_NOT_ISOLATED', environment: 'LOCAL', backend: 'postgresql' } }) });
		expect(await screen.findByTestId('km-write-target')).toHaveTextContent('운영 저장 차단');
		const form = await openIsoUnit();
		expect(within(form).getByTestId('km-save-blocked')).toHaveTextContent('격리 테스트 환경이 아닙니다');
		expect(within(form).getByRole('button', { name: '저장' })).toBeDisabled();
	});

	it('blocks approval while the condition is undetermined', async () => {
		isoSetup({ detail: isoDetail({ unit: { ...ISO_UNIT, condition_status: 'CONTEXT_AMBIGUOUS' }, members: [] }) });
		const form = await openIsoUnit();
		expect(within(form).getByTestId('km-approve-locked')).toHaveTextContent('조건 미확정 — 승인 불가');
		expect(within(form).getByRole('radio', { name: '승인' })).toBeDisabled();
		expect(within(form).getByRole('radio', { name: '보류' })).not.toBeDisabled();
		expect(within(form).getByRole('radio', { name: '보류' })).toBeChecked();
	});

	it('keeps unresolved high-risk aspects out of the approval and saves a partial approval after confirmation', async () => {
		const calls = isoSetup();
		const form = await openIsoUnit();
		expect(screen.getByTestId('km-write-target')).toHaveTextContent('격리 테스트 환경');
		expect(within(form).getByText('격리 테스트 환경 (postgresql) — 운영 DB 아님')).toBeInTheDocument();
		expect(within(form).getByTestId('km-source-quote')).toHaveTextContent('레드와 브라운은 2:8로 섞어 주세요.');
		expect(within(form).getByTestId('km-products')).toHaveTextContent('레드 헤나');
		expect(within(form).getByTestId('km-condition-status')).toHaveTextContent('조건 없음');
		fillLimitedApproval(form);
		const colorOption = within(within(form).getByLabelText('측면 결과 색상')).getByRole('option', { name: '승인' }) as HTMLOptionElement;
		expect(colorOption.disabled).toBe(true);
		expect(within(form).getByTestId('km-scope-preview')).toHaveTextContent('승인 배합 비율 · 보류 결과 색상 · 사용 제외 없음');
		expect(within(form).getByTestId('km-effective-decision')).toHaveTextContent('제한 승인');
		expect(within(form).getByTestId('km-revise-required')).toHaveTextContent('승인하지 않는 내용(결과 색상)');
		expect(within(form).getByRole('radio', { name: '원문 그대로 승인' })).toBeDisabled();
		fireEvent.change(within(form).getByLabelText('승인 문장'), { target: { value: '레드와 브라운은 2:8로 섞어 주세요.' } });
		fireEvent.change(within(form).getByLabelText('수정 이유'), { target: { value: '결과 색상 부분 제외' } });
		fireEvent.click(within(form).getByRole('button', { name: '검증' }));
		await within(form).findByTestId('km-verify-ok');
		fireEvent.click(within(form).getByRole('button', { name: '저장' }));
		const dialog = within(form).getByRole('dialog', { name: '저장 확인' });
		expect(dialog).toHaveTextContent('승인 범위: 배합 비율');
		expect(dialog).toHaveTextContent('승인하지 않는 범위: 보류 결과 색상');
		expect(dialog).toHaveTextContent('AI 사용 안 함');
		expect(calls.filter((c) => !c.url.endsWith('/verify'))).toHaveLength(0);
		fireEvent.click(within(dialog).getByRole('button', { name: '확인 후 저장' }));
		const saved = await screen.findByTestId('km-saved');
		expect(saved).toHaveTextContent('격리 테스트 DB에 저장되었습니다');
		expect(saved).toHaveTextContent('승인 결과는 AI 사용과 별개입니다');
		const create = calls.filter((c) => c.url === '/reviews/reply-knowledge/claim-approvals');
		expect(create).toHaveLength(1);
		expect(create[0]!.body).toMatchObject({
			decision: 'APPROVED_WITH_LIMIT',
			approved_aspects: ['RATIO'],
			held_aspects: ['RESULT_COLOR'],
			excluded_aspects: [],
			target_kind: 'APPROVAL_UNIT',
			supersedes_record_id: 'ROOT',
			expression_scope: { modality: 'OPTION', assertion_role: 'COMPANY_GUIDANCE' },
			expression_source: 'REVISED',
			approved_statement: '레드와 브라운은 2:8로 섞어 주세요.',
			revision_reason: '결과 색상 부분 제외',
			evidence: [{ type: 'OFFICIAL_K2', source_id: 'sujata_usage_guide_html', entry_key: 'html:ratio:x', aspects: ['RATIO'] }],
			risk_review: { CONDITION_NOT_STATED: { source_context: true, products: true, usage_step: true, condition_absent: true, evidence_basis: true, conflict_safety: true } },
			seen: { unit_sha256: ISO_UNIT.unit_sha256, k2_records_digest_sha256: 'k'.repeat(64) },
		});
		expect(create[0]!.body.request_id).toBe(calls[0]!.body.request_id);
		expect(await screen.findByTestId('km-history')).toHaveTextContent('제한 승인');
		expect(screen.queryByText(/AI 사용 중/)).not.toBeInTheDocument();
	});

	it.each([
		['CLAIM_APPROVAL_CONFLICTS_POLICY', '등록된 정책 결정(K1)과 충돌합니다'],
		['POLICY_STORE_NOT_CONFIGURED', '정책 결정 저장소가 구성되지 않아'],
		['APPROVAL_UNIT_CHANGED', '지문 불일치'],
		['CLAIM_APPROVAL_STALE_VIEW', '새로고침 후 다시 확인하세요'],
		['CLAIM_APPROVAL_HOLD_ONLY', '미확정 범위(조건·제품)'],
	])('shows %s from verification and keeps save disabled', async (code, text) => {
		const calls = isoSetup({ verify: async () => ({ ok: false, code }) });
		const form = await openIsoUnit();
		fillLimitedApproval(form);
		fireEvent.click(within(form).getByRole('button', { name: '검증' }));
		expect(await within(form).findByTestId('km-verify-error')).toHaveTextContent(text);
		expect(within(form).getByRole('button', { name: '저장' })).toBeDisabled();
		expect(calls.filter((c) => !c.url.endsWith('/verify'))).toHaveLength(0);
	});

	it('shows a duplicate fact refusal from the save', async () => {
		isoSetup({ save: async () => Promise.reject(httpError(409, { code: 'CLAIM_APPROVAL_DUPLICATE_FACT', detail: {} })) });
		const form = await openIsoUnit();
		fillLimitedApproval(form);
		fireEvent.click(within(form).getByRole('button', { name: '검증' }));
		await within(form).findByTestId('km-verify-ok');
		fireEvent.click(within(form).getByRole('button', { name: '저장' }));
		fireEvent.click(within(form).getByRole('button', { name: '확인 후 저장' }));
		expect(await screen.findByTestId('km-save-error')).toHaveTextContent('같은 사실이 다른 승인 단위에서 이미 승인되어 있습니다');
	});

	it('reports an idempotent replay as already stored', async () => {
		isoSetup({ save: async () => ({ ok: true, duplicate: true, claim_approval: SAVED_RECORD, release_state: 'NOT_RELEASED', ai_usage: 'MEASUREMENT_UNAVAILABLE' }) });
		const form = await openIsoUnit();
		fillLimitedApproval(form);
		fireEvent.click(within(form).getByRole('button', { name: '검증' }));
		await within(form).findByTestId('km-verify-ok');
		fireEvent.click(within(form).getByRole('button', { name: '저장' }));
		fireEvent.click(within(form).getByRole('button', { name: '확인 후 저장' }));
		expect(await screen.findByTestId('km-saved')).toHaveTextContent('이미 저장된 요청입니다 (중복 저장 없음)');
	});

	it('targets a single claim with its canonical claim ref and leaves the other claims of the unit undecided', async () => {
		const calls = isoSetup();
		const form = await openIsoUnit();
		fireEvent.change(within(form).getByLabelText('판정 대상'), { target: { value: 'rrk:naver_review:9#c1' } });
		fireEvent.click(within(form).getByRole('radio', { name: '보류' }));
		fireEvent.click(within(form).getByRole('button', { name: '검증' }));
		await waitFor(() => expect(calls).toHaveLength(1));
		expect(calls[0]!.body).toMatchObject({ target_kind: 'CLAIM', claim_ref: 'rrk:naver_review:9#c1', decision: 'HOLD', held_aspects: ['RATIO', 'RESULT_COLOR'], approved_aspects: [], note: '' });
		expect(calls[0]!.body.hold_reason).toBe('RISK_REVIEW_PENDING');
	});

	it('requires a narrowing revision when the original carries a color-result condition', async () => {
		const m = { ...isoDetail().members[0], scope_qualifiers: ['RESULT_COLOR_CONDITION'] };
		const calls = isoSetup({ detail: isoDetail({ members: [m], unit: { ...ISO_UNIT, scope_qualifiers: ['RESULT_COLOR_CONDITION'] } }) });
		const form = await openIsoUnit();
		fireEvent.click(within(form).getByRole('radio', { name: '승인' }));
		expect(within(form).getByTestId('km-revise-required')).toBeInTheDocument();
		expect(within(form).getByRole('radio', { name: '원문 그대로 승인' })).toBeDisabled();
		checkAll(form, 'CONDITION_NOT_STATED');
		fireEvent.change(within(form).getByLabelText('승인 문장'), { target: { value: '레드 헤나와 브라운 헤나는 2:8로 섞습니다' } });
		fireEvent.change(within(form).getByLabelText('수정 이유'), { target: { value: '색상 조건 제외' } });
		fireEvent.click(within(form).getByRole('button', { name: '검증' }));
		await waitFor(() => expect(calls).toHaveLength(1));
		expect(calls[0]!.body).toMatchObject({ decision: 'APPROVED_WITH_LIMIT', expression_source: 'REVISED', approved_statement: '레드 헤나와 브라운 헤나는 2:8로 섞습니다', revision_reason: '색상 조건 제외' });
	});

	it('sends the exclusion reason and shows an unchecked checklist refusal in Korean', async () => {
		const calls = isoSetup({ verify: async (body) => (body.decision === 'EXCLUDED' ? VERIFY_OK : { ok: false, code: 'RISK_REVIEW_INCOMPLETE' }) });
		const form = await openIsoUnit();
		fireEvent.click(within(form).getByRole('radio', { name: '승인' }));
		fireEvent.click(within(form).getByRole('button', { name: '검증' }));
		expect(await within(form).findByTestId('km-verify-error')).toHaveTextContent('확인 항목을 모두 체크해야 승인할 수 있습니다');
		expect(calls[0]!.body.risk_review.CONDITION_NOT_STATED.condition_absent).toBe(false);
		fireEvent.click(within(form).getByRole('radio', { name: '사용 제외' }));
		fireEvent.change(within(form).getByLabelText('제외 사유'), { target: { value: 'CUSTOMER_EXPERIENCE_ONLY' } });
		fireEvent.click(within(form).getByRole('button', { name: '검증' }));
		await within(form).findByTestId('km-verify-ok');
		expect(calls[1]!.body).toMatchObject({ decision: 'EXCLUDED', exclusion_reason: 'CUSTOMER_EXPERIENCE_ONLY', excluded_aspects: ['RATIO', 'RESULT_COLOR'] });
		expect(calls[1]!.body).not.toHaveProperty('expression_source');
	});

	it('shows the checked evidence, scope, expression and decider role in the history', async () => {
		const rec = {
			...SAVED_RECORD,
			reviewer_role: 'ops_admin',
			evidence_types: ['OFFICIAL_K2'],
			risk_review: { CONDITION_NOT_STATED: ['a', 'b'] },
			approved_expression: { source: 'ORIGINAL', original_refs: [], revised_statement: null, revision_reason: null, condition_limit: null, excluded_qualifiers: [] },
		};
		isoSetup({ detail: isoDetail({ history: [rec] }) });
		const form = await openIsoUnit();
		const history = within(form).getByTestId('km-history');
		expect(history).toHaveTextContent('결정자 운영 관리자');
		expect(history).toHaveTextContent('승인 범위 배합 비율 · 보류 결과 색상');
		expect(history).toHaveTextContent('확인한 근거 공식 가이드');
		expect(history).toHaveTextContent('표현: 원문 그대로');
		expect(history).not.toHaveTextContent(/uid|@/);
	});
});
