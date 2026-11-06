import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReviewKnowledgePolicySection, type PolicyCard } from './ReviewKnowledgePolicySection';

const CARD: PolicyCard = {
	question_id: 'D01',
	title: '레드·브라운 필수 병행 / 브라운 단독 비권장',
	question: "조건 없이 '반드시 함께'라고 안내해도 되는가?",
	conflict_summary: '운영자 확인 기준은 브라운 단독 2시간을 인정합니다.',
	issue_ids: ['I02'],
	guide_conflict: true,
	products: ['HENNA'],
	conditions: [{ key: 'unconditional', label: '조건 없는 표현' }],
	guide_refs: [{ source_id: 'operator_confirmed_usage_guidance', entry_key: 'opc:standard:brown-single' }],
	notes: ['조건부 안내는 제외'],
	question_sha256: 'q-sha',
	linked_reply_count: 1,
	authorship_at_audit: { UNKNOWN: 1 },
	state: 'PENDING',
	state_reasons: [],
	latest: null,
	latest_record_id: 'ROOT',
	history_count: 0,
};
const DETAIL = {
	...CARD,
	guide_refs: [{ ...CARD.guide_refs[0], available: true, statement: '브라운 단독 사용: 2시간' }],
	history: [],
	members: [
		{
			knowledge_id: 'rrk:naver_review:4877886386',
			issue_ids: ['I02'],
			quotes: ['레드와 브라운 반드시 함께 사용해주셔야 합니다.'],
			product_group: 'HENNA',
			authorship: 'UNKNOWN',
			condition_key: 'unconditional',
			review_text: '브라운만 써봤는데 색이 연해요',
			reply_text: '레드와 브라운 반드시 함께 사용해주셔야 합니다.',
			reply_available: true,
			application: { I02: 'NO_DECISION' },
		},
	],
};

function makeApi(policyWriteEnabled = true) {
	const get = vi.fn(async (url: string) => {
		if (url.endsWith('/policy-questions')) {
			return {
				data: {
					available: true,
					artifact_version: 'v1',
					pending_count: 1,
					counts: { PENDING: 1 },
					cards: [CARD],
					auto_rules: [],
					policy_write_enabled: policyWriteEnabled,
				},
			};
		}
		return { data: DETAIL };
	});
	const post = vi.fn(async () => ({ data: { ok: true } }));
	return { get, post };
}

describe('ReviewKnowledgePolicySection', () => {
	it('shows pending count, guide text, linked replies and blocks human-over-guide on conflict questions', async () => {
		const api = makeApi();
		render(<ReviewKnowledgePolicySection apiBaseUrl="/api" roleProtectedGet={api.get as any} roleProtectedPost={api.post as any} canValidate />);
		expect(await screen.findByText('정책 결정 대기 0001/0001')).toBeTruthy();
		fireEvent.click(screen.getByLabelText('policy-card-D01'));
		expect(await screen.findByText(/브라운 단독 사용: 2시간/)).toBeTruthy();
		expect(screen.getByText(/I02 결정 전/)).toBeTruthy();
		expect((screen.getByLabelText('policy-decision-HUMAN_SUPPLEMENT') as HTMLInputElement).disabled).toBe(true);
		expect((screen.getByLabelText('policy-save') as HTMLButtonElement).disabled).toBe(true);
	});

	it('saves a scoped decision with the stale-view guard fields', async () => {
		const api = makeApi();
		render(<ReviewKnowledgePolicySection apiBaseUrl="/api" roleProtectedGet={api.get as any} roleProtectedPost={api.post as any} canValidate />);
		fireEvent.click(await screen.findByLabelText('policy-card-D01'));
		await screen.findByLabelText('policy-decision-form');
		fireEvent.click(screen.getByLabelText('policy-decision-GUIDE_STANDARD'));
		fireEvent.click(screen.getByLabelText('policy-evidence-opc:standard:brown-single'));
		fireEvent.change(screen.getByLabelText('policy-decision-text'), { target: { value: '운영자 확인 기준을 적용합니다' } });
		fireEvent.change(screen.getByLabelText('policy-note'), { target: { value: '공식 기준 우선 원칙' } });
		fireEvent.click(screen.getByLabelText('policy-save'));
		await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
		const [url, body] = api.post.mock.calls[0] as unknown as [string, Record<string, any>];
		expect(url).toBe('/api/reviews/reply-knowledge/policy-decisions');
		expect(body).toMatchObject({
			question_id: 'D01',
			question_sha256: 'q-sha',
			supersedes_record_id: 'ROOT',
			decision: 'GUIDE_STANDARD',
			products: ['HENNA'],
			issue_ids: ['I02'],
			condition_key: 'unconditional',
			evidence: [{ source_id: 'operator_confirmed_usage_guidance', entry_key: 'opc:standard:brown-single' }],
			exception_knowledge_ids: [],
		});
		expect(body.request_id).toMatch(/^pol-/);
		expect(await screen.findByLabelText('policy-message')).toBeTruthy();
	});

	it('is read-only without validation permission', async () => {
		const api = makeApi();
		render(<ReviewKnowledgePolicySection apiBaseUrl="/api" roleProtectedGet={api.get as any} roleProtectedPost={api.post as any} canValidate={false} />);
		expect(await screen.findByLabelText('policy-readonly')).toBeTruthy();
	});

	it('is read-only for an admin while the policy write switch is off', async () => {
		const api = makeApi(false);
		render(<ReviewKnowledgePolicySection apiBaseUrl="/api" roleProtectedGet={api.get as any} roleProtectedPost={api.post as any} canValidate />);
		fireEvent.click(await screen.findByLabelText('policy-card-D01'));
		await screen.findByLabelText('policy-decision-form');
		expect(screen.getByLabelText('policy-readonly')).toBeTruthy();
		expect((screen.getByLabelText('policy-save') as HTMLButtonElement).disabled).toBe(true);
		expect(api.post).not.toHaveBeenCalled();
	});

	it('shows the unresolved scope and keeps save disabled for a held question', async () => {
		const hold = { code: 'POLICY_SCOPE_UNRESOLVED', approved: '기본 배합 비율 3:7', unresolved: '비율과 결과 색상이 한 문장', not_approved: '결과 색상 보장' };
		const api = makeApi();
		api.get.mockImplementation(async (url: string) =>
			url.endsWith('/policy-questions')
				? { data: { available: true, artifact_version: 'v1', pending_count: 1, counts: { PENDING: 1 }, cards: [{ ...CARD, guide_conflict: false, registration_hold: hold }], auto_rules: [], policy_write_enabled: true } }
				: ({ data: { ...DETAIL, guide_conflict: false, registration_hold: hold } } as any),
		);
		render(<ReviewKnowledgePolicySection apiBaseUrl="/api" roleProtectedGet={api.get as any} roleProtectedPost={api.post as any} canValidate />);
		expect(await screen.findByText(/등록 보류/)).toBeTruthy();
		fireEvent.click(screen.getByLabelText('policy-card-D01'));
		const notice = await screen.findByLabelText('policy-registration-hold');
		expect(notice.textContent).toContain('결과 색상 보장');
		fireEvent.click(screen.getByLabelText('policy-decision-HUMAN_SUPPLEMENT'));
		fireEvent.change(screen.getByLabelText('policy-decision-text'), { target: { value: '보충 설명으로 인정합니다' } });
		fireEvent.change(screen.getByLabelText('policy-note'), { target: { value: '책임자 결정 범위' } });
		expect((screen.getByLabelText('policy-save') as HTMLButtonElement).disabled).toBe(true);
		expect(api.post).not.toHaveBeenCalled();
		expect(screen.queryByLabelText('policy-load-prepared')).toBeNull();
	});

	const PREPARED_PAYLOAD = {
		request_id: 'owner-d12-20261025-human-supplement-v1',
		question_id: 'D01',
		question_sha256: 'q-sha',
		supersedes_record_id: 'ROOT',
		decision: 'GUIDE_STANDARD',
		decision_text: '레드 후 브라운은 당일에도 되고 다음날에도 된다.',
		note: '책임자 결정 원문 그대로 등록. 다른 간격의 승인 아님.',
		products: ['HENNA'],
		issue_ids: ['I02'],
		condition_key: 'unconditional',
		evidence: [{ source_id: 'operator_confirmed_usage_guidance', entry_key: 'opc:standard:brown-single' }],
		exception_knowledge_ids: ['rrk:naver_review:4877886386'],
	};

	function makePreparedApi(policyWriteEnabled: boolean, prepared: Record<string, unknown>) {
		const api = makeApi(policyWriteEnabled);
		const base = api.get.getMockImplementation()!;
		api.get.mockImplementation(async (url: string) => (url.endsWith('/prepared-decision') ? ({ data: prepared } as any) : base(url)));
		return api;
	}

	const PREPARED_VIEW = {
		registered: false,
		payload: PREPARED_PAYLOAD,
		preview: { applications: { APPLIES: 33, EXCEPTION: 29, OUT_OF_SCOPE_PRODUCT: 1 }, member_count: 63, exception_count: 29 },
		owner_decision: { decided_on: '2026-10-25', scope: PREPARED_PAYLOAD.decision_text, not_included: '다른 간격의 승인 아님.', evidence_note: '책임자 진술' },
	};

	it('loads a prepared decision without saving, locks the fields and submits the exact payload', async () => {
		const api = makePreparedApi(true, PREPARED_VIEW);
		render(<ReviewKnowledgePolicySection apiBaseUrl="/api" roleProtectedGet={api.get as any} roleProtectedPost={api.post as any} canValidate />);
		fireEvent.click(await screen.findByLabelText('policy-card-D01'));
		fireEvent.click(await screen.findByLabelText('policy-load-prepared'));
		const panel = await screen.findByLabelText('policy-prepared');
		expect(api.get).toHaveBeenCalledWith('/api/reviews/reply-knowledge/policy-questions/D01/prepared-decision');
		expect(api.post).not.toHaveBeenCalled();
		expect(screen.getByLabelText('policy-prepared-preview').textContent).toContain('적용 0033건 · 예외 0029건 · 제품 범위 밖 0001건');
		expect(panel.textContent).toContain('owner-d12-20261025-human-supplement-v1');
		expect((screen.getByLabelText('policy-decision-text') as HTMLInputElement).value).toBe(PREPARED_PAYLOAD.decision_text);
		expect(screen.getByLabelText('policy-decision-text').matches(':disabled')).toBe(true);
		expect(screen.getByLabelText('policy-product-HENNA').matches(':disabled')).toBe(true);
		fireEvent.click(screen.getByLabelText('policy-save'));
		await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
		const [, body] = api.post.mock.calls[0] as unknown as [string, Record<string, any>];
		expect(body).toEqual(PREPARED_PAYLOAD);
	});

	it('keeps save disabled after loading while the policy write switch is off, and cancel clears the form', async () => {
		const api = makePreparedApi(false, PREPARED_VIEW);
		render(<ReviewKnowledgePolicySection apiBaseUrl="/api" roleProtectedGet={api.get as any} roleProtectedPost={api.post as any} canValidate />);
		fireEvent.click(await screen.findByLabelText('policy-card-D01'));
		fireEvent.click(await screen.findByLabelText('policy-load-prepared'));
		await screen.findByLabelText('policy-prepared');
		expect((screen.getByLabelText('policy-save') as HTMLButtonElement).disabled).toBe(true);
		fireEvent.click(screen.getByLabelText('policy-prepared-cancel'));
		expect(screen.queryByLabelText('policy-prepared')).toBeNull();
		expect((screen.getByLabelText('policy-decision-text') as HTMLInputElement).value).toBe('');
		expect(api.post).not.toHaveBeenCalled();
	});

	it('reports an already registered prepared decision and a stale one without filling the form', async () => {
		const api = makePreparedApi(true, { registered: true, payload: null, policy_decision: { decision_id: 'dec-1', created_at: '2026-10-28' } });
		render(<ReviewKnowledgePolicySection apiBaseUrl="/api" roleProtectedGet={api.get as any} roleProtectedPost={api.post as any} canValidate />);
		fireEvent.click(await screen.findByLabelText('policy-card-D01'));
		fireEvent.click(await screen.findByLabelText('policy-load-prepared'));
		expect((await screen.findByLabelText('policy-prepared-registered')).textContent).toContain('dec-1');
		expect(screen.queryByLabelText('policy-prepared')).toBeNull();

		const base = api.get.getMockImplementation()!;
		api.get.mockImplementation(async (url: string) => {
			if (url.endsWith('/prepared-decision')) throw { response: { status: 409, data: { detail: 'POLICY_PREPARED_REPLIES_CHANGED' } } };
			return base(url);
		});
		fireEvent.click(screen.getByLabelText('policy-load-prepared'));
		expect((await screen.findByLabelText('policy-message')).textContent).toContain('연결 답글이 바뀌어');
		expect(api.post).not.toHaveBeenCalled();
	});
});
