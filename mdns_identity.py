"""Read device announcements using local DNS-SD queries."""
import socket
import struct
import time

from device_catalog import fingerprint

SERVICES = {
    '_airplay._tcp.local': '',
    '_companion-link._tcp.local': 'Apple 设备',
    '_googlecast._tcp.local': '投屏设备',
    '_ipp._tcp.local': '打印机',
    '_ipps._tcp.local': '打印机',
}


def read_name(data, start):
    labels = []
    cursor = start
    end = None
    for _ in range(128):
        size = data[cursor]
        if size == 0:
            return '.'.join(labels), end or cursor + 1
        if size & 0xc0 == 0xc0:
            if end is None:
                end = cursor + 2
            cursor = ((size & 0x3f) << 8) | data[cursor + 1]
            continue
        if size > 63 or cursor + size >= len(data):
            break
        labels.append(data[cursor+1:cursor+size+1].decode('utf-8', 'replace'))
        cursor += size + 1
    raise ValueError('Malformed DNS name')


def model_type(model, default):
    model = model.lower()
    if model.startswith(('mac', 'imac')):
        return 'Mac 电脑'
    if model.startswith(('iphone', 'ipad', 'appletv')):
        return next(label for prefix, label in [('iphone', 'iPhone'), ('ipad', 'iPad'), ('appletv', 'Apple TV')] if model.startswith(prefix))
    return default


def decode_response(packet):
    _, flags, questions, answers, authorities, extras = struct.unpack_from('!6H', packet)
    if not flags & 0x8000 or questions + answers + authorities + extras > 100:
        return {}
    cursor = 12
    servers = {}
    models = {}
    mac_flags = {}
    for _ in range(questions):
        _, cursor = read_name(packet, cursor)
        cursor += 4
    for _ in range(answers + authorities + extras):
        owner, cursor = read_name(packet, cursor)
        kind, _, ttl, size = struct.unpack_from('!HHIH', packet, cursor)
        cursor += 10
        limit = cursor + size
        if limit > len(packet):
            raise ValueError('Truncated record')
        if kind == 33 and size >= 7 and ttl:
            target, _ = read_name(packet, cursor + 6)
            servers[owner] = target
        if kind == 16 and ttl:
            pos = cursor
            while pos < limit:
                end = pos + packet[pos] + 1
                if end > limit:
                    break
                item = packet[pos+1:end].decode('utf-8', 'replace')
                if item.startswith(('model=', 'md=', 'rpMD=')):
                    models[owner] = item.split('=', 1)[1]
                elif item.startswith('rpMac='):
                    mac_flags[owner] = item.split('=', 1)[1]
                pos = end
        cursor = limit
    for owner, target in servers.items():
        for service, default in SERVICES.items():
            if owner.lower().endswith('.' + service):
                name = owner[:-len(service)-1] or target.removesuffix('.local')
                hint = models.get(owner, '')
                if service == '_companion-link._tcp.local' and not hint:
                    if mac_flags.get(owner) == '1':
                        hint = 'Mac'
                    elif name.casefold() in ('ipad', 'iphone', 'apple tv'):
                        hint = name.replace(' ', '')
                model = fingerprint('apple_model', hint) if service in ('_airplay._tcp.local', '_companion-link._tcp.local') else ''
                kind = model_type(hint, default)
                return {'name': name[:100], 'kind': kind + ' · ' + model if model and kind else model or kind}
    return {}


def discover(interface):
    results = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b'\0')
        listener.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(('', 5353))
        index = socket.if_nametoindex(interface)
        listener.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            struct.pack('=4s4si', socket.inet_aton('224.0.0.251'), b'\0' * 4, index))
        listener.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                            struct.pack('=4s4si', b'\0' * 4, b'\0' * 4, index))
        listener.settimeout(0.55)
        for service in SERVICES:
            question = b''.join(bytes([len(label)]) + label.encode() for label in service.split('.'))
            packet = struct.pack('!6H', 0, 0, 1, 0, 0, 0) + question + b'\0' + struct.pack('!HH', 12, 1)
            listener.sendto(packet, ('224.0.0.251', 5353))
        deadline = time.monotonic() + 0.7
        while time.monotonic() < deadline:
            try:
                packet, peer = listener.recvfrom(8192)
                result = decode_response(packet)
                if result and (peer[0] not in results or
                               (result['kind'] and results[peer[0]]['kind'] in ('', 'Apple 设备'))):
                    results[peer[0]] = result
            except socket.timeout:
                break
            except (IndexError, ValueError, struct.error):
                continue
    return results
