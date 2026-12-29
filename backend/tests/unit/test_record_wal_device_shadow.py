"""SCA-9435: an upload refused only for its device id is compared read-only, through the upload route."""

import asyncio
from concurrent.futures import Future
from copy import deepcopy
import socket
import threading
import time
from types import SimpleNamespace

import pytest

from config.policy import BatchUnitPolicy
from database import sync_record_wait_cache
from tests.unit.test_record_wal_handoff import CID, ROW_PATH, UID, world  # noqa: F401
from tests.unit.test_record_wal_packet_diff import _add_custom_opus_pack, _make_opus_pack_bytes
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
    totals = {}
    for family in metric.collect():
        for sample in family.samples:
            if sample.name.endswith('_total') and sample.value:
                key = tuple(sample.labels[name] for name in labels)
                totals[key] = totals.get(key, 0) + sample.value
    return totals


def settled():
    """The comparison runs after the reply. Its slot is free once it has finished."""
    assert shadow._slot.acquire(timeout=10)
    shadow._slot.release()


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
    memo = {}
    redis = SimpleNamespace(
        get=memo.get,
        set=lambda key, value, **_: None if key in memo else (memo.update({key: value}) or True),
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
    post = rollover.post

    def post_and_settle(*args, **kwargs):
        response = post(*args, **kwargs)
        settled()
        return response

    rollover.reply = post
    rollover.post = post_and_settle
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


@pytest.mark.parametrize('state', ['check_failed', 'timed_out', 'authority_refused'])
def test_errors_are_counted_apart_and_compared_again(phone, monkeypatch, state):
    before = deepcopy(phone.rows)
    monkeypatch.setattr(record_wal_packet_diff, 'verdict', lambda *a, **kw: record_wal_packet_diff.PacketDiff(state))
    for _ in range(2):
        response, results, seconds = counted(lambda: phone.post(headers=NEW_ID))
        refused_unchanged(phone, response, before)
        assert results == {(state, 'rollover'): 1} and not seconds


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
        patch.setattr(shadow, 'submit_with_context', lambda *_: 1 / 0)
        response, results, _ = counted(lambda: phone.post(headers=NEW_ID))
        refused_unchanged(phone, response, before)
        assert results == {('check_failed', '-'): 1}
    assert shadow._slot.acquire(blocking=False)
    try:
        response, results, _ = counted(lambda: phone.reply(headers=NEW_ID))
        refused_unchanged(phone, response, before)
        assert results == {('skipped_busy', '-'): 1}
    finally:
        shadow._slot.release()
    # The slot is free again, and the file is still counted once it can be compared.
    _, results, _ = counted(lambda: phone.post(headers=NEW_ID))
    assert results == {('full', 'rollover'): 1}


@pytest.mark.parametrize('path', ['busy', 'link'])
@pytest.mark.parametrize('broken', ['counter', 'logger'])
def test_failed_reporting_cannot_change_the_answer(phone, monkeypatch, path, broken):
    before = deepcopy(phone.rows)
    monkeypatch.setattr(shadow, '_slot', threading.BoundedSemaphore(1))
    if path == 'busy':
        assert shadow._slot.acquire(blocking=False)
    else:
        monkeypatch.setattr(shadow, 'os', SimpleNamespace(link=lambda *_: 1 / 0))
    target, name = (shadow.results, 'labels') if broken == 'counter' else (shadow.logger, 'info')

    def fail(*_, **__):
        raise OSError('reporting is down')

    monkeypatch.setattr(target, name, fail)
    refused_unchanged(phone, phone.reply(headers=NEW_ID), before)
    # The slot still belongs to whoever held it, and no link is left.
    assert shadow._slot.acquire(blocking=False) is (path == 'link')
    assert not list(shadow.Path('syncing').glob('.device-shadow*'))


def test_a_comparison_no_worker_starts_in_time_is_dropped(phone, monkeypatch):
    before, queued = deepcopy(phone.rows), []

    def never_started(_, fn, *args):
        queued.append(Future())
        assert args[-1] <= time.monotonic() + 0.5 and all(shadow.Path(link).exists() for link in args[4])
        return queued[0]

    monkeypatch.setattr(shadow, 'submit_with_context', never_started)
    monkeypatch.setattr(shadow, '_slot', threading.BoundedSemaphore(1))
    monkeypatch.setattr(record_wal_packet_diff, 'DEADLINE_SECONDS', 0.5)

    async def refused_then_idle():
        paths = [str(staged)]
        shadow.launch(
            store=None,
            uid=UID,
            cid=CID,
            content_id='c',
            paths=paths,
            source='omi',
            device='d',
            session_id='s',
            artifacts=None,
        )
        assert not shadow._slot.acquire(blocking=False)
        await asyncio.sleep(1)

    staged = shadow.Path('syncing') / 'queued-upload.bin'
    staged.parent.mkdir(exist_ok=True)
    staged.write_bytes(b'x')
    try:
        _, results, _ = counted(lambda: asyncio.run(refused_then_idle()))
    finally:
        staged.unlink()
    assert results == {('timed_out', '-'): 1} and queued[0].cancelled() and phone.rows == before
    assert shadow._slot.acquire(blocking=False) and not list(shadow.Path('syncing').glob('.device-shadow*'))


def test_links_a_killed_process_left_are_removed_by_the_next_comparison(phone):
    shadow._LINKS.mkdir(parents=True)
    (shadow._LINKS / 'left-over.bin').write_bytes(b'audio')
    _, results, _ = counted(lambda: phone.post(headers=NEW_ID))
    assert results == {('full', 'rollover'): 1} and not shadow._LINKS.exists()


def test_the_reply_never_waits_for_the_comparison(phone, monkeypatch):
    before, compare = deepcopy(phone.rows), shadow._compare
    release, files = threading.Event(), []

    def slow(store, uid, cid, paths, *rest):
        assert release.wait(10)
        files.extend(paths)
        return compare(store, uid, cid, paths, *rest)

    monkeypatch.setattr(shadow, '_compare', slow)
    try:
        response, results, _ = counted(lambda: phone.reply(headers=NEW_ID))
        # Answered while the comparison is still held, and nothing is counted yet.
        refused_unchanged(phone, response, before)
        assert not results and not shadow._slot.acquire(blocking=False)
    finally:
        _, results, _ = counted(lambda: (release.set(), settled()))
    # The upload's own files are gone by then; the comparison read its links, and they are removed too.
    assert results == {('full', 'rollover'): 1} and phone.rows == before
    assert files and not any(shadow.Path(path).parent.exists() for path in files)


def seen(action):
    before = counts(shadow.results, 'result', 'seen')
    action()
    after = counts(shadow.results, 'result', 'seen')
    return {key: value - before.get(key, 0) for key, value in after.items() if value != before.get(key, 0)}


def test_a_file_is_counted_first_once_and_a_failed_check_does_not_mark_it(phone, monkeypatch):
    offer = lambda: phone.post(headers=NEW_ID)
    with monkeypatch.context() as patch:
        patch.setattr(
            record_wal_packet_diff, 'verdict', lambda *a, **kw: record_wal_packet_diff.PacketDiff('timed_out')
        )
        assert seen(offer) == {('timed_out', 'first'): 1}
        assert seen(offer) == {('timed_out', 'repeat'): 1}
    assert seen(offer) == {('full', 'first'): 1}
    # Days later the 6-hour marker is gone and the phone offers the file again, now with a third id.
    for key in [key for key in phone.memo if 'record_coverage_wait' in key]:
        del phone.memo[key]
    assert seen(lambda: phone.post(headers={'X-Device-Id-Hash': '11223344'})) == {('full', 'repeat'): 1}
    # No readable id reaches Redis, and without Redis the file is counted as neither.
    assert not any(name in key for key in phone.memo for name in (UID, CID, ORIGIN))
    phone.memo.clear()
    monkeypatch.setattr(shadow, 'cached_coverage_wait', lambda _: False)
    monkeypatch.setattr(sync_record_wait_cache, '_marker_client', lambda: 1 / 0)
    assert seen(offer) == {('full', '-'): 1}


def test_a_comparison_over_its_limits_does_not_mark_the_file(phone, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(
            record_wal_packet_diff, 'verdict', lambda *a, **kw: record_wal_packet_diff.PacketDiff('over_limit')
        )
        assert seen(lambda: phone.post(headers=NEW_ID)) == {('over_limit', 'first'): 1}
    monkeypatch.setattr(shadow, 'cached_coverage_wait', lambda _: False)
    assert seen(lambda: phone.post(headers=NEW_ID)) == {('full', 'first'): 1}


def test_a_skipped_check_does_not_mark_the_file(phone, monkeypatch):
    binding = phone.rows.pop(session(ORIGIN))
    assert seen(lambda: phone.post(headers=NEW_ID)) == {('skip_origin', 'first'): 1}
    phone.rows[session(ORIGIN)] = binding
    monkeypatch.setattr(shadow, 'cached_coverage_wait', lambda _: False)
    assert seen(lambda: phone.post(headers=NEW_ID)) == {('full', 'first'): 1}


def test_an_upload_with_several_files_is_counted_apart_and_marks_no_file(phone):
    marked = lambda: [key for key in phone.memo if 'device_shadow_file' in key]
    assert shadow._seen('bundle-id', ['a', 'b'], 'full', None) == 'bundle' and not marked()
    assert [shadow._seen('file-id', ['a'], 'full', None) for _ in range(2)] == ['first', 'repeat'] and marked()


def test_an_upload_with_too_many_files_is_not_linked(phone, monkeypatch):
    before = deepcopy(phone.rows)
    monkeypatch.setattr(shadow, 'MAX_FILES', 0)
    monkeypatch.setattr(shadow, 'submit_with_context', lambda *_: pytest.fail('compared'))
    response, results, _ = counted(lambda: phone.post(headers=NEW_ID))
    refused_unchanged(phone, response, before)
    assert results == {('over_limit', '-'): 1}


def test_an_answer_with_a_failed_playback_check_does_not_mark_the_file(phone, listed, monkeypatch):
    listed(0, 0.24)
    with monkeypatch.context() as patch:
        patch.setattr(shadow.storage, 'list_audio_chunks', lambda *_, **__: 1 / 0)
        assert seen(lambda: phone.post(headers=NEW_ID)) == {('full', 'first'): 1}
    monkeypatch.setattr(shadow, 'cached_coverage_wait', lambda _: False)
    assert seen(lambda: phone.post(headers=NEW_ID)) == {('full', 'first'): 1}


def test_only_an_expired_upload_whose_device_alone_differs_is_compared(phone, monkeypatch):
    def unexpected(**_):
        pytest.fail('not a changed device')

    monkeypatch.setattr(shadow, 'launch', unexpected)
    assert phone.post().status_code == 409  # A session mismatch no longer replays an earlier upload.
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


def described(action):
    before = counts(shadow.details, 'result', 'overlap', 'order', 'playback')
    response = action()
    after = counts(shadow.details, 'result', 'overlap', 'order', 'playback')
    return response, [key for key, value in after.items() if value != before.get(key, 0)]


def store_live(phone, entries):
    """Replace the live pack with one whose frame times the test chooses."""
    bucket = phone.pack.bucket
    bucket.blobs.clear()
    bucket._gen = phone.pack.generation - 1  # The record's job names this exact object and generation.
    pack = _add_custom_opus_pack(bucket, UID, CID, 'pack', entries)
    assert (pack.name, pack.generation) == (phone.pack.name, phone.pack.generation)


def start_of(phone):
    return float(phone.name.rsplit('_', 1)[1].removesuffix('.bin'))


@pytest.fixture
def listed(phone, monkeypatch):
    """List ``[start, end)`` of the pack for playback; ``stored`` False: the piece itself is gone."""
    pieces = []
    monkeypatch.setattr(shadow.storage, 'list_audio_chunks', lambda *_, **__: pieces)

    def put(first, last, stored=True):
        start, end = start_of(phone) + first, start_of(phone) + last
        phone.rows[ROW_PATH]['audio_files'] = [
            dict(id='a', chunk_timestamps=[start], chunk_spans=[dict(start=start, end=end)])
        ]
        if stored:
            span = dict(start=start, samples=round((last - first) * 16000), sample_rate=16000)
            pieces.append(dict(timestamp=start, span=span))

    return put


def test_an_empty_frame_stamped_on_arrival_does_not_hide_held_audio(phone, listed):
    """A packet the server could not decode has no samples and an arrival time inside the audio before it."""
    start = start_of(phone)
    entries = [(payload, 320, start + i * 0.02) for i, payload in enumerate(phone.payloads)]
    entries.insert(6, (b'\xf8\xff', 0, start + 0.05))
    store_live(phone, entries)
    listed(0, 0.24)
    before = deepcopy(phone.rows)
    (response, results, _), detail = described(lambda: counted(lambda: phone.post(headers=NEW_ID)))
    refused_unchanged(phone, response, before)
    assert results == {('full', 'rollover'): 1}
    assert detail == [('full', 'empty', 'exact', 'listed')]


def test_overlapping_audio_never_matches_across_the_break(phone):
    start = start_of(phone)
    # From packet 6 on, every live time is 10 ms early.
    store_live(phone, [(p, 320, start + i * 0.02 - (0.01 if i >= 6 else 0)) for i, p in enumerate(phone.payloads)])
    before = deepcopy(phone.rows)
    (response, results, _), detail = described(lambda: counted(lambda: phone.post(headers=NEW_ID)))
    refused_unchanged(phone, response, before)
    assert results in ({('partial', 'rollover'): 1}, {('none', 'rollover'): 1})
    assert [row[:2] for row in detail] in ([('partial', 'audio')], [('none', 'audio')])


@pytest.mark.parametrize(
    'spans, stored, playback',
    [
        ((0, 0.24), True, 'listed'),
        ((0, 0.24), False, 'gone'),
        ((0, 0.1), True, 'missing'),
        ((0.1, 0.24), True, 'missing'),
        (None, False, 'unknown'),
    ],
)
def test_held_audio_the_person_cannot_play_is_counted_apart(phone, listed, spans, stored, playback):
    if spans:
        listed(*spans, stored=stored)
    _, detail = described(lambda: phone.post(headers=NEW_ID))
    assert detail == [('full', 'none', 'exact', playback)]


def _paused(phone, listed, sent=slice(1, 11), extra=()):
    """The live times show a three-second pause after packet 5. Returns the detail of one upload."""
    start = start_of(phone)
    entries = [(p, 320, start + i * 0.02 + (3 if i > 5 else 0)) for i, p in enumerate(phone.payloads)]
    for index, payload in extra:
        entries.insert(index, (payload, 320, start + 1))
    store_live(phone, entries)
    listed(0, 3.24)
    (response, results, _), detail = described(
        lambda: counted(lambda: phone.post(_make_opus_pack_bytes(phone.payloads[sent]), headers=NEW_ID))
    )
    assert response.status_code == 409 and ('full', 'rollover') not in results
    return detail


def test_a_file_recorded_across_a_pause_is_counted_apart(phone, listed):
    assert [row[1:] for row in _paused(phone, listed)] == [('none', 'paused', 'listed')]


def test_a_live_packet_inside_the_pause_that_the_phone_lacks_is_counted_apart(phone, listed):
    detail = _paused(phone, listed, extra=[(6, b'\xf8\xfe')])
    assert [row[2:] for row in detail] == [('server_extra', '-')]


@pytest.mark.parametrize('stored_empty, order', [(False, 'phone_extra'), (True, 'undecoded')])
def test_phone_packets_inside_the_stored_hole_are_never_held(phone, listed, stored_empty, order):
    """The phone kept two packets from the pause. This is the audio only the phone may have."""
    start, lost = start_of(phone), [b'\xf8\xe1', b'\xf8\xe2']
    entries = [(p, 320, start + i * 0.02 + (3 if i > 5 else 0)) for i, p in enumerate(phone.payloads)]
    if stored_empty:
        entries[6:6] = [(payload, 0, start + 0.12) for payload in lost]
    store_live(phone, entries)
    listed(0, 3.24)
    sent = phone.payloads[1:6] + lost + phone.payloads[6:11]
    (response, results, _), detail = described(
        lambda: counted(lambda: phone.post(_make_opus_pack_bytes(sent), headers=NEW_ID))
    )
    assert response.status_code == 409 and ('full', 'rollover') not in results
    assert [row[2:] for row in detail] == [(order, '-')]


def test_audio_the_record_did_not_admit_is_not_held_across_a_pause(phone, listed):
    for sent in (slice(0, 10), slice(2, 12)):
        phone.memo.clear()
        assert [row[2:] for row in _paused(phone, listed, sent)] in ([('-', '-')], [])


def test_packets_split_between_two_recordings_are_never_held(phone, listed):
    """The first half is under this recording and the rest under its neighbour."""
    start = start_of(phone)
    entries = [(payload, 320, start + i * 0.02) for i, payload in enumerate(phone.payloads)]
    store_live(phone, entries[:6])
    _add_custom_opus_pack(phone.pack.bucket, UID, 'neighbour', 'pack', entries[6:])
    listed(0, 0.24)
    (response, results, _), detail = described(lambda: counted(lambda: phone.post(headers=NEW_ID)))
    assert response.status_code == 409 and ('full', 'rollover') not in results
    assert [row[2:] for row in detail] == [('phone_extra', '-')]


@pytest.mark.parametrize(
    'sent',
    [lambda p: p[1:6] + [p[5]] + p[6:11], lambda p: p[1:6] + [b'\x00'] + p[6:11]],
    ids=['repeated', 'unreadable'],
)
def test_a_repeated_or_unreadable_phone_packet_across_a_pause_is_never_held(phone, listed, sent):
    start = start_of(phone)
    store_live(phone, [(p, 320, start + i * 0.02 + (3 if i > 5 else 0)) for i, p in enumerate(phone.payloads)])
    listed(0, 3.24)
    (response, results, _), detail = described(
        lambda: counted(lambda: phone.post(_make_opus_pack_bytes(sent(phone.payloads)), headers=NEW_ID))
    )
    assert response.status_code == 409 and ('full', 'rollover') not in results
    assert not any(row[2] in ('exact', 'paused') for row in detail)


def test_a_failed_playback_check_is_an_error_not_an_answer(phone, listed, monkeypatch):
    listed(0, 0.24)
    monkeypatch.setattr(shadow.storage, 'list_audio_chunks', lambda *_, **__: 1 / 0)
    _, detail = described(lambda: phone.post(headers=NEW_ID))
    assert detail == [('full', 'none', 'exact', 'error')]


def test_a_live_packet_the_phone_lacks_is_not_exact_order(phone, listed):
    start = start_of(phone)
    entries = [(payload, 320, start + i * 0.02) for i, payload in enumerate(phone.payloads)]
    entries.insert(6, (b'\xf8\xfe', 320, start + 0.12))
    store_live(phone, entries)
    listed(0, 0.24)
    _, detail = described(lambda: phone.post(headers=NEW_ID))
    assert not any(row[0] == 'full' and row[2] == 'exact' for row in detail)


def _silence(count):
    return [b'\xf8\xff\xfe'] * count


NEAR_MISSES = {
    'shifted one packet later': lambda p: p[2:12],
    'shifted one packet earlier': lambda p: p[0:10],
    'one packet missing': lambda p: p[1:5] + p[6:11],
    'one packet more': lambda p: p[1:6] + [b'\xf8\xf0'] + p[6:11],
    'one packet changed': lambda p: p[1:6] + [b'\xf8\xf0'] + p[7:11],
    'two packets swapped': lambda p: p[1:5] + [p[6], p[5]] + p[7:11],
    'a repeated stretch': lambda p: p[1:6] + p[1:6],
    'silence': lambda p: _silence(10),
}


@pytest.mark.parametrize('build', NEAR_MISSES.values(), ids=NEAR_MISSES)
def test_a_near_miss_is_never_called_held(phone, build):
    before = deepcopy(phone.rows)
    (response, results, _), detail = described(
        lambda: counted(lambda: phone.post(_make_opus_pack_bytes(build(phone.payloads)), headers=NEW_ID))
    )
    refused_unchanged(phone, response, before)
    assert sum(results.values()) == 1 and ('full', 'rollover') not in results
    assert not any(row[2] in ('exact', 'paused') for row in detail)


def test_silence_and_repeats_in_the_live_audio_are_never_called_held(phone):
    start = start_of(phone)
    # Silence looks the same everywhere, and packets 1..4 of the second pack are stored twice.
    for payloads, sent in ((_silence(12), slice(1, 11)), (phone.payloads[:6] * 2, slice(1, 5))):
        store_live(phone, [(payload, 320, start + i * 0.02) for i, payload in enumerate(payloads)])
        phone.memo.clear()
        _, results, _ = counted(lambda: phone.post(_make_opus_pack_bytes(payloads[sent]), headers=NEW_ID))
        assert results == {('none', 'rollover'): 1}


def test_a_file_cut_inside_a_packet_is_never_called_held(phone):
    _, results, _ = counted(lambda: phone.post(_make_opus_pack_bytes(phone.payloads[1:11])[:-1], headers=NEW_ID))
    assert ('full', 'rollover') not in results
