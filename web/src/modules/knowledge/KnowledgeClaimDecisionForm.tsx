import React, { useMemo, useState } from 'react';
import { KmBadge, KmDetails, KmNotice } from './KnowledgeCommon';
import {
	AI_USAGE_LABELS,
	APPROVAL_STATE_LABELS,
	ASPECT_LABELS,
	ASSERTION_ROLE_LABELS,
	AUTHOR_IDENTITY_LABELS,
	ApprovalMember,
	ApprovalUnitDetail,
	BLOCK_HELP,
	CHECKLIST_ITEM_LABELS,
	CLAIM_APPROVAL_ERROR_LABELS,
	CLAIM_TYPE_LABELS,
	CONDITION_STATUS_LABELS,
	ClaimApprovalRecord,
	ClaimApprovalSaved,
	ClaimApprovalVerify,
	DECISION_LABELS,
	EVIDENCE_REQUIRED_REASONS,
	EVIDENCE_TYPE_LABELS,
	EXCLUSION_REASON_LABELS,
	EXPERT_REVIEW_LABELS,
	HOLD_REASON_LABELS,
	KNOWLEDGE_BASE,
	KnowledgePost,
	MODALITY_LABELS,
	OPERATIONAL_ENVIRONMENT,
	PRODUCT_SCOPE_LABELS,
	RELEASE_STATE_LABELS,
	REVIEWER_ROLE_LABELS,
	REVIEW_CODE_LABELS,
	SCOPE_QUALIFIER_LABELS,
	SOURCE_EXCERPT_LABELS,
	SourceExcerpt,
	WRITE_TARGET_REASON_LABELS,
	WriteTarget,
	evidenceBlock,
	formatKst,
	label,
	productNames,
	sourceNumber,
	writeTargetAllowed,
} from './knowledgeApi';

const APPROVING = ['APPROVED', 'APPROVED_WITH_LIMIT'];
const UNRESOLVED_CONDITIONS = ['CONTEXT_AMBIGUOUS', 'INCONSISTENT'];
const ROLES = ['COMPANY_GUIDANCE', 'CUSTOMER_EXPERIENCE_ECHO', 'CONDITIONAL_EXPECTATION'];
const EXPERT_ITEMS = Object.keys(EXPERT_REVIEW_LABELS);
const DEFAULT_CHECKLIST = ['source_context', 'conflict_safety'];
const COLOR_CONDITION = 'RESULT_COLOR_CONDITION';
type Choice = 'APPROVE' | 'HOLD' | 'EXCLUDE';

const newRequestId = () => `ui_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 12)}`;
const aspectText = (list: string[] | undefined) => (list && list.length ? list.map((a) => label(ASPECT_LABELS, a)).join(', ') : '없음');
const qualifierText = (list: string[] | undefined) => (list && list.length ? list.map((q) => label(SCOPE_QUALIFIER_LABELS, q)).join(', ') : '');

export function approvalErrorCode(err: any): string {
	const detail = err?.response?.data?.detail;
	if (detail && typeof detail === 'object' && detail.code) return String(detail.code);
	if (typeof detail === 'string') return detail;
	return err?.response?.status ? `HTTP_${err.response.status}` : 'NETWORK';
}

export const approvalErrorText = (code: string | undefined) => (code ? CLAIM_APPROVAL_ERROR_LABELS[code] || `저장할 수 없습니다 (${code}).` : '');

export function saveBlockReason(d: Pick<ApprovalUnitDetail, 'store_configured' | 'write_enabled' | 'write_target'>, canPost: boolean): string | null {
	if (!d.store_configured) return '승인 저장소 미구성 (마이그레이션 전) — 저장할 수 없습니다.';
	if (!d.write_enabled) return '승인 쓰기 스위치 꺼짐 — 저장할 수 없습니다.';
	const t = d.write_target;
	if (!writeTargetAllowed(t)) {
		if (t?.environment === OPERATIONAL_ENVIRONMENT)
			return `운영 지식 DB 저장 보안 조건 미충족 (${label(WRITE_TARGET_REASON_LABELS, t.reason || '')}) — 저장할 수 없습니다.`;
		return '격리 테스트 환경이 아닙니다 — 운영 저장은 차단되어 있습니다.';
	}
	if (!canPost) return '이 화면에는 저장 기능이 연결되어 있지 않습니다.';
	return null;
}

export function WriteTargetBadge({ t }: { t: WriteTarget | undefined }) {
	if (t?.mode === OPERATIONAL_ENVIRONMENT && writeTargetAllowed(t))
		return <KmBadge tone="warn">운영 지식 DB (NAS) — 저장 시 운영 기록으로 남습니다</KmBadge>;
	if (t?.isolated) return <KmBadge tone="warn">격리 테스트 환경 ({t.backend}) — 운영 DB 아님</KmBadge>;
	if (t?.environment === OPERATIONAL_ENVIRONMENT)
		return <KmBadge tone="off">운영 저장 차단 — {label(WRITE_TARGET_REASON_LABELS, t.reason || '')}</KmBadge>;
	return <KmBadge tone="off">운영 저장 차단 — 격리 테스트 환경 아님</KmBadge>;
}

export const excerptLabel = (m: ApprovalMember, i: number) => {
	const t = m.source_excerpt?.status === 'OK' ? (m.source_excerpt.text || '').trim() : '';
	return `주장 ${i + 1} (${sourceNumber(m.knowledge_id)})${t ? ` · ${t.length > 36 ? `${t.slice(0, 36)}…` : t}` : ''}`;
};

export function SourceQuote({ excerpt, testId }: { excerpt?: SourceExcerpt | null; testId?: string }) {
	if (!excerpt || excerpt.status !== 'OK') {
		return (
			<p className="km-muted" data-testid={testId}>
				{label(SOURCE_EXCERPT_LABELS, excerpt?.status || 'NOT_LOADED')}
			</p>
		);
	}
	return (
		<blockquote className="km-quote" data-testid={testId}>
			{excerpt.before ? <span className="km-muted">…{excerpt.before}</span> : null}
			<mark className="km-mark">{excerpt.text}</mark>
			{excerpt.after ? <span className="km-muted">{excerpt.after}…</span> : null}
		</blockquote>
	);
}

function HistoryItem({ r, members, currentRef }: { r: ClaimApprovalRecord; members: ApprovalMember[]; currentRef: string | null }) {
	const expr = r.approved_expression;
	const claim = r.target_kind === 'CLAIM' ? members.find((m) => m.claim_ref === r.target_claim_ref) : undefined;
	const target =
		r.target_kind === 'CLAIM'
			? `개별 주장 (${claim ? sourceNumber(claim.knowledge_id) : '목록 밖 주장'})${currentRef && r.target_claim_ref === currentRef ? ' · 지금 보는 주장' : ''}`
			: '같은 내용 전체';
	const reason = r.hold_reason
		? `보류 사유: ${label(HOLD_REASON_LABELS, r.hold_reason)}`
		: r.exclusion_reason
			? `제외 사유: ${label(EXCLUSION_REASON_LABELS, r.exclusion_reason)}`
			: '';
	return (
		<li>
			<strong>{label(DECISION_LABELS, r.decision)}</strong> · {formatKst(r.created_at)} · 결정자 {label(REVIEWER_ROLE_LABELS, r.reviewer_role)} ·{' '}
			{target} · 현재 {label(APPROVAL_STATE_LABELS, r.derived?.state)}
			<br />
			승인 범위 {aspectText(r.approved_aspects)} · 보류 {aspectText(r.held_aspects)} · 사용 제외 {aspectText(r.excluded_aspects)}
			{r.evidence_types?.length ? ` · 확인한 근거 ${r.evidence_types.map((t) => label(EVIDENCE_TYPE_LABELS, t)).join(', ')}` : ''}
			{r.risk_review ? ` · 확인 항목 ${Object.values(r.risk_review).reduce((n, v) => n + v.length, 0)}개 체크` : ''}
			{expr ? (
				<>
					<br />
					표현: {expr.source === 'ORIGINAL' ? '원문 그대로' : `수정 — "${expr.revised_statement}" (사유: ${expr.revision_reason})`}
					{expr.condition_limit ? ` · 조건 제한: ${expr.condition_limit}` : ''}
					{expr.excluded_qualifiers?.length ? ` · 승인에서 뺀 조건: ${qualifierText(expr.excluded_qualifiers)}` : ''}
				</>
			) : null}
			{reason || r.note ? (
				<>
					<br />
					{reason}
					{reason && r.note ? ' · ' : ''}
					{r.note ? `메모: ${r.note}` : ''}
				</>
			) : null}
		</li>
	);
}

export function KnowledgeClaimDecisionForm({
	d,
	post,
	saved,
	onSaved,
	initialTarget,
}: {
	d: ApprovalUnitDetail;
	post?: KnowledgePost;
	saved: ClaimApprovalSaved | null;
	onSaved: (res: ClaimApprovalSaved | null) => void;
	initialTarget?: string;
}): JSX.Element {
	const u = d.unit;
	const members = d.members || [];
	const [target, setTarget] = useState<string>(initialTarget || '');
	const member = members.find((m) => m.claim_ref === target) || null;
	const risk = (member && d.member_risk?.[member.claim_ref]) || d.risk;
	const detectedRole = (member ? member.assertion_role : u.detected_assertion_role) || 'UNSPECIFIED';
	const conditionStatus = (member ? member.condition?.status : u.condition_status) || 'NOT_STATED';
	const conditionUnresolved = UNRESOLVED_CONDITIONS.includes(conditionStatus);
	const qualifiers = (member ? member.scope_qualifiers : u.scope_qualifiers) || [];
	const lockedAspects = useMemo(() => {
		const out = new Map<string, string>();
		for (const c of risk.categories) {
			if (c.level === 'AUTO_BLOCK' || c.level === 'HOLD_ONLY') c.aspects.forEach((a) => out.set(a, c.code));
		}
		return out;
	}, [risk]);
	const evidenceRequired = useMemo(() => {
		const out = new Map<string, string>();
		for (const c of risk.categories) {
			if (c.level === 'OWNER_OR_OFFICIAL_REQUIRED') c.aspects.forEach((a) => out.set(a, c.code));
		}
		return out;
	}, [risk]);
	const reviewCodes = risk.categories.filter((c) => c.level === 'ADMIN_REVIEW').map((c) => c.code);
	const traceBlocked = !member && !u.group_trace_complete;
	const allLocked = conditionUnresolved || traceBlocked || u.aspects.every((a) => lockedAspects.has(a));
	const expressionUnspecified = u.detected_modality === 'UNSPECIFIED' || detectedRole === 'UNSPECIFIED';
	const currentScope = (d.state?.scopes || []).find(
		(s) => s.target_kind === (member ? 'CLAIM' : 'APPROVAL_UNIT') && (s.target_claim_ref || '') === (member?.claim_ref || ''),
	);

	const officialDefault = d.evidence_candidates
		.filter((e) => !evidenceBlock(e) && e.aspects.some((a) => u.aspects.includes(a)) && (e.unit_values_stated?.length ?? 1) > 0)
		.map((e) => `${e.source_id}|${e.entry_key}`);
	const ownerDefault = d.policy.filter((p) => p.status === 'REGISTERED' && p.decision_id).map((p) => p.question_id);

	const [decision, setDecision] = useState<string>(allLocked ? 'HOLD' : '');
	const [choices, setChoices] = useState<Record<string, Choice>>({});
	const [holdReason, setHoldReason] = useState<string>(conditionUnresolved ? 'CONDITION_UNRESOLVED' : 'RISK_REVIEW_PENDING');
	const [exclusionReason, setExclusionReason] = useState<string>('');
	const [revise, setRevise] = useState(false);
	const [statement, setStatement] = useState('');
	const [revisionReason, setRevisionReason] = useState('');
	const [limitOn, setLimitOn] = useState(false);
	const [limitText, setLimitText] = useState('');
	const [modality, setModality] = useState(u.detected_modality !== 'UNSPECIFIED' ? u.detected_modality : 'OPTION');
	const [role, setRole] = useState(detectedRole !== 'UNSPECIFIED' ? detectedRole : 'COMPANY_GUIDANCE');
	const [official, setOfficial] = useState<string[]>(officialDefault);
	const [owner, setOwner] = useState<string[]>(ownerDefault);
	const [expert, setExpert] = useState(false);
	const [expertChecks, setExpertChecks] = useState<Record<string, boolean>>({});
	const [checks, setChecks] = useState<Record<string, Record<string, boolean>>>({});
	const [note, setNote] = useState('');
	const [requestId, setRequestId] = useState(newRequestId);
	const [verify, setVerify] = useState<ClaimApprovalVerify | null>(null);
	const [busy, setBusy] = useState(false);
	const [confirmOpen, setConfirmOpen] = useState(false);
	const [saveError, setSaveError] = useState<string | null>(null);

	const approving = APPROVING.includes(decision);
	const choiceOf = (a: string): Choice => (lockedAspects.has(a) ? (choices[a] === 'EXCLUDE' ? 'EXCLUDE' : 'HOLD') : choices[a] || 'APPROVE');
	const approved = approving ? u.aspects.filter((a) => choiceOf(a) === 'APPROVE') : [];
	const held = approving ? u.aspects.filter((a) => choiceOf(a) === 'HOLD') : decision === 'EXCLUDED' ? [] : u.aspects;
	const excluded = approving ? u.aspects.filter((a) => choiceOf(a) === 'EXCLUDE') : decision === 'EXCLUDED' ? u.aspects : [];
	const colorExcluded = approving && qualifiers.includes(COLOR_CONDITION) && !approved.includes('RESULT_COLOR');
	const mustLimit = expressionUnspecified || detectedRole === 'CUSTOMER_EXPERIENCE_ECHO' || colorExcluded;
	const limited = held.length > 0 || excluded.length > 0 || (limitOn && limitText.trim().length > 0) || mustLimit;
	const effectiveDecision = approving ? (limited ? 'APPROVED_WITH_LIMIT' : 'APPROVED') : decision;
	const partialScope = approving && (held.length > 0 || excluded.length > 0);
	const mustRevise = colorExcluded || partialScope;
	const revising = approving && (revise || mustRevise);
	const checklistOf = (c: string) => d.review_checklists?.[c] || DEFAULT_CHECKLIST;
	const blockReason = saveBlockReason(d, Boolean(post));
	const unapprovedQualifiers = approving ? qualifiers.filter((q) => q !== COLOR_CONDITION || colorExcluded) : qualifiers;

	const supersedes = () => {
		const kind = member ? 'CLAIM' : 'APPROVAL_UNIT';
		const products = [...u.products].sort().join(',');
		const scope = (d.state?.scopes || []).find(
			(s) => s.target_kind === kind && (s.target_claim_ref || '') === (member?.claim_ref || '') && [...s.products].sort().join(',') === products,
		);
		return scope ? scope.approval_id : 'ROOT';
	};

	const evidenceList = () => {
		const inApproved = (list: string[]) => list.filter((a) => approved.includes(a));
		const evidence: Record<string, unknown>[] = [];
		for (const key of official) {
			const c = d.evidence_candidates.find((e) => `${e.source_id}|${e.entry_key}` === key);
			if (c && inApproved(c.aspects).length) evidence.push({ type: 'OFFICIAL_K2', source_id: c.source_id, entry_key: c.entry_key, aspects: inApproved(c.aspects) });
		}
		for (const qid of owner) {
			const p = d.policy.find((x) => x.question_id === qid);
			if (p && inApproved(p.question_aspects || []).length)
				evidence.push({ type: 'OWNER_K1', question_id: qid, decision_id: p.decision_id, aspects: inApproved(p.question_aspects || []) });
		}
		if (expert) evidence.push({ type: 'EXPERT_PRACTICE', aspects: approved });
		return evidence;
	};

	const payload = () => {
		const body: Record<string, unknown> = {
			request_id: requestId,
			approval_unit_key: u.unit_key,
			target_kind: member ? 'CLAIM' : 'APPROVAL_UNIT',
			claim_ref: member ? member.claim_ref : null,
			decision: effectiveDecision,
			note: note.trim(),
			approved_aspects: approved,
			held_aspects: held,
			excluded_aspects: excluded,
			products: u.products,
			condition_key: u.condition_key,
			supersedes_record_id: supersedes(),
			seen: { unit_sha256: u.unit_sha256, k2_records_digest_sha256: d.k2_records_digest_sha256 },
		};
		if (decision === 'HOLD') body.hold_reason = holdReason;
		if (decision === 'EXCLUDED') body.exclusion_reason = exclusionReason;
		if (approving) {
			Object.assign(body, {
				expression_source: revising ? 'REVISED' : 'ORIGINAL',
				expression_scope: { modality, assertion_role: role },
				evidence: evidenceList(),
				risk_review: Object.fromEntries(reviewCodes.map((c) => [c, Object.fromEntries(checklistOf(c).map((i) => [i, Boolean(checks[c]?.[i])]))])),
			});
			if (revising) Object.assign(body, { approved_statement: statement.trim(), revision_reason: revisionReason.trim() });
			if (effectiveDecision === 'APPROVED_WITH_LIMIT' && limitOn) body.condition_limit = { text: limitText.trim() };
			if (expert) body.expert_review = Object.fromEntries(EXPERT_ITEMS.map((k) => [k, Boolean(expertChecks[k])]));
		}
		return body;
	};

	const resetResult = () => {
		setVerify(null);
		setSaveError(null);
		if (saved) onSaved(null);
	};

	const runVerify = async () => {
		if (!post) return;
		setBusy(true);
		resetResult();
		try {
			const res = await post<ClaimApprovalVerify>(`${KNOWLEDGE_BASE}/claim-approvals/verify`, payload());
			setVerify(res.data);
		} catch (err) {
			setVerify({ ok: false, code: approvalErrorCode(err) });
		} finally {
			setBusy(false);
		}
	};

	const runSave = async () => {
		if (!post) return;
		setBusy(true);
		setSaveError(null);
		try {
			const res = await post<ClaimApprovalSaved>(`${KNOWLEDGE_BASE}/claim-approvals`, payload());
			setConfirmOpen(false);
			setVerify(null);
			setRequestId(newRequestId());
			onSaved(res.data);
		} catch (err) {
			setSaveError(approvalErrorCode(err));
			setConfirmOpen(false);
		} finally {
			setBusy(false);
		}
	};

	const edit = <T,>(setter: (v: T) => void) => (v: T) => {
		setter(v);
		resetResult();
	};

	const quoteMembers = member ? [member] : members.slice(0, 3);
	const decisionOptions = ['APPROVED', 'HOLD', 'EXCLUDED', ...(currentScope && currentScope.decision !== 'REVOKED' ? ['REVOKED'] : [])];
	const evidenceNames = () =>
		evidenceList()
			.map((e: any) =>
				e.type === 'OFFICIAL_K2'
					? `공식 가이드 (${d.evidence_candidates.find((c) => c.entry_key === e.entry_key)?.statement || e.entry_key})`
					: e.type === 'OWNER_K1'
						? `소유자 결정 ${e.question_id}`
						: '실무 근거(관리자 확인)',
			)
			.join(', ') || '없음';

	return (
		<div className="km-decision" data-testid="km-decision-form">
			<p>
				<WriteTargetBadge t={d.write_target} />{' '}
				<KmBadge tone={d.write_enabled ? 'warn' : 'off'}>쓰기 스위치 {d.write_enabled ? '켜짐' : '꺼짐'}</KmBadge>
			</p>
			{blockReason ? (
				<KmNotice tone="muted" title="저장 불가" testId="km-save-blocked">
					{blockReason}
				</KmNotice>
			) : null}

			<div className="km-step">
				<h4>1. 검토할 주장</h4>
				<label className="km-field">
					판정 대상
					<select
						aria-label="판정 대상"
						value={target}
						onChange={(e) => {
							const next = members.find((m) => m.claim_ref === e.target.value);
							const r = (next ? next.assertion_role : u.detected_assertion_role) || 'UNSPECIFIED';
							setTarget(e.target.value);
							setRole(r !== 'UNSPECIFIED' ? r : 'COMPANY_GUIDANCE');
							setDecision('');
							setChoices({});
							setRevise(false);
							resetResult();
						}}
					>
						<option value="">같은 내용 전체 ({members.length}개 주장 일괄)</option>
						{members.map((m, i) => (
							<option key={m.claim_ref} value={m.claim_ref} disabled={!m.trace_complete}>
								{excerptLabel(m, i)}
								{m.trace_complete ? '' : ' (추적 불완전)'}
							</option>
						))}
					</select>
				</label>
				{traceBlocked || (!member && u.admin_relation_flags?.length) ? (
					<KmNotice tone="warn" title="일괄 승인 불가 — 개별 주장을 선택하세요" testId="km-bulk-blocked">
						{traceBlocked ? '원본 묶음 추적이 불완전합니다.' : '관리자 분해 주장과 원본 주장의 대응이 1:1이 아닙니다.'}
					</KmNotice>
				) : null}
			</div>

			<div className="km-step" data-testid="km-source-step">
				<h4>2. 상담 원문 확인</h4>
				{quoteMembers.map((m) => (
					<div key={m.claim_ref}>
						<SourceQuote excerpt={m.source_excerpt} testId="km-source-quote" />
						{m.scope_qualifiers?.length ? <p className="km-muted">원문 속 추가 조건: {qualifierText(m.scope_qualifiers)}</p> : null}
					</div>
				))}
				{!member && members.length > quoteMembers.length ? (
					<p className="km-muted">같은 내용의 다른 답글 {members.length - quoteMembers.length}개는 위 목록에서 선택해 볼 수 있습니다.</p>
				) : null}
			</div>

			<div className="km-step">
				<h4>3. 추출된 주장 · 제품 · 조건</h4>
				<table className="km-table km-table-kv" aria-label="판정 대상 확인">
					<tbody>
						<tr>
							<th scope="row">주장 유형</th>
							<td>
								{label(CLAIM_TYPE_LABELS, u.claim_type)} · 다루는 내용 {aspectText(u.aspects)}
							</td>
						</tr>
						<tr>
							<th scope="row">대상 제품</th>
							<td data-testid="km-products">
								{productNames(u.products)} · {label(PRODUCT_SCOPE_LABELS, u.product_scope?.status)}
							</td>
						</tr>
						<tr>
							<th scope="row">조건</th>
							<td data-testid="km-condition-status">
								<KmBadge tone={conditionUnresolved ? 'warn' : 'neutral'}>{label(CONDITION_STATUS_LABELS, conditionStatus)}</KmBadge>
								{(u.condition_restorations || []).map((r) => (
									<span key={r.condition_ref} className="km-muted">
										{' '}
										복원 출처 {r.source === 'ADMIN_DECOMPOSITION' ? '관리자 분해' : '앞 문장'}
									</span>
								))}
								{qualifiers.length ? <span className="km-muted"> · 원문 속 추가 조건: {qualifierText(qualifiers)}</span> : null}
							</td>
						</tr>
						<tr>
							<th scope="row">말하는 사람의 역할</th>
							<td data-testid="km-assertion-role">
								{label(ASSERTION_ROLE_LABELS, detectedRole)}
								<span className="km-muted">
									{' '}
									· 작성자 {(member ? [member.author_identity || 'UNKNOWN'] : u.author_identities || []).map((a) => label(AUTHOR_IDENTITY_LABELS, a)).join(', ') || '-'}
								</span>
							</td>
						</tr>
						<tr>
							<th scope="row">현재 판정</th>
							<td data-testid="km-unit-state">
								{d.state ? label(APPROVAL_STATE_LABELS, currentScope ? currentScope.state : 'UNDECIDED') : '승인 저장소 미구성'}
								{d.state && d.state.scopes.length > (currentScope ? 1 : 0) ? (
									<span className="km-muted"> · 같은 내용의 다른 판정 {d.state.scopes.length - (currentScope ? 1 : 0)}건 (8. 판정 이력 참고)</span>
								) : null}
							</td>
						</tr>
					</tbody>
				</table>
			</div>

			<div className="km-step" data-testid="km-evidence-step">
				<h4>4. 근거 확인</h4>
				<fieldset className="km-field km-checks" aria-label="승인 근거">
					{d.evidence_candidates.map((e) => {
						const key = `${e.source_id}|${e.entry_key}`;
						const blocked = evidenceBlock(e);
						return (
							<label key={key}>
								<input
									type="checkbox"
									checked={official.includes(key)}
									disabled={Boolean(blocked)}
									onChange={(ev) => edit(setOfficial)(ev.target.checked ? [...official, key] : official.filter((k) => k !== key))}
								/>
								공식 근거 {e.statement || e.entry_key} ({aspectText(e.aspects)})
								{blocked ? <KmBadge tone="warn">{blocked}</KmBadge> : null}
							</label>
						);
					})}
					{d.policy.map((p) => (
						<label key={p.question_id}>
							<input
								type="checkbox"
								checked={owner.includes(p.question_id)}
								disabled={p.status !== 'REGISTERED' || !p.decision_id}
								onChange={(ev) => edit(setOwner)(ev.target.checked ? [...owner, p.question_id] : owner.filter((q) => q !== p.question_id))}
							/>
							소유자 결정 {p.question_id}
							{p.decision_text ? <span className="km-muted"> — "{p.decision_text}"</span> : null}
							{p.status !== 'REGISTERED' ? <KmBadge tone="warn">{p.status === 'REGISTRATION_HOLD' ? '결정 보류 중 — 근거로 사용 불가' : p.status}</KmBadge> : null}
						</label>
					))}
					<label>
						<input type="checkbox" checked={expert} onChange={(ev) => edit(setExpert)(ev.target.checked)} />
						실무 근거 (관리자가 상담 경험으로 확인)
					</label>
					{!d.evidence_candidates.length && !d.policy.length ? (
						<p className="km-muted">공식 가이드·소유자 결정 후보 없음 — 가이드에 없다는 것만으로 위험하다는 뜻은 아닙니다.</p>
					) : null}
				</fieldset>
				{expert ? (
					<fieldset className="km-field km-checks" aria-label="실무 근거 확인">
						{EXPERT_ITEMS.map((k) => (
							<label key={k}>
								<input
									type="checkbox"
									aria-label={`실무 근거 ${EXPERT_REVIEW_LABELS[k]}`}
									checked={Boolean(expertChecks[k])}
									onChange={(ev) => edit(setExpertChecks)({ ...expertChecks, [k]: ev.target.checked })}
								/>
								{EXPERT_REVIEW_LABELS[k]}
							</label>
						))}
					</fieldset>
				) : null}
			</div>

			<div className="km-step" data-testid="km-scope-step">
				<h4>5. 승인할 수 있는 범위 · 승인하지 않는 범위</h4>
				<table className="km-table" aria-label="측면별 판정">
					<tbody>
						{u.aspects.map((a) => {
							const code = lockedAspects.get(a);
							const help = code ? BLOCK_HELP[code] : null;
							return (
								<tr key={a}>
									<th scope="row">{label(ASPECT_LABELS, a)}</th>
									<td>
										{approving ? (
											<select
												aria-label={`측면 ${label(ASPECT_LABELS, a)}`}
												value={choiceOf(a)}
												onChange={(e) => edit(setChoices)({ ...choices, [a]: e.target.value as Choice })}
											>
												<option value="APPROVE" disabled={Boolean(code)}>
													승인
												</option>
												<option value="HOLD">보류</option>
												<option value="EXCLUDE">사용 제외</option>
											</select>
										) : code ? (
											<KmBadge tone="warn">승인 불가</KmBadge>
										) : evidenceRequired.has(a) ? (
											<KmBadge tone="warn">근거 필요</KmBadge>
										) : (
											<KmBadge>승인 가능</KmBadge>
										)}
										{code ? (
											<span className="km-muted" data-testid={`km-block-${a}`}>
												{' '}
												{help ? `${help.reason} 해결 방법: ${help.resolve}` : `승인 불가 (${code})`}
											</span>
										) : evidenceRequired.has(a) ? (
											<span className="km-muted" data-testid={`km-evidence-required-${a}`}>
												{' '}
												{EVIDENCE_REQUIRED_REASONS[evidenceRequired.get(a) as string] || '고위험 내용입니다.'} 실무 근거만으로는 승인할 수 없고, 4단계에서 공식 가이드나
												소유자 결정을 근거로 선택해야 합니다. 근거가 없으면 보류하거나 사용 제외하세요.
											</span>
										) : null}
									</td>
								</tr>
							);
						})}
						{qualifiers.map((q) => (
							<tr key={q}>
								<th scope="row">{label(SCOPE_QUALIFIER_LABELS, q)}</th>
								<td>
									{q === COLOR_CONDITION ? (
										<span className="km-muted">결과 색상이 결정되지 않아 승인 범위에서 빠집니다. 원문 그대로 승인할 수 없고, 이 조건을 뺀 문장으로 수정해야 합니다.</span>
									) : (
										<span className="km-muted">소유자 결정에 없는 표현이면 승인할 수 없습니다(검증에서 확인).</span>
									)}
								</td>
							</tr>
						))}
					</tbody>
				</table>
				<p className="km-muted" data-testid="km-scope-preview">
					{decision ? (
						<>
							승인 {aspectText(approved)} · 보류 {aspectText(held)} · 사용 제외 {aspectText(excluded)}
							{unapprovedQualifiers.length && approving ? ` · 승인에서 빠지는 조건 ${qualifierText(unapprovedQualifiers)}` : ''}
						</>
					) : (
						'아래에서 판정을 고르면 이번에 기록할 승인·보류·제외 범위가 여기에 표시됩니다.'
					)}
				</p>
			</div>

			<div className="km-step">
				<h4>6. 판정</h4>
				{allLocked ? (
					<KmNotice tone="warn" title={conditionUnresolved ? '조건 미확정 — 승인 불가' : '고위험·미확정 범위 — 승인 불가'} testId="km-approve-locked">
						보류 또는 사용 제외만 선택할 수 있습니다.
						{conditionUnresolved ? ' 해결 방법: 조건이 확인된 개별 주장만 따로 승인합니다.' : ''}
					</KmNotice>
				) : null}
				<fieldset className="km-field km-radios" aria-label="판정">
					{decisionOptions.map((x) => (
						<label key={x}>
							<input
								type="radio"
								name={`decision-${u.unit_key}`}
								value={x}
								checked={x === 'APPROVED' ? approving : decision === x}
								disabled={x === 'APPROVED' && allLocked}
								onChange={() => edit(setDecision)(x)}
							/>
							{x === 'APPROVED' ? '승인' : label(DECISION_LABELS, x)}
						</label>
					))}
				</fieldset>
				{approving ? (
					<>
						<p data-testid="km-effective-decision">
							<KmBadge tone={effectiveDecision === 'APPROVED' ? 'ok' : 'warn'}>{label(DECISION_LABELS, effectiveDecision)}</KmBadge>
							<span className="km-muted">
								{effectiveDecision === 'APPROVED_WITH_LIMIT'
									? ' 승인하지 않는 범위가 있어 제한 승인으로 저장됩니다.'
									: ' 모든 내용이 승인 범위에 들어갑니다.'}
							</span>
						</p>
						<fieldset className="km-field km-radios" aria-label="승인 표현">
							<label>
								<input type="radio" name={`expr-${u.unit_key}`} checked={!revising} disabled={mustRevise} onChange={() => edit(setRevise)(false)} />
								원문 그대로 승인
							</label>
							<label>
								<input type="radio" name={`expr-${u.unit_key}`} checked={revising} onChange={() => edit(setRevise)(true)} />
								표현 수정
							</label>
						</fieldset>
						{mustRevise ? (
							<KmNotice
								tone="warn"
								title={colorExcluded ? '원문에 결과 색상 조건이 있어 표현 수정이 필요합니다' : '일부만 승인하므로 표현 수정이 필요합니다'}
								testId="km-revise-required"
							>
								{colorExcluded
									? '색상 조건을 뺀 문장으로 고쳐 주세요.'
									: `원문에는 승인하지 않는 내용(${aspectText([...held, ...excluded])})도 들어 있습니다. 승인하는 내용만 남긴 문장으로 고쳐 주세요.`}{' '}
								색상·새 값·범위 표현("이상", "더 좋다")은 넣을 수 없습니다.
							</KmNotice>
						) : null}
						{revising ? (
							<>
								<label className="km-field">
									승인 문장
									<textarea aria-label="승인 문장" value={statement} onChange={(e) => edit(setStatement)(e.target.value)} />
								</label>
								<label className="km-field">
									수정 이유
									<input aria-label="수정 이유" value={revisionReason} onChange={(e) => edit(setRevisionReason)(e.target.value)} />
								</label>
							</>
						) : null}
						<label className="km-inline">
							<input type="checkbox" aria-label="조건 제한 추가" checked={limitOn} onChange={(e) => edit(setLimitOn)(e.target.checked)} />
							조건 제한 추가 (예: "레드 헤나 사용 후 브라운 헤나를 쓸 때만")
						</label>
						{limitOn ? (
							<label className="km-field">
								조건 제한 내용
								<input aria-label="조건 제한 내용" value={limitText} onChange={(e) => edit(setLimitText)(e.target.value)} />
							</label>
						) : null}
						{expressionUnspecified ? (
							<div className="km-inline">
								<label className="km-field">
									표현 방식
									<select aria-label="표현" value={modality} onChange={(e) => edit(setModality)(e.target.value)}>
										{Object.keys(MODALITY_LABELS).map((m) => (
											<option key={m} value={m}>
												{MODALITY_LABELS[m]}
											</option>
										))}
									</select>
								</label>
								<label className="km-field">
									말하는 사람의 역할
									<select aria-label="진술 역할" value={role} onChange={(e) => edit(setRole)(e.target.value)}>
										{ROLES.map((r) => (
											<option key={r} value={r}>
												{ASSERTION_ROLE_LABELS[r]}
											</option>
										))}
									</select>
								</label>
							</div>
						) : null}
						{reviewCodes.map((c) => (
							<fieldset key={c} className="km-field km-checks" aria-label={`확인 항목 ${c}`} data-testid={`km-checklist-${c}`}>
								<legend>{label(REVIEW_CODE_LABELS, c)} — 확인 항목</legend>
								{checklistOf(c).map((i) => (
									<label key={i}>
										<input
											type="checkbox"
											aria-label={`${label(REVIEW_CODE_LABELS, c)} ${label(CHECKLIST_ITEM_LABELS, i)}`}
											checked={Boolean(checks[c]?.[i])}
											onChange={(ev) => edit(setChecks)({ ...checks, [c]: { ...(checks[c] || {}), [i]: ev.target.checked } })}
										/>
										{label(CHECKLIST_ITEM_LABELS, i)}
									</label>
								))}
								<p className="km-muted">하나라도 확인할 수 없으면 승인 대신 보류하세요.</p>
							</fieldset>
						))}
					</>
				) : null}
				{decision === 'HOLD' ? (
					<label className="km-field">
						보류 사유
						<select aria-label="보류 사유" value={holdReason} onChange={(e) => edit(setHoldReason)(e.target.value)}>
							{Object.keys(HOLD_REASON_LABELS).map((r) => (
								<option key={r} value={r}>
									{HOLD_REASON_LABELS[r]}
								</option>
							))}
						</select>
					</label>
				) : null}
				{decision === 'EXCLUDED' ? (
					<label className="km-field">
						제외 사유
						<select aria-label="제외 사유" value={exclusionReason} onChange={(e) => edit(setExclusionReason)(e.target.value)}>
							<option value="">선택하세요</option>
							{Object.keys(EXCLUSION_REASON_LABELS).map((r) => (
								<option key={r} value={r}>
									{EXCLUSION_REASON_LABELS[r]}
								</option>
							))}
						</select>
					</label>
				) : null}
				{decision ? (
					<label className="km-field">
						{decision === 'REVOKED' ? '철회 사유 (필수)' : '메모 (선택)'}
						<textarea aria-label="검토 메모" value={note} onChange={(e) => edit(setNote)(e.target.value)} />
					</label>
				) : null}
			</div>

			<div className="km-step">
				<h4>7. 저장 전 확인</h4>
				<button type="button" className="km-btn" disabled={!post || busy || !decision} onClick={runVerify}>
					검증
				</button>
				{verify ? (
					verify.ok ? (
						<KmNotice tone="info" title="검증 통과 (아직 저장되지 않음)" testId="km-verify-ok">
							<p>
								대상 {verify.scope?.target_kind === 'CLAIM' ? '개별 주장' : '같은 내용 전체'} · 주장 {verify.scope?.member_count}개 · 제품 {productNames(verify.scope?.products)}
							</p>
							<p>
								승인 {aspectText(verify.scope?.approved_aspects)} · 보류 {aspectText(verify.scope?.held_aspects)} · 사용 제외 {aspectText(verify.scope?.excluded_aspects)}
							</p>
						</KmNotice>
					) : (
						<KmNotice tone="error" title="검증 실패 — 저장할 수 없습니다" testId="km-verify-error">
							<p>{approvalErrorText(verify.code)}</p>
							<p className="km-muted">코드 {verify.code}</p>
						</KmNotice>
					)
				) : null}
				<button type="button" className="km-btn" disabled={!verify?.ok || Boolean(blockReason) || busy} onClick={() => setConfirmOpen(true)}>
					저장
				</button>
				{confirmOpen && verify?.ok ? (
					<div role="dialog" aria-modal="true" aria-label="저장 확인" className="km-dialog" data-testid="km-confirm-dialog">
						<h4>아래 내용으로 판정을 기록합니다</h4>
						<p>
							판정 <strong>{label(DECISION_LABELS, effectiveDecision)}</strong> · 대상 {member ? `개별 주장 (${excerptLabel(member, members.indexOf(member))})` : `같은 내용 전체 ${members.length}개`}
						</p>
						<p>승인 범위: {aspectText(verify.scope?.approved_aspects)}</p>
						<p>
							승인하지 않는 범위: 보류 {aspectText(verify.scope?.held_aspects)} · 사용 제외 {aspectText(verify.scope?.excluded_aspects)}
							{verify.scope?.approved_expression?.excluded_qualifiers?.length ? ` · 조건 ${qualifierText(verify.scope.approved_expression.excluded_qualifiers)}` : ''}
						</p>
						{approving ? (
							<>
								<p>
									표현: {revising ? `수정 — "${statement.trim()}"` : '원문 그대로'}
									{limitOn && limitText.trim() ? ` · 조건 제한: ${limitText.trim()}` : ''}
								</p>
								<p>확인한 근거: {evidenceNames()}</p>
							</>
						) : null}
						{decision === 'HOLD' ? <p>보류 사유: {label(HOLD_REASON_LABELS, holdReason)}</p> : null}
						{decision === 'EXCLUDED' ? <p>제외 사유: {label(EXCLUSION_REASON_LABELS, exclusionReason)}</p> : null}
						<p className="km-muted">기록은 추가만 되고 수정·삭제되지 않습니다. 지식 게이트(K5) 릴리스와 답글 생성에는 반영되지 않습니다(AI 사용 안 함).</p>
						<button type="button" className="km-btn" disabled={busy} onClick={runSave}>
							확인 후 저장
						</button>{' '}
						<button type="button" className="km-btn" disabled={busy} onClick={() => setConfirmOpen(false)}>
							취소
						</button>
					</div>
				) : null}
				{saved ? (
					<KmNotice tone="info" title={
							saved.duplicate
								? '이미 저장된 요청입니다 (중복 저장 없음)'
								: d.write_target?.mode === OPERATIONAL_ENVIRONMENT
									? '운영 지식 DB에 저장되었습니다'
									: '격리 테스트 DB에 저장되었습니다'
						} testId="km-saved">
						{`${label(DECISION_LABELS, saved.claim_approval.decision)} · ${label(RELEASE_STATE_LABELS, saved.release_state)} · ${label(AI_USAGE_LABELS, saved.ai_usage)} — 승인 결과는 AI 사용과 별개입니다.`}
					</KmNotice>
				) : null}
				{saveError ? (
					<KmNotice tone="error" title="저장 실패" testId="km-save-error">
						<p>{approvalErrorText(saveError)}</p>
						<p className="km-muted">코드 {saveError}</p>
					</KmNotice>
				) : null}
			</div>

			<div className="km-step">
				<h4>8. 판정 이력 (추가 기록만, 삭제·수정 없음)</h4>
				{d.history === null ? (
					<p className="km-muted">승인 저장소 미구성</p>
				) : d.history.length ? (
					<ul className="km-list km-history" aria-label="판정 이력" data-testid="km-history">
						{d.history.map((r) => (
							<HistoryItem key={r.approval_id} r={r} members={members} currentRef={member?.claim_ref ?? null} />
						))}
					</ul>
				) : (
					<p className="km-muted">판정 이력 없음</p>
				)}
			</div>

			<KmDetails>
				<p>단위 키: {u.unit_key}</p>
				<p>원본 묶음: {u.n0_group_id || '-'} ({u.n0_group_kind})</p>
				<p>선택 주장: {member ? `${member.claim_ref} (${member.knowledge_id})` : '단위 전체'}</p>
				<p>표현 탐지: {u.detected_modality} / {detectedRole}</p>
				<p>위험 판정: {risk.overall} · {risk.categories.map((c) => `${c.code}:${c.level}`).join(', ') || '-'}</p>
				<p>단위 지문: {u.unit_sha256 || '-'}</p>
				<p>공식 근거 지문(K2): {d.k2_records_digest_sha256 || '-'}</p>
			</KmDetails>
		</div>
	);
}
