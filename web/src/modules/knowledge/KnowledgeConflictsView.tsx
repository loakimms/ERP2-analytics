import React, { useState } from 'react';
import { KmBadge, KmDetails, KmNotice, KmResource, KmSection, KmSelectButton, fetchedAtText } from './KnowledgeCommon';
import { POLICY_DECISION_LABELS, POLICY_STATE_LABELS, PRODUCT_LABELS, PolicyCard, PolicyCardsResponse, Resource, fmt, formatKst, label } from './knowledgeApi';

export const FOCUS_QUESTIONS = ['D12', 'D06', 'D07'];

function PolicyCardView({ card, gateOff, focus }: { card: PolicyCard; gateOff: boolean; focus: boolean }) {
	const decided = card.state === 'CURRENT' && card.latest;
	return (
		<article className={`km-policy${focus ? ' is-focus' : ''}`} aria-label={`정책 질문 ${card.question_id}`} data-testid={`km-policy-${card.question_id}`}>
			<header className="km-policy-head">
				<span className="km-policy-id">{card.question_id}</span>
				<h4>{card.title}</h4>
				<KmBadge tone={decided ? 'ok' : card.state === 'PENDING' ? 'neutral' : 'warn'}>{label(POLICY_STATE_LABELS, card.state)}</KmBadge>
				{card.guide_conflict ? <KmBadge tone="warn">공식 가이드와 충돌</KmBadge> : null}
			</header>
			<p>{card.conflict_summary || card.question}</p>
			<dl className="km-kv">
				<div>
					<dt>제품</dt>
					<dd>{card.products.map((p) => label(PRODUCT_LABELS, p)).join(', ') || '-'}</dd>
				</div>
				<div>
					<dt>연결 답글</dt>
					<dd>{fmt(card.linked_reply_count)}개</dd>
				</div>
				<div>
					<dt>최신 결정</dt>
					<dd>{card.latest ? `${label(POLICY_DECISION_LABELS, card.latest.decision)} · ${formatKst(card.latest.created_at)}` : '결정 기록 없음'}</dd>
				</div>
				<div>
					<dt>리뷰 AI 사용</dt>
					<dd data-testid={`km-policy-${card.question_id}-ai`}>{gateOff ? '사용 안 함 (지식 게이트 꺼짐)' : decided ? '활성 릴리스 포함 여부 확인 필요' : '사용 안 함 (결정 전)'}</dd>
				</div>
			</dl>
			{card.registration_hold ? (
				<KmNotice tone="warn" title="등록 보류 — 승인 범위와 미승인 범위가 섞여 있음">
					<p>
						<strong>승인됨:</strong> {card.registration_hold.approved}
					</p>
					<p>
						<strong>미해결:</strong> {card.registration_hold.unresolved}
					</p>
					<p>
						<strong>승인하지 않음:</strong> {card.registration_hold.not_approved}
					</p>
				</KmNotice>
			) : null}
			{card.latest?.decision_text ? <p className="km-muted">결정 내용: {card.latest.decision_text}</p> : null}
			<KmDetails>
				<p>이력 {fmt(card.history_count)}건</p>
				{card.registration_hold ? <p>보류 코드: {card.registration_hold.code}</p> : null}
			</KmDetails>
		</article>
	);
}

export function KnowledgeConflictsView({ policy, gateMode }: { policy: Resource<PolicyCardsResponse>; gateMode: string | null }): JSX.Element {
	const [showAll, setShowAll] = useState(false);
	const gateOff = gateMode !== 'ACTIVE';
	return (
		<KmSection
			title="충돌 및 예외"
			description="공식 가이드와 과거 사람 답글이 다르게 안내한 질문입니다. 결정 내용 확인과 등록은 '책임자 정책 결정'에서 합니다."
		>
			<KmResource resource={policy}>
				{(data) => {
					const focus = FOCUS_QUESTIONS.map((q) => data.cards.find((c) => c.question_id === q)).filter((c): c is PolicyCard => Boolean(c));
					const rest = data.cards.filter((c) => !FOCUS_QUESTIONS.includes(c.question_id));
					return (
						<>
							<p className="km-muted">
								정책 질문 {fmt(data.cards.length)}개 · 결정 대기 {fmt(data.pending_count)}개 · {fetchedAtText(policy)}
							</p>
							{gateOff ? (
								<KmNotice tone="warn" title="지식 게이트가 꺼져 있습니다">
									등록된 정책 결정이 있어도 현재 리뷰 AI 답글 생성에는 반영되지 않습니다.
								</KmNotice>
							) : null}
							<h4>주요 확인 질문</h4>
							<div className="km-policy-list">
								{focus.map((c) => (
									<PolicyCardView key={c.question_id} card={c} gateOff={gateOff} focus />
								))}
							</div>
							<KmSelectButton selected={showAll} onClick={() => setShowAll(!showAll)}>
								나머지 질문 {fmt(rest.length)}개 보기
							</KmSelectButton>
							{showAll ? (
								<div className="km-policy-list">
									{rest.map((c) => (
										<PolicyCardView key={c.question_id} card={c} gateOff={gateOff} focus={false} />
									))}
								</div>
							) : null}
							<KmDetails>
								<p>질문 자료 버전: {data.artifact_version}</p>
							</KmDetails>
						</>
					);
				}}
			</KmResource>
		</KmSection>
	);
}
