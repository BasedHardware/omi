"""The parts custody shadow counts refusals without changing an answer, storing anything or naming anyone."""

import asyncio
from copy import deepcopy
import logging
import struct
import threading
import time
from types import SimpleNamespace

from fastapi.responses import JSONResponse
from google.api_core.exceptions import NotFound
import pytest

from config.batch_pipeline_record_wal_handoff import part_shadow_percent
from database import legal_holds
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import go_session, live_upload, recording_part_shadow as shadow, recording_parts
from utils.batch_pipeline.recording_coverage import Unclear
from utils.other import storage
from utils.sync.capture_receipt_telemetry import mark
from utils.sync.upload_response_attribution import mark_rollover

START = 1700000000
NAME = f'audio_omimobilebatch_pcm16_16000_1_fs160_{START}.bin'
SENT = START + 7200
UPLOAD = dict(uid='secret-uid', cid='secret-cid', sid='secret-sid', source='omi', device='phone', clock=(SENT, SENT))
PACKET = struct.pack('<I', 320) + struct.pack('<h', 900) * 160


def wal(seconds=1.0):
    return PACKET * round(seconds * 100)


def refusal(branch='session_mismatch', bound=True):
    response = JSONResponse(status_code=409, content={'code': 'record_capture_conflict'})
    mark(response, reason='record_capture_conflict', branch=branch)
    mark_rollover(response, 'skip_target' if bound else 'skip_missing_binding')
    return response


def counts():
    found = {}
    for counter in (shadow.uploads, shadow.gaps):
        for metric in counter.collect():
            for sample in metric.samples:
                if sample.name.endswith('_total') and sample.value:
                    found[tuple(sample.labels.values())] = sample.value
    return found


@pytest.fixture
def world(monkeypatch):
    """One closed conversation over the whole file, no unit near it, and a recogniser that hears everything."""
    rows = {('users', UPLOAD['uid'], 'conversations', UPLOAD['cid']): {'record_wal_handoff_present': False}}
    state = SimpleNamespace(
        authority=lambda *args: dict(windows=[dict(id=UPLOAD['cid'], start=START - 1, end=START + 3600)], deleted=[]),
        reply=None,
        spans=lambda *args: [],
        speech=lambda pcm: [dict(start=0.0, end=len(pcm) / 32000)],
        packs=[],
        rows=rows,
        offers=[],
    )

    def open_store(namespace):
        client = StrictFirestore(state.rows)
        return SimpleNamespace(client=client, run_read_only=lambda body, deadline: read_only(client, body))

    def read_only(client, body):
        before = deepcopy(client.rows)
        try:
            return body(SimpleNamespace(transaction=client.transaction()))
        finally:
            assert client.rows == before

    def offer(uid, body):
        state.offers.append(body)
        return state.reply or dict(version=1, cuts=[dict(id=UPLOAD['cid'], first=0, limit=len(body['edges']) - 1)])

    monkeypatch.setenv('SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT', '100')
    monkeypatch.setenv('SYNC_PART_CUSTODY', 'false')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(shadow, 'FirestoreStore', open_store)
    monkeypatch.setattr(shadow, 'submit_with_context', run_now)
    monkeypatch.setattr(shadow, 'offline_pcm_speech_segments', lambda pcm: state.speech(pcm))
    monkeypatch.setattr(recording_parts, '_authority', lambda *args: state.authority(*args))
    monkeypatch.setattr(recording_parts, 'held_spans', lambda *args: state.spans(*args))
    monkeypatch.setattr(go_session, 'recording_offer_shadow', offer)
    # It can only list: any write to storage is an AttributeError, which would count as ``error``.
    bucket = SimpleNamespace(list_blobs=lambda **_: state.packs)
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: bucket)
    for counter in (shadow.uploads, shadow.gaps):
        counter.clear()
    yield state
    assert shadow._slot.acquire(blocking=False), 'the slot leaked'
    shadow._slot.release()


def run_now(executor, fn, *args):
    fn(*args)
    return SimpleNamespace(add_done_callback=lambda callback: callback(None))


def observe(raw=None, response=None, name=NAME, files=1, **changes):
    file = SimpleNamespace(read=lambda size: done((wal() if raw is None else raw)[:size]))
    response = response or refusal()
    body = bytes(response.body)
    asyncio.run(shadow.observe_early([file] * files, [name] * files, response, **{**UPLOAD, **changes}))
    assert response.status_code == 409 and bytes(response.body) == body
    return counts()


async def done(value):
    return value


def pack(raw=None, **fields):
    metadata = dict(capture_start=str(START), capture_end=str(START + 60), codec='opus')
    raw = wal() if raw is None else raw
    return SimpleNamespace(
        name='x', size=len(raw), generation=1, metadata={**metadata, **fields}, download_as_bytes=lambda **_: raw
    )


@pytest.mark.parametrize('value', [None, '', '0', '0.0', '-1', '101', 'nan', 'inf', 'true', 'yes'])
def test_only_a_percentage_turns_it_on(monkeypatch, world, value):
    if value is None:
        monkeypatch.delenv('SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT')
    else:
        monkeypatch.setenv('SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT', value)
    assert part_shadow_percent() == 0
    assert observe() == {}
    assert asyncio.run(shadow.keep_staged(['/does/not/exist'])) is None
    assert not world.offers


def test_the_sample_follows_the_percentage(monkeypatch, world):
    monkeypatch.setenv('SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT', '0.5')
    draws = iter([0.0051, 0.0049])
    monkeypatch.setattr(shadow.random, 'random', lambda: next(draws))
    assert observe() == {}
    assert observe() == {('session_mismatch', 'would_receipt'): 1, ('session_mismatch', 'none'): 1}


@pytest.mark.parametrize('branch', shadow.BRANCHES)
def test_both_branches_plan_on_the_server_clock(world, branch):
    assert observe(response=refusal(branch), clock=(SENT + 0.5, SENT))[branch, 'would_receipt'] == 1
    (offer,) = world.offers
    assert offer['edges'][0] == START - 0.5 and len(offer['edges']) == 101 and offer['trusted'] is True


@pytest.mark.parametrize(
    'changes',
    [
        dict(response=refusal(bound=False)),
        dict(device=None),
        dict(sid=None),
        dict(files=2),
        dict(name=f'audio_omi_{START}.bin'),
        dict(raw=b'\x09\x00\x00\x00torn'),
    ],
)
def test_uploads_custody_would_not_take_are_ineligible(world, changes):
    assert observe(**changes) == {('session_mismatch', 'ineligible'): 1}
    assert not world.offers


def test_an_upload_with_a_handoff_is_ineligible(world):
    next(iter(world.rows.values()))['record_wal_handoff_present'] = True
    assert observe() == {('session_mismatch', 'ineligible'): 1}


@pytest.mark.parametrize('clock', [None, (None, SENT), (SENT + 2, SENT), (SENT - 2, SENT), (START - 5, START - 5)])
def test_clock(world, clock):
    assert observe(clock=clock) == {('session_mismatch', 'clock_untrusted'): 1}


def raises(error):
    def call(*args):
        raise error

    return call


@pytest.mark.parametrize(
    'error,outcome',
    [
        (recording_parts.CloudSyncOff('cloud sync unavailable'), 'privacy_refused'),
        (BatchPrivacyBlocked('conversation_deleted'), 'privacy_refused'),
        (recording_parts._RecordingChanged('recording erased'), 'privacy_refused'),
        (recording_parts._RecordingChanged('recording changed'), 'boundary_ambiguous'),
        (KeyError('finished_at'), 'boundary_ambiguous'),
        (TimeoutError('deadline'), 'budget_skipped'),
        (RuntimeError('secret-uid secret-cid'), 'error'),
    ],
)
def test_refusals_by_the_ownership_check(world, error, outcome, caplog):
    world.authority = raises(error)
    with caplog.at_level(logging.DEBUG):
        assert observe() == {('session_mismatch', outcome): 1}
    assert not world.offers and 'secret' not in caplog.text


@pytest.mark.parametrize(
    'path,row',
    [
        ('account_deletions', {'wipe_status': 'running'}),
        (
            legal_holds.LEGAL_HOLDS_COLLECTION,
            dict(schema_version=legal_holds.LEGAL_HOLD_SCHEMA_VERSION, issuer='admin', active=True),
        ),
    ],
)
def test_a_held_or_deleted_account_is_refused_before_its_recording_is_read(world, path, row):
    world.rows[(path, UPLOAD['uid'])] = row
    world.authority = raises(AssertionError('read anyway'))
    assert observe() == {('session_mismatch', 'privacy_refused'): 1}


def test_an_upload_outside_its_own_conversation_is_ambiguous(world):
    world.authority = lambda *args: dict(windows=[dict(id='other', start=1, end=2)], deleted=[])
    assert observe() == {('session_mismatch', 'boundary_ambiguous'): 1}


@pytest.mark.parametrize('refused,outcome', [('bounds', 'boundary_ambiguous'), ('privacy', 'privacy_refused')])
def test_refusals_by_the_cutter(world, refused, outcome):
    world.reply = dict(version=1, refused=refused)
    assert observe() == {('session_mismatch', outcome): 1}


def test_silence(world):
    world.speech = lambda pcm: []
    assert observe() == {('session_mismatch', 'silent_only'): 1, ('session_mismatch', 'none'): 1}


@pytest.mark.parametrize(
    'packs,outcome',
    [
        ([pack()], 'coverage_byte_match'),
        ([pack(struct.pack('<I', 3) + b'abc')], 'coverage_time_only_mismatch'),
        ([], 'coverage_bytes_unknown'),
        ([pack(codec='pcm16')], 'coverage_bytes_unknown'),
        ([pack(b'torn')], 'coverage_bytes_unknown'),
        ([pack()] * (shadow.MAX_PACK_READS + 1), 'coverage_bytes_unknown'),
        ([pack()] * (shadow.MAX_PACKS + 1), 'coverage_bytes_unknown'),
        ([pack(capture_start=str(START + 50))], 'coverage_bytes_unknown'),
    ],
)
def test_time_coverage_is_checked_against_stored_bytes(world, packs, outcome):
    world.spans, world.packs = lambda *args: [(START - 5, START + 60)], packs
    assert observe()['session_mismatch', outcome] == 1


def test_a_vanished_pack_proves_nothing(world):
    gone = pack()
    gone.download_as_bytes = lambda **_: raises(NotFound('gone'))()
    world.spans, world.packs = lambda *args: [(START - 5, START + 60)], [gone]
    assert observe()['session_mismatch', 'coverage_bytes_unknown'] == 1


@pytest.mark.parametrize(
    'spans,gap',
    [
        ([], 'over_120s'),
        ([(START, START + 125)], 'none'),  # 15 s are left, 10 of them in the clock edge
        ([(START, START + 110)], '10_30s'),
        ([(START, START + 90)], '30_120s'),
    ],
)
def test_gap_buckets_leave_out_the_clock_edge(world, monkeypatch, spans, gap):
    monkeypatch.setattr(shadow, 'MAX_BYTES', len(wal(140)))  # PCM is large; Opus of this length is far below the limit
    world.spans = lambda *args: spans
    found = observe(wal(140))
    assert found['session_mismatch', 'would_receipt'] == 1
    assert found['session_mismatch', gap] == 1


@pytest.mark.parametrize('spans', [lambda *args: None, raises(Unclear('unit_holes'))])
def test_unclear_coverage_is_an_unknown_gap(world, spans):
    world.spans = spans
    assert observe() == {('session_mismatch', 'would_receipt'): 1, ('session_mismatch', 'unknown'): 1}


@pytest.mark.parametrize('limit,value', [('MAX_BYTES', len(wal()) - 1), ('MAX_SECONDS', 0.5), ('WORK_SECONDS', -1)])
def test_limits_drop_the_upload(world, monkeypatch, limit, value):
    monkeypatch.setattr(shadow, limit, value)
    assert observe() == {('session_mismatch', 'budget_skipped'): 1}
    assert not world.offers


def test_a_busy_process_drops_the_upload_unread(world):
    assert shadow._slot.acquire(blocking=False)
    try:
        file = SimpleNamespace(read=raises(AssertionError('read while busy')))
        asyncio.run(shadow.observe_early([file], [NAME], refusal(), **UPLOAD))
    finally:
        shadow._slot.release()
    assert counts() == {('session_mismatch', 'budget_skipped'): 1}


def test_a_slow_read_cannot_hold_the_answer(world, monkeypatch):
    monkeypatch.setattr(shadow, 'READ_SECONDS', 0.05)
    file = SimpleNamespace(read=lambda size: asyncio.sleep(30))
    started = time.monotonic()
    asyncio.run(shadow.observe_early([file], [NAME], refusal(), **UPLOAD))
    assert time.monotonic() - started < 5
    assert counts() == {('session_mismatch', 'budget_skipped'): 1}


def test_the_plan_does_not_run_in_the_request(world, monkeypatch):
    release, started, results = threading.Event(), threading.Event(), []

    def detached(executor, fn, *args):
        from concurrent.futures import Future

        future = Future()

        def work():
            started.set()
            release.wait(10)
            fn(*args)
            future.set_result(None)

        results.append(threading.Thread(target=work))
        results[0].start()
        return future

    monkeypatch.setattr(shadow, 'submit_with_context', detached)
    assert observe() == {}  # answered while the plan still waits
    assert started.wait(5)
    assert observe() == {('session_mismatch', 'budget_skipped'): 1}  # and its slot is still taken
    release.set()
    results[0].join(10)
    assert counts()['session_mismatch', 'would_receipt'] == 1


def test_a_refused_start_releases_the_slot(world, monkeypatch):
    monkeypatch.setattr(shadow, 'submit_with_context', raises(RuntimeError('pool closed')))
    assert observe() == {('session_mismatch', 'error'): 1}


@pytest.mark.parametrize(
    'answer,expected',
    [
        (
            refusal('audio_coverage_unproven'),
            {('audio_coverage_unproven', 'would_receipt'): 1, ('audio_coverage_unproven', 'none'): 1},
        ),
        (refusal('recovery_invalid'), {}),
        (JSONResponse(status_code=202, content={}), {}),
        (None, {}),
    ],
)
def test_the_full_route_keeps_its_answer_and_its_bytes(world, monkeypatch, tmp_path, answer, expected):
    path = tmp_path / NAME
    path.write_bytes(wal())

    async def route(**kwargs):
        path.unlink()  # the coverage check removes the staged file
        return answer

    monkeypatch.setattr(live_upload, '_registered_record_response', route)
    upload = dict(
        conversation_id=UPLOAD['cid'], content_id='c', paths=[str(path)], source='omi', client_device_id='phone'
    )
    call = live_upload.registered_record_response(
        uid=UPLOAD['uid'],
        policy=object(),
        audio_end_seconds=START,
        recording_session_id='s',
        measurement_clock=UPLOAD['clock'],
        **upload,
    )
    assert asyncio.run(call) is answer
    assert counts() == expected


@pytest.mark.parametrize('percent', ['0', '100'])
def test_a_call_without_its_upload_keeps_its_answer(world, monkeypatch, percent):
    answer = refusal('audio_coverage_unproven')

    async def route(**kwargs):
        return answer

    monkeypatch.setenv('SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT', percent)
    monkeypatch.setattr(live_upload, '_registered_record_response', route)
    call = live_upload.registered_record_response(uid='u', policy=object(), audio_end_seconds=START)
    assert asyncio.run(call) is answer
    assert counts() == ({('audio_coverage_unproven', 'ineligible'): 1} if percent == '100' else {})


def test_a_failed_route_releases_the_slot(world, monkeypatch, tmp_path):
    path = tmp_path / NAME
    path.write_bytes(wal())

    async def route(**kwargs):
        raise RuntimeError('route')

    monkeypatch.setattr(live_upload, '_registered_record_response', route)
    with pytest.raises(RuntimeError, match='route'):
        asyncio.run(
            live_upload.registered_record_response(
                uid='u', policy=object(), audio_end_seconds=START, paths=[str(path)], conversation_id='c'
            )
        )
    assert counts() == {}


def test_metrics_and_logs_name_nobody(world, caplog):
    with caplog.at_level(logging.DEBUG):
        observe()
    assert 'secret' not in caplog.text and NAME not in caplog.text
    for counter in (shadow.uploads, shadow.gaps):
        for metric in counter.collect():
            for sample in metric.samples:
                assert set(sample.labels.values()) <= {*shadow.BRANCHES, *shadow.OUTCOMES, *shadow.GAPS}
