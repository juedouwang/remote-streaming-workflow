# 03. 实战踩坑与“果冻效应”排障手册

> 以下 10 个案例全部来自真实跨网部署中的实测排障记录，遵循**“先查日志和底层指标，绝不盲目调参”**的排查逻辑。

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
