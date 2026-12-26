"""A deleted conversation that several recordings plan again: they wait together and the owner's other recordings go on."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

import pytest

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_derived_budget import claim, derived
from tests.unit.test_conversations_v3_head_set_aside import (  # noqa: F401 -- fixtures
    BUDGET,
    DELETED,
    LIST,
    PASSES,
    WHY,
    budget_group,
    frozen,
    ripen,
    switched_on,
)
from tests.unit.test_conversations_v3_review import AT, source
from tests.unit.test_conversations_v3_size_quarantine import C, LEASE, hold, lease, owner  # noqa: F401
from utils.conversations.v3 import service

WORDS = {
    'a': 'we should repaint the kitchen before the winter starts',
    'b': 'the train to the coast leaves early on saturday morning',
    'c': 'my sister asked about the garden fence and the gate',
    'e': 'please remember the invoice for the new office chairs',
}
DELETED_WORDS = (
    'the doctor said the results will arrive on tuesday',
    'nobody else should hear about the hospital appointment',
    'i will call the insurance company about the treatment',
)
KEPT_WORDS = 'afterwards we talked about tickets for the summer concert'
MARKERS = '/users/u/deleted_conversations/'


def recording(rows, rid, seconds, said=None, **updates):
    """A waiting recording that starts ``seconds`` after AT; ``said`` is (offset, words) of ten-second lines."""
    start = AT + timedelta(seconds=seconds)
    said = said or [(0, WORDS[rid])]
    rows[C + rid] = source(
        rid,
        **{
            'started_at': start,
            'finished_at': start + timedelta(seconds=said[-1][0] + 10),
            'v3_pending_since': start,
            'transcript_segments': [{'text': text, 'start': at, 'end': at + 10} for at, text in said],
            **updates,
        },
    )


def delete_conversation(rows, seconds=0):
    """The owner deleted the conversation that began here: its card is gone and its marker stays."""
    start = AT + timedelta(seconds=seconds)
    cid = str(uuid5(NAMESPACE_URL, f'v3:u:{start.isoformat()}'))
    rows[MARKERS + cid] = {'conversation_id': cid}
    return cid


def interval(cid, start, end):
    return {'conversation_id': cid, 'start': AT + timedelta(seconds=start), 'end': AT + timedelta(seconds=end)}


@pytest.fixture
def real(frozen, budget_group, monkeypatch):  # noqa: F811
    """The builder's pass with the real commit. ``a`` waits at AT and ``c``, unrelated, six hours later."""
    rows, lease_row = frozen.rows, frozen.rows[LEASE]
    rows.clear()
    rows[LEASE] = lease_row
    recording(rows, 'a', 0)
    recording(rows, 'c', 6 * 3600)
    monkeypatch.setattr(store, 'DERIVED_LIMIT', 1024)
    monkeypatch.setattr(store, 'encrypt', lambda value, uid: value)
    monkeypatch.setattr(store, 'decrypt', lambda value, uid: value)
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', lambda row, *a, **kw: deepcopy(row))
    monkeypatch.setattr(
        store,
        'decode_row',
        lambda uid, snap: {**snap.to_dict(), '_v3_revision': snap.update_time} if snap.exists else None,
    )
    frozen.refusals = []

    def commit(uid, token, recordings, existing, planned, cache, **kw):
        try:
            return store.commit_projection(
                uid, token, recordings, existing, planned, cache, firestore_client=frozen.strict, **kw
            )
        except service.Conflict as error:
            frozen.refusals.append((str(error), error.head, error.feeders, error.group))
            raise

    monkeypatch.setattr(service, '_commit', commit)
    return frozen


def cards(rows):
    return sorted(tuple(row['v3_recording_ids']) for key, row in rows.items() if key.startswith(C) and is_card(row))


def is_card(row):
    return bool(row.get('v3_derived'))


def owed(rows):
    return {key[len(C) :] for key, row in rows.items() if key.startswith(C) and row.get('v3_pending')}


def outside_recordings(rows):
    """Everything stored that is not a recording: the cards that the list, the text and the search are read from, and
    the lease with its caches."""
    return repr({key: row for key, row in rows.items() if not (key.startswith(C) and row.get('recording'))})


async def refused_run(real):
    """Five refusals in a row, the first of them 75 minutes before the fifth."""
    outcomes = await real.run(PASSES - 1)
    if real.rows[LEASE].get(store.BLOCKED_HEAD_FIELD):
        ripen(real.rows[LEASE])
    outcomes += await real.run(1)
    assert outcomes == ['blocked'] * PASSES
    assert {reason for reason, *_ in real.refusals} == {DELETED}
    return real.rows[LEASE]


TALKS = {'one of twenty seconds later': 30, 'one that overlaps with other words': 5}


async def test_a_single_recording_is_held_alone_as_before(real):
    dead = delete_conversation(real.rows)
    held = await refused_run(real)
    assert real.refusals[-1] == (DELETED, 'a', ('a',), ()) and held[LIST] == ['a']
    assert await service.reconcile('u') == 'committed'
    assert cards(real.rows) == [('c',)] and owed(real.rows) == {'a'} and C + dead not in real.rows


@pytest.mark.parametrize('seconds', TALKS.values(), ids=TALKS.keys())
async def test_all_recordings_of_the_deleted_talk_are_held_and_the_independent_one_lands_once(real, seconds):
    recording(real.rows, 'b', seconds)
    dead = delete_conversation(real.rows)
    before = {rid: deepcopy(real.rows[C + rid]) for rid in 'ab'}
    held = await refused_run(real)
    assert held[LIST] == ['a', 'b'] and real.refusals[-1][3] == ('a', 'b')
    assert await service.reconcile('u') == 'committed'
    await service.reconcile('u')
    assert cards(real.rows) == [('c',)] and owed(real.rows) == {'a', 'b'} and C + dead not in real.rows
    assert {rid: real.rows[C + rid] for rid in 'ab'} == before


async def test_two_deleted_talks_are_held_one_after_the_other(real):
    recording(real.rows, 'b', 7200)
    delete_conversation(real.rows), delete_conversation(real.rows, 7200)
    assert (await refused_run(real))[LIST] == ['a']
    assert (await refused_run(real))[LIST] == ['a', 'b']
    assert await service.reconcile('u') == 'committed' and cards(real.rows) == [('c',)]


@pytest.mark.parametrize('case', ['recording', 'claimed', 'full', 'edited', 'unreadable', 'half a day'])
async def test_when_the_recordings_of_the_talk_are_not_certain_nothing_is_released(
    real, budget_group, monkeypatch, case
):
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    if case == 'recording':  # Still going on: its end is not known.
        recording(real.rows, 'e', 45, status='in_progress')
    elif case == 'claimed':  # b is also on a conversation the owner has.
        start = AT + timedelta(seconds=35)
        real.rows[C + 'b']['claims'] = [claim('live', start, 5)]
        real.rows[C + 'live'] = derived('live', start, 5, ['b'])
    elif case == 'half a day':  # Longer than one look at the recordings around it covers.
        real.rows[C + 'b'].update(finished_at=AT + timedelta(hours=13))
    elif case == 'full':
        monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 1)
    elif case == 'edited':
        budget_group['b'] = datetime.now(timezone.utc)
    else:
        recording(real.rows, 'e', 45, data_protection_level='private')
    held = await refused_run(real)
    assert not held.get(LIST) and store.backoff_state('u')[0] > datetime.now(timezone.utc)
    assert 'c' in owed(real.rows) and ('c',) not in cards(real.rows)


@pytest.mark.parametrize('missing', [None, 'settled', 'gone'])
async def test_every_recording_of_the_talk_has_to_be_found_waiting(real, missing):
    """The park names them after the commit was refused: one can be placed or erased in between."""
    recording(real.rows, 'b', 30)
    for rid in 'ab':
        real.rows[C + rid]['v3_pending_since'] = AT
    if missing == 'settled':
        real.rows[C + 'b']['v3_pending'] = False
    elif missing == 'gone':
        del real.rows[C + 'b']
    recording(real.rows, 'e', 5)  # Its minutes are those of a, so that there is a group without b too.
    for _ in range(PASSES - 1):
        store.record_blocked('u', 'token', DELETED, head='a', group=('a', 'b'))
    ripen(real.rows[LEASE])
    store.record_blocked('u', 'token', DELETED, head='a', group=('a', 'b'))
    assert (real.rows[LEASE].get(LIST) or []) == ([] if missing else ['a', 'e', 'b'])


async def test_a_recording_without_a_time_neither_joins_the_talk_nor_stops_the_rest(real):
    recording(real.rows, 'b', 30)
    recording(real.rows, 'e', 45)
    real.rows[C + 'e'].update(started_at=None)
    delete_conversation(real.rows)
    assert (await refused_run(real))[LIST] == ['a', 'b']
    await service.reconcile('u')
    assert ('c',) in cards(real.rows) and not any('e' in card for card in cards(real.rows))


async def test_a_late_recording_of_the_same_minutes_waits_with_the_talk(real):
    """It can hold the same words, so it is not planned without them."""
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    await refused_run(real)
    recording(real.rows, 'e', 35, v3_pending_since=datetime.now(timezone.utc))
    await real.run(3)
    assert cards(real.rows) in ([], [('c',)]) and {'a', 'b', 'e'} <= owed(real.rows)
    assert set(real.rows[LEASE][WHY].values()) == {store.PULLED_BACK}


@pytest.mark.parametrize('seconds', [-60, 60])
async def test_a_late_recording_beside_the_talk_gets_a_card_without_the_deleted_words(real, seconds):
    """One minute before it, the whole talk would get another id and the deleted words would be shown again."""
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    await refused_run(real)
    recording(real.rows, 'e', seconds, v3_pending_since=datetime.now(timezone.utc))
    await real.run(3)
    assert cards(real.rows) == [('c',), ('e',)] and owed(real.rows) == {'a', 'b'}
    shown = outside_recordings(real.rows)
    assert WORDS['e'] in shown and not any(WORDS[rid] in shown for rid in 'ab')


async def test_the_talk_is_held_from_its_first_recording_on_whatever_the_ids_are(real):
    del real.rows[C + 'a']
    recording(real.rows, 'z', 0, [(0, WORDS['a'])])
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    assert (await refused_run(real))[LIST] == ['z', 'b'] and real.refusals[-1][3] == ('z', 'b')
    assert await service.reconcile('u') == 'committed' and cards(real.rows) == [('c',)]


async def also_held(real):
    """The deleted talk of a and b is held, and so is g of twelve hours later, for its size."""
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    held = await refused_run(real)
    recording(real.rows, 'g', 12 * 3600, [(0, 'the bicycle needs new brakes and a second light')])
    held[LIST], held[WHY] = [*held[LIST], 'g'], {**held[WHY], 'g': BUDGET}
    held[store.SIZE_QUARANTINE_AT_FIELD] = {**held[store.SIZE_QUARANTINE_AT_FIELD], 'g': datetime.now(timezone.utc)}
    return held


async def test_a_recording_that_meets_another_held_one_does_not_bring_the_deleted_talk_back(real):
    held = await also_held(real)
    recording(real.rows, 'e', 12 * 3600 + 5, v3_pending_since=datetime.now(timezone.utc))
    await real.run(3)
    assert cards(real.rows) == [('c',), ('g', 'e')] and owed(real.rows) == {'a', 'b'}
    assert held[WHY]['a'] == held[WHY]['b'] == DELETED


@pytest.mark.parametrize('deleted', [True, False])
async def test_a_recording_that_meets_the_deleted_talk_does_not_bring_other_held_ones_back(real, deleted):
    held = await also_held(real)
    if not deleted:  # The talk may be shown again, so this pass is saved.
        del real.rows[next(key for key in real.rows if key.startswith(MARKERS))]
    recording(real.rows, 'e', 35, v3_pending_since=datetime.now(timezone.utc))
    await real.run(3)
    assert held[LIST][-1:] == ['g'] and held[WHY]['g'] == BUDGET and 'g' in owed(real.rows)
    if deleted:
        assert held[WHY]['a'] == held[WHY]['b'] == store.PULLED_BACK and cards(real.rows) in ([], [('c',)])
    else:
        assert cards(real.rows) == [('a', 'b', 'e'), ('c',)] and owed(real.rows) == {'g'}


@pytest.mark.parametrize('case', ['a card the owner has', 'a neighbour'])
def test_a_deleted_id_that_is_not_the_plan_s_own_names_no_group(case):
    row = {**derived('dead', AT, 5, ['a', 'b']), 'started_at': AT}
    rows, existing = ([row], {'dead': row}) if case == 'a card the owner has' else ([], {})
    assert store._deleted_group({'dead'}, rows, existing, {}) == ()
    assert set(store._deleted_group({'dead'}, [row], {}, {})) == {'a', 'b'}


@pytest.mark.parametrize('writes', [store.BATCH_MAX_WRITES, 5], ids=['one batch', 'a batch for each card'])
async def test_a_recording_that_the_talk_shares_with_another_one_brings_that_one_along(real, monkeypatch, writes):
    """b holds the end of the deleted talk and the start of the next, which d goes on with."""
    monkeypatch.setattr(store, 'BATCH_MAX_WRITES', writes)
    WORDS_D = 'and that is how the holiday plan for the lake came about'
    recording(real.rows, 'b', 30, [(0, WORDS['b']), (3000, WORDS['e'])])
    recording(real.rows, 'd', 3100, [(0, WORDS_D)])
    delete_conversation(real.rows)
    held = await refused_run(real)
    assert real.refusals[-1][3] == ('a', 'b', 'd') and held[LIST] == ['a', 'b', 'd']
    assert await service.reconcile('u') == 'committed' and cards(real.rows) == [('c',)]


async def test_the_talk_comes_back_once_when_its_marker_is_gone_and_the_hold_is_over(real):
    recording(real.rows, 'b', 30)
    dead = delete_conversation(real.rows)
    await refused_run(real)
    assert await service.reconcile('u') == 'committed'
    del real.rows[MARKERS + dead]
    await service.reconcile('u')
    assert cards(real.rows) == [('c',)]
    real.rows[LEASE].update(hold('a', 'b', ago=store.SIZE_QUARANTINE_HOLD))
    await service.reconcile('u')
    await service.reconcile('u')
    assert cards(real.rows) == [('a', 'b'), ('c',)] and owed(real.rows) == set()


async def test_another_conversation_deleted_meanwhile_does_not_return_either(real):
    recording(real.rows, 'b', 30)
    first = delete_conversation(real.rows)
    await refused_run(real)
    second = delete_conversation(real.rows, 6 * 3600)
    assert await service.reconcile('u') == 'blocked'
    assert cards(real.rows) == [] and not {C + first, C + second} & real.rows.keys()


async def test_after_a_day_the_talk_is_refused_once_and_held_again(real):
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    await refused_run(real)
    assert await service.reconcile('u') == 'committed'
    real.rows[LEASE].update(hold('a', 'b', ago=store.SIZE_QUARANTINE_HOLD))
    assert await real.run(1) == ['blocked'] and store.size_quarantined('u') == {'a', 'b'}


def erased(rows, rid, seconds, words, dead):
    """A recording of the deleted conversation whose sound the clean-up has erased."""
    recording(rows, rid, seconds, [(0, words)], v3_pending=False, deleted=True, v3_audio_erased=True, claims=[])
    rows[C + rid]['deleted_spans'] = [interval(dead, seconds, seconds + 10)]


def copy_of_it_all(rows, marks):
    """The phone's own copy of the talk, sent later: three deleted lines, then speech that nobody deleted."""
    said = [(at * 60, text) for at, text in enumerate((*DELETED_WORDS, KEPT_WORDS))]
    recording(rows, 'a', 0, said, deleted_spans=marks)


async def test_a_deleted_conversation_and_its_two_erased_recordings_never_come_back(real):
    """The copy carries the mark of one part only, so it plans the deleted conversation again."""
    dead = delete_conversation(real.rows)
    erased(real.rows, 'x', 0, DELETED_WORDS[0], dead)
    erased(real.rows, 'y', 60, DELETED_WORDS[1], dead)
    copy_of_it_all(real.rows, [interval(dead, 60, 70)])
    recording(real.rows, 'b', 125)
    before = {rid: deepcopy(real.rows[C + rid]) for rid in 'abxy'}
    assert (await refused_run(real))[LIST] == ['a', 'b']
    assert await service.reconcile('u') == 'committed'
    await service.reconcile('u')
    assert cards(real.rows) == [('c',)] and C + dead not in real.rows
    assert not any(words in outside_recordings(real.rows) for words in DELETED_WORDS)
    # Speech of the same time that nobody deleted is not lost: its recordings are unchanged and still owed.
    assert {rid: real.rows[C + rid] for rid in 'abxy'} == before and owed(real.rows) == {'a', 'b'}


async def test_the_speech_beside_a_deleted_conversation_is_shown_once_its_copy_has_every_mark(real):
    dead = delete_conversation(real.rows)
    erased(real.rows, 'x', 0, DELETED_WORDS[0], dead)
    copy_of_it_all(real.rows, [interval(dead, 0, 130)])
    for _ in range(3):
        await service.reconcile('u')
    assert cards(real.rows) == [('a',), ('c',)] and owed(real.rows) == set() and C + dead not in real.rows
    shown = outside_recordings(real.rows)
    assert KEPT_WORDS in shown and not any(words in shown for words in DELETED_WORDS)


@pytest.mark.parametrize('marked', [0, 1, 2])
async def test_one_mark_of_three_deleted_conversations_does_not_release_the_other_two(real, marked):
    ids = [delete_conversation(real.rows, seconds) for seconds in (0, 3600, 7200)]
    said = [(at * 3600, text) for at, text in enumerate(DELETED_WORDS)] + [(4 * 3600, KEPT_WORDS)]
    recording(real.rows, 'a', 0, said, deleted_spans=[interval(ids[marked], marked * 3600, marked * 3600 + 10)])
    before = deepcopy(real.rows[C + 'a'])
    assert (await refused_run(real))[LIST] == ['a']
    assert await service.reconcile('u') == 'committed'
    assert cards(real.rows) == [('c',)] and not {C + cid for cid in ids} & real.rows.keys()
    assert not any(words in outside_recordings(real.rows) for words in DELETED_WORDS)
    assert real.rows[C + 'a'] == before and owed(real.rows) == {'a'}
