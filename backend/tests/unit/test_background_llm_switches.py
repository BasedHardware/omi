"""Default-off switch for the background folder LLM call (Margin deletion audit). Synthetic data only."""

import inspect

import pytest

import google.auth.credentials  # noqa: F401  # pyright: ignore[reportUnusedImport]

from config import background_llm_switches as switches
from utils.conversations import process_conversation as pc


@pytest.fixture(autouse=True)
def switches_unset(monkeypatch):
    monkeypatch.delenv(switches.AUTO_FOLDER, raising=False)


@pytest.mark.parametrize('read', [switches.auto_folder_enabled])
def test_switches_are_off_unless_exactly_true(monkeypatch, read):
    name = switches.AUTO_FOLDER
    assert read() is False
    for value in ('false', '1', 'on', 'yes', ''):
        monkeypatch.setenv(name, value)
        assert read() is False
    for value in ('true', ' TRUE '):
        monkeypatch.setenv(name, value)
        assert read() is True


def test_folder_llm_pick_is_behind_the_switch():
    source = inspect.getsource(pc)
    assert 'if user_folders and conversation.structured and auto_folder_enabled():' in source
