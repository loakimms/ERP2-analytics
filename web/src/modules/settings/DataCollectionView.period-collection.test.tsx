import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import axios from 'axios';
import { MemoryRouter } from 'react-router-dom';
import { DataCollectionView } from './DataCollectionView';

vi.mock('axios', () => ({
	default: {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
	},
}));

vi.mock('../auth/AuthProvider', () => ({
	useMaybeAuth: () => ({
		getIdToken: vi.fn().mockResolvedValue(null),
	}),
}));

const baseTask = {
	domain: 'purchase',
	source_type: 'host_cdp',
	provider: 'smartstore_center_cdp',
	preferred_runtime: 'collector_pc',
	fallback_runtime: null,
	requires_installed_collector: true,
	enabled: true,
	schedule_enabled: false,
	schedule_time: null,
	runnable: true,
	supports_retry_incomplete: false,
	latest_job: null,
	latest_success_job: null,
};

const purchaseLatestJob = {
	job_id: 'cj_purchase_latest',
	task_id: 'purchase_keywords',
	status: 'PARTIAL',
	date_from: '2026-11-09',
	date_to: '2026-11-10',
	detail: {
		db_persistence: {
			rows_by_table: { naver_smartstore_search_query_daily: 12, naver_smartstore_search_query_product_daily: 0 },
		},
	},
};

const purchaseQueryBasis = [
	{
		table: 'naver_smartstore_search_query_daily',
		rows: 449,
		min_date: '2026-10-30',
		max_date: '2026-12-05',
		auto: { rows: 437, min_date: '2026-10-30', max_date: '2026-12-05' },
		upload: { rows: 12, min_date: '2026-11-09', max_date: '2026-11-09' },
		before_window: { date_from: '2026-06-10', date_to: '2026-10-29', total_days: 142, held_days: 0, missing_days: 142 },
		last_run: null,
	},
	{
		table: 'naver_smartstore_search_query_product_daily',
		rows: 14945,
		min_date: '2026-06-10',
		max_date: '2026-12-06',
		auto: null,
		upload: { rows: 14945, min_date: '2026-06-10', max_date: '2026-12-06' },
		before_window: { date_from: '2026-06-10', date_to: '2026-10-29', total_days: 142, held_days: 142, missing_days: 0 },
		last_run: null,
	},
];

const purchaseQueryBasisWithFailure = purchaseQueryBasis.map((s) =>
	s.table === 'naver_smartstore_search_query_product_daily'
		? {
				...s,
				last_run: {
					job_id: 'job_m3',
					finished_at: '2026-12-08T05:40:00+00:00',
					status: 'PARTIAL',
					succeeded_days: 0,
					failed_days: 2,
					failed_dates: ['2026-11-09', '2026-11-10'],
					saved_rows: 0,
					last_date: null,
				},
			}
		: {
				...s,
				last_run: {
					job_id: 'job_m3',
					finished_at: '2026-12-08T05:40:00+00:00',
					status: 'PARTIAL',
					succeeded_days: 1,
					failed_days: 0,
					failed_dates: [],
					saved_rows: 15,
					last_date: '2026-12-06',
				},
			},
);

function mockCollectionApis(
	opts: { purchaseLatestJob?: boolean; purchaseBasis?: boolean; purchaseNoPending?: boolean; purchaseBasisFailure?: boolean } = {},
) {
	const tasks = [
		{
			...baseTask,
			task_id: 'purchase_keywords',
			label: '구매 키워드',
			target_tables: ['naver_smartstore_search_query_daily', 'naver_smartstore_search_query_product_daily'],
			pending_collection: opts.purchaseNoPending
				? { date_from: '2026-10-30', date_to: '2026-11-10', missing_date_count: 0, has_pending: false }
				: {
						date_from: '2026-11-09',
						date_to: '2026-11-10',
						missing_date_count: 2,
						missing_segments: [['2026-11-09', '2026-11-10']],
						missing_dates_by_table: { naver_smartstore_search_query_product_daily: ['2026-11-09', '2026-11-10'] },
						has_pending: true,
					},
			latest_job: opts.purchaseLatestJob ? purchaseLatestJob : null,
			purchase_query_basis: opts.purchaseBasisFailure ? purchaseQueryBasisWithFailure : opts.purchaseBasis ? purchaseQueryBasis : null,
		},
		{
			...baseTask,
			domain: 'visit',
			task_id: 'store_visit_path',
			label: '스토어 방문 경로',
			target_tables: ['naver_smartstore_visit_path_daily'],
			pending_collection: {
				date_from: '2026-11-10',
				date_to: '2026-11-11',
				missing_date_count: 2,
				missing_segments: [['2026-11-10', '2026-11-11']],
				has_pending: true,
			},
		},
	];

	(axios.get as any).mockImplementation((url: string) => {
		if (url.includes('/collection/tasks/ad_rank_diagnosis_cdp/retry-preview')) {
			return Promise.resolve({ data: {} });
		}
		if (url.includes('/collection/tasks')) {
			return Promise.resolve({ data: { ok: true, tasks, coverage: {} } });
		}
		if (url.includes('/collection/jobs')) {
			return Promise.resolve({ data: { ok: true, jobs: [] } });
		}
		if (url.includes('/search-rank/page-metrics/local-collector/events')) {
			return Promise.resolve({ data: { ok: true, events: [] } });
		}
		if (url.includes('/network-info')) {
			return Promise.resolve({ data: { ok: true } });
		}
		return Promise.resolve({ data: {} });
	});
	(axios.post as any).mockResolvedValue({ data: { ok: true, result: { queued: false, reason: 'test' } } });
}

describe('DataCollectionView period collection contracts', () => {
	beforeEach(() => {
		vi.useFakeTimers({ toFake: ['Date'] });
		vi.setSystemTime(new Date('2026-11-12T12:00:00+09:00'));
		vi.clearAllMocks();
		window.localStorage.clear();
		(globalThis.fetch as any) = vi.fn(async (url: string) => {
			if (url.includes('/collector/background/status')) {
				return new Response(JSON.stringify({ running: false, state: 'STOPPED' }), { status: 200 });
			}
			return new Response(
				JSON.stringify({
					ok: true,
					agentVersion: '2026.11.13-nas-self-update',
					agentManageNo: '20261113-1322',
					collectorVersion: '2026.11.13-nas-self-update',
					collectorManageNo: '20261113-1322',
				}),
				{ status: 200 },
			);
		});
		mockCollectionApis();
	});

	afterEach(() => {
		vi.useRealTimers();
	});

	it('구매키워드 기간 수집은 누락 날짜만 수집으로 고정하고 기간 payload를 보낸다', async () => {
		render(
			<MemoryRouter>
				<DataCollectionView apiBaseUrl="http://localhost:5189" />
			</MemoryRouter>,
		);

		await waitFor(() => expect(screen.getAllByTestId('collection-task-card').length).toBeGreaterThan(0));
		const purchaseCard = screen.getAllByTestId('collection-task-card').find((card) => card.getAttribute('data-task-id') === 'purchase_keywords');
		expect(purchaseCard).toBeTruthy();
		const card = purchaseCard as HTMLElement;
		expect(within(card).getByText('누락 날짜만 수집(고정)')).toBeTruthy();

		fireEvent.click(within(card).getByTestId('purchase-query-run-range'));

		await waitFor(() => expect((axios.post as any).mock.calls.length).toBeGreaterThan(0));
		const call = (axios.post as any).mock.calls.find((one: any[]) => String(one[0]).includes('/collection/tasks/purchase_keywords/run'));
		expect(call).toBeTruthy();
		expect(call[1]).toMatchObject({
			mode: 'manual',
			force: false,
			date_from: '2026-11-09',
			date_to: '2026-11-10',
		});
	});

	it('구매키워드 카드는 검색어/경로·검색어/채널상품 기준별 저장 건수와 누락 날짜를 나눠 보여 준다', async () => {
		mockCollectionApis({ purchaseLatestJob: true });
		render(
			<MemoryRouter>
				<DataCollectionView apiBaseUrl="http://localhost:5189" />
			</MemoryRouter>,
		);

		await waitFor(() => expect(screen.getAllByTestId('collection-task-card').length).toBeGreaterThan(0));
		const card = screen.getAllByTestId('collection-task-card').find((one) => one.getAttribute('data-task-id') === 'purchase_keywords') as HTMLElement;
		expect(card).toBeTruthy();
		expect(within(card).getByTestId('purchase-query-basis-rows').textContent).toBe('기준별 저장: 검색어/경로 12건 · 검색어/채널상품 미저장');
		expect(card.textContent).toContain('(검색어/경로 완료 · 검색어/채널상품 2일)');
		expect(card.textContent).toContain('검색어/경로와 검색어/채널상품은 날짜마다 따로 확인해 비어 있는 기준만 받습니다.');
		expect(card.textContent).toContain('비어 있는 날짜가 이어지면 최대 60일씩 묶어 한 번에 받습니다.');
	});

	it('구매키워드 카드 앞면에 두 기준 상태를 접지 않고 각각 한 줄로 보여 주며, 엑셀 자료를 자동 수집으로 표시하지 않는다', async () => {
		mockCollectionApis({ purchaseBasis: true, purchaseNoPending: true });
		render(
			<MemoryRouter>
				<DataCollectionView apiBaseUrl="http://localhost:5189" />
			</MemoryRouter>,
		);

		await waitFor(() => expect(screen.getAllByTestId('collection-task-card').length).toBeGreaterThan(0));
		const card = screen.getAllByTestId('collection-task-card').find((one) => one.getAttribute('data-task-id') === 'purchase_keywords') as HTMLElement;
		const lines = within(card).getAllByTestId('purchase-query-basis-line');
		expect(lines).toHaveLength(2);
		expect(lines.every((line) => !line.closest('details'))).toBe(true);
		expect(within(card).getAllByText('Collector 작업 생성')).toHaveLength(1);

		const path = lines.find((line) => line.getAttribute('data-basis-table') === 'naver_smartstore_search_query_daily') as HTMLElement;
		expect(path.textContent).toContain('검색어/경로');
		expect(path.textContent).toContain('자동 수집 정상');
		expect(path.textContent).toContain('DB 보유 기간: 2026-10-30 ~ 2026-12-05 · 449건');
		expect(path.textContent).toContain('추가 수집 필요: 0일');
		expect(path.textContent).toContain('이전 기간 미보유: 142일 (2026-06-10 ~ 2026-10-29, 자동 수집 범위 외)');
		expect(path.textContent).toContain('마지막 자동 수집: 최근 기준일 2026-12-05 · 누적 437건');
		expect(path.textContent).toContain('엑셀·수동 업로드: 12건 · 2026-11-09');

		const product = lines.find((line) => line.getAttribute('data-basis-table') === 'naver_smartstore_search_query_product_daily') as HTMLElement;
		expect(product.textContent).toContain('검색어/채널상품');
		expect(product.textContent).toContain('자료 확보 완료');
		expect(product.textContent).toContain('DB 보유 기간: 2026-06-10 ~ 2026-12-06 · 14,945건');
		expect(product.textContent).toContain('마지막 자동 수집: 기록 없음 (신규 자동 수집 확인 전)');
		expect(product.textContent).toContain('엑셀·수동 업로드: 14,945건 · 2026-06-10 ~ 2026-12-06');
		expect(product.textContent).not.toContain('자동 수집 정상');
		expect(product.textContent).not.toContain('이전 기간 미보유');
		expect(product.textContent).not.toContain('자료 없음');
		expect(within(card).getByTestId('purchase-query-next-target').textContent).toBe('다음 수집 대상: 없음 (두 기준 모두 확보)');
	});

	it('구매키워드 카드 앞면은 최근 자동 수집에서 실패한 기준만 실패로 표시하고, 성공한 기준은 저장 건수를 보여 준다', async () => {
		mockCollectionApis({ purchaseBasisFailure: true });
		render(
			<MemoryRouter>
				<DataCollectionView apiBaseUrl="http://localhost:5189" />
			</MemoryRouter>,
		);

		await waitFor(() => expect(screen.getAllByTestId('collection-task-card').length).toBeGreaterThan(0));
		const card = screen.getAllByTestId('collection-task-card').find((one) => one.getAttribute('data-task-id') === 'purchase_keywords') as HTMLElement;
		const lines = within(card).getAllByTestId('purchase-query-basis-line');
		const path = lines.find((line) => line.getAttribute('data-basis-table') === 'naver_smartstore_search_query_daily') as HTMLElement;
		const product = lines.find((line) => line.getAttribute('data-basis-table') === 'naver_smartstore_search_query_product_daily') as HTMLElement;
		expect(path.textContent).toContain('자동 수집 정상');
		expect(path.textContent).toContain('마지막 자동 수집: 2026-12-08 실행 · 성공 1일 · 실패 0일 · 15건 저장');
		expect(product.textContent).toContain('2일 미수집 · 최근 실패 2일');
		expect(product.textContent).toContain('마지막 자동 수집: 2026-12-08 실행 · 성공 0일 · 실패 2일 · 0건 저장');
		expect(within(card).getByTestId('purchase-query-next-target').textContent).toBe('다음 수집 대상: 검색어/채널상품 2일');
	});

	it('구매키워드 카드 앞면 기준별 줄은 미수집 날짜를 기준별로 따로 표시한다', async () => {
		mockCollectionApis({ purchaseBasis: true });
		render(
			<MemoryRouter>
				<DataCollectionView apiBaseUrl="http://localhost:5189" />
			</MemoryRouter>,
		);

		await waitFor(() => expect(screen.getAllByTestId('collection-task-card').length).toBeGreaterThan(0));
		const card = screen.getAllByTestId('collection-task-card').find((one) => one.getAttribute('data-task-id') === 'purchase_keywords') as HTMLElement;
		const lines = within(card).getAllByTestId('purchase-query-basis-line');
		const path = lines.find((line) => line.getAttribute('data-basis-table') === 'naver_smartstore_search_query_daily') as HTMLElement;
		const product = lines.find((line) => line.getAttribute('data-basis-table') === 'naver_smartstore_search_query_product_daily') as HTMLElement;
		expect(path.textContent).toContain('추가 수집 필요: 0일');
		expect(product.textContent).toContain('2일 미수집');
		expect(product.textContent).toContain('추가 수집 필요: 2일 (2026-11-09 ~ 2026-11-10)');
	});

	it('구매키워드 기간 수집 시작 후 Collector 진행 중에는 사용자가 선택한 기간을 유지한다', async () => {
		(axios.post as any).mockResolvedValueOnce({
			data: {
				ok: true,
				result: {
					collector_job: {
						job_id: 'pmc_purchase_query_range',
						status: 'QUEUED',
						date_from: '2026-11-06',
						date_to: '2026-11-08',
					},
				},
			},
		});

		render(
			<MemoryRouter>
				<DataCollectionView apiBaseUrl="http://localhost:5189" />
			</MemoryRouter>,
		);

		await waitFor(() => expect(screen.getAllByTestId('collection-task-card').length).toBeGreaterThan(0));
		const purchaseCard = screen.getAllByTestId('collection-task-card').find((card) => card.getAttribute('data-task-id') === 'purchase_keywords');
		expect(purchaseCard).toBeTruthy();
		const card = purchaseCard as HTMLElement;
		const fromInput = within(card).getByTestId('purchase-query-from') as HTMLInputElement;
		const toInput = within(card).getByTestId('purchase-query-to') as HTMLInputElement;

		fireEvent.change(fromInput, { target: { value: '2026-11-06' } });
		fireEvent.change(toInput, { target: { value: '2026-11-08' } });
		fireEvent.click(within(card).getByTestId('purchase-query-run-range'));

		await waitFor(() => expect((axios.post as any).mock.calls.length).toBeGreaterThan(0));
		await waitFor(() => {
			expect(fromInput.value).toBe('2026-11-06');
			expect(toInput.value).toBe('2026-11-08');
		});
	});

	it('스토어 방문 경로는 구매키워드 날짜 정책과 분리되어 기간 payload를 보낸다', async () => {
		render(
			<MemoryRouter>
				<DataCollectionView apiBaseUrl="http://localhost:5189" />
			</MemoryRouter>,
		);

		await waitFor(() => expect(screen.getAllByTestId('collection-task-card').length).toBeGreaterThan(0));
		const visitCard = screen.getAllByTestId('collection-task-card').find((card) => card.getAttribute('data-task-id') === 'store_visit_path');
		expect(visitCard).toBeTruthy();
		const card = visitCard as HTMLElement;
		const toInput = within(card).getByTestId('store-visit-to') as HTMLInputElement;
		expect(toInput.value).toBe('2026-11-11');
		expect(toInput.value).toBe('2026-11-11');

		fireEvent.click(within(card).getByTestId('store-visit-run-range'));

		await waitFor(() => expect((axios.post as any).mock.calls.length).toBeGreaterThan(0));
		const call = (axios.post as any).mock.calls.find((one: any[]) => String(one[0]).includes('/collection/tasks/store_visit_path/run'));
		expect(call).toBeTruthy();
		expect(call[1]).toMatchObject({
			mode: 'manual',
			force: false,
			date_from: '2026-11-11',
			date_to: '2026-11-11',
		});
	});
});

