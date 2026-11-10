<#
.SYNOPSIS
  NAS 동일 이미지 배포 검사 함수 (dot-source 전용)

.DESCRIPTION
  - 로컬에서 검증·승격·실행 중인 이미지 자체를 NAS로 보낸다. NAS에서 빌드하거나 다시 태그를 붙이지 않는다.
  - 로컬(Docker 29, containerd 저장소)의 Id는 이미지 목록 지문이고 NAS(Docker 24)의 Id는 이미지 설정 지문이다.
    Id끼리 비교하지 않고 같은 종류끼리 비교한다:
      설정 지문 = docker save 파일 안의 Config blob = NAS image Id = NAS 컨테이너 Image
      층 목록   = 로컬 RootFS.Layers = save 파일 config 의 rootfs.diff_ids = NAS RootFS.Layers
  - NAS 공식 가이드는 이미지 밖의 NAS 승인 파일을 읽기 전용으로 연결한다(docker/analytics.nas.master.yml).
    Compose 의 경로 자동 생성에 기대지 않고, 시작 전 파일 유형·지문, 시작 후 연결 상태·컨테이너 안 지문을 확인한다.
  - 원격 명령은 $Run 스크립트블록(명령 문자열 -> @{ Exit; Out })으로 실행한다. 배포는 ssh, 시험은 로컬 셸을 넘긴다.
#>

$script:NasGuideMountTarget = '/app/review_reply_knowledge_sources/official_usage_guide_v2.json'
$script:NasImageTransitionDir = 'governance\nas_image_transitions'
$script:NasDeployRecordDir = 'releases\_nas_deploys'

function Get-HexSha256([string] $Path) {
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

# PowerShell appends CRLF to text piped into a native command; 'sh -s' would run the stray CR as a command (exit 127).
# The script exits with the status of the last real command before that line is read.
function Format-RemoteShellScript([string] $Command) {
  return (($Command -replace "`r", '') + "`nexit `$?`n")
}

# Windows PowerShell 5.1 emits a JSON array from ConvertFrom-Json as one object; enumerate it explicitly.
function ConvertFrom-JsonList([string] $Json) {
  $v = ConvertFrom-Json -InputObject $Json
  return @(foreach ($x in $v) { $x })
}

function Invoke-NasRun([scriptblock] $Run, [string] $Command, [string] $Label) {
  $r = & $Run ($Command -replace "`r", '')
  if ($null -eq $r -or $r.Exit -ne 0) { throw ("HOLD_NAS_REMOTE_READ_FAILED: {0} (exit {1})" -f $Label, $(if ($r) { $r.Exit } else { 'none' })) }
  return @(("" + $r.Out) -split "`n" | ForEach-Object { $_.TrimEnd("`r") } | Where-Object { $_ -ne '' })
}

# --- image archive (docker save) ---------------------------------------------------------------

# Reads manifest.json and every config blob of a docker save archive (OCI or legacy layout).
function Get-DockerSaveIdentity([string] $TarPath) {
  if (-not (Test-Path -LiteralPath $TarPath -PathType Leaf)) { throw "HOLD_NAS_IMAGE_ARCHIVE_UNREADABLE: missing $TarPath" }
  $dir = Join-Path ([IO.Path]::GetTempPath()) ('save_ident_' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $dir | Out-Null
  try {
    $null = & tar.exe -xf $TarPath -C $dir manifest.json 2>&1
    $mPath = Join-Path $dir 'manifest.json'
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $mPath)) { throw "HOLD_NAS_IMAGE_ARCHIVE_UNREADABLE: manifest.json not in $TarPath" }
    $images = @{}
    foreach ($e in (ConvertFrom-JsonList (Get-Content -LiteralPath $mPath -Raw))) {
      $cfgRel = [string]$e.Config
      if ($cfgRel -notmatch '([0-9a-f]{64})(\.json)?$') { throw "HOLD_NAS_IMAGE_ARCHIVE_UNREADABLE: config entry '$cfgRel'" }
      $cfgHex = $Matches[1]
      $null = & tar.exe -xf $TarPath -C $dir $cfgRel 2>&1
      $cfgPath = Join-Path $dir ($cfgRel.Replace('/', '\'))
      if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $cfgPath)) { throw "HOLD_NAS_IMAGE_ARCHIVE_UNREADABLE: $cfgRel not in $TarPath" }
      if ((Get-HexSha256 $cfgPath) -ne $cfgHex) { throw "HOLD_NAS_IMAGE_ARCHIVE_CORRUPT: config blob $cfgHex does not match its own digest" }
      $cfg = Get-Content -LiteralPath $cfgPath -Raw | ConvertFrom-Json
      foreach ($t in @($e.RepoTags)) {
        $images[[string]$t] = [pscustomobject]@{ ConfigDigest = "sha256:$cfgHex"; Layers = @($cfg.rootfs.diff_ids | ForEach-Object { [string]$_ }); Platform = "$($cfg.os)/$($cfg.architecture)" }
      }
    }
    return [pscustomobject]@{ Path = $TarPath; Sha256 = (Get-HexSha256 $TarPath); Bytes = (Get-Item -LiteralPath $TarPath).Length; Images = $images }
  } finally {
    Remove-Item -LiteralPath $dir -Recurse -Force -ErrorAction SilentlyContinue
  }
}

function Get-LocalImageEvidence([string] $Image) {
  $line = ((& docker image inspect --format '{{.Id}}|{{.Os}}/{{.Architecture}}|{{json .RootFS.Layers}}' $Image 2>$null) | Out-String).Trim()
  if ($LASTEXITCODE -ne 0 -or $line -notmatch '^(sha256:[0-9a-f]{64})\|([^|]+)\|(\[.*\])$') { throw "HOLD_NAS_LOCAL_IMAGE_UNREADABLE: $Image" }
  return [pscustomobject]@{ Id = $Matches[1]; Platform = $Matches[2]; Layers = @(ConvertFrom-JsonList $Matches[3] | ForEach-Object { [string]$_ }) }
}

function Test-SameSequence($A, $B) {
  $a = @($A); $b = @($B)
  return ($a.Count -gt 0 -and $a.Count -eq $b.Count -and (($a -join ',') -ceq ($b -join ',')))
}

# The archive must hold exactly these local images: same layers and platform. Returns image -> expected NAS identity.
function Assert-ArchiveMatchesLocalImages($Archive, [string[]] $Images) {
  $expected = @{}
  foreach ($img in $Images) {
    $a = $Archive.Images[$img]
    if (-not $a) { throw "HOLD_NAS_IMAGE_ARCHIVE_MISMATCH: $img is not in $($Archive.Path)" }
    $l = Get-LocalImageEvidence $img
    if (-not (Test-SameSequence $a.Layers $l.Layers) -or $a.Platform -ne $l.Platform) {
      throw "HOLD_NAS_IMAGE_ARCHIVE_MISMATCH: $img in the archive differs from the local image (layers or platform)"
    }
    $expected[$img] = [pscustomobject]@{ ConfigDigest = $a.ConfigDigest; Layers = $a.Layers; Platform = $a.Platform; LocalId = $l.Id }
  }
  foreach ($t in $Archive.Images.Keys) { if ($Images -notcontains $t) { throw "HOLD_NAS_IMAGE_ARCHIVE_MISMATCH: unexpected image $t in $($Archive.Path)" } }
  return $expected
}

# --- NAS images and containers ------------------------------------------------------------------

function Get-NasImageEvidence([scriptblock] $Run, [string] $DockerExe, [string[]] $Images) {
  $cmd = "for i in $(($Images | ForEach-Object { "'$_'" }) -join ' '); do " +
    "if o=`$($DockerExe image inspect --format '{{.Id}}|{{.Os}}/{{.Architecture}}|{{json .RootFS.Layers}}' `"`$i`" 2>/dev/null); then echo `"IMG `$i `$o`"; else echo `"IMG `$i MISSING`"; fi; done"
  $map = @{}
  foreach ($l in (Invoke-NasRun $Run $cmd 'image inspect')) {
    if ($l -match '^IMG (\S+) MISSING$') { $map[$Matches[1]] = $null }
    elseif ($l -match '^IMG (\S+) (sha256:[0-9a-f]{64})\|([^|]+)\|(\[.*\])$') {
      $map[$Matches[1]] = [pscustomobject]@{ Id = $Matches[2]; Platform = $Matches[3]; Layers = @(ConvertFrom-JsonList $Matches[4] | ForEach-Object { [string]$_ }) }
    }
  }
  foreach ($i in $Images) { if (-not $map.ContainsKey($i)) { throw "HOLD_NAS_REMOTE_READ_FAILED: no image evidence for $i" } }
  return $map
}

# Same kind of identifier on both sides: NAS image Id = archive config digest; layers and platform equal.
function Assert-NasImagesMatch($Evidence, $Expected, [string] $Code, [switch] $AllowMissing) {
  foreach ($img in $Expected.Keys) {
    $n = $Evidence[$img]
    if ($null -eq $n) { if ($AllowMissing) { continue }; throw "${Code}: $img is not on the NAS" }
    $e = $Expected[$img]
    $idOk = (-not $e.ConfigDigest) -or ($n.Id -eq $e.ConfigDigest)
    if (-not $idOk -or -not (Test-SameSequence $n.Layers $e.Layers) -or ($e.Platform -and $n.Platform -ne $e.Platform)) {
      throw ("{0}: {1} on the NAS is {2} ({3} layers), expected {4} ({5} layers)" -f $Code, $img, $n.Id, @($n.Layers).Count, $(if ($e.ConfigDigest) { $e.ConfigDigest } else { 'layers only' }), @($e.Layers).Count)
    }
  }
}

function Assert-NasContainersRunImages([scriptblock] $Run, [string] $DockerExe, $ContainerToImage, $Expected) {
  foreach ($c in $ContainerToImage.Keys) {
    $want = $Expected[$ContainerToImage[$c]].ConfigDigest
    $got = @(Invoke-NasRun $Run "$DockerExe inspect --format '{{.Image}} {{.State.Running}}' '$c'" "container $c") | Select-Object -First 1
    if ("$got" -ne "$want true") { throw "HOLD_NAS_RUNNING_IMAGE_MISMATCH: $c runs '$got', expected $want (running)" }
  }
}

# --- NAS approved guide (read-only bind mount) ---------------------------------------------------

# The guide mount of the api service in a compose file: long bind syntax, read-only, no host path creation.
function Get-NasGuideMountSpec([string] $ComposeText) {
  $lines = @(($ComposeText -replace "`r", '') -split "`n")
  $hits = @(for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match "^\s*target:\s*$([regex]::Escape($script:NasGuideMountTarget))\s*$") { $i } })
  if ($hits.Count -eq 0) { return [pscustomobject]@{ Present = $false } }
  if ($hits.Count -gt 1) { throw "HOLD_NAS_GUIDE_MOUNT_INVALID: $($hits.Count) mounts target $script:NasGuideMountTarget" }
  $t = $hits[0]
  $start = $t; while ($start -gt 0 -and $lines[$start] -notmatch '^\s*-\s') { $start-- }
  if ($lines[$start] -notmatch '^(\s*)-\s') { throw 'HOLD_NAS_GUIDE_MOUNT_INVALID: guide mount is not a volumes list item' }
  $indent = $Matches[1].Length
  $end = $t + 1
  while ($end -lt $lines.Count -and $lines[$end].Trim() -ne '' -and ($lines[$end].Length - $lines[$end].TrimStart().Length) -gt $indent) { $end++ }
  $block = $lines[$start..($end - 1)]
  $service = ''
  for ($i = $start; $i -ge 0; $i--) { if ($lines[$i] -match '^  ([A-Za-z0-9_.-]+):\s*$') { $service = $Matches[1]; break } }
  $get = { param($k) $m = @($block | Where-Object { $_ -match "^\s*(-\s+)?$k\s*:\s*(.+?)\s*$" } | Select-Object -First 1); if ($m) { ([regex]::Match($m[0], "$k\s*:\s*(.+?)\s*$")).Groups[1].Value.Trim('"', "'") } else { '' } }
  $spec = [pscustomobject]@{ Present = $true; Service = $service; Type = (& $get 'type'); Source = (& $get 'source'); ReadOnly = (& $get 'read_only'); CreateHostPath = (& $get 'create_host_path') }
  if ($spec.Service -ne 'analytics-api' -or $spec.Type -ne 'bind' -or $spec.ReadOnly -ne 'true' -or $spec.CreateHostPath -ne 'false' -or -not $spec.Source) {
    throw ("HOLD_NAS_GUIDE_MOUNT_INVALID: service={0} type={1} read_only={2} create_host_path={3} source={4}" -f $spec.Service, $spec.Type, $spec.ReadOnly, $spec.CreateHostPath, $spec.Source)
  }
  return $spec
}

# Compose resolves a relative bind source against the compose file folder (<project>/docker).
function Resolve-NasGuideSource([string] $ProjectRoot, [string] $Source) {
  if ($Source.StartsWith('/')) { return $Source }
  $parts = New-Object System.Collections.Generic.List[string]
  foreach ($p in (($ProjectRoot.TrimEnd('/') + '/docker/' + $Source) -split '/')) {
    if ($p -eq '' -or $p -eq '.') { continue }
    if ($p -eq '..') { if ($parts.Count -gt 0) { $parts.RemoveAt($parts.Count - 1) }; continue }
    $parts.Add($p)
  }
  return '/' + ($parts -join '/')
}

function Assert-NasGuideFile([scriptblock] $Run, [string] $GuidePath, [string] $ApprovedSha) {
  $cmd = "p='$GuidePath'; if [ -L `"`$p`" ]; then echo 'TYPE symlink'; elif [ -d `"`$p`" ]; then echo 'TYPE directory'; " +
    "elif [ -f `"`$p`" ]; then echo 'TYPE file'; echo `"SHA `$(sha256sum `"`$p`" | cut -c1-64)`"; elif [ -e `"`$p`" ]; then echo 'TYPE other'; else echo 'TYPE missing'; fi"
  $out = Invoke-NasRun $Run $cmd 'guide file'
  $type = (@($out | Where-Object { $_ -match '^TYPE ' }) | Select-Object -First 1) -replace '^TYPE ', ''
  $sha = (@($out | Where-Object { $_ -match '^SHA [0-9a-f]{64}$' }) | Select-Object -First 1) -replace '^SHA ', ''
  if ($type -eq 'missing') { throw "HOLD_NAS_POLICY_GUIDE_MISSING: $GuidePath (install the approved guide first; compose must not create it)" }
  if ($type -ne 'file') { throw "HOLD_NAS_POLICY_GUIDE_NOT_A_FILE: $GuidePath is '$type'" }
  if ($sha -ne $ApprovedSha) { throw "HOLD_NAS_POLICY_GUIDE_UNAPPROVED: $GuidePath sha256 $sha, NAS approved guide $ApprovedSha" }
  return $sha
}

# After start: exactly one read-only bind at the guide path, from the approved file, and the api reads the approved guide.
function Assert-NasApiGuideMounted([scriptblock] $Run, [string] $DockerExe, [string] $ApiContainer, [string] $ExpectedSource, [string] $ApprovedSha, [switch] $IgnoreSourcePath) {
  $out = Invoke-NasRun $Run ("$DockerExe inspect --format '{{range .Mounts}}MNT {{.Type}}|{{.RW}}|{{.Destination}}|{{.Source}};{{end}}' '$ApiContainer'; " +
    "echo `"GUIDE `$($DockerExe exec '$ApiContainer' sha256sum '$script:NasGuideMountTarget' 2>/dev/null | cut -c1-64)`"") 'guide mount'
  $mounts = @(($out -join ';') -split ';' | ForEach-Object { $_.Trim() } | Where-Object { $_ -match '^MNT ' } | ForEach-Object {
      $p = ($_ -replace '^MNT ', '') -split '\|', 4; [pscustomobject]@{ Type = $p[0]; RW = $p[1]; Destination = $p[2]; Source = $p[3] } })
  $g = @($mounts | Where-Object { $_.Destination -eq $script:NasGuideMountTarget })
  if ($g.Count -ne 1) { throw "HOLD_NAS_GUIDE_MOUNT_MISSING: $ApiContainer has $($g.Count) mounts at $script:NasGuideMountTarget (image guide would be used)" }
  if ($g[0].Type -ne 'bind' -or $g[0].RW -ne 'false') { throw "HOLD_NAS_GUIDE_MOUNT_WRITABLE: $ApiContainer guide mount type=$($g[0].Type) rw=$($g[0].RW)" }
  if (-not $IgnoreSourcePath -and $g[0].Source -ne $ExpectedSource) { throw "HOLD_NAS_GUIDE_MOUNT_SOURCE_MISMATCH: $($g[0].Source), expected $ExpectedSource" }
  $sha = (@($out | Where-Object { $_ -match '^GUIDE ' }) | Select-Object -First 1) -replace '^GUIDE ', ''
  if ($sha -ne $ApprovedSha) { throw "HOLD_NAS_CONTAINER_GUIDE_MISMATCH: $ApiContainer reads guide '$sha', NAS approved guide $ApprovedSha" }
  return $sha
}

# --- release order (forward-only) ---------------------------------------------------------------

# A NAS release may only move to an older tag through an approved, single-use transition whose program code equals the
# code the NAS runs now (so nothing is rolled back). A newer tag is the normal forward path.
function Assert-NasReleaseTransition([string] $RepoRoot, [string] $LiveTag, [string] $TargetTag, $TargetCode) {
  foreach ($t in @($LiveTag, $TargetTag)) { if ($t -notmatch '^analytics_[0-9]{8}_[0-9]{6}$') { throw "HOLD_NAS_BASELINE_UNCONFIRMED: invalid tag '$t'" } }
  if ($TargetTag -eq $LiveTag) { return [pscustomobject]@{ Kind = 'SAME' } }
  if ([string]::CompareOrdinal($TargetTag, $LiveTag) -gt 0) { return [pscustomobject]@{ Kind = 'FORWARD' } }
  $name = "${LiveTag}__${TargetTag}.json"
  $recPath = Join-Path $RepoRoot (Join-Path $script:NasImageTransitionDir $name)
  if (-not (Test-Path -LiteralPath $recPath)) {
    throw "HOLD_NAS_RELEASE_ORDER_REVERSED: $TargetTag is older than the NAS release $LiveTag; an approved transition record $script:NasImageTransitionDir\$name is required"
  }
  $rec = Get-Content -LiteralPath $recPath -Raw -Encoding UTF8 | ConvertFrom-Json
  # approvalEvidence points to the owner's real deploy instruction; no personal data, never a default value.
  # The time of use is written by the deploy itself (single-use marker and deploy record).
  if ($rec.PSObject.Properties['status'] -and [string]$rec.status -eq 'DRAFT_INACTIVE') { throw "HOLD_NAS_TRANSITION_RECORD_INVALID: $name is an inactive draft" }
  foreach ($k in @('fromTag', 'toTag', 'codeFingerprint', 'reason', 'approvalEvidence')) {
    if (-not $rec.PSObject.Properties[$k] -or -not ([string]$rec.$k).Trim()) { throw "HOLD_NAS_TRANSITION_RECORD_INVALID: $name has no $k" }
  }
  if ([string]$rec.fromTag -ne $LiveTag -or [string]$rec.toTag -ne $TargetTag) { throw "HOLD_NAS_TRANSITION_RECORD_INVALID: $name names $($rec.fromTag) -> $($rec.toTag)" }
  if ([string]$rec.codeFingerprint -ne $TargetCode.Fingerprint) { throw "HOLD_NAS_TRANSITION_RECORD_INVALID: approved code $($rec.codeFingerprint) differs from $TargetTag code $($TargetCode.Fingerprint)" }
  $liveSnap = Find-ReleaseSnapshotByTag $RepoRoot $LiveTag
  if (-not $liveSnap) { throw "HOLD_NAS_TRANSITION_CODE_UNPROVEN: no release record for the NAS release $LiveTag" }
  try { $liveCode = Get-SnapshotCodeIdentity $liveSnap } catch { throw "HOLD_NAS_TRANSITION_CODE_UNPROVEN: $($_.Exception.Message)" }
  if ($liveCode.Fingerprint -ne $TargetCode.Fingerprint) {
    throw "HOLD_NAS_TRANSITION_CODE_REGRESSION: NAS release $LiveTag code $($liveCode.Fingerprint.Substring(0, 16)) differs from $TargetTag code $($TargetCode.Fingerprint.Substring(0, 16))"
  }
  $marker = Join-Path $RepoRoot (Join-Path $script:NasDeployRecordDir "transitions-used\$name")
  if (Test-Path -LiteralPath $marker) { throw "HOLD_NAS_TRANSITION_ALREADY_USED: $name was used at $((Get-Content -LiteralPath $marker -Raw | ConvertFrom-Json).usedAt)" }
  return [pscustomobject]@{ Kind = 'APPROVED_TRANSITION'; RecordPath = $recPath; Record = $rec; MarkerPath = $marker; LiveSnapshot = $liveSnap }
}

# The release snapshot whose build record names <Tag> (folder names are candidate tags, not always the image tag).
function Find-ReleaseSnapshotByTag([string] $RepoRoot, [string] $Tag) {
  $cand = Join-Path $RepoRoot 'releases\_candidates'
  if (-not (Test-Path -LiteralPath $cand)) { return $null }
  $hits = @(Get-ChildItem -LiteralPath $cand -Directory | Where-Object {
      $p = Join-Path $_.FullName 'manifests\build-output-identity.json'
      (Test-Path -LiteralPath $p) -and ([string](Get-Content -LiteralPath $p -Raw -Encoding UTF8 | ConvertFrom-Json).candidateTag -eq $Tag) })
  if ($hits.Count -ne 1) { return $null }
  return $hits[0].FullName
}

# --- rollback -------------------------------------------------------------------------------------

# Image, lock and compose are one unit: the previous compose (and its guide handling) comes back with the previous image.
function Get-NasRollbackSteps {
  param(
    [Parameter(Mandatory)] [string] $NasPath, [Parameter(Mandatory)] [string] $PrevTag, [string] $ComposeEnvFiles = '',
    [bool] $Recreate, [bool] $RestoreCompose,
    [string] $ProjectName = 'analytics_nas', [string] $ComposeRel = 'docker/analytics.nas.master.yml',
    [string] $LockRel = 'docker/analytics.nas.master.lock', [string] $DockerCmd = 'docker'
  )
  $steps = New-Object System.Collections.Generic.List[object]
  $steps.Add([pscustomobject]@{ Label = 'rollback: restore lock'; Command = "cd $NasPath && cp $LockRel.prev-$PrevTag $LockRel" })
  if ($RestoreCompose) { $steps.Add([pscustomobject]@{ Label = 'rollback: restore compose'; Command = "cd $NasPath && cp $ComposeRel.prev-$PrevTag $ComposeRel" }) }
  if ($Recreate) {
    $compose = "cd $NasPath && $DockerCmd compose -p $ProjectName -f $ComposeRel $ComposeEnvFiles".TrimEnd()
    $steps.Add([pscustomobject]@{ Label = 'rollback: api'; Command = "$compose up -d --no-deps --force-recreate analytics-api --pull never" })
    $steps.Add([pscustomobject]@{ Label = 'rollback: web'; Command = "$compose up -d --no-deps --force-recreate analytics-web --pull never" })
  }
  return $steps
}
