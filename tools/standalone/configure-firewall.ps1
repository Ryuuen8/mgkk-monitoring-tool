#Requires -RunAsAdministrator
[CmdletBinding()]
param(
    [switch]$Remove,
    [ValidateRange(1, 65535)]
    [int]$SyslogPort = 5514,
    [ValidateRange(1, 65535)]
    [int]$TrapPort = 162,
    [string[]]$RemoteAddress = @("LocalSubnet")
)

$rules = @(
    @{ Name = "MGKK-Monitor-Syslog-UDP"; Protocol = "UDP"; Port = $SyslogPort },
    @{ Name = "MGKK-Monitor-Syslog-TCP"; Protocol = "TCP"; Port = $SyslogPort },
    @{ Name = "MGKK-Monitor-SNMP-Traps"; Protocol = "UDP"; Port = $TrapPort }
)

foreach ($rule in $rules) {
    Get-NetFirewallRule -Name $rule.Name -ErrorAction SilentlyContinue |
        Remove-NetFirewallRule -ErrorAction Stop

    if (-not $Remove) {
        New-NetFirewallRule `
            -Name $rule.Name `
            -DisplayName "MGKK Monitor $($rule.Protocol) $($rule.Port)" `
            -Direction Inbound `
            -Action Allow `
            -Protocol $rule.Protocol `
            -LocalPort $rule.Port `
            -RemoteAddress $RemoteAddress `
            -Profile Domain,Private | Out-Null
    }
}

if ($Remove) {
    Write-Host "Removed MGKK Monitor firewall rules."
} else {
    Write-Host "Added MGKK Monitor listener rules for remote address: $($RemoteAddress -join ', ')."
}
