import React from 'react';
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { WriteTargetBadge, approvalErrorText, saveBlockReason } from './KnowledgeClaimDecisionForm';
import type { WriteTarget } from './knowledgeApi';

const store = (write_target: WriteTarget) => ({ store_configured: true, write_enabled: true, write_target });
const ISOLATED: WriteTarget = { isolated: true, reason: null, environment: 'ISOLATED_TEST', backend: 'postgresql' };
const OPERATIONAL_OK: WriteTarget = { isolated: false, reason: null, environment: 'NAS_OPERATIONAL', backend: 'postgresql', allowed: true, mode: 'NAS_OPERATIONAL' };
const OPERATIONAL_REFUSED: WriteTarget = { ...OPERATIONAL_OK, allowed: false, mode: null, reason: 'K2_REFERENCE_MISMATCH' };

describe('UI-2 write target', () => {
	it('saves only where the server allows it', () => {
		expect(saveBlockReason(store(ISOLATED), true)).toBeNull();
		expect(saveBlockReason(store(OPERATIONAL_OK), true)).toBeNull();
		expect(saveBlockReason(store(OPERATIONAL_REFUSED), true)).toContain('공식 근거 기준 해시 불일치');
		expect(saveBlockReason(store({ ...ISOLATED, allowed: false }), true)).toContain('격리 테스트 환경이 아닙니다');
		expect(saveBlockReason(store({ isolated: false, reason: 'ENVIRONMENT_NOT_ISOLATED', environment: 'LOCAL', backend: 'postgresql' }), true)).toContain(
			'격리 테스트 환경이 아닙니다',
		);
		expect(saveBlockReason({ store_configured: true, write_enabled: false, write_target: OPERATIONAL_OK }, true)).toContain('쓰기 스위치 꺼짐');
	});

	it('names the store and the refusal reason', () => {
		const { rerender } = render(<WriteTargetBadge t={OPERATIONAL_OK} />);
		expect(screen.getByText(/운영 지식 DB \(NAS\)/)).toBeInTheDocument();
		rerender(<WriteTargetBadge t={{ ...OPERATIONAL_REFUSED, reason: 'OPERATIONAL_AUTH_NOT_ENFORCED' }} />);
		expect(screen.getByText(/운영 저장 차단 — 실제 로그인 강제/)).toBeInTheDocument();
		rerender(<WriteTargetBadge t={ISOLATED} />);
		expect(screen.getByText('격리 테스트 환경 (postgresql) — 운영 DB 아님')).toBeInTheDocument();
	});

	it('explains the server bundle refusals', () => {
		expect(approvalErrorText('BUNDLE_MEMBERS_DIFFER')).toContain('주장별로 검토');
		expect(approvalErrorText('CLAIM_DECISION_DIFFERS')).toContain('주장별로 따로 저장된');
		expect(approvalErrorText('CLAIM_APPROVAL_OPERATIONAL_TARGET_REJECTED')).toContain('운영 지식 DB');
	});
});
