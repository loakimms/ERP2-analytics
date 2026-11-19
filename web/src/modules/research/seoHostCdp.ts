import axios from 'axios';

export type SeoHostCdpRequestOptions = {
	headers?: Record<string, string>;
	params?: Record<string, string>;
};

function isLocalWebHost(host: string): boolean {
	return !host || host === 'localhost' || host === '127.0.0.1';
}

export async function seoHostCdpRequestOptions(startUrl?: string): Promise<SeoHostCdpRequestOptions> {
	const host = String(window.location?.hostname || '').trim();
	if (isLocalWebHost(host)) return {};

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

	try {
		const qs = new URLSearchParams();
		qs.set('port', '9223');
		qs.set('profile_dir', 'Default');
		if (startUrl) qs.set('start_url', startUrl);
		await axios.post(`http://127.0.0.1:9230/start-host-chrome?${qs.toString()}`, null, { timeout: 12000 });
	} catch (e: any) {
		const detail = e?.response?.data?.error || e?.response?.data?.hint || e?.message || 'Host Chrome 실행 실패';
		throw new Error(`Host Chrome 실행 실패: ${detail}`);
	}

	return { headers: { 'x-erp2-client-ip': ip }, params: { client_ip: ip } };
}
