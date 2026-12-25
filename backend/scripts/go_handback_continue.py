#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Continue parked external handbacks. See go_handback_continue.md for the private pipe format."""

import json
import logging
import os
import re
import stat
import sys
import time

from config import go_batch
from config.go_routing import Intake, admits, decide
from config.rollout_cohorts import valid_uid
from database import batch_engine_pin as fence, rollout_cohorts
from database.batch_go_privacy import GO_BATCH_CUSTODY
from database.batch_pipeline_privacy import PRIVACY_COLLECTION, read_batch_owner_snapshot
from database.batch_pipeline_store import FirestoreStore
from database.sync_content_documents import sync_content_document
from utils.batch_pipeline.go_session import is_handle
from utils.staging_fence import PROD_FIRESTORE_PROJECT, PROD_NAMED_DATABASES

CURSOR = 'go_batch_handback_cursor'
MAX_OWNERS = 5
MAX_CALLS = 2  # Same bound as resume_external_handback, including the empty page.
WORKERD = 'https://workerd-intake.internal.omi.me'


def require(condition):
    if not condition:
        raise ValueError('refused')


def production_store():
    protected = os.getenv('GO_BATCH_SESSION_UID_ALLOWLIST', '').strip()
    require(
        go_batch.production_session_cohort()
        and not os.getenv('FIRESTORE_EMULATOR_HOST')
        and go_batch.session_log_configured()
        and go_batch.workerd_endpoint() == (WORKERD, WORKERD)
        and ',' not in protected
        and valid_uid(protected)
    )
    store = FirestoreStore('batch_pipeline_prod')
    client = store.client
    require(client.project == PROD_FIRESTORE_PROJECT and client._database in PROD_NAMED_DATABASES)
    return store


def valid_cursor(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def check_subject(uid, epoch):
    require(
        valid_uid(uid)
        and uid.isprintable()
        and len(uid.encode()) <= 128
        and uid not in ('.', '..')
        and not go_batch.step0_session_cohort_contains(uid)
        and type(epoch) is int
        and 0 < epoch < 2**63 - 1
    )


def validate_request(request, mode):
    require(mode in ('dry', 'canary', 'batch'))
    require(type(request) is list and len(request) == 2)
    revision, rows = request
    require(type(revision) is int and revision > 0 and type(rows) is list)
    require(1 <= len(rows) - int(mode == 'batch') <= MAX_OWNERS)
    require(mode != 'canary' or len(rows) == 1)
    seen = set()
    for row in rows:
        require(type(row) is list and len(row) == 3)
        uid, epoch, cursor = row
        check_subject(uid, epoch)
        require(uid not in seen and valid_cursor(cursor))
        seen.add(uid)
    return revision, rows


def read_control(store, revision, *, transaction=None):
    if transaction is None:
        ramp = rollout_cohorts.read_ramp(firestore_client=store.client)
    else:
        ref = store.client.collection(rollout_cohorts.COLLECTION).document(rollout_cohorts.RAMP_DOC_ID)
        ramp = rollout_cohorts.normalize_ramp_document(
            ref.get(transaction=transaction, timeout=2, retry=None).to_dict()
        )
    require(ramp and ramp['revision'] == revision)
    prod = ramp['envs']['prod']
    # An operator handback works at any percent: the lock and the signed revision are the authority.
    require(prod['locked_by'] and prod['locked_by'].strip())
    return prod


def require_not_admitting(store, uid, control):
    """A handback starts or continues only while the one routing decision says Go would not take this owner's
    upload: Go custody needs intake paused (the percent never applies to it); a parked owner always finishes.

    Otherwise a retry is admitted to Go while the epoch is sealed and drained.
    """
    intake = rollout_cohorts.read_go_batch_intake(firestore_client=store.client)
    state = Intake.OPEN if rollout_cohorts.go_batch_intake_open(intake) else Intake.PAUSED
    percent = control['percents'].get(go_batch.GO_BATCH_BUCKET_PERCENT, 0)
    in_bucket = percent > 0 and go_batch.cohort_bucket(uid, go_batch.GO_BATCH_BUCKET_PERCENT) < percent
    owner = fence.owner_reference(store, uid).get(timeout=2, retry=None).to_dict() or {}
    require(not admits(decide(fence.read_pin(owner).engine, state, in_bucket)))


def check_authority(store, uid, owner_key, transaction, get, read_budget):
    privacy = get(store.client.collection(PRIVACY_COLLECTION).document(owner_key))
    generation = privacy.get('generation', 0)
    require(type(generation) is int and generation >= 0 and privacy.get(GO_BATCH_CUSTODY) is True)
    for key in ('blocked', 'purging', 'go_deleting', 'go_deletion_refused', 'go_user_refused'):
        require(privacy.get(key, False) is False)
    snapshots = {}
    read_batch_owner_snapshot(
        store.client,
        transaction,
        uid,
        conversation_ids=(),
        expected_generation=generation,
        snapshots=snapshots,
        read_budget=read_budget,
    )
    user = snapshots['user']
    require(user and user.get('uid', uid) == uid and user.get('private_cloud_sync_enabled', True) is True)
    return generation


def observe(store, row):
    """Read the owner, authority and last imported ledger entry at one snapshot."""
    uid, epoch, original = row

    def read(view):
        def get(ref):
            return ref.get(transaction=view.transaction, timeout=2, retry=None).to_dict() or {}

        ref = fence.owner_reference(store, uid)
        owner = get(ref)
        pin = fence.read_pin(owner)
        if pin == fence.EnginePin('python', epoch + 1):
            require(fence.EXTERNAL_PIN not in owner and CURSOR not in owner)
            cursor = None
        else:
            require(pin == fence.EnginePin('to_python', epoch) and owner.get(fence.EXTERNAL_PIN) is True)
            cursor = owner.get(CURSOR)
            require(valid_cursor(cursor))

        generation = check_authority(store, uid, ref.id, view.transaction, get, view.read_budget)
        ledger = get(sync_content_document(store.client, uid, cursor or original))
        require(
            ledger.get('engine') == 'go'
            and type(ledger.get('engine_epoch')) is int
            and ledger['engine_epoch'] == epoch
            and ledger.get('status') in ('go_session_receipt', 'owner_cancelled')
            and is_handle(ledger.get('job_id', ''))
        )
        return pin, cursor, generation

    return store.run_read_only(read)


def run(store, request, mode='dry'):
    revision, rows = validate_request(request, mode)
    control = read_control(store, revision)
    if mode == 'batch':
        canary, *rows = rows
        require_not_admitting(store, canary[0], control)
        require(observe(store, canary)[1] is None)
    targets = []
    for row in rows:
        require_not_admitting(store, row[0], control)
        state = observe(store, row)
        require(state[1] == row[2])
        targets.append((row, state))
    if mode == 'dry':
        require(read_control(store, revision) == control)
        return 'eligible'

    for row, state in targets:
        uid, epoch, _ = row
        for _ in range(MAX_CALLS):
            time.sleep(2)
            require(observe(store, row) == state and read_control(store, revision) == control)
            require_not_admitting(store, uid, control)
            try:
                result = fence.finish_external_go_handback(store, uid, epoch)
            finally:
                # An exception can follow a commit. Observe, but never retry an uncertain call.
                following = observe(store, row)
                require(read_control(store, revision) == control)
            pin, cursor, generation = following
            require(result == pin and generation == state[2])
            if cursor is None:
                break
            require(cursor > state[1])
            state = following
        else:
            return 'page_limit'
    return 'complete'


def main(argv, pipe):
    try:
        mode = {(): 'dry', ('--apply-canary',): 'canary', ('--apply-after-canary',): 'batch'}[tuple(argv)]
        require(stat.S_ISFIFO(os.fstat(pipe.fileno()).st_mode))
        raw = pipe.read(8193)
        require(len(raw) <= 8192)
        outcome = run(production_store(), json.loads(raw), mode)
    except (Exception, KeyboardInterrupt):
        # Even parser errors and SDK tracebacks may contain private input.
        outcome = 'stopped'
    print(f'outcome={outcome}', flush=True)
    return 0 if outcome in ('eligible', 'complete') else 1


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    sys.exit(main(sys.argv[1:], sys.stdin.buffer))
