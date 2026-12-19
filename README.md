# Free 4K/2.5K 120Hz Remote Streaming Guide

> **零基础科普 + 完整可复用工作流**：不买云服务器、不充商业远控会员、不消耗梯子/VPN 流量，基于开源组合 **Apollo + Moonlight + WireGuard (IPv6) + EasyTier (IPv4) + StreamSync v3.1** 搭建「同城 4–5 ms 往返（单程 2 ms）+ 2.5K/4K 120–240Hz + 双向图文剪贴板 + 低延迟 VAD 虚拟麦克风 + 1 秒防回弹自愈」跨网远程串流系统。

---

## 为什么做这套方案？

商业远程软件（如 UU 远程、ToDesk 等）免费版往往限制在 1080p / 30fps，高分辨率和高刷新率需要持续按月付费；而自建传统中转服务器又面临高额的公网带宽费（4K 120fps 需 50–100+ Mbps 稳定带宽）。

本工作流采用**点对点加密直连 + 双专线容灾**架构，实测落地效果对比：

| 指标 | 商业软件免费版 | 本方案·备用线（EasyTier IPv4） | 本方案·主力线（WireGuard IPv6） |
| :--- | :--- | :--- | :--- |
| **分辨率 / 帧率** | 1080p / 30 FPS | 2560×1600 或 4K / 120–240 FPS | **2560×1600 或 4K / 120–240 FPS** |
| **网络往返延迟 (RTT)** | 视节点而定 | ~20 ms（跨省 IPv4 绕路） | **4–5 ms（单程 2 ms，同城 IPv6 直连）** |
| **网络丢包率** | 视负载而定 | 0.00% | **0.00%** |
| **额外服务器费用** | 高清高刷需会员 | **¥0** | **¥0** |
| **VPN / 梯子流量消耗** | — | **0 字节** | **0 字节** |
| **双向文字 + 无损截图剪贴板** | 内置 | **StreamSync v3.1（0 依赖毫秒同步）** | **StreamSync v3.1（控制面独立承载）** |
| **远程语音输入（虚拟麦克风）** | 内置 | — | **StreamSync v3.1 + VB-CABLE（16kHz VAD 静音门控）** |
| **IPv6 变址 / 换网漫游** | 开箱即用 | **带外控制面常驻，换网全自动接管** | **1 秒本地监听自动热更新 + 纯 IPv4 自动降级/回切** |

---

## 整体架构一览

```mermaid
flowchart LR
    subgraph Client["主控端（家里笔记本 / 平板）"]
        ML["Moonlight 客户端<br/>2560x1600@120Hz / 锁死 10.126.127.1"]
        SS_C["StreamSync v2.1 客户端<br/>1s 本地 IP 监听 + 双向图文剪贴板"]
        WG_C["WireGuard 数据面 wg_v6<br/>10.126.127.2/24"]
        ET_C["EasyTier 控制面 easytier0<br/>10.126.126.2/24"]
        ML ==> WG_C
        SS_C --> ET_C
        SS_C -. "自动热更新 Endpoint" .-> WG_C
    end

    subgraph Net["直连公网（0 中转服务器 / 0 VPN 流量）"]
        V6["IPv6 同城直连口（数据面）<br/>固定端口 51820 双向打洞<br/>往返 4–5 ms（纯 IPv4 网自动降级）"]
        V4["IPv4 点对点直连（带外控制面）<br/>端口 11010<br/>往返 ~20 ms / 全网漫游打底"]
    end

    subgraph Host["被控端（学校 / 公司高性能主机）"]
        WG_H["WireGuard 内核驱动 wg_v6<br/>10.126.127.1/24"]
        ET_H["EasyTier 控制面 easytier0<br/>10.126.126.1/24"]
        FW["防火墙严格隔离<br/>Apollo 仅放行 127 + 显式拦截 126<br/>StreamSync 51821 放行 126/127"]
        AP["Apollo + SudoMaker 虚拟屏<br/>NVENC 硬编 / 120Hz 1:1 锁定"]
        SS_H["StreamSync v2.1 服务端<br/>热更新 wg_v6 + 双向剪贴板"]
        WG_H ==> FW ==> AP
        ET_H --> FW --> SS_H
        SS_H -. "66ms 热更新 Endpoint" .-> WG_H
    end

    WG_C <== "UDP 51820（仅视频流）" ==> V6 <== "UDP 51820" ==> WG_H
    ET_C <-. "UDP 11010（控制/剪贴板）" .-> V4 <-. "UDP 11010" .-> ET_H
```

---

## 六阶段标准可复用工作流（SOP）

```mermaid
flowchart TD
    S0["阶段 0：硬件与网络体检<br/>测上传带宽、公网 IPv4/IPv6、NAT、tracert -4/-6"] --> S1["阶段 1：代理分流防护<br/>Clash Verge TUN 仅管 Fake-IP + 进程 DIRECT"]
    S1 --> S2["阶段 2：被控端串流与防漂移隔离<br/>装 Apollo + 防火墙锁死仅 127 + 显式拦截 126"]
    S2 --> S3["阶段 3：双隧道 + StreamSync 控制面<br/>WireGuard 数据面 + EasyTier 控制面 + 双向剪贴板/1s 自愈"]
    S3 --> S4["阶段 4：主控端配对与手感调优<br/>PIN Pairing + 本地硬件鼠标 + 1:1 刷新率对齐"]
    S4 --> S5["阶段 5：六项定量验收<br/>延迟 / 丢包 / 2s 流量分离 / 防火墙 / 内核路由 / 剪贴板"]
```

---

## 仓库目录导航

| 文件 / 目录 | 内容说明 |
| :--- | :--- |
| [docs/01-network-principles.md](docs/01-network-principles.md) | **零基础科普篇**：大白话讲透 4 类 IP、NAT/防火墙打洞、IPv6 前后缀与临时隐私轮换、控制面/数据面分离与 1 秒自愈原理 |
| [docs/02-deployment-workflow.md](docs/02-deployment-workflow.md) | **六阶段实战部署工作流**：从体检、部署、防漂移锁 127、StreamSync 双向图文剪贴板部署到 6 项定量验收的完整 SOP |
| [docs/03-troubleshooting.md](docs/03-troubleshooting.md) | **踩坑与果冻效应排障手册**：收录 15 个真实踩坑案例（果冻拍频、mDNS 漂移、IPv6 24h 断联、Session 0 剪贴板隔离、在途包漫游回弹等） |
| [configs/](configs/) | **脱敏配置模板**：WireGuard、EasyTier、StreamSync (`host`/`client`)、Clash Verge (`Merge.yaml` / `Script.js`) |
| [scripts/](scripts/) | **运维与守护脚本**：环境体检、IPv6 打洞测速、`stream_sync.py` (v3.1)、防漂移锁 127 脚本、虚拟麦克风配置脚本与健康验收脚本 |

---

## 安全声明

本仓库内所有配置文件和脚本均已做**完全脱敏处理**，不含任何真实公网 IP、私钥或密码。实际部署时请务必：
1. 使用 `wg.exe genkey` / `genpsk` 和强随机字符串自行生成专属密钥；
2. 不要将含真实密钥的 `.conf` / `.toml` 提交到公开仓库（`.gitignore` 已默认排除）；
3. 拥有公网 IP 的主机务必通过防火墙将 Apollo 端口（`47984–48010`）限制为仅允许虚拟局域网访问。
