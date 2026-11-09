<#
.SYNOPSIS
  로컬·NAS 프로그램 동일성 비교와 NAS 배포 LOCAL VERIFIED Gate 검증 (실제 NAS 접속·쓰기 없음)

.DESCRIPTION
  이 브랜치의 scripts/·governance/ 를 임시 테스트 루트에 복사해 실행한다.
  - NAS 주소는 127.0.0.1 이다. 배포 스크립트는 -VerifyOnly 로만 실행한다.
  - 운영 폴더(RuntimeRoot)의 기준 포인터·master lock·Candidate snapshot 은 읽기만 하고 사본으로 시험한다.
  - 로컬 운영 컨테이너(analytics-master-api/web)가 기준 포인터의 이미지로 실행 중이어야 한다.

.EXAMPLE
  pwsh -NoProfile -File .\scripts\tests\local_nas_parity.tests.ps1
#>
param(
  [string] $RuntimeRoot = 'D:\dev\ERP2-analytics',
  [string] $LocalCandidate = 'analytics_20261107_122021',
  [string] $NasCandidate = 'analytics_20261109_111605'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$branchRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..\..')).Path
$gitCommon = (& git -C $branchRoot rev-parse --path-format=absolute --git-common-dir).Trim()
$results = New-Object System.Collections.Generic.List[object]
function Add-Result([string] $Case, [string] $Expect, [bool] $Pass, [string] $Evidence) {
  $script:results.Add([pscustomobject]@{ Case = $Case; Expect = $Expect; Pass = $Pass; Evidence = $Evidence })
}
function Get-TreeState([string] $Root) {
  $prefix = $Root.TrimEnd('\') + '\'
  return (Get-ChildItem -LiteralPath $Root -Recurse -File -Force | Sort-Object FullName | ForEach-Object {
      $_.FullName.Substring($prefix.Length) + '=' + (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
    }) -join "`n"
}
function Get-RuntimeState {
  $files = @('governance\CURRENT_PRODUCTION_BASELINE.json', 'docker\analytics.master.lock', 'docker\analytics.nas.candidate.lock', 'docker\analytics.nas.master.lock', 'docker\analytics.candidate.lock')
  $h = ($files | ForEach-Object { $p = Join-Path $RuntimeRoot $_; if (Test-Path -LiteralPath $p) { "$_=" + (Get-FileHash -LiteralPath $p).Hash } else { "$_=absent" } }) -join "`n"
  $c = ((& docker ps --format '{{.Names}} {{.Image}} {{.ID}} {{.Status}}' | Where-Object { $_ -match '^analytics-master-' } | Sort-Object) -replace 'Up .*', 'Up') -join "`n"
  return "$h`n$c"
}
function Invoke-Deploy([string] $Name, [string] $Expect, [string] $MustContain = '') {
  $env:GIT_DIR = $gitCommon
  try {
    $out = & pwsh -NoProfile -ExecutionPolicy Bypass -File $script:deploy @script:candArgs 2>&1 | Out-String
    $code = $LASTEXITCODE
  } finally { Remove-Item Env:\GIT_DIR -ErrorAction SilentlyContinue }
  $ok = $code -ne 0 -and $out -match [regex]::Escape($Expect)
  if ($MustContain) { $ok = $ok -and $out -match [regex]::Escape($MustContain) }
  $first = (($out -split "`n") | Where-Object { $_ -match '(BLOCKED|HOLD|FAIL)_[A-Z_]+' } | Select-Object -First 1)
  Add-Result $Name $Expect $ok ("$first".Trim())
  if (-not $ok) { Write-Host ("--- {0} (exit {1}) output tail:`n{2}" -f $Name, $code, ((($out -split "`n") | Select-Object -Last 15) -join "`n")) }
}
# Rewrites one manifest entry and the .sha256 so the snapshot stays self-consistent (as a real build would record it).
function Update-ManifestEntry([string] $Snap, [string] $Rel) {
  $mp = Join-Path $Snap 'manifests\source-manifest.json'
  $m = Get-Content -LiteralPath $mp -Raw -Encoding UTF8 | ConvertFrom-Json
  $abs = Join-Path $Snap $Rel.Replace('/', '\')
  $found = $false
  foreach ($f in $m.files) { if ([string]$f.relativePath -eq $Rel) { $f.sha256 = (Get-FileHash -LiteralPath $abs -Algorithm SHA256).Hash.ToLowerInvariant(); $f.size = (Get-Item -LiteralPath $abs).Length; $found = $true } }
  if (-not $found) { throw "manifest entry not found: $Rel" }
  [IO.File]::WriteAllText($mp, ($m | ConvertTo-Json -Depth 8), (New-Object System.Text.UTF8Encoding($false)))
  $sha = (Get-FileHash -LiteralPath $mp -Algorithm SHA256).Hash.ToLowerInvariant()
  [IO.File]::WriteAllText((Join-Path $Snap 'manifests\source-manifest.sha256'), $sha, (New-Object System.Text.UTF8Encoding($false)))
  return $sha
}

$runtimeBefore = Get-RuntimeState
$runtimeCandBefore = (Get-TreeState (Join-Path $RuntimeRoot "releases\_candidates\$LocalCandidate")) + (Get-TreeState (Join-Path $RuntimeRoot "releases\_candidates\$NasCandidate"))

$T = Join-Path ([IO.Path]::GetTempPath()) ('parity_test_' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $T | Out-Null
try {
  Copy-Item -LiteralPath (Join-Path $branchRoot 'scripts') -Destination (Join-Path $T 'scripts') -Recurse
  Copy-Item -LiteralPath (Join-Path $branchRoot 'governance') -Destination (Join-Path $T 'governance') -Recurse
  $pointer = Join-Path $T 'governance\CURRENT_PRODUCTION_BASELINE.json'
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot 'governance\CURRENT_PRODUCTION_BASELINE.json') -Destination $pointer -Force
  $dockerDir = Join-Path $T 'docker'; New-Item -ItemType Directory -Path $dockerDir | Out-Null
  $masterLock = Join-Path $dockerDir 'analytics.master.lock'
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot 'docker\analytics.master.lock') -Destination $masterLock
  $candDir = Join-Path $T 'releases\_candidates'; New-Item -ItemType Directory -Path $candDir | Out-Null
  $localSnap = Join-Path $candDir $LocalCandidate
  $nasSnap = Join-Path $candDir $NasCandidate
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot "releases\_candidates\$LocalCandidate") -Destination $localSnap -Recurse
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot "releases\_candidates\$NasCandidate") -Destination $nasSnap -Recurse
  $nasIdent = Get-Content -LiteralPath (Join-Path $nasSnap 'manifests\candidate-identity.json') -Raw | ConvertFrom-Json
  $nasCommit = [string]$nasIdent.sourceCommit
  $canonCompose = Join-Path $dockerDir 'analytics.nas.master.yml'
  cmd /c "git --git-dir=`"$gitCommon`" cat-file blob ${nasCommit}:docker/analytics.nas.master.yml > `"$canonCompose`""
  "ANALYTICS_IMAGE_TAG=$NasCandidate" | Set-Content -LiteralPath (Join-Path $dockerDir 'analytics.nas.candidate.lock') -Encoding UTF8
  $script:deploy = Join-Path $T 'scripts\deploy-analytics-nas.ps1'
  $script:candArgs = @('-NasHost', '127.0.0.1', '-VerifyOnly', '-CandidateLock', 'docker/analytics.nas.candidate.lock', '-NasDbBackupPath', '/volume1/backup/test.dump')
  $origPointer = [IO.File]::ReadAllBytes($pointer)
  $origLock = [IO.File]::ReadAllBytes($masterLock)
  $guideRel = 'source/api/review_reply_knowledge_sources/official_usage_guide_v2.json'
  $rec = Get-Content -LiteralPath (Join-Path $T 'governance\ANALYTICS_CANONICAL_SOURCE_V1.json') -Raw | ConvertFrom-Json
  $localGuideSha = [string]$rec.guideReleases.applied.local.sha256

  . (Join-Path $T 'scripts\analytics_canonical_source_check.ps1')

  # --- Block 4: code identity of the current releases
  $idLocal = Get-SnapshotCodeIdentity $localSnap
  $idNas = Get-SnapshotCodeIdentity $nasSnap
  $cmp = Compare-SnapshotCode $idLocal $idNas
  Add-Result 'current local vs NAS program code' 'CODE MATCH' ($cmp.Match -and $idLocal.FileCount -eq $idNas.FileCount -and $idLocal.FileCount -gt 700) ("{0} files, {1}" -f $idLocal.FileCount, $idLocal.Fingerprint.Substring(0, 16))
  $gL = [IO.File]::ReadAllBytes((Join-Path $localSnap $guideRel)); $gN = [IO.File]::ReadAllBytes((Join-Path $nasSnap $guideRel))
  Add-Result 'current guide files differ (excluded from code)' 'POLICY DIFFERENT' ([Convert]::ToBase64String($gL) -ne [Convert]::ToBase64String($gN)) ($idLocal.Excluded -join ',')
  $lA = (& docker image inspect --format '{{json .RootFS.Layers}}' (& docker inspect --format '{{.Image}}' analytics-master-api)) | ConvertFrom-Json
  $nA = (& docker image inspect --format '{{json .RootFS.Layers}}' "analytics-analytics-api:$NasCandidate") | ConvertFrom-Json
  Add-Result 'current api images differ (guide layer)' 'IMAGE DIFFERENT' ((@($lA) -join ',') -ne (@($nA) -join ',')) ("{0}/{1} layers" -f @($lA).Count, @($nA).Count)

  # --- fingerprint rules on a scratch copy
  $scratch = Join-Path $T 'scratch'; Copy-Item -LiteralPath $localSnap -Destination $scratch -Recurse
  $guideAbs = Join-Path $scratch $guideRel.Replace('/', '\')
  Copy-Item -LiteralPath (Join-Path $nasSnap $guideRel.Replace('/', '\')) -Destination $guideAbs -Force
  $null = Update-ManifestEntry $scratch $guideRel
  Add-Result 'guide-only change keeps the code fingerprint' 'same' ((Get-SnapshotCodeIdentity $scratch).Fingerprint -eq $idLocal.Fingerprint) 'official guide swapped'
  $identPath = Join-Path $scratch 'manifests\candidate-identity.json'
  Add-Content -LiteralPath $identPath -Value ' '
  Add-Result 'manifests/ record change keeps the code fingerprint' 'same' ((Get-SnapshotCodeIdentity $scratch).Fingerprint -eq $idLocal.Fingerprint) 'candidate-identity.json edited'
  $dockerfile = Join-Path $scratch 'docker\Dockerfile.api'
  Add-Content -LiteralPath $dockerfile -Value '# build change'
  $null = Update-ManifestEntry $scratch 'docker/Dockerfile.api'
  $c2 = Compare-SnapshotCode $idLocal (Get-SnapshotCodeIdentity $scratch)
  Add-Result 'Dockerfile change is a code change' 'MISMATCH' ((-not $c2.Match) -and @($c2.Differences | Where-Object { $_.Path -eq 'docker/Dockerfile.api' }).Count -eq 1) ''
  'print(1)' | Set-Content -LiteralPath (Join-Path $scratch 'source\api\zz_unlisted.py')
  $err = ''; try { $null = Get-SnapshotCodeIdentity $scratch } catch { $err = $_.Exception.Message }
  Add-Result 'file not in manifest' 'CODE_IDENTITY_UNAVAILABLE' ($err -match 'CODE_IDENTITY_UNAVAILABLE') ($err.Substring(0, [Math]::Min(90, $err.Length)))

  # --- Block 2: deploy gate (VerifyOnly; a passing gate stops at the NAS read on 127.0.0.1)
  Invoke-Deploy 'NAS-guide candidate with locally verified code is allowed' 'HOLD_NAS_BASELINE_UNCONFIRMED' 'Local verification: CODE MATCH'

  $p = Get-Content -LiteralPath $pointer -Raw | ConvertFrom-Json
  $p.status = 'CANDIDATE_ONLY'; $p | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $pointer -Encoding UTF8
  Invoke-Deploy 'no promotion record (pointer not frozen)' 'HOLD_NAS_LOCAL_VERIFICATION_MISSING'
  [IO.File]::WriteAllBytes($pointer, $origPointer)

  "ANALYTICS_IMAGE_TAG=$NasCandidate" | Set-Content -LiteralPath $masterLock -Encoding UTF8
  Invoke-Deploy 'local lock is not the promoted release' 'HOLD_NAS_LOCAL_VERIFICATION_MISSING'
  [IO.File]::WriteAllBytes($masterLock, $origLock)

  $p = Get-Content -LiteralPath $pointer -Raw | ConvertFrom-Json
  $p.apiImageDigest = (& docker image inspect --format '{{.Id}}' "analytics-analytics-api:$NasCandidate").Trim()
  $p | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $pointer -Encoding UTF8
  Invoke-Deploy 'promoted image is not the one running locally' 'HOLD_NAS_LOCAL_VERIFICATION_MISSING'
  [IO.File]::WriteAllBytes($pointer, $origPointer)

  $lmp = Join-Path $localSnap 'manifests\source-manifest.json'; $origLmp = [IO.File]::ReadAllBytes($lmp)
  Add-Content -LiteralPath $lmp -Value ' '
  Invoke-Deploy 'promoted source record altered' 'HOLD_NAS_LOCAL_VERIFICATION_MISSING'
  [IO.File]::WriteAllBytes($lmp, $origLmp)

  # Local production verified for different code than the candidate (consistent records, different bytes).
  $mainLocal = Join-Path $localSnap 'source\api\main.py'; $origMain = [IO.File]::ReadAllBytes($mainLocal); $origSha = [IO.File]::ReadAllBytes((Join-Path $localSnap 'manifests\source-manifest.sha256'))
  [IO.File]::WriteAllBytes($mainLocal, $origMain + [Text.Encoding]::UTF8.GetBytes("`n# verified locally but not shipped`n"))
  $newSha = Update-ManifestEntry $localSnap 'source/api/main.py'
  $p = Get-Content -LiteralPath $pointer -Raw | ConvertFrom-Json
  $p.sourceManifestSha256 = $newSha; $p | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $pointer -Encoding UTF8
  Invoke-Deploy 'candidate code differs from locally verified code' 'HOLD_NAS_CODE_NOT_LOCALLY_VERIFIED' 'differs source/api/main.py'

  $text = [Text.Encoding]::UTF8.GetString($origMain)
  $eol = if ($text.Contains("`r`n")) { $text.Replace("`r`n", "`n") } else { $text.Replace("`n", "`r`n") }
  [IO.File]::WriteAllBytes($mainLocal, [Text.Encoding]::UTF8.GetBytes($eol))
  $newSha = Update-ManifestEntry $localSnap 'source/api/main.py'
  $p = Get-Content -LiteralPath $pointer -Raw | ConvertFrom-Json
  $p.sourceManifestSha256 = $newSha; $p | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $pointer -Encoding UTF8
  Invoke-Deploy 'EOL-only difference is still not locally verified' 'HOLD_NAS_CODE_NOT_LOCALLY_VERIFIED' '(EOL only)'
  [IO.File]::WriteAllBytes($mainLocal, $origMain); [IO.File]::WriteAllBytes($lmp, $origLmp)
  [IO.File]::WriteAllBytes((Join-Path $localSnap 'manifests\source-manifest.sha256'), $origSha); [IO.File]::WriteAllBytes($pointer, $origPointer)

  $nip = Join-Path $nasSnap 'manifests\candidate-identity.json'; $origNip = [IO.File]::ReadAllBytes($nip)
  $ni = Get-Content -LiteralPath $nip -Raw | ConvertFrom-Json
  foreach ($n in @($ni.policyAssets.PSObject.Properties.Name)) {
    if ($ni.policyAssets.$n -is [string]) { $ni.policyAssets.$n = $localGuideSha } else { $ni.policyAssets.$n.sha256 = $localGuideSha }
  }
  $ni | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $nip -Encoding UTF8
  $nasGuideAbs = Join-Path $nasSnap $guideRel.Replace('/', '\'); $origNasGuide = [IO.File]::ReadAllBytes($nasGuideAbs)
  Copy-Item -LiteralPath (Join-Path $localSnap $guideRel.Replace('/', '\')) -Destination $nasGuideAbs -Force
  Invoke-Deploy 'unapproved policy (11/3 guide) candidate' 'HOLD_NAS_POLICY_ASSET_UNAPPROVED'
  [IO.File]::WriteAllBytes($nip, $origNip); [IO.File]::WriteAllBytes($nasGuideAbs, $origNasGuide)

  Invoke-Deploy 'restored records: allowed again' 'HOLD_NAS_BASELINE_UNCONFIRMED' 'Local verification: CODE MATCH'

  # --- Block 1: compare tool without NAS evidence never reports MATCH
  $cmpScript = Join-Path $T 'scripts\analytics_compare_local_nas.ps1'
  $j1 = Join-Path $T 'cmp1.json'
  $o1 = & pwsh -NoProfile -ExecutionPolicy Bypass -File $cmpScript -RepoRoot $T -NasHost 127.0.0.1 -OutJson $j1 2>&1 | Out-String
  $r1 = if (Test-Path -LiteralPath $j1) { Get-Content -LiteralPath $j1 -Raw | ConvertFrom-Json } else { $null }
  Add-Result 'compare: NAS unreachable -> UNKNOWN' 'UNKNOWN x4' ($r1 -and $r1.code -eq 'UNKNOWN' -and $r1.policy -eq 'UNKNOWN' -and $r1.image -eq 'UNKNOWN' -and $r1.overall -eq 'UNKNOWN' -and $r1.local.codeFingerprint -eq $idLocal.Fingerprint) $(if ($r1) { "$($r1.code)/$($r1.policy)/$($r1.image)/$($r1.overall)" } else { ($o1 -split "`n" | Select-Object -Last 3) -join ' ' })
  $p = Get-Content -LiteralPath $pointer -Raw | ConvertFrom-Json
  $p.status = 'CANDIDATE_ONLY'; $p | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $pointer -Encoding UTF8
  $j2 = Join-Path $T 'cmp2.json'
  $null = & pwsh -NoProfile -ExecutionPolicy Bypass -File $cmpScript -RepoRoot $T -NasHost 127.0.0.1 -OutJson $j2 2>&1 | Out-String
  $r2 = if (Test-Path -LiteralPath $j2) { Get-Content -LiteralPath $j2 -Raw | ConvertFrom-Json } else { $null }
  Add-Result 'compare: local verification missing -> code UNKNOWN' 'UNKNOWN' ($r2 -and $r2.code -eq 'UNKNOWN' -and -not $r2.local.codeFingerprint -and $r2.local.codeNote -match 'HOLD_NAS_LOCAL_VERIFICATION_MISSING') $(if ($r2) { $r2.local.codeNote.Substring(0, [Math]::Min(60, $r2.local.codeNote.Length)) } else { '' })
  [IO.File]::WriteAllBytes($pointer, $origPointer)
} finally {
  Remove-Item -LiteralPath $T -Recurse -Force -ErrorAction SilentlyContinue
}

Add-Result 'runtime locks, pointer and local containers unchanged' 'same' ((Get-RuntimeState) -eq $runtimeBefore) ''
$runtimeCandAfter = (Get-TreeState (Join-Path $RuntimeRoot "releases\_candidates\$LocalCandidate")) + (Get-TreeState (Join-Path $RuntimeRoot "releases\_candidates\$NasCandidate"))
Add-Result 'runtime release snapshots unchanged' 'same' ($runtimeCandAfter -eq $runtimeCandBefore) "$LocalCandidate, $NasCandidate"

$results | Format-Table -AutoSize -Wrap Case, Expect, Pass, Evidence | Out-String -Width 220 | Write-Host
$failed = @($results | Where-Object { -not $_.Pass })
Write-Host ("RESULT: {0}/{1} PASS" -f ($results.Count - $failed.Count), $results.Count)
if ($failed.Count -gt 0) { exit 1 }
