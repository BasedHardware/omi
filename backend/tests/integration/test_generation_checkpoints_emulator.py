"""Check mutable recording authority at dispatch and released facts across generation callers."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.cloud.firestore_v1.query import Query

from database._client import get_firestore_client
from database.conversation_effect_fence import ConversationEffectSourceChanged
from testing.firestore_read_budget import delta_reads, snapshot_reads
from tests.integration.test_generation_rechecks_emulator import source, sync
from tests.integration.test_smart_merge_deleted_marker_emulator import NEWER, pair
from tests.unit.test_knowledge_ledger_prompt import _row
from utils import ai_profile_refresh
from utils.conversations import (
    generation_disclosure as disclosure,
    meeting_context_pack,
    process_conversation as process,
)
from utils.conversations.factory import deserialize_conversation
from utils.llm import goals, known_spellings, notifications
from utils.llms import memory
from utils.summary_context import composer_context, composer_context_io

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('change', ['deleted_spans', 'send_blocked_spans', 'v3_audio_erased', 'marker', 'claimant'])
def test_withdrawal_stops_notes_memory_and_derived_work(pair, monkeypatch, change):
    key = source(pair, NEWER)
    row = pair.read(NEWER)
    span = dict(start=row['started_at'], end=row['finished_at'], conversation_id='neighbor')
    if change == 'claimant':
        recording = pair.row(key)
        recording.update({'claims': [*recording.get().to_dict()['claims'], span]})
    item = deserialize_conversation(row)
    sent = Mock()
    monkeypatch.setattr(process.v3_policy, 'full_notes', sent)
    guard = process._memory_model_dispatch_guard(
        pair.uid, get_firestore_client(), process.UndeletedConversation(NEWER), sent, conversation=item
    )
    with disclosure.processing_pass():
        assert disclosure.conversation_allowed(pair.uid, item)
        if change in ('marker', 'claimant'):
            pair.mark_deleted(key if change == 'marker' else 'neighbor')
        else:
            pair.row(key).update({change: True if change == 'v3_audio_erased' else [span]})
        with pytest.raises(ConversationEffectSourceChanged):
            process.get_structured(pair.uid, 'en', item, conversation_id=NEWER)
        with pytest.raises(ConversationEffectSourceChanged):
            guard()
        assert process._withhold_effects(pair.uid, item)
        sent.assert_not_called()
    assert process._deleted(pair.uid, item)


@pytest.mark.parametrize('change', ['deleted_spans', 'send_blocked_spans', 'v3_audio_erased'])
def test_saved_notes_do_not_authorize_later_effects(pair, change):
    item = deserialize_conversation(pair.read(NEWER))
    with disclosure.processing_pass():
        assert not process._deleted(pair.uid, item)
        span = dict(start=item.started_at, end=item.finished_at)
        pair.row(NEWER).update({change: True if change == 'v3_audio_erased' else [span]})
        assert process._withhold_effects(pair.uid, item)


def test_bad_recording_with_disjoint_clock_does_not_fence_sync(pair):
    sync(pair, NEWER)
    item = deserialize_conversation(pair.read(NEWER))
    start = item.started_at - timedelta(days=200)
    pair.row('remote').set(
        dict(recording=True, started_at=start, finished_at=start + timedelta(minutes=1), deleted_spans=[{}])
    )
    assert not process._deleted(pair.uid, item)


def fact(cid):
    return _row(cid, conversation_id=cid, content='Example ' + cid, ledger_schema_version=None)


def test_v3_prompt_cost_and_sparse_withdrawals(pair, monkeypatch):
    ids = [f'card-{i}' for i in range(50)]
    for cid in ids:
        pair.add(cid, 0, status='completed', structured={})
        source(pair, cid)
    pair.row(ids[0]).update({'is_locked': True})
    monkeypatch.setitem(memory._prompt_data_cache, pair.uid, ('Owner', [], [], [fact(cid) for cid in ids]))
    before = snapshot_reads()
    assert memory.get_prompt_memories(pair.uid)[1].count('Example') == len(ids)
    # Timestamp withdrawals require separate single-field queries on sparse documents.
    assert delta_reads(before).reads <= 12
    for i, patch in enumerate(
        [
            {'sync_merged_into': 'other'},
            {'pre_pairing_quarantined': True},
            {'v3_claims_transferred_to': 'other'},
            {'v3_owner_deleted': pair.read(NEWER)['started_at']},
            {'deleted': True},
        ]
    ):
        pair.row(ids[i]).update(patch)
    pair.row('source-' + ids[5]).update({'v3_audio_erased': pair.read(NEWER)['started_at']})
    pair.mark_deleted('source-' + ids[6])
    pair.mark_deleted(ids[7])
    rendered = memory.get_prompt_memories(pair.uid)[1]
    assert rendered.count('Example') == len(ids) - 8
    assert 'Example card-0' not in rendered


def test_query_outage_falls_back_to_masked_batch(pair, monkeypatch):
    facts = []
    for i in range(15):
        cid = f'fact-{i}'
        pair.add(cid, 0, status='completed', structured={})
        facts.append(fact(cid))
    pair.mark_deleted('fact-0')
    monkeypatch.setitem(memory._prompt_data_cache, pair.uid, ('Owner', [], [], facts))
    with monkeypatch.context() as outage:
        outage.setattr(Query, 'stream', Mock(side_effect=ServiceUnavailable('unavailable')))
        rendered = memory.get_prompt_memories(pair.uid)[1]
    assert rendered.count('Example') == len(facts) - 1 and 'Example fact-0' not in rendered


@pytest.mark.parametrize('state', ['missing', 'is_locked', 'processing_deferred', 'marker'])
def test_previous_fact_in_generation_contexts(pair, monkeypatch, state):
    if state == 'missing':
        pair.row(NEWER).delete()
    elif state == 'marker':
        pair.mark_deleted(NEWER)
    else:
        pair.row(NEWER).update({state: True})
    visible = state != 'marker'
    rows = [fact(NEWER)]
    service = Mock()
    service.return_value.read.return_value = rows
    for module in (ai_profile_refresh, goals, notifications, meeting_context_pack, known_spellings):
        monkeypatch.setattr(module, 'MemoryService', service)
    monkeypatch.setattr(ai_profile_refresh, '_strict_memory_gate_enabled', lambda: False)
    monkeypatch.setattr(goals, 'vector_search', lambda **kw: [])
    monkeypatch.setattr(goals.conversations_db, 'get_conversations', lambda **kw: [])
    monkeypatch.setattr(goals.chat_db, 'get_messages', lambda *a, **kw: [])
    monkeypatch.setattr(meeting_context_pack, '_roster_identity', lambda _: ({'example'}, set(), set()))
    monkeypatch.setattr(known_spellings, 'memory_terms', lambda records: [m['content'] for m in records])
    monkeypatch.setattr(composer_context_io, 'profile', lambda *a: {})
    monkeypatch.setattr(composer_context_io, 'goals', lambda *a: [])
    monkeypatch.setattr(composer_context, '_search_memories', lambda *a, **kw: rows)
    monkeypatch.setattr(
        composer_context, 'relevant_memories', lambda members, values, **kw: ' '.join(m.content for m in values)
    )
    assert bool(ai_profile_refresh._memories(pair.uid)) == visible
    assert ('Example' in goals._get_goal_context(pair.uid, 'demo')['memory_context']) == visible
    assert bool(asyncio.run(notifications.get_relevant_memories(pair.uid))) == visible
    assert bool(meeting_context_pack._gather_memories(pair.uid, SimpleNamespace(entries=[]))) == visible
    assert bool(known_spellings._memory_terms(pair.uid)) == visible
    _, block = composer_context.gather(pair.uid, [], owner='Owner', language='en', timezone='UTC')
    assert ('Example' in block) == visible
