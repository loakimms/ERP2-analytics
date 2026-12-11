import { describe, expect, it } from 'vitest';
import { widenStartForPurchaseKeywordLag } from './menuSyncRange';

describe('widenStartForPurchaseKeywordLag (2026-12-11 구매키워드 D-2)', () => {
	it('구매키워드 메뉴가 있고 시작일이 D-2보다 늦으면 D-2로 넓힌다', () => {
		expect(widenStartForPurchaseKeywordLag(['ads_performance', 'sales_purchase'], '2026-12-10', '2026-12-11')).toBe('2026-12-09');
	});

	it('시작일이 이미 D-2 이전이면 그대로 둔다', () => {
		expect(widenStartForPurchaseKeywordLag(['sales_purchase'], '2026-12-05', '2026-12-11')).toBe('2026-12-05');
		expect(widenStartForPurchaseKeywordLag(['sales_purchase'], '2026-12-09', '2026-12-11')).toBe('2026-12-09');
	});

	it('구매키워드 메뉴가 없으면 바꾸지 않는다', () => {
		expect(widenStartForPurchaseKeywordLag(['ads_performance'], '2026-12-10', '2026-12-11')).toBe('2026-12-10');
	});

	it('월이 바뀌는 경우도 계산한다', () => {
		expect(widenStartForPurchaseKeywordLag(['sales_purchase'], '2027-01-01', '2027-01-01')).toBe('2026-12-30');
	});
});
