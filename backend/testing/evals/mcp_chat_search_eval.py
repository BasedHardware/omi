"""Golden eval for post-Pinecone recall and grounding on MCP search and mobile chat.

Offline and deterministic: no network, no model call, no credentials. From ``backend/``::

    python -m testing.evals.mcp_chat_search_eval              # before/after table
    python -m testing.evals.mcp_chat_search_eval --failures   # and every missed case
    python -m testing.evals.mcp_chat_search_eval --blind      # the 50 unseen cases, totals only
    python -m testing.evals.mcp_chat_search_eval --account    # 150 facts saved by one invented account
    python -m testing.evals.mcp_chat_search_eval --typesense-url http://127.0.0.1:8108

The same cases run twice through the real readers (the MCP ``search_conversations`` tool,
the mobile ``search_conversations_tool`` and ``MemoryService.search_mcp``), with
``OMI_LEXICAL_RECALL_ENABLED`` off and on. Only the Typesense and Firestore edges are
faked. ``--typesense-url`` replaces the simulator with a real, empty, local server.

What this does not measure: the model's reply. The mount table checks that a rule is in
the text production sends; whether replies get shorter or truer needs live ratings.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

from testing.evals import recall_account
from testing.evals.mcp_chat_search_blind_corpus import BLIND_CASES, BLIND_CONVERSATIONS, BLIND_MEMORIES
from testing.evals.mcp_chat_search_corpus import CASES, CONVERSATIONS, MEMORIES, Case, Conv, Mem
from testing.evals.typesense_sim import SimulatedTypesense

FLAG = 'OMI_LEXICAL_RECALL_ENABLED'
UID = 'eval-owner'
NOW = datetime(2026, 6, 15, 18, 0, tzinfo=timezone.utc)
LIMIT = 5
CONVERSATION_COLLECTION = 'conversations'
MEMORY_COLLECTION = 'canonical_memory_atoms'


@dataclass(frozen=True)
class Outcome:
    case: Case
    ids: tuple[str, ...]
    chars: int  # size of the tool result the model reads
    warned: bool = False  # the result names query words that nothing returned contains

    @property
    def trap(self) -> bool:
        return not self.case.expected

    @property
    def rank(self) -> Optional[int]:
        return next((i for i, cid in enumerate(self.ids, start=1) if cid in self.case.expected), None)

    @property
    def noise(self) -> int:
        return sum(1 for cid in self.ids if cid not in self.case.expected)

    @property
    def passed(self) -> bool:
        if self.trap:
            return not self.ids
        if self.case.category == 'verbosity_trap':
            return self.rank is not None and self.noise <= 1
        return self.rank is not None


def _at(days_ago: float) -> datetime:
    return NOW - timedelta(days=days_ago)


def _conversation_document(conv: Conv) -> Dict[str, Any]:
    stamp = int(_at(conv.days_ago).timestamp())
    return {
        'id': conv.id,
        'userId': UID,
        'discarded': False,
        'structured.title': conv.title,
        'structured.overview': conv.overview,
        'structured': {'title': conv.title, 'overview': conv.overview},
        'created_at': stamp,
        'started_at': stamp,
        'finished_at': stamp + 600,
    }


def _conversation_row(conv: Conv) -> Dict[str, Any]:
    start = _at(conv.days_ago)
    return {
        'id': conv.id,
        'status': 'completed',
        'discarded': False,
        'created_at': start,
        'started_at': start,
        'finished_at': start + timedelta(minutes=10),
        'structured': {'title': conv.title, 'overview': conv.overview, 'category': 'other', 'emoji': '🧠'},
        'transcript_segments': [
            {
                'id': f'{conv.id}-{i}',
                'text': text,
                'speaker': f'SPEAKER_{i:02d}',
                'speaker_id': i,
                'is_user': speaker == 'You',
                'start': float(i * 5),
                'end': float(i * 5 + 4),
            }
            for i, (speaker, text) in enumerate(conv.lines)
        ],
    }


def _memory_item(mem: Mem) -> Any:
    from models.memory_evidence import ArtifactPreservationState, MemoryEvidence, SourceState
    from models.product_memory import MemoryItem, MemoryItemStatus, MemoryLayer, ProcessingState

    stamp = _at(mem.days_ago)
    return MemoryItem(
        memory_id=mem.id,
        uid=UID,
        version=1,
        tier=MemoryLayer.long_term,
        status=MemoryItemStatus.active,
        processing_state=ProcessingState.processed,
        content=mem.content,
        evidence=[
            MemoryEvidence(
                evidence_id=f'ev-{mem.id}',
                source_id=f'src-{mem.id}',
                source_type='conversation',
                source_version='v1',
                artifact_preservation=ArtifactPreservationState.preserved,
            )
        ],
        source_state=SourceState.active,
        sensitivity_labels=[],
        visibility='private',
        user_asserted=False,
        captured_at=stamp,
        updated_at=stamp,
        ledger_commit_id='commit-eval',
        ledger_sequence=1,
    )


def _memory_document(mem: Mem) -> Dict[str, Any]:
    from utils.memory.atom_keyword_index import build_atom_keyword_document

    return build_atom_keyword_document(_memory_item(mem))


def documents(*, blind: bool = False) -> Dict[str, List[Dict[str, Any]]]:
    """The original corpus; ``blind`` adds the blind records to it."""
    conversations = CONVERSATIONS + (BLIND_CONVERSATIONS if blind else ())
    memories = MEMORIES + (BLIND_MEMORIES if blind else ())
    return {
        CONVERSATION_COLLECTION: [_conversation_document(conv) for conv in conversations],
        MEMORY_COLLECTION: [_memory_document(mem) for mem in memories],
    }


def real_typesense(url: str, api_key: str, *, blind: bool = False) -> Any:
    """Load the corpus into a local throwaway server and return its client."""
    import typesense

    parsed = urlsplit(url)
    if parsed.hostname not in ('127.0.0.1', 'localhost'):
        raise SystemExit('--typesense-url must be a local throwaway server')
    client = typesense.Client(
        {
            'nodes': [{'host': parsed.hostname, 'port': str(parsed.port), 'protocol': parsed.scheme}],
            'api_key': api_key,
            'connection_timeout_seconds': 10,
        }
    )
    if client.collections.retrieve():
        raise SystemExit('--typesense-url must point at an empty server')
    text = {'type': 'string', 'optional': True}
    client.collections.create(
        {
            'name': CONVERSATION_COLLECTION,
            'enable_nested_fields': True,
            'fields': [
                {'name': 'userId', 'type': 'string'},
                {'name': 'discarded', 'type': 'bool'},
                {'name': 'created_at', 'type': 'int64'},
                {'name': 'structured.title', **text},
                {'name': 'structured.overview', **text},
            ],
        }
    )
    client.collections.create(
        {
            'name': MEMORY_COLLECTION,
            'fields': [
                *({'name': n, 'type': 'string'} for n in ('memory_id', 'userId', 'content', 'layer', 'status')),
                {'name': 'schema_version', 'type': 'int32'},
                {'name': 'entity_terms', **text},
                {'name': 'predicate', **text},
                {'name': 'created_at', 'type': 'int64'},
            ],
        }
    )
    for name, rows in documents(blind=blind).items():
        for row in rows:
            clean = {k: v for k, v in row.items() if not k.startswith('structured.')}
            collection = client.collections[name]
            assert collection is not None
            collection.documents.upsert(clean)
    return client


@contextlib.contextmanager
def _readers(typesense_client: Any) -> Iterator[Dict[str, Callable[[Case], Outcome]]]:
    from langchain_core.tools import BaseTool

    from utils.conversations import media_disclosure
    from utils.conversations import search as conversation_search
    from utils.mcp_server.handlers import conversations as mcp_conversations
    from utils.memory import atom_keyword_index, canonical_memory_adapter, recent_word_candidates
    from utils.memory.memory_service import MemoryService
    from utils.retrieval.tools import conversation_tools

    rows = {conv.id: conv for conv in CONVERSATIONS + BLIND_CONVERSATIONS}
    items = {mem.id: _memory_item(mem) for mem in MEMORIES + BLIND_MEMORIES}

    def hydrate(_uid: str, ids: Sequence[str], *_args: Any, **_kwargs: Any) -> List[Dict[str, Any]]:
        return [_conversation_row(rows[str(cid)]) for cid in ids if str(cid) in rows]

    def hydrate_memories(_uid: str, ids: Sequence[str], **_kwargs: Any) -> Any:
        found = {mid: items[mid] for mid in ids if mid in items}
        return canonical_memory_adapter.BoundedLedgerSearchHydration(tuple(found.values()), found, found)

    def window(case: Case) -> Dict[str, str]:
        out = {}
        if case.after_days is not None:
            out['start_date'] = _at(case.after_days).isoformat()
        if case.before_days is not None:
            out['end_date'] = _at(case.before_days).isoformat()
        return out

    def run_mcp(case: Case) -> Outcome:
        arguments = {'query': case.query, 'limit': LIMIT, 'timezone': 'UTC', **window(case)}
        result = mcp_conversations.search_conversations(UID, arguments)
        cards = result['conversations']
        warned = bool(result.get('unmatched_query_words'))
        return Outcome(case, tuple(c['id'] for c in cards), len(json.dumps(result, default=str)), warned)

    search_tool: Any = conversation_tools.search_conversations_tool
    search = getattr(search_tool, 'func') if isinstance(search_tool, BaseTool) else search_tool

    def run_chat(case: Case) -> Outcome:
        collected: List[Dict[str, Any]] = []
        config = {'configurable': {'user_id': UID, 'user_timezone': 'UTC', 'conversations_collected': collected}}
        text = search(query=case.query, limit=LIMIT, config=config, **window(case))
        warned = 'Not found in any of them:' in text
        return Outcome(case, tuple(str(card['id']) for card in collected), len(text), warned)

    service = MemoryService(db_client=MagicMock())

    def run_memory(case: Case) -> Outcome:
        found = service.search_mcp(UID, case.query, limit=LIMIT)
        return Outcome(case, tuple(m['id'] for m in found), len(json.dumps(found, default=str)))

    with (
        patch.object(conversation_search, '_get_typesense_search_client', lambda read_budget: typesense_client),
        patch.object(atom_keyword_index, 'user_allows_atom_keyword_index', lambda *a, **k: True),
        patch.object(atom_keyword_index, 'memories_collection_name', lambda: MEMORY_COLLECTION),
        patch.object(mcp_conversations.conversations_db, 'get_mcp_conversations_by_id', hydrate),
        # This account never deleted a conversation, and its cards are not in a store.
        patch.object(media_disclosure, 'get_firestore_client', MagicMock),
        patch.object(media_disclosure, 'deleted_ids', lambda *a, **k: set()),
        patch.object(conversation_tools.conversations_db, 'get_conversations_by_id', hydrate),
        patch.object(conversation_tools.conversations_db, 'get_conversations_by_id_without_photos', hydrate),
        patch.object(conversation_tools.users_db, 'get_people_by_ids', lambda *a, **k: []),
        patch.object(conversation_tools, 'get_user_name', lambda *a, **k: 'User'),
        patch.object(canonical_memory_adapter, '_hydrate_bounded_ledger_search_items', hydrate_memories),
        patch('database.conversation_sources.deleted_ids', lambda *a, **k: set()),
        patch.object(recent_word_candidates, 'recent_word_memory_ids', lambda *a, **k: []),
        # One process runs every case at once; the production per-second burst cap is not under test.
        patch('utils.memory.read_resilience._retry_allowance.take', lambda: True),
        # The old-format store is a separate Firestore scan; it is empty in this corpus.
        patch('utils.memory.memory_service.memories_db.recent_search_memories', lambda *a, **k: []),
        patch.object(MemoryService, '_canonical_statuses_by_query', lambda *a, **k: {}),
    ):
        yield {'mcp': run_mcp, 'chat': run_chat, 'memory': run_memory}


def run_cases(typesense_client: Any, *, improved: bool, cases: Sequence[Case] = CASES) -> List[Outcome]:
    environment = {
        FLAG: 'true' if improved else 'false',
        'OMI_PINECONE_ENABLED': 'false',
        # The simulated index stands in for a configured one; without these, memory search has no index.
        'TYPESENSE_HOST': 'offline.invalid',
        'TYPESENSE_API_KEY': 'offline',
    }
    with patch.dict(os.environ, environment):
        with _readers(typesense_client) as readers:
            return [readers[case.surface](case) for case in cases]


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def metrics(outcomes: Sequence[Outcome]) -> Dict[str, float]:
    answerable = [o for o in outcomes if not o.trap]
    traps = [o for o in outcomes if o.trap]
    found = [o for o in answerable if o.rank is not None and o.case.surface != 'memory']
    return {
        'recall@5': _mean([float(o.rank is not None) for o in answerable]),
        'hit@1': _mean([float(o.rank == 1) for o in answerable]),
        'mrr': _mean([1.0 / o.rank if o.rank else 0.0 for o in answerable]),
        'trap_abstention': _mean([float(not o.ids) for o in traps]),
        # Empty, or handed over with the words it lacks named. Memory hits carry only a score.
        'trap_empty_or_warned': _mean([float(not o.ids or o.warned) for o in traps]),
        # The cost of that warning: how often it also lands on a result set holding the answer.
        'warned_on_correct': _mean([float(o.warned) for o in found]),
        'irrelevant_per_answer': _mean([float(o.noise) for o in answerable]),
        'result_chars': _mean([float(o.chars) for o in answerable]),
    }


# Rules for the three SCA-8709 failure modes, looked up in the text the live chat route sends.
MOUNT_RULES: tuple[tuple[str, str, str], ...] = (
    ('too verbose', 'answer comes first', 'answer in the first sentence'),
    ('too verbose', 'default length bound', '1-3 sentences'),
    ('too verbose', 'no restating or padding', 'do not restate the question'),
    ('hallucinated', 'a returned card is not evidence by itself', 'only share words with the query'),
    ('hallucinated', 'who-said needs a named source', 'name a speaker only when'),
    ('hallucinated', 'short abstention', 'say so in one sentence'),
    ('not helpful', 'retry with other words before giving up', 'search again with different words'),
    ('not helpful', 'answer the part that is known', 'answer the part you can'),
)


def mount_rules(*, improved: bool) -> Dict[str, bool]:
    from utils.retrieval.chat_mount import chat_mount

    with patch.dict(os.environ, {FLAG: 'true' if improved else 'false'}):
        text = ' '.join(chat_mount([]).prefix().split()).casefold()
    return {f'{mode}: {rule}': needle.casefold() in text for mode, rule, needle in MOUNT_RULES}


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = ['| ' + ' | '.join(header) + ' |', '|' + '|'.join(['---'] * len(header)) + '|']
    return '\n'.join(lines + ['| ' + ' | '.join(row) + ' |' for row in rows])


def _percent(value: float) -> str:
    return f'{value * 100:.1f}%'


def _passes(outcomes: Sequence[Outcome]) -> str:
    return f'{sum(o.passed for o in outcomes)}/{len(outcomes)} ({_percent(_mean([float(o.passed) for o in outcomes]))})'


def render(before: Sequence[Outcome], after: Sequence[Outcome]) -> str:
    def slices(select: Callable[[Outcome], bool]) -> tuple[str, str]:
        return _passes([o for o in before if select(o)]), _passes([o for o in after if select(o)])

    rows = [['**all**', *slices(lambda o: True)]]
    for category in dict.fromkeys(outcome.case.category for outcome in after):
        rows.append([category, *slices(lambda o, c=category: o.case.category == c)])
    for surface in ('mcp', 'chat', 'memory'):
        rows.append([f'surface: {surface}', *slices(lambda o, s=surface: o.case.surface == s)])
    for split in ('dev', 'holdout') if after[0].case in CASES else ():
        rows.append([f'split: {split}', *slices(lambda o, s=split: o.case.split == s)])
    old, new = metrics(before), metrics(after)
    numbers = []
    for name in old:
        show = (lambda v: f'{v:.2f}') if name in ('mrr', 'irrelevant_per_answer') else _percent
        show = (lambda v: f'{v:.0f}') if name == 'result_chars' else show
        numbers.append([name, show(old[name]), show(new[name])])
    rules_old, rules_new = mount_rules(improved=False), mount_rules(improved=True)
    rules = [
        [rule, 'yes' if rules_old[rule] else 'no', 'yes' if present else 'no'] for rule, present in rules_new.items()
    ]
    return '\n\n'.join(
        (
            _table(('Cases passed', 'Baseline', 'Improved'), rows),
            _table(('Retrieval metric', 'Baseline', 'Improved'), numbers),
            _table(('Rule present in the live chat mount (text check, not behaviour)', 'Baseline', 'Improved'), rules),
        )
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or '').splitlines()[0])
    parser.add_argument('--failures', action='store_true', help='list every case that fails with the switch on')
    parser.add_argument('--blind', action='store_true', help='run the 50 unseen cases instead; misses are not listed')
    parser.add_argument('--account', action='store_true', help='score one large invented account instead')
    parser.add_argument('--split', choices=('dev', 'holdout'), help='limit --failures to one split')
    parser.add_argument('--typesense-url', help='run against a real, empty, local Typesense server')
    parser.add_argument('--typesense-key', default='local')
    options = parser.parse_args(argv)
    # Set here, not at import: a test importing this module must not change its process. The
    # readers import later, inside run_cases, and must never build a real client.
    os.environ.setdefault('ENCRYPTION_SECRET', 'offline-eval-offline-eval-offline-eval')
    os.environ['OMI_PINECONE_ENABLED'] = 'false'
    logging.disable(logging.CRITICAL)
    started = time.monotonic()
    if options.account:
        answers = recall_account.run()
        print(recall_account.render(answers))
        if options.failures:
            print()
            for answer in answers:
                if answer.index_up and answer.outcome != recall_account.FOUND:
                    print(f'{answer.outcome}: {answer.group}: {answer.fact[2]!r} -> {answer.fact[1]}')
        print(f'\n{len(answers)} questions in {time.monotonic() - started:.1f}s', file=sys.stderr)
        return 0
    if options.typesense_url:
        engine: Any = real_typesense(options.typesense_url, options.typesense_key, blind=options.blind)
    else:
        engine = SimulatedTypesense(documents(blind=options.blind))
    cases = BLIND_CASES if options.blind else CASES
    before = run_cases(engine, improved=False, cases=cases)
    after = run_cases(engine, improved=True, cases=cases)
    print(render(before, after))
    if options.failures and not options.blind:
        print()
        for outcome in after:
            if not outcome.passed and options.split in (None, outcome.case.split):
                got = ', '.join(outcome.ids) or 'nothing'
                print(f'{outcome.case.id} [{outcome.case.split}] {outcome.case.query!r} -> {got}')
    print(f'\n{len(cases)} cases, twice, in {time.monotonic() - started:.1f}s', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
