#!/bin/sh
set -eu

usage() {
    echo '用法: scripts/deploy.sh [--check] [--catalog FILE] root@ROUTER'
}

check=0
catalog=
while [ "$#" -gt 0 ]; do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --check) check=1; shift ;;
        --catalog)
            [ "$#" -ge 2 ] || { usage >&2; exit 2; }
            catalog=$2
            shift 2 ;;
        -*) usage >&2; exit 2 ;;
        *) break ;;
    esac
done
[ "$#" -eq 1 ] || { usage >&2; exit 2; }
target=$1
case "$target" in root@?*) ;; *) usage >&2; exit 2 ;; esac

source_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
if [ "$check" -eq 1 ]; then
    ssh -o BatchMode=yes "$target" 'sh -s -- check' < "$source_dir/scripts/install-router.sh"
    exit
fi

stage=$(mktemp -d)
remote_stage=
cleanup() {
    rm -rf "$stage"
    if [ -n "$remote_stage" ]; then
        ssh -o BatchMode=yes "$target" "rm -rf '$remote_stage'" || :
    fi
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

stage_file() {
    mkdir -p "$stage/$(dirname "$2")"
    cp "$1" "$stage/$2"
    chmod "$3" "$stage/$2"
}
for file in center.py connections.py dhcp_identity.py mdns_identity.py traffic.py smart.py applications.py device_catalog.py; do
    stage_file "$source_dir/backend/$file" "usr/libexec/f50-center/$file" 644
done
if [ -n "$catalog" ]; then
    gzip -t "$catalog"
    stage_file "$catalog" usr/libexec/f50-center/device-identification.json.gz 644
fi
stage_file "$source_dir/openwrt/f50-center.init" etc/init.d/f50-center 755
stage_file "$source_dir/openwrt/terminal_center.config" etc/config/terminal_center 600
stage_file "$source_dir/openwrt/f50.center.rpc" usr/libexec/rpcd/f50.center 755
stage_file "$source_dir/openwrt/luci-app-f50-center-menu.json" usr/share/luci/menu.d/luci-app-f50-center.json 644
stage_file "$source_dir/openwrt/luci-app-f50-center-acl.json" usr/share/rpcd/acl.d/luci-app-f50-center.json 644
for file in f50-center.js f50-center.css; do
    stage_file "$source_dir/luci/$file" "www/luci-static/resources/view/$file" 644
done
for page in traffic smart journal; do
    stage_file "$source_dir/luci/f50-$page.js" "www/luci-static/resources/view/terminal-center/$page.js" 644
done

COPYFILE_DISABLE=1 tar -C "$stage" -cf "$stage.bundle" .
mv "$stage.bundle" "$stage/bundle.tar"
remote_stage=$(ssh -o BatchMode=yes "$target" 'mktemp -d /tmp/liushu.XXXXXX')
case "$remote_stage" in /tmp/liushu.*) ;; *) exit 1 ;; esac
ssh -o BatchMode=yes "$target" "tar -xf - -C '$remote_stage'" < "$stage/bundle.tar"
ssh -o BatchMode=yes "$target" "sh -s -- '$remote_stage'" < "$source_dir/scripts/install-router.sh"
