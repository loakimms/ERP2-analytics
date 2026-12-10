import axios from 'axios';
import React, { useCallback, useRef, useState } from 'react';
import { useMaybeAuth } from '../auth/AuthProvider';
import { authRetryGet, authRetryPost } from '../../shared/auth/authRetry';
import { KnowledgeCandidatesView } from './KnowledgeCandidatesView';
import { KnowledgeClaimApprovalView } from './KnowledgeClaimApprovalView';
import { KmErrorNotice, KmNotice, KmSelectButton } from './KnowledgeCommon';
import { KnowledgeConflictsView } from './KnowledgeConflictsView';
import { KnowledgeReleaseView } from './KnowledgeReleaseView';
import { KnowledgeReplyQuickReview } from './KnowledgeReplyQuickReview';
import { KnowledgeSimpleReviewView } from './KnowledgeSimpleReviewView';
import { KnowledgeStatusOverview } from './KnowledgeStatusOverview';
import { KnowledgeOverviewView } from './KnowledgeOverviewView';
import { KnowledgeWorkflowView } from './KnowledgeWorkflowView';
import { ReviewKnowledgeValidationPanel, type KnowledgePanelSection } from '../reviews/ReviewKnowledgeValidationPanel';
import {
	AiUsageStatus,
	ApplicabilityResponse,
	KNOWLEDGE_BASE,
	KnowledgeGet,
	KnowledgePermission,
	KnowledgePost,
	KnowledgeSummary,
	PolicyCardsResponse,
	useKnowledgeResource,
} from './knowledgeApi';
import './knowledge.css';

export const KNOWLEDGE_TABS = [
	{ id: 'status', label: '지식 현황' },
	{ id: 'candidates', label: '지식 후보' },
	{ id: 'review', label: '검토 및 승인' },
	{ id: 'conflicts', label: '충돌 및 예외' },
	{ id: 'release', label: '릴리스 및 AI 활용' },
] as const;

export type KnowledgeTabId = (typeof KNOWLEDGE_TABS)[number]['id'];

const REVIEW_MODES = [
	{ id: 'simple', label: '간편 검토' },
	{ id: 'claims', label: '주장별 승인' },
	{ id: 'replies', label: '답글 내용 검토' },
	{ id: 'applicability', label: '제품별 적용성' },
] as const;
export type ReviewMode = (typeof REVIEW_MODES)[number]['id'];

const CONFLICT_MODES = [
	{ id: 'overview', label: '충돌 요약' },
	{ id: 'policy', label: '책임자 정책 결정' },
] as const;
type ConflictMode = (typeof CONFLICT_MODES)[number]['id'];

type Props = {
	apiBaseUrl: string;
	initialTab?: KnowledgeTabId;
	/** opens the old step-by-step screen at start (tests of that screen) */
	initialLegacyOpen?: boolean;
	initialReviewMode?: ReviewMode;
	getOverride?: KnowledgeGet;
	postOverride?: KnowledgePost;
};

export function KnowledgeManagementView({ apiBaseUrl, initialTab, initialReviewMode = 'simple', getOverride, postOverride, initialLegacyOpen = false }: Props): JSX.Element {
	const auth = useMaybeAuth();
	const [advancedOpen, setAdvancedOpen] = useState(initialTab !== undefined);
	// the old step-by-step screen loads its own data; only when opened (Owner 2026-12-09: first screen was slow)
	const [legacyOpen, setLegacyOpen] = useState(initialLegacyOpen);
	const [tab, setTab] = useState<KnowledgeTabId>(initialTab ?? 'status');
	const [selectedId, setSelectedId] = useState<string | null>(null);
	const [reviewMode, setReviewMode] = useState<ReviewMode>(initialReviewMode);
	const [conflictMode, setConflictMode] = useState<ConflictMode>('overview');
	const [replyView, setReplyView] = useState<'quick' | 'detailed'>('quick');

	const authRef = useRef(auth);
	authRef.current = auth;
	const tokenGetter = useCallback(
		() => (authRef.current?.getIdToken ? (options?: { forceRefresh?: boolean }) => authRef.current!.getIdToken(options) : undefined),
		[],
	);
	const principal = auth?.user?.uid ?? null;
	const get = useCallback<KnowledgeGet>(
		async <T,>(url: string, config?: Record<string, any>) =>
			getOverride ? await getOverride<T>(url, config) : await authRetryGet<T>(axios, tokenGetter(), `${apiBaseUrl}${url}`, config),
		// The principal is a dependency so every resource refetches under the new identity after sign-in/out or a user switch.
		// eslint-disable-next-line react-hooks/exhaustive-deps
		[apiBaseUrl, tokenGetter, getOverride, principal],
	);
	const post = useCallback<KnowledgePost>(
		async <T,>(url: string, body: unknown) =>
			postOverride ? await postOverride<T>(url, body) : await authRetryPost<T>(axios, tokenGetter(), `${apiBaseUrl}${url}`, body),
		// eslint-disable-next-line react-hooks/exhaustive-deps
		[apiBaseUrl, tokenGetter, postOverride, principal],
	);
	const toRelative = useCallback((url: string) => (apiBaseUrl && url.startsWith(apiBaseUrl) ? url.slice(apiBaseUrl.length) : url), [apiBaseUrl]);
	const legacyGet = useCallback(async <T,>(url: string, config?: Record<string, any>) => await get<T>(toRelative(url), config), [get, toRelative]);
	const legacyPost = useCallback(async <T,>(url: string, body?: unknown) => await post<T>(toRelative(url), body), [post, toRelative]);
	const legacyPanel = (sections: KnowledgePanelSection[], knowledgeId?: string | null) => (
		<ReviewKnowledgeValidationPanel
			apiBaseUrl={apiBaseUrl}
			roleProtectedGet={legacyGet}
			roleProtectedPost={legacyPost}
			sections={sections}
			knowledgeId={knowledgeId}
		/>
	);

	const permission = useKnowledgeResource<KnowledgePermission>(get, `${KNOWLEDGE_BASE}/permission`);
	const allowed = permission.status === 'ok' && permission.data?.can_validate === true;
	const at = (url: string) => (allowed && advancedOpen ? url : null);
	const summary = useKnowledgeResource<KnowledgeSummary>(get, at(`${KNOWLEDGE_BASE}/summary`));
	const applicability = useKnowledgeResource<ApplicabilityResponse>(get, tab === 'status' ? at(`${KNOWLEDGE_BASE}/source-applicability`) : null);
	const policy = useKnowledgeResource<PolicyCardsResponse>(get, at(`${KNOWLEDGE_BASE}/policy-questions`));
	const aiUsage = useKnowledgeResource<AiUsageStatus>(get, at(`${KNOWLEDGE_BASE}/ai-usage-status`));
	const gateMode = aiUsage.data?.review_reply_generation?.knowledge_gate?.mode ?? null;

	const openReview = useCallback((id: string) => {
		setSelectedId(id);
		setReviewMode('replies');
		setReplyView('detailed');
		setTab('review');
	}, []);

	if (!allowed) {
		return (
			<div className="km-root">
				<header className="km-header">
					<div>
						<h2 className="km-title">지식 관리</h2>
					</div>
				</header>
				{permission.status === 'loading' ? (
					<KmNotice title="권한 확인 중" testId="km-permission-loading" />
				) : permission.status === 'error' && permission.error ? (
					<KmErrorNotice error={permission.error} onRetry={permission.reload} />
				) : (
					<KmNotice tone="warn" title="지식 관리자 전용 화면입니다" testId="km-permission-denied">
						미승인 주장, 상담 원문, 검토 이력은 운영 관리자(ops_admin) 이상만 볼 수 있습니다. 권한이 필요하면 관리자에게 역할 지정을 요청하세요.
					</KmNotice>
				)}
			</div>
		);
	}

	return (
		<div className="km-root">
			<header className="km-header">
				<div>
					<h2 className="km-title">지식 관리</h2>
					{/* 2026-12-10 reply knowledge excluded; archived subtitle: "충돌하는 지식만 확인하고, 나머지는 목록에서 바로 승인합니다." */}
					<p className="km-subtitle">답글·Q&amp;A·표준 사용법 앱에서 모은 지식과 그 상태를 봅니다.</p>
				</div>
			</header>
			{/* 2026-12-10: confirmed facts and decided topics first, reply lists folded below. Archived: <KnowledgeInboxView get={get} post={post} /> */}
			<KnowledgeOverviewView get={get} post={post} />
			<details className="km-advanced km-legacy-flow" data-testid="km-legacy-flow" open={legacyOpen} onToggle={(e) => setLegacyOpen(e.currentTarget.open)}>
				<summary>상세 검토 화면 (기존 단계별 검토)</summary>
				{legacyOpen ? <KnowledgeWorkflowView get={get} post={post} /> : null}
			</details>
			<details className="km-advanced" open={advancedOpen} onToggle={(e) => setAdvancedOpen(e.currentTarget.open)} data-testid="km-advanced">
				<summary>고급 관리 — 정책 결정·공식 가이드 적용성·답글 내용 검토·릴리스·기존 화면</summary>
				{advancedOpen ? advanced() : null}
			</details>
		</div>
	);

	function advanced(): JSX.Element {
		return (
			<div className="km-advanced-body">
				<header className="km-header">
					<div>
						<p className="km-subtitle">수자타 AI가 사용할 지식의 후보·검토·충돌·사용 상태를 단계별로 확인합니다.</p>
					</div>
					<div className="km-header-status" aria-label="현재 운영 상태">
						<span className={`km-pill${gateMode === 'ACTIVE' ? ' is-on' : ''}`}>
							지식 게이트 {gateMode === 'ACTIVE' ? '켜짐' : gateMode === 'OFF' ? '꺼짐' : gateMode ? '차단' : '확인 중'}
						</span>
						<span className="km-pill">판단 보조 모델(K6) {aiUsage.data ? (aiUsage.data.k6_runtime_connected ? '연결됨' : '운영 미연결') : '확인 중'}</span>
					</div>
				</header>
				<KmNotice tone="warn" title="주장별 승인 저장은 격리 테스트 환경에서만 동작">
					주장별 승인의 운영 저장은 차단되어 있고 릴리스 저장은 없습니다. 답글 내용 검토·제품별 적용성·책임자 정책 결정은 기존 저장 설정을 그대로 따르며, 각 화면에
					현재 저장 가능 여부가 표시됩니다. 어떤 기록도 리뷰 AI와 판단 보조 모델(K6)이 자동으로 사용하지 않습니다.
				</KmNotice>
				<nav className="km-tabs" aria-label="지식 관리 화면">
					{KNOWLEDGE_TABS.map((t) => (
						<KmSelectButton key={t.id} selected={tab === t.id} onClick={() => setTab(t.id)} ariaLabel={t.label}>
							{t.label}
						</KmSelectButton>
					))}
				</nav>
				<main className="km-body">
					{tab === 'status' ? <KnowledgeStatusOverview summary={summary} applicability={applicability} policy={policy} aiUsage={aiUsage} /> : null}
					{tab === 'candidates' ? <KnowledgeCandidatesView get={get} selectedId={selectedId} onOpenReview={openReview} /> : null}
					{tab === 'review' ? (
						<>
							<nav className="km-tabs" aria-label="검토 방식">
								{REVIEW_MODES.map((m) => (
									<KmSelectButton key={m.id} selected={reviewMode === m.id} onClick={() => setReviewMode(m.id)} ariaLabel={m.label}>
										{m.label}
									</KmSelectButton>
								))}
							</nav>
							{reviewMode === 'simple' ? <KnowledgeSimpleReviewView get={get} post={post} /> : null}
							{reviewMode === 'claims' ? <KnowledgeClaimApprovalView get={get} post={post} /> : null}
							{reviewMode === 'replies' ? (
								<nav className="km-tabs" aria-label="답글 검토 방식">
									<KmSelectButton selected={replyView === 'quick'} onClick={() => setReplyView('quick')} ariaLabel="간편 확인">
										간편 확인
									</KmSelectButton>
									<KmSelectButton selected={replyView === 'detailed'} onClick={() => setReplyView('detailed')} ariaLabel="상세 검토(기존 화면)">
										상세 검토(기존 화면)
									</KmSelectButton>
								</nav>
							) : null}
							{reviewMode === 'replies' && replyView === 'quick' ? <KnowledgeReplyQuickReview get={get} post={post} onOpenDetailed={openReview} /> : null}
							{reviewMode === 'replies' && replyView === 'detailed' ? (
								<>
									<KmNotice tone="info" title="답글 내용 검토 — 답글 전체에 대한 판단">
										<p>
											답글이 응대 참고로 적절한지 판단합니다(4개 문항 + 근거 메모). 답글 안의 항목별 사실 확인과 주장 사실 검증도 같은 화면에서 기록합니다. 이 기록은
											주장별 승인과 다른 종류의 판정이며, 서로 자동으로 바뀌지 않습니다.
										</p>
										{!selectedId ? (
											<button type="button" className="km-btn" onClick={() => setTab('candidates')}>
												지식 후보에서 답글 선택
											</button>
										) : null}
									</KmNotice>
									{legacyPanel(['summary', 'detail'], selectedId)}
								</>
							) : null}
							{reviewMode === 'applicability' ? (
								<>
									<KmNotice tone="info" title="제품별 적용성 — 공식 사용가이드 항목의 제품별 판단(Gate B)">
										공식 가이드 문장이 어떤 제품에 지금도 맞는지 기록합니다. 기록은 추가만 되며 삭제·수정되지 않습니다.
									</KmNotice>
									{legacyPanel(['applicability'])}
								</>
							) : null}
						</>
					) : null}
					{tab === 'conflicts' ? (
						<>
							<nav className="km-tabs" aria-label="충돌 화면">
								{CONFLICT_MODES.map((m) => (
									<KmSelectButton key={m.id} selected={conflictMode === m.id} onClick={() => setConflictMode(m.id)} ariaLabel={m.label}>
										{m.label}
									</KmSelectButton>
								))}
							</nav>
							{conflictMode === 'overview' ? <KnowledgeConflictsView policy={policy} gateMode={gateMode} /> : legacyPanel(['policy'])}
						</>
					) : null}
					{tab === 'release' ? (
						<>
							<KnowledgeReleaseView aiUsage={aiUsage} />
							{legacyPanel(['retrieval'])}
						</>
					) : null}
				</main>
			</div>
		);
	}
}

export default KnowledgeManagementView;
