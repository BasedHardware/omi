#!/usr/bin/env python3
"""Detect or explicitly apply generated Firestore single-field index exemptions."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = ROOT / 'backend'
sys.path.insert(0, str(BACKEND_ROOT))

from scripts import firestore_field_indexes as field_indexes  # noqa: E402
from scripts.reconcile_firestore_indexes import (  # noqa: E402
    DEFAULT_DATABASE,
    validate_database_against_prod_manifest,
    verify_manifest_source,
)

APPLY_CONFIRMATION = 'APPLY_FIRESTORE_FIELD_EXEMPTIONS'
CommandRunner = Callable[..., Any]


@dataclass(frozen=True, order=True)
class FieldExemption:
    collection_group: str
    field_path: str


def expected_field_exemptions(manifest: Mapping[str, Any]) -> tuple[FieldExemption, ...]:
    """Return the narrow exemption shape this destructive tool is allowed to apply."""

    overrides = manifest.get('fieldOverrides')
    if not isinstance(overrides, list):
        raise ValueError('Firestore manifest must contain a fieldOverrides list')

    field_indexes.expected_field_requirements(manifest)

    exemptions: list[FieldExemption] = []
    for position, override in enumerate(overrides):
        if not isinstance(override, Mapping):
            raise ValueError(f'Firestore field override {position} must be an object')
        collection_group = override.get('collectionGroup')
        field_path = override.get('fieldPath')
        indexes = override.get('indexes')
        ttl = override.get('ttl', False)
        if isinstance(indexes, list) and indexes:
            continue
        if not isinstance(collection_group, str) or not collection_group:
            raise ValueError(f'Firestore field override {position} must contain collectionGroup')
        if not isinstance(field_path, str) or not field_path:
            raise ValueError(f'Firestore field override {position} must contain fieldPath')
        if indexes != [] or ttl is not False:
            raise ValueError(
                'Field-exemption reconciliation only supports ttl=false with indexes=[]; '
                f'unsupported override at {collection_group}.{field_path}'
            )
        exemptions.append(FieldExemption(collection_group, field_path))

    if len(set(exemptions)) != len(exemptions):
        raise ValueError('Firestore manifest contains duplicate fieldOverrides')
    return tuple(sorted(exemptions))


def gcloud_describe_command(*, project: str, database: str, exemption: FieldExemption) -> list[str]:
    return [
        'gcloud',
        'firestore',
        'indexes',
        'fields',
        'describe',
        exemption.field_path,
        f'--project={project}',
        f'--database={database}',
        f'--collection-group={exemption.collection_group}',
        '--format=json',
    ]


def gcloud_disable_command(*, project: str, database: str, exemption: FieldExemption) -> list[str]:
    return [
        'gcloud',
        'firestore',
        'indexes',
        'fields',
        'update',
        exemption.field_path,
        f'--project={project}',
        f'--database={database}',
        f'--collection-group={exemption.collection_group}',
        '--disable-indexes',
        '--async',
        '--quiet',
    ]


def describe_field_exemption(
    *,
    project: str,
    database: str,
    exemption: FieldExemption,
    runner: CommandRunner = subprocess.run,
) -> Mapping[str, Any]:
    result = runner(
        gcloud_describe_command(project=project, database=database, exemption=exemption),
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f'Firestore field-config lookup failed for {exemption.collection_group}.{exemption.field_path}'
        )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f'Firestore field-config lookup returned invalid JSON for '
            f'{exemption.collection_group}.{exemption.field_path}'
        ) from exc
    if not isinstance(payload, Mapping):
        raise RuntimeError(
            f'Firestore field-config lookup returned a non-object for '
            f'{exemption.collection_group}.{exemption.field_path}'
        )
    return payload


def field_indexes_are_disabled(field: Mapping[str, Any]) -> bool:
    """Recognize an explicit empty index config, including protobuf-elided empty lists."""

    config = field.get('indexConfig')
    if not isinstance(config, Mapping):
        return False
    indexes = config.get('indexes', [])
    return (
        indexes == [] and config.get('usesAncestorConfig', False) is False and config.get('reverting', False) is False
    )


def field_is_explicitly_indexed(field: Mapping[str, Any]) -> bool:
    """True when a field has its own READY, nonempty index config, not one inherited from a map."""

    config = field.get('indexConfig')
    if not isinstance(config, Mapping) or config.get('usesAncestorConfig', False) is not False:
        return False
    indexes = config.get('indexes', [])
    return (
        isinstance(indexes, list)
        and bool(indexes)
        and all(isinstance(index, Mapping) and index.get('state') == 'READY' for index in indexes)
    )


def assert_kept_subfields_are_explicit(
    *,
    project: str,
    database: str,
    manifest: Mapping[str, Any],
    exemptions: tuple[FieldExemption, ...],
    runner: CommandRunner = subprocess.run,
) -> None:
    """Refuse to exempt a map while a declared indexed subfield still inherits from it.

    Disabling the map first would delete the subfield's inherited index entries, so its queries
    would fail until the additive override rebuilt them. The composite-indexes run creates and
    waits for those overrides; run it before this one.
    """

    exempt = {(exemption.collection_group, exemption.field_path) for exemption in exemptions}
    orphaned = []
    for requirement in field_indexes.expected_field_requirements(manifest):
        parents = requirement.field_path.split('.')[:-1]
        if not any(
            (requirement.collection_group, '.'.join(parents[: depth + 1])) in exempt for depth in range(len(parents))
        ):
            continue
        child = FieldExemption(requirement.collection_group, requirement.field_path)
        if not field_is_explicitly_indexed(
            describe_field_exemption(project=project, database=database, exemption=child, runner=runner)
        ):
            orphaned.append(f'{child.collection_group}.{child.field_path}')
    if orphaned:
        raise RuntimeError(
            'Declared indexed subfields are not yet READY under their own override: '
            f'{", ".join(orphaned)}; dispatch operation=composite-indexes first, then retry field-exemptions'
        )


def find_missing_exemptions(
    *,
    project: str,
    database: str,
    exemptions: tuple[FieldExemption, ...],
    runner: CommandRunner = subprocess.run,
) -> list[FieldExemption]:
    return [
        exemption
        for exemption in exemptions
        if not field_indexes_are_disabled(
            describe_field_exemption(
                project=project,
                database=database,
                exemption=exemption,
                runner=runner,
            )
        )
    ]


def in_flight_fields(*, project: str, database: str, runner: CommandRunner = subprocess.run) -> set[str]:
    """List all admin operations, then match pending UpdateField metadata locally.

    Protobuf JSON omits done=false, so do not filter done in gcloud.
    Remove gcloud's default 100-operation
    limit so an older pending field update cannot disappear behind other work.
    """
    result = runner(
        [
            'gcloud',
            'firestore',
            'operations',
            'list',
            f'--project={project}',
            f'--database={database}',
            '--limit=unlimited',
            '--format=json',
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError('Firestore operations lookup failed')
    try:
        operations = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError('Firestore operations lookup returned invalid JSON') from exc
    if not isinstance(operations, list) or any(not isinstance(op, Mapping) for op in operations):
        raise RuntimeError('Firestore operations lookup returned a non-object list')
    fields = set()
    for operation in operations:
        metadata = operation.get('metadata', {})
        if (
            operation.get('done', False) is False
            and 'error' not in operation
            and isinstance(metadata, Mapping)
            and metadata.get('@type') == 'type.googleapis.com/google.firestore.admin.v1.FieldOperationMetadata'
            and isinstance(metadata.get('field'), str)
        ):
            fields.add(metadata['field'])
    return fields


def field_resource(*, project: str, database: str, exemption: FieldExemption) -> str:
    return (
        f'projects/{project}/databases/{database}/collectionGroups/'
        f'{exemption.collection_group}/fields/{exemption.field_path}'
    )


def apply_field_exemptions(
    *,
    project: str,
    database: str,
    exemptions: tuple[FieldExemption, ...],
    runner: CommandRunner = subprocess.run,
    sleeper: Callable[[float], None] = time.sleep,
) -> None:
    missing = find_missing_exemptions(
        project=project,
        database=database,
        exemptions=exemptions,
        runner=runner,
    )
    submitted = set()
    errors = []
    for exemption in missing:
        resource = field_resource(project=project, database=database, exemption=exemption)
        if resource in in_flight_fields(project=project, database=database, runner=runner):
            continue
        result = runner(
            gcloud_disable_command(project=project, database=database, exemption=exemption),
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            # Another dispatcher can win between the lookup and submission.
            # Accept the race only when the server confirms an active field op.
            if resource not in in_flight_fields(project=project, database=database, runner=runner):
                errors.append(
                    f'Firestore field exemption failed for {exemption.collection_group}.{exemption.field_path}'
                )
        else:
            submitted.add(exemption)

    # A newly accepted async operation can take a moment to appear in list.
    # Re-read both operation and field state, with at most two short waits.
    for attempt in range(3):
        pending = in_flight_fields(project=project, database=database, runner=runner)
        remaining = set(
            find_missing_exemptions(
                project=project,
                database=database,
                exemptions=exemptions,
                runner=runner,
            )
        )
        unaccounted = {
            exemption
            for exemption in remaining
            if field_resource(project=project, database=database, exemption=exemption) not in pending
        }
        if not unaccounted or attempt == 2:
            break
        sleeper(2)
    for exemption in exemptions:
        label = f'{exemption.collection_group}.{exemption.field_path}'
        if exemption not in remaining:
            status = 'disabled'
        elif field_resource(project=project, database=database, exemption=exemption) in pending:
            status = 'submitted' if exemption in submitted else 'in-flight'
        else:
            errors.append(f'Firestore field exemption is neither disabled nor in flight: {label}')
            continue
        print(f'{label}: {status}')
    if errors:
        raise RuntimeError('; '.join(errors))


def reconcile(
    *,
    project: str,
    database: str,
    manifest_path: Path,
    check_only: bool = False,
    dry_run: bool = False,
    apply: bool = False,
    confirmation: str | None = None,
    runner: CommandRunner = subprocess.run,
) -> None:
    modes = sum((check_only, dry_run, apply))
    if modes != 1:
        raise ValueError('choose exactly one of --check-only, --dry-run, or --apply')
    if apply and confirmation != APPLY_CONFIRMATION:
        raise ValueError(f'--apply requires --confirmation {APPLY_CONFIRMATION}')

    manifest = verify_manifest_source(manifest_path)
    exemptions = expected_field_exemptions(manifest)
    missing = find_missing_exemptions(
        project=project,
        database=database,
        exemptions=exemptions,
        runner=runner,
    )

    if dry_run or apply:
        assert_kept_subfields_are_explicit(
            project=project,
            database=database,
            manifest=manifest,
            exemptions=exemptions,
            runner=runner,
        )

    if dry_run:
        for exemption in missing:
            print(
                'Firestore field-exemption dry run: would disable automatic indexes for '
                f'{exemption.collection_group}.{exemption.field_path}'
            )
        if not missing:
            print('Firestore field-exemption dry run: all declared exemptions are already applied')
        return

    if check_only:
        if missing:
            for exemption in missing:
                print(
                    '::error title=Unapplied Firestore field exemption::'
                    f'{exemption.collection_group}.{exemption.field_path} remains automatically indexed'
                )
            raise RuntimeError(
                'Declared Firestore field exemptions are not serving; dispatch gcp_firestore_indexes.yml '
                f'with operation=field-exemptions and confirmation={APPLY_CONFIRMATION}'
            )
        print('All declared Firestore field exemptions are applied')
        return

    apply_field_exemptions(
        project=project,
        database=database,
        exemptions=exemptions,
        runner=runner,
    )
    print('All declared Firestore field exemptions are disabled or in flight')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--database', default=DEFAULT_DATABASE)
    parser.add_argument('--manifest', type=Path, default=ROOT / 'firestore.indexes.json')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check-only', action='store_true')
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--apply', action='store_true')
    parser.add_argument('--confirmation')
    args = parser.parse_args()
    try:
        validate_database_against_prod_manifest(args.project, args.database)
        reconcile(
            project=args.project,
            database=args.database,
            manifest_path=args.manifest.resolve(),
            check_only=args.check_only,
            dry_run=args.dry_run,
            apply=args.apply,
            confirmation=args.confirmation,
        )
    except (RuntimeError, ValueError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
