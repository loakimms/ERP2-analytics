import { describe, expect, it } from 'vitest';
import {
	REQUIRED_HOST_AGENT_MANAGE_NO,
	REQUIRED_HOST_AGENT_VERSION,
	VISIT_PATH_CAPABLE_AGENT_RELEASES,
	isVisitPathCapableRelease,
} from './hostAgentRelease';

describe('isVisitPathCapableRelease', () => {
	it('allows only the exact approved release', () => {
		expect(isVisitPathCapableRelease('2026.11.12-purchase-query-path-basis', '20261112-1810')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.12-review-excel-download-selector', '20261112-2352')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-review-excel-iframe-document', '20261113-0045')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-review-excel-iframe-priority', '20261113-0050')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-review-excel-self-update', '20261113-0849')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-review-query-date-runtime', '20261113-1256')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-nas-self-update', '20261113-1322')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-review-calendar-pick', '20261113-1348')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-self-update-restart', '20261113-1353')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-purchase-query-session-reuse', '20261113-1431')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-purchase-query-session-reuse-installer-fix', '20261113-1450')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-purchase-query-session-reuse-installer-marker', '20261113-1456')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-purchase-query-session-reuse-installer-comment-fix', '20261113-1508')).toBe(true);
		expect(isVisitPathCapableRelease('2026.11.13-review-auto-post-agent-bridge', '20261113-1621')).toBe(true);
	});

	it('requires the required Host Agent release to be visit-path capable', () => {
		expect(isVisitPathCapableRelease(REQUIRED_HOST_AGENT_VERSION, REQUIRED_HOST_AGENT_MANAGE_NO)).toBe(true);
	});

	it('blocks legacy releases regardless of manage-number size', () => {
		expect(isVisitPathCapableRelease('2026.10.19-page-metrics-badge-sampling', '20261019-1310')).toBe(false);
		expect(isVisitPathCapableRelease('2026.10.22-store-visit-path-excel', '20261022-2310')).toBe(false);
		expect(isVisitPathCapableRelease('2026.10.24-local-admin-update-only', '20261024-1300')).toBe(false);
		expect(isVisitPathCapableRelease('2099.12.31-future', '20991231-9999')).toBe(false);
	});

	it('blocks mismatched pairs and unknown values', () => {
		expect(isVisitPathCapableRelease('2026.11.12-purchase-query-path-basis', '20261024-1931')).toBe(false);
		expect(isVisitPathCapableRelease('2026.10.24-local-admin-update-only', '20261112-1810')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.12-review-excel-download-selector', '20261112-1810')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-review-excel-iframe-document', '20261112-2352')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-review-excel-iframe-priority', '20261113-0045')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-review-excel-self-update', '20261113-0050')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-review-query-date-runtime', '20261113-0849')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-review-calendar-pick', '20261113-1322')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-self-update-restart', '20261113-1348')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-purchase-query-session-reuse', '20261113-1353')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-purchase-query-session-reuse-installer-fix', '20261113-1431')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-purchase-query-session-reuse-installer-marker', '20261113-1450')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-purchase-query-session-reuse-installer-comment-fix', '20261113-1456')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.13-review-auto-post-agent-bridge', '20261113-1508')).toBe(false);
		expect(isVisitPathCapableRelease('', '20261112-1810')).toBe(false);
		expect(isVisitPathCapableRelease('2026.11.12-purchase-query-path-basis', null)).toBe(false);
		expect(isVisitPathCapableRelease(undefined, undefined)).toBe(false);
	});

	it('keeps the approved list explicit', () => {
		expect(VISIT_PATH_CAPABLE_AGENT_RELEASES).toEqual([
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
		]);
	});
});

