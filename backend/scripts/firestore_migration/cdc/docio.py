"""Copy-latest between two Firestore databases on raw protobuf documents.

The copy reads ``Document.fields`` from the source and writes the same protobuf
map to the target as a full-replace update (no update mask), so every value keeps
its exact type and bits: int64 stays int64, doubles keep NaN, -0.0 and infinities,
timestamps keep their nanos, bytes and map keys are untouched. Only the document
name changes (and, with ``rewrite_references``, reference values that named the
source database). ``create_time``/``update_time`` are server metadata and differ.
"""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator, Optional, Protocol, Sequence

from .paths import Database, rewrite_reference

logger = logging.getLogger(__name__)

# BatchWrite: at most 500 writes and 10 MiB per request. Stay under both.
MAX_WRITES_PER_BATCH = 500
MAX_BATCH_BYTES = 9 * 1024 * 1024
GET_CHUNK = 200

# gRPC status codes treated as transient (retried in-process, then surfaced as 503
# so Eventarc redelivers). Numbers, so this module needs no grpc import.
TRANSIENT_CODES = frozenset(
    {2, 4, 8, 10, 13, 14}
)  # UNKNOWN DEADLINE_EXCEEDED RESOURCE_EXHAUSTED ABORTED INTERNAL UNAVAILABLE


class TransientError(Exception):
    """A failure worth retrying later (the event is redelivered)."""


class PermanentError(Exception):
    """A failure that will not succeed on retry; the path stays in the log for reconcile."""


@dataclass(frozen=True)
class WriteOp:
    """One target write: ``fields`` (a protobuf map container) or a delete when None."""

    path: str
    fields: Any = None

    @property
    def is_delete(self) -> bool:
        return self.fields is None


@dataclass(frozen=True)
class SourceDoc:
    """The source state of one path: fields or None (missing), plus its update_time key."""

    path: str
    fields: Any
    update_key: Optional[tuple[int, int]]

    @property
    def exists(self) -> bool:
        return self.fields is not None


class DocStore(Protocol):
    """The two Firestore calls the copier needs. ``GapicDocStore`` is the real one."""

    def get_many(self, db: Database, paths: Sequence[str], metadata_only: bool = False) -> dict[str, SourceDoc]:
        """Strong read of ``paths``; every requested path is present in the result."""
        ...

    def write_many(self, db: Database, ops: Sequence[WriteOp]) -> list[Optional[tuple[int, str]]]:
        """Apply ``ops`` non-atomically; one (code, message) per failed op, None per success."""
        ...


@dataclass
class CopyResult:
    read: int = 0
    written: int = 0
    deleted: int = 0
    rechecked: int = 0
    failed: dict[str, str] = field(default_factory=dict)
    transient: dict[str, str] = field(default_factory=dict)

    def merge(self, other: 'CopyResult') -> None:
        self.read += other.read
        self.written += other.written
        self.deleted += other.deleted
        self.rechecked += other.rechecked
        self.failed.update(other.failed)
        self.transient.update(other.transient)


def chunks(items: Sequence[Any], size: int) -> Iterator[Sequence[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def write_batches(ops: Sequence[WriteOp], size_of: Callable[[WriteOp], int]) -> Iterator[list[WriteOp]]:
    """Split writes into BatchWrite requests under the count and byte limits."""
    batch: list[WriteOp] = []
    batch_bytes = 0
    for op in ops:
        op_bytes = size_of(op)
        if batch and (len(batch) >= MAX_WRITES_PER_BATCH or batch_bytes + op_bytes > MAX_BATCH_BYTES):
            yield batch
            batch, batch_bytes = [], 0
        batch.append(op)
        batch_bytes += op_bytes
    if batch:
        yield batch


def retarget_fields(fields: Any, source: Database, target: Database) -> int:
    """Rewrite reference values naming ``source`` to ``target`` in place; returns the count."""
    changed = 0
    stack = list(fields.values())
    while stack:
        value = stack.pop()
        kind = value.WhichOneof('value_type')
        if kind == 'reference_value':
            new = rewrite_reference(value.reference_value, source, target)
            if new != value.reference_value:
                value.reference_value = new
                changed += 1
        elif kind == 'map_value':
            stack.extend(value.map_value.fields.values())
        elif kind == 'array_value':
            stack.extend(value.array_value.values)
    return changed


class Copier:
    """Copy the latest source version of each path to the target, or delete it there."""

    def __init__(
        self,
        store: DocStore,
        source: Database,
        target: Database,
        *,
        rewrite_references: bool = False,
        verify_after_write: bool = False,
        attempts: int = 4,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if source == target:
            raise ValueError('source and target are the same database')
        self.store = store
        self.source = source
        self.target = target
        self.rewrite_references = rewrite_references
        self.verify_after_write = verify_after_write
        self.attempts = attempts
        self.sleep = sleep

    def _retry(self, call: Callable[[], Any]) -> Any:
        for attempt in range(self.attempts):
            try:
                return call()
            except TransientError:
                if attempt == self.attempts - 1:
                    raise
                self.sleep(min(4.0, 0.1 * (2**attempt)) * (0.5 + random.random()))
        raise AssertionError('unreachable')

    def copy_paths(self, paths: Iterable[str]) -> CopyResult:
        """Copy ``paths`` (deduplicated). Failures land in ``failed``/``transient``, never raise."""
        unique = list(dict.fromkeys(paths))
        result = CopyResult()
        for chunk in chunks(unique, GET_CHUNK):
            result.merge(self._copy_chunk(list(chunk)))
        return result

    def _copy_chunk(self, paths: list[str]) -> CopyResult:
        result = CopyResult()
        try:
            docs = self._retry(lambda: self.store.get_many(self.source, paths))
        except (TransientError, PermanentError) as exc:
            bucket = result.transient if isinstance(exc, TransientError) else result.failed
            for path in paths:
                bucket[path] = f'source read: {exc}'
            return result
        result.read += len(paths)
        copied = self._apply(paths, docs, result)
        if self.verify_after_write and copied:
            self._verify(copied, result)
        return result

    def _apply(self, paths: list[str], docs: dict[str, SourceDoc], result: CopyResult) -> dict[str, SourceDoc]:
        ops: list[WriteOp] = []
        for path in paths:
            doc = docs[path]
            fields = doc.fields
            if fields is not None and self.rewrite_references:
                retarget_fields(fields, self.source, self.target)
            ops.append(WriteOp(path, fields))
        pending = ops
        copied: dict[str, SourceDoc] = {}
        for attempt in range(self.attempts):
            outcomes = self._write(pending)
            retry: list[WriteOp] = []
            for op, outcome in zip(pending, outcomes):
                if outcome is None:
                    copied[op.path] = docs[op.path]
                    if op.is_delete:
                        result.deleted += 1
                    else:
                        result.written += 1
                    continue
                code, message = outcome
                if code in TRANSIENT_CODES and attempt < self.attempts - 1:
                    retry.append(op)
                elif code in TRANSIENT_CODES:
                    result.transient[op.path] = f'target write {code}: {message}'
                else:
                    result.failed[op.path] = f'target write {code}: {message}'
            if not retry:
                break
            pending = retry
            self.sleep(min(4.0, 0.1 * (2**attempt)) * (0.5 + random.random()))
        return copied

    def _write(self, ops: list[WriteOp]) -> list[Optional[tuple[int, str]]]:
        outcomes: list[Optional[tuple[int, str]]] = []
        for batch in write_batches(ops, _op_size):
            try:
                outcomes.extend(self.store.write_many(self.target, batch))
            except TransientError as exc:
                outcomes.extend((14, str(exc)) for _ in batch)
            except PermanentError as exc:
                outcomes.extend((3, str(exc)) for _ in batch)
        return outcomes

    def _verify(self, copied: dict[str, SourceDoc], result: CopyResult) -> None:
        """Close the two-worker race: re-copy any path whose source moved after our read.

        Worker A reads v1, worker B reads and writes v2, then A writes v1. A's re-read
        sees v2 != v1 and copies again. A worker whose re-read still matches wrote the
        latest version at that instant, and any later change has its own event.
        """
        for _ in range(3):
            paths = list(copied)
            try:
                now = self._retry(lambda: self.store.get_many(self.source, paths, metadata_only=True))
            except (TransientError, PermanentError) as exc:
                for path in paths:
                    result.transient[path] = f'verify read: {exc}'
                return
            moved = [p for p in paths if now[p].update_key != copied[p].update_key]
            if not moved:
                return
            result.rechecked += len(moved)
            again = self._copy_chunk_no_verify(moved, result)
            copied = again

    def _copy_chunk_no_verify(self, paths: list[str], result: CopyResult) -> dict[str, SourceDoc]:
        try:
            docs = self._retry(lambda: self.store.get_many(self.source, paths))
        except (TransientError, PermanentError) as exc:
            for path in paths:
                result.transient[path] = f'source re-read: {exc}'
            return {}
        result.read += len(paths)
        return self._apply(paths, docs, result)


def _op_size(op: WriteOp) -> int:
    base = len(op.path) + 64
    if op.fields is None:
        return base
    try:
        return base + sum(len(k) + v.ByteSize() for k, v in op.fields.items())
    except AttributeError:
        return base + 1024


def _classify(exc: BaseException) -> Exception:
    code = getattr(exc, 'grpc_status_code', None)
    numeric = getattr(code, 'value', (None,))[0] if code is not None else None
    if numeric is None:
        numeric = {
            'ServiceUnavailable': 14,
            'DeadlineExceeded': 4,
            'Aborted': 10,
            'ResourceExhausted': 8,
            'InternalServerError': 13,
            'Unknown': 2,
        }.get(type(exc).__name__)
    if numeric in TRANSIENT_CODES:
        return TransientError(f'{type(exc).__name__}: {exc}')
    return PermanentError(f'{type(exc).__name__}: {exc}')


class GapicDocStore:
    """``DocStore`` over the Firestore GAPIC client (one client serves both databases)."""

    def __init__(self, client: Any = None, timeout: float = 60.0) -> None:
        from google.cloud.firestore_v1.services.firestore import FirestoreClient
        from google.cloud.firestore_v1.types import common, document, firestore, write

        self._client = client or FirestoreClient()
        self._document = document
        self._firestore = firestore
        self._write = write
        self._common = common
        self._timeout = timeout

    def get_many(self, db: Database, paths: Sequence[str], metadata_only: bool = False) -> dict[str, SourceDoc]:
        names = {db.document_name(p): p for p in paths}
        request: dict[str, Any] = {'database': db.name, 'documents': list(names)}
        if metadata_only:
            # A mask naming a field no document has returns name + timestamps only.
            request['mask'] = {'field_paths': ['__cdc_metadata_only__']}
        out: dict[str, SourceDoc] = {}
        try:
            for response in self._client.batch_get_documents(request=request, timeout=self._timeout):
                pb = self._firestore.BatchGetDocumentsResponse.pb(response)
                kind = pb.WhichOneof('result')
                if kind == 'found':
                    found = pb.found
                    path = names[found.name]
                    key = (found.update_time.seconds, found.update_time.nanos)
                    out[path] = SourceDoc(path, found.fields, key)
                elif kind == 'missing':
                    path = names[pb.missing]
                    out[path] = SourceDoc(path, None, None)
        except Exception as exc:  # noqa: BLE001 - classified below
            raise _classify(exc) from exc
        absent = [p for p in paths if p not in out]
        if absent:
            raise TransientError(f'batch get returned no result for {len(absent)} path(s)')
        return out

    def write_many(self, db: Database, ops: Sequence[WriteOp]) -> list[Optional[tuple[int, str]]]:
        write_pb = self._write.Write.pb()
        request_pb = self._firestore.BatchWriteRequest.pb()(database=db.name)
        for op in ops:
            w = write_pb()
            if op.is_delete:
                w.delete = db.document_name(op.path)
            else:
                w.update.name = db.document_name(op.path)
                w.update.fields.MergeFrom(op.fields)
            request_pb.writes.append(w)
        request = self._firestore.BatchWriteRequest.wrap(request_pb)
        try:
            response = self._client.batch_write(request=request, timeout=self._timeout)
        except Exception as exc:  # noqa: BLE001 - classified below
            raise _classify(exc) from exc
        statuses = self._firestore.BatchWriteResponse.pb(response).status
        outcomes: list[Optional[tuple[int, str]]] = []
        for index in range(len(ops)):
            status = statuses[index] if index < len(statuses) else None
            if status is None:
                outcomes.append((2, 'no status returned'))
            elif status.code == 0:
                outcomes.append(None)
            else:
                outcomes.append((status.code, status.message))
        return outcomes

    def list_group(self, db: Database, collection_id: str, page_size: int = 500) -> Iterator[tuple[str, Any]]:
        """Every document in a collection group, ordered by name: (relative path, fields)."""
        query = self._firestore.RunQueryRequest.pb()()
        query.parent = db.documents_root
        sq = query.structured_query
        selector = sq.from_.add()
        selector.collection_id = collection_id
        selector.all_descendants = True
        order = sq.order_by.add()
        order.field.field_path = '__name__'
        order.direction = 1  # ASCENDING
        sq.limit.value = page_size
        last: Optional[str] = None
        while True:
            sq.ClearField('start_at')
            if last is not None:
                sq.start_at.before = False
                sq.start_at.values.add().reference_value = last
            got = 0
            request = self._firestore.RunQueryRequest.wrap(query)
            try:
                stream = self._client.run_query(request=request, timeout=self._timeout)
                for response in stream:
                    pb = self._firestore.RunQueryResponse.pb(response)
                    if not pb.HasField('document'):
                        continue
                    got += 1
                    last = pb.document.name
                    yield db.relative_path(pb.document.name), pb.document.fields
            except Exception as exc:  # noqa: BLE001
                raise _classify(exc) from exc
            if got < page_size:
                return

    def put_raw(self, db: Database, path: str, fields: Any) -> None:
        outcome = self.write_many(db, [WriteOp(path, fields)])[0]
        if outcome is not None:
            raise PermanentError(f'write {path}: {outcome}')
