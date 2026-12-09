# Free 4K/2.5K 120Hz Remote Streaming Guide

> **零基础科普 + 完整可复用工作流**：不买云服务器、不充商业远控会员、不消耗梯子/VPN 流量，基于开源组合 **Apollo + Moonlight + WireGuard (IPv6) + EasyTier (IPv4)** 搭建「同城 4–5 ms 往返（单程 2 ms）+ 2.5K/4K 120–240Hz」跨网远程串流系统。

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
| **换网漫游能力** | 开箱即用 | **任意 Wi-Fi/热点免配置直连** | 固定常驻网络极速直连 |

---

## 整体架构一览

```mermaid
flowchart LR
    subgraph Client["主控端（家里笔记本 / 平板）"]
        ML["Moonlight 客户端<br/>2560x1600@120Hz / 硬件解码"]
        WG_C["WireGuard 虚拟网卡 wg_v6<br/>10.126.127.2/24"]
        ET_C["EasyTier 虚拟网卡 easytier0<br/>10.126.126.2/24"]
        ML --> WG_C
        ML -. "出门换网备用" .-> ET_C
    end

    subgraph Net["直连公网（0 中转服务器 / 0 VPN 流量）"]
        V6["IPv6 同城直连口<br/>固定端口 51820 双向打洞<br/>往返 4–5 ms"]
        V4["IPv4 点对点直连<br/>端口 11010<br/>往返 ~20 ms"]
    end

    subgraph Host["被控端（学校 / 公司高性能主机）"]
        WG_H["WireGuard 内核驱动 wg_v6<br/>10.126.127.1/24"]
        ET_H["EasyTier 虚拟网卡 easytier0<br/>10.126.126.1/24"]
        FW["Windows 防火墙隔离<br/>Apollo 仅对虚拟内网开放"]
        AP["Apollo 服务端 + SudoMaker 虚拟屏<br/>NVENC 硬编 / 120Hz 1:1 锁定"]
        WG_H --> FW
        ET_H --> FW
        FW --> AP
    end

    WG_C <== "UDP 51820" ==> V6 <== "UDP 51820" ==> WG_H
    ET_C <-. "UDP 11010" .-> V4 <-. "UDP 11010" .-> ET_H
```

---

## 六阶段标准可复用工作流（SOP）

```mermaid
flowchart TD
    S0["阶段 0：硬件与网络体检<br/>测上传带宽、公网 IPv4/IPv6、NAT、tracert -4/-6"] --> S1["阶段 1：代理分流防护<br/>Clash Verge TUN 仅管 Fake-IP + 进程 DIRECT"]
    S1 --> S2["阶段 2：被控端串流与安全隔离<br/>装 Apollo + 防火墙锁死仅虚拟内网访问"]
    S2 --> S3["阶段 3：双隧道部署<br/>WireGuard IPv6 主力线 + EasyTier IPv4 备用线"]
    S3 --> S4["阶段 4：主控端配对与手感调优<br/>PIN Pairing + 本地硬件鼠标 + 1:1 刷新率对齐"]
    S4 --> S5["阶段 5：五项定量验收<br/>延迟 / 丢包 / 2s 网卡流量差值 / 内核路由 / 安全审计"]
```

---

## 仓库目录导航

| 文件 / 目录 | 内容说明 |
| :--- | :--- |
| [docs/01-network-principles.md](docs/01-network-principles.md) | **零基础科普篇**：大白话讲透 4 类 IP、NAT 与防火墙打洞、IPv4 绕路 vs IPv6 直连、Clash 0 流量原理、实体屏自动黑屏原理 |
| [docs/02-deployment-workflow.md](docs/02-deployment-workflow.md) | **六阶段实战部署工作流**：从体检、部署、配对、3 种实体屏策略选择到 5 项定量验收的完整可复用 SOP |
| [docs/03-troubleshooting.md](docs/03-troubleshooting.md) | **踩坑与果冻效应排障手册**：收录 10 个真实踩坑案例（144Hz→120fps 拍频果冻、扩展空副屏、BOM/10022/MTU 等） |
| [configs/](configs/) | **脱敏配置模板**：WireGuard、EasyTier、Clash Verge (`Merge.yaml` / `Script.js`) 直接替换占位符即可用 |
| [scripts/](scripts/) | **检测与验收脚本**：环境只读体检、IPv6 固定端口双向打洞测速、端到端健康与 0 VPN 流量验收 |

---

## 安全声明

本仓库内所有配置文件和脚本均已做**完全脱敏处理**，不含任何真实公网 IP、私钥或密码。实际部署时请务必：
1. 使用 `wg.exe genkey` / `genpsk` 和强随机字符串自行生成专属密钥；
2. 不要将含真实密钥的 `.conf` / `.toml` 提交到公开仓库（`.gitignore` 已默认排除）；
3. 拥有公网 IP 的主机务必通过防火墙将 Apollo 端口（`47984–48010`）限制为仅允许虚拟局域网访问。
