"""The phone's upload copy of a live batch capture stays out of grouping until that capture's transcript lands (#27916).

A batch-lane capture gets its transcript only after it seals; the upload copy of the same audio, bound to it by sync
(``sync_bridge_pending``), had a transcript first and became conversations of its own beside the live one. The loader
(``database/conversations_v3._hold_upload_copies``, ``copy_hold``) marks such a copy, ``outline.stretches`` leaves it
out and ``preview_wakes`` keeps it pending. The multi-pass replays run the real loader, ``service.reconcile`` and
projection commit on the strict Firestore fixture. Synthetic rows only.
"""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import conversations_v3 as store
from utils.conversations.v3 import copy_hold, metrics, outline, policy, preview_wakes, service
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, reconcile_at, speech
from tests.unit.test_conversations_v3_successor_hold import OTHER, cards, land, real_loader, recording_row, seal

SWITCH = 'CONVERSATIONS_V3_UPLOAD_COPY_HOLD'
COPY_START = T0 + timedelta(minutes=10)


def minutes(value):
    return T0 + timedelta(minutes=value)


@pytest.fixture(autouse=True)
def default_switch(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')


def live(**fields):
    """The live batch capture, opened at T0 and still capturing, with no transcript."""
    return {**recording_row('a', T0, status='in_progress', finished_at=T0), **fields}


def upload(**fields):
    """The phone's copy of the same audio from minute 10, bound to the live capture, with its own transcript."""
    row = recording_row(
        'u',
        COPY_START,
        status='completed',
        finished_at=COPY_START + timedelta(minutes=4),
        record_lane_owner=None,
        sync_live_target=False,
        clock='device',
        sync_content_revision=1,
        sync_bridge_pending={'target_id': 'a', 'expires_at': (COPY_START + timedelta(minutes=14)).timestamp()},
        transcript_segments=[
            {'id': f'c{i}', 'text': 'upload copy line ' * 4, 'start': i * 30.0, 'end': i * 30.0 + 28, 'is_user': True}
            for i in range(8)
        ],
    )
    return {**row, **fields}


CLOSED = {'status': 'completed', 'finalization_status': 'completed', 'record_sealed_at': minutes(52).timestamp()}


# ---- the wait ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('target', 'now', 'until'),
    [
        ({}, minutes(14), T0 + copy_hold.LIVE_WAIT),  # capturing: held through the capture window
        ({}, T0 + copy_hold.LIVE_WAIT, None),  # never closed: the window ends two hours after it opened
        (CLOSED, minutes(53), minutes(52) + policy.TRANSCRIPT_WAIT),  # closed, its transcript still to land
        (CLOSED, minutes(52) + policy.TRANSCRIPT_WAIT, None),  # lost live transcript: the copy groups as before
        ({**CLOSED, 'record_projection_revision': 1}, minutes(53), None),  # landed
        ({**CLOSED, 'transcript_segments': speech(2)}, minutes(53), None),
        ({**CLOSED, 'record_upload_failed': True}, minutes(53), None),  # failure receipts end the wait
        ({**CLOSED, 'finalization_status': 'dead_letter'}, minutes(53), None),
        ({'status': 'failed'}, minutes(14), None),
        ({'v3_finish_requested': {'at': minutes(40), 'path': 'finalization_job'}}, minutes(44), minutes(45)),
        ({'v3_finish_requested': {'at': minutes(40), 'path': 'finalization_job'}}, minutes(45), None),
        ({**CLOSED, 'v3_manual_end_requested': True}, minutes(56), minutes(57)),  # ended: FINISH_WAIT after close
    ],
)
def test_the_wait_is_the_successor_capture_wait_with_a_long_capture_window(target, now, until):
    assert copy_hold.until(upload(), live(**target), now) == until


@pytest.mark.parametrize(
    'target',
    [
        {'client_device_id': OTHER},  # another device's capture
        {'record_lane_owner': None},  # live lane: its speech lands as it is spoken
        {'record_lane_owner': 'batch_sync_v1'},
        {'recording': False},
        {'deleted': True},
        {'discarded': True},
        {'sync_merged_into': 'z'},
        {'data_protection_level': 'private'},
        {'started_at': COPY_START + timedelta(minutes=1, seconds=1)},  # the copy starts before the capture opened
        {'created_at': minutes(600), 'started_at': minutes(600)},  # stamps in the future never hold
    ],
)
def test_only_a_live_batch_capture_of_the_same_device_holds(target):
    assert copy_hold.until(upload(), live(**target), minutes(14)) is None


@pytest.mark.parametrize(
    'copy',
    [
        {'claims': [{'conversation_id': 'x', 'start': COPY_START, 'end': COPY_START}]},  # already placed: stays
        {'client_device_id': None},
        {'record_lane_owner': 'batch_live_v1'},  # a capture of its own, not an upload
        {'sync_live_target': True},
        {'sync_bridge_pending': None},
        {'sync_bridge_pending': {'expires_at': 1.0}},
        {'sync_bridge_pending': {'target_id': 'u'}},
    ],
)
def test_only_an_unplaced_bound_upload_is_a_copy(copy):
    assert copy_hold.target_id(upload()) == 'a'
    assert copy_hold.target_id(upload(**copy)) is None


def test_a_capturing_target_is_looked_at_again_on_one_grid_and_a_closed_one_at_its_deadline():
    capturing, until = live(), T0 + copy_hold.LIVE_WAIT
    # Every pass inside one step names the same instant, so their wakes are one task.
    assert copy_hold.look_again(capturing, until, minutes(10.5)) == minutes(15)
    assert copy_hold.look_again(capturing, until, minutes(14.9)) == minutes(15)
    assert copy_hold.look_again(capturing, until, minutes(15)) == minutes(20)
    assert copy_hold.look_again(capturing, minutes(17), minutes(15)) == minutes(17)
    closed = live(**CLOSED)
    assert copy_hold.look_again(closed, minutes(67), minutes(53)) == minutes(67)


def test_stretches_leave_a_held_copy_out():
    landed = live(**CLOSED, transcript_segments=speech(4))
    copy = upload()
    assert {line['conversation_id'] for g in outline.stretches([landed, copy], minutes(56)) for line in g['lines']} == {
        'a',
        'u',
    }
    held = {**copy, outline.COPY_HOLD: minutes(60)}
    groups = outline.stretches([live(), held], minutes(14))
    assert groups == []
    assert held[outline.COPY_HOLD] == minutes(60)  # the loader's mark survives the pass


def test_preview_wakes_keep_a_held_copy_pending_until_its_mark():
    recordings = {'u': {**upload(), outline.COPY_HOLD: minutes(15)}, 'a': live()}
    assert preview_wakes([], recordings, now=minutes(14)) == {'u': minutes(15)}


@pytest.mark.asyncio
async def test_a_pass_that_holds_a_copy_wakes_the_builder_at_its_mark(monkeypatch):
    enqueue = Mock()
    monkeypatch.setattr(service, 'enqueue', enqueue)
    before = metrics.COPY_HELD._value.get()
    await service._after_projection(
        'synthetic',
        'builder',
        'lease',
        [],
        {'u': {**upload(), outline.COPY_HOLD: minutes(15)}, 'a': live()},
        [],
        {},
        derive=False,
        on_open=False,
        moved=set(),
        custom_timing=False,
        silence_gap=outline.SILENCE,
        lock_delay=outline.SILENCE,
        now=minutes(14),
    )
    assert metrics.COPY_HELD._value.get() == before + 1
    enqueue.assert_called_once_with('synthetic', source='self_hold', at=minutes(15))


# ---- the loader --------------------------------------------------------------------------------------------------


class Documents:
    """Capture fields by id, counting reads and the field paths asked for."""

    def __init__(self, rows):
        self.rows, self.reads = rows, []

    def document(self, cid):
        def get(field_paths=None):
            self.reads.append((cid, tuple(field_paths or ())))
            row = self.rows.get(cid)
            return SimpleNamespace(exists=row is not None, to_dict=lambda: deepcopy(row))

        return SimpleNamespace(get=get)


def test_the_loader_reads_an_unloaded_capture_once_for_its_capture_fields():
    coll = Documents({'a': live()})
    recordings = {'u': upload(), 'v': upload(id='v')}
    store._hold_upload_copies(coll, recordings, minutes(14))
    assert recordings['u'][outline.COPY_HOLD] == recordings['v'][outline.COPY_HOLD] == minutes(15)
    assert coll.reads == [('a', tuple(store.SUCCESSOR_FIELDS))]


def test_the_loader_uses_a_capture_it_loaded_and_reads_nothing():
    coll = Documents({})
    recordings = {'u': upload(), 'a': live(**CLOSED)}
    store._hold_upload_copies(coll, recordings, minutes(53))
    assert recordings['u'][outline.COPY_HOLD] == minutes(67)
    assert coll.reads == []


def test_a_missing_capture_holds_nothing():
    recordings = {'u': upload()}
    store._hold_upload_copies(Documents({}), recordings, minutes(14))
    assert outline.COPY_HOLD not in recordings['u']


def test_the_loader_reads_at_most_its_bound_of_captures():
    count = store.COPY_TARGET_READS + 1
    targets = {f't{i}': {**live(), 'id': f't{i}'} for i in range(count)}
    recordings = {
        f'u{i}': upload(id=f'u{i}', sync_bridge_pending={'target_id': f't{i}', 'expires_at': 1.0}) for i in range(count)
    }
    coll = Documents(targets)
    store._hold_upload_copies(coll, recordings, minutes(14))
    assert len(coll.reads) == store.COPY_TARGET_READS
    assert sum(outline.COPY_HOLD in row for row in recordings.values()) == store.COPY_TARGET_READS


def test_the_kill_switch_holds_and_reads_nothing(monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    coll = Documents({'a': live()})
    recordings = {'u': upload()}
    store._hold_upload_copies(coll, recordings, minutes(14))
    assert outline.COPY_HOLD not in recordings['u'] and coll.reads == []


# ---- builder passes: the real loader, reconcile and commit --------------------------------------------------------


def meeting(strict):
    strict.rows[path('a')] = live()
    strict.rows[path('a')].update(v3_pending=False, v3_speech_landed_at=T0)  # stamped at creation
    arrived = COPY_START + timedelta(minutes=4)
    strict.rows[path('u')] = upload(v3_pending=True, v3_pending_since=arrived, v3_speech_landed_at=arrived)


def copy_row(strict):
    return strict.rows[path('u')]


@pytest.mark.asyncio
async def test_the_copy_waits_for_the_live_transcript_then_one_conversation_holds_both(strict, monkeypatch):
    meeting(strict)
    loader = real_loader(strict, monkeypatch)
    for at in (14, 15, 30):  # the copy lands while the live capture is still capturing
        await reconcile_at(strict, monkeypatch, minutes(at), loader=loader)
        assert derived(strict) == []
        assert copy_row(strict)['claims'] == [] and copy_row(strict)['v3_pending'] is True
    # Kept pending until the next look, on the five-minute grid from the capture's open.
    assert copy_row(strict)['v3_pending_since'] == minutes(35)
    seal(strict, 'a', minutes(52))
    await reconcile_at(strict, monkeypatch, minutes(53), loader=loader)
    assert derived(strict) == []
    assert copy_row(strict)['v3_pending_since'] == minutes(52) + policy.TRANSCRIPT_WAIT
    land(strict, 'a', speech(104), minutes(55))
    await reconcile_at(strict, monkeypatch, minutes(55), loader=loader)
    await reconcile_at(strict, monkeypatch, minutes(62), loader=loader)
    assert cards(strict) == [(['a', 'u'], False, True)]


@pytest.mark.asyncio
async def test_a_lost_live_transcript_releases_the_copy_after_the_wait(strict, monkeypatch):
    meeting(strict)
    loader = real_loader(strict, monkeypatch)
    await reconcile_at(strict, monkeypatch, minutes(14), loader=loader)
    seal(strict, 'a', minutes(52))
    deadline = minutes(52) + policy.TRANSCRIPT_WAIT
    await reconcile_at(strict, monkeypatch, deadline - timedelta(seconds=30), loader=loader)
    assert derived(strict) == []
    await reconcile_at(strict, monkeypatch, deadline, loader=loader)
    await reconcile_at(strict, monkeypatch, deadline + timedelta(minutes=6), loader=loader)
    assert cards(strict) == [(['u'], False, True)]


@pytest.mark.asyncio
async def test_a_finish_on_the_live_capture_bounds_the_wait(strict, monkeypatch):
    meeting(strict)
    strict.rows[path('a')]['v3_finish_requested'] = {'at': minutes(40), 'path': 'finalization_job'}
    loader = real_loader(strict, monkeypatch)
    await reconcile_at(strict, monkeypatch, minutes(44), loader=loader)
    assert derived(strict) == []
    await reconcile_at(strict, monkeypatch, minutes(40) + policy.FINISH_WAIT, loader=loader)
    assert [card['v3_recording_ids'] for card in derived(strict)] == [['u']]


@pytest.mark.asyncio
async def test_switch_off_groups_the_copy_at_once_as_before(strict, monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    meeting(strict)
    await reconcile_at(strict, monkeypatch, minutes(14), loader=real_loader(strict, monkeypatch))
    assert [card['v3_recording_ids'] for card in derived(strict)] == [['u']]


@pytest.mark.asyncio
async def test_another_devices_capture_never_holds_the_copy(strict, monkeypatch):
    meeting(strict)
    strict.rows[path('a')]['client_device_id'] = OTHER
    await reconcile_at(strict, monkeypatch, minutes(14), loader=real_loader(strict, monkeypatch))
    assert [card['v3_recording_ids'] for card in derived(strict)] == [['u']]
