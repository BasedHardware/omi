"""A conversation counts as clean of a deletion only after it was compared with the deleted words.

The words are gone once the deletion ends. What nobody compared by then stays owed: on the marker, not in the
conversation's own list, whatever comes later.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import partial
import json
from types import SimpleNamespace

from google.api_core.exceptions import InvalidArgument
import pytest

from database import conversation_tombstones
from database import conversations as conversations_db
from database import conversations_v3 as store
from database import conversations_v3_beside_deletion as beside
from database import conversations_v3_leases as leases
from database import conversations_v3_processing as writers
from database import review_overlay_merge, review_store
from database.conversation_disclosure import CLEAN_OF, CLEANED_AT, UNCHECKED, UNMARKED, UNREAD_LINES
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreDocument
from tests.unit.test_conversations_v3_beside_deletion import (  # noqa: F401
    GONE,
    MORE,
    OWN,
    SECRET,
    apart,
    apply_field_deletes,
    at,
    builder,
    conversation,
    fallbacks,
    later,
    marker,
    path,
    recording,
    talk_at_once,
    two_devices,
    world,
)
from tests.unit.test_conversations_v3_lock_timing import _locked_pair
from utils.conversations import lifecycle
from utils.conversations.v3 import beside as build_marks
from utils.conversations.v3 import policy, refinement, service

pytestmark = pytest.mark.asyncio

ECHO = (20, 25, f'and the {SECRET} too')


def kept(client, cid='kept'):
    return client.rows[path('conversations', cid)]


def deleted_without_the_step(world, client):
    """The request of the deletion ended before anything was compared, and the words are erased."""
    with pytest.MonkeyPatch().context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.delete('gone', client=client)
    later(client)


def finish(client):
    done = beside.finish_neighbours('u', ['gone'], firestore_client=client)
    apply_field_deletes(client)
    return done


async def test_the_purge_does_not_call_a_card_clean_that_nobody_compared(world, fallbacks):  # noqa: F811
    two_devices(world, ECHO, (51, 95, OWN), title='Lunch')
    client = world.firestore()
    before = deepcopy(kept(client))
    deleted_without_the_step(world, client)
    assert finish(client) is True, 'there is nothing left to try'
    assert kept(client) == before and CLEAN_OF not in kept(client)
    owed = marker(client)[UNCHECKED]
    assert owed['left'] == [] and owed['blind'] == ['kept'] and SECRET not in json.dumps(owed, default=str)
    assert 'hidden' in fallbacks and not world.wakes


async def test_an_uncompared_card_is_not_looked_at_again(world, monkeypatch):  # noqa: F811
    two_devices(world, ECHO, (51, 95, OWN))
    client = world.firestore()
    deleted_without_the_step(world, client)
    finish(client)
    monkeypatch.setattr(beside, '_look', lambda *a: pytest.fail('looked again'))
    later(client)
    assert finish(client) is True and marker(client)[UNCHECKED]['blind'] == ['kept']


async def test_a_later_pass_goes_on_naming_what_an_earlier_one_could_not_compare(world, monkeypatch):  # noqa: F811
    two_devices(world, ECHO, (51, 95, OWN))
    other = conversation('other', 52, 90, [('live', 52, 90, MORE)], v3_process_pending=True)
    world.recordings['live']['claims'].append({'conversation_id': 'other', 'start': at(52), 'end': at(90)})
    other.pop('claims_')
    world.cards['other'] = other
    client = world.firestore()
    deleted_without_the_step(world, client)
    real = beside._clean
    with monkeypatch.context() as patch:
        patch.setattr(beside, '_clean', lambda tx, uid, ref, *a: 1 / 0 if ref.id == 'other' else real(tx, uid, ref, *a))
        assert finish(client) is False
    owed = marker(client)[UNCHECKED]
    assert owed['left'] == ['other'] and owed['blind'] == ['kept']
    assert finish(client) is True
    owed = marker(client)[UNCHECKED]
    assert owed['left'] == [] and owed['blind'] == ['kept'] and CLEAN_OF not in kept(client)


@pytest.mark.parametrize('failure', ['the transaction fails', 'the hold cannot be read'])
async def test_a_failed_check_leaves_the_card_owed(world, monkeypatch, failure):  # noqa: F811
    two_devices(world, ECHO, (51, 95, OWN))
    client = world.firestore()
    with monkeypatch.context() as patch:
        name = {'the transaction fails': '_clean', 'the hold cannot be read': 'validate_legal_hold_snapshot'}[failure]
        patch.setattr(beside, name, lambda *a, **kw: 1 / 0)
        patch.setattr(beside, 'time', SimpleNamespace(sleep=lambda seconds: pytest.fail('waited for no merge')))
        world.delete('gone', client=client)
    apply_field_deletes(client)
    assert CLEAN_OF not in kept(client) and marker(client)[UNCHECKED]['left'] == ['kept']


@pytest.mark.parametrize(
    'spoken, blind',
    [
        ((20, 25), True),
        ((52, 95), False),  # after the deleted conversation: no line of it can be a repeat
        ((40, 75), False),  # its middle lies outside, as for the comparison itself
    ],
)
async def test_only_a_line_said_at_the_same_time_keeps_a_card_owed(world, spoken, blind):  # noqa: F811
    two_devices(world, (*spoken, MORE), (96, 99, OWN), title='Lunch')
    client = world.firestore()
    kept(client)['started_at'] = at(10)
    shift = min(spoken[0], 96) - 10
    for segment in kept(client)['transcript_segments']:
        segment.update(start=segment['start'] + shift, end=segment['end'] + shift)
    deleted_without_the_step(world, client)
    finish(client)
    assert (kept(client).get(CLEAN_OF) == ['gone']) is not blind
    assert (CLEANED_AT in kept(client)) is not blind, 'a change of the time before it can quote the words'
    assert ('blind' in marker(client).get(UNCHECKED, {})) is blind


async def test_the_time_of_the_last_deleted_line_is_known_when_it_runs_past_the_end(world):  # noqa: F811
    """The deleted conversation ends at 50, its last line at 90. A repeat at 80 is not taken for a later remark."""
    two_devices(world, (76, 84, MORE), (100, 130, OWN), gone=(0, 50, GONE))
    client = world.firestore()
    kept(client)['started_at'] = at(40)
    for segment in kept(client)['transcript_segments']:
        segment.update(start=segment['start'] + 36, end=segment['end'] + 36)
    kept(client, 'gone')['transcript_segments'][0]['end'] = 90.0
    with pytest.MonkeyPatch().context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.commit_deletion('gone', client)
    assert marker(client)[UNCHECKED]['last_said'] == at(90)
    client.rows.pop(path('conversations', 'gone'))
    later(client)
    finish(client)
    assert CLEAN_OF not in kept(client) and marker(client)[UNCHECKED]['blind'] == ['kept']


def beside_shared_time(world, *more):
    """``kept`` is partly on the recording of ``gone``, with a line that reaches into its time, partly on another."""
    own, echo, last = (18, 60, OWN), (10.2, 14, f'the {SECRET} costs a fortune'), (61, 80, MORE)
    straddling = (14, 17, f'and that {SECRET}')
    world.store(
        [recording('live', (0, 15, GONE), straddling, own, *more), recording('mac', echo, last, device='mac')],
        [
            conversation('gone', 0, 15, [('live', 0, 15, GONE)]),
            conversation('kept', 10.2, 80, [('live', *straddling), ('live', *own), ('mac', *echo), ('mac', *last)]),
            *(conversation('third', start, end, [('live', start, end, text)]) for start, end, text in more),
        ],
    )


async def test_a_card_with_a_line_in_deleted_time_is_rewritten_and_stays_owed(world):  # noqa: F811
    """One recording is shared, so its deleted time is known. The other device's lines were still not compared."""
    beside_shared_time(world)
    client = world.firestore()
    deleted_without_the_step(world, client)
    finish(client)
    world.reload(client)
    world.cards.pop('gone', None)
    row = world.cards['kept']
    assert not row['structured'].get('overview') and row[CLEAN_OF] == [] and CLEANED_AT not in row
    assert marker(client)[UNCHECKED]['blind'] == ['kept']
    assert world.shown() == ('', ''), 'the reader goes on withholding title and summary'


async def test_a_card_that_is_looked_at_again_is_named_once(world, monkeypatch):  # noqa: F811
    beside_shared_time(world, (82, 100, MORE))
    client = world.firestore()
    deleted_without_the_step(world, client)
    marker(client)[UNCHECKED]['unmarked'] = [{'conversation_id': 'gone', 'start': at(14), 'end': at(17)}]
    real = beside._clean
    monkeypatch.setattr(
        beside, '_clean', lambda tx, uid, ref, *a: 1 / 0 if ref.id == 'third' else real(tx, uid, ref, *a)
    )
    for _ in range(2):
        later(client)
        assert finish(client) is False
        assert marker(client)[UNCHECKED]['blind'] == ['kept'] and marker(client)[UNCHECKED]['left'] == ['third']


def third_deleted(world, client):
    world.delete('third', client=client)
    apply_field_deletes(client)
    return kept(client)[CLEAN_OF]


async def test_the_next_deletion_does_not_vouch_for_an_uncompared_card(world):  # noqa: F811
    beside_shared_time(world, (82, 100, MORE))
    client = world.firestore()
    deleted_without_the_step(world, client)
    finish(client)
    assert marker(client)[UNCHECKED]['blind'] == ['kept'] and third_deleted(world, client) == ['third']


@pytest.mark.parametrize('side', ['source', 'target'])
async def test_a_merge_does_not_make_an_uncompared_card_clean(world, side):  # noqa: F811
    two_devices(world, ECHO, (51, 95, OWN))
    client = world.firestore()
    deleted_without_the_step(world, client)
    finish(client)
    other = conversation('other', 0, 30, [('live', 0, 30, MORE)], **{CLEAN_OF: ['gone']})
    other.pop('claims_')
    client.rows[path('conversations', 'other')] = other
    row = {**kept(client), 'id': 'kept'}
    source, target = (row, other) if side == 'source' else (other, row)
    store.transfer_claims('u', [source], target, firestore_client=client)
    assert 'gone' not in (client.rows[path('conversations', target['id'])].get(CLEAN_OF) or [])


def went_into_kept(client):
    """The builder merged a conversation the deletion still names into ``kept``. Only the one that went says so."""
    marker(client)[UNCHECKED].update(left=['late'], blind=[])
    client.rows[path('conversations', 'late')] = {'deleted': True, 'sync_merged_into': 'kept'}


@pytest.mark.parametrize('late', [[], ['gone']], ids=['not compared', 'compared'])
async def test_the_builder_merges_only_cards_that_are_clean_of_the_same_deletions(late):
    window, existing, recordings = _locked_pair()
    existing['early'][CLEAN_OF] = ['gone']
    existing['late'][CLEAN_OF] = late
    merge = refinement.candidate([window], existing, recordings)
    assert (merge is not None) is bool(late)
    existing['early'][CLEAN_OF], existing['late'][CLEAN_OF] = existing['late'][CLEAN_OF], existing['early'][CLEAN_OF]
    assert (refinement.candidate([window], existing, recordings) is not None) is bool(late)


@pytest.mark.parametrize('donor, clean', [(['gone'], ['gone']), ([], []), (None, [])])
async def test_a_card_that_takes_over_a_retired_one_is_clean_of_what_both_are(donor, clean):
    rows = [{'id': 'stays', CLEAN_OF: ['gone', 'other']}, {'id': 'beside', CLEAN_OF: ['gone']}]
    cards = {'goes': {} if donor is None else {CLEAN_OF: donor}}
    build_marks.carry(rows, cards, {'goes': {'deleted': True, 'sync_merged_into': 'stays'}, 'ends': {'deleted': True}})
    assert rows == [{'id': 'stays', CLEAN_OF: clean}, {'id': 'beside', CLEAN_OF: ['gone']}]


async def test_the_commit_of_a_pass_applies_that_rule(monkeypatch):
    written = []
    monkeypatch.setattr(lifecycle, 'commit_v3_projection', lambda *a, **kw: written.extend(a[4]))
    retire = {'goes': {'deleted': True, 'sync_merged_into': 'stays'}}
    service._commit('u', 'token', {}, {'goes': {}}, [{'id': 'stays', CLEAN_OF: ['gone']}], [], retire=retire)
    assert written == [{'id': 'stays', CLEAN_OF: []}]


async def test_a_merge_by_hand_knows_what_the_builder_had_merged_before(world):  # noqa: F811
    two_devices(world, ECHO, (51, 95, OWN))
    client = world.firestore()
    deleted_without_the_step(world, client)
    went_into_kept(client)
    other = conversation('other', 0, 30, [('live', 0, 30, MORE)], **{CLEAN_OF: ['gone']})
    other.pop('claims_')
    client.rows[path('conversations', 'other')] = other
    store.transfer_claims('u', [{**kept(client), 'id': 'kept'}], other, firestore_client=client)
    assert 'gone' not in (client.rows[path('conversations', 'other')].get(CLEAN_OF) or [])


@pytest.mark.parametrize('trace', ['a redirect', 'a redirect on the marker', 'none'])
async def test_the_next_deletion_knows_what_the_builder_had_merged_before(world, trace):  # noqa: F811
    beside_shared_time(world, (82, 100, MORE))
    client = world.firestore()
    deleted_without_the_step(world, client)
    went_into_kept(client)
    if trace != 'a redirect':
        client.rows.pop(path('conversations', 'late'))
    if trace == 'a redirect on the marker':
        client.rows[path('deleted_conversations', 'late')] = {'sync_merged_into': 'kept'}
    assert third_deleted(world, client) == ['third'], 'it says nothing about the earlier one'


@pytest.mark.parametrize('others, vouches', [(1, True), (50, True), (51, False)])
async def test_the_next_deletion_vouches_for_a_card_the_earlier_one_does_not_name(world, others, vouches):  # noqa: F811
    beside_shared_time(world, (82, 100, MORE))
    client = world.firestore()
    deleted_without_the_step(world, client)
    names = [f'elsewhere {number}' for number in range(others)]
    marker(client)[UNCHECKED].update(left=names, blind=[])
    client.rows.update({path('conversations', name): {'v3_recording_ids': ['far']} for name in names})
    assert third_deleted(world, client) == (['gone', 'third'] if vouches else ['third'])


GO = {'finalization_engine': 'go', 'finalization_owner_epoch': 1}


@pytest.mark.parametrize(
    'extra, where',
    [({'backfilled': True}, 'blind'), ({'data_protection_level': 'private'}, 'blind'), (GO, 'left')],
    ids=['backfilled', 'private', 'with Go'],
)
async def test_a_card_this_step_does_not_write_stays_owed_and_makes_no_merge_clean(world, extra, where):  # noqa: F811
    two_devices(world, ECHO, (51, 95, OWN), title=f'The {SECRET}', **extra)
    client = world.firestore()
    world.delete('gone', client=client)
    apply_field_deletes(client)
    assert marker(client)[UNCHECKED][where] == ['kept'] and CLEAN_OF not in kept(client)
    other = conversation('other', 0, 30, [('live', 0, 30, MORE)], **{CLEAN_OF: ['gone']})
    other.pop('claims_')
    client.rows[path('conversations', 'other')] = other
    store.transfer_claims('u', [{**kept(client), 'id': 'kept'}], other, firestore_client=client)
    assert kept(client, 'other')[CLEAN_OF] == []


async def test_a_card_python_gets_back_is_looked_at_then(world):  # noqa: F811
    two_devices(world, ECHO, (51, 95, OWN), title=f'The {SECRET}', **GO)
    client = world.firestore()
    world.delete('gone', client=client)
    apply_field_deletes(client)
    for key in GO:
        kept(client).pop(key)
    later(client)
    assert finish(client) is True
    owed = marker(client)[UNCHECKED]
    assert owed['left'] == [] and owed['blind'] == ['kept'], 'by then the words are gone'


def before_the_step_existed(world, client):
    """``gone`` was deleted by an older version: its marker names nobody."""
    deleted_without_the_step(world, client)
    marker(client).pop(UNCHECKED)
    world.reload(client)
    world.cards.pop('gone', None)


async def test_a_new_deletion_does_not_vouch_for_one_nobody_ever_checked(world):  # noqa: F811
    """The second recording repeats a line at its time. The title stays hidden, as it was."""
    beside_shared_time(world, (82, 100, MORE))
    client = world.firestore()
    before_the_step_existed(world, client)
    assert third_deleted(world, client) == ['third']
    world.reload(client)
    world.cards.pop('third', None)
    world.notes()
    assert world.shown() == ('', '')


@pytest.mark.parametrize('devices', [1, 2])
async def test_a_new_deletion_cleans_up_an_old_one_that_nothing_else_could_repeat(world, devices):  # noqa: F811
    """One recording holds all of it, or no other line was said at the time of the old one."""
    first = (6, 10, MORE) if devices == 1 else (0, 4, MORE)
    gone, own, third, last = (12, 16, GONE), (30, 60, OWN), (62, 66, 'boats are cheaper in spring'), (68, 74, MORE)
    rid = 'live' if devices == 1 else 'mac'
    recordings = [recording('live', first, gone, own, third, *([last] if devices == 1 else []))]
    if devices == 2:
        recordings.append(recording('mac', last, device='mac'))
    claims = {'live': [first[:2], own[:2]]}
    claims.setdefault(rid, []).append(last[:2])
    lines = [('live', *first), ('live', *own), (rid, *last)]
    world.store(
        recordings,
        [
            conversation('gone', 12, 16, [('live', *gone)]),
            conversation('kept', first[0], 74, lines, claims=claims),
            conversation('third', 62, 66, [('live', *third)]),
        ],
    )
    client = world.firestore()
    before_the_step_existed(world, client)
    assert third_deleted(world, client) == ['gone', 'third']


async def test_only_so_many_earlier_deletions_are_cleaned_up_at_once(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(beside, '_MOST_EARLIER', 0)
    beside_shared_time(world, (82, 100, MORE))
    client = world.firestore()
    deleted_without_the_step(world, client)
    marker(client)[UNCHECKED].update(left=[], blind=['another'])
    client.rows[path('conversations', 'another')] = {'v3_recording_ids': ['far']}
    assert third_deleted(world, client) == ['third']


async def test_two_minutes_count_as_the_last_line_when_nobody_knows_it(world):  # noqa: F811
    two_devices(world, (76, 84, MORE), (100, 130, OWN), gone=(0, 50, GONE))
    client = world.firestore()
    kept(client)['started_at'] = at(40)
    for segment in kept(client)['transcript_segments']:
        segment.update(start=segment['start'] + 36, end=segment['end'] + 36)
    deleted_without_the_step(world, client)
    marker(client)[UNCHECKED].pop('last_said', None)
    finish(client)
    assert CLEAN_OF not in kept(client) and marker(client)[UNCHECKED]['blind'] == ['kept']


# ---- a merge by hand at the same moment ---------------------------------------------------------------------


async def test_a_merge_that_read_the_deleted_line_stops(world, monkeypatch):  # noqa: F811
    """``perform_merge_async`` reads the texts, joins them, and gives up here when one has changed since."""
    two_devices(world, ECHO, (51, 95, OWN))
    client = world.firestore()
    read = deepcopy(kept(client))
    joined = {**deepcopy(read), 'id': 'joined'}
    joined.pop('has_transcript_corrections', None)
    monkeypatch.setattr(review_overlay_merge, 'publication', lambda *a: {})
    unchanged = StrictFirestore(require_begun=True)
    unchanged.rows = {**deepcopy(client.rows), path('conversations', 'joined'): deepcopy(joined)}
    assert review_overlay_merge.transfer('u', ['kept'], 'joined', firestore_client=unchanged) is True
    world.delete('gone', client=client)
    apply_field_deletes(client)
    client.rows[path('conversations', 'joined')] = joined
    with pytest.raises(review_store.ReviewConflict, match='Captured speech changed'):
        review_overlay_merge.transfer('u', ['kept'], 'joined', firestore_client=client)


@pytest.mark.parametrize('soon', [True, False], ids=['while the words are known', 'too late'])
async def test_a_deletion_between_the_two_steps_of_a_merge_reaches_the_merged_card(
    world, monkeypatch, soon
):  # noqa: F811
    """The text is taken over, the recordings are not yet. The card that goes is no longer the one to clean."""
    two_devices(world, ECHO, (51, 95, OWN), title=f'The {SECRET}')
    client = world.firestore()
    read = {**deepcopy(kept(client)), 'id': 'kept'}
    client.rows[path('conversations', 'joined')] = {**deepcopy(read), 'id': 'joined', 'v3_recording_ids': []}
    kept(client)['transcript_corrections_moved_to'] = 'joined'
    waits = []

    def the_merge_goes_on(seconds):
        waits.append(seconds)
        if soon:
            store.transfer_claims('u', [read], kept(client, 'joined'), firestore_client=client)
            apply_field_deletes(client)

    monkeypatch.setattr(beside, 'time', SimpleNamespace(sleep=the_merge_goes_on))
    world.commit_deletion('gone', client)
    apply_field_deletes(client)
    assert CLEAN_OF not in kept(client), 'its own text is not what is shown from now on'
    if soon:
        assert len(waits) == 1 and SECRET not in str(kept(client, 'joined')['transcript_segments'])
        assert kept(client, 'joined')[CLEAN_OF] == ['gone'] and UNCHECKED not in marker(client)
        return
    assert len(waits) == beside._MERGE_LOOKS and 'kept' in marker(client)[UNCHECKED]['left']
    store.transfer_claims('u', [read], kept(client, 'joined'), firestore_client=client)
    assert not kept(client, 'joined').get(CLEAN_OF)


# ---- a summary somebody is opening --------------------------------------------------------------------------


@pytest.mark.parametrize('minutes, refused', [(1, True), (-1, False)], ids=['at the model', 'given up'])
async def test_a_summary_being_opened_that_read_the_deleted_title_is_refused(world, minutes, refused):  # noqa: F811
    notes = {'summary_covers_through': None, 'structured': {'title': '', 'overview': ''}}
    apart(world, v3_process_pending=False, v3_notes_written=False)
    world.cards['kept'].update(notes)
    client = world.firestore()
    lease = {'token': 't', 'until': datetime.now(timezone.utc) + timedelta(minutes=minutes)}
    client.rows[path(leases.LEASE_COLLECTION, 'summary-kept')] = lease
    before = deepcopy(kept(client))
    world.delete('gone', client=client)
    apply_field_deletes(client)
    assert (kept(client) != before) is refused
    if refused:
        assert writers._notes_void(kept(client), before['sync_content_revision'])
        assert not kept(client)['v3_process_pending'], 'nothing is owed, the page asks again'


# ---- a deletion that is asked for again ---------------------------------------------------------------------


async def test_a_later_pass_does_not_take_the_time_of_one_line_for_the_time_of_all(world, monkeypatch):  # noqa: F811
    """A line without an id is named by its time. A repeated deletion knows all lines, and ``kept`` is done with."""
    own, said = (10, 50, OWN), [(12, 20, f'a {SECRET} in between'), (55, 70, GONE)]
    world.store(
        [recording('live', own, *said), recording('mac', (22, 30, MORE), (60, 90, MORE), device='mac')],
        [
            conversation('kept', 10, 50, [('live', *own), ('mac', 22, 30, MORE)]),
            conversation('other', 52, 90, [('mac', 60, 90, MORE)]),
            conversation('gone', 12, 70, [('live', *line) for line in said]),
        ],
    )
    client = world.firestore()
    kept(client, 'gone')['transcript_segments'][0].pop('id')
    world.commit_deletion('gone', client)
    apply_field_deletes(client)
    real = beside._clean
    monkeypatch.setattr(
        beside, '_clean', lambda tx, uid, ref, *a: 1 / 0 if ref.id == 'other' else real(tx, uid, ref, *a)
    )
    world.commit_deletion('gone', client)
    world.erase('gone', client)
    assert kept(client)[CLEAN_OF] == ['gone'] and marker(client)[UNCHECKED]['exact']
    notes = {'title': 'Fresh', 'overview': 'Fresh notes', 'sections': []}
    kept(client).update(structured=notes, v3_process_pending=False, summary_covers_through=at(50))
    before = deepcopy(kept(client))
    for _ in range(2):
        later(client)
        assert finish(client) is False
        assert kept(client) == before and 'blind' not in marker(client)[UNCHECKED]
    assert marker(client)[UNCHECKED]['left'] == ['other']


def unreadable(world, client):
    """The first try commits, but cannot read the deleted lines, so their whole time is named."""
    real = beside.decode_row
    with pytest.MonkeyPatch().context() as patch:
        patch.setattr(beside, 'decode_row', lambda uid, s, **kw: 1 / 0 if s.id == 'gone' else real(uid, s, **kw))
        world.commit_deletion('gone', client)
    apply_field_deletes(client)


def two_lines(world, *, owned=True):
    """The deleted conversation spans two lines of one recording, with a living line of the other between them.

    ``owned``: the living one owns the time of the second line too, so no deleted time covers it.
    """
    living = {'live': [(18, 80)] if owned else [(18, 38), (61, 80)]}
    first, second = (0, 15, GONE), (40, 50, f'the {SECRET} costs a fortune')
    between, last = (18, 38, OWN), (61, 80, MORE)
    world.store(
        [recording('live', first, between, second, last)],
        [
            conversation('gone', 0, 50, [('live', *first), ('live', *second)], claims={'live': [(0, 15), (40, 50)]}),
            conversation('kept', 18, 80, [('live', *between), ('live', *last)], claims=living),
        ],
    )


@pytest.mark.parametrize('covered', [True, False], ids=['every line is cut', 'one line has no mark'])
async def test_a_repeated_deletion_gives_the_living_lines_back(world, covered):  # noqa: F811
    two_lines(world, owned=not covered)
    client = world.firestore()
    unreadable(world, client)
    whole = [mark for mark in kept(client).get(UNMARKED) or [] if not mark.get('ids')]
    assert whole, 'the first try could only name the time'
    another = {'conversation_id': 'another', 'start': at(70), 'end': at(71)}
    kept(client)[UNMARKED].append(another)
    kept(client)['v3_process_pending'] = False  # what a notes pass does with a conversation that names a time
    revision = kept(client)['sync_content_revision']
    world.commit_deletion('gone', client)
    world.erase('gone', client)
    assert kept(client)['v3_process_pending'], 'only now can its notes be written'
    assert kept(client)['sync_content_revision'] > revision
    named = kept(client)[UNMARKED]
    assert named.pop(0) == another, 'the time of a line of another deletion stays'
    assert [mark.get('ids') for mark in named] == ([] if covered else [['live-40']]), 'the second one could read it'
    assert kept(client)[CLEAN_OF] == ['gone']
    world.reload(client)
    world.cards.pop('gone', None)
    assert [s['text'] for s in world.view('kept')['transcript_segments']] == [OWN, MORE]
    assert not world.leaks()


async def test_a_repeated_deletion_does_not_name_a_line_that_its_recording_marks(world):  # noqa: F811
    two_lines(world)
    client = world.firestore()
    for _ in range(2):
        world.commit_deletion('gone', client)
        apply_field_deletes(client)
        assert [mark['id'] for mark in client.rows[path('conversations', 'live')][UNREAD_LINES]] == ['live-40']
        assert UNMARKED not in kept(client) and UNCHECKED not in marker(client)


async def test_a_repeated_deletion_that_cannot_read_either_keeps_the_time(world):  # noqa: F811
    two_lines(world)
    client = world.firestore()
    kept(client, 'gone')['transcript_segments'][1]['end'] = 52.0
    unreadable(world, client)
    before = deepcopy(kept(client).get(UNMARKED))
    unreadable(world, client)
    assert before and kept(client).get(UNMARKED) == before


@pytest.mark.parametrize('broken', ['recordings', 'words'])
async def test_a_repeated_deletion_that_reads_only_half_keeps_the_time(world, broken):  # noqa: F811
    """Without the deleted time of the recordings nobody can say which of the read lines are not marked yet."""
    two_lines(world)
    client = world.firestore()
    kept(client, 'gone')['transcript_segments'][1]['end'] = 52.0
    unreadable(world, client)
    before = deepcopy(kept(client).get(UNMARKED))
    if broken == 'words':
        unreadable(world, client)
    else:
        real = StrictFirestoreDocument.get

        def get(self, *args, field_paths=None, **kwargs):
            if field_paths and UNREAD_LINES in field_paths and 'claims' in field_paths:
                raise TimeoutError
            return real(self, *args, field_paths=field_paths, **kwargs)

        with pytest.MonkeyPatch().context() as patch:
            patch.setattr(StrictFirestoreDocument, 'get', get)
            world.commit_deletion('gone', client)
    assert before and kept(client).get(UNMARKED) == before


async def test_a_repeated_deletion_does_not_name_a_line_its_recording_marks(world):  # noqa: F811
    talk_at_once(world)
    client = world.firestore()
    world.delete('gone', client=client, erase=False)
    apply_field_deletes(client)
    assert [mark['id'] for mark in client.rows[path('conversations', 'live')][UNREAD_LINES]] == ['live-12']
    assert not kept(client).get(UNMARKED)
    world.commit_deletion('gone', client)
    apply_field_deletes(client)
    assert not kept(client).get(UNMARKED) and UNCHECKED not in marker(client)


# ---- a deletion that takes the content along ----------------------------------------------------------------


@pytest.fixture
def full_row(monkeypatch):
    """The deleted row is at the size limit: the commit that hides it is refused until its content goes along."""
    commit = conversation_tombstones._commit_delete

    def limited(client, body, *, path):
        before = deepcopy(client.rows)
        result = commit(client, body, path=path)
        if isinstance(body, partial):  # It drops the content.
            return result
        client.rows.clear()
        client.rows.update(before)
        raise InvalidArgument('Document exceeds the maximum allowed size of 1,048,576 bytes')

    monkeypatch.setattr(conversation_tombstones, '_commit_delete', limited)


async def test_a_deletion_that_takes_the_content_along_compares_it_first(world, full_row):  # noqa: F811
    apart(world, title='Lunch')
    client = world.firestore()
    world.commit_deletion('gone', client)
    apply_field_deletes(client)
    assert kept(client, 'gone')['deleted'] and 'structured' not in kept(client, 'gone')
    assert kept(client)['structured']['title'] == 'Lunch' and UNCHECKED not in marker(client)


@pytest.mark.parametrize('looked', [False, True], ids=['nobody compared', 'compared'])
async def test_a_repeat_after_the_content_is_gone_does_not_compare_with_nothing(world, full_row, looked):  # noqa: F811
    two_devices(world, ECHO, (51, 95, OWN), title=f'The {SECRET}')
    client = world.firestore()
    with pytest.MonkeyPatch().context() as patch:
        if not looked:
            patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.commit_deletion('gone', client)
    apply_field_deletes(client)
    owed, clean = marker(client).get(UNCHECKED), list(kept(client).get(CLEAN_OF) or [])
    assert bool(owed) != looked and clean == (['gone'] if looked else [])
    world.commit_deletion('gone', client)
    apply_field_deletes(client)
    assert list(kept(client).get(CLEAN_OF) or []) == clean, 'nobody knows the words any more'
    if owed:
        again = marker(client)[UNCHECKED]
        assert {key: again.get(key) for key in owed if key != 'until'} == {
            k: v for k, v in owed.items() if k != 'until'
        }
        assert again['blind'] == ['kept'] and SECRET not in json.dumps(again, default=str)
    else:
        assert UNCHECKED not in marker(client)


# ---- marks nobody can read ----------------------------------------------------------------------------------


@pytest.mark.parametrize('stored', ['x', [7], [{'conversation_id': 'gone'}], [{'conversation_id': 'gone', 'ids': 'x'}]])
async def test_a_mark_nobody_can_read_hides_nothing_and_stops_no_pass(world, stored):  # noqa: F811
    apart(world, before=False, **{UNMARKED: stored})
    await world.build()
    assert world.view('kept')['transcript_segments'][0]['text'] == OWN
    client = world.firestore()
    world.delete('gone', client=client)
    assert world.view('kept')['transcript_segments'][0]['text'] == OWN and not world.leaks()


# ---- lines without an id ------------------------------------------------------------------------------------


async def test_a_repeated_line_without_an_id_is_named_by_its_time(world):  # noqa: F811
    two_devices(world, ECHO, (30, 45, MORE), (51, 95, OWN), gone=(0, 50, f'{GONE} and the {SECRET} too'))
    client = world.firestore()
    kept(client)['transcript_segments'][0].pop('id')
    world.delete('gone', client=client)
    (mark,) = world.cards['kept'][UNMARKED]
    assert mark == {'conversation_id': 'gone', 'start': at(20), 'end': at(25)}
    assert [s['text'] for s in world.view('kept')['transcript_segments']] == [MORE, OWN] and not world.leaks()


async def test_a_line_without_an_id_stays_named_where_the_text_is_not_rewritten(world, monkeypatch):  # noqa: F811
    """Text stored in parts keeps the line, so its time has to hide it."""
    two_devices(world, ECHO, (30, 45, MORE), (51, 95, OWN), gone=(0, 50, f'{GONE} and the {SECRET} too'))
    client = world.firestore()
    lines, real = kept(client)['transcript_segments'], beside.decode_row
    lines[0].pop('id')
    kept(client)['transcript_segments'] = {'parts': 2}

    def decode(uid, snapshot, *, data=None, **kwargs):
        if data and isinstance(data.get('transcript_segments'), dict):
            data['transcript_segments'] = lines
        return real(uid, snapshot, data=data, **kwargs)

    monkeypatch.setattr(beside, 'decode_row', decode)
    world.commit_deletion('gone', client)
    apply_field_deletes(client)
    assert kept(client)['transcript_segments'] == {'parts': 2}
    assert kept(client)[UNMARKED] == [{'conversation_id': 'gone', 'start': at(20), 'end': at(25)}]


@pytest.mark.parametrize('another', [False, True], ids=['alone', 'beside a line with an id'])
async def test_a_deleted_line_without_an_id_is_named_by_its_time(world, another):  # noqa: F811
    """It lies in time the living conversation owns, so no deleted time covers it, and no recording can mark it."""
    talk_at_once(world)
    client = world.firestore()
    segments = kept(client, 'gone')['transcript_segments']
    segments[0].pop('id')
    if another:
        segments.insert(1, {'id': 'live-25', 'text': f'one more {SECRET}', 'is_user': True, 'start': 13.0, 'end': 18.0})
    world.delete('gone', client=client)
    assert world.cards['kept'][UNMARKED] == [{'conversation_id': 'gone', 'start': at(12), 'end': at(20)}]
    marks = client.rows[path('conversations', 'live')].get(UNREAD_LINES) or []
    assert [mark['id'] for mark in marks] == (['live-25'] if another else [])


def as_stored(row, level):
    """The row as production keeps it: no list of lines, but packed text or bytes."""
    row = {key: value for key, value in row.items() if key != 'claims_'}
    stored = conversations_db.encode_conversation_for_write('u', {**row, 'data_protection_level': level}, level)
    assert not isinstance(stored['transcript_segments'], list)
    return stored


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('side', ['source', 'target'])
@pytest.mark.parametrize('last_line, clean', [(50, True), (62, False)])
async def test_a_merge_taken_up_again_reads_the_lines_of_a_stored_row(
    world, level, side, last_line, clean
):  # noqa: F811
    """Its worker was lost, so it gets the rows as they are stored. A line can run past the end of its conversation."""
    compared = conversation('compared', 60, 95, [('live', 70, 95, OWN)], **{CLEAN_OF: ['gone', 'far']})
    not_named = conversation('not named', 10, 55, [('live', 10, last_line, MORE)], **{CLEAN_OF: ['far']})
    cut = {'conversation_id': 'gone', 'start': at(60), 'end': at(65)}
    world.store([{**recording('live', (10, 95, OWN)), 'deleted_spans': [cut]}], [compared, not_named])
    client = world.firestore()
    rows = [as_stored(row, level) for row in (compared, not_named)]
    client.rows.update({path('conversations', row['id']): deepcopy(row) for row in rows})
    source, target = rows if side == 'target' else rows[::-1]
    for _ in range(2):  # and again after another loss
        store.transfer_claims('u', [source], {'id': target['id']}, resumed=True, firestore_client=client)
        assert sorted(kept(client, target['id'])[CLEAN_OF]) == (['far', 'gone'] if clean else ['far'])
    assert kept(client, source['id'])['v3_claims_transferred_to'] == target['id']


@pytest.mark.parametrize('end, clean', [(55, False), (60, True)])
async def test_a_source_whose_text_is_already_erased_counts_as_two_minutes_longer(world, end, clean):  # noqa: F811
    compared = conversation('compared', 200, 230, [('live', 200, 230, OWN)], **{CLEAN_OF: ['gone']})
    erased = conversation('erased', 10, end, [('live', 10, end, MORE)])
    erased.update(transcript_segments=b'nothing to read', transcript_segments_compressed=True)
    first = 174 if not clean else 180
    cut = {'conversation_id': 'gone', 'start': at(first), 'end': at(190)}
    world.store([{**recording('live', (10, 230, OWN)), 'deleted_spans': [cut]}], [compared, erased])
    client = world.firestore()
    store.transfer_claims('u', [erased], {'id': 'compared'}, resumed=True, firestore_client=client)
    assert kept(client, 'compared')[CLEAN_OF] == (['gone'] if clean else [])


async def test_a_transcript_outside_the_row_is_fetched_and_the_transfer_starts_again(world, monkeypatch):  # noqa: F811
    from database import transcript_pointer

    compared = conversation('compared', 70, 95, [('live', 70, 95, OWN)], **{CLEAN_OF: ['gone']})
    far = conversation('far', 10, 55, [('live', 10, 62, MORE)])
    cut = {'conversation_id': 'gone', 'start': at(60), 'end': at(65)}
    world.store([{**recording('live', (10, 95, OWN)), 'deleted_spans': [cut]}], [compared, far])
    client = world.firestore()
    pointer, lines, fetched = {'blob': 'x'}, far['transcript_segments'], []
    monkeypatch.setattr(transcript_pointer, '_ref', lambda uid, stored: 'x')
    monkeypatch.setattr(transcript_pointer, '_memo_key', lambda uid, ref: ref)
    monkeypatch.setattr(transcript_pointer, '_document_key', lambda uid, ref: ref)
    monkeypatch.setattr(transcript_pointer, 'preload_pointer', lambda uid, stored: fetched.append(stored))

    def decode(uid, stored, compressed):
        if not fetched:
            raise transcript_pointer.TranscriptPointerUnloaded(uid, stored)
        return lines

    monkeypatch.setattr(conversations_db, 'decode_transcript_segments_verified', decode)
    source = {**far, 'transcript_segments': pointer}
    store.transfer_claims('u', [source], {'id': 'compared'}, resumed=True, firestore_client=client)
    assert fetched == [pointer] and kept(client, 'compared')[CLEAN_OF] == []


# ---- a conversation that is left over, and nobody can tell where it went --------------------------------------


def three_beside(world, **fields):
    """On one recording: ``near`` three minutes before the deleted conversation, and ``other`` right after it."""
    early, gone, late = (0, 30, 'boats are cheaper in spring'), (210, 260, GONE), (262, 300, MORE)
    world.store(
        [recording('live', early, gone, late)],
        [
            conversation('gone', 210, 260, [('live', *gone)]),
            conversation('near', 0, 30, [('live', *early)], **fields),
            conversation('other', 262, 300, [('live', *late)]),
        ],
    )
    return world.firestore()


@pytest.mark.parametrize('trace', ['none', 'a marker without a target'])
@pytest.mark.parametrize('stops', [False, True], ids=['the look ends', 'the look breaks off'])
async def test_a_card_that_was_compared_keeps_its_notes_when_another_is_lost(
    world, monkeypatch, trace, stops
):  # noqa: F811
    """``other`` is being merged by hand during the deletion, so it stays on the marker. Then its row is gone."""
    client = three_beside(world, apps_results=[{'app_id': 'template', 'content': 'made once'}])
    kept(client, 'other').update(transcript_corrections_moved_to='joined', v3_process_pending=True)
    monkeypatch.setattr(beside.time, 'sleep', lambda seconds: None)
    before = deepcopy(kept(client, 'near'))

    def broken_off(*_args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        if stops:
            patch.setattr(beside, '_clean', broken_off)
            with pytest.raises(KeyboardInterrupt):
                world.delete('gone', client=client)
        else:
            world.delete('gone', client=client)
    owed = marker(client)[UNCHECKED]
    assert owed['left'] == ['other'] and owed['compared'] == ['near'] and kept(client, 'near') == before
    assert SECRET not in json.dumps(owed, default=str)
    client.rows.pop(path('conversations', 'gone'), None)
    later(client)
    # ``joined`` has the lines by now, and ``other`` is still there. This look no longer knows the words.
    row = {**deepcopy(kept(client, 'other')), 'id': 'joined'}
    row.pop('transcript_corrections_moved_to')
    client.rows[path('conversations', 'joined')] = row
    assert finish(client) is False
    assert marker(client)[UNCHECKED]['compared'] == ['near'] and kept(client, 'near') == before
    client.rows.pop(path('conversations', 'other'))
    kept(client, 'live')['claims'][-1]['conversation_id'] = 'joined'
    if trace != 'none':
        client.rows[path('deleted_conversations', 'other')] = {'kept_by_merge': True}
    later(client)
    assert finish(client) is True and kept(client, 'near') == before
    assert not kept(client, 'joined')['structured'].get('title'), 'nobody compared this one'
    assert UNCHECKED not in marker(client)


@pytest.mark.parametrize('left, seen', [(['other'], ['other']), (['lost'], ['near', 'other'])])
async def test_a_card_nobody_compared_is_looked_at_only_when_another_is_lost(world, left, seen):  # noqa: F811
    """The same, but the request ended before the comparison: the marker names none that was compared."""
    client = three_beside(world)
    deleted_without_the_step(world, client)
    marker(client)[UNCHECKED]['left'] = left
    titles = {cid: kept(client, cid)['structured']['title'] for cid in ('near', 'other')}
    assert all(titles.values())
    finish(client)
    assert [cid for cid in titles if kept(client, cid)['structured'].get('title') != titles[cid]] == seen
    assert [cid for cid in titles if kept(client, cid).get(CLEAN_OF) == ['gone']] == seen
    assert 'compared' not in marker(client).get(UNCHECKED, {})


async def test_more_conversations_than_are_read_stay_unchecked_when_none_shares_the_recording(
    world, monkeypatch
):  # noqa: F811
    two_devices(world, (51, 95, OWN))
    client = world.firestore()
    deleted_without_the_step(world, client)
    with monkeypatch.context() as full:
        full.setattr(store, 'overlapping', lambda *a, **kw: None)
        assert finish(client) is False
    assert 'left' not in marker(client)[UNCHECKED]
