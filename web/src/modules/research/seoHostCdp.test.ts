import axios from 'axios';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { seoHostCdpRequestOptions } from './seoHostCdp';

vi.mock('axios', () => ({ default: { get: vi.fn(), post: vi.fn() } }));

function setHost(hostname: string): void {
	vi.stubGlobal('window', { location: { hostname } });
}

describe('seoHostCdpRequestOptions', () => {
	afterEach(() => {
		vi.clearAllMocks();
		vi.unstubAllGlobals();
	});

	it('로컬 화면에서도 Host Chrome 실행을 요청하고 IP 헤더는 붙이지 않는다', async () => {
		setHost('localhost');
		vi.mocked(axios.post).mockResolvedValue({ data: { ok: true } });
		const out = await seoHostCdpRequestOptions();
		expect(out).toEqual({});
		expect(axios.get).not.toHaveBeenCalled();
		expect(axios.post).toHaveBeenCalledTimes(1);
		expect(String(vi.mocked(axios.post).mock.calls[0]?.[0])).toContain('http://127.0.0.1:9230/start-host-chrome?');
	});

	it('Host Chrome 시작 주소는 모바일 네이버 메인이고 쇼핑 검색 주소를 직접 열지 않는다', async () => {
		for (const host of ['localhost', '192.168.0.50']) {
			setHost(host);
			vi.mocked(axios.get).mockResolvedValue({ data: { primaryIp: '192.168.0.80' } });
			vi.mocked(axios.post).mockResolvedValue({ data: { ok: true } });
			await seoHostCdpRequestOptions();
			const url = new URL(String(vi.mocked(axios.post).mock.calls.at(-1)?.[0]));
			expect(url.searchParams.get('start_url')).toBe('https://m.naver.com/');
			expect(url.toString()).not.toContain('msearch');
			expect(url.toString()).not.toContain('search%2Fall');
		}
	});

	it('로컬 화면에서 Host Chrome 실행이 실패하면 오류를 낸다', async () => {
		setHost('127.0.0.1');
		vi.mocked(axios.post).mockRejectedValue({ response: { data: { error: 'cdp_port_not_open' } } });
		await expect(seoHostCdpRequestOptions()).rejects.toThrow('Host Chrome 실행 실패: cdp_port_not_open');
	});

	it('NAS 화면은 접속 PC IP를 헤더와 파라미터로 붙인다', async () => {
		setHost('192.168.0.50');
		vi.mocked(axios.get).mockResolvedValue({ data: { primaryIp: '192.168.0.80' } });
		vi.mocked(axios.post).mockResolvedValue({ data: { ok: true } });
		const out = await seoHostCdpRequestOptions();
		expect(out).toEqual({ headers: { 'x-erp2-client-ip': '192.168.0.80' }, params: { client_ip: '192.168.0.80' } });
		expect(axios.post).toHaveBeenCalledTimes(1);
	});
});
