<#
.SYNOPSIS
  운영 폴더 가드·보존 정책 정리·산출물 위치 검증 (운영 영향 없음)

.DESCRIPTION
  이 브랜치의 scripts/·governance/·docker/(lock·yml)를 임시 테스트 루트에 복사해 실행한다.
  PATH 맨 앞에 가짜 docker 를 두어, 가드가 막아야 하는 경우 docker 가 한 번도 호출되지 않았는지 확인한다.
  운영 폴더 기록은 ERP2_ANALYTICS_RUNTIME_ROOT_FILE 로 임시 파일을 가리킨다(실제 기록 파일은 읽거나 쓰지 않음).

.EXAMPLE
  pwsh -NoProfile -File .\scripts\tests\lifecycle_guards.tests.ps1
#>
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$branchRoot = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..\..')).Path
$results = New-Object System.Collections.Generic.List[object]
function Add-Result([string] $Case, [bool] $Pass, [string] $Evidence) { $script:results.Add([pscustomobject]@{ Case = $Case; Pass = $Pass; Evidence = $Evidence }) }

$T = Join-Path ([IO.Path]::GetTempPath()) ('lifecycle_guard_test_' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $T | Out-Null
$savedPath = $env:PATH
$savedRecord = $env:ERP2_ANALYTICS_RUNTIME_ROOT_FILE
try {
  $root = Join-Path $T 'root'
  New-Item -ItemType Directory -Path $root | Out-Null
  Copy-Item -LiteralPath (Join-Path $branchRoot 'scripts') -Destination (Join-Path $root 'scripts') -Recurse
  Copy-Item -LiteralPath (Join-Path $branchRoot 'governance') -Destination (Join-Path $root 'governance') -Recurse
  $dockerDir = Join-Path $root 'docker'; New-Item -ItemType Directory -Path $dockerDir | Out-Null
  Get-ChildItem -LiteralPath (Join-Path $branchRoot 'docker') -File | Where-Object { $_.Name -match '^analytics\.[a-z.-]+\.(lock|yml)$' } | Copy-Item -Destination $dockerDir

  $fakeBin = Join-Path $T 'bin'; New-Item -ItemType Directory -Path $fakeBin | Out-Null
  $dockerLog = Join-Path $T 'docker_calls.log'
  Set-Content -LiteralPath (Join-Path $fakeBin 'docker.cmd') -Encoding ASCII -Value "@echo off`r`necho %*>>`"$dockerLog`"`r`nexit /b 1"
  $env:PATH = $fakeBin + [IO.Path]::PathSeparator + $env:PATH
  $recordPath = Join-Path $T 'runtime-root.json'
  $env:ERP2_ANALYTICS_RUNTIME_ROOT_FILE = $recordPath

  # 1) all changed scripts parse
  $parseErrors = 0
  foreach ($f in @('analytics_runtime_root_guard.ps1', 'analytics_runtime_root.ps1', 'analytics_lifecycle_cleanup.ps1', 'analytics_promote_or_rollback.ps1', 'analytics_switch_to_candidate_and_verify.ps1', 'analytics_up.ps1', 'start-analytics-local.ps1', 'cmd-analytics-local.ps1', 'analytics_rebuild_and_verify.ps1', 'analytics_build_candidate.ps1', 'deploy-analytics-nas.ps1', 'build-analytics-nas-images-tar.ps1', 'generate-analytics-nas-images-tar.ps1', 'analytics_standard_rebuild_repeatability_rehearsal.ps1')) {
    $errs = $null; [void][Management.Automation.Language.Parser]::ParseFile((Join-Path $root ('scripts\' + $f)), [ref]$null, [ref]$errs)
    if ($errs) { $parseErrors += $errs.Count; Write-Host ("PARSE " + $f + ": " + ($errs | ForEach-Object Message) -join '; ') }
  }
  Add-Result 'parse: changed scripts' ($parseErrors -eq 0) ("errors=" + $parseErrors)

  # 2) operational entrypoints are blocked before any docker call
  $entrypoints = @(
    @{ S = 'analytics_promote_or_rollback.ps1'; A = @('-Result', 'FAIL') },
    @{ S = 'analytics_switch_to_candidate_and_verify.ps1'; A = @() },
    @{ S = 'analytics_up.ps1'; A = @() },
    @{ S = 'start-analytics-local.ps1'; A = @() },
    @{ S = 'cmd-analytics-local.ps1'; A = @() },
    @{ S = 'analytics_rebuild_and_verify.ps1'; A = @() }
  )
  foreach ($state in @('unregistered', 'other-root')) {
    if ($state -eq 'unregistered') { if (Test-Path $recordPath) { Remove-Item $recordPath }; $expect = 'BLOCKED_RUNTIME_ROOT_UNREGISTERED' }
    else { (@{ runtimeRoot = 'D:\elsewhere\runtime' } | ConvertTo-Json) | Set-Content -LiteralPath $recordPath -Encoding UTF8; $expect = 'BLOCKED_NON_RUNTIME_ROOT' }
    foreach ($e in $entrypoints) {
      if (Test-Path $dockerLog) { Remove-Item $dockerLog }
      $caseArgs = $e.A
      $out = & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root ('scripts\' + $e.S)) @caseArgs 2>&1 | Out-String
      $code = $LASTEXITCODE
      $dockerCalls = if (Test-Path $dockerLog) { @(Get-Content $dockerLog).Count } else { 0 }
      $ok = ($code -ne 0) -and ($out -match $expect) -and ($dockerCalls -eq 0)
      if (-not $ok) { Write-Host ("--- {0} [{1}] exit={2} docker={3}`n{4}" -f $e.S, $state, $code, $dockerCalls, ((($out -split "`n") | Select-Object -Last 8) -join "`n")) }
      Add-Result ("guard[" + $state + "]: " + $e.S) $ok ("exit=" + $code + " docker_calls=" + $dockerCalls)
    }
  }

  # 3) rebuild -DryRun stays allowed outside the runtime root; the guard is skipped only for DryRun
  if (Test-Path $dockerLog) { Remove-Item $dockerLog }
  $dryOut = & pwsh -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'scripts\analytics_rebuild_and_verify.ps1') -DryRun 2>&1 | Out-String
  Add-Result 'guard: rebuild -DryRun not blocked by runtime guard' (($dryOut -notmatch 'BLOCKED_NON_RUNTIME_ROOT|BLOCKED_RUNTIME_ROOT_UNREGISTERED') -and ($dryOut -match 'Baseline Authority Check')) 'reaches Baseline Authority Check'

  # 4) registration: same root passes (case/trailing slash), history is kept
  $regOut = & pwsh -NoProfile -File (Join-Path $root 'scripts\analytics_runtime_root.ps1') -Register -Root ($root.ToUpperInvariant() + '\') -Reason 'test-1' 2>&1 | Out-String
  $reg2 = & pwsh -NoProfile -File (Join-Path $root 'scripts\analytics_runtime_root.ps1') -Register -Root $root -Reason 'test-2' 2>&1 | Out-String
  $rec = Get-Content -LiteralPath $recordPath -Raw | ConvertFrom-Json
  Add-Result 'register: record + history' (($regOut -match 'RUNTIME_ROOT_REGISTERED') -and ($rec.reason -eq 'test-2') -and (@($rec.history).Count -eq 2)) ("history=" + @($rec.history).Count)
  $guardOut = & pwsh -NoProfile -Command ". '$root\scripts\analytics_runtime_root_guard.ps1'; Assert-AnalyticsRuntimeRoot -RepoRoot '$root' -Action t; 'GUARD_OK'" 2>&1 | Out-String
  Add-Result 'guard: registered root passes' ($guardOut -match 'GUARD_OK') ($guardOut.Trim())
  $badReg = & pwsh -NoProfile -File (Join-Path $root 'scripts\analytics_runtime_root.ps1') -Register -Root $T -Reason 'x' 2>&1 | Out-String
  Add-Result 'register: rejects folder without runtime files' ($badReg -match 'BLOCKED_RUNTIME_ROOT_REGISTER_INVALID') ''

  # 5) lifecycle cleanup (fixture mode; docker never called)
  if (Test-Path $dockerLog) { Remove-Item $dockerLog }
  $cr = Join-Path $T 'cleanroot'; New-Item -ItemType Directory -Path (Join-Path $cr 'docker') -Force | Out-Null
  New-Item -ItemType Directory -Path (Join-Path $cr 'governance') -Force | Out-Null
  New-Item -ItemType Directory -Path (Join-Path $cr '_backups\nas_image_tars') -Force | Out-Null
  New-Item -ItemType Directory -Path (Join-Path $cr '_backups\candidate_locks') -Force | Out-Null
  'ANALYTICS_IMAGE_TAG=analytics_20261201_000000' | Set-Content (Join-Path $cr 'docker\analytics.master.lock')
  'ANALYTICS_IMAGE_TAG=analytics_20261205_000000' | Set-Content (Join-Path $cr 'docker\analytics.candidate.lock')
  '{"current":"analytics_20261001_000000"}' | Set-Content (Join-Path $cr 'governance\CURRENT_PRODUCTION_BASELINE.json')
  $tags = @('analytics_20260901_000000', 'analytics_20261001_000000', 'analytics_20261010_000000', 'analytics_20261020_000000', 'analytics_20261101_000000', 'analytics_20261115_000000', 'analytics_20261201_000000', 'analytics_20261205_000000')
  $imgs = foreach ($tg in $tags) { foreach ($r in @('analytics-analytics-web', 'analytics-analytics-api')) { [pscustomobject]@{ Repository = $r; Tag = $tg } } }
  $imgs += [pscustomobject]@{ Repository = 'sujata-v2-pilot'; Tag = 'dev' }
  $imgs += [pscustomobject]@{ Repository = 'analytics-analytics-web'; Tag = 'latest' }
  $imgFix = Join-Path $T 'images.json'; $imgs | ConvertTo-Json | Set-Content $imgFix
  $ctrFix = Join-Path $T 'containers.txt'; 'analytics-analytics-api:analytics_20260901_000000' | Set-Content $ctrFix
  $i = 0
  foreach ($tg in @('analytics_20260901_000000', 'analytics_20261010_000000', 'analytics_20261020_000000', 'analytics_20261101_000000', 'analytics_20261102_000000', 'analytics_20261103_000000', 'analytics_20261201_000000')) {
    $i++; $p = Join-Path $cr ('_backups\nas_image_tars\analytics_images_' + $tg + '.tar'); 'x' | Set-Content $p; (Get-Item $p).LastWriteTime = (Get-Date '2026-11-01').AddDays($i)
  }
  foreach ($n in 1..5) { 'x' | Set-Content (Join-Path $cr ('_backups\candidate_locks\analytics.candidate.analytics_202611{0:D2}_000000.lock' -f $n)) }
  $planJson = Join-Path $T 'plan.json'
  $cleanArgs = @('-RepoRoot', $cr, '-ImageListFixture', $imgFix, '-ContainerImageFixture', $ctrFix, '-ProtectTag', 'analytics_20261020_000000', '-Now', '2026-12-06T00:00:00', '-KeepLockCopies', '2', '-OutJson', $planJson)
  $dry = & pwsh -NoProfile -File (Join-Path $root 'scripts\analytics_lifecycle_cleanup.ps1') @cleanArgs 2>&1 | Out-String
  $plan = Get-Content $planJson -Raw | ConvertFrom-Json
  $delImages = @($plan.plan | Where-Object { $_.Kind -eq 'image' -and $_.Action -eq 'DELETE' } | ForEach-Object Target | Sort-Object)
  # Protection is per tag: a container using the api image of a tag also keeps the web image of that tag.
  $expectDel = @('analytics-analytics-api:analytics_20261010_000000', 'analytics-analytics-web:analytics_20261010_000000')
  Add-Result 'cleanup: image plan respects lock/record/container/param/generation/age' ((($delImages -join ',') -eq (($expectDel | Sort-Object) -join ','))) ("delete=" + ($delImages -join ','))
  $foreign = @($plan.plan | Where-Object { $_.Target -match 'sujata|:latest' }).Count
  Add-Result 'cleanup: other projects and non-immutable tags out of scope' ($foreign -eq 0) ("foreign=" + $foreign)
  $tarDel = @($plan.plan | Where-Object { $_.Kind -eq 'tar' -and $_.Action -eq 'DELETE' } | ForEach-Object { Split-Path -Leaf $_.Target } | Sort-Object)
  Add-Result 'cleanup: tar plan keeps protected + newest3' (($tarDel -join ',') -eq 'analytics_images_analytics_20261010_000000.tar') ("delete=" + ($tarDel -join ','))
  $copyDel = @($plan.plan | Where-Object { $_.Kind -eq 'copy' -and $_.Action -eq 'DELETE' }).Count
  Add-Result 'cleanup: lock copies keep newest N + protected' ($copyDel -eq 2) ("delete=" + $copyDel)
  $tarCountBefore = @(Get-ChildItem (Join-Path $cr '_backups\nas_image_tars')).Count
  Add-Result 'cleanup: DryRun deletes nothing' (($dry -match 'DRYRUN_PLAN_ONLY') -and ($tarCountBefore -eq 7)) ("tars=" + $tarCountBefore)
  $applied = & pwsh -NoProfile -File (Join-Path $root 'scripts\analytics_lifecycle_cleanup.ps1') @cleanArgs -Apply 2>&1 | Out-String
  $tarAfter = @(Get-ChildItem (Join-Path $cr '_backups\nas_image_tars') | ForEach-Object Name | Sort-Object)
  $lockAfter = @(Get-ChildItem (Join-Path $cr '_backups\candidate_locks')).Count
  $imageFailures = @(((Get-Content $planJson -Raw | ConvertFrom-Json).applyResults) | Where-Object { $_.Target -like 'analytics-analytics-*' -and $_.Result -like 'FAILED*' }).Count
  Add-Result 'cleanup: Apply removes only planned files; images refused in fixture mode' (($tarAfter.Count -eq 6) -and ($tarAfter -notcontains 'analytics_images_analytics_20261010_000000.tar') -and ($lockAfter -eq 3) -and ($imageFailures -eq 2)) ("tars=" + $tarAfter.Count + " locks=" + $lockAfter + " imageRefused=" + $imageFailures)
  $other = Join-Path $T 'otherfolder'; New-Item -ItemType Directory -Path (Join-Path $other 'docker') -Force | Out-Null
  'ANALYTICS_IMAGE_TAG=analytics_20261010_000000' | Set-Content (Join-Path $other 'docker\analytics.master.lock')
  $refPlan = Join-Path $T 'plan_ref.json'
  $refArgs = @($cleanArgs[0..($cleanArgs.Count - 3)]) + @('-ReferenceRoot', $other, '-OutJson', $refPlan)
  & pwsh -NoProfile -File (Join-Path $root 'scripts\analytics_lifecycle_cleanup.ps1') @refArgs 2>&1 | Out-Null
  $refDel = @(((Get-Content $refPlan -Raw | ConvertFrom-Json).plan) | Where-Object { $_.Action -eq 'DELETE' -and $_.Kind -eq 'image' }).Count
  Add-Result 'cleanup: tags referenced by another folder lock are protected' ($refDel -eq 0) ("imageDelete=" + $refDel)
  $dockerCalls = if (Test-Path $dockerLog) { @(Get-Content $dockerLog).Count } else { 0 }
  Add-Result 'cleanup: docker never called in fixture mode' ($dockerCalls -eq 0) ("docker_calls=" + $dockerCalls)

  # 6) artifact locations and rehearsal scope (static)
  $bc = Get-Content -LiteralPath (Join-Path $root 'scripts\analytics_build_candidate.ps1') -Raw
  Add-Result 'build_candidate: lock copies go to _backups\candidate_locks' (($bc -match "Kind 'candidate_locks'") -and ($bc -notmatch 'docker\\\\analytics\.candidate\.\{0\}\.lock')) ''
  $dp = Get-Content -LiteralPath (Join-Path $root 'scripts\deploy-analytics-nas.ps1') -Raw
  Add-Result 'deploy-nas: tar goes to _backups\nas_image_tars' (($dp -match "Kind 'nas_image_tars'\) \`$tarName") -and ($dp -notmatch 'Join-Path \$repoRoot \$tarName')) ''
  $rh = Get-Content -LiteralPath (Join-Path $root 'scripts\analytics_standard_rebuild_repeatability_rehearsal.ps1') -Raw
  Add-Result 'rehearsal: down removes its own volumes, project-scoped' (($rh -match 'down --volumes --remove-orphans') -and ($rh -match "notlike 'analytics_rehearsal_\*'")) ''
  $cb = Get-Content -LiteralPath (Join-Path $root 'docker\analytics.candidate-build.yml') -Raw
  Add-Result 'candidate-build: image labels' (([regex]::Matches($cb, 'erp2.project: analytics')).Count -eq 2) ''
  foreach ($rt in @('analytics.master.yml', 'analytics.local.yml', 'analytics.nas.master.yml')) {
    $diff = (& git -C $branchRoot diff --name-only canonical/main -- ('docker/' + $rt))
    Add-Result ("runtime compose unchanged: " + $rt) (-not $diff) ''
  }
} finally {
  $env:PATH = $savedPath
  if ($null -eq $savedRecord) { Remove-Item Env:\ERP2_ANALYTICS_RUNTIME_ROOT_FILE -ErrorAction SilentlyContinue } else { $env:ERP2_ANALYTICS_RUNTIME_ROOT_FILE = $savedRecord }
  Remove-Item -LiteralPath $T -Recurse -Force -ErrorAction SilentlyContinue
}

$results | Format-Table -AutoSize | Out-String -Width 220 | Write-Host
$failed = @($results | Where-Object { -not $_.Pass }).Count
Write-Host ("lifecycle_guards: {0} cases, {1} failed" -f $results.Count, $failed)
if ($failed -gt 0) { exit 1 }
