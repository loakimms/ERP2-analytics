<#
.SYNOPSIS
  NAS Candidate 조립 → NAS 빌드 사전 검사(DryRun) → 배포 소스 검사 연결 시험 (NAS 접속·Docker 빌드 없음)

.DESCRIPTION
  이 브랜치의 scripts/·governance/·docker/*.yml 을 임시 테스트 루트에 복사해 실행한다.
  운영 폴더(RuntimeRoot)에서는 기준 포인터·현재 기준 snapshot·NAS 기준 snapshot 을 읽기만 한다.
  조립 커밋은 이 브랜치의 HEAD 이며, 아직 canonical/main 에 합쳐지기 전이므로 테스트 루트의 공식 브랜치 이름만
  이 브랜치로 바꿔 실행한다(실제 canonical/main 으로는 차단되는지도 확인한다).

.EXAMPLE
  pwsh -NoProfile -File .\scripts\tests\nas_candidate_assembly.tests.ps1
#>
param(
  [string] $RuntimeRoot = 'D:\dev\ERP2-analytics',
  [string] $NasBaseTag = 'analytics_20261106_092758',
  [string] $CandidateTag = 'analytics_20991231_000001',
  # A branch outside canonical/main (main carries the older NAS deploy script).
  [string] $NonCanonicalBranch = 'main'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$branchRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..\..')).Path
$gitCommon = (& git -C $branchRoot rev-parse --path-format=absolute --git-common-dir).Trim()
$branch = (& git -C $branchRoot rev-parse --abbrev-ref HEAD).Trim()
$commit = (& git -C $branchRoot rev-parse HEAD).Trim()
$nonCanonicalCommit = (& git -C $branchRoot rev-parse $NonCanonicalBranch).Trim()
$null = & git -C $branchRoot merge-base --is-ancestor $commit canonical/main 2>$null
$commitOnCanonical = ($LASTEXITCODE -eq 0)
$results = New-Object System.Collections.Generic.List[object]

function Get-TreeState([string] $Root) {
  $prefix = $Root.TrimEnd('\') + '\'
  return (Get-ChildItem -LiteralPath $Root -Recurse -File -Force | Sort-Object FullName | ForEach-Object {
      $_.FullName.Substring($prefix.Length) + '=' + (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
    }) -join "`n"
}
function Add-Result([string] $Name, [bool] $Pass, [string] $Evidence) {
  $script:results.Add([pscustomobject]@{ Case = $Name; Pass = $Pass; Evidence = $Evidence })
}
function Invoke-Case([string] $Name, [string] $Script, [string[]] $CaseArgs, [string] $Expect) {
  $env:GIT_DIR = $gitCommon
  try {
    $out = & pwsh -NoProfile -ExecutionPolicy Bypass -File $Script @CaseArgs 2>&1 | Out-String
    $code = $LASTEXITCODE
  } finally { Remove-Item Env:\GIT_DIR -ErrorAction SilentlyContinue }
  $ok = if ($Expect -like 'EXIT0*') { $code -eq 0 -and $out -match [regex]::Escape($Expect.Substring(5).Trim()) } else { $code -ne 0 -and $out -match [regex]::Escape($Expect) }
  $first = (($out -split "`n") | Where-Object { $_ -match '(BLOCKED|HOLD|FAIL)_[A-Z_]+|DryRun PASS|assembled' } | Select-Object -First 1)
  Add-Result $Name $ok ("exit $code; " + "$first".Trim())
  if (-not $ok) { Write-Host ("--- {0} (exit {1}) output tail:`n{2}" -f $Name, $code, ((($out -split "`n") | Select-Object -Last 15) -join "`n")) }
  return $out
}
function Set-RecordBranch([string] $Root, [string] $Name) {
  $p = Join-Path $Root 'governance\ANALYTICS_CANONICAL_SOURCE_V1.json'
  $rec = Get-Content -LiteralPath $p -Raw | ConvertFrom-Json
  $rec.canonical.branch = $Name
  $rec | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $p -Encoding UTF8
}

$T = Join-Path ([IO.Path]::GetTempPath()) ('nas_assembly_test_' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $T | Out-Null
$pointer = Get-Content -LiteralPath (Join-Path $RuntimeRoot 'governance\CURRENT_PRODUCTION_BASELINE.json') -Raw | ConvertFrom-Json
$currentSnapRel = [string]$pointer.sourceSnapshot
$runtimeBase = Join-Path $RuntimeRoot "releases\_candidates\$NasBaseTag"
$runtimeBaseBefore = Get-TreeState $runtimeBase
$runtimeStatusBefore = (& git -C $RuntimeRoot status --porcelain -uall | Out-String)
try {
  Copy-Item -LiteralPath (Join-Path $branchRoot 'scripts') -Destination (Join-Path $T 'scripts') -Recurse
  Copy-Item -LiteralPath (Join-Path $branchRoot 'governance') -Destination (Join-Path $T 'governance') -Recurse
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot 'governance\CURRENT_PRODUCTION_BASELINE.json') -Destination (Join-Path $T 'governance\CURRENT_PRODUCTION_BASELINE.json') -Force
  New-Item -ItemType Directory -Path (Join-Path $T 'docker') | Out-Null
  Get-ChildItem -LiteralPath (Join-Path $branchRoot 'docker') -Filter '*.yml' | Where-Object { $_.Name -notmatch '^analytics\.nas\.master\.analytics_' } |
    ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $T 'docker') }
  $candDir = Join-Path $T 'releases\_candidates'; New-Item -ItemType Directory -Path $candDir | Out-Null
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot $currentSnapRel) -Destination (Join-Path $T $currentSnapRel) -Recurse
  Copy-Item -LiteralPath $runtimeBase -Destination (Join-Path $candDir $NasBaseTag) -Recurse

  $assemble = Join-Path $T 'scripts\analytics_assemble_nas_candidate.ps1'
  $build = Join-Path $T 'scripts\analytics_build_candidate.ps1'
  $cand = Join-Path $candDir $CandidateTag
  $baseSha = (Get-FileHash -LiteralPath (Join-Path $candDir "$NasBaseTag\manifests\source-manifest.json") -Algorithm SHA256).Hash.ToLowerInvariant()
  $asmArgs = @('-CanonicalCommit', $commit, '-NasBaseRuntimeTag', $NasBaseTag, '-CandidateTag', $CandidateTag)
  $buildArgs = @('-Target', 'nas', '-DryRun', '-CandidateSnapshot', $cand, '-NasBaseRuntimeTag', $NasBaseTag, '-NasBaseManifestSha256', $baseSha)

  # --- commit must already be on the official branch
  $null = Invoke-Case 'assemble from a commit not on canonical/main' $assemble @('-CanonicalCommit', $nonCanonicalCommit, '-NasBaseRuntimeTag', $NasBaseTag, '-CandidateTag', $CandidateTag) 'BLOCKED_NON_CANONICAL_SOURCE'
  Add-Result 'no partial candidate left' (-not (Test-Path -LiteralPath $cand)) $CandidateTag

  # --- positive path. Before this branch is merged, the test root alone names it as the official branch.
  if (-not $commitOnCanonical) { Set-RecordBranch $T $branch }
  Add-Result 'assembled commit lineage' $true $(if ($commitOnCanonical) { 'on canonical/main' } else { "on $branch (test root only)" })
  $null = Invoke-Case 'assemble canonical commit + NAS guide' $assemble $asmArgs 'EXIT0 NAS candidate assembled'
  $ident = Get-Content -LiteralPath (Join-Path $cand 'manifests\candidate-identity.json') -Raw | ConvertFrom-Json
  $appr = Get-Content -LiteralPath (Join-Path $cand 'manifests\approved-change-manifest.json') -Raw | ConvertFrom-Json
  $rec = Get-Content -LiteralPath (Join-Path $T 'governance\ANALYTICS_CANONICAL_SOURCE_V1.json') -Raw | ConvertFrom-Json
  $nasGuide = [string]$rec.guideReleases.applied.nas.sha256
  $guideRel = 'api/review_reply_knowledge_sources/official_usage_guide_v2.json'
  $declared = [string]$ident.policyAssets.$guideRel.sha256
  Add-Result 'identity: lineage nas, base, commit, NAS guide declared' ([string]$ident.lineage -eq 'nas' -and [string]$ident.baseRuntimeTag -eq $NasBaseTag -and [string]$ident.sourceCommit -eq $commit -and $declared -eq $nasGuide) ("guide " + $declared.Substring(0, 16))
  $guideFile = Join-Path $cand ('source\' + $guideRel.Replace('/', '\'))
  Add-Result 'snapshot guide = NAS approved guide' ((Get-FileHash -LiteralPath $guideFile -Algorithm SHA256).Hash.ToLowerInvariant() -eq $nasGuide) ''
  Add-Result 'approved manifest UNEXPECTED=0' ([int]$appr.summary.UNEXPECTED -eq 0) ("new {0} modified {1} deleted {2}" -f $appr.summary.APPROVED_NEW, $appr.summary.APPROVED_MODIFIED, $appr.summary.APPROVED_DELETED)
  $manSha = (Get-FileHash -LiteralPath (Join-Path $cand 'manifests\source-manifest.json') -Algorithm SHA256).Hash.ToLowerInvariant()
  Add-Result 'source manifest matches its .sha256' ($manSha -eq ((Get-Content -LiteralPath (Join-Path $cand 'manifests\source-manifest.sha256') -Raw).Trim())) $manSha.Substring(0, 16)
  $null = Invoke-Case 'assemble again (same tag) refused' $assemble $asmArgs 'HOLD_NAS_CANDIDATE_EXISTS'

  $null = Invoke-Case 'NAS build preflight (DryRun) passes' $build $buildArgs 'EXIT0 DryRun PASS'

  $env:GIT_DIR = $gitCommon
  try {
    . (Join-Path $T 'scripts\analytics_canonical_source_check.ps1')
    $map = ConvertTo-PolicyAssetMap $ident
    $err = ''
    try {
      $null = Assert-CommitInCanonical $T $commit
      $null = Assert-CandidateSourceMatchesCommit $T $cand $commit $map
      Assert-FileMatchesCommit $T $commit 'docker/analytics.nas.master.yml' (Join-Path $T 'docker\analytics.nas.master.yml') 'HOLD_NAS_COMPOSE_NOT_CANONICAL'
    } catch { $err = $_.Exception.Message }
    Add-Result 'deploy source checks pass (commit, source, NAS compose)' (-not $err) $(if ($err) { $err } else { $commit.Substring(0, 12) })
  } finally { Remove-Item Env:\GIT_DIR -ErrorAction SilentlyContinue }

  # --- tampering after assembly is refused by the build preflight
  $origGuide = [IO.File]::ReadAllBytes($guideFile)
  $localGuideCopy = Join-Path $T ([string]$rec.guideReleases.versions.([string]$rec.guideReleases.applied.local.sha256).copy)
  Copy-Item -LiteralPath $localGuideCopy -Destination $guideFile -Force
  $null = Invoke-Case 'guide swapped to 11/3 after assembly' $build $buildArgs 'BUILD_BLOCKED'
  [IO.File]::WriteAllBytes($guideFile, $origGuide)

  $apprPath = Join-Path $cand 'manifests\approved-change-manifest.json'
  $apprRaw = [IO.File]::ReadAllText($apprPath)
  $del = @($appr.files | Where-Object { $_.classification -eq 'APPROVED_DELETED' })
  if ($del.Count -gt 0) {
    $o = $apprRaw | ConvertFrom-Json
    $o.files = @($o.files | Where-Object { $_.relativePath -ne $del[0].relativePath })
    $o | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $apprPath -Encoding UTF8
    $null = Invoke-Case 'unapproved deletion from NAS base' $build $buildArgs 'file deleted from the NAS base'
    [IO.File]::WriteAllText($apprPath, $apprRaw)
    $restored = Join-Path $cand ([string]$del[0].relativePath).Replace('/', '\')
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $restored) | Out-Null
    Copy-Item -LiteralPath (Join-Path (Join-Path $candDir $NasBaseTag) ([string]$del[0].relativePath).Replace('/', '\')) -Destination $restored
    $null = Invoke-Case 'approved deletion still present' $build $buildArgs 'BUILD_BLOCKED'
    Remove-Item -LiteralPath $restored -Force
  } else {
    Add-Result 'deletion cases' $true 'no deletions vs NAS base'
  }
  'print(1)' | Set-Content -LiteralPath (Join-Path $cand 'source\api\zz_unapproved.py')
  $null = Invoke-Case 'extra file after assembly' $build $buildArgs 'UNEXPECTED source diff'
  Remove-Item -LiteralPath (Join-Path $cand 'source\api\zz_unapproved.py') -Force
  $null = Invoke-Case 'NAS build preflight passes again after restore' $build $buildArgs 'EXIT0 DryRun PASS'
} finally {
  Remove-Item -LiteralPath $T -Recurse -Force -ErrorAction SilentlyContinue
}
Add-Result 'runtime NAS base snapshot unchanged' ((Get-TreeState $runtimeBase) -eq $runtimeBaseBefore) $NasBaseTag
Add-Result 'runtime root git status unchanged' (((& git -C $RuntimeRoot status --porcelain -uall | Out-String)) -eq $runtimeStatusBefore) ''

$results | Format-Table -AutoSize -Wrap Case, Pass, Evidence | Out-String -Width 220 | Write-Host
$failed = @($results | Where-Object { -not $_.Pass })
Write-Host ("RESULT: {0}/{1} PASS" -f ($results.Count - $failed.Count), $results.Count)
if ($failed.Count -gt 0) { exit 1 }
