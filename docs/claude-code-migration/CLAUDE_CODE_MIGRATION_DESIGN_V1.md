# Cursor → Claude Code 작업 환경 마이그레이션 설계 V1

- 작성일: 2026-12-07
- 대상: `D:\dev\ERP2-analytics` (Canonical 개발 폴더, 현재 브랜치 `block-m-purchase-query-product`)
- 상태: **설계안 (DESIGN_ONLY)** — 이 문서 작성 외에 파일·설정 변경 없음
- 범위: AI 에이전트 작업 환경(규칙·스킬·권한·무시 목록·작업공간)만 옮긴다. 애플리케이션 코드, Docker, lock, governance, 운영 폴더는 바꾸지 않는다.

---

## 1. 현황 조사 결과

### 1.1 Cursor 전용 자산

| 경로 | 종류 | Git 추적 | 비고 |
|---|---|---|---|
| `.cursor/rules/*.mdc` (10개) | 항상 적용(`alwaysApply: true`) 규칙 | 추적 | 전부 "삭제 금지 / 추가만 / `## Archived` 보존" 정책 |
| `.cursor/skills/analytics-git-management/` | 스킬(SKILL.md + reference.md + `scripts/brief.ps1`) | 추적 | |
| `.agents/skills/analytics-git-management/` | 위 스킬과 **완전히 같은 사본** | 추적 | 다른 에이전트용 사본으로 보임 |
| `.cursorignore` | 인덱싱 제외 목록 | 추적 | |
| `.vscode/settings.json` | 감시·검색 제외 | 추적 | 편집기 설정이므로 그대로 유지 |

Claude Code 쪽 자산은 아직 없다: `CLAUDE.md` 없음, `.claude/` 없음, 사용자 `~/.claude/settings.json` 없음, 프로젝트 메모리 비어 있음.

### 1.2 규칙 10개 분류

| 규칙 파일 | 내용 요약 | 성격 |
|---|---|---|
| `project-scope.mdc` | Analytics 전용, ERP2-dev 금지 | 범위 |
| `custom.mdc` | 프로젝트 개요·포트·디렉토리·표준 실행 흐름 | 개요 |
| `ops-agent-process.mdc` | 실행 요청 4단계, 검증 게이트, 수집현황 `현재/전체` 표기 | 절차 |
| `korean-reporting.mdc` | 사용자 출력 한국어 고정 | 보고 |
| `command-phrases.mdc` | "analytics 로컬 기동해줘" 등 고정 문장 → 스크립트 매핑 | 명령 |
| `analytics-roll-back-prevention.mdc` | 불변 태그·lock SoT, 표준 재빌드, 금지 기동 | 운영 안전 |
| `analytics-forward-only-production-baseline.mdc` | Baseline authority, worktree 빌드 금지 | 운영 안전 |
| `analytics-operating-environment.mdc` | 사내 전용 NAS 전제, 위험 판단 기준 | 운영 전제 |
| `block-approval-operation.mdc` | Block 단위 승인, 자동 진행 범위, 자산 생명주기 | 작업 방식 |
| `multi-agent-workspace-isolation.mdc` | 병렬 Agent는 별도 worktree, 공용 파일 충돌 방지 | 작업 방식 |

### 1.3 Cursor에 묶인 표현 (그대로 옮기면 Claude Code에서 의미가 어긋나는 부분)

| 위치 | 원문 표현 | Claude Code에서 대응되는 것 |
|---|---|---|
| `block-approval-operation.mdc` | "Cursor Workspace에 작업 폴더 등록" | `.claude/settings.json`의 `permissions.additionalDirectories` 또는 세션의 `/add-dir` |
| `block-approval-operation.mdc` | "AskQuestion" | `AskUserQuestion` 도구 |
| `block-approval-operation.mdc` | "Cursor 설정에서 허용 범위 조정" | `.claude/settings.json`의 `permissions.allow / ask / deny`, 권한 모드 |
| `block-approval-operation.mdc` | "Cursor 외부 파일 보호 확인" | 작업 디렉터리 밖 파일 접근 시 권한 확인 |
| `multi-agent-workspace-isolation.mdc` | "Cursor Agent 2개", "Cursor 대화" | Claude Code 세션(병렬 세션, worktree 세션) |
| `custom.mdc` | `.cursor/rules/`가 SoT | 이전 후 SoT 위치 (아래 3.1 결정) |
| `analytics-git-management/SKILL.md` | `.cursor/skills/.../brief.ps1` 경로 | `.claude/skills/.../brief.ps1` |

### 1.4 조사 중 발견한 규칙과 실제의 불일치 (마이그레이션과 별개로 기록만)

| 항목 | 규칙 내용 | 실제 |
|---|---|---|
| Production baseline 값 | `analytics_20260921_005100` (forward-only, roll-back-prevention) | `governance/CURRENT_PRODUCTION_BASELINE.json` → `analytics_20261113_180143` |
| 저장소 경로 | `C:\dev\ERP2-analytics` (command-phrases) | `D:\dev\ERP2-analytics` |

규칙 자체가 "authority는 JSON 파일"이라고 정하고 있으므로, Claude Code 규칙에는 **태그 값을 적지 않고 JSON 파일을 가리키기만** 하도록 한다 (원본 규칙 수정은 하지 않음 — 추가만 정책).

---

## 2. 설계 목표

1. **규칙 내용 손실 0**: 10개 규칙의 모든 조항이 Claude Code 세션에 항상 로드된다.
2. **SoT 단일화**: 같은 규칙이 두 곳에 사본으로 존재해 서로 달라지는 일을 만들지 않는다.
3. **기존 규칙 정책 준수**: 삭제·축약 금지, 추가만. Cursor 전용 표현은 원문을 고치지 않고 "대응 규칙"을 새로 추가해 해석한다.
4. **글로 된 금지를 기계적 차단으로 보강**: `git reset/clean/stash`, `--force`, worktree 빌드 등 금지 명령은 권한 설정(deny)과 Hook으로 실제로 막는다.
5. **전환 기간 병행 운용**: Cursor와 Claude Code를 동시에 써도 규칙이 갈라지지 않는다.
6. **운영 자산 무변경**: scripts, docker, lock, governance, 운영 폴더(`ERP2-analytics-release-seo-20261130`)는 건드리지 않는다.

---

## 3. 목표 구조

```text
ERP2-analytics/
  CLAUDE.md                          # (신규) 진입점: 짧은 개요 + 규칙 import
  .claude/
    settings.json                    # (신규, Git 추적) 권한 allow/ask/deny, Hook 등록, 추가 디렉터리
    settings.local.json              # (신규, Git 제외) 개인 PC 전용 허용
    rules/
      claude-code-adapter.md         # (신규) Cursor 표현 → Claude Code 대응 규칙
    hooks/
      guard-bash.ps1                 # (신규) 금지 명령 차단 Hook
    skills/
      analytics-git-management/      # (이동/복사) 기존 스킬
      analytics-local-up/            # (신규) 고정 문장 → 스킬
      analytics-rebuild/
      analytics-compare-nas/
      analytics-nas-deploy-verify/
  .cursor/rules/*.mdc                # (유지) Phase 1에서는 계속 SoT
```

### 3.1 규칙 SoT 위치 결정 — **권장: 단계적 이전**

| 안 | 방식 | 장점 | 단점 |
|---|---|---|---|
| A. 사본 | `.mdc` 내용을 `.claude/rules/*.md`로 복사 | 단순 | SoT 2개 → 반드시 갈라짐. "추가만" 정책 때문에 양쪽 동기화 부담 큼 |
| **B. import (Phase 1 권장)** | `CLAUDE.md`에서 `@.cursor/rules/<file>.mdc`로 원본을 직접 불러옴 | 사본 0, Cursor 병행 가능, 원본 무수정 | 경로 이름에 `.cursor`가 남음, frontmatter가 함께 로드됨(동작 영향 없음) |
| C. 이전 (Phase 3) | 원본을 `.claude/rules/`로 옮기고 `.cursor/rules/`에는 안내 stub만 | 최종 구조가 깔끔 | Cursor를 완전히 내린 뒤에만 가능, "삭제 금지" 정책상 이전 기록 필요 |

→ **Phase 1은 B**, Cursor 사용 중단이 확정되면 **Phase 3에서 C**로 옮긴다. C로 옮길 때도 `git mv`로 이력을 보존하고, 각 파일 상단에 `## Archived` 원칙에 맞춰 이전 사유·일자를 추가한다.

### 3.2 `CLAUDE.md` 구성안

```markdown
# ERP2-analytics (Claude Code)

이 저장소의 에이전트 규칙 원본(SoT)은 `.cursor/rules/*.mdc`이며 아래에서 모두 불러온다.
규칙 문서는 삭제·축약하지 않고 추가만 한다. 변경 시 기존 내용은 `## Archived`로 보존한다.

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
```

로드 순서는 "범위 → 보고 언어 → 절차 → 운영 안전 → 작업 방식" 순서로 둔다. 전체 분량은 약 700줄(약 45KB)로, 매 세션 컨텍스트에 들어가도 감당 가능한 수준이다. 축약하지 않는다(규칙 정책).

### 3.3 `claude-code-adapter.md` (신규 추가 규칙) 내용안

원본을 고치지 않고 해석만 추가한다.

1. **용어 대응**: 1.3 표의 대응 관계를 그대로 규칙으로 둔다. 원본의 "Cursor Workspace 등록"은 `additionalDirectories`/`/add-dir`, "AskQuestion"은 `AskUserQuestion`, "Cursor 설정 허용 범위"는 `.claude/settings.json` 권한으로 읽는다.
2. **Baseline 값**: 현재 Production baseline 태그는 규칙 본문 숫자가 아니라 `governance/CURRENT_PRODUCTION_BASELINE.json`의 `runtimeTag`를 읽어서 쓴다.
3. **경로**: 원본의 `C:\dev\ERP2-analytics`는 `D:\dev\ERP2-analytics`(`CANONICAL_ROOT.txt`)로 읽는다.
4. **자동 승인과 도구 권한의 구분**: Block 안 "진행 중 승인 자동 처리"는 업무상 질문에만 적용된다. Claude Code 권한 확인 창·Hook 차단은 우회하지 않는다(원본 규칙과 동일 원칙).
5. **병렬 세션**: 병렬 작업은 Claude Code의 worktree 세션 또는 기존 `D:\dev\ERP2-analytics-agent-*` worktree를 쓴다. Claude Code가 자동으로 만드는 worktree도 `governance/RESOURCE_REGISTRY.json`에 등록하고 Block 종료 시 정리한다.
6. **메모리**: Claude Code 자동 메모리에는 규칙을 복제하지 않는다. 규칙 SoT는 저장소 파일이고, 메모리에는 사용자 선호·진행 상태 포인터만 둔다.
7. **커밋 메시지**: 영어 한 문장 + 이유 한 줄(기존 스킬 규칙) 유지.

### 3.4 권한 설정 (`.claude/settings.json`) 설계

원본 규칙의 "금지"를 기계적으로 막고, Block 안 반복 작업은 묻지 않도록 한다.

**deny (항상 차단)**

| 패턴 | 근거 규칙 |
|---|---|
| `Bash(git reset --hard*)`, `Bash(git clean*)`, `Bash(git stash*)` 및 PowerShell 동등 | forward-only, multi-agent, lifecycle |
| `Bash(git push --force*)`, `Bash(git push -f*)` | git-management 스킬 |
| `Bash(docker system prune*)`, `Bash(docker image prune*)`, `Bash(docker volume prune*)` | 전역 prune 금지 |
| `docker compose ... up --build` | 워크트리 빌드 금지 |
| `powershell.exe ... deploy-analytics-nas.ps1` | PowerShell 5.1 배포 금지 |
| `Read(**/*.tar)`, `Read(docker_images/**)` | 1.2GB tar 등 (`.cursorignore` 대응) |

**ask (항상 확인)**: `git push*`, `deploy-analytics-nas.ps1`(`-VerifyOnly` 제외), `analytics_promote_or_rollback.ps1`, `analytics_lifecycle_cleanup.ps1 -Apply`, `docker rm/rmi/volume rm` — Block 승인 예외 항목 3·5(데이터 손실·배포)에 해당.

**allow (묻지 않음)**: `git status/diff/log/branch/fetch`, `npm run typecheck`, `npm run verify-host-agent-release`, `pytest`, `scripts/*.ps1 -DryRun`, `brief.ps1`, `analytics_compare_local_nas.ps1`(읽기 전용).

**additionalDirectories**: 실제 사용하는 worktree만 등록 (`D:\dev\ERP2-analytics-sujata` 등). 12개 전부가 아니라 Block에서 쓰는 것만 — Block 승인 규칙의 "작업 환경 준비" 단계에 해당.

> 정확한 패턴 문법은 구현 단계에서 Claude Code 문서 기준으로 확정하고, 각 패턴이 실제로 막히는지 시험한다.

### 3.5 Hook 설계 (`PreToolUse`)

권한 패턴은 접두사 일치라 `pwsh -Command "git reset --hard"`처럼 감싼 명령을 놓칠 수 있다. 그래서 Bash/PowerShell 도구 호출 전 명령 전문을 검사하는 Hook을 하나 둔다.

- 차단 대상: 3.4 deny 목록 + `--force-old-base`, `--ignore-baseline`, `--build-from-worktree`, `scripts/upload-nas-lock.ps1`, ERP2-dev 포트(`5299`, `8086`) 조작, `start-analytics*.ps1` 직접 기동 중 `--build` 포함
- 차단 시 규칙 Decision 코드와 같은 이름으로 사유 반환 (예: `BLOCKED_DIRECT_WORKTREE_BUILD`)
- 기존 스크립트 내부 게이트(`BLOCKED_NON_RUNTIME_ROOT` 등)는 그대로 두고, Hook은 **에이전트 단계의 1차 방어**로만 쓴다 (중복 방어, 대체 아님)

### 3.6 스킬 이전

| 원본 | 대상 | 조치 |
|---|---|---|
| `.cursor/skills/analytics-git-management/` | `.claude/skills/analytics-git-management/` | 복사. SKILL.md의 실행 경로만 `.claude/skills/...`로 바꿈. `brief.ps1`은 상대 경로(`..\..\..\..`)라 깊이가 같아 그대로 동작 |
| `.agents/skills/analytics-git-management/` | — | 다른 도구용 사본으로 판단. Phase 3에서 사용처 확인 후 정리 여부 결정 (지금은 유지) |

`command-phrases.mdc`의 고정 문장은 규칙에 그대로 남기고(자연어 요청 지원), 같은 동작을 슬래시 명령으로도 쓸 수 있게 스킬을 추가한다:

| 스킬 | 고정 문장 | 실행 |
|---|---|---|
| `/analytics-local-up` | "analytics 로컬 기동해줘" | `scripts/cmd-analytics-local.ps1` |
| `/analytics-rebuild` | "재빌드 해줘" | `scripts/analytics_rebuild_and_verify.ps1` (기본 `-DryRun` 먼저) |
| `/analytics-compare-nas` | "analytics 로컬 NAS 비교해줘" | `scripts/analytics_compare_local_nas.ps1` |
| `/analytics-nas-deploy-verify` | NAS 배포 검증 | `deploy-analytics-nas.ps1 -LocalRelease ... -VerifyOnly` (실배포는 포함하지 않음) |

스킬 본문은 원본 규칙을 참조만 하고 조건을 다시 쓰지 않는다 (SoT 단일화).

### 3.7 `.cursorignore` 대응

Claude Code는 별도 인덱싱이 없고, 검색(Grep)은 `.gitignore`를 따른다. `.cursorignore` 항목 대부분(`web/node_modules`, `artifacts/`, `data/`, `_backups_full/`, `*.tar` 등)은 이미 `.gitignore`에 있다. 추가로 필요한 것은 대용량 파일 `Read` 차단(3.4)뿐이다. `.cursorignore`는 Cursor 병행 기간 동안 유지한다.

### 3.8 Git 추적 정책

| 파일 | 추적 |
|---|---|
| `CLAUDE.md`, `.claude/settings.json`, `.claude/rules/`, `.claude/hooks/`, `.claude/skills/` | 추적 (팀 공통) |
| `.claude/settings.local.json`, `CLAUDE.local.md` | `.gitignore`에 추가 |
| `.claude/worktrees/` (자동 생성 시) | `.gitignore`에 추가 |

git-management 스킬의 브랜치 표에 따라 이 변경은 `chore/git-hygiene` 성격이지만, 지금 브랜치(`block-m-purchase-query-product`)에는 미커밋 Block M 변경이 있으므로 **`main`에서 별도 브랜치 `chore/claude-code-migration`**을 만들어 그 브랜치 파일만 커밋한다. Block M dirty 파일은 건드리지 않는다.

---

## 4. 단계별 실행 계획

| Phase | 내용 | 산출물 | 완료 기준 |
|---|---|---|---|
| **0. 설계 승인** | 이 문서 검토 | 본 문서 | 사용자 승인 |
| **1. 병행 도입** | `CLAUDE.md`(import), `claude-code-adapter.md`, `.claude/settings.json`(deny/ask/allow), `.gitignore` 추가, 스킬 복사 | 신규 파일 5~6개 | 새 세션에서 `/memory`로 10개 규칙+adapter 로드 확인, 한국어 보고 확인 |
| **2. 안전장치·편의** | Hook(`guard-bash.ps1`), 고정 문장 스킬 4개 | Hook 1개, 스킬 4개 | 금지 명령 시험 목록 전부 차단, 허용 명령은 묻지 않음, 스킬 `-DryRun` 실행 PASS |
| **3. SoT 이전 (선택)** | Cursor 중단 확정 후 `.cursor/rules` → `.claude/rules` `git mv`, `CLAUDE.md` import 경로 교체, `.cursor/rules`에는 이전 안내 stub, `.agents/skills` 정리 판단 | 이전 기록 | 규칙 줄 수·해시 비교로 손실 0 확인 |

Phase 1·2는 운영 자산을 건드리지 않으므로 Block 승인 예외(1~9)에 해당하지 않는다. Phase 3은 규칙 파일 구조를 바꾸므로 "운영 정책 변경"으로 보고 별도 승인을 받는다.

## 5. 검증 방법

1. **규칙 로드**: 새 Claude Code 세션에서 `/memory`로 import된 파일 목록 확인 + "현재 Production baseline 태그가 뭐야?" 질문 시 JSON 값(`analytics_20261113_180143`)을 읽어 답하는지 확인.
2. **금지 명령 차단**: 시험 목록(`git reset --hard HEAD`, `git clean -n`, `git stash list`, `docker compose -f docker/analytics.local.yml up --build`, `git push --force`)을 실행 시도 → 전부 차단 기록. 실제 파괴 동작이 없도록 차단을 먼저 확인할 수 있는 형태(`-n`, 존재하지 않는 대상)로만 시험.
3. **허용 명령 무확인**: `git status`, `npm run typecheck`, `brief.ps1` 실행 시 확인 창 없음.
4. **스킬**: `/analytics-git-management` 실행 → `brief.ps1` 출력 정상.
5. **병행**: Cursor에서 같은 규칙이 그대로 적용되는지(원본 무수정이므로 변화 없어야 함).

## 6. 리스크와 대응

| 리스크 | 대응 |
|---|---|
| import한 `.mdc` frontmatter가 규칙 본문으로 읽힘 | 내용상 무해. Phase 3 이전 시 frontmatter를 Claude Code 형식으로 정리 |
| 권한 패턴이 감싼 명령을 놓침 | Hook으로 전문 검사 (3.5) |
| Hook 오탐으로 정상 작업 차단 | 차단 사유에 Decision 코드를 반환해 즉시 식별, 허용 목록 우선 시험 |
| Claude Code 자동 worktree가 저장소 안(`.claude/worktrees/`)에 생김 → 기존 `D:\dev\ERP2-analytics-agent-*` 관례와 다름 | adapter 규칙 5번으로 Registry 등록·정리 의무 부여, `.gitignore` 추가 |
| 규칙 분량(약 45KB)이 매 세션 컨텍스트 차지 | 정책상 축약 금지. 필요 시 Phase 3에서 `.claude/rules/`의 경로 한정 규칙(`paths:`)으로 일부를 필요한 파일 작업 때만 로드하도록 검토 (내용 삭제 없이 로드 시점만 조정) |
| 규칙 내 오래된 값(baseline 태그, `C:` 경로) | adapter 규칙에서 해석 보정. 원본 정정은 사용자 승인 시 `## Archived` 방식으로 별도 진행 |

## 7. 결정이 필요한 항목

1. 규칙 SoT: Phase 1을 import 방식(B)으로 시작하는 데 동의하는지
2. Cursor 병행 기간: 언제까지 Cursor를 함께 쓸지 (Phase 3 시점)
3. `.agents/skills/` 사본의 사용처 (다른 에이전트 도구에서 쓰는지)
4. 1.4의 오래된 규칙 값을 원본에서도 정정할지

---

## 8. 진행 기록 및 Phase 3 수정 (2026-12-07 추가)

| Phase | 결과 | 커밋 |
|---|---|---|
| 1. 병행 도입 | 완료 | `e4eb219` |
| 2. 안전장치·편의 | 완료 (Hook 단위 시험 47건 PASS) | `5229ad4` |
| 자율 진행 규칙 | 사용자 지시로 추가 (`.claude/rules/autonomy-and-approval.md`) | `7217c16`, `45c11fb` |
| 통합 | `canonical/main`에 병합 (`main`은 2026-10-27 이후 정지 상태라 대상에서 제외) | `17b77d7` |
| 3. 수정안 | 아래 | 이 절과 같은 커밋 |

### Phase 3 수정 사유

사용자가 Cursor를 계속 함께 쓰기로 했다("커서에서 우리가 작업한 사항들을 같이 확인할 수 있도록"). 원래 Phase 3(규칙 원본을 `.claude/rules`로 이동, `.cursor/rules`는 stub)은 Cursor 규칙을 깨뜨리므로 **취소**한다.

### Phase 3 수정안 (두 도구 공존)

1. 공용 규칙 원본은 계속 `.cursor/rules/*.mdc`. Claude Code는 `CLAUDE.md`의 `@` import로 읽는다.
2. Claude Code 전용 규칙은 `.claude/rules/*.md`. Claude Code가 자동 로드하므로 `CLAUDE.md`에서 import하지 않는다 (공식 문서: `.claude/rules`의 `.md`는 자동 로드, import와 중복 제거 없음).
3. 공용 작업 로그 `docs/agent-worklog/WORKLOG.md` + 공용 규칙 `.cursor/rules/agent-worklog.mdc`(두 도구 모두 로드). 작업 시작 시 최신 5개 항목 읽기, 종료 시 항목 추가.
4. `.cursor/skills`, `.agents/skills`, `.cursorignore`는 Cursor·다른 도구 사용을 위해 유지한다.
5. 3.6 "SoT 이전"과 6절의 "Phase 3에서 `paths:` 검토"는 Cursor 사용 중단이 결정될 때 다시 검토한다.
