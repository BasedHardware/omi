"""Default-on owner grounding and personal-memory hygiene. All examples are synthetic."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import google.auth.credentials  # noqa: F401

from config import conversations_v3 as v3_config
from utils.conversations import quality_levers, quality_text
from utils.conversations.v3 import outline
from utils.llm.conversation_prompt_context import ConversationPromptPrefix

SWITCHES = (v3_config.OWNER_PERSPECTIVE_GUARD_ENV, v3_config.MEMORY_HYGIENE_ENV)
START = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def default_switches(monkeypatch):
    for name in SWITCHES:
        monkeypatch.delenv(name, raising=False)


def seg(text, *, start=0.0, speaker='SPEAKER_00', speaker_id=None, is_user=False, provenance=True):
    sid = int(speaker.split('_')[-1]) if speaker_id is None and speaker.startswith('SPEAKER_') else (speaker_id or 0)
    row = {'text': text, 'start': start, 'end': start + 1, 'speaker': speaker, 'speaker_id': sid, 'is_user': is_user}
    if is_user and provenance:
        row.update(
            {
                'speaker_identity_status': 'user',
                'speaker_match_source': 'conversation_voice',
                'speaker_label_source': 'final',
            }
        )
    return row


def line(text, seconds, *, speaker='SPEAKER_01', is_user=False, provenance=True):
    at = START + timedelta(seconds=seconds)
    return {
        'start': at,
        'end': at + timedelta(seconds=1),
        'text': text,
        'speaker': 'ME' if is_user else speaker,
        'conversation_id': 'synthetic-recording',
        'segment': seg(text, start=seconds, speaker=speaker, is_user=is_user, provenance=provenance),
    }


def group(*lines):
    return {'lines': list(lines), 'end': lines[-1]['end']}


def test_owner_state_requires_positive_owner_provenance():
    assert (
        quality_text.owner_state([seg('a', speaker='SPEAKER_01'), seg('b', speaker='SPEAKER_00', is_user=True)])
        == quality_text.OWNER_PRESENT
    )
    # Contradictory cluster (same speaker_id has both owner and non-owner) fails closed.
    assert quality_text.owner_state([seg('a'), seg('b', is_user=True)]) == quality_text.OWNER_UNIDENTIFIED
    # Raw/legacy or carried is_user=True without positive provenance never authorizes owner perspective.
    assert quality_text.owner_state([seg('a', is_user=True, provenance=False)]) == quality_text.OWNER_UNIDENTIFIED
    carried = dict(seg('b', is_user=True), speaker_label_source='carried')
    assert quality_text.owner_state([carried]) == quality_text.OWNER_UNIDENTIFIED
    manual = dict(seg('c', is_user=True, provenance=False), speaker_label_source='manual')
    assert quality_text.owner_state([manual]) == quality_text.OWNER_PRESENT
    assert quality_text.owner_state([seg('a'), SimpleNamespace(is_user=None)]) == quality_text.OWNER_UNIDENTIFIED
    assert quality_text.owner_state([]) == quality_text.OWNER_UNIDENTIFIED


def test_placeholder_titles():
    for title in ('Recording · 9:41 AM', 'Unclear fragments', 'Fragmentary audio', 'Japanese speech fragments',
                  'Norwegian sign-offs', 'Untitled', 'Conversation'):  # fmt: skip
        assert quality_text.placeholder_title(title), title
    for title in ('Friday supplier replacement', 'Japanese lesson plan review', 'Beta launch checklist'):
        assert not quality_text.placeholder_title(title), title


@pytest.mark.parametrize('value', ['0', 'false', 'off'])
def test_kill_switches_restore_legacy_paths(monkeypatch, value):
    monkeypatch.setenv(v3_config.SURGICAL_COHESION_ENV, 'off')
    monkeypatch.setenv('CONVERSATIONS_V3_SITDOWN_AT_DEFAULT', 'off')
    for name in SWITCHES:
        monkeypatch.setenv(name, value)

    def unexpected_read(*args, **kwargs):
        pytest.fail('disabled memory hygiene performed a read')

    monkeypatch.setattr(quality_levers.memories_db, 'get_non_filtered_memories', unexpected_read)
    gate = quality_levers.MemoryGate('synthetic', 'current', object(), canonical_reader=unexpected_read)
    for content, subject in [('one two three', 'third_party'), ('one two three', 'user')]:
        assert not gate.drop({'content': content}, subject)
    conversation = {'v3_derived': True, 'transcript_segments': [seg('sample')]}
    assert quality_levers.notes_inputs(conversation) == {}
    assert quality_levers.synthesized_title(conversation, 'Unclear fragments', 'Beta checklist') == 'Unclear fragments'
    stretch = group(line('one two three', 0))
    assert outline.messages(stretch, timezone.utc) == [
        ('system', outline.SYSTEM_PROMPT.replace('{silence_boundary}', 'Five minutes')),
        ('human', 'Stretch 09:00 to 09:00.\n\nTranscript:\n[L1 09:00] SPEAKER_01: one two three'),
    ]
    assert outline.messages(stretch, timezone.utc, cache_prefix=True) == [
        ('system', outline.outline_cache_prefix()),
        ('system', outline.HARD_BOUNDARY_RULE.replace('{silence_boundary}', 'Five minutes')),
        ('human', 'Transcript:\n[L1 09:00] SPEAKER_01: one two three\n\nStretch 09:00 to 09:00.'),
    ]


def test_default_owner_rules_ride_the_volatile_outline_message(monkeypatch):
    for is_user, expected in [
        (False, 'Never write "you"'),
        (True, 'ME lines are the wearer'),
    ]:
        stretch = group(line('one two three', 0, is_user=is_user))
        for cache_prefix in (False, True):
            monkeypatch.delenv(v3_config.OWNER_PERSPECTIVE_GUARD_ENV, raising=False)
            messages = outline.messages(stretch, timezone.utc, cache_prefix=cache_prefix)
            monkeypatch.setenv(v3_config.OWNER_PERSPECTIVE_GUARD_ENV, '0')
            legacy = outline.messages(stretch, timezone.utc, cache_prefix=cache_prefix)
            assert expected in messages[-2][1]
            assert '"the owner"' in messages[-2][1]
            assert messages[-2][1].startswith(legacy[-2][1] + '\n')
            assert messages[:-2] == legacy[:-2] and messages[-1] == legacy[-1]


def test_mixed_speaker_cluster_binds_only_positive_segment_ids():
    segments = [
        dict(seg('one', is_user=True, speaker='SPEAKER_00'), id='turn-one'),
        dict(seg('two', speaker='SPEAKER_01'), id='turn-two'),
        dict(seg('three', is_user=True, speaker='SPEAKER_00'), id='turn-three'),
        dict(seg('carried', is_user=True, speaker='SPEAKER_02', provenance=False), id='turn-carried'),
    ]
    rule = quality_levers.notes_inputs({'transcript_segments': segments})['quality_rules']
    assert 'turn-one, turn-three' in rule
    assert 'turn-two' not in rule
    assert 'turn-carried' not in rule


def test_short_solo_manual_note_is_written_as_the_owners_own_note():
    note = [dict(seg('remind me to call an exterminator tomorrow at nine'), speaker_identity_status='no_match')]
    self_rule = quality_text.notes_owner_rule(quality_text.OWNER_SELF_NOTE)
    unidentified = quality_text.notes_owner_rule(quality_text.OWNER_UNIDENTIFIED)
    rules = lambda **fields: quality_levers.notes_inputs({'transcript_segments': note, **fields})['quality_rules']
    assert rules(manual_end=True).startswith(self_rule)
    # An automatic capture, a second voice, an explicit non-owner label or a long recording keeps neutral wording.
    assert rules(manual_end=False).startswith(unidentified)
    two_voices = [*note, seg('sure', speaker='SPEAKER_01')]
    assert quality_levers.notes_inputs({'transcript_segments': two_voices, 'manual_end': True})[
        'quality_rules'
    ].startswith(unidentified)
    labelled = [dict(note[0], speaker_identity_status='not_user')]
    assert quality_levers.notes_inputs({'transcript_segments': labelled, 'manual_end': True})[
        'quality_rules'
    ].startswith(unidentified)
    lecture = [seg(' '.join(['word'] * 200))]
    assert quality_levers.notes_inputs({'transcript_segments': lecture, 'manual_end': True})[
        'quality_rules'
    ].startswith(unidentified)


def test_title_synthesis_replaces_only_stale_generated_titles():
    v3 = SimpleNamespace(v3_derived=True, user_title='')
    assert quality_levers.synthesized_title(v3, 'Unclear fragments', 'Beta launch checklist') == 'Beta launch checklist'
    assert quality_levers.synthesized_title(v3, 'Recording · 9:41', 'Untitled') == 'Recording · 9:41'
    assert quality_levers.synthesized_title(v3, 'Release plan', 'Beta launch checklist') == 'Release plan'
    edited = SimpleNamespace(v3_derived=True, user_title='Unclear fragments')
    assert quality_levers.synthesized_title(edited, 'Unclear fragments', 'Beta launch') == 'Unclear fragments'
    locked = {'v3_derived': True, 'title_locked': True}
    assert quality_levers.synthesized_title(locked, 'Unclear fragments', 'Beta launch') == 'Unclear fragments'
    legacy = SimpleNamespace(v3_derived=None, user_title='')
    assert quality_levers.synthesized_title(legacy, 'Unclear fragments', 'Beta launch') == 'Unclear fragments'
    row = {'v3_derived': True, 'structured': {'title': 'Recording · 9:41'}}
    assert quality_levers.synthesized_title(row, 'Recording · 9:41', 'Beta launch') == 'Beta launch'


class _CaptureModel:
    model_name = 'openai/gpt-5.6-luna'

    def __init__(self):
        self.messages = None

    async def ainvoke(self, messages):
        self.messages = messages
        return SimpleNamespace(
            content='{"title":"Beta launch","overview":"o","emoji":"📝","category":"work","sections":[],'
            '"action_items":[],"events":[]}'
        )


def _notes_messages(monkeypatch, **extra):
    from utils.llm import conversation_processing, notes_packet

    monkeypatch.setattr(notes_packet, 'notes_prompt_time', lambda: START)

    @asynccontextmanager
    async def passthrough(model):
        yield model

    monkeypatch.setattr(conversation_processing, 'isolated_notes_model', passthrough)
    monkeypatch.setenv('OMI_SHAPED_AGENT_MODE', 'on')
    model = _CaptureModel()
    monkeypatch.setattr(conversation_processing, 'get_llm', lambda *a, **k: model)
    conversation_processing.get_conversation_notes(
        ConversationPromptPrefix(
            conversation_id='conv-synthetic',
            context='FULL TRANSCRIPT\nhello there',
            shaped_context='hello there',
            has_usable_content=True,
        ),
        started_at=START,
        language_code='en',
        output_language_code='en',
        tz='UTC',
        task_intelligence_capture=False,
        **extra,
    )
    return model.messages


@pytest.mark.parametrize('packet_mode', ['off', 'serve'])
@pytest.mark.parametrize('is_user,expected', [(False, 'never write second person'), (True, 'other speaker clusters')])
def test_notes_grounding_uses_volatile_packet(monkeypatch, packet_mode, is_user, expected):
    monkeypatch.setenv('NOTES_PACKET_V2_MODE', packet_mode)
    conversation = {'transcript_segments': [seg('one two three', is_user=is_user)]}
    baseline = _notes_messages(monkeypatch)
    ruled = _notes_messages(monkeypatch, **quality_levers.notes_inputs(conversation))
    assert ruled[0] == baseline[0]
    evidence = json.loads(next(m['content'] for m in ruled if '"capture_evidence"' in str(m.get('content'))))
    assert expected in evidence['writer_rules']
    monkeypatch.setenv(v3_config.OWNER_PERSPECTIVE_GUARD_ENV, 'off')
    assert _notes_messages(monkeypatch, **quality_levers.notes_inputs(conversation)) == baseline


def test_default_memory_gate_filters_before_reading_and_compares_recent_other_sources(monkeypatch):
    from models.product_memory import MemoryItemStatus, SourceState

    legacy_calls = []
    canonical_calls = []
    client = object()

    def recent_canonical(uid, *, db_client, limit):
        canonical_calls.append((uid, db_client, limit))
        return iter(
            [
                SimpleNamespace(
                    content='The User has a dentist appointment',
                    subject_entity_id='owner',
                    predicate='appointment',
                    arguments={'day': 'Tuesday', 'time': '3'},
                    status=MemoryItemStatus.active,
                    source_state=SourceState.active,
                    superseded_by=None,
                    canonical_memory_id=None,
                    visibility='private',
                    promotion={},
                    evidence=[SimpleNamespace(source_type='conversation', source_id='canonical-prev')],
                ),
                SimpleNamespace(
                    content='keeps a spare charger at work',
                    subject_entity_id='owner',
                    predicate=None,
                    arguments={},
                    status=MemoryItemStatus.active,
                    source_state=SourceState.active,
                    superseded_by=None,
                    canonical_memory_id=None,
                    visibility='private',
                    promotion={},
                    evidence=[SimpleNamespace(source_type='conversation', source_id='canonical-prev')],
                ),
                # Same conversation, rejected, or non-conversation rows are excluded from pool.
                SimpleNamespace(
                    content='same conversation canonical row',
                    subject_entity_id='owner',
                    predicate=None,
                    arguments={},
                    status=MemoryItemStatus.active,
                    source_state=SourceState.active,
                    superseded_by=None,
                    canonical_memory_id=None,
                    visibility='private',
                    promotion={},
                    evidence=[SimpleNamespace(source_type='conversation', source_id='current')],
                ),
                SimpleNamespace(
                    content='dismissed canonical memory row',
                    subject_entity_id='owner',
                    predicate=None,
                    arguments={},
                    status=MemoryItemStatus.active,
                    source_state=SourceState.active,
                    superseded_by=None,
                    canonical_memory_id=None,
                    visibility='private',
                    promotion={'user_review': False},
                    evidence=[SimpleNamespace(source_type='conversation', source_id='canonical-prev')],
                ),
            ]
        )

    def recent(uid, **kwargs):
        legacy_calls.append((uid, kwargs))
        return [
            {'content': 'likes green tea', 'conversation_id': 'another'},
            {'content': 'prefers fresh vegetables', 'source_id': 'current'},
            {'content': 'plays bass guitar', 'conversation_id': 'older', 'user_review': False},
            {'content': 'writes orchestral music', 'source_id': 'photo', 'source_type': 'photo'},
        ]

    monkeypatch.setattr(quality_levers.memories_db, 'get_non_filtered_memories', recent)
    gate = quality_levers.MemoryGate('synthetic', 'current', client, canonical_reader=recent_canonical)
    for attribution in [
        {'subject_attribution': 'third_party'},
        {'capture_context': {'attribution': 'third_party'}},
    ]:
        assert gate.drop({'content': 'a new proposition', **attribution}, 'unknown')
    assert gate.drop({'content': 'a new proposition'}, 'third_party')
    assert not gate.drop({'content': 'green tea'}, 'user')
    assert not legacy_calls and not canonical_calls
    # Exact normalized duplicate (case/punctuation only) is dropped from legacy and canonical pools.
    assert gate.drop({'content': 'Likes Green Tea!'}, 'user')
    assert gate.drop({'content': 'Keeps a spare charger at work.', 'subject_entity_id': 'owner'}, 'user')
    # Same wording with changed structured arguments must NEVER be dropped (even with identical text).
    assert not gate.drop(
        {
            'content': 'The User has a dentist appointment',
            'subject_entity_id': 'owner',
            'predicate': 'appointment',
            'arguments': {'day': 'Thursday', 'time': '3'},
        },
        'user',
    )
    # Same wording with different subject_entity_id must NOT be dropped.
    assert not gate.drop({'content': 'keeps a spare charger at work', 'subject_entity_id': 'other'}, 'user')
    # Identical structured predicate + arguments is dropped even if rephrased.
    assert gate.drop(
        {
            'content': 'Dentist visit scheduled Tuesday afternoon',
            'subject_entity_id': 'owner',
            'predicate': 'appointment',
            'arguments': {'time': '3', 'day': 'Tuesday'},
        },
        'user',
    )
    # Same-conversation and rejected/non-conversation rows are not in the pool.
    assert not gate.drop({'content': 'same conversation canonical row', 'subject_entity_id': 'owner'}, 'user')
    assert not gate.drop({'content': 'dismissed canonical memory row', 'subject_entity_id': 'owner'}, 'user')
    assert not gate.drop({'content': 'prefers fresh vegetables'}, 'user')
    assert gate.drop({'content': 'Prefers fresh vegetables.'}, 'user')
    assert not gate.drop({'content': 'plays bass guitar'}, 'user')
    assert not gate.drop({'content': 'writes orchestral music'}, 'user')
    assert canonical_calls == [('synthetic', client, 200)]
    assert legacy_calls == [('synthetic', dict(limit=200, firestore_client=client))]


def test_memory_gate_preserves_owner_spoken_and_the_user_even_when_classified_third_party(monkeypatch):
    monkeypatch.setattr(
        quality_levers.memories_db,
        'get_non_filtered_memories',
        lambda uid, **kwargs: [{'content': 'planned spring event in april', 'conversation_id': 'other'}],
    )
    gate = quality_levers.MemoryGate('synthetic', 'current', None)
    assert not gate.drop(
        {'content': 'wedding venue booked for april', 'capture_context': {'attribution': 'user_spoken'}},
        'third_party',
    )
    assert not gate.drop(
        {'content': 'prefers morning runs outdoors', 'capture_context': {'attribution': 'user_written'}},
        'third_party',
    )
    assert not gate.drop({'content': 'The User decided to track unused keys'}, 'third_party')
    # Still dedupes exact normalized duplicates even when owner-sourced.
    assert gate.drop(
        {'content': 'Planned spring event in April.', 'capture_context': {'attribution': 'user_spoken'}},
        'third_party',
    )
    # Non-owner-sourced third_party memories are still dropped.
    assert gate.drop({'content': 'coworker booked hotel for conference'}, 'third_party')
