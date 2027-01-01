"""One serial lease. Only opaque commitments and aggregate accounting leave the owner subtree."""

from datetime import datetime, timedelta, timezone
from random import uniform
from time import sleep
from uuid import uuid4
from typing import Any

from google.cloud import firestore
from google.api_core.exceptions import Aborted

from database import go_conversation_purge as go, legal_holds, recording_purge_queries as queries
from database.recording_purge_proof import MAX_OBJECTS, digest, inspect, owner_active, require, simple_release

CONTROL = 'rollout_controls/recording_purge'
PILOT = 50
MAX_DAILY = 100
MAX_PERIOD = 65
MAX_BATCH = 100
LEASE = timedelta(seconds=55)
START_WINDOW = LEASE + timedelta(seconds=5)


def now():
    return datetime.now(timezone.utc)


def state(client, tx=None) -> dict[str, Any]:
    return _state(client.document(CONTROL).get(transaction=tx))


def _state(snap) -> dict[str, Any]:
    if not snap.exists:
        return {'epoch': 0, 'stopped': True, 'totals': {}, 'window': [], 'pilot': 0}
    row = snap.to_dict()
    require(row and type(row.get('epoch')) is int and row['epoch'] > 0 and type(row.get('stopped')) is bool)
    return row


def count(row, key, amount=1):
    totals = row['totals']
    totals[key] = totals.get(key, 0) + amount


def allowance(row, at):
    day, period = int(at.timestamp()) // 86400, int(at.timestamp()) // 1800
    for key, clock in (('day', day), ('period', period)):
        require(clock >= row[key] and type(row[key + '_used']) is int and row[key + '_used'] >= 0)
        if row[key] != clock:
            row[key], row[key + '_used'] = clock, 0
    require(0 < row['daily'] <= MAX_DAILY and 0 < row['half_hour'] <= MAX_PERIOD and 0 <= row['pilot'] <= PILOT)
    remaining = min(row['daily'] - row['day_used'], row['half_hour'] - row['period_used'])
    return min(remaining, PILOT - row['pilot']) if row['mode'] == 'pilot' else remaining


def binding(row):
    # Every receipt authenticates the same ordered scope and runtime limits.
    return digest(
        [
            row[k]
            for k in ('approval', 'mode', 'revision', 'armed_at', 'expires', 'daily', 'half_hour', 'slots', 'owners')
        ]
    )


def live(row, revision, at):
    return (
        not row['stopped']
        and revision
        and row['revision'] == revision
        and row['binding'] == binding(row)
        and row['mode'] in ('pilot', 'daily')
        and row['armed_at']
        <= at
        < row['expires']
        <= row['armed_at'] + timedelta(hours=1 if row['mode'] == 'pilot' else 24)
        and 0 <= row['cursor'] < len(row['slots']) <= (PILOT if row['mode'] == 'pilot' else MAX_BATCH)
    )


def latch(row, reason):
    row.update(epoch=row['epoch'] + 1, stopped=True, reason=reason, stopped_at=now(), remaining=0)


def stop(client, reason='operator', *, expected=None, failure=None):
    @firestore.transactional
    def commit(tx):
        row = state(client, tx)
        if expected is not None and row['epoch'] != expected:
            return
        if failure:
            count(row, failure)
        if failure and row.get('lease'):
            count(row, 'failed')
            row['lease']['failure'] = failure
        latch(row, reason)
        tx.set(client.document(CONTROL), row)

    commit(client.transaction())


def approval_digest(plan):
    return digest({k: v for k, v in plan.items() if k not in ('counts', 'oldest')})


def arm(client, plan, approval):
    """Publish the entire batch atomically. The reviewed digest includes the next epoch."""
    require(approval_digest(plan) == approval)
    entries, mode = plan['entries'], plan['mode']
    require(mode in ('pilot', 'daily') and 0 < len(entries) <= (PILOT if mode == 'pilot' else MAX_BATCH))
    require(len({e['uid'] for e in entries}) == len(entries))
    require(plan['revision'] and 0 < plan['seconds'] <= (3600 if mode == 'pilot' else 86400))
    require(all(0 < len(e['manifest']['objects']) <= MAX_OBJECTS and len(str(e).encode()) <= 700000 for e in entries))

    require(sum(len(str(e).encode()) for e in entries) <= 7500000)

    @firestore.transactional
    def commit(tx):
        old = state(client, tx)
        at = now()
        require(old['stopped'] and not old.get('lease') and old['epoch'] + 1 == plan['epoch'])
        require(not old.get('slots') or old.get('reconciled') == old['approval'])
        require(plan['cutoff'] <= at <= plan['cutoff'] + timedelta(hours=1))
        slots = [digest([plan['epoch'], e]) for e in entries]
        users = [owner_active(client, tx, e['uid']) for e in entries]
        row: dict[str, Any] = dict(
            old,
            epoch=plan['epoch'],
            mode=mode,
            approval=approval,
            slots=slots,
            cursor=0,
            stopped=False,
            proved=0,
            quarantined=0,
            confirmed=0,
            abandoned=0,
            wiped=0,
            owners=[digest([plan['epoch'], e['uid']]) for e in entries],
            batch_epoch=plan['epoch'],
            readback=None,
            delayed=0,
            delayed_readback_due=None,
            reason='',
            armed_at=at,
            heartbeat=at,
            expires=at + timedelta(seconds=plan['seconds']),
            revision=plan['revision'],
            daily=plan['daily'],
            half_hour=plan['half_hour'],
            lease=None,
            backlog=plan['counts']['scanned'],
            oldest=plan['oldest'],
            cutoff=plan['cutoff'],
        )
        row['binding'] = binding(row)
        row['growth'] = row['backlog'] - old['backlog'] if 'backlog' in old else None
        for key in ('day', 'day_used', 'period', 'period_used'):
            row.setdefault(key, 0)
        row['remaining'] = allowance(row, at)
        require(row['remaining'] > 0 and (mode != 'pilot' or row['pilot'] + len(entries) <= PILOT))
        for key, value in plan['counts'].items():
            count(row, key, value)
        for user, slot, entry in zip(users, slots, entries):
            tx.create(
                user.collection(queries.RECEIPTS).document(slot),
                {
                    'entry': entry,
                    'slot': slot,
                    'epoch': row['epoch'],
                    'attempts': 0,
                    'approval': approval,
                    'binding': row['binding'],
                    'state': 'approved',
                    'removed': 0,
                },
            )
        tx.set(client.document(CONTROL), row)

    commit(client.transaction())


def receipt(client, slot):
    hits = queries.receipts(client, slot)
    require(len(hits) == 1)
    return hits[0].reference


def read_entry(ref, tx, row, index):
    return _entry(ref, ref.get(transaction=tx).to_dict(), row, index)


def _entry(ref, data, row, index):
    slot = row['slots'][index]
    require(
        data
        and 0 < len(data['entry']['manifest']['objects']) <= MAX_OBJECTS
        and data['slot'] == slot == digest([data['epoch'], data['entry']])
        and data['approval'] == row['approval']
        and data['binding'] == row['binding'] == binding(row)
    )
    require(ref.path == f"users/{data['entry']['uid']}/{queries.RECEIPTS}/{slot}")
    return data


def record_proof(client, previous, revision, proved):
    @firestore.transactional
    def commit(tx):
        row = state(client, tx)
        if row['epoch'] != previous['epoch'] or row['proved'] != previous['proved'] or row['lease']:
            return False
        require(live(row, revision, now()) and row['proved'] < proved <= len(row['slots']))
        tx.update(client.document(CONTROL), {'proved': proved, 'heartbeat': now()})
        return True

    return commit(client.transaction())


def reserve(client, previous, ref, revision):
    token = uuid4().hex

    @firestore.transactional
    def commit(tx):
        row, at = state(client, tx), now()
        if row['lease'] or row['epoch'] != previous['epoch'] or row['cursor'] != previous['cursor']:
            return None
        require(live(row, revision, at))
        require(row['proved'] == len(row['slots']))
        if allowance(row, at) <= 0:
            return None
        data = read_entry(ref, tx, row, row['cursor'])
        require(data['epoch'] == row['epoch'] and data['state'] in ('approved', 'retry'))
        entry = data['entry']
        # Recheck due state here. Full proof runs in the claim transaction
        # and again under the gate before any object is issued.
        root = ref.parent.parent.collection('conversations').document(entry['rid'])
        current = root.get(transaction=tx).to_dict() or {}
        require(not current.get('deleted') and not current.get('v3_audio_erased'))
        simple_release(current, entry['rid'], at)
        require(inspect(client, tx, entry['uid'], entry['rid']) == entry['proof'])
        at = now()
        if at + START_WINDOW > row['expires'] or allowance(row, at) <= 0:
            return None
        row['lease'] = {'token': token, 'until': at + LEASE, 'slot': data['slot']}
        row['heartbeat'] = at
        row['day_used'] += 1
        row['period_used'] += 1
        if row['mode'] == 'pilot':
            row['pilot'] += 1
        row['remaining'] = allowance(row, at)
        count(row, 'admitted')
        if data['attempts']:
            count(row, 'retried')
        tx.update(ref, {'attempts': data['attempts'] + 1, 'state': 'reserved', 'token': token})
        tx.set(client.document(CONTROL), row)
        return token, entry

    # Break synchronized lock upgrades between competing sweepers. Only
    # explicit server aborts are retryable, never a missing acknowledgement.
    for attempt in range(3):
        try:
            return commit(client.transaction(max_attempts=1))
        except (Aborted, ValueError) as error:
            if not (isinstance(error, Aborted) or isinstance(error.__cause__, Aborted)):
                raise
            if attempt < 2:
                sleep(uniform(0.03, 0.2))
    return None


def verify(client, tx, ref, token, revision, gate, *, claimed):
    refs = [client.document(CONTROL), ref]
    if gate:
        docs = legal_holds.read_under_audio_gate(tx, client, ref.parent.parent.id, gate, refs)
    else:
        docs = {d.reference.path: d for d in client.get_all(refs, transaction=tx)}
    row, at = _state(docs[CONTROL]), now()
    require(live(row, revision, at) and row['lease'] and row['lease']['token'] == token and row['lease']['until'] > at)
    data = _entry(ref, docs[ref.path].to_dict(), row, row['cursor'])
    require(
        data['epoch'] == row['epoch']
        and data['token'] == token
        and data['state'] == 'reserved'
        and row['lease']['slot'] == data['slot']
    )
    entry = data['entry']
    require(inspect(client, tx, entry['uid'], entry['rid'], claimed=claimed) == entry['proof'])
    require(now() < row['lease']['until'])
    return row, data


def outcome(row, failed):
    if row['mode'] == 'pilot':
        if failed:
            latch(row, 'execution')
        return
    window = row['window'] = (row['window'] + [int(failed)])[-100:]
    if window[-2:] == [1, 1] or len(window) >= 20 and sum(window) * 20 >= len(window):
        latch(row, 'failure_rate')


def finish(client, ref, token, revision, gate, *, retry=False, defer=False):
    """A retry is permitted only for a known error before the claim."""

    @firestore.transactional
    def commit(tx):
        row, data = verify(client, tx, ref, token, revision, gate, claimed=not (retry or defer))
        entry = data['entry']
        row.update(lease=None, heartbeat=now())
        if not defer:
            outcome(row, retry)
        if retry or defer:
            require(data['removed'] == 0)
            count(row, 'deferred' if defer else 'failed')
            tx.update(ref, {'state': 'retry'})
        else:
            require(gate and data['removed'] == len(entry['manifest']['objects']))
            root = client.collection('users').document(entry['uid']).collection('conversations').document(entry['rid'])
            go.arm(tx, client, entry['uid'], entry['rid'], {}, owner_deleted=True)
            tx.update(root, {'v3_audio_purge_pending': False, 'audio_files': []})
            tx.update(ref, {'state': 'settled', 'settled_at': now()})
            row['cursor'] += 1
            count(row, 'settled')
            if row['cursor'] == len(row['slots']) or (row['mode'] == 'pilot' and row['pilot'] == PILOT):
                latch(row, 'complete')
        tx.set(client.document(CONTROL), row)

    commit(client.transaction())


def progress(client, ref, token, revision, gate):
    """Prove the claimed history under the account gate before the first erasure."""

    @firestore.transactional
    def commit(tx):
        _, data = verify(client, tx, ref, token, revision, gate, claimed=True)
        require(not data.get('gate') and data['removed'] == 0)
        tx.update(ref, {'gate': gate})

    commit(client.transaction())


def fence_object(client, token, revision, epoch, slot):
    # The gate transaction has just read the hold and pinned this unit.
    row = state(client)
    at = now()
    require(live(row, revision, at) and row['epoch'] == epoch)
    lease = row['lease']
    require(lease and lease['token'] == token and lease['slot'] == slot == row['slots'][row['cursor']])
    require(at < lease['until'])


def acknowledge(client, batch, ref, removed, size):
    # The gate update precondition prevents a second acknowledgement or a
    # stale writer after recovery. Record even a delete that raced a stop.
    batch.update(ref, {'removed': removed})
    batch.update(
        client.document(CONTROL),
        {
            'totals.generations': firestore.Increment(1),
            'totals.bytes': firestore.Increment(size),
        },
    )
    batch.commit(retry=None)


def tick(client, revision):
    @firestore.transactional
    def commit(tx):
        row = state(client, tx)
        if row['stopped']:
            return row
        at = now()
        row['heartbeat'] = at
        if row['lease'] and at >= row['lease']['until']:
            latch(row, 'unknown')
            count(row, 'unknown')
            count(row, 'failed')
        elif not row['lease'] and at + START_WINDOW > row['expires']:
            latch(row, 'expired')
        elif not live(row, revision, at):
            latch(row, 'fence')
        else:
            row['remaining'] = allowance(row, at)
            if row['mode'] == 'pilot' and row['pilot'] == PILOT and not row['lease']:
                latch(row, 'complete')
        tx.set(client.document(CONTROL), row)
        return row

    return commit(client.transaction())
