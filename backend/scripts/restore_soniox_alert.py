#!/usr/bin/env python3
"""Restore or remove only the Soniox daily-hours alert from its apply snapshot."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.provision_monitoring_alerts import (  # noqa: E402
    API,
    SONIOX_DAILY_HOURS_UID,
    Grafana,
    _group_provenance,
    _rule_group,
    _rule_matches,
    _rule_provenance,
    definition,
)

MAX_BACKUP_BYTES = 16_000_000


def load_snapshot(path: Path, expected_source_sha: str, expected_source_run_id: str) -> dict:
    if not re.fullmatch(r'[0-9a-f]{40}', expected_source_sha):
        raise ValueError('expected source SHA must be a full lowercase Git SHA')
    if not re.fullmatch(r'[1-9][0-9]*', expected_source_run_id):
        raise ValueError('expected source run ID must be a positive integer')
    if path.stat().st_size > MAX_BACKUP_BYTES:
        raise ValueError('backup exceeds size limit')
    backup = json.loads(path.read_text())
    if (
        not isinstance(backup, dict)
        or backup.get('schema_version') not in (2, 3)
        or backup.get('source_sha') != expected_source_sha
        or str(backup.get('source_run_id')) != expected_source_run_id
    ):
        raise ValueError('backup does not match the selected source run or supported schema')

    rollback = backup.get('soniox_alert_rollback')
    desired = rollback.get('desired') if isinstance(rollback, dict) else None
    if (
        not isinstance(rollback, dict)
        or rollback.get('uid') != SONIOX_DAILY_HOURS_UID
        or not isinstance(desired, dict)
        or desired.get('uid') != SONIOX_DAILY_HOURS_UID
    ):
        raise ValueError('backup does not contain the Soniox alert inverse')

    rules = backup.get('rules')
    created_uids = backup.get('created_uids')
    if (
        not isinstance(rules, list)
        or any(not isinstance(rule, dict) for rule in rules)
        or len(rules) > 1
        or not isinstance(created_uids, list)
        or any(not isinstance(uid, str) for uid in created_uids)
    ):
        raise ValueError('backup contains an invalid legacy preimage')
    captured = [rule for rule in rules if rule.get('uid') == SONIOX_DAILY_HOURS_UID]
    if captured != rules or len(captured) > 1:
        raise ValueError('backup must contain only its captured Soniox rule')
    previous_from_rules = captured[0] if captured else None

    if backup['schema_version'] == 3:
        if 'previous_rule' not in rollback:
            raise ValueError('backup is missing its captured legacy Soniox rule')
        previous = rollback['previous_rule']
        desired_provenance = rollback.get('desired_provenance')
        if previous is not None and not isinstance(previous, dict):
            raise ValueError('backup contains an invalid legacy Soniox preimage')
        if desired_provenance not in ('', 'api'):
            raise ValueError('backup contains unsupported desired rule provenance')
    else:
        # Schema 2 captured the legacy rule alongside an App Platform resource.
        # The old resource is only used to recover provenance; all restore reads,
        # writes, and verification now use the legacy provisioning API.
        desired_resource = rollback.get('desired_resource')
        desired_metadata = desired_resource.get('metadata') if isinstance(desired_resource, dict) else None
        previous_resource = rollback.get('previous_resource')
        previous_metadata = previous_resource.get('metadata') if isinstance(previous_resource, dict) else None
        if (
            not isinstance(desired_resource, dict)
            or desired_resource.get('kind') != 'AlertRule'
            or not isinstance(desired_metadata, dict)
            or desired_metadata.get('name') != SONIOX_DAILY_HOURS_UID
            or (
                previous_resource is not None
                and (
                    not isinstance(previous_resource, dict)
                    or previous_resource.get('kind') != 'AlertRule'
                    or not isinstance(previous_metadata, dict)
                    or previous_metadata.get('name') != SONIOX_DAILY_HOURS_UID
                    or not previous_metadata.get('resourceVersion')
                )
            )
        ):
            raise ValueError('backup contains an invalid legacy-compatible Soniox definition')
        if (previous_resource is None) != (previous_from_rules is None):
            raise ValueError('backup does not preserve the legacy Soniox preimage')
        annotations = desired_metadata.get('annotations', {})
        if not isinstance(annotations, dict):
            raise ValueError('backup contains invalid Soniox provenance metadata')
        desired_provenance = annotations.get('grafana.com/provenance', '')
        if desired_provenance not in ('', 'api'):
            raise ValueError('backup contains unsupported desired rule provenance')
        previous = previous_from_rules

    if previous != previous_from_rules:
        raise ValueError('backup legacy preimage does not match its inverse')
    if created_uids != ([] if previous is not None else [SONIOX_DAILY_HOURS_UID]):
        raise ValueError('backup must show either the prior rule or that this run created it')
    if previous is not None:
        previous_provenance = _rule_provenance(previous)
        if previous_provenance not in ('', 'api'):
            raise ValueError('backup contains unsupported preimage provenance')
        if _rule_group(previous) == _rule_group(desired) and previous_provenance != desired_provenance:
            raise ValueError('backup changes provenance within the same rule group')

    return {
        'source_sha': expected_source_sha,
        'source_run_id': expected_source_run_id,
        'desired': desired,
        'desired_provenance': desired_provenance,
        'previous_rule': previous,
        'was_created': previous is None,
    }


def inverse_plan(api: Grafana, snapshot: dict) -> tuple[str, dict | None, dict | None]:
    uid = SONIOX_DAILY_HOURS_UID
    previous, desired = snapshot['previous_rule'], snapshot['desired']
    live = api.rules().get(uid)
    if previous is not None and _rule_matches(live, previous, _rule_provenance(previous)):
        return 'already-restored', live, previous
    if previous is None and live is None:
        return 'already-restored', live, previous
    if live is None or not _rule_matches(live, desired, snapshot['desired_provenance']):
        raise ValueError(
            'live Soniox rule differs from both the applied and captured definitions; refusing to overwrite'
        )
    return ('restore' if previous is not None else 'delete'), live, previous


def restore_soniox_alert(api: Grafana, snapshot: dict, *, apply: bool) -> str:
    action, planned_live, previous = inverse_plan(api, snapshot)
    if action == 'already-restored':
        return 'Soniox alert already matches the captured pre-apply state'
    if not apply:
        return f'Would {action} only {SONIOX_DAILY_HOURS_UID}'

    # Re-read immediately before the legacy write. Grafana's legacy endpoint
    # does not enforce resourceVersion, so this content check is advisory.
    live_rules = api.rules()
    live = live_rules.get(SONIOX_DAILY_HOURS_UID)
    planned_provenance = _rule_provenance(planned_live)
    if not _rule_matches(live, planned_live, planned_provenance):
        raise ValueError('live Soniox rule changed after rollback planning; refusing to write')

    path = API + '/' + quote(SONIOX_DAILY_HOURS_UID, safe='')
    if action == 'restore':
        previous_provenance = _rule_provenance(previous)
        destination_group = _rule_group(previous)
        if (
            _group_provenance(
                live_rules,
                destination_group,
                fallback=previous_provenance,
                exclude_uid=SONIOX_DAILY_HOURS_UID,
            )
            != previous_provenance
        ):
            raise ValueError('Soniox rollback destination group provenance changed; refusing to write')
        api.request(path, definition(previous), 'PUT', editable=previous_provenance == '')
    else:
        api.request(path, method='DELETE', editable=snapshot['desired_provenance'] == '')

    verified = api.rules().get(SONIOX_DAILY_HOURS_UID)
    if previous is None:
        if verified is not None:
            raise ValueError('Soniox rule remains after rollback delete')
    elif not _rule_matches(verified, previous, _rule_provenance(previous)):
        raise ValueError('Soniox rule read-back differs from the captured legacy preimage')
    return 'Rolled back only the Soniox alert and verified legacy read-back'


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backup-file', type=Path, required=True)
    parser.add_argument('--expected-source-sha', required=True)
    parser.add_argument('--expected-source-run-id', required=True)
    parser.add_argument('--grafana-url', default='https://monitor.omi.me')
    parser.add_argument('--token-env', default='MONITOR_GRAFANA_TOKEN')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirm-soniox-alert-restore', action='store_true')
    args = parser.parse_args()
    try:
        if args.apply != args.confirm_soniox_alert_restore:
            raise ValueError('--apply and --confirm-soniox-alert-restore must be supplied together')
        snapshot = load_snapshot(args.backup_file, args.expected_source_sha, args.expected_source_run_id)
        token = os.environ.get(args.token_env, '').strip()
        if not token:
            raise ValueError(f'{args.token_env} is empty')
        api = Grafana(args.grafana_url, token)
        if args.apply:
            print(
                'WARNING: legacy Grafana provisioning writes are unconditional; the immediate '
                'pre-write drift check and read-back do not close the concurrent-edit window.'
            )
        print(restore_soniox_alert(api, snapshot, apply=args.apply))
        return 0
    except (OSError, ValueError, json.JSONDecodeError):
        exc = sys.exc_info()[1]
        print(f'FAIL: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
