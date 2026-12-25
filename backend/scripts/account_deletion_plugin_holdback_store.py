"""Operator CLI for seeding, verifying, and removing IDs in the global plugin holdback store.

Stores exact ``plugins_data`` document IDs in the server-owned Firestore collection
``account_deletion_plugin_holdbacks`` (``_manifest`` + 16 deterministic hash-prefix shards
``shard_0``..``shard_f``) on the customer data plane (``omi-uc1``).

Safety guarantees:
- Dry-run by default: ``seed`` and ``remove`` require explicit ``--apply`` to mutate Firestore.
- Never prints or logs any raw ``record_id`` or ``uid`` (aggregate counts and SHA-256 hashes only).
- Atomically writes ``_manifest`` and affected shards inside a single Firestore transaction.
- Supports Security's closed JSONL format (``{"record_id": "...", ...}``) and plain 1-ID-per-line files.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, cast

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from database.account_deletion_plugin_holdback import (  # noqa: E402
    build_global_plugin_holdback_documents,
    read_global_preserved_plugin_app_ids,
    remove_global_plugin_holdback_ids,
    validate_preserved_plugin_app_ids,
    verify_global_plugin_holdback_store,
    write_global_plugin_holdback_store,
)


def load_record_ids_file(path: Path) -> tuple[frozenset[str], str, int]:
    """Load and validate record IDs from a JSONL or newline-delimited file.

    Returns ``(unique_ids, file_sha256, raw_row_count)``. Rejects malformed lines, missing
    ``record_id`` fields in JSONL, and invalid Firestore document IDs without echoing any ID.
    """
    raw_bytes = path.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    text = raw_bytes.decode('utf-8')
    parsed_ids: list[str] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith('{'):
            try:
                obj: object = json.loads(line)
            except json.JSONDecodeError:
                raise ValueError(f'invalid JSON on line {line_no}') from None
            if not isinstance(obj, dict):
                raise ValueError(f'JSONL line {line_no} must be an object')
            obj_dict = cast(dict[str, object], obj)
            record_id = obj_dict.get('record_id')
            if not isinstance(record_id, str) or not record_id:
                raise ValueError(f'JSONL line {line_no} is missing a non-empty string record_id')
            parsed_ids.append(record_id)
        else:
            parsed_ids.append(line)
    validated = validate_preserved_plugin_app_ids(parsed_ids)
    return validated, file_sha256, len(parsed_ids)


def run_seed(
    *,
    input_path: Path,
    expected_count: int | None,
    expected_file_sha256: str | None,
    apply: bool,
    firestore_client: Any | None = None,
) -> dict[str, Any]:
    if apply:
        if expected_count is None:
            raise ValueError('--expected-count is required when --apply is set on seed')
        if expected_file_sha256 is None or not expected_file_sha256.strip():
            raise ValueError('--expected-file-sha256 is required when --apply is set on seed')
    record_ids, file_sha256, raw_rows = load_record_ids_file(input_path)
    if expected_file_sha256 is not None and file_sha256 != expected_file_sha256.strip().lower():
        raise ValueError(
            f'input file SHA-256 mismatch: expected={expected_file_sha256.strip().lower()} actual={file_sha256}'
        )
    if expected_count is not None and len(record_ids) != expected_count:
        raise ValueError(f'unique record_id count mismatch: expected={expected_count} actual={len(record_ids)}')

    manifest_doc, _shards = build_global_plugin_holdback_documents(record_ids)
    summary: dict[str, Any] = {
        'action': 'seed',
        'applied': apply,
        'file_sha256': file_sha256,
        'raw_rows': raw_rows,
        'unique_count': len(record_ids),
        'ids_sha256': str(manifest_doc['ids_sha256']),
        'shard_counts': {
            key: int(entry['count']) for key, entry in cast(dict[str, dict[str, Any]], manifest_doc['shards']).items()
        },
    }
    if apply:
        write_global_plugin_holdback_store(record_ids, firestore_client=firestore_client, allow_shrink=False)
        verified = verify_global_plugin_holdback_store(firestore_client=firestore_client)
        summary['verified_total_count'] = verified.total_count
        summary['verified_ids_sha256'] = verified.ids_sha256
    return summary


def run_remove(
    *,
    ids_path: Path,
    expected_remove_count: int | None,
    apply: bool,
    firestore_client: Any | None = None,
) -> dict[str, Any]:
    if apply and expected_remove_count is None:
        raise ValueError('--expected-remove-count is required when --apply is set on remove')
    remove_ids, file_sha256, raw_rows = load_record_ids_file(ids_path)
    if expected_remove_count is not None and len(remove_ids) != expected_remove_count:
        raise ValueError(f'remove record_id count mismatch: expected={expected_remove_count} actual={len(remove_ids)}')
    if not apply:
        current = verify_global_plugin_holdback_store(firestore_client=firestore_client)
        matched = read_global_preserved_plugin_app_ids(remove_ids, firestore_client=firestore_client)
        would_remove = len(matched)
        return {
            'action': 'remove',
            'applied': False,
            'file_sha256': file_sha256,
            'raw_rows': raw_rows,
            'requested_remove_count': len(remove_ids),
            'would_remove_count': would_remove,
            'would_not_found_count': len(remove_ids) - would_remove,
            'current_total_count': current.total_count,
            'projected_after_count': current.total_count - would_remove,
            'current_ids_sha256': current.ids_sha256,
        }
    result = remove_global_plugin_holdback_ids(remove_ids, firestore_client=firestore_client)
    verified = verify_global_plugin_holdback_store(firestore_client=firestore_client)
    return {
        'action': 'remove',
        'applied': True,
        'file_sha256': file_sha256,
        'raw_rows': raw_rows,
        'before_count': result.before_count,
        'removed_count': result.removed_count,
        'not_found_count': result.not_found_count,
        'after_count': result.after_count,
        'ids_sha256': result.ids_sha256,
        'verified_total_count': verified.total_count,
        'verified_ids_sha256': verified.ids_sha256,
    }


def run_verify(*, firestore_client: Any | None = None) -> dict[str, Any]:
    verified = verify_global_plugin_holdback_store(firestore_client=firestore_client)
    return {
        'action': 'verify',
        'verified': True,
        'total_count': verified.total_count,
        'ids_sha256': verified.ids_sha256,
        'shard_counts': verified.shard_counts,
    }


def _resolve_cli_firestore_client(
    *,
    project: str | None,
    database: str | None,
    firestore_client: Any | None,
) -> Any | None:
    if firestore_client is not None:
        return firestore_client
    if project is None and database is None:
        return None
    clean_project = (project or '').strip()
    if not clean_project:
        raise ValueError('--database requires a non-empty --project')
    from google.cloud import firestore

    clean_database = (database or '').strip()
    if not clean_database or clean_database == '(default)':
        return firestore.Client(project=clean_project)
    return firestore.Client(project=clean_project, database=clean_database)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='Manage the global account-deletion plugin holdback store.')
    target_parent = argparse.ArgumentParser(add_help=False)
    target_parent.add_argument(
        '--project',
        type=str,
        default=None,
        help='Explicit GCP project ID (default: resolved data-plane client from runtime env).',
    )
    target_parent.add_argument(
        '--database',
        type=str,
        default=None,
        help='Explicit Firestore database ID (requires --project; omit or "(default)" for default DB).',
    )

    sub = parser.add_subparsers(dest='command', required=True)

    seed_p = sub.add_parser(
        'seed',
        parents=[target_parent],
        help='Seed or add to the global holdback store from a closed IDs file (never shrinks; use remove to drop IDs).',
    )
    seed_p.add_argument('--input', required=True, type=Path, help='Closed JSONL or 1-ID-per-line file.')
    seed_p.add_argument(
        '--expected-count',
        type=int,
        default=None,
        help='Required with --apply; fail if unique ID count differs.',
    )
    seed_p.add_argument(
        '--expected-file-sha256',
        type=str,
        default=None,
        help='Required with --apply; fail if input file SHA-256 differs.',
    )
    seed_p.add_argument('--apply', action='store_true', help='Write to Firestore (default is read-only dry-run).')

    remove_p = sub.add_parser(
        'remove',
        parents=[target_parent],
        help='Remove record IDs from the global holdback store atomically.',
    )
    remove_p.add_argument('--ids-file', required=True, type=Path, help='Closed JSONL or 1-ID-per-line file to remove.')
    remove_p.add_argument(
        '--expected-remove-count',
        type=int,
        default=None,
        help='Required with --apply; fail if remove ID count differs.',
    )
    remove_p.add_argument('--apply', action='store_true', help='Write to Firestore (default is read-only dry-run).')

    sub.add_parser(
        'verify',
        parents=[target_parent],
        help='Verify manifest + all 16 shards + aggregate checksum in Firestore.',
    )
    return parser


def main(argv: Sequence[str] | None = None, *, firestore_client: Any | None = None) -> int:
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    client = _resolve_cli_firestore_client(
        project=args.project,
        database=args.database,
        firestore_client=firestore_client,
    )
    if args.command == 'seed':
        summary = run_seed(
            input_path=args.input,
            expected_count=args.expected_count,
            expected_file_sha256=args.expected_file_sha256,
            apply=bool(args.apply),
            firestore_client=client,
        )
    elif args.command == 'remove':
        summary = run_remove(
            ids_path=args.ids_file,
            expected_remove_count=args.expected_remove_count,
            apply=bool(args.apply),
            firestore_client=client,
        )
    else:
        summary = run_verify(firestore_client=client)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
