# Claude Code 대응 규칙 (2026-12-07 추가 / 삭제 금지 / SoT)

이 규칙은 `.cursor/rules/*.mdc` 원본을 덮어쓰지 않고, Claude Code에서 원본을 어떻게 읽을지 해석만 추가한다.
변경이 필요하면 기존 내용을 지우지 말고 `## Archived`로 보존한 뒤 추가한다.
설계 근거: `docs/claude-code-migration/CLAUDE_CODE_MIGRATION_DESIGN_V1.md`

## 1. 용어 대응

| 원본 표현 | Claude Code에서의 의미 |
|---|---|
| Cursor Workspace에 작업 폴더 등록 | `.claude/settings.json`(공용) 또는 `.claude/settings.local.json`(개인)의 `permissions.additionalDirectories`, 또는 세션의 `/add-dir` |
| AskQuestion | `AskUserQuestion` 도구 |
| Cursor 설정에서 허용 범위 조정 | `.claude/settings.json`의 `permissions.allow / ask / deny`, 권한 모드 |
| Cursor 외부 파일 보호 확인 | 작업 디렉터리 밖 파일 접근 시 권한 확인 |
| Cursor Agent, Cursor 대화 | Claude Code 세션(병렬 세션, worktree 세션 포함) |
| `.cursor/rules/` (규칙 SoT) | Phase 1~2 동안 그대로 SoT. `CLAUDE.md`가 import한다 |
| `.cursor/skills/` | `.claude/skills/` (같은 스킬의 Claude Code 위치) |

## 2. 값 보정

- Production baseline 태그는 규칙 본문에 적힌 숫자가 아니라 `governance/CURRENT_PRODUCTION_BASELINE.json`의 `runtimeTag`를 읽어서 쓴다. 규칙 본문 값과 다르면 JSON이 우선이다(원본 규칙도 JSON을 유일한 authority로 정한다).
- 원본의 `C:\dev\ERP2-analytics`는 `D:\dev\ERP2-analytics`(`CANONICAL_ROOT.txt`)로 읽는다.

## 3. 자동 승인과 도구 권한의 구분

- `block-approval-operation.mdc`의 "진행 중 승인 자동 처리"는 업무상 진행 확인·선택 질문에만 적용된다.
- Claude Code 권한 확인 창, `deny` 규칙, Hook 차단은 업무 승인과 별개이며 우회하지 않는다. 다른 명령 형태로 감싸거나 스크립트 파일을 만들어 같은 동작을 실행하는 것도 우회로 본다.
- 확인이 반복되면 사용자에게 `.claude/settings.local.json` 조정을 제안한다. 에이전트가 권한 설정을 스스로 넓히지 않는다.

## 4. 병렬 세션·worktree

- 병렬 작업은 Claude Code worktree 세션 또는 기존 `D:\dev\ERP2-analytics-agent-*` worktree를 쓴다(`multi-agent-workspace-isolation.mdc`).
- Claude Code가 자동으로 만드는 worktree(예: `.claude/worktrees/`)도 `governance/RESOURCE_REGISTRY.json`에 등록하고 Block 종료 시 정리한다.
- 세션 시작 시 현재 작업 폴더와 브랜치를 먼저 확인한다.

## 5. 메모리

- Claude Code 자동 메모리에 규칙 내용을 복제하지 않는다. 규칙 SoT는 저장소 파일이다.
- 메모리에는 사용자 선호, 진행 중 Block 상태를 가리키는 포인터만 둔다.

## 6. 커밋 (2026-12-07 개정)

- 커밋 메시지는 기존 이력처럼 영어 한 문장 + 이유 한 줄로 쓴다(`analytics-git-management` 스킬).
- 커밋·푸시는 `.claude/rules/autonomy-and-approval.md` 2절에 따라 묻지 않고 진행한다(강제 푸시 제외).
- 다른 Block의 미커밋 변경이 있는 폴더에서는 브랜치를 전환하지 않는다. 필요하면 임시 인덱스 커밋이나 별도 worktree를 쓴다.

## 7. Cursor 병행 운용 (2026-12-07 추가)

- Cursor를 계속 함께 쓴다. 1절 표의 "`.cursor/rules/` — Phase 1~2 동안 그대로 SoT"는 Cursor를 쓰는 동안 계속 유효하다(규칙 원본 이동 취소).
- 두 도구가 같이 봐야 하는 규칙은 `.cursor/rules/*.mdc`에 추가하고 `CLAUDE.md` import 목록에도 한 줄 추가한다. Claude Code 전용 규칙만 `.claude/rules/*.md`에 둔다.
- 작업 내역 공유는 `docs/agent-worklog/WORKLOG.md`(`.cursor/rules/agent-worklog.mdc`)로 한다.

## Archived

### 6. 커밋 (2026-12-07 최초판, 같은 날 사용자 지시로 개정)

- 커밋 메시지는 기존 이력처럼 영어 한 문장 + 이유 한 줄로 쓴다(`analytics-git-management` 스킬).
- 사용자 요청 없이 커밋·푸시하지 않는다. 다른 Block의 미커밋 변경이 있는 폴더에서는 브랜치를 전환하지 않는다.
- 개정 사유: 사용자 지시 "로컬 커밋, 푸시 등과 같이 되돌리기 쉬운 작업들은 알아서 진행" → `autonomy-and-approval.md`
