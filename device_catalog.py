"""Local IEEE address registry and OpenWrt UFP fingerprint lookups."""
import gzip
import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def load_catalog():
    try:
        with gzip.open(Path(__file__).with_name('device-identification.json.gz'), 'rt', encoding='utf-8') as file:
            return json.load(file)
    except (OSError, ValueError):
        return {}


def fingerprint(kind, value):
    if not value:
        return ''
    return load_catalog().get('fingerprints', {}).get(kind, {}).get(value, '')


def mac_identification(mac):
    value = mac.replace(':', '').lower()
    first_octet = int(value[:2], 16)
    if first_octet & 2:
        return {'vendor': '', 'private_mac': True}
    vendors = load_catalog().get('vendors', {})
    brand = next((vendors[value[:size]] for size in (9, 7, 6) if value[:size] in vendors), '')
    return {'vendor': brand, 'private_mac': False}
