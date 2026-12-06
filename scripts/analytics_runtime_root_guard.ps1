<#
.SYNOPSIS
  운영 실행 폴더(Runtime Root) 고정 가드. 다른 스크립트에서 dot-source 한다.

.DESCRIPTION
  승격·전환·기동 스크립트는 자기 폴더를 운영 기준으로 삼는다. 그래서 개발 폴더에서 실행하면
  그 폴더의 오래된 lock 으로 운영이 바뀔 수 있었다.
  운영 폴더는 저장소 밖 기록 파일 하나로만 정한다. 등록되지 않았거나 다른 폴더면 차단한다.

  기록 파일: $env:ERP2_ANALYTICS_RUNTIME_ROOT_FILE (테스트용) 또는
             %LOCALAPPDATA%\ERP2-Analytics-Ops\runtime-root.json
#>

function Get-AnalyticsRuntimeRootRecordPath {
  $override = [string]$env:ERP2_ANALYTICS_RUNTIME_ROOT_FILE
  if ($override.Trim()) { return $override.Trim() }
  return (Join-Path $env:LOCALAPPDATA 'ERP2-Analytics-Ops\runtime-root.json')
}

function ConvertTo-AnalyticsNormalizedRoot([string] $Path) {
  return ([IO.Path]::GetFullPath($Path)).TrimEnd('\').ToLowerInvariant()
}

function Get-AnalyticsRuntimeRootRecord {
  $path = Get-AnalyticsRuntimeRootRecordPath
  if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
  $record = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
  if (-not ([string]$record.runtimeRoot).Trim()) { throw ("BLOCKED_RUNTIME_ROOT_RECORD_INVALID: runtimeRoot is empty in " + $path) }
  return $record
}

function Assert-AnalyticsRuntimeRoot([string] $RepoRoot, [string] $Action) {
  $recordPath = Get-AnalyticsRuntimeRootRecordPath
  $record = Get-AnalyticsRuntimeRootRecord
  if ($null -eq $record) {
    throw ("BLOCKED_RUNTIME_ROOT_UNREGISTERED: 운영 실행 폴더가 등록되지 않아 '" + $Action + "'을(를) 실행하지 않습니다. 등록: scripts\analytics_runtime_root.ps1 -Register -Root <운영 폴더> (기록 파일 " + $recordPath + ")")
  }
  if ((ConvertTo-AnalyticsNormalizedRoot $RepoRoot) -ne (ConvertTo-AnalyticsNormalizedRoot ([string]$record.runtimeRoot))) {
    throw ("BLOCKED_NON_RUNTIME_ROOT: '" + $Action + "'은(는) 운영 실행 폴더에서만 실행합니다. runtimeRoot='" + $record.runtimeRoot + "' actual='" + $RepoRoot + "'")
  }
}

function Get-AnalyticsArtifactDir([string] $RepoRoot, [ValidateSet('nas_image_tars', 'candidate_locks', 'nas_compose_archive')] [string] $Kind) {
  $dir = Join-Path $RepoRoot ('_backups\' + $Kind)
  if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
  return $dir
}
