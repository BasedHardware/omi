"""Transactional document store for batch scheduling; lazy, explicitly namespaced.

Writes are buffered until the body returns so all Firestore reads precede writes.
The transaction callback must be pure; it may be retried by Firestore.
"""

from contextlib import nullcontext
from copy import deepcopy
import hashlib
import logging
import math
import os
import re
import time
from typing import Any, Callable, Protocol, TypeVar

from google.cloud import firestore
from google.api_core.exceptions import AlreadyExists, FailedPrecondition, Aborted

from config.capture_retention import RETAINED_AT
from config.firestore_read_levers import lever_enabled, lever_percent
from database.batch_account_authority_schema import PRIVACY_COLLECTION
from config.batch_ready_count_cap import effective as ready_count_cap
from config import batch_pipeline_packing as batch_packing
from config.batch_pipeline_protected_share import (
    lower_bound as protected_lower_bound,
    MAX_DURATION_SECONDS,
    READY_PAGE_SIZE,
    RETRY_PAGE_SIZE,
)
from config.batch_pipeline import (
    contention_retry_enabled,
    control_candidate_fanout,
)
from utils.observability.queue_flow_transaction import track_queue_transaction
from database import batch_pipeline_queue_flow, batch_pipeline_reads, home_feed_fields
from database.batch_pipeline_projection_finish import (
    PROJECTION_FINISH_DUE_FIELD,
    PROJECTION_FINISH_STATES as PROJECTION_FINISH_STATES,
)
from database.batch_pipeline_projection_finish_backfill import backfill_complete
from database.batch_pipeline_projection_followup_clock import DUE_FIELD as FOLLOWUP_DUE_FIELD
from database.batch_pipeline_projection_followup_backfill import backfill_complete as followup_backfill_complete
from database import batch_pipeline_projection_outbox as outbox
from database.firestore_read_origin import current_read_origin, read_origin
from database.firestore_retry import FIRESTORE_NO_RETRY
from database._client import get_data_plane_firestore_client
from database import batch_privacy_cert, record_recovery_gate
from database.batch_pipeline_privacy import assert_batch_write_allowed
from database import batch_privacy_write_audit as write_audit
from database.batch_privacy_write_authority import (
    authorize_buffered_writes,
    check_cached_write,
    job_privacy_conversation_ids,
)
from database.batch_privacy_attempt import batch_transaction_reads, transaction_snapshot
from database.batch_pipeline_transaction_attempt import note_direct_reads as _note_direct_reads, prepare_transaction
from database.batch_pipeline_recovery import defer_privacy_blocked_record, quarantine_fenced
from database.batch_pipeline_recovery import retire_deleted_conversation_head as retire_deleted_head
from database.batch_pipeline_recovery import defer_privacy_blocked_overflow
from database.guarded_scan import GuardedScan
from database.firestore_transaction_retry import (
    FirestoreContentionExhausted,
    run_with_transaction_contention_retry,
    transaction_with_safe_rollback,
)
from database.batch_pipeline_transaction_labels import (
    current_operation,
    pull_operation as pull_operation,
)
from utils.sync.stage import collection_name
from utils.batch_pipeline.artifact_reads import ArtifactReadBudget, status_read_budget
from utils.batch_pipeline.input_retention import (
    INPUT_AGE_DELETED_FIELD,
    age_deleted,
    held_input_leg,
    invalid_staged_clock,
    staged_enqueue,
    sync_input_age_deleted,
)
from utils.conversations.recorded_time import SPAN_FIELDS
from utils.observability.fallback import record_fallback

# Every state an obligation can drain from. Assignment needs only ``pending``;
# completion of persisted/ready rows has its own page. All share one index.
PROJECTION_DISCOVERY_STATES = ('pending', 'persisted', 'ready')
PROJECTION_OBLIGATION_STATES = (*PROJECTION_DISCOVERY_STATES, 'quarantine_held')
PROJECTION_ASSIGNMENT_STATES = ('pending',)


T = TypeVar('T')
logger = logging.getLogger(__name__)
_SYNC_READ_LEVERS = {
    'http:/v2/sync-local-files': 'sync_upload_transaction_reads',
    'http:/v2/sync-local-files/{job_id}': 'sync_status_transaction_reads',
}


class Transaction(Protocol):
    def get(self, table: str, key: str) -> dict: ...
    def get_existing(self, table: str, key: str) -> dict | None: ...
    def put(self, table: str, key: str, value: dict) -> None: ...
    def patch(self, table: str, key: str, fields: dict) -> None: ...
    def first_pending(self, owner_key: str) -> dict | None: ...
    def pending_page(self, owner_key: str, limit: int, *, after=None) -> list[dict]: ...
    def first_ready_pending(self, owner_key: str) -> dict | None: ...
    def fresh_first_pending(self, owner_key: str, *, after=None) -> dict | None: ...
    def fresh_first_ready_pending(self, owner_key: str) -> dict | None: ...
    def ready_predecessor(self, owner_key: str, priority: int, segment_id: str) -> dict | None: ...
    def protected_ready(self, owner_key: str, priority: int, now: float, *, after=None) -> list[dict]: ...
    def service_frontier(self, priority: int) -> float: ...
    def check_privacy(self, uid: str, conversation_ids=(), expected_generation: int | None = None) -> int: ...


class Store(Protocol):
    def run(self, body: Callable[[Transaction], T]) -> T: ...
    def projection_finish_backfill_complete(self) -> bool: ...
    def projection_followup_backfill_complete(self) -> bool: ...
    def projection_outbox_page(
        self, now: float, limit: int, *, due_after: float | None = None
    ) -> list[outbox.DueObligation]: ...
    def due(self, state: str, now: float, limit: int) -> list[str]: ...
    def due_records(self, now: float, limit: int = 100, *, above: float | None = None) -> list[tuple[str, float]]: ...
    def protected_retries(self, now: float, limit: int, *, after=None) -> list[dict]: ...
    def oldest(self, priority: int, *, ready_only: bool) -> float | None: ...
    def oldest_retry(self, priority: int) -> float | None: ...
    def ready_for_capacity(
        self, priority: int, now: float, *, cap: int | None = None, since: float | None = None
    ) -> int: ...
    def control_candidate(
        self, priority: int, pool: str, now: float, *, worker_id: str = '', exclude=()
    ) -> str | None: ...
    def control_candidates(
        self, priority: int, pool: str, now: float, *, worker_id: str = '', fanout: int | None = None
    ) -> list[str]: ...
    def acquire_pull_claim(self, shard: str, token: str, now: float, ttl: float) -> bool: ...
    def quarantine_fenced(self, segment_id: str, now: float) -> bool: ...
    def retire_deleted_head(self, segment_id: str, now: float) -> str | None: ...
    def cancel_fenced_recovery(self, segment_id: str) -> bool: ...
    def defer_privacy_blocked_record(self, segment_id: str, until: float, now: float) -> bool: ...
    def defer_privacy_blocked_overflow(self, segment_id: str, until: float, now: float) -> bool: ...
    def longest_ready_pending(self, owner_key: str) -> dict | None: ...
    def packing_candidates(self, owner_key: str) -> list[dict]: ...
    def fresh_pending(self, owner_key: str, limit: int) -> list[dict]: ...
    def ready_pending(self, owner_key: str, limit: int, *, after=None) -> list[dict]: ...
    def ready_owners(
        self, after_owner_key: str | None, limit: int, *, ceiling_owner_key: str | None = None, descending: bool = False
    ) -> list[tuple[str, str | None]]: ...
    def held_merge_owners(self, limit: int, *, after: str | None = None) -> list[tuple[str, str | None]]: ...
    def allowance_owners(self, now: float, limit: int) -> list[str]: ...
    def allowance_page(self, owner_key: str | None, after, limit: int, *, before=None) -> list[str]: ...


def contention_tables(view: 'FirestoreTransaction') -> tuple[str, str]:
    """Sorted table names a transaction attempt read and wrote. Table names only, never keys."""
    read = sorted({table for table, _ in view.cache} | view.direct_reads)
    wrote = {table for table, _ in (*view.writes, *view.patches)}
    if view.external:
        wrote.add('external')
    if any(table == 'conversations' for table, _ in view.patches):
        # The commit-boundary privacy fence writes one token per owner for conversation patches.
        wrote.add('privacy_fence')
    wrote = sorted(wrote)
    return ','.join(read) or 'none', ','.join(wrote) or 'none'


def _conversation_ref(client: Any, uid: str, conversation_id: str):
    return client.collection('users').document(uid).collection('conversations').document(conversation_id)


class FirestoreTransaction:
    def __init__(self, client: Any, namespace: str, transaction: Any, *, read_budget=None):
        self.client = client
        self.namespace = namespace
        self.transaction = transaction
        self.read_budget = read_budget
        self.cache: dict[tuple[str, str], dict] = {}
        self.exists: dict[tuple[str, str], bool] = {}
        self.writes: dict[tuple[str, str], dict] = {}
        self.patches: dict[tuple[str, str], dict] = {}
        # Documents outside the batch tables that join this transaction (the provider-STT outbox row).
        self.provider_admissions: set[str] = set()
        self.external: dict[Any, tuple[Any, dict]] = {}
        # Reads that go through the raw transaction instead of the cache (queries, privacy state):
        # their kind only, so contention logs can name them.
        self.direct_reads: set[str] = set()
        self.tokenless_hits: list[write_audit.Hit] = []
        # (control key, priority) activated from a non-transactional frontier hint; the store
        # re-seeds each one after this transaction commits (reseed_hinted_activation).
        self.hinted_activations: set[tuple[str, int]] = set()

    def _note_hinted_activation(self, key: str, priority: int) -> None:
        self.hinted_activations.add((key, int(priority)))

    @classmethod
    def intake_reference(cls, client: Any, namespace: str, key: str):
        """Join canonical intake storage to a raw transaction without doing IO."""
        return cls(client, namespace, None)._ref('intakes', key)

    def _ref(self, table: str, key: str):
        if table == 'go_custody':
            return self.client.collection(PRIVACY_COLLECTION).document(key)
        if table == 'users':
            return self.client.collection('users').document(key)
        if table == 'conversations':
            uid, conversation_id = key.split('/', 1)
            return _conversation_ref(self.client, uid, conversation_id)
        if table == 'content':
            uid, content_id = key.split('/', 1)
            return (
                self.client.collection('users')
                .document(uid)
                .collection(collection_name('sync_content_ledger'))
                .document(content_id)
            )
        return self.client.collection(f'{self.namespace}_{table}').document(key)

    def _prefetch(self, table: str, keys) -> None:
        """Populate this snapshot's point-read cache. BatchGet returns rows in arbitrary order."""
        if self.read_budget is None:
            raise ValueError('prefetch requires a budgeted snapshot')
        refs = [self._ref(table, key) for key in dict.fromkeys(keys)]
        if not refs:
            return
        for snapshot in self.client.get_all(
            refs, transaction=self.transaction, timeout=self.read_budget.timeout(10), retry=None
        ):
            address = (table, snapshot.id)
            self.exists[address] = snapshot.exists
            self.cache[address] = snapshot.to_dict() or {}

    def get(self, table: str, key: str) -> dict:
        address = (table, key)
        if address not in self.cache:
            options = {}
            if self.read_budget is not None:
                deadline = getattr(self.read_budget, 'point', self.read_budget.timeout)
                options = dict(timeout=deadline(10), retry=None)
            ref = self._ref(table, key)
            snapshot = transaction_snapshot(
                ref, self.transaction, lambda: ref.get(transaction=self.transaction, **options)
            )
            self.exists[address] = snapshot.exists
            self.cache[address] = (snapshot.to_dict() or {}) if snapshot.exists else {}
        return deepcopy({**self.writes.get(address, self.cache[address]), **self.patches.get(address, {})})

    def get_existing(self, table: str, key: str) -> dict | None:
        """Preserve absence separately from an existing empty document, including buffered writes."""
        row = self.get(table, key)
        address = (table, key)
        return row if address in self.writes or address in self.patches or self.exists[address] else None

    def put(self, table: str, key: str, value: dict) -> None:
        if table == 'conversations':
            raise ValueError('conversation admission requires a field patch, never a document set')
        copied = deepcopy(value)
        if table == 'jobs':
            sync_input_age_deleted(copied)
        self.writes[(table, key)] = copied

    def patch(self, table: str, key: str, fields: dict) -> None:
        outbox.validate_batch_patch(table, fields)
        self.patches.setdefault((table, key), {}).update(deepcopy(fields))

    def defer_set(self, ref: Any, value: dict) -> None:
        """Set a document outside the batch tables at flush, after every read of this transaction.

        Firestore refuses any transactional read after the first write, and flush itself reads
        privacy state. A joining writer that set its document on the raw transaction mid-body made
        every later read fail (ReadAfterWriteError: staging 11-01, every provider-route upload 503).
        """
        self.external[ref.path] = (ref, deepcopy(value))

    def first_pending(self, owner_key: str) -> dict | None:
        return first_pending(self.client, self.namespace, owner_key, transaction=self.transaction)

    def pending_page(self, owner_key: str, limit: int, *, after=None) -> list[dict]:
        return pending_page(self.client, self.namespace, owner_key, limit, transaction=self.transaction, after=after)

    def first_ready_pending(self, owner_key: str) -> dict | None:
        return first_ready_pending(self.client, self.namespace, owner_key, transaction=self.transaction)

    def fresh_first_pending(self, owner_key: str, *, after=None) -> dict | None:
        return fresh_first_pending(
            self.client, self.namespace, owner_key, ready=False, transaction=self.transaction, after=after
        )

    def fresh_first_ready_pending(self, owner_key: str) -> dict | None:
        return fresh_first_pending(self.client, self.namespace, owner_key, ready=True, transaction=self.transaction)

    def ready_predecessor(self, owner_key: str, priority: int, segment_id: str) -> dict | None:
        return ready_predecessor(
            self.client, self.namespace, owner_key, priority, segment_id, transaction=self.transaction
        )

    def protected_ready(self, owner_key: str, priority: int, now: float, *, after=None) -> list[dict]:
        return protected_capture_page(
            self.client,
            self.namespace,
            'ready',
            now,
            8,
            owner_key=owner_key,
            priority=priority,
            after=after,
            transaction=self.transaction,
        )

    def service_frontier(self, priority: int) -> float:
        # A transactional query locks the top control doc, which workers advance constantly,
        # so every owner (re)activation conflicted with worker control writes and admission
        # exhausted its retries (sync uploads 503 sync_batch_unavailable, 2026-11-07). The
        # frontier only seeds a rejoining owner's credit via max(own, frontier), so a
        # non-transactional hint is enough. Lever 'admission_frontier_hint' 0 restores the query.
        budget = self.read_budget
        bounded = {'timeout': budget.timeout(10)} if budget is not None else {}
        if lever_enabled('admission_frontier_hint'):
            # Outside the transaction: do not report it as a contended transactional read.
            self.direct_reads.discard('control_query')
            return service_frontier(self.client, self.namespace, priority, **bounded)
        return service_frontier(self.client, self.namespace, priority, transaction=self.transaction, **bounded)

    def check_privacy(self, uid: str, conversation_ids=(), expected_generation: int | None = None) -> int:
        return self._check_privacy(uid, conversation_ids, expected_generation)

    def _probe_write_privacy(self, uid: str, conversation_ids=(), expected_generation: int | None = None) -> int:
        self.direct_reads.add('privacy')
        return self._check_privacy(uid, conversation_ids, expected_generation, site='probe')

    def _check_privacy(self, uid, conversation_ids, expected_generation, *, site=None):
        ids = tuple(conversation_ids)
        if getattr(self.transaction, '_read_only', False) is True:
            # Write certificates and token minting require a read-write transaction.
            return assert_batch_write_allowed(
                self.client,
                self.transaction,
                uid,
                conversation_ids=ids,
                expected_generation=expected_generation,
                read_budget=self.read_budget,
                allow_token_mint=False,
                cert_site=None,
            )
        generation = check_cached_write(
            self.client,
            self.transaction,
            uid,
            conversation_ids=ids,
            expected_generation=expected_generation,
            read_budget=self.read_budget,
            site=site,
            on_hit=self._note_tokenless_hit,
        )
        if generation is not None:
            return generation
        return self._check_certified_privacy(uid, ids, expected_generation)

    def _check_certified_privacy(self, uid, ids, expected_generation):
        return assert_batch_write_allowed(
            self.client,
            self.transaction,
            uid,
            conversation_ids=ids,
            expected_generation=expected_generation,
            cert_site=batch_privacy_cert.store_site(),
            **({'read_budget': self.read_budget} if self.read_budget is not None else {}),
            allow_token_mint=status_read_budget.get() is None,
        )

    def _note_tokenless_hit(self, uid, ids, site, decision):
        self.tokenless_hits.append(write_audit.Hit(uid, ids, site, decision))

    def _recertify_expired_leases(self):
        # A previous hit may expire while a later job's authority is being read.
        # Recheck before enlisting writes; each expired lease falls back once.
        while expired := [hit for hit in self.tokenless_hits if hit.site == 'lease' and not hit.decision.fresh()]:
            for hit in expired:
                self._check_certified_privacy(hit.uid, hit.ids, hit.decision.generation)
                self.tokenless_hits.remove(hit)

    def flush(self):
        # Conversation patches set record_lane_owner, a batch-privacy authority
        # field, so the commit-boundary fence appends one token write per owner.
        fence_tokens = len({key.split('/', 1)[0] for table, key in self.patches if table == 'conversations'})
        if len(self.writes) + len(self.patches) + len(self.external) + fence_tokens > 450:
            raise RuntimeError('batch transaction write budget exceeded')
        authorize_buffered_writes(self)
        self._recertify_expired_leases()
        for (table, key), value in self.writes.items():
            # The shared privacy document also owns revocation and deletion state.
            if table == 'go_custody':
                self.transaction.set(self._ref(table, key), value, merge=True)
            else:
                self.transaction.set(self._ref(table, key), value)
        for (table, key), fields in self.patches.items():
            self.transaction.update(self._ref(table, key), fields)
        for ref, value in self.external.values():
            self.transaction.set(ref, value)


# Held replay joins a customer document to the same Firestore commit as its jobs.
# These helpers require a raw Firestore transaction outside the shared job-store protocol.
def held_replay_snapshot(tx: FirestoreTransaction, uid: str, conversation_id: str):
    ref = _conversation_ref(tx.client, uid, conversation_id)
    return ref.get(
        transaction=tx.transaction,
        field_paths=[
            'id',
            'owner_uid',
            'owner_id',
            'uid',
            'status',
            'deleted',
            'sync_merged_into',
            RETAINED_AT,
            'v3_owner_deleted',
            'claims',
            'deleted_spans',
            'send_blocked_spans',
            'v3_backfill_deleted_copies',
            'v3_claims_transferred_to',
            'v3_audio_purge_pending',
            'v3_audio_erased',
            'v3_recording_text_erased',
            'has_transcript_corrections',
            'sync_content_revision',
            'structured.title',
            'structured.overview',
            'data_protection_level',
            'local_replay_unit_ids',
        ],
    )


REPLAY_REFUSED_AT = 'local_replay_refused_at'


def held_offer_deferred(job: dict, now: float) -> bool:
    # Match the Go reader. Allow one minute of skew between the two services.
    at = job.get(REPLAY_REFUSED_AT)
    return isinstance(at, (int, float)) and not isinstance(at, bool) and now - 86400 < at <= now + 60


def defer_held_offer(tx: FirestoreTransaction, key: str, original: dict, now: float) -> None:
    # A partial update cannot recreate a job or restamp its privacy generation or retention fields.
    job = tx.get('jobs', key)
    if job != original or job.get('state') != 'allowance_held' or held_offer_deferred(job, now):
        return
    tx.check_privacy(job['owner_id'], job_privacy_conversation_ids(job), job.get('privacy_generation'))
    tx.patches['jobs', key] = {REPLAY_REFUSED_AT: now}


def defer_held_rejoin(tx: FirestoreTransaction, uid: str, conversation_id: str, fields: dict) -> None:
    # Flush checks privacy before updating the existing row. Keep the general patch API closed.
    allowed = {
        'transcript_segments',
        'transcript_segments_compressed',
        *home_feed_fields.SYNC_HINT_FIELDS,
        'local_replay_unit_ids',
        'structured.title',
        'structured.overview',
        'discarded',
        'recording',
        'home_hidden',
        'home_hidden_reason',
        'home_list_visible',
        'has_content',
        'summary_output_present',
        *SPAN_FIELDS,
        'started_at',
        'finished_at',
        'language',
        'data_protection_level',
    }
    if fields.keys() - allowed or not fields.get('local_replay_unit_ids'):
        raise ValueError('invalid held replay patch')
    tx.patches['conversations', f'{uid}/{conversation_id}'] = deepcopy(fields)


class FirestoreStore:
    def packing_candidates(self, owner_key: str) -> list[dict]:
        """One projected owner prefix, including rows that can block a pack."""
        docs = (
            self.client.collection(f'{self.namespace}_jobs')
            .where('owner_key', '==', owner_key)
            .where('merge_pending', '==', True)
            .order_by('capture_at')
            .order_by('segment_id')
            .select(batch_packing.JOB_FIELDS)
            .limit(batch_packing.PAGE_ROWS)
            .stream(timeout=batch_packing.READ_TIMEOUT_SECONDS, retry=None)
        )
        return [doc.to_dict() for doc in docs]

    def allowance_owners(self, now: float, limit: int) -> list[str]:
        owners = self.client.collection(f'{self.namespace}_allowance_holds')
        due = owners.where('active', '==', True).where('check_at', '<=', now).order_by('check_at')
        return [doc.id for doc in due.limit(max(1, min(limit, 100))).stream()]

    def allowance_page(self, owner_key: str | None, after, limit: int, *, before=None) -> list[str]:
        query = self.client.collection(f'{self.namespace}_jobs').where('state', '==', 'allowance_held')
        if owner_key is not None:
            query = query.where('owner_key', '==', owner_key)
        if before is not None:
            query = query.where('capture_at', '<', before)
        query = query.order_by('capture_at').order_by('segment_id')
        if after is not None:
            query = query.start_after({'capture_at': after[0], 'segment_id': after[1]})
        return [doc.id for doc in query.limit(max(1, min(limit, 100))).stream()]

    def __init__(self, namespace: str, *, firestore_client: Any = None):
        # Require a stage-qualified name; never infer dev from the customer project.
        if namespace not in {'batch_pipeline_prod', 'batch_pipeline_dev'} and not re.fullmatch(
            r'batch_pipeline_test_[a-z0-9_]{1,40}', namespace
        ):
            raise ValueError('explicit batch_pipeline_{prod,dev,test_<id>} namespace required')
        self.namespace = namespace
        self._client = firestore_client
        self._require_stage()

    def _require_stage(self):
        if self.namespace.startswith('batch_pipeline_test_'):
            host = os.getenv('FIRESTORE_EMULATOR_HOST', '')
            if not host.startswith(('127.0.0.1:', 'localhost:')):
                raise RuntimeError('test namespace requires a loopback emulator; no cloud fallback')
            if self._client is not None and getattr(self._client, '_emulator_host', None) != host:
                raise RuntimeError('injected test client must be bound to the loopback emulator')
        else:
            stage = os.getenv('OMI_ENV_STAGE', '').strip().lower()
            if stage not in {'prod', 'dev'} or self.namespace != f'batch_pipeline_{stage}':
                raise RuntimeError('batch namespace must match explicit runtime stage')

    @property
    def client(self):
        self._require_stage()
        return self._client if self._client is not None else get_data_plane_firestore_client()

    def run_read_only(self, body, *, deadline: float | None = None):
        """One strongly consistent snapshot, without transaction retries or a commit."""
        budget = ArtifactReadBudget(deadline if deadline is not None else time.monotonic() + 10, 0, 0)
        return batch_pipeline_reads.read_snapshot(self, body, budget)

    def run(self, body, *, before_attempt=None):
        client = self.client
        last_view: list[FirestoreTransaction] = []
        lever = _SYNC_READ_LEVERS.get(current_read_origin())
        # The shadow comparison measures independent authority reads.
        reuse_reads = bool(lever and lever_enabled(lever) and lever_percent('privacy_checks_shadow') == 0)

        budget = status_read_budget.get()

        def commit(transaction):
            view = FirestoreTransaction(client, self.namespace, transaction, read_budget=budget)
            _note_direct_reads(view)
            last_view[:] = [view]
            scope = batch_transaction_reads(client, transaction) if reuse_reads else nullcontext()
            with scope:
                result = body(view)
                view.flush()
                return result

        if before_attempt is None and budget is None:
            result = self._run_committed(client, commit, last_view)
        else:
            result = self._run_committed(client, commit, last_view, before_attempt=before_attempt, budget=budget)
        for hit in last_view[0].tokenless_hits if last_view else ():
            write_audit.submit(client, hit)
        for key, priority in sorted(last_view[0].hinted_activations) if last_view else ():
            try:
                reseed_hinted_activation(client, self.namespace, key, priority)
            except Exception as error:  # Best effort: the admission already committed.
                logger.warning(
                    'event=batch_frontier_reseed outcome=failed priority=%s exception_type=%s',
                    priority,
                    type(error).__name__,
                )
        return result

    def _run_committed(self, client, commit, last_view, *, before_attempt=None, budget=None):
        from database.firestore_document_probe import observe_transaction_attempt

        run = firestore.transactional(commit) if budget is None else commit

        def new_transaction(**options):
            if budget is None:
                return prepare_transaction(client, before_attempt, **options)
            if before_attempt is not None:
                before_attempt()
            return batch_pipeline_reads.BudgetedSnapshot(client, max_attempts=1)

        def _observed_commit(transaction):
            with observe_transaction_attempt():
                result = run(transaction) if budget is None else transaction.run_status(commit, budget)
            if last_view:
                batch_pipeline_queue_flow.observe_commit(last_view[0])
            return result

        if not contention_retry_enabled():
            return _observed_commit(transaction_with_safe_rollback(new_transaction()))
        # The outer budget owns fresh transaction IDs and all retries. The
        # SDK's same-ID commit loop would multiply the contention window.
        operation = current_operation()
        try:
            return run_with_transaction_contention_retry(
                lambda: new_transaction(max_attempts=1),
                _observed_commit,
                operation_name=operation,
                deadline=budget.deadline if budget is not None else None,
                reserve_retry_time=budget is None,
            )
        except FirestoreContentionExhausted as error:
            # Name the document kinds the last attempt read and wrote, never keys,
            # so the contended document is visible without exposing owners.
            read, wrote = contention_tables(last_view[0]) if last_view else ('none', 'none')
            error.store_tables = f'read={read} wrote={wrote}'  # type: ignore[attr-defined]
            logger.warning(
                'event=batch_store_contention operation=%s reason=%s read_tables=%s write_tables=%s',
                operation,
                error.reason,
                read,
                wrote,
            )
            raise

    def due(self, state: str, now: float, limit: int = 100) -> list[str]:
        return due(self.client, self.namespace, state, now, limit)

    def due_records(self, now: float, limit: int = 100, *, above: float | None = None) -> list[tuple[str, float]]:
        if above is None:
            promote_record_recoveries(self.client, self.namespace, now, limit)
        return due_records(self.client, self.namespace, now, limit, above=above)

    def due_page(self, state: str, now: float, limit: int = 100, after=None) -> list[tuple[str, Any]]:
        return due_page(self.client, self.namespace, state, now, limit, after)

    def protected_retries(self, now: float, limit: int, *, after=None) -> list[dict]:
        return protected_capture_page(self.client, self.namespace, 'retry', now, limit, after=after)

    def oldest(self, priority: int, *, ready_only: bool = False) -> float | None:
        return oldest(self.client, self.namespace, priority, ready_only=ready_only)

    def ready_for_capacity(
        self, priority: int, now: float, *, cap: int | None = None, since: float | None = None
    ) -> int:
        return ready_for_capacity(self.client, self.namespace, priority, now, cap=cap, since=since)

    def oldest_admissible_ready(self, priority: int, now: float) -> float | None:
        return oldest_admissible_ready(self.client, self.namespace, priority, now)

    def aged_ready(self, now: float, limit: int, *, after=None) -> list[dict[str, Any]]:
        return aged_ready(self.client, self.namespace, now, limit, after=after)

    def control_candidate(self, priority: int, pool: str, now: float, *, worker_id: str = '', exclude=()) -> str | None:
        return control_candidate(self.client, self.namespace, priority, pool, now, worker_id=worker_id, exclude=exclude)

    def control_candidates(
        self, priority: int, pool: str, now: float, *, worker_id: str = '', fanout: int | None = None
    ) -> list[str]:
        return control_candidates(self.client, self.namespace, priority, pool, now, worker_id=worker_id, fanout=fanout)

    def acquire_pull_claim(self, shard: str, token: str, now: float, ttl: float) -> bool:
        # One conditional write, no transaction or retrying read set. A stale
        # hint can only lose the CAS, never authorize two simultaneous owners.
        with pull_operation('claim', shard):
            ref = self.client.collection(f'{self.namespace}_pull_claims').document(shard)
            snapshot = ref.get()
            if (snapshot.to_dict() or {}).get('expires_at', 0) > now:
                return False
            value = {'token': token, 'expires_at': now + ttl}
            try:
                if snapshot.exists:
                    ref.update(value, option=firestore.LastUpdateOption(snapshot.update_time), retry=None)
                else:
                    ref.create(value, retry=None)
            except (AlreadyExists, FailedPrecondition, Aborted):
                logger.info('event=batch_shard_contention operation=batch_claim shard=%s outcome=busy', shard)
                return False
            return True

    def oldest_retry(self, priority: int) -> float | None:
        return oldest_retry(self.client, self.namespace, priority)

    def quarantine_fenced(self, segment_id: str, now: float) -> bool:
        return quarantine_fenced(self.client, self.namespace, segment_id, now)

    def retire_deleted_head(self, segment_id: str, now: float) -> str | None:
        return retire_deleted_head(self.client, self.namespace, segment_id, now)

    def cancel_fenced_recovery(self, segment_id: str) -> bool:
        """Revocation-only write, allowed after privacy rejects ordinary job writes."""
        from database.batch_pipeline_privacy import STRUCTURAL_REASONS, BatchPrivacyBlocked
        from database.batch_pipeline_projection_protocol import normalized_binding

        ref = self.client.collection(f'{self.namespace}_jobs').document(segment_id)

        @track_queue_transaction(firestore.transactional)
        def cancel(transaction):
            job = ref.get(transaction=transaction).to_dict() or {}
            if not job or not job.get('recovery'):
                return False
            binding = normalized_binding(job['projection_binding'])
            ids = [value for value in (job.get('conversation_id'), binding.target_conversation_id) if value]
            ids.extend(job.get('conversation_ids') or [])
            if job.get('capture_source_conversation_id'):
                ids.append(job['capture_source_conversation_id'])
            try:
                assert_batch_write_allowed(
                    self.client,
                    transaction,
                    binding.owner_id,
                    conversation_ids=ids,
                    expected_generation=binding.privacy_generation,
                )
            except BatchPrivacyBlocked as error:
                if error.reason in STRUCTURAL_REASONS:
                    return False
                batch_pipeline_queue_flow.stage_job(transaction, job, {**job, 'recovery_state': 'cancelled'})
                transaction.update(ref, {'recovery_state': 'cancelled'})
                return True
            return False

        cancelled = cancel(self.client.transaction())
        if cancelled:
            from database.batch_pipeline_shadow_hook import mirror_refresh

            mirror_refresh(self.namespace, [('jobs', segment_id)])  # A2 shadow: no-op unless shadow mode
        return cancelled

    def defer_privacy_blocked_record(self, segment_id: str, until: float, now: float) -> bool:
        return defer_privacy_blocked_record(self.client, self.namespace, segment_id, until, now)

    def defer_privacy_blocked_overflow(self, segment_id: str, until: float, now: float) -> bool:
        return defer_privacy_blocked_overflow(self.client, self.namespace, segment_id, until, now)

    def longest_ready_pending(self, owner_key: str) -> dict | None:
        # A hint read outside any transaction; the bypass transaction re-verifies it.
        return longest_ready_pending(self.client, self.namespace, owner_key)

    def fresh_pending(self, owner_key: str, limit: int) -> list[dict]:
        # A hint read outside any transaction; the fresh-first transaction re-verifies it.
        return fresh_pending(self.client, self.namespace, owner_key, limit)

    def ready_pending(self, owner_key: str, limit: int, *, after=None) -> list[dict]:
        return ready_pending(self.client, self.namespace, owner_key, limit, after=after)

    def ready_owners(
        self, after_owner_key: str | None, limit: int, *, ceiling_owner_key: str | None = None, descending: bool = False
    ) -> list[tuple[str, str | None]]:
        return ready_owners(
            self.client,
            self.namespace,
            after_owner_key,
            limit,
            ceiling_owner_key=ceiling_owner_key,
            descending=descending,
        )

    def held_merge_owners(self, limit: int, *, after: str | None = None) -> list[tuple[str, str | None]]:
        return held_merge_owners(self.client, self.namespace, limit, after=after)

    def projection_finish_backfill_complete(self) -> bool:
        return backfill_complete(self.client, self.namespace)

    def projection_followup_backfill_complete(self) -> bool:
        return followup_backfill_complete(self.client, self.namespace)

    def projection_pending(self, limit: int = 100, *, snapshots: dict | None = None) -> list[str]:
        return projection_pending(self.client, self.namespace, limit, snapshots=snapshots)

    def projection_page(
        self,
        limit: int = 100,
        *,
        after: tuple | None = None,
        states: tuple[str, ...] = PROJECTION_DISCOVERY_STATES,
        due_before: float | None = None,
        exclude_async: bool = False,
        followup_due_before: float | None = None,
        snapshots: dict | None = None,
    ) -> tuple[list[str], Any]:
        page = projection_page(
            self.client,
            self.namespace,
            limit,
            after=after,
            states=states,
            due_before=due_before,
            exclude_async=exclude_async,
            followup_due_before=followup_due_before,
            snapshots=snapshots,
        )
        return page[0], page[1]

    def projection_page_with_outbox(self, **scope):
        return projection_page(self.client, self.namespace, include_outbox=True, **scope)

    def projection_outbox_page(
        self, now: float, limit: int, *, due_after: float | None = None
    ) -> list[outbox.DueObligation]:
        return projection_outbox_page(self.client, self.namespace, now, limit, due_after=due_after)

    def projection_successor(self, owner_key: str, previous: str | None) -> str | None:
        return projection_successor(self.client, self.namespace, owner_key, previous)


def projection_pending(client: Any, namespace: str, limit: int = 100, *, snapshots: dict | None = None) -> list[str]:
    return projection_page(client, namespace, limit, snapshots=snapshots)[0]


def projection_page(
    client: Any,
    namespace: str,
    limit: int = 100,
    *,
    after: tuple | None = None,
    states: tuple[str, ...] = PROJECTION_DISCOVERY_STATES,
    due_before: float | None = None,
    exclude_async: bool = False,
    followup_due_before: float | None = None,
    include_outbox: bool = False,
    snapshots: dict | None = None,
):
    """Stable keyset page; the cursor survives removal of its source row.

    __name__ breaks committed_at ties (including siblings committed together).
    Cursor values are discovery hints, never authorization or ordering fences.
    When supplied, ``snapshots`` receives the result documents already read for this page.
    ``states`` narrows the same ``in`` filter to a subset of the drain states.
    A seed cursor ``(committed_at, '')`` starts at that time, before every key
    (the follow-up desync offset); keys are never empty.

    ``followup_due_before`` selects the independent follow-up due clock, only
    after that clock's separately admitted writer/backfill rollout. It cannot
    be combined with ``due_before`` on a shared cursor.

    ``due_before`` adds a finish-clock range filter: only rows whose
    ``projection_finish_due_at`` has passed. That field leads the ordering
    because Firestore serves a range filter on the first ordered field only, so
    the cursor becomes ``(due_at, committed_at, key)`` and a seed
    ``(due_at,)`` starts at that clock. ``exclude_async`` adds a lower bound
    on that same field, excluding negative async ownership hints. Without a
    clock ordering the option is inert and the legacy page stays unchanged.
    """
    if not states or not set(states) <= set(PROJECTION_OBLIGATION_STATES):
        raise ValueError('projection discovery states must be drain states')
    if due_before is not None and followup_due_before is not None:
        raise ValueError('finish and follow-up clocks require independent discovery cursors')
    clock_field = FOLLOWUP_DUE_FIELD if followup_due_before is not None else PROJECTION_FINISH_DUE_FIELD
    cutoff = followup_due_before if followup_due_before is not None else due_before
    collection = client.collection(f'{namespace}_results')
    if cutoff is None:
        query = collection.where('projection_state', 'in', list(states)).order_by('committed_at').order_by('__name__')
    else:
        query = (
            collection.where('projection_state', 'in', list(states))
            .where(clock_field, '<=', float(cutoff))
            .order_by(clock_field)
            .order_by('committed_at')
            .order_by('__name__')
        )
    if exclude_async and due_before is not None:
        query = query.where(PROJECTION_FINISH_DUE_FIELD, '>=', 0.0)
    seeded = after is not None and len(after) == 2 and after[1] == ''
    if cutoff is not None:
        if after is not None and len(after) == 3:
            query = query.start_after(
                {
                    clock_field: after[0],
                    'committed_at': after[1],
                    '__name__': collection.document(after[2]),
                }
            )
        elif after is not None:
            query = query.start_at({clock_field: after[0]})
    elif after is not None and seeded:
        query = query.start_at({'committed_at': after[0]})
    elif after is not None:
        query = query.start_after({'committed_at': after[0], '__name__': collection.document(after[-1])})
    size = max(1, min(limit, 200))
    docs = list(query.limit(size).stream())
    # Wrap even when blocked rows remain. Rows inserted behind the cursor are
    # revisited on the next cycle; no durable obligation is skipped or mutated.
    if len(docs) == size:
        last = docs[-1].to_dict()
        if cutoff is None:
            cursor = (last['committed_at'], docs[-1].id)
        else:
            cursor = (last[clock_field], last['committed_at'], docs[-1].id)
    else:
        cursor = None
    ids = [doc.id for doc in docs]
    if snapshots is not None:
        snapshots.update((doc.id, doc) for doc in docs)
    if include_outbox:
        # Keep the raw page and cursor for telemetry, pagination and budgets.
        return ids, cursor, {doc.id for doc in docs if outbox.covered(doc.id, doc.to_dict())}
    return ids, cursor


def projection_outbox_page(
    client: Any, namespace: str, now: float, limit: int, *, due_after: float | None = None
) -> list[outbox.DueObligation]:
    docs = outbox.due_query(client, namespace, now, limit, due_after=due_after).stream()
    return [due for doc in docs if (due := outbox.due_obligation(doc.id, doc.to_dict())) is not None]


def projection_successor(client: Any, namespace: str, owner_key: str, previous: str | None) -> str | None:
    """The owner's result committed directly after ``previous`` in its log.

    The result log is a per-owner singly linked list; two matches fail closed.
    A discovery hint only: the transactional predecessor check still decides.
    """
    docs = list(
        client.collection(f'{namespace}_results')
        .where('owner_key', '==', owner_key)
        .where('previous_segment_id', '==', previous)
        .order_by('__name__')
        .limit(2)
        .stream()
    )
    return docs[0].id if len(docs) == 1 else None


def first_pending(client: Any, namespace: str, owner_key: str, *, transaction: Any = None) -> dict | None:
    docs = pending_page(client, namespace, owner_key, 1, transaction=transaction)
    return docs[0] if docs else None


def pending_page(
    client: Any, namespace: str, owner_key: str, limit: int, *, transaction: Any = None, after=None
) -> list[dict]:
    """Capture-ordered pending rows strictly after the cursor, at most 160."""
    query = (
        client.collection(f'{namespace}_jobs')
        .where('owner_key', '==', owner_key)
        .where('merge_pending', '==', True)
        .order_by('capture_at')
        .order_by('segment_id')
    )
    if after is not None:
        query = query.start_after({'capture_at': after[0], 'segment_id': after[1]})
    docs = query.limit(max(1, min(limit, 160))).stream(transaction=transaction)
    return [doc.to_dict() for doc in docs]


RECENT_PENDING_FIELDS = (
    'capture_at',
    'duration_seconds',
    'enqueued_at',
    'state',
    'compute_decision',
    'recovery_state',
)


def recent_pending(
    client: Any, namespace: str, owner_key: str, since: float, limit: int, *, timeout: float | None = None
) -> list[dict]:
    """The owner's units not merged yet whose audio was captured at or after ``since``, earliest first.

    Scheduling fields only, no content. Served by the owner pending index (``pending_nonterminal``): the
    range sits on its first ordered field, so no new index is needed.
    """
    query = (
        client.collection(f'{namespace}_jobs')
        .where('owner_key', '==', owner_key)
        .where('merge_pending', '==', True)
        .where('capture_at', '>=', since)
        .order_by('capture_at')
        .order_by('segment_id')
        .select(RECENT_PENDING_FIELDS)
        .limit(max(1, min(limit, 160)))
    )
    return [doc.to_dict() for doc in query.stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)]


def first_ready_pending(client: Any, namespace: str, owner_key: str, *, transaction: Any = None) -> dict | None:
    """The owner's earliest-captured pending row that already has a result (bounded head wait)."""
    docs = list(
        client.collection(f'{namespace}_jobs')
        .where('owner_key', '==', owner_key)
        .where('merge_pending', '==', True)
        .where('state', '==', 'result_ready')
        .order_by('capture_at')
        .order_by('segment_id')
        .limit(1)
        .stream(transaction=transaction)
    )
    return docs[0].to_dict() if docs else None


def ready_pending(client: Any, namespace: str, owner_key: str, limit: int, *, after=None) -> list[dict]:
    """Bounded existing ready-head query, only for a sibling-blocked recording group."""
    query = (
        client.collection(f'{namespace}_jobs')
        .where('owner_key', '==', owner_key)
        .where('merge_pending', '==', True)
        .where('state', '==', 'result_ready')
        .order_by('capture_at')
        .order_by('segment_id')
    )
    if after is not None:
        query = query.start_after({'capture_at': after[0], 'segment_id': after[1]})
    return [doc.to_dict() for doc in query.limit(max(1, min(limit, 160))).stream()]


def longest_ready_pending(client: Any, namespace: str, owner_key: str) -> dict | None:
    """The owner's pending result that has waited longest; rows without ``ready_at`` never match.

    Non-transactional discovery hint: it takes no transactional query lock.
    """
    docs = list(
        client.collection(f'{namespace}_jobs')
        .where('owner_key', '==', owner_key)
        .where('merge_pending', '==', True)
        .where('state', '==', 'result_ready')
        .order_by('ready_at')
        .limit(1)
        .stream()
    )
    return docs[0].to_dict() if docs else None


def ready_owners(
    client: Any,
    namespace: str,
    after_owner_key: str | None,
    limit: int,
    *,
    ceiling_owner_key: str | None = None,
    descending: bool = False,
) -> list[tuple[str, str | None]]:
    # Seek past the entire owner, never through its potentially huge block.
    query = (
        client.collection(f'{namespace}_jobs')
        .where('state', '==', 'result_ready')
        .where('merge_pending', '==', True)
        .order_by('owner_key', direction='DESCENDING' if descending else 'ASCENDING')
    )
    if ceiling_owner_key is not None:
        query = query.where('owner_key', '<=', ceiling_owner_key)
    owners = []
    for _ in range(max(1, min(limit, 100))):
        page = query if after_owner_key is None else query.where('owner_key', '>', after_owner_key)
        docs = list(page.limit(1).stream())
        if not docs:
            break
        row = docs[0].to_dict()
        after_owner_key = row['owner_key']
        owners.append((after_owner_key, row.get('owner_id')))
    return owners


def held_merge_owners(
    client: Any, namespace: str, limit: int, *, after: str | None = None
) -> list[tuple[str, str | None]]:
    """Owners whose catch-up commits are held for projection depth: (owner key, owner id or None).

    Ordered by owner key after ``after`` so callers can rotate through every
    marker. The marker stores no user ID; the owner's earliest pending job
    supplies it. None means nothing is pending, so the marker is stale.
    """
    collection = client.collection(f'{namespace}_merge_holds')
    query = collection.where('held', '==', True).order_by('__name__')
    if after is not None:
        query = query.start_after({'__name__': collection.document(after)})
    marks = query.limit(max(1, min(limit, 100))).stream()
    owners = []
    for mark in marks:
        job = first_pending(client, namespace, mark.id)
        owners.append((mark.id, job.get('owner_id') if job else None))
    return owners


def fresh_first_pending(
    client: Any, namespace: str, owner_key: str, *, ready: bool, transaction: Any, after=None
) -> dict | None:
    query = (
        client.collection(f'{namespace}_jobs')
        .where('owner_key', '==', owner_key)
        .where('merge_pending', '==', True)
        .where('fresh_capture', '==', True)
    )
    if ready:
        query = query.where('state', '==', 'result_ready')
    query = query.order_by('capture_at').order_by('segment_id')
    if after is not None:
        query = query.start_after({'capture_at': after[0], 'segment_id': after[1]})
    return next((doc.to_dict() for doc in query.limit(1).stream(transaction=transaction)), None)


def fresh_pending(client: Any, namespace: str, owner_key: str, limit: int) -> list[dict]:
    """The owner's earliest-captured pending fresh rows, ready or not (fresh-first merge).

    Non-transactional discovery hint: it takes no transactional query lock.
    """
    query = (
        client.collection(f'{namespace}_jobs')
        .where('owner_key', '==', owner_key)
        .where('merge_pending', '==', True)
        .where('fresh_capture', '==', True)
    )
    return [
        doc.to_dict()
        for doc in query.order_by('capture_at').order_by('segment_id').limit(max(1, min(limit, 32))).stream()
    ]


# A single indexed capture_at range plus LIMIT bounds discovery independently
# of old retry stock. Check due time and immutable END locally; a second range
# on available_at would allow an unbounded index scan before LIMIT.
def protected_capture_page(
    client, namespace, state, now, limit, *, owner_key=None, priority=None, after=None, transaction=None
):
    if state not in ('ready', 'retry'):
        raise ValueError('protected discovery is ready/retry only')
    if state == 'ready' and (owner_key is None or priority not in (1, 2)):
        raise ValueError('ready discovery requires an owner and backfill priority')
    query = (
        client.collection(f'{namespace}_jobs')
        .where('state', '==', state)
        .where('compute_decision.outcome', 'in', ['unattempted', 'allowed'])
    )
    if owner_key is not None:
        query = query.where('owner_key', '==', owner_key)
    if priority is not None:
        query = query.where('priority', '==', priority)
    query = (
        query.where('capture_at', '>=', protected_lower_bound(now) - MAX_DURATION_SECONDS)
        .where('capture_at', '<=', now)
        .order_by('capture_at', direction='DESCENDING')
        .order_by('segment_id', direction='DESCENDING')
    )
    if after is not None:
        query = query.start_after({'capture_at': after[0], 'segment_id': after[1]})
    bound = READY_PAGE_SIZE if state == 'ready' else RETRY_PAGE_SIZE
    return [doc.to_dict() for doc in query.limit(max(1, min(limit, bound))).stream(transaction=transaction)]


def ready_predecessor(
    client: Any, namespace: str, owner_key: str, priority: int, segment_id: str, *, transaction: Any = None
) -> dict | None:
    # Leased/completed rows retain stale next links. Only a ready row in this
    # owner's priority FIFO can be the live predecessor. Two matches fail closed.
    docs = list(
        client.collection(f'{namespace}_jobs')
        .where('owner_key', '==', owner_key)
        .where('priority', '==', priority)
        .where('state', '==', 'ready')
        .where('next', '==', segment_id)
        .order_by('__name__')
        .limit(2)
        .stream(transaction=transaction)
    )
    return docs[0].to_dict() if len(docs) == 1 else None


# A row the promotion leaves waiting (no lease_recovery mark, a raising row) never blocks the rows
# behind it: the scan reads past it and resumes after it on the next drain pass (SCA-7909).
PROMOTE_SCAN = GuardedScan('record_recovery_promotion', page_size=100, max_pages=2)


def promote_record_recoveries(client: Any, namespace: str, now: float, limit: int = 100, *, budget: Any = None) -> int:
    """Resume accepted bytes from the active repair path even after mode rollback.

    The caller's ``budget.check()`` raises ``BudgetExhausted`` (a ``BaseException``), which ends the pass
    through the per-row guard; any other row failure is counted and the scan moves on.
    """
    if budget is not None:
        budget.check()

    def promote(row: tuple[str, Any]) -> bool:
        if budget is not None:
            budget.check()
        return bool(record_recovery_gate.promote(client, namespace, row[0], now))

    return PROMOTE_SCAN.run(
        lambda after, size: due_page(client, namespace, record_recovery_gate.WAITING_STATE, now, size, after),
        promote,
        key=lambda row: (row[1], row[0]),
        page_size=min(limit, PROMOTE_SCAN.page_size),
    ).progressed


def due(
    client: Any, namespace: str, state: str, now: float, limit: int = 100, *, promote_recoveries: bool = True
) -> list[str]:
    if state not in {'leased', 'retry', 'result_ready', 'record_pending', record_recovery_gate.WAITING_STATE}:
        raise ValueError('only recoverable states may be scanned')
    field = {
        'leased': 'lease_until',
        'retry': 'available_at',
        'result_ready': 'enqueued_at',
        'record_pending': 'available_at',
        record_recovery_gate.WAITING_STATE: 'available_at',
    }[state]
    if state == 'record_pending' and promote_recoveries:
        promote_record_recoveries(client, namespace, now, limit)
    docs = (
        client.collection(f'{namespace}_jobs')
        .where('state', '==', state)
        .where(field, '<=', now)
        .order_by(field)
        .limit(max(1, min(limit, 500 if state == 'record_pending' else 100)))
        .stream()
    )
    return [doc.id for doc in docs]


def due_records(
    client: Any, namespace: str, now: float, limit: int = 100, *, above: float | None = None
) -> list[tuple[str, float]]:
    """The ``record_pending`` page of ``due`` with each row's ``available_at``, so a drain can see seal wakes (0).

    ``above`` skips rows at or below that clock: a second read past the wakes.
    """
    query = client.collection(f'{namespace}_jobs').where('state', '==', 'record_pending')
    if above is not None:
        query = query.where('available_at', '>', above)
    docs = query.where('available_at', '<=', now).order_by('available_at').limit(max(1, min(limit, 500))).stream()
    return [(doc.id, float((doc.to_dict() or {})['available_at'])) for doc in docs]


def due_page(
    client: Any, namespace: str, state: str, now: float, limit: int = 100, after: Any = None
) -> list[tuple[str, Any]]:
    """``due`` with a cursor: ``(id, due field)`` oldest first, after ``after`` (the last pair reversed).

    The explicit ``__name__`` order is the implicit order of the inequality, so it needs no new index.
    """
    if state not in {'leased', 'retry', record_recovery_gate.WAITING_STATE}:
        raise ValueError('only recoverable states may be paged')
    field = 'lease_until' if state == 'leased' else 'available_at'
    query = client.collection(f'{namespace}_jobs').where('state', '==', state).where(field, '<=', now).order_by(field)
    if after is not None:
        query = query.order_by('__name__').start_after({field: after[0], '__name__': after[1]})
    docs = query.limit(max(1, min(limit, 100))).stream()
    return [(doc.id, (doc.to_dict() or {}).get(field)) for doc in docs]


# Bounded FIFO prefix walked past policy holds and dispositioned rows. An
# exempt prefix with a sentinel exports NaN: an unmeasured commitment may sit
# beyond the bound. The observer and pager report that incomplete scan as
# blindness; retiring holds themselves stays with the custody track.
OLDEST_POLICY_HOLD_SCAN_LIMIT = 500
# A hold that lasts until the plan or the no-server-text list changes.
PARKED_REASONS = frozenset({'allowance_exhausted', 'server_text_off'})


def allowance_held_count(client: Any, namespace: str) -> int:
    """Hourly leader census, outside the pending-work sample and never a row walk."""
    return int(client.collection(f'{namespace}_jobs').where('state', '==', 'allowance_held').count().get()[0][0].value)


REPLAY_SAMPLE_LIMIT = 512


def held_replay_sample(client: Any, namespace: str, now: float) -> tuple[int, float] | None:
    """One hourly range on the sparse mark. Never report a partial page as the fleet."""
    rows = (
        client.collection(f'{namespace}_jobs')
        .where(REPLAY_REFUSED_AT, '>', now - 86400)
        .where(REPLAY_REFUSED_AT, '<=', now + 60)
        .select(['state', 'capture_at', REPLAY_REFUSED_AT])
        .limit(REPLAY_SAMPLE_LIMIT + 1)
        .stream(timeout=5, retry=None)
    )
    count, oldest = 0, 0.0
    for index, doc in enumerate(rows):
        if index == REPLAY_SAMPLE_LIMIT:
            return None
        job = doc.to_dict()
        if job.get('state') != 'allowance_held' or not held_offer_deferred(job, now):
            continue
        capture = float(job['capture_at'])
        if not math.isfinite(capture) or capture <= 0:
            raise ValueError('invalid held capture clock')
        count += 1
        oldest = max(oldest, now - capture)
    return count, oldest


def is_allowance_policy_hold(job: dict[str, Any]) -> bool:
    """A durable end-of-allowance hold parks the obligation outside compute.

    scheduler.defer records the decision on the job document; an
    allowance_exhausted hold is a policy parking state, not a compute
    commitment, so age-based safety proxies must not measure it (2026-10-25:
    131 such holds, ~26h old, kept the in-cluster guard's
    uncommitted_job_age_over_30m proxy tripped permanently and masked real
    wedges). An unevaluated re-evaluation clears the decision to BLIND without
    ending the hold; until an allow or another hold replaces it, the job's
    last_policy_hold still classifies it (2026-10-27: held jobs re-read as
    decisionless between evaluations flapped the proxy to ~54h).
    """
    decision = job.get('compute_decision')
    if not decision:
        return (job.get('last_policy_hold') or {}).get('reason') in PARKED_REASONS
    return decision.get('outcome') == 'held' and decision.get('reason') in PARKED_REASONS


def is_policy_hold(job: dict[str, Any], now: float | None = None) -> bool:
    """A parked obligation the uncommitted-age proxy must not measure: an allowance hold, or a live
    ``vendor_held`` provider unit (vendor_route_contracts.is_vendor_policy_hold). A vendor hold
    whose redrive is overdue past the stale grace is measured again, so a dead redrive surfaces.
    """
    if is_allowance_policy_hold(job):
        return True
    if job.get('state') != 'vendor_held':
        return False
    from config.batch_pipeline_vendor_failover import held_redrive_seconds, held_stale_grace_seconds
    from utils.batch_pipeline.vendor_route_contracts import is_vendor_policy_hold

    return is_vendor_policy_hold(
        job,
        time.time() if now is None else now,
        redrive_seconds=held_redrive_seconds(),
        stale_grace_seconds=held_stale_grace_seconds(),
    )


def ready_for_capacity(
    client: Any, namespace: str, priority: int, now: float, *, cap: int | None = None, since: float | None = None
) -> int:
    """Count work awaiting a first/re-authorized attempt, never held legacy debt.

    New admission explicitly records unattempted; existing workers already
    replace it with allowed/held or clear it on an unevaluated refusal. Reusing
    that authoritative state avoids a new eligibility bit that old workers
    would fail to clear during a mixed-version roll. Unmarked legacy jobs remain
    durable/drainable but cannot buy GPUs. This hint never grants paid compute.

    ``cap`` limits the aggregation to that many index entries (SCA-6363): the answer is
    ``min(true count, cap)`` and bills at most ``ceil(cap / 1000)`` reads. Callers pass a cap
    strictly above their decision threshold (``config.batch_ready_count_cap.above``).
    ``BATCH_READY_COUNT_CAP_ENABLED=false`` ignores it.

    ``since`` counts only rows that came due after it, on the same index.
    """
    limit = ready_count_cap(cap)
    query = (
        client.collection(f'{namespace}_jobs')
        .where('priority', '==', priority)
        .where('state', '==', 'ready')
        .where('merge_pending', '==', True)
        .where('compute_decision.outcome', 'in', ['unattempted', 'allowed'])
        .where('available_at', '<=', now)
    )
    if since is not None:
        query = query.where('available_at', '>', since)
    if limit is not None:
        query = query.limit(limit)
    count = query.count().get()[0][0].value
    # The pinned SDK decodes integer_value=0 through ``integer or double``,
    # yielding 0.0. Preserve that real empty result; do not coerce missing,
    # fractional, negative or otherwise malformed responses into capacity.
    if type(count) is float and count == 0.0:
        count = 0
    if type(count) is not int or count < 0 or (limit is not None and count > limit):
        raise ValueError('nonnegative integer capacity count required')
    return count


# Bounded ready prefix the vendor-overflow backlog read walks (route selection, one read per
# refresh in the healthy case). Policy holds and deferred rows at the head are skipped.
ADMISSIBLE_READY_SCAN_LIMIT = 20


def is_admissible_ready(job: dict[str, Any], now: float) -> bool:
    """The ``ready_for_capacity`` predicate on one ready row: work a GPU would run if it had a lane."""
    decision = job.get('compute_decision')
    available_at = job.get('available_at')
    return (
        job.get('merge_pending') is True
        and isinstance(decision, dict)
        and decision.get('outcome') in ('unattempted', 'allowed')
        and isinstance(available_at, (int, float))
        and available_at <= now
        and not is_policy_hold(job, now)
    )


def oldest_admissible_ready(client: Any, namespace: str, priority: int, now: float) -> float | None:
    """Enqueue time of the oldest admissible ready unit, or None when the bounded prefix has none.

    Same index as ``oldest(ready_only=True)``. A due allowance hold back in ``ready`` carries an
    hours-old enqueue time, so it is skipped rather than read as GPU backlog. A prefix made only of
    skipped rows reads as no backlog: overflow then fails toward GPU, which is today's routing.
    """
    docs = (
        client.collection(f'{namespace}_jobs')
        .where('priority', '==', priority)
        .where('state', '==', 'ready')
        .order_by('enqueued_at')
        .limit(ADMISSIBLE_READY_SCAN_LIMIT)
        .stream()
    )
    for doc in docs:
        job = doc.to_dict()
        if is_admissible_ready(job, now):
            return job['enqueued_at']
    return None


# Bounded prefix the vendor overflow pump reads per pass (at most one pass per 5 s fleet-wide).
AGED_READY_SCAN_LIMIT = 100


def aged_ready(client: Any, namespace: str, now: float, limit: int, *, after=None) -> list[dict[str, Any]]:
    """Overflow-stamped ready jobs never offered to GPU admission whose overflow is due, oldest first.

    Only stamped units carry ``overflow_due_at``, so units that may never move cannot fill the prefix. The pump
    re-checks admissibility and the wait, and every move re-checks the row in its own transaction. ``after``
    is the page before's last ``(overflow_due_at, segment_id)``; the segment id is the document id.
    """
    query = (
        client.collection(f'{namespace}_jobs')
        .where('state', '==', 'ready')
        .where('compute_decision.outcome', '==', 'unattempted')
        .where('overflow_due_at', '<=', now)
        .order_by('overflow_due_at')
    )
    if after is not None:
        query = query.order_by('__name__').start_after({'overflow_due_at': after[0], '__name__': after[1]})
    return [doc.to_dict() for doc in query.limit(max(1, min(limit, AGED_READY_SCAN_LIMIT))).stream()]


def oldest(client: Any, namespace: str, priority: int, *, ready_only: bool = False) -> float | None:
    query = client.collection(f'{namespace}_jobs').where('priority', '==', priority)
    if ready_only:
        docs = list(query.where('state', '==', 'ready').order_by('enqueued_at').limit(1).stream())
        return docs[0].to_dict()['enqueued_at'] if docs else None
    # The uncommitted-age proxy must measure the oldest real commitment: walk a
    # bounded prefix of the FIFO and skip allowance and vendor policy holds. Early return
    # keeps the healthy case a one-document read; a sentinel row beyond the
    # bound (limit + 1) distinguishes truncation from a FIFO that happens to be
    # exactly as long as the bound.
    docs = iter(
        query.where('merge_pending', '==', True)
        .order_by('enqueued_at')
        .limit(OLDEST_POLICY_HOLD_SCAN_LIMIT + 1)
        .stream()
    )
    scanned = 0
    for doc in docs:
        scanned += 1
        if scanned > OLDEST_POLICY_HOLD_SCAN_LIMIT:
            break  # the sentinel row exists: the scan was truncated
        job = doc.to_dict()
        if is_queue_dispositioned(job) or is_policy_hold(job):
            continue
        return job['enqueued_at']
    if scanned > OLDEST_POLICY_HOLD_SCAN_LIMIT:
        # An unmeasured commitment may exist beyond the bound. NaN is an
        # incomplete measurement, never a hold misreported as late work or a
        # false fresh zero. The guard and alert route treat this as blindness.
        return float('nan')
    return None


def control_candidate(
    client: Any, namespace: str, priority: int, pool: str, now: float, *, worker_id: str = '', exclude=()
) -> str | None:
    candidates = control_candidates(client, namespace, priority, pool, now, worker_id=worker_id)
    return next((key for key in candidates if key not in exclude), None)


def control_candidates(
    client: Any, namespace: str, priority: int, pool: str, now: float, *, worker_id: str = '', fanout: int | None = None
) -> list[str]:
    if priority not in (0, 1, 2, 3) or pool not in {'batch', 'live'}:
        raise ValueError('bounded priority and pool required')
    prefix = f'p{priority}_'
    service, available = prefix + 'service', prefix + pool + '_available_at'
    docs = list(
        client.collection(f'{namespace}_control')
        .where(prefix + 'active', '==', True)
        .where(service, '>=', 0)
        .where(available, '<=', now)
        .order_by(service)
        .order_by(available)
        .limit(control_candidate_fanout(fanout) if worker_id else 1)
        .stream()
    )
    if worker_id:
        # Service remains the primary fairness key. Only equal-service shards
        # use worker affinity, and a busy shard can be skipped without writes.
        docs.sort(key=lambda doc: (doc.to_dict()[service], hashlib.sha256(f'{worker_id}:{doc.id}'.encode()).digest()))
    return [doc.id for doc in docs]


def is_queue_dispositioned(job: dict[str, Any]) -> bool:
    """Custody has left the compute queue; recovery/projection have their own alarms.

    A completed terminal marker alone is insufficient: result_ready still owes
    its ordered commit. Unknown states remain measured, so schema drift fails closed.
    """
    return job.get('state') in {'dead', 'quarantined', 'quarantine_parked', 'committed', 'privacy_blocked'}


def oldest_retry(client: Any, namespace: str, priority: int) -> float | None:
    docs = iter(
        client.collection(f'{namespace}_jobs')
        .where('priority', '==', priority)
        .where('retry_started_at', '>=', 0)
        .order_by('retry_started_at')
        .limit(OLDEST_POLICY_HOLD_SCAN_LIMIT + 1)
        .stream()
    )
    for index, doc in enumerate(docs):
        if index == OLDEST_POLICY_HOLD_SCAN_LIMIT:
            return float('nan')
        job = doc.to_dict()
        if not is_queue_dispositioned(job) and not is_policy_hold(job):
            return job['retry_started_at']
    return None


# 2-hour timeliness alarm (David, 2026-11-02). Indexes: jobs (state, enqueued_at), the capacity index, jobs
# (priority, retry_started_at), jobs (state, recovery_state, enqueued_at) and results (projection_state, committed_at).
# provider_running is in-flight vendor work; provider_pending stays out (allowance holds park it for a
# day) and is exported by the provider-stage stock gauges instead.
TIMELINESS_ACTIVE_STATES = ('leased', 'provider_running', 'result_ready')
TIMELINESS_UNCOMMITTED_STATES = (*TIMELINESS_ACTIVE_STATES, 'ready', 'retry', 'vendor_held')
TIMELINESS_HOLD_SCAN_LIMIT = 20
TIMELINESS_PROJECTION_SCAN_LIMIT = 50
TIMELINESS_BACKLOG_COUNT_LIMIT = 10_000


def is_timeliness_hold(job: dict[str, Any], now: float) -> bool:
    """A deliberate admission refusal (allowance, budget, fair use, daily ceiling) or a live vendor hold."""
    return is_policy_hold(job, now) or (job.get('compute_decision') or {}).get('outcome') == 'held'


def is_terminal_empty(job: dict[str, Any]) -> bool:
    """Settled empty_asr, failed held, with no recoverable speech: measured held VAD speech exactly 0."""
    return (
        job.get('state') == 'quarantined'
        and job.get('recovery_state') == 'failed_held'
        and ((job.get('recovery') or {}).get('failure') or {}).get('reason') == 'empty_asr'
        and job.get('measured_held_vad_speech_seconds') == 0
    )


def _index_not_ready(error: FailedPrecondition) -> bool:
    message = str(error).lower()
    return 'requires an index' in message or ('index' in message and ('not ready' in message or 'building' in message))


@read_origin('job:batch_pipeline_store:timeliness_sample')
def timeliness_sample(
    client: Any,
    namespace: str,
    epoch: float,
    now: float,
    sla: float,
    *,
    terminal_empty_processed: bool = False,
    walk_cursors: dict | None = None,
) -> dict[str, Any]:
    """Unpublished units by wait leg: oldest ``enqueued_at`` at or after ``epoch``, counts past ``sla`` for the
    new cohort, and backlog counts before ``epoch``. With ``batch_timeliness_leader`` on, each backlog
    count is capped at 10,000 index entries: values at the cap are lower bounds. The assignment-held
    backlog alert treats saturation as actionable stock, independently of its one-hour growth condition.
    Lever 0 restores the exact, unbounded historical counts. Post-epoch counts stay exact.

    All-time companion counts are not computed here; see ``timeliness_all_time_counts``.

    ``terminal_empty`` is always counted. With ``terminal_empty_processed`` those units leave the quarantined
    leg: its count subtracts them exactly, so a page of them can hide a younger unit but never a breach.

    Holds must never fill a bound: ``ready`` is read through the capacity index with the decision filtered in
    the query, admission holds park in ``retry`` without ``retry_started_at`` (compute-failure retries are read
    by that field), and live ``vendor_held`` units are walked apart from active work. Results carry no enqueue
    time, so the projection leg reads the jobs behind its oldest committed rows; its counts clock from
    ``committed_at``, a lower bound. ``truncated`` names a leg whose bounded prefix may hide an older unit;
    any staged-input index that is not ready degrades only its own stream and marks ``staged_input``.
    """
    jobs = client.collection(f'{namespace}_jobs')
    results = client.collection(f'{namespace}_results')
    due = now - sla
    invalid_staged_clocks: set[str] = set()
    unclocked_staged_inputs: set[str] = set()

    def first(query, field):
        docs = list(query.order_by(field).limit(1).stream())
        return docs[0].to_dict()[field] if docs else None

    def first_valid_clock(query, field, predicate=None, clock=None):
        # Metrics-only: a malformed clock must not mask a later dated held row.
        # Keep limit(1) on each RPC: valid stock still costs one document read.
        query = query.order_by(field).limit(1)
        examined = 0
        oldest = None
        while docs := list(query.stream()):
            # Do not publish a false healthy zero or run an unbounded fleet scan.
            # The existing sample-error/staleness path reports incomplete ages.
            examined += 1
            if predicate is not None and examined > 128:
                raise RuntimeError('staged input age scan incomplete')
            doc = docs[0]
            job = doc.to_dict()
            if clock is not None and held_input_leg(job) and invalid_staged_clock(job):
                invalid_staged_clocks.add(doc.id)
                if age_deleted(job) and staged_enqueue(job) is None:
                    unclocked_staged_inputs.add(doc.id)
            started = job.get(field)
            if (
                clock is not None
                and oldest is not None
                and isinstance(started, (int, float))
                and not isinstance(started, bool)
                and started >= oldest
            ):
                return oldest  # A restage cannot predate its admission; later admissions cannot win.
            if (
                isinstance(started, (int, float))
                and not isinstance(started, bool)
                and math.isfinite(started)
                and started > 0
                and (predicate is None or predicate(doc.to_dict()))
            ):
                if clock is None:
                    return started
                stamp = clock(doc.to_dict())
                if stamp is not None and stamp >= started:
                    oldest = min(oldest, stamp) if oldest is not None else stamp
                    if oldest == started:
                        return oldest
            query = query.start_after(doc)
        return oldest

    def count(query):
        return int(query.count().get()[0][0].value)

    def backlog_count(query):
        if lever_enabled('batch_timeliness_leader'):
            query = query.limit(TIMELINESS_BACKLOG_COUNT_LIMIT)
        return count(query)

    # Keep the oldest prefix on every tick. Only the elected sampler supplies
    # cursors. A second bounded page probes beyond it without replacing the
    # age signal with a younger page. Snapshot cursors include the name tie
    # breaker, and still work when the boundary document has disappeared.
    next_cursors = {}
    coverage_key = (namespace, epoch, 'covered')
    covered = set(walk_cursors.get(coverage_key, ())) if walk_cursors is not None else set()

    def pages(query, field, limit, priority=None):
        ordered = query.order_by(field)
        head = list(ordered.limit(limit).stream())
        key = (namespace, epoch, field, priority)
        if len(head) < limit or walk_cursors is None:
            covered.discard(key)
            return head, len(head) == limit, None
        previous = walk_cursors.get(key)
        next_cursors[key] = head[-1]
        if previous is None:
            return head, True, None
        tail = list(ordered.start_after(previous).limit(limit).stream())
        # An advancing full page still leaves unseen rows. A short page
        # completes this stream for the current round, even if it starts
        # another pass while a different stream is still catching up.
        if len(tail) == limit:
            next_cursors[key] = tail[-1]
        else:
            covered.add(key)
        stalled = bool(tail and tail[-1].id == previous.id)
        seen = {row.id for row in head}
        rows = head + [row for row in tail if row.id not in seen]

        # Recheck two late candidates outside the always-read head. If the
        # oldest clears, a second breach must survive the alert pending window.
        # Snapshot bounds include the document name and retain all filters.
        pin = (*key, 'oldest')
        current = {row.id for row in rows}
        for candidate in walk_cursors.get(pin, ()):
            if candidate.id not in current:
                rows.extend(ordered.start_at(candidate).end_at(candidate).limit(1).stream())
        return rows, stalled or key not in covered, (pin, seen)

    def minimum(admitted, pin):
        if not admitted:
            return None
        if pin is not None:
            key, head_ids = pin
            outside = [(stamp, row) for stamp, row in admitted if row.id not in head_ids]
            next_cursors[key] = tuple(row for _, row in sorted(outside, key=lambda pair: pair[0])[:2])
        return min(stamp for stamp, _ in admitted)

    def walk(query, field, priority=None):
        rows, blind, pin = pages(query, field, TIMELINESS_HOLD_SCAN_LIMIT, priority)
        admitted = [
            (job['enqueued_at'], row)
            for row in rows
            for job in [row.to_dict()]
            if job['enqueued_at'] >= epoch and not is_timeliness_hold(job, now)
        ]
        return minimum(admitted, pin), blind and (not admitted or field != 'enqueued_at')

    def committed_walk(query):
        rows, blind, pin = pages(
            query.where('committed_at', '>=', epoch), 'committed_at', TIMELINESS_PROJECTION_SCAN_LIMIT
        )
        by_id = {row.id: row for row in rows}
        refs = [jobs.document(row_id) for row_id in by_id]
        admitted = [
            (started, by_id[snapshot.id])
            for snapshot in (client.get_all(refs, field_paths=['enqueued_at']) if refs else [])
            for started in [(snapshot.to_dict() or {}).get('enqueued_at')]
            if isinstance(started, (int, float)) and started >= epoch
        ]
        return minimum(admitted, pin), blind

    walks = [
        walk(
            jobs.where('state', 'in', list(TIMELINESS_ACTIVE_STATES)).where('enqueued_at', '>=', epoch), 'enqueued_at'
        ),
        walk(
            jobs.where('state', '==', 'vendor_held').where('enqueued_at', '>=', epoch),
            'enqueued_at',
            'vendor',
        ),
    ]
    for priority in (0, 1, 2):
        ready = (
            jobs.where('priority', '==', priority)
            .where('state', '==', 'ready')
            .where('merge_pending', '==', True)
            .where('compute_decision.outcome', 'in', ['unattempted', 'allowed'])
            .where('available_at', '>=', epoch)
        )
        walks.append(walk(ready, 'available_at', priority))
        walks.append(
            walk(
                jobs.where('priority', '==', priority).where('retry_started_at', '>=', epoch),
                'retry_started_at',
                priority,
            )
        )
    projection = results.where('projection_state', 'in', list(PROJECTION_DISCOVERY_STATES))
    projected, projection_truncated = committed_walk(projection)
    quarantined = jobs.where('state', '==', 'quarantined')
    legs = {
        'quarantined': (quarantined, 'enqueued_at'),
        # A quarantined projection receipt holds its committed job in the same transaction: the text never
        # reached the conversation.
        'assignment_held': (
            jobs.where('state', '==', 'committed').where('recovery_state', '==', 'held'),
            'enqueued_at',
        ),
        'projection': (projection, 'committed_at'),
        # Ready receipts already in the conversation plus assignment holds; only the ledger waits. Visible only.
        'quarantine_held_rows': (results.where('projection_state', '==', 'quarantine_held'), 'committed_at'),
        'held_expired_rows': (
            results.where('projection_state', '==', 'quarantine_held').where(
                'held_expired_reason', '==', 'held_expired'
            ),
            'committed_at',
        ),
        # A subset of quarantined, matching is_terminal_empty. Visible only.
        'terminal_empty': (
            quarantined.where('recovery_state', '==', 'failed_held')
            .where('recovery.failure.reason', '==', 'empty_asr')
            .where('measured_held_vad_speech_seconds', '==', 0),
            'enqueued_at',
        ),
    }
    over_sla = {
        leg: count(query.where(field, '>=', epoch).where(field, '<', due)) if due > epoch else 0
        for leg, (query, field) in legs.items()
    }
    if terminal_empty_processed:
        over_sla['quarantined'] -= over_sla['terminal_empty']
        docs = [
            doc.to_dict()
            for doc in quarantined.where('enqueued_at', '>=', epoch)
            .order_by('enqueued_at')
            .limit(TIMELINESS_HOLD_SCAN_LIMIT)
            .stream()
        ]
        kept = [job['enqueued_at'] for job in docs if not is_terminal_empty(job)]
        # Past a full page of exempt rows the exact count still names a breach, and the last row bounds its age.
        quarantined_oldest = kept[0] if kept else docs[-1]['enqueued_at'] if over_sla['quarantined'] and docs else None
    else:
        quarantined_oldest = first(quarantined.where('enqueued_at', '>=', epoch), 'enqueued_at')
    staged_queries = (
        *(
            (
                f'{state}_held',
                jobs.where('state', '==', state)
                .where('recovery_state', 'in', ['held', 'failed_held'])
                .where(INPUT_AGE_DELETED_FIELD, '==', True),
            )
            for state in ('quarantined', 'committed')
        ),
        ('allowance_held', jobs.where('state', '==', 'allowance_held').where(INPUT_AGE_DELETED_FIELD, '==', True)),
        (
            'allowance_retry',
            jobs.where('state', '==', 'retry')
            .where('compute_decision.outcome', '==', 'held')
            .where('compute_decision.reason', '==', 'allowance_exhausted')
            .where(INPUT_AGE_DELETED_FIELD, '==', True),
        ),
    )
    staged = []
    staged_stream_missing = False
    for stream, query in staged_queries:
        try:
            staged.append(
                first_valid_clock(
                    query,
                    'enqueued_at',
                    lambda job: held_input_leg(job) is not None
                    and age_deleted(job)
                    and staged_enqueue(job) is not None,
                    clock=staged_enqueue,
                )
            )
        except FailedPrecondition as error:
            # An unbuilt staged-input index must not stale every other series.
            # Its age is then incomplete, so mark staged_input truncated.
            if not _index_not_ready(error):
                raise
            staged_stream_missing = True
            logger.warning(
                'event=batch_timeliness_sample action=query outcome=degraded stream=%s reason=index_not_ready',
                stream,
            )
            record_fallback(
                component='firestore_read',
                from_mode='batch_timeliness_staged_allowance',
                to_mode='none',
                reason='unavailable',
                outcome='degraded',
                log=logger,
            )
    sample: dict[str, Any] = {
        # Bounded-prefix observations, not a distinct-row fleet census.
        'staged_input_clock_invalid': len(invalid_staged_clocks),
        # Alert-only stock ages: no epoch or rolling-cohort lower bound. Indexed oldest-first
        # reads stay exact even when the stock is larger than a scan page; held legs skip invalid clocks.
        'drain_oldest': first(projection, 'committed_at'),
        'held_oldest': {
            # Current restage time when stamped; admission proxy for legacy objects. Never GCS metadata.
            'staged_input': min((stamp for stamp in staged if stamp is not None), default=None),
            'quarantine_held': first_valid_clock(legs['quarantine_held_rows'][0], 'committed_at'),
            'held_expired': first_valid_clock(legs['held_expired_rows'][0], 'committed_at'),
            'assignment_held': first_valid_clock(legs['assignment_held'][0], 'enqueued_at'),
            'record_pending': first_valid_clock(jobs.where('state', '==', 'record_pending'), 'enqueued_at'),
        },
        'new_oldest': {
            'uncommitted': min((started for started, _ in walks if started is not None), default=None),
            'quarantined': quarantined_oldest,
            'assignment_held': first(legs['assignment_held'][0].where('enqueued_at', '>=', epoch), 'enqueued_at'),
            'projection': projected,
            'held_expired_rows': first(legs['held_expired_rows'][0].where('committed_at', '>=', epoch), 'committed_at'),
            'quarantine_held_rows': first(
                legs['quarantine_held_rows'][0].where('committed_at', '>=', epoch), 'committed_at'
            ),
        },
        'new_over_sla': over_sla,
        'backlog': {
            'uncommitted_incl_holds': backlog_count(
                jobs.where('state', 'in', list(TIMELINESS_UNCOMMITTED_STATES)).where('enqueued_at', '<', epoch)
            ),
            **{leg: backlog_count(query.where(field, '<', epoch)) for leg, (query, field) in legs.items()},
        },
        'truncated': {
            'uncommitted': any(truncated for _, truncated in walks),
            'projection': projection_truncated,
            'staged_input': bool(unclocked_staged_inputs) or staged_stream_missing,
        },
    }
    if walk_cursors is not None:
        # Grafana takes the maximum across legs. Reset the round once every
        # bounded walk has established coverage, without requiring simultaneous
        # wraps. Keep advancing all cursors and checking pinned rows throughout.
        if projection_truncated or sample['truncated']['uncommitted']:
            next_cursors[coverage_key] = covered
        # Commit all boundaries together only after every required query succeeded.
        walk_cursors.clear()
        walk_cursors.update(next_cursors)
    return sample


def timeliness_all_time_counts(client: Any, namespace: str) -> dict[str, int]:
    """Exact all-time counts for the companion legs, with no epoch filter and no document walk.

    Diagnostic only. Run by the metrics caller after the epoch gauges publish, never on scrape and
    never inside ``timeliness_sample``. Each leg fails alone: a failed COUNT logs and is omitted, so
    the caller clears that series rather than exporting a fake zero.
    """
    jobs = client.collection(f'{namespace}_jobs')
    results = client.collection(f'{namespace}_results')
    legs = {
        'quarantine_held_rows': results.where('projection_state', '==', 'quarantine_held'),
        'assignment_held': jobs.where('state', '==', 'committed').where('recovery_state', '==', 'held'),
        'projection': results.where('projection_state', 'in', list(PROJECTION_DISCOVERY_STATES)),
    }
    counts: dict[str, int] = {}
    for leg, query in legs.items():
        try:
            counts[leg] = int(query.count().get()[0][0].value)
        except Exception as error:
            logger.warning(
                'event=batch_timeliness_all_time_sample outcome=unavailable leg=%s exception_type=%s',
                leg,
                type(error).__name__,
            )
    return counts


def reseed_hinted_activation(client: Any, namespace: str, key: str, priority: int) -> bool:
    """Lift a just-activated shard to the frontier as of now, if no pull has reached it yet.

    Admission seeded the shard from a frontier read outside its transaction (lever
    admission_frontier_hint); pulls that committed meanwhile were unseen. This re-reads the
    frontier after that commit, again without a transaction, and lifts only while the
    activation marker is still set, in a transaction on this shard's own control doc. A pull
    that got there first consumed the marker, so waiting is never charged to the joiner.
    """
    service_key, marker = f'p{priority}_service', f'p{priority}_frontier_hint'
    # Runs before the upload is acknowledged: one attempt, short RPC deadlines, no retries.
    budget = status_read_budget.get()

    def timeout():
        return budget.timeout(RESEED_RPC_TIMEOUT_SECONDS) if budget is not None else RESEED_RPC_TIMEOUT_SECONDS

    frontier = service_frontier(client, namespace, priority, timeout=timeout())
    reference = client.collection(f'{namespace}_control').document(key)

    def lift(transaction):
        snapshot = reference.get(transaction=transaction, timeout=timeout(), retry=None)
        control = (snapshot.to_dict() or {}) if snapshot.exists else {}
        if not control.get(marker):
            return False
        transaction.update(
            reference, {service_key: max(control.get(service_key, 0.0), frontier), marker: firestore.DELETE_FIELD}
        )
        return True

    if budget is not None:
        return batch_pipeline_reads.BudgetedSnapshot(client, max_attempts=1).run_status(lift, budget)
    return firestore.transactional(lift)(client.transaction(max_attempts=1))


RESEED_RPC_TIMEOUT_SECONDS = 1.5


def service_frontier(
    client: Any, namespace: str, priority: int, *, transaction: Any = None, timeout: float | None = None
) -> float:
    if priority not in (0, 1, 2, 3):
        raise ValueError('bounded priority required')
    name = f'p{priority}_service'
    bounded = {'timeout': timeout, 'retry': None} if timeout is not None else {}
    docs = list(
        client.collection(f'{namespace}_control')
        .order_by(name, direction=firestore.Query.DESCENDING)
        .limit(1)
        .stream(transaction=transaction, **bounded)
    )
    return docs[0].to_dict()[name] if docs else 0.0
