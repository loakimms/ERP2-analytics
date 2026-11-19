import React from 'react';
import { describe, expect, it } from 'vitest';
import { fireEvent, screen } from '@testing-library/react';

import { mockSalesAnalysisApi, registerSalesAnalysisTestLifecycle, renderSalesAnalysisView } from './SalesAnalysisView.testUtils';
import { SalesAnalysisView } from './SalesAnalysisView';

describe('SalesAnalysisView coverage', () => {
	registerSalesAnalysisTestLifecycle();

	it('통합 매출 화면에서 채널 기준과 SKU 상세를 함께 표시한다', async () => {
		mockSalesAnalysisApi();

		await renderSalesAnalysisView(<SalesAnalysisView apiBaseUrl="http://localhost:9999" />);
		expect(await screen.findByText('채널별 매출 선택 기준')).toBeTruthy();
		expect((await screen.findAllByText('스마트스토어')).length).toBeGreaterThan(0);
		expect(await screen.findByText('쇼핑몰별 통합 요약')).toBeTruthy();
		const disabledMallButton = (await screen.findByText('R)기타 미용실')).closest('button');
		expect(disabledMallButton).toBeDisabled();
		const smartstoreButton = await screen.findByRole('button', { name: /스마트스토어 10,000원/ });
		expect(smartstoreButton).toBeTruthy();
		fireEvent.click(smartstoreButton!);
		expect(await screen.findByText('선택 쇼핑몰 SKU별 판매 현황')).toBeTruthy();
		expect(await screen.findByText(/테스트 상품 \/ 옵션/)).toBeTruthy();
		expect(await screen.findByText('비교 가능')).toBeTruthy();
		expect(screen.queryByText('토글')).toBeNull();
	});
});
