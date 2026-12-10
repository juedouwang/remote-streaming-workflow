<#
.SYNOPSIS
    将 StreamSync 注册为「交互式高权限 Windows 计划任务」（开机登录后无黑窗静默自启）。
    为什么不用普通 Windows Service？
    - Windows Service 运行在 Session 0，系统安全隔离机制禁止其读写用户桌面剪贴板；
    - 而动态热更新 WireGuard (`wg.exe set`) 又需要管理员权限；
    - 因此使用 `LogonType Interactive + RunLevel Highest` 计划任务 + `pythonw.exe` 是同时满足两者的最优解。
.EXAMPLE
    .\05_install_streamsync_task.ps1 -Mode host   -WorkDir "C:\Tools\StreamSync"
    .\05_install_streamsync_task.ps1 -Mode client -WorkDir "C:\Tools\StreamSync"
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("host", "client")]
    [string]$Mode,

    [string]$WorkDir = "C:\Tools\StreamSync",
    [string]$PythonwPath = ""
)

if (-not $PythonwPath) {
    $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if ($cmd) { $PythonwPath = $cmd.Source }
}

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    $argStr = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Mode $Mode -WorkDir `"$WorkDir`" -PythonwPath `"$PythonwPath`""
    Start-Process powershell.exe -Verb RunAs -ArgumentList $argStr
    exit 0
}

if (-not $PythonwPath -or -not (Test-Path $PythonwPath)) {
    throw "pythonw.exe not found. Please pass -PythonwPath explicitly."
}

$scriptPath = Join-Path $WorkDir "stream_sync.py"
$configPath = Join-Path $WorkDir "config.json"
if (-not (Test-Path $scriptPath) -or -not (Test-Path $configPath)) {
    throw "Missing stream_sync.py or config.json in $WorkDir"
}

$taskName = if ($Mode -eq "host") { "StreamSyncHost" } else { "StreamSyncClient" }

# Stop existing instance cleanly
Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -like '*stream_sync.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1

$action    = New-ScheduledTaskAction -Execute $PythonwPath -Argument "`"$scriptPath`" --config `"$configPath`"" -WorkingDirectory $WorkDir
$trigger   = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Highest
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Days 0) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Start-Sleep -Seconds 2

Get-ScheduledTask -TaskName $taskName | Select-Object TaskName, State | Format-Table -AutoSize
Get-Content (Join-Path $WorkDir "stream_sync.log") -Tail 6 -ErrorAction SilentlyContinue
