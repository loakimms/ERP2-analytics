import { describe, expect, it } from 'vitest';
import {
	classifyAgentFetchError,
	deriveCollectorOverview,
	deriveTaskState,
	type CollectorOverviewInput,
	type TaskStateInput,
} from './dataCollectionStatus';

const NOW = new Date('2026-10-15T11:00:00').getTime();

function localIso(offsetMs: number): string {
	const d = new Date(NOW - offsetMs);
	const pad = (n: number) => String(n).padStart(2, '0');
	return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function overview(patch: Partial<CollectorOverviewInput>) {
	return deriveCollectorOverview({
		checked: true,
		agentReachable: true,
		agentErrorKind: null,
		agentStoppedByUser: false,
		workerRunning: true,
		workerState: 'POLLING',
		workerUpdatedAt: localIso(10_000),
		targetMatched: true,
		versionMatched: true,
		nowMs: NOW,
		...patch,
	});
}

describe('deriveCollectorOverview', () => {
	it('shows checking before the first status read', () => {
		expect(overview({ checked: false }).state).toBe('checking');
	});

	it('shows POLLING as idle, not running', () => {
		const o = overview({});
		expect(o.state).toBe('idle');
		expect(o.reason).toBe('정상 연결 · 새 작업 대기 중');
		expect(o.worker.label).toBe('대기');
		expect(o.server.label).toBe('연결됨');
		expect(o.version.label).toBe('일치');
		expect(o.workerActive).toBe(false);
	});

	it('shows an actual SCRAPING job as running', () => {
		const o = overview({ workerState: 'SCRAPING_GFA_PERFORMANCE_REPORT', workerJobId: 'job-1' });
		expect(o.state).toBe('running');
		expect(o.reason).toBe('수집 중 · GFA 성과보고서');
		expect(o.worker.label).toBe('실행 중');
	});

	it('distinguishes refused agent connection (failed) from unknown lookup failure', () => {
		expect(overview({ agentReachable: false, agentErrorKind: 'refused' })).toMatchObject({ state: 'failed', reason: 'Host Agent 연결 안 됨', action: 'agent_start' });
		expect(overview({ agentReachable: false, agentErrorKind: 'timeout' })).toMatchObject({ state: 'unknown', reason: '연결 상태 확인 필요', action: 'agent_check' });
		expect(overview({ agentReachable: false, agentErrorKind: 'unknown' })).toMatchObject({ state: 'unknown', reason: '연결 상태 확인 필요' });
		expect(overview({ agentReachable: false, agentErrorKind: 'http_error' }).state).toBe('unknown');
		expect(overview({ agentReachable: false, agentErrorKind: null }).state).toBe('unknown');
	});

	it('shows user-initiated agent stop as stopped, and never shows worker as normal without the agent', () => {
		const o = overview({ agentReachable: false, agentErrorKind: 'unknown', agentStoppedByUser: true });
		expect(o).toMatchObject({ state: 'stopped', reason: 'Host Agent 중지됨' });
		expect(o.worker.label).toBe('확인 불가');
		expect(o.server.label).toBe('확인 불가');
		expect(o.version.label).toBe('확인 불가');
	});

	it('marks auth failure only with explicit evidence', () => {
		expect(overview({ workerRunning: false, workerState: 'AUTH_EXPIRED' })).toMatchObject({ state: 'failed', reason: '서버 인증 만료' });
		expect(overview({ workerState: 'ERROR', workerError: '(401) Unauthorized' }).reason).toBe('서버 인증 만료');
		expect(overview({ workerState: 'ERROR', workerError: 'timeout', workerErrorCount: 1 }).reason).toBe('서버 연결 재시도 중');
	});

	it('treats ERROR_* with a dead worker as failed', () => {
		const o = overview({ workerRunning: false, workerState: 'ERROR_GFA_PERFORMANCE_REPORT' });
		expect(o).toMatchObject({ state: 'failed', reason: 'Worker 오류로 중지 · GFA 성과보고서', action: 'worker_start' });
	});

	it('treats ERROR_* with a live worker as attention (recent job failure), never as normal', () => {
		const o = overview({ workerRunning: true, workerState: 'ERROR_SHOPPING_RANK' });
		expect(o).toMatchObject({ state: 'attention', reason: '최근 작업 실패 · 검색/쇼핑 순위' });
		expect(o.worker.label).toBe('대기');
	});

	it('does not carry past errors after the worker returns to POLLING', () => {
		expect(overview({ workerState: 'POLLING', workerError: 'old failure' }).state).toBe('idle');
	});

	it('escalates repeated polling errors to failed', () => {
		expect(overview({ workerState: 'ERROR', workerError: 'connection reset', workerErrorCount: 3 })).toMatchObject({ state: 'failed', reason: '서버 연결 오류' });
	});

	it('shows a stopped worker as attention with worker start action', () => {
		expect(overview({ workerRunning: false, workerState: 'STOPPED' })).toMatchObject({ state: 'attention', reason: 'Worker 중지', action: 'worker_start' });
	});

	it('flags worker target mismatch and version mismatch as attention', () => {
		expect(overview({ targetMatched: false })).toMatchObject({ state: 'attention', reason: '다른 접속 환경에 연결됨' });
		const v = overview({ versionMatched: false });
		expect(v).toMatchObject({ state: 'attention', reason: '업데이트 필요', action: 'upgrade' });
		expect(v.version.label).toBe('불일치');
	});

	it('flags POLLING_RETRY as attention', () => {
		expect(overview({ workerState: 'POLLING_RETRY' })).toMatchObject({ state: 'attention', reason: '서버 인증 재시도 중' });
	});

	it('applies 2-minute idle and 15-minute active staleness as attention, not failure', () => {
		expect(overview({ workerUpdatedAt: localIso(90_000) }).state).toBe('idle');
		const idleStale = overview({ workerUpdatedAt: localIso(3 * 60_000) });
		expect(idleStale.state).toBe('attention');
		expect(idleStale.reason).toContain('응답 지연');
		expect(overview({ workerState: 'SCRAPING_REVIEW_EXCEL', workerUpdatedAt: localIso(10 * 60_000) }).state).toBe('running');
		expect(overview({ workerState: 'SCRAPING_REVIEW_EXCEL', workerUpdatedAt: localIso(16 * 60_000) }).state).toBe('attention');
	});

	it('flags WAITING_USER as attention', () => {
		expect(overview({ workerState: 'WAITING_USER' }).state).toBe('attention');
	});
});

describe('classifyAgentFetchError', () => {
	it('classifies browser fetch failures', () => {
		expect(classifyAgentFetchError(new TypeError('Failed to fetch'))).toBe('unknown');
		expect(classifyAgentFetchError(new TypeError('NetworkError when attempting to fetch resource.'))).toBe('unknown');
		expect(classifyAgentFetchError(new TypeError('Load failed'))).toBe('unknown');
		expect(classifyAgentFetchError(new Error('net::ERR_CONNECTION_REFUSED'))).toBe('refused');
		expect(classifyAgentFetchError(new Error('connect ECONNREFUSED 127.0.0.1:9230'))).toBe('refused');
		expect(classifyAgentFetchError(Object.assign(new Error('The operation was aborted'), { name: 'AbortError' }))).toBe('timeout');
		expect(classifyAgentFetchError(new Error('HTTP 500'))).toBe('http_error');
		expect(classifyAgentFetchError(new Error('bridge timeout'))).toBe('timeout');
		expect(classifyAgentFetchError(new Error('something else'))).toBe('unknown');
	});
});

function task(patch: Partial<TaskStateInput>) {
	return deriveTaskState({
		enabled: true,
		runnable: true,
		sourceType: 'host_cdp',
		active: false,
		queuedWithoutWorker: false,
		latestStatus: 'SUCCESS',
		hasLatest: true,
		resultTone: 'muted',
		resultTitle: '수집·저장 완료',
		hasPendingCollection: false,
		...patch,
	});
}

describe('deriveTaskState', () => {
	it('maps disabled, manual and unconnected tasks', () => {
		expect(task({ enabled: false }).state).toBe('stopped');
		expect(task({ sourceType: 'manual_import', runnable: false })).toEqual({ state: 'idle', reason: '수동 업로드 전용' });
		expect(task({ runnable: false }).state).toBe('unconfigured');
	});

	it('maps active jobs to running unless queued without a worker', () => {
		expect(task({ active: true }).state).toBe('running');
		expect(task({ active: true, queuedWithoutWorker: true })).toEqual({ state: 'attention', reason: 'Worker 중지로 대기 중' });
	});

	it('keeps last failure separate and honours recovery', () => {
		expect(task({ latestStatus: 'FAILED', resultTone: 'danger', resultTitle: '수집 실패' })).toEqual({ state: 'failed', reason: '수집 실패' });
		expect(task({ latestStatus: 'FAILED', resultTone: 'ok', resultTitle: '이후 재수집 성공' })).toEqual({ state: 'idle', reason: '재수집으로 복구됨' });
	});

	it('maps warn results to attention', () => {
		expect(task({ latestStatus: 'PARTIAL', resultTone: 'warn', resultTitle: '추가 수집 필요' })).toEqual({ state: 'attention', reason: '추가 수집 필요' });
	});

	it('never shows user cancellation as success', () => {
		expect(task({ latestStatus: 'CANCELLED', resultTitle: '사용자 중단' })).toEqual({ state: 'idle', reason: '최근 실행 사용자 중단' });
	});

	it('flags pending dates and handles empty history', () => {
		expect(task({ hasPendingCollection: true }).state).toBe('attention');
		expect(task({ hasLatest: false, latestStatus: null, resultTitle: '아직 실행 이력이 없습니다' })).toEqual({ state: 'idle', reason: '실행 기록 없음' });
	});
});
