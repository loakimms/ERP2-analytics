import React, { useEffect, useState } from 'react';
import { KmBadge, KmNotice, KmResource } from './KnowledgeCommon';
import { aspectText } from './KnowledgeSimpleReviewView';
import {
	BLOCKED_GROUP_HELP,
	BLOCKED_REFUSAL_TEXT,
	BlockedItems,
	BlockedRow,
	BlockedSummary,
	INBOX_SAVE_REASON_TEXT,
	InboxApproveResult,
	KNOWLEDGE_BASE,
	KnowledgeGet,
	KnowledgePost,
	REPLY_EXCLUDED_TITLE,
	classifyKnowledgeError,
	isReplyKnowledgeExcluded,
	fmt,
	productNames,
	useKnowledgeResource,
} from './knowledgeApi';

const BLOCKED = `${KNOWLEDGE_BASE}/simple-review/inbox/blocked`;
const PAGE = 50;
const STATEMENT_MIN = 5;

/** 막힌 지식 (Owner 2026-12-10): blocked knowledge sorted by why it is blocked. The admin reads the rows of a group,
 * unticks what should not be approved, writes the reason once and approves the rest. Safety blocks take no reason. */
export function KnowledgeBlockedView({ get, post, onSaved }: { get: KnowledgeGet; post?: KnowledgePost; onSaved?: () => void }): JSX.Element {
	const summary = useKnowledgeResource<BlockedSummary>(get, BLOCKED);
	const [group, setGroup] = useState<string | null>(null);
	const [offset, setOffset] = useState(0);
	return (
		<section className="km-blocked" data-testid="km-blocked">
			{isReplyKnowledgeExcluded(summary.data?.save) ? (
				<p className="km-muted" data-testid="km-blocked-ref-help">
					자동 규칙 때문에 승인하지 못한 지식을 막힌 이유별로 모았습니다. 지금은 참고용이라 묶음을 열어 원문만 볼 수 있습니다.
				</p>
			) : (
				<p className="km-muted">
					자동 규칙 때문에 승인하지 못한 지식을 막힌 이유별로 모았습니다. 묶음을 열어 원문을 읽고, 승인하지 않을 행은 선택을 풀고, 승인 이유를 한 번 적어
					승인합니다. 안전 차단(효능·신체 증상·인증 표현 등)은 이유를 적어도 승인하지 않습니다.
				</p>
			)}
			<KmResource resource={summary} loadingText="막힌 지식을 분류하는 중… (처음 한 번은 1~2분 걸릴 수 있습니다)">
				{(s) => (
					<>
						<table className="km-table km-blocked-groups" data-testid="km-blocked-groups">
							<thead>
								<tr>
									<th>막힌 이유</th>
									<th>지식</th>
									<th>답글</th>
									<th>{isReplyKnowledgeExcluded(s.save) ? '승인' : '이유 입력 승인'}</th>
									<th aria-label="열기" />
								</tr>
							</thead>
							<tbody>
								{s.groups.map((g) => (
									<React.Fragment key={g.group}>
									<tr data-testid="km-blocked-group" className={group === g.group ? 'is-open' : undefined}>
										<td>
											<strong>{g.label}</strong>
											<div className="km-muted">{BLOCKED_GROUP_HELP[g.group]}</div>
										</td>
										<td>{fmt(g.units)}</td>
										<td>{fmt(g.replies)}</td>
										<td>
											{isReplyKnowledgeExcluded(s.save) ? (
												<KmBadge tone="off">승인 제외</KmBadge>
											) : g.admin_reason_allowed ? (
												<KmBadge tone="ok">가능 {fmt(g.approvable_units)}건</KmBadge>
											) : (
												<KmBadge tone="off">승인 불가</KmBadge>
											)}
										</td>
										<td>
											<button
												type="button"
												className="km-btn km-btn-link"
												data-testid={`km-blocked-open-${g.group}`}
												onClick={() => {
													setGroup(group === g.group ? null : g.group);
													setOffset(0);
												}}
											>
												{group === g.group ? '접기' : '열기'}
											</button>
										</td>
									</tr>
									{group === g.group ? (
										<tr className="km-inbox-detail-row km-blocked-group-detail">
											<td colSpan={5}>
												<GroupRows
													key={`${group}:${offset}`}
													get={get}
													post={post}
													group={group}
													allowed={g.admin_reason_allowed && !isReplyKnowledgeExcluded(s.save)}
													excluded={isReplyKnowledgeExcluded(s.save)}
													reasonMin={s.reason_min}
													offset={offset}
													setOffset={setOffset}
													onSaved={() => {
														summary.reload();
														onSaved?.();
													}}
												/>
											</td>
										</tr>
									) : null}
									</React.Fragment>
								))}
							</tbody>
						</table>
					</>
				)}
			</KmResource>
		</section>
	);
}

function GroupRows({
	get,
	post,
	group,
	allowed,
	excluded = false,
	reasonMin,
	offset,
	setOffset,
	onSaved,
}: {
	get: KnowledgeGet;
	post?: KnowledgePost;
	group: string;
	allowed: boolean;
	excluded?: boolean;
	reasonMin: number;
	offset: number;
	setOffset: (n: number) => void;
	onSaved: () => void;
}) {
	const list = useKnowledgeResource<BlockedItems>(get, `${BLOCKED}/items`, {
		group,
		offset,
		limit: PAGE,
	});
	const [picked, setPicked] = useState<Record<string, boolean>>({});
	const [statements, setStatements] = useState<Record<string, string>>({});
	const [open, setOpen] = useState<string | null>(null);
	const [reason, setReason] = useState('');
	const [busy, setBusy] = useState(false);
	const [message, setMessage] = useState<{
		tone: 'info' | 'warn' | 'error';
		text: string;
	} | null>(null);

	// the group is approved as a whole: every approvable row starts selected, the admin unticks the exceptions
	useEffect(() => {
		if (list.data && allowed) setPicked(Object.fromEntries(list.data.items.filter((r) => r.judgement_ok).map((r) => [r.unit_key, true])));
	}, [list.data, allowed]);

	async function approve(rows: BlockedRow[], save: boolean) {
		const keys = rows.filter((r) => picked[r.unit_key]).map((r) => r.unit_key);
		if (!keys.length) return;
		const missing = rows.filter((r) => picked[r.unit_key] && r.needs_statement && (statements[r.unit_key] || '').trim().length < STATEMENT_MIN);
		if (missing.length) {
			setMessage({
				tone: 'warn',
				text: `승인 문장을 써야 하는 행 ${fmt(missing.length)}건에 문장을 쓰거나 선택을 풀어 주세요.`,
			});
			return;
		}
		if (!save || !post) {
			setMessage({
				tone: 'warn',
				text: `${INBOX_SAVE_REASON_TEXT}. 선택한 ${fmt(keys.length)}건은 저장하지 않았습니다.`,
			});
			return;
		}
		setBusy(true);
		try {
			const body = {
				unit_keys: keys,
				reason: reason.trim(),
				statements: Object.fromEntries(keys.filter((k) => statements[k]).map((k) => [k, (statements[k] || '').trim()])),
			};
			const res = await post<InboxApproveResult>(`${BLOCKED}/approve`, body);
			const c = res.data?.counts || {};
			const saved = (c.SAVED || 0) + (c.DUPLICATE || 0);
			const refused = (res.data?.results || []).filter((r) => r.status !== 'SAVED' && r.status !== 'DUPLICATE');
			const codes = Array.from(new Set(refused.map((r) => BLOCKED_REFUSAL_TEXT[r.code || ''] || r.code || r.status)));
			setMessage({
				tone: refused.length ? 'warn' : 'info',
				text: `승인 저장 ${fmt(saved)}건${refused.length ? ` · 저장 안 됨 ${fmt(refused.length)}건 (${codes.join(', ')})` : ''}`,
			});
			setStatements({});
			list.reload();
			onSaved();
		} catch (err) {
			const e = classifyKnowledgeError(err);
			setMessage({
				tone: 'error',
				text: `저장하지 못했습니다: ${e.code === 'INBOX_APPROVE_SAVE_NOT_AVAILABLE' ? INBOX_SAVE_REASON_TEXT : e.code || e.kind}`,
			});
		} finally {
			setBusy(false);
		}
	}

	return (
		<KmResource resource={list} loadingText="원문을 불러오는 중…">
			{(l) => {
				const count = l.items.filter((r) => picked[r.unit_key]).length;
				const reasonOk = reason.trim().length >= reasonMin;
				return (
					<div className="km-blocked-rows" data-testid="km-blocked-rows">
						<h4>
							{l.label} <span className="km-muted">({fmt(l.total)}건)</span>
						</h4>
						{message ? <KmNotice tone={message.tone} title={message.text} testId="km-blocked-message" /> : null}
						{!l.save.available && !excluded ? (
							<KmNotice tone="muted" title={INBOX_SAVE_REASON_TEXT} testId="km-blocked-save-off">
								내용 확인과 선택은 할 수 있지만, 승인 기록은 NAS 운영 저장소에만 저장됩니다.
							</KmNotice>
						) : null}
						{allowed ? (
							<div className="km-blocked-decide" data-testid="km-blocked-decide">
								<label className="km-inbox-statement">
									<span>승인 이유 (필수, {fmt(reasonMin)}자 이상) — 선택한 행 모두에 같은 이유가 기록됩니다</span>
									<textarea
										data-testid="km-blocked-reason"
										rows={2}
										value={reason}
										placeholder="예: 원문 답글 전체를 읽었고, 레드·브라운 모두에 맞는 내용이라 제품 구분 없이 승인함"
										onChange={(e) => setReason(e.target.value)}
									/>
								</label>
								<div className="km-inbox-bulk">
									<button
										type="button"
										className="km-btn"
										data-testid="km-blocked-approve"
										disabled={!count || !reasonOk || busy}
										title={l.save.available ? undefined : INBOX_SAVE_REASON_TEXT}
										onClick={() => approve(l.items, l.save.available)}
									>
										선택 {fmt(count)}건 승인 (이유 기록)
									</button>
									<button
										type="button"
										className="km-btn km-btn-link"
										onClick={() => setPicked(Object.fromEntries(l.items.filter((r) => r.judgement_ok).map((r) => [r.unit_key, true])))}
									>
										승인 가능 전체 선택
									</button>
									<button type="button" className="km-btn km-btn-link" onClick={() => setPicked({})}>
										선택 해제
									</button>
								</div>
							</div>
						) : excluded ? (
							<KmNotice tone="muted" title={REPLY_EXCLUDED_TITLE} testId="km-blocked-reply-excluded">
								참고용 목록입니다. 원문은 볼 수 있지만 승인하지 않습니다.
							</KmNotice>
						) : (
							<KmNotice tone="muted" title="이 묶음은 관리자 이유로 승인하지 않습니다" testId="km-blocked-not-allowed">
								{BLOCKED_GROUP_HELP[group]}
							</KmNotice>
						)}
						<table className="km-table km-inbox-table" data-testid="km-blocked-table">
							<thead>
								<tr>
									{allowed ? <th aria-label="선택" /> : null}
									<th>지식 문장</th>
									<th>제품</th>
									<th>승인 범위</th>
									<th>답글</th>
									<th aria-label="원문" />
								</tr>
							</thead>
							<tbody>
								{l.items.map((r) => {
									const isOpen = open === r.unit_key;
									const cols = allowed ? 6 : 5;
									return (
										<React.Fragment key={r.unit_key}>
											<tr data-testid="km-blocked-row" className={isOpen ? 'is-open' : undefined}>
												{allowed ? (
													<td>
														<input
															type="checkbox"
															aria-label="선택"
															disabled={!r.judgement_ok}
															checked={!!picked[r.unit_key]}
															onChange={(e) =>
																setPicked((p) => ({
																	...p,
																	[r.unit_key]: e.target.checked,
																}))
															}
														/>
													</td>
												) : null}
												<td className="km-inbox-text">
													{r.statement || <span className="km-muted">(답글 원문 미저장)</span>}
													{r.needs_statement && picked[r.unit_key] ? (
														<label className="km-inbox-statement">
															<span>승인 문장 (보류 항목을 뺀 내용으로 직접 씀)</span>
															<textarea
																data-testid="km-blocked-statement"
																rows={2}
																value={statements[r.unit_key] || ''}
																onChange={(e) =>
																	setStatements((s) => ({
																		...s,
																		[r.unit_key]: e.target.value,
																	}))
																}
															/>
														</label>
													) : null}
												</td>
												<td>{productNames(r.products)}</td>
												<td>
													{r.judgement_ok ? (
														<>
															승인: {aspectText(r.approved_aspects)}
															{r.held_aspects.length ? <div className="km-muted">보류: {aspectText(r.held_aspects)}</div> : null}
														</>
													) : (
														<KmBadge tone="off">{BLOCKED_REFUSAL_TEXT[r.judgement_code || ''] || '승인 불가'}</KmBadge>
													)}
												</td>
												<td className="km-muted">{fmt(r.replies)}건</td>
												<td>
													<button
														type="button"
														className="km-btn km-btn-link"
														data-testid="km-blocked-open-row"
														onClick={() => setOpen(isOpen ? null : r.unit_key)}
													>
														{isOpen ? '접기' : '원문'}
													</button>
												</td>
											</tr>
											{isOpen ? (
												<tr className="km-inbox-detail-row">
													<td colSpan={cols}>
														<div className="km-inbox-detail" data-testid="km-blocked-source">
															{r.text ? <p className="km-blocked-source-text">{r.text}</p> : <p className="km-muted">답글 원문이 저장되어 있지 않습니다.</p>}
															{r.replies > 1 ? <p className="km-muted">같은 문장의 답글이 {fmt(r.replies)}건 있습니다. 첫 답글만 보여 줍니다.</p> : null}
														</div>
													</td>
												</tr>
											) : null}
										</React.Fragment>
									);
								})}
							</tbody>
						</table>
						<div className="km-inbox-pager">
							<button type="button" className="km-btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
								이전
							</button>
							<span className="km-muted">
								{fmt(l.total ? offset + 1 : 0)}–{fmt(Math.min(offset + PAGE, l.total))} / {fmt(l.total)}건
							</span>
							<button type="button" className="km-btn" disabled={offset + PAGE >= l.total} onClick={() => setOffset(offset + PAGE)}>
								다음
							</button>
						</div>
					</div>
				);
			}}
		</KmResource>
	);
}
