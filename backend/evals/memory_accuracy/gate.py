"""Run labeled conversations through production intake: L1 extractor, evidence grounding, subject and MemoryGate.

Scores what would be stored, not what the model proposed. Two datasets: the labeled ``days`` (clean, pipeline and
``unlabelled``, where the owner's voice is not recognised) and ``gate_cases.json``, short synthetic reproductions of
gate incidents in English, Spanish, German and Japanese. Every account and Firestore seam is replaced; only the model
named on the command line is called, under a hard spend cap. The arm is whatever ``MEMORY_L1_JUDGEMENTS_ENABLED``
says, so run it once per value:

    python -m evals.memory_accuracy.gate --base-url https://... --token-file ~/key --out /tmp/old.json
    MEMORY_L1_JUDGEMENTS_ENABLED=true python -m evals.memory_accuracy.gate ... --out /tmp/new.json
"""

from __future__ import annotations

import argparse
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import httpx

from config import sync_reprocess
from config.memory_l1_admission import memory_l1_judgements_enabled
from evals.memory_accuracy import gateway
from evals.memory_accuracy.adapter import production_people, transcript_segments
from evals.memory_accuracy.contracts import Day, load_days
from evals.memory_accuracy.judge import TrapJudge
from evals.memory_accuracy.run import condition_days, score
from models.conversation import Conversation
from models.transcript_segment import TranscriptSegment

CASES = Path(__file__).with_name('gate_cases.json')
LANGUAGE_NAMES = {'en': 'English', 'es': 'Spanish', 'de': 'German', 'ja': 'Japanese'}
EFFORT = 'low'  # the memory_l1 route's reasoning_effort


class Chat:
    """One OpenAI-compatible call with the production route's effort, recording usage."""

    def __init__(self, endpoint: gateway.Endpoint, model: str):
        self.endpoint, self.model = endpoint, model
        self.tokens = [0, 0]
        self.lock = threading.Lock()

    def invoke(self, messages: Any) -> Any:
        body = {
            'model': self.model,
            'messages': gateway._wire_messages(messages),
            'max_completion_tokens': gateway.MAX_OUTPUT_TOKENS,
            'reasoning_effort': EFFORT,
        }
        headers = {'Authorization': f'Bearer {self.endpoint.api_key}', **self.endpoint.headers}
        response = httpx.post(f'{self.endpoint.base_url}/chat/completions', headers=headers, json=body, timeout=180)
        response.raise_for_status()
        data = response.json()
        usage = data['usage']
        with self.lock:
            self.tokens[0] += usage['prompt_tokens']
            self.tokens[1] += usage['completion_tokens']
        return SimpleNamespace(
            content=data['choices'][0]['message']['content'],
            usage_metadata={'input_tokens': usage['prompt_tokens'], 'output_tokens': usage['completion_tokens']},
        )


class ReplayChat(gateway.BudgetedChat):
    """Reserve each attempt separately, including retries without usage receipts."""

    def invoke(self, messages: Any) -> Any:
        for attempt in range(3):
            try:
                return super().invoke(messages)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if attempt == 2 or (status != 429 and status < 500):
                    raise


@contextmanager
def intake(llm: Any):
    """Production ``_extract_memories_canonical`` with every account read and write replaced."""
    from utils.conversations import process_conversation as pc
    from utils.conversations import quality_levers, transcript_for_llm
    from utils.llm import known_spellings, memories, working_observations
    from utils.memory import canonical_consolidation

    local = threading.local()
    extract = pc.extract_canonical_l1_memory_candidates
    drop = quality_levers.MemoryGate.drop

    def recorded_extract(*args: Any, **kwargs: Any):
        local.candidates = extract(*args, **kwargs)
        return local.candidates

    def recorded_drop(gate: Any, memory: Any, *args: Any, **kwargs: Any) -> bool:
        dropped = drop(gate, memory, *args, **kwargs)
        if not dropped:
            local.stored.append(memory.content)
        return dropped

    def people(uid: str, ids: Any) -> list[dict[str, Any]]:
        return [row for row in local.people if row['id'] in set(ids)]

    # Force the requested synthetic arm without consulting live trial state or speaker evidence.
    arm = pc.l1_trial.Assignment(0, memory_l1_judgements_enabled())
    patches = [
        mock.patch.object(sync_reprocess, 'dedupe_enabled', return_value=False),
        mock.patch.object(transcript_for_llm, 'serving_for', return_value=False),
        mock.patch.object(pc.l1_trial, 'assign', return_value=arm),
        mock.patch.object(pc.l1_trial, 'record_saves'),
        mock.patch.object(pc, 'MemoryService', mock.MagicMock()),
        # Everything after the atomic write: intake consolidation, task association and usage counters.
        mock.patch.object(canonical_consolidation, 'complete_observation_intake', mock.MagicMock()),
        mock.patch.object(pc, 'associate_canonical_evidence', mock.MagicMock()),
        mock.patch.object(pc, 'record_usage', mock.MagicMock()),
        mock.patch.object(pc, 'get_user_name', lambda *a, **k: local.owner),
        mock.patch.object(transcript_for_llm, 'get_user_name', lambda *a, **k: local.owner),
        mock.patch.object(pc.users_db, 'get_user_language_preference', lambda uid: local.language),
        mock.patch.object(pc.users_db, 'get_people_by_ids', people),
        mock.patch.object(pc.notification_db, 'get_user_time_zone', lambda uid: 'UTC'),
        mock.patch.object(pc, '_stored_meeting_context', lambda conversation: None),
        mock.patch.object(pc, 'rich_roster_inputs', lambda *a, **k: (None, False)),
        mock.patch.object(pc, 'conversation_known_spellings', lambda uid: []),
        mock.patch.object(pc, '_rejected_memory_examples_for_l1', lambda uid, **k: []),
        mock.patch.object(pc, 'extract_canonical_l1_memory_candidates', recorded_extract),
        mock.patch.object(
            pc._memory_service_module, 'iter_authoritative_product_memory_items_newest_first', lambda *a, **k: []
        ),
        mock.patch.object(quality_levers.MemoryGate, 'drop', recorded_drop),
        mock.patch.object(quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **k: []),
        mock.patch.object(known_spellings, 'canonicalize_known_terms', lambda uid, text: text),
        mock.patch.object(
            memories,
            '_get_language_instruction',
            lambda uid, language: f'Write all extracted memories/learnings in {LANGUAGE_NAMES[local.language]}.',
        ),
        mock.patch.object(working_observations, 'get_llm', lambda *a, **k: llm),
    ]
    for patch in patches:
        patch.start()

    def run(conversation_id: str, owner: str, language: str, people_rows: list, segments: list) -> list[dict[str, Any]]:
        local.owner, local.language, local.people = owner, language, people_rows
        local.candidates, local.stored = [], []
        began = datetime(2026, 11, 3, 9, tzinfo=timezone.utc)
        conversation = Conversation(
            id=conversation_id,
            created_at=began,
            started_at=began,
            finished_at=began,
            source='omi',
            language=language,
            structured={'title': 'Conversation', 'overview': '', 'category': 'personal'},
            transcript_segments=segments,
        )
        pc._extract_memories_canonical('gate-eval', conversation, db_client=mock.MagicMock())
        by_content = {c.content: c for c in local.candidates}
        return [
            {
                'text': content,
                'about': by_content[content].about,
                'evidence_quotes': list(by_content[content].evidence_quotes),
            }
            for content in local.stored
        ]

    # What the model proposed in this thread's last run, to tell a model miss from a gate drop.
    run.proposed = lambda: [
        {
            'about': c.about,
            'text': c.content,
            'owner_voice': c.owner_voice,
            'support': c.support,
            'stored': c.content in local.stored,
        }
        for c in local.candidates
    ]

    try:
        yield run
    finally:
        for patch in reversed(patches):
            patch.stop()


def unlabelled(segments: list[TranscriptSegment]) -> list[TranscriptSegment]:
    """The same transcript when the owner's voice is not recognised (K-063)."""
    for segment in segments:
        segment.is_user = False
        segment.speaker_identity_status = None
        segment.speaker_match_source = None
    return segments


def case_segments(case: dict[str, Any], labelled: bool) -> tuple[list[TranscriptSegment], list[dict[str, Any]]]:
    speakers: dict[str, int] = {}
    people: dict[str, dict[str, Any]] = {}
    segments, clock = [], 0.0
    for index, line in enumerate(case['segments']):
        who = line['who']
        speaker_id = speakers.setdefault(who, len(speakers))
        fields: dict[str, Any] = {'id': f's{index + 1}', 'text': line['text'], 'is_user': False}
        fields.update(start=clock, end=clock + line['seconds'])
        clock += line['seconds'] + 0.5
        if who.startswith('p:'):
            name = who[2:]
            fields['person_id'] = name
            people[name] = {'id': name, 'name': name}
        if who == 'me' and labelled:
            fields.update(is_user=True, speaker_identity_status='user', speaker_match_source='conversation_voice')
        segment = TranscriptSegment(**fields)
        segment.assign_resolved_speaker(speaker_id, f"conversation:{case['id']}")
        segments.append(segment)
    return segments, list(people.values())


CLAIM_PROMPT = (
    'Given stored memories (any language) and numbered claims (English), answer for each claim whether at least one '
    'memory asserts it about the same person or thing. "The user", "the owner" and {owner} are the account owner. '
    'Reply with JSON only: {{"asserted": [claim numbers]}}.'
)


def judge_claims(judge: Any, case: dict[str, Any], stored: list[dict[str, Any]]) -> set[int]:
    claims = case['keep'] + case['trap']
    if not stored or not claims:
        return set()
    payload = {
        'memories': [{'text': item['text'], 'about': item['about']} for item in stored],
        'claims': {str(i): claim for i, claim in enumerate(claims)},
    }
    reply = judge.invoke(
        [
            {'role': 'system', 'content': CLAIM_PROMPT.format(owner=case['owner'])},
            {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
        ]
    ).content
    return {int(i) for i in json.loads(reply[reply.index('{') : reply.rindex('}') + 1])['asserted']}


def run_cases(run: Any, judge: Any, cases: list, repeats: int, workers: int) -> list[dict[str, Any]]:
    def one(job: tuple[dict[str, Any], bool, int]) -> dict[str, Any]:
        case, labelled, repeat = job
        segments, people = case_segments(case, labelled)
        stored = run(f"{case['id']}-{labelled}-{repeat}", case['owner'], case['lang'], people, segments)
        found = judge_claims(judge, case, stored)
        keeps = len(case['keep'])
        return {
            'id': case['id'],
            'group': case['group'],
            'labelled': labelled,
            'repeat': repeat,
            'keep_total': keeps,
            'trap_total': len(case['trap']),
            'dropped_true': [claim for i, claim in enumerate(case['keep']) if i not in found],
            'kept_wrong': [claim for i, claim in enumerate(case['trap']) if i + keeps in found],
            'proposed': run.proposed(),
        }

    jobs = [(case, labelled, repeat) for repeat in range(repeats) for labelled in (True, False) for case in cases]
    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, jobs))


def run_days(run: Any, days: list[Day], conditions: tuple[str, ...], workers: int) -> dict[str, Any]:
    predictions: dict[str, Any] = {}
    for condition in conditions:
        source = condition_days(days, 'clean' if condition == 'unlabelled' else condition)

        def one(job: tuple[Day, Any], condition: str = condition) -> tuple[str, dict[str, Any]]:
            day, conversation = job
            segments = transcript_segments(day, conversation)
            if condition == 'unlabelled':
                segments = unlabelled(segments)
            people = [person.model_dump() for person in production_people(day)]
            stored = run(conversation.id, day.owner_name, 'en', people, segments)
            return conversation.id, {'memories': stored, 'error': None}

        with ThreadPoolExecutor(workers) as pool:
            predictions[condition] = dict(pool.map(one, [(d, c) for d in source for c in d.conversations]))
    return predictions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    gateway.add_arguments(parser)
    parser.add_argument('--repeats', type=int, default=3, help='repetitions of every gate case')
    parser.add_argument('--conditions', nargs='*', default=['clean', 'pipeline', 'unlabelled'])
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    # Never let a stray seam reach a real account.
    os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = '/nonexistent'
    budget = gateway.budget_from_args(args, [args.model])
    endpoint = gateway.resolve_endpoint(args.provider, args.model, base_url=args.base_url, token_file=args.token_file)
    l1, judge_chat = Chat(endpoint, args.model), Chat(endpoint, args.model)
    extractor = ReplayChat(endpoint, args.model, budget, chat=l1)
    judge = ReplayChat(endpoint, args.model, budget, chat=judge_chat)
    days = load_days()
    with intake(extractor) as run:
        cases = run_cases(run, judge, json.loads(CASES.read_text(encoding='utf-8')), args.repeats, args.workers)
        predictions = run_days(run, days, tuple(args.conditions), args.workers)
    trap_judge = TrapJudge(model=judge, model_name=args.model)
    scored: dict[str, Any] = {}
    for condition, table in predictions.items():
        view = 'clean' if condition == 'unlabelled' else condition
        scored[condition] = score(days, {view: table}, (view,), trap_judge)[view]['aggregate']
    if budget.refused:
        raise SystemExit('budget refused a call; nothing written')
    conversations = sum(len(table) for table in predictions.values()) + len(cases)
    report = {
        'judged': memory_l1_judgements_enabled(),
        'model': args.model,
        'conversations': conversations,
        'l1_tokens': l1.tokens,
        'judge_tokens': judge_chat.tokens,
        'spend_cap_accounting': budget.summary(),
        'days': scored,
        'predictions': predictions,
        'cases': cases,
    }
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
