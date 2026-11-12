import React from 'react';
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import axios from 'axios';
import { MemoryRouter } from 'react-router-dom';
import { PurchaseKeywordsView } from './PurchaseKeywordsQueryView';

vi.mock('axios', () => {
	return {
		default: {
			get: vi.fn(),
			post: vi.fn(),
		},
	};
});

describe('PurchaseKeywordsView', () => {
	const mockQueryApis = (axiosAny: any, overrides?: { detailRows?: any[]; dailyRows?: any[]; dashboard?: any }) => {
		(axiosAny.get as any).mockImplementation((url: string, config?: any) => {
			if (String(url).includes('/purchase/keywords/query/dashboard')) {
				return Promise.resolve({
					data:
						overrides?.dashboard ?? {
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
						total: (config?.params?.row_type === 'DAILY_TOTAL' ? overrides?.dailyRows : overrides?.detailRows)?.length ?? 0,
						rows: config?.params?.row_type === 'DAILY_TOTAL' ? overrides?.dailyRows ?? [] : overrides?.detailRows ?? [],
					},
				});
			}
			if (String(url).includes('/store-visit/path/analysis')) {
				return Promise.resolve({
					data: {
						ok: true,
						current: {
							rows: [
								{ path_level1: '네이버 검색', visit_count: 100, payment_count: 5, sales_amount: 200000 },
								{ path_level1: '네이버 광고', visit_count: 50, payment_count: 3, sales_amount: 120000 },
							],
						},
					},
				});
			}
			return Promise.resolve({ data: [] });
		});
	};

	it('상품ID 필터와 수집 실행 버튼은 노출하지 않고, 엑셀업로드 버튼과 수집 메뉴 안내를 노출한다', async () => {
		const axiosAny = axios as any;
		mockQueryApis(axiosAny);

		render(
			<MemoryRouter>
				<PurchaseKeywordsView apiBaseUrl="http://localhost:9999" />
			</MemoryRouter>,
		);

		// 엑셀업로드 버튼(데이터와 무관하게 노출)
		expect(await screen.findByRole('button', { name: '엑셀업로드' })).toBeTruthy();
		expect(screen.queryByRole('button', { name: '자동수집(어제)' })).toBeNull();
		expect(screen.queryByRole('button', { name: '수동수집(기간)' })).toBeNull();
		expect(await screen.findByText('수집 실행은 설정 > 수집 메뉴의 구매 키워드 카드에서 관리합니다.')).toBeTruthy();

		// 상세 필터에 상품ID 입력/라벨이 없어야 함
		expect(screen.queryByText('상품ID')).toBeNull();
		expect(await screen.findByText('유입 채널별 참고 성과')).toBeTruthy();
		expect(await screen.findByText('네이버 검색')).toBeTruthy();
	});

	it('query API의 신규 지표를 표시한다', async () => {
		const axiosAny = axios as any;
		mockQueryApis(axiosAny, {
			dashboard: {
				ok: true,
				from: '2026-11-09',
				to: '2026-11-09',
				store_id: 'default',
				source_used: 'smartstore_query_cdp',
				data_contract: 'store_search_query_performance_without_product_id',
				totals: { visit_count: 237, payment_count: 24, conversion_rate: 10.1265, sales_amount_gross: 945000, payment_unit_price: 39375 },
				keywords: [{ search_keyword: '수자타', visit_count: 100, payment_count: 10, conversion_rate: 10, sales_amount_gross: 500000, payment_unit_price: 50000 }],
			},
			detailRows: [
				{
					date: '2026-11-09',
					row_type: 'QUERY_DETAIL',
					path_level1: '전체',
					search_keyword: '수자타',
					visit_count: 100,
					payment_count: 10,
					conversion_rate: 10,
					calculated_conversion_rate: 10,
					sales_amount_gross: 500000,
					payment_unit_price: 50000,
					calculated_payment_unit_price: 50000,
				},
			],
			dailyRows: [
				{
					date: '2026-11-09',
					row_type: 'DAILY_TOTAL',
					path_level1: '전체',
					search_keyword: '전체',
					visit_count: 237,
					payment_count: 24,
					conversion_rate: 10.1265,
					calculated_conversion_rate: 10.1265,
					sales_amount_gross: 945000,
					payment_unit_price: 39375,
					calculated_payment_unit_price: 39375,
				},
			],
		});

		render(
			<MemoryRouter>
				<PurchaseKeywordsView apiBaseUrl="http://localhost:9999" />
			</MemoryRouter>,
		);

		expect(await screen.findByText('237')).toBeTruthy();
		expect(await screen.findByText('945,000원')).toBeTruthy();
		expect((await screen.findAllByText('수자타')).length).toBeGreaterThan(0);
		expect(await screen.findByRole('button', { name: '수자타 유입채널 펼치기' })).toBeTruthy();
		expect(await screen.findByRole('table', { name: 'purchase-keywords-query-table' })).toBeTruthy();
	});

	it('7일 query 데이터는 기간/일별/상세를 중복 합산하지 않고 표시한다', async () => {
		const axiosAny = axios as any;
		mockQueryApis(axiosAny, {
			dashboard: {
				ok: true,
				from: '2026-11-03',
				to: '2026-11-09',
				store_id: 'default',
				source_used: 'smartstore_query_cdp',
				data_contract: 'store_search_query_performance_without_product_id',
				totals: { visit_count: 1796, payment_count: 129, conversion_rate: 7.1826, sales_amount_gross: 4767380, payment_unit_price: 36956.43 },
				keywords: [{ search_keyword: '헤나염색약', visit_count: 710, payment_count: 42, conversion_rate: 5.9155, sales_amount_gross: 1500000, payment_unit_price: 35714.29 }],
			},
			detailRows: [
				{
					date: '2026-11-03',
					row_type: 'QUERY_DETAIL',
					path_level1: '전체',
					search_keyword: '헤나염색약',
					visit_count: 710,
					payment_count: 42,
					conversion_rate: 5.9155,
					calculated_conversion_rate: 5.9155,
					sales_amount_gross: 1500000,
					payment_unit_price: 35714.29,
					calculated_payment_unit_price: 35714.29,
				},
			],
			dailyRows: [
				{ date: '2026-11-03', row_type: 'DAILY_TOTAL', path_level1: '전체', search_keyword: '전체', visit_count: 200, payment_count: 14, conversion_rate: 7, calculated_conversion_rate: 7, sales_amount_gross: 500000, payment_unit_price: 35714, calculated_payment_unit_price: 35714 },
				{ date: '2026-11-04', row_type: 'DAILY_TOTAL', path_level1: '전체', search_keyword: '전체', visit_count: 210, payment_count: 15, conversion_rate: 7.14, calculated_conversion_rate: 7.14, sales_amount_gross: 520000, payment_unit_price: 34667, calculated_payment_unit_price: 34667 },
				{ date: '2026-11-05', row_type: 'DAILY_TOTAL', path_level1: '전체', search_keyword: '전체', visit_count: 230, payment_count: 16, conversion_rate: 6.96, calculated_conversion_rate: 6.96, sales_amount_gross: 570000, payment_unit_price: 35625, calculated_payment_unit_price: 35625 },
				{ date: '2026-11-06', row_type: 'DAILY_TOTAL', path_level1: '전체', search_keyword: '전체', visit_count: 250, payment_count: 17, conversion_rate: 6.8, calculated_conversion_rate: 6.8, sales_amount_gross: 600000, payment_unit_price: 35294, calculated_payment_unit_price: 35294 },
				{ date: '2026-11-07', row_type: 'DAILY_TOTAL', path_level1: '전체', search_keyword: '전체', visit_count: 300, payment_count: 21, conversion_rate: 7, calculated_conversion_rate: 7, sales_amount_gross: 780000, payment_unit_price: 37143, calculated_payment_unit_price: 37143 },
				{ date: '2026-11-08', row_type: 'DAILY_TOTAL', path_level1: '전체', search_keyword: '전체', visit_count: 369, payment_count: 22, conversion_rate: 5.96, calculated_conversion_rate: 5.96, sales_amount_gross: 852380, payment_unit_price: 38745, calculated_payment_unit_price: 38745 },
				{ date: '2026-11-09', row_type: 'DAILY_TOTAL', path_level1: '전체', search_keyword: '전체', visit_count: 237, payment_count: 24, conversion_rate: 10.13, calculated_conversion_rate: 10.13, sales_amount_gross: 945000, payment_unit_price: 39375, calculated_payment_unit_price: 39375 },
			],
		});

		render(
			<MemoryRouter>
				<PurchaseKeywordsView apiBaseUrl="http://localhost:9999" />
			</MemoryRouter>,
		);

		expect(await screen.findByText('1,796')).toBeTruthy();
		expect(await screen.findByText('4,767,380원')).toBeTruthy();
		expect(screen.queryByText('3,592')).toBeNull();
		expect(screen.queryByText('9,534,760원')).toBeNull();
	});

	it('DAILY_TOTAL 응답이 비어도 상세 데이터를 날짜별 합산해 기간별 추이를 표시한다', async () => {
		const axiosAny = axios as any;
		mockQueryApis(axiosAny, {
			dashboard: {
				ok: true,
				from: '2026-11-05',
				to: '2026-11-06',
				store_id: 'default',
				source_used: 'smartstore_query_cdp',
				data_contract: 'store_search_query_performance_without_product_id',
				totals: { visit_count: 30, payment_count: 3, conversion_rate: 10, sales_amount_gross: 120000, payment_unit_price: 40000 },
				keywords: [],
			},
			detailRows: [
				{ date: '2026-11-05', row_type: 'QUERY_DETAIL', path_level1: '네이버 광고', search_keyword: '헤나', visit_count: 10, payment_count: 1, conversion_rate: 10, calculated_conversion_rate: 10, sales_amount_gross: 40000, payment_unit_price: 40000, calculated_payment_unit_price: 40000 },
				{ date: '2026-11-06', row_type: 'QUERY_DETAIL', path_level1: '네이버 검색', search_keyword: '헤나', visit_count: 20, payment_count: 2, conversion_rate: 10, calculated_conversion_rate: 10, sales_amount_gross: 80000, payment_unit_price: 40000, calculated_payment_unit_price: 40000 },
			],
			dailyRows: [],
		});

		render(
			<MemoryRouter>
				<PurchaseKeywordsView apiBaseUrl="http://localhost:9999" />
			</MemoryRouter>,
		);

		expect(await screen.findByText('기간별 성과 추이')).toBeTruthy();
		expect(screen.queryByText('표시할 일별 데이터가 없습니다.')).toBeNull();
	});

	it('URL query로 받은 상품명/키워드 필터를 초기 반영한다', async () => {
		const axiosAny = axios as any;
		mockQueryApis(axiosAny);

		render(
			<MemoryRouter initialEntries={['/analytics/performance/purchase-keywords?product=%EC%A7%91%EC%A4%91%EC%BC%80%EC%96%B4+%ED%8A%B8%EB%A6%AC%ED%8A%B8%EB%A8%BC%ED%8A%B8&keyword=%EC%86%90%EC%83%81%EB%AA%A8']}>
				<PurchaseKeywordsView apiBaseUrl="http://localhost:9999" />
			</MemoryRouter>,
		);

		expect(await screen.findByText(/상품 연결 요청/)).toBeTruthy();
		expect(screen.getByText(/집중케어 트리트먼트/)).toBeTruthy();
		expect(screen.getByText(/키워드 필터 적용됨/)).toBeTruthy();
		expect(screen.getByText(/손상모/)).toBeTruthy();

		const keywordCall = (axiosAny.get as any).mock.calls.find(
			(callArgs: any[]) =>
				String(callArgs?.[0] ?? '').includes('/purchase/keywords/query/dashboard') && String(callArgs?.[1]?.params?.keyword ?? '') === '손상모',
		);
		expect(keywordCall).toBeTruthy();
	});
});

