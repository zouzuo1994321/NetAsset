# NetAsset · 网络空间资产测绘

> 一款面向内网/局域网的网络资产发现、分类、探活与监控工具。支持 Windows 一键 exe 运行，也支持以 Docker 镜像部署到 Linux 服务器（如银河麒麟等国产操作系统），提供 Web 管理后台与可视化大屏。

[![License](https://img.shields.io/badge/license-自定义授权-blue)](https://github.com/zouzuo1994321/NetAsset)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux-lightgrey)](https://github.com/zouzuo1994321/NetAsset)
[![Version](https://img.shields.io/badge/version-2608270006-green)](https://github.com/zouzuo1994321/NetAsset)

---

## 一、界面预览

> 以下为界面布局示意图（深色主题），实际运行效果一致。

**登录页**

![登录页](docs/screenshots/login.svg)

**大屏首页（统计卡片 / 拓扑 / 资产排行 / 流量监控）**

![大屏首页](docs/screenshots/dashboard.svg)

**资产管理（列表 / 扫描 / 导出）**

![资产管理](docs/screenshots/assets.svg)

---

## 二、功能特性

- **网段资产测绘**：输入网段（如 `192.168.1.0/24`）自动发现在线 IP、开放端口与设备指纹（Windows 平台）。
- **资产台账管理**：资产增删改查、批量导入/导出、设备类型自动分类、所属区域/位置、标签与备注。
- **设备类型自动识别**：基于端口、关键字、MAC OUI 规则库自动归类（服务器 / 交换机 / 摄像头 / 打印机 / PC 等）；手动设定优先于自动规则。
- **网络拓扑视图**：按网段聚类的拓扑示意图，直观呈现资产分布与层级。
- **资产探活**：支持 ICMP Ping 与 TCP 端口探测（跨平台，Linux 下 `ping` 失败自动回退 TCP），实时刷新在线/离线状态。
- **探活计划**：内置"默认规则"（每小时全量探活），支持可视化编排定时任务；手动规则优先级高于计划规则。
- **本机状态监控**：CPU、内存、开机时长、实时上下行流量（Windows 走 PowerShell/CIM，Linux 走 `/proc`，国产系统可用）。
- **可视化大屏**：可编辑标题、实时监控呼吸灯、右对齐中文时钟、统计卡片、流量趋势曲线。
- **规则管理**：设备类型规则（port / keyword / mac_oui 可增删改）+ 网段→区域规则（CIDR→标签）。
- **位置管理**：多层级位置树，资产归属到具体位置节点。
- **报告导出**：一键导出 Excel 资产报表（openpyxl）。
- **用户与权限**：账号登录（session 鉴权），默认 `admin / admin123`。
- **日志审计**：操作 / 登录 / 运行 / 探活四类日志，自动清理 90 天前数据。
- **双形态交付**：Windows 单文件 exe（双击即用）+ Docker 镜像（跨平台部署），两端同源同步。

---

## 三、技术架构

```mermaid
flowchart LR
    subgraph Client[浏览器 / 大屏]
        UI[原生 HTML/CSS/JS 单页应用]
    end
    subgraph Server[后端 Flask]
        API[REST API]
        ENG[engine 扫描/探活]
        SCH[scheduler 计划任务]
        HOST[hostinfo 本机监控]
        DB[(SQLite)]
    end
    UI -->|HTTP / session| API
    API --> ENG & SCH & HOST & DB
    ENG --> NET[(网络/网段)]
    HOST --> OS[本机 /proc · CIM]
```

- **后端**：Flask（REST API + 单页前端）、APScheduler（后台计划）、openpyxl（Excel 导出）、SQLite（WAL 持久化）。
- **前端**：纯原生 HTML/CSS/JS 单页应用，无 CDN 依赖，完全离线可用。
- **打包**：PyInstaller `--onefile --noconsole`，产物为单文件 `NetAsset.exe`。
- **跨平台**：`hostinfo` / `ping` 按 `platform.system()` 分支，Windows 与 Linux（含银河麒麟等国产系统）均可运行核心功能。

> ⚠️ **平台限制说明**
> - 网段资产测绘依赖 Windows 的 `arp` / `ipconfig` / `route` 等命令，**在 Linux 容器内不可用**（容器无宿主机网段视角，属预期行为）。
> - 本机状态、流量监控、资产探活、Web 管理、规则、报表等功能在 **Windows 与 Docker/Linux 下均可用**。

---

## 四、快速开始

### 方式一：Windows 一键运行（推荐）

1. 从 Release 下载或获取 `NetAsset.exe`。
2. 双击运行，程序会自动寻找空闲端口（默认 5000）并打开浏览器。
3. 使用默认账号登录：`admin / admin123`（首次使用后请务必修改密码）。

> 数据持久化在 exe 同级 `data/` 目录（`netprobe.db` 与 `reports/`）。

### 方式二：Docker 部署（Linux / 银河麒麟等）

```bash
# 1. 构建镜像
docker build -t netasset:latest .

# 或一键构建并导出标准 tar 归档（Windows 用户可双击 docker-build-and-save.bat）
docker save -o NetAsset-docker-image.tar netasset:latest

# 2. 运行（数据持久化到宿主 ./data）
docker run -d --name netasset \
  -p 5000:5000 \
  -v "$PWD/data:/app/data" \
  netasset:latest

# 3. 浏览器访问 http://<服务器IP>:5000
```

也可使用 `docker-compose.yml`：

```bash
docker compose up -d
```

> 容器内监听 `0.0.0.0:5000`，不自动打开浏览器。数据卷挂载到 `/app/data`，重启不丢失。

### 方式三：源码运行（开发）

```bash
git clone https://github.com/zouzuo1994321/NetAsset.git
cd NetAsset
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
# 设置环境变量后启动
set NETASSET_NO_BROWSER=0   # Windows
python -m netprobe.app
```

---

## 五、使用指南

| 模块 | 说明 |
| --- | --- |
| **大屏首页** | 资产统计、拓扑、类型排行、流量趋势；标题可点击编辑，右上角含实时监控呼吸灯与中文时钟；侧边栏小三角可收起以全屏展示。 |
| **资产管理** | 资产列表、添加/编辑/删除、批量操作；「扫描网段」发起资产发现；「导出 Excel」生成报表。 |
| **规则管理** | 维护设备类型识别规则（端口/关键字/MAC OUI）与网段→区域映射规则。 |
| **位置管理** | 维护多层级位置树，资产归属到位置节点；删除父节点时子节点自动上移。 |
| **探活计划** | 查看/编辑定时探活任务；手动设定的资产探活规则优先级高于计划。 |
| **报告导出** | 一键导出 Excel 资产明细与统计。 |
| **日志审计** | 操作、登录、运行、探活四类日志查询；系统每日清理 90 天前记录。 |
| **用户管理** | 账号维护（建议立即修改默认密码）。 |

---

## 六、配置说明

可通过环境变量覆盖默认行为：

| 变量 | 说明 | 默认值 |
| --- | --- | --- |
| `NETASSET_HOST` | 监听地址 | `0.0.0.0`（exe 本地为 `127.0.0.1`） |
| `NETASSET_PORT` | 监听端口 | `5000` |
| `NETASSET_NO_BROWSER` | 设为 `1` 禁止自动打开浏览器 | `0` |
| `NETASSET_DATA_DIR` | 数据目录（Docker 须与挂载卷一致） | exe 同级 `data/`；容器内 `/app/data` |

---

## 七、目录结构

```
NetAsset/
├── netprobe/                # 源码包
│   ├── app.py               # 主程序 / 路由 / 打包入口
│   ├── db.py                # 数据库 schema 与日志
│   ├── engine.py            # 扫描 / 探活 / 任务进度
│   ├── hostinfo.py          # 跨平台本机状态监控
│   ├── rules.py             # 设备分类规则
│   ├── reports.py           # Excel 导出
│   ├── scheduler.py         # 探活计划（APScheduler）
│   ├── static/              # 前端静态资源 (app.js / style.css / logo.png)
│   └── templates/           # 单页前端 index.html
├── Dockerfile               # Docker 构建
├── docker-compose.yml       # 编排（含数据卷）
├── docker-build-and-save.bat# Windows 一键构建并导出 tar
├── _build_wrap.py           # PyInstaller 构建封装（含版本留档）
├── requirements.txt
├── logo.ico / logo.png
└── README.md
```

---

## 八、版本规则

版本号格式：`YYMMDD` + 当日迭代序号 4 位。

- 例：`2608270006` = 2026-08-27 第 6 次迭代。
- 常量定义于 `netprobe/app.py` 的 `VERSION`，通过 `/api/me`、`/api/dashboard` 暴露，显示在侧边栏 `NetAsset` 下方。
- 每次迭代递增末 4 位，并重新打包 exe / 重新 build Docker 镜像；构建脚本会自动生成 `NetAsset_v<版本号>.exe` 留档副本。

---

## 九、开发路线图

- [ ] 大网段端口扫描性能优化（可选 nmap 引擎 / 并发调优）
- [ ] 真实网关/交换机级联拓扑发现
- [ ] 设备指纹增强（SNMP / NetBIOS / MAC OUI 库）
- [ ] 拓扑图 PNG 导出、周报趋势图

欢迎 Issue 与 PR。

---

## 十、许可证与版权声明

本项目采用 **自定义授权**。

- **商业转载 / 商用**：请联系作者获得授权。
- **非商业转载**：请注明出处。

> **版权声明**
>
> 商业转载请联系作者获得授权，非商业转载请注明出处。
>
> 作者：肆月Aperture
> 项目地址：<https://github.com/zouzuo1994321/NetAsset>

---

Copyright © 2026 肆月Aperture
