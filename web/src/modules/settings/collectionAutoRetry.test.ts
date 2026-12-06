import { describe, expect, it } from 'vitest';
import { describeAutoRetry, formatKstHourMinute, kstTodayIso, parseIncompleteUnits } from './collectionAutoRetry';

const base = {
	max_attempts: 5,
	interval_minutes: 60,
	deadline_at: '2026-12-06T18:00:00+09:00',
	root_date: '2026-12-06',
};

describe('describeAutoRetry', () => {
	it('shows source wait with schedule from server record', () => {
		const n = describeAutoRetry(
			{ ...base, state: 'SCHEDULED', kind: 'source_date_not_open', attempt: 0, next_retry_at: '2026-12-06T00:05:00+00:00', target_date: '2026-12-05' },
			'2026-12-06',
		);
		expect(n?.title).toBe('데이터 제공 대기');
		expect(n?.detail).toContain('수집 대상 2026-12-05');
		expect(n?.detail).toContain('다음 재수집 09:05');
		expect(n?.detail).toContain('자동 재수집 1/5회차');
		expect(n?.detail).toContain('간격 60분');
		expect(n?.detail).toContain('최종 마감 18:00');
	});

	it('shows ad rank progress and missing unit count', () => {
		const n = describeAutoRetry(
			{ ...base, state: 'SCHEDULED', kind: 'ad_rank_incomplete_units', attempt: 1, next_retry_at: '2026-12-06T01:00:00+00:00', job_error: 'ad_rank_search_units_incomplete=383/384,failed=1,missing=0' },
			'2026-12-06',
		);
		expect(n?.title).toBe('재수집 대기');
		expect(n?.detail).toContain('수집현황 0383/0384');
		expect(n?.detail).toContain('수집 완료율 99.74%');
		expect(n?.detail).toContain('검색 단위 1개');
		expect(n?.detail).toContain('자동 재수집 2/5회차');
	});

	it('reports timeout and investigation states', () => {
		expect(describeAutoRetry({ ...base, state: 'EXHAUSTED_DEADLINE', kind: 'source_date_not_open', target_date: '2026-12-05' }, '2026-12-06')?.detail).toContain(
			'source_date_not_open_timeout',
		);
		expect(describeAutoRetry({ ...base, state: 'NOT_RETRYABLE', reason: 'investigation_required', job_error: 'togle_sent_shop_dialog_not_found' }, '2026-12-06')?.title).toBe(
			'원인 조사 필요',
		);
		expect(describeAutoRetry({ ...base, state: 'NOT_RETRYABLE', reason: 'not_retryable_error' }, '2026-12-06')).toBeNull();
	});

	it('shows togle no-data recheck, final confirmation and missed final check separately', () => {
		const togle = { ...base, kind: 'togle_no_data', target_date: '2026-12-05', date_from: '2026-12-05', date_to: '2026-12-05' };
		const waiting = describeAutoRetry({ ...togle, state: 'SCHEDULED', attempt: 0, next_retry_at: '2026-12-06T03:30:00+00:00' }, '2026-12-06');
		expect(waiting?.title).toBe('데이터 없음 · 재확인 대기');
		expect(waiting?.detail).toContain('다음 자동 재확인 12:30');
		expect(waiting?.detail).toContain('재확인 횟수 0/5');
		expect(waiting?.detail).toContain('사용자 조치 불필요');
		const finalSlot = describeAutoRetry({ ...togle, state: 'SCHEDULED', attempt: 4, final_check: true, next_retry_at: '2026-12-06T08:50:00+00:00' }, '2026-12-06');
		expect(finalSlot?.detail).toContain('최종 확인 17:50');
		const confirmed = describeAutoRetry({ ...togle, state: 'EXHAUSTED_MAX_ATTEMPTS', attempt: 5, final_confirmed: true, job_status: 'SUCCESS' }, '2026-12-06');
		expect(confirmed?.title).toBe('데이터 없음 확인');
		expect(confirmed?.tone).toBe('ok');
		expect(confirmed?.detail).toContain('수집 확인 현황 0001/0001');
		expect(confirmed?.detail).toContain('실제 저장 0행');
		const missed = describeAutoRetry({ ...togle, state: 'EXHAUSTED_DEADLINE', attempt: 3, final_check_missed: true, job_status: 'SKIPPED' }, '2026-12-06');
		expect(missed?.title).toBe('최종 확인 미실행');
		expect(missed?.detail).toContain('수집 확인 현황 0000/0001');
		expect(describeAutoRetry({ ...togle, state: 'CANCELLED_BY_SUCCESS' }, '2026-12-06')?.title).toBe('자동 재수집 취소');
	});

	it('keeps previous-day exhausted record but hides old completed record', () => {
		expect(describeAutoRetry({ ...base, state: 'EXHAUSTED_MAX_ATTEMPTS', kind: 'ad_rank_incomplete_units', root_date: '2026-12-05' }, '2026-12-06')).not.toBeNull();
		expect(describeAutoRetry({ ...base, state: 'COMPLETED', attempt: 2, root_date: '2026-12-05' }, '2026-12-06')).toBeNull();
		expect(describeAutoRetry({ ...base, state: 'COMPLETED', attempt: 2 }, '2026-12-06')?.title).toBe('자동 재수집 완료');
	});
});

describe('helpers', () => {
	it('parses incomplete counts and KST times', () => {
		expect(parseIncompleteUnits('ad_rank_cells_incomplete=10/20,failed=2')).toEqual({ done: 10, total: 20 });
		expect(parseIncompleteUnits('no_db_rows_saved')).toBeNull();
		expect(formatKstHourMinute('2026-12-06T09:00:00+00:00')).toBe('18:00');
		expect(kstTodayIso(new Date('2026-12-05T15:30:00Z'))).toBe('2026-12-06');
	});
});
