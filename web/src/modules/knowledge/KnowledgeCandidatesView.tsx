import React, { useState } from 'react';
import { KmBadge, KmNotice, KmResource, KmSection, KmSelectButton, fetchedAtText } from './KnowledgeCommon';
import {
	CONTENT_VALIDATION_LABELS,
	KNOWLEDGE_BASE,
	KnowledgeGet,
	PRODUCT_LABELS,
	QUEUE_FILTER_LABELS,
	QueueResponse,
	USE_AUTHORITY_LABELS,
	fmt,
	label,
	useKnowledgeResource,
} from './knowledgeApi';

const PAGE = 20;
const FILTERS = Object.keys(QUEUE_FILTER_LABELS);

const excerpt = (text: string, n = 70) => (text.length > n ? `${text.slice(0, n)}…` : text);

export function KnowledgeCandidatesView({
	get,
	selectedId,
	onOpenReview,
}: {
	get: KnowledgeGet;
	selectedId: string | null;
	onOpenReview: (knowledgeId: string) => void;
}): JSX.Element {
	const [filter, setFilter] = useState('all_candidates');
	const [contentFilter, setContentFilter] = useState('');
	const [productGroup, setProductGroup] = useState('');
	const [offset, setOffset] = useState(0);
	const queue = useKnowledgeResource<QueueResponse>(get, `${KNOWLEDGE_BASE}/queue`, {
		queue_filter: filter,
		content_validation: contentFilter || undefined,
		product_group: productGroup || undefined,
		limit: PAGE,
		offset,
	});

	return (
		<KmSection
			title="지식 후보"
			description="자동 추출된 전문 안내를 가진 답글 목록입니다. 행을 선택하면 검토 및 승인 화면에서 원문과 근거를 함께 봅니다."
		>
			<KmNotice tone="info" title="주장 묶음 기능 준비 중 — 현재는 답글 단위 후보">
				같은 내용의 주장을 여러 답글에서 묶어 보는 기능은 아직 없습니다. 지금 목록의 한 줄은 지식 1개가 아니라 답글 1건입니다.
			</KmNotice>
			<div className="km-filter-row" role="group" aria-label="후보 범위">
				{FILTERS.map((f) => (
					<KmSelectButton
						key={f}
						selected={filter === f}
						onClick={() => {
							setFilter(f);
							setOffset(0);
						}}
					>
						{QUEUE_FILTER_LABELS[f]}
					</KmSelectButton>
				))}
			</div>
			<div className="km-filter-row" role="group" aria-label="후보 조건">
				<label className="km-field">
					답글 검토 상태
					<select
						aria-label="답글 검토 상태"
						value={contentFilter}
						onChange={(e) => {
							setContentFilter(e.target.value);
							setOffset(0);
						}}
					>
						<option value="">전체</option>
						{Object.entries(CONTENT_VALIDATION_LABELS).map(([value, text]) => (
							<option key={value} value={value}>
								{text}
							</option>
						))}
					</select>
				</label>
				<label className="km-field">
					제품군
					<select
						aria-label="제품군"
						value={productGroup}
						onChange={(e) => {
							setProductGroup(e.target.value);
							setOffset(0);
						}}
					>
						<option value="">전체</option>
						{Object.entries({ ...PRODUCT_LABELS, UNMAPPED: '제품 미확인' }).map(([value, text]) => (
							<option key={value} value={value}>
								{text}
							</option>
						))}
					</select>
				</label>
			</div>
			<KmResource resource={queue}>
				{(data) => (
					<>
						<p className="km-muted">
							조건에 맞는 답글 {fmt(data.total)}개 중 {fmt(data.total ? offset + 1 : 0)}–{fmt(Math.min(offset + PAGE, data.total))}번째 · {fetchedAtText(queue)}
						</p>
						<table className="km-table" aria-label="지식 후보 목록">
							<thead>
								<tr>
									<th scope="col">선택</th>
									<th scope="col">제품군</th>
									<th scope="col">답글 요약</th>
									<th scope="col">안내 항목</th>
									<th scope="col">답글 검토</th>
									<th scope="col">현재 사용 상태</th>
								</tr>
							</thead>
							<tbody>
								{data.items.map((item) => {
									const selected = item.knowledge_id === selectedId;
									return (
										<tr key={item.knowledge_id} className={selected ? 'is-selected' : undefined} aria-selected={selected}>
											<td>
												<KmSelectButton selected={selected} onClick={() => onOpenReview(item.knowledge_id)} ariaLabel={`검토 열기 ${item.analysis_labels?.[0] || ''}`}>
													검토
												</KmSelectButton>
											</td>
											<td>{label(PRODUCT_LABELS, item.product_group)}</td>
											<td className="km-cell-text">{excerpt(item.reply_text || '')}</td>
											<td>{fmt(item.knowhow_items?.length || 0)}개</td>
											<td>
												<KmBadge tone={item.content_validation === 'APPROVED' ? 'ok' : item.content_validation === 'PENDING' ? 'neutral' : 'warn'}>
													{label(CONTENT_VALIDATION_LABELS, item.content_validation)}
												</KmBadge>
												{item.revalidation_required ? <KmBadge tone="warn">재검토 필요</KmBadge> : null}
											</td>
											<td>{label(USE_AUTHORITY_LABELS, item.current_use_authority)}</td>
										</tr>
									);
								})}
							</tbody>
						</table>
						<div className="km-pager">
							<button type="button" className="km-btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
								이전
							</button>
							<button type="button" className="km-btn" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>
								다음
							</button>
						</div>
					</>
				)}
			</KmResource>
		</KmSection>
	);
}
