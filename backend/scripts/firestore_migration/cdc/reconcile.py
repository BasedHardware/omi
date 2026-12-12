"""Reconcile (re-copy logged paths) and exact compare between source and target."""

from __future__ import annotations

import hashlib
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional, Sequence, TextIO

from .docio import GET_CHUNK, Copier, CopyResult, DocStore, chunks
from .paths import Database


def reconcile_paths(
    copier: Copier,
    paths: Sequence[str],
    *,
    workers: int = 16,
    chunk: int = GET_CHUNK,
    progress: Optional[Callable[[int, CopyResult], None]] = None,
) -> CopyResult:
    """Copy-latest every path. Exact for every path once the source is frozen."""
    total = CopyResult()
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for result in pool.map(copier.copy_paths, chunks(list(paths), chunk)):
            total.merge(result)
            done += result.read
            if progress is not None:
                progress(done, total)
    return total


def canonical(fields: Any, source: Optional[Database] = None, target: Optional[Database] = None) -> bytes:
    """Deterministic bytes for a ``fields`` map; equal bytes means equal values, NaN included.

    When ``source``/``target`` are given, the target's reference values are compared as
    if they named the source (the effect of ``rewrite_references``).
    """
    if fields is None:
        return b''
    from google.cloud.firestore_v1.types import document

    pb = document.Document.pb()()
    pb.fields.MergeFrom(fields)
    if source is not None and target is not None:
        from .docio import retarget_fields

        retarget_fields(pb.fields, target, source)
    return pb.SerializeToString(deterministic=True)


@dataclass
class CompareResult:
    scanned: int = 0
    equal: int = 0
    both_missing: int = 0
    missing_in_target: list[str] = field(default_factory=list)
    extra_in_target: list[str] = field(default_factory=list)
    different: list[str] = field(default_factory=list)

    @property
    def mismatches(self) -> int:
        return len(self.missing_in_target) + len(self.extra_in_target) + len(self.different)

    def merge(self, other: 'CompareResult') -> None:
        self.scanned += other.scanned
        self.equal += other.equal
        self.both_missing += other.both_missing
        self.missing_in_target += other.missing_in_target
        self.extra_in_target += other.extra_in_target
        self.different += other.different

    def report(self, out: TextIO = sys.stdout, limit: int = 20) -> None:
        print(
            f'compare: rows_scanned={self.scanned} equal={self.equal} both_missing={self.both_missing} '
            f'missing_in_target={len(self.missing_in_target)} extra_in_target={len(self.extra_in_target)} '
            f'different={len(self.different)}',
            file=out,
        )
        for label, items in (
            ('missing_in_target', self.missing_in_target),
            ('extra_in_target', self.extra_in_target),
            ('different', self.different),
        ):
            for path in items[:limit]:
                print(f'  {label}: {path}', file=out)


def compare_paths(
    store: DocStore,
    source: Database,
    target: Database,
    paths: Sequence[str],
    *,
    workers: int = 16,
    references_rewritten: bool = False,
    encode: Callable[..., bytes] = canonical,
) -> CompareResult:
    """Exact field compare of the given paths (existence plus every value)."""

    def one(chunk: Sequence[str]) -> CompareResult:
        res = CompareResult()
        src = store.get_many(source, list(chunk))
        dst = store.get_many(target, list(chunk))
        for path in chunk:
            res.scanned += 1
            a, b = src[path], dst[path]
            if not a.exists and not b.exists:
                res.both_missing += 1
            elif a.exists and not b.exists:
                res.missing_in_target.append(path)
            elif b.exists and not a.exists:
                res.extra_in_target.append(path)
            elif _same(a.fields, b.fields, source, target, references_rewritten, encode):
                res.equal += 1
            else:
                res.different.append(path)
        return res

    total = CompareResult()
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for res in pool.map(one, chunks(list(dict.fromkeys(paths)), GET_CHUNK)):
            total.merge(res)
    return total


def _same(a: Any, b: Any, source: Database, target: Database, rewritten: bool, encode: Callable[..., bytes]) -> bool:
    if rewritten:
        return encode(a) == encode(b, source, target)
    return encode(a) == encode(b)


def compare_streams(
    left: Iterable[tuple[str, Any]],
    right: Iterable[tuple[str, Any]],
    *,
    source: Optional[Database] = None,
    target: Optional[Database] = None,
    references_rewritten: bool = False,
    encode: Callable[..., bytes] = canonical,
) -> CompareResult:
    """Compare two full listings of (path, fields); finds missing and extra docs too.

    Order-independent: the left side is held as path -> SHA-256 of its canonical
    bytes (about 100 MB per million documents), so it suits dev databases and single
    collection groups, not a whole prod database.
    """
    res = CompareResult()
    digests: dict[str, bytes] = {}
    for path, fields in left:
        digests[path] = hashlib.sha256(encode(fields)).digest()
    for path, fields in right:
        res.scanned += 1
        want = digests.pop(path, None)
        if want is None:
            res.extra_in_target.append(path)
            continue
        if references_rewritten and source is not None and target is not None:
            got = hashlib.sha256(encode(fields, source, target)).digest()
        else:
            got = hashlib.sha256(encode(fields)).digest()
        if got == want:
            res.equal += 1
        else:
            res.different.append(path)
    for path in digests:
        res.scanned += 1
        res.missing_in_target.append(path)
    return res
