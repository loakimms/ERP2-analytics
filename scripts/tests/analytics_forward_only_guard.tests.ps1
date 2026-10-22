# DRYRUN_FORWARD_ONLY_GUARD_DYNAMIC_BASELINE_V1 tests.
# Read-only against the repo: pointer, locks, fixtures and candidates are never written.
#   pwsh -NoProfile -File scripts/tests/analytics_forward_only_guard.tests.ps1
#   pwsh -NoProfile -File scripts/tests/analytics_forward_only_guard.tests.ps1 -Mutations
param(
  [string] $GuardPath = '',
  [string] $ReportPath = '',
  [switch] $Mutations
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $GuardPath) { $GuardPath = Join-Path $repoRoot 'scripts\analytics_forward_only_guard.ps1' }

if ($Mutations) {
  # Each mutation is applied to a temporary copy of the guard; the tests must fail against it.
  $realGuard = Join-Path $repoRoot 'scripts\analytics_forward_only_guard.ps1'
  $realShaBefore = (Get-FileHash -LiteralPath $realGuard -Algorithm SHA256).Hash.ToLowerInvariant()
  $mutationDefs = @(
    @{ Id = 'M1_resolve_always_current_baseline'; Edits = @(
        @{ Old = "if (`$value -notmatch ('^' + `$script:DryRunPlaceholderPattern + '`$')) { continue }"; New = '' },
        @{ Old = "if (`$value -ne `$spec.Token) {"; New = 'if ($false) {' }) },
    @{ Id = 'M2_tamper_noop'; Edits = @(
        @{ Old = "foreach (`$k in `$Values.Keys) { `$copy.`$k = [string]`$Values[`$k] }"; New = '' }) },
    @{ Id = 'M3_base_identity_check_removed'; Edits = @(
        @{ Old = "  Assert-CandidateBaseIdentity -Baseline `$Baseline -BaseRuntimeTag `$baseTag -BaseSourceManifestSha256 `$baseSha"; New = '' }) },
    @{ Id = 'M4_unresolved_check_noop'; Edits = @(
        @{ Old = "if (`$json -match `$script:DryRunPlaceholderPattern) {"; New = 'if ($false) {' }) },
    @{ Id = 'M5_wrong_tag_equals_current'; Edits = @(
        @{ Old = "return @{ Tag = `$previous; Source = 'previousProductionBaseline' }"; New = "return @{ Tag = `$Baseline.RuntimeTag; Source = 'previousProductionBaseline' }" }) },
    @{ Id = 'M6_consistency_check_noop'; Edits = @(
        @{ Old = "if (`$pointerSha -ne `$FrozenPointerSha256 -or"; New = 'if ($false -and' }) }
  )
  $tmpDir = Join-Path ([IO.Path]::GetTempPath()) ('ffog_mut_' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null
  $original = [IO.File]::ReadAllText($realGuard)
  $mutResults = @()
  try {
    foreach ($def in $mutationDefs) {
      $text = $original
      foreach ($e in $def.Edits) {
        $idx = $text.IndexOf($e.Old)
        if ($idx -lt 0 -or $text.IndexOf($e.Old, $idx + 1) -ge 0) { throw ("mutation anchor not unique/found: " + $def.Id + " :: " + $e.Old) }
        $text = $text.Replace($e.Old, $e.New)
      }
      $mPath = Join-Path $tmpDir ($def.Id + '.ps1')
      [IO.File]::WriteAllText($mPath, $text, (New-Object System.Text.UTF8Encoding($true)))
      $rPath = Join-Path $tmpDir ($def.Id + '.json')
      & pwsh -NoProfile -File $PSCommandPath -GuardPath $mPath -ReportPath $rPath *> $null
      $code = $LASTEXITCODE
      $failed = @()
      if (Test-Path -LiteralPath $rPath) { $failed = @((Get-Content -LiteralPath $rPath -Raw | ConvertFrom-Json).failed) }
      $mutResults += [pscustomobject]@{ mutation = $def.Id; exitCode = $code; killed = ($code -ne 0); failedTests = ($failed -join ',') }
    }
  } finally {
    Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
  }
  $realShaAfter = (Get-FileHash -LiteralPath $realGuard -Algorithm SHA256).Hash.ToLowerInvariant()
  $mutResults | Format-Table -AutoSize | Out-String -Width 300 | Write-Host
  $survived = @($mutResults | Where-Object { -not $_.killed })
  $guardUnchanged = ($realShaBefore -eq $realShaAfter)
  Write-Host ("realGuardSha before=" + $realShaBefore + " after=" + $realShaAfter + " unchanged=" + $guardUnchanged)
  if ($ReportPath) {
    [pscustomobject]@{ mutations = $mutResults; survived = $survived.Count; realGuardShaBefore = $realShaBefore; realGuardShaAfter = $realShaAfter } |
      ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $ReportPath -Encoding utf8
  }
  if ($survived.Count -gt 0 -or -not $guardUnchanged) { exit 1 }
  exit 0
}

. $GuardPath

$fixDir = Join-Path $repoRoot 'calibration\review\analytics-forward-only-production-baseline-and-rebuild-guard-v1\fixtures'
$okFx = Join-Path $fixDir 'approved-overlay.json'
$badFx = Join-Path $fixDir 'unexpected-file.json'
$tmp = Join-Path ([IO.Path]::GetTempPath()) ('ffog_test_' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null

$X = @{ RuntimeTag = 'analytics_20990101_000001'; SourceManifestSha256 = ('ab' * 32); Previous = 'analytics_20981231_000001' }
$Y = @{ RuntimeTag = 'analytics_20990202_000002'; SourceManifestSha256 = ('cd' * 32); Previous = 'analytics_20990101_000001' }

$script:cases = New-Object System.Collections.Generic.List[object]
function Test-Case([string] $Id, [string] $Name, [scriptblock] $Body) {
  $ok = $false
  $detail = ''
  try {
    $r = & $Body
    $ok = ($r -eq $true)
    if (-not $ok) { $detail = 'assertion returned ' + [string]$r }
  } catch {
    $detail = 'exception: ' + $_.Exception.Message
  }
  $script:cases.Add([pscustomobject]@{ id = $Id; name = $Name; pass = $ok; detail = $detail })
}

# Message of the real check, or 'PASS' when it does not throw.
function Get-CheckOutcome($Manifest, [hashtable] $Baseline) {
  try { Assert-ApprovedChangeManifestSafe -Manifest $Manifest -Baseline $Baseline; return 'PASS' }
  catch { return ('' + $_.Exception.Message) }
}
function Test-Regression([string] $Outcome) { return ($Outcome -like 'FAIL_PRODUCTION_BASELINE_REGRESSION:*') }
function Write-TempManifest([string] $Name, $Object) {
  $p = Join-Path $tmp $Name
  $Object | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $p -Encoding utf8
  return $p
}

$fxHashBefore = @((Get-FileHash $okFx).Hash, (Get-FileHash $badFx).Hash) -join '|'

try {
  # 1. normal
  Test-Case 'T01a' 'approved fixture resolves and passes (baseline X)' {
    (Get-CheckOutcome (Resolve-DryRunFixture -Path $okFx -Baseline $X) $X) -eq 'PASS'
  }
  Test-Case 'T01b' 'unexpected fixture resolves and is BUILD_BLOCKED (baseline X)' {
    (Get-CheckOutcome (Resolve-DryRunFixture -Path $badFx -Baseline $X) $X) -like 'BUILD_BLOCKED:*'
  }
  Test-Case 'T01c' 'fixtures pass against the real CURRENT_PRODUCTION_BASELINE (read-only)' {
    $R = Assert-CurrentProductionBaselineIntegrity -RepoRoot $repoRoot
    ((Get-CheckOutcome (Resolve-DryRunFixture -Path $okFx -Baseline $R) $R) -eq 'PASS') -and
    ((Get-CheckOutcome (Resolve-DryRunFixture -Path $badFx -Baseline $R) $R) -like 'BUILD_BLOCKED:*')
  }

  # 2. baseline X -> Y without editing fixtures
  Test-Case 'T02a' 'baseline Y: same fixture files pass with Y values' {
    $m = Resolve-DryRunFixture -Path $okFx -Baseline $Y
    ($m.baseRuntimeTag -eq $Y.RuntimeTag) -and ($m.baseSourceManifestSha256 -eq $Y.SourceManifestSha256) -and ((Get-CheckOutcome $m $Y) -eq 'PASS') -and
    ((Get-CheckOutcome (Resolve-DryRunFixture -Path $badFx -Baseline $Y) $Y) -like 'BUILD_BLOCKED:*')
  }
  Test-Case 'T02b' 'manifest resolved for X is blocked under Y (no mixing)' {
    Test-Regression (Get-CheckOutcome (Resolve-DryRunFixture -Path $okFx -Baseline $X) $Y)
  }

  # 3. wrong tag / sha / both: resolve normally, then tamper, then the real check must block
  Test-Case 'T03a' 'wrong tag = previousProductionBaseline is blocked' {
    $w = Get-DryRunWrongBaseTag -Baseline $X
    $t = New-DryRunTamperedManifest -Manifest (Resolve-DryRunFixture -Path $okFx -Baseline $X) -Values @{ baseRuntimeTag = $w.Tag }
    ($w.Source -eq 'previousProductionBaseline') -and ($w.Tag -eq $X.Previous) -and ($t.baseRuntimeTag -eq $X.Previous) -and (Test-Regression (Get-CheckOutcome $t $X))
  }
  Test-Case 'T03b' 'no previous baseline: synthetic tag differs from current and is blocked' {
    $B = @{ RuntimeTag = $X.RuntimeTag; SourceManifestSha256 = $X.SourceManifestSha256; Previous = $null }
    $w = Get-DryRunWrongBaseTag -Baseline $B
    $t = New-DryRunTamperedManifest -Manifest (Resolve-DryRunFixture -Path $okFx -Baseline $B) -Values @{ baseRuntimeTag = $w.Tag }
    ($w.Source -eq 'synthetic_dryrun_only') -and ($w.Tag -ne $B.RuntimeTag) -and ($t.baseRuntimeTag -eq $w.Tag) -and (Test-Regression (Get-CheckOutcome $t $B))
  }
  Test-Case 'T03c' 'previous equal to current falls back to synthetic tag' {
    $B = @{ RuntimeTag = $X.RuntimeTag; SourceManifestSha256 = $X.SourceManifestSha256; Previous = $X.RuntimeTag }
    $w = Get-DryRunWrongBaseTag -Baseline $B
    ($w.Source -eq 'synthetic_dryrun_only') -and ($w.Tag -ne $B.RuntimeTag)
  }
  Test-Case 'T03d' 'wrong sha (one char) is blocked' {
    $ws = Get-DryRunWrongManifestSha -Sha $X.SourceManifestSha256
    $t = New-DryRunTamperedManifest -Manifest (Resolve-DryRunFixture -Path $okFx -Baseline $X) -Values @{ baseSourceManifestSha256 = $ws }
    ($ws -ne $X.SourceManifestSha256) -and ($ws.Length -eq 64) -and ($t.baseSourceManifestSha256 -eq $ws) -and (Test-Regression (Get-CheckOutcome $t $X))
  }
  Test-Case 'T03e' 'wrong tag and sha together are blocked' {
    $t = New-DryRunTamperedManifest -Manifest (Resolve-DryRunFixture -Path $okFx -Baseline $X) -Values @{ baseRuntimeTag = (Get-DryRunWrongBaseTag -Baseline $X).Tag; baseSourceManifestSha256 = (Get-DryRunWrongManifestSha -Sha $X.SourceManifestSha256) }
    Test-Regression (Get-CheckOutcome $t $X)
  }
  Test-Case 'T03f' 'gate result helper reflects the real check (blocked vs not blocked)' {
    $m = Resolve-DryRunFixture -Path $okFx -Baseline $X
    $t = New-DryRunTamperedManifest -Manifest $m -Values @{ baseRuntimeTag = (Get-DryRunWrongBaseTag -Baseline $X).Tag }
    ((Get-DryRunWrongBaselineGateResult -Manifest $t -Baseline $X) -eq 'FAIL_PRODUCTION_BASELINE_REGRESSION') -and
    ((Get-DryRunWrongBaselineGateResult -Manifest $m -Baseline $X) -eq 'FAIL_WRONG_BASELINE_NOT_BLOCKED')
  }
  Test-Case 'T03g' 'tampering does not modify the resolved source manifest' {
    $m = Resolve-DryRunFixture -Path $okFx -Baseline $X
    $null = New-DryRunTamperedManifest -Manifest $m -Values @{ baseRuntimeTag = 'analytics_11111111_111111' }
    $m.baseRuntimeTag -eq $X.RuntimeTag
  }

  # 4. UNEXPECTED is never allowed
  Test-Case 'T04a' 'UNEXPECTED with correct baseline -> BUILD_BLOCKED' {
    (Get-CheckOutcome (Resolve-DryRunFixture -Path $badFx -Baseline $X) $X) -like 'BUILD_BLOCKED: UNEXPECTED=*'
  }
  Test-Case 'T04b' 'UNEXPECTED with wrong baseline -> FAIL_PRODUCTION_BASELINE_REGRESSION' {
    $t = New-DryRunTamperedManifest -Manifest (Resolve-DryRunFixture -Path $badFx -Baseline $X) -Values @{ baseRuntimeTag = (Get-DryRunWrongBaseTag -Baseline $X).Tag; baseSourceManifestSha256 = (Get-DryRunWrongManifestSha -Sha $X.SourceManifestSha256) }
    Test-Regression (Get-CheckOutcome $t $X)
  }

  # 5. literal (stale) values are not rewritten
  Test-Case 'T05' 'literal stale baseline stays literal and is blocked' {
    $o = Read-ApprovedChangeManifest -Path $okFx
    $o.baseRuntimeTag = 'analytics_20260921_005100'
    $o.baseSourceManifestSha256 = ('0f' * 32)
    $p = Write-TempManifest 'literal-stale.json' $o
    $m = Resolve-DryRunFixture -Path $p -Baseline $X
    ($m.baseRuntimeTag -eq 'analytics_20260921_005100') -and ($m.baseSourceManifestSha256 -eq ('0f' * 32)) -and (Test-Regression (Get-CheckOutcome $m $X))
  }

  # 6. tokens in a real candidate manifest are blocked by the production path (no resolver there)
  foreach ($cand in @('analytics_20261022_230805', 'analytics_20261022_232608')) {
    Test-Case ('T06_' + $cand) ('token in real candidate manifest is blocked by Assert-ProductionRebuildPreflight: ' + $cand) {
      $snap = Join-Path $repoRoot ('releases\_candidates\' + $cand)
      $realMan = Join-Path $snap 'manifests\approved-change-manifest.json'
      $shaBefore = (Get-FileHash $realMan).Hash
      $o = Read-ApprovedChangeManifest -Path $realMan
      $o.baseRuntimeTag = '__CURRENT_BASELINE_RUNTIME_TAG__'
      $o.baseSourceManifestSha256 = '__CURRENT_BASELINE_MANIFEST_SHA256__'
      $p = Write-TempManifest ('token-' + $cand + '.json') $o
      $outcome = ''
      try {
        Assert-ProductionRebuildPreflight -RepoRoot $repoRoot -CandidateSnapshot $snap -ApprovedChangeManifest $p -Entrypoint 'tests' | Out-Null
        $outcome = 'PASS'
      } catch { $outcome = '' + $_.Exception.Message }
      (Test-Regression $outcome) -and ((Get-FileHash $realMan).Hash -eq $shaBefore)
    }
  }

  # 7. unknown classification
  Test-Case 'T07' 'unknown classification -> FAIL_UNEXPECTED_CANDIDATE_DIFF_NOT_BLOCKED' {
    $m = Resolve-DryRunFixture -Path $okFx -Baseline $X
    @($m.files)[0].classification = 'APPROVED_MAYBE'
    (Get-CheckOutcome $m $X) -like 'FAIL_UNEXPECTED_CANDIDATE_DIFF_NOT_BLOCKED:*'
  }

  # 8. placeholder hygiene
  Test-Case 'T08a' 'unregistered placeholder is rejected' {
    $o = Read-ApprovedChangeManifest -Path $okFx
    $o.baseRuntimeTag = '__CURRENT_BASELINE_TAG__'
    $p = Write-TempManifest 'unknown-token.json' $o
    try { $null = Resolve-DryRunFixture -Path $p -Baseline $X; $false } catch { ('' + $_.Exception.Message) -like 'FAIL_DRYRUN_FIXTURE_UNKNOWN_PLACEHOLDER:*' }
  }
  Test-Case 'T08b' 'token in the wrong field is rejected' {
    $o = Read-ApprovedChangeManifest -Path $okFx
    $o.baseSourceManifestSha256 = '__CURRENT_BASELINE_RUNTIME_TAG__'
    $p = Write-TempManifest 'wrong-field-token.json' $o
    try { $null = Resolve-DryRunFixture -Path $p -Baseline $X; $false } catch { ('' + $_.Exception.Message) -like 'FAIL_DRYRUN_FIXTURE_UNKNOWN_PLACEHOLDER:*' }
  }
  Test-Case 'T08c' 'leftover placeholder elsewhere is rejected' {
    $o = Read-ApprovedChangeManifest -Path $okFx
    @($o.files)[0].relativePath = '__CURRENT_BASELINE_RUNTIME_TAG__'
    $p = Write-TempManifest 'leftover-token.json' $o
    try { $null = Resolve-DryRunFixture -Path $p -Baseline $X; $false } catch { ('' + $_.Exception.Message) -like 'FAIL_DRYRUN_FIXTURE_PLACEHOLDER_UNRESOLVED:*' }
  }

  # 9. frozen baseline: a pointer change during the run is HOLD
  Test-Case 'T09' 'pointer change during DryRun -> HOLD_BASELINE_CHANGED_DURING_DRYRUN' {
    $root = Join-Path $tmp 'fakeRoot'
    New-Item -ItemType Directory -Force -Path (Join-Path $root 'governance'), (Join-Path $root 'releases\snapA\manifests') | Out-Null
    $manPath = Join-Path $root 'releases\snapA\manifests\source-manifest.json'
    Set-Content -LiteralPath $manPath -Value '{"files":[]}' -Encoding utf8
    $manSha = (Get-FileHash -LiteralPath $manPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $pointer = Join-Path $root 'governance\CURRENT_PRODUCTION_BASELINE.json'
    $ptr = [ordered]@{ runtimeTag = 'analytics_20990101_000001'; sourceSnapshot = 'releases\snapA'; sourceManifest = 'releases\snapA\manifests\source-manifest.json'; sourceManifestSha256 = $manSha; webImageDigest = 'sha256:w'; apiImageDigest = 'sha256:a'; status = 'CANONICAL_PRODUCTION_BASELINE'; previousProductionBaseline = $null }
    $ptr | ConvertTo-Json | Set-Content -LiteralPath $pointer -Encoding utf8
    $frozen = Assert-CurrentProductionBaselineIntegrity -RepoRoot $root
    $frozenSha = Get-FileSha256Hex $frozen.PointerPath
    Assert-DryRunBaselineUnchanged -RepoRoot $root -Frozen $frozen -FrozenPointerSha256 $frozenSha
    $ptr.runtimeTag = 'analytics_20990202_000002'
    $ptr | ConvertTo-Json | Set-Content -LiteralPath $pointer -Encoding utf8
    $held = $false
    try { Assert-DryRunBaselineUnchanged -RepoRoot $root -Frozen $frozen -FrozenPointerSha256 $frozenSha } catch { $held = (('' + $_.Exception.Message) -like 'HOLD_BASELINE_CHANGED_DURING_DRYRUN:*') }
    $ptr.runtimeTag = 'analytics_20990101_000001'
    $ptr.previousProductionBaseline = 'analytics_20981231_000001'
    $ptr | ConvertTo-Json | Set-Content -LiteralPath $pointer -Encoding utf8
    $heldOther = $false
    try { Assert-DryRunBaselineUnchanged -RepoRoot $root -Frozen $frozen -FrozenPointerSha256 $frozenSha } catch { $heldOther = (('' + $_.Exception.Message) -like 'HOLD_BASELINE_CHANGED_DURING_DRYRUN:*') }
    $held -and $heldOther
  }

  Test-Case 'T10' 'fixture files unchanged by the test run' {
    (@((Get-FileHash $okFx).Hash, (Get-FileHash $badFx).Hash) -join '|') -eq $fxHashBefore
  }
} finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

$script:cases | Format-Table id, pass, name, detail -AutoSize -Wrap | Out-String -Width 300 | Write-Host
$failed = @($script:cases | Where-Object { -not $_.pass } | ForEach-Object { $_.id })
Write-Host ("TOTAL=" + $script:cases.Count + " PASS=" + ($script:cases.Count - $failed.Count) + " FAIL=" + $failed.Count)
if ($ReportPath) {
  [pscustomobject]@{ guard = $GuardPath; total = $script:cases.Count; failed = $failed; cases = $script:cases } |
    ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $ReportPath -Encoding utf8
}
exit $failed.Count
