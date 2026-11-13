import { describe, expect, it } from 'vitest';
import {
	formatReviewReplyDailyRunning,
	formatReviewReplyDailySummary,
	readReviewReplyDailyProgress,
	reviewReplyDailyStageLabel,
} from './reviewReplyDailyProgress';

describe('reviewReplyDailyProgress', () => {
	it('실행 중 단계와 단계별 건수를 읽어 표시한다', () => {
		const progress = readReviewReplyDailyProgress({
			daily_progress: { stage: 'approve', stage_index: 2, stage_count: 3, current: 20, total: 47, counts: { approved: 12, held: 8 } },
		});
		expect(progress).toMatchObject({ stage: 'approve', current: 20, total: 47 });
		expect(reviewReplyDailyStageLabel(progress!)).toBe('2/3 AI 검증·자동 승인');
		expect(formatReviewReplyDailyRunning(progress!)).toBe('단계 2/3 AI 검증·자동 승인 진행 중 · 자동 승인 12 · 사람 검토 8');
	});

	it('게시 단계는 0건인 항목을 숨기고 현재값이 전체를 넘지 않는다', () => {
		const progress = readReviewReplyDailyProgress({
			daily_progress: { stage: 'post', stage_index: 3, stage_count: 3, current: 40, total: 32, counts: { posted: 6, failed: 0 } },
		});
		expect(progress?.current).toBe(32);
		expect(formatReviewReplyDailyRunning(progress!)).toBe('단계 3/3 자동 게시 진행 중 · 게시 6');
	});

	it('진행 정보가 없거나 알 수 없는 단계면 null을 반환한다', () => {
		expect(readReviewReplyDailyProgress({})).toBeNull();
		expect(readReviewReplyDailyProgress({ daily_progress: { stage: 'other', current: 1, total: 2 } })).toBeNull();
	});

	it('완료 결과를 생성 → 승인 → 게시 순서로 요약한다', () => {
		expect(
			formatReviewReplyDailySummary({
				targets: 47,
				generated: 47,
				failed: 0,
				auto_approval: { enabled: true, approved: 32, held_for_admin: 15 },
				auto_posting: { enabled: true, candidates: 32, posted: 32, existing_reply_synced: 0, blocked: 0, failed: 0, stopped_reason: null },
			}),
		).toBe('대상 47건 · 초안 생성 47건 → 자동 승인 32건 · 사람 검토 15건 → 게시 32/32건');
	});

	it('게시 중단 사유와 꺼진 단계를 한국어로 표시한다', () => {
		expect(
			formatReviewReplyDailySummary({
				targets: 3,
				generated: 3,
				failed: 1,
				auto_approval: { enabled: true, approved: 2, held_for_admin: 1 },
				auto_posting: { enabled: true, candidates: 2, posted: 0, failed: 0, stopped_reason: 'seller_center_not_ready' },
			}),
		).toBe('대상 3건 · 초안 생성 3건 (생성 실패 1건) → 자동 승인 2건 · 사람 검토 1건 → 게시 0/2건 → 판매자센터 연결이 준비되지 않아 게시를 시작하지 않았습니다');
		expect(formatReviewReplyDailySummary({ targets: 1, generated: 1, auto_approval: { enabled: false }, auto_posting: { enabled: false } })).toBe(
			'대상 1건 · 초안 생성 1건 → 자동 승인 꺼짐 → 자동 게시 꺼짐',
		);
		expect(
			formatReviewReplyDailySummary({
				targets: 2,
				generated: 2,
				auto_approval: { enabled: true, approved: 1, held_for_admin: 1 },
				auto_posting: { enabled: true, candidates: 1, posted: 0, failed: 0, stopped_reason: 'client_pc_cdp_required' },
			}),
		).toBe('대상 2건 · 초안 생성 2건 → 자동 승인 1건 · 사람 검토 1건 → 게시 0/1건 → 자동 게시는 로그인된 운영 PC Host Agent 연결이 확인되면 진행합니다');
		expect(
			formatReviewReplyDailySummary({
				targets: 2,
				generated: 2,
				auto_approval: { enabled: true, approved: 1, held_for_admin: 1 },
				auto_posting: { enabled: true, candidates: 1, posted: 0, failed: 0, stopped_reason: 'collector_pc_queued' },
			}),
		).toBe('대상 2건 · 초안 생성 2건 → 자동 승인 1건 · 사람 검토 1건 → 게시 0/1건 → 자동 게시를 운영 PC Host Agent 작업으로 넘겼습니다');
		expect(formatReviewReplyDailySummary({ reason: 'x' })).toBeNull();
	});
});
