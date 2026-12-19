#!/usr/bin/env python3
"""Check or upsert the production Grafana alert export; never delete live rules.

Read-back compares all managed definition fields, including paused state and
notification timing. Runtime IDs and update timestamps are not configuration.

``--scope`` narrows a production dispatch to one reviewed subset from
``backend/charts/monitoring/provisioning-scopes.json``. The census scope also
backs up and pauses its reviewed historical age UIDs after replacement readback.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import census_age_readers  # noqa: E402
from scripts.redis_pager_route import (  # noqa: E402
    CONTACT_POINTS_PATH,
    CENSUS_INFO_UID,
    POLICIES_PATH,
    REDIS_PAGER_UID,
    REDIS_CONTACT_UID,
    PUBLISHER_PATH,
    QUEUE_CONTACT_UID,
    QUEUE_PAGE_RECEIVER,
    QUEUE_PUBLISH_PATH,
    QUEUE_PAGE_INSTANCES,
    QUEUE_OWNER_UIDS,
    census_info_contact_error,
    queue_contact_error,
    TELEGRAM_RECEIVER as RECEIVER,
    redis_contact_error,
    redis_receiver_scope_error,
    rule_route_error,
    validate_publisher_url,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import monitoring_scope  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / 'backend/charts/monitoring/alert-rules.json'
FIELDS = (
    'uid',
    'orgID',
    'folderUID',
    'ruleGroup',
    'title',
    'condition',
    'data',
    'noDataState',
    'execErrState',
    'for',
    'keep_firing_for',
    'annotations',
    'labels',
    'isPaused',
    'notification_settings',
    'record',
    'missingSeriesEvalsToResolve',
)
API = '/api/v1/provisioning/alert-rules'
SONIOX_DAILY_HOURS_UID = 'omi-batch-soniox-daily-hours'
CANARY_UIDS = ('omi-datasource-prometheus', 'omi-datasource-cloud-monitoring', 'omi-datasource-gmp')
EXPRESSION_DATASOURCES = ('__expr__', '-100')


def index_rules(payload: object) -> dict[str, dict]:
    if not isinstance(payload, list) or not payload:
        raise ValueError('rules must be a nonempty list')
    result = {}
    for rule in payload:
        if not isinstance(rule, dict):
            raise ValueError('each rule must be an object')
        uid = rule.get('uid')
        if not isinstance(uid, str) or not uid or uid in result:
            raise ValueError('missing or duplicate rule UID')
        result[uid] = rule
    return result


# Grafana 13 writes these defaults into every query on save, so readback carries
# them even when the committed source omits them; they are not semantic drift.
QUERY_DEFAULTS = (('queryType', ''),)
MODEL_DEFAULTS = (('intervalMs', 1000), ('maxDataPoints', 43200))
# Grafana's NotificationSettings marks these lists `omitempty`, so an empty list
# is dropped on save and readback omits the key. Empty and absent are the same
# setting: an empty group_by inherits the parent group, and no mute/active
# interval is no interval.
NOTIFICATION_LIST_DEFAULTS = ('group_by', 'mute_time_intervals', 'active_time_intervals')
DURATION_UNITS = {'ms': 0.001, 's': 1, 'm': 60, 'h': 3600, 'd': 86400, 'w': 604800}


def duration_seconds(value: object) -> object:
    # Grafana 13 re-renders notification durations (24h reads back as 1d).
    if not isinstance(value, str):
        return value
    parts = re.fullmatch(r'(?:\d+(?:ms|[smhdw]))+', value) and re.findall(r'(\d+)(ms|[smhdw])', value)
    return sum(int(n) * DURATION_UNITS[u] for n, u in parts) if parts else value


def definition(rule: dict) -> dict:
    # Grafana12.1 nullable semantic fields use null and omission equivalently.
    nullable = {'record', 'missingSeriesEvalsToResolve'}
    return {key: rule[key] for key in FIELDS if key in rule and (key not in nullable or rule[key] is not None)}


def comparable(rule: dict) -> dict:
    """definition() with Grafana's save-time rewrites undone, for readback comparison only.

    Never send this to Grafana: it renders durations as seconds."""
    result = copy.deepcopy(definition(rule))
    for query in result.get('data') or []:
        if not isinstance(query, dict):
            continue
        for key, default in QUERY_DEFAULTS:
            if query.get(key) == default:
                query.pop(key)
        model = query.get('model')
        if isinstance(model, dict):
            for key, default in MODEL_DEFAULTS:
                if model.get(key) == default:
                    model.pop(key)
    settings = result.get('notification_settings')
    if isinstance(settings, dict):
        for key in NOTIFICATION_LIST_DEFAULTS:
            if key in settings and settings[key] == []:
                settings.pop(key)
        for key in ('group_wait', 'group_interval', 'repeat_interval'):
            if key in settings:
                settings[key] = duration_seconds(settings[key])
    return result


def regenerate_export(path: Path) -> None:
    """Offline only: preserve existing rule order, append new UIDs in split-source order."""
    sources = []
    for source in sorted((path.parent / 'alerts').glob('*.json')):
        sources.extend(json.loads(source.read_text()))
    indexed = index_rules(sources)
    previous = index_rules(json.loads(path.read_text())) if path.exists() else {}
    ordered = [indexed.pop(uid) for uid in previous if uid in indexed]
    ordered.extend(indexed.values())
    path.write_text(json.dumps(ordered, indent=2, ensure_ascii=False) + '\n')


def invalid_query_windows(rule: dict) -> list[str]:
    """Grafana rejects an empty relative time range on a datasource-backed query.

    Grafana's ``AlertQuery.PreSave`` accepts a query when it is an expression or
    when ``relativeTimeRange.from`` is strictly greater than ``to``. A ``0s`` to
    ``0s`` window on a real datasource fails provisioning with
    ``invalid relative time range [From: 0s, To: 0s]`` (SCA-2055/SCA-2062), so
    reject it offline before any API call.
    """
    errors = []
    for query in rule.get('data') or []:
        if not isinstance(query, dict) or query.get('datasourceUid') in EXPRESSION_DATASOURCES:
            continue
        window = query.get('relativeTimeRange')
        start = window.get('from') if isinstance(window, dict) else None
        end = window.get('to') if isinstance(window, dict) else None
        numeric = all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in (start, end))
        if not numeric or start <= end:
            errors.append(
                f'{rule.get("uid")}: query {query.get("refId")} has an invalid relative time range '
                f'[From: {start}, To: {end}]; a datasource query needs from > to'
            )
    return errors


def load_rules(path: Path) -> dict[str, dict]:
    rules = index_rules(json.loads(path.read_text()))
    sources = []
    for source in sorted((path.parent / 'alerts').glob('*.json')):
        sources.extend(json.loads(source.read_text()))
    if index_rules(sources) != rules:
        raise ValueError('split alert sources differ from combined export')
    for uid, rule in rules.items():
        if not {'folderUID', 'ruleGroup', 'condition', 'data', 'isPaused'} <= rule.keys():
            raise ValueError(f'{uid}: incomplete alert definition')
        if error := rule_route_error(uid, rule):
            raise ValueError(error)
    errors = [error for rule in rules.values() for error in invalid_query_windows(rule)]
    if errors:
        raise ValueError('\n'.join(errors))
    return rules


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Grafana:
    def __init__(self, base: str, token: str):
        if base.rstrip('/') != 'https://monitor.omi.me':
            raise ValueError('alert sources are production-specific: expected https://monitor.omi.me')
        self.base, self.token = base.rstrip('/'), token

    def request(
        self,
        path: str,
        body: dict | None = None,
        method: str = 'GET',
        *,
        editable: bool = False,
    ):
        headers = {
            'Authorization': 'Bearer ' + self.token,
            'Accept': 'application/json',
            'Content-Type': 'application/json',
        }
        if editable:
            headers['X-Disable-Provenance'] = 'true'
        request = urllib.request.Request(
            self.base + path,
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as response:
                data = response.read(8_000_001)
        except urllib.error.HTTPError as exc:
            raise ValueError(f'Grafana {method} {path}: HTTP {exc.code}') from None
        except OSError:
            raise ValueError(f'Grafana {method} {path}: connection failed') from None
        if len(data) > 8_000_000:
            raise ValueError('Grafana response exceeds size limit')
        try:
            return json.loads(data) if data else None
        except (ValueError, UnicodeError):
            raise ValueError('Grafana response is not JSON') from None

    def rules(self) -> dict[str, dict]:
        payload = self.request(API)
        return {} if payload == [] else index_rules(payload)


def drift(desired: dict[str, dict], live: dict[str, dict], *, report_out_of_scope: bool = True) -> list[str]:
    result = []
    for uid, rule in sorted(desired.items()):
        if uid not in live:
            result.append(f'{uid}: absent')
        else:
            want, have = comparable(rule), comparable(live[uid])
            keys = [key for key in FIELDS if want.get(key) != have.get(key)]
            if keys:
                result.append(f'{uid}: divergent fields: {",".join(keys)}')
    if report_out_of_scope:
        for uid in sorted(live.keys() - desired.keys()):
            result.append(f'{uid}: live but uncommitted (retained)')
    return result


def _rule_provenance(rule: dict) -> str:
    provenance = rule.get('provenance', '')
    if not isinstance(provenance, str):
        raise ValueError('Grafana returned an invalid rule provenance')
    return provenance


def _rule_group(rule: dict) -> tuple[str, str]:
    folder_uid, group_name = rule.get('folderUID'), rule.get('ruleGroup')
    if not isinstance(folder_uid, str) or not folder_uid or not isinstance(group_name, str) or not group_name:
        raise ValueError('Grafana returned an invalid alert rule group')
    return folder_uid, group_name


def _rule_matches(live: dict | None, expected: dict, provenance: str) -> bool:
    return live is not None and comparable(live) == comparable(expected) and _rule_provenance(live) == provenance


def _group_provenance(
    live: dict[str, dict],
    group: tuple[str, str],
    *,
    fallback: str,
    exclude_uid: str | None = None,
    uid: str = SONIOX_DAILY_HOURS_UID,
) -> str:
    values = {
        _rule_provenance(rule)
        for rule_uid, rule in live.items()
        if rule_uid != exclude_uid and (rule.get('folderUID'), rule.get('ruleGroup')) == group
    }
    if len(values) > 1:
        raise ValueError(f'{uid}: live rule group has mixed provenance')
    value = next(iter(values), fallback)
    if value not in ('', 'api'):
        raise ValueError(f'{uid}: rule group belongs to another provisioner')
    return value


def probe_datasources(api: Grafana, rules: dict[str, dict]) -> list[str]:
    """Read-only query probes; no raw frames or datasource errors are printed."""
    failures = []
    now = int(time.time() * 1000)
    for uid, rule in sorted(rules.items()):
        if not uid.startswith('omi-datasource-') or rule.get('isPaused'):
            continue
        node = rule['data'][0]
        window = node['relativeTimeRange']
        payload = api.request(
            '/api/ds/query',
            {
                'from': str(now - window['from'] * 1000),
                'to': str(now - window['to'] * 1000),
                'queries': [node['model']],
            },
            'POST',
        )
        if not isinstance(payload, dict) or not isinstance(payload.get('results'), dict):
            failures.append(f'{uid}: invalid query response')
            continue
        result = payload['results'].get(node['refId'], {})
        if not isinstance(result, dict) or not isinstance(result.get('frames', []), list):
            failures.append(f'{uid}: invalid query result')
            continue
        last_values = []
        invalid = False
        for frame in result.get('frames', []):
            if (
                not isinstance(frame, dict)
                or not isinstance(frame.get('schema'), dict)
                or not isinstance(frame.get('data'), dict)
            ):
                invalid = True
                continue
            fields, columns = frame.get('schema', {}).get('fields', []), frame.get('data', {}).get('values', [])
            if not isinstance(fields, list) or not isinstance(columns, list) or len(fields) != len(columns):
                invalid = True
                continue
            for field, values in zip(fields, columns):
                if not isinstance(field, dict) or not isinstance(values, list):
                    invalid = True
                    continue
                if field.get('type') == 'number' and values:
                    value = values[-1]
                    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
                        last_values.append(value)
                    else:
                        invalid = True
        condition = rule['data'][-1]['model']['conditions'][0]['evaluator']
        if condition['type'] != 'lt':
            raise ValueError('datasource canary probe only supports less-than sentinel thresholds')
        status = result.get('status', 200)
        if invalid or result.get('error') or not isinstance(status, int) or status >= 400 or not last_values:
            failures.append(f'{uid}: query failed or returned no finite sentinel sample')
        elif any(value < condition['params'][0] for value in last_values):
            failures.append(f'{uid}: sentinel is unhealthy')
        else:
            print(f'PROBE OK {uid}: {len(last_values)} finite sentinel field(s)')
    return failures


def _write_soniox_snapshot(path: Path, snapshot: dict) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(snapshot, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())


def prepare_soniox_alert(
    api: Grafana,
    desired: dict,
    canary_rules: dict[str, dict],
    backup: Path,
    *,
    source_sha: str,
    source_run_id: str,
) -> None:
    """Read and persist the preimage. This mode performs no Grafana writes."""
    if not re.fullmatch(r'[0-9a-f]{40}', source_sha) or not re.fullmatch(r'[1-9][0-9]*', source_run_id):
        raise ValueError('Soniox preparation requires a full source SHA and positive workflow run ID')
    uid = SONIOX_DAILY_HOURS_UID
    rule = desired.get(uid)
    if not isinstance(rule, dict):
        raise ValueError(f'{uid}: committed alert is missing')

    # Production uses Grafana's legacy provisioning API. Capture and later
    # verify the same representation the provisioner writes.
    legacy_live = api.rules()
    previous = legacy_live.get(uid)
    if previous is not None:
        if previous.get('folderUID') != rule['folderUID']:
            raise ValueError(f'{uid}: existing rule is in a different folder')
        previous_provenance = _rule_provenance(previous)
        if previous_provenance not in ('', 'api'):
            raise ValueError(f'{uid}: rule belongs to another provisioner')
        _group_provenance(
            legacy_live,
            _rule_group(previous),
            fallback=previous_provenance,
        )
    else:
        previous_provenance = 'api'

    group = _rule_group(rule)
    target_provenance = _group_provenance(legacy_live, group, fallback=previous_provenance)
    if previous is not None and target_provenance != previous_provenance:
        raise ValueError(f'{uid}: moving a rule across provenance boundaries requires separate migration')

    # Reuse the same receiver, folder, provenance, and canary gates as the
    # existing provisioner before producing an artifact for a production run.
    contacts = api.request(CONTACT_POINTS_PATH)
    if not isinstance(contacts, list) or not any(
        point.get('name') == RECEIVER
        and point.get('type') == 'telegram'
        and point.get('disableResolveMessage') is not True
        for point in contacts
        if isinstance(point, dict)
    ):
        raise ValueError('Telegram receiver is missing or resolve notifications disabled')
    api.request('/api/folders/' + urllib.parse.quote(rule['folderUID'], safe=''))
    if rule.get('execErrState') == 'KeepLast':
        canaries = {key: canary_rules[key] for key in CANARY_UIDS if key in canary_rules}
        if len(canaries) != len(CANARY_UIDS):
            raise ValueError('KeepLast requires every committed datasource canary')
        for canary in canaries.values():
            if (
                canary.get('isPaused') is not False
                or canary.get('execErrState') != 'Alerting'
                or canary.get('noDataState') != 'Alerting'
            ):
                raise ValueError('datasource canaries must be active and page on errors and no data')
        failures = probe_datasources(api, canaries)
        if failures:
            raise ValueError('\n'.join(failures))

    _write_soniox_snapshot(
        backup,
        {
            'schema_version': 3,
            'source_sha': source_sha,
            'source_run_id': source_run_id,
            'rules': [previous] if previous is not None else [],
            'created_uids': [] if previous is not None else [uid],
            'soniox_alert_rollback': {
                'uid': uid,
                'desired': definition(rule),
                'previous_rule': previous,
                'desired_provenance': target_provenance,
            },
        },
    )


def apply_soniox_snapshot(api: Grafana, snapshot: dict, expected_desired: dict) -> None:
    rollback = snapshot['soniox_alert_rollback']
    uid = rollback['uid']
    if definition(expected_desired) != rollback['desired']:
        raise ValueError('committed Soniox definition differs from the uploaded pre-apply snapshot')
    previous = rollback['previous_rule']
    provenance = rollback['desired_provenance']
    if provenance not in ('', 'api'):
        raise ValueError(f'{uid}: snapshot has unsupported rule provenance')
    live = api.rules()
    current = live.get(uid)
    if previous is None:
        if current is not None:
            raise ValueError('live Soniox rule changed since the pre-apply snapshot; refusing to create')
    else:
        previous_provenance = _rule_provenance(previous)
        if not _rule_matches(current, previous, previous_provenance):
            raise ValueError('live Soniox rule changed since the pre-apply snapshot; refusing to update')
        _group_provenance(
            live,
            _rule_group(previous),
            fallback=previous_provenance,
        )
        if _rule_group(previous) == _rule_group(expected_desired) and previous_provenance != provenance:
            raise ValueError('live Soniox rule provenance differs from the uploaded snapshot')

    group = _rule_group(expected_desired)
    if _group_provenance(live, group, fallback=provenance, exclude_uid=uid) != provenance:
        raise ValueError('live Soniox rule-group provenance changed since the pre-apply snapshot')

    path = API + '/' + urllib.parse.quote(uid, safe='') if previous is not None else API
    api.request(
        path, definition(expected_desired), 'PUT' if previous is not None else 'POST', editable=provenance == ''
    )

    applied = api.rules().get(uid)
    if not _rule_matches(applied, expected_desired, provenance):
        raise ValueError('Soniox alert read-back differs from the requested legacy rule')


def load_soniox_snapshot(path: Path, expected_sha: str, expected_run_id: str) -> dict:
    if not re.fullmatch(r'[0-9a-f]{40}', expected_sha) or not re.fullmatch(r'[1-9][0-9]*', expected_run_id):
        raise ValueError('expected Soniox snapshot coordinates are invalid')
    if path.stat().st_size > 16_000_000:
        raise ValueError('Soniox snapshot exceeds size limit')
    snapshot = json.loads(path.read_text())
    rollback = snapshot.get('soniox_alert_rollback') if isinstance(snapshot, dict) else None
    if (
        not isinstance(snapshot, dict)
        or snapshot.get('schema_version') != 3
        or snapshot.get('source_sha') != expected_sha
        or str(snapshot.get('source_run_id')) != expected_run_id
        or not isinstance(rollback, dict)
        or rollback.get('uid') != SONIOX_DAILY_HOURS_UID
        or not isinstance(rollback.get('desired'), dict)
        or rollback['desired'].get('uid') != SONIOX_DAILY_HOURS_UID
        or rollback.get('desired_provenance') not in ('', 'api')
        or 'previous_rule' not in rollback
        or (rollback.get('previous_rule') is not None and not isinstance(rollback.get('previous_rule'), dict))
    ):
        raise ValueError('Soniox snapshot does not match this source run or supported schema')
    previous = rollback['previous_rule']
    rules = snapshot.get('rules')
    created_uids = snapshot.get('created_uids')
    if (
        not isinstance(rules, list)
        or any(not isinstance(rule, dict) for rule in rules)
        or len(rules) > 1
        or not isinstance(created_uids, list)
        or any(not isinstance(uid, str) for uid in created_uids)
        or created_uids != ([] if previous is not None else [SONIOX_DAILY_HOURS_UID])
    ):
        raise ValueError('Soniox snapshot contains an invalid legacy preimage')
    captured = [rule for rule in rules if rule.get('uid') == SONIOX_DAILY_HOURS_UID]
    if captured != rules or captured != ([] if previous is None else [previous]):
        raise ValueError('Soniox snapshot legacy preimage does not match its inverse')
    if previous is not None:
        if _rule_provenance(previous) not in ('', 'api'):
            raise ValueError('Soniox snapshot contains unsupported preimage provenance')
        if (
            _rule_group(previous) == _rule_group(rollback['desired'])
            and _rule_provenance(previous) != rollback['desired_provenance']
        ):
            raise ValueError('Soniox snapshot changes provenance within the same rule group')
    return snapshot


def validate_device_signal_routes(desired: dict[str, dict], live: dict[str, dict]) -> None:
    # A full-definition PUT must never overwrite independent edits or
    # create a missing alert. The reviewed export sets the direction, including
    # rollback. Both live and desired must be one of the two exact routes.
    if set(desired) != set(monitoring_scope.DEVICE_SIGNAL_SHADOWS):
        raise ValueError('device-signals requires exactly the two reviewed shadows')
    for uid, rule in desired.items():
        target = comparable(rule)
        if target.get('isPaused') is not False or not target.get('labels') or not target.get('notification_settings'):
            raise ValueError(f'{uid}: expected an active shadow with routing')
        page = copy.deepcopy(target)
        page['labels'].update(tier='page', audience='human')
        page['notification_settings'].pop('mute_time_intervals', None)
        silent = copy.deepcopy(target)
        silent['labels'].update(tier='agent', audience='agent')
        silent['notification_settings']['mute_time_intervals'] = ['omi-tier-silent']
        if target not in (page, silent):
            raise ValueError(f'{uid}: unapproved shadow route')
        if uid not in live or comparable(live[uid]) not in (page, silent):
            raise ValueError(f'{uid}: missing shadow or drift outside the approved routing change')


def reconcile(
    api: Grafana,
    desired: dict[str, dict],
    *,
    backup: Path | None = None,
    scope: str | None = None,
    source_sha: str = '',
    source_run_id: str = '',
    soniox_alert_only: bool = False,
    canary_rules: dict[str, dict] | None = None,
) -> list[str]:
    if soniox_alert_only and backup is not None:
        raise ValueError('Soniox writes require prepare, artifact upload, and single-rule apply steps')
    scoped = scope is not None
    live = api.rules()
    if scope == 'device-signals' and backup is not None:
        validate_device_signal_routes(desired, live)
    # The Redis phone cutover has its own approval and readback scope.
    bulk_desired = {uid: rule for uid, rule in desired.items() if uid != REDIS_PAGER_UID}
    if backup is None:
        observed = (
            {uid: rule for uid, rule in live.items() if uid in bulk_desired}
            if soniox_alert_only
            else {uid: rule for uid, rule in live.items() if uid != REDIS_PAGER_UID}
        )
        return drift(bulk_desired, observed, report_out_of_scope=not scoped)
    # Both full and scoped writes must preserve independent Pipeline decisions.
    for uid in bulk_desired.keys() & live.keys():
        if uid == CENSUS_INFO_UID:
            before, after = comparable(live[uid]), comparable(bulk_desired[uid])
            if any(
                before.get(k) != after.get(k)
                for k in (
                    'labels',
                    'notification_settings',
                    'for',
                    'isPaused',
                    'condition',
                    'noDataState',
                    'execErrState',
                    'keep_firing_for',
                )
            ) or (before['data'][1:] != after['data'][1:]):
                raise ValueError(f'{uid}: live snapshot policy changed, reconcile with Pipeline before applying')
        if uid.startswith('omi-census-age-') and comparable(live[uid]) != comparable(bulk_desired[uid]):
            if not census_age_readers.matches(live[uid], comparable) or bulk_desired[uid]['isPaused']:
                raise ValueError(f'{uid}: expected an active reviewed census age reader')
    needs_canaries = any(rule.get('execErrState') == 'KeepLast' for rule in bulk_desired.values())
    canary_source = canary_rules if canary_rules is not None else desired
    canaries = {uid: canary_source[uid] for uid in CANARY_UIDS if uid in canary_source}
    if needs_canaries and len(canaries) != len(CANARY_UIDS):
        raise ValueError('KeepLast requires every committed datasource canary')
    for rule in canaries.values():
        if (
            rule.get('isPaused') is not False
            or rule.get('execErrState') != 'Alerting'
            or rule.get('noDataState') != 'Alerting'
        ):
            raise ValueError('datasource canaries must be active and page on errors and no data')
    contacts = api.request(CONTACT_POINTS_PATH)
    if not isinstance(contacts, list) or not any(
        point.get('name') == RECEIVER
        and point.get('type') == 'telegram'
        and point.get('disableResolveMessage') is not True
        for point in contacts
        if isinstance(point, dict)
    ):
        raise ValueError('Telegram receiver is missing or resolve notifications disabled')
    if CENSUS_INFO_UID in bulk_desired:
        if error := census_info_contact_error(contacts):
            raise ValueError(error)
    queue_uids = bulk_desired.keys() & (QUEUE_OWNER_UIDS | QUEUE_PAGE_INSTANCES.keys())
    desired_phone_uids = {
        uid
        for uid in queue_uids
        if (bulk_desired[uid].get('notification_settings') or {}).get('receiver') == QUEUE_PAGE_RECEIVER
    }
    deferred = set()
    if (
        desired_phone_uids
        and not scoped
        and not any(
            isinstance(point, dict)
            and (point.get('uid') == QUEUE_CONTACT_UID or point.get('name') == QUEUE_PAGE_RECEIVER)
            for point in contacts
        )
    ):
        deferred = queue_uids
        for uid in sorted(deferred):
            del bulk_desired[uid]
            print(f'DEFERRED {uid}: queue contact not installed')
    elif queue_uids:
        publisher_url = None
        if desired_phone_uids:
            # Same reviewed Cloud Run origin as the live Redis pilot; the queue
            # publisher has its own contact, endpoint, and signing secret.
            publisher_url = os.environ.get('PAGER_QUEUE_PUBLISHER_URL')
            if not publisher_url:
                redis_urls = [
                    (point.get('settings') or {}).get('url')
                    for point in contacts
                    if isinstance(point, dict) and point.get('uid') == REDIS_CONTACT_UID
                ]
                if len(redis_urls) != 1 or not isinstance(redis_urls[0], str):
                    raise ValueError('queue publisher requires a reviewed PAGER_QUEUE_PUBLISHER_URL')
                validate_publisher_url(redis_urls[0])
                publisher_url = redis_urls[0].removesuffix(PUBLISHER_PATH) + QUEUE_PUBLISH_PATH
        if error := queue_contact_error(
            contacts, live, api.request(POLICIES_PATH), publisher_url, desired_rules=bulk_desired
        ):
            raise ValueError(error)
    for folder in sorted({rule['folderUID'] for rule in bulk_desired.values()}):
        api.request('/api/folders/' + urllib.parse.quote(folder, safe=''))
    if scoped and needs_canaries:
        # Read-only prerequisite: the installed canaries must already match the
        # committed definitions, so a broken datasource cannot leave the scoped
        # KeepLast rules retaining their last state.
        stale = [
            uid
            for uid, rule in sorted(canaries.items())
            if uid not in live or comparable(live[uid]) != comparable(rule)
        ]
        if stale:
            return [f'{uid}: scoped apply needs the committed datasource canary installed unchanged' for uid in stale]
        failures = probe_datasources(api, canaries)
        if failures:
            return failures
    # Grafana forbids mixing API- and UI-provisioned rules in a group. Preserve
    # each existing group's provenance; new groups are API-managed. File-owned
    # resources require their owning provisioner, never partial API takeover.
    # A full run keeps checking every live group. Only a scoped run narrows the
    # scan to the groups it can write, so an unrelated group elsewhere in the
    # live export cannot block the census dispatch.
    groups = {(rule['folderUID'], rule['ruleGroup']) for rule in bulk_desired.values()}
    provenance = {}
    for rule in live.values():
        group = (rule.get('folderUID'), rule.get('ruleGroup'))
        if scoped and group not in groups:
            continue
        value = rule.get('provenance', '')
        if group in provenance and provenance[group] != value:
            raise ValueError('live rule group has mixed provenance')
        provenance[group] = value
    planned = []
    for uid, rule in sorted(bulk_desired.items()):
        if uid in live and comparable(rule) == comparable(live[uid]):
            continue
        current = live[uid].get('provenance', '') if uid in live else 'api'
        group = (rule['folderUID'], rule['ruleGroup'])
        target = provenance.get(group, current)
        if current not in ('', 'api') or target not in ('', 'api'):
            raise ValueError(f'{uid}: rule or group belongs to another provisioner')
        if uid in live and target != current:
            raise ValueError(f'{uid}: moving rule across provenance boundaries requires separate migration')
        planned.append((uid, rule, target))
    # Exclusive creation refuses symlinks/overwrites and preserves the pre-write
    # state. A scoped backup holds only the definitions this run can change, so
    # a rollback restores exactly those and leaves every other rule alone.
    if soniox_alert_only:
        snapshot_rules = [live[uid] for uid in bulk_desired if uid in live]
    elif scoped:
        snapshot_rules = [live[uid] for uid in sorted(bulk_desired) if uid in live]
    else:
        snapshot_rules = list(live.values())
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        snapshot = {
            'schema_version': 1,
            'source_sha': source_sha,
            'source_run_id': str(source_run_id),
            'rules': snapshot_rules,
            'created_uids': sorted(bulk_desired.keys() - live.keys()),
        }
        if scoped:
            snapshot['scope'] = scope
        if soniox_alert_only:
            snapshot['soniox_alert_rollback'] = {
                'uid': SONIOX_DAILY_HOURS_UID,
                'desired': definition(bulk_desired[SONIOX_DAILY_HOURS_UID]),
            }
        json.dump(snapshot, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())

    def apply_rules(batch):
        for uid, rule, provenance in batch:
            path = API + '/' + urllib.parse.quote(uid, safe='') if uid in live else API
            if uid in live and (uid == CENSUS_INFO_UID or uid.startswith('omi-census-age-')):
                current_rule = api.request(path)
                if comparable(current_rule) != comparable(live[uid]) or _rule_provenance(current_rule) != provenance:
                    raise ValueError(f'{uid}: census rule changed after backup')
            api.request(path, definition(rule), 'PUT' if uid in live else 'POST', editable=provenance == '')
            print(f'UPSERTED {uid}')

    # Install and verify replacement pages before any business rule can retain
    # its last state. A failed probe leaves business definitions untouched. A
    # scoped run never writes the canaries; it verified the installed ones above.
    if not scoped:
        apply_rules(item for item in planned if item[0] in canaries)
        if canaries:
            current = api.rules()
            failures = [
                f'{uid}: canary readback differs'
                for uid, rule in canaries.items()
                if uid not in current or comparable(current[uid]) != comparable(rule)
            ]
            if failures:
                return failures
            failures = probe_datasources(api, canaries)
            if failures:
                return failures
    apply_rules(item for item in planned if item[0] not in canaries)
    current = api.rules()
    bulk_live = (
        {uid: current[uid] for uid in bulk_desired if uid in current}
        if soniox_alert_only
        else {uid: rule for uid, rule in current.items() if uid != REDIS_PAGER_UID and uid not in deferred}
    )
    differences = drift(bulk_desired, bulk_live, report_out_of_scope=not scoped)
    if not scoped and not differences:
        print(f'Verified {len(bulk_desired)} bulk-managed alert definitions; no drift')
    return differences


def check_redis_pilot(
    api: Grafana, rules: dict[str, dict], publisher_url: str, alias_hosts: tuple[str, ...] = ()
) -> list[str]:
    validate_publisher_url(publisher_url)
    desired = rules.get(REDIS_PAGER_UID)
    if desired is None:
        raise ValueError('committed Redis pilot rule is missing')
    if error := redis_contact_error(api.request(CONTACT_POINTS_PATH), publisher_url, alias_hosts):
        return [error]
    current = api.rules()
    if error := redis_receiver_scope_error(current, api.request(POLICIES_PATH)):
        return [error]
    return drift({REDIS_PAGER_UID: desired}, {uid: rule for uid, rule in current.items() if uid == REDIS_PAGER_UID})


def scoped_rules(rules: dict[str, dict], scope: monitoring_scope.Scope) -> dict[str, dict]:
    """The scope's committed definitions in source order; fail closed on gaps."""
    uids = monitoring_scope.select_uids(scope)
    missing = [uid for uid in uids if uid not in rules]
    if missing:
        raise ValueError(f'{scope.name}: scope rules absent from the combined export: {",".join(missing)}')
    return {uid: rules[uid] for uid in uids}


def select_rules(rules: dict[str, dict], *, soniox_alert_only: bool) -> dict[str, dict]:
    if not soniox_alert_only:
        return rules
    rule = rules.get(SONIOX_DAILY_HOURS_UID)
    if rule is None:
        raise ValueError(f'{SONIOX_DAILY_HOURS_UID}: committed alert is missing')
    return {SONIOX_DAILY_HOURS_UID: rule}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rules', type=Path, default=RULES)
    parser.add_argument('--grafana-url', default='https://monitor.omi.me')
    parser.add_argument('--token-env', default='MONITOR_GRAFANA_TOKEN')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--prepare-soniox-alert', action='store_true')
    parser.add_argument('--apply-soniox-alert', action='store_true')
    parser.add_argument('--backup-file', type=Path)
    parser.add_argument('--source-sha', default=os.environ.get('GITHUB_SHA', ''))
    parser.add_argument('--source-run-id', default=os.environ.get('GITHUB_RUN_ID', ''))
    parser.add_argument(
        '--soniox-alert-only',
        action='store_true',
        help='apply only omi-batch-soniox-daily-hours and capture its inverse',
    )
    parser.add_argument('--lint', action='store_true')
    parser.add_argument('--regenerate', action='store_true', help='offline: rebuild combined export from split sources')
    parser.add_argument('--probe-datasources', action='store_true', help='read-only canary queries through Grafana')
    parser.add_argument(
        '--scope',
        help='apply or check only the named reviewed scope from backend/charts/monitoring/provisioning-scopes.json',
    )
    parser.add_argument('--redis-pilot-url', help='read-only Redis pilot rule and dedicated contact check')
    parser.add_argument('--redis-pilot-alias-host', action='append', default=[], help='reviewed relay ingress alias')
    args = parser.parse_args()
    try:
        if args.prepare_soniox_alert and args.apply_soniox_alert:
            raise ValueError('prepare and apply Soniox alert modes are separate steps')
        soniox_stage = args.prepare_soniox_alert or args.apply_soniox_alert
        if soniox_stage and (
            not args.soniox_alert_only
            or args.backup_file is None
            or args.apply
            or args.probe_datasources
            or args.lint
            or args.regenerate
            or args.redis_pilot_url is not None
            or args.scope is not None
        ):
            raise ValueError('Soniox prepare/apply requires its scoped mode and --backup-file only')
        if args.redis_pilot_alias_host and args.redis_pilot_url is None:
            raise ValueError('--redis-pilot-alias-host requires --redis-pilot-url')
        if args.redis_pilot_url is not None and (
            args.apply
            or args.backup_file
            or args.regenerate
            or args.lint
            or args.probe_datasources
            or args.soniox_alert_only
            or args.scope is not None
        ):
            raise ValueError('--redis-pilot-url is a standalone read-only check')
        if args.regenerate:
            if args.apply or args.backup_file or args.probe_datasources or args.scope:
                raise ValueError('regeneration is offline only')
            regenerate_export(args.rules)
            print(f'Regenerated {len(load_rules(args.rules))} combined/split alert definitions')
            return 0
        all_rules = load_rules(args.rules)
        rules = select_rules(all_rules, soniox_alert_only=args.soniox_alert_only)
        if soniox_stage:
            token = os.environ.get(args.token_env, '').strip()
            if not token:
                raise ValueError(f'{args.token_env} is empty')
            api = Grafana(args.grafana_url, token)
            if args.prepare_soniox_alert:
                prepare_soniox_alert(
                    api,
                    rules,
                    all_rules,
                    args.backup_file,
                    source_sha=args.source_sha,
                    source_run_id=args.source_run_id,
                )
                print('Prepared the legacy Soniox alert preimage; no Grafana write occurred')
            else:
                snapshot = load_soniox_snapshot(args.backup_file, args.source_sha, args.source_run_id)
                print(
                    'WARNING: legacy Grafana provisioning writes are unconditional; the immediate '
                    'pre-write drift check and read-back do not close the concurrent-edit window.'
                )
                apply_soniox_snapshot(api, snapshot, rules[SONIOX_DAILY_HOURS_UID])
                print('Applied and verified the Soniox alert through the legacy provisioning API')
            return 0
        if (
            args.soniox_alert_only
            and args.apply
            and (
                not re.fullmatch(r'[0-9a-f]{40}', args.source_sha)
                or not re.fullmatch(r'[1-9][0-9]*', args.source_run_id)
            )
        ):
            raise ValueError('Soniox-only apply requires a full source SHA and GitHub run ID')
        if args.probe_datasources and (args.lint or args.apply or args.backup_file or args.scope is not None):
            raise ValueError('datasource probes are read-only and cannot be combined with other modes')
        if args.lint:
            # Offline: every scope must resolve against the real trees and the
            # full committed export, so a renamed source or stale UID fails CI.
            # The Soniox-only mode still narrows `rules`, so validate scopes
            # against the whole export rather than that dispatch's subset.
            scopes = monitoring_scope.load()
            for scope in scopes.values():
                scoped_rules(all_rules, scope)
            print(
                f'Validated {len(rules)} combined/split production alert definitions '
                f'and {len(scopes)} monitoring scope(s)'
            )
            return 0
        if args.soniox_alert_only and args.apply:
            raise ValueError('Soniox alert writes require --prepare-soniox-alert then --apply-soniox-alert')
        if args.apply != (args.backup_file is not None):
            raise ValueError('--apply requires --backup-file; backup is forbidden for read-only checks')
        token = os.environ.get(args.token_env, '').strip()
        if not token:
            raise ValueError(f'{args.token_env} is empty')
        api = Grafana(args.grafana_url, token)
        selected = scoped_rules(rules, monitoring_scope.resolve(args.scope)) if args.scope else None
        desired = selected if selected is not None else rules
        if selected is not None:
            print(f'SCOPE {args.scope}: {len(selected)} rule(s): {",".join(selected)}')
        # A scoped run never writes the datasource canaries, so its prerequisite
        # check reads the committed export rather than the scope subset.
        canaries = {uid: rules[uid] for uid in CANARY_UIDS if uid in rules} if selected is not None else None
        if args.redis_pilot_url is not None:
            differences = check_redis_pilot(api, rules, args.redis_pilot_url, tuple(args.redis_pilot_alias_host))
        elif args.probe_datasources:
            differences = probe_datasources(api, rules)
        else:
            differences = reconcile(
                api,
                desired,
                backup=args.backup_file,
                scope=args.scope,
                source_sha=args.source_sha,
                source_run_id=args.source_run_id,
                soniox_alert_only=args.soniox_alert_only,
                canary_rules=canaries if canaries is not None else (all_rules if args.soniox_alert_only else None),
            )
        for difference in differences:
            print('DRIFT ' + difference)
        if differences:
            return 1
        if args.redis_pilot_url is not None:
            print('Verified Redis pilot rule and dedicated webhook')
            return 0
        if args.probe_datasources:
            print('Canary query probes passed')
        elif args.scope:
            print(f'Verified {len(desired)} {args.scope}-scoped production alert definitions; no drift')
        elif not args.apply:
            print(f'Verified {len(rules) - int(REDIS_PAGER_UID in rules)} bulk-managed alert definitions; no drift')
        return 0
    except (ValueError, OSError):
        # Do not expose API bodies, credentials, annotations, or local file contents.
        exc = sys.exc_info()[1]
        print(f'FAIL: {exc}' if isinstance(exc, ValueError) else 'FAIL: local file operation failed', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
