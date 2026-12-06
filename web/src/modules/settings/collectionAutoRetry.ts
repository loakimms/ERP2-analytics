export type CollectionAutoRetry = {
	state?: string | null;
	kind?: string | null;
	reason?: string | null;
	attempt?: number | null;
	max_attempts?: number | null;
	interval_minutes?: number | null;
	deadline_at?: string | null;
	next_retry_at?: string | null;
	root_date?: string | null;
	target_date?: string | null;
	date_from?: string | null;
	date_to?: string | null;
	job_status?: string | null;
	job_error?: string | null;
	dispatched_attempt?: number | null;
	final_check?: boolean | null;
	final_confirmed?: boolean | null;
	final_check_missed?: boolean | null;
};

export type AutoRetryNotice = {
	tone: 'info' | 'warn' | 'danger' | 'ok';
	title: string;
	detail: string;
};

const pad4 = (n: number) => String(Math.max(0, Math.trunc(n))).padStart(4, '0');

export function formatKstHourMinute(iso?: string | null): string {
	if (!iso) return '';
	const d = new Date(iso);
	if (Number.isNaN(d.getTime())) return '';
	return new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', hour12: false }).format(d);
}

export function kstTodayIso(now: Date = new Date()): string {
	return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit' }).format(now);
}

function targetLabel(r: CollectionAutoRetry): string {
	const from = r.date_from || r.target_date || '';
	const to = r.date_to || r.target_date || '';
	if (!from) return '';
	return from === to || !to ? from : `${from} ~ ${to}`;
}

export function rangeDayCount(r: CollectionAutoRetry): number {
	const from = Date.parse(`${r.date_from || r.target_date || ''}T00:00:00Z`);
	const to = Date.parse(`${r.date_to || r.target_date || ''}T00:00:00Z`);
	if (!Number.isFinite(from) || !Number.isFinite(to) || to < from) return 1;
	return Math.round((to - from) / 86_400_000) + 1;
}

function describeTogleNoData(r: CollectionAutoRetry, target: string, max: number, attempt: number, deadline: string): AutoRetryNotice | null {
	const days = pad4(rangeDayCount(r));
	switch (r.state) {
		case 'SCHEDULED': {
			const next = formatKstHourMinute(r.next_retry_at);
			const nextLabel = r.final_check ? `최종 확인 ${next || '확인중'}` : `다음 자동 재확인 ${next || '확인중'}`;
			return {
				tone: 'info',
				title: '데이터 없음 · 재확인 대기',
				detail: `수집 대상 ${target} · 0건: 현재 조회된 출고내역이 없습니다. 출고 처리 지연 가능성을 고려하여 자동으로 다시 확인합니다. ${nextLabel} · 재확인 횟수 ${attempt}/${max} · 마감 ${deadline} · 사용자 조치 불필요`,
			};
		}
		case 'DISPATCHED':
			return { tone: 'info', title: '데이터 없음 · 재확인 중', detail: `수집 대상 ${target}: 재확인 ${Number(r.dispatched_attempt || attempt + 1)}/${max}회차를 실행했습니다.` };
		case 'EXHAUSTED_MAX_ATTEMPTS':
		case 'EXHAUSTED_DEADLINE':
			if (r.final_confirmed || r.job_status === 'SUCCESS') {
				return {
					tone: 'ok',
					title: '데이터 없음 확인',
					detail: `수집 대상 ${target} · 0건: 해당 날짜의 출고내역이 없는 것으로 확인되었습니다. 수집 확인 현황 ${days}/${days} · 실제 저장 0행 · 정상 조회 완료`,
				};
			}
			return {
				tone: 'warn',
				title: '최종 확인 미실행',
				detail: `수집 대상 ${target}: 마감 ${deadline} 전에 마지막 확인을 실행하지 못해 무실적으로 확정하지 않았습니다. 수집 확인 현황 0000/${days} · 다음 예약 수집에서 다시 확인합니다.`,
			};
		default:
			return null;
	}
}

export function parseIncompleteUnits(error?: string | null): { done: number; total: number } | null {
	const m = String(error || '').match(/incomplete=(\d+)\/(\d+)/);
	if (!m) return null;
	const done = Number(m[1]);
	const total = Number(m[2]);
	if (!Number.isFinite(done) || !Number.isFinite(total) || total <= 0) return null;
	return { done, total };
}

export function describeAutoRetry(r: CollectionAutoRetry | null | undefined, todayKst: string): AutoRetryNotice | null {
	if (!r || !r.state) return null;
	const max = Number(r.max_attempts || 5);
	const attempt = Number(r.attempt || 0);
	const interval = Number(r.interval_minutes || 60);
	const deadline = formatKstHourMinute(r.deadline_at) || '18:00';
	const target = targetLabel(r);
	const isOld = Boolean(r.root_date && r.root_date < todayKst);
	const units = parseIncompleteUnits(r.job_error);
	const progress = units
		? `수집현황 ${pad4(units.done)}/${pad4(units.total)} · 수집 완료율 ${((units.done / units.total) * 100).toFixed(2)}% · `
		: '';
	if (r.kind === 'togle_no_data') {
		const notice = describeTogleNoData(r, target, max, attempt, deadline);
		if (notice) return notice;
	}
	switch (r.state) {
		case 'SCHEDULED': {
			const next = formatKstHourMinute(r.next_retry_at);
			const schedule = `다음 재수집 ${next || '확인중'} · 자동 재수집 ${attempt + 1}/${max}회차 · 간격 ${interval}분 · 최종 마감 ${deadline}`;
			if (r.kind === 'source_date_not_open') {
				return {
					tone: 'info',
					title: '데이터 제공 대기',
					detail: `수집 대상 ${target}: 해당 날짜를 아직 선택할 수 없습니다. 예정된 시간에 자동으로 다시 수집합니다. ${schedule}`,
				};
			}
			if (r.kind === 'ad_rank_incomplete_units' || r.kind === 'ad_rank_rate_limited') {
				const missing = units ? Math.max(0, units.total - units.done) : null;
				return {
					tone: 'info',
					title: '재수집 대기',
					detail: `${progress}미수집된 검색 단위${missing != null ? ` ${missing}개` : ''}만 자동으로 다시 수집합니다. ${schedule}`,
				};
			}
			return { tone: 'info', title: '재수집 대기', detail: `일시 오류로 미수집된 데이터만 자동으로 다시 수집합니다. ${schedule}` };
		}
		case 'DISPATCHED':
			return { tone: 'info', title: '자동 재수집 진행', detail: `${progress}자동 재수집 ${Number(r.dispatched_attempt || attempt + 1)}/${max}회차를 실행했습니다.` };
		case 'EXHAUSTED_MAX_ATTEMPTS':
		case 'EXHAUSTED_DEADLINE': {
			const why = r.state === 'EXHAUSTED_MAX_ATTEMPTS' ? `최대 ${max}회` : `마감 ${deadline}`;
			if (r.kind === 'source_date_not_open') {
				return {
					tone: 'danger',
					title: '데이터 제공 지연',
					detail: `수집 대상 ${target}: ${why}까지 날짜가 열리지 않아 실패로 확정했습니다(source_date_not_open_timeout). 누락 날짜는 추가 수집 필요 날짜에 남아 있습니다.`,
				};
			}
			return {
				tone: 'warn',
				title: '자동 재수집 종료',
				detail: `${progress}${why}까지 자동 재수집했지만 미수집 데이터가 남아 있습니다. 수집 대상 ${target}의 누락 기록은 유지됩니다.`,
			};
		}
		case 'NOT_RETRYABLE':
			if (r.reason === 'investigation_required') {
				return { tone: 'warn', title: '원인 조사 필요', detail: `일시 오류로 확인되지 않은 오류(${r.job_error || '확인중'})라 자동 재수집하지 않습니다.` };
			}
			if (r.reason === 'human_action_required') {
				return { tone: 'warn', title: '조치 필요', detail: '로그인·캡차·작업 중지 등 사람의 조치가 필요한 오류라 자동 재수집하지 않습니다.' };
			}
			return null;
		case 'DISPATCH_FAILED':
			return { tone: 'warn', title: '자동 재수집 실행 실패', detail: '자동 재수집 작업을 시작하지 못했습니다. 수동으로 이어서 수집하세요.' };
		case 'COMPLETED':
			if (isOld || attempt <= 0) return null;
			return { tone: 'ok', title: '자동 재수집 완료', detail: `자동 재수집 ${attempt}회차에서 미수집 데이터를 모두 처리했습니다.` };
		case 'CANCELLED_BY_SUCCESS':
			if (isOld) return null;
			return { tone: 'ok', title: '자동 재수집 취소', detail: '이후 수집이 성공해 남은 자동 재수집을 취소했습니다.' };
		default:
			return null;
	}
}
