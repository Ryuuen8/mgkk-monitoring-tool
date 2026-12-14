# Build the portable, offline MGKK Monitor bundle for Windows.
#
#   powershell -ExecutionPolicy Bypass -File tools\standalone\build-portable.ps1
#
# Options:
#   -OutDir <path>            where to assemble the bundle
#   -SkipFrontend             reuse frontend\dist instead of rebuilding
#   -DownloadPrometheus       also bundle prometheus.exe (adds ~120 MB, gives
#                             metric history charts)
#   -PythonVersion 3.13.15    which embeddable CPython to fetch from python.org
#
# The result is a self-contained folder: embedded Python, the FastAPI backend,
# the built UI, profiles, and a SQLite database created on first run. No Docker,
# no PostgreSQL, no Keycloak, no internet at run time.

param(
    [string]$OutDir = "dist-portable\MGKK-Monitor",
    [switch]$SkipFrontend,
    [switch]$DownloadPrometheus,
    [string]$PythonVersion = "3.13.15"
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$out = if ([System.IO.Path]::IsPathRooted($OutDir)) { $OutDir } else { Join-Path $repo $OutDir }
$cache = Join-Path $repo ".cache\portable-build"
$tools = Join-Path $repo "tools\standalone"

function Step($message) { Write-Host "==> $message" -ForegroundColor Cyan }

# --- 1. Frontend -----------------------------------------------------------
if (-not $SkipFrontend) {
    Step "Building the frontend (standalone auth mode)"
    Push-Location (Join-Path $repo "frontend")
    try {
        $env:VITE_AUTH_MODE = "standalone"
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "npm run build failed" }
    } finally {
        Pop-Location
    }
}
$webDist = Join-Path $repo "frontend\dist"
if (-not (Test-Path (Join-Path $webDist "index.html"))) {
    throw "Missing $webDist. Build the frontend first."
}

# --- 2. Layout -------------------------------------------------------------
Step "Preparing $out"
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Force -Path $out, "$out\data" | Out-Null

# --- 3. Embedded Python ----------------------------------------------------
$pythonDir = Join-Path $out "python"
$zipPath = Join-Path $cache "python-$PythonVersion-embed-amd64.zip"
if (-not (Test-Path $zipPath)) {
    Step "Downloading embedded CPython $PythonVersion"
    New-Item -ItemType Directory -Force -Path $cache | Out-Null
    $url = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
    Invoke-WebRequest -Uri $url -OutFile $zipPath
}
Step "Extracting embedded Python"
Expand-Archive -Path $zipPath -DestinationPath $pythonDir -Force

# The embeddable distribution disables site-packages; enable it.
$pth = Get-ChildItem -Path $pythonDir -Filter "python*._pth" | Select-Object -First 1
if (-not $pth) { throw "Could not find the ._pth file in $pythonDir" }
$lines = Get-Content $pth.FullName
$lines = $lines | ForEach-Object { if ($_ -eq "#import site") { "import site" } else { $_ } }
if ($lines -notcontains "Lib\site-packages") { $lines += "Lib\site-packages" }
Set-Content -Path $pth.FullName -Value $lines -Encoding ascii

$pythonExe = Join-Path $pythonDir "python.exe"

Step "Installing pip into the bundle"
$getPip = Join-Path $cache "get-pip.py"
if (-not (Test-Path $getPip)) {
    Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $getPip
}
& $pythonExe $getPip --no-warn-script-location --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { throw "get-pip.py failed" }

# --- 4. Dependencies -------------------------------------------------------
Step "Exporting pinned runtime requirements from uv.lock"
$requirements = Join-Path $cache "requirements-standalone.txt"
Push-Location $repo
try {
    uv export --no-dev --no-hashes --no-annotate --format requirements-txt -o $requirements
    if ($LASTEXITCODE -ne 0) { throw "uv export failed" }
} finally {
    Pop-Location
}

Step "Installing runtime dependencies (this takes a few minutes)"
& $pythonExe -m pip install --no-warn-script-location --disable-pip-version-check -r $requirements
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

# --- 5. Application files --------------------------------------------------
Step "Copying backend, profiles, and UI"
New-Item -ItemType Directory -Force -Path "$out\server" | Out-Null
robocopy (Join-Path $repo "backend\app") "$out\server\app" /E /XD "__pycache__" /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy backend failed ($LASTEXITCODE)" }

robocopy (Join-Path $repo "profiles") "$out\profiles" /E /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy profiles failed ($LASTEXITCODE)" }

robocopy $webDist "$out\web" /E /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy web failed ($LASTEXITCODE)" }

Copy-Item (Join-Path $tools "launcher.py") "$out\launcher.py"
Copy-Item (Join-Path $tools "configure-firewall.ps1") "$out\Configure Windows Firewall.ps1"

# --- 6. Optional Prometheus sidecar ---------------------------------------
if ($DownloadPrometheus) {
    Step "Bundling Prometheus (this adds ~120 MB)"
    $promoDir = Join-Path $out "prometheus"
    New-Item -ItemType Directory -Force -Path $promoDir | Out-Null
    $release = Invoke-RestMethod "https://api.github.com/repos/prometheus/prometheus/releases/latest"
    $asset = $release.assets | Where-Object { $_.name -match "windows-amd64\.zip$" } | Select-Object -First 1
    if (-not $asset) { throw "No Windows amd64 Prometheus asset in the latest release" }
    $promoZip = Join-Path $cache $asset.name
    if (-not (Test-Path $promoZip)) { Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $promoZip }
    $extract = Join-Path $cache "prometheus-extract"
    if (Test-Path $extract) { Remove-Item -Recurse -Force $extract }
    Expand-Archive -Path $promoZip -DestinationPath $extract -Force
    $inner = Get-ChildItem -Path $extract -Directory | Select-Object -First 1
    robocopy $inner.FullName $promoDir /E /NFL /NDL /NJH /NJS /NP | Out-Null
}

# --- 7. Entry points -------------------------------------------------------
$cmd = @"
@echo off
title MGKK Monitor - close this window to stop the server
cd /d "%~dp0"
"%~dp0python\python.exe" "%~dp0launcher.py"
echo.
echo MGKK Monitor stopped.
pause
"@
Set-Content -Path "$out\MGKK Monitor.cmd" -Value $cmd -Encoding ascii

$readme = @"
MGKK Monitoring Tool - portable (offline) build
===============================================

Start:    double-click "MGKK Monitor.cmd"
          The browser opens automatically on http://127.0.0.1:<random port>

Data:     .\data\mgkk.db           inventory, credentials, audit log
          .\data\credential.key    key required to decrypt saved credentials
          .\data\server.log        backend log (look here if something fails)
          .\data\launcher.log      startup log
          .\data\port.txt          port of the running instance

Reset:    close the app window, delete the .\data folder. A fresh database and
          the default "Local lab" site are created on the next start.

Backup:   keep the whole .\data folder together. Without credential.key, saved
          device credentials cannot be decrypted.

Move it:  copy the whole folder anywhere (USB stick, Desktop). No installer,
          no administrator rights, no internet connection required.

Notes:
  - The web app listens on 127.0.0.1 only; other machines cannot reach it.
  - Syslog listens on UDP+TCP 5514 and SNMP traps on UDP 162 on the PC's
    network interfaces. Devices need a route to the PC's LAN/GNS3 adapter IP.
  - To accept messages through Windows Firewall, right-click
    "Configure Windows Firewall.ps1" and run it as Administrator. It opens
    only these listener ports to the local subnet. Use -Remove to undo.
  - All syslog severities (0-7) are retained; recognized events appear as
    local alerts. Device reachability changes also appear in the Alert Center.
  - Trap community defaults to MGKK-LAB-TRAP (separate from the SNMP polling
    community). The environment variables MGKK_SYSLOG_PORT, MGKK_TRAP_PORT,
    and MGKK_TRAP_COMMUNITY can override listener settings before launch.
  - Metric history charts need the bundled Prometheus sidecar. Without it the
    inventory, polling, and status views still work; charts show no history.

Cisco IOS example (replace <PC_IP> with the PC address reachable from the
router; do not use 127.0.0.1):
  logging host <PC_IP> transport udp port 5514
  logging trap debugging
  snmp-server host <PC_IP> traps version 2c MGKK-LAB-TRAP udp-port 162
  snmp-server enable traps
"@
Set-Content -Path "$out\README.txt" -Value $readme -Encoding utf8

# --- 8. Summary ------------------------------------------------------------
$sizeMb = [math]::Round(((Get-ChildItem -Recurse -File $out | Measure-Object -Property Length -Sum).Sum / 1MB), 1)
Step "Done: $out ($sizeMb MB)"
Write-Host 'Double-click "MGKK Monitor.cmd" to start it.' -ForegroundColor Green
