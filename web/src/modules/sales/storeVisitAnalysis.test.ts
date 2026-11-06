import { describe, expect, it } from 'vitest';
import fixture from './__fixtures__/storeVisit_20261007_09.json';
import cmpFixture from './__fixtures__/storeVisit_20261004_06.json';
import {
	buildCompareSeries,
	buildPreviousBucketSeries,
	buildSeries,
	previousBucketRange,
	previousBucketsFrom,
	enumerateDates,
	buildTree,
	detectHighOutliers,
	flattenTree,
	niceScale,
	resolveChartScale,
	formatDeltaText,
	groupByChild,
	integrityCheck,
	kpiDelta,
	missingSegments,
	rankGroups,
	sortTree,
	sumRows,
	toKpi,
	type VisitRow,
} from './storeVisitAnalysis';
import { fromYmd, rangeLengthDays, shiftRange, toYmd } from '../ads/dateRangeUtils';

const rows = fixture.rows as VisitRow[];
const totals = fixture.daily_totals;
const period = { date_from: '2026-10-07', date_to: '2026-10-09', rows, daily_totals: totals };

function prevRange(from: string, to: string): [string, string] {
	const r = shiftRange({ from: fromYmd(from)!, to: fromYmd(to)! }, 'prev_day');
	return [toYmd(r.from), toYmd(r.to)];
}

describe('storeVisitAnalysis', () => {
	it('10/07~09 기준 합계와 정확히 같다(일별 전체와 경로 상세를 합산하지 않음)', () => {
		expect(rows).toHaveLength(62);
		expect(totals).toHaveLength(3);
		const k = toKpi(sumRows(rows));
		expect(k.visit).toBe(2906);
		expect(k.payment).toBe(164);
		expect(k.sales).toBe(6804900);
		expect(k.cvr).toBeCloseTo((164 / 2906) * 100, 10);
		expect(k.unitPrice).toBeCloseTo(6804900 / 164, 10);
		expect(integrityCheck(period).ok).toBe(true);
		expect(sumRows(totals)).toEqual(sumRows(rows));
	});

	it('비율은 합계로 다시 계산하고 분모 0은 null', () => {
		expect(toKpi({ visit: 0, payment: 0, sales: 0 })).toMatchObject({ cvr: null, unitPrice: null });
		expect(toKpi({ visit: 1, payment: 2, sales: 2000 }).cvr).toBe(200);
		expect(toKpi({ visit: 10, payment: 0, sales: 0 }).unitPrice).toBeNull();
	});

	it('이전 값 0이면 증감률을 내지 않고, 전환율 차이는 %p', () => {
		const zero = kpiDelta(toKpi({ visit: 10, payment: 1, sales: 100 }), toKpi({ visit: 0, payment: 0, sales: 0 }), 'visit');
		expect(zero.diff).toBe(10);
		expect(zero.pct).toBeNull();
		expect(formatDeltaText(zero, 'count').pctText).toBe('이전 0');
		const cvr = kpiDelta(toKpi({ visit: 100, payment: 6, sales: 0 }), toKpi({ visit: 100, payment: 5, sales: 0 }), 'cvr');
		expect(cvr.diff).toBeCloseTo(1, 10);
		expect(formatDeltaText(cvr, 'pct').text).toBe('▲ 1.00%p');
		expect(cvr.pct).toBeCloseTo(20, 10);
		const none = kpiDelta(toKpi({ visit: 1, payment: 0, sales: 0 }), null, 'visit');
		expect(formatDeltaText(none, 'count').text).toBe('비교 불가');
	});

	it('직전 동일기간: 3/7/30/60일, 월·연 경계', () => {
		expect(prevRange('2026-09-24', '2026-10-23')).toEqual(['2026-08-25', '2026-09-23']);
		expect(prevRange('2026-10-07', '2026-10-09')).toEqual(['2026-10-04', '2026-10-06']);
		expect(prevRange('2026-10-17', '2026-10-23')).toEqual(['2026-10-10', '2026-10-16']);
		expect(prevRange('2026-08-25', '2026-10-23')).toEqual(['2026-06-26', '2026-08-24']);
		expect(prevRange('2026-03-01', '2026-03-03')).toEqual(['2026-02-26', '2026-02-28']);
		expect(prevRange('2026-01-01', '2026-01-07')).toEqual(['2025-12-25', '2025-12-31']);
		const r = { from: fromYmd('2026-08-25')!, to: fromYmd('2026-10-23')! };
		expect(rangeLengthDays(r)).toBe(60);
	});

	it('경로 그룹·순위는 필터 아래 다음 단계 기준이고 합계가 보존된다', () => {
		const l1 = groupByChild(rows, null, {});
		expect(l1.reduce((a, g) => a + g.curr.visit, 0)).toBe(2906);
		const ranked = rankGroups(l1, 'visit');
		expect(ranked[0]?.curr.visit).toBeGreaterThanOrEqual(ranked[1]?.curr.visit ?? 0);
		const ads = groupByChild(rows, null, { l1: '네이버 광고' });
		const adsTotal = sumRows(rows.filter((r) => r.path_level1 === '네이버 광고')).visit;
		expect(ads.reduce((a, g) => a + g.curr.visit, 0)).toBe(adsTotal);
		expect(ads.every((g) => ['검색 광고', '디스플레이 광고'].includes(g.name))).toBe(true);
	});

	it('계층 트리: 부모 = 자식 합, 하위가 "-"뿐이면 펼치지 않음', () => {
		const tree = buildTree(rows, null);
		expect(tree.reduce((a, n) => a + n.curr.visit, 0)).toBe(2906);
		for (const n of tree) {
			if (n.children.length) expect(n.children.reduce((a, c) => a + c.curr.visit, 0)).toBe(n.curr.visit);
		}
		const direct = tree.find((n) => n.name === '직유입');
		expect(direct?.children).toEqual([]);
		const flatAll = flattenTree(tree, 'all');
		expect(flatAll.filter((n) => n.level === 1)).toHaveLength(tree.length);
		const sorted = sortTree(tree, 'sales', 'desc');
		expect(sorted[0]!.curr.sales).toBeGreaterThanOrEqual(sorted[sorted.length - 1]!.curr.sales);
	});

	it('일/주/월 시리즈: 미수집일은 null, 수집된 0과 구분, 합계 보존', () => {
		const order = rankGroups(groupByChild(rows, null, {}), 'visit').map((g) => g.name);
		const day = buildSeries({ ...period, date_to: '2026-10-10' }, {}, 'day', 'visit', order);
		expect(day.points).toHaveLength(4);
		expect(day.points[3]?.missing).toBe(true);
		expect(day.points[3]?.total).toBeNull();
		expect(day.points.slice(0, 3).reduce((a, p) => a + (p.total ?? 0), 0)).toBe(2906);
		const week = buildSeries(period, {}, 'week', 'sales', order);
		expect(week.points.reduce((a, p) => a + (p.total ?? 0), 0)).toBe(6804900);
		expect(week.points[0]?.label).toBe('10.07~10.09');
		const month = buildSeries(period, {}, 'month', 'visit', order, 3);
		expect(month.groups).toContain('기타(하위 경로)');
		expect(month.points[0]?.total).toBe(2906);
	});

	it('주별 비교: 비교 기간이 두 주에 걸쳐도 10/05~06을 포함해 모든 날짜를 합산한다', () => {
		const cmpRows = cmpFixture.rows as VisitRow[];
		const compare = { date_from: '2026-10-04', date_to: '2026-10-06', rows: cmpRows, daily_totals: cmpFixture.daily_totals };
		expect(prevRange('2026-10-07', '2026-10-09')).toEqual(['2026-10-04', '2026-10-06']);
		const byDate = (d: string) => sumRows(cmpRows.filter((r) => r.date === d)).visit;
		const daySum = ['2026-10-04', '2026-10-05', '2026-10-06'].map(byDate);
		expect(daySum.reduce((a, b) => a + b, 0)).toBe(2692);
		expect(sumRows(cmpFixture.daily_totals)).toEqual(sumRows(cmpRows));

		const order = rankGroups(groupByChild(rows, null, {}), 'visit').map((g) => g.name);
		// 비교 기간 자체 주 경계로 나누면 [10/04] [10/05~06] 두 구간이 되어 순번 짝짓기에서 뒤 구간이 빠진다.
		expect(buildSeries(compare, {}, 'week', 'visit', order).points.map((p) => p.dates.length)).toEqual([1, 2]);

		const curr = buildSeries(period, {}, 'week', 'visit', order);
		const cmp = buildCompareSeries(compare, period, {}, 'week', 'visit', order);
		expect(cmp.points).toHaveLength(curr.points.length);
		expect(cmp.points[0]?.dates).toEqual(['2026-10-04', '2026-10-05', '2026-10-06']);
		expect(cmp.points[0]?.total).toBe(2692);
		const viewOrder = rankGroups(groupByChild(rows, cmpRows, {}), 'visit').map((g) => g.name);
		expect(buildCompareSeries(compare, period, {}, 'week', 'visit', viewOrder).points[0]?.total).toBe(2692);
		for (const metric of ['visit', 'payment', 'sales'] as const) {
			const s = buildCompareSeries(compare, period, {}, 'week', metric, order, 999);
			const field = metric;
			expect(s.points.reduce((a, p) => a + (p.total ?? 0), 0)).toBe(sumRows(cmpRows)[field]);
		}
	});

	it('주별 비교: 여러 주에 걸친 기간은 부분 주차까지 조회 기간 구간에 맞춰 날짜 누락 0건', () => {
		const mk = (from: string, to: string) => {
			const dates = enumerateDates(from, to);
			const rs = dates.map((d, i) => ({ date: d, path_level1: 'A', path_level2: 'B', path_level3: 'C', visit_count: i + 1, payment_count: 0, sales_amount: 0 }));
			return { date_from: from, date_to: to, rows: rs as VisitRow[], daily_totals: rs.map(({ date, visit_count, payment_count, sales_amount }) => ({ date, visit_count, payment_count, sales_amount })) };
		};
		const current = mk('2026-10-01', '2026-10-20'); // 목(부분)~화(부분) 4구간
		const compare = mk('2026-09-11', '2026-09-30'); // 금 시작이라 자체 주 경계는 다르다
		const curr = buildSeries(current, {}, 'week', 'visit', ['A']);
		const cmp = buildCompareSeries(compare, current, {}, 'week', 'visit', ['A']);
		expect(curr.points.map((p) => p.dates.length)).toEqual([4, 7, 7, 2]);
		expect(cmp.points.map((p) => p.dates.length)).toEqual([4, 7, 7, 2]);
		expect(cmp.points.flatMap((p) => p.dates)).toEqual(enumerateDates('2026-09-11', '2026-09-30'));
		expect(cmp.points.map((p) => p.total)).toEqual(curr.points.map((p) => p.total));

		const cmpDay = buildCompareSeries(compare, current, {}, 'day', 'visit', ['A']);
		const ownDay = buildSeries(compare, {}, 'day', 'visit', ['A']);
		expect(cmpDay.points.map((p) => [p.dates, p.total])).toEqual(ownDay.points.map((p) => [p.dates, p.total]));

		const cmpMonth = buildCompareSeries(compare, current, {}, 'month', 'visit', ['A']);
		expect(cmpMonth.points).toHaveLength(1);
		expect(cmpMonth.points[0]?.total).toBe(210);
	});

	it('주/월 그래프 비교는 각 주(달)의 바로 앞 주(달)이다', () => {
		expect(previousBucketRange(enumerateDates('2026-09-01', '2026-09-30'), 'month')).toEqual(['2026-08-01', '2026-08-31']);
		expect(previousBucketRange(enumerateDates('2026-10-01', '2026-10-28'), 'month')).toEqual(['2026-09-01', '2026-09-28']);
		expect(previousBucketRange(enumerateDates('2026-08-01', '2026-08-31'), 'month')).toEqual(['2026-07-01', '2026-07-31']);
		expect(previousBucketRange(['2026-10-31'], 'month')).toEqual(['2026-09-30', '2026-09-30']);
		expect(previousBucketRange(enumerateDates('2026-10-26', '2026-10-28'), 'week')).toEqual(['2026-10-19', '2026-10-21']);

		const dates = enumerateDates('2026-07-01', '2026-10-28');
		const rs = dates.map((d) => ({ date: d, path_level1: 'A', path_level2: '-', path_level3: '-', visit_count: Number(d.slice(5, 7)), payment_count: 0, sales_amount: 0 })) as VisitRow[];
		const pool = { rows: rs, daily_totals: rs.map(({ date, visit_count, payment_count, sales_amount }) => ({ date, visit_count, payment_count, sales_amount })) };
		const current = { date_from: '2026-08-15', date_to: '2026-10-28' };
		expect(previousBucketsFrom(current, 'month')).toBe('2026-07-15');
		const month = buildPreviousBucketSeries(pool, current, {}, 'month', 'visit', ['A']);
		// 8월(15~31) → 7/15~7/31, 9월 → 8월 전체, 10월(1~28) → 9/1~9/28
		expect(month.points.map((p) => [p.dates[0], p.dates[p.dates.length - 1], p.total])).toEqual([
			['2026-07-15', '2026-07-31', 17 * 7],
			['2026-08-01', '2026-08-31', 31 * 8],
			['2026-09-01', '2026-09-28', 28 * 9],
		]);

		const week = buildPreviousBucketSeries(pool, { date_from: '2026-10-14', date_to: '2026-10-28' }, {}, 'week', 'visit', ['A']);
		expect(week.points.map((p) => [p.dates[0], p.dates[p.dates.length - 1]])).toEqual([
			['2026-10-07', '2026-10-11'],
			['2026-10-12', '2026-10-18'],
			['2026-10-19', '2026-10-21'],
		]);

		const gap = buildPreviousBucketSeries({ rows: [], daily_totals: [] }, current, {}, 'month', 'visit', ['A']);
		expect(gap.points.every((p) => p.missing && p.total == null)).toBe(true);
	});

	it('누락 날짜를 연속 구간으로 묶는다', () => {
		expect(missingSegments(['2026-10-01', '2026-10-02', '2026-10-05', '2026-12-31', '2027-01-01'])).toEqual([
			['2026-10-01', '2026-10-02'],
			['2026-10-05', '2026-10-05'],
			['2026-12-31', '2027-01-01'],
		]);
	});
});

describe('스마트 Y축: niceScale / detectHighOutliers / resolveChartScale', () => {
	const normal = [812, 905, 1003, 1100, 980, 870, 1187, 940, 1020, 860, 1150, 990, 905, 1080];
	const cmpNormal = [880, 1010, 930, 1200, 1040, 900, 1110, 960, 1000, 920, 1060, 1130, 870, 1020];

	it('niceScale: 최대값 5% 위를 덮는 고른 눈금, 5칸 이하', () => {
		expect(niceScale(1087)).toEqual({ top: 1250, ticks: [0, 250, 500, 750, 1000, 1250] });
		expect(niceScale(1472)?.ticks).toEqual([0, 400, 800, 1200, 1600]);
		expect(niceScale(5497)?.ticks).toEqual([0, 2000, 4000, 6000]);
		expect(niceScale(7.3)?.top).toBe(8);
		expect(niceScale(0)).toBeNull();
		for (const v of [1, 9.99, 10, 101, 3478230, 99999]) {
			const s = niceScale(v)!;
			expect(s.top).toBeGreaterThanOrEqual(v * 1.05);
			expect(s.ticks.length).toBeLessThanOrEqual(6);
		}
	});

	it('1) 고른 분포: 극단값 없음 → 스마트는 전체 스케일(조회·비교 중 높은 값)', () => {
		const info = detectHighOutliers([...normal, ...cmpNormal]);
		expect(info.hasOutliers).toBe(false);
		expect(info.fullMax).toBe(1200);
		const s = resolveChartScale('smart', info)!;
		expect(s.applied).toBe('full');
		expect(s.top).toBeGreaterThanOrEqual(1200);
		expect(resolveChartScale('focus', info)!.applied).toBe('full');
	});

	it('2) 조회 기간 극단값 1개(5,497): 스마트·상세는 평소 값 기준, 전체 보기는 모두 포함', () => {
		const info = detectHighOutliers([...normal.slice(0, 13), 5497, ...cmpNormal]);
		expect(info).toMatchObject({ hasOutliers: true, fullMax: 5497, focusMax: 1200, outlierCount: 1 });
		const smart = resolveChartScale('smart', info)!;
		expect(smart.applied).toBe('focus');
		expect(smart.top).toBeLessThan(5497);
		expect(smart.top).toBeGreaterThanOrEqual(1200 * 1.05);
		expect(smart.fullTop).toBeGreaterThanOrEqual(5497);
		const full = resolveChartScale('full', info)!;
		expect(full.applied).toBe('full');
		expect(full.top).toBeGreaterThanOrEqual(5497 * 1.05);
	});

	it('3) 비교 기간 극단값 1개도 같은 표본으로 감지', () => {
		const info = detectHighOutliers([...normal, ...cmpNormal.slice(0, 13), 6100]);
		expect(info).toMatchObject({ hasOutliers: true, fullMax: 6100, outlierCount: 1 });
	});

	it('4) 조회·비교 양쪽에 높은 값 1개씩: 2개까지 극단값', () => {
		const info = detectHighOutliers([...normal.slice(0, 13), 5497, ...cmpNormal.slice(0, 13), 4800]);
		expect(info).toMatchObject({ hasOutliers: true, outlierCount: 2, focusMax: 1200 });
	});

	it('5) 꾸준한 증가와 높은 값이 많은 경우는 극단값이 아님', () => {
		const rising = Array.from({ length: 30 }, (_, i) => 100 + i * 60);
		expect(detectHighOutliers(rising).hasOutliers).toBe(false);
		const manyHigh = [...normal, 5000, 5200, 5100, 5300, 4900];
		expect(detectHighOutliers(manyHigh).hasOutliers).toBe(false);
	});

	it('6) 미수집(null)은 표본에서 빼고 실제 0은 포함, 표본이 적으면 판단하지 않음', () => {
		const withGaps = [...normal.slice(0, 13), null, undefined, 0, 5497];
		const info = detectHighOutliers(withGaps);
		expect(info.sampleCount).toBe(15);
		expect(info.hasOutliers).toBe(true);
		expect(detectHighOutliers([100, 120, null, 5000]).hasOutliers).toBe(false);
		expect(detectHighOutliers([0, 0, 0, 0, 0, 0, 0, 5]).hasOutliers).toBe(false);
		expect(resolveChartScale('smart', detectHighOutliers([null, 0]))).toBeNull();
	});

	it('7·8) 주별처럼 점이 적거나 1년 이상 긴 기간도 같은 기준', () => {
		const weekly = [1300, 4800, 4950, 5050, 4870, 4780, 5900, 7400, 7380, 8050, 8800, 9000, 9400, 8600];
		expect(detectHighOutliers(weekly).hasOutliers).toBe(false);
		const year = Array.from({ length: 540 }, (_, i) => 700 + ((i * 37) % 600));
		year[0] = 5497;
		const info = detectHighOutliers(year);
		expect(info).toMatchObject({ hasOutliers: true, fullMax: 5497, outlierCount: 1 });
		expect(resolveChartScale('smart', info)!.top).toBeLessThan(2000);
	});
});
