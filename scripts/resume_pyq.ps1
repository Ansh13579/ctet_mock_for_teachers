[CmdletBinding()]
param([switch]$LocalOnly)

$ErrorActionPreference = 'Stop'
$workspaceRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$pythonPath = Join-Path $workspaceRoot 'venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'Set up the local application with start.ps1 before resuming the collection.'
}
Push-Location -LiteralPath $workspaceRoot
try {
    $collectArguments = @('scripts/collect_pyq.py', '--workers', '4')
    if ($LocalOnly) { $collectArguments += '--local-only' }
    & $pythonPath @collectArguments
    if ($LASTEXITCODE -ne 0) { throw 'Collection stopped. Saved files are retained; rerun this command to resume.' }
    & $pythonPath 'scripts/pyq_report.py'
    if ($LASTEXITCODE -ne 0) { throw 'Could not write the collection report.' }
    # Registers PDF references and reuses the existing NCERT/NIOS index. PYQs
    # and answer keys are never fed into unrestricted generation evidence.
    & $pythonPath 'scripts/index_library.py'
    if ($LASTEXITCODE -ne 0) { throw 'Could not update the local library.' }
    Write-Host 'PYQ collection updated. Restart the app and open Previous papers.'
    Write-Host 'See resources/09_pyq_dataset/MISSING_DOWNLOADS.csv for any inaccessible sources.'
}
finally { Pop-Location }
