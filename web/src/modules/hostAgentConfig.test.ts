import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { HostAgentConfigError, resolveHostAgentConfig } from './hostAgentConfig';

const ISOLATED = {
	VITE_HOST_AGENT_MODE: 'isolated',
	VITE_HOST_AGENT_ORIGIN: 'http://127.0.0.1:9231',
	VITE_HOST_AGENT_AUTO_UPDATE: '0',
	VITE_HOST_CHROME_CDP_PORT: '9224',
};

describe('resolveHostAgentConfig', () => {
	it('keeps the production defaults with screen-triggered updates off when no mode is set', () => {
		expect(resolveHostAgentConfig({})).toEqual({
			mode: 'default',
			origin: 'http://127.0.0.1:9230',
			chromeCdpPort: 9223,
			autoUpdateEnabled: false,
		});
		expect(resolveHostAgentConfig({ VITE_HOST_AGENT_AUTO_UPDATE: '' }).autoUpdateEnabled).toBe(false);
		expect(resolveHostAgentConfig({ VITE_HOST_AGENT_AUTO_UPDATE: '0' }).autoUpdateEnabled).toBe(false);
		expect(resolveHostAgentConfig({ VITE_HOST_AGENT_ORIGIN: 'http://127.0.0.1:9231' }).origin).toBe('http://127.0.0.1:9230');
	});

	it('enables production updates only on an explicit opt-in', () => {
		expect(resolveHostAgentConfig({ VITE_HOST_AGENT_AUTO_UPDATE: '1' }).autoUpdateEnabled).toBe(true);
		expect(() => resolveHostAgentConfig({ VITE_HOST_AGENT_AUTO_UPDATE: 'true' })).toThrow(HostAgentConfigError);
	});

	it('pins the isolated build to its own agent with updates off', () => {
		expect(resolveHostAgentConfig(ISOLATED)).toEqual({
			mode: 'isolated',
			origin: 'http://127.0.0.1:9231',
			chromeCdpPort: 9224,
			autoUpdateEnabled: false,
		});
	});

	it.each([
		['missing origin', { ...ISOLATED, VITE_HOST_AGENT_ORIGIN: '' }],
		['production agent port', { ...ISOLATED, VITE_HOST_AGENT_ORIGIN: 'http://127.0.0.1:9230' }],
		['non-loopback host', { ...ISOLATED, VITE_HOST_AGENT_ORIGIN: 'http://192.168.0.10:9231' }],
		['localhost alias', { ...ISOLATED, VITE_HOST_AGENT_ORIGIN: 'http://localhost:9231' }],
		['origin with path', { ...ISOLATED, VITE_HOST_AGENT_ORIGIN: 'http://127.0.0.1:9231/x' }],
		['garbage origin', { ...ISOLATED, VITE_HOST_AGENT_ORIGIN: 'not a url' }],
		['auto update missing', { ...ISOLATED, VITE_HOST_AGENT_AUTO_UPDATE: '' }],
		['auto update on', { ...ISOLATED, VITE_HOST_AGENT_AUTO_UPDATE: '1' }],
		['cdp missing', { ...ISOLATED, VITE_HOST_CHROME_CDP_PORT: '' }],
		['production cdp port', { ...ISOLATED, VITE_HOST_CHROME_CDP_PORT: '9223' }],
		['cdp not a number', { ...ISOLATED, VITE_HOST_CHROME_CDP_PORT: '92x4' }],
		['unknown mode', { ...ISOLATED, VITE_HOST_AGENT_MODE: 'test' }],
	])('rejects isolated config with %s instead of falling back to 9230', (_label, env) => {
		expect(() => resolveHostAgentConfig(env)).toThrow(HostAgentConfigError);
	});
});

describe('host agent references', () => {
	const modulesDir = path.resolve(__dirname);
	const sources: string[] = [];
	const walk = (dir: string) => {
		for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
			const full = path.join(dir, entry.name);
			if (entry.isDirectory()) {
				if (entry.name !== '__fixtures__') walk(full);
			} else if (/\.(ts|tsx)$/.test(entry.name) && !/\.test\.(ts|tsx)$/.test(entry.name) && entry.name !== 'hostAgentConfig.ts') {
				sources.push(full);
			}
		}
	};
	walk(modulesDir);

	it('reaches the agent only through hostAgentConfig', () => {
		const offenders = sources.filter((file) => /127\.0\.0\.1:9230|localhost:9230/.test(fs.readFileSync(file, 'utf8')));
		expect(offenders.map((f) => path.relative(modulesDir, f))).toEqual([]);
	});

	it('guards every self-update call site', () => {
		const callers = sources.filter((file) => fs.readFileSync(file, 'utf8').includes('/self-update'));
		expect(callers.length).toBeGreaterThan(0);
		for (const file of callers) {
			const src = fs.readFileSync(file, 'utf8');
			expect(/assertHostAgentUpdateAllowed\(\)|HOST_AGENT_AUTO_UPDATE_ENABLED/.test(src), path.relative(modulesDir, file)).toBe(true);
		}
	});
});
