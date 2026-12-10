"""Erase originals under a generation fence. A crash leaves a discoverable erasure request."""

from database.pendant_journal_intake import dispatch_queue, erasure_queue, owners
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from config.batch_pipeline_pendant_journal import batch_bucket_name
from database.pendant_journal_queries import child_rows
from database import legal_holds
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


@dataclass(frozen=True)
class BatchInput:
    path: str


def batch_input(uid, uri, stage):
    from utils.other.local_storage import create_storage_client
    from utils.sync.stage import current_stage

    address = urlsplit(uri)
    configured = batch_bucket_name()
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
    try:
        pending = _begin_erasure(uid, client=None, revoke=True, expected=None, stage=None)
    except Exception:
        # Preserve the original consent-and-purge path when only journal initialization fails.
        # The caller must still retry because the journal marker may not have committed.
        from database.users import set_user_store_recording_permission

        set_user_store_recording_permission(uid, False)
        delete_recordings(uid)
        raise
    delete_recordings(uid)
    try:
        _erase_pending(uid, pending, None)
    except Exception as error:
        logging.getLogger(__name__).warning('event=pendant_journal_erasure_deferred type=%s', type(error).__name__)


def erase_owner(uid, *, client=None, bucket=None, revoke=False, expected=None, stage=None):
    pending = _begin_erasure(uid, client=client, revoke=revoke, expected=expected, stage=stage)
    if not pending:
        # No generation left to erase can still leave a gate held by an earlier lost outcome.
        from database._client import get_data_plane_firestore_client

        client = get_data_plane_firestore_client() if client is None else client
        bucket = _journal_bucket(bucket)
        for name in ('prod', 'dev') if stage is None else (stage,):
            settle_stuck_erasure(uid, client=client, bucket=bucket, stage=name)
        return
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


# Gate kinds a journal original erasure can hold: its own bounded unit, or an account wipe's gate.
_JOURNAL_GATE_KINDS = ('pendant_original_erasure', 'account_deletion')
_TARGET = 'pendant-journal:'
# One remote unit erases at most _PAGE versions with _RPC_SECONDS per GCS call and starts no
# delete after _UNIT_SECONDS: about 40 s worst case. With the unit's own resolve replays a live
# unit keeps its in-flight mark for at most ~125 s, so settlement waits _STUCK_SECONDS.
_PAGE = 4
_RPC_SECONDS = 5
_UNIT_SECONDS = 30.0
_STUCK_SECONDS = 180.0
_SETTLE_PAGES = 32


class JournalErasureUnproven(RuntimeError):
    """A journal erasure step that proves nothing about an earlier request. Never carries a 412."""


def _journal_bucket(bucket):
    if bucket is None:
        from utils.other.storage import get_private_cloud_sync_bucket

        bucket = get_private_cloud_sync_bucket()
    return bucket


def _archive_target(bucket_name, owner_key, name):
    return f'{_TARGET}archive:{bucket_name}:{owner_key}:{name}'


def _input_target(uri):
    return f'{_TARGET}input:{uri}'


def _erase_page(storage, locator):
    """One bounded erasure page; False means more versions remain.

    A 412 here is a concurrent writer moving the locator, never proof that an earlier request
    can no longer act, so it is re-raised as a non-412 (legal_holds.settles_unknown_erasure).
    """
    try:
        return erase_versions(
            storage, locator, limit=_PAGE, timeout=_RPC_SECONDS, deadline=time.monotonic() + _UNIT_SECONDS
        )
    except Exception as error:
        if getattr(error, 'code', None) == 412:
            raise JournalErasureUnproven('journal erasure raced a writer') from error
        raise


def _prove_erased(storage, locator):
    """Return only when a fresh page finds the fence marker live and no other version left."""
    if not _erase_page(storage, locator):
        raise JournalErasureUnproven('journal versions remain')


def _erase_all(storage, locator):
    for _ in range(_SETTLE_PAGES):
        if _erase_page(storage, locator):
            return
    raise JournalErasureUnproven('more journal versions to erase')


def _replay_locator(uid, target, bucket, stage):
    """(storage, locator) for a target this code wrote, on its exact qualified bucket; else None."""
    if not target.startswith(_TARGET):
        return None
    place, _, rest = target[len(_TARGET) :].partition(':')
    if place == 'archive':
        bucket_name, owner_key, name = (rest.split(':', 2) + ['', ''])[:3]
        if not name or owner_key != privacy_owner_key(uid) or bucket_name != bucket.name:
            return None
        qualify_bucket(bucket)
        return bucket, Intent(owner_key, name)
    if place == 'input':
        return batch_input(uid, rest, stage)  # pins the configured bucket and qualifies it
    return None


def settle_stuck_erasure(uid, *, client, bucket, stage):
    """Settle an account gate left held by a journal erasure whose GCS outcome stayed unknown.

    Only a complete replay on the target's exact, qualified bucket settles it: every version
    but the live fence marker is gone, so the earlier request can no longer act. A gate this
    context already holds (the same account wipe retrying) only has its in-flight mark cleared,
    never set to failed. Anything else leaves the gate held. Returns True when a gate was settled.
    """
    bound = legal_holds.bound_journal_authority(uid)
    settled = False
    for kind in _JOURNAL_GATE_KINDS:
        stuck = legal_holds.stuck_remote_erasure(uid, kind=kind, firestore_client=client, stuck_after=_STUCK_SECONDS)
        if stuck is None:
            continue
        token, target = stuck
        own = bound == (kind, token)
        if bound is not None and not (own and kind == 'account_deletion'):
            continue  # Never settle from inside another live gate.
        try:
            replay = _replay_locator(uid, target, bucket, stage)
            if replay is None:
                continue  # Not a locator this code wrote for this bucket; leave the gate held.
            _erase_all(*replay)
        except Exception as error:  # noqa: BLE001 - an unproven replay leaves the gate held
            logging.getLogger(__name__).warning(
                'event=pendant_journal_erasure_unsettled kind=%s type=%s', kind, type(error).__name__
            )
            continue
        if own:
            legal_holds.mark_remote_erasure(uid, kind=kind, token=token, inflight=False, firestore_client=client)
            settled = True
        else:
            settled = (
                legal_holds.settle_stuck_remote_erasure(uid, kind=kind, token=token, firestore_client=client) or settled
            )
    return settled


def _erase_pending(uid, requests, bucket):
    for repo, root, pending, generation in requests:
        bucket = _journal_bucket(bucket)
        settle_stuck_erasure(uid, client=repo.client, bucket=bucket, stage=repo.stage)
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

    def erase_locator(storage, locator, target):
        # The tagged target lets settle_stuck_erasure re-issue this exact erasure after a lost outcome.
        for _ in range(_SETTLE_PAGES):
            with journal_erasure_unit(uid, firestore_client=repo.client) as unit:
                done = unit.remote(
                    lambda: _erase_page(storage, locator), target=target, prove=lambda: _prove_erased(storage, locator)
                )
                if unit.unresolved:
                    # The mark stayed set: the gate is held, so this generation is not erased yet.
                    raise RuntimeError('journal erasure outcome unresolved')
                if done:
                    return
        raise RuntimeError('more journal versions to erase')

    def erase_object(row):
        if row['bucket'] != bucket.name:
            raise RuntimeError('journal archive bucket mismatch')
        erase_locator(bucket, Intent(owner_key, row['object']), _archive_target(bucket.name, owner_key, row['object']))

    for snap in child_rows(root, 'batch_inputs'):
        row = snap.to_dict()
        if row['generation'] == generation:
            inputs, locator = batch_input(uid, row['uri'], repo.stage)
            erase_locator(inputs, locator, _input_target(row['uri']))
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
