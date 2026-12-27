"""How long hidden speech can be brought back, and its end (database/conversations_v3_hidden_speech.py)."""

from argparse import Namespace
from datetime import datetime, timedelta, timezone
import math

import pytest

from database import conversations_v3 as store, conversations_v3_hidden_speech as term, legal_holds, timed_erasure_keeps
from database import deleted_intervals
from database.batch_go_privacy import StillInGo
from database.go_conversation_purge import GO_SESSION_BINDING
from database.support_actions import ActionContext, ActionRecord
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.fixtures.deleted_copies_owner import (  # noqa: F401 -- owner is a fixture
    FIRST,
    MARK,
    OTHER,
    Query,
    an_app_gets,
    at,
    builder,
    cards_after,
    delete,
    delete_card,
    lines_of,
    opens_whole,
    owner,
    recording,
    stored,
    words,
)
from utils.conversations.v3 import backfill, deleted_copies, metrics, policy, service
from utils.support import late_sound

DAY = timedelta(days=1)
LIST_SENT = ('timed_erasure_keeps', '_sent')
HOLD = {'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION, 'issuer': 'admin', 'active': True}


@pytest.fixture
def sweep(owner, monkeypatch):  # noqa: F811
    """The sweep of one day: what it answered and what the purge was asked to erase."""
    monkeypatch.setattr(term, 'firestore', store.firestore)
    # Its queries are tested on the emulator (test_batch_waiting_sound_emulator.py).
    monkeypatch.setattr(term.batch_pipeline_waiting_sound, 'waits', lambda *_: False)
    for module in (legal_holds, timed_erasure_keeps):
        monkeypatch.setattr(module, 'account_deletion_firestore_client', lambda **_: owner)
    monkeypatch.setattr(StrictFirestore, 'collection_group', lambda self, name: Query(self, name), raising=False)

    async def run(now, list_sent=timedelta(hours=1)):
        if list_sent is not None:
            owner.rows[LIST_SENT] = {'sent_at': now - list_sent}
        outcomes = []
        monkeypatch.setattr(term, 'end', lambda *a, **k: outcomes.append(END(*a, **k)) or outcomes[-1])
        failures = await service._sweep_hidden_speech(owner, now, math.inf)
        return outcomes, failures

    return run


END = term.end


@pytest.fixture
def go(monkeypatch):
    """What Go answers about words of that time or recording that it still keeps. At first it has none."""
    answer = {'still_in_go': lambda *_: StillInGo()}
    monkeypatch.setattr(term.batch_go_privacy, 'still_in_go', lambda *question: answer['still_in_go'](*question))
    return answer


def until(client):
    return client.rows[OTHER]['v3_hidden_until']


def ends_at(client, when):
    """All that is hidden now ends then."""
    row = client.rows[OTHER]
    row['v3_hidden_until'] = when
    row['v3_hidden_spans'] = [{**span, 'until': when} for span in row['v3_hidden_spans']]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'deleted_ago,left',
    [(0, 26), (10, 16), (12, 14), (20, 14)],
    ids=['at once', 'days after the deletion', 'at 12 days it is even', 'long after the deletion'],
)
async def test_hidden_speech_waits_26_days_from_the_deletion_and_at_least_14_from_hiding(
    owner, monkeypatch, sweep, deleted_ago, left
):  # noqa: F811
    hidden = datetime.now(timezone.utc)
    owner.rows[MARK]['deleted_at'] = hidden - deleted_ago * DAY
    assert not await cards_after(owner, monkeypatch, recording(words(2, 58)))
    assert timedelta(0) <= until(owner) - hidden - left * DAY < timedelta(minutes=5)
    (span,) = owner.rows[OTHER]['v3_hidden_spans']
    assert span['deleted_by'] == ['gone'] and span['until'] == until(owner)
    assert await sweep(until(owner) - timedelta(minutes=1)) == ([], 0)
    assert not store._audio_purge_due(owner.rows[OTHER]), 'the day before it is as it was'

    assert await sweep(until(owner)) == (['erased'], 0)
    assert store._audio_purge_due(owner.rows[OTHER])
    (cut,) = owner.rows[OTHER]['deleted_spans']
    assert cut['deleted_by'] == ['gone'] and cut['until'] == span['until'], 'whose words these were, and until when'
    # The purge has erased the recording by the next look.
    owner.rows[OTHER].update(deleted=True, v3_audio_erased=True, v3_audio_purge_pending=False)
    assert await sweep(hidden + 90 * DAY) == (['changed'], 0)
    assert until(owner) is None and await sweep(hidden + 99 * DAY) == ([], 0), 'once'


@pytest.mark.asyncio
async def test_a_recording_that_also_shows_conversations_loses_only_the_hidden_time(
    owner, monkeypatch, sweep
):  # noqa: F811
    delete(owner, 100, 160)
    # The line right after the deleted time begins before the hidden one ends.
    held = recording(words(10, 90), words(102, 158), words(157, 200))
    around = (await cards_after(owner, monkeypatch, held))[10, 200]
    said = lines_of({0: around})
    assert await sweep(until(owner)) == (['cut'], 0)
    row = owner.rows[OTHER]
    assert not row.get('v3_audio_purge_pending') and row['transcript_segments'] == held['transcript_segments']
    (cut,) = row['deleted_spans']
    assert (cut['start'], cut['end']) == (at(102), at(156.999))

    # It is as gone as after a deletion: no pass and no command shows it, and the conversation around it stays whole.
    owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    again = {**held, **stored(owner), 'deleted_spans': [cut], 'v3_hidden_until': None, 'v3_hidden_spans': []}
    cards = await cards_after(owner, monkeypatch, again)
    assert list(cards) == [(10, 200)] and lines_of(cards) == said and opens_whole(owner, cards[10, 200])
    assert an_app_gets(owner, monkeypatch, cards[10, 200]) == 'whole'
    delete_card(owner, cards[10, 200])
    assert store._audio_purge_due(owner.rows[OTHER]), 'erased with its last conversation'


@pytest.mark.asyncio
async def test_the_end_of_the_term_keeps_what_the_owner_cut(owner, monkeypatch, sweep):  # noqa: F811
    earlier = {'conversation_id': 'earlier', 'start': at(200), 'end': at(230)}
    held = recording(words(2, 58), words(100, 158), words(200, 230), deleted_spans=[earlier])
    await cards_after(owner, monkeypatch, held)
    assert await sweep(until(owner)) == (['cut'], 0)
    row = owner.rows[OTHER]
    assert row['deleted_spans'][0] == earlier and len(row['deleted_spans']) == 2
    assert row['v3_hides_speech'] is False and row['v3_hidden_lines'] == ''


def test_the_longest_wait_ends_first(owner, monkeypatch):  # noqa: F811
    monkeypatch.setattr(StrictFirestore, 'collection_group', lambda self, name: Query(self, name), raising=False)
    monkeypatch.setattr(term, 'PAGE', 2)
    for name, over in (('a', 30), ('b', 10), ('c', 20), ('d', 90)):
        owner.rows[('users', 'u', 'conversations', name)] = {'v3_hidden_until': at(over)}
    assert term.due(owner, at(60)) == [('u', 'b'), ('u', 'c')]


@pytest.fixture
def show(owner, monkeypatch):  # noqa: F811
    """The operator's command for the first minute, down to the builder's queue."""
    monkeypatch.setattr(late_sound, '_firestore_client', lambda: owner)
    monkeypatch.setattr(late_sound, 'shows_nothing', lambda *_: False)
    monkeypatch.setattr(late_sound.triggers, 'enqueue_pending', lambda uid, **k: None)
    monkeypatch.setattr(late_sound.batch_go_privacy, 'show_late_sound', lambda *a: 0)
    context = ActionContext(ticket='t', actor='a', reason='r', agent='g', apply=True)
    time = Namespace(uid='u', first=at(0).isoformat(), last=at(60).isoformat())
    return lambda: late_sound.show(time, context, ActionRecord(action_id='1'))


@pytest.mark.asyncio
async def test_speech_that_was_brought_back_in_time_stays(owner, monkeypatch, sweep, show):  # noqa: F811
    held = recording(words(2, 58))
    await cards_after(owner, monkeypatch, held)
    show()
    # The term ends before the builder comes to it: it waits for the pass.
    over = until(owner)
    assert await sweep(over) == (['pass_owed'], 0) and until(owner) == over + DAY
    assert 'deleted_spans' not in owner.rows[OTHER] and not owner.rows[OTHER].get('v3_audio_purge_pending')
    assert list(await cards_after(owner, monkeypatch, {**held, **owner.rows[OTHER]})) == [(2, 58)]
    assert until(owner) is None and owner.rows[OTHER]['v3_hidden_spans'] == []
    assert await sweep(datetime.now(timezone.utc) + 90 * DAY) == ([], 0)


@pytest.mark.asyncio
async def test_a_pass_that_read_the_deletion_before_the_command_does_not_undo_it(
    owner, monkeypatch, show
):  # noqa: F811
    """The recording already waits for a pass, so the command's own wake changes nothing on it."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    owner.rows[OTHER].update(v3_pending=True, v3_pending_since=at(1))
    commit, shown = store.commit_projection, []

    def late(*args, **kwargs):
        if not shown:
            shown.append(show())
        return commit(*args, **kwargs)

    monkeypatch.setattr(store, 'commit_projection', late)
    await service.reconcile('u')
    await service.reconcile('u')
    assert shown and owner.rows[OTHER]['v3_hides_speech'] is False and until(owner) is None
    assert [row['started_at'] for row in owner.rows.values() if row.get('v3_derived')] == [at(2)]


def test_the_command_opens_the_deletions_before_it_writes_on_the_recordings(owner):  # noqa: F811
    """The other way round a pass could read the closed deletion after the write, and commit."""
    owner.rows[OTHER] = recording(words(2, 58))
    with pytest.raises(KeyError):
        deleted_intervals.show_late_sound(owner, 'u', ['gone', 'not there'], [OTHER[-1]])
    assert owner.rows[MARK]['late_sound_shown_at'] and 'late_sound_shown_at' not in owner.rows[OTHER]


@pytest.mark.asyncio
async def test_a_pass_that_new_speech_overtook_still_says_what_it_hid(owner, monkeypatch):  # noqa: F811
    """Its conversations have the hole already, and only the recording can say why."""
    owner.rows[OTHER] = recording(words(2, 58), words(100, 158))
    builder(monkeypatch)
    commit, after = store.commit_projection, []

    def overtaken(*args, **kwargs):
        if not after:
            more = recording(words(2, 58), words(100, 158), words(170, 190))['transcript_segments']
            store.get_firestore_client().collection('users').document('u').collection('conversations').document(
                OTHER[-1]
            ).update({'transcript_segments': more})
        done = commit(*args, **kwargs)
        after.append(dict(owner.rows[OTHER]))
        return done

    monkeypatch.setattr(store, 'commit_projection', overtaken)
    await service.reconcile('u')
    first = after[0]
    assert first['v3_pending'] and len(first['transcript_segments']) == 3, 'the new speech is owed'
    assert first['v3_hides_speech'] and first['v3_hidden_until']
    assert [(span['start'], span['end']) for span in first['v3_hidden_spans']] == [(at(2), at(58))]


@pytest.mark.asyncio
async def test_the_end_of_the_term_leaves_an_opened_deletion_to_the_builder(owner, monkeypatch, sweep):  # noqa: F811
    """The command failed after it opened the deletion, so nothing woke the builder."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    over = until(owner)
    assert await sweep(over) == (['pass_owed'], 0)
    row = owner.rows[OTHER]
    assert (row['v3_pending'], row['v3_pending_since'], until(owner)) == (True, over, over + DAY)
    assert 'deleted_spans' not in row and row['v3_hidden_spans'] and not row.get('v3_audio_purge_pending')
    assert list(await cards_after(owner, monkeypatch, row)) == [(2, 58)]


@pytest.mark.asyncio
@pytest.mark.parametrize('waits', [{'v3_pending': True}, {}], ids=['pending', 'opened'])
async def test_the_builder_is_not_asked_about_a_recording_that_its_owner_deleted(
    owner, monkeypatch, sweep, waits  # noqa: F811
):
    """It answers no more, so the end of the term would wait for it for ever."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    owner.rows[OTHER].update({policy.OWNER_DELETED: True, **waits})
    if not waits:
        owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    owner.rows[OTHER].pop('v3_pending_since', None)
    assert await sweep(until(owner)) == (['erased'], 0)
    assert 'v3_pending_since' not in owner.rows[OTHER]
    # The builder's next pass takes it out of its queue (clear_terminal_pending).
    assert store._is_discarded_or_deleted(owner.rows[OTHER])
    assert store._audio_purge_due({**owner.rows[OTHER], 'v3_pending': False})


@pytest.mark.asyncio
async def test_new_speech_that_waits_for_the_builder_is_not_erased(owner, monkeypatch, sweep):  # noqa: F811
    """It came into a recording that shows nothing, which the end of the term would erase."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    more = recording(words(2, 58), words(170, 190))['transcript_segments']
    owner.rows[OTHER].update(transcript_segments=more, v3_pending=True, v3_pending_since=at(5000))
    over = until(owner)
    assert await sweep(over) == (['pass_owed'], 0)
    assert owner.rows[OTHER]['v3_pending_since'] == at(5000) and not store._audio_purge_due(owner.rows[OTHER])
    assert list(await cards_after(owner, monkeypatch, owner.rows[OTHER])) == [(170, 190)]
    assert await sweep(over + DAY) == (['cut'], 0) and not store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
async def test_a_legal_hold_keeps_everything_and_is_asked_again_a_day_later(owner, monkeypatch, sweep):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    before, over = dict(owner.rows[OTHER]), until(owner)
    owner.rows['legal_holds', 'u'] = HOLD
    assert await sweep(over) == (['legal_hold'], 0)
    assert owner.rows[OTHER] == {**before, 'v3_hidden_until': over + DAY}
    assert await sweep(over + timedelta(hours=23)) == ([], 0)
    owner.rows['legal_holds', 'u'] = {**HOLD, 'active': False}
    assert await sweep(over + DAY) == (['erased'], 0)


@pytest.mark.asyncio
async def test_no_timer_erases_an_account_on_the_list(owner, monkeypatch, sweep):  # noqa: F811
    held = recording(words(2, 58))
    await cards_after(owner, monkeypatch, held)
    before, over = dict(owner.rows[OTHER]), until(owner)
    owner.rows['timed_erasure_keeps', 'u'] = {'listed_at': over}
    for days in range(0, 60, 20):
        # Also when the list is old: this account is on it.
        assert await sweep(over + days * DAY, list_sent=days * DAY) == (['listed'], 0)
        assert owner.rows[OTHER] == {**before, 'v3_hidden_until': over + (days + 1) * DAY}
    del owner.rows['timed_erasure_keeps', 'u']
    assert await sweep(over + 60 * DAY) == (['erased'], 0)


@pytest.mark.asyncio
async def test_without_a_fresh_list_no_timer_erases_anything(owner, monkeypatch, sweep):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    before, over = dict(owner.rows[OTHER]), until(owner)
    assert await sweep(over, list_sent=3 * DAY) == (['no_list'], 0)
    assert owner.rows[OTHER] == {**before, 'v3_hidden_until': over + DAY}
    del owner.rows[LIST_SENT]
    assert timed_erasure_keeps.why_kept('u', over) == 'no_list'
    owner.rows[LIST_SENT] = {}
    assert timed_erasure_keeps.why_kept('u', over) == 'no_list'
    assert await sweep(over + DAY, list_sent=3 * DAY - timedelta(seconds=1)) == (['erased'], 0)


@pytest.mark.asyncio
async def test_the_list_keeps_nothing_that_the_person_deletes(owner, monkeypatch, sweep):  # noqa: F811
    """Whoever deletes the last conversation of a recording erases its hidden speech too, on the list or not."""
    owner.rows['timed_erasure_keeps', 'u'] = {'listed_at': at(0)}
    (card,) = (await cards_after(owner, monkeypatch, recording(words(2, 58), words(70, 130)))).values()
    assert not store._audio_purge_due(owner.rows[OTHER])
    delete_card(owner, card)
    assert store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
async def test_speech_that_is_hidden_later_does_not_keep_the_rest_longer(owner, monkeypatch, sweep):  # noqa: F811
    """Each part has its own end, also one in a pause of a stored span: 30 days are the most for all of it."""
    await cards_after(owner, monkeypatch, recording(words(2, 20), words(50, 58)))
    assert len(owner.rows[OTHER]['v3_hidden_spans']) == 1
    soon = datetime.now(timezone.utc) + DAY
    ends_at(owner, soon)
    await cards_after(owner, monkeypatch, owner.rows[OTHER])
    assert until(owner) == soon, 'the same speech, the same end'
    more = recording(words(2, 20), words(30, 40), words(50, 58))['transcript_segments']
    await cards_after(owner, monkeypatch, {**owner.rows[OTHER], 'transcript_segments': more})
    first, later, last = owner.rows[OTHER]['v3_hidden_spans']
    assert (first['until'], last['until'], until(owner)) == (soon, soon, soon) and later['until'] > soon + 12 * DAY

    assert await sweep(soon) == (['cut'], 0)
    row = owner.rows[OTHER]
    assert [(cut['start'], cut['end']) for cut in row['deleted_spans']] == [(at(2), at(20)), (at(50), at(58))]
    assert (row['v3_hidden_spans'], row['v3_hides_speech'], until(owner)) == ([later], True, soon + DAY)
    assert not store._audio_purge_due(row), 'the rest of it still waits'
    assert not await cards_after(owner, monkeypatch, row)
    assert owner.rows[OTHER]['v3_hidden_spans'] == [later]
    assert await sweep(later['until']) == (['erased'], 0)


@pytest.mark.asyncio
async def test_a_cut_takes_no_line_that_ends_later(owner, monkeypatch, sweep):  # noqa: F811
    """A line that was hidden later begins before the earlier one ends."""
    await cards_after(owner, monkeypatch, recording(words(2, 30)))
    soon = datetime.now(timezone.utc) + DAY
    ends_at(owner, soon)
    more = recording(words(2, 30), words(29, 50))['transcript_segments']
    await cards_after(owner, monkeypatch, {**owner.rows[OTHER], 'transcript_segments': more})
    assert await sweep(soon) == (['cut'], 0)
    (cut,), (left,) = owner.rows[OTHER]['deleted_spans'], owner.rows[OTHER]['v3_hidden_spans']
    assert cut['end'] < at(29) == left['start'] and left['end'] == at(50)
    assert not await cards_after(owner, monkeypatch, owner.rows[OTHER])
    assert owner.rows[OTHER]['v3_hidden_spans'] == [left]


def test_a_new_line_has_its_own_14_days_although_less_is_hidden_than_before(owner):  # noqa: F811
    """One pass shows the lines around it, and hides it in the time that they had."""
    held = {**recording(words(2, 20), words(50, 58)), 'id': 'other'}
    deleted_copies.find(owner, 'u', [held])
    first = {**held, **deleted_copies.stored(held, [], at(9000))}
    shown = [{'conversation_id': 'card', 'start': at(low), 'end': at(high)} for low, high in ((2, 20), (50, 58))]
    lines = recording(words(2, 20), words(30, 35), words(50, 58))['transcript_segments']
    then = first['v3_hidden_until'] - DAY
    for claims in ([], shown):
        more = {**first, 'transcript_segments': lines, 'claims': claims}
        deleted_copies.find(owner, 'u', [more])
        ends = {span['start']: span['until'] for span in deleted_copies.stored(more, [], then)['v3_hidden_spans']}
        assert ends[at(30)] == then + 14 * DAY and len(ends) == (1 if claims else 3)


def test_each_part_ends_with_the_deletion_that_took_it(owner):  # noqa: F811
    delete(owner, 0, 20)
    second = ('users', 'u', 'deleted_conversations', 'second')
    times = {'created_at': at(40), 'started_at': at(40), 'finished_at': at(60), 'deleted_at': at(3600) + 9 * DAY}
    owner.rows[second] = {**owner.rows[MARK], **times}
    owner.rows[FIRST]['deleted_spans'].append({'conversation_id': 'second', 'start': at(40), 'end': at(60)})
    held = {**recording(words(2, 18), words(42, 58)), 'id': 'other'}
    deleted_copies.find(owner, 'u', [held])
    kept = deleted_copies.stored(held, [], at(3600) + 9 * DAY)
    assert [span['until'] for span in kept['v3_hidden_spans']] == [at(3600) + 26 * DAY, at(3600) + 35 * DAY]
    assert kept['v3_hidden_until'] == at(3600) + 26 * DAY


def test_the_same_lines_do_not_begin_the_term_again(owner):  # noqa: F811
    """Firestore keeps microseconds, and the start of a recording has them too."""
    for micros in range(0, 1_000_000, 7919):
        held = {**recording(words(2.13, 9.37), words(9.51, 30.17)), 'id': 'other'}
        held['started_at'] = at(0) + timedelta(microseconds=micros)
        deleted_copies.find(owner, 'u', [held])
        first = deleted_copies.stored(held, [], at(9000))
        again = deleted_copies.stored({**held, **first}, [], at(9000) + 20 * DAY)
        assert again == first


def test_a_cut_never_touches_the_line_that_stays_next_to_it(owner):  # noqa: F811
    """Lines begin on a sound sample, and the cut is stored in microseconds."""
    delete(owner, 0, 25)
    for sample in range(1, 160, 3):
        end = 30 + sample / 16000
        # The middle of the first line is in deleted time, that of the second one is not.
        held = {**recording(words(20, end), words(end, 60)), 'id': 'other'}
        deleted_copies.find(owner, 'u', [held])
        cuts, _ = deleted_copies.term_cuts({**held, **deleted_copies.stored(held, [], at(9000))}, at(9000) + 60 * DAY)
        assert len(cuts) == 1 and cuts[0]['start'] == at(20)
        ended = {**held, 'deleted_spans': cuts}
        ((low, _),) = deleted_copies._lines(ended)
        assert low - at(0).timestamp() == pytest.approx(end, abs=1e-5)


def test_a_line_without_length_is_cut_too(owner):  # noqa: F811
    held = {**recording(words(5, 5)), 'id': 'other'}
    deleted_copies.find(owner, 'u', [held])
    cuts, _ = deleted_copies.term_cuts({**held, **deleted_copies.stored(held, [], at(9000))}, at(9000) + 60 * DAY)
    assert len(cuts) == 1 and not list(deleted_copies._lines({**held, 'deleted_spans': cuts}))


def test_a_pause_that_was_not_deleted_is_not_cut(owner):  # noqa: F811
    """Two deletions with speech between them that can still arrive: it was not deleted, and must find its place."""
    delete(owner, 0, 20)
    second = ('users', 'u', 'deleted_conversations', 'second')
    owner.rows[second] = {**owner.rows[MARK], 'created_at': at(40), 'started_at': at(40), 'finished_at': at(60)}
    owner.rows[FIRST]['deleted_spans'].append({'conversation_id': 'second', 'start': at(40), 'end': at(60)})
    held = {**recording(words(2, 18), words(42, 58)), 'id': 'other'}
    deleted_copies.find(owner, 'u', [held])
    spans = deleted_copies.stored(held, [], at(9000))['v3_hidden_spans']
    assert [(span['start'], span['end'], span['deleted_by']) for span in spans] == [
        (at(2), at(18), ['gone']),
        (at(42), at(58), ['second']),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'in_go,asked_again',
    [(2 * DAY, 2 * DAY), (-DAY, timedelta(0))],
    ids=['their time is not over', 'their time is over and Go has not ended it yet'],
)
async def test_the_cut_waits_for_words_that_go_hid_later(
    owner, monkeypatch, sweep, go, in_go, asked_again
):  # noqa: F811
    """After the cut nothing in this time can be brought back."""
    await cards_after(owner, monkeypatch, recording(words(2, 28), words(30, 58)))
    before, over, asked = dict(owner.rows[OTHER]), until(owner), []
    go['still_in_go'] = lambda *question: asked.append(question) or StillInGo(over + in_go)
    assert await sweep(over - timedelta(seconds=1)) == ([], 0) and not asked
    assert await sweep(over) == (['go_waits'], 0)
    assert asked == [('u', [OTHER[-1]], at(2).timestamp(), at(58).timestamp())]
    then = over + asked_again + timedelta(hours=1)
    assert owner.rows[OTHER] == {**before, 'v3_hidden_until': then}
    go['still_in_go'] = lambda *_: StillInGo()
    assert await sweep(then - timedelta(seconds=1)) == ([], 0)
    assert await sweep(then) == (['erased'], 0)


@pytest.mark.asyncio
async def test_the_cut_does_not_wait_for_go_longer_than_three_days(owner, monkeypatch, sweep, go):  # noqa: F811
    """30 days are the most for speech that a person deleted. Words that Go hid much later end by themselves."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over = until(owner)
    go['still_in_go'] = lambda *_: StillInGo(over + 3 * DAY)
    assert await sweep(over) == (['erased'], 0)


@pytest.mark.asyncio
async def test_the_cut_waits_for_the_recordings_that_were_merged_into_this_one(
    owner, monkeypatch, sweep, go
):  # noqa: F811
    """The purge erases Go's words of those too, whatever their time is."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    merged = {'deleted': True, 'sync_merged_into': OTHER[-1], GO_SESSION_BINDING: 'session'}
    owner.rows[('users', 'u', 'conversations', 'merged')] = merged
    owner.rows[OTHER].update({GO_SESSION_BINDING: 'session', 'sync_merged_from': ['merged']})
    asked = []
    go['still_in_go'] = lambda uid, ids, *_: asked.append(ids) or StillInGo()
    assert await sweep(until(owner)) == (['erased'], 0)
    assert asked == [['merged', OTHER[-1]]]
    assert store.go_purge_sources('u', OTHER[-1]) == set(asked[0]), 'the same that the purge closes'


@pytest.mark.asyncio
@pytest.mark.parametrize('cut_by,shown', [(deleted_copies.TERM_CUT, [(2, 158)]), ('gone', [(100, 158)])])
async def test_the_end_of_the_term_takes_nothing_from_another_recording(
    owner, monkeypatch, cut_by, shown
):  # noqa: F811
    """A second copy that the rule leaves shown. An owner's own cut takes the copies too, as it always did."""
    cut = {'conversation_id': cut_by, 'start': at(2), 'end': at(58)}
    ended = recording(words(2, 58), words(100, 158), deleted_spans=[cut])
    # Without a trusted clock it is never compared with a deletion.
    copy = recording(words(2, 58), created_at=at(1), started_at=at(0.5), capture_time_trust='untrusted')
    owner.rows[('users', 'u', 'conversations', 'second copy')] = copy
    assert list(await cards_after(owner, monkeypatch, ended)) == shown


@pytest.mark.asyncio
async def test_a_merged_recording_is_not_cut(owner, monkeypatch, sweep):  # noqa: F811
    """Its words moved to another recording, and a cut in it would stop the conversations that lead through it."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    owner.rows[OTHER].update(deleted=True, sync_merged_into='target')
    assert await sweep(until(owner)) == (['changed'], 0)
    assert 'deleted_spans' not in owner.rows[OTHER] and until(owner) is None


SHOWN_SINCE = {
    'a part': ([{'start': at(2), 'end': at(28)}], 'cut', [(at(28), at(58))]),
    'all of it': ([{'start': at(2), 'end': at(58)}], 'shown', []),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('claims,outcome,cuts', SHOWN_SINCE.values(), ids=SHOWN_SINCE.keys())
async def test_what_a_conversation_shows_by_then_is_not_cut(
    owner, monkeypatch, sweep, claims, outcome, cuts
):  # noqa: F811
    """An older builder, after a rollback, showed hidden speech again and left the end of its term."""
    await cards_after(owner, monkeypatch, recording(words(2, 28), words(30, 58)))
    owner.rows[OTHER]['claims'] = [{'conversation_id': 'card', **claim} for claim in claims]
    assert await sweep(until(owner)) == ([outcome], 0)
    row = owner.rows[OTHER]
    assert [(cut['start'], cut['end']) for cut in row['deleted_spans']] == cuts
    assert until(owner) is None and not row.get('v3_audio_purge_pending')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'fields,outcome',
    [
        ({'v3_backfill_run': 'run'}, 'cut'),
        ({'recording': None}, 'cut'),
        ({'v3_hides_speech': False, 'v3_hidden_spans': []}, 'shown'),
    ],
    ids=['from the move to recordings', 'not a recording', 'without hidden time'],
)
async def test_such_a_recording_is_not_erased(owner, monkeypatch, sweep, fields, outcome):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    owner.rows[OTHER].update(fields)
    assert await sweep(until(owner)) == ([outcome], 0)
    assert until(owner) is None and not store._audio_purge_due(owner.rows[OTHER])


def test_hidden_lines_are_stored_as_few_spans(owner):  # noqa: F811
    """Not one for each line: a recording has thousands. A long pause is not in them: speech can still come there."""
    delete(owner, 0, 3000)
    spoken = [words(n, n + 2) for n in range(0, 300, 3)] + [words(400, 420), words(430, 440)]
    # The last line stays, and begins before the hidden one ends.
    held = {**recording(*spoken, words(2980, 2995), words(2990, 3100)), 'id': 'other'}
    deleted_copies.find(owner, 'u', [held])
    assert deleted_copies.hides(held, at(430), at(440)) and not deleted_copies.hides(held, at(2990), at(3100))
    spans = deleted_copies.stored(held, [], at(9000))['v3_hidden_spans']
    assert [(span['start'], span['end']) for span in spans] == [
        (at(0), at(299)),
        (at(400), at(440)),
        (at(2980), at(2989.999)),
    ]


@pytest.mark.asyncio
async def test_a_time_that_began_again_after_the_scan_is_kept(owner, monkeypatch, sweep):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    before = dict(owner.rows[OTHER])
    assert term.end(owner, 'u', OTHER[-1], until(owner) - timedelta(seconds=1)) == 'changed'
    assert owner.rows[OTHER] == before


def test_the_end_of_the_term_is_no_deletion_by_the_owner():
    """An undo of the move to recordings keeps what the owner deleted. It takes the end of the term back."""
    ended = {'deleted_spans': [{'conversation_id': deleted_copies.TERM_CUT}]}
    assert not store.deleted_after_backfill(ended)
    docs = [{'id': 'a', 'claims': [{'conversation_id': 'x'}], **ended}, {'id': 'b', **ended}]
    groups = sorted(backfill.undo_groups(docs))
    assert groups == [(['a'], ['x']), (['b'], [])], 'two recordings do not belong together by it'
    assert {'v3_hides_speech', 'v3_hidden_spans', 'v3_hidden_lines', 'v3_hidden_until'} < set(store.BACKFILL_TRACKED)


@pytest.mark.asyncio
async def test_a_failure_stops_neither_the_next_recording_nor_the_next_sweep(owner, monkeypatch, sweep):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    owner.rows[('users', 'before', *OTHER[2:])] = {**owner.rows[OTHER]}
    owner.rows['legal_holds', 'before'] = {'active': 'unreadable'}
    failed = metrics.SWEEP_STEPS.labels('hidden_speech', 'failed')
    before, over = failed._value.get(), until(owner)
    assert await sweep(over) == (['erased'], 1)
    assert failed._value.get() == before + 1
    assert owner.rows[('users', 'before', *OTHER[2:])]['v3_hidden_until'] == over + DAY, 'still owed, and not first'


@pytest.mark.asyncio
async def test_a_failure_does_not_shorten_a_time_that_began_again(owner, monkeypatch, sweep, go):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over, longer = until(owner), until(owner) + 10 * DAY

    def hidden_again(*_):
        owner.rows[OTHER]['v3_hidden_until'] = longer
        raise RuntimeError('synthetic')

    go['still_in_go'] = hidden_again
    assert await sweep(over) == ([], 1)
    assert until(owner) == longer
