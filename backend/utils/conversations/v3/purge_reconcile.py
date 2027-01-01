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
    settled = 0
    waiting = 0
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
            require(data['removed'] == (len(entry['manifest']['objects']) if done else 0))
            require(precheck(client, entry['uid'], entry['rid'], claimed=done, settled=done) == entry['proof'])
            purge_manifest.check(client, entry, data['removed'])
            if done:
                settled += 1
                waiting += int(control.now() < data['settled_at'] + jobs.PASSES[-1])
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
            wiped=len(wiped), abandoned=len(abandoned), readback=control.now(), confirmed=settled, delayed=waiting
        )
        if not waiting:
            latest['reconciled'] = row['approval']
        tx.set(client.document(control.CONTROL), latest)

    confirm(client.transaction())
    return {
        'wiped': len(wiped),
        'abandoned': len(abandoned),
        'settled': settled,
        'incomplete': len(row['slots']) - settled,
        'delayed': waiting,
    }


def settle(client):
    """Read back an unanswered last delete. Never resend a storage operation."""
    row = control.state(client)
    lease = row['lease']
    require(row['stopped'] and lease and lease['until'] <= control.now())
    ref = control.receipt(client, lease['slot'])
    data = control.read_entry(ref, None, row, row['cursor'])
    require(data['state'] == 'reserved' and data['token'] == lease['token'] and data.get('gate'))
    entry = data['entry']
    uid, rid = entry['uid'], entry['rid']
    versions = entry['manifest']['objects']
    require(precheck(client, uid, rid, claimed=True) == entry['proof'])
    observed = purge_manifest.inventory(client, uid, rid)
    if observed != {**entry['manifest'], 'objects': []} or len(versions) - data['removed'] not in (0, 1):
        # A present version does not rule out a late RPC. Keep the gate pinned.
        return {'quarantined': 1, 'settled': 0}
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

    @firestore.transactional
    def confirm(tx):
        latest = control.state(client, tx)
        require(latest == row and control.read_entry(ref, tx, row, row['cursor']) == data)
        legal_holds.assert_no_destructive_operation_transaction(tx, client, uid=uid)
        require(inspect(client, tx, uid, rid, claimed=True) == entry['proof'])
        root = client.collection('users').document(uid).collection('conversations').document(rid)
        if data['removed'] < len(versions):
            control.count(latest, 'generations')
            control.count(latest, 'bytes', versions[-1]['bytes'])
        control.count(latest, 'settled')
        latest.update(cursor=row['cursor'] + 1, lease=None)
        go.arm(tx, client, uid, rid, {}, owner_deleted=True)
        tx.update(root, {'v3_audio_purge_pending': False, 'audio_files': []})
        tx.update(ref, {'state': 'settled', 'settled_at': control.now(), 'removed': len(versions)})
        tx.set(client.document(control.CONTROL), latest)

    confirm(client.transaction())
    return {'quarantined': 0, 'settled': 1}
