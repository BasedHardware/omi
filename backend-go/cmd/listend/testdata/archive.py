"""Verify a private PCM capture with the backend's owned local disk store."""
import asyncio
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

root = tempfile.TemporaryDirectory()
os.environ.update(OMI_HARNESS_STATE_ROOT=root.name, OMI_LOCAL_STORAGE_ROOT=root.name + '/storage',
                  FIREBASE_PROJECT_ID=sys.argv[1], BUCKET_PRIVATE_CLOUD_SYNC='demo-archive', AUDIO_CUSTODY_PCM_COMPRESSION_ENABLED='false')
from live import record, normalize, main, write_cases, cid, pcm, url_path
from database.record_projection_rebuild import marker_ref
from utils.encryption import decrypt_audio_chunk


def objects(uid):
    store = Path(root.name) / 'storage'
    bucket = store / 'demo-archive'
    files = {}
    for prefix in ('raw-live', 'audio-outbox'):
        path, = (bucket / prefix / uid).rglob('*.bin.enc')
        raw = path.read_bytes()
        data, used = decrypt_audio_chunk(raw, uid)
        assert used == len(raw)
        meta = json.loads((store / '.metadata' / path.relative_to(store)).with_suffix('.enc.json').read_text())
        digest = hashlib.sha256(data).hexdigest()
        assert meta['sha256'] == digest and path.name == digest + '.bin.enc'
        if prefix == 'raw-live':
            assert data == pcm
            media = path
        else:
            manifest = json.loads(data)
            assert manifest['media']['path'] == str(media.relative_to(bucket))
            assert manifest['media']['generation'] == str(media.stat().st_mtime_ns)
            assert manifest['media']['sha256'] == files['raw-live']['sha256']
            manifest['media']['generation'] = 'generation'
            meta['sha256'] = 'manifest'
        files[prefix] = meta
    capture = manifest['capture']
    start = capture['capture_start']
    assert capture['capture_end'] == start + 1
    frame, = manifest['frames']
    assert frame == manifest['capture_end_checkpoint'] and frame['start'] == start
    session = capture['capture_session_id']
    assert len(session) == 32
    for prefix, file in [('raw-live', media), ('audio-outbox', path)]:
        assert file.parent == bucket / prefix / uid / cid / str(int(start // 3600)) / '0' / session / '0'
    manifest['media']['path'] = 'media'
    frame['start'] = manifest['capture_end_checkpoint']['start'] = 0
    for key, value in [('capture_start', 0), ('capture_end', 1), ('capture_session_id', 'session')]:
        assert files['raw-live'][key] == str(capture[key])
        files['raw-live'][key] = str(value)
        capture[key] = value
    return dict(metadata=files, manifest=manifest)


async def capture(db, url):
    cases, examples, states = [], [], []
    claim = dict(type='capture_evidence_frame', version=1, byte_length=len(pcm),
                 capture_root='123e4567-e89b-42d3-a456-426614174000', clock_epoch=3, source_frame=12)
    inputs = [[], [], [claim], [claim, {}], [claim, dict(claim, byte_length=1)],
              [claim, dict(claim, source_frame=13)], [dict(claim, version=True)],
              [dict(claim, clock_epoch=-1)], [dict(claim, capture_root='bad')]]
    for i, controls in enumerate(inputs):
        mode = 'silence' if i == 1 else 'speech'
        *prelude, control = [json.dumps(item) for item in controls or [{}]]
        uid = f'uid-test-live-{i}'
        trace = normalize(await record(db, url, i, control, mode, cloud=True, prelude=prelude), uid)
        writers = trace['start']['conversation']['listen_audio_writers']
        (writer, process), = writers.items()
        assert len(writer) == len(process) == 32
        trace['start']['conversation']['listen_audio_writers'] = {'writer': 'process'}
        assert trace['end']['conversation']['listen_audio_writers'] == {}
        debt = marker_ref(db, uid, cid).get().to_dict()
        assert debt['owner_id'] == uid and isinstance(debt['requested_at'], datetime)
        debt.update(owner_id='owner', requested_at='time')
        trace['end'].update(archive=objects(uid), projection=debt)
        for phase in ('start', 'end'):
            if trace[phase] not in states:
                states.append(trace[phase])
            trace[phase] = states.index(trace[phase])
        if trace not in examples:
            examples.append(trace)
        cases.append(dict(mode=mode, control=control, prelude=prelude, reason='', example=examples.index(trace)))
    write_cases('archive.json', url_path, cases, examples, states)


try:
    asyncio.run(main(capture))
finally:
    root.cleanup()
