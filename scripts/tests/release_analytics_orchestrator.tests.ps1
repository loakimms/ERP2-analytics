param()

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$repo = (Resolve-Path (Join-Path (Split-Path -Parent $PSCommandPath) '..\..')).Path
$script = Join-Path $repo 'scripts\release-analytics.ps1'
$syntax = Join-Path $repo 'scripts\check-powershell-syntax.ps1'
$results = New-Object System.Collections.Generic.List[object]

function Add-Result([string] $Case, [bool] $Pass, [string] $Evidence) {
  $script:results.Add([pscustomobject]@{ Case = $Case; Pass = $Pass; Evidence = $Evidence })
}
function Expect-PrepareRequiresApprovedFiles {
  try {
    & $script -Mode Prepare -CandidateTag 'analytics_20991231_235959' -SkipBuild | Out-Null
    Add-Result 'prepare: approved files required before creating a candidate' $false 'no error'
  } catch {
    $message = $_.Exception.Message
    Add-Result 'prepare: approved files required before creating a candidate' ($message -match 'HOLD_APPROVED_FILES_REQUIRED') $message
  }
}

try {
  & pwsh -NoProfile -ExecutionPolicy Bypass -File $syntax $script
  Add-Result 'syntax: release-analytics.ps1' ($LASTEXITCODE -eq 0) 'parser OK'
} catch {
  Add-Result 'syntax: release-analytics.ps1' $false $_.Exception.Message
}

Expect-PrepareRequiresApprovedFiles

$scriptText = Get-Content -LiteralPath $script -Raw -Encoding UTF8
Add-Result 'deploy: owner approval guard is present' ($scriptText -match 'HOLD_OWNER_DEPLOY_APPROVAL_REQUIRED') 'static guard'
Add-Result 'deploy: owner approval token guard is present' ($scriptText -match 'HOLD_OWNER_DEPLOY_APPROVAL_TOKEN_REQUIRED') 'static guard'
Add-Result 'deploy: local verification guard is present' ($scriptText -match 'HOLD_RELEASE_TAG_NOT_LOCALLY_VERIFIED') 'static guard'
Add-Result 'deploy: image digest guard is present' ($scriptText -match 'HOLD_RELEASE_DIGEST_MISMATCH' -and $scriptText -match 'HOLD_RELEASE_DIGEST_REQUIRED') 'static guard'
Add-Result 'prepare: NAS VerifyOnly path is present' ($scriptText -match 'deploy-analytics-nas.ps1' -and $scriptText -match 'nasVerifyOnlyStatus') 'static guard'

$results | Format-Table -AutoSize -Wrap Case, Pass, Evidence | Out-String -Width 180 | Write-Host
$failed = @($results | Where-Object { -not $_.Pass })
Write-Host ("RESULT: {0}/{1} PASS" -f ($results.Count - $failed.Count), $results.Count)
if ($failed.Count -gt 0) { exit 1 }
