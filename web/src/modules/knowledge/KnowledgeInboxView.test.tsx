import React from 'react';
import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { KnowledgeInboxView } from './KnowledgeInboxView';
import type { InboxSave, KnowledgeGet, KnowledgePost } from './knowledgeApi';

const I = '/reviews/reply-knowledge/simple-review/inbox';
const SAVE_OFF: InboxSave = { available: false, reason: 'TARGET_NOT_ALLOWED', store_configured: false, single_store: 'NAS_OPERATIONAL' };
const SAVE_ON: InboxSave = { ...SAVE_OFF, available: true, reason: null, store_configured: true };
const row = (key: string, lane: string, statement: string, points: string[], unitKeys = [key]) => ({
	unit_key: key,
	unit_keys: unitKeys,
	lane,
	points,
	statement,
	products: ['P_HENNA_RED'],
	member_count: 12,
	source_replies: 12,
	source_kinds: { review: 10, qna: 2 },
	claim_type: 'MIXING_RATIO',
	values: [],
	result_colors: [],
});
const ROWS: Record<string, any[]> = {
	CONFLICT: [row('u1', 'CONFLICT', '레드 3 : 브라운 7 비율로 염색하시면 됩니다.', ['OFFICIAL_VALUE_DIFFERS'])],
	CAUTION: [{ ...row('u2', 'CAUTION', '최상위 유기농 제품으로 품질 유지하고 있습니다.', ['AD_LABELING_EXPRESSION']), list_approvable: false, approvable_unit_keys: [] }],
	READY: [row('u3', 'READY', '레드 단독은 오렌지색으로 염색됩니다.', ['REPLIES_ONLY'], ['u3', 'u3b'])],
	NOT_KNOWLEDGE: [row('u4', 'NOT_KNOWLEDGE', '만족할만한 효과를 보셨다니 정말 기쁩니다.', ['GREETING_OR_AGREEMENT'])],
};

function makeGet(save: InboxSave = SAVE_OFF, adminPlan?: unknown): KnowledgeGet {
	return (async (url: string, config?: Record<string, any>) => {
		if (url === I)
			return { data: { lanes: { CONFLICT: 1, CAUTION: 1, READY: 2, NOT_KNOWLEDGE: 1, DECIDED: null }, lane_sentences: { CONFLICT: 1, CAUTION: 1, READY: 1, NOT_KNOWLEDGE: 1, DECIDED: 0 }, total: 5, decisions_known: false, save } };
		if (url === `${I}/items`) {
			const items = ROWS[config?.params?.lane] || [];
			return { data: { lane: config?.params?.lane, total: items.length, total_units: items.length, offset: 0, limit: 20, items, save } };
		}
		if (url.startsWith(`${I}/units/`))
			return {
				data: {
					unit_key: 'u1', lane: 'CONFLICT', points: ['OFFICIAL_VALUE_DIFFERS'], member_count: 12, products: [], values: ['RED:BROWN=3:7'], result_colors: [],
					originals: [{ kind: 'review', excerpt: { status: 'OK', before: '고객님 ', text: '레드 3 : 브라운 7', after: ' 비율' } }],
					guide_differs: [{ entry_key: 'e1', source_id: 's', statement: '레드 5 : 브라운 5 가 기본입니다.', original_text: null, products: [], reply_value: 'RED:BROWN=3:7', guide_values: ['RED:BROWN=5:5'] }],
					guide_related: [], other_replies: null, caution_codes: [], save, admin_plan: adminPlan,
				},
			};
		throw Object.assign(new Error('nf'), { response: { status: 404, data: { detail: 'not_found' } } });
	}) as KnowledgeGet;
}

const SAVE_EXCLUDED: InboxSave = {
	...SAVE_OFF,
	reason: 'REPLY_KNOWLEDGE_EXCLUDED',
	reply_knowledge_excluded: true,
	exclusion_record: 'OPC-20261210-REPLY-KNOWLEDGE-EXCLUDED',
};

describe('KnowledgeInboxView', () => {
	it('shows review / Q&A reply knowledge as reference only once it is excluded (Owner 2026-12-10)', async () => {
		render(<KnowledgeInboxView get={makeGet(SAVE_EXCLUDED)} />);
		expect(await screen.findByTestId('km-inbox-reply-excluded')).toHaveTextContent('승인 대상에서 제외했습니다');
		expect(await screen.findByText('레드 3 : 브라운 7 비율로 염색하시면 됩니다.')).toBeInTheDocument();
		expect(screen.queryByTestId('km-inbox-save-off')).toBeNull();
		expect(screen.queryByTestId('km-inbox-approve-selected')).toBeNull();
		expect(screen.queryByTestId('km-inbox-approve')).toBeNull();
		expect(screen.queryByTestId('km-inbox-needs-detail')).toBeNull();
		expect(screen.queryByLabelText('선택')).toBeNull();
		expect(screen.getByTestId('km-inbox-lane-help')).toHaveTextContent('서로 다른 문장입니다.');
		expect(screen.getByTestId('km-inbox-lane-help')).not.toHaveTextContent('승인');
		// Archived 2026-12-10: the 'blocked' tab stayed as '막힌 지식'; now it and the 'not knowledge' tab are hidden while excluded.
		expect(screen.queryByTestId('km-inbox-tab-BLOCKED')).toBeNull();
		expect(screen.queryByTestId('km-inbox-tab-NOT_KNOWLEDGE')).toBeNull();
		expect(screen.getByTestId('km-inbox-tab-CONFLICT')).toBeInTheDocument();
		fireEvent.click(screen.getByTestId('km-inbox-open'));
		expect(await screen.findByTestId('km-inbox-detail')).toBeInTheDocument();
		expect(screen.queryByText('승인 저장')).toBeNull();
	});

	it('has a blocked-knowledge tab (Owner 2026-12-10)', async () => {
		render(<KnowledgeInboxView get={makeGet()} />);
		fireEvent.click(await screen.findByTestId('km-inbox-tab-BLOCKED'));
		expect(await screen.findByTestId('km-blocked')).toBeInTheDocument();
		expect(screen.queryByTestId('km-inbox-table')).toBeNull();
	});

	it('opens on the conflict tab with the sentence itself and lane counts', async () => {
		render(<KnowledgeInboxView get={makeGet()} />);
		expect(await screen.findByText('레드 3 : 브라운 7 비율로 염색하시면 됩니다.')).toBeInTheDocument();
		expect(screen.getByTestId('km-inbox-tab-CONFLICT')).toHaveAttribute('aria-selected', 'true');
		expect(screen.getByText('표준 사용법 앱과 값이 다름')).toBeInTheDocument();
		expect(screen.getByTestId('km-inbox-save-off')).toHaveTextContent('승인 저장은 NAS에서만 됩니다');
	});

	it('shows sources and the differing guide value only when the row is opened', async () => {
		render(<KnowledgeInboxView get={makeGet()} />);
		await screen.findByTestId('km-inbox-row');
		expect(screen.queryByTestId('km-inbox-detail')).not.toBeInTheDocument();
		fireEvent.click(screen.getByTestId('km-inbox-open'));
		const d = await screen.findByTestId('km-inbox-detail');
		expect(within(d).getByText('표준 사용법 앱과 다른 점')).toBeInTheDocument();
		expect(within(d).getByText('레드 5 : 브라운 5 가 기본입니다.')).toBeInTheDocument();
	});

	it('does not save off the NAS store and says so', async () => {
		const sent: unknown[] = [];
		const post = (async (url: string, body: unknown) => {
			sent.push({ url, body });
			return { data: {} };
		}) as KnowledgePost;
		render(<KnowledgeInboxView get={makeGet()} post={post} />);
		fireEvent.click(await screen.findByTestId('km-inbox-approve'));
		expect(await screen.findByTestId('km-inbox-message')).toHaveTextContent('승인 저장은 NAS에서만 됩니다');
		expect(sent).toEqual([]);
	});

	it('approves every unit of a selected sentence where saving is available', async () => {
		const sent: any[] = [];
		const post = (async (url: string, body: unknown) => {
			sent.push({ url, body });
			return { data: { results: [], counts: { SAVED: 1, NEEDS_DETAILED_REVIEW: 1 } } };
		}) as KnowledgePost;
		render(<KnowledgeInboxView get={makeGet(SAVE_ON)} post={post} />);
		fireEvent.click(await screen.findByTestId('km-inbox-tab-READY'));
		await screen.findByText('레드 단독은 오렌지색으로 염색됩니다.');
		fireEvent.click(screen.getByRole('checkbox', { name: '선택' }));
		fireEvent.click(screen.getByTestId('km-inbox-approve-selected'));
		await waitFor(() => expect(sent).toEqual([{ url: `${I}/approve`, body: { unit_keys: ['u3', 'u3b'] } }]));
		expect(await screen.findByTestId('km-inbox-message')).toHaveTextContent('승인 저장 1건 · 상세 검토 필요 1건');
	});

	it('marks rows that need the detailed review instead of offering a list approval', async () => {
		render(<KnowledgeInboxView get={makeGet(SAVE_ON)} />);
		fireEvent.click(await screen.findByTestId('km-inbox-tab-CAUTION'));
		expect(await screen.findByTestId('km-inbox-needs-detail')).toHaveTextContent('판단하기');
		expect(screen.queryByTestId('km-inbox-approve')).not.toBeInTheDocument();
		expect(screen.getByRole('checkbox', { name: '선택' })).toBeDisabled();
	});

	it('excludes or holds a row that cannot be list-approved, with a reason', async () => {
		const sent: any[] = [];
		const post = (async (url: string, body: unknown) => {
			sent.push({ url, body });
			return { data: { results: [], counts: { SAVED: 1 } } };
		}) as KnowledgePost;
		render(<KnowledgeInboxView get={makeGet(SAVE_ON)} post={post} />);
		fireEvent.click(await screen.findByTestId('km-inbox-tab-CAUTION'));
		fireEvent.click(await screen.findByTestId('km-inbox-needs-detail'));
		const panel = await screen.findByTestId('km-inbox-decide');
		expect(within(panel).getByTestId('km-inbox-decide-approve')).toBeDisabled();
		expect(within(panel).getByTestId('km-inbox-decide-why')).toHaveTextContent('승인 불가');
		fireEvent.click(within(panel).getByTestId('km-inbox-decide-exclude'));
		fireEvent.change(within(panel).getByTestId('km-inbox-decide-note'), { target: { value: '사용법 앱 기준이 맞음' } });
		fireEvent.click(within(panel).getByTestId('km-inbox-decide-save'));
		await waitFor(() =>
			expect(sent).toEqual([{ url: `${I}/approve`, body: { unit_keys: ['u2'], action: 'EXCLUDE', reason: 'INCORRECT', note: '사용법 앱 기준이 맞음' } }]),
		);
		expect(await screen.findByTestId('km-inbox-message')).toHaveTextContent('제외 저장 1건');
	});

	it('approves an opened row as the admin with a rewritten sentence when part of it is held', async () => {
		const sent: any[] = [];
		const post = (async (url: string, body: unknown) => {
			sent.push({ url, body });
			return { data: { results: [], counts: { SAVED: 1 } } };
		}) as KnowledgePost;
		const plan = { available: true, needs_statement: true, code: null, approved_aspects: ['INTERVAL'], held_aspects: ['RESULT_COLOR'] };
		render(<KnowledgeInboxView get={makeGet(SAVE_ON, plan)} post={post} />);
		fireEvent.click(await screen.findByTestId('km-inbox-tab-CAUTION'));
		fireEvent.click(await screen.findByTestId('km-inbox-needs-detail'));
		const panel = await screen.findByTestId('km-inbox-decide');
		const approveBtn = within(panel).getByTestId('km-inbox-decide-approve');
		expect(approveBtn).toBeEnabled();
		fireEvent.click(approveBtn);
		const form = within(panel).getByTestId('km-inbox-admin-approve');
		const save = within(form).getByTestId('km-inbox-admin-save');
		expect(save).toBeDisabled();
		fireEvent.change(within(form).getByTestId('km-inbox-admin-statement'), { target: { value: '레드 후 당일 또는 다음날 브라운 염색합니다.' } });
		fireEvent.click(save);
		await waitFor(() =>
			expect(sent).toEqual([{ url: `${I}/approve`, body: { unit_keys: ['u2'], action: 'ADMIN_APPROVE', statement: '레드 후 당일 또는 다음날 브라운 염색합니다.' } }]),
		);
		expect(await screen.findByTestId('km-inbox-message')).toHaveTextContent('승인 저장 1건');
	});

	it('explains why the opened row cannot be approved', async () => {
		render(<KnowledgeInboxView get={makeGet(SAVE_ON, { available: false, code: 'NOTHING_APPROVABLE', approved_aspects: [], held_aspects: ['STATEMENT'] })} post={(async () => ({ data: {} })) as KnowledgePost} />);
		fireEvent.click(await screen.findByTestId('km-inbox-tab-CAUTION'));
		fireEvent.click(await screen.findByTestId('km-inbox-needs-detail'));
		const panel = await screen.findByTestId('km-inbox-decide');
		expect(within(panel).getByTestId('km-inbox-decide-approve')).toBeDisabled();
		expect(within(panel).getByTestId('km-inbox-decide-why')).toHaveTextContent('승인할 부분이 없습니다');
	});

	it('does not send a hold off the NAS store', async () => {
		const sent: unknown[] = [];
		const post = (async (url: string, body: unknown) => {
			sent.push(body);
			return { data: {} };
		}) as KnowledgePost;
		render(<KnowledgeInboxView get={makeGet()} post={post} />);
		fireEvent.click(await screen.findByTestId('km-inbox-open'));
		const panel = await screen.findByTestId('km-inbox-decide');
		fireEvent.click(within(panel).getByTestId('km-inbox-decide-hold'));
		fireEvent.click(within(panel).getByTestId('km-inbox-decide-save'));
		expect(await screen.findByTestId('km-inbox-message')).toHaveTextContent('승인 저장은 NAS에서만 됩니다');
		expect(sent).toEqual([]);
	});

	it('lists auto-excluded greetings without approve controls', async () => {
		render(<KnowledgeInboxView get={makeGet()} />);
		fireEvent.click(await screen.findByTestId('km-inbox-tab-NOT_KNOWLEDGE'));
		expect(await screen.findByText('만족할만한 효과를 보셨다니 정말 기쁩니다.')).toBeInTheDocument();
		expect(screen.queryByTestId('km-inbox-approve')).not.toBeInTheDocument();
		expect(screen.getByText('인사·감사·동의 문장')).toBeInTheDocument();
	});
});
