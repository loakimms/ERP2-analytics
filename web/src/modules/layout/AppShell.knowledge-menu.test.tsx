import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { flushReactEffects, mockedAxios, registerAppShellTestLifecycle, renderAppShell } from './AppShell.testUtils';

registerAppShellTestLifecycle();

describe('AppShell 수자타 AI 지식 관리 메뉴', () => {
	it('수자타 AI → 지식 관리 경로에서 지식 관리 화면을 렌더링하고 리뷰 Q&A 메뉴를 유지한다', async () => {
		mockedAxios.post.mockResolvedValue({ data: {} });
		mockedAxios.get.mockImplementation(async (url: string) =>
			String(url).endsWith('/reviews/reply-knowledge/permission')
				? { data: { authenticated: true, can_validate: true, role: 'ops_admin', required_role: 'ops_admin' } }
				: { data: {} },
		);

		await renderAppShell('/analytics/sujata-ai/knowledge');
		await flushReactEffects();

		expect(screen.getAllByText('수자타 AI').length).toBeGreaterThan(0);
		expect(await screen.findByRole('heading', { name: '지식 관리' })).toBeTruthy();
		expect(screen.getAllByText('리뷰 Q&A').length).toBeGreaterThan(0);
		expect(await screen.findByTestId('km-flow', {}, { timeout: 5000 })).toBeTruthy();
		expect(await screen.findByTestId('km-flow-board-unavailable')).toBeTruthy();
		expect(screen.getByText(/고급 관리/)).toBeTruthy();
	});
});
