"""Post-commit search convergence for reversible Review conversation edits."""

import logging
from asyncio import sleep

from config.llm_spend import pinecone_enabled
from database import conversation_tombstones, review_store, transcript_multipart
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.legal_holds import DestructiveOperationInProgress, external_write_fence
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils.executors import postprocess_executor, run_blocking
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)


def sync_conversations(uid, edits, *, firestore_client):
    # Import lazily: unconfigured indexing returns before all provider I/O.
    from utils.conversations.typesense_index import sync_conversation_index_after_write

    for key in sorted(
        {
            edit['document_id'] if isinstance(edit, dict) else edit.document_id
            for edit in edits
            if (edit.get('collection') if isinstance(edit, dict) else edit.collection) == 'conversations'
        }
    ):
        sync_conversation_index_after_write(uid, key, firestore_client=firestore_client)


@transcript_multipart.bounded_read_attempt
def sync_transcript_chunks(uid, conversation_id, *, firestore_client, repair=False):
    """Rebuild only this conversation's transcript vectors from its projection."""
    from database import vector_db, conversations
    from utils.conversations.media_disclosure import read_card
    from utils.conversations.transcript_chunks import build_transcript_chunks

    if vector_db.index is None or not pinecone_enabled():
        return
    if repair:
        if account_deletion_blocks_user_work(uid, firestore_client=vector_db.default_db_client, fresh=True):
            return
        # Check before fetching content. Each provider operation also keeps its own fence.
        with external_write_fence(uid, firestore_client=vector_db.default_db_client):
            if conversation_tombstones.is_deleted(uid, conversation_id):
                return
    raw = (
        firestore_client.collection('users')
        .document(uid)
        .collection('conversations')
        .document(conversation_id)
        .get()
        .to_dict()
    )
    if not raw or raw.get('deleted') or is_pre_pairing_quarantined(raw):
        return
    if repair and (
        raw.get('is_locked')
        or raw.get('transcript_corrections_moved_to')
        or not conversations.is_visible_conversation(raw)
    ):
        return
    current = conversations.prepare_conversation_for_read(
        {**raw, 'id': conversation_id}, uid, firestore_client=firestore_client
    )
    if current is None:
        return
    # A search finds no words that the page of the conversation leaves out.
    current = read_card(uid, conversation_id, current, firestore_client=firestore_client, owner=True).view or {}
    chunks = build_transcript_chunks(
        current.get('transcript_segments') or [], current.get('started_at') or current.get('created_at')
    )
    vector_db.delete_transcript_chunk_vectors(uid, conversation_id)
    vector_db.upsert_transcript_chunk_vectors(uid, conversation_id, chunks)


def repair_user_segment_vectors(uid, conversation_id, *, firestore_client=None):
    """Return False only while the gate still blocks this committed edit."""
    try:
        sync_transcript_chunks(
            uid, conversation_id, firestore_client=firestore_client or review_store.client(), repair=True
        )
        return True
    except DestructiveOperationInProgress:
        return False
    except Exception as error:
        logger.warning('Transcript vector repair failed after commit: %s', type(error).__name__)
        record_fallback(
            component='other', from_mode='transcript_vectors', to_mode='none', reason='unavailable', outcome='exhausted'
        )
        return True


def defer_user_segment_vectors(reason: str) -> str:
    """Record the cause before the route hands off only the owner and conversation IDs."""
    record_fallback(
        component='other',
        from_mode='transcript_vectors',
        to_mode='deferred',
        reason=reason,
        outcome='degraded',
    )
    return 'vectors_pending'


async def retry_user_segment_vectors(uid, conversation_id):
    """Retry after the HTTP response, retaining only the owner and conversation IDs."""
    # Cover the observed five-minute gate hold without parking a worker between attempts.
    for delay in (2, 4, 8, 16, 30, 60, 120, 120):
        await sleep(delay)
        if await run_blocking(postprocess_executor, repair_user_segment_vectors, uid, conversation_id):
            return
    record_fallback(
        component='other',
        from_mode='transcript_vectors',
        to_mode='none',
        reason='gate_unavailable',
        outcome='exhausted',
    )
