<div align="center">

# 流枢 · Liushu

**在 OpenWrt 上看清每台设备用了多少流量，并为它设定网络策略。**

简体中文 · [English](docs/README.en.md) · [日本語](docs/README.ja.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-2563eb)](LICENSE)
[![Platform: OpenWrt](https://img.shields.io/badge/Platform-OpenWrt-0284c7)](#安装)
[![Interface: LuCI](https://img.shields.io/badge/Interface-LuCI-334155)](#功能)

[快速安装](#ssh-自动部署) · [已有版本升级](#已有版本升级) · [功能一览](#功能) · [配置与识别范围](#配置与识别范围)

</div>

## 日常使用

- **查用量** · 打开当前终端列表，按设备查看实时速率和当天用量，也可查询历史终端的每日流量。
- **控带宽** · 分别设置上传、下载上限，也可以勾选多台设备统一限速、分组、暂停或恢复网络。
- **配策略** · 为设备、分组或匹配到的应用设置优先级、接入规则和 IPv4 出口。

采集、存储和策略执行均在路由器上完成。

## 功能

| 模块 | 能力 |
| --- | --- |
| 终端管理 | 默认显示当前接入终端，历史接入单独查看。支持设备别名、分组、备注及七日流量明细。 |
| 流量统计 | 按受管 Wi-Fi 接口和终端 MAC 统计 IPv4 / IPv6 流量，展示实时速率、每日用量及小时分布。 |
| 设备管控 | 分别设置上传和下载上限、暂停或恢复网络。一次可对最多 64 台设备限速、解除限速、调整分组或切换网络状态。 |
| 智能流控 | 按设备、分组、网段和协议端口匹配，配置带宽保底、最高速率及优先级。 |
| 应用与策略 | 基于普通 DNS 响应和内置域名分类匹配应用，可按目标、时段及终端配置限速、接入动作和 IPv4 出口。 |
| 日志中心 | 查询连接、终端上下线和管控事件、DNS 分类以及推断的 IM 活动。 |

## 安装

目前在 F50 的 OpenWrt 固件上验证过。其他机型需要 LuCI、rpcd、Python 3（含 SQLite）、nftables 的 netdev ingress / egress 支持、ip-full 及 hostapd。DNS 和 DHCP 观测使用 tcpdump。智能流控还需要 tc 和与当前固件匹配的 HTB、fq_codel、IFB、flower、mirred 模块。基础环境检查通过后，仍需按实际无线接口和内核配置验证功能。

### SSH 自动部署

在管理电脑上准备 Git、SSH 和 tar，并确保可以使用 SSH 密钥登录路由器。将下例中的地址替换为路由器管理地址。

```sh
git clone https://github.com/yishengsss/luci-app-liushu.git
cd luci-app-liushu
./scripts/deploy.sh --check root@192.168.1.1
./scripts/deploy.sh root@192.168.1.1
```

脚本备份将被覆盖的文件，保留已有 UCI 配置和历史数据库，随后启用并重启采集服务，重新加载 LuCI RPC 接口。终端输出会显示路由器上的备份目录。SSH 安装后，刷新 LuCI，从侧栏进入「终端与流控」。使用 APK 或 IPK 管理的环境建议采用下文的 SDK 构建方式升级。

可通过 `--catalog /path/to/device-identification.json.gz` 导入有权限使用的识别库。未指定该选项时，已有识别库会保留。新安装可直接使用 DHCP 主机名与 mDNS 自报信息，厂商前缀和型号指纹匹配需要本地库。识别库格式为 gzip 压缩 JSON，包含 `vendors`（以小写十六进制前缀为键）与 `fingerprints`（指纹类别到名称映射）两个对象。

### OpenWrt SDK 构建

将仓库放入与目标固件匹配的 SDK 目录 `package/luci-app-terminal-center`，在 `make menuconfig` 中选中 `luci-app-terminal-center`，再执行：

```sh
make package/luci-app-terminal-center/compile V=s
```

包格式由 SDK 决定。安装位置和旧版兼容，服务名为 `f50-center`，配置位于 `/etc/config/terminal_center`。

## 已有版本升级

F50 的 LAN 转接网口支持已打包进 **1.2.1**。已通过 APK 安装的 F50 用户可以直接下载新版。通过 SSH 脚本安装的用户可按下面的命令更新源码。

[下载 F50 1.2.1 APK](https://github.com/yishengsss/luci-app-liushu/releases/download/v1.2.1/luci-app-terminal-center-1.2.1-r1.apk) · [发布说明和 SHA256 校验](https://github.com/yishengsss/luci-app-liushu/releases/tag/v1.2.1)

### 1. 选择升级方式

| 当前安装方式 | 升级方式 |
| --- | --- |
| SSH 脚本部署 | 在管理电脑更新源码，再运行部署脚本。 |
| APK 安装 | 常规升级使用更高版本 APK。需要立即使用尚未打包的 LAN 修复时，可以用 SSH 脚本覆盖插件文件。APK 包管理器仍会显示旧的包版本，后续安装 APK 会以该包内的版本为准。 |

### 2. 用 SSH 升级到当前源码

在管理电脑上执行。将 `192.168.1.1` 替换为路由器管理地址，先确认能使用 SSH 密钥登录 `root`。

首次下载源码时执行：

```sh
git clone https://github.com/yishengsss/luci-app-liushu.git
cd luci-app-liushu
```

已经有源码时，在仓库目录更新：

```sh
git switch main
git pull --ff-only
```

检查并升级：

```sh
./scripts/deploy.sh --check root@192.168.1.1
./scripts/deploy.sh root@192.168.1.1
```

脚本保留现有的 `/etc/config/terminal_center`、设备与流量数据库、现有识别库，并在路由器上备份被覆盖的文件。记下脚本输出的 `/root/liushu-backup.*` 路径。升级会重启流枢采集服务和 LuCI RPC 服务，页面短暂中断后刷新即可。

### 3. 用新版 APK 升级

从 [GitHub Releases](https://github.com/yishengsss/luci-app-liushu/releases) 下载比已装版本更新的 APK 及 `SHA256SUMS`，先在下载目录运行 `shasum -a 256 -c SHA256SUMS` 校验。把 APK 上传到路由器 `/tmp`，将命令中的文件名替换成实际文件名。

```sh
apk add --allow-untrusted /tmp/luci-app-terminal-center-1.2.1-r1.apk
/etc/init.d/f50-center enable
/etc/init.d/f50-center restart
/etc/init.d/rpcd restart
```

`--allow-untrusted` 用于安装 GitHub 发布的 APK。使用 opkg 的固件需要对应 SDK 构建的 IPK。

### 4. 验证转接网口

1. 确认转接网口属于 OpenWrt 的 **LAN 网桥**。F50 上可能显示为 `usb0`，接口名以实际设备为准。
2. 打开 LuCI 的 **终端与流控 → 终端管理 → 采集诊断**。确认转接网口在受管接口中，且已读取 nftables 收发计数。
3. 从转接网口接入一台终端并产生实际流量，然后在「当前接入」核对设备和日用量。测试限速或暂停时，选择一台测试设备，完成后解除限速或恢复网络。

如果设备能上网但没出现，确认转接设备工作在桥接模式。经过下游 NAT 的设备会以 OpenWrt 能直接看到的上游设备身份出现。如果设备只是不活跃，先访问网页再刷新列表。

### 5. 查看故障信息

在路由器上查看采集进程和最近日志：

```sh
ubus call service list '{"name":"f50-center"}'
logread -e f50-center
```

升级后若需要恢复旧代码，SSH 脚本输出的备份目录按路由器原路径保存被替换的文件。应先核对备份和当前版本，再恢复对应文件并重启服务。APK 安装的用户也可以使用此前保存的 APK 回退。

### 日志中心提示 `f50.center/journal Object not found`

在出现报错的路由器上通过 SSH 执行：

```sh
ubus -v list f50.center
ubus call f50.center journal '{"kind":"terminal","query":"","mac":""}'
```

- 如果找不到 `f50.center` 或列表缺少 `journal`，先检查 `ls -l /usr/libexec/rpcd/f50.center`。如果文件存在且可执行，运行 `/etc/init.d/rpcd restart`，等待几秒后重复检查，再重新登录 LuCI。
- 如果文件缺失，或重启后仍没有 `journal`，按上面的升级步骤重新部署与当前页面匹配的版本。
- 如果 SSH 调用成功而页面仍报错，重新登录 LuCI 并刷新。反馈时附上固件版本、流枢安装版本，以及第一条命令的输出即可。第二条命令会返回实际设备日志，无需公开。

## 配置与识别范围

- 默认使用 `lan` 和 `wan`，从 LAN 网桥发现 hostapd AP。可用 `wifi_interfaces` 指定受管无线接口，或按需修改 `lan_network` 和 `wan_network`。修改后运行 `/etc/init.d/f50-center restart`。
- 日账按北京时间计算，流量聚合使用 5 分钟数据桶。设备流量及终端事件保留 90 天，DNS 与 IM 活动保留 7 天。设备数据库位于 `/etc/f50-center/devices.sqlite3`。
- 私有 MAC 变化后可能产生新记录。应用分类依赖可见的普通 DNS，DoH、DoT、共享 IP 及纯 IP 应用可能无法分类。IM 活动来自 DNS 和连接记录的推断，无法验证账号登录状态。可将 `record_dns` 设为 `0` 后重启服务以关闭 DNS 采集。
- 固定设备限速基于 nftables 超速丢包。智能流控的上行共用 IFB，下行总量按每个 AP 分别生效。分流适用于新建 IPv4 连接。使用 `direct_fwmark` 时，需提前配置相应系统策略路由。

## 技术组成

| 层 | 实现 |
| --- | --- |
| 管理界面 | LuCI 页面通过 rpcd / ubus 读取统计和提交策略。 |
| 采集与存储 | Python 服务采集无线侧计数及设备发现信息，SQLite 保存历史。 |
| 流量执行 | nftables 处理计数、固定限速和分流，Linux tc 执行队列流控。 |

## 许可证

项目源码采用 [MIT 许可证](LICENSE)。自行导入的设备识别数据遵循其各自的授权条款。
