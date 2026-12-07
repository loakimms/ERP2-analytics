# ERP2-analytics (Claude Code)

이 저장소는 ERP2-analytics(광고/검색/쇼핑 분석) 전용이다. 사용자에게 보이는 모든 출력은 한국어로 쓴다.

에이전트 규칙 원본(SoT)은 `.cursor/rules/*.mdc`이며 아래에서 모두 불러온다.
규칙 문서는 삭제·축약하지 않고 추가만 한다. 변경할 때는 기존 내용을 `## Archived`로 보존한다.
Cursor 표현의 Claude Code 해석은 `.claude/rules/claude-code-adapter.md`를 따른다.
마이그레이션 설계: `docs/claude-code-migration/CLAUDE_CODE_MIGRATION_DESIGN_V1.md`

## 항상 적용 규칙 (원본)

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

## Claude Code 대응 규칙 (추가)

@.claude/rules/claude-code-adapter.md
@.claude/rules/autonomy-and-approval.md
