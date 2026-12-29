"""Original producer proof in off mode, plus the opt-in lease predicate matrix."""

from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path

import pytest

from utils.batch_pipeline import record_producer_proof as proof


def inventory(items):
    return {'kind': 'List', 'apiVersion': 'v1', 'metadata': {'resourceVersion': '1'}, 'items': items}


def pod(name, start, *, namespace='prod-omi-backend', extra_start=None):
    starts = [start] if extra_start is None else [start, extra_start]
    return {
        'metadata': {'name': name, 'namespace': namespace, 'labels': {'app.kubernetes.io/name': 'pusher'}},
        'status': {
            'containerStatuses': [
                {'state': {'running': {'startedAt': datetime.fromtimestamp(s, timezone.utc).isoformat()}}}
                for s in starts
            ]
        },
    }


@pytest.fixture
def load(tmp_path, monkeypatch):
    monkeypatch.setattr(proof.time, 'time', lambda: 1000)

    def read(items):
        path = tmp_path / 'pods.json'
        path.write_text(json.dumps(inventory(items)))
        return proof.load_pusher_pod_proof(path, datetime.fromtimestamp(999, timezone.utc).isoformat())

    return read


def test_absent_pod_and_later_container_start_prove_dead(load):
    token = {'t': {'pod': 'old', 'process_started_at': 900}}
    assert proof.producer_tokens_dead(token, load([]))
    assert proof.producer_tokens_dead(token, load([pod('old', 950)]))
    assert not proof.producer_tokens_dead(token, load([pod('old', 800)]))
    assert not proof.producer_tokens_dead(token, load([pod('old', 900)]))
    # btime integer seconds and start ticks can place the stored process epoch
    # before its live container's timestamp. That is not a restart proof.
    assert not proof.producer_tokens_dead(token, load([pod('old', 900.75)]))
    assert not proof.producer_tokens_dead(token, load([pod('old', 902)]))
    assert proof.producer_tokens_dead(token, load([pod('old', 902.01)]))
    assert not proof.producer_tokens_dead(token, load([pod('old', 950, extra_start=800)]))


def test_live_or_unknown_identity_never_uses_stoppage_fallback(load):
    current = load([pod('live', 800)])
    assert not proof.producer_tokens_dead(
        {'t': {'pod': 'live', 'process_started_at': 900}}, current, producers_stopped=True
    )
    for value in (
        {},
        False,
        'unknown',
        {'pod': '', 'process_started_at': 900},
        {'pod': 'old', 'process_started_at': float('nan')},
        {'pod': 'new', 'process_started_at': 1000},
    ):
        assert not proof.producer_tokens_dead({'t': value}, current, producers_stopped=True)
    assert not proof.producer_tokens_dead(
        {'t': {'pod': 'old', 'process_started_at': 900}}, None, producers_stopped=True
    )


def test_legacy_fallback_is_explicit_and_all_tokens_must_qualify(load):
    assert not proof.producer_tokens_dead({'old': True}, None)
    assert proof.producer_tokens_dead({'old': True}, None, producers_stopped=True)
    mixed = {'old': True, 'known': {'pod': 'live', 'process_started_at': 900}}
    assert not proof.producer_tokens_dead(mixed, load([pod('live', 800)]), producers_stopped=True)
    assert proof.producer_tokens_dead(mixed, load([]), producers_stopped=True)


def test_missing_or_unready_running_state_is_unknown(load):
    item = pod('old', 800)
    item['status'] = {}
    assert not proof.producer_tokens_dead({'t': {'pod': 'old', 'process_started_at': 900}}, load([item]))


@pytest.mark.parametrize('kind', ['List', 'PodList'])
def test_authoritative_api_and_kubectl_list_forms_are_accepted(tmp_path, monkeypatch, kind):
    monkeypatch.setattr(proof.time, 'time', lambda: 1000)
    raw = {**inventory([]), 'kind': kind}
    path = tmp_path / 'pods.json'
    path.write_text(json.dumps(raw))
    assert proof.load_pusher_pod_proof(path, datetime.fromtimestamp(999, timezone.utc).isoformat())['pods'] == {}
    with pytest.raises(ValueError):
        proof.load_pusher_pod_proof(path, datetime.fromtimestamp(999, timezone.utc).replace(tzinfo=None).isoformat())


def test_file_and_freshness_are_bound_and_wrong_scope_refuses(load, monkeypatch):
    first = load([])
    other = load([pod('other', 800)])
    assert first['file_sha256'] != other['file_sha256']
    with pytest.raises(ValueError):
        load([pod('old', 800, namespace='other')])
    monkeypatch.setattr(proof.time, 'time', lambda: 1400)
    assert not proof.producer_tokens_dead({'t': {'pod': 'old', 'process_started_at': 900}}, first)


def test_absence_inventory_must_postdate_process_start_uncertainty(load):
    assert not proof.producer_tokens_dead({'t': {'pod': 'new', 'process_started_at': 998}}, load([]))


def test_abandoned_token_is_dead_without_pod_proof_but_reconnect_is_live(load):
    abandoned = {'pod': 'live', 'process_started_at': 900, 'abandoned_at': 950}
    current = load([pod('live', 800)])
    assert proof.producer_tokens_dead({'old': abandoned}, current)
    assert proof.producer_tokens_dead({'old': abandoned}, None)
    assert proof.producer_tokens_dead({'old': abandoned}, {**current, 'captured_at': 1})
    assert not proof.producer_tokens_dead(
        {'old': abandoned, 'new': {'pod': 'live', 'process_started_at': 900}}, current
    )


@pytest.mark.parametrize('abandoned', [None, True, '950', float('nan'), float('inf'), 899])
def test_malformed_abandon_attestation_never_proves_dead(load, abandoned):
    token = {'t': {'pod': 'live', 'process_started_at': 900, 'abandoned_at': abandoned}}
    assert not proof.producer_tokens_dead(token, load([pod('live', 800)]))
    assert not proof.producer_tokens_dead(token, None)


@pytest.mark.parametrize('raw', [{}, {'kind': 'List', 'apiVersion': 'v1', 'items': []}])
def test_malformed_list_refuses(tmp_path, monkeypatch, raw):
    monkeypatch.setattr(proof.time, 'time', lambda: 1000)
    path = tmp_path / 'pods.json'
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError):
        proof.load_pusher_pod_proof(path, datetime.fromtimestamp(999, timezone.utc).isoformat())


@pytest.mark.parametrize(
    'expiry,signal,dead',
    [
        (999, 1, False),  # heartbeat still inside 3600s
        (999, -3000, False),  # invalid epoch
        (999, 500, False),
        (1000, 1, False),  # strict boundary
    ],
)
def test_lease_needs_both_deadlines_load_safe(load, monkeypatch, expiry, signal, dead):
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'serve')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT', '100')
    token = {
        't': {
            'pod': 'live',
            'process_started_at': 900,
            'last_signal_at': signal,
            'lease_expires_at': expiry,
            'signal_source': 'frames',
        }
    }
    assert proof.producer_tokens_dead(token, load([pod('live', 800)]), uid='synthetic') is dead


@pytest.mark.parametrize(
    'change',
    [
        {},
        {'lease_expires_at': 9999},
        {'last_signal_at': 9000},
        {'lease_expires_at': float('nan')},
        {'last_signal_at': True},
        {'lease_expires_at': 6401},
    ],
)
def test_three_quiet_clocks_and_malformed_fields(monkeypatch, change):
    monkeypatch.setattr(proof.time, 'time', lambda: 10000)
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'serve')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT', '100')
    value = {
        'pod': 'live',
        'process_started_at': 100,
        'last_signal_at': 1,
        'lease_expires_at': 3601,
        'signal_source': 'custody_append',
        **change,
    }
    expected = change in ({}, {'lease_expires_at': 9999}, {'lease_expires_at': 6401})
    assert proof.producer_tokens_dead({'s': value}, None, uid='synthetic') is expected


# Contract 2 (pushd custody C0, SCA-8610): engine-tagged tokens and reader-recorded coverage.


def engine_pod(name, start, engine):
    item = pod(name, start)
    item['metadata']['labels']['app.kubernetes.io/name'] = engine
    return item


@pytest.fixture
def queried(monkeypatch):
    monkeypatch.setattr(proof.time, 'time', lambda: 1000)

    def read(items, coverage=proof.DUAL_COVERAGE):
        payload = json.dumps(inventory(items)).encode()
        return proof.parse_queried_pod_proof(payload, datetime.fromtimestamp(999, timezone.utc).isoformat(), coverage)

    return read


PUSHD = {'pod': 'pushd-a', 'process_started_at': 900, 'producer_engine': 'pushd'}


def test_live_pushd_token_held_under_legacy_pusher_only_proof(queried):
    assert not proof.producer_tokens_dead({'t': PUSHD}, queried([], proof.DEFAULT_COVERAGE))


def test_live_pushd_token_held_under_file_proof(load):
    assert not proof.producer_tokens_dead({'t': PUSHD}, load([]))


def test_empty_dual_label_list_proves_pushd_pod_dead(queried):
    assert proof.producer_tokens_dead({'t': PUSHD, 'p': {'pod': 'pusher-a', 'process_started_at': 900}}, queried([]))


def test_partial_dual_list_with_continue_raises(monkeypatch):
    monkeypatch.setattr(proof.time, 'time', lambda: 1000)
    raw = {**inventory([]), 'metadata': {'resourceVersion': '1', 'continue': 'next'}}
    with pytest.raises(ValueError):
        proof.parse_queried_pod_proof(
            json.dumps(raw).encode(), datetime.fromtimestamp(999, timezone.utc).isoformat(), proof.DUAL_COVERAGE
        )


def test_stale_or_foreign_dual_proof_holds_pushd(queried, monkeypatch):
    fresh = queried([])
    assert not proof.producer_tokens_dead({'t': PUSHD}, {**fresh, 'captured_at': 999 - 301})
    assert not proof.producer_tokens_dead({'t': PUSHD}, {**fresh, 'namespace': 'dev-omi-backend'})


def test_restarted_pushd_pod_proves_old_token_dead(queried):
    assert proof.producer_tokens_dead({'t': PUSHD}, queried([engine_pod('pushd-a', 950, 'pushd')]))
    assert not proof.producer_tokens_dead({'t': PUSHD}, queried([engine_pod('pushd-a', 902, 'pushd')]))


def test_live_pushd_pod_listed_holds(queried):
    assert not proof.producer_tokens_dead({'t': PUSHD}, queried([engine_pod('pushd-a', 900, 'pushd')]))


def test_mixed_engine_tokens_seal_only_when_both_proven(queried):
    tokens = {'d': PUSHD, 'p': {'pod': 'pusher-a', 'process_started_at': 900}}
    assert not proof.producer_tokens_dead(tokens, queried([pod('pusher-a', 900)]))
    assert not proof.producer_tokens_dead(tokens, queried([engine_pod('pushd-a', 900, 'pushd')]))
    assert proof.producer_tokens_dead(tokens, queried([]))


@pytest.mark.parametrize('engine', ['other', '', None, 'PUSHD'])
def test_unknown_engine_value_holds(queried, engine):
    token = {**PUSHD, 'producer_engine': engine}
    assert not proof.producer_tokens_dead({'t': token}, queried([]))
    assert not proof.producer_tokens_dead({'t': {**token, 'abandoned_at': 950}}, None)


def test_forged_coverage_dict_is_held(queried):
    forged = {**{k: v for k, v in queried([]).items() if k != 'coverage'}, 'coverage': proof.DUAL_COVERAGE}
    assert not proof.producer_tokens_dead({'t': PUSHD}, forged)
    assert proof.producer_tokens_dead({'t': {**PUSHD, 'producer_engine': 'pusher', 'pod': 'gone'}}, forged)


def test_abandoned_pushd_token_is_dead_without_proof():
    assert proof.producer_tokens_dead({'t': {**PUSHD, 'abandoned_at': 950}}, None)


def test_dual_parser_refuses_an_unlisted_engine_and_legacy_parser_stays_pusher_only(queried, load):
    with pytest.raises(ValueError):
        queried([engine_pod('other-a', 900, 'other')])
    with pytest.raises(ValueError):
        load([engine_pod('pushd-a', 900, 'pushd')])
    assert 'coverage' not in load([])


@pytest.mark.parametrize(
    'value, coverage',
    [('', proof.DEFAULT_COVERAGE), ('pusher', proof.DEFAULT_COVERAGE), (' pusher , pushd ', proof.DUAL_COVERAGE)],
)
def test_coverage_key_parses_only_the_two_staged_values(value, coverage):
    assert proof.producer_proof_coverage(value) == coverage


@pytest.mark.parametrize('value', ['pushd', 'pusher,pushd,other', 'all'])
def test_coverage_key_typo_refuses(value):
    with pytest.raises(ValueError):
        proof.producer_proof_coverage(value)


def test_selector_is_todays_query_by_default_and_one_dual_list_otherwise():
    assert proof.pod_selector(proof.DEFAULT_COVERAGE) == 'app.kubernetes.io/name=pusher'
    assert proof.pod_selector(proof.DUAL_COVERAGE) == 'app.kubernetes.io/name in (pusher,pushd)'


def test_pre_c0_predicate_seals_live_pushd_token(monkeypatch):
    """The hazard C0 closes: the vendored pre-C0 predicate kills a live pushd token by absence."""
    path = Path(__file__).resolve().parent / 'fixtures' / 'record_producer_proof_pre_c0.py'
    spec = importlib.util.spec_from_file_location('record_producer_proof_pre_c0', path)
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)
    monkeypatch.setattr(legacy.time, 'time', lambda: 1000)
    pusher_only = legacy.parse_pusher_pod_proof(
        json.dumps(inventory([])).encode(), datetime.fromtimestamp(999, timezone.utc).isoformat()
    )
    assert legacy.producer_tokens_dead({'t': PUSHD}, pusher_only)
    assert not proof.producer_tokens_dead({'t': PUSHD}, pusher_only)
