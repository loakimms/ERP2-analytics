@echo off
setlocal
set "POWERSHELL_EXE=%ProgramFiles%\PowerShell\7\pwsh.exe"
if not exist "%POWERSHELL_EXE%" set "POWERSHELL_EXE=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%POWERSHELL_EXE%" (
  echo PowerShell executable was not found.
  pause
  exit /b 1
)
set "ANALYTICS_LAUNCHER_SELF=%~f0"
"%POWERSHELL_EXE%" -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference = 'Stop'; $self = $env:ANALYTICS_LAUNCHER_SELF; $lines = Get-Content -LiteralPath $self -Encoding UTF8; $start = [Array]::IndexOf($lines, '###__POWERSHELL__###'); if ($start -lt 0) { throw 'launcher_marker_not_found' }; $body = $lines | Select-Object -Skip ($start + 1); $tmp = Join-Path $env:TEMP ('analytics-launch-' + [guid]::NewGuid().ToString('N') + '.ps1'); [System.IO.File]::WriteAllLines($tmp, $body, [System.Text.UTF8Encoding]::new($false)); try { & $tmp; $code = if ($null -ne $LASTEXITCODE) { $LASTEXITCODE } else { 0 }; exit $code } finally { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }"
exit /b %ERRORLEVEL%
###__POWERSHELL__###
# Analytics Host Agent 실행기(운영 PC)
# 설치본(standalone)이 있으면 설치본을 실행한다. 설치본이 없을 때만 로컬 레포의 Agent를 실행한다.
# 레포 모드 Agent는 수집은 되지만 메뉴 동기화 스크립트를 검증할 수 없어 메뉴 동기화가 막힌다.
param(
  [int]$Port = 9230,
  [int]$CdpPort = 9223,
  [string]$InstallDir = "$env:LOCALAPPDATA\ERP2-Analytics-HostAgent",
  [switch]$NoPause = $false
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Add-UniquePath([System.Collections.Generic.List[string]]$Items, [string]$Value) {
  if ([string]::IsNullOrWhiteSpace($Value)) { return }
  $normalized = $Value.Trim()
  if (-not $Items.Contains($normalized)) { $Items.Add($normalized) }
}

function Add-ParentCandidates([System.Collections.Generic.List[string]]$Items, [string]$StartPath) {
  if ([string]::IsNullOrWhiteSpace($StartPath)) { return }

  $current = $StartPath
  while (-not [string]::IsNullOrWhiteSpace($current)) {
    Add-UniquePath $Items $current

    $canonicalFile = Join-Path $current "CANONICAL_ROOT.txt"
    if (Test-Path -LiteralPath $canonicalFile) {
      try {
        $canonicalRoot = (Get-Content -LiteralPath $canonicalFile -TotalCount 1 -ErrorAction Stop | Select-Object -First 1).Trim()
        Add-UniquePath $Items $canonicalRoot
      } catch {}
    }

    $parent = Split-Path -Parent $current
    if ([string]::IsNullOrWhiteSpace($parent) -or $parent -eq $current) { break }
    $current = $parent
  }
}

function Resolve-AnalyticsRepoRoot {
  $candidates = New-Object 'System.Collections.Generic.List[string]'

  Add-UniquePath $candidates $env:ERP2_ANALYTICS_ROOT
  Add-ParentCandidates $candidates $PSScriptRoot

  try {
    Add-ParentCandidates $candidates ((Get-Location).Path)
  } catch {}

  try {
    foreach ($driveRoot in (Get-PSDrive -PSProvider FileSystem | Select-Object -ExpandProperty Root)) {
      Add-UniquePath $candidates (Join-Path $driveRoot "dev\ERP2-analytics")
    }
  } catch {}

  Add-UniquePath $candidates "D:\dev\ERP2-analytics"
  Add-UniquePath $candidates "C:\dev\ERP2-analytics"

  foreach ($root in $candidates) {
    $toolPath = Join-Path $root "tools\start-host-agent.ps1"
    if (Test-Path -LiteralPath $toolPath) { return $root }
  }

  return $null
}

# Windows PowerShell(5.1)로 실행되면 pwsh로 재실행(가능하면)
if ($PSVersionTable.PSVersion.Major -lt 7) {
  $pwshCmd0 = Get-Command pwsh -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($pwshCmd0 -and $pwshCmd0.Source) {
    Start-Process -FilePath $pwshCmd0.Source -ArgumentList @(
      "-NoProfile",
      "-ExecutionPolicy", "Bypass",
      "-File", $PSCommandPath,
      "-Port", $Port,
      "-CdpPort", $CdpPort,
      "-InstallDir", $InstallDir,
      "-NoPause:$NoPause"
    ) -WindowStyle Normal | Out-Null
    exit 0
  }
}

function Get-AgentHealth([int]$CheckPort) {
  try {
    $r = Invoke-WebRequest -UseBasicParsing -Uri ("http://127.0.0.1:{0}/health" -f $CheckPort) -TimeoutSec 2
    if ($r -and $r.StatusCode -ge 200 -and $r.StatusCode -lt 300) { return ($r.Content | ConvertFrom-Json) }
  } catch {}
  return $null
}

function Get-HealthField($Health, [string]$Name) {
  if ($null -eq $Health) { return $null }
  $prop = $Health.PSObject.Properties[$Name]
  if ($null -eq $prop) { return $null }
  return $prop.Value
}

function Wait-AgentHealth([int]$CheckPort, [bool]$WantUp, [int]$TimeoutSeconds) {
  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    $isUp = $null -ne (Get-AgentHealth -CheckPort $CheckPort)
    if ($isUp -eq $WantUp) { return $true }
    Start-Sleep -Milliseconds 300
  }
  return $false
}

function Exit-Launcher([int]$Code) {
  if (-not $NoPause) { Read-Host -Prompt "위 내용을 확인한 뒤 Enter 키를 누르면 종료됩니다" }
  exit $Code
}

$installedStart = Join-Path $InstallDir "start-host-agent.ps1"
if (Test-Path -LiteralPath $installedStart) {
  try {
    Write-Host ""
    Write-Host "설치본 Host Agent 실행을 확인하는 중입니다..." -ForegroundColor Cyan
    Write-Host (" - install: {0}" -f $InstallDir)
    Write-Host (" - health target: http://127.0.0.1:{0}/health" -f $Port)
    Write-Host ""

    $current = Get-AgentHealth -CheckPort $Port
    $currentMode = [string](Get-HealthField $current "installMode")
    if ($null -ne $current -and $currentMode -ne "standalone") {
      if ((Get-HealthField $current "menuSyncRunning") -eq $true) {
        Write-Host "메뉴 동기화가 진행 중이라 Host Agent를 바꾸지 않습니다. 끝난 뒤 다시 실행해 주세요." -ForegroundColor Yellow
        Exit-Launcher 1
      }
      # 같은 버전의 레포 모드 Agent는 설치본 실행기가 '이미 실행 중'으로 보고 넘어가므로 먼저 정상 종료를 요청한다.
      Write-Host (" - 레포 모드 Agent({0})가 실행 중입니다. 종료하고 설치본으로 바꿉니다." -f $currentMode) -ForegroundColor Yellow
      try { Invoke-RestMethod -Method Post -Uri ("http://127.0.0.1:{0}/shutdown" -f $Port) -TimeoutSec 3 | Out-Null } catch {}
      if (-not (Wait-AgentHealth -CheckPort $Port -WantUp $false -TimeoutSeconds 8)) {
        Write-Host " - 레포 모드 Agent가 종료되지 않았습니다. 설치본 실행기가 남은 프로세스를 정리합니다." -ForegroundColor Yellow
      }
    }

    & $installedStart -Port $Port -CdpPort $CdpPort -NoPause | Out-Host

    $after = $null
    if (Wait-AgentHealth -CheckPort $Port -WantUp $true -TimeoutSeconds 10) { $after = Get-AgentHealth -CheckPort $Port }
    $afterMode = [string](Get-HealthField $after "installMode")
    Write-Host ""
    if ($null -ne $after -and $afterMode -eq "standalone") {
      Write-Host "✅ 설치본 Host Agent 실행 확인" -ForegroundColor Green
      Write-Host (" - version: {0} / {1}" -f (Get-HealthField $after "agentVersion"), (Get-HealthField $after "agentManageNo"))
      Write-Host (" - 메뉴 동기화 스크립트: {0}" -f (Get-HealthField $after "menuSyncScripts"))
      Write-Host (" - health: http://127.0.0.1:{0}/health" -f $Port)
      Write-Host " - 상태 확인/수집 제어는 웹 수집 모달에서 진행합니다."
      Write-Host ""
      Exit-Launcher 0
    }
    Write-Host "⚠ 설치본 Host Agent를 확인하지 못했습니다." -ForegroundColor Yellow
    Write-Host (" - 실행 모드: {0}" -f $(if ($afterMode) { $afterMode } else { "응답 없음" })) -ForegroundColor Yellow
    Write-Host " - 레포 경로로 자동 전환하지 않습니다(메뉴 동기화가 막히는 레포 모드 방지)." -ForegroundColor Yellow
    Write-Host " - 9230 포트 충돌, 보안SW, 남은 프로세스를 확인하거나 Host Agent 설치 실행기를 다시 실행해 주세요." -ForegroundColor Yellow
    Write-Host ""
    Exit-Launcher 1
  } catch {
    Write-Host ""
    Write-Host "오류가 발생했습니다:" -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
    Write-Host ""
    Exit-Launcher 1
  }
}

Write-Host ""
Write-Host "설치본 Host Agent가 없어 로컬 레포의 Agent를 실행합니다." -ForegroundColor Yellow
Write-Host (" - 찾은 설치 경로: {0}" -f $InstallDir) -ForegroundColor Yellow
Write-Host " - 레포 모드에서는 수집만 되고 메뉴 동기화는 막힙니다. 메뉴 동기화가 필요하면 Host Agent 설치 실행기를 먼저 실행해 주세요." -ForegroundColor Yellow

$repoRoot = Resolve-AnalyticsRepoRoot
$agentScript = if ($repoRoot) { Join-Path $repoRoot "tools\start-host-agent.ps1" } else { $null }
if (-not (Test-Path -LiteralPath $agentScript)) {
  Write-Host ""
  Write-Host "start-host-agent.ps1을 찾지 못했습니다." -ForegroundColor Red
  Write-Host " - searched root: $repoRoot" -ForegroundColor Yellow
  Write-Host " - fallback order: ERP2_ANALYTICS_ROOT -> 현재/상위 폴더 -> 각 드라이브의 \dev\ERP2-analytics" -ForegroundColor Yellow
  Write-Host ' - 필요 시 먼저 지정: $env:ERP2_ANALYTICS_ROOT = "D:\dev\ERP2-analytics"' -ForegroundColor Yellow
  Write-Host ""
  if (-not $NoPause) { Read-Host -Prompt "Enter 키를 누르면 이 창이 닫힙니다" }
  exit 1
}

try {
  Write-Host ""
  Write-Host "Host Agent 백그라운드 실행을 요청하는 중입니다..." -ForegroundColor Cyan
  if ($repoRoot) { Write-Host " - repo: $repoRoot" }
  Write-Host " - health target: http://127.0.0.1:$Port/health"
  Write-Host ""
  Start-Process -FilePath "pwsh" -ArgumentList @(
    "-NoProfile",
    "-ExecutionPolicy", "Bypass",
    "-File", $agentScript,
    "-Port", $Port,
    "-CdpPort", $CdpPort,
    "-NoPause"
  ) -WindowStyle Hidden | Out-Null

  Write-Host ""
  Write-Host "✅ Host agent 백그라운드 실행을 요청했습니다." -ForegroundColor Green
  Write-Host " - repo: $repoRoot"
  Write-Host " - health: http://127.0.0.1:$Port/health"
  Write-Host " - 상태 확인/수집 제어는 웹 수집 모달에서 진행합니다."
  Write-Host ""
} catch {
  Write-Host ""
  Write-Host "오류가 발생했습니다:" -ForegroundColor Red
  Write-Host $_.Exception.Message -ForegroundColor Red
  Write-Host ""
}

if (-not $NoPause) {
  Read-Host -Prompt "위 내용을 확인한 뒤 Enter 키를 누르면 종료됩니다"
}

