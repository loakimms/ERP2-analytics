---
name: analytics-rebuild
description: >-
  Runs the standard ERP2-analytics rebuild flow (immutable tag, candidate
  verify, promote or rollback) via scripts/analytics_rebuild_and_verify.ps1,
  always starting with -DryRun. Use when the user says "재빌드 해줘",
  "재기동 해줘" with a rebuild, "재빌드, 재기동 해줘", or asks to build and
  promote a new analytics image.
---

# Analytics 표준 재빌드

근거 규칙(SoT): `.cursor/rules/command-phrases.mdc`, `analytics-forward-only-production-baseline.mdc`, `analytics-roll-back-prevention.mdc`, `block-approval-operation.mdc`, `ops-agent-process.mdc`.
이 스킬은 규칙을 다시 정의하지 않는다. 규칙과 다르면 규칙이 우선이다.

## 순서

1. 상태 확인: `governance/CURRENT_PRODUCTION_BASELINE.json`의 `runtimeTag`, 등록된 운영 폴더(`scripts/analytics_runtime_root.ps1 -Show`), 실행 중 컨테이너 태그, 재빌드에 넣을 Candidate snapshot(`releases/_candidates/<tag>/`)과 `approved-change-manifest.json`.
2. Candidate snapshot이 없으면 시작하지 않는다(`BLOCKED_DIRECT_WORKTREE_BUILD`). 개발 worktree를 빌드 입력으로 쓰지 않는다.
3. Guard 점검(빌드·승격 없음):

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\analytics_rebuild_and_verify.ps1 -DryRun -CandidateSnapshot <path> -ApprovedChangeManifest <path>
```

4. 결과를 한국어로 브리핑한다. 실제 빌드·승격은 Block 승인 예외 5(승인되지 않은 빌드·승격·운영 배포)에 해당한다. 현재 Block 승인 범위에 재빌드가 포함되지 않았으면 여기서 승인을 요청한다.
5. 승인 범위 안이면 등록된 운영 폴더에서 `-DryRun` 없이 실행한다.
6. 검증 게이트: 증거 3종(컨테이너 태그·`/version.json`·`/api/version`) + 변경 종류에 맞는 npm 검증(`npm run typecheck`, Host Agent 변경 시 `npm run verify-host-agent-release` 및 버전 3종). 실행하지 못한 검증은 완료로 말하지 않고 사유를 적는다.
7. 완료 브리핑: 새 태그, 승격/롤백 결과, 기준 포인터 freeze 여부(`HOLD_PROMOTION_BASELINE_FREEZE_INCOMPLETE` 여부), 남은 리스크.

## 금지

- `--force-old-base`, `--ignore-baseline`, `--build-from-worktree`, 직접 `docker build`, `compose up --build` (Hook이 차단한다)
- `canonical/main` 최신 커밋과 운영 이미지 SHA를 맞추기 위한 재빌드
