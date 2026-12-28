"""Operator minimal redrive: Parakeet-only STT, attach-first, one cheap title per new row."""

import inspect
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, Mock

import pytest

from google.cloud import firestore

from database import conversations as conversations_db
from database.conversation_disclosure import UNMARKED
from database.conversations_v3_fence import ProcessingPersistenceFenced
from utils import byok
from utils.conversations import media_disclosure
from utils.llm import clients as llm_clients
from utils.stt.outcomes import TranscriptionFailure, sync_failure_from_exception
from utils.sync import minimal_redrive, legacy_segment_core as pipeline

PARAKEET = ('parakeet', 'multi', 'parakeet')
NAMED = [{'conversation_id': 'gone', 'ids': ['s']}]
BASE = datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc)


# --- payload parsing and kill switch -------------------------------------------------


@pytest.mark.parametrize(
    'payload,expected',
    [
        ({'redrive_mode': 'minimal'}, 'minimal'),
        ({'redrive_mode': 'MINIMAL'}, None),
        ({'redrive_mode': 'full'}, None),
        ({'redrive_mode': True}, None),
        ({'redrive_mode': None}, None),
        ({}, None),
        ('minimal', None),
        (None, None),
    ],
)
def test_only_the_exact_minimal_value_selects_the_mode(payload, expected):
    assert minimal_redrive.parse_mode(payload) == expected


@pytest.mark.parametrize(
    'value,expected', [(None, True), ('true', True), ('false', False), ('0', False), ('off', False)]
)
def test_kill_switch_defaults_on(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv('SYNC_MINIMAL_REDRIVE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('SYNC_MINIMAL_REDRIVE_ENABLED', value)
    assert minimal_redrive.enabled() is expected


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


# --- minimal finalize -----------------------------------------------------------------


def _finalize_fixture(monkeypatch, rows, reply='{"title": "Lunch plans", "overview": "Agreed to meet at noon."}'):
    monkeypatch.setattr(minimal_redrive.conversations_db, 'get_conversation', lambda uid, cid: rows.get(cid))
    persist = Mock(return_value=True)
    monkeypatch.setattr(minimal_redrive.lifecycle_service, 'persist_processed_conversation', persist)
    llm = Mock()
    llm.invoke = Mock(side_effect=reply) if isinstance(reply, Exception) else Mock(return_value=Mock(content=reply))
    get_llm = Mock(return_value=llm)
    monkeypatch.setattr(llm_clients, 'get_llm', get_llm)
    # The marks beside the stored row, read again before the save.
    now = lambda refs, **_: [Mock(exists=True, to_dict=lambda: rows.get('marks_now', {}))]
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: MagicMock(get_all=now))
    return persist, llm, get_llm


def _stored(conversation_id, **extra):
    return {
        'id': conversation_id,
        'status': 'completed',
        'sync_relevance': 'keep',
        'sync_content_revision': 3,
        'data_protection_level': 'standard',
        'structured': {'title': 'Hello there', 'overview': '', 'title_provenance': 'server_minimum'},
        'transcript_segments': [{'text': 'Hello there'}],
        **extra,
    }


def test_new_row_gets_exactly_one_cheap_llm_call_and_lifecycle_persist(monkeypatch):
    persist, llm, get_llm = _finalize_fixture(monkeypatch, {'new': _stored('new')})
    response = {'new_memories': {'new'}, 'updated_memories': set(), '_merged': {'new': 'en'}}
    minimal_redrive.finalize('uid-1', response)
    get_llm.assert_called_once_with('sync_redrive_title', uid='uid-1')
    llm.invoke.assert_called_once()
    payload = persist.call_args.args[1]
    # Title and overview only: no memories, action items, apps, folders or other effects.
    assert payload == {
        'id': 'new',
        'status': 'completed',
        'structured': {
            'title': 'Lunch plans',
            'overview': 'Agreed to meet at noon.',
            'title_provenance': firestore.DELETE_FIELD,
        },
        'sync_content_revision': 3,
        'data_protection_level': 'standard',  # Stored level, never re-stamped.
    }
    assert '_merged' not in response


def test_a_title_made_from_a_line_deleted_meanwhile_is_not_saved(monkeypatch):
    lines = [{'id': 's', 'text': 'x'}]
    rows = {'new': _stored('new', transcript_segments=lines), 'marks_now': {UNMARKED: NAMED}}
    persist, llm, _ = _finalize_fixture(monkeypatch, rows)
    with pytest.raises(ProcessingPersistenceFenced):
        minimal_redrive.finalize('uid-1', {'new_memories': {'new'}, 'updated_memories': set()})
    llm.invoke.assert_called_once()
    persist.assert_not_called()


def test_updated_rows_get_zero_llm_calls_and_no_writes(monkeypatch):
    persist, llm, _ = _finalize_fixture(monkeypatch, {'old': _stored('old')})
    minimal_redrive.finalize('uid-1', {'new_memories': set(), 'updated_memories': {'old'}, '_merged': {'old': 'en'}})
    llm.invoke.assert_not_called()
    persist.assert_not_called()


@pytest.mark.parametrize(
    'row',
    [
        _stored('new', structured={'title': 'Done', 'overview': 'Already titled.'}),
        _stored('new', deleted=True),
        _stored('new', discarded=True, sync_relevance='review'),
        # The title would be made from a line that was deleted beside it.
        _stored('new', transcript_segments=[{'id': 's', 'text': 'x'}], **{UNMARKED: NAMED}),
        None,
    ],
)
def test_repeat_or_unavailable_new_row_creates_no_new_work(monkeypatch, row):
    persist, llm, _ = _finalize_fixture(monkeypatch, {'new': row})
    minimal_redrive.finalize('uid-1', {'new_memories': {'new'}, 'updated_memories': set()})
    llm.invoke.assert_not_called()
    persist.assert_not_called()


@pytest.mark.parametrize('reply', [RuntimeError('gateway down'), 'not json', '{"title": "", "overview": ""}'])
def test_llm_failure_keeps_deterministic_minimum_with_no_write(monkeypatch, reply):
    persist, llm, _ = _finalize_fixture(monkeypatch, {'new': _stored('new')}, reply=reply)
    minimal_redrive.finalize('uid-1', {'new_memories': {'new'}, 'updated_memories': set()})
    llm.invoke.assert_called_once()
    persist.assert_not_called()


def test_fenced_new_row_is_not_titled(monkeypatch):
    persist, llm, _ = _finalize_fixture(monkeypatch, {'new': _stored('new')})
    minimal_redrive.finalize(
        'uid-1', {'new_memories': {'new'}, 'updated_memories': set(), '_fenced_conversation_ids': {'new'}}
    )
    llm.invoke.assert_not_called()


def test_finalize_never_enters_full_post_processing(monkeypatch):
    reprocess = Mock(side_effect=AssertionError('full post-processing'))
    monkeypatch.setattr(pipeline, '_reprocess_conversation_after_update', reprocess)
    monkeypatch.setattr(pipeline, 'process_conversation', reprocess)
    _finalize_fixture(monkeypatch, {'new': _stored('new')})
    minimal_redrive.finalize('uid-1', {'new_memories': {'new'}, 'updated_memories': {'old'}, '_merged': {}})
    reprocess.assert_not_called()


# --- coordinator wiring ----------------------------------------------------------------


@pytest.fixture(scope='module')
def coordinator():
    from pathlib import Path

    from testing.import_isolation import load_module_fresh, stub_modules
    from tests.unit._sync_pipeline_fakes import _build_pipeline_fakes

    with stub_modules(_build_pipeline_fakes()):
        yield load_module_fresh(
            'utils.sync.legacy_segment_core',
            str(Path(__file__).resolve().parents[2] / 'utils/sync/legacy_segment_core.py'),
        )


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
