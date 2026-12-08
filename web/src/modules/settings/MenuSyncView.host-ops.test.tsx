import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import {
	changeWithAct,
	clickWithAct,
	getFetchMock,
	mockedAxios,
	registerMenuSyncTestLifecycle,
	renderMenuSyncView,
} from './MenuSyncView.testUtils';
import { REQUIRED_HOST_AGENT_MANAGE_NO, REQUIRED_HOST_AGENT_VERSION } from '../hostAgentRelease';

function hostAgentVersionResponse() {
	return {
		ok: true,
		json: vi.fn().mockResolvedValue({
			ok: true,
			agentVersion: REQUIRED_HOST_AGENT_VERSION,
			agentManageNo: REQUIRED_HOST_AGENT_MANAGE_NO,
			installMode: 'repo',
			menuSyncSupported: true,
			capabilities: { menuSync: true },
		}),
	};
}

function oldStandaloneVersionResponse() {
	return {
		ok: true,
		json: vi.fn().mockResolvedValue({
			ok: true,
			agentVersion: '2026.08.15-old',
			agentManageNo: '20260815-0001',
			installMode: 'standalone',
			menuSyncSupported: false,
			capabilities: { menuSync: false },
		}),
	};
}

function standaloneSyncReadyResponse() {
	return {
		ok: true,
		json: vi.fn().mockResolvedValue({
			ok: true,
			agentVersion: REQUIRED_HOST_AGENT_VERSION,
			agentManageNo: REQUIRED_HOST_AGENT_MANAGE_NO,
			installMode: 'standalone',
			menuSyncSupported: true,
			menuSyncPolicy: 'enabled',
			menuSyncScripts: 'ok',
			menuSyncRunning: false,
			capabilities: { menuSync: true },
		}),
	};
}

function standalonePolicyOffResponse() {
	return {
		ok: true,
		json: vi.fn().mockResolvedValue({
			ok: true,
			agentVersion: REQUIRED_HOST_AGENT_VERSION,
			agentManageNo: REQUIRED_HOST_AGENT_MANAGE_NO,
			installMode: 'standalone',
			menuSyncSupported: false,
			menuSyncPolicy: 'disabled',
			menuSyncScripts: 'ok',
			menuSyncRunning: false,
			capabilities: { menuSync: false },
		}),
	};
}

function newerStandaloneVersionResponse() {
	return {
		ok: true,
		json: vi.fn().mockResolvedValue({
			ok: true,
			agentVersion: '2026.12.08-newer-than-required',
			agentManageNo: '20261209-0100',
			installMode: 'standalone',
			menuSyncSupported: true,
			menuSyncPolicy: 'enabled',
			menuSyncScripts: 'ok',
			menuSyncRunning: false,
			capabilities: { menuSync: true },
		}),
	};
}

function findFetchCall(urlPart: string) {
	const call = getFetchMock().mock.calls.find((item: any[]) => String(item[0]).includes(urlPart));
	if (!call) throw new Error(`fetch call not found: ${urlPart}`);
	return call;
}

describe('MenuSyncView host ops', () => {
	registerMenuSyncTestLifecycle();

	it('생성된 번들로 호스트 NAS push 실행을 요청한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'review_qna', label: '리뷰 Q&A', description: 'Q&A 전체 테이블', status: 'active' }],
			},
		});
		getFetchMock()
			.mockResolvedValueOnce({
				ok: true,
				blob: vi.fn().mockResolvedValue(new Blob(['zip-bytes'], { type: 'application/zip' })),
				headers: {
					get: () => 'attachment; filename="menu_sync_review_qna.zip"',
				},
			})
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({
					ok: true,
					action: 'menu-sync-export',
					bundlePath: 'D:\\dev\\ERP2-analytics\\artifacts\\menu-sync\\menu_sync_review_qna.zip',
				}),
			})
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({
					ok: true,
					action: 'menu-sync-push',
					bundlePath: 'D:\\dev\\ERP2-analytics\\artifacts\\menu-sync\\menu_sync_review_qna.zip',
					output: { raw: 'push-complete' },
					imported_tables: [{ table_name: 'commerce_qna_raw', row_count: 1172, source_row_count: 1172, file_name: 'menus/review_qna/raw.json' }],
					import_response: {
						imported_tables: [{ table_name: 'commerce_qna_analysis', row_count: 1172, source_row_count: 1172, file_name: 'menus/review_qna/analysis.json' }],
					},
				}),
			});

		await renderMenuSyncView();

		await screen.findByLabelText('리뷰 Q&A');
		await clickWithAct(screen.getByRole('button', { name: '동기화 번들 생성' }));
		await waitFor(() => {
			expect(getFetchMock().mock.calls.length).toBeGreaterThan(0);
		});

		await clickWithAct(screen.getByRole('button', { name: '호스트에서 NAS push 실행' }));

		await waitFor(() => {
			expect(getFetchMock().mock.calls.length).toBeGreaterThan(2);
		});
		const [url, init] = findFetchCall('/menu-sync/push');
		expect(String(url)).toBe('http://127.0.0.1:9230/menu-sync/push');
		expect(String(init.method)).toBe('POST');
		const body = JSON.parse(String(init.body));
		expect(body.menuIds).toEqual(['review_qna']);
		expect(body.bundleFileName).toBe('menu_sync_review_qna.zip');
		expect(body.localApiBaseUrl).toBe('http://localhost:3000/api');
		expect(body.nasApiBaseUrl).toBe('http://192.168.0.50:6188/api');
		expect(body.localBearerToken).toBe('test-firebase-token');
		expect(body.nasBearerToken).toBe('test-firebase-token');
		expect(await screen.findByText(/최근 호스트 실행 상태:/)).toBeTruthy();
		expect(screen.getByText(/성공/)).toBeTruthy();
		expect(screen.getByText(/commerce_qna_raw 추가 1,172건 \/ 번들 1,172건/)).toBeTruthy();
		expect(screen.getByText(/\{"raw":"push-complete"\}/)).toBeTruthy();
		expect((screen.getByLabelText('호스트 import 번들 경로 또는 파일명') as HTMLInputElement).value).toBe(
			'D:\\dev\\ERP2-analytics\\artifacts\\menu-sync\\menu_sync_review_qna.zip',
		);
	});

	it('내 상품 추적 번들 생성 시 날짜 범위를 함께 전달한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'product_tracking', label: '내 상품 추적', description: '추적 데이터 전체', status: 'active' }],
			},
		});
		getFetchMock()
			.mockResolvedValueOnce({
				ok: true,
				blob: vi.fn().mockResolvedValue(new Blob(['zip-bytes'], { type: 'application/zip' })),
				headers: {
					get: () => 'attachment; filename="menu_sync_product_tracking.zip"',
				},
			})
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({
					ok: true,
					action: 'menu-sync-export',
					bundlePath: 'D:\\dev\\ERP2-analytics\\artifacts\\menu-sync\\menu_sync_product_tracking.zip',
				}),
			});

		await renderMenuSyncView();

		await changeWithAct(await screen.findByLabelText('동기화 시작일'), { target: { value: '2026-01-01' } });
		await changeWithAct(screen.getByLabelText('동기화 종료일'), { target: { value: '2026-04-08' } });
		await clickWithAct(screen.getByRole('button', { name: '동기화 번들 생성' }));

		await waitFor(() => {
			expect(getFetchMock().mock.calls.length).toBeGreaterThan(1);
		});
		const [exportUrl, exportInit] = getFetchMock().mock.calls[0];
		expect(String(exportUrl)).toBe('/api/menu-sync/export');
		expect(JSON.parse(String(exportInit.body))).toEqual({
			menu_ids: ['product_tracking'],
			date_from: '2026-01-01',
			date_to: '2026-04-08',
		});
		const [hostUrl, hostInit] = findFetchCall('http://127.0.0.1:9230/menu-sync/export');
		expect(String(hostUrl)).toBe('http://127.0.0.1:9230/menu-sync/export');
		expect(JSON.parse(String(hostInit.body))).toMatchObject({
			menuIds: ['product_tracking'],
			dateFrom: '2026-01-01',
			dateTo: '2026-04-08',
			bearerToken: 'test-firebase-token',
		});
	});

	it('번들 파일명을 입력하면 호스트 NAS import 실행을 요청한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'review_qna', label: '리뷰 Q&A', description: 'Q&A 전체 테이블', status: 'active' }],
			},
		});
		getFetchMock()
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({ ok: true, action: 'menu-sync-import', bundlePath: 'artifacts/menu-sync/manual_bundle.zip' }),
			});

		await renderMenuSyncView();

		await changeWithAct(await screen.findByLabelText('호스트 import 번들 경로 또는 파일명'), {
			target: { value: 'manual_bundle.zip' },
		});
		await clickWithAct(screen.getByRole('button', { name: '호스트에서 NAS import 실행' }));

		await waitFor(() => {
			expect(getFetchMock().mock.calls.length).toBeGreaterThan(0);
		});
		const [url, init] = findFetchCall('/menu-sync/import');
		expect(String(url)).toBe('http://127.0.0.1:9230/menu-sync/import');
		const body = JSON.parse(String(init.body));
		expect(body.bundleFileName).toBe('manual_bundle.zip');
		expect(body.nasApiBaseUrl).toBe('http://192.168.0.50:6188/api');
		expect(body.bearerToken).toBe('test-firebase-token');
	});

	it('보낸 쪽이 지원하지 않아 건너뛴 데이터는 건너뜀으로 표시한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'sales_purchase', label: '판매/구매 데이터', description: '판매/구매', status: 'active' }],
			},
		});
		getFetchMock()
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({
					ok: true,
					action: 'menu-sync-import',
					bundlePath: 'artifacts/menu-sync/old_nas_bundle.zip',
					imported_tables: [
						{ table_name: 'naver_commerce_product_sales_daily', file_name: 'menus/sales_purchase/naver_commerce_product_sales_daily.json', row_count: 2, source_row_count: 2 },
						{ table_name: 'naver_smartstore_visit_path_daily', file_name: 'menus/sales_purchase/naver_smartstore_visit_path_daily.json', row_count: 0, skipped_reason: 'SKIPPED_UNSUPPORTED_SOURCE' },
					],
				}),
			});

		await renderMenuSyncView();

		await changeWithAct(await screen.findByLabelText('호스트 import 번들 경로 또는 파일명'), {
			target: { value: 'old_nas_bundle.zip' },
		});
		await clickWithAct(screen.getByRole('button', { name: '호스트에서 NAS import 실행' }));

		expect(await screen.findByText(/naver_smartstore_visit_path_daily 건너뜀 \(SKIPPED_UNSUPPORTED_SOURCE/)).toBeTruthy();
		expect(screen.getByText('naver_commerce_product_sales_daily 추가 2건 / 번들 2건')).toBeTruthy();
	});

	it('Host Agent가 구버전이어도 화면에서 self-update하지 않고 수동 업데이트를 안내한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'review_qna', label: '리뷰 Q&A', description: 'Q&A 전체 테이블', status: 'active' }],
			},
		});
		getFetchMock().mockResolvedValue(oldStandaloneVersionResponse());

		await renderMenuSyncView();

		await changeWithAct(await screen.findByLabelText('호스트 import 번들 경로 또는 파일명'), {
			target: { value: 'manual_bundle.zip' },
		});
		await clickWithAct(screen.getByRole('button', { name: '호스트에서 NAS import 실행' }));

		expect((await screen.findAllByText(/승인된 수동 업데이트 절차/)).length).toBeGreaterThan(0);
		const urls = getFetchMock().mock.calls.map((item: any[]) => String(item[0]));
		expect(urls.some((u: string) => u.includes('/self-update'))).toBe(false);
		expect(urls.some((u: string) => u.includes('/menu-sync/import'))).toBe(false);
	});

	it('정책이 허용된 최신 standalone Agent는 self-update와 repo 전환 없이 메뉴 동기화를 실행한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'review_qna', label: '리뷰 Q&A', description: 'Q&A 전체 테이블', status: 'active' }],
			},
		});
		getFetchMock()
			.mockResolvedValueOnce(standaloneSyncReadyResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({ ok: true, action: 'menu-sync-import', bundlePath: 'artifacts/menu-sync/manual_bundle.zip' }),
			});

		await renderMenuSyncView();

		await changeWithAct(await screen.findByLabelText('호스트 import 번들 경로 또는 파일명'), {
			target: { value: 'manual_bundle.zip' },
		});
		await clickWithAct(screen.getByRole('button', { name: '호스트에서 NAS import 실행' }));

		await waitFor(() => {
			expect(findFetchCall('/menu-sync/import')).toBeTruthy();
		}, { timeout: 4000 });
		const [, init] = findFetchCall('/menu-sync/import');
		expect(JSON.parse(String(init.body)).requestId).toMatch(/^ui-[A-Za-z0-9._-]{8,80}$/);
		expect(getFetchMock().mock.calls.some((item: any[]) => String(item[0]).includes('/self-update'))).toBe(false);
		expect(getFetchMock().mock.calls.some((item: any[]) => String(item[0]).includes('/shutdown'))).toBe(false);
		expect(getFetchMock().mock.calls.some((item: any[]) => String(item[0]).includes('mode=repo'))).toBe(false);
	});

	it('정책 OFF인 standalone Agent는 동기화를 시작하지 않고 안내만 보여 준다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'review_qna', label: '리뷰 Q&A', description: 'Q&A 전체 테이블', status: 'active' }],
			},
		});
		getFetchMock().mockResolvedValue(standalonePolicyOffResponse());

		await renderMenuSyncView();

		await changeWithAct(await screen.findByLabelText('호스트 import 번들 경로 또는 파일명'), {
			target: { value: 'manual_bundle.zip' },
		});
		await clickWithAct(screen.getByRole('button', { name: '호스트에서 NAS import 실행' }));

		expect((await screen.findAllByText(/이 PC는 동기화가 허용되지 않았습니다/)).length).toBeGreaterThan(0);
		expect(getFetchMock().mock.calls.some((item: any[]) => String(item[0]).includes('/menu-sync/import'))).toBe(false);
		expect(getFetchMock().mock.calls.some((item: any[]) => String(item[0]).includes('/self-update'))).toBe(false);
		expect(getFetchMock().mock.calls.some((item: any[]) => String(item[0]).includes('/shutdown'))).toBe(false);
	});

	it('요구 관리번호보다 최신이고 정책이 허용된 Agent는 메뉴 동기화 호환 버전으로 인정한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'review_qna', label: '리뷰 Q&A', description: 'Q&A 전체 테이블', status: 'active' }],
			},
		});
		getFetchMock()
			.mockResolvedValueOnce(newerStandaloneVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({ ok: true, action: 'menu-sync-import', bundlePath: 'artifacts/menu-sync/manual_bundle.zip' }),
			});

		await renderMenuSyncView();

		await changeWithAct(await screen.findByLabelText('호스트 import 번들 경로 또는 파일명'), {
			target: { value: 'manual_bundle.zip' },
		});
		await clickWithAct(screen.getByRole('button', { name: '호스트에서 NAS import 실행' }));

		await waitFor(() => {
			expect(findFetchCall('/menu-sync/import')).toBeTruthy();
		}, { timeout: 4000 });
		expect(getFetchMock().mock.calls.some((item: any[]) => String(item[0]).includes('/self-update'))).toBe(false);
	});

	it('호스트 NAS import가 실패하면 실패 상태와 오류를 표시한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'review_qna', label: '리뷰 Q&A', description: 'Q&A 전체 테이블', status: 'active' }],
			},
		});
		getFetchMock()
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: false,
				status: 500,
				json: vi.fn().mockResolvedValue({ ok: false, action: 'menu-sync-import', error: 'http_status=404 body={\"detail\":\"Not Found\"}' }),
			});

		await renderMenuSyncView();

		await changeWithAct(await screen.findByLabelText('호스트 import 번들 경로 또는 파일명'), {
			target: { value: 'D:\\dev\\ERP2-analytics\\artifacts\\menu-sync\\manual_bundle.zip' },
		});
		await clickWithAct(screen.getByRole('button', { name: '호스트에서 NAS import 실행' }));

		expect(await screen.findByText(/최근 호스트 실행 상태:/)).toBeTruthy();
		expect(screen.getByText(/실패/)).toBeTruthy();
		expect(screen.getAllByText(/http_status=404 body=/).length).toBeGreaterThan(0);
	});

	it('내 상품 추적 결측 분석을 호스트로 요청하고 누락 날짜를 표시한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: {
				ok: true,
				menus: [{ id: 'product_tracking', label: '내 상품 추적', description: '추적 데이터 전체', status: 'active' }],
			},
		});
		getFetchMock()
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({
					ok: true,
					action: 'menu-sync-tracking-gap-analyze',
					missing_date_count: 2,
					missing_dates: ['2026-03-14', '2026-03-28'],
					gap_items: [
						{
							date: '2026-03-14',
							table_name: 'tracked_product_page_daily',
							local_row_count: 12,
							nas_row_count: 0,
							missing_key_count: 12,
							missing_keys: ['p1'],
						},
					],
				}),
			});

		await renderMenuSyncView();

		await changeWithAct(await screen.findByLabelText('동기화 시작일'), { target: { value: '2026-01-01' } });
		await changeWithAct(screen.getByLabelText('동기화 종료일'), { target: { value: '2026-04-08' } });
		await clickWithAct(screen.getByRole('button', { name: '호스트에서 결측 분석 실행' }));

		await waitFor(() => {
			expect(getFetchMock().mock.calls.length).toBeGreaterThan(0);
		});
		const [url, init] = findFetchCall('/menu-sync/tracking-gap-analyze');
		expect(String(url)).toBe('http://127.0.0.1:9230/menu-sync/tracking-gap-analyze');
		expect(JSON.parse(String(init.body))).toMatchObject({
			localApiBaseUrl: 'http://localhost:3000/api',
			nasApiBaseUrl: 'http://192.168.0.50:6188/api',
			dateFrom: '2026-01-01',
			dateTo: '2026-04-08',
			localBearerToken: 'test-firebase-token',
			nasBearerToken: 'test-firebase-token',
		});
		expect(await screen.findByText(/누락 날짜 수:/)).toBeTruthy();
		expect(screen.getByText(/2026-03-14, 2026-03-28/)).toBeTruthy();
	});

	function reconcileWindow(index: number, from: string, to: string, status: string, extra: Record<string, number> = {}) {
		return { index, date_from: from, date_to: to, status, compared_rows: 1000, skipped_rows: 1000, sent_rows: 0, applied_rows: 0, bundles: 0, policy_conflicts: 0, remaining_units: 0, seconds: 1, ...extra };
	}

	const reconcileTotals = { compared_rows: 3000, skipped_rows: 2720, sent_rows: 280, applied_rows: 280, inserted: 280, updated: 0, deleted: 0, bundles: 1, bytes: 40960, policy_conflicts: 0, remaining_units: 0, max_bundle_rows: 280 };

	it('기본 기간은 KST 최근 7일이고 긴 기간은 구간 분할 안내를 보여 준다', async () => {
		vi.useFakeTimers({ toFake: ['Date'] });
		vi.setSystemTime(new Date('2026-12-08T16:30:00Z'));
		try {
			(mockedAxios.get as any).mockResolvedValue({
				data: { ok: true, menus: [{ id: 'sales_purchase', label: '판매/구매', description: '판매', status: 'active' }] },
			});
			await renderMenuSyncView();
			expect(((await screen.findByLabelText('동기화 시작일')) as HTMLInputElement).value).toBe('2026-12-03');
			expect((screen.getByLabelText('동기화 종료일') as HTMLInputElement).value).toBe('2026-12-09');
			expect(screen.getByText(/선택 기간 7일 · 한 구간으로 처리합니다/)).toBeTruthy();
			await changeWithAct(screen.getByLabelText('동기화 시작일'), { target: { value: '2026-08-01' } });
			await changeWithAct(screen.getByLabelText('동기화 종료일'), { target: { value: '2026-10-29' } });
			expect(screen.getByText(/선택 기간 90일 · 30일을 초과하는 기간은 자동으로 3개 구간으로 나눠/)).toBeTruthy();
		} finally {
			vi.useRealTimers();
		}
	});

	it('양방향 맞춤 결과는 긴 번들 경로 대신 구간·건수 요약과 변경된 표만 보여 준다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: { ok: true, menus: [{ id: 'sales_purchase', label: '판매/구매', description: '판매', status: 'active' }] },
		});
		getFetchMock()
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({
					ok: true,
					action: 'menu-sync-db-reconcile',
					mode: 'gap_v1',
					status: 'completed',
					date_from: '2026-08-01',
					date_to: '2026-10-29',
					window_count: 3,
					current_window: 3,
					windows: [
						reconcileWindow(1, '2026-08-01', '2026-08-30', 'no_diff'),
						reconcileWindow(2, '2026-08-31', '2026-09-29', 'done', { sent_rows: 280, applied_rows: 280, skipped_rows: 720, bundles: 1 }),
						reconcileWindow(3, '2026-09-30', '2026-10-29', 'no_diff'),
					],
					totals: reconcileTotals,
					undated: { status: 'no_diff', sent_rows: 0, applied_rows: 0, bundles: 0, notes: [] },
					output: '[INFO] Done: status=completed',
					nas_import_response: {
						imported_tables: [
							{ table_name: 'naver_commerce_order_daily', file_name: 'menus/sales_purchase/a.json', row_count: 280, source_row_count: 280, inserted_row_count: 280 },
							{ table_name: 'naver_commerce_product_daily', file_name: 'menus/sales_purchase/b.json', row_count: 0, source_row_count: 0, inserted_row_count: 0 },
						],
						counts: { source: 280, processed: 280, inserted: 280, updated: 0, unchanged: 0, deleted: 0, excluded: 0, blocked: 0, skipped: 0, failed: 0 },
					},
					local_import_response: { imported_tables: [], counts: {} },
				}),
			});

		await renderMenuSyncView();
		await changeWithAct(await screen.findByLabelText('동기화 시작일'), { target: { value: '2026-08-01' } });
		await changeWithAct(screen.getByLabelText('동기화 종료일'), { target: { value: '2026-10-29' } });
		await clickWithAct(screen.getByRole('button', { name: '로컬/NAS DB 맞춤 실행' }));

		expect(await screen.findByText(/로컬·NAS DB 맞춤 완료 · 구간 3개 · 실제 반영 280건/)).toBeTruthy();
		const [, init] = findFetchCall('/menu-sync/reconcile');
		expect(JSON.parse(String(init.body))).toMatchObject({ menuIds: ['sales_purchase'], dateFrom: '2026-08-01', dateTo: '2026-10-29' });
		expect(screen.getByText(/비교 대상 3,000건 · 전송 생략 2,720건 · 실제 전송 280건 · 실제 반영 280건/)).toBeTruthy();
		expect(screen.getByText(/구간 01\/03 · 2026-08-01 ~ 2026-08-30 · 차이 없음 · 전송 생략/)).toBeTruthy();
		expect(screen.getByText(/구간 02\/03 · 2026-08-31 ~ 2026-09-29 · 완료 · 비교 1,000건 · 전송 280건 · 반영 280건/)).toBeTruthy();
		expect(screen.getByText(/naver_commerce_order_daily 추가 280건/)).toBeTruthy();
		expect(screen.queryByText(/naver_commerce_product_daily/)).toBeNull();
		expect(screen.getByText(/변경 없는 표 1개는 생략했습니다/)).toBeTruthy();
		expect(screen.queryByText(/로컬 -> NAS 번들|NAS -> 로컬 번들|프로젝트 번들/)).toBeNull();
		expect(screen.getByText('실행 기록 원문 보기')).toBeTruthy();
	});

	it('구간 실패 시 멈춘 구간을 알려 주고 그 구간부터 다시 실행한다', async () => {
		(mockedAxios.get as any).mockResolvedValue({
			data: { ok: true, menus: [{ id: 'sales_purchase', label: '판매/구매', description: '판매', status: 'active' }] },
		});
		getFetchMock()
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				status: 200,
				json: vi.fn().mockResolvedValue({
					ok: false,
					action: 'menu-sync-db-reconcile',
					status: 'failed',
					error: 'import_request_failed detail=connection reset',
					window_count: 3,
					current_window: 2,
					windows: [
						reconcileWindow(1, '2026-08-01', '2026-08-30', 'done', { sent_rows: 10, applied_rows: 10 }),
						reconcileWindow(2, '2026-08-31', '2026-09-29', 'failed'),
						reconcileWindow(3, '2026-09-30', '2026-10-29', 'pending', { compared_rows: 0, skipped_rows: 0 }),
					],
					totals: { ...reconcileTotals, applied_rows: 10, sent_rows: 10 },
					local_to_nas_bundlePath: 'C:\\Users\\사용자\\AppData\\Local\\ERP2-Analytics-HostAgent\\artifacts\\menu-sync\\menu_sync_local_to_nas_gap_1.zip',
				}),
			})
			.mockResolvedValueOnce(hostAgentVersionResponse())
			.mockResolvedValueOnce({
				ok: true,
				json: vi.fn().mockResolvedValue({ ok: true, action: 'menu-sync-db-reconcile', status: 'completed', window_count: 2, windows: [], totals: { ...reconcileTotals, applied_rows: 0 } }),
			});

		await renderMenuSyncView();
		await changeWithAct(await screen.findByLabelText('동기화 시작일'), { target: { value: '2026-08-01' } });
		await changeWithAct(screen.getByLabelText('동기화 종료일'), { target: { value: '2026-10-29' } });
		await clickWithAct(screen.getByRole('button', { name: '로컬/NAS DB 맞춤 실행' }));

		expect(await screen.findByText(/구간 02\/03 \(2026-08-31 ~ 2026-09-29\)에서 멈췄습니다/)).toBeTruthy();
		expect(screen.getByText(/menu_sync_local_to_nas_gap_1\.zip\)은 원인 확인용으로 보관/)).toBeTruthy();
		expect(screen.queryByText(/AppData/)).toBeNull();
		await clickWithAct(screen.getByRole('button', { name: '실패 구간부터 다시 실행' }));
		await waitFor(() => {
			const calls = getFetchMock().mock.calls.filter((item: any[]) => String(item[0]).includes('/menu-sync/reconcile'));
			expect(calls.length).toBe(2);
			expect(JSON.parse(String(calls[1][1].body))).toMatchObject({ dateFrom: '2026-08-31', dateTo: '2026-10-29' });
		});
		expect(await screen.findByText(/양쪽 데이터가 같아 비교만 하고 보내지 않았습니다/)).toBeTruthy();
	});
});
