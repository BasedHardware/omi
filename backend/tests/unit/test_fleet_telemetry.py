"""Fleet telemetry schema, validation and authentication hooks."""

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from config.fleet_telemetry import FleetValidationError, ROOT, max_series, registry, validate_summary
from utils.other import endpoints
from starlette.requests import Request
from unittest.mock import Mock
from scripts.generate_fleet_schema import schema


def summary():
    end = datetime.now(timezone.utc)
    return {
        'schema_version': 1,
        'platform': 'ios',
        'build_channel': 'stable',
        'app_version': '1.2.3',
        'window_start': (end - timedelta(minutes=15)).isoformat(),
        'window_end': end.isoformat(),
        'counters': [{'event': 'Device Connected', 'outcome': 'observed', 'count': 7}],
        'histograms': [],
    }


def histogram():
    name, spec = next(iter(registry()['histograms'].items()))
    return {'name': name, 'buckets': [{'le': edge, 'count': i + 1} for i, edge in enumerate(spec['buckets'])]}


def test_cardinality_and_generated_contract():
    assert json.loads((ROOT / 'fleet_schema.json').read_text()) == schema(registry())
    assert len(registry()['sync_backlog']['builds']) <= 6
    assert max_series() == 9330
    assert max_series() < 10_000
    assert not set(registry()['server_observed_events']) & set(registry()['events'])


@pytest.mark.parametrize(
    'change,reason',
    [
        (lambda p: p.update(uid='bad'), 'invalid_schema'),
        (lambda p: p.update(platform='unbounded'), 'invalid_schema'),
        (lambda p: p.update(build_channel='user-generated'), 'invalid_schema'),
        (lambda p: p.update(schema_version=True), 'invalid_schema'),
        (lambda p: p['counters'][0].update(event='unknown'), 'unknown_event'),
        (lambda p: p['counters'][0].update(event='Recording Upload Started'), 'unknown_event'),
        (lambda p: p['counters'][0].update(outcome='raw error'), 'unknown_outcome'),
        (lambda p: p['counters'][0].update(count=-1), 'invalid_schema'),
        (lambda p: p['counters'][0].update(count=True), 'invalid_schema'),
        (lambda p: p['counters'][0].update(count=1.5), 'invalid_schema'),
        (lambda p: p['counters'][0].update(count=1_000_001), 'invalid_schema'),
        (lambda p: p['counters'].append(copy.deepcopy(p['counters'][0])), 'invalid_schema'),
        (lambda p: p.update(window_start=p['window_end']), 'invalid_window'),
        (lambda p: p.update(window_end='2026-10-15T00:00:00'), 'invalid_schema'),
        (lambda p: p.update(window_end=p['window_end'].replace('T', 'X')), 'invalid_schema'),
        (lambda p: p.update(window_end=p['window_end'].replace('+00:00', '+00:99')), 'invalid_schema'),
        (lambda p: p['histograms'].append({'name': 'raw', 'buckets': []}), 'unknown_histogram'),
    ],
)
def test_strict_rejection(change, reason):
    payload = summary()
    change(payload)
    with pytest.raises(FleetValidationError, match=reason):
        validate_summary(payload)


def test_window_age_duration_and_future_limits():
    now = datetime.now(timezone.utc)
    for start, end in [
        (now - timedelta(days=2), now),
        (now - timedelta(hours=2), now),
        (now, now + timedelta(minutes=10)),
    ]:
        payload = summary()
        payload.update(window_start=start.isoformat(), window_end=end.isoformat())
        with pytest.raises(FleetValidationError, match='invalid_window'):
            validate_summary(payload, now=now)


def backlog_summary():
    end = datetime.now(timezone.utc)
    start = end.replace(minute=0, second=0, microsecond=0)
    return {
        **summary(),
        'window_start': start.isoformat(),
        'window_end': (start + timedelta(microseconds=1)).isoformat(),
        'counters': [],
        'sync_backlog': {
            'on_phone_audio_seconds': 0,
            'awaiting_server_audio_seconds': 180,
            'oldest_awaiting_server_age_seconds': 21600,
            'on_device_bytes': 0,
            'ring': {
                'drain_cohort': 'holdout',
                'fw_band': 'ge_3_0_20',
                'fill_ratio': 0.5,
                'full_observed': 0,
                'net_drain_packets_per_second': -4,
                'passes': {'abandoned': 1},
            },
        },
    }


@pytest.mark.parametrize(
    'files',
    [{'file_key': 1}, {'stopped_unknown': -1}, {'stopped_unknown': 1.5}, {'stopped_unknown': True}, [], None]
    + [{'daily_retry': 100_001}],
)
def test_upload_files_reject_anything_but_registered_counts(files):
    payload = {**backlog_summary(), 'sync_backlog': {'upload_files': files}}
    with pytest.raises(FleetValidationError, match='invalid_schema'):
        validate_summary(payload)


@pytest.mark.parametrize(
    'change',
    [
        lambda p: p.update(platform='macos'),
        lambda p: p.update(build_channel='dev'),
        lambda p: p['sync_backlog'].update(on_phone_audio_seconds=float('inf')),
        lambda p: p['sync_backlog'].update(on_phone_audio_seconds=-1),
        lambda p: p['sync_backlog'].update(uid='private'),
        lambda p: p['sync_backlog'].pop('ring'),
        lambda p: p['sync_backlog']['ring'].update(drain_cohort='other'),
        lambda p: p['sync_backlog']['ring'].update(full_observed=True),
        lambda p: p['sync_backlog']['ring'].update(fill_ratio=1.1),
    ],
)
def test_fleet_snapshot_rejects_invalid_shapes(change):
    payload = backlog_summary()
    change(payload)
    with pytest.raises(FleetValidationError, match='invalid_schema'):
        validate_summary(payload)


def test_fleet_auth_preserves_security_without_registration_or_recovery(monkeypatch):
    monkeypatch.setattr(endpoints, 'verify_token', lambda token, **_: 'synthetic-local-user')
    hooks = {}
    for name in (
        'enforce_account_deletion_http_access',
        '_enforce_cutover_http_if_request',
        'validate_byok_request',
        'record_user_platform',
        'record_client_device',
        '_recover_locked_content_if_request',
    ):
        hooks[name] = Mock()
        monkeypatch.setattr(endpoints, name, hooks[name])
    request = Request({'type': 'http', 'path': '/v1/telemetry/fleet', 'headers': [], 'query_string': b''})
    assert endpoints.get_current_user_uid(authorization='Bearer local-token', request=request) == 'synthetic-local-user'
    for name in (
        'enforce_account_deletion_http_access',
        '_enforce_cutover_http_if_request',
        'validate_byok_request',
    ):
        hooks[name].assert_called_once()
    for name in ('record_user_platform', 'record_client_device', '_recover_locked_content_if_request'):
        hooks[name].assert_not_called()
