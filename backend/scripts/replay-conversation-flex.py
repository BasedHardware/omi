#!/usr/bin/env python3
"""Run the offline synthetic Standard/Flex transport and receipt replay."""

import argparse
import asyncio
import json
import os
import random
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from llm_gateway.gateway import executor
from llm_gateway.gateway.accounting import AttemptTrace, openai_usage_from_response
from llm_gateway.gateway.auth import ServiceCaller
from llm_gateway.gateway.config_loader import load_gateway_config
from llm_gateway.gateway.credentials import build_omi_managed_credential_context
from llm_gateway.gateway.errors import GatewayProviderFailureError
from llm_gateway.gateway.executor import ProviderRegistry, execute_chat_completion, provider_request_for
from llm_gateway.gateway.providers import OpenAICompatibleChatCompletionProvider, fake_success_response
from llm_gateway.gateway.resolver import resolve_chat_completion_route
from llm_gateway.gateway.schemas import FailureClass
from testing.hermetic_network import block_local_redis, block_outbound_network
from utils.conversations.v3 import outline
from utils.llm.notes_output import NotesOutput

OUTLINE = 'conversation-v3-outline'
SUMMARY = 'conversation-v3-summary'
FIXTURE_REVISION = 'synthetic-v1'
BUDGET_MS = {OUTLINE: 110_000, SUMMARY: 147_000}
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
PUBLICATION_LIMIT_MS = 2 * 60 * 60 * 1000
SCENARIOS = ('ordinary', 'open_race', 'late_append', 'overlap', 'timeout', '429')
PHRASES = (
    ('Valve inspection', 'Morgan will inspect valve', 'Shipping review', 'Sam will review shipment'),
    ('Inspección de válvula', 'Morgan revisará la válvula', 'Revisión de envío', 'Sam revisará el envío'),
    ('Contrôle de vanne', 'Morgan vérifiera la vanne', 'Revue des expéditions', 'Sam vérifiera le colis'),
)
DETAIL = (
    'The morning shift checked the log before the handoff.',
    'El turno de mañana consultó el registro antes del relevo.',
    'L’équipe du matin a consulté le journal avant la relève.',
)


@dataclass(frozen=True)
class Fixture:
    number: int
    lane: str
    scenario: str
    tags: tuple[str, ...]
    # Each topic has a title, a verifiable ownership statement and its transcript lines.
    topics: tuple

    def lines(self, revision):
        lines = [text for _, _, topic_lines in self.topics for text in topic_lines]
        if self.scenario == 'late_append' and revision == 1:
            return lines[:-1]
        return lines

    def boundaries(self):
        return [1 + len(self.topics[0][2])] if len(self.topics) > 1 else []

    def group(self, revision):
        lines = []
        for index, text in enumerate(self.lines(revision)):
            offset = index // 2 if self.scenario == 'overlap' else index * 3
            start = START + timedelta(seconds=offset)
            lines.append(
                {
                    'text': text,
                    'start': start,
                    'end': start + timedelta(seconds=2),
                    'speaker': f'S{index % 2 + 1}',
                    'conversation_id': 'synthetic',
                }
            )
        return {'lines': lines, 'end': lines[-1]['end']}

    def messages(self, revision):
        if self.lane == OUTLINE:
            messages = outline.messages(self.group(revision), timezone.utc)
            return [{'role': 'user' if role == 'human' else role, 'content': text} for role, text in messages]
        return [
            {'role': 'system', 'content': 'Summarize the transcript as JSON with a title and a grounded overview.'},
            {'role': 'user', 'content': '\n'.join(self.lines(revision))},
        ]

    def scripted_output(self, revision):
        facts = [fact for _, fact, _ in self.topics if fact in self.lines(revision)]
        if self.lane == SUMMARY:
            return {'title': self.topics[0][0], 'overview': ' '.join(facts)}
        starts = [1, *self.boundaries()]
        return {
            'conversations': [
                {'first_line': start, 'title': title, 'line': fact if fact in facts else '', 'kind': 'conversation'}
                for start, (title, fact, _) in zip(starts, self.topics)
                if start <= len(self.lines(revision))
            ]
        }


def fixtures(lane):
    for number in range(300):
        scenario = SCENARIOS[number % len(SCENARIOS)]
        size = (number // 6) % 2
        language = (number // 12) % len(PHRASES)
        tags = [('short', 'long')[size]]
        if language:
            tags.append('multilingual')
        if scenario != 'ordinary':
            tags.append(scenario)
        if lane == OUTLINE and scenario in {'open_race', 'ordinary'}:
            tags.append('foreground')
        title, task, other_title, other_task = PHRASES[language]
        case_ref = f'{number + 1:03d}'
        first = f'{task} {case_ref}.'
        second = f'{other_task} {case_ref}.'
        fill = tuple(
            f'{DETAIL[language]} [{index + 1}]' for index in range(75 + number % 41 if size else 1 + number % 4)
        )
        topics = [(title, first, (title, first, *fill))]
        if scenario in {'late_append', 'overlap', 'timeout'} or size:
            topics.append((other_title, second, (other_title, *fill, second)))
        yield Fixture(number, lane, scenario, tuple(tags), tuple(topics))


@dataclass
class Attempt:
    tier: str
    stream: bool
    model: str
    outcome: str
    duration_ms: int
    usage: dict | None
    gateway_usage_status: str | None = None


def usage_dict(usage):
    return {
        'prompt_tokens': usage.prompt_tokens,
        'completion_tokens': usage.output_tokens,
        'prompt_tokens_details': {
            'cached_tokens': usage.cached_input_tokens,
            'cache_write_tokens': usage.cache_write_tokens,
        },
    }


def sum_reported_usage(attempts):
    usage = [attempt.usage for attempt in attempts if attempt.usage is not None]
    return {
        'prompt_tokens': sum(item['prompt_tokens'] for item in usage),
        'completion_tokens': sum(item['completion_tokens'] for item in usage),
        'prompt_tokens_details': {
            key: sum(item['prompt_tokens_details'][key] for item in usage)
            for key in ('cached_tokens', 'cache_write_tokens')
        },
    }


@dataclass
class LocalProvider:
    """The mock upstream emits protocol responses and fixture counters in memory."""

    fixture: Fixture
    attempts: list[Attempt] = field(default_factory=list)
    provider_messages: dict = field(default_factory=dict)
    events: list[str] = field(default_factory=list)
    elapsed_ms: int = 0

    def record_attempt(self, tier, stream, model, outcome, duration_ms):
        self.attempts.append(Attempt(tier, stream, model, outcome, duration_ms, None))
        self.elapsed_ms += duration_ms

    async def advance_retry_clock(self, seconds):
        self.elapsed_ms += round(seconds * 1000)

    async def complete(self, config, credentials, revision, *, flex=False, stream=False, foreground=False):
        lane = self.fixture.lane
        request_lane = f'{lane}-open' if foreground and lane == SUMMARY else lane
        messages = self.fixture.messages(revision)
        resolved = resolve_chat_completion_route(
            config,
            {
                'model': f'omi:auto:{request_lane}',
                'messages': messages,
                'stream': stream,
                **({'stream_options': {'include_usage': True}} if stream else {}),
            },
        )
        primary = executor.selected_serving_route(resolved).primary
        trace = AttemptTrace()
        start = len(self.attempts)

        async def upstream(request):
            body = json.loads(request.content)
            if body['model'] != primary.model:
                raise RuntimeError('replay changed model')
            self.provider_messages.setdefault(revision, []).append(body['messages'])
            tier = body.get('service_tier', 'standard')
            scenario = self.fixture.scenario
            timeout = round(request.extensions['timeout']['read'] * 1000)
            if tier == 'flex' and scenario == 'timeout':
                self.record_attempt(tier, stream, body['model'], 'timeout', timeout)
                raise httpx.ReadTimeout('scripted timeout', request=request)
            if tier == 'flex' and scenario == '429':
                self.record_attempt(tier, stream, body['model'], 'receipt_free_429', 1)
                retry_after = '90' if (self.fixture.number // 6) % 2 else '1'
                return httpx.Response(429, headers={'Retry-After': retry_after})
            content = json.dumps(self.fixture.scripted_output(revision), ensure_ascii=False)
            receipt = {
                'prompt_tokens': len(json.dumps(messages, ensure_ascii=False).split()),
                'completion_tokens': len(content.split()),
                'prompt_tokens_details': {'cached_tokens': 0, 'cache_write_tokens': 0},
            }
            receipt['total_tokens'] = receipt['prompt_tokens'] + receipt['completion_tokens']
            self.record_attempt(tier, stream, body['model'], 'success', 400 if tier == 'flex' else 100)
            reply = {**fake_success_response(primary, content=content), 'usage': receipt, 'service_tier': tier}
            if not stream:
                return httpx.Response(200, json=reply)
            chunks = [
                {'choices': [{'delta': {'content': content}, 'finish_reason': 'stop'}]},
                {'choices': [], 'usage': receipt, 'model': primary.model, 'service_tier': tier},
            ]
            return httpx.Response(200, content=''.join(f'data: {json.dumps(chunk)}\n\n' for chunk in chunks))

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream), trust_env=False) as client:
            provider = OpenAICompatibleChatCompletionProvider(
                api_key_env='OMI_SYNTHETIC_REPLAY_KEY', base_url='https://replay.invalid/v1', http_client=client
            )
            if stream:
                return await self.stream(provider, resolved, primary, credentials)
            try:
                with (
                    patch.object(executor, 'monotonic', lambda: self.elapsed_ms / 1000),
                    patch.object(executor, 'sleep_for_provider_retry', self.advance_retry_clock),
                ):
                    result = await execute_chat_completion(
                        resolved,
                        credentials,
                        ProviderRegistry({'openai': provider}),
                        attempt_trace=trace,
                        background_flex_budget_ms=BUDGET_MS[lane] if flex else None,
                    )
                return result.response['choices'][0]['message']['content']
            except GatewayProviderFailureError as error:
                if error.failure_class != FailureClass.TIMEOUT_BEFORE_OUTPUT:
                    raise
                return None
            finally:
                for attempt, record in zip(self.attempts[start:], trace.attempts, strict=True):
                    attempt.gateway_usage_status = record.usage_status.value
                    if record.usage is not None:
                        attempt.usage = usage_dict(record.usage)

    async def stream(self, provider, resolved, primary, credentials):
        chunks = [
            part
            async for part in provider.stream_chat_completion(
                provider_request_for(resolved, primary),
                provider_ref=primary,
                credentials=credentials,
                timeout_ms=30_000,
            )
        ]
        packets = [json.loads(line[6:]) for line in b''.join(chunks).decode().splitlines() if line.startswith('data: ')]
        metadata = openai_usage_from_response(packets[-1])
        if metadata.usage is None:
            raise RuntimeError('scripted stream did not report usage')
        self.attempts[-1].usage = usage_dict(metadata.usage)
        self.attempts[-1].gateway_usage_status = 'confirmed'
        return ''.join(choice['delta'].get('content', '') for packet in packets for choice in packet['choices'])


def grade(fixture, output, revision):
    """Grade the synthetic fixture facts without transport, tier or arm metadata."""
    facts = [fact for _, fact, _ in fixture.topics if fact in fixture.lines(revision)]
    try:
        if fixture.lane == SUMMARY:
            notes = NotesOutput.model_validate_json(output)
            observed = notes.overview
            schema_ok = bool(notes.title and notes.overview)
            extra = {}
        else:
            entries = outline.parse(output, fixture.group(revision))
            names = [entry['title'] for entry in entries]
            observed = ' '.join(entry['line'] for entry in entries)
            schema_ok = True
            extra = {
                'boundaries': [entry['first_line'] for entry in entries[1:]],
                'title_ok': names == [title for title, _, _ in fixture.topics],
            }
    except (TypeError, ValueError, KeyError):
        return {
            'schema_ok': False,
            'grounded': False,
            'critical_errors': 0,
            **({'boundaries': [], 'title_ok': False} if fixture.lane == OUTLINE else {}),
        }
    return {
        'schema_ok': schema_ok,
        'grounded': observed == ' '.join(facts),
        'critical_errors': int(bool(observed) and observed != ' '.join(facts)),
        **extra,
    }


async def replay_arm(config, credentials, fixture, *, flex):
    upstream = LocalProvider(fixture)
    is_outline = fixture.lane == OUTLINE
    foreground_ms = None
    revision = 1

    async def call(*, background, foreground=False):
        return await upstream.complete(
            config,
            credentials,
            revision,
            flex=flex and background,
            stream=is_outline and not (flex and background),
            foreground=foreground,
        )

    # Model the event order in this runner. The backend's transaction and builder
    # probes independently assert these behaviors against the production code.
    output = await call(background=True)
    if flex and fixture.scenario == 'timeout':
        attempts = [(a.tier, a.outcome) for a in upstream.attempts]
        if is_outline:
            if output is not None or attempts != [('flex', 'timeout')]:
                raise RuntimeError('scoped timeout did not end the background dispatch')
        # A background summary spends its Standard reserve after a Flex timeout (FLEX_TIMEOUT_STANDARD_LANES).
        elif output is None or attempts != [('flex', 'timeout'), ('standard', 'success')]:
            raise RuntimeError('summary Flex timeout did not recover on Standard')
    published = []
    if fixture.scenario in {'open_race', 'late_append'}:
        upstream.events.append('superseded_revision' if fixture.scenario == 'late_append' else 'superseded_open')
        revision += int(fixture.scenario == 'late_append')
        lap = upstream.elapsed_ms
        output = await call(background=fixture.scenario == 'late_append', foreground=fixture.scenario == 'open_race')
        foreground_ms = upstream.elapsed_ms - lap
    elif is_outline and output is None:
        # The timed-out background dispatch has ended. Model a later explicit
        # detail open, which recovers the uncached fallback even with summary gating off.
        published.append((revision, 'deterministic_fallback'))
        upstream.events.extend(('deterministic_fallback', 'detail_open_standard_recovery'))
        output = await call(background=False, foreground=True)
        if output is not None:
            published.append((revision, 'model'))
    elif 'foreground' in fixture.tags:
        # Separate foreground read on the eligible outline cohort using Standard.
        lap = upstream.elapsed_ms
        output = await call(background=False, foreground=True)
        foreground_ms = upstream.elapsed_ms - lap
    if output is not None and not published:
        published.append((revision, 'model'))
    model_publications = [source for source, origin in published if origin == 'model']
    models = {attempt.model for attempt in upstream.attempts}
    if len(models) != 1:
        raise RuntimeError('multiple models in a replay arm')
    return (
        upstream,
        output,
        revision,
        {
            'model': models.pop(),
            'missed_promotions': int(
                not model_publications
                and (fixture.scenario == 'open_race' or (is_outline and fixture.scenario == 'timeout'))
            ),
            'duplicate_publications': len(model_publications) - len(set(model_publications)),
            'due_extractions_pending': int(not published),
            'deadline_met': bool(published) and upstream.elapsed_ms <= PUBLICATION_LIMIT_MS,
            **({'foreground_ms': foreground_ms} if 'foreground' in fixture.tags else {}),
            'usage': sum_reported_usage(upstream.attempts),
            'usage_complete': all(attempt.usage is not None for attempt in upstream.attempts),
            'attempts': [vars(attempt) for attempt in upstream.attempts],
            'synthetic_events': upstream.events,
        },
    )


async def run(lane, destination):
    credentials = build_omi_managed_credential_context(ServiceCaller(name='backend'))
    config = load_gateway_config(prod_mode=True)
    rng = random.Random(8137)
    counts = Counter()

    with (
        block_outbound_network(),
        block_local_redis(),
        patch.dict(
            os.environ,
            {
                executor.OUTLINE_FLEX_SWITCH: 'on',
                executor.SUMMARY_FLEX_SWITCH: 'on',
                executor.BACKGROUND_FLEX_SWITCH: 'on',
                executor.FLEX_FIRST_LANES_ENV_VAR: executor.OUTLINE_LANE,
                'OMI_SYNTHETIC_REPLAY_KEY': 'synthetic',
            },
        ),
        destination.open('x', encoding='utf-8') as out,
    ):
        for fixture in fixtures(lane):
            arms = [False, True]
            rng.shuffle(arms)
            records = {}
            prompts = {}
            for flex in arms:
                upstream, content, revision, record = await replay_arm(config, credentials, fixture, flex=flex)
                # The grader receives only the fixture, selected revision and output.
                records[flex] = {**grade(fixture, content, revision), **record}
                prompts[flex] = upstream.provider_messages
            for revision in prompts[False]:
                sent = prompts[False][revision] + prompts[True][revision]
                if any(messages != sent[0] for messages in sent[1:]):
                    raise RuntimeError('provider prompt mismatch across replay arms')
            if records[False]['model'] != records[True]['model']:
                raise RuntimeError('provider model mismatch across replay arms')
            candidate = records[True]['attempts']
            tiers = [attempt['tier'] for attempt in candidate]
            if 'flex' not in tiers or any(a['tier'] != 'standard' for a in records[False]['attempts']):
                raise RuntimeError('scoped Flex or Standard control did not dispatch')
            if fixture.scenario == '429':
                flex_attempts = 1 if (fixture.number // 6) % 2 else 2
                if tiers != ['flex'] * flex_attempts + ['standard']:
                    raise RuntimeError('receipt-free 429 did not preserve the Standard reserve')
            row = {
                'id': f'{FIXTURE_REVISION}-{lane}-{fixture.number:03d}',
                'lane': lane,
                'tags': fixture.tags,
                'evidence': 'synthetic_transport_and_lifecycle_model',
                **({'expected_boundaries': fixture.boundaries()} if lane == OUTLINE else {}),
                'baseline': records[False],
                'candidate': records[True],
            }
            out.write(json.dumps(row) + '\n')
            counts.update(fixture.tags)
    print(json.dumps({'lane': lane, 'pairs': 300, 'fixture_revision': FIXTURE_REVISION, 'tags': dict(counts)}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('lane', choices=BUDGET_MS)
    parser.add_argument('receipts', type=Path)
    args = parser.parse_args()
    asyncio.run(run(args.lane, args.receipts))


if __name__ == '__main__':
    main()
