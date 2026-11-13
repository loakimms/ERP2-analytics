import { describe, expect, it } from 'vitest';
import { describeReviewHoldReason, describeReviewHoldReasons } from './reviewHoldReasons';

describe('reviewHoldReasons', () => {
	it('규칙·민감·품질 코드를 한국어 사유로 바꾼다', () => {
		expect(describeReviewHoldReason('rating_requires_admin_review')).toBe('3점 리뷰: 관리자 검토 대상');
		expect(describeReviewHoldReason('sensitive:skin_or_allergy')).toBe('민감 리뷰: 피부·알레르기 언급');
		expect(describeReviewHoldReason('quality:SAFETY_GUIDANCE_MISSING')).toBe('품질 검사: 피부·신체 반응 리뷰에 안전 안내 없음');
		expect(describeReviewHoldReason('quality:NEW_RULE')).toBe('품질 검사: NEW_RULE');
		expect(describeReviewHoldReason('quality:COMPOSITION_CLAIM_UNVERIFIED')).toBe('품질 검사: 원료·성분 주장 근거 미확인');
		expect(describeReviewHoldReason('quality:UNSUPPORTED_FACT')).toBe('품질 검사: 고객이 말하지 않은 제품 사실·용도 언급');
		expect(describeReviewHoldReason('quality:GUIDE_RATIO_NOT_LISTED')).toBe('품질 검사: 공식 안내에 없는 배합비');
		expect(describeReviewHoldReason('quality:POLICY_REPURCHASE_NOT_IN_REVIEW')).toBe(
			'품질 검사: 답글의 재구매·꾸준한 사용 표현이 리뷰에 없음',
		);
		expect(describeReviewHoldReason('quality:POLICY_REPURCHASE_MULTI_MENTION')).toBe(
			'품질 검사: 재구매·꾸준한 사용 표현 반복',
		);
	});

	it('검토대기 초안은 AI 보류 사유를 먼저, 자동 승인 제외 사유를 이어서 보여준다', () => {
		expect(
			describeReviewHoldReasons({
				draft_status: 'generated',
				ai_review_needs_admin_review: true,
				ai_review_verdict: 'HOLD',
				ai_review_reason: '유지감 차이는 공식 기준으로 확인되지 않습니다.',
				review_hold_reasons: ['sensitive:skin_or_allergy', 'quality:SAFETY_GUIDANCE_MISSING', 'sensitive:skin_or_allergy'],
			}),
		).toEqual([
			'AI 보류: 유지감 차이는 공식 기준으로 확인되지 않습니다.',
			'민감 리뷰: 피부·알레르기 언급',
			'품질 검사: 피부·신체 반응 리뷰에 안전 안내 없음',
		]);
	});

	it('검토대기가 아닌 초안에는 사유를 표시하지 않는다', () => {
		expect(describeReviewHoldReasons({ draft_status: 'approved', review_hold_reasons: ['sensitive:body_reaction'] })).toEqual([]);
		expect(describeReviewHoldReasons({ draft_status: 'generated' })).toEqual([]);
	});
});
