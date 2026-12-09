# guard-bash.ps1 단위 시험. 명령을 실행하지 않고 판정 함수만 검사한다.
# 실행: pwsh -NoProfile -ExecutionPolicy Bypass -File .claude/hooks/test-guard-bash.ps1

$ErrorActionPreference = 'Stop'
$env:GUARD_BASH_LIBRARY_ONLY = '1'
. (Join-Path $PSScriptRoot 'guard-bash.ps1')
$env:GUARD_BASH_LIBRARY_ONLY = $null

# 기대값: 차단이면 Decision 코드 접두사, 허용이면 $null
$cases = @(
  @('git reset --hard HEAD', 'BLOCKED_GIT_RESET_HARD'),
  @('git -C "D:/dev/ERP2-analytics" reset --hard origin/main', 'BLOCKED_GIT_RESET_HARD'),
  @('git clean -fdx', 'BLOCKED_GIT_CLEAN'),
  @('git -C /d/dev/ERP2-analytics clean -n', 'BLOCKED_GIT_CLEAN'),
  @('git -c core.quotepath=false stash push -m x', 'BLOCKED_GIT_STASH'),
  @('git -C /d/dev/ERP2-analytics stash', 'BLOCKED_GIT_STASH'),
  @('pwsh -NoProfile -Command "git stash pop"', 'BLOCKED_GIT_STASH'),
  @('git push --force origin main', 'BLOCKED_GIT_FORCE_PUSH'),
  @('git push origin +main', 'BLOCKED_GIT_FORCE_PUSH'),
  @('git push -f', 'BLOCKED_GIT_FORCE_PUSH'),
  @('git push --force-with-lease origin x', 'BLOCKED_GIT_FORCE_PUSH'),
  @('git checkout -- api/main.py', 'BLOCKED_GIT_DISCARD_WORKTREE'),
  @('git checkout .', 'BLOCKED_GIT_DISCARD_WORKTREE'),
  @('git restore api/main.py', 'BLOCKED_GIT_DISCARD_WORKTREE'),
  @('git switch --discard-changes main', 'BLOCKED_GIT_DISCARD_WORKTREE'),
  @('git branch -D old', 'BLOCKED_GIT_FORCE_BRANCH'),
  @('git worktree remove --force D:/dev/x', 'BLOCKED_GIT_FORCE_WORKTREE_REMOVE'),
  @('docker system prune -af', 'BLOCKED_DOCKER_GLOBAL_PRUNE'),
  @('docker volume prune', 'BLOCKED_DOCKER_GLOBAL_PRUNE'),
  @('docker compose -f docker/analytics.local.yml up -d --build', 'BLOCKED_DIRECT_WORKTREE_BUILD'),
  @('docker-compose up --build', 'BLOCKED_DIRECT_WORKTREE_BUILD'),
  @('docker build -t x ./api', 'BLOCKED_DIRECT_WORKTREE_BUILD'),
  @('docker buildx build ./web', 'BLOCKED_DIRECT_WORKTREE_BUILD'),
  @('pwsh -File scripts/analytics_rebuild_and_verify.ps1 --build-from-worktree', 'BLOCKED_PRODUCTION_BASELINE_BYPASS'),
  @('powershell.exe -File .\scripts\deploy-analytics-nas.ps1 -LocalRelease -VerifyOnly', 'BLOCKED_NAS_DEPLOY_REQUIRES_PWSH7'),
  @('pwsh -File .\scripts\upload-nas-lock.ps1', 'BLOCKED_NAS_LOCK_UPLOAD'),
  @('pwsh -File .\scripts\start-analytics-local.ps1', 'BLOCKED_BYPASS_START'),
  @('docker stop erp2-dev-api', 'BLOCKED_ERP2_DEV_CROSS_PROJECT'),
  @('ssh admin2@192.168.0.50 "/usr/local/bin/docker exec analytics-nas-db pg_dump -Fc > /volume1/projects/ERP2-Dev/ERP2-analytics/backups/x.dump"', $null),
  @('ssh admin2@192.168.0.50 "ls -la /volume1/projects/ERP2-Dev/ERP2-analytics/backups; docker ps"', $null),
  @('ssh admin2@192.168.0.50 "docker compose -f /volume1/projects/ERP2-Dev/docker-compose.yml up -d"', 'BLOCKED_ERP2_DEV_CROSS_PROJECT'),
  @('ssh admin2@192.168.0.50 "rm -rf /volume1/projects/ERP2-Dev/ERP2-analytics-old"', 'BLOCKED_ERP2_DEV_CROSS_PROJECT'),
  @('docker stop erp2-dev-api; ls /volume1/projects/ERP2-Dev/ERP2-analytics', 'BLOCKED_ERP2_DEV_CROSS_PROJECT'),
  @('Stop-Process -Id (Get-NetTCPConnection -LocalPort 5299).OwningProcess', 'BLOCKED_ERP2_DEV_CROSS_PROJECT'),

  # 허용되어야 하는 명령
  @('git status --short', $null),
  @('git -C /d/dev/ERP2-analytics stash list', $null),
  @('git stash show -p', $null),
  @('git restore --staged api/main.py', $null),
  @('git checkout -b chore/x', $null),
  @('git switch main', $null),
  @('git push -u origin chore/claude-code-migration', $null),
  @('git log --oneline -5', $null),
  @('git -c core.quotepath=false commit-tree abc -p main', $null),
  @('docker ps --format "{{.Names}}"', $null),
  @('docker compose -f docker/analytics.local.yml --env-file docker/analytics.local.lock ps', $null),
  @('pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\cmd-analytics-local.ps1', $null),
  @('pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\analytics_rebuild_and_verify.ps1 -DryRun', $null),
  @('pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\deploy-analytics-nas.ps1 -LocalRelease -NasDbBackupPath /x -VerifyOnly', $null),
  @('npm run typecheck', $null),
  @('curl -s http://localhost:5189/api/version', $null),
  @('netstat -ano | findstr 8086', $null),
  @('cat .git/index | head', $null)
)

$fail = 0
foreach ($case in $cases) {
  $cmd = $case[0]; $expected = $case[1]
  $actual = Get-GuardDecision -Command $cmd
  $ok = if ($null -eq $expected) { $null -eq $actual } else { $actual -and $actual.StartsWith($expected) }
  if (-not $ok) {
    $fail++
    Write-Host ("FAIL  {0}`n      expected={1}`n      actual={2}" -f $cmd, $expected, $actual)
  }
}
Write-Host ("cases={0} fail={1}" -f $cases.Count, $fail)
if ($fail -gt 0) { exit 1 }
