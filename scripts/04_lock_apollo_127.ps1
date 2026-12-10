<#
.SYNOPSIS
    主机端防漂移防火墙锁死脚本：
    1. 严格限制 Apollo 入站仅允许 WireGuard 虚拟网段 (10.126.127.0/24)，移除 LocalSubnet（防止隐式涵盖 easytier0）。
    2. 显式添加 Apollo-Block-126 拒绝规则，彻底杜绝 Moonlight 通过 mDNS 偷偷漂移回 20ms EasyTier 通道。
    3. 放行 StreamSync (TCP 51821) 在控制面 (126) 与数据面 (127) 双网段畅通。
#>
param(
    [string]$ApolloExe = "C:\Program Files\Apollo\sunshine.exe",
    [string]$WgSubnet = "10.126.127.0/24",
    [string]$EtSubnet = "10.126.126.0/24",
    [int]$StreamSyncPort = 51821
)

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    exit 0
}

Write-Host "=== 1. Locking Apollo Allow Rules strictly to $WgSubnet ONLY ===" -ForegroundColor Cyan
Get-NetFirewallRule -Direction Inbound -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -match 'Apollo|Sunshine' -and $_.DisplayName -ne 'Apollo-Block-126' } |
    ForEach-Object {
        Set-NetFirewallRule -Name $_.Name -RemoteAddress @($WgSubnet) -Action Allow -Enabled True -ErrorAction SilentlyContinue
        Write-Host "Locked: $($_.DisplayName) -> $WgSubnet"
    }

Write-Host "=== 2. Adding explicit Block rule for $EtSubnet -> Apollo ===" -ForegroundColor Cyan
Remove-NetFirewallRule -DisplayName "Apollo-Block-126" -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName "Apollo-Block-126" `
    -Direction Inbound -Action Block -Program $ApolloExe `
    -RemoteAddress @($EtSubnet) -Profile Any | Out-Null

Write-Host "=== 3. Allowing StreamSync (TCP $StreamSyncPort) on BOTH $EtSubnet and $WgSubnet ===" -ForegroundColor Cyan
Remove-NetFirewallRule -DisplayName "StreamSync-VLAN-TCP-$StreamSyncPort" -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName "StreamSync-VLAN-TCP-$StreamSyncPort" `
    -Direction Inbound -Action Allow -Protocol TCP -LocalPort $StreamSyncPort `
    -RemoteAddress @($EtSubnet, $WgSubnet) -Profile Any | Out-Null

Write-Host "=== 4. Firewall Audit ===" -ForegroundColor Cyan
Get-NetFirewallRule -Direction Inbound -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -match 'Apollo|Sunshine|StreamSync' } |
    ForEach-Object {
        $af = Get-NetFirewallAddressFilter -AssociatedNetFirewallRule $_
        [PSCustomObject]@{
            Name    = $_.DisplayName
            Action  = $_.Action
            Enabled = $_.Enabled
            Remote  = ($af.RemoteAddress -join ',')
        }
    } | Format-Table -AutoSize
