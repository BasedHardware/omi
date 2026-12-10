"""Sub-minimum automatic v3 cards skip the folder, goal and memory calls (H06). All examples are synthetic."""

from types import SimpleNamespace
from typing import Any

import inspect

import pytest

import google.auth.credentials  # noqa: F401  # pyright: ignore[reportUnusedImport]

from config import conversations_v3 as v3_config
from utils.conversations import minimum_derived
from utils.conversations import process_conversation as pc
from utils.conversations.v3.word_floor import MIN_HOME_WORDS


@pytest.fixture(autouse=True)
def guards_on(monkeypatch):
    monkeypatch.delenv(v3_config.QUALITY_GUARDS_ENV, raising=False)


def card_fields(words=40, *, reason='below_word_minimum', manual_end=False, is_user=False, v3=True) -> dict[str, Any]:
    return {
        'v3_derived': v3,
        'manual_end': manual_end,
        'home_hidden_reason': reason,
        'transcript_segments': [{'text': ' '.join(['word'] * words), 'is_user': is_user}],
        'structured': {'title': 'Synthetic'},
    }


def card(words=40, *, mapping=False, **fields) -> Any:
    data = card_fields(words, **fields)
    if mapping:
        return data
    segments = [SimpleNamespace(**segment) for segment in data['transcript_segments']]
    return SimpleNamespace(**{**data, 'transcript_segments': segments, 'structured': SimpleNamespace()})


@pytest.mark.parametrize('mapping', [False, True])
@pytest.mark.parametrize('reason', ['below_word_minimum', 'uncertain_background_below_word_minimum'])
def test_sub_minimum_automatic_card_skips_side_calls(reason, mapping):
    row = card(reason=reason, mapping=mapping)
    assert minimum_derived.below_minimum_card(row)
    assert minimum_derived.no_side_calls(row) and minimum_derived.skip_goal_call(row)


def test_manual_end_keeps_the_full_fan_out():
    row = card(manual_end=True)
    assert not minimum_derived.no_side_calls(row)
    assert not minimum_derived.skip_goal_call(row)  # manual-end is never skipped, even with no owner segment


def test_a_card_that_grew_past_the_minimum_gets_the_full_fan_out_even_with_a_stale_reason():
    row = card(words=MIN_HOME_WORDS, is_user=True)
    assert not minimum_derived.no_side_calls(row) and not minimum_derived.skip_goal_call(row)


def test_full_card_skips_only_goals_without_an_owner_segment():
    owner = card(words=MIN_HOME_WORDS + 10, reason='conversation', is_user=True)
    no_owner = card(words=MIN_HOME_WORDS + 10, reason='conversation')
    assert not minimum_derived.no_side_calls(owner) and not minimum_derived.skip_goal_call(owner)
    assert not minimum_derived.no_side_calls(no_owner) and minimum_derived.skip_goal_call(no_owner)


def test_legacy_conversations_and_the_kill_switch_keep_todays_behavior(monkeypatch):
    legacy = card(v3=False)
    assert not minimum_derived.no_side_calls(legacy) and not minimum_derived.skip_goal_call(legacy)
    monkeypatch.setenv(v3_config.QUALITY_GUARDS_ENV, 'false')
    row = card()
    assert not minimum_derived.no_side_calls(row) and not minimum_derived.skip_goal_call(row)


def test_server_minimum_still_skips():
    data = card_fields(MIN_HOME_WORDS + 10, reason='conversation', is_user=True)
    data['structured'] = {'title': 'Synthetic', 'title_provenance': 'server_minimum'}
    assert minimum_derived.no_side_calls(data) and minimum_derived.skip_goal_call(data)


def test_the_goal_memory_and_folder_seams_ask_the_side_call_predicates():
    assert 'skip_goal_call(conversation)' in inspect.getsource(pc.update_goal_progress)
    assert "no_side_calls(conversation) or exclude_from_derived(uid, conversation, consumer='memories')" in (
        inspect.getsource(pc.extract_memories)
    )
    assert 'not conversation.folder_id and not no_side_calls(conversation)' in inspect.getsource(pc)


def test_goal_progress_makes_no_call_on_a_sub_minimum_card(monkeypatch):
    calls = []
    monkeypatch.setattr(pc, 'extract_and_update_goal_progress', lambda *a, **k: calls.append(a))
    monkeypatch.setattr(pc.redis_db, 'try_acquire_conversation_goal_lock', lambda *a: True)
    row = card()
    row.id, row.structured.overview = 'synthetic-id', 'A synthetic overview of the short card.'
    assert pc.update_goal_progress('synthetic-uid', row) is True
    assert calls == []
