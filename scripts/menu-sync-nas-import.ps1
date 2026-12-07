<#
.SYNOPSIS
  메뉴 동기화 번들을 NAS API에 import

.EXAMPLE
  pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\menu-sync-nas-import.ps1 `
    -BundlePath .\artifacts\menu-sync\menu_sync_review_qna.zip `
    -NasApiBaseUrl http://192.168.0.50:6188/api
  로그인 토큰은 인자로 받지 않는다. 표준 입력 첫 줄의 JSON {"bearerToken":"..."} 으로만 받는다.
#>
param(
  [Parameter(Mandatory = $true)]
  [string] $BundlePath,
  [string] $NasApiBaseUrl = 'http://192.168.0.50:6188/api'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Write-Info([string] $msg) { Write-Host ("[INFO] " + $msg) -ForegroundColor Cyan }

function Try-ParseJsonText([string] $text) {
  $raw = [string]($text ?? '')
  if ([string]::IsNullOrWhiteSpace($raw)) { return $null }
  try {
    return ($raw | ConvertFrom-Json -AsHashtable)
  } catch {
    return $null
  }
}

function Read-MenuSyncCredentials {
  if (-not [Console]::IsInputRedirected) { return @{} }
  $line = [Console]::In.ReadLine()
  if ([string]::IsNullOrWhiteSpace($line)) { return @{} }
  try { $parsed = $line | ConvertFrom-Json -AsHashtable } catch { return @{} }
  if ($parsed -is [hashtable]) { return $parsed }
  return @{}
}

$credentials = Read-MenuSyncCredentials
$BearerToken = [string]($credentials['bearerToken'] ?? '')

if (-not (Test-Path -LiteralPath $BundlePath)) {
  throw "Bundle not found: $BundlePath"
}

$bundleFullPath = (Resolve-Path -LiteralPath $BundlePath).Path
$url = ($NasApiBaseUrl.TrimEnd('/')) + '/menu-sync/import'

Write-Info "Import bundle -> $url"
# The upload runs in-process so the Authorization header never appears on a child command line (curl -H).
$client = [System.Net.Http.HttpClient]::new()
$client.Timeout = [TimeSpan]::FromMinutes(30)
$stream = [System.IO.File]::OpenRead($bundleFullPath)
try {
  $form = [System.Net.Http.MultipartFormDataContent]::new()
  $fileContent = [System.Net.Http.StreamContent]::new($stream)
  $fileContent.Headers.ContentType = [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse('application/zip')
  $form.Add($fileContent, 'file', [System.IO.Path]::GetFileName($bundleFullPath))
  $request = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::Post, $url)
  $request.Content = $form
  if ($BearerToken) {
    $request.Headers.Authorization = [System.Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $BearerToken)
  }
  try {
    $response = $client.SendAsync($request).GetAwaiter().GetResult()
  } catch {
    throw "import request failed: $($_.Exception.GetBaseException().Message)"
  }
  $responseBody = [string]$response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
  $httpStatus = [int]$response.StatusCode
} finally {
  $stream.Dispose()
  $client.Dispose()
}
if ($httpStatus -lt 200 -or $httpStatus -ge 300) {
  throw "http_status=$httpStatus body=$responseBody"
}

$parsed = Try-ParseJsonText $responseBody
$result = @{
  ok = $true
  action = 'menu-sync-import'
  bundlePath = $bundleFullPath
  nasApiBaseUrl = $NasApiBaseUrl
  http_status = $httpStatus
  raw_response = $responseBody
}
if ($parsed -is [hashtable]) {
  foreach ($entry in $parsed.GetEnumerator()) {
    $result[$entry.Key] = $entry.Value
  }
}

Write-Host ''
Write-Info "Done."
$result | ConvertTo-Json -Compress -Depth 8
