"""Erase originals under a generation fence. A crash leaves a discoverable erasure request."""

from database.batch_pipeline_privacy import privacy_owner_key
from database.pendant_journal_page import Key
from utils.batch_pipeline.pendant_journal_archive import Intent, erase_versions
from utils.batch_pipeline.pendant_journal_wire import Source


def qualify_bucket(bucket):
    from utils.other.local_storage import LocalBucket

    if isinstance(bucket, LocalBucket):
        return
    bucket.reload(timeout=10, retry=None)
    if (
        bucket.soft_delete_policy.retention_duration_seconds
        or bucket.retention_period
        or bucket.default_event_based_hold
    ):
        raise RuntimeError('journal bucket does not permit immediate physical erasure')


def erase_owner(uid, *, client=None, bucket=None, revoke=False, expected=None):
    from utils.batch_pipeline.pendant_journal_service import repository
    from utils.other.storage import get_private_cloud_sync_bucket

    repo = repository(uid, client)
    owner_key = privacy_owner_key(uid)
    root = repo.client.collection('pendant_journal_' + repo.stage).document(owner_key)
    pending = repo.client.collection('pendant_journal_erasures_' + repo.stage).document(owner_key)

    def begin(tx):
        snap = root.get(transaction=tx)
        state = snap.to_dict() or {}
        generation = state.get('generation')
        if expected is not None and generation != expected:
            return None
        if revoke:
            tx.update(repo.client.collection('users').document(uid), {'store_recording_permission': False})
        if not state or state.get('state') == 'erased':
            return None
        if state.get('state') == 'open':
            tx.update(root, {'state': 'draining'})
        tx.set(pending, {'uid': uid, 'generation': generation, 'available': snap.read_time.timestamp() + 60})
        return generation

    generation = repo._tx(begin)
    if generation is None:
        return
    key = Key(owner_key, Source('0' * 64, '0' * 32), generation, 0)
    if not repo.fence_owner(key, lambda tx, k: None):
        raise RuntimeError('journal readers draining')
    bucket = get_private_cloud_sync_bucket() if bucket is None else bucket
    qualify_bucket(bucket)

    def still_erasing(tx):
        state = root.get(transaction=tx).to_dict() or {}
        return state.get('generation') == generation and state.get('state') == 'erasing'

    def remove(*refs):
        def drop(tx):
            if still_erasing(tx):
                for ref in refs:
                    tx.delete(ref)

        repo._tx(drop)

    def erase_object(row):
        if row['bucket'] != bucket.name:
            raise RuntimeError('journal archive bucket mismatch')
        intent = Intent(owner_key, row['object'])
        for _ in range(32):
            if erase_versions(bucket, intent):
                return
        raise RuntimeError('more journal versions to erase')

    for snap in root.collection('intents').stream():
        row = snap.to_dict()
        # Both the Firestore intent and its immutable object locator include generation.
        if row['key'][3] != generation:
            continue
        ref = snap.reference
        for prior in ref.collection('pendant_journal_prior_attempts').stream():
            erase_object({**prior.to_dict(), 'object': prior.id})
            remove(prior.reference)
        erase_object(row)
        remove(ref)
    queue = repo.client.collection('pendant_journal_dispatch_' + repo.stage)
    for collection in ('pendant_journal_work', 'pages', 'epochs', 'quota'):
        for snap in root.collection(collection).stream():
            if collection == 'pendant_journal_work':
                remove(snap.reference, queue.document(snap.id))
            else:
                remove(snap.reference)

    def finish(tx):
        if still_erasing(tx):
            tx.set(root, {'state': 'erased', 'generation': generation + 1})
            tx.delete(pending)

    repo._tx(finish)
