[CmdletBinding()]
param([int]$Port = 8766, [switch]$NoBrowser, [switch]$Check)
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion.Major -lt 7) { throw 'Use PowerShell 7 to run this script.' }
$demoRoot = $PSScriptRoot
$pythonExe = Join-Path $demoRoot '.venv\Scripts\python.exe'
$baseUrl = "http://127.0.0.1:$Port"
$healthUrl = "$baseUrl/api/health"

function Test-DemoHealth {
    try {
        $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
        return $health.application -eq 'egra-demo' -and $health.status -eq 'ok'
    } catch { return $false }
}

if ($Check) {
    if (Test-DemoHealth) { Write-Output "EGRA demo is running at $baseUrl"; exit 0 }
    throw 'EGRA demo is not running.'
}

if (Test-DemoHealth) {
    Write-Output "Connected to the running demo at $baseUrl"
    if (-not $NoBrowser) { Start-Process $baseUrl }
    exit 0
}

if (-not (Test-Path -LiteralPath $pythonExe)) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3.12 -m venv (Join-Path $demoRoot '.venv')
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))"
        if ($LASTEXITCODE -ne 0) { throw 'Create the virtual environment with Python 3.12.' }
        & python -m venv (Join-Path $demoRoot '.venv')
    } else { throw 'Python 3.12 is required and was not found.' }
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python 3.12 virtual environment.' }
}

& $pythonExe -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))"
if ($LASTEXITCODE -ne 0) { throw 'The existing .venv must use Python 3.12.' }

$marker = Join-Path $demoRoot '.venv\egra-dependencies.sha256'
$requirements = Join-Path $demoRoot 'requirements-lock.txt'
if (-not (Test-Path -LiteralPath $requirements)) { $requirements = Join-Path $demoRoot 'requirements.txt' }
$requirementsHash = (Get-FileHash -LiteralPath $requirements -Algorithm SHA256).Hash
if (-not (Test-Path -LiteralPath $marker) -or (Get-Content -LiteralPath $marker -Raw).Trim() -ne $requirementsHash) {
    Write-Output 'Installing pinned dependencies. The first setup needs internet access.'
    & $pythonExe -m pip install -r $requirements --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    Set-Content -LiteralPath $marker -Value $requirementsHash -Encoding ascii
}

$previousPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = Join-Path $demoRoot 'backend'
    if (-not (Test-Path -LiteralPath (Join-Path $demoRoot 'datasets\manifest.json'))) {
        Write-Output 'Generating synthetic demo data.'
        & $pythonExe -m egra_core.generate
        if ($LASTEXITCODE -ne 0) { throw 'Synthetic dataset generation failed.' }
    }
    $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($listener) { throw "Port $Port is already in use. Try -Port 8767." }
    $stdoutFile = Join-Path $demoRoot 'server.log'
    $stderrFile = Join-Path $demoRoot 'server-error.log'
    $server = Start-Process -FilePath $pythonExe -ArgumentList @('-m','uvicorn','egra_core.main:app','--host','127.0.0.1','--port',"$Port") -WorkingDirectory $demoRoot -WindowStyle Hidden -RedirectStandardOutput $stdoutFile -RedirectStandardError $stderrFile -PassThru
    Set-Content -LiteralPath (Join-Path $demoRoot 'server.pid') -Value $server.Id -Encoding ascii
    $healthy = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        if (Test-DemoHealth) { $healthy = $true; break }
        if ($server.HasExited) { break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $healthy) { throw "The service did not start. See $stderrFile." }
    Write-Output "EGRA demo started at $baseUrl"
    if (-not $NoBrowser) { Start-Process $baseUrl }
} finally { $env:PYTHONPATH = $previousPythonPath }
