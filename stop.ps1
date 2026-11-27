#requires -Version 7
[CmdletBinding()]
param([ValidateRange(1,65535)][int]$Port)
$ErrorActionPreference = 'Stop'
$pidName = if ($PSBoundParameters.ContainsKey('Port')) { "server-$Port.pid" } else { 'server.pid' }
$pidPath = Join-Path $PSScriptRoot $pidName
if (-not (Test-Path -LiteralPath $pidPath)) { Write-Output 'No local demo process is recorded.'; return }
$demoProcessId = [int](Get-Content -LiteralPath $pidPath -Raw).Trim()
$process = Get-CimInstance Win32_Process -Filter "ProcessId = $demoProcessId"
if (-not $process) { Write-Output 'The recorded demo has exited.'; return }
$expectedExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if ($process.ExecutablePath -ne $expectedExe -or $process.CommandLine -notmatch '\s-m\s+uvicorn\s+egra_core\.main:app(?:\s|$)' -or
    ($Port -and $process.CommandLine -notmatch "\s--port\s+$Port(?:\s|$)")) {
    throw 'The recorded process does not match this EGRA service.'
}
# On Windows a venv launcher may have a separate Python worker.
$owned = Get-Process -Id $demoProcessId
try { $owned.Kill($true); $owned.WaitForExit(5000) | Out-Null } finally { $owned.Dispose() }
Write-Output 'EGRA demo stopped.'
