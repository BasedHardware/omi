"""Resumable, bounded erasure of one tombstoned conversation's batch-pipeline rows.

``purge_batch_owner`` is one uninterrupted pass: it links artifacts and intakes
to the conversation through segment ids it holds in memory, after it has
already erased the jobs/results that carry that link. Interrupt it (a legal
hold, a deadline, a crash) between the two and a rerun can no longer find
those dependents. This pass keeps every dependent reachable:

1. ``discover``  read-only: every matching job/result segment id is persisted
   (content-free) through the run's progress before anything is erased;
2. ``dependents`` artifacts, projections, intakes and shadow jobs that match
   the conversation or a persisted segment are erased;
3. ``parked``    owner-id fallback artifacts, matched the same way;
4. ``segments``  each persisted segment's job/result, the conversation binding,
   is erased last and its record removed only after;
5. ``shadow``    the retained jobstore copy purge, independently of writer mode.

Every destructive step runs in a short unit (``UNIT_MAX_ROWS`` rows or
``UNIT_BUDGET_SECONDS``) inside ``progress.unit()``, which owns the account
gate and re-validates run ownership. The scan position is checkpointed after
each page, so a run can hand off before its task deadline and resume past a
long unmatched prefix.
"""

from __future__ import annotations

import time
from functools import lru_cache
from typing import Any, Callable, ContextManager, Iterable, Mapping, Protocol

from google.cloud import firestore

from utils.conversations import deletion_batch_purge_budget as purge_budget
from database import rpc_deadline
from database.privacy_check_metrics import POST_WINDOW_OPERATIONS
from database._client import get_data_plane_firestore_client
from database import batch_pipeline_privacy_queries as queries
from database import record_wal_capacity
from utils.batch_pipeline.record_wal_erasure import conversation_objects
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_purge import NAMESPACES
from database.batch_pipeline_purge import delete_job as _delete_job
from database.batch_pipeline_purge import erase_artifact as _erase_artifact
from database.batch_pipeline_purge import erase_result as _erase_result
from database.batch_pipeline_purge import row_belongs as _belongs
from database.batch_pipeline_purge import row_references as _references
from database.batch_pipeline_shadow_hook import mirror_refresh, purge_owner as purge_jobstore_owner
from database.batch_pipeline_shadow_hook import purge_owner_page
from database.legal_holds import settles_unknown_erasure

PHASES = ('discover', 'dependents', 'parked', 'segments', 'shadow')
DISCOVER_TABLES = ('jobs', 'results')
DEPENDENT_TABLES = (
    'artifacts',
    'projections',
    'intakes',
    'shadow_jobs',
    'coalesce_groups',
    'coalesce_sources',
    'coalesce_heads',
    # Appended last: a resumed checkpoint names tables by index, so earlier positions never move.
    'language_decisions',
)
# A unit stops starting rows at either bound; each row is a few bounded RPCs.
UNIT_MAX_ROWS = 10
UNIT_BUDGET_SECONDS = 1.5
SEGMENT_PAGE = 20
# Storage RPCs inside a unit are bounded so one hung call cannot pin the account gate.
OBJECT_DELETE_TIMEOUT_SECONDS = 5.0


class PurgeIntentMissing(RuntimeError):
    """Deletion intent vanished before traversal; no destructive work is authorized."""


class ArtifactUploadPending(Exception):
    """The current page still owns an upload erasure receipt."""


class PurgeCheckpointed(Exception):
    """The run budget ran out at a checkpoint; the next run resumes from it."""


class MemberProgress(Protocol):
    position: dict[str, Any]

    def checkpoint(
        self, position: dict[str, Any], *, add_segments: tuple[str, Iterable[str]] | None = None
    ) -> None:
        """Persist position (and newly found segments) under run ownership."""
        ...


class Progress(MemberProgress, Protocol):
    def checkpoint(
        self, position: dict[str, Any], *, add_segments: tuple[str, Iterable[str]] | None = None, fence=None
    ) -> None:
        """Persist progress with an optional destructive-unit fence."""
        ...

    def segments(self, namespace: str) -> set[str]:
        """Every persisted segment id for ``namespace``."""
        ...

    def matches_segment(self, namespace: str, segment_ids: Iterable[str]) -> bool:
        """Whether any named segment belongs to the durable journal."""
        ...

    def pending_segments(self, namespace: str, limit: int) -> list[str]:
        """Persisted segment ids not yet erased."""
        ...

    def segments_done(self, namespace: str, segment_ids: Iterable[str]) -> None:
        """Remove erased segment records under run ownership."""
        ...

    def unit(self) -> ContextManager[Any]:
        """One destructive unit: account gate + ownership check; yields its ``UnitAuthority``."""
        ...

    def settle_stuck(self, resolve: Callable[[str], bool]) -> None:
        """Settle a gate left held by an unknown remote outcome before taking a new one."""
        ...

    def expired(self) -> bool:
        """Whether this run must hand off at the next checkpoint."""
        ...


def purge_cursor(client: Any, namespace: str, table: str, after: str | None) -> Any:
    # Name-ordered cursor that stays valid after the row it names was erased.
    if not after:
        return None
    return firestore.DocumentSnapshot(
        client.collection(f'{namespace}_{table}').document(after), {}, True, None, None, None
    )


def _ensure_budget(progress: Progress) -> None:
    """No unit or read batch starts past the run budget; resume replays from the last checkpoint."""
    if progress.expired():
        raise PurgeCheckpointed()


def _in_transaction(client: Any, body: Callable[[Any], Any]) -> Any:
    @firestore.transactional
    def run(transaction):
        return body(transaction)

    return run(client.transaction())


def _fenced_delete(client: Any, reference: Any, fence: Callable[[Any], None]) -> None:
    def body(transaction):
        fence(transaction)  # the erasing transaction itself re-proves authority
        transaction.delete(reference)

    _in_transaction(client, body)


def _in_units(
    progress: Progress,
    rows: list[Any],
    erase: Callable[[Any, Any], None],
    clock: Callable[[], float],
    settle: Callable[[], None],
) -> int:
    pending = list(rows)
    budget = purge_budget.current()
    erased = 0
    while pending:
        _ensure_budget(progress)
        settle()
        with progress.unit() as authority:
            started = clock()
            done = 0
            while (
                pending
                and done < UNIT_MAX_ROWS
                and (done == 0 or (clock() - started < UNIT_BUDGET_SECONDS and not progress.expired()))
            ):
                if budget is not None and budget.reads < 64:
                    raise purge_budget.WorkLimit()
                erase(pending.pop(0), authority)
                done += 1
            erased += done
    return erased


def purge_conversation(
    uid: str,
    conversation_id: str,
    progress: Progress,
    *,
    firestore_client: Any = None,
    delete_uri: Callable[[str, str], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    post_window: bool = False,
) -> int:
    """Erase one conversation using the same traversal as a sealed owner group."""
    return purge_conversations(
        uid,
        {conversation_id: progress},
        progress,
        firestore_client=firestore_client,
        delete_uri=delete_uri,
        clock=clock,
        post_window=post_window,
    )


def purge_conversations(
    uid: str,
    members: Mapping[str, MemberProgress],
    progress: Progress,
    *,
    firestore_client: Any = None,
    delete_uri: Callable[[str, str], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
    check_tombstones: bool = True,
    post_window: bool = False,
) -> int:
    """One owner traversal for sealed, independently authorized members.

    Each member keeps its own durable segment journal. Associations are saved
    before the shared cursor, and every dependent/parked page finishes for the
    entire group before any binding is removed. The single-member path retains
    its atomic association+cursor checkpoint. A coalesced caller may skip the
    precheck only after transactionally checking every member tombstone.
    """
    client = firestore_client if firestore_client is not None else get_data_plane_firestore_client()
    rpc_deadline.bind_firestore_client(client)  # erasures inside units honour the unit deadline
    for conversation_id in members if check_tombstones else ():
        tombstone = (
            client.collection('users').document(uid).collection('deleted_conversations').document(conversation_id)
        )
        if not tombstone.get().exists:
            raise PurgeIntentMissing('conversation deletion intent required before batch purge')
    default_storage_cleanup = delete_uri is None
    if delete_uri is None:
        from utils.batch_pipeline.retention import delete_batch_object
        from utils.other.local_storage import create_storage_client

        # One client per run, built outside any unit when possible; its session honours the unit deadline.
        storage: list[Any] = []
        try:
            storage.append(rpc_deadline.bind_storage_client(create_storage_client()))
        except Exception:  # noqa: BLE001 - e.g. no storage configured here; build on first use
            pass

        def bounded_delete(owner: str, uri: str) -> None:
            if not storage:
                storage.append(rpc_deadline.bind_storage_client(create_storage_client()))
            delete_batch_object(owner, uri, timeout=OBJECT_DELETE_TIMEOUT_SECONDS, storage_client=storage[0])

        delete_uri = bounded_delete

    def belongs(data: dict[str, Any]) -> bool:
        return any(_belongs(data, conversation_id) for conversation_id in members)

    key = privacy_owner_key(uid)
    start = dict(progress.position or {})
    start_ns = int(start.get('ns') or 0)
    erased = 0
    budget = purge_budget.current()
    deferred_position: dict[str, Any] | None = None
    deferred_pages = 0

    def count_firestore(count: int) -> int:
        if post_window:
            POST_WINDOW_OPERATIONS.labels('conversation_deleted', 'firestore').inc(count)
        return count

    def mark(position: dict[str, Any], *, defer: bool = False, **kwargs: Any) -> None:
        nonlocal deferred_position, deferred_pages
        if defer and budget is not None:
            deferred_position = position
            deferred_pages += 1
            if deferred_pages < 4 and not progress.expired():
                return
        deferred_position, deferred_pages = None, 0
        progress.checkpoint(position, **kwargs)
        if progress.expired():
            raise PurgeCheckpointed()

    @lru_cache(maxsize=512)
    def single_segment_match(namespace: str, identifier: str) -> bool:
        return progress.matches_segment(namespace, (identifier,))

    def segment_match(namespace: str, identifiers: Iterable[str], segments: set[str]) -> bool:
        if budget is None:
            return not segments.isdisjoint(identifiers)
        identifiers = tuple(identifiers)
        if len(identifiers) == 1:
            return single_segment_match(namespace, identifiers[0])
        return bool(identifiers) and progress.matches_segment(namespace, identifiers)

    def remote_delete(authority: Any) -> Callable[[str, str], None]:
        # Every object delete holds the gate until its outcome is known (UnitAuthority.remote).
        def delete(owner: str, uri: str) -> None:
            authority.remote(lambda: delete_uri(owner, uri), target=uri)
            if post_window:
                POST_WINDOW_OPERATIONS.labels('conversation_deleted', 'object_storage').inc()

        return delete

    def resolve(target: str) -> bool:
        # Settles a stuck gate only on proof the targeted generation is gone (never on a 503).
        return settles_unknown_erasure(lambda: delete_uri(uid, target))

    def settle() -> None:
        progress.settle_stuck(resolve)

    def erase_dependent(namespace: str, table: str) -> Callable[[Any, Any], None]:
        def erase(item: Any, authority: Any) -> None:
            snapshot, data = item
            if table == 'artifacts':
                pending = _erase_artifact(
                    uid, namespace, snapshot, data, remote_delete(authority), fence=authority.fence, client=client
                )
                if pending:
                    # Replay this page after the upload deadline, before unlinking segments.
                    raise ArtifactUploadPending()
                return
            if table == 'coalesce_groups':
                from database.batch_pipeline_coalescing import purge_group

                purge_group(client, namespace, snapshot.id, uid, fence=authority.fence)
                return
            for uri in _references(data):
                remote_delete(authority)(uid, uri)
            if table == 'intakes' and data.get('kind') in {'record_wal_file', 'record_wal_reservation'}:
                record_wal_capacity.erase_file(client, snapshot.reference, uid, fence=authority.fence)
            else:
                _fenced_delete(client, snapshot.reference, authority.fence)
            mirror_refresh(namespace, [(table, snapshot.id)])

        return erase

    try:
        # Re-list before metadata on every run, including a checkpoint from an old
        # reader already past the last namespace. Deleted generations are their
        # own cursor: a crash/budget handoff resumes with the remaining first page.
        if default_storage_cleanup:
            for conversation_id in members:
                while True:
                    _ensure_budget(progress)
                    originals = conversation_objects(uid, conversation_id, limit=UNIT_MAX_ROWS)
                    if not originals:
                        break
                    _in_units(
                        progress, originals, lambda uri, authority: remote_delete(authority)(uid, uri), clock, settle
                    )
                    if budget is not None or len(members) > 1:
                        # Deleted object generations are the WAL cursor. Persist a
                        # handoff point even before the first metadata page.
                        mark(dict(progress.position))
        for ns_index in range(start_ns, len(NAMESPACES)):
            namespace = NAMESPACES[ns_index]
            resuming = ns_index == start_ns and start.get('phase') in PHASES
            first_phase = PHASES.index(start['phase']) if resuming else 0
            for phase_index in range(first_phase, len(PHASES)):
                phase = PHASES[phase_index]
                here = resuming and phase_index == first_phase
                first_table = int(start.get('table') or 0) if here else 0
                after = start.get('after') if here else None
                if phase in ('discover', 'dependents'):
                    tables = DISCOVER_TABLES if phase == 'discover' else DEPENDENT_TABLES
                    segments = progress.segments(namespace) if phase == 'dependents' and budget is None else set()
                    for table_index in range(first_table, len(tables)):
                        table = tables[table_index]
                        cursor = after if table_index == first_table else None
                        while True:
                            _ensure_budget(progress)
                            rows = queries.owner_documents(
                                client, namespace, table, key, after=purge_cursor(client, namespace, table, cursor)
                            )
                            if not rows:
                                break
                            cursor = rows[-1].id
                            position = {'ns': ns_index, 'phase': phase, 'table': table_index, 'after': cursor}
                            if phase == 'discover':
                                found: dict[str, list[str]] = {cid: [] for cid in members}
                                for snapshot in rows:
                                    data = snapshot.to_dict() or {}
                                    result = {}
                                    if table == 'jobs':
                                        # Unsaved page: an expiry here replays it from the previous cursor.
                                        _ensure_budget(progress)
                                        result_ref = client.collection(f'{namespace}_results').document(snapshot.id)
                                        result = result_ref.get().to_dict() or {}
                                    projection = result.get('projection') or data.get('projection')
                                    for cid in members:
                                        if _belongs({**data, 'projection': projection}, cid):
                                            found[cid].append(snapshot.id)
                                if len(members) == 1 and next(iter(members.values())) is progress:
                                    mark(position, add_segments=(namespace, next(iter(found.values()))))
                                else:
                                    # Fan-out can span transactions. Cursor commits LAST; replay is idempotent.
                                    for cid, segment_ids in found.items():
                                        if segment_ids:
                                            _ensure_budget(progress)
                                            member = members[cid]
                                            member.checkpoint(member.position, add_segments=(namespace, segment_ids))
                                    mark(position, defer=True)
                                continue
                            matches = []
                            for snapshot in rows:
                                data = snapshot.to_dict() or {}
                                if (
                                    belongs(data)
                                    or (
                                        table in {'artifacts', 'projections'}
                                        and data.get('segment_id')
                                        and segment_match(namespace, (data['segment_id'],), segments)
                                    )
                                    or (
                                        table == 'intakes'
                                        and segment_match(namespace, data.get('segment_ids') or [], segments)
                                    )
                                ):
                                    matches.append((snapshot, data))
                            erased += count_firestore(
                                _in_units(progress, matches, erase_dependent(namespace, table), clock, settle)
                            )
                            mark(position, defer=True)
                        mark({'ns': ns_index, 'phase': phase, 'table': table_index + 1, 'after': None})
                elif phase == 'parked':
                    segments = progress.segments(namespace) if budget is None else set()
                    cursor = after
                    while True:
                        _ensure_budget(progress)
                        rows = queries.artifacts_by_owner_id(
                            client, namespace, uid, after=purge_cursor(client, namespace, 'artifacts', cursor)
                        )
                        if not rows:
                            break
                        cursor = rows[-1].id
                        matches = []
                        for snapshot in rows:
                            data = snapshot.to_dict() or {}
                            if data.get('owner_key') == key and not data.get('erasure_requested'):
                                continue  # Already handled in ``dependents``.
                            if belongs(data) or (
                                data.get('segment_id') and segment_match(namespace, (data['segment_id'],), segments)
                            ):
                                matches.append((snapshot, data))
                        erased += count_firestore(
                            _in_units(progress, matches, erase_dependent(namespace, 'artifacts'), clock, settle)
                        )
                        mark({'ns': ns_index, 'phase': phase, 'table': 0, 'after': cursor}, defer=True)
                elif phase == 'segments':
                    while True:
                        _ensure_budget(progress)
                        pending = progress.pending_segments(namespace, SEGMENT_PAGE)
                        if not pending:
                            break
                        for chunk_start in range(0, len(pending), UNIT_MAX_ROWS):
                            chunk = pending[chunk_start : chunk_start + UNIT_MAX_ROWS]
                            bindings = []
                            for segment_id in chunk:
                                # Each read is its own batch: none starts past the budget.
                                _ensure_budget(progress)
                                job = client.collection(f'{namespace}_jobs').document(segment_id).get()
                                _ensure_budget(progress)
                                result = client.collection(f'{namespace}_results').document(segment_id).get()
                                bindings.append((segment_id, job, result))
                            done: list[str] = []

                            def erase_binding(
                                item: Any, authority: Any, namespace: str = namespace, done: list[str] = done
                            ) -> None:
                                segment_id, job, result = item
                                result_data = (result.to_dict() or {}) if result.exists else {}
                                if job.exists:
                                    for uri in _references(job.to_dict() or {}) | _references(result_data):
                                        remote_delete(authority)(uid, uri)
                                    _delete_job(client, namespace, job, retain_ordering=True, fence=authority.fence)
                                elif result_data and result_data.get('projection_state') != 'erased':
                                    for uri in _references(result_data):
                                        remote_delete(authority)(uid, uri)
                                    _erase_result(client, namespace, result, fence=authority.fence)
                                    mirror_refresh(namespace, [('results', segment_id)])
                                done.append(segment_id)

                            _ensure_budget(progress)
                            settle()
                            with progress.unit() as authority:
                                started = clock()
                                for item in bindings:
                                    if done and (clock() - started >= UNIT_BUDGET_SECONDS or progress.expired()):
                                        break
                                    erase_binding(item, authority)
                                # Records go only after their binding is gone, under the same ownership.
                                progress.segments_done(namespace, done)
                            erased += count_firestore(len(done))
                            if len(done) < len(bindings):
                                break  # Budget hit; re-read pending (the rest stays recorded).
                        mark({'ns': ns_index, 'phase': phase, 'table': 0, 'after': None})
                elif phase == 'shadow':
                    if budget is None:
                        _ensure_budget(progress)
                        settle()
                        with progress.unit():
                            reconciled = purge_jobstore_owner(namespace, uid)
                        if post_window:
                            POST_WINDOW_OPERATIONS.labels('conversation_deleted', 'postgres').inc(reconciled)
                    else:
                        from database.jobstore.dual_store import PURGE_SETTLE_S

                        pass_number = first_table
                        if pass_number not in (0, 1):
                            raise ValueError('invalid conversation purge shadow pass')
                        while True:
                            _ensure_budget(progress)
                            settle()
                            with progress.unit() as authority:
                                with rpc_deadline.rpc_deadline(rpc_deadline.now() + 4.0):
                                    configured, next_keyset, reconciled = purge_owner_page(namespace, uid, after)
                                if post_window:
                                    POST_WINDOW_OPERATIONS.labels('conversation_deleted', 'postgres').inc(reconciled)
                                if not configured and (pass_number or after is not None):
                                    raise RuntimeError('conversation purge mirror disappeared during reconciliation')
                                if next_keyset is not None:
                                    progress.checkpoint(
                                        {'ns': ns_index, 'phase': phase, 'table': pass_number, 'after': next_keyset},
                                        fence=authority.fence,
                                    )
                                elif pass_number == 1 or not configured:
                                    progress.checkpoint({'ns': ns_index + 1, 'phase': PHASES[0]}, fence=authority.fence)
                                    break
                            after = next_keyset
                            if after is None:
                                if budget.work_left <= PURGE_SETTLE_S:
                                    raise PurgeCheckpointed()
                                time.sleep(PURGE_SETTLE_S)
                                with progress.unit() as authority:
                                    progress.checkpoint(
                                        {'ns': ns_index, 'phase': phase, 'table': 1, 'after': None},
                                        fence=authority.fence,
                                    )
                                pass_number = 1
                        continue
                if phase_index + 1 < len(PHASES):
                    mark({'ns': ns_index, 'phase': PHASES[phase_index + 1]})
                else:
                    # Past the last namespace this resumes to an empty loop, i.e. complete.
                    mark({'ns': ns_index + 1, 'phase': PHASES[0]})
            start = {}
    except (PurgeCheckpointed, purge_budget.WorkLimit):
        if deferred_position is not None:
            with purge_budget.settling():
                progress.checkpoint(deferred_position)
        raise
    return erased


__all__ = ['PHASES', 'PurgeCheckpointed', 'PurgeIntentMissing', 'purge_conversation', 'purge_conversations']
