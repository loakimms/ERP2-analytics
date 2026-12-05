param(
	[string]$HostAgentPath = (Join-Path $PSScriptRoot "host-agent.ps1")
)

# Exercises the collector worker intent / DPAPI helpers in an isolated temp directory.
# No worker process is started: process lookup and launch are replaced with recorders.

$ErrorActionPreference = "Stop"
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $HostAgentPath), [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count -gt 0) { throw ("host-agent parse errors: " + $parseErrors.Count) }
foreach ($fn in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
	Invoke-Expression $fn.Extent.Text
}
$script:LegacyPlaintextConfigKeys = @("bearerToken", "collectorToken")
$script:CollectorIdleStates = @("STARTED", "POLLING", "POLLING_RETRY", "ERROR", "AUTH_EXPIRED", "AUTH_REQUIRED", "PAUSED_FOR_MENU_SYNC")
$script:HostChromeUserDataDir = ""
$script:HostChromeProfileDir = "Default"
$script:HostChromeProfileLabel = ""
$AgentVersion = "test"
$AgentManageNo = "test"
$Port = 59999
$UserDataDir = Join-Path ([IO.Path]::GetTempPath()) ("host-agent-intent-test-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $UserDataDir | Out-Null

$realWorkerCount = Get-CollectorWorkerProcessCount
$script:FakeWorkers = @()
$script:StartCalls = New-Object System.Collections.Generic.List[hashtable]
function Get-CollectorWorkerProcesses { return @($script:FakeWorkers) }
function Get-CollectorWorkerProcessCount { return [int]@($script:FakeWorkers).Count }
function Start-CollectorBackgroundWorkerProcess([string]$ApiBaseUrl, [string]$DeviceId, [string]$ChromeUserDataDir, [string]$ChromeProfileDir, [string]$ChromeProfileLabel) {
	$script:StartCalls.Add(@{ apiBaseUrl = $ApiBaseUrl; deviceId = $DeviceId }) | Out-Null
	return [pscustomobject]@{ Id = 0 }
}
function Write-Info([string]$m) {}
function Write-Warn([string]$m) {}

$failures = New-Object System.Collections.Generic.List[string]
function Assert-True([bool]$Condition, [string]$Name) {
	if ($Condition) { Write-Host ("PASS " + $Name) } else { Write-Host ("FAIL " + $Name); $failures.Add($Name) | Out-Null }
}
function Invoke-Restore {
	$script:LastCollectorRestoreAttemptUtc = [DateTime]::MinValue
	$script:StartCalls.Clear()
	Restore-CollectorBackgroundWorkerFromIntent "test"
	return $script:StartCalls.Count
}

$fakeSecret = "unit-test-collector-secret-" + [guid]::NewGuid().ToString("N")
$configPath = Join-Path $UserDataDir "collector-background.config.json"
try {
	Assert-True ($realWorkerCount -eq 0) "worker_count_is_zero_not_lookup_failure"
	$protected = Protect-CollectorSecret $fakeSecret
	Assert-True (-not [string]::IsNullOrWhiteSpace($protected) -and -not $protected.Contains($fakeSecret)) "dpapi_protected_value_hides_secret"
	Assert-True ((Unprotect-CollectorSecret $protected) -eq $fakeSecret) "dpapi_roundtrip_current_user"
	Assert-True ((Unprotect-CollectorSecret "not-a-dpapi-blob") -eq "") "dpapi_invalid_blob_returns_empty"

	Write-BackgroundConfig @{ apiBaseUrl = "http://localhost:5189"; deviceId = "dev-1"; bearerToken = $fakeSecret; collectorToken = $fakeSecret; collectorTokenProtected = $protected; desiredState = "RUNNING" }
	$raw = Get-Content -LiteralPath $configPath -Raw
	Assert-True (-not $raw.Contains($fakeSecret)) "config_never_contains_plaintext_token"

	Assert-True ((Invoke-Restore) -eq 1) "restore_starts_worker_when_intent_running"
	Assert-True ($script:StartCalls.Count -eq 1 -and $script:StartCalls[0].apiBaseUrl -eq "http://localhost:5189" -and $script:StartCalls[0].deviceId -eq "dev-1") "restore_keeps_server_and_device_id"

	$script:FakeWorkers = @([pscustomobject]@{ ProcessId = 1 })
	Assert-True ((Invoke-Restore) -eq 0) "restore_skips_when_worker_already_running"
	$script:FakeWorkers = @()

	$script:LastCollectorRestoreAttemptUtc = [DateTime]::UtcNow
	$script:StartCalls.Clear()
	Restore-CollectorBackgroundWorkerFromIntent "test"
	Assert-True ($script:StartCalls.Count -eq 0) "restore_is_throttled"

	Set-BackgroundIntent "STOPPED" "user_stopped"
	$cfg = Read-BackgroundConfig
	Assert-True ($cfg["desiredState"] -eq "STOPPED" -and -not $cfg.ContainsKey("collectorTokenProtected")) "user_stop_records_intent_and_drops_token"
	Assert-True ((Invoke-Restore) -eq 0) "restore_respects_user_stop"

	Write-BackgroundConfig @{ apiBaseUrl = "http://localhost:5189"; deviceId = "dev-1"; collectorTokenProtected = $protected; desiredState = "RUNNING" }
	Set-BackgroundIntent "AUTH_REQUIRED" "collector_auth_rejected"
	Assert-True ((Invoke-Restore) -eq 0) "restore_skips_after_auth_required"

	Write-BackgroundConfig @{ apiBaseUrl = "http://localhost:5189"; deviceId = "dev-1"; collectorTokenProtected = $protected; desiredState = "RUNNING" }
	Stop-CollectorBackgroundProcess -Reason "agent_update" -KeepIntent | Out-Null
	$cfg = Read-BackgroundConfig
	Assert-True ($cfg["desiredState"] -eq "RUNNING" -and $cfg.ContainsKey("collectorTokenProtected")) "agent_update_stop_keeps_intent"
	Assert-True ((Invoke-Restore) -eq 1) "restore_after_agent_update"

	[IO.File]::WriteAllText($configPath, (@{ apiBaseUrl = "http://localhost:5189"; deviceId = "dev-1"; bearerToken = $fakeSecret; collectorToken = $fakeSecret } | ConvertTo-Json))
	Assert-True ((Invoke-Restore) -eq 0) "legacy_plaintext_config_is_not_reused"
	Assert-True (-not (Get-Content -LiteralPath $configPath -Raw).Contains($fakeSecret)) "legacy_plaintext_config_is_scrubbed"

	Write-BackgroundStatus @{ running = $true; state = "SCRAPING_REVIEWS" }
	[IO.File]::WriteAllText((Join-Path $UserDataDir "collector-background.pid"), [string]$PID)
	Assert-True (Test-CollectorWorkerBusy) "busy_worker_detected"
	Write-BackgroundStatus @{ running = $true; state = "POLLING" }
	Assert-True (-not (Test-CollectorWorkerBusy)) "idle_worker_not_busy"
} finally {
	try { Remove-Item -LiteralPath $UserDataDir -Recurse -Force -ErrorAction SilentlyContinue } catch {}
}

if ($failures.Count -gt 0) {
	Write-Host ("FAILED: " + ($failures -join ", "))
	exit 1
}
Write-Host "ALL PASS"
