"""The repair through the real intake, drain and handback. Loopback Firestore, synthetic audio."""

import json
import struct
import time
import wave
from dataclasses import fields
import io

import pytest

from database.batch_engine_pin import EXTERNAL_PIN, owner_reference
from scripts import go_handback_release_hold as tool
from tests.integration.test_batch_upload_coalescing_firestore import runtime, upload_args
from utils.batch_pipeline import go_session, intake
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.upload_coalescing import drain_group
from utils.sync.stage import collection_name

pytestmark = pytest.mark.integration
CONTENT, HANDLE = 'b' * 64, 'bp_go_' + 'd' * 64


@pytest.mark.asyncio
@pytest.mark.parametrize('go_state', ['absent', 'held', 'cancelled'])
async def test_the_upload_is_transcribed_once_whether_or_not_go_has_it(runtime, tmp_path, monkeypatch, go_state):
    store, artifacts, _, uid, cid = runtime
    client = store.client
    monkeypatch.setattr(tool, 'NAMESPACE', store.namespace)
    monkeypatch.setattr(tool, 'LEDGER', collection_name('sync_content_ledger'))
    client.collection('users').document(uid).update({'private_cloud_sync_enabled': True})

    # Production order: Python accepts the hold, and the owner is parked with that row past the cursor.
    args, _ = upload_args(tmp_path, uid, cid, 0)
    args.update(job_id=CONTENT, content_id=CONTENT)
    assert (await intake.accept_upload(**args)).status_code == 202
    monkeypatch.delenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED')
    owner = owner_reference(store, uid)
    parked = {'batch_engine': 'to_python', 'batch_engine_epoch': 1, EXTERNAL_PIN: True, tool.CURSOR: 'a' * 64}
    owner.set(parked, merge=True)
    group_id = next(iter(client.collection(store.namespace + '_coalesce_groups').stream())).id

    # Go holds this upload before the repair in every case. 'absent' withdraws it after
    # the row is gone, which is the worst case for an operator who trusted the conflict.
    receipts = [(CONTENT, HANDLE, go_state == 'cancelled')]
    monkeypatch.setattr(go_session, 'sealed_receipts', lambda _u, _e, after: receipts if after < CONTENT else [])
    status = {'job_id': HANDLE, 'status': 'processing', 'total_files': 1, 'total_segments': 1, 'lane': 'fresh'}
    monkeypatch.setattr(go_session, 'status', lambda *_, **__: {**status, 'poll_after_ms': 3000})

    now = time.time()

    async def drain():
        nonlocal now
        now += 130  # past the previous drain lease
        return await drain_group(store, artifacts, group_id, now=now)

    def jobs():
        return [row.to_dict() for row in client.collection(store.namespace + '_jobs').stream()]

    def pin():
        return tuple(owner.get().to_dict().get(k) for k in ('batch_engine', 'batch_engine_epoch', tool.CURSOR))

    with pytest.raises(ValueError, match='remains uncommitted'):
        await drain()
    assert pin() == ('to_python', 1, 'a' * 64) and jobs() == []

    folder = tmp_path / 'private'
    folder.mkdir(mode=0o700)
    repair = tool.Repair(client, {'uid': uid, 'content_id': CONTENT})
    plan = repair.release(apply=False)
    assert plan['outcome'] == 'eligible'
    applied = repair.release(apply=True, plan_sha256=plan['plan_sha256'], undo_file=folder / 'undo.json')
    assert (applied['outcome'], applied['row_after']) == ('committed', 'absent')

    row = client.collection('users').document(uid).collection(tool.LEDGER).document(CONTENT)
    if go_state != 'absent':
        # The pass that finishes the handback also closes the group, but not for a cancelled upload.
        if go_state == 'cancelled':
            with pytest.raises(ValueError, match='target intake missing'):
                await drain()
        else:
            assert await drain() and not await drain()
        group = client.collection(store.namespace + '_coalesce_groups').document(group_id).get().to_dict()
        closed = go_state != 'cancelled'
        assert (group['state'] == 'done', bool(group.get('quota_released'))) == (closed, closed)
        saved = row.get().to_dict()
        assert (saved['engine'], saved['job_id']) == ('go', HANDLE)
        assert saved['status'] == ('owner_cancelled' if go_state == 'cancelled' else 'go_session_receipt')
        assert pin() == ('python', 2, None) and jobs() == []  # Go's work only
        return

    receipts.clear()
    assert await drain()
    assert pin() == ('python', 2, None)
    (job,) = jobs()
    work = WorkItem(**{field.name: job[field.name] for field in fields(WorkItem) if field.name in job})
    with wave.open(io.BytesIO(artifacts.fetch_audio(work)), 'rb') as audio:
        assert audio.readframes(audio.getnframes()) == struct.pack('<h', 1000) * 16000
    assert row.get().to_dict()['job_id'] == 'bp_' + CONTENT

    # Neither another drain nor the phone sending the same upload again adds work.
    assert not await drain()
    again = await intake.accept_upload(**args)
    assert again.status_code == 202 and json.loads(again.body)['job_id'] == 'bp_' + CONTENT
    assert len(jobs()) == 1
