"""Bounded CronJob coordinator. No inventory, plans, IDs or errors are logged."""

from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
import math
from pathlib import Path
import ssl
import time
from typing import TypedDict
from urllib.parse import quote
from urllib.request import Request, urlopen

from google.cloud.firestore_v1 import FieldFilter

from config import record_seal_rules
from config import record_seal_sweeper as sweeper_config
from database.record_pushd_inventory import count_receipt, marked_paths, reconcile_stale_marker
from database.batch_pipeline_store import FirestoreStore
from database.guarded_scan import GuardedScan, Outcome
from utils.batch_pipeline.artifact_policy import artifacts_for
from utils.batch_pipeline import record_seal_repair
from utils.batch_pipeline.record_seal_budget import BudgetExhausted, SweepBudget
from utils.batch_pipeline.record_producer_proof import (
    NAMESPACE,
    parse_queried_pod_proof,
    DUAL_COVERAGE,
    PRODUCER_PROOF_CONTRACT,
    proof_coverage,
    pod_selector,
    producer_proof_coverage,
    producer_tokens_dead,
)
from utils.other.local_storage import create_storage_client

DISCOVERY_LIMIT = 128
SEAL_LIMIT = 64
# Discovery pages one run reads past rows it parks or cannot classify (SCA-7909).
DISCOVERY_PAGES = 4
# A run is a fresh process, so the discovery cursor is kept in one control document and the next run starts
# after the rows this run read (SCA-7909). The document has no scheduler field, so control-shard queries never
# select it. It is advisory: an unreadable or lost cursor restarts discovery at the head, and every row is
# re-read and re-checked before a seal. Only apply mode writes it (one hourly run at a time: Forbid).
CURSOR_KEY = 'record_seal_sweeper_cursor'
SERVICE_ACCOUNT_PATH = Path('/var/run/secrets/kubernetes.io/serviceaccount')
MAX_INVENTORY_BYTES = 8 * 1024 * 1024


class SweepReport(TypedDict):
    event: str
    outcome: str
    mode: str
    discovered: int
    backlog: int
    parked: int
    omi_record_seal_refused_age_seconds: int
    omi_record_seal_refused_count: int
    oldest_unsealed_seconds: int
    oldest_unsealed_over_four_hours: bool
    oldest_parked_seconds: int
    bare_token_skips: int
    discovery_saturated: bool
    dispositions: dict[str, int]
    classified: int
    candidates: int
    scan_read: int
    scan_progressed: int
    scan_stayed: int
    scan_error: int
    scan_cursor: str
    scan_cursor_saved: bool


def _cursor_ref(client, namespace):
    return client.collection(f'{namespace}_control').document(CURSOR_KEY)


def load_cursor(client, namespace, budget):
    """``(available_at, job_id)`` to start after, ``None`` for the head, or ``False`` if unreadable."""
    try:
        row = _cursor_ref(client, namespace).get(timeout=budget.timeout(), retry=None).to_dict() or {}
    except Exception:
        return False
    at, job_id = row.get('available_at'), row.get('job_id')
    if isinstance(job_id, str) and job_id and isinstance(at, (int, float)) and not isinstance(at, bool):
        return (at, job_id)
    return None


def save_cursor(client, namespace, cursor, budget) -> bool:
    at, job_id = cursor if cursor is not None else (None, None)
    try:
        _cursor_ref(client, namespace).set(
            {'available_at': at, 'job_id': job_id, 'updated_at': time.time()}, timeout=budget.timeout(), retry=None
        )
        return True
    except (Exception, BudgetExhausted):  # Apply already ran: a lost cursor only repeats rows next run.
        return False


class BadRow(ValueError):
    """A discovered row this sweeper cannot classify; it is that row's disposition, not the run's."""


def _exact_page(job_ids, limit):
    """A discovery page must be bounded, unique, exact job ids (keyed pages carry their sort value)."""
    ids = [entry[0] if isinstance(entry, tuple) else entry for entry in job_ids] if isinstance(job_ids, list) else None
    if (
        ids is None
        or len(ids) > limit
        or len(set(ids)) != len(ids)
        or any(not isinstance(j, str) or not j or '/' in j or len(j) > 1500 for j in ids)
    ):
        raise ValueError('bounded exact jobs required')
    return job_ids


def pod_list_path(coverage):
    return f'/api/v1/namespaces/{NAMESPACE}/pods?labelSelector=' + quote(pod_selector(coverage), safe='')


def read_producer_pod_proof():
    """One TLS-verified, consistent PodList. Partial lists never prove absence.

    The query covers the engines named by RECORD_PRODUCER_PROOF_COVERAGE (default pusher), and the
    proof records that coverage: only a dual-label LIST can release a pushd token by pod absence.
    """
    coverage = producer_proof_coverage()
    captured_at = datetime.now(timezone.utc).isoformat()
    token = (SERVICE_ACCOUNT_PATH / 'token').read_text().strip()
    if not token or (SERVICE_ACCOUNT_PATH / 'namespace').read_text().strip() != NAMESPACE:
        raise ValueError('scoped in-cluster identity required')
    context = ssl.create_default_context(cafile=str(SERVICE_ACCOUNT_PATH / 'ca.crt'))
    request = Request(
        'https://kubernetes.default.svc' + pod_list_path(coverage),
        headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'},
    )
    with urlopen(request, context=context, timeout=15) as response:
        payload = response.read(MAX_INVENTORY_BYTES + 1)
    if len(payload) > MAX_INVENTORY_BYTES:
        raise ValueError('inventory budget exceeded')
    # The shared parser retains only names/start epochs and a digest in memory.
    return parse_queried_pod_proof(payload, captured_at, coverage)


def discover_pending(client, namespace, *, budget=None, limit=DISCOVERY_LIMIT, after=None, keyed=False):
    """Reuse the drainer's state/available_at index, with a hard read bound.

    ``after`` is the last row's ``(available_at, id)``; ``keyed`` returns those pairs instead of ids.
    """
    query = (
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('state', '==', 'record_pending'))
        .order_by('available_at')
    )
    if after is not None:
        query = query.order_by('__name__').start_after({'available_at': after[0], '__name__': after[1]})
    query = query.limit(limit)
    stream = query.stream(timeout=budget.timeout(), retry=None) if budget else query.stream()
    if keyed:
        return [(doc.id, (doc.to_dict() or {}).get('available_at')) for doc in stream]
    return [doc.id for doc in stream]


class SweepReadStore:
    """Read-only view: no Begin/Commit RPCs for single-document classification.

    Planning reads need no transaction: apply_seals rechecks the exact job and
    row plus privacy and producer proof inside its original write transaction.
    No cache: planning must reread rows after classification.
    """

    def __init__(self, store, budget):
        self.client, self.namespace, self.budget = store.client, store.namespace, budget

    def run(self, body):
        return body(self)

    def get(self, table, key):
        if table == 'jobs':
            ref = self.client.collection(f'{self.namespace}_jobs').document(key)
        elif table == 'conversations':
            uid, cid = key.split('/', 1)
            ref = self.client.collection('users').document(uid).collection('conversations').document(cid)
        else:
            raise ValueError('unsupported sweep read')
        snapshot = ref.get(timeout=self.budget.timeout(), retry=None)
        self.budget.check()
        return snapshot.to_dict() or {}


def require_fresh_proof(proof):
    # The shared predicate also validates namespace and shape even with no tokens.
    if proof is None or not producer_tokens_dead({}, proof):
        raise ValueError('fresh authoritative inventory required')
    if not proof.get('resource_version'):
        raise ValueError('authoritative inventory required')


def sweep(
    store,
    storage_client,
    artifacts,
    *,
    inventory=read_producer_pod_proof,
    discover=discover_pending,
    mode: str = 'apply',
    budget=None,
    progress=lambda _: None,
    interrupt_io=False,
    runtime_reads=False,
    discovery_limit=DISCOVERY_LIMIT,
    seal_limit=SEAL_LIMIT,
) -> SweepReport:
    """Fail closed before writes on any discovery, inventory or planning IO error."""
    report: SweepReport = {
        'event': 'record_seal_sweep',
        'outcome': 'error',
        'mode': mode,
        'discovered': 0,
        'backlog': 0,
        'parked': 0,
        'omi_record_seal_refused_age_seconds': 0,
        'omi_record_seal_refused_count': 0,
        'oldest_unsealed_seconds': 0,
        'oldest_unsealed_over_four_hours': False,
        'oldest_parked_seconds': 0,
        'bare_token_skips': 0,
        'discovery_saturated': False,
        'dispositions': {},
        'classified': 0,
        'candidates': 0,
        'scan_read': 0,
        'scan_progressed': 0,
        'scan_stayed': 0,
        'scan_error': 0,
        'scan_cursor': 'head',
        'scan_cursor_saved': False,
    }
    budget = budget or SweepBudget(sweeper_config.budget_seconds())
    counts = Counter()
    phase = 'inventory'
    token_receipt = None

    def emit():
        # Construct an allowlisted payload; never forward plans, IDs or errors.
        progress(
            {
                'event': 'record_seal_sweep_phase',
                'phase': phase,
                'elapsed_ms': max(0, int((budget.clock() - budget.started) * 1000)),
                'discovered': report['discovered'],
                'classified': report['classified'],
                'candidates': report['candidates'],
            }
        )

    # Kept inside the deadline context, including inventory and apply retries.
    def _sweep():
        nonlocal phase, store, storage_client, artifacts, token_receipt
        if mode not in {'plan', 'apply'}:
            raise ValueError('invalid sweep mode')
        if not 1 <= discovery_limit <= DISCOVERY_LIMIT or not 1 <= seal_limit <= SEAL_LIMIT:
            raise ValueError('invalid sweep limits')
        budget.check()
        proof = inventory()
        require_fresh_proof(proof)
        emit()
        phase = 'discovery'
        budget.check()
        if runtime_reads and proof_coverage(proof) == DUAL_COVERAGE:
            token_receipt = collect_pushd_inventory(store.client, proof, budget, reconcile=mode == 'apply')
        if runtime_reads:
            store = SweepReadStore(store, budget)
            storage_client, artifacts = create_storage_client(), artifacts_for(store)

        def read_page(after, size):
            if runtime_reads:
                page = _exact_page(
                    discover_pending(store.client, store.namespace, budget=budget, limit=size, after=after, keyed=True),
                    size,
                )
                return [entry if isinstance(entry, tuple) else (entry, None) for entry in page]
            # An injected discovery has no cursor: it is the whole first page.
            return (
                []
                if after is not None
                else [(job_id, None) for job_id in _exact_page(discover(store.client, store.namespace), size)]
            )

        def fetch(after, size):
            nonlocal phase
            rows = read_page(after, size)
            report['discovered'] += len(rows)
            if phase == 'discovery':
                # The first page closes the discovery phase, as before paging (one progress event per phase).
                emit()
                phase = 'classification'
            return rows

        candidates = []
        now = time.time()
        # Ages of the sampled open rows this sweeper can still act on, keyed by
        # job so a plan-time privacy refusal can move its row to ``parked``.
        actionable: dict[str, int] = {}

        def park(age):
            report['parked'] += 1
            report['oldest_parked_seconds'] = max(report['oldest_parked_seconds'], age)

        def classify(entry) -> Outcome:
            job_id = entry[0]
            budget.check()
            job = store.run(lambda tx: tx.get('jobs', job_id))
            budget.check()
            if job.get('state') != 'record_pending':
                counts['not_pending'] += 1
                report['classified'] += 1
                return Outcome.PROGRESSED
            uid, cid = job.get('owner_id'), job.get('conversation_id')
            if any(not isinstance(v, str) or not v or '/' in v for v in (uid, cid)):
                # One malformed row is this row's disposition, not the whole hourly run's (SCA-7909).
                counts['malformed_job'] += 1
                raise BadRow('malformed job')
            row = store.run(lambda tx: tx.get('conversations', f'{uid}/{cid}'))
            budget.check()
            if not row:
                counts['missing_conversation'] += 1
                raise BadRow('missing conversation')
            report['classified'] += 1
            # The refusal clock is meaningful only while audio is unclosed.
            # Repair/nojob seals may retain a stale stamp; exclude it from all gauges.
            if row.get('record_audio_closed'):
                counts['already_closed'] += 1
                return Outcome.STAYED
            # Pre-apply observations of this bounded page grant no seal authority.
            refused = row.get('record_seal_refused_at') if record_seal_rules.refused_stamp_enabled() else None
            if isinstance(refused, (int, float)) and not isinstance(refused, bool) and math.isfinite(refused):
                report['omi_record_seal_refused_count'] += 1
                report['omi_record_seal_refused_age_seconds'] = max(
                    report['omi_record_seal_refused_age_seconds'], max(0, int(now - refused))
                )
            age = 0
            finished = row.get('finished_at')
            if isinstance(finished, datetime) and finished.tzinfo is not None:
                seconds = now - finished.timestamp()
                if math.isfinite(seconds):
                    age = max(0, int(seconds))
            tokens = row.get('record_upload_sessions')
            # Parked rows stay unsealed and visible (dispositions, parked,
            # oldest_parked_seconds) but are not this sweeper's backlog: the
            # upload_failed repair owns upload_failed, a tokenless row has no
            # producer to prove dead, and a deleted/discarded/private-sync-off
            # row is refused by the seal itself. Counting them made the backlog
            # alert fire forever on a healthy sweeper, and letting refused rows
            # take seal slots starved sealable rows behind them.
            outcome = Outcome.STAYED
            if isinstance(tokens, dict) and any(v is True for v in tokens.values()):
                report['bare_token_skips'] += 1
                counts['bare_token'] += 1
            elif row.get('record_upload_failed'):
                counts['upload_failed'] += 1
                park(age)
                return Outcome.STAYED
            elif not isinstance(tokens, dict) or not tokens:
                counts['no_tokens'] += 1
                park(age)
                return Outcome.STAYED
            elif (
                record_seal_repair.privacy_refused_row(row)
                and record_seal_repair.seal_refusal(job, row, producer_proof=proof) == 'privacy_refused'
            ):
                # Same verdict and precedence the seal itself reaches, so the
                # disposition matches plan_seals; keep its orphan signal too.
                counts['privacy_refused'] += 1
                record_seal_repair.observe_orphan_parked(job, row, 'privacy_refused', seal_path='repair')
                park(age)
                return Outcome.STAYED
            elif len(candidates) >= seal_limit:
                counts['seal_cap'] += 1
                outcome = Outcome.HELD  # Sealable but past this run's seal slots: the next run starts here.
            else:
                candidates.append(job_id)
                report['candidates'] += 1
                outcome = Outcome.PROGRESSED
            actionable[job_id] = age
            report['backlog'] += 1
            report['oldest_unsealed_seconds'] = max(report['oldest_unsealed_seconds'], age)
            return outcome

        # Pages run past parked and malformed rows until the seal slots are full; the rest of a page is
        # still classified for the backlog report, as before. A read error still fails the run closed.
        scanner = GuardedScan(
            'record_seal_sweeper', page_size=discovery_limit, max_pages=DISCOVERY_PAGES, progress_budget=seal_limit
        )
        if runtime_reads:
            start = load_cursor(store.client, store.namespace, budget)
            budget.check()
            report['scan_cursor'] = 'unreadable' if start is False else 'resumed' if start else 'head'
            scanner.resume(start or None)
        scan = scanner.run(fetch, classify, key=lambda entry: (entry[1], entry[0]), catch=(BadRow,), log=False)
        report['discovered'] = scan.read
        report['discovery_saturated'] = not scan.complete
        report['scan_read'] = scan.read
        report['scan_progressed'] = scan.progressed
        report['scan_stayed'] = scan.stayed
        report['scan_error'] = scan.error
        emit()
        phase = 'plan'
        budget.check()
        plan = record_seal_repair.plan_seals(
            store, candidates, storage_client, artifacts, producer_proof=proof, check_budget=budget.check
        )
        emit()
        budget.check()
        if any(e['disposition'] in {'read_error', 'unavailable'} for e in plan['entries']):
            report['outcome'] = 'read_error'
            return report
        for entry in plan['entries']:
            # A privacy refusal found by the seal's own checks is terminal too.
            if entry['disposition'] == 'privacy_refused' and entry['job_id'] in actionable:
                park(actionable.pop(entry['job_id']))
        report['backlog'] = len(actionable)
        report['oldest_unsealed_seconds'] = max(actionable.values(), default=0)
        require_fresh_proof(proof)  # Tail reads may have exhausted the five-minute proof window.
        phase = 'apply'
        if mode == 'apply':
            applied = Counter()
            try:
                result = record_seal_repair.apply_seals(
                    store, plan, plan['plan_sha256'], check_budget=budget.check, outcomes=applied
                )
            except BudgetExhausted:
                counts.update(applied)
                raise
            counts.update(result)
            if runtime_reads:
                # After apply, so a run that fails before it repeats the same rows next hour.
                report['scan_cursor_saved'] = save_cursor(store.client, store.namespace, scanner.cursor, budget)
        else:
            counts.update(entry['disposition'] for entry in plan['entries'])
        emit()
        report['outcome'] = 'write_error' if counts['write_error'] else 'ok'
        return report

    try:
        with budget.interrupt_io() if interrupt_io else nullcontext():
            return _sweep()
    except BudgetExhausted:
        report['outcome'] = 'budget_exhausted'
        emit()
    except Exception:
        # Exception messages, document IDs, plans and inventory are never emitted.
        report['outcome'] = 'error'
    finally:
        report['dispositions'] = dict(sorted(counts.items()))
        report['oldest_unsealed_over_four_hours'] = report['oldest_unsealed_seconds'] > 14400
    if report['outcome'] == 'ok' and token_receipt is not None:
        progress(token_receipt)
    return report


def collect_pushd_inventory(client, proof, budget, *, reconcile):
    try:
        receipt = count_receipt(client, timeout=min(10, budget.timeout()))
        if receipt['count'] and reconcile:
            for path in marked_paths(client, timeout=min(10, budget.timeout())):
                budget.check()
                reconcile_stale_marker(client, path, timeout=min(3, budget.timeout()))
        budget.check()
        return inventory_receipt(receipt, proof)
    except Exception:
        # A missed receipt breaks the zero window. The ordinary sweep can continue.
        return None


def inventory_receipt(receipt, proof):
    require_fresh_proof(proof)
    if proof_coverage(proof) != DUAL_COVERAGE:
        raise ValueError('dual producer inventory required')
    return {
        **receipt,
        'captured_at': min(receipt['captured_at'], proof['captured_at']),
        'event': 'record_pushd_token_inventory',
        'pushd_pods': proof['pushd_pods'],
        'resource_version': proof['resource_version'],
        'contract': PRODUCER_PROOF_CONTRACT,
    }


def parse_operator_inventory(payload, captured_at):
    # Operator evidence is counted only. The operator script never passes it to repair.
    return parse_queried_pod_proof(payload, captured_at, DUAL_COVERAGE)


def run(*, progress=lambda _: None):
    if not sweeper_config.enabled():
        return {'event': 'record_seal_sweep', 'outcome': 'disabled'}
    # Only the approved in-cluster production identity may perform ambient writes.
    sweeper_config.require_production_runtime()
    mode = sweeper_config.mode()
    discovery_limit, seal_limit = sweeper_config.limits()
    budget = SweepBudget(sweeper_config.budget_seconds())
    # Lazy creation keeps the in-cluster proof ahead of cloud client access.
    # The wrapper itself must be constructed only after inventory succeeds.
    store = FirestoreStore('batch_pipeline_prod')
    return sweep(
        store,
        None,
        None,
        inventory=read_producer_pod_proof,
        mode=mode,
        budget=budget,
        progress=progress,
        interrupt_io=True,
        runtime_reads=True,
        discovery_limit=discovery_limit,
        seal_limit=seal_limit,
    )
