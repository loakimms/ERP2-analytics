import { screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { flushReactEffects, mockedAxios, registerAppShellTestLifecycle, renderAppShell } from './AppShell.testUtils';

registerAppShellTestLifecycle();

describe('AppShell commerce routes', () => {
	it('메뉴2(키워드 분석) - 구매 키워드 분석 경로에서는 구매 키워드 분석 화면을 렌더링한다', async () => {
		const axiosAny = mockedAxios;
		axiosAny.post.mockResolvedValue({ data: {} });
		axiosAny.get.mockImplementation((url: string, config?: any) => {
			if (String(url).includes('/purchase/keywords/query/dashboard')) {
				return Promise.resolve({
					data: {
						ok: true,
						from: '2026-01-01',
						to: '2026-01-01',
						store_id: 'default',
						source_used: 'smartstore_query_cdp',
						data_contract: 'store_search_query_performance_without_product_id',
						totals: { visit_count: 0, payment_count: 0, conversion_rate: null, sales_amount_gross: 0, payment_unit_price: null },
						keywords: [],
					},
				});
			}
			if (String(url).includes('/purchase/keywords/query/daily')) {
				return Promise.resolve({
					data: {
						ok: true,
						from: '2026-01-01',
						to: '2026-01-01',
						store_id: 'default',
						source_used: 'smartstore_query_cdp',
						row_type: config?.params?.row_type ?? 'QUERY_DETAIL',
						total: 0,
						rows: [],
					},
				});
			}
			return Promise.resolve({ data: [] });
		});

		await renderAppShell('/analytics/performance/purchase-keywords');
		await flushReactEffects();

		expect((await screen.findAllByText('구매 키워드 분석')).length).toBeGreaterThan(0);
	});

	it('판매 분석 경로에서는 판매 분석 화면을 렌더링한다', async () => {
		const axiosAny = mockedAxios;
		axiosAny.post.mockResolvedValue({ data: {} });
		axiosAny.get.mockImplementation((url: string) => {
			if (String(url).includes('/sales/dashboard')) {
				return Promise.resolve({
					data: {
						ok: true,
						from: '2026-01-01',
						to: '2026-01-01',
						source_used: 'bizdata_product_detail',
						totals: { amount: 0, order_count: 0, quantity: 0 },
						daily: [],
						products: [],
					},
				});
			}
			if (String(url).includes('/sales/coverage')) {
				return Promise.resolve({
					data: {
						ok: true,
						from: '2026-01-01',
						to: '2026-01-01',
						source_used: 'commerce_orders',
						aggregate_days_count: 1,
						raw_days_count: 1,
						failed_days: [],
						missing_days: [],
						raw_only_days: [],
						pending_empty_days: [],
						confirmed_empty_days: [],
						items: [],
					},
				});
			}
			return Promise.resolve({ data: [] });
		});

		await renderAppShell('/analytics/sales/dashboard');
		await flushReactEffects();

		expect((await screen.findAllByText('판매 분석')).length).toBeGreaterThan(0);
	});

	it('판매 분석 유입 분석 경로에서는 기존 스토어 방문 경로 분석 화면을 렌더링한다', async () => {
		const axiosAny = mockedAxios;
		axiosAny.post.mockResolvedValue({ data: {} });
		axiosAny.get.mockResolvedValue({
			data: {
				ok: true,
				data_bounds: { min_date: '2026-10-01', max_date: '2026-10-02', collected_days: 2, last_saved_at: null },
				current: {
					date_from: '2026-10-01',
					date_to: '2026-10-02',
					days: 2,
					collected_days: 2,
					missing_dates: [],
					status: 'ok',
					daily_totals: [],
					rows: [],
				},
				compare: {
					date_from: '2026-09-29',
					date_to: '2026-09-30',
					days: 2,
					collected_days: 0,
					missing_dates: ['2026-09-29', '2026-09-30'],
					status: 'empty',
					daily_totals: [],
					rows: [],
				},
				collection: { enabled: true, schedule_enabled: false, schedule_time: null, next_run_at: null, latest_job: null, latest_success_job: null },
			},
		} as any);

		await renderAppShell('/analytics/sales/visit');
		await flushReactEffects();

		expect((await screen.findAllByText('유입 분석')).length).toBeGreaterThan(0);
		await waitFor(() => {
			expect(axiosAny.get.mock.calls.some((callArgs: any[]) => String(callArgs[0]).includes('/store-visit/path/analysis'))).toBe(true);
		});
	});

	it('판매 분석 상품 상세 경로에서는 상품 상세 화면을 렌더링한다', async () => {
		const axiosAny = mockedAxios;
		axiosAny.post.mockResolvedValue({ data: {} });
		axiosAny.get.mockImplementation((url: string) => {
			if (String(url).includes('/sales/product/series')) {
				return Promise.resolve({
					data: {
						ok: true,
						product_id: 111,
						product_name: 'A',
						categories: { large: null, middle: null, small: null, detail: null },
						from: '2026-01-01',
						to: '2026-01-01',
						source_used: 'bizdata_product_detail',
						totals: { amount: 0, order_count: 0, quantity: 0 },
						points: [],
					},
				});
			}
			if (String(url).includes('/sales/dashboard')) {
				return Promise.resolve({
					data: {
						ok: true,
						from: '2026-01-01',
						to: '2026-01-01',
						source_used: 'bizdata_product_detail',
						totals: { amount: 0, order_count: 0, quantity: 0 },
						daily: [],
						products: [],
					},
				});
			}
			if (String(url).includes('/sales/coverage')) {
				return Promise.resolve({
					data: {
						ok: true,
						from: '2026-01-01',
						to: '2026-01-01',
						source_used: 'commerce_orders',
						aggregate_days_count: 1,
						raw_days_count: 1,
						failed_days: [],
						missing_days: [],
						raw_only_days: [],
						pending_empty_days: [],
						confirmed_empty_days: [],
						items: [],
					},
				});
			}
			return Promise.resolve({ data: [] });
		});

		await renderAppShell('/analytics/sales/product?product_id=111&from=2026-01-01&to=2026-01-01&source=bizdata_product_detail');
		await flushReactEffects();

		expect(await screen.findByText('상품 판매 상세', { selector: '.card-title' })).toBeTruthy();
	});
});
