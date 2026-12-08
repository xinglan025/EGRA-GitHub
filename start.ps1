#requires -Version 7
[CmdletBinding()]
param([ValidateRange(1,65535)][int]$Port = 8766, [switch]$NoBrowser, [switch]$Check)
$ErrorActionPreference = 'Stop'
$demoRoot = $PSScriptRoot
$pythonExe = Join-Path $demoRoot '.venv\Scripts\python.exe'
$baseUrl = "http://127.0.0.1:$Port"
$localModel = Join-Path $demoRoot 'frontend\assets\models\knee-brace-cad.glb'
$edition = if (Test-Path -LiteralPath $localModel) { 'local-cad' } else { 'public-synthetic' }
$agentMode = ($env:EGRA_AGENT_MODE ?? 'offline').Trim().ToLowerInvariant()
$agentModel = ($env:EGRA_AGENT_MODEL ?? '').Trim()
switch ($agentMode) {
    'offline' { $agentModel = '' }
    'deepseek' { if (-not $agentModel) { $agentModel = 'deepseek-v4-pro' } }
    'glm' { if (-not $agentModel) { $agentModel = 'glm-5.3' } }
    'codex-cli' { if (-not $agentModel) { $agentModel = 'gpt-6.2-sol' } }
    default { throw 'EGRA_AGENT_MODE must be offline, deepseek, glm or codex-cli.' }
}

function Test-DemoHealth {
    try {
        $health = Invoke-RestMethod -Uri "$baseUrl/api/health" -TimeoutSec 2
        return $health.application -eq 'egra-demo' -and $health.status -eq 'ok' -and $health.distribution -eq $edition -and
            $health.agent_mode -ceq $agentMode -and ([string]$health.agent_model) -ceq $agentModel
    } catch { return $false }
}

if (Test-DemoHealth) {
    Write-Output "EGRA $edition is running at $baseUrl"
    if (-not ($Check -or $NoBrowser)) { Start-Process $baseUrl }
    return
}
if ($Check) { throw "No matching EGRA $edition service for agent '$agentMode $agentModel' at $baseUrl" }
$listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
if ($Port -in $listeners.Port) { throw "Port $Port is in use. Choose another -Port for $edition with agent '$agentMode $agentModel'." }

if (-not (Test-Path -LiteralPath $pythonExe)) {
    $bundled = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
    $interpreters = @(
        @{ Name = 'py'; Args = @('-3.12') }
        @{ Name = $bundled; Args = @() }
        @{ Name = 'python'; Args = @() }
    )
    foreach ($candidate in $interpreters) {
        $exe = Get-Command $candidate.Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $exe) { continue }
        $pythonArgs = $candidate.Args
        & $exe.Source @pythonArgs -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))' 2>$null
        if ($LASTEXITCODE -ne 0) { continue }
        & $exe.Source @pythonArgs -m venv (Join-Path $demoRoot '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 could not create the virtual environment.' }
        break
    }
}
if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Install Python 3.12 to run EGRA.' }
& $pythonExe -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'
if ($LASTEXITCODE -ne 0) { throw 'The existing .venv must use Python 3.12.' }

$marker = Join-Path $demoRoot '.venv\egra-dependencies.sha256'
$requirements = Join-Path $demoRoot 'requirements-lock.txt'
if (-not (Test-Path -LiteralPath $requirements)) { $requirements = Join-Path $demoRoot 'requirements.txt' }
$requirementsHash = (Get-FileHash -LiteralPath $requirements).Hash
if (-not (Test-Path -LiteralPath $marker) -or (Get-Content -LiteralPath $marker -Raw).Trim() -ne $requirementsHash) {
    & $pythonExe -m pip install -r $requirements --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    Set-Content -LiteralPath $marker -Value $requirementsHash -Encoding ascii
}

# The API lifespan initializes exactly the configured dataset and database.
$logBase = if ($Port -eq 8766) { 'server' } else { "server-$Port" }
$log = Join-Path $demoRoot "$logBase.log"
$errorLog = Join-Path $demoRoot "$logBase-error.log"
$previousPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = Join-Path $demoRoot 'backend'
    # Inherit only the worker's log handles and null stdin. Captured output from
    # this launcher must reach EOF while Uvicorn continues to serve requests.
    $spawnWorker = @'
import subprocess
import sys

root, stdout_path, stderr_path, port = sys.argv[1:]
command = [sys.executable, '-m', 'uvicorn', 'egra_core.main:app', '--host', '127.0.0.1', '--port', port]
with open(stdout_path, 'wb') as stdout, open(stderr_path, 'wb') as stderr:
    worker = subprocess.Popen(command, cwd=root, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                              close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
print(worker.pid)
'@
    $workerId = & $pythonExe -c $spawnWorker $demoRoot $log $errorLog "$Port"
    if ($LASTEXITCODE -ne 0) { throw "Could not launch EGRA. See $errorLog" }
    $server = Get-Process -Id ([int]$workerId) -ErrorAction SilentlyContinue
    if (-not $server) { throw "EGRA exited during startup. See $errorLog" }
} finally { $env:PYTHONPATH = $previousPythonPath }
try {
    for ($attempt = 0; $attempt -lt 90; $attempt++) {
        if ($server.HasExited) { throw "EGRA exited during startup. See $errorLog" }
        if (Test-DemoHealth) {
            Set-Content -LiteralPath (Join-Path $demoRoot "server-$Port.pid") -Value $server.Id -Encoding ascii
            Set-Content -LiteralPath (Join-Path $demoRoot 'server.pid') -Value $server.Id -Encoding ascii
            Write-Output "Started EGRA $edition at $baseUrl"
            if (-not $NoBrowser) { Start-Process $baseUrl }
            return
        }
        Start-Sleep -Milliseconds 500
    }
    throw "EGRA did not become ready. See $errorLog"
} catch {
    if (-not $server.HasExited) { $server.Kill($true) }
    throw
} finally { $server.Dispose() }
