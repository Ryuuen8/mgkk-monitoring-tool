# Forwards Windows Event Log warnings and errors to the MGKK syslog receiver.
#
# Windows has no built-in syslog client. This script runs from a scheduled task,
# reads new System/Application events, formats them as RFC 5424 syslog, and
# sends them over UDP. Only events with level Critical (1), Error (2) or
# Warning (3) are forwarded, matching the receiver's default severity filter.
#
# Manual test (prints the syslog lines without sending them):
#   powershell -ExecutionPolicy Bypass -File windows-eventlog-syslog.ps1 -DryRun
#
# Install the scheduled task with install.ps1 instead of calling this directly.

[CmdletBinding()]
param(
    [string]$Server = "127.0.0.1",
    [int]$Port = 5514,
    [string[]]$LogName = @("System", "Application"),
    [int]$LookbackMinutes = 15,
    [int]$MaxEventsPerLog = 500,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

# Facility local0 (16). Severity: 2 critical, 3 error, 4 warning.
$Facility = 16
$SeverityByLevel = @{ 1 = 2; 2 = 3; 3 = 4 }

function Get-StatePath {
    $directory = Join-Path $env:LOCALAPPDATA "MGKK-Syslog"
    if (-not (Test-Path -LiteralPath $directory)) {
        New-Item -ItemType Directory -Path $directory -Force | Out-Null
    }
    return Join-Path $directory "state.json"
}

function Get-LogPath {
    $statePath = Get-StatePath
    return Join-Path (Split-Path -Parent $statePath) "forwarder.log"
}

function Write-Log {
    param([string]$Message)
    try {
        $path = Get-LogPath
        if ((Test-Path -LiteralPath $path) -and (Get-Item -LiteralPath $path).Length -gt 512KB) {
            Remove-Item -LiteralPath $path -Force
        }
        $stamp = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        Add-Content -LiteralPath $path -Value "$stamp $Message"
    } catch {
        # A log-write failure must not stop forwarding.
    }
}

function Get-LastRun {
    $statePath = Get-StatePath
    if (Test-Path -LiteralPath $statePath) {
        try {
            $state = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
            if ($state.last_run) {
                $parsed = [datetime]::Parse(
                    $state.last_run,
                    [Globalization.CultureInfo]::InvariantCulture,
                    [Globalization.DateTimeStyles]::RoundtripKind
                )
                if ($parsed.ToUniversalTime() -lt [datetime]::UtcNow) {
                    return $parsed.ToUniversalTime()
                }
            }
        } catch {
            Write-Log "Ignoring unreadable state file: $($_.Exception.Message)"
        }
    }
    return [datetime]::UtcNow.AddMinutes(-1 * $LookbackMinutes)
}

function Save-LastRun {
    param([datetime]$Timestamp)
    $statePath = Get-StatePath
    @{
        last_run = $Timestamp.ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    } | ConvertTo-Json | Set-Content -LiteralPath $statePath -Encoding UTF8
}

$hostname = [System.Net.Dns]::GetHostName()
$since = Get-LastRun
# Get-WinEvent treats FilterHashtable StartTime as local time even when the
# DateTime has Kind=Utc, so convert explicitly or the window shifts by the
# timezone offset and re-sends older events.
$sinceLocal = $since.ToLocalTime()
$startedAt = [datetime]::UtcNow
$sent = 0
$skipped = 0

if ($DryRun) {
    Write-Output "# Dry run: events since $($since.ToString('o')) on $hostname"
}

$client = New-Object System.Net.Sockets.UdpClient
try {
    foreach ($log in $LogName) {
        try {
            $events = Get-WinEvent -FilterHashtable @{
                LogName = $log
                StartTime = $sinceLocal
                Level = @(1, 2, 3)
            } -MaxEvents $MaxEventsPerLog -ErrorAction Stop
        } catch {
            if ($_.FullyQualifiedErrorId -match "NoMatchingEventsFound") {
                continue
            }
            Write-Log "Could not read ${log}: $($_.Exception.Message)"
            continue
        }

        foreach ($event in $events | Sort-Object TimeCreated) {
            $severity = $SeverityByLevel[[int]$event.Level]
            if ($null -eq $severity) {
                $skipped++
                continue
            }
            $prival = ($Facility * 8) + $severity
            $timestamp = $event.TimeCreated.ToUniversalTime().ToString(
                "yyyy-MM-ddTHH:mm:ssZ"
            )
            $detail = "$($event.Message)" -replace "\s+", " "
            $detail = $detail.Trim()
            if ($detail.Length -gt 4000) {
                $detail = $detail.Substring(0, 4000) + " ..."
            }
            $message = "[$log] EventID=$($event.Id) " +
                "Provider=$($event.ProviderName) " +
                "Level=$($event.LevelDisplayName): $detail"
            $line = "<$prival>1 $timestamp $hostname mgkk-eventlog - - - $message"
            if ($line.Length -gt 8000) {
                $line = $line.Substring(0, 8000)
            }

            if ($DryRun) {
                Write-Output $line
                continue
            }

            $bytes = [System.Text.Encoding]::UTF8.GetBytes($line)
            [void]$client.Send($bytes, $bytes.Length, $Server, $Port)
            $sent++
        }
    }
} finally {
    $client.Dispose()
}

if (-not $DryRun) {
    Save-LastRun -Timestamp $startedAt
    $summary = "Sent $sent event(s) to ${Server}:${Port} since " +
        "$($since.ToString('yyyy-MM-ddTHH:mm:ssZ')); skipped $skipped"
    Write-Log $summary
    Write-Output $summary
}
