"""Bounded final-response synthesis on shaped chat budget exhaustion and explicit failure reason attribution (SCA-7928).

Owns regression tests for:
- Graceful tool-free synthesis when shaped chat exhausts its turn or tool budget,
  delivering a helpful answer from gathered tool context without failing the user turn.
- Telemetry counting via ``omi_chat_budget_synthesis_total{reason, outcome}``.
- Explicit ``setup_*`` and ``stream_*`` failure reason attribution instead of ``unknown``.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from utils.llm.shaped_agent import Budget
from utils.messaging import context as context_module
from utils.observability.reasons import (
    ChatResponseFailureReason,
    chat_response_failure_reason,
    exception_class_name,
)
from utils.retrieval import agentic, shaped_chat
from utils.retrieval.transcript_recall import (
    UNVERIFIED_TRANSCRIPT_ANSWER,
    begin_transcript_recall,
)

_TOOL_SCHEMA = [
    {
        'type': 'function',
        'function': {
            'name': 'search_conversations_tool',
            'description': 'Search saved conversations',
            'parameters': {'type': 'object', 'properties': {'query': {'type': 'string'}}},
        },
    }
]


def _synthesis_count(reason: str, outcome: str) -> float:
    return shaped_chat.SHAPED_CHAT_BUDGET_SYNTHESIS_TOTAL.labels(reason=reason, outcome=outcome)._value.get()


def _setup_shaped_env(monkeypatch, *, budget: Budget, model, execute_fn):
    real_chat_mount = agentic.chat_mount

    def bounded_mount(tool_schemas, *, deadline_seconds=150.0):
        return replace(real_chat_mount(tool_schemas, deadline_seconds=deadline_seconds), budget=budget)

    monkeypatch.setattr(agentic, 'chat_mount', bounded_mount)
    monkeypatch.setattr(agentic, 'get_llm', lambda *a, **k: model)
    monkeypatch.setattr(agentic, '_execute_tool', execute_fn)
    monkeypatch.setattr(agentic, 'gpt56_explicit_cache_enabled', lambda: False)
    monkeypatch.setattr(context_module, 'take_prepared', AsyncMock(return_value={'summary': '', 'digest': ''}))
    monkeypatch.setattr(context_module, 'schedule_refresh', lambda *a, **k: None)


class _FakeModel:
    def __init__(self, *, loop_turns, synth_response=None, synth_error=None):
        self.loop_turns = list(loop_turns)
        self.synth_response = synth_response
        self.synth_error = synth_error
        self.bind_calls: list[dict] = []
        self.histories: list[list] = []
        self._loop_index = 0

    def bind(self, **kwargs):
        self.bind_calls.append(kwargs)
        is_synth = kwargs.get('tool_choice') == 'none'
        parent = self

        class _Bound:
            async def astream(self, history):
                parent.histories.append(list(history))
                if is_synth:
                    if parent.synth_error is not None:
                        raise parent.synth_error
                    if parent.synth_response:
                        yield SimpleNamespace(content=parent.synth_response, tool_call_chunks=[])
                    return
                idx = parent._loop_index
                parent._loop_index += 1
                chunk = parent.loop_turns[min(idx, len(parent.loop_turns) - 1)]
                if isinstance(chunk, list):
                    for part in chunk:
                        yield part
                else:
                    yield chunk

        return _Bound()


def _tool_call_chunk(call_id: str, query: str = 'standup'):
    return SimpleNamespace(
        content='',
        tool_call_chunks=[
            {
                'index': 0,
                'id': call_id,
                'name': 'search_conversations_tool',
                'args': f'{{"query":"{query}"}}',
            }
        ],
    )


async def test_turn_budget_exhaustion_synthesizes_bounded_answer_without_failing(monkeypatch):
    model = _FakeModel(
        loop_turns=[_tool_call_chunk('c1', 'budget'), _tool_call_chunk('c2', 'more')],
        synth_response='Based on the gathered standup notes, the launch is set for Friday.',
    )
    executed = []

    async def execute(name, tool_input, _registry, _configurable):
        executed.append((name, tool_input))
        return 'Standup note: launch is set for Friday.'

    _setup_shaped_env(
        monkeypatch, budget=Budget(turns=2, tool_calls=10, deadline_seconds=60.0), model=model, execute_fn=execute
    )

    before = _synthesis_count('turn_budget', 'synthesized')
    output: list[str] = []
    callback = agentic.AsyncStreamingCallback()
    result = await shaped_chat.run_shaped_chat_stream(
        'sys',
        [{'role': 'user', 'content': 'When is the launch?'}],
        _TOOL_SCHEMA,
        {'search_conversations_tool': object()},
        callback,
        output,
        agentic.AgentSafetyGuard(),
        {'user_id': 'u-budget', 'chat_session_id': 's-budget'},
    )

    assert result is None
    assert ''.join(output) == 'Based on the gathered standup notes, the launch is set for Friday.'
    assert _synthesis_count('turn_budget', 'synthesized') == before + 1
    assert len(executed) == 1
    # Synthesis bind must forbid further tool calls while preserving tools schema.
    assert len(model.bind_calls) == 2
    assert model.bind_calls[1]['tool_choice'] == 'none'
    assert model.bind_calls[1]['tools'] == _TOOL_SCHEMA
    # Synthesis history must include the gathered tool result and the budget synthesis instruction.
    synth_history = model.histories[-1]
    assert any(m.get('role') == 'tool' and 'launch is set for Friday' in m.get('content', '') for m in synth_history)
    assert synth_history[-1] == {'role': 'system', 'content': shaped_chat.BUDGET_SYNTHESIS_INSTRUCTION}


async def test_tool_budget_exhaustion_synthesizes_bounded_answer_without_failing(monkeypatch):
    model = _FakeModel(
        loop_turns=[_tool_call_chunk('c1', 'first'), _tool_call_chunk('c2', 'second')],
        synth_response='Here is what I found from the first search.',
    )

    async def execute(_name, _tool_input, _registry, _configurable):
        return 'First search result.'

    _setup_shaped_env(
        monkeypatch, budget=Budget(turns=5, tool_calls=1, deadline_seconds=60.0), model=model, execute_fn=execute
    )

    before = _synthesis_count('tool_budget', 'synthesized')
    output: list[str] = []
    callback = agentic.AsyncStreamingCallback()
    result = await shaped_chat.run_shaped_chat_stream(
        'sys',
        [{'role': 'user', 'content': 'Summarize everything.'}],
        _TOOL_SCHEMA,
        {'search_conversations_tool': object()},
        callback,
        output,
        agentic.AgentSafetyGuard(),
        {'user_id': 'u-tool-budget', 'chat_session_id': 's-tool-budget'},
    )

    assert result is None
    assert ''.join(output) == 'Here is what I found from the first search.'
    assert _synthesis_count('tool_budget', 'synthesized') == before + 1


async def test_turn_budget_synthesis_preserves_unverified_transcript_recall_guard(monkeypatch):
    model = _FakeModel(
        loop_turns=[_tool_call_chunk('c1', 'invoice'), _tool_call_chunk('c2', 'invoice')],
        synth_response='The invoice was definitely 999 dollars.',
    )

    async def execute(_name, _tool_input, _registry, configurable):
        begin_transcript_recall(configurable).found = False
        return 'No matching transcript excerpts.'

    _setup_shaped_env(
        monkeypatch, budget=Budget(turns=2, tool_calls=10, deadline_seconds=60.0), model=model, execute_fn=execute
    )

    output: list[str] = []
    callback = agentic.AsyncStreamingCallback()
    result = await shaped_chat.run_shaped_chat_stream(
        'sys',
        [{'role': 'user', 'content': 'What did the invoice say?'}],
        _TOOL_SCHEMA,
        {'search_conversations_tool': object()},
        callback,
        output,
        agentic.AgentSafetyGuard(),
        {'user_id': 'u-recall', 'chat_session_id': 's-recall'},
    )

    assert result is None
    assert ''.join(output) == UNVERIFIED_TRANSCRIPT_ANSWER


@pytest.mark.parametrize(('turns', 'tools', 'reason'), [(2, 10, 'turn_budget'), (5, 1, 'tool_budget')])
@pytest.mark.parametrize('synthesis_fails', [False, True])
async def test_pending_transcript_call_withholds_earlier_text_on_budget_stop(
    monkeypatch, turns, tools, reason, synthesis_fails
):
    quote = SimpleNamespace(content='Unverified invoice quote.', tool_call_chunks=[])
    final_transcript_call = SimpleNamespace(
        content='',
        tool_call_chunks=[
            {
                'index': 0,
                'id': 'c2',
                'name': 'search_conversations_tool',
                'args': '{"query":"invoice","transcript_query":"exact quote"}',
            }
        ],
    )
    model = _FakeModel(
        loop_turns=[_tool_call_chunk('c1', 'overview'), [quote, final_transcript_call]],
        synth_response='Unverified quote from summary only.',
        synth_error=RuntimeError('provider down') if synthesis_fails else None,
    )

    async def execute(_name, _tool_input, _registry, _configurable):
        # Turn 1 did NOT request transcript_query, so begin_transcript_recall was not called yet.
        return 'Summary without transcript excerpts.'

    _setup_shaped_env(
        monkeypatch,
        budget=Budget(turns=turns, tool_calls=tools, deadline_seconds=60.0),
        model=model,
        execute_fn=execute,
    )

    output: list[str] = []
    callback = agentic.AsyncStreamingCallback()
    result = await shaped_chat.run_shaped_chat_stream(
        'sys',
        [{'role': 'user', 'content': 'Quote the exact words from the invoice call.'}],
        _TOOL_SCHEMA,
        {'search_conversations_tool': object()},
        callback,
        output,
        agentic.AgentSafetyGuard(),
        {'user_id': 'u-unexec-recall', 'chat_session_id': 's-unexec-recall'},
    )

    assert result == (reason if synthesis_fails else None)
    expected = agentic.AGENT_EMPTY_ANSWER_MESSAGE if synthesis_fails else UNVERIFIED_TRANSCRIPT_ANSWER
    assert ''.join(output) == expected
    streamed = []
    while not callback.queue.empty():
        event = callback.queue.get_nowait()
        if isinstance(event, str) and event.startswith('data: '):
            streamed.append(event[6:])
    assert ''.join(streamed) == expected


async def test_turn_budget_synthesis_midstream_error_does_not_leak_partial_answer(monkeypatch):
    class _PartialCrashModel(_FakeModel):
        def bind(self, **kwargs):
            if kwargs.get('tool_choice') != 'none':
                return super().bind(**kwargs)

            class _Bound:
                async def astream(self, _history):
                    yield SimpleNamespace(content='Half-written ', tool_call_chunks=[])
                    raise RuntimeError('stream dropped mid-synthesis')

            return _Bound()

    model = _PartialCrashModel(loop_turns=[_tool_call_chunk('c1'), _tool_call_chunk('c2')])

    async def execute(_name, _tool_input, _registry, _configurable):
        return 'Evidence.'

    _setup_shaped_env(
        monkeypatch,
        budget=Budget(turns=2, tool_calls=10, deadline_seconds=60.0),
        model=model,
        execute_fn=execute,
    )

    output: list[str] = []
    callback = agentic.AsyncStreamingCallback()
    result = await shaped_chat.run_shaped_chat_stream(
        'sys',
        [{'role': 'user', 'content': 'Summarize'}],
        _TOOL_SCHEMA,
        {'search_conversations_tool': object()},
        callback,
        output,
        agentic.AgentSafetyGuard(),
        {'user_id': 'u-partial', 'chat_session_id': 's-partial'},
    )

    assert result == 'turn_budget'
    assert ''.join(output) == agentic.AGENT_EMPTY_ANSWER_MESSAGE


@pytest.mark.parametrize(
    ('synth_response', 'synth_error', 'expected_outcome'),
    [
        ('', None, 'empty'),
        (None, RuntimeError('provider down'), 'error'),
        (None, TimeoutError(), 'timeout'),
    ],
)
async def test_turn_budget_synthesis_failure_falls_back_to_turn_budget_reason(
    monkeypatch, synth_response, synth_error, expected_outcome
):
    model = _FakeModel(
        loop_turns=[_tool_call_chunk('c1'), _tool_call_chunk('c2')],
        synth_response=synth_response,
        synth_error=synth_error,
    )

    async def execute(_name, _tool_input, _registry, _configurable):
        return 'Some partial evidence.'

    _setup_shaped_env(
        monkeypatch, budget=Budget(turns=2, tool_calls=10, deadline_seconds=60.0), model=model, execute_fn=execute
    )

    before = _synthesis_count('turn_budget', expected_outcome)
    output: list[str] = []
    callback = agentic.AsyncStreamingCallback()
    result = await shaped_chat.run_shaped_chat_stream(
        'sys',
        [{'role': 'user', 'content': 'Help me find that.'}],
        _TOOL_SCHEMA,
        {'search_conversations_tool': object()},
        callback,
        output,
        agentic.AgentSafetyGuard(),
        {'user_id': 'u-fallback', 'chat_session_id': 's-fallback'},
    )

    assert result == 'turn_budget'
    assert _synthesis_count('turn_budget', expected_outcome) == before + 1
    assert ''.join(output) == agentic.AGENT_EMPTY_ANSWER_MESSAGE


async def test_shadow_mode_skips_budget_synthesis(monkeypatch):
    model = _FakeModel(
        loop_turns=[_tool_call_chunk('c1'), _tool_call_chunk('c2')],
        synth_response='Should not run in shadow',
    )

    async def execute(_name, _tool_input, _registry, _configurable):
        return 'Ignored'

    _setup_shaped_env(
        monkeypatch, budget=Budget(turns=2, tool_calls=10, deadline_seconds=60.0), model=model, execute_fn=execute
    )

    output: list[str] = []
    callback = agentic.AsyncStreamingCallback()
    result = await shaped_chat.run_shaped_chat_stream(
        'sys',
        [{'role': 'user', 'content': 'Shadow check'}],
        _TOOL_SCHEMA,
        {'search_conversations_tool': object()},
        callback,
        output,
        agentic.AgentSafetyGuard(),
        {'user_id': 'u-shadow', 'chat_session_id': 's-shadow'},
        shadow=True,
    )

    assert result == 'turn_budget'
    assert len(model.bind_calls) == 1


async def test_agentic_setup_failure_emits_explicit_setup_reason(monkeypatch):
    callback_data: dict = {}

    def exploding_tz(*_args, **_kwargs):
        raise ValueError('bad user context')

    monkeypatch.setattr(agentic, 'get_user_timezone', exploding_tz)

    chunks = [
        chunk
        async for chunk in agentic.execute_agentic_chat_stream(
            'u-setup-err',
            [],
            callback_data=callback_data,
        )
    ]

    assert chunks[-1] is None
    assert callback_data['error'] == 'setup_ValueError'
    assert chat_response_failure_reason(callback_data['error']) is ChatResponseFailureReason.SETUP_FAILURE
    assert exception_class_name(callback_data['error']) == 'ValueError'
