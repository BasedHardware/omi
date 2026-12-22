"""Run from backend with PYTHONPATH=. and an offline test encryption key."""

import base64
import hashlib
import json
import os
import struct
import tempfile
from pathlib import Path

from utils.batch_pipeline.capture_decode import decode_units, is_deterministic_decode_failure
from utils.batch_pipeline.go_session import Upload
from utils.batch_pipeline.intake_support import start_response, sync_unavailable_response
from utils.sync.capture_manifest import issue_capture_manifest
from utils.sync.content_id import compute_sync_content_id


def frame(raw):
    return struct.pack('<I', len(raw)) + raw


def record(case, files):
    uid = 'fixture-owner'
    item = {'case': case, 'files': {name: base64.b64encode(data).decode() for name, data in files.items()}}
    paths = []
    for name, raw in files.items():
        path = Path(tmp, name)
        path.write_bytes(raw)
        paths.append(str(path.resolve()))
    item['content_id'] = compute_sync_content_id(uid, paths)
    if case == 'pcm':
        item['manifest'] = issue_capture_manifest(
            uid,
            'ios_0123abcd',
            'live',
            [{'name': name, 'sha256': hashlib.sha256(data).hexdigest()} for name, data in files.items()],
            now=1800000100,
        )
    upload = Upload(uid)
    try:
        units = list(decode_units(paths))
        for u in units:
            upload.add(u.wav, u.capture_at, 'gpu', {})
        item['digests'] = [hashlib.sha256(u.wav).hexdigest() for u in units]
        item['start'] = json.loads(
            start_response(
                dict(
                    job_id=upload.handle(),
                    status='queued',
                    total_files=len(files),
                    total_segments=len(units),
                    poll_after_ms=3000,
                    lane='backfill',
                )
            ).body
        )
    except ValueError as exc:
        if not is_deterministic_decode_failure(exc):
            raise
        item['error'] = 'audio_decode_failed'
    finally:
        upload.close()
    return item


if __name__ == '__main__':
    out = Path(__file__).resolve().with_name('uploads.json')
    a = 'audio_omimobilebatch_pcm16_16000_1800000000.bin'
    b = 'audio_omimobilebatch_pcm8_8000_1800000001.bin'
    c = 'audio_omimobilebatch_pcm16_16000_1800000060.bin'
    data = frame(struct.pack('<4h', -1, 34, 200, -581))
    os.environ['SYNC_CONTENT_ID_SECRET'] = 'fixture'
    Path('syncing').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir='syncing') as tmp:
        fixtures = [
            record('pcm', {a: data}),
            record('joined', {b: frame(bytes([0, 128, 255, 1])), a: data}),
            record('split', {c: data, a: data}),
            record('torn', {a: data, c: data + b'xx'}),
            record('silence', {a: frame(bytes(80))}),
            record('opus', {'audio_omimobilebatch_opus_fs320_1800000000.bin': frame(bytes.fromhex('f8fffe'))}),
        ]
        out.write_text(
            json.dumps(dict(uploads=fixtures, unavailable=json.loads(sync_unavailable_response().body)), indent=2)
            + '\n'
        )
