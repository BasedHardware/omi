"""Pause only the historical census age definitions replaced by verified queue flow rules."""

from __future__ import annotations

import hashlib
import json
from functools import cache
from pathlib import Path


@cache
def reviewed() -> dict[str, str]:
    # Normalized definitions from alerts/batch-census.json at e94f1d96ee20.
    path = Path(__file__).resolve().parents[1] / 'charts/monitoring/retired-census-age-rules.json'
    return json.loads(path.read_text())


def matches(rule: dict, comparable) -> bool:
    """Ignore only the pause bit and Grafana's normal API round-trip rewrites."""
    uid = rule.get('uid')
    if uid not in reviewed() or type(rule.get('isPaused')) is not bool or rule.get('provenance', '') not in ('', 'api'):
        return False
    fields = comparable({**rule, 'isPaused': False})
    encoded = json.dumps(fields, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest() == reviewed()[uid]


def inspect_rules(live, comparable):
    found = {uid: live[uid] for uid in sorted(live.keys() & reviewed().keys())}
    for uid, rule in found.items():
        if not matches(rule, comparable):
            raise ValueError(f'{uid}: historical census rule changed or belongs to another provisioner')
    return found


def active_rules(rules):
    return [f'{uid}: retired census age rule still active' for uid, rule in rules.items() if not rule['isPaused']]


def pause(api, path, original, definition, comparable):
    for uid, saved in original.items():
        if saved['isPaused']:
            continue
        current = api.request(f'{path}/{uid}')
        if (
            not isinstance(current, dict)
            or current.get('uid') != uid
            or current.get('provenance', '') != saved.get('provenance', '')
            or not matches(current, comparable)
        ):
            raise ValueError(f'{uid}: census rule changed after backup')
        if current['isPaused']:
            continue
        api.request(f'{path}/{uid}', {**definition(current), 'isPaused': True}, 'PUT', editable=True)
        updated = api.request(f'{path}/{uid}')
        if (
            not isinstance(updated, dict)
            or updated.get('uid') != uid
            or updated.get('provenance', '') != saved.get('provenance', '')
            or updated.get('isPaused') is not True
            or not matches(updated, comparable)
        ):
            raise ValueError(f'{uid}: census pause did not persist')
        print(f'PAUSED {uid}')
