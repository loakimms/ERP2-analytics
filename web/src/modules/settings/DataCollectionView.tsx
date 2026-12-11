import React, { useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { useLocation, useNavigate } from 'react-router-dom';
import { useMaybeAuth } from '../auth/AuthProvider';
import { getHostSetupDownloads } from '../layout/hostSetupDownloads';
import { buildErp2ClientIpHeaders, discoverNasHostCdpIp } from '../layout/hostCdpClient';
import {
	REQUIRED_HOST_AGENT_MANAGE_NO,
	REQUIRED_HOST_AGENT_VERSION,
	VISIT_PATH_UNSUPPORTED_AGENT_MESSAGE,
	isHostAgentNewerThanRequired,
	isVisitPathCapableRelease,
} from '../hostAgentRelease';
import {
	UNIFIED_STATE_LABEL,
	UNIFIED_STATE_TONE,
	classifyAgentFetchError,
	dashboardBucket,
	dashboardRuntime,
	deriveCollectorOverview,
	deriveTaskState,
	deriveVersionCheck,
	summarizeCollectionDashboard,
	type AgentErrorKind,
	type CollectionDashboard,
	type CollectorAction,
	type DashboardBucket,
	type DashboardCounts,
	type DashboardTaskInput,
	type Indicator,
	type UnifiedState,
	type VersionCheck,
	DATA_PRESENT_COMPLETE_TITLE,
	MENU_SYNC_COMPLETE_TITLE,
	menuSyncCompletion,
	pendingCoveredByMenuSync,
	type MenuSyncReceipt,
} from './dataCollectionStatus';
import {
	formatReviewReplyDailyRunning,
	formatReviewReplyDailySummary,
	readReviewReplyDailyProgress,
	reviewReplyDailyStageLabel,
} from './reviewReplyDailyProgress';
import { assertHostAgentUpdateAllowed, HOST_AGENT_AUTO_UPDATE_ENABLED, HOST_AGENT_HOSTPORT, HOST_AGENT_ORIGIN } from '../hostAgentConfig';
import { describeAutoRetry, kstTodayIso, type CollectionAutoRetry } from './collectionAutoRetry';

const HOST_AGENT_LOCAL_ORIGIN = HOST_AGENT_ORIGIN;
const HOST_AGENT_START_PROTOCOL_URL = 'erp2-analytics-host-agent://start';
const HOST_AGENT_BRIDGE_MESSAGE_TYPE = 'erp2-analytics-host-agent-bridge';
const COLLECTOR_BRIDGE_TIMEOUT_MS = 15000;
const HOST_AGENT_FETCH_TIMEOUT_MS = 12_000;
const HOST_AGENT_AUTO_UPDATE_COOLDOWN_MS = 30 * 60 * 1000;
const HOST_AGENT_AUTO_UPDATE_KEY_PREFIX = 'analytics:host-agent:auto-update-attempt';
const COLLECTOR_TASK_PROGRESS_KEY = 'analytics:collector:task-progress:v1';
const COLLECTOR_DEVICE_ID_KEY = 'analytics:collector:device-id:v1';
const COLLECTION_DATA_CHANGED_EVENT = 'erp2-analytics:collection-data-changed';
const COLLECTION_DATA_CHANGED_STORAGE_KEY = 'erp2-analytics.collectionDataChangedAt';

type CollectionJob = {
	job_id: string;
	task_id: string;
	run_mode: string;
	source_type: string;
	status: string;
	target_date?: string | null;
	date_from?: string | null;
	date_to?: string | null;
	rows_written?: number | null;
	detail?: any;
	error?: string | null;
	started_at?: string | null;
	finished_at?: string | null;
};

type ReviewReplyAutomationConfig = {
	style_level: number;
	target_ratings: number[];
	auto_approve: boolean;
	auto_post: boolean;
};

const REVIEW_REPLY_STYLE_LEVELS = [1, 2, 3, 4, 5];
const REVIEW_REPLY_TARGET_RATINGS = [5, 4, 3, 2, 1];

type PurchaseQueryBasisSourceStat = { rows?: number | null; min_date?: string | null; max_date?: string | null };

type PurchaseQueryBasisLastRun = {
	job_id?: string | null;
	finished_at?: string | null;
	status?: string | null;
	succeeded_days?: number | null;
	failed_days?: number | null;
	failed_dates?: string[] | null;
	saved_rows?: number | null;
	last_date?: string | null;
};

type PurchaseQueryBasisStatus = {
	table: string;
	basis?: string | null;
	rows?: number | null;
	min_date?: string | null;
	max_date?: string | null;
	auto?: PurchaseQueryBasisSourceStat | null;
	upload?: PurchaseQueryBasisSourceStat | null;
	window_start?: string | null;
	before_window?: { date_from?: string | null; date_to?: string | null; total_days?: number | null; held_days?: number | null; missing_days?: number | null } | null;
	last_run?: PurchaseQueryBasisLastRun | null;
	error?: string | null;
};

type CollectionTask = {
	task_id: string;
	label: string;
	domain: string;
	source_type: string;
	provider?: string | null;
	preferred_runtime?: string | null;
	fallback_runtime?: string | null;
	requires_installed_collector?: boolean;
	target_tables: string[];
	enabled: boolean;
	schedule_enabled: boolean;
	schedule_time?: string | null;
	description?: string | null;
	runnable: boolean;
	supports_retry_incomplete?: boolean;
	automation_config?: ReviewReplyAutomationConfig | null;
	latest_job?: CollectionJob | null;
	latest_success_job?: CollectionJob | null;
	auto_retry?: CollectionAutoRetry | null;
	/** Rows this task received today through menu sync. Display only: not a collection run on this PC. */
	menu_sync_receipt?: MenuSyncReceipt | null;
	purchase_query_basis?: PurchaseQueryBasisStatus[] | null;
	pending_collection?: {
		date_from?: string | null;
		date_to?: string | null;
		missing_date_count?: number | null;
		missing_segments?: Array<[string, string]> | string[][] | null;
		missing_dates_by_table?: Record<string, string[] | null> | null;
		confirmed_empty_date_count?: number | null;
		confirmed_empty_segments?: Array<[string, string]> | string[][] | null;
		no_data_dates?: string[] | null;
		excluded_only_dates?: string[] | null;
		lookback_days?: number | null;
		missing_unit_summary?: Record<string, { missing_date_count?: number | null; missing_segments?: Array<[string, string]> | string[][] | null }> | null;
		non_operating_unit_summary?: {
			service_name?: string | null;
			reference_from?: string | null;
			units?: Record<
				string,
				{
					raw_date_from?: string | null;
					raw_date_to?: string | null;
					raw_day_count?: number | null;
					non_operating_date_count?: number | null;
					non_operating_segments?: Array<[string, string]> | string[][] | null;
					reason?: string | null;
				}
			> | null;
		} | null;
		collection_status?: string | null;
		collection_errors?: Record<string, string> | null;
		has_pending?: boolean | null;
		expected_search_keyword_count?: number | null;
		collected_search_keyword_count?: number | null;
		expected_keyword_count?: number | null;
		collected_keyword_count?: number | null;
		missing_keyword_count?: number | null;
		exposed_keyword_count?: number | null;
		rank_exposure_anomaly?: boolean | null;
		baseline_exposed_count?: number | null;
	} | null;
};

type CollectionTasksResponse = {
	ok: boolean;
	tasks: CollectionTask[];
	coverage?: Record<string, Array<{ table: string; rows: number; min_date?: string | null; max_date?: string | null; error?: string }>>;
	serverTime?: string;
};

type CollectionJobsResponse = {
	ok: boolean;
	jobs: CollectionJob[];
};

type CollectionJobEvent = {
	event_id?: string | null;
	job_id?: string | null;
	status?: string | null;
	detail?: {
		collector_event?: CollectorEvent | null;
	} | null;
	created_at?: string | null;
};

type CollectorStatus = {
	running?: boolean;
	state?: string;
	agentReachable?: boolean;
	apiBaseUrl?: string;
	deviceId?: string;
	jobId?: string;
	url?: string;
	reason?: string;
	attempt?: number;
	progress?: number;
	total?: number;
	keyword?: string;
	condition?: string;
	error?: string;
	updated_at?: string;
	healthTime?: string;
	checkedAt?: string;
	agentVersion?: string;
	agentManageNo?: string;
	collectorVersion?: string;
	collectorManageNo?: string;
	reportedCollectorVersion?: string;
	reportedCollectorManageNo?: string;
	chromeUserDataDir?: string;
	chromeProfileDir?: string;
	chromeProfileLabel?: string;
	agentErrorKind?: AgentErrorKind;
	errorCount?: number;
};

type CollectorEvent = {
	job_id?: string | null;
	device_id?: string | null;
	url?: string | null;
	status?: string | null;
	note?: string | null;
	time?: string | null;
};

function collectorEventTimeMs(event?: CollectorEvent | null): number {
	const raw = String(event?.time || '').trim();
	const ms = raw ? new Date(raw).getTime() : 0;
	return Number.isFinite(ms) ? ms : 0;
}

function collectorEventFromJobEvent(event?: CollectionJobEvent | null): CollectorEvent | null {
	const collectorEvent = event?.detail?.collector_event || null;
	if (!collectorEvent || typeof collectorEvent !== 'object') return null;
	return collectorEvent;
}

type CollectorJobPublic = {
	job_id?: string | null;
	status?: string | null;
	mode?: string | null;
	target_date?: string | null;
	date_from?: string | null;
	date_to?: string | null;
	params?: {
		plan?: {
			retry?: boolean | null;
			retry_scope?: string | null;
			retry_unit_count?: number | null;
			retry_cell_count?: number | null;
		} | null;
		resume_skipped_keywords?: number | null;
		pending_plan_keywords?: number | null;
		total_plan_keywords?: number | null;
		total_targets?: number | null;
		completed_offset?: number | null;
		selected_targets?: number | null;
	} | null;
	created_by_device_id?: string | null;
	claimed_by?: string | null;
	results_count?: number | null;
	error?: string | null;
	last_event?: CollectorEvent | null;
	retry_count?: number | null;
};

type AdRankRetryPreview = {
	target_date?: string | null;
	retry_cell_count?: number | null;
	retry_unit_count?: number | null;
};

type TaskProgress = {
	collectorJobId?: string | null;
	collectorJob?: CollectorJobPublic | null;
	message?: string | null;
	createdAt?: number;
};

function readStoredTaskProgress(): Record<string, TaskProgress> {
	try {
		const raw = window.localStorage.getItem(COLLECTOR_TASK_PROGRESS_KEY);
		if (!raw) return {};
		const parsed = JSON.parse(raw);
		if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {};
		return parsed as Record<string, TaskProgress>;
	} catch {
		return {};
	}
}

function writeStoredTaskProgress(progress: Record<string, TaskProgress>): void {
	try {
		window.localStorage.setItem(COLLECTOR_TASK_PROGRESS_KEY, JSON.stringify(progress || {}));
	} catch {
		// ignore storage failures
	}
}

function getOrCreateCollectorDeviceId(): string {
	try {
		const existing = String(window.localStorage.getItem(COLLECTOR_DEVICE_ID_KEY) || '').trim();
		if (existing) return existing;
		const rand = typeof crypto !== 'undefined' && 'randomUUID' in crypto
			? crypto.randomUUID()
			: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
		const host = String(window.location.hostname || 'unknown').replace(/[^A-Za-z0-9_.:-]+/g, '-').slice(0, 48);
		const next = `settings-data-collection:${host}:${rand}`.slice(0, 120);
		window.localStorage.setItem(COLLECTOR_DEVICE_ID_KEY, next);
		return next;
	} catch {
		return `settings-data-collection:ephemeral:${Date.now().toString(36)}`;
	}
}

function getCollectorWorkerDeviceId(ownerDeviceId?: string): string {
	const scoped = String(ownerDeviceId || '').trim();
	if (scoped.startsWith('settings-data-collection:')) return scoped.slice(0, 120);
	try {
		const host = String(window.location.hostname || 'unknown').replace(/[^A-Za-z0-9_.:-]+/g, '-').slice(0, 48);
		return `settings-data-collection:${host}`.slice(0, 80);
	} catch {
		return 'settings-data-collection';
	}
}

const sourceLabel: Record<string, string> = {
	server_api: 'API',
	server_batch: '배치',
	host_cdp: 'CDP',
	manual_import: '수동 업로드',
};

const environmentLabel: Record<'local' | 'nas' | 'unknown', string> = {
	local: '로컬',
	nas: 'NAS',
	unknown: '환경 확인 불가',
};

const activeCollectionStatuses = new Set(['STARTED', 'RUNNING', 'POLLING', 'QUEUED', 'CLAIMED']);

function normalizeManageNo(value: unknown): string {
	return String(value ?? '').replace(/[^0-9A-Za-z_.:-]+/g, '').trim();
}

function errToMsg(e: any): string {
	const detail = e?.response?.data?.detail;
	if (detail && typeof detail === 'object') {
		const msg = String(detail.message || detail.error || e?.response?.data?.message || '요청 실패');
		const remaining = Number(detail.remaining_seconds || 0);
		const wait =
			remaining > 0
				? `\n남은 대기 시간: ${Math.ceil(remaining / 3600)}시간 이내 (${Math.ceil(remaining / 60)}분)`
				: '';
		const cache = detail.cache_guidance ? `\n조치: ${String(detail.cache_guidance)}` : '';
		return `${msg}${wait}${cache}`;
	}
	return String(detail ?? e?.response?.data?.message ?? e?.message ?? e ?? '요청 실패');
}

async function fetchWithTimeout(input: RequestInfo | URL, init: RequestInit = {}, timeoutMs = HOST_AGENT_FETCH_TIMEOUT_MS): Promise<Response> {
	const controller = new AbortController();
	const timer = window.setTimeout(() => controller.abort(), timeoutMs);
	try {
		return await fetch(input, { ...init, signal: init.signal ?? controller.signal });
	} finally {
		window.clearTimeout(timer);
	}
}

async function waitForHostAgentVersion(expectedVersion: string, expectedManageNo: string, timeoutMs = 25_000): Promise<boolean> {
	const started = Date.now();
	while (Date.now() - started < timeoutMs) {
		try {
			const res = await fetchWithTimeout(`${HOST_AGENT_LOCAL_ORIGIN}/health`, { cache: 'no-store' }, 2500);
			const data = await res.json().catch(() => ({} as any));
			const version = String(data?.agentVersion || data?.version || '').trim();
			const manageNo = String(data?.agentManageNo || data?.manageNo || '').trim();
			if (res.ok && version === expectedVersion && manageNo === expectedManageNo) return true;
		} catch {
			// Agent may be restarting during self-update.
		}
		await new Promise((resolve) => window.setTimeout(resolve, 1500));
	}
	return false;
}

async function canReachHostAgentLocally(timeoutMs = 2500): Promise<boolean> {
	try {
		const res = await fetchWithTimeout(`${HOST_AGENT_LOCAL_ORIGIN}/health`, { cache: 'no-store' }, timeoutMs);
		return res.ok;
	} catch {
		return false;
	}
}

function autoUpdateStorageKey(accessMode: string): string {
	return `${HOST_AGENT_AUTO_UPDATE_KEY_PREFIX}:${accessMode}:${REQUIRED_HOST_AGENT_MANAGE_NO}`;
}

function canAttemptHostAgentAutoUpdate(accessMode: string): boolean {
	try {
		const raw = window.localStorage.getItem(autoUpdateStorageKey(accessMode));
		const last = Number(raw || 0);
		if (Number.isFinite(last) && last > 0 && Date.now() - last < HOST_AGENT_AUTO_UPDATE_COOLDOWN_MS) return false;
	} catch {
		// ignore storage failures
	}
	return true;
}

function markHostAgentAutoUpdateAttempt(accessMode: string): void {
	try {
		window.localStorage.setItem(autoUpdateStorageKey(accessMode), String(Date.now()));
	} catch {
		// ignore storage failures
	}
}

function clearHostAgentAutoUpdateAttempt(accessMode: string): void {
	try {
		window.localStorage.removeItem(autoUpdateStorageKey(accessMode));
	} catch {
		// ignore storage failures
	}
}

function absoluteApiBaseUrl(apiBaseUrl: string): string {
	try {
		return new URL(String(apiBaseUrl || '').trim() || '/', window.location.origin).toString().replace(/\/$/, '');
	} catch {
		return String(apiBaseUrl || '').trim().replace(/\/$/, '');
	}
}

function isLocalHostName(hostname: string): boolean {
	const h = String(hostname || '').trim().toLowerCase();
	return h === 'localhost' || h === '127.0.0.1' || h === '::1' || h === '[::1]';
}

function detectAccessMode(apiBaseUrl: string): 'local' | 'nas' | 'unknown' {
	try {
		const pageHost = window.location.hostname;
		const apiHost = new URL(absoluteApiBaseUrl(apiBaseUrl), window.location.origin).hostname;
		if (isLocalHostName(pageHost) || isLocalHostName(apiHost)) return 'local';
		return 'nas';
	} catch {
		return 'unknown';
	}
}

function getNasApiHost(apiBaseUrl: string): string | null {
	try {
		const host = new URL(absoluteApiBaseUrl(apiBaseUrl), window.location.origin).hostname;
		if (!host || isLocalHostName(host)) return null;
		return host;
	} catch {
		return null;
	}
}

type BadgeTone = 'ok' | 'info' | 'warn' | 'danger' | 'muted';

const TONE_COLORS: Record<BadgeTone, { bg: string; fg: string; border: string; dot: string }> = {
	ok: { bg: 'rgba(34, 197, 94, 0.14)', fg: '#86efac', border: 'rgba(34, 197, 94, 0.42)', dot: '#22c55e' },
	info: { bg: 'rgba(59, 130, 246, 0.16)', fg: '#93c5fd', border: 'rgba(59, 130, 246, 0.45)', dot: '#3b82f6' },
	warn: { bg: 'rgba(245, 158, 11, 0.14)', fg: '#fcd34d', border: 'rgba(245, 158, 11, 0.45)', dot: '#f59e0b' },
	danger: { bg: 'rgba(239, 68, 68, 0.15)', fg: '#fca5a5', border: 'rgba(239, 68, 68, 0.5)', dot: '#ef4444' },
	muted: { bg: 'rgba(148, 163, 184, 0.12)', fg: '#cbd5e1', border: 'rgba(148, 163, 184, 0.32)', dot: '#64748b' },
};

const TEXT_SECONDARY = '#a3b1c6';
const SUBTLE_BORDER = '1px solid rgba(148, 163, 184, 0.22)';

function badgeStyle(tone: BadgeTone): React.CSSProperties {
	const c = TONE_COLORS[tone];
	return {
		display: 'inline-flex',
		alignItems: 'center',
		gap: 6,
		borderRadius: 999,
		padding: '3px 10px',
		fontSize: 12,
		fontWeight: 800,
		background: c.bg,
		color: c.fg,
		border: `1px solid ${c.border}`,
		whiteSpace: 'nowrap',
	};
}

function alertStyle(tone: BadgeTone): React.CSSProperties {
	const c = TONE_COLORS[tone];
	return {
		borderRadius: 10,
		padding: '9px 12px',
		fontSize: 13,
		fontWeight: 700,
		lineHeight: 1.5,
		background: c.bg,
		color: c.fg,
		border: `1px solid ${c.border}`,
		whiteSpace: 'pre-line',
	};
}

const detailsSummaryStyle: React.CSSProperties = { cursor: 'pointer', fontSize: 13, fontWeight: 800, color: TEXT_SECONDARY };

function StateBadge(props: { state: UnifiedState; reason?: string; large?: boolean }): JSX.Element {
	const tone = UNIFIED_STATE_TONE[props.state];
	const c = TONE_COLORS[tone];
	return (
		<span
			data-testid="unified-state-badge"
			data-state={props.state}
			style={{
				...badgeStyle(tone),
				...(props.large ? { fontSize: 16, padding: '6px 14px', fontWeight: 900 } : {}),
			}}
		>
			<span aria-hidden style={{ width: props.large ? 10 : 8, height: props.large ? 10 : 8, borderRadius: 999, background: c.dot }} />
			{UNIFIED_STATE_LABEL[props.state]}
			{props.reason ? <span style={{ fontWeight: 700, opacity: 0.9 }}>· {props.reason}</span> : null}
		</span>
	);
}

function IndicatorCell(props: { title: string; value: Indicator; testId?: string; children?: React.ReactNode }): JSX.Element {
	const c = TONE_COLORS[props.value.tone];
	return (
		<div
			data-testid={props.testId}
			style={{ display: 'grid', gap: 8, alignContent: 'start', padding: '10px 12px', borderRadius: 10, border: `1px solid ${c.border}`, background: 'rgba(15, 23, 42, 0.55)' }}
		>
			<span style={{ fontSize: 12, fontWeight: 800, color: TEXT_SECONDARY }}>{props.title}</span>
			<span style={{ display: 'inline-flex', alignItems: 'center', gap: 7, fontSize: 15, fontWeight: 900, color: c.fg }}>
				<span aria-hidden style={{ width: 8, height: 8, borderRadius: 999, background: c.dot }} />
				{props.value.label}
			</span>
			{props.children}
		</div>
	);
}

const cardButtonStyle = (disabled: boolean): React.CSSProperties | undefined => (disabled ? { opacity: 0.4, cursor: 'not-allowed' } : undefined);

const VERSION_ROW_TONE: Record<VersionCheck['rows'][number]['state'], BadgeTone> = { required: 'muted', matched: 'ok', mismatched: 'warn', unknown: 'muted' };

function VersionRows(props: { check: VersionCheck }): JSX.Element {
	return (
		<div style={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', gap: '3px 10px', fontSize: 12 }} data-testid="version-rows">
			{props.check.rows.map((row) => {
				const tone = VERSION_ROW_TONE[row.state];
				const color = row.state === 'required' ? '#cbd5e1' : TONE_COLORS[tone].fg;
				return (
					<React.Fragment key={row.key}>
						<span style={{ color: TEXT_SECONDARY }}>{row.label}</span>
						<span data-testid={`version-row-${row.key}`} data-state={row.state} style={{ color, fontWeight: row.state === 'mismatched' ? 900 : 700 }}>
							{row.manageNo || '확인 불가'}
							{row.note ? ` · ${row.note}` : ''}
							{row.state === 'mismatched' ? ' · 다름' : ''}
						</span>
					</React.Fragment>
				);
			})}
		</div>
	);
}

const DASHBOARD_METRICS: Array<{ bucket: Exclude<DashboardBucket, 'other'>; label: string; tone: BadgeTone }> = [
	{ bucket: 'done', label: '오늘 완료', tone: 'ok' },
	{ bucket: 'running', label: '현재 실행 중', tone: 'info' },
	{ bucket: 'attention', label: '수집 필요', tone: 'warn' },
	{ bucket: 'failed', label: '오늘 실패', tone: 'danger' },
];

const DASHBOARD_RUNTIME_ROWS: Array<{ runtime: keyof CollectionDashboard['byRuntime']; label: string }> = [
	{ runtime: 'api', label: 'API' },
	{ runtime: 'cdp', label: 'CDP' },
	{ runtime: 'batch', label: '배치' },
	{ runtime: 'manual', label: '수동 업로드' },
	{ runtime: 'other', label: '기타' },
];

const DASHBOARD_BUCKET_LABEL: Record<DashboardBucket, string> = { done: '오늘 완료', running: '현재 실행 중', attention: '수집 필요', failed: '오늘 실패', other: '기타' };

function dashboardMetricCaption(bucket: Exclude<DashboardBucket, 'other'>, dashboard: CollectionDashboard): string {
	if (bucket === 'done') return '오늘 성공 실행이 있고 추가 수집이 남지 않은 수집기';
	if (bucket === 'running') return '실제 수집 Job이 진행 중인 수집기 (Worker 대기 제외)';
	if (bucket === 'failed') return '오늘 마지막 실행이 실패한 수집기 (재수집 복구 제외)';
	const b = dashboard.attentionBreakdown;
	const parts = [
		b.pending ? `추가 수집 필요 ${b.pending}` : '',
		b.warning ? `미수집·추가 수집 필요 ${b.warning}` : '',
		b.workerWait ? `Worker 중지로 대기 ${b.workerWait}` : '',
	].filter(Boolean);
	return parts.length ? parts.join(' · ') : '수집할 대상이 남은 수집기 없음';
}

function CollectionDashboardPanel(props: {
	dashboard: CollectionDashboard;
	filter: DashboardBucket | null;
	onFilter: (bucket: DashboardBucket | null) => void;
}): JSX.Element {
	const { dashboard, filter, onFilter } = props;
	const s = dashboard.scheduled;
	const cell = (counts: DashboardCounts, key: keyof DashboardCounts, manual: boolean) => (manual && key !== 'total' ? '해당 없음' : String(counts[key]));
	const visibleChecks = dashboard.checkList.slice(0, 5);
	return (
		<div data-testid="collection-dashboard" style={{ display: 'grid', gap: 12, padding: 12, borderRadius: 10, border: SUBTLE_BORDER, background: 'rgba(15, 23, 42, 0.45)' }}>
			<div style={{ display: 'flex', alignItems: 'baseline', gap: 10, flexWrap: 'wrap' }}>
				<span style={{ fontSize: 14, fontWeight: 900, color: '#e5e7eb' }}>전체 수집 현황</span>
				<span style={{ fontSize: 12, color: TEXT_SECONDARY }}>
					기준: 오늘(KST) · 수집기 단위 · 예약 수집기 {s.total}개 (수동 업로드 {dashboard.byRuntime.manual.total}개 별도)
				</span>
			</div>
			<div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: 8 }}>
				{DASHBOARD_METRICS.map((m) => {
					const c = TONE_COLORS[m.tone];
					const selected = filter === m.bucket;
					return (
						<button
							key={m.bucket}
							type="button"
							data-testid={`dashboard-metric-${m.bucket}`}
							aria-pressed={selected}
							onClick={() => onFilter(selected ? null : m.bucket)}
							title="선택하면 아래 목록에서 해당 수집기만 보여줍니다"
							style={{
								display: 'grid',
								gap: 4,
								textAlign: 'left',
								padding: '10px 12px',
								borderRadius: 10,
								cursor: 'pointer',
								border: `1px solid ${selected ? c.dot : c.border}`,
								background: selected ? c.bg : 'rgba(15, 23, 42, 0.55)',
								color: '#e5e7eb',
							}}
						>
							<span style={{ fontSize: 12, fontWeight: 800, color: TEXT_SECONDARY }}>{m.label}</span>
							<span style={{ fontSize: 22, fontWeight: 900, color: c.fg }}>{s[m.bucket]}</span>
							<span style={{ fontSize: 11, color: TEXT_SECONDARY, lineHeight: 1.4 }}>{dashboardMetricCaption(m.bucket, dashboard)}</span>
						</button>
					);
				})}
			</div>
			<div style={{ fontSize: 12, color: TEXT_SECONDARY }}>
				기타 {s.other}: 비활성 · 직접 실행 미연결 · 수동 업로드 등
			</div>
			<table data-testid="dashboard-runtime-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12, color: '#cbd5e1' }}>
				<thead>
					<tr style={{ color: TEXT_SECONDARY, textAlign: 'right' }}>
						<th style={{ textAlign: 'left', padding: '4px 6px' }}>유형</th>
						<th style={{ padding: '4px 6px' }}>전체</th>
						<th style={{ padding: '4px 6px' }}>오늘 완료</th>
						<th style={{ padding: '4px 6px' }}>실행 중</th>
						<th style={{ padding: '4px 6px' }}>수집 필요</th>
						<th style={{ padding: '4px 6px' }}>오늘 실패</th>
					</tr>
				</thead>
				<tbody>
					{DASHBOARD_RUNTIME_ROWS.filter((r) => r.runtime !== 'other' || dashboard.byRuntime.other.total > 0).map((r) => {
						const counts = dashboard.byRuntime[r.runtime];
						const manual = r.runtime === 'manual';
						return (
							<tr key={r.runtime} data-testid={`dashboard-runtime-${r.runtime}`} style={{ borderTop: SUBTLE_BORDER, textAlign: 'right' }}>
								<td style={{ textAlign: 'left', padding: '4px 6px', fontWeight: 800 }}>{r.label}</td>
								<td style={{ padding: '4px 6px' }}>{cell(counts, 'total', manual)}</td>
								<td style={{ padding: '4px 6px' }}>{cell(counts, 'done', manual)}</td>
								<td style={{ padding: '4px 6px' }}>{cell(counts, 'running', manual)}</td>
								<td style={{ padding: '4px 6px' }}>{cell(counts, 'attention', manual)}</td>
								<td style={{ padding: '4px 6px' }}>{cell(counts, 'failed', manual)}</td>
							</tr>
						);
					})}
				</tbody>
			</table>
			{visibleChecks.length > 0 ? (
				<div style={{ display: 'grid', gap: 6 }} data-testid="dashboard-check-list">
					<span style={{ fontSize: 12, fontWeight: 800, color: TEXT_SECONDARY }}>지금 확인할 작업</span>
					{visibleChecks.map((item) => (
						<div key={item.taskId} style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 12, color: '#cbd5e1' }}>
							<StateBadge state={item.bucket} />
							<span style={{ fontWeight: 800 }}>{item.label}</span>
							<span style={{ color: TEXT_SECONDARY }}>{item.reason}</span>
						</div>
					))}
					{dashboard.checkList.length > visibleChecks.length ? (
						<span style={{ fontSize: 12, color: TEXT_SECONDARY }}>외 {dashboard.checkList.length - visibleChecks.length}건 · 위 숫자를 선택하면 해당 작업만 볼 수 있습니다</span>
					) : null}
				</div>
			) : null}
			{filter ? (
				<div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 12 }} data-testid="dashboard-filter-bar">
					<span style={{ color: '#e5e7eb', fontWeight: 800 }}>
						필터: {DASHBOARD_BUCKET_LABEL[filter]} {s[filter]}건
					</span>
					<button type="button" className="btn-ghost" onClick={() => onFilter(null)}>
						전체 보기
					</button>
				</div>
			) : null}
		</div>
	);
}

function statusTone(status?: string | null): BadgeTone {
	const s = String(status || '').toUpperCase();
	if (['SUCCESS', 'DONE'].includes(s)) return 'ok';
	if (['STARTED', 'RUNNING', 'QUEUED', 'CLAIMED', 'UPLOADING'].includes(s)) return 'info';
	if (['WAITING_USER', 'PARTIAL'].includes(s)) return 'warn';
	if (s === 'FAILED') return 'danger';
	return 'muted';
}

const JOB_STATUS_LABELS: Record<string, string> = {
	SUCCESS: '성공',
	DONE: '완료',
	PARTIAL: '일부 완료',
	FAILED: '실패',
	CANCELLED: '사용자 중단',
	SKIPPED: '건너뜀',
	STARTED: '진행 중',
	RUNNING: '진행 중',
	CLAIMED: '진행 중',
	UPLOADING: '저장 중',
	QUEUED: '대기열',
	WAITING_USER: '사용자 확인 필요',
	READY: '준비',
	INFO: '정보',
};

function jobStatusLabel(status?: string | null): string {
	const s = String(status || '').toUpperCase();
	if (!s) return '대기';
	return JOB_STATUS_LABELS[s] || s;
}

function shortDateTime(raw?: string | number | null): string {
	if (raw === null || raw === undefined || raw === '') return '';
	const d = new Date(raw);
	if (!Number.isFinite(d.getTime())) return String(raw);
	const sameDay = d.toDateString() === new Date().toDateString();
	return sameDay
		? d.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
		: d.toLocaleString('ko-KR', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
}

function isTerminalCollectorStatus(status?: string | null): boolean {
	// SKIPPED: scheduler marked stuck collector jobs so later schedules can continue.
	// Treat as terminal or the UI keeps "백그라운드 진행 중" + 중단 버튼 forever.
	return ['DONE', 'SUCCESS', 'FAILED', 'PARTIAL', 'CANCELLED', 'SKIPPED'].includes(String(status || '').toUpperCase());
}

function formatCollectorNote(note?: string | null, maxLength = 220): string {
	const normalized = String(note || '').replace(/\s+/g, ' ').trim();
	if (!normalized) return '-';
	return normalized.length > maxLength ? `${normalized.slice(0, maxLength)}...` : normalized;
}

function collectorProgressMessage(job?: CollectorJobPublic | null, event?: CollectorEvent | null, local?: CollectorStatus | null): string {
	const status = String(job?.status || event?.status || '').toUpperCase();
	const note = formatCollectorNote(event?.note || job?.error || '', 220);
	if (status === 'QUEUED') return '대기열에 등록됨. Collector PC가 작업을 가져가길 기다리는 중입니다.';
	if (status === 'CLAIMED') return 'Collector가 작업을 가져갔습니다. Chrome/CDP에서 수집을 실행 중입니다.';
	if (status === 'WAITING_USER') {
		if (/login_required/i.test(note)) return '로그인 화면을 감지했습니다. Collector가 자동 로그인 클릭을 시도하거나 사용자 조치를 기다리는 중입니다.';
		if (/login_auto_click/i.test(note)) return `로그인 자동 처리 중: ${note}`;
		return note !== '-' ? `사용자 조치 필요: ${note}` : '사용자 조치가 필요합니다.';
	}
	if (status === 'FAILED') return note !== '-' ? `실패: ${note}` : '실패했습니다. 최근 이벤트를 확인하세요.';
	if (status === 'PARTIAL') return note !== '-' ? `부분 완료: ${note}` : '일부만 완료되었습니다.';
	if (status === 'CANCELLED') return '사용자 요청으로 중단했습니다.';
	if (status === 'DONE' || status === 'SUCCESS') return '완료되었습니다.';
	if (local?.running && local?.state) return `Collector 상태: ${local.state}${local.reason ? ` · ${local.reason}` : ''}`;
	return '상태 확인 중입니다.';
}

type CollectionProgressCount = { current: number; total: number; remaining: number; label: string; remainingLabel: string };

function formatProgressCount(current: number, total: number): CollectionProgressCount | null {
	if (!Number.isFinite(current) || !Number.isFinite(total) || current < 0 || total <= 0 || current > total) return null;
	const width = Math.max(4, String(Math.trunc(total)).length);
	const fmt = (value: number) => String(Math.max(0, Math.trunc(value))).padStart(width, '0');
	const remaining = Math.max(0, total - current);
	return { current, total, remaining, label: `${fmt(current)}/${fmt(total)}`, remainingLabel: fmt(remaining) };
}

function formatProgressDisplay(progress: CollectionProgressCount, prefix = '진행'): string {
	return progress.remaining > 0 ? `${prefix} ${progress.label} · 남은 ${progress.remainingLabel}` : `${prefix} ${progress.label}`;
}

function isRetryIncompleteCollectorJob(job?: CollectorJobPublic | null, event?: CollectorEvent | null, local?: CollectorStatus | null): boolean {
	const plan = job?.params?.plan || null;
	if (plan?.retry === true || String(plan?.retry_scope || '').toLowerCase() === 'incomplete') return true;
	const raw = [event?.note, job?.last_event?.note, local?.reason, local?.condition]
		.map((value) => String(value || '').toLowerCase())
		.filter(Boolean)
		.join(' ');
	return raw.includes('(retry)') || raw.includes('retry_incomplete') || raw.includes('retry_incomplete_cells');
}

function collectorProgressCount(job?: CollectorJobPublic | null, event?: CollectorEvent | null, local?: CollectorStatus | null): CollectionProgressCount | null {
	const localCurrent = Number(local?.progress || 0);
	const localTotal = Number(local?.total || 0);
	if (Number.isFinite(localCurrent) && Number.isFinite(localTotal) && localCurrent >= 0 && localTotal > 0) {
		return formatProgressCount(localCurrent, localTotal);
	}
	const raw = [
		event?.note,
		job?.last_event?.note,
		job?.error,
	]
		.map((value) => String(value || '').trim())
		.filter(Boolean)
		.join(' ');
	const match = raw.match(/(?:^|[\s:])(\d{1,7})\s*\/\s*(\d{1,7})(?=$|[\s:),])/);
	if (!match) {
		const jobTotalTargets = Number(job?.params?.total_targets || job?.params?.selected_targets || 0);
		if (Number.isFinite(jobTotalTargets) && jobTotalTargets > 0) {
			const completedOffset = Number(job?.params?.completed_offset || 0);
			return formatProgressCount(Math.min(Math.max(0, completedOffset), jobTotalTargets), jobTotalTargets);
		}
		return null;
	}
	const current = Number(match[1] || 0);
	const total = Number(match[2] || 0);
	if (!Number.isFinite(current) || !Number.isFinite(total) || current < 0 || total <= 0 || current > total) return null;
	return formatProgressCount(current, total);
}

function collectionProgressFromJob(job?: CollectionJob | null): CollectionProgressCount | null {
	const detail = job?.detail || {};
	if (job?.task_id === 'review_reply_daily_draft') {
		const daily = readReviewReplyDailyProgress(detail);
		if (daily) return formatProgressCount(daily.current, daily.total);
	}
	const persisted = detail?.db_persistence || {};
	const reason = String(detail?.reason || job?.error || '').trim();
	const status = String(job?.status || '').toUpperCase();
	const completionVerified = persisted?.completion_verified === true;
	const isComplete = (status === 'SUCCESS' || status === 'DONE') && completionVerified;

	const replyBackfillTotal = Number(
		detail?.collector_job?.params?.total_targets ??
		detail?.total_targets ??
		detail?.pending_targets ??
		detail?.collector_job?.params?.selected_targets ??
		0,
	);
	if (Number.isFinite(replyBackfillTotal) && replyBackfillTotal > 0) {
		const replyBackfillOffset = Number(detail?.completed_offset ?? detail?.collector_job?.params?.completed_offset ?? 0);
		const replyBackfillCurrent = replyBackfillOffset + Number(detail?.partial_saved ?? detail?.saved ?? 0);
		return formatProgressCount(Math.min(Math.max(0, replyBackfillCurrent), replyBackfillTotal), replyBackfillTotal);
	}

	const adTotal = Number(persisted.ad_rank_expected_cells || 0);
	if (Number.isFinite(adTotal) && adTotal > 0) {
		const searchUnitTotal = Number(persisted.ad_rank_expected_search_units || 0);
		if (Number.isFinite(searchUnitTotal) && searchUnitTotal > 0) {
			const okSearchUnits = Number(persisted.ad_rank_ok_search_units || 0);
			return formatProgressCount(isComplete ? searchUnitTotal : Math.max(0, okSearchUnits), searchUnitTotal);
		}
		const products = Array.isArray(detail?.collector_job?.params?.plan?.products) ? detail.collector_job.params.plan.products.length : 0;
		const okCells = Number(persisted.ad_rank_ok_cells ?? 0);
		const savedCells = Number(persisted.ad_rank_saved_cells ?? 0);
		const failedCells = Number(persisted.ad_rank_failed_cells ?? 0);
		if (Number.isFinite(products) && products > 0) {
			const totalUnits = Math.ceil(adTotal / products);
			const okUnits = Math.floor(Math.max(0, Number.isFinite(okCells) && okCells > 0 ? okCells : savedCells - failedCells) / products);
			return formatProgressCount(isComplete ? totalUnits : okUnits, totalUnits);
		}
		const current = isComplete ? adTotal : Number.isFinite(okCells) && okCells > 0 ? okCells : Math.max(0, savedCells - failedCells);
		return formatProgressCount(current, adTotal);
	}

	const rankTotal = Number(persisted.expected_keyword_count || 0);
	if (Number.isFinite(rankTotal) && rankTotal > 0) {
		const missing = Number(persisted.missing_keyword_count || 0);
		return formatProgressCount(isComplete ? rankTotal : Math.max(0, rankTotal - missing), rankTotal);
	}

	const requiredDates = Number(persisted.required_date_count || 0);
	if (Number.isFinite(requiredDates) && requiredDates > 0) {
		const missingDates = Number(persisted.missing_date_count || 0);
		return formatProgressCount(isComplete ? requiredDates : Math.max(0, requiredDates - missingDates), requiredDates);
	}

	const reasonMatch = reason.match(/(?:^|[=\s:])(\d{1,7})\s*\/\s*(\d{1,7})(?=$|[\s:),])/);
	if (reasonMatch) {
		return formatProgressCount(Number(reasonMatch[1] || 0), Number(reasonMatch[2] || 0));
	}

	const collectorJob = (detail?.collector_job || null) as CollectorJobPublic | null;
	return collectorProgressCount(collectorJob, collectorJob?.last_event || null, null);
}

function formatCollectionProgressText(job?: CollectionJob | null): string {
	if (job?.task_id === 'review_reply_backfill') {
		const detail = job.detail || {};
		const total = Number(detail?.collector_job?.params?.total_targets ?? detail?.total_targets ?? detail?.pending_targets ?? 0);
		if (Number.isFinite(total) && total > 0) {
			const offset = Number(detail?.completed_offset ?? detail?.collector_job?.params?.completed_offset ?? 0) || 0;
			const saved = Math.min(Math.max(0, offset + Number(detail?.partial_saved ?? detail?.saved ?? 0)), total);
			const processed = Math.min(Math.max(saved, offset + Number(detail?.partial_processed_targets ?? 0)), total);
			const progress = formatProgressCount(processed, total);
			const savedFmt = String(Math.trunc(saved)).padStart(Math.max(4, String(Math.trunc(total)).length), '0');
			const remainingFmt = String(Math.max(0, Math.trunc(total - saved))).padStart(Math.max(4, String(Math.trunc(total)).length), '0');
			return progress
				? `수집 진행개수 ${progress.label}, 저장개수 ${savedFmt}, 남은 ${remainingFmt}`
				: `수집현황 확인중/전체미확인`;
		}
	}
	const progress = collectionProgressFromJob(job);
	if (!progress) return '수집현황 확인중/전체미확인';
	return formatProgressDisplay(progress, '수집현황');
}

function collectionProgressFromTaskSavedRows(task?: CollectionTask | null): CollectionProgressCount | null {
	if (task?.task_id !== 'rank_openapi') return null;
	const pending = task.pending_collection || null;
	if (!pending) return null;
	const total = Number(pending.expected_search_keyword_count || pending.expected_keyword_count || 0);
	const saved = Number(pending.collected_search_keyword_count || pending.collected_keyword_count || 0);
	return formatProgressCount(saved, total);
}

function collectorStatusForJob(local: CollectorStatus | null | undefined, jobId?: string | null): CollectorStatus | null {
	const localJobId = String(local?.jobId || '').trim();
	const targetJobId = String(jobId || '').trim();
	if (!local || !localJobId || !targetJobId || localJobId !== targetJobId) return null;
	return local;
}

function formatCollectorDateRange(job?: CollectorJobPublic | null): string | null {
	const from = String(job?.date_from || job?.target_date || '').trim();
	const to = String(job?.date_to || job?.target_date || '').trim();
	if (!from && !to) return null;
	if (from && to && from !== to) return `${from} ~ ${to}`;
	return from || to;
}

function formatSavedByDate(job?: CollectionJob | null): string | null {
	const saved = job?.detail?.saved_by_date;
	if (!saved || typeof saved !== 'object') return null;
	const entries = Object.entries(saved as Record<string, unknown>)
		.filter(([d]) => d)
		.sort(([a], [b]) => a.localeCompare(b));
	if (entries.length === 0) return null;
	if (entries.length <= 5) {
		return entries.map(([d, n]) => `${d}(${Number(n || 0).toLocaleString()}건)`).join(', ');
	}
	const first = entries[0]?.[0] || '';
	const last = entries[entries.length - 1]?.[0] || '';
	const total = entries.reduce((acc, [, n]) => acc + Number(n || 0), 0);
	return `${first} ~ ${last} · ${entries.length}일 · ${total.toLocaleString()}건`;
}

const PURCHASE_QUERY_BASIS_TABLES: Array<[string, string]> = [
	['naver_smartstore_search_query_daily', '검색어/경로'],
	['naver_smartstore_search_query_product_daily', '검색어/채널상품'],
];

const COLLECTION_TABLE_LABELS: Record<string, string> = {
	...Object.fromEntries(PURCHASE_QUERY_BASIS_TABLES),
	naver_smartstore_purchase_keyword_daily: '상품별 구매 키워드(이전 수집)',
};

function collectionTableLabel(table: string): string {
	return COLLECTION_TABLE_LABELS[table] || table;
}

function formatPurchaseQueryBasisPending(task?: CollectionTask | null): string | null {
	if (task?.task_id !== 'purchase_keywords') return null;
	const byTable = task.pending_collection?.missing_dates_by_table;
	if (!task.pending_collection?.has_pending || !byTable || typeof byTable !== 'object') return null;
	const parts = PURCHASE_QUERY_BASIS_TABLES.map(([table, label]) => {
		const n = Array.isArray(byTable[table]) ? (byTable[table] as string[]).length : 0;
		return `${label} ${n > 0 ? `${n.toLocaleString()}일` : '완료'}`;
	});
	return parts.join(' · ');
}

function formatPurchaseQueryBasisRows(task?: CollectionTask | null, job?: CollectionJob | null): string | null {
	if (task?.task_id !== 'purchase_keywords') return null;
	const rows = job?.detail?.db_persistence?.rows_by_table;
	if (!rows || typeof rows !== 'object') return null;
	return PURCHASE_QUERY_BASIS_TABLES.map(([table, label]) => {
		const value = (rows as Record<string, unknown>)[table];
		if (value === undefined || value === null) return `${label} 확인 전`;
		const n = Number(value || 0);
		return `${label} ${n > 0 ? `${n.toLocaleString()}건` : '미저장'}`;
	}).join(' · ');
}

type PurchaseQueryBasisView = {
	table: string;
	label: string;
	tone: BadgeTone;
	state: string;
	stored: string;
	needed: string;
	neededDays: number | null;
	beforeWindow: string | null;
	lastAuto: string;
	upload: string | null;
};

function formatYmdRange(min?: string | null, max?: string | null): string {
	if (!min && !max) return '-';
	if (min === max) return String(min || max);
	return `${min || '-'} ~ ${max || '-'}`;
}

function purchaseQueryBasisViews(task?: CollectionTask | null): PurchaseQueryBasisView[] {
	if (task?.task_id !== 'purchase_keywords') return [];
	const stats = new Map((task.purchase_query_basis || []).map((s) => [s.table, s]));
	const pending = task.pending_collection;
	const byTable = pending?.has_pending && pending.missing_dates_by_table && typeof pending.missing_dates_by_table === 'object' ? pending.missing_dates_by_table : {};
	return PURCHASE_QUERY_BASIS_TABLES.map(([table, label]) => {
		const s = stats.get(table);
		const missingDates = Array.isArray(byTable[table]) ? ([...(byTable[table] as string[])].sort()) : [];
		const autoRows = Number(s?.auto?.rows || 0);
		const uploadRows = Number(s?.upload?.rows || 0);
		const storedRows = Number(s?.rows || 0);
		const run = s?.last_run || null;
		const failedDays = Number(run?.failed_days || 0);
		const stored = s ? (storedRows > 0 ? `${formatYmdRange(s.min_date, s.max_date)} · ${storedRows.toLocaleString()}건` : '자료 없음') : '확인 전';
		const needed = missingDates.length
			? `${missingDates.length.toLocaleString()}일 (${formatYmdRange(missingDates[0], missingDates[missingDates.length - 1])})`
			: pending ? '0일' : '확인 전';
		const neededDays = missingDates.length ? missingDates.length : pending ? 0 : null;
		const before = s?.before_window;
		const beforeMissing = Number(before?.missing_days || 0);
		const beforeWindow =
			beforeMissing > 0
				? `${beforeMissing.toLocaleString()}일 (${formatYmdRange(before?.date_from, before?.date_to)}, 자동 수집 범위 외)`
				: null;
		let lastAuto: string;
		if (run) {
			const parts = [
				`${String(run.finished_at || '').slice(0, 10) || '-'} 실행`,
				`성공 ${Number(run.succeeded_days || 0).toLocaleString()}일`,
				`실패 ${failedDays.toLocaleString()}일`,
				`${Number(run.saved_rows || 0).toLocaleString()}건 저장`,
			];
			lastAuto = parts.join(' · ');
		} else if (autoRows > 0) {
			lastAuto = `최근 기준일 ${s?.auto?.max_date || '-'} · 누적 ${autoRows.toLocaleString()}건`;
		} else {
			lastAuto = '기록 없음 (신규 자동 수집 확인 전)';
		}
		const upload = uploadRows > 0 ? `${uploadRows.toLocaleString()}건 · ${formatYmdRange(s?.upload?.min_date, s?.upload?.max_date)}` : null;
		let tone: BadgeTone = 'ok';
		let state = '자동 수집 정상';
		if (!s || s.error) {
			tone = s?.error ? 'danger' : 'muted';
			state = s?.error ? '확인 오류' : '확인 전';
		} else if (missingDates.length && failedDays > 0) {
			tone = 'danger';
			state = `${missingDates.length.toLocaleString()}일 미수집 · 최근 실패 ${failedDays.toLocaleString()}일`;
		} else if (missingDates.length) {
			tone = 'warn';
			state = `${missingDates.length.toLocaleString()}일 미수집`;
		} else if (!pending) {
			tone = 'muted';
			state = '미수집 확인 중';
		} else if (autoRows <= 0) {
			// 엑셀로 채운 자료는 확보 완료로만 보여 주고, 자동 수집 성공으로 표시하지 않는다.
			state = '자료 확보 완료';
		}
		return { table, label, tone, state, stored, needed, neededDays, beforeWindow, lastAuto, upload };
	});
}

function formatPurchaseQueryNextTarget(views: PurchaseQueryBasisView[]): string | null {
	if (!views.length || views.some((v) => v.neededDays === null)) return null;
	const targets = views.filter((v) => (v.neededDays || 0) > 0).map((v) => `${v.label} ${Number(v.neededDays).toLocaleString()}일`);
	return targets.length ? targets.join(' · ') : '없음 (두 기준 모두 확보)';
}

function formatPendingCollection(task?: CollectionTask | null): string | null {
	const pending = task?.pending_collection;
	const collectionStatus = String(pending?.collection_status || '').trim().toLowerCase();
	if (collectionStatus === 'error') {
		const errors = pending?.collection_errors && typeof pending.collection_errors === 'object' ? pending.collection_errors : {};
		const parts = Object.entries(errors)
			.map(([table, message]) => `${table}: ${String(message || '').trim() || '계산 오류'}`)
			.filter(Boolean);
		return parts.length ? `수집현황 계산 오류 · ${parts.join(' · ')}` : '수집현황 계산 오류';
	}
	if (task?.task_id === 'qna_collect') return null;
	if (task?.task_id === 'rank_openapi' && pending?.has_pending) {
		const total = Number(pending.expected_search_keyword_count || pending.expected_keyword_count || 0);
		const collected = Number(pending.collected_search_keyword_count || pending.collected_keyword_count || 0);
		const missing = Number.isFinite(total) && Number.isFinite(collected) ? Math.max(0, total - collected) : 0;
		if (missing > 0 && total > 0) {
			const progress = formatProgressCount(collected, total);
			return progress ? `남은 키워드 ${missing.toLocaleString()}개 · ${formatProgressDisplay(progress, '수집현황')}` : `남은 키워드 ${missing.toLocaleString()}개`;
		}
		if (pending.rank_exposure_anomaly) {
			const exposed = Number(pending.exposed_keyword_count || 0);
			const baseline = Number(pending.baseline_exposed_count || 0);
			return `수집 이상 · 노출 ${exposed.toLocaleString()}건(평소 ${baseline.toLocaleString()}건) · 이어서 시작으로 노출 0건 키워드를 다시 수집합니다`;
		}
	}
	const count = Number(pending?.missing_date_count || 0);
	if (!pending?.has_pending || count <= 0) return null;
	const unitSummary = pending.missing_unit_summary && typeof pending.missing_unit_summary === 'object' ? pending.missing_unit_summary : null;
	if (task?.task_id === 'gfa_performance_daily' && unitSummary) {
		const unitLabels: Record<string, string> = {
			CAMPAIGN: '캠페인',
			ASSET_GROUP: '그룹',
			CREATIVE: '소재',
		};
		const parts = ['CAMPAIGN', 'ASSET_GROUP', 'CREATIVE']
			.map((unit) => {
				const n = Number(unitSummary[unit]?.missing_date_count || 0);
				return n > 0 ? `${unitLabels[unit] || unit} ${n.toLocaleString()}일` : null;
			})
			.filter(Boolean);
		const lookback = Number(pending.lookback_days || 0);
		if (parts.length > 0) {
			return `${lookback > 0 ? `최근 ${lookback.toLocaleString()}일 기준 · ` : ''}${parts.join(' · ')}`;
		}
	}
	const segments = Array.isArray(pending.missing_segments) ? pending.missing_segments : [];
	if (segments.length === 0) {
		const from = String(pending.date_from || '').trim();
		const to = String(pending.date_to || '').trim();
		const range = from && to ? `${from} ~ ${to}` : from || to;
		return range ? `${range} · ${count.toLocaleString()}일` : `${count.toLocaleString()}일`;
	}
	if (segments.length <= 3) {
		return segments
			.map((seg) => {
				const from = String(seg?.[0] || '').trim();
				const to = String(seg?.[1] || '').trim();
				return from && to && from !== to ? `${from}~${to}` : from || to;
			})
			.filter(Boolean)
			.join(', ') + ` · ${count.toLocaleString()}일`;
	}
	const first = segments[0];
	const last = segments[segments.length - 1];
	const firstText = String(first?.[0] || '').trim();
	const lastText = String(last?.[1] || last?.[0] || '').trim();
	return `${firstText}~${lastText} · ${count.toLocaleString()}일 · ${segments.length.toLocaleString()}구간`;
}

function formatConfirmedEmptyCollection(task?: CollectionTask | null): string | null {
	const pending = task?.pending_collection;
	const count = Number(pending?.confirmed_empty_date_count || 0);
	if (count <= 0) return null;
	const segments = Array.isArray(pending?.confirmed_empty_segments) ? pending.confirmed_empty_segments : [];
	const noDataCount = Array.isArray(pending?.no_data_dates) ? pending.no_data_dates.length : 0;
	const excludedOnlyCount = Array.isArray(pending?.excluded_only_dates) ? pending.excluded_only_dates.length : 0;
	const reasonParts: string[] = [];
	if (noDataCount > 0) reasonParts.push(`원본 주문 없음 ${noDataCount.toLocaleString()}일`);
	if (excludedOnlyCount > 0) reasonParts.push(`제외 쇼핑몰만 있음 ${excludedOnlyCount.toLocaleString()}일`);
	const suffix = reasonParts.length ? ` (${reasonParts.join(' · ')})` : '';
	if (segments.length === 0) return `조회 완료 · 저장 대상 없음 ${count.toLocaleString()}일${suffix}`;
	if (segments.length <= 3) {
		const text =
			segments
				.map((seg) => {
					const from = String(seg?.[0] || '').trim();
					const to = String(seg?.[1] || '').trim();
					return from && to && from !== to ? `${from}~${to}` : from || to;
				})
				.filter(Boolean)
				.join(', ') || `${count.toLocaleString()}일`;
		return `조회 완료 · 저장 대상 없음 ${text} · ${count.toLocaleString()}일${suffix}`;
	}
	const first = segments[0];
	const last = segments[segments.length - 1];
	const firstText = String(first?.[0] || '').trim();
	const lastText = String(last?.[1] || last?.[0] || '').trim();
	return `조회 완료 · 저장 대상 없음 ${firstText}~${lastText} · ${count.toLocaleString()}일 · ${segments.length.toLocaleString()}구간${suffix}`;
}

function formatNonOperatingCollectionNote(task?: CollectionTask | null): string | null {
	const pending = task?.pending_collection;
	if (task?.task_id !== 'gfa_performance_daily') return null;
	const summary = pending?.non_operating_unit_summary;
	const units = summary?.units && typeof summary.units === 'object' ? summary.units : null;
	if (!units) return null;
	const unitLabels: Record<string, string> = {
		CAMPAIGN: '캠페인',
		ASSET_GROUP: '그룹',
		CREATIVE: '소재',
	};
	const parts = ['CAMPAIGN', 'ASSET_GROUP', 'CREATIVE']
		.map((unit) => {
			const item = units[unit];
			const count = Number(item?.non_operating_date_count || 0);
			if (count <= 0) return null;
			const segs = Array.isArray(item?.non_operating_segments) ? item?.non_operating_segments : [];
			const first = segs[0];
			const last = segs[segs.length - 1];
			const from = String(first?.[0] || summary?.reference_from || '').trim();
			const to = String(last?.[1] || last?.[0] || '').trim();
			const range = from && to ? ` (${from}~${to})` : '';
			return `${unitLabels[unit] || unit} ${count.toLocaleString()}일${range}`;
		})
		.filter(Boolean);
	return parts.length > 0 ? parts.join(' · ') : null;
}

function formatJobDateRange(job?: CollectionJob | null): string | null {
	const from = String(job?.date_from || job?.target_date || '').trim();
	const to = String(job?.date_to || job?.target_date || '').trim();
	if (!from && !to) return null;
	if (from && to && from !== to) return `${from} ~ ${to}`;
	return from || to;
}

function localYmd(date = new Date()): string {
	const y = date.getFullYear();
	const m = String(date.getMonth() + 1).padStart(2, '0');
	const d = String(date.getDate()).padStart(2, '0');
	return `${y}-${m}-${d}`;
}

function isBeforeTodayYmd(value?: string | null): boolean {
	const raw = String(value || '').trim();
	return /^\d{4}-\d{2}-\d{2}$/.test(raw) && raw < localYmd();
}

function sumPersistedRows(detail: any): number {
	const rows = detail?.db_persistence?.rows_by_table;
	if (!rows || typeof rows !== 'object') return Number(detail?.db_persistence?.rows_total || 0);
	return Object.values(rows as Record<string, unknown>).reduce<number>((acc, value) => acc + Number(value || 0), 0);
}

function persistenceMissingSummary(detail: any): string {
	const persisted = detail?.db_persistence || {};
	const pendingReplyTargets = Number(persisted.pending_targets_remaining || 0);
	const missingRankKeywords = Number(persisted.missing_keyword_count || 0);
	const incompleteRankProducts = Number(persisted.incomplete_product_count || 0);
	const missingTables = Array.isArray(persisted.missing_tables)
		? persisted.missing_tables
		: Array.isArray(persisted.empty_tables)
			? persisted.empty_tables
			: [];
	const missingDatesByTable =
		persisted.missing_dates_by_table && typeof persisted.missing_dates_by_table === 'object'
			? persisted.missing_dates_by_table
			: persisted.empty_dates_by_table && typeof persisted.empty_dates_by_table === 'object'
				? persisted.empty_dates_by_table
				: {};
	const missingDateCount = Number(persisted.missing_date_count || 0) ||
		Object.values(missingDatesByTable as Record<string, unknown>).reduce<number>((acc, value) => acc + (Array.isArray(value) ? value.length : 0), 0);
	const parts: string[] = [];
	if (pendingReplyTargets > 0) {
		parts.push(`답글 보강 필요 ${pendingReplyTargets.toLocaleString()}건`);
		return parts.join(' · ');
	}
	if (missingRankKeywords > 0 || incompleteRankProducts > 0) {
		if (incompleteRankProducts > 0) parts.push(`미완료 상품 ${incompleteRankProducts.toLocaleString()}개`);
		if (missingRankKeywords > 0) parts.push(`미수집 키워드 ${missingRankKeywords.toLocaleString()}개`);
		return parts.join(' · ');
	}
	if (missingDateCount > 0) parts.push(`누락 일자 ${missingDateCount.toLocaleString()}건`);
	if (missingTables.length > 0) parts.push(`누락 테이블 ${missingTables.map((t: string) => collectionTableLabel(String(t))).join(', ')}`);
	return parts.join(' · ');
}

function pendingReplyTargetCount(detail: any): number {
	return Number(detail?.db_persistence?.pending_targets_remaining || 0);
}

function humanizePartialCollectionReason(job: CollectionJob, reason: string): string {
	const taskId = String(job.task_id || '').trim();
	const detail = job.detail || {};
	const persisted = detail?.db_persistence || {};
	if (taskId === 'ad_rank_diagnosis_cdp' && /ad_rank_(cells|search_units)_incomplete/i.test(reason)) {
		const products = Array.isArray(detail?.collector_job?.params?.plan?.products) ? detail.collector_job.params.plan.products.length : 0;
		const failedRows = Number(persisted.ad_rank_failed_cells || 0);
		const missingRows = Number(persisted.ad_rank_missing_cells || 0);
		const failedUnits0 = Number(persisted.ad_rank_failed_search_units || 0);
		const missingUnits0 = Number(persisted.ad_rank_missing_search_units || 0);
		const failedUnits = failedUnits0 > 0 ? failedUnits0 : products > 0 ? Math.ceil(failedRows / products) : 0;
		const missingUnits = missingUnits0 > 0 ? missingUnits0 : products > 0 ? Math.ceil(missingRows / products) : 0;
		const parts: string[] = [];
		if (failedUnits > 0) parts.push(`실패 검색 ${failedUnits.toLocaleString()}회`);
		if (missingUnits > 0) parts.push(`미수집 검색 ${missingUnits.toLocaleString()}회`);
		const suffix = failedRows > 0 ? ` 실패 row ${failedRows.toLocaleString()}건 제외.` : '';
		return `광고 순위 검색 미완료${parts.length ? `: ${parts.join(' · ')}` : ''}.${suffix}`;
	}
	return `필요한 일자까지 완료되지 않았습니다: ${reason}`;
}

function formatInlineCollectionError(job?: CollectionJob | null): string | null {
	const raw = String(job?.error || '').trim();
	if (!raw) return null;
	if (String(job?.task_id || '') === 'ad_rank_diagnosis_cdp' && /ad_rank_(cells|search_units)_incomplete/i.test(raw)) {
		return null;
	}
	return raw;
}

function isAlreadyStoredSkip(reason: string, detail: any): boolean {
	const status = String(detail?.status || '').toUpperCase();
	const normalizedReason = String(reason || detail?.reason || '').trim();
	if (status !== 'SKIPPED' && detail?.skipped !== true) return false;
	if (normalizedReason.startsWith('no_missing_')) return true;
	if (normalizedReason === 'no_missing_ads_dates') return true;
	return false;
}

function jobTimeMs(job?: CollectionJob | null): number {
	const raw = job?.finished_at || job?.started_at || '';
	const n = raw ? new Date(raw).getTime() : 0;
	return Number.isFinite(n) ? n : 0;
}

function sameJobRange(a?: CollectionJob | null, b?: CollectionJob | null): boolean {
	if (!a || !b) return false;
	const aFrom = String(a.date_from || a.target_date || '').trim();
	const aTo = String(a.date_to || a.target_date || '').trim();
	const bFrom = String(b.date_from || b.target_date || '').trim();
	const bTo = String(b.date_to || b.target_date || '').trim();
	return a.task_id === b.task_id && aFrom === bFrom && aTo === bTo;
}

function ymdTime(value?: string | null): number | null {
	const raw = String(value || '').trim();
	if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return null;
	const n = new Date(`${raw}T00:00:00Z`).getTime();
	return Number.isFinite(n) ? n : null;
}

function jobRangeBounds(job?: CollectionJob | null): { from: number; to: number } | null {
	if (!job) return null;
	const from = ymdTime(job.date_from || job.target_date);
	const to = ymdTime(job.date_to || job.target_date);
	if (from == null || to == null) return null;
	return { from: Math.min(from, to), to: Math.max(from, to) };
}

function successCoversJobRange(job?: CollectionJob | null, success?: CollectionJob | null): boolean {
	if (!job || !success || job.task_id !== success.task_id) return false;
	const failedRange = jobRangeBounds(job);
	const successRange = jobRangeBounds(success);
	if (!failedRange || !successRange) return false;
	return successRange.from <= failedRange.from && successRange.to >= failedRange.to;
}

function persistenceRangeMismatch(job?: CollectionJob | null): boolean {
	const detail = job?.detail || {};
	const dbPersistence = detail?.db_persistence || {};
	const collectorJob = detail?.collector_job || {};
	const expectedFrom = String(collectorJob.date_from || job?.date_from || job?.target_date || '').trim();
	const expectedTo = String(collectorJob.date_to || job?.date_to || job?.target_date || '').trim();
	const actualFrom = String(dbPersistence.date_from || '').trim();
	const actualTo = String(dbPersistence.date_to || '').trim();
	if (!/^\d{4}-\d{2}-\d{2}$/.test(expectedFrom) || !/^\d{4}-\d{2}-\d{2}$/.test(expectedTo)) return false;
	if (!/^\d{4}-\d{2}-\d{2}$/.test(actualFrom) || !/^\d{4}-\d{2}-\d{2}$/.test(actualTo)) return false;
	return actualFrom > expectedFrom || actualTo < expectedTo;
}

function isRecoveredBySuccess(job?: CollectionJob | null, success?: CollectionJob | null): boolean {
	if (!job || !success) return false;
	const status = String(job.status || '').toUpperCase();
	if (!['FAILED', 'PARTIAL'].includes(status)) return false;
	if (!sameJobRange(job, success) && !successCoversJobRange(job, success)) return false;
	return jobTimeMs(success) > jobTimeMs(job);
}

function humanizeCollectionFailure(job?: CollectionJob | null, reasonText?: string | null): string {
	const reason = String(reasonText || job?.error || '').trim();
	const taskId = String(job?.task_id || '').trim();
	const detail = job?.detail || {};
	const collectorJob = detail?.collector_job || {};
	const collectorError = String(collectorJob?.error || '').trim();
	const lastEvent = collectorJob?.last_event || {};
	const note = String(lastEvent?.note || '').trim();
	const raw = [reason, collectorError, note].filter(Boolean).join(' · ');
	if (reason === 'no_db_rows_saved') {
		if (String(detail?.error || '').trim() === 'api_restart') {
			return 'API 재시작/재빌드 중 실행 중이던 Collector 작업이 중단되어 저장 검증 행이 0건으로 남았습니다. 현재 Collector가 POLLING이면 같은 작업을 다시 실행하면 됩니다.';
		}
		if (taskId === 'purchase_keywords') {
			return 'Collector가 구매 키워드 화면 작업을 실행했지만 DB 저장 행이 0건입니다. 보통 스마트스토어 화면에서 엑셀 다운로드/업로드가 실패했거나, 다운로드 파일이 비어 있을 때 발생합니다.';
		}
		if (taskId === 'store_visit_path') {
			return 'Collector가 방문 리포트 화면 작업을 실행했지만 DB 저장 행이 0건입니다. 스마트스토어에서 엑셀 만들기 후 엑셀 다운로드가 끝났는지, 업로드 파일이 비어 있지 않은지 확인해 주세요.';
		}
		if (taskId === 'reviews_collect') {
			return 'Collector가 리뷰 엑셀 수집을 실행했지만 DB 저장 행이 0건입니다. 리뷰 파일 다운로드/업로드 실패 또는 해당 기간 파일이 비어 있는지 확인이 필요합니다.';
		}
		return '수집은 실행됐지만 저장된 DB 행이 0건입니다. Collector 결과 파일 생성/업로드 여부를 확인해 주세요.';
	}
	if (/failed=1/i.test(raw)) {
		if (taskId === 'purchase_keywords') {
			return 'Collector 작업 1건이 실패했습니다. 스마트스토어 구매 키워드 화면 로그인 상태, 다운로드 권한, 파일 다운로드 완료 여부를 확인해 주세요.';
		}
		if (taskId === 'store_visit_path') {
			return 'Collector 작업 1건이 실패했습니다. 스마트스토어 방문 리포트 로그인 상태와 엑셀 만들기/엑셀 다운로드 완료 여부를 확인해 주세요.';
		}
		if (taskId === 'reviews_collect' || taskId === 'review_reply_backfill') {
			return 'Collector 작업 1건이 실패했습니다. 스마트스토어 리뷰 관리 화면 로그인/접근 상태와 다운로드 또는 답글 본문 조회 결과를 확인해 주세요.';
		}
		return 'Collector 작업 1건이 실패했습니다. 최근 Collector 이벤트의 note를 확인해 주세요.';
	}
	return reason || raw || '오류 상세를 확인해 주세요.';
}

type CollectorBridgeCommand = {
	command: 'status' | 'start' | 'stop' | 'selfUpdate';
	apiBaseUrl?: string;
	bearerToken?: string;
	collectorToken?: string;
	deviceId?: string;
	chromeUserDataDir?: string;
	chromeProfileDir?: string;
	chromeProfileLabel?: string;
	installerUrl?: string;
	expectedVersion?: string;
	expectedManageNo?: string;
};

function formatCollectionResult(job?: CollectionJob | null, latestSuccess?: CollectionJob | null): { tone: BadgeTone; title: string; detail: string } {
	if (!job) {
		return { tone: 'muted', title: '오늘 실행 기록 없음', detail: '지금 실행을 누르면 수집 상태가 여기에 표시됩니다.' };
	}
	if (isRecoveredBySuccess(job, latestSuccess)) {
		const range = formatJobDateRange(latestSuccess || job);
		const saved = Number(latestSuccess?.rows_written ?? latestSuccess?.detail?.rows_written ?? latestSuccess?.detail?.saved ?? 0) || sumPersistedRows(latestSuccess?.detail);
		return {
			tone: 'ok',
			title: '이후 재수집 성공',
			detail: `${range ? `${range} · ` : ''}이전 ${String(job.status || '').toUpperCase()} 이력은 이후 성공 작업으로 복구됐습니다${saved > 0 ? ` (${saved.toLocaleString()}건 저장/검증)` : ''}.`,
		};
	}
	const status = String(job.status || '').toUpperCase();
	const taskId = String(job.task_id || '').trim();
	const detail = job.detail || {};
	const reason = String(detail.reason || job.error || '').trim();
	const range = formatJobDateRange(job);
	const persisted = sumPersistedRows(detail);
	const rowsWritten = Number(job.rows_written ?? detail.rows_written ?? detail.saved ?? detail.total_rows ?? 0);
	const savedCount = rowsWritten > 0 ? rowsWritten : persisted;
	const hasPersistence = Boolean(detail.db_persistence);
	const completionVerified = detail.db_persistence?.completion_verified === true;
	const missingSummary = persistenceMissingSummary(detail);
	const pendingReplies = pendingReplyTargetCount(detail);
	const progressText = formatCollectionProgressText(job);
	const isStaleAdRankResult = taskId === 'ad_rank_diagnosis_cdp' && isBeforeTodayYmd(job.target_date || job.date_to || job.date_from);
	const isSearchwordPersistenceMismatch = taskId === 'ads_searchword_daily' && persistenceRangeMismatch(job);

	if (taskId === 'review_reply_daily_draft' && ['SUCCESS', 'PARTIAL', 'FAILED'].includes(status)) {
		const summary = formatReviewReplyDailySummary(detail);
		if (summary) {
			return {
				tone: status === 'SUCCESS' ? 'ok' : status === 'PARTIAL' ? 'warn' : 'danger',
				title: status === 'SUCCESS' ? '자동 초안 완료' : status === 'PARTIAL' ? '자동 초안 일부 완료' : '자동 초안 실패',
				detail: `${range ? `${range} · ` : ''}${summary}`,
			};
		}
	}
	if (
		status === 'SKIPPED' ||
		detail.skipped === true ||
		String(detail.status || '').toUpperCase() === 'SKIPPED' ||
		reason === 'no_missing_ads_dates'
	) {
		if (/collector_job_stuck/i.test(reason) || detail.scheduler_skip === true) {
			return {
				tone: 'warn',
				title: '수집 중단(시간초과)',
				detail: `${range ? `${range} · ` : ''}${progressText}. 15분 이상 응답이 없어 스케줄러가 작업을 건너뛰었습니다. 이어받기로 남은 조건만 다시 수집하세요.`,
			};
		}
		if (String(job.error || '') === 'source_date_not_open') {
			return {
				tone: 'warn',
				title: '데이터 제공 대기',
				detail: `${range ? `${range} · ` : ''}네이버에서 해당 날짜를 아직 선택할 수 없습니다. 예정된 시간에 자동으로 다시 수집합니다.`,
			};
		}
		if (taskId === 'sales_togle_product_stats' && String(job.error || '') === 'source_no_data') {
			return {
				tone: 'warn',
				title: '데이터 없음 · 재확인 대기',
				detail: `${range ? `${range} · ` : ''}0건 · 현재 조회된 출고내역이 없습니다. 출고 처리 지연에 대비해 마감 전까지 다시 확인하고, 마지막 확인도 0건이면 데이터 없음으로 확정합니다.`,
			};
		}
		if (isStaleAdRankResult) {
			return {
				tone: 'warn',
				title: '오늘 수집 필요',
				detail: `${range ? `${range} 기준 ` : ''}이전 날짜 결과입니다. 광고 상품 순위는 오늘(${localYmd()}) 기준으로 다시 수집해야 합니다.`,
			};
		}
		if (reason === 'no_source_review_metrics') {
			return {
				tone: 'warn',
				title: '원천 값 없음',
				detail: `${range ? `${range} 기준 ` : ''}상품 상세 메트릭에 평점·리뷰 수가 없어 리뷰 일간 데이터를 채우지 못했습니다. 상품 상세 메트릭(CDP) 수집 결과를 확인해 주세요.`,
			};
		}
		if (taskId === 'sales_togle_product_stats' && reason === 'togle_no_missing_dates_after_confirmed_empty') {
			return {
				tone: 'muted',
				title: '수집할 누락 날짜 없음',
				detail: `${range ? `${range} 기준 ` : ''}토글은 저장 완료 날짜와 다음 날 재확인 완료 날짜를 제외하고, 추가 수집할 날짜가 없어서 실행하지 않았습니다.`,
			};
		}
		if (isAlreadyStoredSkip(reason, detail)) {
			return {
				tone: 'muted',
				title: '수집·저장 완료',
				detail: `${range ? `${range} 기준 ` : ''}이미 저장된 데이터가 확인되어 추가 수집은 건너뛰었습니다${persisted > 0 ? ` (${persisted.toLocaleString()}건)` : ''}.`,
			};
		}
		return {
			tone: 'muted',
			title: '수집 완료',
			detail: `${range ? `${range} 기준 ` : ''}이번 실행에서 새로 수집할 대상이 없습니다.`,
		};
	}
	if (status === 'SUCCESS' || status === 'DONE') {
		if (isSearchwordPersistenceMismatch) {
			const dbRange = formatJobDateRange({
				...job,
				date_from: detail.db_persistence?.date_from || null,
				date_to: detail.db_persistence?.date_to || null,
				target_date: detail.db_persistence?.date_from || null,
			});
			return {
				tone: 'warn',
				title: '날짜 불일치',
				detail: `${range ? `${range} 요청 ` : ''}검색어 보고서를 수집했지만 저장 검증 날짜가 ${dbRange || '요청 기간 밖'}입니다. 추가 수집 필요 날짜를 다시 수집해야 합니다.`,
			};
		}
		if (isStaleAdRankResult) {
			return {
				tone: 'warn',
				title: '오늘 수집 필요',
				detail: `${range ? `${range} 기준 ` : ''}이전 날짜 저장 결과입니다. 광고 상품 순위는 오늘(${localYmd()}) 기준 데이터가 있어야 분석 화면에 표시됩니다.`,
			};
		}
		if (taskId === 'sales_togle_product_stats' && completionVerified && detail.db_persistence?.verification_reason === 'togle_search_no_data_confirmed') {
			return {
				tone: 'ok',
				title: '데이터 없음 확인',
				detail: `${range ? `${range} · ` : ''}0건 · 해당 날짜의 출고내역이 없는 것으로 확인되었습니다. 실제 저장 0행 · 정상 조회 완료`,
			};
		}
		if (!completionVerified) {
			return {
				tone: 'warn',
				title: savedCount > 0 ? '추가 수집 필요' : '저장 검증 대기',
				detail: missingSummary
					? `${range ? `${range} · ` : ''}${progressText}. ${missingSummary}. 필요한 기간 전체 저장 검증이 끝나야 완료로 표시됩니다.`
					: `${range ? `${range} · ` : ''}${progressText}. ${hasPersistence ? '저장 결과 검증이 아직 완료되지 않았습니다.' : '수집은 끝났지만 저장 검증 결과가 없습니다.'}`,
			};
		}
		return {
			tone: 'muted',
			title: '수집·저장 완료',
			detail: `${range ? `${range} · ` : ''}${savedCount > 0 ? `${savedCount.toLocaleString()}건 저장/검증 완료` : '필요 기간 저장 검증 완료'}`,
		};
	}
	if (status === 'PARTIAL') {
		if (taskId === 'rank_openapi' && reason.startsWith('rank_exposure_anomaly')) {
			return {
				tone: 'warn',
				title: '순위 매칭 이상',
				detail:
					`${range ? `${range} · ` : ''}${progressText}. 네이버 차단으로 판단하지 않습니다. ` +
					'검색 결과 카드는 수집됐지만 추적 상품 노출 순위가 0건으로 검증되어, 상품 ID/카드 필터/매칭 기준 확인 또는 재수집이 필요합니다.',
			};
		}
		return {
			tone: 'warn',
			title: pendingReplies > 0 ? '추가 수집 필요' : '일부 데이터 수집',
			detail: missingSummary
				? `${range ? `${range} · ` : ''}${progressText}. ${missingSummary}. 추가 수집이 필요합니다.`
				: reason
					? `${range ? `${range} · ` : ''}${progressText}. ${humanizePartialCollectionReason(job, reason)}`
					: `${range ? `${range} · ` : ''}${progressText}. 수집은 진행됐지만 필요한 기간 전체 저장 검증을 통과하지 못했습니다.`,
		};
	}
	if (status === 'FAILED') {
		return {
			tone: 'danger',
			title: '수집 실패',
			detail: `${progressText}. ${humanizeCollectionFailure(job, reason)}`,
		};
	}
	if (status === 'CANCELLED') {
		return {
			tone: 'muted',
			title: '사용자 중단',
			detail: 'Collector 작업을 사용자 요청으로 중단했습니다.',
		};
	}
	if (['STARTED', 'QUEUED', 'CLAIMED', 'UPLOADING', 'WAITING_USER'].includes(status)) {
		if (taskId === 'review_reply_daily_draft') {
			const daily = readReviewReplyDailyProgress(detail);
			return {
				tone: 'warn',
				title: '자동 초안 진행 중',
				detail: daily ? formatReviewReplyDailyRunning(daily) : '자동 초안 실행을 준비하는 중입니다.',
			};
		}
		return {
			tone: 'warn',
			title: job.source_type === 'host_cdp' ? '백그라운드 진행 중' : '수집 진행 중',
			detail: range ? `${range} 데이터를 수집 중입니다. 완료 후 저장 검증을 진행합니다.` : '수집 상태를 확인하는 중입니다.',
		};
	}
	return { tone: 'muted', title: '상태 확인 중', detail: status || '최근 작업 상태를 불러오는 중입니다.' };
}

const STORE_VISIT_TASK_ID = 'store_visit_path';
const STORE_VISIT_CHUNK_DAYS = 60;
const STORE_VISIT_MAX_CHUNKS = 24;

function yesterdayYmd(): string {
	const d = new Date();
	d.setDate(d.getDate() - 1);
	return localYmd(d);
}

function purchaseQueryLatestCollectableYmd(): string {
	const d = new Date();
	d.setDate(d.getDate() - 2);
	return localYmd(d);
}

function ymdDays(from: string, to: string): number {
	const a = Date.parse(`${from}T00:00:00Z`);
	const b = Date.parse(`${to}T00:00:00Z`);
	if (!Number.isFinite(a) || !Number.isFinite(b)) return 0;
	return Math.round((b - a) / 86400000) + 1;
}

export function storeVisitRangeProblem(from: string, to: string, maxYmd: string): string | null {
	if (!/^\d{4}-\d{2}-\d{2}$/.test(from) || !/^\d{4}-\d{2}-\d{2}$/.test(to)) return '수집 기간을 선택하세요.';
	if (from > to) return '시작일이 종료일보다 늦습니다.';
	if (to > maxYmd) return '방문 리포트는 어제까지만 수집합니다.';
	if (Math.ceil(ymdDays(from, to) / STORE_VISIT_CHUNK_DAYS) > STORE_VISIT_MAX_CHUNKS) return `한 번에 최대 ${STORE_VISIT_CHUNK_DAYS * STORE_VISIT_MAX_CHUNKS}일까지 수집합니다.`;
	return null;
}

export function DataCollectionView(props: { apiBaseUrl: string }): JSX.Element {
	const apiBaseUrl = props.apiBaseUrl;
	const auth = useMaybeAuth();
	const getIdToken = async (opts?: { forceRefresh?: boolean }): Promise<string | null> => {
		return (await auth?.getIdToken(opts)) || null;
	};
	const navigate = useNavigate();
	const location = useLocation();
	const visitQuery = useMemo(() => {
		const q = new URLSearchParams(location.search);
		return q.get('task') === STORE_VISIT_TASK_ID ? { from: q.get('from') || '', to: q.get('to') || '' } : null;
	}, [location.search]);
	const [visitRange, setVisitRange] = useState<{ from: string; to: string }>(() => {
		const y = yesterdayYmd();
		return { from: y, to: y };
	});
	const [purchaseQueryRange, setPurchaseQueryRange] = useState<{ from: string; to: string }>(() => {
		const y = purchaseQueryLatestCollectableYmd();
		return { from: y, to: y };
	});
	const [purchaseQueryRangeLocked, setPurchaseQueryRangeLocked] = useState(false);
	const [tasks, setTasks] = useState<CollectionTask[]>([]);
	const hasVisitTask = tasks.some((t) => t.task_id === STORE_VISIT_TASK_ID);
	useEffect(() => {
		if (!visitQuery) return;
		if (visitQuery.from && visitQuery.to) setVisitRange({ from: visitQuery.from, to: visitQuery.to });
		if (!hasVisitTask) return;
		const timer = window.setTimeout(() => {
			document.querySelector('[data-testid="store-visit-collect-panel"]')?.scrollIntoView({ block: 'center', behavior: 'smooth' });
		}, 300);
		return () => window.clearTimeout(timer);
	}, [visitQuery?.from, visitQuery?.to, hasVisitTask]);
	useEffect(() => {
		if (purchaseQueryRangeLocked) return;
		const task = tasks.find((t) => t.task_id === 'purchase_keywords');
		const pending = task?.pending_collection;
		const from = String(pending?.date_from || '').trim();
		const to = String(pending?.date_to || '').trim();
		if (/^\d{4}-\d{2}-\d{2}$/.test(from) && /^\d{4}-\d{2}-\d{2}$/.test(to)) {
			const latest = purchaseQueryLatestCollectableYmd();
			setPurchaseQueryRange({ from, to: to > latest ? latest : to });
		}
	}, [purchaseQueryRangeLocked, tasks]);
	const [jobs, setJobs] = useState<CollectionJob[]>([]);
	const [coverage, setCoverage] = useState<CollectionTasksResponse['coverage']>({});
	const [loading, setLoading] = useState(false);
	const [runningTasks, setRunningTasks] = useState<Record<string, boolean>>({});
	const [cancellingTasks, setCancellingTasks] = useState<Record<string, boolean>>({});
	const [cancelledCollectorJobs, setCancelledCollectorJobs] = useState<Record<string, number>>({});
	const [savingTaskId, setSavingTaskId] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [collectorStatus, setCollectorStatus] = useState<CollectorStatus | null>(null);
	const [collectorEvents, setCollectorEvents] = useState<CollectorEvent[]>([]);
	const [dashboardFilter, setDashboardFilter] = useState<DashboardBucket | null>(null);
	const [collectionJobEventsByJobId, setCollectionJobEventsByJobId] = useState<Record<string, CollectionJobEvent[]>>({});
	const [adRankRetryPreview, setAdRankRetryPreview] = useState<AdRankRetryPreview | null>(null);
	const [collectorBusy, setCollectorBusy] = useState(false);
	const [collectorAutoUpdating, setCollectorAutoUpdating] = useState(false);
	const collectorAutoUpdateAttemptedRef = useRef(false);
	const [taskProgress, setTaskProgress] = useState<Record<string, TaskProgress>>(() => readStoredTaskProgress());
	const [hoveredDescriptionTaskId, setHoveredDescriptionTaskId] = useState<string | null>(null);
	const [hostAgentStoppedByUser, setHostAgentStoppedByUser] = useState(false);
	const [statusRefreshing, setStatusRefreshing] = useState(false);
	const [gfaReportFile, setGfaReportFile] = useState<File | null>(null);
	const [gfaBusy, setGfaBusy] = useState(false);
	const [gfaMessage, setGfaMessage] = useState<string | null>(null);
	const collectorDeviceId = useMemo(() => getOrCreateCollectorDeviceId(), []);
	const collectorWorkerDeviceId = useMemo(() => getCollectorWorkerDeviceId(collectorDeviceId), [collectorDeviceId]);
	const accessMode = useMemo(() => detectAccessMode(apiBaseUrl), [apiBaseUrl]);
	const accessModeLabel = accessMode === 'local' ? '로컬 접속' : accessMode === 'nas' ? 'NAS 접속' : '접속 환경 확인 불가';

	useEffect(() => {
		if (!purchaseQueryRangeLocked) return;
		const latest = tasks.find((t) => t.task_id === 'purchase_keywords')?.latest_job || null;
		const progress = taskProgress.purchase_keywords;
		const status = String(progress?.collectorJob?.status || latest?.status || '').toUpperCase();
		if (status && isTerminalCollectorStatus(status)) setPurchaseQueryRangeLocked(false);
	}, [purchaseQueryRangeLocked, taskProgress, tasks]);

	const collectorAgentVersion = String(collectorStatus?.agentVersion || '').trim();
	const collectorAgentManageNo = normalizeManageNo(collectorStatus?.agentManageNo || '');
	const collectorWorkerVersion = String(collectorStatus?.collectorVersion || collectorStatus?.agentVersion || '').trim();
	const collectorWorkerManageNo = normalizeManageNo(collectorStatus?.collectorManageNo || collectorStatus?.agentManageNo || '');
	const expectedCollectorApiBaseUrl = absoluteApiBaseUrl(apiBaseUrl);
	const collectorApiBaseUrl = String(collectorStatus?.apiBaseUrl || '').trim();
	const collectorStatusDeviceId = String(collectorStatus?.deviceId || '').trim();
	const isCollectorWorkerDeviceMatched =
		!collectorStatus?.running ||
		!collectorStatusDeviceId ||
		collectorStatusDeviceId === collectorWorkerDeviceId;
	const isCollectorWorkerTargetMatched =
		!collectorStatus?.running ||
		(
			(!collectorApiBaseUrl || collectorApiBaseUrl.replace(/\/$/, '') === expectedCollectorApiBaseUrl.replace(/\/$/, '')) &&
			isCollectorWorkerDeviceMatched
		);
	const requiredHostAgentManageNo = normalizeManageNo(REQUIRED_HOST_AGENT_MANAGE_NO);
	const isCollectorAgentLatest =
		collectorAgentVersion === REQUIRED_HOST_AGENT_VERSION && collectorAgentManageNo === requiredHostAgentManageNo;
	const isCollectorWorkerLatest =
		!collectorStatus?.running ||
		(collectorWorkerVersion === REQUIRED_HOST_AGENT_VERSION && collectorWorkerManageNo === requiredHostAgentManageNo);
	const isCollectorWorkerReady = isCollectorWorkerLatest && isCollectorWorkerTargetMatched;
	const isVisitPathAgentSupported =
		collectorStatus?.agentReachable === true &&
		isVisitPathCapableRelease(collectorAgentVersion, collectorAgentManageNo) &&
		(!collectorStatus?.running || isVisitPathCapableRelease(collectorWorkerVersion, collectorWorkerManageNo));
	const isHostAgentReachable = collectorStatus?.agentReachable === true;
	const hostAgentHealthTone = !collectorStatus ? 'muted' : isHostAgentReachable && isCollectorAgentLatest ? 'ok' : isHostAgentReachable ? 'warn' : 'danger';
	const hostAgentHealthLabel = !collectorStatus
		? 'Host Agent 상태 확인 전'
		: isHostAgentReachable && isCollectorAgentLatest
			? 'Host Agent 정상 작동'
			: isHostAgentReachable
				? 'Host Agent 연결됨 · 업데이트 필요'
				: 'Host Agent 미실행';
	const workerState = String(collectorStatus?.state || '').toUpperCase();
	const isWorkerError = workerState === 'ERROR' || workerState === 'AUTH_EXPIRED' || workerState === 'AUTH_REQUIRED';
	const workerErrorMessage = String(collectorStatus?.error || '').trim();
	const isWorkerTransientAuthRetry = workerState === 'POLLING_RETRY';
	const isWorkerAuthError =
		workerState === 'AUTH_EXPIRED' ||
		workerState === 'AUTH_REQUIRED' ||
		(workerState === 'ERROR' && /401|Unauthorized|unauthorized/i.test(workerErrorMessage));
	const workerHealthTone = isWorkerError || !isCollectorWorkerTargetMatched ? 'danger' : collectorStatus?.running ? 'ok' : 'muted';
	const workerHealthLabel = isWorkerError
		? isWorkerAuthError
			? 'Worker 인증 오류 · 로그인 후 재시작 필요'
			: collectorStatus?.running
			? 'Worker 오류 · 중지 후 재시작 필요'
			: 'Worker 오류 · 재시작 필요'
		: !isCollectorWorkerTargetMatched
			? 'Worker 연결 대상 불일치 · 재시작 필요'
		: collectorStatus?.running
			? isWorkerTransientAuthRetry
				? 'Worker 작동 중 · 인증 재시도'
				: `Worker 작동 중 · ${collectorStatus?.state || 'POLLING'}`
			: 'Worker 중지';
	const hostAgentLauncherDisabled = collectorBusy || isHostAgentReachable;
	const hostAgentLauncherLabel = hostAgentLauncherDisabled ? '실행 중' : collectorStatus ? '다시 시작 실행기 다운로드' : '실행기 다운로드';
	const hostAgentLauncherTitle = hostAgentLauncherDisabled
		? 'Host Agent가 이미 실행 중입니다.'
		: 'Host Agent가 꺼져 있으면 브라우저 보안상 실행기를 다운로드한 뒤 열어야 합니다.';
	const hostAgentStopEnabled = !collectorBusy && isHostAgentReachable;
	const hostAgentStatusButtonLabel = isHostAgentReachable ? '상태확인' : '상태확인/재시작';
	const backgroundStartDisabled = collectorBusy || !isHostAgentReachable || (collectorStatus?.running === true && isCollectorWorkerTargetMatched);
	const stopCollectorEnabled = !collectorBusy && collectorStatus?.running === true;
	const disabledActionStyle: React.CSSProperties = {
		opacity: 0.45,
		pointerEvents: 'none',
		cursor: 'not-allowed',
	};
	const versionCheck = deriveVersionCheck({
		requiredManageNo: requiredHostAgentManageNo,
		requiredVersion: REQUIRED_HOST_AGENT_VERSION,
		agentReachable: isHostAgentReachable,
		agentManageNo: collectorAgentManageNo,
		agentVersion: collectorAgentVersion,
		workerRunning: collectorStatus?.running === true,
		workerManageNo: normalizeManageNo(collectorStatus?.reportedCollectorManageNo || ''),
		workerVersion: String(collectorStatus?.reportedCollectorVersion || '').trim(),
	});
	const collectorOverview = deriveCollectorOverview({
		checked: Boolean(collectorStatus),
		agentReachable: isHostAgentReachable,
		agentErrorKind: collectorStatus?.agentErrorKind ?? null,
		agentStoppedByUser: hostAgentStoppedByUser,
		workerRunning: collectorStatus?.running === true,
		workerState: collectorStatus?.state,
		workerError: collectorStatus?.error,
		workerErrorCount: collectorStatus?.errorCount,
		workerJobId: collectorStatus?.jobId,
		workerUpdatedAt: collectorStatus?.updated_at,
		targetMatched: isCollectorWorkerTargetMatched,
		versionMatched: isCollectorAgentLatest && isCollectorWorkerLatest,
		workerVersionUnknown: isHostAgentReachable && collectorStatus?.running === true && versionCheck.rows.some((row) => row.key === 'worker' && row.state === 'unknown'),
		nowMs: Date.now(),
	});
	const confirmStopWhileCollecting = (message: string): boolean => !collectorOverview.workerActive || window.confirm(message);
	const handleStopHostAgent = () => {
		if (!confirmStopWhileCollecting('PC 수집기가 수집 중입니다. Host Agent를 중지하면 Worker와 진행 중인 수집이 함께 멈출 수 있습니다. 중지할까요?')) return;
		void stopHostAgent();
	};
	const handleStopCollector = () => {
		if (!confirmStopWhileCollecting('PC 수집기가 수집 중입니다. Worker를 중지하면 진행 중인 수집이 멈춥니다. 중지할까요?')) return;
		void stopCollector();
	};
	const collectorActionHint: Record<CollectorAction, string> = {
		agent_start: 'Host Agent [시작]을 눌러 주세요. 열리지 않으면 [실행기 다운로드] 후 실행합니다.',
		agent_check: '[상태 확인]으로 다시 확인해 주세요. 계속 확인되지 않으면 Host Agent [시작]을 눌러 주세요.',
		worker_start: 'Worker [시작]을 눌러 주세요.',
		relogin_worker_start: '다시 로그인한 뒤 Worker [시작]을 눌러 주세요.',
		upgrade: '[업데이트]를 눌러 Host Agent를 최신 버전으로 바꿔 주세요.',
		refresh: '[상태 확인]을 눌러 다시 확인해 주세요.',
	};

	const authHeaders = async (): Promise<Record<string, string>> => {
		const t = await getIdToken({ forceRefresh: false });
		return t ? { Authorization: `Bearer ${t}` } : {};
	};

	const assertNasCollectorToken = async (token: string): Promise<void> => {
		const res = await fetch(`${apiBaseUrl}/collection/tasks`, {
			method: 'GET',
			cache: 'no-store',
			headers: { Authorization: `Bearer ${token}` },
		});
		if (!res.ok) {
			const detail = await res.text().catch(() => '');
			throw new Error(`NAS Collector 인증 확인 실패: HTTP ${res.status}${detail ? ` · ${detail.slice(0, 160)}` : ''}`);
		}
	};

	const fetchCollectorWorkerToken = async (headers: Record<string, string>): Promise<string> => {
		try {
			const res = await fetch(`${apiBaseUrl}/collection/collector-token`, {
				method: 'GET',
				cache: 'no-store',
				headers,
			});
			const data = await res.json().catch(() => ({} as any));
			if (!res.ok || data?.ok === false) throw new Error(String(data?.message || data?.error || `HTTP ${res.status}`));
			return String(data?.collectorToken || '').trim();
		} catch (e) {
			if (accessMode === 'nas') throw new Error(`Collector worker token 확인 실패: ${errToMsg(e)}`);
			return '';
		}
	};

	const hostCdpHeaders = async (): Promise<Record<string, string>> => {
		if (accessMode !== 'nas') return {};
		const nasHost = getNasApiHost(apiBaseUrl);
		if (!nasHost) return {};
		const ip = await discoverNasHostCdpIp({
			nasHost,
			requestLocalAgent: async () => {
				try {
					const res = await axios.get(`${HOST_AGENT_LOCAL_ORIGIN}/network-info`, { timeout: 1500 });
					return String(res?.data?.primaryIp || '').trim() || null;
				} catch {
					return null;
				}
			},
			request: async (cidr?: string) => {
				const res = await axios.get(`${apiBaseUrl}/search-rank/page-metrics/discover-host-cdp`, {
					params: cidr ? { cidr } : undefined,
					timeout: 12_000,
				});
				return res.data as any;
			},
		});
		return buildErp2ClientIpHeaders(ip) || {};
	};

	const invokeCollectorBridge = async (command: CollectorBridgeCommand): Promise<any> => {
		if (!(await canReachHostAgentLocally(1500))) {
			throw new Error(`로컬 Host Agent 브리지(${HOST_AGENT_HOSTPORT})에 연결할 수 없습니다. 먼저 "상태확인/재시작"으로 Host Agent를 실행한 뒤 다시 시도해 주세요.`);
		}
		const requestId = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
		const bridgeUrl = new URL(`${HOST_AGENT_LOCAL_ORIGIN}/bridge/collector-background`);
		bridgeUrl.searchParams.set('opener_origin', window.location.origin);
		const popup = window.open(bridgeUrl.toString(), 'erp2-analytics-collector-bridge', 'width=520,height=520');
		if (!popup) {
			throw new Error('브라우저가 Collector 브리지 팝업을 차단했습니다. 팝업 허용 후 다시 시도해 주세요.');
		}
		return await new Promise((resolve, reject) => {
			let settled = false;
			const cleanup = () => {
				window.clearTimeout(timer);
				window.removeEventListener('message', onMessage);
			};
			const finish = (fn: () => void) => {
				if (settled) return;
				settled = true;
				cleanup();
				fn();
			};
			const timer = window.setTimeout(() => {
				finish(() => {
					try {
						popup.close();
					} catch {
						// ignore
					}
					reject(new Error('Collector 브리지 응답 시간이 초과되었습니다.'));
				});
			}, COLLECTOR_BRIDGE_TIMEOUT_MS);
			const sendCommand = () => {
				try {
					popup.postMessage(
						{
							type: HOST_AGENT_BRIDGE_MESSAGE_TYPE,
							action: 'collector-background-command',
							requestId,
							...command,
						},
						HOST_AGENT_LOCAL_ORIGIN,
					);
				} catch (e) {
					finish(() => reject(e));
				}
			};
			const onMessage = (event: MessageEvent) => {
				if (event.origin !== HOST_AGENT_LOCAL_ORIGIN) return;
				const data = event.data || {};
				if (data.type !== HOST_AGENT_BRIDGE_MESSAGE_TYPE || data.action !== 'collector-background') return;
				if (data.ready === true) {
					sendCommand();
					return;
				}
				if (data.requestId !== requestId) return;
				finish(() => {
					if (data.ok === true) {
						resolve(data);
					} else {
						reject(new Error(String(data.error || 'collector_bridge_failed')));
					}
				});
			};
			window.addEventListener('message', onMessage);
		});
	};

	const runHostAgentSelfUpdate = async () => {
		assertHostAgentUpdateAllowed();
		const installerPath = '/nas/Install-Analytics-HostAgent.ps1';
		const payload = {
			command: 'selfUpdate' as const,
			installerUrl: new URL(installerPath, window.location.origin).toString(),
			expectedVersion: REQUIRED_HOST_AGENT_VERSION,
			expectedManageNo: REQUIRED_HOST_AGENT_MANAGE_NO,
		};
		try {
			const res = await fetchWithTimeout(`${HOST_AGENT_LOCAL_ORIGIN}/self-update`, {
				method: 'POST',
				cache: 'no-store',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(payload),
			});
			const data = await res.json().catch(() => ({} as any));
			if (!res.ok || data?.ok === false) throw new Error(String(data?.error || `HTTP ${res.status}`));
			return;
		} catch (directError) {
			if (await waitForHostAgentVersion(REQUIRED_HOST_AGENT_VERSION, REQUIRED_HOST_AGENT_MANAGE_NO)) return;
			try {
				await invokeCollectorBridge(payload);
				if (await waitForHostAgentVersion(REQUIRED_HOST_AGENT_VERSION, REQUIRED_HOST_AGENT_MANAGE_NO)) return;
			} catch (bridgeError) {
				if (accessMode === 'nas') throw bridgeError;
			}
			throw directError;
		}
	};

	const upgradeHostAgent = async () => {
		setCollectorBusy(true);
		setCollectorAutoUpdating(true);
		setError(null);
		const shouldRestartWorker = collectorStatus?.running === true;
		try {
			await runHostAgentSelfUpdate();
			const updated = await waitForHostAgentVersion(REQUIRED_HOST_AGENT_VERSION, REQUIRED_HOST_AGENT_MANAGE_NO, 35_000);
			if (!updated) {
				throw new Error('self_update_timeout');
			}
			if (shouldRestartWorker) {
				await startCollectorWithFreshTokens();
			}
			clearHostAgentAutoUpdateAttempt(accessMode);
			setError(null);
			await refreshCollectorStatus();
		} catch (e) {
			setError(`Host Agent 업그레이드 실패: ${errToMsg(e)}`);
		} finally {
			setCollectorBusy(false);
			setCollectorAutoUpdating(false);
		}
	};

	const load = async (opts: { lightweight?: boolean; background?: boolean } = {}) => {
		if (!opts.background) setLoading(true);
		setError(null);
		try {
			const headers = await authHeaders();
			const taskParams = opts.lightweight ? { include_pending: false, include_coverage: false } : undefined;
			const [taskRes, jobRes, eventRes, adRankRetryPreviewRes] = await Promise.all([
				axios.get<CollectionTasksResponse>(`${apiBaseUrl}/collection/tasks`, { headers, params: taskParams }),
				axios.get<CollectionJobsResponse>(`${apiBaseUrl}/collection/jobs`, { headers, params: { limit: 30 } }),
				axios.get<{ ok: boolean; events: CollectorEvent[] }>(`${apiBaseUrl}/search-rank/page-metrics/local-collector/events`, { headers, params: { limit: 20 } }),
				axios.get<AdRankRetryPreview>(`${apiBaseUrl}/collection/tasks/ad_rank_diagnosis_cdp/retry-preview`, { headers }).catch(() => null),
			]);
			const loadedTasks = taskRes.data.tasks || [];
			setTasks(loadedTasks);
			if (!opts.lightweight) setCoverage(taskRes.data.coverage || {});
			setJobs(jobRes.data.jobs || []);
			setCollectorEvents(Array.isArray(eventRes.data?.events) ? eventRes.data.events : []);
			setAdRankRetryPreview(adRankRetryPreviewRes?.data || null);
			const persistedEventJobIds = loadedTasks
				.filter((task) => (task.task_id === 'ad_rank_diagnosis_cdp' || task.task_id === 'review_reply_backfill') && task.latest_job?.job_id)
				.map((task) => String(task.latest_job?.job_id || '').trim())
				.filter(Boolean);
			if (persistedEventJobIds.length > 0) {
				const eventEntries = await Promise.all(
					persistedEventJobIds.map(async (jobId) => {
						try {
							const res = await axios.get<{ ok: boolean; events: CollectionJobEvent[] }>(`${apiBaseUrl}/collection/jobs/${encodeURIComponent(jobId)}/events`, {
								headers,
							});
							return [jobId, Array.isArray(res.data?.events) ? res.data.events : []] as const;
						} catch {
							return [jobId, []] as const;
						}
					})
				);
				setCollectionJobEventsByJobId(Object.fromEntries(eventEntries));
			} else {
				setCollectionJobEventsByJobId({});
			}
			setTaskProgress((prev) => {
				const next = { ...prev };
				for (const task of loadedTasks) {
					if (task.source_type !== 'host_cdp') continue;
					const latest = task.latest_job;
					const collectorJob = (latest?.detail?.collector_job || null) as CollectorJobPublic | null;
					const latestStatus = String(latest?.status || '').toUpperCase();
					if (isTerminalCollectorStatus(latestStatus)) {
						delete next[task.task_id];
						continue;
					}
					const jobId = String(collectorJob?.job_id || '').trim();
					if (!jobId) continue;
					const createdByDeviceId = String(collectorJob?.created_by_device_id || '').trim();
					if (createdByDeviceId && createdByDeviceId !== collectorDeviceId) {
						delete next[task.task_id];
						continue;
					}
					const status = String(collectorJob?.status || latest?.status || '').toUpperCase();
					const existing = next[task.task_id];
					if (
						jobId &&
						cancelledCollectorJobs[jobId] &&
						!isTerminalCollectorStatus(status) &&
						Date.now() - cancelledCollectorJobs[jobId] < 10 * 60 * 1000
					) {
						next[task.task_id] = {
							...existing,
							collectorJobId: jobId,
							collectorJob: { ...(collectorJob || {}), job_id: jobId, status: 'CANCELLED', error: 'user_cancelled' },
							message: 'Collector 작업을 사용자 요청으로 중단했습니다.',
							createdAt: Date.now(),
						};
						continue;
					}
					if (existing?.collectorJobId === jobId && existing?.message) {
						next[task.task_id] = { ...existing, collectorJob };
						continue;
					}
					next[task.task_id] = {
						...existing,
						collectorJobId: jobId,
						collectorJob,
						message: isTerminalCollectorStatus(status)
							? collectorProgressMessage(collectorJob, collectorJob?.last_event || null, collectorStatus)
							: `Collector 작업 복원됨: ${jobId}`,
						createdAt: latest?.started_at ? new Date(latest.started_at).getTime() : existing?.createdAt || Date.now(),
					};
				}
				return next;
			});
		} catch (e) {
			setError(errToMsg(e));
		} finally {
			if (!opts.background) setLoading(false);
		}
	};

	const refreshCollectorStatus = async () => {
		try {
			let health: any = null;
			let background: any = null;
			try {
				const [healthRes, backgroundRes] = await Promise.all([
					fetchWithTimeout(`${HOST_AGENT_LOCAL_ORIGIN}/health`, { cache: 'no-store' }),
					fetchWithTimeout(`${HOST_AGENT_LOCAL_ORIGIN}/collector/background/status`, { cache: 'no-store' }),
				]);
				const directHealth = await healthRes.json().catch(() => null);
				const directBackground = await backgroundRes.json().catch(() => null);
				if (!healthRes.ok) throw new Error(`HTTP ${healthRes.status}`);
				health = directHealth;
				background = directBackground;
			} catch (directError) {
				if (accessMode !== 'nas') throw directError;
				// NAS 화면에서 localhost가 아직 안 떠 있는 상태면, 상태 조회만으로 브리지 팝업을 띄우지 않는다.
				// 이 경우 사용자가 "상태확인/재시작"을 눌러 agent를 먼저 띄우도록 유도한다.
				if (!(await canReachHostAgentLocally(1000))) throw directError;
				const bridged = await invokeCollectorBridge({ command: 'status' });
				health = bridged?.health || null;
				background = bridged?.status || null;
			}
			const merged = {
				...(background ? background : { running: false, state: 'UNKNOWN' }),
				agentReachable: true,
				agentVersion: String(health?.agentVersion || background?.agentVersion || ''),
				agentManageNo: String(health?.agentManageNo || background?.agentManageNo || ''),
				collectorVersion: String(health?.collectorVersion || background?.collectorVersion || health?.agentVersion || ''),
				collectorManageNo: String(health?.collectorManageNo || background?.collectorManageNo || health?.agentManageNo || ''),
				reportedCollectorVersion: String(health?.collectorVersion || background?.collectorVersion || ''),
				reportedCollectorManageNo: String(health?.collectorManageNo || background?.collectorManageNo || ''),
				chromeUserDataDir: String(background?.chromeUserDataDir || health?.chromeUserDataDir || ''),
				chromeProfileDir: String(background?.chromeProfileDir || health?.chromeProfileDir || ''),
				chromeProfileLabel: String(background?.chromeProfileLabel || health?.chromeProfileLabel || ''),
				healthTime: String(health?.time || health?.updated_at || ''),
				checkedAt: new Date().toLocaleString(),
			};
			setCollectorStatus(merged);
		} catch (e: any) {
			setCollectorStatus({
				running: false,
				state: 'UNREACHABLE',
				agentReachable: false,
				error: String(e?.message || e || ''),
				agentErrorKind: accessMode === 'nas' && /bridge|브리지/i.test(String(e?.message || '')) ? 'unknown' : classifyAgentFetchError(e),
			});
		}
	};

	const startCollectorWithFreshTokens = async (): Promise<void> => {
		const token = await getIdToken({ forceRefresh: accessMode === 'nas' });
		if (accessMode === 'nas' && !token) {
			throw new Error('NAS Collector 시작에는 로그인 토큰이 필요합니다. 화면을 새로고침하거나 다시 로그인한 뒤 시작해 주세요.');
		}
		const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
		const collectorToken = await fetchCollectorWorkerToken(headers);
		if (accessMode === 'nas') {
			await assertNasCollectorToken(token || '');
			await invokeCollectorBridge({
				command: 'start',
				apiBaseUrl: absoluteApiBaseUrl(apiBaseUrl),
				bearerToken: token || '',
				collectorToken,
				deviceId: collectorWorkerDeviceId,
			});
		} else {
			const res = await fetch(`${HOST_AGENT_LOCAL_ORIGIN}/collector/background/start`, {
				method: 'POST',
				cache: 'no-store',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify({
					apiBaseUrl: absoluteApiBaseUrl(apiBaseUrl),
					bearerToken: token || '',
					collectorToken,
					deviceId: collectorWorkerDeviceId,
				}),
			});
			const data = await res.json().catch(() => ({} as any));
			if (!res.ok || data?.ok !== true) throw new Error(String(data?.error || `HTTP ${res.status}`));
		}
		await refreshCollectorStatus();
	};

	const checkOrRestartHostAgent = async () => {
		if (isHostAgentReachable) {
			await refreshCollectorStatus();
			return;
		}
		setHostAgentStoppedByUser(false);
		setCollectorBusy(true);
		setError('Host Agent 재시작을 요청했습니다. 브라우저의 외부 앱 열기 확인창이 뜨면 허용해 주세요.');
		try {
			window.location.href = HOST_AGENT_START_PROTOCOL_URL;
			if (await waitForHostAgentVersion(REQUIRED_HOST_AGENT_VERSION, REQUIRED_HOST_AGENT_MANAGE_NO, 20_000)) {
				setError(null);
				await refreshCollectorStatus();
				return;
			}
			setError('Host Agent 자동 재시작 확인이 되지 않았습니다. 설치/보조 실행 파일의 Host Agent 실행기를 열어 주세요.');
			await refreshCollectorStatus();
		} finally {
			setCollectorBusy(false);
		}
	};

	useEffect(() => {
		if (!collectorStatus?.agentReachable) return;
		if (isCollectorAgentLatest && isCollectorWorkerLatest) return;
		if (isHostAgentNewerThanRequired(collectorAgentManageNo)) return;
		if (!HOST_AGENT_AUTO_UPDATE_ENABLED) return;
		if (collectorAutoUpdating || collectorAutoUpdateAttemptedRef.current) return;
		if (!canAttemptHostAgentAutoUpdate(accessMode)) return;
		collectorAutoUpdateAttemptedRef.current = true;
		markHostAgentAutoUpdateAttempt(accessMode);
		let cancelled = false;
		const shouldRestartWorker = collectorStatus?.running === true;
		const run = async () => {
			setCollectorAutoUpdating(true);
			try {
				await runHostAgentSelfUpdate();
				const updated = await waitForHostAgentVersion(REQUIRED_HOST_AGENT_VERSION, REQUIRED_HOST_AGENT_MANAGE_NO, 35_000);
				if (shouldRestartWorker && updated && !cancelled) {
					await startCollectorWithFreshTokens();
					clearHostAgentAutoUpdateAttempt(accessMode);
					return;
				}
				clearHostAgentAutoUpdateAttempt(accessMode);
				window.setTimeout(() => {
					if (!cancelled) void refreshCollectorStatus();
				}, 7000);
			} catch (e) {
				setError(`Host Agent 자동 업데이트 실패: ${errToMsg(e)}`);
			} finally {
				if (!cancelled) setCollectorAutoUpdating(false);
			}
		};
		void run();
		return () => {
			cancelled = true;
		};
	}, [collectorStatus?.agentReachable, collectorStatus?.running, collectorAgentManageNo, isCollectorAgentLatest, isCollectorWorkerLatest, collectorAutoUpdating, accessMode]);

	const startCollector = async () => {
		setCollectorBusy(true);
		setError(null);
		try {
			await startCollectorWithFreshTokens();
		} catch (e) {
			setError(`Collector 시작 실패: ${errToMsg(e)}`);
		} finally {
			setCollectorBusy(false);
		}
	};

	const stopCollector = async () => {
		setCollectorBusy(true);
		setError(null);
		try {
			if (accessMode === 'nas') {
				await invokeCollectorBridge({ command: 'stop' });
			} else {
				const res = await fetch(`${HOST_AGENT_LOCAL_ORIGIN}/collector/background/stop`, { method: 'POST', cache: 'no-store' });
				const data = await res.json().catch(() => ({} as any));
				if (!res.ok || data?.ok !== true) throw new Error(String(data?.error || `HTTP ${res.status}`));
			}
			await refreshCollectorStatus();
		} catch (e) {
			setError(`Collector 중지 실패: ${errToMsg(e)}`);
		} finally {
			setCollectorBusy(false);
		}
	};

	const stopCollectorBackgroundSilently = async () => {
		try {
			if (accessMode === 'nas') {
				await invokeCollectorBridge({ command: 'stop' });
			} else {
				await fetch(`${HOST_AGENT_LOCAL_ORIGIN}/collector/background/stop`, { method: 'POST', cache: 'no-store' });
			}
		} catch {
			// 작업 중단은 서버 상태 정리를 우선하며, Agent가 이미 멈춘 경우는 무시한다.
		}
	};

	const stopHostAgent = async () => {
		setCollectorBusy(true);
		setError(null);
		try {
			try {
				await fetch(`${HOST_AGENT_LOCAL_ORIGIN}/shutdown`, { method: 'POST', cache: 'no-store' });
			} catch {
				// Agent shutdown can close the connection before the response is fully read.
			}
			setHostAgentStoppedByUser(true);
			setCollectorStatus({ running: false, state: 'UNREACHABLE', agentReachable: false, agentErrorKind: 'unknown' });
		} catch (e) {
			setError(`Host Agent 중지 실패: ${errToMsg(e)}`);
		} finally {
			setCollectorBusy(false);
		}
	};

	const uploadGfaReport = async () => {
		if (!gfaReportFile) {
			setGfaMessage('result.csv 또는 ReportDownload_*.zip 파일을 선택하세요.');
			return;
		}
		setGfaBusy(true);
		setGfaMessage(null);
		try {
			const form = new FormData();
			form.append('file', gfaReportFile);
			const headers = await authHeaders();
			const res = await axios.post(`${apiBaseUrl}/gfa/reports/upload`, form, {
				headers: { ...headers, 'Content-Type': 'multipart/form-data' },
			});
			const inserted = Number(res.data?.inserted_total || 0);
			const dates = Array.isArray(res.data?.processed_dates) ? res.data.processed_dates.join(', ') : '';
			setGfaMessage(`GFA 보고서 업로드 완료: ${inserted.toLocaleString()}행 적재${dates ? ` (${dates})` : ''}`);
			await load();
		} catch (e) {
			setGfaMessage(`GFA 보고서 업로드 실패: ${errToMsg(e)}`);
		} finally {
			setGfaBusy(false);
		}
	};

	useEffect(() => {
		void load({ lightweight: true });
		const detailTimer = window.setTimeout(() => void load({ background: true }), 250);
		void refreshCollectorStatus();
		return () => window.clearTimeout(detailTimer);
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [apiBaseUrl]);

	useEffect(() => {
		const refreshFromExternalChange = () => {
			void load();
		};
		const onStorage = (event: StorageEvent) => {
			if (event.key === COLLECTION_DATA_CHANGED_STORAGE_KEY) refreshFromExternalChange();
		};
		window.addEventListener(COLLECTION_DATA_CHANGED_EVENT, refreshFromExternalChange);
		window.addEventListener('storage', onStorage);
		window.addEventListener('focus', refreshFromExternalChange);
		return () => {
			window.removeEventListener(COLLECTION_DATA_CHANGED_EVENT, refreshFromExternalChange);
			window.removeEventListener('storage', onStorage);
			window.removeEventListener('focus', refreshFromExternalChange);
		};
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [apiBaseUrl]);

	useEffect(() => {
		writeStoredTaskProgress(taskProgress);
	}, [taskProgress]);

	useEffect(() => {
		if (collectorStatus?.agentReachable) setHostAgentStoppedByUser(false);
	}, [collectorStatus?.agentReachable]);

	const refreshStatusOnly = async () => {
		setStatusRefreshing(true);
		try {
			await Promise.all([refreshCollectorStatus(), load({ background: true })]);
		} finally {
			setStatusRefreshing(false);
		}
	};

	useEffect(() => {
		let cancelled = false;
		const tick = async () => {
			if (cancelled) return;
			await refreshCollectorStatus();
		};
		const timer = window.setInterval(() => void tick(), 5000);
		return () => {
			cancelled = true;
			window.clearInterval(timer);
		};
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [accessMode]);

	const summary = useMemo(() => {
		const api = tasks.filter((t) => t.source_type === 'server_api').length;
		const cdp = tasks.filter((t) => t.source_type === 'host_cdp').length;
		const batch = tasks.filter((t) => t.source_type === 'server_batch').length;
		const manual = tasks.filter((t) => t.source_type === 'manual_import').length;
		return { total: tasks.length, api, cdp, batch, manual };
	}, [tasks]);
	const latestSuccessByTask = useMemo(() => {
		const map = new Map<string, CollectionJob>();
		for (const task of tasks) {
			if (task.latest_success_job) map.set(task.task_id, task.latest_success_job);
		}
		for (const job of jobs) {
			if (String(job.status || '').toUpperCase() !== 'SUCCESS') continue;
			const current = map.get(job.task_id);
			if (!current || jobTimeMs(job) > jobTimeMs(current)) map.set(job.task_id, job);
		}
		return map;
	}, [jobs, tasks]);
	const hostSetupDownloads = useMemo(() => getHostSetupDownloads(accessMode === 'local' ? 'local' : 'nas'), [accessMode]);
	const hostAgentStartDownload = hostSetupDownloads.find((item) => item.path.includes('Run-Start-Analytics-HostAgent'));
	const otherHostSetupDownloads = hostSetupDownloads.filter((item) => item !== hostAgentStartDownload);

	const runTask = async (
		task: CollectionTask,
		opts?: { retryIncomplete?: boolean; force?: boolean; dateFrom?: string; dateTo?: string; captchaResolvedConfirmed?: boolean },
	) => {
		if (task.task_id === STORE_VISIT_TASK_ID && !isVisitPathAgentSupported) {
			setTaskProgress((prev) => ({
				...prev,
				[task.task_id]: { ...(prev[task.task_id] || {}), message: VISIT_PATH_UNSUPPORTED_AGENT_MESSAGE, createdAt: Date.now() },
			}));
			return;
		}
		if (
			task.task_id === 'review_reply_daily_draft' &&
			task.automation_config?.auto_post &&
			!window.confirm('자동 게시가 켜져 있습니다. 이번 실행은 조건을 충족하는 답글을 자동 승인하고 판매자센터에 실제 게시할 수 있습니다. 실행할까요?')
		) {
			return;
		}
		const retryIncomplete = Boolean(opts?.retryIncomplete);
		const forceRecollect = (task.task_id === 'rank_openapi' && !retryIncomplete) || Boolean(opts?.force);
		const existingProgress = taskProgress[task.task_id];
		const existingStatus = String(existingProgress?.collectorJob?.status || '').toUpperCase();
		if (task.source_type === 'host_cdp' && existingProgress?.collectorJobId && !isTerminalCollectorStatus(existingStatus)) {
			setTaskProgress((prev) => ({
				...prev,
				[task.task_id]: {
					...(prev[task.task_id] || {}),
					message: `이미 진행 중인 Collector 작업이 있습니다: ${existingProgress.collectorJobId}`,
					createdAt: Date.now(),
				},
			}));
			await refreshCollectorStatus();
			return;
		}
		if (task.task_id === 'purchase_keywords' && opts?.dateFrom && opts?.dateTo) {
			setPurchaseQueryRange({ from: opts.dateFrom, to: opts.dateTo });
			setPurchaseQueryRangeLocked(true);
		}
		setRunningTasks((prev) => ({ ...prev, [task.task_id]: true }));
		setError(null);
		setTaskProgress((prev) => ({
			...prev,
			[task.task_id]: {
				...(prev[task.task_id] || {}),
				message:
					task.task_id === STORE_VISIT_TASK_ID && opts?.dateFrom && opts?.dateTo
						? `${opts.dateFrom} ~ ${opts.dateTo} 방문 경로 수집 Collector 작업을 생성하는 중입니다.`
						: task.task_id === STORE_VISIT_TASK_ID && retryIncomplete
						? '최근 60일 중 저장되지 않은 날짜만 수집하는 Collector 작업을 생성하는 중입니다.'
						: task.source_type === 'host_cdp'
						? forceRecollect && task.task_id === 'review_reply_backfill'
							? '기존 답글 본문 보강 상태를 초기화하고 처음부터 새로 수집합니다.'
							: retryIncomplete
							? task.task_id === 'rank_openapi'
								? '저장된 당일 오가닉 순위 데이터를 보존하고 누락 조합만 이어서 수집합니다.'
								: '누락/실패 셀만 재시도하는 Collector 작업을 생성하는 중입니다.'
							: task.task_id === 'review_reply_backfill'
								? '이미 저장된 답글 본문을 보존하고 남은 대상만 이어서 수집합니다.'
							: task.task_id === 'rank_openapi'
								? '당일 오가닉 순위 데이터를 삭제하고 처음부터 수집하는 Collector 작업을 생성하는 중입니다.'
								: 'Collector 작업을 생성하는 중입니다.'
						: accessMode === 'local'
							? '로컬 DB에 저장하는 중입니다.'
							: 'NAS DB에 저장하는 중입니다.',
				createdAt: Date.now(),
			},
		}));
		try {
			const headers = { ...(await authHeaders()), ...(task.source_type === 'host_cdp' ? await hostCdpHeaders() : {}) };
			const res = await axios.post(
				`${apiBaseUrl}/collection/tasks/${encodeURIComponent(task.task_id)}/run`,
				{
					mode: retryIncomplete ? 'retry_incomplete' : 'manual',
					force: forceRecollect,
					retry_incomplete: retryIncomplete,
					...(opts?.captchaResolvedConfirmed ? { captcha_resolved_confirmed: true } : {}),
					collector_device_id: collectorDeviceId,
					...(opts?.dateFrom && opts?.dateTo ? { date_from: opts.dateFrom, date_to: opts.dateTo } : {}),
				},
				{ headers: { ...headers, 'X-ERP2-Collector-Device-Id': collectorDeviceId } },
			);
			const result = res.data?.result || {};
			if (String(result?.status || '').toUpperCase() === 'SKIPPED' && result?.reason === 'UNSUPPORTED_AGENT_CAPABILITY') {
				setTaskProgress((prev) => ({
					...prev,
					[task.task_id]: { ...(prev[task.task_id] || {}), message: VISIT_PATH_UNSUPPORTED_AGENT_MESSAGE, createdAt: Date.now() },
				}));
				await load();
				return;
			}
			if (String(result?.status || '').toUpperCase() === 'SKIPPED' && result?.reason === 'store_visit_no_missing_dates') {
				if (task.task_id === 'purchase_keywords') setPurchaseQueryRangeLocked(false);
				setTaskProgress((prev) => ({
					...prev,
					[task.task_id]: {
						...(prev[task.task_id] || {}),
						message: `${result?.date_from || ''} ~ ${result?.date_to || ''} 기간에 저장되지 않은 날짜가 없어 수집할 항목이 없습니다.`,
						createdAt: Date.now(),
					},
				}));
				await load();
				return;
			}
			if (String(result?.status || '').toUpperCase() === 'SKIPPED' && result?.reason === 'ad_rank_no_incomplete_cells') {
				if (task.task_id === 'purchase_keywords') setPurchaseQueryRangeLocked(false);
				setTaskProgress((prev) => ({
					...prev,
					[task.task_id]: {
						...(prev[task.task_id] || {}),
						message: '누락/실패 셀이 없어 재시도할 항목이 없습니다.',
						createdAt: Date.now(),
					},
				}));
				await load();
				return;
			}
			const collectorJob = (result?.collector_job || res.data?.job?.detail?.collector_job || null) as CollectorJobPublic | null;
			const retryCells = Number(result?.retry_cell_count || 0);
			const retryUnits = Number(result?.retry_unit_count || 0);
			const retryHint =
				retryIncomplete && collectorJob?.job_id
					? ` · 재시도 ${retryCells.toLocaleString()}셀 / ${retryUnits.toLocaleString()}단위`
					: '';
			setTaskProgress((prev) => ({
				...prev,
				[task.task_id]: {
					collectorJobId: collectorJob?.job_id || null,
					collectorJob,
					message: collectorJob?.job_id
						? `Collector 작업 생성됨: ${collectorJob.job_id}${retryHint}`
						: '작업 생성 요청이 완료되었습니다.',
					createdAt: Date.now(),
				},
			}));
			if (task.task_id === 'purchase_keywords' && !collectorJob?.job_id) setPurchaseQueryRangeLocked(false);
			await load();
		} catch (e) {
			if (task.task_id === 'purchase_keywords') setPurchaseQueryRangeLocked(false);
			const cooldownDetail = (e as any)?.response?.data?.detail;
			if (
				task.task_id === 'rank_openapi' &&
				retryIncomplete &&
				!opts?.captchaResolvedConfirmed &&
				cooldownDetail?.error === 'shopping_rank_cooldown_active' &&
				cooldownDetail?.resolvable_by_admin_confirm === true &&
				window.confirm(
					'수집 재개 관리자 확인\n\n과거 캡차·접근 제한 기록 때문에 보호 대기 중입니다. 저장된 데이터와 장애 기록은 그대로 유지됩니다.\n\n관리자로서 장애 원인(캡차 등)을 해결했고, 지금 네이버 쇼핑 화면이 정상으로 표시되는 것을 확인했습니까?\n\n확인하면 이번 "이어서 시작"만 진행합니다. 새 캡차나 접근 제한이 나오면 즉시 중단되고 다시 보호 대기가 걸립니다.',
				)
			) {
				window.setTimeout(() => void runTask(task, { retryIncomplete: true, captchaResolvedConfirmed: true }), 0);
				return;
			}
			setError(errToMsg(e));
			setTaskProgress((prev) => ({
				...prev,
				[task.task_id]: {
					...(prev[task.task_id] || {}),
					message: `작업 생성 실패: ${errToMsg(e)}`,
					createdAt: Date.now(),
				},
			}));
		} finally {
			setRunningTasks((prev) => {
				const next = { ...prev };
				delete next[task.task_id];
				return next;
			});
		}
	};

	const cancelCollectorTask = async (task: CollectionTask, progress?: TaskProgress | null) => {
		const collectorJobId = String(progress?.collectorJobId || '').trim();
		if (!collectorJobId) return;
		setCancellingTasks((prev) => ({ ...prev, [task.task_id]: true }));
		setError(null);
		try {
			const headers = await authHeaders();
			const res = await axios.post<CollectorJobPublic>(
				`${apiBaseUrl}/search-rank/page-metrics/local-collector/jobs/${encodeURIComponent(collectorJobId)}/cancel`,
				{},
				{ headers },
			);
			const collectorJob = res.data || { job_id: collectorJobId, status: 'CANCELLED' };
			setCancelledCollectorJobs((prev) => ({ ...prev, [collectorJobId]: Date.now() }));
			setTaskProgress((prev) => ({
				...prev,
				[task.task_id]: {
					...(prev[task.task_id] || {}),
					collectorJobId,
					collectorJob,
					message: 'Collector 작업을 사용자 요청으로 중단했습니다.',
					createdAt: Date.now(),
				},
			}));
			await load();
			await refreshCollectorStatus();
		} catch (e) {
			const msg = errToMsg(e);
			if (/collector_job_not_found|404/i.test(msg)) {
				setTaskProgress((prev) => {
					const next = { ...prev };
					delete next[task.task_id];
					return next;
				});
				await load();
				await refreshCollectorStatus();
			} else {
				setError(`Collector 중단 실패: ${msg}`);
			}
		} finally {
			setCancellingTasks((prev) => {
				const next = { ...prev };
				delete next[task.task_id];
				return next;
			});
		}
	};

	const cancelRankOpenapiTask = async (task: CollectionTask) => {
		const categoryJobId =
			String(task.latest_job?.detail?.analytics_job_id || '').trim() ||
			String(task.latest_job?.detail?.detail?.job_id || '').trim();
		setCancellingTasks((prev) => ({ ...prev, [task.task_id]: true }));
		setError(null);
		try {
			const headers = await authHeaders();
			if (categoryJobId) {
				await axios.post(
					`${apiBaseUrl}/search-rank/crawl/category/cancel`,
					{ job_id: categoryJobId },
					{ headers },
				);
			} else {
				await axios.post(`${apiBaseUrl}/search-rank/crawl/category/cancel-active`, {}, { headers });
			}
			setTaskProgress((prev) => ({
				...prev,
				[task.task_id]: {
					...(prev[task.task_id] || {}),
					message: '검색/쇼핑 순위 수집을 사용자 요청으로 중단했습니다.',
					createdAt: Date.now(),
				},
			}));
			await load();
		} catch (e) {
			setError(`검색/쇼핑 순위 수집 중단 실패: ${errToMsg(e)}`);
		} finally {
			setCancellingTasks((prev) => {
				const next = { ...prev };
				delete next[task.task_id];
				return next;
			});
		}
	};

	useEffect(() => {
		const activeEntries = Object.entries(taskProgress).filter(([, p]) => {
			const s = String(p.collectorJob?.status || '').toUpperCase();
			return p.collectorJobId && !isTerminalCollectorStatus(s);
		});
		if (activeEntries.length === 0) return undefined;
		const timer = window.setInterval(() => {
			void (async () => {
				try {
					const headers = await authHeaders();
					const [eventRes, ...jobResponses] = await Promise.all([
						axios.get<{ ok: boolean; events: CollectorEvent[] }>(`${apiBaseUrl}/search-rank/page-metrics/local-collector/events`, { headers, params: { limit: 30 } }),
						...activeEntries.map(([taskId, p]) =>
							axios
								.get<CollectorJobPublic>(`${apiBaseUrl}/search-rank/page-metrics/local-collector/jobs/${encodeURIComponent(String(p.collectorJobId || ''))}`, { headers })
								.then((res) => ({ taskId, job: res.data }))
								.catch((e) => ({ taskId, error: errToMsg(e) })),
						),
					]);
					const events = Array.isArray(eventRes.data?.events) ? eventRes.data.events : [];
					setCollectorEvents(events);
					setTaskProgress((prev) => {
						const next = { ...prev };
						for (const item of jobResponses) {
							const current = next[item.taskId] || {};
							if ('job' in item) {
								const jobId = String(item.job.job_id || '').trim();
								const jobStatus = String(item.job.status || '').toUpperCase();
								if (
									jobId &&
									cancelledCollectorJobs[jobId] &&
									!isTerminalCollectorStatus(jobStatus) &&
									Date.now() - cancelledCollectorJobs[jobId] < 10 * 60 * 1000
								) {
									next[item.taskId] = {
										...current,
										collectorJobId: jobId,
										collectorJob: { ...item.job, status: 'CANCELLED', error: 'user_cancelled' },
										message: 'Collector 작업을 사용자 요청으로 중단했습니다.',
									};
									continue;
								}
								const last = events
									.filter((event) => event.job_id && event.job_id === item.job.job_id)
									.slice(-1)[0];
								next[item.taskId] = {
									...current,
									collectorJob: item.job,
									message: collectorProgressMessage(item.job, last, collectorStatus),
								};
							} else {
								const errorText = String(item.error || '');
								if (/collector_job_not_found|404/i.test(errorText)) {
									delete next[item.taskId];
								} else {
									next[item.taskId] = { ...current, message: `Collector 상태 조회 실패: ${item.error}` };
								}
							}
						}
						return next;
					});
					const anyFinished = jobResponses.some((item) => {
						if (!('job' in item)) return false;
						const jobId = String(item.job.job_id || '').trim();
						const jobStatus = String(item.job.status || '').toUpperCase();
						const locallyCancelled =
							jobId &&
							cancelledCollectorJobs[jobId] &&
							Date.now() - cancelledCollectorJobs[jobId] < 10 * 60 * 1000;
						return locallyCancelled || isTerminalCollectorStatus(jobStatus);
					});
					const stillActive = jobResponses.some((item) => {
						if (!('job' in item)) return false;
						const jobId = String(item.job.job_id || '').trim();
						const jobStatus = String(item.job.status || '').toUpperCase();
						const locallyCancelled =
							jobId &&
							cancelledCollectorJobs[jobId] &&
							Date.now() - cancelledCollectorJobs[jobId] < 10 * 60 * 1000;
						return !locallyCancelled && !isTerminalCollectorStatus(jobStatus);
					});
					if (anyFinished || !stillActive) void load();
				} catch (e) {
					setError(`진행 상태 갱신 실패: ${errToMsg(e)}`);
				}
			})();
		}, 2500);
		return () => window.clearInterval(timer);
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [apiBaseUrl, cancelledCollectorJobs, taskProgress]);

	const saveSchedule = async (task: CollectionTask, patch: Partial<Pick<CollectionTask, 'enabled' | 'schedule_enabled' | 'schedule_time'>>) => {
		if (task.task_id === STORE_VISIT_TASK_ID && patch.schedule_enabled === true && !isVisitPathAgentSupported) {
			setError(VISIT_PATH_UNSUPPORTED_AGENT_MESSAGE);
			return;
		}
		setSavingTaskId(task.task_id);
		setError(null);
		try {
			const headers = await authHeaders();
			await axios.put(`${apiBaseUrl}/collection/tasks/${encodeURIComponent(task.task_id)}/schedule`, patch, { headers });
			await load();
		} catch (e) {
			setError(errToMsg(e));
		} finally {
			setSavingTaskId(null);
		}
	};

	const saveAutomationConfig = async (task: CollectionTask, patch: Partial<ReviewReplyAutomationConfig>) => {
		if (patch.auto_post === true && !window.confirm('자동 게시를 켜면 자동 승인된 4~5점·비민감 답글이 판매자센터에 실제로 게시됩니다. 켤까요?')) return;
		setSavingTaskId(task.task_id);
		setError(null);
		try {
			const headers = await authHeaders();
			await axios.put(`${apiBaseUrl}/collection/tasks/${encodeURIComponent(task.task_id)}/schedule`, { config: patch }, { headers });
			await load();
		} catch (e) {
			setError(errToMsg(e));
		} finally {
			setSavingTaskId(null);
		}
	};

	const buildTaskView = (task: CollectionTask) => {
		const latest = task.latest_job;
		const latestStatus = String(latest?.status || '').toUpperCase();
		const rawLatestCollector = (latest?.detail?.collector_job || null) as CollectorJobPublic | null;
		const latestCollector =
			isTerminalCollectorStatus(latestStatus) ||
			(String(rawLatestCollector?.created_by_device_id || '').trim() &&
				String(rawLatestCollector?.created_by_device_id || '').trim() !== collectorDeviceId)
				? null
				: rawLatestCollector;
		const transientProgress = taskProgress[task.task_id] || null;
		const latestStartedAt = latest?.started_at ? new Date(latest.started_at).getTime() : 0;
		const transientStartedAt = transientProgress?.createdAt || 0;
		let progress =
			transientProgress && (!latestStartedAt || transientStartedAt >= latestStartedAt)
				? transientProgress
				: latestCollector
					? { collectorJob: latestCollector, collectorJobId: latestCollector.job_id }
					: transientProgress;
		if (
			latestCollector?.job_id &&
			progress?.collectorJobId &&
			latestCollector.job_id !== progress.collectorJobId
		) {
			progress = { collectorJob: latestCollector, collectorJobId: latestCollector.job_id };
		}
		const persistedCollectorEvents = (collectionJobEventsByJobId[latest?.job_id || ''] || [])
			.map(collectorEventFromJobEvent)
			.filter(Boolean) as CollectorEvent[];
		const collectorEventsForJob = [
			...collectorEvents.filter((event) => event.job_id && event.job_id === progress?.collectorJobId),
			...persistedCollectorEvents,
		].sort((a, b) => collectorEventTimeMs(a) - collectorEventTimeMs(b));
		const newestCollectorEvent = progress?.collectorJob?.last_event || collectorEventsForJob.slice(-1)[0] || null;
		const eventWithProgress = [progress?.collectorJob?.last_event || null, ...collectorEventsForJob]
			.filter(Boolean)
			.reverse()
			.find((event) => collectorProgressCount(null, event as CollectorEvent, null)) as CollectorEvent | undefined;
		const lastProgressEvent = newestCollectorEvent;
		const scopedCollectorStatus = collectorStatusForJob(collectorStatus, progress?.collectorJobId || null);
		const resultSummary = formatCollectionResult(latest, task.latest_success_job || latestSuccessByTask.get(task.task_id) || null);
		const savedRankProgressCount = collectionProgressFromTaskSavedRows(task);
		const isTerminalHostCollectorJob = task.source_type === 'host_cdp' && isTerminalCollectorStatus(latestStatus);
		const terminalProgressCount = isTerminalHostCollectorJob ? collectionProgressFromJob(latest) : null;
		const terminalProgressMessage = isTerminalHostCollectorJob ? resultSummary.detail : null;
		const progressStatus = isTerminalHostCollectorJob
			? latestStatus
			: progress?.collectorJob?.status || lastProgressEvent?.status || (task.source_type === 'host_cdp' ? latestStatus : null);
		const progressMessage = isTerminalHostCollectorJob
			? terminalProgressMessage
			: progress?.message || (progress ? collectorProgressMessage(progress.collectorJob, lastProgressEvent, scopedCollectorStatus) : null) || terminalProgressMessage;
		const liveProgressCount =
			collectorProgressCount(progress?.collectorJob || null, lastProgressEvent, scopedCollectorStatus) ||
			(eventWithProgress ? collectorProgressCount(null, eventWithProgress, null) : null);
		const organicRankResumeBase = Number(
			progress?.collectorJob?.params?.resume_skipped_keywords ??
			latest?.detail?.collector_job?.params?.resume_skipped_keywords ??
			savedRankProgressCount?.current ??
			0,
		);
		const combinedOrganicRankProgressCount =
			savedRankProgressCount && liveProgressCount && task.task_id === 'rank_openapi'
				? formatProgressCount(organicRankResumeBase + liveProgressCount.current, savedRankProgressCount.total)
				: savedRankProgressCount;
		const reviewReplyDailyProgress = task.task_id === 'review_reply_daily_draft' ? readReviewReplyDailyProgress(latest?.detail) : null;
		const progressCount =
			combinedOrganicRankProgressCount ||
			terminalProgressCount ||
			liveProgressCount ||
			(reviewReplyDailyProgress ? formatProgressCount(reviewReplyDailyProgress.current, reviewReplyDailyProgress.total) : null);
		const isRetryProgress = isRetryIncompleteCollectorJob(progress?.collectorJob || null, lastProgressEvent || eventWithProgress || null, scopedCollectorStatus);
		const progressDisplayPrefix = reviewReplyDailyProgress ? reviewReplyDailyStageLabel(reviewReplyDailyProgress) : combinedOrganicRankProgressCount && liveProgressCount ? '수집진행' : savedRankProgressCount ? '수집완료' : isRetryProgress ? '이어받기 대상' : '수집현황';
		const collectorDateRange = formatCollectorDateRange(progress?.collectorJob || latestCollector);
		const savedDateSummary = formatSavedByDate(latest);
		const purchaseQueryBasisRows = formatPurchaseQueryBasisRows(task, latest);
		const purchaseQueryBasisPending = formatPurchaseQueryBasisPending(task);
		// 2026-12-11: 로컬(직접 수집하지 않는 환경)에서는 오늘 메뉴 동기화가 NAS와 비교한 날짜를 거짓 '누락'으로 보지 않는다.
		const pendingSyncedWithNas = accessMode === 'local' && pendingCoveredByMenuSync(task.pending_collection, task.menu_sync_receipt);
		const basePendingCollectionSummary = pendingSyncedWithNas ? null : formatPendingCollection(task);
		const pendingCollectionSummary =
			basePendingCollectionSummary && purchaseQueryBasisPending
				? `${basePendingCollectionSummary} (${purchaseQueryBasisPending})`
				: basePendingCollectionSummary;
		const confirmedEmptyCollectionSummary = formatConfirmedEmptyCollection(task);
		const hasCollectionStatusError = String(task.pending_collection?.collection_status || '').trim().toLowerCase() === 'error';
		const nonOperatingCollectionNote = formatNonOperatingCollectionNote(task);
		const isSaving = savingTaskId === task.task_id;
		const isRunning = Boolean(runningTasks[task.task_id]);
		const isCancelling = Boolean(cancellingTasks[task.task_id]);
		const isNasRuntimeTask = String(task.preferred_runtime || '') === 'nas';
		const blockedByAgentCapability = task.task_id === STORE_VISIT_TASK_ID && !isVisitPathAgentSupported;
		const canRunInCurrentAccess =
			task.runnable && (!isNasRuntimeTask || accessMode === 'local' || accessMode === 'nas') && !blockedByAgentCapability;
		const canEditScheduleInCurrentAccess = accessMode === 'local' || accessMode === 'nas';
		const runDisabledReason = !task.runnable
			? '아직 직접 실행이 연결되지 않은 작업입니다.'
			: blockedByAgentCapability
				? VISIT_PATH_UNSUPPORTED_AGENT_MESSAGE
			: !canRunInCurrentAccess
				? '접속 환경을 확인할 수 없어 NAS 작업 실행을 막았습니다.'
				: accessMode === 'local' && isNasRuntimeTask
					? '로컬 접속 기준으로 로컬 DB에 저장됩니다. 운영 NAS 설정은 NAS URL에서 별도로 관리됩니다.'
					: undefined;
		const isCollectorTask = task.source_type === 'host_cdp';
		const isCollectorActive = isCollectorTask && Boolean(progress?.collectorJobId) && !isTerminalCollectorStatus(progressStatus);
		const isRankOpenapiServerActive =
			task.task_id === 'rank_openapi' &&
			activeCollectionStatuses.has(latestStatus);
		const canCancelActiveTask = isCollectorActive || isRankOpenapiServerActive;
		const supportsRetryIncomplete = Boolean(task.supports_retry_incomplete) || task.task_id === 'ad_rank_diagnosis_cdp';
		const hasAdRankResumeTargets = task.task_id === 'ad_rank_diagnosis_cdp' && Number(adRankRetryPreview?.retry_unit_count || 0) > 0;
		const prefersResumeRun = task.task_id === 'ad_rank_diagnosis_cdp' && supportsRetryIncomplete && hasAdRankResumeTargets;
		const isReviewReplyBackfillTask = task.task_id === 'review_reply_backfill';
		const isOrganicRankTask = task.task_id === 'rank_openapi';
		const showRetryIncompleteButton = supportsRetryIncomplete && !canCancelActiveTask && (task.task_id !== 'ad_rank_diagnosis_cdp' || hasAdRankResumeTargets);
		const inlineError = formatInlineCollectionError(latest);
		const autoRetryNotice = canCancelActiveTask ? null : describeAutoRetry(task.auto_retry, kstTodayIso());
		const syncCompletion = menuSyncCompletion({
			receipt: task.menu_sync_receipt,
			latestStartedAt: latest?.started_at || null,
			active: canCancelActiveTask || (!isCollectorTask && activeCollectionStatuses.has(latestStatus)),
			hasPendingCollection: Boolean(pendingCollectionSummary),
			hasCollectionError: hasCollectionStatusError,
			dataOnlyRuntime: accessMode === 'local',
			checkedThrough: task.pending_collection?.date_to || null,
		});
		const displayResultSummary = syncCompletion
			? { tone: 'ok' as const, title: syncCompletion.title, detail: syncCompletion.detail }
			: canCancelActiveTask
			? {
				tone: 'info' as const,
				title: '진행 중',
				detail: isRankOpenapiServerActive
					? '검색/쇼핑 순위 수집이 서버에서 진행 중입니다.'
					: collectorDateRange
						? `${collectorDateRange} 데이터를 수집 중입니다. 완료 후 저장 검증을 진행합니다.`
						: 'PC 수집기가 수집 중입니다. 완료 후 저장 검증을 진행합니다.',
			}
			: resultSummary;
		const isServerSideActive = !isCollectorTask && activeCollectionStatuses.has(latestStatus);
		const unified = deriveTaskState({
			enabled: task.enabled,
			runnable: task.runnable,
			sourceType: task.source_type,
			active: canCancelActiveTask || isServerSideActive,
			queuedWithoutWorker: isCollectorActive && String(progressStatus || '').toUpperCase() === 'QUEUED' && collectorStatus?.running !== true,
			latestStatus,
			hasLatest: Boolean(latest),
			resultTone: resultSummary.tone,
			resultTitle: resultSummary.title,
			hasPendingCollection: Boolean(pendingCollectionSummary),
			hasCollectionError: hasCollectionStatusError,
			menuSyncComplete: syncCompletion?.title || null,
		});
		return {
			task,
			latest,
			progress,
			progressStatus,
			progressMessage,
			progressCount,
			progressDisplayPrefix,
			isRetryProgress,
			collectorDateRange,
			savedDateSummary,
			purchaseQueryBasisRows,
			pendingCollectionSummary,
			confirmedEmptyCollectionSummary,
			hasCollectionStatusError,
			nonOperatingCollectionNote,
			lastProgressEvent,
			isSaving,
			isRunning,
			isCancelling,
			canRunInCurrentAccess,
			canEditScheduleInCurrentAccess,
			runDisabledReason,
			isCollectorTask,
			isCollectorActive,
			isRankOpenapiServerActive,
			canCancelActiveTask,
			prefersResumeRun,
			isReviewReplyBackfillTask,
			isOrganicRankTask,
			showRetryIncompleteButton,
			inlineError,
			autoRetryNotice,
			displayResultSummary,
			unified,
		};
	};
	const taskViews = tasks.map(buildTaskView);
	const collectorTaskViews = taskViews.filter((view) => view.task.source_type !== 'manual_import');
	const manualTaskViews = taskViews.filter((view) => view.task.source_type === 'manual_import');
	const dashboardInputs = new Map<string, DashboardTaskInput>(
		taskViews.map((view) => [
			view.task.task_id,
			{
				taskId: view.task.task_id,
				label: view.task.label,
				runtime: dashboardRuntime(view.task.source_type, view.task.preferred_runtime),
				state: view.unified.state,
				reason: view.unified.reason,
				hasTodaySuccess: Boolean(view.task.latest_success_job) || view.unified.reason === MENU_SYNC_COMPLETE_TITLE || view.unified.reason === DATA_PRESENT_COMPLETE_TITLE,
			},
		]),
	);
	const collectionDashboard = summarizeCollectionDashboard([...dashboardInputs.values()]);
	const visibleCollectorTaskViews = dashboardFilter
		? collectorTaskViews.filter((view) => {
				const input = dashboardInputs.get(view.task.task_id);
				return Boolean(input) && dashboardBucket(input as DashboardTaskInput) === dashboardFilter;
			})
		: collectorTaskViews;
	const activeWorkerJobId = String(collectorStatus?.jobId || '').trim();
	const activeWorkerTaskView = activeWorkerJobId ? taskViews.find((view) => String(view.progress?.collectorJobId || '') === activeWorkerJobId) || null : null;
	const activeWorkerProgress = collectorOverview.workerActive ? collectorProgressCount(null, null, collectorStatus) : null;
	const taskLabelById = new Map(tasks.map((t) => [t.task_id, t.label] as const));
	const collectorSubline = collectorOverview.workerActive
		? [
				activeWorkerTaskView?.task.label || '',
				activeWorkerProgress ? formatProgressDisplay(activeWorkerProgress, '수집현황') : '수집현황 확인중/전체미확인',
			]
				.filter(Boolean)
				.join(' · ')
		: '';

	return (
		<div style={{ display: 'grid', gap: 16 }}>
			<div className="card" style={{ display: 'grid', gap: 10 }}>
				<div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
					<div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
						<div className="card-title">데이터 수집</div>
						<span style={badgeStyle(accessMode === 'local' ? 'warn' : accessMode === 'nas' ? 'ok' : 'danger')} title={accessModeLabel}>
							{accessMode === 'local' ? '로컬 DB에 저장' : accessMode === 'nas' ? 'NAS DB에 저장' : '접속 환경 확인 불가'}
						</span>
					</div>
				</div>
				<div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', fontSize: 12, color: TEXT_SECONDARY }} data-testid="collection-type-counts">
					<span>유형별 등록</span>
					<span>전체 {summary.total}</span>
					<span>API {summary.api}</span>
					<span>CDP {summary.cdp}</span>
					<span>배치 {summary.batch}</span>
					<span>수동 업로드 {summary.manual}</span>
				</div>
				{accessMode === 'unknown' ? <div style={alertStyle('warn')}>접속 환경을 판별하지 못해 NAS 작업 실행이 제한될 수 있습니다.</div> : null}
			</div>

			<div className="card" style={{ display: 'grid', gap: 14 }} data-testid="pc-collector-status">
				<div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
					<div style={{ display: 'grid', gap: 8 }}>
						<div className="card-title">PC 수집기 운영 상태</div>
						<div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
							<StateBadge state={collectorOverview.state} reason={collectorOverview.reason} large />
							{collectorSubline ? <span style={{ fontSize: 13, fontWeight: 700, color: '#cbd5e1' }}>{collectorSubline}</span> : null}
						</div>
					</div>
					<button type="button" className="btn-ghost" onClick={() => void refreshStatusOnly()} disabled={statusRefreshing}>
						{statusRefreshing ? '확인 중' : '상태 확인'}
					</button>
				</div>

				<div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', gap: 8 }}>
					<IndicatorCell title="Host Agent" value={collectorOverview.agent} testId="indicator-agent">
						<div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
							<button
								type="button"
								className={!isHostAgentReachable && collectorOverview.action === 'agent_start' ? 'btn-primary' : 'btn-ghost'}
								onClick={() => void checkOrRestartHostAgent()}
								disabled={collectorBusy || !collectorStatus || isHostAgentReachable}
								style={cardButtonStyle(collectorBusy || !collectorStatus || isHostAgentReachable)}
							>
								시작
							</button>
							<button type="button" className="btn-ghost" onClick={handleStopHostAgent} disabled={!hostAgentStopEnabled} style={cardButtonStyle(!hostAgentStopEnabled)}>
								중지
							</button>
							{!isHostAgentReachable && collectorStatus && hostAgentStartDownload ? (
								<a
									className="btn-ghost"
									href={hostAgentLauncherDisabled ? undefined : hostAgentStartDownload.path}
									download={hostAgentLauncherDisabled ? undefined : hostAgentStartDownload.downloadName}
									aria-disabled={hostAgentLauncherDisabled}
									style={hostAgentLauncherDisabled ? disabledActionStyle : undefined}
									title={hostAgentLauncherTitle}
								>
									실행기 다운로드
								</a>
							) : null}
						</div>
					</IndicatorCell>
					<IndicatorCell title="Worker" value={collectorOverview.worker} testId="indicator-worker">
						<div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
							<button
								type="button"
								className={backgroundStartDisabled ? 'btn-ghost' : 'btn-primary'}
								onClick={() => void startCollector()}
								disabled={backgroundStartDisabled}
								style={cardButtonStyle(backgroundStartDisabled)}
							>
								시작
							</button>
							<button type="button" className="btn-ghost" onClick={handleStopCollector} disabled={!stopCollectorEnabled} style={cardButtonStyle(!stopCollectorEnabled)}>
								중지
							</button>
						</div>
					</IndicatorCell>
					<IndicatorCell title="서버 연결" value={collectorOverview.server} testId="indicator-server" />
					<IndicatorCell title="버전" value={versionCheck.indicator} testId="indicator-version">
						<VersionRows check={versionCheck} />
						{versionCheck.state === 'mismatched' ? <span style={{ fontSize: 12, fontWeight: 800, color: TONE_COLORS.warn.fg }}>업데이트 필요</span> : null}
						{isHostAgentReachable && (!isCollectorAgentLatest || !isCollectorWorkerLatest) ? (
							<div>
								<button type="button" className="btn-primary" onClick={() => void upgradeHostAgent()} disabled={collectorBusy}>
									{collectorAutoUpdating ? '업데이트 중' : '업데이트'}
								</button>
							</div>
						) : null}
					</IndicatorCell>
				</div>

				<div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', fontSize: 12, color: TEXT_SECONDARY }}>
					<span>마지막 Worker 갱신 {collectorStatus?.running && collectorStatus.updated_at ? shortDateTime(collectorStatus.updated_at) : '-'}</span>
					<span>Agent 응답 {isHostAgentReachable && collectorStatus?.healthTime ? shortDateTime(collectorStatus.healthTime) : '-'}</span>
				</div>

				{collectorOverview.action ? (
					<div style={alertStyle(UNIFIED_STATE_TONE[collectorOverview.state] === 'muted' ? 'warn' : UNIFIED_STATE_TONE[collectorOverview.state])}>
						{collectorActionHint[collectorOverview.action]}
					</div>
				) : null}

				<details>
					<summary style={detailsSummaryStyle}>도움말 · 설치 파일</summary>
					<div style={{ display: 'grid', gap: 10, marginTop: 10, padding: 12, borderRadius: 10, border: SUBTLE_BORDER, fontSize: 13, color: '#cbd5e1', lineHeight: 1.6 }}>
						<div>
							PC 수집기는 로그인·브라우저가 필요한 수집 작업을 이 PC에서 자동으로 처리합니다. NAS에서 가능한 작업은 NAS가 직접 실행합니다.
							<br />
							Host Agent(실행기)와 Worker(백그라운드 수집)가 모두 정상이어야 예약된 PC 작업이 실행됩니다.
							<br />
							로그인 세션은 Host Agent의 기본 CDP Chrome 창에 유지되며, 계정별 프로필 선택은 사용하지 않습니다.
						</div>
						<div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
							{hostSetupDownloads.map((d) => (
								<a key={d.path} className="btn-ghost" href={d.path} download={d.downloadName}>
									{d.label}
								</a>
							))}
						</div>
					</div>
				</details>

				<details data-testid="pc-collector-diagnostics">
					<summary style={detailsSummaryStyle}>상세 진단</summary>
					<div style={{ display: 'grid', gap: 12, marginTop: 10, padding: 12, borderRadius: 10, border: SUBTLE_BORDER, background: 'rgba(15, 23, 42, 0.45)' }}>
						<div style={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', gap: '4px 14px', fontSize: 12, color: '#cbd5e1' }}>
							<span style={{ color: TEXT_SECONDARY }}>Web 요구 Agent</span>
							<span>No. {REQUIRED_HOST_AGENT_MANAGE_NO} · {REQUIRED_HOST_AGENT_VERSION}</span>
							<span style={{ color: TEXT_SECONDARY }}>실행 Agent</span>
							<span>No. {collectorAgentManageNo || '미확인'} · {collectorAgentVersion || '미확인'}</span>
							<span style={{ color: TEXT_SECONDARY }}>실행 Worker</span>
							<span>{collectorStatus?.running ? `No. ${collectorWorkerManageNo || '미확인'} · ${collectorWorkerVersion || '미확인'}` : '중지'}</span>
							<span style={{ color: TEXT_SECONDARY }}>Worker 상태 코드</span>
							<span>
								{collectorStatus?.state || '-'}
								{collectorStatus?.jobId ? ` · job ${collectorStatus.jobId}` : ''}
								{collectorStatus?.reason ? ` · ${collectorStatus.reason}` : ''}
								{collectorStatus?.attempt ? ` · ${collectorStatus.attempt}회차` : ''}
							</span>
							{collectorStatus?.error ? (
								<>
									<span style={{ color: TEXT_SECONDARY }}>최근 오류</span>
									<span style={{ overflowWrap: 'anywhere' }}>{formatCollectorNote(collectorStatus.error, 240)}</span>
								</>
							) : null}
							<span style={{ color: TEXT_SECONDARY }}>연결 API</span>
							<span style={{ overflowWrap: 'anywhere' }}>
								현재 {collectorApiBaseUrl || '미확인'} · 필요 {expectedCollectorApiBaseUrl}
							</span>
							<span style={{ color: TEXT_SECONDARY }}>Worker Device</span>
							<span style={{ overflowWrap: 'anywhere' }}>
								현재 {collectorStatusDeviceId || '미확인'} · 필요 {collectorWorkerDeviceId}
							</span>
							<span style={{ color: TEXT_SECONDARY }}>CDP 경로</span>
							<span style={{ overflowWrap: 'anywhere' }}>
								{collectorStatus?.chromeUserDataDir ? `${collectorStatus.chromeUserDataDir} · ${collectorStatus?.chromeProfileDir || 'Default'}` : '기본 CDP 프로필'}
							</span>
							<span style={{ color: TEXT_SECONDARY }}>Agent 주소</span>
							<span>{HOST_AGENT_LOCAL_ORIGIN}</span>
							<span style={{ color: TEXT_SECONDARY }}>시각</span>
							<span>
								{collectorStatus?.healthTime ? `Agent health ${collectorStatus.healthTime}` : 'Agent health -'}
								{collectorStatus?.updated_at ? ` · Worker 갱신 ${collectorStatus.updated_at}` : ''}
								{collectorStatus?.checkedAt ? ` · UI 확인 ${collectorStatus.checkedAt}` : ''}
							</span>
						</div>
						<div style={{ display: 'grid', gap: 6 }}>
							<div style={{ fontSize: 12, fontWeight: 800, color: TEXT_SECONDARY }}>최근 Collector 이벤트 (서버 heartbeat는 5분 주기)</div>
							{collectorEvents.length === 0 ? <div style={{ fontSize: 12, color: TEXT_SECONDARY }}>이벤트 없음</div> : null}
							{collectorEvents.slice(-5).reverse().map((event, idx) => (
								<div key={`${event.time || ''}-${event.device_id || ''}-${idx}`} style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12, color: '#cbd5e1', flexWrap: 'wrap' }}>
									<span style={badgeStyle(statusTone(event.status))}>{jobStatusLabel(event.status || 'INFO')}</span>
									<span style={{ color: TEXT_SECONDARY }}>{event.device_id || 'unknown'}</span>
									<span style={{ flex: '1 1 240px', minWidth: 0, overflowWrap: 'anywhere' }}>{formatCollectorNote(event.note, 240)}</span>
									<span style={{ color: TEXT_SECONDARY, whiteSpace: 'nowrap' }}>{event.time ? new Date(event.time).toLocaleString() : '-'}</span>
								</div>
							))}
						</div>
					</div>
				</details>
			</div>

			{error ? <div style={alertStyle('danger')}>{error}</div> : null}

			<div className="card" style={{ display: 'grid', gap: 12 }}>
				<div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
					<div className="card-title">수집 작업</div>
					<button type="button" className="btn-ghost" onClick={() => void load()} disabled={loading}>
						{loading ? '새로고침 중' : '새로고침'}
					</button>
				</div>
				<CollectionDashboardPanel dashboard={collectionDashboard} filter={dashboardFilter} onFilter={setDashboardFilter} />
				<div style={{ display: 'grid', gap: 10 }}>
					{dashboardFilter && visibleCollectorTaskViews.length === 0 ? (
						<div style={{ fontSize: 13, color: TEXT_SECONDARY }}>{DASHBOARD_BUCKET_LABEL[dashboardFilter]}에 해당하는 수집 작업이 없습니다.</div>
					) : null}
					{visibleCollectorTaskViews.map((view) => {
						const {
							task,
							latest,
							progress,
							progressStatus,
							progressMessage,
							progressCount,
							progressDisplayPrefix,
							isRetryProgress,
							collectorDateRange,
							savedDateSummary,
							purchaseQueryBasisRows,
							pendingCollectionSummary,
							confirmedEmptyCollectionSummary,
							hasCollectionStatusError,
							nonOperatingCollectionNote,
							lastProgressEvent,
							isSaving,
							isRunning,
							isCancelling,
							canRunInCurrentAccess,
							canEditScheduleInCurrentAccess,
							runDisabledReason,
							isCollectorTask,
							isCollectorActive,
							isRankOpenapiServerActive,
							canCancelActiveTask,
							prefersResumeRun,
							isReviewReplyBackfillTask,
							isOrganicRankTask,
							showRetryIncompleteButton,
							inlineError,
							autoRetryNotice,
							displayResultSummary,
							unified,
						} = view;
						return (
							<div
								key={task.task_id}
								data-testid="collection-task-card"
								data-task-id={task.task_id}
								style={{
									border: '1px solid rgba(148, 163, 184, 0.24)',
									borderLeft: `4px solid ${TONE_COLORS[UNIFIED_STATE_TONE[unified.state]].dot}`,
									borderRadius: 12,
									padding: 14,
									display: 'grid',
									gap: 10,
									background: 'rgba(15, 23, 42, 0.72)',
									color: '#e5e7eb',
								}}
							>
								<div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
									<div>
										<div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, position: 'relative' }}>
											<span style={{ fontWeight: 900, color: '#f8fafc' }}>{task.label}</span>
											{task.description ? (
												<span
													role="button"
													tabIndex={0}
													aria-label={`${task.label} 설명`}
													onMouseEnter={() => setHoveredDescriptionTaskId(task.task_id)}
													onMouseLeave={() => setHoveredDescriptionTaskId((current) => (current === task.task_id ? null : current))}
													onFocus={() => setHoveredDescriptionTaskId(task.task_id)}
													onBlur={() => setHoveredDescriptionTaskId((current) => (current === task.task_id ? null : current))}
													style={{
														width: 16,
														height: 16,
														borderRadius: 999,
														display: 'inline-flex',
														alignItems: 'center',
														justifyContent: 'center',
														border: '1px solid rgba(203, 213, 225, 0.75)',
														color: '#cbd5e1',
														fontSize: 11,
														fontWeight: 900,
														cursor: 'help',
														lineHeight: 1,
													}}
												>
													!
													{hoveredDescriptionTaskId === task.task_id ? (
														<span
															style={{
																position: 'absolute',
																left: '100%',
																top: '50%',
																transform: 'translate(8px, -50%)',
																zIndex: 20,
																width: 360,
																maxWidth: 'min(360px, 70vw)',
																padding: '9px 10px',
																borderRadius: 10,
																background: '#0f172a',
																border: '1px solid rgba(148, 163, 184, 0.45)',
																boxShadow: '0 12px 28px rgba(0, 0, 0, 0.35)',
																color: '#e5e7eb',
																fontSize: 12,
																fontWeight: 700,
																lineHeight: 1.5,
																whiteSpace: 'normal',
															}}
														>
															{task.description}
														</span>
													) : null}
												</span>
											) : null}
										</div>
									</div>
									<div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
										<span style={badgeStyle(accessMode === 'nas' ? 'ok' : accessMode === 'local' ? 'warn' : 'danger')} title={accessModeLabel}>
											{environmentLabel[accessMode]}
										</span>
										<span style={badgeStyle('muted')} title={task.source_type}>
											{sourceLabel[task.source_type] || task.source_type || '방식 미정'}
										</span>
										<StateBadge state={unified.state} reason={unified.reason} />
									</div>
								</div>

								<div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'baseline', fontSize: 13, lineHeight: 1.5 }}>
									{canCancelActiveTask || unified.state === 'running' ? (
										<span style={badgeStyle('info')}>
											{progressCount ? formatProgressDisplay(progressCount, progressDisplayPrefix) : '수집현황 확인중/전체미확인'}
										</span>
									) : null}
									<span style={{ flex: '1 1 420px', minWidth: 0, color: '#cbd5e1', overflowWrap: 'anywhere' }}>
										{!latest && !canCancelActiveTask ? '오늘 실행 기록 없음' : displayResultSummary.detail || displayResultSummary.title}
									</span>
									<span style={{ color: TEXT_SECONDARY, fontSize: 12, whiteSpace: 'nowrap' }}>
										{latest?.started_at ? `마지막 실행 ${shortDateTime(latest.started_at)}` : '오늘 실행 없음'}
									</span>
								</div>
								{inlineError ? <div style={{ fontSize: 12, color: '#fca5a5', overflowWrap: 'anywhere' }}>{inlineError}</div> : null}
								{autoRetryNotice ? (
									<div
										data-testid={`auto-retry-${task.task_id}`}
										style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap', fontSize: 12, lineHeight: 1.5 }}
									>
										<span style={badgeStyle(autoRetryNotice.tone)}>{autoRetryNotice.title}</span>
										<span
											style={{
												color: { info: '#93c5fd', warn: '#fcd34d', danger: '#fca5a5', ok: '#86efac' }[autoRetryNotice.tone],
												overflowWrap: 'anywhere',
											}}
										>
											{autoRetryNotice.detail}
										</span>
									</div>
								) : null}
								{pendingCollectionSummary && !canCancelActiveTask ? (
									<div style={{ fontSize: 12, color: hasCollectionStatusError ? '#fca5a5' : '#fcd34d', lineHeight: 1.5 }}>
										{hasCollectionStatusError ? '수집현황 오류' : '추가 수집 필요 날짜'}: {pendingCollectionSummary}
									</div>
								) : null}
								{confirmedEmptyCollectionSummary && !canCancelActiveTask ? (
									<div style={{ fontSize: 12, color: '#93c5fd', lineHeight: 1.5 }}>
										데이터 없음 확인: {confirmedEmptyCollectionSummary}
									</div>
								) : null}
								{isCollectorTask && canCancelActiveTask && collectorStatus?.running !== true ? (
									<div style={{ fontSize: 12, color: '#fca5a5' }}>Worker가 중지되어 있어 이 작업이 진행되지 않습니다. 상단에서 Worker를 시작하세요.</div>
								) : null}

								<div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
									<label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13, color: '#e5e7eb', fontWeight: 800 }}>
										<input
											type="checkbox"
											checked={task.enabled}
											disabled={isSaving}
											onChange={(e) => void saveSchedule(task, { enabled: e.target.checked })}
										/>
										작업 활성화
									</label>
									<label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13, color: '#e5e7eb', fontWeight: 800 }}>
										<input
											type="checkbox"
											checked={task.schedule_enabled}
											disabled={
												isSaving ||
												!task.runnable ||
												!canEditScheduleInCurrentAccess ||
												(task.task_id === STORE_VISIT_TASK_ID && !isVisitPathAgentSupported && !task.schedule_enabled)
											}
											onChange={(e) => void saveSchedule(task, { schedule_enabled: e.target.checked })}
										/>
										매일 자동 실행
									</label>
									<input
										className="input"
										type="time"
										value={task.schedule_time || ''}
										disabled={isSaving || !task.runnable || !canEditScheduleInCurrentAccess}
										style={{ width: 150, minWidth: 150, flex: '0 0 150px' }}
										onChange={(e) => void saveSchedule(task, { schedule_time: e.target.value })}
									/>
									<button
										type="button"
										className={canCancelActiveTask ? 'btn-ghost' : 'btn-primary'}
										disabled={canCancelActiveTask ? isCancelling : !canRunInCurrentAccess || isRunning}
										onClick={() => {
											if (isCollectorActive) {
												void cancelCollectorTask(task, progress);
											} else if (isRankOpenapiServerActive) {
												void cancelRankOpenapiTask(task);
											} else {
												void runTask(task, { retryIncomplete: prefersResumeRun });
											}
										}}
										style={{
											flex: '0 0 auto',
											whiteSpace: 'nowrap',
											...(canCancelActiveTask ? { borderColor: 'rgba(248, 113, 113, 0.55)', color: '#fecaca' } : {}),
										}}
										title={canCancelActiveTask ? '현재 수집 작업을 중단합니다.' : runDisabledReason}
									>
										{canCancelActiveTask
											? isCancelling
												? '중단 중'
												: '작업 중단'
											: isRunning
												? '실행 중'
												: prefersResumeRun
													? '이어서 수집'
													: isReviewReplyBackfillTask
														? '이어서 수집'
													: isOrganicRankTask
														? '새로 시작'
													: task.source_type === 'host_cdp'
														? 'Collector 작업 생성'
														: '지금 실행'}
									</button>
									{showRetryIncompleteButton ? (
										<button
											type="button"
											className="btn-ghost"
											disabled={!canRunInCurrentAccess || isRunning}
											onClick={() => void runTask(task, isReviewReplyBackfillTask ? { force: true } : { retryIncomplete: !prefersResumeRun })}
											style={{ flex: '0 0 auto', whiteSpace: 'nowrap' }}
											title={
												task.task_id === STORE_VISIT_TASK_ID
													? '최근 60일 중 DB에 저장되지 않은 날짜(실패·누락)만 연속 구간으로 묶어 수집합니다. 저장된 날짜는 다시 받지 않습니다.'
													:
												isReviewReplyBackfillTask
													? '기존 답글 본문 보강 상태를 초기화하고 답글 있음 대상 전체를 처음부터 다시 수집합니다.'
													:
												isOrganicRankTask
													? '저장된 당일 오가닉 순위 데이터를 유지하고, 아직 저장되지 않은 keyword×상품 조합만 이어서 수집합니다.'
													: prefersResumeRun
													? '기존 정상 저장 데이터도 다시 지나가며 전체 조건을 처음부터 재수집합니다.'
													: '누락(missing) 또는 조회실패(failed) 셀만 다시 수집합니다. 전체 재수집이 아닙니다.'
											}
										>
											{task.task_id === STORE_VISIT_TASK_ID ? '누락 날짜만 수집' : isReviewReplyBackfillTask ? '새로 수집' : isOrganicRankTask ? '이어서 시작' : prefersResumeRun ? '처음부터 재수집' : '누락/실패만 재시도'}
										</button>
									) : null}
								</div>
								{task.task_id === 'purchase_keywords' ? (() => {
									const maxYmd = purchaseQueryLatestCollectableYmd();
									const rangeProblem =
										!purchaseQueryRange.from || !purchaseQueryRange.to
											? '수집 기간을 선택하세요.'
											: purchaseQueryRange.from > purchaseQueryRange.to
											? '시작일이 종료일보다 늦습니다.'
											: purchaseQueryRange.to > maxYmd
											? `구매키워드 검색어 성과는 ${maxYmd}까지 수집할 수 있습니다.`
											: null;
									const basisViews = purchaseQueryBasisViews(task);
									return (
										<div
											data-testid="purchase-query-collect-panel"
											style={{
												display: 'grid',
												gap: 8,
												padding: '10px 12px',
												borderRadius: 8,
												border: '1px solid rgba(148, 163, 184, 0.25)',
											}}
										>
											{basisViews.length ? (
												<div data-testid="purchase-query-basis-status" style={{ display: 'grid', gap: 6 }}>
													{basisViews.map((b) => (
														<div
															key={b.table}
															data-testid="purchase-query-basis-line"
															data-basis-table={b.table}
															style={{
																display: 'flex',
																gap: 10,
																alignItems: 'center',
																flexWrap: 'wrap',
																fontSize: 12,
																lineHeight: 1.5,
																padding: '6px 10px',
																borderRadius: 8,
																background: 'rgba(15, 23, 42, 0.55)',
																border: SUBTLE_BORDER,
															}}
														>
															<span style={{ minWidth: 108, fontSize: 13, fontWeight: 900, color: '#f8fafc' }}>{b.label}</span>
															<span style={badgeStyle(b.tone)}>{b.state}</span>
															<span style={{ color: TEXT_SECONDARY }}>DB 보유 기간: {b.stored}</span>
															<span style={{ color: (b.neededDays || 0) > 0 ? '#fcd34d' : TEXT_SECONDARY }}>추가 수집 필요: {b.needed}</span>
															{b.beforeWindow ? <span style={{ color: '#fca5a5' }}>이전 기간 미보유: {b.beforeWindow}</span> : null}
															<span style={{ color: '#cbd5e1' }}>마지막 자동 수집: {b.lastAuto}</span>
															{b.upload ? <span style={{ color: '#cbd5e1' }}>엑셀·수동 업로드: {b.upload}</span> : null}
														</div>
													))}
													{formatPurchaseQueryNextTarget(basisViews) ? (
														<div data-testid="purchase-query-next-target" style={{ fontSize: 12, fontWeight: 800, color: '#e5e7eb', padding: '0 4px' }}>
															다음 수집 대상: {formatPurchaseQueryNextTarget(basisViews)}
														</div>
													) : null}
												</div>
											) : null}
											<div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 13, color: '#e5e7eb', fontWeight: 800 }}>
												<span style={{ minWidth: 72 }}>수집 기간</span>
												<input
													className="input"
													type="date"
													data-testid="purchase-query-from"
													value={purchaseQueryRange.from}
													max={maxYmd}
													onChange={(e) => setPurchaseQueryRange((r) => ({ ...r, from: e.target.value }))}
													style={{ width: 160 }}
												/>
												<span>~</span>
												<input
													className="input"
													type="date"
													data-testid="purchase-query-to"
													value={purchaseQueryRange.to}
													max={maxYmd}
													onChange={(e) => setPurchaseQueryRange((r) => ({ ...r, to: e.target.value }))}
													style={{ width: 160 }}
												/>
												<button
													type="button"
													className="btn-primary"
													data-testid="purchase-query-run-range"
													disabled={Boolean(rangeProblem) || !canRunInCurrentAccess || isRunning || canCancelActiveTask}
													onClick={() => void runTask(task, { dateFrom: purchaseQueryRange.from, dateTo: purchaseQueryRange.to })}
													title={rangeProblem || '저장 완료 날짜를 제외하고 누락 날짜만 Collector 작업으로 생성합니다.'}
												>
													기간 수집
												</button>
												<span style={{ fontSize: 12, color: '#86efac', fontWeight: 900 }}>누락 날짜만 수집(고정)</span>
											</div>
											<div style={{ fontSize: 12, color: rangeProblem ? '#fcd34d' : '#94a3b8', lineHeight: 1.5 }}>
												{rangeProblem || '검색어/경로와 검색어/채널상품은 날짜마다 따로 확인해 비어 있는 기준만 받습니다. 비어 있는 날짜가 이어지면 최대 60일씩 묶어 한 번에 받습니다. 이미 저장된 기준은 다시 받지 않고, 한 기준이 실패해도 다른 기준은 계속 받습니다. 스마트스토어 화면에서 아직 비활성일 수 있는 최근 날짜는 제외합니다.'}
											</div>
										</div>
									);
								})() : null}
								{task.task_id === STORE_VISIT_TASK_ID ? (() => {
									const maxYmd = yesterdayYmd();
									const problem = storeVisitRangeProblem(visitRange.from, visitRange.to, maxYmd);
									const days = problem ? 0 : ymdDays(visitRange.from, visitRange.to);
									const chunks = days ? Math.ceil(days / STORE_VISIT_CHUNK_DAYS) : 0;
									return (
										<div
											data-testid="store-visit-collect-panel"
											style={{
												display: 'grid',
												gap: 8,
												padding: '10px 12px',
												borderRadius: 8,
												border: visitQuery ? '1px solid rgba(96, 165, 250, 0.6)' : '1px solid rgba(148, 163, 184, 0.25)',
											}}
										>
											<div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 13, color: '#e5e7eb', fontWeight: 800 }}>
												<span style={{ minWidth: 72 }}>수집 기간</span>
												<input
													className="input"
													type="date"
													data-testid="store-visit-from"
													value={visitRange.from}
													max={maxYmd}
													onChange={(e) => setVisitRange((r) => ({ ...r, from: e.target.value }))}
													style={{ width: 160 }}
												/>
												<span>~</span>
												<input
													className="input"
													type="date"
													data-testid="store-visit-to"
													value={visitRange.to}
													max={maxYmd}
													onChange={(e) => setVisitRange((r) => ({ ...r, to: e.target.value }))}
													style={{ width: 160 }}
												/>
												<button
													type="button"
													className="btn-primary"
													data-testid="store-visit-run-range"
													disabled={Boolean(problem) || !canRunInCurrentAccess || isRunning || canCancelActiveTask}
													onClick={() => void runTask(task, { dateFrom: visitRange.from, dateTo: visitRange.to })}
													title={problem || runDisabledReason}
												>
													기간 수집
												</button>
												<button type="button" className="btn-ghost" data-testid="store-visit-open-analysis" onClick={() => navigate('/analytics/sales/store-visit')}>
													방문 분석 보기
												</button>
											</div>
											<div style={{ fontSize: 12, color: problem ? '#fcd34d' : '#94a3b8', lineHeight: 1.5 }}>
												{problem
													? problem
													: `${days}일 · 판매자센터 한도(60일)에 맞춰 ${chunks}개 구간으로 나눠 순서대로 받습니다. 이미 저장된 날짜는 같은 날짜 데이터를 통째로 교체하므로 중복되지 않습니다.`}
											</div>
											<div style={{ fontSize: 12, color: '#94a3b8', lineHeight: 1.5 }}>
												매일 자동 실행은 기본 꺼짐입니다. 켜면 설정 시각에 최근 7일 중 저장되지 않은 날짜(보통 어제)만 수집합니다. 첫 수집이 성공해도 자동 실행은 켜지지 않습니다. 로그인이 풀려 있으면 PC 수집기의 Chrome 창에서 로그인할 때까지 대기합니다.
											</div>
										</div>
									);
								})() : null}
								{task.task_id === 'review_reply_daily_draft' && task.automation_config ? (
									<div
										data-testid="review-reply-automation-config"
										style={{ display: 'grid', gap: 8, padding: '10px 12px', border: '1px solid rgba(148, 163, 184, 0.25)', borderRadius: 8 }}
									>
										<div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap', fontSize: 13, color: '#e5e7eb', fontWeight: 800 }}>
											<span style={{ minWidth: 96 }}>답글 스타일</span>
											{REVIEW_REPLY_STYLE_LEVELS.map((level) => (
												<button
													key={level}
													type="button"
													className={task.automation_config?.style_level === level ? 'btn-primary' : 'btn-ghost'}
													disabled={isSaving}
													onClick={() => void saveAutomationConfig(task, { style_level: level })}
												>
													{`${level}단계`}
												</button>
											))}
										</div>
										<div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', fontSize: 13, color: '#e5e7eb', fontWeight: 800 }}>
											<span style={{ minWidth: 96 }}>초안 대상 평점</span>
											{REVIEW_REPLY_TARGET_RATINGS.map((rating) => {
												const ratings = task.automation_config?.target_ratings || [];
												const checked = ratings.includes(rating);
												return (
													<label key={rating} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
														<input
															type="checkbox"
															checked={checked}
															disabled={isSaving}
															onChange={() =>
																void saveAutomationConfig(task, {
																	target_ratings: checked ? ratings.filter((one) => one !== rating) : [...ratings, rating],
																})
															}
														/>
														{`${rating}점`}
													</label>
												);
											})}
										</div>
										<div style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap', fontSize: 13, color: '#e5e7eb', fontWeight: 800 }}>
											<label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
												<input
													type="checkbox"
													checked={Boolean(task.automation_config?.auto_approve)}
													disabled={isSaving}
													onChange={(e) => void saveAutomationConfig(task, { auto_approve: e.target.checked })}
												/>
												자동 승인
											</label>
											<label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
												<input
													type="checkbox"
													checked={Boolean(task.automation_config?.auto_post)}
													disabled={isSaving}
													onChange={(e) => void saveAutomationConfig(task, { auto_post: e.target.checked })}
												/>
												자동 게시
											</label>
										</div>
										<div
											data-testid="review-reply-run-scope"
											style={{ fontSize: 13, fontWeight: 800, color: task.automation_config.auto_post ? '#fca5a5' : '#86efac' }}
										>
											{task.automation_config.auto_post
												? '지금 실행: 이번 실행은 조건을 충족하는 답글을 자동 승인하고 판매자센터에 실제 게시할 수 있습니다.'
												: task.automation_config.auto_approve
													? '지금 실행: AI 초안을 생성하고 조건을 충족하는 답글을 자동 승인합니다. 판매자센터 게시는 실행하지 않습니다.'
													: '지금 실행: AI 초안만 생성합니다. 자동 승인과 게시는 실행하지 않습니다.'}
										</div>
										<div style={{ fontSize: 12, color: '#94a3b8', lineHeight: 1.5 }}>
											평점 선택은 초안 생성 대상만 정합니다. 자동 승인·게시는 4~5점·비민감·품질 PASS 답글에만 적용되며, 1~3점과 민감 리뷰는 설정과 관계없이 관리자 검토로 남습니다. 자동 게시는 자동 승인된 답글만 대상으로 하며, 게시 직전 판매자센터에서 기존 답글을 다시 확인합니다.
										</div>
									</div>
								) : null}
								{runDisabledReason && !canRunInCurrentAccess ? <div style={{ fontSize: 12, color: '#fcd34d' }}>{runDisabledReason}</div> : null}

								<details>
									<summary style={{ ...detailsSummaryStyle, fontSize: 12 }}>자세히</summary>
									<div style={{ display: 'grid', gap: 5, marginTop: 8, padding: 10, borderRadius: 10, border: SUBTLE_BORDER, fontSize: 12, lineHeight: 1.5, color: '#cbd5e1' }}>
										<div>
											최근 결과: {displayResultSummary.title}
											{latest?.started_at ? ` · ${new Date(latest.started_at).toLocaleString()}` : ''}
											{latest?.status ? ` · ${jobStatusLabel(latest.status)}` : ''}
										</div>
										<div style={{ color: TEXT_SECONDARY }}>
											실행 환경: {environmentLabel[accessMode]} · 수집 방식: {sourceLabel[task.source_type] || task.source_type}
											{task.schedule_enabled && task.schedule_time ? ` · 매일 ${task.schedule_time} 자동 실행` : ' · 자동 실행 꺼짐'}
										</div>
										{runDisabledReason && canRunInCurrentAccess ? <div style={{ color: TEXT_SECONDARY }}>{runDisabledReason}</div> : null}
										{isCollectorTask ? (
											<>
												<div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
													<span>PC 작업 상태</span>
													<span style={badgeStyle(statusTone(progressStatus))}>{jobStatusLabel(progressStatus)}</span>
													{progressCount ? <span>{formatProgressDisplay(progressCount, progressDisplayPrefix)}</span> : null}
													{progress?.collectorJobId ? <span style={{ color: TEXT_SECONDARY }}>job: {progress.collectorJobId}</span> : null}
													{progress?.collectorJob?.claimed_by ? <span style={{ color: TEXT_SECONDARY }}>PC: {progress.collectorJob.claimed_by}</span> : null}
													{progress?.collectorJob?.created_by_device_id ? <span style={{ color: TEXT_SECONDARY }}>생성 PC: {progress.collectorJob.created_by_device_id}</span> : null}
												</div>
												{progressMessage ? <div style={{ overflowWrap: 'anywhere' }}>{progressMessage}</div> : null}
												{isRetryProgress ? (
													<div style={{ color: '#fcd34d' }}>이어받기: 이미 정상 저장된 조건을 제외하고 누락/실패 조건만 새 작업으로 다시 수집합니다.</div>
												) : null}
												{lastProgressEvent ? (
													<div style={{ color: TEXT_SECONDARY, overflowWrap: 'anywhere' }}>
														마지막 이벤트: {jobStatusLabel(lastProgressEvent.status || '-')} · {formatCollectorNote(lastProgressEvent.note, 240)} ·{' '}
														{lastProgressEvent.time ? new Date(lastProgressEvent.time).toLocaleString() : '-'}
													</div>
												) : null}
												{progress?.collectorJob?.error && isTerminalCollectorStatus(progress.collectorJob.status) ? (
													<div style={{ color: '#fca5a5', overflowWrap: 'anywhere' }}>오류: {progress.collectorJob.error}</div>
												) : null}
											</>
										) : null}
										{collectorDateRange ? <div style={{ color: '#93c5fd' }}>수집 대상 날짜: {collectorDateRange}</div> : null}
										{savedDateSummary ? <div style={{ color: '#86efac' }}>저장 완료 날짜: {savedDateSummary}</div> : null}
										{purchaseQueryBasisRows ? (
											<div data-testid="purchase-query-basis-rows" style={{ color: '#86efac' }}>
												기준별 저장: {purchaseQueryBasisRows}
											</div>
										) : null}
										{pendingCollectionSummary ? (
											<div style={{ color: hasCollectionStatusError ? '#fca5a5' : '#fcd34d' }}>
												{hasCollectionStatusError ? '수집현황 오류' : '추가 수집 필요 날짜'}: {pendingCollectionSummary}
											</div>
										) : null}
										{confirmedEmptyCollectionSummary ? (
											<div style={{ color: '#93c5fd' }}>데이터 없음 확인: {confirmedEmptyCollectionSummary}</div>
										) : null}
										{nonOperatingCollectionNote ? <div style={{ color: TEXT_SECONDARY }}>ADVoost 미운영 기간: {nonOperatingCollectionNote}</div> : null}
									</div>
								</details>
							</div>
						);
					})}
				</div>
			</div>

			<div className="card" style={{ display: 'grid', gap: 10 }} data-testid="manual-upload-section">
				<div className="card-title">수동 업로드</div>
				{manualTaskViews.map(({ task, unified, isSaving }) => (
					<div
						key={task.task_id}
						data-testid="manual-import-task"
						style={{ display: 'grid', gap: 6, padding: 12, borderRadius: 10, border: SUBTLE_BORDER, background: 'rgba(15, 23, 42, 0.55)' }}
					>
						<div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
							<span style={{ fontWeight: 900, color: '#f8fafc' }}>{task.label}</span>
							<StateBadge state={unified.state} reason={unified.reason} />
						</div>
						{task.description ? <div style={{ fontSize: 12, color: TEXT_SECONDARY, lineHeight: 1.5 }}>{task.description}</div> : null}
						<label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13, color: '#e5e7eb', fontWeight: 800 }}>
							<input type="checkbox" checked={task.enabled} disabled={isSaving} onChange={(e) => void saveSchedule(task, { enabled: e.target.checked })} />
							작업 활성화
						</label>
					</div>
				))}
				<div data-testid="gfa-recovery-upload" style={{ display: 'grid', gap: 8, padding: 12, borderRadius: 10, border: SUBTLE_BORDER, background: 'rgba(15, 23, 42, 0.55)' }}>
					<div style={{ fontWeight: 900, color: '#f8fafc' }}>GFA 성과보고서 복구 업로드</div>
					<div style={{ fontSize: 12, color: TEXT_SECONDARY, lineHeight: 1.5 }}>
						GFA 성과보고서 수집이 실패·누락됐을 때만 `result.csv` 또는 `ReportDownload_*.zip`을 직접 올립니다.
					</div>
					<div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
						<input type="file" accept=".csv,.zip" onChange={(e) => setGfaReportFile(e.target.files?.[0] ?? null)} />
						<button type="button" className="btn-primary" onClick={() => void uploadGfaReport()} disabled={gfaBusy}>
							GFA 보고서 업로드
						</button>
					</div>
					{gfaMessage ? (
						<div style={{ fontSize: 12, color: /완료|생성됨|생성했습니다/.test(gfaMessage) ? '#86efac' : '#fca5a5', lineHeight: 1.5 }}>
							{gfaMessage}
						</div>
					) : null}
				</div>
			</div>

			<details className="card">
				<summary style={{ ...detailsSummaryStyle, fontSize: 15, color: '#e5e7eb' }}>DB 수집 범위</summary>
				<div style={{ display: 'grid', gap: 10, marginTop: 10 }}>
					{Object.entries(coverage || {}).map(([domain, rows]) => (
						<div key={domain} style={{ display: 'grid', gap: 4 }}>
							<div style={{ fontWeight: 900 }}>{domain}</div>
							<div style={{ display: 'grid', gap: 4 }}>
								{(rows || []).map((r) => (
									<div key={`${domain}-${r.table}`} style={{ fontSize: 12, color: TEXT_SECONDARY }}>
										{COLLECTION_TABLE_LABELS[r.table] ? `${COLLECTION_TABLE_LABELS[r.table]} (${r.table})` : r.table}: {r.rows.toLocaleString()}건 · {r.min_date || '-'} ~ {r.max_date || '-'}
										{r.error ? ` · ${r.error}` : ''}
									</div>
								))}
							</div>
						</div>
					))}
				</div>
			</details>

			<details className="card">
				<summary style={{ ...detailsSummaryStyle, fontSize: 15, color: '#e5e7eb' }}>최근 실행 로그 ({jobs.length})</summary>
				<div style={{ display: 'grid', gap: 8, marginTop: 10 }}>
					{jobs.length === 0 ? <div style={{ color: TEXT_SECONDARY }}>실행 기록 없음</div> : null}
					{jobs.map((job) => {
						const summary0 = formatCollectionResult(job, latestSuccessByTask.get(job.task_id) || null);
						const recovered = summary0.title === '이후 재수집 성공';
						const showDetail = recovered || ['FAILED', 'PARTIAL'].includes(String(job.status || '').toUpperCase());
						return (
							<div key={job.job_id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, borderTop: SUBTLE_BORDER, paddingTop: 8 }}>
								<div style={{ minWidth: 0 }}>
									<div style={{ fontWeight: 800 }} title={job.task_id}>
										{taskLabelById.get(job.task_id) || job.task_id}
									</div>
									<div style={{ fontSize: 12, color: TEXT_SECONDARY }}>{job.started_at ? new Date(job.started_at).toLocaleString() : ''}</div>
									{showDetail ? (
										<div style={{ fontSize: 12, color: summary0.tone === 'danger' ? '#fca5a5' : TEXT_SECONDARY, marginTop: 3, lineHeight: 1.45 }}>
											{summary0.detail}
										</div>
									) : null}
								</div>
								<span style={badgeStyle(recovered ? 'ok' : statusTone(job.status))}>{recovered ? '복구됨' : jobStatusLabel(job.status)}</span>
							</div>
						);
					})}
				</div>
			</details>
		</div>
	);
}
