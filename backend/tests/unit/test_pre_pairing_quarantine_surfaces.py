"""Tests for pre-pairing quarantine exclusion across Home, Detail, Summary, Memory, Audio, and Notifications."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from database import (
    conversations as conversations_db,
    home_visibility_index,
    notifications as notifications_db,
    summary_ready_push as summary_push_db,
)
from models.conversation import Conversation, project_shared_conversation
from models.pre_pairing_quarantine import QUARANTINE_EXPIRES_FIELD, QUARANTINE_FIELD, QUARANTINE_REASON, RETENTION_DAYS
from routers import conversations as conversations_router, sync as sync_router, users as users_router
from utils.conversations import (
    admission,
    historical_summary,
    layer as conversation_layer,
    process_conversation,
    relevance_content,
)
from utils.conversations.v3 import memory as v3_memory, policy, summary as v3_summary


def _quarantined_doc(cid: str = 'conv-q-1', *, visibility: str = 'private') -> dict:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    words = ' '.join(['conversation'] * 40)
    return {
        'id': cid,
        'uid': 'owner-synth',
        'v3_derived': True,
        'created_at': now - timedelta(hours=6),
        'started_at': now - timedelta(hours=6),
        'finished_at': now - timedelta(hours=6) + timedelta(minutes=2),
        'status': 'completed',
        'tile_state': 'done',
        'source': 'omi',
        'language': 'en',
        'discarded': False,
        'deleted': False,
        'visibility': visibility,
        'home_hidden': True,
        'home_hidden_reason': QUARANTINE_REASON,
        QUARANTINE_FIELD: True,
        QUARANTINE_EXPIRES_FIELD: now + timedelta(days=RETENTION_DAYS),
        'terminal_no_derived_effects': True,
        'capture_time_trust': 'untrusted',
        'clock': 'imported',
        'data_protection_level': 'standard',
        'transcript_segments': [{'id': 's-0.0', 'text': words, 'start': 0.0, 'end': 60.0, 'is_user': True}],
        'structured': {
            'title': 'Pre-pairing conversation',
            'overview': 'Factory test audio',
            'category': 'other',
            'emoji': '💬',
            'action_items': [{'description': 'Secret task', 'completed': False}],
        },
        'v3_recording_ids': ['rec-q-1'],
    }


class _Snap:
    def __init__(self, doc_id: str, data: dict):
        self.id = doc_id
        self._data = dict(data)
        self.exists = True

    def to_dict(self):
        return dict(self._data)


class _NotifQuery:
    def __init__(self, rows: dict[str, dict]):
        self._rows = rows

    def where(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def select(self, *args, **kwargs):
        return self

    def stream(self, transaction=None):
        return [_Snap(doc_id, data) for doc_id, data in self._rows.items()]


class _NotifFirestore:
    def __init__(self, conversations: dict[str, dict]):
        self._conversations = conversations

    def collection(self, name: str):
        convs = self._conversations

        class _Users:
            def document(self, uid: str):
                class _User:
                    def collection(self, sub: str):
                        return _NotifQuery(convs)

                return _User()

        return _Users()


def test_surface_1_home_feed_and_visibility_predicates_exclude_quarantined():
    q_doc = _quarantined_doc()
    assert conversations_db.is_visible_conversation(q_doc) is False
    assert (
        conversations_db.is_visible_conversation(
            q_doc, include_discarded=True, presentation=True, include_recordings=True, hide_home=False
        )
        is False
    )
    assert home_visibility_index.visible(q_doc) is False

    scout = conversations_db._Scout(sort_field='created_at', include_recordings=True, hide_home=False)
    assert 'pre_pairing_quarantined' in scout.fields
    assert 'home_hidden_reason' in scout.fields
    assert scout.hidden(q_doc) is True


def test_surface_2_detail_and_share_endpoints_return_404_and_refuse_visibility_change(monkeypatch):
    q_doc = _quarantined_doc(visibility='public')
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, cid, **kw: q_doc)

    with pytest.raises(HTTPException) as exc:
        conversations_router._get_valid_conversation_by_id('owner-synth', q_doc['id'])
    assert exc.value.status_code == 404

    with pytest.raises(HTTPException) as exc2:
        conversations_router._assert_detail_visible(q_doc, True)
    assert exc2.value.status_code == 404

    set_vis_mock = MagicMock()
    monkeypatch.setattr(conversations_db, 'set_conversation_visibility', set_vis_mock)
    with pytest.raises(HTTPException) as exc3:
        conversations_router.set_conversation_visibility(
            q_doc['id'], conversations_router.ConversationVisibility.public, uid='owner-synth'
        )
    assert exc3.value.status_code == 404
    set_vis_mock.assert_not_called()

    monkeypatch.setattr(conversations_router.redis_db, 'get_conversation_uid', lambda cid: 'owner-synth')
    monkeypatch.setattr(conversations_router, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(conversations_router.conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    with pytest.raises(HTTPException) as exc4:
        conversations_router.get_shared_conversation_by_id(q_doc['id'], response=MagicMock())
    assert exc4.value.status_code == 404

    conv_model = Conversation(**{k: v for k, v in q_doc.items() if k in Conversation.model_fields})
    with pytest.raises(ValueError, match='Quarantined'):
        project_shared_conversation(conv_model, [])


def test_surface_3_and_4_summary_push_memories_tasks_excluded(monkeypatch):
    q_doc = _quarantined_doc()
    assert v3_summary.summary_eligible(q_doc) is False
    assert policy.created_eligible(q_doc) is False
    assert policy.outline_recovery_target(q_doc) is False
    assert policy.needs_open_reconcile(q_doc) is False
    assert admission.excluded_by_r20261026_02(q_doc) is True
    for consumer in ('memories', 'action_items', 'recap', 'daily_summary', 'notes'):
        assert relevance_content.exclude_from_derived('owner-synth', q_doc, consumer=consumer) is True

    monkeypatch.setattr(v3_summary, 'prepare', MagicMock(side_effect=AssertionError('must not acquire lease')))
    monkeypatch.setattr(
        v3_summary.media_disclosure,
        'read_card',
        lambda uid, cid, row, **kwargs: v3_summary.media_disclosure.CardRead(row),
    )

    async def _collect():
        frames = []
        async for frame in v3_summary.stream('owner-synth', q_doc):
            frames.append(frame)
        return frames

    frames = asyncio.run(_collect())
    assert len(frames) == 1 and frames[0].startswith('done: ')
    assert summary_push_db._early_conversation(q_doc['id'], q_doc) is None

    monkeypatch.setattr(
        v3_memory.writers, 'require_memory_source_active', MagicMock(side_effect=AssertionError('must not extract'))
    )
    v3_memory._extract('owner-synth', q_doc['id'], q_doc)

    conv_model = Conversation(**{k: v for k, v in q_doc.items() if k in Conversation.model_fields})
    with patch.object(process_conversation, 'MemoryService', side_effect=AssertionError('must not instantiate')) as ms:
        process_conversation.extract_memories('owner-synth', conv_model)
        ms.assert_not_called()
    with patch.object(process_conversation, '_write_action_items', side_effect=AssertionError('must not write')) as wai:
        process_conversation._save_action_items('owner-synth', conv_model)
        wai.assert_not_called()


def test_read_product_sync_audio_followup_process_historical_and_notifications_gate_quarantine(monkeypatch):
    q_doc = {
        **_quarantined_doc('conv-q-1'),
        'processing_tier': 'historical',
        'audio_files': [{'id': 'af-1'}],
    }
    q_rec = {**_quarantined_doc('rec-q-1'), 'recording': True, 'audio_files': [{'id': 'af-r1'}]}

    # 1. read_product appends pre_pairing_quarantined + home_hidden_reason to field_paths and returns None
    seen_kwargs: dict[str, object] = {}

    def _reader(*args, **kwargs):
        seen_kwargs.update(kwargs)
        return q_doc

    assert conversation_layer.read_product(_reader, 'owner-synth', 'conv-q-1', field_paths=['id', 'structured']) is None
    assert set(seen_kwargs['field_paths']) >= {
        'id',
        'structured',
        'recording',
        'pre_pairing_quarantined',
        'home_hidden_reason',
    }

    # 2. /v1/sync/audio/* routes return 404 for both quarantined derived card and quarantined recording
    for target_row, af_id in ((q_doc, 'af-1'), (q_rec, 'af-r1')):
        monkeypatch.setattr(sync_router.conversations_db, 'get_conversation', lambda *a, _row=target_row, **kw: _row)
        with pytest.raises(HTTPException) as e1:
            sync_router.precache_conversation_audio_endpoint(target_row['id'], uid='owner-synth')
        assert e1.value.status_code == 404
        with pytest.raises(HTTPException) as e2:
            sync_router.get_audio_signed_urls_endpoint(target_row['id'], uid='owner-synth')
        assert e2.value.status_code == 404
        with pytest.raises(HTTPException) as e3:
            sync_router.download_audio_file_endpoint(target_row['id'], af_id, request=MagicMock(), uid='owner-synth')
        assert e3.value.status_code == 404

    # 3. DELETE /v1/joan/{memory_id}/followup-question returns 404
    monkeypatch.setattr(users_router, 'get_conversation', lambda uid, mid: q_doc)
    with pytest.raises(HTTPException) as e_fu:
        users_router.delete_followup_question_endpoint(q_doc['id'], uid='owner-synth')
    assert e_fu.value.status_code == 404

    # 4. historical_summary.open_summary returns 404
    monkeypatch.setattr(historical_summary.conversations_db, 'get_conversation', lambda *a, **kw: q_doc)
    with pytest.raises(HTTPException) as e_hs:
        historical_summary.open_summary('owner-synth', q_doc['id'])
    assert e_hs.value.status_code == 404

    # 5. service._process short-circuits quarantined row without calling process_conversation
    from utils.conversations.v3 import service as v3_service

    settle_mock = MagicMock()
    monkeypatch.setattr(v3_service.writers, 'settle_processing', settle_mock)
    monkeypatch.setattr(
        process_conversation, 'process_conversation', MagicMock(side_effect=AssertionError('must not process'))
    )
    v3_service._process('owner-synth', {**q_doc, 'finalization_owner_engine': 'python'}, 'tok-1')
    settle_mock.assert_called_once()

    # 6. database/notifications.py selects quarantine fields and excludes quarantined rows
    assert 'pre_pairing_quarantined' in notifications_db._CONVERSATION_MARK_FIELDS
    assert 'home_hidden_reason' in notifications_db._CONVERSATION_MARK_FIELDS
    assert notifications_db._newest_conversation(q_doc) is None
    notif_db = _NotifFirestore({'conv-q-1': q_doc})
    assert notifications_db.get_conversations_from('owner-synth', None, 10, firestore_client=notif_db) == []
    assert notifications_db.get_newest_conversation('owner-synth', firestore_client=notif_db) is None
