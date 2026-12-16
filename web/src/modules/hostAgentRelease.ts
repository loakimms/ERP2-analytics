export const REQUIRED_HOST_AGENT_VERSION = '2026.12.17-seller-center-layout';
export const REQUIRED_HOST_AGENT_MANAGE_NO = '20261217-0930';

// Mirrors the server-owned COLLECTOR_AGENT_RELEASE_CAPABILITIES table; the server check is authoritative.
// Releases are matched exactly; manage numbers are never compared by size.
export const VISIT_PATH_CAPABLE_AGENT_RELEASES: ReadonlyArray<{ version: string; manageNo: string }> = [
	{ version: '2026.11.12-purchase-query-path-basis', manageNo: '20261112-1810' },
	{ version: '2026.11.12-review-excel-download-selector', manageNo: '20261112-2352' },
	{ version: '2026.11.13-review-excel-iframe-document', manageNo: '20261113-0045' },
	{ version: '2026.11.13-review-excel-iframe-priority', manageNo: '20261113-0050' },
	{ version: '2026.11.13-review-excel-self-update', manageNo: '20261113-0849' },
	{ version: '2026.11.13-review-query-date-runtime', manageNo: '20261113-1256' },
	{ version: '2026.11.13-nas-self-update', manageNo: '20261113-1322' },
	{ version: '2026.11.13-review-calendar-pick', manageNo: '20261113-1348' },
	{ version: '2026.11.13-self-update-restart', manageNo: '20261113-1353' },
	{ version: '2026.11.13-purchase-query-session-reuse', manageNo: '20261113-1431' },
	{ version: '2026.11.13-purchase-query-session-reuse-installer-fix', manageNo: '20261113-1450' },
	{ version: '2026.11.13-purchase-query-session-reuse-installer-marker', manageNo: '20261113-1456' },
	{ version: '2026.11.13-purchase-query-session-reuse-installer-comment-fix', manageNo: '20261113-1508' },
	{ version: '2026.11.13-review-auto-post-agent-bridge', manageNo: '20261113-1621' },
	{ version: '2026.11.14-online-sales-auto-collection', manageNo: '20261114-1635' },
	{ version: '2026.11.15-online-sales-cdp-release-fix', manageNo: '20261115-2245' },
	{ version: '2026.11.15-online-sales-togle-filter-fix', manageNo: '20261115-2325' },
	{ version: '2026.11.19-coupang-login-click-fix', manageNo: '20261119-0920' },
	{ version: '2026.11.19-coupang-xauth-fallback-fix', manageNo: '20261119-1056' },
	{ version: '2026.11.19-host-agent-updater-task-fix', manageNo: '20261119-1359' },
	{ version: '2026.11.19-coupang-xauth-submit-fix', manageNo: '20261119-1545' },
	{ version: '2026.11.19-coupang-xauth-deep-login-fix', manageNo: '20261119-2155' },
	{ version: '2026.11.20-coupang-xauth-dom-login-fix', manageNo: '20261120-0938' },
	{ version: '2026.11.20-coupang-xauth-dom-wait-fix', manageNo: '20261120-1308' },
	{ version: '2026.11.24-rank-no-card-guard', manageNo: '20261124-1430' },
	{ version: '2026.11.24-rank-lex-theme-fix', manageNo: '20261124-1510' },
	{ version: '2026.11.24-rank-ui-search-entry', manageNo: '20261124-1600' },
	{ version: '2026.11.24-rank-integrated-entry', manageNo: '20261124-1900' },
	{ version: '2026.11.24-rank-lexical-multi-source', manageNo: '20261124-2130' },
	{ version: '2026.11.25-gfa-report-unit-guard', manageNo: '20261125-1000' },
	{ version: '2026.11.25-gfa-request-list-refresh', manageNo: '20261125-1400' },
	{ version: '2026.11.26-rank-click-window-restore', manageNo: '20261126-1000' },
	{ version: '2026.11.26-rank-click-target-guard', manageNo: '20261126-1500' },
	{ version: '2026.11.27-rank-tab-front', manageNo: '20261127-1000' },
	{ version: '2026.11.27-input-tab-front', manageNo: '20261127-1500' },
	{ version: '2026.12.02-single-agent-d1', manageNo: '20261202-2330' },
	{ version: '2026.12.03-single-agent-d1-nb', manageNo: '20261203-1330' },
	{ version: '2026.12.05-gdf-review-recovery', manageNo: '20261205-2345' },
	{ version: '2026.12.06-togle-no-data-recheck', manageNo: '20261206-2300' },
	{ version: '2026.12.07-update-lifecycle-k', manageNo: '20261207-1700' },
	{ version: '2026.12.07-menu-sync-l2', manageNo: '20261207-1900' },
	{ version: '2026.12.07-query-product-m', manageNo: '20261207-2200' },
	{ version: '2026.12.08-query-basis-m3', manageNo: '20261208-0100' },
	{ version: '2026.12.08-menu-sync-l3', manageNo: '20261208-1500' },
	{ version: '2026.12.17-seller-center-layout', manageNo: '20261217-0930' },
];

// Update decisions only: an Agent newer than this screen's required release must not be asked to self-update
// (the screen is stale; reloading it fixes the mismatch). Capability checks above stay exact-match.
export function isHostAgentNewerThanRequired(manageNo: string | null | undefined): boolean {
	const m = String(manageNo || '').trim();
	if (!/^\d{8}-\d{4}$/.test(m) || !/^\d{8}-\d{4}$/.test(REQUIRED_HOST_AGENT_MANAGE_NO)) return false;
	return m > REQUIRED_HOST_AGENT_MANAGE_NO;
}

export const VISIT_PATH_UNSUPPORTED_AGENT_MESSAGE =
	'현재 Host Agent에서는 스토어 방문 경로 수집을 지원하지 않습니다. 지원되는 Agent로 업데이트한 후 실행할 수 있습니다.';

export function isVisitPathCapableRelease(version: string | null | undefined, manageNo: string | null | undefined): boolean {
	const v = String(version || '').trim();
	const m = String(manageNo || '').trim();
	if (!v || !m) return false;
	return VISIT_PATH_CAPABLE_AGENT_RELEASES.some((release) => release.version === v && release.manageNo === m);
}

