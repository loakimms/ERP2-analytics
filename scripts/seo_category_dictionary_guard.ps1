param(
  [ValidateSet('Snapshot', 'AssertAfter', 'ExportBaseline')]
  [string] $Mode = 'Snapshot',
  [string] $OutJson = '',
  [string] $BeforeJson = '',
  [string] $OutDir = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Get-RepoRoot {
  $sd = Split-Path -Parent $PSCommandPath
  return (Resolve-Path (Join-Path $sd '..')).Path
}

function Get-AnalyticsDbContainer {
  $names = @(& docker ps --format '{{.Names}}' | Where-Object { $_ -match '^analytics-(master-)?db$' })
  if ($names.Count -le 0) { throw 'HOLD_SEO_CATEGORY_DICTIONARY_DB_CONTAINER_NOT_FOUND' }
  return [string]$names[0]
}

function Get-DbVolumeName([string] $ContainerName) {
  $mounts = & docker inspect $ContainerName --format '{{json .Mounts}}' | ConvertFrom-Json
  $dbMount = @($mounts | Where-Object { [string]$_.Destination -eq '/var/lib/postgresql/data' } | Select-Object -First 1)
  if (-not $dbMount) { throw "HOLD_SEO_CATEGORY_DICTIONARY_DB_VOLUME_NOT_FOUND: $ContainerName" }
  return [string]$dbMount[0].Name
}

function Invoke-AnalyticsPsql([string] $Sql) {
  $db = Get-AnalyticsDbContainer
  return ($Sql | & docker exec -i $db psql -U analytics -d analytics -At 2>$null)
}

function Get-CategoryDictionaryState {
  $db = Get-AnalyticsDbContainer
  $volume = Get-DbVolumeName $db
  $sql = @'
with active as (
  select batch_id, source_filename, parsed_rows, uploaded_at, applied_at
  from seo_category_dictionary_upload_batch
  where is_active is true
  order by uploaded_at desc, batch_id desc
  limit 1
)
select 'active_batch_id|' || coalesce((select batch_id from active), '')
union all select 'active_filename|' || coalesce((select source_filename from active), '')
union all select 'active_parsed_rows|' || coalesce((select parsed_rows::text from active), '0')
union all select 'active_uploaded_at|' || coalesce((select uploaded_at::text from active), '')
union all select 'active_applied_at|' || coalesce((select applied_at::text from active), '')
union all select 'active_entry_count|' || coalesce((select count(*)::text from seo_category_dictionary_upload_entry where batch_id = (select batch_id from active)), '0')
union all select 'batch_count|' || count(*)::text from seo_category_dictionary_upload_batch
union all select 'upload_entry_count|' || count(*)::text from seo_category_dictionary_upload_entry
union all select 'legacy_entry_count|' || count(*)::text from seo_category_dictionary_entry;
'@
  $map = [ordered]@{
    checkedAt = (Get-Date).ToString('s')
    dbContainer = $db
    dbVolume = $volume
    activeBatchId = ''
    activeFilename = ''
    activeParsedRows = 0
    activeUploadedAt = ''
    activeAppliedAt = ''
    activeEntryCount = 0
    batchCount = 0
    uploadEntryCount = 0
    legacyEntryCount = 0
  }
  foreach ($line in (Invoke-AnalyticsPsql $sql)) {
    $parts = ([string]$line).Split('|', 2)
    if ($parts.Count -ne 2) { continue }
    switch ($parts[0]) {
      'active_batch_id' { $map.activeBatchId = $parts[1] }
      'active_filename' { $map.activeFilename = $parts[1] }
      'active_parsed_rows' { $map.activeParsedRows = [int]$parts[1] }
      'active_uploaded_at' { $map.activeUploadedAt = $parts[1] }
      'active_applied_at' { $map.activeAppliedAt = $parts[1] }
      'active_entry_count' { $map.activeEntryCount = [int]$parts[1] }
      'batch_count' { $map.batchCount = [int]$parts[1] }
      'upload_entry_count' { $map.uploadEntryCount = [int]$parts[1] }
      'legacy_entry_count' { $map.legacyEntryCount = [int]$parts[1] }
    }
  }
  return [pscustomobject]$map
}

function Write-StateJson($State, [string] $Path) {
  if (-not $Path) { $State | ConvertTo-Json -Depth 5 | Write-Host; return }
  $dir = Split-Path -Parent $Path
  if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
  $State | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $Path -Encoding UTF8
}

function Assert-AfterState([string] $BeforePath) {
  if (-not $BeforePath -or -not (Test-Path -LiteralPath $BeforePath)) { throw 'HOLD_SEO_CATEGORY_DICTIONARY_BEFORE_SNAPSHOT_MISSING' }
  $before = Get-Content -LiteralPath $BeforePath -Raw -Encoding UTF8 | ConvertFrom-Json
  $after = Get-CategoryDictionaryState
  if ([string]$before.dbVolume -and [string]$before.dbVolume -ne [string]$after.dbVolume) {
    throw ("HOLD_SEO_CATEGORY_DICTIONARY_DB_VOLUME_CHANGED: before={0} after={1}" -f $before.dbVolume, $after.dbVolume)
  }
  if ([int]$before.activeEntryCount -gt 0) {
    if ([int]$after.activeEntryCount -le 0) { throw 'HOLD_SEO_CATEGORY_DICTIONARY_EMPTY_AFTER_DEPLOY' }
    if ([string]$after.activeBatchId -eq '') { throw 'HOLD_SEO_CATEGORY_DICTIONARY_ACTIVE_BATCH_MISSING_AFTER_DEPLOY' }
    if ([int]$before.activeEntryCount -ne [int]$after.activeEntryCount) {
      throw ("HOLD_SEO_CATEGORY_DICTIONARY_COUNT_CHANGED_DURING_DEPLOY: before={0} after={1}" -f $before.activeEntryCount, $after.activeEntryCount)
    }
  }
  $after | ConvertTo-Json -Depth 5 | Write-Host
}

function Export-ActiveDictionary([string] $TargetDir) {
  $repoRoot = Get-RepoRoot
  if (-not $TargetDir) { $TargetDir = Join-Path $repoRoot 'backups\seo-category-dictionary' }
  New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
  $state = Get-CategoryDictionaryState
  if ([int]$state.activeEntryCount -le 0 -or -not [string]$state.activeBatchId) {
    throw 'HOLD_SEO_CATEGORY_DICTIONARY_EXPORT_EMPTY_ACTIVE_DICTIONARY'
  }
  $stamp = (Get-Date).ToString('yyyyMMdd_HHmmss')
  $shortBatch = ([string]$state.activeBatchId).Substring(0, [Math]::Min(8, ([string]$state.activeBatchId).Length))
  $csvPath = Join-Path $TargetDir ("seo_category_dictionary_active_{0}_{1}.csv" -f $stamp, $shortBatch)
  $metaPath = [IO.Path]::ChangeExtension($csvPath, '.json')
  $copySql = @"
copy (
  select e.category_id as id, e.category_path as path
  from seo_category_dictionary_upload_entry e
  where e.batch_id = '$($state.activeBatchId)'
  order by e.category_path asc, e.category_id asc
) to stdout with csv header
"@
  $db = Get-AnalyticsDbContainer
  & docker exec -i $db psql -U analytics -d analytics -c $copySql | Set-Content -LiteralPath $csvPath -Encoding UTF8
  $sha = (Get-FileHash -LiteralPath $csvPath -Algorithm SHA256).Hash.ToLowerInvariant()
  $meta = [ordered]@{
    exportedAt = (Get-Date).ToString('s')
    csvPath = $csvPath
    csvSha256 = $sha
    activeBatchId = $state.activeBatchId
    activeFilename = $state.activeFilename
    activeEntryCount = $state.activeEntryCount
    dbContainer = $state.dbContainer
    dbVolume = $state.dbVolume
    source = 'seo_category_dictionary_upload_entry'
  }
  $meta | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $metaPath -Encoding UTF8
  [pscustomobject]@{ csvPath = $csvPath; metaPath = $metaPath; csvSha256 = $sha; activeEntryCount = $state.activeEntryCount } |
    ConvertTo-Json -Depth 5 | Write-Host
}

switch ($Mode) {
  'Snapshot' { Write-StateJson (Get-CategoryDictionaryState) $OutJson }
  'AssertAfter' { Assert-AfterState $BeforeJson }
  'ExportBaseline' { Export-ActiveDictionary $OutDir }
}
