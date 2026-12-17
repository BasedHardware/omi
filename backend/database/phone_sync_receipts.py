"""Dark phone-sync measurement worker. No route, queue or production client.

Only a recording and its ledger row that already existed at ingress can own
an attempt. No new document, secondary index, or orphan can be created here.
The local switch cannot authorize live collection.
"""

from dataclasses import dataclass
from datetime import datetime
import re
from threading import Event

from google.cloud import firestore

from config.refactor_modes import default_off, pipeline_ledger_enabled
from database import batch_pipeline_privacy, pipeline_ledger as ledger
from database._client import run_transactional
from utils.observability.fallback import record_fallback

FIRST_RECEIPT_ENV = 'PHONE_SYNC_FIRST_RECEIPT_ENABLED'
MAX_ORIGINALS = 20
MAX_SENDS = 16
MAX_HOLES = 32
MAX_FRAMES = 16384


@dataclass(frozen=True)
class Binding:
    """Frozen trusted recording identity. Never resolve a queued attempt against a new incarnation."""

    uid: str
    recording: str
    generation: int
    source_created: datetime
    ledger_created: datetime


@dataclass(frozen=True)
class Arrival:
    ordinal: int
    received_us: int
    # Flat half-open runs of source frames absent on the wire.
    holes: tuple[int, ...] = ()


def _micros(stamp):
    return round(stamp.timestamp() * 1_000_000)


def _valid(arrival, start, now):
    if not (
        type(arrival.ordinal) is int
        and 1 <= arrival.ordinal <= MAX_SENDS
        and type(arrival.received_us) is int
        and start <= arrival.received_us <= now
        and type(arrival.holes) is tuple
        and len(arrival.holes) <= MAX_HOLES * 2
        and len(arrival.holes) % 2 == 0
    ):
        return False
    previous = -1
    for edge in arrival.holes:
        if type(edge) is not int or not previous < edge <= MAX_FRAMES:
            return False
        previous = edge
    return True


def _bound_ledger(db, tx, binding):
    """Enroll live policy, source and existing ledger in the same transaction's read set."""
    sources = {}
    snapshots = {}
    batch_pipeline_privacy.assert_batch_write_allowed(
        db,
        tx,
        binding.uid,
        conversation_ids=(binding.recording,),
        expected_generation=binding.generation,
        snapshots=snapshots,
        live_conversations_out=sources,
        allow_token_mint=False,
    )
    source = sources[binding.recording]
    data = snapshots['conversations'][binding.recording]
    if not source.exists or source.create_time != binding.source_created or data.get('deleted'):
        raise ValueError('missing recording')
    if (
        snapshots['user'].get('private_cloud_sync_enabled') is not True
        or data.get('record_audio_removal_pending')
        or data.get('private_cloud_sync_enabled') is not True
    ):
        raise ValueError('recording unavailable')

    ref = ledger.ledger_ref(db, binding.uid, binding.recording)
    snap = ref.get(transaction=tx)
    row = snap.to_dict() or {}
    if (
        not snap.exists
        or snap.create_time != binding.ledger_created
        or row.get('owner_key') != ledger.owner_key(binding.uid)
    ):
        raise ValueError('missing ledger')

    born = _micros(source.create_time)
    start = max(born, _micros(snap.create_time))
    now = max(ledger.phone_receipt_now_us(), _micros(snap.read_time))
    if now >= min(born + ledger.PHONE_RECEIPT_LIFETIME * 1_000_000, _micros(row['expires_at'])):
        return None
    return ref, row, born, start, now


class ReceiptWorker:
    """Single worker for local verification. A failed safeguard stops subsequent collection and reads."""

    def __init__(self, firestore_client):
        self._db = firestore_client
        self._stopped = Event()

    def enabled(self):
        return (
            not self._stopped.is_set()
            and default_off(FIRST_RECEIPT_ENV)
            and pipeline_ledger_enabled()
            and self._db.project.startswith('demo-')
            and bool(re.fullmatch(r'127\.0\.0\.1:[0-9]+', self._db._emulator_host or ''))
        )

    def observe(self, binding: Binding, original: str, arrival: Arrival) -> bool:
        """Only the worker may call this, never on the upload path. original is a scoped HMAC."""
        return self._access(binding, original, arrival) is True

    def history(self, binding: Binding, original: str, *, closed_count: int) -> tuple[Arrival, ...] | None:
        """Internal input to frame matching. Requires an independently authenticated closing count."""
        if type(closed_count) is not int or not 1 <= closed_count <= MAX_SENDS:
            return None
        return self._access(binding, original, None, closed_count)

    def _access(self, binding, original, arrival, closed_count=None):
        try:
            if not self.enabled():
                return None
            if not (
                binding
                and type(binding.generation) is int
                and binding.generation >= 0
                and re.fullmatch('[a-f0-9]{64}', original)
                and binding.uid
                and '/' not in binding.uid
                and binding.recording
                and '/' not in binding.recording
            ):
                raise ValueError('unverified binding')

            @firestore.transactional
            def visit(tx):
                if not self.enabled():
                    return None
                current = _bound_ledger(self._db, tx, binding)
                if current is None:
                    return None
                ref, row, born, start, now = current
                identity = {'born_us': born, 'generation': binding.generation}
                evidence = row.get(ledger.PHONE_RECEIPTS, {**identity, 'originals': {}})
                if evidence.get('invalid') or any(evidence[k] != v for k, v in identity.items()):
                    raise ValueError('stale evidence')
                originals = evidence['originals']
                slots = originals.get(original, {})
                if arrival is None:
                    if set(slots) != {str(i) for i in range(1, closed_count + 1)}:
                        return None
                    result = tuple(
                        Arrival(int(k), slot['received_us'], tuple(slot['holes'])) for k, slot in slots.items()
                    )
                    if not all(_valid(item, start, now) for item in result):
                        raise ValueError('invalid stored evidence')
                    return tuple(sorted(result, key=lambda item: item.received_us))

                if not _valid(arrival, start, now):
                    raise ValueError('invalid arrival')
                slot = {'received_us': arrival.received_us, 'holes': list(arrival.holes)}
                key = str(arrival.ordinal)
                if key in slots:
                    if slots[key] != slot:
                        # Discard ambiguous history durably. A new worker must not trust the first copy.
                        tx.update(ref, {ledger.PHONE_RECEIPTS: {**identity, 'invalid': True}})
                        return False
                    return True
                slots[key] = slot
                originals[original] = slots
                if len(originals) > MAX_ORIGINALS:
                    raise ValueError('too many originals')
                if not self.enabled():
                    return None
                tx.update(ref, {ledger.PHONE_RECEIPTS: evidence})
                return True

            result = run_transactional(
                self._db, visit, attempts=1, initial_transaction=self._db.transaction(max_attempts=4)
            )
            if result is False:
                raise ValueError('ordinal reused')
            return result if self.enabled() else None
        except Exception:
            self._stopped.set()
            record_fallback(
                component='firestore_read',
                from_mode='phone_receipt',
                to_mode='off',
                reason='unavailable',
                outcome='degraded',
            )
            return None
