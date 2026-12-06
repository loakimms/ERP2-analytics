param(
  [ValidateSet('local')]
  [string] $Target = 'local',

  [switch] $ApplyConfigChange
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Write-Info([string] $msg) { Write-Host ("[INFO] " + $msg) -ForegroundColor Cyan }

function Get-RepoRoot {
  $sd = Split-Path -Parent $PSCommandPath
  return (Resolve-Path (Join-Path $sd '..')).Path
}

function Assert-CanonicalRoot([string] $RepoRoot) {
  $sentinel = Join-Path $RepoRoot 'CANONICAL_ROOT.txt'
  if (-not (Test-Path -LiteralPath $sentinel)) { return }
  $expected = (Get-Content -LiteralPath $sentinel -TotalCount 1 -ErrorAction Stop).Trim()
  if (-not $expected) { return }
  if ($RepoRoot -ne $expected) {
    throw ("이 폴더는 CANONICAL_ROOT.txt에 의해 실행이 차단되었습니다. expected='" + $expected + "' actual='" + $RepoRoot + "' (단일 폴더 운영 원칙)")
  }
}

$repoRoot = Get-RepoRoot
Set-Location -Path $repoRoot | Out-Null
Assert-CanonicalRoot -RepoRoot $repoRoot
. (Join-Path $repoRoot 'scripts\analytics_runtime_root_guard.ps1')
Assert-AnalyticsRuntimeRoot -RepoRoot $repoRoot -Action 'analytics_up'

. (Join-Path $repoRoot 'scripts\analytics_forward_only_guard.ps1')
. (Join-Path $repoRoot 'scripts\analytics_startup_guard.ps1')

$projectName = 'analytics_master'
$composeFile = 'docker\analytics.master.yml'
$masterLock = 'docker\analytics.master.lock'

Write-Info 'Up analytics-db, then analytics-web/analytics-api (no build, force-recreate app)'
Invoke-AnalyticsProductionRestart -RepoRoot $repoRoot -ProjectName $projectName -ComposeRelPath $composeFile -LockRelPath $masterLock -ForceRecreateApp -ApplyConfigChange:$ApplyConfigChange

& docker compose -p $projectName -f (Join-Path $repoRoot $composeFile) @(Get-AnalyticsComposeEnvArgs (Get-AnalyticsProductionEnvFiles -RepoRoot $repoRoot -LockRelPath $masterLock)) ps
Write-Info 'DONE'
