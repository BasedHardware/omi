"""Omi flag store: evaluation, snapshot refresh/fallback, /v1/flags, proactivity_v2 source switch, CLI rules."""

import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from posthog.feature_flags import _hash as posthog_hash

from config.proactivity_v2 import ProactivityDenied
from config.refused_flag_rules import REFUSED_FLAG_RULES, RefusedFlagRuleError
from routers import omi_flags as flags_router
from database import omi_flags as omi_flags_store
from scripts import omi_flags as cli
from utils import omi_flags, proactivity_flags
from utils.omi_flag_metrics import OMI_FLAG_DUAL_READ_TOTAL
from utils.other.endpoints import get_current_user_uid


@pytest.mark.parametrize('database', [None, ' ', ' (default) '])
def test_production_flag_store_requires_a_named_database(monkeypatch, database):
    monkeypatch.setenv('OMI_FLAGS_FIRESTORE_PROJECT', 'based-hardware')
    monkeypatch.delenv('OMI_FLAGS_FIRESTORE_DATABASE', raising=False)
    if database is not None:
        monkeypatch.setenv('OMI_FLAGS_FIRESTORE_DATABASE', database)
    client = Mock()
    monkeypatch.setattr(omi_flags_store.firestore, 'Client', client)

    assert omi_flags_store.store_target() == ('based-hardware', '(default)')
    with pytest.raises(RuntimeError, match='OMI_FLAGS_FIRESTORE_DATABASE'):
        omi_flags_store.flags_client()
    client.assert_not_called()


@pytest.mark.parametrize(
    'project, database, expected',
    [('based-hardware', 'omi-flags', 'omi-flags'), ('flags-dev', '', '(default)')],
)
def test_flag_store_connects_to_its_configured_target(monkeypatch, project, database, expected):
    monkeypatch.setenv('OMI_FLAGS_FIRESTORE_PROJECT', project)
    monkeypatch.setenv('OMI_FLAGS_FIRESTORE_DATABASE', database)
    client = Mock()
    monkeypatch.setattr(omi_flags_store, '_client_for', client)

    assert omi_flags_store.flags_client() is client.return_value
    client.assert_called_once_with(project, expected)


def rule(key='k', **doc):
    return omi_flags.FlagRule.from_doc(key, {'active': True, 'rollout_percentage': 100, **doc})


class FakeStore:
    def __init__(self, version=1, docs=None):
        self.version = version
        self.docs = docs or {}
        self.redis = None
        self.fail = False
        self.reads = 0
        self.configured = True
        self.client_error = None

    def store_target(self):
        return ('flags-project', '(default)') if self.configured else None

    def flags_client(self):
        if self.client_error:
            raise self.client_error
        return object() if self.configured else None

    def read_version(self, _client):
        if self.fail:
            raise TimeoutError('slow store')
        return self.version

    def read_all(self, _client):
        if self.fail:
            raise TimeoutError('slow store')
        self.reads += 1
        return self.version, dict(self.docs)

    def read_redis_version(self):
        return self.redis


@pytest.fixture
def store(monkeypatch):
    fake = FakeStore(docs={'proactivity_v2': {'active': True, 'rollout_percentage': 100, 'surfaces': ['backend']}})
    now = [1000.0]
    monkeypatch.setattr(omi_flags, 'store', fake)
    monkeypatch.setattr(omi_flags, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(omi_flags, '_cache', omi_flags._SnapshotCache())
    fake.now = now
    return fake


def test_rollout_hash_matches_posthog_so_imported_cohorts_do_not_move():
    for uid in ('uid-a', 'uid-b', 'Zx81'):
        assert omi_flags.rollout_hash('screen_activity_lossless_sync', uid) == posthog_hash(
            'screen_activity_lossless_sync', uid
        )


def test_evaluate_kill_deny_allow_and_percentage():
    assert omi_flags.evaluate(rule(active=False), 'u') == omi_flags.Resolved(False)
    assert omi_flags.evaluate(rule(deny_uids=['u']), 'u').enabled is False
    assert omi_flags.evaluate(rule(rollout_percentage=0, allow_uids=['u']), 'u').enabled is True
    assert omi_flags.evaluate(rule(rollout_percentage=0), 'u').enabled is False
    uids = [f'u{i}' for i in range(2000)]
    share = sum(omi_flags.evaluate(rule(rollout_percentage=25), u).enabled for u in uids) / len(uids)
    assert 0.2 < share < 0.3


def test_variant_and_payload_only_when_on():
    on = rule(variant='b', payload='{"x": 1}')
    assert omi_flags.evaluate(on, 'u') == omi_flags.Resolved(True, 'b', '{"x": 1}')
    off = rule(variant='b', payload='{"x": 1}', active=False)
    assert omi_flags.evaluate(off, 'u') == omi_flags.Resolved(False)


def test_uid_payload_replaces_the_payload_of_an_admitted_account_only():
    own = {'uid_payloads': {'u': '{"n":2}', 'bad': 3}, 'payload': '{"n":1}'}
    everyone = rule(rollout_percentage=100, **own)
    assert omi_flags.evaluate(everyone, 'u').payload == '{"n":2}'
    assert omi_flags.evaluate(everyone, 'other').payload == '{"n":1}'
    assert omi_flags.evaluate(everyone, 'bad').payload == '{"n":1}'
    assert omi_flags.evaluate(rule(rollout_percentage=0, **own), 'u') == omi_flags.Resolved(False)
    assert omi_flags.evaluate(rule(rollout_percentage=100, deny_uids=['u'], **own), 'u') == omi_flags.Resolved(False)
    assert omi_flags.evaluate(rule(rollout_percentage=100, uid_payloads='x', payload='{}'), 'u').payload == '{}'


@pytest.mark.parametrize(
    'surfaces, stored, options, expected',
    [
        (['mobile'], {}, ['--uid-payload', 'u', '{"n":2}'], {'u': '{"n":2}'}),
        (['mobile'], {'u': '{"n":2}'}, ['--payload', '{"n":3}'], {'u': '{"n":2}'}),
        (['mobile'], {'u': '{"n":2}', 'v': '{}'}, ['--no-uid-payload', 'u'], {'v': '{}'}),
        (['mobile'], {'u': '{}'}, ['--no-uid-payload', 'u'], {}),
        (['backend', 'mobile'], {}, ['--uid-payload', 'u', '{}'], None),
        (['mobile'], {}, ['--uid-payload', 'u', '{'], None),
    ],
)
def test_set_writes_keeps_and_drops_a_uid_payload(monkeypatch, surfaces, stored, options, expected):
    current = {'active': True, 'rollout_percentage': 100, 'payload': '{"n":1}', 'uid_payloads': stored}
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': {'lifecycle': 'rollout', 'surfaces': surfaces}})
    monkeypatch.setattr(cli, '_client', lambda _args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda _client: (1, {'k': current}))
    written = []
    monkeypatch.setattr(cli, '_write', lambda _client, _key, new, _reason, *, expected: written.append(new))
    command = ['set', 'k', *options, '--reason', 'one account', '--yes']
    if expected is None:
        assert cli.main(command) == 2
        assert not written
        return
    assert cli.main(command) == 0
    assert written[0].get('uid_payloads', {}) == expected
    assert ('uid_payloads' in written[0]) == bool(expected)
    assert written[0]['rollout_percentage'] == 100


@pytest.mark.parametrize('platform', ['ios', 'android', None, 'macos'])
def test_empty_platforms_preserve_legacy_evaluation(platform):
    legacy = rule(rollout_percentage=5, variant='b', payload='{}', allow_uids=['allow'], deny_uids=['deny'])
    explicit_empty = rule(
        rollout_percentage=5, variant='b', payload='{}', allow_uids=['allow'], deny_uids=['deny'], platforms=[]
    )
    for uid in ('allow', 'deny', *(f'preview-{n}' for n in range(100))):
        assert omi_flags.evaluate(explicit_empty, uid, platform) == omi_flags.evaluate(legacy, uid)


@pytest.mark.parametrize('platform,enabled', [('ios', True), ('android', False), (None, False), ('macos', False)])
def test_evaluate_ios_target_and_uid_overrides(platform, enabled):
    targeted = rule(platforms=['ios'], allow_uids=['allowed', 'denied'], deny_uids=['denied'])
    canary = rule(platforms=['ios'], rollout_percentage=0, allow_uids=['allowed'])
    assert omi_flags.evaluate(targeted, 'bucketed', platform).enabled is enabled
    assert omi_flags.evaluate(targeted, 'denied', platform) == omi_flags.Resolved(False)
    assert omi_flags.evaluate(canary, 'allowed', platform).enabled is enabled
    assert omi_flags.evaluate(canary, 'bucketed', platform) == omi_flags.Resolved(False)


@pytest.mark.parametrize('platforms', [['windows'], ['IOS'], ['ios', None], 'ios', None])
def test_invalid_platforms_rejected_before_parsing_or_writing(platforms):
    with pytest.raises(ValueError, match='platforms'):
        rule(platforms=platforms)
    with pytest.raises(ValueError, match='platforms'):
        cli.merge_rule({'platforms': platforms}, ENTRY, {})
    client = Mock()
    with pytest.raises(ValueError, match='platforms'):
        omi_flags_store.write_rule(client, 'k', {'platforms': platforms}, actor='t', reason='r')
    assert not client.mock_calls


def test_from_doc_clamps_and_ignores_garbage():
    parsed = omi_flags.FlagRule.from_doc('k', {'active': 'true', 'rollout_percentage': 250, 'variant': 3})
    assert parsed.active is False and parsed.rollout_percentage == 100 and parsed.variant is None


def test_unconfigured_store_resolves_none(store):
    store.configured = False
    assert omi_flags.resolve('proactivity_v2', 'u') is None
    assert omi_flags.resolve_surface('u', 'macos') == (None, {})


def test_absent_key_is_none_so_callers_keep_their_source(store):
    assert omi_flags.resolve('not-migrated', 'u') is None
    assert omi_flags.resolve('proactivity_v2', 'u') == omi_flags.Resolved(True)


def test_superwall_layer_reserves_enrolled_accounts_on_any_platform(store):
    key = omi_flags.SUPERWALL_PAYWALL_FLAG_KEY
    assert not omi_flags.in_superwall_paywall_layer('u'), 'no rule reserves nobody'

    store.docs[key] = {'active': False, 'rollout_percentage': 100, 'surfaces': ['mobile', 'backend']}
    store.version += 1
    omi_flags._cache.reset()
    assert not omi_flags.in_superwall_paywall_layer('u'), 'an inactive rule reserves nobody'

    # An iOS-only rule still reserves the account on the server, which reads without a platform.
    store.docs[key] = {
        'active': True,
        'rollout_percentage': 100,
        'platforms': ['ios'],
        'deny_uids': ['denied'],
        'surfaces': ['mobile', 'backend'],
    }
    store.version += 1
    omi_flags._cache.reset()
    assert omi_flags.in_superwall_paywall_layer('u')
    assert not omi_flags.in_superwall_paywall_layer('denied')


def test_superwall_layer_follows_the_rollout_bucket(store):
    key = omi_flags.SUPERWALL_PAYWALL_FLAG_KEY
    store.docs[key] = {'active': True, 'rollout_percentage': 50, 'surfaces': ['mobile', 'backend']}
    store.version += 1
    omi_flags._cache.reset()
    uids = [f'user-{i}' for i in range(2000)]
    reserved = [uid for uid in uids if omi_flags.in_superwall_paywall_layer(uid)]
    assert 900 < len(reserved) < 1100
    assert all(omi_flags.rollout_hash(key, uid) < 0.5 for uid in reserved)


def test_superwall_paywall_enrollment_honours_the_platform_limit(store):
    key = omi_flags.SUPERWALL_PAYWALL_FLAG_KEY
    assert not omi_flags.shows_superwall_paywall('u', 'ios'), 'no rule enrolls nobody'

    store.docs[key] = {
        'active': True,
        'rollout_percentage': 100,
        'platforms': ['ios'],
        'deny_uids': ['denied'],
        'surfaces': ['mobile', 'backend'],
    }
    store.version += 1
    omi_flags._cache.reset()
    assert omi_flags.shows_superwall_paywall('u', 'ios')
    assert not omi_flags.shows_superwall_paywall('denied', 'ios')
    for platform in ('android', None, '', 'web', 'macos', 'iOS'):
        assert not omi_flags.shows_superwall_paywall('u', platform), platform
        assert omi_flags.in_superwall_paywall_layer('u'), 'the reservation still ignores the platform'

    # Without a platform limit both phones are enrolled, and a request that names no phone still is not.
    store.docs[key] = {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile', 'backend']}
    store.version += 1
    omi_flags._cache.reset()
    assert omi_flags.shows_superwall_paywall('u', 'ios') and omi_flags.shows_superwall_paywall('u', 'android')
    assert not omi_flags.shows_superwall_paywall('u', None) and not omi_flags.shows_superwall_paywall('u', 'web')


def test_superwall_paywall_enrollment_is_a_subset_of_the_reservation(store):
    key = omi_flags.SUPERWALL_PAYWALL_FLAG_KEY
    store.docs[key] = {'active': True, 'rollout_percentage': 50, 'platforms': ['ios'], 'surfaces': ['mobile']}
    store.version += 1
    omi_flags._cache.reset()
    uids = [f'user-{i}' for i in range(2000)]
    enrolled = {uid for uid in uids if omi_flags.shows_superwall_paywall(uid, 'ios')}
    assert enrolled == {uid for uid in uids if omi_flags.in_superwall_paywall_layer(uid)}
    assert 900 < len(enrolled) < 1100


def test_refresh_polls_version_and_reloads_only_on_change(store):
    omi_flags.resolve('proactivity_v2', 'u')
    assert store.reads == 1
    store.now[0] += 59
    store.docs['proactivity_v2']['active'] = False
    assert omi_flags.resolve('proactivity_v2', 'u').enabled is True  # not due yet
    store.now[0] += 1
    assert omi_flags.resolve('proactivity_v2', 'u').enabled is True  # version unchanged: no reload
    assert store.reads == 1
    store.version = 2
    store.now[0] += 60
    assert omi_flags.resolve('proactivity_v2', 'u').enabled is False
    assert store.reads == 2


def test_redis_signal_reloads_before_the_store_poll(store):
    omi_flags.resolve('proactivity_v2', 'u')
    store.version = store.redis = 2
    store.docs['proactivity_v2']['active'] = False
    store.now[0] += 15
    assert omi_flags.resolve('proactivity_v2', 'u').enabled is False


def test_store_failure_keeps_last_known_good(store, monkeypatch):
    recorded = Mock()
    monkeypatch.setattr(omi_flags, 'record_fallback', recorded)
    omi_flags.resolve('proactivity_v2', 'u')
    store.fail = True
    store.now[0] += 60
    assert omi_flags.resolve('proactivity_v2', 'u') == omi_flags.Resolved(True)
    assert recorded.call_args.kwargs['to_mode'] == 'last_known_good'


def test_invalid_platforms_disable_only_that_rule_and_allow_refresh(store, monkeypatch):
    recorded = Mock()
    monkeypatch.setattr(omi_flags, 'record_fallback', recorded)
    store.docs = {
        'targeted': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile'], 'platforms': ['ios']},
        'legacy': {'active': False, 'surfaces': ['mobile']},
    }
    assert omi_flags.resolve_surface('u', 'mobile', 'ios')[1]['targeted'] == omi_flags.Resolved(True)
    store.docs['targeted']['platforms'] = ['invalid']
    store.docs['legacy'].update(active=True, rollout_percentage=100)
    store.version = 2
    store.now[0] += 60
    assert omi_flags.resolve_surface('u', 'mobile', 'ios') == (
        2,
        {'legacy': omi_flags.Resolved(True), 'targeted': omi_flags.Resolved(False)},
    )
    assert recorded.call_args.kwargs['failure_subtype'] == 'invalid_rule_platforms'


def test_client_construction_failure_degrades_like_a_read_failure(store, monkeypatch):
    recorded = Mock()
    monkeypatch.setattr(omi_flags, 'record_fallback', recorded)
    store.client_error = ValueError('no default credentials')
    assert omi_flags.resolve('proactivity_v2', 'u') is None
    assert recorded.call_args.kwargs['to_mode'] == 'none'
    store.client_error = None
    store.now[0] += 60
    assert omi_flags.resolve('proactivity_v2', 'u') == omi_flags.Resolved(True)


def test_first_load_failure_resolves_none(store, monkeypatch):
    monkeypatch.setattr(omi_flags, 'record_fallback', Mock())
    store.fail = True
    assert omi_flags.resolve('proactivity_v2', 'u') is None


def test_client_flags_endpoint_filters_by_surface(store):
    store.docs = {
        'mac-on': {'active': True, 'rollout_percentage': 100, 'surfaces': ['macos'], 'payload': '{"a":1}'},
        'mac-off': {'active': False, 'surfaces': ['macos', 'mobile']},
        'mobile-only': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile']},
    }
    app = FastAPI()
    app.include_router(flags_router.router)
    app.dependency_overrides[get_current_user_uid] = lambda: 'u'
    response = TestClient(app).get('/v1/flags', params={'surface': 'macos'})
    assert response.status_code == 200
    assert response.json() == {
        'version': 1,
        'flags': [
            {'key': 'mac-off', 'enabled': False, 'variant': None, 'payload_json': None},
            {'key': 'mac-on', 'enabled': True, 'variant': None, 'payload_json': '{"a":1}'},
        ],
    }
    assert TestClient(app).get('/v1/flags', params={'surface': 'backend'}).status_code == 422


@pytest.mark.parametrize(
    'platform_headers,enabled',
    [
        pytest.param((), False, id='missing'),
        pytest.param(('',), False, id='empty'),
        pytest.param(('macos',), False, id='macos'),
        pytest.param(('fuchsia',), False, id='fuchsia'),
        pytest.param(('iOS',), False, id='mixed-case'),
        pytest.param(('IOS',), False, id='uppercase'),
        pytest.param((' ios',), False, id='leading-space'),
        pytest.param(('ios ',), False, id='trailing-space'),
        pytest.param(('ios,android',), False, id='comma-separated'),
        pytest.param(('ios', 'android'), False, id='repeated-different'),
        pytest.param(('ios', 'ios'), False, id='repeated-identical'),
        pytest.param(('ios',), True, id='ios'),
        pytest.param(('android',), False, id='android'),
    ],
)
def test_client_flags_endpoint_requires_one_exact_platform(store, monkeypatch, platform_headers, enabled):
    monkeypatch.setenv('MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD', '1665')
    ios_rule = {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile'], 'platforms': ['ios']}
    store.docs = {'ios-only': ios_rule, 'mobile-batch-upload-hold': ios_rule}
    app = FastAPI()
    app.include_router(flags_router.router)
    app.dependency_overrides[get_current_user_uid] = lambda: 'u'
    headers = [('X-App-Platform', value) for value in platform_headers]
    headers.append(('X-App-Build', '1665'))
    response = TestClient(app).get('/v1/flags', params={'surface': 'mobile'}, headers=headers)
    assert response.status_code == 200
    assert response.json() == {
        'version': 1,
        'flags': [
            {'key': 'ios-only', 'enabled': enabled, 'variant': None, 'payload_json': None},
            {'key': 'mobile-batch-upload-hold', 'enabled': enabled, 'variant': None, 'payload_json': None},
        ],
    }


@pytest.mark.parametrize(
    'uid,build_headers,floor,enabled',
    [
        pytest.param('uid-43', ('1664',), '1665', False, id='in-bucket-below-floor'),
        pytest.param('uid-43', ('1665',), '1665', True, id='same-uid-at-floor'),
        pytest.param('uid-43', ('1666',), '1665', True, id='same-uid-above-floor'),
        pytest.param('uid-0', ('1665',), '1665', False, id='out-of-bucket-at-floor'),
        pytest.param('uid-1', ('1664',), '1665', False, id='allowlisted-below-floor'),
        pytest.param('uid-1', ('1665',), '1665', True, id='allowlisted-at-floor'),
        pytest.param('uid-43', (), '1665', False, id='missing-header'),
        pytest.param('uid-43', ('1665', '1665'), '1665', False, id='duplicate-header'),
        pytest.param('uid-43', ('1665,1665',), '1665', False, id='coalesced-duplicate-header'),
        pytest.param('uid-43', ('1665.0',), '1665', False, id='malformed-header'),
        pytest.param('uid-43', ('1665',), '0', False, id='production-placeholder'),
        pytest.param('uid-43', ('1665',), None, False, id='unset-floor'),
        pytest.param('uid-43', ('1665',), 'invalid', False, id='invalid-floor'),
    ],
)
def test_client_flags_endpoint_gates_ios_batch_hold_builds(store, monkeypatch, uid, build_headers, floor, enabled):
    if floor is None:
        monkeypatch.delenv('MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD', raising=False)
    else:
        monkeypatch.setenv('MOBILE_BATCH_UPLOAD_HOLD_IOS_MIN_BUILD', floor)
    key = 'mobile-batch-upload-hold'
    store.docs = {
        key: {
            'active': True,
            'rollout_percentage': 5,
            'surfaces': ['mobile'],
            'platforms': ['ios'],
            'allow_uids': ['uid-1'],
        },
        'unrelated': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile'], 'platforms': ['ios']},
    }
    # Fixed accounts on each side of the existing 5% PostHog bucket.
    assert posthog_hash(key, 'uid-43') < 0.05 <= posthog_hash(key, 'uid-0')
    assert posthog_hash(key, 'uid-1') >= 0.05
    app = FastAPI()
    app.include_router(flags_router.router)
    app.dependency_overrides[get_current_user_uid] = lambda: uid
    headers = [('X-App-Platform', 'ios'), *(('X-App-Build', value) for value in build_headers)]
    response = TestClient(app).get('/v1/flags', params={'surface': 'mobile'}, headers=headers)
    assert response.status_code == 200
    assert response.json() == {
        'version': 1,
        'flags': [
            {'key': key, 'enabled': enabled, 'variant': None, 'payload_json': None},
            {'key': 'unrelated', 'enabled': True, 'variant': None, 'payload_json': None},
        ],
    }


def test_legacy_client_flags_use_percentage_without_platform_header(store):
    legacy_rule = {'active': True, 'rollout_percentage': 50, 'surfaces': ['mobile']}
    store.docs = {'legacy-a': legacy_rule, 'legacy-b': legacy_rule}
    app = FastAPI()
    app.include_router(flags_router.router)
    app.dependency_overrides[get_current_user_uid] = lambda: 'u'
    response = TestClient(app).get('/v1/flags', params={'surface': 'mobile'})
    assert response.status_code == 200
    # uid "u" buckets below 50% for legacy-a and above 50% for legacy-b.
    assert {flag['key']: flag['enabled'] for flag in response.json()['flags']} == {'legacy-a': True, 'legacy-b': False}


@pytest.mark.parametrize(
    ('master', 'old_rule', 'uid', 'expected'),
    [
        ({'active': True, 'allow_uids': ['in']}, None, 'in', True),
        ({'active': True, 'rollout_percentage': 100, 'deny_uids': ['out']}, True, 'out', False),
        ({'active': False}, True, 'in', False),
        (None, True, 'in', False),
        ({'active': True, 'rollout_percentage': 50}, False, 'a', None),
        ({'active': True, 'rollout_percentage': 50}, True, 'b', None),
    ],
)
def test_released_mobile_receipt_keys_follow_the_master(store, master, old_rule, uid, expected):
    key, alias = 'receipt_long_poll', 'receipt_finished_note'
    store.docs = {}
    if master is not None:
        store.docs[key] = {**master, 'surfaces': ['mobile', 'backend']}
    if old_rule is not None:
        store.docs[alias] = {'active': old_rule, 'rollout_percentage': 100, 'surfaces': ['mobile']}
    app = FastAPI()
    app.include_router(flags_router.router)
    app.dependency_overrides[get_current_user_uid] = lambda: uid
    response = TestClient(app).get('/v1/flags', params={'surface': 'mobile'})
    assert response.status_code == 200
    flags = {flag['key']: flag['enabled'] for flag in response.json()['flags']}
    if expected is None:
        expected = omi_flags.rollout_hash(key, uid) < 0.5
    # The released mobile reader defaults an absent boolean to false.
    assert flags.get(alias, False) is flags.get(key, False) is expected
    if master is not None:
        assert key in flags and alias in flags
    assert alias not in omi_flags.resolve_surface(uid, 'macos')[1]
    assert omi_flags.resolve(alias, uid) == omi_flags.resolve(key, uid)


def test_legacy_client_flag_response_is_byte_identical_across_platforms(store):
    store.docs = {
        'off': {'active': True, 'rollout_percentage': 100, 'surfaces': ['mobile'], 'deny_uids': ['u'], 'payload': '{}'},
        'on': {'active': True, 'surfaces': ['mobile'], 'allow_uids': ['u'], 'variant': 'b', 'payload': '{}'},
    }
    app = FastAPI()
    app.include_router(flags_router.router)
    app.dependency_overrides[get_current_user_uid] = lambda: 'u'
    client = TestClient(app)
    expected = (
        b'{"version":1,"flags":[{"key":"off","enabled":false,"variant":null,"payload_json":null},'
        b'{"key":"on","enabled":true,"variant":"b","payload_json":"{}"}]}'
    )
    for headers in ({}, {'X-App-Platform': 'ios'}, {'X-App-Platform': 'android'}, {'X-App-Platform': 'unknown'}):
        response = client.get('/v1/flags', params={'surface': 'mobile'}, headers=headers)
        assert response.status_code == 200
        assert response.content == expected


def _dual_count(outcome):
    return OMI_FLAG_DUAL_READ_TOTAL.labels(flag='proactivity_v2', outcome=outcome)._value.get()


def test_dual_read_scrape_exports_all_outcomes_before_any_evaluation():
    # A fresh process proves startup registration without creating children in
    # the test or inheriting comparisons performed by another test.
    result = subprocess.run(
        [
            sys.executable,
            '-c',
            'from utils.metrics import metrics_response; print(metrics_response().body.decode())',
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    samples = {line for line in result.stdout.splitlines() if line.startswith('omi_flag_dual_read_total{')}
    assert samples == {
        f'omi_flag_dual_read_total{{flag="proactivity_v2",outcome="{outcome}"}} 0.0'
        for outcome in ('match', 'mismatch', 'omi_absent', 'omi_error')
    }


def test_flag_metric_import_preserves_created_series_for_other_collectors():
    # Exercise this module independently of the shared exporter's existing policy.
    result = subprocess.run(
        [
            sys.executable,
            '-c',
            'from utils import omi_flag_metrics; '
            'from prometheus_client import Counter, generate_latest; '
            'Counter("unrelated_probe_total", "Unrelated collector"); '
            'print(generate_latest().decode())',
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert 'unrelated_probe_created ' in result.stdout


def test_proactivity_default_source_is_posthog(store, monkeypatch):
    monkeypatch.delenv('OMI_FLAGS_SOURCE', raising=False)
    monkeypatch.setattr(proactivity_flags, '_posthog_enabled', Mock(return_value=False))
    assert proactivity_flags.enabled('u') is False
    assert store.reads == 0


@pytest.mark.parametrize('posthog_value,outcome', [(True, 'match'), (False, 'mismatch')])
def test_proactivity_dual_serves_posthog_and_counts(store, monkeypatch, posthog_value, outcome):
    monkeypatch.setenv('OMI_FLAGS_SOURCE', 'dual')
    monkeypatch.setattr(proactivity_flags, '_posthog_enabled', Mock(return_value=posthog_value))
    before = _dual_count(outcome)
    assert proactivity_flags.enabled('u') is posthog_value
    assert _dual_count(outcome) == before + 1


def test_proactivity_omi_source_and_absent_fails_closed(store, monkeypatch):
    monkeypatch.setenv('OMI_FLAGS_SOURCE', 'omi')
    posthog = Mock(side_effect=AssertionError('PostHog must not be called'))
    monkeypatch.setattr(proactivity_flags, '_posthog_enabled', posthog)
    monkeypatch.setattr(proactivity_flags, '_next_warning_at', 0.0)
    assert proactivity_flags.enabled('u') is True
    store.docs = {}
    store.version = 2
    store.now[0] += 60
    with pytest.raises(ProactivityDenied, match='flag_unavailable'):
        proactivity_flags.enabled('u')


ENTRY = {'key': 'k', 'surfaces': ['macos'], 'lifecycle': 'rollout'}
MOBILE_ENTRY = {**ENTRY, 'surfaces': ['mobile']}


def test_posthog_import_converts_only_simple_rows():
    row = {'key': 'k', 'active': True, 'filters': {'groups': [{'properties': [], 'rollout_percentage': 10}]}}
    converted, _ = cli.rule_from_posthog_row(row, ENTRY)
    assert converted['rollout_percentage'] == 10 and converted['surfaces'] == ['macos']
    whole = {'key': 'k', 'active': True, 'filters': {'groups': [{'properties': []}], 'payloads': {'true': {'a': 1}}}}
    converted, _ = cli.rule_from_posthog_row(whole, ENTRY)
    assert converted['rollout_percentage'] == 100 and json.loads(converted['payload']) == {'a': 1}
    for blocked in (
        {**row, 'active': False},
        {'active': True, 'filters': {'groups': [{'properties': [{'key': 'email'}], 'rollout_percentage': 100}]}},
        {'active': True, 'filters': {'groups': [{'properties': []}], 'multivariate': {'variants': [{'key': 'a'}]}}},
    ):
        assert cli.rule_from_posthog_row(blocked, ENTRY)[0] is None
    assert cli.rule_from_posthog_row(row, {**ENTRY, 'lifecycle': 'experiment'})[0] is None


def test_mirror_keeps_kill_rows_active_at_zero_and_refuses_what_posthog_cannot_express():
    row = {'key': 'k', 'filters': {'groups': [{'properties': [], 'rollout_percentage': 100}]}}
    killed = cli.merge_rule(None, ENTRY, {'active': False})
    assert cli.posthog_mirror_body(row, killed) == {
        'active': True,
        'filters': {'groups': [{'properties': [], 'rollout_percentage': 0}], 'payloads': {}},
    }
    with_payload = {**row, 'filters': {**row['filters'], 'payloads': {'true': '{"v":1}'}}}
    ramped = cli.merge_rule(None, ENTRY, {'active': True, 'rollout_percentage': 50, 'payload': '{"v":2}'})
    assert cli.posthog_mirror_body(with_payload, ramped)['filters']['payloads'] == {'true': '{"v":2}'}
    with pytest.raises(cli.FlagCliError):
        cli.posthog_mirror_body(row, {**killed, 'allow_uids': ['u']})


def test_merge_rule_validates_and_copies_registry_surfaces():
    merged = cli.merge_rule(
        {'active': True, 'rollout_percentage': 5, 'surfaces': ['old']}, ENTRY, {'rollout_percentage': 50}
    )
    assert merged['active'] is True and merged['rollout_percentage'] == 50 and merged['surfaces'] == ['macos']
    with pytest.raises(cli.FlagCliError):
        cli.merge_rule(None, ENTRY, {'rollout_percentage': 101})
    with pytest.raises(ValueError):
        cli.merge_rule(None, ENTRY, {'payload': 'not json'})


def test_merge_rule_preserves_platforms_unless_replaced_or_cleared():
    current = {'platforms': ['ios']}
    assert cli.merge_rule(current, MOBILE_ENTRY, {'rollout_percentage': 10})['platforms'] == ['ios']
    assert cli.merge_rule(current, MOBILE_ENTRY, {'platforms': ['ios', 'android']})['platforms'] == ['ios', 'android']
    assert cli.merge_rule(current, MOBILE_ENTRY, {'platforms': []})['platforms'] == []
    assert current == {'platforms': ['ios']}


def test_superwall_paywall_rule_accepts_an_ios_only_limit():
    entry = cli.registry_entry(cli.load_registry(), omi_flags.SUPERWALL_PAYWALL_FLAG_KEY)
    rule = cli.merge_rule(None, entry, {'active': True, 'rollout_percentage': 50, 'platforms': ['ios']})
    assert rule['platforms'] == ['ios'] and rule['surfaces'] == ['mobile']


@pytest.mark.parametrize('surfaces', [['macos'], ['backend', 'mobile']])
def test_merge_rule_refuses_platform_targeting_for_non_mobile_only_keys(surfaces):
    with pytest.raises(cli.FlagCliError, match='requires a mobile-only flag'):
        cli.merge_rule(None, {**ENTRY, 'surfaces': surfaces}, {'platforms': ['ios']})


READOUT_ENTRY = {**ENTRY, 'lifecycle': 'experiment', 'posthog': {'row': 'expected', 'role': 'readout'}}


def test_readout_experiments_are_written_here_and_never_mirrored(monkeypatch, capsys):
    assert cli.registry_entry({'k': READOUT_ENTRY}, 'k') is READOUT_ENTRY
    for role in ('exposure', 'enable'):
        with pytest.raises(cli.FlagCliError, match='experiments stay on PostHog'):
            cli.registry_entry({'k': {**READOUT_ENTRY, 'posthog': {'row': 'expected', 'role': role}}}, 'k')
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': READOUT_ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {}))
    require, posthog, write = Mock(), Mock(), Mock()
    monkeypatch.setattr(cli.live_preflight, 'require', require)
    monkeypatch.setattr(cli, 'posthog_rows', posthog)
    monkeypatch.setattr(cli.store, 'write_rule', write)
    assert cli.main(['set', 'k', '--active', '--rollout', '5', '--reason', 'r', '--yes', '--mirror-posthog']) == 2
    assert 'results view that stays at 0%' in capsys.readouterr().err
    require.assert_not_called()
    posthog.assert_not_called()
    write.assert_not_called()


def test_set_refuses_platform_targeted_mirror_before_external_checks(monkeypatch, capsys):
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': MOBILE_ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'k': {'platforms': ['ios']}}))
    require, posthog, write = Mock(), Mock(), Mock()
    monkeypatch.setattr(cli.live_preflight, 'require', require)
    monkeypatch.setattr(cli, 'posthog_rows', posthog)
    monkeypatch.setattr(cli.store, 'write_rule', write)
    assert cli.main(['set', 'k', '--rollout', '5', '--reason', 'ramp', '--yes', '--mirror-posthog']) == 2
    assert 'platform targeting cannot be mirrored' in capsys.readouterr().err
    require.assert_not_called()
    posthog.assert_not_called()
    write.assert_not_called()


def test_preview_reads_once_and_never_writes_or_prints_stored_uids(monkeypatch, capsys):
    current = {'active': False, 'allow_uids': ['stored-allow'], 'deny_uids': ['stored-deny']}
    key = 'mobile-batch-upload-hold'
    client = object()
    read = Mock(return_value=(3, {key: current}))
    write, publish, require = Mock(), Mock(), Mock()
    monkeypatch.setattr(cli, '_client', lambda args: client)
    monkeypatch.setattr(cli.store, 'read_all', read)
    monkeypatch.setattr(cli.store, 'write_rule', write)
    monkeypatch.setattr(cli.store, 'publish_redis_version', publish)
    monkeypatch.setattr(cli.live_preflight, 'require', require)
    assert cli.main(['preview', key, '--active', '--rollout', '5', '--platforms', 'ios']) == 0
    read.assert_called_once_with(client)
    write.assert_not_called()
    publish.assert_not_called()
    require.assert_not_called()
    assert current == {'active': False, 'allow_uids': ['stored-allow'], 'deny_uids': ['stored-deny']}
    output = capsys.readouterr().out
    assert 'stored-allow' not in output and 'stored-deny' not in output
    preview = json.loads(output)
    assert preview['rule']['key'] == key
    assert preview['rule']['platforms'] == ['ios']
    assert preview['rule']['active'] is True
    assert preview['rule']['rollout_percentage'] == 5
    assert preview['rule']['allow_count'] == preview['rule']['deny_count'] == 1
    assert preview['synthetic_uid_count'] == 10_000
    expected_ios = sum(posthog_hash(key, f'preview-{n}') < 0.05 for n in range(10_000))
    assert preview['exposure'] == {
        'ios': {'enabled': expected_ios, 'percentage': expected_ios / 100},
        'android': {'enabled': 0, 'percentage': 0},
        'missing_header': {'enabled': 0, 'percentage': 0},
    }


@pytest.mark.parametrize('options', [['--platforms', 'ios', 'android'], ['--all-platforms']])
def test_set_platform_expansion_requires_live_preflight(monkeypatch, options):
    current = {'active': True, 'rollout_percentage': 100, 'platforms': ['ios']}
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': MOBILE_ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'k': current}))
    require = Mock(side_effect=SystemExit(4))
    write = Mock()
    monkeypatch.setattr(cli.live_preflight, 'require', require)
    monkeypatch.setattr(cli, '_write', write)
    with pytest.raises(SystemExit) as error:
        cli.main(['set', 'k', *options, '--reason', 'expand', '--yes'])
    assert error.value.code == 4
    require.assert_called_once_with('k', 100, None)
    write.assert_not_called()


@pytest.fixture(scope='module')
def registry_rows():
    # Real manifest loading is setup; the call-phase guard measures refusal logic.
    return cli.load_registry()


def test_registry_refuses_unknown_keys_and_experiments(registry_rows):
    registry = registry_rows
    assert registry['proactivity_v2']['surfaces'] == ['backend', 'llm-gateway']
    with pytest.raises(cli.FlagCliError):
        cli.registry_entry(registry, 'paywall-variant')
    with pytest.raises(cli.FlagCliError):
        cli.registry_entry(registry, 'not-a-flag')


def test_registry_entry_writes_experiments_that_have_no_posthog_row():
    registry = {
        'on-posthog': {'key': 'on-posthog', 'lifecycle': 'experiment', 'posthog': {'row': 'present', 'id': 1}},
        'omi-only': {'key': 'omi-only', 'lifecycle': 'experiment', 'posthog': {'row': 'absent', 'role': 'enable'}},
    }
    with pytest.raises(cli.FlagCliError):
        cli.registry_entry(registry, 'on-posthog')
    assert cli.registry_entry(registry, 'omi-only')['key'] == 'omi-only'


@pytest.mark.parametrize('force_python', [False, True])
def test_registry_safe_parsers_preserve_posthog_filtering(tmp_path, monkeypatch, force_python):
    if force_python:
        monkeypatch.setattr(yaml, '__with_libyaml__', False)
    path = tmp_path / 'flags.yaml'
    path.write_text(
        "flags:\n  - {key: visible, kind: posthog, surfaces: [backend, llm-gateway]}\n"
        "  - {key: compute_floor, kind: env, surfaces: [backend]}\n"
    )
    assert cli.load_registry(path) == {
        'visible': {'key': 'visible', 'kind': 'posthog', 'surfaces': ['backend', 'llm-gateway']}
    }


def test_a_retired_flag_released_apps_still_read_can_be_rolled_back_but_not_imported(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'flags.yaml'
    path.write_text(
        "flags: []\nretired:\n"
        "  - {key: still-read, kind: posthog, retired: '2027-01-01', surfaces: [macos]}\n"
        "  - {key: gone, kind: posthog, retired: '2026-11-29'}\n"
    )
    registry = cli.load_registry(path)
    assert cli.registry_entry(registry, 'still-read')['surfaces'] == ['macos']
    with pytest.raises(cli.FlagCliError):
        cli.registry_entry(registry, 'gone')

    monkeypatch.setattr(cli, 'load_registry', lambda: registry)
    monkeypatch.setattr(cli, 'posthog_rows', lambda: {'still-read': {}})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {}))
    convert = Mock()
    monkeypatch.setattr(cli, 'rule_from_posthog_row', convert)
    cli.main(['import-posthog', '--keys', 'still-read'])
    assert 'skip still-read' in capsys.readouterr().out
    convert.assert_not_called()


@pytest.mark.parametrize('force_python', [False, True])
def test_registry_safe_parsers_reject_python_constructor_tags(tmp_path, monkeypatch, force_python):
    if force_python:
        monkeypatch.setattr(yaml, '__with_libyaml__', False)
    path = tmp_path / 'flags.yaml'
    path.write_text("!!python/object/apply:builtins.str ['unsafe']")
    with pytest.raises(yaml.constructor.ConstructorError):
        cli.load_registry(path)


@pytest.mark.parametrize(
    'old,new,active,inactive,gated',
    [
        (0, 5, False, False, True),
        (5, 25, False, False, True),
        (25, 5, True, False, 'mixed'),
        (25, 5, False, False, False),
        (25, 100, False, True, 'mixed'),
        (25, 25, False, True, False),
        (25, 25, False, False, False),
        (25, 25, True, False, True),
    ],
)
def test_cli_raise_matrix_and_rollback_without_any_prod_preflight_read(monkeypatch, old, new, active, inactive, gated):
    current = {'active': not active, 'rollout_percentage': old}
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'k': current}))
    writer = Mock()
    monkeypatch.setattr(cli, '_write', writer)
    # Every preflight read fails; rollback paths must never reach even the prover.
    check = Mock(side_effect=SystemExit(4))
    monkeypatch.setattr(cli.live_preflight, 'require', check)
    args = ['set', 'k', '--rollout', str(new), '--reason', 'ramp', '--yes']
    if active:
        args.append('--active')
    if inactive:
        args.append('--inactive')
    if gated == 'mixed':
        assert cli.main(args) == 2
        check.assert_not_called()
        writer.assert_not_called()
    elif gated:
        with pytest.raises(SystemExit) as error:
            cli.main(args)
        assert error.value.code == 4
        writer.assert_not_called()
    else:
        assert cli.main(args) == 0
        check.assert_not_called()
        writer.assert_called_once()


def test_cli_override_is_in_existing_audit_reason(monkeypatch):
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'k': {'active': True, 'rollout_percentage': 5}}))
    monkeypatch.setattr(cli.live_preflight, 'require', Mock())
    writer = Mock()
    monkeypatch.setattr(cli, '_write', writer)
    reason = 'Approved deliberate exception'
    assert cli.main(['set', 'k', '--rollout', '25', '--reason', 'ramp', '--yes', '--accept-not-live', reason]) == 0
    assert writer.call_args.args[-1] == 'ramp accept_not_live:' + reason
    assert cli.main(['set', 'k', '--rollout', '25', '--reason', 'ramp', '--yes', '--accept-not-live', 'short']) == 2
    assert writer.call_count == 1


@pytest.mark.parametrize(
    'rule,gated',
    [
        ({'active': False, 'rollout_percentage': 100}, True),
        ({'active': True, 'rollout_percentage': 25}, True),
        ({'active': True, 'rollout_percentage': 100, 'deny_uids': ['denied']}, True),
        ({'active': True, 'rollout_percentage': 100}, False),
        ({'active': True, 'rollout_percentage': 100, 'allow_uids': ['allowed'], 'deny_uids': []}, False),
    ],
)
def test_delete_preflights_posthog_handoff_unless_already_fully_exposed(monkeypatch, rule, gated):
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'k': rule}))
    check = Mock(side_effect=None if gated else AssertionError('prod read'))
    monkeypatch.setattr(cli.live_preflight, 'require', check)
    writer = Mock()
    monkeypatch.setattr(cli, '_write', writer)
    assert cli.main(['delete', 'k', '--reason', 'handoff', '--yes']) == 0
    if gated:
        check.assert_called_once_with('k', 100)
    else:
        check.assert_not_called()
    writer.assert_called_once_with(writer.call_args.args[0], 'k', None, 'handoff', expected=rule)


@pytest.mark.parametrize('exit_code', [3, 4])
def test_delete_preflight_refusal_preserves_rule(monkeypatch, capsys, exit_code):
    rule = {'active': False, 'rollout_percentage': 25}
    docs = {'k': rule}
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, docs))
    monkeypatch.setattr(cli.live_preflight, 'require', Mock(side_effect=SystemExit(exit_code)))
    writer = Mock(side_effect=lambda client, key, after, reason, **kwargs: docs.pop(key))
    monkeypatch.setattr(cli, '_write', writer)
    with pytest.raises(SystemExit) as error:
        cli.main(['delete', 'k', '--reason', 'handoff', '--yes'])
    assert error.value.code == exit_code
    writer.assert_not_called()
    assert docs == {'k': rule}
    assert capsys.readouterr().out == ''


def test_posthog_import_apply_cannot_bypass_raise_preflight(monkeypatch):
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {}))
    monkeypatch.setattr(
        cli,
        'posthog_rows',
        lambda: {'k': {'key': 'k', 'active': True, 'filters': {'groups': [{'rollout_percentage': 25}]}}},
    )
    check = Mock(side_effect=SystemExit(3))
    writer = Mock()
    monkeypatch.setattr(cli.live_preflight, 'require', check)
    monkeypatch.setattr(cli, '_write', writer)
    assert cli.main(['import-posthog']) == 0
    check.assert_not_called()
    with pytest.raises(SystemExit) as error:
        cli.main(['import-posthog', '--apply'])
    assert error.value.code == 3
    writer.assert_not_called()


def test_percentage_raise_on_inactive_rule_is_still_gated(monkeypatch):
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'k': {'active': False, 'rollout_percentage': 0}}))
    check = Mock(side_effect=SystemExit(4))
    writer = Mock()
    monkeypatch.setattr(cli.live_preflight, 'require', check)
    monkeypatch.setattr(cli, '_write', writer)
    with pytest.raises(SystemExit):
        cli.main(['set', 'k', '--rollout', '25', '--reason', 'ramp', '--yes'])
    writer.assert_not_called()
    # Reasserting inactive is a no-op, not an exposure decrease to pair with the raise.
    with pytest.raises(SystemExit) as error:
        cli.main(['set', 'k', '--rollout', '25', '--inactive', '--reason', 'kill', '--yes'])
    assert error.value.code == 4
    assert check.call_count == 2


@pytest.mark.parametrize(
    'active,pct,allow,options,gated',
    [
        (True, 0, [], ['--allow', 'new'], True),
        (False, 0, [], ['--allow', 'new'], True),
        (False, 0, ['existing'], ['--active'], True),
        (True, 0, ['existing'], ['--allow', 'existing'], False),
        (True, 0, ['existing'], ['--unallow', 'existing'], False),
        (True, 0, ['existing'], ['--deny', 'new'], False),
        (True, 25, [], ['--allow', 'new', '--rollout', '5'], 'mixed'),
        (True, 25, ['existing'], ['--rollout', '5', '--unallow', 'existing', '--deny', 'new', '--inactive'], False),
        (True, 0, [], ['--allow', 'new', '--inactive'], 'mixed'),
        (True, 0, ['existing'], ['--allow', 'new', '--unallow', 'existing'], 'mixed'),
        (True, 0, [], ['--allow', 'new', '--unallow', 'new'], False),
    ],
)
def test_allowlist_raise_and_rollback_matrix(monkeypatch, active, pct, allow, options, gated):
    current = {'active': active, 'rollout_percentage': pct, 'allow_uids': allow}
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'k': current}))
    writer = Mock()
    monkeypatch.setattr(cli, '_write', writer)
    check = Mock(side_effect=SystemExit(4))
    monkeypatch.setattr(cli.live_preflight, 'require', check)
    args = ['set', 'k', '--reason', 'allowlist regression', '--yes', *options]
    if gated == 'mixed':
        assert cli.main(args) == 2
        check.assert_not_called()
        writer.assert_not_called()
    elif gated:
        with pytest.raises(SystemExit) as error:
            cli.main(args)
        assert error.value.code == 4
        check.assert_called_once()
        writer.assert_not_called()
    else:
        assert cli.main(args) == 0
        check.assert_not_called()
        writer.assert_called_once()


@pytest.mark.parametrize('active,pct', [(True, 100), (True, 0), (False, 0)])
def test_deny_removal_widens_exposure_before_any_write(monkeypatch, active, pct):
    current = {'active': active, 'rollout_percentage': pct, 'deny_uids': ['denied']}
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'k': current}))
    check = Mock(side_effect=SystemExit(4))
    writer = Mock()
    monkeypatch.setattr(cli.live_preflight, 'require', check)
    monkeypatch.setattr(cli, '_write', writer)
    with pytest.raises(SystemExit) as error:
        cli.main(['set', 'k', '--undeny', 'denied', '--reason', 'raise', '--yes'])
    assert error.value.code == 4
    check.assert_called_once_with('k', pct, None)
    writer.assert_not_called()


@pytest.mark.parametrize(
    'options',
    [
        ['--rollout', '5', '--allow', 'new'],
        ['--rollout', '5', '--active'],
        ['--rollout', '50', '--deny', 'new'],
        ['--rollout', '50', '--unallow', 'allowed'],
        ['--rollout', '5', '--undeny', 'denied'],
        ['--undeny', 'denied', '--deny', 'new'],
        ['--allow', 'new', '--inactive'],
    ],
)
@pytest.mark.parametrize('override', [False, True])
def test_mixed_flag_write_refused_before_evidence_or_mirror(monkeypatch, capsys, options, override):
    current = {
        'active': '--active' not in options,
        'rollout_percentage': 25,
        'allow_uids': ['allowed'],
        'deny_uids': ['denied'],
    }
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'k': current}))
    guards = [Mock(side_effect=AssertionError('mixed write must not perform IO')) for _ in range(5)]
    for owner, name, guard in zip(
        [cli.live_preflight, cli.live_preflight, cli.live_preflight, cli, cli],
        ['require', 'run', 'read_json', 'posthog_rows', '_write'],
        guards,
    ):
        monkeypatch.setattr(owner, name, guard)
    args = ['set', 'k', '--reason', 'mixed regression', '--yes', '--mirror-posthog', *options]
    if override:
        args += ['--accept-not-live', 'Approved deliberate exception']
    assert cli.main(args) == 2
    assert 'RAMP_PREFLIGHT REFUSE mixed_write' in capsys.readouterr().err
    for guard in guards:
        guard.assert_not_called()


def test_import_classifies_all_rules_before_any_live_evidence(monkeypatch, capsys):
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': ENTRY, 'k2': {**ENTRY, 'key': 'k2'}})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {}))
    monkeypatch.setattr(cli, 'posthog_rows', lambda: {'k': {}, 'k2': {}})
    rules = {
        'k': {'active': True, 'rollout_percentage': 25},
        'k2': {'active': True, 'rollout_percentage': 0, 'deny_uids': ['denied']},
    }
    monkeypatch.setattr(cli, 'rule_from_posthog_row', lambda row, entry: (rules[entry['key']], 'ok'))
    check = Mock(side_effect=AssertionError('mixed import must not read live evidence'))
    writer = Mock()
    monkeypatch.setattr(cli.live_preflight, 'require', check)
    monkeypatch.setattr(cli, '_write', writer)
    assert cli.main(['import-posthog', '--apply', '--accept-not-live', 'Approved deliberate exception']) == 2
    assert 'mixed_write' in capsys.readouterr().err
    check.assert_not_called()
    writer.assert_not_called()


class _Doc(SimpleNamespace):
    def to_dict(self):
        return self.data


def _fake_flag_client(stored, key='k'):
    """A client whose transaction reads ``stored`` for the flag doc and records writes."""
    writes = []
    refs = {}

    def document(name=None):
        ref = refs.setdefault(name, Mock(name=f'ref:{name}'))
        if name == key:
            ref.get = lambda transaction=None: _Doc(exists=stored is not None, data=stored)
        elif name is not None:
            ref.get = lambda transaction=None: _Doc(exists=True, data={'version': 7})
        return ref

    transaction = Mock()
    transaction.set.side_effect = lambda ref, data: writes.append(('set', ref, data))
    transaction.delete.side_effect = lambda ref: writes.append(('delete', ref))
    client = Mock()
    client.collection.return_value.document.side_effect = document
    client.transaction.return_value = transaction
    return client, writes


@pytest.mark.parametrize(
    'stored, expected, stale',
    [
        ({'active': True, 'rollout_percentage': 100, 'version': 5}, {'active': True, 'version': 5}, False),
        ({'active': False, 'rollout_percentage': 100, 'version': 6}, {'active': True, 'version': 5}, True),
        (None, None, False),
        ({'active': True, 'version': 6}, None, True),
        (None, {'active': True, 'version': 5}, True),
        ({'active': True, 'rollout_percentage': 100}, {'active': True, 'rollout_percentage': 100}, False),
        ({'active': False, 'rollout_percentage': 100}, {'active': True, 'rollout_percentage': 100}, True),
        ({'active': True, 'version': 5}, {'active': True}, True),
    ],
)
def test_write_rule_refuses_when_stored_rule_changed_since_read(monkeypatch, stored, expected, stale):
    monkeypatch.setattr(omi_flags_store.firestore, 'transactional', lambda function: function)
    client, writes = _fake_flag_client(stored)
    if stale:
        with pytest.raises(omi_flags_store.StaleRuleError):
            omi_flags_store.write_rule(client, 'k', None, actor='t', reason='r', expected=expected)
        assert writes == []
    else:
        assert omi_flags_store.write_rule(client, 'k', None, actor='t', reason='r', expected=expected) == 8
        assert writes[0][0] == 'delete'


def test_write_rule_without_expected_keeps_last_writer_wins(monkeypatch):
    monkeypatch.setattr(omi_flags_store.firestore, 'transactional', lambda function: function)
    client, writes = _fake_flag_client({'active': False, 'version': 6})
    assert omi_flags_store.write_rule(client, 'k', {'active': True}, actor='t', reason='r') == 8
    assert writes[0][0] == 'set'


REFUSED_KEYS = sorted(REFUSED_FLAG_RULES)
REFUSAL = 'a rule for this key would let phones remove recordings'


def test_refused_keys_are_the_two_that_let_phones_remove_recordings():
    assert REFUSED_KEYS == ['orphan_audio_reclaim_off', 'synced_audio_retention_existing_off']


@pytest.mark.parametrize('key', REFUSED_KEYS)
@pytest.mark.parametrize('rule', [{}, {'active': False}, {'active': True, 'rollout_percentage': 100}])
def test_write_rule_refuses_a_rule_for_a_refused_key_before_any_store_call(key, rule):
    client = Mock()
    with pytest.raises(RefusedFlagRuleError, match=REFUSAL):
        omi_flags_store.write_rule(client, key, rule, actor='t', reason='r')
    assert client.mock_calls == []


@pytest.mark.parametrize('key', REFUSED_KEYS)
def test_write_rule_still_deletes_a_rule_for_a_refused_key(monkeypatch, key):
    monkeypatch.setattr(omi_flags_store.firestore, 'transactional', lambda function: function)
    client, writes = _fake_flag_client({'active': False, 'version': 6}, key)
    assert omi_flags_store.write_rule(client, key, None, actor='t', reason='r') == 8
    assert writes[0][0] == 'delete'


@pytest.mark.parametrize('key', REFUSED_KEYS)
@pytest.mark.parametrize(
    'command',
    [
        ['set', '--rollout', '0'],
        ['set', '--inactive', '--yes'],
        ['set', '--active', '--rollout', '100', '--yes', '--mirror-posthog'],
        ['set', '--rollout', '0', '--dry-run'],
        ['experiment-start', '--yes'],
    ],
)
def test_cli_refuses_to_write_a_refused_key(monkeypatch, capsys, key, command):
    untouched = Mock(side_effect=AssertionError('refusal must come first'))
    for target, name in ((cli, '_client'), (cli, '_posthog_request'), (cli.store, 'write_rule')):
        monkeypatch.setattr(target, name, untouched)
    assert cli.main([command[0], key, *command[1:], '--reason', 'r']) == 2
    error = capsys.readouterr().err
    assert f'error: {key}: refused' in error and REFUSAL in error


@pytest.mark.parametrize('key', REFUSED_KEYS)
def test_cli_deletes_and_previews_a_refused_key(monkeypatch, key):
    rule = {'active': True, 'rollout_percentage': 0, 'version': 5}
    write = Mock(return_value=6)
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (5, {key: rule}))
    monkeypatch.setattr(cli.store, 'publish_redis_version', lambda version: True)
    monkeypatch.setattr(cli.live_preflight, 'require', Mock(side_effect=SystemExit(3)))
    monkeypatch.setattr(cli.store, 'write_rule', write)
    assert cli.main(['preview', key]) == 0
    write.assert_not_called()
    assert cli.main(['delete', key, '--reason', 'r', '--yes']) == 0
    assert write.call_args.args[1:] == (key, None)


def test_import_leaves_out_refused_keys_by_name_and_imports_the_rest(monkeypatch, capsys):
    zero = {'active': True, 'filters': {'groups': [{'properties': [], 'rollout_percentage': 0}]}}
    monkeypatch.setattr(cli, 'load_registry', lambda: {key: {**ENTRY, 'key': key} for key in ('k', *REFUSED_KEYS)})
    monkeypatch.setattr(cli, 'posthog_rows', lambda: {key: {**zero, 'key': key} for key in ('k', *REFUSED_KEYS)})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {}))
    monkeypatch.setattr(cli.live_preflight, 'widens_exposure', lambda before, after: False)
    write = Mock()
    monkeypatch.setattr(cli, '_write', write)
    for selection in ([], ['--keys', ','.join((*REFUSED_KEYS, 'k'))]):
        write.reset_mock()
        assert cli.main(['import-posthog', '--apply', *selection]) == 0
        assert [call.args[1] for call in write.call_args_list] == ['k']
        captured = capsys.readouterr()
        for key in REFUSED_KEYS:
            assert f'left out {key}: refused' in captured.err and f'import {key}' not in captured.out
    write.reset_mock()
    assert cli.main(['import-posthog', '--apply', '--keys', REFUSED_KEYS[0]]) == 2
    captured = capsys.readouterr()
    assert REFUSAL in captured.err and 'nothing imported' in captured.err
    write.assert_not_called()


@pytest.mark.parametrize('command', [['delete', 'k'], ['set', 'k', '--rollout', '5']])
def test_cli_write_on_a_stale_snapshot_aborts_without_writing(monkeypatch, capsys, command):
    rule = {'active': True, 'rollout_percentage': 100, 'version': 5}
    monkeypatch.setattr(cli, 'load_registry', lambda: {'k': ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (5, {'k': rule}))
    monkeypatch.setattr(cli.live_preflight, 'require', Mock(side_effect=AssertionError('prod read')))
    seen = {}

    def stale(client, key, after, *, actor, reason, expected):
        seen['expected'] = expected
        raise cli.store.StaleRuleError(key)

    monkeypatch.setattr(cli.store, 'write_rule', stale)
    assert cli.main([*command, '--reason', 'r', '--yes']) != 0
    assert seen['expected'] is rule
    assert 'rule changed since it was read; nothing written' in capsys.readouterr().err


@pytest.fixture
def dry_run_store(monkeypatch):
    key = 'mobile-batch-upload-hold'
    before = {
        'key': key,
        'active': True,
        'rollout_percentage': 5.0,
        'variant': None,
        'payload': None,
        'allow_uids': [],
        'deny_uids': [],
        'surfaces': ['mobile'],
        'platforms': ['ios'],
        'version': 6,
        'updated_at': datetime(2026, 11, 29, 12, tzinfo=timezone.utc),
        'updated_by': 'release',
    }
    now = datetime(2026, 11, 29, 13, tzinfo=timezone.utc)
    clock = Mock(wraps=datetime)
    clock.now.return_value = now
    monkeypatch.setattr(cli.store, 'datetime', clock)
    monkeypatch.setenv('OMI_FLAGS_ACTOR', 'operator')
    monkeypatch.setenv('OMI_FLAGS_FIRESTORE_PROJECT', '')
    monkeypatch.setenv('OMI_FLAGS_FIRESTORE_DATABASE', '')
    monkeypatch.setattr(cli, 'load_registry', lambda: {key: {**MOBILE_ENTRY, 'key': key}})

    def deny(*_args, **_kwargs):
        pytest.fail('dry-run reached a prompt or write')

    monkeypatch.setattr('builtins.input', deny)
    monkeypatch.setattr(cli.store, 'write_rule', deny)
    monkeypatch.setattr(cli.store, 'publish_redis_version', deny)
    monkeypatch.setattr(cli, '_posthog_request', deny)
    client = Mock()
    client.transaction.side_effect = deny
    client.batch.side_effect = deny
    refs = {
        path: Mock(path=path, set=Mock(side_effect=deny), delete=Mock(side_effect=deny))
        for path in (f'omi_flags/{key}', 'omi_flags_meta/state', 'omi_flags_audit/generated-audit-id')
    }
    flag_ref = refs[f'omi_flags/{key}']
    flag_ref.get.return_value = _Doc(id=key, exists=True, data=before)
    meta_ref = refs['omi_flags_meta/state']
    meta_ref.get.return_value = _Doc(exists=True, data={'version': 9})
    flags = SimpleNamespace(
        stream=Mock(return_value=[flag_ref.get.return_value]), document=lambda name: refs[f'omi_flags/{name}']
    )
    collections = {
        'omi_flags': flags,
        'omi_flags_meta': SimpleNamespace(document=lambda name: refs[f'omi_flags_meta/{name}']),
        'omi_flags_audit': SimpleNamespace(document=lambda: refs['omi_flags_audit/generated-audit-id']),
    }
    client.collection.side_effect = collections.__getitem__
    client_for = Mock(return_value=client)
    monkeypatch.setattr(cli.store, '_client_for', client_for)
    return SimpleNamespace(
        key=key,
        before=before,
        now=now,
        client=client,
        client_for=client_for,
        meta_ref=meta_ref,
        flag_ref=flag_ref,
        args=[
            '--project',
            'based-hardware',
            '--database',
            'omi-flags',
            'set',
            key,
            '--reason',
            'rollback',
            '--dry-run',
        ],
    )


@pytest.mark.parametrize('yes', [[], ['--yes']])
def test_set_dry_run_receipt_for_ios_rollback(dry_run_store, monkeypatch, capsys, yes):
    fake = dry_run_store
    preflight = Mock(side_effect=AssertionError('rollback must not read live preflight evidence'))
    monkeypatch.setattr(cli.live_preflight, 'require', preflight)
    assert cli.main([*fake.args, '--rollout', '0', *yes]) == 0
    captured = capsys.readouterr()
    prefix = 'projects/based-hardware/databases/omi-flags/documents'
    flag_path = f'{prefix}/omi_flags/{fake.key}'
    before = {**fake.before, 'updated_at': str(fake.before['updated_at'])}
    after = {**before, 'rollout_percentage': 0.0, 'version': 10, 'updated_at': str(fake.now), 'updated_by': 'operator'}
    writes = [
        {'operation': 'set', 'document_path': flag_path, 'fields': after},
        {
            'operation': 'set',
            'document_path': f'{prefix}/omi_flags_meta/state',
            'fields': {'version': 10, 'updated_at': str(fake.now)},
        },
        {
            'operation': 'set',
            'document_path': f'{prefix}/omi_flags_audit/generated-audit-id',
            'fields': {
                'key': fake.key,
                'version': 10,
                'actor': 'operator',
                'reason': 'rollback',
                'at': str(fake.now),
                'before': before,
                'after': after,
            },
        },
    ]
    assert json.loads(captured.out) == {
        'dry_run': True,
        'project': 'based-hardware',
        'database': 'omi-flags',
        'document_path': flag_path,
        'before': before,
        'after': after,
        'previous_version': 9,
        'version': 10,
        'writes': writes,
        'writes_sha256': hashlib.sha256(json.dumps(writes, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
    }
    assert captured.err == ''
    preflight.assert_not_called()
    fake.client_for.assert_called_once_with('based-hardware', 'omi-flags')
    fake.client.transaction.assert_not_called()
    fake.flag_ref.get.assert_called_once_with(timeout=cli.store.READ_TIMEOUT_SECONDS)


def test_set_dry_run_refuses_inconsistent_version_reads(dry_run_store, capsys):
    fake = dry_run_store
    fake.meta_ref.get.side_effect = [_Doc(exists=True, data={'version': v}) for v in (9, 9, 10)]
    assert cli.main([*fake.args, '--rollout', '0']) == 2
    captured = capsys.readouterr()
    assert captured.out == ''
    assert 'flag state changed while planning' in captured.err
    fake.client.transaction.assert_not_called()


def test_set_dry_run_widening_and_mirror_keep_stdout_json(dry_run_store, monkeypatch, capsys):
    fake = dry_run_store
    fake.before['platforms'] = []
    preflight = Mock(side_effect=lambda *_: print('RAMP_PREFLIGHT PASS'))
    monkeypatch.setattr(cli.live_preflight, 'require', preflight)
    rows = Mock(return_value={fake.key: {'id': 42, 'filters': {'groups': [{'rollout_percentage': 5}]}}})
    monkeypatch.setattr(cli, 'posthog_rows', rows)
    assert cli.main([*fake.args, '--rollout', '10', '--mirror-posthog']) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)['posthog_patch'] == {
        'path': 'feature_flags/42/',
        'body': {
            'active': True,
            'filters': {'groups': [{'properties': [], 'rollout_percentage': 10.0}], 'payloads': {}},
        },
    }
    assert captured.err == 'RAMP_PREFLIGHT PASS\n'
    preflight.assert_called_once_with(fake.key, 10.0, None)
    rows.assert_called_once_with()
    fake.client.transaction.assert_not_called()


# ------------------------------------------------------------------ a wear sequence's payload


def _sequence_cli(monkeypatch, key, rule):
    monkeypatch.setattr(cli, 'load_registry', lambda: {key: {**ENTRY, 'key': key, 'surfaces': ['backend']}})
    monkeypatch.setattr(cli, '_client', lambda args: SimpleNamespace())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (5, {key: rule}))
    write = Mock(return_value=6)
    monkeypatch.setattr(cli.store, 'write_rule', write)
    return write


@pytest.mark.parametrize(
    'key, payload, field',
    [
        (
            'wear-reactivation-v1',
            '{"steps": [{"id": "a", "title": "T", "body": "B", "route": "/billing"}]}',
            'steps[0].route',
        ),
        ('wear-reactivation-v1', '{"send_hours_local": [6, 9]}', 'send_hours_local[0]'),
        ('wear-trial-morning-v1', '{"send_hour": 9}', 'payload'),
        ('wear-trial-morning-v1', '{"lessons": []}', 'lessons'),
        ('silent-device-push', '{"send_hour_local": 23}', 'send_hour_local'),
        ('summary-ready-push', '{"route": "/pay"}', 'route'),
        ('first-week-daily-silence-push', '{"title": ""}', 'title'),
        ('skip-day-silence-push', '{"send_hour_local": 9}', 'payload'),
    ],
)
@pytest.mark.parametrize('dry_run', [[], ['--dry-run']])
def test_set_writes_no_payload_a_wear_sequence_would_refuse(monkeypatch, capsys, key, payload, field, dry_run):
    rule = {'active': True, 'rollout_percentage': 0, 'variant': 'on', 'payload': '{"daily_cap": 10000}', 'version': 5}
    write = _sequence_cli(monkeypatch, key, rule)
    assert cli.main(['set', key, '--payload', payload, '--reason', 'r', '--yes', *dry_run]) == 2
    captured = capsys.readouterr()
    assert captured.out == '' and f'nothing written ({field}:' in captured.err
    write.assert_not_called()


def test_set_keeps_a_payload_another_rule_reads_its_own_way(monkeypatch, capsys):
    write = _sequence_cli(monkeypatch, 'k', {'active': True, 'rollout_percentage': 0, 'version': 5})
    assert cli.main(['set', 'k', '--payload', '{"steps": "anything"}', '--reason', 'r', '--yes']) == 0
    write.assert_called_once()


@pytest.mark.parametrize('key', ['silent-device-push', 'summary-ready-push'])
def test_set_makes_no_push_switch_rule_without_saying_on_or_off(monkeypatch, capsys, key):
    """A new rule is inactive unless told otherwise, and an inactive rule turns the push off."""
    write = _sequence_cli(monkeypatch, key, None)
    assert cli.main(['set', key, '--payload', '{"daily_cap": 100}', '--reason', 'r', '--yes']) == 2
    assert 'say --active or --inactive' in capsys.readouterr().err
    write.assert_not_called()
    # Turning a rule on is a raise: the live preflight has its own tests.
    monkeypatch.setattr(cli.live_preflight, 'require', lambda *args, **kwargs: None)
    assert cli.main(['set', key, '--active', '--payload', '{"daily_cap": 100}', '--reason', 'r', '--yes']) == 0
    written = write.call_args.args[2]
    assert written['active'] is True and written['payload'] == '{"daily_cap": 100}'


def test_set_dry_run_says_what_a_push_would_do_differently(monkeypatch, capsys):
    key = 'silent-device-push'
    _sequence_cli(monkeypatch, key, {'active': True, 'rollout_percentage': 0, 'payload': None, 'version': 5})
    monkeypatch.setattr(cli.store, 'store_target', lambda: ('p', 'd'))
    monkeypatch.delenv('REDIS_DB_HOST', raising=False)
    planned = SimpleNamespace(
        before=None, previous_version=5, version=6, writes=((SimpleNamespace(path=f'omi_flags/{key}'), {'key': key}),)
    )
    monkeypatch.setattr(cli.store, 'plan_rule_write', lambda *args, **kwargs: planned)
    payload = json.dumps({'send_hour_local': 9, 'body': 'Tap to check the connection.'})
    assert cli.main(['set', key, '--payload', payload, '--variant', 'dry_run', '--reason', 'r', '--dry-run']) == 0
    receipt = json.loads(capsys.readouterr().out)
    reading = receipt['payload_reading']
    assert reading['source'] == 'payload' and len(reading['fingerprint']) == 12
    assert reading['values']['title_one_day'] == "Omi hasn't heard anything for a day"
    assert (reading['values']['send_hour_local'], reading['values']['daily_cap']) == (9, 300)
    assert receipt['push_switch'] == 'dry_run'
    assert receipt['next_pass'] == {
        'changes': {
            'body': {'now': 'Tap to check it.', 'proposed': 'Tap to check the connection.'},
            'send_hour_local': {'now': 10, 'proposed': 9},
        },
        'same_push_as_now': False,
    }


def test_set_dry_run_says_how_a_wear_sequence_reads_the_payload(monkeypatch, capsys):
    key = 'wear-trial-morning-v1'
    _sequence_cli(monkeypatch, key, {'active': True, 'rollout_percentage': 100, 'payload': None, 'version': 5})
    roster = Mock()
    started = int(datetime.now(timezone.utc).timestamp()) - 40 * 86400
    roster.collection.return_value.document.return_value.get.return_value.to_dict.return_value = {
        'members': {'a': [started, 2**40], 'b': [started, 2**40]}
    }
    monkeypatch.setattr(cli, '_client', lambda args: roster)
    monkeypatch.setattr(cli.store, 'store_target', lambda: ('p', 'd'))
    planned = SimpleNamespace(
        before=None, previous_version=5, version=6, writes=((SimpleNamespace(path=f'omi_flags/{key}'), {'key': key}),)
    )
    monkeypatch.setattr(cli.store, 'plan_rule_write', lambda *args, **kwargs: planned)
    payload = json.dumps({'send_hour_local': 9, 'window_days': 60})
    assert cli.main(['set', key, '--payload', payload, '--reason', 'r', '--dry-run']) == 0
    receipt = json.loads(capsys.readouterr().out)
    reading = receipt['payload_reading']
    assert reading['source'] == 'payload' and len(reading['fingerprint']) == 12
    assert (reading['values']['send_hour_local'], reading['values']['window_days']) == (9, 60)
    assert len(reading['values']['lessons']) == 8 and len(reading['values']['tips']) == 7
    counts = receipt['next_pass']
    assert counts['trials_on_roster'] == 2 and counts['send_hour_local'] == {'now': 10, 'proposed': 9}
    # A trial this old is past the 31 days of lessons today and inside the 60 proposed.
    assert [(g['trial_day'], g['lesson_now'], g['lesson_proposed'], g['trials']) for g in counts['groups']] == [
        (41, 'nothing', 'tip_5', 2)
    ]
    assert counts['trials_whose_next_lesson_changes'] == 2


def test_snapshot_age_counts_only_successful_store_reads(store):
    def age_after(seconds):
        store.now[0] += seconds
        omi_flags.snapshot()
        return omi_flags.snapshot_age_seconds()

    assert omi_flags.snapshot_age_seconds() == float('inf')  # never read
    assert age_after(0) == 0
    store.now[0] += 10
    assert omi_flags.snapshot_age_seconds() == 10
    store.fail = True
    assert age_after(omi_flags.STORE_POLL_SECONDS) == float('inf')  # unreadable: at once, not after a bound
    # Redis still names the cached version, as it also does when an "off" reached only Firestore.
    store.redis = store.version
    assert age_after(omi_flags.REDIS_CHECK_SECONDS) == float('inf')
    # Recovery needs no Redis answer and no new version: one successful version read is enough.
    store.redis, store.fail, reads = None, False, store.reads
    assert age_after(omi_flags.STORE_POLL_SECONDS) == 0
    assert store.reads == reads  # unchanged version, so no documents were reloaded


def test_cloud_admission_goes_off_with_an_unreadable_store_and_stays_off_on_redis_alone(monkeypatch, store):
    from config.policy.kill_switches import cloud_admission_enabled, cloud_admission_upload_scope

    monkeypatch.setenv('CLOUD_ADMISSION_GATE_ENABLED', 'true')
    store.docs['cloud_admission_gate'] = {'active': True, 'rollout_percentage': 100, 'allow_uids': ['named']}

    def scopes():
        return cloud_admission_enabled('named'), cloud_admission_upload_scope('u', True)

    assert scopes() == (True, 'percent')
    store.fail = True
    store.now[0] += omi_flags.STORE_POLL_SECONDS
    assert scopes() == (False, None)
    store.redis = store.version
    store.now[0] += omi_flags.REDIS_CHECK_SECONDS
    assert scopes() == (False, None)
    assert omi_flags.resolve('proactivity_v2', 'u').enabled  # other flags keep the last good snapshot
    store.fail = False
    store.now[0] += omi_flags.STORE_POLL_SECONDS
    assert scopes() == (True, 'percent')


@pytest.mark.parametrize(
    'payload',
    [
        None,
        '{"full_rollout_percentage": 10}',
        '{"full_rollout_percentage": 0.5}',
        '{"full_rollout_percent":10}',
        '{"full_rollout_percentage":1,"extra":0}',
        '[]',
        '{',
        '{"full_rollout_percentage":true}',
        '{"full_rollout_percentage":-1}',
        '{"full_rollout_percentage":101}',
        '{"full_rollout_percentage":NaN}',
    ],
)
def test_cloud_admission_set_validates_before_write(monkeypatch, payload):
    key = 'cloud_admission_gate'
    current = {'rollout_percentage': 50, 'payload': '{"full_rollout_percentage":1}'}
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {key: current}))
    write, check = Mock(), Mock()
    monkeypatch.setattr(cli, '_write', write)
    monkeypatch.setattr(cli.live_preflight, 'require', check)
    args = ['--no-payload'] if payload is None else ['--payload', payload]
    result = cli.main(['set', key, '--reason', 'ramp', '--yes', *args])
    if payload in (None, '{"full_rollout_percentage": 10}', '{"full_rollout_percentage": 0.5}'):
        assert result == 0
        rule = write.call_args.args[2]
        assert rule['payload'] == payload and rule['rollout_percentage'] == 50
        assert 'percents' not in rule
        if payload and json.loads(payload)['full_rollout_percentage'] > 1:
            check.assert_called_once_with(key, 10, None)
        else:
            check.assert_not_called()
    else:
        assert result == 2
        check.assert_not_called()
        write.assert_not_called()
