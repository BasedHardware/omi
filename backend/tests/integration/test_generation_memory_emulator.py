"""Inspect canonical model inputs and captured memories against stored recording evidence."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tests.integration.test_generation_disclosure_emulator import removed_copy
from tests.integration.test_smart_merge_deleted_marker_emulator import NEWER, pair
from utils.conversations import process_conversation as processing
from utils.conversations.factory import deserialize_conversation
from utils.memory import canonical_consolidation
from utils.llms import memory as prompt_memory
from tests.unit.test_knowledge_ledger_prompt import _row


@pytest.mark.parametrize(
    'case', ['clean', 'copy', 'marker', 'deleted_spans', 'send_blocked_spans', 'erased', 'locked', 'missing']
)
def test_memory_capture(pair, monkeypatch, case):
    lines = pair.read(NEWER)['transcript_segments']
    lines[0]['text'] = 'I am learning to play the piano.'
    pair.row(NEWER).update({'transcript_segments': lines, 'transcript_segments_compressed': False})
    if case == 'copy':
        removed_copy(pair)
    elif case in ('deleted_spans', 'send_blocked_spans'):
        row = pair.read(NEWER)
        pair.row(NEWER).update({case: [dict(start=row['started_at'], end=row['finished_at'], conversation_id='part')]})
    elif case == 'missing':
        pair.row(NEWER).update({'v3_recording_ids': ['absent']})
    elif case in ('locked', 'erased'):
        pair.row(NEWER).update({'is_locked' if case == 'locked' else 'v3_audio_erased': True})
    item = deserialize_conversation(pair.read(NEWER))
    if case == 'marker':
        pair.mark_deleted(NEWER)
    inputs = []
    from database.conversation_markers import ConversationMarkersUnavailable

    output = pair.user.collection('memories').document('result')

    def extract(uid, cid, segments, *, before_model_call, **kwargs):
        before_model_call()
        inputs.append(segments[0].text)
        return [
            SimpleNamespace(
                content='Captured',
                evidence_quotes=inputs,
                speaker_label='SPEAKER_00',
                speaker_scope='session-local',
                about='the user',
                risk_flags=[],
                archive_class='general',
            )
        ]

    def replace(uid, cid, payloads, **kwargs):
        output.set({'content': payloads[0]['content'], 'locked': payloads[0]['is_locked']})
        return {}

    service = Mock()
    service.replace_conversation_memories.side_effect = replace
    monkeypatch.setenv('CONVERSATION_LLM_INPUT_DEDUPE_ENABLED', 'false')
    monkeypatch.setattr(processing, 'MemoryService', lambda db_client: service)
    monkeypatch.setattr(processing, 'extract_canonical_l1_memory_candidates', extract)
    monkeypatch.setattr(processing, 'get_user_name', lambda uid: 'Owner')
    monkeypatch.setattr(processing.users_db, 'get_user_language_preference', lambda uid: 'en')
    monkeypatch.setattr(processing, 'conversation_known_spellings', lambda uid: [])
    monkeypatch.setattr(processing.l1_admission, 'skip', lambda *a: False)
    monkeypatch.setattr(processing, 'serving_for', lambda *a: False)
    monkeypatch.setattr(processing, '_sweep_owned_writer_mode', lambda uid: None)
    monkeypatch.setattr(processing, '_rejected_memory_examples_for_l1', lambda *a, **kw: [])
    monkeypatch.setattr(processing, 'rich_roster_inputs', lambda *a: (None, False))
    monkeypatch.setattr(processing, 'associate_canonical_evidence', Mock())
    monkeypatch.setattr(canonical_consolidation, 'complete_observation_intake', Mock())
    monkeypatch.setattr(processing, 'record_usage', Mock())
    monkeypatch.setattr(processing, 'emit_conversation_memories_extracted', Mock())
    monkeypatch.setattr('utils.conversations.transcript_for_llm.get_user_name', lambda *a, **kw: 'Owner')
    try:
        processing.extract_memories(pair.uid, item, effect_source=processing.UndeletedConversation(NEWER))
    except processing.ConversationEffectFenced:
        assert case == 'marker'
    except ConversationMarkersUnavailable:
        assert case in ('missing', 'copy')
    admitted = case in ('clean', 'locked')
    assert inputs == ([item.transcript_segments[0].text] if admitted else [])
    assert output.get().to_dict() == ({'content': 'Captured', 'locked': case == 'locked'} if admitted else None)


def test_cached_prompt_loses_only_the_withdrawn_fact(pair, monkeypatch):
    facts = [
        _row('prior', conversation_id=NEWER, content='Withdrawn', ledger_schema_version=None),
        _row('independent', content='Retained', ledger_schema_version=None),
    ]
    monkeypatch.setitem(prompt_memory._prompt_data_cache, pair.uid, ('Owner', [], [], facts))
    assert 'Withdrawn' in prompt_memory.get_prompt_memories(pair.uid)[1]
    pair.mark_deleted(NEWER)
    prompt = prompt_memory.get_prompt_memories(pair.uid)[1]
    assert 'Withdrawn' not in prompt and 'Retained' in prompt
