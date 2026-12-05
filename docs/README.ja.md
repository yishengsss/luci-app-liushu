<div align="center">

# 流枢 · Liushu

**OpenWrt で端末ごとの通信量を確認し、帯域と接続ポリシーを管理。**

[简体中文](../README.md) · [English](README.en.md) · 日本語

[![License: MIT](https://img.shields.io/badge/License-MIT-2563eb)](../LICENSE)
[![Platform: OpenWrt](https://img.shields.io/badge/Platform-OpenWrt-0284c7)](#インストール)
[![Interface: LuCI](https://img.shields.io/badge/Interface-LuCI-334155)](#主な機能)

[SSH で導入](#ssh-での導入) · [主な機能](#主な機能) · [設定と動作範囲](#設定と動作範囲)

</div>

## 主な機能

| 機能 | 概要 |
| --- | --- |
| 端末管理 | 接続中の端末と接続履歴を個別に表示。端末名、グループ、メモを設定できます。 |
| 通信量の集計 | 管理対象の Wi-Fi インターフェースで IPv4 / IPv6 の通信を端末別に集計。リアルタイム速度、時間別、日別、直近 7 日間の通信量を確認できます。 |
| 端末の一括操作 | 上り・下りの帯域制限、接続の停止・再開、グループ変更を最大 64 台の端末に適用できます。 |
| トラフィック制御 | 端末、グループ、宛先、プロトコル、ポートに応じて最低保証帯域、上限、優先度を設定できます。 |
| ポリシールーティング | DNS から判定したアプリ分類や端末、宛先、時間帯に応じて帯域制限、アクセス制御、IPv4 の出口を設定できます。 |
| ログ | 接続状況、端末の接続・切断、ポリシー変更、DNS 分類、推定したメッセージングアプリの活動を確認できます。 |

LuCI は rpcd / ubus 経由で Python バックエンドと通信します。履歴はルーター上の SQLite に保存します。通信量の計測と固定帯域制限、経路制御には nftables、キューによる帯域制御には Linux tc を使用します。

## インストール

OpenWrt を搭載した F50 で動作を確認しています。他機種では LuCI、rpcd、SQLite 対応の Python 3、netdev ingress / egress に対応した nftables、ip-full、hostapd が必要です。DNS と DHCP の観測には tcpdump を使用します。キューを用いる帯域制御には、ファームウェアに対応する tc、HTB、fq_codel、IFB、flower、mirred が必要です。

### SSH での導入

Git、SSH、tar が使える管理用 PC で実行します。例のアドレスをルーターの管理アドレスに置き換え、SSH 鍵認証を設定してください。

```sh
git clone https://github.com/yishengsss/luci-app-liushu.git
cd luci-app-liushu
./scripts/deploy.sh --check root@192.168.1.1
./scripts/deploy.sh root@192.168.1.1
```

スクリプトは上書き対象をバックアップし、既存の UCI 設定と履歴を保持します。収集サービスと RPC サービスの再起動後、LuCI を更新してサイドバーの **终端与流控** を開いてください。現在の LuCI 画面は中国語です。

既存の端末識別データは保持されます。利用権限のあるデータを導入する場合は `--catalog /path/to/device-identification.json.gz` を指定します。形式は gzip 圧縮 JSON で、MAC プレフィックスを小文字の 16 進数で記載する `vendors` と、指紋の種類ごとの名称を格納する `fingerprints` を含みます。DHCP ホスト名と mDNS の通知から得られる情報は、識別データなしでも利用できます。

### OpenWrt SDK でのビルド

対象ファームウェアに対応した SDK の `package/luci-app-terminal-center` にリポジトリを配置します。`make menuconfig` で `luci-app-terminal-center` を選び、以下を実行します。

```sh
make package/luci-app-terminal-center/compile V=s
```

パッケージ形式は SDK に従います。サービス名は `f50-center`、UCI 設定ファイルは `/etc/config/terminal_center` です。

## 設定と動作範囲

- 既定の論理ネットワークは `lan` と `wan` です。LAN ブリッジ上の hostapd AP を自動検出します。`wifi_interfaces` で対象を指定でき、`lan_network` と `wan_network` も変更できます。設定変更後は `/etc/init.d/f50-center restart` を実行します。
- データベースは `/etc/f50-center/devices.sqlite3` にあります。通信量は 5 分間隔で集計し、日別集計の境界は UTC+8 です。通信量と端末イベントは 90 日間、DNS とメッセージングアプリの活動ログは 7 日間保持します。
- プライベート MAC の変更によって、新しい端末として記録される場合があります。アプリ分類は観測可能な平文 DNS を使用するため、DoH、DoT、共有 IP、IP のみの接続では識別が制限されます。メッセージングアプリの活動は DNS と接続情報から推定します。`record_dns` を `0` にして再起動すると DNS 観測を停止できます。
- 固定帯域制限は設定値を超えるパケットを破棄します。キューによる制御では上りが IFB を共有し、下りの上限は AP ごとに適用されます。出口ポリシーは新規 IPv4 接続に適用されます。`direct_fwmark` を使う前に対応するシステムのルーティングポリシーを設定してください。

## ライセンス

ソースコードは [MIT ライセンス](../LICENSE) で公開しています。別途導入する端末識別データには、それぞれの利用条件が適用されます。
