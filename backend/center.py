#!/usr/bin/python3
"""F50 terminal inventory, packet accounting and device policy."""
import datetime as dt
import fcntl
import json
import ipaddress
import os
import re
import signal
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from threading import Thread

import traffic
import applications
import smart
from connections import lookup
from device_catalog import mac_identification
from dhcp_identity import decode_hostname, parse_packet
from mdns_identity import discover

DATA = Path('/etc/f50-center')
DATABASE = DATA / 'devices.sqlite3'
METRICS = 'f50_center'
POLICY = 'f50_center_policy'
TZ = dt.timezone(dt.timedelta(hours=8))
MAC = re.compile(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}')
FIELDS = ('up4', 'down4', 'up6', 'down6')
SAMPLE = 10
BUCKET = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices(
 mac TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '',
 alias TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
 ipv4 TEXT NOT NULL DEFAULT '', ipv6 TEXT NOT NULL DEFAULT '', first_seen INTEGER NOT NULL,
 last_seen INTEGER NOT NULL, online INTEGER NOT NULL DEFAULT 0, upload INTEGER NOT NULL DEFAULT 0,
 download INTEGER NOT NULL DEFAULT 0, paused INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS device_identity(
 mac TEXT PRIMARY KEY, name_source TEXT NOT NULL, kind_source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage(
 mac TEXT NOT NULL, bucket INTEGER NOT NULL, up4 INTEGER NOT NULL, down4 INTEGER NOT NULL,
 up6 INTEGER NOT NULL, down6 INTEGER NOT NULL, PRIMARY KEY(mac, bucket)
);
CREATE INDEX IF NOT EXISTS usage_bucket ON usage(bucket);
CREATE TABLE IF NOT EXISTS usage_presence(
 mac TEXT NOT NULL, bucket INTEGER NOT NULL, PRIMARY KEY(mac, bucket)
);
CREATE INDEX IF NOT EXISTS usage_presence_bucket ON usage_presence(bucket);
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY, mac TEXT NOT NULL, stamp INTEGER NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS events_device ON events(mac, stamp DESC);
CREATE TABLE IF NOT EXISTS sampler(id INTEGER PRIMARY KEY CHECK(id=1), stamp INTEGER NOT NULL,
 generation TEXT NOT NULL, counters TEXT NOT NULL);
"""


def database():
    conn = sqlite3.connect(DATABASE, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def command(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=5).stdout


def as_json(*args, default=None):
    try:
        return json.loads(command(*args))
    except (OSError, subprocess.SubprocessError, ValueError):
        return default


def nft_submit(rules):
    proc = subprocess.run(['/usr/sbin/nft', '-f', '-'], input='\n'.join(rules) + '\n',
                          capture_output=True, text=True, timeout=5)
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip().splitlines()[0])


def table_exists(name):
    return as_json('/usr/sbin/nft', '-j', 'list', 'table', 'netdev', name) is not None


def configured(key, default=''):
    try:
        return command('uci', '-q', 'get', 'terminal_center.main.' + key).strip() or default
    except (OSError, subprocess.SubprocessError):
        return default


def lan_device():
    network = configured('lan_network', 'lan')
    info = as_json('ubus', 'call', 'network.interface.' + network, 'status', default={})
    return interface_name(info.get('l3_device') or info.get('device') or 'br-' + network)


def interface_name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:@-]{1,15}', value):
        raise ValueError('接口名无效')
    return value


def wifi_interfaces():
    explicit = configured('wifi_interfaces')
    if explicit:
        return sorted({interface_name(device) for device in explicit.split()
                       if Path('/sys/class/net', device).exists()})
    try:
        aps = command('ubus', 'list', 'hostapd.*').splitlines()
    except (OSError, subprocess.SubprocessError):
        return []
    lan = lan_device()
    devices = []
    for item in aps:
        if not item.startswith('hostapd.'):
            continue
        device = interface_name(item.removeprefix('hostapd.'))
        path = Path('/sys/class/net', device, 'master')
        if device == lan or (path.exists() and path.resolve().name == lan):
            devices.append(device)
    return sorted(devices)


def managed_interfaces(wifi=None):
    wireless = set(wifi_interfaces() if wifi is None else wifi)
    lan = Path('/sys/class/net', lan_device())
    bridge_ports = lan / 'brif'
    if not bridge_ports.is_dir():
        return sorted(wireless | ({lan.name} if lan.is_dir() else set()))
    try:
        ports = list(bridge_ports.iterdir())
    except FileNotFoundError:
        return sorted(wireless)
    for port in ports:
        device = Path('/sys/class/net', interface_name(port.name))
        if device.exists() and not (device / 'phy80211').exists() and not (device / 'wireless').exists():
            wireless.add(device.name)
    return sorted(wireless)


def apply_monitor(interfaces):
    rules = [f'delete table netdev {METRICS}'] if table_exists(METRICS) else []
    rules.append(f'add table netdev {METRICS}')
    for field in FIELDS:
        rules.append(f'add set netdev {METRICS} {field} {{ type ether_addr; flags dynamic,timeout; timeout 1d; size 2048; counter; }}')
    for index, device in enumerate(interfaces):
        for prefix, hook, address in [('up', 'ingress', 'saddr'), ('down', 'egress', 'daddr')]:
            chain = f'{prefix}{index}'
            rules.append(f'add chain netdev {METRICS} {chain} {{ type filter hook {hook} device "{device}" priority -480; policy accept; }}')
            for family, protocol in [(4, 'ip'), (6, 'ip6')]:
                rules.append(f'add rule netdev {METRICS} {chain} ether type {protocol} update @{prefix}{family} {{ ether {address} counter }}')
    nft_submit(rules)


def replace_policy(conn):
    rules = [f'delete table netdev {POLICY}'] if table_exists(POLICY) else []
    rows = conn.execute('SELECT mac, upload, download, paused FROM devices WHERE upload OR download OR paused').fetchall()
    if not rows:
        if rules:
            nft_submit(rules)
        return
    links = as_json('ip', '-j', 'addr', 'show', 'dev', lan_device(), default=[])
    addresses = [entry for link in links for entry in link.get('addr_info', [])]
    interfaces = managed_interfaces()
    if not interfaces:
        raise ValueError('没有可管理的 LAN 接口')
    rules.append(f'add table netdev {POLICY}')
    for index, device in enumerate(interfaces):
        for field, hook, mac_field, ip_field, port_field in [
            ('upload', 'ingress', 'saddr', 'daddr', 'dport'),
            ('download', 'egress', 'daddr', 'saddr', 'sport'),
        ]:
            rules.append(f'add chain netdev {POLICY} {field}{index} {{ type filter hook {hook} device "{device}" priority -510; policy accept; }}')
            head = f'add rule netdev {POLICY} {field}{index}'
            for entry in addresses:
                if entry['family'] == 'inet':
                    family = 'ip'
                elif entry['family'] == 'inet6':
                    family = 'ip6'
                else:
                    continue
                rules.append(f'{head} {family} {ip_field} {entry["local"]} tcp {port_field} {{ 22, 80, 443 }} accept')
            for row in rows:
                condition = f'{head} ether {mac_field} {row["mac"]} ether type {{ ip, ip6 }}'
                if row['paused']:
                    rules.append(f'{condition} counter drop comment "pause/{row["mac"]}/{field}"')
                elif row[field]:
                    rules.append(f'{condition} limit rate over {row[field] * 125} bytes/second burst 32 kbytes counter drop comment "limit/{row["mac"]}/{field}"')
    nft_submit(rules)


def read_counters(interfaces):
    payload = as_json('/usr/sbin/nft', '-j', 'list', 'table', 'netdev', METRICS)
    if payload is None:
        return None
    counters = defaultdict(dict)
    generation = None
    hooks = set()
    for item in payload.get('nftables', []):
        if 'table' in item:
            generation = item['table']['handle']
        chain = item.get('chain', {})
        if chain.get('dev'):
            hooks.add((chain['dev'], chain.get('hook')))
        entry = item.get('set', {})
        field = entry.get('name')
        if field not in FIELDS:
            continue
        for wrapped in entry.get('elem', []):
            element = wrapped.get('elem', {})
            mac = element.get('val', '')
            if MAC.fullmatch(mac) and not int(mac[:2], 16) & 1:
                counters[mac][field] = int(element.get('counter', {}).get('bytes', 0))
    if hooks != {(device, hook) for device in interfaces for hook in ('ingress', 'egress')}:
        return None
    boot_id = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
    return f'{boot_id}:{generation}', dict(counters)


def dhcp_names():
    values = {}
    try:
        for line in Path('/tmp/dhcp.leases').read_bytes().splitlines():
            words = line.split()
            if len(words) < 4 or not words[0].isdigit():
                continue
            expiry = int(words[0])
            if expiry and expiry <= time.time():
                continue
            mac = words[1].decode('ascii', 'ignore').lower()
            ip = words[2].decode('ascii', 'ignore')
            if MAC.fullmatch(mac):
                values[mac] = (ip, '' if words[3] == b'*' else decode_hostname(words[3]))
    except FileNotFoundError:
        pass
    return values


def active_clients(interfaces):
    clients = {}
    radios = {}
    response = False
    for device in interfaces:
        stations = as_json('ubus', 'call', 'hostapd.' + device, 'get_clients')
        if stations is None:
            continue
        response = True
        network = as_json('ubus', 'call', 'hostapd.' + device, 'get_status', default={})
        for mac, stats in stations.get('clients', {}).items():
            mac = mac.lower()
            if not (MAC.fullmatch(mac) and stats.get('assoc')):
                continue
            clients[mac] = stats
            radios[mac] = {'ssid': network.get('ssid', ''), 'frequency': network.get('freq'),
                           'channel': network.get('channel'), 'interface': device}
    return (clients if response or not interfaces else None), radios


def record_identity(conn, mac, name_source, kind_source):
    if name_source or kind_source:
        conn.execute("""INSERT INTO device_identity VALUES(?,?,?)
          ON CONFLICT(mac) DO UPDATE SET
          name_source=COALESCE(NULLIF(excluded.name_source,''),name_source),
          kind_source=COALESCE(NULLIF(excluded.kind_source,''),kind_source)""",
                     (mac, name_source, kind_source))


def collect_dhcp():
    with socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_UDP) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, lan_device().encode() + b'\0')
        while True:
            result = parse_packet(listener.recv(4096))
            if not result:
                continue
            mac, name, kind = result
            if not (name or kind):
                continue
            clients, _ = active_clients(wifi_interfaces())
            if mac not in (clients or {}):
                continue
            now = int(time.time())
            with database() as conn:
                conn.execute("""INSERT INTO devices(mac,name,kind,first_seen,last_seen) VALUES(?,?,?,?,?)
                  ON CONFLICT(mac) DO UPDATE SET name=COALESCE(NULLIF(excluded.name,''),name),
                  kind=COALESCE(NULLIF(excluded.kind,''),kind)""", (mac, name, kind, now, now))
                record_identity(conn, mac, 'DHCP 主机名' if name else '', 'DHCP 指纹' if kind else '')


def lan_clients(neighbors):
    return {
        item['lladdr'].lower(): {}
        for item in neighbors
        if MAC.fullmatch(item.get('lladdr', '').lower()) and
        'REACHABLE' in item.get('state', [])
    }


def identities(advertised, neighbors):
    result = defaultdict(dict)
    for item in neighbors:
        mac = item.get('lladdr', '').lower()
        ip = item.get('dst', '')
        if MAC.fullmatch(mac) and ip:
            values = result[mac]
            if ':' not in ip:
                values['ipv4'] = ip
            elif not ip.lower().startswith('fe80:') or 'ipv6' not in values:
                values['ipv6'] = ip
    owners = {values['ipv4']: mac for mac, values in result.items() if values.get('ipv4')}
    for mac, (ip, name) in dhcp_names().items():
        if owners.get(ip, mac) == mac:
            result[mac].setdefault('ipv4', ip)
            result[mac]['name'] = name
            result[mac]['name_source'] = 'DHCP 租约'
    for mac, values in result.items():
        ip = values.get('ipv4')
        dns_sd = advertised.get(ip, {}) if owners.get(ip) == mac else {}
        if not values.get('name') and dns_sd.get('name'):
            values['name'] = dns_sd['name']
            values['name_source'] = 'mDNS 广播'
        if dns_sd.get('kind'):
            values['kind'] = dns_sd['kind']
            values['kind_source'] = 'mDNS 服务或型号指纹'
    return result


def write_runtime(data):
    path = Path('/tmp/f50-center-live.json')
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data))
    os.replace(temporary, path)


def read_runtime():
    try:
        result = json.loads(Path('/tmp/f50-center-live.json').read_text())
        if time.time() - result['stamp'] <= SAMPLE * 3:
            return result
    except (OSError, KeyError, ValueError):
        pass
    return {}


def update(conn, active, facts, deltas, now, absence_known=True):
    known = {row['mac']: row for row in conn.execute('SELECT mac,online,last_seen FROM devices')}
    present = set(deltas)
    if active is not None:
        present.update(active)
    for mac in present:
        state = known.get(mac)
        info = facts.get(mac, {})
        online = int(mac in active) if active is not None else (state['online'] if state else 0)
        conn.execute("""INSERT INTO devices(mac,name,kind,ipv4,ipv6,first_seen,last_seen,online) VALUES(?,?,?,?,?,?,?,?)
          ON CONFLICT(mac) DO UPDATE SET name=COALESCE(NULLIF(excluded.name,''),name),
          kind=COALESCE(NULLIF(excluded.kind,''),kind), ipv4=COALESCE(NULLIF(excluded.ipv4,''),ipv4), ipv6=COALESCE(NULLIF(excluded.ipv6,''),ipv6),
          last_seen=excluded.last_seen, online=excluded.online""",
                     (mac, info.get('name', ''), info.get('kind', ''), info.get('ipv4', ''), info.get('ipv6', ''), now, now, online))
        record_identity(conn, mac, info.get('name_source', ''), info.get('kind_source', ''))
        if online and (not state or not state['online']):
            conn.execute("INSERT INTO events(mac,stamp,action) VALUES(?,?,'online')", (mac, now))
    if active is not None and absence_known:
        for mac, state in known.items():
            if state['online'] and mac not in active:
                conn.execute('UPDATE devices SET online=0 WHERE mac=?', (mac,))
                conn.execute("INSERT INTO events(mac,stamp,action) VALUES(?,?,'offline')", (mac, now))
    bucket = now - now % BUCKET
    for mac, delta in deltas.items():
        conn.execute("""INSERT INTO usage VALUES(?,?,?,?,?,?) ON CONFLICT(mac,bucket) DO UPDATE SET
          up4=up4+excluded.up4, down4=down4+excluded.down4, up6=up6+excluded.up6, down6=down6+excluded.down6""",
                     (mac, bucket, *delta))


def observe_dns():
    while True:
        try:
            for mac, domain, answers in applications.frames(lan_device()):
                with database() as conn:
                    app = applications.classify(domain)
                    live_rules = [rule for rule in traffic.load(conn) if rule.get('app') and
                                  traffic.active(rule, dt.datetime.now(TZ)) and
                                  applications.selector_matches(rule['app'], app)]
                    real = ''
                    direct_rules = [rule for rule in live_rules if rule['route'] == 'direct']
                    groups = traffic_groups(conn) if any(rule.get('group') for rule in direct_rules) else {}
                    if any(client_in_rule(rule, mac, groups) for rule in direct_rules) and any(
                            traffic.fake(address) for address,_ in answers):
                        paths = egress()
                        if paths['direct']:
                            real = applications.real_dns(domain, paths['dns'], paths['mark'])
                    applications.record(conn, mac, domain, answers, real)
                if live_rules and answers:
                    with database() as conn:
                        reconcile_traffic(conn)
        except (OSError, sqlite3.Error, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            print(f'DNS observer: {error}', file=sys.stderr, flush=True)
        time.sleep(4)


def observe_im(conn, facts):
    bind = applications.bindings(conn)
    im_macs = {row['mac'] for row in bind if applications.CATALOG[row['app']][1]=='im'}
    im_macs.update(row['mac'] for row in conn.execute('SELECT mac FROM im_activity WHERE ended=0'))
    if not im_macs:
        return
    macs = {values[key]:mac for mac,values in facts.items() if mac in im_macs
            for key in ('ipv4','ipv6') if values.get(key)}
    result = lookup(macs, limit=512)
    applications.im_tick(conn,result['entries'],macs,result['available'],not result['truncated'])


def journal(conn, args):
    kind = args.get('kind','terminal')
    term = str(args.get('query',''))[:253].strip()
    device = str(args.get('mac','')).lower()
    pattern = '%' + term.lower() + '%'
    clauses = {
        'terminal': ("events","e.stamp","e.action,e.detail","","LOWER(e.action||' '||e.detail)"),
        'dns': ("dns_log","e.stamp","e.domain,e.app,e.address","","LOWER(e.domain||' '||e.app||' '||e.address)"),
        'im': ("im_activity","e.started","e.started,e.seen,e.ended,e.app","","LOWER(e.app)")
    }
    if kind not in clauses:
        raise ValueError('日志类型无效')
    if device:
        check_mac(device)
    table, stamp, columns, _unused, searchable = clauses[kind]
    rows = conn.execute(f"""SELECT {stamp} stamp,e.mac,{columns},
      COALESCE(NULLIF(d.alias,''),NULLIF(d.name,''),e.mac) device
      FROM {table} e LEFT JOIN devices d ON d.mac=e.mac
      WHERE (?='' OR e.mac=?) AND (e.mac LIKE ? OR
      LOWER(COALESCE(d.alias,'')||' '||COALESCE(d.name,'')) LIKE ? OR {searchable} LIKE ?)
      ORDER BY {stamp} DESC,e.id DESC LIMIT 251""",(device,device,pattern,pattern,pattern)).fetchall()
    return {'kind':kind,'records':[dict(row) for row in rows[:250]],'truncated':len(rows)>250,
            'apps':applications.SELECTORS,'observer':configured('record_dns','1')=='1' and bool(shutil.which('tcpdump'))}


def run():
    DATA.mkdir(mode=0o700, exist_ok=True)
    with database() as conn:
        conn.execute('PRAGMA journal_mode=WAL')
        conn.executescript(SCHEMA + applications.SCHEMA)
        conn.execute("UPDATE devices SET name='' WHERE instr(name, char(65533)) > 0")
        if managed_interfaces():
            replace_policy(conn)
        initial = conn.execute('SELECT * FROM sampler WHERE id=1').fetchone()
    Thread(target=collect_dhcp, daemon=True).start()
    if configured('record_dns','1')=='1' and shutil.which('tcpdump'):
        Thread(target=observe_dns,daemon=True).start()
    previous = json.loads(initial['counters']) if initial else {}
    generation = initial['generation'] if initial else None
    sampled = initial['stamp'] if initial else 0
    clean_at = 0
    next_traffic = 0
    next_im = 0
    Path('/tmp/terminal-center-traffic-key').unlink(missing_ok=True)
    renew_discovery = 0
    advertised = {}
    while True:
        started = time.monotonic()
        now = int(time.time())
        if now >= next_traffic:
            try:
                with database() as conn:
                    reconcile_traffic(conn)
                    reconcile_smart(conn)
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
                print(f'Traffic policy: {error}', file=sys.stderr, flush=True)
            next_traffic = now + 10
        wifi_ports = wifi_interfaces()
        interfaces = managed_interfaces(wifi_ports)
        snapshot = read_counters(interfaces) if interfaces else None
        if snapshot is None and interfaces:
            apply_monitor(interfaces)
            with database() as conn:
                replace_policy(conn)
            snapshot = read_counters(interfaces)
        current_generation, counters = snapshot or ('offline', {})
        elapsed = max(now - sampled, 1)
        deltas = {}
        if generation == current_generation:
            for mac, totals in counters.items():
                old = previous.get(mac, {})
                delta = [max(0, totals.get(field, 0) - old.get(field, 0)) for field in FIELDS]
                if any(delta):
                    deltas[mac] = delta
        associated, wifi = active_clients(wifi_ports)
        neighbors = as_json('ip', '-j', 'neigh', 'show', 'dev', lan_device())
        lan = lan_clients(neighbors or [])
        for mac in deltas:
            lan.setdefault(mac, {})
        active = {**lan, **(associated or {})}
        if now >= renew_discovery:
            try:
                advertised = discover(lan_device())
            except OSError:
                advertised = {}
            renew_discovery = now + 60
        facts = identities(advertised, neighbors or [])
        with database() as conn:
            update(conn, active, facts, deltas, now, absence_known=associated is not None and neighbors is not None)
            if snapshot and generation == current_generation and now - sampled <= SAMPLE * 3:
                conn.executemany('INSERT OR IGNORE INTO usage_presence VALUES(?,?)',
                                 ((mac, now - now % BUCKET) for mac in active))
            if now >= next_im:
                observe_im(conn,facts)
                next_im = now + 20
            conn.execute('INSERT OR REPLACE INTO sampler VALUES(1,?,?,?)',
                         (now, current_generation, json.dumps(counters, separators=(',', ':'))))
            if now >= clean_at:
                cutoff = now - 90 * 86400
                conn.execute('DELETE FROM usage WHERE bucket < ?', (cutoff,))
                conn.execute('DELETE FROM usage_presence WHERE bucket < ?', (cutoff,))
                conn.execute('DELETE FROM events WHERE stamp < ?', (cutoff,))
                conn.execute('DELETE FROM dns_binding WHERE expires < ?', (now,))
                conn.execute('DELETE FROM dns_log WHERE stamp < ? OR id < (SELECT COALESCE(MAX(id),0)-20000 FROM dns_log)', (now-7*86400,))
                conn.execute('DELETE FROM im_activity WHERE ended>0 AND ended < ?', (now-7*86400,))
                clean_at = now + 3600
        rates = {mac: [round((delta[0] + delta[2]) * 8 / elapsed),
                       round((delta[1] + delta[3]) * 8 / elapsed)] for mac, delta in deltas.items()}
        signal_data = {mac: value['signal'] for mac, value in (active or {}).items()
                       if isinstance(value.get('signal'), int) and value['signal'] < 0}
        write_runtime({'stamp': now, 'rates': rates, 'wifi': wifi, 'signal': signal_data,
                       'interfaces': interfaces, 'counters_ready': snapshot is not None,
                       'association_ready': bool(wifi_ports) and associated is not None,
                       'neighbor_ready': neighbors is not None,
                       'lan_clients': sorted(lan.keys() - wifi.keys())})
        previous, generation, sampled = counters, current_generation, now
        time.sleep(max(0.1, SAMPLE - (time.monotonic() - started)))


def selected_day(value):
    day = dt.date.fromisoformat(value) if value else dt.datetime.now(TZ).date()
    start = int(dt.datetime.combine(day, dt.time(), TZ).timestamp())
    return day.isoformat(), start


SYSTEM_DOMAIN_HINTS = {
    'Apple': (('push.apple.com',), ('gdmf.apple.com', 'mesu.apple.com'), ('setup.icloud.com',)),
    'Android': (('android.clients.google.com',), ('connectivitycheck.android.com', 'connectivitycheck.gstatic.com'),
                ('mtalk.google.com',)),
}


def system_device_hint(conn, mac, now):
    domains = {row[0] for row in conn.execute(
        'SELECT DISTINCT domain FROM dns_log WHERE mac=? AND stamp>? LIMIT 2048',
        (mac, now - 3 * 86400))}
    candidates = []
    for platform, groups in SYSTEM_DOMAIN_HINTS.items():
        signals = sum(any(domain == suffix or domain.endswith('.' + suffix)
                          for suffix in group for domain in domains) for group in groups)
        if signals >= 2:
            candidates.append(platform)
    return '疑似 ' + candidates[0] + ' 设备' if len(candidates) == 1 else ''


def get_rows(conn, args):
    day, start = selected_day(args.get('date'))
    sql = """SELECT d.*, COALESCE(t.up4,0) up4, COALESCE(t.down4,0) down4,
      COALESCE(t.up6,0) up6, COALESCE(t.down6,0) down6 FROM devices d LEFT JOIN
      (SELECT mac,SUM(up4) up4,SUM(down4) down4,SUM(up6) up6,SUM(down6) down6
      FROM usage WHERE bucket >= ? AND bucket < ? GROUP BY mac) t ON d.mac=t.mac
      ORDER BY d.online DESC, (COALESCE(t.up4,0)+COALESCE(t.down4,0)+COALESCE(t.up6,0)+COALESCE(t.down6,0)) DESC"""
    rows = [dict(row) for row in conn.execute(sql, (start, start+86400))]
    now = int(time.time())
    for row in rows:
        row.update(mac_identification(row['mac']))
        if not row['kind'] and row['online']:
            hint = system_device_hint(conn, row['mac'], now)
            if hint:
                row['kind'] = hint
                row['kind_source'] = '根据近期访问的多个系统服务推测'
    live = read_runtime()
    return {'day': day, 'devices': rows, 'live': {key: live[key] for key in ('stamp','rates','wifi','signal','interfaces','counters_ready','association_ready','neighbor_ready','lan_clients') if key in live}}


def usage_range(conn, args):
    mac = check_mac(args.get('mac'))
    first = dt.date.fromisoformat(args.get('start') or '')
    last = dt.date.fromisoformat(args.get('end') or '')
    count = (last - first).days + 1
    if not 1 <= count <= 90:
        raise ValueError('请选择最多 90 天的有效日期范围')
    _, start = selected_day(first.isoformat())
    end = start + count * 86400
    params = (start, mac, start, end)
    totals = {row['day_index']: row for row in conn.execute("""SELECT (bucket-?)/86400 day_index,
      SUM(up4+up6) upload, SUM(down4+down6) download FROM usage
      WHERE mac=? AND bucket>=? AND bucket<? GROUP BY day_index""", params)}
    observed = dict(conn.execute("""SELECT (bucket-?)/86400 day_index, COUNT(*) FROM usage_presence
      WHERE mac=? AND bucket>=? AND bucket<? GROUP BY day_index""", params))
    days = []
    for index in range(count):
        row = totals.get(index)
        slots = observed.get(index, 0)
        days.append({'date': (first + dt.timedelta(days=index)).isoformat(),
                     'upload': row['upload'] if row else 0, 'download': row['download'] if row else 0,
                     'recorded': row is not None or slots > 0, 'observed_slots': slots})
    return {'days': days}


def get_detail(conn, args):
    mac = check_mac(args.get('mac'))
    day, start = selected_day(args.get('date'))
    week_start = (dt.date.fromisoformat(day) - dt.timedelta(days=6)).isoformat()
    daily = usage_range(conn, {'mac': mac, 'start': week_start, 'end': day})['days']
    hourly = [dict(row) for row in conn.execute("""SELECT CAST((bucket-?)/3600 AS INTEGER) hour,
      SUM(up4) up4,SUM(down4) down4,SUM(up6) up6,SUM(down6) down6 FROM usage
      WHERE mac=? AND bucket >= ? AND bucket < ? GROUP BY hour ORDER BY hour""", (start, mac, start, start+86400))]
    recent = [dict(row) for row in conn.execute("""SELECT stamp,action,detail FROM events
      WHERE mac=? ORDER BY stamp DESC,id DESC LIMIT 60""", (mac,))]
    device = conn.execute('SELECT ipv4,ipv6,online FROM devices WHERE mac=?', (mac,)).fetchone()
    online = device and device['online']
    connections = lookup((device['ipv4'], device['ipv6'])) if online else None
    identity = conn.execute('SELECT name_source,kind_source FROM device_identity WHERE mac=?', (mac,)).fetchone()
    dns_entries = [dict(row) for row in conn.execute(
        'SELECT stamp, domain, app, address FROM dns_log WHERE mac=? ORDER BY stamp DESC, id DESC LIMIT 12', (mac,))]
    return {'hourly': hourly, 'daily': daily, 'events': recent, 'connections': connections,
            'identity': dict(identity) if identity else {}, 'fixed_rules': device_policy_counters(mac),
            'dns_entries': dns_entries}


def device_policy_counters(mac):
    table = as_json('/usr/sbin/nft', '-j', 'list', 'table', 'netdev', POLICY)
    if table is None:
        return None
    counts = {}
    for item in table.get('nftables', []):
        rule = item.get('rule', {})
        comment = rule.get('comment', '').split('/')
        if len(comment) != 3 or comment[1] != mac:
            continue
        key = comment[0] + '/' + comment[2]
        counts[key] = counts.get(key, 0) + sum(
            expr.get('counter', {}).get('packets', 0) for expr in rule.get('expr', []))
    return counts


def check_mac(value):
    if not isinstance(value, str) or not MAC.fullmatch(value.lower()) or value == '00:00:00:00:00:00':
        raise ValueError('设备 MAC 无效')
    return value.lower()


def policy_rates(args):
    rates = tuple(args.get(key, 0) for key in ('upload', 'download'))
    if any(type(rate) is not int or not 0 <= rate <= 1000000 for rate in rates):
        raise ValueError('限速须为 0–1000000 kbps 的整数')
    return rates


def set_limits(conn, args):
    mac = check_mac(args.get('mac'))
    upload, download = policy_rates(args)
    with open('/var/lock/f50-center-policy.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        conn.execute('BEGIN IMMEDIATE')
        existing = conn.execute('SELECT upload,download FROM devices WHERE mac=?', (mac,)).fetchone()
        if not existing:
            raise ValueError('设备已不在数据库')
        if (existing['upload'], existing['download']) != (upload, download):
            conn.execute('UPDATE devices SET upload=?,download=? WHERE mac=?', (upload, download, mac))
            conn.execute('INSERT INTO events(mac,stamp,action,detail) VALUES(?,?,?,?)',
                         (mac, int(time.time()), 'limit',
                          f'上行 {upload} / 下行 {download} kbps' if upload or download else '解除设备限速'))
            commit_policy(conn)
    return {'ok': True}


def set_policy(conn, args):
    mac = check_mac(args.get('mac'))
    values = []
    for key, length in [('alias', 80), ('category', 40), ('note', 300)]:
        value = args.get(key, '')
        if not isinstance(value, str) or len(value) > length:
            raise ValueError('备注或分组过长')
        values.append(value.strip())
    values.extend(policy_rates(args))
    paused = args.get('paused', False)
    if type(paused) is not bool:
        raise ValueError('暂停状态无效')
    with open('/var/lock/f50-center-policy.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        conn.execute('BEGIN IMMEDIATE')
        existing = conn.execute('SELECT paused,upload,download FROM devices WHERE mac=?', (mac,)).fetchone()
        if not existing:
            raise ValueError('设备已不在数据库')
        conn.execute('UPDATE devices SET alias=?,category=?,note=?,upload=?,download=?,paused=? WHERE mac=?',
                     (*values, int(paused), mac))
        action = ('pause' if paused else 'resume') if bool(existing['paused']) != paused else 'policy'
        conn.execute('INSERT INTO events(mac,stamp,action,detail) VALUES(?,?,?,?)',
                     (mac, int(time.time()), action, f'上行 {values[3]} / 下行 {values[4]} kbps'))
        commit_policy(conn)
    return {'ok': True}


def commit_policy(conn):
    try:
        replace_policy(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        replace_policy(conn)
        raise


def batch_devices(conn, args):
    command = args.get('action')
    members = json.loads(args.get('members','[]'))
    group = args.get('category','')
    if command not in ('pause', 'resume', 'group', 'limit') or not isinstance(members, list) or not 1 <= len(members) <= 64:
        raise ValueError('批量操作须选择 1–64 台终端')
    if not isinstance(group, str) or len(group) > 40:
        raise ValueError('分组名称最多 40 字')
    rates = policy_rates(args) if command == 'limit' else None
    macs = sorted({check_mac(mac) for mac in members})
    placeholders = ','.join('?' for _ in macs)
    with open('/var/lock/f50-center-policy.lock','w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        conn.execute('BEGIN IMMEDIATE')
        rows = conn.execute('SELECT mac,paused,category,upload,download FROM devices WHERE mac IN ('+placeholders+')',macs).fetchall()
        if len(rows) != len(macs):
            raise ValueError('部分终端已不在台账，请刷新后重试')
        now = int(time.time())
        changed = 0
        for row in rows:
            mac = row['mac']
            if command == 'group':
                value = group.strip()
                if row['category'] == value:
                    continue
                conn.execute('UPDATE devices SET category=? WHERE mac=?',(value,mac))
                detail = '批量分组 · ' + (value or '未分组')
            elif command == 'limit':
                if (row['upload'], row['download']) == rates:
                    continue
                conn.execute('UPDATE devices SET upload=?,download=? WHERE mac=?', (*rates, mac))
                detail = f'批量限速 · 上行 {rates[0]} / 下行 {rates[1]} kbps' if any(rates) else '批量解除限速'
            else:
                paused = int(command == 'pause')
                if row['paused'] == paused:
                    continue
                conn.execute('UPDATE devices SET paused=? WHERE mac=?',(paused,mac))
                detail = '批量操作'
            conn.execute('INSERT INTO events(mac,stamp,action,detail) VALUES(?,?,?,?)',(mac,now,command,detail))
            changed += 1
        if command == 'group' or not changed:
            conn.commit()
        else:
            commit_policy(conn)
    return {'ok': True, 'changed': changed}


def egress():
    wan = configured('wan_network', 'wan')
    status = as_json('ubus', 'call', 'network.interface.' + wan, 'status', default={})
    device = status.get('l3_device', '')
    manual = configured('direct_fwmark')
    openbox = as_json('nft', '-j', 'list', 'table', 'inet', 'sing-box') is not None
    mark = manual or ('0x02000000' if openbox else '')
    direct = bool(mark and re.fullmatch(r'0x[0-9a-fA-F]{1,8}', mark) and int(mark, 16) and device)
    if direct:
        probe = as_json('ip', '-j', '-4', 'route', 'get', '1.1.1.1', 'mark', mark, default=[])
        direct = any(route.get('dev') == device for route in probe)
    dns_list = status.get('dns-server', [])
    for address in dns_list:
        try:
            dns = str(ipaddress.IPv4Address(address))
        except ValueError:
            continue
        break
    else:
        dns = ''
    lan = lan_device()
    local = as_json('ip', '-j', 'addr', 'show', 'dev', lan, default=[])
    prefixes = sorted({str(ipaddress.ip_network(f'{addr["local"]}/{addr["prefixlen"]}', strict=False))
                       for link in local for addr in link.get('addr_info', [])
                       if addr.get('family') in ('inet', 'inet6')})
    return {'direct': direct, 'device': device, 'network': wan, 'dns': dns, 'mark': mark, 'lan_prefixes': prefixes,
            'adapter': 'OpenBox' if openbox and not manual else '自定义标记' if manual else '',
            'lan': lan, 'interfaces': managed_interfaces()}


def traffic_groups(conn):
    groups = defaultdict(list)
    for row in conn.execute("SELECT mac,category FROM devices WHERE category <> '' ORDER BY mac"):
        groups[row['category']].append(row['mac'])
    return dict(groups)


def apply_traffic(rules, settings, groups, names):
    route, qos = traffic.plan(rules, settings['interfaces'], settings['lan'], dt.datetime.now(TZ),
                             settings['direct'], settings['dns'], settings['mark'], groups, settings['lan_prefixes'], names)
    commands = traffic.apply_table(traffic.ROUTE, 'inet', route)
    commands += traffic.apply_table(traffic.QOS, 'netdev', qos)
    if commands:
        nft_submit(commands)


def traffic_status(conn, _):
    settings = egress()
    settings.pop('mark')
    rules = traffic.load(conn)
    now = dt.datetime.now(TZ)
    return {'rules': rules, 'matches': traffic.diagnostics(), 'settings': settings, 'groups': traffic_groups(conn), 'apps': applications.SELECTORS,
            'active': [traffic.active(rule, now) for rule in rules]}


def client_in_rule(rule, mac, groups):
    if rule.get('group'):
        return mac in groups.get(rule['group'], [])
    return not rule['mac'] or rule['mac']==mac


def resolve_existing_app_targets(conn, rules, settings, groups):
    if not settings['direct'] or not settings['dns']:
        return
    direct = [rule for rule in rules if rule.get('app') and rule['route']=='direct'
              and traffic.active(rule,dt.datetime.now(TZ))]
    if not direct:
        return
    rows = conn.execute("""SELECT mac,address,domain,app FROM dns_binding WHERE expires>? AND
      real='' AND address LIKE '198.1%' AND app<>'' ORDER BY expires DESC LIMIT 60""",(int(time.time()),)).fetchall()
    domains = {}
    for row in rows:
        if not traffic.fake(row['address']) or not any(client_in_rule(rule,row['mac'],groups) and
                applications.selector_matches(rule['app'],row['app']) for rule in direct):
            continue
        domain = row['domain']
        if domain not in domains:
            if len(domains)>=6:
                break
            domains[domain] = applications.real_dns(domain,settings['dns'],settings['mark'])
        real = domains[domain]
        if real:
            conn.execute('UPDATE dns_binding SET real=? WHERE mac=? AND address=? AND domain=?',
                         (real,row['mac'],row['address'],domain))


def traffic_save(conn, args):
    try:
        rules = traffic.validate(json.loads(args.get('data', '[]')))
    except (TypeError, ValueError) as error:
        raise ValueError(str(error))
    with open('/var/lock/terminal-center-traffic.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        settings = egress()
        if not settings['direct'] and any(rule['enabled'] and rule['route'] == 'direct' for rule in rules):
            raise ValueError('当前未发现可验证的 WAN 直连路径')
        if not settings['interfaces'] and any(rule['enabled'] for rule in rules):
            raise ValueError('当前没有已发现的 AP 接口')
        groups = traffic_groups(conn)
        resolve_existing_app_targets(conn,rules,settings,groups)
        names = relevant_bindings(conn,rules)
        traffic.save(conn, rules)
        try:
            apply_traffic(rules, settings, groups, names)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        signature = traffic_signature(rules, settings, groups, names)
        Path('/tmp/terminal-center-traffic-key').write_text(signature)
    return {'ok': True}


def relevant_bindings(conn,rules):
    selectors = {rule['app'] for rule in rules if rule.get('app') and rule['enabled']}
    if not selectors:
        return []
    return [{key:row[key] for key in ('mac','address','app','real')} for row in applications.bindings(conn)
             if any(applications.selector_matches(item,row['app']) for item in selectors)]


def traffic_signature(rules, settings, groups, names):
    now = dt.datetime.now(TZ)
    return json.dumps([rules, settings, groups, names, [traffic.active(rule, now) for rule in rules]],
                      ensure_ascii=False, sort_keys=True)


def reconcile_traffic(conn):
    with open('/var/lock/terminal-center-traffic.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rules = traffic.load(conn)
        path = Path('/tmp/terminal-center-traffic-key')
        settings = egress()
        groups = traffic_groups(conn)
        names = relevant_bindings(conn,rules)
        signature = traffic_signature(rules, settings, groups, names)
        try:
            previous = path.read_text()
        except FileNotFoundError:
            previous = ''
        if previous != signature:
            apply_traffic(rules, settings, groups, names)
            path.write_text(signature)


SMART_KEY = Path('/tmp/terminal-center-smart-key')


def smart_signature(settings, interfaces, groups):
    return json.dumps([settings, interfaces, groups], ensure_ascii=False, sort_keys=True)


def reconcile_smart(conn):
    with open('/var/lock/terminal-center-smart.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        settings = smart.load(conn)
        if not settings['enabled'] and not smart.tracked():
            return
        interfaces = wifi_interfaces()
        groups = traffic_groups(conn)
        signature = smart_signature(settings, interfaces, groups)
        previous = SMART_KEY.read_text() if SMART_KEY.exists() else ''
        if signature != previous:
            smart.apply(settings, interfaces, groups)
            SMART_KEY.write_text(signature)


def smart_status(conn, _):
    return {'queue': smart.load(conn), 'available': bool(smart.binary()), 'stats': smart.statistics(),
            'interfaces': wifi_interfaces(), 'groups': traffic_groups(conn)}


def smart_save(conn, args):
    settings = smart.validate(json.loads(args.get('data', '{}')))
    with open('/var/lock/terminal-center-smart.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = smart.load(conn)
        interfaces = wifi_interfaces()
        groups = traffic_groups(conn)
        if settings['enabled'] and not interfaces:
            raise ValueError('没有可用的无线接口')
        try:
            smart.apply(settings, interfaces, groups)
        except Exception:
            if before['enabled'] and not smart.tracked():
                smart.apply(before, interfaces, groups)
            raise
        try:
            smart.save(conn, settings)
            conn.commit()
        except Exception:
            conn.rollback()
            smart.apply(before, interfaces, groups)
            raise
        SMART_KEY.write_text(smart_signature(settings, interfaces, groups))
    return {'ok': True}


def main():
    method = sys.argv[1]
    if method == 'collect':
        def stop_collector(*_):
            applications.stop_capture()
            sys.exit(0)
        signal.signal(signal.SIGTERM, stop_collector)
        run()
        return
    if method == 'stop-policy':
        commands = traffic.apply_table(traffic.ROUTE, 'inet', []) + traffic.apply_table(traffic.QOS, 'netdev', [])
        if table_exists(POLICY):
            commands.append(f'delete table netdev {POLICY}')
        if commands:
            nft_submit(commands)
        Path('/tmp/terminal-center-traffic-key').unlink(missing_ok=True)
        smart.cleanup()
        SMART_KEY.unlink(missing_ok=True)
        return
    handlers = {'overview': get_rows, 'detail': get_detail, 'usage_range': usage_range, 'configure': set_policy, 'set_limits': set_limits, 'traffic': traffic_status, 'save_traffic': traffic_save, 'smart': smart_status, 'save_smart': smart_save, 'batch': batch_devices, 'journal': journal}
    try:
        args = json.load(sys.stdin)
        with database() as conn:
            print(json.dumps(handlers[method](conn, args), ensure_ascii=False))
    except (ValueError, KeyError, RuntimeError, OSError, sqlite3.Error, subprocess.SubprocessError) as err:
        print(json.dumps({'error': str(err)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
