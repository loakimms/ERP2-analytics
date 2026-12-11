import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { SalesDateRangeControls } from '../sales/SalesDateRangeControls';
import { useMaybeAuth } from '../auth/AuthProvider';
import {
	buildReviewAnalysisPath,
	readInitialReviewManagementNavigationQuery,
} from '../../shared/navigation/analyticsNavigation';
import {
	isTransientPollingError,
	normalizeReviewRatingFilterValue,
	replyCollectStatusClassName,
	replyStatusClassName,
	replyStatusDescription,
} from '../../shared/domain/analyticsDomain';
import {
	labelReviewStyleControl,
	normalizeReviewReplyActionError,
} from '../../shared/presentation/reviewReplyPresentation';
import {
	decodeJwtPayload,
	normalizeAnalyticsRolesFromClaims,
} from '../../shared/auth/authClaims';
import { authRetryGet, authRetryPost } from '../../shared/auth/authRetry';
import { formatDateYmdLabel, truncateDisplayText } from '../../shared/utils/dateText';
import {
	defaultReviewAnalysisDateRange,
	loadStoredReviewAnalysisDateRange,
	storeReviewAnalysisDateRange,
} from '../../shared/utils/reviewDateRange';
import { serializeQueryParams } from '../../shared/url/query';
import { buildErp2ClientIpHeaders, discoverNasHostCdpIp } from '../layout/hostCdpClient';
import './reviewWorkbench.css';
import { describeReviewHoldReasons } from './reviewHoldReasons';
import { HOST_AGENT_ORIGIN } from '../hostAgentConfig';

type TrackedKeywordRow = {
	id: number;
	product_url: string | null;
	keyword: string;
};

type TrackedProductOption = {
	productUrl: string;
	productTitle?: string | null;
	keywords: string[];
};

type ReviewReplyStylePresetItem = {
	level: number;
	id: string;
	name: string;
	summary: string;
	controls: Record<string, number>;
};

type ReviewReplyStyleFieldRecommendation = {
	id: string;
	label: string;
	description: string;
	why: string;
};

type ReviewReplyStylePresetRecommendationResponse = {
	ok: boolean;
	product_url: string | null;
	corpus_examples: number;
	recommended_fields: ReviewReplyStyleFieldRecommendation[];
	presets: ReviewReplyStylePresetItem[];
};

type ReviewReplyStyleCorpusSummaryResponse = {
	ok: boolean;
	product_url?: string | null;
	total_examples: number;
	source_counts: Record<string, number>;
	review_type_counts: Record<string, number>;
	duplicate_examples: number;
	product_count: number;
};

type ReviewWorkbenchItem = {
	review_key: string;
	product_url: string;
	product_title?: string | null;
	review_written_at?: string | null;
	collected_at?: string | null;
	rating?: number | null;
	option_text?: string | null;
	review_text: string;
	reviewer_masked_id?: string | null;
	reply_text?: string | null;
	reply_written_at?: string | null;
	reply_exists_flag?: boolean;
	reply_collect_status?: string | null;
	reply_status: string;
	reply_status_label: string;
	draft_id?: string | null;
	draft_status?: string | null;
	draft_text?: string | null;
	can_copy: boolean;
	style_level?: number | null;
	style_preset_id?: string | null;
	style_preset_name?: string | null;
	style_controls: Record<string, number>;
	rejection_comment?: string | null;
	rejection_problem_summary?: string | null;
	rejection_analysis?: Record<string, any>;
	ai_review_verdict?: string | null;
	ai_review_reason?: string | null;
	ai_review_codes?: string[];
	ai_review_needs_admin_review?: boolean;
	review_hold_reasons?: string[];
	can_rewrite_from_rejection?: boolean;
	has_rejection_history?: boolean;
	rejection_history_count?: number;
	workflow_stage?: ReviewWorkflowStage;
	posted_source?: 'erp2' | 'existing' | null;
};

type ReviewWorkbenchResponse = {
	ok: boolean;
	date_from?: string | null;
	date_to?: string | null;
	product_url?: string | null;
	dashboard: {
		total_reviews: number;
		new_reviews: number;
		completed_count: number;
		enrichment_target_count: number;
		unreplied_count: number;
		draft_pending_count: number;
		approved_count: number;
		rejected_count: number;
		rejection_history_count: number;
		unwritten_count?: number;
		rewrite_needed_count?: number;
		ai_review_waiting_count?: number;
		ai_review_hold_count?: number;
		approval_waiting_count?: number;
		posted_count?: number;
		posted_erp2_count?: number;
		posted_existing_count?: number;
		posted_enrichment_count?: number;
	};
	items: ReviewWorkbenchItem[];
};

type ReviewReplyDraftBatchGenerateResponse = {
	ok: boolean;
	requested: number;
	processed: number;
	generated: number;
	reused: number;
	skipped_replied: number;
	skipped_existing: number;
	exhausted?: boolean;
	items: Array<{ draft_id: string; review_key: string }>;
};

type ReviewReplyDraftListItem = {
	draft_id: string;
	review_key: string;
	status: string;
	draft_text: string;
	model_name?: string | null;
	prompt_version?: string | null;
	error_message?: string | null;
	generated_at?: string | null;
	product_url: string;
	review_written_at?: string | null;
	review_text: string;
	option_text?: string | null;
	rating?: number | null;
	reviewer_masked_id?: string | null;
	reply_text?: string | null;
	review_type?: string | null;
	style_profile_source?: string | null;
	style_examples_count?: number;
	style_similarity_score?: number | null;
	style_level?: number | null;
	style_preset_id?: string | null;
	style_preset_name?: string | null;
	style_controls: Record<string, number>;
	rejection_comment?: string | null;
	rejection_problem_summary?: string | null;
	rejection_analysis?: Record<string, any>;
	ai_review_verdict?: string | null;
	ai_review_reason?: string | null;
	ai_review_codes?: string[];
	ai_review_needs_admin_review?: boolean;
};

type ReviewCollectTrackedResponse = {
	total_targets: number;
	processed_targets: number;
	date_from?: string | null;
	date_to?: string | null;
	fetched: number;
	saved_reviews: number;
	saved_replies: number;
	skipped: number;
	items: Array<{
		product_url: string;
		product_title?: string | null;
		status: string;
		status_label: string;
		fetched: number;
		saved_reviews: number;
		saved_replies: number;
		skipped: number;
		detail?: string | null;
	}>;
};

type ReviewImportSmartstoreResponse = {
	ok: boolean;
	filename: string;
	processed_rows: number;
	saved_reviews: number;
	saved_replies: number;
	reply_exists_rows: number;
	reply_backfill_targets: number;
	matched_products?: number;
	unmatched_products?: number;
	imported_date_from?: string | null;
	imported_date_to?: string | null;
	detail?: string | null;
};

type ReviewReplyBackfillResponse = {
	ok: boolean;
	requested: number;
	processed: number;
	collected: number;
	failed: number;
	skipped: number;
	items: Array<{
		review_key: string;
		review_id_original?: string | null;
		product_title?: string | null;
		status: string;
		detail?: string | null;
		reply_written_at?: string | null;
	}>;
	detail?: string | null;
};

type ReviewReplyBackfillJobResponse = {
	ok: boolean;
	scheduled: boolean;
	job_id?: string | null;
	status: string;
	pending_targets: number;
	processed: number;
	collected: number;
	failed: number;
	skipped: number;
	detail?: string | null;
	started_at?: string | null;
	finished_at?: string | null;
};

type ReviewReplyDraftSubmitResponse = {
	ok: boolean;
	draft_id: string;
	review_key: string;
	status: string;
	result_type?: string | null;
	detail?: string | null;
	reply_written_at?: string | null;
};

type ReviewReplyDraftResponse = {
	ok: boolean;
	review_key: string;
	draft_id: string;
	status: string;
	draft_text: string;
	model_name?: string | null;
	prompt_version?: string | null;
	generated_now: boolean;
	review_text?: string | null;
	reply_text?: string | null;
	error_message?: string | null;
	generated_at?: string | null;
	style_level?: number | null;
	style_preset_id?: string | null;
	style_preset_name?: string | null;
	style_controls: Record<string, number>;
	rejection_comment?: string | null;
	rejection_problem_summary?: string | null;
	rejection_analysis?: Record<string, any>;
};

type ReviewReplyDraftStatusUpdateResponse = {
	ok: boolean;
	draft_id: string;
	review_key: string;
	status: string;
	rejection_comment?: string | null;
	rejection_problem_summary?: string | null;
	rejection_analysis?: Record<string, any>;
};

type ReviewReplyDraftBulkSubmitJobResponse = {
	ok: boolean;
	scheduled: boolean;
	job_id?: string | null;
	status: string;
	pending_targets: number;
	processed: number;
	succeeded: number;
	held?: number;
	failed: number;
	skipped: number;
	existing_reply_completed?: number;
	existing_reply_enrichment?: number;
	terminal_completed?: number;
	cancel_requested: boolean;
	detail?: string | null;
	started_at?: string | null;
	finished_at?: string | null;
};

const REPLY_MODEL_OPTIONS = [
	{ value: 'gpt-4o-mini', label: 'gpt-4o-mini', note: '비용이 낮고 빠른 생성용(이전 기본값)' },
	{ value: 'gpt-4o', label: 'gpt-4o', note: '품질과 속도의 균형이 필요한 답글 생성용' },
	{ value: 'gpt-5.4-mini', label: 'gpt-5.4-mini', note: 'GPT-5 계열의 경량 모델' },
	{ value: 'gpt-5.4', label: 'gpt-5.4', note: '권장 기본값, 고객 의도와 제품 지식 반영이 정교한 답글 생성용' },
	{ value: 'gpt-5.5', label: 'gpt-5.5', note: '현재 계정에서 조회된 고성능 GPT 모델' },
];
// The reply model is one shared setting stored in the daily auto-draft task config.
const REPLY_MODEL_SETTING_TASK_ID = 'review_reply_daily_draft';
const KNOWLEDGE_MANAGEMENT_PATH = '/analytics/sujata-ai/knowledge';

const ReviewKnowledgeValidationPanel = React.lazy(() =>
	import('./ReviewKnowledgeValidationPanel').then((m) => ({ default: m.ReviewKnowledgeValidationPanel })),
);

type ReviewWorkArea = 'status' | 'work' | 'settings' | 'history';
const REVIEW_WORK_AREAS: { id: ReviewWorkArea; label: string }[] = [
	{ id: 'status', label: '리뷰 현황' },
	{ id: 'work', label: '리뷰 작업' },
	{ id: 'settings', label: 'AI 답글 설정' },
	{ id: 'history', label: '작업 이력' },
];

const STYLE_CONTROL_IDS = [
	'greeting_density',
	'gratitude_intensity',
	'empathy_intensity',
	'detail_depth',
	'closing_strength',
] as const;

type Props = {
	apiBaseUrl: string;
	onNavigate?: (path: string) => void;
};

type ReviewWorkflowStage = 'unwritten' | 'ai_review_waiting' | 'ai_review_hold' | 'approval_waiting' | 'approved' | 'posted';
type ReviewStatusFilter =
	| 'all'
	| 'new'
	| 'pending'
	| 'approved'
	| 'enrichment_target'
	| 'completed'
	| 'rejected'
	| 'seller_recheck'
	| ReviewWorkflowStage;
type ReviewRatingFilter = '1' | '2' | '3' | '4' | '5';
type ReviewReplyBulkStage = 'generate' | 'ai_review' | 'ai_recheck' | 'approve' | 'reject' | 'seller_recheck' | 'submit' | 'backfill';

type ReviewCollectStatusItem = ReviewCollectTrackedResponse['items'][number];

type ReviewReplyBulkStagePreviewResponse = {
	ok: boolean;
	filtered_total: number;
	filter_summary?: string | null;
	generate_count: number;
	ai_review_count: number;
	ai_recheck_count?: number;
	approve_count: number;
	reject_count: number;
	submit_count: number;
	backfill_count: number;
	seller_recheck_count?: number;
};

type ReviewReplyBulkStageJobResponse = {
	ok: boolean;
	scheduled: boolean;
	job_id?: string | null;
	stage?: ReviewReplyBulkStage | null;
	stage_label?: string | null;
	status: string;
	filtered_total: number;
	pending_targets: number;
	processed: number;
	succeeded: number;
	held?: number;
	failed: number;
	skipped: number;
	existing_reply_completed?: number;
	existing_reply_enrichment?: number;
	terminal_completed?: number;
	cancel_requested?: boolean;
	detail?: string | null;
	started_at?: string | null;
	finished_at?: string | null;
};

const REVIEW_ANALYSIS_RATINGS: ReviewRatingFilter[] = ['5', '4', '3', '2', '1'];
const REVIEW_REPLY_BULK_STAGE_LABELS: Record<ReviewReplyBulkStage, string> = {
	generate: '미작성 초안 생성',
	ai_review: 'AI 검증',
	ai_recheck: 'AI 보류/불가 재검증',
	approve: '승인대기 일괄 승인',
	reject: '검토대기 일괄 반려',
	seller_recheck: '게시 전 판매자센터 재확인',
	submit: '승인 답글 자동 게시',
	backfill: '답글 본문 보강',
};
const REVIEW_REPLY_BULK_STAGE_DESCRIPTIONS: Partial<Record<ReviewReplyBulkStage, string>> = {
	seller_recheck:
		'승인 완료 → (게시 전 판매자센터 재확인) → 게시: 승인됐지만 판매자센터에 기존 답글이 있는지 아직 확인하지 않은 리뷰입니다. 중복 게시를 막기 위한 확인이며, 실행 전에는 확인 완료로 표시하지 않습니다.',
	submit:
		'승인 완료된 답글을 판매자센터에 게시합니다. 리뷰마다 게시 직전에 판매자센터 기존 답글을 확인해, 이미 답글이 있으면 게시하지 않고 확인에 실패하면 게시하지 않습니다. 별도 재확인 단계를 먼저 실행할 필요는 없습니다.',
	backfill:
		'관리자 예외 처리: 판매자센터에 기존 답글이 있는 것은 확인했지만 ERP2가 답글 본문을 확보하지 못한 리뷰입니다. 일반 AI 답글 생성·게시 과정에는 포함되지 않습니다.',
};
const REVIEW_WORKFLOW_STAGE_DESCRIPTIONS: Record<ReviewWorkflowStage, string> = {
	unwritten: '미작성: 사용할 답글 초안이 없는 리뷰입니다. 관리자가 반려한 초안(재작성 필요)도 여기에 포함됩니다.',
	ai_review_waiting: 'AI 검증 대기: 초안은 있지만 현재 본문에 대한 AI 검증 결과가 없습니다.',
	ai_review_hold: 'AI 보류/불가: 현재 AI 검증이 HOLD 또는 응답 불가인 초안입니다. 재검증하거나 관리자가 검토합니다.',
	approval_waiting: '승인 대기: AI 검증을 통과(PASS)하고 관리자 승인을 기다리는 초안입니다.',
	approved: '승인 완료: 승인됐지만 판매자센터 게시가 아직 확인되지 않은 답글입니다.',
	posted: '게시 완료: 판매자센터에 답글이 실제로 있는 리뷰입니다. ERP2 게시와 기존 답글을 구분해 표시합니다.',
};

// The DB intermittently fails large reads with a transient shared-memory error; read-only GETs retry once.
async function getReadOnlyWithRetry(url: string, config?: Parameters<typeof axios.get>[1]) {
	try {
		return await axios.get(url, config);
	} catch (error: any) {
		const status = Number(error?.response?.status || 0);
		if (status > 0 && status < 500) throw error;
		await new Promise((resolve) => setTimeout(resolve, 800));
		return axios.get(url, config);
	}
}

type LatestReviewCollect = {
	status?: string | null;
	started_at?: string | null;
	finished_at?: string | null;
	rows_written?: number | null;
};

function formatCollectTime(value?: string | null): string {
	const date = value ? new Date(value) : null;
	if (!date || Number.isNaN(date.getTime())) return '-';
	const pad = (n: number) => String(n).padStart(2, '0');
	return `${date.getMonth() + 1}/${date.getDate()} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function navigateToReviewAnalysisPath(path: string): void {
	window.location.assign(path);
}

function preserveWindowScroll(action: () => void): void {
	const left = window.scrollX;
	const top = window.scrollY;
	action();
	window.requestAnimationFrame(() => {
		window.scrollTo({ left, top, behavior: 'auto' });
	});
}

const BULK_JOB_POLL_INTERVAL_MS = 1500;
const BULK_JOB_POLL_TIMEOUT_MS = 30 * 60 * 1000;

function getNasApiHost(apiBaseUrl: string): string | null {
	try {
		const host = new URL(apiBaseUrl, window.location.origin).hostname;
		if (!host || host === 'localhost' || host === '127.0.0.1') return null;
		return host;
	} catch {
		return null;
	}
}

async function buildReplyHostCdpRequestConfig(apiBaseUrl: string): Promise<{ headers?: Record<string, string> }> {
	const nasHost = getNasApiHost(apiBaseUrl);
	if (!nasHost) return {};
	const ip = await discoverNasHostCdpIp({
		nasHost,
		requestLocalAgent: async () => {
			try {
				const res = await axios.get(`${HOST_AGENT_ORIGIN}/network-info`, { timeout: 1500 });
				return String(res?.data?.primaryIp || '').trim() || null;
			} catch {
				return null;
			}
		},
		request: async (cidr?: string) => {
			const res = await axios.get(`${apiBaseUrl}/search-rank/page-metrics/discover-host-cdp`, {
				params: cidr ? { cidr } : undefined,
				timeout: 12_000,
			});
			return res.data as any;
		},
	});
	return { headers: buildErp2ClientIpHeaders(ip) };
}

async function buildReplyBackfillRequestConfig(apiBaseUrl: string): Promise<{ headers?: Record<string, string> }> {
	return buildReplyHostCdpRequestConfig(apiBaseUrl);
}

function formatExistingReplySyncSummary(
	existingReplyCompleted?: number,
	existingReplyEnrichment?: number,
	terminalCompleted?: number,
	succeeded?: number,
): string {
	const completed = Number(existingReplyCompleted || 0);
	const enrichment = Number(existingReplyEnrichment || 0);
	const terminal = Number(terminalCompleted || 0);
	const parts: string[] = [];
	if (completed > 0) parts.push(`기존 답글 자동 완료 ${completed}건`);
	if (enrichment > 0) parts.push(`기존 답글 보강 전이 ${enrichment}건`);
	if (terminal > 0) parts.push(`삭제·블라인드 리뷰 완료 ${terminal}건`);
	if (parts.length && succeeded !== undefined) {
		parts.unshift(`답글 게시 ${Math.max(Number(succeeded || 0) - completed - enrichment - terminal, 0)}건`);
	}
	return parts.join(', ');
}

function formatBulkSubmitActionMessage(data: ReviewReplyDraftBulkSubmitJobResponse): string {
	const base = `승인 답글 자동 게시 완료: 성공 ${data.succeeded}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`;
	const extra = formatExistingReplySyncSummary(data.existing_reply_completed, data.existing_reply_enrichment, data.terminal_completed, data.succeeded);
	return extra ? `${base} (${extra})` : base;
}

function formatBulkStageActionMessage(data: ReviewReplyBulkStageJobResponse): string {
	const label = String(data.stage_label || (data.stage ? REVIEW_REPLY_BULK_STAGE_LABELS[data.stage] : '일괄 단계 작업'));
	const base = data.stage === 'ai_review' || data.stage === 'ai_recheck'
		? `${label} 완료(이번 작업 누적): 통과 ${data.succeeded}건, 보류 ${Number(data.held || 0)}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`
		: `${label} 완료: 성공 ${data.succeeded}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`;
	const extra = formatExistingReplySyncSummary(data.existing_reply_completed, data.existing_reply_enrichment, data.terminal_completed, data.succeeded);
	return extra ? `${base} (${extra})` : base;
}

function formatBulkStageProgressMessage(label: string, data: ReviewReplyBulkStageJobResponse, stateLabel: string): string {
	if (data.stage === 'ai_review' || data.stage === 'ai_recheck') {
		return `${label} ${stateLabel}: 처리 ${data.processed}건, 통과 ${data.succeeded}건, 보류 ${Number(data.held || 0)}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`;
	}
	return `${label} ${stateLabel}: 처리 ${data.processed}건, 성공 ${data.succeeded}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`;
}


/** Skipped rows in a generate-batch response, minus the drafts this run already made (they are skipped as existing). */
export function batchSkippedBeforeRun(data: { skipped_existing?: number; skipped_replied?: number }, madeEarlierInRun: number): number {
	return Math.max(0, Number(data.skipped_existing || 0) - madeEarlierInRun) + Number(data.skipped_replied || 0);
}

export function ReviewAnalysisView({ apiBaseUrl, onNavigate = navigateToReviewAnalysisPath }: Props): JSX.Element {
	const auth = useMaybeAuth();
	const [pageTab, setPageTab] = useState<'workbench' | 'knowledge'>('workbench');
	const [legacyKnowledgeOpen, setLegacyKnowledgeOpen] = useState(false);
	const [workArea, setWorkArea] = useState<ReviewWorkArea>('work');
	const workAreaStyle = (area: ReviewWorkArea): React.CSSProperties => ({ display: workArea === area ? 'contents' : 'none' });
	const initialDateRange = useMemo(() => loadStoredReviewAnalysisDateRange(typeof window === 'undefined' ? undefined : window.localStorage), []);
	const initialQuery = useMemo(() => readInitialReviewManagementNavigationQuery(window.location.search, initialDateRange), [initialDateRange]);
	const [trackedProducts, setTrackedProducts] = useState<TrackedProductOption[]>([]);
	const [trackedLoading, setTrackedLoading] = useState<boolean>(true);
	const [trackedError, setTrackedError] = useState<string | null>(null);
	const [selectedProductUrl, setSelectedProductUrl] = useState<string>(initialQuery.productUrl);
	const [selectedModel, setSelectedModel] = useState<string>('gpt-5.4');
	const [replyModelSaveError, setReplyModelSaveError] = useState<string | null>(null);
	const [styleLevel, setStyleLevel] = useState<number>(3);
	const [customControls, setCustomControls] = useState<Record<string, number>>({
		greeting_density: 3,
		gratitude_intensity: 3,
		empathy_intensity: 3,
		detail_depth: 3,
		closing_strength: 3,
	});
	const [batchSize, setBatchSize] = useState<number>(10);
	const [presetRecommendation, setPresetRecommendation] = useState<ReviewReplyStylePresetRecommendationResponse | null>(null);
	const [presetLoading, setPresetLoading] = useState<boolean>(false);
	const [presetError, setPresetError] = useState<string | null>(null);
	const [corpusSummary, setCorpusSummary] = useState<ReviewReplyStyleCorpusSummaryResponse | null>(null);
	const [corpusLoading, setCorpusLoading] = useState<boolean>(false);
	const [corpusError, setCorpusError] = useState<string | null>(null);
	const [workbench, setWorkbench] = useState<ReviewWorkbenchResponse | null>(null);
	const [workbenchLoading, setWorkbenchLoading] = useState<boolean>(false);
	const [workbenchError, setWorkbenchError] = useState<string | null>(null);
	const [rejectionHistoryItems, setRejectionHistoryItems] = useState<ReviewReplyDraftListItem[]>([]);
	const [rejectionHistoryLoading, setRejectionHistoryLoading] = useState<boolean>(false);
	const [rejectionHistoryError, setRejectionHistoryError] = useState<string | null>(null);
	const [rejectionHistoryCommentEdits, setRejectionHistoryCommentEdits] = useState<Record<string, string>>({});
	const [rejectionHistorySavingId, setRejectionHistorySavingId] = useState<string | null>(null);
	const [rejectionHistoryDeletingId, setRejectionHistoryDeletingId] = useState<string | null>(null);
	const [draftEdits, setDraftEdits] = useState<Record<string, string>>({});
	const [generateLoading, setGenerateLoading] = useState<boolean>(false);
	const [regenerateLoading, setRegenerateLoading] = useState<boolean>(false);
	const [collectTrackedLoading, setCollectTrackedLoading] = useState<boolean>(false);
	const [importLoading, setImportLoading] = useState<boolean>(false);
	const [replyBackfillLoading, setReplyBackfillLoading] = useState<boolean>(false);
	const [replyBackfillJobId, setReplyBackfillJobId] = useState<string | null>(null);
	const [submitLoadingId, setSubmitLoadingId] = useState<string | null>(null);
	const [bulkSubmitLoading, setBulkSubmitLoading] = useState<boolean>(false);
	const [bulkSubmitStopping, setBulkSubmitStopping] = useState<boolean>(false);
	const [bulkSubmitJobId, setBulkSubmitJobId] = useState<string | null>(null);
	const [bulkStagePreview, setBulkStagePreview] = useState<ReviewReplyBulkStagePreviewResponse | null>(null);
	const [bulkStagePreviewLoading, setBulkStagePreviewLoading] = useState<boolean>(false);
	const [bulkStageRunning, setBulkStageRunning] = useState<boolean>(false);
	const [bulkStageStopping, setBulkStageStopping] = useState<boolean>(false);
	const [bulkStageJobId, setBulkStageJobId] = useState<string | null>(null);
	const [bulkStageRunningStage, setBulkStageRunningStage] = useState<ReviewReplyBulkStage | null>(null);
	const [roleLevel, setRoleLevel] = useState<string>('');
	const [reviewUploadFile, setReviewUploadFile] = useState<File | null>(null);
	const [actionMessage, setActionMessage] = useState<string | null>(null);
	const [actionError, setActionError] = useState<string | null>(null);
	const [statusUpdatingId, setStatusUpdatingId] = useState<string | null>(null);
	const [draftSavingId, setDraftSavingId] = useState<string | null>(null);
	const [rejectingItem, setRejectingItem] = useState<ReviewWorkbenchItem | null>(null);
	const [feedbackHistoryItem, setFeedbackHistoryItem] = useState<ReviewWorkbenchItem | null>(null);
	const [rejectionCommentInput, setRejectionCommentInput] = useState<string>('');
	const rejectionCommentInputRef = useRef<HTMLTextAreaElement | null>(null);
	const [dateFrom, setDateFrom] = useState<string>(initialQuery.dateFrom);
	const [dateTo, setDateTo] = useState<string>(initialQuery.dateTo);
	const [statusFilter, setStatusFilter] = useState<ReviewStatusFilter>('all');
	const [rejectionHistoryOnly, setRejectionHistoryOnly] = useState<boolean>(false);
	const [ratingFilters, setRatingFilters] = useState<ReviewRatingFilter[]>([...REVIEW_ANALYSIS_RATINGS]);
	const [collectStatusItems, setCollectStatusItems] = useState<ReviewCollectStatusItem[]>([]);
	const [collectStatusCollapsed, setCollectStatusCollapsed] = useState<boolean>(true);
	const [latestCollect, setLatestCollect] = useState<LatestReviewCollect | null>(null);
	const activeProductUrl = selectedProductUrl;
	const isAdminRole = roleLevel === 'superadmin' || roleLevel === 'ops_admin';
	const isSuperAdminRole = roleLevel === 'superadmin';
	const isOpsAdminRole = roleLevel === 'ops_admin';
	const roleProtectedGet = useCallback(
		async <T,>(url: string, config?: Record<string, any>) =>
			await authRetryGet<T>(
				axios,
				auth?.getIdToken ? (options) => auth.getIdToken(options) : undefined,
				url,
				config,
			),
		[auth],
	);

	const roleProtectedPost = useCallback(
		async <T,>(url: string, body?: any, config?: Record<string, any>) =>
			await authRetryPost<T>(
				axios,
				auth?.getIdToken ? (options) => auth.getIdToken(options) : undefined,
				url,
				body,
				config,
			),
		[auth],
	);

	useEffect(() => {
		let alive = true;
		(async () => {
			if (!auth?.user) {
				if (alive) setRoleLevel('');
				return;
			}
			try {
				const token = await auth.getIdToken({ forceRefresh: false });
				const payload = token ? decodeJwtPayload(token) : null;
				const roles = normalizeAnalyticsRolesFromClaims({ role: payload?.role, roles: payload?.roles });
				if (!alive) return;
				setRoleLevel(roles.includes('superadmin') ? 'superadmin' : roles.includes('ops_admin') ? 'ops_admin' : '');
			} catch {
				if (!alive) return;
				setRoleLevel('');
			}
		})();
		return () => {
			alive = false;
		};
	}, [auth, auth?.user?.uid]);

	useEffect(() => {
		let alive = true;
		(async () => {
			try {
				const res = await axios.get(`${apiBaseUrl}/collection/tasks/${REPLY_MODEL_SETTING_TASK_ID}`, { timeout: 30000 });
				const savedModel = String(res.data?.task?.automation_config?.effective_model || '').trim();
				if (alive && REPLY_MODEL_OPTIONS.some((item) => item.value === savedModel)) setSelectedModel(savedModel);
			} catch {
				// Keep the local default when the shared setting cannot be read.
			}
		})();
		(async () => {
			try {
				const res = await axios.get(`${apiBaseUrl}/collection/tasks/reviews_collect`, { timeout: 30000 });
				const job = res.data?.task?.latest_job;
				if (alive && job && typeof job === 'object') setLatestCollect(job as LatestReviewCollect);
			} catch {
				// The latest-collection summary is optional.
			}
		})();
		return () => {
			alive = false;
		};
	}, [apiBaseUrl]);

	const changeReplyModel = useCallback(
		async (model: string) => {
			setSelectedModel(model);
			try {
				await axios.put(
					`${apiBaseUrl}/collection/tasks/${REPLY_MODEL_SETTING_TASK_ID}/schedule`,
					{ config: { model } },
					{ timeout: 30000 },
				);
				setReplyModelSaveError(null);
			} catch (e: any) {
				setReplyModelSaveError(`모델 설정 저장 실패: ${String(e?.response?.data?.detail || e?.message || e)}`);
			}
		},
		[apiBaseUrl],
	);

	const loadTrackedProducts = useCallback(async () => {
		setTrackedLoading(true);
		setTrackedError(null);
		try {
			const res = await axios.get(`${apiBaseUrl}/search-rank/tracked`);
			const rows = Array.isArray(res.data) ? (res.data as TrackedKeywordRow[]) : [];
			const byUrl = new Map<string, Set<string>>();
			rows.forEach((row) => {
				const productUrl = String(row?.product_url || '').trim();
				const keyword = String(row?.keyword || '').trim();
				if (!productUrl) return;
				if (!byUrl.has(productUrl)) byUrl.set(productUrl, new Set<string>());
				if (keyword) byUrl.get(productUrl)?.add(keyword);
			});
			const urlEntries = Array.from(byUrl.entries());
			const metadataItems = urlEntries.map(([productUrl, keywords], index) => ({
				id: `tracked-${index}`,
				keyword: Array.from(keywords.values())[0] || '',
				product_url: productUrl,
			}));
			const metadataMap = new Map<string, string>();
			if (metadataItems.length > 0) {
				try {
					const metaRes = await axios.post(`${apiBaseUrl}/search-rank/product-metadata/batch`, { items: metadataItems });
					const rawMeta = metaRes?.data && typeof metaRes.data === 'object' ? metaRes.data as Record<string, { title?: string | null }> : {};
					metadataItems.forEach((item) => {
						const title = String(rawMeta?.[item.id]?.title || '').trim();
						if (title) metadataMap.set(item.product_url, title);
					});
				} catch {
					// 메타 조회 실패 시에도 추적 상품 목록은 URL 기반으로 계속 사용한다.
				}
			}
			const items = urlEntries.map(([productUrl, keywords]) => ({
				productUrl,
				productTitle: metadataMap.get(productUrl) || null,
				keywords: Array.from(keywords.values()),
			}));
			setTrackedProducts(items);
			setSelectedProductUrl((prev) => {
				if (prev && items.some((item) => item.productUrl === prev)) return prev;
				return '';
			});
		} catch (error: any) {
			setTrackedError(String(error?.message || '추적 상품 목록을 불러오지 못했습니다.'));
		} finally {
			setTrackedLoading(false);
		}
	}, [apiBaseUrl]);

	useEffect(() => {
		void loadTrackedProducts();
	}, [loadTrackedProducts]);

	const loadPresetRecommendation = useCallback(
		async (productUrl: string) => {
			setPresetLoading(true);
			setPresetError(null);
			try {
				const res = await getReadOnlyWithRetry(`${apiBaseUrl}/reviews/reply-style/preset-recommendations`, {
					params: productUrl ? { product_url: productUrl } : undefined,
				});
				setPresetRecommendation(res.data as ReviewReplyStylePresetRecommendationResponse);
			} catch {
				setPresetError('스타일 프리셋 정보를 일시적으로 불러오지 못했습니다.');
			} finally {
				setPresetLoading(false);
			}
		},
		[apiBaseUrl],
	);

	const loadCorpusSummary = useCallback(
		async (productUrl: string) => {
			setCorpusLoading(true);
			setCorpusError(null);
			try {
				const res = await getReadOnlyWithRetry(`${apiBaseUrl}/reviews/reply-style/corpus-summary`, {
					params: productUrl ? { product_url: productUrl, limit: 200 } : { limit: 200 },
				});
				setCorpusSummary(res.data as ReviewReplyStyleCorpusSummaryResponse);
			} catch {
				setCorpusError('스타일 학습 현황을 일시적으로 불러오지 못했습니다.');
			} finally {
				setCorpusLoading(false);
			}
		},
		[apiBaseUrl],
	);

	const loadWorkbench = useCallback(
		async (
			productUrl: string,
			nextDateFrom: string,
			nextDateTo: string,
			options?: { overwriteDraftIds?: Set<string> | 'all' },
		) => {
			setWorkbenchLoading(true);
			setWorkbenchError(null);
			try {
				const res = await axios.get(`${apiBaseUrl}/reviews/workbench`, {
					params: {
						product_url: productUrl || undefined,
						date_from: nextDateFrom || undefined,
						date_to: nextDateTo || undefined,
						status_filter: statusFilter,
						has_rejection_history_only: rejectionHistoryOnly || undefined,
						rating_filters: [...ratingFilters],
						limit: 2000,
					},
					paramsSerializer: { serialize: serializeQueryParams },
				});
				const data = res.data as ReviewWorkbenchResponse;
				const items = Array.isArray(data?.items) ? data.items : [];
				setWorkbench({ ...data, items });
				setDraftEdits((prev) => {
					const next = { ...prev };
					const overwriteDraftIds = options?.overwriteDraftIds;
					items.forEach((item) => {
						if (!item.draft_id) return;
						const shouldOverwrite =
							overwriteDraftIds === 'all' ||
							(overwriteDraftIds instanceof Set && overwriteDraftIds.has(item.draft_id));
						if (shouldOverwrite || typeof next[item.draft_id] !== 'string') {
							next[item.draft_id] = item.draft_text || '';
						}
					});
					return next;
				});
			} catch (error: any) {
				setWorkbenchError(String(error?.message || '리뷰 작업 목록을 불러오지 못했습니다.'));
			} finally {
				setWorkbenchLoading(false);
			}
		},
		[apiBaseUrl, ratingFilters, rejectionHistoryOnly, statusFilter],
	);

	const loadRejectionHistory = useCallback(
		async (productUrl: string, nextDateFrom: string, nextDateTo: string) => {
			setRejectionHistoryLoading(true);
			setRejectionHistoryError(null);
			try {
				const res = await roleProtectedGet<ReviewReplyDraftListItem[]>(`${apiBaseUrl}/reviews/reply-drafts/rejection-history`, {
					params: {
						product_url: productUrl || undefined,
						date_from: nextDateFrom || undefined,
						date_to: nextDateTo || undefined,
						rating_filters: [...ratingFilters],
						limit: 200,
					},
					paramsSerializer: { serialize: serializeQueryParams },
				});
				const items = Array.isArray(res.data) ? res.data : [];
				setRejectionHistoryItems(items);
				setRejectionHistoryCommentEdits((prev) => {
					const next = { ...prev };
					items.forEach((item) => {
						const draftId = String(item.draft_id || '').trim();
						if (!draftId) return;
						if (typeof next[draftId] !== 'string') {
							next[draftId] = String(item.rejection_comment || '');
						}
					});
					return next;
				});
			} catch (error: any) {
				setRejectionHistoryError(String(error?.response?.data?.detail ?? error?.message ?? '반려 이력 목록을 불러오지 못했습니다.'));
			} finally {
				setRejectionHistoryLoading(false);
			}
		},
		[apiBaseUrl, ratingFilters, roleProtectedGet],
	);

	useEffect(() => {
		void loadPresetRecommendation(activeProductUrl);
		void loadCorpusSummary(activeProductUrl);
	}, [activeProductUrl, loadCorpusSummary, loadPresetRecommendation]);

	useEffect(() => {
		void loadWorkbench(activeProductUrl, dateFrom, dateTo);
	}, [activeProductUrl, dateFrom, dateTo, loadWorkbench, ratingFilters, rejectionHistoryOnly, statusFilter]);

	useEffect(() => {
		void loadRejectionHistory(activeProductUrl, dateFrom, dateTo);
	}, [activeProductUrl, dateFrom, dateTo, loadRejectionHistory, ratingFilters]);

	useEffect(() => {
		storeReviewAnalysisDateRange(typeof window === 'undefined' ? undefined : window.localStorage, {
			from: dateFrom,
			to: dateTo,
		});
	}, [dateFrom, dateTo]);

	const rawWorkbenchItems = workbench?.items || [];

	const runCollectForAll = useCallback(async () => {
		if (trackedProducts.length === 0) return;
		setCollectTrackedLoading(true);
		setCollectStatusCollapsed(false);
		setActionMessage(null);
		setActionError(null);
		setCollectStatusItems(
			trackedProducts.map((item) => ({
				product_url: item.productUrl,
				product_title: item.productTitle || null,
				status: 'pending',
				status_label: '대기',
				fetched: 0,
				saved_reviews: 0,
				saved_replies: 0,
				skipped: 0,
				detail: '수집 대기',
			})),
		);
		try {
			const res = await axios.post(`${apiBaseUrl}/reviews/collect-tracked`, {
				date_from: dateFrom || undefined,
				date_to: dateTo || undefined,
				max_targets: 0,
				max_pages: 3,
				max_items: 100,
			});
			const data = res.data as ReviewCollectTrackedResponse;
			setCollectStatusItems(Array.isArray(data.items) ? data.items : []);
			setActionMessage(`전체 추적 상품 리뷰 수집 완료: 대상 ${data.processed_targets}개, 리뷰 ${data.saved_reviews}건, 답글 ${data.saved_replies}건 저장`);
			await loadCorpusSummary(activeProductUrl);
			await loadWorkbench(activeProductUrl, dateFrom, dateTo);
		} catch (error: any) {
			setCollectStatusItems((prev) =>
				prev.map((item) => ({
					...item,
					status: 'failed',
					status_label: '실패',
					detail: '수집 실패',
				})),
			);
			setActionError(String(error?.response?.data?.detail ?? error?.message ?? '전체 추적 상품 리뷰 수집에 실패했습니다.'));
		} finally {
			setCollectTrackedLoading(false);
		}
	}, [activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadCorpusSummary, loadWorkbench, trackedProducts]);

	const runImportSmartstoreFile = useCallback(async () => {
		if (!reviewUploadFile) {
			setActionError('업로드할 스마트스토어 리뷰 파일을 선택해 주세요.');
			return;
		}
		setImportLoading(true);
		setActionMessage(null);
		setActionError(null);
		try {
			const form = new FormData();
			form.append('file', reviewUploadFile);
			const res = await axios.post(`${apiBaseUrl}/reviews/import-smartstore-file`, form, {
				headers: { 'Content-Type': 'multipart/form-data' },
				timeout: 120000,
			});
			const data = res.data as ReviewImportSmartstoreResponse;
			const importedDateFrom = String(data.imported_date_from || '').trim();
			const importedDateTo = String(data.imported_date_to || '').trim();
			const nextDateFrom = importedDateFrom || dateFrom;
			const nextDateTo = importedDateTo || dateTo;
			const productMatchText =
				typeof data.matched_products === 'number' || typeof data.unmatched_products === 'number'
					? `, 상품 매칭 ${Number(data.matched_products || 0)}개, 미매칭 ${Number(data.unmatched_products || 0)}개`
					: '';
			setActionMessage(
				`리뷰 업로드 완료: 리뷰 ${data.saved_reviews}건 저장, 답글 있음 ${data.reply_exists_rows}건, 본문 보강 대상 ${data.reply_backfill_targets}건${productMatchText}`,
			);
			setReviewUploadFile(null);
			if (importedDateFrom) setDateFrom(importedDateFrom);
			if (importedDateTo) setDateTo(importedDateTo);
			await loadCorpusSummary(activeProductUrl);
			await loadWorkbench(activeProductUrl, nextDateFrom, nextDateTo);
		} catch (error: any) {
			setActionError(String(error?.response?.data?.detail ?? error?.message ?? '리뷰 업로드에 실패했습니다.'));
		} finally {
			setImportLoading(false);
		}
	}, [activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadCorpusSummary, loadWorkbench, reviewUploadFile]);

	const pollReplyBackfillJob = useCallback(
		async (jobId?: string | null) => {
			const targetJobId = String(jobId || '').trim();
			let lastMessage = '';
			for (let attempt = 0; attempt < 120; attempt += 1) {
				const res = await axios.get(`${apiBaseUrl}/reviews/reply-backfill/status`, {
					params: targetJobId ? { job_id: targetJobId } : undefined,
					timeout: 30000,
				});
				const data = res.data as ReviewReplyBackfillJobResponse;
				const detail = String(data.detail || '').trim();
				if (String(data.status || '').toUpperCase() === 'STARTED') {
					const progressMessage =
						`답글 본문 보강 진행 중: 처리 ${data.processed}건, 수집 ${data.collected}건, 미매칭 ${data.skipped}건, 실패 ${data.failed}건`;
					if (progressMessage !== lastMessage) {
						setActionMessage(progressMessage);
						lastMessage = progressMessage;
					}
					await new Promise((resolve) => window.setTimeout(resolve, 1500));
					continue;
				}
				setReplyBackfillJobId(null);
				setReplyBackfillLoading(false);
				if (String(data.status || '').toUpperCase() === 'FAILED') {
					setActionError(detail || '판매자센터 답글 본문 보강에 실패했습니다.');
				} else if (data.processed > 0 || data.collected > 0 || data.failed > 0 || data.skipped > 0) {
					setActionMessage(`답글 본문 보강 완료: 수집 ${data.collected}건, 미매칭 ${data.skipped}건, 실패 ${data.failed}건`);
				} else {
					setActionMessage(detail || '보강할 답글 대상이 없습니다.');
				}
				await loadCorpusSummary(activeProductUrl);
				await loadWorkbench(activeProductUrl, dateFrom, dateTo);
				return;
			}
			setReplyBackfillJobId(null);
			setReplyBackfillLoading(false);
			setActionError('답글 본문 보강 상태 확인이 지연되고 있습니다. 잠시 후 새로고침해 주세요.');
		},
		[activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadCorpusSummary, loadWorkbench],
	);

	useEffect(() => {
		if (replyBackfillLoading) return;
		let cancelled = false;
		const resumeBackfillIfNeeded = async () => {
			try {
				const res = await axios.get(`${apiBaseUrl}/reviews/reply-backfill/status`, { timeout: 30000 });
				const data = res.data as ReviewReplyBackfillJobResponse;
				if (cancelled) return;
				if (String(data.status || '').toUpperCase() !== 'STARTED') return;
				const jobId = String(data.job_id || '').trim();
				setReplyBackfillLoading(true);
				setReplyBackfillJobId(jobId || null);
				void pollReplyBackfillJob(jobId || null);
			} catch {
				// 상태 자동 복구 조회 실패는 무시하고 수동 실행을 허용한다.
			}
		};
		void resumeBackfillIfNeeded();
		return () => {
			cancelled = true;
		};
	}, [apiBaseUrl, pollReplyBackfillJob, replyBackfillLoading]);

	const runReplyBackfill = useCallback(async () => {
		setReplyBackfillLoading(true);
		setReplyBackfillJobId(null);
		setActionMessage(null);
		setActionError(null);
		try {
			const requestConfig = await buildReplyBackfillRequestConfig(apiBaseUrl);
			const res = await axios.post(`${apiBaseUrl}/reviews/reply-backfill/start`, {
				limit: 0,
				max_pages: 30,
			}, requestConfig);
			const data = res.data as ReviewReplyBackfillJobResponse;
			const jobId = String(data.job_id || '').trim();
			if (String(data.status || '').toUpperCase() === 'STARTED' && jobId) {
				setReplyBackfillJobId(jobId);
				setActionMessage(data.detail || '답글 본문 보강 작업을 시작했습니다.');
				await pollReplyBackfillJob(jobId);
				return;
			}
			setReplyBackfillLoading(false);
			setActionMessage(String(data.detail || '보강할 답글 대상이 없습니다.'));
			await loadWorkbench(activeProductUrl, dateFrom, dateTo);
		} catch (error: any) {
			setActionError(String(error?.response?.data?.detail ?? error?.message ?? '판매자센터 답글 본문 보강에 실패했습니다.'));
			setReplyBackfillLoading(false);
			setReplyBackfillJobId(null);
		}
	}, [activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadWorkbench, pollReplyBackfillJob]);

	const runGenerateBatch = useCallback(async () => {
		if (!activeProductUrl && trackedProducts.length === 0) return;
		setGenerateLoading(true);
		setActionMessage(null);
		setActionError(null);
		try {
			const chunkSize = Math.max(1, Math.min(batchSize, 30));
			let totalGenerated = 0;
			let totalReused = 0;
			let totalSkipped = 0;
			let loopCount = 0;
			while (loopCount < 100) {
				loopCount += 1;
				const res = await axios.post(`${apiBaseUrl}/reviews/reply-drafts/generate-batch`, {
					product_url: activeProductUrl || undefined,
					date_from: dateFrom || undefined,
					date_to: dateTo || undefined,
					rating_filters: [...ratingFilters],
					max_items: chunkSize,
					model: selectedModel,
					style_level: styleLevel,
					style_controls: styleLevel === 6 ? customControls : undefined,
				});
				const data = res.data as ReviewReplyDraftBatchGenerateResponse;
				// Every request rescans the range from the start, so its skip counts already cover the earlier requests and
				// include the drafts made earlier in this run. Archived: totalSkipped += skipped_existing + skipped_replied.
				totalSkipped = batchSkippedBeforeRun(data, totalGenerated);
				totalGenerated += Number(data.generated || 0);
				totalReused += Number(data.reused || 0);
				setActionMessage(
					`초안 생성 진행 중: 신규 ${totalGenerated}건, 재사용 ${totalReused}건, 기존/답글존재 스킵 ${totalSkipped}건`,
				);
				const exhausted = typeof data.exhausted === 'boolean' ? data.exhausted : Number(data.processed || 0) < chunkSize;
				if (exhausted) break;
			}
			setActionMessage(`초안 생성 완료: 신규 ${totalGenerated}건, 재사용 ${totalReused}건, 기존/답글존재 스킵 ${totalSkipped}건`);
			await loadWorkbench(activeProductUrl, dateFrom, dateTo);
		} catch (error: any) {
			setActionError(normalizeReviewReplyActionError(error, '초안 배치 생성에 실패했습니다.'));
		} finally {
			setGenerateLoading(false);
		}
	}, [activeProductUrl, apiBaseUrl, batchSize, customControls, dateFrom, dateTo, loadWorkbench, ratingFilters, selectedModel, styleLevel, trackedProducts.length]);

	const runRegeneratePendingDrafts = useCallback(async () => {
		const pendingItems = rawWorkbenchItems.filter((item) => item.reply_status === 'pending' && item.draft_id);
		if (pendingItems.length === 0) {
			setActionError('재생성할 검토대기 초안이 없습니다.');
			return;
		}
		setRegenerateLoading(true);
		setActionMessage(null);
		setActionError(null);
		let succeeded = 0;
		let failed = 0;
		try {
			for (const item of pendingItems) {
				try {
					await axios.post(`${apiBaseUrl}/reviews/reply-drafts/generate`, {
						review_key: item.review_key,
						model: selectedModel,
						force_regenerate: true,
						style_level: styleLevel,
						style_controls: styleLevel === 6 ? customControls : undefined,
					});
					succeeded += 1;
				} catch {
					failed += 1;
				}
			}
			setActionMessage(`검토대기 초안 재생성 완료: ${succeeded}건`);
			if (failed > 0) {
				setActionError(`일부 초안 재생성 실패: ${failed}건`);
			}
			await loadWorkbench(activeProductUrl, dateFrom, dateTo, { overwriteDraftIds: 'all' });
		} finally {
			setRegenerateLoading(false);
		}
	}, [activeProductUrl, apiBaseUrl, customControls, dateFrom, dateTo, loadWorkbench, rawWorkbenchItems, selectedModel, styleLevel]);

	const approveDraft = useCallback(
		async (item: ReviewWorkbenchItem) => {
			const draftId = String(item.draft_id || '').trim();
			if (!draftId) {
				setActionError('승인할 초안이 없습니다.');
				return;
			}
			const draftText = String(draftEdits[draftId] ?? item.draft_text ?? '').trim();
			if (!draftText) {
				setActionError('빈 초안은 승인할 수 없습니다.');
				return;
			}
			setStatusUpdatingId(draftId);
			setActionMessage(null);
			setActionError(null);
			try {
				await roleProtectedPost(`${apiBaseUrl}/reviews/reply-drafts/update`, { draft_id: draftId, draft_text: draftText });
				await roleProtectedPost(`${apiBaseUrl}/reviews/reply-drafts/status`, { draft_id: draftId, status: 'approved' });
				setActionMessage('초안을 저장 후 승인했습니다.');
				await loadWorkbench(activeProductUrl, dateFrom, dateTo);
			} catch (error: any) {
				setActionError(String(error?.response?.data?.detail ?? error?.message ?? '초안 승인에 실패했습니다.'));
			} finally {
				setStatusUpdatingId(null);
			}
		},
		[activeProductUrl, apiBaseUrl, dateFrom, dateTo, draftEdits, loadWorkbench, roleProtectedPost],
	);

	const openRejectDraftModal = useCallback((item: ReviewWorkbenchItem) => {
		setRejectingItem(item);
		setRejectionCommentInput(String(item.rejection_comment || '').trim());
		setActionMessage(null);
		setActionError(null);
	}, []);

	const closeRejectDraftModal = useCallback(() => {
		setRejectingItem(null);
		setRejectionCommentInput('');
	}, []);

	const openFeedbackHistory = useCallback((item: ReviewWorkbenchItem) => {
		setFeedbackHistoryItem(item);
	}, []);

	const closeFeedbackHistory = useCallback(() => {
		setFeedbackHistoryItem(null);
	}, []);

	useEffect(() => {
		if (!rejectingItem) return;
		const timer = window.setTimeout(() => {
			rejectionCommentInputRef.current?.focus();
		}, 0);
		return () => window.clearTimeout(timer);
	}, [rejectingItem]);

	useEffect(() => {
		if (!rejectingItem) return;
		const draftId = String(rejectingItem.draft_id || '').trim();
		const handleKeyDown = (event: KeyboardEvent) => {
			if (event.key !== 'Escape') return;
			if (statusUpdatingId && statusUpdatingId === draftId) return;
			closeRejectDraftModal();
		};
		window.addEventListener('keydown', handleKeyDown);
		return () => {
			window.removeEventListener('keydown', handleKeyDown);
		};
	}, [closeRejectDraftModal, rejectingItem, statusUpdatingId]);

	const rejectDraft = useCallback(
		async (item: ReviewWorkbenchItem | null | undefined) => {
			const draftId0 = String(item?.draft_id || '').trim();
			const rejectionComment = String(rejectionCommentInput || '').trim();
			if (!draftId0) {
				setActionError('반려할 초안이 없습니다.');
				return;
			}
			if (!rejectionComment) {
				setActionError('반려 사유를 입력해 주세요.');
				return;
			}
			setStatusUpdatingId(draftId0);
			setActionMessage(null);
			setActionError(null);
			try {
				await roleProtectedPost<ReviewReplyDraftStatusUpdateResponse>(`${apiBaseUrl}/reviews/reply-drafts/status`, {
					draft_id: draftId0,
					status: 'rejected',
					rejection_comment: rejectionComment,
					analyze_rejection: true,
				});
				await roleProtectedPost<ReviewReplyDraftResponse>(`${apiBaseUrl}/reviews/reply-drafts/rewrite-from-rejection`, {
					draft_id: draftId0,
					model: selectedModel,
				});
				closeRejectDraftModal();
				setActionMessage('반려 사유를 저장하고 GPT가 새 초안을 작성했습니다.');
				await loadWorkbench(activeProductUrl, dateFrom, dateTo, { overwriteDraftIds: 'all' });
			} catch (error: any) {
				const detail = String(error?.response?.data?.detail ?? error?.message ?? '초안 반려에 실패했습니다.');
				setActionError(
					detail === 'draft_status_transition_not_allowed' ? '이미 게시됐거나 실패한 초안은 반려할 수 없습니다. (draft_status_transition_not_allowed)' : detail,
				);
			} finally {
				setStatusUpdatingId(null);
			}
		},
		[activeProductUrl, apiBaseUrl, closeRejectDraftModal, dateFrom, dateTo, loadWorkbench, rejectionCommentInput, roleProtectedPost, selectedModel],
	);

	const rewriteRejectedDraft = useCallback(
		async (item: ReviewWorkbenchItem) => {
			const draftId0 = String(item?.draft_id || '').trim();
			if (!draftId0) {
				setActionError('재작성할 반려 초안이 없습니다.');
				return;
			}
			setStatusUpdatingId(draftId0);
			setActionMessage(null);
			setActionError(null);
			try {
				await roleProtectedPost<ReviewReplyDraftResponse>(`${apiBaseUrl}/reviews/reply-drafts/rewrite-from-rejection`, {
					draft_id: draftId0,
					model: selectedModel,
				});
				setActionMessage('반려 사유를 반영해 초안을 새로 작성했습니다.');
				await loadWorkbench(activeProductUrl, dateFrom, dateTo, { overwriteDraftIds: 'all' });
			} catch (error: any) {
				setActionError(String(error?.response?.data?.detail ?? error?.message ?? '반려 반영 재작성에 실패했습니다.'));
			} finally {
				setStatusUpdatingId(null);
			}
		},
		[activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadWorkbench, roleProtectedPost, selectedModel],
	);

	const saveRejectionHistoryComment = useCallback(
		async (item: ReviewReplyDraftListItem) => {
			const draftId = String(item.draft_id || '').trim();
			const rejectionComment = String(rejectionHistoryCommentEdits[draftId] ?? item.rejection_comment ?? '').trim();
			if (!draftId) {
				setActionError('수정할 반려 이력이 없습니다.');
				return;
			}
			if (!rejectionComment) {
				setActionError('반려 커멘트를 입력해 주세요.');
				return;
			}
			setRejectionHistorySavingId(draftId);
			setActionMessage(null);
			setActionError(null);
			try {
				await roleProtectedPost<ReviewReplyDraftListItem>(`${apiBaseUrl}/reviews/reply-drafts/rejection-comment/update`, {
					draft_id: draftId,
					rejection_comment: rejectionComment,
					analyze_rejection: true,
				});
				setActionMessage('반려 커멘트를 수정했습니다.');
				await Promise.all([
					loadWorkbench(activeProductUrl, dateFrom, dateTo, { overwriteDraftIds: 'all' }),
					loadRejectionHistory(activeProductUrl, dateFrom, dateTo),
				]);
			} catch (error: any) {
				setActionError(String(error?.response?.data?.detail ?? error?.message ?? '반려 커멘트 수정에 실패했습니다.'));
			} finally {
				setRejectionHistorySavingId(null);
			}
		},
		[activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadRejectionHistory, loadWorkbench, rejectionHistoryCommentEdits, roleProtectedPost],
	);

	const deleteRejectionHistoryComment = useCallback(
		async (item: ReviewReplyDraftListItem) => {
			const draftId = String(item.draft_id || '').trim();
			if (!draftId) {
				setActionError('삭제할 반려 이력이 없습니다.');
				return;
			}
			if (!window.confirm('이 반려 커멘트를 삭제할까요? 관련 AI 분석도 함께 제거됩니다.')) return;
			setRejectionHistoryDeletingId(draftId);
			setActionMessage(null);
			setActionError(null);
			try {
				await roleProtectedPost(`${apiBaseUrl}/reviews/reply-drafts/rejection-comment/delete`, { draft_id: draftId });
				setActionMessage('반려 커멘트를 삭제했습니다.');
				setRejectionHistoryCommentEdits((prev) => {
					const next = { ...prev };
					delete next[draftId];
					return next;
				});
				await Promise.all([
					loadWorkbench(activeProductUrl, dateFrom, dateTo, { overwriteDraftIds: 'all' }),
					loadRejectionHistory(activeProductUrl, dateFrom, dateTo),
				]);
			} catch (error: any) {
				setActionError(String(error?.response?.data?.detail ?? error?.message ?? '반려 커멘트 삭제에 실패했습니다.'));
			} finally {
				setRejectionHistoryDeletingId(null);
			}
		},
		[activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadRejectionHistory, loadWorkbench, roleProtectedPost],
	);

	const feedbackMustAvoid = useMemo(() => {
		const values = feedbackHistoryItem?.rejection_analysis?.must_avoid;
		return Array.isArray(values) ? values.map((item) => String(item || '').trim()).filter(Boolean) : [];
	}, [feedbackHistoryItem]);

	const feedbackRewriteGuidance = useMemo(() => {
		const values = feedbackHistoryItem?.rejection_analysis?.rewrite_guidance;
		return Array.isArray(values) ? values.map((item) => String(item || '').trim()).filter(Boolean) : [];
	}, [feedbackHistoryItem]);

	const copyDraft = useCallback(
		async (item: ReviewWorkbenchItem) => {
			const draftId = String(item.draft_id || '').trim();
			const text = String((draftId ? draftEdits[draftId] : '') || item.draft_text || '').trim();
			if (!item.can_copy || !text) return;
			try {
				await navigator.clipboard.writeText(text);
				setActionMessage('초안을 클립보드에 복사했습니다.');
				setActionError(null);
			} catch (error: any) {
				setActionError(String(error?.message || '클립보드 복사에 실패했습니다.'));
			}
		},
		[draftEdits],
	);

	const submitDraft = useCallback(
		async (item: ReviewWorkbenchItem) => {
			const draftId = String(item.draft_id || '').trim();
			if (!draftId) {
				setActionError('자동 게시할 승인 초안이 없습니다.');
				return;
			}
			if (!window.confirm('이 승인 초안을 스마트스토어 판매자센터에 자동 게시할까요?')) return;
			setSubmitLoadingId(draftId);
			setActionMessage(null);
			setActionError(null);
			try {
				const requestConfig = await buildReplyHostCdpRequestConfig(apiBaseUrl);
				const res = await roleProtectedPost<ReviewReplyDraftSubmitResponse>(`${apiBaseUrl}/reviews/reply-drafts/submit`, { draft_id: draftId }, requestConfig);
				const data = res.data as ReviewReplyDraftSubmitResponse;
				setActionError(null);
				setActionMessage(`자동 게시 완료: ${String(data.detail || '판매자센터에 답글을 등록했습니다.')}`);
				await loadWorkbench(activeProductUrl, dateFrom, dateTo);
			} catch (error: any) {
				const message = normalizeReviewReplyActionError(error, '자동 게시에 실패했습니다.');
				setActionError(message);
				if (message === '상품 리뷰 수집을 먼저 진행 후 실행해주세요.') {
					try {
						window.alert(message);
					} catch {
						// ignore
					}
				}
			} finally {
				setSubmitLoadingId(null);
			}
		},
		[activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadWorkbench, roleProtectedPost],
	);

	const manuallyCompleteExistingReply = useCallback(
		async (item: ReviewWorkbenchItem) => {
			const draftId = String(item.draft_id || '').trim();
			if (!draftId) {
				setActionError('완료 처리할 초안이 없습니다.');
				return;
			}
			if (!window.confirm('기존 답글 존재를 기준으로 이 항목을 완료 처리할까요?')) return;
			setActionMessage(null);
			setActionError(null);
			try {
				const res = await roleProtectedPost<ReviewReplyDraftSubmitResponse>(`${apiBaseUrl}/reviews/reply-drafts/manual-complete`, { draft_id: draftId });
				const data = res.data as ReviewReplyDraftSubmitResponse;
				setActionMessage(String(data.detail || '관리자가 기존 답글 존재를 확인해 완료 처리했습니다.'));
				await loadWorkbench(activeProductUrl, dateFrom, dateTo);
			} catch (error: any) {
				setActionError(normalizeReviewReplyActionError(error, '수동 완료 처리에 실패했습니다.'));
			}
		},
		[activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadWorkbench, roleProtectedPost],
	);

	const pollBulkSubmitJob = useCallback(
		async (jobId?: string | null) => {
			const targetJobId = String(jobId || '').trim();
			let lastMessage = '';
			let transientErrorCount = 0;
			let lastProcessed: number | null = null;
			let deadline = Date.now() + BULK_JOB_POLL_TIMEOUT_MS;
			while (Date.now() < deadline) {
				let data: ReviewReplyDraftBulkSubmitJobResponse;
				try {
					const res = await roleProtectedGet<ReviewReplyDraftBulkSubmitJobResponse>(`${apiBaseUrl}/reviews/reply-drafts/bulk-submit/status`, {
						params: targetJobId ? { job_id: targetJobId } : undefined,
					});
					data = res.data as ReviewReplyDraftBulkSubmitJobResponse;
					transientErrorCount = 0;
				} catch (error: any) {
					if (isTransientPollingError(error) && transientErrorCount < 5) {
						transientErrorCount += 1;
						const retryMessage = `승인 답글 자동 게시 상태 확인이 잠시 지연되었습니다. 자동으로 다시 확인합니다. (${transientErrorCount}/5)`;
						if (retryMessage !== lastMessage) {
							setActionMessage(retryMessage);
							lastMessage = retryMessage;
						}
						await new Promise((resolve) => window.setTimeout(resolve, BULK_JOB_POLL_INTERVAL_MS));
						continue;
					}
					throw error;
				}
				const detail = String(data.detail || '').trim();
				if (String(data.status || '').toUpperCase() === 'STARTED') {
					const jobId = String(data.job_id || targetJobId || '').trim();
					if (jobId) setBulkSubmitJobId(jobId);
					setBulkSubmitLoading(true);
					setBulkSubmitStopping(Boolean(data.cancel_requested));
					if (lastProcessed === null) setActionError(null);
					if (lastProcessed !== Number(data.processed || 0)) {
						lastProcessed = Number(data.processed || 0);
						deadline = Date.now() + BULK_JOB_POLL_TIMEOUT_MS;
					}
					const progressBase = data.cancel_requested
						? '승인 답글 자동 게시 중지 요청을 보냈습니다. 현재 처리 중인 건까지 마무리한 뒤 멈춥니다.'
						: `승인 답글 자동 게시 진행 중: 처리 ${data.processed}건, 성공 ${data.succeeded}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`;
					const progressExtra = formatExistingReplySyncSummary(data.existing_reply_completed, data.existing_reply_enrichment, data.terminal_completed, data.succeeded);
					const progressMessage = !data.cancel_requested && progressExtra ? `${progressBase} (${progressExtra})` : progressBase;
					if (progressMessage !== lastMessage) {
						setActionMessage(progressMessage);
						lastMessage = progressMessage;
					}
					await new Promise((resolve) => window.setTimeout(resolve, BULK_JOB_POLL_INTERVAL_MS));
					continue;
				}
				setBulkSubmitJobId(null);
				setBulkSubmitLoading(false);
				setBulkSubmitStopping(false);
				if (String(data.status || '').toUpperCase() === 'FAILED') {
					setActionError(detail || '승인 답글 자동 게시에 실패했습니다.');
				} else if (String(data.status || '').toUpperCase() === 'CANCELLED') {
					const cancelBase = `승인 답글 자동 게시 중단됨: 처리 ${data.processed}건, 성공 ${data.succeeded}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`;
					const cancelExtra = formatExistingReplySyncSummary(data.existing_reply_completed, data.existing_reply_enrichment, data.terminal_completed, data.succeeded);
					setActionMessage(cancelExtra ? `${cancelBase} (${cancelExtra})` : cancelBase);
				} else if (data.processed > 0 || data.succeeded > 0 || Number(data.held || 0) > 0 || data.failed > 0 || data.skipped > 0) {
					setActionMessage(formatBulkSubmitActionMessage(data));
				} else {
					setActionMessage(detail || '자동 게시할 승인 답글이 없습니다.');
				}
				await loadWorkbench(activeProductUrl, dateFrom, dateTo);
				return;
			}
			setBulkSubmitJobId(null);
			setBulkSubmitLoading(false);
			setBulkSubmitStopping(false);
			setActionError('승인 답글 자동 게시가 30분 동안 진행되지 않아 화면 확인을 멈췄습니다. 새로고침해 서버 작업 상태를 확인해 주세요.');
		},
		[activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadWorkbench, roleProtectedGet],
	);

	const requestBulkSubmitStop = useCallback(async () => {
		if (!bulkSubmitLoading || bulkSubmitStopping) return;
		setBulkSubmitStopping(true);
		setActionError(null);
		try {
			const res = await roleProtectedPost<ReviewReplyDraftBulkSubmitJobResponse>(
				`${apiBaseUrl}/reviews/reply-drafts/bulk-submit/stop`,
				{ job_id: bulkSubmitJobId || undefined },
				undefined,
			);
			const data = res.data as ReviewReplyDraftBulkSubmitJobResponse;
			const jobId = String(data.job_id || bulkSubmitJobId || '').trim();
			if (jobId) setBulkSubmitJobId(jobId);
			if (data.cancel_requested && String(data.status || '').toUpperCase() === 'STARTED') {
				setActionMessage('승인 답글 자동 게시 중지 요청을 보냈습니다. 현재 처리 중인 건까지 마무리한 뒤 멈춥니다.');
				return;
			}
			setBulkSubmitStopping(false);
			if (String(data.status || '').toUpperCase() !== 'STARTED') {
				setBulkSubmitLoading(false);
				setBulkSubmitJobId(null);
			}
			if (String(data.detail || '').trim()) {
				setActionMessage(String(data.detail));
			}
		} catch (error: any) {
			setBulkSubmitStopping(false);
			setActionError(normalizeReviewReplyActionError(error, '승인 답글 자동 게시 중지 요청에 실패했습니다.'));
		}
	}, [apiBaseUrl, bulkSubmitJobId, bulkSubmitLoading, bulkSubmitStopping, roleProtectedPost]);

	useEffect(() => {
		if (bulkSubmitLoading || !isAdminRole) return;
		let cancelled = false;
		const resumeBulkSubmitIfNeeded = async () => {
			try {
				const res = await roleProtectedGet<ReviewReplyDraftBulkSubmitJobResponse>(`${apiBaseUrl}/reviews/reply-drafts/bulk-submit/status`);
				const data = res.data as ReviewReplyDraftBulkSubmitJobResponse;
				if (cancelled) return;
				if (String(data.status || '').toUpperCase() !== 'STARTED') return;
				const jobId = String(data.job_id || '').trim();
				setBulkSubmitLoading(true);
				setBulkSubmitStopping(Boolean(data.cancel_requested));
				setBulkSubmitJobId(jobId || null);
				void pollBulkSubmitJob(jobId || null);
			} catch {
				// 자동 복구 실패는 무시하고 수동 실행을 허용한다.
			}
		};
		void resumeBulkSubmitIfNeeded();
		return () => {
			cancelled = true;
		};
	}, [apiBaseUrl, bulkSubmitLoading, isAdminRole, pollBulkSubmitJob, roleProtectedGet]);

	const runBulkSubmit = useCallback(async () => {
		if (!isAdminRole) {
			setActionError('운영관리자 이상만 승인건 일괄 자동 게시를 실행할 수 있습니다.');
			return;
		}
		if (bulkSubmitLoading) {
			await requestBulkSubmitStop();
			return;
		}
		if (!window.confirm('현재 승인되어 있고 아직 게시되지 않은 답글을 일괄 자동 게시할까요?')) return;
		setBulkSubmitLoading(true);
		setBulkSubmitStopping(false);
		setBulkSubmitJobId(null);
		setActionMessage(null);
		setActionError(null);
		try {
			const requestConfig = await buildReplyHostCdpRequestConfig(apiBaseUrl);
			const res = await roleProtectedPost<ReviewReplyDraftBulkSubmitJobResponse>(
				`${apiBaseUrl}/reviews/reply-drafts/bulk-submit/start`,
				{ limit: 0 },
				requestConfig,
			);
			const data = res.data as ReviewReplyDraftBulkSubmitJobResponse;
			const jobId = String(data.job_id || '').trim();
			if (String(data.status || '').toUpperCase() === 'STARTED' && jobId) {
				setBulkSubmitJobId(jobId);
				const startBase = `승인 답글 자동 게시 진행 중: 처리 ${data.processed}건, 성공 ${data.succeeded}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`;
				const startExtra = formatExistingReplySyncSummary(data.existing_reply_completed, data.existing_reply_enrichment, data.terminal_completed, data.succeeded);
				setActionMessage(startExtra ? `${startBase} (${startExtra})` : startBase);
				await pollBulkSubmitJob(jobId);
				return;
			}
			setBulkSubmitLoading(false);
			setBulkSubmitStopping(false);
			setBulkSubmitJobId(null);
			if (String(data.status || '').toUpperCase() === 'BLOCKED') {
				setActionError(String(data.detail || '자동 게시 가능 대상이 없습니다.'));
				await loadWorkbench(activeProductUrl, dateFrom, dateTo);
				return;
			}
			setActionMessage(String(data.detail || '자동 게시할 승인 답글이 없습니다.'));
			await loadWorkbench(activeProductUrl, dateFrom, dateTo);
		} catch (error: any) {
			setActionError(normalizeReviewReplyActionError(error, '승인 답글 자동 게시에 실패했습니다.'));
			setBulkSubmitLoading(false);
			setBulkSubmitStopping(false);
			setBulkSubmitJobId(null);
		}
	}, [activeProductUrl, apiBaseUrl, bulkSubmitLoading, dateFrom, dateTo, isAdminRole, loadWorkbench, pollBulkSubmitJob, requestBulkSubmitStop, roleProtectedPost]);

	const buildBulkStageRequestPayload = useCallback(
		(stage: ReviewReplyBulkStage) => ({
			stage,
			product_url: activeProductUrl || undefined,
			date_from: dateFrom || undefined,
			date_to: dateTo || undefined,
			status_filter: statusFilter,
			has_rejection_history_only: rejectionHistoryOnly || undefined,
			rating_filters: [...ratingFilters],
			model: selectedModel,
			style_level: styleLevel,
			style_controls: styleLevel === 6 ? customControls : undefined,
			max_pages: 30,
		}),
		[activeProductUrl, customControls, dateFrom, dateTo, ratingFilters, rejectionHistoryOnly, selectedModel, statusFilter, styleLevel],
	);

	const loadBulkStagePreview = useCallback(async () => {
		if (!isSuperAdminRole) {
			setBulkStagePreview(null);
			return;
		}
		setBulkStagePreviewLoading(true);
		try {
			const requestConfig = {
				params: {
					product_url: activeProductUrl || undefined,
					date_from: dateFrom || undefined,
					date_to: dateTo || undefined,
					status_filter: statusFilter,
					has_rejection_history_only: rejectionHistoryOnly || undefined,
					rating_filters: [...ratingFilters],
				},
				paramsSerializer: { serialize: serializeQueryParams },
				timeout: 60000,
			};
			const res = await roleProtectedGet<ReviewReplyBulkStagePreviewResponse>(`${apiBaseUrl}/reviews/reply-bulk-stage/preview`, requestConfig);
			setBulkStagePreview(res.data as ReviewReplyBulkStagePreviewResponse);
		} catch (error: any) {
			setActionError(String(error?.response?.data?.detail ?? error?.message ?? '일괄 단계 미리보기를 불러오지 못했습니다.'));
		} finally {
			setBulkStagePreviewLoading(false);
		}
	}, [activeProductUrl, apiBaseUrl, dateFrom, dateTo, isSuperAdminRole, ratingFilters, rejectionHistoryOnly, roleProtectedGet, statusFilter]);

	const pollBulkStageJob = useCallback(
		async (jobId?: string | null) => {
			const targetJobId = String(jobId || '').trim();
			let lastMessage = '';
			let transientErrorCount = 0;
			let lastProcessed: number | null = null;
			let deadline = Date.now() + BULK_JOB_POLL_TIMEOUT_MS;
			while (Date.now() < deadline) {
				let data: ReviewReplyBulkStageJobResponse;
				try {
					const res = await roleProtectedGet<ReviewReplyBulkStageJobResponse>(`${apiBaseUrl}/reviews/reply-bulk-stage/status`, {
						params: targetJobId ? { job_id: targetJobId } : undefined,
					});
					data = res.data as ReviewReplyBulkStageJobResponse;
					transientErrorCount = 0;
				} catch (error: any) {
					if (isTransientPollingError(error) && transientErrorCount < 5) {
						transientErrorCount += 1;
						const retryMessage = `슈퍼관리자 일괄 단계 상태 확인이 잠시 지연되었습니다. 자동으로 다시 확인합니다. (${transientErrorCount}/5)`;
						if (retryMessage !== lastMessage) {
							setActionMessage(retryMessage);
							lastMessage = retryMessage;
						}
						await new Promise((resolve) => window.setTimeout(resolve, BULK_JOB_POLL_INTERVAL_MS));
						continue;
					}
					throw error;
				}
				const label = String(data.stage_label || (data.stage ? REVIEW_REPLY_BULK_STAGE_LABELS[data.stage] : '일괄 단계 작업'));
				const detail = String(data.detail || '').trim();
				if (String(data.status || '').toUpperCase() === 'STARTED') {
					const jobId = String(data.job_id || targetJobId || '').trim();
					if (jobId) setBulkStageJobId(jobId);
					setBulkStageRunning(true);
					setBulkStageStopping(Boolean(data.cancel_requested));
					setBulkStageRunningStage((data.stage as ReviewReplyBulkStage | null) || null);
					if (lastProcessed === null) setActionError(null);
					if (lastProcessed !== Number(data.processed || 0)) {
						lastProcessed = Number(data.processed || 0);
						deadline = Date.now() + BULK_JOB_POLL_TIMEOUT_MS;
					}
					const progressBase = data.cancel_requested
						? formatBulkStageProgressMessage(label, data, '중지 요청 중')
						: formatBulkStageProgressMessage(label, data, '진행 중');
					const progressExtra = formatExistingReplySyncSummary(data.existing_reply_completed, data.existing_reply_enrichment, data.terminal_completed, data.succeeded);
					const progressMessage = !data.cancel_requested && progressExtra ? `${progressBase} (${progressExtra})` : progressBase;
					if (progressMessage !== lastMessage) {
						setActionMessage(progressMessage);
						lastMessage = progressMessage;
					}
					await new Promise((resolve) => window.setTimeout(resolve, BULK_JOB_POLL_INTERVAL_MS));
					continue;
				}
				setBulkStageRunning(false);
				setBulkStageStopping(false);
				setBulkStageJobId(null);
				setBulkStageRunningStage(null);
				if (String(data.status || '').toUpperCase() === 'FAILED') {
					setActionError(detail || `${label}에 실패했습니다.`);
				} else if (String(data.status || '').toUpperCase() === 'CANCELLED') {
					const cancelBase = data.stage === 'ai_review' || data.stage === 'ai_recheck'
						? `${label} 중단됨: 통과 ${data.succeeded}건, 보류 ${Number(data.held || 0)}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`
						: `${label} 중단됨: 성공 ${data.succeeded}건, 실패 ${data.failed}건, 스킵 ${data.skipped}건`;
					const cancelExtra = formatExistingReplySyncSummary(data.existing_reply_completed, data.existing_reply_enrichment, data.terminal_completed, data.succeeded);
					setActionMessage(cancelExtra ? `${cancelBase} (${cancelExtra})` : cancelBase);
				} else if (data.processed > 0 || data.succeeded > 0 || data.failed > 0 || data.skipped > 0) {
					setActionMessage(formatBulkStageActionMessage(data));
				} else {
					setActionMessage(detail || `${label} 대상이 없습니다.`);
				}
				await loadWorkbench(activeProductUrl, dateFrom, dateTo);
				await loadBulkStagePreview();
				return;
			}
			setBulkStageRunning(false);
			setBulkStageStopping(false);
			setBulkStageJobId(null);
			setBulkStageRunningStage(null);
			setActionError('슈퍼관리자 일괄 단계 작업이 30분 동안 진행되지 않아 화면 확인을 멈췄습니다. 새로고침해 서버 작업 상태를 확인해 주세요.');
		},
		[activeProductUrl, apiBaseUrl, dateFrom, dateTo, loadBulkStagePreview, loadWorkbench, roleProtectedGet],
	);

	useEffect(() => {
		if (!isSuperAdminRole || bulkStageRunning) return;
		let cancelled = false;
		const resumeBulkStageIfNeeded = async () => {
			try {
				const res = await roleProtectedGet<ReviewReplyBulkStageJobResponse>(`${apiBaseUrl}/reviews/reply-bulk-stage/status`);
				const data = res.data as ReviewReplyBulkStageJobResponse;
				if (cancelled) return;
				if (String(data.status || '').toUpperCase() !== 'STARTED') return;
				const jobId = String(data.job_id || '').trim();
				setBulkStageRunning(true);
				setBulkStageStopping(Boolean(data.cancel_requested));
				setBulkStageJobId(jobId || null);
				setBulkStageRunningStage((data.stage as ReviewReplyBulkStage | null) || null);
				void pollBulkStageJob(jobId || null);
			} catch {
				// 자동 복구 실패는 무시한다.
			}
		};
		void resumeBulkStageIfNeeded();
		return () => {
			cancelled = true;
		};
	}, [apiBaseUrl, bulkStageRunning, isSuperAdminRole, pollBulkStageJob, roleProtectedGet]);

	useEffect(() => {
		if (!isSuperAdminRole) return;
		void loadBulkStagePreview();
	}, [isSuperAdminRole, loadBulkStagePreview]);

	const runBulkStage = useCallback(
		async (stage: ReviewReplyBulkStage) => {
			if (!isSuperAdminRole) {
				setActionError('슈퍼관리자만 단계별 일괄 적용을 실행할 수 있습니다.');
				return;
			}
			if (bulkStageRunning) {
				if (bulkStageRunningStage !== stage) return;
				if (bulkStageStopping) return;
				setBulkStageStopping(true);
				setActionError(null);
				try {
					const res = await roleProtectedPost<ReviewReplyBulkStageJobResponse>(
						`${apiBaseUrl}/reviews/reply-bulk-stage/stop`,
						{ job_id: bulkStageJobId || undefined },
						undefined,
					);
					const data = res.data as ReviewReplyBulkStageJobResponse;
					const jobId = String(data.job_id || bulkStageJobId || '').trim();
					if (jobId) setBulkStageJobId(jobId);
					if (data.cancel_requested && String(data.status || '').toUpperCase() === 'STARTED') {
						setActionMessage('슈퍼관리자 일괄 단계 중지 요청을 보냈습니다. 현재 처리 중인 건까지 마무리한 뒤 멈춥니다.');
						return;
					}
					setBulkStageStopping(false);
					if (String(data.status || '').toUpperCase() !== 'STARTED') {
						setBulkStageRunning(false);
						setBulkStageJobId(null);
						setBulkStageRunningStage(null);
					}
					if (String(data.detail || '').trim()) {
						setActionMessage(String(data.detail));
					}
					return;
				} catch (error: any) {
					setBulkStageStopping(false);
					setActionError(normalizeReviewReplyActionError(error, '슈퍼관리자 일괄 단계 중지 요청에 실패했습니다.'));
					return;
				}
			}
			const countMap = {
				generate: Number(bulkStagePreview?.generate_count || 0),
				ai_review: Number(bulkStagePreview?.ai_review_count || 0),
				ai_recheck: Number(bulkStagePreview?.ai_recheck_count || 0),
				approve: Number(bulkStagePreview?.approve_count || 0),
				reject: Number(bulkStagePreview?.reject_count || 0),
				submit: Number(bulkStagePreview?.submit_count || 0),
				seller_recheck: Number(bulkStagePreview?.seller_recheck_count || 0),
				backfill: Number(bulkStagePreview?.backfill_count || 0),
			};
			const targetCount = countMap[stage];
			const label = REVIEW_REPLY_BULK_STAGE_LABELS[stage];
			if (targetCount <= 0) {
				setActionError(`${label} 대상이 없습니다.`);
				return;
			}
			const summary = String(bulkStagePreview?.filter_summary || '').trim();
			if (!window.confirm(`${label}을(를) 현재 필터 기준으로 일괄 적용할까요?\n대상 ${targetCount}건\n${summary}`.trim())) return;
			setBulkStageRunning(true);
			setBulkStageStopping(false);
			setBulkStageJobId(null);
			setBulkStageRunningStage(stage);
			setActionMessage(null);
			setActionError(null);
			try {
				const requestConfig = stage === 'backfill' || stage === 'seller_recheck' || stage === 'submit' ? await buildReplyHostCdpRequestConfig(apiBaseUrl) : undefined;
				const res = await roleProtectedPost<ReviewReplyBulkStageJobResponse>(
					`${apiBaseUrl}/reviews/reply-bulk-stage/start`,
					buildBulkStageRequestPayload(stage),
					requestConfig,
				);
				const data = res.data as ReviewReplyBulkStageJobResponse;
				const jobId = String(data.job_id || '').trim();
				if (String(data.status || '').toUpperCase() === 'STARTED' && jobId) {
					setBulkStageJobId(jobId);
					const startBase = formatBulkStageProgressMessage(label, data, '진행 중');
					const startExtra = formatExistingReplySyncSummary(data.existing_reply_completed, data.existing_reply_enrichment, data.terminal_completed, data.succeeded);
					setActionMessage(startExtra ? `${startBase} (${startExtra})` : startBase);
					await pollBulkStageJob(jobId);
					return;
				}
				setBulkStageRunning(false);
				setBulkStageStopping(false);
				setBulkStageJobId(null);
				setBulkStageRunningStage(null);
				setActionMessage(String(data.detail || `${label} 대상이 없습니다.`));
				await loadWorkbench(activeProductUrl, dateFrom, dateTo);
				await loadBulkStagePreview();
			} catch (error: any) {
				setActionError(normalizeReviewReplyActionError(error, `${label} 실행에 실패했습니다.`));
				setBulkStageRunning(false);
				setBulkStageStopping(false);
				setBulkStageJobId(null);
				setBulkStageRunningStage(null);
			}
		},
		[activeProductUrl, apiBaseUrl, buildBulkStageRequestPayload, bulkStageJobId, bulkStagePreview, bulkStageRunning, bulkStageRunningStage, bulkStageStopping, dateFrom, dateTo, isSuperAdminRole, loadBulkStagePreview, loadWorkbench, pollBulkStageJob, roleProtectedPost],
	);

	const selectedTrackedProduct = useMemo(
		() => trackedProducts.find((item) => item.productUrl === activeProductUrl) ?? null,
		[activeProductUrl, trackedProducts],
	);
	const moveToAnalysis = useCallback(() => {
		onNavigate(
			buildReviewAnalysisPath(window.location.pathname, {
				productUrl: activeProductUrl || undefined,
				fromYmd: dateFrom,
				toYmd: dateTo,
			}),
		);
	}, [activeProductUrl, dateFrom, dateTo, onNavigate]);

	const selectedPreset = useMemo(() => {
		const presets = presetRecommendation?.presets || [];
		return presets.find((item) => item.level === styleLevel) ?? null;
	}, [presetRecommendation, styleLevel]);

	const activeControls = useMemo(
		() => (styleLevel === 6 ? customControls : selectedPreset?.controls || customControls),
		[customControls, selectedPreset, styleLevel],
	);

	const dashboard = workbench?.dashboard || {
		total_reviews: 0,
		new_reviews: 0,
		completed_count: 0,
		enrichment_target_count: 0,
		unreplied_count: 0,
		draft_pending_count: 0,
		approved_count: 0,
		rejected_count: 0,
		rejection_history_count: 0,
	};

	const workflowFlow: Array<{ id: ReviewStatusFilter; label: string; actionBefore?: string }> = [
		{ id: 'all', label: '전체' },
		{ id: 'unwritten', label: '미작성', actionBefore: '수집' },
		{ id: 'ai_review_waiting', label: 'AI 검증 대기', actionBefore: '답글 작성' },
		{ id: 'approval_waiting', label: '승인 대기', actionBefore: 'AI 검증' },
		{ id: 'approved', label: '승인 완료', actionBefore: '승인' },
		{ id: 'posted', label: '게시 완료', actionBefore: '게시' },
	];
	const statusFilterCounts = useMemo(
		(): Record<string, number> => ({
			all: Number(dashboard.total_reviews || 0),
			unwritten: Number(dashboard.unwritten_count || 0),
			ai_review_waiting: Number(dashboard.ai_review_waiting_count || 0),
			ai_review_hold: Number(dashboard.ai_review_hold_count || 0),
			approval_waiting: Number(dashboard.approval_waiting_count || 0),
			approved: Number(dashboard.approved_count || 0),
			posted: Number(dashboard.posted_count || 0),
		}),
		[dashboard],
	);
	const workflowSubLabel = (id: ReviewStatusFilter): string => {
		if (id === 'unwritten') {
			const rewrite = Number(dashboard.rewrite_needed_count || 0);
			return rewrite > 0 ? ` (재작성 필요 ${rewrite})` : '';
		}
		if (id === 'posted') {
			const parts = [`ERP2 ${Number(dashboard.posted_erp2_count || 0)}`, `기존 ${Number(dashboard.posted_existing_count || 0)}`];
			const enrichment = Number(dashboard.posted_enrichment_count || 0);
			if (enrichment > 0) parts.push(`본문 보강 ${enrichment}`);
			return ` (${parts.join(' · ')})`;
		}
		return '';
	};
	const statsReady = !!workbench || !workbenchLoading;
	const actionNeededCount =
		['unwritten', 'ai_review_waiting', 'ai_review_hold', 'approval_waiting', 'approved'].reduce((sum, key) => sum + Number(statusFilterCounts[key] || 0), 0);
	const recentRange = defaultReviewAnalysisDateRange();
	const isStaleRange = dateTo < recentRange.from;
	const showRecentRange = () => {
		setDateFrom(recentRange.from);
		setDateTo(recentRange.to);
	};
	const openWorkFilter = (filter: ReviewStatusFilter) => {
		setStatusFilter(filter);
		setWorkArea('work');
	};
	const renderStatusKpi = (label: string, rawValue: number | undefined, tone: string, filter?: ReviewStatusFilter, hint?: string, emphasize = true) => {
		const value = Number(rawValue || 0);
		const content = (
			<>
				<div className="review-analysis-stat-label">{label}</div>
				<div className="review-analysis-stat-value">{statsReady ? `${value}건` : <span className="rw-skeleton" />}</div>
				{hint && value > 0 ? <div className="rw-kpi-hint">{hint}</div> : null}
			</>
		);
		const className = `review-analysis-stat rw-kpi ${tone}${emphasize && hint && value > 0 ? ' is-action' : ''}`;
		return filter ? (
			<button type="button" className={className} onClick={() => openWorkFilter(filter)}>
				{content}
			</button>
		) : (
			<div className={className}>{content}</div>
		);
	};
	const renderRating = (rating: number | string | null | undefined) => {
		const value = Number(rating);
		if (rating === null || rating === undefined || rating === '' || !Number.isFinite(value)) return '-';
		return <span className={value <= 2 ? 'rw-rating is-low' : 'rw-rating'}>{`★ ${value}`}</span>;
	};
	const allRatingsSelected = ratingFilters.length === REVIEW_ANALYSIS_RATINGS.length;
	const toggleAllRatingFilters = useCallback(() => {
		preserveWindowScroll(() => {
			setRatingFilters([...REVIEW_ANALYSIS_RATINGS]);
		});
	}, []);
	const toggleRatingFilter = useCallback((rating: ReviewRatingFilter) => {
		preserveWindowScroll(() => {
			setRatingFilters((prev) => {
				const next = prev.includes(rating) ? prev.filter((item) => item !== rating) : [...prev, rating];
				return REVIEW_ANALYSIS_RATINGS.filter((item) => next.includes(item));
			});
		});
	}, []);
	const toggleRejectionHistoryOnly = useCallback(() => {
		preserveWindowScroll(() => {
			setRejectionHistoryOnly((prev) => !prev);
		});
	}, []);
	const workbenchItems = useMemo(() => {
		return rawWorkbenchItems.filter((item) => {
			const matchesStatus =
				statusFilter === 'all' || item.reply_status === statusFilter || (item.workflow_stage || 'unwritten') === statusFilter;
			if (!matchesStatus) return false;
			if (rejectionHistoryOnly && !item.has_rejection_history) return false;
			const normalizedRating = normalizeReviewRatingFilterValue(item.rating);
			if (!normalizedRating) return false;
			return ratingFilters.includes(normalizedRating);
		});
	}, [rawWorkbenchItems, ratingFilters, rejectionHistoryOnly, statusFilter]);

	return (
		<div className="review-analysis-page rw-root">
			<div className="rw-page-tabs">
				<button
					type="button"
					className={`submenu-tab${pageTab === 'workbench' ? ' submenu-tab-active' : ''}`}
					onClick={() => setPageTab('workbench')}
				>
					리뷰 업무
				</button>
				<button
					type="button"
					className={`submenu-tab${pageTab === 'knowledge' ? ' submenu-tab-active' : ''}`}
					onClick={() => setPageTab('knowledge')}
				>
					지식 검증
				</button>
			</div>
			{pageTab === 'knowledge' ? (
				<>
					<section className="card rw-panel" aria-label="knowledge-moved-notice">
						<div className="rw-panel-title">지식 검증은 지식 관리로 이동했습니다</div>
						<div className="rw-setting-note">기존 검증 기록은 그대로 유지됩니다.</div>
						<div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
							<a className="btn-primary" href={KNOWLEDGE_MANAGEMENT_PATH}>
								지식 관리 열기
							</a>
							<button type="button" className="btn-ghost" aria-expanded={legacyKnowledgeOpen} onClick={() => setLegacyKnowledgeOpen((v) => !v)}>
								{legacyKnowledgeOpen ? '기존 화면 닫기' : '기존 화면 열기 (전환 기간)'}
							</button>
						</div>
					</section>
					{legacyKnowledgeOpen ? (
						<React.Suspense fallback={<div className="rw-empty">불러오는 중…</div>}>
							<ReviewKnowledgeValidationPanel
								apiBaseUrl={apiBaseUrl}
								roleProtectedGet={roleProtectedGet}
								roleProtectedPost={roleProtectedPost}
							/>
						</React.Suspense>
					) : null}
				</>
			) : null}
			<div style={{ display: pageTab === 'workbench' ? 'contents' : 'none' }}>
			<header className="rw-header">
				<div>
					<h2 className="rw-title">리뷰 작업 대시보드</h2>
					{activeProductUrl ? (
						<div className="rw-chips">
							<span className="rw-chip">
								{`선택 상품 필터: ${selectedTrackedProduct?.productTitle || selectedTrackedProduct?.productUrl || activeProductUrl}`}
								<button type="button" className="rw-chip-btn" aria-label="상품 필터 해제" onClick={() => setSelectedProductUrl('')}>
									✕
								</button>
							</span>
						</div>
					) : null}
					{trackedError ? <div className="review-analysis-inline-error">{trackedError}</div> : null}
				</div>
				<div className="rw-header-filters">
					<label className="rw-field">
						<span>상품</span>
						<select
							aria-label="대상 추적 상품"
							className="review-input"
							value={selectedProductUrl}
							onChange={(e) => setSelectedProductUrl(e.target.value)}
							disabled={trackedLoading || trackedProducts.length === 0}
						>
							{trackedProducts.length === 0 ? <option value="">추적 상품 없음</option> : <option value="">상품별 보기 선택</option>}
							{trackedProducts.map((item) => (
								<option key={item.productUrl} value={item.productUrl}>
									{item.productTitle || item.productUrl}
								</option>
							))}
						</select>
					</label>
					<div className="rw-date">
						<SalesDateRangeControls
							fromYmd={dateFrom}
							toYmd={dateTo}
							onChange={({ fromYmd, toYmd }) => {
								setDateFrom(fromYmd);
								setDateTo(toYmd);
							}}
							compact
						/>
					</div>
					<button type="button" className="btn-ghost" onClick={moveToAnalysis}>
						리뷰 분석에서 보기
					</button>
				</div>
			</header>

			<nav aria-label="리뷰 업무 화면" className="rw-tabs">
				{REVIEW_WORK_AREAS.map((area) => {
					const badge = area.id === 'work' ? actionNeededCount : area.id === 'history' ? Number(dashboard.rejection_history_count || 0) : 0;
					return (
						<button key={area.id} type="button" className="rw-tab" aria-pressed={workArea === area.id} onClick={() => setWorkArea(area.id)}>
							{area.label}
							{badge > 0 ? (
								<span className={area.id === 'work' ? 'rw-badge' : 'rw-badge is-muted'} aria-hidden="true">
									{badge.toLocaleString()}
								</span>
							) : null}
						</button>
					);
				})}
			</nav>

			<div style={workAreaStyle('status')}>
			<section className={actionNeededCount > 0 ? 'rw-hero' : 'rw-hero is-clear'} aria-label="처리 필요 요약">
				<div>
					<div className="rw-hero-label">{actionNeededCount > 0 ? '지금 처리할 리뷰' : '이 기간에 처리할 리뷰가 없습니다'}</div>
					<div className="rw-hero-value">
						{statsReady ? actionNeededCount.toLocaleString() : <span className="rw-skeleton" />}
						<small>건</small>
					</div>
					<div className="rw-hero-meta">
						{`조회 기간 ${dateFrom} ~ ${dateTo} · 전체 ${Number(dashboard.total_reviews || 0).toLocaleString()}건`}
						{latestCollect ? ` · 최근 자동 수집 ${formatCollectTime(latestCollect.finished_at || latestCollect.started_at)}` : ''}
					</div>
				</div>
				<div className="rw-hero-actions">
					{isStaleRange ? (
						<button type="button" className="btn-ghost rw-hero-cta" onClick={showRecentRange}>
							최근 7일 보기
						</button>
					) : null}
					<button type="button" className="btn-primary rw-hero-cta" onClick={() => setWorkArea('work')}>
						리뷰 작업 시작
					</button>
				</div>
			</section>

			<section className="rw-kpi-grid" aria-label="단계별 리뷰 건수">
				{renderStatusKpi('새로운 리뷰', Number(dashboard.new_reviews || 0), 'tone-slate')}
				{renderStatusKpi('미작성', statusFilterCounts.unwritten, 'tone-amber', 'unwritten', '초안 생성 필요')}
				{renderStatusKpi('AI 검증 대기', statusFilterCounts.ai_review_waiting, 'tone-violet', 'ai_review_waiting', 'AI 검증 필요')}
				{renderStatusKpi('승인 대기', statusFilterCounts.approval_waiting, 'tone-blue', 'approval_waiting', '관리자 승인 필요')}
				{renderStatusKpi('승인 완료', statusFilterCounts.approved, 'tone-teal', 'approved', '게시 대기')}
				{renderStatusKpi('게시 완료', statusFilterCounts.posted, 'tone-green', 'posted', `ERP2 ${Number(dashboard.posted_erp2_count || 0).toLocaleString()} · 기존 ${Number(dashboard.posted_existing_count || 0).toLocaleString()}`, false)}
			</section>

			<section className="rw-kpi-grid is-alerts" aria-label="확인 필요">
				<button
					type="button"
					className={`review-analysis-stat rw-kpi tone-amber${Number(statusFilterCounts.ai_review_hold || 0) > 0 ? ' is-action' : ''}`}
					aria-label="사람 검토 필요 AI 보류"
					title={REVIEW_WORKFLOW_STAGE_DESCRIPTIONS.ai_review_hold}
					style={Number(statusFilterCounts.ai_review_hold || 0) > 0 ? { borderColor: 'rgba(251, 191, 36, 0.7)' } : undefined}
					onClick={() => openWorkFilter('ai_review_hold')}
				>
					<div className="review-analysis-stat-label">AI 검증 보류/불가 · 사람 검토 필요</div>
					<div className="review-analysis-stat-value">{statsReady ? `${statusFilterCounts.ai_review_hold}건` : <span className="rw-skeleton" />}</div>
				</button>
				<button
					type="button"
					className={`review-analysis-stat rw-kpi tone-red${Number(dashboard.rejection_history_count || 0) > 0 ? ' is-action' : ''}`}
					onClick={() => setWorkArea('history')}
				>
					<div className="review-analysis-stat-label">반려 이력 있음</div>
					<div className="review-analysis-stat-value">{statsReady ? `${dashboard.rejection_history_count}건` : <span className="rw-skeleton" />}</div>
				</button>
			</section>

			<section className="card rw-panel review-collect-status-panel">
				<div className="rw-panel-head">
					<div className="rw-panel-title">
						수집 상태
						{collectTrackedLoading ? <span className="rw-count">수집 중…</span> : null}
					</div>
					<button
						type="button"
						className="btn-ghost"
						aria-label="수집 상태 토글"
						onClick={() => setCollectStatusCollapsed((prev) => !prev)}
					>
						{collectStatusCollapsed ? '펼치기' : '접기'}
					</button>
				</div>
				{latestCollect ? (
					<div className="rw-collect-latest">
						<span className={`rw-dot ${String(latestCollect.status || '').toUpperCase() === 'SUCCESS' ? 'is-ok' : 'is-warn'}`} />
						{`최근 자동 수집 ${formatCollectTime(latestCollect.finished_at || latestCollect.started_at)} · ${String(latestCollect.status || '').toUpperCase() === 'SUCCESS' ? '성공' : String(latestCollect.status || '-')} · 리뷰 ${Number(latestCollect.rows_written || 0).toLocaleString()}건`}
					</div>
				) : null}
				{collectStatusCollapsed ? null : collectStatusItems.length === 0 ? (
					<div className="card-caption">이번 접속에서 실행한 수동 수집 결과가 없습니다.</div>
				) : (
					<div className="review-analysis-list" aria-label="review-collect-status-list">
						{collectStatusItems.map((item) => (
							<div key={item.product_url} className="review-analysis-list-row">
								<div className="review-collect-status-main">
									<div>{item.product_title || item.product_url}</div>
									<span>{item.detail || '-'}</span>
								</div>
								<span className={`review-status-pill ${replyCollectStatusClassName(item.status)}`}>{item.status_label}</span>
							</div>
						))}
					</div>
				)}
			</section>
			</div>

			<div style={workAreaStyle('settings')}>
			<div className="rw-settings-grid">
				<section className="card rw-panel" aria-label="답글 생성 설정">
					<div className="rw-panel-title">답글 생성 모델</div>
					<label className="rw-field">
						<span>모델</span>
						<select aria-label="답글 생성 모델" className="review-input" value={selectedModel} onChange={(e) => void changeReplyModel(e.target.value)}>
							{REPLY_MODEL_OPTIONS.map((item) => (
								<option key={item.value} value={item.value}>{item.label}</option>
							))}
						</select>
					</label>
					<div className="rw-setting-note">
						{REPLY_MODEL_OPTIONS.find((item) => item.value === selectedModel)?.note || '모델 규격에 맞춰 자동 조정됩니다.'}
						{' · 자동 초안에도 적용'}
					</div>
					{replyModelSaveError ? <div className="review-analysis-inline-error">{replyModelSaveError}</div> : null}
					<label className="rw-field" style={{ minWidth: 0, maxWidth: 160 }}>
						<span>1회 생성 건수</span>
						<input
							aria-label="생성 건수"
							className="review-input"
							type="number"
							min={1}
							max={30}
							value={batchSize}
							onChange={(e) => setBatchSize(Number(e.target.value || 10))}
						/>
					</label>
					{selectedTrackedProduct ? (
						<div className="rw-setting-note">
							<strong style={{ color: '#e2e8f0' }}>연결 키워드</strong> {selectedTrackedProduct.keywords.join(', ') || '-'}
						</div>
					) : null}
				</section>

				<section className="card rw-panel" aria-label="답글 스타일">
					<div className="rw-panel-head">
						<div className="rw-panel-title">답글 스타일</div>
						<span className="rw-count">{selectedPreset?.name || ''}</span>
					</div>
					<div className="rw-level-grid" role="group" aria-label="답글 스타일 단계">
						{(presetRecommendation?.presets || []).map((preset) => (
							<button
								key={preset.id}
								type="button"
								aria-pressed={preset.level === styleLevel}
								className={preset.level === styleLevel ? 'rw-level is-active' : 'rw-level'}
								onClick={() => {
									setStyleLevel(preset.level);
									if (preset.id !== 'custom') setCustomControls({ ...(preset.controls || {}) });
								}}
							>
								<span>{preset.id === 'custom' ? '사용자정의' : `${preset.level}단계`}</span>
								<strong>{preset.name}</strong>
							</button>
						))}
					</div>
					<div className="rw-preset-summary">{presetLoading ? '불러오는 중…' : selectedPreset?.summary || '프리셋 정보가 없습니다.'}</div>
					<div className="rw-meter-list">
						{STYLE_CONTROL_IDS.map((controlId) => {
							const score = Number(activeControls[controlId] ?? 3);
							return (
								<div key={controlId} className="rw-meter-row">
									<span>{labelReviewStyleControl(controlId)}</span>
									{styleLevel === 6 ? (
										<select
											aria-label={`스타일 ${labelReviewStyleControl(controlId)}`}
											className="review-control-select"
											value={activeControls[controlId] ?? 3}
											onChange={(e) => setCustomControls((prev) => ({ ...prev, [controlId]: Number(e.target.value || 3) }))}
										>
											{[1, 2, 3, 4, 5].map((option) => (
												<option key={option} value={option}>{option}</option>
											))}
										</select>
									) : (
										<span className="rw-meter" aria-label={`${labelReviewStyleControl(controlId)} ${score}/5`}>
											{[1, 2, 3, 4, 5].map((step) => (
												<i key={step} className={step <= score ? 'is-on' : undefined} />
											))}
											<strong>{`${score}/5`}</strong>
										</span>
									)}
								</div>
							);
						})}
					</div>
				</section>
			</div>

			<section className="card rw-panel" aria-label="스타일 코퍼스">
				<div className="rw-panel-title">스타일 학습 현황</div>
				{presetError ? <div className="review-analysis-inline-error">{presetError}</div> : null}
				{corpusError ? (
					<div className="review-analysis-inline-error" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
						{corpusError}
						<button type="button" className="btn-ghost" onClick={() => { void loadPresetRecommendation(activeProductUrl); void loadCorpusSummary(activeProductUrl); }}>
							다시 시도
						</button>
					</div>
				) : null}
				<div className="rw-mini-grid">
					<div className="rw-mini"><div className="review-analysis-stat-label">학습 코퍼스</div><div className="review-analysis-stat-value">{corpusLoading ? <span className="rw-skeleton" /> : (corpusSummary ? `${corpusSummary.total_examples ?? 0}건` : '-')}</div></div>
					<div className="rw-mini"><div className="review-analysis-stat-label">실제 답글 / 승인 초안</div><div className="review-analysis-stat-value">{corpusSummary ? `${corpusSummary.source_counts?.actual_reply ?? 0} / ${corpusSummary.source_counts?.approved_draft ?? 0}` : '-'}</div></div>
					<div className="rw-mini"><div className="review-analysis-stat-label">중복 템플릿</div><div className="review-analysis-stat-value">{corpusSummary ? `${corpusSummary.duplicate_examples ?? 0}건` : '-'}</div></div>
					<div className="rw-mini"><div className="review-analysis-stat-label">현재 프리셋</div><div className="review-analysis-stat-value">{selectedPreset?.name || '-'}</div></div>
				</div>
				{(presetRecommendation?.recommended_fields || []).length > 0 ? (
					<div className="rw-guide-list">
						{(presetRecommendation?.recommended_fields || []).map((field) => (
							<div key={field.id} className="rw-guide">
								<strong>{field.label}</strong>
								<div>{field.description}</div>
								<div className="review-analysis-field-why">{field.why}</div>
							</div>
						))}
					</div>
				) : null}
			</section>
			</div>

			<div style={workAreaStyle('work')}>
			<section className="card rw-panel">
				<div className="rw-actionbar">
					<div className="rw-action-group is-primary">
						<span className="rw-group-label">초안</span>
						<button type="button" className="btn-primary" onClick={() => void runGenerateBatch()} disabled={generateLoading}>{generateLoading ? '초안 생성 중...' : '신규 리뷰 초안 생성'}</button>
						<button type="button" className="btn-ghost" onClick={() => void runRegeneratePendingDrafts()} disabled={regenerateLoading || rawWorkbenchItems.filter((item) => item.reply_status === 'pending' && item.draft_id).length === 0}>{regenerateLoading ? '재생성 중...' : '검토대기 초안 재생성'}</button>
					</div>
					{isOpsAdminRole ? (
						<div className="rw-action-group is-publish">
							<span className="rw-group-label">게시</span>
							<button type="button" className="btn-primary" onClick={() => void runBulkSubmit()} disabled={bulkSubmitLoading && bulkSubmitStopping}>{bulkSubmitLoading ? (bulkSubmitStopping ? '승인건 자동 게시 중지 요청 중...' : '승인건 자동 게시 중지') : '승인건 일괄 자동 게시'}</button>
						</div>
					) : null}
					<div className="rw-action-group">
						<span className="rw-group-label">수집</span>
						<button type="button" className="btn-ghost" onClick={() => void runCollectForAll()} disabled={trackedProducts.length === 0 || collectTrackedLoading}>{collectTrackedLoading ? '전체 상품 수집 중...' : '전체 상품 리뷰 수집'}</button>
						<button type="button" className="btn-ghost" onClick={() => void runReplyBackfill()} disabled={replyBackfillLoading}>{replyBackfillLoading ? '본문 보강 중...' : '답글 본문 보강'}</button>
					</div>
					<div className="rw-action-group">
						<span className="rw-group-label">파일</span>
						<input
							aria-label="스마트스토어 리뷰 파일"
							className="review-input rw-file-input"
							type="file"
							accept=".csv,.xlsx,.xls"
							onChange={(e) => setReviewUploadFile(e.target.files?.[0] ?? null)}
						/>
						<button type="button" className="btn-ghost" onClick={() => void runImportSmartstoreFile()} disabled={!reviewUploadFile || importLoading}>{importLoading ? '업로드 중...' : '스마트스토어 리뷰 업로드'}</button>
					</div>
					<span className="rw-spacer" />
					<button type="button" className="btn-ghost" aria-label="리뷰 목록 새로고침" title="리뷰 목록 새로고침" onClick={() => void loadWorkbench(activeProductUrl, dateFrom, dateTo)} disabled={workbenchLoading}>↻ 새로고침</button>
				</div>
				<details className="rw-details">
					<summary>수집·업로드 안내</summary>
					<div className="rw-setting-note">리뷰 수집은 선택 상품과 무관하게 전체 활성 추적 상품을 현재 조회 기간 기준으로 순차 수집합니다. 과거 대량 보강은 스마트스토어센터 리뷰관리에서 기간을 선택해 내려받은 CSV/XLSX를 업로드하세요. 상품번호가 추적 상품과 일치하면 실제 상품 URL로 저장하고, `답글여부=Y`인 리뷰만 판매자센터 본문 보강 대상으로 잡습니다.</div>
				</details>
				{actionMessage ? <div className="review-analysis-inline-success">{actionMessage}</div> : null}
				{actionError ? <div className="review-analysis-inline-error">{actionError}</div> : null}
				{collectTrackedLoading ? <div className="rw-setting-note">전체 상품 수집 중… 상품별 결과는 리뷰 현황에서 확인합니다.</div> : null}
			</section>

			<section className="card rw-panel">
				<div className="rw-panel-head">
					<div className="rw-panel-title">
						리뷰 목록
						<span className="rw-count">{`${workbenchItems.length.toLocaleString()}건`}</span>
					</div>
				</div>
				<div className="rw-filterbar">
				<div className="review-filter-row" role="group" aria-label="리뷰 상태 필터">
					{workflowFlow.map((item) => (
						<React.Fragment key={item.id}>
							{item.actionBefore ? <span className="rw-flow-sep" aria-hidden="true" title={item.actionBefore}>›</span> : null}
							<button
								type="button"
								aria-label={`리뷰 상태 필터 ${item.label}`}
								title={item.id === 'all' ? '조회 조건에 맞는 전체 리뷰입니다.' : REVIEW_WORKFLOW_STAGE_DESCRIPTIONS[item.id as ReviewWorkflowStage]}
								className={statusFilter === item.id ? 'btn-primary review-filter-btn' : 'btn-ghost review-filter-btn'}
								onClick={() => setStatusFilter(item.id)}
							>
								{`${item.label} ${statusFilterCounts[item.id] ?? 0}건${workflowSubLabel(item.id)}`}
							</button>
						</React.Fragment>
					))}
				</div>
				<div className="review-filter-row" role="group" aria-label="리뷰 보조 필터">
					<button
						type="button"
						aria-label="리뷰 상태 필터 AI 보류/불가"
						title={`${REVIEW_WORKFLOW_STAGE_DESCRIPTIONS.ai_review_hold} AI 검증 단계에서 갈라진 상태로, 승인 대기에 포함하지 않습니다.`}
						className={statusFilter === 'ai_review_hold' ? 'btn-primary review-filter-btn' : 'btn-ghost review-filter-btn'}
						onClick={() => setStatusFilter('ai_review_hold')}
					>
						{`AI 검증 보류/불가 ${statusFilterCounts.ai_review_hold}건`}
					</button>
					<button
						type="button"
						aria-label="반려 이력 필터"
						title="현재 단계와 별개로 과거 반려 기록이 있는 리뷰만 봅니다."
						className={rejectionHistoryOnly ? 'btn-primary review-filter-btn' : 'btn-ghost review-filter-btn'}
						onClick={toggleRejectionHistoryOnly}
					>
						{`반려 이력 있음 ${Number(dashboard.rejection_history_count || 0)}건`}
					</button>
					<div className="review-form-field review-form-field-small" style={{ marginLeft: 'auto' }}>
						<span>평점</span>
						<div className="review-filter-row" role="group" aria-label="평점 필터">
							<button
								type="button"
								aria-label="평점 전체 선택"
								className={allRatingsSelected ? 'btn-primary review-filter-btn' : 'btn-ghost review-filter-btn'}
								onMouseDown={(e) => e.preventDefault()}
								onClick={toggleAllRatingFilters}
							>
								전체
							</button>
							{REVIEW_ANALYSIS_RATINGS.map((rating) => {
								const selected = ratingFilters.includes(rating);
								return (
									<button
										key={rating}
										type="button"
										aria-label={`평점 ${rating}점 선택`}
										className={selected ? 'btn-primary review-filter-btn' : 'btn-ghost review-filter-btn'}
										onMouseDown={(e) => e.preventDefault()}
										onClick={() => toggleRatingFilter(rating)}
									>
										{`${rating}점`}
									</button>
								);
							})}
						</div>
					</div>
				</div>
				</div>
				{isSuperAdminRole ? (
					<div className="review-collect-status-panel" aria-label="superadmin-bulk-stage-panel">
						<div className="review-collect-status-header">
							<div>
								<div className="card-title">슈퍼관리자 일괄 단계 적용</div>
								<div className="card-caption">
									{bulkStagePreviewLoading ? '현재 필터 기준 대상을 계산 중입니다.' : bulkStagePreview?.filter_summary || '현재 필터 기준 대상을 계산합니다.'}
								</div>
							</div>
							<div className="card-caption">
								{`필터 대상 ${Number(bulkStagePreview?.filtered_total || 0)}건`}
							</div>
						</div>
						{(() => {
							const countMap: Record<ReviewReplyBulkStage, number> = {
								generate: Number(bulkStagePreview?.generate_count || 0),
								ai_review: Number(bulkStagePreview?.ai_review_count || 0),
								ai_recheck: Number(bulkStagePreview?.ai_recheck_count || 0),
								approve: Number(bulkStagePreview?.approve_count || 0),
								reject: Number(bulkStagePreview?.reject_count || 0),
								submit: Number(bulkStagePreview?.submit_count || 0),
								seller_recheck: Number(bulkStagePreview?.seller_recheck_count || 0),
								backfill: Number(bulkStagePreview?.backfill_count || 0),
							};
							const isRunningStage = (stage: ReviewReplyBulkStage) => bulkStageRunning && bulkStageRunningStage === stage;
							const renderStageButton = (stage: ReviewReplyBulkStage) => {
								const running = isRunningStage(stage);
								return (
									<button
										key={stage}
										type="button"
										className={running ? 'btn-primary review-filter-btn' : 'btn-ghost review-filter-btn'}
										aria-label={`슈퍼관리자 일괄 단계 ${REVIEW_REPLY_BULK_STAGE_LABELS[stage]}`}
										title={REVIEW_REPLY_BULK_STAGE_DESCRIPTIONS[stage]}
										onClick={() => void runBulkStage(stage)}
										disabled={bulkStagePreviewLoading || (bulkStageRunning ? (!running || bulkStageStopping) : countMap[stage] <= 0)}
									>
										{running
											? bulkStageStopping
												? `${REVIEW_REPLY_BULK_STAGE_LABELS[stage]} 중지 요청 중...`
												: `${REVIEW_REPLY_BULK_STAGE_LABELS[stage]} 중지`
											: `${REVIEW_REPLY_BULK_STAGE_LABELS[stage]} ${countMap[stage]}건`}
									</button>
								);
							};
							const routineStages: ReviewReplyBulkStage[] = ['generate', 'ai_review', 'ai_recheck', 'approve', 'reject', 'submit'];
							if (isRunningStage('seller_recheck')) routineStages.push('seller_recheck');
							const showBackfill = countMap.backfill > 0 || isRunningStage('backfill');
							return (
								<>
									<div className="review-filter-row" role="group" aria-label="슈퍼관리자 일괄 단계 버튼">
										{routineStages.map(renderStageButton)}
									</div>
									{showBackfill ? (
										<div className="review-filter-row" role="group" aria-label="관리자 예외 처리">
											<span className="card-caption">관리자 예외 처리: 기존 답글은 확인됐지만 본문을 확보하지 못한 리뷰</span>
											{renderStageButton('backfill')}
											<button
												type="button"
												aria-label="답글 본문 보강 대상 보기"
												title={REVIEW_REPLY_BULK_STAGE_DESCRIPTIONS.backfill}
												className={statusFilter === 'enrichment_target' ? 'btn-primary review-filter-btn' : 'btn-ghost review-filter-btn'}
												onClick={() => setStatusFilter('enrichment_target')}
											>
												답글 본문 보강 대상 보기
											</button>
										</div>
									) : null}
								</>
							);
						})()}
						{bulkStageJobId ? <div className="card-caption">{`현재 작업 ID: ${bulkStageJobId}`}</div> : null}
					</div>
				) : null}
				{workbenchError ? <div className="review-analysis-inline-error">{workbenchError}</div> : null}
				{workbenchLoading ? (
					<div className="rw-empty">리뷰 목록을 불러오는 중...</div>
				) : workbenchItems.length === 0 ? (
					<div className="rw-empty">현재 조건에 맞는 리뷰가 없습니다.</div>
				) : (
					<div className="review-analysis-table-wrap">
						<table className="review-analysis-table" aria-label="review-workbench-table">
							<colgroup>
								<col className="review-col-date" />
								<col className="review-col-status" />
								<col className="review-col-rating" />
								<col className="review-col-review" />
								<col className="review-col-draft" />
								<col className="review-col-actions" />
							</colgroup>
							<thead>
								<tr>
									<th>작성일</th>
									<th>상태</th>
									<th>평점</th>
									<th>리뷰</th>
									<th>답글 초안 / 완료 답글</th>
									<th>작업</th>
								</tr>
							</thead>
							<tbody>
								{workbenchItems.map((item) => (
									<tr key={item.review_key}>
										<td>{formatDateYmdLabel(item.review_written_at)}</td>
										<td>
											<div className="review-status-stack">
												<span
													className={`review-status-pill ${replyStatusClassName(item.reply_status)}`}
													title={replyStatusDescription(item.reply_status)}
												>
													{item.reply_status_label}
												</span>
												{item.has_rejection_history ? (
													<span className="review-history-pill" title="현재 단계와 별개로 이전 반려 기록이 있습니다.">
														반려 이력 있음
													</span>
												) : null}
												{item.ai_review_needs_admin_review ? (
													<span
														className="review-ai-hold-pill"
														title={[
															item.ai_review_reason || 'AI 검증에서 관리자 확인이 필요하다고 판단했습니다.',
															...(item.ai_review_codes || []).map((code) => `code:${code}`),
														].join(' / ')}
													>
														{item.ai_review_verdict === 'UNAVAILABLE' ? 'AI 불가' : 'AI 보류'}
													</span>
												) : null}
												{(() => {
													const holdReasons = describeReviewHoldReasons(item);
													return holdReasons.length ? (
														<ul className="review-hold-reasons" aria-label={`검토 사유-${item.review_key}`}>
															{holdReasons.map((reason) => (
																<li key={reason}>{reason}</li>
															))}
														</ul>
													) : null;
												})()}
											</div>
										</td>
										<td>{renderRating(item.rating)}</td>
										<td className="review-cell-review">
											<div className="review-draft-review-cell">
												<div title={item.review_text}>{truncateDisplayText(item.review_text, 120, '…')}</div>
												<div className="review-draft-review-meta">{`옵션 ${item.option_text || '-'} / 작성자 ${item.reviewer_masked_id || '-'} / 상품 ${truncateDisplayText(item.product_title || item.product_url, 34, '…')}`}</div>
											</div>
										</td>
										<td className="review-cell-draft">
											<div className="review-draft-editor">
												{item.reply_status === 'completed' || item.reply_status === 'enrichment_target' ? (
													<div className="review-completed-reply" title={item.reply_text || (item.reply_exists_flag ? '실제 답글은 있으나 본문 보강 전입니다.' : '')}>
														{item.reply_text || (item.reply_exists_flag ? '실제 답글 있음, 본문 보강 대기' : '-')}
													</div>
												) : item.draft_id ? (
													<>
														<textarea aria-label={`draft-editor-${item.review_key}`} className="review-draft-textarea" value={draftEdits[item.draft_id] ?? item.draft_text ?? ''} onChange={(e) => setDraftEdits((prev) => ({ ...prev, [item.draft_id!]: e.target.value }))} />
														<div className="review-draft-meta">
															<span>{`${item.style_level || '-'}단계 ${item.style_preset_name || ''}`.trim()}</span>
															<span>{Object.entries(item.style_controls || {}).map(([controlId, score]) => `${labelReviewStyleControl(controlId)} ${score}`).join(' · ') || '스타일 정보 없음'}</span>
														</div>
														{item.rejection_comment || item.rejection_problem_summary ? (
															<div className="review-draft-meta" aria-label={`draft-feedback-${item.review_key}`}>
																{item.rejection_problem_summary ? <span>{item.rejection_problem_summary}</span> : null}
																{item.rejection_comment ? <span>{item.rejection_comment}</span> : null}
															</div>
														) : null}
													</>
												) : (
													<div className="card-caption">아직 생성된 초안이 없습니다.</div>
												)}
											</div>
										</td>
										<td>
											<div className="review-draft-actions">
												{(() => {
													const draftId = String(item.draft_id || '').trim();
													const isSubmittingDraft = !!draftId && submitLoadingId === draftId;
													return (
														<>
												<button
													type="button"
													aria-label={`draft-approve-${item.review_key}`}
													className={item.reply_status === 'approved' ? 'btn-ghost' : 'btn-primary'}
													onClick={() => void approveDraft(item)}
													disabled={!item.draft_id || item.reply_status === 'completed' || item.reply_status === 'enrichment_target' || statusUpdatingId === item.draft_id || draftSavingId === item.draft_id}
												>
													승인
												</button>
												<button
													type="button"
													aria-label={`draft-submit-${item.review_key}`}
													className={item.reply_status === 'approved' ? 'btn-primary' : 'btn-ghost'}
													onClick={() => void submitDraft(item)}
													disabled={!item.draft_id || item.reply_status !== 'approved' || isSubmittingDraft}
												>
													{isSubmittingDraft ? '자동 게시 중...' : '자동 게시'}
												</button>
												{isAdminRole && item.reply_status === 'enrichment_target' && item.reply_exists_flag ? (
													<button
														type="button"
														aria-label={`draft-manual-complete-${item.review_key}`}
														className="btn-ghost"
														onClick={() => void manuallyCompleteExistingReply(item)}
														disabled={!item.draft_id}
													>
														완료 처리
													</button>
												) : null}
												<button type="button" aria-label={`draft-copy-${item.review_key}`} className="btn-ghost" onClick={() => void copyDraft(item)} disabled={!item.can_copy}>복사</button>
												<button type="button" aria-label={`draft-reject-${item.review_key}`} className="btn-ghost" onClick={() => openRejectDraftModal(item)} disabled={!item.draft_id || item.reply_status === 'completed' || item.reply_status === 'enrichment_target' || statusUpdatingId === item.draft_id}>반려</button>
												{item.rejection_comment || item.rejection_problem_summary ? (
													<button
														type="button"
														aria-label={`draft-feedback-history-${item.review_key}`}
														className="btn-ghost"
														onClick={() => openFeedbackHistory(item)}
													>
														반려 이력 보기
													</button>
												) : null}
												{item.can_rewrite_from_rejection ? (
													<button
														type="button"
														aria-label={`draft-rewrite-from-rejection-${item.review_key}`}
														className="btn-ghost"
														onClick={() => void rewriteRejectedDraft(item)}
														disabled={!item.draft_id || statusUpdatingId === item.draft_id}
													>
														반려 반영 재작성
													</button>
												) : null}
														</>
													);
												})()}
											</div>
										</td>
									</tr>
								))}
							</tbody>
						</table>
					</div>
				)}
				{rejectingItem ? (
					<div className="review-modal-backdrop" onClick={closeRejectDraftModal}>
						<div role="dialog" aria-label="반려 사유 입력" className="review-modal-panel" onClick={(e) => e.stopPropagation()}>
							<div className="review-collect-status-header">
								<div>
									<div className="card-title">반려 사유 입력</div>
									<div className="card-caption">{truncateDisplayText(rejectingItem.review_text || '', 160, '…')}</div>
								</div>
								<button type="button" className="btn-ghost" onClick={closeRejectDraftModal} disabled={statusUpdatingId === String(rejectingItem.draft_id || '').trim()}>닫기</button>
							</div>
							<label className="review-form-field" style={{ marginTop: 12 }}>
								<span>반려 사유</span>
								<textarea
									aria-label="반려 사유 입력값"
									ref={rejectionCommentInputRef}
									className="review-draft-textarea"
									value={rejectionCommentInput}
									onChange={(e) => setRejectionCommentInput(e.target.value)}
								/>
							</label>
							{actionError ? (
								<div className="review-analysis-inline-error" role="alert" aria-label="반려 저장 오류">
									{actionError}
								</div>
							) : null}
							<div className="review-draft-actions">
								<button
									type="button"
									className="btn-primary"
									onClick={() => void rejectDraft(rejectingItem)}
									disabled={statusUpdatingId === String(rejectingItem.draft_id || '').trim()}
								>
									저장+새로작성
								</button>
								<button type="button" className="btn-ghost" onClick={closeRejectDraftModal} disabled={statusUpdatingId === String(rejectingItem.draft_id || '').trim()}>
									취소
								</button>
							</div>
						</div>
					</div>
				) : null}
				{feedbackHistoryItem ? (
					<div className="review-modal-backdrop" onClick={closeFeedbackHistory}>
						<div role="dialog" aria-label="반려 피드백 이력" className="review-modal-panel" onClick={(e) => e.stopPropagation()}>
							<div className="review-collect-status-header">
								<div>
									<div className="card-title">반려 피드백 이력</div>
									<div className="card-caption">{truncateDisplayText(feedbackHistoryItem.review_text || '', 160, '…')}</div>
								</div>
								<button type="button" className="btn-ghost" onClick={closeFeedbackHistory}>닫기</button>
							</div>
							<div className="review-draft-meta" style={{ marginTop: 12 }}>
								<span>{feedbackHistoryItem.rejection_problem_summary || '핵심 문제 요약 없음'}</span>
							</div>
							<div className="review-draft-meta" style={{ marginTop: 8 }}>
								<span>{feedbackHistoryItem.rejection_comment || '사용자 반려 코멘트 없음'}</span>
							</div>
							<div className="review-draft-meta" style={{ marginTop: 12 }}>
								<span>피해야 할 표현</span>
							</div>
							<div className="card-caption">
								{feedbackMustAvoid.length > 0 ? (
									feedbackMustAvoid.map((item, index) => (
										<div key={`avoid-${index}`}>{item}</div>
									))
								) : '저장된 금지 패턴이 없습니다.'}
							</div>
							<div className="review-draft-meta" style={{ marginTop: 12 }}>
								<span>재작성 지침</span>
							</div>
							<div className="card-caption">
								{feedbackRewriteGuidance.length > 0 ? (
									feedbackRewriteGuidance.map((item, index) => (
										<div key={`guide-${index}`}>{item}</div>
									))
								) : '저장된 재작성 지침이 없습니다.'}
							</div>
						</div>
					</div>
				) : null}
			</section>
			</div>

			<div style={workAreaStyle('history')}>
			<section className="card rw-panel">
				<div className="rw-panel-head">
					<div className="rw-panel-title">
						반려 이력
						<span className="rw-count">{`${rejectionHistoryItems.length}건`}</span>
					</div>
				</div>
				{rejectionHistoryError ? <div className="review-analysis-inline-error">{rejectionHistoryError}</div> : null}
				{rejectionHistoryLoading ? (
					<div className="rw-empty">반려 이력 목록을 불러오는 중...</div>
				) : rejectionHistoryItems.length === 0 ? (
					<div className="rw-empty">현재 조건에 맞는 반려 이력이 없습니다.</div>
				) : (
					<div className="review-analysis-table-wrap">
						<table className="review-analysis-table" aria-label="rejection-history-table">
							<thead>
								<tr>
									<th>반려일</th>
									<th>평점</th>
									<th>리뷰</th>
									<th>핵심 문제</th>
									<th>반려 커멘트</th>
									<th>작업</th>
								</tr>
							</thead>
							<tbody>
								{rejectionHistoryItems.map((item) => {
									const draftId = String(item.draft_id || '').trim();
									const isSaving = rejectionHistorySavingId === draftId;
									const isDeleting = rejectionHistoryDeletingId === draftId;
									return (
										<tr key={draftId || item.review_key}>
											<td>{formatDateYmdLabel(item.generated_at)}</td>
											<td>{renderRating(item.rating)}</td>
											<td>
												<div className="review-draft-review-cell">
													<div title={item.review_text}>{truncateDisplayText(item.review_text, 120, '…')}</div>
													<div className="review-draft-review-meta">{`옵션 ${item.option_text || '-'} / 작성자 ${item.reviewer_masked_id || '-'} / 상품 ${truncateDisplayText(item.product_url, 34, '…')}`}</div>
												</div>
											</td>
											<td>
												<div className="review-draft-meta">
													<span>{item.rejection_problem_summary || '핵심 문제 요약 없음'}</span>
												</div>
											</td>
											<td>
												<textarea
													aria-label={`rejection-history-comment-${draftId}`}
													className="review-draft-textarea"
													style={{ minHeight: 96 }}
													value={rejectionHistoryCommentEdits[draftId] ?? item.rejection_comment ?? ''}
													onChange={(e) => setRejectionHistoryCommentEdits((prev) => ({ ...prev, [draftId]: e.target.value }))}
													disabled={isSaving || isDeleting}
												/>
											</td>
											<td>
												<div className="review-draft-actions">
													<button
														type="button"
														aria-label={`rejection-history-save-${draftId}`}
														className="btn-primary"
														onClick={() => void saveRejectionHistoryComment(item)}
														disabled={isSaving || isDeleting}
													>
														{isSaving ? '수정 중...' : '커멘트 수정'}
													</button>
													<button
														type="button"
														aria-label={`rejection-history-delete-${draftId}`}
														className="btn-ghost"
														onClick={() => void deleteRejectionHistoryComment(item)}
														disabled={isSaving || isDeleting}
													>
														{isDeleting ? '삭제 중...' : '커멘트 삭제'}
													</button>
												</div>
											</td>
										</tr>
									);
								})}
							</tbody>
						</table>
					</div>
				)}
			</section>
			</div>
			</div>
		</div>
	);
}