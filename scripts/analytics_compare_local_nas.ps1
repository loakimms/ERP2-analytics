<#
.SYNOPSIS
  로컬 운영과 NAS 운영의 프로그램 코드·정책 가이드·실행 이미지 비교 (읽기 전용)

.DESCRIPTION
  - CODE  : 실행 중인 이미지가 어느 릴리스 스냅샷에서 빌드됐는지 증명한 뒤, 그 스냅샷의 프로그램 코드 지문을 비교한다.
            제외: 공식 가이드 파일(정책 자산)과 manifests/ 빌드 기록. 줄바꿈만 다른 파일도 차이로 본다.
  - POLICY: 실행 중인 api 컨테이너 안의 공식 가이드 SHA-256 을 비교한다(NAS 가이드가 이미지 내장인지 읽기 전용 연결 파일인지 함께 표시).
  - IMAGE : 실행 중인 api/web 이미지의 내용 층(RootFS layers)을 비교한다(Docker 엔진이 달라도 같은 값).
  - 근거를 확인하지 못하면 MATCH 로 추정하지 않고 UNKNOWN 으로 표시한다. DB 데이터 동일성은 비교하지 않는다.
  - 로컬은 docker 읽기 명령만, NAS 는 SSH 읽기 명령만 사용한다. 운영 서비스·lock·NAS 파일을 바꾸지 않는다.

.EXAMPLE
  pwsh -NoProfile -File .\scripts\analytics_compare_local_nas.ps1
#>
param(
  [string] $RepoRoot = '',
  [string] $NasHost = '192.168.0.50',
  [string] $NasUser = 'admin2',
  [string] $NasPath = '/volume1/projects/ERP2-Dev/ERP2-analytics',
  # 비교 결과를 JSON 으로 남길 경로(선택)
  [string] $OutJson = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path (Split-Path -Parent $PSCommandPath) 'analytics_canonical_source_check.ps1')
. (Join-Path (Split-Path -Parent $PSCommandPath) 'analytics_nas_image_release.ps1')

if (-not $RepoRoot) { $RepoRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..')).Path }
$guideImagePath = '/app/review_reply_knowledge_sources/official_usage_guide_v2.json'

function Get-LocalContainer([string] $Name) {
  $o = @{ Name = $Name; Tag = ''; ImageId = ''; Running = $false; Layers = @() }
  $line = ((& docker inspect --format '{{.Config.Image}}|{{.Image}}|{{.State.Running}}' $Name 2>$null) | Out-String).Trim()
  if ($LASTEXITCODE -ne 0 -or -not $line) { return $o }
  $p = $line -split '\|'
  $o.Tag = ($p[0] -split ':', 2)[-1]; $o.ImageId = $p[1]; $o.Running = ($p[2] -eq 'true')
  $o.Layers = @(Get-LocalImageLayers $o.ImageId)
  return $o
}
function Get-LocalImageLayers([string] $Image) {
  if (-not $Image) { return @() }
  $j = ((& docker image inspect --format '{{json .RootFS.Layers}}' $Image 2>$null) | Out-String).Trim()
  if ($LASTEXITCODE -ne 0 -or -not $j) { return @() }
  return @($j | ConvertFrom-Json)
}
function Get-GuideLabel([string] $Sha) {
  if (-not $Sha) { return '' }
  try { $v = (Get-CanonicalSourceRecord $RepoRoot).guideReleases.versions.PSObject.Properties[$Sha] } catch { return '' }
  if ($v) { return [string]$v.Value.basis }
  return '(guideReleases 미기록 버전)'
}
function Test-SameList($A, $B) { return (@($A).Count -gt 0 -and @($A).Count -eq @($B).Count -and ((@($A) -join ',') -eq (@($B) -join ','))) }

# --- local
$local = @{ Api = Get-LocalContainer 'analytics-master-api'; Web = Get-LocalContainer 'analytics-master-web'; Guide = ''; Code = $null; CodeNote = ''; Release = '' }
if ($local.Api.Running) {
  $g = ((& docker exec analytics-master-api sha256sum $guideImagePath 2>$null) | Out-String).Trim()
  if ($LASTEXITCODE -eq 0 -and $g -match '^([0-9a-f]{64})\s') { $local.Guide = $Matches[1] }
}
try {
  $rel = Get-LocalVerifiedRelease $RepoRoot
  $local.Code = $rel.Code; $local.Release = $rel.RuntimeTag
  $local.CodeNote = "promoted $($rel.FrozenAt), snapshot $(Split-Path -Leaf $rel.SnapshotRoot)"
} catch { $local.CodeNote = $_.Exception.Message }

# --- NAS (read-only)
$nas = @{ Reachable = $false; Lock = ''; Api = @{ Tag = ''; ImageId = ''; Running = $false; Layers = @() }; Web = @{ Tag = ''; ImageId = ''; Running = $false; Layers = @() }; Guide = ''; GuideMount = ''; Code = $null; CodeNote = '' }
$remote = @'
D=/usr/local/bin/docker
P='__NAS_PATH__'
echo "LOCK=$(grep -m1 '^ANALYTICS_IMAGE_TAG=' "$P/docker/analytics.nas.master.lock" 2>/dev/null | cut -d= -f2)"
for s in api web; do
  echo "CT_$s=$($D inspect -f '{{.Config.Image}}|{{.Image}}|{{.State.Running}}' analytics-nas-$s 2>/dev/null)"
  id=$($D inspect -f '{{.Image}}' analytics-nas-$s 2>/dev/null)
  if [ -n "$id" ]; then echo "LAYERS_$s=$($D image inspect -f '{{json .RootFS.Layers}}' "$id" 2>/dev/null)"; fi
done
echo "GUIDE=$($D exec analytics-nas-api sha256sum /app/review_reply_knowledge_sources/official_usage_guide_v2.json 2>/dev/null | cut -c1-64)"
echo "GUIDEMNT=$($D inspect -f '{{range .Mounts}}{{if eq .Destination "/app/review_reply_knowledge_sources/official_usage_guide_v2.json"}}{{.Type}} rw={{.RW}}{{end}}{{end}}' analytics-nas-api 2>/dev/null)"
echo END
'@
$remote = ($remote.Replace('__NAS_PATH__', $NasPath)) -replace "`r", ''
$sshOpts = @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=NUL', '-o', 'GlobalKnownHostsFile=NUL', '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=10')
$keyPath = Join-Path $env:USERPROFILE '.ssh\erp2_nas'
if (Test-Path -LiteralPath $keyPath) { $sshOpts = @('-i', $keyPath) + $sshOpts }
$out = @(($remote | & ssh.exe @sshOpts "${NasUser}@${NasHost}" 'sh -s' 2>$null) | ForEach-Object { "$_".TrimEnd("`r") })
if ($out -contains 'END') {
  $nas.Reachable = $true
  foreach ($l in $out) {
    if ($l -match '^LOCK=(.*)$') { $nas.Lock = $Matches[1].Trim() }
    elseif ($l -match '^CT_(api|web)=(.+)$') {
      $p = $Matches[2] -split '\|'; $t = if ($Matches[1] -eq 'api') { $nas.Api } else { $nas.Web }
      if ($p.Count -ge 3) { $t.Tag = ($p[0] -split ':', 2)[-1]; $t.ImageId = $p[1]; $t.Running = ($p[2] -eq 'true') }
    }
    elseif ($l -match '^LAYERS_(api|web)=(\[.*\])$') { $t = if ($Matches[1] -eq 'api') { $nas.Api } else { $nas.Web }; $t.Layers = @($Matches[2] | ConvertFrom-Json) }
    elseif ($l -match '^GUIDE=([0-9a-f]{64})$') { $nas.Guide = $Matches[1] }
    elseif ($l -match '^GUIDEMNT=(.*)$') { $nas.GuideMount = $Matches[1].Trim() }
  }
}
# The NAS runs a build of the release snapshot whose build record names its tag only if its image layers equal that build output.
if (-not $nas.Reachable) { $nas.CodeNote = "NAS 연결 실패 ($NasHost)" }
elseif (-not $nas.Api.Running -or -not $nas.Web.Running -or $nas.Api.Tag -ne $nas.Lock -or $nas.Web.Tag -ne $nas.Lock) { $nas.CodeNote = "NAS 컨테이너 태그가 NAS lock($($nas.Lock))과 다르거나 실행 중이 아님" }
else {
  $snap = Find-ReleaseSnapshotByTag $RepoRoot $nas.Lock
  $builtPath = if ($snap) { Join-Path $snap 'manifests\build-output-identity.json' } else { '' }
  if (-not $snap) { $nas.CodeNote = "NAS 실행 태그 $($nas.Lock)의 빌드 기록을 가진 릴리스 스냅샷이 없음(또는 여러 개)" }
  else {
    $built = Get-Content -LiteralPath $builtPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $apiOk = Test-SameList (Get-LocalImageLayers (Get-JsonText $built 'apiImageDigest')) $nas.Api.Layers
    $webOk = Test-SameList (Get-LocalImageLayers (Get-JsonText $built 'webImageDigest')) $nas.Web.Layers
    if ((Get-JsonText $built 'candidateTag') -ne $nas.Lock -or -not $apiOk -or -not $webOk) { $nas.CodeNote = "NAS 실행 이미지가 $($nas.Lock) 빌드 기록과 같다는 것을 증명하지 못함" }
    else {
      try { $nas.Code = Get-SnapshotCodeIdentity $snap; $nas.CodeNote = "snapshot $(Split-Path -Leaf $snap), image layers = build record" } catch { $nas.CodeNote = $_.Exception.Message }
    }
  }
}

# --- verdicts
$diffs = @()
if ($local.Code -and $nas.Code) {
  $cmp = Compare-SnapshotCode $local.Code $nas.Code
  $code = if ($cmp.Match) { 'MATCH' } else { 'MISMATCH' }
  $diffs = $cmp.Differences.ToArray()
} else { $code = 'UNKNOWN' }
$policy = if ($local.Guide -and $nas.Guide) { if ($local.Guide -eq $nas.Guide) { 'MATCH' } else { 'DIFFERENT' } } else { 'UNKNOWN' }
$imgKnown = (@($local.Api.Layers).Count -gt 0 -and @($local.Web.Layers).Count -gt 0 -and @($nas.Api.Layers).Count -gt 0 -and @($nas.Web.Layers).Count -gt 0)
$image = if ($imgKnown) { if ((Test-SameList $local.Api.Layers $nas.Api.Layers) -and (Test-SameList $local.Web.Layers $nas.Web.Layers)) { 'MATCH' } else { 'DIFFERENT' } } else { 'UNKNOWN' }
$all = @($code, $policy, $image)
$full = if (@($all | Where-Object { $_ -ne 'MATCH' }).Count -eq 0) { 'FULL MATCH' } elseif ($all -contains 'MISMATCH' -or $all -contains 'DIFFERENT') { 'NOT FULL MATCH' } else { 'UNKNOWN' }

function Short([string] $s, [int] $n = 16) { if (-not $s) { return '-' }; $s = $s -replace '^sha256:', ''; return $s.Substring(0, [Math]::Min($n, $s.Length)) }
function LayerDiff($A, $B) { if (@($A).Count -eq 0 -or @($B).Count -eq 0) { return '-' }; $same = 0; for ($i = 0; $i -lt [Math]::Min(@($A).Count, @($B).Count); $i++) { if ($A[$i] -eq $B[$i]) { $same++ } else { break } }; return "$same/$([Math]::Max(@($A).Count, @($B).Count)) 층 일치" }

Write-Host ''
Write-Host '=== 로컬 운영 ↔ NAS 운영 비교 (읽기 전용, DB 데이터는 비교 대상 아님) ==='
Write-Host ("로컬: 실행 태그 api={0} web={1}, 승격 기준 {2}" -f $local.Api.Tag, $local.Web.Tag, $(if ($local.Release) { $local.Release } else { '-' }))
Write-Host ("NAS : lock {0}, 실행 태그 api={1} web={2}, 연결 {3}" -f $(if ($nas.Lock) { $nas.Lock } else { '-' }), $nas.Api.Tag, $nas.Web.Tag, $(if ($nas.Reachable) { 'OK' } else { '실패' }))
Write-Host ''
Write-Host ("[CODE   {0}] 프로그램 코드 지문 로컬 {1} / NAS {2} (파일 {3} / {4}, 제외: {5}, manifests/)" -f $code, (Short $(if ($local.Code) { $local.Code.Fingerprint })), (Short $(if ($nas.Code) { $nas.Code.Fingerprint })), $(if ($local.Code) { $local.Code.FileCount } else { '-' }), $(if ($nas.Code) { $nas.Code.FileCount } else { '-' }), ($script:CodeExcludedPaths -join ', '))
Write-Host ("               로컬 근거: {0}" -f $local.CodeNote)
Write-Host ("               NAS 근거 : {0}" -f $nas.CodeNote)
foreach ($d in ($diffs | Select-Object -First 20)) { Write-Host ("               차이 {0} {1}{2}" -f $d.Kind, $d.Path, $(if ($d.EolOnly) { ' (줄바꿈만 다름)' } else { '' })) }
Write-Host ("[POLICY {0}] 공식 가이드 로컬 {1} {2} / NAS {3} {4}" -f $policy, (Short $local.Guide), (Get-GuideLabel $local.Guide), (Short $nas.Guide), (Get-GuideLabel $nas.Guide))
Write-Host ("               NAS 가이드 적용 방식: {0}" -f $(if (-not $nas.Reachable) { '-' } elseif ($nas.GuideMount -eq 'bind rw=false') { 'NAS 승인 파일 읽기 전용 연결' } elseif ($nas.GuideMount) { "연결 이상($($nas.GuideMount))" } else { '이미지 내장 파일' }))
Write-Host ("[IMAGE  {0}] api {1}, web {2} (로컬 api {3} web {4} / NAS api {5} web {6})" -f $image, (LayerDiff $local.Api.Layers $nas.Api.Layers), (LayerDiff $local.Web.Layers $nas.Web.Layers), (Short $local.Api.ImageId 12), (Short $local.Web.ImageId 12), (Short $nas.Api.ImageId 12), (Short $nas.Web.ImageId 12))
Write-Host ("[종합   {0}]" -f $full)

if ($OutJson) {
  $result = [ordered]@{
    comparedAt = (Get-Date).ToString('s'); code = $code; policy = $policy; image = $image; overall = $full
    local = [ordered]@{ runtimeTag = $local.Release; apiTag = $local.Api.Tag; webTag = $local.Web.Tag; codeFingerprint = $(if ($local.Code) { $local.Code.Fingerprint } else { '' }); codeFiles = $(if ($local.Code) { $local.Code.FileCount } else { 0 }); codeNote = $local.CodeNote; guideSha256 = $local.Guide; apiLayers = @($local.Api.Layers); webLayers = @($local.Web.Layers) }
    nas = [ordered]@{ reachable = $nas.Reachable; lockTag = $nas.Lock; apiTag = $nas.Api.Tag; webTag = $nas.Web.Tag; codeFingerprint = $(if ($nas.Code) { $nas.Code.Fingerprint } else { '' }); codeFiles = $(if ($nas.Code) { $nas.Code.FileCount } else { 0 }); codeNote = $nas.CodeNote; guideSha256 = $nas.Guide; guideMount = $nas.GuideMount; apiLayers = @($nas.Api.Layers); webLayers = @($nas.Web.Layers) }
    codeExcluded = @($script:CodeExcludedPaths + 'manifests/'); codeDifferences = @($diffs | ForEach-Object { [ordered]@{ path = $_.Path; kind = $_.Kind; eolOnly = $_.EolOnly } })
  }
  [IO.File]::WriteAllText($OutJson, ($result | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
}
