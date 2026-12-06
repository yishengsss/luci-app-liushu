# 流枢升级教程

本教程适用于已经在 OpenWrt 上运行流枢的用户。F50 的 LAN 转接网口支持从提交 [26c1dad](https://github.com/yishengsss/luci-app-liushu/commit/26c1dad) 开始提供。**现有 1.2.0 Release APK 早于这项改动**，需要升级 LAN 网口功能时，请使用下面的源码部署方式，或安装明确包含该改动的新版本 APK。

## 1. 选择升级方式

| 当前安装方式 | 升级方式 |
| --- | --- |
| SSH 脚本部署 | 在管理电脑更新源码，再运行部署脚本。 |
| APK 安装 | 常规升级使用更高版本 APK。需要立即使用尚未打包的 LAN 修复时，可以用 SSH 脚本覆盖插件文件。APK 包管理器仍会显示旧的包版本，后续安装 APK 会以该包内的版本为准。 |

## 2. 用 SSH 升级到当前源码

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

## 3. 用新版 APK 升级

从 [GitHub Releases](https://github.com/yishengsss/luci-app-liushu/releases) 下载比已装版本更新的 APK 及 `SHA256SUMS`，先在下载目录运行 `shasum -a 256 -c SHA256SUMS` 校验。把 APK 上传到路由器 `/tmp`，将命令中的文件名替换成实际文件名。

```sh
apk add --allow-untrusted /tmp/下载的文件名.apk
/etc/init.d/f50-center enable
/etc/init.d/f50-center restart
/etc/init.d/rpcd restart
```

`--allow-untrusted` 用于安装 GitHub 发布的 APK。使用 opkg 的固件需要对应 SDK 构建的 IPK。

## 4. 验证转接网口

1. 确认转接网口属于 OpenWrt 的 **LAN 网桥**。F50 上可能显示为 `usb0`，接口名以实际设备为准。
2. 打开 LuCI 的 **终端与流控 → 终端管理 → 采集诊断**。确认转接网口在受管接口中，且已读取 nftables 收发计数。
3. 从转接网口接入一台终端并产生实际流量，然后在「当前接入」核对设备和日用量。测试限速或暂停时，选择一台测试设备，完成后解除限速或恢复网络。

如果设备能上网但没出现，确认转接设备工作在桥接模式。经过下游 NAT 的设备会以 OpenWrt 能直接看到的上游设备身份出现。如果设备只是不活跃，先访问网页再刷新列表。

## 5. 查看故障信息

在路由器上查看采集进程和最近日志：

```sh
ubus call service list '{"name":"f50-center"}'
logread -e f50-center
```

升级后若需要恢复旧代码，SSH 脚本输出的备份目录按路由器原路径保存被替换的文件。应先核对备份和当前版本，再恢复对应文件并重启服务。APK 安装的用户也可以使用此前保存的 APK 回退。
