"""Retained live-admission dead letters: private requeue and aggregate stock.

No audio, conversation, custody or provider operations belong here. The normal
store commit boundary supplies the same privacy fence as record admission.
"""

from config.record_drain import RECORD_ADMISSION_RETRY_SECONDS

RECORD_ADMISSION_AGED = 'record_admission_aged'
RECORD_DEAD_LETTER_REASONS = ('record_barrier_aged', RECORD_ADMISSION_AGED)


def requeue_record(store, segment_id, now):
    """CAS only retained admission dead letters back to admission; usable with expiry off."""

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
            record_admission_deadline_at=now + RECORD_ADMISSION_RETRY_SECONDS,
        )
        tx.put('jobs', segment_id, job)
        return True

    return store.run(commit)


def record_dead_letter_stock(client, namespace):
    query = client.collection(f'{namespace}_jobs').where('state', '==', 'dead')
    retained = query.where('dead_letter_reason', 'in', list(RECORD_DEAD_LETTER_REASONS))
    return retained.count().get(timeout=10, retry=None)[0][0].value
