import React, { useState } from 'react';
import { KnowledgeClaimDecisionForm, SourceQuote, WriteTargetBadge } from './KnowledgeClaimDecisionForm';
import { KmBadge, KmNotice, KmResource, KmSection, KmSelectButton, fetchedAtText } from './KnowledgeCommon';
import {
	AI_USAGE_LABELS,
	APPROVAL_STATE_LABELS,
	ASPECT_LABELS,
	ApprovalUnitDetail,
	ApprovalUnitList,
	CLAIM_TYPE_LABELS,
	ClaimApprovalSaved,
	ClaimApprovalSummary,
	KNOWLEDGE_BASE,
	KnowledgeGet,
	KnowledgePost,
	OPERATIONAL_ENVIRONMENT,
	RELEASE_STATE_LABELS,
	RISK_LEVEL_LABELS,
	RISK_QUEUES,
	fmt,
	label,
	productNames,
	sourceNumber,
	useKnowledgeResource,
} from './knowledgeApi';

const PAGE = 20;

const riskTone = (level: string | undefined) =>
	level === 'AUTO_BLOCK' ? 'error' : level === 'HOLD_ONLY' || level === 'OWNER_OR_OFFICIAL_REQUIRED' ? 'warn' : level === 'ADMIN_REVIEW' ? 'neutral' : 'off';

/** The server resolves a bare number against every source kind (review reply, product/customer Q&A). */
export function normalizeKnowledgeId(raw: string): string {
	return raw.trim();
}

const aspects = (list: string[]) => (list.length ? list.map((a) => label(ASPECT_LABELS, a)).join(', ') : '-');

function UnitDetail({
	get,
	post,
	unitKey,
	knowledgeId,
	onSaved,
}: {
	get: KnowledgeGet;
	post?: KnowledgePost;
	unitKey: string;
	knowledgeId: string;
	onSaved: () => void;
}) {
	const detail = useKnowledgeResource<ApprovalUnitDetail>(
		get,
		`${KNOWLEDGE_BASE}/approval-units/${encodeURIComponent(unitKey)}`,
		knowledgeId ? { knowledge_id: knowledgeId } : undefined,
	);
	const [saved, setSaved] = useState<ClaimApprovalSaved | null>(null);
	return (
		<KmResource resource={detail}>
			{(d) => (
				<div className="km-review" data-testid="km-unit-detail">
					<h4>
						{label(CLAIM_TYPE_LABELS, d.unit.claim_type)} · {productNames(d.unit.products)}{' '}
						<KmBadge tone={riskTone(d.risk.overall)}>{label(RISK_LEVEL_LABELS, d.risk.overall)}</KmBadge>
					</h4>
					{d.risk.not_detected_is_not_safe ? (
						<p className="km-muted">위험이 탐지되지 않았다는 것은 안전하다는 확정이 아닙니다. 근거 확인은 그대로 필요합니다.</p>
					) : null}
					<KnowledgeClaimDecisionForm
						key={d.unit.unit_key}
						d={d}
						initialTarget={knowledgeId ? (d.members || []).find((m) => m.knowledge_id === knowledgeId && m.trace_complete)?.claim_ref : undefined}
						post={post}
						saved={saved}
						onSaved={(res) => {
							setSaved(res);
							if (!res) return;
							detail.reload();
							onSaved();
						}}
					/>
				</div>
			)}
		</KmResource>
	);
}

export function KnowledgeClaimApprovalView({ get, post }: { get: KnowledgeGet; post?: KnowledgePost }): JSX.Element {
	const [risk, setRisk] = useState<string>('');
	const [offset, setOffset] = useState(0);
	const [selected, setSelected] = useState<string | null>(null);
	const [focusId, setFocusId] = useState('');
	const [searchText, setSearchText] = useState('');
	const [knowledgeId, setKnowledgeId] = useState('');
	const summary = useKnowledgeResource<ClaimApprovalSummary>(get, `${KNOWLEDGE_BASE}/claim-approvals/summary`);
	const params = { offset, limit: PAGE, ...(risk ? { risk } : {}), ...(knowledgeId ? { knowledge_id: knowledgeId } : {}) };
	const search = (raw: string) => {
		setKnowledgeId(normalizeKnowledgeId(raw));
		setOffset(0);
		setSelected(null);
	};
	const list = useKnowledgeResource<ApprovalUnitList>(get, `${KNOWLEDGE_BASE}/approval-units`, params);
	const pick = (r: string) => {
		setRisk(r);
		setOffset(0);
		setSelected(null);
	};
	return (
		<KmSection
			title="주장 검토 및 승인"
			description="상담 답글에서 뽑은 주장을 원문·근거와 함께 확인하고 승인·보류·제외를 기록합니다. 답글 전체 승인과는 별개입니다."
		>
			<KmResource resource={summary}>
				{(s) => (
					<div data-testid="km-claim-summary">
						<KmNotice tone="warn" title="AI 미사용 · 릴리스 미반영">
							{`릴리스 상태 ${label(RELEASE_STATE_LABELS, s.release_state)} · ${label(AI_USAGE_LABELS, s.ai_usage)}. 승인해도 리뷰 AI는 이 기록을 자동으로 사용하지 않습니다.`}
						</KmNotice>
						<div className="km-queue-grid" role="group" aria-label="검토 대기열">
							{RISK_QUEUES.map((q) => (
								<button
									key={q.id}
									type="button"
									className={`km-queue${risk === q.id ? ' is-selected' : ''}`}
									aria-pressed={risk === q.id}
									aria-label={`${q.label} ${fmt(s.risk_counts?.[q.id] ?? null)}개`}
									onClick={() => pick(risk === q.id ? '' : q.id)}
									data-testid={`km-queue-${q.id}`}
								>
									<span className="km-queue-label">{q.label}</span>
									<span className="km-queue-count">{fmt(s.risk_counts?.[q.id] ?? null)}</span>
									<span className="km-queue-help">{q.help}</span>
								</button>
							))}
						</div>
						<p className="km-muted">
							전체 {fmt(s.registry_counts?.units)}개 · {s.store_configured ? `판정 기록 ${fmt(s.record_count)}건` : '승인 저장소 미구성'} · 쓰기 스위치{' '}
							{s.write_enabled ? '켜짐' : '꺼짐'} · {fetchedAtText(summary)}
						</p>
						<p data-testid="km-write-target">
							{s.write_target?.isolated ? (
								<KmBadge tone="warn">격리 테스트 환경 — 저장은 격리 테스트 DB에만 기록됩니다</KmBadge>
							) : s.write_target?.environment === OPERATIONAL_ENVIRONMENT ? (
								<WriteTargetBadge t={s.write_target} />
							) : (
								<KmBadge tone="off">운영 저장 차단 (격리 테스트 환경 아님)</KmBadge>
							)}
						</p>
					</div>
				)}
			</KmResource>
			<nav className="km-tabs" aria-label="위험 등급 필터">
				<KmSelectButton selected={risk === ''} onClick={() => pick('')} ariaLabel="전체">
					전체
				</KmSelectButton>
				{risk ? <span className="km-muted">선택한 대기열: {label(RISK_LEVEL_LABELS, risk)}</span> : null}
			</nav>
			<form
				className="km-inline"
				role="search"
				onSubmit={(e) => {
					e.preventDefault();
					search(searchText);
				}}
			>
				<label className="km-field">
					답글·문의 번호로 찾기
					<input aria-label="답글·문의 번호" value={searchText} placeholder="예: 4875000316" onChange={(e) => setSearchText(e.target.value)} />
				</label>
				<button type="submit" className="km-btn">
					찾기
				</button>
				{knowledgeId ? (
					<button
						type="button"
						className="km-btn"
						onClick={() => {
							setSearchText('');
							search('');
						}}
					>
						찾기 해제
					</button>
				) : null}
			</form>
			<KmResource resource={list}>
				{(l) => (
					<>
						<table className="km-table" aria-label="검토 목록">
							<thead>
								<tr>
									<th scope="col">상담 원문</th>
									<th scope="col">유형 · 제품</th>
									<th scope="col">다루는 내용</th>
									<th scope="col">위험</th>
									<th scope="col">판정</th>
									<th scope="col" />
								</tr>
							</thead>
							<tbody>
								{l.items.map((u) => (
									<tr key={u.unit_key} className={selected === u.unit_key ? 'is-selected' : ''}>
										<td className="km-cell-text">
											<SourceQuote excerpt={u.preview} />
											{u.member_count > 1 ? <span className="km-muted">같은 내용 {fmt(u.member_count)}개</span> : null}
										</td>
										<td>
											{label(CLAIM_TYPE_LABELS, u.claim_type)}
											<br />
											<span className="km-muted">{productNames(u.products)}</span>
											{u.focus_knowledge_id ? (
												<>
													<br />
													<span className="km-muted">찾은 원문: {sourceNumber(u.focus_knowledge_id)}</span>
												</>
											) : null}
										</td>
										<td>{aspects(u.aspects)}</td>
										<td>
											<KmBadge tone={riskTone(u.risk_overall)}>{label(RISK_LEVEL_LABELS, u.risk_overall)}</KmBadge>
										</td>
										<td>
											{u.approval_state ? label(APPROVAL_STATE_LABELS, u.approval_state) : '저장소 미구성'}
											{u.approval_state && !u.unit_decided && u.claims_decided && u.member_count > 1 ? (
												<>
													<br />
													<span className="km-muted">
														주장 {fmt(u.claims_decided)}/{fmt(u.member_count)}개만 판정
													</span>
												</>
											) : null}
										</td>
										<td>
											<KmSelectButton selected={selected === u.unit_key} onClick={() => {
													setSelected(u.unit_key);
													setFocusId(u.focus_knowledge_id || '');
												}}
												ariaLabel={`단위 보기 ${u.unit_key}`}>
												검토
											</KmSelectButton>
										</td>
									</tr>
								))}
							</tbody>
						</table>
						<p className="km-muted">
							{fmt(l.total)}개 중 {fmt(l.total ? offset + 1 : 0)}–{fmt(Math.min(offset + PAGE, l.total))}{' '}
							<button type="button" className="km-btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
								이전
							</button>{' '}
							<button type="button" className="km-btn" disabled={offset + PAGE >= l.total} onClick={() => setOffset(offset + PAGE)}>
								다음
							</button>
						</p>
					</>
				)}
			</KmResource>
			{selected ? (
				<UnitDetail
					get={get}
					post={post}
					unitKey={selected}
					knowledgeId={focusId}
					onSaved={() => {
						summary.reload();
						list.reload();
					}}
				/>
			) : null}
		</KmSection>
	);
}
