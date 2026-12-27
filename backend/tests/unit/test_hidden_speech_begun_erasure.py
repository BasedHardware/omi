"""An erasure that the end of a term began is finished, or somebody hears of it (conversations_v3_hidden_speech.py)."""

from contextlib import nullcontext
from datetime import datetime, timedelta

import pytest

from database import conversations_v3 as store, conversations_v3_hidden_speech as term
from database.batch_go_privacy import StillInGo
from tests.unit.fixtures.deleted_copies_owner import (  # noqa: F401 -- owner is a fixture
    MARK,
    OTHER,
    at,
    builder,
    cards_after,
    delete,
    delete_card,
    owner,
    recording,
    words,
)
from tests.unit.test_hidden_speech_term import DAY, HOLD, LIST_SENT, sweep, until  # noqa: F401 -- sweep is a fixture
from tests.unit.test_hidden_speech_term_waits import waiting  # noqa: F401 -- a fixture
from utils.conversations.v3 import deleted_copies, metrics, service

MARGIN = timedelta(minutes=5)
SECOND = ('users', 'u', 'conversations', 'second')


def late():
    return {
        sample.labels['reason']: sample.value
        for family in metrics.HIDDEN_SPEECH_LATE.collect()
        for sample in family.samples
        if sample.name.endswith('_total')
    }


@pytest.fixture
def hourly(owner, monkeypatch, sweep):  # noqa: F811
    """The sweeps from then on: the purges that are due, then the terms. The sound is erased only while storage works."""
    clock, erased = {}, []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock['now']

    def remove(uid, rid, **_):
        if not clock['storage works']:
            raise RuntimeError('storage is down')
        erased.append(rid)

    monkeypatch.setattr(term, 'datetime', Clock)
    monkeypatch.setattr(service.legal_holds, 'assert_account_deletion_permitted', lambda uid: None)
    monkeypatch.setattr(service.batch_go_privacy, 'close_conversation', lambda uid, cid: True)
    monkeypatch.setattr(service.cloud_tasks, 'is_conversation_batch_purge_dispatch_configured', lambda: False)
    monkeypatch.setattr(service.storage, 'audio_purge_gate', lambda uid: nullcontext())
    monkeypatch.setattr(service.storage, 'delete_privacy_conversation_audio', remove)
    monkeypatch.setattr(
        service.conversations_db, 'update_conversation', lambda uid, rid, fields: owner.rows[OTHER].update(fields)
    )

    async def run(start, hours, storage_works=True, list_age=timedelta(hours=1)):
        """The hour in which the sound was erased, or None, and what the looks of the term answered by then."""
        looks = []
        for hour in range(hours):
            now = start + timedelta(hours=hour)
            clock.update({'now': now, 'storage works': storage_works})
            owner.rows[LIST_SENT] = {'sent_at': now - list_age}
            row = owner.rows[OTHER]
            if store._audio_purge_due(row) and (row.get('v3_audio_purge_retry_after') or now) <= now:
                try:
                    service.purge_audio('u', OTHER[-1])
                except RuntimeError:
                    pass
            looks += (await sweep(now, list_age))[0]
            if erased:
                return hour, looks
        return None, looks

    return run


async def begun(client, monkeypatch, sweep, hourly):  # noqa: F811
    """Its term is over, and the first try to erase its sound failed half way. Returns the end of the term."""
    await cards_after(client, monkeypatch, recording(words(2, 58)))
    over = until(client)
    assert await sweep(over) == (['erased'], 0)
    assert await hourly(over + MARGIN, 1, storage_works=False) == (None, [])
    row = client.rows[OTHER]
    assert row['deleted'] and store._audio_purge_due(row), 'the claim is made, and the sound is there'
    return over


@pytest.mark.asyncio
@pytest.mark.parametrize('why', ['no list', 'sound in batch', 'legal hold', 'an account deletion that is cancelled'])
async def test_what_stops_an_erasure_that_has_begun_only_puts_it_off(
    owner, monkeypatch, sweep, waiting, hourly, why
):  # noqa: F811
    over = await begun(owner, monkeypatch, sweep, hourly)
    waiting['batch'] = why == 'sound in batch'
    if why == 'legal hold':
        owner.rows['legal_holds', 'u'] = HOLD
    if why.startswith('an account deletion'):
        owner.rows['account_deletions', 'u'] = {'wipe_status': 'pending_deletion'}
    before, reason = late(), {'no list': 'no_list', 'sound in batch': 'not_erased', 'legal hold': 'legal_hold'}
    reason = reason.get(why, 'owner_deleting')
    old = timedelta(days=4) if why == 'no list' else timedelta(hours=1)
    assert await hourly(over + 2 * MARGIN, 73, list_age=old) == (None, [reason] * 3)
    row = owner.rows[OTHER]
    assert row['deleted'] and row['v3_audio_purge_pending'], 'still owed'
    assert late() == {**before, reason: before[reason] + 3}, 'and somebody hears of it every day'

    waiting['batch'] = False
    for path in ('legal_holds', 'account_deletions'):
        owner.rows.pop((path, 'u'), None)
    hour, _ = await hourly(over + 3 * DAY + 3 * MARGIN, 48)
    assert hour is not None and hour <= 24 and not owner.rows[OTHER]['v3_audio_purge_pending']
    await sweep(over + 6 * DAY)
    assert until(owner) is None, 'nobody looks at it any more'


@pytest.mark.asyncio
async def test_an_erasure_that_never_succeeds_is_late_every_day(
    owner, monkeypatch, sweep, waiting, hourly
):  # noqa: F811
    over = await begun(owner, monkeypatch, sweep, hourly)
    before = late()
    assert await hourly(over + 2 * MARGIN, 5 * 24, storage_works=False) == (None, ['not_erased'] * 4)
    assert late() == {**before, 'not_erased': before['not_erased'] + 4}


@pytest.mark.asyncio
async def test_the_erasure_that_the_owner_began_does_not_wait_and_is_late_too(
    owner, monkeypatch, sweep, waiting, hourly
):  # noqa: F811
    """Its last conversation is deleted while the recording still hides speech."""
    delete(owner, 0, 60)
    (card,) = (await cards_after(owner, monkeypatch, recording(words(2, 58), words(100, 158)))).values()
    over = until(owner)
    delete_card(owner, card)
    waiting['batch'], before = True, late()
    assert await hourly(over - 3 * DAY + MARGIN, 6 * 24, storage_works=False) == (None, ['not_erased'] * 3)
    assert late()['not_erased'] == before['not_erased'] + 2, 'from a day after the term'
    assert await hourly(over + 3 * DAY + MARGIN, 1) == (0, ['changed'])


async def hidden_in_two_passes(client, monkeypatch, *, days):
    """The second part came that many days after the first. The deletion is as old as the first part."""
    await cards_after(client, monkeypatch, recording(words(2, 28)))
    row = client.rows[OTHER]
    first = row['v3_hidden_since'] - days * DAY
    client.rows[MARK]['deleted_at'] = first
    (span,) = row['v3_hidden_spans']
    end = first + term.TERM
    row.update(v3_hidden_since=first, v3_hidden_until=end, v3_hidden_spans=[{**span, 'until': end}])
    more = recording(words(2, 28), words(100, 128))
    client.rows[MARK]['finished_at'] = client.rows[MARK]['started_at'] + timedelta(seconds=130)
    await cards_after(client, monkeypatch, {**row, 'transcript_segments': more['transcript_segments']})
    ends = [span['until'] for span in client.rows[OTHER]['v3_hidden_spans']]
    assert client.rows[OTHER]['v3_hidden_since'] == first and ends[0] == end and len(ends) == 2
    return first, end, ends[1]


@pytest.mark.asyncio
async def test_a_part_that_was_hidden_much_later_keeps_the_first_one_and_that_is_late(
    owner, monkeypatch, sweep, waiting
):  # noqa: F811
    """Only the whole recording can be erased. The later part has 14 days of its own, which passes the thirtieth day."""
    first, end, last = await hidden_in_two_passes(owner, monkeypatch, days=20)
    assert last - first > 30 * DAY
    assert await sweep(end) == (['cut'], 0)
    assert len(owner.rows[OTHER]['v3_hidden_spans']) == 1 and until(owner) == end + DAY
    before = late()
    assert await sweep(end + DAY) == (['part_waits'], 0) and late() == before, 'its first 27 days are not over'
    assert await sweep(end + 2 * DAY) == (['part_waits'], 0)
    assert late() == {**before, 'part_waits': before['part_waits'] + 1}, 'two days before the thirtieth'
    assert await sweep(end + 3 * DAY, timedelta(days=5)) == (['no_list'], 0)
    assert late()['no_list'] == before['no_list'] + 1, 'whatever stops it'
    assert not store._audio_purge_due(owner.rows[OTHER]) and await sweep(last) == (['erased'], 0)


@pytest.mark.asyncio
async def test_words_that_go_keeps_do_not_stop_the_daily_look(owner, monkeypatch, sweep, waiting):  # noqa: F811
    """They only put off a cut, and there is nothing to cut on these days."""
    _, end, last = await hidden_in_two_passes(owner, monkeypatch, days=20)
    assert await sweep(end) == (['cut'], 0)
    monkeypatch.setattr(term.batch_go_privacy, 'still_in_go', lambda *_: StillInGo(last, False))
    assert await sweep(end + DAY) == (['part_waits'], 0) and until(owner) == end + 2 * DAY


@pytest.mark.asyncio
async def test_a_part_that_is_hidden_after_the_cut_does_not_begin_the_time_again(
    owner, monkeypatch, sweep, waiting
):  # noqa: F811
    """The sound that the erasure waited for was deleted too. The first part is stored all this time."""
    await cards_after(owner, monkeypatch, recording(words(2, 28)))
    row, over = owner.rows[OTHER], until(owner)
    first = row['v3_hidden_since']
    waiting['batch'] = True
    assert await sweep(over) == (['cut'], 0) and row['v3_hidden_since'] == first
    await cards_after(owner, monkeypatch, dict(row))
    more = recording(words(2, 28), words(30, 58))['transcript_segments']
    await cards_after(owner, monkeypatch, {**owner.rows[OTHER], 'transcript_segments': more})
    row = owner.rows[OTHER]
    assert len(row['v3_hidden_spans']) == 1 and row['v3_hidden_since'] == first and until(owner) <= over + DAY


@pytest.mark.asyncio
async def test_two_ends_within_the_time_are_not_late(owner, monkeypatch, sweep, waiting):  # noqa: F811
    first, end, last = await hidden_in_two_passes(owner, monkeypatch, days=12 + 1)
    assert end < last <= first + 27 * DAY + MARGIN
    before, now = late(), end
    while now < last:
        assert (await sweep(now))[0] in ([], ['cut'], ['part_waits'])
        now += timedelta(hours=6)
    assert await sweep(now) == (['erased'], 0) and late() == before


@pytest.mark.asyncio
async def test_a_later_pass_keeps_the_daily_look_and_the_first_time(owner, monkeypatch, sweep, waiting):  # noqa: F811
    first, end, _ = await hidden_in_two_passes(owner, monkeypatch, days=20)
    assert await sweep(end) == (['cut'], 0)
    await cards_after(owner, monkeypatch, dict(owner.rows[OTHER]))
    assert owner.rows[OTHER]['v3_hidden_since'] == first and until(owner) <= end + DAY


@pytest.mark.asyncio
@pytest.mark.parametrize('begins', [-10, 60], ids=['another recording shows it', 'it shows it itself'])
async def test_a_part_that_was_cut_goes_after_the_last_hidden_one_was_opened(
    owner, monkeypatch, sweep, waiting, begins
):  # noqa: F811
    """An operator opens the deletion, and two recordings have the words. The earlier one shows them, so the one that
    was cut can hide nothing and show nothing. What its term cut is stored in it until somebody looks."""
    _, end, _ = await hidden_in_two_passes(owner, monkeypatch, days=20)
    assert await sweep(end) == (['cut'], 0)
    same = {**words(100, 128), 'start': 100 - begins, 'end': 128 - begins}
    owner.rows[SECOND] = recording(same, v3_pending_since=at(begins), started_at=at(begins), created_at=at(begins))
    owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    builder(monkeypatch)
    for _ in range(3):
        owner.rows[OTHER]['v3_pending'] = owner.rows[SECOND]['v3_pending'] = True
        await service.reconcile('u')
    row, alone = owner.rows[OTHER], begins < 0
    assert not row['v3_hides_speech'] and bool(row['claims']) is not alone
    assert bool(owner.rows[SECOND]['claims']) is alone
    assert await sweep(end + DAY + MARGIN) == (['erased'] if alone else [], 0)
    assert store._audio_purge_due(row) is alone and (until(owner) is None) is not alone


CUT = {'conversation_id': deleted_copies.TERM_CUT, 'start': at(2), 'end': at(28), 'until': at(3600), 'deleted_by': []}
CLAIM = {'conversation_id': 'card', 'start': at(100), 'end': at(128)}


@pytest.mark.parametrize('look', [None, at(3000), at(9000) + 5 * DAY], ids=['no look', 'a look is due', 'one far away'])
@pytest.mark.parametrize('hid', [True, False])
def test_a_recording_that_was_cut_and_shows_nothing_is_looked_at_within_a_day(hid, look):
    """However it came to that. One that shows something needs no look, and one that was not cut does not either."""
    row = {**recording(words(2, 28), words(100, 128)), 'id': 'other', 'v3_hides_speech': hid}
    row.update(v3_hidden_since=at(5), v3_hidden_until=look, deleted_spans=[CUT], claims=[CLAIM])
    row[deleted_copies.COMPARED] = True
    now = at(9000)
    kept = {**row, **deleted_copies.stored(row, [], now)}
    assert kept['v3_hidden_until'] == min(look or now + DAY, now + DAY) and kept['v3_hidden_since'] == at(5)
    assert not kept['v3_hides_speech'] and not kept.get('v3_hidden_spans')
    for shows, cuts in (([CLAIM], [CUT]), ([], [{**CUT, 'conversation_id': 'gone'}])):
        kept = {**row, 'deleted_spans': cuts}
        kept.update(deleted_copies.stored(kept, shows, now))
        assert kept['v3_hidden_until'] == (None if hid else look)


def test_so_is_one_that_still_hides_another_part(owner):  # noqa: F811
    """It showed something until this pass, so nobody looked, and the other part waits for its own end."""
    held = {**recording(words(30, 58)), 'id': 'other', 'deleted_spans': [CUT]}
    deleted_copies.find(owner, 'u', [held])
    now = at(9000)
    assert deleted_copies.stored(held, [], now)['v3_hidden_until'] == now + DAY
    assert deleted_copies.stored(held, [CLAIM], now)['v3_hidden_until'] > now + 13 * DAY
