import { describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import {
	clickWithAct,
	makeJwt,
	mockedAxios,
	registerReviewAnalysisTestLifecycle,
	renderReviewAnalysisView,
	useMaybeAuthMock,
} from './ReviewAnalysisView.testUtils';

type Scenario = { backfillCount: number; aiHoldCount: number };

function setupMocks({ backfillCount, aiHoldCount }: Scenario) {
	const axiosAny = mockedAxios;
	const startBodies: any[] = [];
	const workbenchFilters: string[] = [];
	useMaybeAuthMock.mockReturnValue({
		loading: false,
		user: { uid: 'superadmin-1', email: 'superadmin@test.com' },
		error: null,
		signIn: vi.fn(),
		signOut: vi.fn(),
		getIdToken: vi.fn(async () => makeJwt({ roles: ['superadmin'] })),
	} as any);

	(axiosAny.post as any).mockImplementation((url: string, body?: any) => {
		const u = String(url || '');
		if (u.includes('/reviews/reply-bulk-stage/start')) {
			startBodies.push(body);
			return Promise.resolve({
				data: {
					ok: true,
					scheduled: false,
					stage: body?.stage,
					status: 'SUCCESS',
					filtered_total: 5087,
					pending_targets: 0,
					processed: 0,
					succeeded: 0,
					failed: 0,
					skipped: 0,
					detail: '작업이 완료되었습니다.',
				},
			});
		}
		return Promise.resolve({ data: {} });
	});

	(axiosAny.get as any).mockImplementation((url: string, config?: any) => {
		const u = String(url || '');
		if (u.includes('/search-rank/tracked')) return Promise.resolve({ data: [] });
		if (u.includes('/reviews/reply-style/preset-recommendations')) {
			return Promise.resolve({ data: { ok: true, product_url: null, corpus_examples: 0, recommended_fields: [], presets: [] } });
		}
		if (u.includes('/reviews/reply-style/corpus-summary')) {
			return Promise.resolve({ data: { ok: true, total_examples: 0, source_counts: {}, review_type_counts: {}, duplicate_examples: 0, product_count: 0 } });
		}
		if (u.includes('/reviews/reply-backfill/status')) {
			return Promise.resolve({ data: { ok: true, scheduled: false, status: 'SUCCESS', pending_targets: 0, processed: 0, collected: 0, failed: 0, skipped: 0 } });
		}
		if (u.includes('/reviews/reply-bulk-stage/preview')) {
			return Promise.resolve({
				data: {
					ok: true,
					filtered_total: 5087,
					filter_summary: '현재 필터 기준 리뷰 5087건',
					generate_count: 47,
					ai_review_count: 0,
					ai_recheck_count: aiHoldCount,
					approve_count: 0,
					reject_count: 0,
					submit_count: 277,
					backfill_count: backfillCount,
					seller_recheck_count: 277,
				},
			});
		}
		if (u.includes('/reviews/reply-bulk-stage/status')) {
			return Promise.resolve({ data: { ok: true, scheduled: false, status: 'IDLE', filtered_total: 0, pending_targets: 0, processed: 0, succeeded: 0, failed: 0, skipped: 0 } });
		}
		if (u.includes('/reviews/workbench')) {
			workbenchFilters.push(String(config?.params?.status_filter || ''));
			return Promise.resolve({
				data: {
					ok: true,
					date_from: '2026-06-01',
					date_to: '2026-10-23',
					product_url: null,
					dashboard: {
						total_reviews: 5087,
						new_reviews: 0,
						completed_count: 4753,
						enrichment_target_count: backfillCount,
						unreplied_count: 0,
						draft_pending_count: 0,
						unwritten_count: 47,
						ai_review_hold_count: aiHoldCount,
						approval_waiting_count: 0,
						approved_count: 277,
						posted_count: 4753,
						rejected_count: 0,
					},
					items: [],
				},
			});
		}
		return Promise.resolve({ data: {} });
	});
	return { startBodies, workbenchFilters };
}

const stageRowTexts = () =>
	Array.from(screen.getByRole('group', { name: '슈퍼관리자 일괄 단계 버튼' }).querySelectorAll('button')).map((one) => one.textContent || '');

describe('ReviewAnalysisView AI 자동화 중심 일괄 단계 화면', () => {
	registerReviewAnalysisTestLifecycle();

	it('게시 전 판매자센터 재확인과 0건인 답글 본문 보강을 숨기고, 일상 단계와 AI 보류·승인·게시 집계를 유지한다', async () => {
		const { startBodies } = setupMocks({ backfillCount: 0, aiHoldCount: 3 });
		await renderReviewAnalysisView();

		await waitFor(() => expect(stageRowTexts()).toContain('승인 답글 자동 게시 277건'));
		expect(stageRowTexts()).toEqual([
			'미작성 초안 생성 47건',
			'AI 검증 0건',
			'AI 보류/불가 재검증 3건',
			'승인대기 일괄 승인 0건',
			'검토대기 일괄 반려 0건',
			'승인 답글 자동 게시 277건',
		]);
		expect(screen.queryByRole('button', { name: '슈퍼관리자 일괄 단계 게시 전 판매자센터 재확인' })).toBeNull();
		expect(screen.queryByRole('button', { name: '게시 전 판매자센터 재확인 대상 보기' })).toBeNull();
		expect(screen.queryByRole('button', { name: '슈퍼관리자 일괄 단계 답글 본문 보강' })).toBeNull();
		expect(screen.queryByRole('button', { name: '답글 본문 보강 대상 보기' })).toBeNull();
		expect(screen.queryByRole('group', { name: '관리자 예외 처리' })).toBeNull();

		const submit = screen.getByRole('button', { name: '슈퍼관리자 일괄 단계 승인 답글 자동 게시' });
		expect(submit.getAttribute('title')).toContain('게시 직전');
		expect((submit as HTMLButtonElement).disabled).toBe(false);

		const holdCard = screen.getByLabelText('사람 검토 필요 AI 보류');
		expect(holdCard.textContent).toContain('AI 검증 보류/불가 · 사람 검토 필요');
		expect(holdCard.textContent).toContain('3건');
		expect(holdCard.getAttribute('style') || '').toContain('border-color');
		expect(screen.getByText('AI 검증 보류/불가 3건')).toBeTruthy();
		const approvedCard = screen.getByText('승인 완료', { selector: '.review-analysis-stat-label' }).parentElement as HTMLElement;
		expect(approvedCard.textContent).toContain('277건');
		const postedCard = screen.getByText('게시 완료', { selector: '.review-analysis-stat-label' }).parentElement as HTMLElement;
		expect(postedCard.textContent).toContain('4753건');

		await clickWithAct(submit);
		await waitFor(() => expect(startBodies.map((one) => one?.stage)).toEqual(['submit']));
	}, 20_000);

	it('답글 본문 보강 대상이 1건 이상이면 관리자 예외 처리 줄에 정확한 건수와 대상 보기를 표시한다', async () => {
		const { startBodies, workbenchFilters } = setupMocks({ backfillCount: 2, aiHoldCount: 0 });
		await renderReviewAnalysisView();

		const exceptionRow = await screen.findByRole('group', { name: '관리자 예외 처리' });
		const backfill = within(exceptionRow).getByRole('button', { name: '슈퍼관리자 일괄 단계 답글 본문 보강' });
		await waitFor(() => expect(backfill.textContent).toBe('답글 본문 보강 2건'));
		expect((backfill as HTMLButtonElement).disabled).toBe(false);
		expect(backfill.getAttribute('title')).toContain('관리자 예외 처리');
		expect(stageRowTexts().some((text) => text.startsWith('답글 본문 보강'))).toBe(false);
		expect(screen.queryByRole('button', { name: '슈퍼관리자 일괄 단계 게시 전 판매자센터 재확인' })).toBeNull();

		const holdCard = screen.getByLabelText('사람 검토 필요 AI 보류');
		expect(holdCard.getAttribute('style') || '').not.toContain('border-color');

		await clickWithAct(within(exceptionRow).getByRole('button', { name: '답글 본문 보강 대상 보기' }));
		await waitFor(() => expect(workbenchFilters).toContain('enrichment_target'));

		await clickWithAct(backfill);
		await waitFor(() => expect(startBodies.map((one) => one?.stage)).toEqual(['backfill']));
	}, 20_000);
});
