# 02. 六阶段可复用部署工作流（SOP）

> 按顺序完成以下 6 个阶段，即可在任意两台 Windows 电脑之间稳定复现「主力 WireGuard IPv6 低延迟 + 备用 EasyTier IPv4 全网漫游 + Apollo 虚拟屏 1:1 高刷 + 0 VPN 流量」架构。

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
3. **管理员 PowerShell 执行防火墙隔离**（防止主机公网 IP 暴露桌面端口）：

```powershell
# 锁定 Apollo 仅允许虚拟内网和本地局域网访问
Get-NetFirewallRule -Direction Inbound | Where-Object { $_.DisplayName -match 'Apollo|Sunshine' } | ForEach-Object {
    Set-NetFirewallRule -Name $_.Name -RemoteAddress @("10.126.126.0/24", "10.126.127.0/24", "LocalSubnet") -Action Allow -Enabled True
}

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
4. 客户端同样放行入站 `UDP 51820`，随后两端在管理员 PowerShell 中安装并启动内核隧道服务：
   ```powershell
   & "C:\Program Files\WireGuard\wireguard.exe" /installtunnelservice "C:\Tools\WireGuard\wg_v6.conf"
   ```
5. 在客户端执行 `ping -n 6 10.126.127.1`，验证同城低延迟与 0% 丢包。

### 3.2 备用漫游线：EasyTier IPv4（`10.126.126.0/24`，任意外网免配置漫游）

1. 两端从 GitHub `EasyTier/EasyTier` 下载 `easytier-windows-x86_64-*.zip`，解压至 `C:\Tools\EasyTier\`。
2. 参照 [configs/easytier_host.toml.example](../configs/easytier_host.toml.example) 与 [configs/easytier_client.toml.example](../configs/easytier_client.toml.example) 写入 `C:\Tools\EasyTier\config.toml`（注意 `listeners` **只写 `0.0.0.0:11010`**，不要重复写 `[::]:11010`）。
3. 两端管理员 PowerShell 注册并启动开机服务：
   ```powershell
   $d = "C:\Tools\EasyTier"
   & "$d\easytier-cli.exe" service install --core-path "$d\easytier-core.exe" --service-work-dir $d -- -c "$d\config.toml"
   & "$d\easytier-cli.exe" service start
   ```
4. 在客户端验证 `C:\Tools\EasyTier\easytier-cli.exe peer` 显示 `p2p` 且 `ping 10.126.126.1` 畅通。

---

## 阶段 4：Moonlight 配对、防果冻调优与实体屏策略

### 4.1 配对 Moonlight（避开 OTP 标签坑）
1. 客户端安装 GitHub `moonlight-stream/moonlight-qt` 最新版。
2. 点右上角 **`+`** 输入主力专线地址 **`10.126.127.1`**。
3. 浏览器打开 `https://10.126.127.1:47990` → 顶部 **`PIN`** → **切到右边的 `PIN Pairing` 标签**（不要停在默认的 `OTP Pairing`）→ 填入 Moonlight 弹出的 4 位 PIN 码并提交。

> [!TIP]
> **Moonlight 同 UUID 合并机制**：`10.126.127.1` 和 `10.126.126.1` 指向同一台主机（相同 UUID），Moonlight 只会显示一个图标，并把你最后一次通过 `+` 添加的地址记住为默认地址。以后出门换热点/酒店 Wi-Fi 连不上 `10.126.127.1` 时，点 `+` 输入 `10.126.126.1` 即可免重配对秒切备用线；回家后再点 `+` 输回 `10.126.127.1` 即可切回主力线。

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

## 阶段 5：五项端到端定量验收

串流连接成功后，在主机端运行 [scripts/03_verify_stream_health.ps1](../scripts/03_verify_stream_health.ps1)，同时在客户端按 `Ctrl + Alt + Shift + S` 打开 Moonlight 统计浮层，核对以下 **5 项全绿**：

1. **三项服务全绿**：`ApolloService`、`WireGuardTunnel$wg_v6`、`easytier` 均为 `Running / Automatic`。
2. **刷新率严格 1:1**：Apollo `sunshine.log` 显示 `Display refresh rate [120Hz]` 且 `Requested frame rate [120fps]`，且 `Offset: 0x0`（无意外扩展错屏）。
3. **2 秒实时网卡流量差值确认走主力线**：`wg_v6` 出现实时发送码率，而 `easytier0` 实时发送为 `0.0 KB`。
4. **内核路由确认 0 VPN 流量**：`Find-NetRoute` 显示虚拟 IP 走 `wg_v6`/`easytier0`，外层公网 IPv6/IPv4 直接走物理宽带网卡，不经 `Mihomo`。
5. **客户端浮层健康值**：网络丢包 `0.00%`、抖动丢包 `0.00%`、解码时间 `< 3 ms`、同城 IPv6 延迟 `4–6 ms`。

---

## 进阶维护建议（可选）

* **解决主机停电重拨换公网 IP**：在主机端部署开源工具 `ddns-go`，配合一个域名每 5 分钟自动更新 A（IPv4）与 AAAA（IPv6）记录，把客户端配置文件里的裸 IP 替换为该域名即可实现永久免维护。
