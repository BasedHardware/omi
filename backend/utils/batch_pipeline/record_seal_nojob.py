"""One-time, digest-approved seal and registration of completed no-job captures.

Plans contain private identities in memory only. Public reports are aggregates.
Discovery scans at most 128 batch-live rows per page, including refused rows.
"""

from collections import Counter
from utils.observability.queue_flow import record_queue_rows
from config.record_seal_rules import overlap_trim_enabled
from utils.batch_pipeline.record_seal_reasons import proof_diagnostics
import math
import time

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database import record_pause_custody as custody
from database import record_repair_hold as repair_hold
from database._client import run_transactional
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_store import FirestoreTransaction
from database.record_producer_marker import pushd_marker_patch
from utils.batch_pipeline.live import record_identity, register_recording
from utils.batch_pipeline.record_seal_repair import (
    plan_digest,
    seal_refusal,
    seal_row_state,
    retained_tail_proof,
    observe_orphan_parked,
)

from utils.batch_pipeline.record_producer_proof import leases_would_release
from database import record_token_lease_metrics as lease_metrics
from config import record_seal_rules as lease

OPERATION = 'record-seal-nojob-v1'
REGISTRATION_FIELDS = ('source', 'language', 'client_device_id', 'client_platform', 'uses_custom_stt', 'external_data')


def validate_server_flags(flags):
    if not isinstance(flags, dict) or any(not isinstance(value, str) for value in flags.values()):
        raise ValueError('explicit serving-role flags required')
    if not (flags.get('K_SERVICE', '').strip() or flags.get('OMI_SYNC_STACK_ROLE', '').strip()):
        raise ValueError('explicit serving-role flags required')
    try:
        batch = float(flags['BATCH_PIPELINE_PERCENT'])
        retire = float(flags['BATCH_LIVE_STT_RETIRE_PERCENT'])
    except (KeyError, ValueError, TypeError):
        raise ValueError('explicit current serving ramps required') from None
    if not math.isfinite(batch) or not math.isfinite(retire) or not 0 <= retire <= batch <= 100:
        raise ValueError('explicit current serving ramps required')


def row_state(row):
    return {**seal_row_state(row), **{key: row.get(key) for key in REGISTRATION_FIELDS}}


def conversation_path(value):
    parts = value.split('/') if isinstance(value, str) else []
    if len(parts) != 4 or parts[0] != 'users' or parts[2] != 'conversations' or not parts[1] or not parts[3]:
        raise ValueError('invalid conversation cursor')
    return parts[1], parts[3]


def discover(client, *, limit=128, after=None):
    if type(limit) is not int or not 1 <= limit <= 128:
        raise ValueError('discovery limit must be 1..128')
    query = (
        client.collection_group('conversations')
        .where(filter=FieldFilter('record_lane_owner', '==', 'batch_live_v1'))
        .order_by('__name__')
        .select(())
        .limit(limit)
    )
    if after is not None:
        conversation_path(after)
        query = query.start_after({'__name__': client.document(after)})
    paths = [snapshot.reference.path for snapshot in query.stream()]
    for path in paths:
        conversation_path(path)
    # End of a pass resets the private cursor. Continued bounded invocations
    # revisit matches that appeared behind the previous keyset cursor.
    return paths, paths[-1] if paths else None


class RegistrationPlan:
    """Run the canonical registration logic without buffering any write."""

    def __init__(self, transaction):
        self.transaction = transaction
        self.job = None

    def get(self, *args):
        return self.transaction.get(*args)

    def check_privacy(self, *args, **kwargs):
        return self.transaction.check_privacy(*args, **kwargs)

    def put(self, table, key, value):
        if table != 'jobs' or self.job is not None:
            raise ValueError('unexpected registration writes')
        self.job = value


def refusal(row, producer_proof, *, uid=None, repair_upload_failed=False):
    if row.get('record_lane_owner') != 'batch_live_v1':
        return 'not_batch_owned'
    if row.get('uses_custom_stt') or row.get('data_protection_level') not in {None, 'standard', 'enhanced'}:
        return 'privacy_refused'
    tokens = row.get('record_upload_sessions')
    if tokens and (not isinstance(tokens, dict) or len(tokens) > 128):
        return 'upload_pending'
    # Never offer a producers-stopped escape hatch: token rows need pod proof.
    return seal_refusal(
        {'state': 'record_pending', 'record_content_id': 'candidate', 'owner_id': uid},
        row,
        producer_proof=producer_proof,
        repair_upload_failed=repair_upload_failed,
    )


def observe_existing_orphan(observation, producer_proof, *, repair_upload_failed=False):
    """Inspect only the existing snapshot, after the transaction has finished."""
    if not observation:
        return
    try:
        # The conversation row may be missing (deleted). Guard inside the try so the
        # telemetry-only check can neither raise nor change the already_registered result.
        job, row = observation['job'], observation['row']
        if row is None or job.get('registration_origin') != 'restore' or not row.get('discarded'):
            return
        reason = seal_refusal(job, row, producer_proof=producer_proof, repair_upload_failed=repair_upload_failed)
        observe_orphan_parked(job, row, reason, seal_path='nojob')
    except Exception:
        return


def registration(tx, uid, cid, row, server_flags):
    capture = RegistrationPlan(tx)
    if (
        not register_recording(
            uid,
            {**row, 'id': cid},
            now=0,
            transaction=capture,
            server_flags=server_flags,
        )
        or capture.job is None
    ):
        raise ValueError('registration refused')
    return capture.job


def plan_backfill(
    store, paths, storage_client, artifacts, *, server_flags, producer_proof=None, repair_upload_failed=False
):
    validate_server_flags(server_flags)
    if len(paths) > 128 or len(set(paths)) != len(paths):
        raise ValueError('bounded unique discovery page required')
    entries = []
    for path in sorted(paths):
        entry = {'path': path, 'disposition': 'unavailable'}
        diagnostics = {}
        try:
            uid, cid = conversation_path(path)
            _, job_id = record_identity(uid, cid)
            job_ref = store.client.collection(f'{store.namespace}_jobs').document(job_id)

            observation = {}

            def read(tx):
                observation.clear()
                row = tx.get('conversations', f'{uid}/{cid}')
                snapshot = job_ref.get(transaction=tx.transaction)
                if snapshot.exists:
                    observation.update(job=snapshot.to_dict() or {}, row=row)
                    return row, None, 'already_registered'
                reason = refusal(row, producer_proof, uid=uid, repair_upload_failed=repair_upload_failed)
                if reason:
                    return row, None, reason
                return row, registration(tx, uid, cid, row, server_flags), None

            row, job, reason = store.run(read)
            observe_existing_orphan(observation, producer_proof, repair_upload_failed=repair_upload_failed)
            if reason:
                entry['disposition'] = reason
                if reason == 'upload_pending' and leases_would_release(
                    row.get('record_upload_sessions'),
                    producer_proof,
                    uid=uid,
                    row=row,
                ):
                    entry['lease_reason'] = 'lease_would_expire'
                    lease_metrics.EXPIRED_WOULD.inc()
            else:
                proof = retained_tail_proof(job, row, storage_client, artifacts, diagnostics=diagnostics)
                # Refusals grant no write authority. Do not bind their volatile
                # upload revisions into approval for unrelated completed rows.
                entry.update(row=row_state(row), job=job, disposition='eligible', proof_sha256=proof, **diagnostics)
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
    body = {
        'operation': OPERATION,
        'namespace': store.namespace,
        'entries': entries,
        'producer_proof': producer_proof,
        'server_flags': server_flags,
        'repair_upload_failed': repair_upload_failed,
        'overlap_trim_enabled': overlap_trim_enabled(),
    }
    return {**body, 'plan_sha256': plan_digest(body)}


def apply_backfill(store, plan, approved_digest):
    body = {key: value for key, value in plan.items() if key != 'plan_sha256'}
    if approved_digest != plan['plan_sha256'] or plan_digest(body) != approved_digest:
        raise ValueError('fresh dry-run plan approval required')
    if plan['namespace'] != store.namespace or plan['operation'] != OPERATION:
        raise ValueError('plan target changed')
    outcomes = Counter()
    for entry in plan['entries']:
        if entry['disposition'] != 'eligible':
            outcomes[entry['disposition']] += 1
            continue
        if plan.get('overlap_trim_enabled') and not overlap_trim_enabled():
            outcomes['state_changed'] += 1
            continue
        uid, cid = conversation_path(entry['path'])
        job_id = entry['job']['segment_id']
        job_ref = store.client.collection(f'{store.namespace}_jobs').document(job_id)
        row_ref = store.client.collection('users').document(uid).collection('conversations').document(cid)
        now = time.time()

        observation = {}

        @firestore.transactional
        def commit(raw):
            observation.clear()
            tx = FirestoreTransaction(store.client, store.namespace, raw)
            row = tx.get('conversations', f'{uid}/{cid}')
            snapshot = job_ref.get(transaction=raw)
            if snapshot.exists:
                observation.update(job=snapshot.to_dict() or {}, row=row)
                return 'already_registered'
            if row_state(row) != entry['row']:
                return 'state_changed'
            reason = refusal(
                row, plan['producer_proof'], uid=uid, repair_upload_failed=plan.get('repair_upload_failed', False)
            )
            if reason:
                observation.update(job=entry['job'], row=row)
                return reason
            if repair_hold.is_held(uid, cid):
                return 'repair_hold'
            tx.check_privacy(uid, (cid,), expected_generation=entry['job']['privacy_generation'])
            job = registration(tx, uid, cid, row, plan['server_flags'])
            # Telemetry can change between planning and apply. It grants no seal authority.
            if {k: v for k, v in job.items() if k != custody.EXPOSED} != {
                k: v for k, v in entry['job'].items() if k != custody.EXPOSED
            }:
                return 'state_changed'
            tx.put('jobs', job_id, {**job, 'enqueued_at': now, 'available_at': now})
            tx.flush()  # Includes the canonical privacy fence, before any writes.
            paused = custody.seal_fields(row)
            raw.update(
                row_ref,
                {
                    'record_upload_sessions': {},
                    **pushd_marker_patch(row, {}),
                    'record_audio_closed': True,
                    **paused,
                    **({'record_sealed_at': time.time()} if not row.get('record_audio_closed') else {}),
                    **({'record_admitted_at': now} if row.get('record_admitted_at') is None else {}),
                    **({'record_upload_failed': False} if row.get('record_upload_failed') else {}),
                },
            )
            if paused:
                observation['paused'] = True
            return 'upload_failed_cleared' if row.get('record_upload_failed') else 'sealed_registered'

        try:
            result = run_transactional(store.client, commit, transient=True)
            outcomes[result] += 1
            if observation.pop('paused', False):
                custody.observe(custody.SEALS)
            if result in {'sealed_registered', 'upload_failed_cleared'} and not entry['row'].get('record_audio_closed'):
                record_queue_rows('record_seal', 'done')
            if (
                result in {'sealed_registered', 'upload_failed_cleared'}
                and lease.token_lease_serving(uid)
                and leases_would_release(
                    entry['row'].get('record_upload_sessions'),
                    plan['producer_proof'],
                    uid=uid,
                    row=entry['row'],
                )
            ):
                lease_metrics.EXPIRED_SEALED.inc()
            observe_existing_orphan(
                observation, plan['producer_proof'], repair_upload_failed=plan.get('repair_upload_failed', False)
            )
        except BatchPrivacyBlocked:
            outcomes['privacy_refused'] += 1
        except Exception:
            outcomes['write_error'] += 1
    return dict(sorted(outcomes.items()))


def summary(plan):
    return {
        'operation': OPERATION,
        'plan_sha256': plan['plan_sha256'],
        'count': len(plan['entries']),
        'dispositions': dict(sorted(Counter(entry['disposition'] for entry in plan['entries']).items())),
    }
