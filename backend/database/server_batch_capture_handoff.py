"""Eligibility and explicit-stop provenance for the retained batch capture handoff."""

from config import server_batch
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.v3.policy import NATIVE_MANUAL_STOP
from utils.observability.queue_flow_transaction import stage_counter
from utils.observability.recovery_metrics import AUDIO_HANDOFFS


def sealed_native_registration(client, uid, conversation_id, *, closing_capture=True):
    """Enlist the canonical obligation in the existing lifecycle transaction."""
    from database.batch_pipeline_store import FirestoreStore, FirestoreTransaction
    from utils.batch_pipeline.live import register_recording
    from utils.sync.stage import current_stage

    store = FirestoreStore(f'batch_pipeline_{current_stage()}', firestore_client=client)

    def register(transaction, current):
        batch = FirestoreTransaction(client, store.namespace, transaction)
        # Existing obligations also need current privacy authority before closing.
        if closing_capture:
            batch.check_privacy(uid, (conversation_id,))
        if not register_recording(uid, current, transaction=batch):
            return False
        batch.flush()
        # Registration also succeeds when the recording job already exists.
        if not closing_capture and any(table == 'jobs' for table, _ in batch.writes):
            stage_counter(transaction, AUDIO_HANDOFFS)
        return True

    return register


def capture_allowed(capture, current):
    return (
        server_batch.owned(capture)
        and server_batch.owned(current)
        and current.get('external_data') == capture.get('external_data')
        and current.get(server_batch.MARKER) == capture.get(server_batch.MARKER)
        and bool(current.get('private_cloud_sync_enabled'))
        and current.get('data_protection_level', 'enhanced') in {'standard', 'enhanced'}
        and not any(current.get(key) for key in ('deleted', 'discarded', 'is_locked', 'uses_custom_stt'))
    )


def manual_stop_patch(current, job, job_id, revision):
    # Persist intent without exposing a manual cut before the full native transcript.
    return (
        {NATIVE_MANUAL_STOP: {'job_id': job_id, 'revision': revision, 'finished_at': current['finished_at']}}
        if (
            current.get('recording') is True
            and job.get('processing_trigger') == ProcessingTrigger.CLIENT_FINALIZE.value
            and current.get('finished_at') is not None
        )
        else {}
    )
