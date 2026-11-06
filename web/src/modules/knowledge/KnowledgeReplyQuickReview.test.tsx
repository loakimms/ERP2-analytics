import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { KnowledgeReplyQuickReview } from './KnowledgeReplyQuickReview';
import type { KnowledgeGet } from './knowledgeApi';

const B = '/reviews/reply-knowledge';
const item = (id: string, over: Record<string, unknown> = {}) => ({
	knowledge_id: id,
	review_key: id.replace('rrk:', ''),
	product_title: '[TEST] 헤나',
	product_group: 'HENNA',
	rating: 5,
	review_written_at: null,
	remote_reply_date: null,
	review_text: '[TEST_ONLY] 사용 방법 문의',
	reply_text: `${id} 답글 본문`,
	authorship: 'LIKELY_HUMAN',
	authorship_evidence: '',
	tier: 'PROVISIONAL_HUMAN_REFERENCE',
	has_knowhow: true,
	knowhow_items: [],
	review_topics: [],
	reply_topics: [],
	template_like: false,
	policy_violations: [],
	content_validation: 'PENDING',
	queue_priority: 1,
	validation_history: [],
	...over,
});
const PRE: Record<string, any> = {
	'rrk:quick': { knowledge_id: 'rrk:quick', route: 'QUICK', strict_reasons: [], risk_codes: ['CONDITION_NOT_STATED'], claim_units: [{ unit_key: 'au1:x', claims: 1 }], claims: 1, fact_candidates: 2, content_approval_is_not_fact_approval: true, quick_form: { available: true } },
	'rrk:strict': { knowledge_id: 'rrk:strict', route: 'STRICT', strict_reasons: ['HIGH_RISK_CLAIM'], risk_codes: ['EFFICACY'], claim_units: [], claims: 1, fact_candidates: 1, content_approval_is_not_fact_approval: true, quick_form: { available: true } },
};

function setup(available = true) {
	const calls: { url: string; body: any }[] = [];
	const queueParams: Record<string, unknown>[] = [];
	const items: Record<string, any> = { 'rrk:quick': item('rrk:quick'), 'rrk:strict': item('rrk:strict') };
	const get = (async (url: string, config?: { params?: Record<string, unknown> }) => {
		if (url === `${B}/queue`) {
			queueParams.push(config?.params || {});
			return { data: { total: 2, items: Object.values(items), validation_write_enabled: true } };
		}
		const id = decodeURIComponent(url.split('/').pop() || '');
		if (url.startsWith(`${B}/items/`)) return { data: items[id] };
		if (url.startsWith(`${B}/reply-quick-review/`)) return { data: { ...PRE[id], quick_form: { available } } };
		throw Object.assign(new Error('404'), { response: { status: 404, data: { detail: 'not_found' } } });
	}) as KnowledgeGet;
	const post = (async (url: string, body: any) => {
		calls.push({ url, body });
		items[body.knowledge_id] = { ...items[body.knowledge_id], content_validation: 'APPROVED' };
		return { data: { ok: true } };
	}) as any;
	const onOpenDetailed = vi.fn();
	render(<KnowledgeReplyQuickReview get={get} post={post} onOpenDetailed={onOpenDetailed} />);
	return { calls, onOpenDetailed, queueParams };
}

async function open(id: string) {
	fireEvent.click(await screen.findByRole('button', { name: `답글 간편 확인 ${id}` }));
	return await screen.findByTestId('km-reply-card');
}

describe('KnowledgeReplyQuickReview', () => {
	it('saves an ordinary reply with the four statements each ticked by the admin and no note', async () => {
		const { calls } = setup();
		const card = await open('rrk:quick');
		expect(await within(card).findByTestId('km-reply-precheck')).toHaveTextContent('제품 사실(2개)은 승인되지 않으며');
		const save = within(card).getByRole('button', { name: '검토 확인' });
		const boxes = within(within(card).getByTestId('km-reply-checks')).getAllByRole('checkbox');
		expect(boxes).toHaveLength(4);
		for (const b of boxes.slice(0, 3)) fireEvent.click(b);
		expect(save).toBeDisabled();
		fireEvent.click(boxes[3]!);
		fireEvent.click(save);
		await waitFor(() => expect(calls).toHaveLength(1));
		expect(calls[0]!.url).toBe(`${B}/validations`);
		expect(calls[0]!.body).toEqual({
			knowledge_id: 'rrk:quick',
			content_validation: 'APPROVED',
			review_form: 'QUICK_CONFIRM_V1',
			reply_appropriate: 'yes',
			guidance_accurate: 'yes',
			currently_valid: 'yes',
			reference_worthy: 'yes',
			note: undefined,
		});
		expect(await within(card).findByTestId('km-reply-saved')).toHaveTextContent('제품 사실은 승인되지 않음');
	});

	it('sends a strict reply to the existing detailed form with no quick save', async () => {
		const { calls, onOpenDetailed } = setup();
		const card = await open('rrk:strict');
		expect(await within(card).findByTestId('km-reply-strict-reason')).toHaveTextContent('효능');
		expect(within(card).queryByRole('button', { name: '검토 확인' })).not.toBeInTheDocument();
		fireEvent.click(within(card).getByRole('button', { name: '상세 검토 열기' }));
		expect(onOpenDetailed).toHaveBeenCalledWith('rrk:strict');
		expect(calls).toHaveLength(0);
	});

	it('opens the detailed form when the admin finds a problem', async () => {
		const { onOpenDetailed } = setup();
		const card = await open('rrk:quick');
		fireEvent.click(await within(card).findByRole('button', { name: '문제 있음 — 상세 검토' }));
		expect(onOpenDetailed).toHaveBeenCalledWith('rrk:quick');
	});

	it('lists pending replies from the same queues as the detailed screen', async () => {
		const { queueParams } = setup();
		await screen.findByRole('button', { name: '답글 간편 확인 rrk:quick' });
		expect(queueParams.at(-1)).toMatchObject({ queue_filter: 'all_candidates', content_validation: 'PENDING' });
		fireEvent.change(screen.getByRole('combobox', { name: '대상 답글' }), { target: { value: 'provisional_all' } });
		await waitFor(() => expect(queueParams.at(-1)).toMatchObject({ queue_filter: 'provisional_all', content_validation: 'PENDING', offset: 0 }));
	});

	it('does not offer the quick save outside the isolated environment', async () => {
		const { calls } = setup(false);
		const card = await open('rrk:quick');
		expect(await within(card).findByTestId('km-reply-quick-unavailable')).toBeInTheDocument();
		for (const b of within(within(card).getByTestId('km-reply-checks')).getAllByRole('checkbox')) fireEvent.click(b);
		expect(within(card).getByRole('button', { name: '검토 확인' })).toBeDisabled();
		expect(calls).toHaveLength(0);
	});
});
