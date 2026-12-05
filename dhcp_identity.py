#!/usr/bin/python3
import re
import struct

from device_catalog import fingerprint

# DHCP option 55 and 60 signatures from OpenWrt ufp, revision 7d9f3be.
# Broad labels avoid treating OS fingerprints as unique device models.
APPLE_REQUESTS = {
    bytes([1, 121, 3, 6, 15, 108, 114, 119, 252]): 'Apple 移动设备',
    bytes([1, 121, 3, 6, 15, 108, 114, 119, 252, 95, 44, 46]): 'Mac 电脑',
}
VENDOR_TYPES = {
    b'MSFT 5.0': 'Windows 设备',
    b'MSFT 5.0 XBOX': 'Xbox',
    b'PS4': 'PlayStation 4',
    b'PS5': 'PlayStation 5',
}


def dhcp_options(payload):
    options = {}
    pos = 0
    while pos < len(payload):
        code = payload[pos]
        pos += 1
        if code == 255:
            return options
        if code == 0:
            continue
        if pos >= len(payload):
            return {}
        size = payload[pos]
        pos += 1
        if pos + size > len(payload):
            return {}
        if code in (12, 53, 55, 60):
            options[code] = options.get(code, b'') + payload[pos:pos + size]
        pos += size
    return {}


def decode_hostname(raw):
    for encoding in ('utf-8', 'gb18030'):
        try:
            name = raw.decode(encoding).strip()
        except UnicodeDecodeError:
            continue
        name = ''.join(char for char in name if char.isprintable())
        if name and '\ufffd' not in name:
            return name[:100]
    return ''


def parse_packet(packet):
    if len(packet) < 20 or packet[0] >> 4 != 4 or packet[9] != 17:
        return None
    header_len = (packet[0] & 15) * 4
    if header_len < 20 or len(packet) < header_len + 248:
        return None
    source, dest, size = struct.unpack_from('!HHH', packet, header_len)
    if (source, dest) != (68, 67) or not 248 <= size <= len(packet) - header_len:
        return None
    bootp = packet[header_len + 8:header_len + size]
    if bootp[:3] != b'\x01\x01\x06' or bootp[236:240] != b'\x63\x82\x53\x63':
        return None
    address = bootp[28:34]
    if address == b'\0' * 6 or address[0] & 1:
        return None
    options = dhcp_options(bootp[240:])
    if options.get(53) not in (b'\x01', b'\x03'):
        return None
    mac = ':'.join(f'{part:02x}' for part in address)
    name = decode_hostname(options.get(12, b''))
    vendor = options.get(60, b'')
    kind = VENDOR_TYPES.get(vendor, '')
    if not kind and re.fullmatch(rb'android-dhcp(?:-[0-9]+)?', vendor):
        kind = 'Android 设备'
    if not kind:
        kind = fingerprint('dhcp_vendorid', vendor.decode('ascii', errors='ignore'))
    if not kind:
        kind = APPLE_REQUESTS.get(options.get(55), '')
    return mac, name, kind
