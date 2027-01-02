"""v3 keeps a stretch open while the capture after a seal that cut its speech is in flight.

A socket reconnect mid-speech seals the batch recording and opens the next one on the same phone at once; the
next one has no transcript until it seals. The loader (``database/conversations_v3._mark_successor_pending``,
``policy.successor_hold_until``) marks such a source and ``outline.stretches`` keeps the last stretch holding it
open. The multi-pass replays run the real loader on a query-capable copy of the strict Firestore rows, with the
real ``service.reconcile`` and projection commit. Synthetic rows only.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from database import batch_pipeline_projection as projection
from database import conversations_v3 as store
from utils.conversations.v3 import outline, policy
from utils.sync import capture_end
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_projection import native_finish_completion
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, reconcile_at, speech
from tests.unit.test_conversations_v3_review import AT, MemoryQuery, source

PHONE, OTHER = 'ios_0a1b2c3d', 'android_99999999'


def at(seconds):
    return AT + timedelta(seconds=seconds)


def epoch(seconds):
    return at(seconds).timestamp()


def scene(successor=None, *, last_line=148, closed=150, extra=()):
    """A reconnect sealed ``a`` at ``closed`` s, its speech ``last_line`` s in; ``b`` opened at 150 s on the phone."""
    rows = {
        '/users/u/conversations/a': source(
            'a',
            started_at=AT,
            finished_at=at(150),
            v3_pending=False,
            v3_pending_since=None,
            client_device_id=PHONE,
            record_lane_owner='batch_live_v1',
            record_sealed_at=epoch(closed),
            transcript_segments=[{'text': 'speech for a synthetic plan', 'start': 0, 'end': last_line}],
        ),
        '/users/u/conversations/x': {'id': 'x', 'v3_derived': True, 'started_at': at(1)},
    }
    if successor is not None:
        rows['/users/u/conversations/b'] = {
            'id': 'b',
            'recording': True,
            'status': 'in_progress',
            'v3_pending': False,
            'record_lane_owner': 'batch_live_v1',
            'client_device_id': PHONE,
            'started_at': at(150),
            'created_at': at(150),
            **successor,
        }
    for row in extra:
        rows[f"/users/u/conversations/{row['id']}"] = row
    return rows


def mark(monkeypatch, rows, now_after, *, loaded=('a',), calls=None, uid='u'):
    now = at(now_after)
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a: False)
    monkeypatch.setattr(
        store, 'decode_row', lambda uid, snap: dict(snap.to_dict(), _v3_revision=1) if snap.exists else None
    )
    monkeypatch.setattr(store, 'datetime', type('Clock', (datetime,), {'now': staticmethod(lambda tz=None: now)}))
    client = MemoryQuery(rows, calls=calls)
    recordings = {
        cid: store.recording_input('u', client.document(f'users/u/conversations/{cid}').get()) for cid in loaded
    }
    store._mark_successor_pending(
        client.collection('users').document('u').collection('conversations'),
        recordings,
        uid=uid,
        firestore_client=client,
    )
    return recordings


def held(recordings, rid='a'):
    return bool(recordings[rid].get(outline.SUCCESSOR_HOLD))


SEALED = {'status': 'completed', 'finalization_status': 'completed', 'record_sealed_at': epoch(700)}
UNIT = {**SEALED, 'record_audio_closed': True, 'record_projection_revision': 1}
AUDIO = {
    'server_batch_audio_closed': True,
    'server_batch_audio_start': epoch(150),
    'server_batch_audio_end': epoch(700),
}


def empty_receipt(end):
    spans = [{'start': epoch(150), 'end': epoch(end)}]
    return {'version': 1, 'projection_revision': 1, 'pending_generation': [None, None], 'spans': spans}


def ledger(*stages):
    return {'transitions': [{'stage': stage, 'at': at(seconds), 'revision': 1} for stage, seconds in stages]}


SEALED_ONLY = ledger(('sealed', 700))
TRANSCRIBED = ledger(('sealed', 700), ('transcribed', 760))
RESEALED = ledger(('sealed', 640), ('transcribed', 650))  # transcribed before the latest seal: a retry is owed
LANDED = {**UNIT, 'record_units_landed_seal_at': epoch(700)}  # projection's durable proof for this seal
# Workerd's seal of a capture that never had audio (pushdrecord/due.go): no projection revision ever comes.
NO_AUDIO = {
    **SEALED,
    'v3_pending': True,
    'record_audio_closed': True,
    'record_upload_sessions': {},
    'has_content': False,
    'record_transcription_empty': True,
}
FINISHED = {**SEALED, 'v3_manual_end_requested': True}


def finish(at_seconds):
    return {'v3_finish_requested': {'at': at(at_seconds), 'path': 'finalization_job'}}


@pytest.mark.parametrize(
    ('successor', 'now_after', 'stored_ledger', 'holds'),
    [
        ({}, 200, None, True),  # still capturing
        ({}, 150 + 899, None, True),
        ({}, 150 + 901, None, False),  # never sealed: the capture window ends 15 min after it opened
        ({'status': 'processing'}, 200, None, True),  # closing, no server close stamp yet
        ({'status': 'processing'}, 150 + 901, None, False),
        (SEALED, 800, None, True),  # closed, its transcript still to land
        (SEALED, 700 + 899, None, True),
        (SEALED, 700 + 901, None, False),  # never landed: the wait ends 15 min after the close
        ({**SEALED, 'record_admitted_at': epoch(700), 'record_sealed_at': epoch(1000)}, 1601, None, False),  # reseal
        (UNIT, 800, SEALED_ONLY, True),  # one unit projected proves nothing about the rest
        (UNIT, 800, TRANSCRIBED, False),  # every unit projected after the latest seal
        (UNIT, 800, RESEALED, True),  # transcribed before a reseal: a retry is owed
        (UNIT, 800, None, True),  # no proof and no ledger: a first unit, silent or not, proves nothing
        (LANDED, 800, SEALED_ONLY, False),  # the durable proof, though the ledger's transcribed never came
        ({**UNIT, 'record_units_landed_seal_at': epoch(640)}, 800, TRANSCRIBED, True),  # proof of an older seal
        ({**UNIT, 'sync_processing_hold': {'units_settled_seal_at': epoch(700)}}, 800, TRANSCRIBED, True),  # held
        ({**UNIT, **AUDIO, 'record_transcription_empty': empty_receipt(700)}, 800, SEALED_ONLY, False),  # silent
        ({**UNIT, **AUDIO, 'record_transcription_empty': empty_receipt(210)}, 800, SEALED_ONLY, True),  # silent start
        (NO_AUDIO, 800, None, False),  # never had audio
        ({**NO_AUDIO, 'record_audio_closed': False}, 800, None, True),  # reopened by late audio
        ({**NO_AUDIO, 'record_upload_sessions': {'late': {'pod': 'pusher'}}}, 800, None, True),
        ({**NO_AUDIO, 'record_audio_partial': {'version': 1}}, 800, None, True),
        ({**SEALED, 'record_upload_failed': True}, 800, None, False),  # failure receipts end the wait
        ({'status': 'processing', 'record_upload_failed': True}, 200, None, False),
        ({**SEALED, 'finalization_status': 'dead_letter'}, 800, None, False),
        (FINISHED, 700 + 299, None, True),  # the user ended it: the Finish wait, from its close without a request
        (FINISHED, 700 + 301, None, False),
        ({**FINISHED, **finish(300), 'record_sealed_at': epoch(460)}, 599, None, True),  # from the request
        ({**FINISHED, **finish(300), 'record_sealed_at': epoch(460)}, 601, None, False),
        ({**FINISHED, **finish(300), 'record_sealed_at': epoch(597)}, 670, None, False),  # a moved seal keeps it
        ({**finish(300)}, 599, None, True),  # a Finish while still capturing
        ({**finish(300)}, 601, None, False),
        ({**finish(3600)}, 200, None, False),  # a Finish stamped in the future
        ({'created_at': at(3600)}, 200, None, False),  # stamps in the future never hold
        ({**SEALED, 'record_sealed_at': epoch(3600)}, 800, None, False),
        ({'client_device_id': OTHER}, 200, None, False),  # another device's capture
        ({'client_device_id': None}, 200, None, False),
        ({'record_lane_owner': None}, 200, None, False),  # live lane: its speech lands as it is spoken
        ({'record_lane_owner': 'batch_sync_v1'}, 200, None, False),  # device sync is no reconnect successor
        ({'deleted': True}, 200, None, False),
        ({'started_at': at(238)}, 300, None, False),  # opens LIVE_SEAL_GAP after the last line
        ({'started_at': at(148 - 11)}, 200, None, False),  # opens over CAPTURE_SKEW before it
        ({'started_at': at(451)}, 500, None, False),  # after the silence gap
    ],
)
def test_capture_after_a_seal_that_cut_live_speech_holds_until_it_lands(
    monkeypatch, successor, now_after, stored_ledger, holds
):
    rows = scene(successor)
    if stored_ledger is not None:
        rows['/users/u/pipeline_ledger/b'] = stored_ledger
    recordings = mark(monkeypatch, rows, now_after)
    assert held(recordings) is holds
    (group,) = outline.stretches(list(recordings.values()), at(1800))
    assert group['finished'] is not holds


@pytest.mark.parametrize('bounded_pending', ['on', 'off'])
def test_a_discarded_capture_never_holds(monkeypatch, bounded_pending):
    monkeypatch.setenv('CONVERSATIONS_V3_BOUNDED_PENDING', bounded_pending)
    assert not held(mark(monkeypatch, scene({'discarded': True}), 200))


def test_a_late_seal_does_not_restart_an_expired_hold(monkeypatch):
    # The last capturing pass holds; the seal comes 22 s after the capture window, so no wait starts after it.
    assert held(mark(monkeypatch, scene({}), 150 + 882))
    late = {**SEALED, 'record_sealed_at': epoch(150 + 922)}
    for now_after in (150 + 942, 150 + 1792):
        assert not held(mark(monkeypatch, scene(late), now_after))
    # A reseal moves the close later: past the window it can never start a new wait either.
    resealed = {**SEALED, 'record_sealed_at': epoch(150 + 1500), 'home_transcription_pending_at': at(700)}
    assert not held(mark(monkeypatch, scene(resealed), 150 + 1510))


def test_a_quiet_seal_reads_no_successor(monkeypatch):
    # Speech ends at 40 s, the archive's last frame at 42 s, listen closes for quiet at 178 s and opens the next.
    calls = []
    quiet = scene({'started_at': at(178), 'created_at': at(178)}, last_line=40, closed=178)
    quiet['/users/u/conversations/a']['finished_at'] = at(42)
    assert not held(mark(monkeypatch, quiet, 200, calls=calls)) and calls == []
    # A line placed after its own seal (a late batch offset) is no evidence of a live cut either.
    assert not held(mark(monkeypatch, scene({}, last_line=161, closed=150), 200, calls=calls)) and calls == []
    assert held(mark(monkeypatch, scene({}), 200, calls=calls)) and len(calls) == 1


def test_capture_continuity_off_reads_nothing(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_CAPTURE_CONTINUITY', 'off')
    calls = []
    assert not held(mark(monkeypatch, scene({}), 200, calls=calls)) and calls == []


def test_an_interleaved_device_keeps_the_hold_on_the_stretch(monkeypatch):
    # The phone's A is cut at 150 s and B captures on; another device's C speaks last in the same stretch.
    other = source(
        'c',
        started_at=at(140),
        finished_at=at(345),
        v3_pending=False,
        client_device_id=OTHER,
        record_lane_owner='batch_live_v1',
        record_sealed_at=epoch(470),  # a quiet seal: C is no reconnect predecessor itself
        transcript_segments=[{'text': 'other device speech', 'start': 12, 'end': 200}],
    )
    recordings = mark(monkeypatch, scene({}, extra=[other]), 400, loaded=('a', 'c'))
    assert held(recordings) and not held(recordings, 'c')
    (group,) = outline.stretches(list(recordings.values()), at(1200))
    assert group['lines'][-1]['conversation_id'] == 'c' and not group['finished']


def test_an_earlier_stretch_settles_while_the_open_one_is_independent(monkeypatch):
    later = source(
        'c',
        started_at=at(560),
        finished_at=at(600),
        v3_pending=False,
        client_device_id=OTHER,
        transcript_segments=[{'text': 'speech after a long silence', 'start': 0, 'end': 40}],
    )
    recordings = mark(monkeypatch, scene({}, extra=[later]), 610, loaded=('a', 'c'))
    assert held(recordings)
    first, last = outline.stretches(list(recordings.values()), at(1200))
    assert first['finished'] and last['finished']  # the hold stays with A's stretch, which a later one ended


def test_cards_and_other_devices_in_the_window_never_hide_the_successor(monkeypatch):
    crowd = [{'id': f'x{i}', 'v3_derived': True, 'started_at': at(140 + i)} for i in range(10)]
    crowd += [
        {
            'id': f'o{i}',
            'recording': True,
            'status': 'in_progress',
            'client_device_id': OTHER,
            'started_at': at(160 + i),
        }
        for i in range(8)
    ]
    rows = scene({'started_at': at(200), 'created_at': at(200)}, extra=crowd)
    assert held(mark(monkeypatch, rows, 230))


def test_two_reconnects_in_a_row_hold_through_the_second(monkeypatch):
    second = source(
        'b',
        started_at=at(150),
        finished_at=at(300),
        v3_pending=True,
        client_device_id=PHONE,
        record_lane_owner='batch_live_v1',
        record_projection_revision=1,
        record_sealed_at=epoch(302),
        record_units_landed_seal_at=epoch(302),
        transcript_segments=[{'text': 'the talk goes on', 'start': 1, 'end': 149}],
    )
    third = {'id': 'c', 'recording': True, 'status': 'in_progress', 'record_lane_owner': 'batch_live_v1'}
    third.update(client_device_id=PHONE, started_at=at(302), created_at=at(302))
    rows = scene(None, extra=[second, third])
    recordings = mark(monkeypatch, rows, 400, loaded=('a', 'b'))
    assert held(recordings, 'b') and not held(recordings, 'a')
    (group,) = outline.stretches(list(recordings.values()), at(1200))
    assert not group['finished']


@pytest.mark.parametrize('end', ['finish', 'owner_end'])
def test_an_end_still_ends_the_stretch(monkeypatch, end):
    rows = scene({})
    if end == 'finish':
        rows['/users/u/conversations/a']['v3_manual_end'] = True
    recordings = mark(monkeypatch, rows, 160)
    assert held(recordings) is (end == 'owner_end')  # a Finish is no live cut; an owner End cuts on its own
    cuts = [at(152)] if end == 'owner_end' else ()
    (group,) = outline.stretches(list(recordings.values()), at(160), manual_cuts=cuts, continuity=True)
    assert group['manual_end'] and group['locked'] and group['finished']


def test_a_finished_successor_fences_off_later_captures(monkeypatch):
    # B is A's next capture and the user ended it at 228 s. C opens at 229 s, still inside A's window.
    later = {'id': 'c', 'recording': True, 'status': 'in_progress', 'record_lane_owner': 'batch_live_v1'}
    later.update(client_device_id=PHONE, started_at=at(229), created_at=at(229))
    ended = {**FINISHED, **finish(228), 'record_sealed_at': epoch(228)}
    assert held(mark(monkeypatch, scene(ended, extra=[later]), 500))  # B's Finish wait
    assert not held(mark(monkeypatch, scene(ended, extra=[later]), 529))  # over, and C cannot take it over


@pytest.mark.parametrize('stamped', [False, True])
def test_a_discarded_successor_keeps_the_fence_of_its_finish(monkeypatch, stamped):
    # B's Finish at 228 s, C opens at 229 s, then B is discarded with its Finish kept (database/conversations.py).
    later = {'id': 'c', 'recording': True, 'status': 'in_progress', 'record_lane_owner': 'batch_live_v1'}
    later.update(client_device_id=PHONE, started_at=at(229), created_at=at(229))
    discarded = {**SEALED, 'record_sealed_at': epoch(228), 'discarded': True}
    if stamped:
        discarded.update(finish(228))
    for now_after in (529, 598):
        recordings = mark(monkeypatch, scene(discarded, extra=[later]), now_after)
        # With its Finish, B fences C off; an ordinary discard only releases B, and C may still continue A.
        assert held(recordings) is not stamped


def test_rotation_keeps_mains_wait_for_a_successor_still_finalizing(monkeypatch):
    # A rotated at 300 s; B opened then, and its batch finalization is still queued past the cap: no close stamp,
    # finished_at 610 s. main's rule waits 15 min from finished_at, whatever capture continuity says.
    monkeypatch.setenv('CONVERSATIONS_V3_CAPTURE_CONTINUITY', 'off')
    rotated = source(
        'a',
        started_at=AT,
        finished_at=at(300),
        v3_pending=False,
        v3_rotation_cap_seconds=240.0,
        client_device_id=PHONE,
        record_lane_owner='batch_live_v1',
        transcript_segments=[{'text': 'speech for a synthetic plan', 'start': 0, 'end': 298}],
    )
    finalizing = {'id': 'b', 'recording': True, 'status': 'processing', 'finalization_status': 'queued'}
    finalizing.update(
        client_device_id=PHONE,
        record_lane_owner='batch_live_v1',
        started_at=at(300),
        created_at=at(300),
        finished_at=at(610),
    )
    rows = {'/users/u/conversations/a': rotated, '/users/u/conversations/b': finalizing}
    recordings = mark(monkeypatch, rows, 620)
    assert recordings['a'].get('_v3_page_continues')
    (group,) = outline.stretches(list(recordings.values()), at(1800))
    assert not group['finished']


def crowd(count, *, kind='recording'):
    """Other devices' captures and cards opening inside A's window before its successor."""
    rows = []
    for i in range(count):
        start = at(139 + i * 60 / count)
        if kind == 'card':
            rows.append({'id': f'x{i}', 'v3_derived': True, 'started_at': start})
        else:
            rows.append(
                {'id': f'o{i}', 'recording': True, 'status': 'in_progress', 'record_lane_owner': 'batch_live_v1'}
            )
            rows[-1].update(client_device_id=OTHER, started_at=start, created_at=start)
    return rows


def test_a_crowded_window_pages_to_the_successor_within_the_read_bound(monkeypatch):
    successor = {'started_at': at(200), 'created_at': at(200)}
    calls = []
    rows = scene(successor, extra=[*crowd(24), *crowd(16, kind='card')])
    assert held(mark(monkeypatch, rows, 230, calls=calls)) and len(calls) == 3  # pages of 16, 16 and 9
    # Past SUCCESSOR_READS documents the lookup stops: A settles on its normal clock.
    assert not held(mark(monkeypatch, scene(successor, extra=crowd(store.SUCCESSOR_READS + 6)), 230))


def test_rotation_keeps_its_own_lookup_beside_a_crowded_earlier_cut(monkeypatch):
    # A (an earlier live cut, no successor) has 32 other rows in its window; L rotated and R captures on.
    rotated = source(
        'l',
        started_at=at(600),
        finished_at=at(900),
        v3_pending=False,
        v3_rotation_cap_seconds=240.0,
        transcript_segments=[{'text': 'rotated speech', 'start': 1, 'end': 299}],
    )
    after = {'id': 'r', 'recording': True, 'status': 'in_progress', 'started_at': at(900), 'created_at': at(900)}
    recordings = mark(monkeypatch, scene(None, extra=[rotated, after, *crowd(32)]), 950, loaded=('a', 'l'))
    assert recordings['l'].get('_v3_page_continues') and not held(recordings)  # main's rotation hold


def test_a_rotation_seal_is_no_live_cut_while_other_cuts_still_hold(monkeypatch):
    # L was rotation-sealed right after its last line, and R, opened then on L's device, closed into the batch
    # handoff: main's rotation hold lets L go, and the reconnect lookup skips L. A's reconnect successor B still holds.
    rotated = source(
        'l',
        started_at=at(600),
        finished_at=at(900),
        v3_pending=False,
        v3_rotation_cap_seconds=240.0,
        client_device_id=OTHER,
        record_lane_owner='batch_live_v1',
        record_sealed_at=epoch(900),
        transcript_segments=[{'text': 'rotated speech', 'start': 1, 'end': 299}],
    )
    handoff = {'id': 'r', 'recording': True, 'status': 'completed', 'record_lane_owner': 'batch_live_v1'}
    handoff.update(
        client_device_id=OTHER, started_at=at(900), created_at=at(900), home_transcription_pending_at=at(920)
    )
    recordings = mark(monkeypatch, scene({}, extra=[rotated, handoff]), 950, loaded=('a', 'l'))
    assert held(recordings) and not held(recordings, 'l') and not recordings['l'].get('_v3_page_continues')


def test_the_newest_cut_is_looked_up_before_an_older_crowded_one(monkeypatch):
    # A's old window is crowded past the read bound; the active stretch's cut (A2, sealed at 902 s) comes first.
    recent = source(
        'a2',
        started_at=at(700),
        finished_at=at(902),
        v3_pending=False,
        client_device_id=PHONE,
        record_lane_owner='batch_live_v1',
        record_sealed_at=epoch(902),
        transcript_segments=[{'text': 'speech for a synthetic plan', 'start': 0, 'end': 200}],
    )
    after = {'id': 'b2', 'recording': True, 'status': 'in_progress', 'record_lane_owner': 'batch_live_v1'}
    after.update(client_device_id=PHONE, started_at=at(905), created_at=at(905))
    rows = scene(None, extra=[recent, after, *crowd(store.SUCCESSOR_READS + 6)])
    recordings = mark(monkeypatch, rows, 950, loaded=('a', 'a2'))
    assert held(recordings, 'a2') and not held(recordings)


def test_twelve_sources_matching_one_successor_read_its_ledger_once(monkeypatch):
    sources = [
        source(
            f'a{i}',
            started_at=at(i),
            finished_at=at(i + 142),
            v3_pending=False,
            client_device_id=PHONE,
            record_lane_owner='batch_live_v1',
            record_sealed_at=epoch(i + 142),
            transcript_segments=[{'text': 'speech for a synthetic plan', 'start': 0, 'end': 140}],
        )
        for i in range(12)
    ]
    reads = []
    real = store.capture_end_store.load_ledger
    monkeypatch.setattr(
        store.capture_end_store, 'load_ledger', lambda *a, **kw: reads.append(kw.get('timeout')) or real(*a, **kw)
    )
    loaded = ('a', *(row['id'] for row in sources))
    recordings = mark(monkeypatch, scene(UNIT, extra=sources), 800, loaded=loaded)
    assert all(held(recordings, rid) for rid in loaded) and reads == [store.LEDGER_TIMEOUT]
    reads.clear()
    recordings = mark(monkeypatch, scene(LANDED, extra=sources), 800, loaded=loaded)
    assert not any(held(recordings, rid) for rid in loaded) and reads == []  # the durable proof reads nothing


@pytest.mark.parametrize('job_seal', [1234.5, 1000.0])
def test_the_sibling_completion_stamps_the_seal_it_proves(monkeypatch, job_seal):
    # The real completion transaction: a two-unit native record whose job carries the seal it was admitted at.
    monkeypatch.setenv('OMI_ENV_STAGE', 'offline')
    submitted = []
    monkeypatch.setattr(projection.postprocess_executor, 'submit', lambda *args: submitted.append(args))
    uid, cid = 'synthetic-owner', 'capture'
    row = ('users', uid, 'conversations', cid)
    db = StrictFirestore({row: {'recording': True, 'status': 'completed', 'record_sealed_at': 1234.5}})
    complete, _, receipts = native_finish_completion(monkeypatch, db, uid, cid, 2, job={'record_sealed_at': job_seal})
    receipts[1]['state'] = 'persisted'  # the second unit is still owed
    assert complete(2) is None and capture_end.UNITS_LANDED_FIELD not in db.rows[row]
    receipts[1]['state'] = 'ready'
    assert complete(3)['outcome'] == 'success'
    # Only the seal the job covered: a job admitted before a reseal writes nothing, so a late completion of an
    # older generation can never overwrite the newer one's proof.
    assert (capture_end.UNITS_LANDED_FIELD in db.rows[row]) is capture_end.units_landed(db.rows[row])
    assert capture_end.units_landed(db.rows[row]) is (job_seal == 1234.5)
    assert submitted == ([(projection.go_usage.publish_quietly, uid)] if job_seal == 1234.5 else [])


# ---- builder passes: the real loader, reconcile and commit --------------------------------------------------


def recording_row(cid, start, **fields):
    return {
        'id': cid,
        'recording': True,
        'source': 'omi',
        'started_at': start,
        'created_at': start,
        'data_protection_level': 'standard',
        'record_lane_owner': 'batch_live_v1',
        'client_device_id': PHONE,
        'claims': [],
        'transcript_segments': [],
        **fields,
    }


def land(strict, cid, segments, when, *, revision=1, whole=True):
    """The batch projection of a unit: transcript, receipt, landing stamp and wake, in one write. The last unit's
    sibling completion (``whole``) also stamps the seal it proves landed (batch_pipeline_projection)."""
    row = strict.rows[path(cid)]
    row.update(
        status='completed',
        transcript_segments=segments,
        record_projection_revision=revision,
        v3_pending=True,
        v3_pending_since=when,
        v3_speech_landed_at=when,
    )
    if whole and row.get('record_sealed_at'):
        row['record_units_landed_seal_at'] = row['record_sealed_at']


def seal(strict, cid, when, **fields):
    strict.rows[path(cid)].update(status='completed', finalization_status='completed', **fields)
    strict.rows[path(cid)]['record_sealed_at'] = when.timestamp()


def real_loader(strict, monkeypatch):
    monkeypatch.setattr(store, 'account_deletion_blocks_user_work', lambda *a, **kw: False)
    monkeypatch.setattr(store, 'decrypt', lambda value, uid: value)

    def load(uid, **kwargs):
        rows = {'/' + '/'.join(p): deepcopy(r) for p, r in strict.rows.items()}
        return store.load(uid, firestore_client=MemoryQuery(rows), **kwargs)

    return load


def cards(strict):
    return [
        (card['v3_recording_ids'], card['status'] == 'in_progress', bool(card.get('v3_process_pending')))
        for card in derived(strict)
    ]


def open_card(strict):
    (card,) = derived(strict)
    return card['status'] == 'in_progress' and not card.get('v3_process_pending')


def reconnect(strict, a_end):
    strict.rows[path('a')] = recording_row('a', T0, finished_at=a_end)
    land(strict, 'a', speech(6), a_end + timedelta(seconds=30))
    seal(strict, 'a', a_end)
    strict.rows[path('b')] = recording_row('b', a_end, status='in_progress', finished_at=a_end)
    strict.rows[path('b')].update(v3_pending=False, v3_speech_landed_at=a_end)  # stamped at creation


@pytest.fixture(autouse=True)
def no_live_title(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')


@pytest.mark.asyncio
@pytest.mark.parametrize('continuity', ['on', 'off'])
async def test_speech_after_a_reconnect_joins_the_card_when_it_lands_eleven_minutes_later(
    strict, monkeypatch, continuity
):
    # One call: A seals at 2:58 when the socket drops, B opens at once and captures ten more minutes.
    monkeypatch.setenv('CONVERSATIONS_V3_CAPTURE_CONTINUITY', continuity)
    a_end = T0 + timedelta(seconds=178)
    reconnect(strict, a_end)
    loader = real_loader(strict, monkeypatch)
    for minutes in (0.5, 6, 9):  # A lands; past the five-minute lock; B still capturing
        await reconcile_at(strict, monkeypatch, a_end + timedelta(minutes=minutes), loader=loader)
        assert open_card(strict) or continuity == 'off'
    seal(strict, 'b', a_end + timedelta(minutes=10))  # closed, not transcribed
    await reconcile_at(strict, monkeypatch, a_end + timedelta(minutes=10, seconds=30), loader=loader)
    assert open_card(strict) or continuity == 'off'
    land(strict, 'b', speech(20), a_end + timedelta(minutes=11))
    await reconcile_at(strict, monkeypatch, a_end + timedelta(minutes=11), loader=loader)
    await reconcile_at(strict, monkeypatch, a_end + timedelta(minutes=17), loader=loader)
    # Off is the incident: the first card locked at the five-minute rule, and B's speech became a second card.
    expected = [(['a', 'b'], False, True)] if continuity == 'on' else [(['a'], False, True), (['b'], False, True)]
    assert cards(strict) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('ledger_state', ['absent', 'transcribed', 'stale'])
async def test_a_silent_first_unit_holds_until_the_rest_of_the_capture_lands(strict, monkeypatch, ledger_state):
    # 'stale': the ledger never gets its best-effort transcribed; the sibling completion's proof releases on time.
    a_end = T0 + timedelta(seconds=178)
    reconnect(strict, a_end)
    closed = a_end + timedelta(minutes=10)
    seal(strict, 'b', closed, record_audio_closed=True)
    ledger_path = ('users', UID, 'pipeline_ledger', 'b')
    if ledger_state != 'absent':
        strict.rows[ledger_path] = {'transitions': [{'stage': 'sealed', 'at': closed}]}
    loader = real_loader(strict, monkeypatch)
    await reconcile_at(strict, monkeypatch, a_end + timedelta(seconds=30), loader=loader)
    # B's first unit is silence: one receipt, no text, no proof. Its second unit, with speech, is still owed.
    strict.rows[path('b')].update(record_projection_revision=1)
    await reconcile_at(strict, monkeypatch, closed + timedelta(minutes=1), loader=loader)
    assert open_card(strict)
    land(strict, 'b', speech(20), closed + timedelta(minutes=3), revision=2)
    if ledger_state == 'transcribed':
        strict.rows[ledger_path]['transitions'].append({'stage': 'transcribed', 'at': closed + timedelta(minutes=3)})
    await reconcile_at(strict, monkeypatch, closed + timedelta(minutes=3), loader=loader)
    await reconcile_at(strict, monkeypatch, closed + timedelta(minutes=9), loader=loader)
    assert cards(strict) == [(['a', 'b'], False, True)]


@pytest.mark.asyncio
async def test_rotation_joins_a_successor_still_in_finalization_past_the_cap(strict, monkeypatch):
    # Capture continuity off: only main's rotation hold applies. A rotated at 300 s and landed; B's batch
    # finalization is still queued at 620 s with finished_at 610 s and no close stamp; B lands at 650 s.
    monkeypatch.setenv('CONVERSATIONS_V3_CAPTURE_CONTINUITY', 'off')
    a_end = T0 + timedelta(seconds=300)
    strict.rows[path('a')] = recording_row('a', T0, finished_at=a_end, v3_rotation_cap_seconds=240.0)
    land(strict, 'a', speech(10), a_end + timedelta(seconds=10))
    strict.rows[path('b')] = recording_row('b', a_end, status='processing', finalization_status='queued')
    strict.rows[path('b')].update(finished_at=T0 + timedelta(seconds=610), v3_pending=False, v3_speech_landed_at=a_end)
    loader = real_loader(strict, monkeypatch)
    for seconds in (310, 620):
        await reconcile_at(strict, monkeypatch, T0 + timedelta(seconds=seconds), loader=loader)
        assert open_card(strict)
    land(strict, 'b', speech(10), T0 + timedelta(seconds=650))
    await reconcile_at(strict, monkeypatch, T0 + timedelta(seconds=650), loader=loader)
    await reconcile_at(strict, monkeypatch, T0 + timedelta(seconds=1010), loader=loader)
    assert cards(strict) == [(['a', 'b'], False, True)]


@pytest.mark.asyncio
@pytest.mark.parametrize('continuity', ['on', 'off'])
@pytest.mark.parametrize('device', [OTHER, PHONE], ids=['other_device', 'same_device'])
async def test_rotation_lets_a_closed_capture_go_as_main_does(strict, monkeypatch, continuity, device):
    # A rotated at 300 s and landed; B opened then, on another device or the same phone, and closed at 400 s into
    # the server-batch handoff (completed, home_transcription_pending_at, no speech yet). main queues A's notes at
    # 621 s. A rotation seal is no live cut, so the reconnect wait (up to 1,300 s here) never applies to A.
    monkeypatch.setenv('CONVERSATIONS_V3_CAPTURE_CONTINUITY', continuity)
    a_end = T0 + timedelta(seconds=300)
    strict.rows[path('a')] = recording_row('a', T0, finished_at=a_end, v3_rotation_cap_seconds=240.0)
    land(strict, 'a', speech(10), a_end + timedelta(seconds=10))
    seal(strict, 'a', a_end)
    closed = T0 + timedelta(seconds=400)
    strict.rows[path('b')] = recording_row('b', a_end, client_device_id=device, status='completed', finished_at=closed)
    strict.rows[path('b')].update(finalization_status='completed', home_transcription_pending_at=closed)
    strict.rows[path('b')].update(v3_pending=False, v3_speech_landed_at=a_end)
    loader = real_loader(strict, monkeypatch)
    for seconds in (310, 621):
        await reconcile_at(strict, monkeypatch, T0 + timedelta(seconds=seconds), loader=loader)
    assert cards(strict) == [(['a'], False, True)]


@pytest.mark.asyncio
async def test_another_device_speaking_last_keeps_the_phone_hold(strict, monkeypatch):
    a_end = T0 + timedelta(seconds=178)
    reconnect(strict, a_end)
    # Another device's turn lands in the same stretch, after A's last line.
    strict.rows[path('c')] = recording_row(
        'c', a_end, client_device_id=OTHER, finished_at=a_end + timedelta(seconds=40)
    )
    land(strict, 'c', speech(2), a_end + timedelta(seconds=90))
    seal(strict, 'c', a_end + timedelta(seconds=200))
    loader = real_loader(strict, monkeypatch)
    for minutes in (1.5, 7, 9):
        await reconcile_at(strict, monkeypatch, a_end + timedelta(minutes=minutes), loader=loader)
        assert open_card(strict)
    seal(strict, 'b', a_end + timedelta(minutes=10))
    land(strict, 'b', speech(20), a_end + timedelta(minutes=11))
    await reconcile_at(strict, monkeypatch, a_end + timedelta(minutes=11), loader=loader)
    await reconcile_at(strict, monkeypatch, a_end + timedelta(minutes=17), loader=loader)
    assert cards(strict) == [(['a', 'c', 'b'], False, True)]


@pytest.mark.asyncio
@pytest.mark.parametrize('close_delay', [0, 160])
async def test_a_requested_finish_on_the_capture_bounds_the_hold(strict, monkeypatch, close_delay):
    # The owner-level End experiment is off: B's close carries only the requested Finish, and its text never lands.
    # The wait runs from the request, however late the close comes after it.
    a_end = T0 + timedelta(seconds=178)
    reconnect(strict, a_end)
    loader = real_loader(strict, monkeypatch)
    await reconcile_at(strict, monkeypatch, a_end + timedelta(seconds=30), loader=loader)
    requested = a_end + timedelta(minutes=2)
    stamp = {'v3_finish_requested': {'at': requested, 'path': 'finalization_job'}}
    seal(strict, 'b', requested + timedelta(seconds=close_delay), v3_manual_end_requested=True, **stamp)
    await reconcile_at(strict, monkeypatch, requested + policy.FINISH_WAIT - timedelta(seconds=30), loader=loader)
    assert open_card(strict)
    await reconcile_at(strict, monkeypatch, requested + policy.FINISH_WAIT + timedelta(seconds=30), loader=loader)
    assert cards(strict) == [(['a'], False, True)]
