"""Replaced clocks change trust without opting into recovery identity."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import json

import pytest

from database.batch_engine_pin import EnginePin
from tests.unit.test_batch_pipeline_audio import pcm
from tests.unit.test_sync_capture_time_skew import _default_skew, client  # noqa: F401
from tests.unit.test_sync_future_recovery_admission import RECEIVED, admission, anchors, upload  # noqa: F401
from utils.batch_pipeline import go_session, go_session_intake, intake_support, projection, projection_parts
from utils.batch_pipeline.capture_decode import decode_units
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.pcm_overlap import slice_units
from utils.conversations import pre_pairing_quarantine as pairing
from config.policy import BatchUnitPolicy


@pytest.fixture(autouse=True)
def ordinary(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_INTAKE_SILENCE_DROP_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_UPLOAD_COALESCING_ENABLED', 'false')


RECENT = int(RECEIVED) - 7200
EARLY = 1600000000


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('mark', ['', '_clkerun1'])
@pytest.mark.parametrize('stamp', [0, 1, EARLY, RECENT])
def test_upload_clock(admission, tmp_path, monkeypatch, enabled, mark, stamp):
    client, store, _, staged = admission
    monkeypatch.setenv('SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', str(enabled))
    name = f'audio_omi_pcm16_16000{mark}_{stamp}.bin'
    payload = Path(pcm(tmp_path, RECENT, 16000)).read_bytes()
    response = upload(client, name, payload)
    if not stamp:
        assert response.status_code == 400 and response.json()['code'] == 'invalid_capture_time'
        assert not staged
        return
    assert response.status_code == 202, response.text
    [(item, _)] = staged
    work = WorkItem.from_dict(store.rows['jobs', item.segment_id])
    early = stamp != RECENT
    recovery = bool(mark and enabled and not early)
    assert work.capture_time_trust == ('untrusted' if early or mark else None)
    assert work.capture_at == (RECEIVED - 1 if early else stamp)
    assert work.capture_clock_reset == early
    assert work.estimated_capture == (early or bool(mark and not enabled))
    assert work.conversation_id.startswith('receipt-') == recovery
    assert work.receipt_recovery == recovery
    assert upload(client, name, payload).json()['job_id'] == response.json()['job_id']
    assert len(staged) == 1


@pytest.mark.parametrize('stamp,mark', [(EARLY, ''), (RECENT, '_clkeabc')])
def test_old_receipt_survives_retry(admission, monkeypatch, tmp_path, stamp, mark):
    client, store, _, staged = admission
    monkeypatch.setenv('SYNC_FUTURE_CAPTURE_CLAMP_ENABLED', 'false')
    name = f'audio_omi_pcm16_16000{mark}_{stamp}.bin'
    payload = Path(pcm(tmp_path, RECENT, 16000)).read_bytes()
    with monkeypatch.context() as old:
        old.setattr(intake_support, 'estimated_capture', lambda unit: False)
        first = upload(client, name, payload)
    assert first.status_code == 202
    [(item, _)] = staged
    assert item.capture_time_trust is None
    second = upload(client, name, payload)
    assert second.status_code == 202 and first.json()['job_id'] == second.json()['job_id']
    assert len(staged) == 1 and sum(table == 'jobs' for table, _ in store.rows) == 1


def test_estimate_survives_packing_splitting_and_trimming(tmp_path, monkeypatch):
    monkeypatch.setenv('SYNC_CLOCK_RUN_PARTITION_ENABLED', 'false')
    first = pcm(tmp_path, RECENT, 16000)
    middle = pcm(tmp_path, f'clkeabc_{RECENT + 1}', 16000)
    last = pcm(tmp_path, RECENT + 2, 16000)
    units = list(decode_units([first, middle, last], max_seconds=1.5))
    assert [(u.capture_at, u.estimated_clock) for u in units] == [(RECENT, True), (RECENT + 1.5, True)]
    assert next(slice_units(units[0], [(8000, 24000)])).estimated_clock
    units = list(decode_units([pcm(tmp_path, f'clkeabc_{RECENT}', 16000), pcm(tmp_path, RECENT + 90)]))
    assert [u.estimated_clock for u in units] == [True, False]


@pytest.mark.parametrize('capture', [RECENT, RECEIVED - 1])
def test_projected_words_and_placement_survive_for_paired_owner(capture):
    work = WorkItem(
        'segment', 'synthetic', capture, 'gs://synthetic/audio', 1, Priority.RECENT, conversation_id='original'
    )
    binding = ProjectionBinding('synthetic', 'job', 'content', ('segment',))
    payload = {
        'audio_seconds': 1,
        'speech_seconds': 1,
        'words': [{'word': 'Test.', 'timestamp': [0, 1]}],
        'diarization': {'turns': [{'start': 0, 'end': 1, 'speaker': 'SPEAKER_00'}]},
    }

    def project(item):
        [(part, body)] = projection_parts.split_result(item, payload)
        assert part.conversation_id == work.conversation_id
        return projection.build_incoming(part, binding, body)

    before = project(work)
    after = project(replace(work, capture_time_trust='untrusted', estimated_capture=True))
    assert after['capture_time_trust'] == 'untrusted'
    for key in ('id', 'started_at', 'finished_at', 'sync_clock_run'):
        assert after.get(key) == before.get(key)
    assert (
        [s['text'] for s in after['transcript_segments']]
        == [s['text'] for s in before['transcript_segments']]
        == ['Test.']
    )
    assert pairing.has_untrusted_recording([after])
    paired = datetime.fromtimestamp(RECEIVED, timezone.utc) - timedelta(days=365)
    assert not pairing.should_quarantine_untrusted_conversation(after, paired)
    assert pairing.should_quarantine_untrusted_conversation(after, after['started_at'] + timedelta(minutes=16))


@pytest.mark.asyncio
@pytest.mark.parametrize('stamp,mark', [(EARLY, ''), (RECENT, '_clkeabc'), (RECENT, '')])
async def test_go_admission_preserves_original_handle(tmp_path, monkeypatch, stamp, mark):
    owner = 'synthetic'
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda *a, **kw: True)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda *a: True)
    monkeypatch.setattr(go_session_intake, 'select_intake_route', lambda *a, **kw: (None, False, None))
    posts = []

    def workerd(method, path, uid, body, **kwargs):
        wire = json.loads(body)
        posts.append(wire)
        return {'version': 1, 'disposition': 'accepted', 'upload_id': go_session.upload_handle(wire['chunk_keys'])}

    monkeypatch.setattr(go_session, '_call', workerd)

    async def send():
        path = pcm(tmp_path, f'{mark[1:]}_{stamp}' if mark else stamp, 16000)
        response = await go_session_intake.admit_session_upload(
            owner,
            [path],
            None,
            EnginePin('go', 1),
            SimpleNamespace(generation=0),
            WorkItem('segment', owner, RECENT, 'pending', 1, Priority.RECENT),
            BatchUnitPolicy(batch_enabled=True),
            'multi',
            'omi',
            None,
            False,
            'backfill',
            None,
            intake_context={'capture_received_at': RECEIVED} if stamp == EARLY else {},
            store=None,
            vendor_table=False,
            unsupported=False,
            record_owned=False,
            user={},
        )
        assert response.status_code == 202
        return json.loads(response.body)['job_id']

    with monkeypatch.context() as old:
        old.setattr(go_session_intake, 'estimated_capture', lambda unit: False)
        handle = await send()
    assert await send() == handle
    before, after = posts
    [chunk] = after['chunks']
    assert chunk['capture_at'] == (RECEIVED - 1 if stamp == EARLY else stamp)
    assert chunk['meta'].pop('estimated_capture', False) == bool(mark or stamp == EARLY)
    assert not chunk['meta']['untrusted_capture'] and 'recovery_id' not in chunk['meta']
    assert before == after
