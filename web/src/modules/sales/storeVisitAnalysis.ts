import { addDays, differenceInCalendarDays, endOfMonth, format, isLastDayOfMonth, parseISO, startOfWeek, subMonths } from 'date-fns';

export type VisitRow = {
	date: string;
	path_level1: string;
	path_level2: string;
	path_level3: string;
	visit_count: number;
	payment_count: number;
	sales_amount: number;
};

export type VisitTotalRow = {
	date: string;
	visit_count: number;
	payment_count: number;
	sales_amount: number;
};

export type VisitPeriodStatus = 'ok' | 'partial' | 'empty';

export type VisitPeriod = {
	date_from: string;
	date_to: string;
	days: number;
	collected_days: number;
	missing_dates: string[];
	status: VisitPeriodStatus;
	daily_totals: VisitTotalRow[];
	rows: VisitRow[];
};

export type VisitJob = {
	job_id: string;
	run_mode?: string | null;
	status?: string | null;
	date_from?: string | null;
	date_to?: string | null;
	rows_written?: number | null;
	error?: string | null;
	started_at?: string | null;
	finished_at?: string | null;
};

export type VisitAnalysisResponse = {
	ok: boolean;
	data_bounds: { min_date: string | null; max_date: string | null; collected_days: number; last_saved_at: string | null };
	current: VisitPeriod;
	compare: VisitPeriod;
	collection: {
		enabled: boolean;
		schedule_enabled: boolean;
		schedule_time: string | null;
		next_run_at: string | null;
		latest_job: VisitJob | null;
		latest_success_job: VisitJob | null;
	};
};

export type Sums = { visit: number; payment: number; sales: number };
export type Kpi = Sums & { cvr: number | null; unitPrice: number | null };
export type MetricKey = 'visit' | 'payment' | 'cvr' | 'sales' | 'unitPrice';
export type MetricKind = 'count' | 'won' | 'pct';

export const METRICS: Array<{ key: MetricKey; label: string; kind: MetricKind }> = [
	{ key: 'visit', label: '방문수', kind: 'count' },
	{ key: 'payment', label: '상품결제건수', kind: 'count' },
	{ key: 'cvr', label: '구매전환율', kind: 'pct' },
	{ key: 'sales', label: '판매금액(총)', kind: 'won' },
	{ key: 'unitPrice', label: '상품결제단가', kind: 'won' },
];

export type PathFilter = { l1?: string; l2?: string; l3?: string };

export const NO_CHILD = '-';

export function sumRows(rows: Array<Pick<VisitRow, 'visit_count' | 'payment_count' | 'sales_amount'>>): Sums {
	let visit = 0;
	let payment = 0;
	let sales = 0;
	for (const r of rows) {
		visit += Number(r.visit_count) || 0;
		payment += Number(r.payment_count) || 0;
		sales += Number(r.sales_amount) || 0;
	}
	return { visit, payment, sales };
}

// 비율은 합계끼리 나눈다(행별 비율 평균/합 금지). 분모 0이면 null.
export function toKpi(s: Sums): Kpi {
	return {
		...s,
		cvr: s.visit > 0 ? (s.payment / s.visit) * 100 : null,
		unitPrice: s.payment > 0 ? s.sales / s.payment : null,
	};
}

export function matchesFilter(r: VisitRow, f: PathFilter): boolean {
	if (f.l1 != null && r.path_level1 !== f.l1) return false;
	if (f.l2 != null && r.path_level2 !== f.l2) return false;
	if (f.l3 != null && r.path_level3 !== f.l3) return false;
	return true;
}

export function filterRows(rows: VisitRow[], f: PathFilter): VisitRow[] {
	if (f.l1 == null && f.l2 == null && f.l3 == null) return rows;
	return rows.filter((r) => matchesFilter(r, f));
}

export type KpiDelta = {
	curr: number | null;
	prev: number | null;
	/** 건수/금액은 절대 차이, 구매전환율은 %p */
	diff: number | null;
	/** 상대 증감률(%). 이전 값이 0/없음이면 null(무한대·100% 표기 금지) */
	pct: number | null;
};

export function metricValue(k: Kpi, key: MetricKey): number | null {
	return k[key];
}

export function kpiDelta(curr: Kpi, prev: Kpi | null, key: MetricKey): KpiDelta {
	const c = metricValue(curr, key);
	const p = prev ? metricValue(prev, key) : null;
	if (c == null || p == null) return { curr: c, prev: p, diff: null, pct: null };
	const diff = c - p;
	const pct = p !== 0 ? (diff / Math.abs(p)) * 100 : null;
	return { curr: c, prev: p, diff, pct };
}

export function childLevel(f: PathFilter): 1 | 2 | 3 | null {
	if (f.l1 == null) return 1;
	if (f.l2 == null) return 2;
	if (f.l3 == null) return 3;
	return null;
}

export function levelName(r: VisitRow, level: 1 | 2 | 3): string {
	return level === 1 ? r.path_level1 : level === 2 ? r.path_level2 : r.path_level3;
}

export type GroupStat = { name: string; curr: Kpi; prev: Kpi | null };

/** 필터 아래 다음 단계 경로별 집계. 마지막 단계까지 고정되면 해당 경로 1개. */
export function groupByChild(curr: VisitRow[], prev: VisitRow[] | null, f: PathFilter): GroupStat[] {
	const level = childLevel(f);
	const nameOf = (r: VisitRow) => (level == null ? r.path_level3 : levelName(r, level));
	const cm = new Map<string, VisitRow[]>();
	for (const r of filterRows(curr, f)) {
		const k = nameOf(r);
		const arr = cm.get(k);
		if (arr) arr.push(r);
		else cm.set(k, [r]);
	}
	const pm = new Map<string, VisitRow[]>();
	if (prev) {
		for (const r of filterRows(prev, f)) {
			const k = nameOf(r);
			const arr = pm.get(k);
			if (arr) arr.push(r);
			else pm.set(k, [r]);
		}
	}
	const names = new Set<string>([...cm.keys(), ...pm.keys()]);
	return [...names].map((name) => ({
		name,
		curr: toKpi(sumRows(cm.get(name) || [])),
		prev: prev ? toKpi(sumRows(pm.get(name) || [])) : null,
	}));
}

export function rankGroups(groups: GroupStat[], key: MetricKey): GroupStat[] {
	return groups
		.filter((g) => metricValue(g.curr, key) != null)
		.sort((a, b) => (metricValue(b.curr, key) as number) - (metricValue(a.curr, key) as number) || a.name.localeCompare(b.name, 'ko'));
}

export type Bucket = 'day' | 'week' | 'month';

export function enumerateDates(fromYmd: string, toYmd: string): string[] {
	const out: string[] = [];
	let d = parseISO(fromYmd);
	const end = parseISO(toYmd);
	while (d.getTime() <= end.getTime()) {
		out.push(format(d, 'yyyy-MM-dd'));
		d = addDays(d, 1);
	}
	return out;
}

export function bucketKey(ymd: string, bucket: Bucket): string {
	if (bucket === 'day') return ymd;
	if (bucket === 'month') return ymd.slice(0, 7);
	return format(startOfWeek(parseISO(ymd), { weekStartsOn: 1 }), 'yyyy-MM-dd');
}

function shortYmd(ymd: string): string {
	return `${ymd.slice(5, 7)}.${ymd.slice(8, 10)}`;
}

export type SeriesPoint = {
	bucket: string;
	label: string;
	dates: string[];
	collectedDays: number;
	/** 버킷 안에 수집된 날이 하나도 없으면 true(0과 구분) */
	missing: boolean;
	total: number | null;
	values: Record<string, number | null>;
};

export const OTHER_GROUP = '기타(하위 경로)';

/**
 * 기간을 일/주/월 버킷으로 나눠 다음 단계 경로별 값을 쌓는다.
 * 주/월은 조회기간에 걸친 날짜만 포함하고, 라벨에 실제 포함 범위를 쓴다.
 */
export function buildSeries(
	period: Pick<VisitPeriod, 'date_from' | 'date_to' | 'rows' | 'daily_totals'>,
	f: PathFilter,
	bucket: Bucket,
	metric: 'visit' | 'sales' | 'payment',
	groupOrder: string[],
	maxGroups = 8,
): { points: SeriesPoint[]; groups: string[] } {
	const level = childLevel(f);
	const collected = new Set(period.daily_totals.map((r) => r.date));
	const shown = groupOrder.slice(0, maxGroups);
	let hasOther = groupOrder.length > maxGroups;
	const shownSet = new Set(shown);
	const byBucket = new Map<string, SeriesPoint>();
	const order: string[] = [];
	for (const ymd of enumerateDates(period.date_from, period.date_to)) {
		const key = bucketKey(ymd, bucket);
		let p = byBucket.get(key);
		if (!p) {
			p = { bucket: key, label: '', dates: [], collectedDays: 0, missing: true, total: null, values: {} };
			byBucket.set(key, p);
			order.push(key);
		}
		p.dates.push(ymd);
		if (collected.has(ymd)) {
			p.collectedDays += 1;
			p.missing = false;
		}
	}
	const field = metric === 'visit' ? 'visit_count' : metric === 'sales' ? 'sales_amount' : 'payment_count';
	for (const r of filterRows(period.rows, f)) {
		const p = byBucket.get(bucketKey(r.date, bucket));
		if (!p) continue;
		const raw = level == null ? r.path_level3 : levelName(r, level);
		const g = shownSet.has(raw) ? raw : OTHER_GROUP;
		if (g === OTHER_GROUP) hasOther = true;
		p.values[g] = (p.values[g] || 0) + (Number(r[field]) || 0);
	}
	const groups = hasOther ? [...shown, OTHER_GROUP] : shown;
	const points = order.map((k) => {
		const p = byBucket.get(k) as SeriesPoint;
		const first = p.dates[0] ?? k;
		const last = p.dates[p.dates.length - 1] ?? first;
		p.label = bucket === 'day' ? shortYmd(first) : bucket === 'month' ? `${first.slice(0, 4)}.${first.slice(5, 7)}` : `${shortYmd(first)}~${shortYmd(last)}`;
		if (p.missing) {
			p.values = {};
			p.total = null;
		} else {
			for (const g of groups) if (p.values[g] == null) p.values[g] = 0;
			p.total = groups.reduce((acc, g) => acc + (p.values[g] || 0), 0);
		}
		return p;
	});
	return { points, groups };
}

/**
 * 비교 기간을 조회 기간의 버킷에 맞춘다. 비교 기간의 n번째 날은 조회 기간의 n번째 날과 같은 버킷에 들어가므로
 * 주/월 경계가 두 기간에서 달라도 비교 날짜가 빠지지 않고, 버킷 합계의 총합은 비교 기간 합계와 같다.
 * 반환 point.dates는 실제 비교 날짜다.
 */
export function buildCompareSeries(
	compare: Pick<VisitPeriod, 'date_from' | 'date_to' | 'rows' | 'daily_totals'>,
	current: Pick<VisitPeriod, 'date_from' | 'date_to'>,
	f: PathFilter,
	bucket: Bucket,
	metric: 'visit' | 'sales' | 'payment',
	groupOrder: string[],
	maxGroups = 8,
): { points: SeriesPoint[]; groups: string[] } {
	const offset = differenceInCalendarDays(parseISO(current.date_from), parseISO(compare.date_from));
	const shift = (ymd: string, days: number) => format(addDays(parseISO(ymd), days), 'yyyy-MM-dd');
	const compareDays = enumerateDates(compare.date_from, compare.date_to).length;
	const shifted = {
		date_from: current.date_from,
		date_to: shift(current.date_from, compareDays - 1),
		rows: compare.rows.map((r) => ({ ...r, date: shift(r.date, offset) })),
		daily_totals: compare.daily_totals.map((r) => ({ ...r, date: shift(r.date, offset) })),
	};
	const out = buildSeries(shifted, f, bucket, metric, groupOrder, maxGroups);
	return {
		groups: out.groups,
		points: out.points.map((p) => ({ ...p, dates: p.dates.map((d) => shift(d, -offset)) })),
	};
}

/**
 * 주/월 버킷의 바로 앞 주/월 범위. 주는 7일 앞 같은 요일 범위.
 * 월은 말일까지 채운 달이면 앞 달 전체, 진행 중이거나 잘린 달이면 앞 달의 같은 날짜 범위(말일 초과 시 앞 달 말일).
 */
export function previousBucketRange(dates: string[], bucket: 'week' | 'month'): [string, string] {
	const first = parseISO(dates[0] ?? '');
	const last = parseISO(dates[dates.length - 1] ?? dates[0] ?? '');
	const ymd = (d: Date) => format(d, 'yyyy-MM-dd');
	if (bucket === 'week') return [ymd(addDays(first, -7)), ymd(addDays(last, -7))];
	const prevLast = isLastDayOfMonth(last) ? endOfMonth(subMonths(last, 1)) : subMonths(last, 1);
	return [ymd(subMonths(first, 1)), ymd(prevLast)];
}

function bucketDates(current: Pick<VisitPeriod, 'date_from' | 'date_to'>, bucket: Bucket): string[][] {
	const out: string[][] = [];
	let lastKey: string | null = null;
	for (const ymd of enumerateDates(current.date_from, current.date_to)) {
		const key = bucketKey(ymd, bucket);
		if (key !== lastKey) out.push([]);
		lastKey = key;
		out[out.length - 1]!.push(ymd);
	}
	return out;
}

/** 조회 기간 첫 주/월의 앞 주/월 시작일. 이 날짜부터 조회 시작 전날까지가 조회 기간 밖에서 더 필요한 데이터다. */
export function previousBucketsFrom(current: Pick<VisitPeriod, 'date_from' | 'date_to'>, bucket: 'week' | 'month'): string {
	const first = bucketDates(current, bucket)[0] ?? [current.date_from];
	return previousBucketRange(first, bucket)[0];
}

/**
 * 조회 기간의 주/월 버킷마다 바로 앞 주/월 값을 만든다. pool은 조회 기간과 그 앞 기간 데이터를 합친 것.
 * 반환 point.dates는 실제 비교 날짜이고, 비교 날짜가 하나도 수집되지 않았으면 missing.
 */
export function buildPreviousBucketSeries(
	pool: Pick<VisitPeriod, 'rows' | 'daily_totals'>,
	current: Pick<VisitPeriod, 'date_from' | 'date_to'>,
	f: PathFilter,
	bucket: 'week' | 'month',
	metric: 'visit' | 'sales' | 'payment',
	groupOrder: string[],
	maxGroups = 8,
): { points: SeriesPoint[]; groups: string[] } {
	const level = childLevel(f);
	const collected = new Set(pool.daily_totals.map((r) => r.date));
	const shown = groupOrder.slice(0, maxGroups);
	const shownSet = new Set(shown);
	let hasOther = groupOrder.length > maxGroups;
	const field = metric === 'visit' ? 'visit_count' : metric === 'sales' ? 'sales_amount' : 'payment_count';
	const byDate = new Map<string, VisitRow[]>();
	for (const r of filterRows(pool.rows, f)) {
		const arr = byDate.get(r.date);
		if (arr) arr.push(r);
		else byDate.set(r.date, [r]);
	}
	const points: SeriesPoint[] = bucketDates(current, bucket).map((dates) => {
		const [from, to] = previousBucketRange(dates, bucket);
		const prevDates = enumerateDates(from, to);
		const p: SeriesPoint = { bucket: bucketKey(from, bucket), label: '', dates: prevDates, collectedDays: 0, missing: true, total: null, values: {} };
		for (const d of prevDates) {
			if (collected.has(d)) {
				p.collectedDays += 1;
				p.missing = false;
			}
			for (const r of byDate.get(d) || []) {
				const raw = level == null ? r.path_level3 : levelName(r, level);
				const g = shownSet.has(raw) ? raw : OTHER_GROUP;
				if (g === OTHER_GROUP) hasOther = true;
				p.values[g] = (p.values[g] || 0) + (Number(r[field]) || 0);
			}
		}
		p.label = bucket === 'month' ? `${from.slice(0, 4)}.${from.slice(5, 7)}` : `${shortYmd(from)}~${shortYmd(to)}`;
		return p;
	});
	const groups = hasOther ? [...shown, OTHER_GROUP] : shown;
	for (const p of points) {
		if (p.missing) {
			p.values = {};
			continue;
		}
		for (const g of groups) if (p.values[g] == null) p.values[g] = 0;
		p.total = groups.reduce((acc, g) => acc + (p.values[g] || 0), 0);
	}
	return { points, groups };
}

export type TreeNode = {
	key: string;
	level: 1 | 2 | 3;
	name: string;
	path: [string, string?, string?];
	curr: Kpi;
	prev: Kpi | null;
	children: TreeNode[];
};

function buildLevel(curr: VisitRow[], prev: VisitRow[] | null, level: 1 | 2 | 3, parent: string[]): TreeNode[] {
	const cm = new Map<string, VisitRow[]>();
	const pm = new Map<string, VisitRow[]>();
	for (const r of curr) {
		const k = levelName(r, level);
		(cm.get(k) || cm.set(k, []).get(k)!).push(r);
	}
	if (prev) {
		for (const r of prev) {
			const k = levelName(r, level);
			(pm.get(k) || pm.set(k, []).get(k)!).push(r);
		}
	}
	const names = new Set<string>([...cm.keys(), ...pm.keys()]);
	return [...names].map((name) => {
		const c = cm.get(name) || [];
		const p = prev ? pm.get(name) || [] : null;
		const path = [...parent, name];
		let children: TreeNode[] = [];
		if (level < 3) {
			const next = (level + 1) as 2 | 3;
			const childNames = new Set([...c, ...(p || [])].map((r) => levelName(r, next)));
			// 하위가 '-'뿐이면 펼칠 단계가 없다. 원본 경로명은 그대로 둔다.
			if (!(childNames.size === 1 && childNames.has(NO_CHILD))) children = buildLevel(c, p, next, path);
		}
		return {
			key: path.join(' > '),
			level,
			name,
			path: path as [string, string?, string?],
			curr: toKpi(sumRows(c)),
			prev: p ? toKpi(sumRows(p)) : null,
			children,
		};
	});
}

export function buildTree(curr: VisitRow[], prev: VisitRow[] | null, f: PathFilter = {}): TreeNode[] {
	return buildLevel(filterRows(curr, f), prev ? filterRows(prev, f) : null, 1, []);
}

export function sortTree(nodes: TreeNode[], key: MetricKey, dir: 'asc' | 'desc'): TreeNode[] {
	const sign = dir === 'asc' ? 1 : -1;
	const val = (n: TreeNode) => metricValue(n.curr, key);
	return [...nodes]
		.sort((a, b) => {
			const av = val(a);
			const bv = val(b);
			if (av == null && bv == null) return a.name.localeCompare(b.name, 'ko');
			if (av == null) return 1;
			if (bv == null) return -1;
			return (av - bv) * sign || a.name.localeCompare(b.name, 'ko');
		})
		.map((n) => ({ ...n, children: sortTree(n.children, key, dir) }));
}

export function flattenTree(nodes: TreeNode[], expanded: Set<string> | 'all'): TreeNode[] {
	const out: TreeNode[] = [];
	const walk = (list: TreeNode[]) => {
		for (const n of list) {
			out.push(n);
			if (n.children.length && (expanded === 'all' || expanded.has(n.key))) walk(n.children);
		}
	};
	walk(nodes);
	return out;
}

/** 경로 상세 합계와 일별 전체 합계가 같은지. 다르면 화면에 경고한다. */
export function integrityCheck(period: Pick<VisitPeriod, 'rows' | 'daily_totals'>): { ok: boolean; detail: Sums; total: Sums } {
	const detail = sumRows(period.rows);
	const total = sumRows(period.daily_totals);
	const same = (a: number, b: number) => Math.abs(a - b) <= Math.max(0.5, Math.abs(b) * 1e-9);
	return { ok: same(detail.visit, total.visit) && same(detail.payment, total.payment) && same(detail.sales, total.sales), detail, total };
}

export function missingSegments(dates: string[]): Array<[string, string]> {
	const sorted = [...new Set(dates)].sort();
	const out: Array<[string, string]> = [];
	for (const d of sorted) {
		const last = out[out.length - 1];
		if (last && format(addDays(parseISO(last[1]), 1), 'yyyy-MM-dd') === d) last[1] = d;
		else out.push([d, d]);
	}
	return out;
}

export type ExcelCell = string | number | null;

function round2(v: number | null): number | null {
	return v == null ? null : Math.round(v * 100) / 100;
}

/** 화면과 같은 두 기간·경로 필터로 요약/경로별/일별 시트를 만든다. 비율은 합계로 재계산한 값. */
export function buildExcelSheets(
	current: VisitPeriod,
	compare: VisitPeriod,
	f: PathFilter,
): { summary: ExcelCell[][]; paths: ExcelCell[][]; daily: ExcelCell[][] } {
	const useCompare = compare.status !== 'empty';
	const curK = toKpi(sumRows(filterRows(current.rows, f)));
	const prevK = useCompare ? toKpi(sumRows(filterRows(compare.rows, f))) : null;
	const filterLabel = [f.l1, f.l2, f.l3].filter((x) => x != null).join(' > ') || '전체';
	const summary: ExcelCell[][] = [
		['조회 기간', `${current.date_from} ~ ${current.date_to}`, `수집 ${current.collected_days}/${current.days}일`],
		['비교 기간', `${compare.date_from} ~ ${compare.date_to}`, `수집 ${compare.collected_days}/${compare.days}일`],
		['경로 필터', filterLabel, ''],
		[],
		['지표', '조회 기간', '비교 기간', '증감', '증감률(%)'],
	];
	for (const m of METRICS) {
		const d = kpiDelta(curK, prevK, m.key);
		summary.push([m.label + (m.kind === 'pct' ? '(%)' : ''), round2(d.curr), round2(d.prev), round2(d.diff), round2(d.pct)]);
	}
	const head: ExcelCell[] = ['단계', '경로(1단계)', '경로(2단계)', '경로(3단계)'];
	for (const m of METRICS) head.push(`${m.label}`, `${m.label}(비교)`, `${m.label} 증감`);
	const paths: ExcelCell[][] = [head];
	const tree = buildTree(current.rows, useCompare ? compare.rows : null, f);
	for (const n of flattenTree(tree, 'all')) {
		const row: ExcelCell[] = [n.level, n.path[0] ?? '', n.path[1] ?? '', n.path[2] ?? ''];
		for (const m of METRICS) {
			const d = kpiDelta(n.curr, n.prev, m.key);
			row.push(round2(d.curr), round2(d.prev), round2(d.diff));
		}
		paths.push(row);
	}
	const daily: ExcelCell[][] = [['기간 구분', '날짜', '경로(1단계)', '경로(2단계)', '경로(3단계)', '방문수', '상품결제건수', '판매금액(총)']];
	for (const [label, p] of [['조회', current], ['비교', compare]] as const) {
		for (const r of filterRows(p.rows, f)) {
			daily.push([label, r.date, r.path_level1, r.path_level2, r.path_level3, r.visit_count, r.payment_count, r.sales_amount]);
		}
	}
	return { summary, paths, daily };
}

export type ComparisonState = 'ok' | 'partial' | 'empty';

export function comparisonState(p: VisitPeriod): ComparisonState {
	return p.status;
}

export function formatDeltaText(d: KpiDelta, kind: MetricKind): { text: string; pctText: string | null; dir: 'up' | 'down' | 'flat' | 'none' } {
	if (d.diff == null) return { text: '비교 불가', pctText: null, dir: 'none' };
	const nf0 = new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 0 });
	const nf2 = new Intl.NumberFormat('ko-KR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
	const abs = Math.abs(d.diff);
	const dir = d.diff > 0 ? 'up' : d.diff < 0 ? 'down' : 'flat';
	const arrow = dir === 'up' ? '▲' : dir === 'down' ? '▼' : '-';
	const body = kind === 'pct' ? `${nf2.format(abs)}%p` : kind === 'won' ? `${nf0.format(abs)}원` : nf0.format(abs);
	const pctText = d.pct == null ? (d.prev === 0 ? '이전 0' : null) : `${d.pct > 0 ? '+' : d.pct < 0 ? '-' : ''}${nf2.format(Math.abs(d.pct))}%`;
	return { text: dir === 'flat' ? '변동 없음' : `${arrow} ${body}`, pctText, dir };
}

/** 그래프 Y축 모드. 표시만 바꾸고 KPI·표·엑셀·툴팁 값은 항상 원본이다. */
export type ChartScaleMode = 'smart' | 'full' | 'focus';

/** 최대값의 5% 위를 덮는 가장 작은 고른 눈금(1·2·2.5·3·4·5×10^k 간격, 5칸 이하). */
export function niceScale(max: number): { top: number; ticks: number[] } | null {
	if (!(max > 0)) return null;
	const target = (max * 1.05) / 5;
	const pow = 10 ** Math.floor(Math.log10(target));
	const step = [1, 2, 2.5, 3, 4, 5, 10].map((m) => m * pow).find((s) => s >= target) ?? 10 * pow;
	const count = Math.ceil((max * 1.05) / step);
	const ticks = Array.from({ length: count + 1 }, (_, i) => Number((i * step).toPrecision(12)));
	return { top: ticks[ticks.length - 1] ?? 0, ticks };
}

function quantile(sorted: number[], q: number): number {
	const pos = (sorted.length - 1) * q;
	const lo = Math.floor(pos);
	const hi = Math.ceil(pos);
	const a = sorted[lo] ?? 0;
	const b = sorted[hi] ?? a;
	return a + (b - a) * (pos - lo);
}

export type OutlierInfo = {
	hasOutliers: boolean;
	fullMax: number;
	/** 극단값을 뺀 최대값. 극단값이 없으면 fullMax. */
	focusMax: number;
	threshold: number | null;
	outlierCount: number;
	sampleCount: number;
};

export const OUTLIER_MIN_SAMPLES = 6;

/**
 * 조회·비교 값을 한 표본으로 보고 위쪽 극단값만 찾는다. 미수집(null)은 빼고 실제 0은 포함한다.
 * 기준선 = max(p75 + 3×IQR, 중앙값×2.5, p75×2). 넘는 값이 max(2, 표본의 5%)개 이하이고,
 * 전체 최대값이 나머지 최대값의 1.5배 이상일 때만 극단값으로 본다(꾸준한 증가·고른 분포는 해당 없음).
 */
export function detectHighOutliers(values: Array<number | null | undefined>): OutlierInfo {
	const xs = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v) && v >= 0).sort((a, b) => a - b);
	const fullMax = xs.length ? (xs[xs.length - 1] ?? 0) : 0;
	const none: OutlierInfo = { hasOutliers: false, fullMax, focusMax: fullMax, threshold: null, outlierCount: 0, sampleCount: xs.length };
	if (xs.length < OUTLIER_MIN_SAMPLES) return none;
	const p25 = quantile(xs, 0.25);
	const med = quantile(xs, 0.5);
	const p75 = quantile(xs, 0.75);
	if (!(p75 > 0)) return none;
	const threshold = Math.max(p75 + 3 * (p75 - p25), med * 2.5, p75 * 2);
	const inliers = xs.filter((v) => v <= threshold);
	const outlierCount = xs.length - inliers.length;
	const focusMax = inliers.length ? (inliers[inliers.length - 1] ?? 0) : 0;
	if (outlierCount === 0 || outlierCount > Math.max(2, Math.ceil(xs.length * 0.05)) || !(focusMax > 0) || fullMax < focusMax * 1.5) {
		return { ...none, threshold };
	}
	return { hasOutliers: true, fullMax, focusMax, threshold, outlierCount, sampleCount: xs.length };
}

export type ResolvedScale = {
	/** 실제 적용된 스케일. 상세 확대를 골라도 극단값이 없으면 full. */
	applied: 'full' | 'focus';
	top: number;
	ticks: number[];
	fullTop: number;
	fullTicks: number[];
};

export function resolveChartScale(mode: ChartScaleMode, info: OutlierInfo): ResolvedScale | null {
	const full = niceScale(info.fullMax);
	if (!full) return null;
	const applied = mode !== 'full' && info.hasOutliers ? 'focus' : 'full';
	const focus = applied === 'focus' ? niceScale(info.focusMax) : null;
	const use = focus ?? full;
	return { applied, top: use.top, ticks: use.ticks, fullTop: full.top, fullTicks: full.ticks };
}
