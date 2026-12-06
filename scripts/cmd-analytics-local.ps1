# Analytics 로컬 기동만 (빌드 없음, ERP2-dev scripts/cmd-erp2-local.ps1 구조와 동일)
# - 기동 폴더: C:\dev\ERP2-analytics
# - lock 파일(analytics.master.lock)의 태그로 기동
# - 일반 재기동 전용: lock/baseline 과 다른 이미지로 전환하지 않는다(전환은 analytics_promote_or_rollback.ps1).
param(
  [switch] $ApplyConfigChange
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Write-Info([string] $msg) { Write-Host ("[INFO] " + $msg) -ForegroundColor Cyan }

Set-Location -Path (Split-Path -Parent $PSCommandPath) | Out-Null
Set-Location -Path (Resolve-Path ..) | Out-Null
$repoRoot = (Get-Location).Path

. (Join-Path $repoRoot 'scripts\analytics_runtime_root_guard.ps1')
Assert-AnalyticsRuntimeRoot -RepoRoot $repoRoot -Action 'cmd-analytics-local'
. (Join-Path $repoRoot 'scripts\analytics_forward_only_guard.ps1')
. (Join-Path $repoRoot 'scripts\analytics_startup_guard.ps1')

$projectName = 'analytics_master'
$composeFile = 'docker\analytics.master.yml'
$lockFile = 'docker\analytics.master.lock'

Write-Info "Analytics local up (no build): project=$projectName compose=$composeFile lock=$lockFile"

Invoke-AnalyticsProductionRestart -RepoRoot $repoRoot -ProjectName $projectName -ComposeRelPath $composeFile -LockRelPath $lockFile -ApplyConfigChange:$ApplyConfigChange

Write-Info 'Done.'
Write-Info 'Open: http://localhost:5188 (web), http://localhost:5189/health (api)'
