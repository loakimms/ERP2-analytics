<#
.SYNOPSIS
  NAS 배포 경로 보호 검증 (실제 NAS 접속·쓰기 없음)

.DESCRIPTION
  이 브랜치의 scripts/·governance/ 를 임시 테스트 루트에 복사해 실행한다.
  - NAS 주소는 127.0.0.1, SMB 대상은 임시 가짜 NAS 폴더다.
  - 운영 폴더(RuntimeRoot)에서는 Candidate snapshot·기준 포인터·master lock 을 읽기만 한다(env 파일은 복사하지 않는다).
  - 로컬 이미지 analytics-analytics-{api,web}:<ImageTag> 가 필요하다.

.EXAMPLE
  pwsh -NoProfile -File .\scripts\tests\nas_deploy_paths_guard.tests.ps1
#>
param(
  [string] $RuntimeRoot = 'D:\dev\ERP2-analytics',
  [string] $SourceCandidate = 'analytics_20261107_122021',
  [string] $ImageTag = 'analytics_20261107_123750',
  [string] $SourceCommit = '2daa17a669de3e7b8626a4e7a560ec0e49cb26cb',
  # A branch outside canonical/main (main carries the older NAS deploy script).
  [string] $NonCanonicalBranch = 'main'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$branchRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..\..')).Path
$gitCommon = (& git -C $branchRoot rev-parse --path-format=absolute --git-common-dir).Trim()
$NonCanonicalCommit = (& git -C $branchRoot rev-parse $NonCanonicalBranch).Trim()
$canonicalTip = (& git -C $branchRoot rev-parse canonical/main).Trim()
$results = New-Object System.Collections.Generic.List[object]

function Get-TreeState([string] $Root) {
  $prefix = $Root.TrimEnd('\') + '\'
  return (Get-ChildItem -LiteralPath $Root -Recurse -File -Force | Sort-Object FullName | ForEach-Object {
      $_.FullName.Substring($prefix.Length) + '=' + (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
    }) -join "`n"
}

function Invoke-Case([string] $Name, [string] $Script, [string[]] $CaseArgs, [string] $Expect) {
  $env:GIT_DIR = $gitCommon
  try {
    $out = & pwsh -NoProfile -ExecutionPolicy Bypass -File $Script @CaseArgs 2>&1 | Out-String
    $code = $LASTEXITCODE
  } finally { Remove-Item Env:\GIT_DIR -ErrorAction SilentlyContinue }
  $ok = if ($Expect -eq 'EXIT0') { $code -eq 0 } else { $code -ne 0 -and $out -match [regex]::Escape($Expect) }
  $first = (($out -split "`n") | Where-Object { $_ -match '(BLOCKED|HOLD|FAIL)_[A-Z_]+|VerifyOnly|DryRun' } | Select-Object -First 1)
  $script:results.Add([pscustomobject]@{ Case = $Name; Expect = $Expect; Exit = $code; Pass = $ok; Evidence = "$first".Trim() })
  if (-not $ok) { Write-Host ("--- {0} (exit {1}) output tail:`n{2}" -f $Name, $code, ((($out -split "`n") | Select-Object -Last 15) -join "`n")) }
  return $out
}

$T = Join-Path ([IO.Path]::GetTempPath()) ('nas_guard_test_' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $T | Out-Null
try {
  # --- test root: this branch's scripts + governance, read-only copies from the runtime root
  Copy-Item -LiteralPath (Join-Path $branchRoot 'scripts') -Destination (Join-Path $T 'scripts') -Recurse
  Copy-Item -LiteralPath (Join-Path $branchRoot 'governance') -Destination (Join-Path $T 'governance') -Recurse
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot 'governance\CURRENT_PRODUCTION_BASELINE.json') -Destination (Join-Path $T 'governance\CURRENT_PRODUCTION_BASELINE.json') -Force
  $dockerDir = Join-Path $T 'docker'; New-Item -ItemType Directory -Path $dockerDir | Out-Null
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot 'docker\analytics.master.lock') -Destination $dockerDir
  $canonCompose = Join-Path $dockerDir 'analytics.nas.master.yml'
  cmd /c "git --git-dir=`"$gitCommon`" cat-file blob ${SourceCommit}:docker/analytics.nas.master.yml > `"$canonCompose`""
  $candDir = Join-Path $T 'releases\_candidates'; New-Item -ItemType Directory -Path $candDir | Out-Null
  $srcCand = Join-Path $RuntimeRoot "releases\_candidates\$SourceCandidate"
  Copy-Item -LiteralPath $srcCand -Destination (Join-Path $candDir $SourceCandidate) -Recurse
  $before = Get-TreeState $srcCand

  # NAS lineage fake candidate named by the image tag (as analytics_build_candidate.ps1 -Target nas does)
  $nasCand = Join-Path $candDir $ImageTag
  Copy-Item -LiteralPath $srcCand -Destination $nasCand -Recurse
  $apiId = (& docker image inspect --format '{{.Id}}' "analytics-analytics-api:$ImageTag").Trim()
  $webId = (& docker image inspect --format '{{.Id}}' "analytics-analytics-web:$ImageTag").Trim()
  "ANALYTICS_IMAGE_TAG=$ImageTag" | Set-Content -LiteralPath (Join-Path $dockerDir 'analytics.nas.candidate.lock') -Encoding UTF8
  $guideRel = 'api/review_reply_knowledge_sources/official_usage_guide_v2.json'
  $rec = Get-Content -LiteralPath (Join-Path $T 'governance\ANALYTICS_CANONICAL_SOURCE_V1.json') -Raw | ConvertFrom-Json
  $nasGuideSha = [string]$rec.guideReleases.applied.nas.sha256
  $localGuideSha = [string]$rec.guideReleases.applied.local.sha256
  $nasGuideCopy = Join-Path $T ([string]$rec.guideReleases.versions.$nasGuideSha.copy)
  $guideFile = Join-Path $nasCand ('source\' + $guideRel.Replace('/', '\'))
  $origGuide = [IO.File]::ReadAllBytes($guideFile)
  $mainPy = Join-Path $nasCand 'source\api\main.py'
  $origMain = [IO.File]::ReadAllBytes($mainPy)

  function Set-NasCandidate([string] $Commit, $PolicyAssets) {
    $identPath = Join-Path $nasCand 'manifests\candidate-identity.json'
    $ident = Get-Content -LiteralPath (Join-Path $srcCand 'manifests\candidate-identity.json') -Raw | ConvertFrom-Json
    $ident | Add-Member -NotePropertyName lineage -NotePropertyValue 'nas' -Force
    $ident.sourceCommit = $Commit
    if ($PolicyAssets) { $ident | Add-Member -NotePropertyName policyAssets -NotePropertyValue $PolicyAssets -Force }
    $ident | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $identPath -Encoding UTF8
    $built = Get-Content -LiteralPath (Join-Path $srcCand 'manifests\build-output-identity.json') -Raw | ConvertFrom-Json
    $built | Add-Member -NotePropertyName lineage -NotePropertyValue 'nas' -Force
    $built | Add-Member -NotePropertyName apiImageDigest -NotePropertyValue $apiId -Force
    $built | Add-Member -NotePropertyName webImageDigest -NotePropertyValue $webId -Force
    $built | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $nasCand 'manifests\build-output-identity.json') -Encoding UTF8
  }
  function Reset-NasSource { [IO.File]::WriteAllBytes($guideFile, $origGuide); [IO.File]::WriteAllBytes($mainPy, $origMain); Remove-Item -LiteralPath (Join-Path $nasCand 'source\api\zz_unapproved.py') -ErrorAction SilentlyContinue }

  $deploy = Join-Path $T 'scripts\deploy-analytics-nas.ps1'
  $sync = Join-Path $T 'scripts\cmd-analytics-nas-sync.ps1'
  $upload = Join-Path $T 'scripts\upload-nas-lock.ps1'
  $nasArgs = @('-NasHost', '127.0.0.1')
  $candArgs = $nasArgs + @('-VerifyOnly', '-CandidateLock', 'docker/analytics.nas.candidate.lock', '-NasDbBackupPath', '/volume1/backup/test.sql')

  # --- fake NAS share for the SMB sync
  $share = Join-Path $T 'fake_nas_share'
  $fakeNas = Join-Path $share 'ERP2-analytics'
  foreach ($p in @('docker', 'governance', 'nas_only', 'api')) { New-Item -ItemType Directory -Force -Path (Join-Path $fakeNas $p) | Out-Null }
  'NAS_ONLY=keep' | Set-Content (Join-Path $fakeNas 'nas_only\keep.txt')
  'FAKE_SECRET=nas' | Set-Content (Join-Path $fakeNas 'docker\env.firebase.admin.local')
  'FAKE=nas' | Set-Content (Join-Path $fakeNas 'docker\env.analytics.local')
  'ANALYTICS_IMAGE_TAG=analytics_20261106_092758' | Set-Content (Join-Path $fakeNas 'docker\analytics.nas.master.lock')
  'services: {} # nas compose' | Set-Content (Join-Path $fakeNas 'docker\analytics.nas.master.yml')
  '{"runtimeTag":"nas"}' | Set-Content (Join-Path $fakeNas 'governance\CURRENT_PRODUCTION_BASELINE.json')
  'nas only api file' | Set-Content (Join-Path $fakeNas 'api\nas_only_module.py')
  $protectedNas = @('nas_only\keep.txt', 'docker\env.firebase.admin.local', 'docker\env.analytics.local', 'docker\analytics.nas.master.lock', 'docker\analytics.nas.master.yml', 'governance\CURRENT_PRODUCTION_BASELINE.json', 'api\nas_only_module.py')
  $protectedHash = @{}; foreach ($p in $protectedNas) { $protectedHash[$p] = (Get-FileHash (Join-Path $fakeNas $p)).Hash }
  $nasBefore = Get-TreeState $share
  $smbArgs = @('-NasSharePath', $share, '-Password', 'dummy-not-used')

  # --- Block 1: dangerous paths
  $null = Invoke-Case 'upload-nas-lock blocked' $upload $nasArgs 'BLOCKED_NAS_LOCK_UPLOAD'
  $null = Invoke-Case 'sync default blocked' $sync ($nasArgs + $smbArgs) 'BLOCKED_NAS_PROGRAM_SYNC'
  $null = Invoke-Case 'sync -Source blocked' $sync ($nasArgs + $smbArgs + @('-Source', $RuntimeRoot)) 'BLOCKED_NAS_PROGRAM_SYNC'
  $null = Invoke-Case 'sync short commit blocked' $sync ($nasArgs + $smbArgs + @('-CanonicalCommit', $SourceCommit.Substring(0, 7))) 'BLOCKED_NON_CANONICAL_SOURCE'
  $null = Invoke-Case 'sync non-canonical commit blocked' $sync ($nasArgs + $smbArgs + @('-CanonicalCommit', $NonCanonicalCommit)) 'BLOCKED_NON_CANONICAL_SOURCE'
  $script:results.Add([pscustomobject]@{ Case = 'fake NAS unchanged after blocked runs'; Expect = 'same'; Exit = 0; Pass = ((Get-TreeState $share) -eq $nasBefore); Evidence = '' })
  $dry = Invoke-Case 'sync canonical DryRun' $sync ($nasArgs + $smbArgs + @('-CanonicalCommit', $canonicalTip, '-DryRun')) 'EXIT0'
  $script:results.Add([pscustomobject]@{ Case = 'DryRun lists protected, NAS unchanged'; Expect = 'same'; Exit = 0
      Pass = (((Get-TreeState $share) -eq $nasBefore) -and $dry -match 'not sent: docker/analytics.master.lock' -and $dry -match 'not sent: governance/CURRENT_PRODUCTION_BASELINE.json'); Evidence = (($dry -split "`n") | Where-Object { $_ -match 'Code files to send' }) -join '' })
  # A canonical commit id does not approve a program-file transfer (SMB or SSH).
  $null = Invoke-Case 'sync canonical transfer (SMB) held' $sync ($nasArgs + $smbArgs + @('-CanonicalCommit', $canonicalTip)) 'HOLD_NAS_PROGRAM_TRANSFER_NOT_APPROVED'
  $null = Invoke-Case 'sync canonical transfer (SSH) held' $sync ($nasArgs + @('-CanonicalCommit', $canonicalTip, '-SyncViaSsh')) 'HOLD_NAS_PROGRAM_TRANSFER_NOT_APPROVED'
  $kept = $true; foreach ($p in $protectedNas) { if ((Get-FileHash (Join-Path $fakeNas $p)).Hash -ne $protectedHash[$p]) { $kept = $false } }
  $script:results.Add([pscustomobject]@{ Case = 'fake NAS unchanged after transfer attempts'; Expect = 'same'; Exit = 0; Pass = ($kept -and ((Get-TreeState $share) -eq $nasBefore)); Evidence = ($protectedNas -join ',') })

  # Other names for the same transfer: sync zip package and the after-copy script that recreates NAS containers.
  $localNasLock = Join-Path $dockerDir 'analytics.nas.master.lock'
  'ANALYTICS_IMAGE_TAG=analytics_20261106_092758' | Set-Content -LiteralPath $localNasLock -Encoding UTF8
  $dockerBefore = Get-TreeState $dockerDir
  $null = Invoke-Case 'sync zip package blocked' (Join-Path $T 'scripts\generate-analytics-nas-sync-files.ps1') @() 'BLOCKED_NAS_SYNC_PACKAGE'
  $script:results.Add([pscustomobject]@{ Case = 'no NAS lock rewrite, no zip'; Expect = 'same'; Exit = 0; Pass = (((Get-TreeState $dockerDir) -eq $dockerBefore) -and -not (Test-Path -LiteralPath (Join-Path $T 'artifacts'))); Evidence = 'docker/, artifacts/' })
  $null = Invoke-Case 'after-copy NAS recreate blocked' (Join-Path $T 'scripts\verify-analytics-nas-after-copy.ps1') $nasArgs 'BLOCKED_NAS_SERVICE_CHANGE_OUTSIDE_M2'
  Remove-Item -LiteralPath $localNasLock -Force

  # --- Block 1/2: deploy entry
  $null = Invoke-Case 'deploy without candidate blocked' $deploy $nasArgs 'BLOCKED_NAS_DEPLOY_WITHOUT_CANDIDATE'
  $null = Invoke-Case 'deploy VerifyOnly (master baseline) kept' $deploy ($nasArgs + @('-VerifyOnly')) 'EXIT0'

  # --- Block 2/3: candidate deploy checks (VerifyOnly; every pass would stop at the NAS read on 127.0.0.1)
  Set-NasCandidate $SourceCommit $null
  $null = Invoke-Case 'candidate guide undeclared' $deploy $candArgs 'HOLD_NAS_POLICY_ASSET_UNDECLARED'
  Set-NasCandidate $SourceCommit ([pscustomobject]@{ $guideRel = $localGuideSha })
  $null = Invoke-Case 'candidate with 11/3 local guide' $deploy $candArgs 'HOLD_NAS_POLICY_ASSET_UNAPPROVED'
  Copy-Item -LiteralPath $nasGuideCopy -Destination $guideFile -Force
  Set-NasCandidate $SourceCommit ([pscustomobject]@{ $guideRel = $nasGuideSha })
  $null = Invoke-Case 'NAS guide in snapshot, image has local guide' $deploy $candArgs 'HOLD_NAS_POLICY_ASSET_IMAGE_MISMATCH'
  Set-NasCandidate $SourceCommit $null
  $null = Invoke-Case 'NAS guide swapped without declaration' $deploy $candArgs 'BLOCKED_CANDIDATE_SOURCE_NOT_CANONICAL'
  Reset-NasSource
  [IO.File]::WriteAllBytes($mainPy, $origMain + [Text.Encoding]::UTF8.GetBytes("`n# local edit`n"))
  Set-NasCandidate $SourceCommit ([pscustomobject]@{ $guideRel = $nasGuideSha })
  $null = Invoke-Case 'candidate api file edited' $deploy $candArgs 'BLOCKED_CANDIDATE_SOURCE_NOT_CANONICAL'
  Reset-NasSource
  'print(1)' | Set-Content (Join-Path $nasCand 'source\api\zz_unapproved.py')
  $null = Invoke-Case 'candidate extra file' $deploy $candArgs 'BLOCKED_CANDIDATE_SOURCE_NOT_CANONICAL'
  Reset-NasSource
  Set-NasCandidate $NonCanonicalCommit ([pscustomobject]@{ $guideRel = $nasGuideSha })
  $null = Invoke-Case 'candidate from non-canonical commit' $deploy $candArgs 'BLOCKED_NON_CANONICAL_SOURCE'

  # --- Block 4: only the official guide is swappable, and only to a recorded guide release
  [IO.File]::WriteAllBytes($mainPy, $origMain + [Text.Encoding]::UTF8.GetBytes("`n# local edit`n"))
  $editedMainSha = (Get-FileHash -LiteralPath $mainPy -Algorithm SHA256).Hash.ToLowerInvariant()
  Set-NasCandidate $SourceCommit ([pscustomobject]@{ $guideRel = $nasGuideSha; 'api/main.py' = $editedMainSha })
  $null = Invoke-Case 'non-guide file declared as policy asset' $deploy $candArgs 'BLOCKED_POLICY_ASSET_NOT_ALLOWED'
  Reset-NasSource
  [IO.File]::WriteAllBytes($guideFile, $origGuide + [Text.Encoding]::UTF8.GetBytes("`n"))
  $unrecordedSha = (Get-FileHash -LiteralPath $guideFile -Algorithm SHA256).Hash.ToLowerInvariant()
  Set-NasCandidate $SourceCommit ([pscustomobject]@{ $guideRel = $unrecordedSha })
  $null = Invoke-Case 'unrecorded guide version declared' $deploy $candArgs 'BLOCKED_POLICY_ASSET_NOT_ALLOWED'
  Reset-NasSource

  Set-NasCandidate $SourceCommit ([pscustomobject]@{ $guideRel = $localGuideSha })
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot 'docker\analytics.nas.master.yml') -Destination $canonCompose -Force
  $null = Invoke-Case 'runtime-root NAS compose (not canonical)' $deploy $candArgs 'HOLD_NAS_COMPOSE_NOT_CANONICAL'

  # --- Block 4: positive contract. Code = canonical commit, guide = NAS approved release, checked inside an api image.
  # The throwaway image is the local api image with only the NAS approved guide replaced; it is removed afterwards.
  Reset-NasSource
  Copy-Item -LiteralPath $nasGuideCopy -Destination $guideFile -Force
  $testImage = 'erp2-policy-contract-test-api:nas-guide'
  $ctx = Join-Path $T 'policy_image'; New-Item -ItemType Directory -Path $ctx | Out-Null
  Copy-Item -LiteralPath $nasGuideCopy -Destination (Join-Path $ctx 'official_usage_guide_v2.json')
  "FROM analytics-analytics-api:$ImageTag`nCOPY official_usage_guide_v2.json /app/review_reply_knowledge_sources/official_usage_guide_v2.json`n" |
    Set-Content -LiteralPath (Join-Path $ctx 'Dockerfile') -Encoding ascii -NoNewline
  $null = & docker build -q --network none -t $testImage $ctx 2>&1
  $built = ($LASTEXITCODE -eq 0)
  $treeCmd = "cd /app && find . -type f ! -path './review_reply_knowledge_sources/official_usage_guide_v2.json' | LC_ALL=C sort | xargs -d '\n' sha256sum | sha256sum"
  try {
    $env:GIT_DIR = $gitCommon
    . (Join-Path $T 'scripts\analytics_canonical_source_check.ps1')
    $map = @{ $guideRel = $nasGuideSha }
    $codeOk = $false; $guideOk = $false; $err = ''
    try {
      $null = Assert-CandidateSourceMatchesCommit $T $nasCand $SourceCommit $map
      $codeOk = $true
      $guideOk = ((Assert-NasPolicyAssets $T $nasCand $map $testImage) -eq $nasGuideSha)
    } catch { $err = $_.Exception.Message }
    $script:results.Add([pscustomobject]@{ Case = 'contract: code = canonical, NAS guide declared'; Expect = 'PASS'; Exit = 0; Pass = ($built -and $codeOk); Evidence = if ($err) { $err } else { $SourceCommit.Substring(0, 12) } })
    $script:results.Add([pscustomobject]@{ Case = 'contract: NAS guide verified inside api image'; Expect = 'PASS'; Exit = 0; Pass = ($built -and $guideOk); Evidence = $nasGuideSha.Substring(0, 16) })
    $baseTree = (& docker run --rm --network none --entrypoint sh "analytics-analytics-api:$ImageTag" -c $treeCmd | Out-String).Trim()
    $testTree = (& docker run --rm --network none --entrypoint sh $testImage -c $treeCmd | Out-String).Trim()
    $script:results.Add([pscustomobject]@{ Case = 'contract: image differs only in guide'; Expect = 'same'; Exit = 0; Pass = ($built -and $baseTree -and $baseTree -eq $testTree); Evidence = $baseTree.Substring(0, [Math]::Min(16, $baseTree.Length)) })
    $ident = Get-Content -LiteralPath (Join-Path $nasCand 'manifests\candidate-identity.json') -Raw | ConvertFrom-Json
    $script:results.Add([pscustomobject]@{ Case = 'contract: guide choice keeps code lineage'; Expect = 'same'; Exit = 0; Pass = ([string]$ident.sourceCommit -eq $SourceCommit); Evidence = [string]$ident.sourceCommit })
  } finally {
    Remove-Item Env:\GIT_DIR -ErrorAction SilentlyContinue
    if ($built) { $null = & docker image rm $testImage 2>&1 }
  }

  $script:results.Add([pscustomobject]@{ Case = 'runtime root candidate unchanged'; Expect = 'same'; Exit = 0; Pass = ((Get-TreeState $srcCand) -eq $before); Evidence = $SourceCandidate })
} finally {
  Remove-Item -LiteralPath $T -Recurse -Force -ErrorAction SilentlyContinue
}

$results | Format-Table -AutoSize -Wrap Case, Pass, Exit, Evidence | Out-String -Width 220 | Write-Host
$failed = @($results | Where-Object { -not $_.Pass })
Write-Host ("RESULT: {0}/{1} PASS" -f ($results.Count - $failed.Count), $results.Count)
if ($failed.Count -gt 0) { exit 1 }
