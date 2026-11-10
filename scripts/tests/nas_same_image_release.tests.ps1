<#
.SYNOPSIS
  NAS 동일 이미지 배포(-LocalRelease) 보호 검증

.DESCRIPTION
  기본 실행은 NAS에 접속하지 않는다. 로컬 Docker, 임시 폴더, 시험용 이미지 태그(시험 후 삭제)만 쓴다.
  - 계약: NAS 가이드 연결 구문·경로, 릴리스 순서(Forward-only)와 1회용 전환 기록, 롤백 단계(이미지+lock+compose)
  - docker save 파일: 설정 지문·층·플랫폼 = 로컬 이미지, 같은 태그 다른 내용·누락·여분 차단
  - 전송 파일: 가짜 scp/ssh 로 Send-FileViaSshBinary 를 실행해 지문 불일치 차단 확인
  - 로컬 리허설 compose(network none, sleep): 가이드 파일 누락·폴더·미승인 지문 차단, 읽기 전용 연결, 연결 누락 시
    이미지 안 11/3 가이드 사용 차단, 실패 후 이전 이미지·lock·compose 동시 복원
  - 배포 입구: -LocalRelease -VerifyOnly (NAS 주소 127.0.0.1, 실제 NAS 접속·쓰기 없음)
  -NasRehearsal: 실제 NAS Docker/Compose 에서 임시 폴더와 격리 컨테이너(network none, 포트 없음)로 가이드 연결 동작과
    이미지 식별자 종류를 확인하고 모두 지운다. NAS 운영 컨테이너·lock·compose·DB·프로젝트 폴더는 건드리지 않는다.
#>
param(
  [string] $RuntimeRoot = 'D:\dev\ERP2-analytics',
  [string] $LocalSnapshot = 'analytics_20261107_122021',
  [string] $LocalTag = 'analytics_20261107_123750',
  [string] $NasTag = 'analytics_20261109_111605',
  [string] $BashExe = 'C:\Program Files\Git\bin\bash.exe',
  [switch] $NasRehearsal,
  [string] $NasHost = '192.168.0.50',
  [string] $NasUser = 'admin2',
  [string] $NasRehearsalParent = '/tmp'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$branchRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..\..')).Path
$gitCommon = (& git -C $branchRoot rev-parse --path-format=absolute --git-common-dir).Trim()
$branch = (& git -C $branchRoot rev-parse --abbrev-ref HEAD).Trim()
$branchHead = (& git -C $branchRoot rev-parse HEAD).Trim()
$null = & git -C $branchRoot merge-base --is-ancestor $branchHead canonical/main 2>$null
$headOnCanonical = ($LASTEXITCODE -eq 0)
$results = New-Object System.Collections.Generic.List[object]

. (Join-Path $branchRoot 'scripts\analytics_canonical_source_check.ps1')
. (Join-Path $branchRoot 'scripts\analytics_nas_image_release.ps1')

function Add-Result([string] $Case, [bool] $Pass, [string] $Evidence) {
  $script:results.Add([pscustomobject]@{ Case = $Case; Pass = $Pass; Evidence = $Evidence })
}
function Expect-Throw([string] $Case, [scriptblock] $Block, [string] $Code) {
  try { $null = & $Block; Add-Result $Case $false 'no error' }
  catch { $m = $_.Exception.Message; Add-Result $Case ($m -match [regex]::Escape($Code)) ($m.Substring(0, [Math]::Min(160, $m.Length))) }
}
function Expect-Ok([string] $Case, [scriptblock] $Block, [scriptblock] $Check) {
  try { $r = & $Block; Add-Result $Case ([bool](& $Check $r)) "$(if ($r -is [string]) { $r } elseif ($r -and $r.PSObject.Properties['Kind']) { $r.Kind } else { 'ok' })" }
  catch { Add-Result $Case $false $_.Exception.Message }
}
function Get-TreeState([string] $Root) {
  $prefix = $Root.TrimEnd('\') + '\'
  return (Get-ChildItem -LiteralPath $Root -Recurse -File -Force | Sort-Object FullName | ForEach-Object {
      $_.FullName.Substring($prefix.Length) + '=' + (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash }) -join "`n"
}
function ConvertTo-MsysPath([string] $Path) { return '/' + $Path.Substring(0, 1).ToLowerInvariant() + $Path.Substring(2).Replace('\', '/') }
function Set-RecordBranch([string] $Root, [string] $Name) {
  $p = Join-Path $Root 'governance\ANALYTICS_CANONICAL_SOURCE_V1.json'
  $rec = Get-Content -LiteralPath $p -Raw | ConvertFrom-Json
  $rec.canonical.branch = $Name
  $rec | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $p -Encoding UTF8
}

$env:MSYS_NO_PATHCONV = '1'
$bashRun = {
  param([string] $Command)
  $o = ((Format-RemoteShellScript $Command) | & $BashExe -s 2>&1) | Out-String
  @{ Exit = $LASTEXITCODE; Out = $o }
}

$rec = Get-CanonicalSourceRecord $branchRoot
$nasGuideSha = [string]$rec.guideReleases.applied.nas.sha256
$localGuideSha = [string]$rec.guideReleases.applied.local.sha256
$nasGuideCopy = Join-Path $branchRoot ([string]$rec.guideReleases.versions.$nasGuideSha.copy)
$localGuideCopy = Join-Path $branchRoot ([string]$rec.guideReleases.versions.$localGuideSha.copy)
$branchComposePath = Join-Path $branchRoot 'docker\analytics.nas.master.yml'
$branchCompose = Get-Content -LiteralPath $branchComposePath -Raw
$runtimeStatusBefore = (& git -C $RuntimeRoot status --porcelain -uall | Out-String)

$T = Join-Path ([IO.Path]::GetTempPath()) ('nas_same_image_' + [guid]::NewGuid().ToString('N').Substring(0, 12))
New-Item -ItemType Directory -Path $T | Out-Null
$testTags = New-Object System.Collections.Generic.List[string]
$rehearsalProject = 'erp2rehearsal' + [guid]::NewGuid().ToString('N').Substring(0, 8)
try {
  # ============ 1. contract: guide mount syntax and path ============
  $spec = Get-NasGuideMountSpec $branchCompose
  Add-Result 'compose: api mounts the NAS guide (bind, read-only, no host path creation)' ($spec.Present -and $spec.Service -eq 'analytics-api' -and $spec.Source -eq '../policy/official_usage_guide_v2.json') "$($spec.Service) $($spec.Source)"
  $resolved = Resolve-NasGuideSource '/volume1/projects/ERP2-Dev/ERP2-analytics' $spec.Source
  Add-Result 'compose: guide source resolves under the NAS project root' ($resolved -eq '/volume1/projects/ERP2-Dev/ERP2-analytics/policy/official_usage_guide_v2.json') $resolved
  $oldCompose = (& git -C $branchRoot show 'b7fb4db449832f3b9b71a422cefdd074d15e1916:docker/analytics.nas.master.yml' | Out-String)
  Add-Result 'compose before this change: no guide mount' (-not (Get-NasGuideMountSpec $oldCompose).Present) 'b7fb4db'
  Expect-Throw 'compose: writable guide mount refused' { Get-NasGuideMountSpec ($branchCompose -replace 'read_only: true', 'read_only: false') } 'HOLD_NAS_GUIDE_MOUNT_INVALID'
  Expect-Throw 'compose: host path creation refused' { Get-NasGuideMountSpec ($branchCompose -replace 'create_host_path: false', 'create_host_path: true') } 'HOLD_NAS_GUIDE_MOUNT_INVALID'
  $dup = $branchCompose -replace '(?s)(\s+- type: bind\r?\n\s+source: \.\./policy/official_usage_guide_v2\.json.*?create_host_path: false)', '$1$1'
  Expect-Throw 'compose: two guide mounts refused' { Get-NasGuideMountSpec $dup } 'HOLD_NAS_GUIDE_MOUNT_INVALID'

  # ============ 2. contract: release order and the single-use transition ============
  $R = Join-Path $T 'root'
  New-Item -ItemType Directory -Force -Path (Join-Path $R 'releases\_candidates'), (Join-Path $R 'governance\nas_image_transitions') | Out-Null
  $candDir = Join-Path $R 'releases\_candidates'
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot "releases\_candidates\$LocalSnapshot") -Destination (Join-Path $candDir $LocalSnapshot) -Recurse
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot "releases\_candidates\$NasTag") -Destination (Join-Path $candDir $NasTag) -Recurse
  $targetCode = Get-SnapshotCodeIdentity (Join-Path $candDir $LocalSnapshot)
  # A newer NAS release whose program code differs (one api file changed, manifest re-sealed).
  $newerTag = 'analytics_20261110_000001'
  $newer = Join-Path $candDir $newerTag
  Copy-Item -LiteralPath (Join-Path $candDir $NasTag) -Destination $newer -Recurse
  $mf = Join-Path $newer 'source\api\main.py'
  [IO.File]::AppendAllText($mf, "`n# newer NAS code`n")
  $man = Get-Content -LiteralPath (Join-Path $newer 'manifests\source-manifest.json') -Raw | ConvertFrom-Json
  foreach ($f in $man.files) { if ([string]$f.relativePath -eq 'source/api/main.py') { $f.sha256 = (Get-FileHash -LiteralPath $mf -Algorithm SHA256).Hash.ToLowerInvariant() } }
  $man | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $newer 'manifests\source-manifest.json') -Encoding UTF8
  (Get-FileHash -LiteralPath (Join-Path $newer 'manifests\source-manifest.json') -Algorithm SHA256).Hash.ToLowerInvariant() | Set-Content -LiteralPath (Join-Path $newer 'manifests\source-manifest.sha256') -NoNewline
  $b = Get-Content -LiteralPath (Join-Path $newer 'manifests\build-output-identity.json') -Raw | ConvertFrom-Json
  $b.candidateTag = $newerTag
  $b | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $newer 'manifests\build-output-identity.json') -Encoding UTF8

  function Write-Transition([string] $From, [string] $To, [string] $Fp, [string[]] $Drop = @(), [hashtable] $Set = @{}) {
    $o = [ordered]@{ fromTag = $From; toTag = $To; codeFingerprint = $Fp; reason = 'test'; approvalEvidence = 'test: owner deploy instruction' }
    foreach ($d in $Drop) { $o.Remove($d) }
    foreach ($k in $Set.Keys) { $o[$k] = $Set[$k] }
    $o | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $R "governance\nas_image_transitions\${From}__$To.json") -Encoding UTF8
  }
  Expect-Ok 'order: newer target = forward' { Assert-NasReleaseTransition $R 'analytics_20261101_000000' $LocalTag $targetCode } { param($r) $r.Kind -eq 'FORWARD' }
  Expect-Ok 'order: same tag = nothing to deploy' { Assert-NasReleaseTransition $R $LocalTag $LocalTag $targetCode } { param($r) $r.Kind -eq 'SAME' }
  Expect-Throw 'order: older target without approval held' { Assert-NasReleaseTransition $R $NasTag $LocalTag $targetCode } 'HOLD_NAS_RELEASE_ORDER_REVERSED'
  Write-Transition $NasTag $LocalTag ('0' * 64)
  Expect-Throw 'transition: approved code differs from target' { Assert-NasReleaseTransition $R $NasTag $LocalTag $targetCode } 'HOLD_NAS_TRANSITION_RECORD_INVALID'
  Write-Transition $NasTag $LocalTag $targetCode.Fingerprint @('approvalEvidence')
  Expect-Throw 'transition: record without approval evidence' { Assert-NasReleaseTransition $R $NasTag $LocalTag $targetCode } 'HOLD_NAS_TRANSITION_RECORD_INVALID'
  Write-Transition $NasTag $LocalTag $targetCode.Fingerprint -Set @{ approvalEvidence = '   ' }
  Expect-Throw 'transition: blank approval evidence' { Assert-NasReleaseTransition $R $NasTag $LocalTag $targetCode } 'HOLD_NAS_TRANSITION_RECORD_INVALID'
  Write-Transition $NasTag $LocalTag $targetCode.Fingerprint -Set @{ status = 'DRAFT_INACTIVE' }
  Expect-Throw 'transition: record still marked as draft' { Assert-NasReleaseTransition $R $NasTag $LocalTag $targetCode } 'HOLD_NAS_TRANSITION_RECORD_INVALID'
  Write-Transition $NasTag $LocalTag $targetCode.Fingerprint
  Expect-Ok 'transition: approved, NAS code = target code' { Assert-NasReleaseTransition $R $NasTag $LocalTag $targetCode } { param($r) $r.Kind -eq 'APPROVED_TRANSITION' }
  $marker = Join-Path $R "releases\_nas_deploys\transitions-used\${NasTag}__$LocalTag.json"
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $marker) | Out-Null
  '{"usedAt":"2026-11-09T17:30:00"}' | Set-Content -LiteralPath $marker
  Expect-Throw 'transition: single use' { Assert-NasReleaseTransition $R $NasTag $LocalTag $targetCode } 'HOLD_NAS_TRANSITION_ALREADY_USED'
  Write-Transition $newerTag $LocalTag $targetCode.Fingerprint
  Expect-Throw 'transition: NAS runs different (newer) code = regression' { Assert-NasReleaseTransition $R $newerTag $LocalTag $targetCode } 'HOLD_NAS_TRANSITION_CODE_REGRESSION'
  Write-Transition 'analytics_20261111_000001' $LocalTag $targetCode.Fingerprint
  Expect-Throw 'transition: NAS release without record' { Assert-NasReleaseTransition $R 'analytics_20261111_000001' $LocalTag $targetCode } 'HOLD_NAS_TRANSITION_CODE_UNPROVEN'
  # Inactive draft of the 111605 -> 123750 transition: never read by the deploy, refused if copied without approval.
  $draftPath = Join-Path $branchRoot "governance\nas_image_transition_drafts\${NasTag}__$LocalTag.draft.json"
  if (Test-Path -LiteralPath $draftPath) {
    $draft = Get-Content -LiteralPath $draftPath -Raw -Encoding UTF8 | ConvertFrom-Json
    Add-Result 'draft: inactive, no approval evidence, no personal fields, code = target code (pwsh 7)' ($draft.status -eq 'DRAFT_INACTIVE' -and -not $draft.approvalEvidence -and -not $draft.PSObject.Properties['approvedBy'] -and -not $draft.PSObject.Properties['approvedAt'] -and $draft.codeFingerprint -eq $targetCode.Fingerprint) $draft.status
    $imgOk = $true
    foreach ($side in @(@('from', $NasTag), @('to', $LocalTag))) { foreach ($k in 'api', 'web') {
        $d = $draft.evidence.images.($side[0]).$k
        if ($d.image -ne "analytics-analytics-${k}:$($side[1])" -or (Get-LocalImageEvidence $d.image).Id -ne $d.localImageId) { $imgOk = $false } } }
    Add-Result 'draft: image ids = local images' $imgOk '4 images'
    Remove-Item -LiteralPath $marker -Force
    Remove-Item -LiteralPath (Join-Path $R "governance\nas_image_transitions\${NasTag}__$LocalTag.json") -Force
    New-Item -ItemType Directory -Force -Path (Join-Path $R 'governance\nas_image_transition_drafts') | Out-Null
    Copy-Item -LiteralPath $draftPath -Destination (Join-Path $R 'governance\nas_image_transition_drafts')
    Expect-Throw 'draft location is not read by the deploy' { Assert-NasReleaseTransition $R $NasTag $LocalTag $targetCode } 'HOLD_NAS_RELEASE_ORDER_REVERSED'
    Copy-Item -LiteralPath $draftPath -Destination (Join-Path $R "governance\nas_image_transitions\${NasTag}__$LocalTag.json")
    Expect-Throw 'draft copied to the active location without approval refused' { Assert-NasReleaseTransition $R $NasTag $LocalTag $targetCode } 'HOLD_NAS_TRANSITION_RECORD_INVALID'
  }
  Add-Result 'release record found by build tag (folder name differs)' ((Find-ReleaseSnapshotByTag (Join-Path $RuntimeRoot '.') $LocalTag) -like "*\$LocalSnapshot") $LocalSnapshot

  # ============ 3. contract: rollback steps keep image, lock and compose together ============
  $s1 = @(Get-NasRollbackSteps -NasPath '/n' -PrevTag $NasTag -Recreate $true -RestoreCompose $true | ForEach-Object Label)
  Add-Result 'rollback: lock, compose, then api/web' (($s1 -join ',') -eq 'rollback: restore lock,rollback: restore compose,rollback: api,rollback: web') ($s1 -join ',')
  $s2 = @(Get-NasRollbackSteps -NasPath '/n' -PrevTag $NasTag -Recreate $false -RestoreCompose $true | ForEach-Object Label)
  Add-Result 'rollback before recreate: files only' (($s2 -join ',') -eq 'rollback: restore lock,rollback: restore compose') ($s2 -join ',')

  # ============ 4. image archive identity (small test images) ============
  foreach ($p in @(@('erp2-sameimage-test-a:t1', 'alpine:3.20'), @('erp2-sameimage-test-b:t1', 'nginx:1.27-alpine'))) { & docker tag $p[1] $p[0]; $testTags.Add($p[0]) }
  $tar = Join-Path $T 'images.tar'
  & docker save -o $tar 'erp2-sameimage-test-a:t1' 'erp2-sameimage-test-b:t1'
  $arch = Get-DockerSaveIdentity $tar
  Expect-Ok 'archive: config digest, layers and platform = local images' { Assert-ArchiveMatchesLocalImages $arch @('erp2-sameimage-test-a:t1', 'erp2-sameimage-test-b:t1') } { param($r) $r['erp2-sameimage-test-a:t1'].ConfigDigest -match '^sha256:[0-9a-f]{64}$' }
  $exp = Assert-ArchiveMatchesLocalImages $arch @('erp2-sameimage-test-a:t1', 'erp2-sameimage-test-b:t1')
  $libPath = Join-Path $branchRoot 'scripts\analytics_nas_image_release.ps1'
  $summary = ($exp.Keys | Sort-Object | ForEach-Object { $_ + '=' + $exp[$_].ConfigDigest + '/' + @($exp[$_].Layers).Count }) -join ';'
  $ps51 = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ("& { . '$libPath'; `$a = Get-DockerSaveIdentity '$tar'; `$e = Assert-ArchiveMatchesLocalImages `$a @('erp2-sameimage-test-a:t1', 'erp2-sameimage-test-b:t1'); " +
      "(`$e.Keys | Sort-Object | ForEach-Object { `$_ + '=' + `$e[`$_].ConfigDigest + '/' + @(`$e[`$_].Layers).Count }) -join ';' }") 2>&1 | Out-String).Trim()
  Add-Result 'Windows PowerShell 5.1 reads the same image identity as pwsh 7' ($ps51 -eq $summary) ("{0} layers" -f (($summary -split ';' | ForEach-Object { ($_ -split '/')[-1] }) -join '+'))
  $la = Get-LocalImageEvidence 'erp2-sameimage-test-a:t1'
  Add-Result 'identifier kinds differ locally (Id = list digest, archive = config digest)' ($la.Id -ne $exp['erp2-sameimage-test-a:t1'].ConfigDigest) "local $($la.Id.Substring(7, 12)) / config $($exp['erp2-sameimage-test-a:t1'].ConfigDigest.Substring(7, 12))"
  Expect-Throw 'archive: unexpected extra image' { Assert-ArchiveMatchesLocalImages $arch @('erp2-sameimage-test-a:t1') } 'HOLD_NAS_IMAGE_ARCHIVE_MISMATCH'
  Expect-Throw 'archive: required image missing' { Assert-ArchiveMatchesLocalImages $arch @('erp2-sameimage-test-a:t1', 'erp2-sameimage-test-b:t1', 'erp2-sameimage-test-c:t1') } 'HOLD_NAS_IMAGE_ARCHIVE_MISMATCH'
  & docker tag 'python:3.12-alpine' 'erp2-sameimage-test-a:t1'
  Expect-Throw 'archive: old archive for a tag now holding other content (reuse regression)' { Assert-ArchiveMatchesLocalImages $arch @('erp2-sameimage-test-a:t1', 'erp2-sameimage-test-b:t1') } 'HOLD_NAS_IMAGE_ARCHIVE_MISMATCH'
  & docker tag 'alpine:3.20' 'erp2-sameimage-test-a:t1'

  # NAS identity evidence (same kind: Id = config digest, layers)
  $e = $exp['erp2-sameimage-test-a:t1']
  $ok = [pscustomobject]@{ Id = $e.ConfigDigest; Platform = $e.Platform; Layers = $e.Layers }
  $wrongId = [pscustomobject]@{ Id = ('sha256:' + ('1' * 64)); Platform = $e.Platform; Layers = $e.Layers }
  $wrongLayers = [pscustomobject]@{ Id = $e.ConfigDigest; Platform = $e.Platform; Layers = @($e.Layers + 'sha256:extra') }
  $one = @{ 'erp2-sameimage-test-a:t1' = $e }
  Expect-Ok 'NAS image: same config digest and layers' { Assert-NasImagesMatch @{ 'erp2-sameimage-test-a:t1' = $ok } $one 'HOLD_NAS_LOADED_IMAGE_MISMATCH'; 'ok' } { param($r) $r -eq 'ok' }
  Expect-Throw 'NAS image: same tag, other image (Id)' { Assert-NasImagesMatch @{ 'erp2-sameimage-test-a:t1' = $wrongId } $one 'HOLD_NAS_SAME_TAG_DIFFERENT_IMAGE' -AllowMissing } 'HOLD_NAS_SAME_TAG_DIFFERENT_IMAGE'
  Expect-Throw 'NAS image: same tag, other layers' { Assert-NasImagesMatch @{ 'erp2-sameimage-test-a:t1' = $wrongLayers } $one 'HOLD_NAS_SAME_TAG_DIFFERENT_IMAGE' -AllowMissing } 'HOLD_NAS_SAME_TAG_DIFFERENT_IMAGE'
  Expect-Ok 'NAS image: absent before load is allowed' { Assert-NasImagesMatch @{ 'erp2-sameimage-test-a:t1' = $null } $one 'HOLD_NAS_SAME_TAG_DIFFERENT_IMAGE' -AllowMissing; 'ok' } { param($r) $r -eq 'ok' }
  Expect-Throw 'NAS image: absent after load' { Assert-NasImagesMatch @{ 'erp2-sameimage-test-a:t1' = $null } $one 'HOLD_NAS_LOADED_IMAGE_MISMATCH' } 'HOLD_NAS_LOADED_IMAGE_MISMATCH'

  # ============ 5. transfer integrity (Send-FileViaSshBinary with a fake scp/ssh) ============
  $ast = [Management.Automation.Language.Parser]::ParseFile((Join-Path $branchRoot 'scripts\deploy-analytics-nas.ps1'), [ref]$null, [ref]$null)
  foreach ($fn in @('Write-Step', 'Get-FileSha256', 'Format-NativeArg', 'Send-FileViaSshBinary')) {
    $def = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $fn }, $true)
    . ([scriptblock]::Create($def.Extent.Text))
  }
  $fakeNas = Join-Path $T 'fake_nas'; New-Item -ItemType Directory -Path $fakeNas | Out-Null
  $fake = Join-Path $T 'fake_remote.ps1'
  @'
$root = $env:FAKE_NAS_ROOT
function Map([string] $p) { return (Join-Path $root ($p.TrimStart('/').Replace('/', '\'))) }
$a = @($args)
$remote = @($a | Where-Object { $_ -match '^[^\s:]+@[^\s:]+:(/.+)$' })
if ($remote.Count -gt 0) {
  $null = $remote[0] -match ':(/.+)$'; $dst = Map $Matches[1]
  $src = $a[[array]::IndexOf($a, $remote[0]) - 1]
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
  $bytes = [IO.File]::ReadAllBytes($src)
  if ($env:FAKE_CORRUPT -eq '1') { $bytes[$bytes.Length - 1] = $bytes[$bytes.Length - 1] -bxor 0xFF }
  [IO.File]::WriteAllBytes($dst, $bytes); exit 0
}
$cmd = [string]$a[-1]
$paths = @([regex]::Matches($cmd, "'([^']+)'") | ForEach-Object { $_.Groups[1].Value })
if ($cmd -match '^stat -c %s') { $f = Map $paths[0]; Write-Output (Get-Item $f).Length; Write-Output ((Get-FileHash $f -Algorithm SHA256).Hash.ToLower() + '  ' + $paths[0]); exit 0 }
if ($cmd -match 'mv -f') { Move-Item -Force (Map $paths[-2]) (Map $paths[-1]); exit 0 }
if ($cmd -match '^rm -f') { Remove-Item -Force -ErrorAction SilentlyContinue (Map $paths[0]); exit 0 }
exit 0
'@ | Set-Content -LiteralPath $fake -Encoding UTF8
  $fakeCmd = Join-Path $T 'fake.cmd'
  '@pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0fake_remote.ps1" %*' | Set-Content -LiteralPath $fakeCmd -Encoding ascii
  $env:FAKE_NAS_ROOT = $fakeNas
  $env:FAKE_CORRUPT = '0'
  Expect-Ok 'transfer: size and sha256 verified on the receiving side' { Send-FileViaSshBinary -LocalPath $tar -RemotePath '/v/docker_images/images.tar' -Label 'tar' -SshOpts @('-o', 'BatchMode=yes') -SshTarget 'u@h' -SshExe $fakeCmd -ScpExe $fakeCmd } { param($r) $r.Verified -and (Test-Path (Join-Path $fakeNas 'v\docker_images\images.tar')) -and $r.Sha256 -eq $arch.Sha256 }
  $env:FAKE_CORRUPT = '1'
  Expect-Throw 'transfer: corrupted copy refused' { Send-FileViaSshBinary -LocalPath $tar -RemotePath '/v/docker_images/images2.tar' -Label 'tar' -SshOpts @('-o', 'BatchMode=yes') -SshTarget 'u@h' -SshExe $fakeCmd -ScpExe $fakeCmd } 'Remote integrity mismatch'
  Add-Result 'transfer: corrupted copy never takes the final name' (-not (Test-Path (Join-Path $fakeNas 'v\docker_images\images2.tar'))) 'images2.tar absent'
  $env:FAKE_CORRUPT = '0'

  # ============ 6. local rehearsal: guide file, read-only mount, silent fallback, rollback unit ============
  $H = Join-Path $T 'rehearsal'
  New-Item -ItemType Directory -Force -Path (Join-Path $H 'docker') | Out-Null
  $hm = ConvertTo-MsysPath $H
  $mountLines = @(($branchCompose -replace "`r", '') -split "`n" | Where-Object { $_ -match '^\s{6}- type: bind$|^\s{8}(source|target|read_only|bind):|^\s{10}create_host_path:' })
  function New-RehearsalCompose([bool] $WithMount) {
    $vol = if ($WithMount) { "    volumes:`n" + ($mountLines -join "`n") + "`n" } else { '' }
    return ("services:`n  analytics-api:`n    image: analytics-analytics-api:`${ANALYTICS_IMAGE_TAG:?required}`n    container_name: $rehearsalProject-api`n" +
      "    entrypoint: [`"sleep`", `"900`"]`n    network_mode: none`n$vol" +
      "  analytics-web:`n    image: analytics-analytics-web:`${ANALYTICS_IMAGE_TAG:?required}`n    container_name: $rehearsalProject-web`n" +
      "    entrypoint: [`"sleep`", `"900`"]`n    network_mode: none`n")
  }
  function Set-RehearsalState([bool] $WithMount, [string] $Tag) {
    [IO.File]::WriteAllText((Join-Path $H 'docker\rehearsal.yml'), (New-RehearsalCompose $WithMount))
    [IO.File]::WriteAllText((Join-Path $H 'docker\rehearsal.lock'), "ANALYTICS_IMAGE_TAG=$Tag`n")
  }
  $up = "cd '$hm' && docker compose -p $rehearsalProject -f docker/rehearsal.yml --env-file docker/rehearsal.lock up -d --force-recreate --pull never 2>&1"
  $guidePath = Join-Path $H 'policy\official_usage_guide_v2.json'
  $guideMsys = ConvertTo-MsysPath $guidePath
  $api = "$rehearsalProject-api"
  Add-Result 'rehearsal compose carries the same guide mount' ((Get-NasGuideMountSpec (New-RehearsalCompose $true)).Present) "$($mountLines.Count) lines"

  # previous release: NAS image with its built-in NAS guide, compose without mount
  Set-RehearsalState $false $NasTag
  $r0 = & $bashRun $up
  $prevApiId = (Get-LocalImageEvidence "analytics-analytics-api:$NasTag").Id
  Expect-Ok 'rehearsal: previous release runs (built-in NAS guide)' { (Invoke-NasRun $bashRun "docker exec $api sha256sum $script:NasGuideMountTarget | cut -c1-64" 'guide') -join '' } { param($r) $r -eq $nasGuideSha }
  # deploy: keep previous lock and compose, write the new pair
  Copy-Item (Join-Path $H 'docker\rehearsal.yml') (Join-Path $H "docker\rehearsal.yml.prev-$NasTag")
  Copy-Item (Join-Path $H 'docker\rehearsal.lock') (Join-Path $H "docker\rehearsal.lock.prev-$NasTag")
  Set-RehearsalState $true $LocalTag
  Expect-Throw 'guide file missing: start refused' { Assert-NasGuideFile $bashRun $guideMsys $nasGuideSha } 'HOLD_NAS_POLICY_GUIDE_MISSING'
  $rMissing = & $bashRun $up
  $created = Test-Path -LiteralPath $guidePath
  $createdDir = $created -and (Test-Path -LiteralPath $guidePath -PathType Container)
  Add-Result 'Docker with missing source: start fails or the path is caught next' (($rMissing.Exit -ne 0) -or $createdDir) ("compose exit {0}, created {1}: {2}" -f $rMissing.Exit, $(if ($createdDir) { 'directory' } elseif ($created) { 'file' } else { 'nothing' }), (("$($rMissing.Out)" -split "`n" | Where-Object { $_ -match 'error|Error' } | Select-Object -First 1)))
  if ($createdDir) { Expect-Throw 'guide path created as a folder: refused' { Assert-NasGuideFile $bashRun $guideMsys $nasGuideSha } 'HOLD_NAS_POLICY_GUIDE_NOT_A_FILE' }
  Remove-Item -LiteralPath $guidePath -Recurse -Force -ErrorAction SilentlyContinue
  New-Item -ItemType Directory -Force -Path $guidePath | Out-Null
  Expect-Throw 'guide path is a folder: refused' { Assert-NasGuideFile $bashRun $guideMsys $nasGuideSha } 'HOLD_NAS_POLICY_GUIDE_NOT_A_FILE'
  Remove-Item -LiteralPath $guidePath -Recurse -Force
  Copy-Item -LiteralPath $localGuideCopy -Destination $guidePath
  Expect-Throw 'guide file = 11/3 local guide: refused' { Assert-NasGuideFile $bashRun $guideMsys $nasGuideSha } 'HOLD_NAS_POLICY_GUIDE_UNAPPROVED'
  $null = & $bashRun $up
  Expect-Throw 'wrong guide mounted anyway: container check refuses' { Assert-NasApiGuideMounted $bashRun 'docker' $api '' $nasGuideSha -IgnoreSourcePath } 'HOLD_NAS_CONTAINER_GUIDE_MISMATCH'
  Copy-Item -LiteralPath $nasGuideCopy -Destination $guidePath -Force
  Expect-Ok 'guide file = NAS approved guide' { Assert-NasGuideFile $bashRun $guideMsys $nasGuideSha } { param($r) $r -eq $nasGuideSha }
  $rUp = & $bashRun $up
  Expect-Ok 'local image + NAS guide: read-only bind, container reads 06061354' { Assert-NasApiGuideMounted $bashRun 'docker' $api '' $nasGuideSha -IgnoreSourcePath } { param($r) $r -eq $nasGuideSha }
  $w = & $bashRun "docker exec $api sh -c 'echo x >> $script:NasGuideMountTarget' 2>&1"
  Add-Result 'guide cannot be written from inside the container' ($w.Exit -ne 0 -and (Get-FileHash -LiteralPath $guidePath -Algorithm SHA256).Hash.ToLowerInvariant() -eq $nasGuideSha) ("exit $($w.Exit)")
  $newApiId = (Get-LocalImageEvidence "analytics-analytics-api:$LocalTag").Id
  Expect-Ok 'rehearsal: container runs the verified local image' { Assert-NasContainersRunImages $bashRun 'docker' @{ $api = 'a' } @{ a = [pscustomobject]@{ ConfigDigest = $newApiId } }; 'ok' } { param($r) $r -eq 'ok' }
  # silent fallback: same image without the mount would serve the 11/3 guide baked into the image
  [IO.File]::WriteAllText((Join-Path $H 'docker\rehearsal.yml'), (New-RehearsalCompose $false))
  $null = & $bashRun $up
  Expect-Throw 'mount missing: image guide (11/3) is not accepted' { Assert-NasApiGuideMounted $bashRun 'docker' $api '' $nasGuideSha -IgnoreSourcePath } 'HOLD_NAS_GUIDE_MOUNT_MISSING'
  # failure -> rollback: restore lock and compose, recreate on the previous image
  Set-RehearsalState $true $LocalTag
  $null = & $bashRun $up
  $steps = Get-NasRollbackSteps -NasPath $hm -PrevTag $NasTag -ComposeEnvFiles '--env-file docker/rehearsal.lock' -Recreate $true -RestoreCompose $true `
    -ProjectName $rehearsalProject -ComposeRel 'docker/rehearsal.yml' -LockRel 'docker/rehearsal.lock' -DockerCmd 'docker'
  $rbOk = $true; foreach ($s in $steps) { $x = & $bashRun $s.Command; if ($x.Exit -ne 0) { $rbOk = $false } }
  $after = (Invoke-NasRun $bashRun "docker inspect --format '{{.Image}}|{{range .Mounts}}{{.Destination}};{{end}}' $api; docker exec $api sha256sum $script:NasGuideMountTarget | cut -c1-64" 'after rollback')
  $prevCompose = [IO.File]::ReadAllText((Join-Path $H "docker\rehearsal.yml.prev-$NasTag"))
  Add-Result 'rollback: previous image, previous compose (no mount), previous lock, NAS guide' ($rbOk -and $after[0] -eq "$prevApiId|" -and $after[1] -eq $nasGuideSha -and
    [IO.File]::ReadAllText((Join-Path $H 'docker\rehearsal.yml')) -eq $prevCompose -and [IO.File]::ReadAllText((Join-Path $H 'docker\rehearsal.lock')) -eq "ANALYTICS_IMAGE_TAG=$NasTag`n") ($after -join ' / ')

  # ============ 7. deploy entry: -LocalRelease -VerifyOnly (NAS 127.0.0.1) ============
  $D = Join-Path $T 'deploy_root'
  New-Item -ItemType Directory -Force -Path (Join-Path $D 'docker'), (Join-Path $D 'releases\_candidates') | Out-Null
  Copy-Item -LiteralPath (Join-Path $branchRoot 'scripts') -Destination (Join-Path $D 'scripts') -Recurse
  Copy-Item -LiteralPath (Join-Path $branchRoot 'governance') -Destination (Join-Path $D 'governance') -Recurse
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot 'governance\CURRENT_PRODUCTION_BASELINE.json') -Destination (Join-Path $D 'governance\CURRENT_PRODUCTION_BASELINE.json') -Force
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot 'docker\analytics.master.lock') -Destination (Join-Path $D 'docker')
  Copy-Item -LiteralPath $branchComposePath -Destination (Join-Path $D 'docker\analytics.nas.master.yml')
  Copy-Item -LiteralPath (Join-Path $RuntimeRoot "releases\_candidates\$LocalSnapshot") -Destination (Join-Path $D "releases\_candidates\$LocalSnapshot") -Recurse
  if (-not $headOnCanonical) { Set-RecordBranch $D $branch }
  Add-Result 'deploy root: NAS compose lineage' $true $(if ($headOnCanonical) { 'canonical/main' } else { "$branch (test root only)" })
  $deploy = Join-Path $D 'scripts\deploy-analytics-nas.ps1'
  $la = @('-NasHost', '127.0.0.1', '-LocalRelease', '-VerifyOnly', '-NasDbBackupPath', '/volume1/backup/test.sql')
  function Invoke-Deploy([string] $Case, [string[]] $CaseArgs, [string] $Pattern, [string] $Also = '') {
    $env:GIT_DIR = $gitCommon
    try { $out = & pwsh -NoProfile -ExecutionPolicy Bypass -File $deploy @CaseArgs 2>&1 | Out-String; $code = $LASTEXITCODE } finally { Remove-Item Env:\GIT_DIR -ErrorAction SilentlyContinue }
    $ok = ($code -ne 0 -and $out -match $Pattern -and (-not $Also -or $out -match $Also))
    $first = (($out -split "`n") | Where-Object { $_ -match '(BLOCKED|HOLD|FAIL)_[A-Z_]+' } | Select-Object -First 1)
    Add-Result $Case $ok "$first".Trim()
    if (-not $ok) { Write-Host ("--- {0} (exit {1}):`n{2}" -f $Case, $code, ((($out -split "`n") | Select-Object -Last 12) -join "`n")) }
  }
  Invoke-Deploy 'deploy: -LocalRelease with -CandidateLock refused' @('-NasHost', '127.0.0.1', '-LocalRelease', '-CandidateLock', 'docker/analytics.nas.candidate.lock') 'BLOCKED_NAS_DEPLOY_MODE_CONFLICT'
  Invoke-Deploy 'deploy: verified local release reaches the NAS read' $la 'HOLD_NAS_BASELINE_UNCONFIRMED' '(?s)LOCAL VERIFIED .*NAS guide mount: /volume1/projects/ERP2-Dev/ERP2-analytics/policy/official_usage_guide_v2.json'
  [IO.File]::WriteAllText((Join-Path $D 'docker\analytics.nas.master.yml'), $oldCompose)
  Invoke-Deploy 'deploy: compose without guide mount refused' $la 'HOLD_NAS_COMPOSE_NOT_CANONICAL|HOLD_NAS_GUIDE_MOUNT_REQUIRED'
  Copy-Item -LiteralPath $branchComposePath -Destination (Join-Path $D 'docker\analytics.nas.master.yml') -Force
  $ml = Join-Path $D 'docker\analytics.master.lock'; $mlOrig = [IO.File]::ReadAllBytes($ml)
  [IO.File]::WriteAllText($ml, "ANALYTICS_IMAGE_TAG=$NasTag`n")
  Invoke-Deploy 'deploy: master lock is not the promoted local release' $la 'HOLD_NAS_LOCAL_VERIFICATION_MISSING'
  [IO.File]::WriteAllBytes($ml, $mlOrig)
  $sf = Join-Path $D "releases\_candidates\$LocalSnapshot\source\api\main.py"; $sfOrig = [IO.File]::ReadAllBytes($sf)
  [IO.File]::WriteAllBytes($sf, $sfOrig + [Text.Encoding]::UTF8.GetBytes("`n# edited after verification`n"))
  Invoke-Deploy 'deploy: release snapshot edited after verification' $la 'HOLD_NAS_LOCAL_VERIFICATION_MISSING'
  [IO.File]::WriteAllBytes($sf, $sfOrig)
  $ptr = Join-Path $D 'governance\CURRENT_PRODUCTION_BASELINE.json'; $ptrOrig = [IO.File]::ReadAllBytes($ptr)
  $pj = Get-Content -LiteralPath $ptr -Raw | ConvertFrom-Json; $pj.webImageDigest = 'sha256:' + ('2' * 64)
  $pj | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $ptr -Encoding UTF8
  Invoke-Deploy 'deploy: local image is not the promoted image' $la 'Image differs from release baseline|HOLD_NAS_LOCAL_VERIFICATION_MISSING'
  [IO.File]::WriteAllBytes($ptr, $ptrOrig)
  $env:GIT_DIR = $gitCommon
  try { $o51 = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $deploy @la 2>&1 | Out-String } finally { Remove-Item Env:\GIT_DIR -ErrorAction SilentlyContinue }
  Add-Result 'deploy: -LocalRelease under Windows PowerShell 5.1 refused (fingerprints are pwsh 7 values)' ($o51 -match 'BLOCKED_NAS_DEPLOY_REQUIRES_PWSH7') 'BLOCKED_NAS_DEPLOY_REQUIRES_PWSH7'
  Invoke-Deploy 'deploy: candidate path still requires a candidate lock' @('-NasHost', '127.0.0.1') 'BLOCKED_NAS_DEPLOY_WITHOUT_CANDIDATE'

  # ============ 8. optional: real NAS Docker/Compose rehearsal (temp folder, isolated containers, removed) ============
  if ($NasRehearsal) {
    $sshOpts = @('-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=NUL', '-o', 'GlobalKnownHostsFile=NUL', '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=15')
    $key = Join-Path $env:USERPROFILE '.ssh\erp2_nas'; if (Test-Path -LiteralPath $key) { $sshOpts = @('-i', $key) + $sshOpts }
    $nasTarget = "${NasUser}@${NasHost}"
    $nasRun = { param([string] $Command) $o = ((Format-RemoteShellScript $Command) | & ssh.exe @sshOpts $nasTarget 'sh -s' 2>&1) | Out-String; @{ Exit = $LASTEXITCODE; Out = $o } }
    $dk = '/usr/local/bin/docker'
    $def = $ast.Find({ param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'New-SshRunner' }, $true)
    . ([scriptblock]::Create($def.Extent.Text))
    $deployRun = New-SshRunner $sshOpts $nasTarget
    $ex = @((& $deployRun 'true').Exit, (& $deployRun 'false').Exit, (& $deployRun "echo ok").Out.Trim())
    Add-Result 'NAS: deploy runner returns the real exit status (0 / 1) and output' ($ex[0] -eq 0 -and $ex[1] -eq 1 -and $ex[2] -eq 'ok') ($ex -join ' / ')
    $NR = "$NasRehearsalParent/_rehearsal_same_image_" + $rehearsalProject.Substring(13)
    $liveBefore = (Invoke-NasRun $nasRun "$dk inspect --format '{{.Name}} {{.Image}} {{.State.StartedAt}}' analytics-nas-api analytics-nas-web analytics-nas-db" 'live') -join ' | '
    $dummy = "{`"rehearsal`":`"$rehearsalProject`"}`n"
    $dummySha = ([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($dummy)))).Replace('-', '').ToLowerInvariant()
    $nasCompose = ("services:`n  analytics-api:`n    image: analytics-analytics-api:`${ANALYTICS_IMAGE_TAG:?required}`n    container_name: $rehearsalProject-api`n" +
      "    entrypoint: [`"sleep`", `"900`"]`n    network_mode: none`n    volumes:`n" + ($mountLines -join "`n") + "`n")
    try {
      $null = Invoke-NasRun $nasRun ("set -e; mkdir -p '$NR/docker'; cat > '$NR/docker/rehearsal.yml' <<'EOF_COMPOSE'`n$nasCompose" + "EOF_COMPOSE`nprintf 'ANALYTICS_IMAGE_TAG=$NasTag\n' > '$NR/docker/rehearsal.lock'") 'rehearsal setup'
      $nasUp = "cd '$NR' && $dk compose -p $rehearsalProject -f docker/rehearsal.yml --env-file docker/rehearsal.lock up -d --force-recreate --pull never 2>&1; echo EXIT=`$?"
      $ng = "$NR/policy/official_usage_guide_v2.json"
      $nasApi = "$rehearsalProject-api"
      Expect-Throw 'NAS: guide file missing refused' { Assert-NasGuideFile $nasRun $ng $dummySha } 'HOLD_NAS_POLICY_GUIDE_MISSING'
      $m = (Invoke-NasRun $nasRun "$nasUp; if [ -d '$ng' ]; then echo CREATED=dir; elif [ -e '$ng' ]; then echo CREATED=file; else echo CREATED=none; fi" 'missing source up') -join ' '
      Add-Result "NAS compose $((Invoke-NasRun $nasRun "$dk compose version --short" 'ver') -join ''): missing source does not start" ($m -match 'EXIT=[1-9]' -and $m -match 'CREATED=none') ($m.Substring([Math]::Max(0, $m.Length - 220)))
      $null = Invoke-NasRun $nasRun "rm -rf '$NR/policy'; mkdir -p '$ng'" 'dir'
      Expect-Throw 'NAS: guide path is a folder refused' { Assert-NasGuideFile $nasRun $ng $dummySha } 'HOLD_NAS_POLICY_GUIDE_NOT_A_FILE'
      $null = Invoke-NasRun $nasRun "rm -rf '$NR/policy'; mkdir -p '$NR/policy' '$NR/other'; printf '%s\n' '{`"rehearsal`":`"$rehearsalProject`"}' > '$NR/other/g.json'; ln -s '$NR/other/g.json' '$ng'" 'symlink'
      Expect-Throw 'NAS: guide path is a symlink refused' { Assert-NasGuideFile $nasRun $ng $dummySha } 'HOLD_NAS_POLICY_GUIDE_NOT_A_FILE'
      $null = Invoke-NasRun $nasRun "rm -f '$ng'; cp '$NR/other/g.json' '$ng'" 'file'
      Expect-Ok 'NAS: guide file present with expected sha256' { Assert-NasGuideFile $nasRun $ng $dummySha } { param($r) $r -eq $dummySha }
      $u = (Invoke-NasRun $nasRun $nasUp 'up') -join ' '
      Expect-Ok 'NAS: read-only bind from the exact NAS path, container reads that file' { Assert-NasApiGuideMounted $nasRun $dk $nasApi $ng $dummySha } { param($r) $r -eq $dummySha }
      $w = & $nasRun "$dk exec $nasApi sh -c 'echo x >> $script:NasGuideMountTarget' 2>&1; echo EXIT=`$?"
      Add-Result 'NAS: guide cannot be written from inside the container' ("$($w.Out)" -match 'EXIT=[1-9]') (("$($w.Out)" -split "`n" | Select-Object -First 1))
      # Same kind of identifier: the archive config digest of the image deployed on 11/09 equals the NAS image Id.
      $wt = Join-Path $T 'web_nas.tar'
      & docker save -o $wt "analytics-analytics-web:$NasTag"
      $wa = Get-DockerSaveIdentity $wt
      $wexp = Assert-ArchiveMatchesLocalImages $wa @("analytics-analytics-web:$NasTag")
      Expect-Ok 'NAS: deployed web image Id = local archive config digest, layers equal' { Assert-NasImagesMatch (Get-NasImageEvidence $nasRun $dk @("analytics-analytics-web:$NasTag")) $wexp 'HOLD_NAS_LOADED_IMAGE_MISMATCH'; 'ok' } { param($r) $r -eq 'ok' }
      $lapi = Get-LocalImageEvidence "analytics-analytics-api:$NasTag"
      Expect-Ok 'NAS: deployed api image layers = local build' { Assert-NasImagesMatch (Get-NasImageEvidence $nasRun $dk @("analytics-analytics-api:$NasTag")) @{ "analytics-analytics-api:$NasTag" = [pscustomobject]@{ ConfigDigest = ''; Layers = $lapi.Layers; Platform = $lapi.Platform } } 'HOLD_NAS_LOADED_IMAGE_MISMATCH'; 'ok' } { param($r) $r -eq 'ok' }
    } finally {
      $null = & $nasRun "cd '$NR' 2>/dev/null && $dk compose -p $rehearsalProject -f docker/rehearsal.yml --env-file docker/rehearsal.lock down --remove-orphans >/dev/null 2>&1; $dk rm -f $rehearsalProject-api >/dev/null 2>&1; rm -rf '$NR'"
      $left = (& $nasRun "ls -d '$NR' 2>/dev/null; $dk ps -a --filter name=$rehearsalProject --format '{{.Names}}'").Out
      $liveAfter = (Invoke-NasRun $nasRun "$dk inspect --format '{{.Name}} {{.Image}} {{.State.StartedAt}}' analytics-nas-api analytics-nas-web analytics-nas-db" 'live') -join ' | '
      Add-Result 'NAS: rehearsal removed, live NAS containers untouched' (-not "$left".Trim() -and $liveAfter -eq $liveBefore) $liveAfter.Substring(0, [Math]::Min(120, $liveAfter.Length))
    }
  }

  Add-Result 'runtime root git status unchanged' (((& git -C $RuntimeRoot status --porcelain -uall | Out-String)) -eq $runtimeStatusBefore) ''
} finally {
  $null = & $bashRun "docker rm -f $rehearsalProject-api $rehearsalProject-web >/dev/null 2>&1; true"
  foreach ($t in $testTags) { $null = & docker image rm $t 2>&1 }
  Remove-Item Env:\FAKE_NAS_ROOT, Env:\FAKE_CORRUPT -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $T -Recurse -Force -ErrorAction SilentlyContinue
}

$results | Format-Table -AutoSize -Wrap Case, Pass, Evidence | Out-String -Width 220 | Write-Host
$failed = @($results | Where-Object { -not $_.Pass })
Write-Host ("RESULT: {0}/{1} PASS" -f ($results.Count - $failed.Count), $results.Count)
if ($failed.Count -gt 0) { exit 1 }
