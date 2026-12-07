param(
	[string]$HostAgentPath = (Join-Path $PSScriptRoot "host-agent.ps1")
)

# Runs the real purchase_search_query_cdp block from host-agent.ps1 against fake SmartStore/browser helpers.
# No browser, network or API call is made: every external helper below is replaced with a recorder.

$ErrorActionPreference = "Stop"
$tokens = $null
$parseErrors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $HostAgentPath), [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count -gt 0) { throw ("host-agent parse errors: " + $parseErrors.Count) }
$keep = @("Get-MetricValue", "Test-CollectorHumanActionRequired", "Get-PurchaseSearchQueryRangeFromUrl", "Get-PurchaseSearchQueryBasesFromUrl", "Test-PurchaseSearchQueryCommonFailure")
foreach ($fn in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
	if ($keep -contains $fn.Name) { Invoke-Expression $fn.Extent.Text }
}
$block = $ast.Find({
	param($n)
	$n -is [System.Management.Automation.Language.IfStatementAst] -and $n.Clauses.Count -gt 0 -and $n.Clauses[0].Item1.Extent.Text -eq '$mode -eq "purchase_search_query_cdp"'
}, $true)
if ($null -eq $block) { throw "purchase_search_query_cdp block not found" }
$blockText = $block.Clauses[0].Item2.Extent.Text.Trim()
$body = [scriptblock]::Create($blockText.Substring(1, $blockText.Length - 2))

# Fake helpers. $script:Plan maps "<date>|<basis>" to ok | fail:<message> | human:<reason>.
function Start-Sleep { param([int]$Seconds, [int]$Milliseconds) }
function Write-BackgroundStatus($s) {}
function Start-HostChrome { param($port, $startUrl, $profileDir) return "reused" }
function Wait-CdpReady { param($port, $timeoutMs) return $true }
function Invoke-CdpNavigate { param($port, $url) }
function Show-HostChrome { param($port) }
function Hide-HostChrome { param($port) }
function Wait-HostChromeLoginOrCancel { param($port, $targetUrl, $TimeoutSec, $ApiBaseUrl, $BearerToken, $DeviceId, $JobId, $Url) return $true }
function Invoke-CdpSetDownloadBehavior { param($port, $downloadPath) }
function Get-DownloadsDirectory { return [IO.Path]::GetTempPath() }
function Wait-StoreVisitFileButton { param($port, $TimeoutSec) return @{ label = "file" } }
function Send-CollectorEvent { param($ApiBaseUrl, $JobId, $DeviceId, $Url, $Status, $Note, $BearerToken) $script:Events.Add(("{0} {1}" -f $Status, $Note)) | Out-Null }
function Test-CollectorJobCancelled { param($ApiBaseUrl, $JobId, $BearerToken) $script:CancelChecks += 1; return ($script:CancelAfterChecks -gt 0 -and $script:CancelChecks -ge $script:CancelAfterChecks) }
function Invoke-PurchaseSearchQueryExcelDownload {
	param([int]$port, [string]$dateFrom, [string]$dateTo, [string]$basis)
	$key = "$dateFrom|$basis"
	$script:Downloads.Add($key) | Out-Null
	$script:LastRange = ($dateFrom -replace '-', '') + "-" + ($dateTo -replace '-', '')
	$plan = [string]$script:Plan[$key]
	if ($plan -like "fail:*") { throw $plan.Substring(5) }
	if ($plan -like "human:*") { return @{ human_action_required = $true; human_action_reason = $plan.Substring(6) } }
	return @{ clicked = $true }
}
function Wait-StoreVisitDownload { param($After, $TimeoutSec) return (Join-Path ([IO.Path]::GetTempPath()) ("query_" + $script:LastRange + "_test.xlsx")) }
function Submit-PurchaseSearchQueryUpload {
	param($ApiBaseUrl, $BearerToken, $FilePath, $DateFrom, $DateTo, $JobId, $Basis)
	$script:Uploads.Add("$DateFrom|$Basis") | Out-Null
	if ($script:OldServer) { return @{ inserted_total = 3 } }
	return @{ basis = $Basis; inserted_total = 3 }
}
function Submit-CollectorResults { param($ApiBaseUrl, $JobId, $BearerToken, $Results) $script:Submitted = @($Results) }

$failures = New-Object System.Collections.Generic.List[string]
function Assert-True([bool]$Condition, [string]$Name) {
	if ($Condition) { Write-Host ("PASS " + $Name) } else { Write-Host ("FAIL " + $Name); $failures.Add($Name) | Out-Null }
}
function Url([string]$Day, [string]$Bases) {
	$u = "https://sell.smartstore.naver.com/#/insight/store-analytics/query?analyticsQueryDateFrom=$Day&analyticsQueryDateTo=$Day"
	if ($Bases) { $u += "&analyticsQueryBases=$Bases" }
	return $u
}
function Invoke-Scenario([string[]]$UrlList, [hashtable]$Plan, [switch]$OldServer, [int]$CancelAfterChecks = 0) {
	$script:Plan = $Plan
	$script:OldServer = [bool]$OldServer
	$script:CancelAfterChecks = $CancelAfterChecks
	$script:CancelChecks = 0
	$script:Downloads = New-Object System.Collections.Generic.List[string]
	$script:Uploads = New-Object System.Collections.Generic.List[string]
	$script:Events = New-Object System.Collections.Generic.List[string]
	$script:Submitted = $null
	$mode = "purchase_search_query_cdp"
	$urls = $UrlList
	$jobId = "pmc_test"
	$ApiBaseUrl = "http://localhost:0"
	$DeviceId = "test-device"
	$BearerToken = ""
	$CdpPort = 1
	. $body
}
function Result-Of([string]$Day, [string]$Basis) {
	return @($script:Submitted | Where-Object { $_.metrics.date_from -eq $Day -and $_.metrics.basis -eq $Basis })
}

$d1 = "2026-12-06"
$d2 = "2026-12-07"

Invoke-Scenario @((Url $d1 "path")) @{}
Assert-True (($script:Downloads -join ",") -eq "$d1|path") "path_only_missing_downloads_only_path"

Invoke-Scenario @((Url $d1 "product")) @{}
Assert-True (($script:Downloads -join ",") -eq "$d1|product") "product_only_missing_downloads_only_product"
Assert-True (@(Result-Of $d1 "product")[0].ok -eq $true) "product_only_result_saved"

Invoke-Scenario @((Url $d1 "path,product")) @{}
Assert-True (($script:Downloads -join ",") -eq "$d1|path,$d1|product") "both_missing_downloads_in_order"

Invoke-Scenario @((Url $d1 "path,product")) @{ "$d1|path" = "fail:analysis_basis_not_found" }
Assert-True (($script:Uploads -join ",") -eq "$d1|product") "path_failure_still_collects_product"
Assert-True (@(Result-Of $d1 "path")[0].ok -eq $false -and @(Result-Of $d1 "product")[0].ok -eq $true) "path_failure_reported_separately"

Invoke-Scenario @((Url $d1 "path,product")) @{ "$d1|product" = "fail:excel_download_not_started" }
Assert-True (@(Result-Of $d1 "path")[0].ok -eq $true -and @(Result-Of $d1 "product")[0].ok -eq $false) "product_failure_keeps_path_result"

Invoke-Scenario @((Url $d1 "path,product")) @{ "$d1|path" = "human:captcha" }
Assert-True (($script:Downloads -join ",") -eq "$d1|path") "captcha_stops_other_basis"

Invoke-Scenario @((Url $d1 "path,product")) @{ "$d1|path" = "fail:cdp_port_not_open" }
Assert-True (-not ($script:Downloads -contains "$d1|product")) "browser_failure_stops_other_basis"

Invoke-Scenario @((Url $d1 "path,product"), (Url $d2 "path")) @{ "$d1|path" = "fail:analysis_basis_not_found" }
Assert-True ($script:Uploads -contains "$d2|path") "next_date_continues_after_basis_failure"

Invoke-Scenario @((Url $d1 "path,product")) @{} -CancelAfterChecks 2
Assert-True (($script:Downloads -join ",") -eq "$d1|path" -and $null -eq $script:Submitted) "user_cancel_between_bases_stops"

Invoke-Scenario @((Url $d1 "")) @{ "$d1|path" = "fail:analysis_basis_not_found" }
Assert-True (($script:Downloads -join ",") -eq "$d1|path") "legacy_url_keeps_original_path_dependency"

Invoke-Scenario @((Url $d1 "")) @{} -OldServer
Assert-True (($script:Downloads -join ",") -eq "$d1|path") "legacy_server_without_basis_response_skips_product"

Invoke-Scenario @((Url $d1 "")) @{}
Assert-True (($script:Downloads -join ",") -eq "$d1|path,$d1|product") "legacy_url_new_server_collects_both"

if ($failures.Count -gt 0) {
	Write-Host ("FAILED " + $failures.Count + ": " + ($failures -join ", "))
	exit 1
}
Write-Host "ALL PASS"
