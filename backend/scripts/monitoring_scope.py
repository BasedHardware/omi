#!/usr/bin/env python3
"""Reviewed, named subsets of the monitoring export (SCA-2119).

A production dispatch normally applies the whole dashboard allowlist and the
whole alert export. The stuck-state census only owns one dashboard and the
rules its registry renders, so it needs a reviewed subset instead of a second
copy of the provisioning logic: this module resolves a scope name to the exact
dashboard files, alert sources, and individually named alert UIDs it selects.

Fail-closed rules, all enforced offline before any Grafana call:

* a scope must name an existing alert source and at least one dashboard,
  except for the alert-only device-signals and conversations-v3 scopes and for
  staging-erase, which names its two rules and nothing else;
* dashboard files are bare filenames resolved under the dashboards tree, and
  alert sources are paths under ``alerts/``; nothing is globbed or guessed;
* two scopes may not select the same dashboard file or alert UID, so no object
  is written by two releases; individually selected UIDs remain explicit and
  are checked against the combined export before an apply;
* unknown fields are rejected, so a misspelled key cannot silently select
  nothing.

The default provisioning path never loads this file, so existing behaviour and
every unrelated definition stay exactly as they were.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MONITORING = ROOT / 'backend' / 'charts' / 'monitoring'
SCOPES = MONITORING / 'provisioning-scopes.json'
DASHBOARDS = MONITORING / 'dashboards'
ALERTS = MONITORING / 'alerts'
NAME = re.compile(r'[a-z][a-z0-9-]*\Z')
FIELDS = ('description', 'dashboard_files', 'alert_sources', 'alert_uids')
DEVICE_SIGNAL_SHADOWS = ('omi-device-wal-backlog-over-cap-prom', 'omi-device-wedge-count-cap-prom')
STAGING_ERASE_RULES = ('omi-go-session-staging-erase-overdue', 'omi-go-session-staging-erase-unmeasured')


@dataclass(frozen=True)
class Scope:
    name: str
    description: str
    dashboards: tuple[Path, ...]
    alert_sources: tuple[Path, ...]
    alert_uids: tuple[str, ...] = ()


def _names(value: object, field: str, name: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError(f'{name}: {field} must be a nonempty list')
    if any(not isinstance(item, str) or not item for item in value):
        raise ValueError(f'{name}: {field} entries must be nonempty strings')
    if len(set(value)) != len(value):
        raise ValueError(f'{name}: {field} entries must be unique')
    return list(value)


def _uid_selectors(value: object, name: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f'{name}: alert_uids must be a list')
    if any(not isinstance(item, str) or not item for item in value):
        raise ValueError(f'{name}: alert_uids entries must be nonempty strings')
    if len(set(value)) != len(value):
        raise ValueError(f'{name}: alert_uids entries must be unique')
    return list(value)


def _dashboard(filename: str, name: str, root: Path) -> Path:
    if '/' in filename or '\\' in filename or not filename.endswith('.json'):
        raise ValueError(f'{name}: dashboard entry {filename} must be a bare .json filename')
    matches = sorted(root.rglob(filename))
    if len(matches) != 1:
        raise ValueError(f'{name}: dashboard {filename} resolves to {len(matches)} files')
    return matches[0]


def _alert_source(source: str, name: str, root: Path) -> Path:
    if not source.startswith('alerts/') or '/' in source[len('alerts/') :] or not source.endswith('.json'):
        raise ValueError(f'{name}: alert source {source} must be a file directly under alerts/')
    path = root / source
    if not path.is_file():
        raise ValueError(f'{name}: alert source {source} is absent')
    return path


def load(path: Path = SCOPES, *, dashboards: Path = DASHBOARDS, monitoring: Path = MONITORING) -> dict[str, Scope]:
    paths = (Path(path), Path(dashboards), Path(monitoring))
    payload = json.loads(paths[0].read_text())
    if not isinstance(payload, dict) or not payload:
        raise ValueError('scopes must be a nonempty object')
    scopes: dict[str, Scope] = {}
    seen_dashboards: dict[Path, str] = {}
    seen_uids: dict[str, str] = {}
    for name, entry in payload.items():
        if not isinstance(name, str) or not NAME.match(name):
            raise ValueError(f'invalid scope name {name!r}')
        if not isinstance(entry, dict) or set(entry) != set(FIELDS):
            raise ValueError(f'{name}: scope must declare exactly {",".join(FIELDS)}')
        if not isinstance(entry['description'], str) or not entry['description'].strip():
            raise ValueError(f'{name}: description must be a nonempty string')
        if name == 'conversations-v3':
            if (
                entry['dashboard_files'] != []
                or entry['alert_sources'] != ['alerts/conversations-v3.json']
                or entry['alert_uids'] != []
            ):
                raise ValueError('conversations-v3 must select only the builder alert source')
            dashboards_in_scope = ()
        elif name == 'device-signals':
            if (
                entry['dashboard_files'] != []
                or entry['alert_sources'] != ['alerts/device-signals-prometheus.json']
                or entry['alert_uids'] != []
            ):
                raise ValueError('device-signals must select only the Prometheus shadow source')
            dashboards_in_scope = ()
        elif name == 'staging-erase':
            if (
                entry['dashboard_files'] != []
                or entry['alert_sources'] != []
                or entry['alert_uids'] != list(STAGING_ERASE_RULES)
            ):
                raise ValueError('staging-erase must select only its two reviewed rules')
            dashboards_in_scope = ()
        else:
            dashboards_in_scope = tuple(
                _dashboard(item, name, paths[1]) for item in _names(entry['dashboard_files'], 'dashboard_files', name)
            )
        source_names = [] if name == 'staging-erase' else _names(entry['alert_sources'], 'alert_sources', name)
        sources = tuple(_alert_source(item, name, paths[2]) for item in source_names)
        alert_uids = tuple(_uid_selectors(entry['alert_uids'], name))
        for item in dashboards_in_scope:
            if item in seen_dashboards:
                raise ValueError(f'{name}: dashboard {item.name} is already selected by {seen_dashboards[item]}')
            seen_dashboards[item] = name
        selected_uids = [uid for source in sources for uid in source_rule_uids(source)] + list(alert_uids)
        if len(set(selected_uids)) != len(selected_uids):
            raise ValueError(f'{name}: a rule UID is selected more than once')
        for uid in selected_uids:
            if uid in seen_uids:
                raise ValueError(f'{name}: rule {uid} is already selected by {seen_uids[uid]}')
            seen_uids[uid] = name
        scopes[name] = Scope(name, entry['description'], dashboards_in_scope, sources, alert_uids)
    return scopes


def resolve(name: str, path: Path = SCOPES, *, dashboards: Path = DASHBOARDS, monitoring: Path = MONITORING) -> Scope:
    scopes = load(path, dashboards=dashboards, monitoring=monitoring)
    if name not in scopes:
        raise ValueError(f'unknown monitoring scope {name!r}; known: {",".join(sorted(scopes))}')
    return scopes[name]


def source_rule_uids(source: Path) -> list[str]:
    """UIDs a split alert source contributes, in file order; no live read."""
    payload = json.loads(Path(source).read_text())
    if not isinstance(payload, list) or not payload:
        raise ValueError(f'{Path(source).name}: alert source must be a nonempty list')
    uids = []
    for rule in payload:
        if not isinstance(rule, dict) or not isinstance(rule.get('uid'), str) or not rule['uid']:
            raise ValueError(f'{Path(source).name}: alert source rule has no UID')
        if rule['uid'] in uids:
            raise ValueError(f'{Path(source).name}: duplicate rule UID {rule["uid"]}')
        uids.append(rule['uid'])
    return uids


def select_uids(scope: Scope) -> list[str]:
    """Every UID the scope owns, in source order, with duplicates rejected."""
    uids: list[str] = []
    for source in scope.alert_sources:
        for uid in source_rule_uids(source):
            if uid in uids:
                raise ValueError(f'{scope.name}: rule {uid} is selected by two sources')
            uids.append(uid)
    for uid in scope.alert_uids:
        if uid in uids:
            raise ValueError(f'{scope.name}: rule {uid} is selected by both a source and alert_uids')
        uids.append(uid)
    if scope.name == 'conversations-v3' and set(uids) != {'omi-v3-recent-speech-park', 'omi-v3-backoff-owners'}:
        raise ValueError('conversations-v3 requires exactly the two reviewed builder alerts')
    if scope.name == 'device-signals':
        if not set(DEVICE_SIGNAL_SHADOWS).issubset(uids):
            raise ValueError('device-signals source is missing a reviewed shadow')
        return list(DEVICE_SIGNAL_SHADOWS)
    if not uids:
        raise ValueError(f'{scope.name}: scope selects no alert rules')
    return uids
