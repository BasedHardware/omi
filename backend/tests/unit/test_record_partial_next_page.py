"""A page that settled as partial does not hold back the audio behind it; the run still ends only when every page did."""

from datetime import datetime, timezone

from google.api_core.exceptions import NotFound
import pytest

from config import record_partial as config
from database.record_partial import NEXT_PAGE_ALLOWANCE
from tests.unit.test_record_partial import NOW, ROW, audio, expire_receipt, finish, pending, source  # noqa: F401
from utils.batch_pipeline import live, record_partial
from utils.batch_pipeline.record_lease_append import wake_partial
from utils.conversations.v3.policy import transcription_pending

DAY = 86400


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
    run = run_of(source)
    return record_partial.page_content(run, page)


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


async def drain(audio, times=1, now=NOW):  # noqa: F811
    for _ in range(times):
        result = await audio.drain(now=now)
    return result


async def test_audio_behind_a_partial_page_is_admitted_once(pages, audio):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    await drain(audio, 4)
    assert run_of(pages)['page'] == 1 and run_of(pages)['open_pages'] == [0]
    assert admitted(pages) == [2, 2, 0]  # The second page is still being transcribed, so the third one waits for it.
    settle(pages, 1, 'completed')
    await drain(audio, 4)
    assert admitted(pages) == [2, 2, 1]
    assert run_of(pages)['open_pages'] == [0]


@pytest.mark.parametrize('order', [(0, 1, 2), (2, 1, 0), (1, 2, 0)])
async def test_run_completes_only_after_every_page_settled(pages, audio, order):  # noqa: F811
    await drain(audio, 2)
    for page in range(3):
        settle(pages, page, 'partial')
        await drain(audio, 2)
    assert run_of(pages)['page'] == 2 and run_of(pages)['open_pages'] == [0, 1]
    for page in order:
        assert not run_of(pages)['complete'] and run_of(pages)['coverage'] == []
        assert transcription_pending(pages[1].rows[ROW])
        settle(pages, page, 'completed')
        await drain(audio, 2)
    run = run_of(pages)
    assert run['complete'] and 'open_pages' not in run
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
    pages[0].run(lambda tx: tx.put('control', NEXT_PAGE_ALLOWANCE, {'day': '1970-01-01', 'units': 2}))
    before = run_of(pages)
    for _ in range(3):
        assert await drain(audio) == {'outcome': 'partial'}
    assert run_of(pages) == before and admitted(pages) == [2, 0, 0]
    assert allowance(pages) == {'day': '1970-01-01', 'units': 2}
    await drain(audio, 3, now=NOW + DAY)
    assert allowance(pages) == {'day': '1970-01-02', 'units': 2}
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


async def test_a_new_upload_does_not_plan_the_finished_units_of_open_pages_again(pages, audio):  # noqa: F811
    """Pages at 100 and 140, 180 and 220, and 260. One unit of each open page is held, the other one is finished."""
    await drain(audio, 2)
    finish_units(pages, 0, 1)
    await drain(audio, 2)
    finish_units(pages, 1, 0)
    await drain(audio, 2)
    finish_units(pages, 2, 0)
    before = {key for key, row in pages[1].rows.items() if row.get('projection_binding')}
    assert run_of(pages)['open_pages'] == [0, 1] and len(before) == 5
    run, planned = await upload(pages, audio, 500)
    assert planned == [100, 220, 500]
    assert run['generation'] == 2 and 'open_pages' not in run
    assert run['coverage'] == [{'start': at * 16000, 'end': at * 16000 + 16} for at in (140, 180, 260)]
    await drain(audio)
    units = {key: row['capture_at'] for key, row in pages[1].rows.items() if row.get('projection_binding')}
    assert [at for key, at in units.items() if key not in before] == [100, 220]  # The next page has the new sound.


async def test_a_new_upload_covers_the_page_a_serial_run_waits_for(pages, audio, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '0')
    await drain(audio, 2)
    finish_units(pages, 0, 0)
    assert (await upload(pages, audio, 500))[1] == [140, 180, 220, 260, 500]


async def test_a_new_upload_covers_an_open_page_that_completed_meanwhile(pages, audio):  # noqa: F811
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    await drain(audio, 2)
    settle(pages, 0, 'completed')
    assert (await upload(pages, audio, 500))[1] == [180, 220, 260, 500]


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
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '3')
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

    def another_recording_is_faster(store, units, now):
        assert allowed(store, units, now)
        store.run(lambda tx: tx.put('control', NEXT_PAGE_ALLOWANCE, {'day': '1970-01-01', 'units': 2}))
        return True

    monkeypatch.setattr(record_partial, 'next_page_allowed', another_recording_is_faster)
    before = run_of(pages)
    await drain(audio)
    assert run_of(pages) == before and allowance(pages)['units'] == 2


async def test_a_limited_run_reads_no_plan_and_keeps_its_poll(pages, audio, monkeypatch):  # noqa: F811
    monkeypatch.setenv('RECORD_PARTIAL_NEXT_PAGE_DAILY_UNITS', '2')
    await drain(audio, 2)
    settle(pages, 0, 'partial')
    pages[0].run(lambda tx: tx.put('control', NEXT_PAGE_ALLOWANCE, {'day': '1970-01-01', 'units': 2}))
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
    assert config.next_page_daily_units() == units
