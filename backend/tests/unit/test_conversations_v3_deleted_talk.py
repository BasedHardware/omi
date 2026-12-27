"""A deleted conversation that recordings plan again: what is said in its minutes waits, and all other speech goes on."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

import pytest

from database import conversations_v3 as store
from database.conversation_tombstones import deletion_metadata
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


def refused(rows):
    """The remembered talks, by when they began: {seconds after AT: its recordings}."""
    talks = (rows[LEASE].get(refused_talks.FIELD) or {}).values()
    return {(talk['start'] - AT).total_seconds(): talk['recordings'] for talk in talks}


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
            group = refused_talks.together(error.refused, error.refused)
            frozen.refusals.append((str(error), error.head, error.feeders, group))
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
    assert real.refusals[-1] == (DELETED, 'a', ('a',), ('a',)) and held[LIST] == ['a']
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


@pytest.mark.parametrize('case', ['recording', 'claimed', 'full', 'edited'])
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
    elif case == 'full':
        monkeypatch.setattr(store, 'HEAD_SET_ASIDE_MAX', 1)
    else:
        budget_group['b'] = datetime.now(timezone.utc)
    held = await refused_run(real)
    assert not held.get(LIST) and store.backoff_state('u')[0] > datetime.now(timezone.utc)
    assert 'c' in owed(real.rows) and ('c',) not in cards(real.rows)


@pytest.mark.parametrize('case', ['half a day', 'unreadable'])
async def test_what_is_not_said_in_the_deleted_minutes_does_not_keep_the_talk_from_being_held(real, case):
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    if case == 'half a day':
        real.rows[C + 'b'].update(finished_at=AT + timedelta(hours=13))
    else:
        recording(real.rows, 'e', 45, data_protection_level='private')
    assert (await refused_run(real))[LIST] == ['a', 'b']
    await service.reconcile('u')
    assert ('c',) in cards(real.rows) and hidden(real)


def talk_of(*rids, start=0, end=40, cid='dead'):
    at = lambda seconds: AT + timedelta(seconds=seconds)
    return {cid: {'start': at(start), 'end': at(end), 'over': refused_talks.FOREVER, 'recordings': list(rids)}}


def parked(real, talks, times=1, loaded='ab', reason=DELETED, **options):
    head = next(iter(talks.values()))['recordings'][0]
    for _ in range(times):
        options = {'head': head, 'refused': talks, 'loaded': frozenset(loaded), **options}
        assert store.record_blocked('u', 'token', reason, firestore_client=real.strict, **options)
    return real.rows[LEASE]


@pytest.mark.parametrize('missing', [None, 'settled', 'gone', 'edited after the look'])
async def test_a_recording_that_was_placed_or_erased_since_the_refusal_is_not_held(real, monkeypatch, missing):
    """The park names them after the commit was refused."""
    recording(real.rows, 'b', 30)
    for rid in 'ab':
        real.rows[C + rid]['v3_pending_since'] = AT
    parked(real, talk_of('a', 'b'), PASSES - 1)
    ripen(real.rows[LEASE])
    if missing == 'settled':
        real.rows[C + 'b']['v3_pending'] = False
    elif missing == 'gone':
        del real.rows[C + 'b']
    elif missing == 'edited after the look':
        monkeypatch.setattr(store, '_budget_group_current', lambda client, uid, tx, revisions: False)
    held = parked(real, talk_of('a', 'b'))
    expected = {None: ['a', 'b'], 'edited after the look': None}.get(missing, ['a'])
    assert held.get(LIST) == expected and refused(real.rows)[0] == (expected or ['a', 'b'])


def test_a_recording_that_a_later_pass_loads_and_that_speaks_no_more_leaves_the_talk(real):
    recording(real.rows, 'b', 30)
    parked(real, talk_of('a', 'b'))
    parked(real, talk_of('b'), loaded='b')
    assert refused(real.rows) == {0: ['a', 'b']}
    parked(real, talk_of('b'))
    assert refused(real.rows) == {0: ['b']}


def test_a_recording_of_a_talk_that_is_held_for_another_reason_still_loads_with_its_time(real):
    recording(real.rows, 'b', 30)
    parked(real, talk_of('a', 'b'))
    state = {**real.rows[LEASE], WHY: {'a': DELETED, 'b': BUDGET, 'c': DELETED}}
    coll = store.user_conversations(real.strict, 'u')
    page = SimpleNamespace(head_spans=None)
    assert store._held_head_spans(real.strict, 'u', coll, state, {'a', 'b', 'c'}, page).keys() == {'b', 'c'}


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
        assert cards(real.rows) == [('c',), ('e',)] and owed(real.rows) == {'a', 'b', 'g'}
        real.rows[LEASE][store.SIZE_QUARANTINE_AT_FIELD].update(dict.fromkeys('ab', AT))
        await real.run(3)
        assert owed(real.rows) == {'g'} and not hidden(real, WORDS['a']) and not hidden(real, WORDS['b'])


def at(seconds):
    return AT + timedelta(seconds=seconds)


def card(cid, start, end, **spans):
    """A planned card with what it takes of each recording: (first second, last second)."""
    claims = {rid: [{'start': at(a), 'end': at(b)}] for rid, (a, b) in spans.items()}
    times = {'started_at': at(start), 'finished_at': at(end)}
    return {'id': cid, **times, 'v3_recording_ids': list(claims), '_v3_claims': claims}


@pytest.mark.parametrize(
    'case, verdict, peers',
    [
        ('both wait', 'overlap', ('b',)),
        ('one is gone', 'unproven', ()),
        ('one is on a card', 'unproven', ()),
        ('one has just changed', 'unproven', ()),
        ('one is still going on', 'unproven', ()),
        ('one landed', 'unproven', ()),
        ('alone', 'alone', ()),
        ('alone, on a card and just changed', 'alone', ()),
        ('alone, still going on', 'unproven', ()),
        ('alone, gone', 'unproven', ()),
        ('no answer', 'unproven', ()),
    ],
)
def test_the_recordings_of_a_talk_are_held_all_or_none(real, budget_group, monkeypatch, case, verdict, peers):
    recording(real.rows, 'b', 900)
    talk, last = (('a',), 'a') if case.startswith('alone') else (('a', 'b'), 'b')
    row = real.rows[C + last]
    if 'gone' in case:
        del real.rows[C + last]
    if 'on a card' in case:
        row['claims'] = [claim('live', AT, 5)]
    if 'just changed' in case:
        budget_group[last] = datetime.now(timezone.utc)
    if 'going on' in case:
        row['status'] = 'in_progress'
    if 'landed' in case:
        row['v3_pending'] = False
    if case == 'no answer':
        monkeypatch.setattr(store, 'user_conversations', lambda *_: 1 / 0)
    revisions = {}
    found = store._talk_check(real.strict, 'u', talk, revisions)
    assert found[0::2] == (verdict, peers)
    assert found[1] == (None if case in ('alone, gone', 'no answer') else AT)
    if verdict != 'unproven':
        assert revisions.keys() == set(talk)


@pytest.mark.parametrize('writes', [store.BATCH_MAX_WRITES, 5], ids=['one batch', 'a batch for each card'])
async def test_a_recording_that_goes_on_with_other_speech_of_the_talk_s_recording_is_shown(real, monkeypatch, writes):
    """b holds the end of the deleted talk and the start of the next, which d goes on with."""
    monkeypatch.setattr(store, 'BATCH_MAX_WRITES', writes)
    WORDS_D = 'and that is how the holiday plan for the lake came about'
    recording(real.rows, 'b', 30, [(0, WORDS['b']), (3000, WORDS['e'])])
    recording(real.rows, 'd', 3100, [(0, WORDS_D)])
    delete_conversation(real.rows)
    held = await refused_run(real)
    assert real.refusals[-1][3] == ('a', 'b') and held[LIST] == ['a', 'b']
    assert await service.reconcile('u') == 'committed' and cards(real.rows) == [('c',), ('d',)]
    assert WORDS_D in outside_recordings(real.rows) and hidden(real)


async def test_the_talk_comes_back_once_when_its_marker_is_gone_and_the_hold_is_over(real):
    recording(real.rows, 'b', 30)
    dead = delete_conversation(real.rows)
    await refused_run(real)
    assert await service.reconcile('u') == 'committed'
    assert refused(real.rows) == {0: ['a', 'b']}  # c landed without them.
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
    assert set(real.rows[LEASE][refused_talks.FIELD]) == {dead}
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


async def test_a_recording_without_words_in_the_deleted_minutes_does_not_bring_the_talk_back(real):
    recording(real.rows, 'b', 40)
    recording(real.rows, 'q', 25, [(10, '')])
    delete_conversation(real.rows)
    assert (await refused_run(real))[LIST] == ['a', 'b']
    assert await real.run(3) == ['committed'] * 3 and cards(real.rows) == [('c',)] and hidden(real)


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
    since = real.rows[LEASE][refused_talks.FIELD][dead]['since']
    real.rows[LEASE].update(hold('a', ago=store.SIZE_QUARANTINE_HOLD))
    await real.run(1)
    assert real.rows[LEASE][refused_talks.FIELD][dead]['since'] == since and waits(case) == before
    began = real.rows[LEASE][refused_talks.FIELD][dead]['since'] = now - timedelta(days=2, minutes=1)
    real.rows[LEASE].update(hold('a', ago=store.SIZE_QUARANTINE_HOLD))
    await real.run(1)
    assert store.size_quarantined('u') == {'a'} and waits(case) == before + 1
    left = {'kept': 'kept', 'over_3_days': '8', 'under_3_days': '1'}[case]
    assert f'event=v3_deleted_talk_waits recordings=1 days=2 sound_days_left={left}' in caplog.text
    real.rows[LEASE].update(hold('a', ago=store.SIZE_QUARANTINE_HOLD))
    await real.run(1)
    assert waits(case) == before + 1  # Once a day.
    # The shortest of several.
    recording(real.rows, 'b', 30)
    store._report_long_waits(real.strict, 'u', {'a': began, 'b': now - timedelta(days=3)})
    left = {'kept': '12', 'over_3_days': '8', 'under_3_days': '1'}[case]
    assert f'event=v3_deleted_talk_waits recordings=2 days=3 sound_days_left={left}' in caplog.text


async def test_a_long_wait_is_counted_also_when_the_words_were_refused_on_another_card(today, monkeypatch):
    counted = []
    monkeypatch.setattr(store, '_report_long_waits', lambda client, uid, waits: counted.append(set(waits)))
    dead, waiting = await held_talk(today, 'one recording')
    arrives(today, 'e', 60)
    await today.run(2)
    lapse(today, waiting)
    today.rows[LEASE][refused_talks.FIELD][dead]['since'] -= timedelta(days=3)
    del today.rows[MARKERS + dead], today.refusals[:]
    today.rows[C + 'a']['started_at'] -= timedelta(seconds=2)  # Its first line has another id now.
    today.rows[MARKERS + dead] = {}
    await today.run(3)
    assert today.refusals and counted == [{'a'}]


async def test_a_recording_that_landed_is_forgotten(real):
    recording(real.rows, 'b', 7200)
    delete_conversation(real.rows), delete_conversation(real.rows, 7200)
    await refused_run(real)
    assert refused(real.rows) == {0: ['a'], 7200: ['b']}
    real.rows[C + 'a']['v3_pending'] = False
    await refused_run(real)
    assert refused(real.rows) == {7200: ['b']}


async def test_a_recording_that_was_erased_before_it_was_set_aside_is_forgotten(real):
    recording(real.rows, 'b', 7200)
    delete_conversation(real.rows), delete_conversation(real.rows, 7200)
    await real.run(1)
    assert refused(real.rows) == {0: ['a'], 7200: ['b']} and not real.rows[LEASE].get(LIST)
    del real.rows[C + 'a']
    await real.run(1)
    assert refused(real.rows) == {7200: ['b']}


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


@pytest.mark.parametrize('left', ['marked', 'erased', 'landed'])
@pytest.mark.parametrize('shift', [-0.3, 0.3, 2.0])
async def test_a_copy_goes_on_waiting_when_the_deleted_original_is_gone(today, shift, left):
    """Its lines are a moment apart, so it would get a card under another id once nothing waits beside it."""
    recording(today.rows, 'a', 0, [(0, DELETED_WORDS[0]), (20, DELETED_WORDS[1])])
    dead = delete_conversation(today.rows)
    await refused_run(today)
    arrives(today, 'z', -3, [(3 + shift, DELETED_WORDS[0]), (23 + shift, DELETED_WORDS[1])])
    today.rows[LEASE]['v3_backoff_until'] = None
    assert set((await refused_run(today))[LIST]) == {'a', 'z'}
    if left == 'marked':
        today.rows[C + 'a']['deleted_spans'] = [interval(dead, 0, 30)]
        today.rows[C + 'a']['deleted_spans'][0].update(start=at(0), end=at(30))
    elif left == 'erased':
        del today.rows[C + 'a']
    else:
        today.rows[C + 'a']['v3_pending'] = False
    lapse(today, {'z', *('a' if left == 'marked' else ())})
    await today.run(4)
    assert hidden(today, *DELETED_WORDS) and owed(today.rows) == {'z'} and refused(today.rows) == {0: ['z']}
    today.rows[C + 'z']['deleted_spans'] = [{'conversation_id': dead, 'start': at(-1), 'end': at(33)}]
    lapse(today, {'z'})
    await today.run(3)
    assert hidden(today, *DELETED_WORDS) and owed(today.rows) == set() and refused(today.rows) == {}


@pytest.mark.parametrize('shift', [-1, 1])
async def test_a_copy_that_was_there_from_the_start_does_not_show_the_deleted_words(today, shift):
    """The plan takes only the one that begins first, and only the other has the id of the deleted conversation."""
    delete_conversation(today.rows)
    recording(today.rows, 'z', shift, [(0, WORDS['a'])])
    today.revisions['z'] = AT + timedelta(minutes=1)
    held = await refused_run(today)
    await today.run(3)
    assert sorted(held[LIST]) == ['a', 'z'] and hidden(today, WORDS['a']) and owed(today.rows) == {'a', 'z'}


async def test_a_marked_original_is_shown_while_its_copy_still_waits(today):
    """Both spoke in the deleted minutes. One is marked, and what it says later was never deleted."""
    recording(today.rows, 'a', 0, [(0, WORDS['a']), (1800, KEPT_WORDS)])
    dead = delete_conversation(today.rows)
    arrives(today, 'z', -1, [(0, WORDS['a'])])
    assert (await refused_run(today))[LIST] == ['z', 'a']
    today.rows[C + 'a']['deleted_spans'] = [{'conversation_id': dead, 'start': at(0), 'end': at(10)}]
    lapse(today, 'az')
    await today.run(4)
    assert KEPT_WORDS in outside_recordings(today.rows) and hidden(today, WORDS['a'])
    assert owed(today.rows) == {'z'} and refused(today.rows) == {0: ['z']}


@pytest.mark.parametrize('few', ['one at a time', 'behind a full page'])
async def test_a_pass_of_a_few_recordings_remembers_the_whole_talk(real, few):
    """b goes on with the deleted conversation twenty seconds later, and the first pass does not load it."""
    recording(real.rows, 'b', 30)
    if few == 'one at a time':
        real.rows[LEASE]['v3_bounded_pending_limit'] = 1
    else:
        real.rows[C + 'b']['v3_pending_since'] = real.revisions['b'] = AT + timedelta(days=2)
        for number in range(34):
            words = [(0, f'unrelated talk number {number} about something else entirely')]
            recording(real.rows, f'n{number}', (10 + number) * 3600, words)
            real.rows[C + f'n{number}']['v3_pending_since'] = AT + timedelta(minutes=number)
    delete_conversation(real.rows)
    assert await real.run(1) == ['blocked'] and refused(real.rows) == {0: ['a', 'b']}
    await real.run(3)
    ripen(real.rows[LEASE])
    await real.run(10)
    assert hidden(real) and owed(real.rows) == {'a', 'b'} and ('c',) in cards(real.rows)


@pytest.mark.parametrize('case', ['from the start', 'after the park was lost'])
async def test_deleted_words_do_not_come_back_behind_speech_that_begins_earlier(today, monkeypatch, case):
    """That speech gives the card its id, which no marker stops."""
    if case == 'after the park was lost':
        delete_conversation(today.rows)
        with monkeypatch.context() as patch:
            patch.setattr(store, 'record_blocked', lambda *args, **options: 1 / 0)
            with pytest.raises(ZeroDivisionError):
                await today.run(1)
        assert refused(today.rows) == {}
        today.rows[LEASE].update(token='token', until=datetime.now(timezone.utc) + timedelta(hours=1))
    recording(today.rows, 'e', -60, [(0, WORDS['e']), (100, KEPT_WORDS)])
    recording(today.rows, 'b', 30)
    if case == 'from the start':
        delete_conversation(today.rows)
    today.refusals.clear()
    assert (await refused_run(today))[LIST] == ['a', 'b'] and refused(today.rows) == {0: ['a', 'b']}
    await today.run(3)
    shown = outside_recordings(today.rows)
    assert hidden(today) and owed(today.rows) == {'a', 'b'} and WORDS['e'] in shown and KEPT_WORDS in shown


@pytest.mark.parametrize('mark', ['sync_merged_into', 'kept_by_merge'])
async def test_a_card_that_a_merge_removed_does_not_keep_its_words_from_the_card_beside_it(today, mark):
    today.rows[MARKERS + delete_conversation(today.rows)][mark] = 'other' if mark == 'sync_merged_into' else True
    recording(today.rows, 'e', -60)
    await today.run(3)
    assert owed(today.rows) == set() and not hidden(today, WORDS['a'])


async def test_a_card_that_a_merge_removed_does_not_come_back_by_its_own_id(today):
    dead = delete_conversation(today.rows)
    today.rows[MARKERS + dead]['kept_by_merge'] = True
    assert await today.run(1) == ['blocked'] and C + dead not in today.rows


async def test_a_talk_held_before_this_rule_is_kept_by_its_minutes_once_speech_brings_it_back(today):
    """Such a hold has no minutes yet. The new speech meets b alone, and b brings a along."""
    recording(today.rows, 'b', 5, [(0, WORDS['b']), (20, WORDS['b'])])
    delete_conversation(today.rows)
    await refused_run(today)
    del today.rows[LEASE][refused_talks.FIELD]
    arrives(today, 'g', 33, [(0, WORDS['e'])])
    today.revisions['g'] = AT + timedelta(minutes=1)
    assert await today.run(1) == ['blocked'] and refused(today.rows) == {0: ['a', 'b', 'g']}
    assert set((await refused_run(today))[WHY].values()) == {DELETED}
    await today.run(3)
    assert cards(today.rows) == [('c',)] and hidden(today) and owed(today.rows) == {'a', 'b', 'g'}


@pytest.mark.parametrize('present', ['later', 'from the start'])
@pytest.mark.parametrize('case', ['around it', 'in a silence of the recording'])
async def test_speech_of_other_minutes_is_shown_while_the_original_has_no_mark(today, case, present):
    """One recording speaks before and after the deleted minutes. One speaks while the deleted recording is silent."""
    recording(today.rows, 'a', 0, [(0, WORDS['a']), (5400, 'this was said much later and waits for the mark')])
    delete_conversation(today.rows)
    said = {'around it': (-40, [(0, WORDS['b']), (90, KEPT_WORDS)])}.get(
        case, (2700, [(0, WORDS['b']), (9, KEPT_WORDS)])
    )
    if present == 'from the start':
        recording(today.rows, 'z', *said)
    assert (await refused_run(today))[LIST] == ['a']
    if present == 'later':
        arrives(today, 'z', *said)
    assert await today.run(3) == ['committed'] * 3
    shown = outside_recordings(today.rows)
    assert WORDS['b'] in shown and KEPT_WORDS in shown and hidden(today, WORDS['a']) and owed(today.rows) == {'a'}


@pytest.mark.parametrize('case', [store.PULLED_BACK, BUDGET])
@pytest.mark.parametrize('rid', ['a', 'b'])
async def test_a_talk_is_held_also_when_one_of_it_is_listed_for_another_reason(today, case, rid):
    """Before this rule a deleted talk that came back lost its hold for good, and its owner stood still."""
    await held_talk(today, 'two recordings')
    await today.run(1)
    lapse(today, 'ab')
    held = today.rows[LEASE]
    held[WHY] = {'a': DELETED, 'b': DELETED, rid: case}
    if case == BUDGET:
        held[store.SIZE_QUARANTINE_AT_FIELD][rid] = datetime.now(timezone.utc)
    held.pop(store.BLOCKED_HEAD_FIELD, None)
    recording(today.rows, 'g', -20 * 3600, [(0, KEPT_WORDS)])
    await today.run(PASSES - 1)
    if held.get(store.BLOCKED_HEAD_FIELD):
        ripen(held)
    await today.run(4)
    assert KEPT_WORDS in outside_recordings(today.rows) and hidden(today) and owed(today.rows) == {'a', 'b'}
    assert held[WHY] == {'a': DELETED, 'b': DELETED, rid: BUDGET if case == BUDGET else DELETED}


async def test_a_talk_that_is_never_set_aside_is_counted_too(real, monkeypatch):
    counted = []
    monkeypatch.setattr(store, '_report_long_waits', lambda client, uid, waits: counted.append(set(waits)))
    recording(real.rows, 'b', 30, status='in_progress')
    dead = delete_conversation(real.rows)
    await refused_run(real)
    assert not real.rows[LEASE].get(LIST) and counted == []
    real.rows[LEASE][refused_talks.FIELD][dead]['since'] -= timedelta(days=2)
    await real.run(3)
    assert counted == [{'a', 'b'}]


async def test_speech_after_the_deleted_conversation_is_shown_when_its_minutes_are_marked(real):
    """The recording went on without a break, so the refused card would have held both."""
    recording(real.rows, 'a', 0, [(0, DELETED_WORDS[0]), (60, DELETED_WORDS[1]), (120, KEPT_WORDS)])
    dead = delete_conversation(real.rows)
    real.rows[MARKERS + dead]['finished_at'] = at(70)
    await refused_run(real)
    real.rows[C + 'a']['deleted_spans'] = [interval(dead, 0, 70)]
    real.rows[LEASE].update(hold('a', ago=store.SIZE_QUARANTINE_HOLD))
    await real.run(3)
    assert KEPT_WORDS in outside_recordings(real.rows) and hidden(real, *DELETED_WORDS) and owed(real.rows) == set()


def test_a_marker_keeps_when_the_deleted_conversation_ended():
    row = {'started_at': at(0), 'finished_at': at(9), 'structured': {'title': 'private'}}
    marker = deletion_metadata('dead', row, at(60))
    assert (marker['started_at'], marker['finished_at'], marker['deleted_at']) == (at(0), at(9), at(60))
    assert 'private' not in repr(marker)
