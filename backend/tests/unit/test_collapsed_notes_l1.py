"""Hermetic parity, safety, and token-savings tests for LLM-3 collapsed notes + L1 (SCA-9685)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from models.conversation import Conversation
from models.conversation_enums import ConversationSource
from models.memory_contracts import L1MemoryArchiveClass
from models.product_memory import MemoryTier
from models.structured import Structured
from models.transcript_segment import TranscriptSegment
from utils.conversations import process_conversation as pc
from utils.conversations.v3 import models as v3_models
from utils.llm import collapsed_notes_l1, conversation_processing as notes
from utils.llm.memories import CanonicalL1MemoryCandidate
from utils.llm.collapsed_notes_l1 import (
    COLLAPSED_L1_INSTRUCTIONS,
    CollapsedMemoryCandidate,
    capture_memory_candidates,
    captured_scope,
    consume_captured_candidates,
    eligible_for_inline_collapse,
    schema_with_memory_candidates,
)
from utils.llm.conversation_processing import _notes_output_schema
from utils.llm.notes_output import NotesOutput, submit_tool


def _segment(text: str, *, is_user: bool = True, speaker_id: int = 0) -> TranscriptSegment:
    return TranscriptSegment(
        text=text,
        speaker=f'SPEAKER_{speaker_id:02d}',
        speaker_id=speaker_id,
        is_user=is_user,
        start=0.0,
        end=5.0,
    )


def _conversation(cid: str = 'conv-llm3-1', segments=None) -> Conversation:
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    return Conversation(
        id=cid,
        created_at=now,
        started_at=now,
        finished_at=now,
        source=ConversationSource.omi,
        language='en',
        structured=Structured(title='Morning Routine', overview='Discussed coffee and Q1 roadmap.'),
        transcript_segments=segments
        or [
            _segment('I moved my morning coffee routine to decaf oat lattes this month.'),
            _segment('We should finish the Q1 roadmap review before Friday.', is_user=False, speaker_id=1),
        ],
    )


def test_notes_agent_schema_and_submit_tool_remain_untouched(monkeypatch):
    """David lock (ev-2e80166a): notes_agent submit_notes tool must never gain memory_candidates."""
    monkeypatch.setenv('OMI_LLM3_COLLAPSED_NOTES_L1', 'on')
    tool_schema = submit_tool()['function']['parameters']
    assert 'memory_candidates' not in tool_schema.get('properties', {})

    agent_schema = _notes_output_schema('uid-1', agent=True, include_memory_candidates=True)
    assert 'memory_candidates' not in agent_schema.model_fields


@pytest.fixture
def notes_payload():
    return {
        'title': 'Morning Routine and Q1 Plan',
        'overview': 'Switched to decaf oat lattes and planned Q1 review.',
        'emoji': '☕',
        'category': 'personal',
        'sections': [{'heading': 'Highlights', 'body_markdown': '- Switched to decaf oat lattes'}],
        'memory_candidates': [
            {
                'text': 'User switched morning coffee routine to decaf oat lattes.',
                'evidence_quotes': ['I moved my morning coffee routine to decaf oat lattes this month.'],
                'archive_class': 'general',
                'about': 'the user',
                'speaker_label': 'SPEAKER_00',
                'confidence': 'high',
            },
        ],
    }


def test_collapsed_schema_hides_candidates_from_structured(notes_payload):
    schema = schema_with_memory_candidates(NotesOutput)
    parsed = schema.model_validate(notes_payload)
    sink: dict = {}
    capture_memory_candidates(parsed, sink)
    assert sink['captured'] is True
    assert len(sink['candidates']) == 1
    assert sink['candidates'][0].text == 'User switched morning coffee routine to decaf oat lattes.'

    structured = parsed.to_structured()
    assert structured.title == 'Morning Routine and Q1 Plan'
    assert not hasattr(structured, 'memory_candidates')
    assert 'memory_candidates' not in structured.model_dump()


def test_foreground_v3_mode_skips_collapsed_l1():
    assert v3_models.is_foreground() is False
    with v3_models.notes_mode('uid-fg', foreground=True, emit=lambda _chunk: None):
        assert v3_models.is_foreground() is True
    with v3_models.notes_mode('uid-bg', foreground=False, emit=None):
        assert v3_models.is_foreground() is False


def test_kill_switch_and_cross_owner_isolation(monkeypatch):
    conv = _conversation()
    monkeypatch.setenv('OMI_LLM3_COLLAPSED_NOTES_L1', 'on')
    assert eligible_for_inline_collapse(conversation=conv, defer_memory=False, historical=False) is True
    assert eligible_for_inline_collapse(conversation=conv, defer_memory=True, historical=False) is False
    assert eligible_for_inline_collapse(conversation=conv, defer_memory=False, historical=True) is False

    sink = {
        'captured': True,
        'candidates': [
            CollapsedMemoryCandidate(
                text='User prefers decaf oat lattes.',
                evidence_quotes=['I moved my morning coffee routine to decaf oat lattes this month.'],
                archive_class=L1MemoryArchiveClass.general,
                about='the user',
            )
        ],
    }
    with captured_scope('uid-a', conv.id, sink):
        # Different owner or conversation must never consume the captured candidates.
        assert consume_captured_candidates('uid-b', conv.id, conv.transcript_segments) == (None, False)
        assert consume_captured_candidates('uid-a', 'other-conv', conv.transcript_segments) == (None, False)
        got, used = consume_captured_candidates('uid-a', conv.id, conv.transcript_segments)
        assert used is True
        assert got is not None and len(got) == 1

    monkeypatch.setenv('OMI_LLM3_COLLAPSED_NOTES_L1', 'off')
    assert eligible_for_inline_collapse(conversation=conv, defer_memory=False, historical=False) is False
    with captured_scope('uid-a', conv.id, sink):
        assert consume_captured_candidates('uid-a', conv.id, conv.transcript_segments) == (None, False)


def test_paired_prompt_token_savings_against_separate_l1_pass():
    """Paired hermetic fixture: 1 collapsed pass avoids re-sending the transcript in a 2nd L1 pass."""
    transcript_block = '\n'.join(
        f'SPEAKER_00: Turn {i} discussing product architecture, latency budgets, and customer milestones.'
        for i in range(120)
    )
    notes_base_system = 'Write concise structured notes for this conversation.'
    l1_standalone_system = 'Extract durable personal memory observations with verbatim quotes.'

    # Baseline: 2 full-transcript calls (notes + standalone memory-l1).
    baseline_chars = (len(notes_base_system) + len(transcript_block)) + (
        len(l1_standalone_system) + len(transcript_block)
    )
    # Collapsed: 1 full-transcript call (notes + compact collapsed L1 instructions + schema delta).
    collapsed_schema_delta = json.dumps(CollapsedMemoryCandidate.model_json_schema(), separators=(',', ':'))
    collapsed_chars = (
        len(notes_base_system) + len(COLLAPSED_L1_INSTRUCTIONS) + len(collapsed_schema_delta) + len(transcript_block)
    )
    # Eliminates >35% of total prompt chars (and 100% of the duplicate transcript pass).
    assert collapsed_chars < baseline_chars * 0.65


def _patch_canonical_extraction_deps(monkeypatch):
    replaced: list[tuple[str, str, list[dict]]] = []
    l2_calls: list[tuple[str, list[str]]] = []

    class FakeMemoryService:
        def __init__(self, db_client=None):
            self.db_client = db_client

        def replace_conversation_memories(self, uid, cid, payloads, **kwargs):
            replaced.append((uid, cid, payloads))

    class FakeGate:
        enabled = False

        def __init__(self, *args, **kwargs):
            pass

        def drop(self, *args, **kwargs):
            return False

    monkeypatch.setattr(pc, 'MemoryService', FakeMemoryService)
    monkeypatch.setattr(pc.quality_levers, 'MemoryGate', FakeGate)
    monkeypatch.setattr(pc.users_db, 'get_user_language_preference', lambda _uid: 'en')
    monkeypatch.setattr(pc.users_db, 'get_people_by_ids', lambda _uid, _ids: [])
    monkeypatch.setattr(pc.notification_db, 'get_user_time_zone', lambda _uid: 'UTC')
    monkeypatch.setattr(pc, 'get_user_name', lambda _uid: 'Alex')
    monkeypatch.setattr(pc, 'conversation_known_spellings', lambda _uid: [])
    monkeypatch.setattr(pc, '_stored_meeting_context', lambda _conv: None)
    monkeypatch.setattr(pc, '_rejected_memory_examples_for_l1', lambda _uid, db_client=None: ())
    monkeypatch.setattr(pc, '_memory_model_dispatch_guard', lambda _uid, _db, _src: None)
    monkeypatch.setattr(pc, 'record_usage', lambda *args, **kwargs: None)
    monkeypatch.setattr('config.sync_reprocess.dedupe_enabled', lambda: False)
    monkeypatch.setattr('utils.conversations.llm_input_dedupe.l1_succeeded', lambda *args, **kwargs: False)
    monkeypatch.setattr(
        'utils.memory.canonical_consolidation.complete_observation_intake',
        lambda uid, memory_ids, **kwargs: l2_calls.append((uid, list(memory_ids))),
    )
    return replaced, l2_calls


def test_canonical_extraction_uses_collapsed_candidates_with_zero_l1_llm_calls(monkeypatch):
    monkeypatch.setenv('OMI_LLM3_COLLAPSED_NOTES_L1', 'on')
    replaced, l2_calls = _patch_canonical_extraction_deps(monkeypatch)
    standalone_calls = []

    def fail_if_called(*args, **kwargs):
        standalone_calls.append((args, kwargs))
        raise AssertionError('standalone extract_canonical_l1_memory_candidates should not be called')

    monkeypatch.setattr(pc, 'extract_canonical_l1_memory_candidates', fail_if_called)

    conv = _conversation('conv-collapsed-ok')
    sink = {
        'captured': True,
        'candidates': [
            CollapsedMemoryCandidate(
                text='Alex switched morning coffee routine to decaf oat lattes.',
                evidence_quotes=['I moved my morning coffee routine to decaf oat lattes this month.'],
                archive_class=L1MemoryArchiveClass.general,
                about='the user',
                speaker_label='SPEAKER_00',
                confidence='high',
            )
        ],
    }

    with captured_scope('uid-1', conv.id, sink):
        result = pc._extract_memories_canonical('uid-1', conv, db_client=MagicMock())

    assert result.count == 1
    assert standalone_calls == []
    assert len(replaced) == 1
    uid, cid, payloads = replaced[0]
    assert (uid, cid) == ('uid-1', conv.id)
    assert len(payloads) == 1
    # INV-MEM-4: intake still enters Short-term and delegates promotion to L2 consolidation.
    assert payloads[0]['memory_tier'] == MemoryTier.short_term.value
    assert len(l2_calls) == 1 and len(l2_calls[0][1]) == 1


def test_saved_notes_never_supply_l1(monkeypatch, notes_payload):
    monkeypatch.setenv('OMI_LLM3_COLLAPSED_NOTES_L1', 'on')
    monkeypatch.setattr(notes, 'recovered_notes_text', lambda *args: json.dumps(notes_payload))
    monkeypatch.setattr(notes, '_shaped_notes_evidence', lambda *args: (None,) * 4)
    monkeypatch.setattr(notes, 'serving_for', lambda *args: True)
    monkeypatch.setattr(notes, 'open_loops_enabled', lambda: False)
    monkeypatch.setattr(notes, '_finish_shaped_notes', lambda structured, *args, **kwargs: structured)
    prefix = SimpleNamespace(shaped_context='Hello', has_usable_content=True, conversation_id='saved')
    sink = {}
    steps = notes._shaped_conversation_notes_steps(prefix, uid='uid-1', memory_candidates_out=sink, tz='UTC')
    with pytest.raises(StopIteration) as done:
        next(steps)
    assert done.value.value.title == notes_payload['title']
    assert sink == {}


@pytest.mark.parametrize(
    'batch',
    [
        {},
        {'memory_candidates': None},
        {'memory_candidates': 'bad'},
        {'memory_candidates': [{'text': ''}]},
        {'memory_candidates': [{'text': 'valid'}, 42]},
        {'memory_candidates': [{'text': 'valid'}] * 17},
    ],
)
def test_incomplete_batch_preserves_notes_and_runs_standalone(monkeypatch, notes_payload, batch):
    monkeypatch.setenv('OMI_LLM3_COLLAPSED_NOTES_L1', 'on')
    _patch_canonical_extraction_deps(monkeypatch)
    standalone = MagicMock(return_value=[])
    monkeypatch.setattr(pc, 'extract_canonical_l1_memory_candidates', standalone)
    notes_payload.pop('memory_candidates')
    schema = schema_with_memory_candidates(NotesOutput)
    parsed = schema.model_validate({**notes_payload, **batch})
    assert parsed.to_structured().title == notes_payload['title']
    sink = {}
    capture_memory_candidates(schema.model_validate(parsed), sink)
    conv = _conversation('conv-incomplete')
    with captured_scope('uid-1', conv.id, sink):
        pc._extract_memories_canonical('uid-1', conv, db_client=MagicMock())
    standalone.assert_called_once()


@pytest.mark.parametrize('case', ['open_array', 'trailing_comma', 'blank_fact'])
@pytest.mark.parametrize('fallback_fails', [False, True])
def test_unreliable_inline_batch_preserves_notes_and_prior_memories(monkeypatch, notes_payload, case, fallback_fails):
    monkeypatch.setenv('OMI_LLM3_COLLAPSED_NOTES_L1', 'on')
    writes, l2_calls = _patch_canonical_extraction_deps(monkeypatch)
    item = notes_payload['memory_candidates'][0]
    if case == 'blank_fact':
        item['text'] = '   '
    raw = json.dumps(notes_payload)
    if case == 'open_array':
        raw = raw.partition('"memory_candidates": [')[0] + '"memory_candidates": ['
    elif case == 'trailing_comma':
        raw = raw.removesuffix(']}') + ','

    schema = schema_with_memory_candidates(NotesOutput)
    parsed = notes._parse_notes_model_output(notes.PydanticOutputParser(pydantic_object=schema), raw)
    assert parsed.to_structured().model_dump() == NotesOutput.model_validate(notes_payload).to_structured().model_dump()
    sink = {}
    capture_memory_candidates(schema.model_validate(parsed), sink)
    standalone = MagicMock(
        return_value=[CanonicalL1MemoryCandidate(content='Standalone', evidence_quotes=item['evidence_quotes'])]
    )
    if fallback_fails:
        standalone.side_effect = pc.MemoryExtractionError('offline')
    monkeypatch.setattr(pc, 'extract_canonical_l1_memory_candidates', standalone)
    conv = _conversation()
    with captured_scope('uid-1', conv.id, sink):
        result = pc._extract_memories_canonical('uid-1', conv, db_client=MagicMock())
    standalone.assert_called_once()
    if fallback_fails:
        assert result.extractor_error
        assert not writes and not l2_calls
    else:
        assert len(writes) == len(l2_calls) == 1
        assert [row['content'] for row in writes[0][2]] == ['Standalone']


@pytest.mark.parametrize('fenced', [False, True])
@pytest.mark.parametrize('empty', [False, True])
def test_complete_original_inline_array_is_reusable(notes_payload, fenced, empty):
    if empty:
        notes_payload['memory_candidates'] = []
    raw = json.dumps(notes_payload)
    if fenced:
        raw = f'```json\n{raw}\n```'
    schema = schema_with_memory_candidates(NotesOutput)
    parsed = notes._parse_notes_model_output(notes.PydanticOutputParser(pydantic_object=schema), raw)
    sink = {}
    capture_memory_candidates(parsed, sink)
    assert sink['captured']
    assert len(sink['candidates']) == len(notes_payload['memory_candidates'])


def test_canonical_extraction_empty_collapsed_candidates_skips_standalone_l1(monkeypatch, notes_payload):
    monkeypatch.setenv('OMI_LLM3_COLLAPSED_NOTES_L1', 'on')
    replaced, l2_calls = _patch_canonical_extraction_deps(monkeypatch)
    standalone_calls = []
    monkeypatch.setattr(pc, 'extract_canonical_l1_memory_candidates', lambda *a, **k: standalone_calls.append(1) or [])

    conv = _conversation('conv-collapsed-empty')
    sink = {}
    notes_payload['memory_candidates'] = []
    capture_memory_candidates(schema_with_memory_candidates(NotesOutput).model_validate(notes_payload), sink)
    with captured_scope('uid-1', conv.id, sink):
        result = pc._extract_memories_canonical('uid-1', conv, db_client=MagicMock())

    assert result.count == 0
    assert standalone_calls == []
    assert len(replaced) == 1 and replaced[0][2] == []
    assert l2_calls == []


def test_canonical_extraction_falls_back_when_all_collapsed_candidates_ungrounded(monkeypatch):
    monkeypatch.setenv('OMI_LLM3_COLLAPSED_NOTES_L1', 'on')
    replaced, l2_calls = _patch_canonical_extraction_deps(monkeypatch)
    conv = _conversation('conv-collapsed-fallback')
    standalone_calls = []

    def fake_standalone(*args, **kwargs):
        standalone_calls.append(1)
        return [
            CanonicalL1MemoryCandidate(
                content='Alex switched morning coffee routine to decaf oat lattes.',
                archive_class=L1MemoryArchiveClass.general,
                source_id=conv.id,
                source_type='conversation',
                source_signal='transcription',
                lineage_id=conv.id,
                independence_group=conv.id,
                attribution='user_spoken',
                evidence_quotes=['I moved my morning coffee routine to decaf oat lattes this month.'],
                speaker_label='SPEAKER_00',
                about='the user',
            )
        ]

    monkeypatch.setattr(pc, 'extract_canonical_l1_memory_candidates', fake_standalone)

    ungrounded_sink = {
        'captured': True,
        'candidates': [
            CollapsedMemoryCandidate(
                text='Hallucinated preference not in transcript.',
                evidence_quotes=['this quote never appeared in the conversation'],
                archive_class=L1MemoryArchiveClass.general,
                about='the user',
            )
        ],
    }
    with captured_scope('uid-1', conv.id, ungrounded_sink):
        result = pc._extract_memories_canonical('uid-1', conv, db_client=MagicMock())

    assert standalone_calls == [1]
    assert result.count == 1
    assert len(replaced) == 1 and len(replaced[0][2]) == 1
    assert len(l2_calls) == 1
