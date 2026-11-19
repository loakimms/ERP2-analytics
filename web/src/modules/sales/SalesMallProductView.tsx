import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { format, subDays } from 'date-fns';
import { fetchSalesProductsByMall, type SalesMallProductResponse, type SalesMallProductRow } from './salesApi';
import { SalesDateRangeControls } from './SalesDateRangeControls';

function toYmd(d: Date): string {
	return format(d, 'yyyy-MM-dd');
}

function fmtWon(n: number): string {
	const v = Number(n) || 0;
	return `${Math.round(v).toLocaleString('ko-KR')}원`;
}

function fmtInt(n: number | null | undefined): string {
	if (n == null) return '—';
	return `${Math.round(Number(n) || 0).toLocaleString('ko-KR')}`;
}

function diffTone(v: number): string {
	return v >= 0 ? '#86efac' : '#fecaca';
}

export const SalesMallProductView: React.FC<{ apiBaseUrl: string }> = (props) => {
	const today = useMemo(() => new Date(), []);
	const [fromYmd, setFromYmd] = useState(() => toYmd(subDays(today, 13)));
	const [toYmd2, setToYmd2] = useState(() => toYmd(today));
	const [compareFromYmd, setCompareFromYmd] = useState(() => toYmd(subDays(today, 27)));
	const [compareToYmd, setCompareToYmd] = useState(() => toYmd(subDays(today, 14)));
	const [mallKey, setMallKey] = useState('');
	const [loading, setLoading] = useState(false);
	const [error, setError] = useState('');
	const [data, setData] = useState<SalesMallProductResponse | null>(null);

	const refresh = useCallback(async () => {
		setLoading(true);
		setError('');
		try {
			const res = await fetchSalesProductsByMall({
				apiBaseUrl: props.apiBaseUrl,
				from: fromYmd,
				to: toYmd2,
				compareFrom: compareFromYmd,
				compareTo: compareToYmd,
				mallKey,
			});
			setData(res);
			if (!mallKey && res.selected_mall_key) setMallKey(res.selected_mall_key);
		} catch (e: any) {
			setData(null);
			setError(String(e?.response?.data?.detail ?? e?.message ?? e ?? '조회 실패'));
		} finally {
			setLoading(false);
		}
	}, [props.apiBaseUrl, fromYmd, toYmd2, compareFromYmd, compareToYmd, mallKey]);

	useEffect(() => {
		void refresh();
	}, [refresh]);

	const selectedMall = data?.selected_mall || null;
	const compareMall = data?.compare?.selected_mall || null;
	const rows = data?.rows || [];
	const totalAmount = Number(selectedMall?.amount || 0);
	const compareAmount = Number(compareMall?.amount || 0);
	const skuAmount = Number(selectedMall?.sku_amount || 0);
	const missingAmount = Number(selectedMall?.sku_unprovided_amount || 0);
	const diffAmount = totalAmount - compareAmount;
	const diffPct = compareAmount > 0 ? (diffAmount / compareAmount) * 100 : null;

	const skuRows = useMemo(() => rows.filter((r) => r.sku_provided), [rows]);
	const unprovidedRows = useMemo(() => rows.filter((r) => !r.sku_provided), [rows]);

	const renderStatus = (row: SalesMallProductRow): string => {
		if (!row.sku_provided) return 'SKU 미제공';
		if (row.comparison_status === 'comparable') return '비교 가능';
		return '비교 불가';
	};

	return (
		<div style={{ display: 'grid', gap: 12, minWidth: 0 }}>
			<div className="card">
				<div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'flex-start', flexWrap: 'wrap' }}>
					<div style={{ minWidth: 0 }}>
						<div className="card-title">상품별 판매 현황</div>
						<div className="card-caption" style={{ marginTop: 4 }}>
							쇼핑몰별 실제 SKU 제공 범위 안에서는 SKU별 판매수량·매출액을 표시하고, SKU가 없는 보완 매출은 `SKU 미제공`으로 분리합니다.
						</div>
					</div>
					<button type="button" className="btn-ghost" onClick={() => void refresh()} disabled={loading}>
						새로고침
					</button>
				</div>
				{error ? (
					<div style={{ marginTop: 12, color: '#fecaca', fontSize: 12, whiteSpace: 'pre-wrap' }}>{error}</div>
				) : null}
			</div>

			<div className="card" style={{ display: 'grid', gridTemplateColumns: 'minmax(260px, 0.8fr) minmax(320px, 1fr) minmax(320px, 1fr)', gap: 12 }}>
				<div>
					<div style={{ fontSize: 11, fontWeight: 900, color: '#cbd5e1', marginBottom: 6 }}>쇼핑몰 선택</div>
					<select className="input" value={mallKey} disabled={loading} onChange={(e) => setMallKey(e.target.value)}>
						{(data?.malls || []).map((m: any) => (
							<option key={String(m.mall_key)} value={String(m.mall_key)}>
								{String(m.mall_name || m.mall_key)} · {fmtWon(Number(m.amount) || 0)}
							</option>
						))}
					</select>
					<div style={{ fontSize: 11, color: '#94a3b8', marginTop: 8 }}>
						로아글로벌 주식회사, R)기타 미용실은 상품별 선택 목록에서 제외됩니다.
					</div>
				</div>
				<SalesDateRangeControls
					fromYmd={fromYmd}
					toYmd={toYmd2}
					disabled={loading}
					compact
					title="조회 기간"
					ariaLabel="sales-product-date-range"
					onChange={({ fromYmd: nextFromYmd, toYmd: nextToYmd }) => {
						setFromYmd(nextFromYmd);
						setToYmd2(nextToYmd);
					}}
				/>
				<SalesDateRangeControls
					fromYmd={compareFromYmd}
					toYmd={compareToYmd}
					disabled={loading}
					compact
					title="비교 기간"
					ariaLabel="sales-product-compare-date-range"
					onChange={({ fromYmd: nextFromYmd, toYmd: nextToYmd }) => {
						setCompareFromYmd(nextFromYmd);
						setCompareToYmd(nextToYmd);
					}}
				/>
			</div>

			<div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 }}>
				<div className="card" style={{ padding: 12 }}>
					<div className="card-caption">쇼핑몰 전체 매출</div>
					<div style={{ fontSize: 18, fontWeight: 900, marginTop: 6 }}>{fmtWon(totalAmount)}</div>
					<div style={{ fontSize: 11, color: diffTone(diffAmount), marginTop: 4 }}>
						비교 대비 {diffAmount >= 0 ? '+' : ''}{fmtWon(diffAmount)}{diffPct == null ? '' : ` (${diffPct >= 0 ? '+' : ''}${diffPct.toFixed(1)}%)`}
					</div>
				</div>
				<div className="card" style={{ padding: 12 }}>
					<div className="card-caption">SKU 확인 매출</div>
					<div style={{ fontSize: 18, fontWeight: 900, marginTop: 6 }}>{fmtWon(skuAmount)}</div>
					<div style={{ fontSize: 11, color: '#94a3b8', marginTop: 4 }}>{fmtInt(Number(selectedMall?.sku_quantity || 0))}개 · {fmtInt(Number(selectedMall?.sku_days || 0))}일</div>
				</div>
				<div className="card" style={{ padding: 12 }}>
					<div className="card-caption">SKU 미제공 매출</div>
					<div style={{ fontSize: 18, fontWeight: 900, marginTop: 6 }}>{fmtWon(missingAmount)}</div>
					<div style={{ fontSize: 11, color: '#94a3b8', marginTop: 4 }}>수량은 0이 아니라 미제공입니다.</div>
				</div>
			</div>

			<div className="card">
				<div className="card-title">SKU별 판매수량·매출액</div>
				<div className="card-caption" style={{ marginTop: 4 }}>
					SKU가 한쪽 기간에만 존재하면 증감률은 비교 불가로 표시합니다. `SKU 미제공` 행은 ZIP 보완 매출입니다.
				</div>
				<div style={{ overflowX: 'auto', marginTop: 10 }}>
					<table className="table" aria-label="sales-mall-product-table" style={{ minWidth: 980 }}>
						<thead>
							<tr>
								<th>상품 / SKU</th>
								<th>상태</th>
								<th style={{ textAlign: 'right' }}>조회 판매수량</th>
								<th style={{ textAlign: 'right' }}>조회 매출액</th>
								<th style={{ textAlign: 'right' }}>비교 판매수량</th>
								<th style={{ textAlign: 'right' }}>비교 매출액</th>
								<th style={{ textAlign: 'right' }}>매출 차액</th>
								<th style={{ textAlign: 'right' }}>증감률</th>
							</tr>
						</thead>
						<tbody>
							{[...skuRows, ...unprovidedRows].map((row) => (
								<tr key={row.sku_key}>
									<td>
										<div style={{ fontWeight: 900 }}>{row.product_name || '상품명 없음'}</div>
										<div style={{ fontSize: 11, color: '#94a3b8' }}>
											{row.option_name ? `${row.option_name} · ` : ''}{row.external_item_key || row.source_label || row.sku_key}
										</div>
									</td>
									<td>{renderStatus(row)}</td>
									<td style={{ textAlign: 'right' }}>{fmtInt(row.current.quantity)}</td>
									<td style={{ textAlign: 'right', fontWeight: 900 }}>{fmtWon(row.current.amount)}</td>
									<td style={{ textAlign: 'right' }}>{fmtInt(row.compare.quantity)}</td>
									<td style={{ textAlign: 'right' }}>{fmtWon(row.compare.amount)}</td>
									<td style={{ textAlign: 'right', color: diffTone(row.diff.amount), fontWeight: 900 }}>{row.diff.amount >= 0 ? '+' : ''}{fmtWon(row.diff.amount)}</td>
									<td style={{ textAlign: 'right' }}>{row.diff.amount_pct == null ? '비교 불가' : `${row.diff.amount_pct >= 0 ? '+' : ''}${row.diff.amount_pct.toFixed(1)}%`}</td>
								</tr>
							))}
							{rows.length === 0 ? (
								<tr>
									<td colSpan={8} style={{ textAlign: 'center', color: '#94a3b8', padding: 18 }}>
										{loading ? '로딩 중...' : '표시할 데이터가 없습니다.'}
									</td>
								</tr>
							) : null}
						</tbody>
					</table>
				</div>
			</div>
		</div>
	);
};
