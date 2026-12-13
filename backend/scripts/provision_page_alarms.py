#!/usr/bin/env python3
"""Prepare, apply, or restore the five authorized SCA-2116 Grafana page alarms."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from provision_monitoring_alerts import (
    API,
    CANARY_UIDS,
    CONTACT_POINTS_PATH,
    RECEIVER,
    RULES,
    Grafana,
    _group_provenance,
    _rule_group,
    _rule_matches,
    _rule_provenance,
    comparable,
    definition,
    load_rules,
    probe_datasources,
)

UIDS = (
    'omi-batch-unit-unpublished-2h',
    'omi-record-pending-dwell',
    'omi-enrichment-fresh-dwell',
    'omi-pipeline-projection-drain-stall',
    'omi-pipeline-held-row-age',
)
REVIEWED_HEAD = 'd7864e0b5e4fd40e2832fcee4cf61fea0c930192'
# Digest of the five reviewed write definitions, independent of unrelated main changes.
REVIEWED_DIGEST = '95c30cceb2938954440dd5f13f897abbf21fed90adbb0495c78c8192fd45b69e'
DISPOSITION_ANNOTATIONS = {'safe_next_action', 'page_disposition', 'page_review_by', 'review_by'}
ORG_ID = 1
GRAFANA_URL = 'https://monitor.omi.me'
SHA = re.compile(r'[0-9a-f]{40}')
RUN_ID = re.compile(r'[1-9][0-9]*')
MAX_SNAPSHOT_BYTES = 8_000_000


def digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(payload).hexdigest()


def reviewed_rules(rules: dict[str, dict]) -> dict[str, dict]:
    desired = {uid: definition(rules[uid]) for uid in UIDS if uid in rules}
    if set(desired) != set(UIDS) or digest(desired) != REVIEWED_DIGEST:
        raise ValueError(f'five page-alarm definitions must match reviewed head {REVIEWED_HEAD}')
    return desired


def check_identity(source_sha: str, run_id: str) -> None:
    if not SHA.fullmatch(source_sha) or not RUN_ID.fullmatch(run_id):
        raise ValueError('a full lowercase source SHA and positive workflow run ID are required')


def check_org(api: Grafana) -> None:
    org = api.request('/api/org')
    if not isinstance(org, dict) or org.get('id') != ORG_ID:
        raise ValueError(f'expected production Grafana org {ORG_ID}')


def signatures(live: dict[str, dict]) -> dict[str, str]:
    return {uid: digest([comparable(rule), _rule_provenance(rule)]) for uid, rule in live.items() if uid not in UIDS}


def check_non_targets(live: dict[str, dict], baseline: dict[str, str]) -> None:
    current = signatures(live)
    changed = sum(current.get(uid) != baseline.get(uid) for uid in current.keys() | baseline.keys())
    if changed:
        raise ValueError(f'non-target rules changed against live baseline: {changed}')


def check_preimage(uid: str, previous: dict, desired: dict) -> None:
    if previous.get('uid') != uid or _rule_provenance(previous) not in ('', 'api'):
        raise ValueError(f'{uid}: invalid preimage UID or provenance')
    before = comparable(previous)
    after = comparable(desired)
    for rule in (before, after):
        for key in DISPOSITION_ANNOTATIONS:
            (rule.get('annotations') or {}).pop(key, None)
        rule.pop('isPaused', None)
        (rule.get('notification_settings') or {}).pop('repeat_interval', None)
    if before != after:
        raise ValueError(f'{uid}: live drift outside disposition annotations, pause state, or repeat interval')


def check_target(live: dict[str, dict], uid: str, expected: dict, provenance: str) -> None:
    if not _rule_matches(live.get(uid), expected, provenance):
        raise ValueError(f'{uid}: live definition or provenance changed')
    _group_provenance(live, _rule_group(expected), fallback=provenance, uid=uid)


def prepare(api: Grafana, source_rules: dict[str, dict], path: Path, source_sha: str, run_id: str) -> None:
    check_identity(source_sha, run_id)
    desired = reviewed_rules(source_rules)
    check_org(api)
    live = api.rules()
    previous = {}
    for uid in UIDS:
        if uid not in live:
            raise ValueError(f'{uid}: target missing from live Grafana')
        previous[uid] = live[uid]
        check_preimage(uid, previous[uid], desired[uid])
        check_target(live, uid, previous[uid], _rule_provenance(previous[uid]))

    contacts = api.request(CONTACT_POINTS_PATH)
    if not isinstance(contacts, list) or not any(
        point.get('name') == RECEIVER
        and point.get('type') == 'telegram'
        and point.get('disableResolveMessage') is not True
        for point in contacts
        if isinstance(point, dict)
    ):
        raise ValueError('Telegram receiver is missing or resolve notifications disabled')
    canaries = {}
    for uid in CANARY_UIDS:
        canary = source_rules.get(uid)
        if (
            not canary
            or canary.get('isPaused') is not False
            or canary.get('execErrState') != 'Alerting'
            or canary.get('noDataState') != 'Alerting'
            or uid not in live
            or comparable(live[uid]) != comparable(canary)
        ):
            raise ValueError(f'{uid}: expected an active, source-matching datasource canary')
        canaries[uid] = canary
    if failures := probe_datasources(api, canaries):
        raise ValueError('\n'.join(failures))

    snapshot = {
        'schema_version': 1,
        'scope': 'sca-2116-page-alarms',
        'org_id': ORG_ID,
        'reviewed_head': REVIEWED_HEAD,
        'source_sha': source_sha,
        'source_run_id': run_id,
        'captured_at': datetime.now(timezone.utc).isoformat(),
        'previous': previous,
        'desired': desired,
        'non_targets': signatures(live),
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(snapshot, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    print('Captured five live preimages and the non-target baseline')


def load_snapshot(path: Path, source_sha: str, run_id: str) -> dict:
    check_identity(source_sha, run_id)
    if path.stat().st_size > MAX_SNAPSHOT_BYTES:
        raise ValueError('page-alarm backup exceeds size limit')
    snapshot = json.loads(path.read_text())
    if not isinstance(snapshot, dict) or any(
        snapshot.get(key) != expected
        for key, expected in {
            'schema_version': 1,
            'scope': 'sca-2116-page-alarms',
            'org_id': ORG_ID,
            'reviewed_head': REVIEWED_HEAD,
            'source_sha': source_sha,
            'source_run_id': run_id,
        }.items()
    ):
        raise ValueError('page-alarm backup does not match the selected apply run')
    previous, desired, non_targets = (snapshot.get(key) for key in ('previous', 'desired', 'non_targets'))
    if not isinstance(previous, dict) or set(previous) != set(UIDS):
        raise ValueError('backup must contain exactly the five live target preimages')
    if not isinstance(desired, dict) or set(desired) != set(UIDS) or digest(desired) != REVIEWED_DIGEST:
        raise ValueError('backup desired rules do not match the reviewed definitions')
    if (
        not isinstance(non_targets, dict)
        or set(non_targets).intersection(UIDS)
        or any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value) for value in non_targets.values())
    ):
        raise ValueError('backup contains invalid non-target fingerprints')
    for uid in UIDS:
        if not isinstance(previous[uid], dict) or any(
            not isinstance(previous[uid].get(field), dict) for field in ('annotations', 'notification_settings')
        ):
            raise ValueError(f'{uid}: invalid rule preimage')
        check_preimage(uid, previous[uid], desired[uid])
    return snapshot


def change_rules(api: Grafana, snapshot: dict, *, restore: bool) -> None:
    """Execute a validated preimage, stopping on drift or an ambiguous write."""
    check_org(api)
    live = api.rules()
    previous, desired = snapshot['previous'], snapshot['desired']
    baseline = signatures(live) if restore else snapshot['non_targets']
    target = previous if restore else desired
    expected = previous.copy()
    provenance = {uid: _rule_provenance(previous[uid]) for uid in UIDS}
    if restore:
        for uid in UIDS:
            if _rule_matches(live.get(uid), desired[uid], provenance[uid]):
                expected[uid] = desired[uid]

    def verify(current: dict[str, dict]) -> None:
        check_non_targets(current, baseline)
        for uid in UIDS:
            check_target(current, uid, expected[uid], provenance[uid])

    verify(live)
    for uid in UIDS:
        if comparable(expected[uid]) == comparable(target[uid]):
            continue
        verify(api.rules())
        api.request(f'{API}/{uid}', definition(target[uid]), 'PUT', editable=provenance[uid] == '')
        expected[uid] = target[uid]

    verify(api.rules())
    print(f'Verified all five page alarms after {"restore" if restore else "apply"}. Changed non-target rules: 0')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('prepare', 'apply', 'restore'))
    parser.add_argument('--backup-file', required=True, type=Path)
    parser.add_argument('--source-sha', required=True)
    parser.add_argument('--source-run-id', required=True)
    args = parser.parse_args()
    try:
        api = Grafana(GRAFANA_URL, os.environ['MONITOR_GRAFANA_TOKEN'])
        if args.operation == 'prepare':
            prepare(api, load_rules(RULES), args.backup_file, args.source_sha, args.source_run_id)
        else:
            snapshot = load_snapshot(args.backup_file, args.source_sha, args.source_run_id)
            if args.operation == 'apply':
                reviewed_rules(load_rules(RULES))
            change_rules(api, snapshot, restore=args.operation == 'restore')
    except (KeyError, OSError, ValueError) as exc:
        print(f'Page-alarm {args.operation} stopped: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
