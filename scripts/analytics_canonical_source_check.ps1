<#
.SYNOPSIS
  Canonical 소스·NAS 정책 자산 검사 함수 (dot-source 전용)

.DESCRIPTION
  - 배포/동기화 입력 커밋이 governance/ANALYTICS_CANONICAL_SOURCE_V1.json 의 공식 브랜치 계보인지 확인한다.
  - Candidate source 가 그 커밋의 api/web 바이트와 같은지 확인한다(선언된 정책 자산만 예외).
  - NAS Candidate 의 공식 가이드가 NAS 승인 버전인지 snapshot·이미지 양쪽에서 확인한다.
  - NAS 로 보내면 안 되는 경로(env·lock·기준 포인터·NAS compose·데이터)를 한 곳에서 정의한다.
  - 프로그램 코드 지문(가이드·빌드 기록 제외)과 로컬 검증·승격·실행 기록을 확인한다(NAS 배포 전 CODE MATCH + LOCAL VERIFIED).
#>

$script:CanonicalSourceRecordRel = 'governance\ANALYTICS_CANONICAL_SOURCE_V1.json'
$script:GuideRelPath = 'api/review_reply_knowledge_sources/official_usage_guide_v2.json'
$script:ImageGuidePath = '/app/review_reply_knowledge_sources/official_usage_guide_v2.json'

# Runtime state, credentials and NAS-owned data. Never sent to NAS by a code sync.
$script:NasProtectedPathPatterns = @(
  '^\.git(/|$)', '^\.github/', '^\.cursor/',
  '^docker/env\.', '(^|/)env\.[^/]*\.local$', '(^|/)\.env', '^env\.web\.local$',
  '^docker/[^/]*\.lock$', '^docker/[^/]*\.lock\.', '^docker/\.deploy-analytics-nas\.lock',
  '^docker/analytics\.nas\.master[^/]*\.yml$',
  '^governance/CURRENT_PRODUCTION_BASELINE\.json$',
  '^(releases|data|calibration|artifacts|docker_images|_debug|_backups[^/]*)/',
  '\.(tar|zip|7z|iso)$'
)

function Get-Sha256Hex([string] $Path) {
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Test-NasProtectedPath([string] $RelativePath) {
  $p = $RelativePath.Replace('\', '/').TrimStart('/')
  foreach ($pat in $script:NasProtectedPathPatterns) { if ($p -match $pat) { return $true } }
  return $false
}

function Get-CanonicalSourceRecord([string] $RepoRoot) {
  $path = Join-Path $RepoRoot $script:CanonicalSourceRecordRel
  if (-not (Test-Path -LiteralPath $path)) { throw "HOLD_CANONICAL_RECORD_MISSING: $path" }
  $rec = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
  if (-not $rec.canonical -or -not [string]$rec.canonical.branch) { throw "HOLD_CANONICAL_RECORD_INVALID: canonical.branch missing ($path)" }
  return $rec
}

function Invoke-Git([string] $RepoRoot, [string[]] $GitArgs) {
  $out = & git -C $RepoRoot @GitArgs 2>$null
  return @{ ExitCode = $LASTEXITCODE; Output = (($out | Out-String).Trim()) }
}

function Assert-CommitInCanonical([string] $RepoRoot, [string] $Commit) {
  if ($Commit -notmatch '^[0-9a-f]{40}$') { throw "BLOCKED_NON_CANONICAL_SOURCE: a full 40-character commit id is required (got '$Commit')" }
  $branch = [string](Get-CanonicalSourceRecord $RepoRoot).canonical.branch
  $tip = Invoke-Git $RepoRoot @('rev-parse', '--verify', '--quiet', "refs/heads/$branch")
  if ($tip.ExitCode -ne 0 -or -not $tip.Output) { throw "HOLD_CANONICAL_BRANCH_MISSING: refs/heads/$branch" }
  $obj = Invoke-Git $RepoRoot @('cat-file', '-t', $Commit)
  if ($obj.ExitCode -ne 0 -or $obj.Output -ne 'commit') { throw "BLOCKED_NON_CANONICAL_SOURCE: unknown commit $Commit" }
  $null = & git -C $RepoRoot merge-base --is-ancestor $Commit $tip.Output 2>$null
  if ($LASTEXITCODE -ne 0) { throw "BLOCKED_NON_CANONICAL_SOURCE: $Commit is not on $branch" }
  return @{ Branch = $branch; Tip = $tip.Output; Commit = $Commit }
}

# Exports <Commit> (core.autocrlf=false, so .gitattributes decides line endings) into a new temp folder.
function Export-CommitTree([string] $RepoRoot, [string] $Commit, [string[]] $Paths) {
  $dir = Join-Path ([IO.Path]::GetTempPath()) ('canon_export_' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $dir | Out-Null
  # zip, not tar: Windows tar.exe cannot extract the UTF-8 (Korean) paths under docs/.
  $zipPath = Join-Path $dir '_export.zip'
  $gitArgs = @('-c', 'core.autocrlf=false', 'archive', '--format=zip', '-0', '-o', $zipPath, $Commit) + $Paths
  $null = & git -C $RepoRoot @gitArgs 2>$null
  if ($LASTEXITCODE -ne 0) { Remove-Item -LiteralPath $dir -Recurse -Force; throw "HOLD_CANONICAL_EXPORT_FAILED: git archive $Commit" }
  $root = Join-Path $dir 'tree'
  try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($zipPath, $root)
  } catch {
    Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
    throw "HOLD_CANONICAL_EXPORT_FAILED: extract $Commit ($($_.Exception.Message))"
  }
  Remove-Item -LiteralPath $zipPath -Force
  return @{ Dir = $dir; Root = $root }
}

function Get-TreeHashes([string] $Root) {
  $map = @{}
  $prefix = (Resolve-Path -LiteralPath $Root).Path.TrimEnd('\') + '\'
  foreach ($f in (Get-ChildItem -LiteralPath $Root -Recurse -File -Force)) {
    $map[$f.FullName.Substring($prefix.Length).Replace('\', '/')] = Get-Sha256Hex $f.FullName
  }
  return $map
}

# Only the official guide may be swapped, and only for a guide version recorded in guideReleases.versions.
function Assert-PolicyAssetsAllowed([string] $RepoRoot, [hashtable] $PolicyAssets) {
  if (-not $PolicyAssets -or $PolicyAssets.Count -eq 0) { return }
  $versions = (Get-CanonicalSourceRecord $RepoRoot).guideReleases.versions
  foreach ($k in @($PolicyAssets.Keys)) {
    if ($k -ne $script:GuideRelPath) { throw "BLOCKED_POLICY_ASSET_NOT_ALLOWED: $k is not a swappable policy asset (only $script:GuideRelPath)" }
    $sha = ([string]$PolicyAssets[$k]).ToLowerInvariant()
    if (-not $sha -or -not $versions.PSObject.Properties[$sha]) { throw "BLOCKED_POLICY_ASSET_NOT_ALLOWED: $k sha256 '$sha' is not a recorded guide release" }
  }
}

# PolicyAssets: @{ '<relative path>' = '<sha256>' } declared in candidate-identity.json policyAssets.
function Assert-CandidateSourceMatchesCommit([string] $RepoRoot, [string] $SnapshotRoot, [string] $Commit, [hashtable] $PolicyAssets) {
  Assert-PolicyAssetsAllowed $RepoRoot $PolicyAssets
  $source = Join-Path $SnapshotRoot 'source'
  if (-not (Test-Path -LiteralPath $source)) { throw "BLOCKED_CANDIDATE_SOURCE_NOT_CANONICAL: missing $source" }
  $export = Export-CommitTree $RepoRoot $Commit @('api', 'web')
  try {
    $want = Get-TreeHashes $export.Root
    $have = Get-TreeHashes $source
    $problems = New-Object System.Collections.Generic.List[string]
    foreach ($k in $want.Keys) {
      if (-not $have.ContainsKey($k)) { $problems.Add("missing $k"); continue }
      if ($have[$k] -eq $want[$k]) { continue }
      if ($PolicyAssets -and $PolicyAssets.ContainsKey($k) -and $have[$k] -eq ([string]$PolicyAssets[$k]).ToLowerInvariant()) { continue }
      $problems.Add("differs $k")
    }
    foreach ($k in $have.Keys) { if (-not $want.ContainsKey($k)) { $problems.Add("extra $k") } }
    if ($problems.Count -gt 0) {
      $head = ($problems | Select-Object -First 5) -join '; '
      throw ("BLOCKED_CANDIDATE_SOURCE_NOT_CANONICAL: {0} file(s) differ from {1}: {2}" -f $problems.Count, $Commit.Substring(0, 12), $head)
    }
    return @{ Files = $want.Count; Commit = $Commit }
  } finally {
    Remove-Item -LiteralPath $export.Dir -Recurse -Force -ErrorAction SilentlyContinue
  }
}

# The NAS compose that a deploy uploads must be the one recorded in the candidate's source commit.
function Assert-FileMatchesCommit([string] $RepoRoot, [string] $Commit, [string] $RelativePath, [string] $LocalPath, [string] $Code) {
  $blob = Invoke-Git $RepoRoot @('rev-parse', '--verify', '--quiet', "${Commit}:$RelativePath")
  if ($blob.ExitCode -ne 0 -or -not $blob.Output) { throw "${Code}: $RelativePath not in $Commit" }
  $local = Invoke-Git $RepoRoot @('hash-object', "--path=$RelativePath", $LocalPath)
  if ($local.ExitCode -ne 0 -or $local.Output -ne $blob.Output) {
    throw ("{0}: {1} differs from {2} (local {3}, commit {4})" -f $Code, $RelativePath, $Commit.Substring(0, 12), $local.Output, $blob.Output)
  }
}

function Get-ApprovedGuideSha([string] $RepoRoot, [string] $Environment) {
  $rec = Get-CanonicalSourceRecord $RepoRoot
  $applied = $rec.guideReleases.applied.PSObject.Properties[$Environment]
  if (-not $applied -or -not [string]$applied.Value.sha256) { throw "HOLD_POLICY_ASSET_RECORD_MISSING: guideReleases.applied.$Environment" }
  $sha = ([string]$applied.Value.sha256).ToLowerInvariant()
  $ver = $rec.guideReleases.versions.PSObject.Properties[$sha]
  if (-not $ver) { throw "HOLD_POLICY_ASSET_RECORD_MISSING: guideReleases.versions.$sha" }
  $copy = Join-Path $RepoRoot ([string]$ver.Value.copy)
  if (-not (Test-Path -LiteralPath $copy) -or (Get-Sha256Hex $copy) -ne $sha) { throw "HOLD_POLICY_ASSET_RECORD_MISSING: tracked copy for $sha" }
  return $sha
}

# Snapshot file, candidate declaration and the built api image must all carry the NAS approved guide.
function Assert-NasPolicyAssets([string] $RepoRoot, [string] $SnapshotRoot, [hashtable] $PolicyAssets, [string] $ApiImage) {
  $approved = Get-ApprovedGuideSha $RepoRoot 'nas'
  $declared = if ($PolicyAssets -and $PolicyAssets.ContainsKey($script:GuideRelPath)) { ([string]$PolicyAssets[$script:GuideRelPath]).ToLowerInvariant() } else { '' }
  if (-not $declared) { throw "HOLD_NAS_POLICY_ASSET_UNDECLARED: candidate-identity.json policyAssets must name $script:GuideRelPath" }
  if ($declared -ne $approved) { throw "HOLD_NAS_POLICY_ASSET_UNAPPROVED: declared guide $declared, NAS approved guide $approved" }
  $file = Join-Path (Join-Path $SnapshotRoot 'source') $script:GuideRelPath
  if (-not (Test-Path -LiteralPath $file) -or (Get-Sha256Hex $file) -ne $approved) {
    throw "HOLD_NAS_POLICY_ASSET_UNAPPROVED: snapshot guide is not the NAS approved guide $approved"
  }
  $line = (& docker run --rm --network none --entrypoint sha256sum $ApiImage $script:ImageGuidePath 2>$null | Out-String).Trim()
  if ($LASTEXITCODE -ne 0 -or $line -notmatch '^([0-9a-f]{64})\s') { throw "HOLD_NAS_POLICY_ASSET_IMAGE_UNREADABLE: $ApiImage $script:ImageGuidePath" }
  if ($Matches[1] -ne $approved) { throw ("HOLD_NAS_POLICY_ASSET_IMAGE_MISMATCH: {0} guide {1}, NAS approved guide {2}" -f $ApiImage, $Matches[1], $approved) }
  return $approved
}

# Program code of a release snapshot = every build input under docker/ and source/, except the declared policy asset
# (the official guide). manifests/ holds build records only. Bytes are compared as-is, so an EOL-only edit is a change.
$script:CodeScopePattern = '^(docker|source)/'
$script:CodeExcludedPaths = @('source/' + $script:GuideRelPath)

function Get-SnapshotCodeIdentity([string] $SnapshotRoot) {
  $manifestPath = Join-Path $SnapshotRoot 'manifests\source-manifest.json'
  $shaPath = Join-Path $SnapshotRoot 'manifests\source-manifest.sha256'
  if (-not (Test-Path -LiteralPath $manifestPath) -or -not (Test-Path -LiteralPath $shaPath)) { throw "CODE_IDENTITY_UNAVAILABLE: source manifest missing in $SnapshotRoot" }
  if ((Get-Sha256Hex $manifestPath) -ne ((Get-Content -LiteralPath $shaPath -Raw) + '').Trim().ToLowerInvariant()) {
    throw "CODE_IDENTITY_UNAVAILABLE: source manifest does not match its .sha256 in $SnapshotRoot"
  }
  $listed = @{}
  foreach ($f in (Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json).files) {
    $p = ([string]$f.relativePath).Replace('\', '/')
    if ($p -match $script:CodeScopePattern) { $listed[$p] = ([string]$f.sha256).ToLowerInvariant() }
  }
  $onDisk = @{}
  $prefix = (Resolve-Path -LiteralPath $SnapshotRoot).Path.TrimEnd('\') + '\'
  foreach ($dir in @('docker', 'source')) {
    $d = Join-Path $SnapshotRoot $dir
    if (-not (Test-Path -LiteralPath $d)) { continue }
    foreach ($f in (Get-ChildItem -LiteralPath $d -Recurse -File -Force)) { $onDisk[$f.FullName.Substring($prefix.Length).Replace('\', '/')] = Get-Sha256Hex $f.FullName }
  }
  $problems = New-Object System.Collections.Generic.List[string]
  foreach ($k in $listed.Keys) {
    if (-not $onDisk.ContainsKey($k)) { $problems.Add("missing $k") } elseif ($onDisk[$k] -ne $listed[$k]) { $problems.Add("differs from manifest $k") }
  }
  foreach ($k in $onDisk.Keys) { if (-not $listed.ContainsKey($k)) { $problems.Add("not in manifest $k") } }
  if ($listed.Count -eq 0) { $problems.Add('no docker/ or source/ entries') }
  if ($problems.Count -gt 0) {
    throw ("CODE_IDENTITY_UNAVAILABLE: {0} snapshot file(s) do not match the manifest in {1}: {2}" -f $problems.Count, $SnapshotRoot, (($problems | Select-Object -First 5) -join '; '))
  }
  $files = @{}
  foreach ($k in $listed.Keys) { if ($script:CodeExcludedPaths -notcontains $k) { $files[$k] = $listed[$k] } }
  $lines = [string]::Join('', ($files.Keys | Sort-Object -CaseSensitive | ForEach-Object { "$_`t$($files[$_])`n" }))
  $sha = [Security.Cryptography.SHA256]::Create()
  try { $fp = ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($lines)))).Replace('-', '').ToLowerInvariant() } finally { $sha.Dispose() }
  return @{ Fingerprint = $fp; Files = $files; FileCount = $files.Count; Excluded = @($script:CodeExcludedPaths | Where-Object { $listed.ContainsKey($_) }); SnapshotRoot = $SnapshotRoot }
}

function Test-EolOnlyDifference([string] $PathA, [string] $PathB) {
  if (-not (Test-Path -LiteralPath $PathA) -or -not (Test-Path -LiteralPath $PathB)) { return $false }
  $a = [Text.Encoding]::Latin1.GetString([IO.File]::ReadAllBytes($PathA)).Replace("`r`n", "`n")
  $b = [Text.Encoding]::Latin1.GetString([IO.File]::ReadAllBytes($PathB)).Replace("`r`n", "`n")
  return ($a -ceq $b)
}

# A file whose only change is CRLF/LF is still reported as a difference; EolOnly just labels it.
function Compare-SnapshotCode($A, $B) {
  $diffs = New-Object System.Collections.Generic.List[object]
  foreach ($k in ($A.Files.Keys | Sort-Object -CaseSensitive)) {
    if (-not $B.Files.ContainsKey($k)) { $diffs.Add([pscustomobject]@{ Path = $k; Kind = 'only_first'; EolOnly = $false }); continue }
    if ($A.Files[$k] -eq $B.Files[$k]) { continue }
    $eol = Test-EolOnlyDifference (Join-Path $A.SnapshotRoot $k) (Join-Path $B.SnapshotRoot $k)
    $diffs.Add([pscustomobject]@{ Path = $k; Kind = 'differs'; EolOnly = $eol })
  }
  foreach ($k in ($B.Files.Keys | Sort-Object -CaseSensitive)) { if (-not $A.Files.ContainsKey($k)) { $diffs.Add([pscustomobject]@{ Path = $k; Kind = 'only_second'; EolOnly = $false }) } }
  return @{ Match = ($diffs.Count -eq 0 -and $A.Fingerprint -eq $B.Fingerprint); Differences = $diffs }
}

function Get-JsonText($Object, [string] $Name) {
  if ($null -eq $Object) { return '' }
  $p = $Object.PSObject.Properties[$Name]
  if (-not $p -or $null -eq $p.Value) { return '' }
  if ($p.Value -is [datetime]) { return $p.Value.ToString('yyyy-MM-ddTHH:mm:ss') }
  return [string]$p.Value
}

# Local production that went through build -> verify -> promote -> baseline freeze and is the one running now.
function Get-LocalVerifiedRelease([string] $RepoRoot) {
  $code = 'HOLD_NAS_LOCAL_VERIFICATION_MISSING'
  $pointer = Join-Path $RepoRoot 'governance\CURRENT_PRODUCTION_BASELINE.json'
  if (-not (Test-Path -LiteralPath $pointer)) { throw "${code}: $pointer missing" }
  $raw = Get-Content -LiteralPath $pointer -Raw -Encoding UTF8 | ConvertFrom-Json
  $gov = @{}
  foreach ($n in @('status', 'runtimeTag', 'frozenAt', 'sourceSnapshot', 'sourceManifest', 'sourceManifestSha256', 'apiImageDigest', 'webImageDigest')) { $gov[$n] = Get-JsonText $raw $n }
  $tag = $gov.runtimeTag
  if ($gov.status -ne 'CANONICAL_PRODUCTION_BASELINE' -or $tag -notmatch '^analytics_[0-9]{8}_[0-9]{6}$' -or -not $gov.frozenAt -or -not $gov.sourceSnapshot -or -not $gov.sourceManifest) {
    throw "${code}: CURRENT_PRODUCTION_BASELINE is not a frozen promotion record (status/runtimeTag/frozenAt)"
  }
  $lock = Join-Path $RepoRoot 'docker\analytics.master.lock'
  $lockTag = if (Test-Path -LiteralPath $lock) { ((Get-Content -LiteralPath $lock | Where-Object { $_ -match '^\s*ANALYTICS_IMAGE_TAG\s*=' } | Select-Object -First 1) -split '=', 2)[1] } else { '' }
  if ("$lockTag".Trim() -ne $tag) { throw "${code}: master lock tag '$("$lockTag".Trim())' differs from promoted baseline $tag" }
  $snap = Join-Path $RepoRoot $gov.sourceSnapshot
  $manifest = Join-Path $RepoRoot $gov.sourceManifest
  if (-not (Test-Path -LiteralPath $manifest) -or (Get-Sha256Hex $manifest) -ne $gov.sourceManifestSha256.ToLowerInvariant()) {
    throw "${code}: promoted source manifest missing or hash differs ($manifest)"
  }
  $builtPath = Join-Path $snap 'manifests\build-output-identity.json'
  $built = if (Test-Path -LiteralPath $builtPath) { Get-Content -LiteralPath $builtPath -Raw -Encoding UTF8 | ConvertFrom-Json } else { $null }
  if ((Get-JsonText $built 'candidateTag') -ne $tag) { throw "${code}: build record of $snap does not name $tag" }
  foreach ($s in @(@('api', $gov.apiImageDigest), @('web', $gov.webImageDigest))) {
    $id = ((& docker image inspect --format '{{.Id}}' "analytics-analytics-$($s[0]):$tag" 2>$null) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $s[1] -or $id -ne $s[1]) { throw "${code}: local image analytics-analytics-$($s[0]):$tag is not the promoted digest" }
    $run = ((& docker inspect --format '{{.Image}} {{.State.Running}}' "analytics-master-$($s[0])" 2>$null) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $run -ne "$($s[1]) true") { throw "${code}: analytics-master-$($s[0]) is not running the promoted image $tag" }
  }
  try { $identity = Get-SnapshotCodeIdentity $snap } catch { throw "${code}: $($_.Exception.Message)" }
  return @{ RuntimeTag = $tag; SnapshotRoot = $snap; FrozenAt = $gov.frozenAt; ApiImageDigest = $gov.apiImageDigest; WebImageDigest = $gov.webImageDigest; Code = $identity }
}

# NAS may only receive program code that is the code of the verified, promoted and running local production.
function Assert-NasCandidateLocallyVerified([string] $RepoRoot, [string] $CandidateSnapshotRoot) {
  $local = Get-LocalVerifiedRelease $RepoRoot
  try { $cand = Get-SnapshotCodeIdentity $CandidateSnapshotRoot } catch { throw "HOLD_NAS_CODE_NOT_LOCALLY_VERIFIED: candidate code identity unavailable ($($_.Exception.Message))" }
  $cmp = Compare-SnapshotCode $local.Code $cand
  if (-not $cmp.Match) {
    $head = ($cmp.Differences | Select-Object -First 5 | ForEach-Object { "$($_.Kind) $($_.Path)$(if ($_.EolOnly) { ' (EOL only)' })" }) -join '; '
    throw ("HOLD_NAS_CODE_NOT_LOCALLY_VERIFIED: {0} program file(s) differ from local production {1}: {2}" -f $cmp.Differences.Count, $local.RuntimeTag, $head)
  }
  return @{ Local = $local; Candidate = $cand }
}

function ConvertTo-PolicyAssetMap($Identity) {
  $map = @{}
  $pa = $Identity.PSObject.Properties['policyAssets']
  if ($pa -and $pa.Value) {
    foreach ($p in $pa.Value.PSObject.Properties) {
      $sha = if ($p.Value -is [string]) { [string]$p.Value } else { [string]$p.Value.sha256 }
      $map[$p.Name.Replace('\', '/')] = $sha
    }
  }
  return $map
}
