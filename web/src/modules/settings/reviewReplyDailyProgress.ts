export type ReviewReplyDailyStage = 'generate' | 'approve' | 'post';

export type ReviewReplyDailyProgress = {
	stage: ReviewReplyDailyStage;
	stageIndex: number;
	stageCount: number;
	current: number;
	total: number;
	counts: Record<string, number>;
};

const STAGE_LABEL: Record<ReviewReplyDailyStage, string> = {
	generate: '초안 생성',
	approve: 'AI 검증·자동 승인',
	post: '자동 게시',
};

const STAGE_COUNT_LABELS: Record<ReviewReplyDailyStage, Array<[string, string]>> = {
	generate: [
		['generated', '생성'],
		['reused', '기존 초안'],
		['failed', '실패'],
	],
	approve: [
		['approved', '자동 승인'],
		['held', '사람 검토'],
	],
	post: [
		['posted', '게시'],
		['existing_reply_synced', '기존 답글 동기화'],
		['blocked', '게시 제외'],
		['failed', '실패'],
	],
};

const STOP_REASON_LABEL: Record<string, string> = {
	client_pc_cdp_required: '자동 게시는 로그인된 운영 PC Host Agent 연결이 확인되면 진행합니다',
	collector_pc_queued: '자동 게시를 운영 PC Host Agent 작업으로 넘겼습니다',
	seller_center_not_ready: '판매자센터 연결이 준비되지 않아 게시를 시작하지 않았습니다',
	consecutive_failures: '연속 실패로 게시를 중단했습니다',
	submit_click_uncertain: '게시 클릭 결과를 확인할 수 없어 중단했습니다',
	post_verify_unconfirmed: '게시 후 등록 여부를 확인할 수 없어 중단했습니다',
	post_body_not_verified: '게시된 본문이 승인 초안과 일치하는지 확인하지 못해 중단했습니다',
	unexpected_error: '예상하지 못한 오류로 게시를 중단했습니다',
};

function toCount(value: unknown): number {
	const n = Number(value);
	return Number.isFinite(n) && n > 0 ? Math.trunc(n) : 0;
}

export function readReviewReplyDailyProgress(detail: any): ReviewReplyDailyProgress | null {
	const raw = detail?.daily_progress;
	const stage = String(raw?.stage || '') as ReviewReplyDailyStage;
	if (!raw || !(stage in STAGE_LABEL)) return null;
	const total = toCount(raw.total);
	const counts: Record<string, number> = {};
	for (const [key, value] of Object.entries(raw.counts || {})) counts[key] = toCount(value);
	return {
		stage,
		stageIndex: toCount(raw.stage_index) || Object.keys(STAGE_LABEL).indexOf(stage) + 1,
		stageCount: toCount(raw.stage_count) || 3,
		current: Math.min(toCount(raw.current), total),
		total,
		counts,
	};
}

export function reviewReplyDailyStageLabel(progress: ReviewReplyDailyProgress): string {
	return `${progress.stageIndex}/${progress.stageCount} ${STAGE_LABEL[progress.stage]}`;
}

export function formatReviewReplyDailyRunning(progress: ReviewReplyDailyProgress): string {
	const counts = STAGE_COUNT_LABELS[progress.stage]
		.map(([key, label]) => [label, progress.counts[key] ?? 0] as const)
		.filter(([, count]) => count > 0)
		.map(([label, count]) => `${label} ${count.toLocaleString()}`);
	return [`단계 ${reviewReplyDailyStageLabel(progress)} 진행 중`, ...counts].join(' · ');
}

export function formatReviewReplyDailySummary(detail: any): string | null {
	if (!detail || typeof detail.generated !== 'number') return null;
	const parts: string[] = [];
	const generateFailed = toCount(detail.failed);
	parts.push(
		`대상 ${toCount(detail.targets).toLocaleString()}건 · 초안 생성 ${toCount(detail.generated).toLocaleString()}건` +
			(generateFailed > 0 ? ` (생성 실패 ${generateFailed.toLocaleString()}건)` : ''),
	);
	const approval = detail.auto_approval || {};
	if (approval.enabled) {
		parts.push(`자동 승인 ${toCount(approval.approved).toLocaleString()}건 · 사람 검토 ${toCount(approval.held_for_admin).toLocaleString()}건`);
	} else {
		parts.push('자동 승인 꺼짐');
	}
	const posting = detail.auto_posting || {};
	if (posting.enabled) {
		const extras = [
			['기존 답글', toCount(posting.existing_reply_synced)],
			['제외', toCount(posting.blocked)],
			['실패', toCount(posting.failed)],
		]
			.filter(([, n]) => Number(n) > 0)
			.map(([label, n]) => `${label} ${Number(n).toLocaleString()}`);
		parts.push(`게시 ${toCount(posting.posted).toLocaleString()}/${toCount(posting.candidates).toLocaleString()}건${extras.length ? ` (${extras.join(' · ')})` : ''}`);
		const stopped = String(posting.stopped_reason || '').trim();
		if (stopped) parts.push(STOP_REASON_LABEL[stopped] || `게시 중단: ${stopped}`);
	} else {
		parts.push('자동 게시 꺼짐');
	}
	return parts.join(' → ');
}
