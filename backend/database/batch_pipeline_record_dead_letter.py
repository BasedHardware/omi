"""Retained record dead letters and waiting records: private requeue and aggregate stock.

No audio, conversation, custody or provider operations belong here. The normal
store commit boundary supplies the same privacy fence as record admission.
"""

from utils.batch_pipeline.record_barrier import KEEPS_UPLOAD_WORDS

RECORD_DEAD_LETTER_REASONS = ('record_barrier_aged', 'record_admission_refused')


def requeue_record(store, segment_id, now):
    """CAS only retained record dead letters back to admission, even with expiry off."""

    def commit(tx):
        job = tx.get('jobs', segment_id)
        if job.get('state') != 'dead' or job.get('dead_letter_reason') not in RECORD_DEAD_LETTER_REASONS:
            return False
        job.update(
            state='record_pending',
            available_at=now,
            merge_pending=False,
            dead_letter_reason=None,
            record_dead_letter_at=None,
            record_dead_letter_deadline_at=None,
        )
        tx.put('jobs', segment_id, job)
        return True

    return store.run(commit)


def accept_uploaded_end(store, segment_id, now):
    """Let one waiting recording in although a phone upload moved its end.

    The mark is on the recording: admission reads it, and both projections then only fill the time the phone's
    words left empty. The commit's privacy fence covers the recording too.
    """

    def commit(tx):
        job = tx.get('jobs', segment_id)
        if job.get('state') != 'record_pending' or job.get('partial_coordinator'):
            return False
        key = f"{job['owner_id']}/{job['conversation_id']}"
        row = tx.get('conversations', key)
        if not row or row.get('deleted') or row.get('discarded') or not row.get('record_audio_closed'):
            return False
        tx.patch('conversations', key, {KEEPS_UPLOAD_WORDS: True})
        job.update(available_at=now)
        tx.put('jobs', segment_id, job)
        return True

    return store.run(commit)


def record_dead_letter_stock(client, namespace):
    query = client.collection(f'{namespace}_jobs').where('state', '==', 'dead')
    query = query.where('dead_letter_reason', 'in', list(RECORD_DEAD_LETTER_REASONS))
    return query.count().get(timeout=10, retry=None)[0][0].value
