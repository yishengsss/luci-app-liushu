"""Queue-based bandwidth allocation for managed wireless interfaces."""
import ipaddress
import json
import re
import shutil
import subprocess
from pathlib import Path

HANDLE = '7f40:'
VIRTUAL = 'ifbtcq0'
PREF = (49120, 49121)
FALLBACK = 'ffe'
PORTS = re.compile(r'([1-9][0-9]{0,4})(?:-([1-9][0-9]{0,4}))?')
MAC = re.compile(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}')
STATE = Path('/tmp/terminal-center-smart.json')
DISABLED = {'enabled': False, 'upload': 0, 'download': 0, 'classes': []}


def binary():
    return shutil.which('tc') or (str(Path(__file__).with_name('tc'))
                                 if Path(__file__).with_name('tc').is_file() else None)


def validate(raw):
    if not isinstance(raw, dict) or type(raw.get('enabled')) is not bool:
        raise ValueError('智能流控设置格式无效')
    enabled = raw['enabled']
    rates = {}
    for direction in ('upload', 'download'):
        value = raw.get(direction, 0)
        if type(value) is not int or not 0 <= value <= 1000000 or (enabled and value < 64):
            raise ValueError('开启后须设置上、下行总带宽，范围 64–1000000 kbps')
        rates[direction] = value
    rows = raw.get('classes', [])
    if not isinstance(rows, list) or len(rows) > 16:
        raise ValueError('最多 16 个带宽类')
    classes = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('带宽类格式无效')
        label, group, mac = (str(row.get(key, '')).strip() for key in ('label', 'group', 'mac'))
        priority = row.get('priority', 3)
        protocol = row.get('protocol', 'any')
        ports = str(row.get('ports', '')).strip()
        target = str(row.get('target', '')).strip()
        if target:
            target = str(ipaddress.ip_network(target, strict=False))
        if protocol not in ('any', 'tcp', 'udp'):
            raise ValueError('带宽类协议无效')
        if ports:
            match = PORTS.fullmatch(ports)
            if protocol == 'any' or not match or not int(match[1]) <= int(match[2] or match[1]) <= 65535:
                raise ValueError('带宽类端口须配合 TCP 或 UDP，端口范围 1–65535')
        if (not label or len(label) > 48 or len(group) > 40 or (group and mac)
                or not (group or mac or target or protocol != 'any')
                or (mac and not MAC.fullmatch(mac.lower())) or type(priority) is not int or priority not in (0, 3, 7)):
            raise ValueError('带宽类须填写名称及设备、分组、目标或协议')
        limits = {}
        for direction in rates:
            floor, ceil = (row.get(direction + '_' + key, 0) for key in ('min', 'max'))
            if any(type(value) is not int or not 0 <= value <= 1000000 for value in (floor, ceil)):
                raise ValueError('类带宽须为非负整数')
            if (ceil and (ceil < floor or ceil < 8)) or (enabled and max(floor, ceil) > rates[direction]):
                raise ValueError('带宽类的上限须大于保底，且在总带宽以内')
            limits[direction + '_min'] = floor
            limits[direction + '_max'] = ceil
        classes.append({'label': label, 'mac': mac.lower(), 'group': group, 'priority': priority,
                        'protocol': protocol, 'ports': ports, 'target': target, **limits})
    if enabled:
        for direction in rates:
            floor_sum = sum(max(8, row[direction + '_min']) for row in classes)
            if floor_sum + 8 > rates[direction]:
                raise ValueError('保底带宽之和过大，须给默认类至少保留 8 kbps')
    return {'enabled': enabled, **rates, 'classes': classes}


def load(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='smart_queue'").fetchone():
        return dict(DISABLED)
    row = conn.execute('SELECT data FROM smart_queue WHERE id=1').fetchone()
    return json.loads(row[0]) if row else dict(DISABLED)


def save(conn, settings):
    conn.execute('CREATE TABLE IF NOT EXISTS smart_queue(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)')
    conn.execute('INSERT OR REPLACE INTO smart_queue VALUES(1,?)', (json.dumps(settings, ensure_ascii=False),))


def run(*args, required=True):
    result = subprocess.run(args, capture_output=True, text=True, timeout=4)
    if result.returncode and required:
        raise RuntimeError(result.stderr.strip() or '队列命令执行失败')
    return result


def tc(*args, required=True):
    program = binary()
    if not program:
        raise RuntimeError('此系统尚未安装 tc-tiny 或 tc-full')
    return run(program, *args, required=required)


def dump(*args):
    result = tc('-j', *args, required=False)
    return json.loads(result.stdout) if result.returncode == 0 and result.stdout else []


def link_exists(device):
    return Path('/sys/class/net', device).exists()


def init_modules():
    for module in ['sch_htb', 'ifb', 'cls_flower', 'cls_matchall', 'act_mirred']:
        run('modprobe', module, required=False)


def own_interface(device):
    return any(row.get('root') and row.get('handle') == HANDLE for row in dump('qdisc', 'show', 'dev', device))


def tracked():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def cleanup(devices=None):
    previous = tracked()
    devices = devices if devices is not None else previous.get('interfaces', [])
    if not binary():
        return
    for device in devices:
        if not link_exists(device):
            continue
        for pref, proto in zip(PREF, ('ip', 'ipv6')):
            tc('filter', 'del', 'dev', device, 'ingress', 'protocol', proto, 'pref', str(pref), required=False)
        if own_interface(device):
            tc('qdisc', 'del', 'dev', device, 'root', required=False)
        if (device in previous.get('created_clsact', [])
                and not dump('filter', 'show', 'dev', device, 'ingress')
                and not dump('filter', 'show', 'dev', device, 'egress')):
            tc('qdisc', 'del', 'dev', device, 'clsact', required=False)
    if previous.get('owns_ifb') and link_exists(VIRTUAL):
        run('ip', 'link', 'del', VIRTUAL, required=False)
    STATE.unlink(missing_ok=True)


def safe_to_manage(devices):
    previous = tracked()
    if link_exists(VIRTUAL) and not previous.get('owns_ifb'):
        raise ValueError('智能流控所需的 IFB 接口名已被占用')
    for device in devices:
        for row in dump('qdisc', 'show', 'dev', device):
            if row.get('root') and row.get('handle') not in ('0:', HANDLE):
                raise ValueError(device + ' 已配置其他根队列，请先由原管理服务释放')
            if row.get('kind') == 'ingress':
                raise ValueError(device + ' 已配置其他入口队列')
        for row in dump('filter', 'show', 'dev', device, 'ingress'):
            if row.get('pref') in PREF and device not in previous.get('interfaces', []):
                raise ValueError(device + ' 的入口过滤器优先级已被占用')


def setup_classes(device, direction, settings, groups):
    total = settings[direction]
    tc('qdisc', 'add', 'dev', device, 'root', 'handle', HANDLE, 'htb', 'default', FALLBACK)
    tc('class', 'add', 'dev', device, 'parent', HANDLE, 'classid', HANDLE+'1',
       'htb', 'rate', f'{total}kbit', 'ceil', f'{total}kbit')
    planned = [(f'{16+index:x}', row) for index, row in enumerate(settings['classes'])]
    remaining = total - sum(max(8, row[direction+'_min']) for _, row in planned)
    defaults = {direction+'_min': min(remaining, max(8, total // 10)), direction+'_max': total, 'priority': 3}
    for class_id, row in [*planned, (FALLBACK, defaults)]:
        minimum = max(8, row[direction+'_min'])
        maximum = row[direction+'_max'] or total
        tc('class', 'add', 'dev', device, 'parent', HANDLE+'1', 'classid', HANDLE+class_id,
           'htb', 'rate', f'{minimum}kbit', 'ceil', f'{maximum}kbit', 'prio', str(row['priority']))
        tc('qdisc', 'add', 'dev', device, 'parent', HANDLE+class_id, 'fq_codel')
    upstream = direction == 'upload'
    mac_field = 'src_mac' if upstream else 'dst_mac'
    ip_field = 'dst_ip' if upstream else 'src_ip'
    port_field = 'dst_port' if upstream else 'src_port'
    for index, (class_id, row) in enumerate(planned, 1):
        members = [row['mac']] if row['mac'] else groups.get(row['group'], []) if row['group'] else ['']
        target = row.get('target', '')
        transport = row.get('protocol', 'any')
        options = []
        if target:
            options += [ip_field, target]
        if transport != 'any':
            options += ['ip_proto', transport]
        if row.get('ports'):
            options += [port_field, row['ports']]
        protocols = (['ipv6' if ':' in target else 'ip'] if target else
                     ['ip', 'ipv6'] if transport != 'any' else ['all'])
        for mac in members:
            for protocol in protocols:
                tc('filter','add','dev',device,'parent',HANDLE,'protocol',protocol,
                   'pref',str(100+index*2+(protocol=='ipv6')),
                   'flower','skip_hw',*([mac_field,mac] if mac else []),*options,'classid',HANDLE+class_id)


def apply(settings, interfaces, groups):
    if not settings['enabled'] or not interfaces:
        cleanup()
        return
    if not binary():
        raise ValueError('此设备未提供流量队列工具 tc')
    safe_to_manage(interfaces)
    cleanup()
    init_modules()
    state = {'interfaces': interfaces, 'owns_ifb': True, 'created_clsact': []}
    STATE.write_text(json.dumps(state))
    try:
        run('ip', 'link', 'add', VIRTUAL, 'type', 'ifb')
        run('ip', 'link', 'set', VIRTUAL, 'up')
        setup_classes(VIRTUAL, 'upload', settings, groups)
        for device in interfaces:
            setup_classes(device, 'download', settings, groups)
            if not any(row.get('kind') == 'clsact' for row in dump('qdisc', 'show', 'dev', device)):
                tc('qdisc', 'add', 'dev', device, 'clsact')
                state['created_clsact'].append(device)
                STATE.write_text(json.dumps(state))
            for pref, proto in zip(PREF, ('ip', 'ipv6')):
                tc('filter','add','dev',device,'ingress','protocol',proto,'pref',str(pref),
                   'matchall','skip_hw','action','mirred','egress','redirect','dev',VIRTUAL)
    except Exception:
        cleanup()
        raise


def statistics():
    current = tracked()
    if not binary() or not current:
        return {}
    result = {}
    for device in [VIRTUAL, *current.get('interfaces', [])]:
        if not link_exists(device):
            continue
        rows = dump('-s', 'class', 'show', 'dev', device)
        result[device] = [{'class': row['handle'], **{key: row.get('stats', {}).get(key, row.get(key, 0))
                           for key in ('bytes', 'packets', 'drops', 'backlog', 'borrowed')}}
                          for row in rows if row.get('handle', '').startswith(HANDLE)]
    return result
