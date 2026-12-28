"""Read the batch engine fence from an existing owner transaction snapshot."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from config.go_batch import (
    byok_sync_route_contains,
    external_batch_rollback_active,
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

    def follows_receipt(self, row: Mapping) -> bool:
        """``row`` is an ordinary file Go took before this epoch, as a handback left it in the content ledger."""
        taken = row.get('engine_epoch')
        return (
            row.get('engine') == 'go'
            and row.get('status') == 'go_session_receipt'
            and 'kind' not in row
            and 'record_content_id' not in row
            and type(taken) is int
            and 0 < taken < self.epoch
        )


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


def is_reserved_recording(job: Mapping) -> bool:
    """All that an account moved to the Go engine still commits in Python."""
    binding = job.get('projection_binding') or {}
    return (
        binding.get('native_record') is True
        and binding.get('record_origin') is True
        and job.get('record_lane_owner') in ('batch_live_v1', 'batch_sync_v1')
        and binding.get('target_conversation_id') == job.get('conversation_id')
    )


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
        for key in ('batch_engine', 'batch_engine_epoch', EXTERNAL_PIN, 'go_batch_handback_cursor')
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


def _require_no_held_group(store, tx, uid):
    # Unconditional, independent of the Record WAL route flag:
    # A sealed group still needs its original Python intake and fanout. Serialize
    # with enqueue's quota write and owner read before advancing the epoch.
    from database.batch_pipeline_privacy import privacy_owner_key

    quota = store.client.collection(f'{store.namespace}_coalesce_quota').document('global')
    held = quota.get(transaction=tx).to_dict() or {}
    if held.get('owners', {}).get(privacy_owner_key(uid)):
        raise GoCohortRefused('coalescing receipts still draining', cause=RefusalCause.COALESCING_RECEIPT)


def _allowed_user(client, tx, uid, *, live=False) -> dict:
    """The account settings, once the privacy authority allows batch writes."""
    from database.batch_pipeline_privacy import assert_batch_write_allowed

    snapshots: dict = {}
    assert_batch_write_allowed(client, tx, uid, snapshots=snapshots, live=live)
    user = snapshots.get('user')
    if user is None:  # A cached privacy decision cannot supply BYOK settings.
        user = client.collection('users').document(uid).get(transaction=tx).to_dict() or {}
    return user


def begin_go_handoff(
    store, uid: str, *, content_id: str | None = None, mobile_wal_ids: tuple[str, ...] = ()
) -> EnginePin:
    """Start the first leg of the seal after checking current owner eligibility."""
    from google.cloud import firestore

    from database.batch_pipeline_privacy import privacy_owner_key
    from database.sync_content_documents import sync_content_document
    from utils.batch_pipeline.go_session import require_ready_transport

    _require_session_route(uid)
    require_ready_transport(uid)
    client = store.client
    owner_ref = owner_reference(store, uid)

    @firestore.transactional
    def begin(tx):
        # A journal-specific store must still own its lease when the first pin commits.
        verify_claim = getattr(store, 'verify_claim', None)
        if verify_claim is not None:
            verify_claim(tx)
        owner = owner_ref.get(transaction=tx).to_dict() or {}
        pin = read_pin(owner)
        if content_id is not None:
            if mobile_wal_ids:
                from database.batch_pipeline_store import FirestoreTransaction
                from database.mobile_late_identity import require_unclaimed

                require_unclaimed(FirestoreTransaction(client, store.namespace, tx), uid, content_id, mobile_wal_ids)
            if sync_content_document(client, uid, content_id).get(transaction=tx).exists:
                raise GoCohortRefused('upload already has durable custody', cause=RefusalCause.PRIOR_CUSTODY)
            if pin.admits_go:
                return pin
        if pin.engine != 'python' or pin.epoch >= 2**63 - 1:
            raise GoCohortRefused('owner cannot start Go handoff from this pin', cause=RefusalCause.PIN_STATE)
        _require_no_held_group(store, tx, uid)
        require_go_cohort(uid, _allowed_user(client, tx, uid))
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


def park_external_go_owner(store, uid: str, *, operator_check=None) -> EnginePin:
    """Fence Python admission before workerd seals the former Go epoch."""
    # Only an operator check (a signed, locked request) may park, at any percent; serving never does.
    if step0_session_cohort_contains(uid) or (operator_check is None and not external_batch_rollback_active()):
        raise GoCohortRefused('external Go Batch rollback was not observed')
    return _transition_handback(store, uid, sealed_epoch=None, operator_check=operator_check)


def finish_external_go_handback(
    store, uid: str, sealed_epoch: int, *, operator_check=None, before_release=None
) -> EnginePin:
    """Restore original upload handles before an owner can admit Python work."""
    from utils.batch_pipeline.go_session import sealed_receipts

    owner = owner_reference(store, uid).get(timeout=2, retry=None).to_dict() or {}
    pin = read_pin(owner)
    if operator_check is None and before_release is None and pin == EnginePin('python', sealed_epoch + 1):
        return pin
    if pin != EnginePin('to_python', sealed_epoch) or owner.get(EXTERNAL_PIN) is not True:
        raise GoCustodyConflict('Go Batch handback epoch changed')
    after = owner.get('go_batch_handback_cursor', '')
    receipts = sealed_receipts(uid, sealed_epoch, after)
    if receipts:
        _project_external_receipts(store, uid, pin, after, receipts, operator_check=operator_check)
        return pin  # bound work on the upload retry path
    if before_release is not None:
        # Obtain external evidence only once, outside the retryable transaction.
        before_release(after)
    return _transition_handback(store, uid, sealed_epoch=sealed_epoch, operator_check=operator_check)


def _early_destination(store, tx, uid) -> Engine | None:
    """Where a parked owner goes without waiting for its Go epoch to drain, or None to keep waiting.

    Go, when it would take the owner as a first move now: work left in the old epoch finishes there.
    Python, when the account turned cloud sync off: Go takes no new uploads of that owner. It still finishes
    what it accepted before, in the old epoch. Every other privacy refusal keeps today's path.
    """
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    try:
        user = _allowed_user(store.client, tx, uid, live=True)  # The move never rests on a remembered decision.
        if account_recording_policy_denies(user):
            return 'python'
        _require_no_held_group(store, tx, uid)
        require_go_cohort(uid, user)
    except (BatchPrivacyBlocked, GoCohortRefused):
        return None
    return 'to_go'


def _settled_pins(epoch: int) -> tuple[EnginePin, EnginePin]:
    return EnginePin('to_go', epoch + 1), EnginePin('python', epoch + 1)


def settle_parked_go_owner(store, uid: str, epoch: int) -> EnginePin:
    """Move a parked owner on with its receipts while Go intake is open, one page per call.

    An owner with no early destination takes the ordinary handback, which waits for the drain.
    """
    from utils.batch_pipeline.go_session import sealed_receipts

    owner = owner_reference(store, uid).get(timeout=2, retry=None).to_dict() or {}
    pin = read_pin(owner)
    if pin in _settled_pins(epoch):
        return pin
    if _early_destination(store, None, uid) is None:
        return finish_external_go_handback(store, uid, epoch)
    if pin != EnginePin('to_python', epoch) or owner.get(EXTERNAL_PIN) is not True:
        raise GoCustodyConflict('Go Batch handback epoch changed')
    after = owner.get('go_batch_handback_cursor', '')
    receipts = sealed_receipts(uid, epoch, after, early=True)
    if receipts:
        _project_external_receipts(store, uid, pin, after, receipts)
        return pin  # bound work on the upload retry path
    return _settle_early(store, uid, epoch)


def _settle_early(store, uid: str, epoch: int) -> EnginePin:
    """The empty page proved every receipt is in the ledger. Pick the engine and move in one transaction."""
    from google.cloud import firestore

    ref = owner_reference(store, uid)

    @firestore.transactional
    def settle(tx):
        owner = ref.get(transaction=tx).to_dict() or {}
        pin = read_pin(owner)
        if pin in _settled_pins(epoch):
            return pin
        if pin != EnginePin('to_python', epoch) or owner.get(EXTERNAL_PIN) is not True:
            raise GoCustodyConflict('Go Batch handback epoch changed')
        engine = _early_destination(store, tx, uid)
        if engine is None:
            raise GoCohortRefused('owner settings changed during the handback')
        tx.update(
            ref,
            {
                'batch_engine': engine,
                'batch_engine_epoch': epoch + 1,
                'go_batch_handback_cursor': firestore.DELETE_FIELD,
                **(
                    {EXTERNAL_PIN: firestore.DELETE_FIELD}
                    if engine == 'python'
                    else {'handoff_started_at': datetime.now(timezone.utc)}
                ),
            },
        )
        return EnginePin(engine, epoch + 1)

    return settle(store.client.transaction())


def _project_external_receipts(store, uid, expected, after, receipts, *, operator_check=None):
    from google.cloud import firestore

    from database.batch_pipeline_privacy import assert_batch_write_allowed
    from database.sync_content_documents import LEDGER_RETENTION_DAYS, sync_content_document

    client = store.client
    ref = owner_reference(store, uid)
    expires = datetime.now(timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS)

    @firestore.transactional
    def project(tx):
        owner = ref.get(transaction=tx).to_dict() or {}
        if operator_check is not None:
            operator_check(tx, owner, receipts)
        pin = read_pin(owner)
        if operator_check is None and pin in _settled_pins(expected.epoch):
            return  # another retry already committed every page
        if pin != expected:
            raise GoCustodyConflict('Go Batch handback epoch changed')
        if owner.get('go_batch_handback_cursor', '') != after:
            return  # another retry already committed this page
        assert_batch_write_allowed(client, tx, uid)
        writes = []
        for content_id, handle, cancelled in receipts:
            target = sync_content_document(client, uid, content_id)
            current = target.get(transaction=tx)
            row = current.to_dict() or {}
            if not current.exists:
                writes.append((tx.create, target, handle, cancelled))
            elif expected.follows_receipt(row):
                # Go took this failed file again. The later receipt answers for it: its handle can differ if the
                # file decoded differently, and its recording can have been deleted since.
                writes.append((tx.set, target, handle, cancelled))
            elif (row.get('engine'), row.get('job_id')) != ('go', handle):
                raise GoCustodyConflict('upload already has conflicting durable custody')
        for write, target, handle, cancelled in writes:
            write(
                target,
                {
                    'engine': 'go',
                    'engine_epoch': expected.epoch,
                    'job_id': handle,
                    'status': 'owner_cancelled' if cancelled else 'go_session_receipt',
                    'expires_at': expires,
                },
            )
        tx.update(ref, {'go_batch_handback_cursor': receipts[-1][0]})

    project(client.transaction())


def _transition_handback(store, uid: str, *, sealed_epoch: int | None, operator_check=None) -> EnginePin:
    from google.cloud import firestore

    ref = owner_reference(store, uid)

    @firestore.transactional
    def transition(tx):
        owner = ref.get(transaction=tx).to_dict() or {}
        pin = read_pin(owner)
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
        if pin != following:
            tx.update(
                ref,
                {
                    'batch_engine': following.engine,
                    'batch_engine_epoch': following.epoch,
                    'go_batch_handback_cursor': firestore.DELETE_FIELD,
                    **({EXTERNAL_PIN: firestore.DELETE_FIELD} if following.engine == 'python' else {}),
                },
            )
        return following

    return transition(store.client.transaction())
