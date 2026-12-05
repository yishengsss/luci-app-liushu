<div align="center">

# Liushu · 流枢

**See how much traffic each device uses and manage its network policy on OpenWrt.**

[简体中文](../README.md) · English · [日本語](README.ja.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-2563eb)](../LICENSE)
[![Platform: OpenWrt](https://img.shields.io/badge/Platform-OpenWrt-0284c7)](#installation)
[![Interface: LuCI](https://img.shields.io/badge/Interface-LuCI-334155)](#features)

[Quick install](#deploy-over-ssh) · [Features](#features) · [Configuration and scope](#configuration-and-scope)

</div>

## Features

| Area | What you can do |
| --- | --- |
| Device inventory | View connected devices by default, browse connection history separately, and assign aliases, groups, and notes. |
| Traffic accounting | See live rates and hourly, daily, and seven-day usage by Wi-Fi client. Accounting covers IPv4 and IPv6 traffic observed on managed interfaces. |
| Device controls | Set separate upload and download limits, pause or resume access, or apply limits and groups to up to 64 devices at once. |
| Traffic shaping | Set guaranteed rates, ceilings, and priorities with rules for devices, groups, destinations, protocols, and ports. |
| Policy routing | Use DNS-based application categories, device groups, destinations, and schedules to set limits, apply access rules, or select an IPv4 egress. |
| Activity logs | Inspect connections, device presence, policy changes, DNS categories, and inferred messaging activity. |

The LuCI interface communicates with the Python backend through rpcd and ubus. SQLite stores history on the router. nftables provides traffic accounting, fixed rate limits, and routing rules. Linux tc handles queue-based shaping.

## Installation

Tested on an F50 running OpenWrt. Other devices need LuCI, rpcd, Python 3 with SQLite, nftables netdev ingress and egress support, ip-full, and hostapd. DNS and DHCP observation use tcpdump. Queue-based shaping additionally requires tc and firmware-matched HTB, fq_codel, IFB, flower, and mirred support.

### Deploy over SSH

Run these commands from a computer with Git, SSH, and tar. Replace the example address with your router's management address and use SSH key authentication.

```sh
git clone https://github.com/yishengsss/luci-app-liushu.git
cd luci-app-liushu
./scripts/deploy.sh --check root@192.168.1.1
./scripts/deploy.sh root@192.168.1.1
```

The script backs up files it will replace, preserves existing UCI settings and history, and restarts the collector and RPC service. Refresh LuCI and open **终端与流控** in the sidebar. The documentation is multilingual. The LuCI interface currently uses Chinese.

An existing device identification catalog is preserved. To install a catalog you have permission to use, pass `--catalog /path/to/device-identification.json.gz`. The gzip-compressed JSON uses two objects, `vendors` for lowercase hexadecimal MAC prefixes and `fingerprints` for device names grouped by fingerprint type. DHCP hostnames and mDNS announcements are available without a catalog.

### Build with the OpenWrt SDK

Place the repository in `package/luci-app-terminal-center` inside the SDK that matches your firmware. Select `luci-app-terminal-center` in `make menuconfig` and build:

```sh
make package/luci-app-terminal-center/compile V=s
```

The SDK determines the package format. The service is `f50-center` and its UCI configuration is `/etc/config/terminal_center`.

## Configuration and scope

- The default logical networks are `lan` and `wan`. Liushu discovers hostapd access points on the LAN bridge. Set `wifi_interfaces` to select interfaces explicitly, or change `lan_network` and `wan_network`. Restart with `/etc/init.d/f50-center restart`.
- The database is `/etc/f50-center/devices.sqlite3`. Traffic uses five-minute buckets and daily totals follow China Standard Time (UTC+8). Usage and device events are retained for 90 days. DNS and messaging activity records are retained for seven days.
- Private MAC changes can create new device entries. Application matching uses visible plaintext DNS, so DoH, DoT, shared addresses, and IP-only connections can limit coverage. Messaging activity is inferred from DNS and connection records. Set `record_dns` to `0` and restart to disable DNS observation.
- Fixed rate limits drop packets that exceed the configured threshold. Queue-based upstream shaping shares an IFB, and the downstream ceiling applies per access point. Egress policies apply to new IPv4 connections. Configure the matching system routing policy before using `direct_fwmark`.

## License

Project source code is available under the [MIT License](../LICENSE). Imported identification data remains subject to its own terms.
