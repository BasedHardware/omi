"""A deleted conversation that several recordings plan again: they wait together and the owner's other recordings go on."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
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
from utils.conversations.v3 import metrics, refused_talks, service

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
    frozen.refusals, frozen.revisions = [], budget_group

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
        wait = store.HEAD_SET_ASIDE_SPAN + timedelta(seconds=1)
        for key, row in real.rows.items():  # What arrived just before the first of them has waited as long.
            if key.startswith(C) and row.get('v3_pending_since') and row['v3_pending_since'] > AT + wait:
                row['v3_pending_since'] -= wait
                real.revisions[key[len(C) :]] = row['v3_pending_since']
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
    held = await refused_run(real)
    assert sorted(held[LIST]) == ['a', 'b', 'e'] and set(held[WHY].values()) == {DELETED}
    assert len(set(held[store.SIZE_QUARANTINE_AT_FIELD].values())) == 1  # They come back together too.
    await real.run(3)
    assert cards(real.rows) == [('c',)] and owed(real.rows) == {'a', 'b', 'e'}


@pytest.mark.parametrize('said', [(20, WORDS['a']), (30, WORDS['e'])], ids=['the same words', 'other words'])
async def test_a_recording_that_began_in_silence_before_the_talk_waits_with_it(real, said):
    recording(real.rows, 'e', -20, [said])
    delete_conversation(real.rows)
    assert sorted((await refused_run(real))[LIST]) == ['a', 'e']
    await real.run(3)
    assert cards(real.rows) == [('c',)] and owed(real.rows) == {'a', 'e'}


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


async def test_another_refusal_that_reads_the_talk_ends_its_hold_as_before(real):
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    held = await refused_run(real)
    recording(real.rows, 'e', 35)
    assert store.record_blocked('u', 'token', BUDGET, head='e', pulled=('a', 'b'), firestore_client=real.strict)
    assert held[WHY]['a'] == held[WHY]['b'] == store.PULLED_BACK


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
        assert held[WHY]['a'] == held[WHY]['b'] == DELETED and cards(real.rows) in ([], [('c',)])
    else:
        assert cards(real.rows) == [('a', 'b', 'e'), ('c',)] and owed(real.rows) == {'g'}


@pytest.mark.parametrize('case', ['a card the owner has', 'a neighbour'])
def test_a_deleted_id_that_is_not_the_plan_s_own_names_no_group(case):
    row = {**derived('dead', AT, 5, ['a', 'b']), 'started_at': AT}
    rows, existing = ([row], {'dead': row}) if case == 'a card the owner has' else ([], {})
    assert store._deleted_group({'dead'}, rows, existing, {}) == ()
    assert set(store._deleted_group({'dead'}, [row], {}, {})) == {'a', 'b'}


def planned_row(cid, seconds, rids):
    start = AT + timedelta(seconds=seconds)
    return {'id': cid, 'started_at': start, 'finished_at': start + timedelta(seconds=9), 'v3_recording_ids': rids}


def waiting(**spans):
    """Recordings by id, from (start, end) in seconds. ``landed`` is on a card already."""
    return {
        rid: {
            'started_at': AT + timedelta(seconds=start),
            'finished_at': AT + timedelta(seconds=end),
            'status': 'completed',
            'v3_pending': rid != 'landed',
        }
        for rid, (start, end) in spans.items()
    }


def test_the_group_takes_everything_that_would_bring_it_back():
    """What shares a planned card with it, whatever shares one with that, and what is said at the same time."""
    rows = [planned_row('dead', 0, ['a', 'b']), planned_row('n', 60, ['b', 'd']), planned_row('m', 99, ['d', 'f'])]
    alone = waiting(a=(0, 9), b=(40, 60), d=(200, 300), f=(400, 500), far=(9000, 9100))
    assert store._deleted_group({'dead'}, rows, {}, alone) == ('a', 'b', 'd', 'f')
    # e begins before a and says nothing new, z meets only e, and landed waits for nothing.
    meeting = {**alone, **waiting(e=(-60, 5), z=(-90, -55), landed=(1, 2))}
    assert store._deleted_group({'dead'}, rows, {}, meeting) == ('z', 'e', 'a', 'b', 'd', 'f')


@pytest.mark.parametrize(
    'case, head, group',
    [
        ('only taken words', 'a', ('a',)),
        ('its own id', 'b', ()),
        ('its own id and taken words', 'b', ()),
        ('taken words that may be shown again', 'b', ()),
        ('its own id and a neighbour', None, ()),
    ],
)
def test_a_refusal_names_the_recordings_behind_it(case, head, group):
    recordings = waiting(a=(0, 9), b=(40, 60), d=(200, 300))
    rows = [planned_row('dead' if case != 'only taken words' else 'n', 40, ['b']), planned_row('m', 200, ['d'])]
    returning = {
        'only taken words': {'dead': {'a'}},
        'its own id and taken words': {'dead': {'a'}},
        'taken words that may be shown again': {'other': {'d'}},
    }.get(case, {})
    gone = {'dead', 'neighbour'} if case == 'its own id and a neighbour' else {'dead'}
    error = store._deleted_conflict(gone, returning, rows, rows, {}, recordings)
    assert (error.head, error.group) == (head, group)
    fed = {'only taken words': ('a',), 'its own id and taken words': ('a', 'b'), 'its own id and a neighbour': ()}
    assert error.feeders == fed.get(case, ('b',))
    assert set(error.refused) == ({'b'} if case != 'only taken words' else set())


def test_a_recording_beside_the_whole_talk_is_found(real):
    """a goes on after b has ended, and e meets only the end of a."""
    real.rows[C + 'a']['finished_at'] = AT + timedelta(seconds=100)
    recording(real.rows, 'b', 20)
    recording(real.rows, 'e', 105)
    check = lambda talk: store._head_check(real.strict, 'u', 'a', revisions={}, extend=True, talk=frozenset(talk))
    assert check('ab')[0::2] == ('overlap', ('b', 'e'))
    assert check('abx')[0] == 'unproven'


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
    assert set(real.rows[LEASE][refused_talks.FIELD]) == {'a', 'b'}  # c landed without them.
    del real.rows[MARKERS + dead]
    await service.reconcile('u')
    assert cards(real.rows) == [('c',)]
    real.rows[LEASE].update(hold('a', 'b', ago=store.SIZE_QUARANTINE_HOLD))
    await service.reconcile('u')
    await service.reconcile('u')
    assert cards(real.rows) == [('a', 'b'), ('c',)] and owed(real.rows) == set()
    assert real.rows[LEASE][refused_talks.FIELD] == {}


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


@pytest.fixture
def today(real, budget_group, monkeypatch):
    """The same two hours ago: a card of today still takes late speech, one of AT does not."""
    monkeypatch.setitem(globals(), 'AT', datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2))
    recording(real.rows, 'a', 0)
    recording(real.rows, 'c', -6 * 3600)
    budget_group.update(dict.fromkeys('ab', AT + timedelta(minutes=1)))
    return real


def arrives(real, rid, seconds, said=None, **updates):
    recording(real.rows, rid, seconds, said, v3_pending_since=datetime.now(timezone.utc), **updates)


def hidden(real, *said):
    shown = outside_recordings(real.rows)
    return not any(words in shown for words in said or (WORDS['a'], WORDS['b']))


AGAIN = 'as i said we should repaint the kitchen'


async def held_talk(real, talk):
    if talk == 'two recordings':
        recording(real.rows, 'b', 30)
    dead = delete_conversation(real.rows)
    await refused_run(real)
    return dead, set('ab' if talk == 'two recordings' else 'a')


def lapse(real, waiting):
    """The day of the hold is over: the recordings have been owed since before it."""
    real.rows[LEASE].update(hold(*sorted(waiting), ago=store.SIZE_QUARANTINE_HOLD))
    for rid in waiting:
        real.rows[C + rid]['v3_pending_since'] = AT - timedelta(days=2)


BOTH = pytest.mark.parametrize('talk', ['one recording', 'two recordings'])


@BOTH
@pytest.mark.parametrize('seconds', [-5, 5], ids=['begins before it', 'begins inside it'])
async def test_a_late_recording_does_not_carry_the_deleted_words_into_the_card_beside_them(today, talk, seconds):
    """That card has another id than the deleted conversation, and it takes the speech up to five minutes before it."""
    _, waiting = await held_talk(today, talk)
    arrives(today, 'e', 60)
    await today.run(2)
    assert ('e',) in cards(today.rows) and hidden(today)
    arrives(today, 'z', seconds, [(0, AGAIN)])
    await today.run(6)
    assert hidden(today, WORDS['a'], WORDS['b'], AGAIN) and waiting <= owed(today.rows)
    assert ('e',) in cards(today.rows) and WORDS['e'] in outside_recordings(today.rows)


@BOTH
async def test_a_card_beside_the_talk_does_not_take_its_words_when_the_hold_is_over(today, talk):
    _, waiting = await held_talk(today, talk)
    arrives(today, 'e', 60)
    await today.run(2)
    lapse(today, waiting)
    await today.run(3)
    assert hidden(today) and ('e',) in cards(today.rows) and waiting <= owed(today.rows)
    assert store.size_quarantined('u') == waiting  # Held again, so nothing else waits for them.


@BOTH
async def test_a_talk_that_is_still_going_on_does_not_take_them_either(today, talk):
    _, waiting = await held_talk(today, talk)
    arrives(today, 'e', 60, status='in_progress')
    await today.run(2)
    lapse(today, waiting)
    arrives(today, 'z', 5, [(0, AGAIN)])
    await today.run(6)
    assert hidden(today, WORDS['a'], WORDS['b'], AGAIN) and waiting <= owed(today.rows)


async def test_a_pass_that_loads_one_recording_of_the_talk_does_not_show_its_part(real, monkeypatch):
    """The builder takes one recording at a time after some conflicts, and then the talk is not planned whole."""
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    await refused_run(real)
    real.rows[LEASE].update(hold('a', 'b', ago=store.SIZE_QUARANTINE_HOLD))
    real.rows[LEASE]['v3_bounded_pending_limit'] = 1
    await real.run(8)
    assert hidden(real) and cards(real.rows) == [('c',)] and owed(real.rows) == {'a', 'b'}


async def test_a_copy_whose_words_begin_a_little_later_is_refused_like_the_talk(real):
    """Its first line gives it another id, which no marker stops."""
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    await refused_run(real)
    real.rows[LEASE].update(hold('a', 'b', ago=store.SIZE_QUARANTINE_HOLD))
    real.rows[C + 'a']['transcript_segments'][0]['start'] = 0.3
    await real.run(3)
    assert hidden(real) and cards(real.rows) == [('c',)] and owed(real.rows) == {'a', 'b'}


async def test_the_other_speech_of_a_refused_recording_is_shown_when_its_deleted_minutes_are_marked(real):
    """The mark takes the deleted words out of the plan, and the refusal is remembered for their minutes only."""
    recording(real.rows, 'a', 0, [(0, DELETED_WORDS[0]), (4 * 3600, KEPT_WORDS)])
    dead = delete_conversation(real.rows)
    await refused_run(real)
    assert set(real.rows[LEASE][refused_talks.FIELD]['a']) == {dead}
    real.rows[C + 'a']['deleted_spans'] = [interval(dead, 0, 10)]
    real.rows[LEASE].update(hold('a', ago=store.SIZE_QUARANTINE_HOLD))
    await real.run(3)
    assert cards(real.rows) == [('a',), ('c',)] and owed(real.rows) == set()
    shown = outside_recordings(real.rows)
    assert KEPT_WORDS in shown and DELETED_WORDS[0] not in shown


async def test_a_talk_met_again_does_not_bring_another_deleted_one_back(real):
    recording(real.rows, 'b', 30)
    recording(real.rows, 'd', 9000, [(0, 'the second talk that was deleted is about the car')])
    delete_conversation(real.rows), delete_conversation(real.rows, 9000)
    await refused_run(real)
    assert (await refused_run(real))[LIST] == ['a', 'b', 'd']
    recording(real.rows, 'e', 35, v3_pending_since=datetime.now(timezone.utc))
    before = real.rows[LEASE][store.SIZE_QUARANTINE_AT_FIELD]['d']
    held = await refused_run(real)
    assert sorted(held[LIST]) == ['a', 'b', 'd', 'e'] and held[store.SIZE_QUARANTINE_AT_FIELD]['d'] == before


async def test_a_recording_that_meets_only_the_later_part_of_the_talk_is_held_with_it(real):
    """It has no words. Left out, the next pass would load it, bring the talk back and stop the owner again."""
    recording(real.rows, 'b', 40)
    recording(real.rows, 'q', 25, [(10, '')])
    delete_conversation(real.rows)
    assert (await refused_run(real))[LIST] == ['a', 'q', 'b']
    assert await service.reconcile('u') == 'committed' and cards(real.rows) == [('c',)]


def waits(sound):
    return metrics.DELETED_TALK_WAITS.labels(sound)._value.get()


@pytest.mark.parametrize('case', ['kept', 'over_3_days', 'under_3_days'])
async def test_a_recording_held_for_longer_than_two_days_is_counted_with_the_life_of_its_sound(
    real, monkeypatch, caplog, case
):
    """Speech in it that nobody deleted must not end silently with the only copy of its file."""
    now = datetime.now(timezone.utc)
    came = {'a': now - timedelta(days=5 if case == 'over_3_days' else 12), 'b': now - timedelta(days=1)}
    get_all = type(real.strict).get_all

    def with_times(self, refs, *, field_paths=None, **options):
        if field_paths != ['audio_files']:
            return get_all(self, refs, field_paths=field_paths, **options)
        found = [ref.get() for ref in refs]
        return [SimpleNamespace(exists=row.exists, to_dict=row.to_dict, create_time=came[row.id]) for row in found]

    monkeypatch.setattr(type(real.strict), 'get_all', with_times)
    if case == 'kept':
        real.rows[C + 'a']['audio_files'] = [{'id': 'f'}]
    before = waits(case)
    dead = delete_conversation(real.rows)
    await refused_run(real)
    since = real.rows[LEASE][refused_talks.FIELD]['a'][dead]['since']
    real.rows[LEASE].update(hold('a', ago=store.SIZE_QUARANTINE_HOLD))
    await real.run(1)
    assert real.rows[LEASE][refused_talks.FIELD]['a'][dead]['since'] == since and waits(case) == before
    entry = real.rows[LEASE][refused_talks.FIELD]['a']
    entry['later'] = dict(entry[dead])
    entry[dead]['since'] = now - timedelta(days=2, minutes=1)
    real.rows[LEASE].update(hold('a', ago=store.SIZE_QUARANTINE_HOLD))
    await real.run(1)
    assert store.size_quarantined('u') == {'a'} and waits(case) == before + 1
    left = {'kept': 'kept', 'over_3_days': '8', 'under_3_days': '1'}[case]
    assert f'event=v3_deleted_talk_waits recordings=1 days=2 sound_days_left={left}' in caplog.text
    # The shortest of several.
    recording(real.rows, 'b', 30)
    store._report_long_waits(real.strict, 'u', {'a': entry[dead]['since'], 'b': now - timedelta(days=3)})
    left = {'kept': '12', 'over_3_days': '8', 'under_3_days': '1'}[case]
    assert f'event=v3_deleted_talk_waits recordings=2 days=3 sound_days_left={left}' in caplog.text


async def test_a_long_wait_is_counted_also_when_the_words_were_refused_on_another_card(today, monkeypatch):
    counted = []
    monkeypatch.setattr(store, '_report_long_waits', lambda client, uid, waits: counted.append(set(waits)))
    dead, waiting = await held_talk(today, 'one recording')
    arrives(today, 'e', 60)
    await today.run(2)
    lapse(today, waiting)
    today.rows[LEASE][refused_talks.FIELD]['a'][dead]['since'] -= timedelta(days=3)
    del today.rows[MARKERS + dead], today.refusals[:]
    today.rows[C + 'a']['started_at'] -= timedelta(seconds=2)  # Its first line has another id now.
    today.rows[MARKERS + dead] = {}
    await today.run(3)
    assert today.refusals and counted == [{'a'}]


async def test_a_recording_that_landed_is_forgotten(real):
    recording(real.rows, 'b', 7200)
    delete_conversation(real.rows), delete_conversation(real.rows, 7200)
    await refused_run(real)
    assert set(real.rows[LEASE][refused_talks.FIELD]) == {'a', 'b'}
    real.rows[C + 'a']['v3_pending'] = False
    await refused_run(real)
    assert set(real.rows[LEASE][refused_talks.FIELD]) == {'b'}


async def test_a_recording_that_was_erased_before_it_was_set_aside_is_forgotten(real):
    recording(real.rows, 'b', 7200)
    delete_conversation(real.rows), delete_conversation(real.rows, 7200)
    await real.run(1)
    assert set(real.rows[LEASE][refused_talks.FIELD]) == {'a', 'b'} and not real.rows[LEASE].get(LIST)
    del real.rows[C + 'a']
    await real.run(1)
    assert set(real.rows[LEASE][refused_talks.FIELD]) == {'b'}


def test_only_what_waits_for_a_new_card_is_remembered():
    rows = [planned_row(cid, 0, [cid, 'a', 'landed']) for cid in ('dead', 'stored', 'live')]
    names = lambda row: set(row['v3_recording_ids'])
    recordings = waiting(a=(0, 9), landed=(0, 9))
    talk = {'dead': {'start': AT, 'end': AT + timedelta(seconds=9)}}
    assert refused_talks.planned({'dead', 'stored'}, rows, {'stored': {}}, recordings, names) == {'a': talk}


def test_the_refused_minutes_grow_and_stay_bounded():
    at = lambda minutes: AT + timedelta(minutes=minutes)
    talk = lambda start, end: {'start': at(start), 'end': at(end)}
    first = refused_talks.merged(None, {'a': {'x': talk(5, 9)}}, frozenset(), at(20))
    again = refused_talks.merged(first, {'a': {'x': talk(4, 6), 'y': talk(30, 31)}}, frozenset(), at(40))
    assert again == {'a': {'x': {**talk(4, 9), 'since': at(20)}, 'y': {**talk(30, 31), 'since': at(40)}}}
    assert refused_talks.merged(again, {'a': {'x': talk(6, 7)}}, frozenset(), at(41)) == again
    many = {f'r{i}': {'x': talk(0, 1)} for i in range(refused_talks.LIMIT)}
    full = refused_talks.merged(again, many, frozenset(), at(50))
    assert len(full) == refused_talks.LIMIT and 'a' not in full


@pytest.mark.parametrize(
    'case, back',
    [
        ('takes them', True),
        ('takes the copy of another recording', True),
        ('begins right after them', False),
        ('had them already', False),
        ('had a part of them', True),
        ('they were on another card', True),
        ('they are marked', False),
        ('they are marked in part', True),
        ('nothing is said in them', False),
        ('a line without a length', True),
        ('a line that ends before it begins', True),
        ('the deleted conversation itself', False),
    ],
)
def test_only_a_card_that_would_show_the_deleted_words_anew_brings_them_back(case, back):
    """The recording says two things in the deleted minutes and one after them, and the card's minutes span them all."""
    at = lambda second: AT + timedelta(seconds=second)
    claim_of = lambda cid, end: {'conversation_id': cid, 'start': at(0), 'end': at(end)}
    said = [
        {'text': text, 'start': start, 'end': start + 10} for start, text in ((0, 'one'), (20, 'two'), (40, 'kept'))
    ]
    a = {'started_at': at(0), 'claims': [], 'transcript_segments': said}
    a[refused_talks.MARK] = {'dead': {'start': at(0), 'end': at(30)}}
    row = {'id': 'card', '_v3_claims': {'a': [{'start': at(0), 'end': at(50)}]}}
    if case == 'takes the copy of another recording':
        row['_v3_claims'] = {'z': row['_v3_claims']['a']}
    elif case == 'begins right after them':
        row['_v3_claims'] = {'a': [{'start': at(30), 'end': at(50)}]}
    elif case.startswith('had'):
        a['claims'] = [claim_of('card', 30 if 'already' in case else 10)]
    elif case == 'they were on another card':
        a['claims'] = [claim_of('other', 30)]
    elif case.startswith('they are marked'):
        a['deleted_spans'] = [claim_of('dead', 10 if 'part' in case else 30)]
    elif case == 'nothing is said in them':
        a['transcript_segments'] = [*({**s, 'text': ' '} for s in said[:2]), said[2]]
    elif case == 'the deleted conversation itself':
        row['id'] = 'dead'
    elif case.startswith('a line'):
        a['transcript_segments'] = [{'text': 'one', 'start': 30, 'end': 30 if 'length' in case else 0}]
    recordings = {'a': a, 'z': {'started_at': at(0), 'claims': []}}
    assert refused_talks.returning([row], recordings) == ({'dead': {'a'}} if back else {})


async def test_the_words_of_a_deleted_talk_do_not_return_through_a_copy_of_the_same_recording(today):
    """The plan drops the line that the copy repeats, so only the copy is on the planned card."""
    await held_talk(today, 'one recording')
    arrives(today, 'z', -5, [(4, WORDS['a'])])
    today.rows[LEASE]['v3_backoff_until'] = None
    await refused_run(today)
    await today.run(3)
    assert hidden(today, WORDS['a']) and owed(today.rows) == {'a', 'z'} and cards(today.rows) == [('c',)]


@pytest.mark.parametrize('first', ['the refused one', 'the copy'])
@pytest.mark.parametrize('state', ['held', 'held for its size', 'not held any more', 'refused once'])
@pytest.mark.parametrize('seconds', [-5, 5])
async def test_a_copy_that_is_taken_alone_waits_for_the_refused_recording(today, seconds, state, first):
    """Also when a late one of its minutes has brought the recording back before."""
    await held_talk(today, 'one recording')
    arrives(today, 'z', 5, [(0, AGAIN)])
    await today.run(2)
    if state == 'not held any more':
        today.rows[LEASE][WHY]['a'] = store.PULLED_BACK
    elif state == 'held for its size':
        del today.rows[LEASE][WHY]
    elif state == 'refused once':
        for field in (LIST, WHY, store.SIZE_QUARANTINE_AT_FIELD):
            del today.rows[LEASE][field]
    arrives(today, 'y', seconds, [(0, WORDS['a'])])
    if first == 'the copy':
        today.rows[C + 'y']['v3_pending_since'] = AT - timedelta(days=3)
    today.rows[LEASE]['v3_bounded_pending_limit'] = 1
    await today.run(8)
    assert hidden(today, WORDS['a'], AGAIN) and {'a', 'y', 'z'} <= owed(today.rows)


async def test_speech_on_both_sides_of_the_marked_minutes_is_shown(real):
    """The card spans the deleted minutes and shows none of their words."""
    delete_conversation(real.rows, 20)
    dead = delete_conversation(real.rows)
    said = [(0, KEPT_WORDS), (20, DELETED_WORDS[0]), (40, WORDS['e'])]
    recording(real.rows, 'a', 0, said)
    await refused_run(real)
    del real.rows[MARKERS + dead]
    real.rows[C + 'a']['deleted_spans'] = [interval('other', 20, 30)]
    real.rows[LEASE].update(hold('a', ago=store.SIZE_QUARANTINE_HOLD))
    await real.run(3)
    shown = outside_recordings(real.rows)
    assert KEPT_WORDS in shown and WORDS['e'] in shown and DELETED_WORDS[0] not in shown
