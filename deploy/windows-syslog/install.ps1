# Registers a scheduled task that forwards Windows Event Log warnings and
# errors to the MGKK syslog receiver on this machine. Run from a normal
# PowerShell window; no elevation is needed because the task runs as you and
# only reads System/Application logs and sends outbound UDP.
#
#   powershell -ExecutionPolicy Bypass -File deploy\windows-syslog\install.ps1
#   powershell -ExecutionPolicy Bypass -File deploy\windows-syslog\install.ps1 -Remove
#
# The receiver's Compose stack publishes 127.0.0.1:5514, so the default target
# is loopback. Events are matched to the PC12 inventory entry by the syslog
# hostname (the receiver knows the device's SNMP system name, MGKKPC-01).

[CmdletBinding()]
param(
    [string]$Server = "127.0.0.1",
    [int]$Port = 5514,
    [int]$IntervalMinutes = 5,
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$taskName = "MGKK Windows Event Log Syslog"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed scheduled task '$taskName'."
    return
}

$scriptPath = Join-Path $PSScriptRoot "windows-eventlog-syslog.ps1"
if (-not (Test-Path -LiteralPath $scriptPath)) {
    throw "Forwarder script not found: $scriptPath"
}

$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass ' +
    "-File `"$scriptPath`" -Server $Server -Port $Port"

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments
$logon = New-ScheduledTaskTrigger -AtLogOn -User $identity
$repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
    -RepetitionDuration (New-TimeSpan -Days 3650)
$principal = New-ScheduledTaskPrincipal -UserId $identity `
    -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15)

Register-ScheduledTask -TaskName $taskName -Action $action `
    -Trigger @($logon, $repeat) -Principal $principal -Settings $settings `
    -Force | Out-Null

Start-ScheduledTask -TaskName $taskName

Write-Host "Registered '$taskName' as $identity."
Write-Host "Sending System/Application warnings and errors to ${Server}:${Port} every $IntervalMinutes minute(s)."
Write-Host "State and log: $env:LOCALAPPDATA\MGKK-Syslog"
