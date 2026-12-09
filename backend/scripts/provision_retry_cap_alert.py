#!/usr/bin/env python3
"""Provision or restore the single production capture retry-cap shadow alert."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from provision_monitoring_alerts import (
    API,
    RULES,
    Grafana,
    _group_provenance,
    _rule_group,
    _rule_matches,
    _rule_provenance,
    definition,
    load_rules,
)

UID = 'omi-capture-retry-cap-shadow-7d'
SCOPE = 'capture-retry-cap-shadow'
SOURCE_COMMIT = 'e7643c6d54b1ebfbfca6de33698ccec1dea36a6d'
# Canonical JSON of just this UID from the combined export at SOURCE_COMMIT.
SOURCE_DIGEST = '37933b61c90ecf17be8fd2cf8aa9611006e50f22c9464aae8f17ce15f9504335'
ORG_ID = 1


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def reviewed_rule(rules: dict[str, dict]) -> dict:
    rule = rules.get(UID)
    if digest(rule) != SOURCE_DIGEST:
        raise ValueError(f'{UID} must match the merged definition at {SOURCE_COMMIT}')
    return rule


def check_dispatch_definition(pinned: dict, dispatch_rules: dict[str, dict]) -> None:
    """Refuse an apply whose pinned definition is no longer the one `main` carries."""
    if dispatch_rules.get(UID) != pinned:
        raise ValueError(f'{UID}: pinned definition differs from the dispatch commit definition')


def snapshot_identity(source_sha: str, run_id: str) -> dict:
    if not re.fullmatch(r'[0-9a-f]{40}', source_sha) or not re.fullmatch(r'[1-9][0-9]*', run_id):
        raise ValueError('a full lowercase source SHA and positive workflow run ID are required')
    return {
        'schema_version': 1,
        'scope': SCOPE,
        'org_id': ORG_ID,
        'source_sha': source_sha,
        'source_run_id': run_id,
    }


def live_rules(api: Grafana) -> dict[str, dict]:
    org = api.request('/api/org')
    if not isinstance(org, dict) or org.get('id') != ORG_ID:
        raise ValueError(f'expected production Grafana org {ORG_ID}')
    return api.rules()


def fingerprints(live: dict[str, dict]) -> dict[str, str]:
    return {uid: digest(rule) for uid, rule in live.items() if uid != UID}


def check_non_targets(live: dict[str, dict], baseline: dict[str, str]) -> None:
    current = fingerprints(live)
    changed = sum(current.get(uid) != baseline.get(uid) for uid in current.keys() | baseline.keys())
    if changed:
        raise ValueError(f'non-target rules changed against live baseline: {changed}')


def check_preimage(previous: dict, desired: dict) -> str:
    required = {'uid', 'orgID', 'title', 'condition', 'data', 'for', 'noDataState', 'execErrState', 'isPaused'}
    if (
        not isinstance(previous, dict)
        or not required <= previous.keys()
        or previous['uid'] != UID
        or previous['orgID'] != ORG_ID
        or _rule_group(previous) != _rule_group(desired)
    ):
        raise ValueError(f'{UID}: expected an existing rule in the reviewed production rule group')
    provenance = _rule_provenance(previous)
    if provenance not in ('', 'api'):
        raise ValueError(f'{UID}: live rule belongs to another provisioner')
    return provenance


def prepare(api: Grafana, desired: dict, path: Path, identity: dict) -> None:
    live = live_rules(api)
    previous = live.get(UID)
    provenance = check_preimage(previous, desired)
    _group_provenance(live, _rule_group(desired), fallback=provenance, uid=UID)
    snapshot = identity | {'previous': previous, 'desired': desired, 'non_targets': fingerprints(live)}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(snapshot, handle, indent=2)
    print(f'Captured live preimage for {UID} and {len(snapshot["non_targets"])} non-target fingerprints')


def load_snapshot(path: Path, identity: dict) -> dict:
    if path.stat().st_size > 8_000_000:
        raise ValueError('retry-cap backup exceeds size limit')
    snapshot = json.loads(path.read_text())
    if not isinstance(snapshot, dict) or any(snapshot.get(key) != value for key, value in identity.items()):
        raise ValueError('retry-cap backup does not match the selected apply run')
    desired = reviewed_rule({UID: snapshot.get('desired')})
    check_preimage(snapshot.get('previous'), desired)
    baseline = snapshot.get('non_targets')
    if (
        not isinstance(baseline, dict)
        or UID in baseline
        or any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value) for value in baseline.values())
    ):
        raise ValueError('retry-cap backup contains invalid non-target fingerprints')
    return snapshot


def change_rule(api: Grafana, snapshot: dict, *, restore: bool) -> None:
    live = live_rules(api)
    previous, desired = snapshot['previous'], snapshot['desired']
    provenance = _rule_provenance(previous)
    target = previous if restore else desired
    baseline = fingerprints(live) if restore else snapshot['non_targets']
    check_non_targets(live, baseline)
    _group_provenance(live, _rule_group(target), fallback=provenance, uid=UID)
    current = live.get(UID)
    if not (_rule_matches(current, previous, provenance) or (restore and _rule_matches(current, desired, provenance))):
        raise ValueError(f'{UID}: live rule differs from the expected definition or provenance')

    if not _rule_matches(current, target, provenance):
        api.request(f'{API}/{UID}', definition(target), 'PUT', editable=provenance == '')

    readback = api.rules()
    check_non_targets(readback, baseline)
    if not _rule_matches(readback.get(UID), target, provenance):
        raise ValueError(f'{UID}: readback differs from the expected definition or provenance')
    print(f'Verified {UID} after {"restore" if restore else "apply"}. Changed non-target rules: 0')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('dry-run', 'prepare', 'apply', 'restore'))
    parser.add_argument(
        '--rules-file', type=Path, default=RULES, help='Combined rule export next to the split alerts directory'
    )
    parser.add_argument(
        '--dispatch-rules-file',
        type=Path,
        help='Combined rule export at the dispatch commit; dry-run refuses a pinned definition that differs from it',
    )
    parser.add_argument('--backup-file', type=Path)
    parser.add_argument('--source-sha')
    parser.add_argument('--source-run-id')
    args = parser.parse_args()
    if args.operation != 'dry-run' and not (args.backup_file and args.source_sha and args.source_run_id):
        parser.error('prepare, apply, and restore require --backup-file, --source-sha, and --source-run-id')
    if args.dispatch_rules_file and args.operation != 'dry-run':
        parser.error('--dispatch-rules-file is checked by dry-run only')
    try:
        if args.operation == 'dry-run':
            desired = reviewed_rule(load_rules(args.rules_file))
            if args.dispatch_rules_file:
                check_dispatch_definition(desired, load_rules(args.dispatch_rules_file))
            print(f'Selected alert UID: {desired["uid"]}')
            return 0

        desired = reviewed_rule(load_rules(args.rules_file)) if args.operation != 'restore' else None
        identity = snapshot_identity(args.source_sha, args.source_run_id)
        api = Grafana('https://monitor.omi.me', os.environ['MONITOR_GRAFANA_TOKEN'])
        if args.operation == 'prepare':
            prepare(api, desired, args.backup_file, identity)
        else:
            snapshot = load_snapshot(args.backup_file, identity)
            change_rule(api, snapshot, restore=args.operation == 'restore')
    except (KeyError, OSError, ValueError) as exc:
        print(f'Retry-cap alert {args.operation} stopped: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
