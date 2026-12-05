#!/bin/sh
set -eu

[ "$(id -u)" -eq 0 ] && [ -r /etc/openwrt_release ] || {
    echo '目标必须是 OpenWrt，且使用 root 登录。' >&2
    exit 1
}
for binary in python3 nft ip ubus uci; do
    command -v "$binary" >/dev/null || { echo "缺少依赖: $binary" >&2; exit 1; }
done
[ -x /etc/init.d/rpcd ] && [ -r /www/luci-static/resources/luci.js ]
python3 -c 'import sqlite3; sqlite3.connect(":memory:").close()'
nft -j list tables >/dev/null
ubus list network.interface >/dev/null
echo 'OpenWrt 基础依赖检查通过。'
[ "$1" != check ] || exit 0

stage=$1
python3 -B - "$stage" <<'PY'
import ast
import gzip
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
for file in root.rglob('*.py'):
    ast.parse(file.read_text(), filename=str(file))
for file in root.rglob('*.json'):
    json.loads(file.read_text())
catalog = root / 'usr/libexec/f50-center/device-identification.json.gz'
if catalog.exists():
    with gzip.open(catalog, 'rt', encoding='utf-8') as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or any(not isinstance(data.get(key), dict) for key in ('vendors', 'fingerprints')):
        raise SystemExit('设备识别库格式有误')
PY

umask 077
backup=$(mktemp -d /root/liushu-backup.XXXXXX)
cd "$stage"
find etc usr www -type f | sort > "$backup/files"
while IFS= read -r file; do
    if [ -f "/$file" ]; then
        mkdir -p "$backup/$(dirname "$file")"
        cp -p "/$file" "$backup/$file"
    fi
done < "$backup/files"
echo "原有部署文件备份: $backup"

while IFS= read -r file; do
    if [ "$file" = etc/config/terminal_center ] && [ -e "/$file" ]; then
        continue
    fi
    mkdir -p "/$(dirname "$file")"
    cp -p "$file" "/$file.liushu-new"
    mv -f "/$file.liushu-new" "/$file"
done < "$backup/files"

/etc/init.d/f50-center enable
/etc/init.d/f50-center restart
/etc/init.d/rpcd restart
rm -f /tmp/luci-indexcache /tmp/luci-indexcache.*
tries=0
until ubus list f50.center | grep -qx f50.center &&
      ubus call service list '{"name":"f50-center"}' | grep -q '"running": true'; do
    tries=$((tries + 1))
    [ "$tries" -lt 10 ] || { echo "服务检查失败，请检查日志。备份: $backup" >&2; exit 1; }
    sleep 1
done
echo '流枢部署完成。请刷新 LuCI，打开「终端与流控」。'
