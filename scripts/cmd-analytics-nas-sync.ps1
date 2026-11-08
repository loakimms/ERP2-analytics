<#
.SYNOPSIS
  Analytics 프로그램 파일 NAS 전송 — 미리보기(-DryRun)만 허용, 실제 전송은 차단

.DESCRIPTION
  - 기본 실행은 차단한다(BLOCKED_NAS_PROGRAM_SYNC). 개발 폴더 전체를 NAS로 미러 복사하지 않는다.
  - -CanonicalCommit <40자 커밋> -DryRun 은 canonical/main 계보의 그 커밋을 git archive로 내보내
    보낼 파일과 보내지 않을 보호 파일(env·lock·기준 포인터·NAS compose·데이터/백업/릴리스 폴더)을 출력만 한다.
  - 공식 커밋이라도 프로그램 파일을 NAS에 직접 복사하는 것은 자동 승인되지 않는다(HOLD_NAS_PROGRAM_TRANSFER_NOT_APPROVED).
  - NAS 서비스 반영은 승인된 Candidate → deploy-analytics-nas.ps1 -CandidateLock -VerifyOnly → 백업 → M2 배포 → 검증/롤백으로만 한다.
  - 데이터 동기화와 NAS 수집 backfill 은 이 스크립트와 무관하다.

.EXAMPLE
  .\scripts\cmd-analytics-nas-sync.ps1 -CanonicalCommit <commit> -DryRun
#>
param(
  [string] $NasSharePath = "\\loa_nas\\projects\\ERP2-Dev",
  [string] $Username = "admin2",
  [string] $TargetFolderName = "ERP2-analytics",
  # 더 이상 사용하지 않는다: 미리보기 입력은 공식 커밋 export뿐이다(지정하면 차단).
  [string] $Source,
  [string] $Password,
  [string] $NasHost = "192.168.0.50",
  [string] $NasUser = "admin2",
  [string] $SshKeyPath = (Join-Path $HOME ".ssh\erp2_nas"),
  [string] $NasPath = "/volume1/projects/ERP2-Dev/ERP2-analytics",
  [switch] $SyncViaSsh,
  # 미리볼 코드: canonical/main 계보의 커밋(40자). 없으면 차단.
  [string] $CanonicalCommit = '',
  # 보낼 파일·제외 파일만 출력한다. 이것 없이는 실행하지 않는다.
  [switch] $DryRun
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..')).Path
. (Join-Path $repoRoot 'scripts\analytics_canonical_source_check.ps1')

if ($Source) {
  throw 'BLOCKED_NAS_PROGRAM_SYNC: -Source is not accepted. The preview input is only the export of -CanonicalCommit.'
}
if (-not $CanonicalCommit) {
  throw ('BLOCKED_NAS_PROGRAM_SYNC: a full-folder mirror to NAS can delete NAS-only files and overwrite env, lock and baseline files. ' +
    'Only a preview is available: -CanonicalCommit <commit on canonical/main> -DryRun. NAS deploys use deploy-analytics-nas.ps1 -CandidateLock.')
}

function Write-Info([string] $msg) { Write-Host ("[INFO] " + $msg) -ForegroundColor Cyan }

$canon = Assert-CommitInCanonical $repoRoot $CanonicalCommit
if (-not $DryRun) {
  throw ('HOLD_NAS_PROGRAM_TRANSFER_NOT_APPROVED: copying program files to NAS is not approved by a canonical commit id. ' +
    'Build an approved NAS Candidate and use deploy-analytics-nas.ps1 -CandidateLock docker/analytics.nas.candidate.lock -NasDbBackupPath <NAS backup> -VerifyOnly first. ' +
    'Use -DryRun to list what a canonical export contains.')
}
Write-Info ("Canonical commit: {0} on {1}" -f $canon.Commit, $canon.Branch)
$export = Export-CommitTree $repoRoot $CanonicalCommit @()
try {
  $stageRoot = $export.Root
  $prefix = (Resolve-Path -LiteralPath $stageRoot).Path.TrimEnd('\') + '\'
  $kept = 0
  $dropped = New-Object System.Collections.Generic.List[string]
  foreach ($f in @(Get-ChildItem -LiteralPath $stageRoot -Recurse -File -Force)) {
    $rel = $f.FullName.Substring($prefix.Length).Replace('\', '/')
    if (Test-NasProtectedPath $rel) { $dropped.Add($rel) } else { $kept++ }
  }
  Write-Info ("Code files to send: {0}; protected files not sent: {1}" -f $kept, $dropped.Count)
  foreach ($d in $dropped) { Write-Info ("  not sent: " + $d) }
  Write-Info 'DryRun: nothing transferred, NAS unchanged'
} finally {
  Remove-Item -LiteralPath $export.Dir -Recurse -Force -ErrorAction SilentlyContinue
}
