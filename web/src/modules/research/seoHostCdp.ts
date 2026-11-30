import axios from 'axios';

export type SeoHostCdpRequestOptions = {
	headers?: Record<string, string>;
	params?: Record<string, string>;
};

const HOST_AGENT_LOCAL_ORIGIN = 'http://127.0.0.1:9230';
const HOST_AGENT_START_PROTOCOL_URL = 'erp2-analytics-host-agent://start';

function isLocalWebHost(host: string): boolean {
	return !host || host === 'localhost' || host === '127.0.0.1';
}

// Host Agent는 이미 켜진 Chrome의 첫 탭을 start_url로 이동시킨다. 쇼핑 검색 주소를 직접 열면 캡차가 뜨므로
// 서버 수집과 같은 진입점(모바일 네이버 메인)만 연다.
export const SEO_HOST_CHROME_START_URL = 'https://m.naver.com/';

function delay(ms: number): Promise<void> {
	return new Promise((resolve) => setTimeout(resolve, ms));
}

async function readHostAgentPrimaryIp(timeoutMs = 1500): Promise<string> {
	const res = await axios.get(`${HOST_AGENT_LOCAL_ORIGIN}/network-info`, { timeout: timeoutMs });
	return String((res.data as any)?.primaryIp || '').trim();
}

function requestHostAgentStart(): void {
	try {
		window.location.href = HOST_AGENT_START_PROTOCOL_URL;
	} catch {
		// 후속 대기 로직에서 프로토콜 실행 실패를 사용자에게 설명한다.
	}
}

async function waitForHostAgentPrimaryIp(totalTimeoutMs = 20_000): Promise<string> {
	const deadline = Date.now() + totalTimeoutMs;
	let lastError = '';
	while (Date.now() < deadline) {
		try {
			const ip = await readHostAgentPrimaryIp(1200);
			if (ip) return ip;
			lastError = 'primaryIp_empty';
		} catch (e: any) {
			lastError = e?.message || String(e || '');
		}
		await delay(700);
	}
	throw new Error(lastError || '127.0.0.1:9230 확인 필요');
}

function isHostAgentConnectionError(e: any): boolean {
	return !e?.response;
}

async function startHostChrome(): Promise<void> {
	try {
		const qs = new URLSearchParams();
		qs.set('port', '9223');
		qs.set('profile_dir', 'Default');
		qs.set('start_url', SEO_HOST_CHROME_START_URL);
		await axios.post(`${HOST_AGENT_LOCAL_ORIGIN}/start-host-chrome?${qs.toString()}`, null, { timeout: 12000 });
	} catch (e: any) {
		const detail = e?.response?.data?.error || e?.response?.data?.hint || e?.message || 'Host Chrome 실행 실패';
		throw new Error(`Host Chrome 실행 실패: ${detail}`);
	}
}

async function startHostChromeWithAgentStart(): Promise<void> {
	try {
		await startHostChrome();
	} catch (e: any) {
		if (!isHostAgentConnectionError(e)) throw e;
		requestHostAgentStart();
		await waitForHostAgentPrimaryIp();
		await startHostChrome();
	}
}

export async function seoHostCdpRequestOptions(): Promise<SeoHostCdpRequestOptions> {
	const host = String(window.location?.hostname || '').trim();
	if (isLocalWebHost(host)) {
		// 로컬 API도 Host Chrome(9223)에 붙는다. 꺼져 있으면 컨테이너 브라우저로 넘어가 로그인 화면에서 실패한다.
		await startHostChromeWithAgentStart();
		return {};
	}

	let ip = '';
	try {
		ip = await readHostAgentPrimaryIp();
	} catch (e: any) {
		requestHostAgentStart();
		try {
			ip = await waitForHostAgentPrimaryIp();
		} catch (waitError: any) {
			throw new Error(
				`Host Agent 연결 실패: ${waitError?.message || e?.message || '127.0.0.1:9230 확인 필요'} ` +
					'브라우저의 외부 앱 열기 확인창을 허용하거나 Host Agent 실행기를 연 뒤 다시 시도해 주세요.',
			);
		}
	}
	if (!ip) {
		requestHostAgentStart();
		ip = await waitForHostAgentPrimaryIp();
	}

	await startHostChromeWithAgentStart();

	return { headers: { 'x-erp2-client-ip': ip }, params: { client_ip: ip } };
}
