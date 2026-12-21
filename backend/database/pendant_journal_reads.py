"""Coordinate bounded original reads, worker handoff and owner erasure on one Firestore fence."""

from secrets import token_hex

from database.batch_pipeline_privacy import privacy_owner_key
from database.pendant_journal_page import IntakeDenied
from utils.batch_pipeline.pendant_journal_archive import Intent, Original, read_pack
from utils.batch_pipeline.pendant_journal_wire import Extent

MAX_READ_SECONDS = 45
MAX_READERS = 64


def live_readers(snapshot):
    now = snapshot.read_time.timestamp()
    readers = (snapshot.to_dict() or {}).get('readers', {})
    if not isinstance(readers, dict):
        raise IntakeDenied('invalid reader fence')
    return now, {token: until for token, until in readers.items() if until > now}


def read_for_processing(repo, bucket, uid, key, claimed):
    if key.owner_key != privacy_owner_key(uid):
        raise IntakeDenied('foreign processing owner')
    owner = repo._owner(key)
    work = owner.collection('pendant_journal_work').document(claimed['id'])
    token = token_hex(16)

    def verify_claim(tx, now):
        row = work.get(transaction=tx).to_dict() or {}
        if (
            row != claimed
            or row.get('state') != 'claimed'
            or row.get('key') != key.payload
            or row.get('until', 0) <= now
        ):
            raise IntakeDenied('expired or superseded work')
        return row

    def begin(tx):
        snapshot = repo._check(tx, key)
        now, readers = live_readers(snapshot)
        row = verify_claim(tx, now)
        if len(readers) >= MAX_READERS:
            raise IntakeDenied('processing reads at capacity')
        record = owner.collection('intents').document(row['pack']).get(transaction=tx).to_dict() or {}
        if record.get('state') != 'stored' or record.get('key') != key.payload:
            raise IntakeDenied('original unavailable')
        readers[token] = min(now + MAX_READ_SECONDS, row['until'])
        tx.update(owner, {'readers': readers})
        return record, row

    def finish(tx):
        snapshot = repo._check(tx, key)
        now, readers = live_readers(snapshot)
        verify_claim(tx, now)
        if token not in readers:
            raise IntakeDenied('read authorization expired')
        del readers[token]
        tx.update(owner, {'readers': readers})

    def cancel(tx):
        snapshot = owner.get(transaction=tx)
        state = snapshot.to_dict() or {}
        if state.get('generation') != key.generation or token not in state.get('readers', {}):
            return
        _, readers = live_readers(snapshot)
        readers.pop(token, None)
        changes: dict = {'readers': readers}
        if state.get('state') == 'draining' and not readers:
            changes['state'] = 'erasing'
        tx.update(owner, changes)

    record, row = repo._tx(begin)
    try:
        original = Original(intent=Intent(key.owner_key, record['object']), **record['original'])
        inventory = tuple(Extent(**e) for e in record['extents'])
        bodies = read_pack(bucket, uid, original, key.source, inventory)
        index = dict(zip(inventory, bodies, strict=True))
        result = [(extent, index[extent]) for extent in (Extent(**e) for e in row['extents'])]
        # Only a committed handoff can expose bytes to the worker. An erasure
        # or takeover that raced the download aborts this transaction.
        repo._tx(finish)
        return result
    except Exception:
        repo._tx(cancel)
        raise


def fence_owner(repo, key, verify_erasure):
    """Close account-wide admission immediately. True grants physical erasure after reads drain."""
    owner = repo._owner(key)

    def close(tx):
        verify_erasure(tx, key)
        snapshot = owner.get(transaction=tx)
        current = snapshot.to_dict() or {}
        if current.get('generation') != key.generation or current.get('state') not in ('open', 'draining', 'erasing'):
            raise IntakeDenied('stale or unknown owner erasure')
        _, readers = live_readers(snapshot)
        target = 'draining' if readers else 'erasing'
        if current.get('state') != target or current.get('readers', {}) != readers:
            tx.update(owner, {'state': target, 'readers': readers})
        return not readers

    return repo._tx(close)
