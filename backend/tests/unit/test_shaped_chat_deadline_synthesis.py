"""A shaped chat turn that runs out of time answers from what its tools already returned.

Every test drives the public stream with a fake model and a loop clock that only the stubs move, so
the production deadlines apply unchanged and nothing waits for real.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from utils.messaging import context as context_module
from utils.retrieval import agentic, shaped_chat

_TOOL = 'search_conversations_tool'
_TOOL_SCHEMA = [
    {
        'type': 'function',
        'function': {'name': _TOOL, 'description': 'Search', 'parameters': {'type': 'object', 'properties': {}}},
    }
]
_EVIDENCE = 'Standup note: launch is set for Friday.'
_ANSWER = 'The launch is set for Friday. I ran out of time before checking everything.'
_NEAR_DEADLINE = agentic.AGENT_STREAM_MAX_DURATION_SECONDS - shaped_chat.TURN_BUDGET_SYNTHESIS_TIMEOUT_SECONDS


class _Clock:
    """The running loop's clock, moved forward by the stubs."""

    def __init__(self, monkeypatch):
        loop = asyncio.get_running_loop()
        real_time = loop.time
        self.offset = 0.0
        monkeypatch.setattr(loop, 'time', lambda: real_time() + self.offset)
        self.now = loop.time
        self.started_at = loop.time()

    @property
    def elapsed(self) -> float:
        return self.now() - self.started_at

    async def advance(self, seconds: float):
        """Let the stream deliver what is queued, move the clock, then let due deadlines fire."""
        await _settle()
        self.offset += seconds
        await _settle()

    async def stall(self):
        """A call that never returns: time reaches the final answer's reserve, then the total deadline."""
        await self.advance(_NEAR_DEADLINE)
        await self.advance(shaped_chat.TURN_BUDGET_SYNTHESIS_TIMEOUT_SECONDS)
        await asyncio.Event().wait()


async def _settle():
    for _ in range(20):
        await asyncio.sleep(0)


def _text(content: str):
    return SimpleNamespace(content=content, tool_call_chunks=[])


def _tool_call(call_id: str, query: str):
    return SimpleNamespace(
        content='',
        tool_call_chunks=[{'index': 0, 'id': call_id, 'name': _TOOL, 'args': f'{{"query":"{query}"}}'}],
    )


class _Model:
    """Each loop turn and the final answer is a list of chunks to yield and awaitables to run."""

    def __init__(self, *turns, final=()):
        self.turns = list(turns)
        self.final = final
        self.final_requests: list[list] = []
        self.cancelled = 0

    def bind(self, **kwargs):
        is_final = kwargs.get('tool_choice') == 'none'
        parent = self

        class _Bound:
            async def astream(self, history):
                if is_final:
                    parent.final_requests.append(list(history))
                    # A provider never answers in the same loop tick as the request.
                    await _settle()
                try:
                    for step in parent.final if is_final else parent.turns.pop(0):
                        if callable(step):
                            await step()
                        else:
                            yield step
                except asyncio.CancelledError:
                    parent.cancelled += 1
                    raise

        return _Bound()


async def _run(monkeypatch, model, execute_tool):
    """Collect the chunks the router receives, with the shaped runner behind the real supervisor."""
    monkeypatch.setattr(agentic, 'get_user_timezone', lambda _uid: 'UTC')
    monkeypatch.setattr(agentic, '_get_agentic_qa_prompt', lambda *_a, **_k: 'SYSTEM')
    monkeypatch.setattr(agentic, 'load_app_tools', lambda _uid: [])
    monkeypatch.setattr(agentic, 'get_current_datetime_block', lambda _uid, tz=None, location=None: '')
    monkeypatch.setattr(agentic, '_convert_tools', lambda _core, _app: (_TOOL_SCHEMA, {_TOOL: object()}))
    monkeypatch.setattr(
        agentic, '_messages_to_anthropic', lambda _messages: [{'role': 'user', 'content': 'When is the launch?'}]
    )
    monkeypatch.setattr(agentic, '_run_openai_agent_stream', shaped_chat.run_shaped_chat_stream)
    monkeypatch.setattr(agentic, 'get_llm', lambda *_a, **_k: model)
    monkeypatch.setattr(agentic, '_execute_tool', execute_tool)
    monkeypatch.setattr(agentic, 'gpt56_explicit_cache_enabled', lambda: False)
    monkeypatch.setattr(context_module, 'take_prepared', AsyncMock(return_value={'summary': '', 'digest': ''}))
    monkeypatch.setattr(context_module, 'schedule_refresh', lambda *_a, **_k: None)
    callback_data: dict = {}
    chunks = [
        chunk async for chunk in agentic.execute_agentic_chat_stream('uid-deadline', [], callback_data=callback_data)
    ]
    return chunks, callback_data


def _answers(chunks) -> list[str]:
    return [chunk[len('data: ') :] for chunk in chunks if chunk and chunk.startswith('data: ')]


def _synthesis_count(outcome: str) -> float:
    return shaped_chat.SHAPED_CHAT_BUDGET_SYNTHESIS_TOTAL.labels(reason='deadline', outcome=outcome)._value.get()


def _assert_timeout_error(chunks, callback_data):
    assert _answers(chunks) == []
    assert [chunk for chunk in chunks if chunk and chunk.startswith('error: ')] == [
        f'error: {agentic.AGENT_STREAM_TIMEOUT_MESSAGE}'
    ]
    assert chunks.count(None) == 1 and chunks[-1] is None
    assert callback_data['answer'] == agentic.AGENT_STREAM_TIMEOUT_MESSAGE
    assert callback_data['error'] == 'idle_timeout'


@pytest.mark.parametrize('stalls_in', ['tool', 'model'])
async def test_answers_once_from_gathered_results_before_the_deadline(monkeypatch, stalls_in):
    clock = _Clock(monkeypatch)
    cancelled_tools = []

    async def execute_tool(_name, tool_input, _registry, _configurable):
        if tool_input['query'] == 'first':
            return _EVIDENCE
        try:
            await clock.stall()
        except asyncio.CancelledError:
            cancelled_tools.append(tool_input['query'])
            raise

    model = _Model(
        [_tool_call('c1', 'first')],
        [_tool_call('c2', 'second')] if stalls_in == 'tool' else [clock.stall],
        final=[_text(_ANSWER)],
    )
    before = _synthesis_count('synthesized')

    chunks, callback_data = await _run(monkeypatch, model, execute_tool)

    assert _answers(chunks) == [_ANSWER]
    assert chunks.count(None) == 1 and chunks[-1] is None
    assert not any(chunk and chunk.startswith('error: ') for chunk in chunks)
    assert callback_data['answer'] == _ANSWER
    assert 'error' not in callback_data
    assert clock.elapsed < agentic.AGENT_STREAM_MAX_DURATION_SECONDS
    assert (cancelled_tools, model.cancelled) == ((['second'], 0) if stalls_in == 'tool' else ([], 1))
    assert _synthesis_count('synthesized') == before + 1

    [request] = model.final_requests
    assert [row['content'] for row in request if row.get('role') == 'tool'] == [_EVIDENCE]
    assert request[-1] == {'role': 'system', 'content': shaped_chat.DEADLINE_SYNTHESIS_INSTRUCTION}


async def test_a_turn_with_nothing_gathered_keeps_its_whole_budget_and_then_reports_the_timeout(monkeypatch):
    clock = _Clock(monkeypatch)
    stopped_at = []

    async def execute_tool(*_args):
        try:
            await clock.stall()
        except asyncio.CancelledError:
            stopped_at.append(clock.elapsed)
            raise

    model = _Model([_tool_call('c1', 'first')], final=[_text('Made up.')])

    chunks, callback_data = await _run(monkeypatch, model, execute_tool)

    _assert_timeout_error(chunks, callback_data)
    assert model.final_requests == []
    assert stopped_at[0] >= agentic.AGENT_STREAM_MAX_DURATION_SECONDS


async def test_failed_tool_calls_do_not_count_as_gathered_results(monkeypatch):
    clock = _Clock(monkeypatch)

    async def execute_tool(*_args):
        raise RuntimeError('search is down')

    model = _Model([_tool_call('c1', 'first')], [clock.stall], final=[_text('Made up.')])

    chunks, callback_data = await _run(monkeypatch, model, execute_tool)

    _assert_timeout_error(chunks, callback_data)
    assert model.final_requests == []


async def test_text_already_shown_is_kept_as_it_is_today(monkeypatch):
    clock = _Clock(monkeypatch)

    async def execute_tool(_name, tool_input, _registry, _configurable):
        if tool_input['query'] == 'first':
            return _EVIDENCE
        await clock.stall()

    model = _Model(
        [_tool_call('c1', 'first')],
        [_text('The launch is on Friday.'), _tool_call('c2', 'second')],
        final=[_text('A second answer.')],
    )

    chunks, callback_data = await _run(monkeypatch, model, execute_tool)

    assert _answers(chunks) == ['The launch is on Friday.']
    assert chunks.count(None) == 1 and chunks[-1] is None
    assert callback_data['answer'] == 'The launch is on Friday.'
    assert callback_data['error'] == 'idle_timeout'
    assert model.final_requests == []


@pytest.mark.parametrize('outcome', ['timeout', 'error', 'empty'])
async def test_a_final_answer_that_fails_reports_the_timeout_inside_the_total_deadline(monkeypatch, outcome):
    clock = _Clock(monkeypatch)

    async def execute_tool(*_args):
        return _EVIDENCE

    async def stall_again():
        # Past the final answer's own limit, still inside the total one.
        for seconds in (agentic.AGENT_STREAM_PROGRESS_HEARTBEAT_SECONDS, 4.5):
            await clock.advance(seconds)
        await asyncio.Event().wait()

    async def fail():
        raise RuntimeError('provider down')

    final = {'timeout': [_text('Half an ans'), stall_again], 'error': [_text('Half an ans'), fail], 'empty': []}
    model = _Model([_tool_call('c1', 'first')], [clock.stall], final=final[outcome])
    before = _synthesis_count(outcome)

    chunks, callback_data = await _run(monkeypatch, model, execute_tool)

    _assert_timeout_error(chunks, callback_data)
    assert len(model.final_requests) == 1
    assert _synthesis_count(outcome) == before + 1
    assert clock.elapsed < agentic.AGENT_STREAM_MAX_DURATION_SECONDS


async def test_a_turn_that_finishes_in_time_is_unchanged(monkeypatch):
    async def execute_tool(*_args):
        return _EVIDENCE

    model = _Model([_tool_call('c1', 'first')], [_text('Friday.')], final=[_text('A second answer.')])

    chunks, callback_data = await _run(monkeypatch, model, execute_tool)

    assert _answers(chunks) == ['Friday.']
    assert callback_data['answer'] == 'Friday.'
    assert 'error' not in callback_data
    assert model.final_requests == []
