"""Paired, synthetic model-call replay. Run from backend with a disposable local key.

ENCRYPTION_SECRET=$(openssl rand -hex 32) python -m evals.memory_accuracy.call_reuse

Counts request content and scripted response tokens with o200k_base. Excludes
transport framing and hidden reasoning. One scripted attempt per call, priced
at the gateway's default-tier rate card. No live calls or billed usage.
"""

import json
import logging
import os
from collections import Counter, defaultdict
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import tiktoken

from evals.memory_accuracy.reuse_accounting import aggregate
from llm_gateway.gateway import accounting, accounting_sink
from models.memory_evidence import ArtifactPreservationState, MemoryEvidence
from models.product_memory import MemoryItem
from models.transcript_segment import TranscriptSegment, Translation
from utils import memory_receipts
from utils.conversations import llm_input_dedupe as dedupe
from utils.conversations.transcript_for_llm import memory_transcript_from_segments
from utils.llm import ai_user_profile as profiles
from utils.llm import conversation_processing as notes
from utils.llm.conversation_prompt_context import ConversationPromptPrefix
from utils.llm.working_observations import extract_l1_memory_archive_items_from_text
from utils.memory import canonical_consolidation as intake


class Replay:
    def __init__(self, encoding):
        self.encoding = encoding
        self.counts = defaultdict(Counter)
        self.units = []
        self.attempts = []

    def capture(self, unit):
        self.units.append({'unit': len(self.units), **vars(unit)})

    def report(self):
        joined = aggregate(self.units, self.attempts)
        assert not joined['unmatched_attempts']
        by_lane = defaultdict(Counter)
        for group, counts in joined['groups'].items():
            assert not counts['incomplete_units'] and counts['completed'] == counts['units'], group
            by_lane[group.split('/')[1]].update(counts)
        for lane, counts in self.counts.items():
            assert by_lane[lane]['attempts'] == counts['calls']
            assert by_lane[lane]['uncached_input_tokens'] == counts['inputs']
            assert by_lane[lane]['output_tokens'] == counts['outputs']
            by_lane[lane].update(counts)  # Preserve the original replay fields.
        return by_lane

    def reply(self, lane, messages, content):
        def tokens(text):
            return len(self.encoding.encode_ordinary(text))

        inputs = 0
        for message in messages:
            value = message['content'] if isinstance(message, dict) else message[1]
            inputs += tokens(value) if isinstance(value, str) else sum(tokens(block['text']) for block in value)
        outputs = tokens(content)
        self.counts[lane].update(calls=1, inputs=inputs, outputs=outputs)
        headers = {}
        memory_receipts.attach_request(lane.replace('-', '_'), headers)
        context = accounting.AccountingContext.create(
            request_id=headers['X-Omi-Request-Id'],
            caller='backend',
            user_uid=None,
            feature=lane,
            api_surface='openai_chat_completions',
            payer='omi',
        )
        attempt = accounting.AttemptTrace().record(
            provider='openai',
            configured_model='gpt-6-luna',
            lane_id='omi:auto:' + lane,
            route_artifact_id=None,
            fallback_reason=None,
            retry_ordinal=1,
            outcome='success',
            error_class='none',
            metadata=accounting.ProviderResponseMetadata(
                traffic_type='default',
                billable_usage_complete=True,
                usage=accounting.ProviderUsage(
                    prompt_tokens=inputs, uncached_input_tokens=inputs, output_tokens=outputs
                ),
            ),
        )
        self.attempts.append(
            accounting_sink.attempt_row(accounting.build_accounting_event(context, attempt), attempt, 1)
        )
        return SimpleNamespace(content=content)

    def notes(self, uid, index, quote):
        # Distinct one-shot routes. Each fixture exercises one of them.
        v3 = index % 2 == 0
        lane = 'conversation-v3-summary' if v3 else 'conv-structure'
        started = datetime(2026, 10, 23, 15, tzinfo=timezone.utc)
        turns = []

        async def invoke(messages):
            turns.append(messages)
            return self.reply(
                lane,
                messages,
                json.dumps(
                    {
                        'title': 'Walks',
                        'overview': quote,
                        'emoji': '📝',
                        'category': 'personal',
                        'sections': [],
                        'action_items': [],
                        'events': [],
                    },
                    ensure_ascii=False,
                ),
            )

        model = SimpleNamespace(ainvoke=invoke, bind=lambda **kwargs: model)
        with (
            memory_receipts.observe(lane) as unit,
            patch.object(notes, 'isolated_notes_model', nullcontext),
            patch.object(notes, 'get_llm', return_value=model) as structure,
            patch.object(notes.v3_models, 'notes_client', return_value=model) as summary,
            notes.v3_models.notes_mode(uid) if v3 else nullcontext(),
        ):
            result = notes.get_conversation_notes(
                ConversationPromptPrefix(f'voice-{index}', 'FULL TRANSCRIPT\n' + quote),
                started_at=started,
                language_code='en',
                output_language_code='en',
                tz='UTC',
                task_intelligence_capture=False,
                people=[],
            )
            unit.quality = 'fixture_pass'
        assert (structure.call_count, summary.call_count) == ((0, 1) if v3 else (1, 0))
        assert len(turns) == 1 and result.title == 'Walks'
        return turns, result

    def voice(self, uid, index, quote):
        segment = TranscriptSegment(id='s', text=quote, is_user=True, start=0, end=12)
        conversation = SimpleNamespace(id=f'voice-{index}', sync_content_revision=1)
        feedback = ('Prior rejected claim',) if index % 2 else ()
        risk = ['credential'] if index % 7 == 0 else []
        saved = {}
        result = None
        for repeat in (False, True):
            if repeat:
                segment.translations = [Translation(lang='fr', text='Traduction')]
                if index % 5 == 0:
                    feedback = ('Updated rejection',)
            text = memory_transcript_from_segments([segment], user_name='Owner', people=[])
            prefix = ConversationPromptPrefix(conversation.id, 'FULL TRANSCRIPT\n' + text)
            inputs = dict(prefix=prefix, segments=[segment], rejected_examples=feedback, user_name='Owner')
            # Rotate the compatible checkpoint key mode on half of the
            # repeats, in both directions. Keep the prompt and routing fixed.
            stable = bool(index % 2) ^ (repeat and (index // 2) % 2 == 1)
            with memory_receipts.observe('memory-l1') as unit:
                with (
                    patch.object(dedupe, '_stored', return_value=saved),
                    patch.object(dedupe, 'noise_skip_enabled', return_value=stable),
                ):
                    digest, hit = dedupe.l1_input(uid, conversation, inputs)
                if hit:
                    assert repeat and index % 5
                    continue
                item = {
                    'text': quote,
                    'class': 'general',
                    'evidence_quotes': [quote],
                    'risk_flags': risk,
                    'speaker_label': 'speaker_0',
                    'confidence': 'high',
                }
                response = json.dumps({'items': [item]}, ensure_ascii=False)
                model = Mock()
                model.invoke.side_effect = lambda messages: self.reply('memory-l1', messages, response)
                result = extract_l1_memory_archive_items_from_text(
                    uid=uid,
                    source_id=conversation.id,
                    source_type='voice_transcript',
                    text=text,
                    user_name='Owner',
                    prompt_prefix=prefix,
                    rejected_memory_examples=feedback,
                    strict=True,
                    persist_route_outcomes=False,
                    llm=model,
                )
                assert len(result) == 1 and result[0].user_id == uid and result[0].evidence_quotes == [quote]
                assert (result[0].archive_class.value == 'sensitive') == bool(risk)
                saved[dedupe.L1_HASH] = digest
                unit.quality = 'fixture_pass'
        return result

    def profile(self, uid, index, quote):
        fresh = '- ' + quote
        edited = index % 3 == 0
        past = '- Previous fact' if index % 3 == 1 else fresh

        def invoke(messages):
            output = past if edited and 'PAST PROFILES' in messages[1][1] else fresh
            return self.reply('memories', messages, output)

        model = SimpleNamespace(bind=lambda **kwargs: SimpleNamespace(invoke=invoke))
        with patch.object(profiles, 'get_llm', return_value=model):
            result = profiles.synthesize_ai_user_profile(
                uid, profiles.ProfileSources(memories=[quote]), past_profiles=[past], latest_past_user_edited=edited
            )
        assert result and result.profile_text == fresh
        return result

    def route(self, uid, index, quote):
        items = [
            MemoryItem.model_construct(
                uid=uid,
                memory_id=key,
                content=quote + key,
                sensitivity_labels=[],
                subject_entity_id=None,
                promotion=None,
                evidence=[
                    MemoryEvidence(
                        evidence_id='ev_' + key,
                        source_id=f'voice-{index}',
                        source_type='conversation',
                        source_version='v1',
                        artifact_preservation=ArtifactPreservationState.preserved,
                    )
                ],
            )
            for key in ('a', 'b')
        ]

        def invoke(messages):
            ids = [row['memory_id'] for row in json.loads(messages[-1]['content'])]
            rows = [{'source_memory_id': key, 'route': 'archive' if key == 'a' else 'reject'} for key in ids]
            if len(ids) == 2:
                if index % 4 == 0:
                    rows[1]['source_memory_id'] = 'foreign'
                elif index % 4 != 1:
                    rows[1]['evidence_ids'] = ['ev_a']
            return self.reply('memory-l2', messages, json.dumps({'decisions': rows}))

        with memory_receipts.observe('memory-l2', intake_size=len(items)) as unit:
            decisions = intake.plan_observation_intake(items, llm=SimpleNamespace(invoke=invoke))
            unit.quality = 'fixture_pass'
        assert [(d.source_memory_id, d.route) for d in decisions] == [('a', 'archive'), ('b', 'reject')]
        return decisions


def main():
    logging.disable(logging.WARNING)
    encoding = tiktoken.get_encoding('o200k_base')
    control, candidate = Replay(encoding), Replay(encoding)
    matches = 0
    for i in range(300):
        uid = f'synthetic-{i}'
        phrase = ['I plan walks', 'Yo planeo paseos', '散歩を計画します', 'Je prévois des promenades'][i % 4]
        quote = ((phrase + ' ') * (1, 5, 20)[(i // 4) % 3]) + str(i)
        pairs = []
        for arm, enabled in ((control, 'false'), (candidate, 'true')):
            start = len(arm.units)
            with (
                patch.object(memory_receipts, '_emit', arm.capture),
                patch.dict(
                    os.environ,
                    OMI_SHAPED_AGENT_MODE='on',
                    MEMORY_MODEL_CALL_REUSE_ENABLED=enabled,
                    CONVERSATION_LLM_INPUT_DEDUPE_ENABLED='true',
                ),
            ):
                pairs.append(
                    (
                        arm.notes(uid, i, quote),
                        arm.voice(uid, i, quote),
                        arm.profile(uid, i, quote),
                        arm.route(uid, i, quote),
                    )
                )
            # Each arm must emit the same five operation receipts, even on a zero-call hit.
            assert [u['lane'] for u in arm.units[start:]] == [
                'conversation-v3-summary' if i % 2 == 0 else 'conv-structure',
                'memory-l1',
                'memory-l1',
                'memories',
                'memory-l2',
            ]
            assert all(u['enabled'] == (enabled == 'true') for u in arm.units[start:])
        if pairs[0] != pairs[1]:
            raise AssertionError(f'paired output mismatch at fixture {i}')
        matches += 1
    for lane, counts in control.counts.items():
        if lane in ('conv-structure', 'conversation-v3-summary'):
            assert candidate.counts[lane] == counts
            continue
        assert all(candidate.counts[lane][key] < counts[key] for key in ('calls', 'inputs', 'outputs'))
    # 300 first calls, then only the 60 changed rejections. Half of the
    # other 240 repeats need compatibility across checkpoint modes.
    assert candidate.counts['memory-l1']['calls'] == 360
    print(
        json.dumps(
            {
                'pairs': 300,
                'quality_matches': matches,
                'scripted_rate_cards': sorted({row['rate_card_id'] for row in control.attempts + candidate.attempts}),
                'off': control.report(),
                'on': candidate.report(),
            },
            indent=2,
        )
    )


if __name__ == '__main__':
    main()
