import { describe, expect, it } from 'vitest';
import {
	classifyAgentFetchError,
	dashboardBucket,
	dashboardRuntime,
	deriveCollectorOverview,
	deriveTaskState,
	deriveVersionCheck,
	DATA_PRESENT_COMPLETE_TITLE,
	MENU_SYNC_COMPLETE_TITLE,
	menuSyncCompletion,
	pendingCoveredByMenuSync,
	parseApiUtcMs,
	summarizeCollectionDashboard,
	UNIFIED_STATE_TONE,
	type CollectorOverviewInput,
	type DashboardTaskInput,
	type TaskStateInput,
	type VersionCheckInput,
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

	it('asks for re-authentication when the worker reports AUTH_REQUIRED', () => {
		const o = overview({ workerRunning: false, workerState: 'AUTH_REQUIRED' });
		expect(o).toMatchObject({ state: 'failed', reason: 'Worker 재인증 필요', action: 'relogin_worker_start' });
		expect(o.worker.label).toBe('중지(재인증 필요)');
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

describe('deriveCollectorOverview worker version unknown', () => {
	it('keeps normal when both versions are confirmed matched', () => {
		const o = overview({ versionMatched: true, workerVersionUnknown: false });
		expect(o).toMatchObject({ state: 'idle', reason: '정상 연결 · 새 작업 대기 중' });
		expect(o.version.label).toBe('일치');
	});

	it('shows attention (not failed, not normal) when the worker version is unreported', () => {
		const o = overview({ versionMatched: true, workerVersionUnknown: true });
		expect(o).toMatchObject({ state: 'attention', reason: 'Worker 버전 확인 불가', action: 'refresh' });
		expect(o.agent.label).toBe('정상');
		expect(o.worker.label).toBe('대기');
		expect(o.server.label).toBe('연결됨');
		expect(o.version.label).toBe('확인 불가');
	});

	it('never asks for an update just because the worker version is unreported', () => {
		expect(overview({ versionMatched: true, workerVersionUnknown: true }).action).not.toBe('upgrade');
	});

	it('keeps the real worker job state on the worker card while collecting', () => {
		const o = overview({ workerState: 'SCRAPING_REVIEW_EXCEL', workerVersionUnknown: true });
		expect(o).toMatchObject({ state: 'attention', reason: 'Worker 버전 확인 불가', workerActive: true });
		expect(o.worker.label).toBe('실행 중');
	});

	it('keeps the existing update decision for a real version mismatch', () => {
		const o = overview({ versionMatched: false, workerVersionUnknown: true });
		expect(o).toMatchObject({ state: 'attention', reason: '업데이트 필요', action: 'upgrade' });
		expect(o.version.label).toBe('불일치');
	});

	it('lets more important states win over an unreported worker version', () => {
		const u = { workerVersionUnknown: true };
		expect(overview({ ...u, agentReachable: false, agentErrorKind: 'refused' })).toMatchObject({ state: 'failed', reason: 'Host Agent 연결 안 됨' });
		expect(overview({ ...u, workerRunning: false, workerState: 'AUTH_EXPIRED' })).toMatchObject({ state: 'failed', reason: '서버 인증 만료' });
		expect(overview({ ...u, workerRunning: false, workerState: 'ERROR_GFA_PERFORMANCE_REPORT' }).state).toBe('failed');
		expect(overview({ ...u, workerRunning: false, workerState: 'STOPPED' }).reason).toBe('Worker 중지');
		expect(overview({ ...u, workerState: 'ERROR', workerError: 'connection reset', workerErrorCount: 3 }).reason).toBe('서버 연결 오류');
		expect(overview({ ...u, targetMatched: false }).reason).toBe('다른 접속 환경에 연결됨');
		expect(overview({ ...u, workerState: 'POLLING_RETRY' }).reason).toBe('서버 인증 재시도 중');
		expect(overview({ ...u, workerUpdatedAt: localIso(3 * 60_000) }).reason).toContain('응답 지연');
		expect(overview({ ...u, workerState: 'ERROR_SHOPPING_RANK' }).reason).toBe('최근 작업 실패 · 검색/쇼핑 순위');
		expect(overview({ ...u, workerState: 'WAITING_USER' }).reason).toBe('브라우저에서 사용자 확인 필요');
	});

	it('treats an omitted flag as confirmed (existing callers unchanged)', () => {
		expect(overview({}).state).toBe('idle');
	});

	it('matches the version card: unreported worker row is unknown, not mismatched', () => {
		const c = deriveVersionCheck({
			requiredManageNo: '20261008-0904',
			requiredVersion: '2026.10.08-page-metrics-regex-fix',
			agentReachable: true,
			agentManageNo: '20261008-0904',
			agentVersion: '2026.10.08-page-metrics-regex-fix',
			workerRunning: true,
			workerManageNo: '',
			workerVersion: '',
		});
		expect(c.rows[2]?.state).toBe('unknown');
		expect(c).toMatchObject({ state: 'unknown', needsUpdate: false });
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
		expect(task({ latestStatus: 'FAILED', resultTone: 'ok', resultTitle: '이후 재수집 성공' })).toEqual({ state: 'complete', reason: '재수집으로 복구됨' });
	});

	it('maps warn results to attention', () => {
		expect(task({ latestStatus: 'PARTIAL', resultTone: 'warn', resultTitle: '추가 수집 필요' })).toEqual({ state: 'attention', reason: '추가 수집 필요' });
	});

	it('never shows user cancellation as success', () => {
		expect(task({ latestStatus: 'CANCELLED', resultTitle: '사용자 중단' })).toEqual({ state: 'failed', reason: '최근 실행 사용자 중단' });
	});

	it('flags pending dates and handles empty history', () => {
		expect(task({ hasPendingCollection: true }).state).toBe('attention');
		expect(task({ hasLatest: false, latestStatus: null, resultTitle: '오늘 실행 기록 없음' })).toEqual({ state: 'attention', reason: '미수집' });
		expect(task({ latestStatus: 'SUCCESS', resultTitle: '수집·저장 완료' })).toEqual({ state: 'complete', reason: '수집·저장 완료' });
		expect(task({ latestStatus: 'SKIPPED', resultTitle: '수집 완료' })).toEqual({ state: 'complete', reason: '수집 완료' });
		expect(UNIFIED_STATE_TONE.complete).toBe('ok');
		expect(UNIFIED_STATE_TONE.not_collected).toBe('warn');
		expect(UNIFIED_STATE_TONE.idle).toBe('muted');
	});

	it('shows collection calculation errors separately from normal pending dates', () => {
		expect(task({ hasCollectionError: true, hasPendingCollection: true })).toEqual({ state: 'attention', reason: '수집현황 계산 오류' });
	});

	it('shows a newer menu sync with no missing dates as collected', () => {
		expect(task({ hasLatest: false, latestStatus: null, resultTitle: '오늘 실행 기록 없음', menuSyncComplete: MENU_SYNC_COMPLETE_TITLE })).toEqual({
			state: 'complete',
			reason: MENU_SYNC_COMPLETE_TITLE,
		});
		expect(task({ latestStatus: 'PARTIAL', resultTone: 'warn', resultTitle: '추가 수집 필요', menuSyncComplete: MENU_SYNC_COMPLETE_TITLE }).state).toBe('complete');
		expect(task({ menuSyncComplete: MENU_SYNC_COMPLETE_TITLE, hasPendingCollection: true }).state).toBe('attention');
		expect(task({ menuSyncComplete: MENU_SYNC_COMPLETE_TITLE, active: true }).state).toBe('running');
	});
});

describe('menuSyncCompletion', () => {
	const receipt = { synced_at: '2026-12-09T02:38:15+00:00', date_from: '2026-12-08', date_to: '2026-12-09', rows_written: 5600 };
	const base = { receipt, latestStartedAt: null, active: false, hasPendingCollection: false, hasCollectionError: false };

	it('marks synced tasks complete with the sync time in KST', () => {
		const result = menuSyncCompletion(base);
		expect(result?.title).toBe(MENU_SYNC_COMPLETE_TITLE);
		expect(result?.detail).toContain('11:38 메뉴 동기화로 2026-12-08 ~ 2026-12-09 데이터 5,600건');
	});

	it('lets a later collection run on this PC win over the sync', () => {
		expect(menuSyncCompletion({ ...base, latestStartedAt: '2026-12-09T03:00:00' })).toBeNull();
		expect(menuSyncCompletion({ ...base, latestStartedAt: '2026-12-09T02:00:00' })).not.toBeNull();
	});

	it('does not claim completion while running, with missing dates, or without a receipt', () => {
		expect(menuSyncCompletion({ ...base, active: true })).toBeNull();
		expect(menuSyncCompletion({ ...base, hasPendingCollection: true })).toBeNull();
		expect(menuSyncCompletion({ ...base, hasCollectionError: true })).toBeNull();
		expect(menuSyncCompletion({ ...base, receipt: null })).toBeNull();
	});

	it('treats stored data with no missing dates as collected on a data-only runtime', () => {
		const local = { ...base, receipt: null, dataOnlyRuntime: true, checkedThrough: '2026-12-08' };
		const result = menuSyncCompletion(local);
		expect(result?.title).toBe(DATA_PRESENT_COMPLETE_TITLE);
		expect(result?.detail).toContain('2026-12-08까지 빠진 날짜 없이');
		expect(menuSyncCompletion({ ...local, dataOnlyRuntime: false })).toBeNull();
		expect(menuSyncCompletion({ ...local, hasPendingCollection: true })).toBeNull();
		expect(menuSyncCompletion({ ...local, checkedThrough: null })).toBeNull();
		// A run on this PC today reports its own result instead.
		expect(menuSyncCompletion({ ...local, latestStartedAt: '2026-12-09T01:00:00' })).toBeNull();
		expect(task({ hasLatest: false, latestStatus: null, menuSyncComplete: DATA_PRESENT_COMPLETE_TITLE })).toEqual({
			state: 'complete',
			reason: DATA_PRESENT_COMPLETE_TITLE,
		});
	});

	it('reads naive API timestamps as UTC', () => {
		expect(parseApiUtcMs('2026-12-09T02:38:15')).toBe(Date.parse('2026-12-09T02:38:15Z'));
		expect(parseApiUtcMs('')).toBe(0);
	});
});

describe('deriveVersionCheck', () => {
	const REQ_NO = '20261008-0904';
	const REQ_VER = '2026.10.08-page-metrics-regex-fix';
	const check = (patch: Partial<VersionCheckInput>) =>
		deriveVersionCheck({
			requiredManageNo: REQ_NO,
			requiredVersion: REQ_VER,
			agentReachable: true,
			agentManageNo: REQ_NO,
			agentVersion: REQ_VER,
			workerRunning: true,
			workerManageNo: REQ_NO,
			workerVersion: REQ_VER,
			...patch,
		});
	const rowStates = (c: ReturnType<typeof check>) => c.rows.map((r) => `${r.key}:${r.state}:${r.manageNo ?? '-'}`);

	it('shows all three manage numbers and reports a match', () => {
		const c = check({});
		expect(c.state).toBe('matched');
		expect(c.indicator).toEqual({ tone: 'ok', label: '일치' });
		expect(rowStates(c)).toEqual([`required:required:${REQ_NO}`, `agent:matched:${REQ_NO}`, `worker:matched:${REQ_NO}`]);
		expect(c.needsUpdate).toBe(false);
	});

	it('flags an old agent as mismatched and asks for an update', () => {
		const c = check({ agentManageNo: '20261001-0000', agentVersion: '2026.10.01-old' });
		expect(c.state).toBe('mismatched');
		expect(c.indicator).toEqual({ tone: 'warn', label: '불일치' });
		expect(c.rows[1]).toMatchObject({ state: 'mismatched', manageNo: '20261001-0000' });
		expect(c.rows[2]?.state).toBe('matched');
		expect(c.needsUpdate).toBe(true);
	});

	it('flags a worker-only mismatch', () => {
		const c = check({ workerManageNo: '20260930-1200', workerVersion: '2026.09.30-x' });
		expect(c.state).toBe('mismatched');
		expect(c.rows[2]).toMatchObject({ state: 'mismatched', manageNo: '20260930-1200' });
	});

	it('treats the same number with a different version string as mismatched', () => {
		expect(check({ agentVersion: '2026.10.08-other' }).rows[1]?.state).toBe('mismatched');
	});

	it('never borrows the agent number for an unreported worker', () => {
		const c = check({ workerManageNo: '', workerVersion: '' });
		expect(c.state).toBe('unknown');
		expect(c.indicator.label).toBe('확인 불가');
		expect(c.rows[2]).toMatchObject({ state: 'unknown', manageNo: null });
	});

	it('reports unknown when the agent does not answer', () => {
		const c = check({ agentReachable: false });
		expect(c.state).toBe('unknown');
		expect(c.rows[1]).toMatchObject({ state: 'unknown', manageNo: null, note: 'Agent 응답 없음' });
		expect(c.rows[2]).toMatchObject({ state: 'unknown', note: 'Agent 응답 없음' });
		expect(c.needsUpdate).toBe(false);
	});

	it('marks a stopped worker as unknown, but a mismatch still wins', () => {
		expect(check({ workerRunning: false }).rows[2]).toMatchObject({ state: 'unknown', note: 'Worker 중지' });
		expect(check({ workerRunning: false }).state).toBe('unknown');
		expect(check({ workerRunning: false, agentManageNo: '20261001-0000' }).state).toBe('mismatched');
	});
});

describe('summarizeCollectionDashboard', () => {
	const t = (taskId: string, runtime: DashboardTaskInput['runtime'], state: DashboardTaskInput['state'], reason: string, hasTodaySuccess = false): DashboardTaskInput => ({
		taskId,
		label: taskId,
		runtime,
		state,
		reason,
		hasTodaySuccess,
	});

	it('maps sources to runtimes like the registration counts', () => {
		expect(dashboardRuntime('manual_import', 'web_manual')).toBe('manual');
		expect(dashboardRuntime('server_api', 'nas')).toBe('api');
		expect(dashboardRuntime('host_cdp', 'collector_pc')).toBe('cdp');
		expect(dashboardRuntime('server_batch', null)).toBe('batch');
		expect(dashboardRuntime('server_api', null)).toBe('api');
	});

	it('counts done only when today succeeded and nothing is pending', () => {
		expect(dashboardBucket(t('a', 'api', 'complete', '수집·저장 완료', true))).toBe('done');
		expect(dashboardBucket(t('b', 'api', 'attention', '추가 수집 필요', true))).toBe('attention');
		expect(dashboardBucket(t('c', 'api', 'not_collected', '오늘 실행 기록 없음', false))).toBe('attention');
	});

	it('does not count a user-stopped latest run as done even if today had an earlier success', () => {
		const stopped = deriveTaskState({
			enabled: true, runnable: true, sourceType: 'host_cdp', active: false, latestStatus: 'CANCELLED',
			hasLatest: true, resultTone: 'muted', resultTitle: '사용자 중단',
		});
		const bucket = dashboardBucket(t('v', 'cdp', stopped.state, stopped.reason, true));
		expect(bucket).toBe('failed');
		const d = summarizeCollectionDashboard([t('v', 'cdp', stopped.state, stopped.reason, true)]);
		expect(d.scheduled.done).toBe(0);
		expect(d.checkList).toEqual([{ taskId: 'v', label: 'v', bucket: 'failed', reason: '최근 실행 사용자 중단' }]);
	});

	it('does not treat missing history or pending dates as failure', () => {
		expect(dashboardBucket(t('a', 'cdp', 'not_collected', '오늘 실행 기록 없음'))).toBe('attention');
		expect(dashboardBucket(t('b', 'cdp', 'attention', '추가 수집 필요'))).toBe('attention');
		expect(dashboardBucket(t('c', 'cdp', 'failed', '수집 실패'))).toBe('failed');
	});

	it('keeps manual uploads out of scheduled counts', () => {
		const d = summarizeCollectionDashboard([t('m', 'manual', 'idle', '수동 업로드 전용'), t('a', 'api', 'running', '수집 중')]);
		expect(d.scheduled).toEqual({ total: 1, done: 0, running: 1, attention: 0, failed: 0, other: 0 });
		expect(d.byRuntime.manual.total).toBe(1);
		expect(d.byRuntime.manual.other).toBe(1);
	});

	it('reproduces the live 22-task composition (17 pending, nothing failed)', () => {
		const tasks: DashboardTaskInput[] = [
			...Array.from({ length: 8 }, (_, i) => t(`api-p${i}`, 'api', 'attention', '추가 수집 필요')),
			t('api-draft', 'api', 'not_collected', '오늘 실행 기록 없음'),
			...Array.from({ length: 9 }, (_, i) => t(`cdp-p${i}`, 'cdp', 'attention', '추가 수집 필요')),
			...Array.from({ length: 3 }, (_, i) => t(`cdp-i${i}`, 'cdp', 'not_collected', '오늘 실행 기록 없음')),
			t('manual', 'manual', 'idle', '수동 업로드 전용'),
		];
		const d = summarizeCollectionDashboard(tasks);
		expect(d.byRuntime.api.total + d.byRuntime.cdp.total + d.byRuntime.manual.total).toBe(22);
		expect([d.byRuntime.api.total, d.byRuntime.cdp.total, d.byRuntime.manual.total]).toEqual([9, 12, 1]);
		expect(d.scheduled).toEqual({ total: 21, done: 0, running: 0, attention: 21, failed: 0, other: 0 });
		expect(d.attentionBreakdown).toEqual({ pending: 17, warning: 4, workerWait: 0 });
		expect(d.checkList).toHaveLength(21);
	});

	it('splits attention reasons and orders the check list failed, running, attention', () => {
		const d = summarizeCollectionDashboard([
			t('p', 'api', 'attention', '추가 수집 필요'),
			t('w', 'cdp', 'attention', 'Worker 중지로 대기 중'),
			t('x', 'cdp', 'attention', '부분 수집'),
			t('r', 'cdp', 'running', '수집 중'),
			t('f', 'api', 'failed', '수집 실패'),
			t('d', 'api', 'complete', '수집·저장 완료', true),
		]);
		expect(d.attentionBreakdown).toEqual({ pending: 1, warning: 1, workerWait: 1 });
		expect(d.checkList.map((c) => c.taskId)).toEqual(['f', 'r', 'p', 'w', 'x']);
		expect(d.scheduled).toEqual({ total: 6, done: 1, running: 1, attention: 3, failed: 1, other: 0 });
		const sum = (k: 'api' | 'cdp') => d.byRuntime[k].done + d.byRuntime[k].running + d.byRuntime[k].attention + d.byRuntime[k].failed + d.byRuntime[k].other;
		expect(sum('api')).toBe(d.byRuntime.api.total);
		expect(sum('cdp')).toBe(d.byRuntime.cdp.total);
	});
});

describe('pendingCoveredByMenuSync (2026-12-11 로컬 거짓 누락)', () => {
	const receipt = { synced_at: '2026-12-11T00:49:08Z', date_from: '2026-12-10', date_to: '2026-12-11', rows_written: 29 };

	it('누락 날짜가 모두 오늘 동기화 범위 안이면 true', () => {
		expect(
			pendingCoveredByMenuSync(
				{ missing_segments: [['2026-12-10', '2026-12-10']], missing_dates_by_table: { naver_ad_searchword_daily: ['2026-12-10'] } },
				receipt,
			),
		).toBe(true);
	});

	it('범위 밖 날짜가 하나라도 있으면 false (구매키워드 12-09)', () => {
		expect(
			pendingCoveredByMenuSync(
				{ missing_segments: [['2026-12-09', '2026-12-09']], missing_dates_by_table: { naver_smartstore_search_query_daily: ['2026-12-09'] } },
				receipt,
			),
		).toBe(false);
		expect(pendingCoveredByMenuSync({ missing_segments: [['2026-12-09', '2026-12-10']] }, receipt)).toBe(false);
	});

	it('동기화 기록이나 누락 날짜가 없으면 false', () => {
		expect(pendingCoveredByMenuSync({ missing_segments: [['2026-12-10', '2026-12-10']] }, null)).toBe(false);
		expect(pendingCoveredByMenuSync(null, receipt)).toBe(false);
		expect(pendingCoveredByMenuSync({ missing_segments: [] }, receipt)).toBe(false);
	});
});
