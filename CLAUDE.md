# ERP2-analytics (Claude Code)

이 저장소는 ERP2-analytics(광고/검색/쇼핑 분석) 전용이다. 사용자에게 보이는 모든 출력은 한국어로 쓴다.

Cursor와 Claude Code를 함께 쓴다. 두 도구 공용 규칙 원본(SoT)은 `.cursor/rules/*.mdc`이며 아래에서 모두 불러온다.
Claude Code 전용 규칙은 `.claude/rules/*.md`에 있고 Claude Code가 자동으로 불러오므로 여기서 다시 import하지 않는다(중복 로드 방지):
`claude-code-adapter.md`(Cursor 표현 해석), `autonomy-and-approval.md`(자율 진행·승인 기준).
규칙 문서는 삭제·축약하지 않고 추가만 한다. 변경할 때는 기존 내용을 `## Archived`로 보존한다.
작업 시작 전 `docs/agent-worklog/WORKLOG.md` 최신 항목 5개를 읽고, 작업 종료 시 항목을 추가한다(`agent-worklog.mdc`).
마이그레이션 설계: `docs/claude-code-migration/CLAUDE_CODE_MIGRATION_DESIGN_V1.md`

## 공용 규칙 (Cursor·Claude Code)

@.cursor/rules/project-scope.mdc
@.cursor/rules/korean-reporting.mdc
@.cursor/rules/ops-agent-process.mdc
@.cursor/rules/custom.mdc
@.cursor/rules/command-phrases.mdc
@.cursor/rules/analytics-roll-back-prevention.mdc
@.cursor/rules/analytics-forward-only-production-baseline.mdc
@.cursor/rules/analytics-operating-environment.mdc
@.cursor/rules/block-approval-operation.mdc
@.cursor/rules/multi-agent-workspace-isolation.mdc
@.cursor/rules/agent-worklog.mdc
@.cursor/rules/main-branch-sync.mdc
