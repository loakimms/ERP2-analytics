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

const REVIEW_VIEW = {
	machine_checks: {
		products: { verdict: 'CONFIRMED', reasons: [], listing_ids: ['L1'] },
		official_values: { verdict: 'EXACT_MATCH', entries: [{ source_id: 'guide', entry_key: 'html:ratio:red_brown', aspects: ['RATIO'] }], differing: [] },
		replaces_admin_ticks: false,
	},
	review_codes: ['CONDITION_NOT_STATED'],
	same_fact: { units: 0, decisions_known: true, decided: [], decided_total: 0 },
	conflict_peers: { total: 0, shown: [] },
};
const CONFLICT_VIEW = {
	...REVIEW_VIEW,
	machine_checks: {
		...REVIEW_VIEW.machine_checks,
		products: { verdict: 'NEEDS_PERSON', reasons: ['MEMBERS_FROM_DIFFERENT_LISTINGS'], listing_ids: ['L1', 'L2'] },
		official_values: { verdict: 'NOT_COMPARABLE', entries: [], differing: [] },
	},
	same_fact: { units: 2, decisions_known: true, decided: [{ unit_key: 'au1:other', decision: 'APPROVED', created_at: '2026-11-01T00:00:00Z', state: 'APPROVED', products: [] }], decided_total: 1 },
	conflict_peers: {
		total: 4,
		shown: [{ unit_key: 'au1:peer', products: ['P_HENNA_RED'], condition_status: 'NOT_STATED', values: ['RATIO=3:7'], result_colors: null, member_count: 2, excerpt: { status: 'OK', text: '레드와 브라운은 3:7로 섞어 주세요.' } }],
	},
};
const GROUPS: Record<string, { group_key: string; cause: string; families: string[]; claim_type: string | null; units: number; claims: number }[]> = {
	NEEDS_JUDGEMENT: [
		{ group_key: 'bg1:aaaa', cause: 'CONDITION_NOT_STATED', families: ['FAM_HENNA_POWDER'], claim_type: 'MIXING_RATIO', units: 7, claims: 20 },
		{ group_key: 'bg1:bbbb', cause: 'CONDITION_NOT_STATED', families: [], claim_type: 'DURATION', units: 3, claims: 5 },
	],
	SCOPE_UNRESOLVED: [{ group_key: 'bg1:cccc', cause: 'PRODUCT_FAMILY_ONLY', families: ['FAM_HENNA_POWDER', 'FAM_HERB_HAIRPACK'], claim_type: 'MIXING_RATIO', units: 1, claims: 3 }],
	BLOCKED: [{ group_key: 'bg1:dddd', cause: 'STOP_GUIDANCE_NARROWED', families: ['FAM_HENNA_POWDER'], claim_type: 'MIXING_RATIO', units: 1, claims: 3 }],
	NON_CLAIM: [{ group_key: 'bg1:eeee', cause: 'CUSTOMER_EXPERIENCE_ECHO', families: ['FAM_HENNA_POWDER'], claim_type: 'MIXING_RATIO', units: 1, claims: 3 }],
};

type SetupOptions = {
	verified?: number;
	analysisAvailable?: boolean;
	analysisMissing?: boolean;
	aiUsage?: unknown;
	reviewView?: Record<string, unknown>;
	noReviewView?: boolean;
	unitOver?: Record<string, Record<string, unknown>>;
	simpleOver?: Record<string, Record<string, unknown>>;
	reuseSummary?: unknown;
	rowOver?: Record<string, unknown>;
	wrap?: (ui: React.ReactElement) => React.ReactElement;
};

function setup(store: Store = WRITE_OFF, opts: SetupOptions = {}) {
	const calls: { url: string; body: any }[] = [];
	const gets: { url: string; params?: any }[] = [];
	const groupCalls: any[] = [];
	const routes: Record<string, (params?: any) => unknown> = {
		[`${B}/permission`]: () => ({ authenticated: true, can_validate: true, role: 'ops_admin', required_role: 'ops_admin' }),
		[`${S}/board`]: () => board(store, opts.verified),
		[`${S}/analysis-snapshot`]: () => analysis(opts.analysisAvailable ?? true),
		[`${S}/board/items`]: (params) => {
			const known = store.store_configured || !['VERIFIED', 'REVIEW_REQUIRED', 'EXCLUDED'].includes(params?.status);
			const all = LIST_KEYS[params?.hold_kind ? `${params.status}:${params.hold_kind}` : params?.status] || [];
			const keys = params?.group === 'bg1:bbbb' ? [] : all;
			return { status: params?.status, hold_kind: params?.hold_kind ?? null, group: params?.group ?? null, total: known ? keys.length : null, offset: 0, limit: 20, items: known ? keys.map((k) => row(k, params?.status === 'PENDING' ? (opts.rowOver ?? {}) : {})) : [], ...store };
		},
	};
	routes[`${S}/board/groups`] = (params) => {
		groupCalls.push(params);
		const g = GROUPS[params?.hold_kind];
		if (!g) throw Object.assign(new Error('400'), { response: { status: 400, data: { detail: 'invalid_board_filter' } } });
		return { status: 'HOLD', hold_kind: params.hold_kind, total_groups: g.length, total_units: g.reduce((n, x) => n + x.units, 0), groups: g, group_decision: false, ...store };
	};
	for (const key of Object.keys(SIMPLE))
		routes[`${S}/units/${encodeURIComponent(key)}`] = () => ({
			simple: { ...SIMPLE[key], ...(opts.simpleOver?.[key] ?? {}) },
			detail: { ...detail(key, store, store.store_configured ? (key === 'au1:verified' ? [{ approval_id: 'rca_0', decision: 'APPROVED', target_kind: 'APPROVAL_UNIT', created_at: '2026-11-01T00:00:00Z', derived: { state: 'APPROVED' } }] : []) : null), ...(opts.unitOver?.[key] ?? {}) },
			board: { ...BOARD_STATUS[key], decisions_known: store.store_configured },
			...(opts.noReviewView ? {} : { review_view: opts.reviewView?.[key] ?? REVIEW_VIEW }),
		});
	if (opts.analysisMissing) delete routes[`${S}/analysis-snapshot`];
	if (opts.reuseSummary !== undefined) routes[`${S}/reuse-summary`] = () => opts.reuseSummary;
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
	const ui = <KnowledgeManagementView apiBaseUrl="" getOverride={get} postOverride={post} initialLegacyOpen />;
	render(opts.wrap ? opts.wrap(ui) : ui);
	return { calls, gets, groupCalls };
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
			'1. 핵심 주장',
			'2. 제품·조건',
			'3. 기존 승인 비교',
			'4. 근거',
			'5. 충돌 원문',
			'6. 사람이 판단해야 하는 이유',
			'7. 승인 영향 범위와 결정',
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

	// Block 6 (2026-11-22): the review card adds read-only comparison facts; ticks and the saved contract are unchanged.
	it('shows the machine checks only as reference next to the unchanged ticks', async () => {
		const { calls } = setup(WRITE_ON);
		await openReference('km-flow-pending');
		const review = await openReview('au1:reuse');
		expect(within(review).getByTestId('km-flow-machine-product')).toHaveTextContent('참고 · 체크를 대신하지 않음');
		expect(within(review).getByTestId('km-flow-machine-product')).toHaveTextContent('모두 일치');
		expect(within(review).getByTestId('km-flow-official')).toHaveTextContent('공식 가이드에 같은 값이 그대로 적혀 있음');
		expect(within(review).getByTestId('km-flow-same-fact')).toHaveTextContent('같은 내용을 말하는 다른 지식: 없음');
		expect(within(review).getByTestId('km-flow-why')).toHaveTextContent('조건이 적혀 있지 않은 주장');
		expect(within(review).getByTestId('km-flow-why')).toHaveTextContent('정책·효능·안전·광고 표현은 책임자가 최종 판단');
		expect(within(review).getByTestId('km-flow-impact')).toHaveTextContent('이 판정에 들어가는 주장 3개');
		expect(within(review).getByTestId('km-flow-conflict')).toHaveTextContent('충돌은 확인되지 않았습니다');
		expect(within(review).getByTestId('km-flow-others')).toHaveTextContent('같은 내용의 다른 답글 1건');
		const boxes = within(review).getAllByRole('checkbox');
		expect(boxes).toHaveLength(2);
		fireEvent.click(within(review).getByTestId('km-flow-submit'));
		expect(calls).toEqual([]);
		for (const box of boxes) fireEvent.click(box);
		fireEvent.click(within(review).getByTestId('km-flow-submit'));
		await screen.findByTestId('km-flow-flash');
		expect(calls[1]!.body.risk_review).toEqual({ CONDITION_NOT_STATED: { source_context: true, products: true } });
		expect(calls[1]!.body).not.toHaveProperty('machine_checks');
		expect(within(review).queryByTestId('km-flow-reuse')).not.toBeInTheDocument();
		expect(screen.queryByTestId('km-reuse-summary')).not.toBeInTheDocument();
	});

	// Isolated preview (Owner A안): the server settles products by the machine check and offers same-fact reuse.
	it('drops the products tick only when the server settled it by the machine check', async () => {
		const settled = { expert_review: [], risk_review: { CONDITION_NOT_STATED: ['source_context'] }, expression_choice: false, machine_confirmed: ['products'] };
		const { calls } = setup(WRITE_ON, { simpleOver: { 'au1:reuse': { confirmations: settled } } });
		await openReference('km-flow-pending');
		const review = await openReview('au1:reuse');
		expect(within(review).getByTestId('km-flow-machine-product-settled')).toHaveTextContent('자동 대조 완료 — 체크 생략');
		expect(within(review).queryByTestId('km-flow-machine-product')).not.toBeInTheDocument();
		const boxes = within(review).getAllByRole('checkbox');
		expect(boxes).toHaveLength(1);
		fireEvent.click(boxes[0]!);
		fireEvent.click(within(review).getByTestId('km-flow-submit'));
		await screen.findByTestId('km-flow-flash');
		expect(calls[1]!.body.risk_review).toEqual({ CONDITION_NOT_STATED: { source_context: true } });
	});

	it('saves a same-fact reuse offer with one click through verify then save', async () => {
		const offer = { ...payload('au1:reuse'), request_id: 'server_rid', risk_review: { CONDITION_NOT_STATED: { source_context: true, products: true } }, note: 'PREVIEW_REUSE_FROM:rca_9' };
		const reuse = { class: 'C2', peer: { approval_id: 'rca_9', unit_key: 'au1:other', decision: 'APPROVED', created_at: '2026-11-01T00:00:00Z' }, offer, offer_blocked: null };
		const summary = { classes: { C1: 1, C2: 2, C3: 3, C4: 4, C5: 5 }, one_click_candidates: 2, total_units: 15, decided_units: 1, preview_only: true };
		const { calls } = setup(WRITE_ON, { reviewView: { 'au1:reuse': { ...REVIEW_VIEW, reuse } }, reuseSummary: summary });
		expect(await screen.findByTestId('km-reuse-summary')).toHaveTextContent('한 번 클릭 후보 2건');
		await openReference('km-flow-pending');
		const review = await openReview('au1:reuse');
		expect(within(review).getByTestId('km-flow-reuse')).toHaveTextContent('같은 내용이 다른 문장으로 이미 승인됨');
		fireEvent.click(within(review).getByTestId('km-flow-reuse-submit'));
		await screen.findByTestId('km-flow-flash');
		expect(calls.map((c) => c.url)).toEqual([`${B}/claim-approvals/verify`, `${B}/claim-approvals`]);
		expect(calls[0]!.body).toEqual(calls[1]!.body);
		expect(calls[1]!.body).toMatchObject({ approval_unit_key: 'au1:reuse', note: 'PREVIEW_REUSE_FROM:rca_9', risk_review: offer.risk_review });
		expect(calls[1]!.body.request_id).not.toBe('server_rid');
	});

	it('approves a pending unit from its list row with the admin ticks, without opening the review', async () => {
		const quick = {
			aspects: ['RATIO'], values: ['RATIO=5:5'], condition_status: 'NOT_STATED', result_colors: [], approvable: true,
			payload: payload('au1:reuse'), confirmations: REUSE.confirmations, expression: null, bundle: { claims_in_record: 3, source_replies: 3 },
			reuse: { class: 'C5', peer: null, offer: null, offer_blocked: null },
			evidence_types: ['OFFICIAL_K2'], machine: { products: 'CONFIRMED', official_values: 'EXACT_MATCH', conflict: 'NONE' }, simple_ok: true,
		};
		const summary = { classes: { C1: 0, C2: 0, C3: 0, C4: 0, C5: 15 }, one_click_candidates: 0, total_units: 15, decided_units: 0, preview_only: true };
		const { calls } = setup(WRITE_ON, { reuseSummary: summary, rowOver: { quick } });
		expect(await screen.findByTestId('km-quick-note')).toBeInTheDocument();
		const row = (await screen.findAllByTestId('km-flow-row'))[0]!;
		expect(screen.getByRole('heading', { name: '자동 검증 통과 · 관리자 승인 대기' })).toBeInTheDocument();
		expect(within(row).getByTestId('km-quick-facts')).toHaveTextContent('조건');
		expect(within(row).getByTestId('km-quick-facts')).toHaveTextContent('간편 승인 가능');
		expect(within(row).getByTestId('km-quick-machine')).toHaveTextContent('기계 검증 결과 (체크 없음): 제품 일치');
		expect(within(row).queryByRole('checkbox', { name: '모두 확인' })).not.toBeInTheDocument();
		const approve = within(row).getByTestId('km-quick-approve');
		const boxes = within(row).getAllByRole('checkbox');
		expect(boxes).toHaveLength(2);
		fireEvent.click(boxes[0]!);
		expect(approve).toBeDisabled();
		fireEvent.click(boxes[1]!);
		expect(approve).toBeEnabled();
		fireEvent.click(approve);
		expect(await screen.findByTestId('km-flow-flash')).toHaveTextContent('승인되었습니다');
		expect(screen.queryByTestId('km-flow-review')).not.toBeInTheDocument();
		expect(calls.map((c) => c.url)).toEqual([`${B}/claim-approvals/verify`, `${B}/claim-approvals`]);
		expect(calls[1]!.body).toMatchObject({ approval_unit_key: 'au1:reuse', decision: 'APPROVED' });
		expect(calls[1]!.body.risk_review).toEqual({ CONDITION_NOT_STATED: { source_context: true, products: true } });
	});

	it('explains why a same-fact unit cannot be reused and keeps the normal ticks', async () => {
		const reuse = { class: 'C1', peer: { approval_id: 'rca_9', unit_key: 'au1:other', decision: 'APPROVED_WITH_LIMIT', created_at: null }, offer: null, offer_blocked: 'EARLIER_APPROVAL_LIMITED' };
		setup(WRITE_ON, { reviewView: { 'au1:reuse': { ...REVIEW_VIEW, reuse } } });
		await openReference('km-flow-pending');
		const review = await openReview('au1:reuse');
		expect(within(review).getByTestId('km-flow-reuse-blocked')).toHaveTextContent('기존 승인이 제한 승인이거나 범위가 좁음');
		expect(within(review).queryByTestId('km-flow-reuse-submit')).not.toBeInTheDocument();
		expect(within(review).getAllByRole('checkbox')).toHaveLength(2);
	});

	it('shows conflicting originals, same-fact decisions and why a person must decide, without internal keys', async () => {
		setup(WRITE_OFF, {
			reviewView: { 'au1:judge': CONFLICT_VIEW },
			unitOver: { 'au1:judge': { unit: { ...unit('au1:judge'), conflict_status: 'CONFLICT_CANDIDATE', conflict_peer_count: 4 } } },
		});
		const review = await openReview('au1:judge');
		const conflict = within(review).getByTestId('km-flow-conflict');
		expect(conflict).toHaveTextContent('값이나 결과 색상이 다른 지식이 4건');
		expect(conflict).toHaveTextContent('답글이 많은 순서로 1건만');
		expect(within(conflict).getAllByTestId('km-flow-conflict-peer')).toHaveLength(1);
		expect(conflict).toHaveTextContent('레드와 브라운은 3:7로 섞어 주세요.');
		expect(within(review).getByTestId('km-flow-machine-product')).toHaveTextContent('사람 확인 필요 — 답글들이 서로 다른 상품 페이지에서 옴');
		expect(within(review).getByTestId('km-flow-official')).toHaveTextContent('일치로 보지 않음');
		expect(within(review).getByTestId('km-flow-same-fact')).toHaveTextContent('같은 내용을 말하는 다른 지식 2건 — 저장된 판정 1건: 승인');
		expect(within(review).getByTestId('km-flow-same-fact')).toHaveTextContent('옮기지 않습니다');
		expect(within(review).getByTestId('km-flow-impact')).toHaveTextContent('다른 지식 2건은 이 판정에 포함되지 않습니다');
		expect(within(review).getByTestId('km-flow-blocked')).toHaveTextContent('해결에 필요한 것:');
		expect(within(review).getByTestId('km-flow-evidence-none')).toHaveTextContent('이유는 6단계');
		expect(review.textContent).not.toMatch(/au1:|bg1:|K1|K2|N0/);
	});

	it('keeps the review usable when the server sends no comparison facts', async () => {
		setup(WRITE_OFF, { noReviewView: true });
		await openReference('km-flow-pending');
		const review = await openReview('au1:reuse');
		expect(within(review).getByTestId('km-flow-official')).toHaveTextContent('확인 불가');
		expect(within(review).getByTestId('km-flow-same-fact')).toHaveTextContent('확인 불가');
		expect(within(review).getByTestId('km-flow-why')).toHaveTextContent('확인 불가');
		expect(within(review).queryByTestId('km-flow-machine-product')).not.toBeInTheDocument();
	});

	it('browses held knowledge by cause groups as a list filter only, with no group decision', async () => {
		const { gets, groupCalls } = setup(WRITE_ON);
		const groups = await screen.findByTestId('km-flow-groups');
		expect(groupCalls[0]).toMatchObject({ status: 'HOLD', hold_kind: 'NEEDS_JUDGEMENT' });
		const chips = within(groups).getAllByTestId('km-flow-group');
		expect(chips).toHaveLength(2);
		expect(chips[0]).toHaveTextContent('헤나 염색제');
		expect(chips[0]).toHaveTextContent('7건');
		expect(chips[1]).toHaveTextContent('상품군 정보 없음');
		expect(within(groups).getByRole('button', { name: '전체 10건' })).toHaveAttribute('aria-pressed', 'true');
		expect(screen.getByTestId('km-flow-groups-note')).toHaveTextContent('판정은 지식마다 따로 합니다 (묶음 일괄 승인 없음)');
		fireEvent.click(chips[1]!);
		await waitFor(() => expect(gets.filter((g) => g.url === `${S}/board/items`).at(-1)?.params).toMatchObject({ hold_kind: 'NEEDS_JUDGEMENT', group: 'bg1:bbbb', offset: 0 }));
		expect(await screen.findByText('이 상태의 지식이 없습니다.')).toBeInTheDocument();
		fireEvent.click(within(groups).getByRole('button', { name: '전체 10건' }));
		expect(await screen.findAllByTestId('km-flow-row')).toHaveLength(1);
		expect(gets.filter((g) => g.url === `${S}/board/items`).at(-1)?.params).not.toHaveProperty('group');
		expect(screen.queryByRole('button', { name: /일괄/ })).not.toBeInTheDocument();
		expect(screen.getByTestId('km-flow').textContent).not.toMatch(/bg1:/);
		fireEvent.click(within(screen.getByRole('group', { name: '보류 종류' })).getByRole('button', { name: '관리자 보류' }));
		await waitFor(() => expect(screen.queryByTestId('km-flow-groups')).not.toBeInTheDocument());
		expect(groupCalls.some((p) => p.hold_kind === 'ADMIN_HOLD')).toBe(false);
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

