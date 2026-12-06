<#
.SYNOPSIS
  운영 실행 폴더(Runtime Root) 기록 확인·등록.

.EXAMPLE
  pwsh -NoProfile -File .\scripts\analytics_runtime_root.ps1 -Show
  pwsh -NoProfile -File .\scripts\analytics_runtime_root.ps1 -Register -Root D:\dev\ERP2-analytics-release-seo-20261130 -Reason "Block I-4B"
#>
param(
  [switch] $Show,
  [switch] $Register,
  [string] $Root = '',
  [string] $Reason = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

. (Join-Path (Split-Path -Parent $PSCommandPath) 'analytics_runtime_root_guard.ps1')

$recordPath = Get-AnalyticsRuntimeRootRecordPath

if ($Register) {
  if (-not $Root.Trim()) { throw 'BLOCKED_RUNTIME_ROOT_REGISTER_INVALID: -Root is required' }
  if (-not $Reason.Trim()) { throw 'BLOCKED_RUNTIME_ROOT_REGISTER_INVALID: -Reason is required' }
  $full = [IO.Path]::GetFullPath($Root).TrimEnd('\')
  foreach ($rel in @('docker\analytics.master.yml', 'docker\analytics.master.lock', 'governance\CURRENT_PRODUCTION_BASELINE.json', 'scripts\analytics_promote_or_rollback.ps1')) {
    if (-not (Test-Path -LiteralPath (Join-Path $full $rel) -PathType Leaf)) { throw ("BLOCKED_RUNTIME_ROOT_REGISTER_INVALID: missing " + $rel + " under " + $full) }
  }
  $previous = Get-AnalyticsRuntimeRootRecord
  $history = @()
  if ($null -ne $previous) {
    $names = @($previous.PSObject.Properties.Name)
    if ($names -contains 'history') { $history = @($previous.history) }
    $history += [ordered]@{
      runtimeRoot = $previous.runtimeRoot
      registeredAt = if ($names -contains 'registeredAt') { $previous.registeredAt } else { $null }
      reason = if ($names -contains 'reason') { $previous.reason } else { $null }
    }
  }
  $record = [ordered]@{
    schema = 'erp2-analytics-runtime-root/v1'
    runtimeRoot = $full
    composeProject = 'analytics_master'
    registeredAt = (Get-Date).ToString('o')
    reason = $Reason.Trim()
    history = $history
  }
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $recordPath) | Out-Null
  $record | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $recordPath -Encoding UTF8
  Write-Host ("RUNTIME_ROOT_REGISTERED " + $full + " -> " + $recordPath)
  exit 0
}

$current = Get-AnalyticsRuntimeRootRecord
if ($null -eq $current) {
  Write-Host ("RUNTIME_ROOT_UNREGISTERED (" + $recordPath + ")")
  exit 1
}
Write-Host ("RUNTIME_ROOT " + $current.runtimeRoot + " (" + $recordPath + ")")
