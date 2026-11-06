import React from 'react';
import { KmBadge, KmDetails, KmDisabledAction, KmNotice, KmResource, KmSection, fetchedAtText } from './KnowledgeCommon';
import { AUTHORSHIP_LABELS, AiUsageStatus, CONTENT_VALIDATION_LABELS, Resource, formatKst, label } from './knowledgeApi';

const GATE_TEXT: Record<string, string> = { OFF: '꺼짐', ACTIVE: '켜짐', FAIL_CLOSED: '차단 (릴리스 검증 실패)' };
const GUIDE_TEXT: Record<string, string> = {
	AS_LOADED: '공식 가이드를 원본 그대로 사용 (릴리스로 거르지 않음)',
	RELEASE_FILTERED: '활성 릴리스에 포함된 가이드 항목만 사용',
	GENERATION_BLOCKED: '답글 생성 차단',
};

function Row({ name, value, tone }: { name: string; value: React.ReactNode; tone?: 'ok' | 'warn' | 'off' | 'neutral' }) {
	return (
		<tr>
			<th scope="row">{name}</th>
			<td>{tone ? <KmBadge tone={tone}>{value}</KmBadge> : value}</td>
		</tr>
	);
}

export function KnowledgeReleaseView({ aiUsage }: { aiUsage: Resource<AiUsageStatus> }): JSX.Element {
	return (
		<KmSection
			title="릴리스 및 AI 활용"
			description="리뷰 AI 답글 생성이 지금 실제로 무엇을 사용하는지 서버 설정 기준으로 보여줍니다. 승인된 지식이 있다고 해서 AI가 사용 중이라는 뜻은 아닙니다."
		>
			<KmResource resource={aiUsage}>
				{(s) => {
					const g = s?.review_reply_generation;
					const ex = g?.past_reply_examples;
					if (!g?.knowledge_gate || !ex) {
						return (
							<KmNotice tone="warn" title="AI 사용 현황 없음 · 측정 불가" testId="km-release-unavailable">
								서버 응답에 리뷰 AI 지식 사용 정보가 없어 표시하지 않았습니다. 사용 중이 아니라고 간주하지 말고 서버 버전을 확인하세요.
							</KmNotice>
						);
					}
					return (
						<>
							<p className="km-muted">
								서버 확인 시각 {formatKst(s.observed_at)} · {fetchedAtText(aiUsage)}
							</p>
							<table className="km-table km-table-kv" aria-label="리뷰 AI 지식 사용 상태">
								<tbody>
									<Row name="지식 게이트 (K5)" value={GATE_TEXT[g.knowledge_gate.mode] || g.knowledge_gate.mode} tone={g.knowledge_gate.mode === 'ACTIVE' ? 'ok' : 'off'} />
									<Row name="활성 지식 릴리스" value={g.knowledge_gate.release_id || '없음'} />
									<Row name="공식 가이드 사용 방식" value={GUIDE_TEXT[g.official_guide_units] || g.official_guide_units} />
									<Row
										name="제품 적용 기록 · 정책 결정 (K1·K2)"
										value={g.applicability_and_policy_records_applied ? '답글 생성에 반영' : '답글 생성에 반영하지 않음'}
										tone={g.applicability_and_policy_records_applied ? 'ok' : 'off'}
									/>
									<Row
										name="과거 사람 답글"
										value={`말투·응대 예시로 최대 ${ex.max_examples}개 (${(ex.authorship ?? []).map((a) => label(AUTHORSHIP_LABELS, a)).join(', ')})`}
									/>
									<Row
										name="과거 답글 승인 필요 여부"
										value={ex.content_approval_required ? '승인된 답글만 사용' : '승인 전 답글도 사용될 수 있음'}
										tone={ex.content_approval_required ? 'ok' : 'warn'}
									/>
									<Row
										name="예시에서 빠지는 답글"
										value={(ex.excluded_content_validation ?? []).map((c) => label(CONTENT_VALIDATION_LABELS, c)).join(', ') + ' 처리된 답글'}
									/>
									<Row name="판단 보조 모델 (K6)" value={s.k6_runtime_connected ? '운영 연결됨' : '운영 연결 안 됨'} tone={s.k6_runtime_connected ? 'ok' : 'off'} />
									<Row name="정책 결정 저장소" value={s.policy_store_configured ? '구성됨' : '정책 데이터 미구성'} tone={s.policy_store_configured ? 'neutral' : 'warn'} />
								</tbody>
							</table>
							{!ex.content_approval_required ? (
								<KmNotice tone="warn" title="확인 필요: 미승인 과거 답글이 예시로 쓰일 수 있음">
									답글 생성은 관리자 승인 전인 사람 작성(추정) 답글도 말투·응대 예시로 넣을 수 있습니다. 제외·현재 무효로 처리된 답글만 빠집니다.
									{ex.approved_reply_ranking_boost ? ' 승인된 답글은 선택 순위만 높아집니다.' : ''} 이 동작은 이번 화면 개편에서 바꾸지 않았습니다.
								</KmNotice>
							) : null}
							<h4>지식 릴리스 관리</h4>
							<KmDisabledAction label="새 릴리스 만들기" reason="릴리스 저장 기능 준비 중입니다. 지식 게이트 활성화는 별도 승인 대상입니다." />
							<KmDisabledAction label="릴리스 활성화" reason="이 화면에서는 활성화할 수 없습니다." />
							<KmDetails>
								<p>게이트 사유 코드: {g.knowledge_gate.reason || '-'}</p>
								<p>가이드 사용 코드: {g.official_guide_units}</p>
								<p>예시 역할 코드: {ex.role}</p>
							</KmDetails>
						</>
					);
				}}
			</KmResource>
		</KmSection>
	);
}
