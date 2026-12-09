import React, { useState } from 'react';
import { KmBadge, KmNotice, KmResource } from './KnowledgeCommon';
import {
	INBOX_LANES,
	INBOX_POINT_LABELS,
	INBOX_SAVE_REASON_TEXT,
	InboxApproveResult,
	InboxDetail,
	InboxItems,
	InboxLane,
	InboxRow,
	InboxSummary,
	KNOWLEDGE_BASE,
	KnowledgeGet,
	KnowledgePost,
	classifyKnowledgeError,
	fmt,
	productNames,
	useKnowledgeResource,
} from './knowledgeApi';

const INBOX = `${KNOWLEDGE_BASE}/simple-review/inbox`;
const PAGE = 20;

const pointTone = (p: string): 'warn' | 'error' | 'ok' | 'neutral' =>
	p === 'OFFICIAL_VALUE_DIFFERS' || p === 'OTHER_REPLIES_DIFFER' || p === 'SAME_GROUP_RESULT_DIFFERS' || p === 'CHECK_CONFLICTING_VARIANT'
		? 'error'
		: p === 'OFFICIAL_VALUE_MATCHES'
			? 'ok'
			: p === 'REPLIES_ONLY' || p === 'OTHER_REPLIES_MAY_DIFFER' || p === 'GREETING_OR_AGREEMENT'
				? 'neutral'
				: 'warn';

function Points({ points }: { points: string[] }) {
	return (
		<span className="km-inbox-points">
			{points.map((p) => (
				<KmBadge key={p} tone={pointTone(p)}>
					{INBOX_POINT_LABELS[p] || p}
				</KmBadge>
			))}
		</span>
	);
}

/** 지식 검토함: first screen of the knowledge page (Owner 2026-12-09). Shows the sentence itself, opens the sources on
 * demand and approves from the list. Saving goes only to the NAS approval store. */
export function KnowledgeInboxView({ get, post }: { get: KnowledgeGet; post?: KnowledgePost }): JSX.Element {
	const summary = useKnowledgeResource<InboxSummary>(get, INBOX);
	const [lane, setLane] = useState<InboxLane>('CONFLICT');
	const [offset, setOffset] = useState(0);
	return (
		<section className="km-inbox" data-testid="km-inbox">
			<header className="km-inbox-head">
				<h3>지식 검토함</h3>
				<p className="km-muted">
					답글·Q&amp;A·표준 사용법 앱에서 모은 지식입니다. 인사·동의 문장은 자동으로 뺐고, 서로 다른 내용만 &lsquo;충돌 확인 필요&rsquo;에 모았습니다.
				</p>
			</header>
			<KmResource resource={summary}>
				{(s) => (
					<>
						<div className="km-tabs km-inbox-tabs" role="tablist">
							{INBOX_LANES.map((l) => (
								<button
									key={l.id}
									type="button"
									role="tab"
									aria-selected={lane === l.id}
									className={`km-inbox-tab${lane === l.id ? ' is-selected' : ''}`}
									data-testid={`km-inbox-tab-${l.id}`}
									onClick={() => {
										setLane(l.id);
										setOffset(0);
									}}
								>
									{l.label} <strong>{fmt(s.lane_sentences?.[l.id] ?? null)}</strong>
								</button>
							))}
						</div>
						{!s.save.available ? (
							<KmNotice tone="muted" title={INBOX_SAVE_REASON_TEXT} testId="km-inbox-save-off">
								이 화면에서는 내용 확인과 선택까지 할 수 있습니다. 승인 기록은 NAS 운영 저장소 한 곳에만 저장되며, 여기서 누른 승인은 저장되지 않습니다.
							</KmNotice>
						) : null}
						<p className="km-muted" data-testid="km-inbox-lane-help">
							{INBOX_LANES.find((l) => l.id === lane)?.help}
							{lane !== 'NOT_KNOWLEDGE' ? ' 목록에서 승인하면 그 지식의 확인 항목(위험 표현·전문 내용)을 관리자가 모두 확인한 것으로 기록됩니다.' : ''}
						</p>
						<LaneList key={`${lane}:${offset}`} get={get} post={post} lane={lane} offset={offset} setOffset={setOffset} onSaved={summary.reload} />
					</>
				)}
			</KmResource>
		</section>
	);
}

function LaneList({ get, post, lane, offset, setOffset, onSaved }: { get: KnowledgeGet; post?: KnowledgePost; lane: InboxLane; offset: number; setOffset: (n: number) => void; onSaved: () => void }) {
	const list = useKnowledgeResource<InboxItems>(get, `${INBOX}/items`, { lane, offset, limit: PAGE });
	const [picked, setPicked] = useState<Record<string, string[]>>({});
	const [open, setOpen] = useState<string | null>(null);
	const [message, setMessage] = useState<{ tone: 'info' | 'warn' | 'error'; text: string } | null>(null);
	const approvable = lane !== 'NOT_KNOWLEDGE' && lane !== 'DECIDED';

	async function approve(keys: string[], save: boolean) {
		if (!keys.length) return;
		if (!save || !post) {
			setMessage({ tone: 'warn', text: `${INBOX_SAVE_REASON_TEXT}. 선택한 ${fmt(keys.length)}건은 저장하지 않았습니다.` });
			return;
		}
		try {
			const res = await post<InboxApproveResult>(`${INBOX}/approve`, { unit_keys: keys });
			const c = res.data?.counts || {};
			const saved = (c.SAVED || 0) + (c.DUPLICATE || 0);
			const detail = (c.NEEDS_DETAILED_REVIEW || 0) + (c.NOT_APPROVABLE || 0);
			const rejected = (c.REJECTED || 0) + (c.NOT_FOUND || 0);
			const parts = [`승인 저장 ${fmt(saved)}건`];
			if (detail) parts.push(`상세 검토 필요 ${fmt(detail)}건`);
			if (rejected) parts.push(`저장 거부 ${fmt(rejected)}건`);
			setMessage({ tone: rejected ? 'warn' : 'info', text: parts.join(' · ') });
			setPicked({});
			list.reload();
			onSaved();
		} catch (err) {
			const e = classifyKnowledgeError(err);
			setMessage({ tone: 'error', text: `승인하지 못했습니다: ${e.code === 'INBOX_APPROVE_SAVE_NOT_AVAILABLE' ? INBOX_SAVE_REASON_TEXT : e.code || e.kind}` });
		}
	}

	return (
		<KmResource resource={list}>
			{(l) => {
				const pickedKeys = Object.values(picked).flat();
				const rowKey = (r: InboxRow) => r.unit_keys[0] || r.unit_key;
				const okKeys = (r: InboxRow) => r.approvable_unit_keys ?? (r.list_approvable === false ? [] : r.unit_keys);
				return (
					<>
						{message ? (
							<KmNotice tone={message.tone} title={message.text} testId="km-inbox-message" />
						) : null}
						{approvable && l.items.length ? (
							<div className="km-inbox-bulk">
								<button
									type="button"
									className="km-btn"
									data-testid="km-inbox-approve-selected"
									disabled={!pickedKeys.length}
									title={l.save.available ? undefined : INBOX_SAVE_REASON_TEXT}
									onClick={() => approve(pickedKeys, l.save.available)}
								>
									선택 승인 ({fmt(Object.keys(picked).length)}문장)
								</button>
								<button
									type="button"
									className="km-btn km-btn-link"
									onClick={() => setPicked(Object.fromEntries(l.items.filter((r) => okKeys(r).length).map((r) => [rowKey(r), okKeys(r)])))}
								>
									이 페이지 전체 선택
								</button>
								{Object.keys(picked).length ? (
									<button type="button" className="km-btn km-btn-link" onClick={() => setPicked({})}>
										선택 해제
									</button>
								) : null}
							</div>
						) : null}
						{l.items.length ? (
							<table className="km-table km-inbox-table" data-testid="km-inbox-table">
								<thead>
									<tr>
										{approvable ? <th aria-label="선택" /> : null}
										<th>지식 문장</th>
										<th>확인할 점</th>
										<th>제품</th>
										<th>근거 답글</th>
										<th aria-label="작업" />
									</tr>
								</thead>
								<tbody>
									{l.items.map((r) => {
										const k = rowKey(r);
										const isOpen = open === k;
										return (
											<React.Fragment key={k}>
												<tr data-testid="km-inbox-row" className={isOpen ? 'is-open' : undefined}>
													{approvable ? (
														<td>
															<input
																type="checkbox"
																aria-label="선택"
																disabled={!okKeys(r).length}
																checked={!!picked[k]}
																onChange={(e) =>
																	setPicked((p) => {
																		const next = { ...p };
																		if (e.target.checked) next[k] = okKeys(r);
																		else delete next[k];
																		return next;
																	})
																}
															/>
														</td>
													) : null}
													<td className="km-inbox-text">{r.statement || <span className="km-muted">(답글 원문 미저장)</span>}</td>
													<td>
														<Points points={r.points} />
													</td>
													<td>{productNames(r.products)}</td>
													<td className="km-muted">
														{fmt(r.member_count)}건
														{r.source_kinds.qna ? ` (Q&A ${fmt(r.source_kinds.qna)})` : ''}
													</td>
													<td className="km-inbox-actions">
														<button type="button" className="km-btn km-btn-link" data-testid="km-inbox-open" onClick={() => setOpen(isOpen ? null : k)}>
															{isOpen ? '접기' : '자세히'}
														</button>
														{approvable && okKeys(r).length ? (
															<button
																type="button"
																className="km-btn"
																data-testid="km-inbox-approve"
																title={l.save.available ? undefined : INBOX_SAVE_REASON_TEXT}
																onClick={() => approve(okKeys(r), l.save.available)}
															>
																승인
															</button>
														) : approvable ? (
															<span className="km-muted" data-testid="km-inbox-needs-detail" title="아래 '상세 검토 화면'에서 확인 후 승인합니다">
																상세 검토 필요
															</span>
														) : null}
													</td>
												</tr>
												{isOpen ? (
													<tr className="km-inbox-detail-row">
														<td colSpan={approvable ? 6 : 5}>
															<Detail get={get} unitKey={r.unit_keys[0] ?? r.unit_key} groupSize={r.unit_keys.length} />
														</td>
													</tr>
												) : null}
											</React.Fragment>
										);
									})}
								</tbody>
							</table>
						) : (
							<KmNotice tone="muted" title="이 탭에는 검토할 지식이 없습니다" testId="km-inbox-empty" />
						)}
						<div className="km-inbox-pager">
							<button type="button" className="km-btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
								이전
							</button>
							<span className="km-muted">
								{fmt(l.total ? offset + 1 : 0)}–{fmt(Math.min(offset + PAGE, l.total))} / {fmt(l.total)}문장 (지식 {fmt(l.total_units)}건)
							</span>
							<button type="button" className="km-btn" disabled={offset + PAGE >= l.total} onClick={() => setOffset(offset + PAGE)}>
								다음
							</button>
						</div>
					</>
				);
			}}
		</KmResource>
	);
}

function Detail({ get, unitKey, groupSize }: { get: KnowledgeGet; unitKey: string; groupSize: number }) {
	const d = useKnowledgeResource<InboxDetail>(get, `${INBOX}/units/${encodeURIComponent(unitKey)}`);
	return (
		<KmResource resource={d} loadingText="원문을 불러오는 중…">
			{(x) => (
				<div className="km-inbox-detail" data-testid="km-inbox-detail">
					{groupSize > 1 ? <p className="km-muted">같은 문장이 지식 {fmt(groupSize)}건에 있습니다. 승인하면 목록 승인이 가능한 지식이 함께 승인됩니다.</p> : null}
					{x.guide_differs.length ? (
						<div className="km-inbox-block">
							<h4>표준 사용법 앱과 다른 점</h4>
							<ul>
								{x.guide_differs.map((g) => (
									<li key={g.entry_key}>
										답글 값 <strong>{g.reply_value}</strong> · 사용법 앱 값 <strong>{(g.guide_values || []).join(', ')}</strong>
										<div className="km-muted">{g.statement || g.original_text}</div>
									</li>
								))}
							</ul>
						</div>
					) : null}
					<div className="km-inbox-block">
						<h4>답글 원문 (최대 5건)</h4>
						<ul>
							{x.originals.map((o, i) => (
								<li key={i}>
									<KmBadge>{o.kind === 'qna' ? 'Q&A' : '리뷰 답글'}</KmBadge>{' '}
									{o.excerpt?.status === 'OK' ? (
										<>
											<span className="km-muted">{o.excerpt.before}</span>
											<mark>{o.excerpt.text}</mark>
											<span className="km-muted">{o.excerpt.after}</span>
										</>
									) : (
										<span className="km-muted">원문을 읽을 수 없습니다</span>
									)}
								</li>
							))}
						</ul>
					</div>
					{x.guide_related.length ? (
						<div className="km-inbox-block">
							<h4>관련된 표준 사용법 앱 내용</h4>
							<ul>
								{x.guide_related.map((g) => (
									<li key={g.entry_key}>{g.statement || g.original_text}</li>
								))}
							</ul>
						</div>
					) : null}
					{x.values.length || x.result_colors.length ? (
						<p className="km-muted">
							읽어 낸 값: {[...x.values, ...x.result_colors].join(', ')}
						</p>
					) : null}
				</div>
			)}
		</KmResource>
	);
}
