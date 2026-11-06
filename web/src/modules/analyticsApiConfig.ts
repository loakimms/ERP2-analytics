export const PRODUCTION_LOCAL_API_ORIGIN = 'http://localhost:5189';

/** 운영 로컬 Web/API(5188/5189)와 NAS Web/API(6188/6189). 격리 빌드는 이 포트를 가리킬 수 없다. */
const PRODUCTION_API_PORTS = new Set(['5188', '5189', '6188', '6189']);

export type AnalyticsApiEnv = {
	VITE_HOST_AGENT_MODE?: string;
	VITE_ANALYTICS_API_BASE_URL?: string;
	VITE_ANALYTICS_LOCAL_API_ORIGIN?: string;
};

export type AnalyticsApiConfig = {
	mode: 'default' | 'isolated';
	apiBaseUrl: string;
	localApiOrigin: string;
	nasAccessAllowed: boolean;
};

export class AnalyticsApiConfigError extends Error {}

function text(v: unknown): string {
	return typeof v === 'string' ? v.trim() : '';
}

function parseIsolatedLoopback(name: string, raw: string, opts: { allowPath: boolean }): URL {
	let url: URL;
	try {
		url = new URL(raw);
	} catch {
		throw new AnalyticsApiConfigError(`${name} 형식 오류: ${raw}`);
	}
	const loopback = url.hostname === '127.0.0.1' || url.hostname === 'localhost';
	const pathOk = opts.allowPath ? true : url.pathname === '/';
	if (url.protocol !== 'http:' || !loopback || !url.port || !pathOk || url.search || url.hash) {
		throw new AnalyticsApiConfigError(`${name}은 http://127.0.0.1:<port> 형식이어야 합니다: ${raw}`);
	}
	if (PRODUCTION_API_PORTS.has(url.port)) {
		throw new AnalyticsApiConfigError(`격리 빌드는 운영 API 포트(${url.port})를 사용할 수 없습니다: ${name}`);
	}
	return url;
}

/**
 * 격리 빌드(VITE_HOST_AGENT_MODE=isolated)는 운영 API(5189)·운영 NAS(6188)를 가리킬 수 없다.
 * 값이 없거나 잘못되면 운영 기본값으로 대체하지 않고 오류를 던진다.
 */
export function resolveAnalyticsApiConfig(env: AnalyticsApiEnv): AnalyticsApiConfig {
	const mode = text(env.VITE_HOST_AGENT_MODE);
	if (!mode) {
		return {
			mode: 'default',
			apiBaseUrl: env.VITE_ANALYTICS_API_BASE_URL ?? PRODUCTION_LOCAL_API_ORIGIN,
			localApiOrigin: PRODUCTION_LOCAL_API_ORIGIN,
			nasAccessAllowed: true,
		};
	}
	if (mode !== 'isolated') {
		throw new AnalyticsApiConfigError(`VITE_HOST_AGENT_MODE 값 오류: ${mode} (허용: isolated)`);
	}
	const localRaw = text(env.VITE_ANALYTICS_LOCAL_API_ORIGIN);
	if (!localRaw) throw new AnalyticsApiConfigError('격리 빌드에는 VITE_ANALYTICS_LOCAL_API_ORIGIN이 필요합니다.');
	const local = parseIsolatedLoopback('VITE_ANALYTICS_LOCAL_API_ORIGIN', localRaw, { allowPath: false });

	const baseRaw = text(env.VITE_ANALYTICS_API_BASE_URL);
	if (!baseRaw) throw new AnalyticsApiConfigError('격리 빌드에는 VITE_ANALYTICS_API_BASE_URL이 필요합니다.');
	let apiBaseUrl: string;
	if (baseRaw.startsWith('/') && !baseRaw.startsWith('//')) {
		apiBaseUrl = baseRaw;
	} else {
		parseIsolatedLoopback('VITE_ANALYTICS_API_BASE_URL', baseRaw, { allowPath: true });
		apiBaseUrl = baseRaw.replace(/\/$/, '');
	}
	return { mode: 'isolated', apiBaseUrl, localApiOrigin: local.origin, nasAccessAllowed: false };
}

export const ANALYTICS_API_CONFIG: AnalyticsApiConfig = resolveAnalyticsApiConfig((import.meta.env ?? {}) as AnalyticsApiEnv);
export const ANALYTICS_API_BASE_URL = ANALYTICS_API_CONFIG.apiBaseUrl;
export const LOCAL_ANALYTICS_API_ORIGIN = ANALYTICS_API_CONFIG.localApiOrigin;
export const NAS_ACCESS_ALLOWED = ANALYTICS_API_CONFIG.nasAccessAllowed;

export const NAS_ACCESS_DISABLED_MESSAGE = '격리 테스트 빌드에서는 NAS(운영) 서버 연결이 비활성화되어 있습니다.';

export function assertNasAccessAllowed(): void {
	if (!NAS_ACCESS_ALLOWED) throw new AnalyticsApiConfigError(NAS_ACCESS_DISABLED_MESSAGE);
}
