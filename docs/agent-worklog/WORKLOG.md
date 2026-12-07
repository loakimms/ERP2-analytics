# 에이전트 작업 로그 (Cursor · Claude Code 공용)

규칙: `.cursor/rules/agent-worklog.mdc` — 작업 시작 전 최신 5개 항목을 읽고, 작업 종료 시 맨 위에 항목을 추가한다.
기존 항목은 지우거나 고치지 않는다. 300줄을 넘으면 오래된 달을 `archive/YYYY-MM.md`로 옮긴다.

<!-- 새 항목은 이 줄 아래에 추가 -->

## 2026-12-07 21:50 · Claude Code · canonical/main 원격 푸시
- 상태: 완료
- 브랜치/커밋: `canonical/main` `0e7f741` → `origin/canonical/main` 신규 생성 (원격 `main`은 그대로 `36246aa`)
- 한 일: 사용자 지시로 `canonical/main`을 처음 원격에 푸시. 푸시 범위(원격 `main` 이후 약 147커밋)에 20MB 넘는 파일, 비밀값 패턴(개인키·액세스 토큰), 민감 파일명 없음 확인
- 변경 파일: 이 로그만
- 검증: 푸시 후 로컬 `canonical/main` = `origin/canonical/main` 확인
- 묻지 않고 진행한 결정: 이 로그 항목 커밋·푸시
- 남은 문제 / 다음 작업:
  - 정정: 이전 항목의 "canonical/main은 원격에 푸시하지 않음"은 이 항목으로 바뀜
  - 푸시 직전 다른 세션이 Block M 병합(`9fd9dd9`, `0e7f741`, 21:43)을 `canonical/main`에 넣었고 함께 푸시됨. 이 폴더도 그 세션이 `canonical/main`으로 전환함
  - 원격 `main`은 계속 2026-10-11 상태. 정리 여부는 미정

## 2026-12-07 21:41 · Claude Code · Cursor → Claude Code 작업 환경 마이그레이션
- 상태: 완료 (Phase 1·2 + Phase 3 수정안)
- 브랜치/커밋: `chore/claude-code-migration` `45c11fb` (원격 푸시됨) → `canonical/main` 병합 `17b77d7`, 작업 로그 추가는 이 항목과 같은 커밋 (canonical/main은 원격에 푸시하지 않음)
- 한 일:
  - `CLAUDE.md`가 `.cursor/rules/*.mdc`를 원본 그대로 import (규칙 사본 없음, Cursor와 공용)
  - Claude Code 전용 규칙: `.claude/rules/claude-code-adapter.md`(Cursor 표현 해석), `.claude/rules/autonomy-and-approval.md`(되돌리기 쉬운 작업은 묻지 않음, 비용 큰 작업·운영 영향 작업만 승인)
  - `.claude/settings.json` 권한(차단 32 / 확인 14 / 허용 28) + 금지 명령 전체 검사 Hook `.claude/hooks/guard-bash.ps1`
  - 스킬: `analytics-git-management`(이전), `analytics-local-up`, `analytics-rebuild`, `analytics-compare-nas`, `analytics-nas-deploy-verify`
  - 공용 작업 로그(이 파일)와 공용 규칙 `.cursor/rules/agent-worklog.mdc` 추가
- 변경 파일: `CLAUDE.md`, `.claude/**`, `.cursor/rules/agent-worklog.mdc`, `docs/agent-worklog/WORKLOG.md`, `docs/claude-code-migration/CLAUDE_CODE_MIGRATION_DESIGN_V1.md`
- 검증: Hook 단위 시험 47건 PASS, 실제 세션에서 차단·통과 확인, 스킬 5개 로드 확인, settings JSON 유효. `.mdc` import 로드는 새 세션 `/memory`로 최종 확인 필요
- 묻지 않고 진행한 결정:
  - 병합 대상을 `main`(2026-10-27 정지, 최신 규칙 없음) 대신 공식 통합 브랜치 `canonical/main`으로 선택
  - Cursor를 계속 쓰므로 원래 Phase 3(규칙 원본을 `.claude/rules`로 이동)은 취소하고 공용 로그·공용 규칙 방식으로 대체
  - `.claude/rules`는 자동 로드되므로 `CLAUDE.md`의 중복 import 제거
- 남은 문제 / 다음 작업:
  - 사용자 개인 설정 `.claude/settings.local.json`은 사용자가 직접 생성함(커밋 대상 아님)
  - 이 폴더(`block-m-purchase-query-product`, Block M 미커밋 변경 있음)에서는 위 파일들이 미추적 상태로 보임. Block M을 `canonical/main`에 통합할 때 "untracked files would be overwritten"이 나면 내용이 같은지 확인 후 진행
  - 규칙 본문의 오래된 값(baseline `analytics_20260921_005100`, `C:\dev` 경로)은 원본 미정정, adapter 규칙에서 해석 보정 중
  - `main`과 원격 `origin/main`은 `canonical/main`보다 136커밋 뒤처져 있음 (이번 작업 범위 밖)
