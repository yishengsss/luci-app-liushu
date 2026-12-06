"""DNS-derived application identification and local activity journal."""
import ipaddress
import re
import secrets
import socket
import struct
import subprocess
import time

from mdns_identity import read_name

CATALOG = {
    'steam-game': ('Steam 游戏平台', 'game', ('steampowered.com', 'steamgames.com', 'steamcommunity.com')),
    'steam-download': ('Steam 内容下载', 'download', ('steamcontent.com', 'steamcdn-a.akamaihd.net')),
    'riot': ('Riot 游戏', 'game', ('riotgames.com', 'leagueoflegends.com', 'playvalorant.com')),
    'epic-download': ('Epic 游戏下载', 'download', ('download.epicgames.com', 'epicgames-download1.akamaized.net')),
    'epic': ('Epic 游戏平台', 'game', ('epicgames.com', 'fortnite.com')),
    'riot-download': ('Riot 游戏更新', 'download', ('riotcdn.net',)),
    'netease-game': ('网易游戏', 'game', ('game.163.com', 'mc.163.com', 'neteasegames.com')),
    'xunlei': ('迅雷下载', 'download', ('xunlei.com', 'sandai.net')),
    'wechat': ('微信', 'im', ('weixin.qq.com', 'wechat.com', 'wx.qq.com', 'wechatapp.com', 'qlogo.cn')),
    'qq': ('QQ', 'im', ('im.qq.com', 'qqmail.me', 'tim.qq.com')),
    'discord': ('Discord', 'im', ('discord.com', 'discord.gg', 'discordapp.com', 'discord.media')),
    'telegram': ('Telegram', 'im', ('telegram.org', 'telegram.me', 't.me')),
    'whatsapp': ('WhatsApp', 'im', ('whatsapp.com', 'whatsapp.net')),
    'dingtalk': ('钉钉', 'im', ('dingtalk.com', 'dingding.xin')),
    'feishu': ('飞书', 'im', ('feishu.cn', 'larksuite.com')),
    'bilibili': ('哔哩哔哩', 'social', ('bilibili.com', 'biliapi.net', 'bilivideo.com')),
    'weibo': ('微博', 'social', ('weibo.com', 'weibo.cn')),
    'xiaohongshu': ('小红书', 'social', ('xiaohongshu.com', 'xhscdn.com')),
}
CATEGORIES = {'game': '网游', 'download': '下载', 'im': '即时通讯', 'social': '社交与内容'}
SUFFIXES = sorted(((domain, key) for key, entry in CATALOG.items() for domain in entry[2]),
                  key=lambda item: len(item[0]), reverse=True)
SELECTORS = {**CATEGORIES, **{key: value[0] for key, value in CATALOG.items()}}
FAKE = ipaddress.IPv4Network('198.18.0.0/15')
capture_process = None
sticky_connections = {}
VALID_DOMAIN = re.compile(r'^[a-z0-9_-]+(?:\.[a-z0-9_-]+)+$')
SCHEMA = """
CREATE TABLE IF NOT EXISTS dns_binding(
 mac TEXT NOT NULL, address TEXT NOT NULL, domain TEXT NOT NULL, app TEXT NOT NULL,
 real TEXT NOT NULL, expires INTEGER NOT NULL, PRIMARY KEY(mac,address,domain)
);
CREATE INDEX IF NOT EXISTS dns_expiry ON dns_binding(expires);
CREATE TABLE IF NOT EXISTS dns_log(
 id INTEGER PRIMARY KEY, stamp INTEGER NOT NULL, mac TEXT NOT NULL, domain TEXT NOT NULL,
 app TEXT NOT NULL, address TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS dns_log_stamp ON dns_log(stamp DESC);
CREATE INDEX IF NOT EXISTS dns_log_source ON dns_log(mac,domain,stamp DESC);
CREATE TABLE IF NOT EXISTS im_activity(
 id INTEGER PRIMARY KEY, mac TEXT NOT NULL, app TEXT NOT NULL, started INTEGER NOT NULL,
 seen INTEGER NOT NULL, ended INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS im_active ON im_activity(ended,mac,app);
"""


def classify(domain):
    for suffix, key in SUFFIXES:
        if domain == suffix or domain.endswith('.' + suffix):
            return key
    return ''


def selector_matches(selector, app):
    return app in CATALOG and (selector == app or selector == CATALOG[app][1])


def parse_dns(data):
    if len(data) < 12:
        return None
    _, flags, questions, records, _, _ = struct.unpack_from('!6H', data)
    if not flags & 0x8000 or flags & 0x020f or questions != 1 or records > 64:
        return None
    name, offset = read_name(data, 12)
    name = name.lower().rstrip('.')
    if not VALID_DOMAIN.fullmatch(name) or len(name) > 253:
        return None
    offset += 4
    accepted = {name}
    addresses = []
    for _ in range(records):
        owner, offset = read_name(data, offset)
        owner = owner.lower().rstrip('.')
        kind, family, ttl, size = struct.unpack_from('!HHIH', data, offset)
        offset += 10
        next_offset = offset + size
        if next_offset > len(data):
            raise ValueError('Malformed DNS record')
        if family == 1 and owner in accepted:
            if kind == 5:
                alias, _ = read_name(data, offset)
                accepted.add(alias.lower().rstrip('.'))
            if (kind, size) in ((1, 4), (28, 16)):
                addresses.append((str(ipaddress.ip_address(data[offset:next_offset])), ttl))
        offset = next_offset
    return name, addresses


def parse_frame(frame):
    if len(frame) < 42 or frame[0] & 1:
        return None
    kind = struct.unpack_from('!H', frame, 12)[0]
    offset = 14
    if kind == 0x0800:
        ip_header = 4 * (frame[offset] & 15)
        fragments = struct.unpack_from('!H', frame, offset + 6)[0]
        if ip_header < 20 or frame[offset+9] != 17 or fragments & 0x3fff:
            return None
        offset += ip_header
    elif kind == 0x86dd and len(frame) >= 62 and frame[offset+6] == 17:
        offset += 40
    else:
        return None
    source, _, length = struct.unpack_from('!HHH', frame, offset)
    if source != 53 or length < 20 or offset + length > len(frame):
        return None
    packet = parse_dns(frame[offset+8:offset+length])
    if not packet:
        return None
    mac = ':'.join(f'{byte:02x}' for byte in frame[:6])
    return mac, *packet


def stop_capture():
    process = capture_process
    if process and process.poll() is None:
        process.terminate()


def frames(interface):
    global capture_process
    with subprocess.Popen(['tcpdump','-p','-U','-n','-s','2048','-i',interface,'-w','-',
                           'udp and src port 53'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        capture_process = process
        try:
            stream = process.stdout
            signature = stream.read(24)
            if len(signature) != 24:
                return
            magic = signature[:4]
            fmt = '<' if magic in (b'\xd4\xc3\xb2\xa1', b'\x4d\x3c\xb2\xa1') else '>'
            if magic not in (b'\xd4\xc3\xb2\xa1', b'\x4d\x3c\xb2\xa1', b'\xa1\xb2\xc3\xd4', b'\xa1\xb2\x3c\x4d'):
                return
            if struct.unpack_from(fmt+'I', signature, 20)[0] & 0xffff != 1:
                return
            while True:
                prefix = stream.read(16)
                if len(prefix) != 16:
                    return
                length = struct.unpack_from(fmt+'I', prefix, 8)[0]
                if length > 4096:
                    return
                packet = stream.read(length)
                if len(packet) != length:
                    return
                try:
                    result = parse_frame(packet)
                except (IndexError, ValueError, struct.error):
                    continue
                if result:
                    yield result

        finally:
            stop_capture()
            capture_process = None


def real_dns(domain, resolver, mark):
    if not resolver:
        return ''
    qid = secrets.randbelow(65536)
    wire = b''.join(bytes([len(item)])+item.encode() for item in domain.split('.')) + b'\0'
    query = struct.pack('!6H', qid, 0x0100, 1, 0, 0, 0) + wire + struct.pack('!HH', 1, 1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            if mark:
                sock.setsockopt(socket.SOL_SOCKET, getattr(socket, 'SO_MARK', 36), int(mark, 16))
            sock.settimeout(.7)
            sock.connect((resolver, 53))
            sock.send(query)
            response = sock.recv(2048)
        if response[:2] != query[:2]:
            return ''
        result = parse_dns(response)
        if not result or result[0] != domain:
            return ''
        for address, _ in result[1]:
            ip = ipaddress.ip_address(address)
            if ip.version == 4 and ip.is_global:
                return address
    except (OSError, ValueError, IndexError, struct.error):
        pass
    return ''


def bindings(conn, now=None):
    now = now or int(time.time())
    result = []
    rows = conn.execute("""SELECT mac,address,MIN(app) app,MIN(real) real,MAX(expires) expires
        FROM dns_binding WHERE expires > ? GROUP BY mac,address HAVING COUNT(DISTINCT app)=1
        AND MIN(app) <> '' AND COUNT(DISTINCT real)=1""", (now,))
    for row in rows:
        bind = dict(row)
        if bind['app'] in CATALOG:
            result.append(bind)
    return result


def record(conn, mac, domain, addresses, real=''):
    now = int(time.time())
    app = classify(domain)
    inserted = []
    for address, ttl in addresses[:32]:
        ip = ipaddress.ip_address(address)
        if ip.is_multicast or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
            continue
        if ttl <= 0:
            continue
        expiry = now + min(ttl, 3600)
        mapped = real if ip.version == 4 and ip in FAKE else ''
        conn.execute("""INSERT INTO dns_binding VALUES(?,?,?,?,?,?)
           ON CONFLICT(mac,address,domain) DO UPDATE SET app=excluded.app, expires=excluded.expires,
           real=COALESCE(NULLIF(excluded.real,''),real)""", (mac,address,domain,app,mapped,expiry))
        inserted.append(address)
    conn.execute("""INSERT INTO dns_log(stamp,mac,domain,app,address) SELECT ?,?,?,?,?
      WHERE NOT EXISTS(SELECT 1 FROM dns_log WHERE mac=? AND domain=? AND stamp>?)""",
                 (now,mac,domain,app,','.join(inserted[:6]),mac,domain,now-300))
    return app


def im_tick(conn, entries, macs, available, close_missing=True):
    global sticky_connections
    if not available:
        return
    seen = set()
    by_ip = {(row['mac'],row['address']):row['app'] for row in bindings(conn)}
    now = int(time.time())
    found = {} if close_missing else dict(sticky_connections)
    for row in entries:
        key = tuple(row[field] for field in ('source','source_port','target','target_port','protocol'))
        mac = macs.get(row['source'])
        app = by_ip.get((mac,row['target']))
        if not app and key in sticky_connections and sticky_connections[key][0] == mac:
            app = sticky_connections[key][1]
        if app and CATALOG[app][1]=='im' and (row['state']=='ESTABLISHED' or row['protocol']=='UDP'):
            seen.add((mac,app))
            found[key] = (mac,app)
    sticky_connections = found
    previous = {(row['mac'],row['app']):row for row in conn.execute('SELECT id,mac,app,seen FROM im_activity WHERE ended=0')}
    for mac,app in seen:
        old = previous.pop((mac,app),None)
        if old:
            conn.execute('UPDATE im_activity SET seen=? WHERE id=?',(now,old['id']))
        else:
            conn.execute('INSERT INTO im_activity(mac,app,started,seen) VALUES(?,?,?,?)',(mac,app,now,now))
    for row in previous.values():
        if close_missing and now-row['seen']>=600:
            conn.execute('UPDATE im_activity SET ended=? WHERE id=?',(now,row['id']))  
