"""SCA-9435: an upload refused only for its device id is compared read-only, through the upload route."""

from copy import deepcopy
import socket
import threading
import time
from types import SimpleNamespace

import pytest

from config.policy import BatchUnitPolicy
from database import sync_record_wait_cache
from tests.unit.test_record_wal_handoff import CID, ROW_PATH, UID, world  # noqa: F401
from tests.unit.test_record_wal_packet_diff import _make_opus_pack_bytes
from tests.unit.test_record_wal_rollover import (
    LATEST,
    ORIGIN,
    UNIT,
    client,  # noqa: F401
    rollover,  # noqa: F401
    router,
    session,
)
from utils.batch_pipeline import live_upload as live, record_wal_device_shadow as shadow, record_wal_packet_diff

NEW_ID = {'X-Device-Id-Hash': '87654321'}


def counts(metric, *labels):
    return {
        tuple(sample.labels[name] for name in labels): sample.value
        for family in metric.collect()
        for sample in family.samples
        if sample.name.endswith('_total') and sample.value
    }


def counted(action):
    """Results this action added, and the audio seconds it called matched and unmatched."""
    before = counts(shadow.results, 'result', 'session'), counts(shadow.audio_seconds, 'outcome')
    response = action()
    after = counts(shadow.results, 'result', 'session'), counts(shadow.audio_seconds, 'outcome')
    added = [
        {key: round(value - old.get(key, 0), 3) for key, value in new.items() if value != old.get(key, 0)}
        for old, new in zip(before, after)
    ]
    return response, *added


@pytest.fixture
def phone(rollover, monkeypatch):  # noqa: F811
    # The save step has its own tests; the count itself must write nothing.
    monkeypatch.setenv('RECORD_WAL_DEVICE_SAVE_PERCENT', '0')
    memo = {}
    redis = SimpleNamespace(
        get=memo.get,
        set=lambda key, value, **_: memo.setdefault(key, value),
        pttl=lambda key: 1000 if key in memo else -2,
    )
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: redis)
    # A capture grant names the old id, so a changed phone uploads unsigned. Production finds its record this way.
    policy = BatchUnitPolicy(batch_enabled=True, live_admission_enabled=True, live_record_enabled=True)
    monkeypatch.setattr(router, 'resolve_batch_policy', lambda _: policy)

    def offline(*args, **kwargs):
        raise ConnectionRefusedError('Redis is optional here and fails open')

    monkeypatch.setattr(socket.socket, 'connect', offline)
    rollover.memo = memo
    return rollover


def refused_unchanged(case, response, before):
    assert response.status_code == 409, response.text
    assert response.json() == {'code': 'record_capture_conflict', 'detail': 'Retain local audio', 'retryable': False}
    assert case.rows == before


@pytest.mark.parametrize('bound', [True, False])
def test_changed_id_on_one_phone_counts_a_full_match_once_and_stays_refused(phone, bound):
    if bound:
        phone.rows[session(ORIGIN)]['conversation_id'] = CID
    before = deepcopy(phone.rows)
    response, results, seconds = counted(lambda: phone.post(headers=NEW_ID))
    refused_unchanged(phone, response, before)
    assert results == {('full', 'bound' if bound else 'rollover'): 1}
    assert seconds == {('matched',): 0.2}
    # The phone's retry gets the same refusal, without a second comparison or count.
    response, results, seconds = counted(lambda: phone.post(headers=NEW_ID))
    refused_unchanged(phone, response, before)
    assert not results and not seconds


def test_partial_and_missing_audio_are_counted_apart(phone):
    before = deepcopy(phone.rows)
    # The record admitted packets 1..10 of 0..11, so two of the phone's packets are not in it.
    response, results, seconds = counted(lambda: phone.post(_make_opus_pack_bytes(phone.payloads), headers=NEW_ID))
    refused_unchanged(phone, response, before)
    assert results == {('partial', 'rollover'): 1}
    assert seconds == {('matched',): 0.2, ('unmatched',): 0.04}

    never_sent = _make_opus_pack_bytes([bytes((0xF8, 200 + i)) for i in range(10)])
    response, results, seconds = counted(lambda: phone.post(never_sent, headers=NEW_ID))
    refused_unchanged(phone, response, before)
    assert results == {('none', 'rollover'): 1}
    assert seconds == {('unmatched',): 0.2}


def test_a_second_phone_on_the_account_is_refused_even_with_identical_audio(phone):
    # Its own recording id is not this conversation's origin, whatever the bytes are.
    phone.rows[session('second-phone')] = dict(
        phone.rows[session(ORIGIN)], recording_session_id='second-phone', conversation_id='its-own'
    )
    before = deepcopy(phone.rows)
    params = dict(conversation_id=CID, recording_session_id='second-phone')
    response, results, seconds = counted(lambda: phone.post(headers=NEW_ID, params=params))
    refused_unchanged(phone, response, before)
    assert results == {('skip_origin', '-'): 1} and not seconds


@pytest.mark.parametrize(
    'change, expected',
    [
        (lambda rows: rows[ROW_PATH].update(external_data=None), 'skip_origin'),
        (lambda rows: rows[ROW_PATH].update(external_data=dict(recording_origin_id=LATEST)), 'skip_origin'),
        (lambda rows: rows.pop(session(ORIGIN)), 'skip_origin'),
        # The id is bound only under another account.
        (
            lambda rows: rows.update({('users', 'other', *session(ORIGIN)[2:]): rows.pop(session(ORIGIN))}),
            'skip_origin',
        ),
        (lambda rows: rows[ROW_PATH].update(is_locked=True), 'skip_lifecycle'),
        (lambda rows: rows[ROW_PATH].update(discarded=True), 'skip_lifecycle'),
        (lambda rows: rows[ROW_PATH].update(merge_job_id='merging'), 'skip_lifecycle'),
        (lambda rows: rows[ROW_PATH].update(v3_audio_purge_pending=True), 'skip_lifecycle'),
        (lambda rows: rows[ROW_PATH].update(record_audio_closed=False), 'skip_not_ready'),
        (lambda rows: rows[UNIT].update(state='queued'), 'skip_not_ready'),
        (lambda rows: rows['users', UID].update(private_cloud_sync_enabled=False), 'skip_privacy'),
    ],
)
def test_every_other_check_still_applies(phone, monkeypatch, change, expected):
    change(phone.rows)
    before = deepcopy(phone.rows)
    monkeypatch.setattr(record_wal_packet_diff, 'verdict', lambda *a, **kw: pytest.fail('no audio may be compared'))
    response, results, seconds = counted(lambda: phone.post(headers=NEW_ID))
    assert response.status_code == 409 and phone.rows == before
    assert [result for result, _ in results] == [expected] and not seconds


def test_another_platform_is_not_compared(phone):
    before = deepcopy(phone.rows)
    response, results, _ = counted(lambda: phone.post(headers={**NEW_ID, 'X-App-Platform': 'ios'}))
    refused_unchanged(phone, response, before)
    assert results == {('skip_platform', '-'): 1}


@pytest.mark.parametrize('off', ['false', '0', 'off', 'no'])
def test_switch_off_does_no_work(phone, monkeypatch, off):
    monkeypatch.setenv('RECORD_WAL_DEVICE_SHADOW_ENABLED', off)
    before = deepcopy(phone.rows)
    response, results, seconds = counted(lambda: phone.post(headers=NEW_ID))
    refused_unchanged(phone, response, before)
    assert not results and not seconds and not phone.memo and not phone.snapshots


@pytest.mark.parametrize('state, again', [('check_failed', False), ('timed_out', True), ('authority_refused', True)])
def test_errors_are_counted_apart_and_only_a_failed_check_waits_out_the_memo(phone, monkeypatch, state, again):
    before = deepcopy(phone.rows)
    monkeypatch.setattr(record_wal_packet_diff, 'verdict', lambda *a, **kw: record_wal_packet_diff.PacketDiff(state))
    for expected in (True, again):
        response, results, seconds = counted(lambda: phone.post(headers=NEW_ID))
        refused_unchanged(phone, response, before)
        assert results == ({(state, 'rollover'): 1} if expected else {}) and not seconds


def test_a_record_still_transcribing_is_compared_once_it_is_ready(phone):
    phone.rows[UNIT].update(state='queued')
    for _ in range(2):
        response, results, _ = counted(lambda: phone.post(headers=NEW_ID))
        assert response.status_code == 409 and results == {('skip_not_ready', 'rollover'): 1}
    phone.rows[UNIT].update(state='committed')
    before = deepcopy(phone.rows)
    response, results, seconds = counted(lambda: phone.post(headers=NEW_ID))
    refused_unchanged(phone, response, before)
    assert results == {('full', 'rollover'): 1} and seconds == {('matched',): 0.2}


def test_a_broken_or_busy_comparison_never_changes_the_answer(phone, monkeypatch):
    before = deepcopy(phone.rows)
    with monkeypatch.context() as patch:
        patch.setattr(shadow, 'cached_coverage_wait', lambda _: 1 / 0)
        response, results, _ = counted(lambda: phone.post(headers=NEW_ID))
        refused_unchanged(phone, response, before)
        assert results == {('check_failed', '-'): 1}
    assert shadow._slot.acquire(blocking=False)
    try:
        response, results, _ = counted(lambda: phone.post(headers=NEW_ID))
        refused_unchanged(phone, response, before)
        assert results == {('skipped_busy', '-'): 1}
    finally:
        shadow._slot.release()
    # The slot is free again, and the file is still counted once it can be compared.
    _, results, _ = counted(lambda: phone.post(headers=NEW_ID))
    assert results == {('full', 'rollover'): 1}


def test_a_stuck_comparison_cannot_hold_the_refusal_or_free_its_slot(phone, monkeypatch):
    before = deepcopy(phone.rows)
    release, deadlines = threading.Event(), []

    def stuck(*args, **_):
        deadlines.append(args[6].deadline)
        release.wait(10)
        return record_wal_packet_diff.PacketDiff('matched', 0.2)

    monkeypatch.setattr(record_wal_packet_diff, 'DEADLINE_SECONDS', 0.5)
    monkeypatch.setattr(record_wal_packet_diff, 'verdict', stuck)
    # Its own slot: the abandoned task may outlive this test's event loop.
    monkeypatch.setattr(shadow, '_slot', threading.BoundedSemaphore(1))
    started = time.monotonic()
    try:
        response, results, seconds = counted(lambda: phone.post(headers=NEW_ID))
        assert time.monotonic() - started < 5
        refused_unchanged(phone, response, before)
        assert results == {('timed_out', '-'): 1} and not seconds and not phone.memo
        # Its thread still reads, under the deadline set before it was queued.
        assert deadlines and deadlines[0] < time.monotonic()
        assert not shadow._slot.acquire(blocking=False)
    finally:
        release.set()


def test_time_queued_for_a_worker_counts_against_the_limit(phone, monkeypatch):
    before = deepcopy(phone.rows)
    run = shadow.run_blocking

    async def queued(executor, *args, **kwargs):
        if executor is shadow.sync_executor:
            await shadow.asyncio.sleep(10)
        return await run(executor, *args, **kwargs)

    monkeypatch.setattr(record_wal_packet_diff, 'DEADLINE_SECONDS', 0.5)
    monkeypatch.setattr(record_wal_packet_diff, 'verdict', lambda *a, **kw: pytest.fail('compared after the limit'))
    monkeypatch.setattr(shadow, 'run_blocking', queued)
    monkeypatch.setattr(shadow, '_slot', threading.BoundedSemaphore(1))
    started = time.monotonic()
    response, results, seconds = counted(lambda: phone.post(headers=NEW_ID))
    assert time.monotonic() - started < 5
    refused_unchanged(phone, response, before)
    assert results == {('timed_out', '-'): 1} and not seconds


def test_only_an_expired_upload_whose_device_alone_differs_is_compared(phone, monkeypatch):
    async def unexpected(**_):
        pytest.fail('not a changed device')

    monkeypatch.setattr(shadow, 'observe', unexpected)
    assert phone.post().status_code == 202
    monkeypatch.setattr(live, 'record_wait_expired', lambda _: False)
    assert phone.post(headers=NEW_ID).status_code == 503
    monkeypatch.undo()


@pytest.mark.parametrize(
    'stored, sent, same',
    [
        ('ios_aaaaaaaa', 'ios_bbbbbbbb', True),
        ('ios_aaaaaaaa', 'ios_aaaaaaaa', False),
        ('ios_aaaaaaaa', 'android_bbbbbbbb', False),
        (None, 'ios_bbbbbbbb', False),
        ('ios_aaaaaaaa', None, False),
        ('aaaaaaaa', 'bbbbbbbb', False),
        ('_aaaaaaaa', '_bbbbbbbb', False),
    ],
)
def test_same_platform(stored, sent, same):
    assert shadow.same_platform(stored, sent) is same
