[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$pidPath = Join-Path $PSScriptRoot 'server.pid'
if (-not (Test-Path -LiteralPath $pidPath)) { Write-Output 'No local demo process is recorded.'; exit 0 }
$demoProcessId = [int](Get-Content -LiteralPath $pidPath -Raw).Trim()
$demoProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $demoProcessId" -ErrorAction SilentlyContinue
$expectedExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if ($demoProcess -and $demoProcess.ExecutablePath -eq $expectedExe -and $demoProcess.CommandLine -match 'egra_core\.main:app') {
    Stop-Process -Id $demoProcessId
    Write-Output 'EGRA demo stopped.'
} elseif ($demoProcess) { throw 'The recorded process is unrelated to the demo.' }
else { Write-Output 'EGRA demo has already exited.' }
