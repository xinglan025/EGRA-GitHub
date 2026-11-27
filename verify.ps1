[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -lt 7) { throw 'Use PowerShell 7 to run this script.' }
$demoPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $demoPython)) { throw 'Run start.ps1 to install the dependencies first.' }
Push-Location -LiteralPath $PSScriptRoot
try {
    foreach ($scriptName in @('start.ps1', 'stop.ps1')) {
        $parseTokens = $null
        $parseErrors = $null
        [System.Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot $scriptName), [ref]$parseTokens, [ref]$parseErrors) | Out-Null
        if ($parseErrors.Count -gt 0) { throw "Syntax error in ${scriptName}: $parseErrors" }
    }
    & $demoPython -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'Dependency consistency check failed.' }
    & $demoPython -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw 'One or more tests failed.' }
    Write-Output 'Script syntax, dependency check and automated tests passed. See docs/reviewer-guide.md.'
} finally { Pop-Location }
