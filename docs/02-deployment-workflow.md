# 02. 六阶段可复用部署工作流（SOP）

> 按顺序完成以下 6 个阶段，即可在任意两台 Windows 电脑之间稳定复现「WireGuard IPv6 数据面（4–5 ms 锁死不漂移）+ EasyTier IPv4 带外控制面 + StreamSync v2.1（双向图文剪贴板 & 1 秒自动自愈）+ Apollo 虚拟屏 1:1 高刷 + 0 VPN 流量」架构。

---

## 阶段 0：硬件与网络体检（约 3 分钟）

在**主机（被控端）**与**客户端（主控端）**分别运行 [scripts/01_env_check.ps1](../scripts/01_env_check.ps1)，确认以下 4 项基线：

1. **硬件编解码能力**：
   * 主机显卡支持 HEVC (H.265) / AV1 硬件编码（推荐 NVIDIA RTX 20/30/40/50 系、AMD RX 7000+、Intel Arc）。
   * 客户端显卡支持同格式硬件解码（解码耗时目标 `< 3 ms`）。
2. **主机上传带宽**：
   * 测速确认主机上传带宽 ≥ 50 Mbps（4K/2.5K 120fps 推荐 60–120 Mbps 码率余量）；主机务必插网线并关闭 Windows 自动睡眠。
3. **公网 IPv4 / IPv6 与路由体检**：
   * 对比主控端 IPv4 出口与被控端公网 IPv4（如主机网卡直接拿到公网 IPv4，则为最优 `NoPAT` 环境）。
   * 双方均具备公网 IPv6 时，从一端对另一端运行 `tracert -6` 与 [scripts/02_v6_punch_test.py](../scripts/02_v6_punch_test.py)，验证双向固定端口 IPv6 UDP 打洞是否可达以及真实往返延迟。
4. **保留 1 个免费远控当“救生通道”**：
   * 如 UU 远程 / ToDesk 等，平时关闭不用，仅在主机停电重拨导致公网 IP 变化时用于应急查看新 IP。

---

## 阶段 1：代理分流防护（仅当装有 Clash Verge / Mihomo TUN 时）

在部署串流和组网前，先做好代理防跑流量隔离（模板见 [configs/clash_merge.yaml.example](../configs/clash_merge.yaml.example) 与 [configs/clash_script.js.example](../configs/clash_script.js.example)）：

1. 在 Clash Verge 全局覆写 `Merge.yaml` 中限制 TUN 仅路由 Fake-IP 网段（`198.18.0.0/16` 与 `fdfe:dcba:9876::/64`），不抢占物理默认路由 `0.0.0.0/0` 和 `::/0`。
2. 在 Clash Verge 全局脚本 `Script.js` 最顶部加入虚拟网段与进程 `DIRECT` 直连规则：
   * `10.126.126.0/24`、`10.126.127.0/24`
   * `wireguard.exe`、`easytier-core.exe`、`easytier-gui.exe`、`sunshine.exe`、`apollo.exe`
3. 在 Clash Verge 中点击刷新/重载配置使规则生效。

---

## 阶段 2：被控端安装 Apollo 与防火墙安全隔离

1. 从 GitHub `ClassicOldSong/Apollo` 下载并安装最新版 Windows 安装包（自带 `SudoMaker Virtual Display` 驱动与 `ApolloService` 开机服务）。
2. 浏览器访问 `https://localhost:47990` 设置后台管理员账号密码。
3. **管理员 PowerShell 执行防漂移防火墙隔离**（防止公网暴露，并彻底杜绝 Moonlight 通过 mDNS 漂移回 20 ms 的 `126` 通道）：
   * 直接运行 [scripts/04_lock_apollo_127.ps1](../scripts/04_lock_apollo_127.ps1)（会将 Apollo 严格锁死在 `10.126.127.0/24` 并添加显式 `Apollo-Block-126` 拦截规则，同时在 `126`/`127` 双网段放行 `StreamSync` TCP `51821`），随后放行基础隧道端口：

```powershell
# 放行 WireGuard 与 EasyTier 加密隧道端口及虚拟内网 Ping
New-NetFirewallRule -DisplayName "WireGuard-UDP-51820" -Direction Inbound -Action Allow -Protocol UDP -LocalPort 51820 -Profile Any
New-NetFirewallRule -DisplayName "EasyTier-UDP-11010"  -Direction Inbound -Action Allow -Protocol UDP -LocalPort 11010 -Profile Any
New-NetFirewallRule -DisplayName "EasyTier-TCP-11010"  -Direction Inbound -Action Allow -Protocol TCP -LocalPort 11010 -Profile Any
New-NetFirewallRule -DisplayName "Stream-VLAN-ICMP"    -Direction Inbound -Action Allow -Protocol ICMPv4 -RemoteAddress @("10.126.126.0/24","10.126.127.0/24") -Profile Any
```

---

## 阶段 3：双隧道部署（WireGuard 主力线 + EasyTier 备用线）

### 3.1 主力线：WireGuard IPv6（`10.126.127.0/24`，内核态最低延迟）

1. 两端安装最新版官方 WireGuard Windows MSI（`https://download.wireguard.com/windows-client/`）。
2. 在主机端生成两对 X25519 公私钥与预共享密钥（PSK）：
   ```powershell
   $wg = "C:\Program Files\WireGuard\wg.exe"
   $hostPriv = & $wg genkey; $hostPub = $hostPriv | & $wg pubkey
   $cliPriv  = & $wg genkey; $cliPub  = $cliPriv  | & $wg pubkey
   $psk      = & $wg genpsk
   ```
3. 参照 [configs/wg_host.conf.example](../configs/wg_host.conf.example) 与 [configs/wg_client.conf.example](../configs/wg_client.conf.example) 分别在两端写入 `C:\Tools\WireGuard\wg_v6.conf`（**务必保留 `MTU = 1380` 与 `PersistentKeepalive = 20`**，并使用无 BOM UTF-8 编码）。
4. **客户端关闭 IPv6 临时隐私地址轮换**（避免每 24 小时后缀变动导致断联）并放行入站 `UDP 51820`，随后两端在管理员 PowerShell 中安装并启动内核隧道服务：
   ```powershell
   # 仅客户端运行：关闭 Windows 24h 临时随机 IPv6，固定使用永久 Link 地址（重连 Wi-Fi 后生效）
   netsh interface ipv6 set privacy state=disabled

   # 两端运行：注册并启动 WireGuard 内核服务
   & "C:\Program Files\WireGuard\wireguard.exe" /installtunnelservice "C:\Tools\WireGuard\wg_v6.conf"
   ```
5. 在客户端执行 `ping -n 6 10.126.127.1`，验证同城低延迟与 0% 丢包。

### 3.2 带外控制面：EasyTier IPv4（`10.126.126.0/24`，全网漫游信令通道）

1. 两端从 GitHub `EasyTier/EasyTier` 下载 `easytier-windows-x86_64-*.zip`，解压至 `C:\Tools\EasyTier\`。
2. 参照 [configs/easytier_host.toml.example](../configs/easytier_host.toml.example) 与 [configs/easytier_client.toml.example](../configs/easytier_client.toml.example) 写入 `C:\Tools\EasyTier\config.toml`（注意 `listeners` **只写 `0.0.0.0:11010`**，不要重复写 `[::]:11010`）。
3. 两端管理员 PowerShell 注册并启动开机服务：
   ```powershell
   $d = "C:\Tools\EasyTier"
   & "$d\easytier-cli.exe" service install --core-path "$d\easytier-core.exe" --service-work-dir $d -- -c "$d\config.toml"
   & "$d\easytier-cli.exe" service start
   ```
4. 在客户端验证 `C:\Tools\EasyTier\easytier-cli.exe peer` 显示 `p2p` 且 `ping 10.126.126.1` 畅通。

### 3.3 StreamSync v3.0：双向图文剪贴板 + 1 秒自动自愈 + 虚拟麦克风透传（零第三方依赖）

1. **（可选，开启远程语音输入时）主机端安装 VB-CABLE 虚拟麦克风**：
   * 从官方网站 `https://vb-audio.com/Cable/` 下载官方 `VBCABLE_Driver_Pack*.zip` 并解压，运行 [scripts/06_setup_virtual_mic_host.ps1](../scripts/06_setup_virtual_mic_host.ps1)（自动静默装驱动、将 `CABLE Output` 设为默认麦克风、**还原默认扬声器以防回声**，并在防火墙开放 `UDP 51822` 仅限虚拟内网）。
2. 将 [scripts/stream_sync.py](../scripts/stream_sync.py) 复制到两端的 `C:\Tools\StreamSync\stream_sync.py`。
3. 参照 [configs/streamsync_host.json.example](../configs/streamsync_host.json.example) 与 [configs/streamsync_client.json.example](../configs/streamsync_client.json.example) 分别生成两端的 `C:\Tools\StreamSync\config.json`（使用相同的 32 位随机 `auth_token`，客户端 `host_targets` 保持 **`["10.126.126.1", "10.126.127.1"]`** 以优先常驻带外控制面；`mic_gate_mode = "apollo"` 保证仅在 Moonlight 串流连接中自动开麦，断开即闭麦）。
4. 运行自检验证 64 位剪贴板、WinMM 音频与本地 IP 探测：
   ```powershell
   python C:\Tools\StreamSync\stream_sync.py --self-test
   ```
5. 在两端分别运行 [scripts/05_install_streamsync_task.ps1](../scripts/05_install_streamsync_task.ps1) 注册为**交互式高权限计划任务**（开机登录自动以 `pythonw.exe` 无黑窗运行，同时解决 Session 0 无法访问剪贴板与 `wg.exe set` 需要管理员权限的矛盾）：
   ```powershell
   # 主机端
   .\scripts\05_install_streamsync_task.ps1 -Mode host -WorkDir "C:\Tools\StreamSync"
   # 客户端
   .\scripts\05_install_streamsync_task.ps1 -Mode client -WorkDir "C:\Tools\StreamSync"
   ```
6. 查看两端 `C:\Tools\StreamSync\stream_sync.log`，确认客户端已连上 `10.126.126.1:51821` 并完成首次双向 `WireGuard hot-updated`；串流连接后对着客户端麦克风说话，主机语音识别即可实时收到音频。

---

## 阶段 4：Moonlight 配对、防果冻调优与实体屏策略

### 4.1 配对 Moonlight（避开 OTP 标签坑）
1. 客户端安装 GitHub `moonlight-stream/moonlight-qt` 最新版。
2. 点右上角 **`+`** 输入主力专线地址 **`10.126.127.1`**。
3. 浏览器打开 `https://10.126.127.1:47990` → 顶部 **`PIN`** → **切到右边的 `PIN Pairing` 标签**（不要停在默认的 `OTP Pairing`）→ 填入 Moonlight 弹出的 4 位 PIN 码并提交。

> [!TIP]
> **永远只认 `10.126.127.1`**：在启用 `Apollo-Block-126` 防火墙锁定与 `StreamSync v2.1` 后，Moonlight 永远只需保留 **`10.126.127.1`** 这一个地址——无论是家里永久 IPv6、出门换手机热点（新 IPv6），还是酒店纯 IPv4 Wi-Fi，`StreamSync` 都会在后台通过 `126` 控制面自动热切换 `wg_v6` 底层出口，完全不需要在 Moonlight 里手动切 IP。

### 4.1.1 日常切回本地电脑快捷键（不用断开串流）
* **`Ctrl + Alt + Shift + Z`**：瞬间释放/重新捕获鼠标和键盘焦点，之后直接 `Alt + Tab` 或 `Win + D` 即可无缝切回本地电脑桌面（串流在后台不断开）。
* **`Ctrl + Alt + Shift + M`**：随时切换全屏 / 窗口化模式。
* **`Ctrl + Alt + Shift + S`**：打开 / 关闭实时延迟与帧率统计浮层。
* **`Ctrl + Alt + Shift + Q`**：主动结束当前串流窗口（远程软件继续在主机后台运行）。

### 4.2 客户端防果冻 4 项核心设置（Moonlight 齿轮菜单）
* **分辨率**：设为客户端屏幕**原生分辨率**（点对点最清晰，如 `2560×1600` 或 `3840×2160`）。
* **帧率**：与主机虚拟屏刷新率严格 **1:1 对齐**（如 `120 FPS` ↔ `120 Hz`）。
* **视频码率**：跨网从 `60–80 Mbps` 起步，0 丢包再拉到 `100–120 Mbps`。
* **编解码器**：优先 **HEVC (H.265)**（若主机为 RTX 40/50 系可选 AV1）+ **强制/自动硬件解码**。
* **防鼠标粘滞三件套**：
  1. ✅ 勾选 **「针对远程桌面而不是游戏优化鼠标」**（启用本地原生高刷硬件光标，仅玩 3D 游戏时取消）
  2. ✅ **帧步调（Frame Pacing）** → **优先最低延迟**
  3. ❌ 取消勾选 **「垂直同步（V-Sync）」**

### 4.3 主机实体屏策略（按场景 3 选 1）

在 Apollo 后台 `Configuration → Audio/Video` 中配置：

| 使用场景 | Apollo 配置 | Moonlight 启动入口 | 特点 |
| :--- | :--- | :--- | :--- |
| **场景 1：极致手感 + 防偷看黑屏（推荐）** | `Device configuration` = `Deactivate other displays and activate only the specified display` (`ensure_only_display`) + 勾选 `Headless Mode` | `Virtual Display` 或 `Desktop` | 串流时自动熄灭主机实体屏，单一 120Hz 虚拟屏无黑边、绝对无混刷果冻；断开自动恢复实体屏 |
| **场景 2：主机实体屏常亮当背景 + 客户端满屏无黑边** | `Device configuration` = `Activate the display automatically and make it a primary display` (`ensure_primary`) | `Virtual Display` | 实体屏保持亮着显示你放好的窗口；客户端看 16:10 满屏主虚拟屏（注意若双屏混刷可切换回场景 1） |
| **场景 3：主机实体屏全程实时同步动** | `Device configuration` 保持默认，不勾 `Headless Mode` | `Desktop`（Moonlight FPS 匹配实体屏 Hz，如 100Hz→100fps） | 单屏零混刷，实体屏实时显示你的操作；若实体屏是 21:9 带鱼屏则 16:10 客户端上下有黑边 |

---

## 阶段 5：六项端到端定量验收

串流连接成功后，在主机端运行 [scripts/03_verify_stream_health.ps1](../scripts/03_verify_stream_health.ps1)，同时在客户端按 `Ctrl + Alt + Shift + S` 打开 Moonlight 统计浮层，核对以下 **6 项全绿**：

1. **三项服务 + 守护任务全绿**：`ApolloService`、`WireGuardTunnel$wg_v6`、`easytier` 均为 `Running / Automatic`，且计划任务 `StreamSyncHost` / `StreamSyncClient` 状态为 `Running`。
2. **刷新率严格 1:1**：Apollo `sunshine.log` 显示 `Display refresh rate [120Hz]` 且 `Requested frame rate [120fps]`，且 `Offset: 0x0`（无意外扩展错屏）。
3. **2 秒实时网卡流量差值确认控制/数据彻底分离**：`wg_v6` 承载全部实时视频流码率（数千 KB / 2s），而 `easytier0` 仅有极轻量心跳（`< 5 KB / 2s`，0 视频流量）。
4. **防火墙防漂移审计**：Apollo 允许规则仅包含 `10.126.127.0/24`（无 `LocalSubnet`），且存在显式 `Apollo-Block-126 (Block)` 规则。
5. **内核路由确认 0 VPN 流量**：`Find-NetRoute` 显示虚拟 IP 走 `wg_v6`/`easytier0`，外层公网 IPv6/IPv4 直接走物理宽带网卡，不经 `Mihomo`。
6. **客户端浮层与剪贴板健康值**：网络丢包 `0.00%`、抖动丢包 `0.00%`、解码时间 `< 3 ms`、同城 IPv6 延迟 `4–6 ms`，且双向复制文字与截图秒同步。

---

## 进阶维护建议（可选）

* **解决主机停电重拨换公网 IP**：在主机端部署开源工具 `ddns-go`，配合一个域名每 5 分钟自动更新 A（IPv4）与 AAAA（IPv6）记录，把客户端配置文件里的裸 IP 替换为该域名即可实现永久免维护。
