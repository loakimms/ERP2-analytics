import React from 'react';
import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { KnowledgeBlockedView } from './KnowledgeBlockedView';
import type { InboxSave, KnowledgeGet, KnowledgePost } from './knowledgeApi';

const B = '/reviews/reply-knowledge/simple-review/inbox/blocked';
const SAVE_ON: InboxSave = { available: true, reason: null, store_configured: true, single_store: 'NAS_OPERATIONAL' };
const GROUPS = [
	{ group: 'PRODUCT_UNRESOLVED', label: '제품을 특정할 수 없음', admin_reason_allowed: true, units: 3, replies: 5, approvable_units: 3, approvable_replies: 5 },
	{ group: 'SAFETY_BLOCKED', label: '안전 차단(효능·신체 증상·자동 차단)', admin_reason_allowed: false, units: 1, replies: 2, approvable_units: 0, approvable_replies: 0 },
];
const row = (key: string, statement: string, extra: Record<string, unknown> = {}) => ({
	unit_key: key,
	group: 'PRODUCT_UNRESOLVED',
	existing_code: 'NOTHING_APPROVABLE',
	judgement_ok: true,
	judgement_code: null,
	approved_aspects: ['STATEMENT'],
	held_aspects: [],
	needs_statement: false,
	products: ['P_HENNA_RED', 'P_HENNA_BROWN'],
	claim_type: 'OTHER_INFO',
	aspects: ['STATEMENT'],
	replies: 1,
	statement,
	text: `${statement} 원문 전체`,
	...extra,
});
const ITEMS: Record<string, any[]> = {
	PRODUCT_UNRESOLVED: [
		row('b1', '헤나는 100% 식물성 원료입니다.'),
		row('b2', '레드와 브라운 모두 2시간 두시면 됩니다.'),
		row('b3', '레드 후 브라운으로 진한 갈색이 됩니다.', { needs_statement: true, held_aspects: ['EFFICACY'] }),
	],
	SAFETY_BLOCKED: [row('s1', '탈모에 효과가 있습니다.', { group: 'SAFETY_BLOCKED', judgement_ok: false, judgement_code: 'SAFETY_ONLY', approved_aspects: [] })],
};

function makeGet(save: InboxSave = SAVE_ON): KnowledgeGet {
	const SAVE_ON = save;
	return (async (url: string, config?: Record<string, any>) => {
		if (url === B) return { data: { groups: GROUPS, total: 4, reason_min: 10, save: SAVE_ON } };
		if (url === `${B}/items`) {
			const g = config?.params?.group;
			const items = ITEMS[g] || [];
			return { data: { group: g, label: GROUPS.find((x) => x.group === g)?.label, total: items.length, offset: 0, limit: 50, items, save: SAVE_ON } };
		}
		throw Object.assign(new Error('nf'), { response: { status: 404, data: { detail: 'not_found' } } });
	}) as KnowledgeGet;
}

describe('KnowledgeBlockedView', () => {
	it('keeps the rows readable but offers no approval once reply knowledge is excluded (Owner 2026-12-10)', async () => {
		const excluded: InboxSave = { ...SAVE_ON, available: false, reason: 'REPLY_KNOWLEDGE_EXCLUDED', reply_knowledge_excluded: true };
		render(<KnowledgeBlockedView get={makeGet(excluded)} />);
		const groups = await screen.findAllByTestId('km-blocked-group');
		expect(groups[0]).toHaveTextContent('승인 제외');
		expect(groups[0]).not.toHaveTextContent('가능 3건');
		expect(screen.getByTestId('km-blocked-ref-help')).toHaveTextContent('참고용');
		expect(screen.queryByText('이유 입력 승인')).toBeNull();
		fireEvent.click(screen.getByTestId('km-blocked-open-PRODUCT_UNRESOLVED'));
		expect(await screen.findByText('헤나는 100% 식물성 원료입니다.')).toBeInTheDocument();
		expect(screen.getByTestId('km-blocked-reply-excluded')).toBeInTheDocument();
		expect(screen.queryByTestId('km-blocked-approve')).toBeNull();
		expect(screen.queryByTestId('km-blocked-reason')).toBeNull();
		expect(screen.queryByTestId('km-blocked-save-off')).toBeNull();
	});

	it('lists block groups and marks the safety group as not approvable', async () => {
		render(<KnowledgeBlockedView get={makeGet()} />);
		const groups = await screen.findAllByTestId('km-blocked-group');
		expect(groups).toHaveLength(2);
		expect(groups[0]).toHaveTextContent('가능 3건');
		expect(groups[1]).toHaveTextContent('승인 불가');
		fireEvent.click(screen.getByTestId('km-blocked-open-SAFETY_BLOCKED'));
		expect(await screen.findByTestId('km-blocked-not-allowed')).toBeInTheDocument();
		expect(screen.queryByTestId('km-blocked-approve')).toBeNull();
		expect(screen.getByText('안전 차단 항목만 있어 승인할 수 없습니다')).toBeInTheDocument();
	});

	it('preselects the group, needs a reason and the held-row sentence, and posts the unticked rows out', async () => {
		const posted: any[] = [];
		const post = (async (url: string, body: any) => {
			posted.push({ url, body });
			return { data: { results: body.unit_keys.map((k: string) => ({ unit_key: k, status: 'SAVED' })), counts: { SAVED: body.unit_keys.length } } };
		}) as KnowledgePost;
		render(<KnowledgeBlockedView get={makeGet()} post={post} />);
		fireEvent.click(await screen.findByTestId('km-blocked-open-PRODUCT_UNRESOLVED'));
		const rows = await screen.findAllByTestId('km-blocked-row');
		expect(rows).toHaveLength(3);
		const approveBtn = screen.getByTestId('km-blocked-approve');
		expect(approveBtn).toHaveTextContent('선택 3건 승인');
		expect(approveBtn).toBeDisabled();
		fireEvent.change(screen.getByTestId('km-blocked-reason'), { target: { value: '원문을 읽고 두 제품 모두 맞는 내용임을 확인함' } });
		expect(approveBtn).not.toBeDisabled();
		// untick the second row
		fireEvent.click(within(rows[1]!).getByRole('checkbox'));
		expect(approveBtn).toHaveTextContent('선택 2건 승인');
		// the held row needs the admin's own sentence first
		fireEvent.click(approveBtn);
		expect(await screen.findByTestId('km-blocked-message')).toHaveTextContent('승인 문장을 써야 하는 행 1건');
		expect(posted).toHaveLength(0);
		fireEvent.change(screen.getByTestId('km-blocked-statement'), { target: { value: '레드 후 브라운으로 염색합니다.' } });
		fireEvent.click(approveBtn);
		await waitFor(() => expect(posted).toHaveLength(1));
		expect(posted[0].url).toBe(`${B}/approve`);
		expect(posted[0].body).toEqual({
			unit_keys: ['b1', 'b3'],
			reason: '원문을 읽고 두 제품 모두 맞는 내용임을 확인함',
			statements: { b3: '레드 후 브라운으로 염색합니다.' },
		});
	});

	it('opens the rows right under the clicked group and closes them again', async () => {
		render(<KnowledgeBlockedView get={makeGet()} />);
		const btn = await screen.findByTestId('km-blocked-open-PRODUCT_UNRESOLVED');
		fireEvent.click(btn);
		await screen.findAllByTestId('km-blocked-row');
		const groupRow = screen.getAllByTestId('km-blocked-group')[0]!;
		expect(groupRow.nextElementSibling?.querySelector('[data-testid="km-blocked-row"]')).not.toBeNull();
		expect(btn).toHaveTextContent('접기');
		fireEvent.click(btn);
		expect(screen.queryAllByTestId('km-blocked-row')).toHaveLength(0);
		expect(btn).toHaveTextContent('열기');
	});

	it('shows the source reply on demand', async () => {
		render(<KnowledgeBlockedView get={makeGet()} />);
		fireEvent.click(await screen.findByTestId('km-blocked-open-PRODUCT_UNRESOLVED'));
		const rows = await screen.findAllByTestId('km-blocked-row');
		fireEvent.click(within(rows[0]!).getByTestId('km-blocked-open-row'));
		expect(await screen.findByTestId('km-blocked-source')).toHaveTextContent('헤나는 100% 식물성 원료입니다. 원문 전체');
	});
});
