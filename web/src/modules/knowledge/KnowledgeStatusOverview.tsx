import React from 'react';
import { KmBadge, KmBasis, KmErrorNotice, KmNotice, KmSection, MetricBasis, fetchedAtText } from './KnowledgeCommon';
import {
	AiUsageStatus,
	ApplicabilityResponse,
	CONTENT_VALIDATION_LABELS,
	ENTRY_STATE_LABELS,
	FACT_STATUS_LABELS,
	KnowledgeSummary,
	POLICY_STATE_LABELS,
	PolicyCardsResponse,
	Resource,
	fmt,
	label,
} from './knowledgeApi';

type Props = {
	summary: Resource<KnowledgeSummary>;
	applicability: Resource<ApplicabilityResponse>;
	policy: Resource<PolicyCardsResponse>;
	aiUsage: Resource<AiUsageStatus>;
};

type Value = { label: string; value: string; strong?: boolean };

function StageCard({
	step,
	title,
	values,
	basis,
	note,
	pending,
	resource,
}: {
	step: number;
	title: string;
	values?: Value[];
	basis: MetricBasis;
	note?: React.ReactNode;
	pending?: string;
	resource?: Resource<unknown>;
}) {
	let body: React.ReactNode;
	if (pending) {
		body = (
			<p className="km-stage-pending" data-testid={`km-stage-${step}-pending`}>
				{pending}
			</p>
		);
	} else if (resource?.status === 'error' && resource.error) {
		body = <KmErrorNotice error={resource.error} />;
	} else if (resource?.status === 'loading') {
		body = <p className="km-muted">불러오는 중…</p>;
	} else {
		body = (
			<ul className="km-stage-values">
				{(values || []).map((v) => (
					<li key={v.label} className={v.strong ? 'is-strong' : undefined}>
						<span className="km-stage-value-label">{v.label}</span>
						<span className="km-stage-value">{v.value}</span>
					</li>
				))}
			</ul>
		);
	}
	return (
		<article className="km-stage" aria-label={`${step}단계 ${title}`} data-testid={`km-stage-${step}`}>
			<header className="km-stage-head">
				<span className="km-stage-step">{step}단계</span>
				<h4>{title}</h4>
			</header>
			{body}
			{note ? <div className="km-stage-note">{note}</div> : null}
			<KmBasis basis={basis} />
		</article>
	);
}

const counts = (map: Record<string, number> | undefined, labels: Record<string, string>, unit: string): Value[] =>
	Object.entries(map || {}).map(([k, n]) => ({ label: label(labels, k), value: `${fmt(n)}${unit}` }));

export function KnowledgeStatusOverview({ summary, applicability, policy, aiUsage }: Props): JSX.Element {
	const s = summary.data;
	const a = applicability.data?.summary;
	const p = policy.data;
	const rg = aiUsage.data?.review_reply_generation;
	const g = rg?.knowledge_gate && rg.past_reply_examples ? rg : undefined;
	const sumAt = fetchedAtText(summary);
	const gateMode = g?.knowledge_gate.mode;

	return (
		<KmSection
			title="지식 현황"
			description="각 단계는 서로 다른 대상과 단위를 셉니다. 단계별 숫자를 더하거나 비교해 '완성된 지식 수'로 해석하지 마세요."
		>
			<KmNotice tone="warn" title="지식사전은 아직 완성되지 않았습니다">
				주장 단위 승인과 AI 사용 릴리스 저장 기능이 아직 없습니다. 아래 숫자는 현재 기록된 상태를 단계별로 보여줄 뿐입니다.
			</KmNotice>
			<div className="km-stage-grid">
				<StageCard
					step={1}
					title="원천 답글"
					resource={summary}
					values={
						s
							? [
									{ label: '수집된 판매자 답글', value: `${fmt(s.total)}개`, strong: true },
									{ label: '그중 유효 답글', value: `${fmt(s.valid)}개` },
									{ label: '그중 무효 답글', value: `${fmt(s.invalid)}개` },
								]
							: []
					}
					basis={{ source: '답글 지식 요약 조회', observedAt: sumAt, unit: '판매자 답글 1건', condition: '수집된 답글 전체. 유효·무효는 답글 무결성 판정 기준' }}
				/>
				<StageCard
					step={2}
					title="지식 추출 후보"
					resource={summary}
					values={
						s
							? [
									{ label: '전문 안내가 추출된 답글', value: `${fmt(s.use_authority_scope_total)}개`, strong: true },
									{ label: '추출된 안내 문장 항목', value: `${fmt(s.unit_fact_scope_units)}개` },
								]
							: []
					}
					note="답글 수와 문장 항목 수는 단위가 다릅니다. 한 답글에서 여러 문장 항목이 나올 수 있습니다."
					basis={{
						source: '답글 지식 요약 조회',
						observedAt: sumAt,
						unit: '답글 1건 / 안내 문장 항목 1개',
						condition: '사람 참고 등급 답글 중 전문 안내 문장이 자동 추출된 것 (추출 규칙 버전은 상세 정보)',
					}}
				/>
				<StageCard
					step={3}
					title="자동 검증 (주장 단위 분석)"
					pending="집계 기능 준비 중"
					note="주장 단위 자동 분석은 답글을 하나씩 열 때만 계산됩니다(검토 및 승인 화면). 전체 집계 기능은 아직 없습니다."
					basis={{ source: '답글별 주장 분석 조회', observedAt: '-', unit: '주장 1개', condition: '전체 집계 미구현' }}
				/>
				<StageCard
					step={4}
					title="관리자 답글 검토 결과"
					resource={summary}
					values={
						s
							? [
									...counts(s.content_validation_of_human_reference_tiers, CONTENT_VALIDATION_LABELS, '개'),
									{ label: '응대 참고 자격 (승인·현재 유효·원문 일치)', value: `${fmt(s.reply_reference_eligible)}개`, strong: true },
								]
							: []
					}
					note={
						<>
							<strong>답글 전체에 대한 승인</strong>입니다. 답글 안의 각 주장·제품·조건을 승인한 것이 아닙니다.
						</>
					}
					basis={{
						source: '답글 지식 요약 조회',
						observedAt: sumAt,
						unit: '답글 1건',
						condition: '사람 참고 등급 답글의 최신 관리자 검토 상태. 응대 참고 자격은 승인 + 현재 유효 + 원문 해시 일치 + 재검토 불필요',
					}}
				/>
				<StageCard
					step={5}
					title="항목별 공식 근거 확인"
					resource={summary}
					values={s ? counts(s.unit_fact_status_counts, FACT_STATUS_LABELS, '개') : []}
					basis={{ source: '답글 지식 요약 조회', observedAt: sumAt, unit: '안내 문장 항목 1개', condition: '항목별 최신 사실 확인 기록 기준 (기록 없으면 사실 확인 전)' }}
				/>
				<StageCard
					step={6}
					title="사장님 승인 지식 (주장 단위)"
					pending="집계 기능 준비 중"
					note="주장 단위 승인 저장소가 아직 없습니다(다음 단계 개발 대상). 답글 승인 수를 이 값으로 대신 쓰지 않습니다."
					basis={{ source: '해당 없음 (미구현)', observedAt: '-', unit: '주장 1개 × 제품·조건', condition: '저장 기능 미구현' }}
				/>
				<StageCard
					step={7}
					title="제품·조건 적용 승인 (공식 가이드)"
					resource={applicability}
					values={
						a
							? [
									...counts(a.by_entry_state, ENTRY_STATE_LABELS, '개'),
									{ label: '현재 적용 가능한 가이드 항목', value: `${fmt(a.usable_entries)}개`, strong: true },
								]
							: []
					}
					basis={{
						source: '공식 가이드 제품 적용 조회',
						observedAt: fetchedAtText(applicability),
						unit: '공식 가이드 항목 1개',
						condition: `등록된 가이드 항목 ${a ? fmt(a.total) : '-'}개의 최신 적용 기록 상태`,
					}}
				/>
				<StageCard
					step={8}
					title="정책 결정 (가이드·답글 충돌)"
					resource={policy}
					values={
						p
							? [
									{ label: '정책 질문', value: `${fmt(p.cards.length)}개`, strong: true },
									...counts(p.counts, POLICY_STATE_LABELS, '개'),
								]
							: []
					}
					basis={{ source: '정책 질문 조회', observedAt: fetchedAtText(policy), unit: '정책 질문 1개', condition: '질문별 최신 결정 상태' }}
				/>
				<StageCard
					step={9}
					title="AI 사용 가능 릴리스"
					resource={aiUsage}
					values={
						g
							? [
									{
										label: '지식 게이트',
										value: gateMode === 'OFF' ? '꺼짐 (활성 릴리스 없음)' : gateMode === 'ACTIVE' ? `켜짐 · ${g.knowledge_gate.release_id || '-'}` : '차단 상태',
										strong: true,
									},
								]
							: []
					}
					note={gateMode === 'OFF' ? '게이트가 꺼져 있으므로 등록된 결정이 있어도 리뷰 AI가 사용하는 지식으로 보지 않습니다.' : undefined}
					basis={{ source: '리뷰 AI 지식 사용 상태 조회', observedAt: fetchedAtText(aiUsage), unit: '실행 중인 서버 1개', condition: '서버의 지식 게이트 설정과 릴리스 파일 검증 결과' }}
				/>
				<StageCard
					step={10}
					title="실제 리뷰 AI 사용"
					resource={aiUsage}
					values={
						g
							? [
									{ label: '공식 가이드', value: g.official_guide_units === 'AS_LOADED' ? '원본 그대로 사용' : g.official_guide_units === 'RELEASE_FILTERED' ? '릴리스 기준으로 걸러 사용' : '생성 차단' },
									{ label: '제품 적용·정책 결정 기록', value: g.applicability_and_policy_records_applied ? '반영' : '반영 안 함' },
									{ label: '과거 사람 답글', value: `말투·응대 예시로 최대 ${g.past_reply_examples.max_examples}개` },
									{ label: '판단 보조 모델(K6)', value: aiUsage.data?.k6_runtime_connected ? '연결됨' : '연결 안 됨' },
								]
							: []
					}
					note={
						g && !g.past_reply_examples.content_approval_required ? (
							<>
								<KmBadge tone="warn">주의</KmBadge> 과거 사람 답글 예시는 관리자 승인 전 답글도 선택될 수 있습니다. 제외·현재 무효로 처리된 답글만 빠지고, 승인된 답글은 선택 순위가 높아집니다.
							</>
						) : undefined
					}
					basis={{ source: '리뷰 AI 지식 사용 상태 조회', observedAt: fetchedAtText(aiUsage), unit: '실행 중인 서버 1개', condition: '답글 생성 코드가 실제로 쓰는 설정값' }}
				/>
			</div>
		</KmSection>
	);
}
