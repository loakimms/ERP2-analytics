import { describe, expect, it } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import { changeWithAct, clickWithAct, mockedAxios, registerReviewAnalysisTestLifecycle, renderReviewAnalysisView } from './ReviewAnalysisView.testUtils';

const APPROVED_ITEM = {
	review_key: 'naver_review:approved-hold',
	product_url: 'https://smartstore.naver.com/testmall/products/1001',
	product_title: '헤나 샴푸',
	review_written_at: '2026-10-18',
	rating: 4,
	review_text: '눈주위에 거품만 묻어도 따끔거려요.',
	reviewer_masked_id: 'eye****',
	reply_status: 'approved',
	reply_status_label: '승인',
	draft_id: 'draft-approved-hold',
	draft_status: 'approved',
	draft_text: '사용 중 불편함이 계속된다면 사용을 중단하시고 피부 상태를 확인해보시는 것을 권장드립니다.',
	can_copy: true,
	style_level: 3,
	style_controls: {},
};

function mockGets() {
	(mockedAxios.get as any).mockImplementation((url: string) => {
		const u = String(url || '');
		if (u.includes('/search-rank/tracked')) return Promise.resolve({ data: [] });
		if (u.includes('/reviews/reply-style/preset-recommendations')) {
			return Promise.resolve({ data: { ok: true, product_url: null, corpus_examples: 0, recommended_fields: [], presets: [] } });
		}
		if (u.includes('/reviews/reply-style/corpus-summary')) {
			return Promise.resolve({ data: { ok: true, total_examples: 0, source_counts: {}, review_type_counts: {}, duplicate_examples: 0, product_count: 0 } });
		}
		if (u.includes('/reviews/workbench')) {
			return Promise.resolve({
				data: {
					ok: true,
					date_from: '2026-06-01',
					date_to: '2026-10-23',
					product_url: null,
					dashboard: { total_reviews: 1, new_reviews: 0, completed_count: 0, enrichment_target_count: 0, unreplied_count: 1, draft_pending_count: 0, approved_count: 1, rejected_count: 0 },
					items: [APPROVED_ITEM],
				},
			});
		}
		return Promise.resolve({ data: {} });
	});
}

describe('ReviewAnalysisView 승인 초안 반려', () => {
	registerReviewAnalysisTestLifecycle();

	it('게시 전 승인 초안을 반려하면 반려 저장 후 반려 반영 재작성을 요청하고 창을 닫는다', async () => {
		const calls: Array<{ url: string; body: any }> = [];
		(mockedAxios.post as any).mockImplementation((url: string, body?: any) => {
			const u = String(url || '');
			calls.push({ url: u, body });
			if (u.includes('/reviews/reply-drafts/status')) return Promise.resolve({ data: { ok: true, draft_id: body?.draft_id, status: 'rejected' } });
			if (u.includes('/reviews/reply-drafts/rewrite-from-rejection')) {
				return Promise.resolve({ data: { ok: true, review_key: APPROVED_ITEM.review_key, draft_id: 'draft-new', status: 'generated', draft_text: '새 초안' } });
			}
			return Promise.resolve({ data: {} });
		});
		mockGets();
		await renderReviewAnalysisView();

		await clickWithAct(await screen.findByLabelText(`draft-reject-${APPROVED_ITEM.review_key}`));
		const dialog = await screen.findByRole('dialog', { name: '반려 사유 입력' });
		await changeWithAct(within(dialog).getByLabelText('반려 사유 입력값'), { target: { value: '따가움이 있으면 즉시 사용을 중단하고 증상이 계속되면 전문의 상담 안내' } });
		await clickWithAct(within(dialog).getByRole('button', { name: '저장+새로작성' }));

		await waitFor(() => expect(screen.queryByRole('dialog', { name: '반려 사유 입력' })).toBeNull());
		const statusCall = calls.find((one) => one.url.includes('/reviews/reply-drafts/status'));
		expect(statusCall?.body).toMatchObject({ draft_id: 'draft-approved-hold', status: 'rejected' });
		expect(calls.some((one) => one.url.includes('/reviews/reply-drafts/rewrite-from-rejection'))).toBe(true);
	}, 20_000);

	it('반려 저장이 실패하면 오류를 반려 창 안에 표시하고 재작성은 요청하지 않는다', async () => {
		const calls: string[] = [];
		(mockedAxios.post as any).mockImplementation((url: string) => {
			const u = String(url || '');
			calls.push(u);
			if (u.includes('/reviews/reply-drafts/status')) {
				return Promise.reject({ response: { status: 409, data: { detail: 'draft_status_transition_not_allowed' } } });
			}
			return Promise.resolve({ data: {} });
		});
		mockGets();
		await renderReviewAnalysisView();

		await clickWithAct(await screen.findByLabelText(`draft-reject-${APPROVED_ITEM.review_key}`));
		const dialog = await screen.findByRole('dialog', { name: '반려 사유 입력' });
		await changeWithAct(within(dialog).getByLabelText('반려 사유 입력값'), { target: { value: '안전 안내 수정' } });
		await clickWithAct(within(dialog).getByRole('button', { name: '저장+새로작성' }));

		const alert = await within(dialog).findByRole('alert', { name: '반려 저장 오류' });
		expect(alert.textContent).toContain('반려할 수 없습니다');
		expect(screen.getByRole('dialog', { name: '반려 사유 입력' })).toBeTruthy();
		expect(calls.some((one) => one.includes('/reviews/reply-drafts/rewrite-from-rejection'))).toBe(false);
	}, 20_000);
});
