#!/usr/bin/env python3
"""Verify the armed SCA-3318 projection pump guard against its authoritative record (SCA-6964).

The dispatch payload only *names* the guard. The guard's armed state lives on the
target Cloud Run service as the authoritative record, in the annotation
``release.scalingforever.com/pump-guard``: a JSON document written when the guard
is armed and updated when it trips or is disarmed. Nothing in the dispatch input
can satisfy this check on its own.

The record binds the guard id, the admitted source, the resolved image digest and
the canonical revision predicate, and it carries a bounded arming window. A
missing record, a record for another service/source/image/predicate, a record
that is not ``armed``, or an expired window fails closed.

``prepare`` calls :func:`verify` on the live service document it already reads,
so a cache-only activation creates no revision unless the guard is armed. The
promotion step re-reads the same annotation and requires the same record digest,
so a guard that tripped or was replaced during the deploy stops the traffic
shift.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

SERVICE = 'backend-projection-pump'
ANNOTATION = 'release.scalingforever.com/pump-guard'
SCHEMA = 1
ARMED = 'armed'
STATES = ('armed', 'tripped', 'disarmed')
# A guard record is a bounded arming window, never an open-ended claim.
MAX_WINDOW = timedelta(hours=24)
GUARD_ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,62}')
SHA_RE = re.compile(r'[0-9a-f]{40}')
IMAGE_RE = re.compile(r'gcr\.io/based-hardware/backend@sha256:[0-9a-f]{64}')
DIGEST_RE = re.compile(r'[0-9a-f]{64}')
REVISION_RE = re.compile(r'backend-projection-pump-[a-z0-9]([a-z0-9-]*[a-z0-9])?')


class GuardRecordError(ValueError):
    """The guard record is missing, malformed, stale or not the named guard."""


@dataclass(frozen=True)
class GuardRecord:
    service: str
    guard_id: str
    state: str
    source: str
    image: str
    revision_pattern: str
    armed_at: datetime
    expires_at: datetime

    def as_json(self) -> dict[str, Any]:
        return {
            'service': self.service,
            'guard_id': self.guard_id,
            'state': self.state,
            'source': self.source,
            'image': self.image,
            'revision_pattern': self.revision_pattern,
            'armed_at': _format_time(self.armed_at),
            'expires_at': _format_time(self.expires_at),
        }


def _format_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _parse_time(value: object, *, field: str) -> datetime:
    if not isinstance(value, str):
        raise GuardRecordError(f'guard record {field} is missing')
    try:
        parsed = datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError as error:
        raise GuardRecordError(f'guard record {field} is not an RFC3339 UTC timestamp: {value!r}') from error
    return parsed.replace(tzinfo=timezone.utc)


def canonical_revision_pattern(source: str) -> str:
    """The final sidecar revision the deploy creates for this source."""
    return rf'^backend-projection-pump-{source[:7]}-[0-9]+-[0-9]+$'


def _service_name(document: Mapping[str, Any]) -> str:
    metadata = document.get('metadata')
    if not isinstance(metadata, Mapping):
        raise GuardRecordError('live service document has no metadata')
    name = metadata.get('name')
    if not isinstance(name, str) or not name:
        raise GuardRecordError('live service document has no metadata.name')
    return name


def load_record(service_document: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the guard annotation from one live service document, or fail closed."""
    service = _service_name(service_document)
    if service != SERVICE:
        raise GuardRecordError(f'guard record is read from {SERVICE}, not {service!r}')
    metadata = service_document['metadata']
    annotations = metadata.get('annotations')
    if not isinstance(annotations, Mapping):
        raise GuardRecordError(f'{service} carries no guard record annotation')
    raw = annotations.get(ANNOTATION)
    if not isinstance(raw, str) or not raw.strip():
        raise GuardRecordError(f'{service} carries no {ANNOTATION} guard record')
    try:
        record = json.loads(raw)
    except json.JSONDecodeError as error:
        raise GuardRecordError(f'{ANNOTATION} is not valid JSON: {error}') from error
    if not isinstance(record, dict):
        raise GuardRecordError(f'{ANNOTATION} is not a JSON object')
    return record


def record_sha256(record: Mapping[str, Any]) -> str:
    """Hash the full record so promotion can require the very same record."""
    return hashlib.sha256(json.dumps(record, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def parse_record(record: Mapping[str, Any], *, now: datetime) -> GuardRecord:
    """Validate the record's own shape and arming window."""
    if record.get('schema') != SCHEMA:
        raise GuardRecordError(f'guard record schema must be {SCHEMA}')
    service = record.get('service')
    if service != SERVICE:
        raise GuardRecordError(f'guard record is not bound to {SERVICE}')
    guard_id = record.get('guard_id')
    if not isinstance(guard_id, str) or not GUARD_ID_RE.fullmatch(guard_id):
        raise GuardRecordError('guard record guard_id is invalid')
    state = record.get('state')
    if state not in STATES:
        raise GuardRecordError(f'guard record state must be one of {", ".join(STATES)}')
    if state != ARMED:
        raise GuardRecordError(f'guard {guard_id!r} is {state!r}, not armed')
    source = record.get('source')
    if not isinstance(source, str) or not SHA_RE.fullmatch(source):
        raise GuardRecordError('guard record source is not a full 40-hex SHA')
    image = record.get('image')
    if not isinstance(image, str) or not IMAGE_RE.fullmatch(image):
        raise GuardRecordError('guard record image is not an immutable fat backend digest')
    pattern = record.get('revision_pattern')
    if not isinstance(pattern, str) or pattern != canonical_revision_pattern(source):
        raise GuardRecordError(
            'guard record revision_pattern is not the canonical generated candidate '
            f'{canonical_revision_pattern(source)!r}'
        )
    armed_at = _parse_time(record.get('armed_at'), field='armed_at')
    expires_at = _parse_time(record.get('expires_at'), field='expires_at')
    if expires_at <= armed_at:
        raise GuardRecordError('guard record expires_at is not after armed_at')
    if expires_at - armed_at > MAX_WINDOW:
        raise GuardRecordError(f'guard record window exceeds the {int(MAX_WINDOW.total_seconds() // 3600)}h bound')
    if now < armed_at:
        raise GuardRecordError('guard record armed_at is in the future')
    if now >= expires_at:
        raise GuardRecordError(f'guard {guard_id!r} expired at {_format_time(expires_at)}')
    return GuardRecord(service, guard_id, state, source, image, pattern, armed_at, expires_at)


def verify(
    service_document: Mapping[str, Any],
    *,
    guard_id: str,
    revision_pattern: str,
    source: str,
    image: str,
    now: datetime,
    expect_record_sha256: str | None = None,
    revision: str | None = None,
) -> str:
    """Verify the authoritative record against the dispatch binding; return its digest."""
    record = load_record(service_document)
    parsed = parse_record(record, now=now)
    if parsed.guard_id != guard_id:
        raise GuardRecordError(f'armed guard is {parsed.guard_id!r}, not the dispatched {guard_id!r}')
    if parsed.source != source:
        raise GuardRecordError('armed guard source does not match the admitted source')
    if parsed.image != image:
        raise GuardRecordError('armed guard image does not match the resolved digest')
    if parsed.revision_pattern != revision_pattern:
        raise GuardRecordError('armed guard revision predicate does not match the dispatch binding')
    if revision is not None:
        if not REVISION_RE.fullmatch(revision) or not re.fullmatch(parsed.revision_pattern, revision):
            raise GuardRecordError(f'revision {revision!r} does not satisfy the armed guard predicate')
    digest = record_sha256(record)
    if expect_record_sha256 is not None:
        if not expect_record_sha256 or not DIGEST_RE.fullmatch(expect_record_sha256):
            raise GuardRecordError('expected guard record digest is not a sha256')
        if digest != expect_record_sha256:
            raise GuardRecordError(
                'the armed guard record changed since the activation was prepared; ' 'rearm the guard and re-dispatch'
            )
    return digest


def _load(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as error:
        raise GuardRecordError(f'could not read live service {path}: {error}') from error
    if not isinstance(document, dict):
        raise GuardRecordError(f'live service {path} is not a JSON object')
    return document


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    subparsers = parser.add_subparsers(dest='command', required=True)

    verify_parser = subparsers.add_parser('verify')
    verify_parser.add_argument('--service-json', type=Path, required=True)
    verify_parser.add_argument('--guard-id', required=True)
    verify_parser.add_argument('--revision-pattern', required=True)
    verify_parser.add_argument('--source', required=True)
    verify_parser.add_argument('--image', required=True)
    verify_parser.add_argument('--revision')
    verify_parser.add_argument('--expect-record-sha256')
    verify_parser.add_argument('--now', help='RFC3339 UTC instant; defaults to the current time')
    verify_parser.add_argument('--output', type=Path)

    args = parser.parse_args(argv)
    try:
        now = _parse_time(args.now, field='--now') if args.now else datetime.now(timezone.utc)
        document = _load(args.service_json)
        digest = verify(
            document,
            guard_id=args.guard_id,
            revision_pattern=args.revision_pattern,
            source=args.source,
            image=args.image,
            now=now,
            expect_record_sha256=args.expect_record_sha256,
            revision=args.revision,
        )
        if args.output is not None:
            args.output.write_text(
                json.dumps(
                    {
                        'guard_id': args.guard_id,
                        'record_sha256': digest,
                        'service': SERVICE,
                        'state': ARMED,
                        'verified_at': _format_time(now),
                    },
                    indent=2,
                    sort_keys=True,
                )
                + '\n',
                encoding='utf-8',
            )
        print(f'{SERVICE}: guard {args.guard_id} is armed; record {digest}')
    except GuardRecordError as error:
        print(f'ERROR [{SERVICE}]: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
