"""Bound active journal uploads and recover expired attempts on the next admission.

Every physical locator is registered before create. Reclamation conditionally seals an
empty locator or pins its existing object. Neither operation deletes captured audio.
"""

from dataclasses import asdict, dataclass
from secrets import token_hex

from database.pendant_journal_page import IntakeDenied, decisions
from utils.batch_pipeline.pendant_journal_archive import Intent, close_abandoned_upload
from utils.batch_pipeline.pendant_journal_wire import MAX_BODY

RESERVATION_SECONDS = 120
MAX_ACTIVE_UPLOADS = 64
MAX_ACTIVE_BYTES = 16 * MAX_BODY


class UploadBusy(RuntimeError):
    pass


def active_reservations(snapshot):
    if not snapshot.exists:
        return {}
    active = (snapshot.to_dict() or {}).get('active')
    if not isinstance(active, dict) or len(active) > MAX_ACTIVE_UPLOADS:
        raise IntakeDenied('invalid upload reservation ledger')
    return active


@dataclass(frozen=True)
class Expired:
    logical: str
    slot: dict


def prepare_upload(repo, key, offered, size, bucket):
    if type(size) is not int or not 0 < size <= MAX_BODY:
        raise IntakeDenied('invalid pack size')
    page, intent, mid = repo._refs(key, offered)
    owner = repo._owner(key)
    quota = owner.collection('quota').document('pending')
    immutable = {
        'schema': 1,
        'key': key.payload,
        'manifest': mid,
        'bytes': size,
        'extents': [asdict(e) for e in offered],
    }
    successor = token_hex(32)

    def reserve(tx):
        repo._check(tx, key)
        repo._bounds(tx, key, offered)
        states = decisions(key, page.get(transaction=tx).to_dict(), offered)
        if 'missing' not in states:
            return states, None
        prior = intent.get(transaction=tx).to_dict() or {}
        snapshot = quota.get(transaction=tx)
        active = active_reservations(snapshot)
        now = snapshot.read_time.timestamp()
        if prior and any(prior.get(k) != v for k, v in immutable.items()):
            raise IntakeDenied('attempt identity changed')
        if intent.id in active:
            slot = active[intent.id]
            if (
                prior.get('state') != 'pending'
                or slot['object'] != prior.get('object')
                or slot['bucket'] != bucket.name
            ):
                raise IntakeDenied('inconsistent upload reservation')
            if slot['until'] > now:
                return states, Intent(key.owner_key, slot['object'])
            return Expired(intent.id, slot)
        if prior and prior.get('state') != 'retired':
            raise IntakeDenied('unknown reservation state')
        if len(active) >= MAX_ACTIVE_UPLOADS or sum(slot['size'] for slot in active.values()) + size > MAX_ACTIVE_BYTES:
            expired = [(logical, slot) for logical, slot in active.items() if slot['until'] <= now]
            if expired:
                logical, slot = max(expired, key=lambda item: item[1]['size'])
                return Expired(logical, slot)
            raise UploadBusy('live uploads at capacity')
        physical = successor if prior else intent.id
        active[intent.id] = {
            'object': physical,
            'size': size,
            'until': now + RESERVATION_SECONDS,
            'bucket': bucket.name,
        }
        tx.set(quota, {'active': active})
        tx.set(intent, {**immutable, 'state': 'pending', 'object': physical, 'bucket': bucket.name})
        return states, Intent(key.owner_key, physical)

    # Bound recovery per request. Retrying resumes the ledger left by the last commit.
    for _ in range(4):
        outcome = repo._tx(reserve)
        if not isinstance(outcome, Expired):
            return outcome
        if outcome.slot['bucket'] != bucket.name:
            raise IntakeDenied('different journal storage bucket')
        physical = outcome.slot['object']
        proof = close_abandoned_upload(bucket, Intent(key.owner_key, physical))
        stale = owner.collection('intents').document(outcome.logical)

        def reclaim(tx):
            repo._check(tx, key)
            snapshot = quota.get(transaction=tx)
            active = active_reservations(snapshot)
            if active.get(outcome.logical) != outcome.slot:
                return  # a concurrent store or another reclaimer won
            row = stale.get(transaction=tx).to_dict() or {}
            if (
                row.get('object') != physical
                or row.get('state') != 'pending'
                or snapshot.read_time.timestamp() < outcome.slot['until']
            ):
                raise IntakeDenied('stale reclaim')
            # Preserve the exact physical version under the permanent logical intent
            # before reusing its capacity. Its former writer can never commit a replacement.
            tx.set(stale.collection('pendant_journal_prior_attempts').document(physical), proof)
            tx.update(stale, {'state': 'retired'})
            del active[outcome.logical]
            tx.set(quota, {'active': active})

        repo._tx(reclaim)
    raise UploadBusy('retry after expired upload recovery')
