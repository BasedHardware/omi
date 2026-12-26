"""Invisible work on the current settled row; never regenerates visible notes."""

from utils.conversations.layer import read_product as read_product_conversation
import hashlib
import json
import time

from config import historical_tier
from utils.llm.background_flex import MEMORY_FEATURES, background_flex
from utils.sync import processing_hold

from database import conversations as conversations_db
from database.conversation_markers import deleted_ids
from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL, python_owns_finalization
from utils.conversations.factory import deserialize_conversation
from utils.conversations.silent_redrive import is_silent_redrive

CHECKPOINT = 'demand_enrichment_applied_hash'


def fingerprint(conversation) -> str:
    # Only effective inputs, not processing/engagement timestamps or this checkpoint.
    row = conversation.model_dump(mode='json')
    fields = ('transcript_segments', 'structured', 'photos', 'source', 'language')
    return hashlib.sha256(json.dumps({key: row.get(key) for key in fields}, sort_keys=True).encode()).hexdigest()


def enrich_settled(
    uid: str, conversation_id: str, language: str, *, eager_revision: int | None = None, source_snapshot=None
) -> None:
    from utils.conversations.process_conversation import apply_settled_enrichment

    kwargs = {'source_snapshot': source_snapshot} if source_snapshot is not None else {}
    row = read_product_conversation(conversations_db.get_conversation, uid, conversation_id, **kwargs)
    if (
        not row
        or row.get('deleted')
        or row.get('discarded')
        or is_silent_redrive(row)
        or historical_tier.is_historical(row)
        or deleted_ids(uid, [conversation_id])
    ):
        return
    if not python_owns_finalization(row):
        raise processing_hold.ProcessingDeferred(FINALIZATION_OWNER_REFUSAL, time.time() + 120)
    # Active capture and a smart-merge donor never own final enrichment.
    if row.get('status') != 'completed':
        raise RuntimeError('conversation has not settled')
    if (row.get('smart_merge') or {}).get('survivor_id'):
        return
    state = row.get(processing_hold.FIELD) or {}
    if state.get('held'):
        # Intake keeps status completed while the transcript is ahead of notes.
        # Even past the quiet deadline, full processing must settle this revision
        # before tasks/memories may consume it (including while budget-paused).
        raise processing_hold.ProcessingDeferred('sync_hold', time.time() + 120)
    conversation = deserialize_conversation(row)
    digest = fingerprint(conversation)
    if eager_revision is not None:
        if row.get('id') != conversation_id or row.get('uid', uid) != uid or not row.get('summary_completed_at'):
            return
        if type(eager_revision) is not int or eager_revision <= 0 or row.get('sync_content_revision') != eager_revision:
            return
        if row.get('go_eager_applied_revision') != eager_revision:
            _apply_eager(uid, conversation, row, eager_revision, digest)
        return
    if row.get(CHECKPOINT) == digest:
        return
    # Durable background work: memory extraction may try Flex first (gateway Standard reserve on fallback).
    with background_flex(getattr(conversation, 'finished_at', None), features=MEMORY_FEATURES, after_deadline=True):
        apply_settled_enrichment(uid, conversation)
    # Existing writer applies deletion/privacy fences. A concurrent revision gets
    # its own dirty outbox version and a different input hash on the next run.
    conversations_db.record_demand_enrichment_checkpoint(uid, conversation_id, digest)


def _apply_eager(uid, conversation, row, revision, digest):
    from database.conversation_effect_fence import ConversationEffectSource
    from utils.conversations.process_conversation import apply_eager_sync_enrichment
    from utils.conversations.reprocess_contract import (
        DERIVED_EFFECTS_TRANSCRIPT_FIELD,
        derived_effects_transcript_digest,
    )

    source = ConversationEffectSource(conversation.id, revision, row.get('finalization_owner_epoch'))
    apply_eager_sync_enrichment(uid, conversation, effect_source=source)
    conversations_db.record_batch_enrichment(
        uid,
        source,
        row['updated_at'],
        {
            DERIVED_EFFECTS_TRANSCRIPT_FIELD: derived_effects_transcript_digest(conversation.transcript_segments),
            'apps_results': [result.dict() for result in conversation.apps_results],
            'suggested_summarization_apps': conversation.suggested_summarization_apps,
            'go_eager_applied_revision': revision,
            CHECKPOINT: digest,
        },
    )
