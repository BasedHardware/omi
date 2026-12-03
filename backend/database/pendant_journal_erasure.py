"""Erase originals under a generation fence. A crash leaves a discoverable erasure request."""

from database.pendant_journal_intake import dispatch_queue, erasure_queue, owners
import logging
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from database.pendant_journal_queries import child_rows
from database.legal_holds import journal_erasure_unit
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


def artifact_owner(store, transaction, item):
    """Admitted batch items carry their original generation through worker reads and writes."""
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from utils.batch_pipeline.pendant_journal_service import stage_name

    generation = getattr(item, 'journal_generation', None)
    if generation is None:
        return None
    root = owners(store.client, stage_name()).document(privacy_owner_key(item.owner_id))
    state = root.get(transaction=transaction).to_dict() or {}
    if state.get('generation') != generation or state.get('state') != 'open':
        raise BatchPrivacyBlocked('recording_privacy_changed')
    return root


@dataclass(frozen=True)
class BatchInput:
    path: str


def batch_input(uid, uri, stage):
    from utils.other.local_storage import create_storage_client
    from utils.sync.stage import current_stage

    address = urlsplit(uri)
    configured = os.environ.get('BUCKET_BATCH_PIPELINE', '')
    namespace = 'batch_pipeline_' + stage
    if current_stage() in ('offline', 'local'):
        namespace = 'batch_pipeline_test_pendant_journal'
    prefix = f'batch-pipeline/{namespace}/owners/{privacy_owner_key(uid)}/audio/'
    path = address.path.removeprefix('/')
    if (
        address.scheme != 'gs'
        or address.netloc != configured
        or not configured
        or address.query
        or address.fragment
        or not path.startswith(prefix)
        or not re.fullmatch(r'[0-9a-f]{64}/[0-9a-f-]+\.enc', path[len(prefix) :])
    ):
        raise ValueError('invalid registered journal batch input')
    bucket = create_storage_client().bucket(configured)
    qualify_bucket(bucket)
    return bucket, BatchInput(path)


def revoke_journal_recordings(uid, *, delete_recordings):
    # Both journal namespaces are fenced before the legacy purge. If storage
    # is busy or unavailable, each committed journal marker is independently recoverable.
    pending = _begin_erasure(uid, client=None, revoke=True, expected=None, stage=None)
    delete_recordings(uid)
    try:
        _erase_pending(uid, pending, None)
    except Exception as error:
        logging.getLogger(__name__).warning('event=pendant_journal_erasure_deferred type=%s', type(error).__name__)


def erase_owner(uid, *, client=None, bucket=None, revoke=False, expected=None, stage=None):
    pending = _begin_erasure(uid, client=client, revoke=revoke, expected=expected, stage=stage)
    _erase_pending(uid, pending, bucket)


def _begin_erasure(uid, *, client, revoke, expected, stage):
    from database._client import get_data_plane_firestore_client
    from database.pendant_journal_intake import Intake

    client = get_data_plane_firestore_client() if client is None else client
    owner_key = privacy_owner_key(uid)
    # Account privacy applies to both namespaces on the routed customer database.
    # A recovery row is narrower and can never revoke a later enrollment.
    stages = ('prod', 'dev') if stage is None else (stage,)
    repos = [Intake(client, name, lambda *_: None) for name in stages]

    def begin(tx):
        states = [(repo, owners(client, repo.stage).document(owner_key).get(transaction=tx)) for repo in repos]
        if revoke:
            tx.update(client.collection('users').document(uid), {'store_recording_permission': False})
        pending = []
        for repo, snap in states:
            state = snap.to_dict() or {}
            generation = state.get('generation')
            if not state or state.get('state') == 'erased' or (expected is not None and generation != expected):
                continue
            if state.get('state') == 'open':
                tx.update(snap.reference, {'state': 'draining'})
            marker = erasure_queue(client, repo.stage).document(owner_key)
            tx.set(marker, {'uid': uid, 'generation': generation, 'available': snap.read_time.timestamp() + 60})
            pending.append((repo, snap.reference, marker, generation))
        return pending

    return repos[0].transaction(begin)


def _erase_pending(uid, requests, bucket):
    for repo, root, pending, generation in requests:
        _erase_generation(uid, root.id, repo, root, pending, generation, bucket)


def _erase_generation(uid, owner_key, repo, root, pending, generation, bucket):
    from utils.other.storage import get_private_cloud_sync_bucket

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
            unit.fence(tx)
            if still_erasing(tx):
                for ref in refs:
                    tx.delete(ref)

        with journal_erasure_unit(uid, firestore_client=repo.client) as unit:
            repo.transaction(drop)

    def erase_locator(storage, locator):
        for _ in range(32):
            with journal_erasure_unit(uid, firestore_client=repo.client) as unit:
                if unit.remote(lambda: erase_versions(storage, locator), target=locator.path):
                    return
        raise RuntimeError('more journal versions to erase')

    def erase_object(row):
        if row['bucket'] != bucket.name:
            raise RuntimeError('journal archive bucket mismatch')
        erase_locator(bucket, Intent(owner_key, row['object']))

    for snap in child_rows(root, 'batch_inputs'):
        row = snap.to_dict()
        if row['generation'] == generation:
            inputs, locator = batch_input(uid, row['uri'], repo.stage)
            erase_locator(inputs, locator)
            remove(snap.reference)

    for snap in child_rows(root, 'intents'):
        row = snap.to_dict()
        # Both the Firestore intent and its immutable object locator include generation.
        if row['key'][3] != generation:
            continue
        ref = snap.reference
        for prior in child_rows(ref, 'pendant_journal_prior_attempts'):
            erase_object({**prior.to_dict(), 'object': prior.id})
            remove(prior.reference)
        erase_object(row)
        remove(ref)
    queue = dispatch_queue(repo.client, repo.stage)
    for collection in ('pendant_journal_work', 'pages', 'epochs', 'quota'):
        for snap in child_rows(root, collection):
            if collection == 'pendant_journal_work':
                remove(snap.reference, queue.document(snap.id))
            else:
                remove(snap.reference)

    def finish(tx):
        if still_erasing(tx):
            tx.set(root, {'state': 'erased', 'generation': generation + 1})
            tx.delete(pending)

    repo.transaction(finish)
