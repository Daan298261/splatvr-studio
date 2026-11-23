# Single verification command (Windows PowerShell 5.1+). Exits non-zero if any mandatory gate fails.
# .\scripts\verify.ps1 -Clean  -> recreate the virtualenv first (clean-install check).
param([switch]$Clean, [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
$py = 'python'
if ((Test-Path 'pyproject.toml') -and -not $env:VIRTUAL_ENV) {
    if ($Clean -and (Test-Path '.venv')) { Remove-Item '.venv' -Recurse -Force }
    if (-not (Test-Path '.venv\Scripts\python.exe')) { & python -m venv .venv; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } }
    $py = '.venv\Scripts\python.exe'
}
& $py 'scripts\quality\es_verify.py' @Rest
exit $LASTEXITCODE
