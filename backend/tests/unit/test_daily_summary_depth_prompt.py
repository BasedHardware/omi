"""The saved depth changes the real daily-summary LLM request, not just settings UI."""

import json
from datetime import datetime, timedelta, timezone
from pydantic import ValidationError
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from tests.unit.test_daily_summary_zero_coordinate_locations import _Convo, _configure, ext
from utils.memory.read_resilience import MemoryReadAdmissionDenied


@pytest.mark.parametrize(
    ('stored_depth', 'expected_text', 'excluded_text'),
    [
        ('brief', 'highlights: Max 4. One sentence each.', 'No fixed item count'),
        ('normal', 'Include up to 8 genuinely useful items per section', 'highlights: Max 4'),
        ('deep', 'Do not impose a fixed item count', 'highlights: Max 4'),
        ('not-a-depth', 'highlights: Max 4. One sentence each.', 'No fixed item count'),
    ],
)
def test_generation_uses_account_depth(ext, stored_depth, expected_text, excluded_text):
    _configure(ext)
    ext.users_db.get_user_profile = MagicMock(
        return_value={'time_zone': 'UTC', 'language': 'en', 'daily_summary_depth': stored_depth}
    )

    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    prompt = ext.get_llm.return_value.invoke.call_args.args[0]
    assert expected_text in prompt
    assert excluded_text not in prompt
    assert 'Respond with ONLY valid JSON' in prompt
    if stored_depth == 'deep':
        assert 'A real decision with two to four sentences explaining the evidence and significance' in prompt
    if stored_depth == 'brief':
        assert "Short question that wasn't answered" in prompt
    if stored_depth != 'deep':
        ext.daily_summaries_db.get_daily_summaries.assert_not_called()
        ext.goals_db.get_user_goals.assert_not_called()


def test_deep_reflection_uses_only_earlier_recaps_and_active_goals(ext):
    _configure(ext)
    ext.users_db.get_user_profile = MagicMock(
        return_value={'time_zone': 'UTC', 'language': 'en', 'daily_summary_depth': 'deep'}
    )
    ext.daily_summaries_db.get_daily_summaries.return_value = [
        {'date': '2026-09-29', 'headline': 'Made progress', 'overview': 'Shipped the first prototype.'}
    ]
    ext.goals_db.get_user_goals.return_value = [
        {'title': 'Finish the project', 'description': 'Ship a working release'}
    ]

    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    prompt = ext.get_llm.return_value.invoke.call_args.args[0]
    assert '2026-09-29: Made progress — Shipped the first prototype.' in prompt
    assert 'Finish the project: Ship a working release' in prompt
    ext.daily_summaries_db.get_daily_summaries.assert_called_once_with('user-1', limit=3, end_date='2026-09-29')
    ext.goals_db.get_user_goals.assert_called_once_with('user-1', limit=3)


def test_daily_recap_normalizes_a_sentinel_language_to_english(ext):
    _configure(ext)
    ext.users_db.get_user_profile = MagicMock(
        return_value={'time_zone': 'UTC', 'language': 'multi', 'daily_summary_depth': 'normal'}
    )

    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    prompt = ext.get_llm.return_value.invoke.call_args.args[0]
    assert 'OUTPUT LANGUAGE: en.' in prompt
    assert 'OUTPUT LANGUAGE: multi.' not in prompt


def test_shared_kill_switch_restores_comprehensive_recap_language_prompt(ext, monkeypatch):
    _configure(ext)
    monkeypatch.setenv('EPISODE_OUTPUT_LANGUAGE_PIN', 'off')
    ext.users_db.get_user_profile = MagicMock(
        return_value={'time_zone': 'UTC', 'language': 'ja', 'daily_summary_depth': 'normal'}
    )

    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    prompt = ext.get_llm.return_value.invoke.call_args.args[0]
    assert 'You MUST write every word of this summary in ja' in prompt
    assert 'Keep names and quoted words verbatim.' not in prompt


def test_deep_reflection_missing_optional_context_still_generates(ext):
    _configure(ext)
    ext.users_db.get_user_profile = MagicMock(
        return_value={'time_zone': 'UTC', 'language': 'en', 'daily_summary_depth': 'deep'}
    )
    ext.daily_summaries_db.get_daily_summaries.side_effect = RuntimeError('unavailable')

    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    assert 'Do not impose a fixed item count' in ext.get_llm.return_value.invoke.call_args.args[0]
    ext.record_fallback.assert_called_once()
    assert ext.record_fallback.call_args.kwargs['component'] == 'daily_summary'
    assert ext.record_fallback.call_args.kwargs['outcome'] == 'degraded'


def test_recap_is_written_when_the_background_memory_read_is_refused(ext, monkeypatch):
    _configure(ext)
    monkeypatch.setattr(ext, 'get_prompt_memories', MagicMock(side_effect=MemoryReadAdmissionDenied()))
    monkeypatch.setattr(ext, 'get_user_name', MagicMock(return_value='TestUser'))

    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    assert 'You are creating a daily summary for TestUser.' in ext.get_llm.return_value.invoke.call_args.args[0]
    recorded = ext.record_fallback.call_args_list[0].kwargs
    assert (recorded['from_mode'], recorded['outcome']) == ('background_memories', 'degraded')


def test_daily_summary_prompt_separates_calendar_plans_from_outcomes(ext):
    _configure(ext)
    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')
    prompt = ext.get_llm.return_value.invoke.call_args.args[0]
    assert 'Calendar titles and invitations describe planned context, not observed outcomes.' in prompt
    assert 'Do not report attendance or completion from a calendar title alone.' in prompt
    assert 'supplied conversation notes, action items, or events' in prompt
    assert 'Preserve transcript-supported' not in prompt


@pytest.mark.parametrize(('depth', 'synthesized'), [('brief', True), ('normal', True), ('deep', False)])
def test_daily_synthesis_keeps_the_saved_depth(ext, monkeypatch, depth, synthesized):
    """Brief and normal pass their overview length into the synthesis; deep keeps the deep-reflection prompt."""
    _configure(ext)
    ext.users_db.get_user_profile = MagicMock(
        return_value={'time_zone': 'UTC', 'language': 'en', 'daily_summary_depth': depth}
    )
    rules = []
    monkeypatch.setattr(
        ext.daily_synthesis, 'summary_fields', lambda uid, rows, **kwargs: rules.append(kwargs['depth_rule'])
    )
    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')
    overview_copy = ext._daily_summary_depth_copy(depth)[0]
    assert rules == ([f'DETAIL LEVEL: {depth}. day_narrative: {overview_copy}'] if synthesized else [])
    if not synthesized:
        assert 'Do not impose a fixed item count' in ext.get_llm.return_value.invoke.call_args.args[0]
        ext.goals_db.get_user_goals.assert_called_once()


@pytest.mark.parametrize(('user_name', 'named'), [('TestUser', True), ('The User', False), (None, False)])
def test_daily_synthesis_names_the_resolved_owner(ext, monkeypatch, user_name, named):
    """The owner name ``generate_comprehensive_daily_summary`` resolves reaches the synthesis prompt; an unknown
    or placeholder name adds no owner line."""
    _configure(ext)
    ext.users_db.get_user_profile = MagicMock(
        return_value={'time_zone': 'UTC', 'language': 'en', 'daily_summary_depth': 'normal'}
    )
    monkeypatch.setattr(ext, 'get_prompt_memories', MagicMock(return_value=(user_name, '')))
    real, received, prompts = ext.daily_synthesis.summary_fields, [], []

    def summary_fields(uid, rows, **kwargs):
        received.append(kwargs.get('owner_name'))
        episode = SimpleNamespace(
            id='synthetic-1',
            started_at=kwargs['start'],
            discarded=False,
            home_hidden=False,
            kind='conversation',
            content_kind=None,
            structured=SimpleNamespace(title='Synthetic topic', overview='A synthetic overview.', action_items=[]),
        )
        kwargs['selected'] = ([episode], [])
        return real(uid, [episode], invoke=lambda p: prompts.append(p) or 'not json', **kwargs)

    monkeypatch.setattr(ext.daily_synthesis, 'summary_fields', summary_fields)
    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')
    assert received == [user_name]
    systems = [text for role, text in prompts[0] if role == 'system']
    owner_lines = [text for text in systems if "The account owner's name is" in text]
    assert owner_lines == ([ext.daily_synthesis.owner_rule('TestUser')] if named else [])
    if named:
        assert owner_lines[0].startswith("The account owner's name is TestUser.")


@pytest.mark.parametrize(
    'reply',
    [
        '{"headline": "Launch day", "overview": "Sam said \\"ship it\\" at noon.", "day_emoji": "X"}',
        '{"headline": \\"Launch day\\", "overview": "Sam said ship it at noon.", "day_emoji": "X"}',
    ],
    ids=['quoted_phrase', 'needs_repair'],
)
def test_a_quoted_phrase_does_not_empty_the_recap(ext, reply):
    _configure(ext)
    ext.get_llm.return_value.invoke.return_value = SimpleNamespace(content=reply)

    recap = ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    assert recap['headline'] == 'Launch day'
    assert 'ship it' in recap['overview']


@pytest.mark.parametrize('succeeds', [True, False])
def test_only_admitted_cards_deferred_by_the_cap_roll_forward(ext, monkeypatch, caplog, succeeds):
    _configure(ext)
    start = datetime(2026, 9, 30, tzinfo=timezone.utc)
    end = start + timedelta(hours=12)
    rows = [_Convo(str(i), started_at=start + timedelta(minutes=i)) for i in range(83)]
    for row in rows:
        row.kind = 'conversation'
        row.home_hidden = False
        row.structured = SimpleNamespace(title='Private topic', overview='Discussion.', action_items=[])
    rows[81].kind = 'voice_work'
    rows[82].home_hidden_reason = 'uncertain_background_below_word_minimum'
    synthesis = ext.daily_synthesis
    assert synthesis.select(rows[::-1], start, end) == (rows[1:81], [rows[81]])
    assert 'event=daily_synthesis_capped kind=episodes total=81 kept=80 dropped=1' in caplog.text
    assert 'Private topic' not in caplog.text
    select = MagicMock(wraps=synthesis.select_with_dropped)
    fields = MagicMock(return_value={'headline': 'Today'} if succeeds else None)
    monkeypatch.setattr(synthesis, 'select_with_dropped', select)
    monkeypatch.setattr(synthesis, 'summary_fields', fields)
    result = ext.generate_comprehensive_daily_summary('u', rows, '2026-09-30', start, end)
    select.assert_called_once()
    assert fields.call_args.kwargs['selected'] == (rows[1:81], [rows[81]])
    expected = rows[1:] if succeeds else rows
    assert [ref['id'] for ref in result['conversation_refs']] == [row.id for row in expected]
    assert result['stats']['summarized_conversations'] == len(expected)


@pytest.mark.parametrize('reply,error', [('not json', json.JSONDecodeError), ('{"highlights":42}', ValidationError)])
def test_invalid_recap_is_not_replaced_by_a_basic_summary(ext, reply, error):
    _configure(ext)
    ext.get_llm.return_value.invoke.return_value.content = reply
    with pytest.raises(error):
        ext.generate_comprehensive_daily_summary('u', [_Convo('c')], '2026-09-30')
