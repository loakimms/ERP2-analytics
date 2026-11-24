param(
  [Parameter(Mandatory = $true)]
  [ValidateSet('Prepare', 'Deploy')]
  [string] $Mode,

  [string] $CandidateTag = '',
  [string] $CandidateSnapshot = '',
  [string] $ApprovedChangeManifest = '',
  [string[]] $ApprovedFiles = @(),
  [string] $Reason = 'approved analytics release changes',

  [string] $ReleaseTag = '',
  [string] $ExpectedApiDigest = '',
  [string] $ExpectedWebDigest = '',
  [string] $OwnerApprovalCode = '',
  [string] $NasDbBackupPath = '',
  [switch] $RunNasVerifyOnly,
  [switch] $RequireNasVerifyOnly,
  [switch] $SkipBuild,
  [switch] $ConfirmDeploy,
  [switch] $DeployVerifyOnly
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Write-Info([string] $Message) { Write-Host ("[INFO] " + $Message) -ForegroundColor Cyan }
function Write-Hold([string] $Message) { throw $Message }
function Assert-LastExitOk([string] $What) {
  if ($LASTEXITCODE -ne 0) { throw ($What + " failed (exit=" + $LASTEXITCODE + ")") }
}
function Get-RepoRoot {
  $sd = Split-Path -Parent $PSCommandPath
  return (Resolve-Path (Join-Path $sd '..')).Path
}
function Get-FileSha256Hex([string] $Path) {
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Read-LockTag([string] $Path) {
  if (-not (Test-Path -LiteralPath $Path)) { return '' }
  foreach ($line in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
    $t = ('' + $line).Trim()
    if ($t -match '^ANALYTICS_IMAGE_TAG=(.+)$') { return $Matches[1].Trim() }
  }
  return ''
}
function Assert-ImageDigestMatches([string] $Label, [string] $Expected, [string] $Actual) {
  $e = ('' + $Expected).Trim().ToLowerInvariant()
  $a = ('' + $Actual).Trim().ToLowerInvariant()
  if ($e -notmatch '^sha256:[0-9a-f]{64}$') {
    Write-Hold ("HOLD_RELEASE_DIGEST_REQUIRED: " + $Label + " expected digest is required")
  }
  if ($a -ne $e) {
    Write-Hold ("HOLD_RELEASE_DIGEST_MISMATCH: " + $Label + " expected=" + $e + " actual=" + $a)
  }
}
function ConvertTo-ApprovedSourcePath([string] $Path) {
  $p = ('' + $Path).Trim().Replace('\', '/')
  if (-not $p) { return '' }
  if ($p.StartsWith('source/')) { return $p }
  if ($p.StartsWith('api/') -or $p.StartsWith('web/')) { return 'source/' + $p }
  return $p
}
function Write-JsonFile([string] $Path, $Object) {
  $Object | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $Path -Encoding UTF8
}
function New-SourceManifest([string] $SnapshotRoot, [string] $Tag, [string] $Commit) {
  $srcRoot = Join-Path $SnapshotRoot 'source'
  $files = @()
  Get-ChildItem -LiteralPath $srcRoot -Recurse -File | Sort-Object FullName | ForEach-Object {
    $rel = 'source/' + $_.FullName.Substring($srcRoot.Length + 1).Replace('\', '/')
    $files += [ordered]@{ relativePath = $rel; sha256 = (Get-FileSha256Hex $_.FullName); bytes = $_.Length }
  }
  return [ordered]@{ candidateTag = $Tag; sourceCommit = $Commit; files = $files }
}
function New-LocalCandidateSnapshot {
  param(
    [Parameter(Mandatory = $true)][string] $RepoRoot,
    [Parameter(Mandatory = $true)] $Baseline,
    [Parameter(Mandatory = $true)][string] $Tag,
    [string[]] $ApprovedFileList,
    [Parameter(Mandatory = $true)][string] $ChangeReason
  )
  if ($Tag -notmatch '^analytics_[0-9]{8}_[0-9]{6}$') {
    Write-Hold ("HOLD_RELEASE_TAG_INVALID: " + $Tag)
  }
  $head = ((git -C $RepoRoot rev-parse HEAD) | Out-String).Trim()
  $canonical = ((git -C $RepoRoot rev-parse canonical/main) | Out-String).Trim()
  if ($head -ne $canonical) {
    Write-Hold ("HOLD_CANONICAL_HEAD_NOT_CONFIRMED: HEAD must equal canonical/main before Prepare (head=$($head.Substring(0, 12)) canonical=$($canonical.Substring(0, 12)))")
  }
  $approvedSet = @{}
  foreach ($p0 in $ApprovedFileList) {
    $p = ConvertTo-ApprovedSourcePath $p0
    if ($p) { $approvedSet[$p] = $true }
  }
  if ($approvedSet.Count -eq 0) {
    Write-Hold 'HOLD_APPROVED_FILES_REQUIRED: pass -ApprovedFiles or an existing -CandidateSnapshot'
  }
  foreach ($p in $approvedSet.Keys) {
    if (-not ($p.StartsWith('source/api/') -or $p.StartsWith('source/web/'))) {
      Write-Hold ("HOLD_APPROVED_FILE_OUT_OF_SCOPE: " + $p)
    }
  }

  $snap = Join-Path $RepoRoot ('releases\_candidates\' + $Tag)
  if (Test-Path -LiteralPath $snap) { Write-Hold ("HOLD_CANDIDATE_EXISTS: " + $snap) }
  New-Item -ItemType Directory -Force -Path (Join-Path $snap 'source'), (Join-Path $snap 'manifests') | Out-Null
  foreach ($top in @('api', 'web')) {
    $tar = Join-Path ([IO.Path]::GetTempPath()) ('analytics-archive-' + [guid]::NewGuid().ToString('N') + '.tar')
    try {
      & git -C $RepoRoot -c core.autocrlf=false archive --format=tar -o $tar HEAD $top
      Assert-LastExitOk ("git archive " + $top)
      & tar -xf $tar -C (Join-Path $snap 'source')
      Assert-LastExitOk ("extract archive " + $top)
    } finally {
      Remove-Item -LiteralPath $tar -Force -ErrorAction SilentlyContinue
    }
  }

  $baseManifestPath = Join-Path $RepoRoot ([string]$Baseline.SourceManifest)
  $baseManifest = Get-Content -LiteralPath $baseManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
  $baseByPath = @{}
  foreach ($f in @($baseManifest.files)) { $baseByPath[[string]$f.relativePath] = $f }

  $manifest = New-SourceManifest -SnapshotRoot $snap -Tag $Tag -Commit $head
  $manifestPath = Join-Path $snap 'manifests\source-manifest.json'
  Write-JsonFile -Path $manifestPath -Object $manifest
  $manifestSha = Get-FileSha256Hex $manifestPath
  [IO.File]::WriteAllText((Join-Path $snap 'manifests\source-manifest.sha256'), $manifestSha, (New-Object System.Text.UTF8Encoding($false)))

  $seen = @{}
  $approvedEntries = @()
  $counts = @{ BASELINE_UNCHANGED = 0; APPROVED_NEW = 0; APPROVED_MODIFIED = 0; APPROVED_DELETED = 0; UNEXPECTED = 0 }
  foreach ($f in @($manifest.files)) {
    $rel = [string]$f.relativePath
    $seen[$rel] = $true
    $base = $baseByPath[$rel]
    if ($base -and ([string]$base.sha256).ToLowerInvariant() -eq ([string]$f.sha256).ToLowerInvariant()) {
      $counts.BASELINE_UNCHANGED += 1
      continue
    }
    $classification = if ($base) { 'APPROVED_MODIFIED' } else { 'APPROVED_NEW' }
    if (-not $approvedSet.ContainsKey($rel)) {
      $classification = 'UNEXPECTED'
      $counts.UNEXPECTED += 1
    } else {
      $counts[$classification] += 1
    }
    $entry = [ordered]@{ relativePath = $rel; classification = $classification; sha256 = ([string]$f.sha256); reason = $ChangeReason }
    if ($base) { $entry.baseSha256 = ([string]$base.sha256).ToLowerInvariant() }
    $approvedEntries += $entry
  }
  foreach ($rel in $baseByPath.Keys) {
    if ($seen.ContainsKey($rel)) { continue }
    if (-not ($rel.StartsWith('source/api/') -or $rel.StartsWith('source/web/'))) { continue }
    $classification = if ($approvedSet.ContainsKey($rel)) { 'APPROVED_DELETED' } else { 'UNEXPECTED' }
    if ($classification -eq 'UNEXPECTED') { $counts.UNEXPECTED += 1 } else { $counts.APPROVED_DELETED += 1 }
    $approvedEntries += [ordered]@{ relativePath = $rel; classification = $classification; reason = $ChangeReason; baseSha256 = ([string]$baseByPath[$rel].sha256).ToLowerInvariant() }
  }
  $approved = [ordered]@{
    baseRuntimeTag = [string]$Baseline.RuntimeTag
    baseSourceManifestSha256 = ([string]$Baseline.SourceManifestSha256).ToLowerInvariant()
    sourceCommit = $head
    createdAt = (Get-Date).ToString('s')
    summary = [ordered]@{
      BASELINE_UNCHANGED = $counts.BASELINE_UNCHANGED
      APPROVED_NEW = $counts.APPROVED_NEW
      APPROVED_MODIFIED = $counts.APPROVED_MODIFIED
      APPROVED_DELETED = $counts.APPROVED_DELETED
      UNEXPECTED = $counts.UNEXPECTED
    }
    files = $approvedEntries
  }
  $approvedPath = Join-Path $snap 'manifests\approved-change-manifest.json'
  Write-JsonFile -Path $approvedPath -Object $approved
  $approvedSha = Get-FileSha256Hex $approvedPath
  $identity = [ordered]@{
    lineage = 'local'
    sourceCommit = $head
    baseRuntimeTag = [string]$Baseline.RuntimeTag
    baseSourceManifestSha256 = ([string]$Baseline.SourceManifestSha256).ToLowerInvariant()
    candidateTag = $Tag
    createdAt = (Get-Date).ToString('s')
    reason = $ChangeReason
    approvedChangeManifest = 'manifests/approved-change-manifest.json'
    approvedChangeManifestSha256 = $approvedSha
    candidateSourceManifest = 'manifests/source-manifest.json'
  }
  Write-JsonFile -Path (Join-Path $snap 'manifests\candidate-identity.json') -Object $identity
  return [pscustomobject]@{ CandidateSnapshot = $snap; ApprovedChangeManifest = $approvedPath; CandidateTag = $Tag; Unexpected = $counts.UNEXPECTED; SourceManifestSha256 = $manifestSha }
}

$repoRoot = Get-RepoRoot
Set-Location -Path $repoRoot | Out-Null
. (Join-Path $repoRoot 'scripts\analytics_forward_only_guard.ps1')
Assert-NoProductionBypassSwitch -ArgTokens @($MyInvocation.UnboundArguments)
$baseline = Assert-CurrentProductionBaselineIntegrity -RepoRoot $repoRoot

if ($Mode -eq 'Prepare') {
  $nasVerifyOnlyRequested = [bool]($RunNasVerifyOnly -or $RequireNasVerifyOnly)
  if (-not $CandidateTag) { $CandidateTag = 'analytics_' + (Get-Date -Format 'yyyyMMdd_HHmmss') }
  if (-not $CandidateSnapshot) {
    $created = New-LocalCandidateSnapshot -RepoRoot $repoRoot -Baseline $baseline -Tag $CandidateTag -ApprovedFileList $ApprovedFiles -ChangeReason $Reason
    $CandidateSnapshot = $created.CandidateSnapshot
    $ApprovedChangeManifest = $created.ApprovedChangeManifest
    Write-Info ("Candidate assembled tag=" + $created.CandidateTag + " unexpected=" + $created.Unexpected)
  }
  if (-not $ApprovedChangeManifest) { $ApprovedChangeManifest = Join-Path $CandidateSnapshot 'manifests\approved-change-manifest.json' }
  Write-Info 'Candidate Source Gate DryRun'
  & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repoRoot 'scripts\analytics_rebuild_and_verify.ps1') -DryRun -CandidateSnapshot $CandidateSnapshot -ApprovedChangeManifest $ApprovedChangeManifest
  Assert-LastExitOk 'analytics_rebuild_and_verify DryRun'
  Write-Info 'PowerShell syntax check'
  & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repoRoot 'scripts\check-powershell-syntax.ps1') (Join-Path $repoRoot 'scripts\release-analytics.ps1')
  Assert-LastExitOk 'check-powershell-syntax'
  Write-Info 'Host Agent release contract'
  Push-Location (Join-Path $repoRoot 'web')
  try {
    npm run verify-host-agent-release
    Assert-LastExitOk 'npm run verify-host-agent-release'
  } finally {
    Pop-Location
  }
  if (-not $SkipBuild) {
    Write-Info 'Local standard rebuild and verification'
    & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repoRoot 'scripts\analytics_rebuild_and_verify.ps1') -CandidateSnapshot $CandidateSnapshot -ApprovedChangeManifest $ApprovedChangeManifest -CandidateTag $CandidateTag
    Assert-LastExitOk 'analytics_rebuild_and_verify'
  }
  if ($nasVerifyOnlyRequested) {
    if (-not $NasDbBackupPath) { Write-Hold 'HOLD_NAS_DB_BACKUP_PATH_REQUIRED: -RunNasVerifyOnly requires -NasDbBackupPath' }
    Write-Info 'NAS VerifyOnly'
    & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repoRoot 'scripts\deploy-analytics-nas.ps1') -LocalRelease -VerifyOnly -NasDbBackupPath $NasDbBackupPath
    Assert-LastExitOk 'deploy-analytics-nas VerifyOnly'
  }
  $current = Assert-CurrentProductionBaselineIntegrity -RepoRoot $repoRoot
  [pscustomobject]@{
    status = 'PREPARE_PASS'
    runtimeTag = $current.RuntimeTag
    sourceSnapshot = $current.SourceSnapshot
    apiImageDigest = $current.ApiImageDigest
    webImageDigest = $current.WebImageDigest
    nasVerifyOnly = $nasVerifyOnlyRequested
    nasVerifyOnlyStatus = $(if ($nasVerifyOnlyRequested) { 'PASS' } else { 'NOT_REQUESTED' })
  } | ConvertTo-Json -Depth 6 | Write-Host
  exit 0
}

if ($Mode -eq 'Deploy') {
  if (-not $ConfirmDeploy) { Write-Hold 'HOLD_OWNER_DEPLOY_APPROVAL_REQUIRED: Deploy requires -ConfirmDeploy' }
  if (-not $ReleaseTag) { Write-Hold 'HOLD_RELEASE_TAG_REQUIRED: Deploy requires -ReleaseTag' }
  $requiredApprovalCode = 'OWNER_APPROVED_' + $ReleaseTag
  if ((('' + $OwnerApprovalCode).Trim()) -ne $requiredApprovalCode) {
    Write-Hold ("HOLD_OWNER_DEPLOY_APPROVAL_TOKEN_REQUIRED: pass -OwnerApprovalCode " + $requiredApprovalCode)
  }
  if (-not $NasDbBackupPath) { Write-Hold 'HOLD_NAS_DB_BACKUP_PATH_REQUIRED: Deploy requires -NasDbBackupPath' }
  $masterTag = Read-LockTag (Join-Path $repoRoot 'docker\analytics.master.lock')
  $current = Assert-CurrentProductionBaselineIntegrity -RepoRoot $repoRoot
  if ($masterTag -ne $ReleaseTag -or [string]$current.RuntimeTag -ne $ReleaseTag) {
    Write-Hold ("HOLD_RELEASE_TAG_NOT_LOCALLY_VERIFIED: release=$ReleaseTag master=$masterTag baseline=$($current.RuntimeTag)")
  }
  Assert-ImageDigestMatches -Label 'api' -Expected $ExpectedApiDigest -Actual ([string]$current.ApiImageDigest)
  Assert-ImageDigestMatches -Label 'web' -Expected $ExpectedWebDigest -Actual ([string]$current.WebImageDigest)
  $args = @('-LocalRelease', '-NasDbBackupPath', $NasDbBackupPath)
  if ($DeployVerifyOnly) { $args += '-VerifyOnly' }
  & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repoRoot 'scripts\deploy-analytics-nas.ps1') @args
  Assert-LastExitOk 'deploy-analytics-nas'
  [pscustomobject]@{ status = $(if ($DeployVerifyOnly) { 'DEPLOY_VERIFYONLY_PASS' } else { 'DEPLOY_PASS' }); releaseTag = $ReleaseTag } | ConvertTo-Json | Write-Host
  exit 0
}
