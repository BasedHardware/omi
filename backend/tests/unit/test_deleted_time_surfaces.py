"""Speech from a time its owner deleted that lands afterwards: the builder, Finish, playback, the waiting card.

The builder tests run the real ``service.reconcile`` and ``commit_projection`` (see test_conversations_v3_live_passes).
"""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config import deleted_time as rule
from config.deleted_time import DeletedSpan
from database import conversation_disclosure, deleted_time as stored
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, put_recording, reconcile_at, speech
from utils import deleted_time_counts
from utils.batch_pipeline import live
from utils.conversations.v3 import pending_audio, service

PLACE = ('users', UID, 'deletion_times', 'current')


@pytest.fixture
def account(strict, monkeypatch):  # noqa: F811
    """A recording of 10:00-10:04 that lands at 10:07. ``deletes`` says what its owner deleted at 10:06."""
    monkeypatch.setattr(stored, 'get_firestore_client', lambda: strict)
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
    put_recording(strict, speech(8), status='completed', landed=T0 + timedelta(minutes=7))
    strict.rows[path('r')]['v3_manual_end'] = True

    def deletes(start=None, end=T0 + timedelta(minutes=6)):
        span = {'start': start, 'end': end, 'set_at': T0 + timedelta(minutes=6)}
        strict.rows[PLACE] = {'version': 1, 'revision': 1, 'spans': [span]}

    return SimpleNamespace(strict=strict, deletes=deletes)


async def build(account, monkeypatch, mode, minutes=60):
    monkeypatch.setenv('DELETED_TIME_MODE', mode)
    account.strict.rows[path('r')]['v3_pending'] = True
    return await reconcile_at(account.strict, monkeypatch, T0 + timedelta(minutes=minutes))


def words(rows):
    return [segment['id'] for card in rows for segment in card.get('transcript_segments') or []]


async def test_late_speech_from_the_deleted_time_makes_no_card(account, monkeypatch):
    account.deletes()
    before = deepcopy(account.strict.rows[path('r')])
    assert await build(account, monkeypatch, 'on') == 'committed'
    assert words(derived(account.strict)) == []
    assert not [card for card in derived(account.strict) if card['home_hidden'] is False]
    after = account.strict.rows[path('r')]
    assert after['transcript_segments'] == before['transcript_segments']
    # Nothing here may start the erasure of the sound.
    assert not after.get('deleted_spans') and not after.get('v3_audio_purge_pending')
    assert rule.ACCOUNT_DELETED not in str(account.strict.rows)


async def test_a_time_taken_back_brings_the_speech_back_at_the_next_build(account, monkeypatch):
    account.deletes()
    await build(account, monkeypatch, 'on')
    del account.strict.rows[PLACE]
    assert await build(account, monkeypatch, 'on', minutes=70) == 'committed'
    assert len(words(derived(account.strict))) == 8


async def test_only_the_deleted_part_is_left_out(account, monkeypatch):
    account.deletes(end=T0 + timedelta(minutes=2))
    await build(account, monkeypatch, 'on')
    assert len(words(derived(account.strict))) == 4


@pytest.mark.parametrize('mode', ['off', 'count'])
async def test_off_and_count_build_exactly_what_no_deleted_time_builds(account, monkeypatch, mode):
    rows = deepcopy(account.strict.rows)
    await build(account, monkeypatch, 'on')
    plain = deepcopy(account.strict.rows)
    account.strict.rows.clear()
    account.strict.rows.update(rows)
    account.deletes()
    monkeypatch.setattr(stored, 'read_spans', Mock(side_effect=AssertionError('read')))
    await build(account, monkeypatch, mode)
    place = account.strict.rows.pop(PLACE)
    assert place and len(words(derived(account.strict))) == 8
    assert _stable(account.strict.rows) == _stable(plain)


def _stable(rows):
    # The lease of each pass has its own token and end.
    return {key: {k: v for k, v in row.items() if k not in ('token', 'until')} for key, row in rows.items()}


async def test_a_time_set_while_the_builder_works_stops_that_commit(account, monkeypatch):
    commit = service._commit

    def set_first(*args, **kwargs):
        account.deletes()
        return commit(*args, **kwargs)

    monkeypatch.setattr(service, '_commit', set_first)
    assert await build(account, monkeypatch, 'on') == 'raced'
    assert derived(account.strict) == []
    monkeypatch.setattr(service, '_commit', commit)
    await build(account, monkeypatch, 'on', minutes=61)
    assert words(derived(account.strict)) == []


async def test_a_time_that_cannot_be_read_builds_nothing(account, monkeypatch):
    account.deletes()
    account.strict.rows[PLACE]['version'] = 2
    with pytest.raises(rule.DeletedTimeUnreadable):
        await build(account, monkeypatch, 'on')
    assert derived(account.strict) == []


# ------------------------------------------------------------------ Finish

UNITS = [(5000.0, 60.0, b'new'), (1000.0, 60.0, b'old')]


@pytest.fixture
def spans(monkeypatch):
    read = Mock(return_value=(DeletedSpan(None, 4000.0, 4000.0),))
    monkeypatch.setattr(live, 'read_spans', read)
    return read


def test_finish_leaves_deleted_time_to_the_queue(monkeypatch, spans):
    monkeypatch.setenv('DELETED_TIME_MODE', 'on')
    monkeypatch.setattr(live.time, 'time', lambda: 7000.0)
    assert live.finish_outside_deleted_time(UID, UNITS) is False
    assert live.finish_outside_deleted_time(UID, UNITS[:1]) is True
    transaction = object()
    assert live.finish_outside_deleted_time(UID, UNITS, transaction=transaction) is False
    assert spans.call_args.kwargs == {'transaction': transaction}


@pytest.mark.parametrize('mode,counts', [('off', 0), ('count', 1)])
def test_finish_goes_on_and_never_reads_unless_on(monkeypatch, spans, mode, counts):
    later = Mock()
    monkeypatch.setattr(deleted_time_counts, 'later', later)
    monkeypatch.setenv('DELETED_TIME_MODE', mode)
    assert live.finish_outside_deleted_time(UID, UNITS) is True
    assert live.finish_outside_deleted_time(UID, UNITS, transaction=object()) is True
    spans.assert_not_called()
    assert later.call_count == counts


# ------------------------------------------------------------------ the waiting card and the exports


@pytest.mark.parametrize(
    'mode,left', [('on', ['new']), ('count', ['old', 'new', 'no-date']), ('off', ['old', 'new', 'no-date'])]
)
def test_the_waiting_card_leaves_deleted_time_out(account, monkeypatch, mode, left):
    account.deletes()
    at = T0.timestamp()
    units = [{'id': 'old', 'capture_at': at}, {'id': 'new', 'capture_at': at + 900}, {'id': 'no-date'}]
    monkeypatch.setenv('DELETED_TIME_MODE', mode)
    assert [unit['id'] for unit in pending_audio._outside_deleted_time(UID, units)] == left


@pytest.mark.parametrize('mode,lines', [('on', 4), ('count', 8), ('off', 8)])
def test_a_recording_is_shown_without_the_deleted_part(account, monkeypatch, mode, lines):
    account.deletes(end=T0 + timedelta(minutes=2))
    monkeypatch.setenv('DELETED_TIME_MODE', mode)
    row = {**deepcopy(account.strict.rows[path('r')]), 'v3_pending': False}
    shown = conversation_disclosure.disclose(UID, row)
    assert shown.row is not None and len(shown.row['transcript_segments']) == lines


def test_a_full_counting_queue_or_a_failed_read_changes_nothing(monkeypatch, caplog):
    monkeypatch.setenv('DELETED_TIME_MODE', 'count')
    monkeypatch.setattr(
        deleted_time_counts, 'deleted_time_count_executor', Mock(submit=Mock(side_effect=RuntimeError(UID)))
    )
    deleted_time_counts.count(UID, T0, None, site=deleted_time_counts.Site.TEXT)
    assert UID not in caplog.text
