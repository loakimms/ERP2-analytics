import React from 'react';
import { describe, expect, it } from 'vitest';
import { screen } from '@testing-library/react';

import { mockSalesAnalysisApi, registerSalesAnalysisTestLifecycle, renderSalesAnalysisView } from './SalesAnalysisView.testUtils';
import { SalesAnalysisView } from './SalesAnalysisView';

describe('SalesAnalysisView layout/source policy', () => {
	registerSalesAnalysisTestLifecycle();

	it('통합 매출 기준으로 유입 분석형 레이아웃과 안내 문구를 유지한다', async () => {
		mockSalesAnalysisApi();

		await renderSalesAnalysisView(<SalesAnalysisView apiBaseUrl="http://localhost:9999" />);

		expect(screen.queryByLabelText('sales-source')).toBeNull();
		expect(screen.queryByLabelText('sales-category-breakdown')).toBeNull();
		expect(screen.getByTestId('sales-top-right-panel')).toHaveClass('sales-top-panel');
		expect(screen.queryByTestId('sales-top-right-actions')).toBeNull();
		expect(screen.queryByTestId('sales-left-actions')).toBeNull();
		expect(screen.queryByTestId('sales-sync-actions')).toBeNull();
		expect(screen.getByTestId('sales-charts-layout')).toHaveClass('sales-charts-layout');
		expect(screen.getByTestId('sales-chart-category-card')).toHaveClass('sales-chart-card-secondary');
		expect(screen.getByTestId('sales-chart-product-card')).toHaveClass('sales-chart-card-primary sales-chart-card-readable');
		expect(await screen.findByText(/차트는 Top 7만 보여줍니다/)).toBeTruthy();
		expect(await screen.findByText(/토글 묶음이 아니라 실제 쇼핑몰 명칭 기준/)).toBeTruthy();
		expect(await screen.findByText(/SKU 상세/)).toBeTruthy();
	});
});
