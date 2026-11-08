# ANALYTICS_PRODUCTION_STARTUP_CONFIGURATION_GUARD_V1
# 운영 compose 기동 전/후 계약:
# - 실행 이미지는 lock(+baseline)만으로 결정된다. 셸 환경변수가 compose 보간값을 바꾸면 STOP.
# - 운영 env 파일(lock, env.analytics.local, env.firebase.admin.local)이 하나라도 없으면 STOP.
# - 비밀값은 출력하지 않는다(키 이름만).

Set-StrictMode -Version Latest

$script:AnalyticsRequiredEnvFiles = @('docker\env.analytics.local', 'docker\env.firebase.admin.local')
$script:AnalyticsFirebaseRequiredKeys = @('FIREBASE_PROJECT_ID', 'FIREBASE_CLIENT_EMAIL', 'FIREBASE_PRIVATE_KEY')
$script:AnalyticsAppServices = @('analytics-api', 'analytics-web')
$script:AnalyticsServiceImageRepo = @{ 'analytics-api' = 'analytics-analytics-api'; 'analytics-web' = 'analytics-analytics-web' }

function Read-AnalyticsEnvFileMap([string] $Path) {
  $map = [ordered]@{}
  foreach ($line in (Get-Content -LiteralPath $Path -Encoding UTF8)) {
    $t = ([string]$line).Trim()
    if (-not $t -or $t.StartsWith('#') -or $t -notmatch '^[A-Za-z_][A-Za-z0-9_]*\s*=') { continue }
    $k, $v = $t -split '=', 2
    $v = $v.Trim()
    if ($v.Length -ge 2 -and (($v.StartsWith('"') -and $v.EndsWith('"')) -or ($v.StartsWith("'") -and $v.EndsWith("'")))) { $v = $v.Substring(1, $v.Length - 2) }
    $map[$k.Trim()] = $v
  }
  return $map
}

function Get-AnalyticsProductionEnvFiles([string] $RepoRoot, [string] $LockRelPath) {
  $files = @()
  foreach ($rel in @($LockRelPath) + $script:AnalyticsRequiredEnvFiles) {
    $full = Join-Path $RepoRoot $rel
    if (-not (Test-Path -LiteralPath $full -PathType Leaf)) {
      throw ('BLOCKED_STARTUP_ENV_FILE_MISSING: ' + $rel + ' (운영 env 파일 누락 시 기동하지 않음)')
    }
    $files += $full
  }
  $fb = Read-AnalyticsEnvFileMap (Join-Path $RepoRoot 'docker\env.firebase.admin.local')
  $missing = @($script:AnalyticsFirebaseRequiredKeys | Where-Object { -not $fb.Contains($_) -or [string]::IsNullOrWhiteSpace([string]$fb[$_]) })
  if ($missing.Count -gt 0) {
    throw ('BLOCKED_STARTUP_FIREBASE_ADMIN_INCOMPLETE: 비어 있거나 없는 키=' + ($missing -join ','))
  }
  return , $files
}

function Get-ComposeReferencedVariables([string] $ComposePath) {
  $raw = Get-Content -LiteralPath $ComposePath -Raw -Encoding UTF8
  return @([regex]::Matches($raw, '\$\{([A-Za-z_][A-Za-z0-9_]*)') | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique)
}

function Assert-NoShellComposeOverride([string] $ComposePath, [string[]] $EnvFiles, [string] $ExpectedImageTag) {
  $merged = [ordered]@{}
  foreach ($f in $EnvFiles) {
    $m = Read-AnalyticsEnvFileMap $f
    foreach ($k in $m.Keys) { $merged[$k] = $m[$k] }
  }
  $tagViolation = $false
  $tagValue = ''
  $names = @()
  foreach ($name in (Get-ComposeReferencedVariables $ComposePath)) {
    # 빈 문자열도 compose 보간에서 env 파일 값을 덮어쓰므로 "설정됨"으로 취급한다.
    $v = [Environment]::GetEnvironmentVariable($name, 'Process')
    if ($null -eq $v) { continue }
    if ($name -eq 'ANALYTICS_IMAGE_TAG') {
      if ($v -ne $ExpectedImageTag) { $tagViolation = $true; $tagValue = $v }
      continue
    }
    if (-not $merged.Contains($name) -or [string]$merged[$name] -ne $v) { $names += $name }
  }
  if ($tagViolation) {
    $shown = if ($tagValue) { $tagValue } else { '(EMPTY)' }
    throw ('BLOCKED_SHELL_IMAGE_TAG_OVERRIDE: 셸 ANALYTICS_IMAGE_TAG=' + $shown + ' / 기대 태그=' + $ExpectedImageTag + '. 새 셸에서 실행하거나 Remove-Item Env:ANALYTICS_IMAGE_TAG 후 다시 실행')
  }
  if ($names.Count -gt 0) {
    throw ('BLOCKED_SHELL_ENV_OVERRIDE: 셸 환경변수가 운영 env 파일 값을 덮어씀(값 비공개) 변수=' + ($names -join ','))
  }
}

function Get-AnalyticsComposeEnvArgs([string[]] $EnvFiles) {
  $a = @()
  foreach ($f in $EnvFiles) { $a += @('--env-file', $f) }
  return , $a
}

function Get-AnalyticsRenderedConfig([string] $ProjectName, [string] $ComposePath, [string[]] $EnvFiles) {
  $envArgs = Get-AnalyticsComposeEnvArgs $EnvFiles
  $json = & docker compose -p $ProjectName -f $ComposePath @envArgs config --format json 2>$null
  if ($LASTEXITCODE -ne 0) { throw ('STOP_COMPOSE_RENDER_FAILED: exit=' + $LASTEXITCODE) }
  return (($json | Out-String) | ConvertFrom-Json)
}

function Get-AnalyticsRenderedConfigHashes([string] $ProjectName, [string] $ComposePath, [string[]] $EnvFiles) {
  $envArgs = Get-AnalyticsComposeEnvArgs $EnvFiles
  $out = & docker compose -p $ProjectName -f $ComposePath @envArgs config --hash '*' 2>$null
  if ($LASTEXITCODE -ne 0) { throw ('STOP_COMPOSE_RENDER_FAILED: exit=' + $LASTEXITCODE) }
  $h = @{}
  foreach ($line in @($out)) { $p = ([string]$line).Trim() -split '\s+'; if ($p.Count -ge 2) { $h[$p[0]] = $p[1] } }
  return $h
}

function Get-AnalyticsServiceContainerName($Config, [string] $Service) {
  $svc = $Config.services.$Service
  if ($svc -and $svc.PSObject.Properties['container_name']) { return [string]$svc.container_name }
  return ''
}

function Assert-RenderedImageTag($Config, [string] $ExpectedTag) {
  foreach ($s in $script:AnalyticsAppServices) {
    $expected = $script:AnalyticsServiceImageRepo[$s] + ':' + $ExpectedTag
    $actual = [string]$Config.services.$s.image
    if ($actual -ne $expected) {
      throw ('STOP_RENDERED_IMAGE_MISMATCH: service=' + $s + ' rendered=' + $actual + ' expected=' + $expected)
    }
  }
}

function Assert-AnalyticsImageDigests([string] $Tag, [string] $WebDigest, [string] $ApiDigest) {
  foreach ($pair in @(@('analytics-analytics-web', $WebDigest), @('analytics-analytics-api', $ApiDigest))) {
    $img = $pair[0] + ':' + $Tag
    $id = ((& docker image inspect --format '{{.Id}}' $img 2>$null) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $id) { throw ('STOP_IMAGE_MISSING: ' + $img) }
    if ($pair[1] -and $id -ne $pair[1]) {
      throw ('STOP_IMAGE_DIGEST_MISMATCH: ' + $img + ' local=' + $id + ' baseline=' + $pair[1])
    }
  }
}

function Assert-NoUnintendedImageSwitch($Config, [string] $ExpectedTag) {
  foreach ($s in $script:AnalyticsAppServices) {
    $cn = Get-AnalyticsServiceContainerName $Config $s
    if (-not $cn) { continue }
    $running = ((& docker inspect --format '{{.Config.Image}}' $cn 2>$null) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $running) { continue }
    $expected = $script:AnalyticsServiceImageRepo[$s] + ':' + $ExpectedTag
    if ($running -ne $expected) {
      throw ('STOP_UNINTENDED_IMAGE_SWITCH: container=' + $cn + ' running=' + $running + ' requested=' + $expected + '. 이미지 전환은 승격/롤백 절차로만 수행')
    }
  }
}

function Get-AnalyticsConfigDrift($Config, [hashtable] $RenderedHashes) {
  $drift = @()
  foreach ($s in @($Config.services.PSObject.Properties.Name)) {
    $cn = Get-AnalyticsServiceContainerName $Config $s
    if (-not $cn) { continue }
    $label = ((& docker inspect --format '{{index .Config.Labels "com.docker.compose.config-hash"}}' $cn 2>$null) | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $label) { continue }
    if ($RenderedHashes.ContainsKey($s) -and $RenderedHashes[$s] -ne $label) { $drift += $s }
  }
  return , $drift
}

function Get-AnalyticsPublishedPort($Config, [string] $Service, [int] $Target) {
  foreach ($p in @($Config.services.$Service.ports)) {
    if ([int]$p.target -eq $Target -and (-not $p.PSObject.Properties['host_ip'] -or $p.host_ip -eq '127.0.0.1')) { return [int]$p.published }
  }
  throw ('STOP_PUBLISHED_PORT_NOT_FOUND: ' + $Service + ':' + $Target)
}

function Assert-AnalyticsPostStartImage($Config, [string] $ExpectedTag) {
  foreach ($s in $script:AnalyticsAppServices) {
    $cn = Get-AnalyticsServiceContainerName $Config $s
    $running = ((& docker inspect --format '{{.Config.Image}}' $cn 2>$null) | Out-String).Trim()
    $expected = $script:AnalyticsServiceImageRepo[$s] + ':' + $ExpectedTag
    if ($running -ne $expected) { throw ('STOP_POST_START_IMAGE_MISMATCH: container=' + $cn + ' running=' + $running + ' expected=' + $expected) }
  }
  $webPort = Get-AnalyticsPublishedPort $Config 'analytics-web' 80
  $apiPort = Get-AnalyticsPublishedPort $Config 'analytics-api' 8000
  foreach ($u in @(('http://127.0.0.1:' + $webPort + '/version.json'), ('http://127.0.0.1:' + $apiPort + '/api/version'))) {
    $tag = ''
    for ($i = 0; $i -lt 60; $i++) {
      try { $tag = [string](Invoke-RestMethod -Method GET -Uri $u -TimeoutSec 5).imageTag; if ($tag) { break } } catch { }
      Start-Sleep -Seconds 2
    }
    if ($tag -ne $ExpectedTag) { throw ('STOP_POST_START_IMAGE_MISMATCH: ' + $u + ' imageTag=' + $tag + ' expected=' + $ExpectedTag) }
  }
}

# 일반 운영 재기동(이미지 전환 없음). 이미지 전환은 analytics_promote_or_rollback.ps1 만 수행한다.
function Invoke-AnalyticsProductionRestart {
  param(
    [Parameter(Mandatory = $true)][string] $RepoRoot,
    [Parameter(Mandatory = $true)][string] $ProjectName,
    [Parameter(Mandatory = $true)][string] $ComposeRelPath,
    [Parameter(Mandatory = $true)][string] $LockRelPath,
    [switch] $ForceRecreateApp,
    [switch] $ApplyConfigChange
  )
  $compose = Join-Path $RepoRoot $ComposeRelPath
  $lock = Join-Path $RepoRoot $LockRelPath
  if (-not (Test-Path -LiteralPath $lock)) { throw ('BLOCKED_STARTUP_ENV_FILE_MISSING: ' + $LockRelPath) }
  $lockTag = [string](Read-AnalyticsEnvFileMap $lock)['ANALYTICS_IMAGE_TAG']
  if (-not $lockTag) { throw ('STOP_LOCK_TAG_EMPTY: ' + $LockRelPath) }

  $baseline = Read-CurrentProductionBaseline -RepoRoot $RepoRoot
  if ($baseline.RuntimeTag -ne $lockTag) {
    throw ('STOP_MASTER_LOCK_BASELINE_MISMATCH: lock=' + $lockTag + ' baseline=' + $baseline.RuntimeTag)
  }

  $envFiles = Get-AnalyticsProductionEnvFiles -RepoRoot $RepoRoot -LockRelPath $LockRelPath
  Assert-NoShellComposeOverride -ComposePath $compose -EnvFiles $envFiles -ExpectedImageTag $lockTag
  $cfg = Get-AnalyticsRenderedConfig -ProjectName $ProjectName -ComposePath $compose -EnvFiles $envFiles
  Assert-RenderedImageTag -Config $cfg -ExpectedTag $lockTag
  Assert-AnalyticsImageDigests -Tag $lockTag -WebDigest $baseline.WebImageDigest -ApiDigest $baseline.ApiImageDigest
  Assert-NoUnintendedImageSwitch -Config $cfg -ExpectedTag $lockTag

  $drift = Get-AnalyticsConfigDrift -Config $cfg -RenderedHashes (Get-AnalyticsRenderedConfigHashes -ProjectName $ProjectName -ComposePath $compose -EnvFiles $envFiles)
  if ($drift.Count -gt 0 -and -not $ApplyConfigChange) {
    throw ('STOP_RUNNING_CONFIG_DRIFT: 실행 중 설정과 렌더링 설정이 다른 서비스=' + ($drift -join ',') + '. 승인된 설정 변경이면 -ApplyConfigChange')
  }
  Write-Host ('[INFO] Startup guard PASS: tag=' + $lockTag + ' envFiles=' + $envFiles.Count + ' drift=' + ($(if ($drift.Count) { $drift -join ',' } else { 'none' }))) -ForegroundColor Cyan

  $envArgs = Get-AnalyticsComposeEnvArgs $envFiles
  if ($ForceRecreateApp) {
    & docker compose -p $ProjectName -f $compose @envArgs up -d analytics-db --pull never --remove-orphans
    if ($LASTEXITCODE -ne 0) { throw ('docker compose up (db) failed (exit=' + $LASTEXITCODE + ')') }
    & docker compose -p $ProjectName -f $compose @envArgs up -d --no-deps --force-recreate analytics-web analytics-api --pull never --remove-orphans
    if ($LASTEXITCODE -ne 0) { throw ('docker compose up (web/api) failed (exit=' + $LASTEXITCODE + ')') }
  } else {
    & docker compose -p $ProjectName -f $compose @envArgs up -d --pull never --remove-orphans
    if ($LASTEXITCODE -ne 0) { throw ('docker compose up failed (exit=' + $LASTEXITCODE + ')') }
  }
  Assert-AnalyticsPostStartImage -Config $cfg -ExpectedTag $lockTag
  Write-Host ('[INFO] Post-start verify PASS: container/version.json//api/version imageTag=' + $lockTag) -ForegroundColor Cyan
}
