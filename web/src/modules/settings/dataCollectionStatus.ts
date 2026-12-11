export type UnifiedState = 'checking' | 'unconfigured' | 'idle' | 'complete' | 'not_collected' | 'running' | 'attention' | 'failed' | 'stopped' | 'unknown';

export type StateTone = 'ok' | 'info' | 'warn' | 'danger' | 'muted';

export const UNIFIED_STATE_LABEL: Record<UnifiedState, string> = {
	checking: '확인 중',
	unconfigured: '미설정',
	idle: '대기',
	complete: '완료',
	not_collected: '미수집',
	running: '실행 중',
	attention: '수집 필요',
	failed: '실패',
	stopped: '중지',
	unknown: '확인 불가',
};

export const UNIFIED_STATE_TONE: Record<UnifiedState, StateTone> = {
	checking: 'muted',
	unconfigured: 'muted',
	idle: 'muted',
	complete: 'ok',
	not_collected: 'warn',
	running: 'info',
	attention: 'warn',
	failed: 'danger',
	stopped: 'muted',
	unknown: 'muted',
};

/** Worker writes its status file every ~10–30s while polling for jobs. */
export const WORKER_IDLE_STALE_MS = 2 * 60 * 1000;
/** Matches the scheduler rule that skips collector jobs silent for 15 minutes. */
export const WORKER_ACTIVE_STALE_MS = 15 * 60 * 1000;

export type AgentErrorKind = 'refused' | 'timeout' | 'http_error' | 'unknown';

export type CollectorAction = 'agent_start' | 'agent_check' | 'worker_start' | 'relogin_worker_start' | 'upgrade' | 'refresh';

export type Indicator = { tone: StateTone; label: string };

export type CollectorOverviewInput = {
	checked: boolean;
	agentReachable: boolean;
	agentErrorKind?: AgentErrorKind | null;
	agentStoppedByUser?: boolean;
	workerRunning: boolean;
	workerState?: string | null;
	workerError?: string | null;
	workerErrorCount?: number | null;
	workerJobId?: string | null;
	workerUpdatedAt?: string | null;
	targetMatched: boolean;
	versionMatched: boolean;
	/** Display only: the worker reported no manage number/version, so a match cannot be confirmed. Never feeds auto-update. */
	workerVersionUnknown?: boolean;
	nowMs: number;
};

export type CollectorOverview = {
	state: UnifiedState;
	reason: string;
	action: CollectorAction | null;
	agent: Indicator;
	worker: Indicator;
	server: Indicator;
	version: Indicator;
	workerActive: boolean;
	workerStale: boolean;
};

const UNKNOWN_INDICATOR: Indicator = { tone: 'muted', label: '확인 불가' };

const WORKER_JOB_LABELS: Record<string, string> = {
	SHOPPING_RANK: '검색/쇼핑 순위',
	MOBILE_ORGANIC_RANK: '모바일 오가닉 순위',
	AD_RANK_DIAGNOSIS: '광고 상품 순위',
	REVIEW_EXCEL: '리뷰 수집',
	REVIEW_REPLY_BACKFILL: '리뷰 답글 본문 보강',
	GFA_CAMPAIGN_INVENTORY: 'GFA 캠페인 목록',
	GFA_ADGROUP_INVENTORY: 'GFA 광고그룹 목록',
	GFA_CREATIVE_DETAIL: 'GFA 소재 컨디션',
	GFA_PERFORMANCE_REPORT: 'GFA 성과보고서',
	ADS_CREATIVE_REPORT: '광고 소재 보고서',
	ADS_SEARCHWORD_REPORT: '광고 검색어 보고서',
	PURCHASE_KEYWORDS: '구매 키워드',
	STORE_VISIT_PATH: '스토어 방문 경로',
};

export function workerJobLabel(state?: string | null): string {
	const s = String(state || '').toUpperCase();
	const suffix = s.replace(/^(SCRAPING|ERROR|RESTARTING)_?/, '').replace(/_CHROME$/, '');
	return WORKER_JOB_LABELS[suffix] || '';
}

export function isWorkerActiveState(state?: string | null): boolean {
	const s = String(state || '').toUpperCase();
	return s.startsWith('SCRAPING') || s.startsWith('RESTARTING_') || s === 'WAITING_USER';
}

export function isWorkerJobErrorState(state?: string | null): boolean {
	return /^ERROR_/.test(String(state || '').toUpperCase());
}

export function parseLocalTimestamp(raw?: string | null): number | null {
	const text = String(raw || '').trim();
	if (!text) return null;
	const ms = new Date(text).getTime();
	return Number.isFinite(ms) ? ms : null;
}

export function classifyAgentFetchError(error: unknown): AgentErrorKind {
	const name = String((error as any)?.name || '');
	const message = String((error as any)?.message || error || '');
	if (name === 'AbortError' || /abort|timeout/i.test(message)) return 'timeout';
	if (/^HTTP \d+/.test(message)) return 'http_error';
	// Browsers raise the same TypeError for refused connections, private-network blocks, CORS and offline,
	// so only an explicit refusal message is treated as a confirmed refusal.
	if (/ERR_CONNECTION_REFUSED|ECONNREFUSED|connection refused/i.test(message)) return 'refused';
	return 'unknown';
}

function minutesAgo(nowMs: number, ms: number): number {
	return Math.max(1, Math.round((nowMs - ms) / 60000));
}

export function deriveCollectorOverview(input: CollectorOverviewInput): CollectorOverview {
	const state = String(input.workerState || '').toUpperCase();
	const active = input.workerRunning && isWorkerActiveState(state);
	const updatedMs = parseLocalTimestamp(input.workerUpdatedAt);
	const staleLimit = active ? WORKER_ACTIVE_STALE_MS : WORKER_IDLE_STALE_MS;
	const stale = input.workerRunning && updatedMs !== null && input.nowMs - updatedMs > staleLimit;
	const base = { workerActive: active, workerStale: stale };

	if (!input.checked) {
		const checking: Indicator = { tone: 'muted', label: '확인 중' };
		return { ...base, state: 'checking', reason: '상태를 확인하는 중입니다', action: null, agent: checking, worker: checking, server: checking, version: checking };
	}

	if (!input.agentReachable) {
		if (input.agentStoppedByUser) {
			return {
				...base,
				state: 'stopped',
				reason: 'Host Agent 중지됨',
				action: 'agent_start',
				agent: { tone: 'muted', label: '중지' },
				worker: UNKNOWN_INDICATOR,
				server: UNKNOWN_INDICATOR,
				version: UNKNOWN_INDICATOR,
			};
		}
		if (input.agentErrorKind === 'refused') {
			return {
				...base,
				state: 'failed',
				reason: 'Host Agent 연결 안 됨',
				action: 'agent_start',
				agent: { tone: 'danger', label: '연결 안 됨' },
				worker: UNKNOWN_INDICATOR,
				server: UNKNOWN_INDICATOR,
				version: UNKNOWN_INDICATOR,
			};
		}
		return {
			...base,
			state: 'unknown',
			reason: '연결 상태 확인 필요',
			action: 'agent_check',
			agent: UNKNOWN_INDICATOR,
			worker: UNKNOWN_INDICATOR,
			server: UNKNOWN_INDICATOR,
			version: UNKNOWN_INDICATOR,
		};
	}

	const agent: Indicator = { tone: 'ok', label: '정상' };
	const version: Indicator = input.versionMatched ? { tone: 'ok', label: '일치' } : { tone: 'warn', label: '불일치' };
	const errorText = String(input.workerError || '');
	const isAuthExpired = state === 'AUTH_EXPIRED' || (state === 'ERROR' && /401|unauthorized/i.test(errorText));

	if (state === 'AUTH_REQUIRED') {
		return {
			...base,
			state: 'failed',
			reason: 'Worker 재인증 필요',
			action: 'relogin_worker_start',
			agent,
			worker: { tone: 'danger', label: '중지(재인증 필요)' },
			server: { tone: 'danger', label: '재인증 필요' },
			version,
		};
	}

	if (isAuthExpired) {
		return {
			...base,
			state: 'failed',
			reason: '서버 인증 만료',
			action: 'relogin_worker_start',
			agent,
			worker: input.workerRunning ? { tone: 'danger', label: '오류' } : { tone: 'danger', label: '중지(인증 만료)' },
			server: { tone: 'danger', label: '인증 만료' },
			version,
		};
	}

	if (!input.workerRunning && (state === 'ERROR' || isWorkerJobErrorState(state))) {
		const job = workerJobLabel(state);
		return {
			...base,
			state: 'failed',
			reason: job ? `Worker 오류로 중지 · ${job}` : 'Worker 오류로 중지',
			action: 'worker_start',
			agent,
			worker: { tone: 'danger', label: '오류로 중지' },
			server: UNKNOWN_INDICATOR,
			version,
		};
	}

	if (input.workerRunning && state === 'ERROR') {
		const repeated = Number(input.workerErrorCount || 0) >= 3;
		return {
			...base,
			state: repeated ? 'failed' : 'attention',
			reason: repeated ? '서버 연결 오류' : '서버 연결 재시도 중',
			action: repeated ? 'worker_start' : null,
			agent,
			worker: { tone: 'warn', label: '재시도 중' },
			server: repeated ? { tone: 'danger', label: '연결 오류' } : { tone: 'warn', label: '재시도 중' },
			version,
		};
	}

	if (!input.workerRunning) {
		return {
			...base,
			state: 'attention',
			reason: 'Worker 중지',
			action: 'worker_start',
			agent,
			worker: { tone: 'warn', label: '중지' },
			server: UNKNOWN_INDICATOR,
			version,
		};
	}

	if (!input.targetMatched) {
		return {
			...base,
			state: 'attention',
			reason: '다른 접속 환경에 연결됨',
			action: 'worker_start',
			agent,
			worker: { tone: 'warn', label: active ? '실행 중' : '대기' },
			server: { tone: 'warn', label: '다른 서버' },
			version,
		};
	}

	const fresh: Indicator = { tone: 'ok', label: '연결됨' };

	if (!input.versionMatched) {
		return {
			...base,
			state: 'attention',
			reason: '업데이트 필요',
			action: 'upgrade',
			agent,
			worker: active ? { tone: 'info', label: '실행 중' } : { tone: 'ok', label: '대기' },
			server: stale ? UNKNOWN_INDICATOR : fresh,
			version,
		};
	}

	if (state === 'POLLING_RETRY') {
		return {
			...base,
			state: 'attention',
			reason: '서버 인증 재시도 중',
			action: null,
			agent,
			worker: { tone: 'warn', label: '재시도 중' },
			server: { tone: 'warn', label: '재시도 중' },
			version,
		};
	}

	if (stale && updatedMs !== null) {
		return {
			...base,
			state: 'attention',
			reason: `응답 지연 · ${minutesAgo(input.nowMs, updatedMs)}분 전 마지막 갱신`,
			action: 'refresh',
			agent,
			worker: { tone: 'warn', label: '응답 지연' },
			server: UNKNOWN_INDICATOR,
			version,
		};
	}

	if (isWorkerJobErrorState(state)) {
		const job = workerJobLabel(state);
		return {
			...base,
			state: 'attention',
			reason: job ? `최근 작업 실패 · ${job}` : '최근 작업 실패',
			action: null,
			agent,
			worker: { tone: 'ok', label: '대기' },
			server: fresh,
			version,
		};
	}

	if (state === 'WAITING_USER') {
		return {
			...base,
			state: 'attention',
			reason: '브라우저에서 사용자 확인 필요',
			action: null,
			agent,
			worker: { tone: 'warn', label: '사용자 확인 대기' },
			server: fresh,
			version,
		};
	}

	if (input.workerVersionUnknown) {
		return {
			...base,
			state: 'attention',
			reason: 'Worker 버전 확인 불가',
			action: 'refresh',
			agent,
			worker: active ? { tone: 'info', label: '실행 중' } : { tone: 'ok', label: '대기' },
			server: fresh,
			version: UNKNOWN_INDICATOR,
		};
	}

	if (active) {
		const job = workerJobLabel(state);
		return {
			...base,
			state: 'running',
			reason: job ? `수집 중 · ${job}` : '수집 중',
			action: null,
			agent,
			worker: { tone: 'info', label: '실행 중' },
			server: fresh,
			version,
		};
	}

	return {
		...base,
		state: 'idle',
		reason: '정상 연결 · 새 작업 대기 중',
		action: null,
		agent,
		worker: { tone: 'ok', label: '대기' },
		server: fresh,
		version,
	};
}

export type MenuSyncReceipt = { synced_at: string; date_from?: string | null; date_to?: string | null; rows_written?: number | null };

export const MENU_SYNC_COMPLETE_TITLE = '수집 완료 (NAS 동기화)';

export type PendingCollectionDates = {
	missing_segments?: Array<[string, string]> | string[][] | null;
	missing_dates_by_table?: Record<string, string[] | null> | null;
};

/**
 * 2026-12-11: a data-only runtime (local) cannot see the NAS collector's own evidence such as
 * "SearchAd returned 0 rows, normal". Today's menu sync compared this task's dates with the NAS and
 * left no difference, so a date it covered that still looks missing here is missing on the NAS
 * collector's terms too, not a sync gap. Returns true only when every missing date lies inside the
 * receipt's range. Use this only on a data-only runtime; a collecting server keeps its own judgment.
 */
export function pendingCoveredByMenuSync(pending?: PendingCollectionDates | null, receipt?: MenuSyncReceipt | null): boolean {
	if (!pending || !receipt) return false;
	const from = String(receipt.date_from || '').trim();
	const to = String(receipt.date_to || '').trim();
	if (!from || !to) return false;
	const dates = new Set<string>();
	for (const segment of pending.missing_segments || []) {
		const start = String(segment?.[0] || '').trim();
		const end = String(segment?.[1] || segment?.[0] || '').trim();
		if (start) dates.add(start);
		if (end) dates.add(end);
	}
	for (const values of Object.values(pending.missing_dates_by_table || {})) {
		for (const value of values || []) {
			const day = String(value || '').trim();
			if (day) dates.add(day);
		}
	}
	if (dates.size === 0) return false;
	// Segment ends bound every date inside them, so checking the ends is enough.
	for (const day of dates) {
		if (day < from || day > to) return false;
	}
	return true;
}

/** Job timestamps from the API are naive UTC (`datetime.utcnow().isoformat()`); treat a missing zone as UTC. */
export function parseApiUtcMs(value?: string | null): number {
	const raw = String(value || '').trim();
	if (!raw) return 0;
	const zoned = /([zZ]|[+-]\d{2}:?\d{2})$/.test(raw) ? raw : `${raw}Z`;
	const ms = new Date(zoned).getTime();
	return Number.isFinite(ms) ? ms : 0;
}

function formatKstHourMinute(ms: number): string {
	const kst = new Date(ms + 9 * 60 * 60 * 1000);
	return `${String(kst.getUTCHours()).padStart(2, '0')}:${String(kst.getUTCMinutes()).padStart(2, '0')}`;
}

export const DATA_PRESENT_COMPLETE_TITLE = '수집 완료 (데이터 확인)';

export type MenuSyncCompletionInput = {
	receipt?: MenuSyncReceipt | null;
	latestStartedAt?: string | null;
	active: boolean;
	hasPendingCollection: boolean;
	hasCollectionError: boolean;
	/**
	 * This screen reads a DB that does not collect on its own (local: data arrives through menu sync).
	 * With no run today and no missing dates, the stored rows themselves count as collected.
	 */
	dataOnlyRuntime?: boolean;
	/** Last date checked for missing rows (`pending_collection.date_to`). */
	checkedThrough?: string | null;
};

/**
 * Today's menu sync filled this task's data: show it as collected.
 * Only when no dates are missing, nothing is running, and the sync is newer than this PC's latest run,
 * so a later real collection result (success or failure) always wins.
 */
export function menuSyncCompletion(input: MenuSyncCompletionInput): { title: string; detail: string } | null {
	const receipt = input.receipt;
	if (input.active || input.hasPendingCollection || input.hasCollectionError) return null;
	const syncedMs = receipt ? parseApiUtcMs(receipt.synced_at) : 0;
	if (!receipt || !syncedMs || syncedMs <= parseApiUtcMs(input.latestStartedAt)) {
		const through = String(input.checkedThrough || '').trim();
		// A run on this PC today always reports its own result, success or failure.
		if (!input.dataOnlyRuntime || String(input.latestStartedAt || '').trim() || !through) return null;
		return {
			title: DATA_PRESENT_COMPLETE_TITLE,
			detail: `${through}까지 빠진 날짜 없이 데이터가 있습니다. 이 PC는 직접 수집하지 않고 메뉴 동기화로 NAS 데이터를 받습니다.`,
		};
	}
	const from = String(receipt.date_from || '').trim();
	const to = String(receipt.date_to || '').trim();
	const range = from && to ? (from === to ? from : `${from} ~ ${to}`) : '';
	const rows = Number(receipt.rows_written || 0);
	return {
		title: MENU_SYNC_COMPLETE_TITLE,
		detail: `${formatKstHourMinute(syncedMs)} 메뉴 동기화로 ${range ? `${range} ` : ''}데이터${rows > 0 ? ` ${rows.toLocaleString()}건` : ''}을 받았습니다. 빠진 날짜가 없습니다. (이 PC에서 직접 수집한 기록은 아닙니다)`,
	};
}

export type TaskStateInput = {
	enabled: boolean;
	runnable: boolean;
	sourceType: string;
	active: boolean;
	queuedWithoutWorker?: boolean;
	latestStatus?: string | null;
	hasLatest: boolean;
	resultTone: StateTone;
	resultTitle: string;
	hasPendingCollection?: boolean;
	hasCollectionError?: boolean;
	/** Title from `menuSyncCompletion` when it matched (today's menu sync, or stored data on a data-only runtime). */
	menuSyncComplete?: string | null;
};

export type TaskState = { state: UnifiedState; reason: string };

export function deriveTaskState(input: TaskStateInput): TaskState {
	const status = String(input.latestStatus || '').toUpperCase();
	if (!input.enabled) return { state: 'stopped', reason: '비활성' };
	if (input.sourceType === 'manual_import') return { state: 'idle', reason: '수동 업로드 전용' };
	if (!input.runnable) return { state: 'unconfigured', reason: '직접 실행 미연결' };
	if (input.active) {
		return input.queuedWithoutWorker ? { state: 'attention', reason: 'Worker 중지로 대기 중' } : { state: 'running', reason: '수집 중' };
	}
	if (input.menuSyncComplete && !input.hasPendingCollection && !input.hasCollectionError) {
		return { state: 'complete', reason: input.menuSyncComplete };
	}
	const recovered = input.resultTitle === '이후 재수집 성공';
	const completionTitle = input.resultTitle === '수집·저장 완료' || input.resultTitle === '수집 완료';
	if (status === 'FAILED' && !recovered) return { state: 'failed', reason: input.resultTitle || '수집 실패' };
	if (!recovered && (input.resultTone === 'warn' || input.resultTone === 'danger')) return { state: 'attention', reason: input.resultTitle };
	// 중단된 실행은 끝까지 수집하지 않았으므로 같은 날 이전 성공이 있어도 완료로 세지 않는다.
	if (status === 'CANCELLED') return { state: 'failed', reason: '최근 실행 사용자 중단' };
	if (input.hasCollectionError) return { state: 'attention', reason: '수집현황 계산 오류' };
	if (input.hasPendingCollection) return { state: 'attention', reason: '추가 수집 필요' };
	if (!input.hasLatest) return { state: 'attention', reason: '미수집' };
	if (recovered) return { state: 'complete', reason: '재수집으로 복구됨' };
	if ((status === 'SUCCESS' || status === 'DONE' || status === 'SKIPPED') && completionTitle) {
		return { state: 'complete', reason: input.resultTitle };
	}
	return { state: 'complete', reason: input.resultTitle || '추가 수집 없음' };
}

export type VersionRowState = 'required' | 'matched' | 'mismatched' | 'unknown';

export type VersionRow = { key: 'required' | 'agent' | 'worker'; label: string; manageNo: string | null; note?: string; state: VersionRowState };

export type VersionCheck = { state: 'matched' | 'mismatched' | 'unknown'; rows: VersionRow[]; indicator: Indicator; needsUpdate: boolean };

export type VersionCheckInput = {
	requiredManageNo: string;
	requiredVersion: string;
	agentReachable: boolean;
	agentManageNo?: string | null;
	agentVersion?: string | null;
	workerRunning: boolean;
	/** Only values the Agent actually reported for the Worker; never substitute the Agent's own number. */
	workerManageNo?: string | null;
	workerVersion?: string | null;
};

function compareVersion(required: { no: string; ver: string }, no?: string | null, ver?: string | null): VersionRowState {
	const n = String(no || '').trim();
	if (!n) return 'unknown';
	if (n !== required.no) return 'mismatched';
	const v = String(ver || '').trim();
	if (!v) return 'unknown';
	return v === required.ver ? 'matched' : 'mismatched';
}

export function deriveVersionCheck(input: VersionCheckInput): VersionCheck {
	const required = { no: String(input.requiredManageNo || '').trim(), ver: String(input.requiredVersion || '').trim() };
	const agentState: VersionRowState = input.agentReachable ? compareVersion(required, input.agentManageNo, input.agentVersion) : 'unknown';
	const workerState: VersionRowState =
		input.agentReachable && input.workerRunning ? compareVersion(required, input.workerManageNo, input.workerVersion) : 'unknown';
	const rows: VersionRow[] = [
		{ key: 'required', label: 'Web 요구 버전', manageNo: required.no || null, state: 'required' },
		{
			key: 'agent',
			label: '실행 Agent',
			manageNo: input.agentReachable ? String(input.agentManageNo || '').trim() || null : null,
			note: input.agentReachable ? undefined : 'Agent 응답 없음',
			state: agentState,
		},
		{
			key: 'worker',
			label: '실행 Worker',
			manageNo: input.agentReachable && input.workerRunning ? String(input.workerManageNo || '').trim() || null : null,
			note: !input.agentReachable ? 'Agent 응답 없음' : !input.workerRunning ? 'Worker 중지' : undefined,
			state: workerState,
		},
	];
	const states = [agentState, workerState];
	const state = states.includes('mismatched') ? 'mismatched' : states.includes('unknown') ? 'unknown' : 'matched';
	const indicator: Indicator =
		state === 'matched' ? { tone: 'ok', label: '일치' } : state === 'mismatched' ? { tone: 'warn', label: '불일치' } : { tone: 'muted', label: '확인 불가' };
	return { state, rows, indicator, needsUpdate: state === 'mismatched' && input.agentReachable };
}

export type DashboardRuntime = 'api' | 'cdp' | 'batch' | 'manual' | 'other';

export type DashboardBucket = 'done' | 'running' | 'attention' | 'failed' | 'other';

export type DashboardTaskInput = {
	taskId: string;
	label: string;
	runtime: DashboardRuntime;
	state: UnifiedState;
	reason: string;
	/** The API only returns `latest_success_job` for jobs started today (KST). */
	hasTodaySuccess: boolean;
};

export type DashboardCounts = { total: number; done: number; running: number; attention: number; failed: number; other: number };

export type CollectionDashboard = {
	scheduled: DashboardCounts;
	byRuntime: Record<DashboardRuntime, DashboardCounts>;
	attentionBreakdown: { pending: number; warning: number; workerWait: number };
	checkList: Array<{ taskId: string; label: string; bucket: 'running' | 'attention' | 'failed'; reason: string }>;
};

export function dashboardRuntime(sourceType?: string | null, preferredRuntime?: string | null): DashboardRuntime {
	if (sourceType === 'manual_import') return 'manual';
	if (sourceType === 'server_api') return 'api';
	if (sourceType === 'host_cdp') return 'cdp';
	if (sourceType === 'server_batch') return 'batch';
	if (preferredRuntime === 'nas') return 'api';
	if (preferredRuntime === 'collector_pc') return 'cdp';
	return 'other';
}

export function dashboardBucket(task: DashboardTaskInput): DashboardBucket {
	if (task.runtime === 'manual') return 'other';
	if (task.state === 'running') return 'running';
	if (task.state === 'failed') return 'failed';
	if (task.state === 'attention' || task.state === 'not_collected') return 'attention';
	if (task.state === 'complete' && task.hasTodaySuccess) return 'done';
	return 'other';
}

const emptyCounts = (): DashboardCounts => ({ total: 0, done: 0, running: 0, attention: 0, failed: 0, other: 0 });

const CHECK_ORDER: Record<'failed' | 'running' | 'attention', number> = { failed: 0, running: 1, attention: 2 };

export function summarizeCollectionDashboard(tasks: DashboardTaskInput[]): CollectionDashboard {
	const scheduled = emptyCounts();
	const byRuntime: Record<DashboardRuntime, DashboardCounts> = { api: emptyCounts(), cdp: emptyCounts(), batch: emptyCounts(), manual: emptyCounts(), other: emptyCounts() };
	const attentionBreakdown = { pending: 0, warning: 0, workerWait: 0 };
	const checkList: CollectionDashboard['checkList'] = [];
	for (const task of tasks) {
		const bucket = dashboardBucket(task);
		const row = byRuntime[task.runtime];
		row.total += 1;
		row[bucket] += 1;
		if (task.runtime === 'manual') continue;
		scheduled.total += 1;
		scheduled[bucket] += 1;
		if (bucket === 'attention') {
			if (task.reason === '추가 수집 필요') attentionBreakdown.pending += 1;
			else if (task.reason === 'Worker 중지로 대기 중') attentionBreakdown.workerWait += 1;
			else attentionBreakdown.warning += 1;
		}
		if (bucket === 'running' || bucket === 'attention' || bucket === 'failed') {
			checkList.push({ taskId: task.taskId, label: task.label, bucket, reason: task.reason });
		}
	}
	checkList.sort((a, b) => CHECK_ORDER[a.bucket] - CHECK_ORDER[b.bucket]);
	return { scheduled, byRuntime, attentionBreakdown, checkList };
}
