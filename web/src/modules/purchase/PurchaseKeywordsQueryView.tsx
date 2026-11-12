import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { useSearchParams } from 'react-router-dom';
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { AdsDateControls, loadAdsDateState, saveAdsDateState, type AdsDateState } from '../ads/AdsDateControls';
import { normalizeRange, resolveCompareRange, toYmd } from '../ads/dateRangeUtils';
import { readInitialPurchaseKeywordsNavigationQuery } from '../../shared/navigation/analyticsNavigation';
import {
	fetchPurchaseKeywordsQueryDaily,
	fetchPurchaseKeywordsQueryDashboard,
	uploadPurchaseKeywordsQueryReport,
	type PurchaseQueryDashboard,
	type PurchaseQueryRow,
} from './purchaseApi';

type FetchState = { loading: boolean; error: string | null };
type SortKey = 'search_keyword' | 'path_level1' | 'visit_count' | 'payment_count' | 'conversion_rate' | 'sales_amount_gross' | 'payment_unit_price';

type AggRow = {
	search_keyword: string;
	path_level1: string;
	visit_count: number;
	payment_count: number;
	conversion_rate: number | null;
	sales_amount_gross: number;
	payment_unit_price: number | null;
	source_file?: string | null;
};

type KeywordTreeRow = AggRow & {
	children: AggRow[];
};

type VisitChannelRow = {
	path_level1: string;
	visit_count: number;
	payment_count: number;
	sales_amount: number;
	conversion_rate: number | null;
	payment_unit_price: number | null;
};

type DashboardMetric = {
	key: string;
	label: string;
	value: string;
	currValue: number | null | undefined;
	prevValue: number | null | undefined;
	formatter: (n: number) => string;
};

type RankingSection = {
	key: string;
	label: string;
	metricLabel: string;
	total: number;
	formatter: (n: number) => string;
	rows: Array<{ keyword: string; value: number }>;
};

function fmtInt(n: number): string {
	return new Intl.NumberFormat('ko-KR').format(Math.round(Number(n) || 0));
}

function fmtDecimal(n: number | null | undefined, digits: number = 2): string {
	if (n === null || n === undefined || !Number.isFinite(Number(n))) return '계산불가';
	return new Intl.NumberFormat('ko-KR', { maximumFractionDigits: digits }).format(Number(n));
}

function fmtWon(n: number | null | undefined): string {
	if (n === null || n === undefined || !Number.isFinite(Number(n))) return '계산불가';
	return `${fmtInt(Number(n) || 0)}원`;
}

function fmtRate(n: number | null | undefined): string {
	if (n === null || n === undefined || !Number.isFinite(Number(n))) return '계산불가';
	return `${fmtDecimal(Number(n), 2)}%`;
}

function fmtShortWon(n: number | null | undefined): string {
	const value = Number(n) || 0;
	if (Math.abs(value) >= 100000000) return `${fmtDecimal(value / 100000000, 1)}억원`;
	if (Math.abs(value) >= 10000) return `${fmtDecimal(value / 10000, 0)}만원`;
	return fmtWon(value);
}

function calcRate(payments: number, visits: number): number | null {
	return visits > 0 ? (payments / visits) * 100 : null;
}

function calcUnitPrice(amount: number, payments: number): number | null {
	return payments > 0 ? amount / payments : null;
}

function aggregateRows(rows: PurchaseQueryRow[]): AggRow[] {
	const m = new Map<string, AggRow>();
	for (const row of rows || []) {
		const keyword = String(row.search_keyword || '').trim() || '(검색어 없음)';
		const path = String(row.path_level1 || '').trim() || '전체';
		const key = `${keyword}||${path}`;
		const prev = m.get(key);
		if (!prev) {
			m.set(key, {
				search_keyword: keyword,
				path_level1: path,
				visit_count: Number(row.visit_count) || 0,
				payment_count: Number(row.payment_count) || 0,
				sales_amount_gross: Number(row.sales_amount_gross) || 0,
				conversion_rate: null,
				payment_unit_price: null,
				source_file: row.source_file,
			});
		} else {
			prev.visit_count += Number(row.visit_count) || 0;
			prev.payment_count += Number(row.payment_count) || 0;
			prev.sales_amount_gross += Number(row.sales_amount_gross) || 0;
			if (!prev.source_file && row.source_file) prev.source_file = row.source_file;
		}
	}
	return Array.from(m.values()).map((row) => ({
		...row,
		conversion_rate: calcRate(row.payment_count, row.visit_count),
		payment_unit_price: calcUnitPrice(row.sales_amount_gross, row.payment_count),
	}));
}

function aggregateKeywordTree(rows: PurchaseQueryRow[]): KeywordTreeRow[] {
	const byKeyword = new Map<string, PurchaseQueryRow[]>();
	for (const row of rows || []) {
		const keyword = String(row.search_keyword || '').trim() || '(검색어 없음)';
		const list = byKeyword.get(keyword) || [];
		list.push(row);
		byKeyword.set(keyword, list);
	}
	return Array.from(byKeyword.entries()).map(([keyword, keywordRows]) => {
		const total = aggregateRows(keywordRows).reduce(
			(acc, row) => {
				acc.visit_count += row.visit_count;
				acc.payment_count += row.payment_count;
				acc.sales_amount_gross += row.sales_amount_gross;
				if (!acc.source_file && row.source_file) acc.source_file = row.source_file;
				return acc;
			},
			{
				search_keyword: keyword,
				path_level1: '전체',
				visit_count: 0,
				payment_count: 0,
				conversion_rate: null,
				sales_amount_gross: 0,
				payment_unit_price: null,
				source_file: null,
			} as AggRow,
		);
		const children = aggregateRows(keywordRows)
			.map((row) => ({
				...row,
				path_level1: row.path_level1 === '전체' ? '채널 미분류' : row.path_level1,
			}))
			.sort((a, b) => b.sales_amount_gross - a.sales_amount_gross);
		return {
			...total,
			conversion_rate: calcRate(total.payment_count, total.visit_count),
			payment_unit_price: calcUnitPrice(total.sales_amount_gross, total.payment_count),
			children,
		};
	});
}

function aggregateVisitChannels(rows: any[]): VisitChannelRow[] {
	const m = new Map<string, { path_level1: string; visit_count: number; payment_count: number; sales_amount: number }>();
	for (const row of rows || []) {
		const path = String(row?.path_level1 || '').trim() || '기타';
		if (path === '전체') continue;
		const prev = m.get(path) || { path_level1: path, visit_count: 0, payment_count: 0, sales_amount: 0 };
		prev.visit_count += Number(row?.visit_count) || 0;
		prev.payment_count += Number(row?.payment_count) || 0;
		prev.sales_amount += Number(row?.sales_amount) || 0;
		m.set(path, prev);
	}
	return Array.from(m.values())
		.map((row) => ({
			...row,
			conversion_rate: calcRate(row.payment_count, row.visit_count),
			payment_unit_price: calcUnitPrice(row.sales_amount, row.payment_count),
		}))
		.sort((a, b) => b.sales_amount - a.sales_amount);
}

function sortRows(rows: AggRow[], sortKey: SortKey, sortDir: 'asc' | 'desc'): AggRow[] {
	const dir = sortDir === 'asc' ? 1 : -1;
	return [...rows].sort((a: any, b: any) => {
		if (sortKey === 'search_keyword' || sortKey === 'path_level1') {
			return String(a[sortKey] ?? '').localeCompare(String(b[sortKey] ?? '')) * dir;
		}
		return ((Number(a[sortKey]) || 0) - (Number(b[sortKey]) || 0)) * dir;
	});
}

function deltaText(curr: number | null | undefined, prev: number | null | undefined, formatter: (n: number) => string): string {
	const c = Number(curr) || 0;
	const p = Number(prev) || 0;
	const diff = c - p;
	if (diff === 0) return '이전기간 대비 0';
	const sign = diff > 0 ? '+' : '-';
	const pct = p > 0 ? ` (${sign}${Math.abs((diff / p) * 100).toFixed(1)}%)` : '';
	return `이전기간 대비 ${sign}${formatter(Math.abs(diff))}${pct}`;
}

function deltaBadge(curr: number | null | undefined, prev: number | null | undefined, formatter: (n: number) => string): JSX.Element {
	const c = Number(curr) || 0;
	const p = Number(prev) || 0;
	const diff = c - p;
	const tone = diff > 0 ? 'rgba(37,99,235,0.32)' : diff < 0 ? 'rgba(185,28,28,0.32)' : 'rgba(75,85,99,0.35)';
	const color = diff > 0 ? '#93c5fd' : diff < 0 ? '#fca5a5' : '#cbd5e1';
	const sign = diff > 0 ? '▲' : diff < 0 ? '▼' : '±';
	const pct = p > 0 && diff !== 0 ? ` (${diff > 0 ? '+' : '-'}${Math.abs((diff / p) * 100).toFixed(1)}%)` : '';
	return (
		<span style={{ display: 'inline-flex', marginTop: 3, padding: '1px 6px', borderRadius: 999, background: tone, color, fontSize: 10, fontWeight: 900, whiteSpace: 'nowrap' }}>
			{sign} {formatter(Math.abs(diff))}{pct}
		</span>
	);
}

function metricCell(value: number | null | undefined, prev: number | null | undefined, formatter: (n: number) => string): JSX.Element {
	return (
		<div style={{ display: 'grid', justifyItems: 'end', gap: 1 }}>
			<span>{formatter(Number(value) || 0)}</span>
			{deltaBadge(value, prev, formatter)}
		</div>
	);
}

function rateMetricCell(value: number | null | undefined, prev: number | null | undefined): JSX.Element {
	return metricCell(value ?? 0, prev ?? 0, (n) => `${fmtDecimal(n, 2)}%`);
}

function rowKey(row: Pick<AggRow, 'search_keyword' | 'path_level1'>): string {
	return `${String(row.search_keyword || '').trim()}||${String(row.path_level1 || '').trim()}`;
}

function rankKeywordRows(rows: KeywordTreeRow[], metric: keyof Pick<AggRow, 'visit_count' | 'payment_count' | 'conversion_rate' | 'sales_amount_gross' | 'payment_unit_price'>): Array<{ keyword: string; value: number }> {
	return [...rows]
		.map((row) => ({ keyword: row.search_keyword, value: Number(row[metric]) || 0 }))
		.filter((row) => row.value > 0)
		.sort((a, b) => b.value - a.value)
		.slice(0, 3);
}

export function PurchaseKeywordsView(props: { apiBaseUrl: string }): JSX.Element {
	const [dateState, setDateState] = useState<AdsDateState>(() => loadAdsDateState());
	const [searchParams, setSearchParams] = useSearchParams();
	const initialNavigationQuery = useMemo(
		() => readInitialPurchaseKeywordsNavigationQuery(`?${searchParams.toString()}`),
		[searchParams],
	);
	const [fetchState, setFetchState] = useState<FetchState>({ loading: false, error: null });
	const [dashboard, setDashboard] = useState<PurchaseQueryDashboard | null>(null);
	const [prevDashboard, setPrevDashboard] = useState<PurchaseQueryDashboard | null>(null);
	const [detailRows, setDetailRows] = useState<PurchaseQueryRow[]>([]);
	const [prevDetailRows, setPrevDetailRows] = useState<PurchaseQueryRow[]>([]);
	const [dailyRows, setDailyRows] = useState<PurchaseQueryRow[]>([]);
	const [visitChannels, setVisitChannels] = useState<VisitChannelRow[]>([]);
	const [keywordFilter, setKeywordFilter] = useState<string>(() => initialNavigationQuery.keyword);
	const [pathFilter, setPathFilter] = useState<string>('');
	const [sortKey, setSortKey] = useState<SortKey>('sales_amount_gross');
	const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');
	const [expandedKeywords, setExpandedKeywords] = useState<Record<string, boolean>>({});
	const [uploadState, setUploadState] = useState<{ busy: boolean; message: string | null }>({ busy: false, message: null });
	const uploadInputRef = useRef<HTMLInputElement | null>(null);

	const productParam = initialNavigationQuery.productName;
	const keywordParam = initialNavigationQuery.keyword;

	const range = useMemo(() => normalizeRange(dateState.range), [dateState.range]);
	const fromYmd = useMemo(() => toYmd(range.from), [range.from]);
	const toYmdValue = useMemo(() => toYmd(range.to), [range.to]);
	const prevRange = useMemo(() => resolveCompareRange(range, dateState.compareMode, dateState.compareRange), [range, dateState.compareMode, dateState.compareRange]);
	const prevFromYmd = useMemo(() => toYmd(prevRange.from), [prevRange.from]);
	const prevToYmd = useMemo(() => toYmd(prevRange.to), [prevRange.to]);

	const appliedFilters = useMemo(() => {
		const filters: Record<string, string> = {};
		if (keywordFilter.trim()) filters.keyword = keywordFilter.trim();
		if (pathFilter.trim()) filters.path_level1 = pathFilter.trim();
		return filters;
	}, [keywordFilter, pathFilter]);

	const refresh = useCallback(async () => {
		setFetchState({ loading: true, error: null });
		try {
			const [dash, prevDash, detail, prevDetail, daily, visitChannelRes] = await Promise.all([
				fetchPurchaseKeywordsQueryDashboard({
					apiBaseUrl: props.apiBaseUrl,
					from: fromYmd,
					to: toYmdValue,
					filters: appliedFilters,
					limitKeywords: 20,
				}),
				fetchPurchaseKeywordsQueryDashboard({
					apiBaseUrl: props.apiBaseUrl,
					from: prevFromYmd,
					to: prevToYmd,
					filters: appliedFilters,
					limitKeywords: 20,
				}),
				fetchPurchaseKeywordsQueryDaily({
					apiBaseUrl: props.apiBaseUrl,
					from: prevFromYmd,
					to: prevToYmd,
					rowType: 'QUERY_DETAIL',
					filters: appliedFilters,
					limit: 10000,
				}),
				fetchPurchaseKeywordsQueryDaily({
					apiBaseUrl: props.apiBaseUrl,
					from: fromYmd,
					to: toYmdValue,
					rowType: 'QUERY_DETAIL',
					filters: appliedFilters,
					limit: 10000,
				}),
				fetchPurchaseKeywordsQueryDaily({
					apiBaseUrl: props.apiBaseUrl,
					from: fromYmd,
					to: toYmdValue,
					rowType: 'DAILY_TOTAL',
					filters: pathFilter ? { path_level1: pathFilter } : undefined,
					limit: 10000,
				}),
				axios
					.get(`${props.apiBaseUrl}/store-visit/path/analysis`, {
						params: { date_from: fromYmd, date_to: toYmdValue },
						timeout: 60000,
					})
					.then((res) => res.data)
					.catch(() => null),
			]);
			setDashboard(dash);
			setPrevDashboard(prevDash);
			setDetailRows(detail.rows || []);
			setPrevDetailRows(prevDetail.rows || []);
			setDailyRows(daily.rows || []);
			setVisitChannels(aggregateVisitChannels(visitChannelRes?.current?.rows || []));
			setFetchState({ loading: false, error: null });
		} catch (e: any) {
			const msg = String(e?.response?.data?.detail ?? e?.message ?? e ?? '데이터를 불러오지 못했습니다.');
			setFetchState({ loading: false, error: msg });
		}
	}, [props.apiBaseUrl, fromYmd, toYmdValue, prevFromYmd, prevToYmd, appliedFilters, pathFilter]);

	useEffect(() => {
		void refresh();
	}, [refresh]);

	const onDateChange = useCallback((next: AdsDateState) => {
		setDateState(next);
		saveAdsDateState(next);
	}, []);

	const totals = dashboard?.totals ?? {
		visit_count: 0,
		payment_count: 0,
		conversion_rate: null,
		sales_amount_gross: 0,
		payment_unit_price: null,
	};
	const prevTotals = prevDashboard?.totals ?? {
		visit_count: 0,
		payment_count: 0,
		conversion_rate: null,
		sales_amount_gross: 0,
		payment_unit_price: null,
	};

	const aggregatedRows = useMemo(() => aggregateKeywordTree(detailRows), [detailRows]);
	const prevAggregatedRows = useMemo(() => aggregateKeywordTree(prevDetailRows), [prevDetailRows]);
	const prevRowByKey = useMemo(() => {
		const m = new Map<string, AggRow>();
		for (const row of prevAggregatedRows) {
			m.set(rowKey(row), row);
			for (const child of row.children || []) m.set(rowKey({ search_keyword: row.search_keyword, path_level1: child.path_level1 }), child);
		}
		return m;
	}, [prevAggregatedRows]);
	const sortedRows = useMemo(() => sortRows(aggregatedRows, sortKey, sortDir) as KeywordTreeRow[], [aggregatedRows, sortKey, sortDir]);
	const topRows = useMemo(() => sortedRows.slice(0, 20), [sortedRows]);
	const dashboardMetrics = useMemo<DashboardMetric[]>(
		() => [
			{ key: 'visit_count', label: '방문수', value: `${fmtInt(totals.visit_count)}건`, currValue: totals.visit_count, prevValue: prevTotals.visit_count, formatter: (n) => `${fmtInt(n)}건` },
			{ key: 'payment_count', label: '상품결제건수', value: `${fmtInt(totals.payment_count)}건`, currValue: totals.payment_count, prevValue: prevTotals.payment_count, formatter: (n) => `${fmtInt(n)}건` },
			{ key: 'conversion_rate', label: '구매전환율', value: fmtRate(totals.conversion_rate), currValue: totals.conversion_rate, prevValue: prevTotals.conversion_rate, formatter: (n) => `${fmtDecimal(n, 2)}%` },
			{ key: 'sales_amount_gross', label: '판매금액(총)', value: fmtShortWon(totals.sales_amount_gross), currValue: totals.sales_amount_gross, prevValue: prevTotals.sales_amount_gross, formatter: fmtShortWon },
			{ key: 'payment_unit_price', label: '상품결제단가', value: fmtShortWon(totals.payment_unit_price), currValue: totals.payment_unit_price, prevValue: prevTotals.payment_unit_price, formatter: fmtShortWon },
		],
		[totals, prevTotals],
	);
	const rankingSections = useMemo<RankingSection[]>(
		() => [
			{ key: 'visit_count', label: '방문수', metricLabel: '방문 수', total: Number(totals.visit_count) || 0, formatter: (n) => `${fmtInt(n)}건`, rows: rankKeywordRows(aggregatedRows, 'visit_count') },
			{ key: 'payment_count', label: '상품결제건수', metricLabel: '상품결제건수', total: Number(totals.payment_count) || 0, formatter: (n) => `${fmtInt(n)}건`, rows: rankKeywordRows(aggregatedRows, 'payment_count') },
			{ key: 'conversion_rate', label: '구매전환율', metricLabel: '구매전환율', total: 100, formatter: (n) => `${fmtDecimal(n, 2)}%`, rows: rankKeywordRows(aggregatedRows, 'conversion_rate') },
			{ key: 'sales_amount_gross', label: '판매금액(총)', metricLabel: '판매금액(총)', total: Number(totals.sales_amount_gross) || 0, formatter: fmtShortWon, rows: rankKeywordRows(aggregatedRows, 'sales_amount_gross') },
			{ key: 'payment_unit_price', label: '상품결제단가', metricLabel: '상품결제단가', total: Math.max(...aggregatedRows.map((row) => Number(row.payment_unit_price) || 0), 0), formatter: fmtShortWon, rows: rankKeywordRows(aggregatedRows, 'payment_unit_price') },
		],
		[aggregatedRows, totals],
	);
	const pathOptions = useMemo(() => Array.from(new Set(detailRows.map((r) => String(r.path_level1 || '전체')).filter(Boolean))).sort(), [detailRows]);
	const latestSourceFile = useMemo(() => detailRows.find((r) => r.source_file)?.source_file || dailyRows.find((r) => r.source_file)?.source_file || '', [detailRows, dailyRows]);
	const fallbackDailyRows = useMemo(() => {
		const m = new Map<string, { date: string; visit_count: number; payment_count: number; sales_amount_gross: number }>();
		for (const row of detailRows || []) {
			const d = String(row.date || '').trim();
			if (!d) continue;
			const prev = m.get(d) || { date: d, visit_count: 0, payment_count: 0, sales_amount_gross: 0 };
			prev.visit_count += Number(row.visit_count) || 0;
			prev.payment_count += Number(row.payment_count) || 0;
			prev.sales_amount_gross += Number(row.sales_amount_gross) || 0;
			m.set(d, prev);
		}
		return Array.from(m.values());
	}, [detailRows]);
	const chartRows = useMemo(
		() =>
			[...(dailyRows.length ? dailyRows : fallbackDailyRows)]
				.sort((a, b) => String(a.date).localeCompare(String(b.date)))
				.map((row) => ({
					date: row.date,
					방문수: Number(row.visit_count) || 0,
					결제건수: Number(row.payment_count) || 0,
					판매금액: Number(row.sales_amount_gross) || 0,
				})),
		[dailyRows, fallbackDailyRows],
	);

	const uploadFile = useCallback(
		async (file: File | null) => {
			if (!file) return;
			setUploadState({ busy: true, message: '검색어 성과 엑셀 업로드 중...' });
			try {
				const res = await uploadPurchaseKeywordsQueryReport({
					apiBaseUrl: props.apiBaseUrl,
					file,
					expectedDateFrom: fromYmd,
					expectedDateTo: toYmdValue,
					source: 'smartstore_query_upload',
				});
				setUploadState({
					busy: false,
					message: `업로드 완료: ${String(res?.processed_dates?.join(', ') || res?.dates?.join(', ') || '-')} · 저장 ${fmtInt(Number(res?.inserted_total) || 0)}건`,
				});
				await refresh();
			} catch (e: any) {
				const detail = e?.response?.data?.detail;
				const msg = typeof detail === 'string' ? detail : detail?.messages?.join(' / ') || e?.message || '업로드 실패';
				setUploadState({ busy: false, message: `업로드 실패: ${String(msg)}` });
			} finally {
				if (uploadInputRef.current) uploadInputRef.current.value = '';
			}
		},
		[props.apiBaseUrl, fromYmd, toYmdValue, refresh],
	);

	const toggleSort = (nextKey: SortKey) => {
		if (sortKey === nextKey) {
			setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
			return;
		}
		setSortKey(nextKey);
		setSortDir(nextKey === 'search_keyword' || nextKey === 'path_level1' ? 'asc' : 'desc');
	};

	const sortMark = (key: SortKey) => (sortKey === key ? (sortDir === 'asc' ? '▲' : '▼') : '');

	return (
		<div>
			{(productParam || keywordParam) ? (
				<div className="card" style={{ padding: 10, marginBottom: 10, border: '1px solid rgba(34,197,94,0.35)', background: 'rgba(34,197,94,0.06)' }}>
					<div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
						<div style={{ fontSize: 12, color: '#cbd5e1' }}>
							{productParam ? (
								<>
									상품 연결 요청: <b style={{ color: '#e2e8f0' }}>{productParam}</b> · 신규 검색어 성과에는 상품ID가 없어 상품별 성과로 연결하지 않습니다.
								</>
							) : null}
							{productParam && keywordParam ? ' / ' : null}
							{keywordParam ? (
								<>
									키워드 필터 적용됨: <b style={{ color: '#e2e8f0' }}>{keywordParam}</b>
								</>
							) : null}
						</div>
						<button
							type="button"
							className="btn-ghost"
							style={{ fontSize: 11, padding: '2px 8px' }}
							onClick={() => {
								const next = new URLSearchParams(searchParams);
								next.delete('product');
								next.delete('keyword');
								setSearchParams(next, { replace: true } as any);
								setKeywordFilter('');
							}}
						>
							필터 해제
						</button>
					</div>
				</div>
			) : null}

			<div className="card" style={{ marginBottom: 12 }}>
				<div className="pk-topbar">
					<div className="pk-topbar-left">
						<div className="pk-title-row">
							<div className="card-title pk-title-main">구매 키워드 분석</div>
							<div className="pk-title-sub">: 네이버 검색어 유입·구매 성과 분석</div>
						</div>
						<div className="pk-uploadline">
							<input
								ref={uploadInputRef}
								type="file"
								accept=".xlsx,.xls"
								style={{ display: 'none' }}
								onChange={(e) => void uploadFile(e.target.files?.[0] ?? null)}
							/>
							<button type="button" className="btn-primary pk-upload-btn" onClick={() => uploadInputRef.current?.click()} disabled={uploadState.busy}>
								엑셀업로드
							</button>
						</div>
					</div>
					<div className="pk-topbar-right">
						<div className="pk-period">
							<AdsDateControls value={dateState} onChange={onDateChange} />
						</div>
					</div>
				</div>
				<div className="pk-status">
					<div className="pk-status-left">{uploadState.message || '수집 실행은 설정 > 수집 메뉴의 구매 키워드 카드에서 관리합니다.'}</div>
					<div className="pk-status-right">
						기준 {fromYmd} ~ {toYmdValue} · 비교 {prevFromYmd} ~ {prevToYmd} · 출처 {dashboard?.source_used || '-'}
					</div>
				</div>
				{latestSourceFile ? <div style={{ marginTop: 6, fontSize: 11, color: '#94a3b8' }}>마지막 수집 파일: {latestSourceFile}</div> : null}
				{fetchState.error ? <div style={{ marginTop: 8, color: '#fca5a5', fontSize: 12 }}>조회 오류: {fetchState.error}</div> : null}
			</div>

			<div className="card pk-dashboard" style={{ marginBottom: 12 }}>
				<div className="card-title">분석지표</div>
				<div className="pk-dashboard-caption">
					검색 분석 시작일과 종료일 기준 검색어별 성과를 제공합니다.
				</div>
				<div className="pk-metric-grid">
					{dashboardMetrics.map((metric) => (
						<div key={metric.key} className="pk-metric-card">
							<div className="pk-metric-label">{metric.label}</div>
							<div className="pk-metric-value">{metric.value}</div>
							<div className="pk-metric-delta">비교기간 대비 {deltaBadge(metric.currValue, metric.prevValue, metric.formatter)}</div>
						</div>
					))}
				</div>
				<div className="pk-rank-title">
					지표별 랭킹 확인하기 <span>주요지표별 전체 검색어 기준 검색어의 랭킹을 제공합니다.</span>
				</div>
				<div className="pk-rank-grid">
					{rankingSections.map((section) => {
						const top = section.rows[0];
						const share = top && section.total > 0 ? (top.value / section.total) * 100 : 0;
						return (
							<div key={section.key} className="pk-rank-card">
								<div className="pk-rank-card-label">{section.label}</div>
								{top ? (
									<>
										<div className="pk-rank-first">1위</div>
										<div className="pk-rank-keyword">{top.keyword}</div>
										<div className="pk-rank-meta">
											<span>{section.metricLabel}</span>
											<b>{section.formatter(top.value)}</b>
										</div>
										<div className="pk-rank-meta">
											<span>전체 대비</span>
											<b>{fmtDecimal(share, 1)}%</b>
										</div>
										<div className="pk-rank-list">
											{section.rows.slice(1).map((row, idx) => (
												<div key={row.keyword} className="pk-rank-row">
													<span>{idx + 2}위&nbsp;&nbsp;{row.keyword}</span>
													<b>{section.formatter(row.value)}</b>
												</div>
											))}
										</div>
									</>
								) : (
									<div className="pk-rank-empty">표시할 랭킹 데이터가 없습니다.</div>
								)}
							</div>
						);
					})}
				</div>
			</div>

			<div className="card" style={{ marginBottom: 12 }}>
				<div className="card-title">기간별 성과 추이</div>
				<div className="card-caption">일별 전체 행만 사용합니다. 기간 전체와 검색어 상세를 함께 더하지 않습니다.</div>
				<div className="ss-chart">
					{chartRows.length ? (
						<ResponsiveContainer width="100%" height="100%">
							<LineChart data={chartRows} margin={{ left: 8, right: 18, top: 10, bottom: 8 }}>
								<CartesianGrid stroke="rgba(148,163,184,0.18)" strokeDasharray="3 3" />
								<XAxis dataKey="date" tick={{ fill: '#94a3b8', fontSize: 11 }} />
								<YAxis yAxisId="left" tick={{ fill: '#94a3b8', fontSize: 11 }} tickFormatter={(v) => fmtInt(Number(v) || 0)} />
								<YAxis yAxisId="right" orientation="right" tick={{ fill: '#94a3b8', fontSize: 11 }} tickFormatter={(v) => fmtInt(Number(v) || 0)} />
								<Tooltip formatter={(value: any, name: any) => (String(name) === '판매금액' ? fmtWon(Number(value) || 0) : fmtInt(Number(value) || 0))} />
								<Legend wrapperStyle={{ fontSize: 11 }} />
								<Line yAxisId="left" type="monotone" dataKey="방문수" stroke="#60a5fa" dot={false} strokeWidth={2} isAnimationActive={false} />
								<Line yAxisId="left" type="monotone" dataKey="결제건수" stroke="#34d399" dot={false} strokeWidth={2} isAnimationActive={false} />
								<Line yAxisId="right" type="monotone" dataKey="판매금액" stroke="#fbbf24" dot={false} strokeWidth={2} isAnimationActive={false} />
							</LineChart>
						</ResponsiveContainer>
					) : (
						<div style={{ fontSize: 12, color: '#94a3b8', padding: 12 }}>표시할 일별 데이터가 없습니다.</div>
					)}
				</div>
			</div>

			<div className="card">
				<div className="card-title">검색어 상세 내역</div>
				<div className="card-caption">검색어와 방문경로 기준으로 기간 내 성과를 합산합니다. 전환율과 단가는 합계 기준으로 다시 계산합니다.</div>
				<div className="purchase-filterbar" style={{ gridTemplateColumns: 'minmax(180px, 1fr) minmax(180px, 1fr) repeat(5, minmax(90px, 0.7fr))' }}>
					<div>
						<label className="field-label">검색어(포함)</label>
						<input className="input" value={keywordFilter} onChange={(e) => setKeywordFilter(e.target.value)} placeholder="예: 헤나, 염색약" />
					</div>
					<div>
						<label className="field-label">방문경로</label>
						<select className="input" value={pathFilter} onChange={(e) => setPathFilter(e.target.value)}>
							<option value="">전체</option>
							{pathOptions.map((path) => (
								<option key={path} value={path}>
									{path}
								</option>
							))}
						</select>
					</div>
				</div>
				<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 10, marginBottom: 8 }}>
					<div style={{ fontSize: 12, color: '#94a3b8' }}>
						총 {fmtInt(sortedRows.length)}건 · 방문 {fmtInt(sortedRows.reduce((a, r) => a + r.visit_count, 0))} · 결제 {fmtInt(sortedRows.reduce((a, r) => a + r.payment_count, 0))} · 판매금액{' '}
						{fmtWon(sortedRows.reduce((a, r) => a + r.sales_amount_gross, 0))}
					</div>
					{fetchState.loading ? <div style={{ fontSize: 12, color: '#cbd5e1', fontWeight: 900 }}>로딩중...</div> : null}
				</div>
				<div className="purchase-table-wrap">
					<table className="table purchase-table" aria-label="purchase-keywords-query-table">
						<thead>
							<tr>
								<th className="sortable" onClick={() => toggleSort('search_keyword')}>검색어 {sortMark('search_keyword')}</th>
								<th className="sortable" onClick={() => toggleSort('path_level1')}>방문경로 {sortMark('path_level1')}</th>
								<th className="num sortable" onClick={() => toggleSort('visit_count')}>방문수 {sortMark('visit_count')}</th>
								<th className="num sortable" onClick={() => toggleSort('payment_count')}>상품결제건수 {sortMark('payment_count')}</th>
								<th className="num sortable" onClick={() => toggleSort('conversion_rate')}>구매전환율 {sortMark('conversion_rate')}</th>
								<th className="num sortable" onClick={() => toggleSort('sales_amount_gross')}>판매금액(총) {sortMark('sales_amount_gross')}</th>
								<th className="num sortable" onClick={() => toggleSort('payment_unit_price')}>상품결제단가 {sortMark('payment_unit_price')}</th>
							</tr>
						</thead>
						<tbody>
							{topRows.map((row) => {
								const expandableChildren = row.children || [];
								const isExpanded = Boolean(expandedKeywords[row.search_keyword]);
								const canExpand = expandableChildren.length > 0;
								const prev = prevRowByKey.get(rowKey(row));
								return (
									<React.Fragment key={row.search_keyword}>
										<tr>
											<td className="cell-ellipsis">
												{canExpand ? (
													<button
														type="button"
														className="btn-ghost"
														aria-label={`${row.search_keyword} 유입채널 ${isExpanded ? '접기' : '펼치기'}`}
														onClick={() => setExpandedKeywords((prev) => ({ ...prev, [row.search_keyword]: !prev[row.search_keyword] }))}
														style={{ padding: '1px 6px', marginRight: 6, fontWeight: 900 }}
													>
														{isExpanded ? '-' : '+'}
													</button>
												) : (
													<span style={{ display: 'inline-block', width: 30 }} />
												)}
												{row.search_keyword}
											</td>
											<td className="cell-ellipsis">전체</td>
											<td className="num">{metricCell(row.visit_count, prev?.visit_count, fmtInt)}</td>
											<td className="num">{metricCell(row.payment_count, prev?.payment_count, fmtInt)}</td>
											<td className="num">{rateMetricCell(row.conversion_rate, prev?.conversion_rate)}</td>
											<td className="num">{metricCell(row.sales_amount_gross, prev?.sales_amount_gross, fmtWon)}</td>
											<td className="num">{metricCell(row.payment_unit_price, prev?.payment_unit_price, fmtWon)}</td>
										</tr>
										{isExpanded
											? expandableChildren.map((child) => {
												const childPrev = prevRowByKey.get(rowKey({ search_keyword: row.search_keyword, path_level1: child.path_level1 }));
												return (
													<tr key={`${row.search_keyword}-${child.path_level1}`} style={{ background: 'rgba(15,23,42,0.45)' }}>
														<td className="cell-ellipsis" style={{ color: '#94a3b8', paddingLeft: 38 }}>└</td>
														<td className="cell-ellipsis">{child.path_level1}</td>
														<td className="num">{metricCell(child.visit_count, childPrev?.visit_count, fmtInt)}</td>
														<td className="num">{metricCell(child.payment_count, childPrev?.payment_count, fmtInt)}</td>
														<td className="num">{rateMetricCell(child.conversion_rate, childPrev?.conversion_rate)}</td>
														<td className="num">{metricCell(child.sales_amount_gross, childPrev?.sales_amount_gross, fmtWon)}</td>
														<td className="num">{metricCell(child.payment_unit_price, childPrev?.payment_unit_price, fmtWon)}</td>
													</tr>
												);
											})
											: null}
									</React.Fragment>
								);
							})}
							{topRows.length === 0 ? (
								<tr>
									<td colSpan={7} style={{ padding: 10, color: '#94a3b8' }}>
										데이터가 없습니다. 기간/필터를 조정하거나 검색어 성과 엑셀을 수집하세요.
									</td>
								</tr>
							) : null}
						</tbody>
					</table>
				</div>
				<div style={{ marginTop: 8, fontSize: 11, color: '#94a3b8' }}>
					표시는 상위 20건입니다. 전환율·단가 순위는 방문수와 결제건수를 함께 확인하세요.
				</div>
			</div>

			<div className="card" style={{ marginTop: 12 }}>
				<div className="card-title">유입 채널별 참고 성과</div>
				<div className="card-caption">
					신규 검색어 성과 원본에 방문경로 컬럼이 없으면 검색어 상세는 `전체`로 저장됩니다. 아래 표는 같은 기간의 스토어 방문 경로 수집 데이터를 채널별로 합산한 참고 지표입니다.
				</div>
				<div className="purchase-table-wrap">
					<table className="table purchase-table" aria-label="purchase-keywords-visit-channel-table">
						<thead>
							<tr>
								<th>유입 채널</th>
								<th className="num">방문수</th>
								<th className="num">상품결제건수</th>
								<th className="num">구매전환율</th>
								<th className="num">판매금액(총)</th>
								<th className="num">상품결제단가</th>
							</tr>
						</thead>
						<tbody>
							{visitChannels.slice(0, 20).map((row) => (
								<tr key={row.path_level1}>
									<td className="cell-ellipsis">{row.path_level1}</td>
									<td className="num">{fmtInt(row.visit_count)}</td>
									<td className="num">{fmtInt(row.payment_count)}</td>
									<td className="num">{fmtRate(row.conversion_rate)}</td>
									<td className="num">{fmtWon(row.sales_amount)}</td>
									<td className="num">{fmtWon(row.payment_unit_price)}</td>
								</tr>
							))}
							{visitChannels.length === 0 ? (
								<tr>
									<td colSpan={6} style={{ padding: 10, color: '#94a3b8' }}>
										같은 기간의 스토어 방문 경로 데이터가 없거나 아직 수집되지 않았습니다.
									</td>
								</tr>
							) : null}
						</tbody>
					</table>
				</div>
			</div>

		</div>
	);
}
