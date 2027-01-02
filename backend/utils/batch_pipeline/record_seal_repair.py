"""Exact-job record seal repair. Plans stay private; public reports are aggregates."""

from collections import Counter
from contextlib import nullcontext
from datetime import datetime
import hashlib
import json
import logging
import math
import time
from typing import Any

from utils.observability.queue_flow import record_queue_rows
from google.cloud import firestore
from config.capture_retention import RETAINED_AT
from config.record_seal_rules import overlap_trim_enabled, upload_failed_repair_enabled
from config import record_seal_repair as repair_config

from database import record_pause_custody as custody
from database import record_repair_hold as repair_hold
from database._client import run_transactional
from database.record_audio import observe_record_sealed
from database.record_producer_marker import pushd_marker_patch
from database import pipeline_ledger
from database.batch_pipeline_privacy import assert_batch_write_allowed, BatchPrivacyBlocked
from utils.batch_pipeline.contracts import Priority, WorkItem
from utils.batch_pipeline.live import retained_record_units
from utils.batch_pipeline.metrics import RECORD_SEAL_ORPHAN_PARKED
from utils.batch_pipeline.record_barrier import validate_record_tail
from utils.batch_pipeline.record_producer_proof import producer_tokens_dead, leases_would_release
from database import record_token_lease_metrics as lease_metrics
from config import record_seal_rules as lease
from utils.batch_pipeline.record_seal_reasons import proof_reason, proof_diagnostics, tail_gap_bucket, TailGapRefusal
from utils.other.storage import list_audio_chunks
from utils.batch_pipeline import record_seal_profile
from utils.batch_pipeline.record_seal_budget import BudgetExhausted, SweepBudget
from utils.batch_pipeline.record_seal_downloads import SweepDownloads

LEDGER_OBSERVATION_SECONDS = 3

ROW_FIELDS = (
    'record_lane_owner',
    'record_upload_failed',
    'record_upload_sessions',
    'record_upload_revision',
    'record_audio_closed',
    'record_audio_partial',
    'status',
    'deleted',
    'discarded',
    'private_cloud_sync_enabled',
    'data_protection_level',
    'started_at',
    'finished_at',
)


def seal_row_state(row):
    return {key: row.get(key) for key in ROW_FIELDS}


def _job_state(job):
    # Scheduling metadata grants no seal authority. Recheck its live values in
    # the commit transaction before waking intake; a claim may race planning.
    return {key: value for key, value in job.items() if key not in {'available_at', 'record_intake_retry_at'}}


def intake_wake_allowed(job, now):
    available = job.get('available_at', 0)
    if type(available) not in (int, float) or not math.isfinite(available):
        return False
    # A future value with no matching retry marker might be an old binary's
    # live claim. Preserve it during rolling upgrades too. An already due row
    # has no unexpired claim to cancel.
    retry = job.get('record_intake_retry_at')
    return available <= now or type(retry) in (int, float) and retry == available


def plan_digest(value):
    def encode(obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, frozenset):
            # A reader-built producer proof records its own query coverage as a frozenset so the
            # liveness predicate can tell it apart from a hand-built proof. Plans digest the whole
            # proof, so keep that authority bound in the approval while hashing it as deterministic
            # JSON. The in-memory type check in record_producer_proof is unchanged.
            return sorted(obj)
        raise TypeError('unsupported plan value')

    return hashlib.sha256(json.dumps(value, sort_keys=True, default=encode, separators=(',', ':')).encode()).hexdigest()


def seal_refusal(
    job, row, *, producer_proof=None, producers_stopped=False, repair_upload_failed=False, repair_closed=False
):
    # Go seals only registered uploads that did not fail. This proof-backed repair keeps the rest.
    if (
        row.get('record_seal_engine') == 'go'
        and row.get('record_upload_revision')
        and not row.get('record_upload_failed')
    ):
        return 'go_owned'
    if job.get('state') != 'record_pending' or not job.get('record_content_id'):
        return 'not_pending'
    if RETAINED_AT in row:
        return 'state_changed'
    if row.get('record_lane_owner') not in {'batch_live_v1', 'batch_sync_v1'}:
        return 'not_batch_owned'
    if row.get('record_audio_partial'):
        return 'already_partial'
    if row.get('record_upload_failed') and not (repair_upload_failed and upload_failed_repair_enabled()):
        return 'upload_failed'
    if row.get('record_upload_sessions') and not producer_tokens_dead(
        row['record_upload_sessions'],
        producer_proof,
        producers_stopped=producers_stopped,
        uid=job.get('owner_id'),
        row=row,
        job=job,
    ):
        return 'upload_pending'
    if row.get('record_audio_closed') and not repair_closed:
        return 'already_closed'
    if row.get('status') != 'completed':
        return 'not_completed'
    if privacy_refused_row(row):
        return 'privacy_refused'
    return None


def privacy_refused_row(row) -> bool:
    """A deleted, discarded or private-sync-off row can never be sealed by producer proof."""
    return bool(row.get('deleted') or row.get('discarded') or not row.get('private_cloud_sync_enabled'))


def observe_orphan_parked(job, row, refusal, *, seal_path):
    """Aggregate-only telemetry; no identities, dispositions or writes change."""
    if row is None:
        # A deleted conversation has no discarded state to observe; never raise here.
        return
    if refusal == 'privacy_refused' and row.get('discarded') and job.get('registration_origin') == 'restore':
        try:
            logging.getLogger(__name__).info(
                'event=record_seal_refused outcome=orphan_parked seal_path=%s count=1', seal_path
            )
            RECORD_SEAL_ORPHAN_PARKED.labels(seal_path).inc()
        except Exception:
            # Observability failure must never alter a seal disposition.
            pass


def retained_tail_proof(
    job, row, storage_client, artifacts, *, check_budget=lambda: None, diagnostics=None, sweep_budget=None
):
    """Shared retained-object and frozen/current-finish proof for operator seals."""
    uid, cid = job['owner_id'], job['conversation_id']
    seed = WorkItem(
        job['segment_id'],
        uid,
        0,
        'record:pending',
        1,
        Priority.FRESH,
        conversation_id=cid,
        privacy_generation=job['privacy_generation'],
    )
    record_seal_profile.enter('list')
    check_budget()
    with record_seal_profile.inventory_read('authorize'):
        artifacts.authorize(seed)
    check_budget()
    with record_seal_profile.inventory_read('list_audio_chunks'):
        chunks = list_audio_chunks(
            uid, cid, max_count=4096, require_archive=True, client=storage_client, source_metadata=True
        )
    check_budget()
    with record_seal_profile.inventory_read('key_for_owner'):
        key = artifacts.key_for_owner(uid)
    record_seal_profile.enter('walk')
    decoded_tail = {}
    precheck_record_tail(
        uid, cid, chunks, storage_client, key, row, job, check_budget=check_budget, decoded_tail=decoded_tail
    )
    units = []
    options = {'diagnostics': diagnostics} if diagnostics is not None else {}
    if sweep_budget is not None:
        options['sweep_downloads'] = SweepDownloads(storage_client, uid, cid, chunks, sweep_budget)
    iterator = retained_record_units(uid, cid, chunks, storage_client, key, decoded_tail=decoded_tail, **options)
    try:
        for unit in iterator:
            check_budget()
            units.append(unit)
            if len(units) > 128:
                raise ValueError('retained capture unit budget exceeded')
    finally:
        iterator.close()
        if 'sweep_downloads' in options:
            options['sweep_downloads'].close()
            record_seal_profile.enter('proof')
    if not units:
        raise ValueError('retained capture not durable yet')
    validate_repair_tail(units, row.get('finished_at'))
    validate_repair_tail(units, (job.get('record_snapshot') or {}).get('finished_at'))
    check_budget()
    return plan_digest(units)


def validate_repair_tail(units, finish, *, diagnostic_end=None):
    """Keep validation unchanged; carry only a closed bucket on tail refusal."""
    try:
        validate_record_tail(units, finish, require_finish=True)
    except ValueError as error:
        if proof_reason(error) == 'tail_lagging':
            end = units[-1][0] + units[-1][1] if diagnostic_end is None else diagnostic_end
            raise TailGapRefusal(tail_gap_bucket(finish, end)) from None
        raise


def precheck_record_tail(
    uid, cid, chunks, storage_client, key, row, job, *, check_budget=lambda: None, decoded_tail=None
):
    """Refusal-only necessary condition; passing still requires the full walk.

    A contained final object can end before the union. Under earlier-wins
    trimming a singleton can refuse only a singleton listing; multi-object
    short tails require the full walk. Keep rounding uncertainty in the walk.
    """
    if not chunks:
        return
    tail = None
    iterator = retained_record_units(uid, cid, chunks[-1:], storage_client, key, decoded_tail=decoded_tail)
    try:
        for tail in iterator:
            check_budget()
    finally:
        iterator.close()
    if tail is None:
        return
    end = tail[0] + tail[1]
    if not math.isfinite(end):
        return
    # Be conservative about sample rounding and floating point addition in the
    # full walk. This can only send an uncertain case back to existing proof.
    ceiling = end + 1 / 16000 + 4 * math.ulp(end)
    for finish in (row.get('finished_at'), (job.get('record_snapshot') or {}).get('finished_at')):
        try:
            validate_record_tail([tail], finish, require_finish=True)
        except ValueError:
            # With earlier-wins trimming, the final object may be wholly
            # contained in an earlier, longer object. Its singleton end is no
            # longer an upper bound on the union. Only the full walk can refuse.
            if len(chunks) > 1 and overlap_trim_enabled():
                return
            # Diagnose the actual decoded end, never the conservative ceiling.
            validate_repair_tail([(ceiling, 0, [])], finish, diagnostic_end=end)


def plan_seals(
    store,
    job_ids,
    storage_client,
    artifacts,
    *,
    producer_proof=None,
    producers_stopped=False,
    check_budget=lambda: None,
    repair_upload_failed=False,
    repair_closed=False,
    wake_admission=False,
    proof_counts=None,
    sweep_budget=None,
):
    if sweep_budget is not None:
        check_budget = sweep_budget.check
    entries = []
    for job_id in sorted(job_ids):
        check_budget()
        entry = {'job_id': job_id, 'disposition': 'unavailable'}
        diagnostics = {}
        try:
            current_job = store.run(lambda tx: tx.get('jobs', job_id))
            job = _job_state(current_job)
            check_budget()
            uid, cid = job.get('owner_id'), job.get('conversation_id')
            if not uid or not cid or '/' in uid or '/' in cid:
                entries.append(entry)
                continue
            row = store.run(lambda tx: tx.get('conversations', f'{uid}/{cid}'))
            check_budget()
            entry.update(job=job, row=seal_row_state(row))
            refusal = seal_refusal(
                current_job,
                row,
                producer_proof=producer_proof,
                producers_stopped=producers_stopped,
                repair_upload_failed=repair_upload_failed,
                repair_closed=repair_closed,
            )
            if refusal:
                entry['disposition'] = refusal
                if refusal == 'upload_pending' and leases_would_release(
                    row.get('record_upload_sessions'),
                    producer_proof,
                    uid=uid,
                    row=row,
                    job=current_job,
                    producers_stopped=producers_stopped,
                ):
                    entry['lease_reason'] = 'lease_would_expire'
                    lease_metrics.EXPIRED_WOULD.inc()
                observe_orphan_parked(job, row, refusal, seal_path='repair')
            else:
                with proof_counts.observe(len(entries)) if proof_counts is not None else nullcontext():
                    proof = retained_tail_proof(
                        {**job, 'segment_id': job_id},
                        row,
                        storage_client,
                        artifacts,
                        check_budget=check_budget,
                        diagnostics=diagnostics,
                        sweep_budget=sweep_budget,
                    )
                entry.update(disposition='eligible', proof_sha256=proof, **diagnostics)
        except BatchPrivacyBlocked:
            entry['disposition'] = 'privacy_refused'
        except (ValueError, TypeError, AttributeError, KeyError) as error:
            entry['disposition'] = 'proof_refused'
            entry.update(proof_diagnostics(error))
        except TimeoutError as error:
            entry['disposition'] = 'read_error'
            if str(error) == 'speaker audio listing budget exhausted':
                entry['proof_reason'] = 'budget_limit'
        except Exception:
            entry['disposition'] = 'read_error'
        entry.update(diagnostics)
        entries.append(entry)
    check_budget()
    plan = {
        'version': 1,
        'namespace': store.namespace,
        'entries': entries,
        'producer_proof': producer_proof,
        'producers_stopped': producers_stopped,
        'repair_upload_failed': repair_upload_failed,
        'repair_closed': repair_closed,
        'wake_admission': wake_admission,
        'overlap_trim_enabled': overlap_trim_enabled(),
    }
    return {**plan, 'plan_sha256': plan_digest(plan)}


def apply_seals(store, plan, approved_digest, *, check_budget=lambda: None, outcomes=None, observation_counts=None):
    body = {key: value for key, value in plan.items() if key != 'plan_sha256'}
    if approved_digest != plan['plan_sha256'] or plan_digest(body) != approved_digest:
        raise ValueError('fresh dry-run plan approval required')
    if store.namespace != plan['namespace']:
        raise ValueError('plan namespace changed')
    outcomes = Counter() if outcomes is None else outcomes
    for entry in plan['entries']:
        check_budget()
        if entry['disposition'] != 'eligible':
            outcomes[entry['disposition']] += 1
            continue
        if plan.get('overlap_trim_enabled') and not overlap_trim_enabled():
            outcomes['state_changed'] += 1
            continue
        job = entry['job']
        uid, cid = job['owner_id'], job['conversation_id']
        ref = store.client.collection('users').document(uid).collection('conversations').document(cid)
        job_ref = store.client.collection(f'{store.namespace}_jobs').document(entry['job_id'])

        observation = {}
        sealed_observation = {}

        @firestore.transactional
        def commit(tx):
            observation.clear()  # Only the final transaction attempt may emit.
            sealed_observation.clear()
            check_budget()
            current_job = job_ref.get(transaction=tx).to_dict() or {}
            snapshot = ref.get(transaction=tx)
            row = snapshot.to_dict() or {}
            if _job_state(current_job) != job or seal_row_state(row) != entry['row']:
                return 'state_changed'
            refusal = seal_refusal(
                current_job,
                row,
                producer_proof=plan['producer_proof'],
                producers_stopped=plan['producers_stopped'],
                repair_upload_failed=plan.get('repair_upload_failed', False),
                repair_closed=plan.get('repair_closed', False),
            )
            if refusal:
                observation.update(job=current_job, row=row, refusal=refusal)
                return refusal
            if repair_hold.is_held(uid, cid):
                return 'repair_hold'
            assert_batch_write_allowed(
                store.client, tx, uid, conversation_ids=(cid,), expected_generation=job['privacy_generation']
            )
            patch: dict[str, Any] = {'record_audio_closed': True}
            admitted = row.get('record_admitted_at') is None
            if admitted:
                patch['record_admitted_at'] = time.time()
            sealed_observation.update(source_revision=pipeline_ledger.source_revision(snapshot), admitted=admitted)
            if (
                not row.get('record_audio_closed')
                or row.get('record_upload_sessions')
                or row.get('record_upload_failed')
            ):
                patch['record_sealed_at'] = time.time()
            if row.get('record_upload_sessions'):
                patch['record_upload_sessions'] = {}  # Only the exact proven-dead map.
                patch.update(pushd_marker_patch(row, {}))
            if row.get('record_upload_failed'):
                patch['record_upload_failed'] = False
            check_budget()
            if fields := custody.seal_fields(row):
                patch.update(fields)
                sealed_observation['paused'] = True
            tx.update(ref, patch)
            enqueued = current_job.get('enqueued_at')
            if (
                plan.get('wake_admission')
                and repair_config.fresh_enabled()
                and isinstance(enqueued, (int, float))
                and not isinstance(enqueued, bool)
                and math.isfinite(enqueued)
                and 0 <= time.time() - enqueued
                and intake_wake_allowed(current_job, time.time())
            ):
                # The seal and claim-safe wake commit together. Fresh wakes
                # sort before bulk stock; both cancel a certified retry delay.
                # Admission still runs its full privacy/custody/artifact checks.
                wake = 0 if time.time() - enqueued <= repair_config.FRESH_WINDOW_SECONDS else 1
                tx.update(job_ref, {'available_at': wake, 'record_intake_retry_at': None})
            return 'upload_failed_cleared' if row.get('record_upload_failed') else 'sealed'

        try:
            result = run_transactional(store.client, commit, transient=True)
            outcomes[result] += 1
            if sealed_observation.pop('paused', False):
                custody.observe(custody.SEALS)
            if result in {'sealed', 'upload_failed_cleared'} and not entry['row'].get('record_audio_closed'):
                record_queue_rows('record_seal', 'done')
            elif observation:
                record_queue_rows('record_seal', 'noop')
            if result in {'sealed', 'upload_failed_cleared'}:
                try:
                    # The real seal has committed. Optional ledger IO must not
                    # occupy a row slot for its entire audio-proof budget.
                    with SweepBudget(LEDGER_OBSERVATION_SECONDS).interrupt_io():
                        observed = observe_record_sealed(
                            store.client, uid, cid, ref, refresh_revision=True, **sealed_observation
                        )
                    if observed is False and observation_counts is not None:
                        observation_counts['ledger_misses'] = observation_counts.get('ledger_misses', 0) + 1
                except (Exception, BudgetExhausted) as error:
                    # Catch cancellation only after the seal transaction. It is
                    # a ledger miss, never a failed seal or permission bypass.
                    pipeline_ledger.observe_seal_failure(
                        TimeoutError() if isinstance(error, BudgetExhausted) else error
                    )
                    if observation_counts is not None:
                        observation_counts['ledger_misses'] = observation_counts.get('ledger_misses', 0) + 1
            if (
                result in {'sealed', 'upload_failed_cleared'}
                and lease.token_lease_serving(uid)
                and leases_would_release(
                    entry['row'].get('record_upload_sessions'),
                    plan['producer_proof'],
                    uid=uid,
                    row=entry['row'],
                    job=job,
                )
            ):
                lease_metrics.EXPIRED_SEALED.inc()
            if observation:
                observe_orphan_parked(**observation, seal_path='repair')
        except BatchPrivacyBlocked:
            outcomes['privacy_refused'] += 1
        except Exception:
            outcomes['write_error'] += 1
    return dict(sorted(outcomes.items()))


def plan_summary(plan):
    return {
        'operation': 'record-seal-repair-v1',
        'plan_sha256': plan['plan_sha256'],
        'count': len(plan['entries']),
        'dispositions': dict(sorted(Counter(e['disposition'] for e in plan['entries']).items())),
    }
