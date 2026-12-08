<#
.SYNOPSIS
  로컬/NAS 양쪽 DB를 같은 상태로 맞추기 위해 양방향 메뉴 동기화를 수행

.DESCRIPTION
  - 기간을 최대 30일 구간으로 나눠 순서대로 처리한다. 구간마다 양쪽 API의 표·날짜별 지문(/menu-sync/summary)을 비교한다.
  - 지문이 같은 표·날짜는 보내지 않는다. 차이가 있는 표·날짜(묶음 표는 받는 쪽에 없는 묶음)만 골라 묶어 보낸다.
  - 한 번에 보내는 행 수는 MaxRowsPerBundle 이하로 나눈다. 한 날짜가 상한을 넘으면 행 범위로 나누고, 나눌 수 없는 묶음 표는 안전하게 멈춘다.
  - 날짜 범위가 없는 메뉴(리뷰 Q&A·리뷰 관리)와 날짜 없는 표는 전체 작업에서 한 번만 처리한다.
  - import는 서버의 메뉴별 정책(insert-missing/upsert)에 따르며, 받는 쪽 기존 데이터를 덮어쓰는 범위를 넓히지 않는다.
  - 실패하면 그 구간에서 멈춘다. 같은 기간으로 다시 실행하면 지문으로 실제 DB 상태를 다시 확인해, 이미 맞춰진 구간은 비교만 하고 넘어간다.
  - 로그인 토큰은 인자로 받지 않는다. 표준 입력 첫 줄의 JSON {"localBearerToken":"...","nasBearerToken":"..."} 으로만 받는다.
#>
param(
  [string] $LocalApiBaseUrl = 'http://localhost:5189',
  [string] $NasApiBaseUrl = 'http://192.168.0.50:6188/api',
  [string[]] $MenuIds = @('review_qna'),
  [string] $MenuIdsJson = '',
  [string] $OutDir = 'artifacts\menu-sync',
  [string] $DateFrom = '',
  [string] $DateTo = '',
  [string[]] $TargetDates = @(),
  [string] $TargetDatesJson = '',
  [int] $WindowDays = 30,
  [int] $MaxRowsPerBundle = 50000,
  [string] $ProgressPath = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Write-Info([string] $msg) { Write-Host ("[INFO] " + $msg) -ForegroundColor Cyan }

function Read-MenuSyncCredentials {
  if (-not [Console]::IsInputRedirected) { return @{} }
  $line = [Console]::In.ReadLine()
  if ([string]::IsNullOrWhiteSpace($line)) { return @{} }
  try { $parsed = $line | ConvertFrom-Json -AsHashtable } catch { return @{} }
  if ($parsed -is [hashtable]) { return $parsed }
  return @{}
}

$credentials = Read-MenuSyncCredentials
$LocalBearerToken = [string]($credentials['localBearerToken'] ?? '')
$NasBearerToken = [string]($credentials['nasBearerToken'] ?? '')

function Resolve-StringArray([string[]] $Values, [string] $JsonText) {
  if (-not [string]::IsNullOrWhiteSpace($JsonText)) {
    try {
      $parsed = $JsonText | ConvertFrom-Json
      if ($parsed -is [System.Collections.IEnumerable] -and -not ($parsed -is [string])) {
        return @($parsed | ForEach-Object { [string]$_ } | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
      }
      $single = [string]$parsed
      if (-not [string]::IsNullOrWhiteSpace($single)) { return @($single) }
      return @()
    } catch {
      throw "Invalid JSON array text: $JsonText"
    }
  }
  return @($Values | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
}

function ConvertTo-ResultJson($Value) {
  # Non-ASCII (e.g. a Korean user folder in a bundle path) is escaped so the agent never sees mis-decoded bytes.
  return ($Value | ConvertTo-Json -Compress -Depth 14 -EscapeHandling EscapeNonAscii)
}

$scriptDir = Split-Path -Parent $PSCommandPath
$repoRoot = (Resolve-Path (Join-Path $scriptDir '..')).Path
$outRoot = if ([System.IO.Path]::IsPathRooted($OutDir)) { $OutDir } else { Join-Path $repoRoot $OutDir }
New-Item -ItemType Directory -Force -Path $outRoot | Out-Null

$resolvedMenuIds = @(Resolve-StringArray -Values $MenuIds -JsonText $MenuIdsJson)
$resolvedTargetDates = @(Resolve-StringArray -Values $TargetDates -JsonText $TargetDatesJson | Sort-Object -Unique)
if (-not $resolvedMenuIds -or $resolvedMenuIds.Count -eq 0) { throw "At least one MenuId is required." }
if ($WindowDays -lt 1 -or $WindowDays -gt 30) { throw "WindowDays must be between 1 and 30." }
if ($MaxRowsPerBundle -lt 1000 -or $MaxRowsPerBundle -gt 200000) { throw "MaxRowsPerBundle must be between 1000 and 200000." }
if ($resolvedTargetDates.Count -gt 0) {
  if (-not $DateFrom) { $DateFrom = $resolvedTargetDates[0] }
  if (-not $DateTo) { $DateTo = $resolvedTargetDates[-1] }
}

$http = [System.Net.Http.HttpClient]::new()
$http.Timeout = [TimeSpan]::FromMinutes(30)
$runStamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$bundleSeq = 0

function New-AuthRequest([string] $Method, [string] $Url, [string] $Token) {
  $request = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::new($Method), $Url)
  if ($Token) { $request.Headers.Authorization = [System.Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', $Token) }
  return $request
}

function Get-ErrorBody($Response) {
  $text = ''
  try { $text = [string]$Response.Content.ReadAsStringAsync().GetAwaiter().GetResult() } catch {}
  if ($text.Length -gt 300) { $text = $text.Substring(0, 300) }
  return $text
}

function Invoke-ApiJson([string] $BaseUrl, [string] $Token, [string] $Path, $Body) {
  $url = $BaseUrl.TrimEnd('/') + $Path
  $request = New-AuthRequest 'POST' $url $Token
  $request.Content = [System.Net.Http.StringContent]::new(($Body | ConvertTo-Json -Compress -Depth 10), [System.Text.Encoding]::UTF8, 'application/json')
  try {
    $response = $http.SendAsync($request).GetAwaiter().GetResult()
  } catch {
    throw "request_failed path=$Path detail=$($_.Exception.GetBaseException().Message)"
  }
  $status = [int]$response.StatusCode
  if ($status -eq 404 -and $Path -eq '/menu-sync/summary') { throw "menu_sync_summary_unsupported base=$BaseUrl" }
  if ($status -lt 200 -or $status -ge 300) { throw "http_status=$status path=$Path body=$(Get-ErrorBody $response)" }
  $text = [string]$response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
  return ($text | ConvertFrom-Json -AsHashtable)
}

function Export-Bundle([string] $Side, [string] $BaseUrl, [string] $Token, $Payload) {
  $script:bundleSeq++
  $direction = if ($Side -eq 'local') { 'local_to_nas' } else { 'nas_to_local' }
  $fileName = 'menu_sync_{0}_gap_{1}_{2:D3}.zip' -f $direction, $runStamp, $script:bundleSeq
  $path = Join-Path $outRoot $fileName
  $started = [DateTime]::UtcNow
  $request = New-AuthRequest 'POST' ($BaseUrl.TrimEnd('/') + '/menu-sync/export') $Token
  $request.Content = [System.Net.Http.StringContent]::new(($Payload | ConvertTo-Json -Compress -Depth 10), [System.Text.Encoding]::UTF8, 'application/json')
  try {
    $response = $http.SendAsync($request, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
  } catch {
    throw "export_request_failed side=$Side detail=$($_.Exception.GetBaseException().Message)"
  }
  $status = [int]$response.StatusCode
  if ($status -lt 200 -or $status -ge 300) { throw "export_http_status=$status side=$Side body=$(Get-ErrorBody $response)" }
  $source = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
  $target = [System.IO.File]::Create($path)
  try { $source.CopyTo($target) } finally { $target.Dispose(); $source.Dispose() }
  return @{ path = $path; bytes = [int64](Get-Item -LiteralPath $path).Length; seconds = [Math]::Round(([DateTime]::UtcNow - $started).TotalSeconds, 1) }
}

function Import-Bundle([string] $BaseUrl, [string] $Token, [string] $BundlePath) {
  $started = [DateTime]::UtcNow
  $stream = [System.IO.File]::OpenRead($BundlePath)
  try {
    $form = [System.Net.Http.MultipartFormDataContent]::new()
    $fileContent = [System.Net.Http.StreamContent]::new($stream)
    $fileContent.Headers.ContentType = [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse('application/zip')
    $form.Add($fileContent, 'file', [System.IO.Path]::GetFileName($BundlePath))
    $request = New-AuthRequest 'POST' ($BaseUrl.TrimEnd('/') + '/menu-sync/import') $Token
    $request.Content = $form
    try {
      $response = $http.SendAsync($request).GetAwaiter().GetResult()
    } catch {
      throw "import_request_failed detail=$($_.Exception.GetBaseException().Message)"
    }
    $status = [int]$response.StatusCode
    $body = [string]$response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
  } finally {
    $stream.Dispose()
  }
  if ($status -lt 200 -or $status -ge 300) {
    if ($body.Length -gt 300) { $body = $body.Substring(0, 300) }
    throw "import_http_status=$status body=$body"
  }
  $parsed = $body | ConvertFrom-Json -AsHashtable
  $parsed['_seconds'] = [Math]::Round(([DateTime]::UtcNow - $started).TotalSeconds, 1)
  return $parsed
}

function Remove-Bundle([string] $Path) {
  try { if ($Path -and (Test-Path -LiteralPath $Path -PathType Leaf)) { Remove-Item -LiteralPath $Path -Force } } catch {}
}

# ---------- progress ----------

$state = [ordered]@{
  ok = $true
  action = 'menu-sync-db-reconcile'
  mode = 'gap_v1'
  status = 'running'
  menus = @($resolvedMenuIds)
  date_from = $DateFrom
  date_to = $DateTo
  window_days = $WindowDays
  max_rows_per_bundle = $MaxRowsPerBundle
  started_at = (Get-Date).ToString('o')
  updated_at = (Get-Date).ToString('o')
  current_step = ''
  current_window = 0
  window_count = 0
  undated = [ordered]@{ status = 'pending'; sent_rows = 0; applied_rows = 0; bundles = 0; bytes = 0; notes = @() }
  windows = @()
  totals = [ordered]@{ compared_rows = 0; skipped_rows = 0; sent_rows = 0; applied_rows = 0; inserted = 0; updated = 0; deleted = 0; bundles = 0; bytes = 0; policy_conflicts = 0; remaining_units = 0; max_bundle_rows = 0; max_bundle_bytes = 0 }
  error = ''
  failed_step = ''
}

function Save-Progress {
  $state['updated_at'] = (Get-Date).ToString('o')
  if (-not $ProgressPath) { return }
  try {
    $dir = Split-Path -Parent $ProgressPath
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $tmp = $ProgressPath + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    [System.IO.File]::WriteAllText($tmp, (ConvertTo-ResultJson $state), (New-Object System.Text.UTF8Encoding($false)))
    [System.IO.File]::Move($tmp, $ProgressPath, $true)
  } catch {}
}

# ---------- import result aggregation ----------

$aggregates = @{ nas = [ordered]@{}; local = [ordered]@{} }
$aggregateCounts = @{ nas = @{}; local = @{} }
$numericFields = @('row_count', 'source_row_count', 'inserted_row_count', 'updated_row_count', 'unchanged_row_count', 'deleted_row_count', 'excluded_row_count', 'conflict_group_count')

function Add-ImportResult([string] $Target, $Response) {
  $tables = $aggregates[$Target]
  foreach ($table in @($Response['imported_tables'])) {
    if (-not ($table -is [hashtable])) { continue }
    $key = [string]($table['file_name'] ?? $table['table_name'])
    if (-not $tables.Contains($key)) {
      $tables[$key] = [ordered]@{ table_name = [string]$table['table_name']; file_name = [string]$table['file_name'] }
      foreach ($field in $numericFields) { $tables[$key][$field] = $null }
      $tables[$key]['blocked_reason'] = $null
      $tables[$key]['skipped_reason'] = $null
      $tables[$key]['conflict_groups'] = @()
    }
    $item = $tables[$key]
    foreach ($field in $numericFields) {
      if ($null -ne $table[$field]) { $item[$field] = [int64]($item[$field] ?? 0) + [int64]$table[$field] }
    }
    if ($table['blocked_reason'] -and -not $item['blocked_reason']) { $item['blocked_reason'] = [string]$table['blocked_reason'] }
    if ($table['skipped_reason'] -and -not $item['skipped_reason']) { $item['skipped_reason'] = [string]$table['skipped_reason'] }
    foreach ($group in @($table['conflict_groups'] ?? @())) {
      if ($item['conflict_groups'].Count -lt 50) { $item['conflict_groups'] += [string]$group }
    }
  }
  $counts = $aggregateCounts[$Target]
  $responseCounts = if ($Response['counts'] -is [hashtable]) { $Response['counts'] } else { @{} }
  foreach ($entry in $responseCounts.GetEnumerator()) {
    if ($entry.Value -is [ValueType]) { $counts[$entry.Key] = [int64]($counts[$entry.Key] ?? 0) + [int64]$entry.Value }
  }
  $inserted = [int64]($responseCounts['inserted'] ?? 0)
  $updated = [int64]($responseCounts['updated'] ?? 0)
  $deleted = [int64]($responseCounts['deleted'] ?? 0)
  return @{ applied = ($inserted + $updated + $deleted); inserted = $inserted; updated = $updated; deleted = $deleted }
}

# ---------- summary comparison ----------

function Get-UnitKey([string] $Menu, [string] $Table, $Day, $Group) {
  $groupText = if ($null -eq $Group) { '' } else { (@($Group) | ForEach-Object { if ($null -eq $_) { '\N' } else { [string]$_ } }) -join [char]0x1f }
  return "$Menu|$Table|$([string]$Day)|$groupText"
}

function ConvertTo-SummaryIndex($Summary) {
  $units = @{}
  $tables = @{}
  $menus = @{}
  foreach ($menu in @($Summary['menus'])) {
    $menuId = [string]$menu['menu_id']
    $menus[$menuId] = $menu
    foreach ($table in @($menu['tables'])) {
      $tableName = [string]$table['table_name']
      $tables["$menuId|$tableName"] = $table
      foreach ($unit in @($table['units'])) {
        $day = $unit['d']
        if ($day -is [DateTime]) { $day = $day.ToString('yyyy-MM-dd') }
        $key = Get-UnitKey $menuId $tableName $day $unit['g']
        $units[$key] = @{ menu = $menuId; table = $tableName; d = $day; g = $unit['g']; n = [int64]$unit['n']; h = [string]$unit['h']; grouped = [bool]$table['grouped']; decides = [bool]$table['decides'] }
      }
    }
  }
  return @{ units = $units; tables = $tables; menus = $menus }
}

function Get-RowTotal($Index) {
  $total = [int64]0
  foreach ($unit in $Index.units.Values) { $total += $unit.n }
  return $total
}

# Units the sender has that the receiver can still take under the receiving import policy.
function Get-SendPlan($Sender, $Receiver) {
  $send = New-Object System.Collections.Generic.List[object]
  $conflicts = 0
  foreach ($unit in $Sender.units.Values) {
    if (-not $unit.decides) { continue }
    $receiverTable = $Receiver.tables["$($unit.menu)|$($unit.table)"]
    if ($null -ne $receiverTable -and -not [bool]$receiverTable['available']) { continue }
    $key = Get-UnitKey $unit.menu $unit.table $unit.d $unit.g
    $other = $Receiver.units[$key]
    if ($unit.grouped) {
      # The receiver takes a group only when it has none of it; an existing different group stays as a conflict.
      if ($null -eq $other) { $send.Add($unit) } elseif ($other.h -ne $unit.h -or $other.n -ne $unit.n) { $conflicts++ }
      continue
    }
    if ($null -eq $other -or $other.n -ne $unit.n -or $other.h -ne $unit.h) { $send.Add($unit) }
  }
  return @{ units = $send; conflicts = $conflicts }
}

function Get-RemainingCount($Left, $Right) {
  $a = Get-SendPlan $Left $Right
  $b = Get-SendPlan $Right $Left
  return @{ remaining = ($a.units.Count + $b.units.Count); conflicts = [Math]::Max($a.conflicts, $b.conflicts) }
}

# ---------- bundle planning ----------

class BundleBuilder {
  [System.Collections.Generic.List[object]] $Plans
  [int64] $Limit
  $Current

  BundleBuilder([System.Collections.Generic.List[object]] $plans, [int64] $limit) {
    $this.Plans = $plans
    $this.Limit = $limit
    $this.Reset()
  }

  [void] Reset() {
    $this.Current = [ordered]@{ kind = 'selection'; menus = @(); selections = [System.Collections.Generic.List[object]]::new(); rows = [int64]0 }
  }

  [bool] Fits([int64] $rows) { return ($this.Current.rows + $rows) -le $this.Limit }

  [void] Add($selection, [int64] $rows) {
    $this.Current.selections.Add($selection)
    $this.Current.rows += $rows
  }

  [void] Flush() {
    if ($this.Current.selections.Count -gt 0) { $this.Plans.Add($this.Current) }
    $this.Reset()
  }
}

function New-DateSelection($Unit, $Dates) {
  if ($null -eq $Unit.d) { return [ordered]@{ menu_id = $Unit.menu; table_name = $Unit.table; whole_table = $true } }
  return [ordered]@{ menu_id = $Unit.menu; table_name = $Unit.table; dates = @($Dates) }
}

function New-BundlePlans($Units) {
  $plans = New-Object System.Collections.Generic.List[object]
  $trackingDates = @{}
  $collection = @($Units | Where-Object { $_.menu -ne 'product_tracking' })
  foreach ($unit in @($Units | Where-Object { $_.menu -eq 'product_tracking' })) {
    $day = [string]$unit.d
    $trackingDates[$day] = [int64]($trackingDates[$day] ?? 0) + $unit.n
  }

  $builder = [BundleBuilder]::new($plans, $MaxRowsPerBundle)

  foreach ($unit in @($collection | Where-Object { $_.grouped } | Sort-Object { $_.table }, { [string]$_.d })) {
    if ($unit.n -gt $MaxRowsPerBundle) {
      throw "HOLD_MENU_SYNC_GROUP_TOO_LARGE table=$($unit.table) date=$($unit.d) rows=$($unit.n) limit=$MaxRowsPerBundle"
    }
    if (-not $builder.Fits($unit.n)) { $builder.Flush() }
    $builder.Add([ordered]@{ menu_id = $unit.menu; table_name = $unit.table; dates = @([string]$unit.d); groups = @(, @($unit.g)) }, $unit.n)
  }

  $byTable = $collection | Where-Object { -not $_.grouped } | Group-Object { "$($_.menu)|$($_.table)" }
  foreach ($tableGroup in @($byTable)) {
    $first = $tableGroup.Group[0]
    $openDates = New-Object System.Collections.Generic.List[string]
    $openRows = [int64]0
    foreach ($unit in @($tableGroup.Group | Sort-Object { [string]$_.d })) {
      if ($unit.n -gt $MaxRowsPerBundle) {
        # One date (or an undated table) above the cap is sent as primary-key ordered pages.
        if ($openDates.Count -gt 0) { $builder.Add((New-DateSelection $first $openDates), $openRows); $openDates.Clear(); $openRows = 0 }
        $builder.Flush()
        for ([int64]$offset = 0; $offset -lt $unit.n; $offset += $MaxRowsPerBundle) {
          $selection = [ordered]@{ menu_id = $unit.menu; table_name = $unit.table; offset = $offset; limit = $MaxRowsPerBundle }
          if ($null -eq $unit.d) { $selection['whole_table'] = $true } else { $selection['dates'] = @([string]$unit.d) }
          $builder.Add($selection, [Math]::Min([int64]$MaxRowsPerBundle, $unit.n - $offset))
          $builder.Flush()
        }
        continue
      }
      if (-not $builder.Fits($openRows + $unit.n)) {
        if ($openDates.Count -gt 0) { $builder.Add((New-DateSelection $first $openDates), $openRows); $openDates.Clear(); $openRows = 0 }
        $builder.Flush()
      }
      $openDates.Add([string]$unit.d)
      $openRows += $unit.n
    }
    if ($openDates.Count -gt 0) { $builder.Add((New-DateSelection $first $openDates), $openRows) }
  }
  $builder.Flush()

  $dayBatch = New-Object System.Collections.Generic.List[string]
  $dayRows = [int64]0
  foreach ($day in @($trackingDates.Keys | Sort-Object)) {
    $rows = [int64]$trackingDates[$day]
    if ($dayBatch.Count -gt 0 -and $dayRows + $rows -gt $MaxRowsPerBundle) {
      $plans.Add([ordered]@{ kind = 'tracking'; menus = @('product_tracking'); dates = @($dayBatch); rows = $dayRows })
      $dayBatch = New-Object System.Collections.Generic.List[string]
      $dayRows = [int64]0
    }
    $dayBatch.Add($day)
    $dayRows += $rows
  }
  if ($dayBatch.Count -gt 0) { $plans.Add([ordered]@{ kind = 'tracking'; menus = @('product_tracking'); dates = @($dayBatch); rows = $dayRows }) }

  foreach ($plan in $plans) {
    if ($plan.kind -eq 'selection') { $plan.menus = @($plan.selections | ForEach-Object { $_.menu_id } | Sort-Object -Unique) }
  }
  return $plans
}

function Get-UndatedIndex($Summary) {
  $index = ConvertTo-SummaryIndex $Summary
  foreach ($key in @($index.units.Keys)) { if ($null -ne $index.units[$key].d) { $index.units.Remove($key) } }
  return $index
}

function New-UndatedPlans($Sender, $Receiver) {
  $plan = Get-SendPlan $Sender $Receiver
  $plans = @(New-BundlePlans @($plan.units | Where-Object { $_.menu -ne 'product_tracking' }))
  $trackingRows = [int64]0
  foreach ($unit in @($plan.units | Where-Object { $_.menu -eq 'product_tracking' })) { $trackingRows += $unit.n }
  # Tracking reference tables travel in a tracking bundle; its date part is limited to the last requested day.
  if ($trackingRows -gt 0 -and $DateTo) { $plans += [ordered]@{ kind = 'tracking'; menus = @('product_tracking'); dates = @($DateTo); rows = $trackingRows } }
  return $plans
}

function Invoke-Transfer([string] $From, $Plans, $Record) {
  $fromBase = if ($From -eq 'local') { $LocalApiBaseUrl } else { $NasApiBaseUrl }
  $fromToken = if ($From -eq 'local') { $LocalBearerToken } else { $NasBearerToken }
  $toBase = if ($From -eq 'local') { $NasApiBaseUrl } else { $LocalApiBaseUrl }
  $toToken = if ($From -eq 'local') { $NasBearerToken } else { $LocalBearerToken }
  $target = if ($From -eq 'local') { 'nas' } else { 'local' }
  foreach ($plan in $Plans) {
    $payload = [ordered]@{ menu_ids = @($plan.menus) }
    if ($plan.kind -eq 'selection') { $payload['selections'] = @($plan.selections) }
    elseif ($plan.kind -eq 'tracking') { $payload['selections'] = @(); $payload['target_dates'] = @($plan.dates) }
    $export = Export-Bundle $From $fromBase $fromToken $payload
    $script:lastBundle = @{ path = $export.path; direction = $From }
    $import = Import-Bundle $toBase $toToken $export.path
    $applied = Add-ImportResult $target $import
    Remove-Bundle $export.path
    $script:lastBundle = $null
    if ($plan.kind -eq 'plain') {
      $plan.rows = [int64]0
      foreach ($table in @($import['imported_tables'])) { if ($table -is [hashtable]) { $plan.rows += [int64]($table['source_row_count'] ?? $table['row_count'] ?? 0) } }
    }
    $Record.sent_rows += [int64]$plan.rows
    $Record.applied_rows += $applied.applied
    $Record.bundles += 1
    $Record.bytes += $export.bytes
    $totals = $state['totals']
    $totals.sent_rows += [int64]$plan.rows
    $totals.applied_rows += $applied.applied
    $totals.inserted += $applied.inserted
    $totals.updated += $applied.updated
    $totals.deleted += $applied.deleted
    $totals.bundles += 1
    $totals.bytes += $export.bytes
    if ([int64]$plan.rows -gt $totals.max_bundle_rows) { $totals.max_bundle_rows = [int64]$plan.rows }
    if ($export.bytes -gt $totals.max_bundle_bytes) { $totals.max_bundle_bytes = $export.bytes }
    Save-Progress
  }
}

# ---------- run ----------

$script:lastBundle = $null
$localSummaryBase = @{ menu_ids = @($resolvedMenuIds) }
$exitCode = 0
try {
  $state['current_step'] = 'checking'
  Save-Progress
  # The probe reads the undated tables once; a one-day range keeps the dated part cheap (it is discarded).
  $probeDay = if ($DateTo) { $DateTo } else { $null }
  $probeBody = @{ menu_ids = @($resolvedMenuIds); date_from = $probeDay; date_to = $probeDay; include_undated = $true }
  $probeLocal = Invoke-ApiJson $LocalApiBaseUrl $LocalBearerToken '/menu-sync/summary' $probeBody
  $probeNas = Invoke-ApiJson $NasApiBaseUrl $NasBearerToken '/menu-sync/summary' $probeBody
  $localMenus = (ConvertTo-SummaryIndex $probeLocal).menus
  $nasMenus = (ConvertTo-SummaryIndex $probeNas).menus

  $plainMenus = @($resolvedMenuIds | Where-Object { -not [bool]$localMenus[$_]['diffable'] })
  $datedMenus = @($resolvedMenuIds | Where-Object { [bool]$localMenus[$_]['diffable'] -and [bool]$localMenus[$_]['date_scoped'] })
  $diffMenus = @($resolvedMenuIds | Where-Object { [bool]$localMenus[$_]['diffable'] })
  if ($datedMenus.Count -gt 0 -and (-not $DateFrom -or -not $DateTo)) { throw 'date_scope_required' }

  # Undated slices run once for the whole job: non-date menus and the tables without a date column.
  $state['current_step'] = 'undated'
  $state['undated']['status'] = 'running'
  Save-Progress
  $undated = $state['undated']
  foreach ($menuId in $plainMenus) {
    if ([bool]$nasMenus[$menuId]['import_protected']) {
      $undated.notes += "${menuId}:local_to_nas_skipped_nas_protected"
    } else {
      Invoke-Transfer 'local' @([ordered]@{ kind = 'plain'; menus = @($menuId); rows = 0 }) $undated
    }
    if ([bool]$localMenus[$menuId]['import_protected']) {
      $undated.notes += "${menuId}:nas_to_local_skipped_local_protected"
    } else {
      Invoke-Transfer 'nas' @([ordered]@{ kind = 'plain'; menus = @($menuId); rows = 0 }) $undated
    }
  }
  if ($diffMenus.Count -gt 0) {
    $undatedLocal = Get-UndatedIndex $probeLocal
    $undatedNas = Get-UndatedIndex $probeNas
    $plans = @(New-UndatedPlans $undatedLocal $undatedNas)
    Invoke-Transfer 'local' $plans $undated
    if ($plans.Count -gt 0) { $undatedNas = Get-UndatedIndex (Invoke-ApiJson $NasApiBaseUrl $NasBearerToken '/menu-sync/summary' $probeBody) }
    Invoke-Transfer 'nas' @(New-UndatedPlans $undatedNas $undatedLocal) $undated
  }
  $undated['status'] = if ($undated.bundles -gt 0) { 'done' } else { 'no_diff' }
  Save-Progress

  # Dated menus: windows of at most WindowDays days, start and end inclusive, processed in order.
  $windows = @()
  if ($datedMenus.Count -gt 0) {
    $cursor = [DateTime]::ParseExact($DateFrom, 'yyyy-MM-dd', $null)
    $last = [DateTime]::ParseExact($DateTo, 'yyyy-MM-dd', $null)
    if ($last -lt $cursor) { throw 'invalid_date_range' }
    while ($cursor -le $last) {
      $end = $cursor.AddDays($WindowDays - 1)
      if ($end -gt $last) { $end = $last }
      $windows += [ordered]@{ index = $windows.Count + 1; date_from = $cursor.ToString('yyyy-MM-dd'); date_to = $end.ToString('yyyy-MM-dd'); status = 'pending'; compared_rows = 0; skipped_rows = 0; sent_rows = 0; applied_rows = 0; bundles = 0; bytes = 0; policy_conflicts = 0; remaining_units = 0; seconds = 0 }
      $cursor = $end.AddDays(1)
    }
  }
  $state['windows'] = $windows
  $state['window_count'] = $windows.Count
  Save-Progress

  foreach ($window in $windows) {
    $state['current_window'] = $window.index
    $state['current_step'] = 'window'
    $window.status = 'comparing'
    Save-Progress
    $windowStarted = [DateTime]::UtcNow
    $summaryBody = @{ menu_ids = @($datedMenus); date_from = $window.date_from; date_to = $window.date_to; include_undated = $false }
    $local = ConvertTo-SummaryIndex (Invoke-ApiJson $LocalApiBaseUrl $LocalBearerToken '/menu-sync/summary' $summaryBody)
    $nas = ConvertTo-SummaryIndex (Invoke-ApiJson $NasApiBaseUrl $NasBearerToken '/menu-sync/summary' $summaryBody)
    $window.compared_rows = (Get-RowTotal $local) + (Get-RowTotal $nas)

    $toNas = Get-SendPlan $local $nas
    if ($toNas.units.Count -gt 0) {
      $window.status = 'sending_to_nas'
      Save-Progress
      Invoke-Transfer 'local' @(New-BundlePlans $toNas.units) $window
      $nas = ConvertTo-SummaryIndex (Invoke-ApiJson $NasApiBaseUrl $NasBearerToken '/menu-sync/summary' $summaryBody)
    }
    $toLocal = Get-SendPlan $nas $local
    if ($toLocal.units.Count -gt 0) {
      $window.status = 'sending_to_local'
      Save-Progress
      Invoke-Transfer 'nas' @(New-BundlePlans $toLocal.units) $window
      $local = ConvertTo-SummaryIndex (Invoke-ApiJson $LocalApiBaseUrl $LocalBearerToken '/menu-sync/summary' $summaryBody)
    }
    if ($window.bundles -gt 0) {
      $window.status = 'verifying'
      Save-Progress
      $check = Get-RemainingCount $local $nas
      $window.remaining_units = $check.remaining
      $window.policy_conflicts = $check.conflicts
      $window.status = if ($check.remaining -eq 0) { 'done' } else { 'done_with_remaining' }
    } else {
      $window.policy_conflicts = [Math]::Max($toNas.conflicts, $toLocal.conflicts)
      $window.status = 'no_diff'
    }
    $window.skipped_rows = [Math]::Max([int64]0, [int64]$window.compared_rows - [int64]$window.sent_rows)
    $window.seconds = [Math]::Round(([DateTime]::UtcNow - $windowStarted).TotalSeconds, 1)
    $totals = $state['totals']
    $totals.compared_rows += [int64]$window.compared_rows
    $totals.skipped_rows += [int64]$window.skipped_rows
    $totals.policy_conflicts += [int64]$window.policy_conflicts
    $totals.remaining_units += [int64]$window.remaining_units
    Save-Progress
  }
  $state['status'] = 'completed'
  $state['current_step'] = 'done'
} catch {
  $exitCode = 1
  $state['ok'] = $false
  $state['status'] = 'failed'
  $state['error'] = [string]$_.Exception.Message
  $state['failed_step'] = [string]$state['current_step']
  foreach ($window in @($state['windows'])) {
    if ($window.index -eq $state['current_window'] -and $window.status -notin @('done', 'done_with_remaining', 'no_diff')) { $window.status = 'failed' }
  }
  if ($state['current_step'] -eq 'undated') { $state['undated']['status'] = 'failed' }
  if ($null -ne $script:lastBundle) {
    if ($script:lastBundle.direction -eq 'local') { $state['local_to_nas_bundlePath'] = $script:lastBundle.path } else { $state['nas_to_local_bundlePath'] = $script:lastBundle.path }
  }
} finally {
  $http.Dispose()
}

$tablesFor = { param($target) @($aggregates[$target].Values | ForEach-Object { $_ }) }
$state['nas_import_response'] = [ordered]@{ imported_tables = (& $tablesFor 'nas'); counts = $aggregateCounts['nas'] }
$state['local_import_response'] = [ordered]@{ imported_tables = (& $tablesFor 'local'); counts = $aggregateCounts['local'] }
$state['imported_tables'] = @((& $tablesFor 'nas') + (& $tablesFor 'local'))
$state['target_dates'] = @($resolvedTargetDates)
Save-Progress
Write-Info ("Done: status={0}" -f $state['status'])
ConvertTo-ResultJson $state
exit $exitCode
