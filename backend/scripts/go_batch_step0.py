"""Run the reviewed protected-owner handoff inside the serving Sync image."""

import logging
import os
import sys

from google.cloud import firestore

from config.go_batch import production_session_cohort, session_log_configured
from config.rollout_cohorts import valid_uid
from database.batch_engine_pin import EXTERNAL_PIN, EnginePin, begin_go_handoff, owner_reference, read_pin
from database.batch_pipeline_store import FirestoreStore
from utils.batch_pipeline import go_session


def handback(store, uid):
    """Park admission, seal the SQL epoch, then reopen Python with a new epoch."""
    ref = owner_reference(store, uid)
    client = store.client

    @firestore.transactional
    def transition(tx, sealed=None):
        owner = ref.get(transaction=tx).to_dict() or {}
        pin = read_pin(owner)
        if EXTERNAL_PIN in owner:
            raise ValueError('external custody')
        if sealed is None:
            if pin.engine in ('python', 'to_python'):
                return pin
            if not pin.admits_go or pin.epoch >= 2**63 - 1:
                raise ValueError('invalid handback pin')
            following = EnginePin('to_python', pin.epoch)
        else:
            following = EnginePin('python', sealed.epoch + 1)
            if pin == following:
                return pin
            if pin != sealed:
                raise ValueError('handback epoch changed')
        tx.update(ref, {'batch_engine': following.engine, 'batch_engine_epoch': following.epoch})
        return following

    parked = transition(client.transaction())
    if parked.engine == 'python':
        return parked
    # Protected uploads use the Step 0 path without an external content journal.
    # Unexpected external receipts require investigation before restoring Python.
    try:
        receipts = go_session.sealed_receipts(uid, parked.epoch, '')
    except go_session.GoEpochDraining:
        return parked
    if receipts:
        raise ValueError('unexpected external custody receipts')
    return transition(client.transaction(), parked)


def run(direction):
    owners = [uid.strip() for uid in os.getenv('GO_BATCH_SESSION_UID_ALLOWLIST', '').split(',') if uid.strip()]
    if (
        direction not in ('handoff', 'handback')
        or not production_session_cohort()
        or not session_log_configured()
        or os.getenv('FIRESTORE_EMULATOR_HOST')
        or len(owners) != 1
        or not valid_uid(owners[0])
    ):
        raise ValueError('invalid protected Step 0 configuration')
    uid = owners[0]
    store = FirestoreStore('batch_pipeline_prod')
    if direction == 'handoff':
        # This writer probes readiness itself before changing the pin.
        return begin_go_handoff(store, uid)
    go_session.require_ready_transport(uid)
    return handback(store, uid)


def main():
    try:
        pin = run(sys.argv[1])
    except Exception:
        # SDK errors can contain document paths, headers or response details.
        print('Step 0 operation refused or incomplete. Check readiness and custody before retrying.', file=sys.stderr)
        return 1
    if pin.engine == 'to_python':
        print(f'status=draining engine=to_python epoch={pin.epoch} Retry handback after Go work drains.')
        return 2
    print(f'engine={pin.engine} epoch={pin.epoch}')
    return 0


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    sys.exit(main())
