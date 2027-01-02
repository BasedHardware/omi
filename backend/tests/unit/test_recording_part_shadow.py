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


COUNTERS = (shadow.uploads, shadow.multi_uploads, shadow.multi_files, shadow.gaps)
PREFIX = {shadow.multi_uploads: ('multi',), shadow.multi_files: ('file',)}


def wal(seconds=1.0):
    return PACKET * round(seconds * 100)


def refusal(branch='session_mismatch', bound=True):
    response = JSONResponse(status_code=409, content={'code': 'record_capture_conflict'})
    mark(response, reason='record_capture_conflict', branch=branch)
    mark_rollover(response, 'skip_target' if bound else 'skip_missing_binding')
    return response


def counts():
    found = {}
    for counter in COUNTERS:
        for metric in counter.collect():
            for sample in metric.samples:
                if sample.name.endswith('_total') and sample.value:
                    labels = tuple(value for value in sample.labels.values() if value)
                    found[(*PREFIX.get(counter, ()), *labels)] = sample.value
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
    monkeypatch.setattr(shadow, 'touching_units', lambda *args: state.spans(*args))
    monkeypatch.setattr(shadow, 'sound_spans', lambda store, units, deadline, known: units)
    monkeypatch.setattr(go_session, 'recording_offer_shadow', offer)
    # It can only list: any write to storage is an AttributeError, which would count as ``error``.
    bucket = SimpleNamespace(list_blobs=lambda **_: state.packs)
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: bucket)
    for counter in COUNTERS:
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
    names = [name] * files if isinstance(name, str) else name
    asyncio.run(shadow.observe_early([file] * files, names, response, **{**UPLOAD, **changes}))
    assert response.status_code == 409 and bytes(response.body) == body
    return counts()


async def done(value):
    return value


def pack(raw=None, generation=1, name='x', **fields):
    metadata = dict(capture_start=str(START), capture_end=str(START + 60), codec='opus')
    raw = wal() if raw is None else raw
    return SimpleNamespace(
        name=name,
        size=len(raw),
        generation=generation,
        metadata={**metadata, **fields},
        download_as_bytes=lambda **_: raw,
    )


def many(outcome, reason='', files=2, *, each=None, gap=None):
    """The counts of one upload of several files. ``each``: the labels of its files, when they differ."""
    labels = tuple(filter(None, (outcome, reason)))
    found = {
        ('session_mismatch', 'ineligible', 'multi_file'): 1,
        ('multi', 'session_mismatch', *labels): 1,
        **{('file', 'session_mismatch', *key): count for key, count in (each or {labels: files}).items()},
    }
    return found | ({('session_mismatch', 'many', gap): 1} if gap else {})


def names(count, step=1):
    return [NAME.replace(str(START), str(START + step * index)) for index in range(count)]


def test_unset_samples_one_percent(monkeypatch):
    monkeypatch.delenv('SYNC_PART_CUSTODY_SHADOW_SAMPLE_PCT', raising=False)
    assert part_shadow_percent() == 1


@pytest.mark.parametrize('value', ['', '0', '0.0', '-1', '101', 'nan', 'inf', 'false', 'off'])
def test_zero_or_no_percentage_kills_it(monkeypatch, world, value):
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
    assert observe() == {('session_mismatch', 'would_receipt'): 1, ('session_mismatch', 'one', 'none'): 1}


@pytest.mark.parametrize('branch', shadow.BRANCHES)
def test_both_branches_plan_on_the_server_clock(world, branch):
    assert observe(response=refusal(branch), clock=(SENT + 0.5, SENT))[branch, 'would_receipt'] == 1
    (offer,) = world.offers
    assert offer['edges'][0] == START - 0.5 and len(offer['edges']) == 101 and offer['trusted'] is True


@pytest.mark.parametrize(
    'changes,reason',
    [
        (dict(response=refusal(bound=False)), 'unbound'),
        (dict(device=None), 'no_device'),
        (dict(sid=None), 'no_session'),
        (dict(sid=None, clock=None), 'no_session'),
        (dict(name=f'audio_omi_{START}.bin'), 'wal_name'),
        (dict(name=f'audio_omi_opus_16000_1_fs320_clke1_{START}.bin'), 'wal_name'),
        (dict(name=f'audio_omi_mulaw_16000_1_fs160_{START}.bin'), 'wal_format'),
        (dict(raw=b'\x09\x00\x00\x00torn'), 'wal_format'),
    ],
)
def test_uploads_custody_would_not_take_are_ineligible(world, changes, reason):
    assert observe(**changes) == {('session_mismatch', 'ineligible', reason): 1}
    assert not world.offers


def test_an_upload_with_a_handoff_is_ineligible(world):
    next(iter(world.rows.values()))['record_wal_handoff_present'] = True
    assert observe() == {('session_mismatch', 'ineligible', 'handoff_held'): 1}


@pytest.mark.parametrize(
    'clock,reason',
    [
        (None, 'missing'),
        ((None, SENT), 'missing'),
        (('soon', SENT), 'missing'),
        (('nan', SENT), 'missing'),
        ((SENT + 2, SENT), 'ahead'),
        ((SENT + 7200, SENT), 'ahead'),
        ((SENT - 2, SENT), 'late_1_5s'),
        ((SENT - 5, SENT), 'late_1_5s'),
        ((SENT - 6, SENT), 'late_over_5s'),
        ((SENT - 7200, SENT), 'late_over_5s'),
        ((START - 5, START - 5), 'future_end'),
    ],
)
def test_clock(world, clock, reason):
    assert observe(clock=clock) == {('session_mismatch', 'clock_untrusted', reason): 1}


def raises(error):
    def call(*args):
        raise error

    return call


def blocked(reason, sync_disabled=False):
    error = BatchPrivacyBlocked(reason)
    error.account_sync_disabled = sync_disabled
    return error


@pytest.mark.parametrize(
    'error,labels',
    [
        (blocked('conversation_deleted'), ('privacy_refused', 'deleted_overlap')),
        (blocked('recording_privacy_changed', sync_disabled=True), ('privacy_refused', 'sync_off')),
        (blocked('recording_privacy_changed'), ('privacy_refused', 'other')),
        (blocked('account_deleted'), ('privacy_refused', 'other')),
        (recording_parts._RecordingChanged('recording erased'), ('privacy_refused', 'deleted_overlap')),
        (recording_parts._RecordingChanged('unknown deleted interval'), ('privacy_refused', 'merged_marker')),
        (recording_parts._RecordingChanged('recording changed'), ('boundary_ambiguous',)),
        (KeyError('finished_at'), ('boundary_ambiguous',)),
        (TimeoutError('deadline'), ('budget_skipped',)),
        (RuntimeError('secret-uid secret-cid'), ('error',)),
    ],
)
def test_refusals_by_the_ownership_check(world, error, labels, caplog):
    world.authority = raises(error)
    with caplog.at_level(logging.DEBUG):
        assert observe() == {('session_mismatch', *labels): 1}
    assert not world.offers and 'secret' not in caplog.text


@pytest.mark.parametrize(
    'user,reason',
    [
        ({'private_cloud_sync_enabled': False}, 'sync_off'),
        ({}, 'sync_unset'),
        ({'private_cloud_sync_enabled': True, 'data_protection_level': 'e2ee'}, 'other'),
    ],
)
def test_a_missing_sync_setting_is_told_from_one_that_is_off(world, user, reason):
    world.rows['users', UPLOAD['uid']] = user
    # the real account check of custody
    world.authority = lambda client, tx, uid, context: recording_parts._check_account(user)
    assert observe(files=3) == many('privacy_refused', reason, files=3)
    assert not world.offers


@pytest.mark.parametrize(
    'path,row,reason',
    [
        ('account_deletions', {'wipe_status': 'running'}, 'other'),
        (
            legal_holds.LEGAL_HOLDS_COLLECTION,
            dict(schema_version=legal_holds.LEGAL_HOLD_SCHEMA_VERSION, issuer='admin', active=True),
            'legal_hold',
        ),
    ],
)
@pytest.mark.parametrize('files', [1, 2])
def test_a_held_or_deleted_account_is_refused_before_its_recording_is_read(world, path, row, reason, files):
    world.rows[(path, UPLOAD['uid'])] = row
    world.authority = raises(AssertionError('read anyway'))
    expected = {('session_mismatch', 'privacy_refused', reason): 1}
    assert observe(files=files) == (expected if files == 1 else many('privacy_refused', reason, files=2))


def test_an_upload_outside_its_own_conversation_is_ambiguous(world):
    world.authority = lambda *args: dict(windows=[dict(id='other', start=1, end=2)], deleted=[])
    assert observe() == {('session_mismatch', 'boundary_ambiguous'): 1}


@pytest.mark.parametrize(
    'refused,labels', [('bounds', ('boundary_ambiguous',)), ('privacy', ('privacy_refused', 'other'))]
)
def test_refusals_by_the_cutter(world, refused, labels):
    world.reply = dict(version=1, refused=refused)
    assert observe() == {('session_mismatch', *labels): 1}


def test_silence(world):
    world.speech = lambda pcm: []
    assert observe() == {('session_mismatch', 'silent_only'): 1, ('session_mismatch', 'one', 'none'): 1}


@pytest.mark.parametrize(
    'packs,outcome',
    [
        ([pack()], 'coverage_byte_match'),
        ([pack(struct.pack('<I', 3) + b'abc')], 'coverage_time_only_mismatch'),
        ([], 'coverage_bytes_unknown'),
        ([pack(codec='pcm16')], 'coverage_bytes_unknown'),
        ([pack(b'torn')], 'coverage_bytes_unknown'),
        ([pack(generation=n) for n in range(shadow.MAX_PACK_READS + 1)], 'coverage_bytes_unknown'),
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
    assert found['session_mismatch', 'one', gap] == 1


@pytest.mark.parametrize('spans', [lambda *args: None, raises(Unclear('unit_holes'))])
def test_unclear_coverage_is_an_unknown_gap(world, spans):
    world.spans = spans
    assert observe() == {('session_mismatch', 'would_receipt'): 1, ('session_mismatch', 'one', 'unknown'): 1}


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
            {('audio_coverage_unproven', 'would_receipt'): 1, ('audio_coverage_unproven', 'one', 'none'): 1},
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
        path.unlink(missing_ok=True)  # the coverage check removes the staged file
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

    bare = live_upload.registered_record_response(uid='u', policy=object(), audio_end_seconds=START)
    assert asyncio.run(bare) is answer  # the shadow cannot fail a call that lacks the upload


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
        observe(files=2)
    assert 'secret' not in caplog.text and NAME not in caplog.text
    reasons = {reason for each in shadow.REASONS.values() for reason in each}
    known = {*shadow.BRANCHES, *shadow.OUTCOMES, *reasons, *shadow.GAPS, 'one', 'many'}
    for counter in COUNTERS:
        for metric in counter.collect():
            for sample in metric.samples:
                assert set(sample.labels.values()) <= known


def reads(world, refuse=lambda start, end: None):
    """Record each ownership read, and refuse those ``refuse`` has an error for."""
    asked = []
    allowed = world.authority

    def authority(client, tx, uid, context):
        asked.append((context['start'] - START, context['end'] - START))
        error = refuse(*asked[-1])
        if error:
            raise error
        return allowed()

    world.authority = authority
    return asked


def test_several_files_are_planned_after_one_ownership_read_and_one_unit_read(world):
    asked, near, packs = reads(world), [], pack()
    downloads = []
    packs.download_as_bytes = lambda **_: downloads.append(1) or wal()
    world.packs, world.spans = [packs], lambda *args: near.append(args[0]) or [(START - 5, START + 60)]
    assert observe(files=4, name=names(4)) == many('coverage_byte_match', files=4, gap='none')
    assert asked == [(0, 4)]
    assert [offer['edges'][0] - START for offer in world.offers] == [0, 1, 2, 3]
    assert len(near) == 4 and len(set(map(id, near))) == 1  # one snapshot, which remembers what it read
    assert len(downloads) == 1


def test_one_refused_file_refuses_the_upload_and_is_found_by_halves(world):
    # Only the third second is refused.
    asked = reads(
        world,
        lambda start, end: recording_parts._RecordingChanged('unproven conversation') if start < 3 <= end else None,
    )
    expected = many('boundary_ambiguous', each={('boundary_ambiguous',): 1, ('would_receipt',): 3})
    assert observe(files=4, name=names(4)) == expected
    assert asked == [(0, 4), (0, 2), (2, 4), (2, 3), (3, 4)]


def test_ownership_reads_are_limited(world):
    asked = reads(world, lambda start, end: recording_parts._RecordingChanged('recording changed'))
    found = observe(files=20, name=names(20))
    assert len(asked) == shadow.MAX_AUTHORITY_READS
    assert found['multi', 'session_mismatch', 'boundary_ambiguous'] == 1
    assert sum(count for key, count in found.items() if key[0] == 'file') == 20
    assert found['file', 'session_mismatch', 'budget_skipped'] > 0 and not world.offers


def test_a_late_merge_marker_refuses_every_file_after_two_reads(world):
    asked = reads(world, lambda start, end: recording_parts._RecordingChanged('unknown deleted interval'))
    assert observe(files=20, name=names(20)) == many('privacy_refused', 'merged_marker', files=20)
    assert asked == [(0, 20), (19, 20)]


def test_a_merge_marker_that_only_the_early_files_see(world):
    reads(
        world, lambda start, end: recording_parts._RecordingChanged('unknown deleted interval') if start < 1 else None
    )
    each = {('privacy_refused', 'merged_marker'): 1, ('would_receipt',): 3}
    assert observe(files=4, name=names(4)) == many('privacy_refused', 'merged_marker', each=each)


@pytest.mark.parametrize(
    'error', [blocked('data_protection_changed'), blocked('recording_privacy_changed', sync_disabled=True)]
)
def test_an_account_that_refuses_is_asked_once(world, error):
    asked = reads(world, lambda start, end: error)
    reason = 'sync_off' if error.account_sync_disabled else 'other'
    assert observe(files=8, name=names(8)) == many('privacy_refused', reason, files=8)
    assert len(asked) == 1


def test_a_file_outside_the_conversation_gets_no_window_of_another_file(world):
    window = dict(id=UPLOAD['cid'], start=START, end=START + 1)
    world.authority = lambda *args: dict(windows=[window], deleted=[])
    each = {('would_receipt',): 1, ('boundary_ambiguous',): 1}
    assert observe(files=2, name=names(2, step=10)) == many('boundary_ambiguous', each=each)
    assert len(world.offers) == 1


def test_a_bad_file_does_not_hide_the_others(world):
    each = {('ineligible', 'wal_name'): 1, ('would_receipt',): 1}
    assert observe(files=2, name=[f'audio_omi_{START}.bin', NAME]) == many('ineligible', 'wal_name', each=each)


@pytest.mark.parametrize(
    'changes,reason', [(dict(sid=None), 'no_session'), (dict(response=refusal(bound=False)), 'unbound')]
)
def test_several_files_that_custody_is_never_offered(world, changes, reason):
    assert observe(files=3, **changes) == many('ineligible', reason, files=3)


def test_the_file_count_comes_before_the_clock(world):
    assert observe(files=2, clock=(SENT - 2, SENT)) == many('clock_untrusted', 'late_1_5s')


def test_the_longest_gap_of_all_files_is_counted(world, monkeypatch):
    monkeypatch.setattr(shadow, 'MAX_BYTES', 2 * len(wal(30)))
    world.spans = lambda view, uid, cid, start, end: [] if start > START else [(START, START + 30)]
    found = observe(wal(30), files=2, name=names(2, step=30))
    assert found == many('would_receipt', each={('would_receipt',): 1, ('coverage_bytes_unknown',): 1}, gap='10_30s')


@pytest.mark.parametrize('limit,value', [('MAX_BYTES', 2 * len(wal()) - 1), ('MAX_FILES', 1), ('WORK_SECONDS', -1)])
def test_limits_are_for_all_files_together(world, monkeypatch, limit, value):
    monkeypatch.setattr(shadow, limit, value)
    assert observe(files=2) == many('budget_skipped')
    assert not world.offers


def test_the_length_limit_is_for_all_files_together(world, monkeypatch):
    monkeypatch.setattr(shadow, 'MAX_SECONDS', 1.5)
    assert observe(files=2) == many('budget_skipped', each={('would_receipt',): 1, ('budget_skipped',): 1})


def test_reading_stops_at_the_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(shadow, 'MAX_BYTES', 9)
    path = tmp_path / 'x'
    path.write_bytes(b'1234567')
    assert shadow._read_staged([path] * 3) == [b'1234567', b'123', b'']
    file = SimpleNamespace(read=lambda size: done(b'1234567'[:size]))
    assert asyncio.run(shadow._read_request([file] * 3)) == [b'1234567', b'123', b'']


def test_staged_files_are_planned_together(world, tmp_path):
    paths = []
    for name in names(2):
        paths.append(tmp_path / name)
        paths[-1].write_bytes(wal())

    async def run():
        sample = await shadow.keep_staged([str(path) for path in paths])
        sample.finish(refusal(), **UPLOAD)

    asyncio.run(run())
    assert counts() == many('would_receipt', gap='none')
