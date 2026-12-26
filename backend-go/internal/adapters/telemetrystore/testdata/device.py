"""Run from backend-go with ../backend/.venv/bin/python to refresh device.csv."""

import csv
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path('../backend').resolve()))
os.environ.update(
    GOOGLE_CLOUD_PROJECT='demo-activity', FIRESTORE_EMULATOR_HOST='127.0.0.1:1',
    ENCRYPTION_SECRET='local-demo-activity-only-0123456789',
)

from testing.hermetic_network import block_outbound_network

with block_outbound_network():
    from database.users import _normalize_platform
    from utils.client_device import resolve_client_device


def activity(platform, device_hash, version):
    coarse, name = _normalize_platform(platform)
    device = resolve_client_device(
        x_app_platform=platform, x_device_id_hash=device_hash, x_app_version=version
    )
    if not coarse and not device.client_device_id:
        return None, None, None, None
    return name, coarse, device.client_device_id, device.app_version if device.client_device_id else None


platforms = (
    '', 'plan9', ' macOS ', 'mac', 'mac os x', 'windows', 'win32', 'desktop',
    'linux', 'ios', 'iPhone OS', 'android', 'mobile', 'web', 'browser',
)
with Path(__file__).with_suffix('.csv').open('w', newline='') as out:
    rows = csv.writer(out, lineterminator='\n')
    for platform in platforms:
        for device_hash in ('', ' 0A1B2C3D ', '00000000'):
            headers = platform, device_hash, ' 1.2 '
            rows.writerow((*headers, *activity(*headers)))
    for device_hash in ('0a1b2c3', '0a1b2c3z', '00000000', '000000000'):
        headers = 'macos', device_hash, ''
        rows.writerow((*headers, *activity(*headers)))
