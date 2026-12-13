#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Install the MGKK host temperature exporter as a logon task.

.DESCRIPTION
    Registers a scheduled task that starts lhm_exporter.py for the current user
    and opens the exporter port to the Docker Desktop / WSL subnets only.
    LibreHardwareMonitor must still be running elevated with its web server
    enabled (Options > Remote Web Server > Run); this script only starts the
    exporter that reads http://127.0.0.1:8085/data.json.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\host-metrics\install.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\host-metrics\install.ps1 -Remove
#>
[CmdletBinding()]
param(
    [string]$Python,
    [int]$Port = 9877,
    [string]$LhmUrl = 'http://127.0.0.1:8085',
    [string]$TaskName = 'MGKK Host Temperature Exporter',
    [string]$FirewallRule = 'MGKK host temperature exporter',
    [string]$LhmFirewallRule = 'MGKK block LibreHardwareMonitor web server',
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'

# $PSScriptRoot can be empty while param() defaults are evaluated on some
# PowerShell hosts, so resolve paths after parsing instead.
$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Python) {
    $Python = Join-Path $scriptRoot '..\..\.venv\Scripts\python.exe'
}

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator
    )
}

if (-not (Test-Administrator)) {
    throw 'Run this script from an elevated PowerShell window.'
}

if ($Remove) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Removed scheduled task '$TaskName'."
    }
    if (Get-NetFirewallRule -DisplayName $FirewallRule -ErrorAction SilentlyContinue) {
        Remove-NetFirewallRule -DisplayName $FirewallRule
        Write-Host "Removed firewall rule '$FirewallRule'."
    }
    if (Get-NetFirewallRule -DisplayName $LhmFirewallRule -ErrorAction SilentlyContinue) {
        Remove-NetFirewallRule -DisplayName $LhmFirewallRule
        Write-Host "Removed firewall rule '$LhmFirewallRule'."
    }
    return
}

if (-not (Test-Path $Python)) {
    throw "Python not found at $Python. Run 'uv sync' in the repo root first."
}
$pythonPath = (Resolve-Path $Python).Path
$exporterPath = (Resolve-Path (Join-Path $scriptRoot 'lhm_exporter.py')).Path
$repoRoot = (Resolve-Path (Join-Path $scriptRoot '..\..')).Path

if (-not (Get-Process -Name 'LibreHardwareMonitor' -ErrorAction SilentlyContinue)) {
    Write-Warning @'
LibreHardwareMonitor is not running. Start it as administrator before the
exporter can read sensors. See docs/host-metrics.md.
'@
}

$lhmReady = $false
try {
    $lhmResponse = Invoke-WebRequest -UseBasicParsing "$LhmUrl/data.json" -TimeoutSec 5
    $lhmReady = $lhmResponse.StatusCode -eq 200
} catch {
    $lhmReady = $false
}
if (-not $lhmReady) {
    Write-Warning @'
LibreHardwareMonitor's web server is not answering. In the LibreHardwareMonitor
window open Options > Remote Web Server and tick "Run" (the default port is
8085). The exporter cannot read sensors until the web server is enabled.
'@
}

# UAC can elevate into a separate administrator account, so $env:USERNAME is not
# necessarily the user who owns this checkout. Register the task for the signed-in
# desktop user instead; otherwise the interactive task can never start.
$desktopUser = (Get-CimInstance Win32_ComputerSystem -Property UserName).UserName
if (-not $desktopUser) {
    $desktopUser = "$env:USERDOMAIN\$env:USERNAME"
}

$action = New-ScheduledTaskAction -Execute $pythonPath `
    -Argument "`"$exporterPath`" --url `"$LhmUrl`" --bind 0.0.0.0 --port $Port" `
    -WorkingDirectory $repoRoot
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $desktopUser
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal `
    -UserId $desktopUser `
    -LogonType Interactive `
    -RunLevel Limited

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Force | Out-Null
Write-Host "Registered scheduled task '$TaskName' for $desktopUser."

# Docker Desktop reaches the host through its WSL/Hyper-V gateway, which is in
# one of these private ranges on current releases.
$dockerSources = @('172.16.0.0/12', '192.168.0.0/16')
if (-not (Get-NetFirewallRule -DisplayName $FirewallRule -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $FirewallRule `
        -Direction Inbound `
        -Protocol TCP `
        -LocalPort $Port `
        -Action Allow `
        -RemoteAddress $dockerSources `
        -Profile Any | Out-Null
    Write-Host "Allowed TCP $Port from $($dockerSources -join ', ')."
}

# The exporter only needs the loopback interface. LibreHardwareMonitor's web
# server has no authentication by default and listens on all interfaces, so
# block LAN access while leaving loopback traffic (not firewalled) working.
$lhmPort = ([uri]$LhmUrl).Port
if ($lhmPort -le 0) {
    $lhmPort = 8085
}
if (-not (Get-NetFirewallRule -DisplayName $LhmFirewallRule -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $LhmFirewallRule `
        -Direction Inbound `
        -Protocol TCP `
        -LocalPort $lhmPort `
        -Action Block `
        -Profile Any | Out-Null
    Write-Host "Blocked inbound TCP $lhmPort (LibreHardwareMonitor UI) from the LAN."
}

Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 3

try {
    $metrics = (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$Port/metrics").Content
    $cpu = $metrics -split "`n" |
        Where-Object { $_ -like 'host_cpu_temperature_celsius*' } |
        Select-Object -First 1
    if ($cpu) {
        Write-Host "Exporter is serving: $($cpu.Trim())"
    } else {
        Write-Warning @'
The exporter is running but reported no CPU temperature yet. Check that
LibreHardwareMonitor runs as administrator and that Options > Remote Web Server
> Run is ticked, then inspect the exporter log.
'@
    }
} catch {
    throw "Exporter did not answer on http://127.0.0.1:$Port/metrics: $_"
}

Write-Host @'

Next steps:
  1. Restart Prometheus so it picks up the new scrape job:
       docker compose up -d prometheus
  2. Open Grafana > Dashboards > MGKK Monitoring > Host Health.
'@
