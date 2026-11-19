import axios from 'axios';

export type SalesDailyPoint = {
	date: string; // YYYY-MM-DD
	amount: number;
	order_count: number;
	quantity: number;
	product_count: number;
};

export type SalesProductAgg = {
	product_id: number;
	product_name: string | null;
	platform?: string | null;
	mall_name?: string | null;
	option_name?: string | null;
	external_item_key?: string | null;
	amount_status?: string | null;
	applied_sources?: string[];
	amount: number;
	order_count: number;
	quantity: number;
};

export type SalesDashboardResponse = {
	ok: boolean;
	from: string;
	to: string;
	source_used: string;
	amount_basis?: string;
	completeness_status?: string;
	totals: { amount: number; order_count: number; quantity: number; refund_amount?: number; refund_order_count?: number; refund_quantity?: number };
	daily: SalesDailyPoint[];
	products: SalesProductAgg[];
	categories?: Array<{ category: string; amount: number }>;
	monthly?: Array<{ month: string; amount: number; order_count: number; quantity: number }>;
	malls?: Array<{ mall_key: string; mall_name: string; amount: number; order_count: number; quantity: number; sources?: Record<string, string> }>;
	source_breakdown?: Array<{ source_key: string; source_label: string; amount: number; order_count: number; quantity: number }>;
	excluded_sources?: Array<{ reason: string; rows: number; amount: number; order_count: number }>;
	integration_policy?: Record<string, unknown>;
};

export type SalesMallProductRow = {
	sku_key: string;
	product_id: number;
	product_name: string;
	option_name?: string | null;
	external_item_key?: string | null;
	source_key?: string | null;
	source_label?: string | null;
	sku_provided: boolean;
	comparison_status: 'comparable' | 'sku_unprovided' | 'comparison_unavailable';
	current: { amount: number; order_count: number; quantity: number | null; date_count: number };
	compare: { amount: number; order_count: number; quantity: number | null; date_count: number };
	diff: { amount: number; order_count: number; quantity: number | null; amount_pct: number | null };
};

export type SalesMallProductResponse = {
	ok: boolean;
	source_used: string;
	from: string;
	to: string;
	compare_from?: string | null;
	compare_to?: string | null;
	selected_mall_key: string;
	selected_mall?: any;
	malls: any[];
	current: any;
	compare?: any | null;
	rows: SalesMallProductRow[];
	policy?: Record<string, unknown>;
};

export type SalesCoverageItem = {
	date: string;
	raw_count: number | null;
	aggregate_count: number;
	job_status?: string | null;
	failure_reason?: string | null;
	direct_order_checked?: boolean;
	direct_order_supported?: boolean | null;
	direct_order_candidate_count?: number;
	coverage_status: 'covered' | 'pending_empty' | 'confirmed_empty' | 'failed' | 'raw_only' | 'missing' | 'missing_aggregate';
};

export type SalesCoverageResponse = {
	ok: boolean;
	from: string;
	to: string;
	source_used: string;
	raw_days_count: number;
	aggregate_days_count: number;
	missing_days: string[];
	failed_days: string[];
	raw_only_days: string[];
	pending_empty_days: string[];
	confirmed_empty_days: string[];
	items: SalesCoverageItem[];
};

export async function fetchSalesDashboard(params: {
	apiBaseUrl: string;
	from: string;
	to: string;
	source?: 'commerce_orders' | 'bizdata_product_detail' | 'coupang_wing' | 'togle_product_stats' | 'integrated';
	limitProducts?: number;
	breakdown?: 'large' | 'middle' | 'small' | 'detail';
}): Promise<SalesDashboardResponse> {
	const res = await axios.get(`${params.apiBaseUrl}/sales/dashboard`, {
		params: {
			date_from: params.from,
			date_to: params.to,
			source: params.source ?? 'commerce_orders',
			limit_products: params.limitProducts ?? 10,
			breakdown: params.breakdown ?? 'small',
		},
	});
	return res.data as SalesDashboardResponse;
}

export async function fetchSalesProductsByMall(params: {
	apiBaseUrl: string;
	from: string;
	to: string;
	compareFrom?: string;
	compareTo?: string;
	mallKey?: string;
}): Promise<SalesMallProductResponse> {
	const res = await axios.get(`${params.apiBaseUrl}/sales/products/by-mall`, {
		params: {
			date_from: params.from,
			date_to: params.to,
			compare_date_from: params.compareFrom || undefined,
			compare_date_to: params.compareTo || undefined,
			mall_key: params.mallKey || undefined,
		},
	});
	return res.data as SalesMallProductResponse;
}

export async function fetchSalesCoverage(params: {
	apiBaseUrl: string;
	from: string;
	to: string;
	source?: 'commerce_orders' | 'bizdata_product_detail' | 'coupang_wing' | 'togle_product_stats';
}): Promise<SalesCoverageResponse> {
	const res = await axios.get(`${params.apiBaseUrl}/sales/coverage`, {
		params: {
			date_from: params.from,
			date_to: params.to,
			source: params.source ?? 'commerce_orders',
		},
	});
	return res.data as SalesCoverageResponse;
}

export async function syncSalesYesterday(params: { apiBaseUrl: string }): Promise<any> {
	const res = await axios.post(`${params.apiBaseUrl}/sales/sync/yesterday`, {});
	return res.data;
}

export async function syncSalesCommerceOrdersRange(params: {
	apiBaseUrl: string;
	from: string;
	to: string;
	lagDays?: number;
}): Promise<any> {
	const res = await axios.post(`${params.apiBaseUrl}/sales/sync`, {
		date_from: params.from,
		date_to: params.to,
		lag_days: params.lagDays ?? 7,
	});
	return res.data;
}

export async function syncSalesBizdataProductDetail(params: {
	apiBaseUrl: string;
	from: string;
	to: string;
	channelNo?: number | null;
}): Promise<any> {
	const res = await axios.post(`${params.apiBaseUrl}/sales/sync/bizdata-product-detail`, {
		date_from: params.from,
		date_to: params.to,
		channel_no: params.channelNo ?? null,
		sort: 'payAmount',
	});
	return res.data;
}

