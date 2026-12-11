import React, { useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { useMaybeAuth } from '../auth/AuthProvider';
import { REQUIRED_HOST_AGENT_MANAGE_NO, REQUIRED_HOST_AGENT_VERSION } from '../hostAgentRelease';
import { assertHostAgentUpdateAllowed, HOST_AGENT_ORIGIN as CONFIGURED_HOST_AGENT_ORIGIN } from '../hostAgentConfig';
import { assertNasAccessAllowed } from '../analyticsApiConfig';
import { widenStartForPurchaseKeywordLag } from './menuSyncRange';

const HOST_AGENT_ORIGIN = CONFIGURED_HOST_AGENT_ORIGIN;
const HOST_AGENT_START_PROTOCOL_URL = 'erp2-analytics-host-agent://start';
const COLLECTION_DATA_CHANGED_EVENT = 'erp2-analytics:collection-data-changed';
const COLLECTION_DATA_CHANGED_STORAGE_KEY = 'erp2-analytics.collectionDataChangedAt';

type MenuSyncMenuItem = {
	id: string;
	label: string;
	description?: string | null;
	status: 'active' | 'planned';
};

type MenuSyncTableSummary = {
	table_name: string;
	file_name: string;
	row_count: number;
	source_row_count?: number | null;
	skipped_reason?: string | null;
	blocked_reason?: string | null;
	conflict_group_count?: number | null;
	conflict_groups?: string[] | null;
	inserted_row_count?: number | null;
	updated_row_count?: number | null;
	unchanged_row_count?: number | null;
	deleted_row_count?: number | null;
	excluded_row_count?: number | null;
};

type MenuSyncCounts = {
	source: number;
	processed: number;
	inserted: number;
	updated: number;
	unchanged: number;
	deleted: number;
	excluded: number;
	blocked: number;
	skipped: number;
	failed: number;
};

type MenuSyncManifest = {
	schema_version: string;
	generated_at: string;
	menus: string[];
	checksums: Record<string, string>;
	date_from?: string | null;
	date_to?: string | null;
	target_dates?: string[];
	menu_summaries: Array<{
		menu_id: string;
		label: string;
		tables: MenuSyncTableSummary[];
	}>;
	source_image_tag?: string | null;
	source_api_version?: string | null;
};

type MenuSyncImportResponse = {
	ok: boolean;
	menus: string[];
	imported_tables: MenuSyncTableSummary[];
	detail?: string | null;
};

type HostGapItem = {
	date: string;
	table_name: string;
	local_row_count: number;
	nas_row_count: number;
	missing_key_count: number;
	missing_keys: string[];
};

type HostMenuSyncResponse = {
	ok?: boolean;
	action?: string;
	bundlePath?: string | null;
	bundleFileName?: string | null;
	local_to_nas_bundlePath?: string | null;
	nas_to_local_bundlePath?: string | null;
	message?: string | null;
	error?: string | null;
	detail?: string | null;
	output?: string | null;
	menus?: string[];
	imported_tables?: MenuSyncTableSummary[];
	date_from?: string | null;
	date_to?: string | null;
	target_dates?: string[];
	missing_dates?: string[];
	missing_date_count?: number;
	gap_items?: HostGapItem[];
	import_response?: {
		imported_tables?: MenuSyncTableSummary[];
	};
	local_export_response?: {
		imported_tables?: MenuSyncTableSummary[];
	};
	nas_import_response?: {
		imported_tables?: MenuSyncTableSummary[];
		counts?: MenuSyncCounts;
	};
	nas_export_response?: {
		imported_tables?: MenuSyncTableSummary[];
	};
	local_import_response?: {
		imported_tables?: MenuSyncTableSummary[];
		counts?: MenuSyncCounts;
	};
	status?: string | null;
	mode?: string | null;
	current_window?: number;
	window_count?: number;
	windows?: ReconcileWindow[];
	totals?: ReconcileTotals;
	undated?: ReconcileUndated;
	failed_step?: string | null;
};

type ReconcileWindow = {
	index: number;
	date_from: string;
	date_to: string;
	status: string;
	compared_rows: number;
	skipped_rows: number;
	sent_rows: number;
	applied_rows: number;
	bundles: number;
	policy_conflicts: number;
	remaining_units: number;
	seconds: number;
};

type ReconcileTotals = {
	compared_rows: number;
	skipped_rows: number;
	sent_rows: number;
	applied_rows: number;
	inserted: number;
	updated: number;
	deleted: number;
	bundles: number;
	bytes: number;
	policy_conflicts: number;
	remaining_units: number;
	max_bundle_rows: number;
};

type ReconcileUndated = {
	status: string;
	sent_rows: number;
	applied_rows: number;
	bundles: number;
	notes: string[];
};

type HostAgentVersionInfo = {
	ok?: boolean;
	agentVersion?: string | null;
	agentManageNo?: string | null;
	collectorVersion?: string | null;
	collectorManageNo?: string | null;
	installMode?: string | null;
	menuSyncSupported?: boolean | null;
	menuSyncPolicy?: string | null;
	menuSyncPolicyDetail?: string | null;
	menuSyncScripts?: string | null;
	menuSyncRunning?: boolean | null;
	capabilities?: {
		menuSync?: boolean | null;
		collector?: boolean | null;
		hostChrome?: boolean | null;
	} | null;
};

function stringifyUnknown(value: unknown): string | null {
	if (value == null) return null;
	if (typeof value === 'string') return value;
	if (typeof value === 'number' || typeof value === 'boolean') return String(value);
	try {
		return JSON.stringify(value);
	} catch {
		return String(value);
	}
}

function optionalCount(value: unknown): number | undefined {
	return value == null ? undefined : Number(value || 0);
}

function normalizeTableSummary(value: unknown): MenuSyncTableSummary | null {
	if (typeof value === 'string') {
		try {
			return normalizeTableSummary(JSON.parse(value));
		} catch {
			return null;
		}
	}
	if (!value || typeof value !== 'object') return null;
	const row = value as Record<string, unknown>;
	return {
		table_name: String(row.table_name || '').trim(),
		file_name: String(row.file_name || '').trim(),
		row_count: Number(row.row_count || 0),
		source_row_count: optionalCount(row.source_row_count),
		skipped_reason: row.skipped_reason == null ? undefined : String(row.skipped_reason),
		blocked_reason: row.blocked_reason == null ? undefined : String(row.blocked_reason),
		conflict_group_count: optionalCount(row.conflict_group_count),
		conflict_groups: Array.isArray(row.conflict_groups) ? row.conflict_groups.map((item) => String(item)) : undefined,
		inserted_row_count: optionalCount(row.inserted_row_count),
		updated_row_count: optionalCount(row.updated_row_count),
		unchanged_row_count: optionalCount(row.unchanged_row_count),
		deleted_row_count: optionalCount(row.deleted_row_count),
		excluded_row_count: optionalCount(row.excluded_row_count),
	};
}

function emptyMenuSyncCounts(): MenuSyncCounts {
	return { source: 0, processed: 0, inserted: 0, updated: 0, unchanged: 0, deleted: 0, excluded: 0, blocked: 0, skipped: 0, failed: 0 };
}

function countsFromTables(tables: MenuSyncTableSummary[]): MenuSyncCounts {
	const counts = emptyMenuSyncCounts();
	for (const table of tables) {
		const source = Number(table.source_row_count || 0);
		counts.source += source;
		if (table.blocked_reason) {
			counts.blocked += source;
			continue;
		}
		if (table.skipped_reason) {
			counts.skipped += source;
			continue;
		}
		counts.processed += Number(table.row_count || 0);
		counts.inserted += Number(table.inserted_row_count ?? table.row_count ?? 0);
		counts.updated += Number(table.updated_row_count || 0);
		counts.unchanged += Number(table.unchanged_row_count || 0);
		counts.deleted += Number(table.deleted_row_count || 0);
		counts.excluded += Number(table.excluded_row_count || 0);
	}
	return counts;
}

function normalizeMenuSyncCounts(value: unknown, tables: MenuSyncTableSummary[]): MenuSyncCounts {
	if (!value || typeof value !== 'object') return countsFromTables(tables);
	const row = value as Record<string, unknown>;
	const counts = emptyMenuSyncCounts();
	for (const key of Object.keys(counts) as Array<keyof MenuSyncCounts>) counts[key] = Number(row[key] || 0);
	return counts;
}

function addMenuSyncCounts(left: MenuSyncCounts, right: MenuSyncCounts): MenuSyncCounts {
	const out = emptyMenuSyncCounts();
	for (const key of Object.keys(out) as Array<keyof MenuSyncCounts>) out[key] = left[key] + right[key];
	return out;
}

function normalizeTableSummaryList(value: unknown): MenuSyncTableSummary[] {
	if (!Array.isArray(value)) return [];
	return value.map(normalizeTableSummary).filter((item): item is MenuSyncTableSummary => Boolean(item?.table_name));
}

function normalizeHostMenuSyncResponse(value: unknown): HostMenuSyncResponse {
	const row = value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
	const nestedResponse = (key: string) => {
		let value0 = row[key];
		if (typeof value0 === 'string') {
			try {
				value0 = JSON.parse(value0);
			} catch {
				value0 = undefined;
			}
		}
		if (!value0 || typeof value0 !== 'object') return undefined;
		const nested = value0 as Record<string, unknown>;
		const tables = normalizeTableSummaryList(nested.imported_tables);
		return { imported_tables: tables, counts: normalizeMenuSyncCounts(nested.counts, tables) };
	};
	return {
		ok: typeof row.ok === 'boolean' ? row.ok : undefined,
		action: stringifyUnknown(row.action) ?? undefined,
		bundlePath: stringifyUnknown(row.bundlePath),
		bundleFileName: stringifyUnknown(row.bundleFileName),
		local_to_nas_bundlePath: stringifyUnknown(row.local_to_nas_bundlePath),
		nas_to_local_bundlePath: stringifyUnknown(row.nas_to_local_bundlePath),
		message: stringifyUnknown(row.message),
		error: stringifyUnknown(row.error),
		detail: stringifyUnknown(row.detail),
		output: stringifyUnknown(row.output),
		menus: Array.isArray(row.menus) ? row.menus.map((item) => String(item)) : undefined,
		date_from: stringifyUnknown(row.date_from),
		date_to: stringifyUnknown(row.date_to),
		target_dates: Array.isArray(row.target_dates) ? row.target_dates.map((item) => String(item)) : undefined,
		missing_dates: Array.isArray(row.missing_dates) ? row.missing_dates.map((item) => String(item)) : undefined,
		missing_date_count: Number(row.missing_date_count || 0),
		gap_items: Array.isArray(row.gap_items)
			? row.gap_items.map((item) => {
					const gap = item as Record<string, unknown>;
					return {
						date: String(gap.date || '').trim(),
						table_name: String(gap.table_name || '').trim(),
						local_row_count: Number(gap.local_row_count || 0),
						nas_row_count: Number(gap.nas_row_count || 0),
						missing_key_count: Number(gap.missing_key_count || 0),
						missing_keys: Array.isArray(gap.missing_keys) ? gap.missing_keys.map((key) => String(key)) : [],
					};
			  }).filter((item) => item.date && item.table_name)
			: undefined,
		imported_tables: normalizeTableSummaryList(row.imported_tables),
		import_response: nestedResponse('import_response'),
		local_export_response: nestedResponse('local_export_response'),
		nas_import_response: nestedResponse('nas_import_response'),
		nas_export_response: nestedResponse('nas_export_response'),
		local_import_response: nestedResponse('local_import_response'),
		...normalizeReconcileFields(row),
	};
}

function numberOf(value: unknown): number {
	const parsed = Number(value || 0);
	return Number.isFinite(parsed) ? parsed : 0;
}

function normalizeReconcileFields(row: Record<string, unknown>): Partial<HostMenuSyncResponse> {
	if (!Array.isArray(row.windows) && !row.totals) return {};
	const totals = (row.totals && typeof row.totals === 'object' ? row.totals : {}) as Record<string, unknown>;
	const undated = (row.undated && typeof row.undated === 'object' ? row.undated : null) as Record<string, unknown> | null;
	return {
		status: stringifyUnknown(row.status),
		mode: stringifyUnknown(row.mode),
		current_window: numberOf(row.current_window),
		window_count: numberOf(row.window_count),
		failed_step: stringifyUnknown(row.failed_step),
		windows: (Array.isArray(row.windows) ? row.windows : []).map((item) => {
			const w = (item || {}) as Record<string, unknown>;
			return {
				index: numberOf(w.index),
				date_from: String(w.date_from || ''),
				date_to: String(w.date_to || ''),
				status: String(w.status || 'pending'),
				compared_rows: numberOf(w.compared_rows),
				skipped_rows: numberOf(w.skipped_rows),
				sent_rows: numberOf(w.sent_rows),
				applied_rows: numberOf(w.applied_rows),
				bundles: numberOf(w.bundles),
				policy_conflicts: numberOf(w.policy_conflicts),
				remaining_units: numberOf(w.remaining_units),
				seconds: numberOf(w.seconds),
			};
		}),
		totals: {
			compared_rows: numberOf(totals.compared_rows),
			skipped_rows: numberOf(totals.skipped_rows),
			sent_rows: numberOf(totals.sent_rows),
			applied_rows: numberOf(totals.applied_rows),
			inserted: numberOf(totals.inserted),
			updated: numberOf(totals.updated),
			deleted: numberOf(totals.deleted),
			bundles: numberOf(totals.bundles),
			bytes: numberOf(totals.bytes),
			policy_conflicts: numberOf(totals.policy_conflicts),
			remaining_units: numberOf(totals.remaining_units),
			max_bundle_rows: numberOf(totals.max_bundle_rows),
		},
		undated: undated
			? {
					status: String(undated.status || 'pending'),
					sent_rows: numberOf(undated.sent_rows),
					applied_rows: numberOf(undated.applied_rows),
					bundles: numberOf(undated.bundles),
					notes: Array.isArray(undated.notes) ? undated.notes.map((note) => String(note)) : [],
			  }
			: undefined,
	};
}

const RECONCILE_WINDOW_STATUS_LABELS: Record<string, string> = {
	pending: '대기',
	comparing: '데이터 비교 중',
	sending_to_nas: 'NAS로 차이 전송 중',
	sending_to_local: '로컬로 차이 전송 중',
	verifying: '반영 확인 중',
	done: '완료',
	no_diff: '차이 없음 · 전송 생략',
	done_with_remaining: '완료 (일부 차이 남음)',
	failed: '실패',
	running: '진행 중',
};

function reconcileStatusLabel(status?: string | null): string {
	return RECONCILE_WINDOW_STATUS_LABELS[String(status || '')] || String(status || '-');
}

function padWindowNo(value: number): string {
	return String(Math.max(0, value)).padStart(2, '0');
}

function formatBytes(bytes: number): string {
	if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
	if (bytes >= 1024) return `${Math.round(bytes / 1024)}KB`;
	return `${bytes}B`;
}

function fileNameOf(path?: string | null): string {
	const text = String(path || '').trim();
	if (!text) return '';
	const parts = text.split(/[\\/]/);
	return parts[parts.length - 1] || text;
}

function undatedNoteLabel(note: string): string {
	const [menuId, code] = note.split(':');
	if (code === 'local_to_nas_skipped_nas_protected') return `${menuId}: NAS 운영 데이터 보호로 로컬 → NAS 전송 생략`;
	if (code === 'nas_to_local_skipped_local_protected') return `${menuId}: 로컬 데이터 보호로 NAS → 로컬 전송 생략`;
	return note;
}

function reconcileErrorMessage(error?: string | null): string {
	const text = String(error || '').trim();
	if (!text) return '양방향 DB 맞춤 실행에 실패했습니다.';
	if (text.includes('menu_sync_summary_unsupported')) {
		return '상대 서버가 구간 비교 기능이 없는 이전 버전입니다. 로컬과 NAS 서버를 같은 최신 버전으로 맞춘 뒤 다시 실행해 주세요.';
	}
	if (text.includes('HOLD_MENU_SYNC_GROUP_TOO_LARGE')) {
		return '한 날짜의 묶음 데이터가 한 번에 보낼 수 있는 양보다 커서 안전하게 멈췄습니다. 받는 쪽 DB는 변경하지 않았습니다.';
	}
	if (text.includes('date_scope_required')) return '날짜 범위가 필요한 메뉴입니다. 시작일과 종료일을 입력해 주세요.';
	if (text.includes('invalid_date_range')) return '종료일이 시작일보다 빠릅니다.';
	if (/request_failed|export_request_failed|import_request_failed/.test(text)) {
		return '서버 연결이 끊겨 해당 구간에서 멈췄습니다. 서버 상태를 확인한 뒤 실패 구간부터 다시 실행해 주세요.';
	}
	if (/http_status=|export_http_status=|import_http_status=/.test(text)) {
		return '서버가 요청을 처리하지 못해 해당 구간에서 멈췄습니다. 실패 구간부터 다시 실행해 주세요.';
	}
	return text.length > 240 ? `${text.slice(0, 240)}…` : text;
}

function ReconcileSummaryPanel({ data, running }: { data: HostMenuSyncResponse; running: boolean }): JSX.Element {
	const windows = data.windows || [];
	const totals = data.totals;
	const windowCount = data.window_count || windows.length;
	const current = windows.find((item) => item.index === data.current_window);
	return (
		<div style={{ display: 'grid', gap: 6 }}>
			{running && current ? (
				<div style={{ fontWeight: 700, color: '#bbf7d0' }}>
					구간 {padWindowNo(current.index)}/{padWindowNo(windowCount)} · {current.date_from} ~ {current.date_to} · {reconcileStatusLabel(current.status)}
				</div>
			) : null}
			{running && !current && data.undated?.status === 'running' ? (
				<div style={{ fontWeight: 700, color: '#bbf7d0' }}>날짜가 없는 데이터(리뷰·주문 상세 등)를 먼저 한 번 비교하는 중입니다.</div>
			) : null}
			{totals ? (
				<div>
					비교 대상 {totals.compared_rows.toLocaleString()}건 · 전송 생략 {totals.skipped_rows.toLocaleString()}건 · 실제 전송{' '}
					{totals.sent_rows.toLocaleString()}건 · 실제 반영 {totals.applied_rows.toLocaleString()}건
					{totals.applied_rows > 0
						? ` (추가 ${totals.inserted.toLocaleString()} · 수정 ${totals.updated.toLocaleString()} · 삭제 ${totals.deleted.toLocaleString()})`
						: ''}
				</div>
			) : null}
			{totals && totals.bundles > 0 ? (
				<div className="card-caption">
					보낸 묶음 {totals.bundles.toLocaleString()}개 · 합계 {formatBytes(totals.bytes)} · 한 묶음 최대 {totals.max_bundle_rows.toLocaleString()}건
				</div>
			) : null}
			{totals && totals.policy_conflicts > 0 ? (
				<div className="card-caption">
					양쪽에 이미 있지만 내용이 다른 묶음 {totals.policy_conflicts.toLocaleString()}개는 기존 데이터 보호 정책에 따라 덮어쓰지 않고 그대로 두었습니다.
				</div>
			) : null}
			{data.undated && data.undated.status !== 'pending' ? (
				<div>
					날짜 없는 데이터: {reconcileStatusLabel(data.undated.status)}
					{data.undated.applied_rows > 0 ? ` · 실제 반영 ${data.undated.applied_rows.toLocaleString()}건` : ''}
					{data.undated.notes.map((note) => (
						<div key={note} className="card-caption">
							{undatedNoteLabel(note)}
						</div>
					))}
				</div>
			) : null}
			{windows.length > 0 ? (
				<div style={{ display: 'grid', gap: 2, marginTop: 4 }}>
					{windows.map((item) => (
						<div key={item.index} style={{ color: item.status === 'failed' ? '#fecaca' : item.status === 'pending' ? '#94a3b8' : '#cbd5e1' }}>
							구간 {padWindowNo(item.index)}/{padWindowNo(windowCount)} · {item.date_from} ~ {item.date_to} · {reconcileStatusLabel(item.status)}
							{item.status !== 'pending' && item.compared_rows > 0 ? ` · 비교 ${item.compared_rows.toLocaleString()}건` : ''}
							{item.sent_rows > 0 ? ` · 전송 ${item.sent_rows.toLocaleString()}건 · 반영 ${item.applied_rows.toLocaleString()}건` : ''}
						</div>
					))}
				</div>
			) : null}
		</div>
	);
}

function tableHasReportableChange(table: MenuSyncTableSummary): boolean {
	return (
		Number(table.inserted_row_count || 0) +
			Number(table.updated_row_count || 0) +
			Number(table.deleted_row_count || 0) +
			Number(table.conflict_group_count || 0) >
			0 || Boolean(table.blocked_reason) || Boolean(table.skipped_reason)
	);
}

function formatDateTime(value?: string | null): string {
	const text = String(value || '').trim();
	if (!text) return '-';
	const parsed = new Date(text);
	if (Number.isNaN(parsed.getTime())) return text;
	return parsed.toLocaleString('ko-KR');
}

function parseFileNameFromDisposition(contentDisposition: string | null): string {
	const raw = String(contentDisposition || '');
	const match = /filename="?([^";]+)"?/i.exec(raw);
	return match?.[1] ? String(match[1]) : `menu_sync_${Date.now()}.zip`;
}

function resolveAbsoluteApiBaseUrl(apiBaseUrl: string): string {
	const raw = String(apiBaseUrl || '').trim();
	if (!raw) return window.location.origin;
	try {
		return new URL(raw, window.location.origin).toString().replace(/\/$/, '');
	} catch {
		return raw.replace(/\/$/, '');
	}
}

function isLocalHostName(hostname: string): boolean {
	const h = String(hostname || '').trim().toLowerCase();
	return h === 'localhost' || h === '127.0.0.1' || h === '::1' || h === '[::1]';
}

function normalizeManageNo(value: unknown): string {
	return String(value ?? '').trim().replace(/[^0-9]/g, '');
}

function compareManageNo(left: unknown, right: unknown): number {
	const a = normalizeManageNo(left);
	const b = normalizeManageNo(right);
	if (!a && !b) return 0;
	if (!a) return -1;
	if (!b) return 1;
	const maxLen = Math.max(a.length, b.length);
	const aa = a.padStart(maxLen, '0');
	const bb = b.padStart(maxLen, '0');
	return aa === bb ? 0 : aa > bb ? 1 : -1;
}

function sleep(ms: number): Promise<void> {
	return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function isRequiredHostAgentVersion(info: HostAgentVersionInfo | null): boolean {
	if (!info) return false;
	const version = String(info.agentVersion || '').trim();
	const manageNo = normalizeManageNo(info.agentManageNo);
	return version === REQUIRED_HOST_AGENT_VERSION && manageNo === normalizeManageNo(REQUIRED_HOST_AGENT_MANAGE_NO);
}

function hasMenuSyncPolicyField(info: HostAgentVersionInfo | null): boolean {
	if (!info || info.menuSyncPolicy == null) return false;
	return String(info.menuSyncPolicy).trim() !== '';
}

function supportsMenuSync(info: HostAgentVersionInfo | null): boolean {
	if (!info) return false;
	if (hasMenuSyncPolicyField(info)) return info.menuSyncSupported === true;
	if (info.menuSyncSupported === true) return true;
	if (info.capabilities?.menuSync === true) return true;
	return String(info.installMode || '').trim() === 'repo';
}

function createMenuSyncRequestId(): string {
	try {
		const uuid = globalThis.crypto?.randomUUID?.();
		if (uuid) return `ui-${uuid}`;
	} catch {
		// 구형 실행 환경에는 임의 ID 생성기가 없을 수 있다.
	}
	return `ui-${Date.now().toString(16)}-${Math.random().toString(16).slice(2, 10)}`;
}

function menuSyncUnavailableMessage(info: HostAgentVersionInfo): string {
	if (hasMenuSyncPolicyField(info) && String(info.menuSyncPolicy) !== 'enabled') {
		return '정책 OFF: 이 PC는 동기화가 허용되지 않았습니다';
	}
	const scripts = String(info.menuSyncScripts || '').trim();
	if (scripts && scripts !== 'ok') return '스크립트 이상: Agent 재설치 필요';
	return '메뉴 동기화를 시작할 수 없습니다. Host Agent의 정책과 스크립트 상태를 확인해 주세요.';
}

function menuSyncErrorMessage(status: number, data: HostMenuSyncResponse): string {
	const code = String(data?.error || '').trim();
	const known: Record<string, string> = {
		origin_required: '요청 출처(Origin)가 허용되지 않아 동기화를 시작하지 않았습니다. 이 화면에서 다시 실행해 주세요.',
		menu_sync_disabled_by_policy: '정책 OFF: 이 PC는 동기화가 허용되지 않았습니다',
		menu_sync_scripts_invalid: '스크립트 이상: Agent 재설치 필요',
		menu_sync_in_progress: '메뉴 동기화가 이미 진행 중입니다. 끝날 때까지 다시 실행하지 마세요.',
		host_agent_lifecycle_busy: 'Host Agent가 설치 또는 업데이트 중이라 동기화를 시작하지 않았습니다.',
		collector_job_in_progress: '수집 작업이 진행 중이라 동기화를 시작하지 않았습니다.',
		collector_state_unknown: '수집 작업 상태를 확인할 수 없어 동기화를 시작하지 않았습니다.',
		collector_intake_pause_unacknowledged: '수집 작업이 일시정지를 확인하지 않아 동기화를 시작하지 않았습니다.',
		requestId_invalid: '요청 번호 형식이 올바르지 않아 동기화를 시작하지 않았습니다.',
	};
	if (known[code]) return known[code];
	if (status === 403 || status === 409) return `동기화 요청이 거부되었습니다 (${status}${code ? `: ${code}` : ''}).`;
	return String(data?.error || data?.message || `HTTP ${status}`).trim() || 'host_agent_request_failed';
}

function isCompatibleMenuSyncHostAgent(info: HostAgentVersionInfo | null): boolean {
	if (!info || !supportsMenuSync(info)) return false;
	if (isRequiredHostAgentVersion(info)) return true;
	return compareManageNo(info.agentManageNo, REQUIRED_HOST_AGENT_MANAGE_NO) >= 0;
}

function detectAccessMode(apiBaseUrl: string): 'local' | 'nas' | 'unknown' {
	try {
		const pageHost = window.location.hostname;
		const apiHost = new URL(resolveAbsoluteApiBaseUrl(apiBaseUrl), window.location.origin).hostname;
		if (isLocalHostName(pageHost) || isLocalHostName(apiHost)) return 'local';
		return 'nas';
	} catch {
		return 'unknown';
	}
}

function isPathLike(value?: string | null): boolean {
	const text = String(value || '').trim();
	if (!text) return false;
	return /^[a-zA-Z]:[\\/]/.test(text) || text.includes('\\') || text.includes('/');
}

function importedTablesFromHostResult(result: HostMenuSyncResponse | null): MenuSyncTableSummary[] {
	if (!result) return [];
	if (Array.isArray(result.imported_tables)) return result.imported_tables;
	if (Array.isArray(result.import_response?.imported_tables)) return result.import_response?.imported_tables || [];
	return [];
}

function reconcileDirectionCounts(result: HostMenuSyncResponse | null, target: 'nas' | 'local'): MenuSyncCounts {
	const response = target === 'nas' ? result?.nas_import_response : result?.local_import_response;
	if (!response) return emptyMenuSyncCounts();
	return response.counts || countsFromTables(response.imported_tables || []);
}

function normalizeImportErrorMessage(status?: number, detail?: string | null): string {
	const text = String(detail || '').trim();
	if (status === 413 || /413 Request Entity Too Large/i.test(text)) {
		return '업로드한 번들이 서버 업로드 제한을 초과했습니다. 큰 번들은 서버 업로드 한도를 늘리거나 호스트 import 경로를 사용해 주세요.';
	}
	return text || `HTTP ${status || 500}`;
}

async function readHostAgentVersion(): Promise<HostAgentVersionInfo> {
	const res = await fetch(`${HOST_AGENT_ORIGIN}/version`, { cache: 'no-store' });
	const data = (await res.json().catch(() => ({}))) as HostAgentVersionInfo;
	if (!res.ok || data?.ok === false) throw new Error(String((data as any)?.error || `HTTP ${res.status}`));
	return data;
}

async function waitForHostAgent(
	predicate: (info: HostAgentVersionInfo) => boolean,
	timeoutMs = 25_000,
	intervalMs = 1000,
): Promise<HostAgentVersionInfo | null> {
	const started = Date.now();
	while (Date.now() - started < timeoutMs) {
		try {
			const data = await readHostAgentVersion();
			if (predicate(data)) return data;
		} catch {
			// Host Agent may still be down or restarting.
		}
		await sleep(intervalMs);
	}
	return null;
}

function syncStatusOf(tables: MenuSyncTableSummary[]): 'SUCCESS' | 'SUCCESS_WITH_SKIPPED_DATASET' {
	return tables.some((table) => table.skipped_reason) ? 'SUCCESS_WITH_SKIPPED_DATASET' : 'SUCCESS';
}

function formatImportTableSummary(table: MenuSyncTableSummary): string {
	if (table.skipped_reason === 'SKIPPED_TARGET_SCHEMA_MISSING') {
		return `${table.table_name} 건너뜀 (${table.skipped_reason}: 받는 쪽 DB에 이 표가 아직 없음)`;
	}
	if (table.skipped_reason) {
		return `${table.table_name} 건너뜀 (${table.skipped_reason}: 보낸 쪽 버전이 이 데이터를 지원하지 않음)`;
	}
	if (table.blocked_reason) {
		return `${table.table_name} 전송 차단 ${Number(table.source_row_count || 0).toLocaleString()}건 (받는 쪽 운영 데이터 보호)`;
	}
	const inserted = Number(table.inserted_row_count ?? table.row_count ?? 0);
	const source = table.source_row_count;
	const conflicts = Number(table.conflict_group_count || 0);
	const conflictText =
		conflicts > 0
			? ` / 값이 달라 보류한 묶음 ${conflicts}개 (${(table.conflict_groups || []).slice(0, 3).join(', ')}${conflicts > 3 ? ' 외' : ''})`
			: '';
	const parts = [`추가 ${inserted.toLocaleString()}건`];
	if (Number(table.updated_row_count || 0) > 0) parts.push(`수정 ${Number(table.updated_row_count).toLocaleString()}건`);
	if (Number(table.deleted_row_count || 0) > 0) parts.push(`삭제 ${Number(table.deleted_row_count).toLocaleString()}건`);
	if (Number(table.unchanged_row_count || 0) > 0) parts.push(`변경 없음 ${Number(table.unchanged_row_count).toLocaleString()}건`);
	if (Number(table.excluded_row_count || 0) > 0) parts.push(`제외 ${Number(table.excluded_row_count).toLocaleString()}건`);
	if (typeof source === 'number') parts.push(`번들 ${source.toLocaleString()}건`);
	return `${table.table_name} ${parts.join(' / ')}${conflictText}`;
}

function formatMenuSyncCounts(counts: MenuSyncCounts): string {
	const parts = [
		`신규 추가 ${counts.inserted.toLocaleString()}건`,
		`수정 ${counts.updated.toLocaleString()}건`,
		`삭제 ${counts.deleted.toLocaleString()}건`,
		`변경 없음 ${counts.unchanged.toLocaleString()}건`,
		`제외(이미 있음·보호·충돌) ${counts.excluded.toLocaleString()}건`,
	];
	if (counts.blocked > 0) parts.push(`전송 차단 ${counts.blocked.toLocaleString()}건`);
	if (counts.skipped > 0) parts.push(`건너뜀 ${counts.skipped.toLocaleString()}건`);
	if (counts.failed > 0) parts.push(`실패 ${counts.failed.toLocaleString()}건`);
	return parts.join(' / ');
}

function hasMenuSyncChanges(counts: MenuSyncCounts): boolean {
	return counts.inserted + counts.updated + counts.deleted > 0;
}

// Collection dates are KST business days; toISOString() would roll back to yesterday before 09:00 KST.
function kstDateInputValue(offsetDays = 0): string {
	const kst = new Date(Date.now() + 9 * 60 * 60 * 1000 + offsetDays * 24 * 60 * 60 * 1000);
	return kst.toISOString().slice(0, 10);
}

function todayDateInputValue(): string {
	return kstDateInputValue(0);
}

function startOfYearDateInputValue(): string {
	return `${todayDateInputValue().slice(0, 4)}-01-01`;
}

function daysInclusive(from: string, to: string): number {
	const start = Date.parse(`${from}T00:00:00Z`);
	const end = Date.parse(`${to}T00:00:00Z`);
	if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return 0;
	return Math.round((end - start) / (24 * 60 * 60 * 1000)) + 1;
}

const MENU_SYNC_WINDOW_DAYS = 30;

const DATE_SCOPED_MENU_IDS = new Set([
	'product_tracking',
	'ads_performance',
	'sales_purchase',
	'search_rank',
	'product_metrics',
	'gfa_performance',
]);

function notifyCollectionDataChanged(reason: string): void {
	const payload = JSON.stringify({ reason, at: new Date().toISOString() });
	try {
		window.localStorage.setItem(COLLECTION_DATA_CHANGED_STORAGE_KEY, payload);
	} catch {
		// Cross-tab refresh is best-effort; same-tab event below still refreshes mounted views.
	}
	window.dispatchEvent(new CustomEvent(COLLECTION_DATA_CHANGED_EVENT, { detail: { reason } }));
}

export function MenuSyncView({ apiBaseUrl }: { apiBaseUrl: string }): JSX.Element {
	const auth = useMaybeAuth();
	const getIdToken = auth?.getIdToken ?? (async () => null);
	const [menus, setMenus] = useState<MenuSyncMenuItem[]>([]);
	const [selectedIds, setSelectedIds] = useState<string[]>([]);
	const [preview, setPreview] = useState<MenuSyncManifest | null>(null);
	const [bundleFileName, setBundleFileName] = useState<string>('');
	const [bundleCreatedAt, setBundleCreatedAt] = useState<string>('');
	const [importFile, setImportFile] = useState<File | null>(null);
	const [importResult, setImportResult] = useState<MenuSyncImportResponse | null>(null);
	const [nasApiBaseUrl, setNasApiBaseUrl] = useState<string>('http://192.168.0.50:6188/api');
	const [hostImportBundleName, setHostImportBundleName] = useState<string>('');
	const [dateFrom, setDateFrom] = useState<string>(kstDateInputValue(-6));
	const [dateTo, setDateTo] = useState<string>(todayDateInputValue());
	const [loadingMenus, setLoadingMenus] = useState(false);
	const [previewLoading, setPreviewLoading] = useState(false);
	const [exportLoading, setExportLoading] = useState(false);
	const [importLoading, setImportLoading] = useState(false);
	const [hostPushLoading, setHostPushLoading] = useState(false);
	const [hostReconcileLoading, setHostReconcileLoading] = useState(false);
	const [hostImportLoading, setHostImportLoading] = useState(false);
	const [hostGapAnalyzeLoading, setHostGapAnalyzeLoading] = useState(false);
	const [hostGapPushLoading, setHostGapPushLoading] = useState(false);
	const [message, setMessage] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [hostResult, setHostResult] = useState<HostMenuSyncResponse | null>(null);
	const [hostRunSteps, setHostRunSteps] = useState<string[]>([]);
	const [reconcileProgress, setReconcileProgress] = useState<HostMenuSyncResponse | null>(null);

	const authHeaders = async (): Promise<Record<string, string>> => {
		const token = await getIdToken({ forceRefresh: false });
		return token ? { Authorization: `Bearer ${token}` } : {};
	};

	const getFreshIdToken = async (): Promise<string> => {
		return (await getIdToken({ forceRefresh: true })) || '';
	};

	const activeMenus = useMemo(() => menus.filter((item) => item.status === 'active'), [menus]);
	const hostCallableApiBaseUrl = useMemo(() => resolveAbsoluteApiBaseUrl(apiBaseUrl), [apiBaseUrl]);
	const accessMode = useMemo(() => detectAccessMode(apiBaseUrl), [apiBaseUrl]);
	const accessModeLabel = accessMode === 'local' ? '로컬 접속' : accessMode === 'nas' ? 'NAS 접속' : '접속 환경 확인 불가';
	const requiresDateScope = useMemo(() => selectedIds.some((id) => DATE_SCOPED_MENU_IDS.has(id)), [selectedIds]);
	const trackingOnlySelected = useMemo(
		() => selectedIds.length === 1 && selectedIds[0] === 'product_tracking',
		[selectedIds],
	);

	useEffect(() => {
		let alive = true;
		(async () => {
			setLoadingMenus(true);
			setError(null);
			try {
				const res = await axios.get(`${apiBaseUrl}/menu-sync/menus`, {
					headers: await authHeaders(),
				});
				const nextMenus = Array.isArray(res.data?.menus) ? res.data.menus : [];
				if (!alive) return;
				setMenus(nextMenus);
				setSelectedIds((prev) => {
					if (prev.length > 0) return prev;
					return nextMenus.filter((item: MenuSyncMenuItem) => item.status === 'active').map((item: MenuSyncMenuItem) => item.id);
				});
			} catch (requestError: any) {
				if (!alive) return;
				setError(String(requestError?.response?.data?.detail || requestError?.message || '메뉴 목록을 불러오지 못했습니다.'));
			} finally {
				if (alive) setLoadingMenus(false);
			}
		})();
		return () => {
			alive = false;
		};
	}, [apiBaseUrl]);

	const toggleMenu = (menuId: string) => {
		setSelectedIds((prev) => (prev.includes(menuId) ? prev.filter((item) => item !== menuId) : [...prev, menuId]));
	};

	const menuPayload = useMemo(() => {
		const payload: Record<string, unknown> = { menu_ids: selectedIds };
		if (requiresDateScope) {
			if (dateFrom) payload.date_from = dateFrom;
			if (dateTo) payload.date_to = dateTo;
		}
		return payload;
	}, [dateFrom, dateTo, requiresDateScope, selectedIds]);

	const validateSelection = (): boolean => {
		if (selectedIds.length === 0) {
			setError('동기화할 메뉴를 1개 이상 선택해 주세요.');
			return false;
		}
		if (requiresDateScope && (!dateFrom || !dateTo)) {
			setError('수집 데이터 동기화는 시작일과 종료일이 필요합니다.');
			return false;
		}
		return true;
	};

	const loadPreview = async (): Promise<void> => {
		if (!validateSelection()) return;
		setPreviewLoading(true);
		setError(null);
		setMessage(null);
		try {
			const res = await fetch(`${apiBaseUrl}/menu-sync/preview`, {
				method: 'POST',
				headers: {
					'Content-Type': 'application/json',
					...(await authHeaders()),
				},
				body: JSON.stringify(menuPayload),
			});
			if (!res.ok) {
				const detail = await res.text();
				throw new Error(detail || `HTTP ${res.status}`);
			}
			const data = await res.json();
			setPreview(data?.manifest || null);
			setMessage('선택 메뉴 구성을 미리 계산했습니다.');
		} catch (requestError: any) {
			setError(String(requestError?.message || '미리보기에 실패했습니다.'));
		} finally {
			setPreviewLoading(false);
		}
	};

	const exportBundle = async (): Promise<void> => {
		if (!validateSelection()) return;
		setExportLoading(true);
		setError(null);
		setMessage(null);
		try {
			const token = await getFreshIdToken();
			const res = await fetch(`${apiBaseUrl}/menu-sync/export`, {
				method: 'POST',
				headers: {
					'Content-Type': 'application/json',
					...(token ? { Authorization: `Bearer ${token}` } : {}),
				},
				body: JSON.stringify(menuPayload),
			});
			if (!res.ok) {
				const detail = await res.text();
				throw new Error(detail || `HTTP ${res.status}`);
			}
			const blob = await res.blob();
			const fileName = parseFileNameFromDisposition(res.headers.get('content-disposition'));
			const url = URL.createObjectURL(blob);
			const anchor = document.createElement('a');
			anchor.href = url;
			anchor.download = fileName;
			document.body.appendChild(anchor);
			anchor.click();
			anchor.remove();
			URL.revokeObjectURL(url);
			setBundleFileName(fileName);
			setBundleCreatedAt(new Date().toISOString());
			try {
				const hostExport = await postHostAgent('/menu-sync/export', {
					localApiBaseUrl: hostCallableApiBaseUrl,
					menuIds: selectedIds,
					bundleFileName: fileName,
					bearerToken: token,
					dateFrom: requiresDateScope ? dateFrom : '',
					dateTo: requiresDateScope ? dateTo : '',
				});
				setHostResult(hostExport);
				setHostImportBundleName(String(hostExport.bundlePath || '').trim());
				setMessage(`동기화 번들을 생성했습니다. 브라우저 다운로드와 프로젝트 저장을 완료했습니다: ${fileName}`);
			} catch (hostError: any) {
				setHostResult({
					ok: false,
					action: 'menu-sync-export',
					error: String(hostError?.message || 'host_project_save_failed'),
				});
				setHostImportBundleName('');
				setMessage(`브라우저 다운로드 번들을 생성했습니다: ${fileName}`);
				setError(
					`브라우저 다운로드는 완료했지만 프로젝트 폴더 저장은 실패했습니다. Host Agent 상태를 확인해 주세요. 상세: ${String(
						hostError?.message || 'host_project_save_failed',
					)}`,
				);
			}
		} catch (requestError: any) {
			setError(String(requestError?.message || '번들 생성에 실패했습니다.'));
		} finally {
			setExportLoading(false);
		}
	};

	const runImport = async (): Promise<void> => {
		if (!importFile) {
			setError('업로드할 번들 파일을 선택해 주세요.');
			return;
		}
		setImportLoading(true);
		setError(null);
		setMessage(null);
		try {
			const form = new FormData();
			form.append('file', importFile);
			const res = await fetch(`${apiBaseUrl}/menu-sync/import`, {
				method: 'POST',
				headers: {
					...(await authHeaders()),
				},
				body: form,
			});
			if (!res.ok) {
				const detail = await res.text();
				throw new Error(normalizeImportErrorMessage(res.status, detail));
			}
			const data = (await res.json()) as MenuSyncImportResponse;
			setImportResult(data);
			notifyCollectionDataChanged('menu_sync_import');
			setMessage('로컬 Import를 완료했습니다.');
		} catch (requestError: any) {
			setError(String(requestError?.message || 'Import에 실패했습니다.'));
		} finally {
			setImportLoading(false);
		}
	};

	const selectedLabels = useMemo(
		() => activeMenus.filter((item) => selectedIds.includes(item.id)).map((item) => item.label),
		[activeMenus, selectedIds],
	);

	const nasPushCommand = useMemo(() => {
		if (!bundleFileName) return '';
		const menuArgs = selectedIds.map((item) => `'${item}'`).join(',');
		const dateArgs = requiresDateScope ? ` -DateFrom '${dateFrom}' -DateTo '${dateTo}'` : '';
		return `pwsh -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\menu-sync-nas-push.ps1 -LocalApiBaseUrl '${hostCallableApiBaseUrl}' -NasApiBaseUrl '${nasApiBaseUrl}' -MenuIds @(${menuArgs}) -BundleFileName '${bundleFileName}'${dateArgs} -LocalBearerToken '<ops_admin token>' -NasBearerToken '<ops_admin token>'`;
	}, [bundleFileName, dateFrom, dateTo, hostCallableApiBaseUrl, nasApiBaseUrl, requiresDateScope, selectedIds]);

	const nasImportCommand = useMemo(() => {
		const targetFile = String(hostImportBundleName || bundleFileName).trim();
		if (!targetFile) return '';
		const bundlePathArg = isPathLike(targetFile) ? targetFile : `.\\artifacts\\menu-sync\\${targetFile}`;
		return `pwsh -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\menu-sync-nas-import.ps1 -BundlePath '${bundlePathArg}' -NasApiBaseUrl '${nasApiBaseUrl}' -BearerToken '<ops_admin token>'`;
	}, [bundleFileName, hostImportBundleName, nasApiBaseUrl]);

	const trackingGapPushCommand = useMemo(() => {
		if (!trackingOnlySelected) return '';
		return `pwsh -NoProfile -ExecutionPolicy Bypass -File .\\scripts\\menu-sync-tracking-gap-push.ps1 -LocalApiBaseUrl '${hostCallableApiBaseUrl}' -NasApiBaseUrl '${nasApiBaseUrl}' -DateFrom '${dateFrom}' -DateTo '${dateTo}' -LocalBearerToken '<ops_admin token>' -NasBearerToken '<ops_admin token>'`;
	}, [dateFrom, dateTo, hostCallableApiBaseUrl, nasApiBaseUrl, trackingOnlySelected]);

	const copyCommand = async (value: string) => {
		if (!value) return;
		try {
			await navigator.clipboard.writeText(value);
			setMessage('명령을 클립보드에 복사했습니다.');
		} catch {
			setError('클립보드 복사에 실패했습니다.');
		}
	};

	const runHostAgentSelfUpdate = async (): Promise<HostAgentVersionInfo> => {
		assertHostAgentUpdateAllowed();
		const installerUrl = new URL('/nas/Install-Analytics-HostAgent.ps1', window.location.origin).toString();
		const res = await fetch(`${HOST_AGENT_ORIGIN}/self-update`, {
			method: 'POST',
			cache: 'no-store',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({
				installerUrl,
				expectedVersion: REQUIRED_HOST_AGENT_VERSION,
				expectedManageNo: REQUIRED_HOST_AGENT_MANAGE_NO,
			}),
		});
		const data = await res.json().catch(() => ({} as any));
		if (!res.ok || data?.ok === false) throw new Error(String(data?.error || `HTTP ${res.status}`));
		const updated = await waitForHostAgent((info) => isRequiredHostAgentVersion(info) || isCompatibleMenuSyncHostAgent(info), 35_000, 1500);
		if (!updated) throw new Error('host_agent_update_timeout');
		return updated;
	};

	const ensureMenuSyncHostAgent = async (): Promise<void> => {
		let info: HostAgentVersionInfo | null = null;
		try {
			info = await readHostAgentVersion();
		} catch {
			setMessage('Host Agent가 실행되어 있지 않아 시작을 요청합니다. 외부 앱 열기 확인창이 뜨면 허용해 주세요.');
			window.location.href = HOST_AGENT_START_PROTOCOL_URL;
			info = await waitForHostAgent(() => true, 20_000);
		}

		if (!info) {
			throw new Error('Host Agent를 시작할 수 없습니다. 먼저 설정 > 데이터 수집에서 Host Agent 상태확인/재시작을 실행한 뒤 다시 시도해 주세요.');
		}

		if (info.menuSyncRunning) {
			if (isCompatibleMenuSyncHostAgent(info)) return;
			throw new Error('메뉴 동기화가 진행 중입니다. 진행 중인 동기화가 끝난 뒤 다시 시도해 주세요.');
		}

		if (isCompatibleMenuSyncHostAgent(info)) return;

		if (!isRequiredHostAgentVersion(info)) {
			setMessage(`Host Agent 업데이트가 필요합니다. ${REQUIRED_HOST_AGENT_MANAGE_NO} 적용 후 메뉴 동기화를 재시도합니다.`);
			try {
				info = await runHostAgentSelfUpdate();
				if (info.menuSyncRunning) {
					throw new Error('메뉴 동기화가 진행 중입니다. 진행 중인 동기화가 끝난 뒤 다시 시도해 주세요.');
				}
				if (isCompatibleMenuSyncHostAgent(info)) return;
			} catch (updateError: any) {
				throw new Error(`Host Agent 업데이트 실패: ${String(updateError?.message || updateError || 'self_update_failed')}`);
			}
		}

		throw new Error(menuSyncUnavailableMessage(info));
	};

	const postHostAgent = async (path: string, payload: Record<string, unknown>): Promise<HostMenuSyncResponse> => {
		if (path.startsWith('/menu-sync/')) assertNasAccessAllowed();
		const requestPayload = {
			...payload,
			requestId:
				typeof payload.requestId === 'string' && payload.requestId.trim()
					? payload.requestId.trim()
					: createMenuSyncRequestId(),
		};
		const send = async (): Promise<{ res: Response; data: HostMenuSyncResponse }> => {
			const res = await fetch(`${HOST_AGENT_ORIGIN}${path}`, {
				method: 'POST',
				headers: {
					'Content-Type': 'application/json',
				},
				body: JSON.stringify(requestPayload),
			});
			const data = normalizeHostMenuSyncResponse(await res.json().catch(() => ({})));
			return { res, data };
		};

		if (path.startsWith('/menu-sync/')) {
			await ensureMenuSyncHostAgent();
		}

		const { res, data } = await send();
		if (!res.ok || data?.ok === false) {
			const failure = new Error(menuSyncErrorMessage(res.status, data)) as Error & { hostData?: HostMenuSyncResponse };
			failure.hostData = data;
			throw failure;
		}
		return data;
	};

	const readReconcileProgress = async (): Promise<HostMenuSyncResponse | null> => {
		try {
			const res = await fetch(`${HOST_AGENT_ORIGIN}/menu-sync/progress`, { cache: 'no-store' });
			if (!res.ok) return null;
			const data = normalizeHostMenuSyncResponse(await res.json().catch(() => ({})));
			return data.windows || data.totals ? data : null;
		} catch {
			return null;
		}
	};

	const runHostNasPush = async (): Promise<void> => {
		if (!validateSelection()) return;
		setHostPushLoading(true);
		setError(null);
		setMessage(null);
		try {
			const token = await getFreshIdToken();
			const data = await postHostAgent('/menu-sync/push', {
				localApiBaseUrl: hostCallableApiBaseUrl,
				nasApiBaseUrl,
				menuIds: selectedIds,
				bundleFileName,
				localBearerToken: token,
				nasBearerToken: token,
				dateFrom: requiresDateScope ? dateFrom : '',
				dateTo: requiresDateScope ? dateTo : '',
			});
			setHostResult(data);
			setHostImportBundleName(String(data.bundlePath || bundleFileName).trim());
			notifyCollectionDataChanged('menu_sync_push');
			setMessage(`호스트에서 NAS push를 완료했습니다.${data.bundlePath ? ` 저장 번들: ${fileNameOf(data.bundlePath)}` : ''}`);
		} catch (requestError: any) {
			setHostResult({
				ok: false,
				action: 'menu-sync-push',
				bundlePath: String(hostImportBundleName || '').trim() || null,
				error: String(requestError?.message || '호스트 NAS push 실행에 실패했습니다.'),
			});
			setError(String(requestError?.message || '호스트 NAS push 실행에 실패했습니다.'));
		} finally {
			setHostPushLoading(false);
		}
	};

	const runHostDbReconcile = async (resumeFrom?: string): Promise<void> => {
		if (!validateSelection()) return;
		// 2026-12-11: 구매키워드(D-2)가 포함되면 시작일을 D-2까지 넓힌다. 이어받기(resumeFrom)는 그대로 둔다.
		const chosenFrom = requiresDateScope ? resumeFrom || dateFrom : '';
		const runFrom = requiresDateScope && !resumeFrom ? widenStartForPurchaseKeywordLag(selectedIds, chosenFrom, todayDateInputValue()) : chosenFrom;
		const widenedForPurchase = Boolean(runFrom && chosenFrom && runFrom !== chosenFrom);
		const runTo = requiresDateScope ? dateTo : '';
		const totalDays = requiresDateScope ? daysInclusive(runFrom, runTo) : 0;
		setHostReconcileLoading(true);
		setError(null);
		setMessage(null);
		setHostResult(null);
		setReconcileProgress(null);
		setHostRunSteps([
			...(widenedForPurchase
				? [`0) 구매키워드는 이틀 전 날짜까지만 나오므로 시작일을 ${chosenFrom}에서 ${runFrom}로 넓혀 동기화합니다.`]
				: []),
			totalDays > MENU_SYNC_WINDOW_DAYS
				? `1) ${totalDays}일 기간을 최대 ${MENU_SYNC_WINDOW_DAYS}일 구간 ${Math.ceil(totalDays / MENU_SYNC_WINDOW_DAYS)}개로 나눠 순서대로 처리합니다.`
				: '1) 선택 기간을 한 구간으로 처리합니다.',
			'2) 구간마다 로컬/NAS DB의 표·날짜별 데이터 지문을 비교합니다. 같으면 보내지 않습니다.',
			'3) 차이가 있는 데이터만 나눠 보내고, 받는 쪽 기존 데이터는 덮어쓰지 않습니다.',
			'4) 반영 후 다시 비교해 구간별 결과를 기록합니다. 실패하면 그 구간에서 멈춥니다.',
		]);
		let polling = true;
		const poll = async () => {
			while (polling) {
				await sleep(1500);
				if (!polling) break;
				const progress = await readReconcileProgress();
				if (polling && progress) setReconcileProgress(progress);
			}
		};
		void poll();
		try {
			const token = await getFreshIdToken();
			const data = await postHostAgent('/menu-sync/reconcile', {
				localApiBaseUrl: hostCallableApiBaseUrl,
				nasApiBaseUrl,
				menuIds: selectedIds,
				localBearerToken: token,
				nasBearerToken: token,
				dateFrom: runFrom,
				dateTo: runTo,
			});
			setHostResult(data);
			notifyCollectionDataChanged('menu_sync_reconcile');
			const totals = data.totals;
			if (totals) {
				const windowCount = data.window_count || 0;
				const remainingText = totals.remaining_units > 0 ? ` 아직 맞지 않은 묶음 ${totals.remaining_units.toLocaleString()}개가 남았습니다.` : '';
				setMessage(
					totals.applied_rows > 0
						? `로컬·NAS DB 맞춤 완료 · 구간 ${windowCount}개 · 실제 반영 ${totals.applied_rows.toLocaleString()}건 (전송 생략 ${totals.skipped_rows.toLocaleString()}건).${remainingText}`
						: `로컬·NAS DB 맞춤 완료 · 구간 ${windowCount}개 · 양쪽 데이터가 같아 비교만 하고 보내지 않았습니다.${remainingText}`,
				);
			} else {
				const total = addMenuSyncCounts(reconcileDirectionCounts(data, 'nas'), reconcileDirectionCounts(data, 'local'));
				setMessage(
					hasMenuSyncChanges(total)
						? `로컬·NAS DB 맞춤 완료 · 실제 반영 ${(total.inserted + total.updated + total.deleted).toLocaleString()}건`
						: '로컬·NAS DB 맞춤 완료 · 새로 반영한 데이터는 없었습니다.',
				);
			}
		} catch (requestError: any) {
			const hostData = (requestError?.hostData || null) as HostMenuSyncResponse | null;
			const friendly = reconcileErrorMessage(hostData?.error || requestError?.message);
			if (hostData && (hostData.windows || hostData.totals)) {
				setHostResult({ ...hostData, ok: false, action: 'menu-sync-db-reconcile' });
				const failedWindow = (hostData.windows || []).find((item) => item.status === 'failed');
				setError(
					failedWindow
						? `구간 ${padWindowNo(failedWindow.index)}/${padWindowNo(hostData.window_count || 0)} (${failedWindow.date_from} ~ ${failedWindow.date_to})에서 멈췄습니다. ${friendly}`
						: friendly,
				);
				if ((hostData.totals?.applied_rows || 0) > 0) notifyCollectionDataChanged('menu_sync_reconcile');
			} else {
				setHostResult({ ok: false, action: 'menu-sync-db-reconcile', error: friendly });
				setError(friendly);
			}
		} finally {
			polling = false;
			setReconcileProgress(null);
			setHostReconcileLoading(false);
		}
	};

	const runHostTrackingGapAnalyze = async (): Promise<void> => {
		if (!trackingOnlySelected) {
			setError('내 상품 추적 메뉴를 단독 선택한 뒤 결측 분석을 실행해 주세요.');
			return;
		}
		if (!dateFrom || !dateTo) {
			setError('내 상품 추적 결측 분석은 시작일과 종료일이 필요합니다.');
			return;
		}
		setHostGapAnalyzeLoading(true);
		setError(null);
		setMessage(null);
		try {
			const token = await getFreshIdToken();
			const data = await postHostAgent('/menu-sync/tracking-gap-analyze', {
				localApiBaseUrl: hostCallableApiBaseUrl,
				nasApiBaseUrl,
				dateFrom,
				dateTo,
				localBearerToken: token,
				nasBearerToken: token,
			});
			setHostResult(data);
			setMessage(`내 상품 추적 결측 분석을 완료했습니다. 누락 날짜 ${Number(data.missing_date_count || 0)}건`);
		} catch (requestError: any) {
			setHostResult({
				ok: false,
				action: 'menu-sync-tracking-gap-analyze',
				error: String(requestError?.message || '결측 분석 실행에 실패했습니다.'),
			});
			setError(String(requestError?.message || '결측 분석 실행에 실패했습니다.'));
		} finally {
			setHostGapAnalyzeLoading(false);
		}
	};

	const runHostTrackingGapPush = async (): Promise<void> => {
		if (!trackingOnlySelected) {
			setError('내 상품 추적 메뉴를 단독 선택한 뒤 결측 NAS 보완을 실행해 주세요.');
			return;
		}
		if (!dateFrom || !dateTo) {
			setError('내 상품 추적 결측 보완은 시작일과 종료일이 필요합니다.');
			return;
		}
		setHostGapPushLoading(true);
		setError(null);
		setMessage(null);
		try {
			const token = await getFreshIdToken();
			const data = await postHostAgent('/menu-sync/tracking-gap-push', {
				localApiBaseUrl: hostCallableApiBaseUrl,
				nasApiBaseUrl,
				dateFrom,
				dateTo,
				localBearerToken: token,
				nasBearerToken: token,
			});
			setHostResult(data);
			setHostImportBundleName(String(data.bundlePath || '').trim());
			notifyCollectionDataChanged('menu_sync_tracking_gap_push');
			setMessage(
				data.missing_date_count && Number(data.missing_date_count) > 0
					? `내 상품 추적 결측 NAS 보완을 완료했습니다. 누락 날짜 ${data.missing_date_count}건`
					: '내 상품 추적 결측이 없어 추가 반영 없이 종료했습니다.',
			);
		} catch (requestError: any) {
			setHostResult({
				ok: false,
				action: 'menu-sync-tracking-gap-push',
				error: String(requestError?.message || '결측 NAS 보완 실행에 실패했습니다.'),
			});
			setError(String(requestError?.message || '결측 NAS 보완 실행에 실패했습니다.'));
		} finally {
			setHostGapPushLoading(false);
		}
	};

	const runHostNasImport = async (): Promise<void> => {
		const targetValue = String(hostImportBundleName || '').trim();
		if (!targetValue) {
			setError('호스트에서 import할 번들 경로 또는 파일명을 입력해 주세요.');
			return;
		}
		setHostImportLoading(true);
		setError(null);
		setMessage(null);
		try {
			const token = await getFreshIdToken();
			const payload = isPathLike(targetValue)
				? {
						bundlePath: targetValue,
						nasApiBaseUrl,
						bearerToken: token,
					}
				: {
						bundleFileName: targetValue,
						nasApiBaseUrl,
						bearerToken: token,
					};
			const data = await postHostAgent('/menu-sync/import', {
				...payload,
			});
			setHostResult(data);
			setHostImportBundleName(String(data.bundlePath || targetValue).trim());
			notifyCollectionDataChanged('menu_sync_host_import');
			setMessage(`호스트에서 NAS import를 완료했습니다.${data.bundlePath ? ` 사용 번들: ${fileNameOf(data.bundlePath)}` : ''}`);
		} catch (requestError: any) {
			setHostResult({
				ok: false,
				action: 'menu-sync-import',
				bundlePath: String(targetValue || '').trim() || null,
				error: String(requestError?.message || '호스트 NAS import 실행에 실패했습니다.'),
			});
			setError(String(requestError?.message || '호스트 NAS import 실행에 실패했습니다.'));
		} finally {
			setHostImportLoading(false);
		}
	};

	const hostImportedTables = importedTablesFromHostResult(hostResult);
	const isReconcileResult = hostResult?.action === 'menu-sync-db-reconcile';
	const reconcileLocalToNasTables = hostResult?.nas_import_response?.imported_tables || [];
	const reconcileNasToLocalTables = hostResult?.local_import_response?.imported_tables || [];
	const reconcileToNasCounts = reconcileDirectionCounts(hostResult, 'nas');
	const reconcileToLocalCounts = reconcileDirectionCounts(hostResult, 'local');
	const reconcileTotalCounts = addMenuSyncCounts(reconcileToNasCounts, reconcileToLocalCounts);

	return (
		<div style={{ maxWidth: 980, margin: '0 auto' }}>
			<div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 16, marginBottom: 20 }}>
				<div>
					<div className="card-title" style={{ marginBottom: 4, fontSize: 18 }}>메뉴동기화</div>
					<p className="card-caption" style={{ marginBottom: 0 }}>
						개발 PC의 로컬 DB 데이터를 번들(zip)로 생성하고, 검증 후 NAS DB에 반영합니다.
					</p>
					<div style={{ marginTop: 8, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
						<span style={{ borderRadius: 999, padding: '3px 8px', fontSize: 12, fontWeight: 800, background: accessMode === 'local' ? '#fef3c7' : accessMode === 'nas' ? '#dcfce7' : '#e5e7eb', color: accessMode === 'local' ? '#92400e' : accessMode === 'nas' ? '#166534' : '#374151' }}>
							{accessModeLabel}
						</span>
						<span className="card-caption">
							{accessMode === 'local'
								? '현재 화면은 로컬 DB 기준입니다. NAS 반영은 아래 NAS push/import를 사용하세요.'
								: accessMode === 'nas'
									? '현재 화면은 NAS DB 기준입니다. 로컬 개발 데이터 반영 시 로컬에서 export한 번들을 import하세요.'
									: 'API 접속 환경을 확인할 수 없습니다.'}
						</span>
					</div>
				</div>
			</div>

			{message ? (
				<div style={{ marginBottom: 16, padding: '12px 16px', borderRadius: 8, border: '1px solid rgba(34,197,94,0.4)', backgroundColor: 'rgba(34,197,94,0.1)', color: '#bbf7d0' }}>
					{message}
				</div>
			) : null}
			{error ? (
				<div style={{ marginBottom: 16, padding: '12px 16px', borderRadius: 8, border: '1px solid rgba(248,113,113,0.4)', backgroundColor: 'rgba(248,113,113,0.1)', color: '#fecaca' }}>
					{error}
				</div>
			) : null}

			<div className="card" style={{ marginBottom: 16 }}>
				<div style={{ padding: '16px 20px' }}>
					<div className="card-title" style={{ marginBottom: 6 }}>동기화 대상 선택</div>
					<p className="card-caption" style={{ marginBottom: 16 }}>
						리뷰/Q&A, 내 상품 추적뿐 아니라 광고 성과, 판매/구매, 검색/쇼핑 순위, 상품 상세 메트릭까지 선택해 NAS로 반영할 수 있습니다.
					</p>
					{loadingMenus ? <div className="card-caption">메뉴 목록을 불러오는 중...</div> : null}
					<div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 12 }}>
						{menus.map((item) => {
							const checked = selectedIds.includes(item.id);
							const disabled = item.status !== 'active';
							return (
								<label key={item.id} style={{ display: 'flex', gap: 10, alignItems: 'flex-start', padding: 12, borderRadius: 8, border: '1px solid rgba(148,163,184,0.18)', backgroundColor: 'rgba(15,23,42,0.45)', cursor: disabled ? 'not-allowed' : 'pointer', opacity: disabled ? 0.55 : 1 }}>
									<input
										type="checkbox"
										aria-label={item.label}
										checked={checked}
										disabled={disabled}
										onChange={() => toggleMenu(item.id)}
									/>
									<span>
										<strong style={{ display: 'block', marginBottom: 4 }}>{item.label}</strong>
										<span style={{ display: 'block', color: '#cbd5e1', fontSize: 13 }}>{item.description || '-'}</span>
										<span style={{ display: 'block', color: '#94a3b8', fontSize: 12, marginTop: 6 }}>
											상태: {item.status === 'active' ? '사용 가능' : '준비 중'}
										</span>
									</span>
								</label>
							);
						})}
					</div>
					{requiresDateScope ? (
						<div style={{ marginTop: 16, display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
							<label style={{ display: 'block' }}>
								<span style={{ display: 'block', marginBottom: 6, color: '#cbd5e1' }}>시작일</span>
								<input aria-label="동기화 시작일" className="input" type="date" value={dateFrom} onChange={(event) => setDateFrom(event.target.value)} />
							</label>
							<label style={{ display: 'block' }}>
								<span style={{ display: 'block', marginBottom: 6, color: '#cbd5e1' }}>종료일</span>
								<input aria-label="동기화 종료일" className="input" type="date" value={dateTo} onChange={(event) => setDateTo(event.target.value)} />
							</label>
						</div>
					) : null}
					{requiresDateScope ? (
						<div style={{ marginTop: 10, display: 'grid', gap: 6 }}>
							<div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
								{[
									{ label: '최근 7일', from: kstDateInputValue(-6) },
									{ label: '최근 14일', from: kstDateInputValue(-13) },
									{ label: '최근 30일', from: kstDateInputValue(-29) },
									{ label: '올해 전체', from: startOfYearDateInputValue() },
								].map((preset) => (
									<button
										key={preset.label}
										type="button"
										className="btn-ghost"
										onClick={() => {
											setDateFrom(preset.from);
											setDateTo(todayDateInputValue());
										}}
									>
										{preset.label}
									</button>
								))}
							</div>
							<div className="card-caption">
								{(() => {
									const days = daysInclusive(dateFrom, dateTo);
									if (days === 0) return '시작일과 종료일을 확인해 주세요.';
									const windows = Math.ceil(days / MENU_SYNC_WINDOW_DAYS);
									return windows > 1
										? `선택 기간 ${days}일 · ${MENU_SYNC_WINDOW_DAYS}일을 초과하는 기간은 자동으로 ${windows}개 구간으로 나눠 순서대로 처리합니다.`
										: `선택 기간 ${days}일 · 한 구간으로 처리합니다.`;
								})()}{' '}
								양쪽 데이터가 같은 날짜는 비교만 하고 보내지 않습니다.
							</div>
						</div>
					) : null}
					<div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, marginTop: 16 }}>
						<button type="button" className="btn-ghost" onClick={() => void loadPreview()} disabled={previewLoading || selectedIds.length === 0}>
							{previewLoading ? '구성 계산 중...' : '구성 미리보기'}
						</button>
						<button type="button" className="btn-primary" onClick={() => void exportBundle()} disabled={exportLoading || selectedIds.length === 0}>
							{exportLoading ? '생성 중...' : '동기화 번들 생성'}
						</button>
					</div>
				</div>
			</div>

			<div className="card" style={{ marginBottom: 16 }}>
				<div style={{ padding: '16px 20px' }}>
					<div className="card-title" style={{ marginBottom: 6 }}>번들 정보</div>
					<div className="card-caption" style={{ marginBottom: 12 }}>
						선택 메뉴: {selectedLabels.length > 0 ? selectedLabels.join(', ') : '-'}
					</div>
					{requiresDateScope ? (
						<div className="card-caption" style={{ marginBottom: 12 }}>
							대상 기간: {dateFrom || '-'} ~ {dateTo || '-'}
						</div>
					) : null}
					{bundleFileName ? (
						<div style={{ display: 'grid', gap: 8, fontSize: 13, color: '#cbd5e1' }}>
							<div><strong>최근 브라우저 다운로드 번들:</strong> {bundleFileName}</div>
							<div><strong>생성 시각:</strong> {formatDateTime(bundleCreatedAt)}</div>
							<div><strong>최근 프로젝트 저장 경로:</strong> {hostResult?.action === 'menu-sync-export' || hostResult?.action === 'menu-sync-push' ? hostResult?.bundlePath || '-' : '-'}</div>
						</div>
					) : (
						<div className="card-caption">아직 생성된 번들이 없습니다.</div>
					)}
					{preview ? (
						<div style={{ marginTop: 14 }}>
							<div className="card-caption" style={{ marginBottom: 8 }}>
								manifest 기준 정보: {preview.schema_version} / {formatDateTime(preview.generated_at)}
							</div>
							{preview.menu_summaries.map((menu) => (
								<div key={menu.menu_id} style={{ marginBottom: 14, padding: 12, borderRadius: 8, backgroundColor: 'rgba(2,6,23,0.45)' }}>
									<div style={{ fontWeight: 700, marginBottom: 8 }}>{menu.label}</div>
									<div style={{ display: 'grid', gap: 6 }}>
										{menu.tables.map((table) => (
											<div key={table.table_name} style={{ display: 'flex', justifyContent: 'space-between', gap: 12, fontSize: 13 }}>
												<span>{table.table_name}</span>
												<span>{table.row_count}건</span>
											</div>
										))}
									</div>
								</div>
							))}
						</div>
					) : null}
				</div>
			</div>

			<div className="card" style={{ marginBottom: 16 }}>
				<div style={{ padding: '16px 20px' }}>
					<div className="card-title" style={{ marginBottom: 6 }}>로컬 Import 검증</div>
					<p className="card-caption" style={{ marginBottom: 12 }}>
						생성된 번들을 다시 로컬에 import해 idempotent 동작과 검증 로직을 확인할 수 있습니다.
					</p>
					<label style={{ display: 'block', marginBottom: 12 }}>
						<span style={{ display: 'block', marginBottom: 6, color: '#cbd5e1' }}>동기화 번들 업로드</span>
						<input
							aria-label="동기화 번들 업로드"
							type="file"
							accept=".zip,application/zip"
							onChange={(event) => setImportFile(event.target.files?.[0] || null)}
						/>
					</label>
					<button type="button" className="btn-primary" onClick={() => void runImport()} disabled={importLoading || !importFile}>
						{importLoading ? 'Import 중...' : '로컬 Import 실행'}
					</button>
					{importResult ? (
						<div style={{ marginTop: 14, display: 'grid', gap: 6 }}>
							<div style={{ fontSize: 13, color: '#cbd5e1' }}>
								동기화 상태: {syncStatusOf(importResult.imported_tables || [])}
							</div>
							{(importResult.imported_tables || []).map((table) => (
								<div key={table.table_name} style={{ fontSize: 13, color: '#cbd5e1' }}>
									{formatImportTableSummary(table)}
								</div>
							))}
						</div>
					) : null}
				</div>
			</div>

			<div className="card">
				<div style={{ padding: '16px 20px' }}>
					<div className="card-title" style={{ marginBottom: 6 }}>NAS 반영 명령</div>
					<p className="card-caption" style={{ marginBottom: 12 }}>
						기본은 로컬 DB와 NAS DB를 분석한 뒤 양방향으로 누락분을 보강해 같은 상태로 맞추는 방식입니다. 권장 NAS 값은 `http://192.168.0.50:6188/api` 입니다.
					</p>
					<label style={{ display: 'block', marginBottom: 12 }}>
						<span style={{ display: 'block', marginBottom: 6, color: '#cbd5e1' }}>NAS Base URL</span>
						<input
							className="input"
							value={nasApiBaseUrl}
							onChange={(event) => setNasApiBaseUrl(event.target.value)}
						/>
					</label>
					<div style={{ display: 'grid', gap: 12 }}>
						<div style={{ padding: 12, borderRadius: 8, border: '1px solid rgba(34,197,94,0.35)', backgroundColor: 'rgba(34,197,94,0.08)' }}>
							<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6, gap: 8, flexWrap: 'wrap' }}>
								<strong>양방향 DB 맞춤 (권장)</strong>
								<button type="button" className="btn-primary" onClick={() => void runHostDbReconcile()} disabled={hostReconcileLoading || selectedIds.length === 0}>
									{hostReconcileLoading ? '양방향 맞춤 중...' : '로컬/NAS DB 맞춤 실행'}
								</button>
							</div>
							<div className="card-caption">
								로컬과 NAS의 데이터 지문을 구간별로 비교해, 차이가 있는 데이터만 양방향으로 보냅니다. 서버 import 정책에 따라 기존 데이터는 보존하고 누락분만 보강합니다.
							</div>
							{hostReconcileLoading ? (
								<div style={{ marginTop: 10, display: 'grid', gap: 4, fontSize: 13, color: '#bbf7d0' }}>
									<strong>현재 진행 중</strong>
									{reconcileProgress ? (
										<ReconcileSummaryPanel data={reconcileProgress} running />
									) : (
										hostRunSteps.map((step) => <div key={step}>{step}</div>)
									)}
								</div>
							) : null}
							{!hostReconcileLoading && isReconcileResult && hostResult?.ok === false && (hostResult.windows || []).some((item) => item.status === 'failed') ? (
								<div style={{ marginTop: 10 }}>
									<button
										type="button"
										className="btn-primary"
										onClick={() => void runHostDbReconcile((hostResult.windows || []).find((item) => item.status === 'failed')?.date_from)}
										disabled={selectedIds.length === 0}
									>
										실패 구간부터 다시 실행
									</button>
									<div className="card-caption" style={{ marginTop: 4 }}>
										다시 실행하면 실제 DB 상태를 먼저 비교하므로, 이미 반영된 데이터는 다시 보내지 않습니다.
									</div>
								</div>
							) : null}
						</div>
						<div>
							<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
								<strong>NAS 단방향 push 명령 (수동/예외용)</strong>
								<div style={{ display: 'flex', gap: 8 }}>
									<button type="button" className="btn-ghost" onClick={() => void runHostNasPush()} disabled={!nasPushCommand || hostPushLoading}>
										{hostPushLoading ? '호스트 실행 중...' : '호스트에서 NAS push 실행'}
									</button>
									<button type="button" className="btn-ghost" onClick={() => void copyCommand(nasPushCommand)} disabled={!nasPushCommand}>명령 복사</button>
								</div>
							</div>
							<pre style={{ margin: 0, padding: 12, borderRadius: 8, backgroundColor: 'rgba(15,23,42,0.6)', color: '#cbd5e1', whiteSpace: 'pre-wrap' }}>
								{nasPushCommand || '번들을 생성하면 NAS push 명령이 표시됩니다.'}
							</pre>
						</div>
						<div>
							<label style={{ display: 'block', marginBottom: 8 }}>
								<span style={{ display: 'block', marginBottom: 6, color: '#cbd5e1' }}>호스트 import 번들 경로 또는 파일명</span>
								<input
									aria-label="호스트 import 번들 경로 또는 파일명"
									className="input"
									value={hostImportBundleName}
									onChange={(event) => setHostImportBundleName(event.target.value)}
									placeholder="예: D:\dev\ERP2-analytics\artifacts\menu-sync\menu_sync_review_qna.zip"
								/>
							</label>
							<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
								<strong>NAS import 명령</strong>
								<div style={{ display: 'flex', gap: 8 }}>
									<button type="button" className="btn-ghost" onClick={() => void runHostNasImport()} disabled={hostImportLoading || !hostImportBundleName}>
										{hostImportLoading ? '호스트 실행 중...' : '호스트에서 NAS import 실행'}
									</button>
									<button type="button" className="btn-ghost" onClick={() => void copyCommand(nasImportCommand)} disabled={!nasImportCommand}>명령 복사</button>
								</div>
							</div>
							<pre style={{ margin: 0, padding: 12, borderRadius: 8, backgroundColor: 'rgba(15,23,42,0.6)', color: '#cbd5e1', whiteSpace: 'pre-wrap' }}>
								{nasImportCommand || '번들을 생성하면 NAS import 명령이 표시됩니다.'}
							</pre>
						</div>
						{trackingOnlySelected ? (
							<div>
								<div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
									<strong>내 상품 추적 결측 보완</strong>
									<div style={{ display: 'flex', gap: 8 }}>
										<button type="button" className="btn-ghost" onClick={() => void runHostTrackingGapAnalyze()} disabled={hostGapAnalyzeLoading}>
											{hostGapAnalyzeLoading ? '분석 중...' : '호스트에서 결측 분석 실행'}
										</button>
										<button type="button" className="btn-ghost" onClick={() => void runHostTrackingGapPush()} disabled={hostGapPushLoading}>
											{hostGapPushLoading ? '보완 중...' : '호스트에서 결측 NAS 보완 실행'}
										</button>
										<button type="button" className="btn-ghost" onClick={() => void copyCommand(trackingGapPushCommand)} disabled={!trackingGapPushCommand}>
											명령 복사
										</button>
									</div>
								</div>
								<pre style={{ margin: 0, padding: 12, borderRadius: 8, backgroundColor: 'rgba(15,23,42,0.6)', color: '#cbd5e1', whiteSpace: 'pre-wrap' }}>
									{trackingGapPushCommand || '내 상품 추적을 단독 선택하면 결측 보완 명령이 표시됩니다.'}
								</pre>
							</div>
						) : null}
					</div>
					{hostResult ? (
						<div style={{ marginTop: 14, padding: 12, borderRadius: 8, backgroundColor: 'rgba(2,6,23,0.45)', color: '#cbd5e1', fontSize: 13 }}>
							<div><strong>최근 호스트 실행 상태:</strong> {hostResult.ok === false ? '실패' : '성공'}</div>
							<div><strong>최근 호스트 실행:</strong> {isReconcileResult ? '로컬/NAS DB 맞춤' : hostResult.action || '-'}</div>
							{!isReconcileResult ? (
								<div title={hostResult.bundlePath || ''}>
									<strong>프로젝트 번들 파일:</strong> {fileNameOf(hostResult.bundlePath) || '-'}
								</div>
							) : null}
							{isReconcileResult ? (
								<div style={{ marginTop: 10, padding: 10, borderRadius: 8, border: `1px solid ${hostResult.ok === false ? 'rgba(248,113,113,0.35)' : 'rgba(34,197,94,0.25)'}`, backgroundColor: hostResult.ok === false ? 'rgba(248,113,113,0.06)' : 'rgba(34,197,94,0.06)' }}>
									<div style={{ fontWeight: 800, marginBottom: 8 }}>양방향 DB 맞춤 결과</div>
									<div>선택 메뉴: {selectedLabels.length > 0 ? selectedLabels.join(', ') : (hostResult.menus || []).join(', ') || '-'}</div>
									{requiresDateScope ? <div>대상 기간: {hostResult.date_from || dateFrom || '-'} ~ {hostResult.date_to || dateTo || '-'}</div> : null}
									{hostResult.windows || hostResult.totals ? (
										<div style={{ marginTop: 6 }}>
											<ReconcileSummaryPanel data={hostResult} running={false} />
										</div>
									) : (
										<>
											<div style={{ marginTop: 6 }}>
												<strong>{'로컬 → NAS (NAS DB 반영):'}</strong> {formatMenuSyncCounts(reconcileToNasCounts)}
											</div>
											<div>
												<strong>{'NAS → 로컬 (로컬 DB 반영):'}</strong> {formatMenuSyncCounts(reconcileToLocalCounts)}
											</div>
											<div>
												<strong>실제 반영:</strong> {(reconcileTotalCounts.inserted + reconcileTotalCounts.updated + reconcileTotalCounts.deleted).toLocaleString()}건
												{hasMenuSyncChanges(reconcileTotalCounts) ? '' : ' (새로 반영한 데이터 없음)'}
											</div>
										</>
									)}
									{hostResult.ok === false && (hostResult.local_to_nas_bundlePath || hostResult.nas_to_local_bundlePath) ? (
										<div className="card-caption" style={{ marginTop: 4 }}>
											실패한 묶음 파일({fileNameOf(hostResult.local_to_nas_bundlePath || hostResult.nas_to_local_bundlePath)})은 원인 확인용으로 보관했으며, 보관 기간이 지나면 자동 정리됩니다.
										</div>
									) : null}
									<div className="card-caption" style={{ marginTop: 4 }}>
										동기화 완료는 수집 완료가 아닙니다. 각 수집 작업의 완료 여부와 자동 재수집은 수집 메뉴에서 실제 DB 데이터 기준으로 판단합니다.
									</div>
								</div>
							) : null}
							{hostRunSteps.length > 0 && hostReconcileLoading && !reconcileProgress ? (
								<div style={{ marginTop: 10, display: 'grid', gap: 4 }}>
									<strong>진행 과정</strong>
									{hostRunSteps.map((step) => (
										<div key={step}>{step}</div>
									))}
								</div>
							) : null}
							{hostResult.error ? (
								<div>
									<strong>오류:</strong> {isReconcileResult ? reconcileErrorMessage(hostResult.error) : hostResult.error}
								</div>
							) : null}
							{hostResult.detail ? <div><strong>상세:</strong> {hostResult.detail}</div> : null}
							{typeof hostResult.missing_date_count === 'number' && hostResult.action?.includes('tracking-gap') ? (
								<div><strong>누락 날짜 수:</strong> {hostResult.missing_date_count}건</div>
							) : null}
							{Array.isArray(hostResult.missing_dates) && hostResult.missing_dates.length > 0 ? (
								<div style={{ marginTop: 10 }}>
									<strong>누락 날짜</strong>
									<div style={{ marginTop: 6 }}>{hostResult.missing_dates.join(', ')}</div>
								</div>
							) : null}
							{Array.isArray(hostResult.gap_items) && hostResult.gap_items.length > 0 ? (
								<div style={{ marginTop: 10, display: 'grid', gap: 6 }}>
									<strong>결측 상세</strong>
									{hostResult.gap_items.slice(0, 12).map((item) => (
										<div key={`${item.date}-${item.table_name}`}>
											{item.date} / {item.table_name} / 누락 {item.missing_key_count}건
										</div>
									))}
									{hostResult.gap_items.length > 12 ? <div>... 외 {hostResult.gap_items.length - 12}건</div> : null}
								</div>
							) : null}
							{isReconcileResult ? (
								<div style={{ marginTop: 10, display: 'grid', gap: 10 }}>
									{[
										{ key: 'l2n', title: '로컬 → NAS 반영 표', tables: reconcileLocalToNasTables },
										{ key: 'n2l', title: 'NAS → 로컬 반영 표', tables: reconcileNasToLocalTables },
									].map((group) => {
										const changed = group.tables.filter(tableHasReportableChange);
										const unchanged = group.tables.length - changed.length;
										return (
											<div key={group.key} style={{ display: 'grid', gap: 6 }}>
												<strong>{group.title}</strong>
												{changed.map((table) => (
													<div key={`${group.key}-${table.file_name || table.table_name}`}>{formatImportTableSummary(table)}</div>
												))}
												{changed.length === 0 ? <div>새로 반영한 표 없음</div> : null}
												{unchanged > 0 ? <div className="card-caption">변경 없는 표 {unchanged}개는 생략했습니다.</div> : null}
											</div>
										);
									})}
								</div>
							) : hostImportedTables.length > 0 ? (
								<div style={{ marginTop: 10, display: 'grid', gap: 6 }}>
									<strong>최근 NAS 반영 건수</strong>
									{hostImportedTables.map((table) => (
										<div key={table.table_name}>
											{formatImportTableSummary(table)}
										</div>
									))}
								</div>
							) : null}
							{hostResult.output ? (
								<details style={{ marginTop: 10 }}>
									<summary style={{ cursor: 'pointer', color: '#94a3b8' }}>실행 기록 원문 보기</summary>
									<pre style={{ marginTop: 8, padding: 12, borderRadius: 8, backgroundColor: 'rgba(15,23,42,0.6)', color: '#cbd5e1', whiteSpace: 'pre-wrap' }}>
										{hostResult.output}
									</pre>
								</details>
							) : null}
						</div>
					) : null}
				</div>
			</div>
		</div>
	);
}
