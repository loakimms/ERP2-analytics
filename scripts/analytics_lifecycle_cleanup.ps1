<#
.SYNOPSIS
  Analytics 릴리스 산출물(이미지·이미지 tar·lock 사본) 보존 정책 정리. 기본은 DryRun(목록만).

.DESCRIPTION
  대상은 analytics-analytics-web / analytics-analytics-api 의 analytics_YYYYMMDD_HHMMSS 태그,
  analytics_images_*.tar, 태그 포함 lock/compose 사본뿐이다. 다른 프로젝트 이미지·볼륨·컨테이너는 보지 않는다.
  전역 prune 을 쓰지 않고, -Apply 일 때만 이름/경로를 하나씩 지정해 지운다(강제 삭제 없음).

  보호(삭제 안 함):
    - docker\*.lock 의 ANALYTICS_IMAGE_TAG (master/candidate/nas/local)
    - governance\CURRENT_PRODUCTION_BASELINE.json, governance\nas_image_transitions\*.json,
      governance\RESOURCE_REGISTRY.json 에 적힌 analytics_ 태그
    - 컨테이너(실행 중·중지 포함)가 쓰는 이미지 태그
    - 운영(master) 태그 포함 최근 -KeepGenerations 세대
    - -MinAgeDays 이내 태그, -ProtectTag 로 받은 태그(NAS 실행 태그 등)
    - 같은 저장소의 다른 작업 폴더(git worktree)와 -ReferenceRoot 폴더의 lock·기준 기록·관리대장·이미지 tar 이름

.EXAMPLE
  pwsh -NoProfile -File .\scripts\analytics_lifecycle_cleanup.ps1 -ProtectTag analytics_20261206_010528
  pwsh -NoProfile -File .\scripts\analytics_lifecycle_cleanup.ps1 -ProtectTag analytics_20261206_010528 -Apply
#>
param(
  [string] $RepoRoot = '',
  [switch] $Apply,
  [int] $KeepGenerations = 3,
  [int] $MinAgeDays = 10,
  [int] $KeepTarsPerRoot = 3,
  [int] $KeepLockCopies = 30,
  [string[]] $ProtectTag = @(),
  [string[]] $TarRoot = @(),
  [string[]] $ReferenceRoot = @(),
  [switch] $NoWorktreeReferences,
  [string] $OutJson = '',
  # Test fixtures: when set, docker is never called and image deletion is refused.
  [string] $ImageListFixture = '',
  [string] $ContainerImageFixture = '',
  [datetime] $Now = (Get-Date)
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$tagPattern = 'analytics_\d{8}_\d{6}'
$imageRepos = @('analytics-analytics-web', 'analytics-analytics-api')

if (-not $RepoRoot) { $RepoRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..')).Path }
$RepoRoot = [IO.Path]::GetFullPath($RepoRoot).TrimEnd('\')
if ($TarRoot.Count -eq 0) { $TarRoot = @($RepoRoot, (Join-Path $RepoRoot '_backups\nas_image_tars')) }
$fixtureMode = [bool]($ImageListFixture -or $ContainerImageFixture)

function Get-TagsInText([string] $Text) { return @([regex]::Matches($Text, $tagPattern) | ForEach-Object { $_.Value }) }

function Get-TagTime([string] $Tag) {
  $m = [regex]::Match($Tag, 'analytics_(\d{8}_\d{6})')
  if (-not $m.Success) { return $null }
  return [datetime]::ParseExact($m.Groups[1].Value, 'yyyyMMdd_HHmmss', [Globalization.CultureInfo]::InvariantCulture)
}

function Read-LockImageTag([string] $Path) {
  if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return '' }
  $line = Get-Content -LiteralPath $Path -Encoding UTF8 | Where-Object { $_ -match '^\s*ANALYTICS_IMAGE_TAG\s*=' } | Select-Object -First 1
  if (-not $line) { return '' }
  return (($line -split '=', 2)[1]).Trim()
}

# --- protected tags
$protect = @{}
function Add-Protect([string] $Tag, [string] $Why) {
  if (-not $Tag -or $Tag -notmatch "^$tagPattern$") { return }
  if (-not $protect.ContainsKey($Tag)) { $protect[$Tag] = New-Object System.Collections.Generic.List[string] }
  if (-not $protect[$Tag].Contains($Why)) { $protect[$Tag].Add($Why) }
}

$masterTag = Read-LockImageTag (Join-Path $RepoRoot 'docker\analytics.master.lock')
if (-not $masterTag) { throw ('HOLD_CLEANUP_MASTER_LOCK_MISSING: ' + (Join-Path $RepoRoot 'docker\analytics.master.lock')) }
foreach ($lock in @('analytics.master.lock', 'analytics.candidate.lock', 'analytics.nas.master.lock', 'analytics.nas.candidate.lock', 'analytics.local.lock')) {
  Add-Protect (Read-LockImageTag (Join-Path $RepoRoot ('docker\' + $lock))) ('lock:' + $lock)
}
$recordFiles = @(Join-Path $RepoRoot 'governance\CURRENT_PRODUCTION_BASELINE.json'; Join-Path $RepoRoot 'governance\RESOURCE_REGISTRY.json')
$transitionDir = Join-Path $RepoRoot 'governance\nas_image_transitions'
if (Test-Path -LiteralPath $transitionDir) { $recordFiles += @(Get-ChildItem -LiteralPath $transitionDir -Filter *.json -File | ForEach-Object FullName) }
foreach ($f in $recordFiles) {
  if (Test-Path -LiteralPath $f -PathType Leaf) { foreach ($t in (Get-TagsInText (Get-Content -LiteralPath $f -Raw -Encoding UTF8))) { Add-Protect $t ('record:' + (Split-Path -Leaf $f)) } }
}
foreach ($t in $ProtectTag) { Add-Protect $t 'param:ProtectTag' }

# Other folders of the same repository (worktrees, recovery copies) may reference images through their own
# locks, baseline records or image tar files; those references are protected too.
$refRoots = @($ReferenceRoot)
if (-not $NoWorktreeReferences -and -not $fixtureMode) {
  $wt = @(& git -C $RepoRoot worktree list --porcelain 2>$null | Where-Object { $_ -like 'worktree *' } | ForEach-Object { $_.Substring(9).Replace('/', '\') })
  $refRoots += $wt
}
foreach ($ref in ($refRoots | Where-Object { $_ } | Sort-Object -Unique)) {
  if (-not (Test-Path -LiteralPath $ref -PathType Container)) { continue }
  $label = 'ref:' + (Split-Path -Leaf $ref)
  foreach ($lock in @('analytics.master.lock', 'analytics.candidate.lock', 'analytics.nas.master.lock', 'analytics.nas.candidate.lock', 'analytics.local.lock')) {
    Add-Protect (Read-LockImageTag (Join-Path $ref ('docker\' + $lock))) ($label + ':' + $lock)
  }
  foreach ($f in @((Join-Path $ref 'governance\CURRENT_PRODUCTION_BASELINE.json'), (Join-Path $ref 'governance\RESOURCE_REGISTRY.json'))) {
    if (Test-Path -LiteralPath $f -PathType Leaf) { foreach ($t in (Get-TagsInText (Get-Content -LiteralPath $f -Raw -Encoding UTF8))) { Add-Protect $t ($label + ':' + (Split-Path -Leaf $f)) } }
  }
  foreach ($dir in @($ref, (Join-Path $ref '_backups\nas_image_tars'))) {
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
    foreach ($tar in (Get-ChildItem -LiteralPath $dir -Filter 'analytics_images_*.tar' -File)) { foreach ($t in (Get-TagsInText $tar.Name)) { Add-Protect $t ($label + ':tar') } }
  }
}

# --- image inventory
if ($ImageListFixture) {
  $images = @(Get-Content -LiteralPath $ImageListFixture -Raw -Encoding UTF8 | ConvertFrom-Json)
} elseif ($fixtureMode) {
  $images = @()
} else {
  $images = @(& docker image ls --format '{{json .}}' | ForEach-Object { $_ | ConvertFrom-Json } | Where-Object { $imageRepos -contains $_.Repository })
  if ($LASTEXITCODE -ne 0) { throw 'HOLD_CLEANUP_DOCKER_UNAVAILABLE: docker image ls failed' }
}
$images = @($images | Where-Object { ($imageRepos -contains $_.Repository) -and ($_.Tag -match "^$tagPattern$") })

if ($ContainerImageFixture) {
  $containerImages = @(Get-Content -LiteralPath $ContainerImageFixture -Encoding UTF8)
} elseif ($fixtureMode) {
  $containerImages = @()
} else {
  $containerImages = @(& docker ps -a --format '{{.Image}}')
  if ($LASTEXITCODE -ne 0) { throw 'HOLD_CLEANUP_DOCKER_UNAVAILABLE: docker ps failed' }
}
foreach ($ci in $containerImages) { foreach ($t in (Get-TagsInText ([string]$ci))) { Add-Protect $t 'container' } }

$allTags = @($images | ForEach-Object Tag | Sort-Object -Unique -Descending)
$generationTags = @($allTags | Where-Object { $_ -le $masterTag } | Select-Object -First $KeepGenerations)
foreach ($t in $generationTags) { Add-Protect $t ('generation:last' + $KeepGenerations) }
foreach ($t in $allTags) {
  $tt = Get-TagTime $t
  if ($null -ne $tt -and $tt -gt $Now.AddDays(-$MinAgeDays)) { Add-Protect $t ('age:<' + $MinAgeDays + 'd') }
}

# --- plan
$plan = New-Object System.Collections.Generic.List[object]
foreach ($img in ($images | Sort-Object Tag, Repository)) {
  $ref = $img.Repository + ':' + $img.Tag
  if ($protect.ContainsKey($img.Tag)) { $plan.Add([pscustomobject]@{ Kind = 'image'; Target = $ref; Action = 'KEEP'; Reason = ($protect[$img.Tag] -join ',') }) }
  else { $plan.Add([pscustomobject]@{ Kind = 'image'; Target = $ref; Action = 'DELETE'; Reason = 'outside retention' }) }
}

foreach ($root in ($TarRoot | Sort-Object -Unique)) {
  if (-not (Test-Path -LiteralPath $root -PathType Container)) { continue }
  $tars = @(Get-ChildItem -LiteralPath $root -Filter 'analytics_images_*.tar' -File | Sort-Object LastWriteTime -Descending)
  $i = 0
  foreach ($tar in $tars) {
    $i++
    $tags = @(Get-TagsInText $tar.Name)
    $tag = if ($tags.Count -gt 0) { $tags[0] } else { '' }
    if ($tag -and $protect.ContainsKey($tag)) { $plan.Add([pscustomobject]@{ Kind = 'tar'; Target = $tar.FullName; Action = 'KEEP'; Reason = ($protect[$tag] -join ',') }) }
    elseif ($i -le $KeepTarsPerRoot) { $plan.Add([pscustomobject]@{ Kind = 'tar'; Target = $tar.FullName; Action = 'KEEP'; Reason = ('newest' + $KeepTarsPerRoot) }) }
    elseif (-not $tag) { $plan.Add([pscustomobject]@{ Kind = 'tar'; Target = $tar.FullName; Action = 'KEEP'; Reason = 'HOLD: tag not recognized' }) }
    else { $plan.Add([pscustomobject]@{ Kind = 'tar'; Target = $tar.FullName; Action = 'DELETE'; Reason = 'outside retention' }) }
  }
}

$copyDirs = @((Join-Path $RepoRoot 'docker'), (Join-Path $RepoRoot '_backups\candidate_locks'), (Join-Path $RepoRoot '_backups\nas_compose_archive'))
$copyGroups = @{}
foreach ($dir in $copyDirs) {
  if (-not (Test-Path -LiteralPath $dir -PathType Container)) { continue }
  foreach ($f in (Get-ChildItem -LiteralPath $dir -File)) {
    $m = [regex]::Match($f.Name, ('^(analytics\.[a-z.]+)\.(' + $tagPattern + ')\.(lock|yml)$'))
    if (-not $m.Success) { continue }
    $group = $m.Groups[1].Value + '.' + $m.Groups[3].Value
    if (-not $copyGroups.ContainsKey($group)) { $copyGroups[$group] = New-Object System.Collections.Generic.List[object] }
    $copyGroups[$group].Add([pscustomobject]@{ File = $f; Tag = $m.Groups[2].Value })
  }
}
foreach ($group in ($copyGroups.Keys | Sort-Object)) {
  $i = 0
  foreach ($c in ($copyGroups[$group] | Sort-Object Tag -Descending)) {
    $i++
    if ($protect.ContainsKey($c.Tag)) { $plan.Add([pscustomobject]@{ Kind = 'copy'; Target = $c.File.FullName; Action = 'KEEP'; Reason = ($protect[$c.Tag] -join ',') }) }
    elseif ($i -le $KeepLockCopies) { $plan.Add([pscustomobject]@{ Kind = 'copy'; Target = $c.File.FullName; Action = 'KEEP'; Reason = ('newest' + $KeepLockCopies) }) }
    else { $plan.Add([pscustomobject]@{ Kind = 'copy'; Target = $c.File.FullName; Action = 'DELETE'; Reason = 'outside retention' }) }
  }
}

# --- apply
$results = New-Object System.Collections.Generic.List[object]
if ($Apply) {
  foreach ($p in ($plan | Where-Object Action -eq 'DELETE')) {
    try {
      if ($p.Kind -eq 'image') {
        if ($fixtureMode) { throw 'image deletion is disabled in fixture mode' }
        & docker image rm $p.Target | Out-Null
        if ($LASTEXITCODE -ne 0) { throw ('docker image rm exit=' + $LASTEXITCODE) }
      } else {
        Remove-Item -LiteralPath $p.Target
      }
      $results.Add([pscustomobject]@{ Target = $p.Target; Result = 'DELETED' })
    } catch {
      $results.Add([pscustomobject]@{ Target = $p.Target; Result = ('FAILED: ' + $_.Exception.Message) })
    }
  }
}

$summary = [ordered]@{
  decision = if ($Apply) { 'CLEANUP_APPLIED' } else { 'DRYRUN_PLAN_ONLY' }
  repoRoot = $RepoRoot
  masterTag = $masterTag
  protectedTags = @($protect.Keys | Sort-Object)
  counts = [ordered]@{
    imageKeep = @($plan | Where-Object { $_.Kind -eq 'image' -and $_.Action -eq 'KEEP' }).Count
    imageDelete = @($plan | Where-Object { $_.Kind -eq 'image' -and $_.Action -eq 'DELETE' }).Count
    tarKeep = @($plan | Where-Object { $_.Kind -eq 'tar' -and $_.Action -eq 'KEEP' }).Count
    tarDelete = @($plan | Where-Object { $_.Kind -eq 'tar' -and $_.Action -eq 'DELETE' }).Count
    copyKeep = @($plan | Where-Object { $_.Kind -eq 'copy' -and $_.Action -eq 'KEEP' }).Count
    copyDelete = @($plan | Where-Object { $_.Kind -eq 'copy' -and $_.Action -eq 'DELETE' }).Count
    applyFailed = @($results | Where-Object { $_.Result -like 'FAILED*' }).Count
  }
  plan = $plan
  applyResults = $results
}
if ($OutJson) { $summary | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $OutJson -Encoding UTF8 }
Write-Host ($summary.decision + ' ' + ($summary.counts | ConvertTo-Json -Compress))
if ($summary.counts.applyFailed -gt 0) { exit 2 }
