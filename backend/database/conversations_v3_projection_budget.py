"""Estimate projection payload sizes and partition rows into bounded Firestore commits."""

import json
import logging

from database import transcript_multipart, transcript_part_retirement
from utils.firestore_document_size import estimate_firestore_document_bytes
from utils.conversations.v3 import Conflict

logger = logging.getLogger(__name__)


def encoded_bytes(value):
    return len(json.dumps(value, default=str).encode())


def log_largest_write(staged, *, batch, batches):
    """Name the largest document the failed transaction staged: kind and estimated bytes, never ids or content."""
    sizes: list[tuple[str, int, int | None]] = [
        ('derived_row', encoded_bytes(row), None) for row in staged.get('rows') or []
    ]
    for current, update in (staged.get('recordings') or {}).values():
        merged = {**current, **update}
        sizes.append(('recording', encoded_bytes(merged), len(merged.get('claims') or [])))
    if staged.get('lease') is not None:
        sizes.append(('builder_lease', encoded_bytes({**staged['lease'][0], **staged['lease'][1]}), None))
    if not sizes:
        return
    kind, size, claims = max(sizes, key=lambda item: item[1])
    logger.warning(
        'v3 projection write too large kind=%s bytes=%d claims=%s batch=%d batches=%d staged_total_bytes=%d',
        kind,
        size,
        claims if claims is not None else '-',
        batch,
        batches,
        sum(item[1] for item in sizes),
    )


def partition_rows(
    rows,
    prepared,
    *,
    fixed,
    fixed_writes,
    max_writes,
    max_bytes,
    row_bytes,
    max_pointers,
    removals,
    settle,
    replacing_claimants,
    neighbours=None,
):
    if removals and fixed_writes + bool(rows) > max_writes:
        raise Conflict('backfill_partition_budget')
    max_rows = max(1, max_writes - fixed_writes)
    batches, current, size, pointers, writes = [], [], 0, 0, 0
    for raw, encoded in zip(rows, prepared):
        candidate = encoded.get(transcript_multipart.STAGED_FIELD)
        extra = 0 if candidate is None else len(candidate['writes'])
        if candidate is None:
            amount = encoded_bytes(encoded)
        else:
            # The staged plan never reaches Firestore. Count the actual parent
            # and children, without the replaced inline body or JSON byte escapes.
            parent = {
                **encoded,
                'transcript_segments': candidate['manifest'],
                'transcript_parts_present': True,
            }
            parent.pop(transcript_multipart.STAGED_FIELD)
            parent.pop(transcript_part_retirement.PLANNED_FIELD, None)
            amount = estimate_firestore_document_bytes(parent, None) + sum(
                estimate_firestore_document_bytes({'blob': blob}, None) for blob in candidate['writes'].values()
            )
        has_retirement = bool(encoded.get(transcript_part_retirement.PLANNED_FIELD))
        if has_retirement:
            extra += 1
            amount += transcript_part_retirement.MARKER_WRITE_BYTES
        if (candidate is not None or has_retirement) and (fixed + amount > max_bytes or 1 + extra > max_rows):
            raise Conflict('v3_multipart_budget')
        # Privacy filtering resolves each prepared pointer before the first write.
        pointer = isinstance(encoded.get('transcript_segments'), dict)
        if current and (
            size + amount > row_bytes
            or fixed + size + amount > max_bytes
            or writes + 1 + extra > max_rows
            or (pointer and pointers >= max_pointers)
        ):
            batches.append(current)
            current, size, pointers, writes = [], 0, 0, 0
        current.append((raw, encoded))
        size += amount
        pointers += pointer
        writes += 1 + extra
    if current or not batches:
        batches.append(current)
    if settle and (len(batches) != 1 or fixed_writes + len(rows) > max_writes or fixed + size > max_bytes):
        # Settling a tile and giving its claims to the replacement must be a single commit.
        raise Conflict('request_too_large')
    if replacing_claimants and len(batches) > 1:
        raise Conflict('backfill_partition_budget')
    if neighbours is not None and neighbours.all:
        if not neighbours.fit(max_writes - fixed_writes - writes, max_bytes - fixed - size) and not settle:
            # The ordinary last row or its parts filled the batch. Publish that prefix with pending still set.
            if not neighbours.fit(max_writes - fixed_writes, max_bytes - fixed):
                raise Conflict('request_too_large')
            batches.append([])
    return batches
