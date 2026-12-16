"""Read the batch engine fence from an existing owner transaction snapshot."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from config.go_batch import (
    external_batch_rollback_active,
    external_session_cohort_contains,
    session_cohort_contains,
    session_log_configured,
    step0_session_cohort_contains,
)
from config.rollout_cohorts import legacy_sync_mode
from database.batch_account_authority import account_authority_writer_enabled
from database.batch_account_authority_schema import PRIVACY_COLLECTION, account_recording_policy_denies
from database.batch_go_privacy import GO_BATCH_CUSTODY
from database.batch_pipeline_privacy import privacy_owner_key
from utils.observability import batch_rollout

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
        for key in ('batch_engine', 'batch_engine_epoch', EXTERNAL_PIN, 'go_batch_handback_cursor')
        if key in owner
    }


class GoCohortRefused(RuntimeError):
    """The owner cannot enter the first Go cohort."""


class GoCustodyConflict(GoCohortRefused):
    """Existing durable custody cannot be reconciled with the handback."""


def require_go_cohort(uid: str, user: Mapping) -> None:
    """Check owner settings that still require Python admission."""
    if not user:
        raise GoCohortRefused('owner settings unavailable')
    if requires_python_byok(user):
        raise GoCohortRefused('BYOK active or unknown')
    if not session_cohort_contains(uid) or not session_log_configured():
        raise GoCohortRefused('Go session cohort or transport unavailable')
    if not step0_session_cohort_contains(uid) and (
        account_recording_policy_denies(dict(user))
        or legacy_sync_mode(uid) != 'dark'
        or not account_authority_writer_enabled()
    ):
        raise GoCohortRefused('external Go Batch requires dark legacy intake and the account authority writer')


def requires_python_byok(user: Mapping) -> bool:
    byok = user.get('byok', {})
    return not isinstance(byok, Mapping) or byok.get('active', False) is not False


def owner_reference(store, uid: str):
    return store.client.collection(f'{store.namespace}_owners').document(privacy_owner_key(uid))


def begin_go_handoff(store, uid: str, *, content_id: str | None = None) -> EnginePin:
    """Start the first leg of the seal after checking current owner eligibility."""
    from google.cloud import firestore

    from database.batch_pipeline_privacy import assert_batch_write_allowed
    from database.sync_content_documents import sync_content_document
    from utils.batch_pipeline.go_session import require_ready_transport

    if not session_cohort_contains(uid) or not session_log_configured():
        raise GoCohortRefused('Go session cohort or transport unavailable')
    require_ready_transport(uid)
    client = store.client
    owner_ref = owner_reference(store, uid)
    user_ref = client.collection('users').document(uid)

    @firestore.transactional
    def begin(tx):
        owner = owner_ref.get(transaction=tx).to_dict() or {}
        pin = read_pin(owner)
        if content_id is not None:
            if sync_content_document(client, uid, content_id).get(transaction=tx).exists:
                raise GoCohortRefused('upload already has durable custody')
            if pin.admits_go:
                return pin
        if pin.engine != 'python' or pin.epoch >= 2**63 - 1:
            raise GoCohortRefused('owner cannot start Go handoff from this pin')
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


def park_external_go_owner(store, uid: str) -> EnginePin:
    """Fence Python admission before workerd seals the former Go epoch."""
    if step0_session_cohort_contains(uid) or not external_batch_rollback_active():
        raise GoCohortRefused('external Go Batch rollback was not observed')
    return _transition_handback(store, uid, sealed_epoch=None)


def python_owns_wal(tx, uid: str) -> bool:
    """Recheck inside the receipt transaction. Another upload can re-enroll after a seal."""
    return read_pin(tx.get('owners', privacy_owner_key(uid))).engine == 'python'


def park_external_record_owner(store, uid, expected: EnginePin, conversation_id, record_owner) -> EnginePin:
    """An active ramp can yield only the observed epoch for an existing Python record."""
    if (
        step0_session_cohort_contains(uid)
        or not external_session_cohort_contains(uid)
        or not expected.admits_go
        or expected.epoch >= 2**63 - 1
        or not conversation_id
        or record_owner not in ('batch_live_v1', 'batch_sync_v1', 'legacy_final_pass_v1')
    ):
        raise GoCohortRefused('not an external record upload')

    def park(tx):
        key = privacy_owner_key(uid)
        owner = tx.get('owners', key)
        if read_pin(owner) != expected or owner.get(EXTERNAL_PIN) is not True or 'go_batch_handback_cursor' in owner:
            raise GoCohortRefused('external record pin changed')
        tx.check_privacy(uid, (conversation_id,))
        target = tx.get('conversations', f'{uid}/{conversation_id}')
        if target.get('record_lane_owner') != record_owner:
            raise GoCohortRefused('record owner changed')
        tx.put('owners', key, {**owner, 'batch_engine': 'to_python'})
        return EnginePin('to_python', expected.epoch)

    return store.run(park)


def finish_external_go_handback(store, uid: str, sealed_epoch: int) -> EnginePin:
    """Restore original upload handles before an owner can admit Python work."""
    from utils.batch_pipeline.go_session import sealed_receipts

    owner = owner_reference(store, uid).get(timeout=2, retry=None).to_dict() or {}
    pin = read_pin(owner)
    if pin == EnginePin('python', sealed_epoch + 1):
        return pin
    if pin != EnginePin('to_python', sealed_epoch) or owner.get(EXTERNAL_PIN) is not True:
        raise GoCustodyConflict('Go Batch handback epoch changed')
    after = owner.get('go_batch_handback_cursor', '')
    receipts = sealed_receipts(uid, sealed_epoch, after)
    if receipts:
        _project_external_receipts(store, uid, pin, after, receipts)
        return pin  # bound work on the upload retry path
    return _transition_handback(store, uid, sealed_epoch=sealed_epoch)


def _project_external_receipts(store, uid, expected, after, receipts):
    from google.cloud import firestore

    from database.batch_pipeline_privacy import assert_batch_write_allowed
    from database.sync_content_documents import LEDGER_RETENTION_DAYS, sync_content_document

    client = store.client
    ref = owner_reference(store, uid)
    expires = datetime.now(timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS)

    @firestore.transactional
    def project(tx):
        owner = ref.get(transaction=tx).to_dict() or {}
        if read_pin(owner) != expected:
            raise GoCustodyConflict('Go Batch handback epoch changed')
        if owner.get('go_batch_handback_cursor', '') != after:
            return  # another retry already committed this page
        assert_batch_write_allowed(client, tx, uid)
        writes = []
        for content_id, handle, cancelled in receipts:
            target = sync_content_document(client, uid, content_id)
            current = target.get(transaction=tx)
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
        tx.update(ref, {'go_batch_handback_cursor': receipts[-1][0]})

    project(client.transaction())


def _transition_handback(store, uid: str, *, sealed_epoch: int | None) -> EnginePin:
    from google.cloud import firestore

    ref = owner_reference(store, uid)

    @firestore.transactional
    def transition(tx):
        owner = ref.get(transaction=tx).to_dict() or {}
        pin = read_pin(owner)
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
