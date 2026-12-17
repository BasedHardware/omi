"""Default-off switches for the background folder and goal LLM calls (Margin deletion audit). Synthetic data only."""

import inspect
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import google.auth.credentials  # noqa: F401  # pyright: ignore[reportUnusedImport]

from config import background_llm_switches as switches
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


def test_chat_goal_extraction_checks_the_switch_before_taking_the_lock():
    source = inspect.getsource(chat_turn)
    assert 'goals_background_llm_enabled() and try_acquire_goal_extraction_lock(uid)' in source


def test_folder_llm_pick_is_behind_the_switch():
    source = inspect.getsource(pc)
    assert 'if user_folders and conversation.structured and auto_folder_enabled():' in source
