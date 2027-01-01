"""Inspect every approved entry without retrying a deletion or widening a manifest."""

from google.cloud import firestore

from database import legal_holds, recording_purge_control as control, session_audio_purge_jobs as jobs
from database.recording_purge_proof import inspect, precheck, require
from utils.conversations.v3 import purge_manifest


def reconcile(client):
    row = control.state(client)
    require(row['stopped'] and row.get('slots'))
    settled = 0
    waiting = 0
    try:
        for index, slot in enumerate(row['slots']):
            ref = control.receipt(client, slot)
            data = control.read_entry(ref, None, row, index)
            entry = data['entry']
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
        if row.get('lease'):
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
        latest.update(readback=control.now(), confirmed=settled, delayed=waiting)
        if not waiting:
            latest['reconciled'] = row['approval']
        tx.set(client.document(control.CONTROL), latest)

    confirm(client.transaction())
    return {'settled': settled, 'incomplete': len(row['slots']) - settled, 'delayed': waiting}
