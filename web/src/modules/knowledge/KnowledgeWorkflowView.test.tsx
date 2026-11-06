import React from 'react';
import { describe, expect, it } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { AuthProvider } from '../auth/AuthProvider';
import type { AuthClient, AuthUser } from '../auth/authClient';
import { KnowledgeManagementView } from './KnowledgeManagementView';
import type { KnowledgeGet } from './knowledgeApi';

const B = '/reviews/reply-knowledge';
const S = `${B}/simple-review`;
type Store = { store_configured: boolean; write_enabled: boolean; write_target: { isolated: boolean; reason: string | null; environment: string; backend: string } };
const WRITE_ON: Store = { store_configured: true, write_enabled: true, write_target: { isolated: true, reason: null, environment: 'ISOLATED_TEST', backend: 'postgresql' } };
const WRITE_OFF: Store = { store_configured: true, write_enabled: false, write_target: { isolated: false, reason: 'ENVIRONMENT_NOT_ISOLATED', environment: 'UNSPECIFIED', backend: 'postgresql' } };
const NO_STORE: Store = { ...WRITE_OFF, store_configured: false };

const unit = (key: string) => ({
	unit_key: key,
	n0_group_id: 'sg:1',
	group_trace_complete: true,
	claim_type: 'MIXING_RATIO',
	products: ['P_HENNA_RED', 'P_HENNA_BROWN'],
	condition_key: 'NONE',
	values: ['RATIO=5:5'],
	detected_modality: 'OPTION',
	detected_assertion_role: 'COMPANY_GUIDANCE',
	aspects: ['RATIO'],
	policy_links: ['D12'],
	conflict_status: null,
	distinct_source_count: 3,
	member_count: 3,
	unit_sha256: 'u'.repeat(64),
	condition_status: 'NOT_STATED',
	author_identities: ['LIKELY_HUMAN'],
});
const members = [
	{ claim_ref: 'm1', knowledge_id: 'rrk:naver_review:1', condition: { status: 'NOT_STATED' }, source_excerpt: { status: 'OK', before: '고객님 ', text: '레드와 브라운은 5:5로 섞어 주세요.', after: '' } },
	{ claim_ref: 'm2', knowledge_id: 'rrk:naver_review:2', condition: { status: 'NOT_STATED' }, source_excerpt: { status: 'OK', text: '5:5 비율로 섞어 사용하세요.' } },
];
const detail = (key: string, store: Store, history: unknown[] | null = []) => ({
	unit: unit(key),
	risk: { overall: 'ADMIN_REVIEW', high_risk: false, categories: [] },
	evidence_candidates: [{ source_id: 'guide', entry_key: 'html:ratio:red_brown', kind: 'ratio', aspects: ['RATIO'], statement: '레드:브라운 5:5', usability: 'USABLE', conflict: null }],
	policy: [{ question_id: 'D12', status: 'REGISTERED', decision_id: 'pd1', decision_text: '레드 → 헹굼 → 브라운 순차 사용' }],
	group_unit_count: 0,
	members,
	member_risk: {},
	history,
	state: history === null ? null : { scopes: [], approval_state: 'UNDECIDED' },
	k2_records_digest_sha256: 'k'.repeat(64),
	release: { state: 'NOT_RELEASED', ai_usage: 'MEASUREMENT_UNAVAILABLE', reason: 'r' },
	...store,
});
const payload = (key: string, decision = 'APPROVED') => ({
	approval_unit_key: key,
	target_kind: 'APPROVAL_UNIT',
	claim_ref: null,
	decision,
	approved_aspects: ['RATIO'],
	held_aspects: [],
	excluded_aspects: [],
	products: ['P_HENNA_RED', 'P_HENNA_BROWN'],
	condition_key: 'NONE',
	supersedes_record_id: 'ROOT',
	seen: { unit_sha256: 'u'.repeat(64), k2_records_digest_sha256: 'k'.repeat(64) },
	expression_source: 'ORIGINAL',
	expression_scope: { modality: 'OPTION', assertion_role: 'COMPANY_GUIDANCE' },
	evidence: [{ type: 'OFFICIAL_K2', source_id: 'guide', entry_key: 'html:ratio:red_brown', aspects: ['RATIO'] }],
});
const BUNDLE = { claims_in_record: 3, source_replies: 3, distinct_source_count: 3, products: [], condition_key: 'NONE', condition_status: 'NOT_STATED', aspects: ['RATIO'], claim_level_decided: 0, claim_level_same: 0, claim_level_held_or_excluded: 0, claim_level_other: 0, member_differences: [] };
const REUSE = {
	unit_key: 'au1:reuse',
	risk_overall: 'ADMIN_REVIEW',
	bundle: BUNDLE,
	triage: 'REUSE_EXISTING',
	reasons: [],
	suggested_hold_reason: null,
	check: { ok: true, code: null, detail: null, assumed_human_confirmations: true },
	payload: payload('au1:reuse'),
	confirmations: { expert_review: [], risk_review: { CONDITION_NOT_STATED: ['source_context', 'products'] }, expression_choice: false },
	expression: { modality: 'OPTION', assertion_role: 'COMPANY_GUIDANCE', modality_detected: true, role_detected: true },
};
const BLOCKED = { ...REUSE, unit_key: 'au1:blocked', triage: 'DETAILED_REVIEW', reasons: ['LOCKED_ASPECT'], suggested_hold_reason: 'OWNER_DECISION_REQUIRED', check: null, payload: null, confirmations: null, expression: null };
const VERIFIED = { ...REUSE, unit_key: 'au1:verified' };
const JUDGE = { ...BLOCKED, unit_key: 'au1:judge', reasons: ['CONDITION_NOT_STATED'], suggested_hold_reason: 'NEEDS_JUDGEMENT' };
const SCOPE = { ...BLOCKED, unit_key: 'au1:scope' };
const ECHO = { ...BLOCKED, unit_key: 'au1:echo' };
const SIMPLE: Record<string, any> = { 'au1:reuse': REUSE, 'au1:blocked': BLOCKED, 'au1:verified': VERIFIED, 'au1:judge': JUDGE, 'au1:scope': SCOPE, 'au1:echo': ECHO };
const BOARD_STATUS: Record<string, { status: string; hold_kind: string | null }> = {
	'au1:reuse': { status: 'PENDING', hold_kind: null },
	'au1:blocked': { status: 'HOLD', hold_kind: 'BLOCKED' },
	'au1:verified': { status: 'VERIFIED', hold_kind: null },
	'au1:judge': { status: 'HOLD', hold_kind: 'NEEDS_JUDGEMENT' },
	'au1:scope': { status: 'HOLD', hold_kind: 'SCOPE_UNRESOLVED' },
	'au1:echo': { status: 'HOLD', hold_kind: 'NON_CLAIM' },
};
const families = (f: Record<string, number>, mixed = false) => ({ listing_families: f, family_level_type: false, families_mixed: mixed });
const BOARD_CLASS: Record<string, unknown> = {
	'au1:blocked': { class: 'RISK', risk_codes: ['STOP_GUIDANCE_NARROWED'], ...families({ FAM_HENNA_POWDER: 3 }) },
	'au1:judge': { class: 'JUDGEMENT', ...families({ FAM_HENNA_POWDER: 3 }) },
	'au1:scope': { class: 'SCOPE', scope_basis: ['PRODUCT_FAMILY_ONLY'], ...families({ FAM_HENNA_POWDER: 2, FAM_HERB_HAIRPACK: 1 }, true) },
	'au1:echo': { class: 'NON_CLAIM', non_claim_basis: 'CUSTOMER_EXPERIENCE_ECHO', ...families({ FAM_HENNA_POWDER: 3 }) },
};
const ANALYSIS_CLASSES = [
	['1_OFFICIAL_EVIDENCE_LINKED', 346, 791],
	['2_PRACTICE_AUTO_CANDIDATE', 1887, 4185],
	['4_REAL_CONFLICT_OWNER', 29, 457],
	['5_HIGH_RISK_SCOPE_DECISION', 847, 3737],
	['3_EVIDENCE_LACKING', 2732, 4317],
	['6_NOT_KNOWLEDGE', 102, 1928],
] as const;
const analysis = (available = true) => ({
	available,
	reason: available ? null : 'REGISTRY_CHANGED',
	analysis: 'EVIDENCE_FIRST_V2B_FINAL_CLASSES',
	analysis_label: 'Evidence-First V2B 최종 분류',
	source_file: 'v2b_final_class_ids.json',
	analysed_at: '2026-11-02T17:37:25+09:00',
	evidence_checked: ['E01', 'E02', 'E03', 'E04', 'E05', 'E06', 'E07', 'E08', 'E09', 'E10'],
	total_units: 5943,
	runtime_connected: false,
	is_approval: false,
	...(available ? { classes: ANALYSIS_CLASSES.map(([id, units, claims]) => ({ id, units, claims, unique_claims: 0 })) } : {}),
});

const card = (units: number) => ({ units, claims: units * 3, source_replies: units * 2 });
const board = (store: Store, verified = 1) => ({
	cards: {
		PENDING: card(1594),
		VERIFIED: store.store_configured ? card(verified) : null,
		HOLD: {
			...card(4349),
			by_kind: { ADMIN_HOLD: store.store_configured ? 0 : null, NEEDS_JUDGEMENT: 1734, BLOCKED: 179, SCOPE_UNRESOLVED: 2263, NON_CLAIM: 173 },
			detail: {
				SCOPE_UNRESOLVED: { PRODUCT_FAMILY_ONLY: 1843, PRODUCT_UNIDENTIFIED: 1, CONDITION_UNRESOLVED: 144 },
				NON_CLAIM: { CUSTOMER_EXPERIENCE_ECHO: 53, GENERAL_STATEMENT: 120 },
			},
		},
		REVIEW_REQUIRED: store.store_configured ? card(0) : null,
		EXCLUDED: store.store_configured ? card(0) : null,
	},
	decisions_known: store.store_configured,
	total_units: 5943,
	total_claims: 15415,
	basis: { source: 'RUNTIME_RULES', registry_content_sha256: 'r'.repeat(64), k2_records_digest_sha256: 'k'.repeat(64), computed_at: '2026-11-05T01:30:00+00:00' },
	release_state: 'NOT_RELEASED',
	ai_usage: 'MEASUREMENT_UNAVAILABLE',
	...store,
});
const row = (key: string, over: Record<string, unknown> = {}) => ({
	unit_key: key,
	triage: SIMPLE[key].triage,
	reasons: SIMPLE[key].reasons,
	risk_overall: 'ADMIN_REVIEW',
	approval_state: 'UNDECIDED',
	member_count: 3,
	source_replies: 3,
	products: ['P_HENNA_RED', 'P_HENNA_BROWN'],
	claim_type: 'MIXING_RATIO',
	aspects: ['RATIO'],
	distinct_source_count: 3,
	evidence_types: SIMPLE[key].payload ? ['OFFICIAL_K2'] : [],
	preview: members[0]!.source_excerpt,
	board_class: BOARD_CLASS[key] ?? null,
	...BOARD_STATUS[key],
	...over,
});
const LIST_KEYS: Record<string, string[]> = {
	PENDING: ['au1:reuse'],
	'HOLD:NEEDS_JUDGEMENT': ['au1:judge'],
	'HOLD:BLOCKED': ['au1:blocked'],
	'HOLD:ADMIN_HOLD': [],
	'HOLD:SCOPE_UNRESOLVED': ['au1:scope'],
	'HOLD:NON_CLAIM': ['au1:echo'],
	VERIFIED: ['au1:verified'],
	REVIEW_REQUIRED: [],
	EXCLUDED: [],
};

type SetupOptions = { verified?: number; analysisAvailable?: boolean; analysisMissing?: boolean; aiUsage?: unknown; wrap?: (ui: React.ReactElement) => React.ReactElement };

function setup(store: Store = WRITE_OFF, opts: SetupOptions = {}) {
	const calls: { url: string; body: any }[] = [];
	const gets: { url: string; params?: any }[] = [];
	const routes: Record<string, (params?: any) => unknown> = {
		[`${B}/permission`]: () => ({ authenticated: true, can_validate: true, role: 'ops_admin', required_role: 'ops_admin' }),
		[`${S}/board`]: () => board(store, opts.verified),
		[`${S}/analysis-snapshot`]: () => analysis(opts.analysisAvailable ?? true),
		[`${S}/board/items`]: (params) => {
			const known = store.store_configured || !['VERIFIED', 'REVIEW_REQUIRED', 'EXCLUDED'].includes(params?.status);
			const keys = LIST_KEYS[params?.hold_kind ? `${params.status}:${params.hold_kind}` : params?.status] || [];
			return { status: params?.status, hold_kind: params?.hold_kind ?? null, total: known ? keys.length : null, offset: 0, limit: 20, items: known ? keys.map((k) => row(k)) : [], ...store };
		},
	};
	for (const key of Object.keys(SIMPLE))
		routes[`${S}/units/${encodeURIComponent(key)}`] = () => ({
			simple: SIMPLE[key],
			detail: detail(key, store, store.store_configured ? (key === 'au1:verified' ? [{ approval_id: 'rca_0', decision: 'APPROVED', target_kind: 'APPROVAL_UNIT', created_at: '2026-11-01T00:00:00Z', derived: { state: 'APPROVED' } }] : []) : null),
			board: { ...BOARD_STATUS[key], decisions_known: store.store_configured },
		});
	if (opts.analysisMissing) delete routes[`${S}/analysis-snapshot`];
	if (opts.aiUsage !== undefined) routes[`${B}/ai-usage-status`] = () => opts.aiUsage;
	const get = (async (url: string, config?: Record<string, any>) => {
		gets.push({ url, params: config?.params });
		const route = routes[url];
		if (!route) throw Object.assign(new Error('404'), { response: { status: 404, data: { detail: 'not_found' } } });
		return { data: route(config?.params) };
	}) as KnowledgeGet;
	const post = (async (url: string, body: unknown) => {
		calls.push({ url, body });
		if (url.endsWith('/verify')) return { data: { ok: true, scope: { member_count: 3 } } };
		return { data: { ok: true, duplicate: false, claim_approval: { approval_id: 'rca_1', decision: (body as any).decision, member_claims: [1, 2, 3] }, release_state: 'NOT_RELEASED', ai_usage: 'MEASUREMENT_UNAVAILABLE' } };
	}) as any;
	const ui = <KnowledgeManagementView apiBaseUrl="" getOverride={get} postOverride={post} />;
	render(opts.wrap ? opts.wrap(ui) : ui);
	return { calls, gets };
}

async function openReview(key: string) {
	await screen.findAllByTestId('km-flow-row');
	const button = document.querySelector(`[data-unit-key="${key}"]`) as HTMLElement;
	expect(button.getAttribute('aria-label')).not.toContain('au1:');
	fireEvent.click(button);
	return await screen.findByTestId('km-flow-review');
}

async function openReference(name: 'km-flow-pending' | 'km-flow-non-claim') {
	const cell = await screen.findByTestId(name);
	fireEvent.click(within(cell).getByRole('button'));
}

function fakeAuthClient(initial: AuthUser | null) {
	let listener: ((u: AuthUser | null) => void) | null = null;
	let current = initial;
	const client: AuthClient = {
		getCurrentUser: () => current,
		onAuthStateChanged: (cb) => {
			listener = cb;
			cb(current);
			return () => {
				listener = null;
			};
		},
		signInWithEmailPassword: async () => current!,
		signOut: async () => undefined,
		getIdToken: async () => null,
	};
	return {
		client,
		switchTo: (u: AuthUser | null) => {
			current = u;
			listener?.(u);
		},
	};
}

// UI-1 spec (2026-11-03 decision D): the default board shows only runtime-confirmed counts; the offline analysis is a
// separate read-only panel; with saving off no decision control is rendered.
describe('KnowledgeWorkflowView (runtime board, read-only analysis panel)', () => {
	it('opens on the four runtime cards with the needs-review list and no technical menus', async () => {
		const { gets, calls } = setup();
		const boardEl = await screen.findByTestId('km-flow-board');
		for (const [id, text] of [
			['NEEDS_REVIEW', '1,734건'],
			['RISK_REVIEW', '179건'],
			['SCOPE_UNRESOLVED', '2,263건'],
			['VERIFIED', '1건'],
		]) {
			expect(within(boardEl).getByTestId(`km-flow-card-${id}`)).toHaveTextContent(text!);
		}
		expect(within(boardEl).getByTestId('km-flow-card-NEEDS_REVIEW')).toHaveAttribute('aria-pressed', 'true');
		expect(screen.getByTestId('km-flow-card-sub-NEEDS_REVIEW')).toHaveTextContent('판단 필요 1,734건 (자동 분류) · 관리자 보류 0건');
		expect(screen.getByTestId('km-flow-card-sub-RISK_REVIEW')).toHaveTextContent('위험 확정 아님');
		expect(screen.getByTestId('km-flow-card-sub-SCOPE_UNRESOLVED')).toHaveTextContent('제품군만 확인 (SKU 미확정) 1,843 · 제품 확인 실패 1 · 조건 미확정 144');
		expect(screen.getByTestId('km-flow-card-sub-VERIFIED')).toHaveTextContent('저장된 관리자 승인 기록 기준');
		// admin approval, the rule-approvable candidates and AI usage are three separate states
		expect(screen.getByTestId('km-flow-verified')).toHaveTextContent('1건 (저장된 승인 기록)');
		expect(screen.getByTestId('km-flow-ai-usage')).toHaveTextContent('릴리스 미반영 · 실제 사용 측정 불가');
		expect(screen.getByTestId('km-flow-pending')).toHaveTextContent('1,594건 — 서버 규칙상 승인 가능 · 관리자 결정 없음 · 관리자 대기열 아님');
		expect(screen.getByTestId('km-flow-non-claim')).toHaveTextContent('173건 — 고객 경험 공감 53 · 인사·감사 등 일반 문장 120');
		expect(screen.getByTestId('km-flow-basis')).toHaveTextContent('운영 분류 기준: 현재 서버 규칙으로 실시간 계산');
		expect(screen.getByTestId('km-flow-basis')).not.toHaveTextContent('계산 시각 -');
		expect(within(boardEl).getByTestId('km-flow-scope')).toHaveTextContent('회사 전체의 최종 승인 건수가 아닙니다');
		expect(await screen.findAllByTestId('km-flow-row')).toHaveLength(1);
		expect(screen.getByRole('heading', { name: '검토 필요 목록' })).toBeInTheDocument();
		expect(gets.find((g) => g.url === `${S}/board/items`)?.params).toMatchObject({ status: 'HOLD', hold_kind: 'NEEDS_JUDGEMENT' });
		for (const name of ['간편 검토', '주장별 승인', '답글 내용 검토', '제품별 적용성', '검토 및 승인', '상세 검토(기존 화면)']) {
			expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
		}
		expect(screen.getByTestId('km-advanced')).not.toHaveAttribute('open');
		const visible = screen.getByTestId('km-flow').textContent || '';
		expect(visible).not.toMatch(/K1|K2|K5|K6|N0|Gate|게이트|au1:/);
		await new Promise((r) => setTimeout(r, 20));
		expect(gets.map((g) => g.url)).not.toContain(`${B}/policy-questions`);
		expect(gets.some((g) => /nas/i.test(g.url))).toBe(false);
		expect(calls).toEqual([]);
	});

	it('shows unknown instead of zero when the approval store is not configured', async () => {
		setup(NO_STORE);
		const boardEl = await screen.findByTestId('km-flow-board');
		expect(within(boardEl).getByTestId('km-flow-card-VERIFIED')).toHaveTextContent('미집계');
		expect(within(boardEl).getByTestId('km-flow-card-VERIFIED')).not.toHaveTextContent('0건');
		expect(within(boardEl).getByTestId('km-flow-card-NEEDS_REVIEW')).toHaveTextContent('1,734건 + 미집계');
		expect(screen.getByTestId('km-flow-card-sub-NEEDS_REVIEW')).toHaveTextContent('관리자 보류 미집계');
		expect(screen.getByTestId('km-flow-verified')).toHaveTextContent('미집계 (관리자 결정 기록 저장소 미구성)');
		expect(screen.getByTestId('km-flow-pending')).toHaveTextContent('판정 기록 미확인');
		fireEvent.click(within(boardEl).getByTestId('km-flow-card-VERIFIED'));
		expect(await screen.findByTestId('km-flow-list-unknown')).toBeInTheDocument();
	});

	it('shows zero approvals as 0, not as unknown, when the store is configured and empty', async () => {
		setup(WRITE_OFF, { verified: 0 });
		const boardEl = await screen.findByTestId('km-flow-board');
		expect(within(boardEl).getByTestId('km-flow-card-VERIFIED')).toHaveTextContent('0건');
		expect(within(boardEl).getByTestId('km-flow-card-VERIFIED')).not.toHaveTextContent('미집계');
		expect(screen.getByTestId('km-flow-verified')).toHaveTextContent('0건 (저장된 승인 기록)');
	});

	it('shows the product scope list with product families and a mixed-family warning, apart from high risk', async () => {
		setup(WRITE_OFF);
		fireEvent.click(await screen.findByTestId('km-flow-card-SCOPE_UNRESOLVED'));
		expect(await screen.findByRole('heading', { name: '적용 범위 미확정 목록' })).toBeInTheDocument();
		const rows = await screen.findAllByTestId('km-flow-row');
		expect(rows).toHaveLength(1);
		expect(rows[0]).toHaveTextContent('판매 상품군 헤나 염색제 2건, 허브 헤어팩 1건');
		expect(rows[0]).toHaveTextContent('여러 제품군 섞임 — 제품군별로 따로 확인 필요');
		expect(rows[0]).toHaveTextContent('제품군만 확인 (SKU 미확정)');
		expect(rows[0]).toHaveTextContent('보류 · 적용 범위 미확정');
		expect(rows[0]).not.toHaveTextContent(/고위험/);
	});

	it('shows general expressions as a separate read-only reference list', async () => {
		setup(WRITE_ON);
		await openReference('km-flow-non-claim');
		expect(await screen.findByRole('heading', { name: '일반 표현 후보 — 인사·감사·고객 경험 공감 (읽기 전용 참고)' })).toBeInTheDocument();
		const rows = await screen.findAllByTestId('km-flow-row');
		expect(rows[0]).toHaveTextContent('고객 경험 공감');
		expect(rows[0]).toHaveTextContent('보류 · 일반 표현 후보');
	});

	it('shows the offline analysis as a separate reference panel that is never summed into the board', async () => {
		setup();
		const panel = await screen.findByTestId('km-analysis');
		const boardEl = screen.getByTestId('km-flow-board');
		expect(boardEl.contains(panel)).toBe(false);
		expect(within(panel).getByRole('heading', { name: '근거 분석 현황 (참고 · 운영 상태 아님)' })).toBeInTheDocument();
		expect(within(panel).getByTestId('km-analysis-meta')).toHaveTextContent('Evidence-First V2B 최종 분류');
		expect(within(panel).getByTestId('km-analysis-meta')).toHaveTextContent('검증 대상 5,943건 · 확인한 증빙 문서 10종 · 출처 v2b_final_class_ids.json');
		expect(panel).toHaveTextContent('관리자 승인이나 AI 사용 허용이 아닙니다');
		const rows = within(panel).getAllByTestId('km-analysis-row').map((r) => r.textContent);
		expect(rows).toEqual([
			'공식 근거 일치346건791개',
			'회사 실무 근거 검증 후보1,887건4,185개',
			'실제 충돌·관리자 판단 후보29건457개',
			'고위험 범위847건3,737개',
			'추가 근거 탐색 대상2,732건4,317개',
			'지식 아님102건1,928개',
		]);
		for (const n of ['346', '1,887', '2,732']) expect(boardEl.textContent).not.toContain(n);
	});

	it('withholds the analysis counts when the registry changed since the analysis', async () => {
		setup(WRITE_OFF, { analysisAvailable: false });
		const panel = await screen.findByTestId('km-analysis');
		expect(within(panel).getByTestId('km-analysis-unavailable')).toHaveTextContent('현재 목록이 달라 건수를 표시하지 않습니다');
		expect(within(panel).queryAllByTestId('km-analysis-row')).toHaveLength(0);
	});

	it('keeps the runtime board when the server has no analysis snapshot endpoint', async () => {
		setup(WRITE_OFF, { analysisMissing: true });
		expect(await screen.findByTestId('km-analysis-unavailable')).toHaveTextContent('운영 현황에는 영향이 없습니다');
		expect(screen.queryByTestId('km-analysis')).not.toBeInTheDocument();
		expect(await screen.findByTestId('km-flow-card-NEEDS_REVIEW')).toHaveTextContent('1,734건');
	});

	it('with saving off, the review is read-only: no decision buttons, no form and no request', async () => {
		const { calls } = setup(WRITE_OFF);
		expect(await screen.findByTestId('km-flow-save-state')).toHaveTextContent('읽기 전용 · 관리자 결정 저장 비활성');
		await openReference('km-flow-pending');
		const review = await openReview('au1:reuse');
		for (const step of [
			'1. 검증할 지식',
			'2. 적용 제품 및 조건',
			'3. 근거 요약',
			'4. 기존 승인 또는 충돌 여부',
			'5. 제조사·시험·인증 증빙',
			'6. 근거 평가',
			'7. 관리자 결정',
		]) {
			expect(within(review).getByRole('heading', { name: step })).toBeInTheDocument();
		}
		expect(within(review).getByTestId('km-flow-existing')).toHaveTextContent('기존 책임자 결정 연결: "레드 → 헹굼 → 브라운 순차 사용"');
		expect(within(review).getByTestId('km-flow-save-off')).toBeInTheDocument();
		for (const name of ['검증 완료', '보류', '상세 검토 열기']) expect(within(review).queryByRole('button', { name })).not.toBeInTheDocument();
		expect(within(review).queryByTestId('km-flow-submit')).not.toBeInTheDocument();
		expect(within(review).queryAllByRole('checkbox')).toHaveLength(0);
		const nas = within(review).getByTestId('km-flow-nas');
		for (const t of ['위치 후보', '확인 정보 없음 (검색 미연결)', '원본 동일성', '미검증', '본문 검증', '미실행', 'NAS 실시간 연결', '연결 대기']) {
			expect(nas).toHaveTextContent(t);
		}
		expect(within(review).getByTestId('km-flow-evidence-eval')).toHaveTextContent('운영 판정에 연결되지 않아');
		expect(review.textContent).not.toMatch(/검증 완료됨|승인 완료/);
		expect(calls).toEqual([]);
	});

	it('with saving on, sends the unchanged contract to verify then save and returns to the list', async () => {
		const { calls, gets } = setup(WRITE_ON);
		await openReference('km-flow-pending');
		const review = await openReview('au1:reuse');
		for (const box of within(review).getAllByRole('checkbox')) fireEvent.click(box);
		const before = gets.filter((g) => g.url === `${S}/board`).length;
		fireEvent.click(within(review).getByTestId('km-flow-submit'));
		expect(await screen.findByTestId('km-flow-flash')).toHaveTextContent('저장되었습니다 — 승인');
		expect(calls.map((c) => c.url)).toEqual([`${B}/claim-approvals/verify`, `${B}/claim-approvals`]);
		expect(calls[0]!.body).toEqual(calls[1]!.body);
		const body = calls[1]!.body;
		expect(body).toMatchObject({ approval_unit_key: 'au1:reuse', target_kind: 'APPROVAL_UNIT', decision: 'APPROVED', supersedes_record_id: 'ROOT' });
		expect(body.risk_review).toEqual({ CONDITION_NOT_STATED: { source_context: true, products: true } });
		expect(body.expert_review).toBeUndefined();
		expect(screen.queryByTestId('km-flow-review')).not.toBeInTheDocument();
		await waitFor(() => expect(gets.filter((g) => g.url === `${S}/board`).length).toBeGreaterThan(before));
	});

	it('keeps admin holds in the needs-review card as a separate toggle', async () => {
		setup(WRITE_ON);
		const kinds = await screen.findByRole('group', { name: '보류 종류' });
		expect(within(kinds).getByRole('button', { name: '판단 필요 (자동 분류)', pressed: true })).toBeInTheDocument();
		expect(within(kinds).getByRole('button', { name: '관리자 보류' })).toBeInTheDocument();
	});

	it('lists rule-detected risk apart from admin holds, offers no "verified" for them and holds with a simple reason', async () => {
		const { calls, gets } = setup(WRITE_ON);
		fireEvent.click(await screen.findByTestId('km-flow-card-RISK_REVIEW'));
		expect(await screen.findByRole('heading', { name: '위험 검토 목록 (고위험 규칙 탐지)' })).toBeInTheDocument();
		expect(screen.queryByRole('group', { name: '보류 종류' })).not.toBeInTheDocument();
		const rows = await screen.findAllByTestId('km-flow-row');
		expect(rows[0]).toHaveTextContent('고위험 규칙: 사용 중단 안내 축소');
		const review = await openReview('au1:blocked');
		expect(gets.filter((g) => g.url === `${S}/board/items`).at(-1)?.params).toMatchObject({ status: 'HOLD', hold_kind: 'BLOCKED' });
		expect(within(review).queryByRole('button', { name: '검증 완료' })).not.toBeInTheDocument();
		expect(within(review).getByTestId('km-flow-blocked')).toHaveTextContent('해결에 필요한 것:');
		fireEvent.click(within(review).getByRole('button', { name: '보류' }));
		expect(within(review).getByRole('radio', { name: '책임자 판단 필요' })).toBeChecked();
		fireEvent.click(within(review).getByRole('radio', { name: '근거 부족' }));
		fireEvent.click(within(review).getByTestId('km-flow-submit'));
		await screen.findByTestId('km-flow-flash');
		expect(calls[1]!.body).toMatchObject({ decision: 'HOLD', hold_reason: 'EVIDENCE_MISSING', held_aspects: ['RATIO'], approved_aspects: [] });
	});

	it('does not create a second approval for knowledge that is already verified', async () => {
		setup(WRITE_ON);
		fireEvent.click(await screen.findByTestId('km-flow-card-VERIFIED'));
		const review = await openReview('au1:verified');
		expect(within(review).getByTestId('km-flow-already-verified')).toBeInTheDocument();
		expect(within(review).queryByRole('button', { name: '검증 완료' })).not.toBeInTheDocument();
		expect(within(review).queryByRole('button', { name: '보류' })).not.toBeInTheDocument();
	});

	it('keeps every existing screen in the advanced area', async () => {
		setup();
		const adv = await screen.findByTestId('km-advanced');
		fireEvent.click(within(adv).getByText(/고급 관리/));
		for (const name of ['지식 현황', '지식 후보', '검토 및 승인', '충돌 및 예외', '릴리스 및 AI 활용']) {
			expect(await within(adv).findByRole('button', { name })).toBeInTheDocument();
		}
	});

	it('does not crash the advanced area when the AI usage response is empty', async () => {
		setup(WRITE_OFF, { aiUsage: {} });
		const adv = await screen.findByTestId('km-advanced');
		fireEvent.click(within(adv).getByText(/고급 관리/));
		fireEvent.click(await within(adv).findByRole('button', { name: '릴리스 및 AI 활용' }));
		expect(await within(adv).findByTestId('km-release-unavailable')).toHaveTextContent('AI 사용 현황 없음 · 측정 불가');
		fireEvent.click(within(adv).getByRole('button', { name: '지식 현황' }));
		expect(await within(adv).findByRole('button', { name: '릴리스 및 AI 활용' })).toBeInTheDocument();
	});

	it('refetches the board under the new identity when the signed-in user changes', async () => {
		const auth = fakeAuthClient({ uid: 'reviewer-a', email: null, displayName: null });
		const { gets } = setup(WRITE_OFF, { wrap: (ui) => <AuthProvider client={auth.client}>{ui}</AuthProvider> });
		await screen.findByTestId('km-flow-board');
		const before = gets.filter((g) => g.url === `${B}/permission`).length;
		act(() => auth.switchTo({ uid: 'reviewer-b', email: null, displayName: null }));
		await waitFor(() => expect(gets.filter((g) => g.url === `${B}/permission`).length).toBeGreaterThan(before));
		await waitFor(() => expect(gets.filter((g) => g.url === `${S}/board`).length).toBeGreaterThan(1));
	});
});

