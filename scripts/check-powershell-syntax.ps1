param(
  [Parameter(Mandatory = $true, Position = 0, ValueFromRemainingArguments = $true)]
  [string[]] $Path
)

$ErrorActionPreference = "Stop"

$failed = 0
foreach ($item in $Path) {
  $resolved = (Resolve-Path -LiteralPath $item).ProviderPath
  $tokens = $null
  $errors = $null
  [void][System.Management.Automation.Language.Parser]::ParseFile($resolved, [ref] $tokens, [ref] $errors)
  if ($errors -and $errors.Count -gt 0) {
    $failed += 1
    Write-Host "[PowerShell syntax] FAIL $resolved" -ForegroundColor Red
    foreach ($err in $errors) {
      Write-Host ("  {0}:{1} {2}" -f $err.Extent.StartLineNumber, $err.Extent.StartColumnNumber, $err.Message) -ForegroundColor Red
    }
  } else {
    Write-Host "[PowerShell syntax] OK   $resolved" -ForegroundColor Green
  }
}

if ($failed -gt 0) {
  throw "PowerShell syntax check failed for $failed file(s)."
}
