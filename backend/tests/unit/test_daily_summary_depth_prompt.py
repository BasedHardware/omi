"""The saved depth changes the real daily-summary LLM request, not just settings UI."""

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
        {
            'date': '2026-09-29',
            'headline': 'Made progress',
            'overview': 'Shipped the first prototype.',
            'earlier_recap_refs': [],
        }
    ]
    ext.goals_db.get_user_goals.return_value = [
        {'title': 'Finish the project', 'description': 'Ship a working release'}
    ]

    recap = ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    assert recap['earlier_recap_refs'] == []
    prompt = ext.get_llm.return_value.invoke.call_args.args[0]
    assert '2026-09-29: Made progress — Shipped the first prototype.' in prompt
    assert 'Finish the project: Ship a working release' in prompt
    ext.daily_summaries_db.get_daily_summaries.assert_called_once_with('user-1', limit=3, end_date='2026-09-29')
    ext.goals_db.get_user_goals.assert_called_once_with('user-1', limit=3)


def test_a_deep_recap_names_the_conversations_behind_the_earlier_recaps_it_used(ext, monkeypatch):
    _configure(ext)
    monkeypatch.setattr(ext, 'gone_conversations', lambda _uid, ids: set())
    ext.users_db.get_user_profile = MagicMock(
        return_value={'time_zone': 'UTC', 'language': 'en', 'daily_summary_depth': 'deep'}
    )
    ext.daily_summaries_db.get_daily_summaries.return_value = [
        {
            'date': '2026-09-29',
            'headline': 'Made progress',
            'conversation_refs': [{'id': 'earlier-2'}, {'id': 'earlier-1'}],
            'earlier_recap_refs': [],
        },
        # Written from an earlier recap itself.
        {'date': '2026-09-28', 'headline': 'Second hand', 'earlier_recap_refs': [{'id': 'old'}]},
        # Written before a recap said whether it used earlier ones.
        {'date': '2026-09-27', 'headline': 'Unknown origin', 'conversation_refs': [{'id': 'old'}]},
    ]
    ext.goals_db.get_user_goals.return_value = []

    recap = ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    prompt = ext.get_llm.return_value.invoke.call_args.args[0]
    assert 'Made progress' in prompt
    assert 'Second hand' not in prompt and 'Unknown origin' not in prompt
    assert recap['earlier_recap_refs'] == [{'id': 'earlier-1'}, {'id': 'earlier-2'}]


def test_a_recap_without_earlier_recaps_says_so(ext):
    _configure(ext)

    recap = ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    assert recap['earlier_recap_refs'] == []


def test_a_recap_leaves_out_tasks_of_a_conversation_that_is_gone(ext, monkeypatch):
    _configure(ext)
    tasks = [
        {'id': key, 'description': key, 'conversation_id': cid}
        for key, cid in (('a', 'gone'), ('b', 'kept'), ('c', None))
    ]
    ext.action_items_db.get_action_items = MagicMock(return_value=tasks)
    monkeypatch.setattr(ext, 'gone_conversations', lambda uid, ids: ids & {'gone'})

    recap = ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')

    assert [task['id'] for task in recap['action_items']] == ['b', 'c']
    assert recap['stats']['action_items_count'] == 2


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
    synthesis = SimpleNamespace(summary_fields=lambda uid, rows, **kwargs: rules.append(kwargs['depth_rule']))
    monkeypatch.setattr(ext, 'daily_synthesis', synthesis)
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
    real, received, prompts = ext.daily_synthesis, [], []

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
        return real.summary_fields(uid, [episode], invoke=lambda p: prompts.append(p) or 'not json', **kwargs)

    monkeypatch.setattr(ext, 'daily_synthesis', SimpleNamespace(summary_fields=summary_fields))
    ext.generate_comprehensive_daily_summary('user-1', [_Convo('conversation-1')], '2026-09-30')
    assert received == [user_name]
    systems = [text for role, text in prompts[0] if role == 'system']
    owner_lines = [text for text in systems if "The account owner's name is" in text]
    assert owner_lines == ([real.owner_rule('TestUser')] if named else [])
    if named:
        assert owner_lines[0].startswith("The account owner's name is TestUser.")
