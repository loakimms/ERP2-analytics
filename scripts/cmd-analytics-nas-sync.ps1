<#
.SYNOPSIS
  Analytics 코드를 NAS로 동기화 (SMB 또는 SSH) — 공식 커밋 코드만, 삭제 없음

.DESCRIPTION
  NAS 접근 권한(SSH): ssh -o BatchMode=yes admin2@192.168.0.50 (키 인증 필요)
  - 기본 실행은 차단한다(BLOCKED_NAS_PROGRAM_SYNC). 개발 폴더 전체를 NAS로 미러 복사하지 않는다.
  - -CanonicalCommit <40자 커밋>을 지정하면, canonical/main 계보의 그 커밋을 git archive로 내보낸 코드만 보낸다.
  - env·lock·기준 포인터·NAS compose·데이터/백업/릴리스 폴더는 보내지 않는다(analytics_canonical_source_check.ps1).
  - NAS 쪽 파일은 지우지 않는다(SMB: robocopy /E, SSH: rsync/cp 삭제 옵션 없음).
  - 이미지·lock 배포는 이 스크립트가 아니라 deploy-analytics-nas.ps1 -CandidateLock 으로만 한다.
  - SMB: robocopy로 \\loa_nas\projects\ERP2-Dev\ERP2-analytics 동기화 (NAS_SMB_PASSWORD 필요)
  - SSH: tar 스트리밍 + rsync (위 SSH 접속으로 -SyncViaSsh 사용)

.EXAMPLE
  .\scripts\cmd-analytics-nas-sync.ps1 -CanonicalCommit <commit> -DryRun

.EXAMPLE
  $env:NAS_SMB_PASSWORD='***'; .\scripts\cmd-analytics-nas-sync.ps1 -CanonicalCommit <commit>

.EXAMPLE
  .\scripts\cmd-analytics-nas-sync.ps1 -CanonicalCommit <commit> -SyncViaSsh
#>
param(
  [string] $NasSharePath = "\\loa_nas\\projects\\ERP2-Dev",
  [string] $Username = "admin2",
  [string] $TargetFolderName = "ERP2-analytics",
  # 더 이상 사용하지 않는다: 동기화 입력은 공식 커밋 export뿐이다(지정하면 차단).
  [string] $Source,
  [string] $Password,

  # NAS 접근 권한: ssh -o BatchMode=yes admin2@192.168.0.50
  [string] $NasHost = "192.168.0.50",
  [string] $NasUser = "admin2",
  [string] $SshKeyPath = (Join-Path $HOME ".ssh\erp2_nas"),
  # NAS 내부 경로 (SSH 동기화 시)
  [string] $NasPath = "/volume1/projects/ERP2-Dev/ERP2-analytics",
  # SMB 대신 SSH로 동기화 (키 기반 인증 사용)
  [switch] $SyncViaSsh,
  # 보낼 코드: canonical/main 계보의 커밋(40자). 없으면 차단.
  [string] $CanonicalCommit = '',
  # 보낼 파일·제외 파일만 출력하고 전송하지 않는다.
  [switch] $DryRun
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..')).Path
. (Join-Path $repoRoot 'scripts\analytics_canonical_source_check.ps1')

if ($Source) {
  throw 'BLOCKED_NAS_PROGRAM_SYNC: -Source is not accepted. The sync input is only the export of -CanonicalCommit.'
}
if (-not $CanonicalCommit) {
  throw ('BLOCKED_NAS_PROGRAM_SYNC: a full-folder mirror to NAS can delete NAS-only files and overwrite env, lock and baseline files. ' +
    'Code sync requires -CanonicalCommit <commit on canonical/main> (try -DryRun first). Image/lock deploys use deploy-analytics-nas.ps1 -CandidateLock.')
}

# NAS SSH 접속 테스트: ssh -o BatchMode=yes admin2@192.168.0.50
$NasSshTarget = "${NasUser}@${NasHost}"
$NasSshOpts = @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no')
if ($SshKeyPath -and (Test-Path -LiteralPath $SshKeyPath)) {
  $NasSshOpts = @('-i', $SshKeyPath) + $NasSshOpts
}

function Write-Info([string] $msg) { Write-Host ("[INFO] " + $msg) -ForegroundColor Cyan }

function Test-NasSsh {
  try {
    & ssh.exe @NasSshOpts $NasSshTarget 'echo OK' 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
  } catch { return $false }
}

function Ensure-NasSession([string] $SharePath, [string] $User, [string] $Pass) {
  $accessible = $false
  try { $accessible = Test-Path -LiteralPath $SharePath } catch { $accessible = $false }
  if (-not $accessible) {
    $cmd = "net use `"$SharePath`" `"$Pass`" /user:`"$User`" /persistent:no"
    cmd.exe /c $cmd | Out-Null
    Start-Sleep -Milliseconds 300
    try { $accessible = Test-Path -LiteralPath $SharePath } catch { $accessible = $false }
  }
  if (-not $accessible) { throw "Cannot access NAS share: $SharePath" }
}

# Copy only: /E without /MIR or /PURGE never deletes files on the NAS. /XF repeats the protected names.
function Invoke-Robocopy([string] $Src, [string] $Dst) {
  if (-not (Test-Path -LiteralPath $Src)) { throw "SRC_NOT_FOUND: $Src" }
  if (-not (Test-Path -LiteralPath $Dst)) { New-Item -ItemType Directory -Force -Path $Dst | Out-Null }

  $xfArgs = @('/XF', 'env.*.local', 'env.analytics.*', 'env.firebase*', '.env*', '*.lock', '*.lock.*', 'CURRENT_PRODUCTION_BASELINE.json', 'analytics.nas.master*.yml', '*.tar', '*.zip', '*.7z', '*.iso')

  Write-Info "Sync (copy only, no delete): $Src -> $Dst"
  & robocopy $Src $Dst /E /R:1 /W:2 /MT:16 /NFL /NDL /NP /XJ @xfArgs | Out-Null
  $code = $LASTEXITCODE
  if ($code -gt 3) { throw "Robocopy failed with exit code $code." }
}

$canon = Assert-CommitInCanonical $repoRoot $CanonicalCommit
Write-Info ("Canonical commit: {0} on {1}" -f $canon.Commit, $canon.Branch)
$export = Export-CommitTree $repoRoot $CanonicalCommit @()
try {
  $stageRoot = $export.Root
  $prefix = (Resolve-Path -LiteralPath $stageRoot).Path.TrimEnd('\') + '\'
  $kept = 0
  $dropped = New-Object System.Collections.Generic.List[string]
  foreach ($f in @(Get-ChildItem -LiteralPath $stageRoot -Recurse -File -Force)) {
    $rel = $f.FullName.Substring($prefix.Length).Replace('\', '/')
    if (Test-NasProtectedPath $rel) { Remove-Item -LiteralPath $f.FullName -Force; $dropped.Add($rel) } else { $kept++ }
  }
  Write-Info ("Code files to send: {0}; protected files not sent: {1}" -f $kept, $dropped.Count)
  foreach ($d in $dropped) { Write-Info ("  not sent: " + $d) }

  if ($DryRun) {
    Write-Info 'DryRun: nothing transferred, NAS unchanged'
    return
  }

  if ($SyncViaSsh) {
    Write-Info "Sync via SSH: $NasSshTarget (ssh -o BatchMode=yes $NasSshTarget)"
    if (-not (Test-NasSsh)) {
      throw "SSH 연결 실패: $NasSshTarget (ssh -o BatchMode=yes $NasSshTarget 확인, 키 인증 필요)"
    }

    $ts = Get-Date -Format 'yyyyMMdd_HHmmss'
    $remoteTmpDir = "$NasPath/.tmp_sync"
    $remoteArchive = "$remoteTmpDir/analytics_sync_$ts.tgz"
    $remoteStage = "$remoteTmpDir/stage_$ts"

    Write-Info "tar | ssh: $stageRoot -> ${NasSshTarget}:${remoteArchive}"
    & ssh.exe @NasSshOpts $NasSshTarget "mkdir -p `"$remoteTmpDir`""
    & tar.exe -czf - -C $stageRoot . | & ssh.exe @NasSshOpts $NasSshTarget "cat > `"$remoteArchive`""
    if ($LASTEXITCODE -ne 0) { throw "SSH upload failed ($LASTEXITCODE)" }

    $syncScript = @"
set -euo pipefail
ARCH="$remoteArchive"
STAGE="$remoteStage"
DEST="$NasPath"
mkdir -p "`$STAGE"
tar -xzf "`$ARCH" -C "`$STAGE"
if command -v rsync >/dev/null 2>&1; then
  rsync -av --checksum --no-times --omit-dir-times "`$STAGE"/ "`$DEST"/
else
  cp -a "`$STAGE"/. "`$DEST"/
fi
rm -rf "`$STAGE" "`$ARCH"
echo "Done. Synced to `$DEST"
"@
    $payload = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($syncScript))
    $payload | & ssh.exe @NasSshOpts $NasSshTarget 'bash -lc "tr -d ''\r'' | base64 -d | bash"'
    if ($LASTEXITCODE -ne 0) { throw "SSH extract/sync failed ($LASTEXITCODE)" }

    Write-Info "Done. Synced to $NasPath (via SSH)"
  } else {
    if (-not $Password) { $Password = [string]($env:NAS_SMB_PASSWORD) }
    if (-not $Password) {
      throw "NAS_SMB_PASSWORD가 필요합니다. (예: PowerShell에서 `$env:NAS_SMB_PASSWORD='***' 설정 후 다시 실행). 또는 SMB 대신 SSH: -SyncViaSsh"
    }

    Ensure-NasSession -SharePath $NasSharePath -User $Username -Pass $Password
    $destRoot = Join-Path $NasSharePath $TargetFolderName
    Invoke-Robocopy -Src $stageRoot -Dst $destRoot

    Write-Info "Done. Synced to $destRoot"
  }
} finally {
  Remove-Item -LiteralPath $export.Dir -Recurse -Force -ErrorAction SilentlyContinue
}
