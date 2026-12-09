# Claude Code PreToolUse Hook: Bash/PowerShell 명령 전문 검사 (2026-12-07 추가)
#
# 근거 규칙: .cursor/rules/*.mdc (forward-only, roll-back-prevention, multi-agent, block-approval,
#           command-phrases, project-scope), .claude/rules/claude-code-adapter.md
# 역할: 권한 패턴(접두사 일치)이 놓치는 감싼 명령(git -C <path> stash, pwsh -Command "...")까지
#       에이전트 단계에서 1차 차단한다. 스크립트 내부 게이트(BLOCKED_NON_RUNTIME_ROOT 등)를 대체하지 않는다.
# 동작: 차단 시 exit 2 + stderr에 Decision 코드. 그 외 exit 0.
#       Hook 자체 오류(입력 해석 실패 등)는 정상 작업을 멈추지 않도록 exit 0 + stderr 경고(fail-open).
# 시험: .claude/hooks/test-guard-bash.ps1

$ErrorActionPreference = 'Stop'

function Get-GuardDecision {
  param([string] $Command)

  if ([string]::IsNullOrWhiteSpace($Command)) { return $null }
  $c = ($Command -replace '\s+', ' ')

  # --- git 하위 명령 단위 검사 (전역 옵션 -C/-c/--git-dir 등을 건너뛴다) ---
  $gitRx = '(?i)(?<![\w.-])git(?:\.exe)?(?:\s+(?:-C\s+(?:"[^"]*"|''[^'']*''|\S+)|-c\s+(?:"[^"]*"|''[^'']*''|\S+)|--[\w-]+(?:=(?:"[^"]*"|''[^'']*''|\S+))?|-P))*\s+(?<sub>[\w-]+)(?<rest>[^|;&\r\n]*)'
  foreach ($m in [regex]::Matches($c, $gitRx)) {
    $sub = $m.Groups['sub'].Value.ToLowerInvariant()
    $rest = ' ' + $m.Groups['rest'].Value + ' '
    switch ($sub) {
      'reset' {
        if ($rest -match '(?i)\s--hard\b|\s--merge\b|\s--keep\b') { return 'BLOCKED_GIT_RESET_HARD: git reset --hard 류는 금지 (다른 변경 삭제 위험)' }
      }
      'clean' { return 'BLOCKED_GIT_CLEAN: git clean 금지 (미추적 파일 삭제 위험)' }
      'stash' {
        if ($rest -notmatch '(?i)^\s*(list|show)\b') { return 'BLOCKED_GIT_STASH: git stash 금지 (list/show만 허용)' }
      }
      'push' {
        if ($rest -match '(?i)\s(--force|--force-with-lease|--force-if-includes|-f)(\s|=)|\s\+\S|\s--mirror\b|\s--delete\b|\s-d\s') { return 'BLOCKED_GIT_FORCE_PUSH: force/mirror/delete push 금지' }
      }
      'checkout' {
        if ($rest -match '(?i)\s(-f|--force)\s|\s--\s|\s\.\s*$|\s--theirs\b|\s--ours\b') { return 'BLOCKED_GIT_DISCARD_WORKTREE: git checkout으로 작업 내용 덮어쓰기 금지 (브랜치 전환만 허용)' }
      }
      'switch' {
        if ($rest -match '(?i)\s(-f|--force|--discard-changes)\s') { return 'BLOCKED_GIT_DISCARD_WORKTREE: git switch --discard-changes/-f 금지' }
      }
      'restore' {
        $onlyStaged = ($rest -match '(?i)\s(--staged|-S)\s') -and ($rest -notmatch '(?i)\s(--worktree|-W)\s')
        if (-not $onlyStaged) { return 'BLOCKED_GIT_DISCARD_WORKTREE: git restore는 --staged만 허용 (작업 트리 내용 유지)' }
      }
      'branch' {
        if ($rest -match '(?i)\s-D\s|\s--delete\s.*--force|\s-f\s') { return 'BLOCKED_GIT_FORCE_BRANCH: 강제 브랜치 삭제·덮어쓰기 금지' }
      }
      'worktree' {
        if ($rest -match '(?i)^\s*(remove|prune)\b.*(\s--force|\s-f)\b') { return 'BLOCKED_GIT_FORCE_WORKTREE_REMOVE: worktree 강제 삭제 금지' }
      }
    }
  }

  # --- Docker ---
  if ($c -match '(?i)\bdocker\s+(system|image|volume|builder|container|network|buildx)\s+prune\b') {
    return 'BLOCKED_DOCKER_GLOBAL_PRUNE: 전역 Docker prune 금지 (이름 지정 정리만, analytics_lifecycle_cleanup.ps1 사용)'
  }
  if ($c -match '(?i)\bdocker(?:-compose|\s+compose)\b[^|;&]*\bup\b[^|;&]*\s--build\b') {
    return 'BLOCKED_DIRECT_WORKTREE_BUILD: compose up --build 금지 (표준 재빌드 scripts/analytics_rebuild_and_verify.ps1만 사용)'
  }
  if ($c -match '(?i)\bdocker(?:\s+buildx)?\s+build\b' -or $c -match '(?i)\bdocker(?:-compose|\s+compose)\b[^|;&]*\sbuild\b') {
    return 'BLOCKED_DIRECT_WORKTREE_BUILD: 직접 docker build 금지 (Candidate snapshot 기반 표준 재빌드만 사용)'
  }

  # --- Production baseline 우회 옵션 ---
  if ($c -match '(?i)--force-old-base|--ignore-baseline|--build-from-worktree|-ForceOldBase\b|-IgnoreBaseline\b|-BuildFromWorktree\b') {
    return 'BLOCKED_PRODUCTION_BASELINE_BYPASS: Production baseline 우회 옵션은 두지 않는다'
  }

  # --- 기동·배포 스크립트 ---
  if ($c -match '(?i)(?<![\w-])powershell(?:\.exe)?\b[^|;&]*deploy-analytics-nas\.ps1') {
    return 'BLOCKED_NAS_DEPLOY_REQUIRES_PWSH7: NAS 배포는 PowerShell 7(pwsh)로만 실행'
  }
  if ($c -match '(?i)upload-nas-lock\.ps1') { return 'BLOCKED_NAS_LOCK_UPLOAD: upload-nas-lock.ps1 사용 금지 (deploy-analytics-nas.ps1만 사용)' }
  if ($c -match '(?i)generate-analytics-nas-sync-files\.ps1') { return 'BLOCKED_NAS_SYNC_PACKAGE: NAS 동기화 패키지 생성 금지' }
  if ($c -match '(?i)verify-analytics-nas-after-copy\.ps1') { return 'BLOCKED_NAS_SERVICE_CHANGE_OUTSIDE_M2: M2 절차 밖 NAS 서비스 변경 금지' }
  if ($c -match '(?i)(?<![\w-])start-analytics[\w-]*\.ps1') {
    return 'BLOCKED_BYPASS_START: start-analytics*.ps1 직접 기동 금지 (scripts/cmd-analytics-local.ps1 또는 analytics_up.ps1 사용)'
  }

  # --- ERP2-dev 교차 오염 ---
  # 예외(2026-12-09 사용자 승인): NAS의 analytics 운영 폴더 경로는 상위 폴더 이름에 "ERP2-Dev"가 들어 있지만
  # ERP2-dev 프로젝트가 아니다(deploy-analytics-nas.ps1 기본 NasPath). 이 경로 문자열만 지우고 나머지를 그대로 검사한다.
  $cErp2 = $c -replace '(?i)/volume1/projects/ERP2-Dev/ERP2-analytics(?![\w-])', '<NAS_ANALYTICS_ROOT>'
  if ($cErp2 -match '(?i)erp2-dev|erp2_dev|(?<!\d)(5299|8086)(?!\d)') {
    if ($cErp2 -match '(?i)\b(docker|docker-compose|stop-process|taskkill|kill|remove-item|rm|del|set-content|out-file)\b|\bgit\b[^|;&]*\b(commit|push|checkout|reset|merge|rebase|restore)\b|\bcmd-erp2|\bstart-erp2') {
      return 'BLOCKED_ERP2_DEV_CROSS_PROJECT: 이 워크스페이스에서 ERP2-dev 코드·스택·포트(5299/8086)를 조작하지 않는다'
    }
  }

  return $null
}

# 시험 스크립트가 함수만 불러갈 때는 stdin 처리 생략
if ($env:GUARD_BASH_LIBRARY_ONLY -eq '1') { return }

try {
  [Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
  $raw = [Console]::In.ReadToEnd()
  if ([string]::IsNullOrWhiteSpace($raw)) { exit 0 }
  $payload = $raw | ConvertFrom-Json
  $command = [string]$payload.tool_input.command
} catch {
  [Console]::Error.WriteLine("guard-bash: 입력 해석 실패, 검사 생략 (fail-open): $($_.Exception.Message)")
  exit 0
}

$decision = Get-GuardDecision -Command $command
if ($decision) {
  [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
  [Console]::Error.WriteLine("$decision`n근거: CLAUDE.md가 불러오는 .cursor/rules 규칙. 이 차단은 우회하지 말고, 필요한 작업이면 사용자에게 보고한다.")
  exit 2
}
exit 0
