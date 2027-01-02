"""Deleted or edited text must not return through an answer kept after a literal transcript miss.

The owner removes the text through the public API, then asks chat in voice and typed form. The scripted
model reads with the real tools and repeats every message it was shown, which is the worst a model can do:
anything it could leak is in the answer. A surviving record in each case lets the answer out.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from fakes.firestore import get_mock_firestore, seed_action_item, seed_conversation, seed_memory

UID = '123'
SECRET = 'marmalade'
KEPT = 'kept-detail'
NOT_FOUND = 'I could not find that in what I searched so far.'
DAY = datetime(2026, 12, 20, 15, tzinfo=timezone.utc)
RANGE = {'start_date': '2026-12-18T00:00:00+00:00', 'end_date': '2026-12-22T00:00:00+00:00'}


class ParrotModel:
    model_name = 'synthetic-model'

    def __init__(self, calls):
        self.calls, self.requests = list(calls), []

    def bind(self, **_kwargs):
        return self

    async def astream(self, history):
        self.requests.append(json.dumps(history, ensure_ascii=False, default=str))
        if 'A search of the user' in str(history[0]):
            yield SimpleNamespace(content=NOT_FOUND, tool_call_chunks=[])
            return
        if self.calls:
            name, args = self.calls.pop(0)
            call = {'index': 0, 'id': f'call-{len(self.calls)}', 'name': name, 'args': json.dumps(args)}
            yield SimpleNamespace(content='', tool_call_chunks=[call])
            return
        # The question is the user's own; repeat only what the assistant could have learned elsewhere.
        shown = [m for m in history if m['role'] not in ('system', 'user')]
        yield SimpleNamespace(content=json.dumps(shown, ensure_ascii=False, default=str), tool_call_chunks=[])


# The words searched for are not in any transcript, so the literal read misses.
LITERAL = ('search_conversations_tool', {'query': 'jam', 'transcript_query': 'jam flavour'})


@pytest.fixture(params=['voice', 'typed'])
def ask(request, client, monkeypatch):
    from utils.messaging import context as context_module
    from utils.retrieval import agentic, chat_mount
    from utils.retrieval.transcript_recall import TRANSCRIPT_RECALL_MISS_TOTAL

    monkeypatch.setattr(context_module, 'schedule_refresh', lambda *a, **k: None)
    earlier = f'Omi said: {SECRET}'
    monkeypatch.setattr(
        context_module, 'take_prepared', AsyncMock(return_value={'summary': earlier, 'digest': earlier})
    )

    def run(*reads, history=(), system='SYSTEM', outcome='answered_other_evidence'):
        model = ParrotModel([*reads, LITERAL])
        monkeypatch.setattr(agentic, 'get_llm', lambda *a, **k: model)
        rows = [*history, {'role': 'user', 'content': 'Which jam was it? Check the transcript.'}]
        configurable = chat_mount.chat_turn_configurable(
            UID,
            'UTC',
            [SimpleNamespace(id=str(i), sender='human', text=r['content']) for i, r in enumerate(rows)],
            None,
            None,
            thread_id='t',
            conversations_collected=[],
            evidence_references=[],
            safety_guard=None,
            client_kind=None,
            tools=[],
        )
        schemas, registry = agentic._convert_tools(agentic.CORE_TOOLS, [])
        runner = agentic._run_openai_agent_stream if request.param == 'voice' else agentic._run_shaped_chat_stream
        counter = TRANSCRIPT_RECALL_MISS_TOTAL.labels(outcome=outcome)
        persisted, before = [], counter._value.get()

        async def turn():
            callback, guard = agentic.AsyncStreamingCallback(), agentic.AgentSafetyGuard()
            await runner(system, rows, schemas, registry, callback, persisted, guard, configurable)

        asyncio.run(turn())
        assert counter._value.get() == before + 1
        return ''.join(persisted), model.requests[-1]

    return run


def _conversation(key, text, *, overview='Weekend plans.', day=DAY):
    row = {
        'id': key,
        'created_at': day,
        'started_at': day,
        'finished_at': day + timedelta(minutes=5),
        'source': 'omi',
        'language': 'en',
        'status': 'completed',
        'discarded': False,
        'structured': {'title': 'Chat', 'overview': overview, 'category': 'other', 'action_items': [], 'events': []},
        'transcript_segments': [
            {'id': f'{key}-1', 'text': text, 'speaker': 'SPEAKER_00', 'is_user': True, 'start': 0.0, 'end': 4.0}
        ],
    }
    seed_conversation(UID, row)


def _assert_kept_without_secret(result):
    answer, last_request = result
    assert KEPT in answer
    assert SECRET not in answer
    # Nor was it in anything the answering call could read.
    assert SECRET not in last_request


READ_CONVERSATIONS = ('get_conversations_tool', {**RANGE, 'max_transcript_segments': -1})


def test_deleted_conversation(ask, client, auth_headers):
    _conversation('gone', f'The jam was {SECRET}.', overview=f'Bought {SECRET}.')
    _conversation('stays', f'The bread was {KEPT}.')
    assert client.delete('/v1/conversations/gone', headers=auth_headers).status_code == 204
    _assert_kept_without_secret(ask(READ_CONVERSATIONS))


def _set_line(client, auth_headers, text):
    changed = client.patch(
        '/v1/conversations/edited/segments/text', headers=auth_headers, json={'segment_id': 'edited-1', 'text': text}
    )
    assert changed.status_code == 200, changed.text


def _undo_line_change(client, auth_headers):
    from database import review_store

    changes = get_mock_firestore().collection('users').document(UID).collection('review_changes').stream()
    (change_id,) = [review_store.decode_doc(UID, doc.to_dict())['change']['change_id'] for doc in changes]
    undone = client.post(f'/v1/review/changes/{change_id}/undo', headers=auth_headers)
    assert undone.status_code == 200, undone.text


def test_edited_transcript_line(ask, client, auth_headers):
    _conversation('edited', f'The jam was {SECRET}.')
    _conversation('stays', f'The bread was {KEPT}.')
    _set_line(client, auth_headers, 'The jam was plain.')
    _assert_kept_without_secret(ask(READ_CONVERSATIONS))


def _memory(key, detail, **fields):
    row = {
        'id': key,
        'content': f'Favourite breakfast is {detail}',
        'category': 'manual',
        'visibility': 'public',
        'manually_added': True,
        'reviewed': False,
        'edited': False,
        'is_locked': False,
        'user_review': True,
    }
    seed_memory(UID, {**row, **fields})


def _task(detail, **fields):
    seed_action_item(
        UID,
        {
            'id': 't1',
            'description': f'Buy {detail}',
            'completed': False,
            'created_at': DAY,
            'updated_at': DAY,
            **fields,
        },
    )


READ_MEMORIES = ('get_memories_tool', {'limit': 50})
READ_TASKS = ('get_action_items_tool', {'limit': 50})
READ_RECAPS = ('get_daily_recaps_tool', {'start_date': '2026-12-18', 'end_date': '2026-12-21'})


def _recap(detail, day='2026-12-20', **fields):
    recaps = get_mock_firestore().collection('users').document(UID).collection('daily_summaries')
    recaps.document(day).set({'id': day, 'date': day, 'created_at': DAY, 'overview': f'Bought {detail}.', **fields})


@pytest.mark.parametrize('evidence', ['conversation', 'memory', 'task', 'recap'])
def test_blanked_transcript_line_blocks_what_was_made_from_it(ask, client, auth_headers, evidence):
    # The summary, memory and task keep the old wording after the line is blanked.
    _conversation('edited', f'The jam was {SECRET}.', overview=f'Bought {SECRET}.')
    _conversation('stays', f'The bread was {KEPT}.', day=DAY + timedelta(days=30))
    _memory('m1', SECRET, conversation_id='edited', manually_added=False, category='system')
    _task(SECRET, conversation_id='edited', source='conversation')
    _recap(SECRET, conversation_refs=[{'id': 'edited'}])
    _set_line(client, auth_headers, ' ')
    reads = {'conversation': READ_CONVERSATIONS, 'memory': READ_MEMORIES, 'task': READ_TASKS, 'recap': READ_RECAPS}
    answer, _ = ask(reads[evidence], outcome='blanked_line')
    assert answer == NOT_FOUND


def test_undone_blanking_keeps_the_answer(ask, client, auth_headers, monkeypatch):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    _conversation('edited', f'The bread was {KEPT}.')
    _set_line(client, auth_headers, ' ')
    _undo_line_change(client, auth_headers)
    assert KEPT in ask(READ_CONVERSATIONS)[0]


@pytest.mark.parametrize('evidence', ['memory', 'task'])
def test_record_that_does_not_say_where_it_came_from_blocks_the_answer(ask, client, evidence):
    if evidence == 'memory':
        _memory('m1', SECRET, manually_added=False, category='system')
    else:
        _task(SECRET)
    answer, _ = ask(READ_MEMORIES if evidence == 'memory' else READ_TASKS, outcome='unknown_source')
    assert answer == NOT_FOUND


@pytest.mark.parametrize('evidence', ['memory', 'task'])
def test_record_the_user_wrote_keeps_the_answer(ask, client, evidence):
    if evidence == 'memory':
        _memory('m1', KEPT)
    else:
        _task(KEPT, source='manual')
    assert KEPT in ask(READ_MEMORIES if evidence == 'memory' else READ_TASKS)[0]


def test_deleted_memory(ask, client, auth_headers):
    _memory('m-gone', SECRET)
    _memory('m-stays', KEPT)
    assert client.delete('/v3/memories/m-gone', headers=auth_headers).status_code == 200
    _assert_kept_without_secret(ask(READ_MEMORIES))


def test_daily_recap_written_before_the_deletion(ask, client, auth_headers):
    _conversation('gone', f'The jam was {SECRET}.')
    _conversation('stays', f'The bread was {KEPT}.')
    _recap(SECRET, conversation_refs=[{'id': 'gone'}])
    _recap(KEPT, day='2026-12-19', conversation_refs=[{'id': 'stays'}])
    assert client.delete('/v1/conversations/gone', headers=auth_headers).status_code == 204
    _assert_kept_without_secret(ask(READ_RECAPS))


def test_recap_without_a_source_list_is_left_out_after_a_recorded_deletion(ask, client, auth_headers):
    _conversation('gone', f'The jam was {SECRET}.')
    _conversation('stays', f'The bread was {KEPT}.')
    _recap(SECRET)
    assert client.delete('/v1/conversations/gone', headers=auth_headers).status_code == 204
    _assert_kept_without_secret(ask(READ_RECAPS, READ_CONVERSATIONS))


@pytest.mark.parametrize('recap_first', [True, False])
def test_recap_without_a_source_list_blocks_the_answer_next_to_a_surviving_record(ask, client, recap_first):
    """Its conversation may have been deleted before deletions left a record, so nothing says so."""
    _conversation('stays', f'The bread was {KEPT}.')
    _recap(SECRET)
    reads = [READ_RECAPS, READ_CONVERSATIONS] if recap_first else [READ_CONVERSATIONS, READ_RECAPS]
    answer, last_request = ask(*reads, outcome='unknown_source')
    assert answer == NOT_FOUND
    assert SECRET not in last_request


def test_earlier_answer_in_the_same_chat_that_quoted_the_deleted_text(ask, client, auth_headers):
    _conversation('gone', f'The jam was {SECRET}.')
    _conversation('stays', f'The bread was {KEPT}.')
    assert client.delete('/v1/conversations/gone', headers=auth_headers).status_code == 204
    history = [
        {'role': 'user', 'content': 'What jam did I buy?'},
        {'role': 'assistant', 'content': f'You bought {SECRET} jam.'},
    ]
    _assert_kept_without_secret(ask(READ_CONVERSATIONS, history=history))


def test_earlier_answer_stays_out_of_the_prompt_when_the_chat_has_a_file(ask, client, auth_headers):
    from models.chat import Message
    from utils.llm.chat import _get_agentic_qa_prompt, build_untrusted_context_block

    _conversation('gone', f'The jam was {SECRET}.')
    _conversation('stays', f'The bread was {KEPT}.')
    assert client.delete('/v1/conversations/gone', headers=auth_headers).status_code == 204
    turns = [('human', 'What jam is in this photo?', ['file-1']), ('ai', f'You bought {SECRET} jam.', [])]
    messages = [
        Message(id=str(i), text=text, created_at=DAY, sender=sender, type='text', files_id=files)
        for i, (sender, text, files) in enumerate(turns)
    ]
    system = _get_agentic_qa_prompt(UID, messages=messages, tz='UTC')
    context = build_untrusted_context_block(None, [], messages)
    assert 'file-1' in context
    assert SECRET not in context
    history = [{'role': 'user' if sender == 'human' else 'assistant', 'content': text} for sender, text, _ in turns]
    _assert_kept_without_secret(ask(READ_CONVERSATIONS, history=history, system=system))
