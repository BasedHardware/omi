"""A literal transcript miss must not discard other evidence, and must never let a guess through.

Drives the voice runner (``_run_openai_agent_stream``) and the typed runner (``_run_shaped_chat_stream``)
over the same scripted model, so both keep one policy.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from utils.messaging import context as context_module
from utils.retrieval import agentic, chat_mount, transcript_recall
from utils.retrieval.transcript_recall import TRANSCRIPT_RECALL_MISS_TOTAL, UNVERIFIED_TRANSCRIPT_ANSWER
from utils.retrieval.transcript_recall import begin_transcript_recall
from utils.retrieval.turn_refs import register_record_ref

SPANISH_QUESTION = '¿Cuánto acepté pagar por el sofá?'
SPANISH_NOT_FOUND = 'No encontré eso en lo que he buscado hasta ahora.'
GUESS = 'You agreed to pay 999 dollars.'
OUTCOMES = ('answered_other_evidence', 'honest_not_found', 'unknown_source', 'blanked_line', 'fixed_sentence')
SCHEMAS = [
    {'type': 'function', 'function': {'name': name, 'description': name, 'parameters': {'type': 'object'}}}
    for name in ('search_conversations_tool', 'search_memories_tool')
]


def _call(name, args):
    return SimpleNamespace(
        content='', tool_call_chunks=[{'index': 0, 'id': name, 'name': name, 'args': json.dumps(args)}]
    )


LITERAL = _call('search_conversations_tool', {'query': 'sofa', 'transcript_query': 'sofa'})
SEARCH = _call('search_conversations_tool', {'query': 'sofa'})
MEMORY = _call('search_memories_tool', {'query': 'sofa'})


class ScriptedModel:
    """Plays ``turns`` to the agent loop and ``reply`` to the tool-free not-found call."""

    model_name = 'synthetic-model'

    def __init__(self, turns, reply, delay):
        self.turns, self.reply, self.delay, self.not_found_requests = list(turns), reply, delay, []

    def bind(self, **kwargs):
        parent = self

        class Bound:
            async def astream(self, history):
                if 'tools' in kwargs:
                    yield parent.turns.pop(0)
                    return
                parent.not_found_requests.append(history)
                await asyncio.sleep(parent.delay)
                if isinstance(parent.reply, Exception):
                    raise parent.reply
                yield SimpleNamespace(content=parent.reply, tool_call_chunks=[])

        return Bound()


async def _execute(name, tool_input, _registry, configurable):
    if tool_input.get('transcript_query'):
        begin_transcript_recall(configurable)
        return 'No matching transcript excerpts on this page.'
    if name == 'search_memories_tool':
        register_record_ref(configurable, 'memories', 'm1')
    else:
        configurable['conversations_collected'].append({'id': 'c1'})
        register_record_ref(configurable, 'conversations', 'c1')
    return 'Agreed to pay 420 dollars for the sofa.'


@pytest.fixture(params=['voice', 'typed'])
def ask(request, monkeypatch):
    monkeypatch.setattr(agentic, '_execute_tool', _execute)
    monkeypatch.setattr(transcript_recall, 'removed_text_risk', lambda uid, ids: None)
    monkeypatch.setattr(agentic, 'gpt56_explicit_cache_enabled', lambda: False)
    monkeypatch.setattr(context_module, 'take_prepared', AsyncMock(return_value={'summary': '', 'digest': ''}))
    monkeypatch.setattr(context_module, 'schedule_refresh', lambda *a, **k: None)

    async def run(turns, *, question='How much did I agree to pay for the sofa?', reply='', delay=0, attached=None):
        model = ScriptedModel(turns, reply, delay)
        monkeypatch.setattr(agentic, 'get_llm', lambda *a, **k: model)
        configurable = chat_mount.chat_turn_configurable(
            'u',
            'UTC',
            [
                SimpleNamespace(id='1', sender='human', text='Earlier question'),
                SimpleNamespace(id='2', sender='ai', text='It was 555 dollars.'),
                SimpleNamespace(id='3', sender='human', text=question),
            ],
            None,
            None,
            thread_id='t',
            conversations_collected=[],
            evidence_references=[],
            safety_guard=None,
            client_kind=None,
            tools=[],
        )
        if attached:
            configurable['chat_scope'] = {'conversation_id': attached}
            chat_mount.initialize_turn_refs(configurable)
        runner = agentic._run_openai_agent_stream if request.param == 'voice' else agentic._run_shaped_chat_stream
        callback, persisted = agentic.AsyncStreamingCallback(), []
        before = {o: TRANSCRIPT_RECALL_MISS_TOTAL.labels(outcome=o)._value.get() for o in OUTCOMES}
        await runner(
            'SYSTEM',
            [{'role': 'user', 'content': question}],
            SCHEMAS,
            {'search_conversations_tool': object(), 'search_memories_tool': object()},
            callback,
            persisted,
            agentic.AgentSafetyGuard(),
            configurable,
        )
        streamed = []
        while not callback.queue.empty():
            event = callback.queue.get_nowait()
            if isinstance(event, str) and event.startswith('data: '):
                streamed.append(event[6:])
        answer = ''.join(persisted)
        assert ''.join(streamed) == answer
        counted = {o: TRANSCRIPT_RECALL_MISS_TOTAL.labels(outcome=o)._value.get() - before[o] for o in OUTCOMES}
        return answer, {o: n for o, n in counted.items() if n}, model

    return run


ANSWER = 'You agreed to pay 420 dollars.'


@pytest.mark.parametrize('turns', [[SEARCH, LITERAL], [LITERAL, SEARCH], [MEMORY, LITERAL], [LITERAL, MEMORY]])
async def test_other_evidence_this_turn_keeps_the_models_answer(ask, turns):
    answer, counted, model = await ask([*turns, SimpleNamespace(content=ANSWER, tool_call_chunks=[])])
    assert answer == ANSWER
    assert counted == {'answered_other_evidence': 1}
    assert model.not_found_requests == []


@pytest.mark.parametrize('attached', [None, 'attached-conversation'])
async def test_nothing_found_says_so_in_the_users_language_without_the_guess(ask, attached):
    answer, counted, model = await ask(
        [LITERAL, SimpleNamespace(content=GUESS, tool_call_chunks=[])],
        question=SPANISH_QUESTION,
        reply=SPANISH_NOT_FOUND,
        attached=attached,
    )
    assert answer == SPANISH_NOT_FOUND
    assert counted == {'honest_not_found': 1}
    # Only the question reaches this call: no earlier turns, tool results or withheld guess.
    (request,) = model.not_found_requests
    assert [m['role'] for m in request] == ['system', 'user']
    assert request[1]['content'] == SPANISH_QUESTION


@pytest.mark.parametrize('reply', [RuntimeError('provider down'), '', '  ', 'It was 999 dollars.', 'x' * 301])
async def test_failed_or_invented_not_found_reply_falls_back_to_the_fixed_sentence(ask, reply):
    answer, counted, _ = await ask([LITERAL, SimpleNamespace(content=GUESS, tool_call_chunks=[])], reply=reply)
    assert answer == UNVERIFIED_TRANSCRIPT_ANSWER
    assert counted == {'fixed_sentence': 1}


async def test_not_found_reply_may_repeat_a_number_from_the_question(ask):
    reply = "I couldn't find what you agreed for the 2024 sofa in what I searched so far."
    answer, counted, _ = await ask(
        [LITERAL, SimpleNamespace(content=GUESS, tool_call_chunks=[])],
        question='How much did I agree to pay for the 2024 sofa?',
        reply=reply,
    )
    assert answer == reply
    assert counted == {'honest_not_found': 1}


async def test_slow_not_found_reply_times_out_to_the_fixed_sentence(ask, monkeypatch):
    monkeypatch.setattr(transcript_recall, 'NOT_FOUND_TIMEOUT_SECONDS', 0.5)
    answer, counted, _ = await ask(
        [LITERAL, SimpleNamespace(content=GUESS, tool_call_chunks=[])], reply=SPANISH_NOT_FOUND, delay=3600
    )
    assert answer == UNVERIFIED_TRANSCRIPT_ANSWER
    assert counted == {'fixed_sentence': 1}


async def test_turn_without_a_literal_search_is_not_counted(ask):
    answer, counted, _ = await ask([SEARCH, SimpleNamespace(content=ANSWER, tool_call_chunks=[])])
    assert answer == ANSWER
    assert counted == {}


@pytest.mark.parametrize(
    'check, outcome',
    [('blanked_line', 'blanked_line'), ('unknown_source', 'unknown_source'), (OSError('down'), 'unknown_source')],
)
async def test_answer_that_may_carry_removed_text_is_withheld(ask, monkeypatch, check, outcome):
    checked = []

    def risk(uid, ids):
        checked.append((uid, ids))
        if isinstance(check, Exception):
            raise check
        return check

    monkeypatch.setattr(transcript_recall, 'removed_text_risk', risk)
    answer, counted, _ = await ask(
        [LITERAL, SEARCH, SimpleNamespace(content=ANSWER, tool_call_chunks=[])], reply=SPANISH_NOT_FOUND
    )
    assert answer == SPANISH_NOT_FOUND
    assert counted == {outcome: 1}
    assert checked == [('u', {'c1'})]


async def test_no_source_check_without_a_literal_miss(ask, monkeypatch):
    monkeypatch.setattr(transcript_recall, 'removed_text_risk', lambda uid, ids: pytest.fail('extra read'))
    assert (await ask([SEARCH, SimpleNamespace(content=ANSWER, tool_call_chunks=[])]))[0] == ANSWER
    not_found = SimpleNamespace(content=GUESS, tool_call_chunks=[])
    assert (await ask([LITERAL, not_found], reply=SPANISH_NOT_FOUND))[0] == SPANISH_NOT_FOUND


async def test_knowledge_graph_facts_do_not_say_which_conversation_they_came_from(monkeypatch):
    from utils.retrieval.tools import graph_tools
    from utils.retrieval.turn_refs import initialize_turn_refs

    result = SimpleNamespace(triples=['sofa -> cost'])
    monkeypatch.setattr(graph_tools, 'traverse_knowledge_graph', lambda *a, **k: result)
    monkeypatch.setattr(graph_tools, 'format_traversal_result', lambda _result: 'Sofa cost 420 dollars.')
    configurable = {'user_id': 'u', 'conversations_collected': [{'id': 'c1'}]}
    initialize_turn_refs(configurable)
    begin_transcript_recall(configurable)
    assert not await transcript_recall.transcript_recall_unverified(configurable)
    await graph_tools.traverse_knowledge_graph_tool.ainvoke({'entity': 'sofa'}, config={'configurable': configurable})
    assert await transcript_recall.transcript_recall_unverified(configurable)
