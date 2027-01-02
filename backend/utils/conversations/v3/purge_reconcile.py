"""Inspect every approved entry without retrying a deletion or widening a manifest."""

from uuid import uuid4

from google.cloud import firestore

from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from database import (
    go_conversation_purge as go,
    recording_purge_queries as queries,
    legal_holds,
    recording_purge_control as control,
    session_audio_purge_jobs as jobs,
)
from database.recording_purge_proof import digest, inspect, precheck, require
from utils.conversations.v3 import purge_manifest


def reconcile(client, *, wiped_owners=()):
    row = control.state(client)
    require(row['stopped'] and row.get('slots'))
    require(row['binding'] == control.binding(row))
    owners = {digest([row['batch_epoch'], uid]): uid for uid in wiped_owners}
    wiped = {}
    abandoned = []
    quarantined = 0
    settled = 0
    # A scan begun before a writer window closes cannot certify its end.
    started = control.now()
    deadlines = []
    try:
        for index, slot in enumerate(row['slots']):
            hits = queries.receipts(client, slot)
            if not hits:
                uid = owners.get(row['owners'][index])
                require(uid)
                wiped[slot] = uid
                continue
            require(len(hits) == 1)
            ref = hits[0].reference
            data = control.read_entry(ref, None, row, index)
            entry = data['entry']
            if data['attempts'] == 0:
                require(index >= row['cursor'] and data['state'] in ('approved', 'abandoned') and not data['removed'])
                abandoned.append(ref)
                continue
            done = data['state'] == 'settled'
            require(done == (index < row['cursor']))
            partial = data['state'] == 'quarantined'
            if partial:
                require(0 <= data['removed'] < len(entry['manifest']['objects']))
                require(data.get('gate') or data['removed'] == 0)
                quarantined += 1
            else:
                require(data['removed'] == (len(entry['manifest']['objects']) if done else 0))
            require(
                precheck(client, entry['uid'], entry['rid'], claimed=done or partial, settled=done) == entry['proof']
            )
            purge_manifest.check(client, entry, data['removed'])
            if done:
                settled += 1
                due = data['settled_at'] + jobs.PASSES[-1]
                if started < due:
                    deadlines.append(due)
            elif partial:
                continue
            elif data['state'] == 'reserved':
                require(row['lease'] and row['lease']['slot'] == slot and row['lease']['until'] <= control.now())
            else:
                require(data['state'] in ('approved', 'retry', 'unclaimed'))
    except Exception:
        control.stop(client, 'mismatch', expected=row['epoch'])
        raise

    @firestore.transactional
    def confirm(tx):
        latest = control.state(client, tx)
        require(latest == row and latest['stopped'])
        for slot, uid in wiped.items():
            marker = client.collection(ACCOUNT_DELETION_COLLECTION).document(uid).get(transaction=tx)
            user = client.collection('users').document(uid)
            require((marker.to_dict() or {}).get('wipe_status') == 'completed')
            require(not user.get(transaction=tx).exists)
            require(not user.collection(queries.RECEIPTS).document(slot).get(transaction=tx).exists)
        if row.get('lease') and row['lease']['slot'] in wiped:
            latest['lease'] = None
        elif row.get('lease'):
            # Release a reservation only when it was never claimed,
            # with every original version still present and the old epoch dead.
            index = row['cursor']
            ref = control.receipt(client, row['lease']['slot'])
            data = control.read_entry(ref, tx, row, index)
            entry = data['entry']
            require(data['state'] == 'reserved' and data['token'] == row['lease']['token'])
            legal_holds.assert_no_destructive_operation_transaction(tx, client, uid=entry['uid'])
            require(inspect(client, tx, entry['uid'], entry['rid']) == entry['proof'])
            tx.update(ref, {'state': 'unclaimed'})
            latest['lease'] = None
        for ref in abandoned:
            tx.update(ref, {'state': 'abandoned'})
        latest.update(
            quarantined=quarantined,
            wiped=len(wiped),
            abandoned=len(abandoned),
            readback=control.now(),
            confirmed=settled,
            delayed=len(deadlines),
            delayed_readback_due=min(deadlines, default=None),
        )
        if not deadlines:
            latest['reconciled'] = row['approval']
        tx.set(client.document(control.CONTROL), latest)

    confirm(client.transaction())
    return {
        'quarantined': quarantined,
        'wiped': len(wiped),
        'abandoned': len(abandoned),
        'settled': settled,
        'incomplete': len(row['slots']) - settled,
        'delayed': len(deadlines),
    }


def settle(client):
    """Read back an interrupted serial delete. Never resend a storage operation."""
    row = control.state(client)
    lease = row['lease']
    require(row['stopped'] and lease and lease['until'] <= control.now())
    ref = control.receipt(client, lease['slot'])
    data = control.read_entry(ref, None, row, row['cursor'])
    require(data['state'] == 'reserved' and data['token'] == lease['token'])
    entry = data['entry']
    uid, rid = entry['uid'], entry['rid']
    versions = entry['manifest']['objects']
    removed = data['removed']
    require(0 <= removed <= len(versions))
    # Serial issue and acknowledgement mean at most one extra version can
    # have disappeared. Resolve that RPC independently of the whole batch.
    # With no durable gate binding no delete could have started. Require
    # the complete original manifest and a positively verified claim below.
    require(data.get('gate') or removed == 0)
    missing = bool(data.get('gate')) and removed < len(versions) and purge_manifest.version_absent(versions[removed])
    if missing:
        authority = dict(
            kind=legal_holds.AUDIO_GATE_KIND,
            token=data['gate'],
            target='receipt',
            unit='controlled',
            claim=uuid4().hex,
            firestore_client=client,
        )
        if legal_holds.claim_stuck_remote_erasure(uid, **authority, lease=60):
            require(legal_holds.settle_claimed_remote_erasure(uid, **authority, release=True))
    confirmed = removed + int(missing)
    remaining = len(versions) - confirmed
    require(precheck(client, uid, rid, claimed=True) == entry['proof'])
    purge_manifest.check(client, entry, confirmed)

    @firestore.transactional
    def confirm(tx):
        latest = control.state(client, tx)
        require(latest == row and control.read_entry(ref, tx, row, row['cursor']) == data)
        legal_holds.assert_no_destructive_operation_transaction(tx, client, uid=uid)
        require(inspect(client, tx, uid, rid, claimed=True) == entry['proof'])
        if missing:
            control.count(latest, 'generations')
            control.count(latest, 'bytes', versions[removed]['bytes'])
        latest['lease'] = None
        if remaining:
            # No new deletion authority. Keep the tombstone, pending root,
            # remaining manifest and a distinct, durable incomplete receipt.
            control.count(latest, 'quarantined')
            latest['quarantined'] = 1
            tx.update(ref, {'state': 'quarantined', 'removed': confirmed, 'quarantined_at': control.now()})
        else:
            control.count(latest, 'settled')
            latest['cursor'] += 1
            root = client.collection('users').document(uid).collection('conversations').document(rid)
            go.arm(tx, client, uid, rid, {}, owner_deleted=True)
            tx.update(root, {'v3_audio_purge_pending': False, 'audio_files': []})
            tx.update(ref, {'state': 'settled', 'settled_at': control.now(), 'removed': confirmed})
        tx.set(client.document(control.CONTROL), latest)

    try:
        confirm(client.transaction())
    except legal_holds.DestructiveOperationInProgress:
        # A present version cannot rule out a late request. Keep both fences.
        return {'quarantined': 1, 'settled': 0, 'unresolved': True, 'remaining': remaining}
    return {
        'quarantined': int(bool(remaining)),
        'settled': int(not remaining),
        'unresolved': False,
        'remaining': remaining,
    }
