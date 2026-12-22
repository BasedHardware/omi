#!/usr/bin/env python3
"""Prepare, apply, or restore the two reviewed production idle-backlog alerts."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

from provision_monitoring_alerts import (
    API,
    CANARY_UIDS,
    CONTACT_POINTS_PATH,
    FIELDS,
    RULES,
    Grafana,
    _group_provenance,
    _rule_group,
    _rule_matches,
    _rule_provenance,
    comparable,
    definition,
    index_rules,
    load_rules,
    probe_datasources,
)
from provision_retry_cap_alert import digest

SCOPE = 'batch-idle-backlog'
ORG_ID = 1
# #27016 promoted definition and SCA-9660 direct GMP age reader. An old
# backup must still be restorable, never eligible for a new apply.
COPYBACK_50D = '5db2781df62fd3383955de6b59e36e2b4da44cb7bb4182f8e39ad8bc505ef816'
REVIEWED_DIGESTS = {
    'omi-batch-idle-promoted': '45eedb41131c64a227562946824a6793a39edaa9b778960f1dda58b326ee34e9',
    'omi-batch-idle-50d': 'f326961b42ed3961e43bdbac15ed8f884a220a77087c56c605fd6a92456e1973',
}
UIDS = tuple(REVIEWED_DIGESTS)
PREIMAGE_FIELDS = {'uid', 'orgID', 'title', 'condition', 'data', 'for', 'noDataState', 'execErrState', 'isPaused'}


def check_definitions(desired: dict, *, restore: bool = False) -> None:
    if not isinstance(desired, dict) or set(desired) != set(UIDS):
        raise ValueError('expected exactly the two reviewed idle-backlog rules')
    for uid in UIDS:
        actual = digest(desired[uid])
        if restore and uid == 'omi-batch-idle-50d' and actual == COPYBACK_50D:
            continue
        if actual != REVIEWED_DIGESTS[uid]:
            raise ValueError(f'{uid}: definition differs from the reviewed idle-backlog definition')


def source_definitions(path: Path) -> tuple[dict[str, dict], dict[str, dict]]:
    export = load_rules(path)
    split = index_rules(json.loads((path.parent / 'alerts' / 'batch-idle-backlog.json').read_text()))
    if set(split) != set(UIDS):
        raise ValueError('batch-idle-backlog.json must contain exactly the two reviewed idle-backlog rules')
    desired = {uid: definition(export[uid]) for uid in UIDS}
    canaries = {uid: export[uid] for uid in CANARY_UIDS if uid in export}
    return desired, canaries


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
    return {uid: digest(rule) for uid, rule in live.items() if uid not in REVIEWED_DIGESTS}


def check_preimages(previous: dict, provenance: str, desired: dict) -> None:
    if not isinstance(previous, dict) or set(previous) != set(UIDS):
        raise ValueError('backup must contain a preimage or explicit absence for each idle-backlog rule')
    for uid, rule in previous.items():
        if rule is None:
            continue
        if (
            not isinstance(rule, dict)
            or not PREIMAGE_FIELDS <= rule.keys()
            or rule['uid'] != uid
            or rule['orgID'] != ORG_ID
            or _rule_provenance(rule) != provenance
        ):
            raise ValueError(f'{uid}: invalid preimage or incompatible rule provenance')
        if _rule_group(rule) != _rule_group(desired[uid]):
            raise ValueError(f'{uid}: preimage is outside the reviewed folder or rule group')


def check_dependencies(api: Grafana, desired: dict) -> None:
    folder_uid, _ = _rule_group(desired[UIDS[0]])
    folder = api.request('/api/folders/' + quote(folder_uid, safe=''))
    if not isinstance(folder, dict) or folder.get('uid') != folder_uid:
        raise ValueError(f'production folder {folder_uid} is missing')
    settings = [rule['notification_settings'] for rule in desired.values()]
    receivers = {setting['receiver'] for setting in settings}
    contacts = api.request(CONTACT_POINTS_PATH)
    if not isinstance(contacts, list) or not receivers <= {
        point.get('name') for point in contacts if isinstance(point, dict)
    }:
        raise ValueError('reviewed idle-backlog receiver is missing')
    for name in sorted({name for setting in settings for name in setting.get('mute_time_intervals', [])}):
        timing = api.request('/api/v1/provisioning/mute-timings/' + quote(name, safe=''))
        if not isinstance(timing, dict) or timing.get('name') != name:
            raise ValueError(f'reviewed mute timing {name} is missing')


def check_datasource_canaries(api: Grafana, live: dict[str, dict], canaries: dict[str, dict]) -> None:
    for uid in CANARY_UIDS:
        canary = canaries.get(uid)
        if canary is None:
            raise ValueError(f'{uid}: datasource canary is missing from the pinned rules export')
        if (
            canary.get('isPaused') is not False
            or canary.get('execErrState') != 'Alerting'
            or canary.get('noDataState') != 'Alerting'
            or uid not in live
            or comparable(live[uid]) != comparable(canary)
        ):
            raise ValueError(
                f'{uid}: expected an active, source-matching datasource canary that alerts on errors and no data'
            )
    if failures := probe_datasources(api, canaries):
        raise ValueError('\n'.join(failures))


def prepare(api: Grafana, desired: dict, path: Path, identity: dict, *, canaries: dict[str, dict]) -> None:
    check_definitions(desired)
    live = live_rules(api)
    previous = {uid: live.get(uid) for uid in UIDS}
    destination = _rule_group(desired[UIDS[0]])
    provenance = _group_provenance(live, destination, fallback='api', uid=SCOPE)
    check_preimages(previous, provenance, desired)
    check_dependencies(api, desired)
    if any(rule.get('execErrState') == 'KeepLast' for rule in desired.values()):
        check_datasource_canaries(api, live, canaries)

    preview = {}
    for uid in UIDS:
        if previous[uid] is None:
            preview[uid] = {'create': desired[uid]}
        else:
            before, after = comparable(previous[uid]), comparable(desired[uid])
            preview[uid] = {
                field: {'before': before.get(field), 'after': after.get(field)}
                for field in FIELDS
                if before.get(field) != after.get(field)
            }
    snapshot = identity | {
        'previous': previous,
        'desired': desired,
        'preview': preview,
        'provenance': provenance,
        'non_targets': fingerprints(live),
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(snapshot, handle, indent=2)
    for uid in UIDS:
        print(f'Preview for {uid}: {json.dumps(preview[uid], indent=2)}')


def load_snapshot(path: Path, identity: dict, *, restore: bool = False) -> dict:
    if path.stat().st_size > 8_000_000:
        raise ValueError('idle-backlog backup exceeds size limit')
    snapshot = json.loads(path.read_text())
    if not isinstance(snapshot, dict) or any(snapshot.get(key) != value for key, value in identity.items()):
        raise ValueError('idle-backlog backup does not match the selected apply run')
    desired = snapshot.get('desired')
    check_definitions(desired, restore=restore)
    provenance = snapshot.get('provenance')
    if provenance not in ('', 'api'):
        raise ValueError('backup contains unsupported rule provenance')
    check_preimages(snapshot.get('previous'), provenance, desired)
    baseline = snapshot.get('non_targets')
    if (
        not isinstance(baseline, dict)
        or baseline.keys() & REVIEWED_DIGESTS.keys()
        or any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value) for value in baseline.values())
    ):
        raise ValueError('idle-backlog backup contains invalid non-target fingerprints')
    return snapshot


def matches(live: dict | None, expected: dict | None, provenance: str) -> bool:
    if expected is None:
        return live is None
    return _rule_matches(live, expected, provenance)


def change_rules(api: Grafana, snapshot: dict, *, restore: bool) -> None:
    live = live_rules(api)
    previous, desired = snapshot['previous'], snapshot['desired']
    baseline = fingerprints(live) if restore else snapshot['non_targets']
    provenance = snapshot['provenance']
    target = previous if restore else desired
    expected = previous.copy()
    if restore:
        for uid in UIDS:
            if not matches(live.get(uid), previous[uid], provenance):
                expected[uid] = desired[uid]

    def verify(current: dict[str, dict]) -> None:
        actual = fingerprints(current)
        changed = sum(actual.get(uid) != baseline.get(uid) for uid in actual.keys() | baseline.keys())
        if changed:
            raise ValueError(f'non-target rules changed against captured baseline: {changed}')
        for uid in UIDS:
            if not matches(current.get(uid), expected[uid], provenance):
                raise ValueError(f'{uid}: live definition or provenance differs from the expected state')

    verify(live)
    for uid, rule in target.items():
        if rule is not None and _group_provenance(live, _rule_group(rule), fallback=provenance, uid=uid) != provenance:
            raise ValueError(f'{uid}: destination group provenance changed')

    for uid in UIDS:
        rule = target[uid]
        if matches(live.get(uid), rule, provenance):
            continue
        path = f'{API}/{uid}'
        if rule is None:
            api.request(path, method='DELETE', editable=provenance == '')
        elif expected[uid] is None:
            api.request(API, definition(rule), 'POST', editable=provenance == '')
        else:
            api.request(path, definition(rule), 'PUT', editable=provenance == '')
        expected[uid] = rule
        live = api.rules()
        verify(live)

    print(f'Verified {", ".join(UIDS)} after {"restore" if restore else "apply"}. Changed non-target rules: 0')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('dry-run', 'prepare', 'apply', 'restore'))
    parser.add_argument('--rules-file', type=Path, default=RULES)
    parser.add_argument('--dispatch-rules-file', type=Path)
    parser.add_argument('--backup-file', type=Path)
    parser.add_argument('--source-sha')
    parser.add_argument('--source-run-id')
    args = parser.parse_args()
    if args.operation != 'dry-run' and not (args.backup_file and args.source_sha and args.source_run_id):
        parser.error('prepare, apply, and restore require --backup-file, --source-sha, and --source-run-id')
    if args.dispatch_rules_file and args.operation != 'dry-run':
        parser.error('--dispatch-rules-file is checked by dry-run only')

    try:
        if args.operation != 'restore':
            desired, canaries = source_definitions(args.rules_file)
            check_definitions(desired)
        if args.operation == 'dry-run':
            if args.dispatch_rules_file:
                dispatch, _ = source_definitions(args.dispatch_rules_file)
                for uid in UIDS:
                    if dispatch[uid] != desired[uid]:
                        raise ValueError(f'{uid}: pinned definition differs from the dispatch commit definition')
            for uid in UIDS:
                print(f'Selected alert UID: {uid}')
            return 0

        identity = snapshot_identity(args.source_sha, args.source_run_id)
        if args.operation != 'prepare':
            snapshot = load_snapshot(args.backup_file, identity, restore=args.operation == 'restore')
            if args.operation == 'apply' and snapshot['desired'] != desired:
                raise ValueError('backup definitions differ from the pinned apply source')
        token = os.environ.get('MONITOR_GRAFANA_TOKEN', '').strip()
        if not token:
            raise ValueError('MONITOR_GRAFANA_TOKEN is empty')
        api = Grafana('https://monitor.omi.me', token)
        if args.operation == 'prepare':
            prepare(api, desired, args.backup_file, identity, canaries=canaries)
        else:
            change_rules(api, snapshot, restore=args.operation == 'restore')
    except (KeyError, OSError, ValueError) as exc:
        print(f'Idle-backlog alert {args.operation} stopped: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
