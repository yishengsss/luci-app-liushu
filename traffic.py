"""Validate and apply ordered, scheduled traffic policies."""
import datetime as dt
import ipaddress
import json
import re
import subprocess

from applications import CATALOG, FAKE, SELECTORS, selector_matches

ROUTE = 'terminal_center_route'
QOS = 'terminal_center_qos'
PORT = re.compile(r'([1-9][0-9]{0,4})(?:-([1-9][0-9]{0,4}))?')
MAC = re.compile(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}')


def validate(data):
    if not isinstance(data, list) or len(data) > 64:
        raise ValueError('最多 64 条规则')
    result = []
    for entry in data:
        if not isinstance(entry, dict):
            raise ValueError('规则格式无效')
        name = str(entry.get('name', '')).strip()
        mac = str(entry.get('mac', '')).lower().strip()
        group = str(entry.get('group', '')).strip()
        mode = entry.get('mode', 'shared')
        access = entry.get('access', 'none')
        target = str(entry.get('target', '')).strip()
        proto = entry.get('protocol', 'any')
        ports = str(entry.get('ports', '')).strip()
        action = entry.get('route', 'none')
        app = entry.get('app','')
        start = entry.get('start', '')
        end = entry.get('end', '')
        days = entry.get('days', [0, 1, 2, 3, 4, 5, 6])
        if not name or len(name) > 60 or (mac and not MAC.fullmatch(mac)):
            raise ValueError('规则名或源设备无效')
        if len(group) > 40 or (group and mac) or mode not in ('shared', 'independent') or access not in ('none', 'allow', 'deny'):
            raise ValueError('分组、共享方式或接入动作无效')
        if app and app not in SELECTORS:
            raise ValueError('应用或分类无效')
        if proto not in ('any', 'tcp', 'udp') or action not in ('none', 'system', 'direct'):
            raise ValueError('协议或路径无效')
        network = ipaddress.ip_network(target, strict=False) if target else None
        if network and network.version != 4 and (action != 'none' or app):
            raise ValueError('出口分流目前只支持 IPv4')
        if ports:
            match = PORT.fullmatch(ports)
            if proto == 'any' or not match or not int(match[1]) <= int(match[2] or match[1]) <= 65535:
                raise ValueError('端口须配合 TCP 或 UDP，范围 1–65535')
        if bool(start) != bool(end) or (start and (not valid_time(start) or not valid_time(end) or start == end)):
            raise ValueError('时段须填写不同的开始与结束时间')
        if not isinstance(days, list) or not days or any(type(day) is not int or not 0 <= day <= 6 for day in days):
            raise ValueError('至少选择一个生效星期')
        rates = [entry.get(key, 0) for key in ('upload', 'download')]
        if any(type(rate) is not int or not 0 <= rate <= 1000000 for rate in rates):
            raise ValueError('流控上限须为 0–1000000 kbps 的整数')
        if action == 'none' and access == 'none' and not any(rates):
            raise ValueError('请设置分流路径、接入动作或流控上限')
        if action == 'direct' and not any((mac, group, target, ports, app)):
            raise ValueError('直连规则至少限定一个设备、目标网段或端口')
        result.append(dict(name=name, mac=mac, group=group, mode=mode, access=access, app=app, target=str(network) if network else '', protocol=proto,
                           ports=ports, route=action, start=start, end=end, days=sorted(set(days)),
                           upload=rates[0], download=rates[1], enabled=bool(entry.get('enabled', True))))
    return result


def valid_time(value):
    return isinstance(value, str) and re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value)


def active(rule, now):
    if not rule['enabled']:
        return False
    start, end = rule['start'], rule['end']
    clock = now.strftime('%H:%M')
    weekday = now.weekday()
    if not start:
        return weekday in rule['days']
    if start < end:
        return weekday in rule['days'] and start <= clock < end
    return (weekday in rule['days'] and clock >= start or
            (weekday - 1) % 7 in rule['days'] and clock < end)


def save(conn, rules):
    conn.execute('CREATE TABLE IF NOT EXISTS traffic_rules (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)')
    conn.execute('INSERT OR REPLACE INTO traffic_rules VALUES(1,?)', (json.dumps(rules, ensure_ascii=False),))


def load(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='traffic_rules'").fetchone():
        return []
    result = conn.execute('SELECT data FROM traffic_rules WHERE id=1').fetchone()
    return json.loads(result[0]) if result else []


def apply_table(table, family, commands):
    result = subprocess.run(['nft', 'list', 'table', family, table], capture_output=True, timeout=4)
    return ([f'delete table {family} {table}'] if result.returncode == 0 else []) + commands


def match(rule, downstream=False, dns_only=False, action=''):
    mac_field = 'daddr' if downstream else 'saddr'
    ip_field = 'saddr' if downstream else 'daddr'
    port_field = 'sport' if downstream else 'dport'
    terms = []
    app = rule.get('app')
    if app and not dns_only:
        prefix = 'ad_' if action == 'direct' else 'ap_'
        terms.append(f'ether {mac_field} . ip {ip_field} @{prefix}{app.replace("-", "_")}')
    if rule.get('members'):
        terms.append(f'ether {mac_field} {{ {", ".join(rule["members"])} }}')
    elif rule['mac']:
        terms.append(f'ether {mac_field} {rule["mac"]}')
    if rule['target']:
        family = 'ip6' if ':' in rule['target'] else 'ip'
        terms.append(f'{family} {ip_field} {rule["target"]}')
    if rule['protocol'] != 'any':
        terms.append(f'meta l4proto {rule["protocol"]}')
        if rule['ports'] and not dns_only:
            terms.append(f'{rule["protocol"]} {port_field} {rule["ports"]}')
    return ' '.join(terms)


def fake(address):
    value = ipaddress.ip_address(address)
    return value.version == 4 and value in FAKE


def application_set(family, table, selector, records, direct=False):
    name = ('ad_' if direct else 'ap_') + selector.replace('-', '_')
    elements = sorted({(row['mac'],row['address']) for row in records
                       if selector_matches(selector,row['app']) and ':' not in row['address']
                       and (not direct or not fake(row['address']) or row['real'])})
    values = '; elements = { ' + ', '.join(mac+' . '+addr for mac,addr in elements) + ' }' if elements else ''
    return f'add set {family} {table} {name} {{ type ether_addr . ipv4_addr{values}; }}'


def plan(rules, interfaces, lan, now, direct_available, dns, mark, members=None, lan_prefixes=(), application_data=()):
    route_rules = []
    flows = []
    access = []
    for index, rule in enumerate(rules, 1):
        if not active(rule, now):
            continue
        if rule.get('group'):
            group_macs = (members or {}).get(rule['group'], [])
            if not group_macs:
                continue
            rule = {**rule, 'members': group_macs}
        if rule.get('access','none') != 'none':
            access.append((index, rule))
        if rule['route'] != 'none' and (rule['route'] != 'direct' or direct_available):
            route_rules.append((index, rule))
        if rule['upload'] or rule['download']:
            flows.append((index, rule))

    route = []
    if route_rules and interfaces:
        route = [f'add table inet {ROUTE}',
                 f'add chain inet {ROUTE} preroute {{ type filter hook prerouting priority -170; policy accept; }}',
                 f'add chain inet {ROUTE} dns {{ type nat hook prerouting priority -110; policy accept; }}']
        app_rules = [(rule.get('app'), rule['route']=='direct') for _,rule in route_rules if rule.get('app')]
        for selector,direct in sorted(set(app_rules)):
            route.append(application_set('inet',ROUTE,selector,application_data,direct))
        directs = {selector for selector,direct in app_rules if direct}
        mappings = sorted({(row['mac'],row['address'],row['real']) for row in application_data
                           if row['real'] and fake(row['address']) and any(selector_matches(item,row['app']) for item in directs)})
        if mappings:
            values = ', '.join(f'{mac} . {address} : {real}' for mac,address,real in mappings)
            route.append(f'add map inet {ROUTE} app_translate {{ type ether_addr . ipv4_addr : ipv4_addr; elements = {{ {values} }}; }}')
            route.append(f'add rule inet {ROUTE} dns iifname "{lan}" meta mark & 0x08000000 != 0 '
                         'counter dnat ip to ether saddr . ip daddr map @app_translate comment "app-nat"')
        head = f'add rule inet {ROUTE} preroute iifname "{lan}"'
        dns_head = f'add rule inet {ROUTE} dns iifname "{lan}"'
        # Keep established paths and avoid routing traffic destined for local clients or OpenBox fake addresses.
        for index, rule in route_rules:
            if rule.get('app'):
                continue
            if rule['ports']:
                port = PORT.fullmatch(rule['ports'])
                if not int(port[1]) <= 53 <= int(port[2] or port[1]):
                    continue
            terms = match(rule, dns_only=True)
            l4 = '{ tcp, udp }' if rule['protocol'] == 'any' else rule['protocol']
            base = f'{head} meta nfproto ipv4 {terms} meta l4proto {l4} th dport 53 ct state new'
            whole_device = (rule['mac'] or rule.get('members')) and not rule['target'] and rule['protocol'] == 'any'
            if rule['route'] == 'direct' and whole_device and dns:
                source = match(rule, dns_only=True)
                route.append(f'{base} meta mark set meta mark | {mark} ct mark set ct mark | {mark} return')
                route.append(f'{dns_head} {source} meta nfproto ipv4 meta l4proto {{ tcp, udp }} th dport 53 '
                             f'ct mark & {mark} != 0 counter dnat ip to {dns} comment "dns-{index}"')
            if rule['route'] == 'system':
                route.append(f'{base} return')
        route.append(f'{head} fib daddr type local return')
        route.append(f'{head} ip daddr {{ 0.0.0.0/8, 169.254.0.0/16, 224.0.0.0/4, 255.255.255.255 }} return')
        route.append(f'{head} fib daddr oifname "{lan}" return')
        for index, rule in route_rules:
            terms = match(rule, action=rule['route'])
            if rule['route'] == 'direct':
                if rule.get('app'):
                    flags = hex(int(mark,16) | 0x08000000)
                else:
                    flags = mark
                    terms += ' ip daddr != 198.18.0.0/15'
                action = f'meta mark set meta mark | {flags} ct mark set ct mark | {flags} return'
            else:
                action = 'return'
            route.append(f'{head} meta nfproto ipv4 ct state new {terms} counter {action} comment "route-{index}"')

    qos = []
    if (flows or access) and interfaces:
        qos = [f'add table netdev {QOS}']
        for selector in sorted({rule.get('app') for _,rule in flows+access if rule.get('app')}):
            qos.append(application_set('netdev',QOS,selector,application_data))
        for device_index, interface in enumerate(interfaces):
            for direction, hook in [('upload', 'ingress'), ('download', 'egress')]:
                chain = f'{direction}{device_index}'
                ip_field = 'daddr' if direction == 'upload' else 'saddr'
                mac_field = 'saddr' if direction == 'upload' else 'daddr'
                port_field = 'dport' if direction == 'upload' else 'sport'
                if access:
                    acl = f'acl_{chain}'
                    qos.append(f'add chain netdev {QOS} {acl} {{ type filter hook {hook} device "{interface}" priority -530; policy accept; }}')
                    acl_head = f'add rule netdev {QOS} {acl}'
                    for family in ('ip', 'ip6'):
                        qos.append(f'{acl_head} ether type {family} fib {ip_field} type local return')
                    preserved = ('169.254.0.0/16', '224.0.0.0/4', '255.255.255.255/32', 'fe80::/10', 'ff00::/8')
                    for network in (*lan_prefixes, *preserved):
                        family = 'ip6' if ':' in network else 'ip'
                        qos.append(f'{acl_head} {family} {ip_field} {network} return')
                    for index, rule in access:
                        guard = '' if rule['target'] or rule.get('app') else 'ether type { ip, ip6 }'
                        term = f'{acl_head} {guard} {match(rule, direction == "download")}'
                        verdict = 'drop' if rule['access'] == 'deny' else 'return'
                        qos.append(f'{term} counter {verdict} comment "access-{index}"')
                if not flows:
                    continue
                qos.append(f'add chain netdev {QOS} {chain} {{ type filter hook {hook} device "{interface}" priority -520; policy accept; }}')
                head = f'add rule netdev {QOS} {chain}'
                for family in ('ip', 'ip6'):
                    qos.append(f'{head} ether type {family} fib {ip_field} type local tcp {port_field} {{22,80,443}} return')
                for index, rule in flows:
                    rate = rule[direction]
                    if not rate:
                        continue
                    guard = '' if rule['target'] or rule.get('app') else 'ether type { ip, ip6 }'
                    term = f'{head} {guard} {match(rule, direction == "download")}'
                    limit = f'limit rate over {rate * 125} bytes/second burst 32 kbytes'
                    if rule.get('mode') == 'independent':
                        limit = f'meter m{device_index}_{direction}_{index} {{ ether {mac_field} timeout 60s {limit} }}'
                    qos.append(f'{term} {limit} counter drop comment "{direction}-{index}"')
                    qos.append(f'{term} return')
    return route, qos


def diagnostics():
    counts = {}
    for family, table in [('inet', ROUTE), ('netdev', QOS)]:
        try:
            result = subprocess.run(['nft', '-j', 'list', 'table', family, table], capture_output=True, timeout=3)
            data = json.loads(result.stdout) if result.returncode == 0 else {}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
        for item in data.get('nftables', []):
            rule = item.get('rule', {})
            comment = rule.get('comment', '')
            if not comment:
                continue
            count = sum(expr.get('counter', {}).get('packets', 0) for expr in rule.get('expr', []))
            counts[comment] = counts.get(comment, 0) + count
    return counts
