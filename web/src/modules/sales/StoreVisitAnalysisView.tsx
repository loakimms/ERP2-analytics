import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { format, parseISO, subDays } from 'date-fns';
import { useNavigate } from 'react-router-dom';
import { Bar, CartesianGrid, Cell, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { AdsDateControls, type AdsDateState } from '../ads/AdsDateControls';
import { fromYmd, normalizeRange, toYmd } from '../ads/dateRangeUtils';
import { formatInt, formatPct, formatWon } from '../ads/format';
import {
	METRICS,
	OTHER_GROUP,
	buildCompareSeries,
	buildExcelSheets,
	buildPreviousBucketSeries,
	buildSeries,
	buildTree,
	detectHighOutliers,
	filterRows,
	flattenTree,
	formatDeltaText,
	groupByChild,
	integrityCheck,
	kpiDelta,
	missingSegments,
	previousBucketsFrom,
	rankGroups,
	resolveChartScale,
	sortTree,
	sumRows,
	toKpi,
	type Bucket,
	type ChartScaleMode,
	type Kpi,
	type KpiDelta,
	type MetricKey,
	type MetricKind,
	type PathFilter,
	type TreeNode,
	type VisitAnalysisResponse,
	type VisitJob,
	type VisitPeriod,
} from './storeVisitAnalysis';

const PALETTE = ['#60a5fa', '#34d399', '#fbbf24', '#f472b6', '#a78bfa', '#f87171', '#22d3ee', '#a3e635', '#94a3b8'];
const COMPARE_LINE = '#e5e7eb';
const TREND_POINT_MIN_PX = 30;
const DATA_COLLECTION_PATH = '/analytics/settings/data-collection';

const JOB_STATUS_LABEL: Record<string, string> = {
	SUCCESS: '성공',
	FAILED: '실패',
	PARTIAL: '일부 실패',
	QUEUED: '대기',
	STARTED: '시작',
	CLAIMED: '수집 중',
	UPLOADING: '업로드 중',
	WAITING_USER: '로그인 대기',
	SKIPPED: '건너뜀',
	CANCELLED: '취소',
};

function fmtMetric(v: number | null, kind: MetricKind): string {
	if (v == null) return '-';
	return kind === 'won' ? formatWon(v) : kind === 'pct' ? formatPct(v) : formatInt(v);
}

function fmtDateTime(raw?: string | null): string {
	if (!raw) return '-';
	const d = new Date(raw);
	if (!Number.isFinite(d.getTime())) return String(raw);
	return d.toLocaleString('ko-KR', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

function dotRange(from: string, to: string): string {
	const f = (s: string) => s.replace(/-/g, '.');
	return from === to ? f(from) : `${f(from)} ~ ${f(to)}`;
}

function segmentsText(dates: string[], max = 4): string {
	const segs = missingSegments(dates);
	const head = segs.slice(0, max).map(([a, b]) => dotRange(a, b));
	return segs.length > max ? `${head.join(', ')} 외 ${segs.length - max}구간` : head.join(', ');
}

function DeltaBadge(props: { delta: KpiDelta; kind: MetricKind; compareUnavailable?: boolean }): JSX.Element {
	if (props.compareUnavailable) return <span className="delta-badge na">비교 없음</span>;
	const t = formatDeltaText(props.delta, props.kind);
	const cls = t.dir === 'up' ? 'up' : t.dir === 'down' ? 'down' : t.dir === 'flat' ? 'flat' : 'na';
	return (
		<span className={`delta-badge ${cls}`} title="비교 기간 대비 증감">
			<span className="delta-diff">{t.text}</span>
			{t.pctText ? <span className="delta-pct">({t.pctText})</span> : null}
		</span>
	);
}

function PeriodStateBadge(props: { label: string; period: VisitPeriod }): JSX.Element {
	const { period } = props;
	const tone =
		period.status === 'ok'
			? { color: '#86efac', border: 'rgba(34,197,94,0.35)', text: '정상' }
			: period.status === 'partial'
				? { color: '#fcd34d', border: 'rgba(250,204,21,0.4)', text: `일부 누락 ${period.days - period.collected_days}일` }
				: { color: '#fca5a5', border: 'rgba(248,113,113,0.45)', text: '미수집' };
	return (
		<span
			data-testid={`period-state-${props.label === '조회 기간' ? 'current' : 'compare'}`}
			style={{ display: 'inline-flex', gap: 6, alignItems: 'center', fontSize: 12, fontWeight: 800, padding: '3px 8px', borderRadius: 999, border: `1px solid ${tone.border}`, color: tone.color }}
		>
			{props.label} {tone.text} · {period.collected_days}/{period.days}일
		</span>
	);
}

type ChartMetric = 'visit' | 'sales' | 'payment' | 'cvr' | 'unitPrice';

/** 툴팁 한 줄의 비교 기간 대비 차이. 비교 값이 없으면 아무것도 그리지 않는다. */
function TooltipDelta(props: { curr: number; prev: number | null | undefined; kind: MetricKind }): JSX.Element | null {
	if (props.prev == null) return null;
	const diff = props.curr - props.prev;
	const dir = diff > 0 ? 'up' : diff < 0 ? 'down' : 'flat';
	const color = dir === 'up' ? '#93c5fd' : dir === 'down' ? '#fca5a5' : 'rgba(148,163,184,0.85)';
	const pct = props.prev !== 0 ? (diff / Math.abs(props.prev)) * 100 : null;
	const text = dir === 'flat' ? '-' : `${dir === 'up' ? '▲' : '▼'}${compactMetric(Math.abs(diff), props.kind)}`;
	return (
		<span data-testid="tooltip-delta" style={{ color, fontSize: 11, fontWeight: 700, minWidth: 92, textAlign: 'right' }}>
			{text}
			{dir !== 'flat' && pct != null ? ` (${pct > 0 ? '+' : '-'}${Math.abs(pct).toFixed(1)}%)` : ''}
		</span>
	);
}

export function StackedTooltip(props: any): JSX.Element | null {
	const { active, payload, groups, metricKind, compareLabelOf } = props;
	if (!active || !payload?.length) return null;
	const d = payload[0].payload as any;
	const cmpValues: Record<string, number | null> | null = d.compareValues ?? null;
	return (
		<div style={{ background: '#0b1220', border: '1px solid rgba(148,163,184,0.25)', borderRadius: 10, padding: '8px 10px', fontSize: 12, minWidth: cmpValues ? 300 : 200 }}>
			<div style={{ fontWeight: 900, marginBottom: 4 }}>
				{d.rangeLabel} {d.partialDays ? <span style={{ color: '#fcd34d' }}>(수집 {d.collectedDays}/{d.dayCount}일)</span> : null}
			</div>
			{d.missing ? (
				<div style={{ color: '#fca5a5' }}>미수집(0과 다름)</div>
			) : (
				<>
					{(groups as string[]).map((g, i) => (
						<div key={g} style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}>
							<span style={{ color: PALETTE[i % PALETTE.length] }}>{g}</span>
							<span style={{ display: 'flex', gap: 8 }}>
								<span>{fmtMetric(d.values?.[g] ?? 0, metricKind)}</span>
								{cmpValues ? <TooltipDelta curr={d.values?.[g] ?? 0} prev={cmpValues[g] ?? 0} kind={metricKind} /> : null}
							</span>
						</div>
					))}
					<div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, borderTop: '1px solid rgba(148,163,184,0.2)', marginTop: 4, paddingTop: 4, fontWeight: 900 }}>
						<span>합계</span>
						<span style={{ display: 'flex', gap: 8 }}>
							<span>{fmtMetric(d.total, metricKind)}</span>
							{cmpValues ? <TooltipDelta curr={d.total ?? 0} prev={d.compareTotal} kind={metricKind} /> : null}
						</span>
					</div>
					{d.overflow ? <div style={{ color: '#fbbf24', fontSize: 11 }}>축 상한 초과 · 위 값이 실제 값입니다</div> : null}
				</>
			)}
			{d.compareRange ? (
				<div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, color: '#cbd5e1', marginTop: 2 }}>
					<span>{compareLabelOf ? compareLabelOf(d) : `${d.compareName ?? '비교'} ${d.compareRange}`}</span>
					<span>
						{d.compareMissing ? '미수집' : fmtMetric(d.compareTotal, metricKind)}
						{d.compareOverflow ? ' (축 초과)' : ''}
					</span>
				</div>
			) : null}
		</div>
	);
}

function RatioTooltip(props: any): JSX.Element | null {
	const { active, payload, metricKind } = props;
	if (!active || !payload?.length) return null;
	const d = payload[0].payload as any;
	return (
		<div style={{ background: '#0b1220', border: '1px solid rgba(148,163,184,0.25)', borderRadius: 10, padding: '8px 10px', fontSize: 12 }}>
			<div style={{ fontWeight: 900 }}>{d.rangeLabel}</div>
			<div>
				조회: {d.missing ? '미수집' : fmtMetric(d.ratio, metricKind)}
				{d.overflow ? <span style={{ color: '#fbbf24' }}> (축 초과)</span> : null}
			</div>
			{d.compareRange ? (
				<div style={{ color: '#cbd5e1' }}>
					{d.compareName ?? '비교'} {d.compareRange}: {d.compareMissing ? '미수집' : fmtMetric(d.compareRatio, metricKind)}
					{d.compareOverflow ? ' (축 초과)' : ''}
				</div>
			) : null}
		</div>
	);
}

function compactMetric(v: number | null | undefined, kind: MetricKind): string {
	if (v == null) return '-';
	if (kind === 'won') return Math.abs(v) >= 10000 ? `${(v / 10000).toLocaleString('ko-KR', { maximumFractionDigits: Math.abs(v) >= 1e6 ? 0 : 1 })}만` : v.toLocaleString('ko-KR');
	if (kind === 'pct') return `${v.toFixed(1)}%`;
	return Math.round(v).toLocaleString('ko-KR');
}

/** 상세 확대에서 축 상한을 넘은 점: 상한 위치에 절단 표시 + 실제 값. 축 안의 정상 값처럼 이어 그리지 않는다. */
function overflowDot(kind: MetricKind, field: 'current' | 'compare') {
	const color = field === 'current' ? '#fbbf24' : COMPARE_LINE;
	return function OverflowDot(p: any): JSX.Element {
		const { cx, cy, payload, index, value } = p;
		const key = `ov-${field}-${index}`;
		if (cx == null || cy == null || value == null) return <g key={key} />;
		const actual = field === 'current' ? ('total' in payload ? payload.total : payload.ratio) : 'compareTotal' in payload ? payload.compareTotal : payload.compareRatio;
		const text = `${field === 'compare' ? '비교 ' : ''}${compactMetric(actual, kind)}▲`;
		const y = cy + (field === 'compare' ? 30 : 9);
		const w = Math.max(30, text.length * 6.4 + 8);
		return (
			<g key={key}>
				{field === 'current' ? (
					<path d={`M${cx - 10},${cy + 4} l5,-4 l5,4 l5,-4 l5,4`} stroke={color} strokeWidth={2} fill="none" />
				) : (
					<circle cx={cx} cy={cy + 3} r={3.5} fill="#0b1220" stroke={color} strokeDasharray="2 2" />
				)}
				<rect x={cx - w / 2} y={y} width={w} height={15} rx={4} fill="#0b1220" stroke={color} strokeDasharray={field === 'compare' ? '3 2' : undefined} />
				<text x={cx} y={y + 11} textAnchor="middle" fontSize={10} fontWeight={800} fill={color}>
					{text}
				</text>
			</g>
		);
	};
}

const SCALE_MODE_LABEL: Record<ChartScaleMode, string> = { smart: '스마트 자동', full: '전체 보기', focus: '상세 확대' };

function ratioOf(metric: 'cvr' | 'unitPrice', visit: number, payment: number, sales: number): number | null {
	return toKpi({ visit, payment, sales })[metric];
}

function TrendChart(props: {
	title: string;
	metric: ChartMetric;
	current: VisitPeriod;
	compare: VisitPeriod;
	filter: PathFilter;
	bucket: Bucket;
	groupOrder: string[];
	showCompare: boolean;
	scaleMode: ChartScaleMode;
	onScaleModeChange: (mode: ChartScaleMode) => void;
	testId: string;
	metricPicker?: React.ReactNode;
	/** 주/월 그래프에서 바로 앞 주/월과 비교할 데이터(조회 기간 + 그 앞 기간). 없으면 직전 동일기간과 비교한다. */
	previousPool?: Pick<VisitPeriod, 'rows' | 'daily_totals'> | null;
}): JSX.Element {
	const { metric, current, compare, filter, bucket, groupOrder, showCompare, scaleMode, previousPool } = props;
	const kind: MetricKind = metric === 'sales' || metric === 'unitPrice' ? 'won' : metric === 'cvr' ? 'pct' : 'count';
	const isRatio = metric === 'cvr' || metric === 'unitPrice';
	const prevMode = bucket !== 'day' && previousPool != null;
	const compareUsable = prevMode || compare.status !== 'empty';
	const compareName = !prevMode ? '비교' : bucket === 'week' ? '앞 주' : '앞 달';

	const data = useMemo(() => {
		const compareSeries = (m: 'visit' | 'payment' | 'sales', max?: number) =>
			prevMode
				? buildPreviousBucketSeries(previousPool, current, filter, bucket, m, groupOrder, max)
				: buildCompareSeries(compare, current, filter, bucket, m, groupOrder, max);
		if (isRatio) {
			const v = buildSeries(current, filter, bucket, 'visit', groupOrder, 999);
			const p = buildSeries(current, filter, bucket, 'payment', groupOrder, 999);
			const s = buildSeries(current, filter, bucket, 'sales', groupOrder, 999);
			const cv = compareSeries('visit', 999);
			const cp = compareSeries('payment', 999);
			const cs = compareSeries('sales', 999);
			return v.points.map((pt, i) => {
				const cpt = cv.points[i];
				return {
					label: pt.label,
					rangeLabel: dotRange(pt.dates[0] ?? '', pt.dates[pt.dates.length - 1] ?? ''),
					missing: pt.missing,
					ratio: pt.missing ? null : ratioOf(metric, pt.total ?? 0, p.points[i]?.total ?? 0, s.points[i]?.total ?? 0),
					compareName,
					compareRange: cpt ? dotRange(cpt.dates[0] ?? '', cpt.dates[cpt.dates.length - 1] ?? '') : null,
					compareMissing: cpt ? cpt.missing : true,
					compareRatio:
						cpt && !cpt.missing && showCompare && compareUsable
							? ratioOf(metric, cpt.total ?? 0, cp.points[i]?.total ?? 0, cs.points[i]?.total ?? 0)
							: null,
				};
			});
		}
		const series = buildSeries(current, filter, bucket, metric, groupOrder);
		const cmp = compareSeries(metric);
		return {
			groups: series.groups,
			rows: series.points.map((pt, i) => {
				const cpt = cmp.points[i];
				return {
					label: pt.label,
					rangeLabel: dotRange(pt.dates[0] ?? '', pt.dates[pt.dates.length - 1] ?? ''),
					values: pt.values,
					total: pt.total,
					missing: pt.missing,
					collectedDays: pt.collectedDays,
					dayCount: pt.dates.length,
					partialDays: !pt.missing && pt.collectedDays < pt.dates.length,
					compareName,
					compareRange: cpt ? dotRange(cpt.dates[0] ?? '', cpt.dates[cpt.dates.length - 1] ?? '') : null,
					compareMissing: cpt ? cpt.missing : true,
					compareTotal: showCompare && compareUsable && cpt && !cpt.missing ? cpt.total : null,
					compareValues: showCompare && compareUsable && cpt && !cpt.missing ? cpt.values : null,
				};
			}),
		};
	}, [isRatio, current, compare, filter, bucket, metric, groupOrder, showCompare, compareUsable, prevMode, previousPool, compareName]);

	const tickFmt = (v: number) => (kind === 'won' ? (Math.abs(v) >= 10000 ? `${Math.round(v / 10000).toLocaleString()}만` : v.toLocaleString()) : kind === 'pct' ? `${v}%` : v.toLocaleString());
	const pointCount = Array.isArray(data) ? data.length : data.rows.length;
	const outliers = useMemo(
		() =>
			detectHighOutliers(
				Array.isArray(data)
					? data.flatMap((d) => [d.missing ? null : d.ratio, d.compareRatio])
					: data.rows.flatMap((r) => [r.missing ? null : r.total, r.compareTotal]),
			),
		[data],
	);
	const scale = resolveChartScale(scaleMode, outliers);
	const focus = scale?.applied === 'focus';
	const top = scale?.top ?? null;
	const over = (v: number | null | undefined): boolean => focus && top != null && v != null && v > top;
	const plot = Array.isArray(data)
		? data.map((d) => ({
				...d,
				overflow: over(d.ratio),
				compareOverflow: over(d.compareRatio),
				ratioPlot: over(d.ratio) ? null : d.ratio,
				comparePlot: over(d.compareRatio) ? null : d.compareRatio,
				overflowAt: over(d.ratio) ? top : null,
				compareOverflowAt: over(d.compareRatio) ? top : null,
			}))
		: data.rows.map((r) => ({
				...r,
				overflow: !r.missing && over(r.total),
				compareOverflow: over(r.compareTotal),
				comparePlot: over(r.compareTotal) ? null : r.compareTotal,
				overflowAt: !r.missing && over(r.total) ? top : null,
				compareOverflowAt: over(r.compareTotal) ? top : null,
			}));
	const overflowPoints = (plot as any[]).filter((p) => p.overflow || p.compareOverflow);
	const compareOn = showCompare && compareUsable;
	const yAxisProps = {
		tick: { fill: '#94a3b8', fontSize: 11 },
		tickFormatter: tickFmt,
		width: 64,
		domain: scale ? ([0, scale.top] as [number, number]) : ([0, 'auto'] as [number, string]),
		ticks: scale?.ticks,
		allowDataOverflow: Boolean(scale),
	};
	const legendItems: Array<{ name: string; color: string; dashed?: boolean }> = Array.isArray(data)
		? [{ name: '조회 기간', color: '#60a5fa' }, ...(compareOn ? [{ name: prevMode ? compareName : '비교 기간', color: COMPARE_LINE, dashed: true }] : [])]
		: [
				...data.groups.map((g, i) => ({ name: g, color: (g === OTHER_GROUP ? PALETTE[8] : PALETTE[i % PALETTE.length]) ?? COMPARE_LINE })),
				...(compareOn ? [{ name: prevMode ? `${compareName} 합계` : '비교 기간 합계', color: COMPARE_LINE, dashed: true }] : []),
			];

	return (
		<div data-testid={props.testId} style={{ minWidth: 0, display: 'grid', gap: 6 }}>
			<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
				<div className="card-title" style={{ fontSize: 13 }}>{props.title}</div>
				{props.metricPicker}
			</div>
			{scale ? (
				<div
					data-testid={`${props.testId}-scale`}
					data-applied={scale.applied}
					style={{
						display: 'flex',
						gap: 8,
						alignItems: 'center',
						flexWrap: 'wrap',
						fontSize: 11,
						padding: '4px 8px',
						borderRadius: 8,
						border: `1px solid ${focus ? 'rgba(251,191,36,0.45)' : 'rgba(148,163,184,0.2)'}`,
						background: focus ? 'rgba(251,191,36,0.07)' : 'transparent',
						color: focus ? '#fde68a' : '#94a3b8',
					}}
				>
					{focus ? (
						<>
							<b>상세 확대</b>
							<span>Y축 0~{tickFmt(scale.top)} (평소 값 기준)</span>
							<span>
								· 축 초과 {overflowPoints.length}개:{' '}
								{overflowPoints
									.slice(0, 3)
									.map((p) => `${p.rangeLabel} ${p.overflow ? compactMetric(p.total ?? p.ratio, kind) : ''}${p.compareOverflow ? `${p.overflow ? ' / ' : ''}비교 ${compactMetric(p.compareTotal ?? p.compareRatio, kind)}` : ''}`)
									.join(', ')}
								{overflowPoints.length > 3 ? ' 외' : ''}
							</span>
							<span>· 아래 전체 개요는 실제 높이(0~{tickFmt(scale.fullTop)})</span>
							<button type="button" className="btn-ghost" data-testid={`${props.testId}-to-full`} onClick={() => props.onScaleModeChange('full')} style={{ padding: '1px 8px', fontSize: 11 }}>
								전체 보기
							</button>
						</>
					) : (
						<>
							<b>전체 보기</b>
							<span>Y축 0~{tickFmt(scale.top)} · 조회·비교 값 모두 표시</span>
							{scaleMode === 'smart' ? <span>· 극단값 없음(스마트 자동)</span> : null}
							{scaleMode === 'focus' && !outliers.hasOutliers ? <span>· 확대할 극단값이 없어 전체 스케일과 같습니다</span> : null}
							{scaleMode === 'full' && outliers.hasOutliers ? (
								<button type="button" className="btn-ghost" data-testid={`${props.testId}-to-focus`} onClick={() => props.onScaleModeChange('focus')} style={{ padding: '1px 8px', fontSize: 11 }}>
									상세 확대(극단값 {outliers.outlierCount}개 제외 기준)
								</button>
							) : null}
						</>
					)}
				</div>
			) : null}
			<div data-testid={`${props.testId}-scroll`} style={{ overflowX: 'auto', overflowY: 'hidden' }}>
				<div style={{ height: 340, minWidth: Math.max(0, pointCount * TREND_POINT_MIN_PX + 80) }}>
					<ResponsiveContainer width="100%" height="100%">
						{Array.isArray(data) ? (
							<ComposedChart data={plot} margin={{ left: 4, right: 12, top: 8, bottom: 4 }}>
								<CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.18)" vertical={false} />
								<XAxis dataKey="label" tick={{ fill: '#94a3b8', fontSize: 11 }} />
								<YAxis {...yAxisProps} />
								<Tooltip content={<RatioTooltip metricKind={kind} />} />
								<Line type="monotone" dataKey="ratioPlot" name="조회 기간" stroke="#60a5fa" strokeWidth={2} dot={{ r: 2 }} connectNulls={false} />
								{compareOn ? (
									<Line type="monotone" dataKey="comparePlot" name="비교 기간" stroke={COMPARE_LINE} strokeDasharray="5 4" dot={false} connectNulls={false} />
								) : null}
								{focus ? <Line dataKey="overflowAt" stroke="none" legendType="none" isAnimationActive={false} activeDot={false} dot={overflowDot(kind, 'current')} /> : null}
								{focus && compareOn ? <Line dataKey="compareOverflowAt" stroke="none" legendType="none" isAnimationActive={false} activeDot={false} dot={overflowDot(kind, 'compare')} /> : null}
							</ComposedChart>
						) : (
							<ComposedChart data={plot} margin={{ left: 4, right: 12, top: 8, bottom: 4 }}>
								<CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.18)" vertical={false} />
								<XAxis dataKey="label" tick={{ fill: '#94a3b8', fontSize: 11 }} />
								<YAxis {...yAxisProps} />
								<Tooltip content={<StackedTooltip groups={data.groups} metricKind={kind} />} />
								{data.groups.map((g, i) => (
									<Bar key={g} dataKey={(row: any) => row.values?.[g] ?? null} name={g} stackId="path" fill={g === OTHER_GROUP ? PALETTE[8] : PALETTE[i % PALETTE.length]} />
								))}
								{compareOn ? (
									<Line type="monotone" dataKey="comparePlot" name="비교 기간 합계" stroke={COMPARE_LINE} strokeDasharray="5 4" dot={{ r: 2 }} connectNulls={false} />
								) : null}
								{focus ? <Line dataKey="overflowAt" stroke="none" legendType="none" isAnimationActive={false} activeDot={false} dot={overflowDot(kind, 'current')} /> : null}
								{focus && compareOn ? <Line dataKey="compareOverflowAt" stroke="none" legendType="none" isAnimationActive={false} activeDot={false} dot={overflowDot(kind, 'compare')} /> : null}
							</ComposedChart>
						)}
					</ResponsiveContainer>
				</div>
				{focus && scale ? (
					<div data-testid={`${props.testId}-overview`} style={{ height: 76, minWidth: Math.max(0, pointCount * TREND_POINT_MIN_PX + 80), borderTop: '1px dashed rgba(148,163,184,0.2)' }}>
						<ResponsiveContainer width="100%" height="100%">
							<ComposedChart data={plot} margin={{ left: 4, right: 12, top: 6, bottom: 0 }}>
								<XAxis dataKey="label" hide />
								<YAxis width={64} domain={[0, scale.fullTop]} ticks={[0, scale.fullTop]} allowDataOverflow tickFormatter={tickFmt} tick={{ fill: '#64748b', fontSize: 9 }} />
								<ReferenceLine y={scale.top} stroke="#fbbf24" strokeDasharray="3 3" ifOverflow="extendDomain" />
								{Array.isArray(data) ? (
									<Line dataKey="ratio" stroke="#94a3b8" dot={false} isAnimationActive={false} connectNulls={false} />
								) : (
									<Bar dataKey="total" isAnimationActive={false}>
										{(plot as any[]).map((p, i) => (
											<Cell key={i} fill={p.overflow ? '#fbbf24' : 'rgba(148,163,184,0.45)'} />
										))}
									</Bar>
								)}
								{compareOn ? (
									<Line dataKey={Array.isArray(data) ? 'compareRatio' : 'compareTotal'} stroke={COMPARE_LINE} strokeDasharray="4 3" dot={false} isAnimationActive={false} connectNulls={false} />
								) : null}
							</ComposedChart>
						</ResponsiveContainer>
					</div>
				) : null}
			</div>
			<div data-testid={`${props.testId}-legend`} style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: '4px 14px', fontSize: 11, color: '#cbd5e1' }}>
				{legendItems.map((it) => (
					<span key={it.name} style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
						<span style={{ width: 10, height: it.dashed ? 0 : 10, borderRadius: 999, background: it.dashed ? 'transparent' : it.color, borderTop: it.dashed ? `2px dashed ${it.color}` : undefined }} />
						{it.name}
					</span>
				))}
			</div>
			{current.missing_dates.length ? (
				<div style={{ fontSize: 11, color: '#fcd34d', marginTop: 4 }}>미수집 날짜는 막대 없이 비워 둡니다(방문 0과 구분): {segmentsText(current.missing_dates)}</div>
			) : null}
		</div>
	);
}

function jobLine(job: VisitJob | null): string {
	if (!job) return '기록 없음';
	const status = JOB_STATUS_LABEL[String(job.status || '').toUpperCase()] || job.status || '-';
	const range = job.date_from ? ` · 대상 ${dotRange(job.date_from, job.date_to || job.date_from)}` : '';
	const mode = job.run_mode === 'schedule' ? '예약' : job.run_mode ? '수동' : '';
	return `${status}${mode ? ` (${mode})` : ''} · ${fmtDateTime(job.finished_at || job.started_at)}${range}`;
}

export function StoreVisitAnalysisView(props: { apiBaseUrl: string }): JSX.Element {
	const nav = useNavigate();
	const [dateState, setDateState] = useState<AdsDateState | null>(null);
	const [data, setData] = useState<VisitAnalysisResponse | null>(null);
	const [loading, setLoading] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const [filter, setFilter] = useState<PathFilter>({});
	const [bucket, setBucket] = useState<Bucket>('day');
	const [showCompare, setShowCompare] = useState(true);
	const [scaleMode, setScaleMode] = useState<ChartScaleMode>('smart');
	const [rightMetric, setRightMetric] = useState<ChartMetric>('sales');
	const [rankMetric, setRankMetric] = useState<MetricKey | null>(null);
	const [sortKey, setSortKey] = useState<MetricKey>('visit');
	const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');
	const [expanded, setExpanded] = useState<Set<string>>(new Set());
	const [search, setSearch] = useState('');
	const [reloadTick, setReloadTick] = useState(0);
	const loadedKeyRef = useRef<string | null>(null);
	const reloadTickRef = useRef(0);

	const load = useCallback(
		async (range: AdsDateState | null) => {
			setLoading(true);
			setError(null);
			try {
				const params: Record<string, string> = {};
				if (range) {
					const r = normalizeRange(range.range);
					params.date_from = toYmd(r.from);
					params.date_to = toYmd(r.to);
				}
				const res = await axios.get(`${props.apiBaseUrl}/store-visit/path/analysis`, { params, timeout: 60000 });
				const body = res.data as VisitAnalysisResponse;
				setData(body);
				if (!range) {
					const from = fromYmd(body.current.date_from);
					const to = fromYmd(body.current.date_to);
					if (from && to) {
						loadedKeyRef.current = `${from.getTime()}|${to.getTime()}|${reloadTickRef.current}`;
						setDateState({ range: { from, to }, compareMode: 'prev_day' });
					}
				}
			} catch (e: any) {
				setError(String(e?.response?.data?.detail || e?.message || '조회 실패'));
			} finally {
				setLoading(false);
			}
		},
		[props.apiBaseUrl],
	);

	useEffect(() => {
		reloadTickRef.current = reloadTick;
		const key = dateState ? `${dateState.range.from.getTime()}|${dateState.range.to.getTime()}|${reloadTick}` : null;
		// 첫 조회가 정한 기본 기간을 날짜 선택에 넣을 때는 같은 조회를 다시 보내지 않는다.
		if (key && key === loadedKeyRef.current) return;
		loadedKeyRef.current = key;
		void load(dateState);
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [dateState?.range.from.getTime(), dateState?.range.to.getTime(), reloadTick]);

	const current = data?.current ?? null;
	const compare = data?.compare ?? null;
	const compareUsable = Boolean(compare && compare.status !== 'empty');

	// 주/월 그래프는 각 주/월을 바로 앞 주/월과 비교한다. 첫 주/월의 앞 기간이 직전 동일기간에 없으면 그 구간만 따로 조회한다.
	const previousNeed = useMemo(() => {
		if (!current || bucket === 'day') return null;
		const before = format(subDays(parseISO(current.date_from), 1), 'yyyy-MM-dd');
		return { from: previousBucketsFrom(current, bucket), to: before, key: `${current.date_from}|${current.date_to}|${bucket}|${reloadTick}` };
	}, [current, bucket, reloadTick]);
	const previousCovered = Boolean(previousNeed && compare && compare.date_from <= previousNeed.from && compare.date_to >= previousNeed.to);
	const [previousExtra, setPreviousExtra] = useState<{ key: string; period: VisitPeriod } | null>(null);
	useEffect(() => {
		if (!current || !previousNeed || previousCovered || previousExtra?.key === previousNeed.key) return;
		let alive = true;
		axios
			.get(`${props.apiBaseUrl}/store-visit/path/analysis`, {
				params: { date_from: current.date_from, date_to: current.date_to, compare_from: previousNeed.from, compare_to: previousNeed.to },
				timeout: 60000,
			})
			.then((res) => {
				const body = res.data as VisitAnalysisResponse | undefined;
				if (alive && body?.compare) setPreviousExtra({ key: previousNeed.key, period: body.compare });
			})
			.catch(() => undefined);
		return () => {
			alive = false;
		};
	}, [current, previousNeed, previousCovered, previousExtra?.key, props.apiBaseUrl]);
	const previousPool = useMemo(() => {
		if (!current || !previousNeed) return null;
		const before = previousCovered ? compare : previousExtra?.key === previousNeed.key ? previousExtra.period : null;
		return { rows: [...(before?.rows ?? []), ...current.rows], daily_totals: [...(before?.daily_totals ?? []), ...current.daily_totals] };
	}, [current, compare, previousNeed, previousCovered, previousExtra]);

	const curRows = useMemo(() => (current ? filterRows(current.rows, filter) : []), [current, filter]);
	const prevRows = useMemo(() => (compare && compareUsable ? filterRows(compare.rows, filter) : null), [compare, compareUsable, filter]);
	const curKpi = useMemo(() => toKpi(sumRows(curRows)), [curRows]);
	const prevKpi = useMemo<Kpi | null>(() => (prevRows ? toKpi(sumRows(prevRows)) : null), [prevRows]);

	const groups = useMemo(() => (current ? groupByChild(current.rows, compareUsable && compare ? compare.rows : null, filter) : []), [current, compare, compareUsable, filter]);
	const groupOrder = useMemo(() => rankGroups(groups, 'visit').map((g) => g.name), [groups]);

	const tree = useMemo(() => {
		if (!current) return [] as TreeNode[];
		return sortTree(buildTree(current.rows, compareUsable && compare ? compare.rows : null, filter), sortKey, sortDir);
	}, [current, compare, compareUsable, filter, sortKey, sortDir]);

	const visibleRows = useMemo(() => {
		const q = search.trim().toLowerCase();
		if (!q) return flattenTree(tree, expanded);
		const keep = new Set<string>();
		const walk = (nodes: TreeNode[]): boolean => {
			let any = false;
			for (const n of nodes) {
				const childHit = walk(n.children);
				if (childHit || n.name.toLowerCase().includes(q)) {
					keep.add(n.key);
					any = true;
				}
			}
			return any;
		};
		walk(tree);
		return flattenTree(tree, 'all').filter((n) => keep.has(n.key));
	}, [tree, expanded, search]);

	const integrity = useMemo(() => (current ? integrityCheck(current) : null), [current]);
	const level1Options = useMemo(() => (current ? [...new Set(current.rows.map((r) => r.path_level1))].sort((a, b) => a.localeCompare(b, 'ko')) : []), [current]);

	const goCollect = (from: string, to: string) => {
		const qs = new URLSearchParams({ task: 'store_visit_path', from, to });
		nav(`${DATA_COLLECTION_PATH}?${qs.toString()}`);
	};

	const drill = (name: string) => {
		setFilter((f) => (f.l1 == null ? { l1: name } : f.l2 == null ? { ...f, l2: name } : f.l3 == null ? { ...f, l3: name } : f));
	};

	const exportExcel = async () => {
		if (!current || !compare) return;
		const XLSX = await import('xlsx');
		const sheets = buildExcelSheets(current, compare, filter);
		const wb = XLSX.utils.book_new();
		XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(sheets.summary), '요약');
		XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(sheets.paths), '경로별');
		XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(sheets.daily), '일별 원본');
		XLSX.writeFile(wb, `스토어방문분석_${current.date_from}_${current.date_to}.xlsx`);
	};

	const toggleSort = (key: MetricKey) => {
		if (sortKey === key) setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
		else {
			setSortKey(key);
			setSortDir('desc');
		}
	};

	const filterCrumbs: Array<{ label: string; f: PathFilter }> = [{ label: '전체', f: {} }];
	if (filter.l1 != null) filterCrumbs.push({ label: filter.l1, f: { l1: filter.l1 } });
	if (filter.l2 != null) filterCrumbs.push({ label: filter.l2, f: { l1: filter.l1, l2: filter.l2 } });
	if (filter.l3 != null) filterCrumbs.push({ label: filter.l3, f: { ...filter } });

	const col = data?.collection;
	const latestFailed = col?.latest_job && ['FAILED', 'PARTIAL'].includes(String(col.latest_job.status || '').toUpperCase());

	return (
		<div className="space-y-3" data-testid="store-visit-analysis">
			{dateState ? (
				<AdsDateControls value={dateState} onChange={setDateState} persist={false} fixedCompareLabel="직전 동일기간" />
			) : (
				<div className="card" style={{ fontSize: 12, color: '#94a3b8' }}>최근 수집일 기준 기간을 확인하는 중입니다.</div>
			)}

			<div className="card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
				<div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
					<div className="card-title">스토어 방문 분석</div>
					<span style={{ fontSize: 12, color: '#94a3b8' }}>판매자센터 방문 리포트(건수·경로 기준)</span>
					{current ? <PeriodStateBadge label="조회 기간" period={current} /> : null}
					{compare ? <PeriodStateBadge label="비교 기간" period={compare} /> : null}
				</div>
				<div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 12, color: '#cbd5e1' }}>
					<label style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
						경로
						<select
							className="input"
							data-testid="path-filter-l1"
							value={filter.l1 ?? ''}
							onChange={(e) => setFilter(e.target.value ? { l1: e.target.value } : {})}
							style={{ minWidth: 150 }}
						>
							<option value="">전체</option>
							{level1Options.map((o) => (
								<option key={o} value={o}>{o}</option>
							))}
						</select>
					</label>
					<span>마지막 업데이트 {fmtDateTime(data?.data_bounds.last_saved_at)}</span>
					<button type="button" className="btn-ghost" onClick={() => setReloadTick((t) => t + 1)} disabled={loading}>
						{loading ? '조회 중' : '새로고침'}
					</button>
				</div>
			</div>

			{error ? <div className="card" style={{ color: '#fca5a5', fontSize: 13 }}>조회 실패: {error}</div> : null}

			{current && compare ? (
				<>
					{filter.l1 != null ? (
						<div className="card" data-testid="path-breadcrumb" style={{ display: 'flex', gap: 6, alignItems: 'center', fontSize: 12, flexWrap: 'wrap' }}>
							<span style={{ color: '#94a3b8' }}>경로 필터</span>
							{filterCrumbs.map((c, i) => (
								<React.Fragment key={c.label + i}>
									{i > 0 ? <span style={{ color: '#64748b' }}>›</span> : null}
									<button type="button" className="btn-ghost" style={{ padding: '2px 8px', fontSize: 12 }} onClick={() => setFilter(c.f)} disabled={i === filterCrumbs.length - 1}>
										{c.label}
									</button>
								</React.Fragment>
							))}
							<span style={{ color: '#94a3b8' }}>· KPI·순위·차트·표·엑셀에 같은 필터를 적용합니다.</span>
						</div>
					) : null}

					{current.status !== 'ok' || compare.status !== 'ok' ? (
						<div className="card" data-testid="coverage-alert" style={{ display: 'grid', gap: 6, fontSize: 12, border: '1px solid rgba(250,204,21,0.3)', background: 'rgba(250,204,21,0.05)' }}>
							{current.status === 'empty' ? (
								<div style={{ color: '#fca5a5' }}>조회 기간 {dotRange(current.date_from, current.date_to)}에 수집된 데이터가 없습니다.</div>
							) : current.status === 'partial' ? (
								<div style={{ color: '#fcd34d' }}>
									조회 기간 중 {current.days - current.collected_days}일 미수집: {segmentsText(current.missing_dates)} · 실제 반영 {current.collected_days}/{current.days}일
								</div>
							) : null}
							{compare.status === 'empty' ? (
								<div style={{ color: '#fca5a5' }}>비교 기간 {dotRange(compare.date_from, compare.date_to)}은 수집되지 않아 증감을 표시하지 않습니다.</div>
							) : compare.status === 'partial' ? (
								<div style={{ color: '#fcd34d' }}>
									비교 기간 일부 누락 {compare.days - compare.collected_days}일: {segmentsText(compare.missing_dates)} · 증감은 수집된 {compare.collected_days}일 기준입니다.
								</div>
							) : null}
							<div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
								<span style={{ color: '#94a3b8' }}>조회만으로는 판매자센터 수집을 실행하지 않습니다.</span>
								{current.status !== 'ok' ? (
									<button type="button" className="btn-ghost" data-testid="collect-current" onClick={() => goCollect(current.missing_dates[0] ?? current.date_from, current.missing_dates[current.missing_dates.length - 1] ?? current.date_to)}>
										조회 기간 누락분 수집하러 가기
									</button>
								) : null}
								{compare.status !== 'ok' ? (
									<button type="button" className="btn-ghost" data-testid="collect-compare" onClick={() => goCollect(compare.missing_dates[0] ?? compare.date_from, compare.missing_dates[compare.missing_dates.length - 1] ?? compare.date_to)}>
										비교 기간 누락분 수집하러 가기
									</button>
								) : null}
							</div>
						</div>
					) : null}

					<div data-testid="kpi-cards" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 }}>
						{METRICS.map((m) => {
							const d = kpiDelta(curKpi, prevKpi, m.key);
							return (
								<div key={m.key} className="card" data-testid={`kpi-${m.key}`} style={{ padding: 12, display: 'grid', gap: 6 }}>
									<div className="card-caption">{m.label}</div>
									<div style={{ fontSize: 20, fontWeight: 900 }} data-testid={`kpi-${m.key}-value`}>{fmtMetric(d.curr, m.kind)}</div>
									<div><DeltaBadge delta={d} kind={m.kind} compareUnavailable={!compareUsable} /></div>
									<div style={{ fontSize: 11, color: '#94a3b8' }}>비교 {fmtMetric(d.prev, m.kind)}</div>
								</div>
							);
						})}
					</div>

					<div className="card" data-testid="path-rankings" style={{ padding: 12, display: 'grid', gap: 10 }}>
						<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
							<div className="card-title" style={{ fontSize: 13 }}>
								경로별 순위 {filter.l1 != null ? `· ${filterCrumbs[filterCrumbs.length - 1]?.label} 하위` : '· 1단계'}
							</div>
							<span style={{ fontSize: 11, color: '#94a3b8' }}>경로명을 누르면 하위 경로로 들어갑니다. 비율 순위는 방문·결제 건수가 작은 경로도 원본 그대로 포함합니다.</span>
						</div>
						<div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 10 }}>
							{METRICS.map((m) => {
								const ranked = rankGroups(groups, m.key);
								return (
									<div key={m.key} style={{ border: '1px solid rgba(148,163,184,0.14)', borderRadius: 10, padding: 10, display: 'grid', gap: 6 }}>
										<div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, fontWeight: 900 }}>
											<span>{m.label}</span>
											<button type="button" className="btn-ghost" style={{ fontSize: 11, padding: '1px 6px' }} onClick={() => setRankMetric(rankMetric === m.key ? null : m.key)}>
												{rankMetric === m.key ? '접기' : `전체 ${ranked.length}`}
											</button>
										</div>
										{ranked.slice(0, 3).map((g, i) => (
											<div key={g.name} style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 12 }}>
												<button type="button" onClick={() => drill(g.name)} disabled={filter.l3 != null} style={{ background: 'none', border: 'none', color: '#e5e7eb', padding: 0, cursor: 'pointer', textAlign: 'left' }}>
													<span style={{ color: '#94a3b8', marginRight: 6 }}>{i + 1}</span>
													{g.name}
												</button>
												<span style={{ fontWeight: 800 }}>{fmtMetric(g.curr[m.key], m.kind)}</span>
											</div>
										))}
										{ranked.length === 0 ? <div style={{ fontSize: 12, color: '#94a3b8' }}>데이터 없음</div> : null}
									</div>
								);
							})}
						</div>
						{rankMetric ? (
							<div data-testid="ranking-detail" style={{ overflowX: 'auto' }}>
								<table className="table" style={{ width: '100%', fontSize: 12 }}>
									<thead>
										<tr>
											<th>순위</th>
											<th style={{ textAlign: 'left' }}>경로</th>
											{METRICS.map((m) => (
												<th key={m.key} style={{ textAlign: 'right' }}>{m.label}</th>
											))}
										</tr>
									</thead>
									<tbody>
										{rankGroups(groups, rankMetric).map((g, i) => (
											<tr key={g.name}>
												<td>{i + 1}</td>
												<td style={{ textAlign: 'left' }}>{g.name}</td>
												{METRICS.map((m) => (
													<td key={m.key} style={{ textAlign: 'right' }}>
														<div className="metric-cell">
															<div className="metric-value">{fmtMetric(g.curr[m.key], m.kind)}</div>
															<DeltaBadge delta={kpiDelta(g.curr, g.prev, m.key)} kind={m.kind} compareUnavailable={!compareUsable} />
														</div>
													</td>
												))}
											</tr>
										))}
									</tbody>
								</table>
							</div>
						) : null}
					</div>

					<div className="card" data-testid="trend-section" style={{ padding: 12, display: 'grid', gap: 18 }}>
						<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap', fontSize: 12 }}>
							<div style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
								<div className="card-title" style={{ fontSize: 14 }}>트렌드 확인하기</div>
								<span style={{ color: '#94a3b8' }}>주요 지표별 경로의 추이를 보여 줍니다.</span>
							</div>
							<div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
								<div role="group" aria-label="Y축 스케일" style={{ display: 'inline-flex', gap: 2, marginRight: 8, border: '1px solid rgba(148,163,184,0.25)', borderRadius: 8, padding: 2 }}>
									{(['smart', 'full', 'focus'] as ChartScaleMode[]).map((m) => (
										<button key={m} type="button" data-testid={`scale-${m}`} aria-pressed={scaleMode === m} className={scaleMode === m ? 'btn-primary' : 'btn-ghost'} onClick={() => setScaleMode(m)} style={{ padding: '2px 10px', fontSize: 12 }}>
											{SCALE_MODE_LABEL[m]}
										</button>
									))}
								</div>
								<label style={{ display: 'inline-flex', gap: 6, alignItems: 'center', marginRight: 6 }}>
									<input type="checkbox" checked={showCompare} onChange={(e) => setShowCompare(e.target.checked)} disabled={bucket === 'day' && !compareUsable} />
									{bucket === 'week' ? '앞 주' : bucket === 'month' ? '앞 달' : '비교 기간'} 겹쳐 보기(점선)
								</label>
								{(['day', 'week', 'month'] as Bucket[]).map((b) => (
									<button key={b} type="button" data-testid={`bucket-${b}`} className={bucket === b ? 'btn-primary' : 'btn-ghost'} onClick={() => setBucket(b)} style={{ padding: '3px 14px' }}>
										{b === 'day' ? '일' : b === 'week' ? '주' : '월'}
									</button>
								))}
							</div>
						</div>
						<span style={{ color: '#94a3b8', fontSize: 11, marginTop: -12 }}>주별은 월요일 시작(월~일), 조회 기간 밖 날짜는 포함하지 않습니다. 그래프 점선은 일별이면 직전 동일기간의 같은 순번 날짜, 주별·월별이면 각 주(달)의 바로 앞 주(달)입니다. 진행 중이거나 잘린 주·달은 앞 주(달)의 같은 날짜 범위와 비교합니다. KPI·순위·표는 조회 기간 전체를 직전 동일기간과 비교합니다. 날짜가 많으면 그래프 아래 가로 스크롤로 이동하며, 스크롤해도 Y축은 조회 기간 전체 기준으로 고정됩니다. 스마트 자동은 일부 날짜만 크게 높으면 평소 값 기준으로 확대하고, 넘는 막대·점에는 절단 표시와 실제 값을 붙입니다. 그래프 표시만 바뀌며 KPI·표·엑셀·툴팁은 원본 값입니다.</span>
						<TrendChart
							title="방문수 추이(경로별 누적)"
							metric="visit"
							current={current}
							compare={compare}
							filter={filter}
							bucket={bucket}
							groupOrder={groupOrder}
							showCompare={showCompare}
							scaleMode={scaleMode}
							onScaleModeChange={setScaleMode}
							previousPool={previousPool}
							testId="chart-visit"
						/>
						<TrendChart
							title={rightMetric === 'sales' ? '판매금액 추이(경로별 누적)' : rightMetric === 'payment' ? '상품결제건수 추이(경로별 누적)' : rightMetric === 'cvr' ? '구매전환율 추이' : '상품결제단가 추이'}
							metric={rightMetric}
							current={current}
							compare={compare}
							filter={filter}
							bucket={bucket}
							groupOrder={groupOrder}
							showCompare={showCompare}
							scaleMode={scaleMode}
							onScaleModeChange={setScaleMode}
							previousPool={previousPool}
							testId="chart-right"
							metricPicker={
								<select className="input" data-testid="chart-right-metric" value={rightMetric} onChange={(e) => setRightMetric(e.target.value as ChartMetric)} style={{ fontSize: 12, width: 'auto', minWidth: 140 }}>
									<option value="sales">판매금액</option>
									<option value="payment">상품결제건수</option>
									<option value="cvr">구매전환율</option>
									<option value="unitPrice">상품결제단가</option>
								</select>
							}
						/>
					</div>

					<div className="card" data-testid="path-table" style={{ padding: 12, display: 'grid', gap: 8 }}>
						<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
							<div className="card-title" style={{ fontSize: 13 }}>경로별 상세(1→2→3단계)</div>
							<div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
								<input className="input" placeholder="경로명 검색" value={search} onChange={(e) => setSearch(e.target.value)} style={{ width: 160, fontSize: 12 }} />
								<button type="button" className="btn-ghost" onClick={() => setExpanded(new Set(flattenTree(tree, 'all').filter((n) => n.children.length).map((n) => n.key)))}>모두 펼치기</button>
								<button type="button" className="btn-ghost" onClick={() => setExpanded(new Set())}>모두 접기</button>
								<button type="button" className="btn-primary" data-testid="excel-export" onClick={() => void exportExcel()}>엑셀 다운로드</button>
							</div>
						</div>
						<div style={{ overflowX: 'auto' }}>
							<table className="table" style={{ width: '100%', fontSize: 12 }}>
								<thead>
									<tr>
										<th style={{ textAlign: 'left', minWidth: 260 }}>경로</th>
										{METRICS.map((m) => (
											<th key={m.key} style={{ textAlign: 'right', cursor: 'pointer', whiteSpace: 'nowrap' }} onClick={() => toggleSort(m.key)}>
												{m.label}
												{sortKey === m.key ? (sortDir === 'desc' ? ' ▼' : ' ▲') : ''}
											</th>
										))}
									</tr>
								</thead>
								<tbody>
									<tr data-testid="path-table-total" style={{ fontWeight: 900, background: 'rgba(148,163,184,0.06)' }}>
										<td style={{ textAlign: 'left' }}>합계{filter.l1 != null ? ` (${filterCrumbs[filterCrumbs.length - 1]?.label})` : ''}</td>
										{METRICS.map((m) => (
											<td key={m.key} style={{ textAlign: 'right' }}>
												<div className="metric-cell">
													<div className="metric-value">{fmtMetric(curKpi[m.key], m.kind)}</div>
													<DeltaBadge delta={kpiDelta(curKpi, prevKpi, m.key)} kind={m.kind} compareUnavailable={!compareUsable} />
												</div>
											</td>
										))}
									</tr>
									{visibleRows.map((n) => {
										const isOpen = expanded.has(n.key) || Boolean(search.trim());
										return (
											<tr key={n.key} data-testid="path-row" data-level={n.level}>
												<td style={{ textAlign: 'left', paddingLeft: 8 + (n.level - 1) * 20 }}>
													{n.children.length ? (
														<button
															type="button"
															aria-label={isOpen ? '접기' : '펼치기'}
															onClick={() =>
																setExpanded((prev) => {
																	const next = new Set(prev);
																	if (next.has(n.key)) next.delete(n.key);
																	else next.add(n.key);
																	return next;
																})
															}
															style={{ background: 'none', border: 'none', color: '#94a3b8', cursor: 'pointer', width: 18, padding: 0 }}
														>
															{isOpen ? '▾' : '▸'}
														</button>
													) : (
														<span style={{ display: 'inline-block', width: 18 }} />
													)}
													<span style={{ fontWeight: n.level === 1 ? 800 : 500 }}>{n.name}</span>
												</td>
												{METRICS.map((m) => (
													<td key={m.key} style={{ textAlign: 'right' }}>
														<div className="metric-cell">
															<div className="metric-value">{fmtMetric(n.curr[m.key], m.kind)}</div>
															<DeltaBadge delta={kpiDelta(n.curr, n.prev, m.key)} kind={m.kind} compareUnavailable={!compareUsable} />
														</div>
													</td>
												))}
											</tr>
										);
									})}
								</tbody>
							</table>
						</div>
						<div style={{ fontSize: 11, color: '#94a3b8' }}>
							상위 행은 하위 행의 합이며 함께 더하지 않습니다. 구매전환율=결제건수/방문수, 결제단가=판매금액/결제건수로 합계에서 다시 계산합니다. 100%를 넘는 전환율도 원본대로 둡니다.
						</div>
					</div>

					<div className="card" data-testid="data-quality" style={{ padding: 12, display: 'grid', gap: 8 }}>
						<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
							<div className="card-title" style={{ fontSize: 13 }}>데이터 품질·수집 상태</div>
							<button type="button" className="btn-ghost" data-testid="go-collection" onClick={() => nav(`${DATA_COLLECTION_PATH}?task=store_visit_path`)}>
								자동 수집 설정·수동 수집
							</button>
						</div>
						<div style={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', gap: '4px 14px', fontSize: 12, color: '#cbd5e1' }}>
							<span style={{ color: '#94a3b8' }}>보유 데이터</span>
							<span>
								{data?.data_bounds.min_date ? `${dotRange(data.data_bounds.min_date, data.data_bounds.max_date || data.data_bounds.min_date)} · ${data.data_bounds.collected_days}일 수집` : '저장된 데이터 없음'}
							</span>
							<span style={{ color: '#94a3b8' }}>조회 기간</span>
							<span>
								{dotRange(current.date_from, current.date_to)} · 수집 {current.collected_days}/{current.days}일
								{current.missing_dates.length ? ` · 미수집 ${segmentsText(current.missing_dates)}` : ''}
							</span>
							<span style={{ color: '#94a3b8' }}>비교 기간</span>
							<span>
								{dotRange(compare.date_from, compare.date_to)} · 수집 {compare.collected_days}/{compare.days}일
								{compare.missing_dates.length ? ` · 미수집 ${segmentsText(compare.missing_dates)}` : ''}
							</span>
							<span style={{ color: '#94a3b8' }}>합계 정합성</span>
							<span style={{ color: integrity?.ok ? '#86efac' : '#fca5a5' }} data-testid="integrity">
								{integrity?.ok ? '경로 합계 = 일별 전체(일치)' : `불일치: 경로 방문 ${formatInt(integrity?.detail.visit)} / 일별 전체 ${formatInt(integrity?.total.visit)}`}
							</span>
							<span style={{ color: '#94a3b8' }}>최근 실행</span>
							<span style={{ color: latestFailed ? '#fca5a5' : undefined }}>
								{jobLine(col?.latest_job ?? null)}
								{col?.latest_job?.error ? ` · ${col.latest_job.error}` : ''}
							</span>
							<span style={{ color: '#94a3b8' }}>최근 성공</span>
							<span>{jobLine(col?.latest_success_job ?? null)}</span>
							<span style={{ color: '#94a3b8' }}>자동 수집</span>
							<span data-testid="schedule-state">
								{col?.schedule_enabled && col.enabled ? `켜짐 · 매일 ${col.schedule_time} · 다음 실행 ${fmtDateTime(col.next_run_at)}` : `꺼짐${col?.schedule_time ? ` (설정 시각 ${col.schedule_time})` : ''}`}
							</span>
						</div>
					</div>
				</>
			) : !error ? (
				<div className="card" style={{ fontSize: 12, color: '#94a3b8' }}>{loading ? '조회 중입니다.' : '데이터가 없습니다.'}</div>
			) : null}
		</div>
	);
}
