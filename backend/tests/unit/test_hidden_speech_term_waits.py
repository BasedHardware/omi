"""The end of the term of hidden speech erases nothing that nobody was shown yet (conversations_v3_hidden_speech.py)."""

from datetime import datetime, timedelta, timezone

import pytest

from config import batch_census
from database import cap_hold_redrive, conversations_v3 as store, conversations_v3_hidden_speech as term
from database.batch_go_privacy import StillInGo
from tests.unit.fixtures.deleted_copies_owner import (  # noqa: F401 -- owner is a fixture
    MARK,
    OTHER,
    at,
    cards_after,
    delete,
    delete_card,
    owner,
    recording,
    stored,
    words,
)
from tests.unit.test_hidden_speech_term import DAY, HOLD, LIST_SENT, sweep, until  # noqa: F401 -- sweep is a fixture
from utils.batch_pipeline import go_backfill
from utils.conversations.v3 import deleted_copies, metrics, service


@pytest.fixture
def waiting(monkeypatch):
    """Sound of the recording that is still to be shown: in Batch, in Go, or held before both of them."""
    where = {'batch': False, 'go': False, 'held': False, 'asked': []}
    monkeypatch.setattr(term.batch_pipeline_waiting_sound, 'held', lambda *_: where['held'])
    monkeypatch.setattr(
        term.batch_pipeline_waiting_sound, 'waits', lambda *question: where['asked'].append(question) or where['batch']
    )
    monkeypatch.setattr(term.batch_go_privacy, 'still_in_go', lambda *_: StillInGo(None, where['go']))
    return where


def test_every_state_that_a_unit_can_leave_waits():
    over = {'committed', 'dead', 'partial_retired', 'provider_superseded'}
    assert set(term.batch_pipeline_waiting_sound.WAITS) == set(batch_census.JOB_STATES) - over


def test_every_hold_that_can_be_released_waits():
    """A hold stays ``held`` while a release runs. A ``retained`` one is never released."""
    assert set(term.batch_pipeline_waiting_sound.HELD) == set(cap_hold_redrive.PENDING_STATES) - {'retained'}


@pytest.mark.asyncio
@pytest.mark.parametrize('place', ['batch', 'go', 'held'])
async def test_a_recording_is_not_erased_while_sound_of_it_waits(
    owner, monkeypatch, sweep, waiting, place
):  # noqa: F811
    """A piece that waits for the plan's allowance has no age limit, and nobody deleted it. The words end in time."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over = until(owner)
    waiting[place] = True
    for day in range(3):
        assert await sweep(over + day * DAY) == (['sound_waits' if day else 'cut'], 0)
        row = owner.rows[OTHER]
        assert [(cut['start'], cut['end']) for cut in row['deleted_spans']] == [(at(2), at(58))]
        assert until(owner) == over + (day + 1) * DAY and not store._audio_purge_due(row)
    waiting[place] = False
    assert await sweep(over + 3 * DAY) == (['erased'], 0)
    row = owner.rows[OTHER]
    client, uid, recordings, first, last = waiting['asked'][-1]
    assert (client, uid, recordings) == (owner, 'u', [OTHER[-1]])
    assert first <= row['started_at'].timestamp() and last >= row['finished_at'].timestamp()


@pytest.mark.asyncio
async def test_held_sound_that_is_released_between_two_questions_waits(
    owner, monkeypatch, sweep, waiting
):  # noqa: F811
    """A release gives it to Go, and Go may have answered just before."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    place = ['held']

    def go(*_):
        answer = StillInGo(None, place[0] == 'go')
        place[0] = 'go'
        return answer

    monkeypatch.setattr(term.batch_pipeline_waiting_sound, 'held', lambda *_: place[0] == 'held')
    monkeypatch.setattr(term.batch_go_privacy, 'still_in_go', go)
    assert await sweep(until(owner)) == (['cut'], 0) and not store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
async def test_held_sound_that_no_release_gives_to_the_recording_does_not_stop_the_term(
    owner, monkeypatch, sweep, waiting
):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58), record_lane_owner='batch_sync_v1'))
    waiting['held'] = True
    assert not go_backfill.supports_target(OTHER[-1], owner.rows[OTHER])
    assert await sweep(until(owner)) == (['erased'], 0)


@pytest.mark.asyncio
async def test_a_cut_that_erases_nothing_else_does_not_wait_for_sound(owner, monkeypatch, sweep, waiting):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58), words(100, 158)))
    waiting['batch'] = waiting['go'] = waiting['held'] = True
    assert await sweep(until(owner)) == (['cut'], 0)
    assert not waiting['asked'] and not store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
async def test_a_recording_that_just_stopped_showing_is_asked_again(owner, monkeypatch, sweep, waiting):  # noqa: F811
    """It showed a conversation when it was read, so nobody asked for its waiting sound."""
    await cards_after(owner, monkeypatch, recording(words(2, 28), words(30, 58)))
    over, waiting['batch'] = until(owner), True
    owner.rows[OTHER]['claims'] = [{'conversation_id': 'card', 'start': at(2), 'end': at(28)}]
    monkeypatch.setattr(
        term.batch_go_privacy,
        'still_in_go',
        lambda *_: owner.rows[OTHER].update(claims=[]) or StillInGo(None, False),
    )
    assert await sweep(over) == (['changed'], 0)
    assert not owner.rows[OTHER].get('deleted_spans') and until(owner) == over + DAY
    assert await sweep(over + DAY) == (['cut'], 0) and not store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'why',
    ['sound in batch', 'sound in go', 'held sound', 'legal hold', 'account being deleted', 'on the list', 'no list'],
)
async def test_it_is_asked_again_right_before_the_erasure(owner, monkeypatch, sweep, waiting, why):  # noqa: F811
    """Between the end of the term and the erasure can be days, for example after a failure."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    assert await sweep(until(owner)) == (['erased'], 0)
    owner.rows[LIST_SENT] = {'sent_at': term.datetime.now(term.timezone.utc)}
    if why == 'legal hold':
        owner.rows['legal_holds', 'u'] = HOLD
    elif why == 'account being deleted':
        owner.rows['account_deletions', 'u'] = {'wipe_status': 'pending_deletion'}
    elif why == 'on the list':
        owner.rows['timed_erasure_keeps', 'u'] = {'listed_at': at(0)}
    elif why == 'no list':
        del owner.rows[LIST_SENT]
    else:
        waiting[{'sound in batch': 'batch', 'sound in go': 'go', 'held sound': 'held'}[why]] = True
    cut = owner.rows[OTHER]['deleted_spans']
    now = term.datetime.now(term.timezone.utc)
    assert term.erasure_waits('u', OTHER[-1], firestore_client=owner)
    row = owner.rows[OTHER]
    assert not store._audio_purge_due(row) and row['deleted_spans'] == cut
    assert timedelta(0) <= until(owner) - now - DAY < timedelta(minutes=5)

    # A day later nothing waits: the recording is erased after all.
    waiting['batch'] = waiting['go'] = waiting['held'] = False
    owner.rows.pop(('legal_holds', 'u'), None)
    owner.rows.pop(('account_deletions', 'u'), None)
    owner.rows.pop(('timed_erasure_keeps', 'u'), None)
    assert await sweep(until(owner)) == (['erased'], 0)
    owner.rows[LIST_SENT] = {'sent_at': term.datetime.now(term.timezone.utc)}
    assert store._audio_purge_due(owner.rows[OTHER])
    assert not term.erasure_waits('u', OTHER[-1], firestore_client=owner)


@pytest.mark.asyncio
async def test_the_purge_stops_when_the_erasure_waits(owner, monkeypatch, sweep, waiting):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    assert await sweep(until(owner)) == (['erased'], 0)
    waiting['batch'] = True
    monkeypatch.setattr(store, 'get_firestore_client', lambda: owner)
    monkeypatch.setattr(
        store, 'go_purge_sources', lambda *_, owed=True, **__: pytest.fail('it went on') if owed else set()
    )
    counted = metrics.AUDIO_PURGES.labels('sound_waits')
    before = counted._value.get()
    assert service.purge_audio('u', OTHER[-1]) is None
    assert counted._value.get() == before + 1 and not store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'path,row',
    [
        (('timed_erasure_keeps', 'u'), {'listed_at': at(0)}),
        (('legal_holds', 'u'), HOLD),
        (('account_deletions', 'u'), {'wipe_status': 'pending_deletion'}),
    ],
    ids=['list', 'legal hold', 'account deletion'],
)
async def test_what_comes_after_that_question_stops_the_erasure_too(
    owner, monkeypatch, sweep, waiting, path, row
):  # noqa: F811
    """Go is asked in between, and that can take seconds."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    assert await sweep(until(owner)) == (['erased'], 0)
    owner.rows[LIST_SENT] = {'sent_at': term.datetime.now(term.timezone.utc)}
    before = dict(owner.rows[OTHER])
    monkeypatch.setattr(store, 'get_firestore_client', lambda: owner)
    sources = store.go_purge_sources

    def asked(*args, owed=True, **kwargs):
        if owed:
            owner.rows[path] = row
            return set()
        return sources(*args, owed=owed, **kwargs)

    monkeypatch.setattr(store, 'go_purge_sources', asked)
    assert service.purge_audio('u', OTHER[-1]) is None
    assert owner.rows[OTHER] == before and (*OTHER[:2], 'deleted_conversations', OTHER[-1]) not in owner.rows
    assert term.erasure_waits('u', OTHER[-1], firestore_client=owner), 'the next sweep puts it off'


@pytest.mark.asyncio
async def test_what_the_owner_deleted_does_not_wait(owner, monkeypatch, sweep, waiting):  # noqa: F811
    """Its last conversation was deleted after the term had cut the hidden time: that is the owner's own erasure."""
    delete(owner, 0, 60)
    (card,) = (await cards_after(owner, monkeypatch, recording(words(2, 58), words(100, 158)))).values()
    assert await sweep(until(owner)) == (['cut'], 0)
    delete_card(owner, card)
    waiting['batch'] = waiting['go'] = True
    owner.rows['timed_erasure_keeps', 'u'] = {'listed_at': at(0)}
    before = dict(owner.rows[OTHER])
    assert store._audio_purge_due(before) and not term.kept_by_now(owner, 'u', before, None)
    assert not term.erasure_waits('u', OTHER[-1], firestore_client=owner) and owner.rows[OTHER] == before


@pytest.mark.asyncio
async def test_a_pass_after_the_term_neither_begins_nor_forgets_the_erasure(
    owner, monkeypatch, sweep, waiting
):  # noqa: F811
    """Only the step that asks what still waits begins it. A later pass of the builder keeps what is owed."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    assert await sweep(until(owner)) == (['erased'], 0)
    await cards_after(owner, monkeypatch, dict(owner.rows[OTHER]), erased=True)
    assert store._audio_purge_due(owner.rows[OTHER]), 'still owed'

    waiting['batch'] = True
    assert term.erasure_waits('u', OTHER[-1], firestore_client=owner)
    look = until(owner)
    await cards_after(owner, monkeypatch, dict(owner.rows[OTHER]))
    assert not store._audio_purge_due(owner.rows[OTHER]), 'the pass began it by itself'
    assert until(owner) == look, 'nobody looks again'


@pytest.mark.asyncio
async def test_a_pass_that_began_before_does_not_forget_the_next_look(owner, monkeypatch, sweep, waiting):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over = until(owner)
    assert await sweep(over) == (['erased'], 0)
    loaded = dict(owner.rows[OTHER])
    waiting['held'] = True
    assert term.erasure_waits('u', OTHER[-1], firestore_client=owner)
    look = until(owner)
    owner.rows[OTHER].update(deleted_copies.stored(loaded, [], datetime.now(timezone.utc)))
    assert look <= until(owner) < look + timedelta(minutes=1), 'nobody looks again'


@pytest.mark.asyncio
@pytest.mark.parametrize('status', ['in_progress', 'processing'])
async def test_a_recording_that_is_not_finished_is_erased_later(
    owner, monkeypatch, sweep, waiting, status
):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over, owner.rows[OTHER]['status'] = until(owner), status
    assert await sweep(over) == (['cut'], 0)
    assert await sweep(over + DAY) == (['not_finished'], 0)
    assert not store._audio_purge_due(owner.rows[OTHER]) and until(owner) == over + 2 * DAY
    owner.rows[OTHER]['status'] = 'completed'
    assert await sweep(over + 2 * DAY) == (['erased'], 0)
    assert until(owner) == over + 3 * DAY and len(owner.rows[OTHER]['deleted_spans']) == 1


STUCK = {
    'sound in batch': ('sound_waits', lambda client, waiting: waiting.update(batch=True)),
    'held sound': ('sound_waits', lambda client, waiting: waiting.update(held=True)),
    'not finished': ('not_finished', lambda client, waiting: client.rows[OTHER].update(status='processing')),
    'the purge fails': ('not_erased', lambda client, waiting: None),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('reason,stop', STUCK.values(), ids=STUCK.keys())
async def test_a_recording_that_is_cut_and_not_erased_is_late(
    owner, monkeypatch, sweep, waiting, reason, stop
):  # noqa: F811
    """Its words are still stored, so an alert has to hear of it before the thirtieth day."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over, count = until(owner), metrics.HIDDEN_SPEECH_LATE.labels(reason)._value
    stop(owner, waiting)
    before, at_once = count.get(), 'erased' if reason == 'not_erased' else 'cut'
    assert await sweep(over + timedelta(minutes=4)) == ([at_once], 0) and count.get() == before
    for day in range(1, 5):
        assert await sweep(over + day * DAY + timedelta(minutes=4 + day)) == ([reason], 0)
        assert count.get() == before + day


@pytest.mark.asyncio
async def test_a_list_that_gets_old_after_the_cut_is_late_too(owner, monkeypatch, sweep, waiting):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over, count = until(owner), metrics.HIDDEN_SPEECH_LATE.labels('no_list')._value
    waiting['batch'], before = True, count.get()
    assert await sweep(over) == (['cut'], 0)
    del owner.rows[LIST_SENT]
    assert await sweep(over + DAY + timedelta(minutes=5), None) == (['no_list'], 0) and count.get() == before + 1


@pytest.mark.asyncio
async def test_a_recording_that_still_shows_a_conversation_is_not_late(
    owner, monkeypatch, sweep, waiting
):  # noqa: F811
    """It goes with that conversation, as after any deletion."""
    await cards_after(owner, monkeypatch, recording(words(2, 58), words(100, 158)))
    waiting['batch'] = True
    assert await sweep(until(owner)) == (['cut'], 0)
    assert until(owner) is None and owner.rows[OTHER]['claims']


@pytest.mark.asyncio
async def test_sound_that_arrives_after_the_cut_is_shown_and_the_recording_stays(
    owner, monkeypatch, sweep, waiting
):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    assert await sweep(until(owner)) == (['erased'], 0)
    waiting['batch'] = True
    assert term.erasure_waits('u', OTHER[-1], firestore_client=owner)
    waiting['batch'] = False
    held = dict(owner.rows[OTHER])
    held['transcript_segments'] = recording(words(2, 58), words(100, 158))['transcript_segments']
    held['finished_at'] = at(158)
    cards = await cards_after(owner, monkeypatch, held)
    assert list(cards) == [(100, 158)], 'the late sound, and not the time that the term cut'
    if (look := until(owner)) is not None:
        assert (await sweep(look))[0] != ['erased']
    assert not store._audio_purge_due(owner.rows[OTHER])
