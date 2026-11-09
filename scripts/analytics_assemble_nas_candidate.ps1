<#
.SYNOPSIS
  NAS Candidate 조립: 공식 커밋 코드 + NAS 승인 가이드 → releases/_candidates/<tag>/

.DESCRIPTION
  - source/{api,web} = canonical/main 계보 커밋의 git archive (줄바꿈은 .gitattributes 기준).
  - 공식 가이드만 governance 의 NAS 승인 버전(guideReleases.applied.nas)으로 바꾸고 policyAssets 로 선언한다.
  - approved-change-manifest.json 은 NAS 기준 snapshot 대비 차이를 모두 적는다(UNEXPECTED=0, 삭제는 APPROVED_DELETED).
  - candidate-identity.json 에 lineage=nas, baseRuntimeTag, sourceCommit, policyAssets 를 기록한다.
  - 새 후보 폴더 하나만 만든다. lock·기준 포인터·기존 후보는 바꾸지 않고, 같은 폴더가 있으면 멈춘다.
  - 다음 단계: analytics_build_candidate.ps1 -Target nas → deploy-analytics-nas.ps1 -CandidateLock ... -VerifyOnly.

.EXAMPLE
  pwsh -NoProfile -File .\scripts\analytics_assemble_nas_candidate.ps1 -CanonicalCommit <40자 커밋> -NasBaseRuntimeTag analytics_20261106_092758
#>
param(
  [Parameter(Mandatory = $true)] [string] $CanonicalCommit,
  # Must equal the live NAS lock at deploy time (deploy-analytics-nas.ps1 re-reads it).
  [Parameter(Mandatory = $true)] [string] $NasBaseRuntimeTag,
  [string] $CandidateTag = ('analytics_' + (Get-Date -Format 'yyyyMMdd_HHmmss'))
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..')).Path
. (Join-Path $repoRoot 'scripts\analytics_canonical_source_check.ps1')

function Write-Info([string] $m) { Write-Host "[INFO] $m" -ForegroundColor Cyan }
function Write-JsonFile([string] $Path, $Object) {
  [IO.File]::WriteAllText($Path, ($Object | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding($false)))
}

foreach ($t in @($NasBaseRuntimeTag, $CandidateTag)) {
  if ($t -notmatch '^analytics_[0-9]{8}_[0-9]{6}$') { throw "HOLD_NAS_CANDIDATE_TAG_INVALID: $t" }
}
if ($CandidateTag -eq $NasBaseRuntimeTag) { throw 'HOLD_NAS_CANDIDATE_TAG_INVALID: the candidate tag must differ from the NAS base' }

$canon = Assert-CommitInCanonical $repoRoot $CanonicalCommit
Write-Info ("Canonical commit: {0} on {1}" -f $canon.Commit, $canon.Branch)

$candRoot = Join-Path $repoRoot 'releases\_candidates'
$baseSnap = Join-Path $candRoot $NasBaseRuntimeTag
$baseMan = Join-Path $baseSnap 'manifests\source-manifest.json'
$baseShaFile = Join-Path $baseSnap 'manifests\source-manifest.sha256'
if (-not (Test-Path -LiteralPath $baseMan) -or -not (Test-Path -LiteralPath $baseShaFile)) {
  throw "HOLD_NAS_BASELINE_NOT_REPRODUCIBLE: NAS base snapshot record missing: $baseSnap"
}
$baseSha = Get-Sha256Hex $baseMan
if ($baseSha -ne ((Get-Content -LiteralPath $baseShaFile -Raw) + '').Trim().ToLowerInvariant()) {
  throw "HOLD_NAS_BASELINE_INTEGRITY_FAILURE: $baseMan does not match its .sha256"
}
$baseIdent = Get-Content -LiteralPath (Join-Path $baseSnap 'manifests\candidate-identity.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$l = $baseIdent.PSObject.Properties['lineage']
if (-not $l -or [string]$l.Value -ne 'nas') { throw "HOLD_NAS_BASELINE_NOT_NAS_LINEAGE: $NasBaseRuntimeTag" }

$cand = Join-Path $candRoot $CandidateTag
if (Test-Path -LiteralPath $cand) { throw "HOLD_NAS_CANDIDATE_EXISTS: $cand (never overwritten)" }

$nasGuideSha = Get-ApprovedGuideSha $repoRoot 'nas'
$guideCopy = Join-Path $repoRoot ([string](Get-CanonicalSourceRecord $repoRoot).guideReleases.versions.$nasGuideSha.copy)

$export = Export-CommitTree $repoRoot $CanonicalCommit @('api', 'web')
$created = $false
try {
  New-Item -ItemType Directory -Path (Join-Path $cand 'manifests') -Force | Out-Null
  $created = $true
  Copy-Item -LiteralPath (Join-Path $export.Root 'api') -Destination (Join-Path $cand 'source\api') -Recurse
  Copy-Item -LiteralPath (Join-Path $export.Root 'web') -Destination (Join-Path $cand 'source\web') -Recurse
  Copy-Item -LiteralPath $guideCopy -Destination (Join-Path $cand ('source\' + $script:GuideRelPath.Replace('/', '\'))) -Force
  if (Test-Path -LiteralPath (Join-Path $baseSnap 'docker')) {
    Copy-Item -LiteralPath (Join-Path $baseSnap 'docker') -Destination (Join-Path $cand 'docker') -Recurse
  }

  $base = @{}
  foreach ($f in (Get-Content -LiteralPath $baseMan -Raw -Encoding UTF8 | ConvertFrom-Json).files) {
    $p = [string]$f.relativePath
    if ($p.StartsWith('source/')) { $base[$p] = ([string]$f.sha256).ToLowerInvariant() }
  }
  $have = @{}
  foreach ($kv in (Get-TreeHashes (Join-Path $cand 'source')).GetEnumerator()) { $have['source/' + $kv.Key] = $kv.Value }

  $overlay = 'canonical:' + $CanonicalCommit.Substring(0, 12)
  $entries = New-Object System.Collections.Generic.List[object]
  foreach ($rel in ($have.Keys | Sort-Object)) {
    if (-not $base.ContainsKey($rel)) {
      $entries.Add([ordered]@{ relativePath = $rel; classification = 'APPROVED_NEW'; sha256 = $have[$rel]; overlay = $overlay })
    } elseif ($base[$rel] -ne $have[$rel]) {
      $entries.Add([ordered]@{ relativePath = $rel; classification = 'APPROVED_MODIFIED'; baseSha256 = $base[$rel]; sha256 = $have[$rel]; overlay = $overlay })
    }
  }
  foreach ($rel in ($base.Keys | Where-Object { -not $have.ContainsKey($_) } | Sort-Object)) {
    $entries.Add([ordered]@{ relativePath = $rel; classification = 'APPROVED_DELETED'; baseSha256 = $base[$rel]; overlay = $overlay })
  }
  $count = { param($c) @($entries | Where-Object { $_.classification -eq $c }).Count }
  $approvedPath = Join-Path $cand 'manifests\approved-change-manifest.json'
  Write-JsonFile $approvedPath ([ordered]@{
      sprint = 'CANONICAL_NAS_CANDIDATE'; candidateTag = $CandidateTag; lineage = 'nas'
      baseRuntimeTag = $NasBaseRuntimeTag; baseSourceManifestSha256 = $baseSha; sourceCommit = $CanonicalCommit
      summary = [ordered]@{ APPROVED_NEW = (& $count 'APPROVED_NEW'); APPROVED_MODIFIED = (& $count 'APPROVED_MODIFIED'); APPROVED_DELETED = (& $count 'APPROVED_DELETED'); UNEXPECTED = 0 }
      files = $entries.ToArray()
    })
  $approvedSha = Get-Sha256Hex $approvedPath

  $prefix = (Resolve-Path -LiteralPath $cand).Path.TrimEnd('\') + '\'
  $files = foreach ($f in (Get-ChildItem -LiteralPath $cand -Recurse -File -Force | Sort-Object FullName)) {
    $rel = $f.FullName.Substring($prefix.Length).Replace('\', '/')
    if ($rel -like 'manifests/*' -and $rel -ne 'manifests/approved-change-manifest.json') { continue }
    [ordered]@{ relativePath = $rel; size = $f.Length; sha256 = Get-Sha256Hex $f.FullName }
  }
  $files = @($files | Sort-Object { $_.relativePath })
  $manPath = Join-Path $cand 'manifests\source-manifest.json'
  Write-JsonFile $manPath ([ordered]@{
      runtimeTag = $CandidateTag; createdAt = (Get-Date).ToString('s'); lineage = 'nas'
      baseRuntimeTag = $NasBaseRuntimeTag; baseManifestSha256 = $baseSha; approvedChangeManifestSha256 = $approvedSha
      fileCount = $files.Count; files = $files
    })
  $manSha = Get-Sha256Hex $manPath
  [IO.File]::WriteAllText((Join-Path $cand 'manifests\source-manifest.sha256'), $manSha, (New-Object System.Text.UTF8Encoding($false)))

  Write-JsonFile (Join-Path $cand 'manifests\candidate-identity.json') ([ordered]@{
      sprint = 'CANONICAL_NAS_CANDIDATE'; candidateTag = $CandidateTag; lineage = 'nas'
      baseRuntimeTag = $NasBaseRuntimeTag; baseSourceManifestSha256 = $baseSha
      sourceCommit = $CanonicalCommit
      policyAssets = [ordered]@{ ($script:GuideRelPath) = [ordered]@{ sha256 = $nasGuideSha; release = 'guideReleases.applied.nas' } }
      approvedChangeManifest = 'manifests/approved-change-manifest.json'; approvedChangeManifestSha256 = $approvedSha
      candidateSourceManifest = 'manifests/source-manifest.json'
      buildContextPolicy = 'docker/analytics.candidate-build.yml -> releases/_candidates/<tag>/source/{api,web} (analytics_build_candidate.ps1 -Target nas)'
      deployGate = 'live NAS lock must equal baseRuntimeTag at deploy time'
    })

  # Same source checks the NAS deploy runs (the image guide is checked after the build).
  $null = Assert-CandidateSourceMatchesCommit $repoRoot $cand $CanonicalCommit @{ ($script:GuideRelPath) = $nasGuideSha }
  $created = $false
} finally {
  Remove-Item -LiteralPath $export.Dir -Recurse -Force -ErrorAction SilentlyContinue
  if ($created) { Remove-Item -LiteralPath $cand -Recurse -Force -ErrorAction SilentlyContinue }
}

Write-Info ("NAS candidate assembled: {0} (base {1}, commit {2}, NAS guide {3})" -f $cand, $NasBaseRuntimeTag, $CanonicalCommit.Substring(0, 12), $nasGuideSha.Substring(0, 16))
Write-Info ("Changes vs NAS base: new {0}, modified {1}, deleted {2}, UNEXPECTED 0" -f (& $count 'APPROVED_NEW'), (& $count 'APPROVED_MODIFIED'), (& $count 'APPROVED_DELETED'))
Write-Info ("Next: analytics_build_candidate.ps1 -Target nas -CandidateSnapshot releases/_candidates/{0} -CandidateTag {0} -NasBaseRuntimeTag {1} -NasBaseManifestSha256 {2}" -f $CandidateTag, $NasBaseRuntimeTag, $baseSha)
