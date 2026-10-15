export type UnifiedState = 'checking' | 'unconfigured' | 'idle' | 'running' | 'attention' | 'failed' | 'stopped' | 'unknown';

export type StateTone = 'ok' | 'info' | 'warn' | 'danger' | 'muted';

export const UNIFIED_STATE_LABEL: Record<UnifiedState, string> = {
	checking: '확인 중',
	unconfigured: '미설정',
	idle: '대기',
	running: '실행 중',
	attention: '주의',
	failed: '실패',
	stopped: '중지',
	unknown: '확인 불가',
};

export const UNIFIED_STATE_TONE: Record<UnifiedState, StateTone> = {
	checking: 'muted',
	unconfigured: 'muted',
	idle: 'ok',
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
	const recovered = input.resultTitle === '이후 재수집 성공';
	if (status === 'FAILED' && !recovered) return { state: 'failed', reason: input.resultTitle || '수집 실패' };
	if (!recovered && (input.resultTone === 'warn' || input.resultTone === 'danger')) return { state: 'attention', reason: input.resultTitle };
	if (status === 'CANCELLED') return { state: 'idle', reason: '최근 실행 사용자 중단' };
	if (input.hasPendingCollection) return { state: 'attention', reason: '추가 수집 필요' };
	if (!input.hasLatest) return { state: 'idle', reason: '실행 기록 없음' };
	if (recovered) return { state: 'idle', reason: '재수집으로 복구됨' };
	return { state: 'idle', reason: input.resultTitle || '최근 실행 완료' };
}
