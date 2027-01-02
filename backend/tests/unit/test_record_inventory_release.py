"""SCA-6215: an operator-released inventory-limit recording lists at a larger bounded limit."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from tests.unit.test_record_drain_pacing import _store
from utils.batch_pipeline import live

MARKER = {'batch_id': 'b1', 'audio_hours': 8.0, 'released_at': 1.0}


def _admit_row(store, **extra):
    store.rows['jobs', 's0'].update(
        conversation_id='conversation', record_snapshot={}, record_content_id='synthetic', **extra
    )
    store.client = Mock()
    store.client.collection().document().collection().document().get().to_dict.return_value = {
        'record_lane_owner': 'batch_live_v1',
        'status': 'completed',
        'record_audio_closed': True,
        'finished_at': 'finish',
        'record_upload_revision': 2,
    }


@pytest.fixture
def listing(monkeypatch):
    monkeypatch.setenv('RECORD_DRAIN_CONCURRENCY', '1')
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setattr(live.go_native_record, 'resume', AsyncMock(return_value=None))
    monkeypatch.setattr(live, 'create_storage_client', Mock())
    monkeypatch.setattr(live, 'create_artifact_store', Mock())
    seen = []

    def refused(*args, **kwargs):
        seen.append(kwargs['max_count'])
        raise TimeoutError('raw capture manifest index budget exhausted')

    monkeypatch.setattr(live, 'list_audio_chunks', Mock(side_effect=refused))
    return seen


@pytest.mark.asyncio
async def test_an_unreleased_row_lists_at_4096_and_is_marked_inventory_limited(listing):
    store = _store(1)
    _admit_row(store)
    await live.drain_recordings(store)
    assert listing == [4096]
    assert store.rows['jobs', 's0']['record_inventory_limited_at'] > 0


@pytest.mark.asyncio
async def test_a_released_row_lists_at_the_release_limit(listing):
    store = _store(1)
    _admit_row(store, record_inventory_release=MARKER)
    await live.drain_recordings(store)
    assert listing == [16384]


@pytest.mark.asyncio
async def test_the_kill_switch_ignores_the_release_marker(listing, monkeypatch):
    monkeypatch.setenv('RECORD_INVENTORY_RELEASE', 'off')
    store = _store(1)
    _admit_row(store, record_inventory_release=MARKER)
    await live.drain_recordings(store)
    assert listing == [4096]


@pytest.mark.parametrize('marker,enabled,priority', [(MARKER, True, 3), (MARKER, False, 0), (None, True, 0)])
def test_a_released_row_admits_at_backlog_priority(monkeypatch, marker, enabled, priority):
    monkeypatch.setenv('RECORD_INVENTORY_RELEASE', 'true' if enabled else 'off')
    assert int(live.admission_priority({'record_inventory_release': marker} if marker else {})) == priority


def test_at_most_two_released_inventories_are_admitted_at_once(monkeypatch):
    monkeypatch.setenv('RECORD_DRAIN_CONCURRENCY', '8')
    monkeypatch.setenv('RECORD_DRAIN_BATCH', '8')
    store = _store(6)
    for i in range(6):
        store.rows['jobs', f's{i}']['record_inventory_release'] = MARKER
    running = peak = 0

    async def admission(store, pending):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        store.rows['jobs', pending['segment_id']]['state'] = 'ready'

    monkeypatch.setattr(live, 'admit_recording', admission)
    asyncio.run(live.drain_recordings(store))
    assert peak == 2


NOW = 100 * 86400.0


def _row(i, *, age_days=10, hours=10.0, language='en', state='record_pending', released=False):
    return {
        'segment': f's{i}',
        'state': state,
        'released': released,
        'language': language,
        'started_at': NOW - age_days * 86400 - i,
        'hours': hours,
    }


def _plan(rows, ledger=None, **kwargs):
    from scripts import release_inventory_limit_recordings as release

    ledger = ledger or {'released': 0, 'hours': 0.0, 'reviewed': False}
    return release.plan_release(rows, ledger, count=kwargs.pop('count', 100), now=NOW, **kwargs)


def test_release_takes_english_rows_past_the_historical_tier_newest_first():
    rows = [
        _row(1, age_days=30),
        _row(2, age_days=5),
        _row(3, language='ko'),
        _row(4, age_days=2),  # inside 96 h: full enrichment would run
        _row(5, released=True),
        _row(6, state='ready'),
        _row(7, hours=0.0),
    ]
    plan = _plan(rows)
    assert [r['segment'] for r in plan['rows']] == ['s2', 's1']


def test_the_first_batch_is_ten_recordings_then_waits_for_review():
    rows = [_row(i) for i in range(30)]
    assert _plan(rows)['selected'] == 10
    assert _plan(rows, {'released': 10, 'hours': 100.0, 'reviewed': False})['selected'] == 0
    assert _plan(rows, {'released': 10, 'hours': 100.0, 'reviewed': True}, count=15)['selected'] == 15


def test_total_audio_hours_never_pass_the_cap():
    rows = [_row(i, hours=20.0) for i in range(30)]
    ledger = {'released': 10, 'hours': 4950.0, 'reviewed': True}
    plan = _plan(rows, ledger)
    assert plan['selected'] == 2 and plan['total_audio_hours_after'] == 4990.0
    assert _plan(rows, {**ledger, 'hours': 4990.0})['selected'] == 0
