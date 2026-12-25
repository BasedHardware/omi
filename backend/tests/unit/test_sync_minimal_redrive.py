"""Operator minimal redrive: Parakeet-only STT, attach-first, one cheap title per new row."""

import inspect
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, Mock

import pytest

from database import conversations as conversations_db
from utils import byok
from utils.llm import clients as llm_clients
from utils.stt.outcomes import TranscriptionFailure, sync_failure_from_exception
from utils.sync import minimal_redrive

PARAKEET = ('parakeet', 'multi', 'parakeet')
BASE = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)


# --- payload key ---------------------------------------------------------------------


def test_redrive_mode_is_a_valid_optional_task_payload_key():
    from utils.cloud_tasks import SYNC_JOB_TASK_PAYLOAD_KEYS, sync_job_payload_keys_valid

    # Budget replacements and sequencer re-dispatch revalidate the stored payload.
    assert sync_job_payload_keys_valid(SYNC_JOB_TASK_PAYLOAD_KEYS | {'redrive_mode'})
    assert sync_job_payload_keys_valid(SYNC_JOB_TASK_PAYLOAD_KEYS | {'redrive_mode', 'sequencer_epoch'})


# --- STT: Parakeet only ---------------------------------------------------------------


def test_parakeet_is_pinned_for_a_supported_language(monkeypatch):
    monkeypatch.setattr(minimal_redrive, 'provider_is_enabled', lambda *_: True)
    assert minimal_redrive.parakeet_service('multi') == PARAKEET
    assert minimal_redrive.parakeet_service('de-DE') == ('parakeet', 'de', 'parakeet')


@pytest.mark.parametrize('enabled,language', [(True, 'ja'), (False, 'multi')])
def test_unservable_language_fails_retryably_with_distinct_reason(monkeypatch, enabled, language):
    monkeypatch.setattr(minimal_redrive, 'provider_is_enabled', lambda *_: enabled)
    with pytest.raises(TranscriptionFailure) as raised:
        minimal_redrive.parakeet_service(language)
    # The task boundary maps the typed failure without losing the reason code.
    failure = sync_failure_from_exception(raised.value, provider='parakeet')
    assert failure.retryable is True
    assert failure.error_code == minimal_redrive.PROVIDER_UNAVAILABLE == 'sync_minimal_provider_unavailable'


# --- attach first ---------------------------------------------------------------------


def _row(conversation_id, *, offset, device='dev-1', **extra):
    started = BASE + timedelta(seconds=offset)
    return {
        'id': conversation_id,
        'started_at': started,
        'finished_at': started + timedelta(seconds=60),
        'source': 'omi',
        'client_device_id': device,
        'is_locked': False,
        'status': 'completed',
        **extra,
    }


def _attach(monkeypatch, rows):
    fake_db = MagicMock()
    query = fake_db.collection.return_value.document.return_value.collection.return_value
    ordered = query.where.return_value.where.return_value.order_by.return_value
    ordered.stream.return_value = [Mock(to_dict=Mock(return_value=row)) for row in rows]
    monkeypatch.setattr(conversations_db, 'db', fake_db)
    # Exercise the real query builder and selector; skip only read decoration.
    monkeypatch.setattr(
        conversations_db,
        'get_closest_conversation_to_timestamps',
        inspect.unwrap(conversations_db.get_closest_conversation_to_timestamps),
    )
    start = int(BASE.timestamp())
    capture = {'source': 'omi', 'client_device_id': 'dev-1', 'is_locked': False}
    chosen = minimal_redrive.attach_target('uid-1', start, start + 30, capture)
    lower = query.where.call_args.kwargs['filter']
    return chosen, lower


def test_attaches_to_compatible_row_five_minutes_away(monkeypatch):
    chosen, lower = _attach(monkeypatch, [_row('near', offset=-360)])
    assert chosen == 'near'
    assert lower.value == BASE - timedelta(seconds=600)  # ±10 min only in minimal mode.


@pytest.mark.parametrize(
    'row',
    [
        _row('other-device', offset=-300, device='dev-2'),
        _row('locked', offset=-300, is_locked=True),
        _row('deleted', offset=-300, deleted=True),
        _row('merged', offset=-300, sync_merged_into='x'),
        _row('live', offset=-300, status='in_progress'),
    ],
)
def test_never_attaches_to_an_incompatible_or_deleted_row(monkeypatch, row):
    chosen, _ = _attach(monkeypatch, [row])
    assert chosen is None


def test_incompatible_closer_row_does_not_hide_compatible_one(monkeypatch):
    chosen, _ = _attach(monkeypatch, [_row('closer', offset=0, device='dev-2'), _row('near', offset=-300)])
    assert chosen == 'near'


def test_normal_candidate_query_keeps_two_minute_window(monkeypatch):
    fake_db = MagicMock()
    monkeypatch.setattr(conversations_db, 'db', fake_db)
    query = fake_db.collection.return_value.document.return_value.collection.return_value
    query.where.return_value.where.return_value.order_by.return_value.stream.return_value = []
    inspect.unwrap(conversations_db.get_closest_conversation_to_timestamps)('uid-1', 1000, 1060)
    assert query.where.call_args.kwargs['filter'].value == datetime.fromtimestamp(1000 - 120, tz=timezone.utc)


def test_explicit_or_lineage_bound_targets_are_never_replaced(monkeypatch):
    attach = Mock(return_value='near')
    monkeypatch.setattr(minimal_redrive, 'attach_target', attach)
    args = ('uid-1', 1000, 1060, 'omi', 'dev-1', False)
    assert minimal_redrive.segment_target('minimal', 'given', None, *args) == 'given'
    assert minimal_redrive.segment_target('minimal', None, 'stamp_fallback', *args) is None
    assert minimal_redrive.segment_target(None, None, None, *args) is None
    attach.assert_not_called()
    assert minimal_redrive.segment_target('minimal', None, None, *args) == 'near'


def test_title_call_never_uses_a_users_own_key(monkeypatch):
    seen = []

    def fake_get_llm(feature, uid=None):
        seen.append(byok.get_byok_keys())
        return Mock(invoke=Mock(return_value=Mock(content='{"title": "T", "overview": "O."}')))

    monkeypatch.setattr(llm_clients, 'get_llm', fake_get_llm)
    byok.set_byok_keys({'openrouter': 'user-key', 'anthropic': 'user-key'})
    try:
        assert minimal_redrive.generate_title('uid-1', 'hello') == ('T', 'O.')
        assert seen == [{}]  # Company gpt-6-luna lane only.
        assert byok.get_byok_keys() == {'openrouter': 'user-key', 'anthropic': 'user-key'}
    finally:
        byok.set_byok_keys({})
