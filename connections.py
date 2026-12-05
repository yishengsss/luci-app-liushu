"""Read selected active connections from the kernel's conntrack table."""
import ipaddress
import socket
import struct
import time

PROTOCOLS = {1: 'ICMP', 6: 'TCP', 17: 'UDP', 58: 'ICMPv6'}
TCP_STATES = {1: 'SYN_SENT', 2: 'SYN_RECV', 3: 'ESTABLISHED', 4: 'FIN_WAIT',
              5: 'CLOSE_WAIT', 6: 'LAST_ACK', 7: 'TIME_WAIT', 8: 'CLOSE'}


def attributes(data):
    result = {}
    cursor = 0
    while cursor + 4 <= len(data):
        length, kind = struct.unpack_from('=HH', data, cursor)
        if length < 4 or cursor + length > len(data):
            break
        result[kind & 0x3fff] = data[cursor+4:cursor+length]
        cursor += (length + 3) & ~3
    return result


def parse_connection(data, addresses):
    fields = attributes(data[4:])
    original = attributes(fields.get(1, b''))
    ips = attributes(original.get(1, b''))
    addresses4 = ips.get(1), ips.get(2)
    addresses6 = ips.get(3), ips.get(4)
    source, target = addresses4 if all(addresses4) else addresses6
    if source not in addresses or not target:
        return None
    protocol = attributes(original.get(2, b''))
    kind = int.from_bytes(protocol.get(1, b''), 'big')
    tcp_state = attributes(attributes(fields.get(4, b'')).get(1, b'')).get(1, b'')
    return {
        'protocol': PROTOCOLS.get(kind, str(kind)),
        'source': str(ipaddress.ip_address(source)),
        'target': str(ipaddress.ip_address(target)),
        'source_port': int.from_bytes(protocol.get(2, b''), 'big'),
        'target_port': int.from_bytes(protocol.get(3, b''), 'big'),
        'state': TCP_STATES.get(int.from_bytes(tcp_state, 'big'), '') if kind == 6 else '',
    }


def lookup(device, limit=60):
    addresses = {ipaddress.ip_address(address).packed for address in device if address}
    if not addresses:
        return {'entries': [], 'available': True, 'truncated': False}
    try:
        with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 12) as listener:
            listener.bind((0, 0))
            listener.settimeout(0.35)
            header = struct.pack('=IHHII', 20, 0x101, 0x301, 1, listener.getsockname()[0])
            listener.sendto(header + bytes(4), (0, 0))
            rows = []
            deadline = time.monotonic() + 0.6
            while time.monotonic() < deadline:
                data = listener.recv(128 * 1024)
                cursor = 0
                while cursor + 16 <= len(data):
                    size, kind = struct.unpack_from('=IH', data, cursor)
                    if size < 16 or cursor + size > len(data):
                        break
                    if kind == 3:  # NLMSG_DONE
                        return {'entries': rows, 'available': True, 'truncated': False}
                    if kind == 2:  # NLMSG_ERROR
                        return {'entries': rows, 'available': False, 'truncated': False}
                    if kind == 0x100:
                        entry = parse_connection(data[cursor+16:cursor+size], addresses)
                        if entry is not None:
                            rows.append(entry)
                            if len(rows) >= limit:
                                return {'entries': rows, 'available': True, 'truncated': True}
                    cursor += (size + 3) & ~3
            return {'entries': rows, 'available': True, 'truncated': True}
    except OSError:
        return {'entries': [], 'available': False, 'truncated': False}
