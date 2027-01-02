"""Default-off switches for the background folder and goal LLM calls (Margin deletion audit). Synthetic data only."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import google.auth.credentials  # noqa: F401  # pyright: ignore[reportUnusedImport]

from config import background_llm_switches as switches
from models.chat import SendMessageRequest
from utils import chat_turn
from utils.conversations import process_conversation as pc


@pytest.fixture(autouse=True)
def switches_unset(monkeypatch):
    monkeypatch.delenv(switches.AUTO_FOLDER, raising=False)
    monkeypatch.delenv(switches.GOALS_LLM, raising=False)


@pytest.mark.parametrize('read', [switches.auto_folder_enabled, switches.goals_background_llm_enabled])
def test_switches_are_off_unless_exactly_true(monkeypatch, read):
    name = switches.AUTO_FOLDER if read is switches.auto_folder_enabled else switches.GOALS_LLM
    assert read() is False
    for value in ('false', '1', 'on', 'yes', ''):
        monkeypatch.setenv(name, value)
        assert read() is False
    for value in ('true', ' TRUE '):
        monkeypatch.setenv(name, value)
        assert read() is True


def _legacy_card():
    segment = SimpleNamespace(text=' '.join(['word'] * 40), is_user=True)
    return SimpleNamespace(
        id='synthetic-id',
        v3_derived=False,
        manual_end=False,
        home_hidden_reason=None,
        started_at=None,
        transcript_segments=[segment],
        structured=SimpleNamespace(overview='A synthetic overview long enough to extract from.'),
    )


@pytest.mark.parametrize('enabled', [False, True])
def test_background_goal_progress_runs_only_when_switched_on(monkeypatch, enabled):
    if enabled:
        monkeypatch.setenv(switches.GOALS_LLM, 'true')
    extract = MagicMock()
    monkeypatch.setattr(pc, 'extract_and_update_goal_progress', extract)
    monkeypatch.setattr(pc.redis_db, 'try_acquire_conversation_goal_lock', lambda *a: True)
    assert pc.update_goal_progress('synthetic-uid', _legacy_card()) is True
    assert extract.call_count == (1 if enabled else 0)


class _ReachedAppLookup(Exception):
    """Stops the chat turn right after the goal-extraction decision."""


@pytest.mark.parametrize('enabled', [False, True])
def test_chat_goal_extraction_takes_the_lock_only_when_switched_on(monkeypatch, enabled):
    if enabled:
        monkeypatch.setenv(switches.GOALS_LLM, 'true')
    lock = MagicMock(return_value=True)
    executor = MagicMock()
    for name, value in {
        'enforce_chat_quota': lambda *a, **k: None,
        'resolve_chat_target': lambda *a: SimpleNamespace(app_id=None, session=None),
        '_record_chat_quota_question': lambda *a, **k: None,
        '_persist_message': lambda *a, **k: None,
        'try_acquire_goal_extraction_lock': lock,
        'llm_executor': executor,
        'get_available_app_by_id': MagicMock(side_effect=_ReachedAppLookup),
    }.items():
        monkeypatch.setattr(chat_turn, name, value)

    with pytest.raises(_ReachedAppLookup):
        chat_turn.run_chat_turn(
            'synthetic-uid', 'app', None, SendMessageRequest(text='synthetic text'), MagicMock(), principal=MagicMock()
        )

    assert lock.call_count == (1 if enabled else 0)
    assert executor.submit.call_count == (1 if enabled else 0)


@pytest.mark.parametrize('enabled', [False, True])
def test_folder_llm_pick_runs_only_when_switched_on(monkeypatch, caplog, enabled):
    caplog.set_level('INFO')
    if enabled:
        monkeypatch.setenv(switches.AUTO_FOLDER, 'true')
    conversation = MagicMock(id='synthetic-id', folder_id=None, apps_results=[], suggested_summarization_apps=[])
    conversation.structured.configure_mock(category=None, title='Invented title', overview='Invented overview.')
    conversation.private_cloud_sync_enabled = False
    pick = MagicMock(return_value=('folder-1', 0.9, 'Invented reason'))
    runners = []
    for target, name, value in [
        (pc, '_get_structured', lambda *a, **k: (MagicMock(), False)),
        (pc, '_get_conversation_obj', lambda *a, **k: conversation),
        (pc.lifecycle_service, 'persist_processed_conversation', MagicMock(return_value=True)),
        (pc, 'submit_with_context', MagicMock()),
        (pc, 'trigger_conversation_apps', MagicMock()),
        (pc, '_extract_memories', MagicMock()),
        (pc, 'conversations_db', MagicMock()),
        (pc, 'folders_db', MagicMock(get_folders=MagicMock(return_value=['synthetic-folder']))),
        (pc, 'assign_conversation_to_folder', pick),
    ]:
        monkeypatch.setattr(target, name, value)
    source = MagicMock(source='omi')
    source.get_person_ids.return_value = []

    pc.process_conversation(
        'synthetic-uid', 'en', source, defer_derived_effects=True, derived_effects_observer=runners.append
    )
    runners[0]()

    assert pick.call_count == (1 if enabled else 0)
    assert ('folder-1' in caplog.text) is enabled
    assert 'Invented' not in caplog.text
