"""Read the batch engine fence from an existing owner transaction snapshot."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

Engine = Literal['python', 'to_go', 'go', 'to_python']


@dataclass(frozen=True)
class EnginePin:
    engine: Engine = 'python'
    epoch: int = 0

    @property
    def admits_go(self) -> bool:
        return self.engine in ('to_go', 'go')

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
        raise InvalidEnginePin('invalid batch engine fence')
    return EnginePin(engine, epoch)


def require_python_admission(owner: Mapping) -> None:
    pin = read_pin(owner)
    if pin.admits_go:
        raise GoAdmissionRequired(pin)


def pin_fields(owner: Mapping) -> dict:
    """Preserve the stored fence verbatim, even if it cannot authorize work."""
    return {key: owner[key] for key in ('batch_engine', 'batch_engine_epoch') if key in owner}


class GoCohortRefused(RuntimeError):
    """The owner cannot enter the first Go cohort."""


def require_go_cohort(uid: str, user: Mapping) -> None:
    """Check serving entry points using the same gates as their Python producers."""
    from config.batch_pipeline import live_record_enabled_for
    from config import batch_pipeline_coalescing, batch_pipeline_source_reuse

    if not user:
        raise GoCohortRefused('owner settings unavailable')
    if live_record_enabled_for(uid):
        raise GoCohortRefused('native record enabled')
    # Both switches apply fleet-wide. A later request can supply the device,
    # conversation and session needed to use either producer.
    if batch_pipeline_coalescing.enabled():
        raise GoCohortRefused('upload coalescing enabled')
    if batch_pipeline_source_reuse.enabled():
        raise GoCohortRefused('batch source reuse enabled')
    byok = user.get('byok', {})
    if not isinstance(byok, Mapping) or byok.get('active', False) is not False:
        raise GoCohortRefused('BYOK active or unknown')


def begin_go_handoff(store, uid: str) -> EnginePin:
    """Start the first leg of the seal after checking current owner eligibility."""
    from google.cloud import firestore

    from database.batch_pipeline_privacy import assert_batch_write_allowed, privacy_owner_key

    client = store.client
    owner_ref = client.collection(f'{store.namespace}_owners').document(privacy_owner_key(uid))
    user_ref = client.collection('users').document(uid)

    @firestore.transactional
    def begin(tx):
        owner = owner_ref.get(transaction=tx).to_dict() or {}
        pin = read_pin(owner)
        if pin.engine != 'python' or pin.epoch >= 2**63 - 1:
            raise GoCohortRefused('owner cannot start Go handoff from this pin')
        snapshots: dict = {}
        assert_batch_write_allowed(client, tx, uid, snapshots=snapshots)
        user = snapshots.get('user')
        if user is None:  # A cached privacy decision cannot supply BYOK settings.
            user = user_ref.get(transaction=tx).to_dict() or {}
        require_go_cohort(uid, user)
        next_pin = EnginePin('to_go', pin.epoch + 1)
        tx.set(
            owner_ref,
            {
                'batch_engine': next_pin.engine,
                'batch_engine_epoch': next_pin.epoch,
                'handoff_started_at': datetime.now(timezone.utc),
            },
            merge=True,
        )
        return next_pin

    return begin(client.transaction())
