"""How many tool calls, and how much reading, an AI needs to answer ten everyday questions.

The real hosted tools run on an invented person (``mcp_ten_questions_corpus``); only the storage and
search-index edges are faked. No Omi service is contacted. From ``backend/``::

    python -m testing.evals.mcp_ten_questions --tools                    # size of the tool list
    python -m testing.evals.mcp_ten_questions --run --model haiku        # needs a signed-in `claude` CLI

``--run`` starts a fresh ``claude -p`` for each question with nothing but these tools (``--serve`` is the
stdio server it starts), so the model picks the calls itself. An answer counts as right when it names
every expected detail and none of the outdated ones. Counts vary between runs: use ``--repeat``.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Sequence
from unittest.mock import patch

os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from testing.evals import mcp_ten_questions_corpus as corpus
from testing.evals.mcp_chat_search_eval import CONVERSATION_COLLECTION, MEMORY_COLLECTION
from testing.evals.typesense_sim import SimulatedTypesense

UID = 'eval-owner'
BACKEND = Path(__file__).resolve().parents[2]


def _today() -> datetime:
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def _at(days_ago: int, hour: int = 12) -> datetime:
    return _today() - timedelta(days=days_ago) + timedelta(hours=hour)


def _people() -> List[Dict[str, Any]]:
    return [{'id': pid, 'name': name, 'created_at': _at(200)} for pid, name in corpus.PEOPLE.items()]


def _conversation(talk: corpus.Talk) -> Dict[str, Any]:
    start = _at(talk.days_ago, talk.hour)
    ids = {name: pid for pid, name in corpus.PEOPLE.items()}
    speakers = {name: i for i, name in enumerate(dict.fromkeys(name for name, _ in corpus.padded(talk)))}
    return {
        'id': talk.id,
        'status': 'completed',
        'discarded': False,
        'kind': 'conversation',
        'language': 'en',
        'created_at': start,
        'started_at': start,
        'finished_at': start + timedelta(minutes=talk.minutes),
        'updated_at': start + timedelta(minutes=talk.minutes + 1),
        'structured': {
            'title': talk.title,
            'overview': talk.overview,
            'category': talk.category,
            'emoji': '🏺',
        },
        'transcript_segments': [
            {
                'id': f'{talk.id}-{i}',
                'text': text,
                'speaker': f'SPEAKER_{speakers[name]:02d}',
                'speaker_id': speakers[name],
                'is_user': name == 'You',
                'start': i * 6.0,
                'end': i * 6.0 + 5,
                **({'person_id': ids[name], 'speaker_name': name} if name in ids else {}),
            }
            for i, (name, text) in enumerate(corpus.padded(talk))
        ],
    }


def _memory_item(fact: corpus.Fact) -> Any:
    from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
    from models.product_memory import MemoryItem, MemoryItemStatus, MemoryLayer, ProcessingState

    return MemoryItem(
        memory_id=fact.id,
        uid=UID,
        version=1,
        tier=MemoryLayer.long_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content=fact.content,
        evidence=[
            MemoryEvidence(
                evidence_id=f'ev-{fact.id}',
                source_id=f'src-{fact.id}',
                source_type='conversation',
                source_version='v1',
                artifact_preservation=ArtifactPreservationState.preserved,
            )
        ],
        source_state=SourceState.active,
        sensitivity_labels=[],
        visibility='private',
        user_asserted=False,
        captured_at=_at(fact.days_ago),
        updated_at=_at(fact.days_ago),
        ledger_commit_id='commit-eval',
        ledger_sequence=1,
    )


def _task(task: corpus.Task) -> Dict[str, Any]:
    return {
        'id': task.id,
        'description': task.text,
        'completed': task.done,
        'created_at': _at(task.days_ago),
        'updated_at': _at(task.days_ago),
        'completed_at': _at(max(0, task.days_ago - 3)) if task.done else None,
        'due_at': None if task.due_in is None else _at(-task.due_in, 17),
        'conversation_id': task.talk,
    }


def _recap(day: int, talks: Sequence[corpus.Talk], tasks: Sequence[corpus.Task]) -> Dict[str, Any]:
    date = _at(day).date().isoformat()
    return {
        'id': f'recap-{date}',
        'date': date,
        'created_at': _at(day, 23),
        'headline': '; '.join(t.title for t in talks[:2]),
        'overview': ' '.join(t.overview for t in talks),
        'day_emoji': '🏺',
        'stats': {'total_conversations': len(talks), 'action_items_created': len(tasks)},
        'highlights': [
            {'topic': t.title, 'emoji': '🏺', 'summary': t.overview, 'conversation_ids': [t.id]} for t in talks
        ],
        'action_items': [{'description': t.text, 'source_conversation_id': t.talk} for t in tasks],
    }


@contextlib.contextmanager
def invented_person(*, lexical_recall: bool = False) -> Iterator[None]:
    """The hosted tools over the corpus. Search is keyword-only, as with ``OMI_PINECONE_ENABLED`` off."""
    from database.transcript_search import TranscriptScanPage, TranscriptScanRow
    from utils.conversations import search as conversation_search
    from utils.mcp_server.handlers import action_items, conversations, memories, other, profile, search_omi, transcripts
    from utils.memory import atom_keyword_index, canonical_memory_adapter, read_resilience, recent_word_candidates
    from utils.memory.memory_service import MemoryService
    from utils import mcp_dates, mcp_memories

    talks = sorted(corpus.TALKS + corpus.noise(), key=lambda t: (t.days_ago, -t.hour))
    rows = {t.id: _conversation(t) for t in talks}
    items = {f.id: _memory_item(f) for f in corpus.FACTS}
    tasks = {t.id: _task(t) for t in corpus.TASKS}
    recaps: Dict[str, Dict[str, Any]] = {}
    for day in range(1, 46):
        row = _recap(day, [t for t in talks if t.days_ago == day], [t for t in corpus.TASKS if t.days_ago == day])
        recaps[row['date']] = row

    typesense = SimulatedTypesense(
        {
            CONVERSATION_COLLECTION: [
                {
                    'id': r['id'],
                    'userId': UID,
                    'discarded': False,
                    'structured.title': r['structured']['title'],
                    'structured.overview': r['structured']['overview'],
                    'structured': r['structured'],
                    **{k: int(r[k].timestamp()) for k in ('created_at', 'started_at', 'finished_at')},
                }
                for r in rows.values()
            ],
            MEMORY_COLLECTION: [atom_keyword_index.build_atom_keyword_document(i) for i in items.values()],
        }
    )

    def copy(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            **row,
            'structured': dict(row['structured']),
            'transcript_segments': [dict(s) for s in row['transcript_segments']],
        }

    def inside(row: Dict[str, Any], start: Any, end: Any) -> bool:
        return (start is None or row['created_at'] >= start) and (end is None or row['created_at'] <= end)

    def by_ids(_uid: str, ids: Sequence[str], **_kwargs: Any) -> List[Dict[str, Any]]:
        return [copy(rows[cid]) for cid in ids if cid in rows]

    def cards_page(
        _uid: str, limit: int, *_args: Any, start_date: Any = None, end_date: Any = None, after: Any = None, **_kw: Any
    ):
        found = [r for r in rows.values() if inside(r, start_date, end_date)]
        found = [r for r in found if after is None or (r['created_at'], r['id']) < tuple(after)]
        resume = (found[limit - 1]['created_at'], found[limit - 1]['id']) if len(found) > limit else None
        return [{k: v for k, v in copy(r).items() if k != 'transcript_segments'} for r in found[:limit]], resume

    def scan(_uid: str, _query: str, *, cursor: Any = None, start_date: Any = None, end_date: Any = None, **_kw: Any):
        found = [r for r in rows.values() if inside(r, start_date, end_date)]
        skip = int(cursor or 0)
        page = found[skip : skip + 25]
        return TranscriptScanPage(
            [TranscriptScanRow(copy(r), str(skip + i + 1)) for i, r in enumerate(page)],
            exhausted=skip + 25 >= len(found),
        )

    def list_tasks(
        _uid: str,
        *,
        completed: Any = None,
        due_start_date: Any = None,
        due_end_date: Any = None,
        start_date: Any = None,
        end_date: Any = None,
        limit: int = 100,
        offset: int = 0,
        **_kw: Any,
    ) -> List[Dict[str, Any]]:
        found = [t for t in tasks.values() if completed is None or t['completed'] is completed]
        if due_start_date or due_end_date:
            found = [
                t
                for t in found
                if t['due_at']
                and (due_start_date is None or t['due_at'] >= due_start_date)
                and (due_end_date is None or t['due_at'] <= due_end_date)
            ]
        found = [t for t in found if inside(t, start_date, end_date)]
        found.sort(key=lambda t: t['created_at'], reverse=True)
        return [dict(t) for t in found[offset : offset + limit]]

    def hydrate_memories(_uid: str, ids: Sequence[str], **_kwargs: Any) -> Any:
        found = {mid: items[mid] for mid in ids if mid in items}
        return canonical_memory_adapter.BoundedLedgerSearchHydration(tuple(found.values()), found, found)

    def memory_rows() -> List[Any]:
        ordered = sorted(items.values(), key=lambda i: i.updated_at, reverse=True)
        return [canonical_memory_adapter.memory_item_to_memorydb(i) for i in ordered]

    def filtered(_uid: str, *, filters: Dict[str, Any], **_kwargs: Any):
        return mcp_memories.filter_and_sort_memories(
            [m.model_dump(mode='json') for m in memory_rows()], **filters
        ), len(items)

    def recap_list(
        _uid: str, *, limit: int = 30, offset: int = 0, start_date: Any = None, end_date: Any = None, **_kw: Any
    ):
        found = [r for d, r in sorted(recaps.items(), reverse=True) if (start_date or '') <= d <= (end_date or '9')]
        return found[offset : offset + limit]

    allowed = lambda *a, **k: SimpleNamespace(allowed=True)  # noqa: E731
    utc_profile = lambda *a, **k: {'time_zone': 'UTC'}  # noqa: E731
    goals = [
        {'id': g, 'title': t, 'current_value': c, 'target_value': n, 'is_active': True} for g, t, c, n in corpus.GOALS
    ]
    os_flags = {'OMI_PINECONE_ENABLED': 'false', 'OMI_LEXICAL_RECALL_ENABLED': 'true' if lexical_recall else 'false'}
    patches = [
        patch.dict(os.environ, os_flags),
        patch.object(conversation_search, 'client', typesense),
        patch.object(atom_keyword_index, '_typesense_client', lambda: typesense),
        patch.object(atom_keyword_index, 'user_allows_atom_keyword_index', allowed),
        patch.object(atom_keyword_index, 'memories_collection_name', lambda: MEMORY_COLLECTION),
        patch.object(canonical_memory_adapter, '_hydrate_bounded_ledger_search_items', hydrate_memories),
        patch.object(recent_word_candidates, 'recent_exact_word_memory_ids', lambda *a, **k: []),
        patch.object(read_resilience._retry_allowance, 'take', lambda: True),
        patch('utils.memory.memory_service.memories_db.recent_search_memories', lambda *a, **k: []),
        patch.object(MemoryService, '_canonical_statuses_by_query', lambda *a, **k: {}),
        patch.object(
            MemoryService, 'read', lambda _s, _uid, *, limit=100, offset=0, **k: memory_rows()[offset : offset + limit]
        ),
        patch.object(
            MemoryService,
            'read_page',
            lambda _s, _uid, *, limit=100, **k: SimpleNamespace(
                memories=memory_rows()[:limit], next_cursor=None, truncated=False
            ),
        ),
        patch.object(memories, 'read_filtered_mcp_memories', filtered),
        patch.object(memories, 'authorize_memory_external_default_memory_read', allowed),
        patch.object(memories, 'db', object()),
        patch.object(other, 'authorize_memory_external_default_memory_read', allowed),
        patch.object(conversations.conversations_db, 'get_mcp_conversations_by_id', by_ids),
        patch.object(conversations.mcp_conversation_pages, 'get_mcp_conversation_cards_page', cards_page),
        patch.object(
            conversations,
            'fetch_conversation_for_detail',
            lambda _u, cid, **k: copy(rows[cid]) if cid in rows else None,
        ),
        patch.object(transcripts, 'read_transcript_search_page', scan),
        patch.object(
            transcripts, 'fetch_conversation_for_detail', lambda _u, cid, **k: copy(rows[cid]) if cid in rows else None
        ),
        patch.object(action_items.action_items_db, 'get_action_items', list_tasks),
        patch.object(
            action_items.action_items_db,
            'get_action_items_by_ids',
            lambda _u, ids: [dict(tasks[i]) for i in ids if i in tasks],
        ),
        patch.object(action_items, 'visible_action_items', lambda _u, found, **k: found),
        patch.object(other.users_db, 'get_people', lambda _u: _people()),
        patch.object(
            other.users_db, 'get_people_by_ids', lambda _u, ids, **k: [p for p in _people() if p['id'] in ids]
        ),
        patch.object(search_omi, 'db', object()),
        patch.object(search_omi, 'authorize_memory_external_default_memory_read', allowed),
        patch.object(search_omi, 'read_transcript_search_page', scan),
        patch.object(search_omi, 'visible_action_items', lambda _u, found, **k: found),
        patch.object(
            profile.users_db, 'get_ai_user_profile', lambda _u: {'profile_text': corpus.PROFILE, 'generated_at': _at(2)}
        ),
        patch.object(mcp_dates.users_db, 'get_user_profile', utc_profile),
        patch.object(other.goals_db, 'get_all_goals', lambda *a, **k: goals),
        patch.object(other.chat_db, 'get_messages', lambda *a, **k: []),
        patch.object(other.x_posts_db, 'get_x_posts', lambda *a, **k: []),
        patch.object(other.screen_activity_db, 'get_screen_activity', lambda *a, **k: []),
        patch.object(other.screen_activity_db, 'get_screen_activity_page', lambda *a, **k: ([], False)),
        patch.object(other.daily_summaries_db, 'get_daily_summaries', recap_list),
        patch.object(other.daily_summaries_db, 'get_daily_summary_by_date', lambda _u, d: recaps.get(d)),
        patch.object(other.daily_summaries_db, 'get_daily_summary_generation_status', lambda *a, **k: None),
        patch.object(other.daily_summaries_db, 'get_day_recording_count', lambda *a, **k: 3),
    ]
    with contextlib.ExitStack() as stack:
        for item in patches:
            stack.enter_context(item)
        yield


def read_context(scopes: Sequence[str]) -> Any:
    from utils.mcp_memories import McpVerifiedAuth, build_mcp_default_memory_read_context

    return build_mcp_default_memory_read_context(
        McpVerifiedAuth(uid=UID, app_id='eval', key_id='eval', scopes=tuple(scopes))
    )


def listed_tools() -> List[Dict[str, Any]]:
    from config.mcp_scopes import MCP_DEFAULT_API_KEY_SCOPES
    from utils.mcp_server.transport import _tools_for_scopes

    return _tools_for_scopes(MCP_DEFAULT_API_KEY_SCOPES)


def serve() -> None:
    """Newline-delimited JSON-RPC on stdio, the transport ``claude --mcp-config`` starts."""
    from config.mcp_scopes import MCP_DEFAULT_API_KEY_SCOPES
    from utils.mcp_context import MCP_SERVER_INSTRUCTIONS
    from utils.mcp_server.errors import ToolExecutionError, stable_error_code
    from utils.mcp_server.payloads import tool_error_payload, tool_result_payload
    from utils.mcp_server.registry import execute_tool

    out, sys.stdout = sys.stdout, sys.stderr
    context = read_context(MCP_DEFAULT_API_KEY_SCOPES)
    with invented_person(lexical_recall=os.getenv('EVAL_LEXICAL_RECALL') == 'true'):
        for line in sys.stdin:
            message = json.loads(line)
            method, params = message.get('method'), message.get('params') or {}
            if 'id' not in message:
                continue
            if method == 'initialize':
                result: Dict[str, Any] = {
                    'protocolVersion': params.get('protocolVersion', '2025-06-18'),
                    'capabilities': {'tools': {}},
                    'serverInfo': {'name': 'omi', 'version': 'eval'},
                    'instructions': MCP_SERVER_INSTRUCTIONS,
                }
            elif method == 'tools/list':
                result = {'tools': listed_tools()}
            elif method == 'tools/call':
                try:
                    result = tool_result_payload(
                        execute_tool(UID, params['name'], params.get('arguments') or {}, auth_context=context)
                    )
                except ToolExecutionError as exc:
                    result = tool_error_payload(stable_error_code(exc), exc.message)
                # The client shows the model either copy; send one so that it is counted once.
                result.pop('structuredContent', None)
            else:
                result = {}
            out.write(json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': result}) + '\n')
            out.flush()


def ask(question: corpus.Question, model: str, workdir: str) -> Dict[str, Any]:
    server = {
        'command': sys.executable,
        'args': ['-m', 'testing.evals.mcp_ten_questions', '--serve'],
        'env': {'PYTHONPATH': str(BACKEND), 'EVAL_LEXICAL_RECALL': os.getenv('EVAL_LEXICAL_RECALL', 'false')},
    }
    config = json.dumps({'mcpServers': {'omi': server}})
    command = ['claude', '-p', question.ask, '--model', model, '--strict-mcp-config', '--mcp-config', config]
    command += ['--tools', '', '--allowedTools', 'mcp__omi', '--output-format', 'stream-json', '--verbose']
    command += ['--system-prompt', f'You are a helpful assistant. Today is {_today().date()} (UTC).']
    # Every tool definition goes to the model, as in chat apps, and it waits for the server to be ready.
    env = {**os.environ, 'ENABLE_TOOL_SEARCH': 'false', 'MCP_TIMEOUT': '120000', 'MCP_CONNECTION_NONBLOCKING': 'false'}
    done = subprocess.run(
        command, cwd=workdir, env=env, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL
    )
    calls: List[str] = []
    result_chars = 0
    final: Dict[str, Any] = {}
    connected = False
    for line in done.stdout.splitlines():
        event = json.loads(line)
        if event.get('type') == 'system' and event.get('subtype') == 'init':
            connected = any(s.get('status') == 'connected' for s in event.get('mcp_servers', []))
        content = (event.get('message') or {}).get('content') if isinstance(event.get('message'), dict) else None
        for block in content if isinstance(content, list) else []:
            if block.get('type') == 'tool_use':
                calls.append(f"{block['name'].removeprefix('mcp__omi__')}({json.dumps(block['input'])})")
            elif block.get('type') == 'tool_result':
                result_chars += len(json.dumps(block.get('content'), ensure_ascii=False))
        if event.get('type') == 'result':
            final = event
    answer = str(final.get('result') or done.stderr[-300:])
    plain = re.sub(r'\s+', ' ', re.sub(r'[*_`]', '', answer)).replace('’', "'").lower()
    usage = final.get('usage') or {}
    return {
        'question': question.id,
        'connected': connected,
        'calls': calls,
        'right': all(any(w in plain for w in group) for group in question.needs)
        and not any(w in plain for w in question.wrong),
        'result_chars': result_chars,
        'read_tokens': sum(
            usage.get(k) or 0 for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')
        ),
        'seconds': round((final.get('duration_ms') or 0) / 1000, 1),
        'answer': answer,
    }


def run(model: str, repeat: int, jobs: int) -> List[Dict[str, Any]]:
    with tempfile.TemporaryDirectory() as workdir, ThreadPoolExecutor(jobs) as pool:
        return list(pool.map(lambda q: ask(q, model, workdir), [q for q in corpus.QUESTIONS for _ in range(repeat)]))


def report(results: Sequence[Dict[str, Any]]) -> str:
    grouped: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in results:
        grouped[row['question']].append(row)
    mean = lambda rows, key: sum(key(r) for r in rows) / len(rows)  # noqa: E731
    lines = [
        f"{'question':16}{'right':>7}{'calls':>7}{'one call':>10}{'result chars':>14}{'tokens read':>13}{'seconds':>9}"
    ]
    ten = [r for r in results if r['question'] != 'absent']
    for name, rows in [*grouped.items(), ('ten questions', ten)]:
        if rows:
            lines.append(
                f"{name:16}{sum(r['right'] for r in rows):>4}/{len(rows):<2}{mean(rows, lambda r: len(r['calls'])):>7.1f}"
                f"{sum(len(r['calls']) == 1 for r in rows):>7}/{len(rows):<2}{mean(rows, lambda r: r['result_chars']):>14.0f}"
                f"{mean(rows, lambda r: r['read_tokens']):>13.0f}{mean(rows, lambda r: r['seconds']):>9.1f}"
            )
    return '\n'.join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--serve', action='store_true')
    parser.add_argument('--tools', action='store_true')
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--model', default='haiku')
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--jobs', type=int, default=6)
    parser.add_argument('--json', help='write every answer and call to this file')
    args = parser.parse_args()
    if args.serve:
        return serve()
    if args.tools:
        seen = [{k: t[k] for k in ('name', 'description', 'inputSchema')} for t in listed_tools()]
        print(f'{len(seen)} tools, {len(json.dumps(seen, separators=(",", ":")))} characters the model reads')
    if args.run:
        results = run(args.model, args.repeat, args.jobs)
        if args.json:
            Path(args.json).write_text(json.dumps(results, indent=1))
        print(report(results))


if __name__ == '__main__':
    main()
