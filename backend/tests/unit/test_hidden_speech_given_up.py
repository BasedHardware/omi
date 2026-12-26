"""Hidden speech of an owner who also refuses cloud storage does not wait for its term (conversations_v3_hidden_speech.py)."""

from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3 as store, conversations_v3_hidden_speech as term
from database.batch_go_privacy import StillInGo
from tests.unit.fixtures.deleted_copies_owner import (  # noqa: F401 -- owner is a fixture
    MARK,
    OTHER,
    Masked,
    at,
    cards_after,
    owner,
    recording,
    words,
)
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_hidden_speech_term import DAY, HOLD, LIST_SENT, sweep, until  # noqa: F401 -- sweep is a fixture
from utils.conversations.v3 import service

ACCOUNT = ('users', 'u')
SYNC_OFF = {'data_protection_level': 'enhanced', 'private_cloud_sync_enabled': False}
E2EE = {'data_protection_level': 'e2ee'}
CHANGING = {'data_protection_level': 'standard', 'migration_status': {'target_level': 'enhanced'}}
# The conversation of the first minute was deleted. The second line is in the clock margin after it.
SURE, MARGIN = words(2, 58), words(60.5, 63)


LOOK_MINUTES = service.GIVEN_UP_LOOK_MINUTES  # The sweep fixture turns it off.


@pytest.fixture
def look(owner, sweep, monkeypatch):  # noqa: F811
    """The first sweep of an hour."""
    whole = StrictFirestore.get_all
    monkeypatch.setattr(
        StrictFirestore,
        'get_all',
        lambda self, refs, **k: (
            Masked(self).get_all(refs, **k) if set(k) == {'field_paths'} else whole(self, refs, **k)
        ),
    )
    monkeypatch.setattr(service, 'GIVEN_UP_LOOK_MINUTES', LOOK_MINUTES)
    done = []
    end = term.end_given_up
    monkeypatch.setattr(term, 'end_given_up', lambda *a: done.append(end(*a)) or done[-1])

    async def run(now=None):
        done.clear()
        ended = await sweep(now or datetime.now(timezone.utc).replace(minute=0))
        assert ended == ([], 0), 'no term is over'
        return list(done)

    return run


def again(client, held):
    """The recording for a next pass, with all that was written on it."""
    return {
        **held,
        **{key: value for key, value in client.rows[OTHER].items() if key not in ('v3_pending', '_test_revision')},
    }


def hidden(client):
    return [(span['start'], span['end'], span['sure']) for span in client.rows[OTHER]['v3_hidden_spans']]


def cuts(client):
    return [(cut['start'], cut['end']) for cut in client.rows[OTHER].get('deleted_spans') or []]


@pytest.mark.asyncio
@pytest.mark.parametrize('account', [SYNC_OFF, E2EE], ids=['cloud sync off', 'E2EE'])
async def test_what_was_surely_deleted_goes_at_once(owner, monkeypatch, look, account):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(SURE))
    owner.rows[ACCOUNT] = account
    # Its owner asks, so the operators' list of accounts does not stop it.
    owner.rows['timed_erasure_keeps', 'u'] = {'listed_at': at(0)}
    assert await look() == ['given_up']
    row = owner.rows[OTHER]
    assert cuts(owner) == [(at(2), at(58))] and store._audio_purge_due(row)
    assert (row['v3_hides_speech'], hidden(owner), until(owner)) == (False, [], None)
    assert not term.erasure_waits(
        'u', OTHER[-1], firestore_client=owner
    ), 'the list is not asked before the purge either'
    assert await look() == [], 'once'


@pytest.mark.asyncio
@pytest.mark.parametrize('account', [None, {}, {'data_protection_level': 'enhanced'}, CHANGING])
async def test_other_accounts_wait_for_the_term(owner, monkeypatch, look, account):  # noqa: F811
    """A change of the protection level refuses storage for a while. Its owner gave up nothing."""
    await cards_after(owner, monkeypatch, recording(SURE))
    if account is not None:
        owner.rows[ACCOUNT] = account
    before = dict(owner.rows[OTHER])
    assert await look() == [] and owner.rows[OTHER] == before


@pytest.mark.asyncio
async def test_speech_that_may_not_have_been_deleted_waits(owner, monkeypatch, look, sweep):  # noqa: F811
    held = recording(SURE, MARGIN)
    assert not await cards_after(owner, monkeypatch, held)
    assert hidden(owner) == [(at(2), at(58), True), (at(60.5), at(63), False)]
    owner.rows[ACCOUNT], over = SYNC_OFF, until(owner)
    assert await look() == ['given_up']
    row = owner.rows[OTHER]
    assert cuts(owner) == [(at(2), at(58))] and hidden(owner) == [(at(60.5), at(63), False)]
    assert row['v3_hides_speech'] and until(owner) == over and not store._audio_purge_due(row)
    assert await look() == []

    # The next pass keeps it as it is. Then the operators' list stops the end of the term, as for any other account.
    assert not await cards_after(owner, monkeypatch, again(owner, held))
    assert hidden(owner) == [(at(60.5), at(63), False)] and until(owner) == over
    owner.rows['timed_erasure_keeps', 'u'] = {'listed_at': at(0)}
    assert await sweep(over) == (['listed'], 0)
    del owner.rows['timed_erasure_keeps', 'u']
    assert await sweep(over + DAY) == (['erased'], 0)


@pytest.mark.asyncio
async def test_with_e2ee_all_of_it_goes(owner, monkeypatch, look):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(SURE, MARGIN, words(100, 158)))
    owner.rows[ACCOUNT] = E2EE
    assert await look() == ['given_up']
    assert cuts(owner) == [(at(2), at(58)), (at(60.5), at(63))] and hidden(owner) == []
    assert not store._audio_purge_due(owner.rows[OTHER]), 'a conversation still shows the rest'


@pytest.mark.asyncio
async def test_a_legal_hold_stops_it(owner, monkeypatch, look):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(SURE))
    owner.rows[ACCOUNT], owner.rows['legal_holds', 'u'] = E2EE, HOLD
    before = dict(owner.rows[OTHER])
    assert await look() == ['legal_hold'] and owner.rows[OTHER] == before


@pytest.mark.asyncio
@pytest.mark.parametrize('why', ['asked for', 'waits for the builder'])
async def test_the_builder_comes_first(owner, monkeypatch, look, why):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(SURE))
    if why == 'asked for':
        owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    else:
        owner.rows[OTHER]['v3_pending'] = True
    owner.rows[ACCOUNT] = SYNC_OFF
    before = dict(owner.rows[OTHER])
    assert await look() == ['changed'] and owner.rows[OTHER] == before


@pytest.mark.asyncio
@pytest.mark.parametrize('listed', [False, True])
async def test_the_erasure_waits_for_sound_that_nobody_was_shown(owner, monkeypatch, look, sweep, listed):  # noqa: F811
    """The words are cut at once. The recording with its sound goes when nothing of it waits, whatever the list says."""
    await cards_after(owner, monkeypatch, recording(SURE))
    owner.rows[ACCOUNT] = SYNC_OFF
    if listed:
        owner.rows['timed_erasure_keeps', 'u'] = {'listed_at': at(0)}
    waits = {'sound': True}
    monkeypatch.setattr(term.batch_go_privacy, 'still_in_go', lambda *_: StillInGo(None, waits['sound']))
    now = datetime.now(timezone.utc).replace(minute=0)
    assert await look(now) == ['given_up']
    assert cuts(owner) == [(at(2), at(58))] and hidden(owner) == []
    assert not store._audio_purge_due(owner.rows[OTHER]) and until(owner) == now + DAY
    monkeypatch.setattr(service, 'GIVEN_UP_LOOK_MINUTES', 0)
    assert await sweep(now + DAY) == (['sound_waits'], 0)
    waits['sound'] = False
    assert await sweep(now + 2 * DAY) == (['erased'], 0)
    assert store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
@pytest.mark.parametrize('account', [SYNC_OFF, E2EE], ids=['cloud sync off', 'E2EE'])
async def test_go_learns_of_the_refusal_later(owner, monkeypatch, look, sweep, account):  # noqa: F811
    """The notice was lost, so Go still names words of that time and their term. It erases them long before that."""
    await cards_after(owner, monkeypatch, recording(SURE))
    owner.rows[ACCOUNT] = account
    now = datetime.now(timezone.utc).replace(minute=0)
    go = {'until': now + 29 * DAY}
    monkeypatch.setattr(term.batch_go_privacy, 'still_in_go', lambda *_: StillInGo(go['until'], False))
    assert await look(now) == ['given_up'] and until(owner) == now + DAY
    monkeypatch.setattr(service, 'GIVEN_UP_LOOK_MINUTES', 0)
    assert await sweep(now + DAY) == (['go_waits'], 0) and until(owner) == now + 2 * DAY
    go['until'] = None
    assert await sweep(now + 2 * DAY) == (['erased'], 0)
    assert store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
async def test_a_recording_that_the_term_cut_is_not_kept_until_the_end_of_go(owner, monkeypatch, sweep):  # noqa: F811
    """Go hid more words after the term's cut, and then the owner refused storage: nothing is left here to name that."""
    await cards_after(owner, monkeypatch, recording(SURE))
    over, owner.rows[OTHER]['status'] = until(owner), 'in_progress'
    assert await sweep(over) == (['cut'], 0) and until(owner) == over + DAY
    owner.rows[OTHER]['status'] = 'completed'
    monkeypatch.setattr(term.batch_go_privacy, 'still_in_go', lambda *_: StillInGo(over + 29 * DAY, False))
    assert await sweep(over + DAY) == (['go_waits'], 0) and until(owner) == over + 2 * DAY


@pytest.mark.asyncio
async def test_a_cut_takes_no_line_that_still_waits(owner, monkeypatch, look):  # noqa: F811
    """A line that ends in the clock margin overlaps one that was surely deleted."""
    held = recording(words(2, 58), words(57, 63))
    assert not await cards_after(owner, monkeypatch, held)
    owner.rows[ACCOUNT], over = SYNC_OFF, until(owner)
    assert await look() == ['given_up']
    ((_, end),) = cuts(owner)
    assert end < at(57)
    assert not await cards_after(owner, monkeypatch, again(owner, held))
    assert hidden(owner) == [(at(57), at(63), False)] and until(owner) == over


@pytest.mark.asyncio
async def test_it_is_looked_for_once_an_hour(owner, monkeypatch, look):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(SURE))
    owner.rows[ACCOUNT] = SYNC_OFF
    first = datetime.now(timezone.utc).replace(minute=0)
    assert [await look(first + timedelta(minutes=minute)) for minute in (5, 55, 4)] == [[], [], ['given_up']]


def test_only_recordings_with_something_to_cut_are_named(owner, monkeypatch, look):  # noqa: F811
    monkeypatch.setattr(term, 'OWNERS', 1)
    for uid, account, sure in (
        ('off', SYNC_OFF, True), ('margin', SYNC_OFF, False), ('e2ee', E2EE, False), ('usual', {}, True), ('gone', None, True)
    ):  # fmt: skip
        if account is not None:
            owner.rows['users', uid] = account
        span = {'start': at(2), 'end': at(58), 'deleted_by': ['gone'], 'sure': sure}
        owner.rows['users', uid, 'conversations', 'r'] = {'v3_hidden_until': at(90), 'v3_hidden_spans': [span]}
    owner.rows['users', 'off', 'conversations', 'over'] = {'v3_hidden_until': at(10), 'v3_hidden_spans': [span]}
    owner.rows['users', 'off', 'conversations', 'cut'] = {'v3_hidden_until': at(90), 'v3_hidden_spans': []}
    assert sorted(term.given_up(owner, at(60))) == [('e2ee', 'r', True), ('off', 'r', False)]
