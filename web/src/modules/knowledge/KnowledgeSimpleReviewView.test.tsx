import React from 'react';
import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { KnowledgeManagementView } from './KnowledgeManagementView';
import type { KnowledgeGet } from './knowledgeApi';

const B = '/reviews/reply-knowledge';
type Store = { store_configured: boolean; write_enabled: boolean; write_target: { isolated: boolean; reason: string | null; environment: string; backend: string } };
const WRITE_ON: Store = { store_configured: true, write_enabled: true, write_target: { isolated: true, reason: null, environment: 'ISOLATED_TEST', backend: 'postgresql' } };
const WRITE_OFF: Store = { store_configured: false, write_enabled: false, write_target: { isolated: false, reason: 'DATABASE_NOT_ISOLATED', environment: 'LOCAL', backend: 'postgresql' } };

const unit = (key: string, over: Record<string, unknown> = {}) => ({
	unit_key: key,
	n0_group_id: 'sg:1',
	n0_group_kind: 'SEMANTIC',
	group_trace_complete: true,
	claim_type: 'MIXING_RATIO',
	products: ['P_HENNA_RED', 'P_HENNA_BROWN'],
	guide_products: ['레드 헤나', '브라운 헤나'],
	condition_key: 'NONE',
	values: ['RATIO=5:5'],
	detected_modality: 'OPTION',
	detected_assertion_role: 'COMPANY_GUIDANCE',
	aspects: ['RATIO'],
	policy_links: [],
	registration_hold_links: [],
	conflict_status: null,
	distinct_source_count: 3,
	member_count: 3,
	unit_sha256: 'u'.repeat(64),
	condition_status: 'NOT_STATED',
	author_identities: ['LIKELY_HUMAN'],
	admin_relation_flags: [],
	...over,
});
const members = [
	{ claim_ref: 'm1', knowledge_id: 'rrk:naver_review:1', trace_complete: true, condition: { status: 'NOT_STATED' }, assertion_role: 'COMPANY_GUIDANCE', author_identity: 'LIKELY_HUMAN', context_flags: [], source_excerpt: { status: 'OK', before: '고객님 ', text: '레드와 브라운은 5:5로 섞어 주세요.', after: '' } },
];
const detail = (u: ReturnType<typeof unit>, store = WRITE_ON) => ({
	unit: u,
	risk: { overall: 'ADMIN_REVIEW', high_risk: false, not_detected_is_not_safe: false, categories: [{ code: 'CONDITION_NOT_STATED', level: 'ADMIN_REVIEW', aspects: ['RATIO'], signals: [], rule: 'r' }] },
	evidence_candidates: [{ source_id: 'guide', entry_key: 'html:ratio:red_brown', kind: 'ratio', aspects: ['RATIO'], statement: '레드:브라운 5:5', usability: 'USABLE', conflict: null }],
	policy: [],
	review_checklists: { CONDITION_NOT_STATED: ['source_context', 'products'] },
	group_unit_count: 0,
	members,
	member_risk: {},
	history: [],
	state: { scopes: [], approval_state: 'UNDECIDED' },
	k2_records_digest_sha256: 'k'.repeat(64),
	release: { state: 'NOT_RELEASED', ai_usage: 'MEASUREMENT_UNAVAILABLE', reason: 'r' },
	...store,
});
const REUSE = {
	unit_key: 'au1:reuse',
	risk_overall: 'ADMIN_REVIEW',
	triage: 'REUSE_EXISTING',
	reasons: [],
	suggested_hold_reason: null,
	check: { ok: true, code: null, detail: null, assumed_human_confirmations: true },
	payload: {
		approval_unit_key: 'au1:reuse',
		target_kind: 'APPROVAL_UNIT',
		claim_ref: null,
		decision: 'APPROVED',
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
	},
	confirmations: { expert_review: [], risk_review: { CONDITION_NOT_STATED: ['source_context', 'products'] }, expression_choice: false },
	expression: { modality: 'OPTION', assertion_role: 'COMPANY_GUIDANCE', modality_detected: true, role_detected: true },
};
const PRACTICE = {
	...REUSE,
	unit_key: 'au1:practice',
	triage: 'PRACTICE_REVIEW',
	payload: { ...REUSE.payload, approval_unit_key: 'au1:practice', decision: 'APPROVED_WITH_LIMIT', evidence: [{ type: 'EXPERT_PRACTICE', aspects: ['RATIO'] }] },
	confirmations: { expert_review: ['basis', 'consistency', 'conflict', 'safety'], risk_review: { CONDITION_NOT_STATED: ['source_context', 'products'] }, expression_choice: true },
	expression: { modality: 'OPTION', assertion_role: 'COMPANY_GUIDANCE', modality_detected: false, role_detected: false },
};
const DETAILED = {
	...REUSE,
	unit_key: 'au1:detailed',
	triage: 'DETAILED_REVIEW',
	reasons: ['OWNER_DECISION_HOLD', 'LOCKED_ASPECT'],
	suggested_hold_reason: 'POLICY_NOT_REGISTERED',
	check: null,
	payload: null,
	confirmations: null,
	expression: null,
};
const BUNDLE = {
	claims_in_record: 3,
	source_replies: 3,
	distinct_source_count: 3,
	products: ['P_HENNA_RED', 'P_HENNA_BROWN'],
	condition_key: 'NONE',
	condition_status: 'NOT_STATED',
	aspects: ['RATIO'],
	claim_level_decided: 1,
	claim_level_same: 1,
	claim_level_held_or_excluded: 0,
	claim_level_other: 0,
	member_differences: [],
};
const GROUPED = {
	...PRACTICE,
	unit_key: 'au1:grouped',
	bundle: BUNDLE,
	payload: { ...PRACTICE.payload, approval_unit_key: 'au1:grouped' },
	confirmations: {
		expert_review: ['basis', 'consistency', 'conflict', 'safety'],
		risk_review: { CONDITION_NOT_STATED: ['source_context', 'products', 'evidence_basis', 'conflict_safety'], SEQUENCE_INTERVAL: ['source_context', 'evidence_basis'] },
		expression_choice: false,
		groups: [
			{ id: 'risk:source_context', item: 'source_context', merge: 'IDENTICAL_ITEM', covers: [{ kind: 'risk', code: 'CONDITION_NOT_STATED', item: 'source_context' }, { kind: 'risk', code: 'SEQUENCE_INTERVAL', item: 'source_context' }] },
			{ id: 'risk:products', item: 'products', merge: 'SINGLE', covers: [{ kind: 'risk', code: 'CONDITION_NOT_STATED', item: 'products' }] },
			{ id: 'combined:evidence_basis', item: 'evidence_basis', merge: 'COMBINED_SENTENCE', covers: [{ kind: 'risk', code: 'CONDITION_NOT_STATED', item: 'evidence_basis' }, { kind: 'risk', code: 'SEQUENCE_INTERVAL', item: 'evidence_basis' }, { kind: 'expert', item: 'basis' }] },
			{ id: 'combined:conflict_safety', item: 'conflict_safety', merge: 'COMBINED_SENTENCE', covers: [{ kind: 'risk', code: 'CONDITION_NOT_STATED', item: 'conflict_safety' }, { kind: 'expert', item: 'conflict' }] },
			{ id: 'expert:consistency', item: 'consistency', merge: 'SINGLE', covers: [{ kind: 'expert', item: 'consistency' }] },
			{ id: 'expert:safety', item: 'safety', merge: 'SINGLE', covers: [{ kind: 'expert', item: 'safety' }] },
		],
	},
	expression: { modality: 'OPTION', assertion_role: 'COMPANY_GUIDANCE', modality_detected: true, role_detected: true },
};
const MIXED = {
	...DETAILED,
	unit_key: 'au1:mixed',
	reasons: ['BUNDLE_MEMBERS_DIFFER', 'CLAIM_DECISION_DIFFERS'],
	bundle: { ...BUNDLE, claim_level_decided: 2, claim_level_same: 0, claim_level_held_or_excluded: 2, member_differences: ['ASSERTION_ROLE', 'CONDITION'] },
};
const SIMPLE: Record<string, any> = { 'au1:reuse': REUSE, 'au1:practice': PRACTICE, 'au1:detailed': DETAILED, 'au1:grouped': GROUPED, 'au1:mixed': MIXED };
const QUEUE_KEY: Record<string, string> = { REUSE_EXISTING: 'au1:reuse', PRACTICE_REVIEW: 'au1:practice', DETAILED_REVIEW: 'au1:detailed' };

function setup(store = WRITE_ON, queueKey: Record<string, string> = QUEUE_KEY, verifyCount?: number) {
	const calls: { url: string; body: any }[] = [];
	const routes: Record<string, (params?: any) => unknown> = {
		[`${B}/permission`]: () => ({ authenticated: true, can_validate: true, role: 'ops_admin', required_role: 'ops_admin' }),
		[`${B}/summary`]: () => ({}),
		[`${B}/policy-questions`]: () => ({ available: true, cards: [], counts: {}, pending_count: 0 }),
		[`${B}/ai-usage-status`]: () => ({ review_reply_generation: { knowledge_gate: { mode: 'OFF' } }, k6_runtime_connected: false }),
		[`${B}/simple-review/summary`]: () => ({
			by_triage: { REUSE_EXISTING: { undecided: 1, decided: 0 }, PRACTICE_REVIEW: { undecided: 1, decided: 0 }, DETAILED_REVIEW: { undecided: 1, decided: 0 } },
			detailed_reasons: {},
			total: 3,
			...store,
		}),
		[`${B}/simple-review/queue`]: (params) => {
			const t = params?.triage;
			const key = queueKey[t]!;
			return { triage: t, state: 'UNDECIDED', total: 1, offset: 0, limit: 15, items: [{ unit_key: key, triage: t, reasons: SIMPLE[key].reasons, risk_overall: 'ADMIN_REVIEW', approval_state: 'UNDECIDED', member_count: 3, products: ['P_HENNA_RED'], claim_type: 'MIXING_RATIO', aspects: ['RATIO'], distinct_source_count: 3, evidence_types: [], preview: members[0]!.source_excerpt }], ...store };
		},
	};
	const PARTLY_DECIDED = { scopes: [], approval_state: 'HOLD', unit_decided: false, claims_decided: 2 };
	for (const key of Object.keys(SIMPLE))
		routes[`${B}/simple-review/units/${encodeURIComponent(key)}`] = () => ({
			simple: SIMPLE[key],
			detail: key === 'au1:mixed' ? { ...detail(unit(key), store), state: PARTLY_DECIDED } : detail(unit(key), store),
		});
	const get = (async (url: string, config?: Record<string, any>) => {
		const route = routes[url];
		if (!route) throw Object.assign(new Error('404'), { response: { status: 404, data: { detail: 'not_found' } } });
		return { data: route(config?.params) };
	}) as KnowledgeGet;
	const post = (async (url: string, body: unknown) => {
		calls.push({ url, body });
		if (url.endsWith('/verify')) return { data: verifyCount === undefined ? { ok: true } : { ok: true, scope: { member_count: verifyCount } } };
		return { data: { ok: true, duplicate: false, claim_approval: { approval_id: 'rca_1', decision: (body as any).decision }, release_state: 'NOT_RELEASED', ai_usage: 'MEASUREMENT_UNAVAILABLE' } };
	}) as any;
	render(<KnowledgeManagementView apiBaseUrl="" getOverride={get} postOverride={post} initialTab="review" />);
	return calls;
}

async function open(triageLabel: RegExp, key: string) {
	fireEvent.click(await screen.findByRole('button', { name: triageLabel }));
	fireEvent.click(await screen.findByRole('button', { name: `간편 검토 ${key}` }));
	return await screen.findByTestId('km-simple-card');
}

const tickAll = (card: HTMLElement) => {
	for (const box of within(within(card).getByRole('group', { name: '관리자 확인 항목' })).getAllByRole('checkbox')) fireEvent.click(box);
};

describe('KnowledgeSimpleReviewView', () => {
	it('is the default review screen and keeps the existing review modes', async () => {
		setup();
		expect(await screen.findByRole('button', { name: '간편 검토' })).toHaveAttribute('aria-pressed', 'true');
		for (const name of ['주장별 승인', '답글 내용 검토', '제품별 적용성']) expect(screen.getByRole('button', { name })).toHaveAttribute('aria-pressed', 'false');
		expect(await screen.findByTestId('km-simple-summary')).toHaveTextContent('전체 3개');
	});

	it('links existing evidence only after the admin ticks every required item and sends the same request to verify and save', async () => {
		const calls = setup();
		const card = await open(/^기존 근거 연결/, 'au1:reuse');
		expect(within(card).getByTestId('km-simple-why')).toHaveTextContent('기존 근거를 연결');
		expect(within(card).getByTestId('km-simple-evidence')).toHaveTextContent('공식 가이드 — "레드:브라운 5:5"');
		expect(within(card).getByTestId('km-simple-values')).toHaveTextContent('5:5');
		fireEvent.click(within(card).getByRole('button', { name: '기존 근거 연결 확인' }));
		const save = within(card).getByRole('button', { name: '검증 후 저장' });
		expect(save).toBeDisabled();
		expect(within(card).queryByRole('checkbox', { name: /실무 근거/ })).not.toBeInTheDocument();
		tickAll(card);
		expect(save).toBeEnabled();
		fireEvent.click(save);
		await waitFor(() => expect(calls.map((c) => c.url)).toEqual([`${B}/claim-approvals/verify`, `${B}/claim-approvals`]));
		expect(calls[0]!.body).toEqual(calls[1]!.body);
		const body = calls[1]!.body;
		expect(body.decision).toBe('APPROVED');
		expect(body.risk_review).toEqual({ CONDITION_NOT_STATED: { source_context: true, products: true } });
		expect(body.expert_review).toBeUndefined();
		expect(body.evidence).toEqual([{ type: 'OFFICIAL_K2', source_id: 'guide', entry_key: 'html:ratio:red_brown', aspects: ['RATIO'] }]);
		expect(await within(card).findByTestId('km-simple-saved')).toHaveTextContent('AI 사용과 별개');
	});

	it('asks the practice confirmations and the wording choice and sends unticked items as false', async () => {
		const calls = setup();
		const card = await open(/^실무 지식 검토/, 'au1:practice');
		fireEvent.click(within(card).getByRole('button', { name: '제한 승인' }));
		expect(within(card).getAllByRole('checkbox')).toHaveLength(6);
		fireEvent.change(within(card).getByRole('combobox', { name: '표현 방식' }), { target: { value: 'REQUIRED' } });
		tickAll(card);
		fireEvent.click(within(card).getByRole('checkbox', { name: /안전에 영향을 주지 않는다/ }));
		expect(within(card).getByRole('button', { name: '검증 후 저장' })).toBeDisabled();
		fireEvent.click(within(card).getByRole('button', { name: '저장 없이 검증' }));
		expect(calls).toHaveLength(0);
		fireEvent.click(within(card).getByRole('checkbox', { name: /안전에 영향을 주지 않는다/ }));
		fireEvent.click(within(card).getByRole('button', { name: '검증 후 저장' }));
		await waitFor(() => expect(calls).toHaveLength(2));
		expect(calls[1]!.body.expert_review).toEqual({ basis: true, consistency: true, conflict: true, safety: true });
		expect(calls[1]!.body.expression_scope).toEqual({ modality: 'REQUIRED', assertion_role: 'COMPANY_GUIDANCE' });
		expect(calls[1]!.body.decision).toBe('APPROVED_WITH_LIMIT');
	});

	it('offers no approval for detailed review and holds with the suggested reason', async () => {
		const calls = setup();
		const card = await open(/^상세 검토 필요/, 'au1:detailed');
		expect(within(card).queryByRole('button', { name: /승인|기존 근거 연결 확인/ })).not.toBeInTheDocument();
		expect(within(card).getByTestId('km-simple-reasons')).toHaveTextContent('책임자 결정이 보류된 범위');
		fireEvent.click(within(card).getByRole('button', { name: '보류' }));
		expect(within(card).getByRole('combobox', { name: '보류 사유' })).toHaveValue('POLICY_NOT_REGISTERED');
		fireEvent.click(within(card).getByRole('button', { name: '검증 후 저장' }));
		await waitFor(() => expect(calls).toHaveLength(2));
		expect(calls[1]!.body).toMatchObject({ decision: 'HOLD', hold_reason: 'POLICY_NOT_REGISTERED', approved_aspects: [], held_aspects: ['RATIO'], excluded_aspects: [], supersedes_record_id: 'ROOT' });
	});

	it('requires an exclusion reason and opens the detailed form for a scope change', async () => {
		setup();
		const card = await open(/^실무 지식 검토/, 'au1:practice');
		fireEvent.click(within(card).getByRole('button', { name: '제외' }));
		expect(within(card).getByRole('button', { name: '검증 후 저장' })).toBeDisabled();
		fireEvent.click(within(card).getByRole('button', { name: '범위 수정' }));
		expect(await within(card).findByTestId('km-decision-form')).toBeInTheDocument();
	});

	it('only verifies while saving is blocked (switch off, not isolated)', async () => {
		const calls = setup(WRITE_OFF);
		const card = await open(/^기존 근거 연결/, 'au1:reuse');
		fireEvent.click(within(card).getByRole('button', { name: '기존 근거 연결 확인' }));
		tickAll(card);
		expect(within(card).getByTestId('km-simple-save-blocked')).toHaveTextContent('승인 저장소 미구성');
		expect(within(card).getByRole('button', { name: '검증 후 저장' })).toBeDisabled();
		fireEvent.click(within(card).getByRole('button', { name: '저장 없이 검증' }));
		await waitFor(() => expect(calls.map((c) => c.url)).toEqual([`${B}/claim-approvals/verify`]));
		expect(await within(card).findByTestId('km-simple-verify-ok')).toHaveTextContent('아직 저장되지 않음');
	});

	it('shows the checklist at once and fills a stored field only from the tick of the group that states it', async () => {
		const calls = setup(WRITE_ON, { ...QUEUE_KEY, PRACTICE_REVIEW: 'au1:grouped' });
		const card = await open(/^실무 지식 검토/, 'au1:grouped');
		const checks = within(card).getByTestId('km-simple-checks');
		expect(within(checks).getAllByRole('checkbox')).toHaveLength(6);
		expect(checks).toHaveTextContent('기존과 같은 확인 항목 10개');
		expect(within(checks).getByRole('checkbox', { name: /실무 근거가 있고, 그 근거가 이 내용을 뒷받침한다/ })).toBeInTheDocument();
		expect(within(checks).getByRole('checkbox', { name: /안전에 영향을 주지 않는다/ })).toBeInTheDocument();
		for (const box of within(checks).getAllByRole('checkbox')) fireEvent.click(box);
		fireEvent.click(within(checks).getByRole('checkbox', { name: /그 근거가 이 내용을 뒷받침한다/ }));
		fireEvent.click(within(card).getByRole('button', { name: '저장 없이 검증' }));
		expect(calls).toHaveLength(0);
		fireEvent.click(within(checks).getByRole('checkbox', { name: /그 근거가 이 내용을 뒷받침한다/ }));
		fireEvent.click(within(checks).getByRole('checkbox', { name: /안전에 영향을 주지 않는다/ }));
		expect(within(card).getByRole('button', { name: '검증 후 저장' })).toBeDisabled();
		fireEvent.click(within(checks).getByRole('checkbox', { name: /안전에 영향을 주지 않는다/ }));
		expect(within(card).getByTestId('km-simple-preview-claims')).toHaveTextContent('3건 (답글 3개, 서로 다른 출처 3건)');
		expect(within(card).getByTestId('km-simple-preview-claim-level')).toHaveTextContent('같은 판정 1건, 보류·제외 0건');
		fireEvent.click(within(card).getByRole('button', { name: '검증 후 저장' }));
		await waitFor(() => expect(calls).toHaveLength(2));
		expect(calls[1]!.body.expert_review).toEqual({ basis: true, consistency: true, conflict: true, safety: true });
		expect(calls[1]!.body.risk_review).toEqual({
			CONDITION_NOT_STATED: { source_context: true, products: true, evidence_basis: true, conflict_safety: true },
			SEQUENCE_INTERVAL: { source_context: true, evidence_basis: true },
		});
	});

	it('does not save when the server would store a different number of claims than shown', async () => {
		const calls = setup(WRITE_ON, { ...QUEUE_KEY, PRACTICE_REVIEW: 'au1:grouped' }, 2);
		const card = await open(/^실무 지식 검토/, 'au1:grouped');
		for (const box of within(within(card).getByTestId('km-simple-checks')).getAllByRole('checkbox')) fireEvent.click(box);
		fireEvent.click(within(card).getByRole('button', { name: '검증 후 저장' }));
		expect(await within(card).findByTestId('km-simple-error')).toHaveTextContent('서버가 저장할 주장 수(2건)가 화면에 표시한 수(3건)와 달라');
		expect(calls.map((c) => c.url)).toEqual([`${B}/claim-approvals/verify`]);
	});

	it('explains why a bundle cannot be approved at once', async () => {
		setup(WRITE_ON, { ...QUEUE_KEY, DETAILED_REVIEW: 'au1:mixed' });
		const card = await open(/^상세 검토 필요/, 'au1:mixed');
		const reasons = within(card).getByTestId('km-simple-reasons');
		expect(reasons).toHaveTextContent('다른 항목: 말하는 사람의 역할, 조건.');
		expect(reasons).toHaveTextContent('개별 판정 2건 중 보류·제외 2건');
		const header = card.querySelector('header')!;
		expect(header).toHaveTextContent(/현재 묶음 판정 전 \(주장 2\/\d+개만 개별 판정\)/);
		expect(header).not.toHaveTextContent('현재 보류');
		expect(within(card).queryByRole('button', { name: /^승인$|제한 승인|기존 근거 연결 확인/ })).not.toBeInTheDocument();
	});
});
