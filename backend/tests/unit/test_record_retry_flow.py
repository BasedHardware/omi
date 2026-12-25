"""Use the actual sync entry, receipt parser and Firestore transaction on synthetic storage."""

from dataclasses import asdict
import io
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.test_record_retry_audio import bucket, wal  # noqa: F401
from tests.unit.test_record_retry_partial import UID, CID, SID, USER, ROW, JOB, CONTENT, START, END, store  # noqa: F401
from utils.batch_pipeline import live, live_upload
from utils.other import storage
from utils.sync.content_id import compute_sync_content_id


@pytest.mark.parametrize(
    'mode',
    [
        'healthy',
        'no_archive',
        'changed_original',
        'consent_lost',
        'rollback',
        'malformed',
        'unselected',
        'outside_window',
    ],
)
async def test_phone_retry_to_one_coordinator(mode, store, bucket, tmp_path, monkeypatch):
    from tests.unit import test_record_retry_audio as fixture

    monkeypatch.setattr(fixture, 'UID', UID)
    monkeypatch.setattr(fixture, 'CID', CID)
    flag = 'SYNC_RECORD_RETRY_PARTIAL_KEY'
    monkeypatch.setenv(flag, CONTENT if mode != 'unselected' else '')
    monkeypatch.setattr(live_upload, 'FirestoreStore', lambda *_: store)
    monkeypatch.setattr(live_upload, 'gap_fill_enabled', lambda _: False)
    rows = store.client.rows
    rows[ROW]['server_batch_audio_received'] = False
    paths = [wal(tmp_path, second=f'{START.timestamp()+5:.6f}')]
    if mode == 'outside_window':
        paths = [wal(tmp_path, second=f'{END.timestamp()+10:.6f}')]
    if mode == 'malformed':
        Path(paths[0]).write_bytes(b'\x01')
    content = compute_sync_content_id(UID, paths)
    raw = Path(paths[0]).read_bytes()

    async def archive(*, verified_cid):
        if mode in ('malformed', 'no_archive'):
            return
        storage.archive_mobile_batch_raw_files(UID, paths, {'conversation_id': verified_cid})
        if mode == 'changed_original':
            name = next(iter(bucket.objects))
            first, *rest = bucket.objects[name]
            bucket.objects[name] = (first[:-1] + bytes([first[-1] ^ 1]), *rest)

    def on_inventory():
        if mode == 'consent_lost':
            rows[USER]['private_cloud_sync_enabled'] = False
        if mode == 'rollback':
            monkeypatch.delenv(flag, raising=False)

    bucket.after_list = on_inventory

    async def post():
        return await live_upload.registered_record_response(
            uid=UID,
            conversation_id=None,
            recording_session_id=SID,
            content_id=content,
            paths=paths,
            source='omi',
            client_device_id='phone',
            loaded_conversation=None,
            audio_end_seconds=END.timestamp(),
            before_coverage=archive,
            policy=SimpleNamespace(live_admission_enabled=True, live_record_enabled=True),
        )

    reply = await post()
    assert reply.status_code == 503 and reply.headers['X-Omi-Record-Retry'] == 'missing-jobs-v1'
    assert Path(paths[0]).read_bytes() == raw
    # The phone sent only its session. Its original names the conversation that the server found for it.
    originals = [row[1]['conversation_id'] for name, row in bucket.objects.items() if name.startswith('raw-mobile')]
    assert originals == ([] if mode in ('malformed', 'no_archive') else [CID])
    if mode == 'outside_window':
        assert rows[ROW]['listen_batch_producer']['token'] == 'old'
    if mode != 'healthy':
        assert JOB not in rows and not bucket.chunks() and rows[ROW]['status'] == 'in_progress'
        return
    assert len(bucket.chunks()) == 1 and rows[JOB]['partial_coordinator']
    assert not rows[ROW]['record_audio_closed'] and not rows[ROW]['listen_batch_producer']['drained']
    first_job = rows[JOB].copy()
    for _ in range(2):
        second = await post()
        assert second.status_code == 503 and second.headers['X-Omi-Record-Retry'] == 'missing-jobs-v1'
        assert rows[JOB] == first_job
    assert [key for key in rows if key[0].endswith('_jobs')] == [JOB]
    assert len(bucket.chunks()) == 1
    await exercise_drainer(store, bucket, monkeypatch, raw[4:])

    # Simulate worker completion, then use the real planner for two more
    # packets. The second includes a final half-microsecond sample boundary.
    for generation, (second, files) in enumerate(((8, 2), (9, 1)), start=1):
        jobs = [row for row in rows.values() if row.get('projection_binding')]
        assert len(jobs) == generation
        latest = jobs[-1]
        latest['state'] = 'committed'
        ledger = (*USER, 'sync_content_ledger_dev', latest['projection_binding']['content_id'])
        rows[ledger]['status'] = 'completed'
        await live.admit_recording(store, rows[JOB].copy(), now=time.time(), provider_outbox_factory=lambda: None)
        assert rows[JOB]['partial_run']['complete'] and rows[JOB]['partial_run']['generation'] == generation
        assert (await post()).status_code == 503
        before = len(bucket.chunks())
        paths = [wal(tmp_path, second=f'{START.timestamp()+second:.6f}')]
        if files == 2:
            paths.append(wal(tmp_path, second=f'{START.timestamp()+second+0.040021:.6f}', packet=b'\x01\x00' * 3))
        content = compute_sync_content_id(UID, paths)
        assert (await post()).status_code == 503
        assert len(bucket.chunks()) == before + files
        for _ in range(2):
            await live.admit_recording(store, rows[JOB].copy(), now=time.time(), provider_outbox_factory=lambda: None)
    jobs = [row for row in rows.values() if row.get('projection_binding')]
    assert len(jobs) == len({j['projection_binding']['content_id'] for j in jobs}) == 3
    assert len(bucket.chunks()) == 4
    assert len(rows[JOB]['record_retry_last']['audio_spans']) == 1
    coverage = rows[JOB]['partial_run']['coverage']
    assert len(coverage) == 3
    assert sum(span['end'] - span['start'] for span in coverage) == 323


async def exercise_drainer(store, bucket, monkeypatch, expected):
    from database.batch_pipeline_intake import admit
    from tests.unit.test_batch_pipeline_artifacts import ObjectClient
    from utils import encryption
    from utils.batch_pipeline import live, record_partial, record_provider
    from utils.batch_pipeline.artifact_policy import create_artifact_store

    class Client(ObjectClient):
        def blob(self, name, generation=None):
            if name.startswith('chunks/'):
                assert generation == bucket.objects[name][2]
                blob = bucket.blob(name)

                def read(**kwargs):
                    assert kwargs['if_generation_match'] == generation
                    if 'if_metageneration_match' in kwargs:
                        assert kwargs['if_metageneration_match'] == 1
                    return bucket.objects[name][0]

                blob.download_as_bytes = read
                return blob
            return super().blob(name, generation)

    client = Client()
    artifacts = create_artifact_store(store, client, 'synthetic-batch-bucket', encryption.ENCRYPTION_SECRET)
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setenv('BUCKET_BATCH_PIPELINE', 'synthetic-batch-bucket')
    monkeypatch.setattr(live, 'create_artifact_store', lambda *a: artifacts)
    monkeypatch.setattr(live, 'create_storage_client', lambda: client)
    monkeypatch.setattr(
        record_partial,
        'list_audio_chunks',
        lambda u, c, **kw: bucket.listing(u, c, strict_refresh=True, include_raw=True, **kw),
    )

    def enqueue(tx, item, now, *, policy):
        assert not tx.get('jobs', item.segment_id)
        tx.put(
            'jobs',
            item.segment_id,
            {
                **asdict(item),
                'state': 'ready',
                'policy': policy.to_dict(),
                'owner_key': record_partial.owner_key(item.owner_id),
                'merge_pending': True,
            },
        )
        return True

    monkeypatch.setattr(record_provider, 'admit', lambda *a, **kw: admit(*a, **kw, enqueue=enqueue))
    rows = store.client.rows
    for _ in range(3):
        await live.admit_recording(store, rows[JOB].copy(), now=int(time.time()), provider_outbox_factory=lambda: None)
    jobs = [row for row in rows.values() if row.get('projection_binding')]
    assert len(jobs) == 1 and jobs[0]['projection_binding']['partial_record']
    item = live.WorkItem(**{k: jobs[0][k] for k in live.WorkItem.__dataclass_fields__ if k in jobs[0]})
    with wave.open(io.BytesIO(artifacts.fetch_audio(item)), 'rb') as wav:
        assert wav.readframes(wav.getnframes()) == expected
