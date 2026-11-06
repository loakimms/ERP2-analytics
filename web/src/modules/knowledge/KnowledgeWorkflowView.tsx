import React, { useEffect, useState } from 'react';
import { KnowledgeClaimDecisionForm, SourceQuote, approvalErrorCode, approvalErrorText, saveBlockReason } from './KnowledgeClaimDecisionForm';
import { KmBadge, KmDetails, KmNotice, KmResource } from './KnowledgeCommon';
import {
	aspectText,
	confirmationGroups,
	evidenceSummary,
	groupLabel,
	newRequestId,
	reviewFields,
	unitScope,
	valueText,
} from './KnowledgeSimpleReviewView';
import {
	AI_USAGE_LABELS,
	ANALYSIS_CLASS_LABELS,
	ANALYSIS_UNAVAILABLE_TEXT,
	APPROVAL_STATE_LABELS,
	ASSERTION_ROLE_LABELS,
	AnalysisSnapshot,
	BoardItem,
	BoardList,
	BoardStatus,
	BoardSummary,
	BoardUnit,
	CLAIM_TYPE_LABELS,
	CONDITION_STATUS_LABELS,
	ClaimApprovalSaved,
	ClaimApprovalVerify,
	DECISION_LABELS,
	EVIDENCE_TYPE_LABELS,
	FLOW_CARDS,
	FlowCardId,
	FlowListSpec,
	HOLD_KIND_LABELS,
	HOLD_REASON_LABELS,
	HoldKind,
	KNOWLEDGE_BASE,
	KnowledgeGet,
	KnowledgePost,
	MODALITY_LABELS,
	NAS_EVIDENCE_PENDING,
	NAS_EVIDENCE_ROWS,
	NON_CLAIM_BASIS_LABELS,
	PRODUCT_FAMILY_LABELS,
	REFERENCE_LISTS,
	RELEASE_STATE_LABELS,
	RISK_CODE_LABELS,
	SCOPE_BASIS_LABELS,
	SIMPLE_HOLD_CHOICES,
	SIMPLE_REASON_LABELS,
	SIMPLE_REASON_RESOLUTION,
	fmt,
	formatKst,
	label,
	productNames,
	useKnowledgeResource,
} from './knowledgeApi';

const SIMPLE_BASE = `${KNOWLEDGE_BASE}/simple-review`;
const PAGE = 20;
const ROLES = ['COMPANY_GUIDANCE', 'CUSTOMER_EXPERIENCE_ECHO', 'CONDITIONAL_EXPECTATION'];
const STATUS_TONE: Record<BoardStatus, 'ok' | 'neutral' | 'warn' | 'error' | 'off'> = {
	PENDING: 'neutral',
	VERIFIED: 'ok',
	HOLD: 'warn',
	REVIEW_REQUIRED: 'error',
	EXCLUDED: 'off',
};
const STATUS_LABEL: Record<BoardStatus, string> = {
	PENDING: '검증 미완료',
	VERIFIED: '검증 완료',
	HOLD: '보류',
	REVIEW_REQUIRED: '재검토 필요',
	EXCLUDED: '사용 제외',
};
const REASON_SHORT: Record<string, string> = {
	BUNDLE_UNTRACEABLE: '원문 추적 불완전',
	CONDITION_UNRESOLVED: '조건 미확정',
	OWNER_DECISION_HOLD: '책임자 결정 보류 범위',
	CONFLICT_CANDIDATE: '값이 다른 답글 있음',
	LOCKED_ASPECT: '제품·조건 미확정 또는 고위험 규칙 해당',
	COLOR_CONDITION_NEEDS_REVISION: '결과 색상 조건 포함',
	CHECK_FAILED: '서버 판정 승인 불가',
	UNAPPROVED_DURATION_OR_COLOR: '시간·색상 근거 없음',
	BUNDLE_MEMBERS_DIFFER: '묶음 안 조건·제품 다름',
	CLAIM_DECISION_DIFFERS: '개별 판정과 다름',
};

const statusText = (status: BoardStatus, kind: HoldKind | null) => (status === 'HOLD' && kind ? `보류 · ${HOLD_KIND_LABELS[kind]}` : STATUS_LABEL[status]);

function evidenceState(it: BoardItem): string {
	if (it.status === 'VERIFIED') return '승인 기록 있음';
	if (it.status === 'REVIEW_REQUIRED') return '승인 뒤 근거·원문 변경';
	if (it.status === 'EXCLUDED') return '사용 제외 기록';
	if (it.status === 'HOLD' && it.hold_kind === 'ADMIN_HOLD') return '관리자 보류 기록';
	const bc = it.board_class;
	if (it.triage === 'DETAILED_REVIEW' && bc?.class === 'RISK')
		return `고위험 규칙: ${(bc.risk_codes || []).map((c) => label(RISK_CODE_LABELS, c)).join(', ')}${bc.risk_uncorroborated ? ' (사전 탐지 신호만 있음 · 안전 규칙 미확인)' : ''}`;
	if (it.triage === 'DETAILED_REVIEW' && bc?.class === 'NON_CLAIM' && bc.non_claim_basis) return label(NON_CLAIM_BASIS_LABELS, bc.non_claim_basis);
	if (it.triage === 'DETAILED_REVIEW' && bc?.class === 'SCOPE' && bc.scope_basis?.length) return bc.scope_basis.map((b) => label(SCOPE_BASIS_LABELS, b)).join(' · ');
	if (it.triage === 'DETAILED_REVIEW') return it.reasons[0] ? REASON_SHORT[it.reasons[0]] || it.reasons[0] : '판단 필요';
	if (it.evidence_types.includes('OFFICIAL_K2')) return '공식 사용설명서와 일치';
	if (it.evidence_types.includes('OWNER_K1')) return '기존 책임자 결정 연결';
	return `회사 상담 답글 ${fmt(it.source_replies)}건 (실무 근거)`;
}

type View = { kind: 'card'; id: FlowCardId } | { kind: 'reference'; id: keyof typeof REFERENCE_LISTS };

const viewSpec = (v: View): FlowListSpec | null => (v.kind === 'card' ? FLOW_CARDS.find((c) => c.id === v.id)!.list : REFERENCE_LISTS[v.id]);

function cardFigures(summary: BoardSummary, id: FlowCardId): { text: string; sub: string | null } {
	const hold = summary.cards.HOLD.by_kind;
	if (id === 'NEEDS_REVIEW') {
		const judgement = hold.NEEDS_JUDGEMENT ?? 0;
		const admin = hold.ADMIN_HOLD;
		return {
			text: admin === null ? `${fmt(judgement)}건 + 미집계` : `${fmt(judgement + admin)}건`,
			sub: `판단 필요 ${fmt(judgement)}건 (자동 분류) · 관리자 보류 ${admin === null ? '미집계' : `${fmt(admin)}건`}`,
		};
	}
	if (id === 'RISK_REVIEW') return { text: `${fmt(hold.BLOCKED ?? 0)}건`, sub: '고위험 규칙 탐지 후보 (자동 분류 · 위험 확정 아님)' };
	if (id === 'SCOPE_UNRESOLVED') {
		const d = summary.cards.HOLD.detail?.SCOPE_UNRESOLVED;
		return {
			text: `${fmt(hold.SCOPE_UNRESOLVED ?? 0)}건`,
			sub: d
				? `${SCOPE_BASIS_LABELS.PRODUCT_FAMILY_ONLY} ${fmt(d.PRODUCT_FAMILY_ONLY)} · ${SCOPE_BASIS_LABELS.PRODUCT_UNIDENTIFIED} ${fmt(d.PRODUCT_UNIDENTIFIED)} · ${SCOPE_BASIS_LABELS.CONDITION_UNRESOLVED} ${fmt(d.CONDITION_UNRESOLVED)} (한 지식이 여러 사유에 해당할 수 있음)`
				: null,
		};
	}
	const v = summary.cards.VERIFIED;
	return v ? { text: `${fmt(v.units)}건`, sub: '저장된 관리자 승인 기록 기준' } : { text: '미집계', sub: '관리자 결정 기록 저장소 미구성' };
}

function WorkflowBoard({ summary, view, onPick }: { summary: BoardSummary; view: View; onPick: (v: View) => void }) {
	if (!summary?.cards?.PENDING || !summary.cards.HOLD?.by_kind) {
		return (
			<KmNotice tone="warn" title="현재 확인 불가" testId="km-flow-board-unavailable">
				검증 현황 응답 형식이 맞지 않아 숫자를 표시하지 않았습니다. 0건으로 간주하지 말고 서버 버전을 확인하세요.
			</KmNotice>
		);
	}
	const verified = summary.cards.VERIFIED;
	const excluded = summary.cards.EXCLUDED;
	const pending = summary.cards.PENDING;
	const reviewRequired = summary.cards.REVIEW_REQUIRED;
	const hold = summary.cards.HOLD.by_kind;
	const nonClaim = summary.cards.HOLD.detail?.NON_CLAIM;
	const isRef = (id: keyof typeof REFERENCE_LISTS) => view.kind === 'reference' && view.id === id;
	return (
		<section className="km-section" aria-label="운영 지식 현황" data-testid="km-flow-board">
			<header className="km-section-head">
				<div>
					<h3 className="km-section-title">운영 지식 현황</h3>
					<p className="km-section-desc">
						현재 서버의 관리자 결정 기록과 기존 승인 규칙으로 계산합니다 · 검증 대상 지식 전체 {fmt(summary.total_units)}건 · 연결된 주장 {fmt(summary.total_claims)}개
					</p>
					<p className="km-muted" data-testid="km-flow-scope">
						집계 범위: 지금 연결된 서버의 기록만 사용합니다. 다른 서버(NAS 등)의 기록과 합치지 않았으며, 회사 전체의 최종 승인 건수가 아닙니다.
					</p>
				</div>
			</header>
			<div className="km-flow-cards" role="group" aria-label="운영 상태">
				{FLOW_CARDS.map((c) => {
					const { text, sub } = cardFigures(summary, c.id);
					const selected = view.kind === 'card' && view.id === c.id;
					return (
						<button
							key={c.id}
							type="button"
							className={`km-flow-card km-flow-card-${c.id}${selected ? ' is-selected' : ''}`}
							aria-pressed={selected}
							aria-label={`${c.label} ${text}`}
							data-testid={`km-flow-card-${c.id}`}
							onClick={() => onPick({ kind: 'card', id: c.id })}
						>
							<span className="km-flow-card-label">{c.label}</span>
							<span className="km-flow-card-count">{text}</span>
							<span className="km-flow-card-help">{c.help}</span>
							{sub ? (
								<span className="km-flow-card-sub" data-testid={`km-flow-card-sub-${c.id}`}>
									{sub}
								</span>
							) : null}
						</button>
					);
				})}
			</div>
			<dl className="km-kv km-flow-status" aria-label="관리자 결정과 AI 사용 상태" data-testid="km-flow-status">
				<div>
					<dt>자동 승인 가능 후보</dt>
					<dd data-testid="km-flow-pending">
						{fmt(pending.units)}건 — 서버 규칙상 승인 가능 · 관리자 결정 없음 · 관리자 대기열 아님
						{summary.decisions_known ? '' : ' (판정 기록 미확인 — 판정 전으로 간주한 수)'}{' '}
						<button type="button" className="km-btn km-btn-link km-btn-small" aria-pressed={isRef('PENDING')} onClick={() => onPick({ kind: 'reference', id: 'PENDING' })}>
							참고 목록
						</button>
					</dd>
				</div>
				<div>
					<dt>관리자 승인 완료</dt>
					<dd data-testid="km-flow-verified">{verified ? `${fmt(verified.units)}건 (저장된 승인 기록)` : '미집계 (관리자 결정 기록 저장소 미구성)'}</dd>
				</div>
				<div>
					<dt>AI 사용 허용</dt>
					<dd data-testid="km-flow-ai-usage">
						{label(RELEASE_STATE_LABELS, summary.release_state)} · {label(AI_USAGE_LABELS, summary.ai_usage)}
					</dd>
				</div>
				<div>
					<dt>사용 제외</dt>
					<dd>
						{excluded ? `${fmt(excluded.units)}건` : '미집계'}{' '}
						{excluded ? (
							<button type="button" className="km-btn km-btn-link km-btn-small" aria-pressed={isRef('EXCLUDED')} onClick={() => onPick({ kind: 'reference', id: 'EXCLUDED' })}>
								목록
							</button>
						) : null}
					</dd>
				</div>
				<div>
					<dt>재검토</dt>
					<dd>
						{reviewRequired ? `${fmt(reviewRequired.units)}건` : '미집계'}{' '}
						{reviewRequired ? (
							<button
								type="button"
								className="km-btn km-btn-link km-btn-small"
								aria-pressed={isRef('REVIEW_REQUIRED')}
								onClick={() => onPick({ kind: 'reference', id: 'REVIEW_REQUIRED' })}
							>
								목록
							</button>
						) : null}
					</dd>
				</div>
				<div>
					<dt>일반 표현 후보 (읽기 전용)</dt>
					<dd data-testid="km-flow-non-claim">
						{fmt(hold.NON_CLAIM ?? 0)}건
						{nonClaim ? ` — ${NON_CLAIM_BASIS_LABELS.CUSTOMER_EXPERIENCE_ECHO} ${fmt(nonClaim.CUSTOMER_EXPERIENCE_ECHO)} · ${NON_CLAIM_BASIS_LABELS.GENERAL_STATEMENT} ${fmt(nonClaim.GENERAL_STATEMENT)}` : ''}{' '}
						<button type="button" className="km-btn km-btn-link km-btn-small" aria-pressed={isRef('NON_CLAIM')} onClick={() => onPick({ kind: 'reference', id: 'NON_CLAIM' })}>
							참고 목록
						</button>
					</dd>
				</div>
				<div>
					<dt>근거 확인</dt>
					<dd>미집계 — 운영 판정 미연결 (아래 근거 분석 현황은 참고용)</dd>
				</div>
			</dl>
			<p className="km-muted" data-testid="km-flow-board-note">
				관리자 승인 완료, 자동 승인 가능 후보, AI 사용 허용은 서로 다른 상태입니다. 자동 분류 건수는 관리자 결정 건수로 세지 않습니다.
			</p>
			<p className="km-muted" data-testid="km-flow-basis">
				운영 분류 기준: 현재 서버 규칙으로 실시간 계산 · 계산 시각 {formatKst(summary.basis?.computed_at)} — 아래 근거 분석(Evidence-First) 결과와는 출처·시점이
				다릅니다.
			</p>
		</section>
	);
}

function AnalysisPanel({ s }: { s: AnalysisSnapshot }) {
	return (
		<section className="km-section km-analysis" aria-label="근거 분석 현황 (참고)" data-testid="km-analysis">
			<header className="km-section-head">
				<div>
					<h3 className="km-section-title">근거 분석 현황 (참고 · 운영 상태 아님)</h3>
					<p className="km-section-desc" data-testid="km-analysis-meta">
						{s.analysis_label || '-'} · 분석 시점 {formatKst(s.analysed_at)} · 검증 대상 {fmt(s.total_units ?? null)}건 · 확인한 증빙 문서{' '}
						{fmt(s.evidence_checked?.length ?? null)}종 · 출처 {s.source_file || '-'}
					</p>
				</div>
			</header>
			<KmNotice tone="info" title="오프라인 분석 결과입니다">
				운영 검증 정책에 연결되지 않았고, 관리자 승인이나 AI 사용 허용이 아닙니다. 검증 후보는 승인 완료가 아니며, 추가 근거 탐색 대상은 보류 확정이 아닙니다. 위 운영
				현황 숫자와 더하거나 비교하지 마세요.
			</KmNotice>
			{s.available && s.classes ? (
				<table className="km-table" aria-label="근거 분석 분류">
					<thead>
						<tr>
							<th>분석 분류</th>
							<th>지식 수</th>
							<th>주장 수</th>
						</tr>
					</thead>
					<tbody>
						{s.classes.map((c) => (
							<tr key={c.id} data-testid="km-analysis-row">
								<td>{label(ANALYSIS_CLASS_LABELS, c.id)}</td>
								<td>{fmt(c.units)}건</td>
								<td>{fmt(c.claims)}개</td>
							</tr>
						))}
					</tbody>
				</table>
			) : (
				<KmNotice tone="warn" title="분석 건수 표시 안 함" testId="km-analysis-unavailable">
					{ANALYSIS_UNAVAILABLE_TEXT[s.reason || ''] || '분석 스냅샷을 확인할 수 없습니다.'}
				</KmNotice>
			)}
		</section>
	);
}

function WorkflowList({ get, spec, refresh, onOpen }: { get: KnowledgeGet; spec: FlowListSpec; refresh: number; onOpen: (key: string) => void }) {
	const kinds = spec.holdKinds;
	const [holdKind, setHoldKind] = useState<HoldKind | null>(kinds ? kinds[0]! : null);
	const [offset, setOffset] = useState(0);
	const status = spec.status;
	const params: Record<string, unknown> = { status, offset, limit: PAGE };
	if (status === 'HOLD' && holdKind) params.hold_kind = holdKind;
	const list = useKnowledgeResource<BoardList>(get, `${SIMPLE_BASE}/board/items`, params);
	const { reload } = list;
	useEffect(() => {
		if (refresh) reload();
	}, [refresh, reload]);
	const title = spec.title;
	return (
		<section className="km-section" aria-label={title} data-testid="km-flow-list">
			<header className="km-section-head">
				<div>
					<h3 className="km-section-title">{title}</h3>
					<p className="km-section-desc">{spec.desc}</p>
				</div>
			</header>
			{kinds && kinds.length > 1 ? (
				<div className="km-inline" role="group" aria-label="보류 종류">
					{kinds.map((k) => (
						<button
							key={k}
							type="button"
							className={`km-btn km-btn-small${holdKind === k ? ' is-selected' : ''}`}
							aria-pressed={holdKind === k}
							onClick={() => {
								setHoldKind(k);
								setOffset(0);
							}}
						>
							{HOLD_KIND_LABELS[k]}
						</button>
					))}
				</div>
			) : null}
			<KmResource resource={list}>
				{(l) =>
					!Array.isArray(l?.items) ? (
						<KmNotice tone="warn" title="현재 확인 불가" testId="km-flow-list-unavailable">
							목록 응답 형식이 맞지 않아 표시하지 않았습니다.
						</KmNotice>
					) : l.total === null ? (
						<KmNotice tone="warn" title="미집계 — 승인 기록 저장소가 구성되지 않았습니다" testId="km-flow-list-unknown">
							이 상태는 저장된 관리자 판정으로만 정해집니다. 저장소가 없으면 0건이 아니라 확인할 수 없는 상태입니다.
						</KmNotice>
					) : (
						<>
							{l.items.length ? (
								<table className="km-table km-flow-table">
									<thead>
										<tr>
											<th>검증할 지식</th>
											<th>적용 제품</th>
											<th>근거 상태</th>
											<th>판정 상태</th>
											<th aria-label="작업" />
										</tr>
									</thead>
									<tbody>
										{l.items.map((it) => (
											<tr key={it.unit_key} data-testid="km-flow-row">
												<td className="km-flow-text">
													{it.preview?.status === 'OK' ? (
														it.preview.text
													) : (
														<>
															{label(CLAIM_TYPE_LABELS, it.claim_type)}
															<span className="km-muted"> (답글 원문 미저장)</span>
														</>
													)}
													<span className="km-muted"> · 같은 내용 답글 {fmt(it.source_replies)}건</span>
												</td>
												<td>
													{productNames(it.products)}
													{it.board_class && Object.keys(it.board_class.listing_families || {}).length ? (
														<span className="km-muted" data-testid="km-flow-families">
															{' '}
															· 판매 상품군{' '}
															{Object.entries(it.board_class.listing_families)
																.map(([f, n]) => `${label(PRODUCT_FAMILY_LABELS, f)} ${fmt(n)}건`)
																.join(', ')}
														</span>
													) : null}
													{it.board_class?.families_mixed ? (
														<KmBadge tone="warn">여러 제품군 섞임 — 제품군별로 따로 확인 필요</KmBadge>
													) : null}
												</td>
												<td>{evidenceState(it)}</td>
												<td>
													<KmBadge tone={STATUS_TONE[it.status]}>{statusText(it.status, it.hold_kind)}</KmBadge>
												</td>
												<td>
													<button
														type="button"
														className="km-btn km-btn-primary"
														aria-label={`검토: ${it.preview?.status === 'OK' ? it.preview.text : label(CLAIM_TYPE_LABELS, it.claim_type)}`}
														data-unit-key={it.unit_key}
														onClick={() => onOpen(it.unit_key)}
													>
														검토
													</button>
												</td>
											</tr>
										))}
									</tbody>
								</table>
							) : (
								<p className="km-muted">이 상태의 지식이 없습니다.</p>
							)}
							<p className="km-muted km-pager">
								{fmt(l.total)}건 중 {fmt(l.total ? offset + 1 : 0)}–{fmt(Math.min(offset + PAGE, l.total))}{' '}
								<button type="button" className="km-btn km-btn-small" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
									이전
								</button>{' '}
								<button type="button" className="km-btn km-btn-small" disabled={offset + PAGE >= l.total} onClick={() => setOffset(offset + PAGE)}>
									다음
								</button>
							</p>
						</>
					)
				}
			</KmResource>
		</section>
	);
}

type Mode = 'approve' | 'hold' | null;

function WorkflowReview({ r, post, onDone }: { r: BoardUnit; post?: KnowledgePost; onDone: (message: string) => void }) {
	const s = r.simple;
	const d = r.detail;
	const u = d.unit;
	const conf = s.confirmations;
	const board = r.board;
	const status: BoardStatus = board?.status || 'PENDING';
	const approvable = s.triage !== 'DETAILED_REVIEW' && Boolean(s.payload) && Boolean(conf) && status !== 'VERIFIED' && status !== 'EXCLUDED';
	const holdable = status !== 'EXCLUDED' && !(status === 'HOLD' && board?.hold_kind === 'ADMIN_HOLD');
	const suggested = SIMPLE_HOLD_CHOICES.find((c) => c.code === s.suggested_hold_reason)?.id || 'content';
	const [mode, setMode] = useState<Mode>(approvable ? 'approve' : holdable && status !== 'VERIFIED' ? 'hold' : null);
	const [ticks, setTicks] = useState<Record<string, boolean>>({});
	const [holdChoice, setHoldChoice] = useState(suggested);
	const [note, setNote] = useState('');
	const [modality, setModality] = useState(s.expression?.modality || 'OPTION');
	const [role, setRole] = useState(s.expression?.assertion_role || 'COMPANY_GUIDANCE');
	const [busy, setBusy] = useState(false);
	const [verify, setVerify] = useState<ClaimApprovalVerify | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [showDetailed, setShowDetailed] = useState(false);
	const [detailedSaved, setDetailedSaved] = useState<ClaimApprovalSaved | null>(null);

	const blockReason = saveBlockReason(d, Boolean(post));
	const groups = conf ? confirmationGroups(conf) : [];
	const allTicked = groups.every((g) => ticks[g.id]);
	const bundle = s.bundle;
	const limited = s.payload?.decision === 'APPROVED_WITH_LIMIT';
	const registered = d.policy.filter((p) => p.status === 'REGISTERED' && p.decision_text);
	const ownerHold = d.policy.filter((p) => p.status === 'REGISTRATION_HOLD');
	const previous = (d.history || []).filter((h) => h.target_kind === 'APPROVAL_UNIT');
	const latest = previous.length ? previous[previous.length - 1] : null;
	const others = (d.members || []).slice(1, 6);

	const payload = (): Record<string, unknown> | null => {
		const base = { request_id: newRequestId(), note: note.trim(), ...unitScope(d) };
		if (mode === 'approve' && s.payload && conf) {
			const fields = reviewFields(conf, groups, ticks);
			return {
				...s.payload,
				...base,
				expression_scope: conf.expression_choice ? { modality, assertion_role: role } : s.payload.expression_scope,
				...(conf.expert_review.length ? { expert_review: fields.expert } : {}),
				risk_review: fields.risk,
			};
		}
		if (mode === 'hold') {
			const code = SIMPLE_HOLD_CHOICES.find((c) => c.id === holdChoice)?.code || 'RISK_REVIEW_PENDING';
			return { ...base, decision: 'HOLD', hold_reason: code, approved_aspects: [], held_aspects: u.aspects, excluded_aspects: [] };
		}
		return null;
	};

	const submit = async () => {
		const body = payload();
		if (!post || !body) return;
		setBusy(true);
		setError(null);
		setVerify(null);
		try {
			const v = (await post<ClaimApprovalVerify>(`${KNOWLEDGE_BASE}/claim-approvals/verify`, body)).data;
			setVerify(v);
			if (v.ok && bundle && v.scope && v.scope.member_count !== bundle.claims_in_record) {
				setError('SIMPLE_SCOPE_MISMATCH');
				return;
			}
			if (v.ok && !blockReason) {
				const out = (await post<ClaimApprovalSaved>(`${KNOWLEDGE_BASE}/claim-approvals`, body)).data;
				onDone(
					`${out.duplicate ? '이미 저장된 요청입니다' : '저장되었습니다'} — ${label(DECISION_LABELS, out.claim_approval.decision)}, 주장 ${fmt(out.claim_approval.member_claims?.length ?? null)}개. 현황과 목록은 저장된 기록으로 다시 계산했습니다. ${label(RELEASE_STATE_LABELS, out.release_state)} · ${label(AI_USAGE_LABELS, out.ai_usage)}`,
				);
			}
		} catch (err) {
			setError(approvalErrorCode(err));
		} finally {
			setBusy(false);
		}
	};

	const choose = (m: Mode) => {
		setMode(m);
		setVerify(null);
		setError(null);
	};
	const ready = mode === 'approve' ? allTicked : mode === 'hold' ? Boolean(holdChoice) : false;
	const submitLabel = blockReason ? (mode === 'approve' ? '검증 완료 확인 (저장 안 됨)' : '보류 확인 (저장 안 됨)') : mode === 'approve' ? (limited ? '검증 완료 (제한 승인)' : '검증 완료') : '보류 확정';

	return (
		<article className="km-flow-review" aria-label="지식 검증" data-testid="km-flow-review">
			<header className="km-flow-review-head">
				<KmBadge tone={STATUS_TONE[status]}>{statusText(status, board?.hold_kind ?? null)}</KmBadge>
				<span className="km-muted">
					{label(CLAIM_TYPE_LABELS, u.claim_type)} · 같은 내용 답글 {fmt(bundle?.source_replies ?? u.member_count)}건
				</span>
			</header>

			<section className="km-flow-step" aria-label="검증할 지식">
				<h4>1. 검증할 지식</h4>
				<SourceQuote excerpt={(d.members || [])[0]?.source_excerpt} testId="km-flow-quote" />
			</section>

			<section className="km-flow-step" aria-label="적용 제품 및 조건">
				<h4>2. 적용 제품 및 조건</h4>
				<dl className="km-kv">
					<div>
						<dt>제품</dt>
						<dd data-testid="km-flow-products">{productNames(u.products)}</dd>
					</div>
					<div>
						<dt>조건</dt>
						<dd>{label(CONDITION_STATUS_LABELS, u.condition_status || 'NOT_STATED')}</dd>
					</div>
					<div>
						<dt>내용·값</dt>
						<dd>
							{aspectText(u.aspects)} · {valueText(u.values)}
						</dd>
					</div>
				</dl>
			</section>

			<section className="km-flow-step" aria-label="근거 요약">
				<h4>3. 근거 요약</h4>
				{approvable || status === 'VERIFIED' ? (
					<ul className="km-list" data-testid="km-flow-evidence">
						{evidenceSummary(s, d).map((t) => (
							<li key={t}>{t}</li>
						))}
						{!s.payload ? <li>저장된 승인 기록의 근거는 아래 '상세 근거 보기'의 이력에서 확인합니다.</li> : null}
					</ul>
				) : (
					<KmNotice tone="warn" title="서버 판정: 지금은 검증 완료할 수 없습니다" testId="km-flow-blocked">
						<ul className="km-list">
							{s.reasons.map((x) => (
								<li key={x}>
									{SIMPLE_REASON_LABELS[x] || x}
									{x === 'CHECK_FAILED' && s.check?.code ? ` — ${approvalErrorText(s.check.code)}` : ''}
									<br />
									<span className="km-muted">해결에 필요한 것: {SIMPLE_REASON_RESOLUTION[x] || '상세 검토에서 범위를 나눠 판단해야 합니다.'}</span>
								</li>
							))}
						</ul>
					</KmNotice>
				)}
				<p className="km-muted">
					서버 사전 검증은 기존 승인 규칙에 맞는지만 확인합니다. 내용이 사실이고 안전하다는 판단은 관리자가 합니다. AI 분석만으로 자동 승인하지 않습니다.
				</p>
			</section>

			<section className="km-flow-step" aria-label="기존 승인 또는 충돌 여부">
				<h4>4. 기존 승인 또는 충돌 여부</h4>
				<ul className="km-list" data-testid="km-flow-existing">
					{registered.map((p) => (
						<li key={p.question_id}>기존 책임자 결정 연결: "{p.decision_text}"</li>
					))}
					{ownerHold.length ? <li>책임자 결정이 아직 보류된 범위에 걸립니다 — 이 범위는 승인하지 않습니다.</li> : null}
					{u.conflict_status === 'CONFLICT_CANDIDATE' ? (
						<li>같은 주제에서 값이 다른 답글이 {fmt(u.conflict_peer_count ?? null)}건 있습니다.</li>
					) : (
						<li>값이 다른 답글과의 충돌은 확인되지 않았습니다.</li>
					)}
					<li>
						이전 판정:{' '}
						{d.history === null
							? '확인 불가 (승인 기록 저장소 미구성)'
							: latest
								? `${label(DECISION_LABELS, latest.decision)} (${formatKst(latest.created_at)}) — 현재 ${label(APPROVAL_STATE_LABELS, latest.derived?.state)}`
								: '없음'}
					</li>
				</ul>
				<p className="km-muted" data-testid="km-flow-scope-limit">
					주의할 범위: 위 제품·조건·값에 대해서만 판단합니다. 다른 제품·조건·값이나 특정 결과 보장까지 승인되는 것은 아닙니다.
					{limited ? ' 표현이 자동 확인되지 않아 "제한 승인"으로 기록됩니다.' : ''}
				</p>
			</section>

			<section className="km-flow-step" aria-label="제조사·시험·인증 증빙">
				<h4>5. 제조사·시험·인증 증빙</h4>
				<dl className="km-kv" data-testid="km-flow-nas">
					{NAS_EVIDENCE_ROWS.map((row) => (
						<div key={row.key}>
							<dt>{row.name}</dt>
							<dd>{row.text[NAS_EVIDENCE_PENDING[row.key]]}</dd>
						</div>
					))}
				</dl>
				<p className="km-muted">회사 문서 검색 연결은 승인 전입니다. 문서 위치를 찾더라도 원본 확인과 본문 대조 전에는 근거로 확정하지 않습니다.</p>
			</section>

			<section className="km-flow-step" aria-label="근거 평가">
				<h4>6. 근거 평가</h4>
				<p data-testid="km-flow-evidence-eval">운영 판정에 연결되지 않아 이 지식의 근거 평가 결과를 표시하지 않습니다.</p>
				<p className="km-muted">오프라인 분석 건수는 현황 화면의 '근거 분석 현황 (참고)'에서만 볼 수 있습니다.</p>
			</section>

			<section className="km-flow-step" aria-label="관리자 결정">
				<h4>7. 관리자 결정</h4>
				{status === 'VERIFIED' ? (
					<KmNotice tone="info" title="이미 검증 완료된 지식입니다" testId="km-flow-already-verified">
						같은 내용으로 새 승인 기록을 만들지 않습니다. 범위를 바꾸거나 철회하려면 '상세 근거 보기'의 상세 검토를 사용하세요.
					</KmNotice>
				) : null}
				{status === 'REVIEW_REQUIRED' ? (
					<KmNotice tone="warn" title="승인 뒤 근거가 바뀌었습니다">
						다시 판단하면 기존 기록은 그대로 두고 새 판정이 추가됩니다.
					</KmNotice>
				) : null}
				{blockReason ? (
					<KmNotice tone="muted" title="읽기 전용 · 관리자 결정 저장 비활성" testId="km-flow-save-off">
						{blockReason} 관리자 결정 저장은 별도 승인 뒤에 켜집니다. 이 화면에서는 판단 버튼을 표시하지 않습니다.
					</KmNotice>
				) : null}
				{blockReason ? null : (
				<>
				<div className="km-simple-actions" role="group" aria-label="판단 선택">
					{approvable ? (
						<button type="button" className={`km-btn km-btn-primary${mode === 'approve' ? ' is-selected' : ''}`} aria-pressed={mode === 'approve'} onClick={() => choose('approve')}>
							검증 완료
						</button>
					) : null}
					{holdable && status !== 'VERIFIED' ? (
						<button type="button" className={`km-btn${mode === 'hold' ? ' is-selected' : ''}`} aria-pressed={mode === 'hold'} onClick={() => choose('hold')}>
							보류
						</button>
					) : null}
				</div>

				{mode === 'approve' && conf ? (
					<div className="km-simple-confirm" data-testid="km-flow-confirm">
						{groups.length ? (
							<fieldset className="km-field km-checks" aria-label="직접 확인한 항목">
								<legend>직접 확인한 항목만 체크하세요. 확인할 수 없는 항목이 있으면 보류하세요.</legend>
								{groups.map((g) => (
									<label key={g.id}>
										<input type="checkbox" aria-label={`확인 ${groupLabel(g)}`} checked={Boolean(ticks[g.id])} onChange={(ev) => setTicks({ ...ticks, [g.id]: ev.target.checked })} />
										{groupLabel(g)}
									</label>
								))}
							</fieldset>
						) : (
							<p className="km-muted">추가로 확인할 항목이 없습니다.</p>
						)}
						{conf.expression_choice ? (
							<details className="km-details">
								<summary>
									표현 범위: {MODALITY_LABELS[modality] || modality} · {ASSERTION_ROLE_LABELS[role] || role} (자동 확인 안 됨 — 바꿀 때만 열기)
								</summary>
								<div className="km-inline">
									<label className="km-field">
										표현 방식
										<select aria-label="표현 방식" value={modality} onChange={(e) => setModality(e.target.value)}>
											{Object.keys(MODALITY_LABELS).map((m) => (
												<option key={m} value={m}>
													{MODALITY_LABELS[m]}
												</option>
											))}
										</select>
									</label>
									<label className="km-field">
										말하는 사람의 역할
										<select aria-label="말하는 사람의 역할" value={role} onChange={(e) => setRole(e.target.value)}>
											{ROLES.map((x) => (
												<option key={x} value={x}>
													{ASSERTION_ROLE_LABELS[x]}
												</option>
											))}
										</select>
									</label>
								</div>
							</details>
						) : null}
					</div>
				) : null}

				{mode === 'hold' ? (
					<div className="km-simple-confirm" data-testid="km-flow-hold">
						<div className="km-inline" role="radiogroup" aria-label="보류 사유">
							{SIMPLE_HOLD_CHOICES.map((c) => (
								<label key={c.id} className="km-flow-chip">
									<input type="radio" name="km-flow-hold" checked={holdChoice === c.id} onChange={() => setHoldChoice(c.id)} aria-label={c.label} />
									{c.label}
								</label>
							))}
						</div>
						<details className="km-details">
							<summary>설명 추가 (선택)</summary>
							<input className="km-flow-note" aria-label="보류 설명" value={note} onChange={(e) => setNote(e.target.value)} />
						</details>
						<p className="km-muted">기록되는 보류 사유: {label(HOLD_REASON_LABELS, SIMPLE_HOLD_CHOICES.find((c) => c.id === holdChoice)?.code)}</p>
					</div>
				) : null}

				{mode ? (
					<div className="km-inline">
						<button type="button" className="km-btn km-btn-primary" disabled={!ready || busy || !post} onClick={submit} data-testid="km-flow-submit">
							{busy ? '확인 중…' : submitLabel}
						</button>
						<span className="km-muted">
							이 판정에 들어가는 주장 {fmt(bundle?.claims_in_record ?? u.member_count)}개 (답글 {fmt(bundle?.source_replies ?? null)}건) · {u.products?.length ? `제품 ${productNames(u.products)}` : productNames(u.products)}
						</span>
					</div>
				) : null}
				{verify ? (
					verify.ok ? (
						blockReason ? (
							<KmNotice tone="info" title="검증 통과 — 저장되지 않았습니다" testId="km-flow-verified-not-saved">
								서버 규칙상 이 판정은 저장할 수 있는 요청입니다. 저장이 비활성이라 기록하지 않았고, 이 지식의 상태는 그대로입니다.
							</KmNotice>
						) : null
					) : (
						<KmNotice tone="error" title="검증 실패 — 저장할 수 없습니다" testId="km-flow-verify-error">
							<p>{approvalErrorText(verify.code)}</p>
						</KmNotice>
					)
				) : null}
				{error ? (
					<KmNotice tone="error" title="요청 실패" testId="km-flow-error">
						<p>
							{error === 'SIMPLE_SCOPE_MISMATCH'
								? `서버가 기록할 주장 수(${fmt(verify?.scope?.member_count ?? null)}개)가 화면의 수(${fmt(bundle?.claims_in_record ?? null)}개)와 달라 저장하지 않았습니다. 새로고침 후 다시 확인하세요.`
								: approvalErrorText(error)}
						</p>
					</KmNotice>
				) : null}
				</>
				)}
			</section>

			<KmDetails summary="상세 근거 보기 (같은 내용 답글·이전 기록·상세 검토)">
				{others.length ? (
					<>
						<h5>같은 내용의 다른 답글</h5>
						{others.map((m) => (
							<SourceQuote key={m.claim_ref} excerpt={m.source_excerpt} />
						))}
					</>
				) : null}
				<h5>판정 이력</h5>
				{d.history === null ? (
					<p className="km-muted">승인 기록 저장소 미구성 — 이력 확인 불가</p>
				) : d.history.length ? (
					<ul className="km-list">
						{d.history.map((h) => (
							<li key={h.approval_id}>
								{label(DECISION_LABELS, h.decision)} · {formatKst(h.created_at)} · 현재 {label(APPROVAL_STATE_LABELS, h.derived?.state)}
								{h.evidence_types?.length ? ` · 근거 ${h.evidence_types.map((t) => label(EVIDENCE_TYPE_LABELS, t)).join(', ')}` : ''}
								{h.target_kind === 'CLAIM' ? ' · 개별 주장' : ''}
							</li>
						))}
					</ul>
				) : (
					<p className="km-muted">판정 이력 없음</p>
				)}
				<h5>상세 검토</h5>
				{blockReason ? (
					<p className="km-muted">관리자 결정 저장이 비활성이라 상세 검토 판정 화면을 열지 않습니다.</p>
				) : (
					<>
						<p className="km-muted">범위를 나누거나 문장을 고치거나 사용 제외할 때만 사용합니다. 저장 규칙은 같습니다.</p>
						<button type="button" className="km-btn" aria-pressed={showDetailed} onClick={() => setShowDetailed(!showDetailed)}>
							{showDetailed ? '상세 검토 닫기' : '상세 검토 열기'}
						</button>
					</>
				)}
				{showDetailed && !blockReason ? (
					<KnowledgeClaimDecisionForm
						d={d}
						post={post}
						saved={detailedSaved}
						onSaved={(out) => {
							setDetailedSaved(out);
							if (out) onDone(`상세 검토 판정이 저장되었습니다 — ${label(DECISION_LABELS, out.claim_approval.decision)}.`);
						}}
					/>
				) : null}
			</KmDetails>
		</article>
	);
}

function WorkflowReviewLoader({ get, post, unitKey, onDone }: { get: KnowledgeGet; post?: KnowledgePost; unitKey: string; onDone: (m: string) => void }) {
	const res = useKnowledgeResource<BoardUnit>(get, `${SIMPLE_BASE}/units/${encodeURIComponent(unitKey)}`);
	return <KmResource resource={res}>{(r) => <WorkflowReview key={r.simple.unit_key} r={r} post={post} onDone={onDone} />}</KmResource>;
}

/** Knowledge management default screen: status board → list → one review → verified or hold → back to the list. */
export function KnowledgeWorkflowView({ get, post }: { get: KnowledgeGet; post?: KnowledgePost }): JSX.Element {
	const [view, setView] = useState<View>({ kind: 'card', id: 'NEEDS_REVIEW' });
	const [selected, setSelected] = useState<string | null>(null);
	const [flash, setFlash] = useState<string | null>(null);
	const [refresh, setRefresh] = useState(0);
	const board = useKnowledgeResource<BoardSummary>(get, `${SIMPLE_BASE}/board`);
	const analysis = useKnowledgeResource<AnalysisSnapshot>(get, `${SIMPLE_BASE}/analysis-snapshot`);
	const pick = (v: View) => {
		setView(v);
		setSelected(null);
		setFlash(null);
	};
	const spec = viewSpec(view);
	const saveBlock = board.data ? saveBlockReason(board.data, Boolean(post)) : null;
	return (
		<div className="km-flow" data-testid="km-flow">
			{board.data ? (
				saveBlock ? (
					<KmNotice tone="warn" title="읽기 전용 · 관리자 결정 저장 비활성" testId="km-flow-save-state">
						{saveBlock} 현황과 근거는 볼 수 있지만, 검증·보류 판단은 저장하지 않으며 판단 버튼도 표시하지 않습니다.
					</KmNotice>
				) : (
					<KmNotice tone="info" title="관리자 결정이 저장됩니다" testId="km-flow-save-state">
						검증 완료·보류는 승인 기록으로 남고, 기존 기록은 수정·삭제되지 않습니다.
					</KmNotice>
				)
			) : null}
			<KmResource resource={board}>{(b) => <WorkflowBoard summary={b} view={view} onPick={pick} />}</KmResource>
			{analysis.status === 'error' ? (
				<KmNotice tone="muted" title="근거 분석 현황 (참고) 표시 안 함" testId="km-analysis-unavailable">
					연결된 서버에서 분석 스냅샷을 불러오지 못했습니다. 운영 현황에는 영향이 없습니다.
				</KmNotice>
			) : (
				<KmResource resource={analysis}>{(s) => <AnalysisPanel s={s} />}</KmResource>
			)}
			{flash ? (
				<KmNotice tone="info" title="처리 결과" testId="km-flow-flash">
					{flash}
				</KmNotice>
			) : null}
			{selected ? (
				<section className="km-section" aria-label="지식 검증">
					<button type="button" className="km-btn" onClick={() => setSelected(null)} data-testid="km-flow-back">
						← {spec?.title || '목록'}으로
					</button>
					<WorkflowReviewLoader
						get={get}
						post={post}
						unitKey={selected}
						onDone={(m) => {
							setFlash(m);
							setSelected(null);
							setRefresh((n) => n + 1);
							board.reload();
						}}
					/>
				</section>
			) : null}
			{spec ? (
				<div hidden={Boolean(selected)}>
					<WorkflowList
						key={`${view.kind}:${view.id}`}
						get={get}
						spec={spec}
						refresh={refresh}
						onOpen={(k) => {
							setFlash(null);
							setSelected(k);
						}}
					/>
				</div>
			) : null}
		</div>
	);
}
