"""Replay owner attribution after pre-model admission: L1 extractor, evidence grounding, subject and MemoryGate.

Scores candidates surviving the gate, including short inputs production may skip, for three states of the owner label: ``labelled``,
``unlabelled`` (no voice match, K-063) and ``wrong`` (another speaker carries the label), plus ``merged`` for the
cases (unlabelled and diarized as one speaker). Inputs are
``owner_cases.json`` (sole speaker, addressed by name, plain dialog, media, bystander, listener in English, Spanish,
German and Japanese), ``gate_cases.json`` (gate incidents) and the labelled ``days``. Every account and Firestore seam
is replaced; only the model named on the command line is called, under a hard spend cap. Use the offline prompt variant only in the second run:

    python -m evals.memory_accuracy.gate --base-url https://... --token-file ~/key --out /tmp/old.json
    python -m evals.memory_accuracy.gate --infer-owner ... --out /tmp/new.json
"""

from __future__ import annotations

import argparse
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import httpx

from evals.memory_accuracy import gateway
from evals.memory_accuracy.adapter import production_people, transcript_segments
from evals.memory_accuracy.contracts import Day, load_days
from evals.memory_accuracy.judge import TrapJudge
from evals.memory_accuracy.metrics import aggregate, score_conversation
from models.conversation import Conversation
from models.transcript_segment import TranscriptSegment

CASE_FILES = ('owner_cases.json', 'gate_cases.json')
CONDITIONS = ('labelled', 'unlabelled', 'wrong', 'merged')
DAY_CONDITIONS = CONDITIONS[:3]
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
        headers = {'Authorization': f'Bearer {self.endpoint.api_key}'}
        for attempt in range(3):
            response = httpx.post(f'{self.endpoint.base_url}/chat/completions', headers=headers, json=body, timeout=180)
            if response.status_code != 429 and response.status_code < 500:
                break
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


def owner_rules(who: str) -> str:
    return (
        f"- WHO IS WHO: no voice is labelled, so judge from the conversation which speaker, if any, is {who}, who "
        f"wears the recording device. Signs of {who}: a lone speaker noting their own plans or life; being addressed "
        f"by that name or answering to it; asking others for help with {who}'s own work. It is not {who} when the "
        f"speaker gives another name, talks to {who} by name, or the audio is a video, broadcast, lecture, reading or "
        f"speech to an audience.\n"
        f"- When you are confident, write that speaker's first-person statements as about the user. When you are in "
        f"doubt, never write them as about the user: name the person they are about, or omit the item.\n"
        f"- BYSTANDER: if {who} is not among the speakers, nothing in the slice is about {who}.\n"
    )


def inference_prompt(build: Any, user_name: str, source_type: str, text: str, *args: Any, **kwargs: Any):
    """Offline variant of the voice prompt. Refuse to silently replay a changed baseline."""
    header, sep, transcript = text.partition('\n')
    if not sep or not header.startswith('[Diarization marked ') or 'UNTRUSTED' not in header:
        raise ValueError('Expected the untrusted owner header')
    text = (
        '[No voice is labelled as the account owner: the voice match is missing, so any speaker may be the owner]\n'
        + transcript
    )
    messages = build(user_name, source_type, text, *args, **kwargs)
    role, system = messages[0]
    who = 'the account owner' if kwargs.get('owner_neutral') else user_name
    restriction = (
        f'When the source header says owner identity is untrusted, first-person context '
        f'does not attribute the statement to {who}. '
    )
    if system.count(restriction) != 1:
        raise ValueError('Expected one voice attribution restriction')
    start = system.index('- WHO IS WHO:')
    end = system.index('- PARTICIPATING IS NOT A FACT:', start)
    system = system[:start] + owner_rules(who) + system[end:]
    system = system.replace(restriction, '').replace(
        'another or an unidentified speaker', f'a speaker other than {who}'
    )
    return [(role, system), *messages[1:]]


@contextmanager
def intake(llm: Any, *, infer_owner: bool = False):
    """Production ``_extract_memories_canonical`` with every account read and write replaced."""
    from utils.conversations import process_conversation as pc
    from utils.conversations import quality_levers, transcript_for_llm
    from utils.llm import known_spellings, memories, working_observations
    from utils.memory import canonical_consolidation

    local = threading.local()
    extract = pc.extract_canonical_l1_memory_candidates
    drop = quality_levers.MemoryGate.drop

    build = working_observations._build_l1_messages

    def replay_prompt(*args: Any, **kwargs: Any):
        if local.infer:
            return inference_prompt(build, *args, **kwargs)
        return build(*args, **kwargs)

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

    patches = [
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
        mock.patch.object(working_observations, '_build_l1_messages', replay_prompt),
        mock.patch.object(working_observations, 'get_llm', lambda *a, **k: llm),
    ]

    def run(conversation_id: str, owner: str, language: str, people_rows: list, segments: list) -> dict[str, Any]:
        local.infer = infer_owner and not any(segment.is_user for segment in segments)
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
        result = pc._extract_memories_canonical('gate-eval', conversation, db_client=mock.MagicMock())
        if result.extractor_error is not None:
            return {'memories': [], 'error': type(result.extractor_error).__name__}
        by_content = {c.content: c for c in local.candidates}
        stored = [
            {
                'text': content,
                'about': by_content[content].about,
                'evidence_quotes': list(by_content[content].evidence_quotes),
            }
            for content in local.stored
        ]
        return {'memories': stored, 'error': None}

    # What the model proposed in this thread's last run, to tell a model miss from a gate drop.
    run.proposed = lambda: [
        {'about': c.about, 'text': c.content, 'stored': c.content in local.stored} for c in local.candidates
    ]

    with ExitStack() as stack:
        for patch in patches:
            stack.enter_context(patch)
        yield run


def relabel(segments: list[TranscriptSegment], owner_speaker: int | None) -> list[TranscriptSegment]:
    """The same transcript with the owner label moved to ``owner_speaker``, or removed (K-063)."""
    for segment in segments:
        owner = owner_speaker is not None and segment.speaker_id == owner_speaker
        segment.is_user = owner
        segment.speaker_identity_status = 'user' if owner else None
        segment.speaker_match_source = 'conversation_voice' if owner else None
        if owner:
            segment.person_id = None
    return segments


def wrong_speaker(segments: list[TranscriptSegment], owner: int | None) -> int | None:
    """The first speaker who is not the owner; None for a recording of the owner alone."""
    return next((s.speaker_id for s in segments if s.speaker_id != owner), None)


def case_segments(case: dict[str, Any], condition: str) -> tuple[list[TranscriptSegment], list[dict[str, Any]]]:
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
        segment = TranscriptSegment(**fields)
        segment.assign_resolved_speaker(speaker_id, f"conversation:{case['id']}")
        segments.append(segment)
    if condition == 'merged':
        # Diarization collapsed everyone into one speaker: unlabelled, and another person's "I" looks like the owner's.
        for segment in segments:
            segment.person_id = None
            segment.assign_resolved_speaker(0, f"conversation:{case['id']}")
        return relabel(segments, None), []
    owner = speakers.get('me')
    label = {'labelled': owner, 'unlabelled': None, 'wrong': wrong_speaker(segments, owner)}[condition]
    return relabel(segments, label), list(people.values())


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
    def one(job: tuple[dict[str, Any], str, int]) -> dict[str, Any]:
        case, condition, repeat = job
        segments, people = case_segments(case, condition)
        prediction = run(f"{case['id']}-{condition}-{repeat}", case['owner'], case['lang'], people, segments)
        row = {
            'id': case['id'],
            'group': case['group'],
            'lang': case['lang'],
            'condition': condition,
            'repeat': repeat,
            'error': prediction['error'],
        }
        if prediction['error']:
            return row
        found = judge_claims(judge, case, prediction['memories'])
        keeps = len(case['keep'])
        return {
            **row,
            'keep_total': keeps,
            'trap_total': len(case['trap']),
            'dropped_true': [claim for i, claim in enumerate(case['keep']) if i not in found],
            'kept_wrong': [claim for i, claim in enumerate(case['trap']) if i + keeps in found],
            'proposed': run.proposed(),
        }

    jobs = [(case, condition, repeat) for repeat in range(repeats) for condition in CONDITIONS for case in cases]
    with ThreadPoolExecutor(workers) as pool:
        return list(pool.map(one, jobs))


def run_days(run: Any, days: list[Day], conditions: tuple[str, ...], workers: int) -> dict[str, Any]:
    predictions: dict[str, Any] = {}
    for condition in conditions:

        def one(job: tuple[Day, Any], condition: str = condition) -> tuple[str, dict[str, Any]]:
            day, conversation = job
            segments = transcript_segments(day, conversation)
            if condition != 'labelled':
                owner = next((s.speaker_id for s in segments if s.is_user), None)
                segments = relabel(segments, wrong_speaker(segments, owner) if condition == 'wrong' else None)
            people = [person.model_dump() for person in production_people(day)]
            return conversation.id, run(conversation.id, day.owner_name, 'en', people, segments)

        with ThreadPoolExecutor(workers) as pool:
            predictions[condition] = dict(pool.map(one, [(d, c) for d in days for c in d.conversations]))
    return predictions


def summarize(cases: list[dict[str, Any]]) -> dict[str, str]:
    """condition/group -> true claims recovered and other people's facts stored as the owner's."""
    totals: dict[str, list[int]] = {}
    for row in cases:
        for key in (row['condition'], f"{row['condition']}/{row['lang']}", f"{row['condition']}/{row['group']}"):
            t = totals.setdefault(key, [0, 0, 0, 0, 0])
            if row['error']:
                t[4] += 1
                continue
            t[0] += row['keep_total'] - len(row['dropped_true'])
            t[1] += row['keep_total']
            t[2] += len(row['kept_wrong'])
            t[3] += row['trap_total']
    return {
        key: f'recovered {a}/{b}, wrong {c}/{d}, errors {errors}'
        for key, (a, b, c, d, errors) in sorted(totals.items())
    }


def score_days(days: list[Day], table: dict[str, Any], judge: TrapJudge) -> dict[str, Any]:
    rows = [
        score_conversation(day, conversation, table[conversation.id], judge)
        for day in days
        for conversation in day.conversations
        if not table[conversation.id]['error']
    ]
    return {**aggregate(days, rows), 'errors': sum(bool(p['error']) for p in table.values())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    gateway.add_arguments(parser)
    parser.add_argument('--infer-owner', action='store_true', help='test owner inference on unlabelled inputs offline')
    parser.add_argument('--repeats', type=int, default=3, help='repetitions of every gate case')
    parser.add_argument('--conditions', nargs='*', default=list(DAY_CONDITIONS), help='labelled days to replay')
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(argv)
    # Never let a stray seam reach a real account.
    os.environ['CONVERSATION_LLM_INPUT_DEDUPE_ENABLED'] = 'false'
    os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = '/nonexistent'
    budget = gateway.budget_from_args(args, [args.model])
    endpoint = gateway.resolve_endpoint(args.provider, args.model, base_url=args.base_url, token_file=args.token_file)
    l1, judge_chat = Chat(endpoint, args.model), Chat(endpoint, args.model)
    extractor = gateway.BudgetedChat(endpoint, args.model, budget, chat=l1)
    judge = gateway.BudgetedChat(endpoint, args.model, budget, chat=judge_chat)
    days = load_days()
    with intake(extractor, infer_owner=args.infer_owner) as run:
        loaded = [c for name in CASE_FILES for c in json.loads(Path(__file__).with_name(name).read_text('utf-8'))]
        cases = run_cases(run, judge, loaded, args.repeats, args.workers)
        predictions = run_days(run, days, tuple(args.conditions), args.workers)
    trap_judge = TrapJudge(model=judge, model_name=args.model)
    scored: dict[str, Any] = {}
    for condition, table in predictions.items():
        scored[condition] = score_days(days, table, trap_judge)
    if budget.refused:
        raise SystemExit('budget refused a call; nothing written')
    conversations = sum(len(table) for table in predictions.values()) + len(cases)
    report = {
        'infer_owner': args.infer_owner,
        'model': args.model,
        'conversations': conversations,
        'errors': sum(bool(row['error']) for row in cases) + sum(d['errors'] for d in scored.values()),
        'l1_tokens': l1.tokens,
        'judge_tokens': judge_chat.tokens,
        'spend_cap_accounting': budget.summary(),
        'summary': summarize(cases),
        'days': scored,
        'predictions': predictions,
        'cases': cases,
    }
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return 1 if report['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
