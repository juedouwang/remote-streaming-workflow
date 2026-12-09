<#
.SYNOPSIS
    阶段 0：只读硬件与网络体检脚本（主机端与客户端通用，不修改任何系统设置）。
#>

Write-Host "=== 1. GPU & Current Displays ===" -ForegroundColor Cyan
Get-CimInstance Win32_VideoController |
    Select-Object Name, CurrentHorizontalResolution, CurrentVerticalResolution, CurrentRefreshRate, Status |
    Format-Table -AutoSize

Write-Host "=== 2. Network Adapters (Up) ===" -ForegroundColor Cyan
Get-NetAdapter | Where-Object { $_.Status -eq 'Up' } |
    Select-Object Name, InterfaceDescription, LinkSpeed |
    Format-Table -AutoSize

Write-Host "=== 3. Non-Loopback IPv4 & IPv6 Addresses ===" -ForegroundColor Cyan
Get-NetIPAddress | Where-Object { $_.IPAddress -notmatch '^(127\.|::1|fe80:|169\.254\.)' } |
    Select-Object InterfaceAlias, AddressFamily, IPAddress, PrefixLength |
    Format-Table -AutoSize

Write-Host "=== 4. Default Routes ===" -ForegroundColor Cyan
Get-NetRoute -DestinationPrefix '0.0.0.0/0','::/0' -ErrorAction SilentlyContinue |
    Select-Object InterfaceAlias, AddressFamily, DestinationPrefix, NextHop, RouteMetric |
    Format-Table -AutoSize

Write-Host "=== 5. Public IPv4 & IPv6 Connectivity (Direct, Bypassing Proxy) ===" -ForegroundColor Cyan
$pubV4 = curl.exe --noproxy '*' -4 -s --max-time 5 http://ip.3322.net 2>$null
Write-Host "Public IPv4 (direct): $pubV4"
Write-Host "IPv6 Ping Test (AliDNS 2400:3200::1):"
ping -6 -n 3 2400:3200::1

Write-Host "=== 6. AC Sleep Timeout (0x0 = Never Sleep) ===" -ForegroundColor Cyan
powercfg /q SCHEME_CURRENT SUB_SLEEP STANDBYIDLE | Select-String -Pattern '当前交流|Current AC'
