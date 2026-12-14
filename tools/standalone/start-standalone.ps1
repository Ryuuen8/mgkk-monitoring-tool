# Start the standalone (single-PC, offline) MGKK server from the repo.
# Uses the project virtualenv, SQLite in .standalone-data, and the built UI.
$ErrorActionPreference = "Stop"

$repo = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$python = Join-Path $repo ".venv\Scripts\python.exe"
$webDist = Join-Path $repo "frontend\dist"

if (-not (Test-Path $python)) {
    throw "Python venv not found at $python. Run 'uv sync' first."
}
if (-not (Test-Path (Join-Path $webDist "index.html"))) {
    throw "Frontend build not found at $webDist. Run 'npm run build' in frontend first."
}

$env:APP_MODE = "standalone"
$env:PYTHONPATH = Join-Path $repo "backend"
$env:MGKK_DATA_DIR = Join-Path $repo ".standalone-data"
$env:WEB_DIST = $webDist
$env:PROFILES_DIR = Join-Path $repo "profiles"
$env:LOG_LEVEL = "INFO"

# Pick a free loopback port instead of a fixed one: avoids the Windows
# reserved ranges (5141-5240) and other apps on the student PC.
$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$listener.Start()
$port = $listener.LocalEndpoint.Port
$listener.Stop()

$url = "http://127.0.0.1:$port/"
Write-Host "MGKK standalone starting on $url" -ForegroundColor Cyan
Write-Host "Data directory: $env:MGKK_DATA_DIR" -ForegroundColor DarkGray

Start-Process $url

& $python -m uvicorn app.main:app --host 127.0.0.1 --port $port --app-dir $env:PYTHONPATH
