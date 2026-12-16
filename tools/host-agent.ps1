param(
	[int]$Port = 9230,
	[int]$CdpPort = 9223,
	[string]$UserDataDir = (Join-Path $env:LOCALAPPDATA "ERP2-Analytics-HostChrome"),
	[switch]$BackgroundWorker = $false,
	[string]$WorkerApiBaseUrl = "",
	[string]$WorkerDeviceId = "",
	[string]$WorkerHostChromeUserDataDir = "",
	[string]$WorkerChromeProfileDir = "Default",
	[string]$WorkerChromeProfileLabel = "",
	[switch]$UpdatesRetention = $false,
	[switch]$Apply = $false
)

$ErrorActionPreference = "Stop"
$script:CollectorWorkerToken = ""
$script:HostAgentSelfUpdateInFlight = $null
$script:HostChromeUserDataDir = [string]($WorkerHostChromeUserDataDir ?? "")
if ([string]::IsNullOrWhiteSpace($script:HostChromeUserDataDir)) { $script:HostChromeUserDataDir = $UserDataDir }
$script:HostChromeUserDataDir = [Environment]::ExpandEnvironmentVariables($script:HostChromeUserDataDir)
try { $script:HostChromeUserDataDir = [IO.Path]::GetFullPath($script:HostChromeUserDataDir) } catch {}
$script:HostChromeProfileDir = [string]($WorkerChromeProfileDir ?? "Default")
if ([string]::IsNullOrWhiteSpace($script:HostChromeProfileDir)) { $script:HostChromeProfileDir = "Default" }
$script:HostChromeProfileLabel = [string]($WorkerChromeProfileLabel ?? "")

try {
	$defaultChromeRoot = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA "Google\Chrome\User Data")).TrimEnd("\")
	$requestedChromeRoot = [IO.Path]::GetFullPath($script:HostChromeUserDataDir).TrimEnd("\")
	if (
		$requestedChromeRoot.Equals($defaultChromeRoot, [StringComparison]::OrdinalIgnoreCase) -or
		$requestedChromeRoot.StartsWith($defaultChromeRoot + "\", [StringComparison]::OrdinalIgnoreCase)
	) {
		$profileSlugBase = if (-not [string]::IsNullOrWhiteSpace($script:HostChromeProfileLabel)) { $script:HostChromeProfileLabel } else { $script:HostChromeProfileDir }
		$profileSlug = ($profileSlugBase -replace '[^A-Za-z0-9._-]+', '-').Trim("-._")
		if ([string]::IsNullOrWhiteSpace($profileSlug)) { $profileSlug = "chrome-profile" }
		$script:HostChromeUserDataDir = Join-Path $env:LOCALAPPDATA ("ERP2-Analytics-HostChromeProfiles\" + $profileSlug)
		$script:HostChromeProfileDir = "Default"
	}
} catch {
	# If path normalization fails, keep the original value so the existing guard can fail closed.
}

function Write-Info([string]$m) { Write-Host ("[INFO] " + $m) -ForegroundColor Cyan }
function Write-Warn([string]$m) { Write-Host ("[WARN] " + $m) -ForegroundColor Yellow }

function Resolve-PowerShellExe {
	$candidates = New-Object 'System.Collections.Generic.List[string]'
	$pshomePwsh = $null
	$pshomeWindows = $null
	if (-not [string]::IsNullOrWhiteSpace($PSHOME)) {
		$pshomePwsh = Join-Path $PSHOME 'pwsh.exe'
		$pshomeWindows = Join-Path $PSHOME 'powershell.exe'
	}
	foreach ($value in @(
		$pshomePwsh,
		$pshomeWindows,
		"$env:ProgramFiles\PowerShell\7\pwsh.exe",
		"$env:ProgramFiles\PowerShell\6\pwsh.exe",
		"$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
	)) {
		if (-not [string]::IsNullOrWhiteSpace($value) -and -not $candidates.Contains($value)) { $candidates.Add($value) | Out-Null }
	}
	foreach ($candidate in $candidates) {
		if (Test-Path -LiteralPath $candidate) { return $candidate }
	}
	$pwshCmd = Get-Command pwsh -ErrorAction SilentlyContinue | Select-Object -First 1
	if ($pwshCmd -and $pwshCmd.Source) { return $pwshCmd.Source }
	$powershellCmd = Get-Command powershell -ErrorAction SilentlyContinue | Select-Object -First 1
	if ($powershellCmd -and $powershellCmd.Source) { return $powershellCmd.Source }
	throw "PowerShell executable was not found."
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).ProviderPath
$AgentVersion = "2026.12.17-seller-center-layout"
$AgentManageNo = "20261217-0930"
$HostAgentInstallMode = if (Test-Path -LiteralPath (Join-Path $repoRoot "CANONICAL_ROOT.txt")) { "repo" } else { "standalone" }

# The installer copies this block verbatim into its start/update/install scripts (web/scripts/sync-host-agent-installer.mjs).
# It must stay compatible with Windows PowerShell 5.1 and Set-StrictMode -Version Latest.
# >>> HOST_AGENT_LIFECYCLE_GUARD
$HostAgentLifecycleGuardScript = @'
function Get-HostAgentStateRoot {
	return (Join-Path $env:LOCALAPPDATA "ERP2-Analytics-HostAgent")
}

function Get-HostAgentJsonValue($Object, [string]$Name) {
	if ($null -eq $Object) { return $null }
	if ($Object -is [System.Collections.IDictionary]) {
		if ($Object.Contains($Name)) { return $Object[$Name] }
		return $null
	}
	$prop = $Object.PSObject.Properties[$Name]
	if ($null -eq $prop) { return $null }
	return $prop.Value
}

function Get-HostAgentProcessStartUnixMs([int]$ProcessId) {
	try {
		$proc = Get-Process -Id $ProcessId -ErrorAction Stop
		return [long]([DateTimeOffset]$proc.StartTime).ToUnixTimeMilliseconds()
	} catch {
		return [long]0
	}
}

function Test-HostAgentProcessIdentity($ProcessId, $StartUnixMs) {
	$procId = 0
	try { $procId = [int]$ProcessId } catch { return $false }
	if ($procId -le 0) { return $false }
	$proc = $null
	try { $proc = Get-Process -Id $procId -ErrorAction Stop } catch { return $false }
	$expected = [long]0
	try { $expected = [long]$StartUnixMs } catch { $expected = [long]0 }
	if ($expected -le 0) { return $true }
	try {
		$actual = [long]([DateTimeOffset]$proc.StartTime).ToUnixTimeMilliseconds()
		return ([Math]::Abs($actual - $expected) -lt 2000)
	} catch {
		# Start time unreadable: treat the process as alive so protection fails closed.
		return $true
	}
}

function Get-MenuSyncActivity {
	$markerPath = Join-Path (Get-HostAgentStateRoot) "menu-sync-running.json"
	if (-not (Test-Path -LiteralPath $markerPath -PathType Leaf)) { return @{ busy = $false; reason = "idle"; staleSuspected = $false } }
	$marker = $null
	try { $marker = (Get-Content -LiteralPath $markerPath -Raw -Encoding UTF8) | ConvertFrom-Json } catch { $marker = $null }
	if ($null -eq $marker) { return @{ busy = $true; reason = "menu_sync_marker_unreadable"; staleSuspected = $false } }
	$startedAt = [long]0
	try { $startedAt = [long](Get-HostAgentJsonValue $marker "startedAtUnixMs") } catch { $startedAt = [long]0 }
	$ageMs = [long]([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() - $startedAt)
	$staleSuspected = ($startedAt -gt 0 -and $ageMs -gt 7200000)
	$action = [string](Get-HostAgentJsonValue $marker "action")
	if (Test-HostAgentProcessIdentity (Get-HostAgentJsonValue $marker "childPid") (Get-HostAgentJsonValue $marker "childStartUnixMs")) {
		return @{ busy = $true; reason = "menu_sync_child_running"; action = $action; staleSuspected = $staleSuspected }
	}
	if (Test-HostAgentProcessIdentity (Get-HostAgentJsonValue $marker "agentPid") (Get-HostAgentJsonValue $marker "agentStartUnixMs")) {
		return @{ busy = $true; reason = "menu_sync_agent_running"; action = $action; staleSuspected = $staleSuspected }
	}
	return @{ busy = $false; reason = "stale_marker"; action = $action; staleSuspected = $staleSuspected }
}

function Enter-HostAgentLifecycleLock([int]$WaitSeconds = 0) {
	$root = Get-HostAgentStateRoot
	if (-not (Test-Path -LiteralPath $root)) { New-Item -ItemType Directory -Force -Path $root | Out-Null }
	$lockPath = Join-Path $root "host-agent-lifecycle.lock"
	$deadline = [DateTime]::UtcNow.AddSeconds([Math]::Max(0, $WaitSeconds))
	$reason = "host_agent_lifecycle_lock_held"
	while ($true) {
		$stream = $null
		try {
			$stream = [System.IO.File]::Open($lockPath, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
		} catch {
			$stream = $null
			$reason = "host_agent_lifecycle_lock_held"
		}
		if ($null -ne $stream) {
			$activity = Get-MenuSyncActivity
			if (-not $activity.busy) { return @{ ok = $true; stream = $stream; reason = "acquired" } }
			$reason = [string]$activity.reason
			try { $stream.Dispose() } catch {}
		}
		if ([DateTime]::UtcNow -ge $deadline) { return @{ ok = $false; stream = $null; reason = $reason } }
		Start-Sleep -Milliseconds 500
	}
}

function Exit-HostAgentLifecycleLock($Handle) {
	if ($null -eq $Handle) { return }
	$stream = Get-HostAgentJsonValue $Handle "stream"
	if ($null -ne $stream) { try { $stream.Dispose() } catch {} }
}

function Compare-HostAgentManageNo([string]$Left, [string]$Right) {
	if ([string]$Left -notmatch '^\d{8}-\d{4}$' -or [string]$Right -notmatch '^\d{8}-\d{4}$') { return $null }
	$c = [string]::CompareOrdinal([string]$Left, [string]$Right)
	if ($c -lt 0) { return -1 }
	if ($c -gt 0) { return 1 }
	return 0
}
'@
# <<< HOST_AGENT_LIFECYCLE_GUARD
. ([ScriptBlock]::Create($HostAgentLifecycleGuardScript))

$MenuSyncScriptNames = @(
	"menu-sync-local-export.ps1",
	"menu-sync-nas-push.ps1",
	"menu-sync-nas-import.ps1",
	"menu-sync-db-reconcile.ps1",
	"menu-sync-tracking-gap-analyze.ps1",
	"menu-sync-tracking-gap-push.ps1"
)
$MenuSyncScriptsManifestPath = Join-Path $repoRoot "menu-sync-scripts.manifest.json"
$script:MenuSyncRunContext = $null
$script:MenuSyncLastResponse = $null
$script:MenuSyncLastSummary = $null
$startScript = Join-Path $repoRoot "tools\\start-host-chrome.ps1"
$stopScript = Join-Path $repoRoot "tools\\stop-host-chrome.ps1"
$menuSyncExportScript = Join-Path $repoRoot "scripts\\menu-sync-local-export.ps1"
$menuSyncPushScript = Join-Path $repoRoot "scripts\\menu-sync-nas-push.ps1"
$menuSyncImportScript = Join-Path $repoRoot "scripts\\menu-sync-nas-import.ps1"
$menuSyncReconcileScript = Join-Path $repoRoot "scripts\\menu-sync-db-reconcile.ps1"
$menuSyncTrackingGapAnalyzeScript = Join-Path $repoRoot "scripts\\menu-sync-tracking-gap-analyze.ps1"
$menuSyncTrackingGapPushScript = Join-Path $repoRoot "scripts\\menu-sync-tracking-gap-push.ps1"
if (-not (Test-Path -LiteralPath $startScript)) { throw "Missing: $startScript" }
if (-not (Test-Path -LiteralPath $stopScript)) { throw "Missing: $stopScript" }
if (-not (Test-Path -LiteralPath $menuSyncExportScript)) { throw "Missing: $menuSyncExportScript" }
if (-not (Test-Path -LiteralPath $menuSyncPushScript)) { throw "Missing: $menuSyncPushScript" }
if (-not (Test-Path -LiteralPath $menuSyncImportScript)) { throw "Missing: $menuSyncImportScript" }
if (-not (Test-Path -LiteralPath $menuSyncReconcileScript)) { throw "Missing: $menuSyncReconcileScript" }
if (-not (Test-Path -LiteralPath $menuSyncTrackingGapAnalyzeScript)) { throw "Missing: $menuSyncTrackingGapAnalyzeScript" }
if (-not (Test-Path -LiteralPath $menuSyncTrackingGapPushScript)) { throw "Missing: $menuSyncTrackingGapPushScript" }

# 브라우저 Origin은 loopback 또는 사설망(NAS) 웹만 허용한다. 공개 인터넷 사이트와 "null" Origin은 거부한다.
# Origin 검사는 브라우저 요청 제한일 뿐 인증이 아니므로, Agent 업데이트는 HTTP로 받지 않는다(Update-AnalyticsHostAgent.ps1 전용).
function Test-AllowedBrowserOrigin([string]$Origin) {
	if ([string]::IsNullOrWhiteSpace($Origin)) { return $false }
	try { $uri = [Uri]$Origin } catch { return $false }
	if (-not $uri.IsAbsoluteUri -or $uri.Scheme -notin @("http", "https")) { return $false }
	$hostName = ([string]$uri.Host).ToLowerInvariant()
	if ($hostName -in @("localhost", "127.0.0.1")) { return $true }
	$ip = $null
	if (-not [System.Net.IPAddress]::TryParse($hostName, [ref]$ip)) { return $false }
	if ($ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { return $false }
	$b = $ip.GetAddressBytes()
	return ($b[0] -eq 10) -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168)
}

function Test-AllowedInstallerHost([string]$HostName) {
	if ([string]::IsNullOrWhiteSpace($HostName)) { return $false }
	$normalized = ([string]$HostName).ToLowerInvariant()
	if ($normalized -in @("localhost", "127.0.0.1")) { return $true }
	$ip = $null
	if (-not [System.Net.IPAddress]::TryParse($normalized, [ref]$ip)) { return $false }
	if ($ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { return $false }
	$b = $ip.GetAddressBytes()
	return ($b[0] -eq 10) -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168)
}

function Get-RequestOrigin($ctx) {
	try { return [string]($ctx.Request.Headers["Origin"] ?? "") } catch { return "" }
}

function Send-Json($ctx, [int]$code, $obj, [int]$Depth = 2) {
	try { $ctx.Response.StatusCode = $code } catch {}
	try { $ctx.Response.ContentType = "application/json; charset=utf-8" } catch {}
	# CORS/PNA: 허용된 Origin(NAS 웹 192.168.* 등)에만 응답을 연다.
	$origin = Get-RequestOrigin $ctx
	try {
		if ($origin -and (Test-AllowedBrowserOrigin $origin)) { $ctx.Response.Headers.Add("Access-Control-Allow-Origin", $origin) }
	} catch {}
	try { $ctx.Response.Headers.Add("Vary", "Origin") } catch {}
	try { $ctx.Response.Headers.Add("Access-Control-Allow-Headers", "*") } catch {}
	try { $ctx.Response.Headers.Add("Access-Control-Allow-Methods", "GET,POST,OPTIONS") } catch {}
	try { $ctx.Response.Headers.Add("Access-Control-Allow-Private-Network", "true") } catch {}
	$bytes = [Text.Encoding]::UTF8.GetBytes(($obj | ConvertTo-Json -Compress -Depth $Depth))
	try { $ctx.Response.OutputStream.Write($bytes, 0, $bytes.Length) } catch {}
	try { $ctx.Response.OutputStream.Close() } catch {}
}

function Send-Html($ctx, [int]$code, [string]$html) {
	try { $ctx.Response.StatusCode = $code } catch {}
	try { $ctx.Response.ContentType = "text/html; charset=utf-8" } catch {}
	try { $ctx.Response.Headers.Add("Cache-Control", "no-store") } catch {}
	$bytes = [Text.Encoding]::UTF8.GetBytes(($html ?? ""))
	try { $ctx.Response.OutputStream.Write($bytes, 0, $bytes.Length) } catch {}
	try { $ctx.Response.OutputStream.Close() } catch {}
}

function Read-BodyText($ctx) {
	try {
		$sr = New-Object System.IO.StreamReader($ctx.Request.InputStream, $ctx.Request.ContentEncoding)
		return ($sr.ReadToEnd() ?? "")
	} catch {
		return ""
	}
}

function Read-JsonBody($ctx) {
	$bodyText = "" + (Read-BodyText $ctx)
	if ([string]::IsNullOrWhiteSpace($bodyText)) { return @{} }
	try {
		$parsed = $bodyText | ConvertFrom-Json -AsHashtable
		if ($parsed -is [hashtable]) { return $parsed }
		return @{}
	} catch {
		throw "invalid_json_body"
	}
}

function Remove-HostAgentUpdateFile([string]$Path) {
	if ([string]::IsNullOrWhiteSpace($Path)) { return }
	try { Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue } catch {}
}

function Confirm-DownloadedHostAgentInstaller([string]$Path, [string]$ExpectedVersion, [string]$ExpectedManageNo) {
	$text = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
	$bundledVersion = [regex]::Match($text, '(?m)^\$bundledAgentVersion\s*=\s*"([^"]+)"').Groups[1].Value
	$bundledManageNo = [regex]::Match($text, '(?m)^\$bundledAgentManageNo\s*=\s*"([^"]+)"').Groups[1].Value
	if ($bundledVersion -ne $ExpectedVersion -or $bundledManageNo -ne $ExpectedManageNo) {
		throw ("installer_release_mismatch: bundled=" + $bundledVersion + "/" + $bundledManageNo + " expected=" + $ExpectedVersion + "/" + $ExpectedManageNo)
	}
	$releaseOrder = Compare-HostAgentManageNo $bundledManageNo $AgentManageNo
	if ($null -eq $releaseOrder) { throw ("installer_release_unverifiable: installer=" + $bundledManageNo + " current=" + $AgentManageNo) }
	if ($releaseOrder -lt 0) { throw ("downgrade_not_allowed: installer=" + $bundledManageNo + " current=" + $AgentManageNo) }
	if ($releaseOrder -eq 0) {
		if ($bundledVersion -ne $AgentVersion) { throw ("installer_release_conflict: installer=" + $bundledVersion + "/" + $bundledManageNo + " current=" + $AgentVersion + "/" + $AgentManageNo) }
		return "already_current"
	}
	$embedded = [regex]::Match($text, '\$agentScriptBase64\s*=\s*@''\r?\n([A-Za-z0-9+/=\r\n]+)\r?\n''@')
	if (-not $embedded.Success) {
		# 1353 이하 Agent와 호환되는 설치본 검증용 블록도 허용한다.
		$embedded = [regex]::Match($text, '\$agentScript\s*=\s*\[Text\.Encoding\]::UTF8\.GetString\(\[Convert\]::FromBase64String\(@''\r?\n([A-Za-z0-9+/=\r\n]+)\r?\n''@\)\)')
	}
	if (-not $embedded.Success) { throw "installer_embedded_agent_missing" }
	$decoded = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(($embedded.Groups[1].Value -replace '\s+', '')))
	$embeddedVersion = [regex]::Match($decoded, '(?m)^\$AgentVersion\s*=\s*"([^"]+)"').Groups[1].Value
	$embeddedManageNo = [regex]::Match($decoded, '(?m)^\$AgentManageNo\s*=\s*"([^"]+)"').Groups[1].Value
	if ($embeddedVersion -ne $ExpectedVersion -or $embeddedManageNo -ne $ExpectedManageNo) {
		throw ("installer_embedded_release_mismatch: embedded=" + $embeddedVersion + "/" + $embeddedManageNo + " expected=" + $ExpectedVersion + "/" + $ExpectedManageNo)
	}
	return "install"
}

function Invoke-SafeSelfUpdate([hashtable]$Body) {
	$installerUrl = Get-BodyStringValue $Body "installerUrl"
	$expectedVersion = Get-BodyStringValue $Body "expectedVersion"
	$expectedManageNo = Get-BodyStringValue $Body "expectedManageNo"
	if ([string]::IsNullOrWhiteSpace($installerUrl)) { throw "installerUrl_required" }
	if ([string]::IsNullOrWhiteSpace($expectedVersion) -or [string]::IsNullOrWhiteSpace($expectedManageNo)) { throw "expected_release_required" }
	if ($expectedVersion -notmatch '^[A-Za-z0-9._-]{1,80}$' -or $expectedManageNo -notmatch '^[A-Za-z0-9._-]{1,40}$') {
		throw "expected_release_invalid"
	}
	try { $uri = [Uri]$installerUrl } catch { throw "installerUrl_invalid" }
	if (-not $uri.IsAbsoluteUri -or $uri.Scheme -notin @("http", "https")) { throw "installerUrl_scheme_not_allowed" }
	$hostName = ([string]$uri.Host).ToLowerInvariant()
	if (-not (Test-AllowedInstallerHost $hostName)) { throw "installerUrl_host_not_allowed" }
	if (([string]$uri.AbsolutePath) -notmatch '/nas/Install-Analytics-HostAgent\.ps1$') { throw "installerUrl_path_not_allowed" }
	# Stale browser tabs keep asking for the release they were built with; decide from the request alone so
	# downgrade and same-release requests never download an installer. The downloaded file is still re-checked below.
	$requestOrder = Compare-HostAgentManageNo $expectedManageNo $AgentManageNo
	if ($null -ne $requestOrder) {
		if ($requestOrder -lt 0) { throw ("downgrade_not_allowed: requested=" + $expectedManageNo + " current=" + $AgentManageNo) }
		if ($requestOrder -eq 0) {
			if ($expectedVersion -ne $AgentVersion) { throw ("installer_release_conflict: requested=" + $expectedVersion + "/" + $expectedManageNo + " current=" + $AgentVersion + "/" + $AgentManageNo) }
			return @{ ok = $true; action = "self-update"; skipped = "already_current"; expectedVersion = $expectedVersion; expectedManageNo = $expectedManageNo }
		}
	}
	$inFlight = $script:HostAgentSelfUpdateInFlight
	if ($null -ne $inFlight -and ((Get-Date) - [datetime]$inFlight.startedAt).TotalMinutes -lt 15) {
		$helperAlive = $false
		try { $helperAlive = $null -ne (Get-Process -Id ([int]$inFlight.helperPid) -ErrorAction SilentlyContinue) } catch {}
		if ($helperAlive) {
			return @{ ok = $true; action = "self-update"; skipped = "update_in_progress"; expectedVersion = [string]$inFlight.expectedVersion; expectedManageNo = [string]$inFlight.expectedManageNo }
		}
	}
	$activity = Get-MenuSyncActivity
	if ($activity.busy) { throw ("menu_sync_in_progress: " + [string]$activity.reason) }
	if (Test-CollectorWorkerBusy) { throw "collector_job_in_progress" }

	$updateDir = Join-Path $env:LOCALAPPDATA "ERP2-Analytics-HostAgent\updates"
	if (-not (Test-Path -LiteralPath $updateDir)) { New-Item -ItemType Directory -Force -Path $updateDir | Out-Null }
	$tmp = Join-Path $updateDir ("Install-Analytics-HostAgent-" + (Get-Date -Format "yyyyMMdd-HHmmss") + "-" + [Guid]::NewGuid().ToString("N").Substring(0, 8) + ".ps1")
	try {
		Invoke-WebRequest -UseBasicParsing -Uri $uri.AbsoluteUri -OutFile $tmp -TimeoutSec 30
		$verdict = Confirm-DownloadedHostAgentInstaller -Path $tmp -ExpectedVersion $expectedVersion -ExpectedManageNo $expectedManageNo
	} catch {
		Remove-HostAgentUpdateFile $tmp
		throw
	}
	if ($verdict -eq "already_current") {
		Remove-HostAgentUpdateFile $tmp
		return @{ ok = $true; action = "self-update"; skipped = "already_current"; expectedVersion = $expectedVersion; expectedManageNo = $expectedManageNo }
	}
	$pwsh = Resolve-PowerShellExe
	$installDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).ProviderPath
	$installedAgent = Join-Path $installDir "tools\host-agent.ps1"
	$logPath = Join-Path $updateDir "self-update-restart.log"
	$helper = [IO.Path]::ChangeExtension(($tmp -replace 'Install-Analytics-HostAgent-', 'host-agent-self-update-'), ".ps1")
	$helperScript = @"
`$ErrorActionPreference = "Stop"
`$pwsh = @'
$pwsh
'@
`$installer = @'
$tmp
'@
`$updateUrl = @'
$($uri.AbsoluteUri)
'@
`$installedAgent = @'
$installedAgent
'@
`$logPath = @'
$logPath
'@
`$port = $Port
`$cdpPort = $CdpPort
function Write-UpdateLog([string]`$message) {
  try { ("[{0}] {1}" -f (Get-Date).ToString("s"), `$message) | Add-Content -LiteralPath `$logPath -Encoding UTF8 } catch {}
}
__HOST_AGENT_LIFECYCLE_GUARD__
`$lifecycle = `$null
`$installed = `$false
try {
  Start-Sleep -Seconds 1
  Write-UpdateLog "installer start"
  & `$pwsh -NoProfile -ExecutionPolicy Bypass -File `$installer -Port `$port -CdpPort `$cdpPort -UpdateUrl `$updateUrl -NoPause *> `$logPath
  if (`$LASTEXITCODE -ne 0) { throw ("installer_exit_" + `$LASTEXITCODE) }
  `$installed = `$true
  Write-UpdateLog "installer done"
  `$lifecycle = Enter-HostAgentLifecycleLock 60
  if (-not `$lifecycle.ok) {
    Write-UpdateLog ("restart deferred: " + `$lifecycle.reason)
    exit 0
  }
  try { Invoke-RestMethod -Method Post -Uri ("http://127.0.0.1:{0}/collector/background/stop?reason=agent_update" -f `$port) -TimeoutSec 3 | Out-Null } catch { Write-UpdateLog ("background stop ignored: " + `$_.Exception.Message) }
  try { Invoke-RestMethod -Method Post -Uri ("http://127.0.0.1:{0}/shutdown" -f `$port) -TimeoutSec 3 | Out-Null } catch { Write-UpdateLog ("shutdown ignored: " + `$_.Exception.Message) }
  Start-Sleep -Seconds 2
  `$currentPid = `$PID
  try {
    Get-CimInstance Win32_Process | Where-Object {
      `$cmd = [string](`$_.CommandLine)
      -not [string]::IsNullOrWhiteSpace(`$cmd) -and
      [int]`$_.ProcessId -ne [int]`$currentPid -and
      `$cmd -like "*host-agent.ps1*" -and
      `$cmd -like ("*-Port {0}*" -f `$port)
    } | ForEach-Object { try { Stop-Process -Id ([int]`$_.ProcessId) -Force -ErrorAction SilentlyContinue } catch {} }
  } catch { Write-UpdateLog ("process cleanup ignored: " + `$_.Exception.Message) }
  Start-Sleep -Seconds 1
  Write-UpdateLog "agent start"
  Start-Process -FilePath `$pwsh -ArgumentList @("-NoProfile","-ExecutionPolicy","Bypass","-File",('"' + `$installedAgent + '"'),"-Port",`$port,"-CdpPort",`$cdpPort) -WindowStyle Hidden | Out-Null
  Write-UpdateLog "agent start requested"
} catch {
  Write-UpdateLog ("self-update failed: " + `$_.Exception.Message)
  exit 1
} finally {
  Exit-HostAgentLifecycleLock `$lifecycle
  # A successfully installed installer stays as this release's copy; updates retention keeps it as rollback material.
  if (-not `$installed) { try { Remove-Item -LiteralPath `$installer -Force -ErrorAction SilentlyContinue } catch {} }
  try { Remove-Item -LiteralPath `$PSCommandPath -Force -ErrorAction SilentlyContinue } catch {}
}
"@
	$helperScript = $helperScript.Replace("__HOST_AGENT_LIFECYCLE_GUARD__", $HostAgentLifecycleGuardScript)
	try {
		Set-Content -LiteralPath $helper -Value $helperScript -Encoding UTF8
		$helperProc = Start-Process -FilePath $pwsh -ArgumentList (ConvertTo-ProcessArgumentLine @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $helper)) -WindowStyle Hidden -PassThru
	} catch {
		Remove-HostAgentUpdateFile $tmp
		Remove-HostAgentUpdateFile $helper
		throw
	}
	$script:HostAgentSelfUpdateInFlight = @{ startedAt = (Get-Date); helperPid = [int]$helperProc.Id; expectedVersion = $expectedVersion; expectedManageNo = $expectedManageNo }
	return @{ ok = $true; action = "self-update"; installer = $tmp; restartHelper = $helper; expectedVersion = $expectedVersion; expectedManageNo = $expectedManageNo }
}

function Get-HostAgentInstallerRelease([string]$Path) {
	try {
		$fs = [IO.File]::OpenRead($Path)
		try {
			$buf = New-Object byte[] 65536
			$n = $fs.Read($buf, 0, $buf.Length)
		} finally { $fs.Dispose() }
		$head = [Text.Encoding]::UTF8.GetString($buf, 0, $n)
		$v = [regex]::Match($head, '(?m)^\$bundledAgentVersion\s*=\s*"([^"]+)"').Groups[1].Value
		$m = [regex]::Match($head, '(?m)^\$bundledAgentManageNo\s*=\s*"([^"]+)"').Groups[1].Value
		if ([string]::IsNullOrWhiteSpace($v) -or [string]::IsNullOrWhiteSpace($m)) { return $null }
		return @{ version = $v; manageNo = $m }
	} catch { return $null }
}

# Retention for %LOCALAPPDATA%\ERP2-Analytics-HostAgent\updates only. Only installer copies and finished restart
# helpers are candidates; logs, unknown files, recent files and files referenced by a running process are never deleted.
# Kept: newest copy of the current release, of the previous $KeepPreviousReleases releases and of any newer release.
function Invoke-HostAgentUpdatesRetention([switch]$Apply, [int]$KeepPreviousReleases = 2, [int]$MinAgeMinutes = 60) {
	$dir = Join-Path $env:LOCALAPPDATA "ERP2-Analytics-HostAgent\updates"
	$keep = New-Object System.Collections.Generic.List[object]
	$delete = New-Object System.Collections.Generic.List[object]
	$hold = New-Object System.Collections.Generic.List[object]
	$errors = New-Object System.Collections.Generic.List[string]
	$deletedBytes = [long]0
	if (Test-Path -LiteralPath $dir) {
		$commandLines = @()
		try { $commandLines = @(Get-CimInstance Win32_Process -ErrorAction Stop | ForEach-Object { [string]$_.CommandLine } | Where-Object { $_ }) } catch { $errors.Add("process_list_unavailable") }
		$now = Get-Date
		$groups = @{}
		foreach ($f in @(Get-ChildItem -LiteralPath $dir -File)) {
			$isInstaller = $f.Name -match '^Install-Analytics-HostAgent-.+\.ps1$'
			$isHelper = $f.Name -match '^host-agent-self-update-.+\.ps1$'
			if (-not $isInstaller -and -not $isHelper) {
				if ($f.Extension -notin @(".log", ".1")) { $hold.Add(@{ name = $f.Name; bytes = $f.Length; reason = "unknown_file" }) }
				continue
			}
			$entry = @{ name = $f.Name; bytes = $f.Length; path = $f.FullName; time = $f.LastWriteTime }
			if ($errors.Contains("process_list_unavailable")) { $hold.Add(@{ name = $f.Name; bytes = $f.Length; reason = "process_list_unavailable" }); continue }
			if (($now - $f.LastWriteTime).TotalMinutes -lt $MinAgeMinutes) { $keep.Add(@{ name = $f.Name; bytes = $f.Length; reason = "recent_or_in_progress" }); continue }
			if (@($commandLines | Where-Object { $_.IndexOf($f.FullName, [StringComparison]::OrdinalIgnoreCase) -ge 0 }).Count -gt 0) { $keep.Add(@{ name = $f.Name; bytes = $f.Length; reason = "in_use" }); continue }
			if ($isHelper) { $entry.reason = "finished_restart_helper"; $delete.Add($entry); continue }
			$rel = Get-HostAgentInstallerRelease $f.FullName
			if ($null -eq $rel) { $hold.Add(@{ name = $f.Name; bytes = $f.Length; reason = "release_unreadable" }); continue }
			$order = Compare-HostAgentManageNo $rel.manageNo $AgentManageNo
			if ($null -eq $order -or ($order -eq 0 -and $rel.version -ne $AgentVersion)) { $hold.Add(@{ name = $f.Name; bytes = $f.Length; reason = "release_unverifiable"; release = ($rel.version + "/" + $rel.manageNo) }); continue }
			$key = $rel.manageNo + "|" + $rel.version
			if (-not $groups.ContainsKey($key)) { $groups[$key] = @{ manageNo = $rel.manageNo; version = $rel.version; order = $order; files = New-Object System.Collections.Generic.List[object] } }
			$groups[$key].files.Add($entry)
		}
		$older = @($groups.Values | Where-Object { $_.order -lt 0 } | Sort-Object { $_.manageNo } -Descending)
		$retained = @{}
		foreach ($g in @($groups.Values | Where-Object { $_.order -gt 0 })) { $retained[$g.manageNo + "|" + $g.version] = "newer_release_not_installed" }
		foreach ($g in @($groups.Values | Where-Object { $_.order -eq 0 })) { $retained[$g.manageNo + "|" + $g.version] = "current_release" }
		for ($i = 0; $i -lt $older.Count -and $i -lt $KeepPreviousReleases; $i++) { $retained[$older[$i].manageNo + "|" + $older[$i].version] = ("previous_release_" + ($i + 1)) }
		foreach ($key in @($groups.Keys)) {
			$g = $groups[$key]
			$files = @($g.files | Sort-Object { $_.time } -Descending)
			$release = $g.version + "/" + $g.manageNo
			if (-not $retained.ContainsKey($key)) {
				foreach ($e in $files) { $e.reason = "beyond_retention"; $e.release = $release; $delete.Add($e) }
				continue
			}
			$newest = $files[0]
			$keep.Add(@{ name = $newest.name; bytes = $newest.bytes; reason = $retained[$key]; release = $release })
			$newestHash = $null
			foreach ($e in @($files | Select-Object -Skip 1)) {
				if ($null -eq $newestHash) { $newestHash = (Get-FileHash -LiteralPath $newest.path -Algorithm SHA256).Hash }
				$h = (Get-FileHash -LiteralPath $e.path -Algorithm SHA256).Hash
				if ($h -eq $newestHash) { $e.reason = "duplicate_same_hash"; $e.release = $release; $delete.Add($e) }
				else { $hold.Add(@{ name = $e.name; bytes = $e.bytes; reason = "duplicate_hash_differs"; release = $release }) }
			}
		}
		if ($Apply) {
			$failed = New-Object System.Collections.Generic.List[object]
			foreach ($e in $delete) {
				try { Remove-Item -LiteralPath $e.path -Force -ErrorAction Stop; $deletedBytes += [long]$e.bytes }
				catch { $failed.Add($e); $errors.Add("delete_failed: " + $e.name) }
			}
			foreach ($e in $failed) { [void]$delete.Remove($e); $hold.Add(@{ name = $e.name; bytes = $e.bytes; reason = "delete_failed" }) }
			try {
				$log = Join-Path $dir "updates-retention.log"
				if ((Test-Path -LiteralPath $log) -and (Get-Item -LiteralPath $log).Length -gt 1MB) { Move-Item -LiteralPath $log -Destination ($log + ".1") -Force }
				("[{0}] current={1} deleted={2} bytes={3} kept={4} hold={5}" -f (Get-Date).ToString("s"), $AgentManageNo, $delete.Count, $deletedBytes, $keep.Count, $hold.Count) | Add-Content -LiteralPath $log -Encoding UTF8
			} catch {}
		}
	}
	$strip = { param($e) $o = [ordered]@{ name = $e.name; bytes = $e.bytes; reason = $e.reason }; if ($e.release) { $o.release = $e.release }; $o }
	$deleteBytes = [long]0
	foreach ($e in $delete) { $deleteBytes += [long]$e.bytes }
	return [ordered]@{
		ok = ($errors.Count -eq 0)
		apply = [bool]$Apply
		currentRelease = ($AgentVersion + "/" + $AgentManageNo)
		keep = @($keep | ForEach-Object { & $strip $_ })
		delete = @($delete | ForEach-Object { & $strip $_ })
		hold = @($hold | ForEach-Object { & $strip $_ })
		deleteBytes = $deleteBytes
		deletedBytes = $deletedBytes
		errors = @($errors)
	}
}

function Get-QueryMap($ctx) {
	$q = @{}
	try {
		foreach ($k in $ctx.Request.QueryString.Keys) {
			if ($null -eq $k) { continue }
			$q[$k] = $ctx.Request.QueryString[$k]
		}
	} catch {}
	return $q
}

function Get-BodyStringValue([hashtable]$Body, [string]$Key, [string]$Default = "") {
	if (-not $Body.ContainsKey($Key)) { return $Default }
	return [string]($Body[$Key] ?? $Default)
}

function Get-BodyStringArray([hashtable]$Body, [string]$Key) {
	if (-not $Body.ContainsKey($Key)) { return @() }
	$value = $Body[$Key]
	if ($null -eq $value) { return @() }
	if ($value -is [System.Collections.IEnumerable] -and -not ($value -is [string])) {
		return @($value | ForEach-Object { [string]$_ } | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
	}
	$single = [string]$value
	if ([string]::IsNullOrWhiteSpace($single)) { return @() }
	return @($single)
}

function Limit-Text([string]$Text, [int]$MaxLength = 4000) {
	$s = [string]($Text ?? "")
	if ($s.Length -le $MaxLength) { return $s }
	return $s.Substring($s.Length - $MaxLength)
}

function Try-ParseJsonFromText([string]$Text) {
	$raw = [string]($Text ?? "")
	if ([string]::IsNullOrWhiteSpace($raw)) { return $null }
	$lines = @($raw -split "`r?`n")
	[array]::Reverse($lines)
	foreach ($line in $lines) {
		$candidate = [string]($line ?? "").Trim()
		if (-not $candidate) { continue }
		if (-not ($candidate.StartsWith("{") -or $candidate.StartsWith("["))) { continue }
		try {
			return ($candidate | ConvertFrom-Json -AsHashtable)
		} catch {
			continue
		}
	}
	return $null
}

function Invoke-PwshScriptCapture([string]$ScriptPath, [string[]]$ArgumentList, [hashtable]$Credentials = @{}) {
	$psArgs = @(
		"-NoProfile",
		"-ExecutionPolicy", "Bypass",
		"-File", $ScriptPath
	) + @($ArgumentList)
	$psi = New-Object System.Diagnostics.ProcessStartInfo
	$psi.FileName = (Resolve-PowerShellExe)
	$psi.Arguments = (ConvertTo-ProcessArgumentLine $psArgs)
	$psi.UseShellExecute = $false
	$psi.CreateNoWindow = $true
	$psi.RedirectStandardInput = $true
	$psi.RedirectStandardOutput = $true
	$psi.RedirectStandardError = $true
	$psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
	$psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
	$psi.WorkingDirectory = $repoRoot
	$proc = [System.Diagnostics.Process]::Start($psi)
	$null = $proc.Handle
	$outTask = $proc.StandardOutput.ReadToEndAsync()
	$errTask = $proc.StandardError.ReadToEndAsync()
	# Login tokens go to the child through its stdin pipe only: never on a command line, in a file, or in the environment.
	try {
		$proc.StandardInput.WriteLine((@{} + $Credentials | ConvertTo-Json -Compress))
	} catch {}
	try { $proc.StandardInput.Close() } catch {}
	Register-MenuSyncChildProcess -ProcessId $proc.Id
	if ($null -ne $script:MenuSyncRunContext) {
		while (-not $proc.HasExited) { Invoke-MenuSyncBusyPump 200 }
	}
	$proc.WaitForExit()
	$exitCode = $proc.ExitCode
	if ($null -ne $script:MenuSyncRunContext) { $script:MenuSyncRunContext["childExitCode"] = $exitCode }
	$parts = @()
	foreach ($text in @($outTask.GetAwaiter().GetResult(), $errTask.GetAwaiter().GetResult())) {
		if (-not [string]::IsNullOrWhiteSpace($text)) { $parts += ([string]$text).TrimEnd() }
	}
	$output = $parts -join [Environment]::NewLine
	return @{
		exitCode = $exitCode
		output = (Limit-Text $output)
		parsedJson = (Try-ParseJsonFromText $output)
	}
}

function Get-MenuSyncPolicyPath {
	return (Join-Path (Get-HostAgentStateRoot) "menu-sync-policy.json")
}

function Test-MenuSyncPolicyAclRestricted($Acl, [bool]$CallerCanOpenForWrite) {
	try {
		$acl = $Acl
		if ($null -eq $acl) { return @{ ok = $false; reason = "acl_check_failed" } }
		$ownerSid = [string]$acl.GetOwner([System.Security.Principal.SecurityIdentifier]).Value
		if ($ownerSid -notin @("S-1-5-32-544", "S-1-5-18")) { return @{ ok = $false; reason = "owner_not_admin" } }
		$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
		$principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
		if ($principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) { return @{ ok = $false; reason = "agent_elevated" } }
		$callerSids = New-Object 'System.Collections.Generic.HashSet[string]'
		[void]$callerSids.Add([string]$identity.User.Value)
		foreach ($group in @($identity.Groups)) {
			$sid = [string]$group.Value
			# Non-elevated tokens carry Administrators as deny-only; its ACE does not grant this process anything.
			if ($sid -and $sid -ne "S-1-5-32-544") { [void]$callerSids.Add($sid) }
		}
		foreach ($sid in @("S-1-1-0", "S-1-5-11", "S-1-5-32-545", "S-1-5-4")) { [void]$callerSids.Add($sid) }
		# WriteData, AppendData, WriteEA, WriteAttributes, Delete, WRITE_DAC, WRITE_OWNER, GENERIC_ALL, GENERIC_WRITE
		$writeMask = [int64](0x2 -bor 0x4 -bor 0x10 -bor 0x100 -bor 0x10000 -bor 0x40000 -bor 0x80000 -bor 0x10000000 -bor 0x40000000)
		foreach ($rule in @($acl.GetAccessRules($true, $true, [System.Security.Principal.SecurityIdentifier]))) {
			if ($rule.AccessControlType -ne [System.Security.AccessControl.AccessControlType]::Allow) { continue }
			if (-not $callerSids.Contains([string]$rule.IdentityReference.Value)) { continue }
			if (([int64]$rule.FileSystemRights -band $writeMask) -ne 0) { return @{ ok = $false; reason = "caller_has_write_access" } }
		}
		if ($CallerCanOpenForWrite) { return @{ ok = $false; reason = "caller_can_open_for_write" } }
		return @{ ok = $true; reason = "restricted" }
	} catch {
		return @{ ok = $false; reason = "acl_check_failed" }
	}
}

function Initialize-MenuSyncPolicyFileNative {
	if (([System.Management.Automation.PSTypeName]'HostAgentPolicyFileNative').Type) { return $true }
	$code = @'
using System;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

public static class HostAgentPolicyFileNative {
	[StructLayout(LayoutKind.Sequential)]
	private struct ByHandleFileInformation {
		public uint FileAttributes;
		public System.Runtime.InteropServices.ComTypes.FILETIME CreationTime;
		public System.Runtime.InteropServices.ComTypes.FILETIME LastAccessTime;
		public System.Runtime.InteropServices.ComTypes.FILETIME LastWriteTime;
		public uint VolumeSerialNumber;
		public uint FileSizeHigh;
		public uint FileSizeLow;
		public uint NumberOfLinks;
		public uint FileIndexHigh;
		public uint FileIndexLow;
	}

	[DllImport("kernel32.dll", SetLastError = true)]
	private static extern bool GetFileInformationByHandle(SafeFileHandle handle, out ByHandleFileInformation info);

	[DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
	private static extern uint GetFinalPathNameByHandleW(SafeFileHandle handle, StringBuilder path, uint length, uint flags);

	[DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
	private static extern uint GetLongPathNameW(string shortPath, StringBuilder longPath, uint length);

	public static long GetLinkCount(SafeFileHandle handle) {
		ByHandleFileInformation info;
		if (!GetFileInformationByHandle(handle, out info)) { return -1; }
		return info.NumberOfLinks;
	}

	public static string GetFinalPath(SafeFileHandle handle) {
		StringBuilder sb = new StringBuilder(2048);
		uint n = GetFinalPathNameByHandleW(handle, sb, (uint)sb.Capacity, 0);
		if (n == 0 || n >= sb.Capacity) { return null; }
		return sb.ToString();
	}

	public static string GetLongPath(string path) {
		StringBuilder sb = new StringBuilder(2048);
		uint n = GetLongPathNameW(path, sb, (uint)sb.Capacity);
		if (n == 0 || n >= sb.Capacity) { return null; }
		return sb.ToString();
	}
}
'@
	try { Add-Type -TypeDefinition $code -ErrorAction Stop } catch { return $false }
	return [bool](([System.Management.Automation.PSTypeName]'HostAgentPolicyFileNative').Type)
}

function ConvertTo-MenuSyncComparablePath([string]$Path) {
	$p = [string]$Path
	if ($p.StartsWith("\\?\UNC\", [System.StringComparison]::OrdinalIgnoreCase)) { return "\\" + $p.Substring(8) }
	if ($p.StartsWith("\\?\", [System.StringComparison]::Ordinal)) { return $p.Substring(4) }
	return $p
}

function Get-MenuSyncPolicyState {
	$path = Get-MenuSyncPolicyPath
	if (-not (Test-Path -LiteralPath $path)) { return @{ state = "missing"; enabled = $false; detail = "" } }
	# Symbolic links, junctions and hard links are separate mechanisms; each one is rejected by its own check.
	try {
		$item = Get-Item -LiteralPath $path -Force -ErrorAction Stop
		if ($item.PSIsContainer) { return @{ state = "invalid"; enabled = $false; detail = "not_a_file" } }
		if (($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return @{ state = "link_rejected"; enabled = $false; detail = "reparse_point" } }
		$parent = Split-Path -Parent $path
		foreach ($dir in @($parent, (Split-Path -Parent $parent))) {
			if ([string]::IsNullOrWhiteSpace($dir)) { continue }
			$dirItem = Get-Item -LiteralPath $dir -Force -ErrorAction Stop
			if (($dirItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { return @{ state = "link_rejected"; enabled = $false; detail = "parent_reparse_point" } }
		}
	} catch {
		return @{ state = "invalid"; enabled = $false; detail = "link_check_failed" }
	}
	if (-not (Initialize-MenuSyncPolicyFileNative)) { return @{ state = "invalid"; enabled = $false; detail = "link_check_unavailable" } }
	$callerCanOpenForWrite = $false
	try {
		$probe = [System.IO.File]::Open($path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Write, [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete)
		$callerCanOpenForWrite = $true
		try { $probe.Dispose() } catch {}
	} catch {
		$callerCanOpenForWrite = $false
	}
	$stream = $null
	try {
		# FileShare.Read keeps the file from being written, renamed or deleted while it is judged.
		try {
			$stream = [System.IO.File]::Open($path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
		} catch {
			return @{ state = "invalid"; enabled = $false; detail = "unreadable" }
		}
		$handle = $stream.SafeFileHandle
		$linkCount = [HostAgentPolicyFileNative]::GetLinkCount($handle)
		if ($linkCount -lt 1) { return @{ state = "invalid"; enabled = $false; detail = "link_check_failed" } }
		if ($linkCount -ne 1) { return @{ state = "link_rejected"; enabled = $false; detail = "hard_link" } }
		$finalPath = [HostAgentPolicyFileNative]::GetFinalPath($handle)
		$expectedPath = [HostAgentPolicyFileNative]::GetLongPath([System.IO.Path]::GetFullPath($path))
		if ([string]::IsNullOrWhiteSpace($finalPath) -or [string]::IsNullOrWhiteSpace($expectedPath)) { return @{ state = "invalid"; enabled = $false; detail = "link_check_failed" } }
		if (-not [string]::Equals((ConvertTo-MenuSyncComparablePath $finalPath), (ConvertTo-MenuSyncComparablePath $expectedPath), [System.StringComparison]::OrdinalIgnoreCase)) {
			return @{ state = "link_rejected"; enabled = $false; detail = "final_path_mismatch" }
		}
		$policy = $null
		try {
			$reader = New-Object System.IO.StreamReader($stream, (New-Object System.Text.UTF8Encoding($false)), $true, 4096, $true)
			try { $raw = $reader.ReadToEnd() } finally { $reader.Dispose() }
			$policy = $raw | ConvertFrom-Json -AsHashtable
		} catch {
			$policy = $null
		}
		if (-not ($policy -is [hashtable])) { return @{ state = "invalid"; enabled = $false; detail = "unreadable" } }
		$schema = $policy["schemaVersion"]
		if (-not (($schema -is [int] -or $schema -is [long]) -and [long]$schema -eq 1)) { return @{ state = "invalid"; enabled = $false; detail = "schemaVersion" } }
		$flag = $policy["menuSyncEnabled"]
		if (-not ($flag -is [bool])) { return @{ state = "invalid"; enabled = $false; detail = "menuSyncEnabled" } }
		if (-not $flag) { return @{ state = "disabled"; enabled = $false; detail = "" } }
		$acl = $null
		try { $acl = [System.IO.FileSystemAclExtensions]::GetAccessControl($stream) } catch { $acl = $null }
		$aclState = Test-MenuSyncPolicyAclRestricted $acl $callerCanOpenForWrite
		if (-not $aclState.ok) { return @{ state = "acl_unsafe"; enabled = $false; detail = [string]$aclState.reason } }
		return @{ state = "enabled"; enabled = $true; detail = "" }
	} catch {
		return @{ state = "invalid"; enabled = $false; detail = "policy_check_failed" }
	} finally {
		if ($null -ne $stream) { try { $stream.Dispose() } catch {} }
	}
}

function Get-MenuSyncScriptsState {
	if ($HostAgentInstallMode -eq "repo") { return @{ state = "repo_unverified"; ok = $false; file = "" } }
	if (-not (Test-Path -LiteralPath $MenuSyncScriptsManifestPath -PathType Leaf)) { return @{ state = "manifest_missing"; ok = $false; file = "" } }
	$manifest = $null
	try { $manifest = [System.IO.File]::ReadAllText($MenuSyncScriptsManifestPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json -AsHashtable } catch { $manifest = $null }
	if (-not ($manifest -is [hashtable]) -or -not ($manifest["files"] -is [hashtable])) { return @{ state = "manifest_invalid"; ok = $false; file = "" } }
	if ([string]($manifest["agentManageNo"] ?? "") -ne $AgentManageNo) { return @{ state = "version_mismatch"; ok = $false; file = "" } }
	foreach ($name in $MenuSyncScriptNames) {
		$expected = [string]($manifest["files"][$name] ?? "")
		if ($expected -notmatch '^[0-9a-fA-F]{64}$') { return @{ state = "manifest_invalid"; ok = $false; file = $name } }
		$scriptPath = Join-Path $repoRoot ("scripts\" + $name)
		if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) { return @{ state = "missing"; ok = $false; file = $name } }
		if ([System.IO.File]::ReadAllText($scriptPath).Contains("not_supported_in_standalone_host_agent")) { return @{ state = "stub"; ok = $false; file = $name } }
		$actual = [string](Get-FileHash -LiteralPath $scriptPath -Algorithm SHA256).Hash
		if (-not $actual.Equals($expected, [StringComparison]::OrdinalIgnoreCase)) { return @{ state = "mismatch"; ok = $false; file = $name } }
	}
	return @{ state = "ok"; ok = $true; file = "" }
}

function Write-HostAgentJsonFileAtomic([string]$Path, $Value) {
	$dir = Split-Path -Parent $Path
	if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
	$tmp = $Path + "." + [guid]::NewGuid().ToString("N") + ".tmp"
	[System.IO.File]::WriteAllText($tmp, ($Value | ConvertTo-Json -Depth 8 -Compress), (New-Object System.Text.UTF8Encoding($false)))
	[System.IO.File]::Move($tmp, $Path, $true)
}

function Get-MenuSyncRunningMarkerPath {
	return (Join-Path (Get-HostAgentStateRoot) "menu-sync-running.json")
}

function Get-CollectorIntakePausePath {
	if (-not (Test-Path -LiteralPath $UserDataDir)) { New-Item -ItemType Directory -Force -Path $UserDataDir | Out-Null }
	return (Join-Path $UserDataDir "collector-intake-pause.json")
}

function Read-CollectorStatusRaw {
	$statusPath = Join-Path $UserDataDir "collector-background.status.json"
	if (-not (Test-Path -LiteralPath $statusPath -PathType Leaf)) { return @{ ok = $true; exists = $false; status = @{} } }
	try {
		$status = Get-Content -LiteralPath $statusPath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
		if ($status -is [hashtable]) { return @{ ok = $true; exists = $true; status = $status } }
	} catch {}
	return @{ ok = $false; exists = $true; status = @{} }
}

function Get-CollectorWorkerProcesses {
	try {
		return @(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {
			$cmd = [string]$_.CommandLine
			$cmd -like "*host-agent.ps1*" -and $cmd -like "*-BackgroundWorker*" -and $cmd -like ("*-Port {0} *" -f $Port)
		})
	} catch {
		return $null
	}
}

# Returns -1 when the process list cannot be read, so callers never mistake a failed lookup for "no worker".
function Get-CollectorWorkerProcessCount {
	try {
		return [int]@(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {
			$cmd = [string]$_.CommandLine
			$cmd -like "*host-agent.ps1*" -and $cmd -like "*-BackgroundWorker*" -and $cmd -like ("*-Port {0} *" -f $Port)
		}).Count
	} catch {
		return -1
	}
}

$script:CollectorIdleStates = @("STARTED", "POLLING", "POLLING_RETRY", "ERROR", "AUTH_EXPIRED", "AUTH_REQUIRED", "PAUSED_FOR_MENU_SYNC")

function Get-CollectorMenuSyncGate {
	$workers = Get-CollectorWorkerProcesses
	if ($null -eq $workers) { return @{ allowed = $false; code = "collector_state_unknown"; detail = "process_query_failed" } }
	if ($workers.Count -eq 0) { return @{ allowed = $true; mode = "worker_not_running"; detail = "" } }
	if ($workers.Count -gt 1) { return @{ allowed = $false; code = "collector_state_unknown"; detail = "multiple_workers" } }
	$workerPid = [int]$workers[0].ProcessId
	$raw = Read-CollectorStatusRaw
	if (-not $raw.ok -or -not $raw.exists) { return @{ allowed = $false; code = "collector_state_unknown"; detail = "status_unreadable" } }
	$status = $raw.status
	if ([string]($status["pid"] ?? "") -ne [string]$workerPid) { return @{ allowed = $false; code = "collector_state_unknown"; detail = "status_pid_mismatch" } }
	$state = ([string]($status["state"] ?? "")).ToUpperInvariant()
	if ($state -in $script:CollectorIdleStates) {
		return @{ allowed = $true; mode = "pause_required"; workerPid = $workerPid; workerStartUnixMs = (Get-HostAgentProcessStartUnixMs $workerPid); detail = $state }
	}
	return @{ allowed = $false; code = "collector_job_in_progress"; detail = $state }
}

function Get-CollectorIntakePauseForWorker {
	$pausePath = Get-CollectorIntakePausePath
	if (-not (Test-Path -LiteralPath $pausePath -PathType Leaf)) { return $null }
	$pause = $null
	try { $pause = Get-Content -LiteralPath $pausePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable } catch { $pause = $null }
	# Unreadable pause file: stay paused (fail closed); the agent removes it on startup or when the sync ends.
	if (-not ($pause -is [hashtable])) { return @{ pauseId = "unreadable" } }
	if (Test-HostAgentProcessIdentity $pause["agentPid"] $pause["agentStartUnixMs"]) { return $pause }
	if (Test-HostAgentProcessIdentity $pause["childPid"] $pause["childStartUnixMs"]) { return $pause }
	return $null
}

function Enter-CollectorIntakePause([hashtable]$Gate, [string]$RunId) {
	if ($Gate.mode -ne "pause_required") { return @{ ok = $true; paused = $false; detail = [string]$Gate.mode } }
	$pause = [ordered]@{
		schemaVersion = 1
		pauseId = $RunId
		agentPid = $PID
		agentStartUnixMs = (Get-HostAgentProcessStartUnixMs $PID)
		childPid = 0
		childStartUnixMs = 0
		createdAtUnixMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
	}
	Write-HostAgentJsonFileAtomic (Get-CollectorIntakePausePath) $pause
	# The worker can sit in a 20s jobs/next call followed by a 10s sleep before it reads the pause file.
	$deadline = [DateTime]::UtcNow.AddSeconds(45)
	while ([DateTime]::UtcNow -lt $deadline) {
		if (-not (Test-HostAgentProcessIdentity $Gate.workerPid $Gate.workerStartUnixMs)) { return @{ ok = $true; paused = $true; detail = "worker_exited" } }
		$raw = Read-CollectorStatusRaw
		if ($raw.ok -and $raw.exists) {
			$status = $raw.status
			$state = ([string]($status["state"] ?? "")).ToUpperInvariant()
			if ($state -eq "PAUSED_FOR_MENU_SYNC" -and [string]($status["pauseId"] ?? "") -eq $RunId -and [string]($status["pid"] ?? "") -eq [string]$Gate.workerPid) {
				return @{ ok = $true; paused = $true; detail = "acknowledged" }
			}
			if ($state -and $state -notin $script:CollectorIdleStates) {
				Exit-CollectorIntakePause -RunId $RunId
				return @{ ok = $false; code = "collector_job_in_progress"; detail = $state }
			}
		}
		Invoke-MenuSyncBusyPump 500
	}
	Exit-CollectorIntakePause -RunId $RunId
	return @{ ok = $false; code = "collector_intake_pause_unacknowledged"; detail = "worker did not acknowledge within 45s" }
}

function Exit-CollectorIntakePause([string]$RunId) {
	$pausePath = Get-CollectorIntakePausePath
	if (-not (Test-Path -LiteralPath $pausePath -PathType Leaf)) { return }
	try {
		$pause = Get-Content -LiteralPath $pausePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
		if ($pause -is [hashtable] -and [string]($pause["pauseId"] ?? "") -ne $RunId) { return }
	} catch {}
	try { Remove-Item -LiteralPath $pausePath -Force -ErrorAction SilentlyContinue } catch {}
}

function Register-MenuSyncChildProcess([int]$ProcessId) {
	$context = $script:MenuSyncRunContext
	if ($null -eq $context) { return }
	$context["childPid"] = $ProcessId
	$context["childStartUnixMs"] = Get-HostAgentProcessStartUnixMs $ProcessId
	Write-HostAgentJsonFileAtomic (Get-MenuSyncRunningMarkerPath) $context
	if ($context["intakePaused"]) {
		$pausePath = Get-CollectorIntakePausePath
		try {
			$pause = Get-Content -LiteralPath $pausePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
			if ($pause -is [hashtable] -and [string]($pause["pauseId"] ?? "") -eq [string]$context["runId"]) {
				$pause["childPid"] = $context["childPid"]
				$pause["childStartUnixMs"] = $context["childStartUnixMs"]
				Write-HostAgentJsonFileAtomic $pausePath $pause
			}
		} catch {}
	}
}

function Clear-StaleMenuSyncState {
	$lock = Enter-HostAgentLifecycleLock 0
	if (-not $lock.ok) {
		Write-Warn ("menu sync state kept: " + [string]$lock.reason)
		return
	}
	try {
		$markerPath = Get-MenuSyncRunningMarkerPath
		if (Test-Path -LiteralPath $markerPath) { Remove-Item -LiteralPath $markerPath -Force -ErrorAction SilentlyContinue }
		$pausePath = Get-CollectorIntakePausePath
		if ((Test-Path -LiteralPath $pausePath) -and $null -eq (Get-CollectorIntakePauseForWorker)) {
			Remove-Item -LiteralPath $pausePath -Force -ErrorAction SilentlyContinue
		}
		$pause = Get-CollectorIntakePauseForWorker
		if ($null -ne $pause -and [string]($pause["pauseId"] ?? "") -eq "unreadable") {
			Remove-Item -LiteralPath $pausePath -Force -ErrorAction SilentlyContinue
		}
	} finally {
		Exit-HostAgentLifecycleLock $lock
	}
}

function Get-MenuSyncHealth {
	$policy = Get-MenuSyncPolicyState
	$scriptsState = Get-MenuSyncScriptsState
	$activity = Get-MenuSyncActivity
	return @{
		supported = ([bool]$policy.enabled -and [bool]$scriptsState.ok)
		policy = [string]$policy.state
		policyDetail = [string]$policy.detail
		scripts = [string]$scriptsState.state
		running = [bool]$activity.busy
		runningReason = [string]$activity.reason
		staleSuspected = [bool]$activity.staleSuspected
		lastResult = $script:MenuSyncLastSummary
	}
}

$script:PendingListenerContext = $null

function Get-HostAgentHealthInfo([string]$Path) {
	$menuSync = Get-MenuSyncHealth
	$info = @{ ok = $true; agent = "erp2-analytics-host-agent"; agentVersion = $AgentVersion; agentManageNo = $AgentManageNo; collectorVersion = $AgentVersion; collectorManageNo = $AgentManageNo; port = $Port; cdpPort = $CdpPort; installMode = $HostAgentInstallMode; menuSyncSupported = $menuSync.supported; menuSyncPolicy = $menuSync.policy; menuSyncPolicyDetail = $menuSync.policyDetail; menuSyncScripts = $menuSync.scripts; menuSyncRunning = $menuSync.running; menuSyncRunningReason = $menuSync.runningReason; menuSyncStaleSuspected = $menuSync.staleSuspected; menuSyncLastResult = $menuSync.lastResult; lifecycleGuardVersion = 1; capabilities = @{ collector = $true; hostChrome = $true; menuSync = $menuSync.supported }; chromeUserDataDir = $script:HostChromeUserDataDir; chromeProfileDir = $script:HostChromeProfileDir; chromeProfileLabel = $script:HostChromeProfileLabel }
	if ($Path -eq "/health") { $info["time"] = (Get-Date).ToString("s") }
	return $info
}

function Get-HostAgentListener {
	$var = Get-Variable -Name listener -Scope Script -ErrorAction SilentlyContinue
	if ($null -eq $var) { return $null }
	return $var.Value
}

function Get-NextListenerContext {
	$listenerRef = Get-HostAgentListener
	while ($true) {
		# Periodic wakeups let a worker that exited (sleep resume, crash) be restored from the saved intent.
		Restore-CollectorBackgroundWorkerFromIntent "watchdog"
		if ($null -eq $script:PendingListenerContext) {
			$script:PendingListenerContext = $listenerRef.BeginGetContext($null, $null)
		}
		$pending = $script:PendingListenerContext
		if ($pending.AsyncWaitHandle.WaitOne(60000)) {
			$script:PendingListenerContext = $null
			return $listenerRef.EndGetContext($pending)
		}
	}
}

# Requests that arrive while a menu sync runs are answered immediately and never queued for later execution.
function Send-MenuSyncBusyResponse($ctx) {
	$path = ("" + $ctx.Request.Url.AbsolutePath).Trim().ToLowerInvariant()
	$method = ("" + $ctx.Request.HttpMethod).Trim().ToUpperInvariant()
	$requestOrigin = Get-RequestOrigin $ctx
	if ($method -in @("OPTIONS", "POST") -and $requestOrigin -and -not (Test-AllowedBrowserOrigin $requestOrigin)) {
		Send-Json $ctx 403 @{ ok = $false; error = "origin_not_allowed"; path = $path; method = $method }
		return
	}
	if ($method -eq "OPTIONS") {
		Send-Json $ctx 204 @{ ok = $true }
		return
	}
	if ($method -eq "GET" -and ($path -eq "/health" -or $path -eq "/version")) {
		Send-Json $ctx 200 (Get-HostAgentHealthInfo $path)
		return
	}
	if ($method -eq "GET" -and $path -eq "/collector/background/status") {
		Send-Json $ctx 200 (Read-BackgroundStatus)
		return
	}
	if ($method -eq "GET" -and $path -eq "/menu-sync/progress") {
		Send-Json $ctx 200 (Read-MenuSyncProgress) -Depth 8
		return
	}
	$running = $script:MenuSyncRunContext
	$runningAction = ""
	$runningRunId = ""
	if ($running -is [hashtable]) {
		$runningAction = [string]($running["action"] ?? "")
		$runningRunId = [string]($running["runId"] ?? "")
	}
	Send-Json $ctx 409 @{ ok = $false; error = "menu_sync_in_progress"; reason = "menu_sync_running"; path = $path; method = $method; runningAction = $runningAction; runningRunId = $runningRunId }
}

function Invoke-MenuSyncBusyPump([int]$WaitMs) {
	$listenerRef = Get-HostAgentListener
	if ($null -eq $listenerRef -or -not $listenerRef.IsListening) {
		Start-Sleep -Milliseconds $WaitMs
		return
	}
	if ($null -eq $script:PendingListenerContext) {
		$script:PendingListenerContext = $listenerRef.BeginGetContext($null, $null)
	}
	$pending = $script:PendingListenerContext
	if (-not $pending.AsyncWaitHandle.WaitOne($WaitMs)) { return }
	$script:PendingListenerContext = $null
	$busyCtx = $null
	try { $busyCtx = $listenerRef.EndGetContext($pending) } catch { return }
	try { Send-MenuSyncBusyResponse $busyCtx } catch {}
}

function Invoke-MenuSyncGuardedRequest($ctx, [string]$Action, [scriptblock]$Handler) {
	$origin = Get-RequestOrigin $ctx
	if ([string]::IsNullOrWhiteSpace($origin) -or -not (Test-AllowedBrowserOrigin $origin)) {
		Send-Json $ctx 403 @{ ok = $false; action = $Action; error = "origin_required" }
		return
	}
	$policy = Get-MenuSyncPolicyState
	if (-not $policy.enabled) {
		Send-Json $ctx 403 @{ ok = $false; action = $Action; error = "menu_sync_disabled_by_policy"; policyState = [string]$policy.state; policyDetail = [string]$policy.detail }
		return
	}
	$scriptsState = Get-MenuSyncScriptsState
	if (-not $scriptsState.ok) {
		Send-Json $ctx 409 @{ ok = $false; action = $Action; error = "menu_sync_scripts_invalid"; scriptsState = [string]$scriptsState.state; file = [string]$scriptsState.file }
		return
	}
	$body = @{}
	try { $body = Read-JsonBody $ctx } catch {
		Send-Json $ctx 400 @{ ok = $false; action = $Action; error = "invalid_json_body" }
		return
	}
	$requestId = Get-BodyStringValue $body "requestId" ""
	if ($requestId -and $requestId -notmatch '^[A-Za-z0-9._-]{8,80}$') {
		Send-Json $ctx 400 @{ ok = $false; action = $Action; error = "requestId_invalid" }
		return
	}
	$last = $script:MenuSyncLastResponse
	if ($requestId -and $null -ne $last -and [string]$last.requestId -eq $requestId) {
		$replay = @{}
		foreach ($entry in $last.response.GetEnumerator()) { $replay[$entry.Key] = $entry.Value }
		$replay["replayed"] = $true
		Send-Json $ctx ([int]$last.statusCode) $replay -Depth 12
		return
	}
	$lock = Enter-HostAgentLifecycleLock 0
	if (-not $lock.ok) {
		$code = if ([string]$lock.reason -like "menu_sync_*") { "menu_sync_in_progress" } else { "host_agent_lifecycle_busy" }
		Send-Json $ctx 409 @{ ok = $false; action = $Action; error = $code; reason = [string]$lock.reason }
		return
	}
	$runId = [guid]::NewGuid().ToString("N")
	$statusCode = 500
	$response = $null
	$retentionRemoved = @()
	try { $retentionRemoved = @(Invoke-MenuSyncBundleRetention) } catch {}
	try {
		$gate = Get-CollectorMenuSyncGate
		if (-not $gate.allowed) {
			$statusCode = 409
			$response = @{ ok = $false; action = $Action; error = [string]$gate.code; detail = [string]$gate.detail }
		} else {
			$context = @{
				schemaVersion = 1
				runId = $runId
				action = $Action
				requestId = $requestId
				agentPid = $PID
				agentStartUnixMs = (Get-HostAgentProcessStartUnixMs $PID)
				childPid = 0
				childStartUnixMs = 0
				startedAtUnixMs = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
				intakePaused = $false
			}
			$markerWritten = $false
			try {
				Write-HostAgentJsonFileAtomic (Get-MenuSyncRunningMarkerPath) $context
				$markerWritten = $true
			} catch {
				$statusCode = 500
				$response = @{ ok = $false; action = $Action; error = "menu_sync_marker_write_failed" }
			}
			if ($markerWritten) {
				$script:MenuSyncRunContext = $context
				$pauseResult = Enter-CollectorIntakePause -Gate $gate -RunId $runId
				if (-not $pauseResult.ok) {
					$statusCode = 409
					$response = @{ ok = $false; action = $Action; error = [string]$pauseResult.code; detail = [string]$pauseResult.detail }
				} else {
					$context["intakePaused"] = [bool]$pauseResult.paused
					try {
						$response = & $Handler $body
						$statusCode = 200
					} catch {
						$statusCode = 500
						$childExitCode = $context["childExitCode"]
						if ($null -ne $childExitCode -and [int]$childExitCode -notin @(0, 1)) {
							# A child that was terminated may already have delivered its import request, so the server-side result is unknown.
							$response = @{ ok = $false; action = $Action; error = "menu_sync_result_unknown"; resultKnown = $false; childExitCode = [int]$childExitCode; detail = ($_.Exception.Message) }
						} else {
							$response = @{ ok = $false; action = $Action; error = ($_.Exception.Message) }
						}
					}
				}
			}
		}
	} catch {
		$statusCode = 500
		$response = @{ ok = $false; action = $Action; error = ("menu_sync_guard_failed: " + $_.Exception.Message) }
	} finally {
		$script:MenuSyncRunContext = $null
		try { Exit-CollectorIntakePause -RunId $runId } catch {}
		try { Remove-Item -LiteralPath (Get-MenuSyncRunningMarkerPath) -Force -ErrorAction SilentlyContinue } catch {}
		Exit-HostAgentLifecycleLock $lock
	}
	if (-not ($response -is [hashtable])) { $response = @{ ok = ($statusCode -eq 200); action = $Action; result = $response } }
	try {
		$cleanup = Complete-MenuSyncBundles -Action $Action -StatusCode $statusCode -Response $response
		$cleanup["retentionRemoved"] = $retentionRemoved.Count
		$response["bundleCleanup"] = $cleanup
	} catch {}
	$response["runId"] = $runId
	if ($requestId) { $response["requestId"] = $requestId }
	$finishedAt = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
	$script:MenuSyncLastResponse = @{ requestId = $requestId; statusCode = $statusCode; response = $response }
	$script:MenuSyncLastSummary = @{ action = $Action; runId = $runId; requestId = $requestId; ok = ($statusCode -eq 200 -and $response["ok"] -ne $false); statusCode = $statusCode; error = [string]($response["error"] ?? ""); resultKnown = ($response["resultKnown"] -ne $false); finishedAtUnixMs = $finishedAt }
	# Default ConvertTo-Json depth (2) turns the per-direction import results into strings the screen cannot read.
	Send-Json $ctx $statusCode $response -Depth 12
}

function Get-DefaultMenuSyncBundlePath([string]$BundleFileName) {
	$fileName = [string]($BundleFileName ?? "")
	if ([string]::IsNullOrWhiteSpace($fileName)) { return "" }
	return (Join-Path (Join-Path $repoRoot "artifacts\\menu-sync") $fileName)
}

# Bundles contain synced business data (review text included). A bundle this agent created and imported
# successfully is removed right away; failed or unknown runs keep theirs for investigation until retention.
$MenuSyncBundleRetentionDays = 7
$MenuSyncSelfImportActions = @("menu-sync-push", "menu-sync-db-reconcile", "menu-sync-tracking-gap-push")

function Get-MenuSyncArtifactsDir {
	return (Join-Path $repoRoot "artifacts\menu-sync")
}

function Remove-MenuSyncBundleFile([string]$Path) {
	if ([string]::IsNullOrWhiteSpace($Path)) { return $false }
	try {
		$full = [System.IO.Path]::GetFullPath($Path)
		$dir = [System.IO.Path]::GetFullPath((Get-MenuSyncArtifactsDir)).TrimEnd('\') + '\'
	} catch { return $false }
	if (-not $full.StartsWith($dir, [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
	if (-not $full.EndsWith(".zip", [System.StringComparison]::OrdinalIgnoreCase)) { return $false }
	if (-not (Test-Path -LiteralPath $full -PathType Leaf)) { return $false }
	try { Remove-Item -LiteralPath $full -Force -ErrorAction Stop; return $true } catch { return $false }
}

function Invoke-MenuSyncBundleRetention {
	$dir = Get-MenuSyncArtifactsDir
	$removed = @()
	if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $removed }
	$cutoff = (Get-Date).AddDays(-$MenuSyncBundleRetentionDays)
	foreach ($file in @(Get-ChildItem -LiteralPath $dir -Filter "menu_sync_*.zip" -File -ErrorAction SilentlyContinue)) {
		if ($file.LastWriteTime -ge $cutoff) { continue }
		if (Remove-MenuSyncBundleFile $file.FullName) { $removed += $file.Name }
	}
	return $removed
}

function Complete-MenuSyncBundles([string]$Action, [int]$StatusCode, $Response) {
	$keys = @("bundlePath", "local_to_nas_bundlePath", "nas_to_local_bundlePath")
	$paths = @()
	foreach ($key in $keys) {
		$value = [string]($Response[$key] ?? "")
		if ($value -and $paths -notcontains $value) { $paths += $value }
	}
	if ($Action -notin $MenuSyncSelfImportActions) {
		return @{ policy = "kept_user_bundle"; removed = 0; kept = $paths.Count }
	}
	if ($StatusCode -ne 200 -or $Response["ok"] -eq $false) {
		return @{ policy = "kept_for_investigation"; removed = 0; kept = $paths.Count; retentionDays = $MenuSyncBundleRetentionDays }
	}
	$removed = 0
	foreach ($path in $paths) { if (Remove-MenuSyncBundleFile $path) { $removed++ } }
	return @{ policy = "removed_after_import"; removed = $removed; kept = ($paths.Count - $removed) }
}

function New-MenuSyncScriptResponse([string]$Action, $Result, [string]$FallbackBundlePath = "") {
	$bundlePath = $FallbackBundlePath
	$response = @{
		ok = $true
		action = $Action
		bundlePath = $bundlePath
		output = [string]($Result.output ?? "")
	}
	$parsed = $Result.parsedJson
	if ($parsed -is [hashtable]) {
		foreach ($entry in $parsed.GetEnumerator()) {
			$response[$entry.Key] = $entry.Value
		}
		if ($parsed.ContainsKey("bundlePath") -and $parsed["bundlePath"]) {
			$response["bundlePath"] = [string]$parsed["bundlePath"]
		}
	}
	return $response
}

function Invoke-MenuSyncExport([hashtable]$Body) {
	$localApiBaseUrl = Get-BodyStringValue $Body "localApiBaseUrl" "http://localhost:5189"
	$bundleFileName = Get-BodyStringValue $Body "bundleFileName" ""
	$bearerToken = Get-BodyStringValue $Body "bearerToken" ""
	$dateFrom = Get-BodyStringValue $Body "dateFrom" ""
	$dateTo = Get-BodyStringValue $Body "dateTo" ""
	$targetDates = @(Get-BodyStringArray $Body "targetDates")
	$menuIds = @(Get-BodyStringArray $Body "menuIds")
	if ($menuIds.Count -eq 0) { throw "menuIds_required" }

	$args = @(
		"-LocalApiBaseUrl", $localApiBaseUrl,
		"-MenuIdsJson", ($menuIds | ConvertTo-Json -Compress)
	)
	$args += @("-OutDir", "artifacts\menu-sync")
	if ($bundleFileName) { $args += @("-BundleFileName", $bundleFileName) }
	if ($dateFrom) { $args += @("-DateFrom", $dateFrom) }
	if ($dateTo) { $args += @("-DateTo", $dateTo) }
	if ($targetDates.Count -gt 0) {
		$args += @("-TargetDatesJson", ($targetDates | ConvertTo-Json -Compress))
	}

	$result = Invoke-PwshScriptCapture -ScriptPath $menuSyncExportScript -ArgumentList $args -Credentials @{ bearerToken = $bearerToken }
	if (($result.exitCode ?? 1) -ne 0) {
		throw ("menu_sync_export_failed: " + [string]($result.output ?? "exit=$($result.exitCode)"))
	}

	return (New-MenuSyncScriptResponse -Action "menu-sync-export" -Result $result -FallbackBundlePath (Get-DefaultMenuSyncBundlePath $bundleFileName))
}

function Invoke-MenuSyncPush([hashtable]$Body) {
	$localApiBaseUrl = Get-BodyStringValue $Body "localApiBaseUrl" "http://localhost:5189"
	$nasApiBaseUrl = Get-BodyStringValue $Body "nasApiBaseUrl" "http://192.168.0.50:6188/api"
	$bundleFileName = Get-BodyStringValue $Body "bundleFileName" ""
	$localBearerToken = Get-BodyStringValue $Body "localBearerToken" ""
	$nasBearerToken = Get-BodyStringValue $Body "nasBearerToken" ""
	$dateFrom = Get-BodyStringValue $Body "dateFrom" ""
	$dateTo = Get-BodyStringValue $Body "dateTo" ""
	$targetDates = @(Get-BodyStringArray $Body "targetDates")
	$menuIds = @(Get-BodyStringArray $Body "menuIds")
	if ($menuIds.Count -eq 0) { throw "menuIds_required" }

	$args = @(
		"-LocalApiBaseUrl", $localApiBaseUrl,
		"-NasApiBaseUrl", $nasApiBaseUrl,
		"-MenuIdsJson", ($menuIds | ConvertTo-Json -Compress)
	)
	$args += @("-OutDir", "artifacts\menu-sync")
	if ($bundleFileName) { $args += @("-BundleFileName", $bundleFileName) }
	if ($dateFrom) { $args += @("-DateFrom", $dateFrom) }
	if ($dateTo) { $args += @("-DateTo", $dateTo) }
	if ($targetDates.Count -gt 0) {
		$args += @("-TargetDatesJson", ($targetDates | ConvertTo-Json -Compress))
	}

	$result = Invoke-PwshScriptCapture -ScriptPath $menuSyncPushScript -ArgumentList $args -Credentials @{ localBearerToken = $localBearerToken; nasBearerToken = $nasBearerToken }
	if (($result.exitCode ?? 1) -ne 0) {
		throw ("menu_sync_push_failed: " + [string]($result.output ?? "exit=$($result.exitCode)"))
	}

	return (New-MenuSyncScriptResponse -Action "menu-sync-push" -Result $result -FallbackBundlePath (Get-DefaultMenuSyncBundlePath $bundleFileName))
}

function Invoke-MenuSyncImport([hashtable]$Body) {
	$nasApiBaseUrl = Get-BodyStringValue $Body "nasApiBaseUrl" "http://192.168.0.50:6188/api"
	$bearerToken = Get-BodyStringValue $Body "bearerToken" ""
	$bundlePath = Get-BodyStringValue $Body "bundlePath" ""
	if (-not $bundlePath) {
		$bundlePath = Get-DefaultMenuSyncBundlePath (Get-BodyStringValue $Body "bundleFileName" "")
	}
	if (-not $bundlePath) { throw "bundlePath_required" }

	$args = @(
		"-BundlePath", $bundlePath,
		"-NasApiBaseUrl", $nasApiBaseUrl
	)

	$result = Invoke-PwshScriptCapture -ScriptPath $menuSyncImportScript -ArgumentList $args -Credentials @{ bearerToken = $bearerToken }
	if (($result.exitCode ?? 1) -ne 0) {
		throw ("menu_sync_import_failed: " + [string]($result.output ?? "exit=$($result.exitCode)"))
	}

	return (New-MenuSyncScriptResponse -Action "menu-sync-import" -Result $result -FallbackBundlePath $bundlePath)
}

function Invoke-MenuSyncReconcile([hashtable]$Body) {
	$localApiBaseUrl = Get-BodyStringValue $Body "localApiBaseUrl" "http://localhost:5189"
	$nasApiBaseUrl = Get-BodyStringValue $Body "nasApiBaseUrl" "http://192.168.0.50:6188/api"
	$localBearerToken = Get-BodyStringValue $Body "localBearerToken" ""
	$nasBearerToken = Get-BodyStringValue $Body "nasBearerToken" ""
	$dateFrom = Get-BodyStringValue $Body "dateFrom" ""
	$dateTo = Get-BodyStringValue $Body "dateTo" ""
	$targetDates = @(Get-BodyStringArray $Body "targetDates")
	$menuIds = @(Get-BodyStringArray $Body "menuIds")
	if ($menuIds.Count -eq 0) { throw "menuIds_required" }

	$progressPath = Get-MenuSyncProgressPath
	try { Remove-Item -LiteralPath $progressPath -Force -ErrorAction SilentlyContinue } catch {}
	$args = @(
		"-LocalApiBaseUrl", $localApiBaseUrl,
		"-NasApiBaseUrl", $nasApiBaseUrl,
		"-MenuIdsJson", ($menuIds | ConvertTo-Json -Compress),
		"-OutDir", "artifacts\menu-sync",
		"-ProgressPath", $progressPath
	)
	if ($dateFrom) { $args += @("-DateFrom", $dateFrom) }
	if ($dateTo) { $args += @("-DateTo", $dateTo) }
	if ($targetDates.Count -gt 0) {
		$args += @("-TargetDatesJson", ($targetDates | ConvertTo-Json -Compress))
	}

	$result = Invoke-PwshScriptCapture -ScriptPath $menuSyncReconcileScript -ArgumentList $args -Credentials @{ localBearerToken = $localBearerToken; nasBearerToken = $nasBearerToken }
	$parsed = $result.parsedJson
	$handledFailure = (($result.exitCode ?? 1) -eq 1) -and ($parsed -is [hashtable]) -and ([string]$parsed["action"] -eq "menu-sync-db-reconcile")
	if (($result.exitCode ?? 1) -ne 0 -and -not $handledFailure) {
		throw ("menu_sync_reconcile_failed: " + [string]($result.output ?? "exit=$($result.exitCode)"))
	}
	# A stopped window still returns the per-window record so the screen can show where to resume.
	return (New-MenuSyncScriptResponse -Action "menu-sync-db-reconcile" -Result $result)
}

function Get-MenuSyncProgressPath {
	return (Join-Path (Get-HostAgentStateRoot) "menu-sync-progress.json")
}

function Read-MenuSyncProgress {
	$path = Get-MenuSyncProgressPath
	$running = $script:MenuSyncRunContext
	$runningAction = if ($running -is [hashtable]) { [string]($running["action"] ?? "") } else { "" }
	if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
		return @{ ok = $true; status = "none"; running = [bool]$runningAction; runningAction = $runningAction }
	}
	try {
		$progress = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
		if ($progress -isnot [hashtable]) { throw "invalid" }
		$progress["running"] = [bool]$runningAction
		$progress["runningAction"] = $runningAction
		return $progress
	} catch {
		return @{ ok = $true; status = "unreadable"; running = [bool]$runningAction; runningAction = $runningAction }
	}
}

function Invoke-MenuSyncTrackingGapAnalyze([hashtable]$Body) {
	$localApiBaseUrl = Get-BodyStringValue $Body "localApiBaseUrl" "http://localhost:5189"
	$nasApiBaseUrl = Get-BodyStringValue $Body "nasApiBaseUrl" "http://192.168.0.50:6188/api"
	$dateFrom = Get-BodyStringValue $Body "dateFrom" ""
	$dateTo = Get-BodyStringValue $Body "dateTo" ""
	$localBearerToken = Get-BodyStringValue $Body "localBearerToken" ""
	$nasBearerToken = Get-BodyStringValue $Body "nasBearerToken" ""

	$args = @(
		"-LocalApiBaseUrl", $localApiBaseUrl,
		"-NasApiBaseUrl", $nasApiBaseUrl
	)
	if ($dateFrom) { $args += @("-DateFrom", $dateFrom) }
	if ($dateTo) { $args += @("-DateTo", $dateTo) }

	$result = Invoke-PwshScriptCapture -ScriptPath $menuSyncTrackingGapAnalyzeScript -ArgumentList $args -Credentials @{ localBearerToken = $localBearerToken; nasBearerToken = $nasBearerToken }
	if (($result.exitCode ?? 1) -ne 0) {
		throw ("menu_sync_tracking_gap_analyze_failed: " + [string]($result.output ?? "exit=$($result.exitCode)"))
	}
	return (New-MenuSyncScriptResponse -Action "menu-sync-tracking-gap-analyze" -Result $result)
}

function Invoke-MenuSyncTrackingGapPush([hashtable]$Body) {
	$localApiBaseUrl = Get-BodyStringValue $Body "localApiBaseUrl" "http://localhost:5189"
	$nasApiBaseUrl = Get-BodyStringValue $Body "nasApiBaseUrl" "http://192.168.0.50:6188/api"
	$dateFrom = Get-BodyStringValue $Body "dateFrom" ""
	$dateTo = Get-BodyStringValue $Body "dateTo" ""
	$bundleFileName = Get-BodyStringValue $Body "bundleFileName" ""
	$localBearerToken = Get-BodyStringValue $Body "localBearerToken" ""
	$nasBearerToken = Get-BodyStringValue $Body "nasBearerToken" ""

	$args = @(
		"-LocalApiBaseUrl", $localApiBaseUrl,
		"-NasApiBaseUrl", $nasApiBaseUrl
	)
	if ($dateFrom) { $args += @("-DateFrom", $dateFrom) }
	if ($dateTo) { $args += @("-DateTo", $dateTo) }
	if ($bundleFileName) { $args += @("-BundleFileName", $bundleFileName) }

	$result = Invoke-PwshScriptCapture -ScriptPath $menuSyncTrackingGapPushScript -ArgumentList $args -Credentials @{ localBearerToken = $localBearerToken; nasBearerToken = $nasBearerToken }
	if (($result.exitCode ?? 1) -ne 0) {
		throw ("menu_sync_tracking_gap_push_failed: " + [string]($result.output ?? "exit=$($result.exitCode)"))
	}
	return (New-MenuSyncScriptResponse -Action "menu-sync-tracking-gap-push" -Result $result)
}

function Test-PrivateIpv4([string]$IpAddress) {
	if ([string]::IsNullOrWhiteSpace($IpAddress)) { return $false }
	if ($IpAddress -like "127.*" -or $IpAddress -like "169.254.*") { return $false }
	return (
		$IpAddress -like "10.*" -or
		$IpAddress -like "192.168.*" -or
		$IpAddress -match "^172\.(1[6-9]|2[0-9]|3[0-1])\."
	)
}

function Get-CandidateLocalIpv4s {
	$configByIndex = @{}
	try {
		foreach ($cfg in (Get-NetIPConfiguration -ErrorAction SilentlyContinue)) {
			try {
				$idx = [int]$cfg.InterfaceIndex
				if (-not $configByIndex.ContainsKey($idx)) { $configByIndex[$idx] = $cfg }
			} catch {}
		}
	} catch {}

	$rows = New-Object 'System.Collections.Generic.List[object]'
	try {
		$addresses = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue
		foreach ($addr in $addresses) {
			$ip = [string]$addr.IPAddress
			if (-not (Test-PrivateIpv4 $ip)) { continue }

			$alias = [string]$addr.InterfaceAlias
			$state = [string]$addr.AddressState
			$prefixOrigin = [string]$addr.PrefixOrigin
			$gateway = ""
			try {
				$cfg = $configByIndex[[int]$addr.InterfaceIndex]
				if ($cfg -and $cfg.IPv4DefaultGateway) {
					$gateway = [string]($cfg.IPv4DefaultGateway.NextHop | Select-Object -First 1)
				}
			} catch {}

			$isVirtual = $alias -match "WSL|Hyper-V|vEthernet|VMware|VirtualBox|Loopback|Tailscale|ZeroTier|Docker"
			$isPreferred = $state -eq "Preferred"
			$isDeprecated = $state -eq "Deprecated"

			$score = 0
			if (-not $isVirtual) { $score += 100 } else { $score -= 100 }
			if ($gateway) { $score += 50 }
			if ($isPreferred) { $score += 40 }
			if ($isDeprecated) { $score -= 20 }
			if ($prefixOrigin -eq "Dhcp") { $score += 10 }
			if ($ip -like "192.168.*") { $score += 5 }

			$rows.Add([pscustomobject]@{
				InterfaceAlias = $alias
				IPAddress = $ip
				AddressState = $state
				HasGateway = [bool]$gateway
				IsVirtual = $isVirtual
				Score = $score
			}) | Out-Null
		}
	} catch {}

	return @(
		$rows |
			Sort-Object -Property `
				@{ Expression = "Score"; Descending = $true }, `
				@{ Expression = "HasGateway"; Descending = $true }, `
				@{ Expression = { $_.AddressState -eq "Preferred" }; Descending = $true }, `
				@{ Expression = "InterfaceAlias"; Descending = $false }, `
				@{ Expression = "IPAddress"; Descending = $false }
	)
}

function Get-PrimaryLocalIpv4 {
	$candidates = @(Get-CandidateLocalIpv4s)
	foreach ($candidate in $candidates) {
		if ($candidate.IsVirtual) { continue }
		if ($candidate.AddressState -ne "Preferred" -and -not $candidate.HasGateway) { continue }
		return [string]$candidate.IPAddress
	}
	if ($candidates.Count -gt 0) { return [string]$candidates[0].IPAddress }
	return $null
}

function Get-LocalChromeProfiles {
	$roots = @(
		"$env:LOCALAPPDATA\\Google\\Chrome\\User Data",
		"$env:LOCALAPPDATA\\Google\\Chrome Beta\\User Data",
		"$env:LOCALAPPDATA\\Google\\Chrome Dev\\User Data",
		"$env:LOCALAPPDATA\\Google\\Chrome SxS\\User Data"
	) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
	$rows = New-Object 'System.Collections.Generic.List[object]'
	foreach ($root in $roots) {
		$localStatePath = Join-Path $root "Local State"
		$infoCache = $null
		try {
			if (Test-Path -LiteralPath $localStatePath) {
				$localState = Get-Content -LiteralPath $localStatePath -Raw -ErrorAction Stop | ConvertFrom-Json -AsHashtable
				if ($localState.ContainsKey("profile") -and $localState["profile"].ContainsKey("info_cache")) {
					$infoCache = $localState["profile"]["info_cache"]
				}
			}
		} catch {
			$infoCache = $null
		}
		if ($null -ne $infoCache -and $infoCache -is [System.Collections.IDictionary]) {
			foreach ($key in $infoCache.Keys) {
				$profileDir = [string]$key
				$info = $infoCache[$key]
				$name = [string]($info["name"] ?? "")
				$email = [string]($info["user_name"] ?? "")
				$gaiaName = [string]($info["gaia_name"] ?? "")
				$avatar = [string]($info["avatar_icon"] ?? "")
				$label = if (-not [string]::IsNullOrWhiteSpace($email)) { $email } elseif (-not [string]::IsNullOrWhiteSpace($name)) { $name } else { $profileDir }
				$rows.Add([ordered]@{
					source = "chrome"
					userDataDir = $root
					profileDir = $profileDir
					name = $name
					email = $email
					gaiaName = $gaiaName
					label = $label
					avatarIcon = $avatar
					directUseWarning = "일반 Chrome 프로필 직접 사용은 Chrome 종료 상태에서만 안정적입니다. 운영 권장은 이 프로필로 CDP 전용 UserDataDir에 로그인 후 사용하는 방식입니다."
				}) | Out-Null
			}
		}
	}
	return @($rows | Sort-Object -Property label, profileDir)
}

function Get-HostChromeDebugProcesses([int]$port) {
	$needlePort = "--remote-debugging-port=$port"
	return @(
		Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" -ErrorAction SilentlyContinue |
			Where-Object { $_.CommandLine -and ($_.CommandLine -like "*$needlePort*") }
	)
}

function Test-HostChromeMatchesProfile([int]$port, [string]$userDataDir, [string]$profileDir) {
	$targets = @(Get-HostChromeDebugProcesses -port $port)
	if ($targets.Count -le 0) { return $false }
	$wantUser = Normalize-PathForCompare $userDataDir
	$wantProfile = ([string]$profileDir).Trim()
	if ([string]::IsNullOrWhiteSpace($wantUser) -or [string]::IsNullOrWhiteSpace($wantProfile)) { return $false }
	foreach ($target in $targets) {
		$cmd = [string]($target.CommandLine ?? "")
		if ([string]::IsNullOrWhiteSpace($cmd)) { continue }
		# Do not GetFullPath the whole cmdline; only normalize slashes/case for contains().
		$cmdNorm = (($cmd.ToLowerInvariant()) -replace '\\+', '\')
		$userOk = $cmdNorm.Contains($wantUser)
		$profileOk = (
			($cmd -like "*--profile-directory=`"$wantProfile`"*") -or
			($cmd -like "*--profile-directory=$wantProfile*") -or
			($cmd -match ("--profile-directory=`"?{0}`"?" -f [regex]::Escape($wantProfile)))
		)
		if ($userOk -and $profileOk) { return $true }
	}
	return $false
}

function Stop-HostChromeDebugPort([int]$port) {
	$targets = @(Get-HostChromeDebugProcesses -port $port)
	foreach ($target in $targets) {
		try { Stop-Process -Id ([int]$target.ProcessId) -Force -ErrorAction SilentlyContinue } catch {}
	}
	return $targets.Count
}

function Normalize-PathForCompare([string]$path) {
	if ([string]::IsNullOrWhiteSpace($path)) { return "" }
	$expanded = [Environment]::ExpandEnvironmentVariables($path)
	try { $expanded = [System.IO.Path]::GetFullPath($expanded) } catch {}
	$trimmed = $expanded.TrimEnd([char[]]@([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar))
	return (($trimmed.ToLowerInvariant()) -replace '\\+', '\')
}

function Get-RegularChromeUserDataDirConflict([string]$userDataDir, [int]$port) {
	$requested = Normalize-PathForCompare $userDataDir
	if ([string]::IsNullOrWhiteSpace($requested)) { return $null }
	$defaultChromeUserDataDir = Normalize-PathForCompare (Join-Path $env:LOCALAPPDATA "Google\Chrome\User Data")
	$needlePort = "--remote-debugging-port=$port"
	$processes = @(
		Get-CimInstance Win32_Process -Filter "Name='chrome.exe'" -ErrorAction SilentlyContinue |
			Where-Object { $_.CommandLine }
	)
	foreach ($process in $processes) {
		$cmd = [string]($process.CommandLine ?? "")
		if ($cmd -like "*$needlePort*") { continue }
		$cmdNorm = (($cmd.ToLowerInvariant()) -replace '\\+', '\')
		$usesRequestedDir = $cmdNorm.Contains($requested)
		if (-not $usesRequestedDir -and $requested -eq $defaultChromeUserDataDir -and $cmd -match 'chrome\.exe') {
			$usesRequestedDir = $true
		}
		if ($usesRequestedDir) { return $process }
	}
	return $null
}

function ConvertTo-ProcessArgumentLine([array]$Arguments) {
	$parts = @(
		foreach ($arg in @($Arguments)) {
			$text = [string]$arg
			if ($text -match '[\s"]') {
				$escaped = $text -replace '"', '\"'
				'"' + $escaped + '"'
			} else {
				$text
			}
		}
	)
	return ($parts -join " ")
}

function Start-HostChrome([int]$port, [string]$startUrl, [string]$profileDir, [bool]$Background = $true) {
	if (Wait-CdpReady -port $port -timeoutMs 800) {
		if (Test-HostChromeMatchesProfile -port $port -userDataDir $script:HostChromeUserDataDir -profileDir $profileDir) {
			Ensure-CdpPageTarget -port $port -startUrl $startUrl | Out-Null
			# Collector jobs minimize the window (Background=true).
			# UI/manual start (Background=false) must restore it — otherwise "CDP closed and cannot reopen".
			if ($Background) { Hide-HostChrome -port $port | Out-Null }
			else { Show-HostChrome -port $port | Out-Null }
			return "reused"
		}
		Write-Warn ("CDP Chrome profile mismatch on port {0}; reusing existing CDP window without forced restart. requestedProfileLabel={1}, requestedProfileDir={2}" -f $port, $script:HostChromeProfileLabel, $profileDir)
		Ensure-CdpPageTarget -port $port -startUrl $startUrl | Out-Null
		if ($Background) { Hide-HostChrome -port $port | Out-Null }
		else { Show-HostChrome -port $port | Out-Null }
		return "reused_existing_cdp_profile_mismatch"
	}
	$conflict = Get-RegularChromeUserDataDirConflict -userDataDir $script:HostChromeUserDataDir -port $port
	if ($conflict) {
		throw ("cdp_profile_in_use_by_regular_chrome: close all regular Chrome windows for UserDataDir={0} before starting CDP. conflictingPid={1}" -f $script:HostChromeUserDataDir, $conflict.ProcessId)
	}
	$psArgs = @(
		"-NoProfile",
		"-ExecutionPolicy", "Bypass",
		"-File", $startScript,
		"-Port", $port,
		"-UserDataDir", $script:HostChromeUserDataDir,
		"-NoPause"
	)
	if ($Background) { $psArgs += @("-Background") }
	if ($startUrl) { $psArgs += @("-StartUrl", $startUrl) }
	if ($profileDir) { $psArgs += @("-ProfileDir", $profileDir) }
	# Collector 자동 수집에서는 PowerShell 창과 Chrome 창이 전면으로 튀지 않도록 숨김/최소화로 실행한다.
	$windowStyle = if ($Background) { "Hidden" } else { "Normal" }
	$pwshExe = Resolve-PowerShellExe
	Start-Process -FilePath $pwshExe -ArgumentList (ConvertTo-ProcessArgumentLine $psArgs) -WindowStyle $windowStyle | Out-Null
	return "started"
}

function Get-CdpRawTabs([int]$port) {
	$tabsResponse = Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/list" -f $port) -TimeoutSec 3
	$tabs = @($tabsResponse)
	if ($tabs.Count -eq 1 -and $tabs[0] -is [array]) { $tabs = @($tabs[0]) }
	return @($tabs)
}

function Ensure-CdpPageTarget([int]$port, [string]$startUrl = "") {
	$tabs = @(Get-CdpRawTabs -port $port)
	$pages = @($tabs | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl })
	$page = $pages | Where-Object {
		$url0 = [string]($_.url ?? "")
		-not [string]::IsNullOrWhiteSpace($url0) -and $url0 -ne "about:blank" -and $url0 -notmatch "^chrome://"
	} | Select-Object -First 1
	if (-not $page -and $pages.Count -gt 0) { $page = $pages[0] }

	if (-not [string]::IsNullOrWhiteSpace($startUrl)) {
		if ($page) {
			$currentUrl = [string]($page.url ?? "")
			if ($currentUrl -eq "about:blank" -or [string]::IsNullOrWhiteSpace($currentUrl) -or $currentUrl -notlike "$startUrl*") {
				Invoke-CdpNavigateOnPage -Page $page -url $startUrl
			}
			return $page
		}
		return New-CdpPageForUrl -port $port -url $startUrl
	}

	if ($page) { return $page }
	try {
		Invoke-RestMethod -UseBasicParsing -Method Put -Uri ("http://127.0.0.1:{0}/json/new?about%3Ablank" -f $port) -TimeoutSec 3 | Out-Null
	} catch {
		try { Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/new?about%3Ablank" -f $port) -TimeoutSec 3 | Out-Null } catch {}
	}
	Start-Sleep -Milliseconds 500
	$tabs = @(Get-CdpRawTabs -port $port)
	$page = $tabs | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl } | Select-Object -First 1
	if (-not $page) { throw "cdp_page_not_found" }
	return $page
}

function Get-CdpPageByUrlPattern([int]$port, [string]$Pattern) {
	$tabs = @(Get-CdpRawTabs -port $port)
	$page = $tabs | Where-Object {
		$_.type -eq "page" -and $_.webSocketDebuggerUrl -and [string]($_.url ?? "") -match $Pattern
	} | Select-Object -First 1
	if ($page) { return $page }
	throw "cdp_page_not_found_for_pattern:$Pattern"
}

function Wait-CdpReady([int]$port, [int]$timeoutMs = 6000) {
	# Chrome이 떴더라도 보안SW/정책/프로필 잠금으로 인해 remote-debugging 포트가 안 열리는 경우가 있다.
	# UI가 /json/list를 열기 전에 여기서 "포트 오픈"까지 확인해 착시(접속 불가 페이지)를 방지한다.
	$deadline = (Get-Date).AddMilliseconds($timeoutMs)
	while ((Get-Date) -lt $deadline) {
		try {
			$r = Invoke-WebRequest -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/version" -f $port) -TimeoutSec 1
			if ($r -and $r.StatusCode -ge 200 -and $r.StatusCode -lt 300) { return $true }
		} catch {
			# ignore
		}
		Start-Sleep -Milliseconds 250
	}
	return $false
}

function ConvertTo-PlainObject($Value) {
	if ($null -eq $Value) { return $null }
	$json = $Value | ConvertTo-Json -Depth 30 -Compress
	if ([string]::IsNullOrWhiteSpace($json)) { return @{} }
	Write-Output -NoEnumerate ($json | ConvertFrom-Json)
}

function Get-CdpPage([int]$port) {
	$tabsResponse = Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/list" -f $port) -TimeoutSec 3
	$tabs = @($tabsResponse)
	if ($tabs.Count -eq 1 -and $tabs[0] -is [array]) { $tabs = @($tabs[0]) }
	$page = $tabs | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl } | Select-Object -First 1
	if ($page) { return $page }

	try {
		Invoke-RestMethod -UseBasicParsing -Method Put -Uri ("http://127.0.0.1:{0}/json/new?about%3Ablank" -f $port) -TimeoutSec 3 | Out-Null
	} catch {
		try { Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/new?about%3Ablank" -f $port) -TimeoutSec 3 | Out-Null } catch {}
	}
	Start-Sleep -Milliseconds 500

	$tabsResponse = Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/list" -f $port) -TimeoutSec 3
	$tabs = @($tabsResponse)
	if ($tabs.Count -eq 1 -and $tabs[0] -is [array]) { $tabs = @($tabs[0]) }
	$page = $tabs | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl } | Select-Object -First 1
	if (-not $page) { throw "cdp_page_not_found" }
	return $page
}

function New-CdpPageForUrl([int]$port, [string]$url) {
	$encoded = [Uri]::EscapeDataString($url)
	try {
		$page = Invoke-RestMethod -UseBasicParsing -Method Put -Uri ("http://127.0.0.1:{0}/json/new?{1}" -f $port, $encoded) -TimeoutSec 5
	} catch {
		$page = Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/new?{1}" -f $port, $encoded) -TimeoutSec 5
	}
	Start-Sleep -Milliseconds 500
	if ($page -and $page.webSocketDebuggerUrl) { return $page }
	$tabsResponse = Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/list" -f $port) -TimeoutSec 3
	$tabs = @($tabsResponse)
	if ($tabs.Count -eq 1 -and $tabs[0] -is [array]) { $tabs = @($tabs[0]) }
	$match = $tabs | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl -and ([string]$_.url) -eq $url } | Select-Object -First 1
	if ($match) { return $match }
	throw "cdp_new_page_not_found"
}

function Close-CdpPagesByUrlRegex([int]$port, [string]$UrlRegex) {
	try {
		$tabsResponse = Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/list" -f $port) -TimeoutSec 3
		$tabs = @($tabsResponse)
		if ($tabs.Count -eq 1 -and $tabs[0] -is [array]) { $tabs = @($tabs[0]) }
		foreach ($tab in $tabs) {
			$tabId = [string]($tab.id ?? "")
			$tabUrl = [string]($tab.url ?? "")
			$tabType = [string]($tab.type ?? "")
			if ([string]::IsNullOrWhiteSpace($tabId) -or $tabType -ne "page" -or $tabUrl -notmatch $UrlRegex) { continue }
			try {
				Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/close/{1}" -f $port, [Uri]::EscapeDataString($tabId)) -TimeoutSec 3 | Out-Null
			} catch {}
		}
		Start-Sleep -Milliseconds 700
	} catch {}
}

function Invoke-CdpEvaluateOnPage($Page, [string]$expression, [int]$timeoutMs = 30000) {
	$wsUrl = [string]$Page.webSocketDebuggerUrl
	if ([string]::IsNullOrWhiteSpace($wsUrl)) { throw "cdp_websocket_not_found" }
	$client = [System.Net.WebSockets.ClientWebSocket]::new()
	$cts = [Threading.CancellationTokenSource]::new()
	try {
		$cts.CancelAfter($timeoutMs)
		$client.ConnectAsync([Uri]$wsUrl, $cts.Token).GetAwaiter().GetResult()
		$request = @{
			id = 1
			method = "Runtime.evaluate"
			params = @{
				expression = $expression
				returnByValue = $true
				awaitPromise = $true
			}
		} | ConvertTo-Json -Depth 20 -Compress
		$bytes = [Text.Encoding]::UTF8.GetBytes($request)
		$client.SendAsync([ArraySegment[byte]]::new($bytes), [System.Net.WebSockets.WebSocketMessageType]::Text, $true, $cts.Token).GetAwaiter().GetResult()
		$buffer = New-Object byte[] 65536
		$chunks = New-Object 'System.Collections.Generic.List[string]'
		while ($true) {
			$result = $client.ReceiveAsync([ArraySegment[byte]]::new($buffer), $cts.Token).GetAwaiter().GetResult()
			if ($result.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) { break }
			$chunks.Add([Text.Encoding]::UTF8.GetString($buffer, 0, $result.Count)) | Out-Null
			if ($result.EndOfMessage) {
				$text = ($chunks -join "")
				$chunks.Clear()
				$msg = $text | ConvertFrom-Json
				if ($msg.id -eq 1) {
					$errorProp = $msg.PSObject.Properties["error"]
					if ($null -ne $errorProp) { throw ("cdp_eval_error: " + (($errorProp.Value | ConvertTo-Json -Compress))) }
					$resultProp = $msg.PSObject.Properties["result"]
					$resultObj = if ($null -ne $resultProp) { $resultProp.Value } else { $null }
					if ($null -eq $resultObj) { throw "cdp_eval_missing_result" }
					$topExceptionDetails = if ($null -ne $msg.PSObject.Properties["exceptionDetails"]) { $msg.exceptionDetails } else { $null }
					$resultExceptionDetails = if ($null -ne $resultObj.PSObject.Properties["exceptionDetails"]) { $resultObj.exceptionDetails } else { $null }
					if ($null -ne $topExceptionDetails) { throw ("cdp_eval_exception: " + (($topExceptionDetails | ConvertTo-Json -Compress))) }
					if ($null -ne $resultExceptionDetails) { throw ("cdp_eval_exception: " + (($resultExceptionDetails | ConvertTo-Json -Compress))) }
					$value = $null
					try { $value = $resultObj.result.value } catch { $value = $null }
					$plain = @(ConvertTo-PlainObject $value) | Select-Object -Last 1
					Write-Output -NoEnumerate $plain
					return
				}
			}
		}
		throw "cdp_eval_no_response"
	} catch [System.OperationCanceledException] {
		throw "cdp_eval_timeout"
	} finally {
		try { $cts.Dispose() } catch {}
		try { $client.Dispose() } catch {}
	}
}

function Invoke-CdpEvaluate([int]$port, [string]$expression, [int]$timeoutMs = 30000) {
	$page = Get-CdpPage -port $port
	return Invoke-CdpEvaluateOnPage -Page $page -expression $expression -timeoutMs $timeoutMs
}

function Invoke-CdpNavigateOnPage($Page, [string]$url) {
	if ([string]::IsNullOrWhiteSpace($url)) { return }
	$wsUrl = [string]$Page.webSocketDebuggerUrl
	if ([string]::IsNullOrWhiteSpace($wsUrl)) { throw "cdp_websocket_not_found" }
	$client = [System.Net.WebSockets.ClientWebSocket]::new()
	$cts = [Threading.CancellationTokenSource]::new()
	try {
		$cts.CancelAfter(12000)
		$client.ConnectAsync([Uri]$wsUrl, $cts.Token).GetAwaiter().GetResult()
		Send-CdpWsJson -Client $client -Payload @{ id = 1; method = "Page.enable"; params = @{} } -Token $cts.Token
		Send-CdpWsJson -Client $client -Payload @{ id = 2; method = "Runtime.evaluate"; params = @{ expression = "(() => { try { window.onbeforeunload = null; return true; } catch (e) { return false; } })()"; returnByValue = $true; awaitPromise = $true } } -Token $cts.Token
		Send-CdpWsJson -Client $client -Payload @{ id = 3; method = "Page.navigate"; params = @{ url = $url } } -Token $cts.Token
		$buffer = New-Object byte[] 65536
		$chunks = New-Object 'System.Collections.Generic.List[string]'
		while ($true) {
			$result = $client.ReceiveAsync([ArraySegment[byte]]::new($buffer), $cts.Token).GetAwaiter().GetResult()
			if ($result.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) { break }
			$chunks.Add([Text.Encoding]::UTF8.GetString($buffer, 0, $result.Count)) | Out-Null
			if (-not $result.EndOfMessage) { continue }
			$text = ($chunks -join "")
			$chunks.Clear()
			$msg = $text | ConvertFrom-Json
			if ($msg.id -eq 3) {
				$errorProp = $msg.PSObject.Properties["error"]
				if ($null -ne $errorProp) { throw ("cdp_navigate_error: " + (($errorProp.Value | ConvertTo-Json -Compress))) }
				return
			}
		}
		throw "cdp_navigate_no_response"
	} catch [System.OperationCanceledException] {
		throw "cdp_navigate_timeout"
	} finally {
		try { $cts.Dispose() } catch {}
		try { $client.Dispose() } catch {}
	}
}

function Send-CdpWsJson($Client, [hashtable]$Payload, [Threading.CancellationToken]$Token) {
	$json = $Payload | ConvertTo-Json -Depth 20 -Compress
	$bytes = [Text.Encoding]::UTF8.GetBytes($json)
	$Client.SendAsync([ArraySegment[byte]]::new($bytes), [System.Net.WebSockets.WebSocketMessageType]::Text, $true, $Token).GetAwaiter().GetResult()
}

function Invoke-CdpNavigate([int]$port, [string]$url) {
	if ([string]::IsNullOrWhiteSpace($url)) { return }
	$page = Get-CdpPage -port $port
	$client = [System.Net.WebSockets.ClientWebSocket]::new()
	$cts = [Threading.CancellationTokenSource]::new()
	try {
		$cts.CancelAfter(12000)
		$client.ConnectAsync([Uri]([string]$page.webSocketDebuggerUrl), $cts.Token).GetAwaiter().GetResult()
		Send-CdpWsJson -Client $client -Payload @{ id = 1; method = "Page.enable"; params = @{} } -Token $cts.Token
		Send-CdpWsJson -Client $client -Payload @{
			id = 2
			method = "Runtime.evaluate"
			params = @{
				expression = "(() => { try { window.onbeforeunload = null; return true; } catch (e) { return false; } })()"
				returnByValue = $true
				awaitPromise = $true
			}
		} -Token $cts.Token
		Send-CdpWsJson -Client $client -Payload @{ id = 3; method = "Page.navigate"; params = @{ url = $url } } -Token $cts.Token

		$buffer = New-Object byte[] 65536
		$chunks = New-Object 'System.Collections.Generic.List[string]'
		while ($true) {
			$result = $client.ReceiveAsync([ArraySegment[byte]]::new($buffer), $cts.Token).GetAwaiter().GetResult()
			if ($result.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) { break }
			$chunks.Add([Text.Encoding]::UTF8.GetString($buffer, 0, $result.Count)) | Out-Null
			if (-not $result.EndOfMessage) { continue }
			$text = ($chunks -join "")
			$chunks.Clear()
			$msg = $text | ConvertFrom-Json
			if ([string]($msg.method) -eq "Page.javascriptDialogOpening") {
				# GFA edit pages can show "save changes before leaving" prompts between creatives.
				# Accepting the beforeunload dialog allows the collector to leave the current edit page.
				Send-CdpWsJson -Client $client -Payload @{ id = 4; method = "Page.handleJavaScriptDialog"; params = @{ accept = $true } } -Token $cts.Token
				continue
			}
			if ($msg.id -eq 3) {
				$errorProp = $msg.PSObject.Properties["error"]
				if ($null -ne $errorProp) { throw ("cdp_navigate_error: " + (($errorProp.Value | ConvertTo-Json -Compress))) }
				return
			}
		}
		throw "cdp_navigate_no_response"
	} catch [System.OperationCanceledException] {
		throw "cdp_navigate_timeout"
	} finally {
		try { $cts.Dispose() } catch {}
		try { $client.Dispose() } catch {}
	}
}

function Invoke-CdpJsonCommand([string]$wsUrl, [string]$method, [hashtable]$params, [int]$id = 1, [int]$timeoutMs = 5000) {
	if ([string]::IsNullOrWhiteSpace($wsUrl)) { throw "cdp_websocket_not_found" }
	$client = [System.Net.WebSockets.ClientWebSocket]::new()
	$cts = [Threading.CancellationTokenSource]::new()
	try {
		$cts.CancelAfter($timeoutMs)
		$client.ConnectAsync([Uri]$wsUrl, $cts.Token).GetAwaiter().GetResult()
		$request = @{
			id = $id
			method = $method
			params = $params
		} | ConvertTo-Json -Depth 10 -Compress
		$bytes = [Text.Encoding]::UTF8.GetBytes($request)
		$client.SendAsync([ArraySegment[byte]]::new($bytes), [System.Net.WebSockets.WebSocketMessageType]::Text, $true, $cts.Token).GetAwaiter().GetResult()
		$buffer = New-Object byte[] 65536
		$chunks = New-Object 'System.Collections.Generic.List[string]'
		while ($true) {
			$result = $client.ReceiveAsync([ArraySegment[byte]]::new($buffer), $cts.Token).GetAwaiter().GetResult()
			if ($result.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) { break }
			$chunks.Add([Text.Encoding]::UTF8.GetString($buffer, 0, $result.Count)) | Out-Null
			if (-not $result.EndOfMessage) { continue }
			$text = ($chunks -join "")
			$chunks.Clear()
			$msg = $text | ConvertFrom-Json
			if ($msg.id -ne $id) { continue }
			if ($null -ne $msg.PSObject.Properties["error"]) {
				throw ("cdp_command_error:{0}:{1}" -f $method, (($msg.error | ConvertTo-Json -Compress)))
			}
			return $msg.result
		}
		throw "cdp_command_no_response:$method"
	} catch [System.OperationCanceledException] {
		throw "cdp_command_timeout:$method"
	} finally {
		try { $cts.Dispose() } catch {}
		try { $client.Dispose() } catch {}
	}
}

function Invoke-CdpPageCommand([int]$port, [string]$method, [hashtable]$params, [int]$id = 1, [int]$timeoutMs = 5000) {
	$page = Get-CdpPage -port $port
	$wsUrl = [string]$page.webSocketDebuggerUrl
	if ([string]::IsNullOrWhiteSpace($wsUrl)) { throw "cdp_websocket_not_found" }
	return Invoke-CdpJsonCommand -wsUrl $wsUrl -method $method -params $params -id $id -timeoutMs $timeoutMs
}

function Invoke-CdpTrustedTextInput([int]$port, [string]$Text, [int]$DelayMs = 90) {
	$null = Restore-HostChromeWindowForInput -Page (Get-CdpPage -port $port)
	Invoke-CdpPageCommand -port $port -method "Input.dispatchKeyEvent" -params @{
		type = "keyDown"; key = "Control"; code = "ControlLeft"; windowsVirtualKeyCode = 17; nativeVirtualKeyCode = 17; modifiers = 2
	} -id 9301 -timeoutMs 5000 | Out-Null
	Invoke-CdpPageCommand -port $port -method "Input.dispatchKeyEvent" -params @{
		type = "keyDown"; key = "a"; code = "KeyA"; windowsVirtualKeyCode = 65; nativeVirtualKeyCode = 65; modifiers = 2
	} -id 9302 -timeoutMs 5000 | Out-Null
	Invoke-CdpPageCommand -port $port -method "Input.dispatchKeyEvent" -params @{
		type = "keyUp"; key = "a"; code = "KeyA"; windowsVirtualKeyCode = 65; nativeVirtualKeyCode = 65; modifiers = 2
	} -id 9303 -timeoutMs 5000 | Out-Null
	Invoke-CdpPageCommand -port $port -method "Input.dispatchKeyEvent" -params @{
		type = "keyUp"; key = "Control"; code = "ControlLeft"; windowsVirtualKeyCode = 17; nativeVirtualKeyCode = 17; modifiers = 0
	} -id 9304 -timeoutMs 5000 | Out-Null
	Start-Sleep -Milliseconds 80
	Invoke-CdpPageCommand -port $port -method "Input.dispatchKeyEvent" -params @{
		type = "keyDown"; key = "Backspace"; code = "Backspace"; windowsVirtualKeyCode = 8; nativeVirtualKeyCode = 8
	} -id 9305 -timeoutMs 5000 | Out-Null
	Invoke-CdpPageCommand -port $port -method "Input.dispatchKeyEvent" -params @{
		type = "keyUp"; key = "Backspace"; code = "Backspace"; windowsVirtualKeyCode = 8; nativeVirtualKeyCode = 8
	} -id 9306 -timeoutMs 5000 | Out-Null
	Start-Sleep -Milliseconds 120
	foreach ($ch in ([char[]]$Text)) {
		$key = [string]$ch
		$code = ""
		$vk = 0
		if ($key -match "^[0-9]$") {
			$code = "Digit$key"
			$vk = 48 + [int]::Parse($key)
		} elseif ($key -eq ".") {
			$code = "Period"
			$vk = 190
		} else {
			$code = $key
			$vk = [int][char]$key
		}
		Invoke-CdpPageCommand -port $port -method "Input.dispatchKeyEvent" -params @{
			type = "rawKeyDown"; key = $key; code = $code; windowsVirtualKeyCode = $vk; nativeVirtualKeyCode = $vk
		} -id 9307 -timeoutMs 5000 | Out-Null
		Start-Sleep -Milliseconds 25
		Invoke-CdpPageCommand -port $port -method "Input.dispatchKeyEvent" -params @{
			type = "char"; key = $key; code = $code; windowsVirtualKeyCode = $vk; nativeVirtualKeyCode = $vk; text = $key; unmodifiedText = $key
		} -id 9308 -timeoutMs 5000 | Out-Null
		Start-Sleep -Milliseconds 25
		Invoke-CdpPageCommand -port $port -method "Input.dispatchKeyEvent" -params @{
			type = "keyUp"; key = $key; code = $code; windowsVirtualKeyCode = $vk; nativeVirtualKeyCode = $vk
		} -id 9309 -timeoutMs 5000 | Out-Null
		if ($DelayMs -gt 0) { Start-Sleep -Milliseconds $DelayMs }
	}
}

function Invoke-CdpTrustedMouseClick([int]$port, [double]$X, [double]$Y) {
	Invoke-CdpTrustedMouseClickOnPage -Page (Get-CdpPage -port $port) -X $X -Y $Y
}

function Invoke-CdpTrustedMouseClickOnPage($Page, [double]$X, [double]$Y) {
	$wsUrl = [string]($Page.webSocketDebuggerUrl ?? "")
	if ([string]::IsNullOrWhiteSpace($wsUrl)) { throw "cdp_websocket_not_found" }
	$null = Restore-HostChromeWindowForInput -Page $Page
	Invoke-CdpJsonCommand -wsUrl $wsUrl -method "Input.dispatchMouseEvent" -params @{
		type = "mouseMoved"; x = $X; y = $Y; button = "none"; buttons = 0
	} -id 9321 -timeoutMs 5000 | Out-Null
	Start-Sleep -Milliseconds 80
	Invoke-CdpJsonCommand -wsUrl $wsUrl -method "Input.dispatchMouseEvent" -params @{
		type = "mousePressed"; x = $X; y = $Y; button = "left"; buttons = 1; clickCount = 1
	} -id 9322 -timeoutMs 5000 | Out-Null
	Start-Sleep -Milliseconds 120
	Invoke-CdpJsonCommand -wsUrl $wsUrl -method "Input.dispatchMouseEvent" -params @{
		type = "mouseReleased"; x = $X; y = $Y; button = "left"; buttons = 0; clickCount = 1
	} -id 9323 -timeoutMs 5000 | Out-Null
}

function Invoke-CdpKeyEventOnPage($Page, [hashtable]$Params, [int]$Id) {
	$wsUrl = [string]($Page.webSocketDebuggerUrl ?? "")
	if ([string]::IsNullOrWhiteSpace($wsUrl)) { throw "cdp_websocket_not_found" }
	Invoke-CdpJsonCommand -wsUrl $wsUrl -method "Input.dispatchKeyEvent" -params $Params -id $Id -timeoutMs 5000 | Out-Null
}

function Set-CdpFocusedInputTextOnPage($Page, [string]$Text) {
	$wsUrl = [string]($Page.webSocketDebuggerUrl ?? "")
	if ([string]::IsNullOrWhiteSpace($wsUrl)) { throw "cdp_websocket_not_found" }
	Invoke-CdpKeyEventOnPage -Page $Page -Params @{ type = "keyDown"; key = "Control"; code = "ControlLeft"; windowsVirtualKeyCode = 17; nativeVirtualKeyCode = 17; modifiers = 2 } -Id 9331
	Invoke-CdpKeyEventOnPage -Page $Page -Params @{ type = "keyDown"; key = "a"; code = "KeyA"; windowsVirtualKeyCode = 65; nativeVirtualKeyCode = 65; modifiers = 2 } -Id 9332
	Invoke-CdpKeyEventOnPage -Page $Page -Params @{ type = "keyUp"; key = "a"; code = "KeyA"; windowsVirtualKeyCode = 65; nativeVirtualKeyCode = 65; modifiers = 2 } -Id 9333
	Invoke-CdpKeyEventOnPage -Page $Page -Params @{ type = "keyUp"; key = "Control"; code = "ControlLeft"; windowsVirtualKeyCode = 17; nativeVirtualKeyCode = 17; modifiers = 0 } -Id 9334
	Start-Sleep -Milliseconds 80
	Invoke-CdpKeyEventOnPage -Page $Page -Params @{ type = "keyDown"; key = "Backspace"; code = "Backspace"; windowsVirtualKeyCode = 8; nativeVirtualKeyCode = 8 } -Id 9335
	Invoke-CdpKeyEventOnPage -Page $Page -Params @{ type = "keyUp"; key = "Backspace"; code = "Backspace"; windowsVirtualKeyCode = 8; nativeVirtualKeyCode = 8 } -Id 9336
	Start-Sleep -Milliseconds 120
	Invoke-CdpJsonCommand -wsUrl $wsUrl -method "Input.insertText" -params @{ text = $Text } -id 9337 -timeoutMs 5000 | Out-Null
}

function Submit-CdpFocusedInputOnPage($Page) {
	Invoke-CdpKeyEventOnPage -Page $Page -Params @{ type = "keyDown"; key = "Enter"; code = "Enter"; text = "`r"; unmodifiedText = "`r"; windowsVirtualKeyCode = 13; nativeVirtualKeyCode = 13 } -Id 9338
	Invoke-CdpKeyEventOnPage -Page $Page -Params @{ type = "keyUp"; key = "Enter"; code = "Enter"; windowsVirtualKeyCode = 13; nativeVirtualKeyCode = 13 } -Id 9339
}

# 찾은 요소(window.__erp2SearchClickTarget)가 멈춘 상태로 그 좌표의 맨 위에 있을 때만 누른다.
# 확인되지 않으면 누르지 않고 $false 를 돌려준다(다른 위치·DOM 방식으로 대신 누르지 않는다).
# 마지막 확인 결과(이유·대상·맨 위 요소)는 $script:MobileOrganicLastClickCheck 에 남겨 실패 사유에 붙인다.
function Invoke-MobileOrganicVerifiedClick($Page) {
	$verifyExpression = @'
(async () => {
  const desc = (e) => e ? (e.tagName + (e.id ? '#' + e.id : '') + (typeof e.className === 'string' && e.className.trim() ? '.' + e.className.trim().split(/\s+/).slice(0, 2).join('.') : '')) : 'none';
  const vis = document.visibilityState;
  const t = window.__erp2SearchClickTarget;
  if (!t || !t.isConnected) return { ok: false, reason: 'target_missing', vis };
  const center = () => { const r = t.getBoundingClientRect(); return { x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2, w: r.width, h: r.height }; };
  const a = center();
  await new Promise((resolve) => setTimeout(resolve, 120));
  const b = center();
  const base = { ok: false, vis, target: desc(t), at: Math.round(b.x) + ',' + Math.round(b.y), view: window.innerWidth + 'x' + window.innerHeight };
  if (b.w <= 0 || b.h <= 0) return { ...base, reason: 'target_hidden' };
  if (Math.abs(a.x - b.x) > 1 || Math.abs(a.y - b.y) > 1) return { ...base, reason: 'target_moving' };
  if (b.x < 0 || b.y < 0 || b.x > window.innerWidth || b.y > window.innerHeight) return { ...base, reason: 'target_offscreen' };
  const el = document.elementFromPoint(b.x, b.y);
  if (!el || !(el === t || t.contains(el))) return { ...base, reason: 'target_covered', top: desc(el) };
  return { ok: true, x: b.x, y: b.y };
})()
'@
	$script:MobileOrganicLastClickCheck = "check=no_result"
	for ($try = 0; $try -lt 4; $try++) {
		$check = @(Invoke-CdpEvaluateOnPage -Page $Page -expression $verifyExpression -timeoutMs 5000) | Select-Object -Last 1
		if ((Get-MetricValue $check "ok") -eq $true) {
			Invoke-CdpTrustedMouseClickOnPage -Page $Page -X ([double](Get-MetricValue $check "x")) -Y ([double](Get-MetricValue $check "y"))
			return $true
		}
		$parts = @("check=" + [string](Get-MetricValue $check "reason"))
		foreach ($k in @("top", "target", "at", "view", "vis")) {
			$v = [string](Get-MetricValue $check $k)
			if (-not [string]::IsNullOrWhiteSpace($v)) { $parts += ("{0}={1}" -f $k, $v) }
		}
		$script:MobileOrganicLastClickCheck = ($parts -join ";") -replace "\s+", ""
		if ([string](Get-MetricValue $check "reason") -eq "target_missing") { break }
		Start-Sleep -Milliseconds 250
	}
	return $false
}

# 모바일 쇼핑 검색창에 키워드를 입력하고 검색한다. 캡차·제한 화면이면 fatal 로 돌려주고, 우회하지 않는다.
function Invoke-MobileOrganicSearchSubmit($Page, [string]$Keyword) {
	$finderExpression = @'
(async () => {
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const text = compact(document.body?.innerText || '');
  let navStatus = 0;
  try {
    const nav = (performance.getEntriesByType('navigation') || [])[0];
    navStatus = Number(nav && nav.responseStatus) || 0;
  } catch (_) {}
  if ([403, 418, 429].includes(navStatus)) {
    return { ok: false, fatal: true, reason: 'mobile_search_restricted_or_captcha', http_status: navStatus, page_url: location.href, title: document.title };
  }
  if (/보안\s*확인|자동입력|captcha|캡차|로봇이\s*아닙니다|접속이\s*제한|접속이\s*일시적으로\s*제한|비정상적인\s*접근/i.test(text.slice(0, 2000))) {
    return { ok: false, fatal: true, reason: 'mobile_search_restricted_or_captcha', page_url: location.href, title: document.title, body_sample: text.slice(0, 400) };
  }
  try { window.scrollTo(0, 0); } catch (_) {}
  await new Promise((resolve) => setTimeout(resolve, 200));
  const visible = (el) => {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 40 && r.height > 12 && r.bottom > 0 && r.top < window.innerHeight;
  };
  const onTop = (el) => {
    const r = el.getBoundingClientRect();
    const top = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2);
    return !!top && (top === el || el.contains(top) || top.contains(el));
  };
  const inputs = Array.from(document.querySelectorAll('input'))
    .filter((el) => !el.disabled && !el.readOnly && /^(text|search)?$/i.test(String(el.getAttribute('type') || '')) && visible(el) && onTop(el));
  const hit = inputs.map((el) => {
    const label = compact([el.getAttribute('name'), el.id, el.getAttribute('placeholder'), el.getAttribute('aria-label'), el.className].join(' '));
    let score = 0;
    if (el.getAttribute('name') === 'query') score += 2000;
    if (/검색|search|query/i.test(label)) score += 1000;
    if (el.getBoundingClientRect().top < window.innerHeight * 0.3) score += 200;
    return { el, score };
  }).filter((x) => x.score >= 1000).sort((a, b) => b.score - a.score)[0];
  if (hit) {
    // 미리 focus() 하지 않는다: 네이버 첫 화면은 초점만으로 검색 레이어를 열고 이 입력창을 숨겨, 누를 자리에 다른 항목이 온다.
    window.__erp2SearchClickTarget = hit.el;
    const r = hit.el.getBoundingClientRect();
    return { ok: true, x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2, page_url: location.href, title: document.title };
  }
  const trigger = Array.from(document.querySelectorAll('[class*="searchInput"], [class*="search_input"], [role="search"], [aria-label*="검색"]'))
    .filter((el) => { if (!visible(el)) return false; const r = el.getBoundingClientRect(); return r.top < window.innerHeight * 0.3 && r.height <= 120; })
    .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)[0];
  if (trigger) {
    window.__erp2SearchClickTarget = trigger;
    const r = trigger.getBoundingClientRect();
    return { ok: false, fatal: false, reason: 'mobile_search_input_behind_trigger', trigger_x: (r.left + r.right) / 2, trigger_y: (r.top + r.bottom) / 2, page_url: location.href, title: document.title };
  }
  return { ok: false, fatal: false, reason: 'mobile_search_input_not_found', input_count: inputs.length, page_url: location.href, title: document.title, body_sample: text.slice(0, 300) };
})()
'@
	$typedCheckExpression = @'
(() => {
  const expected = __EXPECTED_KEYWORD__;
  const normalize = (v) => String(v || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const el = document.activeElement;
  const value = el && 'value' in el ? String(el.value || '') : '';
  return { ok: normalize(value) === normalize(expected), value, tag: el ? el.tagName : '', name: el ? String(el.getAttribute('name') || '') : '' };
})()
'@
	$hit = @(Invoke-CdpEvaluateOnPage -Page $Page -expression $finderExpression -timeoutMs 10000) | Select-Object -Last 1
	if ((Get-MetricValue $hit "fatal") -eq $true) { return $hit }
	if ((Get-MetricValue $hit "ok") -ne $true -and [string](Get-MetricValue $hit "reason") -eq "mobile_search_input_behind_trigger") {
		if (-not (Invoke-MobileOrganicVerifiedClick -Page $Page)) {
			return @{ ok = $false; fatal = $false; reason = ("mobile_search_click_target_unverified " + $script:MobileOrganicLastClickCheck); page_url = [string](Get-MetricValue $hit "page_url") }
		}
		Start-Sleep -Milliseconds 700
		$hit = @(Invoke-CdpEvaluateOnPage -Page $Page -expression $finderExpression -timeoutMs 10000) | Select-Object -Last 1
		if ((Get-MetricValue $hit "fatal") -eq $true) { return $hit }
	}
	if ((Get-MetricValue $hit "ok") -ne $true) {
		$reason = [string](Get-MetricValue $hit "reason")
		if ([string]::IsNullOrWhiteSpace($reason) -or $reason -eq "mobile_search_input_behind_trigger") { $reason = "mobile_search_input_not_found" }
		return @{ ok = $false; fatal = $false; reason = $reason; page_url = [string](Get-MetricValue $hit "page_url") }
	}
	if (-not (Invoke-MobileOrganicVerifiedClick -Page $Page)) {
		return @{ ok = $false; fatal = $false; reason = ("mobile_search_click_target_unverified " + $script:MobileOrganicLastClickCheck); page_url = [string](Get-MetricValue $hit "page_url") }
	}
	Start-Sleep -Milliseconds 600
	# 네이버 첫 화면 검색창은 누르면 진짜 입력창이 따로 열리고 입력 초점은 옮겨지지 않는다.
	$focusExpression = "(() => { const el = document.activeElement; if (!el || el.tagName !== 'INPUT' || el.readOnly || el.disabled) return { ok: false }; const r = el.getBoundingClientRect(); if (r.width <= 40 || r.height <= 12) return { ok: false }; const top = document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2); return { ok: !!top && (top === el || el.contains(top) || top.contains(el)) }; })()"
	$focused = @(Invoke-CdpEvaluateOnPage -Page $Page -expression $focusExpression -timeoutMs 5000) | Select-Object -Last 1
	if ((Get-MetricValue $focused "ok") -ne $true) {
		$hit = @(Invoke-CdpEvaluateOnPage -Page $Page -expression $finderExpression -timeoutMs 10000) | Select-Object -Last 1
		if ((Get-MetricValue $hit "fatal") -eq $true) { return $hit }
		if ((Get-MetricValue $hit "ok") -ne $true) {
			return @{ ok = $false; fatal = $false; reason = "mobile_search_input_not_found"; page_url = [string](Get-MetricValue $hit "page_url") }
		}
		if (-not (Invoke-MobileOrganicVerifiedClick -Page $Page)) {
			return @{ ok = $false; fatal = $false; reason = ("mobile_search_click_target_unverified " + $script:MobileOrganicLastClickCheck); page_url = [string](Get-MetricValue $hit "page_url") }
		}
		Start-Sleep -Milliseconds 300
	}
	Set-CdpFocusedInputTextOnPage -Page $Page -Text $Keyword
	Start-Sleep -Milliseconds (Get-Random -Minimum 300 -Maximum 701)
	$typed = @(Invoke-CdpEvaluateOnPage -Page $Page -expression ($typedCheckExpression.Replace("__EXPECTED_KEYWORD__", ($Keyword | ConvertTo-Json -Compress))) -timeoutMs 5000) | Select-Object -Last 1
	if ((Get-MetricValue $typed "ok") -ne $true) {
		return @{ ok = $false; fatal = $false; reason = "mobile_search_input_value_mismatch"; typed_value = [string](Get-MetricValue $typed "value"); page_url = [string](Get-MetricValue $hit "page_url") }
	}
	Submit-CdpFocusedInputOnPage -Page $Page
	return @{ ok = $true; fatal = $false; page_url = [string](Get-MetricValue $hit "page_url") }
}

$script:MobileOrganicEntryUrl = "https://m.naver.com/"

# 수집 세션의 첫 키워드: 네이버 모바일 첫 화면 → 통합검색 → 결과 화면의 "쇼핑" 탭 클릭.
# 쇼핑 탭이 없으면 쇼핑 주소로 직접 이동하지 않고 실패로 돌려준다.
function Invoke-MobileOrganicIntegratedSearchEntry($Page, [string]$Keyword) {
	Invoke-CdpNavigateOnPage -Page $Page -url $script:MobileOrganicEntryUrl | Out-Null
	Start-Sleep -Milliseconds (Get-Random -Minimum 2500 -Maximum 4001)
	$submit = Invoke-MobileOrganicSearchSubmit -Page $Page -Keyword $Keyword
	if ((Get-MetricValue $submit "ok") -ne $true) { return $submit }
	$tabExpression = @'
(() => {
  const expected = __EXPECTED_KEYWORD__;
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const normalize = (v) => compact(v).toLowerCase();
  const text = compact(document.body?.innerText || '');
  let navStatus = 0;
  try {
    const nav = (performance.getEntriesByType('navigation') || [])[0];
    navStatus = Number(nav && nav.responseStatus) || 0;
  } catch (_) {}
  if ([403, 418, 429].includes(navStatus)) {
    return { ok: false, fatal: true, reason: 'mobile_search_restricted_or_captcha', http_status: navStatus, page_url: location.href };
  }
  if (/보안\s*확인|자동입력|captcha|캡차|로봇이\s*아닙니다|접속이\s*제한|접속이\s*일시적으로\s*제한|비정상적인\s*접근/i.test(text.slice(0, 2000))) {
    return { ok: false, fatal: true, reason: 'mobile_search_restricted_or_captcha', page_url: location.href, body_sample: text.slice(0, 400) };
  }
  const onResult = /(^|\.)m\.search\.naver\.com$/i.test(location.hostname || '')
    && normalize(new URLSearchParams(location.search || '').get('query')) === normalize(expected);
  if (!onResult) return { ok: false, waiting: true, reason: 'mobile_integrated_search_not_ready', page_url: location.href };
  const link = Array.from(document.querySelectorAll('a[href]')).find((a) => {
    if (compact(a.innerText) !== '쇼핑') return false;
    try {
      const u = new URL(a.href);
      return u.hostname === 'msearch.shopping.naver.com' && /^\/search\/all\/?$/.test(u.pathname) && normalize(u.searchParams.get('query')) === normalize(expected);
    } catch (_) { return false; }
  });
  if (!link) return { ok: false, fatal: false, reason: 'mobile_entry_shopping_tab_not_found', page_url: location.href };
  if (String(link.target || '').toLowerCase() === '_blank') return { ok: false, fatal: false, reason: 'mobile_entry_shopping_tab_new_window', page_url: location.href };
  try { link.scrollIntoView({ block: 'center', inline: 'center' }); } catch (_) {}
  const r = link.getBoundingClientRect();
  if (r.width <= 0 || r.height <= 0) return { ok: false, fatal: false, reason: 'mobile_entry_shopping_tab_not_found', page_url: location.href };
  window.__erp2SearchClickTarget = link;
  return { ok: true, x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2, href: link.href, page_url: location.href };
})()
'@
	$tabExpression = $tabExpression.Replace("__EXPECTED_KEYWORD__", ($Keyword | ConvertTo-Json -Compress))
	$tab = $null
	for ($try = 0; $try -lt 10; $try++) {
		Start-Sleep -Milliseconds 700
		$tab = @(Invoke-CdpEvaluateOnPage -Page $Page -expression $tabExpression -timeoutMs 5000) | Select-Object -Last 1
		if ((Get-MetricValue $tab "fatal") -eq $true -or (Get-MetricValue $tab "ok") -eq $true) { break }
	}
	if ((Get-MetricValue $tab "ok") -ne $true) {
		if ((Get-MetricValue $tab "fatal") -eq $true) { return $tab }
		$reason = [string](Get-MetricValue $tab "reason")
		if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "mobile_integrated_search_not_ready" }
		return @{ ok = $false; fatal = $false; reason = $reason; page_url = [string](Get-MetricValue $tab "page_url") }
	}
	$hostExpression = "(() => ({ host: String(location.hostname || '') }))()"
	$tabHref = [string](Get-MetricValue $tab "href")
	for ($clickTry = 0; $clickTry -lt 2; $clickTry++) {
		Start-Sleep -Milliseconds (Get-Random -Minimum 800 -Maximum 1501)
		if (-not (Invoke-MobileOrganicVerifiedClick -Page $Page)) {
			return @{ ok = $false; fatal = $false; reason = ("mobile_entry_click_target_unverified " + $script:MobileOrganicLastClickCheck); page_url = [string](Get-MetricValue $tab "page_url") }
		}
		for ($wait = 0; $wait -lt 8; $wait++) {
			Start-Sleep -Milliseconds 700
			$where = @(Invoke-CdpEvaluateOnPage -Page $Page -expression $hostExpression -timeoutMs 5000) | Select-Object -Last 1
			if ([string](Get-MetricValue $where "host") -eq "msearch.shopping.naver.com") {
				return @{ ok = $true; fatal = $false; page_url = $tabHref; click_tries = ($clickTry + 1) }
			}
		}
		if ($clickTry -ge 1) { break }
		# 탭을 눌렀는데 쇼핑 화면으로 넘어가지 않으면 탭 위치를 다시 찾아 한 번만 더 누른다.
		$tab = @(Invoke-CdpEvaluateOnPage -Page $Page -expression $tabExpression -timeoutMs 5000) | Select-Object -Last 1
		if ((Get-MetricValue $tab "fatal") -eq $true) { return $tab }
		if ((Get-MetricValue $tab "ok") -ne $true) { break }
	}
	return @{ ok = $true; fatal = $false; page_url = $tabHref }
}

function Invoke-CdpSetDownloadBehavior([int]$port, [string]$downloadPath) {
	if ([string]::IsNullOrWhiteSpace($downloadPath)) { return }
	if (-not (Test-Path -LiteralPath $downloadPath)) { New-Item -ItemType Directory -Force -Path $downloadPath | Out-Null }
	$successCount = 0
	$errors = New-Object 'System.Collections.Generic.List[string]'
	try {
		$version = Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/version" -f $port) -TimeoutSec 3
		$browserWsUrl = [string]($version.webSocketDebuggerUrl ?? "")
		if (-not [string]::IsNullOrWhiteSpace($browserWsUrl)) {
			foreach ($behavior in @("allow", "allowAndName")) {
				try {
					Invoke-CdpJsonCommand -wsUrl $browserWsUrl -method "Browser.setDownloadBehavior" -params @{
						behavior = $behavior
						downloadPath = $downloadPath
						eventsEnabled = $true
					} -id 9101 -timeoutMs 5000 | Out-Null
					$successCount += 1
					break
				} catch {
					$errors.Add($_.Exception.Message) | Out-Null
				}
			}
		}
	} catch {
		$errors.Add($_.Exception.Message) | Out-Null
	}
	Get-CdpPage -port $port | Out-Null
	$tabsResponse = Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/list" -f $port) -TimeoutSec 3
	$tabs = @($tabsResponse)
	if ($tabs.Count -eq 1 -and $tabs[0] -is [array]) { $tabs = @($tabs[0]) }
	$pages = @($tabs | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl })
	if ($pages.Count -le 0) { throw "cdp_page_not_found" }
	foreach ($page in $pages) {
		try {
			Invoke-CdpJsonCommand -wsUrl ([string]$page.webSocketDebuggerUrl) -method "Page.setDownloadBehavior" -params @{
				behavior = "allow"
				downloadPath = $downloadPath
			} -id 9102 -timeoutMs 5000 | Out-Null
			$successCount += 1
		} catch {
			$errors.Add($_.Exception.Message) | Out-Null
		}
		try {
			Invoke-CdpJsonCommand -wsUrl ([string]$page.webSocketDebuggerUrl) -method "Runtime.evaluate" -params @{
				expression = "try{ if (navigator.permissions && navigator.permissions.query) { void navigator.permissions.query({name:'automatic-downloads'}).catch(()=>{}); } }catch(e){} true"
				returnByValue = $true
			} -id 9103 -timeoutMs 5000 | Out-Null
		} catch {}
	}
	if ($successCount -le 0) {
		$detail = (($errors | Select-Object -First 5) -join " | ")
		if ([string]::IsNullOrWhiteSpace($detail)) { $detail = "no_successful_cdp_download_behavior_call" }
		throw "cdp_download_behavior_not_applied: $detail"
	}
}

function Invoke-LocalPageMetricsScrape([int]$port, [string]$url) {
	$urlJson = $url | ConvertTo-Json -Compress
	try {
		$page0 = Get-CdpPage -port $port
		$currentUrl = [string]($page0.url ?? "")
		if (-not [string]::IsNullOrWhiteSpace($url) -and $currentUrl -ne $url) {
			Invoke-CdpNavigate -port $port -url $url
			Start-Sleep -Milliseconds 5500
		} else {
			Start-Sleep -Milliseconds 800
		}
	} catch {
		Start-Sleep -Milliseconds 1500
	}
	$expression = @"
(async () => {
  const targetUrl = $urlJson;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  await sleep(1200);
  const readAllText = () => {
    const parts = [document.body ? (document.body.innerText || '') : ''];
    const walk = (root, depth) => {
      if (!root || depth > 4) return;
      for (const el of root.querySelectorAll('*')) {
        if (el.shadowRoot) {
          parts.push(el.shadowRoot.textContent || '');
          walk(el.shadowRoot, depth + 1);
        }
      }
    };
    try { walk(document, 0); } catch (e) {}
    return parts.join('\n');
  };
  const badgeLinePattern = /(재구매|구매|예상\s*판매\s*량|예상\s*매출\s*액)/;
  const badgeLines = new Set();
  let text = '';
  for (let i = 0; i < 30; i++) {
    text = readAllText();
    for (const raw of text.split(/\n+/)) {
      const line = raw.replace(/\s+/g, ' ').trim();
      if (line && line.length <= 80 && /[0-9]/.test(line) && badgeLinePattern.test(line)) badgeLines.add(line);
    }
    const joined = Array.from(badgeLines).join(' / ');
    if (/최근\s*[0-9]+\s*(일|주|개월)/.test(joined) && /예상\s*판매\s*량/.test(joined)) break;
    await sleep(200);
  }
  const recentBadgeTexts = Array.from(badgeLines).slice(0, 20);
  const pageUrl = location.href || '';
  const meta = (name) => document.querySelector('meta[property="' + name + '"],meta[name="' + name + '"]')?.content || null;
  const num = (v) => {
    const s = String(v || '').replace(/[^0-9]/g, '');
    return s ? Number(s) : null;
  };
  const findNum = (patterns) => {
    for (const p of patterns) {
      const m = text.match(p);
      if (m && m[1]) return num(m[1]);
    }
    return null;
  };
  const title = meta('og:title') || document.title || null;
  const price = num(meta('product:price:amount')) || findNum([/([0-9,]+)\s*원/]);
  const review_count = findNum([/리뷰\s*([0-9,]+)/, /상품리뷰\s*([0-9,]+)/, /방문자리뷰\s*([0-9,]+)/]);
  const ratingMatch = text.match(/(?:평점|별점)\s*([0-9]+(?:\.[0-9]+)?)/);
  const rating = ratingMatch ? Number(ratingMatch[1]) : null;
  const wishFromButtons = () => {
    for (const el of document.querySelectorAll('button, a, [role="button"]')) {
      const label = ((el.getAttribute('aria-label') || '') + ' ' + (el.innerText || '')).replace(/\s+/g, ' ').trim();
      if (!/찜/.test(label) || label.length > 40) continue;
      const m = label.match(/찜(?:하기)?\s*([0-9][0-9,]*)/) || label.match(/([0-9][0-9,]*)\s*찜/);
      if (m && m[1]) return num(m[1]);
    }
    return null;
  };
  const bodyText = document.body ? (document.body.innerText || '') : '';
  const bodyWish = (bodyText.match(/찜(?:하기)?\s*([0-9][0-9,]*)/) || bodyText.match(/관심상품\s*([0-9][0-9,]*)/) || [])[1];
  const wish_count = wishFromButtons() ?? (bodyWish ? num(bodyWish) : null);
  const humanActionPatterns = [
    ['login_required', /로그인|sign\s*in|login/i],
    ['security_check', /보안\s*확인|자동입력|captcha|캡차|로봇이 아닙니다/i],
    ['blocked', /서비스\s*접속이\s*불가능|접속이\s*불가능|비정상적인\s*접근/i]
  ];
  let human_action_reason = null;
  for (const [reason, pattern] of humanActionPatterns) {
    const bodyMatch = reason !== 'login_required' && pattern.test(text);
    if (bodyMatch || pattern.test(String(title || '')) || pattern.test(pageUrl)) {
      human_action_reason = reason;
      break;
    }
  }
  return {
    title,
    page_url: pageUrl,
    price,
    review_count,
    rating,
    delivery: null,
    buy_count: null,
    wish_count,
    registered_date: null,
    recent_purchase_count: null,
    recent_purchase_window: null,
    recent_purchase_status: 'not_visible',
    recent_purchase_7d_count: null,
    recent_repurchase_count: null,
    recent_repurchase_window: null,
    recent_repurchase_3m_count: null,
    recent_badge_text: recentBadgeTexts.length ? recentBadgeTexts.join(' / ').slice(0, 500) : null,
    recent_badge_texts: recentBadgeTexts,
    http_status: 200,
    human_action_required: human_action_reason !== null,
    human_action_reason,
    body_sample: text.slice(0, 500),
    error: human_action_reason === null ? null : human_action_reason,
    via: 'local_collector_cdp_dom'
  };
})()
"@
	$lastError = $null
	for ($i = 1; $i -le 5; $i++) {
		try {
			$evaluated = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 45000) | Select-Object -Last 1
			Write-Output -NoEnumerate $evaluated
			return
		} catch {
			$lastError = $_.Exception.Message
			if ($lastError -notmatch "Inspected target navigated or closed|-32000|cdp_eval_missing_result|cdp_websocket_not_found|cdp_eval_no_response") {
				throw
			}
			Write-Info ("page_metrics_cdp_retry: attempt={0}, error={1}" -f $i, $lastError)
			try {
				if (-not [string]::IsNullOrWhiteSpace($url)) { Invoke-CdpNavigate -port $port -url $url }
			} catch {}
			Start-Sleep -Milliseconds (1500 + ($i * 1000))
		}
	}
	throw $lastError
}

function New-CollectorApiHeaders([string]$BearerToken, [string]$ContentType = "") {
	$headers = @{}
	if (-not [string]::IsNullOrWhiteSpace($BearerToken)) { $headers["Authorization"] = "Bearer $BearerToken" }
	if (-not [string]::IsNullOrWhiteSpace($script:CollectorWorkerToken)) { $headers["X-Analytics-Collector-Token"] = $script:CollectorWorkerToken }
	# Release identity for server-side job capability matching only; it is self-reported and is not authentication.
	$headers["X-Analytics-Agent-Version"] = $AgentVersion
	$headers["X-Analytics-Agent-Manage-No"] = $AgentManageNo
	if (-not [string]::IsNullOrWhiteSpace($ContentType)) { $headers["Content-Type"] = $ContentType }
	return $headers
}

function Submit-CollectorResult([string]$ApiBaseUrl, [string]$JobId, [string]$BearerToken, [string]$Url, $Metrics) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($JobId)) { return $false }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$body = @{
		results = @(
			@{
				url = $Url
				ok = $true
				metrics = $Metrics
			}
		)
	} | ConvertTo-Json -Depth 20 -Compress
	Invoke-RestMethod -Method Post -Uri ($ApiBaseUrl.TrimEnd("/") + "/search-rank/page-metrics/local-collector/jobs/$JobId/results") -ContentType "application/json" -Headers $headers -Body $body -TimeoutSec 30 | Out-Null
	return $true
}

function Submit-CollectorResults([string]$ApiBaseUrl, [string]$JobId, [string]$BearerToken, [array]$Results) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($JobId)) { return $false }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$body = @{ results = @($Results) } | ConvertTo-Json -Depth 30 -Compress
	Invoke-RestMethod -Method Post -Uri ($ApiBaseUrl.TrimEnd("/") + "/search-rank/page-metrics/local-collector/jobs/$JobId/results") -ContentType "application/json" -Headers $headers -Body $body -TimeoutSec 180 | Out-Null
	return $true
}

function Invoke-ReviewReplyDailyAutoPost([string]$ApiBaseUrl, [string]$BearerToken, [string]$DeviceId, [int]$CdpPort, [array]$DraftIds = @(), [string]$ScopeToken = "") {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl)) { throw "apiBaseUrl_required" }
	$clientIp = Get-PrimaryLocalIpv4
	if ([string]::IsNullOrWhiteSpace($clientIp)) { throw "client_ip_unavailable" }
	$startUrl = "https://sell.smartstore.naver.com/#/review/search"
	$chromeAction = Start-HostChrome -port $CdpPort -startUrl $startUrl -profileDir "Default"
	$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
	if (-not $ready) { throw "cdp_port_not_open" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken -ContentType "application/json"
	$headers["x-erp2-client-ip"] = $clientIp
	$body = @{
		device_id = $DeviceId
		client_ip = $clientIp
		cdp_port = $CdpPort
		draft_ids = @($DraftIds)
		scope_token = $ScopeToken
		source = "host_agent_review_reply_daily_auto_post"
	} | ConvertTo-Json -Depth 12 -Compress
	$response = Invoke-RestMethod -Method Post -Uri ($ApiBaseUrl.TrimEnd("/") + "/reviews/reply-drafts/daily-auto-post/run") -Headers $headers -Body $body -TimeoutSec 900
	return @{
		ok = $true
		chromeAction = $chromeAction
		clientIp = $clientIp
		response = $response
		candidates = [int]($response.candidates ?? 0)
		posted = [int]($response.posted ?? 0)
		existing_reply_synced = [int]($response.existing_reply_synced ?? 0)
		blocked = [int]($response.blocked ?? 0)
		failed = [int]($response.failed ?? 0)
		via = "review_reply_daily_auto_post_cdp"
	}
}

function Submit-CollectorPartialResults([string]$ApiBaseUrl, [string]$JobId, [string]$BearerToken, [array]$Results) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($JobId)) { return $false }
	if ($null -eq $Results -or @($Results).Count -le 0) { return $true }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$body = @{ results = @($Results) } | ConvertTo-Json -Depth 30 -Compress
	return Invoke-RestMethod -Method Post -Uri ($ApiBaseUrl.TrimEnd("/") + "/search-rank/page-metrics/local-collector/jobs/$JobId/partial-results") -ContentType "application/json" -Headers $headers -Body $body -TimeoutSec 120
}

function Submit-AdRankDiagnosisPartialResults([string]$ApiBaseUrl, [string]$JobId, [string]$BearerToken, [string]$Url, [hashtable]$Metrics, [bool]$Ok, [string]$ErrorMessage = "") {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($JobId)) { return $null }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$item = @{
		url = $Url
		ok = $Ok
		metrics = $Metrics
	}
	if (-not [string]::IsNullOrWhiteSpace($ErrorMessage)) { $item["error"] = $ErrorMessage }
	$body = @{ results = @($item) } | ConvertTo-Json -Depth 30 -Compress
	return Invoke-RestMethod -Method Post -Uri ($ApiBaseUrl.TrimEnd("/") + "/search-rank/page-metrics/local-collector/jobs/$JobId/partial-results") -ContentType "application/json" -Headers $headers -Body $body -TimeoutSec 60
}

function Submit-GfaCampaignInventorySnapshot([string]$ApiBaseUrl, [string]$BearerToken, [string]$AdAccountNo, [string]$CampaignType, [string]$MenuLabel, [array]$Items) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl)) { throw "api_base_url_required" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$cleanItems = @(
		foreach ($item in @($Items)) {
			@{
				campaign_id = Get-MetricString $item "campaign_id"
				campaign_name = Get-MetricString $item "campaign_name"
				campaign_type = [string]$CampaignType
				menu_label = [string]$MenuLabel
				status = Get-MetricString $item "status"
				onoff = Get-MetricString $item "onoff"
				daily_budget = Get-MetricString $item "daily_budget"
			}
		}
	)
	$body = @{
		ad_account_no = $AdAccountNo
		campaign_type = $CampaignType
		menu_label = $MenuLabel
		items = @($cleanItems)
	} | ConvertTo-Json -Depth 30 -Compress
	return Invoke-RestMethod -Method Post -Uri ($ApiBaseUrl.TrimEnd("/") + "/gfa/campaigns/inventory/snapshot") -ContentType "application/json" -Headers $headers -Body $body -TimeoutSec 90
}

function Submit-GfaAdgroupInventorySnapshot([string]$ApiBaseUrl, [string]$BearerToken, [string]$AdAccountNo, [string]$CampaignType, [string]$MenuLabel, [array]$Items) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl)) { throw "api_base_url_required" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$cleanItems = @(
		foreach ($item in @($Items)) {
			@{
				campaign_id = Get-MetricString $item "campaign_id"
				campaign_name = Get-MetricString $item "campaign_name"
				adgroup_id = Get-MetricString $item "adgroup_id"
				adgroup_name = Get-MetricString $item "adgroup_name"
				campaign_type = [string]$CampaignType
				menu_label = [string]$MenuLabel
				status = Get-MetricString $item "status"
				onoff = Get-MetricString $item "onoff"
				daily_budget = Get-MetricString $item "daily_budget"
			}
		}
	)
	$body = @{
		ad_account_no = $AdAccountNo
		campaign_type = $CampaignType
		menu_label = $MenuLabel
		items = @($cleanItems)
	} | ConvertTo-Json -Depth 30 -Compress
	return Invoke-RestMethod -Method Post -Uri ($ApiBaseUrl.TrimEnd("/") + "/gfa/adgroups/inventory/snapshot") -ContentType "application/json" -Headers $headers -Body $body -TimeoutSec 90
}

function Test-CollectorJobCancelled([string]$ApiBaseUrl, [string]$JobId, [string]$BearerToken) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($JobId)) { return $false }
	try {
		$headers = New-CollectorApiHeaders -BearerToken $BearerToken
		$job = Invoke-RestMethod -Method Get -Uri ($ApiBaseUrl.TrimEnd("/") + "/search-rank/page-metrics/local-collector/jobs/$JobId") -Headers $headers -TimeoutSec 10
		return ([string]($job.status) -eq "CANCELLED")
	} catch {
		return $false
	}
}

function Get-PurchaseKeywordTargetDate([string]$Url) {
	try {
		if ($Url -match "analyticsCollectDate=([0-9]{4}-[0-9]{2}-[0-9]{2})") { return $Matches[1] }
		if ($Url -match "date=([0-9]{4}-[0-9]{2}-[0-9]{2})") { return $Matches[1] }
	} catch {}
	return (Get-Date).AddDays(-1).ToString("yyyy-MM-dd")
}

function Get-PurchaseSearchQueryRangeFromUrl([string]$Url) {
	$out = @{ dateFrom = ""; dateTo = "" }
	try {
		if ($Url -match "analyticsQueryDateFrom=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateFrom = $Matches[1] }
		if ($Url -match "analyticsQueryDateTo=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateTo = $Matches[1] }
		if ([string]::IsNullOrWhiteSpace([string]$out.dateFrom) -and $Url -match "analyticsCollectDate=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateFrom = $Matches[1] }
		if ([string]::IsNullOrWhiteSpace([string]$out.dateTo) -and $Url -match "date=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateTo = $Matches[1] }
	} catch {}
	if ([string]::IsNullOrWhiteSpace([string]$out.dateFrom)) { $out.dateFrom = (Get-Date).AddDays(-1).ToString("yyyy-MM-dd") }
	if ([string]::IsNullOrWhiteSpace([string]$out.dateTo)) { $out.dateTo = [string]$out.dateFrom }
	return $out
}

# Returns the bases the server asked for, in fixed order (path, product), or $null when the URL carries no list (older server: collect both).
function Get-PurchaseSearchQueryBasesFromUrl([string]$Url) {
	if ([string]$Url -notmatch "analyticsQueryBases=([a-z,]+)") { return $null }
	$wanted = @($Matches[1].Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ })
	$ordered = @(@("path", "product") | Where-Object { $wanted -contains $_ })
	if ($ordered.Count -eq 0) { return $null }
	return ,$ordered
}

# Failures that hit every basis on the same page (login, security check, browser/CDP loss). The next basis must not be tried after these.
function Test-PurchaseSearchQueryCommonFailure([string]$Message) {
	return ([string]$Message -match "login|captcha|security|human_action|cdp_port_not_open|cdp_websocket_not_found|cdp_page_not_found|user_cancelled")
}

function Get-OnlineSalesRangeFromUrl([string]$Url, [string]$Prefix) {
	$out = @{ dateFrom = ""; dateTo = "" }
	try {
		$fromKey = [regex]::Escape($Prefix + "DateFrom")
		$toKey = [regex]::Escape($Prefix + "DateTo")
		if ($Url -match ($fromKey + "=([0-9]{4}-[0-9]{2}-[0-9]{2})")) { $out.dateFrom = $Matches[1] }
		if ($Url -match ($toKey + "=([0-9]{4}-[0-9]{2}-[0-9]{2})")) { $out.dateTo = $Matches[1] }
		if ([string]::IsNullOrWhiteSpace([string]$out.dateFrom) -and $Url -match "start_date=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateFrom = $Matches[1] }
		if ([string]::IsNullOrWhiteSpace([string]$out.dateTo) -and $Url -match "end_date=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateTo = $Matches[1] }
	} catch {}
	if ([string]::IsNullOrWhiteSpace([string]$out.dateFrom)) { $out.dateFrom = (Get-Date).AddDays(-1).ToString("yyyy-MM-dd") }
	if ([string]::IsNullOrWhiteSpace([string]$out.dateTo)) { $out.dateTo = [string]$out.dateFrom }
	return $out
}

function Get-AdsSearchwordReportRange([string]$Url) {
	$out = @{ dateFrom = ""; dateTo = "" }
	try {
		if ($Url -match "analyticsSearchwordDateFrom=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateFrom = $Matches[1] }
		if ($Url -match "analyticsSearchwordDateTo=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateTo = $Matches[1] }
	} catch {}
	if ([string]::IsNullOrWhiteSpace([string]$out.dateFrom)) { $out.dateFrom = (Get-Date).AddDays(-1).ToString("yyyy-MM-dd") }
	if ([string]::IsNullOrWhiteSpace([string]$out.dateTo)) { $out.dateTo = [string]$out.dateFrom }
	return $out
}

function Remove-AdsSearchwordReportRangeParams([string]$Url) {
	try {
		if ([string]::IsNullOrWhiteSpace($Url)) { return $Url }
		$uri = [Uri]$Url
		$pairs = @()
		foreach ($part in ([string]$uri.Query).TrimStart("?").Split("&", [System.StringSplitOptions]::RemoveEmptyEntries)) {
			if ($part -notmatch "^analyticsSearchwordDate(From|To)=") { $pairs += $part }
		}
		$query = if ($pairs.Count -gt 0) { "?" + ($pairs -join "&") } else { "" }
		return $uri.GetLeftPart([System.UriPartial]::Path) + $query + $uri.Fragment
	} catch {
		return ([string]$Url -replace "([?&])analyticsSearchwordDate(From|To)=[0-9]{4}-[0-9]{2}-[0-9]{2}", '$1').TrimEnd("?","&")
	}
}

function Get-AdsCreativeReportRange([string]$Url) {
	$out = @{ dateFrom = ""; dateTo = "" }
	try {
		if ($Url -match "analyticsCreativeDateFrom=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateFrom = $Matches[1] }
		if ($Url -match "analyticsCreativeDateTo=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateTo = $Matches[1] }
	} catch {}
	if ([string]::IsNullOrWhiteSpace([string]$out.dateFrom)) { $out.dateFrom = (Get-Date).AddDays(-1).ToString("yyyy-MM-dd") }
	if ([string]::IsNullOrWhiteSpace([string]$out.dateTo)) { $out.dateTo = [string]$out.dateFrom }
	return $out
}

function Remove-AdsCreativeReportRangeParams([string]$Url) {
	try {
		if ([string]::IsNullOrWhiteSpace($Url)) { return $Url }
		$uri = [Uri]$Url
		$pairs = @()
		foreach ($part in ([string]$uri.Query).TrimStart("?").Split("&", [System.StringSplitOptions]::RemoveEmptyEntries)) {
			if ($part -notmatch "^analyticsCreativeDate(From|To)=") { $pairs += $part }
		}
		$query = if ($pairs.Count -gt 0) { "?" + ($pairs -join "&") } else { "" }
		return $uri.GetLeftPart([System.UriPartial]::Path) + $query + $uri.Fragment
	} catch {
		return ([string]$Url -replace "([?&])analyticsCreativeDate(From|To)=[0-9]{4}-[0-9]{2}-[0-9]{2}", '$1').TrimEnd("?","&")
	}
}

function Get-GfaCampaignInventoryUrlMeta([string]$Url) {
	$out = @{ adAccountNo = ""; campaignType = "website_conversion"; menuLabel = "웹사이트 전환" }
	try {
		if ($Url -match "/ad-accounts/([0-9]+)") { $out.adAccountNo = $Matches[1] }
		if ($Url -match "(?:[?&])analyticsGfaAdAccountNo=([^&]+)") { $out.adAccountNo = [System.Uri]::UnescapeDataString($Matches[1]) }
		if ($Url -match "(?:[?&])analyticsGfaInventoryType=([^&]+)") { $out.campaignType = [System.Uri]::UnescapeDataString($Matches[1]) }
		if ($Url -match "(?:[?&])analyticsGfaInventoryMenuLabel=([^&]+)") { $out.menuLabel = [System.Uri]::UnescapeDataString($Matches[1]) }
	} catch {}
	return $out
}

function Get-GfaAdgroupInventoryUrlMeta([string]$Url) {
	$out = @{ adAccountNo = ""; campaignType = "website_conversion"; menuLabel = "웹사이트 전환" }
	try {
		if ($Url -match "/ad-accounts/([0-9]+)") { $out.adAccountNo = $Matches[1] }
		if ($Url -match "(?:[?&])analyticsGfaAdAccountNo=([^&]+)") { $out.adAccountNo = [System.Uri]::UnescapeDataString($Matches[1]) }
		if ($Url -match "(?:[?&])analyticsGfaInventoryType=([^&]+)") { $out.campaignType = [System.Uri]::UnescapeDataString($Matches[1]) }
		if ($Url -match "(?:[?&])analyticsGfaInventoryMenuLabel=([^&]+)") { $out.menuLabel = [System.Uri]::UnescapeDataString($Matches[1]) }
	} catch {}
	return $out
}

function Invoke-GfaCampaignInventoryCollect([int]$port, [string]$url, [string]$CampaignType, [string]$MenuLabel) {
	$campaignTypeJson = ($CampaignType | ConvertTo-Json -Compress)
	$menuLabelJson = ($MenuLabel | ConvertTo-Json -Compress)
	$expression = @"
(async () => {
  const campaignType = $campaignTypeJson || 'website_conversion';
  const menuLabel = $menuLabelJson || '웹사이트 전환';
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const txt = (el) => (el && (el.innerText || el.textContent) || '').replace(/\s+/g, ' ').trim();
  const compact = (value) => String(value || '').replace(/\s+/g, '').trim();
  const visible = (el) => !!el && !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const bodyText = () => txt(document.body || document.documentElement);
  const stageLog = [];
  const loginMarkers = ['로그인', 'Login', 'NAVER 로그인', '아이디', '비밀번호'];

  if (loginMarkers.some((marker) => bodyText().includes(marker)) && !location.href.includes('/campaigns-by/')) {
    return { ok: false, human_action_required: true, human_action_reason: 'login_required', items: [], stage_log: ['login_required'], page_url: location.href, title: document.title, body_sample: bodyText().slice(0, 900), error: 'login_required', via: 'naver_gfa_campaign_inventory_cdp' };
  }

  const extractId = (href, rowText) => {
    const source = String(href || '') + ' ' + String(rowText || '');
    const patterns = [/campaign(?:Id|No)?[=/:-]([0-9]+)/i, /campaigns\/([0-9]+)/i, /\/campaign\/([0-9]+)/i, /[?&]id=([0-9]+)/i];
    for (const pattern of patterns) {
      const match = source.match(pattern);
      if (match && match[1]) return match[1];
    }
    return '';
  };
  const normalizeName = (value) => (value || '').replace(/\s+/g, ' ').trim();
  const clickElement = async (el) => {
    if (!el) return false;
    let target = el;
    for (let i = 0; i < 6 && target; i += 1) {
      const tag = String(target.tagName || '').toLowerCase();
      const role = String(target.getAttribute?.('role') || '').toLowerCase();
      const cls = String(target.className || '');
      if (tag === 'button' || tag === 'a' || role === 'button' || /btn|button|select|dropdown/i.test(cls)) break;
      if (!target.parentElement) break;
      target = target.parentElement;
    }
    try { target.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
    try { target.focus?.(); } catch (e) {}
    try {
      const rect = target.getBoundingClientRect();
      const x = Math.max(1, Math.min(window.innerWidth - 1, rect.left + rect.width / 2));
      const y = Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height / 2));
      const pointTarget = document.elementFromPoint(x, y) || target;
      for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
        try {
          const evt = type.startsWith('pointer') && typeof PointerEvent !== 'undefined'
            ? new PointerEvent(type, { bubbles: true, cancelable: true, composed: true, view: window, clientX: x, clientY: y, button: 0, buttons: 1, pointerId: 1, pointerType: 'mouse', isPrimary: true })
            : new MouseEvent(type, { bubbles: true, cancelable: true, composed: true, view: window, clientX: x, clientY: y, button: 0, buttons: 1 });
          pointTarget.dispatchEvent(evt);
        } catch (e) {}
      }
      try { pointTarget.click?.(); } catch (e) {}
      if (pointTarget !== target) {
        try { target.click?.(); } catch (e) {}
      }
    } catch (e) {
      try { target.click?.(); } catch (e2) {}
    }
    await sleep(900);
    return true;
  };
  const filterTriggerCandidates = () => Array.from(document.querySelectorAll('button,a,[role="button"],input,div,span,label'))
    .filter(visible)
    .map((el) => {
      const rect = el.getBoundingClientRect();
      const rawText = txt(el);
      const rawCompact = compact(rawText);
      const hay = rawCompact + ' ' + compact(String(el.className || '')) + ' ' + compact(String(el.getAttribute?.('aria-label') || '')) + ' ' + compact(String(el.getAttribute?.('title') || ''));
      const tag = String(el.tagName || '').toLowerCase();
      const role = String(el.getAttribute?.('role') || '').toLowerCase();
      let score = 0;
      if (rawCompact.replace(/\//g, '') === 'ONOFF') score += 1200;
      else if (/ON\/?OFF/i.test(rawText)) score += 700;
      if (/ONOFF/.test(hay.replace(/\//g, ''))) score += 200;
      if (tag === 'button' || tag === 'a' || role === 'button') score += 220;
      if (/select|dropdown|filter|btn|button/i.test(String(el.className || ''))) score += 120;
      if (rect.top <= Math.max(220, window.innerHeight * 0.4)) score += 180;
      if (rect.width >= 40 && rect.width <= 240 && rect.height >= 18 && rect.height <= 60) score += 100;
      return { el, rect, rawText, score };
    })
    .filter((x) => x.score > 0)
    .sort((a, b) => b.score - a.score || a.rect.top - b.rect.top || a.rect.left - b.rect.left);
  const filterPopupRoots = () => Array.from(document.querySelectorAll('[role="dialog"],[role="listbox"],[role="menu"],[aria-modal="true"],body > div,body > section,body > aside'))
    .filter(visible)
    .map((el) => {
      const rect = el.getBoundingClientRect();
      const text = compact(txt(el));
      return { el, rect, text };
    })
    .filter((x) => x.rect.width >= 120 && x.rect.height >= 120)
    .filter((x) => /ON/.test(x.text) && /OFF/.test(x.text))
    .filter((x) => /확인|취소/.test(x.text))
    .sort((a, b) => (a.rect.width * a.rect.height) - (b.rect.width * b.rect.height));
  const readSelectionState = (el) => {
    const queue = [el];
    if (el?.parentElement) queue.push(el.parentElement);
    if (el?.closest) {
      const closest = el.closest('label,li,button,a,[role="option"],[role="menuitemcheckbox"],[role="checkbox"],div');
      if (closest && !queue.includes(closest)) queue.push(closest);
    }
    for (const node of queue) {
      if (!node) continue;
      const ariaChecked = node.getAttribute?.('aria-checked');
      if (ariaChecked === 'true') return true;
      if (ariaChecked === 'false') return false;
      const ariaSelected = node.getAttribute?.('aria-selected');
      if (ariaSelected === 'true') return true;
      if (ariaSelected === 'false') return false;
      if (node.tagName === 'INPUT' && String(node.type || '').toLowerCase() === 'checkbox') return !!node.checked;
      const cb = node.querySelector?.('input[type="checkbox"],[role="checkbox"]');
      if (cb) {
        const cbChecked = cb.getAttribute?.('aria-checked');
        if (cbChecked === 'true') return true;
        if (cbChecked === 'false') return false;
        if (cb.tagName === 'INPUT') return !!cb.checked;
      }
      const cls = String(node.className || '');
      if (/selected|checked|active/.test(cls)) return true;
    }
    return null;
  };
  const ensureCampaignOnOffFilter = async () => {
    const rows = [...document.querySelectorAll('table tbody tr, [role="row"]')].filter(visible);
    let onCount = 0;
    let offCount = 0;
    for (const row of rows) {
      const cells = [...row.querySelectorAll('td, [role="cell"], [role="gridcell"]')].filter(visible);
      const onoff = onoffFromRow(row, cells);
      if (onoff === 'ON') onCount += 1;
      if (onoff === 'OFF') offCount += 1;
    }
    stageLog.push('campaign_default_list_onoff_detected:ON=' + onCount + ',OFF=' + offCount);
    if (onCount <= 0 && offCount <= 0) {
      stageLog.push('campaign_default_list_onoff_not_detected');
      return { ok: true, warning: 'gfa_campaign_default_onoff_not_detected', on_count: 0, off_count: 0 };
    }
    if (onCount <= 0 || offCount <= 0) {
      stageLog.push('campaign_default_list_not_mixed_onoff_warning');
    }
    return { ok: true, on_count: onCount, off_count: offCount, default_all_campaigns_assumed: true };
  };
  const looksLikeCampaignName = (value) => {
    const v = normalizeName(value);
    if (!v || v.length < 2) return false;
    if (/^(ON|OFF|켜짐|꺼짐|운영중|운영가능|운영불가|운영 불가|중지|종료|삭제)$/i.test(v)) return false;
    if (/^(캠페인 이름|상태|결과|총비용|노출수|클릭수|예산)$/.test(v)) return false;
    return true;
  };
  const statusFromCells = (cells) => {
    for (const cell of cells) {
      const v = txt(cell);
      const match = v.match(/(운영\s*가능|운영\s*중|운영\s*불가|중지|종료|삭제|비운영)/);
      if (match) return match[1].replace(/\s+/g, '');
    }
    return '';
  };
  const onoffFromRow = (row, cells) => {
    const toggle = row.querySelector('[role="switch"], input[type="checkbox"], button[aria-checked], [aria-pressed]');
    if (toggle) {
      const checked = toggle.getAttribute('aria-checked') || toggle.getAttribute('aria-pressed') || toggle.checked;
      if (String(checked).toLowerCase() === 'true') return 'ON';
      if (String(checked).toLowerCase() === 'false') return 'OFF';
    }
    for (const cell of cells.slice(0, 2)) {
      const v = txt(cell);
      if (/\bON\b|켜짐/i.test(v)) return 'ON';
      if (/\bOFF\b|꺼짐/i.test(v)) return 'OFF';
    }
    return '';
  };
  const budgetFromCells = (cells) => {
    for (const cell of cells) {
      const v = txt(cell);
      if (/예산|일예산|₩|원/.test(v) && /[0-9]/.test(v)) return v;
    }
    return '';
  };
  const collectVisibleRows = () => {
    const rows = [...document.querySelectorAll('table tbody tr, [role="row"]')].filter(visible);
    const items = [];
    const seen = new Set();
    for (const row of rows) {
      const rowText = txt(row);
      if (!rowText || /캠페인 이름.*상태/.test(rowText)) continue;
      const cells = [...row.querySelectorAll('td, [role="cell"], [role="gridcell"]')].filter(visible);
      const linkCandidates = [...row.querySelectorAll('a[href]')].filter(visible);
      let nameLink = linkCandidates.find((a) => /campaign/i.test(a.href || '') && looksLikeCampaignName(txt(a))) || linkCandidates.find((a) => looksLikeCampaignName(txt(a)));
      let campaignName = nameLink ? normalizeName(txt(nameLink)) : '';
      if (!campaignName) {
        const cellNames = cells.map((cell) => txt(cell)).filter(looksLikeCampaignName);
        campaignName = normalizeName(cellNames[0] || '');
      }
      if (!campaignName) continue;
      const href = nameLink ? nameLink.href : '';
      const campaignId = extractId(href, rowText);
      const key = String(campaignId || '') + ':' + campaignName;
      if (seen.has(key)) continue;
      seen.add(key);
      items.push({
        campaign_id: campaignId || null,
        campaign_name: campaignName,
        campaign_type: campaignType,
        menu_label: menuLabel,
        status: statusFromCells(cells) || null,
        onoff: onoffFromRow(row, cells) || null,
        daily_budget: budgetFromCells(cells) || null
      });
    }
    return items;
  };
  const findNextButton = () => {
    const candidates = [...document.querySelectorAll('button, a, [role="button"]')].filter(visible);
    return candidates.find((el) => {
      const label = (txt(el) + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('title') || '')).trim();
      if (!/(다음|Next|›|>)/i.test(label)) return false;
      if (el.disabled || el.getAttribute('aria-disabled') === 'true') return false;
      if (/disabled/i.test(String(el.className || ''))) return false;
      return true;
    }) || null;
  };

  await sleep(1200);
  const onoffFilter = await ensureCampaignOnOffFilter();
  if (onoffFilter.warning) stageLog.push(String(onoffFilter.warning));
  const all = [];
  const seen = new Set();
  for (let page = 1; page <= 20; page += 1) {
    const rows = collectVisibleRows();
    for (const item of rows) {
      const key = String(item.campaign_id || '') + ':' + item.campaign_name;
      if (!seen.has(key)) {
        seen.add(key);
        all.push(item);
      }
    }
    stageLog.push('page_' + page + ':rows=' + rows.length + ',total=' + all.length);
    const next = findNextButton();
    if (!next) break;
    const before = bodyText().slice(0, 3000);
    try {
      await clickElement(next);
    } catch (e) {
      stageLog.push('next_click_failed:' + String(e && e.message || e).slice(0, 120));
      break;
    }
    await sleep(1800);
    if (bodyText().slice(0, 3000) === before) break;
  }

  if (all.length <= 0) {
    const sample = bodyText();
    const loginRequired = loginMarkers.some((marker) => sample.includes(marker));
    return { ok: false, human_action_required: loginRequired, human_action_reason: loginRequired ? 'login_required' : null, items: [], campaign_type: campaignType, menu_label: menuLabel, stage_log: stageLog, page_url: location.href, title: document.title, body_sample: sample.slice(0, 900), error: loginRequired ? 'login_required' : 'gfa_campaign_inventory_rows_not_found', via: 'naver_gfa_campaign_inventory_cdp' };
  }
  const visibilitySummary = {
    on_count: all.filter((item) => String(item.onoff || '').toUpperCase() === 'ON').length,
    off_count: all.filter((item) => String(item.onoff || '').toUpperCase() === 'OFF').length,
    active_status_count: all.filter((item) => /운영가능|운영중/.test(String(item.status || ''))).length,
    inactive_status_count: all.filter((item) => /운영불가|중지|종료|삭제|비운영/.test(String(item.status || ''))).length,
  };
  stageLog.push('campaign_inventory_visibility_summary:' + JSON.stringify(visibilitySummary));
  if (visibilitySummary.on_count <= 0 || visibilitySummary.off_count <= 0) {
    stageLog.push('campaign_inventory_visibility_summary_warning');
  }
  return { ok: true, items: all, campaign_type: campaignType, menu_label: menuLabel, count: all.length, visibility_summary: visibilitySummary, stage_log: stageLog, page_url: location.href, title: document.title, body_sample: bodyText().slice(0, 900), error: null, via: 'naver_gfa_campaign_inventory_cdp' };
})()
"@
	$jsonExpression = "(async () => JSON.stringify(await (" + $expression + ")))()"
	$lastError = $null
	for ($i = 1; $i -le 4; $i++) {
		try {
			$evaluatedJson = [string](@(Invoke-CdpEvaluate -port $port -expression $jsonExpression -timeoutMs 90000) | Select-Object -Last 1)
			$evaluated = $evaluatedJson | ConvertFrom-Json
			Write-Output -NoEnumerate $evaluated
			return
		} catch {
			$lastError = $_.Exception.Message
			if ($lastError -notmatch "Inspected target navigated or closed|-32000|cdp_eval_missing_result|cdp_websocket_not_found|cdp_eval_no_response|cdp_eval_timeout") { throw }
			Write-Info ("gfa_campaign_inventory_cdp_retry: attempt={0}, error={1}" -f $i, $lastError)
			try { if (-not [string]::IsNullOrWhiteSpace($url)) { Invoke-CdpNavigate -port $port -url $url } } catch {}
			Start-Sleep -Milliseconds (1500 + ($i * 1000))
		}
	}
	throw $lastError
}

function Invoke-GfaAdgroupInventoryCollect([int]$port, [string]$url, [string]$CampaignType, [string]$MenuLabel) {
	$campaignTypeJson = ($CampaignType | ConvertTo-Json -Compress)
	$menuLabelJson = ($MenuLabel | ConvertTo-Json -Compress)
	$expression = @"
(async () => {
  const campaignType = $campaignTypeJson || 'website_conversion';
  const menuLabel = $menuLabelJson || '웹사이트 전환';
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const txt = (el) => (el && (el.innerText || el.textContent) || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => !!el && !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const bodyText = () => txt(document.body || document.documentElement);
  const stageLog = [];
  const loginMarkers = ['로그인', 'Login', 'NAVER 로그인', '아이디', '비밀번호'];

  if (loginMarkers.some((marker) => bodyText().includes(marker)) && !location.href.includes('/adgroups-by/')) {
    return { ok: false, human_action_required: true, human_action_reason: 'login_required', items: [], stage_log: ['login_required'], page_url: location.href, title: document.title, body_sample: bodyText().slice(0, 900), error: 'login_required', via: 'naver_gfa_adgroup_inventory_cdp' };
  }

  const normalizeName = (value) => (value || '').replace(/\s+/g, ' ').trim();
  const extractId = (href, rowText, kind) => {
    const source = String(href || '') + ' ' + String(rowText || '');
    const patterns = kind === 'campaign'
      ? [/campaign(?:Id|No)?[=/:-]([0-9]+)/i, /campaigns\/([0-9]+)/i, /\/campaign\/([0-9]+)/i]
      : [/adgroup(?:Id|No)?[=/:-]([0-9]+)/i, /adgroups\/([0-9]+)/i, /\/adgroup\/([0-9]+)/i, /[?&]adGroupId=([0-9]+)/i];
    for (const pattern of patterns) {
      const match = source.match(pattern);
      if (match && match[1]) return match[1];
    }
    return '';
  };
  const looksLikeEntityName = (value) => {
    const v = normalizeName(value);
    if (!v || v.length < 2) return false;
    if (/^(ON|OFF|켜짐|꺼짐|운영중|운영가능|운영불가|운영 불가|중지|종료|삭제)$/i.test(v)) return false;
    if (/^(캠페인 이름|광고그룹 이름|광고 그룹 이름|상태|결과|총비용|노출수|클릭수|예산)$/.test(v)) return false;
    return true;
  };
  const statusFromCells = (cells) => {
    for (const cell of cells) {
      const v = txt(cell);
      const match = v.match(/(운영\s*가능|운영\s*중|운영\s*불가|중지|종료|삭제|비운영)/);
      if (match) return match[1].replace(/\s+/g, '');
    }
    return '';
  };
  const onoffFromRow = (row, cells) => {
    const toggle = row.querySelector('[role="switch"], input[type="checkbox"], button[aria-checked], [aria-pressed]');
    if (toggle) {
      const checked = toggle.getAttribute('aria-checked') || toggle.getAttribute('aria-pressed') || toggle.checked;
      if (String(checked).toLowerCase() === 'true') return 'ON';
      if (String(checked).toLowerCase() === 'false') return 'OFF';
    }
    for (const cell of cells.slice(0, 2)) {
      const v = txt(cell);
      if (/\bON\b|켜짐/i.test(v)) return 'ON';
      if (/\bOFF\b|꺼짐/i.test(v)) return 'OFF';
    }
    return '';
  };
  const budgetFromCells = (cells) => {
    for (const cell of cells) {
      const v = txt(cell);
      if (/예산|일예산|₩|원/.test(v) && /[0-9]/.test(v)) return v;
    }
    return '';
  };
  const collectVisibleRows = () => {
    const rows = [...document.querySelectorAll('table tbody tr, [role="row"]')].filter(visible);
    const items = [];
    const seen = new Set();
    for (const row of rows) {
      const rowText = txt(row);
      if (!rowText || /광고\s*그룹.*상태/.test(rowText)) continue;
      const cells = [...row.querySelectorAll('td, [role="cell"], [role="gridcell"]')].filter(visible);
      const links = [...row.querySelectorAll('a[href]')].filter(visible);
      const adgroupLink = links.find((a) => /adgroup/i.test(a.href || '') && looksLikeEntityName(txt(a))) || links.find((a) => looksLikeEntityName(txt(a)));
      const campaignLink = links.find((a) => /campaign/i.test(a.href || '') && looksLikeEntityName(txt(a)));
      let adgroupName = adgroupLink ? normalizeName(txt(adgroupLink)) : '';
      let campaignName = campaignLink ? normalizeName(txt(campaignLink)) : '';
      const cellTexts = cells.map((cell) => txt(cell)).filter(looksLikeEntityName);
      if (!adgroupName) adgroupName = normalizeName(cellTexts[0] || '');
      if (!campaignName) {
        const candidate = cellTexts.find((v) => v !== adgroupName);
        campaignName = normalizeName(candidate || '');
      }
      if (!adgroupName) continue;
      const adgroupHref = adgroupLink ? adgroupLink.href : '';
      const campaignHref = campaignLink ? campaignLink.href : '';
      const adgroupId = extractId(adgroupHref, rowText, 'adgroup');
      const campaignId = extractId(campaignHref || adgroupHref, rowText, 'campaign');
      const key = String(campaignId || campaignName || '') + ':' + String(adgroupId || adgroupName);
      if (seen.has(key)) continue;
      seen.add(key);
      items.push({
        campaign_id: campaignId || null,
        campaign_name: campaignName || '',
        adgroup_id: adgroupId || null,
        adgroup_name: adgroupName,
        campaign_type: campaignType,
        menu_label: menuLabel,
        status: statusFromCells(cells) || null,
        onoff: onoffFromRow(row, cells) || null,
        daily_budget: budgetFromCells(cells) || null
      });
    }
    return items;
  };
  const findNextButton = () => {
    const candidates = [...document.querySelectorAll('button, a, [role="button"]')].filter(visible);
    return candidates.find((el) => {
      const label = (txt(el) + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('title') || '')).trim();
      if (!/(다음|Next|›|>)/i.test(label)) return false;
      if (el.disabled || el.getAttribute('aria-disabled') === 'true') return false;
      if (/disabled/i.test(String(el.className || ''))) return false;
      return true;
    }) || null;
  };

  await sleep(1200);
  const all = [];
  const seen = new Set();
  for (let page = 1; page <= 20; page += 1) {
    const rows = collectVisibleRows();
    for (const item of rows) {
      const key = String(item.campaign_id || item.campaign_name || '') + ':' + String(item.adgroup_id || item.adgroup_name);
      if (!seen.has(key)) {
        seen.add(key);
        all.push(item);
      }
    }
    stageLog.push('page_' + page + ':rows=' + rows.length + ',total=' + all.length);
    const next = findNextButton();
    if (!next) break;
    const before = bodyText().slice(0, 3000);
    try {
      next.click();
    } catch (e) {
      stageLog.push('next_click_failed:' + String(e && e.message || e).slice(0, 120));
      break;
    }
    await sleep(1800);
    if (bodyText().slice(0, 3000) === before) break;
  }

  if (all.length <= 0) {
    const sample = bodyText();
    const loginRequired = loginMarkers.some((marker) => sample.includes(marker));
    return { ok: false, human_action_required: loginRequired, human_action_reason: loginRequired ? 'login_required' : null, items: [], campaign_type: campaignType, menu_label: menuLabel, stage_log: stageLog, page_url: location.href, title: document.title, body_sample: sample.slice(0, 900), error: loginRequired ? 'login_required' : 'gfa_adgroup_inventory_rows_not_found', via: 'naver_gfa_adgroup_inventory_cdp' };
  }
  return { ok: true, items: all, campaign_type: campaignType, menu_label: menuLabel, count: all.length, stage_log: stageLog, page_url: location.href, title: document.title, body_sample: bodyText().slice(0, 900), error: null, via: 'naver_gfa_adgroup_inventory_cdp' };
})()
"@
	$jsonExpression = "(async () => JSON.stringify(await (" + $expression + ")))()"
	$lastError = $null
	for ($i = 1; $i -le 4; $i++) {
		try {
			$evaluatedJson = [string](@(Invoke-CdpEvaluate -port $port -expression $jsonExpression -timeoutMs 90000) | Select-Object -Last 1)
			$evaluated = $evaluatedJson | ConvertFrom-Json
			Write-Output -NoEnumerate $evaluated
			return
		} catch {
			$lastError = $_.Exception.Message
			if ($lastError -notmatch "Inspected target navigated or closed|-32000|cdp_eval_missing_result|cdp_websocket_not_found|cdp_eval_no_response|cdp_eval_timeout") { throw }
			Write-Info ("gfa_adgroup_inventory_cdp_retry: attempt={0}, error={1}" -f $i, $lastError)
			try { if (-not [string]::IsNullOrWhiteSpace($url)) { Invoke-CdpNavigate -port $port -url $url } } catch {}
			Start-Sleep -Milliseconds (1500 + ($i * 1000))
		}
	}
	throw $lastError
}

function Invoke-GfaCreativeDetailCollect([int]$port, [string]$url) {
	$urlJson = ($url | ConvertTo-Json -Compress)
	$expression = @"
(async () => {
  const targetUrl = $urlJson || location.href;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const txt = (el) => (el && (el.innerText || el.textContent || el.value) || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style && style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity || 1) > 0.05 && rect.width > 1 && rect.height > 1;
  };
  const bodyText = () => txt(document.body || document.documentElement);
  const stageLog = [];
  const loginMarkers = ['로그인', 'Login', 'NAVER 로그인', '아이디', '비밀번호'];
  const securityMarkers = ['보안확인', '자동입력 방지', 'captcha', 'CAPTCHA'];
  const pageUrl = location.href || targetUrl;
  const urlObj = new URL(pageUrl);
  const fromUrl = {
    ad_account_no: (pageUrl.match(/\/ad-accounts\/([0-9]+)/) || [])[1] || urlObj.searchParams.get('analyticsGfaAdAccountNo') || '',
    campaign_id: urlObj.searchParams.get('campaignNo') || urlObj.searchParams.get('campaignId') || '',
    adgroup_id: urlObj.searchParams.get('adSetNo') || urlObj.searchParams.get('adgroupNo') || urlObj.searchParams.get('adGroupId') || '',
    creative_id: urlObj.searchParams.get('creativeNo') || urlObj.searchParams.get('creativeId') || ''
  };
  await sleep(1800);
  const allText = bodyText();
  if (loginMarkers.some((marker) => allText.includes(marker)) && !/creativeNo=/.test(pageUrl)) {
    return { ok: false, human_action_required: true, human_action_reason: 'login_required', stage_log: ['login_required'], page_url: pageUrl, title: document.title, body_sample: allText.slice(0, 900), error: 'login_required', via: 'naver_gfa_creative_detail_cdp', ...fromUrl };
  }
  if (securityMarkers.some((marker) => allText.toLowerCase().includes(String(marker).toLowerCase()))) {
    return { ok: false, human_action_required: true, human_action_reason: 'security_check_required', stage_log: ['security_check_required'], page_url: pageUrl, title: document.title, body_sample: allText.slice(0, 900), error: 'security_check_required', via: 'naver_gfa_creative_detail_cdp', ...fromUrl };
  }
  const cleanValue = (value) => {
    const v = String(value || '').replace(/\s+/g, ' ').trim();
    return /^(on|off|true|false)$/i.test(v) ? '' : v;
  };
  const inputValue = (el) => {
    const tag = String(el?.tagName || '').toLowerCase();
    const type = String(el?.getAttribute?.('type') || '').toLowerCase();
    if (tag === 'input' && /^(checkbox|radio|hidden|submit|button)$/i.test(type)) return '';
    return cleanValue(el?.value || el?.getAttribute?.('value') || '');
  };
  const textCandidates = Array.from(document.querySelectorAll('input,textarea,[contenteditable="true"]')).filter(visible).map(inputValue).filter(Boolean);
  const labelValue = (labelPattern) => {
    const nodes = Array.from(document.querySelectorAll('label,dt,th,div,span,p,strong')).filter(visible);
    for (const el of nodes) {
      const label = txt(el);
      if (!labelPattern.test(label)) continue;
      const parent = el.closest('tr,li,dl,section,article,div') || el.parentElement;
      const candidates = [];
      if (parent) {
        candidates.push(...Array.from(parent.querySelectorAll('input,textarea,[contenteditable="true"]')).map(inputValue));
        candidates.push(...Array.from(parent.querySelectorAll('dd,td,p,span,div')).map((one) => cleanValue(txt(one))));
      }
      for (const value of candidates) {
        const v = cleanValue(value);
        if (v && v !== label && !labelPattern.test(v)) return v;
      }
    }
    return '';
  };
  const findByRegex = (patterns) => {
    for (const pattern of patterns) {
      const m = allText.match(pattern);
      if (m && m[1]) return String(m[1]).replace(/\s+/g, ' ').trim();
    }
    return '';
  };
  const imgs = Array.from(document.querySelectorAll('img[src]')).filter(visible).map((img) => {
    const rect = img.getBoundingClientRect();
    return {
      src: img.currentSrc || img.src || '',
      alt: img.alt || '',
      width: Math.round(rect.width || img.naturalWidth || 0),
      height: Math.round(rect.height || img.naturalHeight || 0),
      area: Math.round((rect.width || img.naturalWidth || 0) * (rect.height || img.naturalHeight || 0)),
      top: Math.round(rect.top || 0),
      left: Math.round(rect.left || 0)
    };
  }).filter((x) => {
    if (!x.src || /^data:/i.test(x.src)) return false;
    if (/^chrome-extension:/i.test(x.src)) return false;
    if (/\/static\/svg\//i.test(x.src) || /\.svg(?:$|\?)/i.test(x.src)) return false;
    if (x.left < 0 || x.area < 5000 || x.width < 80 || x.height < 60) return false;
    return true;
  });
  imgs.sort((a, b) => b.area - a.area);
  const profileImg = imgs.find((x) => x.area > 100 && x.area < 20000) || null;
  const mainImg = imgs.find((x) => x.area >= 20000) || imgs[0] || null;
  const isIdLike = (value) => /^\d{5,}$/.test(String(value || '').trim());
  const isUrlLike = (value) => /^https?:\/\//i.test(String(value || '').trim());
  const textNonIds = textCandidates.filter((x) => x && !isIdLike(x) && !isUrlLike(x));
  const textUrls = textCandidates.filter(isUrlLike);
  const pickNonId = (value, fallback = '') => {
    const v = cleanValue(value);
    return isIdLike(v) ? cleanValue(fallback) : v;
  };
  const creativeTypeFromText = findByRegex([
    /소재\s*타입\s+(.{2,80}?)\s+광고\s*소재\s*ID/,
    /(네이티브\s*이미지\s*\([^)]+\))/,
    /(이미지\s*\([^)]+\))/,
    /(동영상\s*\([^)]+\))/,
  ]);
  const creativeName = pickNonId(labelValue(/광고\s*소재\s*이름|소재\s*이름|소재명/) || findByRegex([/광고\s*소재\s*이름\s*([^\n\r]{2,80})/, /소재\s*이름\s*([^\n\r]{2,80})/]), textNonIds[0] || '');
  const creativeType = pickNonId(labelValue(/소재\s*유형|광고\s*유형|타입/) || creativeTypeFromText, creativeTypeFromText || '').replace(/^소재\s*타입\s*/, '').trim();
  const profileName = pickNonId(labelValue(/프로필\s*이름|프로필명|브랜드\s*이름/), textNonIds[1] || '');
  const ctaFromText = findByRegex([/(더\s*알아보기|지금\s*구매하기|자세히\s*보기|문의하기|가입하기|다운로드|예약하기)/]);
  const ctaLabel = pickNonId(labelValue(/행동\s*유도|CTA|버튼\s*문구/), '');
  const cta = isUrlLike(ctaLabel) ? ctaFromText : cleanValue(ctaLabel || ctaFromText);
  const landingLabel = cleanValue(labelValue(/랜딩\s*URL|최종\s*URL|연결\s*URL|도착\s*URL/));
  let landingUrl = isUrlLike(landingLabel) ? landingLabel : (textUrls[0] || '');
  if (/naver\.com\/(policy|common|help)|privacy|terms/i.test(landingUrl)) landingUrl = '';
  const primaryText = pickNonId(labelValue(/광고\s*문구|본문|메인\s*문구|문구/), textNonIds.find((x) => x.length >= 8 && x !== creativeName && x !== profileName) || '');
  const headline = pickNonId(labelValue(/제목|타이틀|헤드라인/), '');
  const description = pickNonId(labelValue(/설명|보조\s*문구|상세\s*문구/), '');
  const payload = {
    ok: true,
    detail_url: pageUrl,
    page_url: pageUrl,
    title: document.title,
    ...fromUrl,
    creative_name: creativeName || '',
    creative_type: creativeType || '',
    profile_name: profileName || '',
    profile_image_url: profileImg ? profileImg.src : '',
    image_url: mainImg ? mainImg.src : '',
    primary_text: primaryText || '',
    headline: headline || '',
    description: description || '',
    cta: cta || '',
    landing_url: landingUrl || '',
    image_candidates: imgs.slice(0, 8),
    text_candidates: textCandidates.slice(0, 20),
    stage_log: stageLog,
    body_sample: allText.slice(0, 1200),
    error: null,
    via: 'naver_gfa_creative_detail_cdp'
  };
  if (!payload.image_url && !payload.primary_text && !payload.headline && !payload.description && !payload.cta && !payload.landing_url) {
    payload.ok = false;
    payload.error = 'gfa_creative_detail_fields_not_found';
  }
  return payload;
})()
"@
	$jsonExpression = "(async () => JSON.stringify(await (" + $expression + ")))()"
	$lastError = $null
	for ($i = 1; $i -le 4; $i++) {
		try {
			$evaluatedJson = [string](@(Invoke-CdpEvaluate -port $port -expression $jsonExpression -timeoutMs 90000) | Select-Object -Last 1)
			$evaluated = $evaluatedJson | ConvertFrom-Json
			Write-Output -NoEnumerate $evaluated
			return
		} catch {
			$lastError = $_.Exception.Message
			if ($lastError -notmatch "Inspected target navigated or closed|-32000|cdp_eval_missing_result|cdp_websocket_not_found|cdp_eval_no_response|cdp_eval_timeout") { throw }
			Write-Info ("gfa_creative_detail_cdp_retry: attempt={0}, error={1}" -f $i, $lastError)
			try { if (-not [string]::IsNullOrWhiteSpace($url)) { Invoke-CdpNavigate -port $port -url $url } } catch {}
			Start-Sleep -Milliseconds (1500 + ($i * 1000))
		}
	}
	throw $lastError
}

function Get-DownloadsDirectory {
	$dir = Join-Path $env:USERPROFILE "Downloads"
	if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
	return $dir
}

function Invoke-StoreVisitExcelDownload([int]$port, [string]$dateFrom, [string]$dateTo) {
	if ($dateFrom -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "store_visit_date_from_invalid" }
	if ($dateTo -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "store_visit_date_to_invalid" }
	$expression = @'
(async () => {
  const dateFrom = "__DATE_FROM__";
  const dateTo = "__DATE_TO__";
  const runId = "__RUN_ID__";
  window.__storeVisitRunId = runId;
  // A timed-out run keeps living in the page; it must not click anything once superseded or cancelled.
  const sleep = (ms) => new Promise((resolve, reject) => setTimeout(() => (window.__storeVisitRunId === runId ? resolve() : reject(new Error("store_visit_run_cancelled"))), ms));
  const compact = (v) => String(v || "").replace(/\s+/g, "");
  const textOf = (el) => String((el && (el.innerText || el.textContent || el.value)) || "");
  const stageLog = [];
  const note = (msg) => { stageLog.push(msg); };
  const via = "smartstore_visit_path_excel_cdp";
  const getDoc = () => {
    const frame = document.querySelector("iframe#mg-iframe") || document.querySelector("iframe#__delegate") || document.querySelector("iframe[src*='store-analytics/visit']");
    try {
      if (frame && frame.contentDocument && frame.contentDocument.body) return frame.contentDocument;
    } catch (e) {}
    return document;
  };
  const isShown = (el) => {
    if (!el || el.disabled) return false;
    const win = (el.ownerDocument && el.ownerDocument.defaultView) || window;
    const s = win.getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s && s.display !== "none" && s.visibility !== "hidden" && Number(s.opacity || 1) > 0.05 && r.width > 1 && r.height > 1;
  };
  const controls = (root) => Array.from((root || getDoc()).querySelectorAll("button,a,[role='button'],input[type='button'],input[type='submit']")).filter((el) => isShown(el));
  const ancestorText = (el) => {
    let p = el;
    let out = "";
    for (let i = 0; i < 6 && p; i += 1) {
      out += " " + compact(textOf(p));
      p = p.parentElement;
    }
    return out;
  };
  const clickElement = async (el) => {
    try { el.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
    el.click();
    await sleep(700);
    return true;
  };
  const clickExact = async (labels, scoreFn, timeoutMs, root) => {
    const wanted = Array.isArray(labels) ? labels : [labels];
    const deadline = Date.now() + timeoutMs;
    while (true) {
      const hits = controls(root).filter((el) => wanted.includes(compact(textOf(el))));
      if (hits.length) {
        hits.sort((a, b) => (scoreFn ? scoreFn(b) - scoreFn(a) : 0));
        note("click:" + compact(textOf(hits[0])));
        return await clickElement(hits[0]);
      }
      if (Date.now() >= deadline) return false;
      await sleep(500);
    }
  };
  const buttonSample = () => controls()
    .map((el) => compact(textOf(el)))
    .filter((t) => t && t.length <= 24)
    .slice(0, 40);
  const fail = (extra) => Object.assign({ ok: false, clicked: false, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title || "", button_sample: buttonSample(), stage_log: stageLog, via }, extra);
  const title = document.title || "";
  const topText = document.body?.innerText || "";
  if (/accounts\.commerce|nid\.naver|\/login/i.test(location.href) || /로그인\s*하기|아이디.*비밀번호/i.test(topText.slice(0, 800))) {
    return fail({ human_action_required: true, human_action_reason: "login_required", error: "login_required" });
  }
  let doc = getDoc();
  for (let i = 0; i < 30; i += 1) {
    doc = getDoc();
    // 2026-12-17: the seller center now renders the visit report in the page itself (no mg-iframe), so the top document counts.
    // Archived: if (doc !== document && /방문\s*리포트/.test(...) && ...) break;
    if (/방문\s*리포트/.test(doc.body?.innerText || "") && doc.querySelectorAll("input.date-picker-input").length >= 2) break;
    await sleep(1000);
  }
  // Archived: if (doc === document || doc.querySelectorAll("input.date-picker-input").length < 2) {
  if (!/방문\s*리포트/.test(doc.body?.innerText || "") || doc.querySelectorAll("input.date-picker-input").length < 2) {
    return fail({ human_action_required: true, human_action_reason: "visit_page_not_ready", error: "visit_page_not_ready", body_sample: (doc.body?.innerText || "").slice(0, 700) });
  }
  note("visit_frame_ready");
  const dot = (ymd) => String(ymd || "").replace(/-/g, ".");
  const periodValues = () => Array.from(doc.querySelectorAll("input.date-picker-input")).slice(0, 2).map((el) => String(el.value || "").replace(/\(.*?\)/g, "").trim());
  await clickExact("직접선택", (el) => ancestorText(el).includes("조회기간") ? 10 : 0, 4000, doc);
  const pickDay = async (idx, ymd) => {
    const [y, m, d] = ymd.split("-").map((v) => Number(v));
    const label = y + "년 " + m + "월 " + d + "일";
    const target = y * 12 + (m - 1);
    const input = doc.querySelectorAll("input.date-picker-input")[idx];
    if (!input) return "date_input_missing";
    input.click();
    await sleep(600);
    for (let i = 0; i < 40; i += 1) {
      const pop = doc.querySelector(".react-datepicker");
      if (!pop) { input.click(); await sleep(600); continue; }
      const cell = Array.from(pop.querySelectorAll(".react-datepicker__day")).find((el) => (el.getAttribute("aria-label") || "").includes(label) && !String(el.className).includes("outside-month"));
      if (cell) {
        if (cell.getAttribute("aria-disabled") === "true" || String(cell.className).includes("--disabled")) return "date_disabled";
        cell.click();
        await sleep(600);
        return "ok";
      }
      const sample = Array.from(pop.querySelectorAll(".react-datepicker__day")).filter((el) => !String(el.className).includes("outside-month")).map((el) => el.getAttribute("aria-label") || "").find(Boolean) || "";
      const mm = sample.match(/(\d{4})년\s*(\d{1,2})월/);
      if (!mm) return "calendar_month_unknown";
      const cur = Number(mm[1]) * 12 + (Number(mm[2]) - 1);
      const nav = Array.from(pop.querySelectorAll("button")).find((b) => (b.getAttribute("aria-label") || "") === (cur > target ? "이전 달로 이동" : "다음 달로 이동"));
      if (!nav || nav.disabled) return "calendar_nav_unavailable";
      nav.click();
      await sleep(350);
    }
    return "calendar_nav_exhausted";
  };
  const fromPick = await pickDay(0, dateFrom);
  note("pick_from:" + fromPick);
  const toPick = await pickDay(1, dateTo);
  note("pick_to:" + toPick);
  let values = periodValues();
  if (fromPick !== "ok" || toPick !== "ok" || values[0] !== dot(dateFrom) || values[1] !== dot(dateTo)) {
    return fail({ human_action_required: true, human_action_reason: "date_filter_required", error: "date_pick_failed", pick_from: fromPick, pick_to: toPick, period_values: values });
  }
  const countBasis = await clickExact("건수로보기", (el) => ancestorText(el).includes("조회기준") ? 10 : 0, 4000, doc);
  if (!countBasis) return fail({ error: "query_basis_not_found" });
  const pathBasis = await clickExact("경로", (el) => ancestorText(el).includes("분석기준") ? 10 : 0, 4000, doc);
  if (!pathBasis) return fail({ error: "analysis_basis_not_found" });
  const searched = await clickExact("조회", (el) => ancestorText(el).includes("초기화") ? 10 : 1, 8000, doc);
  if (!searched) return fail({ error: "search_button_not_found" });
  await sleep(3500);
  values = periodValues();
  if (values[0] !== dot(dateFrom) || values[1] !== dot(dateTo)) {
    return fail({ human_action_required: true, human_action_reason: "date_filter_required", error: "date_not_applied", period_values: values });
  }
  note("period_applied:" + values.join("~"));
  const fileLabels = ["파일다운로드", "엑셀다운로드"];
  let existing = [];
  let makeButtons = [];
  for (let i = 0; i < 40; i += 1) {
    existing = controls(doc).filter((el) => fileLabels.includes(compact(textOf(el))));
    makeButtons = controls(doc).filter((el) => compact(textOf(el)) === "엑셀만들기");
    if (existing.length || makeButtons.length) break;
    await sleep(500);
  }
  if (existing.length) {
    // 마지막으로 생성하고 받지 않은 파일이다. 다른 기간일 수 있어 호출자가 파일명 기간을 확인하고, 서버도 업로드 때 다시 확인한다.
    await clickElement(existing[0]);
    note("file_download_existing:" + compact(textOf(existing[0])));
    return { ok: true, clicked: true, searched, reused_existing_file: true, date_from: dateFrom, date_to: dateTo, period_values: values, human_action_required: false, page_url: location.href, title, stage_log: stageLog, error: null, via };
  }
  if (!makeButtons.length) return fail({ searched, error: "excel_make_button_not_found" });
  await clickElement(makeButtons[0]);
  note("click:엑셀만들기");
  let modal = null;
  for (let i = 0; i < 20; i += 1) {
    modal = Array.from(doc.querySelectorAll(".mst-modal-content,[role='dialog'],[aria-modal='true']")).find((el) => isShown(el) && /엑셀다운로드설정|다운로드조건선택/.test(compact(textOf(el)))) || null;
    if (modal) break;
    await sleep(500);
  }
  if (!modal) return fail({ searched, error: "excel_download_dialog_not_found" });
  const radios = Array.from(modal.querySelectorAll("input[type='radio']"));
  const periodRadio = radios.find((r) => compact(textOf(r.closest("label") || r.parentElement)) === "조회기간");
  if (periodRadio && !periodRadio.checked) {
    (periodRadio.closest("label") || periodRadio).click();
    await sleep(300);
  }
  if (periodRadio && !periodRadio.checked) return fail({ error: "excel_period_option_not_selected" });
  note("period_option_ok");
  for (const box of Array.from(modal.querySelectorAll("input[type='checkbox']"))) {
    const label = compact(textOf(box.closest("label") || box.parentElement));
    if (label.includes("마케팅") && box.checked) {
      (box.closest("label") || box).click();
      await sleep(300);
      note("marketing_unchecked");
    }
  }
  const downloadInModal = controls(modal).filter((el) => compact(textOf(el)) === "다운로드");
  if (!downloadInModal.length) return fail({ error: "excel_dialog_download_button_not_found" });
  await clickElement(downloadInModal[0]);
  note("dialog_download");
  for (let i = 0; i < 20; i += 1) {
    const ready = controls(doc).filter((el) => fileLabels.includes(compact(textOf(el))));
    if (ready.length) {
      await clickElement(ready[0]);
      note("file_download:" + compact(textOf(ready[0])));
      return { ok: true, clicked: true, searched, date_from: dateFrom, date_to: dateTo, period_values: values, human_action_required: false, page_url: location.href, title, stage_log: stageLog, error: null, via };
    }
    await sleep(1000);
  }
  // 엑셀 생성은 수 분 걸릴 수 있어 여기서 끝내고, 버튼 대기는 Wait-StoreVisitFileButton이 이어서 한다.
  note("excel_generating");
  return { ok: true, clicked: false, generating: true, searched, date_from: dateFrom, date_to: dateTo, period_values: values, human_action_required: false, page_url: location.href, title, stage_log: stageLog, error: null, via };
})()
'@
	$runId = [guid]::NewGuid().ToString("N")
	$expression = $expression.Replace("__DATE_FROM__", $dateFrom).Replace("__DATE_TO__", $dateTo).Replace("__RUN_ID__", $runId)
	$keepAwake = Start-StoreVisitTabKeepAwake -port $port
	try {
		$evaluated = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 180000) | Select-Object -Last 1
	} catch {
		try { Invoke-CdpEvaluate -port $port -expression ("(() => {{ if (window.__storeVisitRunId === '{0}') window.__storeVisitRunId = null; return true; }})()" -f $runId) -timeoutMs 5000 | Out-Null } catch {}
		throw
	} finally {
		Stop-StoreVisitTabKeepAwake $keepAwake
	}
	Write-Output -NoEnumerate $evaluated
}

function Invoke-PurchaseSearchQueryExcelDownload([int]$port, [string]$dateFrom, [string]$dateTo, [ValidateSet("path", "product")][string]$basis = "path") {
	if ($dateFrom -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "purchase_search_query_date_from_invalid" }
	if ($dateTo -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "purchase_search_query_date_to_invalid" }
	$basisLabel = if ($basis -eq "product") { "검색어/채널상품" } else { "검색어/경로" }
	$expression = @'
(async () => {
  const dateFrom = "__DATE_FROM__";
  const dateTo = "__DATE_TO__";
  const runId = "__RUN_ID__";
  const basisLabel = "__BASIS_LABEL__";
  // 경로·채널상품 파일을 같은 화면에서 번갈아 만들므로, 남아 있는 다운로드 버튼은 다른 기준의 파일일 수 있다.
  const preferNewFile = true;
  window.__purchaseSearchQueryRunId = runId;
  const sleep = (ms) => new Promise((resolve, reject) => setTimeout(() => (window.__purchaseSearchQueryRunId === runId ? resolve() : reject(new Error("purchase_search_query_run_cancelled"))), ms));
  const compact = (v) => String(v || "").replace(/\s+/g, "");
  const textOf = (el) => String((el && (el.innerText || el.textContent || el.value)) || "");
  const stageLog = [];
  const note = (msg) => { stageLog.push(msg); };
  const via = "smartstore_purchase_search_query_excel_cdp";
  const getDoc = () => {
    const frame = document.querySelector("iframe#mg-iframe") || document.querySelector("iframe#__delegate") || document.querySelector("iframe[src*='store-analytics/query']");
    try {
      if (frame && frame.contentDocument && frame.contentDocument.body) return frame.contentDocument;
    } catch (e) {}
    return document;
  };
  const isShown = (el) => {
    if (!el || el.disabled) return false;
    const win = (el.ownerDocument && el.ownerDocument.defaultView) || window;
    const s = win.getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s && s.display !== "none" && s.visibility !== "hidden" && Number(s.opacity || 1) > 0.05 && r.width > 1 && r.height > 1;
  };
  const controls = (root) => Array.from((root || getDoc()).querySelectorAll("button,a,[role='button'],input[type='button'],input[type='submit']")).filter((el) => isShown(el));
  const ancestorText = (el) => {
    let p = el;
    let out = "";
    for (let i = 0; i < 6 && p; i += 1) {
      out += " " + compact(textOf(p));
      p = p.parentElement;
    }
    return out;
  };
  const clickElement = async (el) => {
    try { el.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
    el.click();
    await sleep(700);
    return true;
  };
  const clickExact = async (labels, scoreFn, timeoutMs, root) => {
    const wanted = Array.isArray(labels) ? labels : [labels];
    const deadline = Date.now() + timeoutMs;
    while (true) {
      const hits = controls(root).filter((el) => wanted.includes(compact(textOf(el))));
      if (hits.length) {
        hits.sort((a, b) => (scoreFn ? scoreFn(b) - scoreFn(a) : 0));
        note("click:" + compact(textOf(hits[0])));
        return await clickElement(hits[0]);
      }
      if (Date.now() >= deadline) return false;
      await sleep(500);
    }
  };
  const buttonSample = () => controls()
    .map((el) => compact(textOf(el)))
    .filter((t) => t && t.length <= 24)
    .slice(0, 40);
  const fail = (extra) => Object.assign({ ok: false, clicked: false, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title || "", button_sample: buttonSample(), stage_log: stageLog, via }, extra);
  const title = document.title || "";
  const topText = document.body?.innerText || "";
  if (/accounts\.commerce|nid\.naver|\/login/i.test(location.href) || /로그인\s*하기|아이디.*비밀번호/i.test(topText.slice(0, 800))) {
    return fail({ human_action_required: true, human_action_reason: "login_required", error: "login_required" });
  }
  let doc = getDoc();
  for (let i = 0; i < 30; i += 1) {
    doc = getDoc();
    const body = doc.body?.innerText || "";
    if (doc.querySelectorAll("input.date-picker-input").length >= 2 && (/검색어|검색\s*리포트|쿼리|방문수/.test(body))) break;
    await sleep(1000);
  }
  if (doc.querySelectorAll("input.date-picker-input").length < 2) {
    return fail({ human_action_required: true, human_action_reason: "query_page_not_ready", error: "query_page_not_ready", body_sample: (doc.body?.innerText || "").slice(0, 700) });
  }
  note("query_frame_ready");
  const dot = (ymd) => String(ymd || "").replace(/-/g, ".");
  const periodValues = () => Array.from(doc.querySelectorAll("input.date-picker-input")).slice(0, 2).map((el) => String(el.value || "").replace(/\(.*?\)/g, "").trim());
  await clickExact("직접선택", (el) => ancestorText(el).includes("조회기간") ? 10 : 0, 4000, doc);
  const pickDay = async (idx, ymd) => {
    const [y, m, d] = ymd.split("-").map((v) => Number(v));
    const label = y + "년 " + m + "월 " + d + "일";
    const target = y * 12 + (m - 1);
    const input = doc.querySelectorAll("input.date-picker-input")[idx];
    if (!input) return "date_input_missing";
    input.click();
    await sleep(600);
    for (let i = 0; i < 40; i += 1) {
      const pop = doc.querySelector(".react-datepicker");
      if (!pop) { input.click(); await sleep(600); continue; }
      const cell = Array.from(pop.querySelectorAll(".react-datepicker__day")).find((el) => (el.getAttribute("aria-label") || "").includes(label) && !String(el.className).includes("outside-month"));
      if (cell) {
        if (cell.getAttribute("aria-disabled") === "true" || String(cell.className).includes("--disabled")) return "date_disabled";
        cell.click();
        await sleep(600);
        return "ok";
      }
      const sample = Array.from(pop.querySelectorAll(".react-datepicker__day")).filter((el) => !String(el.className).includes("outside-month")).map((el) => el.getAttribute("aria-label") || "").find(Boolean) || "";
      const mm = sample.match(/(\d{4})년\s*(\d{1,2})월/);
      if (!mm) return "calendar_month_unknown";
      const cur = Number(mm[1]) * 12 + (Number(mm[2]) - 1);
      const nav = Array.from(pop.querySelectorAll("button")).find((b) => (b.getAttribute("aria-label") || "") === (cur > target ? "이전 달로 이동" : "다음 달로 이동"));
      if (!nav || nav.disabled) return "calendar_nav_unavailable";
      nav.click();
      await sleep(350);
    }
    return "calendar_nav_exhausted";
  };
  const fromPick = await pickDay(0, dateFrom);
  note("pick_from:" + fromPick);
  const toPick = await pickDay(1, dateTo);
  note("pick_to:" + toPick);
  let values = periodValues();
  if (fromPick !== "ok" || toPick !== "ok" || values[0] !== dot(dateFrom) || values[1] !== dot(dateTo)) {
    return fail({ human_action_required: true, human_action_reason: "date_filter_required", error: "date_pick_failed", pick_from: fromPick, pick_to: toPick, period_values: values });
  }
  const countBasis = await clickExact("건수로보기", (el) => ancestorText(el).includes("조회기준") ? 10 : 0, 2500, doc);
  if (!countBasis) return fail({ error: "query_basis_not_found" });
  note("click:건수로보기");
  const pathBasis = await clickExact(basisLabel, (el) => ancestorText(el).includes("분석기준") ? 10 : 0, 4000, doc);
  if (!pathBasis) return fail({ error: "analysis_basis_not_found", basis: basisLabel });
  note("click:" + basisLabel);
  const searched = await clickExact("조회", (el) => ancestorText(el).includes("초기화") ? 10 : 1, 8000, doc);
  if (!searched) return fail({ error: "search_button_not_found" });
  await sleep(3500);
  values = periodValues();
  if (values[0] !== dot(dateFrom) || values[1] !== dot(dateTo)) {
    return fail({ human_action_required: true, human_action_reason: "date_filter_required", error: "date_not_applied", period_values: values });
  }
  note("period_applied:" + values.join("~"));
  const fileLabels = ["파일다운로드", "엑셀다운로드"];
  let existing = [];
  let makeButtons = [];
  for (let i = 0; i < 40; i += 1) {
    existing = controls(doc).filter((el) => fileLabels.includes(compact(textOf(el))));
    makeButtons = controls(doc).filter((el) => compact(textOf(el)) === "엑셀만들기");
    if (existing.length || makeButtons.length) break;
    await sleep(500);
  }
  if (existing.length && !(preferNewFile && makeButtons.length)) {
    await clickElement(existing[0]);
    note("file_download_existing:" + compact(textOf(existing[0])));
    return { ok: true, clicked: true, searched, reused_existing_file: true, date_from: dateFrom, date_to: dateTo, period_values: values, human_action_required: false, page_url: location.href, title, stage_log: stageLog, error: null, via };
  }
  if (!makeButtons.length) return fail({ searched, error: "excel_make_button_not_found" });
  await clickElement(makeButtons[0]);
  note("click:엑셀만들기");
  let modal = null;
  for (let i = 0; i < 20; i += 1) {
    modal = Array.from(doc.querySelectorAll(".mst-modal-content,[role='dialog'],[aria-modal='true']")).find((el) => isShown(el) && /엑셀다운로드설정|다운로드조건선택/.test(compact(textOf(el)))) || null;
    if (modal) break;
    await sleep(500);
  }
  if (!modal) return fail({ searched, error: "excel_download_dialog_not_found" });
  const radios = Array.from(modal.querySelectorAll("input[type='radio']"));
  const periodRadio = radios.find((r) => compact(textOf(r.closest("label") || r.parentElement)) === "조회기간");
  if (periodRadio && !periodRadio.checked) {
    (periodRadio.closest("label") || periodRadio).click();
    await sleep(300);
  }
  if (periodRadio && !periodRadio.checked) return fail({ error: "excel_period_option_not_selected" });
  note("period_option_ok");
  const downloadInModal = controls(modal).filter((el) => compact(textOf(el)) === "다운로드");
  if (!downloadInModal.length) return fail({ error: "excel_dialog_download_button_not_found" });
  await clickElement(downloadInModal[0]);
  note("dialog_download");
  for (let i = 0; i < 20; i += 1) {
    const ready = controls(doc).filter((el) => fileLabels.includes(compact(textOf(el))));
    if (ready.length) {
      await clickElement(ready[0]);
      note("file_download:" + compact(textOf(ready[0])));
      return { ok: true, clicked: true, searched, date_from: dateFrom, date_to: dateTo, period_values: values, human_action_required: false, page_url: location.href, title, stage_log: stageLog, error: null, via };
    }
    await sleep(1000);
  }
  note("excel_generating");
  return { ok: true, clicked: false, generating: true, searched, date_from: dateFrom, date_to: dateTo, period_values: values, human_action_required: false, page_url: location.href, title, stage_log: stageLog, error: null, via };
})()
'@
	$runId = [guid]::NewGuid().ToString("N")
	$expression = $expression.Replace("__DATE_FROM__", $dateFrom).Replace("__DATE_TO__", $dateTo).Replace("__RUN_ID__", $runId).Replace("__BASIS_LABEL__", $basisLabel)
	$keepAwake = Start-StoreVisitTabKeepAwake -port $port
	try {
		$evaluated = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 180000) | Select-Object -Last 1
	} catch {
		try { Invoke-CdpEvaluate -port $port -expression ("(() => {{ if (window.__purchaseSearchQueryRunId === '{0}') window.__purchaseSearchQueryRunId = null; return true; }})()" -f $runId) -timeoutMs 5000 | Out-Null } catch {}
		throw
	} finally {
		Stop-StoreVisitTabKeepAwake $keepAwake
	}
	Write-Output -NoEnumerate $evaluated
}

# Background tabs throttle page timers (both our in-page waits and the site's own status polling).
function Invoke-StoreVisitTabActivate([int]$port) {
	try {
		$page = Get-CdpPage -port $port
		Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/activate/{1}" -f $port, $page.id) -TimeoutSec 3 | Out-Null
	} catch {}
}

function Start-StoreVisitTabKeepAwake([int]$port) {
	Invoke-StoreVisitTabActivate -port $port
	if (-not (Get-Command Start-ThreadJob -ErrorAction SilentlyContinue)) { return $null }
	return Start-ThreadJob -ArgumentList $port -ScriptBlock {
		param($p)
		while ($true) {
			Start-Sleep -Seconds 15
			try {
				$tabs = @(Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/list" -f $p) -TimeoutSec 3)
				if ($tabs.Count -eq 1 -and $tabs[0] -is [array]) { $tabs = @($tabs[0]) }
				$page = $tabs | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl } | Select-Object -First 1
				if ($page) { Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/activate/{1}" -f $p, $page.id) -TimeoutSec 3 | Out-Null }
			} catch {}
		}
	}
}

function Stop-StoreVisitTabKeepAwake($job) {
	if (-not $job) { return }
	try { Stop-Job -Job $job -ErrorAction SilentlyContinue; Remove-Job -Job $job -Force -ErrorAction SilentlyContinue } catch {}
}

function Invoke-PurchaseKeywordDownload([int]$port, [string]$url, [string]$targetDate) {
	$urlJson = $url | ConvertTo-Json -Compress
	$dateJson = $targetDate | ConvertTo-Json -Compress
	$expression = @"
(async () => {
  const targetUrl = $urlJson;
  const targetDate = $dateJson;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const getDoc = () => {
    const frame = document.querySelector('iframe#__delegate');
    try {
      if (frame && frame.contentDocument && frame.contentDocument.body) return frame.contentDocument;
    } catch (e) {}
    return document;
  };
  const setNativeValue = (el, value) => {
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) desc.set.call(el, value);
    else el.value = value;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true }));
  };
  const clickByText = (pattern) => {
    const doc = getDoc();
    const nodes = Array.from(doc.querySelectorAll('button,a,[role="button"],.btn,[class*="button"]'));
    const haystack = (el) => [
      el.innerText || el.textContent || '',
      el.className || '',
      el.getAttribute('data-test-id') || '',
      el.getAttribute('title') || '',
      el.getAttribute('aria-label') || ''
    ].join(' ');
    const target = nodes.find((el) => pattern.test(haystack(el)) && !el.disabled);
    if (!target) return false;
    target.scrollIntoView({ block: 'center', inline: 'center' });
    target.click();
    return true;
  };
  await sleep(1500);
  const doc = getDoc();
  const text = doc.body ? (doc.body.innerText || '') : '';
  const pageUrl = location.href || '';
  const title = document.title || '';
  const humanActionPatterns = [
    ['login_required', /로그인|sign\s*in|login/i],
    ['security_check', /보안\s*확인|자동입력|captcha|캡차|로봇이 아닙니다/i],
    ['blocked', /서비스\s*접속이\s*불가능|접속이\s*불가능|비정상적인\s*접근/i]
  ];
  for (const [reason, pattern] of humanActionPatterns) {
    if (pattern.test(text) || pattern.test(title) || pattern.test(pageUrl)) {
      return { ok: false, human_action_required: true, human_action_reason: reason, page_url: pageUrl, title, body_sample: text.slice(0, 500), error: reason };
    }
  }
  if (/naverpay\/settlement/i.test(pageUrl)) {
    return { ok: false, human_action_required: true, human_action_reason: 'wrong_menu_detected', target_date: targetDate, page_url: pageUrl, title, body_sample: text.slice(0, 500), error: 'wrong_menu_detected' };
  }
  const targetParts = targetDate.split('-').map((v) => Number(v));
  const targetMonthText = String(targetParts[0]) + '. ' + String(targetParts[1]).padStart(2, '0') + '.';
  const targetDayText = String(targetParts[2]);
  const targetDisplay = String(targetParts[0]) + '.' + String(targetParts[1]).padStart(2, '0') + '.' + String(targetParts[2]).padStart(2, '0') + '.';
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const compact = (v) => norm(v).replace(/\s+/g, '');
  const isTargetSingleDayRange = (v) => {
    const c = compact(v);
    return c.includes(targetDisplay + '~' + targetDisplay) || (c.includes(targetDisplay) && !c.includes('~'));
  };
  const dateToggle = doc.querySelector('.date_select .btn.select_data,[data-test-id="DateRangeFixedArea_click_toggle"]');
  if (!dateToggle) {
    return { ok: false, human_action_required: true, human_action_reason: 'date_filter_required', target_date: targetDate, page_url: location.href, title, body_sample: text.slice(0, 500), error: 'date_toggle_not_found' };
  }
  const currentRangeBefore = norm(dateToggle.innerText || dateToggle.textContent || '');
  if (!isTargetSingleDayRange(currentRangeBefore)) {
    dateToggle.click();
    await sleep(600);
    const months = () => Array.from(doc.querySelectorAll('.calendar_lypop .DayPicker-Month'));
    const centerMonth = () => months()[1] || months()[0] || null;
    const centerCaptionText = () => norm(centerMonth()?.querySelector('.DayPicker-Caption')?.textContent);
    const findMonth = () => centerCaptionText().includes(targetMonthText) ? centerMonth() : null;
    const captionYm = (text) => {
      const m = norm(text).match(/(\d{4})\.\s*(\d{1,2})\./);
      return m ? Number(m[1]) * 12 + Number(m[2]) : null;
    };
    const targetYm = targetParts[0] * 12 + targetParts[1];
    let month = findMonth();
    for (let i = 0; !month && i < 12; i += 1) {
      const centerYm = captionYm(centerCaptionText());
      const navSelector = targetYm < centerYm ? '[data-test-id="DateCommonNavBarM_click_prev-month"],.DayPicker-NavButton--prev' : targetYm > centerYm ? '[data-test-id="DateCommonNavBarM_click_next-month"],.DayPicker-NavButton--next' : null;
      if (!navSelector) break;
      const nav = doc.querySelector(navSelector);
      if (!nav) break;
      nav.click();
      await sleep(450);
      month = findMonth();
    }
    if (!month) {
      const captions = Array.from(doc.querySelectorAll('.calendar_lypop .DayPicker-Caption')).map((el) => norm(el.textContent));
      return { ok: false, human_action_required: true, human_action_reason: 'date_filter_required', target_date: targetDate, captions, page_url: location.href, title, body_sample: text.slice(0, 500), error: 'target_month_not_found' };
    }
    const dayCell = Array.from(month.querySelectorAll('.DayPicker-Day.rdp-day:not(.DayPicker-Day--outside)')).find((td) => norm(td.textContent) === targetDayText);
    if (!dayCell) {
      return { ok: false, human_action_required: true, human_action_reason: 'date_filter_required', target_date: targetDate, page_url: location.href, title, body_sample: text.slice(0, 500), error: 'target_day_not_found' };
    }
    dayCell.click();
    await sleep(250);
    // SmartStore date range picker treats the first click as range start; click again to lock a single-day range.
    dayCell.click();
    await sleep(500);
    const applyButton = Array.from(doc.querySelectorAll('.calendar_lypop button,.calendar_lypop a,[role="button"]')).find((el) => /적용|확인|apply|confirm|complate|complete/i.test(norm(el.innerText || el.textContent || el.value) + ' ' + String(el.className || '') + ' ' + String(el.getAttribute('data-test-id') || '')));
    if (!applyButton) {
      return { ok: false, human_action_required: true, human_action_reason: 'date_filter_required', target_date: targetDate, page_url: location.href, title, body_sample: text.slice(0, 500), error: 'date_apply_button_not_found' };
    }
    applyButton.click();
    await sleep(3000);
  }
  const currentRange = norm(doc.querySelector('.date_select .btn.select_data,[data-test-id="DateRangeFixedArea_click_toggle"]')?.innerText || '');
  if (!isTargetSingleDayRange(currentRange)) {
    return { ok: false, human_action_required: true, human_action_reason: 'date_filter_required', target_date: targetDate, current_range: currentRange, page_url: location.href, title, body_sample: text.slice(0, 500), error: 'target_single_day_not_applied' };
  }
  // 화면 표는 필터/페이지 크기에 따라 누락될 수 있으므로, 전체 데이터가 내려오는 엑셀 다운로드를 우선 사용한다.
  const clicked = clickByText(/엑셀|Excel|다운로드|download|btn_download|xlsx/i);
  await sleep(1500);
  return { ok: clicked, clicked, target_date: targetDate, current_range: currentRange, human_action_required: false, page_url: location.href, title, body_sample: text.slice(0, 500), error: clicked ? null : 'excel_download_button_not_found', via: 'smartstore_purchase_keyword_excel_cdp' };
})()
"@
	$evaluated = @(Invoke-CdpEvaluate -port $port -expression $expression) | Select-Object -Last 1
	Write-Output -NoEnumerate $evaluated
}

function Wait-StoreVisitFileButton([int]$port, [int]$TimeoutSec = 600) {
	$expression = @'
(async () => {
  const frame = document.querySelector("iframe#mg-iframe") || document.querySelector("iframe#__delegate") || document.querySelector("iframe[src*='store-analytics/visit']");
  let doc = document;
  try { if (frame && frame.contentDocument && frame.contentDocument.body) doc = frame.contentDocument; } catch (e) {}
  const win = doc.defaultView || window;
  const compact = (v) => String(v || "").replace(/\s+/g, "");
  const shown = (el) => { if (!el || el.disabled) return false; const s = win.getComputedStyle(el); const r = el.getBoundingClientRect(); return s.display !== "none" && s.visibility !== "hidden" && r.width > 1 && r.height > 1; };
  const ctl = Array.from(doc.querySelectorAll("button,a,[role='button']")).filter(shown);
  const ready = ctl.find((el) => ["파일다운로드", "엑셀다운로드"].includes(compact(el.innerText || el.textContent)));
  if (ready) { ready.click(); return { clicked: true, label: compact(ready.innerText || ready.textContent) }; }
  const generating = ctl.some((el) => /생성중|작업취소/.test(compact(el.innerText || el.textContent)));
  const remake = ctl.some((el) => compact(el.innerText || el.textContent) === "엑셀만들기");
  return { clicked: false, generating, remake };
})()
'@
	$deadline = (Get-Date).AddSeconds($TimeoutSec)
	$last = $null
	$lastActivate = [DateTime]::MinValue
	while ((Get-Date) -lt $deadline) {
		if (((Get-Date) - $lastActivate).TotalSeconds -ge 15) {
			Invoke-StoreVisitTabActivate -port $port
			$lastActivate = Get-Date
		}
		try { $last = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 20000) | Select-Object -Last 1 } catch { $last = $null }
		if ($last -and (Get-MetricValue $last "clicked") -eq $true) { return $last }
		if ($last -and (Get-MetricValue $last "remake") -eq $true -and (Get-MetricValue $last "generating") -ne $true) { throw "store_visit_excel_generation_stopped" }
		Start-Sleep -Seconds 5
	}
	throw "store_visit_excel_generation_timeout"
}

function Wait-StoreVisitDownload([DateTime]$After, [int]$TimeoutSec = 90) {
	$downloads = Get-DownloadsDirectory
	$deadline = (Get-Date).AddSeconds($TimeoutSec)
	while ((Get-Date) -lt $deadline) {
		$files = @(Get-ChildItem -LiteralPath $downloads -File -ErrorAction SilentlyContinue |
			Where-Object {
				$_.LastWriteTime -ge $After.AddSeconds(-2) -and
				$_.Name -notmatch "\.crdownload$|\.tmp$" -and
				($_.Extension -match "\.xlsx|\.xls")
			} |
			Sort-Object LastWriteTime -Descending)
		$visit = @($files | Where-Object { $_.Name -match "^visit_.*\.xlsx$" })
		if ($visit.Count -gt 0) { return $visit[0].FullName }
		if ($files.Count -gt 0) { return $files[0].FullName }
		Start-Sleep -Seconds 2
	}
	throw "store_visit_download_timeout"
}

function Submit-StoreVisitUpload([string]$ApiBaseUrl, [string]$BearerToken, [string]$FilePath, [string]$DateFrom, [string]$DateTo) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($FilePath)) { throw "upload_required_args_missing" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$uri = $ApiBaseUrl.TrimEnd("/") + "/store-visit/path/upload?source=smartstore_cdp&query_basis=count&analysis_basis=path&expected_date_from=" + $DateFrom + "&expected_date_to=" + $DateTo
	try {
		return Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Form @{ file = Get-Item -LiteralPath $FilePath } -TimeoutSec 180
	} catch {
		$detail = ""
		try { $detail = [string]$_.ErrorDetails.Message } catch {}
		if ([string]::IsNullOrWhiteSpace($detail)) { try { $detail = [string]$_.Exception.Message } catch {} }
		throw ("store_visit_upload_failed: " + $detail)
	}
}

function Wait-PurchaseKeywordDownload([DateTime]$After, [int]$TimeoutSec = 90) {
	$downloads = Get-DownloadsDirectory
	$deadline = (Get-Date).AddSeconds($TimeoutSec)
	while ((Get-Date) -lt $deadline) {
		$files = @(Get-ChildItem -LiteralPath $downloads -File -ErrorAction SilentlyContinue |
			Where-Object {
				$_.LastWriteTime -ge $After.AddSeconds(-2) -and
				$_.Name -notmatch "\.crdownload$|\.tmp$" -and
				($_.Extension -match "\.xlsx|\.xls|\.csv")
			} |
			Sort-Object LastWriteTime -Descending)
		if ($files.Count -gt 0) { return $files[0].FullName }
		Start-Sleep -Seconds 2
	}
	throw "purchase_keyword_download_timeout"
}

function Wait-ReviewExcelDownload([DateTime]$After, [int]$TimeoutSec = 30) {
	try {
		return Wait-PurchaseKeywordDownload -After $After -TimeoutSec $TimeoutSec
	} catch {
		throw "review_excel_download_timeout"
	}
}

function Wait-AdsSearchwordReportDownload([DateTime]$After, [int]$TimeoutSec = 90) {
	try {
		return Wait-PurchaseKeywordDownload -After $After -TimeoutSec $TimeoutSec
	} catch {
		throw "ads_searchword_report_download_timeout"
	}
}

function Wait-AdsCreativeReportDownload([DateTime]$After, [int]$TimeoutSec = 90) {
	try {
		return Wait-PurchaseKeywordDownload -After $After -TimeoutSec $TimeoutSec
	} catch {
		throw "ads_creative_report_download_timeout"
	}
}

function Wait-GfaPerformanceReportDownload([DateTime]$After, [int]$TimeoutSec = 120, [string]$ApiBaseUrl = "", [string]$JobId = "", [string]$BearerToken = "") {
	$downloads = Get-DownloadsDirectory
	$deadline = (Get-Date).AddSeconds($TimeoutSec)
	while ((Get-Date) -lt $deadline) {
		if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $JobId -BearerToken $BearerToken) { throw "user_cancelled" }
		$files = @(Get-ChildItem -LiteralPath $downloads -File -ErrorAction SilentlyContinue |
			Where-Object {
				$_.LastWriteTime -ge $After.AddSeconds(-2) -and
				$_.Name -notmatch "\.crdownload$|\.tmp$" -and
				(
					$_.Name -match "^ReportDownload_.*_PERFORMANCE_.*\.zip$" -or
					$_.Extension -match "\.zip|\.csv"
				)
			} |
			Sort-Object LastWriteTime -Descending)
		if ($files.Count -gt 0) { return $files[0].FullName }
		Start-Sleep -Seconds 2
	}
	throw "gfa_performance_report_download_timeout"
}

function Submit-PurchaseKeywordUpload([string]$ApiBaseUrl, [string]$BearerToken, [string]$FilePath, [string]$TargetDate) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($FilePath)) { throw "upload_required_args_missing" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$uri = $ApiBaseUrl.TrimEnd("/") + "/purchase/keywords/upload?target_date=" + [Uri]::EscapeDataString($TargetDate) + "&source=smartstore_cdp"
	try {
		return Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Form @{ file = Get-Item -LiteralPath $FilePath } -TimeoutSec 120
	} catch {
		$detail = ""
		try { $detail = [string]$_.ErrorDetails.Message } catch {}
		if ([string]::IsNullOrWhiteSpace($detail)) { try { $detail = [string]$_.Exception.Message } catch {} }
		throw ("purchase_keyword_upload_failed: " + $detail)
	}
}

function Submit-PurchaseSearchQueryUpload([string]$ApiBaseUrl, [string]$BearerToken, [string]$FilePath, [string]$DateFrom, [string]$DateTo, [string]$JobId = "", [ValidateSet("path", "product")][string]$Basis = "path") {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($FilePath)) { throw "upload_required_args_missing" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$uri = $ApiBaseUrl.TrimEnd("/") + "/purchase/keywords/query/upload?source=smartstore_query_cdp&expected_basis=" + $Basis + "&expected_date_from=" + [Uri]::EscapeDataString($DateFrom) + "&expected_date_to=" + [Uri]::EscapeDataString($DateTo)
	if (-not [string]::IsNullOrWhiteSpace($JobId)) { $uri += "&collector_job_id=" + [Uri]::EscapeDataString($JobId) }
	try {
		return Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Form @{ file = Get-Item -LiteralPath $FilePath } -TimeoutSec 180
	} catch {
		$detail = ""
		try { $detail = [string]$_.ErrorDetails.Message } catch {}
		if ([string]::IsNullOrWhiteSpace($detail)) { try { $detail = [string]$_.Exception.Message } catch {} }
		throw ("purchase_search_query_upload_failed: " + $detail)
	}
}

function Invoke-CoupangWingSalesDownload([int]$port, [string]$dateFrom, [string]$dateTo) {
	if ($dateFrom -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "coupang_date_from_invalid" }
	if ($dateTo -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "coupang_date_to_invalid" }
	if ($dateFrom -ne $dateTo) { throw "coupang_single_day_required" }
	$targetUrl = "https://wing.coupang.com/tenants/business-insight/sales-analysis?start_date=$dateFrom&end_date=$dateTo"
	$expression = @'
(async () => {
  const dateFrom = "__DATE_FROM__";
  const dateTo = "__DATE_TO__";
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const compact = (v) => String(v || "").replace(/\s+/g, "");
  const textOf = (el) => String((el && (el.innerText || el.textContent || el.value || el.getAttribute("aria-label"))) || "");
  const stageLog = [];
  const mark = (stage, extra = {}) => {
    stageLog.push(Object.assign({ stage, at: new Date().toISOString() }, extra));
  };
  const visible = (el) => {
    if (!el || el.disabled) return false;
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== "none" && s.visibility !== "hidden" && Number(s.opacity || 1) > 0.05 && r.width > 1 && r.height > 1;
  };
  const deepElements = (selector) => {
    const out = [];
    const seen = new Set();
    const add = (el) => {
      if (!el || seen.has(el)) return;
      seen.add(el);
      out.push(el);
    };
    const visitRoot = (root, depth = 0) => {
      if (!root || depth > 5) return;
      try { root.querySelectorAll(selector).forEach(add); } catch (e) {}
      try {
        root.querySelectorAll("*").forEach((el) => {
          if (el.shadowRoot) visitRoot(el.shadowRoot, depth + 1);
          if (el.tagName === "IFRAME") {
            try {
              const doc = el.contentDocument || el.contentWindow?.document;
              if (doc) visitRoot(doc, depth + 1);
            } catch (e) {}
          }
        });
      } catch (e) {}
    };
    visitRoot(document, 0);
    return out;
  };
  const firstDeep = (selector) => deepElements(selector).find(visible) || null;
  const controls = () => deepElements("button,a,[role='button'],input[type='button'],input[type='submit']").filter(visible);
  const clickables = () => deepElements("button,a,[role='button'],input[type='button'],input[type='submit'],div,li,span").filter(visible);
  const rectOf = (el) => {
    const r = el.getBoundingClientRect();
    return { x: r.x, y: r.y, w: r.width, h: r.height };
  };
  const describe = (el) => {
    if (!el) return null;
    const r = rectOf(el);
    return {
      tag: el.tagName || "",
      type: String(el.getAttribute?.("type") || "").slice(0, 40),
      role: String(el.getAttribute?.("role") || "").slice(0, 40),
      text: String(textOf(el) || "").replace(/\s+/g, " ").trim().slice(0, 120),
      cls: String(el.className || "").slice(0, 160),
      title: String(el.getAttribute?.("title") || "").slice(0, 80),
      rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.w), h: Math.round(r.h) },
    };
  };
  const elementAt = (x, y) => {
    try { return document.elementFromPoint(x, y); } catch (e) { return null; }
  };
  const unsafeLoginClickTarget = (el) => {
    if (!el) return false;
    const tag = String(el.tagName || "").toLowerCase();
    const type = String(el.getAttribute?.("type") || "").toLowerCase();
    const id = String(el.getAttribute?.("id") || "");
    const cls = String(el.className || "");
    if (tag === "input" && /^(button|submit)$/.test(type) && (id === "kc-login" || /cp-loginpage__form__submit/.test(cls))) return false;
    return tag === "textarea" || tag === "input" || type === "password" || type === "email" || el.isContentEditable;
  };
  const loginIdentity = (el) => compact([
    textOf(el),
    el?.id || "",
    el?.className || "",
    el?.getAttribute?.("name") || "",
    el?.getAttribute?.("value") || "",
    el?.getAttribute?.("aria-label") || "",
    el?.getAttribute?.("title") || "",
  ].join(" "));
  const findLoginButton = () => {
    const passwordInput = firstDeep("input[type='password'], input[autocomplete='current-password']");
    const pr = passwordInput && visible(passwordInput) ? passwordInput.getBoundingClientRect() : null;
    const pool = Array.from(new Set([
      ...deepElements("#kc-login, input#kc-login, .cp-loginpage__form__submit, form input[type='submit']").filter(visible),
      ...controls(),
      ...clickables(),
      ...deepElements("form button, form [role='button'], button[type='submit'], input[type='submit'], button,a,[role='button']").filter(visible),
    ]));
    const candidates = pool.filter((el) => {
      const tag = String(el.tagName || "").toLowerCase();
      const type = String(el.getAttribute?.("type") || "").toLowerCase();
      if (tag === "input" && !/button|submit/.test(type)) return false;
      if (tag === "textarea" || el.isContentEditable) return false;
      const r = el.getBoundingClientRect();
      if (r.width < 20 || r.height < 14 || r.width > Math.min(720, window.innerWidth * 0.95) || r.height > 180) return false;
      const hay = loginIdentity(el);
      return /로그인|login|signin|sign\s*in|kc-login|cp-loginpage__form__submit/i.test(hay);
    });
    candidates.sort((a, b) => {
      const ra = a.getBoundingClientRect();
      const rb = b.getBoundingClientRect();
      const score = (el, r) => {
        const tag = String(el.tagName || "").toLowerCase();
        const type = String(el.getAttribute?.("type") || "").toLowerCase();
        const txt = compact(textOf(el));
        const id = String(el.getAttribute?.("id") || "");
        const cls = String(el.className || "");
        let s = 0;
        if (id === "kc-login") s += 140;
        if (/cp-loginpage__form__submit/.test(cls)) s += 120;
        if (/^로그인$|^login$/i.test(txt)) s += 80;
        if (type === "submit" || tag === "button") s += 50;
        if (String(el.getAttribute?.("role") || "").toLowerCase() === "button") s += 35;
        if (pr && r.top >= pr.top - 8 && r.top <= pr.bottom + 140) s += 45;
        if (el.closest?.("form")) s += 20;
        s -= Math.min(30, (r.width * r.height) / 2500);
        return s;
      };
      return score(b, rb) - score(a, ra);
    });
    return { button: candidates[0] || null, candidates: candidates.slice(0, 8).map(describe), passwordRect: pr ? { x: Math.round(pr.x), y: Math.round(pr.y), w: Math.round(pr.width), h: Math.round(pr.height) } : null };
  };
  const waitForLoginButton = async () => {
    let last = findLoginButton();
    if (last.button) return { ...last, attempts: 1 };
    for (let i = 0; i < 12; i += 1) {
      await sleep(750);
      last = findLoginButton();
      if (last.button) {
        mark("coupang_login_button_wait_found", { attempts: i + 2, button: describe(last.button), passwordRect: last.passwordRect });
        return { ...last, attempts: i + 2 };
      }
    }
    mark("coupang_login_button_wait_timeout", { attempts: 13, candidates: last.candidates, passwordRect: last.passwordRect, viewport: { w: window.innerWidth, h: window.innerHeight } });
    return { ...last, attempts: 13 };
  };
  const trySubmitFilledLoginForm = async (loginSearch) => {
    const passwordInput = firstDeep("input[type='password'], input[autocomplete='current-password']");
    if (!passwordInput || !visible(passwordInput) || !String(passwordInput.value || "").trim()) return null;
    const userInput = deepElements("input").find((el) => {
      if (!visible(el) || el === passwordInput) return false;
      const type = String(el.getAttribute?.("type") || "").toLowerCase();
      const name = compact(String(el.getAttribute?.("name") || "") + " " + String(el.getAttribute?.("id") || "") + " " + String(el.getAttribute?.("autocomplete") || ""));
      return /^(|text|email|tel|search)$/.test(type) && /id|user|login|email|아이디/i.test(name + compact(String(el.getAttribute?.("placeholder") || ""))) && String(el.value || "").trim();
    });
    if (!userInput) return null;
    const form = passwordInput.closest?.("form") || userInput.closest?.("form") || null;
    const submitButton = loginSearch?.button || form?.querySelector?.("button[type='submit'],input[type='submit'],button,[role='button']");
    mark("coupang_login_auto_submit_attempt", { button: describe(submitButton), passwordRect: loginSearch?.passwordRect || null });
    try { passwordInput.focus(); } catch (e) {}
    try { passwordInput.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true })); } catch (e) {}
    try { passwordInput.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true })); } catch (e) {}
    try {
      if (form && typeof form.requestSubmit === "function") {
        if (submitButton && submitButton.tagName && /BUTTON|INPUT/i.test(submitButton.tagName)) form.requestSubmit(submitButton);
        else form.requestSubmit();
      }
    } catch (e) {}
    try { if (submitButton && typeof submitButton.click === "function") submitButton.click(); } catch (e) {}
    try { if (form) form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })); } catch (e) {}
    await sleep(2200);
    return fail({ human_action_required: true, human_action_reason: "login_auto_submitted_retry", error: "login_auto_submitted_retry", login_auto_submitted: true, login_click_required: false, login_click_source: "filled_form_auto_submit", stage_log: stageLog });
  };
  const fail = (extra) => Object.assign({ ok: false, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title || "", via: "coupang_wing_sales_excel_cdp" }, extra);
  const bodyText = String(document.body?.innerText || "");
  if (/xauth\.coupang\.com|로그인|아이디|비밀번호/i.test(location.href + " " + bodyText.slice(0, 800))) {
    const loginSearch = await waitForLoginButton();
    const autoSubmitResult = loginSearch.button ? null : await trySubmitFilledLoginForm(loginSearch);
    if (autoSubmitResult) return autoSubmitResult;
    const loginButton = loginSearch.button;
    if (loginButton && visible(loginButton)) {
      try { loginButton.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
      await sleep(250);
      const r = loginButton.getBoundingClientRect();
      const x = Math.max(1, Math.min(window.innerWidth - 1, r.left + r.width / 2));
      const y = Math.max(1, Math.min(window.innerHeight - 1, r.top + r.height / 2));
      const hit = elementAt(x, y);
      mark("coupang_login_trusted_click_required", { x: Math.round(x), y: Math.round(y), source: "login_candidate", button: describe(loginButton), hit: describe(hit), candidates: loginSearch.candidates });
      return fail({ human_action_required: true, human_action_reason: "coupang_login_trusted_click_required", error: "coupang_login_trusted_click_required", login_click_required: true, login_click_x: x, login_click_y: y, login_click_source: "login_candidate", login_click_target: describe(loginButton), login_click_hit: describe(hit), stage_log: stageLog });
    }
    if (/xauth\.coupang\.com|판매자\s*로그인|Sign\s*in\s*to\s*seller/i.test(location.href + " " + bodyText.slice(0, 1200))) {
      mark("coupang_login_button_not_found", { source: "dom_required_no_blind_fallback", waitAttempts: loginSearch.attempts, candidates: loginSearch.candidates, passwordRect: loginSearch.passwordRect, viewport: { w: window.innerWidth, h: window.innerHeight } });
      return fail({ human_action_required: true, human_action_reason: "coupang_login_button_not_found", error: "coupang_login_button_not_found", login_click_required: false, login_click_source: "dom_required_no_blind_fallback", login_button_wait_attempts: loginSearch.attempts, stage_log: stageLog });
    }
    return fail({ human_action_required: true, human_action_reason: "login_required", error: "login_required" });
  }
  for (let i = 0; i < 20; i += 1) {
    if (/옵션목록|판매분석|엑셀\s*다운로드|상품별\s*판매/i.test(String(document.body?.innerText || ""))) break;
    await sleep(1000);
  }
  const disableStaleOverlays = () => {
    // Coupang leaves a transparent dropdown overlay behind in some sessions; it blocks real clicks.
    document.querySelectorAll("._overlay_1lrpb_1").forEach((el) => {
      try { el.style.pointerEvents = "none"; } catch (e) {}
    });
  };
  const click = async (el) => {
    try { el.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
    await sleep(250);
    disableStaleOverlays();
    try { el.dispatchEvent(new MouseEvent("mouseover", { bubbles: true })); } catch (e) {}
    try { el.dispatchEvent(new MouseEvent("mouseenter", { bubbles: true })); } catch (e) {}
    try { el.dispatchEvent(new PointerEvent("pointerover", { bubbles: true, pointerType: "mouse", isPrimary: true })); } catch (e) {}
    try { el.dispatchEvent(new PointerEvent("pointerenter", { bubbles: true, pointerType: "mouse", isPrimary: true })); } catch (e) {}
    try { el.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerType: "mouse", isPrimary: true, button: 0 })); } catch (e) {}
    try { el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true })); } catch (e) {}
    try { el.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, pointerType: "mouse", isPrimary: true, button: 0 })); } catch (e) {}
    try { el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true })); } catch (e) {}
    el.click();
    await sleep(700);
  };
  const findByText = (regex) => controls().find((el) => regex.test(compact(textOf(el))));
  const looksLikeCoupangOptionExcelButton = (el) => {
    const txt = compact(textOf(el));
    const r = rectOf(el);
    const hay = txt + " " + compact(String(el.className || "")) + " " + compact(String(el.getAttribute?.("title") || ""));
    if (txt !== "엑셀다운로드" && !/excel/i.test(hay)) return false;
    if (/모바일앱|Android|iOS/i.test(txt + " " + hay)) return false;
    if (r.x < 200 || r.w < 10 || r.w > 240 || r.h < 10 || r.h > 90) return false;
    const sectionText = compact(String(el.closest?.("div[class*='content-area'], div[class*='main'], section")?.innerText || ""));
    return /옵션목록|판매된옵션|매출높은순/.test(sectionText);
  };
  const excelIcon = Array.from(document.querySelectorAll("[title='excel'], [aria-label*='excel' i], [class*='excel' i]")).find(visible);
  const findExcelDownload = () => {
    let candidates = clickables().filter(looksLikeCoupangOptionExcelButton);
    if (candidates.length === 0) {
      const icon = Array.from(document.querySelectorAll("[title='excel'], [aria-label*='excel' i], [class*='excel' i]")).find(visible);
      if (icon) {
        for (let cur = icon; cur; cur = cur.parentElement) {
          if (looksLikeCoupangOptionExcelButton(cur)) {
            candidates.push(cur);
            break;
          }
        }
      }
    }
    candidates = Array.from(new Set(candidates));
    candidates.sort((a, b) => {
      const ca = String(a.className || "");
      const cb = String(b.className || "");
      const aContainer = /_container_/.test(ca) && !/_wrapper_/.test(ca) ? 1 : 0;
      const bContainer = /_container_/.test(cb) && !/_wrapper_/.test(cb) ? 1 : 0;
      if (aContainer !== bContainer) return bContainer - aContainer;
      const ra = rectOf(a);
      const rb = rectOf(b);
      return (ra.w * ra.h) - (rb.w * rb.h);
    });
    return candidates[0] || null;
  };
  const findProductSales = () => clickables()
    .filter((el) => {
      if (compact(textOf(el)) !== "상품별판매") return false;
      const r = rectOf(el);
      return r.w >= 60 && r.w <= 220 && r.h >= 28 && r.h <= 80;
    })
    .sort((a, b) => {
      const ra = rectOf(a);
      const rb = rectOf(b);
      return (rb.w * rb.h) - (ra.w * ra.h);
    })[0];
  let download = null;
  for (let i = 0; i < 20; i += 1) {
    disableStaleOverlays();
    download = findExcelDownload();
    if (download) {
      mark("coupang_excel_button_ready", { button: describe(download), attempt: i + 1 });
      break;
    }
    await sleep(500);
  }
  if (!download) return fail({ error: "coupang_excel_download_button_not_found", sample: bodyText.slice(0, 500), stage_log: stageLog });
  let productSales = null;
  for (let attempt = 1; attempt <= 3; attempt += 1) {
    disableStaleOverlays();
    await click(download);
    for (let wait = 1; wait <= 10; wait += 1) {
      await sleep(500);
      disableStaleOverlays();
      productSales = findProductSales();
      if (productSales) break;
    }
    mark(productSales ? "coupang_product_sales_menu_found" : "coupang_product_sales_menu_not_found", {
      attempt,
      button: describe(download),
      productSales: describe(productSales),
      bodySample: String(document.body?.innerText || "").slice(0, 500),
    });
    if (productSales) break;
  }
  if (!productSales) return fail({ error: "coupang_product_sales_menu_not_found", stage_log: stageLog, body_sample: String(document.body?.innerText || "").slice(0, 900) });
  if (productSales) {
    await click(productSales);
    await sleep(2000);
    mark("coupang_product_sales_clicked");
  }
  return { ok: true, clicked: true, product_sales_clicked: true, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title || "", via: "coupang_wing_sales_excel_cdp" };
})()
'@
	$expression = $expression.Replace("__DATE_FROM__", $dateFrom).Replace("__DATE_TO__", $dateTo)
	$page = Ensure-CdpPageTarget -port $port -startUrl $targetUrl
	$evaluated = @(Invoke-CdpEvaluateOnPage -Page $page -expression $expression -timeoutMs 60000) | Select-Object -Last 1
	Write-Output -NoEnumerate $evaluated
}

function Invoke-TogleProductStatsDownload([int]$port, [string]$dateFrom, [string]$dateTo) {
	if ($dateFrom -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "togle_date_from_invalid" }
	if ($dateTo -notmatch '^\d{4}-\d{2}-\d{2}$') { throw "togle_date_to_invalid" }
	$targetUrl = "https://www.togle.io/app/orders/process/sent"
	$expression = @'
(async () => {
  const dateFrom = "__DATE_FROM__";
  const dateTo = "__DATE_TO__";
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const compact = (v) => String(v || "").replace(/\s+/g, "");
  const textOf = (el) => String((el && (el.innerText || el.textContent || el.value || el.getAttribute("aria-label"))) || "");
  const visible = (el) => {
    if (!el || el.disabled) return false;
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== "none" && s.visibility !== "hidden" && Number(s.opacity || 1) > 0.05 && r.width > 1 && r.height > 1;
  };
  const controls = () => Array.from(document.querySelectorAll("button,a,[role='button'],input[type='button'],input[type='submit'],label")).filter(visible);
  const fail = (extra) => Object.assign({ ok: false, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title || "", via: "togle_sent_orders_excel_cdp" }, extra);
  let bodyText = String(document.body?.innerText || "");
  for (let i = 0; i < 20; i += 1) {
    const currentText = String(document.body?.innerText || "");
    const hasPasswordNow = Array.from(document.querySelectorAll("input[type='password'], input[autocomplete='current-password']")).some(visible);
    if (/\/login|아이디|비밀번호|로그인|password|sign\s*in|발송완료|출고내역서|엑셀\s*다운로드/i.test(location.href + " " + currentText.slice(0, 1600)) || hasPasswordNow) {
      bodyText = currentText;
      break;
    }
    await sleep(1000);
    bodyText = currentText;
  }
  const hasVisiblePasswordInput = Array.from(document.querySelectorAll("input[type='password'], input[autocomplete='current-password']")).some(visible);
  const loginPageLike = /\/login|아이디|비밀번호|로그인|password|sign\s*in/i.test(location.href + " " + bodyText.slice(0, 1200)) || hasVisiblePasswordInput;
  if (loginPageLike) {
    const loginButton = controls().find((el) => /로그인|login/i.test(compact(textOf(el))))
      || Array.from(document.querySelectorAll("button[type='submit'],input[type='submit'],button,a,[role='button']")).filter(visible).find((el) => /로그인|login|signin|sign\s*in/i.test(compact(textOf(el)) + " " + String(el.getAttribute("aria-label") || "")))
      || Array.from(document.querySelectorAll("button[type='submit'],input[type='submit']")).filter(visible)[0];
    if (loginButton && visible(loginButton)) {
      try { loginButton.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
      await sleep(250);
      const r = loginButton.getBoundingClientRect();
      return fail({
        human_action_required: true,
        human_action_reason: "login_required",
        error: "togle_login_trusted_click_required",
        login_click_required: true,
        login_click_x: Math.round(r.left + r.width / 2),
        login_click_y: Math.round(r.top + r.height / 2),
        login_click_source: "login_button"
      });
    }
    return fail({ human_action_required: true, human_action_reason: "login_required", error: "togle_login_button_not_found" });
  }
  if (/\/login|아이디|비밀번호|로그인/i.test(location.href + " " + bodyText.slice(0, 800))) {
    return fail({ human_action_required: true, human_action_reason: "login_required", error: "login_required" });
  }
  for (let i = 0; i < 20; i += 1) {
    if (/발송완료|출고내역서|엑셀\s*다운로드/i.test(String(document.body?.innerText || ""))) break;
    await sleep(1000);
  }
  const click = async (el) => {
    try { el.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
    await sleep(150);
    try { el.dispatchEvent(new MouseEvent("mouseover", { bubbles: true })); } catch (e) {}
    try { el.dispatchEvent(new MouseEvent("mouseenter", { bubbles: true })); } catch (e) {}
    try { el.dispatchEvent(new PointerEvent("pointerover", { bubbles: true, pointerType: "mouse", isPrimary: true })); } catch (e) {}
    try { el.dispatchEvent(new PointerEvent("pointerenter", { bubbles: true, pointerType: "mouse", isPrimary: true })); } catch (e) {}
    try { el.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerType: "mouse", isPrimary: true, button: 0 })); } catch (e) {}
    try { el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true })); } catch (e) {}
    try { el.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, pointerType: "mouse", isPrimary: true, button: 0 })); } catch (e) {}
    try { el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true })); } catch (e) {}
    el.click();
    await sleep(700);
  };
  const findText = (regex) => controls().find((el) => regex.test(compact(textOf(el))));
  const dateRangeLabel = () => {
    const now = new Date();
    const fmt = (d) => {
      const z = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
      return z.toISOString().slice(0, 10);
    };
    const yesterday = new Date(now.getTime() - 24 * 60 * 60 * 1000);
    if (dateFrom === dateTo && dateFrom === fmt(now)) return /오늘/;
    if (dateFrom === dateTo && dateFrom === fmt(yesterday)) return /어제/;
    return null;
  };
  const preInputs = Array.from(document.querySelectorAll("input")).filter(visible);
  const basisInput = preInputs.find((el) => /오늘\s*기준|변경\s*시\s*클릭|\d{4}-\d{2}-\d{2}/i.test(String(el.value || el.placeholder || "")));
  const rangeValue = dateFrom + " ~ " + dateTo;
  const basisText = String((basisInput && (basisInput.value || basisInput.placeholder)) || "");
  const shortcutApplied = (() => {
    const shortcut = dateRangeLabel();
    return shortcut ? shortcut.test(compact(basisText)) : false;
  })();
  const requestedRangeKey = dateFrom + "~" + dateTo;
  const dateStepDoneForRequestedRange = window.__erp2TogleDateStep === "done" && window.__erp2TogleDateRangeKey === requestedRangeKey;
  if (window.__erp2TogleDateRangeKey && window.__erp2TogleDateRangeKey !== requestedRangeKey) {
    window.__erp2TogleDateStep = "";
  }
  window.__erp2TogleDateRangeKey = requestedRangeKey;
  const dateAlreadyApplied = dateStepDoneForRequestedRange || shortcutApplied || new RegExp(dateFrom.replace(/-/g, "[-/.]") + ".*" + dateTo.replace(/-/g, "[-/.]")).test(String(document.body?.innerText || ""));
  const dateControl = basisInput
    || findText(/오늘기준|변경시클릭|\d{4}-\d{2}-\d{2}/)
    || Array.from(document.querySelectorAll("button,a,[role='button'],div,span,input")).filter(visible).find((el) => /오늘\s*기준|변경\s*시\s*클릭|\d{4}-\d{2}-\d{2}/i.test(textOf(el) + " " + String(el.value || el.placeholder || "")));
  const clearTogleShipmentDateRange = async () => {
    const roots = Array.from(document.querySelectorAll(".mdrp-root")).filter(visible);
    const nonOrderRoots = roots.filter((root) => !/주문일/i.test(textOf(root)));
    let cleared = false;
    for (const root of nonOrderRoots) {
      const rootText = textOf(root) + " " + Array.from(root.querySelectorAll("input")).map((el) => String(el.value || el.placeholder || "")).join(" ");
      if (!/출력일|발송일|오늘\s*기준|변경\s*시\s*클릭|\d{4}-\d{2}-\d{2}/i.test(rootText)) continue;
      const pickerVm = root.__vue__;
      const filterVm = pickerVm && pickerVm.$parent && pickerVm.$parent.$parent;
      const gridVm = filterVm && filterVm.$parent;
      if (filterVm && typeof filterVm.onDateUpdated === "function") {
        try {
          filterVm.onDateUpdated([null, null]);
          cleared = true;
        } catch (e) {}
      }
      const clearButton = Array.from(root.querySelectorAll("button,a,[role='button'],i,span,div"))
        .filter(visible)
        .find((el) => /close|clear|삭제|초기화|cancel|times|x/i.test(textOf(el) + " " + String(el.className || "") + " " + String(el.getAttribute?.("aria-label") || "")));
      if (clearButton) {
        try { clearButton.click(); cleared = true; } catch (e) {}
      }
      if (gridVm && typeof gridVm._onSearch === "function") {
        try { gridVm._onSearch(); } catch (e) {}
      }
    }
    if (cleared) await sleep(700);
    return cleared;
  };
  const applyTogleOrderDateRange = async () => {
    const roots = Array.from(document.querySelectorAll(".mdrp-root")).filter(visible);
    const orderDateRoot = roots.find((root) => /주문일/i.test(textOf(root))) || roots[0];
    const pickerVm = orderDateRoot && orderDateRoot.__vue__;
    const filterVm = pickerVm && pickerVm.$parent && pickerVm.$parent.$parent;
    const gridVm = filterVm && filterVm.$parent;
    if (!filterVm || typeof filterVm.onDateUpdated !== "function") {
      return { ok: false, error: "togle_order_date_filter_vm_not_found" };
    }
    try {
      filterVm.onDateUpdated([dateFrom, dateTo]);
    } catch (e) {
      return { ok: false, error: "togle_order_date_update_failed", detail: String(e && (e.message || e)) };
    }
    await sleep(300);
    const filterApplied = String(filterVm.startDate || "") === dateFrom && String(filterVm.endDate || "") === dateTo;
    if (!filterApplied) {
      return { ok: false, error: "togle_order_date_filter_not_applied", startDate: String(filterVm.startDate || ""), endDate: String(filterVm.endDate || "") };
    }
    if (gridVm && typeof gridVm._onSearch === "function") {
      try { gridVm._onSearch(); } catch (e) { return { ok: false, error: "togle_order_date_search_failed", detail: String(e && (e.message || e)) }; }
      await sleep(1800);
    } else {
      const searchButton = findText(/조회|검색/);
      if (searchButton) await click(searchButton);
    }
    const href = String(location.href || "");
    const compactBody = compact(String(document.body?.innerText || ""));
    const visibleApplied = new RegExp(dateFrom.replace(/-/g, "[-/.]") + ".*" + dateTo.replace(/-/g, "[-/.]")).test(compactBody);
    const queryApplied = href.includes(dateFrom) || href.includes(dateFrom.replace(/-/g, "%2D")) || href.includes((dateFrom + "T").replace(/-/g, "%2D"));
    window.__erp2TogleDateStep = "done";
    return { ok: true, filterApplied, visibleApplied, queryApplied, startDate: String(filterVm.startDate || ""), endDate: String(filterVm.endDate || ""), href };
  };
  let dateRangeApplied = dateAlreadyApplied;
  let dateApplyResult = null;
  const shipmentDateCleared = await clearTogleShipmentDateRange();
  if (shipmentDateCleared) {
    window.__erp2TogleDateStep = "";
    dateRangeApplied = false;
  }
  if (!dateRangeApplied) {
    dateApplyResult = await applyTogleOrderDateRange();
    if (dateApplyResult.ok) dateRangeApplied = true;
  }
  if (!dateRangeApplied) {
    const calendarOpen = /월\s*2026|2026|오늘|최근일주일|최근2개월|이번달/i.test(String(document.body?.innerText || ""));
    const findCalendarDay = (iso) => {
      const parts = iso.split("-").map((v) => Number(v));
      const month = parts[1];
      const day = String(parts[2]);
      const candidates = Array.from(document.querySelectorAll("button,a,[role='button'],td,div,span"))
        .filter(visible)
        .filter((el) => compact(textOf(el)) === day)
        .map((el) => ({ el, rect: el.getBoundingClientRect() }))
        .filter((x) => x.rect.width > 4 && x.rect.height > 4 && x.rect.top > 150)
        .sort((a, b) => a.rect.left - b.rect.left);
      if (candidates.length <= 0) return null;
      const nowMonth = new Date().getMonth() + 1;
      if (month === nowMonth) return candidates[0].el;
      if (month === ((nowMonth % 12) + 1)) return candidates[candidates.length - 1].el;
      return candidates[0].el;
    };
    if (calendarOpen) {
      const shortcut = dateRangeLabel();
      if (shortcut) {
        const quick = Array.from(document.querySelectorAll("button,a,[role='button'],td,div,span"))
          .filter(visible)
          .find((el) => shortcut.test(compact(textOf(el))) && el.getBoundingClientRect().top > 150);
        if (quick) {
          try { quick.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
          await sleep(150);
          const r = quick.getBoundingClientRect();
          window.__erp2TogleDateStep = "done";
          return fail({ human_action_required: true, human_action_reason: "togle_date_quick_click_required", error: "togle_date_quick_click_required", date_click_required: true, date_click_x: Math.round(r.left + r.width / 2), date_click_y: Math.round(r.top + r.height / 2), date_click_source: "date_quick" });
        }
      }
      if (dateFrom === dateTo) {
        const dayEl = findCalendarDay(dateFrom);
        if (dayEl) {
          try { dayEl.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
          await sleep(150);
          const r = dayEl.getBoundingClientRect();
          window.__erp2TogleDateStep = "done";
          return fail({ human_action_required: true, human_action_reason: "togle_date_same_day_double_click_required", error: "togle_date_same_day_double_click_required", date_click_required: true, date_click_double: true, date_click_x: Math.round(r.left + r.width / 2), date_click_y: Math.round(r.top + r.height / 2), date_click_source: "date_same_day" });
        }
      }
      const step = window.__erp2TogleDateStep === "start_done" ? "end" : "start";
      const targetIso = step === "start" ? dateFrom : dateTo;
      const dayEl = findCalendarDay(targetIso);
      if (dayEl) {
        try { dayEl.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
        await sleep(150);
        const r = dayEl.getBoundingClientRect();
        window.__erp2TogleDateStep = step === "start" ? "start_done" : "done";
        return fail({ human_action_required: true, human_action_reason: "togle_date_cell_click_required", error: "togle_date_cell_click_required", date_click_required: true, date_click_x: Math.round(r.left + r.width / 2), date_click_y: Math.round(r.top + r.height / 2), date_click_source: "date_" + step });
      }
    }
    if (!calendarOpen && dateControl) {
      try { dateControl.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
      await sleep(150);
      const r = dateControl.getBoundingClientRect();
      return fail({ human_action_required: true, human_action_reason: "togle_date_control_click_required", error: "togle_date_control_click_required", date_click_required: true, date_click_x: Math.round(r.left + r.width / 2), date_click_y: Math.round(r.top + r.height / 2), date_click_source: "date_control" });
    }
  }
  const inputs = Array.from(document.querySelectorAll("input")).filter(visible);
  const dateInputs = inputs.filter((el) => /date|날짜|기간|시작|종료|일시/i.test(String(el.type + " " + el.placeholder + " " + el.className + " " + el.value)));
  if (!dateRangeApplied) {
    const targetDateInput = basisInput || dateInputs.find((el) => /오늘\s*기준|변경\s*시\s*클릭/i.test(String(el.value || el.placeholder || ""))) || dateInputs[0];
    if (targetDateInput) {
      targetDateInput.focus();
      const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
      if (nativeSetter) nativeSetter.call(targetDateInput, rangeValue);
      else targetDateInput.value = rangeValue;
      targetDateInput.dispatchEvent(new Event("input", { bubbles: true }));
      targetDateInput.dispatchEvent(new Event("change", { bubbles: true }));
      targetDateInput.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, key: "Enter", code: "Enter" }));
      await sleep(700);
    }
  }
  // 0건은 조회 응답(order-search, order-search/count)이 대상 날짜로 정상 도착하고, 건수·빈 목록 안내·주문일 필터가 모두 일치할 때만 인정한다.
  // 하나라도 확인되지 않으면 "unconfirmed"로 두고 기존 다운로드 흐름을 그대로 탄다.
  const findOrderGrid = () => {
    const roots0 = Array.from(document.querySelectorAll(".mdrp-root")).filter(visible);
    const orderRoot0 = roots0.find((root) => /주문일/i.test(textOf(root))) || null;
    const filterVm0 = orderRoot0 && orderRoot0.__vue__ && orderRoot0.__vue__.$parent && orderRoot0.__vue__.$parent.$parent;
    const gridVm0 = filterVm0 && filterVm0.$parent;
    return { filterVm: filterVm0 || null, gridVm: gridVm0 || null };
  };
  const searchRequests = [];
  const originalXhrOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    const u = String(url || "");
    const path = u.split("?")[0];
    if (/\/order\/order-search(\/count)?$/.test(path)) {
      const rec = { count: /\/count$/.test(path), hasDate: u.includes(dateFrom), status: null, done: false };
      searchRequests.push(rec);
      this.addEventListener("loadend", () => { rec.done = true; rec.status = this.status; });
    }
    return originalXhrOpen.call(this, method, url, ...rest);
  };
  let searchCheck = { state: "unconfirmed", reason: "not_started" };
  try {
    const g0 = findOrderGrid().gridVm;
    const gridEl = g0 && g0.$el;
    const search = controls().find((el) => /^(검색|조회)$/.test(compact(textOf(el))) && !!gridEl && gridEl.contains(el)) || null;
    let searchTrigger = "none";
    if (search) {
      await click(search);
      searchTrigger = "grid_search_button";
      await sleep(1500);
    }
    if (!searchRequests.some((r) => r.hasDate) && g0 && typeof g0._onSearch === "function") {
      try { g0._onSearch(); searchTrigger = search ? "grid_search_button+grid_on_search" : "grid_on_search"; } catch (e) {}
      await sleep(1500);
    }
    const settled = () => {
      const dated = searchRequests.filter((r) => r.hasDate);
      return dated.some((r) => !r.count) && dated.some((r) => r.count) && dated.every((r) => r.done);
    };
    for (let i = 0; i < 40 && !settled(); i += 1) await sleep(500);
    await sleep(600);
    const { filterVm: fvm, gridVm: gvm } = findOrderGrid();
    const dated = searchRequests.filter((r) => r.hasDate);
    if (!settled()) {
      searchCheck = { state: "unconfirmed", reason: dated.length ? "search_response_pending" : "search_request_not_observed", requests: searchRequests.length };
    } else if (!dated.every((r) => r.status === 200)) {
      searchCheck = { state: "unconfirmed", reason: "search_response_not_ok", statuses: dated.map((r) => r.status) };
    } else if (!gvm || typeof gvm.totalRow !== "number") {
      searchCheck = { state: "unconfirmed", reason: "grid_total_row_unavailable" };
    } else {
      const readings = [];
      for (let i = 0; i < 3; i += 1) { readings.push(Number(gvm.totalRow)); if (i < 2) await sleep(400); }
      const filterMatches = !!fvm && String(fvm.startDate || "") === dateFrom && String(fvm.endDate || "") === dateTo;
      const emptyNotice = Array.from(document.querySelectorAll(".ag-overlay-no-rows-wrapper")).filter(visible).some((el) => /주문\s*목록이\s*없습니다/.test(textOf(el)));
      const renderedRows = document.querySelectorAll(".ag-center-cols-container .ag-row").length;
      const stable = readings.every((v) => v === readings[0]);
      const base = { total_row: readings[0], stable, filter_matches: filterMatches, empty_notice: emptyNotice, rendered_rows: renderedRows };
      if (!stable) searchCheck = { state: "unconfirmed", reason: "total_row_unstable", ...base };
      else if (!filterMatches) searchCheck = { state: "unconfirmed", reason: "order_date_filter_mismatch", ...base };
      else if (readings[0] > 0) searchCheck = { state: "has_data", ...base };
      else if (readings[0] === 0 && emptyNotice && renderedRows === 0) searchCheck = { state: "no_data", ...base };
      else searchCheck = { state: "unconfirmed", reason: "empty_evidence_incomplete", ...base };
    }
    searchCheck.search_trigger = searchTrigger;
  } finally {
    XMLHttpRequest.prototype.open = originalXhrOpen;
  }
  if (searchCheck.state === "no_data") {
    return { ok: true, clicked: false, search_no_data: true, search_total_row: 0, search_check: searchCheck, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title || "", via: "togle_sent_orders_excel_cdp" };
  }
  const download = findText(/엑셀다운로드|다운로드/);
  if (!download) return fail({ error: "togle_excel_download_button_not_found", search_check: searchCheck, sample: String(document.body?.innerText || "").slice(0, 500) });
  await click(download);
  for (let i = 0; i < 15; i += 1) {
    if (/출고내역서\s*다운로드|상품별\s*판매\s*다운로드/i.test(String(document.body?.innerText || ""))) break;
    await sleep(500);
  }
  const outbound = findText(/출고내역서다운로드/);
  if (!outbound) return fail({ error: "togle_sent_excel_menu_not_found", sample: String(document.body?.innerText || "").slice(0, 800) });
  await click(outbound);

  const visibleDialogs = () => Array.from(document.querySelectorAll(".q-dialog,.q-card,[role='dialog'],.modal")).filter(visible);
  const findSentOrdersShopDialog = () => visibleDialogs().find((el) => /출고내역서\s*엑셀\s*다운로드|출고내역서에\s*포함될\s*주문|전체\s*선택|선택\s*해제/i.test(textOf(el)));
  for (let i = 0; i < 20; i += 1) {
    const dialog = findSentOrdersShopDialog();
    if (dialog && /스마트스토어|쿠팡|로아글로벌|확인/i.test(textOf(dialog))) break;
    await sleep(500);
  }
  const shopDialog = findSentOrdersShopDialog();
  if (!shopDialog) return fail({ error: "togle_sent_shop_dialog_not_found", search_check: searchCheck, sample: String(document.body?.innerText || "").slice(0, 800) });
  const excludeMatchers = [
    /스마트스토어[\s\S]*thesujata004/i,
    /로아글로벌\s*주식회사/i,
    /R\)?\s*기타\s*미용실/i,
    /쿠팡[\s\S]*A00084013/i,
  ];
  const clickExcludedMallRows = async () => {
    let clicked = 0;
    const candidates = Array.from(shopDialog.querySelectorAll("label,li,div,tr")).filter(visible);
    for (const rx of excludeMatchers) {
      const row = candidates.find((el) => rx.test(textOf(el)));
      if (!row) continue;
      const checkbox = row.querySelector?.("input[type='checkbox']");
      if (checkbox && checkbox.checked === false) continue;
      const target = checkbox || row;
      try { target.scrollIntoView({ block: "center", inline: "center" }); } catch (e) {}
      target.click();
      clicked += 1;
      await sleep(200);
    }
    return clicked;
  };
  // 쇼핑몰 선택 모달은 기본 전체 선택 상태로 두고, 서버 업로드 단계에서 제외 쇼핑몰을 필터링한다.
  // 행 내부 컨트롤을 잘못 클릭하면 택배사 선택 메뉴 등이 열릴 수 있어 여기서는 선택 상태를 바꾸지 않는다.
  const excludedClicked = 0;
  const confirmShop = Array.from(shopDialog.querySelectorAll("button,a,[role='button'],input[type='button'],input[type='submit']")).filter(visible).find((el) => /^확인$/i.test(compact(textOf(el))))
    || Array.from(shopDialog.querySelectorAll("button,a,[role='button'],input[type='button'],input[type='submit']")).filter(visible).find((el) => /확인/i.test(compact(textOf(el))));
  if (!confirmShop) return fail({ error: "togle_sent_shop_confirm_not_found", excluded_clicked: excludedClicked, sample: String(document.body?.innerText || "").slice(0, 800) });
  await click(confirmShop);

  const findFinalDownloadDialog = () => visibleDialogs().find((el) => {
    const t = textOf(el);
    if (/쇼핑몰\s*선택|출고내역서에\s*포함될\s*주문|전체\s*선택|선택\s*해제/i.test(t)) return false;
    return /다운로드|양식\s*선택|개인정보|확인/i.test(t);
  });
  for (let i = 0; i < 40; i += 1) {
    const finalDialog = findFinalDownloadDialog();
    if (finalDialog && /확인/i.test(textOf(finalDialog))) break;
    await sleep(500);
  }
  const finalDialog = findFinalDownloadDialog();
  if (!finalDialog) return fail({ error: "togle_sent_final_dialog_not_found", excluded_clicked: excludedClicked, sample: String(document.body?.innerText || "").slice(0, 800) });
  const finalConfirm = Array.from(finalDialog.querySelectorAll("button,a,[role='button'],input[type='button'],input[type='submit']")).filter(visible).reverse().find((el) => /^확인$/i.test(compact(textOf(el))))
    || Array.from(finalDialog.querySelectorAll("button,a,[role='button'],input[type='button'],input[type='submit']")).filter(visible).reverse().find((el) => /확인/i.test(compact(textOf(el))));
  if (!finalConfirm) return fail({ error: "togle_sent_final_confirm_not_found", excluded_clicked: excludedClicked, sample: String(document.body?.innerText || "").slice(0, 800) });
  await click(finalConfirm);
  return { ok: true, clicked: true, excluded_clicked: excludedClicked, search_check: searchCheck, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title || "", via: "togle_sent_orders_excel_cdp" };
})()
'@
	$expression = $expression.Replace("__DATE_FROM__", $dateFrom).Replace("__DATE_TO__", $dateTo)
	$page = Ensure-CdpPageTarget -port $port -startUrl $targetUrl
	$evaluated = @(Invoke-CdpEvaluateOnPage -Page $page -expression $expression -timeoutMs 60000) | Select-Object -Last 1
	Write-Output -NoEnumerate $evaluated
}

function Submit-CoupangWingSalesUpload([string]$ApiBaseUrl, [string]$BearerToken, [string]$FilePath, [string]$DateFrom, [string]$DateTo) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($FilePath)) { throw "upload_required_args_missing" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$uri = $ApiBaseUrl.TrimEnd("/") + "/sales/import/coupang-wing"
	try {
		return Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Form @{ file = Get-Item -LiteralPath $FilePath; date_from = $DateFrom; date_to = $DateTo } -TimeoutSec 180
	} catch {
		$detail = ""
		try { $detail = [string]$_.ErrorDetails.Message } catch {}
		if ([string]::IsNullOrWhiteSpace($detail)) { try { $detail = [string]$_.Exception.Message } catch {} }
		throw ("coupang_wing_upload_failed: " + $detail)
	}
}

function Submit-TogleProductStatsUpload([string]$ApiBaseUrl, [string]$BearerToken, [string]$FilePath, [string]$DateFrom = "", [string]$DateTo = "") {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($FilePath)) { throw "upload_required_args_missing" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$uri = $ApiBaseUrl.TrimEnd("/") + "/sales/import/togle-product-stats"
	try {
		$form = @{ file = Get-Item -LiteralPath $FilePath }
		if (-not [string]::IsNullOrWhiteSpace($DateFrom)) { $form["date_from"] = $DateFrom }
		if (-not [string]::IsNullOrWhiteSpace($DateTo)) { $form["date_to"] = $DateTo }
		return Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Form $form -TimeoutSec 180
	} catch {
		$detail = ""
		try { $detail = [string]$_.ErrorDetails.Message } catch {}
		if ([string]::IsNullOrWhiteSpace($detail)) { try { $detail = [string]$_.Exception.Message } catch {} }
		throw ("togle_product_stats_upload_failed: " + $detail)
	}
}

function Submit-AdsSearchwordReportUpload([string]$ApiBaseUrl, [string]$BearerToken, [string]$FilePath, [string]$DateFrom, [string]$DateTo) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($FilePath)) { throw "upload_required_args_missing" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$uri = $ApiBaseUrl.TrimEnd("/") + "/ads/searchwords/upload?date=" + [Uri]::EscapeDataString($DateFrom) + "&date_from=" + [Uri]::EscapeDataString($DateFrom) + "&date_to=" + [Uri]::EscapeDataString($DateTo)
	try {
		return Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Form @{ file = Get-Item -LiteralPath $FilePath } -TimeoutSec 180
	} catch {
		$detail = ""
		try { $detail = [string]$_.ErrorDetails.Message } catch {}
		if ([string]::IsNullOrWhiteSpace($detail)) { try { $detail = [string]$_.Exception.Message } catch {} }
		throw ("ads_searchword_report_upload_failed: " + $detail)
	}
}

function Submit-AdsCreativeReportUpload([string]$ApiBaseUrl, [string]$BearerToken, [string]$FilePath) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($FilePath)) { throw "upload_required_args_missing" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$uri = $ApiBaseUrl.TrimEnd("/") + "/ads/creatives/upload"
	try {
		return Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Form @{ file = Get-Item -LiteralPath $FilePath } -TimeoutSec 180
	} catch {
		$detail = ""
		try { $detail = [string]$_.ErrorDetails.Message } catch {}
		if ([string]::IsNullOrWhiteSpace($detail)) { try { $detail = [string]$_.Exception.Message } catch {} }
		throw ("ads_creative_report_upload_failed: " + $detail)
	}
}

function Get-GfaReportFileAdUnit([string]$FilePath) {
	$headerLine = ""
	try {
		if ($FilePath -match "\.zip$") {
			Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
			$zip = [System.IO.Compression.ZipFile]::OpenRead($FilePath)
			try {
				$entry = @($zip.Entries | Where-Object { $_.FullName -match "\.csv$" }) | Select-Object -First 1
				if ($null -ne $entry) {
					$reader = New-Object System.IO.StreamReader($entry.Open(), [System.Text.Encoding]::UTF8)
					try { $headerLine = [string]$reader.ReadLine() } finally { $reader.Dispose() }
				}
			} finally { $zip.Dispose() }
		} else {
			$headerLine = [string](Get-Content -LiteralPath $FilePath -TotalCount 1 -Encoding UTF8)
		}
	} catch { return "" }
	$keys = @($headerLine.TrimStart([char]0xFEFF) -split "," | ForEach-Object { ($_ -replace '"', '' -replace '\s+', '').ToLowerInvariant() })
	if (@($keys | Where-Object { $_ -in @("광고소재id", "소재id", "creativeid", "creative_id") }).Count -gt 0) { return "CREATIVE" }
	if (@($keys | Where-Object { $_ -in @("애셋그룹id", "에셋그룹id", "광고그룹id", "소재그룹id", "asset_group_id", "adgroup_id", "adsetno", "adgroupid") }).Count -gt 0) { return "ASSET_GROUP" }
	if (@($keys | Where-Object { $_ -in @("캠페인id", "campaign_id", "campaignid") }).Count -gt 0) { return "CAMPAIGN" }
	return ""
}

function Submit-GfaPerformanceReportUpload([string]$ApiBaseUrl, [string]$BearerToken, [string]$FilePath, [string]$AdUnit = "CREATIVE") {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($FilePath)) { throw "upload_required_args_missing" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$uri = $ApiBaseUrl.TrimEnd("/") + "/gfa/reports/upload"
	try {
		return Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Form @{ file = Get-Item -LiteralPath $FilePath; ad_unit = $AdUnit } -TimeoutSec 180
	} catch {
		$detail = ""
		try { $detail = [string]$_.ErrorDetails.Message } catch {}
		if ([string]::IsNullOrWhiteSpace($detail)) { try { $detail = [string]$_.Exception.Message } catch {} }
		throw ("gfa_performance_report_upload_failed: " + $detail)
	}
}

function Invoke-GfaPerformanceReportDownload([int]$port, [string]$url, [string]$dateFrom, [string]$dateTo, [bool]$ClearRequestListAtStart = $false, [bool]$SkipInitialRequestListCheck = $false, [string]$ApiBaseUrl = "", [string]$JobId = "", [string]$BearerToken = "", $Page = $null) {
	$urlJson = $url | ConvertTo-Json -Compress
	$dateFromJson = $dateFrom | ConvertTo-Json -Compress
	$dateToJson = $dateTo | ConvertTo-Json -Compress
	$clearRequestListAtStartJson = $ClearRequestListAtStart.ToString().ToLowerInvariant()
	$skipInitialRequestListCheckJson = $SkipInitialRequestListCheck.ToString().ToLowerInvariant()
	$cancelApiBaseUrlJson = $ApiBaseUrl | ConvertTo-Json -Compress
	$cancelJobIdJson = $JobId | ConvertTo-Json -Compress
	$cancelBearerTokenJson = $BearerToken | ConvertTo-Json -Compress
	$expression = @"
(async () => {
  const targetUrl = $urlJson;
  const dateFrom = $dateFromJson;
  const dateTo = $dateToJson;
  const clearRequestListAtStart = $clearRequestListAtStartJson;
  const skipInitialRequestListCheck = $skipInitialRequestListCheckJson;
  const cancelApiBaseUrl = $cancelApiBaseUrlJson;
  const cancelJobId = $cancelJobIdJson;
  const cancelBearerToken = $cancelBearerTokenJson;
  const rawSleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const stageLog = [];
  const mark = (stage, extra = {}) => stageLog.push({ stage, time: new Date().toISOString(), ...extra });
  let lastCancelCheckAt = 0;
  const checkCancelled = async (force = false) => {
    if (!cancelApiBaseUrl || !cancelJobId) return false;
    const now = Date.now();
    if (!force && now - lastCancelCheckAt < 1000) return false;
    lastCancelCheckAt = now;
    try {
      const headers = {};
      if (cancelBearerToken) headers.Authorization = 'Bearer ' + cancelBearerToken;
      let base = String(cancelApiBaseUrl);
      while (base.endsWith('/')) base = base.slice(0, -1);
      const res = await fetch(base + '/search-rank/page-metrics/local-collector/jobs/' + encodeURIComponent(cancelJobId), { method: 'GET', headers, cache: 'no-store' });
      if (!res.ok) return false;
      const job = await res.json();
      if (String(job?.status || '') === 'CANCELLED') {
        mark('user_cancelled_in_browser_automation');
        throw new Error('user_cancelled');
      }
    } catch (e) {
      if (String(e?.message || e) === 'user_cancelled') throw e;
    }
    return false;
  };
  const sleep = async (ms) => {
    const until = Date.now() + Math.max(0, Number(ms) || 0);
    while (Date.now() < until) {
      await checkCancelled(false);
      await rawSleep(Math.min(500, Math.max(0, until - Date.now())));
    }
    await checkCancelled(false);
  };
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const compact = (v) => norm(v).replace(/\s+/g, '');
  const textOf = (el) => norm(el?.innerText || el?.textContent || el?.value || el?.getAttribute?.('aria-label') || el?.getAttribute?.('title') || '');
  const isVisible = (el) => {
    if (!el) return false;
    const st = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return st.display !== 'none' && st.visibility !== 'hidden' && r.width > 0 && r.height > 0;
  };
  const clickableOf = (el) => {
    let cur = el;
    for (let i = 0; i < 8 && cur; i += 1) {
      const tag = String(cur.tagName || '').toLowerCase();
      const role = String(cur.getAttribute?.('role') || '').toLowerCase();
      const cls = String(cur.className || '');
      if (tag === 'button' || tag === 'a' || role === 'button' || /btn|button/i.test(cls)) return cur;
      cur = cur.parentElement;
    }
    return el;
  };
  const clickElement = async (el) => {
    const target = clickableOf(el);
    try { target.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
    try { target.focus?.(); } catch (e) {}
    try { target.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window })); } catch (e) {}
    try { target.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window })); } catch (e) {}
    target.click();
    await sleep(900);
    return { clicked: true, text: textOf(target) || textOf(el), tag: String(target.tagName || ''), className: String(target.className || '') };
  };
  const candidates = () => Array.from(document.querySelectorAll('button,a,[role="button"],input,span,div')).filter(isVisible);
  const clickText = async (patterns, timeout = 15000) => {
    const started = Date.now();
    while (Date.now() - started < timeout) {
      const hits = candidates()
        .map((el) => {
          const r = el.getBoundingClientRect();
          const text = compact(textOf(el)) + ' ' + compact(String(el.getAttribute?.('aria-label') || '')) + ' ' + compact(String(el.getAttribute?.('title') || '')) + ' ' + compact(String(el.className || ''));
          return { el, text, rawText: textOf(el), width: r.width, height: r.height };
        })
        .filter((x) => x.text)
        .filter((x) => x.width >= 20 && x.height >= 10 && x.width < window.innerWidth * 0.92 && x.height < window.innerHeight * 0.6)
        .filter((x) => patterns.some((re) => re.test(x.text)));
      hits.sort((a, b) => compact(a.rawText).length - compact(b.rawText).length || a.width - b.width);
      const hit = hits[0];
      if (hit) {
        const result = await clickElement(hit.el);
        mark('clicked', { text: result.text || hit.rawText, tag: result.tag, className: result.className });
        return true;
      }
      await sleep(500);
    }
    return false;
  };
  const modalRoots = () => {
    const roots = Array.from(document.querySelectorAll('[role="dialog"],[aria-modal="true"],[class*="modal"],[class*="Modal"],[class*="dialog"],[class*="Dialog"]'))
      .filter(isVisible)
      .filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width >= 240 && r.height >= 120 && r.width <= Math.max(900, window.innerWidth * 0.9) && r.height <= Math.max(650, window.innerHeight * 0.9);
      })
      .filter((el) => /다운로드를요청하시겠습니까|다운로드가능시점|이메일|SMS|알림/.test(compact(textOf(el))));
    if (roots.length) return roots;
    return Array.from(document.querySelectorAll('body > div, body > section, body > aside'))
      .filter(isVisible)
      .filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width >= 240 && r.height >= 120 && /다운로드를요청하시겠습니까|다운로드가능시점/.test(compact(textOf(el)));
      });
  };
  const clickStrictConfirmButtonInRoot = async (root, stage = 'download_request_confirm_clicked') => {
    const rootRect = root.getBoundingClientRect();
    const controls = Array.from(root.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"],span,div'))
      .filter(isVisible)
      .map((el) => {
        const r = el.getBoundingClientRect();
        const rawText = textOf(el);
        const txt = compact(rawText);
        const cls = compact(String(el.className || ''));
        const aria = compact(String(el.getAttribute?.('aria-label') || ''));
        const title = compact(String(el.getAttribute?.('title') || ''));
        const hay = txt + ' ' + cls + ' ' + aria + ' ' + title;
        const tag = String(el.tagName || '').toLowerCase();
        const role = String(el.getAttribute?.('role') || '').toLowerCase();
        const disabled = !!(el.disabled || el.getAttribute?.('aria-disabled') === 'true');
        const clickable = clickableOf(el);
        const clickableTag = String(clickable?.tagName || '').toLowerCase();
        const clickableRole = String(clickable?.getAttribute?.('role') || '').toLowerCase();
        const clickableClass = String(clickable?.className || '');
        const hasConfirmIntent = /^확인$|^ok$|^confirm$/i.test(txt) || /확인|ok|confirm/i.test(hay);
        let score = 0;
        if (/^확인$|^ok$|^confirm$/i.test(txt)) score += 800;
        else if (/확인|ok|confirm/i.test(hay)) score += 260;
        if (clickableTag === 'button' || clickableTag === 'a' || clickableTag === 'input' || clickableRole === 'button') score += 180;
        if (tag === 'button' || tag === 'a' || tag === 'input' || role === 'button') score += 120;
        if (/ad-cms-btn|btn|button|primary|solid/i.test(clickableClass + ' ' + cls)) score += 140;
        if (/primary|solid|blue/i.test(clickableClass + ' ' + cls)) score += 80;
        if (r.top >= rootRect.top + rootRect.height * 0.55) score += 110;
        if (r.top >= rootRect.top + rootRect.height * 0.72) score += 80;
        if (r.left >= rootRect.left + rootRect.width * 0.45) score += 70;
        if (r.width >= 24 && r.height >= 14) score += 20;
        if (/취소|닫기|cancel|close/i.test(hay)) score -= 800;
        if (/checkbox|check-box|label/i.test(hay) || tag === 'label' || clickableTag === 'label') score -= 900;
        if (tag === 'input' && /checkbox|radio/i.test(String(el.type || ''))) score -= 900;
        if (r.width > rootRect.width * 0.75 || r.height > rootRect.height * 0.35 || rawText.length > 80) score -= 450;
        return { el, clickable, hay, txt, rawText, tag, role, clickableTag, clickableRole, clickableClass, disabled, hasConfirmIntent, score, width: r.width, height: r.height, left: r.left, right: r.right, top: r.top, bottom: r.bottom };
      })
      .filter((x) => !x.disabled)
      .filter((x) => x.hasConfirmIntent)
      .filter((x) => x.width >= 12 && x.height >= 8)
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score || b.bottom - a.bottom || b.right - a.right || b.width - a.width);
    mark(stage + '_candidates', {
      candidates: controls.slice(0, 8).map((x) => ({
        text: norm(x.rawText).slice(0, 80),
        tag: x.tag,
        role: x.role,
        targetTag: x.clickableTag,
        targetRole: x.clickableRole,
        className: String(x.clickableClass || '').slice(0, 100),
        score: x.score,
        rect: { top: Math.round(x.top), left: Math.round(x.left), width: Math.round(x.width), height: Math.round(x.height) },
      })),
    });
    const hit = controls[0];
    if (!hit) return false;
    const target = hit.clickable || hit.el;
    try { target.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
    try { target.focus?.(); } catch (e) {}
    const tr = target.getBoundingClientRect();
    const x = Math.max(1, Math.min(window.innerWidth - 1, tr.left + tr.width / 2));
    const y = Math.max(1, Math.min(window.innerHeight - 1, tr.top + tr.height / 2));
    const pointTarget = document.elementFromPoint(x, y) || target;
    const eventInit = { bubbles: true, cancelable: true, composed: true, view: window, clientX: x, clientY: y, button: 0, buttons: 1 };
    for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
      try {
        const evt = type.startsWith('pointer') && typeof PointerEvent !== 'undefined'
          ? new PointerEvent(type, { ...eventInit, pointerId: 1, pointerType: 'mouse', isPrimary: true })
          : new MouseEvent(type, eventInit);
        pointTarget.dispatchEvent(evt);
      } catch (e) {}
    }
    try { pointTarget.click?.(); } catch (e) {}
    if (pointTarget !== target) {
      try { target.click?.(); } catch (e) {}
    }
    mark(stage, { text: hit.rawText, tag: hit.tag, role: hit.role, targetTag: hit.clickableTag, targetRole: hit.clickableRole, className: String(target.className || ''), score: hit.score, left: hit.left, top: hit.top, right: hit.right, bottom: hit.bottom });
    await sleep(1500);
    return true;
  };
  const rootConfirmCandidateCount = (root) => Array.from(root.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"],span,div'))
    .filter(isVisible)
    .filter((el) => {
      const rawText = textOf(el);
      const txt = compact(rawText);
      const hay = txt + ' ' + compact(String(el.className || '')) + ' ' + compact(String(el.getAttribute?.('aria-label') || '')) + ' ' + compact(String(el.getAttribute?.('title') || ''));
      return /^확인$|^ok$|^confirm$/i.test(txt) || /확인|ok|confirm/i.test(hay);
    }).length;
  const clickDownloadRequestConfirm = async (timeout = 15000) => {
    const started = Date.now();
    while (Date.now() - started < timeout) {
      const roots = modalRoots();
      if (roots.length) {
        const root = roots.sort((a, b) => {
          const ac = rootConfirmCandidateCount(a);
          const bc = rootConfirmCandidateCount(b);
          if (bc !== ac) return bc - ac;
          const ar = a.getBoundingClientRect();
          const br = b.getBoundingClientRect();
          return (ar.width * ar.height) - (br.width * br.height);
        })[0];
        mark('download_request_modal_found', { text: textOf(root).slice(0, 160) });
        if (await clickStrictConfirmButtonInRoot(root, 'download_request_confirm_clicked')) {
          for (let i = 0; i < 36; i += 1) {
            await sleep(250);
            if (!modalRoots().length) {
              mark('download_request_confirm_modal_closed');
              return true;
            }
            if (requestListRoots().length) {
              mark('download_request_confirm_opened_request_list');
              return true;
            }
            if (statusModalRoots().length) {
              await clickDownloadRequestStatusConfirm(5000);
              mark('download_request_confirm_status_modal_closed');
              return true;
            }
            if (i === 11 || i === 23) {
              const remainingRoots = modalRoots().sort((a, b) => {
                const ac = rootConfirmCandidateCount(a);
                const bc = rootConfirmCandidateCount(b);
                if (bc !== ac) return bc - ac;
                const ar = a.getBoundingClientRect();
                const br = b.getBoundingClientRect();
                return (ar.width * ar.height) - (br.width * br.height);
              });
              if (remainingRoots.length) {
                mark('download_request_confirm_retry', { attempt: i === 11 ? 2 : 3, remaining: remainingRoots.length, text: textOf(remainingRoots[0]).slice(0, 160) });
                await clickStrictConfirmButtonInRoot(remainingRoots[0], 'download_request_confirm_retry_clicked');
              }
            }
          }
          mark('download_request_confirm_modal_close_failed', { remaining: modalRoots().length, body_sample: body().slice(0, 500) });
          return false;
        }
      }
      await sleep(500);
    }
    return false;
  };
  const statusModalRoots = () => Array.from(document.querySelectorAll('[role="dialog"],[aria-modal="true"],[class*="modal"],[class*="Modal"],[class*="dialog"],[class*="Dialog"],body > div,body > section,body > aside'))
    .filter(isVisible)
    .filter((el) => {
      const r = el.getBoundingClientRect();
      const text = compact(textOf(el));
      return r.width >= 240 && r.height >= 120
        && !/다운로드요청목록/.test(text)
        && /다운로드신청상태|다운로드요청상태|신청상태|요청상태|요청되었습니다|신청되었습니다|요청이완료|신청이완료|다운로드요청.*완료|다운로드신청.*완료/.test(text);
    });
  const clickDownloadRequestStatusConfirm = async (timeout = 20000) => {
    const started = Date.now();
    while (Date.now() - started < timeout) {
      const roots = statusModalRoots();
      if (roots.length) {
        const root = roots.sort((a, b) => {
          const ar = a.getBoundingClientRect();
          const br = b.getBoundingClientRect();
          return (ar.width * ar.height) - (br.width * br.height);
        })[0];
        mark('download_request_status_modal_found', { text: textOf(root).slice(0, 180) });
        if (await clickStrictConfirmButtonInRoot(root, 'download_request_status_confirm_clicked')) return true;
      }
      await sleep(500);
    }
    mark('download_request_status_confirm_not_found');
    return false;
  };
  const requestListRoots = () => Array.from(document.querySelectorAll('[role="dialog"],[aria-modal="true"],[class*="modal"],[class*="Modal"],[class*="dialog"],[class*="Dialog"],body > div,body > section'))
    .filter(isVisible)
    .filter((el) => {
      const r = el.getBoundingClientRect();
      return r.width >= 420 && r.height >= 260 && /다운로드요청목록/.test(compact(textOf(el))) && /요청일시|파일생성일시|요청자|상태/.test(compact(textOf(el)));
    });
  const closeRequestListModal = async () => {
    const roots = requestListRoots();
    if (!roots.length) return false;
    const root = roots.sort((a, b) => {
      const ar = a.getBoundingClientRect();
      const br = b.getBoundingClientRect();
      const ac = Array.from(a.querySelectorAll('button,[role="button"],a,input[type="button"],span,div')).filter((el) => isVisible(el) && /^확인$/.test(compact(textOf(el)))).length;
      const bc = Array.from(b.querySelectorAll('button,[role="button"],a,input[type="button"],span,div')).filter((el) => isVisible(el) && /^확인$/.test(compact(textOf(el)))).length;
      if (bc !== ac) return bc - ac;
      return (br.width * br.height) - (ar.width * ar.height);
    })[0];
    const rootRect = root.getBoundingClientRect();
    const clickableInRoot = (el) => {
      let cur = el;
      for (let i = 0; i < 7 && cur && cur !== root.parentElement; i += 1) {
        const tag = String(cur.tagName || '').toLowerCase();
        const role = String(cur.getAttribute?.('role') || '').toLowerCase();
        const cls = String(cur.className || '');
        if (tag === 'button' || tag === 'a' || role === 'button' || /btn|button/i.test(cls)) return cur;
        cur = cur.parentElement;
      }
      return el;
    };
    const clickAtCenter = async (hit) => {
      const x = Math.max(1, Math.min(window.innerWidth - 1, (hit.left + hit.right) / 2));
      const y = Math.max(1, Math.min(window.innerHeight - 1, (hit.top + hit.bottom) / 2));
      const pointTarget = document.elementFromPoint(x, y) || hit.el;
      const eventInit = { bubbles: true, cancelable: true, composed: true, view: window, clientX: x, clientY: y, button: 0, buttons: 1 };
      for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
        try {
          const evt = type.startsWith('pointer') && typeof PointerEvent !== 'undefined'
            ? new PointerEvent(type, { ...eventInit, pointerId: 1, pointerType: 'mouse', isPrimary: true })
            : new MouseEvent(type, eventInit);
          pointTarget.dispatchEvent(evt);
        } catch (e) {}
      }
      try { pointTarget.click?.(); } catch (e) {}
      if (pointTarget !== hit.el) {
        try { hit.el.click?.(); } catch (e) {}
      }
      return { x, y, pointTag: String(pointTarget.tagName || ''), pointText: textOf(pointTarget).slice(0, 80) };
    };
    const buttonElements = Array.from(new Set([
      ...Array.from(root.querySelectorAll('button,[role="button"],a,input[type="button"],input[type="submit"],span,div')),
      ...Array.from(document.body.querySelectorAll('button,[role="button"],a,input[type="button"],input[type="submit"],span,div')),
    ]));
    const buttons = buttonElements
      .filter(isVisible)
      .map((el) => {
        const target = clickableInRoot(el);
        const r = el.getBoundingClientRect();
        const tr = target.getBoundingClientRect();
        const disabled = !!(target.disabled || target.getAttribute?.('aria-disabled') === 'true');
        const targetTag = String(target.tagName || '').toLowerCase();
        const targetRole = String(target.getAttribute?.('role') || '').toLowerCase();
        const rawText = textOf(el) || textOf(target);
        const rawCompact = compact(rawText);
        const useRawRect = /^확인$|^닫기$|^close$|^×$|^x$/i.test(rawCompact) && r.width >= 8 && r.height >= 8 && r.width <= 320 && r.height <= 90;
        const pr = useRawRect ? r : tr;
        return { el: target, disabled, rawText, text: compact(textOf(el)) + ' ' + compact(textOf(target)) + ' ' + compact(String(target.className || '')), width: pr.width, height: pr.height, top: pr.top, left: pr.left, right: pr.right, bottom: pr.bottom, targetTag, targetRole, useRawRect };
      })
      .filter((x) => !x.disabled && x.width >= 12 && x.height >= 8);
    const buttonLike = (x) => x && (
      x.targetTag === 'button'
      || x.targetTag === 'a'
      || x.targetTag === 'input'
      || x.targetRole === 'button'
      || (x.width <= 260 && x.height <= 72 && /btn|button|primary|solid/i.test(x.text))
    );
    const exact = buttons
      .filter((x) => /^확인$/.test(compact(x.rawText)))
      .filter(buttonLike)
      .filter((x) => x.width <= 320 && x.height <= 90)
      .filter((x) => x.top > rootRect.top + rootRect.height * 0.55)
      .filter((x) => x.left >= rootRect.left - 24 && x.right <= rootRect.right + 24)
      .sort((a, b) => b.bottom - a.bottom || b.right - a.right)[0];
    const bottomConfirm = buttons
      .filter((x) => /^확인$/.test(compact(x.rawText)))
      .filter((x) => x.width <= 320 && x.height <= 90)
      .filter((x) => x.top > rootRect.top + rootRect.height * 0.55)
      .filter((x) => x.left >= rootRect.left - 32 && x.right <= rootRect.right + 32)
      .sort((a, b) => b.bottom - a.bottom || Math.abs((a.left + a.right) - (rootRect.left + rootRect.right)) - Math.abs((b.left + b.right) - (rootRect.left + rootRect.right)))[0];
    const close = buttons
      .filter((x) => /닫기|close|×|x/i.test(x.text))
      .filter(buttonLike)
      .sort((a, b) => b.bottom - a.bottom || b.right - a.right)[0];
    const hit = exact || bottomConfirm || close;
    if (hit) {
      try { hit.el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
      try { hit.el.focus?.(); } catch (e) {}
      const point = await clickAtCenter(hit);
      mark('download_request_list_modal_close_clicked', { text: hit.rawText, tag: hit.targetTag, top: hit.top, left: hit.left, bottom: hit.bottom, right: hit.right, click_x: point.x, click_y: point.y, point_tag: point.pointTag, point_text: point.pointText });
      for (let i = 0; i < 20; i += 1) {
        await sleep(250);
        if (!requestListRoots().length) {
          mark('download_request_list_modal_closed');
          return true;
        }
      }
      try { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true })); } catch (e) {}
      await sleep(700);
      if (!requestListRoots().length) {
        mark('download_request_list_modal_closed_after_escape_fallback');
        return true;
      }
      const fallbackHit = { el: root, rawText: 'bottom_center_fallback', targetTag: 'root', top: rootRect.bottom - 42, left: rootRect.left + 24, right: rootRect.right - 24, bottom: rootRect.bottom - 12 };
      const fallbackPoint = await clickAtCenter(fallbackHit);
      mark('download_request_list_modal_bottom_center_fallback_clicked', { click_x: fallbackPoint.x, click_y: fallbackPoint.y, point_tag: fallbackPoint.pointTag, point_text: fallbackPoint.pointText });
      await sleep(900);
      if (!requestListRoots().length) {
        mark('download_request_list_modal_closed_after_bottom_center_fallback');
        return true;
      }
      mark('download_request_list_modal_close_failed', { remaining: requestListRoots().length, root_top: rootRect.top, root_left: rootRect.left, root_width: rootRect.width, root_height: rootRect.height, candidates: buttons.slice(0, 8).map((x) => ({ text: x.rawText, top: x.top, left: x.left, right: x.right, bottom: x.bottom, width: x.width, height: x.height, tag: x.targetTag })) });
      return false;
    }
    mark('download_request_list_modal_confirm_not_found', { root_top: rootRect.top, root_left: rootRect.left, root_width: rootRect.width, root_height: rootRect.height, candidates: buttons.slice(0, 8).map((x) => ({ text: x.rawText, top: x.top, left: x.left, right: x.right, bottom: x.bottom, width: x.width, height: x.height, tag: x.targetTag })) });
    try { document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true })); } catch (e) {}
    mark('download_request_list_modal_escape_close');
    await sleep(800);
    return requestListRoots().length === 0;
  };
  const ensureRequestListClosed = async (timeout = 8000) => {
    const started = Date.now();
    while (Date.now() - started < timeout) {
      if (!requestListRoots().length) return true;
      await closeRequestListModal();
      if (!requestListRoots().length) return true;
      await sleep(500);
    }
    if (requestListRoots().length && isRequestListEmptyNow()) {
      mark('download_request_list_modal_still_open_but_empty_reload', { remaining: requestListRoots().length });
      try { location.href = targetUrl; } catch (e) {}
      await sleep(5000);
      if (!requestListRoots().length) {
        mark('download_request_list_modal_cleared_by_reload');
        return true;
      }
    }
    mark('download_request_list_modal_still_open', { remaining: requestListRoots().length });
    return false;
  };
  const openRequestListModal = async (timeout = 20000) => {
    if (requestListRoots().length) return true;
    const opened = await clickText([/다운로드요청목록/, /요청목록/, /downloadrequestlist|downloadlist/i], timeout);
    if (!opened) mark('download_list_button_not_found');
    await sleep(1500);
    return opened || requestListRoots().length > 0;
  };
  const requestRowsOf = (root) => Array.from(root.querySelectorAll('tbody tr,[role="row"],tr,[class*="row"],[class*="Row"]'))
    .filter(isVisible)
    .map((el) => {
      const r = el.getBoundingClientRect();
      return { el, text: compact(textOf(el)), rawText: textOf(el), width: r.width, height: r.height, top: r.top, left: r.left };
    })
    .filter((x) => x.width >= 300 && x.height >= 18)
    .filter((x) => /20\d{2}\.\d{2}\.\d{2}|godl1004|다운로드|준비중|만료/.test(x.text))
    .filter((x) => !/전체선택|요청일시분석단위기간게재위치오디언스요청자상태파일생성일시/.test(x.text));
  const clickConfirmInAnyModal = async (timeout = 8000) => {
    const started = Date.now();
    while (Date.now() - started < timeout) {
      const roots = Array.from(document.querySelectorAll('[role="dialog"],[aria-modal="true"],[class*="modal"],[class*="Modal"],[class*="dialog"],[class*="Dialog"],body > div,body > section'))
        .filter(isVisible)
        .filter((el) => {
          const r = el.getBoundingClientRect();
          return r.width >= 240 && r.height >= 120;
        });
      for (const root of roots) {
        const controls = Array.from(root.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"],span,div'))
          .filter(isVisible)
          .map((el) => {
            const target = clickableOf(el);
            const r = el.getBoundingClientRect();
            const tr = target.getBoundingClientRect();
            const disabled = !!(target.disabled || target.getAttribute?.('aria-disabled') === 'true');
            const targetTag = String(target.tagName || '').toLowerCase();
            const targetRole = String(target.getAttribute?.('role') || '').toLowerCase();
            return { el: target, disabled, rawText: textOf(el) || textOf(target), text: compact(textOf(el)) + ' ' + compact(textOf(target)) + ' ' + compact(String(target.className || '')), width: tr.width, height: tr.height, right: tr.right, bottom: tr.bottom, targetTag, targetRole };
          })
          .filter((x) => !x.disabled && x.width >= 20 && x.height >= 10)
          .filter((x) => x.targetTag === 'button' || x.targetTag === 'a' || x.targetTag === 'input' || x.targetRole === 'button' || (x.width <= 260 && x.height <= 72 && /btn|button|primary|solid/i.test(x.text)));
        controls.sort((a, b) => b.bottom - a.bottom || b.right - a.right);
        const hit = controls.find((x) => /^확인$/.test(compact(x.rawText))) || controls.find((x) => /확인|삭제|delete|ok/i.test(x.text));
        if (hit) {
          const result = await clickElement(hit.el);
          mark('modal_confirm_clicked', { text: result.text || hit.rawText });
          await sleep(1000);
          return true;
        }
      }
      await sleep(500);
    }
    return false;
  };
  const hasRequestLimitWarning = () => /보고서다운로드는최대50개까지요청가능합니다|최대50개까지요청가능|다운로드요청목록에서더이상사용하지않은보고서파일을삭제해주세요|더이상사용하지않은보고서파일을삭제해주세요/.test(compact(String(document.body?.innerText || '')));
  const hasDeleteRequestConfirmText = () => /요청내역을삭제하시겠습니까|요청내역삭제|요청정보를삭제하시겠습니까|요청정보삭제|삭제하시겠습니까/.test(compact(String(document.body?.innerText || '')));
  const isRequestListEmptyNow = () => {
    const roots = requestListRoots();
    const root = roots[0];
    if (!root) return true;
    const rowsNow = requestRowsOf(root);
    const textNow = compact(String(root.innerText || document.body?.innerText || ''));
    return rowsNow.length === 0 || /다운로드요청내역이없습니다|요청내역이없습니다|내역이없습니다/.test(textNow);
  };
  const clickDeleteRequestConfirmModal = async (timeout = 8000) => {
    const started = Date.now();
    while (Date.now() - started < timeout) {
      const roots = Array.from(document.querySelectorAll('[role="dialog"],[aria-modal="true"],[class*="modal"],[class*="Modal"],[class*="dialog"],[class*="Dialog"],body > div,body > section'))
        .filter(isVisible)
        .map((el) => {
          const r = el.getBoundingClientRect();
          const text = compact(textOf(el));
          return { el, text, width: r.width, height: r.height, top: r.top, left: r.left, right: r.right, bottom: r.bottom, area: r.width * r.height };
        })
        .filter((x) => x.width >= 240 && x.height >= 120)
        .filter((x) => /요청내역을삭제하시겠습니까|요청내역삭제|요청정보를삭제하시겠습니까|요청정보삭제|다운로드받을수없습니다|삭제하시겠습니까/.test(x.text))
        .sort((a, b) => a.area - b.area || b.top - a.top);
      for (const root of roots) {
        const controls = Array.from(root.el.querySelectorAll('button,a,[role="button"]'))
          .filter(isVisible)
          .map((el) => {
            const r = el.getBoundingClientRect();
            const disabled = !!(el.disabled || el.getAttribute?.('aria-disabled') === 'true');
            const rawText = textOf(el);
            const text = compact(rawText) + ' ' + compact(String(el.className || ''));
            return { el, disabled, rawText, text, width: r.width, height: r.height, top: r.top, left: r.left, right: r.right, bottom: r.bottom };
          })
          .filter((x) => !x.disabled && x.width >= 20 && x.height >= 10)
          .filter((x) => /^확인$/.test(compact(x.rawText)) || /확인|ok/i.test(x.text))
          .sort((a, b) => b.right - a.right || b.bottom - a.bottom);
        const hit = controls[0];
        if (hit) {
          const result = await clickElement(hit.el);
          mark('download_request_delete_confirm_clicked', { text: result.text || hit.rawText, root_text: root.text.slice(0, 140), top: hit.top, left: hit.left });
          await sleep(1200);
          return true;
        }
      }
      await sleep(500);
    }
    mark('download_request_delete_confirm_not_found');
    return false;
  };
  const recoverFromRequestLimitPopup = async (stage = 'download_request_limit_recovery') => {
    mark(stage + '_start', { has_limit_warning: hasRequestLimitWarning() });
    await clickConfirmInAnyModal(8000);
    await sleep(1000);
    const opened = await openRequestListModal(20000);
    mark(stage + '_list_opened', { opened, roots: requestListRoots().length });
    const cleanup = await clearRequestListIfNeeded(true);
    mark(stage + '_cleanup_done', { checked: !!cleanup?.checked, cleared: !!cleanup?.cleared, row_count: cleanup?.row_count || 0, error: cleanup?.error || '' });
    if (!cleanup?.checked) {
      return { ok: false, error: 'gfa_request_list_not_opened_for_force_cleanup' };
    }
    if ((cleanup?.row_count || 0) > 0 && cleanup?.cleared !== true) {
      return { ok: false, error: String(cleanup?.error || 'gfa_request_list_force_cleanup_failed') };
    }
    if (!(await ensureRequestListClosed(8000))) {
      return { ok: false, error: 'gfa_request_list_modal_not_closed_after_force_cleanup' };
    }
    return { ok: true, latest_row_text: '' };
  };
  const clearRequestListIfNeeded = async (force = false) => {
    await openRequestListModal(20000);
    const roots = requestListRoots();
    if (!roots.length) return { checked: false, cleared: false, row_count: 0 };
    const root = roots.sort((a, b) => {
      const ar = a.getBoundingClientRect();
      const br = b.getBoundingClientRect();
      return (ar.width * ar.height) - (br.width * br.height);
    })[0];
    const rows = requestRowsOf(root).sort((a, b) => a.top - b.top || a.left - b.left);
    const latestRowText = rows[0]?.rawText || '';
    mark('download_request_list_capacity_checked', { row_count: rows.length, force });
    if (rows.length === 0) {
      mark('download_request_list_empty_skip_cleanup', { force });
      await closeRequestListModal();
      return { checked: true, cleared: false, row_count: 0, latest_row_text: '' };
    }
    if (!force && rows.length < 45) {
      if (force) mark('download_request_list_force_cleanup_skipped_low_count', { row_count: rows.length });
      await closeRequestListModal();
      return { checked: true, cleared: false, row_count: rows.length, latest_row_text: latestRowText };
    }
    const rootRectForSelectAll = root.getBoundingClientRect();
    const dataRowElements = rows.map((row) => row.el).filter(Boolean);
    const firstDataRowTop = rows.length ? Math.min(...rows.map((row) => row.top || Number.POSITIVE_INFINITY)) : Number.POSITIVE_INFINITY;
    const isInsideDataRow = (el) => {
      let cur = el;
      for (let i = 0; i < 14 && cur && cur !== root; i += 1) {
        if (dataRowElements.some((rowEl) => rowEl === cur || rowEl.contains(cur))) return true;
        const tag = String(cur.tagName || '').toLowerCase();
        const role = String(cur.getAttribute?.('role') || '').toLowerCase();
        const cls = String(cur.className || '');
        const txt = compact(textOf(cur));
        if ((tag === 'tr' || role === 'row' || /row/i.test(cls))
          && /20\d{2}\.\d{2}\.\d{2}|godl1004|다운로드|준비중|만료/.test(txt)
          && !/전체선택|요청일시분석단위기간게재위치오디언스요청자상태파일생성일시/.test(txt)) return true;
        if (/20\d{2}\.\d{2}\.\d{2}|godl1004|다운로드|준비중|만료/.test(txt)
          && !/전체선택|요청일시분석단위기간게재위치오디언스요청자상태파일생성일시/.test(txt)) return true;
        cur = cur.parentElement;
      }
      return false;
    };
    const isHeaderLike = (el, top, left) => {
      let cur = el;
      for (let i = 0; i < 12 && cur && cur !== root; i += 1) {
        const tag = String(cur.tagName || '').toLowerCase();
        const role = String(cur.getAttribute?.('role') || '').toLowerCase();
        const cls = String(cur.className || '');
        const txt = compact(textOf(cur));
        if (tag === 'thead' || role === 'columnheader' || /head|header/i.test(cls) || /전체선택|전체 선택/.test(txt)) return true;
        cur = cur.parentElement;
      }
      const inTopLeftBand =
        top <= Math.min(firstDataRowTop - 4, rootRectForSelectAll.top + Math.max(180, rootRectForSelectAll.height * 0.34))
        && left <= rootRectForSelectAll.left + Math.max(180, rootRectForSelectAll.width * 0.28);
      return inTopLeftBand;
    };
    const selectAllLabels = Array.from(root.querySelectorAll('label,span,div,th,[role="columnheader"]'))
      .filter(isVisible)
      .map((el) => {
        const r = el.getBoundingClientRect();
        return { el, text: compact(textOf(el)), top: r.top, left: r.left, right: r.right, bottom: r.bottom, width: r.width, height: r.height, cy: r.top + r.height / 2 };
      })
      .filter((x) => /^전체선택$|^전체 선택$/.test(x.text))
      .filter((x) => x.width <= 140 && x.height <= 48)
      .filter((x) => x.top <= rootRectForSelectAll.top + 180 && x.left <= rootRectForSelectAll.left + 220)
      .sort((a, b) => a.top - b.top || a.left - b.left);
    const nearSelectAllLabel = (top, left, right) => selectAllLabels.some((label) => {
      const cy = top;
      const verticalOk = Math.abs(cy - label.cy) <= 32 || (top >= label.top - 16 && top <= label.bottom + 16);
      const horizontalOk = left <= label.right + 24 && right >= label.left - 80;
      return verticalOk && horizontalOk;
    });
    const inStrictTopLeftHeaderBand = (top, left) =>
      rows.length > 0
      && top <= rootRectForSelectAll.top + 165
      && left <= rootRectForSelectAll.left + 150
      && top < firstDataRowTop - 12;
    const selectAllCandidates = Array.from(root.querySelectorAll('input[type="checkbox"],[role="checkbox"]'))
      .filter(isVisible)
      .map((el) => {
        const r = el.getBoundingClientRect();
        const rawText = textOf(el);
        const tag = String(el.tagName || '').toLowerCase();
        const type = String(el.getAttribute?.('type') || '').toLowerCase();
        const text = compact(rawText);
        const top = r.top;
        const left = r.left;
        let score = 0;
        const insideDataRow = isInsideDataRow(el);
        const headerLike = isHeaderLike(el, top, left);
        const labelNear = nearSelectAllLabel(top + r.height / 2, left, r.right);
        const topLeftHeaderBand = inStrictTopLeftHeaderBand(top, left);
        if (/전체선택|전체 선택/.test(text)) score += 600;
        if (tag === 'input' && type === 'checkbox') score += 250;
        if (String(el.getAttribute?.('role') || '').toLowerCase() === 'checkbox') score += 230;
        if (top < firstDataRowTop) score += 220;
        if (top < rootRectForSelectAll.top + 180) score += 100;
        if (left < rootRectForSelectAll.left + 180) score += 120;
        if (headerLike) score += 900;
        if (labelNear) score += 1200;
        if (topLeftHeaderBand) score += 800;
        if (insideDataRow) score -= 2000;
        return { el, rawText, text, tag, type, width: r.width, height: r.height, top, left, score, insideDataRow, headerLike, labelNear, topLeftHeaderBand, role: String(el.getAttribute?.('role') || '').toLowerCase() };
      })
      .filter((x) => (x.tag === 'input' && x.type === 'checkbox') || x.role === 'checkbox')
      .filter((x) => !x.insideDataRow)
      .filter((x) => x.labelNear || x.topLeftHeaderBand)
      .sort((a, b) => b.score - a.score || a.top - b.top || a.left - b.left);
    const selectAll = selectAllCandidates[0];
    if (!selectAll) {
      mark('download_request_list_select_all_not_found', { row_count: rows.length, force, first_data_row_top: firstDataRowTop, root_top: rootRectForSelectAll.top, root_left: rootRectForSelectAll.left, labels: selectAllLabels.slice(0, 3).map((x) => ({ text: x.text, top: x.top, left: x.left })) });
      await closeRequestListModal();
      return { checked: true, cleared: false, row_count: rows.length, latest_row_text: latestRowText, error: 'select_all_not_found' };
    }
    await clickElement(selectAll.el);
    mark('download_request_list_select_all_clicked', { text: selectAll.rawText || selectAll.tag, top: selectAll.top, left: selectAll.left, score: selectAll.score, header_like: selectAll.headerLike, label_near: selectAll.labelNear, top_left_header: selectAll.topLeftHeaderBand, candidates: selectAllCandidates.slice(0, 5).map((x) => ({ text: x.rawText || x.tag || x.role, top: x.top, left: x.left, score: x.score, header_like: x.headerLike, label_near: x.labelNear, top_left_header: x.topLeftHeaderBand })) });
    await sleep(800);
    const deleteScope = Array.from(new Set([root, document.body])).filter(Boolean);
    const deleteHit = deleteScope.flatMap((scope) => Array.from(scope.querySelectorAll('button,a,[role="button"],span,div')))
      .filter(isVisible)
      .map((el) => {
        const target = clickableOf(el);
        const r = el.getBoundingClientRect();
        const tr = target.getBoundingClientRect();
        const disabled = !!(target.disabled || target.getAttribute?.('aria-disabled') === 'true');
        const rawText = textOf(el) || textOf(target);
        const text = compact(rawText) + ' ' + compact(textOf(target)) + ' ' + compact(String(target.className || ''));
        let score = 0;
        if (/^삭제$/.test(compact(rawText))) score += 700;
        if (/선택삭제|삭제/.test(text)) score += 500;
        if (/다운로드|요청|목록|전체선택/.test(text)) score -= 500;
        if (tr.top < root.getBoundingClientRect().top + 140) score += 100;
        if (tr.left > root.getBoundingClientRect().left + root.getBoundingClientRect().width * 0.45) score += 60;
        return { el: target, disabled, rawText, text, width: Math.max(r.width, tr.width), height: Math.max(r.height, tr.height), top: Math.min(r.top, tr.top), left: Math.min(r.left, tr.left), score };
      })
      .filter((x) => !x.disabled && x.score > 0 && x.width >= 12 && x.height >= 8)
      .sort((a, b) => b.score - a.score || a.top - b.top || b.left - a.left)[0];
    if (!deleteHit) {
      mark('download_request_list_delete_not_found', { row_count: rows.length, force });
      await closeRequestListModal();
      return { checked: true, cleared: false, row_count: rows.length, latest_row_text: latestRowText, error: 'delete_not_found' };
    }
    await clickElement(deleteHit.el);
    mark('download_request_list_delete_clicked', { row_count: rows.length });
    const deleteConfirmed = await clickDeleteRequestConfirmModal(8000);
    if (!deleteConfirmed) {
      await sleep(1200);
      const currentRoots = requestListRoots();
      const currentRoot = currentRoots[0];
      const currentRows = currentRoot ? requestRowsOf(currentRoot) : [];
      const currentText = compact(String(currentRoot?.innerText || document.body?.innerText || ''));
      const looksEmpty = currentRows.length === 0 || /다운로드요청내역이없습니다|요청내역이없습니다|내역이없습니다/.test(currentText);
      if (looksEmpty) {
        mark('download_request_delete_confirm_missing_but_list_empty', { before_row_count: rows.length, current_row_count: currentRows.length });
        await closeRequestListModal();
        return { checked: true, cleared: true, row_count: rows.length, latest_row_text: '' };
      }
      await closeRequestListModal();
      if (rows.length < 45) {
        mark('download_request_delete_confirm_missing_but_below_limit_continue', { row_count: rows.length, current_row_count: currentRows.length });
        return { checked: true, cleared: false, row_count: rows.length, latest_row_text: latestRowText, warning: 'delete_confirm_not_found_but_below_limit' };
      }
      return { checked: true, cleared: false, row_count: rows.length, latest_row_text: latestRowText, error: 'delete_confirm_not_found' };
    }
    await sleep(1200);
    for (let i = 0; i < 3 && hasDeleteRequestConfirmText(); i += 1) {
      const clickedAgain = await clickDeleteRequestConfirmModal(2500);
      if (!clickedAgain) await clickConfirmInAnyModal(2500);
      await sleep(900);
    }
    await clickConfirmInAnyModal(2500);
    await sleep(800);
    const closedAfterDelete = await closeRequestListModal();
    if (!closedAfterDelete && requestListRoots().length) {
      if (isRequestListEmptyNow()) {
        mark('download_request_list_close_after_delete_failed_but_empty', { row_count: rows.length });
        return { checked: true, cleared: true, row_count: rows.length, latest_row_text: '', warning: 'request_list_close_after_delete_failed_but_empty' };
      }
      return { checked: true, cleared: false, row_count: rows.length, latest_row_text: latestRowText, error: 'request_list_close_after_delete_failed' };
    }
    return { checked: true, cleared: true, row_count: rows.length, latest_row_text: '' };
  };
  const clickLatestDownloadWithReopen = async (timeout = 720000, baselineLatestRowText = '') => {
    const started = Date.now();
    const baselineLatestRowCompact = compact(baselineLatestRowText);
    let expectedUnit = 'CREATIVE';
    try { expectedUnit = String(new URL(targetUrl).searchParams.get('adUnit') || 'CREATIVE').toUpperCase(); } catch (e) {}
    const unitLabelPatterns = { CREATIVE: /소재/, CAMPAIGN: /캠페인/, ASSET_GROUP: /[애에]셋그룹|광고그룹/ };
    const rowUnitOf = (rowCompact) => {
      const hits = Object.keys(unitLabelPatterns).filter((u) => unitLabelPatterns[u].test(rowCompact));
      return hits.length === 1 ? hits[0] : '';
    };
    while (Date.now() - started < timeout) {
      if (hasRequestLimitWarning()) {
        const recovery = await recoverFromRequestLimitPopup('download_request_limit_during_wait');
        if (!recovery.ok) {
          mark('download_request_limit_during_wait_failed', { error: recovery.error || '' });
          return false;
        }
        await sleep(1500);
      }
      if (!requestListRoots().length) {
        await openRequestListModal(20000);
      }
      const roots = requestListRoots();
      if (roots.length) {
        const root = roots.sort((a, b) => {
          const ar = a.getBoundingClientRect();
          const br = b.getBoundingClientRect();
          return (ar.width * ar.height) - (br.width * br.height);
        })[0];
        mark('download_request_list_modal_found', { text: textOf(root).slice(0, 180) });
        const rowCandidates = requestRowsOf(root);
        rowCandidates.sort((a, b) => a.top - b.top || a.left - b.left);
        const latestRow = rowCandidates[0];
        if (latestRow) {
          mark('download_request_latest_row_seen', { text: latestRow.rawText.slice(0, 220), top: latestRow.top, left: latestRow.left });
          if (baselineLatestRowCompact && compact(latestRow.rawText) === baselineLatestRowCompact) {
            mark('download_request_latest_row_is_previous', { baseline: baselineLatestRowText.slice(0, 220), latest: latestRow.rawText.slice(0, 220) });
            await closeRequestListModal();
            await sleep(3000);
            continue;
          }
          const rowUnit = rowUnitOf(compact(latestRow.rawText));
          if (rowUnit && rowUnit !== expectedUnit) {
            mark('download_request_latest_row_unit_mismatch', { expected: expectedUnit, row_unit: rowUnit, row: latestRow.rawText.slice(0, 180) });
            await closeRequestListModal();
            await sleep(3000);
            continue;
          }
          if (/준비중/.test(latestRow.text) && !/다운로드/.test(latestRow.text)) {
            mark('download_request_latest_row_still_preparing', { row: latestRow.rawText.slice(0, 180) });
            // 요청 목록 창은 열린 채로 상태가 갱신되지 않으므로 닫았다가 다음 반복에서 다시 연다.
            await closeRequestListModal();
            await sleep(3000);
            continue;
          }
          const rowHits = Array.from(latestRow.el.querySelectorAll('button,a,[role="button"],span,div'))
            .filter(isVisible)
            .map((el) => {
              const r = el.getBoundingClientRect();
              const rawText = textOf(el);
              const text = compact(rawText) + ' ' + compact(String(el.className || ''));
              const tag = String(el.tagName || '').toLowerCase();
              const role = String(el.getAttribute?.('role') || '').toLowerCase();
              return { el, rawText, text, tag, role, width: r.width, height: r.height, top: r.top, left: r.left };
            })
            .filter((x) => /^다운로드$/.test(compact(x.rawText)))
            .filter((x) => x.width >= 20 && x.height >= 8);
          rowHits.sort((a, b) => {
            const ab = (a.tag === 'a' || a.tag === 'button' || a.role === 'button') ? 1 : 0;
            const bb = (b.tag === 'a' || b.tag === 'button' || b.role === 'button') ? 1 : 0;
            return bb - ab || a.top - b.top || a.left - b.left || a.width - b.width;
          });
          const hit = rowHits[0];
          if (hit) {
            const result = await clickElement(hit.el);
            mark('download_request_latest_row_download_clicked', { text: result.text || hit.rawText, tag: result.tag, className: result.className, row: latestRow.rawText.slice(0, 180), top: hit.top, left: hit.left, expected_unit: expectedUnit, row_unit: rowUnit || 'UNKNOWN' });
            await sleep(1200);
            return true;
          }
          mark('download_request_latest_row_download_not_ready', { row: latestRow.rawText.slice(0, 180) });
          await closeRequestListModal();
          await sleep(3000);
          continue;
        }
        await closeRequestListModal();
      }
      await sleep(3000);
    }
    return false;
  };
  if (!location.href.includes('/da/report/performance')) {
    location.href = targetUrl;
    await sleep(5000);
  }
  mark('page_ready', { href: location.href, title: document.title });
  const body = () => String(document.body?.innerText || '');
  if (/로그인|login/i.test(body()) && !/다운로드/i.test(body())) {
    return { ok: false, clicked: false, human_action_required: true, human_action_reason: 'login_required', stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, error: 'login_required', via: 'naver_gfa_performance_report_cdp' };
  }
  if (/조회된내역이없습니다|기간과필터조건을확인|조회내역이없습니다/.test(compact(body()))) {
    mark('gfa_report_no_data_detected');
    return { ok: true, clicked: true, requested: false, skipped: true, gfa_no_data: true, ad_unit: new URLSearchParams(location.search).get('adUnit') || 'CREATIVE', stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: null, via: 'naver_gfa_performance_report_cdp' };
  }
  let baselineListState = { checked: false, cleared: false, row_count: 0, latest_row_text: '' };
  if (clearRequestListAtStart) {
    baselineListState = await clearRequestListIfNeeded(true);
    mark('download_request_list_initial_cleanup_done', { row_count: baselineListState?.row_count || 0, cleared: !!baselineListState?.cleared, error: baselineListState?.error || '', warning: baselineListState?.warning || '' });
    if (!baselineListState?.checked) {
      return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: 'gfa_request_list_not_opened_before_request', via: 'naver_gfa_performance_report_cdp' };
    }
    if ((baselineListState?.row_count || 0) >= 45 && baselineListState?.cleared !== true) {
      return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: String(baselineListState?.error || 'gfa_request_list_force_cleanup_failed_before_request'), via: 'naver_gfa_performance_report_cdp' };
    }
  } else if (skipInitialRequestListCheck) {
    mark('download_request_list_initial_check_skipped');
  } else {
    baselineListState = await clearRequestListIfNeeded(false);
  }
  let baselineLatestRowText = baselineListState?.latest_row_text || '';
  if (!(await ensureRequestListClosed(8000))) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: 'gfa_request_list_modal_not_closed_before_request', via: 'naver_gfa_performance_report_cdp' };
  }
  let requested = await clickText([/다운로드요청(?!목록)/, /downloadrequest(?!list)/i], 20000);
  if (!requested && hasRequestLimitWarning()) {
    mark('download_request_limit_possible_retry_after_cleanup');
    const recovery = await recoverFromRequestLimitPopup('download_request_limit_before_request');
    if (!recovery.ok) {
      return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: recovery.error || 'gfa_request_list_modal_not_closed_after_cleanup', via: 'naver_gfa_performance_report_cdp' };
    }
    baselineLatestRowText = String(recovery.latest_row_text || '');
    requested = await clickText([/다운로드요청(?!목록)/, /downloadrequest(?!list)/i], 20000);
  }
  if (!requested) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: 'gfa_download_request_button_not_found', via: 'naver_gfa_performance_report_cdp' };
  }
  await sleep(1200);
  let confirmed = false;
  if (requestListRoots().length) {
    mark('auto_opened_request_list_detected_before_confirm');
    if (!(await closeRequestListModal())) {
      return { ok: false, clicked: false, requested, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: 'gfa_auto_request_list_not_closed_before_confirm', via: 'naver_gfa_performance_report_cdp' };
    }
    confirmed = true;
    await sleep(3000);
  } else {
    confirmed = await clickDownloadRequestConfirm(15000);
  }
  if (!confirmed && hasRequestLimitWarning()) {
    mark('download_request_confirm_limit_retry_after_cleanup');
    const recovery = await recoverFromRequestLimitPopup('download_request_limit_after_confirm');
    if (!recovery.ok) {
      return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: recovery.error || 'gfa_request_list_modal_not_closed_after_confirm_cleanup', via: 'naver_gfa_performance_report_cdp' };
    }
    baselineLatestRowText = String(recovery.latest_row_text || '');
    requested = await clickText([/다운로드요청(?!목록)/, /downloadrequest(?!list)/i], 20000);
    if (!requested) {
      return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: 'gfa_download_request_button_not_found_after_cleanup', via: 'naver_gfa_performance_report_cdp' };
    }
    confirmed = await clickDownloadRequestConfirm(15000);
  }
  if (!confirmed && /다운로드를요청하시겠습니까|다운로드가능시점/.test(compact(body()))) {
    return { ok: false, clicked: false, requested, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: 'gfa_download_request_confirm_not_found', via: 'naver_gfa_performance_report_cdp' };
  }
  if (confirmed) {
    await sleep(1200);
    if (requestListRoots().length) {
      mark('auto_opened_request_list_detected_after_confirm');
      await closeRequestListModal();
      await sleep(3000);
    } else {
      await clickDownloadRequestStatusConfirm(5000);
    }
  }
  await sleep(3000);
  if (requestListRoots().length) {
    mark('auto_opened_request_list_detected');
    await closeRequestListModal();
    await sleep(3000);
  }
  const downloaded = await clickLatestDownloadWithReopen(720000, baselineLatestRowText);
  return { ok: downloaded, clicked: downloaded, requested, list_clicked: downloaded, baseline_latest_row: baselineLatestRowText.slice(0, 220), stage_log: stageLog, date_from: dateFrom, date_to: dateTo, page_url: location.href, title: document.title, body_sample: body().slice(0, 900), error: downloaded ? null : 'gfa_download_file_button_not_found', via: 'naver_gfa_performance_report_cdp' };
})()
"@
	if ($null -ne $Page) {
		return Invoke-CdpEvaluateOnPage -Page $Page -expression $expression -timeoutMs 3600000
	}
	return Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 3600000
}

function Invoke-AdsSearchwordReportDownload([int]$port, [string]$url, [string]$dateFrom, [string]$dateTo, [bool]$KeepPageAndStepPrev = $false) {
	$urlJson = $url | ConvertTo-Json -Compress
	$dateFromJson = $dateFrom | ConvertTo-Json -Compress
	$dateToJson = $dateTo | ConvertTo-Json -Compress
	$keepPageAndStepPrevJson = $KeepPageAndStepPrev | ConvertTo-Json -Compress
	$trustedFrom = (([string]$dateFrom).Replace("-", ".")).TrimEnd(".")
	$trustedTo = (([string]$dateTo).Replace("-", ".")).TrimEnd(".")
	if (-not [string]::IsNullOrWhiteSpace($trustedFrom)) { $trustedFrom = $trustedFrom + "." }
	if (-not [string]::IsNullOrWhiteSpace($trustedTo)) { $trustedTo = $trustedTo + "." }
	$trustedPrepExpression = @"
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const compact = (v) => norm(v).replace(/\s+/g, '');
  const textOf = (el) => String((el && (el.innerText || el.textContent || el.value)) || '');
  const visible = (el) => !!el && !el.disabled && (el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const clickElement = async (el) => {
    try { el.focus?.(); } catch (e) {}
    try {
      el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
      el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
    } catch (e) {}
    el.click();
    await sleep(900);
    return true;
  };
  const allControls = () => Array.from(document.querySelectorAll('button,a,[role="button"],input,div,span,label')).filter(visible);
  const clickAnyText = async (patterns, timeoutMs = 0) => {
    const deadline = Date.now() + timeoutMs;
    while (true) {
      const hit = allControls().find((el) => {
        const rect = el.getBoundingClientRect();
        if (rect.width < 20 || rect.height < 10 || rect.width > window.innerWidth * 0.9 || rect.height > window.innerHeight * 0.5) return false;
        const hay = compact(textOf(el)) + ' ' + compact(String(el.className || '')) + ' ' + compact(String(el.getAttribute('aria-label') || '')) + ' ' + compact(String(el.getAttribute('title') || ''));
        return patterns.some((re) => re.test(hay));
      });
      if (hit) return await clickElement(hit);
      if (Date.now() >= deadline) return false;
      await sleep(500);
    }
  };
  const isCalendarOpen = () => Array.from(document.querySelectorAll('.calendar_lypop,.DayPicker,[class*="calendar"],[class*="datepicker"]')).some(visible)
    || Array.from(document.querySelectorAll('input')).filter((el) => visible(el) && /\d{4}[.-]\d{2}[.-]\d{2}/.test(String(el.value || ''))).length >= 2;
  const clickDateRangeControl = async () => {
    const candidates = Array.from(document.querySelectorAll('input,button,[role="button"],a,div,span')).filter(visible);
    const hit = candidates.find((el) => /\d{4}[.-]\d{2}[.-]\d{2}/.test(String(el.value || textOf(el) || el.getAttribute('aria-label') || el.getAttribute('title') || '')));
    if (!hit) return false;
    let p = hit;
    for (let i = 0; i < 8 && p; i += 1) {
      const tag = String(p.tagName || '').toLowerCase();
      const role = String(p.getAttribute?.('role') || '').toLowerCase();
      const cls = String(p.className || '');
      const r = p.getBoundingClientRect();
      if ((tag === 'button' || tag === 'a' || role === 'button' || /button|btn|datepicker|calendar|select|dropdown/i.test(cls)) && r.width > 10 && r.height > 10) {
        return await clickElement(p);
      }
      p = p.parentElement;
    }
    return await clickElement(hit);
  };
  const focusDateInput = async (index) => {
    const inputs = Array.from(document.querySelectorAll('input')).filter((el) => visible(el) && !/hidden|checkbox|radio/i.test(String(el.type || '')))
      .filter((el) => /\d{4}[.-]\d{2}[.-]\d{2}|날짜|기간|시작|종료|start|end|from|to/i.test(String(el.value || el.placeholder || el.getAttribute('aria-label') || el.name || el.id || '')))
      .sort((a, b) => {
        const ar = a.getBoundingClientRect();
        const br = b.getBoundingClientRect();
        return ar.top - br.top || ar.left - br.left;
      })
      .slice(0, 2);
    const el = inputs[index];
    if (!el) return { ok: false, values: inputs.map((one) => String(one.value || '')) };
    try { el.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
    try { el.focus?.(); } catch (e) {}
    try { el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window })); } catch (e) {}
    try { el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window })); } catch (e) {}
    try { el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window })); } catch (e) {}
    try { el.select?.(); } catch (e) {}
    try { el.setSelectionRange?.(0, String(el.value || '').length); } catch (e) {}
    await sleep(250);
    return { ok: document.activeElement === el, value: String(el.value || ''), values: inputs.map((one) => String(one.value || '')) };
  };
  let bodyText = document.body?.innerText || '';
  if (/플랫폼이\s*업데이트|새로고침\s*해\s*주세요/.test(bodyText)) {
    await clickAnyText([/^새로고침$/, /새로고침/], 2500);
    await sleep(3500);
    bodyText = document.body?.innerText || '';
  }
  const settingsAlreadyOpen = /보고서\s*항목\s*목록|보고서\s*설정하기/.test(bodyText) && /캠페인|검색어|일별/.test(bodyText);
  const openedSettings = settingsAlreadyOpen || (await clickAnyText([/보고서설정하기/, /보고서설정/, /설정하기/], 4000));
  await sleep(600);
  if (!isCalendarOpen()) {
    await clickDateRangeControl();
    await sleep(700);
  }
  const focus = await focusDateInput(0);
  return { ok: !!focus.ok, openedSettings, calendarOpen: isCalendarOpen(), focus };
})()
"@
	if ($false) {
	try {
		$trustedPrep = @(Invoke-CdpEvaluate -port $port -expression $trustedPrepExpression -timeoutMs 20000) | Select-Object -Last 1
		if ($trustedPrep -and ($trustedPrep.ok -eq $true)) {
			Invoke-CdpTrustedTextInput -port $port -Text $trustedFrom -DelayMs 85
			$trustedFocusToExpression = @"
(async () => {
  const visible = (el) => !!el && !el.disabled && (el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const inputs = Array.from(document.querySelectorAll('input')).filter((el) => visible(el) && !/hidden|checkbox|radio/i.test(String(el.type || '')))
    .filter((el) => /\d{4}[.-]\d{2}[.-]\d{2}|날짜|기간|시작|종료|start|end|from|to/i.test(String(el.value || el.placeholder || el.getAttribute('aria-label') || el.name || el.id || '')))
    .sort((a, b) => {
      const ar = a.getBoundingClientRect();
      const br = b.getBoundingClientRect();
      return ar.top - br.top || ar.left - br.left;
    })
    .slice(0, 2);
  const el = inputs[1];
  if (!el) return { ok: false, values: inputs.map((one) => String(one.value || '')) };
  try { el.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
  try { el.focus?.(); } catch (e) {}
  try { el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window })); } catch (e) {}
  try { el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window })); } catch (e) {}
  try { el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window })); } catch (e) {}
  try { el.select?.(); } catch (e) {}
  try { el.setSelectionRange?.(0, String(el.value || '').length); } catch (e) {}
  await new Promise((resolve) => setTimeout(resolve, 250));
  return { ok: document.activeElement === el, value: String(el.value || ''), values: inputs.map((one) => String(one.value || '')) };
})()
"@
			$trustedFocusTo = @(Invoke-CdpEvaluate -port $port -expression $trustedFocusToExpression -timeoutMs 10000) | Select-Object -Last 1
			if ($trustedFocusTo -and ($trustedFocusTo.ok -eq $true)) {
				Invoke-CdpTrustedTextInput -port $port -Text $trustedTo -DelayMs 85
				Start-Sleep -Milliseconds 400
				$trustedConfirmExpression = @"
(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const compact = (v) => norm(v).replace(/\s+/g, '');
  const visible = (el) => !!el && !el.disabled && (el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const textOf = (el) => String((el && (el.innerText || el.textContent || el.value)) || '');
  const inputs = Array.from(document.querySelectorAll('input')).filter((el) => visible(el) && !/hidden|checkbox|radio/i.test(String(el.type || '')))
    .filter((el) => /\d{4}[.-]\d{2}[.-]\d{2}|날짜|기간|시작|종료|start|end|from|to/i.test(String(el.value || el.placeholder || el.getAttribute('aria-label') || el.name || el.id || '')))
    .sort((a, b) => {
      const ar = a.getBoundingClientRect();
      const br = b.getBoundingClientRect();
      return ar.top - br.top || ar.left - br.left;
    })
    .slice(0, 2);
  const toEl = inputs[1];
  for (const el of inputs) {
    try { el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertReplacementText', data: String(el.value || '') })); } catch (e) {
      try { el.dispatchEvent(new Event('input', { bubbles: true })); } catch (_) {}
    }
    try { el.dispatchEvent(new Event('change', { bubbles: true })); } catch (e) {}
  }
  await sleep(250);
  if (toEl) {
    try { toEl.focus?.(); } catch (e) {}
    try { const len = String(toEl.value || '').length; toEl.setSelectionRange?.(len, len); } catch (e) {}
    await sleep(180);
  }
  const buttons = Array.from(document.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"],span,div')).filter(visible);
  const candidates = buttons
    .map((el) => {
      const rect = el.getBoundingClientRect();
      const txt = compact(textOf(el));
      let score = 0;
      if (/확인|적용|조회|ok|apply/i.test(txt)) score += 300;
      if (/취소|닫기|close|cancel/i.test(txt)) score -= 300;
      if (rect.top >= 180) score += 30;
      if (rect.left >= window.innerWidth * 0.5) score += 30;
      if (rect.width >= 30 && rect.height >= 18) score += 20;
      return { el, rect, txt, score };
    })
    .filter((item) => item.score > 0 && item.rect.width >= 24 && item.rect.height >= 16)
    .sort((a, b) => b.score - a.score || b.rect.top - a.rect.top || b.rect.left - a.rect.left);
  const hit = candidates[0];
  if (!hit) return { ok: false, values: inputs.map((one) => String(one.value || '')) };
  return {
    ok: true,
    text: norm(textOf(hit.el)),
    x: Math.round(hit.rect.left + hit.rect.width / 2),
    y: Math.round(hit.rect.top + hit.rect.height / 2),
    values: inputs.map((one) => String(one.value || '')),
    activeEndInput: document.activeElement === toEl,
  };
})()
"@
				$trustedConfirm = @(Invoke-CdpEvaluate -port $port -expression $trustedConfirmExpression -timeoutMs 10000) | Select-Object -Last 1
				if ($trustedConfirm -and ($trustedConfirm.ok -eq $true)) {
					Invoke-CdpTrustedMouseClick -port $port -X ([double]$trustedConfirm.x) -Y ([double]$trustedConfirm.y)
					Start-Sleep -Milliseconds 1800
				}
			}
		}
	} catch {
		Write-Warn ("trusted date prefill failed: {0}" -f $_.Exception.Message)
	}
	}
	$expression = @"
(async () => {
  const targetUrl = $urlJson;
  const dateFrom = $dateFromJson;
  const dateTo = $dateToJson;
  const keepPageAndStepPrev = $keepPageAndStepPrevJson;
  const stageLog = [];
  const mark = (stage, extra = {}) => { stageLog.push({ stage, ...extra }); };
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const compact = (v) => norm(v).replace(/\s+/g, '');
  const textOf = (el) => String((el && (el.innerText || el.textContent || el.value)) || '');
  const setNativeValue = (el, value, opts = {}) => {
    const emitInput = opts.emitInput !== false;
    const emitChange = !!opts.emitChange;
    const emitBlur = !!opts.emitBlur;
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) desc.set.call(el, value); else el.value = value;
    if (emitInput) el.dispatchEvent(new Event('input', { bubbles: true }));
    if (emitChange) el.dispatchEvent(new Event('change', { bubbles: true }));
    if (emitBlur) el.dispatchEvent(new Event('blur', { bubbles: true }));
  };
  const visible = (el) => !!el && !el.disabled && (el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const controls = () => Array.from(document.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"]'))
    .filter(visible)
    .filter((el) => {
      const t = compact(textOf(el) + ' ' + String(el.className || '') + ' ' + String(el.getAttribute('aria-label') || '') + ' ' + String(el.getAttribute('title') || ''));
      const tag = String(el.tagName || '').toLowerCase();
      return ['button', 'a', 'input'].includes(tag) || String(el.getAttribute('role') || '') === 'button' || /button|btn/.test(t);
    });
  const clickElement = async (el) => {
    try { el.focus?.(); } catch (e) {}
    try {
      el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
      el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
    } catch (e) {}
    el.click();
    await sleep(1200);
    return true;
  };
  const clickByText = async (patterns, timeoutMs = 0) => {
    const deadline = Date.now() + timeoutMs;
    while (true) {
      const hit = controls().find((el) => patterns.some((re) => re.test(compact(textOf(el)) + ' ' + String(el.className || '') + ' ' + String(el.getAttribute('aria-label') || '') + ' ' + String(el.getAttribute('title') || ''))));
      if (hit) return await clickElement(hit);
      if (Date.now() >= deadline) return false;
      await sleep(800);
    }
  };
  const clickAnyText = async (patterns, timeoutMs = 0) => {
    const deadline = Date.now() + timeoutMs;
    while (true) {
      const all = Array.from(document.querySelectorAll('button,a,[role="button"],input,div,span,label')).filter(visible);
      const hit = all.find((el) => {
        const rect = el.getBoundingClientRect();
        if (rect.width < 20 || rect.height < 10 || rect.width > window.innerWidth * 0.9 || rect.height > window.innerHeight * 0.5) return false;
        const hay = compact(textOf(el)) + ' ' + compact(String(el.className || '')) + ' ' + compact(String(el.getAttribute('aria-label') || '')) + ' ' + compact(String(el.getAttribute('title') || ''));
        return patterns.some((re) => re.test(hay));
      });
      if (hit) return await clickElement(hit);
      if (Date.now() >= deadline) return false;
      await sleep(800);
    }
  };
  let bodyText = document.body?.innerText || '';
  const title = document.title || '';
  if (/login|로그인|nid\.naver|권한|보안\s*확인|captcha|캡차/i.test(location.href + ' ' + title + ' ' + bodyText.slice(0, 1500))) {
    mark('login_required');
    return { ok: false, clicked: false, stage_log: stageLog, human_action_required: true, human_action_reason: 'login_required', page_url: location.href, title, error: 'login_required' };
  }
  if (/플랫폼이\s*업데이트|새로고침\s*해\s*주세요/.test(bodyText)) {
    mark('platform_refresh_required');
    const refreshed = await clickByText([/^새로고침$/, /새로고침/], 2500) || await clickAnyText([/^새로고침$/, /새로고침/], 2500);
    mark(refreshed ? 'platform_refresh_clicked' : 'platform_refresh_button_not_found');
    if (refreshed) {
      await sleep(4500);
      bodyText = document.body?.innerText || '';
    }
  }
  for (let i = 0; i < 8; i += 1) {
    bodyText = document.body?.innerText || '';
    if (/검색어\s*보고서|보고서\s*설정하기|다운로드/i.test(bodyText)) {
      mark('page_ready', { attempt: i + 1 });
      break;
    }
    await sleep(500);
  }
  if (!/검색어\s*보고서|보고서\s*설정하기|다운로드/i.test(bodyText)) {
    mark('page_not_ready', { waitedMs: 4000 });
    return { ok: false, clicked: false, stage_log: stageLog, human_action_required: true, human_action_reason: 'ads_report_page_not_ready', page_url: location.href, title, body_sample: bodyText.slice(0, 900), error: 'ads_report_page_not_ready' };
  }
  const dot = (ymd) => {
    const base = String(ymd || '').replace(/-/g, '.').replace(/\.+$/, '');
    return base ? (base + '.') : '';
  };
  const digits = (value) => String(value || '').replace(/\D+/g, '');
  const ymdDigits = (ymd) => String(ymd || '').replace(/\D+/g, '').slice(0, 8);
  const rangeWanted = dot(dateFrom) + '→' + dot(dateTo);
  const visibleDateDigits = () => {
    const out = [];
    const seen = new Set();
    for (const el of Array.from(document.querySelectorAll('input,button,a,[role="button"],div,span')).filter(visible)) {
      const rect = el.getBoundingClientRect();
      if (rect.top < 80 || rect.top > 360 || rect.left < window.innerWidth * 0.45) continue;
      const raw = String(textOf(el) || '');
      const matches = raw.match(/\d{4}[.-]\d{2}[.-]\d{2}\.?/g) || [];
      for (const one of matches) {
        const d = digits(one).slice(0, 8);
        if (d && !seen.has(d)) {
          seen.add(d);
          out.push(d);
        }
      }
    }
    return out;
  };
  const rangeApplied = (value) => {
    const from = ymdDigits(dateFrom);
    const to = ymdDigits(dateTo);
    if (!from || !to) return false;
    const rangeDigits = visibleDateDigits();
    const valueDigits = String(value || '').match(/\d{4}[.-]\d{2}[.-]\d{2}\.?/g)?.map((one) => digits(one).slice(0, 8)) || [];
    const all = new Set([...rangeDigits, ...valueDigits]);
    return all.has(from) && all.has(to);
  };
  let dateApplied = false;
  const isCalendarOpen = () => {
    if (Array.from(document.querySelectorAll('.calendar_lypop,.DayPicker,[class*="calendar"],[class*="datepicker"]')).some(visible)) return true;
    const inputs = Array.from(document.querySelectorAll('input')).filter((el) => visible(el) && !/hidden|checkbox|radio/i.test(String(el.type || '')));
    const dateInputs = inputs
      .filter((el) => /\d{4}[.-]\d{2}[.-]\d{2}|날짜|기간|시작|종료|start|end|from|to/i.test(String(el.value || el.placeholder || el.getAttribute('aria-label') || el.name || el.id || '')))
      .sort((a, b) => {
        const ar = a.getBoundingClientRect();
        const br = b.getBoundingClientRect();
        return ar.top - br.top || ar.left - br.left;
      })
      .slice(0, 2);
    if (dateInputs.length < 2) return false;
    const sameRow = Math.abs(dateInputs[0].getBoundingClientRect().top - dateInputs[1].getBoundingClientRect().top) <= 12;
    const nearbyActions = Array.from(document.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"],span,div'))
      .filter(visible)
      .some((el) => /확인|취소|적용|조회/.test(compact(textOf(el))));
    return sameRow && nearbyActions;
  };
  const getCalendarLayers = () => Array.from(document.querySelectorAll('.calendar_lypop,.DayPicker,[class*="calendar"],[class*="datepicker"]')).filter(visible);
  const clickDateRangeControl = async () => {
    const clickableParent = (el) => {
      let p = el;
      for (let i = 0; i < 8 && p; i += 1) {
        const tag = String(p.tagName || '').toLowerCase();
        const role = String(p.getAttribute?.('role') || '').toLowerCase();
        const cls = String(p.className || '');
        const r = p.getBoundingClientRect();
        if ((tag === 'button' || tag === 'a' || role === 'button' || /button|btn|datepicker|calendar|select|dropdown/i.test(cls)) && r.width > 10 && r.height > 10) return p;
        p = p.parentElement;
      }
      return el;
    };
    const candidates = Array.from(document.querySelectorAll('input,button,[role="button"],a')).filter(visible);
    const datePattern = /\d{4}[.-]\d{2}[.-]\d{2}/;
    let hit = candidates.find((el) => datePattern.test(String(el.value || textOf(el) || el.getAttribute('aria-label') || el.getAttribute('title') || '')));
    if (!hit) {
      const all = Array.from(document.querySelectorAll('div,span,label')).filter(visible);
      hit = all.find((el) => {
        const txt = norm(textOf(el));
        if (!datePattern.test(txt)) return false;
        const r = el.getBoundingClientRect();
        return r.top >= 120 && r.top <= 420 && r.left >= window.innerWidth * 0.45;
      });
    }
    if (!hit) { mark('date_range_control_not_found'); return false; }
    await clickElement(clickableParent(hit));
    await sleep(900);
    mark('date_range_control_clicked');
    return true;
  };
  const describeCalendarElement = (el) => {
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    return {
      tag: String(el.tagName || '').toLowerCase(),
      text: norm(textOf(el)).slice(0, 120),
      cls: String(el.className || '').slice(0, 120),
      aria: String(el.getAttribute?.('aria-label') || '').slice(0, 120),
      title: String(el.getAttribute?.('title') || '').slice(0, 120),
      dataDate: String(el.getAttribute?.('data-date') || el.getAttribute?.('datetime') || '').slice(0, 80),
      rect: { top: Math.round(rect.top), left: Math.round(rect.left), width: Math.round(rect.width), height: Math.round(rect.height) },
    };
  };
  const calendarDiagnostics = (ymd = '') => {
    const m = String(ymd || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
    const monthNeedlesForYmd = m ? [m[1] + '년 ' + String(Number(m[2])) + '월', m[1] + '년 ' + m[2] + '월', m[1] + '.' + m[2]] : [];
    const monthCandidates = Array.from(document.querySelectorAll('.calendar_lypop .DayPicker-Month,.calendar_lypop [class*="Month"],.calendar_lypop table,.calendar_lypop [role="grid"],[class*="calendar"] [class*="month"],[class*="Calendar"] [class*="Month"]'))
      .filter(visible)
      .slice(0, 12)
      .map((el) => ({ ...describeCalendarElement(el), matchesTargetMonth: monthNeedlesForYmd.some((n) => compact(textOf(el)).includes(compact(n))) }));
    const dateCellCandidates = Array.from(document.querySelectorAll('button,[role="button"],td,div,span,a'))
      .filter(visible)
      .filter((el) => {
        const raw = [textOf(el), el.getAttribute?.('aria-label'), el.getAttribute?.('title'), el.getAttribute?.('data-date'), el.getAttribute?.('datetime')].join(' ');
        return /\d{1,2}|[0-9]{4}[.-][0-9]{2}[.-][0-9]{2}/.test(raw);
      })
      .slice(0, 40)
      .map(describeCalendarElement);
    const scrollContainers = Array.from(document.querySelectorAll('.calendar_lypop,[class*="calendar"],[class*="Calendar"],[class*="datepicker"],[class*="DatePicker"],div'))
      .filter(visible)
      .filter((el) => {
        try {
          const style = window.getComputedStyle(el);
          return /(auto|scroll)/i.test(style.overflowY || '') || el.scrollHeight > el.clientHeight + 20;
        } catch (e) { return false; }
      })
      .slice(0, 8)
      .map((el) => {
        const base = describeCalendarElement(el);
        return { ...base, scrollTop: Math.round(el.scrollTop || 0), scrollHeight: Math.round(el.scrollHeight || 0), clientHeight: Math.round(el.clientHeight || 0) };
      });
    return { ymd, monthCandidates, dateCellCandidates, scrollContainers, visibleDateDigits: visibleDateDigits?.() || [] };
  };
  const clickCalendarDate = async (ymd) => {
    const m = String(ymd || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!m) return false;
    const year = m[1];
    const month = String(Number(m[2]));
    const month2 = m[2];
    const day = String(Number(m[3]));
    const attrsNeedles = [ymd, year + '.' + month2 + '.' + m[3], year + '년 ' + month + '월 ' + day + '일', year + '년 ' + month2 + '월 ' + day + '일'];
    const monthNeedles = [year + '년 ' + month + '월', year + '년 ' + month2 + '월', year + '.' + month2];
    const findMonthBlock = () => {
      const monthBlocks = Array.from(document.querySelectorAll('.calendar_lypop .DayPicker-Month,.calendar_lypop [class*="Month"],.calendar_lypop table,.calendar_lypop [role="grid"],[class*="calendar"] [class*="month"],[class*="Calendar"] [class*="Month"]')).filter(visible);
      return monthBlocks.find((el) => {
        const txt = compact((el.textContent || '').slice(0, 2000));
        return monthNeedles.some((n) => txt.includes(compact(n)));
      });
    };
    const scrollIntoMonth = async () => {
      let block = findMonthBlock();
      const scrollParents = Array.from(document.querySelectorAll('.calendar_lypop,[class*="calendar"],[class*="Calendar"],[class*="datepicker"],[class*="DatePicker"],div'))
        .filter(visible)
        .filter((el) => {
          try {
            const style = window.getComputedStyle(el);
            return /(auto|scroll)/i.test(style.overflowY || '') || el.scrollHeight > el.clientHeight + 20;
          } catch (e) { return false; }
        });
      for (let step = 0; !block && step < 14; step += 1) {
        for (const scroller of scrollParents) {
          scroller.scrollTop = Math.min(scroller.scrollHeight, (scroller.scrollTop || 0) + Math.max(120, scroller.clientHeight * 0.7));
        }
        await sleep(250);
        block = findMonthBlock();
      }
      if (!block) { mark('month_block_not_found', { ymd, diagnostics: calendarDiagnostics(ymd) }); return false; }
      try { block.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
      let p = block.parentElement;
      for (let i = 0; i < 6 && p; i += 1) {
        try {
          const style = window.getComputedStyle(p);
          if (/(auto|scroll)/i.test(style.overflowY || '') || p.scrollHeight > p.clientHeight + 20) {
            const rect = block.getBoundingClientRect();
            const parentRect = p.getBoundingClientRect();
            p.scrollTop += rect.top - parentRect.top - parentRect.height / 3;
            break;
          }
        } catch (e) {}
        p = p.parentElement;
      }
      await sleep(500);
      mark('month_detected', { ymd, month: describeCalendarElement(block), diagnostics: calendarDiagnostics(ymd) });
      return true;
    };
    const monthReady = await scrollIntoMonth();
    if (!monthReady) {
      mark('date_click_blocked_month_unverified', { ymd });
      return false;
    }
    const all = Array.from(document.querySelectorAll('button,[role="button"],td,div,span,a'));
    const scored = [];
    for (const el of all) {
      const rect = el.getBoundingClientRect();
      if (!(rect.width >= 8 && rect.height >= 8)) continue;
      const txt = compact(textOf(el));
      if (txt !== day) continue;
      const attrText = compact([
        el.getAttribute('aria-label'),
        el.getAttribute('title'),
        el.getAttribute('data-date'),
        el.getAttribute('datetime'),
        el.className,
      ].join(' '));
      let ancestorText = '';
      let p = el;
      for (let i = 0; i < 8 && p; i += 1) {
        ancestorText += ' ' + compact(textOf(p).slice(0, 1500));
        p = p.parentElement;
      }
      let score = 0;
      if (attrsNeedles.some((n) => attrText.includes(compact(n)))) score += 100;
      if (monthNeedles.some((n) => ancestorText.includes(compact(n)))) score += 50;
      if (rect.top >= 0 && rect.bottom <= window.innerHeight) score += 10;
      if (rect.width >= 10 && rect.height >= 10) score += 5;
      if (rect.left > window.innerWidth * 0.45) score += 5;
      if (/disabled|outside|prev|next/i.test(String(el.className || '') + ' ' + String(el.getAttribute('aria-disabled') || ''))) score -= 100;
      if (score > 0) scored.push({ el, score, top: rect.top, left: rect.left });
    }
    scored.sort((a, b) => b.score - a.score || a.top - b.top || a.left - b.left);
    if (!scored.length) { mark('date_cell_not_found', { ymd, diagnostics: calendarDiagnostics(ymd) }); return false; }
    await clickElement(scored[0].el);
    await sleep(700);
    mark('date_cell_verified', { ymd, picked: describeCalendarElement(scored[0].el), score: scored[0].score });
    mark('date_clicked', { ymd });
    return true;
  };
  const ensureCalendarOpen = async () => {
    if (isCalendarOpen()) return true;
    const opened = await clickDateRangeControl();
    await sleep(700);
    const ok = opened || isCalendarOpen();
    mark(ok ? 'calendar_open' : 'calendar_not_open');
    return ok;
  };
  const readCurrentRange = () => {
    const explicit = norm((document.querySelector('.date_select .btn.select_data,[data-test-id="DateRangeFixedArea_click_toggle"],[class*="DateRange"],[class*="date_range"],[class*="dateRange"]')?.innerText || document.querySelector('.date_select .btn.select_data,[data-test-id="DateRangeFixedArea_click_toggle"],[class*="DateRange"],[class*="date_range"],[class*="dateRange"]')?.textContent || ''));
    if (explicit) return explicit;
    const needles = [dot(dateFrom), dot(dateTo), String(dateFrom || '').replace(/-/g, '.'), String(dateTo || '').replace(/-/g, '.')].filter(Boolean);
    const hit = Array.from(document.querySelectorAll('button,a,[role="button"],input,div,span')).filter(visible).find((el) => {
      const txt = norm(textOf(el));
      return needles.every((n) => compact(txt).includes(compact(n)));
    });
    return norm(textOf(hit));
  };
  const waitForCalendarClose = async () => {
    for (let i = 0; i < 20; i += 1) {
      if (!isCalendarOpen()) {
        mark('calendar_closed_after_confirm', { attempt: i + 1 });
        return true;
      }
      await sleep(200);
    }
    mark('calendar_still_open_after_confirm');
    return false;
  };
  const waitForRangeApplied = async () => {
    let lastRange = '';
    for (let i = 0; i < 24; i += 1) {
      lastRange = readCurrentRange();
      if (rangeApplied(lastRange)) {
        mark('range_visible_after_confirm', { currentRange: lastRange, attempt: i + 1 });
        return { ok: true, currentRange: lastRange };
      }
      await sleep(250);
    }
    mark('range_not_visible_after_confirm', { currentRange: lastRange });
    return { ok: false, currentRange: lastRange };
  };
  let appliedTemplate = null;
  const parseYmdLocal = (ymd) => {
    const m = String(ymd || '').match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!m) return null;
    return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  };
  const formatYmd = (dt) => {
    if (!(dt instanceof Date) || Number.isNaN(dt.getTime())) return '';
    const y = String(dt.getFullYear());
    const m = String(dt.getMonth() + 1).padStart(2, '0');
    const d = String(dt.getDate()).padStart(2, '0');
    return y + '-' + m + '-' + d;
  };
  const addDays = (dt, days) => new Date(dt.getFullYear(), dt.getMonth(), dt.getDate() + days);
  const chooseRangeTemplate = () => {
    const from = parseYmdLocal(dateFrom);
    const to = parseYmdLocal(dateTo);
    if (!from || !to || from > to) return null;
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const yesterday = addDays(today, -1);
    const spanDays = Math.round((to.getTime() - from.getTime()) / 86400000) + 1;
    if (spanDays > 0 && spanDays <= 7 && to <= yesterday) {
      const baseSince = addDays(today, -7);
      const baseUntil = yesterday;
      const shiftDays = Math.round((to.getTime() - baseUntil.getTime()) / 86400000);
      if (shiftDays % 7 === 0) {
        return {
          label: '최근 7일(오늘 제외)',
          since: formatYmd(from),
          until: formatYmd(to),
          baseSince: formatYmd(baseSince),
          baseUntil: formatYmd(baseUntil),
          moveDirection: shiftDays < 0 ? 'prev' : shiftDays > 0 ? 'next' : '',
          moveSteps: Math.abs(shiftDays / 7),
        };
      }
    }
    const monthStart = new Date(today.getFullYear(), today.getMonth(), 1);
    const lastMonthStart = new Date(today.getFullYear(), today.getMonth() - 1, 1);
    const lastMonthEnd = new Date(today.getFullYear(), today.getMonth(), 0);
    const quarterStartMonth = Math.floor(today.getMonth() / 3) * 3;
    const quarterStart = new Date(today.getFullYear(), quarterStartMonth, 1);
    const lastQuarterStart = new Date(today.getFullYear(), quarterStartMonth - 3, 1);
    const lastQuarterEnd = new Date(today.getFullYear(), quarterStartMonth, 0);
    const fixedCandidates = [
      { label: '어제', since: yesterday, until: yesterday },
      { label: '이번달', since: monthStart, until: yesterday },
      { label: '지난달', since: lastMonthStart, until: lastMonthEnd },
      { label: '이번 분기', since: quarterStart, until: yesterday },
      { label: '지난 분기', since: lastQuarterStart, until: lastQuarterEnd },
    ];
    for (const one of fixedCandidates) {
      if (one.since <= from && one.until >= to) {
        return { label: one.label, since: formatYmd(one.since), until: formatYmd(one.until) };
      }
    }
    const rollingCandidates = [
      { label: '최근 7일(오늘 제외)', days: 7 },
      { label: '최근 30일(오늘 제외)', days: 30 },
      { label: '최근 90일(오늘 제외)', days: 90 },
      { label: '최근 365일(오늘 제외)', days: 365 },
    ];
    for (const one of rollingCandidates) {
      const since = addDays(today, -one.days);
      const until = yesterday;
      if (since <= from && until >= to) {
        return { label: one.label, since: formatYmd(since), until: formatYmd(until) };
      }
    }
    return null;
  };
  const clickPeriodMove = async (direction, steps) => {
    const total = Number(steps || 0);
    if (!direction || total <= 0) return true;
    const isPrev = direction === 'prev';
    for (let i = 0; i < total; i += 1) {
      const all = Array.from(document.querySelectorAll('button,a,[role="button"],input,div,span')).filter(visible);
      const candidates = all
        .map((el) => {
          const rect = el.getBoundingClientRect();
          const txt = compact(textOf(el));
          const attr = compact(String(el.getAttribute?.('aria-label') || '') + ' ' + String(el.getAttribute?.('title') || ''));
          let score = 0;
          if (isPrev && /^[<‹〈]$/.test(txt)) score += 300;
          if (!isPrev && /^[>›〉]$/.test(txt)) score += 300;
          if (isPrev && /이전|prev|previous/i.test(attr)) score += 250;
          if (!isPrev && /다음|next/i.test(attr)) score += 250;
          if (rect.top >= 160 && rect.top <= 330) score += 80;
          if (rect.left >= window.innerWidth * 0.65) score += 60;
          if (rect.width >= 24 && rect.width <= 80 && rect.height >= 24 && rect.height <= 80) score += 40;
          if (/접기|다운로드|보고서/.test(txt + attr)) score -= 250;
          return { el, rect, txt, score };
        })
        .filter((item) => item.score > 0)
        .sort((a, b) => b.score - a.score || a.rect.left - b.rect.left);
      if (!candidates.length) {
        mark('date_period_move_button_not_found', { direction, step: i + 1, steps: total });
        return false;
      }
      await clickElement(candidates[0].el);
      await sleep(900);
      mark('date_period_moved', { direction, step: i + 1, steps: total, currentRange: readCurrentRange() });
    }
    return true;
  };
  const templateRangeApplied = (value, template) => {
    if (!template) return false;
    const sinceDigits = ymdDigits(template.since);
    const untilDigits = ymdDigits(template.until);
    const rangeDigits = visibleDateDigits();
    const valueDigits = String(value || '').match(/\d{4}[.-]\d{2}[.-]\d{2}\.?/g)?.map((one) => digits(one).slice(0, 8)) || [];
    const all = new Set([...rangeDigits, ...valueDigits]);
    return !!sinceDigits && !!untilDigits && all.has(sinceDigits) && all.has(untilDigits);
  };
  const applyDateTemplate = async () => {
    const template = chooseRangeTemplate();
    if (!template) {
      mark('date_template_not_available', { dateFrom, dateTo });
      return false;
    }
    if (!isCalendarOpen()) {
      await ensureCalendarOpen();
      await sleep(500);
    }
    const labelCompact = compact(template.label);
    const controls0 = Array.from(document.querySelectorAll('button,a,[role="button"],input,div,span,label')).filter(visible);
    const candidates = controls0
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const txt = compact(textOf(el));
        const attr = compact(String(el.getAttribute?.('aria-label') || '') + ' ' + String(el.getAttribute?.('title') || ''));
        let score = 0;
        if (txt === labelCompact || attr === labelCompact) score += 300;
        if (txt.includes(labelCompact) || attr.includes(labelCompact)) score += 120;
        if (rect.height >= 16 && rect.height <= 70 && rect.width >= 40 && rect.width <= 280) score += 40;
        if (rect.left < window.innerWidth * 0.65) score += 20;
        if (/최근|어제|오늘제외/.test(txt)) score += 20;
        if (rect.height > 120 || rect.width > 420) score -= 200;
        return { el, rect, txt, score };
      })
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score || a.rect.top - b.rect.top || a.rect.left - b.rect.left);
    if (!candidates.length) {
      mark('date_template_button_not_found', { template });
      return false;
    }
    await clickElement(candidates[0].el);
    await sleep(900);
    mark('date_template_clicked', { template, text: norm(textOf(candidates[0].el)) });
    if (template.moveSteps) {
      const moved = await clickPeriodMove(template.moveDirection, template.moveSteps);
      if (!moved) return false;
    }
    let currentRange = readCurrentRange();
    if (templateRangeApplied(currentRange, template)) {
      mark('date_template_range_verified_without_confirm', { template, currentRange });
      appliedTemplate = template;
      return true;
    }
    const dateInputs = Array.from(document.querySelectorAll('input')).filter((el) => visible(el) && !/hidden|checkbox|radio/i.test(String(el.type || '')))
      .filter((el) => /\d{4}[.-]\d{2}[.-]\d{2}|날짜|기간|시작|종료|start|end|from|to/i.test(String(el.value || el.placeholder || el.getAttribute('aria-label') || el.name || el.id || '')))
      .sort((a, b) => {
        const ar = a.getBoundingClientRect();
        const br = b.getBoundingClientRect();
        return ar.top - br.top || ar.left - br.left;
      })
      .slice(0, 2);
    const applied = await clickCalendarConfirm(dateInputs);
    await waitForCalendarClose();
    await sleep(1200);
    currentRange = readCurrentRange();
    const ok = templateRangeApplied(currentRange, template);
    mark(ok ? 'date_template_range_verified' : 'date_template_range_verify_failed', { template, currentRange, applied });
    if (ok) {
      appliedTemplate = template;
      return true;
    }
    return false;
  };
  const findDatePopupRoot = (dateInputs = []) => {
    const seed = dateInputs.find(Boolean) || null;
    let p = seed;
    while (p) {
      try {
        const rect = p.getBoundingClientRect();
        if (rect.width >= 220 && rect.height >= 180) {
          const containsBothInputs = dateInputs.every((input) => input && p.contains(input));
          const hasConfirm = Array.from(p.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"],span,div')).some((el) => visible(el) && /확인/.test(compact(textOf(el))));
          if (containsBothInputs && hasConfirm) return p;
        }
      } catch (e) {}
      p = p.parentElement;
    }
    return getCalendarLayers().sort((a, b) => b.getBoundingClientRect().height - a.getBoundingClientRect().height)[0] || null;
  };
  const describeElement = (el) => {
    if (!el) return null;
    try {
      const rect = el.getBoundingClientRect();
      return {
        tag: String(el.tagName || '').toLowerCase(),
        text: norm(textOf(el)).slice(0, 80),
        className: String(el.className || '').slice(0, 120),
        id: String(el.id || '').slice(0, 80),
        role: String(el.getAttribute?.('role') || '').slice(0, 40),
        value: String(el.value || '').slice(0, 80),
        rect: {
          top: Math.round(rect.top),
          left: Math.round(rect.left),
          width: Math.round(rect.width),
          height: Math.round(rect.height),
        },
      };
    } catch (e) {
      return { tag: String(el.tagName || '').toLowerCase(), text: norm(textOf(el)).slice(0, 80), error: String(e && e.message || e) };
    }
  };
  const getCalendarDebugState = (dateInputs = []) => {
    const layers = getCalendarLayers();
    const popupRoot = findDatePopupRoot(dateInputs);
    const scope = popupRoot || document;
    const confirmCandidates = Array.from(scope.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"],span,div'))
      .filter(visible)
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const txt = compact(textOf(el));
        return {
          text: norm(textOf(el)).slice(0, 40),
          compactText: txt.slice(0, 40),
          tag: String(el.tagName || '').toLowerCase(),
          className: String(el.className || '').slice(0, 80),
          rect: { top: Math.round(rect.top), left: Math.round(rect.left), width: Math.round(rect.width), height: Math.round(rect.height) },
        };
      })
      .filter((item) => item.rect.width >= 30 && item.rect.height >= 18)
      .slice(0, 12);
    const rangeMatches = Array.from(document.querySelectorAll('button,a,[role="button"],input,div,span'))
      .filter(visible)
      .map((el) => norm(textOf(el)))
      .filter(Boolean)
      .filter((txt) => /\d{4}[.]\d{2}[.]\d{2}/.test(txt))
      .slice(0, 6);
    return {
      isCalendarOpen: isCalendarOpen(),
      layerCount: layers.length,
      layers: layers.slice(0, 4).map((el) => describeElement(el)),
      popupRoot: describeElement(popupRoot),
      activeElement: describeElement(document.activeElement),
      currentRange: readCurrentRange(),
      inputs: dateInputs.map((el) => describeElement(el)),
      confirmCandidates,
      rangeMatches,
    };
  };
  const clickCalendarConfirm = async (dateInputs = []) => {
    const popupRoot = findDatePopupRoot(dateInputs);
    const scope = popupRoot || document;
    const popupRect = popupRoot?.getBoundingClientRect?.() || { top: 0, left: 0, width: window.innerWidth, height: window.innerHeight };
    const buttons = Array.from(scope.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"],span,div')).filter(visible);
    const candidates = buttons
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const txt = compact(textOf(el));
        const tag = String(el.tagName || '').toLowerCase();
        let score = 0;
        if (/확인|적용|조회|ok|apply/i.test(txt)) score += 300;
        if (/취소|닫기|close|cancel/i.test(txt)) score -= 300;
        if (/^[<>]$/.test(txt)) score -= 200;
        if (rect.width >= 30 && rect.height >= 18) score += 10;
        if (tag === 'button' || tag === 'a' || tag === 'input') score += 20;
        if (rect.top >= popupRect.top + (popupRect.height * 0.72)) score += 80;
        if (rect.left >= popupRect.left + (popupRect.width * 0.5)) score += 40;
        return { el, rect, txt, score, tag };
      })
      .filter((item) => item.rect.width >= 30 && item.rect.height >= 18)
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score || b.rect.top - a.rect.top || b.rect.left - a.rect.left);
    if (!candidates.length) {
      mark('calendar_confirm_not_found', { popupFound: !!popupRoot, debug: getCalendarDebugState(dateInputs) });
      return false;
    }
    await clickElement(candidates[0].el);
    await sleep(1200);
    mark('calendar_confirm_clicked', { text: norm(textOf(candidates[0].el)), popupFound: !!popupRoot, score: candidates[0].score, tag: candidates[0].tag, debug: getCalendarDebugState(dateInputs) });
    return true;
  };
  const applyDateInputs = async () => {
    const inputs = Array.from(document.querySelectorAll('input')).filter((el) => visible(el) && !/hidden|checkbox|radio/i.test(String(el.type || '')));
    const dateInputs = inputs
      .filter((el) => /\d{4}[.-]\d{2}[.-]\d{2}|날짜|기간|시작|종료|start|end|from|to/i.test(String(el.value || el.placeholder || el.getAttribute('aria-label') || el.name || el.id || '')))
      .sort((a, b) => {
        const ar = a.getBoundingClientRect();
        const br = b.getBoundingClientRect();
        return ar.top - br.top || ar.left - br.left;
      })
      .slice(0, 2);
    if (dateInputs.length >= 2) {
      mark('date_header_inputs_found', { values: dateInputs.map((el) => String(el.value || '')) });
      const waitForInputDigits = async (el, expectedDigits, label) => {
        let lastValue = String(el.value || '');
        for (let i = 0; i < 20; i += 1) {
          lastValue = String(el.value || '');
          if (digits(lastValue).slice(0, 8) === expectedDigits) {
            mark('date_header_input_stable', { target: label, actual: lastValue, attempt: i + 1 });
            return true;
          }
          await sleep(150);
        }
        mark('date_header_input_not_stable', { target: label, actual: lastValue, actualDigits: digits(lastValue), expectedDigits });
        return false;
      };
      const waitForBothInputsVerified = async (fromEl, toEl, requestedFrom, requestedTo) => {
        const expectedFrom = ymdDigits(dateFrom);
        const expectedTo = ymdDigits(dateTo);
        let actualFrom = String(fromEl?.value || '');
        let actualTo = String(toEl?.value || '');
        for (let i = 0; i < 20; i += 1) {
          actualFrom = String(fromEl?.value || '');
          actualTo = String(toEl?.value || '');
          if (digits(actualFrom) === expectedFrom && digits(actualTo) === expectedTo) {
            mark('date_header_inputs_verified_before_confirm', { actualFrom, actualTo, requestedFrom, requestedTo, attempt: i + 1 });
            return true;
          }
          await sleep(150);
        }
        mark('date_header_inputs_verify_failed_before_confirm', { actualFrom, actualTo, requestedFrom, requestedTo });
        return false;
      };
      const commitDateInput = async (el, label) => {
        if (!el) return;
        try { el.focus?.(); } catch (e) {}
        try { el.dispatchEvent(new Event('change', { bubbles: true })); } catch (e) {}
        await sleep(180);
        mark('date_header_input_committed', { target: label, actual: String(el.value || '') });
      };
      const commitDateInputs = async (fromEl, toEl, requestedFrom, requestedTo) => {
        await commitDateInput(fromEl, 'from');
        await commitDateInput(toEl, 'to');
        mark('date_header_inputs_commit_requested', { requestedFrom, requestedTo, actualFrom: String(fromEl?.value || ''), actualTo: String(toEl?.value || '') });
      };
      const focusEndInputForConfirm = async (el) => {
        if (!el) return false;
        try { el.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
        try { el.focus?.(); } catch (e) {}
        try {
          el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
          el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
          el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, view: window }));
        } catch (e) {}
        try {
          const len = String(el.value || '').length;
          el.setSelectionRange?.(len, len);
        } catch (e) {}
        await sleep(180);
        const active = document.activeElement === el;
        mark(active ? 'date_header_to_focused_before_confirm' : 'date_header_to_focus_failed_before_confirm', {
          actual: String(el.value || ''),
          activeTag: String(document.activeElement?.tagName || '').toLowerCase(),
          activeText: norm(textOf(document.activeElement)).slice(0, 60),
        });
        return active;
      };
      const typeTextLikeUser = async (el, value, label) => {
        if (!el) return false;
        try { el.focus?.(); } catch (e) {}
        try { el.select?.(); } catch (e) {}
        try { el.setSelectionRange?.(0, String(el.value || '').length); } catch (e) {}
        try { el.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', code: 'KeyA', ctrlKey: true, bubbles: true, cancelable: true })); } catch (e) {}
        try { el.dispatchEvent(new KeyboardEvent('keyup', { key: 'a', code: 'KeyA', ctrlKey: true, bubbles: true, cancelable: true })); } catch (e) {}
        try { el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Backspace', code: 'Backspace', bubbles: true, cancelable: true })); } catch (e) {}
        setNativeValue(el, '', { emitInput: true, emitChange: false, emitBlur: false });
        try { el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Backspace', code: 'Backspace', bubbles: true, cancelable: true })); } catch (e) {}
        await sleep(120);
        for (const ch of String(value || '')) {
          const key = ch;
          const code = /\d/.test(ch) ? ('Digit' + ch) : (ch === '.' ? 'Period' : '');
          try { el.focus?.(); } catch (e) {}
          try { el.dispatchEvent(new KeyboardEvent('keydown', { key, code, bubbles: true, cancelable: true })); } catch (e) {}
          let canceled = false;
          try {
            canceled = !el.dispatchEvent(new InputEvent('beforeinput', { data: ch, inputType: 'insertText', bubbles: true, cancelable: true }));
          } catch (e) {}
          if (!canceled) {
            try {
              const start = Number.isFinite(el.selectionStart) ? el.selectionStart : String(el.value || '').length;
              const end = Number.isFinite(el.selectionEnd) ? el.selectionEnd : start;
              const current = String(el.value || '');
              const next = current.slice(0, start) + ch + current.slice(end);
              setNativeValue(el, next, { emitInput: false, emitChange: false, emitBlur: false });
              try { el.setSelectionRange?.(start + ch.length, start + ch.length); } catch (e) {}
            } catch (e) {
              setNativeValue(el, String(el.value || '') + ch, { emitInput: false, emitChange: false, emitBlur: false });
            }
            try { el.dispatchEvent(new InputEvent('input', { data: ch, inputType: 'insertText', bubbles: true })); } catch (e) {
              try { el.dispatchEvent(new Event('input', { bubbles: true })); } catch (_) {}
            }
          }
          try { el.dispatchEvent(new KeyboardEvent('keyup', { key, code, bubbles: true, cancelable: true })); } catch (e) {}
          await sleep(85);
        }
        mark('date_header_typed_like_user', { target: label, requested: value, actual: String(el.value || '') });
        return true;
      };
      const typeDate = async (el, value, label) => {
        const expectedDigits = digits(value).slice(0, 8);
        try { el.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
        try { el.focus?.(); } catch (e) {}
        try { el.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true, view: window })); } catch (e) {}
        try { el.select?.(); } catch (e) {}
        try { el.setSelectionRange?.(0, String(el.value || '').length); } catch (e) {}
        try { el.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', code: 'KeyA', ctrlKey: true, bubbles: true, cancelable: true })); } catch (e) {}
        try { el.dispatchEvent(new KeyboardEvent('keyup', { key: 'a', code: 'KeyA', ctrlKey: true, bubbles: true, cancelable: true })); } catch (e) {}
        try { el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Backspace', code: 'Backspace', bubbles: true, cancelable: true })); } catch (e) {}
        try { el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Backspace', code: 'Backspace', bubbles: true, cancelable: true })); } catch (e) {}
        try { el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', code: 'Delete', bubbles: true, cancelable: true })); } catch (e) {}
        try { el.dispatchEvent(new KeyboardEvent('keyup', { key: 'Delete', code: 'Delete', bubbles: true, cancelable: true })); } catch (e) {}
        await typeTextLikeUser(el, value, label);
        await waitForInputDigits(el, expectedDigits, label);
        await sleep(500);
        mark(digits(el.value) === expectedDigits ? 'date_header_input_typed' : 'date_header_input_mismatch', { target: label, requested: value, actual: String(el.value || ''), actualDigits: digits(el.value), expectedDigits });
      };
      const requestedFrom = dot(dateFrom);
      const requestedTo = dot(dateTo);
      let actualFrom = String(dateInputs[0].value || '');
      let actualTo = String(dateInputs[1].value || '');
      let inputsOk = digits(actualFrom) === ymdDigits(dateFrom) && digits(actualTo) === ymdDigits(dateTo);
      if (inputsOk) {
        mark('date_header_inputs_prefilled_by_cdp', { actualFrom, actualTo, requestedFrom, requestedTo });
      } else {
        await typeDate(dateInputs[0], requestedFrom, 'from');
        await commitDateInput(dateInputs[0], 'from_before_to');
      }
      const fromAfterCommit = String(dateInputs[0].value || '');
      if (digits(fromAfterCommit) !== ymdDigits(dateFrom)) {
        mark('date_header_from_commit_failed_before_to', { actualFrom: fromAfterCommit, requestedFrom });
        return false;
      }
      if (!inputsOk) {
        await typeDate(dateInputs[1], requestedTo, 'to');
      }
      actualFrom = String(dateInputs[0].value || '');
      actualTo = String(dateInputs[1].value || '');
      inputsOk = digits(actualFrom) === ymdDigits(dateFrom) && digits(actualTo) === ymdDigits(dateTo);
      if (!inputsOk && digits(actualFrom) !== ymdDigits(dateFrom) && digits(actualTo) === ymdDigits(dateTo)) {
        mark('date_header_from_rewrite_after_to', { actualFrom, actualTo, requestedFrom, requestedTo });
        return false;
      }
      mark(inputsOk ? 'date_header_inputs_typed' : 'date_header_input_verify_failed', { actualFrom, actualTo, requestedFrom, requestedTo });
      if (!inputsOk) return false;
      const inputsVerified = await waitForBothInputsVerified(dateInputs[0], dateInputs[1], requestedFrom, requestedTo);
      if (!inputsVerified) return false;
      await commitDateInputs(dateInputs[0], dateInputs[1], requestedFrom, requestedTo);
      const inputsVerifiedAfterCommit = await waitForBothInputsVerified(dateInputs[0], dateInputs[1], requestedFrom, requestedTo);
      mark(inputsVerifiedAfterCommit ? 'date_header_inputs_verified_after_commit' : 'date_header_inputs_verify_failed_after_commit', { actualFrom: String(dateInputs[0].value || ''), actualTo: String(dateInputs[1].value || ''), requestedFrom, requestedTo });
      if (!inputsVerifiedAfterCommit) return false;
      await focusEndInputForConfirm(dateInputs[1]);
      const popupRootBeforeConfirm = findDatePopupRoot(dateInputs);
      const calendarStillUsable = isCalendarOpen() || !!popupRootBeforeConfirm;
      mark('calendar_state_before_confirm', { debug: getCalendarDebugState(dateInputs), calendarStillUsable });
      if (!calendarStillUsable) {
        mark('calendar_closed_before_confirm', { debug: getCalendarDebugState(dateInputs), calendarStillUsable });
        return false;
      }
      const applied = await clickCalendarConfirm(dateInputs);
      await waitForCalendarClose();
      await sleep(1200);
      mark(applied ? 'date_header_inputs_applied' : 'date_header_input_apply_button_missing');
      if (!applied) return false;
      const afterConfirm = await waitForRangeApplied();
      return !!afterConfirm.ok;
    }
    mark('date_header_inputs_not_found');
    return false;
  };
  const bodyTextBeforeSettings = document.body?.innerText || '';
  const settingsAlreadyOpen = /보고서\s*항목\s*목록|보고서\s*설정하기/.test(bodyTextBeforeSettings) && /캠페인|검색어|일별/.test(bodyTextBeforeSettings);
  const reportSettingsOpened = settingsAlreadyOpen || (await clickByText([/보고서설정하기/, /보고서설정/, /설정하기/], 5000))
    || (await clickAnyText([/보고서설정하기/, /보고서설정/, /설정하기/], 5000));
  mark(reportSettingsOpened ? 'report_settings_opened' : 'report_settings_not_found', { settingsAlreadyOpen });
  await sleep(1200);
  if (!reportSettingsOpened) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, human_action_required: true, human_action_reason: 'ads_report_settings_not_opened', page_url: location.href, title, body_sample: (document.body?.innerText || '').slice(0, 900), error: 'ads_report_settings_not_opened' };
  }
  const ensureReportColumnChecked = async (labelText) => {
    const labelCompact = compact(labelText);
    const checkedState = (node) => {
      if (!node) return false;
      const ariaChecked = String(node.getAttribute?.('aria-checked') || '').toLowerCase();
      const ariaSelected = String(node.getAttribute?.('aria-selected') || '').toLowerCase();
      const ariaPressed = String(node.getAttribute?.('aria-pressed') || '').toLowerCase();
      if (ariaChecked === 'true' || ariaSelected === 'true' || ariaPressed === 'true') return true;
      if (node.tagName === 'INPUT' && /checkbox|radio/i.test(String(node.type || ''))) return !!node.checked;
      const cls = String(node.className || '');
      return /(^|[-_\s])(checked|selected|active|on)([-_\s]|$)/i.test(cls);
    };
    const findControl = () => {
      const all = Array.from(document.querySelectorAll('label,li,tr,div,span,button,[role="checkbox"],input[type="checkbox"]')).filter(visible);
      const rows = all
        .map((el) => {
          const txt = compact(textOf(el));
          const rect = el.getBoundingClientRect();
          let score = 0;
          if (txt === labelCompact) score += 400;
          if (txt.includes(labelCompact)) score += 180;
          if (/보고서항목목록|보고서설정하기|캠페인|광고그룹|검색어|일별/.test(txt)) score += 20;
          if (rect.width > 20 && rect.width < 900 && rect.height > 10 && rect.height < 120) score += 20;
          if (rect.top >= 80 && rect.top <= window.innerHeight - 20) score += 20;
          return { el, txt, rect, score };
        })
        .filter((x) => x.score > 0)
        .sort((a, b) => b.score - a.score || a.rect.top - b.rect.top || a.rect.left - b.rect.left);
      for (const row of rows) {
        let scope = row.el;
        for (let i = 0; i < 5 && scope; i += 1) {
          const scopeText = compact(textOf(scope));
          if (scopeText.includes(labelCompact)) {
            const control = scope.matches?.('input[type="checkbox"],[role="checkbox"],button[aria-checked],[aria-pressed]')
              ? scope
              : scope.querySelector?.('input[type="checkbox"],[role="checkbox"],button[aria-checked],[aria-pressed]');
            if (control) return { row: scope, control };
          }
          scope = scope.parentElement;
        }
        return { row: row.el, control: row.el };
      }
      return null;
    };
    const hit = findControl();
    if (!hit) {
      mark('report_column_not_found', { label: labelText });
      return false;
    }
    const selected = checkedState(hit.control) || checkedState(hit.row);
    if (hit.control === hit.row && !selected && compact(textOf(hit.row)) === labelCompact) {
      mark('report_column_selected_chip_visible', { label: labelText, text: norm(textOf(hit.row)).slice(0, 120) });
      return true;
    }
    if (!selected) {
      await clickElement(hit.control || hit.row);
      await sleep(700);
    }
    const selectedAfter = checkedState(hit.control) || checkedState(hit.row);
    mark(selectedAfter ? 'report_column_checked' : 'report_column_check_unverified', { label: labelText, wasSelected: selected, text: norm(textOf(hit.row)).slice(0, 120) });
    return selectedAfter;
  };
  const dailyColumnReady = await ensureReportColumnChecked('일별');
  if (!dailyColumnReady) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, human_action_required: true, human_action_reason: 'ads_report_daily_column_not_selected', page_url: location.href, title, body_sample: (document.body?.innerText || '').slice(0, 900), error: 'ads_report_daily_column_not_selected' };
  }
  if (keepPageAndStepPrev) {
    const moved = await clickPeriodMove('prev', 1);
    await sleep(700);
    const movedRange = readCurrentRange();
    dateApplied = moved && rangeApplied(movedRange);
    mark(dateApplied ? 'date_period_prev_range_verified' : 'date_period_prev_range_verify_failed', { currentRange: movedRange });
    if (!dateApplied) {
      return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, date_applied: false, current_range: movedRange, expected_range: rangeWanted, human_action_required: true, human_action_reason: 'ads_report_date_not_applied', page_url: location.href, title, body_sample: (document.body?.innerText || '').slice(0, 900), error: 'ads_report_date_not_applied' };
    }
  }
  if (!dateApplied) {
    await ensureCalendarOpen();
    await sleep(800);
  }
  if (!dateApplied) {
    dateApplied = await applyDateTemplate();
  }
  if (!dateApplied) {
    dateApplied = await applyDateInputs();
    if (dateApplied) {
      const inputRange = readCurrentRange();
      if (rangeApplied(inputRange)) {
        mark('date_inputs_range_verified', { currentRange: inputRange });
      } else {
        mark('date_inputs_verify_failed', { currentRange: inputRange });
        dateApplied = false;
      }
    }
  }
  const currentRange = readCurrentRange();
  dateApplied = dateApplied && (rangeApplied(currentRange) || templateRangeApplied(currentRange, appliedTemplate));
  mark(dateApplied ? 'range_verified' : 'range_verify_failed', { currentRange });
  if (!dateApplied && String(dateFrom || '') !== String(dateTo || '')) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, date_applied: false, current_range: currentRange, expected_range: rangeWanted, human_action_required: true, human_action_reason: 'ads_report_date_not_applied', page_url: location.href, title, body_sample: (document.body?.innerText || '').slice(0, 900), error: 'ads_report_date_not_applied' };
  }
  if (!dateApplied && String(dateFrom || '') === String(dateTo || '')) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, date_applied: false, current_range: currentRange, expected_range: rangeWanted, human_action_required: true, human_action_reason: 'ads_report_date_not_applied', page_url: location.href, title, body_sample: (document.body?.innerText || '').slice(0, 900), error: 'ads_report_date_not_applied' };
  }
  bodyText = document.body?.innerText || '';
  const clicked = (await clickByText([/^다운로드$/, /다운로드/, /download/i], 8000))
    || (await clickAnyText([/^다운로드$/, /다운로드/, /download/i], 5000));
  await sleep(1200);
  mark(clicked ? 'download_clicked' : 'download_button_not_found');
  const button_sample = controls().slice(0, 30).map((el) => norm(textOf(el)).slice(0, 80)).filter(Boolean);
  return { ok: clicked, clicked, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, current_range: currentRange, date_applied: dateApplied, expected_range: rangeWanted, human_action_required: false, page_url: location.href, title, body_sample: bodyText.slice(0, 900), button_sample, error: clicked ? null : 'ads_searchword_download_button_not_found', via: 'naver_ads_searchword_report_cdp' };
})()
"@
	$evaluated = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 90000) | Select-Object -Last 1
	Write-Output -NoEnumerate $evaluated
}

function Invoke-AdsSearchwordReportDownload7DayStep([int]$port, [string]$url, [string]$dateFrom, [string]$dateTo, [bool]$StepPrevOnly = $false) {
	$urlJson = $url | ConvertTo-Json -Compress
	$dateFromJson = $dateFrom | ConvertTo-Json -Compress
	$dateToJson = $dateTo | ConvertTo-Json -Compress
	$stepPrevOnlyJson = $StepPrevOnly | ConvertTo-Json -Compress
	$expression = @"
(async () => {
  const targetUrl = $urlJson;
  const dateFrom = $dateFromJson;
  const dateTo = $dateToJson;
  const stepPrevOnly = $stepPrevOnlyJson;
  const stageLog = [];
  const mark = (stage, extra = {}) => {
    const entry = { stage, ...extra, ts: new Date().toISOString(), href: location.href, scrollY: Math.round(window.scrollY || 0) };
    stageLog.push(entry);
    try {
      window.__erp2AdsSearchwordDebug = {
        updatedAt: entry.ts,
        stage,
        stage_log: stageLog.slice(-80),
        date_from: dateFrom,
        date_to: dateTo,
        page_url: location.href,
        title: document.title || '',
        body_sample: String(document.body?.innerText || '').slice(0, 900),
      };
    } catch (e) {}
    return entry;
  };
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const compact = (v) => norm(v).replace(/\s+/g, '');
  const textOf = (el) => String((el && (el.innerText || el.textContent || el.value)) || '');
  const visible = (el) => !!el && !el.disabled && (el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const digits = (value) => String(value || '').replace(/\D+/g, '').slice(0, 8);
  const wantedFrom = digits(dateFrom);
  const wantedTo = digits(dateTo);
  const pageText = () => norm(document.body?.innerText || '');
  const clickElement = async (el, delayMs = 900) => {
    if (!el) return false;
    try { el.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
    try { el.focus?.(); } catch (e) {}
    try {
      el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
      el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
    } catch (e) {}
    try { el.click(); } catch (e) { return false; }
    await sleep(delayMs);
    return true;
  };
  const clickElementNoScroll = async (el, delayMs = 700) => {
    if (!el) return false;
    try { el.focus?.({ preventScroll: true }); } catch (e) {}
    try {
      el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
      el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
    } catch (e) {}
    try { el.click(); } catch (e) { return false; }
    await sleep(delayMs);
    return true;
  };
  const controls = () => Array.from(document.querySelectorAll('button,a,[role="button"],input,div,span,label')).filter(visible);
  const describeUiElement = (el) => {
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    return {
      tag: String(el.tagName || '').toLowerCase(),
      text: norm(textOf(el)).slice(0, 160),
      cls: String(el.className || '').slice(0, 120),
      aria: String(el.getAttribute?.('aria-label') || '').slice(0, 120),
      title: String(el.getAttribute?.('title') || '').slice(0, 120),
      rect: { top: Math.round(rect.top), left: Math.round(rect.left), width: Math.round(rect.width), height: Math.round(rect.height) },
    };
  };
  const collectDateStrategyDiagnostics = () => {
    const all = controls();
    const templateCandidates = all
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const hay = compact(textOf(el)) + ' ' + compact(String(el.getAttribute?.('aria-label') || '')) + ' ' + compact(String(el.getAttribute?.('title') || '')) + ' ' + compact(String(el.className || ''));
        let score = 0;
        if (/최근/.test(hay)) score += 160;
        if (/7일|7\s*일|일주일|week/i.test(hay)) score += 140;
        if (/오늘제외|오늘\s*제외|excludingtoday/i.test(hay)) score += 80;
        if (/어제|이번달|지난달|기간|날짜/.test(hay)) score += 30;
        if (rect.width > 20 && rect.height > 10 && rect.width < window.innerWidth * 0.9) score += 10;
        return { ...describeUiElement(el), score };
      })
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score)
      .slice(0, 20);
    const rangeCandidates = all
      .map(describeUiElement)
      .filter((item) => /\d{4}[.-]\d{2}[.-]\d{2}/.test(item?.text || ''))
      .slice(0, 12);
    const scrollContainers = Array.from(document.querySelectorAll('[class*="calendar"],[class*="Calendar"],[class*="datepicker"],[class*="DatePicker"],div'))
      .filter(visible)
      .filter((el) => {
        try {
          const style = window.getComputedStyle(el);
          return /(auto|scroll)/i.test(style.overflowY || '') || el.scrollHeight > el.clientHeight + 20;
        } catch (e) { return false; }
      })
      .slice(0, 8)
      .map((el) => ({ ...describeUiElement(el), scrollTop: Math.round(el.scrollTop || 0), scrollHeight: Math.round(el.scrollHeight || 0), clientHeight: Math.round(el.clientHeight || 0) }));
    return { templateCandidates, rangeCandidates, scrollContainers, visibleDateDigits: visibleDateDigits() };
  };
  const visibleDateDigits = () => {
    const out = [];
    const seen = new Set();
    for (const el of controls()) {
      const rect = el.getBoundingClientRect();
      if (rect.top < 80 || rect.top > 360 || rect.left < window.innerWidth * 0.42) continue;
      const raw = String(textOf(el) || '');
      const matches = raw.match(/\d{4}[.-]\d{2}[.-]\d{2}\.?/g) || [];
      for (const one of matches) {
        const d = digits(one);
        if (d && !seen.has(d)) {
          seen.add(d);
          out.push(d);
        }
      }
    }
    return out;
  };
  const readCurrentRange = () => {
    const candidates = controls()
      .map((el) => norm(textOf(el)))
      .filter((txt) => /\d{4}[.-]\d{2}[.-]\d{2}/.test(txt))
      .slice(0, 10);
    return candidates.join(' | ');
  };
  const rangeMatchesRequested = () => {
    const found = new Set(visibleDateDigits());
    return !!wantedFrom && !!wantedTo && found.has(wantedFrom) && found.has(wantedTo);
  };
  const clickText = async (patterns, timeoutMs = 4000, label = 'text') => {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() <= deadline) {
      const candidates = controls()
        .map((el) => {
          const rect = el.getBoundingClientRect();
          const hay = compact(textOf(el)) + ' ' + compact(String(el.getAttribute?.('aria-label') || '')) + ' ' + compact(String(el.getAttribute?.('title') || '')) + ' ' + compact(String(el.className || ''));
          const text = norm(textOf(el));
          const isOversized = rect.width > 700 || rect.height > 180 || rect.width > window.innerWidth * 0.85 || rect.height > window.innerHeight * 0.35;
          let score = 0;
          if (patterns.some((re) => re.test(hay))) score += 300;
          if (/취소|닫기|close|cancel/i.test(hay)) score -= 300;
          if (rect.width >= 20 && rect.height >= 10) score += 10;
          if (isOversized || text.length > 300) score -= 500;
          return { el, score, hay, info: describeUiElement(el) };
        })
        .filter((item) => item.score > 0)
        .sort((a, b) => b.score - a.score);
      const hit = candidates[0]?.el;
      if (hit) return clickElement(hit);
      await sleep(400);
    }
    mark(label + '_not_found', { diagnostics: collectDateStrategyDiagnostics() });
    return false;
  };
  const clickDownloadButton = async () => {
    const candidates = controls()
      .map((el) => {
        const info = describeUiElement(el);
        const rect = el.getBoundingClientRect();
        const tag = String(el.tagName || '').toLowerCase();
        const role = String(el.getAttribute?.('role') || '').toLowerCase();
        const text = norm(textOf(el));
        const hay = compact(text) + ' ' + compact(String(el.getAttribute?.('aria-label') || '')) + ' ' + compact(String(el.getAttribute?.('title') || '')) + ' ' + compact(String(el.className || ''));
        const isOversized = rect.width > 260 || rect.height > 80 || rect.width > window.innerWidth * 0.3 || rect.height > window.innerHeight * 0.15;
        let score = 0;
        if (/^다운로드$|^download$/i.test(text)) score += 700;
        else if (/다운로드|download/i.test(hay)) score += 260;
        if (tag === 'button' || tag === 'a' || role === 'button') score += 160;
        if (/ad-cms-btn|btn|button/i.test(String(el.className || ''))) score += 80;
        if (rect.top >= 180 && rect.top <= 340) score += 70;
        if (rect.left >= window.innerWidth * 0.3) score += 30;
        if (text.length > 30 || /저장\s*다운로드|보고서\s*형식/.test(text)) score -= 420;
        if (isOversized) score -= 600;
        return { el, score, info };
      })
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score);
    mark('download_button_candidates', { candidates: candidates.slice(0, 8).map((item) => ({ ...item.info, score: item.score })) });
    const hit = candidates[0];
    if (!hit) return false;
    mark('download_button_candidate_clicked', { candidate: hit.info, score: hit.score });
    try { hit.el.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
    try { hit.el.focus?.(); } catch (e) {}
    setTimeout(() => {
      try {
        hit.el.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window }));
        hit.el.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, view: window }));
        hit.el.click();
      } catch (e) {}
    }, 0);
    return true;
  };
  const clickDownloadConfirmIfNeeded = async () => {
    const before = pageText();
    if (!/계속|확인|동의|다운로드.*하시겠|다운로드.*진행|download/i.test(before)) {
      mark('download_confirm_not_detected', { bodySample: before.slice(0, 350) });
      return false;
    }
    const candidates = controls()
      .map((el) => {
        const info = describeUiElement(el);
        const rect = el.getBoundingClientRect();
        const tag = String(el.tagName || '').toLowerCase();
        const role = String(el.getAttribute?.('role') || '').toLowerCase();
        const text = norm(textOf(el));
        const hay = compact(text) + ' ' + compact(String(el.getAttribute?.('aria-label') || '')) + ' ' + compact(String(el.getAttribute?.('title') || '')) + ' ' + compact(String(el.className || ''));
        let score = 0;
        if (/^확인$|^다운로드$|^계속$|^동의$|^ok$|^confirm$/i.test(text)) score += 500;
        if (/확인|다운로드|계속|동의|ok|confirm/i.test(hay)) score += 160;
        if (tag === 'button' || tag === 'a' || role === 'button') score += 140;
        if (/취소|닫기|cancel|close/i.test(hay)) score -= 500;
        if (rect.width > 260 || rect.height > 100 || text.length > 40) score -= 300;
        return { el, score, info };
      })
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score);
    mark('download_confirm_candidates', { candidates: candidates.slice(0, 8).map((item) => ({ ...item.info, score: item.score })) });
    const hit = candidates[0];
    if (!hit) return false;
    mark('download_confirm_clicked', { candidate: hit.info, score: hit.score });
    return clickElement(hit.el, 1200);
  };
  const clickRecent7Template = async () => {
    const patterns = [/최근\s*7\s*일\s*\(?\s*오늘\s*제외\s*\)?/i, /최근\s*7\s*일/i, /7\s*일/i, /일주일/i, /week/i];
    const clicked = await clickText(patterns, 6500, 'recent_7_template');
    if (clicked) return true;
    const diagnostics = collectDateStrategyDiagnostics();
    const best = diagnostics.templateCandidates[0];
    if (best && best.score >= 120) {
      const all = controls();
      const target = all.find((el) => {
        const info = describeUiElement(el);
        return info && info.text === best.text && info.rect.top === best.rect.top && info.rect.left === best.rect.left;
      });
      if (target) {
        mark('recent_7_template_fallback_candidate', { candidate: best, diagnostics });
        return clickElement(target, 900);
      }
    }
    return false;
  };
  const isDateRangePickerOpen = () => /최근\s*7\s*일|최근7일|어제|이번주|지난주|이번달|지난달|최근\s*30\s*일|최근\s*90\s*일/.test(pageText());
  const clickDateRangeConfirm = async () => {
    if (!isDateRangePickerOpen()) {
      mark('date_range_confirm_skipped_picker_not_open', { currentRange: readCurrentRange(), visibleDateDigits: visibleDateDigits() });
      return false;
    }
    const pickerRoots = controls()
      .map((el) => {
        let cur = el;
        for (let i = 0; cur && i < 6; i += 1, cur = cur.parentElement) {
          const txt = norm(textOf(cur));
          if (/최근\s*7\s*일|최근7일|어제|이번주|지난주|이번달|지난달/.test(txt) && /확인|적용|조회/.test(txt)) return cur;
        }
        return null;
      })
      .filter(Boolean);
    const scope = pickerRoots[0] || document;
    const scopeRect = scope.getBoundingClientRect?.() || { top: 0, left: 0, width: window.innerWidth, height: window.innerHeight };
    const candidates = Array.from(scope.querySelectorAll?.('button,a,[role="button"],input[type="button"],input[type="submit"],span,div') || [])
      .filter(visible)
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const tag = String(el.tagName || '').toLowerCase();
        const role = String(el.getAttribute?.('role') || '').toLowerCase();
        const text = norm(textOf(el));
        const txt = compact(text);
        const cls = compact(String(el.className || ''));
        let score = 0;
        if (/^확인$|^적용$|^조회$|^ok$|^apply$|^confirm$/i.test(txt)) score += 700;
        if (/확인|적용|조회|ok|apply|confirm/i.test(txt)) score += 220;
        if (tag === 'button' || tag === 'a' || tag === 'input' || role === 'button') score += 160;
        if (/ad-cms-btn|btn|button/i.test(cls)) score += 60;
        if (rect.top >= scopeRect.top + scopeRect.height * 0.5) score += 80;
        if (rect.left >= scopeRect.left + scopeRect.width * 0.45) score += 60;
        if (/취소|닫기|cancel|close|다운로드|download/i.test(txt + cls)) score -= 600;
        if (rect.width < 24 || rect.height < 16 || rect.width > 260 || rect.height > 90 || text.length > 30) score -= 250;
        return { el, score, info: describeUiElement(el) };
      })
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score);
    mark('date_range_confirm_candidates', { pickerRoot: describeUiElement(scope), candidates: candidates.slice(0, 8).map((item) => ({ ...item.info, score: item.score })) });
    if (!candidates.length) return false;
    mark('date_range_confirm_clicked', { candidate: candidates[0].info, score: candidates[0].score });
    return clickElementNoScroll(candidates[0].el, 1200);
  };
  const clickDateRangeControl = async () => {
    try { window.scrollTo({ top: 0, left: 0, behavior: 'instant' }); } catch (e) { try { window.scrollTo(0, 0); } catch (_) {} }
    await sleep(200);
    const clickableFor = (el) => {
      let cur = el;
      for (let i = 0; cur && i < 5; i += 1, cur = cur.parentElement) {
        const tag = String(cur.tagName || '').toLowerCase();
        const role = String(cur.getAttribute?.('role') || '').toLowerCase();
        if (tag === 'button' || tag === 'a' || tag === 'input' || tag === 'label' || role === 'button' || cur.onclick || cur.tabIndex >= 0) return cur;
      }
      return el;
    };
    const modalHasTemplate = () => /최근\s*7일|최근7일|어제|이번달|지난달/.test(pageText());
    const candidates = controls()
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const text = norm(textOf(el));
        const isOversized = rect.width > 700 || rect.height > 140 || rect.width > window.innerWidth * 0.85 || rect.height > window.innerHeight * 0.3;
        if (isOversized || text.length > 500) return { el: clickableFor(el), rect, text, score: -1000 };
        const dateCount = Math.min((text.match(/\d{4}[.-]\d{2}[.-]\d{2}\.?/g) || []).length, 2);
        let score = 0;
        if (dateCount > 0) score += dateCount * 220;
        if (/[~\-–]/.test(text)) score += 80;
        if (/기간|날짜|조회\s*기간|일자/.test(text)) score += 60;
        if (rect.top >= 80 && rect.top <= 360) score += 120;
        if (rect.top > window.innerHeight * 0.55) score -= 300;
        if (rect.left >= window.innerWidth * 0.35) score += 40;
        if (rect.width >= 80 && rect.width <= 620 && rect.height >= 18 && rect.height <= 90) score += 50;
        if (/다운로드|보고서\s*항목|검색어\s*보고서|설정하기/.test(text)) score -= 250;
        return { el: clickableFor(el), rect, text, score };
      })
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score || a.rect.top - b.rect.top || b.rect.left - a.rect.left);
    mark('date_range_control_candidates', { candidates: candidates.slice(0, 6).map((item) => ({ text: item.text.slice(0, 120), score: item.score, rect: { top: Math.round(item.rect.top), left: Math.round(item.rect.left), width: Math.round(item.rect.width), height: Math.round(item.rect.height) } })) });
    for (const item of candidates.slice(0, 8)) {
      const clicked = await clickElementNoScroll(item.el, 600);
      if (!clicked) continue;
      for (let i = 0; i < 8; i += 1) {
        if (modalHasTemplate()) return true;
        await sleep(250);
      }
    }
    return false;
  };
  const clickPrevPeriod = async () => {
    const clickableForPointTarget = (el) => {
      let cur = el;
      for (let i = 0; cur && i < 6; i += 1, cur = cur.parentElement) {
        const tag = String(cur.tagName || '').toLowerCase();
        const role = String(cur.getAttribute?.('role') || '').toLowerCase();
        if (tag === 'button' || tag === 'a' || tag === 'input' || role === 'button' || cur.onclick || cur.tabIndex >= 0) return cur;
      }
      return el;
    };
    const clickPointNoScroll = async (point, delayMs = 1200) => {
      const target = document.elementFromPoint(point.x, point.y);
      if (!target) return false;
      try { target.focus?.({ preventScroll: true }); } catch (e) {}
      const eventInit = { bubbles: true, cancelable: true, view: window, clientX: point.x, clientY: point.y };
      try {
        target.dispatchEvent(new MouseEvent('pointerdown', eventInit));
        target.dispatchEvent(new MouseEvent('mousedown', eventInit));
        target.dispatchEvent(new MouseEvent('mouseup', eventInit));
        target.dispatchEvent(new MouseEvent('click', eventInit));
      } catch (e) {
        try { target.click?.(); } catch (_) { return false; }
      }
      await sleep(delayMs);
      return true;
    };
    const dateRangeItems = controls()
      .map((el) => ({ el, rect: el.getBoundingClientRect(), text: norm(textOf(el)), info: describeUiElement(el) }))
      .filter((item) => {
        const matches = item.text.match(/\d{4}[.-]\d{2}[.-]\d{2}\.?/g) || [];
        return matches.length >= 2
          && item.rect.top >= 120
          && item.rect.top <= 520
          && item.rect.left >= Math.min(220, window.innerWidth * 0.25)
          && item.rect.width >= 80
          && item.rect.width <= 720
          && item.rect.height >= 20
          && item.rect.height <= 90;
      })
      .sort((a, b) => a.rect.width - b.rect.width || b.rect.left - a.rect.left);
    const rangeRect = dateRangeItems[0]?.rect || null;
    const firstDateTextLeft = rangeRect ? Math.min(
      ...controls()
        .map((el) => ({ rect: el.getBoundingClientRect(), text: norm(textOf(el)) }))
        .filter((item) => {
          const matches = item.text.match(/\d{4}[.-]\d{2}[.-]\d{2}\.?/g) || [];
          return matches.length === 1
            && item.rect.left >= rangeRect.left
            && item.rect.left <= rangeRect.right
            && item.rect.top <= rangeRect.bottom
            && item.rect.bottom >= rangeRect.top;
        })
        .map((item) => item.rect.left)
    ) : Infinity;
    const candidates = controls()
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const rawText = norm(textOf(el));
        const txt = compact(rawText);
        const attr = compact(String(el.getAttribute?.('aria-label') || '') + ' ' + String(el.getAttribute?.('title') || ''));
        const cls = compact(String(el.className || ''));
        const inPopover = !!el.closest?.('[class*="popover"],[class*="Popover"],[class*="calendar"],[class*="Calendar"],[class*="datepicker"],[class*="DatePicker"]');
        const hasDateText = /\d{4}[.-]\d{2}[.-]\d{2}/.test(rawText);
        const smallButton = rect.width >= 18 && rect.width <= 64 && rect.height >= 18 && rect.height <= 64;
        const directionSignal = /^[<‹〈←]$/.test(txt) || /이전|prev|previous|left/i.test(attr + cls);
        const rightOfDateRange = !!rangeRect
          && rect.left >= rangeRect.right - 8
          && rect.left <= rangeRect.right + 130
          && rect.top <= rangeRect.bottom + 8
          && rect.bottom >= rangeRect.top - 8
          && smallButton;
        const leftOfDateRange = !!rangeRect
          && rect.right >= rangeRect.left - 130
          && rect.right <= rangeRect.left + 12
          && rect.top <= rangeRect.bottom + 8
          && rect.bottom >= rangeRect.top - 8
          && smallButton;
        let score = 0;
        if (!smallButton || hasDateText || txt.length > 20 || inPopover || (!directionSignal && !rightOfDateRange && !leftOfDateRange)) score -= 1000;
        if (/^[<‹〈←]$/.test(txt)) score += 420;
        if (/이전|prev|previous/i.test(attr)) score += 250;
        if (leftOfDateRange) score += 900;
        if (rightOfDateRange) score += 700;
        if (rangeRect && Math.abs((rect.top + rect.bottom) / 2 - (rangeRect.top + rangeRect.bottom) / 2) <= 16) score += 120;
        if (rect.top >= 120 && rect.top <= 520) score += 80;
        if (/ad-cms-btn|btn|button/i.test(cls)) score += 40;
        if (/접기|다운로드|보고서|저장|캘린더|calendar|월|month|다음|next|[>›〉→]/i.test(txt + attr + cls)) score -= 300;
        return { el, rect, txt, attr, cls, inPopover, rightOfDateRange, directionSignal, score, info: describeUiElement(el) };
      })
      .filter((item) => item.score > 0)
      .sort((a, b) => b.score - a.score || a.rect.left - b.rect.left);
    mark('prev_period_candidates', { dateRange: dateRangeItems[0]?.info || null, candidates: candidates.slice(0, 10).map((item) => ({ ...item.info, score: item.score, inPopover: item.inPopover, rightOfDateRange: item.rightOfDateRange, leftOfDateRange: item.leftOfDateRange, directionSignal: item.directionSignal })) });
    if (!candidates.length && rangeRect) {
      const y = Math.round((rangeRect.top + rangeRect.bottom) / 2);
      const rawPoints = [
        ...[12, 24, 38, 54, 74, 96, 120].map((delta) => ({ x: Math.round(rangeRect.left - delta), y, zone: 'left_of_date_range' })),
        ...[8, 16, 24, 34, 46, 60, 78, 96, 116].map((delta) => ({ x: Math.round(rangeRect.right + delta), y, zone: 'right_of_date_range' })),
        ...[8, 16, 24].map((delta) => ({ x: Math.round(rangeRect.right - delta), y, zone: 'inside_right_edge' })),
      ];
      const seenPoints = new Set();
      const points = rawPoints.filter((point) => Number.isFinite(point.x) && !seenPoints.has(point.x + ':' + point.y) && seenPoints.add(point.x + ':' + point.y));
      const pointCandidates = [];
      const rawPointSamples = [];
      for (const point of points) {
        if (point.x < 0) continue;
        const raw = document.elementFromPoint(point.x, point.y);
        const el = clickableForPointTarget(raw);
        if (!el || !visible(el)) continue;
        const rect = el.getBoundingClientRect();
        const text = norm(textOf(el));
        const hay = compact(text) + ' ' + compact(String(el.getAttribute?.('aria-label') || '')) + ' ' + compact(String(el.getAttribute?.('title') || '')) + ' ' + compact(String(el.className || ''));
        const hasDateText = /\d{4}[.-]\d{2}[.-]\d{2}/.test(text);
        const inPopover = !!el.closest?.('[class*="popover"],[class*="Popover"],[class*="calendar"],[class*="Calendar"],[class*="datepicker"],[class*="DatePicker"]');
        const rightOfDateRangePoint = point.x >= rangeRect.right - 30 && point.x <= rangeRect.right + 130 && point.y >= rangeRect.top - 8 && point.y <= rangeRect.bottom + 8;
        const leftOfDateRangePoint = point.x >= rangeRect.left - 130 && point.x <= rangeRect.left + 12 && point.y >= rangeRect.top - 8 && point.y <= rangeRect.bottom + 8;
        rawPointSamples.push({ point, raw: describeUiElement(raw), clickable: describeUiElement(el), hasDateText, inPopover, rightOfDateRangePoint, leftOfDateRangePoint });
        if (hasDateText || inPopover || /다운로드|보고서|저장|접기|다음|next|[>›〉→]/i.test(hay)) continue;
        if ((!rightOfDateRangePoint && !leftOfDateRangePoint) || rect.top > rangeRect.bottom + 8 || rect.bottom < rangeRect.top - 8) continue;
        pointCandidates.push({ el, point, info: describeUiElement(el) });
      }
      mark('prev_period_point_candidates', { dateRange: dateRangeItems[0]?.info || null, firstDateTextLeft: Number.isFinite(firstDateTextLeft) ? Math.round(firstDateTextLeft) : null, rawPointSamples: rawPointSamples.slice(0, 16), candidates: pointCandidates.slice(0, 8).map((item) => ({ point: item.point, ...item.info })) });
      if (pointCandidates.length) {
        mark('prev_period_point_clicked', { point: pointCandidates[0].point, candidate: pointCandidates[0].info });
        return clickPointNoScroll(pointCandidates[0].point, 1200);
      }
      return false;
    }
    if (!candidates.length) return false;
    mark('prev_period_candidate_clicked', { candidate: candidates[0].info, score: candidates[0].score, inPopover: candidates[0].inPopover, rightOfDateRange: candidates[0].rightOfDateRange, directionSignal: candidates[0].directionSignal });
    return clickElementNoScroll(candidates[0].el, 1200);
  };
  const ensureInitialRecent7 = async () => {
    if (rangeMatchesRequested()) {
      mark('initial_range_already_visible', { currentRange: readCurrentRange(), visibleDateDigits: visibleDateDigits() });
      return true;
    }
    const opened = await clickDateRangeControl();
    mark(opened ? 'date_range_control_opened' : 'date_range_control_not_found', { currentRange: readCurrentRange() });
    if (!opened) return false;
    const selected = await clickRecent7Template();
    mark(selected ? 'recent_7_template_clicked' : 'recent_7_template_not_found', { currentRange: readCurrentRange(), diagnostics: collectDateStrategyDiagnostics() });
    if (!selected) return false;
    const confirmed = await clickDateRangeConfirm();
    mark(confirmed ? 'recent_7_confirm_clicked' : 'recent_7_confirm_not_found', { currentRange: readCurrentRange(), pickerOpen: isDateRangePickerOpen(), visibleDateDigits: visibleDateDigits() });
    if (!confirmed) return false;
    for (let i = 0; i < 16; i += 1) {
      const pickerOpen = isDateRangePickerOpen();
      if (!pickerOpen && rangeMatchesRequested()) {
        mark('initial_7day_range_verified_after_confirm', { currentRange: readCurrentRange(), visibleDateDigits: visibleDateDigits(), attempt: i + 1 });
        return true;
      }
      await sleep(300);
    }
    mark('initial_7day_range_ready_for_step_prev', { currentRange: readCurrentRange(), pickerOpen: isDateRangePickerOpen(), visibleDateDigits: visibleDateDigits() });
    return true;
  };
  const stepPrevAndVerify = async () => {
    const maxClicks = 20;
    for (let clickAttempt = 0; clickAttempt < maxClicks; clickAttempt += 1) {
      const beforeRange = readCurrentRange();
      const beforeDigits = visibleDateDigits();
      const moved = await clickPrevPeriod();
      mark(moved ? 'prev_period_clicked' : 'prev_period_button_not_found', { clickAttempt: clickAttempt + 1, beforeRange, beforeDigits, afterClickRange: readCurrentRange(), diagnostics: collectDateStrategyDiagnostics() });
      if (!moved) return false;
      for (let i = 0; i < 8; i += 1) {
        if (rangeMatchesRequested()) {
          mark('prev_period_range_verified', { currentRange: readCurrentRange(), visibleDateDigits: visibleDateDigits(), clickAttempt: clickAttempt + 1, verifyAttempt: i + 1 });
          return true;
        }
        await sleep(300);
      }
      mark('prev_period_click_not_target_yet', { currentRange: readCurrentRange(), visibleDateDigits: visibleDateDigits(), clickAttempt: clickAttempt + 1 });
    }
    mark('prev_period_range_verify_failed', { currentRange: readCurrentRange(), visibleDateDigits: visibleDateDigits(), maxClicks });
    return false;
  };

  const title = document.title || '';
  let bodyText = pageText();
  if (/login|로그인|nid\.naver|권한|보안\s*확인|captcha|캡차/i.test(location.href + ' ' + title + ' ' + bodyText.slice(0, 1500))) {
    mark('login_required');
    return { ok: false, clicked: false, stage_log: stageLog, human_action_required: true, human_action_reason: 'login_required', page_url: location.href, title, error: 'login_required' };
  }
  if (!/검색어\s*보고서|보고서\s*설정하기|다운로드/i.test(bodyText)) {
    for (let i = 0; i < 8; i += 1) {
      await sleep(500);
      bodyText = pageText();
      if (/검색어\s*보고서|보고서\s*설정하기|다운로드/i.test(bodyText)) break;
    }
  }
  if (!/검색어\s*보고서|보고서\s*설정하기|다운로드/i.test(bodyText)) {
    mark('page_not_ready');
    return { ok: false, clicked: false, stage_log: stageLog, human_action_required: true, human_action_reason: 'ads_report_page_not_ready', page_url: location.href, title, body_sample: bodyText.slice(0, 900), error: 'ads_report_page_not_ready' };
  }

  const settingsOpened = /보고서\s*항목\s*목록|보고서\s*설정하기/.test(bodyText) || await clickText([/보고서설정하기/, /보고서설정/, /설정하기/], 5000);
  mark(settingsOpened ? 'report_settings_ready' : 'report_settings_not_found');
  if (!settingsOpened) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, human_action_required: true, human_action_reason: 'ads_report_settings_not_opened', page_url: location.href, title, body_sample: bodyText.slice(0, 900), error: 'ads_report_settings_not_opened' };
  }
  const ensureReportColumnChecked = async (labelText) => {
    const labelCompact = compact(labelText);
    const checkedState = (node) => {
      if (!node) return false;
      const ariaChecked = String(node.getAttribute?.('aria-checked') || '').toLowerCase();
      const ariaSelected = String(node.getAttribute?.('aria-selected') || '').toLowerCase();
      const ariaPressed = String(node.getAttribute?.('aria-pressed') || '').toLowerCase();
      if (ariaChecked === 'true' || ariaSelected === 'true' || ariaPressed === 'true') return true;
      if (node.tagName === 'INPUT' && /checkbox|radio/i.test(String(node.type || ''))) return !!node.checked;
      return /(^|[-_\s])(checked|selected|active|on)([-_\s]|$)/i.test(String(node.className || ''));
    };
    const rows = Array.from(document.querySelectorAll('label,li,tr,div,span,button,[role="checkbox"],input[type="checkbox"]'))
      .filter(visible)
      .map((el) => {
        const txt = compact(textOf(el));
        const rect = el.getBoundingClientRect();
        let score = 0;
        if (txt === labelCompact) score += 400;
        if (txt.includes(labelCompact)) score += 180;
        if (rect.width > 20 && rect.width < 900 && rect.height > 10 && rect.height < 120) score += 20;
        if (rect.top >= 80 && rect.top <= window.innerHeight - 20) score += 20;
        return { el, txt, rect, score };
      })
      .filter((x) => x.score > 0)
      .sort((a, b) => b.score - a.score || a.rect.top - b.rect.top || a.rect.left - b.rect.left);
    for (const row of rows) {
      let scope = row.el;
      for (let i = 0; i < 5 && scope; i += 1) {
        if (compact(textOf(scope)).includes(labelCompact)) {
          const control = scope.matches?.('input[type="checkbox"],[role="checkbox"],button[aria-checked],[aria-pressed]')
            ? scope
            : scope.querySelector?.('input[type="checkbox"],[role="checkbox"],button[aria-checked],[aria-pressed]');
          const target = control || scope;
          const selected = checkedState(target) || checkedState(scope);
          if (!control && !selected && compact(textOf(scope)) === labelCompact) {
            mark('report_column_selected_chip_visible', { label: labelText, text: norm(textOf(scope)).slice(0, 120) });
            return true;
          }
          if (!selected) {
            await clickElement(target);
            await sleep(700);
          }
          const selectedAfter = checkedState(target) || checkedState(scope);
          mark(selectedAfter ? 'report_column_checked' : 'report_column_check_unverified', { label: labelText, wasSelected: selected, text: norm(textOf(scope)).slice(0, 120) });
          return selectedAfter;
        }
        scope = scope.parentElement;
      }
    }
    mark('report_column_not_found', { label: labelText });
    return false;
  };
  const dailyColumnReady = await ensureReportColumnChecked('일별');
  if (!dailyColumnReady) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, human_action_required: true, human_action_reason: 'ads_report_daily_column_not_selected', page_url: location.href, title, body_sample: pageText().slice(0, 900), error: 'ads_report_daily_column_not_selected' };
  }

  let dateApplied = false;
  if (stepPrevOnly) {
    dateApplied = await stepPrevAndVerify();
  } else {
    const initialReady = await ensureInitialRecent7();
    dateApplied = initialReady && rangeMatchesRequested();
    if (initialReady && !dateApplied) {
      mark('initial_recent_7_ready_then_step_prev', { currentRange: readCurrentRange(), visibleDateDigits: visibleDateDigits() });
      dateApplied = await stepPrevAndVerify();
    }
  }
  const currentRange = readCurrentRange();
  mark(dateApplied ? 'range_verified' : 'range_verify_failed', { currentRange, visibleDateDigits: visibleDateDigits() });
  if (!dateApplied) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, date_applied: false, current_range: currentRange, expected_range: dateFrom + '~' + dateTo, human_action_required: true, human_action_reason: 'ads_report_date_not_applied', page_url: location.href, title, body_sample: pageText().slice(0, 900), error: 'ads_report_date_not_applied' };
  }

  const queryClicked = await clickText([/^조회하기$/, /^조회$/, /조회하기/], 8000);
  mark(queryClicked ? 'query_clicked_after_date_range' : 'query_button_not_found_after_date_range', { currentRange: readCurrentRange(), visibleDateDigits: visibleDateDigits() });
  if (!queryClicked) {
    return { ok: false, clicked: false, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, date_applied: dateApplied, current_range: currentRange, expected_range: dateFrom + '~' + dateTo, human_action_required: true, human_action_reason: 'ads_report_query_button_not_clicked', page_url: location.href, title, body_sample: pageText().slice(0, 900), error: 'ads_report_query_button_not_clicked' };
  }
  await sleep(3500);
  const rangeAfterQuery = readCurrentRange();
  mark('query_wait_after_date_range', { currentRange: rangeAfterQuery, visibleDateDigits: visibleDateDigits() });

  const clicked = await clickDownloadButton();
  await sleep(900);
  const confirmed = clicked ? await clickDownloadConfirmIfNeeded() : false;
  await sleep(1200);
  mark(clicked ? 'download_clicked' : 'download_button_not_found', { currentRange: readCurrentRange(), confirmed, postDownloadText: pageText().slice(0, 600) });
  const button_sample = controls().slice(0, 30).map((el) => norm(textOf(el)).slice(0, 80)).filter(Boolean);
  return { ok: clicked, clicked, confirmed, stage_log: stageLog, date_from: dateFrom, date_to: dateTo, current_range: currentRange, date_applied: dateApplied, expected_range: dateFrom + '~' + dateTo, human_action_required: false, page_url: location.href, title, body_sample: pageText().slice(0, 900), button_sample, error: clicked ? null : 'ads_searchword_download_button_not_found', via: 'naver_ads_searchword_report_cdp_7day_step' };
})()
"@
	$evaluated = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 90000) | Select-Object -Last 1
	Write-Output -NoEnumerate $evaluated
}

function Invoke-AdsSearchwordDebugSnapshot([int]$port) {
	$expression = @"
(async () => {
  try {
    const debug = window.__erp2AdsSearchwordDebug || null;
    if (!debug) {
      return { ok: false, error: 'ads_searchword_debug_snapshot_missing', page_url: location.href, title: document.title || '', body_sample: String(document.body?.innerText || '').slice(0, 900) };
    }
    return { ok: true, ...debug };
  } catch (e) {
    return { ok: false, error: String(e && e.message || e), page_url: location.href, title: document.title || '' };
  }
})()
"@
	$evaluated = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 5000) | Select-Object -Last 1
	Write-Output -NoEnumerate $evaluated
}

function Get-ReviewExcelRangeFromUrl([string]$url) {
	$out = @{ dateFrom = ""; dateTo = "" }
	try {
		if ($url -match "analyticsReviewDateFrom=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateFrom = $Matches[1] }
		if ($url -match "analyticsReviewDateTo=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateTo = $Matches[1] }
	} catch {}
	return $out
}

function Get-StoreVisitRangeFromUrl([string]$url) {
	$out = @{ dateFrom = ""; dateTo = "" }
	try {
		if ($url -match "analyticsVisitDateFrom=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateFrom = $Matches[1] }
		if ($url -match "analyticsVisitDateTo=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $out.dateTo = $Matches[1] }
	} catch {}
	if ([string]::IsNullOrWhiteSpace([string]$out.dateFrom)) { throw "store_visit_date_from_missing" }
	if ([string]::IsNullOrWhiteSpace([string]$out.dateTo)) { $out.dateTo = [string]$out.dateFrom }
	return $out
}

function Get-ReviewReplyBackfillIdsFromUrl([string]$url) {
	try {
		$decoded = [System.Uri]::UnescapeDataString([string]($url ?? ""))
		if ($decoded -match "analyticsReplyBackfillIds=([^&#]+)") {
			return @(([string]$Matches[1]).Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ })
		}
	} catch {}
	return @()
}

function Invoke-ReviewReplyBackfillCdp([int]$port, [string]$url, [array]$targetIds) {
	$urlJson = $url | ConvertTo-Json -Compress
	$idsJson = ConvertTo-Json -InputObject @($targetIds) -Compress
	$expression = @"
(async () => {
  const targetUrl = $urlJson;
  const rawTargetIds = $idsJson;
  const targetIds = new Set((Array.isArray(rawTargetIds) ? rawTargetIds : [rawTargetIds]).map((one) => String(one || '').trim()).filter(Boolean));
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '').replace(/\s+/g, ' ').trim();
  const compact = (value) => String(value || '').replace(/\s+/g, '');
  const setNativeValue = (el, value) => {
    if (!el) return false;
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) desc.set.call(el, value);
    else el.value = value;
    el.textContent = value;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true }));
    return true;
  };
  if (!location.href.includes('sell.smartstore.naver.com') || (!location.href.includes('/review/search') && !location.href.includes('/review/manage'))) {
    location.href = targetUrl || 'https://sell.smartstore.naver.com/#/review/search';
    await sleep(3500);
  }
  const bodyText = norm(document.body?.innerText || '');
  if (/login|로그인|accounts\.commerce|nid\.naver/i.test(location.href) || /로그인/.test(bodyText)) {
    return { error: 'login_required', human_action_required: true, human_action_reason: 'login_required', page_url: location.href, items: [] };
  }
  if (!targetIds.size) return { error: 'target_review_ids_empty', items: [] };
  const form = document.querySelector('form[name="vm.searchForm"]');
  if (form) {
    const textarea = form.querySelector('[ng-model="vm.searchFormData.viewData.searchKeyword"]') || form.querySelector('textarea');
    const keywordTypeInput = form.querySelector('[ng-model="vm.searchFormData.viewData.searchKeywordType"]');
    if (keywordTypeInput) setNativeValue(keywordTypeInput, 'IDS');
    if (textarea) setNativeValue(textarea, Array.from(targetIds).join('\n'));
    try {
      const scope = (window.angular && window.angular.element(form).scope && window.angular.element(form).scope()) || null;
      const parentScope = scope?.[String.fromCharCode(36) + 'parent'] || null;
      const vm = scope?.vm || parentScope?.vm || null;
      if (vm?.searchFormData?.viewData) {
        vm.searchFormData.viewData.searchKeywordType = 'IDS';
        vm.searchFormData.viewData.searchKeyword = Array.from(targetIds).join('\n');
        const applyAsync = scope?.[String.fromCharCode(36) + 'applyAsync'];
        if (typeof applyAsync === 'function') applyAsync.call(scope);
        else {
          const apply = scope?.[String.fromCharCode(36) + 'apply'];
          if (typeof apply === 'function') apply.call(scope);
        }
      }
    } catch (_) {}
    const submitBtn = Array.from(form.querySelectorAll('button, a, [role=button]')).find((el) => {
      const txt = compact(el.innerText || el.textContent || '');
      return txt === '검색하기' || txt === '검색';
    });
    if (submitBtn) submitBtn.click();
    else if (form.requestSubmit) form.requestSubmit();
    else form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await sleep(2200);
  }
  const results = [];
  const seen = new Set();
  let rowCount = 0;
  let matchedRows = 0;
  let openedCount = 0;
  let scopedCloseCount = 0;
  let unscopedDialogCount = 0;
  const rowSamples = [];
  const isVisible = (el) => {
    if (!el) return false;
    const style = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 10 && rect.height > 10;
  };
  const detailDialogRoots = () => Array.from(document.querySelectorAll('[role=dialog],[aria-modal=true],[class*="modal"],[class*="Modal"],[class*="dialog"],[class*="Dialog"]'))
    .filter((el) => {
      if (!isVisible(el)) return false;
      const tag = String(el.tagName || '').toLowerCase();
      if (tag === 'html' || tag === 'body') return false;
      const rect = el.getBoundingClientRect();
      if (rect.width >= window.innerWidth * 0.99 && rect.height >= window.innerHeight * 0.99) return false;
      return true;
    })
    .sort((a, b) => {
      const ar = a.getBoundingClientRect();
      const br = b.getBoundingClientRect();
      return (ar.width * ar.height) - (br.width * br.height);
    });
  const findReviewDetailDialog = (reviewId) => {
    const rid = String(reviewId || '').trim();
    const roots = detailDialogRoots();
    const looksLikeDetail = (root) => {
      const text = compact(root.innerText || root.textContent || '');
      return /리뷰글번호|관련리뷰글번호|판매자답글|사장님답글|답글등록일/.test(text)
        && (!rid || text.includes(rid));
    };
    return roots.find(looksLikeDetail)
      || roots.find((root) => /리뷰글번호|관련리뷰글번호|판매자답글|사장님답글|답글등록일/.test(compact(root.innerText || root.textContent || '')))
      || null;
  };
  const extractionCounts = {};
  const UI_LINE_RE = /최소\s*5자|리뷰\s*신고|답글\s*등록|답글\s*수정|답글\s*삭제|등록하기|이전\s*리뷰|다음\s*리뷰|리뷰\s*정보|리뷰\s*도움수|베스트리뷰여부|리뷰전시여부|리뷰타입|재구매\s*여부|구독유형|IE환경|신고하기|답글을\s*입력/;
  const COUNTER_RE = /^\d{1,4}$|^\d{1,4}\s*\/\s*[1-9],?\d{3}(\s*\(.*\))?$/;
  const classifyReplyValue = (value) => {
    const v = String(value || '').replace(/\s+/g, ' ').trim();
    if (!v) return 'EMPTY';
    if (/^[\d\s,.\/:%-]+$/.test(v) || COUNTER_RE.test(v)) return 'COUNTER';
    if (UI_LINE_RE.test(v) || /\d{1,4}\s*\/\s*[1-9],?\d{3}/.test(v)) return 'UI';
    if (v.length < 2) return 'EMPTY';
    return 'VALID';
  };
  const classifyReplyExtraction = (textareaValues, lines, hasEditor) => {
    let sawCounter = false;
    let sawUi = false;
    let uiSample = '';
    for (const value of textareaValues.slice().reverse()) {
      const kind = classifyReplyValue(value);
      if (kind === 'VALID') return { status: 'VALID_REPLY', text: String(value).replace(/\s+/g, ' ').trim() };
      if (kind === 'COUNTER') sawCounter = true;
      if (kind === 'UI') { sawUi = true; uiSample = uiSample || value; }
    }
    const labelIndex = lines.findIndex((line) => ['판매자답글', '사장님답글', '답글'].includes(compact(line)));
    if (labelIndex >= 0) {
      const parts = [];
      for (const line of lines.slice(labelIndex + 1)) {
        const c = compact(line);
        if (/^(리뷰글번호|답글등록일시|작성일|등록일|구매자평점|상품명|전시상태)/.test(c)) continue;
        if (['닫기', '확인', '취소'].includes(c)) continue;
        const kind = classifyReplyValue(line);
        if (kind === 'COUNTER') { sawCounter = true; break; }
        if (kind === 'UI') { sawUi = true; uiSample = uiSample || line; break; }
        parts.push(line);
      }
      const candidate = norm(parts.join(' '));
      if (classifyReplyValue(candidate) === 'VALID') return { status: 'VALID_REPLY', text: candidate };
    }
    if (hasEditor && textareaValues.every((value) => classifyReplyValue(value) !== 'VALID')) {
      if (sawUi && !textareaValues.some((value) => String(value || '').trim())) return { status: 'EMPTY_REPLY_EDITOR', sample: uiSample };
      if (sawCounter && !sawUi) return { status: textareaValues.some((value) => String(value || '').trim()) ? 'COUNTER_ONLY' : 'EMPTY_REPLY_EDITOR', sample: textareaValues.join(' | ') };
      if (!sawUi) return { status: 'EMPTY_REPLY_EDITOR', sample: '' };
    }
    if (sawUi) return { status: 'SELLER_CENTER_UI_ONLY', sample: uiSample };
    if (sawCounter) return { status: 'COUNTER_ONLY', sample: textareaValues.join(' | ') };
    return { status: 'EXTRACTION_FAILED', sample: '' };
  };
  const closeReviewDetailDialog = async (dialog) => {
    if (!dialog || dialog === document.body) {
      unscopedDialogCount += 1;
      return false;
    }
    const buttons = Array.from(dialog.querySelectorAll('button, a, [role=button]')).filter((el) => isVisible(el));
    const closeBtn = buttons.find((el) => {
      const txt = compact(el.innerText || el.textContent || el.getAttribute('aria-label') || el.getAttribute('title') || '');
      return txt === '닫기' || txt === '닫힘' || txt === 'Close' || /닫기$|close$/i.test(txt);
    });
    if (!closeBtn) return false;
    closeBtn.click();
    await sleep(400);
    scopedCloseCount += 1;
    return true;
  };
  for (let step = 0; step < 80; step += 1) {
    const rows = Array.from(document.querySelectorAll('.ag-body-viewport [role="row"].ag-row, .ag-center-cols-container [role="row"].ag-row, [role="row"].ag-row'));
    rowCount += rows.length;
    if (!rows.length) break;
    for (const row of rows) {
      const rowText = norm(row.innerText || row.textContent || '');
      if (rowSamples.length < 5) rowSamples.push(rowText.slice(0, 500));
      const link = row.querySelector('[ng-click*="openReviewDetailModal"], a[ng-click*="openReviewDetailModal"]');
      const ngClick = String(link?.getAttribute('ng-click') || '');
      const reviewId = (ngClick.match(/openReviewDetailModal\((\d+)/) || [null, null])[1] || (rowText.match(/(?:^|\s|-)(\d{8,})(?:\s|$)/) || [null, null])[1] || null;
      if (!reviewId || seen.has(reviewId) || !targetIds.has(reviewId)) continue;
      matchedRows += 1;
      const target = row.querySelector('[col-id="reviewContent"] a[ng-click*="openReviewDetailModal"]') || link;
      if (!target) continue;
      target.click();
      openedCount += 1;
      await sleep(900);
      const dialog = findReviewDetailDialog(reviewId);
      if (!dialog) {
        unscopedDialogCount += 1;
        continue;
      }
      const lines = String(dialog?.innerText || '').replace(/\r/g, '\n').split('\n').map((line) => line.trim()).filter(Boolean);
      const joined = lines.join('\n');
      const idMatch = joined.match(/리뷰글번호\s*[:：]?\s*(\d{6,})/) || joined.match(/관련리뷰글번호\s*[:：]?\s*(\d{6,})/);
      const dateMatch = joined.match(/답글등록일시\s*[:：]?\s*([0-9.\-:\s]+)/) || joined.match(/답글등록일\s*[:：]?\s*([0-9.\-:\s]+)/);
      const visibleTextareas = Array.from(dialog.querySelectorAll('textarea')).filter((el) => isVisible(el));
      const extraction = classifyReplyExtraction(
        visibleTextareas.map((el) => String(el.value || el.textContent || '').trim()),
        lines,
        visibleTextareas.length > 0,
      );
      const finalId = (idMatch ? idMatch[1] : reviewId) || reviewId;
      if (finalId) {
        if (extraction.status === 'VALID_REPLY') {
          seen.add(finalId);
          results.push({ review_id_original: finalId, reply_text: extraction.text, reply_written_at: dateMatch ? dateMatch[1] : null, extraction_status: 'VALID_REPLY' });
        } else if (extraction.status !== 'EXTRACTION_FAILED') {
          seen.add(finalId);
          extractionCounts[extraction.status] = (extractionCounts[extraction.status] || 0) + 1;
          results.push({ review_id_original: finalId, reply_text: '', reply_written_at: null, extraction_status: extraction.status, rejected_sample: String(extraction.sample || '').slice(0, 300) });
        } else {
          extractionCounts.EXTRACTION_FAILED = (extractionCounts.EXTRACTION_FAILED || 0) + 1;
        }
      }
      await closeReviewDetailDialog(dialog);
    }
    if (targetIds.size && Array.from(targetIds).every((id) => seen.has(id))) break;
    const viewport = document.querySelector('.ag-body-viewport') || document.querySelector('.ag-center-cols-viewport');
    if (!viewport) break;
    const before = Number(viewport.scrollTop || 0);
    const maxScroll = Math.max(0, Number(viewport.scrollHeight || 0) - Number(viewport.clientHeight || 0));
    viewport.scrollTop = Math.min(maxScroll, before + Math.max(220, Math.floor(Number(viewport.clientHeight || 0) * 0.85)));
    viewport.dispatchEvent(new Event('scroll', { bubbles: true }));
    await sleep(900);
    if (Number(viewport.scrollTop || 0) <= before + 5) break;
  }
  return { items: results, collected: results.filter((one) => one.extraction_status === 'VALID_REPLY').length, extraction_counts: extractionCounts, target_count: targetIds.size, row_count: rowCount, matched_rows: matchedRows, opened_count: openedCount, scoped_close_count: scopedCloseCount, unscoped_dialog_count: unscopedDialogCount, row_samples: rowSamples, page_url: location.href, via: 'smartstore_review_reply_backfill_cdp' };
})()
"@
	$evaluated = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 150000) | Select-Object -Last 1
	Write-Output -NoEnumerate $evaluated
}

function Invoke-ReviewExcelDownload([int]$port, [string]$url, [string]$dateFrom, [string]$dateTo) {
	$urlJson = $url | ConvertTo-Json -Compress
	$dateFromJson = $dateFrom | ConvertTo-Json -Compress
	$dateToJson = $dateTo | ConvertTo-Json -Compress
	$expression = @"
(async () => {
  const targetUrl = $urlJson;
  const dateFrom = $dateFromJson;
  const dateTo = $dateToJson;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (v) => String(v || '').replace(/\s+/g, '').trim();
  const textOf = (el) => String((el && (el.innerText || el.textContent || el.value)) || '');
  const stageLog = [];
  const note = (msg) => { stageLog.push(msg); };
  const resolveReviewDocument = () => {
    const frames = Array.from(document.querySelectorAll('iframe'));
    const docs = [{ d: document, isFrame: false }];
    for (const frame of frames) {
      try {
        const fdoc = frame.contentDocument || frame.contentWindow?.document;
        // 2026-12-17: the review page (/contents/review/search) has an empty same-URL iframe; an empty frame must not win the frame bonus.
        // Archived: if (fdoc) docs.push({ d: fdoc, isFrame: true });
        if (fdoc && String(fdoc.body?.innerText || '').trim()) docs.push({ d: fdoc, isFrame: true });
      } catch (e) {}
    }
    const scored = docs.map((entry) => {
      const d = entry.d;
      const text = String(d.body?.innerText || '');
      const url = String(d.location?.href || '');
      let score = 0;
      if (/review\/search|contents\/review/i.test(url)) score += 1000;
      if (entry.isFrame && /contents\/review|review\/search/i.test(url)) score += 800;
      if (/리뷰\s*관리|리뷰관리|customer-reviews/i.test(text + ' ' + url)) score += 300;
      if (/엑셀|다운로드|검색|조회|기간|날짜/i.test(text)) score += 200;
      if ((d.querySelectorAll('input,button,[role="button"]').length || 0) > 5) score += 100;
      return { d, score, text, url };
    }).sort((a, b) => b.score - a.score);
    return scored[0] || { d: document, score: 0, text: String(document.body?.innerText || ''), url: location.href };
  };
  let resolved = resolveReviewDocument();
  let doc = resolved.d;
  const title = document.title || '';
  let bodyText = String(doc.body?.innerText || resolved.text || '');
  if (/login|로그인|accounts\.commerce|nid\.naver/i.test(location.href + ' ' + title + ' ' + bodyText.slice(0, 1000))) {
    return { ok: false, clicked: false, human_action_required: true, human_action_reason: 'login_required', page_url: location.href, frame_url: resolved.url, title, error: 'login_required' };
  }
  for (let i = 0; i < 30; i += 1) {
    resolved = resolveReviewDocument();
    doc = resolved.d;
    bodyText = String(doc.body?.innerText || resolved.text || '');
    if (/리뷰관리|리뷰\s*관리|customer-reviews|review\/search/i.test(bodyText + ' ' + location.href + ' ' + resolved.url) && /검색|조회|다운로드|엑셀|기간|날짜/i.test(bodyText)) break;
    await sleep(1000);
  }
  if (!/리뷰관리|리뷰\s*관리|customer-reviews|review\/search/i.test(bodyText + ' ' + location.href + ' ' + resolved.url) || !/검색|조회|다운로드|엑셀|기간|날짜/i.test(bodyText)) {
    return { ok: false, clicked: false, human_action_required: true, human_action_reason: 'review_page_not_ready', page_url: location.href, frame_url: resolved.url, title, body_sample: bodyText.slice(0, 700), error: 'review_page_not_ready' };
  }
  const fmtDot = (ymd) => {
    const s = String(ymd || '').replace(/-/g, '.').trim();
    return s && !s.endsWith('.') ? s + '.' : s;
  };
  const digits = (value) => String(value || '').replace(/\D+/g, '').slice(0, 8);
  const readDateInputs = () => Array.from(doc.querySelectorAll('input.date-picker-input')).filter((el) => !String(el.type || '').match(/hidden|checkbox|radio/i));
  const pickCalendarDay = async (idx, ymd) => {
    const [y, m, d] = String(ymd || '').split('-').map((v) => Number(v));
    if (!y || !m || !d) return 'date_invalid';
    const target = y * 12 + (m - 1);
    const input = readDateInputs()[idx];
    if (!input) return 'date_input_missing';
    input.scrollIntoView({ block: 'center', inline: 'center' });
    input.click();
    await sleep(500);
    for (let i = 0; i < 40; i += 1) {
      const pop = doc.querySelector('.react-datepicker');
      if (!pop) {
        input.click();
        await sleep(500);
        continue;
      }
      const cells = Array.from(pop.querySelectorAll('.react-datepicker__day')).filter((el) => !String(el.className || '').includes('outside-month'));
      const dayLabel = y + '년 ' + m + '월 ' + d + '일';
      const cell = cells.find((el) => String(el.getAttribute('aria-label') || '').includes(dayLabel));
      if (cell) {
        if (cell.getAttribute('aria-disabled') === 'true' || String(cell.className || '').includes('--disabled')) return 'date_disabled';
        cell.click();
        await sleep(600);
        return 'ok';
      }
      const sample = cells.map((el) => el.getAttribute('aria-label') || '').find(Boolean)
        || String(pop.querySelector('.react-datepicker__current-month')?.textContent || '');
      const mm = sample.match(/(\d{4})년\s*(\d{1,2})월/) || sample.match(/(\d{4})\s*(\d{1,2})/);
      if (!mm) return 'calendar_month_unknown';
      const cur = Number(mm[1]) * 12 + (Number(mm[2]) - 1);
      const navLabel = cur > target ? '이전 달로 이동' : '다음 달로 이동';
      const nav = Array.from(pop.querySelectorAll('button')).find((b) => (b.getAttribute('aria-label') || '') === navLabel);
      if (!nav || nav.disabled) return 'calendar_nav_unavailable';
      nav.click();
      await sleep(350);
    }
    return 'calendar_date_not_found';
  };
  const setNativeValue = (el, value) => {
    const win = el.ownerDocument?.defaultView || window;
    const proto = el instanceof win.HTMLTextAreaElement ? win.HTMLTextAreaElement.prototype : win.HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) desc.set.call(el, value); else el.value = value;
    el.dispatchEvent(new win.Event('input', { bubbles: true }));
    el.dispatchEvent(new win.Event('change', { bubbles: true }));
    el.dispatchEvent(new win.Event('blur', { bubbles: true }));
  };
  const syncAngularDateScope = () => {
    try {
      const form = doc.querySelector('form[name="vm.searchForm"]') || doc.querySelector('form');
      const scope = form && window.angular?.element ? window.angular.element(form).scope?.() : null;
      const parentScope = scope?.[String.fromCharCode(36) + 'parent'] || null;
      const vm = scope?.vm || parentScope?.vm || null;
      const data = vm?.searchFormData?.viewData || vm?.searchFormData || null;
      if (!data) return false;
      const pairs = [
        ['searchStartDate', dateFrom], ['searchEndDate', dateTo],
        ['startDate', dateFrom], ['endDate', dateTo],
        ['fromDate', dateFrom], ['toDate', dateTo],
        ['dateFrom', dateFrom], ['dateTo', dateTo],
      ];
      let changed = false;
      for (const [key, value] of pairs) {
        if (Object.prototype.hasOwnProperty.call(data, key)) {
          data[key] = value;
          changed = true;
        }
      }
      const applyAsync = scope?.[String.fromCharCode(36) + 'applyAsync'] || parentScope?.[String.fromCharCode(36) + 'applyAsync'];
      if (typeof applyAsync === 'function') applyAsync.call(scope || parentScope);
      return changed;
    } catch (e) {
      return false;
    }
  };
  let dateInputs = readDateInputs();
  if (dateInputs.length < 2) {
    const inputs = Array.from(doc.querySelectorAll('input')).filter((el) => {
    const s = String(el.value || el.placeholder || el.getAttribute('aria-label') || el.name || el.id || '');
    return /\d{4}[.-]\d{2}[.-]\d{2}|날짜|시작|종료|기간/i.test(s);
    });
    dateInputs = inputs.filter((el) => !String(el.type || '').match(/hidden|checkbox|radio/i)).slice(0, 2);
  }
  if (dateInputs.length >= 2) {
    const startPick = await pickCalendarDay(0, dateFrom);
    note('review_calendar_start:' + startPick);
    const endPick = await pickCalendarDay(1, dateTo);
    note('review_calendar_end:' + endPick);
    dateInputs = readDateInputs().slice(0, 2);
    let dateValuesAfterCalendar = dateInputs.map((el) => String(el.value || '').trim());
    if (digits(dateValuesAfterCalendar[0]) !== digits(dateFrom) || digits(dateValuesAfterCalendar[1]) !== digits(dateTo)) {
      setNativeValue(dateInputs[0], fmtDot(dateFrom));
      setNativeValue(dateInputs[1], fmtDot(dateTo));
      note('review_date_inputs_set_fallback');
      await sleep(600);
    }
  }
  const angularSynced = syncAngularDateScope();
  if (angularSynced) note('review_angular_date_scope_set');
  const dateValues = dateInputs.map((el) => String(el.value || '').trim());
  if (dateInputs.length < 2) {
    return { ok: false, clicked: false, human_action_required: true, human_action_reason: 'review_date_inputs_not_found', date_from: dateFrom, date_to: dateTo, page_url: location.href, frame_url: resolved.url, title, body_sample: bodyText.slice(0, 700), stage_log: stageLog, error: 'review_date_inputs_not_found', via: 'smartstore_review_excel_cdp' };
  }
  if (digits(dateValues[0]) !== digits(dateFrom) || digits(dateValues[1]) !== digits(dateTo)) {
    return { ok: false, clicked: false, human_action_required: true, human_action_reason: 'review_date_not_applied', date_from: dateFrom, date_to: dateTo, period_values: dateValues, page_url: location.href, frame_url: resolved.url, title, body_sample: bodyText.slice(0, 700), stage_log: stageLog, error: 'review_date_not_applied', via: 'smartstore_review_excel_cdp' };
  }
  const controls = () => Array.from(doc.querySelectorAll('button,a,[role="button"],input[type="button"],input[type="submit"]'))
    .filter((el) => !el.disabled && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const visibleButtons = () => Array.from(doc.querySelectorAll('button,input[type="button"],input[type="submit"]'))
    .filter((el) => !el.disabled && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const clickElement = async (hit) => {
    try { hit.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
    hit.click();
    await sleep(1800);
    return true;
  };
  const clickMatch = async (patterns, timeoutMs = 0) => {
    const deadline = Date.now() + timeoutMs;
    while (true) {
      const hit = controls().find((el) => patterns.some((re) => re.test(norm(textOf(el)) + ' ' + String(el.className || '') + ' ' + String(el.getAttribute('aria-label') || ''))));
      if (hit) return await clickElement(hit);
      if (Date.now() >= deadline) return false;
      await sleep(1000);
    }
  };
  const clickExactButton = async (matcher, timeoutMs = 0) => {
    const deadline = Date.now() + timeoutMs;
    while (true) {
      const candidates = visibleButtons().filter((el) => matcher({
        text: norm(textOf(el)),
        cls: String(el.className || ''),
        type: String(el.getAttribute('type') || ''),
        el,
      }));
      if (candidates.length > 0) {
        candidates.sort((a, b) => (b.getBoundingClientRect?.().top || 0) - (a.getBoundingClientRect?.().top || 0));
        return await clickElement(candidates[0]);
      }
      if (Date.now() >= deadline) return false;
      await sleep(1000);
    }
  };
  const looksLikeSearchButton = (x) => {
    const hay = norm([x.text, x.cls, String(x.el?.getAttribute?.('aria-label') || ''), String(x.el?.getAttribute?.('title') || '')].join(' '));
    return (x.text === '검색' || /검색|조회|search/i.test(hay)) && !/상세|초기화|reset|취소/i.test(hay);
  };
  const looksLikeReviewExcelDownload = (x) => {
    const raw = textOf(x.el);
    const hay = norm([raw, x.text, x.cls, String(x.el?.getAttribute?.('aria-label') || ''), String(x.el?.getAttribute?.('title') || ''), String(x.el?.getAttribute?.('data-testid') || '')].join(' '));
    if (/다운로드\s*요청\s*목록|요청\s*목록|download\s*list/i.test(hay)) return false;
    if (/엑셀\s*다운|엑셀\s*다운로드|Excel\s*Download|xlsx|파일\s*다운로드|파일다운로드/i.test(hay)) return true;
    return /download/i.test(hay) && /excel|xlsx|review|리뷰/i.test(hay);
  };
  const searched = await clickExactButton((x) => looksLikeSearchButton(x) && /submit|button/i.test(x.type || 'button'), 5000);
  note(searched ? 'review_search_clicked' : 'review_search_button_not_found');
  await sleep(2500);
  const clicked = await clickExactButton(looksLikeReviewExcelDownload, 10000);
  await sleep(800);
  const afterDownloadClickText = doc.body?.innerText || '';
  const noReviews = /해당\s*(날짜|기간).*리뷰가\s*없|리뷰가\s*없습니다|조회된\s*리뷰가\s*없|검색\s*결과가\s*없/i.test(afterDownloadClickText);
  if (noReviews) {
    const acknowledged = await clickExactButton((x) => x.text === '확인' || x.text === '닫기', 5000);
    return { ok: true, clicked, acknowledged, no_reviews: true, date_from: dateFrom, date_to: dateTo, human_action_required: false, page_url: location.href, frame_url: resolved.url, title, body_sample: afterDownloadClickText.slice(0, 700), stage_log: stageLog, error: null, via: 'smartstore_review_excel_cdp' };
  }
  const confirmed = /리뷰\s*다운로드|다운로드.*계속|계속하시겠습니까|활용에\s*유의/i.test(afterDownloadClickText)
    ? await clickExactButton((x) => x.text === '확인' || x.text === '동의' || x.text === '계속', 5000)
    : false;
  await sleep(1000);
  const button_sample = controls().slice(-30).map((el) => norm(textOf(el)).slice(0, 80)).filter(Boolean);
  return { ok: clicked, clicked, confirmed, searched, date_from: dateFrom, date_to: dateTo, human_action_required: false, page_url: location.href, frame_url: resolved.url, title, body_sample: (doc.body?.innerText || bodyText).slice(0, 700), button_sample, stage_log: stageLog, error: clicked ? null : 'review_excel_download_button_not_found', via: 'smartstore_review_excel_cdp' };
})()
"@
	$evaluated = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 60000) | Select-Object -Last 1
	Write-Output -NoEnumerate $evaluated
}

function Submit-ReviewExcelUpload([string]$ApiBaseUrl, [string]$BearerToken, [string]$FilePath) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl) -or [string]::IsNullOrWhiteSpace($FilePath)) { throw "upload_required_args_missing" }
	$headers = New-CollectorApiHeaders -BearerToken $BearerToken
	$uri = $ApiBaseUrl.TrimEnd("/") + "/reviews/import-smartstore-file"
	return Invoke-RestMethod -Method Post -Uri $uri -Headers $headers -Form @{ file = Get-Item -LiteralPath $FilePath } -TimeoutSec 180
}

function Get-MetricValue($Metrics, [string]$Name) {
	if ($null -eq $Metrics) { return $null }
	try {
		if ($Metrics -is [hashtable] -and $Metrics.ContainsKey($Name)) { return $Metrics[$Name] }
	} catch {}
	try { return $Metrics.$Name } catch { return $null }
}

function Get-MetricString($Metrics, [string]$Name, [string]$Default = "") {
	$value = Get-MetricValue $Metrics $Name
	if ($null -eq $value) { return $Default }
	$text = [string]$value
	if ([string]::IsNullOrWhiteSpace($text)) { return $Default }
	return $text
}

function Test-CollectorHumanActionRequired($Metrics) {
	$flag = Get-MetricValue $Metrics "human_action_required"
	if ($flag -eq $true) { return $true }
	$errorText = [string](Get-MetricValue $Metrics "error")
	if ($errorText -match "login_required|security_check|captcha|blocked|human_action") { return $true }
	return $false
}

function Invoke-GfaRequestListTrustedCloseFallback([int]$port) {
	$expression = @"
(() => {
  const textOf = (el) => String(el?.innerText || el?.textContent || el?.getAttribute?.('aria-label') || el?.value || '').trim();
  const compact = (s) => String(s || '').replace(/\s+/g, '');
  const isVisible = (el) => {
    if (!el) return false;
    const s = window.getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s && s.display !== 'none' && s.visibility !== 'hidden' && Number(s.opacity || 1) > 0.05 && r.width > 1 && r.height > 1 && r.bottom > 0 && r.right > 0;
  };
  const roots = Array.from(document.querySelectorAll('[role="dialog"],[aria-modal="true"],[class*="modal"],[class*="Modal"],[class*="dialog"],[class*="Dialog"],body > div,body > section'))
    .filter(isVisible)
    .filter((el) => {
      const r = el.getBoundingClientRect();
      const t = compact(textOf(el));
      return r.width >= 420 && r.height >= 260 && /다운로드요청목록/.test(t) && /요청일시|파일생성일시|요청자|상태/.test(t);
    });
  if (!roots.length) return { ok: false, reason: 'request_list_not_open' };
  const root = roots.sort((a, b) => {
    const ar = a.getBoundingClientRect();
    const br = b.getBoundingClientRect();
    return (br.width * br.height) - (ar.width * ar.height);
  })[0];
  const rr = root.getBoundingClientRect();
  const candidates = Array.from(root.querySelectorAll('button,[role="button"],a,input[type="button"],input[type="submit"],span,div'))
    .filter(isVisible)
    .map((el) => {
      const r = el.getBoundingClientRect();
      const rawText = textOf(el);
      const tag = String(el.tagName || '');
      const cls = String(el.className || '');
      const role = String(el.getAttribute?.('role') || '');
      const score =
        (/^확인$/.test(compact(rawText)) ? 10000 : 0) +
        ((tag === 'BUTTON' || role.toLowerCase() === 'button' || /btn|button/i.test(cls)) ? 2000 : 0) +
        (r.top > rr.top + rr.height * 0.65 ? 1000 : 0) -
        Math.min(1200, Math.round((r.width * r.height) / 500));
      return { el, rawText, tag, cls, role, top: r.top, left: r.left, right: r.right, bottom: r.bottom, width: r.width, height: r.height, score };
    })
    .filter((x) => /^확인$/.test(compact(x.rawText)))
    .filter((x) => x.top > rr.top + rr.height * 0.55)
    .filter((x) => x.left >= rr.left - 24 && x.right <= rr.right + 24)
    .sort((a, b) => b.score - a.score || (a.width * a.height) - (b.width * b.height) || b.bottom - a.bottom);
  const hit = candidates[0];
  if (!hit) return { ok: false, reason: 'confirm_not_found', roots: roots.length };
  return { ok: true, x: (hit.left + hit.right) / 2, y: (hit.top + hit.bottom) / 2, text: hit.rawText, tag: hit.tag, width: hit.width, height: hit.height, score: hit.score, roots: roots.length };
})()
"@
	try {
		$hit = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 5000) | Select-Object -Last 1
		if ((Get-MetricValue $hit "ok") -ne $true) { return $false }
		$x = [double](Get-MetricValue $hit "x")
		$y = [double](Get-MetricValue $hit "y")
		if ($x -le 0 -or $y -le 0) { return $false }
		Invoke-CdpTrustedMouseClick -port $port -X $x -Y $y
		Start-Sleep -Milliseconds 900
		$closed = @(Invoke-CdpEvaluate -port $port -expression "(() => !Array.from(document.querySelectorAll('[role=`"dialog`"],[aria-modal=`"true`"],[class*=modal],[class*=Modal],[class*=dialog],[class*=Dialog],body > div,body > section')).filter((el)=>{ const s=getComputedStyle(el); const r=el.getBoundingClientRect(); const t=String(el.innerText||el.textContent||'').replace(/\s+/g,''); return s.display!=='none' && s.visibility!=='hidden' && r.width>=420 && r.height>=260 && /다운로드요청목록/.test(t) && /요청일시|파일생성일시|요청자|상태/.test(t); }).length)()" -timeoutMs 5000) | Select-Object -Last 1
		return ($closed -eq $true)
	} catch {
		return $false
	}
}

function Get-CdpPages([int]$port) {
	$tabsResponse = Invoke-RestMethod -UseBasicParsing -Uri ("http://127.0.0.1:{0}/json/list" -f $port) -TimeoutSec 3
	$tabs = @($tabsResponse)
	if ($tabs.Count -eq 1 -and $tabs[0] -is [array]) { $tabs = @($tabs[0]) }
	return @($tabs | Where-Object { $_.type -eq "page" })
}

function Test-HostChromeLoggedIn([int]$port, [string]$targetUrl) {
	$pages = @(Get-CdpPages -port $port)
	foreach ($page in $pages) {
		$url = [string]($page.url ?? "")
		if ([string]::IsNullOrWhiteSpace($url)) { continue }
		if ($url -match "accounts\.commerce\.naver\.com|nid\.naver\.com|login|authorize") { continue }
		if ($url -match "sell\.smartstore\.naver\.com" -or (-not [string]::IsNullOrWhiteSpace($targetUrl) -and $targetUrl -match "sell\.smartstore\.naver\.com" -and $url -match "smartstore")) {
			try {
				$state = @(Invoke-CdpEvaluate -port $port -expression "(() => { const text = String(document.body?.innerText || ''); const url = String(location.href || ''); return { loggedIn: /sell\.smartstore\.naver\.com/i.test(url) && !/login-callback|accounts\.commerce\.naver\.com|nid\.naver\.com/i.test(url) && !/로그인|아이디|비밀번호|보안\s*확인|captcha|캡차/i.test(text.slice(0, 2000)) }; })()" -timeoutMs 5000) | Select-Object -Last 1
				if ((Get-MetricValue $state "loggedIn") -eq $true) { return $true }
			} catch {}
			continue
		}
		if ($url -match "ads\.naver\.com" -or (-not [string]::IsNullOrWhiteSpace($targetUrl) -and $targetUrl -match "ads\.naver\.com" -and $url -match "ads\.naver\.com")) {
			try {
				$state = @(Invoke-CdpEvaluate -port $port -expression "(() => { const text = String(document.body?.innerText || ''); const url = String(location.href || ''); return { loggedIn: /ads\.naver\.com/i.test(url) && !/^\s*로그인\s*$|아이디|비밀번호|로그인\s*상태\s*유지|네이버\s*로그인/i.test(text.slice(0, 2000)) }; })()" -timeoutMs 5000) | Select-Object -Last 1
				if ((Get-MetricValue $state "loggedIn") -eq $true) { return $true }
			} catch {}
		}
	}
	return $false
}

function Invoke-NaverLoginAutoClick([int]$port, [string]$targetUrl) {
	$targetUrlJson = $targetUrl | ConvertTo-Json -Compress
	$expression = @"
(async () => {
  const targetUrl = $targetUrlJson;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const textOf = (el) => norm([el?.innerText, el?.textContent, el?.value, el?.ariaLabel, el?.title, el?.getAttribute?.('aria-label')].filter(Boolean).join(' '));
  const visible = (el) => !!el && !el.disabled && (el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const click = async (el) => {
    const clickableSelector = 'button, a, input[type="button"], input[type="submit"], [role="button"], [tabindex], label';
    let target = el;
    try {
      const closest = el.closest?.(clickableSelector);
      if (closest && visible(closest)) target = closest;
    } catch (e) {}
    try {
      const child = Array.from((target || el).querySelectorAll?.(clickableSelector) || []).find(visible);
      if (child) target = child;
    } catch (e) {}
    try { target.scrollIntoView?.({ block: 'center', inline: 'center' }); } catch (e) {}
    await sleep(120);
    let dispatchTarget = target;
    try {
      const rect = target.getBoundingClientRect();
      const x = Math.max(1, Math.min(window.innerWidth - 1, rect.left + rect.width / 2));
      const y = Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height / 2));
      dispatchTarget = document.elementFromPoint(x, y) || target;
      for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
        dispatchTarget.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window, clientX: x, clientY: y }));
      }
    } catch (e) {}
    try { dispatchTarget.focus?.(); } catch (e) {}
    try { dispatchTarget.click?.(); } catch (e) {}
    try { target.click?.(); } catch (e) {}
    return true;
  };
  const pageUrl = location.href || '';
  const pageHost = location.hostname || '';
  const pageText = norm(document.body?.innerText || '');
  const controls = Array.from(document.querySelectorAll('button, a, input[type="button"], input[type="submit"], [role="button"], label, li, article, section, div, .login, .btn_login, .LoginButton, .AccountButton'));
  const findControl = (predicate) => controls.find((el) => visible(el) && predicate(textOf(el), el));
  const smartstoreLoginUrl = 'https://accounts.commerce.naver.com/login?url=https%3A%2F%2Fsell.smartstore.naver.com%2F%23%2Flogin-callback';
  const isSmartstoreTarget = /sell\.smartstore\.naver\.com/i.test(String(targetUrl || ''));

  if (isSmartstoreTarget && /sell\.smartstore\.naver\.com/i.test(pageUrl) && /\/home(?:[?#].*)?$/i.test(pageUrl)) {
    location.href = smartstoreLoginUrl;
    return { ok: true, action: 'navigate_smartstore_login_from_home', page_url: pageUrl, body_sample: pageText.slice(0, 180) };
  }

  if (/(^|\.)naver\.com$/i.test(pageHost) && !/accounts\.commerce\.naver\.com|nid\.naver\.com|ads\.naver\.com|sell\.smartstore\.naver\.com/i.test(pageHost)) {
    return { ok: false, action: 'naver_main_wait_user', page_url: pageUrl, body_sample: pageText.slice(0, 160) };
  }

  if (/accounts\.commerce\.naver\.com/i.test(pageUrl)) {
    const accountCardPattern = /현재\s*로그인\s*중인\s*네이버\s*아이디|로그인\s*중인\s*네이버\s*아이디|간편\s*로그인/i;
    const lowerLoginPattern = /다른\s*아이디|이메일|비밀번호|ID\s*\/?\s*전화번호|QR\s*코드|네이버\s*아이디로\s*로그인|로그인\s*상태\s*유지/i;
    const accountCandidates = controls
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const text = textOf(el);
        return { el, rect, text, area: Math.max(0, rect.width) * Math.max(0, rect.height) };
      })
      .filter(({ rect, text }) =>
        accountCardPattern.test(text) &&
        !lowerLoginPattern.test(text) &&
        !/^로그인$/i.test(text) &&
        rect.width >= 180 &&
        rect.width <= Math.min(900, window.innerWidth - 20) &&
        rect.height >= 40 &&
        rect.height <= 180 &&
        rect.top >= 0 &&
        rect.left >= 0 &&
        rect.top < window.innerHeight &&
        rect.left < window.innerWidth
      )
      .sort((a, b) => a.area - b.area);
    const accountCardInfo = accountCandidates[0] || null;
    const accountCard = accountCardInfo?.el || null;
    if (accountCard) {
      const clickKey = 'erp2SmartstoreSavedAccountAutoClickCount';
      let clickCount = 0;
      try { clickCount = Number(sessionStorage.getItem(clickKey) || '0') || 0; } catch (e) {}
      if (clickCount >= 2) {
        return { ok: false, action: 'smartstore_saved_account_click_limit_wait_user', page_url: pageUrl, text: textOf(accountCard).slice(0, 120) };
      }
      try { sessionStorage.setItem(clickKey, String(clickCount + 1)); } catch (e) {}
      const rect = accountCard.getBoundingClientRect();
      const x = Math.max(1, Math.min(window.innerWidth - 1, rect.left + rect.width / 2));
      const y = Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height / 2));
      await click(accountCard);
      return { ok: true, action: 'trusted_click_smartstore_saved_account', page_url: pageUrl, x, y, rect_w: rect.width, rect_h: rect.height, text: textOf(accountCard).slice(0, 120) };
    }
    return { ok: false, action: 'smartstore_saved_account_not_found_wait_user', page_url: pageUrl, body_sample: pageText.slice(0, 240) };
  }

  if (isSmartstoreTarget && /sell\.smartstore\.naver\.com/i.test(pageUrl) && (/login-callback|로그인|아이디|비밀번호|보안\s*확인|captcha|캡차/i.test(pageUrl + ' ' + pageText))) {
    location.href = smartstoreLoginUrl;
    return { ok: true, action: 'navigate_smartstore_login_from_callback', page_url: pageUrl, body_sample: pageText.slice(0, 180) };
  }

  if (/nid\.naver\.com|ads\.naver\.com/i.test(pageUrl) || /네이버\s*로그인|로그인\s*상태\s*유지|아이디|비밀번호/i.test(pageText)) {
    const loginButton = findControl((text, el) => {
      const id = String(el.id || '');
      const cls = String(el.className || '');
      return /^로그인$/.test(text) || /로그인/.test(text) || /log\.login|btn_login|log\.login/i.test(id + ' ' + cls);
    });
    if (loginButton) {
      await click(loginButton);
      return { ok: true, action: 'clicked_naver_login', page_url: pageUrl, text: textOf(loginButton).slice(0, 120) };
    }
  }

  if (isSmartstoreTarget && !/accounts\.commerce\.naver\.com|sell\.smartstore\.naver\.com/i.test(pageUrl)) {
    location.href = smartstoreLoginUrl;
    return { ok: true, action: 'navigate_smartstore_login', page_url: pageUrl };
  }

  return { ok: false, action: 'no_login_button_found', page_url: pageUrl, title: document.title || '', body_sample: pageText.slice(0, 300) };
})()
"@
	try {
		$result = @(Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 10000) | Select-Object -Last 1
		$action = [string](Get-MetricValue $result "action")
		if ($action -eq "trusted_click_smartstore_saved_account") {
			$x = [double](Get-MetricValue $result "x")
			$y = [double](Get-MetricValue $result "y")
			if ($x -gt 0 -and $y -gt 0) {
				Invoke-CdpTrustedMouseClick -port $port -X $x -Y $y
				Start-Sleep -Milliseconds 2500
				$afterClick = @{}
				try {
					$afterClick = @(Invoke-CdpEvaluate -port $port -expression "(() => ({ url: String(location.href || ''), title: String(document.title || '') }))()" -timeoutMs 5000) | Select-Object -Last 1
				} catch {}
				$result = @{
					ok = $true
					action = "clicked_smartstore_saved_account_trusted"
					page_url = (Get-MetricValue $result "page_url")
					after_url = (Get-MetricValue $afterClick "url")
					after_title = (Get-MetricValue $afterClick "title")
					text = (Get-MetricValue $result "text")
					x = $x
					y = $y
				}
			}
		}
		Write-Output -NoEnumerate $result
	} catch {
		Write-Output -NoEnumerate @{ ok = $false; action = "login_auto_click_failed"; error = $_.Exception.Message }
	}
}

function Wait-HostChromeLogin([int]$port, [string]$targetUrl, [int]$TimeoutSec = 3600) {
	$deadline = (Get-Date).AddSeconds($TimeoutSec)
	while ((Get-Date) -lt $deadline) {
		try {
			if (Test-HostChromeLoggedIn -port $port -targetUrl $targetUrl) { return $true }
		} catch {}
		Start-Sleep -Seconds 3
	}
	throw "login_wait_timeout"
}

function Wait-HostChromeLoginOrCancel([int]$port, [string]$targetUrl, [int]$TimeoutSec, [string]$ApiBaseUrl, [string]$BearerToken, [string]$DeviceId, [string]$JobId, [string]$Url) {
	$deadline = (Get-Date).AddSeconds($TimeoutSec)
	$lastStatusWrite = [DateTime]::MinValue
	$lastAutoClick = [DateTime]::MinValue
	$nextAutoClickAt = [DateTime]::MinValue
	$lastServerHeartbeat = Get-Date
	while ((Get-Date) -lt $deadline) {
		if (((Get-Date) - $lastStatusWrite).TotalSeconds -ge 15) {
			Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; deviceId = $DeviceId; jobId = $JobId; url = $Url; reason = "login_required"; loginCheck = "waiting" }
			$lastStatusWrite = Get-Date
		}
		# The server marks a job stuck after PAGE_METRICS_COLLECTOR_STUCK_MINUTES without events.
		if (((Get-Date) - $lastServerHeartbeat).TotalSeconds -ge 60) {
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $JobId -DeviceId $DeviceId -Url $Url -Status "WAITING_USER" -Note "login_wait_heartbeat" -BearerToken $BearerToken | Out-Null
			$lastServerHeartbeat = Get-Date
		}
		if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $JobId -BearerToken $BearerToken) {
			Write-BackgroundStatus @{ running = $true; state = "POLLING"; apiBaseUrl = $ApiBaseUrl; jobId = $JobId; url = $Url; reason = "user_cancelled"; lastCancelledJobId = $JobId }
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $JobId -DeviceId $DeviceId -Url $Url -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
			return $false
		}
		try {
			if (Test-HostChromeLoggedIn -port $port -targetUrl $targetUrl) {
				if ($targetUrl -match "sell\.smartstore\.naver\.com|ads\.naver\.com") {
					try {
						Invoke-CdpNavigate -port $port -url $targetUrl
						Start-Sleep -Seconds 5
					} catch {}
				}
				return $true
			}
		} catch {}
		if ((Get-Date) -ge $nextAutoClickAt -and ((Get-Date) - $lastAutoClick).TotalSeconds -ge 8) {
			try {
				$autoClick = Invoke-NaverLoginAutoClick -port $port -targetUrl $targetUrl
				$action = [string](Get-MetricValue $autoClick "action")
				if (-not [string]::IsNullOrWhiteSpace($action) -and $action -ne "no_login_button_found") {
					if ($action -match "click_limit_wait_user|naver_main_wait_user") {
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $JobId; url = $Url; reason = "login_required"; loginCheck = "auto_click_limit"; loginAction = $action }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $JobId -DeviceId $DeviceId -Url $Url -Status "LOGIN_REQUIRED" -Note ("login_auto_click_limit: {0}" -f $action) -BearerToken $BearerToken | Out-Null
						$nextAutoClickAt = (Get-Date).AddSeconds(60)
					} else {
						$x0 = [string](Get-MetricValue $autoClick "x")
						$y0 = [string](Get-MetricValue $autoClick "y")
						$rectW0 = [string](Get-MetricValue $autoClick "rect_w")
						$rectH0 = [string](Get-MetricValue $autoClick "rect_h")
						$afterUrl0 = [string](Get-MetricValue $autoClick "after_url")
						$eventNote = "login_auto_click: $action"
						if (-not [string]::IsNullOrWhiteSpace($x0) -and -not [string]::IsNullOrWhiteSpace($y0)) { $eventNote = "$eventNote x=$x0 y=$y0" }
						if (-not [string]::IsNullOrWhiteSpace($rectW0) -and -not [string]::IsNullOrWhiteSpace($rectH0)) { $eventNote = "$eventNote rect=${rectW0}x${rectH0}" }
						if (-not [string]::IsNullOrWhiteSpace($afterUrl0)) { $eventNote = "$eventNote after=$afterUrl0" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $JobId; url = $Url; reason = "login_required"; loginCheck = "auto_click"; loginAction = $action; loginClickX = $x0; loginClickY = $y0; loginAfterUrl = $afterUrl0 }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $JobId -DeviceId $DeviceId -Url $Url -Status "RETRYING" -Note $eventNote -BearerToken $BearerToken | Out-Null
						$nextAutoClickAt = if ($action -match "clicked_smartstore_saved_account") { (Get-Date).AddSeconds(25) } else { (Get-Date).AddSeconds(8) }
					}
				}
			} catch {}
			$lastAutoClick = Get-Date
		}
		Start-Sleep -Seconds 3
	}
	throw "login_wait_timeout"
}

function Wait-HostChromeHumanActionOrCancel([int]$port, [int]$TimeoutSec, [string]$ApiBaseUrl, [string]$BearerToken, [string]$DeviceId, [string]$JobId, [string]$Url, [string]$Reason = "human_action_required") {
	$deadline = (Get-Date).AddSeconds($TimeoutSec)
	$lastStatusWrite = [DateTime]::MinValue
	try { Show-HostChrome -port $port | Out-Null } catch {}
	while ((Get-Date) -lt $deadline) {
		if (((Get-Date) - $lastStatusWrite).TotalSeconds -ge 15) {
			Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $JobId; url = $Url; reason = $Reason; humanAction = "waiting" }
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $JobId -DeviceId $DeviceId -Url $Url -Status "HUMAN_ACTION_REQUIRED" -Note $Reason -BearerToken $BearerToken | Out-Null
			$lastStatusWrite = Get-Date
		}
		if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $JobId -BearerToken $BearerToken) {
			Write-BackgroundStatus @{ running = $true; state = "POLLING"; apiBaseUrl = $ApiBaseUrl; jobId = $JobId; url = $Url; reason = "user_cancelled"; lastCancelledJobId = $JobId }
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $JobId -DeviceId $DeviceId -Url $Url -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
			return $false
		}
		try {
			$state = @(Invoke-CdpEvaluate -port $port -expression @'
(() => {
  const text = String(document.body?.innerText || '');
  const url = String(location.href || '');
  const title = String(document.title || '');
  const sample = (url + ' ' + title + ' ' + text.slice(0, 2000));
  const blocked = /보안\s*확인|자동입력|captcha|캡차|로봇이\s*아닙니다|비정상적인\s*접근/i.test(sample);
  return { ok: !blocked, page_url: url, title };
})()
'@ -timeoutMs 5000) | Select-Object -Last 1
			if ((Get-MetricValue $state "ok") -eq $true) {
				return $true
			}
		} catch {}
		Start-Sleep -Seconds 3
	}
	throw "human_action_wait_timeout"
}

function Wait-GfaInventoryLoginOrCancel([int]$port, [string]$targetUrl, [int]$TimeoutSec, [string]$ApiBaseUrl, [string]$BearerToken, [string]$DeviceId, [string]$JobId, [string]$Url) {
	$deadline = (Get-Date).AddSeconds($TimeoutSec)
	$lastStatusWrite = [DateTime]::MinValue
	try { Show-HostChrome -port $port | Out-Null } catch {}
	while ((Get-Date) -lt $deadline) {
		if (((Get-Date) - $lastStatusWrite).TotalSeconds -ge 15) {
			Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $JobId; url = $Url; reason = "login_required"; loginCheck = "waiting" }
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $JobId -DeviceId $DeviceId -Url $Url -Status "LOGIN_REQUIRED" -Note "login_required" -BearerToken $BearerToken | Out-Null
			$lastStatusWrite = Get-Date
		}
		if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $JobId -BearerToken $BearerToken) {
			Write-BackgroundStatus @{ running = $true; state = "POLLING"; apiBaseUrl = $ApiBaseUrl; jobId = $JobId; url = $Url; reason = "user_cancelled"; lastCancelledJobId = $JobId }
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $JobId -DeviceId $DeviceId -Url $Url -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
			return $false
		}
		try {
			if (Test-HostChromeLoggedIn -port $port -targetUrl $targetUrl) {
				try {
					Invoke-CdpNavigate -port $port -url $targetUrl
					Start-Sleep -Seconds 5
				} catch {}
				return $true
			}
		} catch {}
		Start-Sleep -Seconds 3
	}
	throw "login_wait_timeout"
}

function Restore-HostChromeWindowByWin32([int]$port) {
	$code = @"
using System;
using System.Runtime.InteropServices;
public static class HostChromeWin32 {
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
  public const int SW_RESTORE = 9;
  public const int SW_SHOW = 5;
  public const int SW_MAXIMIZE = 3;
}
"@
	try { Add-Type -TypeDefinition $code -ErrorAction SilentlyContinue } catch {}
	$needlePort = "--remote-debugging-port=$port"
	$restored = $false
	foreach ($proc in @(Get-Process -Name chrome -ErrorAction SilentlyContinue)) {
		if ($proc.MainWindowHandle -eq [IntPtr]::Zero) { continue }
		$cim = $null
		try { $cim = Get-CimInstance Win32_Process -Filter ("ProcessId={0}" -f $proc.Id) -ErrorAction SilentlyContinue } catch { $cim = $null }
		$cmd = [string]($cim.CommandLine ?? "")
		if ([string]::IsNullOrWhiteSpace($cmd)) { continue }
		if (($cmd -notlike "*$needlePort*") -and ($cmd -notlike "*ERP2-Analytics-HostChrome*")) { continue }
		try {
			if ([HostChromeWin32]::IsIconic($proc.MainWindowHandle)) {
				[void][HostChromeWin32]::ShowWindow($proc.MainWindowHandle, [HostChromeWin32]::SW_RESTORE)
			}
			[void][HostChromeWin32]::ShowWindow($proc.MainWindowHandle, [HostChromeWin32]::SW_SHOW)
			[void][HostChromeWin32]::ShowWindow($proc.MainWindowHandle, [HostChromeWin32]::SW_MAXIMIZE)
			[void][HostChromeWin32]::BringWindowToTop($proc.MainWindowHandle)
			[void][HostChromeWin32]::SetForegroundWindow($proc.MainWindowHandle)
			$restored = $true
		} catch {}
	}
	return $restored
}

function Hide-HostChrome([int]$port) {
	try {
		$pages = @(Get-CdpPages -port $port | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl } | Select-Object -First 1)
		if ($pages.Count -gt 0) {
			$page = $pages[0]
			$window = Invoke-CdpJsonCommand -wsUrl ([string]$page.webSocketDebuggerUrl) -method "Browser.getWindowForTarget" -params @{ targetId = [string]$page.id } -id 9201 -timeoutMs 5000
			$windowId = $window.windowId
			if ($null -ne $windowId) {
				Invoke-CdpJsonCommand -wsUrl ([string]$page.webSocketDebuggerUrl) -method "Browser.setWindowBounds" -params @{ windowId = $windowId; bounds = @{ windowState = "minimized" } } -id 9202 -timeoutMs 5000 | Out-Null
				return $true
			}
		}
	} catch {}
	return $false
}

function Show-HostChrome([int]$port) {
	$cdpOk = $false
	try {
		$pages = @(Get-CdpPages -port $port | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl } | Select-Object -First 1)
		if ($pages.Count -gt 0) {
			$page = $pages[0]
			$window = Invoke-CdpJsonCommand -wsUrl ([string]$page.webSocketDebuggerUrl) -method "Browser.getWindowForTarget" -params @{ targetId = [string]$page.id } -id 9203 -timeoutMs 5000
			$windowId = $window.windowId
			if ($null -ne $windowId) {
				# minimized -> maximized is flaky on some Chrome builds; restore to normal first.
				try {
					Invoke-CdpJsonCommand -wsUrl ([string]$page.webSocketDebuggerUrl) -method "Browser.setWindowBounds" -params @{ windowId = $windowId; bounds = @{ windowState = "normal" } } -id 9204 -timeoutMs 5000 | Out-Null
				} catch {}
				Invoke-CdpJsonCommand -wsUrl ([string]$page.webSocketDebuggerUrl) -method "Browser.setWindowBounds" -params @{ windowId = $windowId; bounds = @{ windowState = "maximized" } } -id 9205 -timeoutMs 5000 | Out-Null
				$cdpOk = $true
			}
		}
	} catch {}
	$winOk = $false
	try { $winOk = [bool](Restore-HostChromeWindowByWin32 -port $port) } catch { $winOk = $false }
	return ($cdpOk -or $winOk)
}

# Chrome does not acknowledge Input.dispatchMouseEvent for a minimized window (cdp_command_timeout).
# Restores only the page's own window to normal; does not maximize or take focus.
function Restore-HostChromeWindowForInput($Page) {
	$wsUrl = [string]($Page.webSocketDebuggerUrl ?? "")
	if ([string]::IsNullOrWhiteSpace($wsUrl)) { return $false }
	$restored = $false
	try {
		$window = Invoke-CdpJsonCommand -wsUrl $wsUrl -method "Browser.getWindowForTarget" -params @{ targetId = [string]$Page.id } -id 9206 -timeoutMs 5000
		if ($null -ne $window.windowId -and [string]$window.bounds.windowState -eq "minimized") {
			Invoke-CdpJsonCommand -wsUrl $wsUrl -method "Browser.setWindowBounds" -params @{ windowId = $window.windowId; bounds = @{ windowState = "normal" } } -id 9207 -timeoutMs 5000 | Out-Null
			Start-Sleep -Milliseconds 300
			$restored = $true
		}
	} catch {}
	# 수집 탭이 뒤쪽 탭이거나 가려져 보이지 않으면 마우스 입력이 전달되지 않는다(Input.dispatchMouseEvent 시간 초과).
	# 보이지 않을 때만 앞으로 가져온다(보이는 동안에는 사용자 화면을 건드리지 않는다).
	try {
		$state = @(Invoke-CdpEvaluateOnPage -Page $Page -expression "(() => ({ vis: document.visibilityState }))()" -timeoutMs 5000) | Select-Object -Last 1
		if ([string](Get-MetricValue $state "vis") -eq "hidden") {
			Invoke-CdpJsonCommand -wsUrl $wsUrl -method "Page.bringToFront" -params @{} -id 9208 -timeoutMs 5000 | Out-Null
			Start-Sleep -Milliseconds 300
			$restored = $true
		}
	} catch {}
	return $restored
}

function Send-CollectorEvent([string]$ApiBaseUrl, [string]$JobId, [string]$DeviceId, [string]$Url, [string]$Status, [string]$Note, [string]$BearerToken) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl)) { return $false }
	try {
		$headers = New-CollectorApiHeaders -BearerToken $BearerToken -ContentType "application/json"
		$payload = @{
			job_id = $JobId
			device_id = $DeviceId
			url = $Url
			status = $Status
			note = $Note
		} | ConvertTo-Json -Depth 10 -Compress
		Invoke-RestMethod -Method Post -Uri ($ApiBaseUrl.TrimEnd("/") + "/search-rank/page-metrics/local-collector/prototype-events") -Headers $headers -Body $payload -TimeoutSec 10 | Out-Null
		return $true
	} catch {
		Write-Warn ("collector event failed: {0}" -f $_.Exception.Message)
		return $false
	}
}

function Get-BackgroundStatusPath {
	if (-not (Test-Path -LiteralPath $UserDataDir)) { New-Item -ItemType Directory -Force -Path $UserDataDir | Out-Null }
	return (Join-Path $UserDataDir "collector-background.status.json")
}

function Get-BackgroundPidPath {
	if (-not (Test-Path -LiteralPath $UserDataDir)) { New-Item -ItemType Directory -Force -Path $UserDataDir | Out-Null }
	return (Join-Path $UserDataDir "collector-background.pid")
}

function Get-BackgroundConfigPath {
	if (-not (Test-Path -LiteralPath $UserDataDir)) { New-Item -ItemType Directory -Force -Path $UserDataDir | Out-Null }
	return (Join-Path $UserDataDir "collector-background.config.json")
}

function Protect-CollectorSecret([string]$Value) {
	if ([string]::IsNullOrWhiteSpace($Value)) { return "" }
	# Without -Key, ConvertFrom-SecureString uses Windows DPAPI bound to the current user.
	return (ConvertTo-SecureString -String $Value -AsPlainText -Force | ConvertFrom-SecureString)
}

function Unprotect-CollectorSecret([string]$Protected) {
	if ([string]::IsNullOrWhiteSpace($Protected)) { return "" }
	try { return [string](ConvertTo-SecureString -String $Protected | ConvertFrom-SecureString -AsPlainText) } catch { return "" }
}

$script:LegacyPlaintextConfigKeys = @("bearerToken", "collectorToken")

function Read-BackgroundConfig {
	$path = Get-BackgroundConfigPath
	if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
	try {
		$cfg = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
		if ($cfg -is [hashtable]) { return $cfg }
	} catch {}
	return $null
}

# Older releases stored tokens in plain text. They are scrubbed and never reused for automatic recovery.
function Remove-LegacyPlaintextBackgroundSecrets {
	$cfg = Read-BackgroundConfig
	if ($null -eq $cfg) { return $false }
	$found = @($script:LegacyPlaintextConfigKeys | Where-Object { $cfg.ContainsKey($_) })
	if ($found.Count -eq 0) { return $false }
	Write-BackgroundConfig $cfg
	return $true
}

function Set-BackgroundIntent([string]$Desired, [string]$Reason) {
	$cfg = Read-BackgroundConfig
	if ($null -eq $cfg) { $cfg = @{} }
	$cfg["desiredState"] = $Desired
	$cfg["desiredReason"] = $Reason
	$cfg["desiredAt"] = (Get-Date).ToString("s")
	if ($Desired -ne "RUNNING") { $cfg.Remove("collectorTokenProtected") | Out-Null }
	Write-BackgroundConfig $cfg
}

function Write-BackgroundConfig([hashtable]$Config) {
	try {
		foreach ($key in $script:LegacyPlaintextConfigKeys) { $Config.Remove($key) | Out-Null }
		$Config["updated_at"] = (Get-Date).ToString("s")
		$Config | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath (Get-BackgroundConfigPath) -Encoding UTF8
	} catch {
		Write-Warn ("background config write failed: {0}" -f $_.Exception.Message)
	}
}

function Write-BackgroundStatus([hashtable]$Status) {
	try {
		$Status["updated_at"] = (Get-Date).ToString("s")
		$Status["agentVersion"] = $AgentVersion
		$Status["agentManageNo"] = $AgentManageNo
		$Status["chromeUserDataDir"] = $script:HostChromeUserDataDir
		$Status["chromeProfileDir"] = $script:HostChromeProfileDir
		$Status["chromeProfileLabel"] = $script:HostChromeProfileLabel
		$Status["pid"] = $PID
		$Status | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath (Get-BackgroundStatusPath) -Encoding UTF8
	} catch {
		Write-Warn ("background status write failed: {0}" -f $_.Exception.Message)
	}
}

function Read-BackgroundStatus {
	$pidPath = Get-BackgroundPidPath
	$statusPath = Get-BackgroundStatusPath
	$pidText = ""
	$running = $false
	try {
		if (Test-Path -LiteralPath $pidPath) {
			$pidText = (Get-Content -LiteralPath $pidPath -Raw).Trim()
			if ($pidText) { $running = $null -ne (Get-Process -Id ([int]$pidText) -ErrorAction SilentlyContinue) }
		}
	} catch {}
	$status = @{}
	try {
		if (Test-Path -LiteralPath $statusPath) {
			$status = Get-Content -LiteralPath $statusPath -Raw | ConvertFrom-Json -AsHashtable
		}
	} catch { $status = @{} }
	$status["running"] = $running
	$status["pid"] = $pidText
	$status["agentVersion"] = $AgentVersion
	$status["agentManageNo"] = $AgentManageNo
	$status["chromeUserDataDir"] = $script:HostChromeUserDataDir
	$status["chromeProfileDir"] = $script:HostChromeProfileDir
	$status["chromeProfileLabel"] = $script:HostChromeProfileLabel
	return $status
}

function Stop-CollectorBackgroundProcess([string]$Reason = "user_stopped", [switch]$KeepIntent) {
	$status = Read-BackgroundStatus
	$pidText = [string]($status["pid"] ?? "")
	if ($pidText) {
		try { Stop-Process -Id ([int]$pidText) -Force -ErrorAction SilentlyContinue } catch {}
	}
	$workers = Get-CollectorWorkerProcesses
	foreach ($w in @($workers)) {
		if ($null -eq $w) { continue }
		try { Stop-Process -Id ([int]$w.ProcessId) -Force -ErrorAction SilentlyContinue } catch {}
	}
	try { Remove-Item -LiteralPath (Get-BackgroundPidPath) -Force -ErrorAction SilentlyContinue } catch {}
	if (-not $KeepIntent) { Set-BackgroundIntent "STOPPED" $Reason }
	Write-BackgroundStatus @{ running = $false; state = "STOPPED"; stoppedReason = $Reason }
	return $pidText
}

function Test-CollectorWorkerBusy {
	$current = Read-BackgroundStatus
	if ($current["running"] -ne $true) { return $false }
	$state = ([string]($current["state"] ?? "")).ToUpperInvariant()
	return -not ($state -in $script:CollectorIdleStates)
}

function Start-CollectorBackgroundWorkerProcess([string]$ApiBaseUrl, [string]$DeviceId, [string]$ChromeUserDataDir, [string]$ChromeProfileDir, [string]$ChromeProfileLabel) {
	foreach ($w in @(Get-CollectorWorkerProcesses)) {
		if ($null -eq $w) { continue }
		try { Stop-Process -Id ([int]$w.ProcessId) -Force -ErrorAction SilentlyContinue } catch {}
	}
	$pidPath = Get-BackgroundPidPath
	$statusPath = Get-BackgroundStatusPath
	try { if (Test-Path -LiteralPath $pidPath) { Remove-Item -LiteralPath $pidPath -Force -ErrorAction SilentlyContinue } } catch {}
	try { if (Test-Path -LiteralPath $statusPath) { Remove-Item -LiteralPath $statusPath -Force -ErrorAction SilentlyContinue } } catch {}
	# Tokens are never passed on the command line; the worker reads the DPAPI-protected config itself.
	$workerArgs = @(
		"-NoProfile",
		"-ExecutionPolicy", "Bypass",
		"-File", $PSCommandPath,
		"-Port", $Port,
		"-CdpPort", $CdpPort,
		"-UserDataDir", $UserDataDir,
		"-BackgroundWorker",
		"-WorkerApiBaseUrl", $ApiBaseUrl,
		"-WorkerDeviceId", $DeviceId,
		"-WorkerHostChromeUserDataDir", $ChromeUserDataDir,
		"-WorkerChromeProfileDir", $ChromeProfileDir
	)
	if (-not [string]::IsNullOrWhiteSpace($ChromeProfileLabel)) { $workerArgs += @("-WorkerChromeProfileLabel", $ChromeProfileLabel) }
	$pwshExe = Resolve-PowerShellExe
	return (Start-Process -FilePath $pwshExe -ArgumentList (ConvertTo-ProcessArgumentLine $workerArgs) -WindowStyle Hidden -PassThru)
}

$script:LastCollectorRestoreAttemptUtc = [DateTime]::MinValue

# Restarts the worker after agent update, Windows logon or a worker exit, but only while the
# user's last intent is RUNNING and a DPAPI-protected collector token exists.
function Restore-CollectorBackgroundWorkerFromIntent([string]$Trigger) {
	try {
		if ((([DateTime]::UtcNow) - $script:LastCollectorRestoreAttemptUtc).TotalSeconds -lt 60) { return }
		$script:LastCollectorRestoreAttemptUtc = [DateTime]::UtcNow
		Remove-LegacyPlaintextBackgroundSecrets | Out-Null
		$cfg = Read-BackgroundConfig
		if ($null -eq $cfg) { return }
		if ([string]($cfg["desiredState"] ?? "") -ne "RUNNING") { return }
		if ([string]::IsNullOrWhiteSpace([string]($cfg["collectorTokenProtected"] ?? ""))) { return }
		$apiBaseUrl = [string]($cfg["apiBaseUrl"] ?? "")
		$deviceId = [string]($cfg["deviceId"] ?? "")
		if ([string]::IsNullOrWhiteSpace($apiBaseUrl) -or [string]::IsNullOrWhiteSpace($deviceId)) { return }
		if ((Get-CollectorWorkerProcessCount) -ne 0) { return }
		$chromeUserDataDir = [string]($cfg["chromeUserDataDir"] ?? "")
		if ([string]::IsNullOrWhiteSpace($chromeUserDataDir)) { $chromeUserDataDir = $UserDataDir }
		$chromeProfileDir = [string]($cfg["chromeProfileDir"] ?? "")
		if ([string]::IsNullOrWhiteSpace($chromeProfileDir)) { $chromeProfileDir = "Default" }
		$proc = Start-CollectorBackgroundWorkerProcess -ApiBaseUrl $apiBaseUrl -DeviceId $deviceId -ChromeUserDataDir $chromeUserDataDir -ChromeProfileDir $chromeProfileDir -ChromeProfileLabel ([string]($cfg["chromeProfileLabel"] ?? ""))
		Write-Info ("collector worker restored ({0}): pid={1}" -f $Trigger, $proc.Id)
	} catch {
		Write-Warn ("collector worker restore failed ({0}): {1}" -f $Trigger, $_.Exception.Message)
	}
}

function Get-GfaCreativeDetailExpectedName([string]$url) {
	try {
		$uri = [Uri]$url
		$pairs = $uri.Query.TrimStart("?").Split("&", [System.StringSplitOptions]::RemoveEmptyEntries)
		foreach ($pair in $pairs) {
			$kv = $pair.Split("=", 2)
			if ($kv.Count -eq 2 -and $kv[0] -eq "analyticsGfaCreativeName") {
				return [Uri]::UnescapeDataString($kv[1].Replace("+", " "))
			}
		}
	} catch {}
	return ""
}

function Normalize-GfaCreativeDetailText([object]$value) {
	$text = ([string]($value ?? "")).Trim()
	return [regex]::Replace($text, "\s+", "")
}

function Test-GfaCreativeDetailMeaningful($metrics) {
	if ($null -eq $metrics) { return $false }
	$err = [string](Get-MetricValue $metrics "error")
	if (-not [string]::IsNullOrWhiteSpace($err)) { return $false }
	foreach ($key in @("image_url", "landing_url")) {
		$value = [string](Get-MetricValue $metrics $key)
		if ($value -match "^https?://") { return $true }
	}
	foreach ($key in @("primary_text", "headline", "description", "cta")) {
		$value = [string](Get-MetricValue $metrics $key)
		if (-not [string]::IsNullOrWhiteSpace($value)) { return $true }
	}
	return $false
}

function Test-GfaCreativeDetailExpectedMatch($metrics, [string]$expectedName) {
	$expected = Normalize-GfaCreativeDetailText $expectedName
	if ([string]::IsNullOrWhiteSpace($expected)) { return $true }
	$actual = Normalize-GfaCreativeDetailText (Get-MetricValue $metrics "creative_name")
	if ([string]::IsNullOrWhiteSpace($actual)) { return $false }
	return ($actual -eq $expected -or $actual.Contains($expected) -or $expected.Contains($actual))
}

function Get-GfaCreativeDetailFallbackUrls([string]$url) {
	$out = New-Object 'System.Collections.Generic.List[string]'
	try {
		$m = [regex]::Match($url, "creativeNo=(\d+)")
		if (-not $m.Success) { return @() }
		$baseNo = [int64]$m.Groups[1].Value
		foreach ($delta in @(-1, 1, -2, 2)) {
			$n = $baseNo + [int64]$delta
			if ($n -le 0) { continue }
			$out.Add(([regex]::Replace($url, "creativeNo=\d+", ("creativeNo={0}" -f $n), 1))) | Out-Null
		}
	} catch {}
	return @($out.ToArray())
}

function Resolve-GfaCreativeDetailMetrics([int]$port, [string]$url, [string]$ApiBaseUrl, [string]$BearerToken, [string]$DeviceId, [string]$JobId) {
	$expectedName = Get-GfaCreativeDetailExpectedName $url
	$metrics = Invoke-GfaCreativeDetailCollect -port $port -url $url
	if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
	if ((Test-GfaCreativeDetailMeaningful $metrics) -and (Test-GfaCreativeDetailExpectedMatch $metrics $expectedName)) {
		return $metrics
	}
	$originalErr = [string](Get-MetricValue $metrics "error")
	if ([string]::IsNullOrWhiteSpace($originalErr)) { $originalErr = "gfa_creative_detail_fields_not_found" }
	foreach ($candidateUrl in (Get-GfaCreativeDetailFallbackUrls $url)) {
		try {
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $JobId -DeviceId $DeviceId -Url $candidateUrl -Status "RETRYING" -Note "gfa_creative_no_fallback_probe" -BearerToken $BearerToken | Out-Null
			Invoke-CdpNavigate -port $port -url $candidateUrl
			Start-Sleep -Seconds 5
			$candidate = Invoke-GfaCreativeDetailCollect -port $port -url $candidateUrl
			if ($candidate -is [array] -and $candidate.Count -gt 0) { $candidate = $candidate[$candidate.Count - 1] }
			if ((Test-GfaCreativeDetailMeaningful $candidate) -and (Test-GfaCreativeDetailExpectedMatch $candidate $expectedName)) {
				try {
					$candidate | Add-Member -NotePropertyName "requested_detail_url" -NotePropertyValue $url -Force
					$candidate | Add-Member -NotePropertyName "resolved_detail_url" -NotePropertyValue $candidateUrl -Force
					$candidate | Add-Member -NotePropertyName "creative_no_resolved_by" -NotePropertyValue "adjacent_probe" -Force
				} catch {}
				return $candidate
			}
		} catch {
			Write-Info ("gfa_creative_no_fallback_failed: url={0}, error={1}" -f $candidateUrl, $_.Exception.Message)
		}
	}
	if ($null -ne $metrics) {
		try { $metrics | Add-Member -NotePropertyName "error" -NotePropertyValue $originalErr -Force } catch {}
		return $metrics
	}
	return @{ ok = $false; error = $originalErr; via = "naver_gfa_creative_detail_cdp" }
}

function Invoke-AdRankDiagnosisCollect([int]$port, [string]$url, $Plan, $Page = $null) {
	$planJson = ($Plan | ConvertTo-Json -Depth 80 -Compress)
	if ([string]::IsNullOrWhiteSpace($planJson)) { $planJson = "{}" }
	try {
		$page0 = if ($null -ne $Page) { $Page } else { Get-CdpPage -port $port }
		$currentUrl = [string]($page0.url ?? "")
		if ([string]::IsNullOrWhiteSpace($currentUrl) -or $currentUrl -notmatch "ads\.naver\.com/.*/exposure-status") {
			if ($null -ne $Page) { Invoke-CdpNavigateOnPage -Page $Page -url $url } else { Invoke-CdpNavigate -port $port -url $url }
			Start-Sleep -Seconds 6
		}
	} catch {
		if ($null -ne $Page) { Invoke-CdpNavigateOnPage -Page $Page -url $url } else { Invoke-CdpNavigate -port $port -url $url }
		Start-Sleep -Seconds 6
	}
	$expression = @'
(async () => {
  const plan = __PLAN_JSON__;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (v) => String(v || '').replace(/\s+/g, '').trim();
  const textOf = (el) => String(el?.innerText || el?.textContent || '').trim();
  const stageLog = [];
  const mark = (stage, data = {}) => stageLog.push({ stage, at: new Date().toISOString(), ...data });
  let queryChangeBlockedUntil = 0;
  const mouse = (el) => {
    if (!el) return false;
    try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
    const rect = el.getBoundingClientRect?.();
    const x = rect ? Math.max(1, Math.min(window.innerWidth - 1, rect.left + rect.width / 2)) : 1;
    const y = rect ? Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height / 2)) : 1;
    const target = document.elementFromPoint(x, y) || el;
    for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
      try { target.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window, clientX: x, clientY: y })); } catch (e) {}
    }
    try { target.click?.(); } catch (e) {}
    return true;
  };
  const singleClick = (el) => {
    if (!el) return { ok: false };
    try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
    const rect = el.getBoundingClientRect?.();
    const x = rect ? Math.max(1, Math.min(window.innerWidth - 1, rect.left + rect.width / 2)) : 1;
    const y = rect ? Math.max(1, Math.min(window.innerHeight - 1, rect.top + rect.height / 2)) : 1;
    const target = document.elementFromPoint(x, y) || el;
    for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup']) {
      try { target.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window, clientX: x, clientY: y })); } catch (e) {}
    }
    try { target.click?.(); } catch (e) {}
    return { ok: true, tag: target.tagName, text: textOf(target).slice(0, 100), className: String(target.className || '').slice(0, 160) };
  };
  const nativeClickOnce = (el) => {
    if (!el) return { ok: false };
    try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
    try { el.focus?.(); } catch (e) {}
    try { el.click?.(); } catch (e) { return { ok: false, error: String(e?.message || e) }; }
    return { ok: true, tag: el.tagName, text: textOf(el).slice(0, 100), className: String(el.className || '').slice(0, 160) };
  };
  const fire = (el, type) => el?.dispatchEvent(new Event(type, { bubbles: true }));
  const cssEscape = (value) => {
    try { return window.CSS?.escape ? window.CSS.escape(String(value)) : String(value).replace(/["\\]/g, '\\$&'); } catch (e) { return String(value || ''); }
  };
  const all = () => Array.from(document.querySelectorAll('button,a,input,textarea,[role="button"],[role="radio"],[role="tab"],[role="option"],[role="combobox"],label,div,span'));
  const isVisible = (el) => {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
  };
  const clickText = async (needles, timeout = 8000) => {
    const started = Date.now();
    while (Date.now() - started < timeout) {
      const found = all().map((el) => {
        if (!isVisible(el)) return null;
        const t = norm(textOf(el) || el.getAttribute?.('aria-label') || el.getAttribute?.('title') || el.getAttribute?.('placeholder'));
        const matchedNeedle = needles.find((n) => typeof n === 'string' ? t.includes(norm(n)) : n.test(t));
        if (!matchedNeedle) return null;
        const target = typeof matchedNeedle === 'string' ? norm(matchedNeedle) : '';
        const rect = el.getBoundingClientRect();
        const tag = String(el.tagName || '').toLowerCase();
        const role = String(el.getAttribute?.('role') || '').toLowerCase();
        const cls = String(el.className || '');
        const score =
          (target && t === target ? 1200 : 0) +
          (target && t.includes(target) && t.length <= target.length + 4 ? 700 : 0) +
          (tag === 'button' || role === 'button' || /btn|button/i.test(cls) ? 260 : 0) +
          (role === 'tab' || /tab/i.test(cls) ? 120 : 0) +
          (rect.width >= 40 && rect.width <= 260 && rect.height >= 24 && rect.height <= 80 ? 140 : 0) -
          Math.max(0, t.length - (target.length || 20));
        return { el, score, text: t };
      }).filter(Boolean).sort((a, b) => b.score - a.score)[0]?.el || null;
      if (found) {
        const clickInfo = nativeClickOnce(found);
        mark('click_text', { needles: needles.map((n) => String(n)).join('|'), clicked: textOf(found).slice(0, 80), tag: found.tagName, className: String(found.className || '').slice(0, 120), click_once: true, click_info: clickInfo });
        await sleep(450);
        return true;
      }
      await sleep(300);
    }
    return false;
  };
  const diagnosisKeywordInput = () => Array.from(document.querySelectorAll('input,textarea')).find((el) => {
    const placeholder = String(el.getAttribute('placeholder') || '');
    const aria = String(el.getAttribute('aria-label') || '');
    const t = `${placeholder} ${aria} ${textOf(el)}`;
    return isVisible(el) && /키워드/.test(t) && !/등록한\s*광고\s*정보|통합\s*검색/.test(t);
  });
  const shoppingExposureInput = () => document.querySelector('input[type="radio"][value="SHOPPING_STATUS_VIEW"]');
  const shoppingExposureLabel = () => {
    const input = shoppingExposureInput();
    const byFor = input?.id ? document.querySelector(`label[for="${cssEscape(input.id)}"]`) : null;
    if (byFor) return byFor;
    const direct = input?.closest('label');
    if (direct) return direct;
    const labels = Array.from(document.querySelectorAll('label,[role="radio"],span,div')).filter((el) => isVisible(el));
    return labels
      .filter((el) => norm(textOf(el)).includes(norm('쇼핑검색')) && norm(textOf(el)).includes(norm('노출현황보기')))
      .sort((a, b) => textOf(a).length - textOf(b).length)[0] || null;
  };
  const selectedExposureValue = () => {
    const checked = Array.from(document.querySelectorAll('input[type="radio"]')).find((el) => el.checked && /STATUS/.test(String(el.value || '')));
    return String(checked?.value || '');
  };
  const selectShoppingExposureMode = async () => {
    const input = shoppingExposureInput();
    if (!input) return false;
    if (selectedExposureValue() === 'SHOPPING_STATUS_VIEW' && diagnosisKeywordInput()) {
      mark('select_shopping_exposure_unchanged', { selected: selectedExposureValue() });
      return true;
    }
    for (let attempt = 1; attempt <= 4; attempt += 1) {
      const label = shoppingExposureLabel();
      mark('select_shopping_exposure_attempt', { attempt, selected: selectedExposureValue(), label_text: textOf(label).slice(0, 120) });
      mouse(label || input);
      await sleep(500);
      if (selectedExposureValue() !== 'SHOPPING_STATUS_VIEW') {
        mouse(input);
        fire(input, 'click');
        fire(input, 'input');
        fire(input, 'change');
        await sleep(700);
      }
      if (selectedExposureValue() === 'SHOPPING_STATUS_VIEW') break;
    }
    if (selectedExposureValue() !== 'SHOPPING_STATUS_VIEW') return false;
    const started = Date.now();
    while (Date.now() - started < 8000) {
      if (selectedExposureValue() !== 'SHOPPING_STATUS_VIEW') return false;
      if (diagnosisKeywordInput()) return true;
      await sleep(300);
    }
    return false;
  };
  const nativeSetValue = (el, value) => {
    const proto = Object.getPrototypeOf(el);
    const desc = Object.getOwnPropertyDescriptor(proto, 'value') || Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value') || Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
    if (desc?.set) desc.set.call(el, value);
    else el.value = value;
    fire(el, 'input');
    fire(el, 'change');
  };
  const setKeyword = async (keyword) => {
    if (selectedExposureValue() !== 'SHOPPING_STATUS_VIEW') return { ok: false, changed: false };
    const input = diagnosisKeywordInput();
    if (!input) return { ok: false, changed: false };
    const current = String(input.value || '').trim();
    if (norm(current) === norm(keyword)) {
      mark('keyword_unchanged', { keyword });
      return { ok: true, changed: false };
    }
    input.focus();
    nativeSetValue(input, keyword);
    await sleep(300);
    mark('keyword_changed', { keyword, previous: current });
    return { ok: true, changed: true };
  };
  const optionText = (type, value) => {
    const v = String(value || '').trim();
    if (type === 'age') {
      if (v === '60+' || v === '60세 이상' || v === '60세이상') return '60세 이상';
      if (v === 'unknown' || v === '알 수 없음' || v === '알수없음') return '알 수 없음';
      return v.replace('-', '~') + '세';
    }
    if (type === 'gender') return v === 'female' ? '여성' : v === 'male' ? '남성' : '알 수 없음';
    return v;
  };
  const fieldControlByLabel = (labelText) => {
    const labelNorm = norm(labelText);
    const labels = all()
      .filter((el) => isVisible(el))
      .map((el) => ({ el, text: norm(textOf(el)), rect: el.getBoundingClientRect() }))
      .filter((x) => x.text === labelNorm)
      .sort((a, b) => (a.text.length - b.text.length) || (a.rect.left - b.rect.left));
    const label = labels[0];
    if (!label) return null;
    const y = label.rect.top + label.rect.height / 2;
    const candidates = Array.from(document.querySelectorAll('button,input,[role="button"],[role="combobox"],[aria-haspopup="listbox"],[aria-expanded],div'))
      .filter((el) => isVisible(el))
      .map((el) => {
        const rect = el.getBoundingClientRect();
        const text = norm(textOf(el) || el.getAttribute?.('placeholder') || el.getAttribute?.('aria-label') || el.getAttribute?.('title'));
        const cls = String(el.className || '');
        const role = String(el.getAttribute?.('role') || '');
        const score =
          (Math.abs((rect.top + rect.height / 2) - y) <= 28 ? 800 : 0) +
          (rect.left > label.rect.right ? 500 : 0) +
          (/알수없음|남성|여성|세/.test(text) ? 280 : 0) +
          (/select|dropdown|combobox|button|btn/i.test(`${cls} ${role}`) ? 160 : 0) +
          (rect.width >= 120 && rect.width <= 520 ? 90 : 0) -
          Math.max(0, rect.left - label.rect.right);
        return { el, rect, text, score };
      })
      .filter((x) => x.score > 900 && x.rect.width > 40 && x.rect.height > 20)
      .filter((x) => x.rect.width >= 100 && x.rect.width <= 620 && x.rect.height >= 28 && x.rect.height <= 70)
      .sort((a, b) => b.score - a.score);
    return candidates[0]?.el || null;
  };
  const dropdownOptionByText = (valueText) => {
    const target = norm(valueText);
    return all()
      .filter((el) => isVisible(el))
      .map((el) => {
        const optionEl = el.closest?.('.ad-cms-select-item-option') || el;
        const text = norm(textOf(optionEl));
        const role = String(optionEl.getAttribute?.('role') || '');
        const rect = optionEl.getBoundingClientRect();
        const cls = String(optionEl.className || '');
        const score =
          (text === target ? 1200 : (text.includes(target) && text.length <= target.length + 3) ? 700 : 0) +
          (/option|menuitem|button/i.test(role) ? 160 : 0) +
          (/select-item-option|option/i.test(cls) ? 220 : 0) +
          (rect.width >= 80 && rect.height >= 20 ? 60 : 0) -
          Math.max(0, text.length - target.length);
        return { el: optionEl, text, score, rect };
      })
      .filter((x) => x.score >= 900 && x.rect.height >= 24 && x.rect.height <= 70)
      .sort((a, b) => b.score - a.score)[0]?.el || null;
  };
  const closeDropdowns = async () => {
    for (const target of [document.activeElement, document.body, window]) {
      try { target?.dispatchEvent?.(new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true, cancelable: true })); } catch (e) {}
      try { target?.dispatchEvent?.(new KeyboardEvent('keyup', { key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true, cancelable: true })); } catch (e) {}
    }
    await sleep(180);
  };
  const selectByLabel = async (labelText, valueText) => {
    await closeDropdowns();
    const control = fieldControlByLabel(labelText);
    mark('select_dropdown_control', { labelText, valueText, found: Boolean(control), current: textOf(control).slice(0, 80) });
    if (!control) return { ok: false, changed: false };
    if (norm(textOf(control)) === norm(valueText) || norm(textOf(control)).includes(norm(valueText))) {
      await closeDropdowns();
      mark('select_dropdown_unchanged', { labelText, valueText });
      return { ok: true, changed: false };
    }
    for (let attempt = 1; attempt <= 3; attempt += 1) {
      mouse(control);
      await sleep(500);
      const option = dropdownOptionByText(valueText);
      mark('select_dropdown_option', { labelText, valueText, attempt, found: Boolean(option), option_text: textOf(option).slice(0, 80) });
      if (option) {
        mouse(option);
        await sleep(500);
        await closeDropdowns();
        const refreshed = fieldControlByLabel(labelText);
        if (!refreshed || norm(textOf(refreshed)).includes(norm(valueText))) {
          mark('select_dropdown_changed', { labelText, valueText });
          return { ok: true, changed: true };
        }
      }
      await sleep(300);
    }
    return { ok: false, changed: false };
  };
  const queryButtonState = () => {
    const button = all().map((el) => {
      if (!isVisible(el)) return null;
      const text = norm(textOf(el) || el.getAttribute?.('aria-label') || el.getAttribute?.('title'));
      if (!text.includes('조회하기')) return null;
      const rect = el.getBoundingClientRect();
      const tag = String(el.tagName || '').toLowerCase();
      const role = String(el.getAttribute?.('role') || '').toLowerCase();
      const cls = String(el.className || '');
      const score =
        (text === '조회하기' ? 1200 : 0) +
        (tag === 'button' || role === 'button' || /btn|button/i.test(cls) ? 260 : 0) +
        (rect.width >= 40 && rect.width <= 260 && rect.height >= 24 && rect.height <= 80 ? 140 : 0) -
        Math.max(0, text.length - 4);
      return { el, score };
    }).filter(Boolean).sort((a, b) => b.score - a.score)[0]?.el || null;
    const expanded = all().some((el) => isVisible(el) && String(el.getAttribute?.('aria-expanded') || '').toLowerCase() === 'true');
    const disabled = !button || button.disabled || button.getAttribute?.('disabled') != null || String(button.getAttribute?.('aria-disabled') || '').toLowerCase() === 'true';
    return { found: Boolean(button), disabled: Boolean(disabled), expanded: Boolean(expanded), text: textOf(button).slice(0, 80) };
  };
  const waitForQueryReady = async () => {
    await closeDropdowns();
    await sleep(1200);
    const started = Date.now();
    let state = queryButtonState();
    while (Date.now() - started < 5000) {
      state = queryButtonState();
      if (state.found && !state.disabled) {
        mark('query_button_ready', state);
        return true;
      }
      await closeDropdowns();
      await sleep(350);
    }
    mark('query_button_not_ready', state);
    return false;
  };
  const resultState = () => {
    const bodyText = String(document.body?.innerText || '');
    const normalized = norm(bodyText);
    const rows = Array.from(document.querySelectorAll('table tbody tr, [role="row"]'))
      .filter((el) => isVisible(el) && norm(textOf(el)).length > 0);
    const loading = /조회중|로딩|불러오는중|Loading/i.test(bodyText);
    const noResult = /조회된\s*내역이\s*없습니다|결과가\s*없습니다|광고\s*미노출/i.test(bodyText);
    const hasResultHeader = normalized.includes('조회결과') || normalized.includes('최대100개까지보여집니다');
    const visibleErrorTexts = Array.from(document.querySelectorAll('div,span,p,[role="alert"],[class*="toast"],[class*="message"],[class*="notification"]'))
      .filter((el) => isVisible(el))
      .map((el) => textOf(el).replace(/\s+/g, ' ').trim())
      .filter((text) => text && text.length <= 260 && /요청.*실패|잠시\s*후\s*다시|오류가\s*발생|조회.*실패/i.test(text));
    const rateLimitTexts = visibleErrorTexts.filter((text) => /요청이\s*몰려|잠시\s*후\s*다시|조회에\s*실패|요청.*실패/i.test(text));
    const hasUsableRows = hasResultHeader && rows.length > 0;
    const resultSettled = hasResultHeader && (rows.length > 0 || noResult);
    const rateLimitVisible = rateLimitTexts.length > 0 && !loading;
    const rateLimited = rateLimitVisible && !hasUsableRows && !resultSettled;
    // Naver keeps old "요청이 몰려" text in the page DOM after a later successful result.
    // Once a result table is visible, treat stale non-rate-limit error text as non-blocking.
    const errorToast = visibleErrorTexts.length > 0 && !resultSettled && !loading && (rateLimited || !hasUsableRows);
    return {
      hasResultHeader,
      rowCount: rows.length,
      noResult,
      loading,
      errorToast,
      rateLimited,
      rateLimitVisible,
      visibleErrorTexts: visibleErrorTexts.slice(0, 3),
      rateLimitTexts: rateLimitTexts.slice(0, 3),
      signature: rows.slice(0, 8).map((el) => norm(textOf(el)).slice(0, 160)).join('|').slice(0, 1000),
      sample: bodyText.slice(0, 500),
    };
  };
  const waitForRequestNoiseToSettle = async (reason = 'request_noise') => {
    const started = Date.now();
    let state = resultState();
    while (Date.now() - started < 20000) {
      state = resultState();
      if (state.rateLimited || state.rateLimitVisible) {
        mark('request_rate_limited_retry_without_wait', { reason, waited_ms: Date.now() - started, state });
        return true;
      }
      if (!state.errorToast && !state.loading) {
        mark('request_noise_clear_fast', { reason, waited_ms: Date.now() - started, state });
        return true;
      }
      await sleep(1000);
    }
    mark('request_noise_still_present', { reason, state });
    return !(state.rateLimited || state.rateLimitVisible);
  };
  const waitForSafeConditionChange = async (reason = 'condition_change') => {
    const remaining = queryChangeBlockedUntil - Date.now();
    if (remaining > 0) {
      mark('condition_change_blocked', { reason, wait_ms: remaining });
      await sleep(remaining);
    }
    const firstState = resultState();
    const canFastAdvance =
      (reason === 'before_condition_start' || reason === 'before_placement_tab_click') &&
      !firstState.loading &&
      !firstState.errorToast &&
      !firstState.rateLimited &&
      !firstState.rateLimitVisible;
    if (canFastAdvance) {
      mark('condition_change_fast_safe', { reason, state: firstState });
      return true;
    }
    const started = Date.now();
    let rateLimitedSince = 0;
    let state = resultState();
    let idleSince = 0;
    let lastSignature = '';
    while (Date.now() - started < 20000) {
      state = resultState();
      if (state.rateLimited || state.rateLimitVisible) {
        if (!rateLimitedSince) {
          rateLimitedSince = Date.now();
          mark('condition_change_rate_limited_observed', { reason, waited_ms: Date.now() - started, state });
        }
        if (Date.now() - rateLimitedSince >= 20000) {
          mark('condition_change_rate_limited', { reason, waited_ms: Date.now() - started, rate_limited_ms: Date.now() - rateLimitedSince, state });
          throw new Error('ad_rank_rate_limited');
        }
        await sleep(1000);
        continue;
      } else {
        rateLimitedSince = 0;
      }
      const signatureStable = !state.signature || state.signature === lastSignature;
      if (state.signature !== lastSignature) {
        lastSignature = state.signature || '';
        idleSince = 0;
      }
      if (!state.loading && !state.errorToast && signatureStable) {
        if (!idleSince) idleSince = Date.now();
        if (Date.now() - idleSince >= 1000) {
          mark('condition_change_safe', { reason, waited_ms: Date.now() - started, idle_ms: Date.now() - idleSince, state });
          return true;
        }
      } else {
        idleSince = 0;
      }
      await sleep(1000);
    }
    mark('condition_change_forced_after_wait', { reason, state });
    return false;
  };
  const waitForQueryResult = async (keyword, condition, beforeSignature, options = {}) => {
    // Proceed as soon as the result area is visibly rendered and stable.
    await sleep(700);
    const started = Date.now();
    const timeoutMs = Number(options.timeoutMs || 20000);
    const returnPendingOnTimeout = options.returnPendingOnTimeout === true;
    const requireSignatureChanged = options.requireSignatureChanged === true;
    const minElapsedMs = Number(options.minElapsedMs || 0);
    let state = resultState();
    let stableSince = 0;
    let lastSignature = '';
    while (Date.now() - started < timeoutMs) {
      state = resultState();
      if (state.signature && state.signature === lastSignature) {
        if (!stableSince) stableSince = Date.now();
      } else {
        lastSignature = state.signature || '';
        stableSince = Date.now();
      }
      const stableMs = Date.now() - stableSince;
      const elapsedMs = Date.now() - started;
      const signatureChanged = Boolean(state.signature && state.signature !== beforeSignature);
      const sameResultSettled = stableMs >= 1800 && elapsedMs >= minElapsedMs;
      const stableEnough = signatureChanged ? stableMs >= 900 : sameResultSettled;
      if (state.rateLimitVisible || state.rateLimited) {
        mark('query_result_rate_limited_immediate_retry', { keyword, condition, elapsedMs, state });
        queryChangeBlockedUntil = Date.now() + 300;
        return { ok: false, error: 'ad_rank_rate_limited', state };
      }
      if (state.hasResultHeader && !state.loading && (state.rowCount > 0 || state.noResult) && elapsedMs >= minElapsedMs && stableEnough && (!requireSignatureChanged || signatureChanged)) {
        mark('query_result_ready', { keyword, condition, state, stableMs, elapsedMs, signatureChanged });
        queryChangeBlockedUntil = Date.now() + 3000;
        return { ok: true, state };
      }
      if (state.errorToast) {
        if (state.rateLimited) {
          mark('query_result_rate_limited_error_to_immediate_retry', { keyword, condition, elapsedMs, state });
          queryChangeBlockedUntil = Date.now() + 300;
          return { ok: false, error: 'ad_rank_rate_limited', state };
        }
        mark('query_result_error', { keyword, condition, state });
        queryChangeBlockedUntil = Date.now() + 60000;
        return { ok: false, error: 'query_result_error', state };
      }
      await sleep(600);
    }
    mark('query_result_timeout', { keyword, condition, state });
    queryChangeBlockedUntil = Date.now() + (returnPendingOnTimeout ? 300 : 60000);
    return { ok: false, error: returnPendingOnTimeout ? 'query_result_pending' : 'query_result_timeout', state };
  };
  const runQueryWithBackoff = async (keyword, condition) => {
    const maxQueryAttempts = 3;
    for (let attempt = 1; attempt <= maxQueryAttempts; attempt += 1) {
      if (!(await waitForRequestNoiseToSettle(`before_query_attempt_${attempt}`))) {
        throw new Error('ad_rank_rate_limited');
      }
      if (!(await waitForQueryReady())) throw new Error('query_button_not_ready');
      const beforeQueryState = resultState();
      if (!(await clickText(['조회하기'], 5000))) throw new Error('query_button_click_failed');
      queryChangeBlockedUntil = Date.now() + 20000;
      mark('query_clicked_guard_started', { keyword, condition, attempt, blocked_until_ms: queryChangeBlockedUntil });
      const queryReady = await waitForQueryResult(keyword, condition, beforeQueryState.signature);
      if (queryReady.ok) return queryReady;
      mark('query_attempt_failed', { keyword, condition, attempt, error: queryReady.error, state: queryReady.state });
      if (queryReady.error === 'ad_rank_rate_limited') {
        if (attempt < maxQueryAttempts) {
          mark('query_rate_limited_retry_same_condition_immediate', { keyword, condition, attempt });
          continue;
        }
        throw new Error('ad_rank_rate_limited');
      }
      if (queryReady.error === 'query_result_error') {
        await sleep(3000);
        continue;
      }
      if (attempt < maxQueryAttempts) {
        await sleep(3000);
        continue;
      }
      return queryReady;
    }
    return { ok: false, error: 'query_retry_exhausted', state: resultState() };
  };
  const placementControl = (placementText) => {
    const target = norm(placementText);
    const aliases = target.includes('통합검색모바일') ? ['네이버통합검색모바일', '통합검색모바일']
      : target.includes('통합검색PC') ? ['네이버통합검색PC', '통합검색PC']
      : target.includes('쇼핑검색모바일') ? ['네이버쇼핑검색모바일', '쇼핑검색모바일']
      : target.includes('쇼핑검색PC') ? ['네이버쇼핑검색PC', '쇼핑검색PC']
      : [target];
    const optionClickable = (el) => {
      const baseText = norm(textOf(el));
      const baseRect = el.getBoundingClientRect();
      const label = el.closest?.('label');
      if (label) return label;
      let cur = el;
      for (let i = 0; i < 6 && cur; i += 1) {
        const role = String(cur.getAttribute?.('role') || '').toLowerCase();
        const cls = String(cur.className || '');
        const curText = norm(textOf(cur));
        const rect = cur.getBoundingClientRect();
        const scoped =
          baseText &&
          curText.includes(baseText) &&
          curText.length <= baseText.length + 24 &&
          rect.width <= baseRect.width + 120 &&
          rect.height <= baseRect.height + 40;
        if (
          scoped &&
          (
            cur.querySelector?.('input[type="radio"],input[type="checkbox"]') ||
            role === 'radio' ||
            role === 'tab' ||
            role === 'button' ||
            /radio|checkbox|tab|button|btn|item|option/i.test(cls)
          )
        ) {
          return cur;
        }
        cur = cur.parentElement;
      }
      return el.closest?.('[role="tab"],button,a,[role="button"],li') || el;
    };
    return all()
      .filter((el) => isVisible(el))
      .map((el) => {
        const text = norm(textOf(el) || el.getAttribute?.('aria-label') || el.getAttribute?.('title'));
        const matched = aliases.some((alias) => text === alias || (text.includes(alias) && text.length <= alias.length + 6));
        if (!matched) return null;
        const clickable = optionClickable(el);
        const rect = clickable.getBoundingClientRect();
        const role = String(clickable.getAttribute?.('role') || '').toLowerCase();
        const cls = String(clickable.className || '');
        const exactScore = aliases.some((alias) => text === alias) ? 1200 : 0;
        const score =
          exactScore +
          (role === 'tab' || /tab/i.test(cls) ? 320 : 0) +
          (/active|selected|on|checked/i.test(cls) ? 180 : 0) +
          (rect.width >= 70 && rect.width <= 360 && rect.height >= 24 && rect.height <= 90 ? 140 : 0) -
          Math.max(0, text.length - target.length);
        return { el: clickable, text, score, rect };
      })
      .filter(Boolean)
      .filter((x, idx, arr) => arr.findIndex((y) => y.el === x.el) === idx)
      .sort((a, b) => b.score - a.score)[0]?.el || null;
  };
  const controlInput = (control) => {
    if (!control) return null;
    if (control.matches?.('input[type="radio"],input[type="checkbox"]')) return control;
    const nested = control.querySelector?.('input[type="radio"],input[type="checkbox"]');
    if (nested) return nested;
    const forId = control.getAttribute?.('for');
    if (forId) {
      const byFor = document.getElementById(forId);
      if (byFor?.matches?.('input[type="radio"],input[type="checkbox"]')) return byFor;
    }
    return null;
  };
  const placementActiveByElement = (el) => {
    const directInput = controlInput(el);
    if (directInput) return Boolean(directInput.checked);
    const baseText = norm(textOf(el));
    const baseRect = el.getBoundingClientRect?.() || { width: 0, height: 0 };
    const chain = [];
    let cur = el;
    for (let i = 0; i < 5 && cur; i += 1) {
      chain.push(cur);
      cur = cur.parentElement;
    }
    return chain.some((node) => {
      if (node.matches?.('input[type="radio"],input[type="checkbox"]')) return Boolean(node.checked);
      const nodeText = norm(textOf(node));
      const rect = node.getBoundingClientRect?.() || { width: 0, height: 0 };
      const scoped =
        !baseText ||
        (
          nodeText.includes(baseText) &&
          nodeText.length <= baseText.length + 24 &&
          rect.width <= baseRect.width + 120 &&
          rect.height <= baseRect.height + 40
        );
      if (!scoped) return false;
      const cls = String(node.className || '');
      const ariaSelected = String(node.getAttribute?.('aria-selected') || '').toLowerCase();
      const ariaCurrent = String(node.getAttribute?.('aria-current') || '').toLowerCase();
      const pressed = String(node.getAttribute?.('aria-pressed') || '').toLowerCase();
      return ariaSelected === 'true' || ariaCurrent === 'true' || pressed === 'true' || /(^|[-_\s])(active|selected|on|checked)([-_\s]|$)/i.test(cls);
    });
  };
  const clickPlacementTab = async (placementText) => {
    for (let attempt = 1; attempt <= 3; attempt += 1) {
      const control = placementControl(placementText);
      mark('placement_control', { placementText, attempt, found: Boolean(control), text: textOf(control).slice(0, 100), className: String(control?.className || '').slice(0, 160) });
      if (!control) {
        await sleep(500);
        continue;
      }
      if (placementActiveByElement(control)) {
        mark('placement_unchanged', { placementText });
        return { ok: true, changed: false };
      }
      const input = controlInput(control);
      mark('placement_click_prepare', { placementText, attempt, control_text: textOf(control).slice(0, 100), input_found: Boolean(input), input_checked: Boolean(input?.checked) });
      const clickTarget = input || control;
      const clickInfo = singleClick(clickTarget);
      await sleep(700);
      const refreshed = placementControl(placementText);
      const activeAfter = refreshed ? placementActiveByElement(refreshed) : false;
      mark('placement_clicked', { placementText, attempt, control_text: textOf(control).slice(0, 100), click_target: clickInfo, active_after: activeAfter });
      if (activeAfter) return { ok: true, changed: true };
      if (!input) {
        mark('placement_clicked_unverified_continue', { placementText, attempt, reason: 'no_input_state_to_verify' });
        return { ok: true, changed: true };
      }
      await sleep(700);
    }
    return { ok: false, changed: false };
  };
  const waitForPlacementReady = async (placementText) => {
    const target = norm(placementText);
    const started = Date.now();
    let state = resultState();
    while (Date.now() - started < 8000) {
      state = resultState();
      const active = all().some((el) => {
        if (!isVisible(el)) return false;
        const text = norm(textOf(el));
        if (text !== target) return false;
        const cls = String(el.className || '');
        const aria = String(el.getAttribute?.('aria-selected') || '').toLowerCase();
        return aria === 'true' || /active|selected|primary|checked/i.test(cls);
      });
      if (active && !state.loading && (state.rowCount > 0 || state.noResult || state.hasResultHeader)) {
        mark('placement_result_ready', { placementText, state });
        return true;
      }
      await sleep(400);
    }
    mark('placement_result_not_ready', { placementText, state });
    return false;
  };
  const waitForPlacementActive = async (placementText) => {
    const target = norm(placementText);
    const started = Date.now();
    while (Date.now() - started < 8000) {
      const control = placementControl(placementText);
      const active = control ? placementActiveByElement(control) : false;
      if (active) {
        mark('placement_active', { placementText });
        await sleep(900);
        return true;
      }
      await sleep(400);
    }
    mark('placement_not_active', { placementText });
    return false;
  };
  const placementLabel = (placement) => ({
    'mobile-search': '네이버 통합검색 모바일',
    'pc-search': '네이버 통합검색 PC',
    'mobile-shopping': '네이버 쇼핑검색 모바일',
    'pc-shopping': '네이버 쇼핑검색 PC',
  }[placement] || placement);
  const productIdFromUrl = (u) => {
    const m = String(u || '').match(/\/products\/(\d+)/);
    return m ? m[1] : '';
  };
  const compactMatchText = (value) => String(value || '')
    .toLowerCase()
    .replace(/\s+/g, '')
    .replace(/[^\p{L}\p{N}%+]/gu, '');
  const escapeRegExp = (value) => String(value || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const hasExactCompactToken = (text, token) => {
    if (!token) return false;
    return new RegExp(`(^|[^0-9])${escapeRegExp(token)}($|[^0-9])`, 'u').test(text);
  };
  const productNameSignals = (name) => {
    const compact = compactMatchText(name);
    const stopWords = new Set(['헤나', '헤나염색', '천연', '염색약', '새치', '가루', '오일', '사용하면', '좋은', '헤어', '모발', '관리']);
    const terms = Array.from(String(name || '').matchAll(/[\p{L}\p{N}%+]+/gu))
      .map((m) => compactMatchText(m[0]))
      .filter((term) => term.length >= 2 && !/^\d/.test(term) && !stopWords.has(term));
    const quantities = Array.from(compact.matchAll(/\d+(?:개|회분|g|ml|%)?/gu)).map((m) => m[0]).filter((term) => term.length >= 2);
    return { compact, terms: Array.from(new Set(terms)), quantities: Array.from(new Set(quantities)) };
  };
  const packageCountOf = (value) => {
    const m = compactMatchText(value).match(/(\d+)(?:개|팩)/u);
    return m ? String(m[1]) : '';
  };
  const packageAliasesOf = (pack) => {
    const n = String(pack || '').trim();
    return n ? [`${n}개`, `${n}팩`].map(compactMatchText) : [];
  };
  const hasPackageAlias = (text, pack) => {
    const compact = compactMatchText(text);
    return packageAliasesOf(pack).some((token) => hasExactCompactToken(compact, token));
  };
  const rowHasProductImage = (row) => {
    const images = Array.isArray(row?.images) ? row.images : [];
    return images.some((img) => {
      const src = String(img?.src || '').trim();
      if (!src || /^data:/i.test(src) || /\.svg(?:$|\?)/i.test(src)) return false;
      const width = Number(img?.width || 0);
      const height = Number(img?.height || 0);
      return width >= 40 && height >= 40;
    });
  };
  const imageKeyOf = (value) => {
    const src = String(value || '').trim();
    if (!src || /^data:/i.test(src)) return '';
    try {
      const u = new URL(src, location.href);
      return decodeURIComponent(u.pathname || '').toLowerCase().replace(/\/+/g, '/');
    } catch (e) {
      return src.split('?')[0].toLowerCase();
    }
  };
  const rowImageMatchesProduct = (product, row) => {
    const productKey = imageKeyOf(product?.image_url || product?.imageUrl || '');
    if (!productKey) return false;
    const productTail = productKey.split('/').filter(Boolean).slice(-2).join('/');
    if (productTail.length < 12) return false;
    const images = Array.isArray(row?.images) ? row.images : [];
    return images.some((img) => {
      const rowKey = imageKeyOf(img?.src || '');
      if (!rowKey) return false;
      const rowTail = rowKey.split('/').filter(Boolean).slice(-2).join('/');
      return rowKey === productKey || rowKey.includes(productTail) || (rowTail.length >= 12 && productKey.includes(rowTail));
    });
  };
  const trackedBrandRequired = (name) => /수자타|더수자타|thesujata/u.test(String(name || ''));
  const rowHasTrackedBrand = (value) => /수자타|더수자타|thesujata/u.test(String(value || ''));
  const matchesProductNameByText = (name, rowText, row = null, product = null) => {
    const titleText = String(row?.title || rowText || '');
    const text = compactMatchText(titleText);
    if (!text) return false;
    const signals = productNameSignals(name || '');
    if (!signals.compact) return false;
    const productPack = packageCountOf(name);
    const rowPack = packageCountOf(titleText);
    if (trackedBrandRequired(name) && !rowHasTrackedBrand(titleText)) {
      return false;
    }
    if (trackedBrandRequired(name) && productPack && ['1', '2', '5', '11'].includes(productPack)) {
      if (!hasPackageAlias(titleText, productPack)) return false;
      // Naver Ads sometimes serves row thumbnails through a different image URL than product metadata.
      // Treat image equality as a positive signal, not a hard blocker; brand + exact pack count is the invariant.
      return true;
    }
    if (row?.starred) {
      return Boolean(productPack && rowPack && productPack === rowPack && /수자타|수자타헤나/u.test(titleText));
    }
    if (signals.compact.length >= 10 && (text === signals.compact || text.includes(signals.compact) || signals.compact.includes(text))) {
      return true;
    }
    if (signals.quantities.length && !signals.quantities.some((token) => hasExactCompactToken(text, token))) return false;
    let score = 0;
    for (const token of signals.terms) {
      if (text.includes(token)) score += Math.min(12, Math.max(3, token.length));
    }
    for (const token of signals.quantities) {
      if (hasExactCompactToken(text, token)) score += 10;
    }
    if (signals.compact.length >= 10 && text.includes(signals.compact.slice(0, Math.min(18, signals.compact.length)))) score += 14;
    return score >= 12;
  };
  const matchesProductByText = (product, rowText, row = null) => {
    const names = [product.name, ...(Array.isArray(product.match_names) ? product.match_names : []), product.mall_name]
      .map((value) => String(value || '').trim())
      .filter(Boolean);
    return Array.from(new Set(names)).some((name) => matchesProductNameByText(name, rowText, row, product));
  };
  const extractRanks = (products, keyword, condition) => {
    const productIds = products.map((p) => ({ ...p, product_id: productIdFromUrl(p.product_url) })).filter((p) => p.product_id);
    const rankLimit = Math.max(1, Math.min(Number(plan.rank_limit || 92) || 92, 92));
    const anchors = Array.from(document.querySelectorAll('a[href*="/products/"], a[href*="smartstore.naver.com"]'));
    const seen = new Set();
    const ranked = [];
    for (const a of anchors) {
      const href = String(a.href || a.getAttribute('href') || '');
      const pid = productIdFromUrl(href);
      if (!pid || seen.has(pid)) continue;
      seen.add(pid);
      const container = a.closest('li,div,article') || a;
      const images = Array.from(container.querySelectorAll('img')).map((img) => {
        const rect = img.getBoundingClientRect();
        return { src: img.currentSrc || img.src || '', alt: img.alt || '', width: Math.round(rect.width || img.naturalWidth || 0), height: Math.round(rect.height || img.naturalHeight || 0) };
      });
      ranked.push({ product_id: pid, href, text: textOf(container).slice(0, 500), images });
      if (ranked.length >= rankLimit) break;
    }
    if (!ranked.length) {
      const rowElements = Array.from(document.querySelectorAll('table tbody tr, [role="row"]'))
        .filter((el) => isVisible(el) && norm(textOf(el)).length > 0);
      for (const rowEl of rowElements) {
        const cells = Array.from(rowEl.querySelectorAll('td,[role="cell"],th'));
        const titleCell = cells[3] || rowEl.querySelector('.font-weight-bold') || rowEl;
        const text = textOf(rowEl).slice(0, 800);
        if (!text) continue;
        const images = Array.from(rowEl.querySelectorAll('img')).map((img) => {
          const rect = img.getBoundingClientRect();
          return { src: img.currentSrc || img.src || '', alt: img.alt || '', width: Math.round(rect.width || img.naturalWidth || 0), height: Math.round(rect.height || img.naturalHeight || 0) };
        });
        ranked.push({ product_id: '', href: '', text, title: textOf(titleCell).slice(0, 400), starred: Boolean(rowEl.querySelector('i.fa-star,.fa.fa-star')), images });
        if (ranked.length >= rankLimit) break;
      }
      mark('rank_rows_text_fallback', { keyword, condition, row_count: ranked.length, sample: ranked.slice(0, 3).map((r, i) => `${i + 1}. ${r.text}`).join('\n').slice(0, 1200) });
    }
    return productIds.map((p) => {
      const idx = ranked.findIndex((r) => (r.product_id && r.product_id === p.product_id) || (!r.product_id && matchesProductByText(p, r.text, r)));
      const matched = idx >= 0 ? ranked[idx] : null;
      const hasStarSignal = Boolean(matched && Object.prototype.hasOwnProperty.call(matched, 'starred'));
      const adType = matched && hasStarSignal ? (matched.starred ? 'search_ad' : 'advoost') : null;
      return {
        date: new Date().toISOString().slice(0, 10),
        time_slot: 'daily',
        product_url: p.product_url,
        keyword,
        gender: condition.gender,
        age_band: condition.age_band,
        placement: condition.placement,
        visible: idx >= 0,
        rank: idx >= 0 ? idx + 1 : null,
        competitor_count_above: idx >= 0 ? idx : null,
        ad_type: adType,
        status: idx >= 0 ? 'success' : 'not_visible',
        page_url: location.href,
        raw_text_sample: ranked.map((r, i) => `${i + 1}. ${r.text}`).join('\n').slice(0, 6000),
      };
    });
  };
  const asArray = (value) => (Array.isArray(value) ? value : (value == null || value === '' ? [] : [value]));
  const products = asArray(plan.products);
  const keywords = asArray(plan.keywords);
  const conditions = asArray(plan.conditions);
  const rows = [];
  if (!products.length || !keywords.length || !conditions.length) {
    return { ok: false, error: 'ad_rank_plan_empty', rows: [], stage_log: stageLog, via: 'naver_ads_exposure_status_cdp' };
  }
  if (/로그인|login/i.test(String(document.body?.innerText || ''))) {
    return { ok: false, error: 'login_required', human_action_required: true, human_action_reason: 'login_required', rows: [], page_url: location.href, stage_log: stageLog, via: 'naver_ads_exposure_status_cdp' };
  }
  const shoppingModeReady = await selectShoppingExposureMode();
  if (!shoppingModeReady) {
    return { ok: false, error: 'shopping_exposure_mode_not_ready', rows: [], page_url: location.href, stage_log: stageLog, via: 'naver_ads_exposure_status_cdp' };
  }
  for (const keyword of keywords) {
    for (const condition of conditions) {
      try {
        mark('condition_start', { keyword, condition });
        await waitForSafeConditionChange('before_condition_start');
        const keywordState = await setKeyword(keyword);
        if (!keywordState.ok) throw new Error('diagnosis_keyword_input_not_found');
        const ageState = await selectByLabel('연령', optionText('age', condition.age_band));
        if (!ageState.ok) throw new Error('age_select_failed');
        const genderState = await selectByLabel('성별', optionText('gender', condition.gender));
        if (!genderState.ok) throw new Error('gender_select_failed');
        const placementText = placementLabel(condition.placement);
        const demographicChanged = Boolean(keywordState.changed || ageState.changed || genderState.changed);
        let queryReady = null;
        const manualQueryAllowed = condition.manual_query_allowed !== false;
        if (manualQueryAllowed) {
          mark('manual_query_required', { keyword, condition, demographicChanged, placementText, manualQueryAllowed, reason: 'current_placement_first_in_sweep' });
          queryReady = await runQueryWithBackoff(keyword, condition);
        } else {
          await waitForSafeConditionChange('before_placement_tab_click');
          const beforePlacementState = resultState();
          const placementState = await clickPlacementTab(placementText);
          if (!placementState.ok) throw new Error('placement_tab_click_failed');
          if (!placementState.changed) {
            mark('placement_not_changed_before_auto_sweep', { keyword, condition, demographicChanged, placementText, manualQueryAllowed });
            throw new Error('placement_not_changed_before_auto_sweep');
          }
          // Changing the placement tab triggers Naver Ads to run the query automatically.
          // Do not click "조회하기" again here, or Naver shows the crowded request popup.
          queryChangeBlockedUntil = Date.now() + 20000;
          mark('placement_auto_query_wait', { keyword, condition, demographicChanged, placementText });
          queryReady = await waitForQueryResult(keyword, condition, beforePlacementState.signature, { timeoutMs: 12000, returnPendingOnTimeout: true, requireSignatureChanged: true });
          if (!queryReady.ok && ['query_result_pending', 'ad_rank_rate_limited', 'query_result_timeout', 'query_result_error'].includes(queryReady.error || '')) {
            mark('placement_auto_query_no_output_click_manual_query', { keyword, condition, error: queryReady.error, waited_ms: 12000 });
            queryReady = await runQueryWithBackoff(keyword, { ...condition, manual_query_allowed: true });
          }
        }
        if (!queryReady.ok) throw new Error(queryReady.error || 'query_result_not_ready');
        rows.push(...extractRanks(products, keyword, condition));
        mark('condition_done', { keyword, placement: condition.placement, total_rows: rows.length });
        mark('condition_advance_after_verified_result', { keyword, placement: condition.placement });
      } catch (e) {
        const msg = String(e?.message || e);
        for (const p of products) {
          rows.push({
            date: new Date().toISOString().slice(0, 10),
            time_slot: 'daily',
            product_url: p.product_url,
            keyword,
            gender: condition.gender,
            age_band: condition.age_band,
            placement: condition.placement,
            visible: false,
            rank: null,
            status: 'failed',
            error: msg,
            page_url: location.href,
          });
        }
        mark('condition_failed', { keyword, condition, error: msg });
        if (msg === 'ad_rank_rate_limited') {
          return { ok: false, error: msg, rows, rows_count: rows.length, product_count: products.length, keyword_count: keywords.length, condition_count: conditions.length, stage_log: stageLog, page_url: location.href, via: 'naver_ads_exposure_status_cdp' };
        }
      }
    }
  }
  return { ok: true, rows, rows_count: rows.length, product_count: products.length, keyword_count: keywords.length, condition_count: conditions.length, stage_log: stageLog, page_url: location.href, via: 'naver_ads_exposure_status_cdp' };
})()
'@
	$expression = $expression.Replace("__PLAN_JSON__", $planJson)
	if ($null -ne $Page) {
		return Invoke-CdpEvaluateOnPage -Page $Page -expression $expression -timeoutMs 240000
	}
	return Invoke-CdpEvaluate -port $port -expression $expression -timeoutMs 240000
}

function Invoke-CollectorJob([string]$ApiBaseUrl, [string]$BearerToken, [string]$DeviceId, $Job) {
	$jobId = [string]($Job.job_id ?? "")
	$urls = @($Job.urls)
	$mode = ([string]($Job.mode ?? "page_metrics")).Trim().ToLowerInvariant()
	if ([string]::IsNullOrWhiteSpace($jobId) -or $urls.Count -eq 0) { return }
	Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url "" -Status "CLAIMED" -Note "background_collector_claimed" -BearerToken $BearerToken | Out-Null
	if ($mode -eq "review_reply_daily_auto_post_cdp") {
		$url = [string]($urls[0] ?? "erp2://review-reply-daily-auto-post")
		$draftIds = @()
		try { $draftIds = @($Job.params.draft_ids) } catch { $draftIds = @() }
		$scopeToken = ""
		try { $scopeToken = [string]($Job.params.scope_token ?? "") } catch { $scopeToken = "" }
		try {
			Write-BackgroundStatus @{ running = $true; state = "REVIEW_REPLY_AUTO_POST"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; chromeProfileDir = $script:HostChromeProfileDir; chromeProfileLabel = $script:HostChromeProfileLabel }
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RUNNING" -Note "review_reply_daily_auto_post_start" -BearerToken $BearerToken | Out-Null
			$metrics = Invoke-ReviewReplyDailyAutoPost -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -CdpPort $CdpPort -DraftIds $draftIds -ScopeToken $scopeToken
			Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @(@{ url = $url; ok = $true; metrics = $metrics }) | Out-Null
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("review_reply_daily_auto_post_done: posted={0}, existing={1}, failed={2}" -f $metrics.posted, $metrics.existing_reply_synced, $metrics.failed) -BearerToken $BearerToken | Out-Null
		} catch {
			$msg = $_.Exception.Message
			try {
				Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @(@{ url = $url; ok = $false; error = $msg; metrics = @{ error = $msg; via = "review_reply_daily_auto_post_cdp" } }) | Out-Null
			} catch {}
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("review_reply_daily_auto_post_failed: " + $msg) -BearerToken $BearerToken | Out-Null
		}
		return
	}
	if ($mode -eq "shopping_rank_mobile_organic_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$url = [string]($urls[0] ?? "https://msearch.shopping.naver.com/search")
		$keywords = @()
		try { $keywords = @($Job.params.keywords) } catch { $keywords = @() }
		$rankLimit = 40
		try { $rankLimit = [int]($Job.params.rank_limit ?? 40) } catch { $rankLimit = 40 }
		if ($rankLimit -le 0 -or $rankLimit -gt 40) { $rankLimit = 40 }
		try {
			Write-BackgroundStatus @{ running = $true; state = "SCRAPING_MOBILE_ORGANIC_RANK"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; total = $keywords.Count; chromeProfileDir = $script:HostChromeProfileDir; chromeProfileLabel = $script:HostChromeProfileLabel }
			# 수집 세션은 쇼핑 주소가 아니라 네이버 모바일 첫 화면에서 시작한다(첫 키워드에서 통합검색 → 쇼핑 탭).
			$chromeAction = Start-HostChrome -port $CdpPort -startUrl $script:MobileOrganicEntryUrl -profileDir $script:HostChromeProfileDir
			$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
			if (-not $ready) { throw "cdp_port_not_open" }
			$page = Ensure-CdpPageTarget -port $CdpPort
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "SCRAPING" -Note ("mobile_organic_rank_home_start: profile={0} agent={1}/{2} entry=integrated_search" -f $script:HostChromeProfileLabel, $AgentVersion, $AgentManageNo) -BearerToken $BearerToken | Out-Null
			$sessionEntryDone = $false

			$allRows = New-Object 'System.Collections.Generic.List[object]'
			$allRankedItems = New-Object 'System.Collections.Generic.List[object]'
			$partialRows = New-Object 'System.Collections.Generic.List[object]'
			$partialRankedItems = New-Object 'System.Collections.Generic.List[object]'
			$partialFailed = 0
			$partialKeywordCount = 0
			$partialSaveBatchSize = 40
			$failed = 0
			$idx = 0
			$consecutiveNoCards = 0
			$noCardStopThreshold = 3
			$consecutiveSearchFailures = 0
			$searchFailureStopThreshold = 3
			$fatalReason = ""
			foreach ($entry in $keywords) {
				if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
				$idx += 1
				$keyword = [string]($entry.keyword ?? "")
				$productUrls = @($entry.product_urls)
				if ([string]::IsNullOrWhiteSpace($keyword) -or $productUrls.Count -le 0) { continue }
				$keywordStartedAt = Get-Date
				Write-BackgroundStatus @{ running = $true; state = "SCRAPING_MOBILE_ORGANIC_RANK"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; progress = $idx; total = $keywords.Count; keyword = $keyword }
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "SCRAPING" -Note ("mobile_organic_keyword_start {0}/{1}: {2}" -f $idx, $keywords.Count, $keyword) -BearerToken $BearerToken | Out-Null
				try {
					$expectedKeywordLiteral = $keyword | ConvertTo-Json -Compress
					if (Restore-HostChromeWindowForInput -Page $page) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "SCRAPING" -Note ("mobile_organic_window_restored {0}/{1}" -f $idx, $keywords.Count) -BearerToken $BearerToken | Out-Null
					}
					if (-not $sessionEntryDone) {
						$entryResult = Invoke-MobileOrganicIntegratedSearchEntry -Page $page -Keyword $keyword
						if ((Get-MetricValue $entryResult "ok") -ne $true) {
							$entryReason = [string](Get-MetricValue $entryResult "reason")
							if ([string]::IsNullOrWhiteSpace($entryReason)) { $entryReason = "mobile_entry_shopping_tab_not_found" }
							$entryStatus = [string](Get-MetricValue $entryResult "http_status")
							if (-not [string]::IsNullOrWhiteSpace($entryStatus) -and $entryStatus -ne "0") { $entryReason = "{0} http_{1}" -f $entryReason, $entryStatus }
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url ([string](Get-MetricValue $entryResult "page_url")) -Status "FAILED" -Note ("mobile_organic_entry_failed {0}/{1}: {2} {3}" -f $idx, $keywords.Count, $keyword, $entryReason) -BearerToken $BearerToken | Out-Null
							if ((Get-MetricValue $entryResult "fatal") -eq $true) { throw $entryReason }
							throw ("mobile_entry_failed " + $entryReason)
						}
						$sessionEntryDone = $true
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url ([string](Get-MetricValue $entryResult "page_url")) -Status "SCRAPING" -Note ("mobile_organic_entry_shopping_tab {0}/{1}: {2}" -f $idx, $keywords.Count, $keyword) -BearerToken $BearerToken | Out-Null
						$searchSubmit = @{ ok = $true }
					} else {
						$searchSubmit = Invoke-MobileOrganicSearchSubmit -Page $page -Keyword $keyword
					}
					if ((Get-MetricValue $searchSubmit "ok") -ne $true) {
						$submitReason = [string](Get-MetricValue $searchSubmit "reason")
						if ([string]::IsNullOrWhiteSpace($submitReason)) { $submitReason = "mobile_search_input_not_found" }
						$submitStatus = [string](Get-MetricValue $searchSubmit "http_status")
						if (-not [string]::IsNullOrWhiteSpace($submitStatus) -and $submitStatus -ne "0") { $submitReason = "{0} http_{1}" -f $submitReason, $submitStatus }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url ([string](Get-MetricValue $searchSubmit "page_url")) -Status "FAILED" -Note ("mobile_organic_search_submit_failed {0}/{1}: {2} {3}" -f $idx, $keywords.Count, $keyword, $submitReason) -BearerToken $BearerToken | Out-Null
						throw $submitReason
					}
					Start-Sleep -Milliseconds 800
					$resultReady = $null
					for ($waitTry = 0; $waitTry -lt 12; $waitTry++) {
						Start-Sleep -Milliseconds 350
						$resultReadyExpression = @'
(async () => {
  const expectedKeyword = __EXPECTED_KEYWORD__;
  const normalize = (v) => String(v || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const url = String(location.href || '');
  const title = String(document.title || '');
  const text = compact(document.body?.innerText || '');
  const params = new URLSearchParams(location.search || '');
  const query = params.get('query') || params.get('oquery') || '';
  const queryMatches = normalize(query) === normalize(expectedKeyword);
  const isSearchUrl = /(^|\.)msearch\.shopping\.naver\.com$/i.test(location.hostname || '') && /\/search/i.test(location.pathname || '');
  const stillInputOverlay = /최근\s*검색어|검색어를\s*입력|상품명\s*또는\s*브랜드/i.test(text.slice(0, 500)) && !/쇼핑검색|상품\s*목록|검색결과/i.test(text.slice(0, 1500));
  const hasResultChrome = /쇼핑검색|상품\s*목록|검색결과|가격비교|네이버플러스/i.test(text.slice(0, 2500));
  const html = document.documentElement ? String(document.documentElement.innerHTML || '') : '';
  const hasCardData = /themeSource|purchaseConditionInfos|collection|adId|nvMid/i.test(html);
  const hasLoadedBody = text.length > 500 && !/페이지를\s*찾을\s*수\s*없|오류가\s*발생/i.test(text.slice(0, 1200));
  let navStatus = 0;
  try {
    const nav = (performance.getEntriesByType('navigation') || [])[0];
    navStatus = Number(nav && nav.responseStatus) || 0;
  } catch (_) {}
  if ([403, 418, 429].includes(navStatus)) {
    return { ok: false, fatal: true, reason: 'mobile_search_restricted_or_captcha', http_status: navStatus, url, title, query, body_sample: ('http_' + navStatus + ' ' + text).slice(0, 600) };
  }
  if (/보안\s*확인|자동입력|captcha|캡차|로봇이\s*아닙니다|접속이\s*제한|접속이\s*일시적으로\s*제한|비정상적인\s*접근/i.test(text.slice(0, 2000))) {
    return { ok: false, fatal: true, reason: 'mobile_search_restricted_or_captcha', url, title, query, body_sample: text.slice(0, 600) };
  }
  // 검색창 검색은 페이지를 새로 받지 않을 수 있어 __NEXT_DATA__ 가 이전 키워드로 남는다. 현재 키워드 데이터가 올 때까지 기다린다.
  let nextDataFresh = false;
  let routerDataFresh = false;
  try {
    const nd = JSON.parse(document.getElementById('__NEXT_DATA__')?.textContent || 'null');
    nextDataFresh = !!nd && normalize(nd.query && nd.query.query) === normalize(expectedKeyword);
  } catch (_) {}
  try {
    const router = window.next && window.next.router;
    const sp = router.components[router.route].props.pageProps.searchParam;
    routerDataFresh = [sp.query, sp.origQuery].map(normalize).includes(normalize(expectedKeyword));
  } catch (_) {}
  const dataFresh = nextDataFresh || routerDataFresh;
  const ready = isSearchUrl && queryMatches && dataFresh && !stillInputOverlay && (hasResultChrome || hasCardData || hasLoadedBody);
  return { ok: ready, waiting: !ready, url, title, query, expected_keyword: expectedKeyword, query_matches: queryMatches, data_fresh: dataFresh, is_search_url: isSearchUrl, still_input_overlay: stillInputOverlay, has_result_chrome: hasResultChrome, has_card_data: hasCardData, has_loaded_body: hasLoadedBody, body_sample: text.slice(0, 400) };
})()
'@
						$resultReadyExpression = $resultReadyExpression.Replace("__EXPECTED_KEYWORD__", $expectedKeywordLiteral)
						$resultReady = @(Invoke-CdpEvaluateOnPage -Page $page -expression $resultReadyExpression -timeoutMs 5000) | Select-Object -Last 1
						if ((Get-MetricValue $resultReady "fatal") -eq $true) { break }
						if ((Get-MetricValue $resultReady "ok") -eq $true) { break }
					}
					if ((Get-MetricValue $resultReady "ok") -ne $true) {
						$waitReason = [string](Get-MetricValue $resultReady "reason")
						if ([string]::IsNullOrWhiteSpace($waitReason)) { $waitReason = "mobile_search_result_not_ready" }
						$waitTitle = [string](Get-MetricValue $resultReady "title")
						$waitSample = ([string](Get-MetricValue $resultReady "body_sample")) -replace "\s+", " "
						if ($waitSample.Length -gt 180) { $waitSample = $waitSample.Substring(0, 180) }
						$waitExtra = ""
						if (-not [string]::IsNullOrWhiteSpace($waitTitle)) { $waitExtra += (" title={0}" -f $waitTitle) }
						if (-not [string]::IsNullOrWhiteSpace($waitSample)) { $waitExtra += (" sample={0}" -f $waitSample) }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url ([string](Get-MetricValue $resultReady "url")) -Status "FAILED" -Note ("mobile_organic_result_wait_failed {0}/{1}: {2} {3}{4}" -f $idx, $keywords.Count, $keyword, $waitReason, $waitExtra) -BearerToken $BearerToken | Out-Null
						throw $waitReason
					}
					Start-Sleep -Milliseconds 250
					$planJson = @{ keyword = $keyword; product_urls = @($productUrls); rank_limit = $rankLimit } | ConvertTo-Json -Depth 8 -Compress
					$planLiteral = $planJson | ConvertTo-Json -Compress
					$expression = @'
(async () => {
  const plan = JSON.parse(__PLAN_JSON__);
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const normalize = (v) => compact(v).toLowerCase();
  const pageText = compact(document.body?.innerText || '');
  if (/쇼핑\s*서비스\s*접속이\s*일시적으로\s*제한|접속이\s*제한|비정상적인\s*접근|보안\s*확인|자동입력|captcha|캡차|로봇이\s*아닙니다/i.test(pageText.slice(0, 2000))) {
    return { ok: false, fatal: true, error: 'mobile_search_restricted_or_captcha', page_url: location.href, title: document.title, body_sample: pageText.slice(0, 800) };
  }
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const smoothScrollSearchResults = async () => {
    try {
      window.scrollBy({ top: 420, left: 0, behavior: 'smooth' });
      await sleep(280);
      window.scrollBy({ top: 760, left: 0, behavior: 'smooth' });
      await sleep(420);
    } catch (_) {
      try { window.scrollBy(0, 1180); } catch (_) {}
      await sleep(300);
    }
  };
  await smoothScrollSearchResults();
  const productIdFromUrl = (u) => {
    const m = String(u || '').match(/\/products\/(\d+)/);
    return m ? m[1] : '';
  };
  const productIds = new Map();
  (plan.product_urls || []).forEach((u) => {
    const id = productIdFromUrl(u);
    if (id) productIds.set(id, String(u || ''));
  });
  const allowedProductSpecs = new Map([
    ['4743750201', { itemId: '82288271914', productName: '새치 헤나 염색약 유기농 비건 천연 염색약 가루 1개' }],
    ['5897739461', { itemId: '83442238949', productName: '수자타 헤나 염색약 천연 염색약 가루 5개+호호바 오일' }],
    ['11043833896', { itemId: '88588340117', productName: '수자타 헤나 염색약 천연 염색약 가루 2개+호호바 오일' }],
    ['5532661755', { itemId: '83077157355', productName: '수자타 헤나 염색약 천연 염색약 가루 11개+호호바 오일' }],
    ['5787615984', { itemId: '83332115398', productName: '수자타 호호바오일 페이스 헤어 블랙헤드 냉압착 비정제 퓨어 100%' }],
    ['12874366496', { itemId: '90418877488', productName: '수자타 천연 허브 헤어팩 가루 100% 헤나염색 후 두피 모발 관리' }],
    ['9793965623', { itemId: '87338467896', productName: '수자타헤나 염색 후 사용하면 좋은 맥주효모 탈모 샴푸' }],
  ]);
  const targetItemIds = new Map();
  for (const [trackedId, trackedUrl] of productIds.entries()) {
    const spec = allowedProductSpecs.get(String(trackedId));
    if (spec && spec.itemId) targetItemIds.set(String(spec.itemId), { trackedId: String(trackedId), trackedUrl, spec });
  }
  const rankLimit = Math.max(1, Math.min(Number(plan.rank_limit || 40), 40));
  const blobs = [];
  document.querySelectorAll('script, script[type="application/json"]').forEach((s) => {
    const t = s.textContent || '';
    if (t.includes('themeSource') || t.includes('purchaseConditionInfos') || t.includes('"collection"') || t.includes('"adId"')) blobs.push(t);
  });
  blobs.push(document.documentElement ? document.documentElement.innerHTML || '' : '');
  let blockedHttpStatus = 0;
  try {
    const nav = (performance.getEntriesByType('navigation') || [])[0];
    const navStatus = Number(nav && nav.responseStatus) || 0;
    if ([403, 418, 429].includes(navStatus)) blockedHttpStatus = navStatus;
  } catch (_) {}
  try {
    const resourceUrls = Array.from(performance.getEntriesByType('resource') || [])
      .map((entry) => String(entry.name || ''))
      .filter((name) => /msearch\.shopping\.naver\.com/i.test(name) && /\/(?:api\/)?search\/all(?:\?|$)/i.test(name) && /[?&]query=/.test(name))
      .filter((name) => {
        try { return normalize(new URL(name).searchParams.get('query')) === normalize(plan.keyword); } catch (_) { return false; }
      })
      .slice(-6);
    for (const resourceUrl of resourceUrls) {
      try {
        const resp = await fetch(resourceUrl, { credentials: 'include' });
        const text = await resp.text();
        if (text && (text.includes('themeSource') || text.includes('"collection"'))) blobs.push(text);
      } catch (_) {}
    }
  } catch (_) {}
  if (blockedHttpStatus) {
    return { ok: false, fatal: true, error: 'mobile_search_restricted_or_captcha', http_status: blockedHttpStatus, page_url: location.href, title: document.title, body_sample: ('http_' + blockedHttpStatus + ' ' + pageText).slice(0, 800) };
  }
  // 페이지를 새로 받지 않은 검색이면 __NEXT_DATA__·HTML 에 이전 키워드 상품이 남아 있으므로 현재 키워드의 router 데이터만 쓴다.
  const expectedQuery = normalize(plan.keyword);
  let nextData = null;
  try { nextData = JSON.parse(document.getElementById('__NEXT_DATA__')?.textContent || 'null'); } catch (_) {}
  const nextDataFresh = !!nextData && normalize(nextData.query && nextData.query.query) === expectedQuery;
  let routerProps = null;
  try {
    const router = window.next && window.next.router;
    routerProps = router && router.components && router.components[router.route] ? router.components[router.route].props : null;
  } catch (_) {}
  const routerSearchParam = routerProps && routerProps.pageProps ? routerProps.pageProps.searchParam : null;
  const routerDataFresh = !!routerSearchParam && [routerSearchParam.query, routerSearchParam.origQuery].map(normalize).includes(expectedQuery);
  let dataSource = 'next_data';
  let searchParam = nextData && nextData.props && nextData.props.pageProps ? nextData.props.pageProps.searchParam : null;
  if (!nextDataFresh) {
    if (!routerDataFresh) {
      return { ok: false, fatal: false, error: 'mobile_search_stale_result_data', page_url: location.href, title: document.title, body_sample: pageText.slice(0, 400) };
    }
    blobs.length = 0;
    blobs.push(JSON.stringify(routerProps));
    dataSource = 'next_router_props';
    searchParam = routerSearchParam;
  }
  const searchParamSummary = searchParam ? { sort: searchParam.sort, pagingIndex: searchParam.pagingIndex, pagingSize: searchParam.pagingSize, productSet: searchParam.productSet, query: searchParam.query } : null;
  if (searchParam && (
    (searchParam.sort && String(searchParam.sort) !== 'rel')
    || Number(searchParam.pagingIndex || 1) !== 1
    || (searchParam.pagingSize && Number(searchParam.pagingSize) < rankLimit)
    || (searchParam.productSet && String(searchParam.productSet) !== 'total')
  )) {
    return { ok: false, fatal: false, error: 'mobile_search_param_mismatch', search_param: searchParamSummary, page_url: location.href, title: document.title };
  }
  const combined = blobs.join('\n');
  const extractBalancedObjectAt = (text, open) => {
    if (text[open] !== '{') return null;
    let depth = 0;
    let inString = false;
    let escaped = false;
    for (let i = open; i < text.length; i += 1) {
      const ch = text[i];
      if (inString) {
        if (escaped) {
          escaped = false;
        } else if (ch === '\\') {
          escaped = true;
        } else if (ch === '"') {
          inString = false;
        }
        continue;
      }
      if (ch === '"') {
        inString = true;
        continue;
      }
      if (ch === '{') depth += 1;
      if (ch === '}') {
        depth -= 1;
        if (depth === 0) return text.slice(open, i + 1);
      }
    }
    return null;
  };
  const allLexicalCardIds = new Set();
  // themeSource는 "lex:1,vec:1"처럼 여러 출처가 붙을 수 있다. lex 출처가 하나라도 있으면 검색어 일치 상품이다.
  const lexicalThemeToken = /^lex(?:ical)?(?::\d+)?$/i;
  const isLexicalThemeSource = (v) => String(v || '').split(',').some((token) => lexicalThemeToken.test(token.trim()));
  const isLexicalProductCard = (item) => (
    item
    && typeof item === 'object'
    && String(item.collection || '') === 'product'
    && isLexicalThemeSource(item.themeSource)
    && !item.adId
  );
  const collectLexicalItemsFromObject = (payload, out) => {
    const walk = (obj, depth = 0) => {
      if (!obj || depth > 14 || out.length > 500) return;
      if (Array.isArray(obj)) {
        for (const value of obj) walk(value, depth + 1);
        return;
      }
      if (typeof obj !== 'object') return;
      const item = obj.item && typeof obj.item === 'object' ? obj.item : obj;
      if (isLexicalProductCard(item)) allLexicalCardIds.add(String(item.id || ''));
      if (isLexicalProductCard(item) && targetItemIds.has(String(item.id || ''))) {
        out.push({ item, raw: JSON.stringify(item) });
      }
      for (const value of Object.values(obj)) walk(value, depth + 1);
    };
    walk(payload);
  };
  const lexicalItems = [];
  for (const blob of blobs) {
    try {
      const parsed = JSON.parse(blob);
      collectLexicalItemsFromObject(parsed, lexicalItems);
      continue;
    } catch (_) {}
    const itemKey = /"item"\s*:\s*\{/g;
    let match;
    while ((match = itemKey.exec(blob)) !== null && lexicalItems.length < 500) {
      const open = blob.indexOf('{', match.index + match[0].indexOf('{'));
      const raw = open >= 0 ? extractBalancedObjectAt(blob, open) : null;
      if (!raw) continue;
      try {
        const item = JSON.parse(raw);
        if (isLexicalProductCard(item)) allLexicalCardIds.add(String(item.id || ''));
        if (isLexicalProductCard(item) && targetItemIds.has(String(item.id || ''))) {
          lexicalItems.push({ item, raw });
        }
      } catch (_) {}
    }
  }
  if (allLexicalCardIds.size === 0) {
    // 상품 카드가 하나도 없으면 "미노출"이 아니라 읽기 실패다(제한 페이지·빈 응답·구조 변경).
    return { ok: false, fatal: false, error: 'mobile_search_no_product_cards', page_url: location.href, title: document.title, blob_count: blobs.length, body_sample: pageText.slice(0, 400) };
  }
  const rankedByProductId = new Map();
  for (const entry of lexicalItems) {
    const item = entry.item || {};
    const itemId = String(item.id || '');
    const target = targetItemIds.get(itemId);
    if (!target) continue;
    const rankValue = Number(item.rank || 0);
    if (!Number.isFinite(rankValue) || rankValue <= 0 || rankValue > rankLimit) continue;
    const rank = rankValue;
    const rankedItem = {
      keyword: String(plan.keyword || ''),
      rank,
      product_id: target.trackedId,
      product_url: target.trackedUrl,
      tracked_product_id: target.trackedId,
      tracked_product_url: target.trackedUrl,
      channel_product_id: target.trackedId,
      original_mall_product_id: target.trackedId,
      matched_item_id: itemId,
      search_item_id: itemId,
      nv_mid: Number(itemId) || 0,
      product_title: compact(item.productTitle || item.productName || target.spec.productName || ''),
      mall_name: compact(item.mallName || item.channelName || ''),
      price: Number(item.price || item.lowPrice || item.salePrice || 0) || 0,
      purchase_cnt: Number(item.purchaseCnt || item.purchaseCount || item.buyCount || 0) || 0,
      image_url: String(item.imageUrl || item.image || item.thumbnailImageUrl || '') || null,
      collection: String(item.collection || ''),
      theme_source: String(item.themeSource || ''),
      card_type: 'LEXICAL_PRODUCT',
      source_type: 'MSEARCH',
      sas_type: null,
      card_json: entry.raw || JSON.stringify(item),
      rank_source: 'naver_msearch_lexical_product_top40'
    };
    const prev = rankedByProductId.get(target.trackedId);
    if (!prev || Number(rankedItem.rank || 0) < Number(prev.rank || 0)) rankedByProductId.set(target.trackedId, rankedItem);
  }
  const ranked = Array.from(rankedByProductId.values()).sort((a, b) => Number(a.rank || 0) - Number(b.rank || 0)).slice(0, rankLimit);
  const rows = [];
  (plan.product_urls || []).forEach((u) => {
    const id = productIdFromUrl(u);
    const hit = ranked.find((x) => x.tracked_product_id === id);
    rows.push({
      keyword: String(plan.keyword || ''),
      product_url: String(u || ''),
      product_id: id,
      rank: hit ? Number(hit.rank || 0) : 0,
      matched_item_id: hit ? String(hit.matched_item_id || hit.search_item_id || '') : '',
      source: 'naver_msearch_lexical_product_top40'
    });
  });
  return {
    ok: true,
    rows,
    rows_count: rows.length,
    ranked_items: ranked,
    ranked_items_count: ranked.length,
    keyword: String(plan.keyword || ''),
    page_url: location.href,
    title: document.title,
    visible_count: rows.filter((r) => r.rank > 0).length,
    ranked_id_count: ranked.length,
    lexical_card_count: allLexicalCardIds.size,
    data_source: dataSource,
    search_param: searchParamSummary,
    match_source: 'naver_msearch_lexical_item_id',
    via: 'shopping_rank_mobile_organic_cdp'
  };
})()
'@
					$expression = $expression.Replace("__PLAN_JSON__", $planLiteral)
					$metrics = @(Invoke-CdpEvaluateOnPage -Page $page -expression $expression -timeoutMs 60000) | Select-Object -Last 1
					if ((Get-MetricValue $metrics "ok") -ne $true) {
						$failed += 1
						$partialFailed += 1
						$err = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($err)) { $err = "mobile_organic_rank_failed" }
						$httpStatus = [string](Get-MetricValue $metrics "http_status")
						if (-not [string]::IsNullOrWhiteSpace($httpStatus) -and $httpStatus -ne "0") { $err = "{0} http_{1}" -f $err, $httpStatus }
						if ($err -like "mobile_search_no_product_cards*" -or $err -like "mobile_search_stale_result_data*" -or $err -like "mobile_search_param_mismatch*") { $consecutiveNoCards += 1 } else { $consecutiveNoCards = 0 }
						if ($err -like "mobile_search_param_mismatch*") {
							$paramSummary = (Get-MetricValue $metrics "search_param") | ConvertTo-Json -Compress -Depth 4
							$err = "{0} {1}" -f $err, $paramSummary
						}
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("mobile_organic_keyword_failed {0}/{1}: {2} {3}" -f $idx, $keywords.Count, $keyword, $err) -BearerToken $BearerToken | Out-Null
						if ((Get-MetricValue $metrics "fatal") -eq $true) { $fatalReason = $err; break }
						if ($consecutiveNoCards -ge $noCardStopThreshold) {
							$fatalReason = "mobile_search_no_product_cards consecutive=$consecutiveNoCards"
							if ($err -like "mobile_search_stale_result_data*" -or $err -like "mobile_search_param_mismatch*") { $fatalReason = "{0} consecutive={1}" -f (($err -split " ")[0]), $consecutiveNoCards }
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("mobile_organic_stopped: {0}" -f $fatalReason) -BearerToken $BearerToken | Out-Null
							break
						}
						continue
					}
					$consecutiveNoCards = 0
					$consecutiveSearchFailures = 0
					foreach ($row in @(Get-MetricValue $metrics "rows")) { $allRows.Add($row) | Out-Null }
					foreach ($rankedItem in @(Get-MetricValue $metrics "ranked_items")) { $allRankedItems.Add($rankedItem) | Out-Null }
					foreach ($row in @(Get-MetricValue $metrics "rows")) { $partialRows.Add($row) | Out-Null }
					foreach ($rankedItem in @(Get-MetricValue $metrics "ranked_items")) { $partialRankedItems.Add($rankedItem) | Out-Null }
					$partialKeywordCount += 1
					$rankedIdCount = [int](Get-MetricValue $metrics "ranked_id_count")
					$visibleCount = [int](Get-MetricValue $metrics "visible_count")
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url ([string](Get-MetricValue $metrics "page_url")) -Status "SCRAPING" -Note ("mobile_organic_keyword_done {0}/{1}: rows={2} visible={3} ranked={4} cards={5} source={6}" -f $idx, $keywords.Count, @(Get-MetricValue $metrics "rows").Count, $visibleCount, $rankedIdCount, [int](Get-MetricValue $metrics "lexical_card_count"), [string](Get-MetricValue $metrics "data_source")) -BearerToken $BearerToken | Out-Null
					if ($partialKeywordCount -ge $partialSaveBatchSize) {
						$partialResult = @{
							url = $url
							ok = ($partialFailed -eq 0)
							metrics = @{
								rows = @($partialRows.ToArray())
								ranked_items = @($partialRankedItems.ToArray())
								rows_count = $partialRows.Count
								ranked_items_count = $partialRankedItems.Count
								failed_keywords = $partialFailed
								target_date = [string]($Job.target_date ?? "")
								via = "shopping_rank_mobile_organic_cdp"
								partial = $true
							}
							error = $(if ($partialFailed -gt 0) { "failed_keywords=$partialFailed" } else { $null })
						}
						Submit-CollectorPartialResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($partialResult) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url ([string](Get-MetricValue $metrics "page_url")) -Status "SCRAPING" -Note ("mobile_organic_partial_saved: keywords={0} rows={1} ranked={2} failed={3}" -f $partialKeywordCount, $partialRows.Count, $partialRankedItems.Count, $partialFailed) -BearerToken $BearerToken | Out-Null
						$partialRows.Clear()
						$partialRankedItems.Clear()
						$partialFailed = 0
						$partialKeywordCount = 0
					}
				} catch {
					$failed += 1
					$partialFailed += 1
					$keywordErr = [string]$_.Exception.Message
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("mobile_organic_keyword_error {0}/{1}: {2} {3}" -f $idx, $keywords.Count, $keyword, $keywordErr) -BearerToken $BearerToken | Out-Null
					if ($keywordErr -like "*mobile_search_restricted_or_captcha*") {
						$fatalReason = $keywordErr
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("mobile_organic_stopped: {0}" -f $fatalReason) -BearerToken $BearerToken | Out-Null
						break
					}
					if ($keywordErr -like "mobile_entry_failed*") {
						$fatalReason = $keywordErr
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("mobile_organic_stopped: {0}" -f $fatalReason) -BearerToken $BearerToken | Out-Null
						break
					}
					$consecutiveSearchFailures += 1
					if ($consecutiveSearchFailures -ge $searchFailureStopThreshold) {
						$fatalReason = "mobile_search_ui_failed consecutive={0} last={1}" -f $consecutiveSearchFailures, (($keywordErr -split " ")[0])
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("mobile_organic_stopped: {0}" -f $fatalReason) -BearerToken $BearerToken | Out-Null
						break
					}
				}
				try {
					$elapsedMs = [int](((Get-Date) - $keywordStartedAt).TotalMilliseconds)
					$targetMs = Get-Random -Minimum 6500 -Maximum 7501
					$remainingMs = [Math]::Max(0, $targetMs - $elapsedMs)
					if ($remainingMs -gt 0) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "SCRAPING" -Note ("mobile_organic_keyword_throttle {0}/{1}: elapsed_ms={2} sleep_ms={3}" -f $idx, $keywords.Count, $elapsedMs, $remainingMs) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Milliseconds $remainingMs
					}
				} catch {}
			}
			if ($partialKeywordCount -gt 0 -or $partialRows.Count -gt 0 -or $partialRankedItems.Count -gt 0 -or $partialFailed -gt 0) {
				$partialResult = @{
					url = $url
					ok = ($partialFailed -eq 0)
					metrics = @{
						rows = @($partialRows.ToArray())
						ranked_items = @($partialRankedItems.ToArray())
						rows_count = $partialRows.Count
						ranked_items_count = $partialRankedItems.Count
						failed_keywords = $partialFailed
						target_date = [string]($Job.target_date ?? "")
						via = "shopping_rank_mobile_organic_cdp"
						partial = $true
					}
					error = $(if ($partialFailed -gt 0) { "failed_keywords=$partialFailed" } else { $null })
				}
				Submit-CollectorPartialResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($partialResult) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "SCRAPING" -Note ("mobile_organic_partial_saved_final: keywords={0} rows={1} ranked={2} failed={3}" -f $partialKeywordCount, $partialRows.Count, $partialRankedItems.Count, $partialFailed) -BearerToken $BearerToken | Out-Null
			}
			$finalError = $null
			if ($failed -gt 0) { $finalError = "failed_keywords=$failed" }
			if (-not [string]::IsNullOrWhiteSpace($fatalReason)) { $finalError = "failed_keywords=$failed stopped=$fatalReason" }
			$collectedResults.Add(@{ url = $url; ok = ($failed -eq 0); metrics = @{ rows = @($allRows.ToArray()); ranked_items = @($allRankedItems.ToArray()); rows_count = $allRows.Count; ranked_items_count = $allRankedItems.Count; failed_keywords = $failed; stopped_reason = $fatalReason; target_date = [string]($Job.target_date ?? ""); via = "shopping_rank_mobile_organic_cdp" }; error = $finalError }) | Out-Null
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $(if ($failed -gt 0) { "FAILED" } else { "DONE" }) -Note ("mobile_organic_rank_collected: rows={0} ranked={1} failed={2} stopped={3}" -f $allRows.Count, $allRankedItems.Count, $failed, $fatalReason) -BearerToken $BearerToken | Out-Null
		} catch {
			$msg = $_.Exception.Message
			$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ error = $msg; via = "shopping_rank_mobile_organic_host_agent" } }) | Out-Null
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "shopping_rank_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$url = [string]($urls[0] ?? "https://www.naver.com")
		$keywords = @()
		try { $keywords = @($Job.params.keywords) } catch { $keywords = @() }
		$originalKeywordCount = $keywords.Count
		$shoppingRankSafetyKeywordLimit = 1
		if ($shoppingRankSafetyKeywordLimit -gt 0 -and $keywords.Count -gt $shoppingRankSafetyKeywordLimit) {
			$keywords = @($keywords | Select-Object -First $shoppingRankSafetyKeywordLimit)
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "INFO" -Note ("shopping_rank_safety_keyword_limit: {0}->{1}" -f $originalKeywordCount, $keywords.Count) -BearerToken $BearerToken | Out-Null
		}
		$rankLimit = 40
		try {
			if ($null -ne $Job.params -and $null -ne $Job.params.rank_limit) { $rankLimit = [int]$Job.params.rank_limit }
		} catch { $rankLimit = 40 }
				$allRows = New-Object 'System.Collections.Generic.List[object]'
		$allRankedItems = New-Object 'System.Collections.Generic.List[object]'
		$failed = 0
		$attempt = 0
		$done = $false
		while ($attempt -lt 3 -and -not $done) {
			$attempt += 1
			try {
				Write-BackgroundStatus @{ running = $true; state = "SCRAPING_SHOPPING_RANK"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt; total = $keywords.Count; chromeProfileDir = $script:HostChromeProfileDir; chromeProfileLabel = $script:HostChromeProfileLabel }
				$startUrl = $url
				$chromeAction = Start-HostChrome -port $CdpPort -startUrl $startUrl -profileDir $script:HostChromeProfileDir
				$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
				if (-not $ready) { throw "cdp_port_not_open" }
				$page = Ensure-CdpPageTarget -port $CdpPort -startUrl $startUrl
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $startUrl -Status "SCRAPING" -Note ("shopping_rank_shopping_home_start: profile={0}" -f $script:HostChromeProfileLabel) -BearerToken $BearerToken | Out-Null
				if ($false -and $keywords.Count -gt 0) {
					$entryKeyword = [string]($keywords[0].keyword ?? "")
					if (-not [string]::IsNullOrWhiteSpace($entryKeyword)) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url "https://www.naver.com" -Status "SCRAPING" -Note ("shopping_rank_naver_entry_start: {0}" -f $entryKeyword) -BearerToken $BearerToken | Out-Null
						Invoke-CdpNavigateOnPage -Page $page -url "https://www.naver.com"
						Start-Sleep -Seconds 3
						$entrySearchExpression = @'
(() => {
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 40 && r.height > 12;
  };
  const hit = Array.from(document.querySelectorAll('input, textarea')).filter(visible).map((el) => {
    const text = compact([el.getAttribute('title'), el.getAttribute('placeholder'), el.getAttribute('aria-label'), el.name, el.id, el.className].join(' '));
    const r = el.getBoundingClientRect();
    let score = 0;
    if (/검색|query|search/i.test(text)) score += 1000;
    if (r.top < window.innerHeight * 0.35) score += 100;
    return { el, score };
  }).sort((a, b) => b.score - a.score)[0];
  if (!hit) return { ok: false, reason: 'naver_search_input_not_found', page_url: location.href, title: document.title };
  const input = hit.el;
  const r = input.getBoundingClientRect();
  return { ok: true, action: 'naver_search_input_found', x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2, page_url: location.href, title: document.title };
})()
'@
						$entrySearch = @(Invoke-CdpEvaluateOnPage -Page $page -expression $entrySearchExpression -timeoutMs 10000) | Select-Object -Last 1
						if ((Get-MetricValue $entrySearch "ok") -ne $true) { throw ([string](Get-MetricValue $entrySearch "reason")) }
						Invoke-CdpTrustedMouseClick -port $CdpPort -X ([double](Get-MetricValue $entrySearch "x")) -Y ([double](Get-MetricValue $entrySearch "y"))
						Start-Sleep -Milliseconds 180
						Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyDown"; key = "Control"; code = "ControlLeft"; windowsVirtualKeyCode = 17; nativeVirtualKeyCode = 17; modifiers = 2 } -id 9381 -timeoutMs 5000 | Out-Null
						Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyDown"; key = "a"; code = "KeyA"; windowsVirtualKeyCode = 65; nativeVirtualKeyCode = 65; modifiers = 2 } -id 9382 -timeoutMs 5000 | Out-Null
						Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyUp"; key = "a"; code = "KeyA"; windowsVirtualKeyCode = 65; nativeVirtualKeyCode = 65; modifiers = 2 } -id 9383 -timeoutMs 5000 | Out-Null
						Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyUp"; key = "Control"; code = "ControlLeft"; windowsVirtualKeyCode = 17; nativeVirtualKeyCode = 17; modifiers = 0 } -id 9384 -timeoutMs 5000 | Out-Null
						Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyDown"; key = "Backspace"; code = "Backspace"; windowsVirtualKeyCode = 8; nativeVirtualKeyCode = 8 } -id 9385 -timeoutMs 5000 | Out-Null
						Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyUp"; key = "Backspace"; code = "Backspace"; windowsVirtualKeyCode = 8; nativeVirtualKeyCode = 8 } -id 9386 -timeoutMs 5000 | Out-Null
						Invoke-CdpPageCommand -port $CdpPort -method "Input.insertText" -params @{ text = $entryKeyword } -id 9387 -timeoutMs 5000 | Out-Null
						Start-Sleep -Milliseconds 350
						$entrySubmit = @(Invoke-CdpEvaluateOnPage -Page $page -expression @'
(() => {
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 10 && r.height > 10;
  };
  const active = document.activeElement;
  const form = active && active.closest ? active.closest('form') : null;
  const controls = Array.from((form || document).querySelectorAll('button, input[type="submit"], a, [role="button"]')).filter(visible);
  const hit = controls.find((el) => /검색|search/i.test(compact([el.innerText, el.textContent, el.value, el.title, el.getAttribute('aria-label'), el.id, el.className].join(' '))))
    || controls.find((el) => /btn|search/i.test(String(el.id || '') + ' ' + String(el.className || '')))
    || controls[0];
  if (!hit) return { ok: false, reason: 'naver_search_submit_button_not_found', page_url: location.href, title: document.title };
  try { hit.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
  const r = hit.getBoundingClientRect();
  return { ok: true, action: 'naver_search_submit_button_found', x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2, page_url: location.href, title: document.title };
})()
'@ -timeoutMs 10000) | Select-Object -Last 1
						if ((Get-MetricValue $entrySubmit "ok") -eq $true) {
							Invoke-CdpTrustedMouseClick -port $CdpPort -X ([double](Get-MetricValue $entrySubmit "x")) -Y ([double](Get-MetricValue $entrySubmit "y"))
						} else {
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url "https://www.naver.com" -Status "RETRYING" -Note ([string](Get-MetricValue $entrySubmit "reason")) -BearerToken $BearerToken | Out-Null
							Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "rawKeyDown"; key = "Enter"; code = "Enter"; windowsVirtualKeyCode = 13; nativeVirtualKeyCode = 13 } -id 9388 -timeoutMs 5000 | Out-Null
							Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyUp"; key = "Enter"; code = "Enter"; windowsVirtualKeyCode = 13; nativeVirtualKeyCode = 13 } -id 9389 -timeoutMs 5000 | Out-Null
						}
						Start-Sleep -Seconds 5
						$entryAfterSubmit = @(Invoke-CdpEvaluateOnPage -Page $page -expression @'
(() => {
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const url = String(location.href || '');
  const title = String(document.title || '');
  const body = compact(document.body?.innerText || '').slice(0, 800);
  const stillMain = /(^|\.)naver\.com$/i.test(location.hostname) && !/search/i.test(url);
  return { ok: !stillMain, url, title, body_sample: body };
})()
'@ -timeoutMs 5000) | Select-Object -Last 1
						if ((Get-MetricValue $entryAfterSubmit "ok") -ne $true) {
							$bodySample = [string](Get-MetricValue $entryAfterSubmit "body_sample")
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url ([string](Get-MetricValue $entryAfterSubmit "url")) -Status "FAILED" -Note ("naver_main_search_submit_failed: {0}" -f $bodySample.Substring(0, [Math]::Min(180, $bodySample.Length))) -BearerToken $BearerToken | Out-Null
							throw "naver_main_search_submit_failed"
						}
						$moreLink = @(Invoke-CdpEvaluateOnPage -Page $page -expression @'
(() => {
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => {
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 30 && r.height > 10;
  };
  const controls = Array.from(document.querySelectorAll('a, button, [role="button"]')).filter(visible);
  const hit = controls.find((el) => /네이버\s*가격비교\s*더보기|가격비교\s*더보기/i.test(compact(el.innerText || el.textContent || el.getAttribute('aria-label') || '')))
    || controls.find((el) => /search\.shopping\.naver\.com\/search\/all/i.test(String(el.href || el.getAttribute('href') || '')));
  if (!hit) {
    return {
      ok: false,
      reason: 'naver_price_compare_more_not_found',
      page_url: location.href,
      title: document.title,
      body_sample: compact(document.body?.innerText || '').slice(0, 800),
    };
  }
  try { hit.scrollIntoView({ block: 'center', inline: 'center' }); } catch (e) {}
  const href = String(hit.href || hit.getAttribute('href') || '');
  const r = hit.getBoundingClientRect();
  return { ok: true, action: 'naver_price_compare_more_found', href, x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2, page_url: location.href };
})()
'@ -timeoutMs 10000) | Select-Object -Last 1
						if ((Get-MetricValue $moreLink "ok") -ne $true) { throw ([string](Get-MetricValue $moreLink "reason")) }
						Invoke-CdpTrustedMouseClick -port $CdpPort -X ([double](Get-MetricValue $moreLink "x")) -Y ([double](Get-MetricValue $moreLink "y"))
						Start-Sleep -Seconds 5
						$tokenDiag = @(Invoke-CdpEvaluateOnPage -Page $page -expression @'
(() => {
  const keys = (store) => {
    try { return Array.from({ length: store.length }, (_, i) => store.key(i)).filter(Boolean).slice(0, 20); } catch (e) { return ['ERR:' + e.message]; }
  };
  const cookieNames = String(document.cookie || '').split(';').map((x) => x.trim().split('=')[0]).filter(Boolean).slice(0, 20);
  return {
    ok: true,
    url: location.href,
    title: document.title,
    cookie_names: cookieNames,
    local_storage_keys: keys(localStorage),
    session_storage_keys: keys(sessionStorage),
    webdriver: navigator.webdriver === true,
  };
})()
'@ -timeoutMs 5000) | Select-Object -Last 1
						$diagCookieNames = @((Get-MetricValue $tokenDiag "cookie_names") | Select-Object -First 8)
						$diagLocalKeys = @((Get-MetricValue $tokenDiag "local_storage_keys") | Select-Object -First 8)
						$diagSessionKeys = @((Get-MetricValue $tokenDiag "session_storage_keys") | Select-Object -First 8)
						$diagWebdriver = [string](Get-MetricValue $tokenDiag "webdriver")
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url ([string](Get-MetricValue $tokenDiag "url")) -Status "SCRAPING" -Note ("shopping_rank_browser_token_keys: cookies={0} local={1} session={2} webdriver={3}" -f ($diagCookieNames -join "|"), ($diagLocalKeys -join "|"), ($diagSessionKeys -join "|"), $diagWebdriver) -BearerToken $BearerToken | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url "https://www.naver.com" -Status "SCRAPING" -Note "shopping_rank_naver_entry_done" -BearerToken $BearerToken | Out-Null
					}
				}
				$pageReady = $false
				for ($readyAttempt = 1; $readyAttempt -le 30; $readyAttempt += 1) {
					$readyState = @(Invoke-CdpEvaluateOnPage -Page $page -expression @'
(() => {
  const visible = (el) => { const s=getComputedStyle(el); const r=el.getBoundingClientRect(); return s.display!=='none' && s.visibility!=='hidden' && r.width>20 && r.height>10; };
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const inputs = Array.from(document.querySelectorAll('input, textarea, [contenteditable="true"]')).filter(visible);
  const hasSearchInput = inputs.some((el) => /검색|상품|브랜드|입력|query|search/i.test(compact([el.getAttribute('placeholder'), el.getAttribute('title'), el.getAttribute('aria-label'), el.getAttribute('name'), el.id, el.className].join(' '))));
  return { ok: hasSearchInput, input_count: inputs.length, page_url: location.href, title: document.title };
})()
'@ -timeoutMs 5000) | Select-Object -Last 1
					if ((Get-MetricValue $readyState "ok") -eq $true) {
						$pageReady = $true
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "SCRAPING" -Note ("shopping_rank_page_ready: {0}s" -f $readyAttempt) -BearerToken $BearerToken | Out-Null
						break
					}
					Start-Sleep -Seconds 1
				}
				if (-not $pageReady) {
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "shopping_rank_page_ready_timeout_after_30s" -BearerToken $BearerToken | Out-Null
				}
				$idx = 0
				$fatalShoppingError = $null
				$shoppingRankDelayMinSec = 6
				$shoppingRankDelayMaxSec = 7
				$shoppingRankBatchSize = 50
				$shoppingRankBatchPauseMinSec = 60
				$shoppingRankBatchPauseMaxSec = 120
				foreach ($entry in $keywords) {
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					if (-not [string]::IsNullOrWhiteSpace($fatalShoppingError)) { break }
					$idx += 1
					$keyword = [string]($entry.keyword ?? "")
					$productUrls = @($entry.product_urls)
					if ([string]::IsNullOrWhiteSpace($keyword) -or $productUrls.Count -le 0) { continue }
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_SHOPPING_RANK"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt; progress = $idx; total = $keywords.Count; keyword = $keyword }
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "SCRAPING" -Note ("shopping_rank_keyword_start {0}/{1}: {2}" -f $idx, $keywords.Count, $keyword) -BearerToken $BearerToken | Out-Null
					try {
					$inputHit = @(Invoke-CdpEvaluateOnPage -Page $page -expression @'
(() => {
  window.scrollTo(0, 0);
  const visible = (el) => { const s=getComputedStyle(el); const r=el.getBoundingClientRect(); return s.display!=='none' && s.visibility!=='hidden' && r.width>20 && r.height>10; };
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const pageText = compact(document.body?.innerText || '');
  if (/nid\.naver\.com|login/i.test(location.href) || /NAVER\s*로그인|로그인\s*상태\s*유지|아이디|비밀번호/i.test(pageText.slice(0, 2000))) {
    return { ok: false, reason: 'naver_login_required', human_action_required: true, page_url: location.href, title: document.title, body_sample: pageText.slice(0, 800) };
  }
  if (/보안\s*확인|자동입력|captcha|캡차|로봇이\s*아닙니다/i.test(pageText.slice(0, 2000))) {
    return { ok: false, reason: 'shopping_rank_human_verification_required', human_action_required: true, page_url: location.href, title: document.title, body_sample: pageText.slice(0, 800) };
  }
  if (/쇼핑\s*서비스\s*접속이\s*일시적으로\s*제한|쇼핑서비스접속이일시적으로제한|짧은\s*시간\s*내\s*너무\s*많은\s*요청|비정상적인\s*접근/i.test(pageText.slice(0, 2000))) {
    return { ok: false, reason: 'shopping_service_restricted', fatal: true, page_url: location.href, title: document.title, body_sample: pageText.slice(0, 800) };
  }
  const inputs = Array.from(document.querySelectorAll('input, textarea, [contenteditable="true"]')).filter(visible);
  const hit = inputs.map((el) => {
    const r = el.getBoundingClientRect();
    const t = compact([el.getAttribute('placeholder'), el.getAttribute('title'), el.getAttribute('aria-label'), el.getAttribute('name'), el.id, el.className].join(' '));
    let score = 0;
    if (/검색|상품|브랜드|입력|query|search/i.test(t)) score += 1000;
    if (r.top < window.innerHeight * 0.45) score += 200;
    if (r.width > 180) score += 100;
    return { el, score, x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2, text: t };
  }).sort((a, b) => b.score - a.score)[0];
  if (!hit) return { ok: false, reason: 'shopping_search_input_not_found', input_count: inputs.length, page_url: location.href, title: document.title };
  hit.el.focus();
  return { ok: true, x: hit.x, y: hit.y, text: hit.text, page_url: location.href, title: document.title };
})()
'@ -timeoutMs 10000) | Select-Object -Last 1
					if ((Get-MetricValue $inputHit "ok") -ne $true) {
						$inputReason = [string](Get-MetricValue $inputHit "reason")
						if ([string]::IsNullOrWhiteSpace($inputReason)) { $inputReason = "shopping_search_input_not_found" }
						if ((Get-MetricValue $inputHit "human_action_required") -eq $true -or $inputReason -match "login_required|naver_login_required|captcha|security|human_verification|보안|캡차|자동입력|로봇|로그인|아이디|비밀번호") {
							Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $inputReason; attempt = $attempt; progress = $idx; total = $keywords.Count }
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "HUMAN_ACTION_REQUIRED" -Note $inputReason -BearerToken $BearerToken | Out-Null
							if (-not (Wait-HostChromeHumanActionOrCancel -port $CdpPort -TimeoutSec 86400 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url -Reason $inputReason)) { return }
							Hide-HostChrome -port $CdpPort | Out-Null
							$inputHit = @(Invoke-CdpEvaluateOnPage -Page $page -expression @'
(() => {
  window.scrollTo(0, 0);
  const visible = (el) => { const s=getComputedStyle(el); const r=el.getBoundingClientRect(); return s.display!=='none' && s.visibility!=='hidden' && r.width>20 && r.height>10; };
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const pageText = compact(document.body?.innerText || '');
  if (/nid\.naver\.com|login/i.test(location.href) || /NAVER\s*로그인|로그인\s*상태\s*유지|아이디|비밀번호/i.test(pageText.slice(0, 2000))) {
    return { ok: false, reason: 'naver_login_required', human_action_required: true, page_url: location.href, title: document.title, body_sample: pageText.slice(0, 800) };
  }
  const inputs = Array.from(document.querySelectorAll('input, textarea, [contenteditable="true"]')).filter(visible);
  const hit = inputs.map((el) => {
    const r = el.getBoundingClientRect();
    const t = compact([el.getAttribute('placeholder'), el.getAttribute('title'), el.getAttribute('aria-label'), el.getAttribute('name'), el.id, el.className].join(' '));
    let score = 0;
    if (/검색|상품|브랜드|입력|query|search/i.test(t)) score += 1000;
    if (r.top < window.innerHeight * 0.45) score += 200;
    if (r.width > 180) score += 100;
    return { el, score, x: (r.left + r.right) / 2, y: (r.top + r.bottom) / 2, text: t };
  }).sort((a, b) => b.score - a.score)[0];
  if (!hit) return { ok: false, reason: 'shopping_search_input_not_found', input_count: inputs.length, page_url: location.href, title: document.title };
  hit.el.focus();
  return { ok: true, x: hit.x, y: hit.y, text: hit.text, page_url: location.href, title: document.title };
})()
'@ -timeoutMs 10000) | Select-Object -Last 1
							$inputReason = [string](Get-MetricValue $inputHit "reason")
						}
						if ((Get-MetricValue $inputHit "ok") -ne $true) {
							if ([string]::IsNullOrWhiteSpace($inputReason)) { $inputReason = "shopping_search_input_not_found" }
							if ((Get-MetricValue $inputHit "fatal") -eq $true -or $inputReason -match "mobile_search_restricted_or_captcha|shopping_service_restricted|shopping_access_limited|http_403|http_418|http_429|captcha|security|보안|제한|비정상") {
								$fatalShoppingError = $inputReason
								Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("shopping_rank_fatal_input {0}/{1}: {2} {3}" -f $idx, $keywords.Count, $keyword, $inputReason) -BearerToken $BearerToken | Out-Null
								break
							}
							throw $inputReason
						}
					}
					$inputPageUrl = [string](Get-MetricValue $inputHit "page_url")
					$inputTitle = [string](Get-MetricValue $inputHit "title")
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $inputPageUrl -Status "SCRAPING" -Note ("shopping_rank_input_ready {0}/{1}: {2} title={3}" -f $idx, $keywords.Count, $keyword, $inputTitle) -BearerToken $BearerToken | Out-Null
					try {
						Invoke-CdpTrustedMouseClick -port $CdpPort -X ([double](Get-MetricValue $inputHit "x")) -Y ([double](Get-MetricValue $inputHit "y"))
					} catch {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("shopping_rank_mouse_click_fallback {0}/{1}: {2}" -f $idx, $keywords.Count, $_.Exception.Message) -BearerToken $BearerToken | Out-Null
					}
					Start-Sleep -Milliseconds 150
					Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyDown"; key = "Control"; code = "ControlLeft"; windowsVirtualKeyCode = 17; nativeVirtualKeyCode = 17; modifiers = 2 } -id 9401 -timeoutMs 5000 | Out-Null
					Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyDown"; key = "a"; code = "KeyA"; windowsVirtualKeyCode = 65; nativeVirtualKeyCode = 65; modifiers = 2 } -id 9402 -timeoutMs 5000 | Out-Null
					Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyUp"; key = "a"; code = "KeyA"; windowsVirtualKeyCode = 65; nativeVirtualKeyCode = 65; modifiers = 2 } -id 9403 -timeoutMs 5000 | Out-Null
					Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyUp"; key = "Control"; code = "ControlLeft"; windowsVirtualKeyCode = 17; nativeVirtualKeyCode = 17; modifiers = 0 } -id 9404 -timeoutMs 5000 | Out-Null
					Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyDown"; key = "Backspace"; code = "Backspace"; windowsVirtualKeyCode = 8; nativeVirtualKeyCode = 8 } -id 9405 -timeoutMs 5000 | Out-Null
					Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyUp"; key = "Backspace"; code = "Backspace"; windowsVirtualKeyCode = 8; nativeVirtualKeyCode = 8 } -id 9406 -timeoutMs 5000 | Out-Null
					Invoke-CdpPageCommand -port $CdpPort -method "Input.insertText" -params @{ text = $keyword } -id 9407 -timeoutMs 5000 | Out-Null
					Start-Sleep -Milliseconds 250
					Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "rawKeyDown"; key = "Enter"; code = "Enter"; windowsVirtualKeyCode = 13; nativeVirtualKeyCode = 13 } -id 9408 -timeoutMs 5000 | Out-Null
					Invoke-CdpPageCommand -port $CdpPort -method "Input.dispatchKeyEvent" -params @{ type = "keyUp"; key = "Enter"; code = "Enter"; windowsVirtualKeyCode = 13; nativeVirtualKeyCode = 13 } -id 9409 -timeoutMs 5000 | Out-Null
					Start-Sleep -Seconds 3
					$postSearchGuard = @(Invoke-CdpEvaluateOnPage -Page $page -expression @'
(() => {
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const text = compact(document.body?.innerText || '');
  const sample = text.slice(0, 1000);
  if (/쇼핑\s*서비스\s*접속이\s*일시적으로\s*제한|쇼핑서비스접속이일시적으로제한|짧은\s*시간\s*내\s*너무\s*많은\s*요청|비정상적인\s*접근|자동입력|captcha|캡차|로봇이\s*아닙니다/i.test(sample)) {
    return { ok: false, reason: 'shopping_service_restricted_after_search', page_url: location.href, title: document.title, body_sample: sample };
  }
  return { ok: true, page_url: location.href, title: document.title, body_sample: sample };
})()
'@ -timeoutMs 10000) | Select-Object -Last 1
					if ((Get-MetricValue $postSearchGuard "ok") -ne $true) {
						$inputPageUrl = [string](Get-MetricValue $postSearchGuard "page_url")
						$inputTitle = [string](Get-MetricValue $postSearchGuard "title")
						$fatalShoppingError = [string](Get-MetricValue $postSearchGuard "reason")
						if ([string]::IsNullOrWhiteSpace($fatalShoppingError)) { $fatalShoppingError = "shopping_service_restricted_after_search" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $inputPageUrl -Status "FAILED" -Note ("shopping_rank_post_search_restricted {0}/{1}: {2} title={3}" -f $idx, $keywords.Count, $keyword, $inputTitle) -BearerToken $BearerToken | Out-Null
						break
					}
					$planJson = @{ keyword = $keyword; product_urls = @($productUrls); rank_limit = $rankLimit; skip_search = $true } | ConvertTo-Json -Depth 8 -Compress
					$planLiteral = $planJson | ConvertTo-Json -Compress
					$expression = @'
(async () => {
  const plan = JSON.parse(__PLAN_JSON__);
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const compact = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const trackedIdOf = (url) => {
    const m = String(url || '').match(/\/products\/(\d+)/);
    return m ? m[1] : '';
  };
  const mainProductIdOf = (url) => {
    const m = String(url || '').match(/smartstore\.naver\.com\/main\/products\/(\d+)/i);
    return m ? m[1] : '';
  };
  const productUrls = Array.isArray(plan.product_urls) ? plan.product_urls.map(String) : [];
  const productIds = new Map(productUrls.map((u) => [trackedIdOf(u), u]).filter(([id]) => !!id));
  const rows = productUrls.map((u) => ({ product_url: u, keyword: String(plan.keyword || ''), rank: 0, status: 'not_visible' }));
  const restrictedPattern = /쇼핑\s*서비스\s*접속이\s*일시적으로\s*제한|쇼핑서비스접속이일시적으로제한|짧은\s*시간\s*내\s*너무\s*많은\s*요청|비정상적인\s*접근|보안\s*확인|captcha|캡차/i;
  const humanVerifyPattern = /보안\s*확인|자동입력|captcha|캡차|로봇이\s*아닙니다/i;
  const restrictedResult = (stage) => {
    const body = compact(document.body?.innerText || '').slice(0, 2000);
    const human = humanVerifyPattern.test(body);
    return {
      ok: false,
      fatal: !human,
      human_action_required: human,
      error: human ? 'shopping_rank_human_verification_required' : 'shopping_service_restricted',
      stage,
      rows,
      page_url: location.href,
      title: document.title,
      body_sample: body.slice(0, 800),
    };
  };
  const setRank = (productUrl, rank) => {
    const row = rows.find((x) => x.product_url === productUrl);
    if (row && (!row.rank || row.rank <= 0 || rank < row.rank)) {
      row.rank = rank;
      row.status = 'ok';
    }
  };
  if (!plan.skip_search && !/search\.shopping\.naver\.com/i.test(location.hostname)) {
    location.href = 'https://search.shopping.naver.com/home';
    await sleep(4000);
  }
  if (restrictedPattern.test(compact(document.body?.innerText || '').slice(0, 2000))) {
    return restrictedResult('before_keyword_search');
  }
  if (!plan.skip_search) {
  let input = Array.from(document.querySelectorAll('input')).find((el) => {
    const p = compact(el.getAttribute('placeholder'));
    const t = compact(el.getAttribute('title'));
    const n = compact(el.getAttribute('name'));
    return /상품|브랜드|검색|입력|query/i.test(p + ' ' + t + ' ' + n);
  }) || document.querySelector('input[type="search"], input[name="query"], input');
  if (!input) return { ok: false, error: 'shopping_search_input_not_found', rows, page_url: location.href, title: document.title, body_sample: compact(document.body?.innerText || '').slice(0, 800) };
  input.focus();
  input.value = '';
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.value = String(plan.keyword || '');
  input.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: String(plan.keyword || '') }));
  await sleep(250);
  const form = input.closest('form');
  if (form && typeof form.requestSubmit === 'function') {
    form.requestSubmit();
  } else {
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
    input.dispatchEvent(new KeyboardEvent('keyup', { key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }));
  }
  await sleep(3000);
  }
  const blockedText = compact(document.body?.innerText || '');
  if (restrictedPattern.test(blockedText.slice(0, 2000))) {
    return restrictedResult('after_keyword_search');
  }

  const isAdItem = (raw) => {
    if (!raw || typeof raw !== 'object') return false;
    if (raw.adId || raw.adType || raw.adProductName || raw.adsrTypeCd) return true;
    const text = compact([raw.productTitle, raw.productName, raw.title, raw.name, raw.adProductName].join(' '));
    return /(^|\s)광고(\s|$)|AD\s*상품|파워링크/i.test(text);
  };

  const collectCompositeItems = (payload) => {
    const out = [];
    const walk = (obj, depth = 0) => {
      if (!obj || depth > 10 || out.length > 300) return;
      if (Array.isArray(obj)) {
        for (const v of obj) walk(v, depth + 1);
        return;
      }
      if (typeof obj !== 'object') return;
      const composite = obj.compositeList;
      if (composite && typeof composite === 'object' && Array.isArray(composite.list)) {
        for (const row of composite.list) {
          const raw = row && typeof row === 'object' && row.item ? row.item : row;
          if (raw && typeof raw === 'object') out.push(raw);
        }
      }
      for (const v of Object.values(obj)) walk(v, depth + 1);
    };
    walk(payload);
    return out;
  };

  const collectMainProductItems = (payload) => {
    const out = [];
    const seen = new Set();
    const walk = (obj, depth = 0) => {
      if (!obj || depth > 12 || out.length > 400) return;
      if (Array.isArray(obj)) {
        for (const v of obj) walk(v, depth + 1);
        return;
      }
      if (typeof obj !== 'object') return;
      const urls = [obj.mallProductUrl, obj.mallPcUrl, obj.productUrl, obj.link, obj.url]
        .map((v) => String(v || ''))
        .filter(Boolean);
      for (const u of urls) {
        const id = mainProductIdOf(u);
        if (!id || seen.has(id)) continue;
        seen.add(id);
        out.push({ id, url: u, raw: obj });
        break;
      }
      for (const v of Object.values(obj)) walk(v, depth + 1);
    };
    walk(payload);
    return out;
  };

  const toRankedItem = (item, rank) => {
    const id = String(item.id || '');
    const url0 = String(item.url || '');
    const url = /smartstore\.naver\.com\/main\/products\/\d+/i.test(url0)
      ? url0
      : (id ? ('https://smartstore.naver.com/main/products/' + id) : '');
    const raw = item.raw && typeof item.raw === 'object' ? item.raw : {};
    return {
      keyword: String(plan.keyword || ''),
      rank: Number(rank) || 0,
      product_id: id,
      product_url: url,
      product_title: compact(raw.productTitle || raw.productName || raw.title || raw.name || ''),
      mall_name: compact(raw.mallName || raw.channelName || raw.storeName || ''),
      price: Number(raw.price || raw.lowPrice || 0) || 0,
      purchase_cnt: Number(raw.purchaseCnt || raw.buyCount || raw.purchaseCount || 0) || 0,
      image_url: String(raw.imageUrl || raw.image || raw.thumbnailImageUrl || '') || null,
    };
  };

  let source = 'none';
  let rankedItems = [];
  let apiStatus = null;
  let apiError = null;

  // 1) __NEXT_DATA__ / embedded JSON scripts.
  // Do not issue an extra fetch to search.shopping.naver.com/api/search/all.
  // The collector should only read data already loaded by the visible page flow.
  if (rankedItems.length <= 0) {
    try {
      const payloads = [];
      const next = document.querySelector('#__NEXT_DATA__');
      if (next && next.textContent) payloads.push(JSON.parse(next.textContent));
      for (const s of Array.from(document.querySelectorAll('script[type="application/json"]')).slice(0, 20)) {
        try { payloads.push(JSON.parse(s.textContent || '')); } catch {}
      }
      const uniq = [];
      const seen = new Set();
      for (const payload of payloads) {
        const composite = collectCompositeItems(payload);
        const candidates = composite.length
          ? composite.map((raw) => {
              const u = String(raw.mallProductUrl || raw.mallPcUrl || '');
              const id = mainProductIdOf(u) || String(raw.mallProductId || '');
              return id ? { id, url: u || ('https://smartstore.naver.com/main/products/' + id), raw } : null;
            }).filter(Boolean)
          : collectMainProductItems(payload);
        for (const item of candidates) {
          if (!item.id || seen.has(item.id)) continue;
          if (isAdItem(item.raw)) continue;
          seen.add(item.id);
          uniq.push(item);
          if (uniq.length >= Number(plan.rank_limit || 40)) break;
        }
        if (uniq.length > 0) break;
      }
      if (uniq.length > 0) {
        rankedItems = uniq.map((item, idx) => toRankedItem(item, idx + 1));
        source = 'page_json_main_products';
      }
    } catch {}
  }

  // 2) last resort: HTML text scan for unique main/products/<ID>
  if (rankedItems.length <= 0) {
    const html = String(document.documentElement && document.documentElement.innerHTML || '');
    const re = /smartstore\.naver\.com\/main\/products\/(\d+)/gi;
    const uniq = [];
    const seen = new Set();
    let m;
    while ((m = re.exec(html)) !== null) {
      const id = m[1];
      if (!id || seen.has(id)) continue;
      seen.add(id);
      uniq.push({ id, url: 'https://smartstore.naver.com/main/products/' + id, raw: {} });
      if (uniq.length >= Number(plan.rank_limit || 40)) break;
    }
    if (uniq.length > 0) {
      rankedItems = uniq.map((item, idx) => toRankedItem(item, idx + 1));
      source = 'html_main_products';
    }
  }

  // Tracked ranks are derived from saved main/products order (same ID).
  rankedItems.forEach((item) => {
    if (item.product_id && productIds.has(item.product_id)) {
      setRank(productIds.get(item.product_id), item.rank);
    }
  });

  return {
    ok: true,
    rows,
    rows_count: rows.length,
    ranked_items: rankedItems,
    ranked_items_count: rankedItems.length,
    keyword: String(plan.keyword || ''),
    page_url: location.href,
    title: document.title,
    visible_count: rows.filter((r) => r.rank > 0).length,
    ranked_id_count: rankedItems.length,
    ranked_url_sample: rankedItems.slice(0, 8).map((x) => x.product_url),
    match_source: source,
    api_status: apiStatus,
    api_error: apiError,
    via: 'shopping_rank_cdp_main_products_store'
  };
})()
'@
					$expression = $expression.Replace("__PLAN_JSON__", $planLiteral)
					$metrics = @(Invoke-CdpEvaluateOnPage -Page $page -expression $expression -timeoutMs 90000) | Select-Object -Last 1
					if ((Get-MetricValue $metrics "ok") -ne $true) {
						$failed += 1
						$err = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($err)) { $err = "shopping_rank_cdp_failed" }
						if ((Get-MetricValue $metrics "human_action_required") -eq $true -or $err -match "captcha|security|human_verification|보안|캡차|자동입력|로봇") {
							Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $err; attempt = $attempt; progress = $idx; total = $keywords.Count }
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "HUMAN_ACTION_REQUIRED" -Note $err -BearerToken $BearerToken | Out-Null
							if (-not (Wait-HostChromeHumanActionOrCancel -port $CdpPort -TimeoutSec 86400 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url -Reason $err)) { return }
							Hide-HostChrome -port $CdpPort | Out-Null
							$metrics = @(Invoke-CdpEvaluateOnPage -Page $page -expression $expression -timeoutMs 90000) | Select-Object -Last 1
							$err = [string](Get-MetricValue $metrics "error")
							if ([string]::IsNullOrWhiteSpace($err)) { $err = "shopping_rank_cdp_failed" }
						}
						if ((Get-MetricValue $metrics "ok") -ne $true) {
							$isFatal = (Get-MetricValue $metrics "fatal") -eq $true -or $err -match "mobile_search_restricted_or_captcha|shopping_service_restricted|shopping_access_limited|http_403|http_418|http_429|captcha|security|보안|제한|비정상"
							if ($isFatal) {
								$fatalShoppingError = $err
								Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("shopping_rank_fatal_stop {0}/{1}: {2} {3}" -f $idx, $keywords.Count, $keyword, $err) -BearerToken $BearerToken | Out-Null
								break
							}
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("shopping_rank_keyword_failed {0}/{1}: {2} {3}" -f $idx, $keywords.Count, $keyword, $err) -BearerToken $BearerToken | Out-Null
						}
					}
					$rows = @(Get-MetricValue $metrics "rows")
					foreach ($row in $rows) { $allRows.Add($row) | Out-Null }
					$rankedItems = @(Get-MetricValue $metrics "ranked_items")
					foreach ($rankedItem in $rankedItems) { $allRankedItems.Add($rankedItem) | Out-Null }
					$visibleCount = [int](Get-MetricValue $metrics "visible_count")
					$matchSource = [string](Get-MetricValue $metrics "match_source")
					$rankedIdCount = [int](Get-MetricValue $metrics "ranked_id_count")
					if ($rankedIdCount -le 0 -and $rankedItems.Count -le 0) {
						$fatalShoppingError = "shopping_rank_no_ranked_items"
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("shopping_rank_empty_serp_fatal {0}/{1}: {2} rows={3} source={4}" -f $idx, $keywords.Count, $keyword, $rows.Count, $matchSource) -BearerToken $BearerToken | Out-Null
						break
					}
					$urlSample = @((Get-MetricValue $metrics "ranked_url_sample") | Select-Object -First 2)
					$sampleNote = if ($urlSample.Count -gt 0) { (" sample={0}" -f ($urlSample -join ",")) } else { "" }
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "SCRAPING" -Note ("shopping_rank_keyword_done {0}/{1}: rows={2} visible={3} ranked_main={4} source={5}{6}" -f $idx, $keywords.Count, $rows.Count, $visibleCount, $rankedIdCount, $matchSource, $sampleNote) -BearerToken $BearerToken | Out-Null
					} catch {
						$failed += 1
						$msg = $_.Exception.Message
						if ([string]::IsNullOrWhiteSpace($msg)) { $msg = "shopping_rank_keyword_exception" }
						if ($msg -match "mobile_search_restricted_or_captcha|shopping_service_restricted|shopping_access_limited|http_403|http_418|http_429|captcha|security|보안|제한|비정상") {
							$fatalShoppingError = $msg
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("shopping_rank_fatal_exception {0}/{1}: {2} {3}" -f $idx, $keywords.Count, $keyword, $msg) -BearerToken $BearerToken | Out-Null
							break
						}
						foreach ($productUrl in $productUrls) {
							$allRows.Add(@{ product_url = [string]$productUrl; keyword = $keyword; rank = 0; status = "failed"; error = $msg }) | Out-Null
						}
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("shopping_rank_keyword_exception {0}/{1}: {2} {3}" -f $idx, $keywords.Count, $keyword, $msg) -BearerToken $BearerToken | Out-Null
					}
					if ($idx -lt $keywords.Count) {
						if ($shoppingRankBatchSize -gt 0 -and ($idx % $shoppingRankBatchSize) -eq 0) {
							$pauseSec = Get-Random -Minimum $shoppingRankBatchPauseMinSec -Maximum ($shoppingRankBatchPauseMaxSec + 1)
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("shopping_rank_batch_pause_after_{0}: {1}s" -f $idx, $pauseSec) -BearerToken $BearerToken | Out-Null
							Start-Sleep -Seconds $pauseSec
						} else {
							$delaySec = Get-Random -Minimum $shoppingRankDelayMinSec -Maximum ($shoppingRankDelayMaxSec + 1)
							try {
								Invoke-CdpEvaluateOnPage -Page $page -expression @'
(() => {
  const maxY = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
  if (maxY <= 0) return { ok: true, action: 'scroll_skip' };
  const downY = Math.min(maxY, Math.max(180, Math.round(window.innerHeight * 0.55)));
  window.scrollTo({ top: downY, behavior: 'smooth' });
  setTimeout(() => window.scrollTo({ top: 0, behavior: 'smooth' }), 550);
  return { ok: true, action: 'scroll_down_up', y: downY };
})()
'@ -timeoutMs 3000 | Out-Null
								Start-Sleep -Milliseconds 900
							} catch {}
							Start-Sleep -Seconds $delaySec
						}
					}
				}
				if (-not [string]::IsNullOrWhiteSpace($fatalShoppingError)) {
					$collectedResults.Add(@{ url = $url; ok = $false; error = $fatalShoppingError; metrics = @{ error = $fatalShoppingError; fatal = $true; rows = @($allRows.ToArray()); ranked_items = @($allRankedItems.ToArray()); target_date = [string]($Job.target_date ?? ""); via = "shopping_rank_cdp_main_products_store" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("shopping_rank_cdp_fatal_stop: {0}" -f $fatalShoppingError) -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
				$collectedResults.Add(@{ url = $url; ok = ($failed -eq 0); metrics = @{ rows = @($allRows.ToArray()); ranked_items = @($allRankedItems.ToArray()); rows_count = $allRows.Count; ranked_items_count = $allRankedItems.Count; failed_keywords = $failed; target_date = [string]($Job.target_date ?? ""); via = "shopping_rank_cdp_main_products_store" }; error = $(if ($failed -gt 0) { "failed_keywords=$failed" } else { $null }) }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("shopping_rank_cdp_collected: rows={0} ranked_main={1} failed={2}" -f $allRows.Count, $allRankedItems.Count, $failed) -BearerToken $BearerToken | Out-Null
				$done = $true
			} catch {
				$msg = $_.Exception.Message
				if ($msg -eq "user_cancelled") {
					$collectedResults.Add(@{ url = $url; ok = $false; error = "user_cancelled"; metrics = @{ error = "user_cancelled"; via = "shopping_rank_cdp_host_agent" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
				if ($msg -like "cdp_profile_in_use_by_regular_chrome*") {
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ error = $msg; fatal = $true; via = "shopping_rank_cdp_host_agent" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
				Write-BackgroundStatus @{ running = $true; state = "ERROR_SHOPPING_RANK"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt; error = $msg }
				if ($attempt -lt 3) {
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("shopping_rank_retry: {0}" -f $msg) -BearerToken $BearerToken | Out-Null
					Start-Sleep -Seconds 5
					continue
				}
				$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ error = $msg; via = "shopping_rank_cdp_host_agent" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
				$done = $true
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "ad_rank_diagnosis_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$url = [string]($urls[0] ?? "https://ads.naver.com/manage/ad-accounts/1728828/sa/tool/exposure-status")
		$plan = if ($null -ne $Job.params -and $null -ne $Job.params.plan) { $Job.params.plan } else { @{} }
		$targetDate = [string]($Job.target_date ?? "")
		$attempt = 0
		$done = $false
		while ($attempt -lt 3 -and -not $done) {
			$attempt += 1
			try {
				Write-BackgroundStatus @{ running = $true; state = "SCRAPING_AD_RANK_DIAGNOSIS"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt }
				$chromeAction = Start-HostChrome -port $CdpPort -startUrl $url -profileDir "Default"
				$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
				if (-not $ready) { throw "cdp_port_not_open" }
				if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
				Close-CdpPagesByUrlRegex -port $CdpPort -UrlRegex "ads\.naver\.com/.*/exposure-status"
				$page = New-CdpPageForUrl -port $CdpPort -url $url
				Invoke-CdpNavigateOnPage -Page $page -url $url
				Start-Sleep -Seconds 5
				$products = @($plan.products)
				$keywords = @($plan.keywords)
				$placementOrder = @{
					"mobile-search" = 0
					"pc-search" = 1
					"mobile-shopping" = 2
					"pc-shopping" = 3
				}
				$conditions = @($plan.conditions) | Sort-Object `
					@{ Expression = { [string]($_.gender ?? "") } }, `
					@{ Expression = { [string]($_.age_band ?? "") } }, `
					@{ Expression = {
						$key = [string]($_.placement ?? "")
						if ($placementOrder.ContainsKey($key)) { [int]$placementOrder[$key] } else { 999 }
					} }
				# retry_incomplete: plan.units 가 있으면 (키워드×조건×해당 상품만) 순회.
				# 없으면 기존처럼 keywords × conditions × 전체 products 카테시안.
				# 주의: units 키가 없으면 $plan.units 는 $null 이고, @($null).Count 는 1 이다.
				# 그래서 "없는 units"를 retry plan 으로 오인해 0건 종료하는 버그가 난다.
				$workUnits = New-Object 'System.Collections.Generic.List[object]'
				$planUnits = @()
				try {
					$rawUnits = $null
					if ($plan -is [System.Collections.IDictionary]) {
						if ($plan.Contains('units')) { $rawUnits = $plan['units'] }
					} else {
						$unitsProp = $plan.PSObject.Properties['units']
						if ($null -ne $unitsProp) { $rawUnits = $unitsProp.Value }
					}
					if ($null -ne $rawUnits) {
						$planUnits = @($rawUnits | Where-Object { $null -ne $_ })
					}
				} catch { $planUnits = @() }
				$leftToRightPlacements = @("mobile-search", "pc-search", "mobile-shopping", "pc-shopping")
				$rightToLeftPlacements = @("pc-shopping", "mobile-shopping", "pc-search", "mobile-search")
				$currentPlacementForSweep = "mobile-search"
				if ($planUnits.Count -gt 0) {
					$unitGroupKeys = New-Object 'System.Collections.Generic.List[string]'
					$unitsByDemographic = @{}
					foreach ($unit in $planUnits) {
						$unitKeyword = [string]($unit.keyword ?? "")
						if ([string]::IsNullOrWhiteSpace($unitKeyword)) { continue }
						$unitProducts = @($unit.products)
						if ($unitProducts.Count -le 0) { $unitProducts = @($products) }
						$unitCondition = $unit.condition
						$gender0 = [string]($unitCondition.gender ?? "")
						$ageBand0 = [string]($unitCondition.age_band ?? "")
						$placement0 = [string]($unitCondition.placement ?? "")
						if ([string]::IsNullOrWhiteSpace($gender0) -or [string]::IsNullOrWhiteSpace($ageBand0) -or [string]::IsNullOrWhiteSpace($placement0)) {
							$workUnits.Add(@{
								keyword = $unitKeyword
								condition = $unitCondition
								products = $unitProducts
							}) | Out-Null
							continue
						}
						$groupKey0 = ("{0}|{1}|{2}" -f $unitKeyword, $gender0, $ageBand0)
						if (-not $unitsByDemographic.ContainsKey($groupKey0)) {
							$unitsByDemographic[$groupKey0] = @{}
							$unitGroupKeys.Add($groupKey0) | Out-Null
						}
						if (-not $unitsByDemographic[$groupKey0].ContainsKey($placement0)) {
							$unitsByDemographic[$groupKey0][$placement0] = New-Object 'System.Collections.ArrayList'
						}
						$unitsByDemographic[$groupKey0][$placement0].Add(@{
							keyword = $unitKeyword
							condition = $unitCondition
							products = $unitProducts
						}) | Out-Null
					}
					foreach ($groupKey in $unitGroupKeys) {
						$placementSequence = if ($currentPlacementForSweep -eq "pc-shopping") { $rightToLeftPlacements } else { $leftToRightPlacements }
						$unitsForGroup = $unitsByDemographic[$groupKey]
						$lastPlacementInGroup = $currentPlacementForSweep
						$emittedInGroup = 0
						foreach ($placementKey in $placementSequence) {
							if (-not $unitsForGroup.ContainsKey($placementKey)) { continue }
							foreach ($unitRecord in @($unitsForGroup[$placementKey])) {
								$manualQueryAllowed = ($emittedInGroup -eq 0)
								$workUnits.Add(@{
									keyword = $unitRecord.keyword
									condition = $unitRecord.condition
									products = @($unitRecord.products)
									placement_sweep = $true
									placement_sweep_direction = $(if ($currentPlacementForSweep -eq "pc-shopping") { "right_to_left" } else { "left_to_right" })
									manual_query_allowed = $manualQueryAllowed
								}) | Out-Null
								$emittedInGroup += 1
							}
							$lastPlacementInGroup = $placementKey
						}
						$currentPlacementForSweep = $lastPlacementInGroup
					}
				} else {
					$demographicKeys = New-Object 'System.Collections.Generic.List[string]'
					$conditionsByDemographic = @{}
					foreach ($condition in $conditions) {
						$gender0 = [string]($condition.gender ?? "")
						$ageBand0 = [string]($condition.age_band ?? "")
						$placement0 = [string]($condition.placement ?? "")
						if ([string]::IsNullOrWhiteSpace($gender0) -or [string]::IsNullOrWhiteSpace($ageBand0) -or [string]::IsNullOrWhiteSpace($placement0)) { continue }
						$key0 = ("{0}|{1}" -f $gender0, $ageBand0)
						if (-not $conditionsByDemographic.ContainsKey($key0)) {
							$conditionsByDemographic[$key0] = @{}
							$demographicKeys.Add($key0) | Out-Null
						}
						$conditionsByDemographic[$key0][$placement0] = $condition
					}
					foreach ($keyword in $keywords) {
						$keywordText = [string]($keyword ?? "")
						if ([string]::IsNullOrWhiteSpace($keywordText)) { continue }
						foreach ($demoKey in $demographicKeys) {
							$placementSequence = if ($currentPlacementForSweep -eq "pc-shopping") { $rightToLeftPlacements } else { $leftToRightPlacements }
							$conditionsForDemo = $conditionsByDemographic[$demoKey]
							$lastPlacementInGroup = $currentPlacementForSweep
							$emittedInGroup = 0
							foreach ($placementKey in $placementSequence) {
								if (-not $conditionsForDemo.ContainsKey($placementKey)) { continue }
								$condition = $conditionsForDemo[$placementKey]
								$manualQueryAllowed = ($emittedInGroup -eq 0)
								$workUnits.Add(@{
									keyword = $keywordText
									condition = $condition
									products = @($products)
									placement_sweep = $true
									placement_sweep_direction = $(if ($currentPlacementForSweep -eq "pc-shopping") { "right_to_left" } else { "left_to_right" })
									manual_query_allowed = $manualQueryAllowed
								}) | Out-Null
								$emittedInGroup += 1
								$lastPlacementInGroup = $placementKey
							}
							$currentPlacementForSweep = $lastPlacementInGroup
						}
					}
				}
				$totalConditions = [Math]::Max(1, $workUnits.Count)
				$displayProgressOffset = 0
				$displayProgressTotal = $totalConditions
				try {
					$offsetCandidate = [int]($plan.resume_progress_offset ?? 0)
					$totalCandidate = [int]($plan.resume_progress_total ?? 0)
					if ($offsetCandidate -ge 0 -and $totalCandidate -gt 0) {
						$displayProgressOffset = $offsetCandidate
						$displayProgressTotal = [Math]::Max($totalCandidate, $totalConditions)
					}
				} catch {
					$displayProgressOffset = 0
					$displayProgressTotal = $totalConditions
				}
				$currentCondition = 0
				$allRows = New-Object 'System.Collections.Generic.List[object]'
				$lastPageUrl = $url
				$lastStageLog = @()
				$isRetryPlan = ($planUnits.Count -gt 0)
				foreach ($workUnit in $workUnits) {
						if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
						$currentCondition += 1
						$keywordText = [string]($workUnit.keyword ?? "")
						$condition = $workUnit.condition
						$unitProducts = @($workUnit.products)
						if ([string]::IsNullOrWhiteSpace($keywordText)) { continue }
						if ($null -eq $condition) { continue }
						if ($unitProducts.Count -le 0) { continue }
						$manualQueryAllowedForUnit = $true
						try {
							if ($workUnit -is [System.Collections.IDictionary] -and $workUnit.Contains('manual_query_allowed')) {
								$manualQueryAllowedForUnit = [bool]$workUnit['manual_query_allowed']
							} else {
								$manualQueryAllowedProp = $workUnit.PSObject.Properties['manual_query_allowed']
								if ($null -ne $manualQueryAllowedProp) { $manualQueryAllowedForUnit = [bool]$manualQueryAllowedProp.Value }
							}
						} catch { $manualQueryAllowedForUnit = $true }
						try {
							$condition | Add-Member -NotePropertyName "manual_query_allowed" -NotePropertyValue $manualQueryAllowedForUnit -Force
						} catch {}
						$conditionId = [string]($condition.condition_id ?? "")
						if ([string]::IsNullOrWhiteSpace($conditionId)) {
							$conditionId = ("{0}:{1}:{2}" -f ([string]($condition.gender ?? "")), ([string]($condition.age_band ?? "")), ([string]($condition.placement ?? "")))
						}
						$displayCurrentCondition = [Math]::Min($displayProgressTotal, $displayProgressOffset + $currentCondition)
						$progressNote = ("ad_rank_condition_start {0}/{1}: keyword={2}, condition={3}, products={4}{5}" -f $displayCurrentCondition, $displayProgressTotal, $keywordText, $conditionId, $unitProducts.Count, $(if ($isRetryPlan) { " (retry)" } else { "" }))
						Write-BackgroundStatus @{ running = $true; state = "SCRAPING_AD_RANK_DIAGNOSIS"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt; progress = $displayCurrentCondition; total = $displayProgressTotal; keyword = $keywordText; condition = $conditionId; retry = $isRetryPlan }
						# The partial-results endpoint records authoritative progress.
						# Avoid per-condition browser events here; NAS API/DB writes can add several seconds per condition.
						$subPlan = @{
							products = @($unitProducts)
							keywords = @($keywordText)
							conditions = @($condition)
							rank_limit = 92
							search_unit = $(if ($isRetryPlan) { "retry_incomplete_cells" } else { "keyword_once_for_all_products" })
						}
						$conditionAttempt = 0
						$conditionDone = $false
						$conditionError = ""
						$maxConditionAttempts = 1
						while ($conditionAttempt -lt $maxConditionAttempts -and -not $conditionDone) {
							$conditionAttempt += 1
							try {
								$metrics = Invoke-AdRankDiagnosisCollect -port $CdpPort -url $url -Plan $subPlan -Page $page
								if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
								$metricsStageLog = @(Get-MetricValue $metrics "stage_log")
								if ($metricsStageLog.Count -gt 0) { $lastStageLog = @($metricsStageLog) }
								$metricsPageUrl = [string](Get-MetricValue $metrics "page_url")
								if (-not [string]::IsNullOrWhiteSpace($metricsPageUrl)) { $lastPageUrl = $metricsPageUrl }
								if (Test-CollectorHumanActionRequired $metrics) {
									$reason = [string](Get-MetricValue $metrics "human_action_reason")
									if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
									Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt; progress = $currentCondition; total = $totalConditions; conditionAttempt = $conditionAttempt }
									Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "LOGIN_REQUIRED" -Note $reason -BearerToken $BearerToken | Out-Null
									if (-not (Wait-GfaInventoryLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
									Hide-HostChrome -port $CdpPort | Out-Null
									Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
									continue
								}
								if ((Get-MetricValue $metrics "ok") -ne $true) {
									$collectError = [string](Get-MetricValue $metrics "error")
									if ([string]::IsNullOrWhiteSpace($collectError)) { $collectError = "ad_rank_diagnosis_collect_failed" }
									throw $collectError
								}
								$rows = @(Get-MetricValue $metrics "rows")
								foreach ($row in $rows) { $allRows.Add($row) | Out-Null }
								$partialMetrics = @{
									rows = @($rows)
									rows_count = $rows.Count
									target_date = $targetDate
									page_url = $lastPageUrl
									stage_log = @($lastStageLog)
									via = "naver_ads_exposure_status_cdp"
									progress = $displayCurrentCondition
									total = $displayProgressTotal
									keyword = $keywordText
									condition = $conditionId
									retry = $isRetryPlan
								}
								try {
									$partial = Submit-AdRankDiagnosisPartialResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Url $url -Metrics $partialMetrics -Ok $true
								} catch {
									Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("ad_rank_partial_save_failed: {0}" -f $_.Exception.Message) -BearerToken $BearerToken | Out-Null
								}
								$conditionDone = $true
							} catch {
								$conditionError = $_.Exception.Message
								if ($conditionError -eq "user_cancelled") { throw $conditionError }
								if ($conditionAttempt -lt $maxConditionAttempts) {
									Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("ad_rank_condition_retry {0}/{1}: {2}" -f $conditionAttempt, $maxConditionAttempts, $conditionError) -BearerToken $BearerToken | Out-Null
									Start-Sleep -Seconds ([Math]::Min(90, 20 * $conditionAttempt))
									continue
								}
								$errorStageLog = @($lastStageLog)
								if ($conditionError -match "cdp_eval_timeout|cdp_eval_no_response|cdp_websocket_not_found|cdp_page_not_found") {
									$errorStageLog = @(
										@{
											stage = "cdp_external_eval_failed"
											at = (Get-Date).ToUniversalTime().ToString("o")
											error = $conditionError
											keyword = $keywordText
											condition = $conditionId
											recovery = "reset_exposure_status_page_before_next_unit"
										}
									)
								}
								$failedRows = New-Object 'System.Collections.Generic.List[object]'
								foreach ($product in $unitProducts) {
									$productUrl = [string]($product.product_url ?? "")
									if ([string]::IsNullOrWhiteSpace($productUrl)) { continue }
									$failedRow = @{
										product_url = $productUrl
										keyword = $keywordText
										gender = [string]($condition.gender ?? "")
										age_band = [string]($condition.age_band ?? "")
										placement = [string]($condition.placement ?? "")
										visible = $false
										rank = $null
										status = "failed"
										error = $conditionError
										page_url = $lastPageUrl
									}
									$failedRows.Add($failedRow) | Out-Null
									$allRows.Add($failedRow) | Out-Null
								}
								$failedMetrics = @{
									rows = @($failedRows.ToArray())
									rows_count = $failedRows.Count
									target_date = $targetDate
									error = $conditionError
									page_url = $lastPageUrl
									stage_log = @($errorStageLog)
									via = "naver_ads_exposure_status_cdp"
									progress = $displayCurrentCondition
									total = $displayProgressTotal
									keyword = $keywordText
									condition = $conditionId
									retry = $isRetryPlan
								}
								try {
									$partial = Submit-AdRankDiagnosisPartialResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Url $url -Metrics $failedMetrics -Ok $false -ErrorMessage $conditionError
									Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "PARTIAL_SAVED" -Note ("ad_rank_condition_failed_saved {0}/{1}: rows={2} saved={3} error={4}" -f $displayCurrentCondition, $displayProgressTotal, $failedRows.Count, ([string]($partial.saved ?? "")), $conditionError) -BearerToken $BearerToken | Out-Null
								} catch {
									Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("ad_rank_failed_row_save_failed: {0}; original={1}" -f $_.Exception.Message, $conditionError) -BearerToken $BearerToken | Out-Null
								}
								if ($conditionError -match "ad_rank_rate_limited") {
									Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "SCRAPING" -Note ("ad_rank_condition_rate_limited_continue_without_wait {0}/{1}: {2}" -f $displayCurrentCondition, $displayProgressTotal, $conditionError) -BearerToken $BearerToken | Out-Null
								}
								if ($conditionError -match "cdp_eval_timeout|cdp_eval_no_response|cdp_websocket_not_found|cdp_page_not_found") {
									Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("ad_rank_cdp_page_reset_after_condition_error {0}/{1}: {2}" -f $displayCurrentCondition, $displayProgressTotal, $conditionError) -BearerToken $BearerToken | Out-Null
									try {
										Close-CdpPagesByUrlRegex -port $CdpPort -UrlRegex "ads\.naver\.com/.*/exposure-status"
										$page = New-CdpPageForUrl -port $CdpPort -url $url
										Invoke-CdpNavigateOnPage -Page $page -url $url
										Start-Sleep -Seconds 5
										$lastPageUrl = $url
										$lastStageLog = @()
									} catch {
										Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("ad_rank_cdp_page_reset_failed: {0}" -f $_.Exception.Message) -BearerToken $BearerToken | Out-Null
									}
								}
								$conditionDone = $true
							}
						}
				}
				$collectedResults.Add(@{ url = $url; ok = $true; metrics = @{ rows = @($allRows.ToArray()); rows_count = $allRows.Count; target_date = $targetDate; page_url = $lastPageUrl; stage_log = @($lastStageLog); via = "naver_ads_exposure_status_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("ad_rank_diagnosis_collected: {0} rows" -f $allRows.Count) -BearerToken $BearerToken | Out-Null
				$done = $true
			} catch {
				$msg = $_.Exception.Message
				if ($msg -eq "user_cancelled") {
					$collectedResults.Add(@{ url = $url; ok = $false; error = "user_cancelled"; metrics = @{ error = "user_cancelled"; via = "naver_ads_exposure_status_cdp" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
				if ($msg -match "ad_rank_rate_limited") {
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ error = $msg; via = "naver_ads_exposure_status_cdp" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("ad_rank_rate_limited_stop: {0}" -f $msg) -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
				Write-BackgroundStatus @{ running = $true; state = "ERROR_AD_RANK_DIAGNOSIS"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt; error = $msg }
				if ($attempt -lt 3) {
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("ad_rank_diagnosis_retry: {0}" -f $msg) -BearerToken $BearerToken | Out-Null
					Start-Sleep -Seconds 3
					continue
				}
				$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ error = $msg; via = "naver_ads_exposure_status_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
				$done = $true
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "reviews_excel_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		foreach ($rawUrl in $urls) {
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$range = Get-ReviewExcelRangeFromUrl -url $url
			$dateFrom = [string]($range.dateFrom ?? "")
			$dateTo = [string]($range.dateTo ?? "")
			$attempt = 0
			$done = $false
			while ($attempt -lt 20 -and -not $done) {
				$attempt += 1
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_REVIEW_EXCEL"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $url -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					$page = New-CdpPageForUrl -port $CdpPort -url $url
					Invoke-CdpNavigateOnPage -Page $page -url $url
					Start-Sleep -Seconds 7
					Invoke-CdpSetDownloadBehavior -port $CdpPort -downloadPath (Get-DownloadsDirectory)
					$downloadStartedAt = Get-Date
					$metricsItems = @(Invoke-ReviewExcelDownload -port $CdpPort -url $url -dateFrom $dateFrom -dateTo $dateTo)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if ($null -eq $metrics) { throw "review_excel_cdp_empty_result" }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $reason; via = "smartstore_review_excel_cdp" } }) | Out-Null
							$done = $true
							break
						}
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						continue
					}
					if ((Get-MetricValue $metrics "clicked") -ne $true) {
						$downloadError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($downloadError)) { $downloadError = "review_excel_download_not_started" }
						throw $downloadError
					}
					if ((Get-MetricValue $metrics "no_reviews") -eq $true) {
						$metricsOut = @{
							date_from = $dateFrom
							date_to = $dateTo
							no_reviews = $true
							via = "smartstore_review_excel_cdp"
						}
						$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("reviews_excel_cdp_no_reviews: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
						$done = $true
						break
					}
					$filePath = Wait-ReviewExcelDownload -After $downloadStartedAt -TimeoutSec 30
					$uploadResponse = Submit-ReviewExcelUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath
					$metricsOut = @{
						date_from = $dateFrom
						date_to = $dateTo
						download_file = (Split-Path -Leaf $filePath)
						upload_response = $uploadResponse
						via = "smartstore_review_excel_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("reviews_excel_cdp_uploaded: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					Write-BackgroundStatus @{ running = $true; state = "ERROR_REVIEW_EXCEL"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt; error = $msg }
					if ($msg -eq "cdp_eval_timeout" -and $attempt -lt 3) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("reviews_excel_cdp_timeout_retry: attempt={0}" -f $attempt) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Seconds (5 * $attempt)
						continue
					}
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $msg; via = "smartstore_review_excel_cdp" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "login_wait_timeout"; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = "login_wait_timeout" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "login_wait_timeout" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "gfa_campaign_inventory_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		foreach ($rawUrl in $urls) {
			if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) {
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url "" -Status "CANCELLED" -Note "user_cancelled_before_gfa_campaign_inventory" -BearerToken $BearerToken | Out-Null
				break
			}
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$meta = Get-GfaCampaignInventoryUrlMeta $url
			$attempt = 0
			$done = $false
			while ($attempt -lt 10 -and -not $done) {
				$attempt += 1
				$metrics = $null
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_GFA_CAMPAIGN_INVENTORY"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; campaignType = $meta.campaignType; attempt = $attempt }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $url -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					$page = New-CdpPageForUrl -port $CdpPort -url $url
					Invoke-CdpNavigateOnPage -Page $page -url $url
					Start-Sleep -Seconds 7
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					$metrics = Invoke-GfaCampaignInventoryCollect -port $CdpPort -url $url -CampaignType $meta.campaignType -MenuLabel $meta.menuLabel
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ error = $reason; stage_log = (Get-MetricValue $metrics "stage_log"); via = "naver_gfa_campaign_inventory_cdp" } }) | Out-Null
							$done = $true
							break
						}
						if (-not (Wait-GfaInventoryLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						continue
					}
					if ((Get-MetricValue $metrics "ok") -ne $true) {
						$collectError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($collectError)) { $collectError = "gfa_campaign_inventory_collect_failed" }
						throw $collectError
					}
					$items = @(Get-MetricValue $metrics "items")
					$uploadResponse = Submit-GfaCampaignInventorySnapshot -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -AdAccountNo $meta.adAccountNo -CampaignType $meta.campaignType -MenuLabel $meta.menuLabel -Items $items
					$metricsOut = @{
						campaign_type = $meta.campaignType
						menu_label = $meta.menuLabel
						items_count = $items.Count
						upload_response = $uploadResponse
						stage_log = (Get-MetricValue $metrics "stage_log")
						page_url = (Get-MetricValue $metrics "page_url")
						via = "naver_gfa_campaign_inventory_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("gfa_campaign_inventory_uploaded: {0} rows" -f $items.Count) -BearerToken $BearerToken | Out-Null
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					try {
						$lineNo = [string]($_.InvocationInfo.ScriptLineNumber)
						$offsetNo = [string]($_.InvocationInfo.OffsetInLine)
						if (-not [string]::IsNullOrWhiteSpace($lineNo)) { $msg = ("{0} @line {1}:{2}" -f $msg, $lineNo, $offsetNo) }
					} catch {}
					if ($msg -eq "user_cancelled") {
						$collectedResults.Add(@{ url = $url; ok = $false; error = "user_cancelled"; metrics = @{ error = "user_cancelled"; via = "naver_gfa_campaign_inventory_cdp" } }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
						$done = $true
						break
					}
					Write-BackgroundStatus @{ running = $true; state = "ERROR_GFA_CAMPAIGN_INVENTORY"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt; error = $msg }
					$failedMetrics = @{ error = $msg; via = "naver_gfa_campaign_inventory_cdp" }
					try {
						if ($null -ne $metrics) {
							$failedMetrics["stage_log"] = Get-MetricValue $metrics "stage_log"
							$failedMetrics["page_url"] = Get-MetricValue $metrics "page_url"
							$failedMetrics["title"] = Get-MetricValue $metrics "title"
							$failedMetrics["body_sample"] = Get-MetricValue $metrics "body_sample"
						}
					} catch {}
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = $failedMetrics }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "login_wait_timeout"; metrics = @{ error = "login_wait_timeout"; via = "naver_gfa_campaign_inventory_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "login_wait_timeout" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "gfa_creative_detail_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		foreach ($rawUrl in $urls) {
			if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) {
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url "" -Status "CANCELLED" -Note "user_cancelled_before_gfa_creative_detail" -BearerToken $BearerToken | Out-Null
				break
			}
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$attempt = 0
			$done = $false
			while ($attempt -lt 4 -and -not $done) {
				$attempt += 1
				$metrics = $null
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_GFA_CREATIVE_DETAIL"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $url -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					Invoke-CdpNavigate -port $CdpPort -url $url
					Start-Sleep -Seconds 6
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					$metrics = Resolve-GfaCreativeDetailMetrics -port $CdpPort -url $url -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ error = $reason; stage_log = (Get-MetricValue $metrics "stage_log"); via = "naver_gfa_creative_detail_cdp" } }) | Out-Null
							$done = $true
							break
						}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						continue
					}
					$ok = (Get-MetricValue $metrics "ok") -eq $true
					$err = [string](Get-MetricValue $metrics "error")
					if (-not $ok -and [string]::IsNullOrWhiteSpace($err)) { $err = "gfa_creative_detail_collect_failed" }
					$metricsOut = @{
						detail_url = (Get-MetricValue $metrics "detail_url")
						page_url = (Get-MetricValue $metrics "page_url")
						ad_account_no = (Get-MetricValue $metrics "ad_account_no")
						campaign_id = (Get-MetricValue $metrics "campaign_id")
						adgroup_id = (Get-MetricValue $metrics "adgroup_id")
						creative_id = (Get-MetricValue $metrics "creative_id")
						creative_name = (Get-MetricValue $metrics "creative_name")
						creative_type = (Get-MetricValue $metrics "creative_type")
						profile_name = (Get-MetricValue $metrics "profile_name")
						profile_image_url = (Get-MetricValue $metrics "profile_image_url")
						image_url = (Get-MetricValue $metrics "image_url")
						primary_text = (Get-MetricValue $metrics "primary_text")
						headline = (Get-MetricValue $metrics "headline")
						description = (Get-MetricValue $metrics "description")
						cta = (Get-MetricValue $metrics "cta")
						landing_url = (Get-MetricValue $metrics "landing_url")
						image_candidates = (Get-MetricValue $metrics "image_candidates")
						text_candidates = (Get-MetricValue $metrics "text_candidates")
						stage_log = (Get-MetricValue $metrics "stage_log")
						body_sample = (Get-MetricValue $metrics "body_sample")
						requested_detail_url = (Get-MetricValue $metrics "requested_detail_url")
						resolved_detail_url = (Get-MetricValue $metrics "resolved_detail_url")
						creative_no_resolved_by = (Get-MetricValue $metrics "creative_no_resolved_by")
						via = "naver_gfa_creative_detail_cdp"
					}
					if (-not [string]::IsNullOrWhiteSpace($err)) { $metricsOut["error"] = $err }
					$collectedResults.Add(@{ url = $url; ok = $ok; error = $(if ($ok) { $null } else { $err }); metrics = $metricsOut }) | Out-Null
					$statusText = if ($ok) { "DONE" } else { "FAILED" }
					$noteText = if ($ok) { "gfa_creative_detail_collected" } else { $err }
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusText -Note $noteText -BearerToken $BearerToken | Out-Null
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					if ($msg -eq "user_cancelled") {
						$collectedResults.Add(@{ url = $url; ok = $false; error = "user_cancelled"; metrics = @{ error = "user_cancelled"; via = "naver_gfa_creative_detail_cdp" } }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
						$done = $true
						break
					}
					Write-BackgroundStatus @{ running = $true; state = "ERROR_GFA_CREATIVE_DETAIL"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt; error = $msg }
					$failedMetrics = @{ error = $msg; via = "naver_gfa_creative_detail_cdp" }
					try {
						if ($null -ne $metrics) {
							$failedMetrics["stage_log"] = Get-MetricValue $metrics "stage_log"
							$failedMetrics["page_url"] = Get-MetricValue $metrics "page_url"
							$failedMetrics["title"] = Get-MetricValue $metrics "title"
							$failedMetrics["body_sample"] = Get-MetricValue $metrics "body_sample"
						}
					} catch {}
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = $failedMetrics }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "gfa_creative_detail_retry_exhausted"; metrics = @{ error = "gfa_creative_detail_retry_exhausted"; via = "naver_gfa_creative_detail_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "gfa_creative_detail_retry_exhausted" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "gfa_adgroup_inventory_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		foreach ($rawUrl in $urls) {
			if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) {
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url "" -Status "CANCELLED" -Note "user_cancelled_before_gfa_adgroup_inventory" -BearerToken $BearerToken | Out-Null
				break
			}
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$meta = Get-GfaAdgroupInventoryUrlMeta $url
			$attempt = 0
			$done = $false
			while ($attempt -lt 10 -and -not $done) {
				$attempt += 1
				$metrics = $null
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_GFA_ADGROUP_INVENTORY"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; campaignType = $meta.campaignType; attempt = $attempt }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $url -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					$page = New-CdpPageForUrl -port $CdpPort -url $url
					Invoke-CdpNavigateOnPage -Page $page -url $url
					Start-Sleep -Seconds 7
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					$metrics = Invoke-GfaAdgroupInventoryCollect -port $CdpPort -url $url -CampaignType $meta.campaignType -MenuLabel $meta.menuLabel
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ error = $reason; stage_log = (Get-MetricValue $metrics "stage_log"); via = "naver_gfa_adgroup_inventory_cdp" } }) | Out-Null
							$done = $true
							break
						}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						continue
					}
					if ((Get-MetricValue $metrics "ok") -ne $true) {
						$collectError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($collectError)) { $collectError = "gfa_adgroup_inventory_collect_failed" }
						throw $collectError
					}
					$items = @(Get-MetricValue $metrics "items")
					$uploadResponse = Submit-GfaAdgroupInventorySnapshot -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -AdAccountNo $meta.adAccountNo -CampaignType $meta.campaignType -MenuLabel $meta.menuLabel -Items $items
					$metricsOut = @{
						campaign_type = $meta.campaignType
						menu_label = $meta.menuLabel
						items_count = $items.Count
						upload_response = $uploadResponse
						stage_log = (Get-MetricValue $metrics "stage_log")
						page_url = (Get-MetricValue $metrics "page_url")
						via = "naver_gfa_adgroup_inventory_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("gfa_adgroup_inventory_uploaded: {0} rows" -f $items.Count) -BearerToken $BearerToken | Out-Null
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					if ($msg -eq "user_cancelled") {
						$collectedResults.Add(@{ url = $url; ok = $false; error = "user_cancelled"; metrics = @{ error = "user_cancelled"; via = "naver_gfa_adgroup_inventory_cdp" } }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
						$done = $true
						break
					}
					Write-BackgroundStatus @{ running = $true; state = "ERROR_GFA_ADGROUP_INVENTORY"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt; error = $msg }
					$failedMetrics = @{ error = $msg; via = "naver_gfa_adgroup_inventory_cdp" }
					try {
						if ($null -ne $metrics) {
							$failedMetrics["stage_log"] = Get-MetricValue $metrics "stage_log"
							$failedMetrics["page_url"] = Get-MetricValue $metrics "page_url"
							$failedMetrics["title"] = Get-MetricValue $metrics "title"
							$failedMetrics["body_sample"] = Get-MetricValue $metrics "body_sample"
						}
					} catch {}
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = $failedMetrics }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "login_wait_timeout"; metrics = @{ error = "login_wait_timeout"; via = "naver_gfa_adgroup_inventory_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "login_wait_timeout" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "gfa_performance_report_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$jobDateFrom = [string]($Job.date_from ?? "")
		$jobDateTo = [string]($Job.date_to ?? "")
		$cancelled = $false
		$gfaRequestListInitialized = $false
		foreach ($rawUrl in $urls) {
			if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) {
				$cancelled = $true
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url "" -Status "CANCELLED" -Note "user_cancelled_before_gfa_url" -BearerToken $BearerToken | Out-Null
				break
			}
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$dateFrom = $jobDateFrom
			$dateTo = $jobDateTo
			try { if ($url -match "analyticsGfaDateFrom=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $dateFrom = $Matches[1] } } catch {}
			try { if ($url -match "analyticsGfaDateTo=([0-9]{4}-[0-9]{2}-[0-9]{2})") { $dateTo = $Matches[1] } } catch {}
			try {
				if (($url -match "dateRange=([0-9]{4}-[0-9]{2}-[0-9]{2})(?:%2C|,)([0-9]{4}-[0-9]{2}-[0-9]{2})")) {
					$dateFrom = $Matches[1]
					$dateTo = $Matches[2]
				}
			} catch {}
			$adUnit = "CREATIVE"
			try {
				if ($url -match "(?:[?&])adUnit=([^&]+)") {
					$adUnit = [System.Uri]::UnescapeDataString($Matches[1]).ToUpperInvariant()
				}
			} catch {}
			$attempt = 0
			$maxGfaAttempts = 5
			$gfaUnitMismatchCount = 0
			$done = $false
			while ($attempt -lt $maxGfaAttempts -and -not $done) {
				if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) {
					$cancelled = $true
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "CANCELLED" -Note "user_cancelled_before_gfa_attempt" -BearerToken $BearerToken | Out-Null
					break
				}
				$attempt += 1
				$metrics = $null
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_GFA_PERFORMANCE_REPORT"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $url -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					$page = New-CdpPageForUrl -port $CdpPort -url $url
					Invoke-CdpNavigateOnPage -Page $page -url $url
					Start-Sleep -Seconds 7
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					Invoke-CdpSetDownloadBehavior -port $CdpPort -downloadPath (Get-DownloadsDirectory)
					$downloadStartedAt = Get-Date
					$clearRequestListForThisUrl = (-not $gfaRequestListInitialized)
					$skipInitialRequestListCheckForThisUrl = $gfaRequestListInitialized
					$metrics = Invoke-GfaPerformanceReportDownload -port $CdpPort -url $url -dateFrom $dateFrom -dateTo $dateTo -ClearRequestListAtStart:$clearRequestListForThisUrl -SkipInitialRequestListCheck:$skipInitialRequestListCheckForThisUrl -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Page $page
					$metrics = @($metrics) | Select-Object -Last 1
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $reason; stage_log = (Get-MetricValue $metrics "stage_log"); via = "naver_gfa_performance_report_cdp" } }) | Out-Null
							$done = $true
							break
						}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						continue
					}
					if ((Get-MetricValue $metrics "gfa_no_data") -eq $true) {
						$metricsOut = @{
							date_from = $dateFrom
							date_to = $dateTo
							ad_unit = $adUnit
							gfa_no_data = $true
							stage_log = (Get-MetricValue $metrics "stage_log")
							via = "naver_gfa_performance_report_cdp"
						}
						$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("gfa_performance_report_no_data: {0}~{1} {2}" -f $dateFrom, $dateTo, $adUnit) -BearerToken $BearerToken | Out-Null
						$done = $true
						continue
					}
					$gfaRequestListInitialized = $true
					if ((Get-MetricValue $metrics "clicked") -ne $true) {
						$downloadError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($downloadError)) { $downloadError = "gfa_performance_report_download_not_started" }
						if ($downloadError -match "gfa_request_list_modal_not_closed|gfa_auto_request_list_not_closed" -and $attempt -lt $maxGfaAttempts) {
							if (Invoke-GfaRequestListTrustedCloseFallback -port $CdpPort) {
								Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "gfa_request_list_trusted_close_retry" -BearerToken $BearerToken | Out-Null
								continue
							}
						}
						throw $downloadError
					}
					$filePath = Wait-GfaPerformanceReportDownload -After $downloadStartedAt -TimeoutSec 120 -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken
					if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) { throw "user_cancelled" }
					$fileAdUnit = Get-GfaReportFileAdUnit -FilePath $filePath
					if (-not $fileAdUnit -or $fileAdUnit -ne $adUnit) {
						$gfaUnitMismatchCount += 1
						if ($fileAdUnit) {
							$unitMismatch = "gfa_report_unit_mismatch: expected={0} detected={1} file={2}" -f $adUnit, $fileAdUnit, (Split-Path -Leaf $filePath)
						} else {
							$unitMismatch = "gfa_report_unit_undetermined: expected={0} file={1}" -f $adUnit, (Split-Path -Leaf $filePath)
						}
						if ($gfaUnitMismatchCount -lt 2 -and $attempt -lt $maxGfaAttempts) {
							$gfaRequestListInitialized = $false
							try { Invoke-CdpNavigateOnPage -Page $page -url "about:blank" } catch {}
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ($unitMismatch + " (reload_retry)") -BearerToken $BearerToken | Out-Null
							Start-Sleep -Seconds 3
							continue
						}
						throw $unitMismatch
					}
					$uploadResponse = Submit-GfaPerformanceReportUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath -AdUnit $adUnit
					$metricsOut = @{
						date_from = $dateFrom
						date_to = $dateTo
						ad_unit = $adUnit
						download_file = (Split-Path -Leaf $filePath)
						upload_response = $uploadResponse
						stage_log = (Get-MetricValue $metrics "stage_log")
						via = "naver_gfa_performance_report_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("gfa_performance_report_cdp_uploaded: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					if ($msg -eq "user_cancelled") {
						$cancelled = $true
						$collectedResults.Add(@{ url = $url; ok = $false; error = "user_cancelled"; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = "user_cancelled"; via = "naver_gfa_performance_report_cdp" } }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
						$done = $true
						break
					}
					$isGfaTransientError = ($msg -match "cdp_eval_timeout|Inspected target navigated or closed|gfa_performance_report_download_timeout|gfa_download_file_button_not_found|gfa_performance_report_download_not_started|gfa_request_list_modal_not_closed|gfa_auto_request_list_not_closed|gfa_download_request_confirm_not_found")
					if ($msg -match "gfa_request_list_modal_not_closed|gfa_auto_request_list_not_closed" -and $attempt -lt $maxGfaAttempts) {
						if (Invoke-GfaRequestListTrustedCloseFallback -port $CdpPort) {
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "gfa_request_list_trusted_close_retry_after_error" -BearerToken $BearerToken | Out-Null
							continue
						}
					}
					if ($isGfaTransientError -and $attempt -lt $maxGfaAttempts) {
						$gfaRequestListInitialized = $false
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("gfa_performance_transient_retry: {0} ({1}/{2})" -f $msg, $attempt, $maxGfaAttempts) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Seconds 3
						continue
					}
					Write-BackgroundStatus @{ running = $true; state = "ERROR_GFA_PERFORMANCE_REPORT"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt; error = $msg }
					$failedMetrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $msg; via = "naver_gfa_performance_report_cdp" }
					try {
						if ($null -ne $metrics) {
							$failedMetrics["stage_log"] = Get-MetricValue $metrics "stage_log"
							$failedMetrics["page_url"] = Get-MetricValue $metrics "page_url"
							$failedMetrics["title"] = Get-MetricValue $metrics "title"
							$failedMetrics["body_sample"] = Get-MetricValue $metrics "body_sample"
						}
					} catch {}
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = $failedMetrics }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
			}
			if ($cancelled) { break }
			if (-not $done) {
				$retryError = "gfa_performance_retry_exhausted"
				$collectedResults.Add(@{ url = $url; ok = $false; error = $retryError; metrics = @{ date_from = $dateFrom; date_to = $dateTo; ad_unit = $adUnit; error = $retryError; via = "naver_gfa_performance_report_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $retryError -BearerToken $BearerToken | Out-Null
			}
		}
		if ($cancelled) {
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url "" -Status "CANCELLED" -Note "user_cancelled_gfa_loop_stopped" -BearerToken $BearerToken | Out-Null
			try { Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null } catch {}
		} else {
			Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		}
		return
	}
	if ($mode -eq "ads_creative_report_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$jobDateFrom = [string]($Job.date_from ?? "")
		$jobDateTo = [string]($Job.date_to ?? "")
		$adsCreativePageReady = $false
		$adsCreativeUiCompletedCount = 0
		foreach ($rawUrl in $urls) {
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$range = Get-AdsCreativeReportRange $url
			$dateFrom = [string]($range.dateFrom ?? "")
			$dateTo = [string]($range.dateTo ?? "")
			$expectedDateFrom = if (-not [string]::IsNullOrWhiteSpace($jobDateFrom)) { $jobDateFrom } else { $dateFrom }
			$expectedDateTo = if (-not [string]::IsNullOrWhiteSpace($jobDateTo)) { $jobDateTo } else { $dateTo }
			$chunkDays = 0
			try {
				$chunkDays = ([datetime]::Parse($dateTo) - [datetime]::Parse($dateFrom)).Days + 1
			} catch {
				throw ("ads_creative_invalid_chunk_range: {0}~{1}" -f $dateFrom, $dateTo)
			}
			if ($chunkDays -lt 1 -or $chunkDays -gt 7) {
				throw ("ads_creative_chunk_exceeds_7_days: {0}~{1} ({2} days)" -f $dateFrom, $dateTo, $chunkDays)
			}
			$navUrl = Remove-AdsCreativeReportRangeParams $url
			$attempt = 0
			$done = $false
			while ($attempt -lt 20 -and -not $done) {
				$attempt += 1
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_ADS_CREATIVE_REPORT"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $navUrl; dateFrom = $dateFrom; dateTo = $dateTo; chunkDays = $chunkDays; requestedDateFrom = $expectedDateFrom; requestedDateTo = $expectedDateTo; attempt = $attempt }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $navUrl -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					$shouldStepPrev = ($adsCreativeUiCompletedCount -gt 0)
					if (-not $adsCreativePageReady) {
						Invoke-CdpNavigate -port $CdpPort -url $navUrl
						Start-Sleep -Seconds 7
						$adsCreativePageReady = $true
					} elseif ($shouldStepPrev) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("ads_creative_keep_page_for_next_7day: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Milliseconds 800
					} else {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("ads_creative_keep_page_for_initial_7day: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Milliseconds 800
					}
					Invoke-CdpSetDownloadBehavior -port $CdpPort -downloadPath (Get-DownloadsDirectory)
					$downloadStartedAt = Get-Date
					$metricsItems = @(Invoke-AdsSearchwordReportDownload7DayStep -port $CdpPort -url $url -dateFrom $dateFrom -dateTo $dateTo -StepPrevOnly $shouldStepPrev)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if ($null -eq $metrics) { throw "ads_creative_report_cdp_empty_result" }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						$stageLog = Get-MetricValue $metrics "stage_log"
						$currentRange = [string](Get-MetricValue $metrics "current_range")
						$expectedRange = [string](Get-MetricValue $metrics "expected_range")
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $reason; current_range = $currentRange; expected_range = $expectedRange; date_applied = (Get-MetricValue $metrics "date_applied"); stage_log = $stageLog; page_url = (Get-MetricValue $metrics "page_url"); title = (Get-MetricValue $metrics "title"); via = "naver_ads_creative_report_cdp" } }) | Out-Null
							$done = $true
							break
						}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						continue
					}
					if ((Get-MetricValue $metrics "clicked") -ne $true) {
						$downloadError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($downloadError)) { $downloadError = "ads_creative_report_download_not_started" }
						throw $downloadError
					}
					$filePath = Wait-AdsCreativeReportDownload -After $downloadStartedAt -TimeoutSec 90
					$uploadResponse = Submit-AdsCreativeReportUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath
					$metricsOut = @{
						date_from = $dateFrom
						date_to = $dateTo
						chunk_days = $chunkDays
						requested_date_from = $expectedDateFrom
						requested_date_to = $expectedDateTo
						download_file = (Split-Path -Leaf $filePath)
						upload_response = $uploadResponse
						via = "naver_ads_creative_report_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("ads_creative_report_cdp_uploaded: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
					$adsCreativeUiCompletedCount += 1
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					$stageLog = $null
					$currentRange = ""
					$expectedRange = ""
					try {
						if ($null -ne $metrics) {
							$stageLog = Get-MetricValue $metrics "stage_log"
							$currentRange = [string](Get-MetricValue $metrics "current_range")
							$expectedRange = [string](Get-MetricValue $metrics "expected_range")
						}
					} catch {}
					Write-BackgroundStatus @{ running = $true; state = "ERROR_ADS_CREATIVE_REPORT"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt; error = $msg }
					$failedMetrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $msg; via = "naver_ads_creative_report_cdp" }
					if ($null -ne $stageLog -and @($stageLog).Count -gt 0) {
						$failedMetrics["stage_log"] = $stageLog
						$failedMetrics["current_range"] = $currentRange
						$failedMetrics["expected_range"] = $expectedRange
					}
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = $failedMetrics }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "login_wait_timeout"; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = "login_wait_timeout"; via = "naver_ads_creative_report_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "login_wait_timeout" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "ads_searchword_report_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$jobDateFrom = [string]($Job.date_from ?? "")
		$jobDateTo = [string]($Job.date_to ?? "")
		$adsSearchwordPageReady = $false
		$adsSearchwordUiCompletedCount = 0
		foreach ($rawUrl in $urls) {
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$range = Get-AdsSearchwordReportRange $url
			$dateFrom = [string]($range.dateFrom ?? "")
			$dateTo = [string]($range.dateTo ?? "")
			$expectedDateFrom = if (-not [string]::IsNullOrWhiteSpace($jobDateFrom)) { $jobDateFrom } else { $dateFrom }
			$expectedDateTo = if (-not [string]::IsNullOrWhiteSpace($jobDateTo)) { $jobDateTo } else { $dateTo }
			$chunkDays = 0
			try {
				$chunkDays = ([datetime]::Parse($dateTo) - [datetime]::Parse($dateFrom)).Days + 1
			} catch {
				throw ("ads_searchword_invalid_chunk_range: {0}~{1}" -f $dateFrom, $dateTo)
			}
			if ($chunkDays -lt 1 -or $chunkDays -gt 7) {
				throw ("ads_searchword_chunk_exceeds_7_days: {0}~{1} ({2} days)" -f $dateFrom, $dateTo, $chunkDays)
			}
			$navUrl = Remove-AdsSearchwordReportRangeParams $url
			$attempt = 0
			$done = $false
			while ($attempt -lt 20 -and -not $done) {
				$attempt += 1
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_ADS_SEARCHWORD_REPORT"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $navUrl; dateFrom = $dateFrom; dateTo = $dateTo; chunkDays = $chunkDays; requestedDateFrom = $expectedDateFrom; requestedDateTo = $expectedDateTo; attempt = $attempt }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $navUrl -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					$shouldStepPrev = ($adsSearchwordUiCompletedCount -gt 0)
					if (-not $adsSearchwordPageReady) {
						Invoke-CdpNavigate -port $CdpPort -url $navUrl
						Start-Sleep -Seconds 7
						$adsSearchwordPageReady = $true
					} elseif ($shouldStepPrev) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("ads_searchword_keep_page_for_next_7day: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Milliseconds 800
					} else {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("ads_searchword_keep_page_for_initial_7day: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Milliseconds 800
					}
					Invoke-CdpSetDownloadBehavior -port $CdpPort -downloadPath (Get-DownloadsDirectory)
					$downloadStartedAt = Get-Date
					$metricsItems = @(Invoke-AdsSearchwordReportDownload7DayStep -port $CdpPort -url $url -dateFrom $dateFrom -dateTo $dateTo -StepPrevOnly $shouldStepPrev)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if ($null -eq $metrics) { throw "ads_searchword_report_cdp_empty_result" }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						$stageLog = Get-MetricValue $metrics "stage_log"
						$currentRange = [string](Get-MetricValue $metrics "current_range")
						$expectedRange = [string](Get-MetricValue $metrics "expected_range")
						$lastStage = ""
						try {
							$stageItems = @($stageLog)
							if ($stageItems.Count -gt 0) { $lastStage = [string](Get-MetricValue $stageItems[$stageItems.Count - 1] "stage") }
						} catch {}
						$eventNote = $reason
						if (-not [string]::IsNullOrWhiteSpace($lastStage)) { $eventNote = "$eventNote stage=$lastStage" }
						if (-not [string]::IsNullOrWhiteSpace($expectedRange)) { $eventNote = "$eventNote expected_range_set" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $eventNote -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $reason; current_range = $currentRange; expected_range = $expectedRange; date_applied = (Get-MetricValue $metrics "date_applied"); stage_log = $stageLog; page_url = (Get-MetricValue $metrics "page_url"); title = (Get-MetricValue $metrics "title"); via = "naver_ads_searchword_report_cdp" } }) | Out-Null
							$done = $true
							break
						}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						continue
					}
					if ((Get-MetricValue $metrics "clicked") -ne $true) {
						$downloadError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($downloadError)) { $downloadError = "ads_searchword_report_download_not_started" }
						throw $downloadError
					}
					$filePath = Wait-AdsSearchwordReportDownload -After $downloadStartedAt -TimeoutSec 90
					$uploadResponse = Submit-AdsSearchwordReportUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath -DateFrom $dateFrom -DateTo $dateTo
					$metricsOut = @{
						date_from = $dateFrom
						date_to = $dateTo
						chunk_days = $chunkDays
						requested_date_from = $expectedDateFrom
						requested_date_to = $expectedDateTo
						download_file = (Split-Path -Leaf $filePath)
						upload_response = $uploadResponse
						via = "naver_ads_searchword_report_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("ads_searchword_report_cdp_uploaded: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
					$adsSearchwordUiCompletedCount += 1
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					$debugSnapshot = $null
					$stageLog = $null
					$currentRange = ""
					$expectedRange = ""
					$lastStage = ""
					try {
						if ($null -ne $metrics) {
							$stageLog = Get-MetricValue $metrics "stage_log"
							$currentRange = [string](Get-MetricValue $metrics "current_range")
							$expectedRange = [string](Get-MetricValue $metrics "expected_range")
							$stageItems = @($stageLog)
							if ($stageItems.Count -gt 0) { $lastStage = [string](Get-MetricValue $stageItems[$stageItems.Count - 1] "stage") }
						}
					} catch {}
					if ($msg -eq "cdp_eval_timeout") {
						try {
							$debugItems = @(Invoke-AdsSearchwordDebugSnapshot -port $CdpPort)
							if ($debugItems.Count -gt 0) { $debugSnapshot = $debugItems[$debugItems.Count - 1] }
							if ($null -eq $stageLog -or @($stageLog).Count -eq 0) {
								$stageLog = Get-MetricValue $debugSnapshot "stage_log"
								$currentRange = [string](Get-MetricValue $debugSnapshot "current_range")
								$expectedRange = [string](Get-MetricValue $debugSnapshot "expected_range")
								$stageItems = @($stageLog)
								if ($stageItems.Count -gt 0) { $lastStage = [string](Get-MetricValue $stageItems[$stageItems.Count - 1] "stage") }
							}
						} catch {}
					}
					$statusPayload = @{ running = $true; state = "ERROR_ADS_SEARCHWORD_REPORT"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt; error = $msg }
					if (-not [string]::IsNullOrWhiteSpace($lastStage)) { $statusPayload["lastStage"] = $lastStage }
					Write-BackgroundStatus $statusPayload
					$failedMetrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $msg; via = "naver_ads_searchword_report_cdp" }
					if ($null -ne $stageLog -and @($stageLog).Count -gt 0) {
						$failedMetrics["stage_log"] = $stageLog
						$failedMetrics["current_range"] = $currentRange
						$failedMetrics["expected_range"] = $expectedRange
					}
					if ($null -ne $debugSnapshot) {
						$failedMetrics["debug_snapshot"] = $debugSnapshot
					}
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = $failedMetrics }) | Out-Null
					$eventNote = $msg
					if (-not [string]::IsNullOrWhiteSpace($lastStage)) { $eventNote = "$eventNote stage=$lastStage" }
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $eventNote -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "login_wait_timeout"; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = "login_wait_timeout"; via = "naver_ads_searchword_report_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "login_wait_timeout" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "review_reply_backfill_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$totalTargets = 0
		try { $totalTargets = [int]($Job.params.total_targets ?? 0) } catch { $totalTargets = 0 }
		$batchSize = 15
		try { $batchSize = [int]($Job.params.batch_size ?? 15) } catch { $batchSize = 15 }
		if ($batchSize -le 0) { $batchSize = 15 }
		if ($totalTargets -le 0) { $totalTargets = $urls.Count * $batchSize }
		$processedTargets = 0
		$savedTargets = 0
		try { $savedTargets = [int]($Job.params.completed_offset ?? 0) } catch { $savedTargets = 0 }
		if ($savedTargets -lt 0) { $savedTargets = 0 }
		if ($savedTargets -gt $totalTargets) { $savedTargets = $totalTargets }
		$completedOffset = $savedTargets
		foreach ($rawUrl in $urls) {
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$targetIds = @(Get-ReviewReplyBackfillIdsFromUrl -url $url)
			$progressTargets = [Math]::Max(1, $targetIds.Count)
			$urlAttempt = 0
			$urlDone = $false
			while ($urlAttempt -lt 2 -and -not $urlDone) {
				$urlAttempt += 1
			try {
				Write-BackgroundStatus @{ running = $true; state = "SCRAPING_REVIEW_REPLY_BACKFILL"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; progress = $savedTargets; total = $totalTargets; processed = $processedTargets; targetCount = $targetIds.Count; attempt = $urlAttempt }
				$chromeAction = Start-HostChrome -port $CdpPort -startUrl $url -profileDir "Default"
				$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
				if (-not $ready) { throw "cdp_port_not_open" }
				Invoke-CdpNavigate -port $CdpPort -url $url
				Start-Sleep -Seconds 5
				$metricsItems = @(Invoke-ReviewReplyBackfillCdp -port $CdpPort -url $url -targetIds $targetIds)
				$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
				if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
				if ($null -eq $metrics) { throw "review_reply_backfill_cdp_empty_result" }
				if (Test-CollectorHumanActionRequired $metrics) {
					$reason = [string](Get-MetricValue $metrics "human_action_reason")
					if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
					Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; progress = $savedTargets; total = $totalTargets; processed = $processedTargets }
					$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
					Show-HostChrome -port $CdpPort | Out-Null
					if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
					$metricsItems = @(Invoke-ReviewReplyBackfillCdp -port $CdpPort -url $url -targetIds $targetIds)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
				}
				if ([string](Get-MetricValue $metrics "error")) {
					throw ([string](Get-MetricValue $metrics "error"))
				}
				$resultItem = @{ url = $url; ok = $true; metrics = $metrics }
				$collectedResults.Add($resultItem) | Out-Null
				$processedTargets = [Math]::Min($totalTargets, $processedTargets + $progressTargets)
				$partialSaved = 0
				try {
					$partialResponse = Submit-CollectorPartialResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($resultItem)
					try { $partialSaved = [int]($partialResponse.saved ?? 0) } catch { $partialSaved = 0 }
				} catch {
					Write-Warn ("review_reply_backfill partial save failed: {0}" -f $_.Exception.Message)
				}
				$savedTargets = [Math]::Min($totalTargets, $savedTargets + [Math]::Max(0, $partialSaved))
				$width = [Math]::Max(4, ([string]$totalTargets).Length)
				$processedOverall = [Math]::Min($totalTargets, $completedOffset + $processedTargets)
				$progressLabel = ("{0}/{1}" -f ([string]$processedOverall).PadLeft($width, "0"), ([string]$totalTargets).PadLeft($width, "0"))
				$savedLabel = ([string]$savedTargets).PadLeft($width, "0")
				$remainingLabel = ([string]([Math]::Max(0, $totalTargets - $savedTargets))).PadLeft($width, "0")
				Write-BackgroundStatus @{ running = $true; state = "SCRAPING_REVIEW_REPLY_BACKFILL"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; progress = $savedTargets; total = $totalTargets; processed = $processedTargets; targetCount = $targetIds.Count }
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("수집 진행개수 {0}, 저장개수 {1}, 남은 {2} review_reply_backfill_cdp_collected: {3}" -f $progressLabel, $savedLabel, $remainingLabel, ([string](Get-MetricValue $metrics "collected"))) -BearerToken $BearerToken | Out-Null
				$urlDone = $true
			} catch {
				$msg = $_.Exception.Message
				$isCdpTransient = ($msg -match "cdp_eval_timeout|cdp_eval_no_response|cdp_websocket_not_found|cdp_page_not_found|Inspected target navigated or closed")
				if ($isCdpTransient -and $urlAttempt -lt 2) {
					Write-BackgroundStatus @{ running = $true; state = "RESTARTING_REVIEW_REPLY_BACKFILL_CHROME"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; progress = $savedTargets; total = $totalTargets; processed = $processedTargets; targetCount = $targetIds.Count; attempt = $urlAttempt; error = $msg }
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("review_reply_backfill_cdp_restart_chrome_after_{0}" -f $msg) -BearerToken $BearerToken | Out-Null
					try { Stop-HostChrome -port $CdpPort } catch { Write-Warn ("review_reply_backfill chrome restart stop failed: {0}" -f $_.Exception.Message) }
					Start-Sleep -Seconds 3
					continue
				}
				$processedTargets = [Math]::Min($totalTargets, $processedTargets + $progressTargets)
				$width = [Math]::Max(4, ([string]$totalTargets).Length)
				$processedOverall = [Math]::Min($totalTargets, $completedOffset + $processedTargets)
				$progressLabel = ("{0}/{1}" -f ([string]$processedOverall).PadLeft($width, "0"), ([string]$totalTargets).PadLeft($width, "0"))
				$savedLabel = ([string]$savedTargets).PadLeft($width, "0")
				$remainingLabel = ([string]([Math]::Max(0, $totalTargets - $savedTargets))).PadLeft($width, "0")
				$failedItem = @{ url = $url; ok = $false; error = $msg; metrics = @{ error = $msg; via = "smartstore_review_reply_backfill_cdp"; target_count = $targetIds.Count; target_ids = @($targetIds) } }
				Write-BackgroundStatus @{ running = $true; state = "ERROR_REVIEW_REPLY_BACKFILL"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; progress = $savedTargets; total = $totalTargets; processed = $processedTargets; error = $msg }
				$collectedResults.Add($failedItem) | Out-Null
				try { Submit-CollectorPartialResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($failedItem) | Out-Null } catch { Write-Warn ("review_reply_backfill partial failure save failed: {0}" -f $_.Exception.Message) }
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("수집 진행개수 {0}, 저장개수 {1}, 남은 {2} {3}" -f $progressLabel, $savedLabel, $remainingLabel, $msg) -BearerToken $BearerToken | Out-Null
				$urlDone = $true
			}
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "sales_coupang_wing_metrics_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$pageUrlBase = "https://wing.coupang.com/tenants/business-insight/sales-analysis"
		foreach ($rawUrl in $urls) {
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$range = Get-OnlineSalesRangeFromUrl -Url $url -Prefix "analyticsCoupang"
			$dateFrom = [string]$range.dateFrom
			$dateTo = [string]$range.dateTo
			$attempt = 0
			$done = $false
			while ($attempt -lt 3 -and -not $done) {
				$attempt += 1
				try {
					if ($dateFrom -ne $dateTo) { throw "coupang_single_day_required" }
					$pageUrl = $pageUrlBase + "?start_date=" + $dateFrom + "&end_date=" + $dateTo
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_COUPANG_WING_SALES"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $pageUrl; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt }
					# Coupang Wing's React dropdown does not reliably open while the CDP window is hidden.
					$reuseCurrentLoginPage = $false
					try {
						if (Wait-CdpReady -port $CdpPort -timeoutMs 800) {
							$tabs0 = @(Get-CdpRawTabs -port $CdpPort)
							$page0 = $tabs0 | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl } | Select-Object -First 1
							$currentUrl0 = [string]($page0.url ?? "")
							$reuseCurrentLoginPage = ($currentUrl0 -match "xauth\.coupang\.com|/seller/login-actions/")
						}
					} catch {}
					if ($reuseCurrentLoginPage) {
						Show-HostChrome -port $CdpPort | Out-Null
					} else {
						Start-HostChrome -port $CdpPort -startUrl $pageUrl -profileDir "Default" -Background $false | Out-Null
					}
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					# Start-HostChrome already ensures the target page. Avoid a second navigate that resets the React view.
					Start-Sleep -Seconds 7
					Invoke-CdpSetDownloadBehavior -port $CdpPort -downloadPath (Get-DownloadsDirectory)
					$downloadStartedAt = Get-Date
					$metricsItems = @(Invoke-CoupangWingSalesDownload -port $CdpPort -dateFrom $dateFrom -dateTo $dateTo)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if ($null -eq $metrics) { throw "coupang_wing_cdp_empty_result" }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						if ((Get-MetricValue $metrics "login_click_required") -eq $true -and $attempt -lt 3) {
							$xClick = [double](Get-MetricValue $metrics "login_click_x")
							$yClick = [double](Get-MetricValue $metrics "login_click_y")
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("coupang_login_trusted_click: attempt={0}" -f $attempt) -BearerToken $BearerToken | Out-Null
							Invoke-CdpTrustedMouseClick -port $CdpPort -X $xClick -Y $yClick
							Start-Sleep -Seconds (3 + $attempt)
							continue
						}
						if ((Get-MetricValue $metrics "login_auto_submitted") -eq $true -or $reason -eq "login_auto_submitted_retry") {
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "coupang_login_auto_submitted_retry" -BearerToken $BearerToken | Out-Null
							Start-Sleep -Seconds (4 + $attempt)
							continue
						}
						Show-HostChrome -port $CdpPort | Out-Null
						$loginFailureMetrics = @{
							date_from = $dateFrom
							date_to = $dateTo
							error = $reason
							detail_error = [string](Get-MetricValue $metrics "error")
							via = "coupang_wing_sales_excel_cdp"
							stage_log = (Get-MetricValue $metrics "stage_log")
							login_click_source = (Get-MetricValue $metrics "login_click_source")
							login_click_target = (Get-MetricValue $metrics "login_click_target")
							login_click_hit = (Get-MetricValue $metrics "login_click_hit")
						}
						$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = $loginFailureMetrics }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "LOGIN_REQUIRED" -Note $reason -BearerToken $BearerToken | Out-Null
						$done = $true
						break
					}
					if ((Get-MetricValue $metrics "clicked") -ne $true) {
						$downloadError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($downloadError)) { $downloadError = "excel_download_not_started" }
						$collectedResults.Add(@{ url = $url; ok = $false; error = $downloadError; metrics = $metrics }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $downloadError -BearerToken $BearerToken | Out-Null
						$done = $true
						break
					}
					$filePath = Wait-PurchaseKeywordDownload -After $downloadStartedAt -TimeoutSec 120
					$uploadResponse = Submit-CoupangWingSalesUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath -DateFrom $dateFrom -DateTo $dateTo
					$metricsOut = @{
						date_from = $dateFrom
						date_to = $dateTo
						download_file = (Split-Path -Leaf $filePath)
						upload_response = $uploadResponse
						via = "coupang_wing_sales_excel_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("coupang_wing_sales_uploaded: {0}" -f $dateFrom) -BearerToken $BearerToken | Out-Null
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					if ($msg -match "Inspected target navigated or closed|-32000|cdp_eval_no_response|cdp_eval_timeout" -and $attempt -lt 3) {
						Write-BackgroundStatus @{ running = $true; state = "RETRYING_COUPANG_WING_SALES"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt; error = $msg }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("coupang_login_navigation_retry: attempt={0}; error={1}" -f $attempt, $msg) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Seconds (4 + $attempt)
						continue
					}
					Write-BackgroundStatus @{ running = $true; state = "ERROR_COUPANG_WING_SALES"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt; error = $msg }
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $msg; via = "coupang_wing_sales_excel_cdp" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "coupang_login_auto_retry_exhausted"; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = "coupang_login_auto_retry_exhausted"; via = "coupang_wing_sales_excel_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "coupang_login_auto_retry_exhausted" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "sales_togle_product_stats_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$pageUrl = "https://www.togle.io/app/orders/process/sent"
		foreach ($rawUrl in $urls) {
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$range = Get-OnlineSalesRangeFromUrl -Url $url -Prefix "analyticsTogle"
			$dateFrom = [string]$range.dateFrom
			$dateTo = [string]$range.dateTo
			$attempt = 0
			$done = $false
			while ($attempt -lt 5 -and -not $done) {
				$attempt += 1
				try {
					$togleSearchCheck = $null
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_TOGLE_PRODUCT_STATS"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $pageUrl; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt }
					$reuseCurrentLoginPage = $false
					$reuseCurrentTogleSentPage = $false
					try {
						if (Wait-CdpReady -port $CdpPort -timeoutMs 800) {
							$tabs0 = @(Get-CdpRawTabs -port $CdpPort)
							$page0 = $tabs0 | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl -and [string]($_.url ?? "") -match "www\.togle\.io" } | Select-Object -First 1
							if (-not $page0) { $page0 = $tabs0 | Where-Object { $_.type -eq "page" -and $_.webSocketDebuggerUrl } | Select-Object -First 1 }
							$currentUrl0 = [string]($page0.url ?? "")
							$reuseCurrentLoginPage = ($currentUrl0 -match "www\.togle\.io/.*/login|www\.togle\.io/app/login")
							$reuseCurrentTogleSentPage = ($currentUrl0 -match "www\.togle\.io/app/orders/process/sent")
						}
					} catch {}
					if ($reuseCurrentLoginPage -or $reuseCurrentTogleSentPage) {
						Show-HostChrome -port $CdpPort | Out-Null
					} else {
						Start-HostChrome -port $CdpPort -startUrl $pageUrl -profileDir "Default" -Background $false | Out-Null
					}
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					if (-not $reuseCurrentLoginPage -and -not $reuseCurrentTogleSentPage) {
						Invoke-CdpNavigate -port $CdpPort -url $pageUrl
						Start-Sleep -Seconds 7
					}
					Invoke-CdpSetDownloadBehavior -port $CdpPort -downloadPath (Get-DownloadsDirectory)
					$downloadStartedAt = Get-Date
					$metricsItems = @(Invoke-TogleProductStatsDownload -port $CdpPort -dateFrom $dateFrom -dateTo $dateTo)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if ($null -eq $metrics) { throw "togle_product_stats_cdp_empty_result" }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						if ((Get-MetricValue $metrics "date_click_required") -eq $true -and $attempt -lt 5) {
							$xClick = [double](Get-MetricValue $metrics "date_click_x")
							$yClick = [double](Get-MetricValue $metrics "date_click_y")
							$sourceClick = [string](Get-MetricValue $metrics "date_click_source")
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("togle_date_trusted_click: attempt={0}; source={1}; x={2}; y={3}" -f $attempt, $sourceClick, [int]$xClick, [int]$yClick) -BearerToken $BearerToken | Out-Null
							$clickPage = Get-CdpPageByUrlPattern -port $CdpPort -Pattern "www\.togle\.io/app/orders/process/sent"
							Invoke-CdpTrustedMouseClickOnPage -Page $clickPage -X $xClick -Y $yClick
							if ((Get-MetricValue $metrics "date_click_double") -eq $true) {
								Start-Sleep -Milliseconds 500
								Invoke-CdpTrustedMouseClickOnPage -Page $clickPage -X $xClick -Y $yClick
							}
							Start-Sleep -Seconds 1
							continue
						}
						if ((Get-MetricValue $metrics "login_click_required") -eq $true -and $attempt -lt 3) {
							$xClick = [double](Get-MetricValue $metrics "login_click_x")
							$yClick = [double](Get-MetricValue $metrics "login_click_y")
							Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("togle_login_trusted_click: attempt={0}" -f $attempt) -BearerToken $BearerToken | Out-Null
							Invoke-CdpTrustedMouseClick -port $CdpPort -X $xClick -Y $yClick
							Start-Sleep -Seconds (3 + $attempt)
							continue
						}
						Show-HostChrome -port $CdpPort | Out-Null
						$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $reason; detail_error = [string](Get-MetricValue $metrics "error"); via = "togle_sent_orders_excel_cdp" } }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "LOGIN_REQUIRED" -Note $reason -BearerToken $BearerToken | Out-Null
						$done = $true
						break
					}
					$togleSearchCheck = Get-MetricValue $metrics "search_check"
					if ((Get-MetricValue $metrics "search_no_data") -eq $true) {
						$metricsOut = @{
							date_from = $dateFrom
							date_to = $dateTo
							search_no_data = $true
							search_total_row = 0
							search_check = $togleSearchCheck
							via = "togle_sent_orders_excel_cdp"
						}
						$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("togle_search_no_data: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
						$done = $true
						break
					}
					if ((Get-MetricValue $metrics "clicked") -ne $true) {
						$downloadError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($downloadError)) { $downloadError = "excel_download_not_started" }
						throw $downloadError
					}
					$filePath = Wait-PurchaseKeywordDownload -After $downloadStartedAt -TimeoutSec 120
					$uploadResponse = Submit-TogleProductStatsUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath -DateFrom $dateFrom -DateTo $dateTo
					$metricsOut = @{
						date_from = $dateFrom
						date_to = $dateTo
						download_file = (Split-Path -Leaf $filePath)
						upload_response = $uploadResponse
						search_check = $togleSearchCheck
						via = "togle_sent_orders_excel_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("togle_product_stats_uploaded: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					if ($msg -match "Inspected target navigated or closed|-32000|cdp_eval_no_response|cdp_eval_timeout" -and $attempt -lt 3) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("togle_login_navigation_retry: attempt={0}; error={1}" -f $attempt, $msg) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Seconds (4 + $attempt)
						continue
					}
					Write-BackgroundStatus @{ running = $true; state = "ERROR_TOGLE_PRODUCT_STATS"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt; error = $msg }
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $msg; search_check = $togleSearchCheck; via = "togle_sent_orders_excel_cdp" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "togle_login_retry_exhausted"; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = "togle_login_retry_exhausted"; via = "togle_sent_orders_excel_cdp" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "togle_login_retry_exhausted" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "store_visit_path_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$pageUrl = "https://sell.smartstore.naver.com/#/insight/store-analytics/visit"
		foreach ($rawUrl in $urls) {
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$range = Get-StoreVisitRangeFromUrl $url
			$dateFrom = [string]$range.dateFrom
			$dateTo = [string]$range.dateTo
			$expectedFileRange = ($dateFrom -replace '-', '') + "-" + ($dateTo -replace '-', '')
			$staleFileSkips = 0
			$attempt = 0
			$done = $false
			while ($attempt -lt 20 -and -not $done) {
				$attempt += 1
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_STORE_VISIT_PATH"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt }
					$smartstoreWarmupUrl = "https://accounts.commerce.naver.com/login?url=https%3A%2F%2Fsell.smartstore.naver.com%2F%23%2Flogin-callback"
					$startUrl = if ($attempt -eq 1) { $smartstoreWarmupUrl } else { $pageUrl }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $startUrl -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					if ($attempt -eq 1) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $smartstoreWarmupUrl -Status "RETRYING" -Note "smartstore_login_warmup_start" -BearerToken $BearerToken | Out-Null
						try {
							Invoke-CdpNavigate -port $CdpPort -url $smartstoreWarmupUrl
							Start-Sleep -Seconds 5
						} catch {}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $pageUrl -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $smartstoreWarmupUrl)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $pageUrl -Status "RETRYING" -Note "smartstore_login_warmup_done" -BearerToken $BearerToken | Out-Null
					}
					Invoke-CdpNavigate -port $CdpPort -url $pageUrl
					Start-Sleep -Seconds 7
					Invoke-CdpSetDownloadBehavior -port $CdpPort -downloadPath (Get-DownloadsDirectory)
					$downloadStartedAt = Get-Date
					$metricsItems = @(Invoke-StoreVisitExcelDownload -port $CdpPort -dateFrom $dateFrom -dateTo $dateTo)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if ($null -eq $metrics) { throw "store_visit_cdp_empty_result" }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $reason; detail_error = [string](Get-MetricValue $metrics "error"); period_values = (Get-MetricValue $metrics "period_values"); stage_log = (Get-MetricValue $metrics "stage_log"); via = "smartstore_visit_path_excel_cdp" } }) | Out-Null
							$done = $true
							break
						}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $pageUrl -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						continue
					}
					$visitStageLog = @(Get-MetricValue $metrics "stage_log")
					$visitClicked = (Get-MetricValue $metrics "clicked") -eq $true
					if (-not $visitClicked -and (Get-MetricValue $metrics "generating") -eq $true) {
						Write-BackgroundStatus @{ running = $true; state = "WAITING_STORE_VISIT_EXCEL"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RUNNING" -Note "store_visit_excel_generating" -BearerToken $BearerToken | Out-Null
						$fileButton = Wait-StoreVisitFileButton -port $CdpPort -TimeoutSec 600
						$visitStageLog += ("file_download:" + [string](Get-MetricValue $fileButton "label"))
						$visitClicked = $true
					}
					if (-not $visitClicked) {
						$downloadError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($downloadError)) { $downloadError = "excel_download_not_started" }
						throw $downloadError
					}
					$filePath = Wait-StoreVisitDownload -After $downloadStartedAt -TimeoutSec 90
					# 판매자센터의 "파일 다운로드"는 마지막으로 생성하고 아직 받지 않은 파일을 준다. 다른 기간이면 받아서 비운 뒤 다시 만든다.
					$fileRangeMatch = [regex]::Match((Split-Path -Leaf $filePath), '^visit_(\d{8})-(\d{8})_')
					if ($fileRangeMatch.Success -and ($fileRangeMatch.Groups[1].Value + "-" + $fileRangeMatch.Groups[2].Value) -ne $expectedFileRange) {
						$staleFileSkips += 1
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("store_visit_stale_file_skipped: " + (Split-Path -Leaf $filePath)) -BearerToken $BearerToken | Out-Null
						if ($staleFileSkips -ge 3) { throw ("store_visit_stale_file_repeated: " + (Split-Path -Leaf $filePath)) }
						continue
					}
					$uploadResponse = Submit-StoreVisitUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath -DateFrom $dateFrom -DateTo $dateTo
					$metricsOut = @{
						date_from = $dateFrom
						date_to = $dateTo
						download_file = (Split-Path -Leaf $filePath)
						reused_existing_file = [bool](Get-MetricValue $metrics "reused_existing_file")
						stage_log = $visitStageLog
						upload_response = $uploadResponse
						via = "smartstore_visit_path_excel_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("store_visit_path_cdp_uploaded: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					Write-BackgroundStatus @{ running = $true; state = "ERROR_STORE_VISIT_PATH"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt; error = $msg }
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = $msg; via = "smartstore_visit_path_excel_cdp" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "login_wait_timeout"; metrics = @{ date_from = $dateFrom; date_to = $dateTo; error = "login_wait_timeout" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "login_wait_timeout" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "purchase_search_query_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		$pageUrl = "https://sell.smartstore.naver.com/#/insight/store-analytics/query"
		$purchaseSearchQueryLoggedIn = $false
		$purchaseSearchQueryPageReady = $false
		foreach ($rawUrl in $urls) {
			if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) {
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $null -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
				return
			}
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$range = Get-PurchaseSearchQueryRangeFromUrl $url
			$dateFrom = [string]$range.dateFrom
			$dateTo = [string]$range.dateTo
			$expectedFileRange = ($dateFrom -replace '-', '') + "-" + ($dateTo -replace '-', '')
			$requestedBases = Get-PurchaseSearchQueryBasesFromUrl $url
			# A server that sends the basis list already stores product files separately; only older servers need the path response check.
			$basisListFromServer = $null -ne $requestedBases
			$productBasisSupported = $basisListFromServer
			$basesToRun = if ($basisListFromServer) { $requestedBases } else { @("path", "product") }
			$stopDate = $false
			foreach ($queryBasis in $basesToRun) {
			if ($stopDate) { break }
			if ($queryBasis -eq "product" -and -not $productBasisSupported) { break }
			if ($basisListFromServer -and $queryBasis -ne $basesToRun[0] -and (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken)) {
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $null -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
				return
			}
			$basisSucceeded = $false
			$basisCommonFailure = $false
			$staleFileSkips = 0
			$attempt = 0
			$done = $false
			while ($attempt -lt 20 -and -not $done) {
				$attempt += 1
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_PURCHASE_SEARCH_QUERY"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt }
					$smartstoreWarmupUrl = "https://accounts.commerce.naver.com/login?url=https%3A%2F%2Fsell.smartstore.naver.com%2F%23%2Flogin-callback"
					$startUrl = if (-not $purchaseSearchQueryLoggedIn -and $attempt -eq 1) { $smartstoreWarmupUrl } else { $pageUrl }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $startUrl -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					if (-not $purchaseSearchQueryLoggedIn) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $smartstoreWarmupUrl -Status "RETRYING" -Note "smartstore_login_warmup_start" -BearerToken $BearerToken | Out-Null
						try {
							Invoke-CdpNavigate -port $CdpPort -url $smartstoreWarmupUrl
							Start-Sleep -Seconds 5
						} catch {}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $pageUrl -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $smartstoreWarmupUrl)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $pageUrl -Status "RETRYING" -Note "smartstore_login_warmup_done" -BearerToken $BearerToken | Out-Null
						$purchaseSearchQueryLoggedIn = $true
						$purchaseSearchQueryPageReady = $false
					}
					if (-not $purchaseSearchQueryPageReady -or $attempt -gt 1) {
						Invoke-CdpNavigate -port $CdpPort -url $pageUrl
						Start-Sleep -Seconds 7
						$purchaseSearchQueryPageReady = $true
					} else {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $pageUrl -Status "RUNNING" -Note ("purchase_search_query_reuse_query_page: {0}~{1}" -f $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
						Start-Sleep -Seconds 1
					}
					Invoke-CdpSetDownloadBehavior -port $CdpPort -downloadPath (Get-DownloadsDirectory)
					$downloadStartedAt = Get-Date
					$metricsItems = @(Invoke-PurchaseSearchQueryExcelDownload -port $CdpPort -dateFrom $dateFrom -dateTo $dateTo -basis $queryBasis)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if ($null -eq $metrics) { throw "purchase_search_query_cdp_empty_result" }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ date_from = $dateFrom; date_to = $dateTo; basis = $queryBasis; error = $reason; detail_error = [string](Get-MetricValue $metrics "error"); period_values = (Get-MetricValue $metrics "period_values"); stage_log = (Get-MetricValue $metrics "stage_log"); via = "smartstore_purchase_search_query_excel_cdp" } }) | Out-Null
							$basisCommonFailure = $true
							$done = $true
							break
						}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $pageUrl -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						$purchaseSearchQueryLoggedIn = $true
						$purchaseSearchQueryPageReady = $false
						continue
					}
					$queryStageLog = @(Get-MetricValue $metrics "stage_log")
					$queryClicked = (Get-MetricValue $metrics "clicked") -eq $true
					if (-not $queryClicked -and (Get-MetricValue $metrics "generating") -eq $true) {
						Write-BackgroundStatus @{ running = $true; state = "WAITING_PURCHASE_SEARCH_QUERY_EXCEL"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RUNNING" -Note "purchase_search_query_excel_generating" -BearerToken $BearerToken | Out-Null
						$fileButton = Wait-StoreVisitFileButton -port $CdpPort -TimeoutSec 600
						$queryStageLog += ("file_download:" + [string](Get-MetricValue $fileButton "label"))
						$queryClicked = $true
					}
					if (-not $queryClicked) {
						$downloadError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($downloadError)) { $downloadError = "excel_download_not_started" }
						throw $downloadError
					}
					$filePath = Wait-StoreVisitDownload -After $downloadStartedAt -TimeoutSec 90
					$fileRangeMatch = [regex]::Match((Split-Path -Leaf $filePath), '^query_(\d{8})-(\d{8})_')
					if ($fileRangeMatch.Success -and ($fileRangeMatch.Groups[1].Value + "-" + $fileRangeMatch.Groups[2].Value) -ne $expectedFileRange) {
						$staleFileSkips += 1
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("purchase_search_query_stale_file_skipped: " + (Split-Path -Leaf $filePath)) -BearerToken $BearerToken | Out-Null
						if ($staleFileSkips -ge 3) { throw ("purchase_search_query_stale_file_repeated: " + (Split-Path -Leaf $filePath)) }
						continue
					}
					$uploadResponse = Submit-PurchaseSearchQueryUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath -DateFrom $dateFrom -DateTo $dateTo -JobId $jobId -Basis $queryBasis
					$metricsOut = @{
						date_from = $dateFrom
						date_to = $dateTo
						basis = $queryBasis
						download_file = (Split-Path -Leaf $filePath)
						reused_existing_file = [bool](Get-MetricValue $metrics "reused_existing_file")
						stage_log = $queryStageLog
						upload_response = $uploadResponse
						via = "smartstore_purchase_search_query_excel_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("purchase_search_query_cdp_uploaded: {0} {1}~{2}" -f $queryBasis, $dateFrom, $dateTo) -BearerToken $BearerToken | Out-Null
					# 구버전 서버는 채널상품 파일을 경로 파일로 잘못 저장할 수 있어, 응답에 basis가 있을 때만 채널상품 단계를 진행한다.
					if ($queryBasis -eq "path") { $productBasisSupported = -not [string]::IsNullOrWhiteSpace([string](Get-MetricValue $uploadResponse "basis")) }
					$purchaseSearchQueryPageReady = $true
					$basisSucceeded = $true
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					Write-BackgroundStatus @{ running = $true; state = "ERROR_PURCHASE_SEARCH_QUERY"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; dateFrom = $dateFrom; dateTo = $dateTo; attempt = $attempt; error = $msg }
					if ($msg -match "cdp_eval_timeout|cdp_eval_no_response|cdp_websocket_not_found|cdp_page_not_found|Inspected target navigated or closed" -and $attempt -lt 3) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note ("purchase_search_query_cdp_timeout_retry: attempt={0}; error={1}" -f $attempt, $msg) -BearerToken $BearerToken | Out-Null
						$purchaseSearchQueryPageReady = $false
						try { Invoke-CdpNavigate -port $CdpPort -url $pageUrl } catch {}
						Start-Sleep -Seconds (2 + $attempt)
						continue
					}
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ date_from = $dateFrom; date_to = $dateTo; basis = $queryBasis; error = $msg; via = "smartstore_purchase_search_query_excel_cdp" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note ("{0}: {1}" -f $queryBasis, $msg) -BearerToken $BearerToken | Out-Null
					if (Test-PurchaseSearchQueryCommonFailure $msg) { $basisCommonFailure = $true }
					$done = $true
					break
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "login_wait_timeout"; metrics = @{ date_from = $dateFrom; date_to = $dateTo; basis = $queryBasis; error = "login_wait_timeout" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "login_wait_timeout" -BearerToken $BearerToken | Out-Null
				$basisCommonFailure = $true
			}
			if (-not $basisSucceeded) {
				# Older servers: keep the original order dependency. With a server basis list, a basis-specific error does not stop the other basis.
				if (-not $basisListFromServer -or $basisCommonFailure) { $stopDate = $true }
				else {
					$purchaseSearchQueryPageReady = $false
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RUNNING" -Note ("purchase_search_query_basis_failed_continue: {0} {1}" -f $queryBasis, $dateFrom) -BearerToken $BearerToken | Out-Null
				}
			}
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	if ($mode -eq "purchase_keywords_cdp") {
		$collectedResults = New-Object 'System.Collections.Generic.List[object]'
		foreach ($rawUrl in $urls) {
			$url = [string]($rawUrl ?? "")
			if ([string]::IsNullOrWhiteSpace($url)) { continue }
			$targetDate = Get-PurchaseKeywordTargetDate $url
			$attempt = 0
			$done = $false
			while ($attempt -lt 20 -and -not $done) {
				$attempt += 1
				try {
					Write-BackgroundStatus @{ running = $true; state = "SCRAPING_PURCHASE_KEYWORDS"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; date = $targetDate; attempt = $attempt }
					$smartstoreWarmupUrl = "https://accounts.commerce.naver.com/login?url=https%3A%2F%2Fsell.smartstore.naver.com%2F%23%2Flogin-callback"
					$startUrl = if ($attempt -eq 1) { $smartstoreWarmupUrl } else { $url }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $startUrl -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					if ($attempt -eq 1) {
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $smartstoreWarmupUrl -Status "RETRYING" -Note "smartstore_login_warmup_start" -BearerToken $BearerToken | Out-Null
						try {
							Invoke-CdpNavigate -port $CdpPort -url $smartstoreWarmupUrl
							Start-Sleep -Seconds 5
						} catch {}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $smartstoreWarmupUrl)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "smartstore_login_warmup_done" -BearerToken $BearerToken | Out-Null
					}
					Invoke-CdpNavigate -port $CdpPort -url $url
					Start-Sleep -Seconds 7
					Invoke-CdpSetDownloadBehavior -port $CdpPort -downloadPath (Get-DownloadsDirectory)
					$downloadStartedAt = Get-Date
					$metricsItems = @(Invoke-PurchaseKeywordDownload -port $CdpPort -url $url -targetDate $targetDate)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					if ($null -eq $metrics) { throw "purchase_keyword_cdp_empty_result" }
					if (Test-CollectorHumanActionRequired $metrics) {
						$reason = [string](Get-MetricValue $metrics "human_action_reason")
						if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
						Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
						$statusForReason = if ($reason -eq "login_required") { "LOGIN_REQUIRED" } else { "HUMAN_ACTION_REQUIRED" }
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status $statusForReason -Note $reason -BearerToken $BearerToken | Out-Null
						if ($reason -ne "login_required") {
							$collectedResults.Add(@{ url = $url; ok = $false; error = $reason; metrics = @{ date = $targetDate; error = $reason; via = "smartstore_purchase_keyword_excel_cdp" } }) | Out-Null
							$done = $true
							break
						}
						Show-HostChrome -port $CdpPort | Out-Null
						if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
						Hide-HostChrome -port $CdpPort | Out-Null
						Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
						continue
					}
					if ((Get-MetricValue $metrics "clicked") -ne $true) {
						$downloadError = [string](Get-MetricValue $metrics "error")
						if ([string]::IsNullOrWhiteSpace($downloadError)) { $downloadError = "excel_download_not_started" }
						throw $downloadError
					}
					$filePath = Wait-PurchaseKeywordDownload -After $downloadStartedAt -TimeoutSec 90
					$uploadResponse = Submit-PurchaseKeywordUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath -TargetDate $targetDate
					$metricsOut = @{
						date = $targetDate
						download_file = (Split-Path -Leaf $filePath)
						upload_response = $uploadResponse
						via = "smartstore_purchase_keyword_excel_cdp"
					}
					$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metricsOut }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("purchase_keywords_cdp_uploaded: {0}" -f $targetDate) -BearerToken $BearerToken | Out-Null
					$done = $true
				} catch {
					$msg = $_.Exception.Message
					Write-BackgroundStatus @{ running = $true; state = "ERROR_PURCHASE_KEYWORDS"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; date = $targetDate; attempt = $attempt; error = $msg }
					$collectedResults.Add(@{ url = $url; ok = $false; error = $msg; metrics = @{ date = $targetDate; error = $msg; via = "smartstore_purchase_keyword_excel_cdp" } }) | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $msg -BearerToken $BearerToken | Out-Null
					$done = $true
					break
				}
			}
			if (-not $done) {
				$collectedResults.Add(@{ url = $url; ok = $false; error = "login_wait_timeout"; metrics = @{ date = $targetDate; error = "login_wait_timeout" } }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "login_wait_timeout" -BearerToken $BearerToken | Out-Null
			}
		}
		Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
		return
	}
	$collectedResults = New-Object 'System.Collections.Generic.List[object]'
	foreach ($rawUrl in $urls) {
		if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) {
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $null -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
			return
		}
		$url = [string]($rawUrl ?? "")
		if ([string]::IsNullOrWhiteSpace($url)) { continue }
		$attempt = 0
		while ($attempt -lt 20) {
			$attempt += 1
			Write-BackgroundStatus @{ running = $true; state = "SCRAPING"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; attempt = $attempt }
			$chromeAction = Start-HostChrome -port $CdpPort -startUrl $url -profileDir "Default"
			$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
			if (-not $ready) { throw "cdp_port_not_open" }
			if ($mode -eq "purchase_keywords_cdp") {
				$targetDate = Get-PurchaseKeywordTargetDate $url
				$downloadStartedAt = Get-Date
				$metricsItems = @(Invoke-PurchaseKeywordDownload -port $CdpPort -url $url -targetDate $targetDate)
				$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
				if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
				if (Test-CollectorHumanActionRequired $metrics) {
					$reason = [string](Get-MetricValue $metrics "human_action_reason")
					if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
					Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "LOGIN_REQUIRED" -Note $reason -BearerToken $BearerToken | Out-Null
					Show-HostChrome -port $CdpPort | Out-Null
					if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
					Hide-HostChrome -port $CdpPort | Out-Null
					Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
					continue
				}
				if ((Get-MetricValue $metrics "clicked") -ne $true) { throw ([string](Get-MetricValue $metrics "error")) }
				$filePath = Wait-PurchaseKeywordDownload -After $downloadStartedAt -TimeoutSec 90
				$uploadResponse = Submit-PurchaseKeywordUpload -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -FilePath $filePath -TargetDate $targetDate
				$metricsOut = @{
					date = $targetDate
					download_file = (Split-Path -Leaf $filePath)
					upload_response = $uploadResponse
					via = "smartstore_purchase_keyword_excel_cdp"
				}
				Submit-CollectorResult -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Url $url -Metrics $metricsOut | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note ("purchase_keywords_cdp_uploaded: {0}" -f $targetDate) -BearerToken $BearerToken | Out-Null
				break
			}
			try {
				$metricsItems = @(Invoke-LocalPageMetricsScrape -port $CdpPort -url $url)
				$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
				if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
			} catch {
				$metrics = @{ error = $_.Exception.Message; via = "local_collector_cdp_dom" }
				$collectedResults.Add(@{ url = $url; ok = $false; error = $_.Exception.Message; metrics = $metrics }) | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note $_.Exception.Message -BearerToken $BearerToken | Out-Null
				break
			}
			if (Test-CollectorHumanActionRequired $metrics) {
				$reason = [string](Get-MetricValue $metrics "human_action_reason")
				if ([string]::IsNullOrWhiteSpace($reason)) { $reason = "human_action_required" }
				Write-BackgroundStatus @{ running = $true; state = "WAITING_USER"; apiBaseUrl = $ApiBaseUrl; jobId = $jobId; url = $url; reason = $reason; attempt = $attempt }
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "LOGIN_REQUIRED" -Note $reason -BearerToken $BearerToken | Out-Null
				Show-HostChrome -port $CdpPort | Out-Null
				if (-not (Wait-HostChromeLoginOrCancel -port $CdpPort -targetUrl $url -TimeoutSec 3600 -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -JobId $jobId -Url $url)) { return }
				Hide-HostChrome -port $CdpPort | Out-Null
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "RETRYING" -Note "login_completed_resume" -BearerToken $BearerToken | Out-Null
				continue
			}
			$collectedResults.Add(@{ url = $url; ok = $true; metrics = $metrics }) | Out-Null
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "DONE" -Note "background_collector_saved" -BearerToken $BearerToken | Out-Null
			break
		}
		if ($attempt -ge 20) {
			$collectedResults.Add(@{ url = $url; ok = $false; error = "login_wait_timeout"; metrics = @{ error = "login_wait_timeout" } }) | Out-Null
			Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $url -Status "FAILED" -Note "login_wait_timeout" -BearerToken $BearerToken | Out-Null
		}
	}
	if (Test-CollectorJobCancelled -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken) {
		Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId $jobId -DeviceId $DeviceId -Url $null -Status "CANCELLED" -Note "user_cancelled" -BearerToken $BearerToken | Out-Null
		return
	}
	Submit-CollectorResults -ApiBaseUrl $ApiBaseUrl -JobId $jobId -BearerToken $BearerToken -Results @($collectedResults.ToArray()) | Out-Null
}

function Invoke-CollectorBackgroundWorker([string]$ApiBaseUrl, [string]$BearerToken, [string]$DeviceId) {
	if ([string]::IsNullOrWhiteSpace($ApiBaseUrl)) { throw "apiBaseUrl_required" }
	if ([string]::IsNullOrWhiteSpace($DeviceId)) { $DeviceId = "host-agent-$env:COMPUTERNAME" }
	$pidPath = Get-BackgroundPidPath
	[System.IO.File]::WriteAllText($pidPath, [string]$PID)
	Write-BackgroundStatus @{ running = $true; state = "STARTED"; apiBaseUrl = $ApiBaseUrl; deviceId = $DeviceId }
	$lastHeartbeatUtc = [DateTime]::MinValue
	$consecutiveAuthFailures = 0
	$consecutiveErrors = 0
	while ($true) {
		try {
			$headers = New-CollectorApiHeaders -BearerToken $BearerToken
			if ((([DateTime]::UtcNow) - $lastHeartbeatUtc).TotalSeconds -ge 300) {
				Send-CollectorEvent -ApiBaseUrl $ApiBaseUrl -JobId "" -DeviceId $DeviceId -Url "" -Status "READY" -Note "background_collector_heartbeat" -BearerToken $BearerToken | Out-Null
				$lastHeartbeatUtc = [DateTime]::UtcNow
			}
			# Menu sync on this PC pauses job intake (not the worker) until the sync process ends.
			$intakePause = Get-CollectorIntakePauseForWorker
			if ($null -ne $intakePause) {
				Write-BackgroundStatus @{ running = $true; state = "PAUSED_FOR_MENU_SYNC"; pauseId = [string]($intakePause["pauseId"] ?? ""); apiBaseUrl = $ApiBaseUrl; deviceId = $DeviceId }
				Start-Sleep -Seconds 2
				continue
			}
			Write-BackgroundStatus @{ running = $true; state = "POLLING"; apiBaseUrl = $ApiBaseUrl; deviceId = $DeviceId }
			$nextUri = $ApiBaseUrl.TrimEnd("/") + "/search-rank/page-metrics/local-collector/jobs/next?device_id=" + [Uri]::EscapeDataString($DeviceId)
			$job = Invoke-RestMethod -Method Get -Uri $nextUri -Headers $headers -TimeoutSec 20
			$consecutiveAuthFailures = 0
			$consecutiveErrors = 0
			if ($job -and $job.job_id) {
				Invoke-CollectorJob -ApiBaseUrl $ApiBaseUrl -BearerToken $BearerToken -DeviceId $DeviceId -Job $job
			} else {
				Start-Sleep -Seconds 10
			}
		} catch {
			$msg = $_.Exception.Message
			$isAuthFailure = ($msg -match "401|Unauthorized|unauthorized")
			if ($isAuthFailure) {
				$consecutiveAuthFailures += 1
				$consecutiveErrors = 0
			} else {
				$consecutiveErrors += 1
				$consecutiveAuthFailures = 0
			}
			$state = if ($isAuthFailure -and $consecutiveAuthFailures -lt 3) { "POLLING_RETRY" } elseif ($isAuthFailure) { "AUTH_REQUIRED" } else { "ERROR" }
			Write-BackgroundStatus @{ running = $true; state = $state; apiBaseUrl = $ApiBaseUrl; deviceId = $DeviceId; error = $msg; authFailureCount = $consecutiveAuthFailures; errorCount = $consecutiveErrors; collectorTokenConfigured = (-not [string]::IsNullOrWhiteSpace($script:CollectorWorkerToken)) }
			Write-Warn ("background collector error: {0}" -f $msg)
			if ($state -eq "AUTH_REQUIRED") {
				# A rejected token must not be retried by automatic recovery; the user re-authenticates from the UI.
				Set-BackgroundIntent "AUTH_REQUIRED" "collector_auth_rejected"
				Write-BackgroundStatus @{ running = $false; state = "AUTH_REQUIRED"; apiBaseUrl = $ApiBaseUrl; deviceId = $DeviceId; error = $msg; authFailureCount = $consecutiveAuthFailures; errorCount = $consecutiveErrors; collectorTokenConfigured = $false; stoppedReason = "auth_required" }
				try { Remove-Item -LiteralPath (Get-BackgroundPidPath) -Force -ErrorAction SilentlyContinue } catch {}
				break
			}
			Start-Sleep -Seconds 10
		}
	}
}

function Stop-HostChrome([int]$port) {
	# 중요: 자식 pwsh를 WindowStyle Hidden으로 띄우면 일부 PC에서 0xc0000142 등으로 실패해
	# Chrome이 종료되지 않은 채 Host Agent만 /shutdown 되는 경우가 있다.
	# → 동일 프로세스에서 stop 스크립트를 직접 호출한다( collect-via-modal / run-with-host-chrome 과 동일).
	try {
		& $stopScript -Port $port -UserDataDir $script:HostChromeUserDataDir -Force
	} catch {
		Write-Warn ("stop-host-chrome.ps1 실패: {0}" -f $_.Exception.Message)
		throw
	}
}

function Remove-HostAgentAutoStart {
	# 예전 설치본이 남긴 작업 스케줄러가 있으면 force-stop 뒤에도 Host Agent 창이 다시 뜰 수 있다.
	# force-stop 전용 종료에서는 자동 실행 등록 자체를 지워 재발을 막는다.
	$removed = New-Object 'System.Collections.Generic.List[string]'
	foreach ($taskName in @("ERP2-Analytics Host Agent (ensure)", "ERP2-Analytics Host Agent")) {
		try {
			& schtasks.exe /Query /TN "$taskName" | Out-Null
			if ($LASTEXITCODE -eq 0) {
				& schtasks.exe /Delete /TN "$taskName" /F | Out-Null
				if ($LASTEXITCODE -eq 0) { $removed.Add($taskName) | Out-Null }
			}
		} catch {
			# ignore
		}
	}
	return @($removed)
}

function Get-StartHostChromeBridgeHtml {
	return @'
<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>ERP2 Analytics Host Bridge</title>
  <style>
    body { font-family: Arial, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; }
    main { max-width: 720px; margin: 48px auto; padding: 24px; line-height: 1.6; }
    .card { background: rgba(15,23,42,.72); border: 1px solid rgba(148,163,184,.25); border-radius: 14px; padding: 20px; }
    .muted { color: #94a3b8; font-size: 13px; }
    .ok { color: #86efac; }
    .err { color: #fca5a5; white-space: pre-wrap; }
  </style>
</head>
<body>
  <main>
    <div class="card">
      <h2 id="title">Host Chrome 준비 중...</h2>
      <div id="detail" class="muted">로컬 브리지에서 Host Agent를 호출하고 있습니다.</div>
    </div>
  </main>
  <script>
    (() => {
      const MESSAGE_TYPE = 'erp2-analytics-host-agent-bridge';
      const titleEl = document.getElementById('title');
      const detailEl = document.getElementById('detail');
      const params = new URLSearchParams(window.location.search);
      const port = params.get('port') || '9223';
      const profileDir = params.get('profile_dir') || 'Default';
      const startUrl = params.get('start_url') || 'https://search.shopping.naver.com/';
      const openerOrigin = params.get('opener_origin') || '*';

      const render = (title, detail, cls) => {
        if (titleEl) {
          titleEl.textContent = title;
          titleEl.className = cls || '';
        }
        if (detailEl) {
          detailEl.textContent = detail;
          detailEl.className = cls === 'err' ? 'err' : 'muted';
        }
      };

      const send = (payload) => {
        try {
          if (window.opener && !window.opener.closed) {
            window.opener.postMessage(
              { type: MESSAGE_TYPE, action: 'start-host-chrome', ...payload },
              openerOrigin === '*' ? '*' : openerOrigin,
            );
          }
        } catch {
          try {
            if (window.opener && !window.opener.closed) {
              window.opener.postMessage({ type: MESSAGE_TYPE, action: 'start-host-chrome', ...payload }, '*');
            }
          } catch {}
        }
      };

      const qs = new URLSearchParams({
        port,
        profile_dir: profileDir,
        start_url: startUrl,
      });

      fetch(`/start-host-chrome?${qs.toString()}`, {
        method: 'POST',
        cache: 'no-store',
      })
        .then(async (res) => {
          const data = await res.json().catch(() => ({}));
          if (!res.ok || data.ready !== true) {
            const detail = String(data.error || data.hint || `HTTP ${res.status}`).trim();
            render('Host Chrome 준비 실패', detail || 'localhost 브리지에서 Host Chrome 준비 완료를 확인하지 못했습니다.', 'err');
            send({ ok: false, ready: false, error: detail || `HTTP ${res.status}` });
            return;
          }
          render('Host Chrome 준비 완료', '원래 페이지가 이어서 이 창을 사용합니다. 잠시만 기다려 주세요.', 'ok');
          send({ ok: true, ready: true, port: Number(port) || 9223 });
        })
        .catch((error) => {
          const detail = String(error && error.message ? error.message : error || '').trim();
          render('Host Chrome 준비 실패', detail || 'localhost 브리지에서 Host Agent 호출에 실패했습니다.', 'err');
          send({ ok: false, ready: false, error: detail || 'bridge_fetch_failed' });
        });
    })();
  </script>
</body>
</html>
'@
}

function Get-CollectorBackgroundBridgeHtml {
	return @'
<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>ERP2 Analytics Collector Bridge</title>
  <style>
    body { font-family: Arial, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; }
    main { max-width: 720px; margin: 48px auto; padding: 24px; line-height: 1.6; }
    .card { background: rgba(15,23,42,.72); border: 1px solid rgba(148,163,184,.25); border-radius: 14px; padding: 20px; }
    .muted { color: #94a3b8; font-size: 13px; }
    .ok { color: #86efac; }
    .err { color: #fca5a5; white-space: pre-wrap; }
  </style>
</head>
<body>
  <main>
    <div class="card">
      <h2 id="title">Collector 브리지 대기 중...</h2>
      <div id="detail" class="muted">원래 Analytics 화면에서 명령을 기다리고 있습니다.</div>
    </div>
  </main>
  <script>
    (() => {
      const MESSAGE_TYPE = 'erp2-analytics-host-agent-bridge';
      const titleEl = document.getElementById('title');
      const detailEl = document.getElementById('detail');
      const params = new URLSearchParams(window.location.search);
      const openerOrigin = params.get('opener_origin') || '*';

      const render = (title, detail, cls) => {
        if (titleEl) {
          titleEl.textContent = title;
          titleEl.className = cls || '';
        }
        if (detailEl) {
          detailEl.textContent = detail;
          detailEl.className = cls === 'err' ? 'err' : 'muted';
        }
      };

      const send = (payload) => {
        try {
          if (window.opener && !window.opener.closed) {
            window.opener.postMessage(
              { type: MESSAGE_TYPE, action: 'collector-background', ...payload },
              openerOrigin === '*' ? '*' : openerOrigin,
            );
          }
        } catch {
          try {
            if (window.opener && !window.opener.closed) {
              window.opener.postMessage({ type: MESSAGE_TYPE, action: 'collector-background', ...payload }, '*');
            }
          } catch {}
        }
      };

      const isAllowedOrigin = (value) => {
        let url;
        try { url = new URL(String(value || '')); } catch { return false; }
        if (url.protocol !== 'http:' && url.protocol !== 'https:') return false;
        const host = url.hostname.toLowerCase();
        if (host === 'localhost' || host === '127.0.0.1') return true;
        const m = host.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
        if (!m) return false;
        const a = Number(m[1]);
        const b = Number(m[2]);
        return a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
      };

      const runCommand = async (command) => {
        const name = String(command && command.command || '').trim();
        if (!['status', 'start', 'stop', 'selfUpdate'].includes(name)) {
          throw new Error('unsupported_collector_bridge_command');
        }
        if (name === 'status') {
          const [healthRes, statusRes] = await Promise.all([
            fetch('/health', { cache: 'no-store' }),
            fetch('/collector/background/status', { cache: 'no-store' }),
          ]);
          const health = await healthRes.json().catch(() => ({}));
          const status = await statusRes.json().catch(() => ({}));
          if (!healthRes.ok) throw new Error(`health_http_${healthRes.status}`);
          return { ok: true, health, status };
        }
        if (name === 'stop') {
          const res = await fetch('/collector/background/stop', { method: 'POST', cache: 'no-store' });
          const data = await res.json().catch(() => ({}));
          if (!res.ok || data.ok !== true) throw new Error(String(data.error || `stop_http_${res.status}`));
          return { ok: true, result: data };
        }
        if (name === 'selfUpdate') {
          const body = {
            installerUrl: String(command.installerUrl || ''),
            expectedVersion: String(command.expectedVersion || ''),
            expectedManageNo: String(command.expectedManageNo || ''),
          };
          const res = await fetch('/self-update', {
            method: 'POST',
            cache: 'no-store',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok || data.ok !== true) throw new Error(String(data.error || `self_update_http_${res.status}`));
          return { ok: true, result: data };
        }
        const body = {
          apiBaseUrl: String(command.apiBaseUrl || ''),
          bearerToken: String(command.bearerToken || ''),
          collectorToken: String(command.collectorToken || ''),
          deviceId: String(command.deviceId || 'settings-data-collection'),
          chromeUserDataDir: String(command.chromeUserDataDir || ''),
          chromeProfileDir: String(command.chromeProfileDir || ''),
          chromeProfileLabel: String(command.chromeProfileLabel || ''),
        };
        const res = await fetch('/collector/background/start', {
          method: 'POST',
          cache: 'no-store',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || data.ok !== true) throw new Error(String(data.error || `start_http_${res.status}`));
        return { ok: true, result: data };
      };

      window.addEventListener('message', (event) => {
        const data = event.data || {};
        if (data.type !== MESSAGE_TYPE || data.action !== 'collector-background-command') return;
        if (!isAllowedOrigin(event.origin) || (openerOrigin !== '*' && event.origin !== openerOrigin)) {
          render('Collector 명령 거부', `허용되지 않은 화면에서 온 명령입니다: ${event.origin}`, 'err');
          return;
        }
        render('Collector 명령 실행 중...', String(data.command || ''), 'muted');
        runCommand(data)
          .then((result) => {
            render('Collector 명령 완료', '원래 Analytics 화면으로 결과를 전달했습니다.', 'ok');
            send({ ok: true, requestId: data.requestId || '', command: data.command || '', ...result });
            window.setTimeout(() => window.close(), 600);
          })
          .catch((error) => {
            const detail = String(error && error.message ? error.message : error || '').trim();
            render('Collector 명령 실패', detail || 'collector_bridge_failed', 'err');
            send({ ok: false, requestId: data.requestId || '', command: data.command || '', error: detail || 'collector_bridge_failed' });
          });
      });

      render('Collector 브리지 준비됨', '원래 Analytics 화면에서 명령을 전송합니다.', 'ok');
      send({ ok: true, ready: true });
    })();
  </script>
</body>
</html>
'@
}

if ($BackgroundWorker) {
	$workerConfig = Read-BackgroundConfig
	if ($null -ne $workerConfig) { $script:CollectorWorkerToken = Unprotect-CollectorSecret ([string]($workerConfig["collectorTokenProtected"] ?? "")) }
	if ([string]::IsNullOrWhiteSpace($script:CollectorWorkerToken)) {
		Set-BackgroundIntent "AUTH_REQUIRED" "collector_token_unavailable"
		Write-BackgroundStatus @{ running = $false; state = "AUTH_REQUIRED"; apiBaseUrl = $WorkerApiBaseUrl; deviceId = $WorkerDeviceId; error = "collector_token_unavailable"; collectorTokenConfigured = $false; stoppedReason = "auth_required" }
		exit 0
	}
	Invoke-CollectorBackgroundWorker -ApiBaseUrl $WorkerApiBaseUrl -BearerToken "" -DeviceId $WorkerDeviceId
	exit 0
}

if ($UpdatesRetention) {
	Invoke-HostAgentUpdatesRetention -Apply:$Apply | ConvertTo-Json -Depth 5
	exit 0
}

Clear-StaleMenuSyncState

$listener = New-Object System.Net.HttpListener
# 로컬 전용(보안): 127.0.0.1만 바인딩
$prefix = "http://127.0.0.1:$Port/"
$listener.Prefixes.Add($prefix)

Write-Info "Host agent listening: $prefix"
Write-Info "Endpoints: GET /health, GET /version, GET /network-info, GET /bridge/start-host-chrome, GET /bridge/collector-background, GET/POST /collector/background/*, POST /start-host-chrome, POST /collector/run-once, POST /stop-host-chrome, POST /menu-sync/export, POST /menu-sync/push, POST /menu-sync/import, POST /menu-sync/reconcile, GET /menu-sync/progress, POST /menu-sync/tracking-gap-analyze, POST /menu-sync/tracking-gap-push, POST /shutdown[?cleanup=1]"
Write-Info "Default CDP port: $CdpPort"
Write-Info "Repo root: $repoRoot"

try {
	$listener.Start()
} catch {
	Write-Host ""
	Write-Host "❌ Host agent failed to start HttpListener." -ForegroundColor Red
	Write-Host (" - prefix: {0}" -f $prefix) -ForegroundColor Red
	Write-Host (" - error: {0}" -f $_.Exception.Message) -ForegroundColor Red
	Write-Host ""
	Write-Host "가능한 원인/해결:" -ForegroundColor Yellow
	Write-Host "  1) 포트 충돌(9230 사용 중) → 다른 포트로 실행: .\tools\start-host-agent.ps1 -Port 9231" -ForegroundColor Yellow
	Write-Host "  2) URL ACL 권한 문제(Access is denied) → 관리자 PowerShell에서 URLACL 등록:" -ForegroundColor Yellow
	Write-Host ("     netsh http add urlacl url={0} user=%USERDOMAIN%\\%USERNAME%" -f $prefix) -ForegroundColor Yellow
	Write-Host "  3) 보안SW/정책 차단 → 보안 예외 필요" -ForegroundColor Yellow
	Write-Host ""
	Read-Host -Prompt "Enter 키를 누르면 종료됩니다"
	exit 1
}

Restore-CollectorBackgroundWorkerFromIntent "agent_start"

try { $null = Invoke-HostAgentUpdatesRetention -Apply } catch { Write-Info ("updates retention skipped: " + $_.Exception.Message) }

try {
	while ($true) {
		$ctx = $null
		try {
			$ctx = Get-NextListenerContext
			$path = ("" + $ctx.Request.Url.AbsolutePath).Trim().ToLowerInvariant()
			$method = ("" + $ctx.Request.HttpMethod).Trim().ToUpperInvariant()
			$requestOrigin = Get-RequestOrigin $ctx
			if ($method -in @("OPTIONS", "POST") -and $requestOrigin -and -not (Test-AllowedBrowserOrigin $requestOrigin)) {
				Send-Json $ctx 403 @{ ok = $false; error = "origin_not_allowed"; path = $path; method = $method }
				continue
			}
			if ($method -eq "OPTIONS") {
				# preflight
				Send-Json $ctx 204 @{ ok = $true }
				continue
			}

			if ($method -eq "GET" -and $path -eq "/menu-sync/progress") {
				Send-Json $ctx 200 (Read-MenuSyncProgress) -Depth 8
				continue
			}

			if ($method -eq "POST" -and $path.StartsWith("/menu-sync/")) {
				switch ($path) {
					"/menu-sync/push" { Invoke-MenuSyncGuardedRequest $ctx "menu-sync-push" { param($b) Invoke-MenuSyncPush -Body $b } }
					"/menu-sync/export" { Invoke-MenuSyncGuardedRequest $ctx "menu-sync-export" { param($b) Invoke-MenuSyncExport -Body $b } }
					"/menu-sync/import" { Invoke-MenuSyncGuardedRequest $ctx "menu-sync-import" { param($b) Invoke-MenuSyncImport -Body $b } }
					"/menu-sync/reconcile" { Invoke-MenuSyncGuardedRequest $ctx "menu-sync-db-reconcile" { param($b) Invoke-MenuSyncReconcile -Body $b } }
					"/menu-sync/tracking-gap-analyze" { Invoke-MenuSyncGuardedRequest $ctx "menu-sync-tracking-gap-analyze" { param($b) Invoke-MenuSyncTrackingGapAnalyze -Body $b } }
					"/menu-sync/tracking-gap-push" { Invoke-MenuSyncGuardedRequest $ctx "menu-sync-tracking-gap-push" { param($b) Invoke-MenuSyncTrackingGapPush -Body $b } }
					default { Send-Json $ctx 404 @{ ok = $false; error = "not_found"; path = $path; method = $method } }
				}
				continue
			}

			if ($path -eq "/self-update") {
				try {
					$body = Read-JsonBody $ctx
					$result = Invoke-SafeSelfUpdate -Body $body
					Send-Json $ctx 202 $result
				} catch {
					Send-Json $ctx 400 @{ ok = $false; action = "self-update"; error = [string]$_.Exception.Message; agentVersion = $AgentVersion; agentManageNo = $AgentManageNo }
				}
				continue
			}

			if ($method -eq "GET" -and ($path -eq "/health" -or $path -eq "/version")) {
				Send-Json $ctx 200 (Get-HostAgentHealthInfo $path)
				continue
			}

			if ($method -eq "GET" -and $path -eq "/updates/retention") {
				try { Send-Json $ctx 200 (Invoke-HostAgentUpdatesRetention) }
				catch { Send-Json $ctx 500 @{ ok = $false; error = [string]$_.Exception.Message } }
				continue
			}

			if ($method -eq "GET" -and $path -eq "/chrome/profiles") {
				$profiles = @(Get-LocalChromeProfiles)
				Send-Json $ctx 200 @{
					ok = $true
					profiles = $profiles
					count = $profiles.Count
					warning = "일반 Chrome 프로필을 직접 CDP로 쓰려면 일반 Chrome을 먼저 종료해야 합니다. 더 안전한 운영 방식은 전용 ERP2 CDP 프로필을 만들고 해당 계정으로 로그인하는 것입니다."
				}
				continue
			}

			if ($method -eq "GET" -and $path -eq "/network-info") {
				$candidates = @(Get-CandidateLocalIpv4s)
				$primaryIp = Get-PrimaryLocalIpv4
				Send-Json $ctx 200 @{
					ok = $true
					primaryIp = $primaryIp
					candidates = @($candidates | ForEach-Object { [string]$_.IPAddress })
				}
				continue
			}

			if ($method -eq "GET" -and $path -eq "/bridge/start-host-chrome") {
				Send-Html $ctx 200 (Get-StartHostChromeBridgeHtml)
				continue
			}

			if ($method -eq "GET" -and $path -eq "/bridge/collector-background") {
				Send-Html $ctx 200 (Get-CollectorBackgroundBridgeHtml)
				continue
			}

			if ($method -eq "GET" -and $path -eq "/collector/background/status") {
				Send-Json $ctx 200 (Read-BackgroundStatus)
				continue
			}

			if ($method -eq "POST" -and $path -eq "/collector/background/start") {
				try {
					$body = Read-JsonBody $ctx
					$apiBaseUrl = Get-BodyStringValue $body "apiBaseUrl" "http://localhost:5189"
					$collectorToken = Get-BodyStringValue $body "collectorToken" ""
					$deviceId = Get-BodyStringValue $body "deviceId" ("host-agent-" + $env:COMPUTERNAME)
					$chromeUserDataDir = Get-BodyStringValue $body "chromeUserDataDir" $UserDataDir
					$chromeProfileDir = Get-BodyStringValue $body "chromeProfileDir" "Default"
					$chromeProfileLabel = Get-BodyStringValue $body "chromeProfileLabel" ""
					if ([string]::IsNullOrWhiteSpace($chromeUserDataDir)) { $chromeUserDataDir = $UserDataDir }
					$chromeUserDataDir = [Environment]::ExpandEnvironmentVariables($chromeUserDataDir)
					if ([string]::IsNullOrWhiteSpace($chromeProfileDir)) { $chromeProfileDir = "Default" }
					# The worker authenticates with the collector token only; the short-lived Firebase token is not stored.
					if ([string]::IsNullOrWhiteSpace($collectorToken)) {
						Write-BackgroundStatus @{ running = $false; state = "AUTH_REQUIRED"; apiBaseUrl = $apiBaseUrl; deviceId = $deviceId; error = "collector_token_required"; collectorTokenConfigured = $false; stoppedReason = "auth_required" }
						Send-Json $ctx 409 @{ ok = $false; action = "collector-background-start"; error = "collector_token_required"; state = "AUTH_REQUIRED" }
						continue
					}
					$current = Read-BackgroundStatus
					if ($current["running"] -eq $true -and -not (([string]($current["state"] ?? "")).ToUpperInvariant() -in $script:CollectorIdleStates)) {
						# A job is in progress; replacing the worker now would abandon it.
						Send-Json $ctx 200 @{ ok = $true; action = "collector-background-start"; reused = $true; busyProtected = $true; status = $current }
						continue
					}
					$script:LastCollectorRestoreAttemptUtc = [DateTime]::UtcNow
					Write-BackgroundConfig @{ apiBaseUrl = $apiBaseUrl; collectorTokenProtected = (Protect-CollectorSecret $collectorToken); deviceId = $deviceId; chromeUserDataDir = $chromeUserDataDir; chromeProfileDir = $chromeProfileDir; chromeProfileLabel = $chromeProfileLabel; desiredState = "RUNNING"; desiredReason = "user_started"; desiredAt = (Get-Date).ToString("s") }
					if ($current["running"] -eq $true) {
						$currentVersion = [string]($current["agentVersion"] ?? "")
						$currentManageNo = [string]($current["agentManageNo"] ?? "")
						$currentApiBaseUrl = ([string]($current["apiBaseUrl"] ?? "")).TrimEnd("/")
						$requestedApiBaseUrl = ([string]$apiBaseUrl).TrimEnd("/")
						$currentDeviceId = [string]($current["deviceId"] ?? "")
						$currentChromeUserDataDir = [string]($current["chromeUserDataDir"] ?? "")
						$currentChromeProfileDir = [string]($current["chromeProfileDir"] ?? "")
						$sameProfileTarget = ($currentChromeUserDataDir -eq $chromeUserDataDir) -and ($currentChromeProfileDir -eq $chromeProfileDir)
						$sameWorkerTarget = ($currentApiBaseUrl -eq $requestedApiBaseUrl) -and ($currentDeviceId -eq $deviceId) -and $sameProfileTarget
						$currentState = ([string]($current["state"] ?? "")).ToUpperInvariant()
						$currentUpdatedAt = [string]($current["updated_at"] ?? "")
						$isPollingState = $currentState -in @("STARTED", "POLLING", "POLLING_RETRY", "AUTH_EXPIRED", "AUTH_REQUIRED", "ERROR")
						$isFreshPolling = $false
						try {
							if (-not [string]::IsNullOrWhiteSpace($currentUpdatedAt)) {
								$updatedAt = [DateTime]::Parse($currentUpdatedAt)
								$isFreshPolling = (((Get-Date) - $updatedAt).TotalSeconds -lt 60)
							}
						} catch {
							$isFreshPolling = $false
						}
						# WAITING_USER/SCRAPING_* can legitimately stay in one state for a long time.
						# Plain polling must heartbeat every loop; a stale polling timestamp means the
						# worker process is alive but no longer claiming jobs.
						$canReuseWorker = -not $isPollingState -or $isFreshPolling
						if ($currentVersion -eq $AgentVersion -and $currentManageNo -eq $AgentManageNo -and $sameWorkerTarget -and $canReuseWorker) {
							Send-Json $ctx 200 @{ ok = $true; action = "collector-background-start"; reused = $true; status = $current }
							continue
						}
					}
					$proc = Start-CollectorBackgroundWorkerProcess -ApiBaseUrl $apiBaseUrl -DeviceId $deviceId -ChromeUserDataDir $chromeUserDataDir -ChromeProfileDir $chromeProfileDir -ChromeProfileLabel $chromeProfileLabel
					Start-Sleep -Milliseconds 500
					Send-Json $ctx 200 @{ ok = $true; action = "collector-background-start"; pid = $proc.Id; apiBaseUrl = $apiBaseUrl; deviceId = $deviceId; chromeUserDataDir = $chromeUserDataDir; chromeProfileDir = $chromeProfileDir; chromeProfileLabel = $chromeProfileLabel }
				} catch {
					Send-Json $ctx 500 @{ ok = $false; action = "collector-background-start"; error = ($_.Exception.Message) }
				}
				continue
			}

			if ($method -eq "POST" -and $path -eq "/collector/background/stop") {
				try {
					$status = Read-BackgroundStatus
					$stopQuery = Get-QueryMap $ctx
					$stopReason = ("" + ($stopQuery["reason"] ?? "")).Trim().ToLowerInvariant()
					# Only an agent update keeps the RUNNING intent so the new release restores the worker.
					$keepIntent = $stopReason -eq "agent_update"
					if (-not $keepIntent) { $stopReason = "user_stopped" }
					Stop-CollectorBackgroundProcess -Reason $stopReason -KeepIntent:$keepIntent | Out-Null
					Send-Json $ctx 200 @{ ok = $true; action = "collector-background-stop"; reason = $stopReason; previous = $status }
				} catch {
					Send-Json $ctx 500 @{ ok = $false; action = "collector-background-stop"; error = ($_.Exception.Message) }
				}
				continue
			}

			if ($method -eq "POST" -and $path -eq "/start-host-chrome") {
				$q = Get-QueryMap $ctx
				$body = @{}
				try { $body = Read-JsonBody $ctx } catch { $body = @{} }
				$targetCdpPort = $CdpPort
				try {
					if ($q.ContainsKey("port") -and $q["port"]) { $targetCdpPort = [int]$q["port"] }
				} catch {}
				$startUrl = ""
				try {
					if ($q.ContainsKey("start_url")) { $startUrl = "" + ($q["start_url"] ?? "") }
				} catch {}
				if ([string]::IsNullOrWhiteSpace($startUrl)) { $startUrl = Get-BodyStringValue $body "startUrl" "" }
				$profileDir = "Default"
				try {
					if ($q.ContainsKey("profile_dir") -and $q["profile_dir"]) { $profileDir = "" + ($q["profile_dir"] ?? "Default") }
				} catch {}
				$profileDir = Get-BodyStringValue $body "chromeProfileDir" $profileDir
				$chromeUserDataDir = Get-BodyStringValue $body "chromeUserDataDir" $script:HostChromeUserDataDir
				$chromeProfileLabel = Get-BodyStringValue $body "chromeProfileLabel" $script:HostChromeProfileLabel
				if ([string]::IsNullOrWhiteSpace($chromeUserDataDir)) { $chromeUserDataDir = $UserDataDir }
				$chromeUserDataDir = [Environment]::ExpandEnvironmentVariables($chromeUserDataDir)
				if ([string]::IsNullOrWhiteSpace($profileDir)) { $profileDir = "Default" }
				$previousUserDataDir = $script:HostChromeUserDataDir
				$previousProfileDir = $script:HostChromeProfileDir
				$previousProfileLabel = $script:HostChromeProfileLabel
				try {
					$script:HostChromeUserDataDir = $chromeUserDataDir
					$script:HostChromeProfileDir = $profileDir
					$script:HostChromeProfileLabel = $chromeProfileLabel
					$chromeAction = Start-HostChrome -port $targetCdpPort -startUrl $startUrl -profileDir $profileDir -Background $false
					$ready = Wait-CdpReady -port $targetCdpPort -timeoutMs 7000
					if (-not $ready) {
						Send-Json $ctx 500 @{
							ok = $false
							action = "start-host-chrome"
							port = $targetCdpPort
							error = "cdp_port_not_open"
							hint = "Chrome은 실행됐을 수 있으나 CDP 포트가 열리지 않았습니다. (보안SW/정책 차단, 포트 충돌, user-data-dir 잠금 가능) 기존 Host Chrome 종료 후 재시도 또는 -Port 변경(9224) 권장"
						}
					} else {
						# Ensure manual/UI start always restores the Host Chrome window
						# (collector may have minimized it earlier).
						try { Show-HostChrome -port $targetCdpPort | Out-Null } catch {}
						Send-Json $ctx 200 @{ ok = $true; action = "start-host-chrome"; chromeAction = $chromeAction; port = $targetCdpPort; ready = $true; chromeUserDataDir = $chromeUserDataDir; chromeProfileDir = $profileDir; chromeProfileLabel = $chromeProfileLabel }
					}
				} catch {
					Send-Json $ctx 500 @{ ok = $false; action = "start-host-chrome"; error = ($_.Exception.Message) }
				} finally {
					$script:HostChromeUserDataDir = $previousUserDataDir
					$script:HostChromeProfileDir = $previousProfileDir
					$script:HostChromeProfileLabel = $previousProfileLabel
				}
				continue
			}

			if ($method -eq "POST" -and $path -eq "/collector/run-once") {
				try {
					$body = Read-JsonBody $ctx
					$url = ""; try { $url = [string]($body.url ?? "") } catch {}
					$nasApiBaseUrl = ""; try { $nasApiBaseUrl = [string]($body.nasApiBaseUrl ?? "") } catch {}
					$bearerToken = ""; try { $bearerToken = [string]($body.bearerToken ?? "") } catch {}
					$jobId = ""; try { $jobId = [string]($body.jobId ?? "") } catch {}
					if ([string]::IsNullOrWhiteSpace($url)) { throw "url_required" }
					$chromeAction = Start-HostChrome -port $CdpPort -startUrl $url -profileDir "Default"
					$ready = Wait-CdpReady -port $CdpPort -timeoutMs 7000
					if (-not $ready) { throw "cdp_port_not_open" }
					$metricsItems = @(Invoke-LocalPageMetricsScrape -port $CdpPort -url $url)
					$metrics = if ($metricsItems.Count -gt 0) { $metricsItems[$metricsItems.Count - 1] } else { @{} }
					if ($metrics -is [array] -and $metrics.Count -gt 0) { $metrics = $metrics[$metrics.Count - 1] }
					$uploaded = Submit-CollectorResult -ApiBaseUrl $nasApiBaseUrl -JobId $jobId -BearerToken $bearerToken -Url $url -Metrics $metrics
					$result = @{
						ok = $true
						action = "collector-run-once"
						mode = "cdp_dom"
						url = $url
						jobId = $jobId
						cdpPort = $CdpPort
						chromeAction = $chromeAction
						uploaded = $uploaded
						metrics = $metrics
					}
					if ($ready -and -not $uploaded -and -not [string]::IsNullOrWhiteSpace($nasApiBaseUrl)) {
						try {
							$headers = @{ "Content-Type" = "application/json" }
							if (-not [string]::IsNullOrWhiteSpace($bearerToken)) { $headers["Authorization"] = "Bearer $bearerToken" }
							$payload = @{ url = $url; status = "READY"; note = "collector_prototype_ready" } | ConvertTo-Json -Compress
							Invoke-RestMethod -Method Post -Uri ($nasApiBaseUrl.TrimEnd("/") + "/search-rank/page-metrics/local-collector/prototype-events") -Headers $headers -Body $payload -TimeoutSec 10 | Out-Null
							$result["nasEventSent"] = $true
						} catch {
							$result["nasEventSent"] = $false
							$result["nasEventError"] = $_.Exception.Message
						}
					}
					Send-Json $ctx 200 $result
				} catch {
					Send-Json $ctx 500 @{ ok = $false; action = "collector-run-once"; error = ($_.Exception.Message) }
				}
				continue
			}

			if ($method -eq "POST" -and $path -eq "/stop-host-chrome") {
				$q = Get-QueryMap $ctx
				$targetCdpPort = $CdpPort
				try {
					if ($q.ContainsKey("port") -and $q["port"]) { $targetCdpPort = [int]$q["port"] }
				} catch {}
				try {
					Stop-HostChrome -port $targetCdpPort
					Send-Json $ctx 200 @{ ok = $true; action = "stop-host-chrome"; port = $targetCdpPort }
				} catch {
					Send-Json $ctx 500 @{ ok = $false; action = "stop-host-chrome"; error = ($_.Exception.Message) }
				}
				continue
			}

			if ($method -eq "POST" -and $path -eq "/shutdown") {
				$shutdownActivity = Get-MenuSyncActivity
				if ($shutdownActivity.busy) {
					Send-Json $ctx 409 @{ ok = $false; action = "shutdown"; error = "menu_sync_in_progress"; reason = [string]$shutdownActivity.reason }
					continue
				}
				$q = Get-QueryMap $ctx
				$cleanup = $false
				try {
					$cleanup = $q.ContainsKey("cleanup") -and ("" + ($q["cleanup"] ?? "")).Trim() -in @("1", "true", "yes")
				} catch {}
				$removedTasks = @()
				if ($cleanup) { $removedTasks = @(Remove-HostAgentAutoStart) }
				# Removing auto start is an explicit stop; a plain shutdown (update/restart) keeps the worker intent.
				$stoppedBackgroundPid = if ($cleanup) { Stop-CollectorBackgroundProcess -Reason "user_stopped" } else { Stop-CollectorBackgroundProcess -Reason "agent_shutdown" -KeepIntent }
				Send-Json $ctx 200 @{
					ok = $true
					action = "shutdown"
					port = $Port
					cleanup = $cleanup
					removedTasks = $removedTasks
					stoppedBackgroundPid = $stoppedBackgroundPid
				}
				break
			}

			Send-Json $ctx 404 @{ ok = $false; error = "not_found"; path = $path; method = $method }
		} catch {
			# 요청 처리 중 오류가 나도 에이전트 전체가 죽지 않도록 보호
			try {
				if ($ctx) { Send-Json $ctx 500 @{ ok = $false; error = "agent_error"; message = ($_.Exception.Message) } }
			} catch {
				# ignore
			}
		}
	}
} finally {
	try { $listener.Stop() } catch {}
	try { $listener.Close() } catch {}
}



