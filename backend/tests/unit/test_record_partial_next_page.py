"""A page that settled as partial does not hold back the audio behind it; the run still ends only when every page did."""

from collections import Counter
from datetime import datetime, timezone

from google.api_core.exceptions import NotFound
import pytest

from config import record_partial as config
from database.record_partial import NEXT_PAGE_ALLOWANCE, next_page_turn
from tests.unit.test_record_partial import ROW, audio, expire_receipt, finish, pending, source  # noqa: F401
from utils.batch_pipeline import live, record_partial
from utils.batch_pipeline.record_lease_append import wake_partial
from utils.conversations.v3.policy import transcription_pending

HOUR = 3600
DAY = 24 * HOUR
OPENING = datetime(2027, 1, 10, 2, tzinfo=timezone.utc).timestamp()  # The allowance's day begins.
NOW = OPENING + 8 * HOUR  # Nobody has a turn any more, so what is left goes to whoever asks.


@pytest.fixture
def pages(source, audio, monkeypatch):  # noqa: F811
    """Three pages of two, two and one units; the first one is admitted."""
    monkeypatch.setattr(config, 'PAGE_UNITS', 2)
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '100')
    for i in range(5):
        audio.add(100 + 40 * i, frames=16)
    assert finish(source) == 'partial_finished'
    return source


def run_of(source):  # noqa: F811
    return pending(source)['partial_run']


def content_of(source, page):  # noqa: F811
    return record_partial.page_content({**run_of(source), 'page': page})


def settle(source, page, status, **fields):  # noqa: F811
    key = 'synthetic/' + content_of(source, page)
    source[0].run(lambda tx: tx.put('content', key, {**tx.get('content', key), 'status': status, **fields}))


def ledger(source, page):  # noqa: F811
    return source[0].run(lambda tx: tx.get('content', 'synthetic/' + content_of(source, page)))


def admitted(source):  # noqa: F811
    """Units per page, in page order."""
    units = [
        row['projection_binding']['content_id'] for row in source[1].rows.values() if row.get('projection_binding')
    ]
    return [units.count(content_of(source, page)) for page in range(3)]


def allowance(source):  # noqa: F811
    return source[0].run(lambda tx: tx.get('control', NEXT_PAGE_ALLOWANCE))


def spent(source, units, day='2027-01-10', accounts=None, waiting=None):  # noqa: F811
    state = {'day': day, 'units': units, 'accounts': accounts or {}, 'waiting': waiting or {}}
    source[0].run(lambda tx: tx.put('control', NEXT_PAGE_ALLOWANCE, state))
    return state


def copies(source):  # noqa: F811
    """How many jobs exist for each piece of sound."""
    return Counter(row['capture_at'] for row in source[1].rows.values() if row.get('projection_binding'))


async def drain(audio, times=1, now=NOW):  # noqa: F811
    for _ in range(times):
        result = await audio.drain(now=now)
    return result


async def test_audio_behind_a_partial_page_is_admitted_once(pages, audio):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    await drain(audio, 4)
    first = content_of(pages, 0)
    assert run_of(pages)['page'] == 1 and run_of(pages)['open_pages'] == [first]
    assert admitted(pages) == [2, 2, 0]  # The second page is still being transcribed, so the third one waits for it.
    settle(pages, 1, 'completed')
    await drain(audio, 4)
    assert admitted(pages) == [2, 2, 1]
    assert run_of(pages)['open_pages'] == [first]


@pytest.mark.parametrize('order', [(0, 1, 2), (2, 1, 0), (1, 2, 0)])
async def test_run_completes_only_after_every_page_settled(pages, audio, order):  # noqa: F811
    await drain(audio, 2)
    for page in range(3):
        settle(pages, page, 'partial')
        await drain(audio, 2)
    assert run_of(pages)['page'] == 2 and run_of(pages)['open_pages'] == [content_of(pages, 0), content_of(pages, 1)]
    for page in order:
        assert not run_of(pages)['complete']
        assert transcription_pending(pages[1].rows[ROW])
        settle(pages, page, 'completed')
        await drain(audio, 2)
    run = run_of(pages)
    assert run['complete'] and run['open_pages'] == []
    assert not transcription_pending(pages[1].rows[ROW])
    assert run['coverage'] == [{'start': (100 + 40 * i) * 16000, 'end': (100 + 40 * i) * 16000 + 16} for i in range(5)]
    assert admitted(pages) == [2, 2, 1]


async def test_an_open_page_keeps_its_receipt_behind_the_run(pages, audio):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    await drain(audio, 2)
    settle(pages, 0, 'partial', expires_at=datetime.fromtimestamp(NOW + 13 * DAY, timezone.utc))
    await drain(audio)
    assert ledger(pages, 0)['expires_at'] == datetime.fromtimestamp(NOW + 45 * DAY, timezone.utc)
    assert ledger(pages, 0)['status'] == 'partial'


async def test_a_run_without_any_receipt_left_is_deferred(pages, audio):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    await drain(audio, 2)
    for page in (1, 2):
        settle(pages, page, 'completed')
        if page == 1:
            await drain(audio, 2)
    expire_receipt(pages, content_of(pages, 0))
    assert await drain(audio) == {'outcome': 'partial', 'page_receipt_expired': True}
    assert not run_of(pages)['complete']


async def test_daily_allowance_is_shared_and_opens_again_the_next_day(pages, audio, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '3')
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    state = spent(pages, 2)
    before = run_of(pages)
    for _ in range(3):
        assert await drain(audio) == {'outcome': 'partial'}
    assert run_of(pages) == before and admitted(pages) == [2, 0, 0]
    assert allowance(pages) == state
    await drain(audio, 3, now=NOW + DAY)
    mine = {pending(pages)['owner_key']: 2}
    assert allowance(pages) == {'day': '2027-01-11', 'units': 2, 'accounts': mine, 'waiting': {}}
    assert admitted(pages) == [2, 2, 0]


async def test_a_page_larger_than_the_allowance_still_gets_one_turn_a_day(pages, audio, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '1')
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    await drain(audio, 2)
    settle(pages, 1, 'partial')
    assert await drain(audio) == {'outcome': 'partial'}
    assert admitted(pages) == [2, 2, 0]


async def test_pages_that_settle_in_order_use_no_allowance(pages, audio):  # noqa: F811
    await drain(audio, 2)
    for page in range(3):
        settle(pages, page, 'completed')
        await drain(audio, 2)
    assert run_of(pages)['complete'] and admitted(pages) == [2, 2, 1]
    assert not allowance(pages)


async def test_zero_allowance_keeps_pages_strictly_serial(pages, audio, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '0')
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    before = run_of(pages)
    assert await drain(audio, 3) == {'outcome': 'partial'}
    assert run_of(pages) == before and admitted(pages) == [2, 0, 0]


def finish_units(source, page, *numbers):  # noqa: F811
    """What the projection writes on a page when one of its units has landed."""
    content = content_of(source, page)
    settle(source, page, 'partial', processed_segment_ids=[record_partial.digest([content, n]) for n in numbers])


async def upload(source, audio, start):  # noqa: F811
    """New sound reaches the recording: the run is restarted and planned again."""
    audio.add(start, frames=16)
    wake_partial(source[0], 'synthetic', 'record', NOW)
    await drain(audio)
    run = run_of(source)
    plan = audio.artifacts.load_record_plan(record_partial.seed_for(pending(source)), run['plan_uri'])
    return run, [unit[0] for unit in plan['units']]


async def open_every_page(pages, audio):  # noqa: F811
    """Pages at 100 and 140, 180 and 220, and 260. One unit of each is held, any other one is finished."""
    await drain(audio, 2)
    finish_units(pages, 0, 1)
    await drain(audio, 2)
    finish_units(pages, 1, 0)
    await drain(audio, 2)
    settle(pages, 2, 'partial')
    assert admitted(pages) == [2, 2, 1]
    return [content_of(pages, page) for page in range(3)]


async def test_a_new_upload_plans_no_unit_of_an_admitted_page_again(pages, audio):  # noqa: F811
    """Neither the finished ones nor the held ones, however often new sound arrives."""
    contents = await open_every_page(pages, audio)
    for n in range(3):
        run, planned = await upload(pages, audio, 500 + 40 * n)
        assert planned == [500 + 40 * n]
        assert run['generation'] == 2 + n and run['open_pages'] == contents and not run['complete']
        assert run['coverage'][:5] == [{'start': at * 16000, 'end': at * 16000 + 16} for at in range(100, 261, 40)]
        await drain(audio)
        settle(pages, 0, 'partial')
        contents = [*contents, content_of(pages, 0)]
    assert set(copies(pages).values()) == {1} and len(copies(pages)) == 8


async def test_a_unit_still_being_transcribed_is_not_planned_again(pages, audio):  # noqa: F811
    await drain(audio, 2)
    first = content_of(pages, 0)
    settle(pages, 0, 'processing', processed_segment_ids=[record_partial.digest([first, 0])])
    run, planned = await upload(pages, audio, 500)
    assert planned == [180, 220, 260, 500] and run['open_pages'] == [first]
    before = run_of(pages)
    assert await drain(audio, 2) == {'outcome': 'partial'}
    assert run_of(pages) == before and copies(pages) == {100: 1, 140: 1}  # The audio behind it waits as before.
    pages[0].run(lambda tx: tx.put('content', f'synthetic/{first}', {'status': 'completed'}))
    await drain(audio)
    assert copies(pages) == {100: 1, 140: 1, 180: 1, 220: 1}
    assert not allowance(pages)  # Every earlier page has settled, so this is the serial order.


async def test_a_unit_that_finishes_while_the_new_plan_is_made_is_not_planned_again(
    pages, audio, monkeypatch
):  # noqa: F811
    await drain(audio, 2)
    finish_units(pages, 0, 0)
    first = content_of(pages, 0)
    original = record_partial.missing_units

    def slow(iterator, coverage):
        pages[0].run(lambda tx: tx.put('content', 'synthetic/' + first, {'status': 'completed'}))
        return original(iterator, coverage)

    monkeypatch.setattr(record_partial, 'missing_units', slow)
    assert (await upload(pages, audio, 500))[1] == [180, 220, 260, 500]


async def test_a_page_that_was_not_admitted_is_planned_again(pages, audio):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    await drain(audio)
    assert run_of(pages)['page'] == 1 and admitted(pages) == [2, 0, 0]
    assert (await upload(pages, audio, 500))[1] == [180, 220, 260, 500]


async def test_a_new_upload_covers_the_page_a_serial_run_waits_for(pages, audio, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '0')
    await drain(audio, 2)
    finish_units(pages, 0, 0)
    first = content_of(pages, 0)
    run, planned = await upload(pages, audio, 500)
    assert planned == [180, 220, 260, 500] and run['open_pages'] == [first]


async def test_a_new_upload_drops_the_pages_that_completed_meanwhile(pages, audio):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'completed')
    run, planned = await upload(pages, audio, 500)
    assert planned == [180, 220, 260, 500] and run['open_pages'] == []


async def test_a_run_ends_only_with_the_pages_it_took_over(pages, audio):  # noqa: F811
    contents = await open_every_page(pages, audio)
    await upload(pages, audio, 500)
    await drain(audio)
    settle(pages, 0, 'completed')
    await drain(audio, 2)
    for content in contents:
        assert not run_of(pages)['complete'] and transcription_pending(pages[1].rows[ROW])
        pages[0].run(lambda tx: tx.put('content', f'synthetic/{content}', {'status': 'completed'}))
        await drain(audio, 2)
    assert run_of(pages)['complete'] and not transcription_pending(pages[1].rows[ROW])


async def test_a_restart_without_new_sound_waits_for_the_open_pages(pages, audio):  # noqa: F811
    contents = await open_every_page(pages, audio)
    wake_partial(pages[0], 'synthetic', 'record', NOW)
    await drain(audio)
    run = run_of(pages)
    assert run['units'] == 0 and run['open_pages'] == contents and not run['complete']
    assert await drain(audio) == {'outcome': 'partial'}
    assert run_of(pages) == run
    for content in contents:
        assert transcription_pending(pages[1].rows[ROW])
        pages[0].run(lambda tx: tx.put('content', f'synthetic/{content}', {'status': 'completed'}))
    await drain(audio)
    assert run_of(pages)['complete'] and not transcription_pending(pages[1].rows[ROW])
    assert len(run_of(pages)['coverage']) == 5 and set(copies(pages).values()) == {1}


async def test_the_next_page_behind_a_page_taken_over_needs_the_allowance(pages, audio, monkeypatch):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    first = content_of(pages, 0)
    await upload(pages, audio, 500)
    await drain(audio, 2)
    settle(pages, 0, 'completed')
    spent(pages, 0)
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '0')
    before = run_of(pages)
    assert await drain(audio, 2) == {'outcome': 'partial'}
    assert run_of(pages) == before
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '100')
    await drain(audio, 2)
    assert run_of(pages)['page'] == 1 and run_of(pages)['open_pages'] == [first]
    assert allowance(pages)['units'] == 2


async def test_a_limit_of_zero_loses_no_open_page(pages, audio, monkeypatch):  # noqa: F811
    """This is the way back. The code before open pages would end the run without them."""
    contents = await open_every_page(pages, audio)
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '0')
    settle(pages, 2, 'completed')
    before = run_of(pages)
    await drain(audio, 2)
    assert run_of(pages) == before and before['open_pages'] == contents[:2]
    for page in (0, 1):
        settle(pages, page, 'completed')
    await drain(audio)
    assert run_of(pages)['complete'] and len(run_of(pages)['coverage']) == 5


async def test_a_changed_old_plan_stops_the_restart(pages, audio, monkeypatch):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    wake_partial(pages[0], 'synthetic', 'record', NOW)
    original = audio.artifacts.load_record_plan

    def changed(*args):
        plan = original(*args)
        return {**plan, 'units': plan['units'][1:]}

    monkeypatch.setattr(audio.artifacts, 'load_record_plan', changed)
    before = run_of(pages)
    with pytest.raises(ValueError, match='partial continuation changed'):
        await drain(audio)
    assert run_of(pages)['generation'] == before['generation']


async def test_a_poll_reads_all_its_pages_in_one_transaction(pages, audio, monkeypatch):  # noqa: F811
    contents = await open_every_page(pages, audio)
    original, reads = pages[0].run, []

    def run(operation, *args, **kwargs):
        read = []
        reads.append(read)

        def spied(tx):
            get = tx.get
            tx.get = lambda kind, key: (read.append(key) if kind == 'content' else None) or get(kind, key)
            return operation(tx)

        return original(spied, *args, **kwargs)

    monkeypatch.setattr(pages[0], 'run', run)
    await drain(audio)
    assert [read for read in reads if read] == [[f'synthetic/{content}' for content in contents]]


async def test_the_wait_of_the_audio_behind_survives_a_new_upload(pages, audio):  # noqa: F811
    await drain(audio, 2)
    assert run_of(pages)['waiting_since'] == NOW
    settle(pages, 0, 'partial')
    audio.add(500, frames=16)
    wake_partial(pages[0], 'synthetic', 'record', NOW + DAY)
    await drain(audio, now=NOW + DAY)
    assert run_of(pages)['waiting_since'] == NOW


async def test_a_run_from_before_the_list_waits_since_its_recording_was_registered(pages, audio):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    job = pending(pages)
    job['partial_run'].pop('waiting_since')
    job['enqueued_at'] = NOW - 9 * DAY
    pages[0].run(lambda tx: tx.put('jobs', job['segment_id'], job))
    assert not record_partial.next_page_allowed(pages[0], job, 2, OPENING)
    assert allowance(pages)['waiting'][job['segment_id']]['since'] == NOW - 9 * DAY
    assert (await upload(pages, audio, 500))[0]['waiting_since'] == NOW - 9 * DAY


async def test_new_sound_does_not_inherit_the_wait_of_audio_that_has_its_page(pages, audio):  # noqa: F811
    await open_every_page(pages, audio)
    audio.add(500, frames=16)
    wake_partial(pages[0], 'synthetic', 'record', NOW + DAY)
    await drain(audio, now=NOW + DAY)
    assert run_of(pages)['waiting_since'] == NOW + DAY


async def test_a_new_upload_after_a_finished_run_reads_no_old_plan(pages, audio, monkeypatch):  # noqa: F811
    await drain(audio, 2)
    for page in range(3):
        settle(pages, page, 'completed')
        await drain(audio, 2)
    assert run_of(pages)['complete']
    audio.add(500, frames=16)
    wake_partial(pages[0], 'synthetic', 'record', NOW)
    monkeypatch.setattr(audio.artifacts, 'load_record_plan', lambda *args: pytest.fail('old plan loaded'))
    await drain(audio)
    assert run_of(pages)['units'] == 1


async def test_a_new_upload_plans_everything_when_the_old_plan_is_gone(pages, audio, monkeypatch):  # noqa: F811
    await drain(audio, 2)
    finish_units(pages, 0, 0)
    audio.add(500, frames=16)
    wake_partial(pages[0], 'synthetic', 'record', NOW)

    def gone(*args):
        raise NotFound('synthetic')

    monkeypatch.setattr(audio.artifacts, 'load_record_plan', gone)
    await drain(audio)
    assert run_of(pages)['units'] == 6


async def test_only_a_settled_page_is_reported_as_completed(pages, audio, monkeypatch):  # noqa: F811
    seen = []
    original = record_partial.update_run

    def spy(*args, completed_page=None, **kwargs):
        seen.append(completed_page and completed_page[1])
        return original(*args, completed_page=completed_page, **kwargs)

    labels = [record_partial.RERUNS.labels(phase='initial', outcome=name) for name in ('next_page', 'completed')]
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    monkeypatch.setattr(record_partial, 'update_run', spy)
    before = [label._value.get() for label in labels]
    await drain(audio)
    assert seen == [None] and [label._value.get() for label in labels] == [before[0] + 1, before[1]]
    await drain(audio)
    settle(pages, 1, 'completed')
    await drain(audio)
    assert seen == [None, content_of(pages, 1)]
    assert [label._value.get() for label in labels] == [before[0] + 1, before[1] + 1]


async def test_a_short_last_page_claims_only_its_own_units(pages, audio, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '15')  # Three for one account.
    await drain(audio, 2)
    for page in (0, 1):
        settle(pages, page, 'partial')
        await drain(audio, 2)
    assert allowance(pages)['units'] == 3 and admitted(pages) == [2, 2, 1]


async def test_two_recordings_cannot_take_the_same_allowance(pages, audio, monkeypatch):  # noqa: F811
    """The look before the plan is loaded decides nothing. The transaction that moves the run counts again."""
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '3')
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    allowed = record_partial.next_page_allowed

    def another_recording_is_faster(store, pending, units, now):
        assert allowed(store, pending, units, now)
        spent(pages, 2)
        return True

    monkeypatch.setattr(record_partial, 'next_page_allowed', another_recording_is_faster)
    before = run_of(pages)
    await drain(audio)
    assert run_of(pages) == before and allowance(pages)['units'] == 2


async def test_a_repair_hold_set_during_the_poll_takes_no_allowance(pages, audio, monkeypatch):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    allowed = record_partial.next_page_allowed

    def held_now(*args):
        monkeypatch.setattr(record_partial.repair_hold, 'is_held', lambda uid, cid: True)
        return allowed(*args)

    monkeypatch.setattr(record_partial, 'next_page_allowed', held_now)
    before = run_of(pages)
    await drain(audio)
    assert run_of(pages) == before and not allowance(pages)


async def test_a_limited_run_reads_no_plan_and_keeps_its_poll(pages, audio, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '2')
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    spent(pages, 2)
    monkeypatch.setattr(audio.artifacts, 'load_record_plan', lambda *args: pytest.fail('plan loaded'))
    monkeypatch.setattr(live.time, 'time', lambda: NOW + 60)
    monkeypatch.setattr(pages[0], 'due_records', lambda *args, **kwargs: [(pending(pages)['segment_id'], 1.0)])
    label = record_partial.RERUNS.labels(phase='initial', outcome='daily_limit')
    before = label._value.get()
    await live.drain_recordings(pages[0])
    assert label._value.get() == before + 1
    assert pending(pages)['available_at'] == NOW + 120  # As before: the page may settle any minute.


@pytest.mark.parametrize('raw,units', [(None, 2560), ('', 2560), ('700', 700), ('-4', 0), ('many', 2560)])
def test_allowance_setting(monkeypatch, raw, units):
    monkeypatch.delenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', raising=False)
    if raw is not None:
        monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', raw)
    assert config.next_page_daily_units(NOW) == units


# Who gets the allowance of a day.


def turn(source, recording, now, *, since=0.0, account=None, units=128, take=True):  # noqa: F811
    job = {'segment_id': recording, 'owner_id': account or recording}
    run = {'waiting_since': since}
    return source[0].run(lambda tx: next_page_turn(tx, job, run, units, now, take=take))


def listed(source):  # noqa: F811
    return set((allowance(source) or {}).get('waiting', {}))


def test_one_account_gets_a_fifth_of_a_day(source):  # noqa: F811
    """2,560 units a day are 20 pages. The four of one account may be of any of its recordings."""
    assert [turn(source, f'r{n}', NOW, account='one') for n in range(6)] == [True] * 4 + [False] * 2
    assert turn(source, 'other', NOW)
    assert allowance(source)['units'] == 5 * 128 and sorted(allowance(source)['accounts'].values()) == [128, 512]
    assert turn(source, 'r5', NOW + DAY, account='one')


def test_the_longest_waits_go_first(source):  # noqa: F811
    """30 recordings ask in the order of their arrival here, newest first, for the 20 pages of a day."""
    asking = [(f'r{n}', 1000.0 * (30 - n)) for n in range(30)]
    for name, since in asking:
        assert not turn(source, name, OPENING + 60, since=since)  # The first hour only lists them.
    assert listed(source) == {f'r{n}' for n in range(10, 30)} and allowance(source)['units'] == 0
    after = OPENING + HOUR
    assert [name for name, since in asking if turn(source, name, after, since=since)] == [
        f'r{n}' for n in range(10, 30)
    ]
    assert allowance(source)['units'] == 2560 and listed(source) == set()


def test_the_list_holds_no_more_than_the_share_of_an_account(source):  # noqa: F811
    for n in range(8):
        turn(source, f'mine{n}', OPENING, since=n, account='one')
    for n in range(8):
        turn(source, f'other{n}', OPENING, since=100 + n)
    assert listed(source) == {*(f'mine{n}' for n in range(4)), *(f'other{n}' for n in range(8))}


def test_a_listed_recording_is_not_overtaken_until_the_turns_end(source):  # noqa: F811
    for n in range(20):
        turn(source, f'r{n}', OPENING, since=n)
    assert not turn(source, 'late', OPENING + HOUR, since=50)
    assert not turn(source, 'late', OPENING + 7 * HOUR - 1, since=50)
    assert turn(source, 'late', OPENING + 7 * HOUR, since=50)  # None of them came, so nobody waits for them any more.


def test_room_behind_the_listed_ones_is_used_at_once(source):  # noqa: F811
    turn(source, 'listed', OPENING, since=1)
    assert turn(source, 'late', OPENING + HOUR, since=50)
    assert listed(source) == {'listed'}


def test_a_look_takes_nothing_and_the_list_is_written_once(source):  # noqa: F811
    assert not turn(source, 'r', OPENING, take=False)
    writes = len([tx for tx in source[1].transactions if tx.sets])
    assert not turn(source, 'r', OPENING + 60, take=False)
    assert len([tx for tx in source[1].transactions if tx.sets]) == writes
    assert turn(source, 'r', OPENING + HOUR, take=False)
    assert allowance(source)['units'] == 0 and listed(source) == {'r'}


def test_the_list_is_bounded(source, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, 'NEXT_PAGE_MAX_LISTED', 3)
    for n in range(5):
        turn(source, f'r{n}', OPENING, since=10 - n, units=1)
    assert listed(source) == {'r2', 'r3', 'r4'}


def test_the_control_document_names_no_account(source):  # noqa: F811
    turn(source, 'r', OPENING, account='synthetic-account')
    turn(source, 'r', NOW, account='synthetic-account')
    assert 'synthetic-account' not in str(allowance(source))


@pytest.mark.parametrize(
    'at,open_',
    [
        ((1, 1, 0), False),  # The allowance's day before began in December.
        ((1, 3, 23), False),
        ((1, 4, 1, 59), False),
        ((1, 4, 2), True),
        ((1, 30, 23, 59), True),
        ((1, 31, 0), False),  # What is let in on this day may be charged in February.
        ((1, 31, 23, 59), False),
        ((2, 1, 1), False),
        ((2, 28, 12), False),
        ((3, 4, 2), True),
    ],
)
def test_nothing_is_admitted_around_the_start_of_a_month(source, at, open_):  # noqa: F811
    """A late page is free only 72 hours after the month began, see ``late_part``."""
    now = datetime(2027, *at, tzinfo=timezone.utc).timestamp()
    assert config.next_page_daily_units(now) == (2560 if open_ else 0)
    assert open_ or (not turn(source, 'r', now) and not allowance(source))


def test_the_allowance_opens_again_after_the_72_hours_of_a_new_month():
    from database.batch_pipeline_legacy_period import LATE_SECONDS

    began = datetime(2027, 2, 1, tzinfo=timezone.utc).timestamp()
    opens = next(began + h * HOUR for h in range(24 * 7) if config.next_page_daily_units(began + h * HOUR))
    assert opens - began > LATE_SECONDS + config.INVENTORY_POLL_SECONDS  # The mark is renewed once an hour.


# Uploads. Each one restarts the run, and the first page of the new plan is not a way around the allowance.


def restart(source, now=NOW):  # noqa: F811
    wake_partial(source[0], 'synthetic', 'record', now)


@pytest.mark.parametrize('new_sound', [False, True])
@pytest.mark.parametrize('limit,now', [('0', NOW), ('2560', datetime(2027, 1, 2, 12, tzinfo=timezone.utc).timestamp())])
async def test_no_upload_lets_waiting_audio_in_while_the_limit_is_zero(
    pages, audio, monkeypatch, limit, now, new_sound
):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', limit)
    await drain(audio, 2, now=now)
    settle(pages, 0, 'partial')
    for n in range(4):
        if new_sound:
            audio.add(500 + 40 * n, frames=16)
        restart(pages, now)
        await drain(audio, 4, now=now)
    assert copies(pages) == {100: 1, 140: 1} and not allowance(pages)
    assert run_of(pages)['units'] == 3 + 4 * new_sound


async def test_waiting_audio_takes_its_turn_after_an_upload(pages, audio, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '10')  # Two units for one account.
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    for n in range(4):
        restart(pages)
        await drain(audio, 4)
        if n:
            settle(pages, 0, 'partial')
    assert allowance(pages)['units'] == 2 and copies(pages) == {100: 1, 140: 1, 180: 1, 220: 1}


async def test_an_upload_after_the_claim_does_not_pay_for_the_page_twice(pages, audio):  # noqa: F811
    """Uploads that come faster than a page goes in would otherwise use up the day."""
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    await drain(audio)  # The second page has its turn now.
    for n in range(5):
        assert (await upload(pages, audio, 500 + 40 * n))[0]['granted'] == 2
        assert allowance(pages)['units'] == 2 and copies(pages) == {100: 1, 140: 1}
    await drain(audio)
    assert allowance(pages)['units'] == 2 and copies(pages) == {100: 1, 140: 1, 180: 1, 220: 1}
    settle(pages, 0, 'partial')
    assert (await upload(pages, audio, 900))[0]['granted'] == 0  # That page is in, the next one needs its own.


async def test_a_page_that_grew_claims_only_the_difference(pages, audio):  # noqa: F811
    await drain(audio, 2)
    for page in (0, 1):
        settle(pages, page, 'partial')
        await drain(audio, 1 + (page == 0))
    assert run_of(pages)['granted'] == 1 and allowance(pages)['units'] == 3
    await upload(pages, audio, 500)
    await drain(audio)
    assert run_of(pages)['granted'] == 2 and allowance(pages)['units'] == 4
    await drain(audio)
    assert set(copies(pages).values()) == {1} and len(copies(pages)) == 6


async def test_a_limit_of_zero_also_stops_a_page_that_already_had_its_turn(pages, audio, monkeypatch):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    await drain(audio)
    assert run_of(pages)['page'] == 1 and allowance(pages)['units'] == 2
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '0')
    before = run_of(pages)
    await drain(audio, 2)
    assert run_of(pages) == before and admitted(pages) == [2, 0, 0]
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '100')
    await drain(audio)
    assert admitted(pages) == [2, 2, 0] and allowance(pages)['units'] == 2


async def test_new_sound_goes_in_at_once_when_nothing_waited(pages, audio, monkeypatch):  # noqa: F811
    """Also when a second upload comes before it is in. Only what does not fit on its page waits."""
    await open_every_page(pages, audio)
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '0')
    units = allowance(pages)['units']
    await upload(pages, audio, 500)
    for n in range(3):
        run, planned = await upload(pages, audio, 540 + 40 * n)
    assert run['new_sound'] and planned == [500, 540, 580, 620]
    await drain(audio)
    settle(pages, 0, 'partial')
    assert len(copies(pages)) == 7
    run, planned = await upload(pages, audio, 660)
    assert not run['new_sound'] and planned == [580, 620, 660]
    await drain(audio, 3)
    assert len(copies(pages)) == 7 and allowance(pages)['units'] == units


async def test_waiting_audio_goes_in_without_a_turn_when_every_earlier_page_settled(
    pages, audio, monkeypatch
):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '0')
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    first = content_of(pages, 0)
    await upload(pages, audio, 500)
    pages[0].run(lambda tx: tx.put('content', f'synthetic/{first}', {'status': 'completed'}))
    await drain(audio)
    assert copies(pages) == {100: 1, 140: 1, 180: 1, 220: 1} and not allowance(pages)


# Receipts.


def reruns(outcome):
    return sum(
        sample.value
        for metric in record_partial.RERUNS.collect()
        for sample in metric.samples
        if sample.name.endswith('_total') and sample.labels['outcome'] == outcome
    )


async def test_one_lost_receipt_is_reported_while_other_pages_still_have_theirs(pages, audio):  # noqa: F811
    contents = await open_every_page(pages, audio)
    before = reruns('receipt_expired'), reruns('waiting')
    assert await drain(audio) == {'outcome': 'partial'}
    assert (reruns('receipt_expired'), reruns('waiting')) == (before[0], before[1] + 1)
    expire_receipt(pages, contents[0])
    assert await drain(audio) == {'outcome': 'partial'}  # The others may settle any minute.
    assert (reruns('receipt_expired'), reruns('waiting')) == (before[0] + 1, before[1] + 1)


async def test_the_open_pages_keep_their_receipts_when_the_current_page_lost_its_own(pages, audio):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial', expires_at=datetime.fromtimestamp(NOW + 13 * DAY, timezone.utc))
    await drain(audio, 2)
    expire_receipt(pages, content_of(pages, 1))
    settle(pages, 0, 'partial', expires_at=datetime.fromtimestamp(NOW + 13 * DAY, timezone.utc))
    before = reruns('receipt_expired')
    assert await drain(audio) == {'outcome': 'partial'}
    assert reruns('receipt_expired') == before + 1 and admitted(pages) == [2, 2, 0]
    assert ledger(pages, 0)['expires_at'] == datetime.fromtimestamp(NOW + 45 * DAY, timezone.utc)


async def test_audio_waiting_for_the_allowance_is_looked_at_as_often_as_before(pages, audio, monkeypatch):  # noqa: F811
    """A page without its receipt is reported, but the day after may still have room for the audio behind it."""
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    first = content_of(pages, 0)
    restart(pages)
    await drain(audio)
    expire_receipt(pages, first)
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '0')
    before = reruns('receipt_expired')
    assert await drain(audio) == {'outcome': 'partial'}
    assert reruns('receipt_expired') == before + 1
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '100')
    await drain(audio, 2)
    assert copies(pages) == {100: 1, 140: 1, 180: 1, 220: 1}
