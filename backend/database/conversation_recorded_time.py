"""Recording read projection and the conversation create-if-absent transaction."""

from datetime import datetime, timezone

from utils.observability.queue_flow_transaction import track_queue_transaction
from google.cloud import firestore

from config.recording_speakers import with_creation_scope_index
from database import conversation_headroom, home_visibility_index
from database._client import run_transactional
from utils.conversations.recorded_time import SPAN_FIELDS, span_fields, write_span


def hydrate(data):
    """Derive legacy fields in memory; reads never write a backfill."""
    return {**data, **span_fields(data)}


def create_if_absent(uid, payload, *, firestore_client, stage_identity=None):
    from database import processing_backlog

    root = firestore_client.collection('users').document(uid)
    ref = root.collection('conversations').document(payload['id'])

    @track_queue_transaction(firestore.transactional)
    def create(transaction):
        if ref.get(transaction=transaction).exists:
            return False, False
        # A deleted ID stays deleted: a create that arrives after its delete adds no row.
        if root.collection('deleted_conversations').document(payload['id']).get(transaction=transaction).exists:
            return False, False
        integration = payload.get('source') == 'external_integration' and conversation_headroom.enabled()
        if integration:
            conversation_headroom.check_owner(transaction, firestore_client, uid)
        data = with_creation_scope_index(payload)
        if stage_identity is not None:
            # Screen/calendar evidence may name people before the conversation
            # row exists; stage those provisional identifiers in the same
            # transaction so the people write and the conversation create
            # commit together or not at all.
            stage_identity(transaction, data)
        changed = False
        if data.get('processing_deferred'):
            changed = processing_backlog.stage_transition(
                transaction, uid, data['id'], {}, data, firestore_client=firestore_client
            )
        stamped = home_visibility_index.stamp(data)
        if integration:
            conversation_headroom.make_space(transaction, ref, uid, {}, stamped)
        transaction.create(ref, stamped)
        return True, changed

    return run_transactional(firestore_client, create)


def stamp_for_write(data):
    # episode_id is a retired Episodes field (SCA-5535); writes never set it.
    data.pop('episode_id', None)
    # Full creates/processing writes recompute from their complete recording.
    # Partial writes carry the span computed by their transaction snapshot.
    complete = data.get('created_at') is not None
    recording = data.get('started_at') is not None and isinstance(data.get('transcript_segments'), list)
    if complete or (recording and not all(field in data for field in SPAN_FIELDS)):
        data.update(write_span(data, arrival_at=datetime.now(timezone.utc)))
