"""The notes written when a card opens follow the same card read as the ordinary pass."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from database import conversations_v3_leases as leases
from database.conversations_v3_fence import ProcessingPersistenceFenced
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreSnapshot
from tests.unit.test_historical_summary_open import Gates, _refusal, _row
from tests.unit.test_recording_retry import CARD, CUTS, NOW, ROW, builder, client, cut, settings  # noqa: F401
from utils.conversations import historical_summary, lifecycle, media_disclosure
from utils.conversations.v3 import summary

NOTES = {'title': 'Plan', 'overview': 'Notes', 'sections': []}


@pytest.fixture
def opened(client, builder, monkeypatch):  # noqa: F811
    """A closed card without notes. ``during`` runs while the model works."""
    client.rows[CARD].update(
        tile_state='done', v3_process_failed=False, v3_process_failure_reason=None, summary_retryable=False
    )
    seen = SimpleNamespace(model=[], reads=[], during=lambda: None, builder=builder, client=client)

    def write(uid, row, emit, emit_title=None):
        seen.model.append(deepcopy(row['transcript_segments']))
        seen.during()
        return deepcopy(NOTES)

    read = media_disclosure.read_card

    def read_card(uid, cid, row, **kwargs):
        seen.reads.append(len(seen.model))
        return read(uid, cid, row, **kwargs)

    def complete(uid, cid):
        seen.completed.append(cid)

    async def frames(**options):
        row = deepcopy(client.rows[CARD])
        token = leases.acquire('u', 'summary-card', firestore_client=client)
        return [f async for f in summary.stream('u', row, token=token, **options) if not f.startswith(':')]

    seen.completed, seen.frames = [], frames
    monkeypatch.setattr(leases, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(summary.store, 'decode_row', lambda uid, snapshot: {**snapshot.to_dict(), 'id': 'card'})
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', 1, raising=False)
    monkeypatch.setattr(summary, 'write', write)
    monkeypatch.setattr(media_disclosure, 'read_card', read_card)
    monkeypatch.setattr(lifecycle, 'complete', complete)
    return seen


def assert_no_notes(opened, frames):
    row = opened.client.rows[CARD]
    assert frames[-1].startswith('error:') and not any(frame.startswith('done:') for frame in frames)
    assert row['structured']['overview'] == '' and not row.get('v3_notes_written')
    assert not row['v3_process_failed'] and row['tile_state'] == 'done'
    lease = opened.client.rows.get(('users', 'u', leases.LEASE_COLLECTION, 'summary-card')) or {}
    assert not lease.get('token')


@pytest.mark.asyncio
async def test_open_writes_the_notes_of_a_whole_card(opened):
    segments = deepcopy(opened.client.rows[CARD]['transcript_segments'])
    frames = await opened.frames()
    assert [frame.split(':')[0] for frame in frames] == ['stage', 'stage', 'done']
    assert opened.model == [segments] and opened.reads == [0, 1]
    row = opened.client.rows[CARD]
    assert row['v3_notes_written'] and row['summary_covers_through'] == row['finished_at']
    assert opened.completed == []


@pytest.mark.asyncio
@pytest.mark.parametrize('how', CUTS)
async def test_open_settles_a_card_the_ordinary_pass_settles(opened, how):
    opened.client.rows[CARD]['v3_process_pending'] = True
    cut(opened.client, how)
    assert_no_notes(opened, await opened.frames())
    assert opened.model == [] and opened.completed == ['card']
    assert not opened.client.rows[CARD]['v3_process_pending']


@pytest.mark.asyncio
async def test_open_settles_a_card_that_changed_while_the_notes_were_written(opened):
    opened.client.rows[CARD]['v3_process_pending'] = True
    opened.during = lambda: cut(opened.client)
    assert_no_notes(opened, await opened.frames())
    assert len(opened.model) == 1 and opened.completed == ['card']
    assert not opened.client.rows[CARD]['v3_process_pending']


@pytest.mark.asyncio
@pytest.mark.parametrize('when', ['before', 'during', 'releasing', 'no view'])
async def test_open_leaves_a_card_it_could_not_read_for_later(opened, monkeypatch, when):
    opened.client.rows[CARD]['v3_process_pending'] = True

    def unreadable():
        opened.builder.unreadable = True

    if when == 'before':
        unreadable()
    elif when == 'during':
        opened.during = unreadable
    else:
        card = media_disclosure.CardRead(None, holds_deleted=when == 'releasing', releasing=when == 'releasing')
        monkeypatch.setattr(media_disclosure, 'read_card', lambda *args, **kwargs: card)
    before = deepcopy(opened.client.rows[CARD])
    assert_no_notes(opened, await opened.frames())
    assert len(opened.model) == (when == 'during') and opened.completed == []
    assert opened.client.rows[CARD] == before
    if when in ('before', 'during'):
        opened.builder.unreadable, opened.during = False, lambda: None
        assert (await opened.frames())[-1].startswith('done:')


@pytest.mark.asyncio
@pytest.mark.parametrize('change', [{'v3_unlocked': True}, {'v3_derived': False}])
async def test_open_settles_only_what_the_builder_would_not_reconcile(opened, monkeypatch, change):
    opened.client.rows[CARD].update(change)
    monkeypatch.setattr(
        media_disclosure, 'read_card', lambda *args, **kwargs: media_disclosure.CardRead(None, holds_deleted=True)
    )
    before = deepcopy(opened.client.rows[CARD])
    assert_no_notes(opened, await opened.frames())
    assert opened.model == [] and opened.completed == [] and opened.client.rows[CARD] == before


@pytest.mark.asyncio
@pytest.mark.parametrize('during', [False, True])
async def test_a_live_recap_never_closes_the_card(opened, monkeypatch, during):
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_RECAP_COHORT', 'uid:u')
    opened.client.rows[CARD].update(status='in_progress')
    if during:
        opened.during = lambda: cut(opened.client)
    else:
        cut(opened.client)
    before = deepcopy(opened.client.rows[CARD])
    assert_no_notes(opened, await opened.frames(live=True))
    assert len(opened.model) == during and opened.completed == []
    assert opened.client.rows[CARD] == before


def photos_only(opened, **change):
    opened.client.rows[CARD].update(
        transcript_segments=[], photos=[{'id': 'p', 'description': 'A whiteboard', 'created_at': NOW}], **change
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('change', [{'manual_end': True}, {'v3_derived': False}])
async def test_open_writes_the_notes_of_a_card_without_lines(opened, change):
    photos_only(opened, **change)
    assert (await opened.frames())[-1].startswith('done:')
    assert opened.model == [[]] and opened.reads == [0, 1]
    assert opened.client.rows[CARD]['structured']['overview'] == 'Notes'


@pytest.mark.asyncio
@pytest.mark.parametrize('during', [False, True])
@pytest.mark.parametrize('how', CUTS)
async def test_open_settles_a_card_without_lines_the_ordinary_pass_settles(opened, how, during):
    photos_only(opened, manual_end=True, v3_process_pending=True)
    if during:
        opened.during = lambda: cut(opened.client, how)
    else:
        cut(opened.client, how)
    assert_no_notes(opened, await opened.frames())
    assert len(opened.model) == during and opened.completed == ['card']


@pytest.mark.parametrize('how', [None, *CUTS])
def test_historical_open_of_a_card_without_lines(opened, monkeypatch, how):
    photos_only(opened, processing_tier='historical', v3_derived=False, structured={'title': '', 'overview': ''})
    if how:
        cut(opened.client, how)
    gates = Gates(monkeypatch, deepcopy(opened.client.rows[CARD]))
    if how:
        with pytest.raises(HTTPException) as caught:
            historical_summary.open_summary('u', 'card')
        assert caught.value.status_code == 502
        gates.process.assert_not_called()
    else:
        assert historical_summary.open_summary('u', 'card')[1] == 'generated'
        assert opened.reads == [0]


@pytest.fixture
def historical(monkeypatch, no_deletion_markers):
    gates = Gates(monkeypatch, _row())
    gates.reads_card, gates.cards = [], [media_disclosure.CardRead(gates.row)] * 2

    def read_card(uid, cid, row, **kwargs):
        assert (uid, cid, row, kwargs) == ('u1', 'c1', gates.row, {'owner': True, 'for_notes': True})
        card = gates.cards[len(gates.reads_card)]
        gates.reads_card.append(card)
        if isinstance(card, Exception):
            raise card
        return card

    def process(*args, before_persist=None, **kwargs):
        before_persist(gates.processed)
        return gates._process(*args, **kwargs)

    gates.process.side_effect = process
    monkeypatch.setattr(media_disclosure, 'read_card', read_card)
    return gates


HELD = media_disclosure.CardRead(None, holds_deleted=True)
RELEASING = media_disclosure.CardRead(None, holds_deleted=True, releasing=True)


def test_historical_open_reads_the_card_before_the_notes_and_before_the_save(historical):
    assert historical_summary.open_summary('u1', 'c1')[1] == 'generated'
    assert len(historical.reads_card) == 2 and historical.finished == ['succeeded']


@pytest.mark.parametrize(
    'card, status',
    [(HELD, 502), (RELEASING, 503), (media_disclosure.CardRead(None), 503), (media_disclosure.CardUnreadable(), 503)],
)
def test_historical_open_answers_without_the_model(historical, card, status):
    historical.cards = [card]
    error = _refusal()
    assert error.status_code == status
    assert error.detail['code'] == ('summary_unavailable' if status == 502 else 'historical_summary_retry')
    historical.process.assert_not_called()
    assert historical.finished == ['failed'] and set(historical.released) == set(historical.reserved)


@pytest.mark.parametrize('card, status', [(HELD, 502), (media_disclosure.CardUnreadable(), 503)])
def test_historical_open_stores_nothing_when_the_card_changed_meanwhile(historical, card, status):
    historical.cards[1] = card
    error = _refusal()
    assert error.status_code == status and isinstance(error.__cause__, ProcessingPersistenceFenced)
    historical.process.assert_called_once()
    assert historical.finished == ['failed']
    historical.submitted.assert_not_called()
