"""Erase originals under a generation fence. A crash leaves a discoverable erasure request."""

from database.pendant_journal_intake import dispatch_queue, erasure_queue, owners
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import uuid4

from database.pendant_journal_queries import child_rows
from database import legal_holds
from database.legal_holds import journal_erasure_unit
from database.batch_pipeline_privacy import privacy_owner_key
from database.pendant_journal_page import Key
from utils.batch_pipeline.pendant_journal_archive import ErasureDeadlineReached, Intent, call_timeout, erase_versions
from utils.batch_pipeline.pendant_journal_wire import Source


def qualify_bucket(bucket, *, deadline=None):
    from utils.other.local_storage import LocalBucket

    if isinstance(bucket, LocalBucket):
        return
    bucket.reload(timeout=call_timeout(10, deadline), retry=None)
    if (
        bucket.soft_delete_policy.retention_duration_seconds
        or bucket.retention_period
        or bucket.default_event_based_hold
    ):
        raise RuntimeError('journal bucket does not permit immediate physical erasure')


@dataclass(frozen=True)
class BatchInput:
    path: str


# A GCS bucket name, as persisted by the journal's own server-written rows.
_BUCKET_NAME = re.compile(r'[a-z0-9][a-z0-9_.-]{1,220}[a-z0-9]')


def open_persisted_bucket(name, configured=None):
    """The bucket a journal row persisted, never the current config. No I/O; qualify before erasing.

    The row (and the gate target copied from it) is server-written, so its bucket is the one
    the object was stored in even after BUCKET_PRIVATE_CLOUD_SYNC or the batch bucket changes.
    """
    from utils.other.local_storage import create_storage_client

    if not isinstance(name, str) or not _BUCKET_NAME.fullmatch(name):
        raise ValueError('invalid persisted journal bucket')
    if configured is not None and configured.name == name:
        return configured
    return create_storage_client().bucket(name)


def persisted_bucket(name, configured=None, *, deadline=None):
    """Open and qualify a persisted bucket. Any access or qualification failure raises, which leaves
    the erasure pending and the gate held."""
    bucket = open_persisted_bucket(name, configured)
    qualify_bucket(bucket, deadline=deadline)
    return bucket


def batch_input(uid, uri, stage, *, deadline=None):
    """The persisted batch input locator, on the bucket its URI names (see ``persisted_bucket``)."""
    bucket_name, path = _input_locator(uid, uri, stage)
    return persisted_bucket(bucket_name, deadline=deadline), BatchInput(path)


def _input_locator(uid, uri, stage):
    """(bucket name, object path) of this owner's batch input in ``stage``; ValueError otherwise. No I/O."""
    from utils.sync.stage import current_stage

    address = urlsplit(uri)
    namespace = 'batch_pipeline_' + stage
    if current_stage() in ('offline', 'local'):
        namespace = 'batch_pipeline_test_pendant_journal'
    prefix = f'batch-pipeline/{namespace}/owners/{privacy_owner_key(uid)}/audio/'
    session_prefix = f'batch-pipeline/{namespace}/session-staging/owners/{privacy_owner_key(uid)}/'
    path = address.path.removeprefix('/')
    session_input = path.startswith(session_prefix) and re.fullmatch(r'[0-9a-f]{64}/audio', path[len(session_prefix) :])
    if (
        address.scheme != 'gs'
        or not _BUCKET_NAME.fullmatch(address.netloc)
        or address.query
        or address.fragment
        or not (
            session_input
            or (path.startswith(prefix) and re.fullmatch(r'[0-9a-f]{64}/[0-9a-f-]+\.enc', path[len(prefix) :]))
        )
    ):
        raise ValueError('invalid registered journal batch input')
    return address.netloc, path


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
    _erase_pending(uid, pending, bucket, client=client, stages=('prod', 'dev') if stage is None else (stage,))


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
# One remote unit (live or replay) erases page after page, _PAGE versions per page, under one
# in-flight mark until the final proof. Every GCS call (qualification included) gets at most
# _RPC_SECONDS and never more than the time left before the unit's _UNIT_SECONDS deadline; no call,
# page or resolve retry is sent after it, and no call retries. So a unit's remote work ends by its
# deadline and its mark is cleared within the clear window after. Recovery waits _STUCK_SECONDS
# and claims for _CLAIM_SECONDS.
_PAGE = 4
_RPC_SECONDS = 5
_UNIT_SECONDS = 60.0
_STUCK_SECONDS = 180.0
_CLAIM_SECONDS = 120.0
_MAX_PAGES = 64


class JournalErasureUnproven(TimeoutError):
    """A writer race left the multi-page erasure outcome unknown to the account gate."""


class JournalErasureIncomplete(TimeoutError):
    """The deadline came before the final proof: the outcome stays unknown, so the gate stays held."""


def _journal_bucket(bucket):
    if bucket is None:
        from utils.other.storage import get_private_cloud_sync_bucket

        bucket = get_private_cloud_sync_bucket()
    return bucket


def _archive_target(bucket_name, owner_key, name):
    return f'{_TARGET}archive:{bucket_name}:{owner_key}:{name}'


def _input_target(uri):
    return f'{_TARGET}input:{uri}'


def _erase_page(storage, locator, deadline):
    """One bounded erasure page; False means more versions remain.

    A 412 here is a concurrent writer moving the locator, never proof that an earlier request
    can no longer act, so it is re-raised as a non-412 (legal_holds.settles_unknown_erasure).
    """
    try:
        return erase_versions(storage, locator, limit=_PAGE, timeout=_RPC_SECONDS, deadline=deadline)
    except Exception as error:
        if getattr(error, 'code', None) == 412:
            raise JournalErasureUnproven('journal erasure raced a writer') from error
        raise


def _erase_through(storage, locator, deadline):
    """Erase page after page until the final proof (fence marker live, no other version), else raise."""
    for _ in range(_MAX_PAGES):
        if time.monotonic() >= deadline:
            break
        if _erase_page(storage, locator, deadline):
            return True
    raise JournalErasureIncomplete('journal erasure reached its deadline before the final proof')


def _parse_target(uid, target, stage):
    """('archive', bucket, (owner_key, name)) or ('input', None, uri) for a target this code wrote, else None.

    An input target matches only the stage whose namespace it names, so another stage never claims it.
    """
    if not target.startswith(_TARGET):
        return None
    place, _, rest = target[len(_TARGET) :].partition(':')
    if place == 'archive':
        bucket_name, owner_key, name = (rest.split(':', 2) + ['', ''])[:3]
        if not name or owner_key != privacy_owner_key(uid) or not _BUCKET_NAME.fullmatch(bucket_name):
            return None
        return place, bucket_name, (owner_key, name)
    if place == 'input':
        try:
            _input_locator(uid, rest, stage)
        except ValueError:
            return None
        return place, None, rest
    return None


def _open_target(uid, parsed, bucket, stage, deadline):
    place, bucket_name, rest = parsed
    if place == 'archive':
        return persisted_bucket(bucket_name, bucket, deadline=deadline), Intent(*rest)
    return batch_input(uid, rest, stage, deadline=deadline)


def _unsettled_reason(error):
    if isinstance(error, (JournalErasureIncomplete, ErasureDeadlineReached)):
        return 'incomplete'
    if isinstance(error, JournalErasureUnproven):
        return 'unproven'
    if isinstance(error, ValueError):
        return 'invalid_target'
    return 'unavailable'  # access, qualification or transport


def settle_stuck_erasure(uid, *, client, bucket, stage):
    """Settle an account gate left held by a journal erasure whose GCS outcome stayed unknown.

    Recovery claims the exact stuck unit (gate token, target and unit id) in one transaction,
    replays it to the final proof on the target's persisted, qualified bucket within one deadline,
    and settles it in a second transaction that re-proves the same unit and claim. A gate this
    context already holds (the same account wipe retrying) only has its mark cleared; any other
    abandoned gate ends as failed. An unproven replay gives the claim back with a bounded reason,
    leaving the gate held and resumable. Returns True when a gate was settled.
    """
    bound = legal_holds.bound_journal_authority(uid)
    settled = False
    for kind in _JOURNAL_GATE_KINDS:
        stuck = legal_holds.stuck_remote_unit(uid, kind=kind, firestore_client=client, stuck_after=_STUCK_SECONDS)
        if stuck is None:
            continue
        own = bound == (kind, stuck['token'])
        if bound is not None and not (own and kind == 'account_deletion'):
            continue  # Never settle from inside another live gate.
        parsed = _parse_target(uid, stuck['target'], stage)
        if parsed is None:
            continue  # Not a locator this code wrote for this owner; leave the gate held.
        unit = dict(kind=kind, token=stuck['token'], target=stuck['target'], unit=stuck['unit'])
        claim = uuid4().hex
        if not legal_holds.claim_stuck_remote_erasure(
            uid, **unit, claim=claim, firestore_client=client, lease=_CLAIM_SECONDS
        ):
            continue
        try:
            # One deadline covers the replay's qualification read, every page and every call.
            deadline = time.monotonic() + _UNIT_SECONDS
            _erase_through(*_open_target(uid, parsed, bucket, stage, deadline), deadline)
        except Exception as error:  # noqa: BLE001 - an unproven replay leaves the gate held
            reason = _unsettled_reason(error)
            logging.getLogger(__name__).warning(
                'event=pendant_journal_erasure_unsettled kind=%s reason=%s', kind, reason
            )
            legal_holds.release_remote_erasure_claim(uid, **unit, claim=claim, reason=reason, firestore_client=client)
            continue
        settled = (
            legal_holds.settle_claimed_remote_erasure(
                uid, **unit, claim=claim, firestore_client=client, release=not own
            )
            or settled
        )
    return settled


def _erase_pending(uid, requests, bucket, *, client=None, stages=('prod', 'dev')):
    # The gate is per account, shared by both stages: settle every stage before erasing any, so a unit
    # stuck in one stage cannot block another stage's erasure. This also runs with nothing pending.
    if client is None:
        if requests:
            client = requests[0][0].client
        else:
            from database._client import get_data_plane_firestore_client

            client = get_data_plane_firestore_client()
    bucket = _journal_bucket(bucket)
    for name in stages:
        settle_stuck_erasure(uid, client=client, bucket=bucket, stage=name)
    for repo, root, pending, generation in requests:
        _erase_generation(uid, root.id, repo, root, pending, generation, bucket)


def _erase_generation(uid, owner_key, repo, root, pending, generation, bucket):
    key = Key(owner_key, Source('0' * 64, '0' * 32), generation, 0)
    if not repo.fence_owner(key, lambda tx, k: None):
        raise RuntimeError('journal readers draining')
    bucket = _journal_bucket(bucket)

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
        # One unit holds the gate across every page until the final proof; the tagged target and unit
        # id let settle_stuck_erasure claim and replay exactly this erasure after a lost outcome.
        with journal_erasure_unit(uid, firestore_client=repo.client) as unit:
            deadline = time.monotonic() + _UNIT_SECONDS

            def erase():
                # Qualification shares the unit's deadline with every page and call.
                qualify_bucket(storage, deadline=deadline)
                return _erase_through(storage, locator, deadline)

            unit.remote(erase, target=target, prove=erase, unit=uuid4().hex)
            if unit.unresolved:
                # The mark stayed set: the gate is held, so this generation is not erased yet.
                raise RuntimeError('journal erasure outcome unresolved')

    def erase_object(row):
        storage = open_persisted_bucket(row['bucket'], bucket)
        erase_locator(
            storage, Intent(owner_key, row['object']), _archive_target(storage.name, owner_key, row['object'])
        )

    for snap in child_rows(root, 'batch_inputs'):
        row = snap.to_dict()
        if row['generation'] == generation:
            bucket_name, path = _input_locator(uid, row['uri'], repo.stage)
            erase_locator(open_persisted_bucket(bucket_name), BatchInput(path), _input_target(row['uri']))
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
