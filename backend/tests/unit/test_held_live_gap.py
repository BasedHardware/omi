"""A refused held file whose conversation the live lane owns: counted, and admitted alone when nobody has its words.

The release tests run the real worker, store transactions, recovery claim, intake decision and decoder; storage, the
engine pin and the Go hand-off are synthetic.
"""

from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import wave

import pytest
from fastapi.responses import JSONResponse

from config import conversations_v3
from config.capture_retention import RETAINED_AT
from config.policy.kill_switches import kill_switch
from config.rollout_cohorts import RolloutCohortUnavailable
from database import held_live_target, missing_target_placement_reads, processing_backlog as store
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_processing_backlog_reservation import (  # noqa: F401
    GO_HANDLE,
    HOUR,
    MINUTE,
    NOW,
    UID,
    intake_wait_release,
    reservation,
    worker_reservation,
)
from utils.batch_pipeline import cap_hold_admission, go_session_intake, held_live_gap as gap, intake
from utils.batch_pipeline.audio import RATE
from utils.conversations.v3 import triggers
from utils.observability import held_content
from utils.observability.reasons import HeldLiveGapOutcome as Verdict

START = NOW - 50 * HOUR
SECONDS = 100


def target(spans=(), **fields):
    row = {
        'record_lane_owner': 'batch_live_v1',
        'status': 'completed',
        'finished_at': datetime.fromtimestamp(NOW - 40 * HOUR, timezone.utc),
        'record_audio_closed': True,
        'audio_files': [{'chunk_spans': [{'start': START + low, 'end': START + high} for low, high in spans]}],
    }
    return {**row, **fields}


FAR = ((-500, -400),)


def verdict(row, **kwargs):
    return gap.judge(row, START, START + SECONDS, now=NOW, **kwargs).verdict


@pytest.mark.parametrize(
    'spans, expected',
    (
        (FAR, Verdict.MISSING),
        (((0, 10),), Verdict.MISSING),
        (((0, 19),), Verdict.PARTLY),  # 20 seconds with the margin
        (((0, 50),), Verdict.PARTLY),
        (((0, 78),), Verdict.PARTLY),
        (((0, 40), (41, 90)), Verdict.COVERED),
        (((-10, 200),), Verdict.COVERED),
    ),
)
def test_only_a_file_the_lane_lacks_is_missing(spans, expected):
    assert verdict(target(spans)) is expected


@pytest.mark.parametrize(
    'fields, expected',
    (
        ({'status': 'in_progress'}, Verdict.NOT_CLOSED),
        ({'status': 'processing'}, Verdict.NOT_CLOSED),
        ({'record_audio_closed': False}, Verdict.NOT_CLOSED),
        ({'record_upload_sessions': {'pod': True}}, Verdict.NOT_CLOSED),
        ({'finished_at': datetime.fromtimestamp(NOW - 10 * MINUTE, timezone.utc)}, Verdict.NOT_CLOSED),
        ({'finished_at': None}, Verdict.NOT_CLOSED),
        ({'deleted': True}, Verdict.GONE),
        ({'deleted': True, 'status': 'in_progress'}, Verdict.GONE),
        ({'sync_merged_into': 'other'}, Verdict.GONE),
        ({'is_locked': True}, Verdict.ON_HOLD),
        ({'processing_deferred': True}, Verdict.ON_HOLD),
        ({'sync_processing_hold': {'reason': 'x'}}, Verdict.ON_HOLD),
        ({RETAINED_AT: None}, Verdict.ON_HOLD),
        ({'pre_pairing_quarantined': True}, Verdict.ON_HOLD),
        # One conversation cut from the recording was deleted. The recording itself stays for the others.
        ({'deleted_spans': [{'conversation_id': 'card'}]}, Verdict.GONE),
        ({'send_blocked_spans': [{'conversation_id': 'card'}]}, Verdict.GONE),
        ({'v3_audio_purge_pending': True}, Verdict.GONE),
        ({'v3_audio_erased': True}, Verdict.GONE),
        ({'record_wal_handoff_present': True}, Verdict.UNPROVEN),
        ({'discarded': True}, Verdict.UNPROVEN),
        ({'record_audio_partial': {'version': 1}}, Verdict.UNPROVEN),
        ({'record_upload_failed': True}, Verdict.UNPROVEN),
        ({'record_lane_owner': 'batch_sync_v1'}, Verdict.UNPROVEN),
        ({'audio_files': []}, Verdict.UNPROVEN),
        ({'audio_files': [{'chunk_timestamps': [START - 500]}]}, Verdict.UNPROVEN),
        ({'audio_files': [{'chunk_spans': [{'start': START, 'end': 'x'}]}]}, Verdict.UNPROVEN),
    ),
)
def test_a_recording_that_is_open_deleted_on_hold_or_unclear_never_qualifies(fields, expected):
    assert verdict(target(FAR, **fields)) is expected
    assert verdict(None) is Verdict.GONE
    assert verdict(target(FAR), legal_hold=True) is Verdict.ON_HOLD


def path(conversation_id):
    return ('users', UID, 'conversations', conversation_id)


def test_a_deletion_marker_counts_as_gone_although_the_row_still_exists(monkeypatch):
    client = StrictFirestore({path('conversation'): target(FAR)})
    marked = Mock(return_value=True)
    monkeypatch.setattr(held_live_target.conversation_tombstones, 'is_deleted', marked)
    assert held_live_target.read(UID, 'conversation', firestore_client=client) is None
    marked.return_value = False
    assert held_live_target.read(UID, 'conversation', firestore_client=client)['status'] == 'completed'


def test_only_an_active_legal_hold_counts(monkeypatch):
    for hold, expected in ((None, False), ({'active': False}, False), ({'active': True}, True)):
        monkeypatch.setattr(held_live_target.legal_holds, 'read_legal_hold', lambda uid: hold)
        assert held_live_target.on_legal_hold(UID) is expected


def write_wav(path, seconds=SECONDS):
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        audio.writeframes(b''.join(second.to_bytes(2, 'little') * RATE for second in range(1, seconds + 1)))


def seconds_in(units):
    """The file writes its own second number into every sample, so the kept audio names itself."""
    found = []
    for unit in units:
        pcm = unit.wav[44:]
        found += [int.from_bytes(pcm[2 * i : 2 * i + 2], 'little') for i in range(0, len(pcm) // 2, RATE)]
    return found


@pytest.mark.parametrize('offset', (0.0, 7.5))
def test_minutes_the_lane_has_are_cut_out_with_the_right_times(tmp_path, offset):
    write_wav(tmp_path / 'held.wav')
    meta = {'early_capture_offset': offset}
    decoder = gap_decoder(tmp_path / 'held.wav', START + offset, meta)
    windows = gap.judge(target(((9, 19),)), START, START + SECONDS, now=NOW).windows
    assert windows == ((START, START + 8), (START + 20, START + 100))
    units = list(gap.only_missing(decoder, windows)(30))
    assert seconds_in(units) == [*range(1, 9), *range(21, 101)]
    stored = [(u.capture_at if u.stored_capture_at is None else u.stored_capture_at) - START for u in units]
    assert stored == [0, 20, 30, 60, 90] and [u.capture_at - START - offset for u in units] == stored
    assert [u.duration_seconds for u in units] == [8, 10, 30, 30, 10]


def gap_decoder(path, capture_at, meta):
    from utils.batch_pipeline.held_coverage import HeldDecoder

    return HeldDecoder(UID, str(path), capture_at, meta, legacy=cap_hold_admission.wav_units)


@pytest.fixture
def release(intake_wait_release, monkeypatch):  # noqa: F811
    """``newest`` belongs to a closed live conversation without its minutes; ``live`` is an ordinary held file."""
    r = intake_wait_release
    r.live_owned.add('newest')
    r.pins['engine'] = 'go'
    hold = gap_hold()
    monkeypatch.setattr(hold, 'read_audio', lambda uid, row, path: write_wav(path))
    monkeypatch.setattr(
        hold,
        'metadata',
        lambda uid, row: dict(
            dict(
                origin='live',
                source='omi',
                timestamp=START,
                target_conversation_id=row['name'],
                client_device_id='phone',
            ),
            **r.meta.get(row['name'], {}),
        ),
    )
    # The real reads, so a field missing from the list is missing here too.
    r.target = r.h.client.rows[path('newest')] = target(FAR)
    monkeypatch.setattr(held_live_target, 'get_firestore_client', lambda: r.h.client)
    r.deleted = set()
    monkeypatch.setattr(held_live_target.conversation_tombstones, 'is_deleted', lambda uid, cid: cid in r.deleted)
    r.legal = {'active': False}
    monkeypatch.setattr(held_live_target.legal_holds, 'read_legal_hold', lambda uid: r.legal)
    r.meta = {'live': dict(timestamp=START + 10 * HOUR)}

    def holds_between(uid, start, end):
        rows = {path[-1]: row for path, row in r.h.client.rows.items() if path[:-1] == path_of_holds}
        times = {name: int(hold.metadata(uid, row)['timestamp']) for name, row in rows.items()}
        return {
            name: dict(row, started_at=times[name], seconds=SECONDS)
            for name, row in rows.items()
            if start - held_live_target.LONGEST_HOLD_SECONDS <= times[name] <= end
        }

    def rows_touching(client, uid, start, end):
        rows = {key[-1]: row for key, row in client.rows.items() if key[:-1] == path('x')[:-1] and 'started_at' in row}
        return [
            {'id': name, **{field: row[field] for field in missing_target_placement_reads.ROW_FIELDS if field in row}}
            for name, row in rows.items()
            if row['finished_at'] >= start and row['started_at'] <= end
        ]

    path_of_holds = ('users', UID, 'stt_cap_holds')
    monkeypatch.setattr(held_live_target, 'holds_between', holds_between)
    monkeypatch.setattr(missing_target_placement_reads, 'rows_touching', rows_touching)
    r.receipt = {'found': False}
    newest = cap_hold_admission.held_content_id(UID, 'newest')
    monkeypatch.setattr(
        gap.go_backfill, 'receipt', lambda uid, content_id: r.receipt if content_id == newest else {'found': False}
    )
    r.builder = Mock(return_value=True)
    r.admits_new = triggers.admits_new
    monkeypatch.setattr(triggers, 'admits_new', r.builder)
    r.holdout = Mock(return_value=False)
    monkeypatch.setattr(conversations_v3, 'in_rollout_cohort', r.holdout)
    r.uploads, r.answer = [], {}
    r.while_prepared = lambda: None
    monkeypatch.setattr(intake.go_backfill.Backfill, 'enabled', lambda self, uid: self.pinned_hold)
    real = intake.admit_session_upload

    async def admit(uid, *args, **kwargs):
        if kwargs['record_owned']:
            return await real(uid, *args, **kwargs)
        seed = next(a for a in args if hasattr(a, 'capture_source_conversation_id'))
        decode = next(a for a in args if callable(a))
        seconds = seconds_in(decode(3600))
        r.while_prepared()
        still_allowed = kwargs['backfill'].still_allowed
        if still_allowed and not still_allowed():
            return intake.sync_unavailable_response('go_submit_not_sent')
        r.uploads.append(
            SimpleNamespace(
                conversation=seed.conversation_id,
                source=seed.capture_source_conversation_id,
                content=kwargs['content_id'],
                accepted_at=kwargs['backfill'].accepted_at,
                seconds=seconds,
                args=args,
                v3_required=kwargs['v3_required'],
            )
        )
        return r.answer.get('response') or JSONResponse(status_code=202, content={'job_id': HANDLE})

    monkeypatch.setattr(intake, 'admit_session_upload', admit)
    return r


HANDLE = GO_HANDLE


def gap_hold():
    from utils.sync import cap_hold

    return cap_hold


def counted():
    return {
        o.value: held_content.LIVE_GAP_FILES.labels(outcome=o.value)._value.get()
        for o in Verdict
        if held_content.LIVE_GAP_FILES.labels(outcome=o.value)._value.get()
    }


@pytest.fixture(autouse=True)
def fresh_counts():
    for outcome in Verdict:
        held_content.LIVE_GAP_FILES.labels(outcome=outcome.value)._value.set(0)
        for part in ('all', 'lost'):
            held_content.LIVE_GAP_SECONDS.labels(outcome=outcome.value, part=part)._value.set(0)


def lost(outcome):
    return held_content.LIVE_GAP_SECONDS.labels(outcome=outcome, part='lost')._value.get()


@pytest.mark.parametrize(
    'change, outcome, seconds',
    (
        ({}, 'missing', 100),
        (dict(audio_files=target(((0, 49),))['audio_files']), 'partly', 50),
        (dict(audio_files=target(((0, 99),))['audio_files']), 'covered', 0),
        (dict(status='in_progress'), 'not_closed', 0),
        (dict(deleted=True), 'gone', 0),
        (dict(is_locked=True), 'on_hold', 0),
        (dict(audio_files=[]), 'unproven', 0),
    ),
)
async def test_switched_off_every_file_is_only_counted(release, monkeypatch, change, outcome, seconds):
    monkeypatch.setenv('HELD_LIVE_GAP_ADMIT', 'off')
    release.target.update(change)
    await release.sweep(10 * MINUTE)
    assert counted() == {outcome: 1} and lost(outcome) == seconds
    assert held_content.LIVE_GAP_SECONDS.labels(outcome=outcome, part='all')._value.get() == SECONDS
    # Passed over, hours given back, audio held, the next file taken in.
    assert (
        [u.conversation for u in release.uploads] == ['live']
        and release.newest['state'] == 'held'
        and release.choice['remaining'] == 18.0
    )


async def test_a_missing_file_becomes_its_own_recording_and_is_paid_once(release):
    release.target.update(target(((0, 10),)))
    release.newest['created_at'] = START
    before = held_content.LIVE_GAP_ADMITTED._value.get()
    await release.sweep(10 * MINUTE)
    alone, ordinary = release.uploads
    assert (alone.conversation, alone.source) == (None, 'newest') and 'phone' not in alone.args
    assert gap.device_name('newest') in alone.args and alone.v3_required
    assert (ordinary.conversation, ordinary.source) == ('live', None) and 'phone' in ordinary.args
    assert not ordinary.v3_required
    assert alone.content == cap_hold_admission.held_content_id(UID, 'newest')
    assert alone.accepted_at == START  # what keeps a late card quiet
    assert alone.seconds == [*range(12, 101)]  # the live lane's own ten seconds and the margin are left out
    assert release.newest['state'] == 'batch_admitted' and release.newest['batch_job_id'] == HANDLE
    # 3 units for this file and 2 for the next, each taken once.
    assert release.choice['remaining'] == 15.0 and release.choice['release_day_units'] == 6.0
    assert counted() == {'missing': 1} and held_content.LIVE_GAP_ADMITTED._value.get() == before + 1


@pytest.mark.parametrize(
    'change, outcome',
    (
        (dict(status='in_progress'), 'not_closed'),
        (dict(deleted=True), 'gone'),
        (dict(is_locked=True), 'on_hold'),
        (dict(processing_deferred=True), 'on_hold'),
        (dict(sync_processing_hold={'reason': 'x'}), 'on_hold'),
        (dict(pre_pairing_quarantined=True), 'on_hold'),
        ({RETAINED_AT: None}, 'on_hold'),
        (dict(deleted_spans=[{'conversation_id': 'card'}]), 'gone'),
        (dict(send_blocked_spans=[{'conversation_id': 'card'}]), 'gone'),
        (dict(v3_audio_purge_pending=True), 'gone'),
        (dict(v3_audio_erased=True), 'gone'),
        (dict(sync_merged_into='other'), 'gone'),
        (dict(discarded=True), 'unproven'),
        (dict(record_audio_partial={'version': 1}), 'unproven'),
        (dict(record_upload_failed=True), 'unproven'),
        (dict(record_wal_handoff_present=True), 'unproven'),
        (dict(record_upload_sessions={'pod': True}), 'not_closed'),
        (dict(audio_files=target(((0, 50),))['audio_files']), 'partly'),
        (dict(audio_files=target(((0, 99),))['audio_files']), 'covered'),
        (dict(audio_files=[]), 'unproven'),
    ),
)
async def test_every_other_file_is_still_passed_over(release, change, outcome):
    release.target.update(change)
    await release.sweep(10 * MINUTE)
    assert counted() == {outcome: 1} and [u.conversation for u in release.uploads] == ['live']
    assert release.newest['state'] == 'held' and release.choice['remaining'] == 18.0


@pytest.mark.parametrize('answer', (dict(return_value=False), dict(side_effect=OSError('synthetic'))))
async def test_a_file_waits_unless_its_owner_is_surely_on_the_new_builder(release, answer):
    release.builder.configure_mock(**answer)
    await release.sweep(10 * MINUTE)
    release.builder.assert_called_once_with(UID, {'source': 'omi'})
    assert counted() == {'missing': 1} and [u.conversation for u in release.uploads] == ['live']
    assert release.newest['state'] == 'held' and release.choice['remaining'] == 18.0


async def test_an_account_on_legal_hold_is_left_alone(release):
    release.legal['active'] = True
    await release.sweep(10 * MINUTE)
    assert counted() == {'on_hold': 1} and release.newest['state'] == 'held'


async def test_a_failed_read_changes_nothing(release, monkeypatch):
    monkeypatch.setattr(held_live_target, 'read', Mock(side_effect=OSError('synthetic')))
    await release.sweep(10 * MINUTE)
    assert counted() == {'unproven': 1} and [u.conversation for u in release.uploads] == ['live']
    assert release.newest['state'] == 'held' and release.choice['remaining'] == 18.0


@pytest.mark.parametrize('switch', ('on', 'off'))
async def test_a_lost_answer_is_found_again_and_the_file_is_not_sent_twice(release, monkeypatch, switch):
    release.answer['response'] = JSONResponse(status_code=503, content={'code': 'lost'})
    await release.sweep()
    assert len(release.uploads) == 1 and release.newest['state'] == 'held'
    assert release.choice['reserved']['id'] == 'newest' and release.choice['remaining'] == 17.0
    # Go did take it. Meanwhile the conversation changed, which must not matter any more.
    release.answer.clear()
    release.receipt = {'found': True, 'job_id': HANDLE, 'segments': 1}
    monkeypatch.setenv('HELD_LIVE_GAP_ADMIT', switch)
    release.target.update(status='in_progress')
    await release.sweep(10 * MINUTE)
    assert [u.conversation for u in release.uploads] == [None, 'live']
    assert release.newest['state'] == 'batch_admitted' and release.choice['remaining'] == 15.0


async def test_a_conversation_deleted_just_before_the_hand_over_is_refused(release, monkeypatch):
    authorize = intake.batch_artifact_authorize

    def deleted(backend, seed, *, snapshots):
        if seed.capture_source_conversation_id == 'newest':
            raise intake.BatchPrivacyBlocked('conversation_deleted')
        return authorize(backend, seed, snapshots=snapshots)

    monkeypatch.setattr(intake, 'batch_artifact_authorize', deleted)
    await release.sweep(10 * MINUTE)
    assert [u.conversation for u in release.uploads] == ['live']
    assert release.newest['state'] == 'held' and release.choice['remaining'] == 18.0


@pytest.mark.parametrize(
    'change',
    (
        lambda r: r.deleted.add('newest'),
        lambda r: r.target.update(deleted=True),
        lambda r: r.target.update(send_blocked_spans=[{'conversation_id': 'card'}]),
        lambda r: r.target.update(is_locked=True),
        lambda r: r.legal.update(active=True),
        lambda r: r.target.update(target(((0, 100),))),
        lambda r: r.target.update(target(((0, 10),))),  # still mostly missing, but the audio was cut for less
    ),
)
async def test_what_changes_while_the_audio_is_prepared_still_counts(release, change):
    release.while_prepared = lambda: change(release)
    await release.sweep()
    assert release.uploads == [] and release.newest['state'] == 'held'
    assert held_live_target.TAKEN not in release.target


async def test_after_a_deletion_in_between_the_release_passes_the_file_over(release):
    release.while_prepared = lambda: release.deleted.add('newest')
    await release.sweep(10 * MINUTE)
    assert [u.conversation for u in release.uploads] == ['live'] and release.newest['state'] == 'held'
    assert release.choice['remaining'] == 18.0


async def test_a_second_copy_of_the_same_minutes_is_passed_over(release):
    """The server held the live sound itself, and the phone uploaded the same minutes."""
    release.live_owned.add('live')
    release.meta['live'] = dict(timestamp=START + 0.4, target_conversation_id='newest')
    await release.sweep(10 * MINUTE)
    assert [u.content for u in release.uploads] == [cap_hold_admission.held_content_id(UID, 'newest')]
    assert release.older['state'] == 'held' and release.choice['remaining'] == 17.0
    assert counted() == {'missing': 1, 'covered': 1}


@pytest.mark.parametrize(
    'second', (dict(timestamp=START + SECONDS), dict(timestamp=START, channel=1)), ids=('next minutes', 'other channel')
)
async def test_other_sound_of_the_same_recording_comes_in_whole(release, second):
    release.live_owned.add('live')
    release.meta.update(newest=dict(channel=0), live=dict(target_conversation_id='newest', **second))
    await release.sweep(10 * MINUTE)
    assert [u.source for u in release.uploads] == ['newest', 'newest']
    assert [u.seconds for u in release.uploads] == [[*range(1, 101)]] * 2
    assert len(release.target[held_live_target.TAKEN]) == 2


async def test_a_file_is_not_its_own_second_copy(release):
    release.answer['response'] = JSONResponse(status_code=503, content={'code': 'lost'})
    await release.sweep()
    assert release.newest['state'] == 'held' and len(release.target[held_live_target.TAKEN]) == 1
    release.answer.clear()
    await release.sweep(10 * MINUTE)
    assert release.newest['state'] == 'batch_admitted' and len(release.target[held_live_target.TAKEN]) == 1


async def test_the_offset_of_the_first_minutes_is_taken_off_before_comparing(release):
    release.meta['newest'] = dict(early_capture_offset=50.0, timestamp=START + 50)
    release.target.update(target(((0, 10),)))
    await release.sweep(10 * MINUTE)
    assert release.uploads[0].seconds == [*range(12, 101)]


@pytest.mark.parametrize('allowed', (True, False))
def test_the_last_question_is_asked_right_before_the_request(monkeypatch, allowed):
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda uid, **_: True)
    monkeypatch.setattr(gap.go_backfill.Backfill, 'enabled', lambda self, uid: True)
    upload = Mock()
    backfill = gap.go_backfill.Backfill('a' * 64, still_allowed=lambda: allowed)
    go_session_intake._submit_admitted(UID, upload, 1, 'backfill', {'backfill': backfill})
    assert upload.submit.called is allowed


async def test_a_file_other_lanes_already_have_is_passed_over_and_not_retried(release, monkeypatch):
    real = intake.admit_session_upload

    async def admit(uid, *args, **kwargs):
        answer = await real(uid, *args, **kwargs)
        return (
            JSONResponse(status_code=200, content={}) if release.uploads[-1:] and release.uploads[-1].source else answer
        )

    monkeypatch.setattr(intake, 'admit_session_upload', admit)
    await release.sweep(10 * MINUTE)
    assert release.newest['state'] == 'held' and release.older['state'] == 'batch_admitted'
    assert release.choice['remaining'] == 18.0


async def test_off_go_the_file_is_counted_and_never_admitted(release):
    release.pins['engine'] = 'python'
    release.unsure['on'] = True
    await release.sweep(MINUTE)
    assert counted() == {'missing': 1} and release.uploads == [] and release.newest['state'] == 'held'
    assert None not in release.asked  # nor offered to intake a second time


async def test_a_passed_over_file_is_asked_again_after_the_next_choice(release, monkeypatch):
    monkeypatch.setenv('HELD_LIVE_GAP_ADMIT', 'off')
    await release.sweep(10 * MINUTE)
    assert release.newest['state'] == 'held' and release.choice['state'] == 'waiting_choice'
    monkeypatch.delenv('HELD_LIVE_GAP_ADMIT')
    await release.sweep(24 * HOUR)
    assert release.newest['state'] == 'held'  # an ended release does not come back by itself
    store.start(UID, period=release.choice['period'], remaining=50.0, cutoff=NOW + 1, request_key='tap')
    await release.sweep(10 * MINUTE)
    choice = release.h.client.rows[store.summary_ref(UID).path]
    assert release.newest['state'] == 'batch_admitted' and choice['remaining'] == 47.0
    assert [u.source for u in release.uploads] == [None, 'newest']


def test_every_live_recording_has_its_own_device_name():
    """Go adds an upload to an open one nearby with the same device, and none counts as the same as none."""
    names = {gap.device_name(name) for name in ('one', 'two', None)}
    assert len(names) == 3 and all(name.startswith('held-') for name in names)


@pytest.mark.parametrize(
    'value, runs', ((None, True), ('on', True), ('true', True), ('off', False), (' OFF ', False), ('false', False))
)
def test_the_switch(value, runs):
    assert kill_switch('HELD_LIVE_GAP_ADMIT', flags={} if value is None else {'HELD_LIVE_GAP_ADMIT': value}) is runs


async def test_the_builder_is_asked_for_the_source_of_the_file(release):
    release.meta['newest'] = dict(source='phone')
    await release.sweep()
    release.builder.assert_called_once_with(UID, {'source': 'phone'})


@pytest.mark.parametrize('shift', (-0.4, 0.0, 0.4))
async def test_two_copies_under_two_live_conversations_both_wait(release, shift):
    release.live_owned.add('live')
    release.h.client.rows[path('live')] = target(FAR)
    release.meta['live'] = dict(timestamp=START + shift)
    await release.sweep(10 * MINUTE)
    assert counted() == {'copy': 2} and release.uploads == []
    assert release.newest['state'] == release.older['state'] == 'held' and release.choice['remaining'] == 20.0


async def test_a_copy_without_a_conversation_goes_alone_also_after_its_hold_is_erased(release):
    release.meta['live'] = dict(timestamp=START + 0.4, target_conversation_id=None)
    await release.sweep(10 * MINUTE)
    assert counted() == {'copy': 1} and [u.source for u in release.uploads] == [None]
    assert release.newest['state'] == 'held' and release.older['state'] == 'batch_admitted'
    # Go wrote it, the hold is gone, and the owner starts another release.
    [erased] = [key for key in release.h.client.rows if key[-2:] == ('stt_cap_holds', 'live')]
    del release.h.client.rows[erased]
    release.h.client.rows[path('go')] = recording(0.4, 100.4, client_device_id='phone')
    store.start(UID, period=release.choice['period'], remaining=50.0, cutoff=NOW + 1, request_key='tap')
    await release.sweep(10 * MINUTE)
    assert counted() == {'copy': 2} and len(release.uploads) == 1 and release.newest['state'] == 'held'


def recording(low, high, **fields):
    started, finished = (datetime.fromtimestamp(START + at, timezone.utc) for at in (low, high))
    return dict(started_at=started, finished_at=finished, source='omi', **fields)


@pytest.mark.parametrize(
    'other, sent',
    (
        (dict(client_device_id='tablet'), 2),
        (dict(source='phone'), 2),
        (dict(client_device_id=None), 1),
        (dict(client_device_id=gap.device_name('elsewhere')), 1),
    ),
    ids=('another device', 'another microphone', 'no device', 'a made-up device'),
)
async def test_sound_of_another_recorder_is_no_copy(release, other, sent):
    release.meta['live'] = dict(timestamp=START, target_conversation_id=None, **other)
    await release.sweep(10 * MINUTE)
    assert len(release.uploads) == sent and (release.newest['state'] == 'held') is (sent == 1)


@pytest.mark.parametrize(
    'row, waits',
    (
        (recording(-50, 150, client_device_id='phone'), True),
        (recording(-50, 150, client_device_id='phone', deleted=True), True),
        (recording(-50, 150), True),
        (recording(-50, 150, client_device_id=gap.device_name('elsewhere')), True),
        (recording(-50, 150, client_device_id='tablet'), False),
        (recording(-50, 1), False),
        (recording(-500, 500, client_device_id='phone', v3_derived=True), False),
        (recording(-50, 150, client_device_id=gap.device_name('newest')), False),
    ),
    ids=('same', 'deleted', 'unnamed', 'came in alone', 'other device', 'touches', 'built from it', 'own files'),
)
async def test_a_recording_of_the_same_minutes_keeps_the_file_waiting(release, row, waits):
    release.h.client.rows[path('other')] = row
    await release.sweep()
    assert (release.newest['state'] == 'held') is waits and counted() == {'copy' if waits else 'missing': 1}


@pytest.mark.parametrize('read', ('holds_between', 'recordings_between'))
async def test_more_audio_than_one_read_shows_keeps_the_file_waiting(release, monkeypatch, read):
    monkeypatch.setattr(held_live_target, read, lambda *args: None)
    await release.sweep(10 * MINUTE)
    assert counted() == {'copy': 1} and release.newest['state'] == 'held' and release.choice['remaining'] == 18.0


async def test_a_copy_that_arrives_while_the_audio_is_prepared_still_counts(release):
    release.while_prepared = lambda: release.h.client.rows.update({path('other'): recording(0, 100)})
    await release.sweep()
    assert release.uploads == [] and held_live_target.TAKEN not in release.target


def test_nothing_is_noted_while_the_account_is_being_deleted(release, tmp_path):
    write_wav(tmp_path / 'held.wav')
    file = gap.HeldFile(UID, 'newest', 'content', str(tmp_path / 'held.wav'), START)
    judged = gap._judge_file(file, release.target, SECONDS)
    release.h.client.rows['account_deletions', UID] = {'wipe_status': 'pending_deletion'}
    with pytest.raises(held_live_target.legal_holds.DestructiveOperationInProgress):
        gap.take(file, judged)
    assert held_live_target.TAKEN not in release.target


@pytest.mark.parametrize('start, copy', ((0.4, True), (-0.5, True), (1.0, False), (-1.0, False)))
def test_a_very_short_copy_is_a_copy_and_its_neighbours_are_not(monkeypatch, start, copy):
    row = dict(started_at=int(START + start), seconds=1.4)
    monkeypatch.setattr(held_live_target, 'holds_between', lambda *args: {'other': row})
    monkeypatch.setattr(held_live_target, 'recordings_between', lambda *args: [])
    monkeypatch.setattr(gap_hold(), 'metadata', lambda uid, row: dict(timestamp=START + start, source='omi'))
    file = gap.HeldFile(UID, 'newest', 'content', 'unused', START, source='omi', device='phone', hold_id='own')
    assert gap._has_copy(file, ((START, START + 1.4),)) is copy


UNKNOWN = RolloutCohortUnavailable('synthetic')


@pytest.mark.parametrize(
    'answers, sent',
    (
        ([False, False, False], True),
        ([True], False),
        ([UNKNOWN, UNKNOWN], False),
        ([UNKNOWN, True], False),
        ([False, False, True], False),
        ([False, False, UNKNOWN], True),  # a sure no a moment ago
    ),
    ids=('not held out', 'held out', 'unknown', 'unknown, then held out', 'held out in between', 'unknown in between'),
)
async def test_nothing_goes_out_without_the_new_builders_mark(release, monkeypatch, answers, sent):
    """The real intake decision. The first two answers are this rule's, the third is intake's own."""
    monkeypatch.setattr(triggers, 'admits_new', release.admits_new)
    monkeypatch.setattr(triggers, 'conversations_v3_enabled', lambda uid: True)
    release.holdout.side_effect = answers
    release.older['state'] = 'completed'
    monkeypatch.setattr(intake, 'admit_session_upload', go_session_intake.admit_session_upload)
    monkeypatch.setattr(go_session_intake, 'session_log_configured', lambda: True)
    monkeypatch.setattr(go_session_intake, 'session_cohort_contains', lambda *args, **kwargs: True)
    monkeypatch.setattr(go_session_intake, 'session_receipt_lookup_enabled', lambda: False)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda uid: False)
    monkeypatch.setattr(go_session_intake, 'select_intake_route', lambda *args, **kwargs: (None, False, None))
    monkeypatch.setattr(go_session_intake, 'provider_config', lambda: SimpleNamespace(max_unit_seconds=120))
    marks, devices, add = [], set(), go_session_intake.go_session.Upload.add

    def added(self, wav, at, route, metadata):
        devices.add(metadata['client_device_id'])
        return add(self, wav, at, route, metadata)

    def submit(self, *args, **kwargs):
        marks.append(json.loads(self._capture)['v3'])
        return {'upload_id': HANDLE, 'disposition': 'accepted'}

    monkeypatch.setattr(go_session_intake.go_session.Upload, 'add', added)
    monkeypatch.setattr(go_session_intake.go_session.Upload, 'submit', submit)
    await release.sweep()
    assert marks == [True] * sent and (release.newest['state'] == 'held') is not sent
    assert (held_live_target.TAKEN in release.target) is sent and release.choice['remaining'] == (
        17.0 if sent else 20.0
    )
    assert devices <= {gap.device_name('newest')}


def test_held_files_are_read_by_their_start(monkeypatch):
    asked = []

    class Query:
        def where(self, *, filter):
            asked.append((filter.field_path, filter.op_string, filter.value))
            return self

        def __getattr__(self, name):
            return lambda *args: self

        def stream(self):
            return [SimpleNamespace(id=str(i), to_dict=lambda: {'seconds': 1}) for i in range(rows)]

    monkeypatch.setattr(held_live_target, 'get_firestore_client', Query)
    rows = 2
    assert held_live_target.holds_between(UID, START, START + 60) == {'0': {'seconds': 1}, '1': {'seconds': 1}}
    assert asked == [('started_at', '>=', START - 3600), ('started_at', '<=', START + 60)]
    rows = held_live_target.HOLD_PAGE
    assert held_live_target.holds_between(UID, START, START + 60) is None
