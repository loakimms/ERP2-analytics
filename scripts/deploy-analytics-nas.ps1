<#
.SYNOPSIS
  Analytics 이미지: 로컬에서 생성(save) → NAS로 복사 → NAS에서 load → 재기동 → 검증

.DESCRIPTION
  룰: NAS에서는 빌드하지 않음. 로컬 master lock 태그 기준으로 이미지 tar 생성 후 NAS에 반영.
  NAS 접근: ssh -o BatchMode=yes admin2@192.168.0.50 (키 인증 필요, 비밀번호 불필요).
  - docker/analytics.master.lock 태그로 docker save
  - docker/analytics.nas.master.lock 을 master와 동일 태그로 갱신
  - SSH(scp)로 tar + nas lock 복사
  - SSH로 NAS에서 docker load → compose up (web/api) → 검증
  - NAS 쓰기는 -CandidateLock 배포만 허용한다(없으면 BLOCKED_NAS_DEPLOY_WITHOUT_CANDIDATE, -VerifyOnly는 허용).
  - Candidate는 canonical/main 계보 커밋과 바이트가 같아야 하고, NAS compose와 NAS 승인 가이드를 확인한다.
  - Candidate 프로그램 코드는 로컬에서 검증·승격되어 실행 중인 운영 코드와 같아야 한다
    (HOLD_NAS_LOCAL_VERIFICATION_MISSING / HOLD_NAS_CODE_NOT_LOCALLY_VERIFIED, 우회 옵션 없음).

.EXAMPLE
  pwsh -NoProfile -File .\scripts\deploy-analytics-nas.ps1
#>
param(
  # NAS 접근: ssh -o BatchMode=yes admin2@192.168.0.50
  [string] $NasHost = '192.168.0.50',
  [string] $NasUser = 'admin2',
  [string] $NasPath = '/volume1/projects/ERP2-Dev/ERP2-analytics',
  # 동일 태그로 반복 실행 시, 기존 tar가 충분히 크면 docker save를 생략한다.
  [switch] $ForceSave,
  # 릴리스 기준선/Host Agent/이미지 검사만 수행하고 lock 갱신·NAS 쓰기 전에 종료한다.
  [switch] $VerifyOnly,
  # NAS 업로드 방식. 자동 전환은 없다: scp가 실패하면 원인을 확인한 뒤 명시적으로 ssh-stdin을 선택한다.
  [ValidateSet('scp', 'ssh-stdin')] [string] $TransferMethod = 'scp',
  # NAS 계보 Candidate 배포: docker/analytics.nas.candidate.lock (analytics_build_candidate.ps1 -Target nas 산출물).
  # 지정하면 master lock·CURRENT 대신 이 Candidate를 배포한다. 로컬 lock·포인터는 바꾸지 않고, Firebase 관리자 env는 업로드하지 않으며,
  # NAS 실제 lock이 Candidate 기준선과 같을 때만 진행하고, 재기동 후 검증 실패 시 이전 NAS lock으로 되돌린다.
  [string] $CandidateLock = '',
  # CandidateLock 배포의 사전 조건: 배포 직전에 만든 NAS DB 백업 파일(NAS 경로, 비어 있으면 HOLD)
  [string] $NasDbBackupPath = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

# Without a NAS candidate this script would overwrite the NAS lock with the local master tag (without reading the
# live NAS lock) and could upload the local Firebase admin env. Only the candidate deploy may write to NAS.
if (-not $CandidateLock -and -not $VerifyOnly) {
  throw ('BLOCKED_NAS_DEPLOY_WITHOUT_CANDIDATE: NAS writes require -CandidateLock docker/analytics.nas.candidate.lock ' +
    '(live NAS lock check, DB backup, previous lock kept, rollback, NAS Firebase admin env kept). -VerifyOnly remains available.')
}
. (Join-Path (Split-Path -Parent $PSCommandPath) 'analytics_canonical_source_check.ps1')

function Write-Info([string] $m) { Write-Host "[INFO] $m" -ForegroundColor Cyan }
function Write-Step([string] $m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Assert-Ok([string] $what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit=$LASTEXITCODE)" } }
function Assert-RemotePathExists([string] $Path, [string] $Label) {
  if (-not $Path) { throw "Remote path is empty: $Label" }
}
function Get-TextMatch([string] $Path, [string] $Pattern, [string] $Label) {
  if (-not (Test-Path -LiteralPath $Path)) { throw "Missing file for ${Label}: $Path" }
  $text = Get-Content -LiteralPath $Path -Raw
  $m = [regex]::Match($text, $Pattern, [System.Text.RegularExpressions.RegexOptions]::Multiline)
  if (-not $m.Success) { throw "Could not parse $Label from $Path" }
  return [string]$m.Groups[1].Value
}
function Get-FileSha256([string] $Path) {
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Format-NativeArg([string] $Arg) {
  if ($Arg -notmatch '[\s"]') { return $Arg }
  return '"' + ($Arg -replace '"', '\"') + '"'
}
# Killing the local ssh does not stop docker on the NAS: on timeout the remote state is reported and marked unknown,
# which keeps the NAS deploy lock in place so nothing re-runs until a human has checked.
$script:RemoteStateUnknown = $false
function Invoke-RemoteStep {
  param(
    [Parameter(Mandatory)] [string] $Label,
    [Parameter(Mandatory)] [string] $Command,
    [Parameter(Mandatory)] [string[]] $SshOpts,
    [Parameter(Mandatory)] [string] $SshTarget,
    [int] $TimeoutSec = 300
  )
  $outFile = [IO.Path]::GetTempFileName()
  $errFile = [IO.Path]::GetTempFileName()
  $started = Get-Date
  Write-Step ("NAS: {0} (start {1:HH:mm:ss}, timeout {2}s)" -f $Label, $started, $TimeoutSec)
  try {
    $argLine = (@($SshOpts) + @($SshTarget, $Command) | ForEach-Object { Format-NativeArg $_ }) -join ' '
    $p = Start-Process -FilePath 'ssh.exe' -ArgumentList $argLine -RedirectStandardOutput $outFile -RedirectStandardError $errFile -NoNewWindow -PassThru
    $null = $p.Handle
    if (-not $p.WaitForExit($TimeoutSec * 1000)) {
      try { $p.Kill($true); $null = $p.WaitForExit(10000) } catch { }
      $script:RemoteStateUnknown = $true
      $ps = (& ssh.exe @SshOpts $SshTarget "ps -eo pid,etime,args | grep -E 'docker (load|compose)' | grep -v grep || echo none" 2>$null | Out-String).Trim()
      throw "NAS step '$Label' exceeded ${TimeoutSec}s; remote docker processes: $ps"
    }
    $p.WaitForExit()
    $out = ((Get-Content -LiteralPath $outFile -Raw -ErrorAction SilentlyContinue) + '').TrimEnd()
    $err = ((Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue) + '').TrimEnd()
    if ($out) { Write-Host $out }
    $sec = ((Get-Date) - $started).TotalSeconds
    if ($p.ExitCode -ne 0) { throw "NAS step '$Label' failed (exit=$($p.ExitCode), ${sec}s) $err" }
    if ($err) { Write-Host $err }
    Write-Step ("NAS: {0} done (end {1:HH:mm:ss}, {2:N1}s, exit 0)" -f $Label, (Get-Date), $sec)
    return $out
  } finally {
    Remove-Item -LiteralPath $outFile, $errFile -Force -ErrorAction SilentlyContinue
  }
}
# Upload contract: the file is written to a unique .part file and renamed to $RemotePath only after remote size
# and SHA-256 equal the local values. Never pipe the file through PowerShell objects (`Get-Content -AsByteStream |`
# emits one object per byte, ~0.05 MB/s).
# - scp: legacy SCP protocol (-O); default SFTP mode cannot see /volume1 paths on Synology. ~90 MiB/s measured.
# - ssh-stdin: file handed to ssh as a raw OS stdin handle. ~20 MiB/s measured.
# There is no automatic fallback between methods: a failure stops the deploy and the method is chosen explicitly.
function Send-FileViaSshBinary {
  param(
    [Parameter(Mandatory)] [string] $LocalPath,
    [Parameter(Mandatory)] [string] $RemotePath,
    [Parameter(Mandatory)] [string] $Label,
    [Parameter(Mandatory)] [string[]] $SshOpts,
    [Parameter(Mandatory)] [string] $SshTarget,
    [ValidateSet('scp', 'ssh-stdin')] [string] $Method = 'scp',
    [string] $SshExe = 'ssh.exe',
    [string] $ScpExe = 'scp.exe',
    [int] $TimeoutSec = 0
  )
  if (-not (Test-Path -LiteralPath $LocalPath -PathType Leaf)) { throw "Missing local file: $LocalPath" }
  if ($RemotePath -notmatch '^/[A-Za-z0-9._/@+-]+$') { throw "Unsafe remote path for ${Label}: $RemotePath" }
  $localBytes = (Get-Item -LiteralPath $LocalPath).Length
  $localSha = Get-FileSha256 $LocalPath
  if ($TimeoutSec -le 0) { $TimeoutSec = 120 + [int][math]::Ceiling($localBytes / 1MB) }
  $part = "$RemotePath.part-" + [guid]::NewGuid().ToString('N').Substring(0, 12)
  Write-Step ("SSH upload ({0}) -> {1} [{2} bytes, sha256 {3}..., method {4}, timeout {5}s]" -f $Label, $RemotePath, $localBytes, $localSha.Substring(0, 12), $Method, $TimeoutSec)

  $errFile = [IO.Path]::GetTempFileName()
  $outFile = [IO.Path]::GetTempFileName()
  $sw = [Diagnostics.Stopwatch]::StartNew()
  try {
    if ($Method -eq 'scp') {
      $argLine = (@($SshOpts) + @('-O', $LocalPath, "${SshTarget}:$part") | ForEach-Object { Format-NativeArg $_ }) -join ' '
      $p = Start-Process -FilePath $ScpExe -ArgumentList $argLine `
        -RedirectStandardOutput $outFile -RedirectStandardError $errFile -NoNewWindow -PassThru
    } else {
      $argLine = (@($SshOpts) + @($SshTarget, "cat > '$part'") | ForEach-Object { Format-NativeArg $_ }) -join ' '
      $p = Start-Process -FilePath $SshExe -ArgumentList $argLine -RedirectStandardInput $LocalPath `
        -RedirectStandardOutput $outFile -RedirectStandardError $errFile -NoNewWindow -PassThru
    }
    $null = $p.Handle
    if (-not $p.WaitForExit($TimeoutSec * 1000)) {
      try { $p.Kill($true); $null = $p.WaitForExit(10000) } catch { }
      throw "SSH upload $Label timed out after ${TimeoutSec}s"
    }
    $p.WaitForExit()
    $transferSec = $sw.Elapsed.TotalSeconds
    if ($p.ExitCode -ne 0) {
      $err = ((Get-Content -LiteralPath $errFile -Raw -ErrorAction SilentlyContinue) + '').Trim()
      throw "SSH upload $Label failed (method=$Method, exit=$($p.ExitCode)) $err"
    }
    Write-Step ("SSH upload ({0}) transferred via {1} in {2:N1}s ({3:N2} MiB/s); verifying" -f $Label, $Method, $transferSec, ($localBytes / 1MB / [math]::Max($transferSec, 0.001)))

    $verifySw = [Diagnostics.Stopwatch]::StartNew()
    $remote = ((& $SshExe @SshOpts $SshTarget "stat -c %s '$part' && sha256sum '$part'" 2>$null) | Out-String).Trim() -split '\s+'
    $verifyExit = $LASTEXITCODE
    $verifySec = $verifySw.Elapsed.TotalSeconds
    if ($verifyExit -ne 0 -or $remote.Count -lt 2) { throw "Remote verify $Label failed (exit=$verifyExit)" }
    if ($remote[0] -ne [string]$localBytes -or $remote[1].ToLowerInvariant() -ne $localSha) {
      throw ("Remote integrity mismatch for {0}: size {1}/{2}, sha256 {3}/{4}" -f $Label, $remote[0], $localBytes, $remote[1], $localSha)
    }
    & $SshExe @SshOpts $SshTarget "if [ -e '$RemotePath' ]; then chmod `$(stat -c %a '$RemotePath') '$part'; fi && mv -f '$part' '$RemotePath'" 2>$null
    if ($LASTEXITCODE -ne 0) { throw "Remote rename $Label failed (exit=$LASTEXITCODE)" }
    $part = $null
    Write-Step ("SSH upload ({0}) verified: size and sha256 match, renamed in place (verify {1:N1}s, total {2:N1}s)" -f $Label, $verifySec, $sw.Elapsed.TotalSeconds)
    return [pscustomobject]@{ Label = $Label; Method = $Method; Bytes = $localBytes; Sha256 = $localSha; TransferSec = $transferSec; VerifySec = $verifySec; TotalSec = $sw.Elapsed.TotalSeconds; Transferred = $true; Verified = $true }
  } finally {
    if ($part) { & $SshExe @SshOpts $SshTarget "rm -f '$part'" 2>$null | Out-Null }
    Remove-Item -LiteralPath $errFile, $outFile -Force -ErrorAction SilentlyContinue
  }
}
# The deployed release is the governance baseline snapshot, never the (possibly dirty) worktree.
function Get-ReleaseBaseline([string] $RepoRoot) {
  $gov = Get-Content -LiteralPath (Join-Path $RepoRoot 'governance\CURRENT_PRODUCTION_BASELINE.json') -Raw | ConvertFrom-Json
  $snapRoot = Join-Path $RepoRoot ([string]$gov.sourceSnapshot)
  $manifestPath = Join-Path $RepoRoot ([string]$gov.sourceManifest)
  if (-not (Test-Path -LiteralPath $manifestPath)) { throw "Release snapshot manifest missing: $manifestPath" }
  if ((Get-FileSha256 $manifestPath) -ne ([string]$gov.sourceManifestSha256).ToLowerInvariant()) {
    throw "Release snapshot manifest hash mismatch: $manifestPath"
  }
  $entries = @{}
  foreach ($f in (Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json).files) { $entries[[string]$f.relativePath] = [string]$f.sha256 }
  return @{
    runtimeTag = [string]$gov.runtimeTag; snapshotRoot = $snapRoot; manifestEntries = $entries
    apiImageDigest = [string]$gov.apiImageDigest; webImageDigest = [string]$gov.webImageDigest
  }
}
# NAS lineage release: the candidate snapshot recorded by analytics_build_candidate.ps1 -Target nas.
function Get-NasCandidateRelease([string] $RepoRoot, [string] $Tag) {
  if ($Tag -notmatch '^analytics_[0-9]{8}_[0-9]{6}$') { throw "Invalid candidate tag in CandidateLock: $Tag" }
  $snapRoot = Join-Path $RepoRoot "releases\_candidates\$Tag"
  $read = {
    param([string] $Rel)
    $p = Join-Path $snapRoot $Rel
    if (-not (Test-Path -LiteralPath $p)) { throw "NAS candidate record missing: $p" }
    Get-Content -LiteralPath $p -Raw -Encoding UTF8 | ConvertFrom-Json
  }
  $ident = & $read 'manifests\candidate-identity.json'
  $built = & $read 'manifests\build-output-identity.json'
  foreach ($o in @($ident, $built)) {
    $l = $o.PSObject.Properties['lineage']
    if (-not $l -or [string]$l.Value -ne 'nas') { throw 'FAIL_PRODUCTION_BASELINE_REGRESSION: CandidateLock must point to a lineage=nas candidate' }
  }
  if ([string]$built.candidateTag -ne $Tag) { throw "NAS candidate build record tag differs: $($built.candidateTag)" }
  if ([string]$built.baseRuntimeTag -ne [string]$ident.baseRuntimeTag) { throw 'NAS candidate build base differs from candidate identity' }
  $manifestPath = Join-Path $snapRoot 'manifests\source-manifest.json'
  $expectedSha = ((Get-Content -LiteralPath (Join-Path $snapRoot 'manifests\source-manifest.sha256') -Raw) + '').Trim().ToLowerInvariant()
  if (-not (Test-Path -LiteralPath $manifestPath) -or (Get-FileSha256 $manifestPath) -ne $expectedSha) {
    throw "NAS candidate source manifest hash mismatch: $manifestPath"
  }
  $entries = @{}
  foreach ($f in (Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json).files) { $entries[[string]$f.relativePath] = [string]$f.sha256 }
  return @{
    runtimeTag = $Tag; snapshotRoot = $snapRoot; manifestEntries = $entries
    apiImageDigest = [string]$built.apiImageDigest; webImageDigest = [string]$built.webImageDigest
    baseRuntimeTag = [string]$ident.baseRuntimeTag
    sourceCommit = [string]$ident.sourceCommit; policyAssets = (ConvertTo-PolicyAssetMap $ident)
  }
}
function Read-RemoteLockTag([string[]] $SshOpts, [string] $SshTarget, [string] $RemoteLock) {
  $line = (& ssh.exe @SshOpts $SshTarget "grep -m1 '^ANALYTICS_IMAGE_TAG=' '$RemoteLock'" 2>$null | Out-String).Trim()
  if ($LASTEXITCODE -ne 0 -or $line -notmatch '^ANALYTICS_IMAGE_TAG=(analytics_[0-9]{8}_[0-9]{6})$') {
    throw "HOLD_NAS_BASELINE_UNCONFIRMED: could not read the NAS lock tag ($RemoteLock)"
  }
  return $Matches[1]
}
# Read-only: the NAS must still run the candidate base, keep its images for rollback, own its Firebase admin env,
# and hold a fresh DB backup. Nothing on the NAS is changed here.
function Assert-NasCandidateRemoteState($Release, [string[]] $SshOpts, [string] $SshTarget, [string] $NasPath, [string] $DbBackupPath) {
  $live = Read-RemoteLockTag $SshOpts $SshTarget "$NasPath/docker/analytics.nas.master.lock"
  if ($live -ne $Release.baseRuntimeTag) {
    throw ("HOLD_NAS_BASELINE_MISMATCH: NAS lock={0} candidate base={1}" -f $live, $Release.baseRuntimeTag)
  }
  & ssh.exe @SshOpts $SshTarget "/usr/local/bin/docker image inspect analytics-analytics-api:$live analytics-analytics-web:$live >/dev/null" 2>$null
  if ($LASTEXITCODE -ne 0) { throw "HOLD_NAS_ROLLBACK_IMAGE_MISSING: analytics-analytics-{api,web}:$live not on NAS" }
  & ssh.exe @SshOpts $SshTarget "test -s '$NasPath/docker/env.firebase.admin.local'" 2>$null
  if ($LASTEXITCODE -ne 0) { throw 'HOLD_NAS_FIREBASE_ADMIN_ENV_MISSING: NAS env.firebase.admin.local is required (never uploaded from local)' }
  if (-not $DbBackupPath -or $DbBackupPath -notmatch '^/[A-Za-z0-9._/@+-]+$') { throw 'HOLD_NAS_DB_BACKUP_REQUIRED: -NasDbBackupPath (NAS path) is required' }
  & ssh.exe @SshOpts $SshTarget "test -s '$DbBackupPath'" 2>$null
  if ($LASTEXITCODE -ne 0) { throw "HOLD_NAS_DB_BACKUP_REQUIRED: backup file missing or empty: $DbBackupPath" }
  Write-Step ("NAS state verified: lock {0} = candidate base, rollback images present, NAS Firebase admin env kept, DB backup present" -f $live)
  return $live
}
# Before any container was recreated only the NAS lock is restored; afterwards api/web are recreated on the previous tag.
function Invoke-NasRollback([string[]] $SshOpts, [string] $SshTarget, [string] $NasPath, [string] $PrevTag, [string] $ComposeEnvFiles, [bool] $Recreate) {
  Write-Step "ROLLBACK: restore NAS lock $PrevTag (recreate api/web: $Recreate)"
  $compose = "cd $NasPath && docker compose -p analytics_nas -f docker/analytics.nas.master.yml $ComposeEnvFiles"
  $null = Invoke-RemoteStep -Label 'rollback: restore lock' -TimeoutSec 60 -SshOpts $SshOpts -SshTarget $SshTarget `
    -Command "bash -lc 'cd $NasPath && cp docker/analytics.nas.master.lock.prev-$PrevTag docker/analytics.nas.master.lock'"
  if (-not $Recreate) { Write-Step "ROLLBACK done: NAS lock restored to $PrevTag, containers were not touched"; return }
  $null = Invoke-RemoteStep -Label 'rollback: api' -TimeoutSec 300 -SshOpts $SshOpts -SshTarget $SshTarget `
    -Command "bash -lc '$compose up -d --no-deps --force-recreate analytics-api --pull never'"
  $null = Invoke-RemoteStep -Label 'rollback: web' -TimeoutSec 300 -SshOpts $SshOpts -SshTarget $SshTarget `
    -Command "bash -lc '$compose up -d --no-deps --force-recreate analytics-web --pull never'"
  $v = & ssh.exe @SshOpts $SshTarget "bash -lc 'for i in `$(seq 1 30); do curl -sS --max-time 3 http://127.0.0.1:6189/api/version 2>/dev/null && exit 0; sleep 2; done; exit 1'" | Out-String
  if ($v -notmatch [regex]::Escape($PrevTag)) { throw "ROLLBACK_UNVERIFIED: api/version does not report $PrevTag" }
  Write-Step "ROLLBACK verified: NAS api imageTag $PrevTag"
}
function Get-ReleaseSnapshotFile($Baseline, [string] $RelativePath) {
  $path = Join-Path $Baseline.snapshotRoot $RelativePath
  if (-not (Test-Path -LiteralPath $path)) { throw "Missing release snapshot file: $path" }
  $expected = $Baseline.manifestEntries[$RelativePath.Replace('\', '/')]
  if (-not $expected -or (Get-FileSha256 $path) -ne $expected) { throw "Release snapshot file differs from manifest: $RelativePath" }
  return $path
}
function Get-EmbeddedHostAgentRelease([string] $InstallerPath) {
  $text = Get-Content -LiteralPath $InstallerPath -Raw
  $m = [regex]::Match($text, '\$agentScript = \[Text\.Encoding\]::UTF8\.GetString\(\[Convert\]::FromBase64String\(@''\r?\n([\s\S]*?)\r?\n''@\)\)')
  if (-not $m.Success) { throw "Embedded Host Agent block not found in NAS installer: $InstallerPath" }
  $decoded = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(($m.Groups[1].Value -replace '\s', '')))
  $v = [regex]::Match($decoded, '(?m)^\$AgentVersion = "([^"]+)"')
  $n = [regex]::Match($decoded, '(?m)^\$AgentManageNo = "([^"]+)"')
  if (-not $v.Success -or -not $n.Success) { throw "Embedded Host Agent version/manageNo not found in NAS installer" }
  return @{ version = $v.Groups[1].Value; manageNo = $n.Groups[1].Value }
}
# UI required release, installer bundled release and the agent embedded in the installer must all agree.
function Get-ExpectedHostAgentRelease([string] $UiPath, [string] $InstallerPath) {
  $uiVersion = Get-TextMatch $UiPath 'REQUIRED_HOST_AGENT_VERSION\s*=\s*[''"]([^''"]+)[''"]' 'UI required host agent version'
  $uiManageNo = Get-TextMatch $UiPath 'REQUIRED_HOST_AGENT_MANAGE_NO\s*=\s*[''"]([^''"]+)[''"]' 'UI required host agent manage no'
  $bundledVersion = Get-TextMatch $InstallerPath '^\$bundledAgentVersion\s*=\s*"([^"]+)"' 'NAS installer bundledAgentVersion'
  $bundledManageNo = Get-TextMatch $InstallerPath '^\$bundledAgentManageNo\s*=\s*"([^"]+)"' 'NAS installer bundledAgentManageNo'
  $embedded = Get-EmbeddedHostAgentRelease $InstallerPath
  foreach ($p in @(
    @('UI version', $uiVersion, $embedded.version),
    @('UI manageNo', $uiManageNo, $embedded.manageNo),
    @('NAS installer version', $bundledVersion, $embedded.version),
    @('NAS installer manageNo', $bundledManageNo, $embedded.manageNo)
  )) {
    if ([string]$p[1] -ne [string]$p[2]) {
      throw ("Host Agent release mismatch: {0} actual={1} expected={2}" -f $p[0], $p[1], $p[2])
    }
  }
  return @{ version = $embedded.version; manageNo = $embedded.manageNo }
}

$repoRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..')).Path
Push-Location $repoRoot | Out-Null

try {
  $masterLock = Join-Path $repoRoot 'docker\analytics.master.lock'
  $nasLock = Join-Path $repoRoot 'docker\analytics.nas.master.lock'
  $nasComposeLocal = Join-Path $repoRoot 'docker\analytics.nas.master.yml'
  if (-not (Test-Path -LiteralPath $masterLock)) { throw "Missing: $masterLock" }
  if (-not (Test-Path -LiteralPath $nasComposeLocal)) { throw "Missing: $nasComposeLocal" }

  $sourceLock = $masterLock
  if ($CandidateLock) {
    $sourceLock = if ([IO.Path]::IsPathRooted($CandidateLock)) { $CandidateLock } else { Join-Path $repoRoot $CandidateLock }
    if ((Split-Path -Leaf $sourceLock) -ne 'analytics.nas.candidate.lock') { throw "CandidateLock must be docker/analytics.nas.candidate.lock: $CandidateLock" }
    if (-not (Test-Path -LiteralPath $sourceLock)) { throw "Missing: $sourceLock" }
  }
  $tagLine = Get-Content -LiteralPath $sourceLock | Where-Object { $_ -match '^\s*ANALYTICS_IMAGE_TAG\s*=' } | Select-Object -First 1
  if (-not $tagLine) { throw "ANALYTICS_IMAGE_TAG not found in $sourceLock" }
  $tag = ($tagLine -split '=', 2)[1].Trim()
  $safeTag = $tag -replace '[\\/:*?"<>|]', '_'

  if ($CandidateLock) {
    $baseline = Get-NasCandidateRelease $repoRoot $tag
    Write-Step ("NAS candidate: tag {0}, base {1} (local master lock and CURRENT pointer untouched)" -f $tag, $baseline.baseRuntimeTag)
  } else {
    $baseline = Get-ReleaseBaseline $repoRoot
    if ($baseline.runtimeTag -ne $tag) { throw ("master lock tag differs from release baseline: lock={0} baseline={1}" -f $tag, $baseline.runtimeTag) }
  }
  foreach ($img in @(@("analytics-analytics-api:$tag", $baseline.apiImageDigest), @("analytics-analytics-web:$tag", $baseline.webImageDigest))) {
    $id = ((& docker image inspect --format '{{.Id}}' $img[0]) | Out-String).Trim()
    Assert-Ok "docker image inspect $($img[0])"
    if ($id -ne $img[1]) { throw ("Image differs from release baseline: {0} actual={1} expected={2}" -f $img[0], $id, $img[1]) }
  }
  Write-Step ("Release baseline verified: tag {0}, snapshot {1}" -f $tag, $baseline.snapshotRoot)
  $expectedAgent = Get-ExpectedHostAgentRelease `
    (Get-ReleaseSnapshotFile $baseline 'source\web\src\modules\hostAgentRelease.ts') `
    (Get-ReleaseSnapshotFile $baseline 'source\web\public\nas\Install-Analytics-HostAgent.ps1')
  Write-Step ("Host Agent release verified: version {0}, manageNo {1}" -f $expectedAgent.version, $expectedAgent.manageNo)
  if ($CandidateLock) {
    $canon = Assert-CommitInCanonical $repoRoot $baseline.sourceCommit
    $src = Assert-CandidateSourceMatchesCommit $repoRoot $baseline.snapshotRoot $baseline.sourceCommit $baseline.policyAssets
    Write-Step ("Canonical source verified: {0} files = {1} on {2}" -f $src.Files, $canon.Commit.Substring(0, 12), $canon.Branch)
    Assert-FileMatchesCommit $repoRoot $baseline.sourceCommit 'docker/analytics.nas.master.yml' $nasComposeLocal 'HOLD_NAS_COMPOSE_NOT_CANONICAL'
    Write-Step 'NAS compose verified: docker/analytics.nas.master.yml = candidate source commit'
    $guideSha = Assert-NasPolicyAssets $repoRoot $baseline.snapshotRoot $baseline.policyAssets "analytics-analytics-api:$tag"
    Write-Step ("NAS policy asset verified: official_usage_guide_v2 {0} (snapshot, declaration, api image)" -f $guideSha.Substring(0, 12))
    $verified = Assert-NasCandidateLocallyVerified $repoRoot $baseline.snapshotRoot
    Write-Step ("Local verification: CODE MATCH {0} ({1} files) = local production {2} (promoted {3}, running)" -f `
        $verified.Candidate.Fingerprint.Substring(0, 16), $verified.Candidate.FileCount, $verified.Local.RuntimeTag, $verified.Local.FrozenAt)
  }
  $keyPath = Join-Path $env:USERPROFILE '.ssh\erp2_nas'
  # Windows/Cursor 환경에서 known_hosts 파일 쓰기/경고 출력이 섞이면 태그 파싱/명령 실패가 재발할 수 있어,
  # 아예 known_hosts 기록을 비활성화하고 로그 레벨을 낮춘다.
  $sshOpts = @(
    '-o', 'BatchMode=yes',
    '-o', 'StrictHostKeyChecking=no',
    '-o', 'UserKnownHostsFile=NUL',
    '-o', 'GlobalKnownHostsFile=NUL',
    '-o', 'LogLevel=ERROR',
    '-o', 'ConnectTimeout=15',
    '-o', 'ServerAliveInterval=15',
    '-o', 'ServerAliveCountMax=4'
  )
  if (Test-Path -LiteralPath $keyPath) { $sshOpts = @('-i', $keyPath) + $sshOpts }
  $sshTarget = "${NasUser}@${NasHost}"

  if ($VerifyOnly) {
    if ($CandidateLock) { $null = Assert-NasCandidateRemoteState $baseline $sshOpts $sshTarget $NasPath $NasDbBackupPath }
    Write-Info 'VerifyOnly: no lock update, no NAS write'
    return
  }

  # 1) NAS lock을 master와 동일 태그로 갱신 (Candidate 배포는 로컬 lock을 바꾸지 않고 Candidate lock을 그대로 올린다)
  if ($CandidateLock) {
    $nasLock = $sourceLock
    Write-Step 'NAS lock source: candidate lock (local analytics.nas.master.lock untouched)'
  } else {
    $masterContent = Get-Content -LiteralPath $masterLock -Raw
    Set-Content -LiteralPath $nasLock -Value $masterContent -Encoding UTF8 -NoNewline
    Write-Step 'NAS lock synced from master (same tag)'
  }

  # 사람이 NAS로 복사할 때 "어떤 파일인지" 명확히 알 수 있도록,
  # 고정 파일명(SoT) 외에 태그 포함 사본을 매번 남긴다. (덮어쓰기 혼선 방지)
  $nasComposeArchiveLocal = Join-Path $repoRoot ("docker\\analytics.nas.master.{0}.yml" -f $safeTag)
  try {
    if (-not (Test-Path -LiteralPath $nasComposeArchiveLocal)) {
      Copy-Item -LiteralPath $nasComposeLocal -Destination $nasComposeArchiveLocal -Force
    }
    Write-Step ("Archive compose: " + $nasComposeArchiveLocal)
  } catch {
    Write-Info ("Archive compose skipped: " + $_.Exception.Message)
  }

  $webImage = "analytics-analytics-web:$tag"
  $apiImage = "analytics-analytics-api:$tag"

  # 2) 이미지 생성 (docker save)
  $tarName = "analytics_images_$safeTag.tar"
  $tarLocal = Join-Path $repoRoot $tarName
  $shouldSave = $true
  if (-not $ForceSave) {
    try {
      if (Test-Path -LiteralPath $tarLocal) {
        $len = (Get-Item -LiteralPath $tarLocal).Length
        # 50MB 이상이면 "정상 tar 존재"로 간주(반복 실행 최적화)
        if ($len -ge 50MB) { $shouldSave = $false }
      }
    } catch { $shouldSave = $true }
  }
  if ($shouldSave) {
    Write-Step "Save images to $tarName (web + api)"
    & docker save -o $tarLocal $webImage $apiImage
    Assert-Ok 'docker save'
  } else {
    Write-Step "Reuse existing tar (skip docker save): $tarName"
  }
  if (-not (Test-Path -LiteralPath $tarLocal) -or (Get-Item -LiteralPath $tarLocal).Length -lt 50MB) {
    throw "docker save output missing or too small: $tarLocal"
  }

  # 3) SSH로 NAS 복사 (NAS 접근: ssh -o BatchMode=yes admin2@192.168.0.50)
  Write-Step "SSH: ensure remote dirs (ssh -o BatchMode=yes $sshTarget)"
  Assert-RemotePathExists -Path $NasPath -Label 'NasPath'
  $mkdirCmd = "set -euo pipefail; mkdir -p '$NasPath' '$NasPath/docker_images' '$NasPath/docker'; ls -ld '$NasPath' '$NasPath/docker_images' '$NasPath/docker'"
  & ssh.exe @sshOpts $sshTarget ("bash -lc " + [char]34 + $mkdirCmd + [char]34)
  Assert-Ok 'SSH mkdir'

  $deployLock = "$NasPath/docker/.deploy-analytics-nas.lock"
  & ssh.exe @sshOpts $sshTarget "mkdir '$deployLock' && echo 'tag=$tag started=$(Get-Date -Format s) host=$env:COMPUTERNAME' > '$deployLock/owner'" 2>$null
  if ($LASTEXITCODE -ne 0) {
    $owner = (& ssh.exe @sshOpts $sshTarget "cat '$deployLock/owner' 2>/dev/null" 2>$null | Out-String).Trim()
    throw "HOLD: another NAS deploy holds $deployLock ($owner). Check NAS state before removing it."
  }
  $script:DeployLockHeld = $true
  Write-Step "NAS deploy lock acquired: $deployLock"
  $prevNasTag = ''
  if ($CandidateLock) { $prevNasTag = Assert-NasCandidateRemoteState $baseline $sshOpts $sshTarget $NasPath $NasDbBackupPath }

  # scp 업로드가 NAS 설정/권한에 의해 차단되는 경우가 있어(실제로 "Permission denied" 발생),
  # ssh + stdin 스트림으로 파일을 업로드한다.
  #
  # IMPORTANT(고정):
  # - /tmp 경유 업로드는 NAS tmpfs 용량(작음) 때문에 1GB tar 업로드가 실패할 수 있다.
  # - 따라서 tar는 NAS 프로젝트 경로의 docker_images로 "직접" 업로드한다.
  $remoteTar = "$NasPath/docker_images/$tarName"
  $remoteLock = "$NasPath/docker/analytics.nas.master.lock"
  $remoteCompose = "$NasPath/docker/analytics.nas.master.yml"
  $localAdminEnv = Join-Path $repoRoot 'docker\env.firebase.admin.local'
  $remoteAdminEnv = "$NasPath/docker/env.firebase.admin.local"

  $null = Send-FileViaSshBinary -LocalPath $tarLocal -RemotePath $remoteTar -Label 'tar' -SshOpts $sshOpts -SshTarget $sshTarget -Method $TransferMethod
  if ($CandidateLock) {
    & ssh.exe @sshOpts $sshTarget "cp '$remoteLock' '$remoteLock.prev-$prevNasTag'" 2>$null
    Assert-Ok 'SSH keep previous NAS lock'
    $script:NasRollbackTag = $prevNasTag
  }
  $null = Send-FileViaSshBinary -LocalPath $nasLock -RemotePath $remoteLock -Label 'lock' -SshOpts $sshOpts -SshTarget $sshTarget -Method $TransferMethod
  $null = Send-FileViaSshBinary -LocalPath $nasComposeLocal -RemotePath $remoteCompose -Label 'compose' -SshOpts $sshOpts -SshTarget $sshTarget -Method $TransferMethod
  $composeEnvFiles = "--env-file docker/analytics.nas.master.lock"
  if ($CandidateLock) {
    Write-Step 'Firebase admin env: NAS file kept as-is (candidate deploy never uploads the local file)'
    $composeEnvFiles = "$composeEnvFiles --env-file docker/env.firebase.admin.local"
  } elseif (Test-Path -LiteralPath $localAdminEnv) {
    # Same content modulo BOM/CRLF/trailing blanks: keep the NAS (LF) file byte-for-byte instead of overwriting it.
    $adminRaw = [IO.File]::ReadAllText($localAdminEnv)
    $adminNorm = (($adminRaw.TrimStart([char]0xFEFF) -replace "`r", '') -replace '(?m)[ ]+$', '').TrimEnd("`n") + "`n"
    $localAdminSha = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($adminNorm))).Replace('-', '').ToLowerInvariant()
    $normCmd = "f='$remoteAdminEnv'`nif [ -f `"`$f`" ]; then sed '1s/^\xEF\xBB\xBF//' `"`$f`" | tr -d '\015' | sed -e 's/[ ]*`$//' | sed -e :a -e '/^\n*`$/{`$d;N;ba' -e '}' | sha256sum | cut -d' ' -f1; else echo none; fi`n#"
    $remoteAdminSha = (($normCmd | & ssh.exe @sshOpts $sshTarget 'bash -s') | Out-String).Trim()
    if ($remoteAdminSha -eq $localAdminSha) {
      Write-Step 'Firebase admin env on NAS already has the same content: keep remote file'
    } else {
      $null = Send-FileViaSshBinary -LocalPath $localAdminEnv -RemotePath $remoteAdminEnv -Label 'firebase admin env' -SshOpts $sshOpts -SshTarget $sshTarget -Method $TransferMethod
    }
    $composeEnvFiles = "$composeEnvFiles --env-file docker/env.firebase.admin.local"
  } else {
    Write-Info "Firebase Admin env file not found locally; user management Admin SDK will be disabled after NAS recreate."
  }

  $lsCmd = "set -euo pipefail; ls -l '$remoteTar' '$remoteLock' '$remoteCompose'"
  & ssh.exe @sshOpts $sshTarget ("bash -lc " + [char]34 + $lsCmd + [char]34)
  Assert-Ok 'SSH verify uploaded files'

  # 4) SSH: load + 재기동

  $null = Invoke-RemoteStep -Label 'docker load' -TimeoutSec 900 -SshOpts $sshOpts -SshTarget $sshTarget `
    -Command "bash -lc 'docker load -i $remoteTar'"
  $null = Invoke-RemoteStep -Label 'ensure external DB volume' -TimeoutSec 60 -SshOpts $sshOpts -SshTarget $sshTarget `
    -Command "bash -lc 'docker volume inspect analytics_analytics-db-data >/dev/null 2>&1 || docker volume create analytics_analytics-db-data >/dev/null'"
  $script:NasContainersTouched = $true
  $null = Invoke-RemoteStep -Label 'compose up db (if needed)' -TimeoutSec 300 -SshOpts $sshOpts -SshTarget $sshTarget `
    -Command "bash -lc 'cd $NasPath && docker compose -p analytics_nas -f docker/analytics.nas.master.yml $composeEnvFiles up -d analytics-db --pull never --remove-orphans'"
  $null = Invoke-RemoteStep -Label 'stop web before api recreate' -TimeoutSec 120 -SshOpts $sshOpts -SshTarget $sshTarget `
    -Command "bash -lc 'cd $NasPath && docker compose -p analytics_nas -f docker/analytics.nas.master.yml $composeEnvFiles stop analytics-web >/dev/null 2>&1 || true'"
  $null = Invoke-RemoteStep -Label 'compose up api (force-recreate)' -TimeoutSec 300 -SshOpts $sshOpts -SshTarget $sshTarget `
    -Command "bash -lc 'cd $NasPath && docker compose -p analytics_nas -f docker/analytics.nas.master.yml $composeEnvFiles up -d --no-deps --force-recreate analytics-api --pull never --remove-orphans'"

  Write-Step 'NAS: wait api version before starting web'
  $apiWarmup = & ssh.exe @sshOpts $sshTarget "bash -lc 'for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do curl -sS --max-time 3 http://127.0.0.1:6189/api/version 2>/dev/null && exit 0; sleep 2; done; echo __API_UNREACHABLE__; exit 0'" | Out-String
  if ($apiWarmup -match '__API_UNREACHABLE__') {
    throw 'API version check failed before web start'
  }
  if ($apiWarmup -match 'imageTag[\"'']?\s*:\s*[\"'']?([^\"''\s,}]+)') {
    $apiWarmupTag = $Matches[1]
    Write-Info "  API ready before web start: $apiWarmupTag"
    if ($apiWarmupTag -ne $tag) { throw "NAS api imageTag mismatch before web start: expected=$tag actual=$apiWarmupTag" }
  } else { throw "Could not parse api/version before web start" }

  $null = Invoke-RemoteStep -Label 'compose up web (force-recreate)' -TimeoutSec 300 -SshOpts $sshOpts -SshTarget $sshTarget `
    -Command "bash -lc 'cd $NasPath && docker compose -p analytics_nas -f docker/analytics.nas.master.yml $composeEnvFiles up -d --no-deps --force-recreate analytics-web --pull never --remove-orphans'"

  # 5) 검증
  Start-Sleep -Seconds 5
  Write-Step 'Verify: web version.json'
  $webJson = & ssh.exe @sshOpts $sshTarget "bash -lc 'curl -sS --max-time 10 http://127.0.0.1:6188/version.json'" 2>$null | Out-String
  if ($webJson -match 'imageTag[\"'']?\s*:\s*[\"'']?([^\"''\s]+)') {
    $webTag = $Matches[1]
    Write-Info "  Web imageTag: $webTag"
    if ($webTag -ne $tag) { throw "NAS web imageTag mismatch: expected=$tag actual=$webTag" }
  } else { throw "Could not parse version.json" }

  Write-Step 'Verify: NAS-served Host Agent installer release'
  $installerText = & ssh.exe @sshOpts $sshTarget "bash -lc 'curl -sS --max-time 10 http://127.0.0.1:6188/nas/Install-Analytics-HostAgent.ps1'" 2>$null | Out-String
  if ($installerText -notmatch [regex]::Escape([string]$expectedAgent.version)) {
    throw ("NAS installer missing expected Host Agent version: " + [string]$expectedAgent.version)
  }
  if ($installerText -notmatch [regex]::Escape([string]$expectedAgent.manageNo)) {
    throw ("NAS installer missing expected Host Agent manageNo: " + [string]$expectedAgent.manageNo)
  }
  Write-Info ("  NAS installer Host Agent release OK: version {0}, manageNo {1}" -f $expectedAgent.version, $expectedAgent.manageNo)

  Write-Step 'Verify: api version'
  $apiVer = & ssh.exe @sshOpts $sshTarget "bash -lc 'curl -sS --max-time 10 http://127.0.0.1:6189/api/version'" 2>$null | Out-String
  if ($apiVer -match 'imageTag[\"'']?\s*:\s*[\"'']?([^\"''\s]+)') {
    $apiTag = $Matches[1]
    Write-Info "  API imageTag: $apiTag"
    if ($apiTag -ne $tag) { throw "NAS api imageTag mismatch: expected=$tag actual=$apiTag" }
  } else { throw "Could not parse api/version" }

  Write-Info "Done. NAS Web: http://${NasHost}:6188  API: http://${NasHost}:6189  tag=$tag"
  if ($CandidateLock) {
    $script:NasRollbackTag = ''
    [ordered]@{ candidateTag = $tag; previousNasTag = $prevNasTag; deployedAt = (Get-Date).ToString('s'); nasDbBackup = $NasDbBackupPath
      apiImageTag = $apiTag; webImageTag = $webTag; firebaseAdminEnv = 'NAS_FILE_KEPT' } | ConvertTo-Json |
      Set-Content -Encoding UTF8 -LiteralPath (Join-Path $baseline.snapshotRoot 'manifests\nas-deploy-record.json')
    Write-Step "NAS deploy record: releases/_candidates/$tag/manifests/nas-deploy-record.json"
  }
}
catch {
  $rollbackTag = Get-Variable -Name NasRollbackTag -Scope Script -ValueOnly -ErrorAction SilentlyContinue
  if ($rollbackTag -and -not $script:RemoteStateUnknown) {
    $recreated = [bool](Get-Variable -Name NasContainersTouched -Scope Script -ValueOnly -ErrorAction SilentlyContinue)
    try { Invoke-NasRollback $sshOpts $sshTarget $NasPath $rollbackTag $composeEnvFiles $recreated }
    catch { $script:RemoteStateUnknown = $true; Write-Info ("ROLLBACK failed, NAS deploy lock kept: " + $_.Exception.Message) }
  }
  throw
}
finally {
  $heldLock = Get-Variable -Name deployLock -ValueOnly -ErrorAction SilentlyContinue
  if ((Get-Variable -Name DeployLockHeld -Scope Script -ValueOnly -ErrorAction SilentlyContinue) -and $heldLock) {
    if ($script:RemoteStateUnknown) {
      Write-Info "NAS deploy lock kept (remote state unknown): $heldLock"
    } else {
      & ssh.exe @sshOpts $sshTarget "rm -rf '$heldLock'" 2>$null
      Write-Step "NAS deploy lock released: $heldLock"
    }
  }
  Pop-Location | Out-Null
}
