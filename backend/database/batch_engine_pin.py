"""Read the batch engine fence from an existing owner transaction snapshot."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from config.go_batch import (
    byok_sync_route_contains,
    external_batch_rollback_active,
    record_wal_route_enabled,
    session_cohort_contains,
    session_log_configured,
    step0_session_cohort_contains,
)
from config.rollout_cohorts import legacy_sync_mode
from database.batch_account_authority import account_authority_writer_enabled
from database.batch_account_authority_schema import PRIVACY_COLLECTION, account_recording_policy_denies
from database.batch_go_privacy import GO_BATCH_CUSTODY
from utils.observability import batch_rollout
from utils.observability.batch_rollout import RefusalCause

EXTERNAL_PIN = 'go_batch_external'
HANDBACK_LEASE = 'go_batch_handback_lease'
JOB_OWNER_FIELDS = ['batch_engine', 'batch_engine_epoch', EXTERNAL_PIN, 'go_batch_handback_cursor', HANDBACK_LEASE]
JOB_RECEIPT_FIELDS = ['engine', 'engine_epoch', 'job_id', 'status']

Engine = Literal['python', 'to_go', 'go', 'to_python']


@dataclass(frozen=True)
class EnginePin:
    engine: Engine = 'python'
    epoch: int = 0

    @property
    def admits_go(self) -> bool:
        return self.engine in ('to_go', 'go')

    def permits_reserved_recording(self, owner: Mapping) -> bool:
        # Sync custody is separate from an existing native reservation. A
        # closed ramp need not wait for another upload to drain that record.
        # Only absent (protected) or exactly True (external) are valid markers.
        return self.engine in ('to_go', 'go', 'to_python') and (
            EXTERNAL_PIN not in owner or owner[EXTERNAL_PIN] is True
        )

    @property
    def merges_python(self) -> bool:
        # to_go drains Python. Go drains during to_python until the reverse seal.
        return self.engine in ('python', 'to_go')


class InvalidEnginePin(ValueError):
    """An explicit but malformed fence cannot authorize either writer."""


class GoAdmissionRequired(RuntimeError):
    """The Python transaction must roll back before dispatching to Go."""

    def __init__(self, pin: EnginePin):
        super().__init__('owner admission belongs to Go')
        self.pin = pin


def read_pin(owner: Mapping) -> EnginePin:
    if 'batch_engine' not in owner and 'batch_engine_epoch' not in owner:
        return EnginePin()
    engine, epoch = owner.get('batch_engine'), owner.get('batch_engine_epoch')
    if engine not in ('python', 'to_go', 'go', 'to_python') or type(epoch) is not int or not 0 < epoch < 2**63:
        batch_rollout.invalid_engine_pin.inc()
        raise InvalidEnginePin('invalid batch engine fence')
    return EnginePin(engine, epoch)


def require_python_admission(
    owner: Mapping, *, reserved_recording: bool = False, handles_external_handback: bool = False
) -> None:
    pin = read_pin(owner)
    if reserved_recording and pin.permits_reserved_recording(owner):
        return
    if pin.engine != 'python':
        # Ordinary sync can race external enrollment or rollback and retry after the transaction aborts.
        if not (handles_external_handback and owner.get(EXTERNAL_PIN) is True):
            batch_rollout.go_admission_required.inc()
        raise GoAdmissionRequired(pin)


def pin_fields(owner: Mapping) -> dict:
    """Preserve the stored fence verbatim, even if it cannot authorize work."""
    return {
        key: owner[key]
        for key in ('batch_engine', 'batch_engine_epoch', EXTERNAL_PIN, 'go_batch_handback_cursor', HANDBACK_LEASE)
        if key in owner
    }


class GoCohortRefused(RuntimeError):
    """The owner cannot enter the first Go cohort."""

    def __init__(self, message: str, *, cause: RefusalCause = RefusalCause.OTHER):
        super().__init__(message)
        self.cause = cause


class GoCustodyConflict(GoCohortRefused):
    """Existing durable custody cannot be reconciled with the handback."""


def _require_session_route(uid: str) -> None:
    message = 'Go session cohort or transport unavailable'
    if not session_cohort_contains(uid):
        raise GoCohortRefused(message, cause=RefusalCause.GRANT_EXPIRED)
    if not session_log_configured():
        raise GoCohortRefused(message, cause=RefusalCause.TRANSPORT)


def require_go_cohort(uid: str, user: Mapping) -> None:
    """Check owner settings that still require Python admission."""
    if not user:
        raise GoCohortRefused('owner settings unavailable', cause=RefusalCause.ACCOUNT_POLICY)
    if requires_python_byok(user) and not byok_sync_route_contains(uid):
        raise GoCohortRefused('BYOK active or unknown', cause=RefusalCause.ACCOUNT_POLICY)
    _require_session_route(uid)
    if not step0_session_cohort_contains(uid) and (
        account_recording_policy_denies(dict(user))
        or legacy_sync_mode(uid) != 'dark'
        or not account_authority_writer_enabled()
    ):
        raise GoCohortRefused(
            'external Go Batch requires dark legacy intake and the account authority writer',
            cause=RefusalCause.ACCOUNT_POLICY,
        )


def requires_python_byok(user: Mapping) -> bool:
    byok = user.get('byok', {})
    return not isinstance(byok, Mapping) or byok.get('active', False) is not False


def owner_reference(store, uid: str):
    from database.batch_pipeline_privacy import privacy_owner_key

    return store.client.collection(f'{store.namespace}_owners').document(privacy_owner_key(uid))


def begin_go_handoff(store, uid: str, *, content_id: str | None = None) -> EnginePin:
    """Start the first leg of the seal after checking current owner eligibility."""
    from google.cloud import firestore

    from database.batch_pipeline_privacy import assert_batch_write_allowed, privacy_owner_key
    from database.sync_content_documents import sync_content_document
    from utils.batch_pipeline.go_session import require_ready_transport

    _require_session_route(uid)
    require_ready_transport(uid)
    client = store.client
    owner_ref = owner_reference(store, uid)
    user_ref = client.collection('users').document(uid)

    @firestore.transactional
    def begin(tx):
        # A journal-specific store must still own its lease when the first pin commits.
        verify_claim = getattr(store, 'verify_claim', None)
        if verify_claim is not None:
            verify_claim(tx)
        owner = owner_ref.get(transaction=tx).to_dict() or {}
        pin = read_pin(owner)
        if content_id is not None:
            if sync_content_document(client, uid, content_id).get(transaction=tx).exists:
                raise GoCohortRefused('upload already has durable custody', cause=RefusalCause.PRIOR_CUSTODY)
            if pin.admits_go:
                return pin
        if pin.engine != 'python' or pin.epoch >= 2**63 - 1:
            raise GoCohortRefused('owner cannot start Go handoff from this pin', cause=RefusalCause.PIN_STATE)
        if record_wal_route_enabled():
            # A sealed group still needs its original Python intake and fanout. Serialize
            # with enqueue's quota write and owner read before advancing the epoch.
            quota = client.collection(f'{store.namespace}_coalesce_quota').document('global')
            held = quota.get(transaction=tx).to_dict() or {}
            if held.get('owners', {}).get(privacy_owner_key(uid)):
                raise GoCohortRefused('coalescing receipts still draining', cause=RefusalCause.COALESCING_RECEIPT)
        snapshots: dict = {}
        assert_batch_write_allowed(client, tx, uid, snapshots=snapshots)
        user = snapshots.get('user')
        if user is None:  # A cached privacy decision cannot supply BYOK settings.
            user = user_ref.get(transaction=tx).to_dict() or {}
        require_go_cohort(uid, user)
        external = not step0_session_cohort_contains(uid)
        if external:
            # Account-policy updates keep sending notices during a rollback,
            # even after the external bucket has shrunk.
            tx.set(
                client.collection(PRIVACY_COLLECTION).document(privacy_owner_key(uid)),
                {GO_BATCH_CUSTODY: True},
                merge=True,
            )
        next_pin = EnginePin('to_go', pin.epoch + 1)
        tx.set(
            owner_ref,
            {
                'batch_engine': next_pin.engine,
                'batch_engine_epoch': next_pin.epoch,
                **({EXTERNAL_PIN: True} if external else {}),
                'handoff_started_at': datetime.now(timezone.utc),
            },
            merge=True,
        )
        return next_pin

    return begin(client.transaction())


def _expired_lease(owner, read_time):
    lease = owner.get(HANDBACK_LEASE)
    if (
        not isinstance(lease, dict)
        or not isinstance(lease.get('token'), str)
        or not lease['token']
        or type(lease.get('epoch')) is not int
        or read_pin(owner) != EnginePin('to_python', lease['epoch'])
        or not isinstance(read_time, datetime)
        or not isinstance(lease.get('until'), datetime)
    ):
        raise GoCohortRefused('invalid handback lease')
    return read_time >= lease['until']


def require_handback_reclaim(owner, read_time, cursor):
    if (
        not cursor
        or owner.get('go_batch_handback_cursor') != cursor
        or not _expired_lease(owner, read_time)
        or 'seal_only' in owner[HANDBACK_LEASE]
    ):
        raise GoCohortRefused('cannot reclaim handback lease')


def _check_handback_writer(owner, read_time, token):
    """Use the Firestore snapshot clock, including on transaction retries."""
    if HANDBACK_LEASE not in owner:
        if token is None:
            return
        raise GoCohortRefused('missing handback lease')
    if _expired_lease(owner, read_time):
        # A later privacy purge can change cancellations behind the cursor.
        # Only a fresh full-ledger comparison can restart such an import.
        if token is None and 'go_batch_handback_cursor' not in owner and 'seal_only' not in owner[HANDBACK_LEASE]:
            return
        raise GoCohortRefused('interrupted handback requires reconciliation')
    if token != owner[HANDBACK_LEASE]['token']:
        raise GoCohortRefused('handback belongs to another writer')


def park_external_go_owner(
    store, uid: str, *, operator_check=None, operator_token=None, operator_proof=None, reclaim_after=None
) -> EnginePin:
    """Fence Python admission before workerd seals the former Go epoch."""
    if step0_session_cohort_contains(uid) or not external_batch_rollback_active():
        raise GoCohortRefused('external Go Batch rollback was not observed')
    return _transition_handback(
        store,
        uid,
        sealed_epoch=None,
        operator_check=operator_check,
        operator_token=operator_token,
        operator_proof=operator_proof,
        reclaim_after=reclaim_after,
    )


def finish_external_go_handback(
    store, uid: str, sealed_epoch: int, *, operator_check=None, before_release=None, operator_token=None
) -> EnginePin:
    """Restore original upload handles before an owner can admit Python work."""
    from utils.batch_pipeline.go_session import sealed_receipts

    snap = owner_reference(store, uid).get(timeout=2, retry=None)
    owner = snap.to_dict() or {}
    _check_handback_writer(owner, snap.read_time, operator_token)
    if 'seal_only' in owner.get(HANDBACK_LEASE, {}):
        raise GoCohortRefused('dedicated handback requires private reconciliation')
    pin = read_pin(owner)
    if operator_check is None and before_release is None and pin == EnginePin('python', sealed_epoch + 1):
        return pin
    if pin != EnginePin('to_python', sealed_epoch) or owner.get(EXTERNAL_PIN) is not True:
        raise GoCustodyConflict('Go Batch handback epoch changed')
    after = owner.get('go_batch_handback_cursor', '')
    receipts = sealed_receipts(uid, sealed_epoch, after)
    if receipts:
        _project_external_receipts(
            store, uid, pin, after, receipts, operator_check=operator_check, operator_token=operator_token
        )
        return pin  # bound work on the upload retry path
    if before_release is not None:
        # Obtain external evidence only once, outside the retryable transaction.
        before_release(after)
    return _transition_handback(
        store, uid, sealed_epoch=sealed_epoch, operator_check=operator_check, operator_token=operator_token
    )


def read_seal_only_authority(client, tx, uid):
    """Use the live privacy walk, with only the account policy and deletion metadata."""
    from database.batch_pipeline_privacy import live_walk, privacy_owner_key

    key = privacy_owner_key(uid)
    masks = {
        'users': ['uid', 'data_protection_level', 'migration_status', 'private_cloud_sync_enabled'],
        'account_deletions': ['wipe_status'],
        PRIVACY_COLLECTION: [
            'generation',
            GO_BATCH_CUSTODY,
            'blocked',
            'purging',
            'go_deleting',
            'go_deletion_refused',
            'go_user_refused',
        ],
    }

    def read(doc, *, token=False):
        return doc.get(field_paths=masks[doc.parent.id], transaction=tx, timeout=2, retry=None)

    snapshot = read(client.collection(PRIVACY_COLLECTION).document(key))
    privacy = snapshot.to_dict() or {}
    generation = privacy.get('generation', 0)
    if (
        type(generation) is not int
        or generation < 0
        or privacy.get(GO_BATCH_CUSTODY) is not True
        or any(privacy.get(field, False) is not False for field in masks[PRIVACY_COLLECTION][2:])
    ):
        raise GoCohortRefused('Go privacy admission unavailable')
    snapshots = {}
    live_walk(
        client,
        tx,
        uid,
        key,
        read,
        conversation_ids=(),
        expected_generation=generation,
        snapshots=snapshots,
        live_conversations_out=None,
        live_user_out=None,
        deletion_snapshot=None,
        privacy_snapshot=snapshot,
        walk_out=None,
        verified_out=None,
        live_version_out=None,
    )
    user = snapshots.get('user')
    if not user or user.get('uid', uid) != uid or user.get('private_cloud_sync_enabled', True) is not True:
        raise GoCohortRefused('Go account unavailable')
    return generation


def _project_external_receipts(
    store, uid, expected, after, receipts, *, operator_check=None, operator_token=None, seal_only=False
):
    from google.cloud import firestore

    from database.batch_pipeline_privacy import assert_batch_write_allowed
    from database.sync_content_documents import LEDGER_RETENTION_DAYS, sync_content_document

    client = store.client
    ref = owner_reference(store, uid)
    expires = datetime.now(timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS)

    @firestore.transactional
    def project(tx):
        snap = (
            ref.get(transaction=tx, field_paths=JOB_OWNER_FIELDS, timeout=2, retry=None)
            if seal_only
            else ref.get(transaction=tx)
        )
        owner = snap.to_dict() or {}
        _check_handback_writer(owner, snap.read_time, operator_token)
        if seal_only and (
            not operator_token or not operator_check or owner[HANDBACK_LEASE].get('seal_only') is not True
        ):
            raise GoCohortRefused('dedicated handback requires reconciliation')
        if operator_check is not None:
            operator_check(tx, owner, receipts)
        if read_pin(owner) != expected:
            raise GoCustodyConflict('Go Batch handback epoch changed')
        if owner.get('go_batch_handback_cursor', '') != after:
            return  # another retry already committed this page
        if seal_only:
            read_seal_only_authority(client, tx, uid)
        else:
            assert_batch_write_allowed(client, tx, uid)
        writes = []
        for content_id, handle, cancelled in receipts:
            target = sync_content_document(client, uid, content_id)
            current = (
                target.get(transaction=tx, field_paths=JOB_RECEIPT_FIELDS, timeout=2, retry=None)
                if seal_only
                else target.get(transaction=tx)
            )
            if not current.exists:
                writes.append((target, handle, cancelled))
            elif (current.to_dict().get('engine'), current.to_dict().get('job_id')) != ('go', handle):
                raise GoCustodyConflict('upload already has conflicting durable custody')
        for target, handle, cancelled in writes:
            tx.create(
                target,
                {
                    'engine': 'go',
                    'engine_epoch': expected.epoch,
                    'job_id': handle,
                    'status': 'owner_cancelled' if cancelled else 'go_session_receipt',
                    'expires_at': expires,
                },
            )
        updates = {'go_batch_handback_cursor': receipts[-1][0]}
        if operator_token is None and HANDBACK_LEASE in owner:
            updates[HANDBACK_LEASE] = firestore.DELETE_FIELD
        tx.update(ref, updates)

    project(client.transaction(max_attempts=1) if seal_only else client.transaction())


def advance_seal_only_handback(
    store, uid, epoch, after, page, *, token, guard, proof=None, reclaim_after=None, until=None
):
    """Advance the dedicated import with SQL already fenced by the trusted caller.

    None parks the owner. Only a verified empty terminal page releases it.
    This path never invokes the ordinary seal.
    """
    if not token or not callable(guard) or step0_session_cohort_contains(uid):
        raise GoCohortRefused('invalid dedicated import')
    if page is None:
        return _transition_handback(
            store,
            uid,
            sealed_epoch=None,
            operator_token=token,
            operator_proof=proof,
            operator_check=guard,
            reclaim_after=reclaim_after,
            seal_only=True,
            operator_until=until,
        )
    if page:
        return _project_external_receipts(
            store,
            uid,
            EnginePin('to_python', epoch),
            after,
            page,
            operator_token=token,
            operator_check=guard,
            seal_only=True,
        )
    if page != []:
        raise GoCohortRefused('missing dedicated receipts')
    return _transition_handback(
        store, uid, sealed_epoch=epoch, operator_token=token, operator_check=guard, seal_only=True
    )


def _transition_handback(
    store,
    uid: str,
    *,
    sealed_epoch: int | None,
    operator_check=None,
    operator_token=None,
    operator_proof=None,
    reclaim_after=None,
    seal_only=False,
    operator_until=None,
) -> EnginePin:
    from google.cloud import firestore

    ref = owner_reference(store, uid)

    @firestore.transactional
    def transition(tx):
        snap = (
            ref.get(transaction=tx, field_paths=JOB_OWNER_FIELDS, timeout=2, retry=None)
            if seal_only
            else ref.get(transaction=tx)
        )
        owner = snap.to_dict() or {}
        pin = read_pin(owner)
        lease_update = {}
        if sealed_epoch is None and operator_token is not None:
            if not operator_token or operator_check is None or not operator_proof:
                raise GoCohortRefused('missing operator proof')
            if seal_only and reclaim_after is not None:
                lease = owner[HANDBACK_LEASE]
                if (
                    not _expired_lease(owner, snap.read_time)
                    or lease.get('seal_only') is not True
                    or lease.get('proof') != operator_proof
                    or owner.get('go_batch_handback_cursor', '') != reclaim_after
                ):
                    raise GoCohortRefused('dedicated handback changed')
            elif reclaim_after is not None:
                require_handback_reclaim(owner, snap.read_time, reclaim_after)
                if owner[HANDBACK_LEASE].get('proof') != operator_proof:
                    raise GoCohortRefused('handback receipts or privacy generation changed')
            elif pin.engine != 'to_go' or HANDBACK_LEASE in owner:
                raise GoCohortRefused('cannot claim handback lease')
            maximum = snap.read_time + timedelta(minutes=15)
            if seal_only and not (isinstance(operator_until, datetime) and snap.read_time < operator_until <= maximum):
                raise GoCohortRefused('invalid dedicated handback deadline')
            lease_update[HANDBACK_LEASE] = {
                'token': operator_token,
                'proof': operator_proof,
                **({'seal_only': True} if seal_only else {}),
                'epoch': pin.epoch,
                'until': operator_until if seal_only else maximum,
            }
        else:
            _check_handback_writer(owner, snap.read_time, operator_token)
            if seal_only and owner[HANDBACK_LEASE].get('seal_only') is not True:
                raise GoCohortRefused('foreign handback lease')
            if HANDBACK_LEASE in owner:
                lease_update[HANDBACK_LEASE] = firestore.DELETE_FIELD
        if operator_check is not None:
            # The canary must observe the exact approved state in the write
            # transaction. None means park, an empty page means release.
            operator_check(tx, owner, None if sealed_epoch is None else [])
        if sealed_epoch is not None and pin == EnginePin('python', sealed_epoch + 1):
            return pin
        if owner.get(EXTERNAL_PIN) is not True:
            raise GoCustodyConflict('owner is outside external Go Batch custody')
        if sealed_epoch is None and (pin.admits_go or pin.engine == 'to_python'):
            following = EnginePin('to_python', pin.epoch)
        elif sealed_epoch is not None and pin == EnginePin('to_python', sealed_epoch) and pin.epoch < 2**63 - 1:
            following = EnginePin('python', pin.epoch + 1)
        else:
            raise GoCustodyConflict('Go Batch handback epoch changed')
        if reclaim_after is not None:
            if not operator_token or sealed_epoch is not None:
                raise GoCohortRefused('cannot reclaim handback lease')
            tx.update(ref, lease_update)
        elif pin != following:
            tx.update(
                ref,
                {
                    'batch_engine': following.engine,
                    'batch_engine_epoch': following.epoch,
                    'go_batch_handback_cursor': firestore.DELETE_FIELD,
                    **lease_update,
                    **({EXTERNAL_PIN: firestore.DELETE_FIELD} if following.engine == 'python' else {}),
                },
            )
        return following

    return transition(store.client.transaction(max_attempts=1) if seal_only else store.client.transaction())
