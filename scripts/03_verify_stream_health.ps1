<#
.SYNOPSIS
    阶段 5：主机端五项定量验收脚本（服务状态、2s 网卡流量路线验真、内核路由 0 VPN 流量证明、Apollo 刷新率 1:1 核对、防火墙安全审计）。
.EXAMPLE
    .\03_verify_stream_health.ps1 -ClientPublicIPv6 "<CLIENT_IPV6>" -ClientPublicIPv4 "<CLIENT_IPV4>"
#>
param(
    [string]$WgInterface = "wg_v6",
    [string]$EtInterface = "easytier0",
    [string]$WgClientVirtualIP = "10.126.127.2",
    [string]$EtClientVirtualIP = "10.126.126.2",
    [string]$ClientPublicIPv6 = "",
    [string]$ClientPublicIPv4 = ""
)

Write-Host "=== 1. Core Services & StreamSync Task ===" -ForegroundColor Cyan
Get-Service ApolloService, "WireGuardTunnel`$$WgInterface", easytier -ErrorAction SilentlyContinue |
    Select-Object Name, Status, StartType |
    Format-Table -AutoSize
Get-ScheduledTask -TaskName "StreamSyncHost" -ErrorAction SilentlyContinue |
    Select-Object TaskName, State |
    Format-Table -AutoSize

Write-Host "=== 2. Active Windows Screens ===" -ForegroundColor Cyan
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Screen]::AllScreens |
    Select-Object DeviceName, Primary, Bounds |
    Format-Table -AutoSize

Write-Host "=== 3. Live 2s Interface Traffic Delta (Video on $WgInterface; Control-only on $EtInterface) ===" -ForegroundColor Cyan
$s1 = Get-NetAdapterStatistics -Name $WgInterface, $EtInterface -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
$s2 = Get-NetAdapterStatistics -Name $WgInterface, $EtInterface -ErrorAction SilentlyContinue
foreach ($name in @($WgInterface, $EtInterface)) {
    $a = $s1 | Where-Object Name -eq $name
    $b = $s2 | Where-Object Name -eq $name
    if ($a -and $b) {
        $txKB = ($b.SentBytes - $a.SentBytes) / 1KB
        $txMbps = (($b.SentBytes - $a.SentBytes) * 8.0) / (2.0 * 1e6)
        $rxKB = ($b.ReceivedBytes - $a.ReceivedBytes) / 1KB
        Write-Host ("{0,-12} Sent={1:N1} KB ({2:N2} Mbps) | Recv={3:N1} KB" -f $name, $txKB, $txMbps, $rxKB)
    }
}

Write-Host "=== 4. Kernel Route Check (Verify 0% Clash Mihomo Traffic) ===" -ForegroundColor Cyan
$ips = @($WgClientVirtualIP, $EtClientVirtualIP)
if ($ClientPublicIPv6) { $ips += $ClientPublicIPv6 }
if ($ClientPublicIPv4) { $ips += $ClientPublicIPv4 }
foreach ($ip in $ips) {
    $r = Find-NetRoute -RemoteIPAddress $ip -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($r) {
        Write-Host ("{0,-40} -> Interface: {1} ({2})" -f $ip, $r.InterfaceAlias, $r.IPAddress)
    }
}

Write-Host "=== 5. Apollo Refresh Rate & Capture Audit (sunshine.log) ===" -ForegroundColor Cyan
$log = "C:\Program Files\Apollo\config\sunshine.log"
if (Test-Path $log) {
    Select-String -Path $log -Pattern 'Capture size|Offset|Virtual Desktop|Display refresh rate|Requested frame rate|Creating encoder|NvEnc:' |
        Select-Object -Last 10 |
        ForEach-Object { $_.Line }
}

Write-Host "=== 6. Apollo & StreamSync Inbound Firewall Scope Audit ===" -ForegroundColor Cyan
Get-NetFirewallRule -Direction Inbound -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -match 'Apollo|Sunshine|StreamSync' } |
    ForEach-Object {
        $af = Get-NetFirewallAddressFilter -AssociatedNetFirewallRule $_
        [PSCustomObject]@{ Name = $_.DisplayName; Action = $_.Action; Enabled = $_.Enabled; Remote = ($af.RemoteAddress -join ',') }
    } | Format-Table -AutoSize
