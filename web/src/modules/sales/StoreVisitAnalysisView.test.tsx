import React from 'react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import axios from 'axios';
import fixture from './__fixtures__/storeVisit_20261007_09.json';
import { StackedTooltip, StoreVisitAnalysisView } from './StoreVisitAnalysisView';
import { buildExcelSheets, type VisitAnalysisResponse, type VisitPeriod } from './storeVisitAnalysis';
import { storeVisitRangeProblem } from '../settings/DataCollectionView';

vi.mock('axios');

function period(over: Partial<VisitPeriod>): VisitPeriod {
	return {
		date_from: '2026-10-07',
		date_to: '2026-10-09',
		days: 3,
		collected_days: 3,
		missing_dates: [],
		status: 'ok',
		daily_totals: fixture.daily_totals,
		rows: fixture.rows,
		...over,
	};
}

function response(compare: VisitPeriod): VisitAnalysisResponse {
	return {
		ok: true,
		data_bounds: { min_date: '2026-10-07', max_date: '2026-10-09', collected_days: 3, last_saved_at: '2026-10-24T00:10:00+09:00' },
		current: period({}),
		compare,
		collection: { enabled: true, schedule_enabled: false, schedule_time: '10:30', next_run_at: null, latest_job: null, latest_success_job: null },
	};
}

const emptyCompare = period({ date_from: '2026-10-04', date_to: '2026-10-06', collected_days: 0, missing_dates: ['2026-10-04', '2026-10-05', '2026-10-06'], status: 'empty', daily_totals: [], rows: [] });

function LocationProbe(): JSX.Element {
	const loc = useLocation();
	return <div data-testid="location">{loc.pathname + loc.search}</div>;
}

function renderView() {
	return render(
		<MemoryRouter initialEntries={['/analytics/sales/store-visit']}>
			<Routes>
				<Route path="/analytics/sales/store-visit" element={<StoreVisitAnalysisView apiBaseUrl="/api" />} />
				<Route path="*" element={<LocationProbe />} />
			</Routes>
		</MemoryRouter>,
	);
}

function spikePeriod(from: string, visits: number[]): VisitPeriod {
	const start = new Date(`${from}T00:00:00`);
	const ymd = (i: number) => {
		const d = new Date(start);
		d.setDate(d.getDate() + i);
		return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
	};
	const rows = visits.map((v, i) => ({ date: ymd(i), path_level1: '네이버 광고', path_level2: '검색 광고', path_level3: '파워링크', visit_count: v, payment_count: 1, sales_amount: 1000 }));
	return {
		date_from: ymd(0),
		date_to: ymd(visits.length - 1),
		days: visits.length,
		collected_days: visits.length,
		missing_dates: [],
		status: 'ok',
		daily_totals: rows.map((r) => ({ date: r.date, visit_count: r.visit_count, payment_count: 1, sales_amount: 1000 })),
		rows,
	};
}

describe('StoreVisitAnalysisView', () => {
	beforeEach(() => {
		vi.mocked(axios.get).mockReset();
	});

	it('기본 조회는 기간 없이 요청하고 서버 기간을 날짜 선택에 반영한다. KPI는 기준값과 같다', async () => {
		vi.mocked(axios.get).mockResolvedValue({ data: response(emptyCompare) } as any);
		renderView();
		await screen.findByTestId('kpi-cards');
		expect(vi.mocked(axios.get).mock.calls[0]?.[1]).toMatchObject({ params: {} });
		expect(screen.getByTestId('kpi-visit-value').textContent).toBe('2,906');
		expect(screen.getByTestId('kpi-payment-value').textContent).toBe('164');
		expect(screen.getByTestId('kpi-sales-value').textContent).toBe('6,804,900원');
		expect(screen.getByTestId('kpi-cvr-value').textContent).toBe('5.64%');
		expect(screen.getByLabelText('date-range').textContent).toContain('2026.10.07. ~ 2026.10.09.');
		expect(screen.getByText(/직전 동일기간 · 비교기간: 2026.10.04. ~ 2026.10.06./)).toBeTruthy();
		await waitFor(() => expect(screen.getByTestId('integrity').textContent).toContain('일치'));
		await new Promise((r) => setTimeout(r, 30));
		expect(vi.mocked(axios.get)).toHaveBeenCalledTimes(1);
	});

	it('Y축 스마트 자동: 극단값 1개면 상세 확대 + 초과 안내, 전체 보기 전환, KPI는 원본 그대로', async () => {
		const visits = [812, 905, 1003, 1100, 980, 870, 1187, 940, 1020, 860, 1150, 5497, 905, 1080];
		const current = spikePeriod('2026-10-01', visits);
		const compare = spikePeriod('2026-09-17', [880, 1010, 930, 1200, 1040, 900, 1110, 960, 1000, 920, 1060, 1130, 870, 1020]);
		vi.mocked(axios.get).mockResolvedValue({ data: { ...response(compare), current, data_bounds: { min_date: '2026-09-17', max_date: '2026-10-14', collected_days: 28, last_saved_at: null } } } as any);
		renderView();
		await screen.findByTestId('kpi-cards');
		expect(screen.getByTestId('kpi-visit-value').textContent).toBe(visits.reduce((a, v) => a + v, 0).toLocaleString('ko-KR'));
		const strip = screen.getByTestId('chart-visit-scale');
		expect(strip.getAttribute('data-applied')).toBe('focus');
		expect(strip.textContent).toContain('상세 확대');
		expect(strip.textContent).toContain('2026.10.12 5,497');
		expect(screen.getByTestId('chart-visit-overview')).toBeTruthy();

		fireEvent.click(screen.getByTestId('chart-visit-to-full'));
		expect(screen.getByTestId('scale-full').getAttribute('aria-pressed')).toBe('true');
		expect(screen.getByTestId('chart-visit-scale').getAttribute('data-applied')).toBe('full');
		expect(screen.getByTestId('chart-visit-scale').textContent).toContain('Y축 0~6,000');
		expect(screen.queryByTestId('chart-visit-overview')).toBeNull();
		expect(screen.getByTestId('kpi-visit-value').textContent).toBe(visits.reduce((a, v) => a + v, 0).toLocaleString('ko-KR'));

		fireEvent.click(screen.getByTestId('scale-focus'));
		expect(screen.getByTestId('chart-visit-scale').getAttribute('data-applied')).toBe('focus');
	});

	it('Y축 스마트 자동: 고른 분포는 전체 보기, 상세 확대를 골라도 같다고 안내', async () => {
		const shifted = period({ date_from: '2026-10-04', date_to: '2026-10-06', rows: fixture.rows });
		vi.mocked(axios.get).mockResolvedValue({ data: response(shifted) } as any);
		renderView();
		await screen.findByTestId('kpi-cards');
		expect(screen.getByTestId('chart-visit-scale').getAttribute('data-applied')).toBe('full');
		fireEvent.click(screen.getByTestId('scale-focus'));
		expect(screen.getByTestId('chart-visit-scale').textContent).toContain('확대할 극단값이 없어');
	});

	it('비교 기간 미수집이면 증감 대신 비교 없음을 보이고 수집 화면으로만 안내한다', async () => {
		vi.mocked(axios.get).mockResolvedValue({ data: response(emptyCompare) } as any);
		renderView();
		await screen.findByTestId('coverage-alert');
		expect(screen.getByTestId('period-state-compare').textContent).toContain('미수집');
		expect(within(screen.getByTestId('kpi-visit')).getByText('비교 없음')).toBeTruthy();
		expect(vi.mocked(axios.post)).not.toHaveBeenCalled();
		fireEvent.click(screen.getByTestId('collect-compare'));
		expect(screen.getByTestId('location').textContent).toBe('/analytics/settings/data-collection?task=store_visit_path&from=2026-10-04&to=2026-10-06');
	});

	it('비교 기간이 있으면 증감을 보이고, 경로 필터가 KPI와 표에 같이 적용된다', async () => {
		const shifted = period({ date_from: '2026-10-04', date_to: '2026-10-06', rows: fixture.rows });
		vi.mocked(axios.get).mockResolvedValue({ data: response(shifted) } as any);
		renderView();
		await screen.findByTestId('kpi-cards');
		expect(within(screen.getByTestId('kpi-visit')).getByText('변동 없음')).toBeTruthy();
		const level1 = screen.getAllByTestId('path-row').filter((r) => r.getAttribute('data-level') === '1');
		expect(level1.length).toBe(new Set(fixture.rows.map((r) => r.path_level1)).size);
		fireEvent.change(screen.getByTestId('path-filter-l1'), { target: { value: '네이버 광고' } });
		const adsVisit = fixture.rows.filter((r) => r.path_level1 === '네이버 광고').reduce((a, r) => a + r.visit_count, 0);
		await waitFor(() => expect(screen.getByTestId('kpi-visit-value').textContent).toBe(adsVisit.toLocaleString('ko-KR')));
		expect(screen.getByTestId('path-breadcrumb').textContent).toContain('네이버 광고');
		const rows = screen.getAllByTestId('path-row');
		expect(rows.every((r) => r.textContent?.includes('네이버 광고') || r.getAttribute('data-level') !== '1')).toBe(true);
	});

	it('월 그래프는 앞 달 범위를 따로 조회해 비교하고, KPI는 직전 동일기간 비교를 유지한다', async () => {
		const shifted = period({ date_from: '2026-10-04', date_to: '2026-10-06', rows: fixture.rows });
		vi.mocked(axios.get).mockResolvedValue({ data: response(shifted) } as any);
		renderView();
		await screen.findByTestId('kpi-cards');
		expect(within(screen.getByTestId('kpi-visit')).getByText('변동 없음')).toBeTruthy();
		fireEvent.click(screen.getByTestId('bucket-month'));
		await waitFor(() =>
			expect(vi.mocked(axios.get).mock.calls.some((c) => (c[1] as any)?.params?.compare_from === '2026-09-07' && (c[1] as any)?.params?.compare_to === '2026-10-06')).toBe(true),
		);
		expect(screen.getByText('앞 달 겹쳐 보기(점선)')).toBeTruthy();
		expect(within(screen.getByTestId('kpi-visit')).getByText('변동 없음')).toBeTruthy();
	});

	it('엑셀 시트는 같은 기간·필터를 쓰고 부모/자식을 합산하지 않는다', () => {
		const sheets = buildExcelSheets(period({}), emptyCompare, {});
		expect(sheets.summary[1]?.[1]).toBe('2026-10-04 ~ 2026-10-06');
		const visitRow = sheets.summary.find((r) => r[0] === '방문수');
		expect(visitRow?.slice(1)).toEqual([2906, null, null, null]);
		const level1Visit = sheets.paths.slice(1).filter((r) => r[0] === 1).reduce((a, r) => a + Number(r[4]), 0);
		expect(level1Visit).toBe(2906);
		expect(sheets.daily.length - 1).toBe(62);
	});

	it('데이터 수집 기간 검증: 어제까지, 시작≤종료, 최대 24구간', () => {
		expect(storeVisitRangeProblem('2026-10-01', '2026-10-23', '2026-10-23')).toBeNull();
		expect(storeVisitRangeProblem('2026-10-05', '2026-10-01', '2026-10-23')).toContain('시작일');
		expect(storeVisitRangeProblem('2026-10-01', '2026-10-24', '2026-10-23')).toContain('어제');
		expect(storeVisitRangeProblem('2022-01-01', '2026-10-23', '2026-10-23')).toContain('최대');
	});

	it('툴팁: 채널별 값 옆에 비교 기간 대비 차이, 비교 없으면 차이 미표시', () => {
		const point = {
			rangeLabel: '2026.09.29',
			missing: false,
			values: { '네이버 광고': 526, '네이버 검색': 147, 직유입: 47 },
			total: 720,
			compareRange: '2026.08.30',
			compareMissing: false,
			compareTotal: 720,
			compareValues: { '네이버 광고': 500, '네이버 검색': 160 },
		};
		const groups = ['네이버 광고', '네이버 검색', '직유입'];
		const { unmount } = render(<StackedTooltip active payload={[{ payload: point }]} groups={groups} metricKind="count" />);
		const deltas = screen.getAllByTestId('tooltip-delta').map((n) => n.textContent);
		expect(deltas).toEqual(['▲26 (+5.2%)', '▼13 (-8.1%)', '▲47', '-']);
		unmount();
		render(<StackedTooltip active payload={[{ payload: { ...point, compareValues: null, compareTotal: null } }]} groups={groups} metricKind="count" />);
		expect(screen.queryAllByTestId('tooltip-delta')).toHaveLength(0);
	});
});
