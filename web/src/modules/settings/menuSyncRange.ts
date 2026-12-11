/**
 * Purchase keyword data (sales_purchase menu) is published two days late (D-2).
 * A sync range that starts after D-2 never compares the newest purchase keyword day,
 * so that day silently stays missing on the receiving side. (2026-12-11: range 12-10~12-11 skipped 12-09.)
 */
export const PURCHASE_KEYWORD_LAG_DAYS = 2;
export const PURCHASE_KEYWORD_MENU_ID = 'sales_purchase';

function shiftIsoDate(iso: string, days: number): string {
	const base = new Date(`${iso}T00:00:00Z`);
	if (Number.isNaN(base.getTime())) return '';
	base.setUTCDate(base.getUTCDate() + days);
	return base.toISOString().slice(0, 10);
}

/**
 * Start date to actually sync. When the purchase keyword menu is selected and the chosen start
 * is later than D-2 (from `todayIso`, KST), the start moves back to D-2. Otherwise unchanged.
 */
export function widenStartForPurchaseKeywordLag(menuIds: readonly string[], dateFrom: string, todayIso: string): string {
	const from = String(dateFrom || '').trim();
	if (!from || !menuIds.includes(PURCHASE_KEYWORD_MENU_ID)) return from;
	const latestPurchaseDay = shiftIsoDate(String(todayIso || '').trim(), -PURCHASE_KEYWORD_LAG_DAYS);
	if (!latestPurchaseDay) return from;
	return from > latestPurchaseDay ? latestPurchaseDay : from;
}
