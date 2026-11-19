import React, { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react';
import DatePicker from 'react-datepicker';
import { registerLocale } from 'react-datepicker';
import 'react-datepicker/dist/react-datepicker.css';
import {
	addDays,
	addMonths,
	endOfMonth,
	endOfWeek,
	// NOTE: 날짜 이동은 dateRangeUtils의 rangeLengthDays를 사용한다.
	format,
	startOfMonth,
	startOfWeek,
	subDays,
	subMonths,
} from 'date-fns';
import { ko } from 'date-fns/locale/ko';
import {
	addRangeDays,
	defaultYesterdayRange,
	normalizeRange,
	rangeLengthDays,
	resolveCompareRange,
	shiftRange,
	toLocalStartOfDay,
	toYmd,
	type CompareMode,
	type DateRange,
} from './dateRangeUtils';

export type AdsDateState = {
	range: DateRange;
	compareMode: CompareMode;
	compareRange?: DateRange | null;
};

export const ADS_DATESTATE_LS_KEY = 'ads.dateState.v1';

// 달력 월/요일 표기를 한글로
registerLocale('ko', ko);

function formatDotDate(d: Date): string {
	const x = toLocalStartOfDay(d);
	const y = x.getFullYear();
	const m = String(x.getMonth() + 1).padStart(2, '0');
	const dd = String(x.getDate()).padStart(2, '0');
	return `${y}.${m}.${dd}.`;
}

function formatRangeLabel(r: DateRange): string {
	const rr = normalizeRange(r);
	return `${formatDotDate(rr.from)} ~ ${formatDotDate(rr.to)}`;
}

export function loadAdsDateState(): AdsDateState {
	try {
		const raw = localStorage.getItem(ADS_DATESTATE_LS_KEY);
		if (!raw) throw new Error('no');
		const j = JSON.parse(raw) as any;
		const from = j?.range?.from ? new Date(String(j.range.from)) : null;
		const to = j?.range?.to ? new Date(String(j.range.to)) : null;
		const compareMode = String(j?.compareMode || 'prev_day') as CompareMode;
		const compareFrom = j?.compareRange?.from ? new Date(String(j.compareRange.from)) : null;
		const compareTo = j?.compareRange?.to ? new Date(String(j.compareRange.to)) : null;
		if (!from || !to || !Number.isFinite(from.getTime()) || !Number.isFinite(to.getTime())) {
			throw new Error('bad');
		}
		const r = normalizeRange({ from, to });
		const customCompareRange =
			compareFrom && compareTo && Number.isFinite(compareFrom.getTime()) && Number.isFinite(compareTo.getTime())
				? normalizeRange({ from: compareFrom, to: compareTo })
				: null;
		return { range: r, compareMode: compareMode || 'prev_day', compareRange: customCompareRange };
	} catch {
		return { range: defaultYesterdayRange(), compareMode: 'prev_day' };
	}
}

export function saveAdsDateState(s: AdsDateState) {
	try {
		localStorage.setItem(
			ADS_DATESTATE_LS_KEY,
			JSON.stringify({
				range: { from: s.range.from.toISOString(), to: s.range.to.toISOString() },
				compareMode: s.compareMode,
				compareRange: s.compareRange ? { from: s.compareRange.from.toISOString(), to: s.compareRange.to.toISOString() } : null,
			}),
		);
	} catch {
		// ignore
	}
}

type Props = {
	value?: AdsDateState;
	onChange: (next: AdsDateState) => void;
	/** false면 SA 공용 기간(localStorage)에 저장하지 않는다. 다른 화면이 SA 기간을 바꾸지 않게 할 때 쓴다. */
	persist?: boolean;
	/** 지정하면 비교 기준 선택을 숨기고 이 문구로 고정한다(compareMode는 value 그대로). */
	fixedCompareLabel?: string;
};

export function AdsDateControls(props: Props): JSX.Element {
	const [open, setOpen] = useState(false);
	const [compareOpen, setCompareOpen] = useState(false);
	const rootRef = useRef<HTMLDivElement | null>(null);
	const rangeButtonRef = useRef<HTMLButtonElement | null>(null);
	const compareButtonRef = useRef<HTMLButtonElement | null>(null);
	const [rangePopoverStyle, setRangePopoverStyle] = useState<React.CSSProperties>({});
	const [comparePopoverStyle, setComparePopoverStyle] = useState<React.CSSProperties>({});
	const value = props.value ?? loadAdsDateState();
	const persistState = (s: AdsDateState) => {
		if (props.persist !== false) saveAdsDateState(s);
	};

	const [draft, setDraft] = useState<AdsDateState>(() => value);
	const [draftStart, setDraftStart] = useState<Date>(() => normalizeRange(value.range).from);
	const [draftEnd, setDraftEnd] = useState<Date | null>(() => normalizeRange(value.range).to);
	const [compareDraftStart, setCompareDraftStart] = useState<Date>(() => {
		return resolveCompareRange(normalizeRange(value.range), value.compareMode, value.compareRange).from;
	});
	const [compareDraftEnd, setCompareDraftEnd] = useState<Date>(() => {
		return resolveCompareRange(normalizeRange(value.range), value.compareMode, value.compareRange).to;
	});
	const [compareStartViewMonth, setCompareStartViewMonth] = useState<Date>(() => {
		const cr = resolveCompareRange(normalizeRange(value.range), value.compareMode, value.compareRange);
		return startOfMonth(cr.from);
	});
	const [compareEndViewMonth, setCompareEndViewMonth] = useState<Date>(() => {
		const cr = resolveCompareRange(normalizeRange(value.range), value.compareMode, value.compareRange);
		return startOfMonth(cr.to);
	});

	const now = useMemo(() => new Date(), []);
	const today = useMemo(() => toLocalStartOfDay(now), [now]);

	// 달력 월(뷰) 상태를 분리:
	// - 좌측: 시작일 선택 달력
	// - 우측: 종료일 선택 달력
	// 요구사항: 우측 달 이동 시 좌측 달력은 고정
	const [startViewMonth, setStartViewMonth] = useState<Date>(() => {
		const r = normalizeRange(value.range);
		return startOfMonth(r.from);
	});
	const [endViewMonth, setEndViewMonth] = useState<Date>(() => {
		const r = normalizeRange(value.range);
		return startOfMonth(r.to);
	});

	const draftLabel = useMemo(() => {
		const s = toYmd(draftStart);
		const e = toYmd(draftEnd ?? draftStart);
		return draftEnd ? `${s} ~ ${e}` : `${s} ~ ${e} (종료일 선택중)`;
	}, [draftStart, draftEnd]);

	const compareDraftLabel = useMemo(() => {
		return `${toYmd(compareDraftStart)} ~ ${toYmd(compareDraftEnd)}`;
	}, [compareDraftStart, compareDraftEnd]);

	const toggleOpen = () => {
		const next = !open;
		setOpen(next);
		if (next) setCompareOpen(false);
		if (next) {
			const r = normalizeRange(value.range);
			setDraft(value);
			setDraftStart(r.from);
			setDraftEnd(r.to);
			// 기본 UX:
			// - 우측(종료) 달력은 종료일의 월
			// - 좌측(시작) 달력은 시작일의 월(단, 동일 월이면 "전월"로 보여줘 2달을 항상 노출)
			const endM = startOfMonth(r.to);
			const startM = startOfMonth(r.from);
			setEndViewMonth(endM);
			setStartViewMonth(startM.getTime() === endM.getTime() ? startOfMonth(subMonths(endM, 1)) : startM);
		}
	};

	const apply = () => {
		const from = draftStart ? toLocalStartOfDay(draftStart) : normalizeRange(draft.range).from;
		const to = toLocalStartOfDay(draftEnd ?? draftStart ?? normalizeRange(draft.range).to);
		const next = { ...draft, range: normalizeRange({ from, to }) };
		props.onChange(next);
		persistState(next);
		setOpen(false);
	};

	const cancel = () => {
		setDraft(value);
		const r = normalizeRange(value.range);
		setDraftStart(r.from);
		setDraftEnd(r.to);
		setOpen(false);
	};

	const openCompareModal = () => {
		const cr = resolveCompareRange(normalizeRange(value.range), value.compareMode, value.compareRange);
		setOpen(false);
		setCompareDraftStart(cr.from);
		setCompareDraftEnd(cr.to);
		const endM = startOfMonth(cr.to);
		const startM = startOfMonth(cr.from);
		setCompareEndViewMonth(endM);
		setCompareStartViewMonth(startM.getTime() === endM.getTime() ? startOfMonth(subMonths(endM, 1)) : startM);
		setCompareOpen(true);
	};

	const cancelCompare = () => {
		const cr = resolveCompareRange(normalizeRange(value.range), value.compareMode, value.compareRange);
		setCompareDraftStart(cr.from);
		setCompareDraftEnd(cr.to);
		setCompareOpen(false);
	};

	const applyCompare = () => {
		const customRange = normalizeRange({ from: compareDraftStart, to: compareDraftEnd });
		const next = { ...value, compareMode: 'custom' as CompareMode, compareRange: customRange };
		props.onChange(next);
		persistState(next);
		setDraft(next);
		setCompareOpen(false);
	};

	const setPresetRange = (r: DateRange) => {
		const rr = normalizeRange(r);
		setDraft((prev) => ({ ...prev, range: rr }));
		setDraftStart(rr.from);
		setDraftEnd(rr.to);
		// 프리셋 선택 시 달력도 즉시 해당 기간이 보이도록 뷰 월을 갱신한다.
		const endM = startOfMonth(rr.to);
		const startM = startOfMonth(rr.from);
		setEndViewMonth(endM);
		setStartViewMonth(startM.getTime() === endM.getTime() ? startOfMonth(subMonths(endM, 1)) : startM);
	};

	// 요구사항: 좌/우 이동은 "선택된 기간 길이"만큼 통째로 이동한다.
	// 예: 7일 기간 -> 7일 이동, 30일 기간 -> 30일 이동
	const shiftByPeriod = (dir: -1 | 1) => {
		const r = normalizeRange(value.range);
		const len = Math.max(1, rangeLengthDays(r));
		const next = addRangeDays(r, dir * len);
		const st = { ...value, range: next };
		props.onChange(st);
		persistState(st);
	};

	const compareLabel = useMemo(() => {
		const cr = normalizeRange(value.range);
		const pr = resolveCompareRange(cr, value.compareMode, value.compareRange);
		const unit =
			props.fixedCompareLabel ? props.fixedCompareLabel :
			value.compareMode === 'prev_day' ? '전일(이전 동일기간)' :
			value.compareMode === 'prev_week' ? '전주(7일 전)' :
			value.compareMode === 'prev_month' ? '전달(1개월 전)' :
			'직접 설정';
		return `${unit} · 비교기간: ${formatRangeLabel(pr)}`;
	}, [value.range, value.compareMode, value.compareRange, props.fixedCompareLabel]);

	const updatePopoverFrame = useCallback((anchor: HTMLElement | null, preferredWidth: number, setStyle: (style: React.CSSProperties) => void) => {
		if (typeof window === 'undefined' || !anchor) return;
		const rect = anchor.getBoundingClientRect();
		const viewportWidth = Math.max(320, window.innerWidth || document.documentElement.clientWidth || 1024);
		const viewportHeight = Math.max(360, window.innerHeight || document.documentElement.clientHeight || 768);
		const margin = 20;
		const gap = 10;
		const width = Math.max(280, Math.min(preferredWidth, viewportWidth - margin * 2));
		const maxLeft = Math.max(margin, viewportWidth - width - margin);
		const left = Math.min(Math.max(rect.right - width, margin), maxLeft);
		let top = rect.bottom + gap;
		let maxHeight = viewportHeight - top - margin;
		const spaceAbove = rect.top - margin - gap;
		if (maxHeight < 320 && spaceAbove > maxHeight) {
			maxHeight = Math.min(spaceAbove, viewportHeight - margin * 2);
			top = Math.max(margin, rect.top - gap - maxHeight);
		}
		maxHeight = Math.max(280, Math.min(maxHeight, viewportHeight - margin * 2));
		setStyle({ left, top, width, maxHeight });
	}, []);

	useLayoutEffect(() => {
		if (!open) return;
		const update = () => updatePopoverFrame(rangeButtonRef.current ?? rootRef.current, 980, setRangePopoverStyle);
		update();
		window.addEventListener('resize', update);
		window.addEventListener('scroll', update, true);
		return () => {
			window.removeEventListener('resize', update);
			window.removeEventListener('scroll', update, true);
		};
	}, [open, updatePopoverFrame]);

	useLayoutEffect(() => {
		if (!compareOpen) return;
		const update = () => updatePopoverFrame(compareButtonRef.current ?? rootRef.current, 560, setComparePopoverStyle);
		update();
		window.addEventListener('resize', update);
		window.addEventListener('scroll', update, true);
		return () => {
			window.removeEventListener('resize', update);
			window.removeEventListener('scroll', update, true);
		};
	}, [compareOpen, updatePopoverFrame]);

	return (
		<div className="ads-controls" ref={rootRef}>
			<div className="ads-controls-left">
				<div className="ads-controls-title">기간</div>
				<div className="ads-controls-sub">{compareLabel}</div>
			</div>

			<div className="ads-controls-right">
				<button type="button" className="btn-ghost ads-nav-btn" onClick={() => shiftByPeriod(-1)} title="이전 기간">
					‹
				</button>

				<button
					type="button"
					className="ads-range-btn"
					onClick={toggleOpen}
					aria-label="date-range"
					ref={rangeButtonRef}
				>
					{(() => {
						const r = normalizeRange(value.range);
						const labelPrefix =
							r.from.getTime() === subDays(today, 1).getTime() && r.to.getTime() === subDays(today, 1).getTime()
								? '어제'
								: r.from.getTime() === today.getTime() && r.to.getTime() === today.getTime()
									? '오늘'
									: '기간';
						return `${labelPrefix}: ${formatRangeLabel(r)}`;
					})()}
				</button>

				<button type="button" className="btn-ghost ads-nav-btn" onClick={() => shiftByPeriod(1)} title="다음 기간">
					›
				</button>

				{props.fixedCompareLabel ? null : <select
					className="ads-compare-select"
					value={value.compareMode}
					onChange={(e) => {
						const v = String(e.target.value) as CompareMode;
						const customRange = v === 'custom'
							? (value.compareRange ?? shiftRange(normalizeRange(value.range), 'prev_day'))
							: value.compareRange;
						setDraft((prev) => ({ ...prev, compareMode: v, compareRange: customRange }));
						// 열려있지 않은 상태에서도 즉시 반영(UX)
						const next = { ...value, compareMode: v, compareRange: customRange };
						props.onChange(next);
						persistState(next);
						if (v === 'custom') {
							const cr = normalizeRange(customRange ?? shiftRange(normalizeRange(value.range), 'prev_day'));
							setOpen(false);
							setCompareDraftStart(cr.from);
							setCompareDraftEnd(cr.to);
							setCompareOpen(true);
						}
					}}
					title="비교 기준"
				>
					<option value="prev_day">전일</option>
					<option value="prev_week">전주</option>
					<option value="prev_month">전달</option>
					<option value="custom">직접</option>
				</select>}

				{props.fixedCompareLabel ? null : (
					<button
						type="button"
						className="btn-ghost"
						onClick={openCompareModal}
						aria-label="compare-date-range"
						title="비교 기간 직접 설정"
						ref={compareButtonRef}
					>
						비교기간 설정
					</button>
				)}
			</div>

			{open && (
				<div className="ads-range-popover" role="dialog" aria-label="기간 선택" style={rangePopoverStyle}>
					<div className="ads-range-popover-body">
						<div className="ads-presets">
							<div className="ads-presets-col">
								<div className="ads-presets-title">빠른 선택</div>
								<div className="ads-presets-grid">
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: today, to: today })}>오늘</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange(defaultYesterdayRange(today))}>어제</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: startOfWeek(today, { weekStartsOn: 1 }), to: today })}>이번 주</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: startOfWeek(subDays(today, 7), { weekStartsOn: 1 }), to: endOfWeek(subDays(today, 7), { weekStartsOn: 1 }) })}>지난 주</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: startOfMonth(today), to: today })}>이번 달</button>
									<button type="button" className="ads-preset" onClick={() => {
										const m = subMonths(today, 1);
										setPresetRange({ from: startOfMonth(m), to: endOfMonth(m) });
									}}>지난 달</button>
								</div>
							</div>
							<div className="ads-presets-col">
								<div className="ads-presets-title">최근</div>
								<div className="ads-presets-grid">
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: subDays(today, 6), to: today })}>최근 7일(오늘 포함)</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: subDays(today, 7), to: subDays(today, 1) })}>최근 7일(오늘 제외)</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: subDays(today, 29), to: today })}>최근 30일(오늘 포함)</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: subDays(today, 30), to: subDays(today, 1) })}>최근 30일(오늘 제외)</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: subDays(today, 59), to: today })}>최근 60일</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: subDays(today, 89), to: today })}>최근 90일</button>
									<button type="button" className="ads-preset" onClick={() => setPresetRange({ from: subDays(today, 179), to: today })}>최근 180일</button>
									<button
										type="button"
										className="ads-preset"
										onClick={() => setPresetRange({ from: subDays(today, 364), to: today })}
									>
										최근 1년
									</button>
								</div>
							</div>
						</div>

						<div className="ads-calendar">
							<div className="ads-calendar-head">
								<div style={{ fontSize: 12, fontWeight: 900 }}>기간 선택</div>
								<div style={{ fontSize: 11, color: '#9ca3af' }}>
									{draftLabel}
								</div>
							</div>

							<div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
								<div data-testid="calendar-start">
									<DatePicker
										inline
										locale="ko"
										selected={draftStart}
										selectsStart
										startDate={draftStart}
										endDate={draftEnd ?? draftStart}
										openToDate={startViewMonth}
										renderCustomHeader={() => {
											return (
												<div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, padding: '8px 10px' }}>
													<button type="button" className="btn-ghost" onClick={() => setStartViewMonth((m) => startOfMonth(subMonths(m, 1)))}>
														‹
													</button>
													<div style={{ fontSize: 13, fontWeight: 900 }}>
														{format(startViewMonth, 'yyyy년 M월', { locale: ko })}
													</div>
													<button type="button" className="btn-ghost" onClick={() => setStartViewMonth((m) => startOfMonth(addMonths(m, 1)))}>
														›
													</button>
												</div>
											);
										}}
										onChange={(d) => {
											if (!d) return;
											const s = toLocalStartOfDay(d);
											// 시작일 선택 시 좌측 달력은 그 달로 고정
											setStartViewMonth(startOfMonth(s));
											const curEnd = draftEnd;
											if (curEnd && s.getTime() <= curEnd.getTime()) {
												setDraftStart(s);
												setDraftEnd(curEnd);
												setDraft((prev) => ({ ...prev, range: normalizeRange({ from: s, to: curEnd }) }));
												return;
											}
											// 시작일이 종료일보다 늦으면 종료일 재선택 유도(null)
											setDraftStart(s);
											setDraftEnd(null);
											setDraft((prev) => ({ ...prev, range: normalizeRange({ from: s, to: s }) }));
										}}
										maxDate={addDays(today, 1)}
									/>
								</div>

								<div data-testid="calendar-end">
									<DatePicker
										inline
										locale="ko"
										selected={draftEnd ?? draftStart}
										selectsEnd
										startDate={draftStart}
										endDate={draftEnd ?? draftStart}
										openToDate={endViewMonth}
										renderCustomHeader={() => {
											return (
												<div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, padding: '8px 10px' }}>
													<button type="button" className="btn-ghost" onClick={() => setEndViewMonth((m) => startOfMonth(subMonths(m, 1)))}>
														‹
													</button>
													<div style={{ fontSize: 13, fontWeight: 900 }}>
														{format(endViewMonth, 'yyyy년 M월', { locale: ko })}
													</div>
													<button type="button" className="btn-ghost" onClick={() => setEndViewMonth((m) => startOfMonth(addMonths(m, 1)))}>
														›
													</button>
												</div>
											);
										}}
										onChange={(d) => {
											if (!d) return;
											const e = toLocalStartOfDay(d);
											setEndViewMonth(startOfMonth(e));
											const s = draftStart;
											if (e.getTime() < s.getTime()) {
												// 종료일이 시작일보다 빠르면 swap
												setDraftStart(e);
												setDraftEnd(s);
												setDraft((prev) => ({ ...prev, range: normalizeRange({ from: e, to: s }) }));
												// 시작일 달력은 swap된 시작일 달로 고정
												setStartViewMonth(startOfMonth(e));
												return;
											}
											setDraftStart(s);
											setDraftEnd(e);
											setDraft((prev) => ({ ...prev, range: normalizeRange({ from: s, to: e }) }));
										}}
										maxDate={addDays(today, 1)}
									/>
								</div>
							</div>

							<div className="ads-range-actions">
								<button type="button" className="btn-ghost" onClick={cancel}>취소</button>
								<button type="button" className="btn-primary" onClick={apply}>적용</button>
							</div>
						</div>
					</div>
				</div>
			)}

			{compareOpen && (
				<div className="ads-range-popover" role="dialog" aria-label="비교 기간 선택" style={comparePopoverStyle}>
					<div className="ads-range-popover-body" style={{ maxWidth: 520 }}>
						<div className="ads-calendar">
							<div className="ads-calendar-head">
								<div>
									<div style={{ fontSize: 12, fontWeight: 900 }}>비교 기간 직접 설정</div>
									<div style={{ fontSize: 11, color: '#9ca3af', marginTop: 2 }}>
										분석 기간과 별도로 비교할 시작일/종료일을 지정합니다.
									</div>
								</div>
								<div style={{ fontSize: 11, color: '#9ca3af' }}>{compareDraftLabel}</div>
							</div>

							<div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
								<div data-testid="compare-calendar-start">
									<DatePicker
										inline
										locale="ko"
										selected={compareDraftStart}
										selectsStart
										startDate={compareDraftStart}
										endDate={compareDraftEnd}
										openToDate={compareStartViewMonth}
										renderCustomHeader={() => (
											<div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, padding: '8px 10px' }}>
												<button type="button" className="btn-ghost" onClick={() => setCompareStartViewMonth((m) => startOfMonth(subMonths(m, 1)))}>
													‹
												</button>
												<div style={{ fontSize: 13, fontWeight: 900 }}>
													{format(compareStartViewMonth, 'yyyy년 M월', { locale: ko })}
												</div>
												<button type="button" className="btn-ghost" onClick={() => setCompareStartViewMonth((m) => startOfMonth(addMonths(m, 1)))}>
													›
												</button>
											</div>
										)}
										onChange={(d) => {
											if (!d) return;
											const s = toLocalStartOfDay(d);
											setCompareStartViewMonth(startOfMonth(s));
											if (s.getTime() <= compareDraftEnd.getTime()) {
												setCompareDraftStart(s);
												return;
											}
											setCompareDraftStart(s);
											setCompareDraftEnd(s);
											setCompareEndViewMonth(startOfMonth(s));
										}}
										maxDate={addDays(today, 1)}
									/>
								</div>

								<div data-testid="compare-calendar-end">
									<DatePicker
										inline
										locale="ko"
										selected={compareDraftEnd}
										selectsEnd
										startDate={compareDraftStart}
										endDate={compareDraftEnd}
										openToDate={compareEndViewMonth}
										renderCustomHeader={() => (
											<div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, padding: '8px 10px' }}>
												<button type="button" className="btn-ghost" onClick={() => setCompareEndViewMonth((m) => startOfMonth(subMonths(m, 1)))}>
													‹
												</button>
												<div style={{ fontSize: 13, fontWeight: 900 }}>
													{format(compareEndViewMonth, 'yyyy년 M월', { locale: ko })}
												</div>
												<button type="button" className="btn-ghost" onClick={() => setCompareEndViewMonth((m) => startOfMonth(addMonths(m, 1)))}>
													›
												</button>
											</div>
										)}
										onChange={(d) => {
											if (!d) return;
											const e = toLocalStartOfDay(d);
											setCompareEndViewMonth(startOfMonth(e));
											if (e.getTime() < compareDraftStart.getTime()) {
												setCompareDraftStart(e);
												setCompareDraftEnd(compareDraftStart);
												setCompareStartViewMonth(startOfMonth(e));
												return;
											}
											setCompareDraftEnd(e);
										}}
										maxDate={addDays(today, 1)}
									/>
								</div>
							</div>

							<div className="ads-range-actions">
								<button type="button" className="btn-ghost" onClick={cancelCompare}>취소</button>
								<button type="button" className="btn-primary" onClick={applyCompare}>비교기간 적용</button>
							</div>
						</div>
					</div>
				</div>
			)}
		</div>
	);
}


