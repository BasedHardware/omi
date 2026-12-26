"""Partial finish and serial continuation; no complete-seal authority."""

from datetime import datetime, timedelta, timezone

from google.cloud import firestore
from prometheus_client import Counter

from config.capture_retention import RETAINED_AT
from config import record_partial as config
from config import record_seal_repair as repair_config
from config.record_audio import record_identity, require_record_audio_barrier
from database import mobile_late_metrics, record_pause_custody as custody
from database._client import run_transactional
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreTransaction
from database import record_repair_hold as repair_hold
from database.record_producer_marker import pushd_marker_patch
from database.sync_content_documents import LEDGER_RETENTION_DAYS
from utils.batch_pipeline.record_producer_proof import producer_tokens_dead, leases_would_release
from database import record_token_lease_metrics as lease_metrics
from config import record_seal_rules as lease
from utils.batch_pipeline.input_retention import sync_input_age_deleted

PAYER_REFUSALS = Counter('omi_record_audio_partial_byok_refusals_total', 'Partial finishes refused for BYOK')

NEXT_PAGE_ALLOWANCE = 'record_partial_next_page'


def continuation_refusal(store, pending):
    """Fresh row/payer read immediately before continuation storage IO."""

    def read(tx):
        row = tx.get('conversations', f"{pending['owner_id']}/{pending['conversation_id']}")
        job = tx.get('jobs', pending['segment_id'])
        if RETAINED_AT in row:
            return 'state_changed'
        if row.get('discarded'):
            return 'discarded_refused'
        if (job.get('policy') or {}).get('provider_reason') == 'byok':
            return 'byok_refused'
        if job.get('state') != 'record_pending':
            return 'state_changed'
        if job.get('lease_recovery'):
            # A full projection of the old sealed inventory must settle before
            # a partial fill, otherwise that older full pass could erase it.
            content, original = record_identity(pending['owner_id'], pending['conversation_id'])
            intake = tx.get('intakes', 'bp_' + content)
            ledger = tx.get('content', f"{pending['owner_id']}/{content}")
            if intake:
                if ledger.get('status') != 'completed':
                    return 'state_changed'
            else:
                previous = tx.get('jobs', original)
                if previous and previous.get('state') != 'committed':
                    return 'state_changed'
        return None

    return store.run(read)


def renew_page_receipt(store, uid, content, now):
    """Keep the receipt of an unfinished page. Delivery of the page's units needs it, so it may not expire first."""

    def commit(tx):
        ledger = tx.get('content', f'{uid}/{content}')
        if not ledger or ledger.get('status') == 'completed' or not config.receipt_expiring(ledger, now):
            return False
        ledger['expires_at'] = datetime.fromtimestamp(now, timezone.utc) + timedelta(days=LEDGER_RETENTION_DAYS)
        tx.put('content', f'{uid}/{content}', ledger)
        return True

    return store.run(commit)


def finish_partial(store, path, *, reason, proof, now, register=None, preview=False, retry_aged=False):
    """Fresh transactional fence, including producer completion during planning.

    The complete planner's refusal is diagnostic only. This path checks its own
    age, producer and privacy authorities and can only write a partial marker.
    """
    if not config.enabled() or reason not in config.REASONS:
        return 'disabled'
    _, uid, _, cid = path.split('/')
    _, segment = record_identity(uid, cid)
    row_ref = store.client.collection('users').document(uid).collection('conversations').document(cid)

    observation = {}

    @firestore.transactional
    def commit(raw):
        observation.clear()
        tx = FirestoreTransaction(store.client, store.namespace, raw)
        row = tx.get('conversations', f'{uid}/{cid}')
        if RETAINED_AT in row:
            return 'state_changed'
        selected_segment = segment
        job = tx.get('jobs', segment)
        if row.get('record_audio_partial') and not job.get('partial_coordinator'):
            from database.batch_pipeline_record_lease_recovery import recovery_segment

            recovery = recovery_segment(uid, cid)
            continuation = tx.get('jobs', recovery)
            if continuation.get('partial_coordinator'):
                selected_segment, job = recovery, continuation
        if not config.enabled():
            return 'disabled'
        if not proof or not proof.get('resource_version') or not producer_tokens_dead({}, proof):
            return 'state_changed'
        if row.get('record_lane_owner') not in {'batch_live_v1', 'batch_sync_v1'}:
            return 'not_batch_owned'
        if row.get('record_audio_closed') and not row.get('record_audio_partial'):
            return 'already_closed'
        if row.get('status') != 'completed':
            return 'not_completed'
        if (
            row.get('deleted')
            or row.get('discarded')
            or row.get('uses_custom_stt')
            or not row.get('private_cloud_sync_enabled')
            or row.get('data_protection_level') not in {None, 'standard', 'enhanced'}
        ):
            return 'privacy_refused'
        finish = row.get('finished_at')
        if not isinstance(finish, datetime) or finish.tzinfo is None or now - finish.timestamp() < config.WAIT_SECONDS:
            return 'not_aged'
        if row.get('record_upload_sessions') and not producer_tokens_dead(
            row['record_upload_sessions'], proof, uid=uid, row=row, job=job
        ):
            observation['would'] = leases_would_release(row['record_upload_sessions'], proof, uid=uid, row=row, job=job)
            return 'upload_pending'
        if job and (job.get('state') not in {'record_pending', 'partial_retired'} or not job.get('record_content_id')):
            return 'not_pending'
        if not job:
            if register is None or row.get('record_lane_owner') != 'batch_live_v1':
                return 'not_pending'
            job = register(tx, uid, cid, row)
            # The registration plan uses zero for deterministic comparison. Only a new reservation starts here.
            job['enqueued_at'] = now
        if (job.get('policy') or {}).get('provider_reason') == 'byok':
            return 'byok_refused'
        tx.check_privacy(uid, (cid,), expected_generation=job['privacy_generation'])
        if repair_hold.is_held(uid, cid):
            return 'repair_hold'
        mark = row.get('record_audio_partial') or {}
        aged_retry = retry_aged and repair_config.jobs_enabled()
        if config.partial_barrier(row) and job.get('partial_coordinator'):
            if not (
                aged_retry and job.get('state') in {'record_pending', 'partial_retired'} and config.repair_due(row, now)
            ):
                return 'already_partial'
        if preview:
            return 'partial_eligible'
        mark = {
            'version': 1,
            'reason': mark.get('reason', reason),
            'finished_at': finish,
            'upload_revision': row.get('record_upload_revision'),
            'generation': mark.get('generation', 0),
            'applied_generation': mark.get('applied_generation', 0),
            'finished_partial_at': mark.get('finished_partial_at', datetime.fromtimestamp(now, timezone.utc)),
        }
        if applied_at := (row.get('record_audio_partial') or {}).get('applied_at'):
            mark['applied_at'] = applied_at
        if aged_retry:
            mark['repair_attempted_at'] = datetime.fromtimestamp(now, timezone.utc)
        # A changed upload revision or proof-gated aged retry reopens the
        # coordinator, preserving its existing coverage and barrier generations.
        job.update(state='record_pending', partial_coordinator=True, partial_reason=mark['reason'], available_at=now)
        if job.get('partial_run') and job['partial_run'].get('retired_at'):
            job['partial_run'] = {**job['partial_run'], 'inventory_changed_at': now, 'next_inventory_at': now}
            job['partial_run'].pop('retired_at')
        if aged_retry and job.get('partial_run'):
            job['partial_run'] = {**job['partial_run'], 'next_inventory_at': now}
        if not producer_tokens_dead({}, proof):
            return 'state_changed'
        observation['expired'] = lease.token_lease_serving(uid) and leases_would_release(
            row.get('record_upload_sessions'),
            proof,
            uid=uid,
            row=row,
            job=job,
        )
        observation['paused'] = custody.seal_fields(row)
        tx.put('jobs', selected_segment, job)
        tx.flush()
        raw.update(
            row_ref,
            {
                'record_audio_closed': False,
                'record_audio_partial': mark,
                **observation['paused'],
                'record_upload_sessions': {},
                **pushd_marker_patch(row, {}),
            },
        )
        return 'partial_finished'

    try:
        result = run_transactional(store.client, commit, transient=True)
        if result == 'partial_finished' and observation.get('paused'):
            custody.observe(custody.SEALS)
        if result == 'partial_finished' and observation.get('expired'):
            lease_metrics.EXPIRED_SEALED.inc()
        if result == 'upload_pending' and observation.get('would'):
            lease_metrics.EXPIRED_WOULD.inc()
        if result == 'byok_refused':
            PAYER_REFUSALS.inc()
        return result
    except BatchPrivacyBlocked:
        return 'privacy_refused'


def longest_waits(waiting: dict, limit: int) -> dict:
    """The recordings that wait longest, as many as the day and each account's share have room for."""
    listed: dict = {}
    accounts: dict[str, int] = {}
    total = 0
    for key, turn in sorted(waiting.items(), key=lambda item: (item[1]['since'], item[0])):
        used = accounts.get(turn['account'], 0)
        if (total and total + turn['units'] > limit) or used + turn['units'] > config.next_page_account_units(limit):
            continue
        listed[key] = turn
        total += turn['units']
        accounts[turn['account']] = used + turn['units']
        if len(listed) == config.NEXT_PAGE_MAX_LISTED:
            break
    return listed


def next_page_turn(tx, pending: dict, run: dict, units: int, now: float, *, take=False) -> bool:
    """Whether this recording may admit its next page behind an open one now. ``take`` uses the allowance for it.

    The day begins with an hour in which nothing is admitted and the longest waits are listed. Then a recording goes ahead
    when its page fits behind all listed ones that wait longer. Accounts appear only as the hash the jobs carry.
    """
    # Not at import time: the seal row must not load the web framework.
    from utils.batch_pipeline.scheduler import owner_key

    limit = config.next_page_daily_units(now)
    if not limit:
        return False
    day, elapsed = config.next_page_day(now)
    state: dict = tx.get('control', NEXT_PAGE_ALLOWANCE)
    if state.get('day') != day.strftime('%Y-%m-%d'):
        state = {'day': day.strftime('%Y-%m-%d'), 'units': 0, 'accounts': {}, 'waiting': {}}
    key, account, waiting = pending['segment_id'], owner_key(pending['owner_id']), state['waiting']
    # A run planned before this field existed waits at most since its recording was registered.
    since = run.get('waiting_since', pending.get('enqueued_at', now))
    turn = {'since': since, 'units': units, 'account': account}
    if elapsed < config.NEXT_PAGE_LISTING_SECONDS:
        listed = longest_waits({**waiting, key: turn}, limit)
        if listed != waiting:
            tx.put('control', NEXT_PAGE_ALLOWANCE, {**state, 'waiting': listed})
        return False
    ahead = state['units']
    if elapsed < config.NEXT_PAGE_TURNS_SECONDS:  # Later a listed recording that never came holds nobody back.
        ahead += sum(t['units'] for k, t in waiting.items() if (t['since'], k) < (turn['since'], key))
    used = state['accounts'].get(account, 0)
    if (ahead and ahead + units > limit) or used + units > config.next_page_account_units(limit):
        return False
    if take:
        state = {
            'day': state['day'],
            'units': state['units'] + units,
            'accounts': {**state['accounts'], account: used + units},
            'waiting': {k: t for k, t in waiting.items() if k != key},
        }
        tx.put('control', NEXT_PAGE_ALLOWANCE, state)
    return True


def update_run(
    store, pending, barrier, expected_run, run, *, now, applied=False, completed_page=None, next_page_units=0
):
    """CAS the coordinator and marker in one transaction; never overwrite text.

    ``next_page_units`` is set when the run continues behind an open page; without allowance nothing is written.
    """
    uid, cid, segment = pending['owner_id'], pending['conversation_id'], pending['segment_id']
    row_ref = store.client.collection('users').document(uid).collection('conversations').document(cid)

    committed_row = None

    @firestore.transactional
    def commit(raw):
        nonlocal committed_row
        committed_row = None
        tx = FirestoreTransaction(store.client, store.namespace, raw)
        row = tx.get('conversations', f'{uid}/{cid}')
        job = tx.get('jobs', segment)
        if (
            RETAINED_AT in row
            or not config.enabled()
            or job.get('state') != 'record_pending'
            or not job.get('partial_coordinator')
            or job.get('partial_run') != expected_run
        ):
            return False
        if row.get('deleted') or row.get('discarded') or (job.get('policy') or {}).get('provider_reason') == 'byok':
            return False
        require_record_audio_barrier(row, expected=barrier)
        tx.check_privacy(uid, (cid,), expected_generation=pending['privacy_generation'])
        if repair_hold.is_held(uid, cid):
            return False
        if next_page_units and not next_page_turn(tx, pending, expected_run, next_page_units, now, take=True):
            return False
        mark = dict(row['record_audio_partial'])
        waited_for = int(mark.get('generation') or 0)
        held = waited_for == 0 or int(mark.get('applied_generation') or 0) < waited_for
        mark['generation'] = run['generation']
        if applied and mark.get('applied_generation') != run['generation']:
            mark['applied_generation'] = run['generation']
            if held:
                # The repair that held the card ends here: the text is whole (utils/conversations/v3/quiet_late.py).
                # One that starts and ends with this write, for audio sent twice, never held it.
                mark['applied_at'] = datetime.fromtimestamp(now, timezone.utc)
        job.update(partial_run=run, available_at=run['next_inventory_at'] if run.get('complete') else now + 60)
        if run.get('retired_at'):
            job['state'] = 'partial_retired'
        # Attach the encrypted plan to the coordinator's normal audio outbox.
        if run.get('plan_uri'):
            job['audio_uri'] = run['plan_uri']
        sync_input_age_deleted(job)
        tx.put('jobs', segment, job)
        tx.flush()
        raw.update(row_ref, {'record_audio_closed': False, 'record_audio_partial': mark})
        if completed_page and row.get('record_retry_partial'):
            committed_row = row
        return True

    changed = run_transactional(store.client, commit, transient=True)
    if changed and committed_row is not None and completed_page:
        mobile_late_metrics.observe_page(store.client, pending, committed_row, *completed_page)
    return changed
