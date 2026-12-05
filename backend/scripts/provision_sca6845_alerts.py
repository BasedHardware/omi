#!/usr/bin/env python3
"""Preview, apply, or restore the three Grafana rule updates from #27298."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import sys
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.provision_monitoring_alerts import (  # noqa: E402
    API,
    CANARY_UIDS,
    CONTACT_POINTS_PATH,
    RECEIVER,
    RULES,
    Grafana,
    _rule_matches,
    comparable,
    definition,
    load_rules,
    probe_datasources,
)

SOURCE = 'bd4c8160141e8c32fab841fc6f0a70a7e86b47c8'
# comparable() digests from SOURCE^1 and SOURCE, respectively. The other
# changes were 18 retirements and one timestamp-only export update.
REVIEWED = {
    'omi-cr-start-fail': (
        '72219ea88b232b7c171eacc001d27a1372dc8ff9fc0b04dfa05540991ab1300d',
        '7df4bb7c2b1a860581f720cf7200a3ab318d6e86a4a538f06629475c435e2e87',
    ),
    'omi-owner-identified-share-drop': (
        'a7174f421b29ac46a52b57fc50b3e9b2df24cbff386a0829639c469f56f4fcd5',
        '32e215c8b34edfd5166533192cb1f694bf0f1c079484453505d27b9704fb1762',
    ),
    'omi-stt-fallback-leg-dead': (
        'ceed4142a1051addf70515e7f13681b364ec12f5b1ec72699a28f732bd394ed6',
        'e353fc86dad6386b1f96406b79c6c3ea54b4cb731f91b655846fba988de4e3cc',
    ),
}


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def desired_rules(rules: dict[str, dict]) -> dict[str, dict]:
    desired = {}
    for uid, (_, reviewed_after) in REVIEWED.items():
        if uid not in rules or digest(comparable(rules[uid])) != reviewed_after:
            raise ValueError(f'{uid}: source definition differs from reviewed {SOURCE}')
        desired[uid] = definition(rules[uid])
    return desired


def read_targets(api: Grafana) -> dict[str, dict]:
    if api.request('/api/org').get('id') != 1:
        raise ValueError('expected production Grafana org 1')
    targets = {}
    for uid, reviewed in REVIEWED.items():
        rule = api.request(f'{API}/{uid}')
        if rule.get('provenance') != 'api' or digest(comparable(rule)) not in reviewed:
            raise ValueError(f'{uid}: live rule differs from both reviewed definitions or API provenance')
        targets[uid] = definition(rule)
    return targets


def plan_digest(previous: dict[str, dict]) -> str:
    return digest({uid: [digest(comparable(previous[uid])), reviewed[1]] for uid, reviewed in REVIEWED.items()})


def print_plan(previous: dict[str, dict], desired: dict[str, dict]) -> None:
    for uid in REVIEWED:
        before = json.dumps(comparable(previous[uid]), sort_keys=True, indent=2).splitlines()
        after = json.dumps(comparable(desired[uid]), sort_keys=True, indent=2).splitlines()
        for line in difflib.unified_diff(before, after, f'live/{uid}', f'{SOURCE[:7]}/{uid}', lineterm=''):
            print(line)
    print(f'Plan SHA-256: {plan_digest(previous)}')


def backup(path: Path, previous: dict[str, dict], run_id: str, approved_plan: str | None) -> None:
    if plan_digest(previous) != approved_plan:
        raise ValueError('live plan differs from the reviewed dry run')
    snapshot = {'source': SOURCE, 'run_id': run_id, 'previous': previous}
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(snapshot, handle, indent=2)


def load_backup(path: Path, run_id: str) -> dict[str, dict]:
    if path.stat().st_size > 1_000_000:
        raise ValueError('backup exceeds size limit')
    snapshot = json.loads(path.read_text())
    if snapshot['source'] != SOURCE or snapshot['run_id'] != run_id:
        raise ValueError('backup identity does not match the selected apply run')
    previous = snapshot['previous']
    if set(previous) != set(REVIEWED):
        raise ValueError('backup must contain exactly the reviewed rule UIDs')
    for uid, reviewed in REVIEWED.items():
        rule = previous[uid]
        if rule != definition(rule) or digest(comparable(rule)) not in reviewed:
            raise ValueError(f'{uid}: backup does not contain a reviewed write definition')
    return previous


def check_apply_prerequisites(api: Grafana, source: dict[str, dict]) -> None:
    """KeepLast can only rely on installed, working datasource canaries."""
    canaries = {}
    for uid in CANARY_UIDS:
        canary = source.get(uid)
        if (
            not canary
            or canary.get('isPaused') is not False
            or canary.get('execErrState') != 'Alerting'
            or canary.get('noDataState') != 'Alerting'
            or comparable(api.request(f'{API}/{uid}')) != comparable(canary)
        ):
            raise ValueError(f'{uid}: expected an active, source-matching datasource canary')
        canaries[uid] = canary
    contacts = api.request(CONTACT_POINTS_PATH)
    if not isinstance(contacts, list) or not any(
        point.get('name') == RECEIVER
        and point.get('type') == 'telegram'
        and point.get('disableResolveMessage') is not True
        for point in contacts
        if isinstance(point, dict)
    ):
        raise ValueError('Telegram receiver is missing or resolve notifications disabled')
    if failures := probe_datasources(api, canaries):
        raise ValueError('\n'.join(failures))


def change_rules(api: Grafana, expected: dict[str, dict], target: dict[str, dict]) -> None:
    for uid, rule in read_targets(api).items():
        if comparable(rule) != comparable(expected[uid]):
            raise ValueError(f'{uid}: live rule changed since the backup')
    for uid in REVIEWED:
        if comparable(expected[uid]) == comparable(target[uid]):
            continue
        path = f'{API}/{uid}'
        if not _rule_matches(api.request(path), expected[uid], 'api'):
            raise ValueError(f'{uid}: live rule changed before PUT')
        api.request(path, target[uid], 'PUT')

    if any(comparable(rule) != comparable(target[uid]) for uid, rule in read_targets(api).items()):
        raise ValueError('final readback differs from requested definitions')


def restore_rules(api: Grafana, previous: dict[str, dict]) -> None:
    live = read_targets(api)
    for uid, (_, applied) in REVIEWED.items():
        if comparable(live[uid]) != comparable(previous[uid]) and digest(comparable(live[uid])) != applied:
            raise ValueError(f'{uid}: live rule differs from both the preimage and the applied definition')
    change_rules(api, live, previous)
    print('Verified all three backup preimages')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('plan', 'prepare', 'apply', 'restore'))
    parser.add_argument('--backup', type=Path)
    parser.add_argument('--run-id')
    parser.add_argument('--approved-plan')
    args = parser.parse_args()
    try:
        api = Grafana('https://monitor.omi.me', os.environ['MONITOR_GRAFANA_TOKEN'])
        if args.operation == 'plan':
            print_plan(read_targets(api), desired_rules(load_rules(RULES)))
            return 0
        if not args.backup or not args.run_id or not re.fullmatch(r'[1-9][0-9]*', args.run_id):
            raise ValueError('write and backup operations require a backup path and workflow run ID')
        if args.operation == 'restore':
            restore_rules(api, load_backup(args.backup, args.run_id))
            return 0
        if not args.approved_plan:
            raise ValueError('apply requires the reviewed plan SHA-256')
        source = load_rules(RULES)
        desired = desired_rules(source)
        if args.operation == 'prepare':
            check_apply_prerequisites(api, source)
            backup(args.backup, read_targets(api), args.run_id, args.approved_plan)
        else:
            previous = load_backup(args.backup, args.run_id)
            if plan_digest(previous) != args.approved_plan:
                raise ValueError('backup differs from the reviewed dry run')
            check_apply_prerequisites(api, source)
            change_rules(api, previous, desired)
            print('Verified all three #27298 rule definitions')
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(f'SCA-6845 {args.operation} stopped: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
