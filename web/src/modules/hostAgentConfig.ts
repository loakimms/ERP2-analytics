export const PRODUCTION_HOST_AGENT_ORIGIN = 'http://127.0.0.1:9230';
export const PRODUCTION_HOST_CHROME_CDP_PORT = 9223;

export type HostAgentEnv = {
	VITE_HOST_AGENT_MODE?: string;
	VITE_HOST_AGENT_ORIGIN?: string;
	VITE_HOST_AGENT_AUTO_UPDATE?: string;
	VITE_HOST_CHROME_CDP_PORT?: string;
};

export type HostAgentConfig = {
	mode: 'default' | 'isolated';
	origin: string;
	chromeCdpPort: number;
	autoUpdateEnabled: boolean;
};

export class HostAgentConfigError extends Error {}

const PRODUCTION_AGENT_PORT = '9230';

function text(v: unknown): string {
	return typeof v === 'string' ? v.trim() : '';
}

function parseLoopbackOrigin(raw: string): URL {
	let url: URL;
	try {
		url = new URL(raw);
	} catch {
		throw new HostAgentConfigError(`VITE_HOST_AGENT_ORIGIN 형식 오류: ${raw}`);
	}
	if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port || url.pathname !== '/' || url.search || url.hash) {
		throw new HostAgentConfigError(`VITE_HOST_AGENT_ORIGIN은 http://127.0.0.1:<port> 형식이어야 합니다: ${raw}`);
	}
	return url;
}

/**
 * 운영 빌드는 VITE_HOST_AGENT_AUTO_UPDATE=1일 때만 화면에서 Agent 업데이트를 실행한다.
 * 격리 빌드(VITE_HOST_AGENT_MODE=isolated)는 운영 Agent(9230)/운영 Chrome(9223)을 가리킬 수 없고
 * 자동 업데이트를 켤 수 없다. 값이 없거나 잘못되면 운영 기본값으로 대체하지 않고 오류를 던진다.
 */
export function resolveHostAgentConfig(env: HostAgentEnv): HostAgentConfig {
	const mode = text(env.VITE_HOST_AGENT_MODE);
	if (!mode) {
		const autoUpdate = text(env.VITE_HOST_AGENT_AUTO_UPDATE);
		if (autoUpdate && autoUpdate !== '0' && autoUpdate !== '1') {
			throw new HostAgentConfigError(`VITE_HOST_AGENT_AUTO_UPDATE 값 오류: ${autoUpdate} (허용: 0, 1)`);
		}
		return {
			mode: 'default',
			origin: PRODUCTION_HOST_AGENT_ORIGIN,
			chromeCdpPort: PRODUCTION_HOST_CHROME_CDP_PORT,
			autoUpdateEnabled: autoUpdate === '1',
		};
	}
	if (mode !== 'isolated') {
		throw new HostAgentConfigError(`VITE_HOST_AGENT_MODE 값 오류: ${mode} (허용: isolated)`);
	}
	const originRaw = text(env.VITE_HOST_AGENT_ORIGIN);
	if (!originRaw) throw new HostAgentConfigError('격리 빌드에는 VITE_HOST_AGENT_ORIGIN이 필요합니다.');
	const origin = parseLoopbackOrigin(originRaw);
	if (origin.port === PRODUCTION_AGENT_PORT) {
		throw new HostAgentConfigError('격리 빌드는 운영 Host Agent 포트(9230)를 사용할 수 없습니다.');
	}
	if (text(env.VITE_HOST_AGENT_AUTO_UPDATE) !== '0') {
		throw new HostAgentConfigError('격리 빌드는 VITE_HOST_AGENT_AUTO_UPDATE=0 이어야 합니다.');
	}
	const cdpRaw = text(env.VITE_HOST_CHROME_CDP_PORT);
	const cdpPort = Number(cdpRaw);
	if (!/^\d+$/.test(cdpRaw) || cdpPort < 1024 || cdpPort > 65535) {
		throw new HostAgentConfigError(`격리 빌드에는 올바른 VITE_HOST_CHROME_CDP_PORT가 필요합니다: ${cdpRaw || '(없음)'}`);
	}
	if (cdpPort === PRODUCTION_HOST_CHROME_CDP_PORT) {
		throw new HostAgentConfigError('격리 빌드는 운영 Host Chrome CDP 포트(9223)를 사용할 수 없습니다.');
	}
	return { mode: 'isolated', origin: origin.origin, chromeCdpPort: cdpPort, autoUpdateEnabled: false };
}

export const HOST_AGENT_CONFIG: HostAgentConfig = resolveHostAgentConfig((import.meta.env ?? {}) as HostAgentEnv);
export const HOST_AGENT_ORIGIN = HOST_AGENT_CONFIG.origin;
export const HOST_CHROME_CDP_PORT = HOST_AGENT_CONFIG.chromeCdpPort;
export const HOST_AGENT_AUTO_UPDATE_ENABLED = HOST_AGENT_CONFIG.autoUpdateEnabled;
export const HOST_AGENT_HOSTPORT = new URL(HOST_AGENT_ORIGIN).host;

export const HOST_AGENT_UPDATE_DISABLED_MESSAGE =
	HOST_AGENT_CONFIG.mode === 'isolated'
		? '격리 테스트 빌드에서는 Host Agent 자동/수동 업데이트가 비활성화되어 있습니다. 버전이 다르면 테스트 Agent를 직접 맞춰 주세요.'
		: '화면에서 Host Agent를 설치·업데이트하지 않습니다. 버전이 다르면 승인된 수동 업데이트 절차로 맞춰 주세요.';

export function assertHostAgentUpdateAllowed(): void {
	if (!HOST_AGENT_AUTO_UPDATE_ENABLED) throw new HostAgentConfigError(HOST_AGENT_UPDATE_DISABLED_MESSAGE);
}
