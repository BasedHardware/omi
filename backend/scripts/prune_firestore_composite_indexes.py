#!/usr/bin/env python3
"""Plan or delete unmanaged production Firestore composite indexes."""

import argparse
import hashlib
import subprocess
import sys

from scripts import reconcile_firestore_indexes as indexes

DATABASE = 'omi-uc1'
CONFIRMATION = 'APPLY_FIRESTORE_COMPOSITE_PRUNE'


def prune(
    *,
    expected_count: int,
    apply: bool,
    confirmation: str,
    expected_digest: str = '',
    runner: indexes.CommandRunner = subprocess.run,
) -> None:
    if apply and confirmation != CONFIRMATION:
        raise ValueError(f'Composite prune requires {CONFIRMATION} confirmation')
    if expected_count < 0:
        raise ValueError('Expected count must be nonnegative')

    project = indexes.PROD_MANIFEST_PROJECT
    indexes.validate_database_against_prod_manifest(project, DATABASE)
    manifest = indexes.verify_manifest_source(indexes.ROOT / 'firestore.indexes.json')
    live = indexes.list_live_indexes(project=project, database=DATABASE, runner=runner, retry_read=True)
    candidates = sorted(
        indexes.unmanaged_live_indexes(expected=indexes.expected_index_signatures(manifest), live_indexes=live),
        key=lambda index: index.resource_name,
    )
    for index in candidates:
        prefix = indexes.expected_index_resource_prefix(project=project, database=DATABASE, signature=index.signature)
        index_id = index.resource_name.removeprefix(prefix)
        if index_id == index.resource_name or not index_id or '/' in index_id:
            raise RuntimeError(f'Unexpected composite index resource: {index.resource_name}')
        print(f'PRUNE_CANDIDATE {index.resource_name} {indexes.format_signature(index.signature)}', flush=True)

    digest = hashlib.sha256(''.join(f'{index.resource_name}\n' for index in candidates).encode()).hexdigest()
    print(f'PRUNE_DIGEST {digest}', flush=True)
    if len(candidates) != expected_count:
        raise RuntimeError(f'Expected {expected_count} unmanaged composites, found {len(candidates)}. Refusing prune.')
    print(f'Composite prune target: {project}/{DATABASE}, {len(candidates)} candidate(s)', flush=True)
    if not apply:
        return
    if digest != expected_digest:
        raise RuntimeError('The live candidate digest differs from the reviewed dry run. Refusing prune.')

    for index in candidates:
        result = runner(
            [
                'gcloud',
                'firestore',
                'indexes',
                'composite',
                'delete',
                index.resource_name,
                f'--project={project}',
                f'--database={DATABASE}',
                '--quiet',
            ],
            check=False,
            timeout=60,
        )
        if result.returncode != 0:
            raise RuntimeError(f'DeleteIndex failed for {index.resource_name}. Read back live indexes before retrying.')
        # Firestore v1 DeleteIndex returns Empty. The resource ID is the receipt.
        print(f'PRUNE_DELETED {index.resource_name} operation=DeleteIndex operation_name=none', flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--expected-count', type=int, required=True)
    parser.add_argument('--expected-digest', help='PRUNE_DIGEST from the reviewed dry run (required for apply)')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--apply', action='store_true')
    parser.add_argument('--confirmation', default='')
    args = parser.parse_args()
    if args.apply and not args.expected_digest:
        parser.error('--apply requires --expected-digest from the reviewed dry run')
    try:
        prune(
            expected_count=args.expected_count,
            apply=args.apply,
            confirmation=args.confirmation,
            expected_digest=args.expected_digest or '',
        )
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
