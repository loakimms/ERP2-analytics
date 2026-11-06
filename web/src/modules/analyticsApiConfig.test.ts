import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { AnalyticsApiConfigError, resolveAnalyticsApiConfig } from './analyticsApiConfig';

const ISOLATED = {
	VITE_HOST_AGENT_MODE: 'isolated',
	VITE_ANALYTICS_API_BASE_URL: '/api',
	VITE_ANALYTICS_LOCAL_API_ORIGIN: 'http://127.0.0.1:7189',
};

describe('resolveAnalyticsApiConfig', () => {
	it('keeps the production defaults when no mode is set', () => {
		expect(resolveAnalyticsApiConfig({})).toEqual({
			mode: 'default',
			apiBaseUrl: 'http://localhost:5189',
			localApiOrigin: 'http://localhost:5189',
			nasAccessAllowed: true,
		});
		expect(resolveAnalyticsApiConfig({ VITE_ANALYTICS_API_BASE_URL: '/api', VITE_ANALYTICS_LOCAL_API_ORIGIN: 'http://127.0.0.1:7189' })).toEqual({
			mode: 'default',
			apiBaseUrl: '/api',
			localApiOrigin: 'http://localhost:5189',
			nasAccessAllowed: true,
		});
	});

	it('pins the isolated build to its own API with NAS off', () => {
		expect(resolveAnalyticsApiConfig(ISOLATED)).toEqual({
			mode: 'isolated',
			apiBaseUrl: '/api',
			localApiOrigin: 'http://127.0.0.1:7189',
			nasAccessAllowed: false,
		});
		expect(resolveAnalyticsApiConfig({ ...ISOLATED, VITE_ANALYTICS_API_BASE_URL: 'http://localhost:7189/' }).apiBaseUrl).toBe('http://localhost:7189');
	});

	it.each([
		['missing local origin', { ...ISOLATED, VITE_ANALYTICS_LOCAL_API_ORIGIN: '' }],
		['production api port', { ...ISOLATED, VITE_ANALYTICS_LOCAL_API_ORIGIN: 'http://localhost:5189' }],
		['production web port', { ...ISOLATED, VITE_ANALYTICS_LOCAL_API_ORIGIN: 'http://127.0.0.1:5188' }],
		['nas port', { ...ISOLATED, VITE_ANALYTICS_LOCAL_API_ORIGIN: 'http://127.0.0.1:6189' }],
		['non-loopback host', { ...ISOLATED, VITE_ANALYTICS_LOCAL_API_ORIGIN: 'http://192.168.0.50:7189' }],
		['origin with path', { ...ISOLATED, VITE_ANALYTICS_LOCAL_API_ORIGIN: 'http://127.0.0.1:7189/api' }],
		['garbage origin', { ...ISOLATED, VITE_ANALYTICS_LOCAL_API_ORIGIN: 'not a url' }],
		['missing api base', { ...ISOLATED, VITE_ANALYTICS_API_BASE_URL: '' }],
		['api base on production port', { ...ISOLATED, VITE_ANALYTICS_API_BASE_URL: 'http://localhost:5189' }],
		['api base on nas', { ...ISOLATED, VITE_ANALYTICS_API_BASE_URL: 'http://192.168.0.50:6188/api' }],
		['protocol-relative api base', { ...ISOLATED, VITE_ANALYTICS_API_BASE_URL: '//192.168.0.50:6188/api' }],
		['unknown mode', { ...ISOLATED, VITE_HOST_AGENT_MODE: 'test' }],
	])('rejects isolated config with %s instead of falling back to 5189', (_label, env) => {
		expect(() => resolveAnalyticsApiConfig(env)).toThrow(AnalyticsApiConfigError);
	});
});

describe('analytics API references', () => {
	const modulesDir = path.resolve(__dirname);
	const sources: string[] = [];
	const walk = (dir: string) => {
		for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
			const full = path.join(dir, entry.name);
			if (entry.isDirectory()) {
				if (entry.name !== '__fixtures__') walk(full);
			} else if (/\.(ts|tsx)$/.test(entry.name) && !/\.test\.(ts|tsx)$/.test(entry.name) && !/testUtils\.tsx?$/.test(entry.name) && entry.name !== 'analyticsApiConfig.ts') {
				sources.push(full);
			}
		}
	};
	walk(modulesDir);
	const read = (rel: string) => fs.readFileSync(path.join(modulesDir, rel), 'utf8');

	it('reaches the production local API only through analyticsApiConfig', () => {
		const offenders = sources.filter((file) => /(localhost|127\.0\.0\.1):5189/.test(fs.readFileSync(file, 'utf8')));
		expect(offenders.map((f) => path.relative(modulesDir, f))).toEqual([]);
	});

	it('builds NAS request URLs only through the guarded helper in AppShell', () => {
		const lines = read('layout/AppShell.tsx').split('\n');
		const nasUrlLines = lines.filter((line) => line.includes(':6188/api'));
		const unguarded = nasUrlLines.filter((line) => !/return `http:\/\/\$\{nasHost\}:6188\/api`;/.test(line) && !line.includes('expectedBackgroundApiBaseUrl'));
		expect(unguarded).toEqual([]);
		expect(read('layout/AppShell.tsx')).toMatch(/const nasApiBase = \(\): string => \{\s*assertNasAccessAllowed\(\);/);
	});

	it('blocks host-agent menu sync (NAS) calls in isolated builds', () => {
		expect(read('settings/MenuSyncView.tsx')).toMatch(/postHostAgent = async[^\n]*\n\s*if \(path\.startsWith\('\/menu-sync\/'\)\) assertNasAccessAllowed\(\);/);
	});
});
