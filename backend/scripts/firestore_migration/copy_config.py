#!/usr/bin/env python3
"""Copy a Firestore database's index and TTL configuration to another database (SCA-6184).

An import copies documents, not configuration. Before the region-move import,
the target needs the source's composite indexes, single-field overrides
(exemptions and per-field index settings), TTL policies and the database-wide
``__default__`` field settings. Otherwise queries fail with FAILED_PRECONDITION
after the flip, or TTL stops deleting expired rows.

Reads the source's live configuration, never a checked-in copy, and plans the
difference against the target. Dry-run by default; ``--apply`` creates and
patches. ``--wait`` polls the target until every index is READY. Also reports
database-level settings (PITR, delete protection, concurrency mode) that differ.

    python -m scripts.firestore_migration.copy_config \
        --project based-hardware-dev --source '(default)' --target rehearsal-uc1 [--apply] [--wait 3600]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from scripts.firestore_migration.rest import Api, FirestoreRestError, database_path

DATABASE_SETTINGS = (
    'type',
    'concurrencyMode',
    'appEngineIntegrationMode',
    'pointInTimeRecoveryEnablement',
    'deleteProtectionState',
    'databaseEdition',
)
INDEX_BODY_KEYS = ('queryScope', 'apiScope', 'fields')
FIELD_INDEX_KEYS = ('queryScope', 'apiScope', 'fields')


def relative(name: str, database: str) -> str:
    """The resource path below ``projects/*/databases/*/`` so source and target names compare."""

    prefix = database + '/'
    if not name.startswith(prefix):
        raise ValueError(f'{name} is not under {database}')
    return name[len(prefix) :]


def collection_group_of(name: str) -> str:
    parts = name.split('/')
    return parts[parts.index('collectionGroups') + 1]


def index_key(index: Mapping[str, Any]) -> str:
    """Identity of a composite index: its scope and field list, never its server-assigned id."""

    fields = [{k: v for k, v in f.items()} for f in index.get('fields', [])]
    return json.dumps(
        {
            'collectionGroup': collection_group_of(index['name']),
            'queryScope': index.get('queryScope'),
            'apiScope': index.get('apiScope', 'ANY_API'),
            'fields': fields,
        },
        sort_keys=True,
    )


def index_body(index: Mapping[str, Any]) -> dict[str, Any]:
    return {key: index[key] for key in INDEX_BODY_KEYS if key in index}


def field_indexes(field_config: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The declared single-field indexes of an override, without server state."""

    indexes = field_config.get('indexConfig', {}).get('indexes', [])
    return sorted(
        ({k: v for k, v in index.items() if k in FIELD_INDEX_KEYS} for index in indexes),
        key=lambda item: json.dumps(item, sort_keys=True),
    )


def field_uses_ancestor(field_config: Mapping[str, Any]) -> bool:
    return bool(field_config.get('indexConfig', {}).get('usesAncestorConfig', False))


def field_ttl_on(field_config: Mapping[str, Any]) -> bool:
    return field_config.get('ttlConfig', {}).get('state') in {'ACTIVE', 'CREATING'}


@dataclass
class Plan:
    create_indexes: list[dict[str, Any]] = field(default_factory=list)
    extra_target_indexes: list[str] = field(default_factory=list)
    patch_fields: list[tuple[str, dict[str, Any], list[str]]] = field(default_factory=list)
    settings_diff: dict[str, tuple[Any, Any]] = field(default_factory=dict)

    def empty(self) -> bool:
        return not (self.create_indexes or self.patch_fields)


def list_composite(api: Api, database: str) -> list[Mapping[str, Any]]:
    return list(api.paged(f'{database}/collectionGroups/-/indexes', 'indexes'))


def list_field_overrides(api: Api, database: str) -> dict[str, Mapping[str, Any]]:
    """Every field whose configuration differs from the database default, keyed by relative name."""

    found: dict[str, Mapping[str, Any]] = {}
    for flt in ('indexConfig.usesAncestorConfig:false', 'ttlConfig:*'):
        for item in api.paged(f'{database}/collectionGroups/-/fields', 'fields', {'filter': flt}):
            found[relative(item['name'], database)] = item
    default_name = f'{database}/collectionGroups/__default__/fields/*'
    try:
        found[relative(default_name, database)] = api.request('GET', default_name)
    except FirestoreRestError as error:
        if error.status != 404:
            raise
    return found


def plan_copy(
    source_db: str,
    target_db: str,
    source_indexes: Iterable[Mapping[str, Any]],
    target_indexes: Iterable[Mapping[str, Any]],
    source_fields: Mapping[str, Mapping[str, Any]],
    target_fields: Mapping[str, Mapping[str, Any]],
    source_settings: Mapping[str, Any],
    target_settings: Mapping[str, Any],
) -> Plan:
    plan = Plan()
    target_keys = {index_key(index) for index in target_indexes}
    source_keys = set()
    for index in source_indexes:
        key = index_key(index)
        source_keys.add(key)
        if key not in target_keys:
            group = collection_group_of(index['name'])
            plan.create_indexes.append({'parent': f'{target_db}/collectionGroups/{group}', 'body': index_body(index)})
    plan.extra_target_indexes = sorted(target_keys - source_keys)

    for name, source_field in sorted(source_fields.items()):
        target_field = target_fields.get(name, {})
        # A field the target does not list inherits the database default.
        target_inherits = name not in target_fields or field_uses_ancestor(target_field)
        mask: list[str] = []
        body: dict[str, Any] = {}
        if not field_uses_ancestor(source_field) and (
            target_inherits or field_indexes(source_field) != field_indexes(target_field)
        ):
            mask.append('indexConfig')
            body['indexConfig'] = {'indexes': field_indexes(source_field)}
        if field_ttl_on(source_field) and not field_ttl_on(target_field):
            mask.append('ttlConfig')
            body['ttlConfig'] = {}
        if mask:
            plan.patch_fields.append((f'{target_db}/{name}', body, mask))

    for key in DATABASE_SETTINGS:
        if source_settings.get(key) != target_settings.get(key):
            plan.settings_diff[key] = (source_settings.get(key), target_settings.get(key))
    return plan


def apply_plan(api: Api, plan: Plan, *, pause: float = 0.5) -> list[str]:
    errors: list[str] = []
    for item in plan.create_indexes:
        try:
            api.request('POST', f"{item['parent']}/indexes", body=item['body'])
        except FirestoreRestError as error:
            if error.status != 409:  # ALREADY_EXISTS: a previous partial run created it
                errors.append(f"create {item['parent']}: {error}")
        time.sleep(pause)
    for name, body, mask in plan.patch_fields:
        try:
            api.request('PATCH', name, params={'updateMask.fieldPaths': mask}, body=body)
        except FirestoreRestError as error:
            errors.append(f'patch {name}: {error}')
        time.sleep(pause)
    return errors


def not_ready(api: Api, database: str) -> dict[str, int]:
    counts = {'composite_not_ready': 0, 'field_not_ready': 0, 'ttl_not_active': 0}
    for index in list_composite(api, database):
        if index.get('state') != 'READY':
            counts['composite_not_ready'] += 1
    for item in list_field_overrides(api, database).values():
        for index in item.get('indexConfig', {}).get('indexes', []):
            if index.get('state') not in (None, 'READY'):
                counts['field_not_ready'] += 1
        if item.get('ttlConfig', {}).get('state') == 'CREATING':
            counts['ttl_not_active'] += 1
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--project', required=True)
    parser.add_argument('--target-project', help='defaults to --project')
    parser.add_argument('--source', required=True, help="source database id, e.g. '(default)'")
    parser.add_argument('--target', required=True, help='target database id')
    parser.add_argument('--apply', action='store_true', help='create and patch; default is a dry-run plan')
    parser.add_argument('--wait', type=int, default=0, metavar='SECONDS', help='poll until the target config is READY')
    parser.add_argument('--json', dest='json_out', help='write the plan and result here')
    args = parser.parse_args(argv)

    api = Api()
    source_db = database_path(args.project, args.source)
    target_db = database_path(args.target_project or args.project, args.target)
    if source_db == target_db:
        parser.error('source and target are the same database')

    source_settings = api.request('GET', source_db)
    target_settings = api.request('GET', target_db)
    source_indexes = list_composite(api, source_db)
    target_indexes = list_composite(api, target_db)
    source_fields = list_field_overrides(api, source_db)
    target_fields = list_field_overrides(api, target_db)
    plan = plan_copy(
        source_db,
        target_db,
        source_indexes,
        target_indexes,
        source_fields,
        target_fields,
        source_settings,
        target_settings,
    )

    print(
        f'source {source_db} ({source_settings.get("locationId")}): {len(source_indexes)} composite, {len(source_fields)} field configs'
    )
    print(
        f'target {target_db} ({target_settings.get("locationId")}): {len(target_indexes)} composite, {len(target_fields)} field configs'
    )
    print(f'plan: create {len(plan.create_indexes)} composite, patch {len(plan.patch_fields)} fields')
    if plan.extra_target_indexes:
        print(f'note: target has {len(plan.extra_target_indexes)} composite indexes the source lacks (left alone)')
    for key, (src, dst) in plan.settings_diff.items():
        print(f'setting differs: {key} source={src} target={dst}')

    errors: list[str] = []
    if args.apply and not plan.empty():
        errors = apply_plan(api, plan)
        for line in errors:
            print('ERROR', line, file=sys.stderr)
    elif not args.apply and not plan.empty():
        print('dry-run: pass --apply to create and patch')

    ready: dict[str, int] = {}
    if args.wait:
        deadline = time.monotonic() + args.wait
        while True:
            ready = not_ready(api, target_db)
            print(f'{time.strftime("%H:%M:%S")} target not ready: {ready}', flush=True)
            if not any(ready.values()) or time.monotonic() >= deadline:
                break
            time.sleep(30)

    print(f'api calls: {api.calls}')
    if args.json_out:
        with open(args.json_out, 'w') as handle:
            json.dump(
                {
                    'source': source_db,
                    'target': target_db,
                    'create_indexes': plan.create_indexes,
                    'patch_fields': plan.patch_fields,
                    'extra_target_indexes': plan.extra_target_indexes,
                    'settings_diff': plan.settings_diff,
                    'errors': errors,
                    'not_ready': ready,
                    'api_calls': api.calls,
                },
                handle,
                indent=2,
            )
    if errors or any(ready.values()):
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
