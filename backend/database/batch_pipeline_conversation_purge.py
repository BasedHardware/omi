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

With ``CONVERSATION_PURGE_ARTIFACT_UNION_SCAN_ENABLED`` (default on) the
``dependents`` artifacts pass reads ``owner_key == key OR owner_id == uid`` once,
so ``parked`` has nothing left to read. A namespace's positions carry
``union: True`` only when its whole artifacts pass ran that way; anything else
(a legacy cursor, an older binary, the switch off) runs ``parked`` in full, so
coverage is always a superset of the two separate passes.

Every destructive step runs in a short unit (``UNIT_MAX_ROWS`` rows or
``UNIT_BUDGET_SECONDS``) inside ``progress.unit()``, which owns the account
gate and re-validates run ownership. The scan position is checkpointed after
each page, so a run can hand off before its task deadline and resume past a
long unmatched prefix.
"""

from __future__ import annotations

import time
from collections.abc import Set as AbstractSet
from types import MappingProxyType
from typing import Any, Callable, ContextManager, Iterable, Mapping, Protocol

from google.cloud import firestore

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
from database.batch_pipeline_purge import INTAKE_RECORD_WAL_KINDS
from database.batch_pipeline_purge import erase_intake_segments as _erase_intake_segments
from database.batch_pipeline_purge import row_belongs as _belongs
from database.batch_pipeline_purge import row_references as _references
from database.batch_pipeline_shadow_hook import mirror_refresh, purge_owner as purge_jobstore_owner
from database.batch_shared_units import SharedUnits
from database.batch_unlabelled_originals import UnlabelledOriginals
from database.legal_holds import settles_unknown_erasure
from config.conversation_purge_switches import artifact_union_scan_enabled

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

    def checkpoint(self, position: dict[str, Any], *, add_segments: tuple[str, Iterable[str]] | None = None) -> None:
        """Persist position (and newly found segments) under run ownership."""
        ...


class Progress(MemberProgress, Protocol):
    def segments(self, namespace: str) -> set[str]:
        """Every persisted segment id for ``namespace``."""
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

    def kept(shared: SharedUnits, data: dict[str, Any], *segment_ids: str | None) -> bool:
        owners = [cid for cid in members if _belongs(data, cid)]
        if len(segment_ids) == 1 and segment_ids[0]:
            return all([shared.keep_unit(cid, data, segment_ids[0]) for cid in owners])
        return shared.keep(owners, data, *segment_ids)

    def just_read(shared: SharedUnits) -> SharedUnits:
        """What is judged right before an erase is read again. Without a raw recording there is nothing to judge."""
        return shared.again() if any(map(shared.is_recording, members)) else shared

    def stays_now(shared: SharedUnits, segment_id: str) -> bool:
        """Judge a journaled unit again. Since it was found, another recording may have come to need it."""
        fresh = just_read(shared)
        if fresh is shared:
            return False  # Purged as before.
        job, result = fresh.unit(segment_id)
        if not job and result.get('projection_state', 'erased') == 'erased':
            return False  # Its rows went in an earlier attempt.
        named = {**job, 'projection': result.get('projection') or job.get('projection')}
        owners = [cid for cid in members if _belongs(named, cid) or _belongs(dict(result), cid)]
        return all([fresh.keep_unit(cid, job, segment_id) for cid in owners])

    key = privacy_owner_key(uid)
    start = dict(progress.position or {})
    start_ns = int(start.get('ns') or 0)
    erased = 0
    union_enabled = artifact_union_scan_enabled()
    union = False

    def at(position: dict[str, Any]) -> dict[str, Any]:
        # Tag the namespace's positions once its artifacts pass ran as a union.
        return {**position, 'union': True} if union else position

    def count_firestore(count: int) -> int:
        if post_window:
            POST_WINDOW_OPERATIONS.labels('conversation_deleted', 'firestore').inc(count)
        return count

    def mark(position: dict[str, Any], **kwargs: Any) -> None:
        progress.checkpoint(position, **kwargs)
        if progress.expired():
            raise PurgeCheckpointed()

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

    def outlives(shared: SharedUnits, data: dict[str, Any], segments: AbstractSet[str]) -> bool:
        """Whether an intake stays for units of other conversations."""
        others = set(data.get('segment_ids') or []) - segments
        return bool(
            others
            and data.get('kind') not in INTAKE_RECORD_WAL_KINDS
            and (not belongs(data) or kept(shared, data, *others))
        )

    def erase_dependent(
        namespace: str,
        table: str,
        shared: SharedUnits,
        segments: set[str],
        unlabelled: UnlabelledOriginals,
        originals: Mapping[str, list[str]] = MappingProxyType({}),
    ) -> Callable[[Any, Any], None]:
        def erase(item: Any, authority: Any) -> None:
            snapshot, data = item
            found = segments & ({data.get('segment_id')} | set(data.get('segment_ids') or ()))
            for segment_id in found:
                if stays_now(shared, segment_id):
                    progress.segments_done(namespace, [segment_id])
                    segments.discard(segment_id)
            stays = table == 'intakes' and outlives(just_read(shared), data, segments)
            if not segments & found and not stays:
                # Without a journaled unit only the row's own name leads here.
                stays = not belongs(data) or (
                    table != 'intakes' and kept(just_read(shared), data, data.get('segment_id'))
                )
            if stays and originals.get(snapshot.id):
                unlabelled.staying_with(data)
            if stays and segments & found:
                # A shared capture_span intake of which only some units go: erase
                # those units from it in one fenced transaction; other conversations keep it.
                _erase_intake_segments(
                    client,
                    namespace,
                    snapshot.reference,
                    segments,
                    fence=authority.fence,
                    in_transaction=lambda body: _in_transaction(client, body),
                )
            if stays:
                return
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
            paths = originals.get(snapshot.id)
            for uri in (*(unlabelled.confirmed(data, paths) if paths else ()), *_references(data)):
                remote_delete(authority)(uid, uri)
            if table == 'intakes' and data.get('kind') in INTAKE_RECORD_WAL_KINDS:
                record_wal_capacity.erase_file(client, snapshot.reference, uid, fence=authority.fence)
            else:
                _fenced_delete(client, snapshot.reference, authority.fence)
            mirror_refresh(namespace, [(table, snapshot.id)])

        return erase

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
                _in_units(progress, originals, lambda uri, authority: remote_delete(authority)(uid, uri), clock, settle)
                if len(members) > 1:
                    # Deleted object generations are the WAL cursor. Persist a
                    # handoff point even before the first metadata page.
                    mark(dict(progress.position))
    for ns_index in range(start_ns, len(NAMESPACES)):
        namespace = NAMESPACES[ns_index]
        resuming = ns_index == start_ns and start.get('phase') in PHASES
        first_phase = PHASES.index(start['phase']) if resuming else 0
        # Whether this namespace's artifacts pass already covered owner_id rows (see module docstring).
        union = resuming and start.get('union') is True
        shared = SharedUnits(client, uid, namespace, members)
        unlabelled = UnlabelledOriginals(client, uid, NAMESPACES, shared)
        for phase_index in range(first_phase, len(PHASES)):
            phase = PHASES[phase_index]
            here = resuming and phase_index == first_phase
            first_table = int(start.get('table') or 0) if here else 0
            after = start.get('after') if here else None
            if phase in ('discover', 'dependents'):
                tables = DISCOVER_TABLES if phase == 'discover' else DEPENDENT_TABLES
                segments = progress.segments(namespace) if phase == 'dependents' else set()
                for table_index in range(first_table, len(tables)):
                    table = tables[table_index]
                    cursor = after if table_index == first_table else None
                    union_page = phase == 'dependents' and table == 'artifacts'
                    if union_page:
                        # A fresh pass takes the switch; a resumed cursor keeps the mode it was saved under.
                        union = union_enabled and (cursor is None or union)
                    while True:
                        _ensure_budget(progress)
                        page_after = purge_cursor(client, namespace, table, cursor)
                        if union_page and union:
                            rows = queries.owner_artifacts(client, namespace, key, uid, after=page_after)
                        else:
                            rows = queries.owner_documents(client, namespace, table, key, after=page_after)
                        if not rows:
                            break
                        cursor = rows[-1].id
                        position = at({'ns': ns_index, 'phase': phase, 'table': table_index, 'after': cursor})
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
                                    if _belongs({**data, 'projection': projection}, cid) and not shared.keep_unit(
                                        cid, data, snapshot.id
                                    ):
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
                                mark(position)
                            continue
                        matches = []
                        for snapshot in rows:
                            data = snapshot.to_dict() or {}
                            if (
                                (
                                    belongs(data)
                                    and (table == 'intakes' or not kept(shared, data, data.get('segment_id')))
                                )
                                or (table in {'artifacts', 'projections'} and data.get('segment_id') in segments)
                                or (table == 'intakes' and segments.intersection(data.get('segment_ids') or []))
                            ):
                                matches.append((snapshot, data))
                        unlabelled_originals: dict[str, list[str]] = {}
                        for snapshot, data in matches if table == 'intakes' else ():
                            _ensure_budget(progress)
                            if outlives(shared, data, segments):
                                unlabelled.staying_with(data)
                            else:
                                unlabelled_originals[snapshot.id] = unlabelled.going_with(data)
                        erase = erase_dependent(namespace, table, shared, segments, unlabelled, unlabelled_originals)
                        erased += count_firestore(_in_units(progress, matches, erase, clock, settle))
                        mark(position)
                    mark(at({'ns': ns_index, 'phase': phase, 'table': table_index + 1, 'after': None}))
            elif phase == 'parked':
                segments = progress.segments(namespace)
                cursor = after
                # The union artifacts pass already read every owner_id row; a rolled-back switch rereads them.
                while not (union and union_enabled):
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
                        if data.get('segment_id') in segments or (
                            belongs(data) and not kept(shared, data, data.get('segment_id'))
                        ):
                            matches.append((snapshot, data))
                    erase = erase_dependent(namespace, 'artifacts', shared, segments, unlabelled)
                    erased += count_firestore(_in_units(progress, matches, erase, clock, settle))
                    mark(at({'ns': ns_index, 'phase': phase, 'table': 0, 'after': cursor}))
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
                            if stays_now(shared, segment_id):
                                done.append(segment_id)  # Only its record goes.
                                return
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
                    mark(at({'ns': ns_index, 'phase': phase, 'table': 0, 'after': None}))
            elif phase == 'shadow':
                _ensure_budget(progress)
                settle()
                with progress.unit():
                    reconciled = purge_jobstore_owner(namespace, uid)
                if post_window:
                    POST_WINDOW_OPERATIONS.labels('conversation_deleted', 'postgres').inc(reconciled)
            if phase_index + 1 < len(PHASES):
                mark(at({'ns': ns_index, 'phase': PHASES[phase_index + 1]}))
            else:
                # Past the last namespace this resumes to an empty loop, i.e. complete.
                mark({'ns': ns_index + 1, 'phase': PHASES[0]})
        start = {}
    return erased


__all__ = ['PHASES', 'PurgeCheckpointed', 'PurgeIntentMissing', 'purge_conversation', 'purge_conversations']
