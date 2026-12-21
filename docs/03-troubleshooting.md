# 03. 实战踩坑与“果冻效应”排障手册

> 以下 15 个案例全部来自真实跨网部署中的实测排障记录，遵循**“先查日志和底层指标，绝不盲目调参”**的排查逻辑。

---

## 一、 手感与画面类问题

### 坑 1：网络延迟只有 4–5 ms，但拖鼠标/拖窗口有明显“果冻效应”（粘滞、发飘、微顿挫）

**常见叠加根因（按排查优先级）**：
1. **主机屏刷新率与 Moonlight 帧率不整除（拍频卡顿）**：
   * *真实案例*：打开 `C:\Program Files\Apollo\config\sunshine.log` 发现 `Display refresh rate [144Hz]` 而 `Requested frame rate [120fps]`（因为另一个远控软件的 144Hz 虚拟屏未退出，被 Apollo 恢复旧会话时误抓了）。`144 / 120 = 1.2` 不整除，每 6 帧硬丢 1 帧，产生规律性顿挫。
   * *解法*：退出冲突的第三方远控软件，在 Apollo 后台设 `Device configuration = ensure_only_display`，并在日志中确认 `Display refresh rate [120Hz]` === `Requested frame rate [120fps]`。
2. **Moonlight 鼠标模式与帧步调队列**：
   * 默认游戏模式会把鼠标光标画进视频流编码回传，再叠加上默认 `4–5 ms` 帧队列延迟与桌面动态降帧，拖动发粘。
   * *解法*：Moonlight 设置中勾选 **「针对远程桌面而不是游戏优化鼠标」** + 帧步调选 **「优先最低延迟」** + 取消 **「垂直同步」**。
3. **高回报率电竞鼠标（2000Hz–8000Hz）**：
   * 过高回报率在 Wi-Fi 下会发送海量 UDP 坐标包导致输入排队。
   * *解法*：驱动中将回报率调为 `500Hz` 或 `1000Hz`。
4. **客户端 Wi-Fi 偶发微抖动**：
   * 笔记本连 Wi-Fi 偶尔出现单包 `4ms → 17ms` 跳变；条件允许时优先插网线或靠近 5GHz Wi-Fi 6/7 路由。

---

### 坑 2：连上 Moonlight 后只看到空桌面（副屏），所有窗口都不见了

* **根因**：Windows 首次识别 `SudoMaker` 虚拟屏时默认设成了“扩展模式”（`sunshine.log` 显示 `Offset: 3440x0`、`Virtual Desktop: 6000x1600`），窗口都留在左边的物理主屏上。
* **最佳解法**：直接用客户端浏览器打开 Apollo 网页 `https://10.126.127.1:47990` → `Configuration → Audio/Video` → 将 `Device configuration` 改为：
  * 需要黑掉主机实体屏：`Deactivate other displays and activate only the specified display`（`ensure_only_display`）
  * 需要主机实体屏常亮当副屏：`Activate the display automatically and make it a primary display`（`ensure_primary`）
  * 保存并 Apply，退出当前串流会话后重新启动即可。

---

### 坑 3：Moonlight 性能浮层显示 60–70 FPS，没跑满 120 FPS

* **根因**：**正常现象！** Apollo / Sunshine 使用按需抓帧机制，桌面静止或轻微动鼠标时 Windows 不会重复刷帧，因此编码帧率动态落在 `12–70 FPS` 以节省带宽。
* **验证方法**：快速拖动窗口、滚动长页面或打开高帧视频/游戏，帧率会瞬间顶满 `120 FPS`。若剧烈动态下仍卡 60 FPS，检查主机“高级显示器设置”中虚拟屏刷新率是否为 120Hz。

---

### 坑 4：串流主机带鱼屏到 16:10 笔记本出现上下黑边

* **根因**：主机实体带鱼屏（`3440×1440`，`21:9`）与笔记本（`2560×1600`，`16:10`）物理长宽比不同，直接录实体屏必然产生上下黑边。
* **解法**：改用 Apollo 的 `Virtual Display` 虚拟屏（原生生成 `2560×1600` 16:10 满屏，0 黑边）；或将实体屏临时切换为 `2560×1440` (16:9)。

---

## 二、 网络、延迟与隧道类问题

### 坑 5：两台电脑都在同一座城市，为什么直连延迟还是 ~20 ms（而商业软件只要 2 ms）？

* **排查方法**：分别运行 `tracert -4 <对方IPv4>` 和 `tracert -6 <对方IPv6>`，并用 [scripts/02_v6_punch_test.py](../scripts/02_v6_punch_test.py) 实测固定端口 IPv6 双向打洞 RTT。
* **根因**：教育网与运营商在部分城市的 **IPv4** 互联绕道外省（~20 ms），而 **IPv6** 在本地建有直连互联口（1 ms 级）；同时两端状态防火墙拦截了单向 IPv6 入站，而 EasyTier 主动连接使用随机源端口无法对齐双防火墙洞口。
* **解法**：部署 **WireGuard 走 IPv6**，两端固定使用同一 UDP 端口（`51820 ↔ 51820`）+ `PersistentKeepalive = 20` 自动穿透双层 IPv6 状态防火墙，延迟可从 20 ms 降至 **4–5 ms 往返（单程 2 ms）**。

---

### 坑 6：WireGuard 跑在 PPPoE + IPv6 线路上高码率偶发掉帧或网页打不开

* **根因**：PPPoE 链路最大 MTU 为 `1492`，减去 IPv6 包头 (`40B`) + UDP (`8B`) + WireGuard 加密开销 (`32B`) = `1412`；WireGuard 默认 `MTU = 1420` 会导致分片。
* **解法**：在两端 WireGuard 配置文件 `[Interface]` 下显式添加 **`MTU = 1380`**。

---

### 坑 7：EasyTier Windows 服务启动后秒停，日志报 `failed to listen on udp://[::]:11010 (os error 10022)`

* **根因**：EasyTier 在 Windows 上写 `udp://0.0.0.0:11010` 和 `tcp://0.0.0.0:11010` 时会自动双栈绑定 IPv4 + IPv6；如果在 `config.toml` 的 `listeners` 中额外再写 `udp://[::]:11010`，会触发重复绑定报错 `WSAEINVAL (10022)` 导致服务退出。
* **解法**：`listeners` 中**仅保留 `0.0.0.0:11010`**（UDP/TCP），启动后用 `easytier-cli node` 可确认 4 个双栈监听均已自动就绪。

---

### 坑 8：EasyTier 连不上文档里写的 `public.easytier.cn:11010`

* **根因**：部分早期公共共享节点域名已停服或返回 NXDOMAIN。
* **解法**：只要其中一端拥有公网 IPv4，客户端 `[[peer]]` 直接填写主机公网 IP（`udp://<主机IP>:11010`），完全无需依赖第三方公共节点。

---

## 三、 配对与 Windows 权限类问题

### 坑 9：Apollo 网页 PIN 页面找不到输入 4 位 PIN 码的地方

* **根因**：Apollo 默认停留在 **`OTP Pairing`** 标签（仅适用于手机端 Artemis 客户端）。
* **解法**：点击蓝色按钮旁边的 **`PIN Pairing`** 标签即可输入 PC 端 Moonlight 弹出的 4 位数字 PIN。

---

### 坑 10：PowerShell 脚本报 `拒绝访问 (os error 5)` 或配置文件解析异常

* **权限问题**：添加 Windows 防火墙规则、安装系统服务（WireGuard / EasyTier）、创建虚拟网卡必须使用 **管理员身份运行的 PowerShell**。
* **编码问题**：Windows PowerShell 5.1 的 `Set-Content -Encoding UTF8` 默认写入 **UTF-8 BOM**，可能导致部分 Rust/Go 工具解析配置异常；写 `.toml` / `.conf` 建议始终使用无 BOM 写入：
  ```powershell
  [System.IO.File]::WriteAllText($path, $content.Replace("`r`n", "`n"), (New-Object System.Text.UTF8Encoding $false))
  ```

---

## 四、 长期稳定运行、防漂移与剪贴板类问题

### 坑 11：昨天还 4 ms 丝滑直连，隔天 `10.126.127.1` 突然彻底连不上（但 `126` 通）

* **根因**：Windows 默认启用 IPv6 临时隐私扩展，网卡每隔 ~24 小时自动轮换一个新的 `Random` 临时 IPv6 地址作为对外出口，导致主机端 WireGuard 里记录的旧 IPv6 失效、双方防火墙打洞对不上号。
* **根治解法（双保险）**：
  1. 在客户端管理员 PowerShell 运行 `netsh interface ipv6 set privacy state=disabled`，关闭随机临时 IPv6 轮换（下次网络刷新后固定使用永久 `Link` 后缀）。
  2. 部署 [scripts/stream_sync.py](../scripts/stream_sync.py)（v2.1）：即使未来光猫重拨或出门换 Wi-Fi/热点导致 IPv6 前缀变化，也会在 **1 秒内**通过 `10.126.126.1` 自动向主机热更新 WireGuard Endpoint。

---

### 坑 12：Moonlight 明明只加了 `10.126.127.1`，过一会儿却偷偷漂移到 `10.126.126.1`（延迟涨回 20 ms）

* **根因（双重叠加）**：
  1. 主机端 mDNS（`UDP 5353`）会在所有虚拟网卡上广播 Apollo 地址，Moonlight 收到 `easytier0`（`10.126.126.1`）的广播后，若 `127` 短暂抖动就会自动把活动地址切过去且不再切回。
  2. 即使你把防火墙规则里删掉了 `10.126.126.0/24`，只要还留着 **`LocalSubnet`**，Windows 会把 `easytier0` 虚拟网卡所在网段也视作 `LocalSubnet` 自动放行！
* **彻底解法**：运行 [scripts/04_lock_apollo_127.ps1](../scripts/04_lock_apollo_127.ps1)——把 Apollo 允许规则严格收缩为**仅 `10.126.127.0/24`**（删除 `LocalSubnet`），并追加显式 **`Apollo-Block-126` 拒绝规则**，从系统底层彻底锁死 Moonlight 只能走 `10.126.127.1`。

---

### 坑 13：停掉商业远控后 Moonlight 剪贴板文字/图片不互通；且用 Windows Service 跑脚本读不到剪贴板

* **根因**：
  1. 原生 `moonlight-qt` 协议不支持剪贴板同步（之前能粘贴往往是因为商业远控软件还在后台运行）。
  2. Windows 出于安全机制实行 **Session 0 隔离**：以 `LocalSystem` 身份运行的普通 Windows Service 无法访问用户桌面的剪贴板；而直接热更新 WireGuard（`wg.exe set`）又必须具备管理员权限。
* **解法**：使用 [scripts/stream_sync.py](../scripts/stream_sync.py)（纯标准库 + 64 位安全 Win32 `ctypes`，支持 `CF_UNICODETEXT` 文本及 `CF_DIB`/`PNG` 无损截图，zlib 压缩 + SHA-256 防回环），并通过 [scripts/05_install_streamsync_task.ps1](../scripts/05_install_streamsync_task.ps1) 注册为 **`LogonType Interactive + RunLevel Highest`** 计划任务，以 `pythonw.exe` 静默运行。

---

### 坑 14：IPv6 变动后，自动同步脚本傻等 60 秒才恢复连接

* **根因**：如果同步脚本优先连在 `10.126.127.1`（WireGuard 隧道内）且 TCP 超时设为 60 秒，那么 IPv6 变动导致 `127` 静默断包时，控制连接自己也会卡死在 `recv()` 里干等满 60 秒才触发重连。
* **解法（StreamSync v2.1 控制面分离）**：
  1. 客户端 `config.json` 将 `host_targets` 改为 **`["10.126.126.1", "10.126.127.1"]`**，让控制面独立常驻在 `126` 上；
  2. 后台线程每 **1 秒**纯本地探测一次系统出口 IPv6/IPv4（0 网络包），变化时立刻发 `v6_sync`；
  3. 同步把死链兜底超时缩至 `10s`、心跳缩至 `3s`——既不会误杀大截图传输，又能实现同网换 IPv6 约 **1.1 秒无感自愈**。

---

### 坑 15：光猫重拨短暂降级到 IPv4 后，新 IPv6 恢复了，但延迟一直卡在 20 ms 回不来

* **根因（WireGuard 在途包漫游回弹竞态）**：
  1. 光猫重拨时通常先恢复 IPv4、几秒后再下发新 IPv6，`StreamSync` 会先将 `wg_v6` 降级到 IPv4 保不断线。
  2. 新 IPv6 恢复瞬间，即使两端同时执行 `wg set ... [IPv6]:51820`，此时 120fps 串流管道里仍在途的几十个 IPv4 UDP 包会在十几毫秒后到达对端——触发 WireGuard 的内置自动漫游机制，**把内核内存里的实际 Endpoint 瞬间弹回 IPv4**（即使磁盘上的 `wg_v6.conf` 写着 IPv6，实测 `wg show` 仍是 IPv4！）。
* **彻底解法（StreamSync v3.2 排空纠偏与带内协同）**：
  1. 每次心跳直接查询 **`wg.exe show <iface> endpoints`** 获取内核真实 Endpoint（不轻信内存变量）；
  2. 一旦发现本机已有公网 IPv6 但 WireGuard 仍卡在 IPv4，客户端优先检查 `10.126.126.1` 是否可达：仅当 `126` 确认可达时才切出 `127` 执行确定性排空切换，避免 `126` 尚未恢复时每 3 秒断开重连；
  3. 排空切换时在 **停止 `WireGuardTunnel$wg_v6` 后、重新 `start` 之前** 就先把新 IPv6 写入盘上 `wg_v6.conf`，彻底杜绝重启瞬间沿用旧 IPv4 启动导致的首轮漫游回弹；
  4. 若 `126` 暂不可达但主机支持协商延迟切换（`delay_ms`），可先通过 `127` 发起一次同步预约的带内排空切换；同时内置酒店/咖啡馆防火墙防震荡保护：若 `126` 下同一 IPv6 连续 2 次排空仍无法 `ping` 通（说明该网络封禁了 IPv6 UDP），自动退回 IPv4 稳定运行，直到切换网络获得新 IPv6 后再尝试升级。
