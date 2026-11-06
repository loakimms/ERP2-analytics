import React, { useState } from 'react';
import { KnowledgeClaimDecisionForm, SourceQuote, approvalErrorCode, approvalErrorText, saveBlockReason } from './KnowledgeClaimDecisionForm';
import { KmBadge, KmDetails, KmNotice, KmResource, KmSection } from './KnowledgeCommon';
import {
	AI_USAGE_LABELS,
	APPROVAL_STATE_LABELS,
	ASPECT_LABELS,
	ASSERTION_ROLE_LABELS,
	AUTHOR_IDENTITY_LABELS,
	ApprovalUnitDetail,
	CHECKLIST_ITEM_LABELS,
	CLAIM_TYPE_LABELS,
	CONDITION_STATUS_LABELS,
	COMBINED_CONFIRMATION_LABELS,
	ClaimApprovalSaved,
	ClaimApprovalVerify,
	ConfirmationGroup,
	DECISION_LABELS,
	EVIDENCE_TYPE_LABELS,
	EXCLUSION_REASON_LABELS,
	EXPERT_REVIEW_LABELS,
	HOLD_REASON_LABELS,
	KNOWLEDGE_BASE,
	KnowledgeGet,
	KnowledgePost,
	MEMBER_DIFFERENCE_LABELS,
	MODALITY_LABELS,
	RELEASE_STATE_LABELS,
	REVIEW_CODE_LABELS,
	SIMPLE_REASON_LABELS,
	SIMPLE_TRIAGES,
	SimpleQueue,
	SimpleConfirmations,
	SimpleReviewResult,
	SimpleReviewUnit,
	SimpleSummary,
	SimpleTriage,
	formatKst,
	fmt,
	label,
	productNames,
	useKnowledgeResource,
} from './knowledgeApi';

const SIMPLE_BASE = `${KNOWLEDGE_BASE}/simple-review`;
const PAGE = 15;
const ROLES = ['COMPANY_GUIDANCE', 'CUSTOMER_EXPERIENCE_ECHO', 'CONDITIONAL_EXPECTATION'];
const TRIAGE_TONE: Record<SimpleTriage, 'ok' | 'neutral' | 'warn'> = { REUSE_EXISTING: 'ok', PRACTICE_REVIEW: 'neutral', DETAILED_REVIEW: 'warn' };
type Action = 'approve' | 'hold' | 'exclude' | 'detailed' | null;

export const newRequestId = () => `ui_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 12)}`;
export const aspectText = (list: string[] | undefined) => (list && list.length ? list.map((a) => label(ASPECT_LABELS, a)).join(', ') : '없음');
const triageLabel = (t: SimpleTriage) => SIMPLE_TRIAGES.find((x) => x.id === t)?.label || t;
/** Numeric / term values as written; sentence fingerprints (txt:…) are internal and shown as the quoted wording. */
export const valueText = (values: string[] | undefined) => {
	const shown = (values || []).map((v) => v.split('=').slice(1).join('=') || v).filter((v) => !v.startsWith('txt:'));
	if (shown.length) return shown.join(', ');
	return values?.length ? '문장 그대로 (위 원문 표현)' : '추출된 값 없음 (원문 표현 그대로)';
};

/** Server groups, or one tick per stored field when an older API sends none. */
export function confirmationGroups(conf: SimpleConfirmations): ConfirmationGroup[] {
	if (conf.groups) return conf.groups;
	return [
		...Object.entries(conf.risk_review).flatMap(([code, items]) =>
			items.map((item) => ({ id: `risk:${code}:${item}`, item, merge: 'SINGLE' as const, covers: [{ kind: 'risk' as const, code, item }] })),
		),
		...conf.expert_review.map((item) => ({ id: `expert:${item}`, item, merge: 'SINGLE' as const, covers: [{ kind: 'expert' as const, item }] })),
	];
}

export function groupLabel(g: ConfirmationGroup): string {
	if (g.merge === 'COMBINED_SENTENCE') return COMBINED_CONFIRMATION_LABELS[g.item] || label(CHECKLIST_ITEM_LABELS, g.item);
	return g.covers[0]?.kind === 'expert' ? EXPERT_REVIEW_LABELS[g.item] || g.item : label(CHECKLIST_ITEM_LABELS, g.item);
}

/** Stored fields of the unchanged contract: a field is true only when the group that contains it was ticked. */
export function reviewFields(conf: SimpleConfirmations, groups: ConfirmationGroup[], ticked: Record<string, boolean>) {
	const expert: Record<string, boolean> = Object.fromEntries(conf.expert_review.map((k) => [k, false]));
	const risk: Record<string, Record<string, boolean>> = Object.fromEntries(
		Object.entries(conf.risk_review).map(([c, items]) => [c, Object.fromEntries(items.map((i) => [i, false]))]),
	);
	for (const g of groups) {
		for (const c of g.covers) {
			if (c.kind === 'expert') expert[c.item] = Boolean(ticked[g.id]);
			else if (c.code && risk[c.code]) risk[c.code]![c.item] = Boolean(ticked[g.id]);
		}
	}
	return { expert, risk };
}

/** Scope fields every decision on the whole unit carries (the same values the detailed form sends). */
export function unitScope(d: ApprovalUnitDetail) {
	const u = d.unit;
	const products = [...u.products].sort().join(',');
	const scope = (d.state?.scopes || []).find((s) => s.target_kind === 'APPROVAL_UNIT' && !s.target_claim_ref && [...s.products].sort().join(',') === products);
	return {
		approval_unit_key: u.unit_key,
		target_kind: 'APPROVAL_UNIT',
		claim_ref: null,
		products: u.products,
		condition_key: u.condition_key,
		supersedes_record_id: scope ? scope.approval_id : 'ROOT',
		seen: { unit_sha256: u.unit_sha256, k2_records_digest_sha256: d.k2_records_digest_sha256 },
	};
}

export function evidenceSummary(s: SimpleReviewResult, d: ApprovalUnitDetail): string[] {
	return ((s.payload?.evidence as any[]) || []).map((e) => {
		if (e.type === 'OFFICIAL_K2') {
			const c = d.evidence_candidates.find((x) => x.entry_key === e.entry_key);
			return `공식 가이드 — "${c?.statement || e.entry_key}" (${aspectText(e.aspects)})`;
		}
		if (e.type === 'OWNER_K1') {
			const p = d.policy.find((x) => x.question_id === e.question_id);
			return `책임자 결정 ${e.question_id}${p?.decision_text ? ` — "${p.decision_text}"` : ''} (${aspectText(e.aspects)})`;
		}
		const authors = (d.unit.author_identities || []).map((a) => label(AUTHOR_IDENTITY_LABELS, a)).join(', ');
		return `회사 답글의 실무 근거 — 같은 내용 ${fmt(d.unit.member_count)}건, 서로 다른 출처 ${fmt(d.unit.distinct_source_count)}건${authors ? `, 작성 ${authors}` : ''} (${aspectText(e.aspects)})`;
	});
}

function SimpleReviewCard({ get, post, unitKey, onSaved }: { get: KnowledgeGet; post?: KnowledgePost; unitKey: string; onSaved: () => void }) {
	const res = useKnowledgeResource<SimpleReviewUnit>(get, `${SIMPLE_BASE}/units/${encodeURIComponent(unitKey)}`);
	return (
		<KmResource resource={res}>
			{(r) => (
				<SimpleReviewBody
					key={`${r.simple.unit_key}:${r.detail.history?.length ?? 0}`}
					r={r}
					post={post}
					onSaved={() => {
						res.reload();
						onSaved();
					}}
				/>
			)}
		</KmResource>
	);
}

function SimpleReviewBody({ r, post, onSaved }: { r: SimpleReviewUnit; post?: KnowledgePost; onSaved: () => void }) {
	const s = r.simple;
	const d = r.detail;
	const u = d.unit;
	const conf = s.confirmations;
	const approvable = s.triage !== 'DETAILED_REVIEW' && Boolean(s.payload) && Boolean(conf);
	const [action, setAction] = useState<Action>(approvable ? 'approve' : null);
	const [groupChecks, setGroupChecks] = useState<Record<string, boolean>>({});
	const [modality, setModality] = useState(s.expression?.modality || 'OPTION');
	const [role, setRole] = useState(s.expression?.assertion_role || 'COMPANY_GUIDANCE');
	const [holdReason, setHoldReason] = useState(s.suggested_hold_reason || 'RISK_REVIEW_PENDING');
	const [exclusionReason, setExclusionReason] = useState('');
	const [note, setNote] = useState('');
	const [busy, setBusy] = useState(false);
	const [verify, setVerify] = useState<ClaimApprovalVerify | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [saved, setSaved] = useState<ClaimApprovalSaved | null>(null);
	const [detailedSaved, setDetailedSaved] = useState<ClaimApprovalSaved | null>(null);

	const blockReason = saveBlockReason(d, Boolean(post));
	const decided = Boolean(d.state?.unit_decided);
	const claimsDecided = d.state?.claims_decided || 0;
	const bundle = s.bundle;
	const limited = s.payload?.decision === 'APPROVED_WITH_LIMIT';
	const groups = conf ? confirmationGroups(conf) : [];
	const allTicked = groups.every((g) => groupChecks[g.id]);
	const fieldCount = groups.reduce((n, g) => n + g.covers.length, 0);
	const approveLabel = s.triage === 'REUSE_EXISTING' ? '기존 근거 연결 확인' : limited ? '제한 승인' : '승인';

	const payload = (): Record<string, unknown> | null => {
		const base = { request_id: newRequestId(), note: note.trim(), ...unitScope(d) };
		if (action === 'approve' && s.payload && conf) {
			const fields = reviewFields(conf, groups, groupChecks);
			return {
				...s.payload,
				...base,
				expression_scope: conf.expression_choice ? { modality, assertion_role: role } : s.payload.expression_scope,
				...(conf.expert_review.length ? { expert_review: fields.expert } : {}),
				risk_review: fields.risk,
			};
		}
		if (action === 'hold') return { ...base, decision: 'HOLD', hold_reason: holdReason, approved_aspects: [], held_aspects: u.aspects, excluded_aspects: [] };
		if (action === 'exclude') return { ...base, decision: 'EXCLUDED', exclusion_reason: exclusionReason, approved_aspects: [], held_aspects: [], excluded_aspects: u.aspects };
		return null;
	};

	const run = async (save: boolean) => {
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
			if (v.ok && save) {
				const out = (await post<ClaimApprovalSaved>(`${KNOWLEDGE_BASE}/claim-approvals`, body)).data;
				setSaved(out);
				onSaved();
			}
		} catch (err) {
			setError(approvalErrorCode(err));
		} finally {
			setBusy(false);
		}
	};

	const choose = (a: Action) => {
		setAction(action === a && a !== 'approve' ? null : a);
		setVerify(null);
		setError(null);
	};

	const ready = action === 'approve' ? allTicked : action === 'hold' ? Boolean(holdReason) : action === 'exclude' ? Boolean(exclusionReason) : false;
	const decisionText =
		action === 'approve' ? label(DECISION_LABELS, s.payload?.decision) : action === 'hold' ? '보류' : action === 'exclude' ? '사용 제외' : '';

	return (
		<article className="km-simple-card" data-testid="km-simple-card" aria-label="간편 검토 카드">
			<header className="km-simple-head">
				<KmBadge tone={TRIAGE_TONE[s.triage]}>{triageLabel(s.triage)}</KmBadge>
				<h4>
					{label(CLAIM_TYPE_LABELS, u.claim_type)} · {productNames(u.products)}
				</h4>
				<span className="km-muted">
					같은 내용 답글 {fmt(u.member_count)}건 · 현재{' '}
					{!d.state
						? '승인 저장소 미구성'
						: !decided && claimsDecided
							? `묶음 판정 전 (주장 ${fmt(claimsDecided)}/${fmt(u.member_count)}개만 개별 판정)`
							: label(APPROVAL_STATE_LABELS, d.state.approval_state)}
				</span>
			</header>

			<section className="km-simple-block" aria-label="검토할 지식">
				<h5>1. 검토할 지식</h5>
				<SourceQuote excerpt={(d.members || [])[0]?.source_excerpt} testId="km-simple-quote" />
				{(d.members || []).length > 1 ? (
					<details className="km-details">
						<summary>같은 내용의 다른 답글 {fmt((d.members || []).length - 1)}건 보기</summary>
						{(d.members || []).slice(1, 6).map((m) => (
							<SourceQuote key={m.claim_ref} excerpt={m.source_excerpt} />
						))}
					</details>
				) : null}
				<p className="km-simple-why" data-testid="km-simple-why">
					{s.triage === 'REUSE_EXISTING'
						? '이미 승인된 공식 근거와 제품·조건·값이 일치합니다. 새 사실을 승인하는 것이 아니라 기존 근거를 연결합니다.'
						: s.triage === 'PRACTICE_REVIEW'
							? '공식 가이드에는 없지만 회사 답글에서 쓰인 상담 지식입니다. 승인하면 공식 제품 사실이 아니라 "실무 근거(관리자 확인)"로 기록됩니다.'
							: '간편 승인할 수 없습니다. 아래 사유를 확인하고 보류·제외하거나 상세 검토에서 범위를 나눠 판단하세요.'}
				</p>
				{s.triage === 'DETAILED_REVIEW' ? (
					<ul className="km-list" data-testid="km-simple-reasons">
						{s.reasons.map((x) => (
							<li key={x}>
								{SIMPLE_REASON_LABELS[x] || x}
								{x === 'CHECK_FAILED' && s.check?.code ? ` — ${approvalErrorText(s.check.code)}` : ''}
								{x === 'BUNDLE_MEMBERS_DIFFER' && bundle?.member_differences.length
									? ` 다른 항목: ${bundle.member_differences.map((k) => MEMBER_DIFFERENCE_LABELS[k] || k).join(', ')}.`
									: ''}
								{x === 'CLAIM_DECISION_DIFFERS' && bundle
									? ` 개별 판정 ${fmt(bundle.claim_level_decided)}건 중 보류·제외 ${fmt(bundle.claim_level_held_or_excluded)}건, 범위가 다른 승인 ${fmt(bundle.claim_level_other)}건.`
									: ''}
							</li>
						))}
					</ul>
				) : null}
			</section>

			{approvable ? (
				<section className="km-simple-block" aria-label="AI 사전 검토와 근거">
					<h5>2. AI 사전 검토와 근거</h5>
					<ul className="km-list" data-testid="km-simple-evidence">
						{evidenceSummary(s, d).map((t) => (
							<li key={t}>{t}</li>
						))}
					</ul>
					<p className="km-muted">
						서버 사전 검증 통과 — 기존 승인 규칙에 맞는 요청이라는 뜻이며, 내용이 사실이고 안전하다는 확인은 아닙니다. 관리자 확인을 대신하지 않으며 저장 때 실제
						체크로 다시 검증합니다.
					</p>
				</section>
			) : null}

			{approvable ? (
				<section className="km-simple-block" aria-label="제품·조건·적용 범위">
					<h5>3. 제품·조건·적용 범위</h5>
					<dl className="km-kv">
						<div>
							<dt>적용 제품</dt>
							<dd>{productNames(u.products)}</dd>
						</div>
						<div>
							<dt>조건</dt>
							<dd>{label(CONDITION_STATUS_LABELS, u.condition_status || 'NOT_STATED')}</dd>
						</div>
						<div>
							<dt>승인할 값</dt>
							<dd data-testid="km-simple-values">{valueText(u.values)}</dd>
						</div>
						<div>
							<dt>승인 범위</dt>
							<dd data-testid="km-simple-scope">{aspectText(u.aspects)}</dd>
						</div>
						<div>
							<dt>승인되지 않는 범위</dt>
							<dd>다른 제품·다른 조건·다른 값으로 넓혀 쓰는 것</dd>
						</div>
					</dl>
				</section>
			) : null}

			<section className="km-simple-block" aria-label="관리자 판단">
				<h5>{approvable ? '4. 관리자 판단' : '2. 관리자 판단'}</h5>
				{decided ? <KmNotice tone="info" title={`이미 판정된 지식입니다 (${label(APPROVAL_STATE_LABELS, d.state?.approval_state)})`}>새 판정은 기존 기록 위에 추가로 쌓입니다.</KmNotice> : null}
				{!decided && claimsDecided ? (
					<KmNotice tone="info" title={`개별 주장 ${fmt(claimsDecided)}건만 판정되어 있습니다`} testId="km-simple-claims-decided">
						여기서 판정하면 같은 내용 전체 {fmt(u.member_count)}건에 대한 판정이 새로 추가되며, 기존 개별 주장 판정 기록은 수정되지 않습니다.
					</KmNotice>
				) : null}
				<div className="km-simple-actions" role="group" aria-label="판단 선택">
					{approvable ? (
						<button type="button" className={`km-btn km-btn-primary${action === 'approve' ? ' is-selected' : ''}`} aria-pressed={action === 'approve'} onClick={() => choose('approve')}>
							{approveLabel}
						</button>
					) : null}
					<button type="button" className={`km-btn${action === 'detailed' ? ' is-selected' : ''}`} aria-pressed={action === 'detailed'} onClick={() => choose('detailed')}>
						{approvable ? '범위 수정' : '상세 검토 열기'}
					</button>
					<button type="button" className={`km-btn${action === 'hold' ? ' is-selected' : ''}`} aria-pressed={action === 'hold'} onClick={() => choose('hold')}>
						보류
					</button>
					<button type="button" className={`km-btn${action === 'exclude' ? ' is-selected' : ''}`} aria-pressed={action === 'exclude'} onClick={() => choose('exclude')}>
						제외
					</button>
				</div>

				{action === 'approve' && conf ? (
					<div className="km-simple-confirm" data-testid="km-simple-confirm">
						{conf.expression_choice ? (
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
								<span className="km-muted">표현이 자동 확인되지 않아 제한 승인으로 기록됩니다.</span>
							</div>
						) : null}
						{groups.length ? (
							<fieldset className="km-field km-checks" aria-label="관리자 확인 항목" data-testid="km-simple-checks">
								<legend>직접 확인한 항목만 체크하세요 ({fmt(groups.length)}개) — 하나라도 확인할 수 없으면 보류하세요.</legend>
								{groups.map((g) => (
									<label key={g.id} data-merge={g.merge}>
										<input
											type="checkbox"
											aria-label={`확인 ${groupLabel(g)}`}
											checked={Boolean(groupChecks[g.id])}
											onChange={(ev) => setGroupChecks({ ...groupChecks, [g.id]: ev.target.checked })}
										/>
										{groupLabel(g)}
										{g.merge !== 'SINGLE' ? (
											<span className="km-muted">
												{' '}
												(
												{g.merge === 'IDENTICAL_ITEM'
													? `같은 문항 ${fmt(g.covers.length)}곳: ${g.covers.map((c) => label(REVIEW_CODE_LABELS, c.code || '')).join(', ')}`
													: `기존 확인 ${fmt(g.covers.length)}개를 함께 기록: ${g.covers
															.map((c) => (c.kind === 'expert' ? `실무 근거 "${EXPERT_REVIEW_LABELS[c.item]}"` : `위험 확인 "${label(CHECKLIST_ITEM_LABELS, c.item)}"`))
															.join(' · ')}`}
												)
											</span>
										) : null}
									</label>
								))}
								{fieldCount !== groups.length ? (
									<p className="km-muted">저장 기록에는 기존과 같은 확인 항목 {fmt(fieldCount)}개가 그대로 남습니다. 문장이 같거나 두 뜻을 모두 적은 항목만 한 번에 확인합니다.</p>
								) : null}
							</fieldset>
						) : (
							<p className="km-muted">추가로 체크할 확인 항목이 없습니다.</p>
						)}
					</div>
				) : null}

				{action === 'hold' ? (
					<label className="km-field">
						보류 사유
						<select aria-label="보류 사유" value={holdReason} onChange={(e) => setHoldReason(e.target.value)}>
							{Object.keys(HOLD_REASON_LABELS).map((x) => (
								<option key={x} value={x}>
									{HOLD_REASON_LABELS[x]}
								</option>
							))}
						</select>
					</label>
				) : null}
				{action === 'exclude' ? (
					<label className="km-field">
						제외 사유
						<select aria-label="제외 사유" value={exclusionReason} onChange={(e) => setExclusionReason(e.target.value)}>
							<option value="">선택하세요</option>
							{Object.keys(EXCLUSION_REASON_LABELS).map((x) => (
								<option key={x} value={x}>
									{EXCLUSION_REASON_LABELS[x]}
								</option>
							))}
						</select>
					</label>
				) : null}
				{action === 'hold' || action === 'exclude' ? (
					<label className="km-field">
						메모 (선택)
						<input aria-label="메모" value={note} onChange={(e) => setNote(e.target.value)} />
					</label>
				) : null}

				{action && action !== 'detailed' ? (
					<div className="km-simple-submit">
						<dl className="km-kv" data-testid="km-simple-record-preview">
							<div>
								<dt>기록할 판정</dt>
								<dd>
									<strong>{decisionText}</strong>
									{action === 'approve' ? ` · 승인 범위 ${aspectText(u.aspects)}` : ''}
								</dd>
							</div>
							<div>
								<dt>이 기록에 들어가는 주장</dt>
								<dd data-testid="km-simple-preview-claims">
									{fmt(bundle?.claims_in_record ?? u.member_count)}건 (답글 {fmt(bundle?.source_replies ?? null)}개, 서로 다른 출처 {fmt(bundle?.distinct_source_count ?? u.distinct_source_count)}건)
								</dd>
							</div>
							<div>
								<dt>제품 · 조건</dt>
								<dd>
									{productNames(u.products)} · {label(CONDITION_STATUS_LABELS, u.condition_status || 'NOT_STATED')}
								</dd>
							</div>
							<div>
								<dt>이미 개별 판정된 주장</dt>
								<dd data-testid="km-simple-preview-claim-level">
									{bundle?.claim_level_decided
										? `${fmt(bundle.claim_level_decided)}건 — 같은 판정 ${fmt(bundle.claim_level_same)}건, 보류·제외 ${fmt(bundle.claim_level_held_or_excluded)}건 (개별 기록은 그대로 유지)`
										: '없음'}
								</dd>
							</div>
						</dl>
						{blockReason ? (
							<KmNotice tone="muted" title="저장 불가 — 검증만 할 수 있습니다" testId="km-simple-save-blocked">
								{blockReason}
							</KmNotice>
						) : null}
						<div className="km-inline">
							<button type="button" className="km-btn km-btn-primary" disabled={!ready || busy || Boolean(blockReason)} onClick={() => run(true)}>
								검증 후 저장
							</button>
							<button type="button" className="km-btn" disabled={!ready || busy || !post} onClick={() => run(false)}>
								저장 없이 검증
							</button>
						</div>
						{verify ? (
							verify.ok ? (
								<KmNotice tone="info" title={saved ? '검증 통과' : '검증 통과 (아직 저장되지 않음)'} testId="km-simple-verify-ok" />
							) : (
								<KmNotice tone="error" title="검증 실패 — 저장할 수 없습니다" testId="km-simple-verify-error">
									<p>{approvalErrorText(verify.code)}</p>
								</KmNotice>
							)
						) : null}
						{error ? (
							<KmNotice tone="error" title="요청 실패" testId="km-simple-error">
								<p>
									{error === 'SIMPLE_SCOPE_MISMATCH'
										? `서버가 저장할 주장 수(${fmt(verify?.scope?.member_count ?? null)}건)가 화면에 표시한 수(${fmt(bundle?.claims_in_record ?? null)}건)와 달라 저장하지 않았습니다. 새로고침 후 다시 확인하세요.`
										: approvalErrorText(error)}
								</p>
							</KmNotice>
						) : null}
						{saved ? (
							<KmNotice tone="info" title={saved.duplicate ? '이미 저장된 요청입니다' : '저장되었습니다'} testId="km-simple-saved">
								{`${label(DECISION_LABELS, saved.claim_approval.decision)} · 저장된 주장 ${fmt(saved.claim_approval.member_claims?.length ?? null)}건 · ${label(RELEASE_STATE_LABELS, saved.release_state)} · ${label(AI_USAGE_LABELS, saved.ai_usage)} — 승인 결과는 AI 사용과 별개입니다.`}
							</KmNotice>
						) : null}
					</div>
				) : null}
			</section>

			{action === 'detailed' ? (
				<section className="km-simple-block" aria-label="상세 검토">
					<KnowledgeClaimDecisionForm
						d={d}
						post={post}
						saved={detailedSaved}
						onSaved={(out) => {
							setDetailedSaved(out);
							if (out) onSaved();
						}}
					/>
				</section>
			) : null}

			<section className="km-simple-block" aria-label="판단 이력">
				<h5>{approvable ? '5. 결과와 이력' : '3. 결과와 이력'}</h5>
				{d.history === null ? (
					<p className="km-muted">승인 저장소 미구성 — 이력 없음</p>
				) : d.history.length ? (
					<ul className="km-list" data-testid="km-simple-history">
						{d.history.map((h) => (
							<li key={h.approval_id}>
								<strong>{label(DECISION_LABELS, h.decision)}</strong> · {formatKst(h.created_at)} · 현재 {label(APPROVAL_STATE_LABELS, h.derived?.state)}
								{h.evidence_types?.length ? ` · 근거 ${h.evidence_types.map((t) => label(EVIDENCE_TYPE_LABELS, t)).join(', ')}` : ''}
								{h.target_kind === 'CLAIM' ? ' · 개별 주장' : ''}
							</li>
						))}
					</ul>
				) : (
					<p className="km-muted">판단 이력 없음</p>
				)}
			</section>

			<KmDetails summary="상세 근거 보기 (원문 해시·내부 코드)">
				<p>단위 키: {u.unit_key}</p>
				<p>분류: {s.triage} · 사유 {s.reasons.join(', ') || '-'} · 위험 {s.risk_overall}</p>
				<p>서버 사전 검증: {s.check ? (s.check.ok ? 'OK' : s.check.code) : '구조상 간편 승인 불가'}</p>
				<p>
					근거:{' '}
					{((s.payload?.evidence as any[]) || [])
						.map((e) => `${e.type}${e.entry_key ? `:${e.entry_key}` : ''}${e.question_id ? `:${e.question_id}` : ''}`)
						.join(', ') || '-'}
				</p>
				<p>표현 탐지: {u.detected_modality} / {u.detected_assertion_role}</p>
				<p>단위 지문: {u.unit_sha256 || '-'}</p>
				<p>공식 근거 지문(K2): {d.k2_records_digest_sha256 || '-'}</p>
			</KmDetails>
		</article>
	);
}

export function KnowledgeSimpleReviewView({ get, post }: { get: KnowledgeGet; post?: KnowledgePost }): JSX.Element {
	const [triage, setTriage] = useState<SimpleTriage>('REUSE_EXISTING');
	const [state, setState] = useState<'UNDECIDED' | 'DECIDED'>('UNDECIDED');
	const [offset, setOffset] = useState(0);
	const [selected, setSelected] = useState<string | null>(null);
	const summary = useKnowledgeResource<SimpleSummary>(get, `${SIMPLE_BASE}/summary`);
	const queue = useKnowledgeResource<SimpleQueue>(get, `${SIMPLE_BASE}/queue`, { triage, state, offset, limit: PAGE });
	const pick = (t: SimpleTriage, s: 'UNDECIDED' | 'DECIDED' = 'UNDECIDED') => {
		setTriage(t);
		setState(s);
		setOffset(0);
		setSelected(null);
	};
	return (
		<KmSection
			title="간편 검토"
			description="서버가 기존 승인 규칙으로 먼저 검증하고, 관리자는 필요한 판단만 합니다. 기존 근거와 같은 지식은 연결만, 실무 지식은 간편 승인, 충돌·고위험은 상세 검토로 나눕니다."
		>
			<KmResource resource={summary}>
				{(s) => (
					<div data-testid="km-simple-summary">
						<div className="km-queue-grid" role="group" aria-label="간편 검토 대기열">
							{SIMPLE_TRIAGES.map((q) => (
								<button
									key={q.id}
									type="button"
									className={`km-queue km-queue-${q.id}${triage === q.id ? ' is-selected' : ''}`}
									aria-pressed={triage === q.id}
									aria-label={`${q.label} ${fmt(s.by_triage[q.id]?.undecided ?? null)}개`}
									onClick={() => pick(q.id)}
									data-testid={`km-simple-queue-${q.id}`}
								>
									<span className="km-queue-label">{q.label}</span>
									<span className="km-queue-count">{fmt(s.by_triage[q.id]?.undecided ?? null)}</span>
									<span className="km-queue-help">{q.help}</span>
								</button>
							))}
						</div>
						<p className="km-muted">
							판정 전 지식 단위 기준 · 전체 {fmt(s.total)}개 · {s.store_configured ? '승인 저장소 구성됨' : '승인 저장소 미구성'} · 쓰기 스위치 {s.write_enabled ? '켜짐' : '꺼짐'}
						</p>
						<div className="km-simple-actions" role="group" aria-label="판정 상태">
							{(['UNDECIDED', 'DECIDED'] as const).map((x) => (
								<button key={x} type="button" className={`km-btn${state === x ? ' is-selected' : ''}`} aria-pressed={state === x} onClick={() => pick(triage, x)}>
									{x === 'UNDECIDED' ? `판정 전 ${fmt(s.by_triage[triage]?.undecided ?? null)}개` : `판정됨 ${fmt(s.by_triage[triage]?.decided ?? null)}개`}
								</button>
							))}
						</div>
					</div>
				)}
			</KmResource>
			<div className="km-simple-layout">
				<KmResource resource={queue}>
					{(q) => (
						<div className="km-simple-list" aria-label="간편 검토 목록">
							{q.items.length ? (
								q.items.map((it) => (
									<button
										key={it.unit_key}
										type="button"
										className={`km-simple-item${selected === it.unit_key ? ' is-selected' : ''}`}
										aria-pressed={selected === it.unit_key}
										aria-label={`간편 검토 ${it.unit_key}`}
										onClick={() => setSelected(it.unit_key)}
									>
										<span className="km-simple-item-text">{it.preview?.status === 'OK' ? it.preview.text : label(CLAIM_TYPE_LABELS, it.claim_type)}</span>
										<span className="km-muted">
											{productNames(it.products)} · 답글 {fmt(it.member_count)}건 · {aspectText(it.aspects)}
										</span>
										{it.triage === 'DETAILED_REVIEW' && it.reasons[0] ? <span className="km-simple-item-reason">{SIMPLE_REASON_LABELS[it.reasons[0]] || it.reasons[0]}</span> : null}
									</button>
								))
							) : (
								<p className="km-muted">{state === 'UNDECIDED' ? '이 대기열에 판정 전 지식이 없습니다.' : '이 대기열에 판정된 지식이 없습니다.'}</p>
							)}
							<p className="km-muted">
								{fmt(q.total)}개 중 {fmt(q.total ? offset + 1 : 0)}–{fmt(Math.min(offset + PAGE, q.total))}{' '}
								<button type="button" className="km-btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
									이전
								</button>{' '}
								<button type="button" className="km-btn" disabled={offset + PAGE >= q.total} onClick={() => setOffset(offset + PAGE)}>
									다음
								</button>
							</p>
						</div>
					)}
				</KmResource>
				<div className="km-simple-main">
					{selected ? (
						<SimpleReviewCard
							get={get}
							post={post}
							unitKey={selected}
							onSaved={() => {
								summary.reload();
								queue.reload();
							}}
						/>
					) : (
						<KmNotice tone="info" title="왼쪽 목록에서 지식을 선택하세요">
							가장 많은 답글에서 반복된 지식부터 위에 표시됩니다.
						</KmNotice>
					)}
				</div>
			</div>
		</KmSection>
	);
}
