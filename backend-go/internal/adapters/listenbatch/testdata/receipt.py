"""Read a real Go pack with the same contracts as Python playback and mobile custody."""

import base64
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'backend'))

from models.message_event import AudioCustodyEvent
from utils.other.audio_frame_table import validate_frames
from utils.other.raw_audio import WAL_FORMAT, wal_packets

payload, event, media = sys.stdin.buffer.read().splitlines()
manifest, wire, wal = json.loads(payload), json.loads(event), base64.b64decode(media)
assert AudioCustodyEvent(event_type=wire['type'], **wire).to_json() == wire
assert manifest['schema'] == 'audio_custody_v1'
assert manifest['frames'] == wire['frames']
assert manifest['capture_end_checkpoint'] == wire['frames'][-1]
assert manifest['capture']['format'] == WAL_FORMAT
assert manifest['capture']['capture_session_id'] == wire['capture_root']
assert manifest['media'].items() <= wire['receipt'].items()
assert hashlib.sha256(wal).hexdigest() == wire['receipt']['sha256']
assert hashlib.sha256(payload).hexdigest() == wire['receipt']['manifest_sha256']
assert validate_frames(wire['frames'], 16000) == wire['receipt']['samples']
offset = 0
for frame, packet in zip(wire['frames'], wal_packets(wal), strict=True):
    assert frame['byte_offset'] == offset and frame['bytes'] == 4 + len(packet)
    assert hashlib.sha256(packet).hexdigest() == frame['sha256']
    offset += frame['bytes']
assert offset == len(wal)
