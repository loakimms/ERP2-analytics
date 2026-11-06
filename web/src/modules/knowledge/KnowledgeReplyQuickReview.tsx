import React, { useState } from 'react';
import type { KnowledgeQueueItem } from '../reviews/ReviewKnowledgeValidationPanel';
import { approvalErrorCode } from './KnowledgeClaimDecisionForm';
import { KmBadge, KmDetails, KmNotice, KmResource, KmSection } from './KnowledgeCommon';
import {
	KNOWLEDGE_BASE,
	KnowledgeGet,
	KnowledgePost,
	QUEUE_FILTER_LABELS,
	REPLY_QUESTIONS,
	REPLY_STRICT_REASON_LABELS,
	REVIEW_CODE_LABELS,
	ReplyQuickPrecheck,
	fmt,
	formatKst,
	label,
	useKnowledgeResource,
} from './knowledgeApi';

const PAGE = 15;
const QUICK_FORM = 'QUICK_CONFIRM_V1';
type QueueResponse = { total: number; items: KnowledgeQueueItem[]; validation_write_enabled: boolean };
type Precheck = ReplyQuickPrecheck & { quick_form?: { available: boolean } };

const CONTENT_LABELS: Record<string, string> = { PENDING: '검토 전', APPROVED: '승인', HOLD: '보류', EXCLUDED: '제외', OUTDATED: '현재 무효' };
const ANSWER_LABELS: Record<string, string> = { yes: '예', no: '아니오', unsure: '모름' };

const ERROR_TEXT: Record<string, string> = {
	knowledge_validation_write_not_enabled: '답글 내용 검토 저장이 이 환경에서 꺼져 있습니다(기존 설정).',
	QUICK_FORM_ISOLATED_ONLY: '간편 확인 저장은 아직 격리 테스트 환경에서만 허용됩니다. 상세 검토(기존 화면)를 사용하세요.',
	QUICK_REVIEW_NOT_ALLOWED: '이 답글은 상세 검토가 필요해 간편 확인으로 저장할 수 없습니다.',
	approval_requires_all_answers: '네 문장을 모두 직접 확인해야 합니다.',
	approval_requires_all_yes: '네 문장을 모두 확인해야 승인할 수 있습니다.',
	validation_note_required: '메모를 쓰려면 5자 이상 입력하세요(선택 항목).',
	forbidden: '권한이 없습니다(ops_admin 이상).',
};

function ReplyCard({ get, post, knowledgeId, onSaved, onOpenDetailed }: {
	get: KnowledgeGet;
	post?: KnowledgePost;
	knowledgeId: string;
	onSaved: () => void;
	onOpenDetailed: (id: string) => void;
}) {
	const item = useKnowledgeResource<KnowledgeQueueItem>(get, `${KNOWLEDGE_BASE}/items/${encodeURIComponent(knowledgeId)}`);
	const pre = useKnowledgeResource<Precheck>(get, `${KNOWLEDGE_BASE}/reply-quick-review/${encodeURIComponent(knowledgeId)}`);
	const [answers, setAnswers] = useState<Record<string, boolean>>({});
	const [note, setNote] = useState('');
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const [saved, setSaved] = useState(false);
	const allConfirmed = REPLY_QUESTIONS.every((q) => answers[q.key]);

	const save = async () => {
		if (!post || !allConfirmed) return;
		setBusy(true);
		setError(null);
		try {
			await post(`${KNOWLEDGE_BASE}/validations`, {
				knowledge_id: knowledgeId,
				content_validation: 'APPROVED',
				review_form: QUICK_FORM,
				...Object.fromEntries(REPLY_QUESTIONS.map((q) => [q.key, answers[q.key] ? 'yes' : null])),
				note: note.trim() || undefined,
			});
			setSaved(true);
			item.reload();
			onSaved();
		} catch (err) {
			setError(approvalErrorCode(err));
		} finally {
			setBusy(false);
		}
	};

	return (
		<KmResource resource={item}>
			{(it) => (
				<article className="km-simple-card" data-testid="km-reply-card" aria-label="답글 간편 확인 카드">
					<header className="km-simple-head">
						<KmBadge tone={pre.data?.route === 'QUICK' ? 'ok' : 'warn'}>{pre.data ? (pre.data.route === 'QUICK' ? '간편 확인 가능' : '상세 검토 필요') : '사전 검토 중'}</KmBadge>
						<h4>{it.product_title || it.product_group}</h4>
						<span className="km-muted">현재 {CONTENT_LABELS[it.content_validation] || it.content_validation}</span>
					</header>

					<section className="km-simple-block" aria-label="검토할 답글">
						<h5>1. 검토할 답글</h5>
						<p className="km-muted">고객 리뷰</p>
						<blockquote className="km-quote">{it.review_text || '-'}</blockquote>
						<p className="km-muted">회사 답글</p>
						<blockquote className="km-quote" data-testid="km-reply-text">
							{it.reply_text || '-'}
						</blockquote>
					</section>

					<section className="km-simple-block" aria-label="AI 사전 검토">
						<h5>2. AI 사전 검토</h5>
						<KmResource resource={pre}>
							{(p) => (
								<div data-testid="km-reply-precheck">
									<ul className="km-list">
										<li>답글에서 나온 주장 {fmt(p.claims)}건 · 지식 묶음 {fmt(p.claim_units.length)}개</li>
										<li>
											확인된 위험 신호: {p.risk_codes.length ? p.risk_codes.map((c) => label(REVIEW_CODE_LABELS, c)).join(', ') : '없음 (없다고 안전하다는 뜻은 아닙니다)'}
										</li>
										{p.strict_reasons.map((r) => (
											<li key={r} data-testid="km-reply-strict-reason">
												{REPLY_STRICT_REASON_LABELS[r] || r}
											</li>
										))}
									</ul>
									<p className="km-muted">
										답글 내용 승인은 응대 참고용 판단입니다. 답글 안의 제품 사실({fmt(p.fact_candidates)}개)은 승인되지 않으며, 주장별 승인·개별 사실 검증에서 따로
										판단합니다. AI 사전 검토는 관리자 확인을 대신하지 않습니다.
									</p>
								</div>
							)}
						</KmResource>
					</section>

					<section className="km-simple-block" aria-label="관리자 판단">
						<h5>3. 관리자 판단</h5>
						{pre.data?.route === 'QUICK' && it.content_validation === 'PENDING' && !saved ? (
							<>
								<fieldset className="km-field km-checks" aria-label="답글 확인 문장" data-testid="km-reply-checks">
									<legend>직접 확인한 문장만 체크하세요 — 하나라도 아니면 아래 "문제 있음"으로 상세 검토하세요.</legend>
									{REPLY_QUESTIONS.map((q) => (
										<label key={q.key}>
											<input
												type="checkbox"
												aria-label={`확인 ${q.statement}`}
												checked={Boolean(answers[q.key])}
												onChange={(ev) => setAnswers({ ...answers, [q.key]: ev.target.checked })}
											/>
											{q.statement}
										</label>
									))}
								</fieldset>
								<label className="km-field">
									메모 (선택)
									<input aria-label="메모" value={note} onChange={(e) => setNote(e.target.value)} />
								</label>
								{pre.data.quick_form && !pre.data.quick_form.available ? (
									<KmNotice tone="muted" title="저장 불가 — 간편 확인은 격리 테스트 환경 전용" testId="km-reply-quick-unavailable">
										운영 환경에서는 기존 상세 검토 화면으로 저장합니다.
									</KmNotice>
								) : null}
								<div className="km-inline">
									<button
										type="button"
										className="km-btn km-btn-primary"
										disabled={!allConfirmed || busy || !post || pre.data.quick_form?.available === false}
										onClick={save}
									>
										검토 확인
									</button>
									<button type="button" className="km-btn" onClick={() => onOpenDetailed(knowledgeId)}>
										문제 있음 — 상세 검토
									</button>
								</div>
							</>
						) : pre.data?.route === 'STRICT' ? (
							<KmNotice tone="warn" title="상세 검토가 필요한 답글입니다" testId="km-reply-strict">
								<p>효능·안전·정책 충돌 등은 기존 4문항과 판단 메모로 검토합니다.</p>
								<button type="button" className="km-btn" onClick={() => onOpenDetailed(knowledgeId)}>
									상세 검토 열기
								</button>
							</KmNotice>
						) : it.content_validation !== 'PENDING' ? (
							<KmNotice tone="info" title={`이미 판정된 답글입니다 (${CONTENT_LABELS[it.content_validation] || it.content_validation})`}>
								<button type="button" className="km-btn" onClick={() => onOpenDetailed(knowledgeId)}>
									상세 검토에서 다시 판정
								</button>
							</KmNotice>
						) : null}
						{error ? (
							<KmNotice tone="error" title="저장하지 못했습니다" testId="km-reply-error">
								<p>{ERROR_TEXT[error] || `저장할 수 없습니다 (${error}).`}</p>
							</KmNotice>
						) : null}
						{saved ? (
							<KmNotice tone="info" title="저장되었습니다" testId="km-reply-saved">
								답글 내용 승인 · 4문항 모두 예 · 제품 사실은 승인되지 않음
							</KmNotice>
						) : null}
					</section>

					<section className="km-simple-block" aria-label="결과와 이력">
						<h5>4. 결과와 이력</h5>
						{it.validation_history?.length ? (
							<ul className="km-list" data-testid="km-reply-history">
								{it.validation_history.map((h) => (
									<li key={h.validation_id}>
										<strong>{CONTENT_LABELS[h.content_validation] || h.content_validation}</strong> · {formatKst(h.created_at)} ·{' '}
										{REPLY_QUESTIONS.map((q) => `${q.statement.slice(0, 6)}… ${ANSWER_LABELS[h[q.key] || ''] || '-'}`).join(' / ')}
										{h.note ? ' · 메모 있음' : ''}
									</li>
								))}
							</ul>
						) : (
							<p className="km-muted">판정 이력 없음</p>
						)}
					</section>

					<KmDetails summary="상세 근거 보기 (내부 코드)">
						<p>답글 키: {it.knowledge_id}</p>
						<p>사용 권한 상태: {it.current_use_authority || '-'}</p>
						<p>지식 묶음: {(pre.data?.claim_units || []).map((u) => u.unit_key).join(', ') || '-'}</p>
						<p>상세 검토 사유 코드: {(pre.data?.strict_reasons || []).join(', ') || '-'}</p>
					</KmDetails>
				</article>
			)}
		</KmResource>
	);
}

export function KnowledgeReplyQuickReview({ get, post, onOpenDetailed }: {
	get: KnowledgeGet;
	post?: KnowledgePost;
	onOpenDetailed: (id: string) => void;
}): JSX.Element {
	const [offset, setOffset] = useState(0);
	const [queueFilter, setQueueFilter] = useState('all_candidates');
	const [selected, setSelected] = useState<string | null>(null);
	const queue = useKnowledgeResource<QueueResponse>(get, `${KNOWLEDGE_BASE}/queue`, {
		queue_filter: queueFilter,
		content_validation: 'PENDING',
		limit: PAGE,
		offset,
	});
	return (
		<KmSection
			title="답글 내용 간편 확인"
			description="원문과 AI 사전 검토를 보고, 일반 답글은 네 문장을 직접 확인해 승인합니다. 효능·안전·정책 충돌이 있는 답글은 기존 상세 검토로 보냅니다."
		>
			<label className="km-inline">
				대상 답글
				<select
					aria-label="대상 답글"
					value={queueFilter}
					onChange={(e) => {
						setQueueFilter(e.target.value);
						setOffset(0);
						setSelected(null);
					}}
				>
					{Object.entries(QUEUE_FILTER_LABELS).map(([value, text]) => (
						<option key={value} value={value}>
							{text}
						</option>
					))}
				</select>
			</label>
			<div className="km-simple-layout">
				<KmResource resource={queue}>
					{(q) => (
						<div className="km-simple-list" aria-label="답글 간편 확인 목록">
							{q.items.length ? (
								q.items.map((it) => (
									<button
										key={it.knowledge_id}
										type="button"
										className={`km-simple-item${selected === it.knowledge_id ? ' is-selected' : ''}`}
										aria-pressed={selected === it.knowledge_id}
										aria-label={`답글 간편 확인 ${it.knowledge_id}`}
										onClick={() => setSelected(it.knowledge_id)}
									>
										<span className="km-simple-item-text">{it.reply_text}</span>
										<span className="km-muted">{it.product_title || it.product_group}</span>
									</button>
								))
							) : (
								<p className="km-muted">검토 전 답글이 없습니다.</p>
							)}
							<p className="km-muted">
								검토 전 {fmt(q.total)}건 중 {fmt(q.total ? offset + 1 : 0)}–{fmt(Math.min(offset + PAGE, q.total))}{' '}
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
						<ReplyCard key={selected} get={get} post={post} knowledgeId={selected} onSaved={queue.reload} onOpenDetailed={onOpenDetailed} />
					) : (
						<KmNotice tone="info" title="왼쪽 목록에서 답글을 선택하세요" />
					)}
				</div>
			</div>
		</KmSection>
	);
}
