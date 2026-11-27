import axios from 'axios';

export type SeoHostCdpRequestOptions = {
	headers?: Record<string, string>;
	params?: Record<string, string>;
};

function isLocalWebHost(host: string): boolean {
	return !host || host === 'localhost' || host === '127.0.0.1';
}

// Host Agent는 이미 켜진 Chrome의 첫 탭을 start_url로 이동시킨다. 쇼핑 검색 주소를 직접 열면 캡차가 뜨므로
// 서버 수집과 같은 진입점(모바일 네이버 메인)만 연다.
export const SEO_HOST_CHROME_START_URL = 'https://m.naver.com/';

async function startHostChrome(): Promise<void> {
	try {
		const qs = new URLSearchParams();
		qs.set('port', '9223');
		qs.set('profile_dir', 'Default');
		qs.set('start_url', SEO_HOST_CHROME_START_URL);
		await axios.post(`http://127.0.0.1:9230/start-host-chrome?${qs.toString()}`, null, { timeout: 12000 });
	} catch (e: any) {
		const detail = e?.response?.data?.error || e?.response?.data?.hint || e?.message || 'Host Chrome 실행 실패';
		throw new Error(`Host Chrome 실행 실패: ${detail}`);
	}
}

export async function seoHostCdpRequestOptions(): Promise<SeoHostCdpRequestOptions> {
	const host = String(window.location?.hostname || '').trim();
	if (isLocalWebHost(host)) {
		// 로컬 API도 Host Chrome(9223)에 붙는다. 꺼져 있으면 컨테이너 브라우저로 넘어가 로그인 화면에서 실패한다.
		await startHostChrome();
		return {};
	}

	let ip = '';
	try {
		const res = await axios.get('http://127.0.0.1:9230/network-info', { timeout: 1500 });
		ip = String((res.data as any)?.primaryIp || '').trim();
	} catch (e: any) {
		throw new Error(`Host Agent 연결 실패: ${e?.message || '127.0.0.1:9230 확인 필요'}`);
	}
	if (!ip) {
		throw new Error('Host Agent에서 운영 PC IP를 확인하지 못했습니다.');
	}

	await startHostChrome();

	return { headers: { 'x-erp2-client-ip': ip }, params: { client_ip: ip } };
}
