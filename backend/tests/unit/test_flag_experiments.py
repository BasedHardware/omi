"""Server-assigned experiments: one draw per key, weights and audience from the rule, a stored arm
that a later rule change cannot move, and one exposure per account and experiment."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

import routers.flag_experiments as router_module  # noqa: E402
from database import flag_experiments as store  # noqa: E402
from database.wear_reactivation import PendantHistory  # noqa: E402
from utils import flag_experiments as experiments  # noqa: E402
from utils import omi_flags  # noqa: E402
from utils import onboarding_paywall_tests as paywall_tests  # noqa: E402
from utils import product_telemetry as telemetry  # noqa: E402
from utils.other.endpoints import get_current_user_uid  # noqa: E402

NOW = datetime(2026, 12, 21, 12, tzinfo=timezone.utc)
UIDS = [f'account-{n}' for n in range(4000)]


def rule(key, experiment=None, **doc):
    payload = None if experiment is None else json.dumps({'experiment': experiment})
    return omi_flags.FlagRule.from_doc(
        key, {'active': True, 'rollout_percentage': 100, 'surfaces': ['backend'], 'payload': payload, **doc}
    )


class World:
    """Account documents, the exposures PostHog took, and the readers ``assignments`` is given."""

    def __init__(self, *rules, users=None, posthog_up=True, facts=None):
        self.rules = {r.key: r for r in rules}
        self.users = {} if users is None else users
        self.exposures = []
        self.posthog_up = posthog_up
        self.fact_reads = 0
        self._facts = facts

    def read_user(self, uid):
        return self.users.get(uid)

    def claim(self, uid, key, arm, *, platform, build, now):
        records = self.users[uid].setdefault(store.USER_FIELD, {})
        records.setdefault(key, {'arm': arm, 'assigned_at': now, 'platform': platform, 'build': build})
        return records[key]

    def mark_exposed(self, uid, key, at):
        self.users[uid][store.USER_FIELD][key]['exposed_at'] = at

    def expose(self, uid, key, record):
        if self.posthog_up:
            self.exposures.append((uid, key, record['arm'], record.get('platform'), record.get('build')))
        return self.posthog_up

    def facts_for(self, uid, user, now):
        if self._facts is None:
            return experiments.Facts(uid, user, now, pendant_history=lambda *_: None)
        self.fact_reads += 1
        return self._facts(uid, user, now)

    def ask(self, uid, *keys, platform='ios', build='2000', now=NOW):
        self.users.setdefault(uid, {})
        found = experiments.assignments(
            uid,
            list(keys),
            platform=platform,
            build=build,
            now=now,
            rules=self.rules,
            read_user=self.read_user,
            claim=self.claim,
            mark_exposed=self.mark_exposed,
            expose=self.expose,
            facts_for=self.facts_for,
        )
        return {a.key: a for a in found}

    def arm(self, uid, key, **kwargs):
        found = self.ask(uid, key, **kwargs).get(key)
        return found.arm if found else None


def test_defaults_are_control_and_test_in_halves():
    world = World(rule('exp-a', {}))
    arms = [world.arm(uid, 'exp-a') for uid in UIDS]
    assert set(arms) == {'control', 'test'}
    assert 0.47 < arms.count('test') / len(arms) < 0.53


def test_two_keys_split_the_same_accounts_independently():
    world = World(rule('exp-a', {}), rule('exp-b', {}))
    pairs = [(found['exp-a'].arm, found['exp-b'].arm) for found in (world.ask(uid, 'exp-a', 'exp-b') for uid in UIDS)]
    # Every account is in both experiments, and knowing one arm says nothing about the other.
    for combination in (('control', 'control'), ('control', 'test'), ('test', 'control'), ('test', 'test')):
        assert 0.22 < pairs.count(combination) / len(pairs) < 0.28


def test_weights_and_arm_names_come_from_the_rule():
    world = World(rule('exp-a', {'arms': {'control': 10, 'short': 45, 'long': 45}}))
    arms = [world.arm(uid, 'exp-a') for uid in UIDS]
    assert 0.08 < arms.count('control') / len(arms) < 0.12
    assert 0.42 < arms.count('short') / len(arms) < 0.48
    assert 0.42 < arms.count('long') / len(arms) < 0.48


def test_a_new_split_moves_only_accounts_not_assigned_yet():
    world = World(rule('exp-a', {}))
    before = {uid: world.arm(uid, 'exp-a') for uid in UIDS[:1000]}
    world.rules['exp-a'] = rule('exp-a', {'arms': {'control': 5, 'test': 95}})
    assert {uid: world.arm(uid, 'exp-a') for uid in UIDS[:1000]} == before
    later = [world.arm(uid, 'exp-a') for uid in UIDS[1000:]]
    assert later.count('test') / len(later) > 0.92


def test_the_arm_payload_is_served_and_the_rule_config_is_not():
    world = World(rule('exp-a', {'arms': {'control': 1, 'test': 1}, 'payloads': {'test': {'title': 'Wear Omi'}}}))
    found = [world.ask(uid, 'exp-a')['exp-a'] for uid in UIDS[:50]]
    assert {a.payload for a in found if a.arm == 'test'} == {'{"title":"Wear Omi"}'}
    assert {a.payload for a in found if a.arm == 'control'} == {None}


def test_one_exposure_per_account_and_experiment_with_arm_platform_and_build():
    world = World(rule('exp-a', {}), rule('exp-b', {}))
    first = world.ask('account-1', 'exp-a', 'exp-b', platform='android', build='1801')
    for _ in range(3):
        assert world.ask('account-1', 'exp-a', 'exp-b', platform='ios', build='1900').keys() == first.keys()
    assert sorted(world.exposures) == [
        ('account-1', 'exp-a', first['exp-a'].arm, 'android', 1801),
        ('account-1', 'exp-b', first['exp-b'].arm, 'android', 1801),
    ]


def test_no_arm_is_served_until_posthog_took_the_exposure():
    world = World(rule('exp-a', {}), rule('exp-b', {}), posthog_up=False)
    assert world.ask('account-1', 'exp-a', 'exp-b') == {}
    stored = world.users['account-1'][store.USER_FIELD]['exp-a']['arm']
    world.posthog_up = True
    # The arm drawn while PostHog was down is the one recorded and served.
    assert world.arm('account-1', 'exp-a') == stored
    assert world.exposures == [('account-1', 'exp-a', stored, 'ios', 2000)]


def test_an_ordinary_flag_and_an_unknown_key_are_not_experiments():
    plain = omi_flags.FlagRule.from_doc('plain', {'active': True, 'rollout_percentage': 100, 'payload': '{"a": 1}'})
    world = World(plain)
    assert world.ask('account-1', 'plain', 'missing') == {}
    assert store.USER_FIELD not in world.users['account-1']


def test_an_inactive_rule_or_a_denied_account_gets_nothing_even_when_stored():
    world = World(rule('exp-a', {}))
    assert world.arm('account-1', 'exp-a') is not None
    world.rules['exp-a'] = rule('exp-a', {}, active=False)
    assert world.arm('account-1', 'exp-a') is None
    world.rules['exp-a'] = rule('exp-a', {}, deny_uids=['account-1'])
    assert world.arm('account-1', 'exp-a') is None


def test_rollout_zero_stops_enrolment_and_keeps_assigned_accounts():
    world = World(rule('exp-a', {}))
    kept = world.arm('account-1', 'exp-a')
    world.rules['exp-a'] = rule('exp-a', {}, rollout_percentage=0)
    assert world.arm('account-1', 'exp-a') == kept
    assert world.arm('account-2', 'exp-a') is None


def test_rollout_percentage_enrols_that_share():
    world = World(rule('exp-a', {}, rollout_percentage=25))
    enrolled = [uid for uid in UIDS if world.arm(uid, 'exp-a')]
    assert 0.22 < len(enrolled) / len(UIDS) < 0.28


def test_platform_limit_and_minimum_build():
    world = World(
        rule('exp-a', {}, platforms=['ios']), rule('exp-b', {'audience': {'min_build': {'ios': 1800, 'android': 1801}}})
    )
    assert world.arm('account-1', 'exp-a', platform='android') is None
    assert world.arm('account-1', 'exp-a', platform=None) is None
    assert world.arm('account-1', 'exp-a', platform='ios') is not None
    assert world.arm('account-2', 'exp-b', platform='ios', build='1799') is None
    assert world.arm('account-2', 'exp-b', platform='ios', build=None) is None
    assert world.arm('account-2', 'exp-b', platform=None, build='9999') is None
    assert world.arm('account-2', 'exp-b', platform='android', build='1801') is not None
    # Assigned once, the account keeps its arm on an older build.
    assert world.arm('account-2', 'exp-b', platform='ios', build='1') is not None


def test_nobody_is_enrolled_before_the_start_time():
    world = World(rule('exp-a', {'start': '2026-12-22T00:00:00Z'}))
    assert world.arm('account-1', 'exp-a', now=NOW) is None
    assert world.exposures == []
    assert world.arm('account-1', 'exp-a', now=NOW + timedelta(days=1)) is not None


def test_override_is_served_without_a_stored_arm_or_an_exposure():
    world = World(rule('exp-a', {'overrides': {'account-1': 'test'}}))
    assert world.arm('account-1', 'exp-a') == 'test'
    assert world.users['account-1'] == {} and world.exposures == []


def test_a_retired_arm_is_no_longer_served_or_redrawn():
    world = World(rule('exp-a', {'arms': {'control': 1, 'old': 1000}}))
    assert world.arm('account-1', 'exp-a') == 'old'
    world.rules['exp-a'] = rule('exp-a', {'arms': {'control': 1, 'new': 1}})
    assert world.arm('account-1', 'exp-a') is None
    assert world.users['account-1'][store.USER_FIELD]['exp-a']['arm'] == 'old'


def test_an_account_that_is_gone_is_not_assigned():
    world = World(rule('exp-a', {}))
    found = experiments.assignments(
        'gone', ['exp-a'], platform='ios', build='1', now=NOW, rules=world.rules, read_user=lambda uid: None
    )
    assert found == []


def test_a_failed_account_read_serves_the_default_and_reports_it(monkeypatch):
    seen = []
    monkeypatch.setattr(experiments, 'record_fallback', lambda **labels: seen.append(labels['failure_subtype']))

    def broken(uid):
        raise TimeoutError

    world = World(rule('exp-a', {}))
    found = experiments.assignments(
        'account-1', ['exp-a'], platform='ios', build='1', now=NOW, rules=world.rules, read_user=broken
    )
    assert found == [] and seen == ['account_read_TimeoutError']


# ------------------------------------------------------------------ audience


def facts(plan='free', paired_days_ago=None, wore_days_ago=None, first_recording_days_ago=None, proven=True):
    def build(uid, user, now):
        subscription = {'plan': 'free'}
        if plan != 'free':
            subscription = {
                'plan': 'unlimited',
                'trial_end': (now + timedelta(days=3)).timestamp() if plan == 'trial' else None,
            }
        user = {'subscription': subscription}
        if paired_days_ago is not None:
            user['paired_pendants'] = {'hash': {'first_paired_at': now - timedelta(days=paired_days_ago)}}
        history = None
        if wore_days_ago is not None:
            history = PendantHistory(now - timedelta(days=wore_days_ago), proven, ())
        first = None if first_recording_days_ago is None else now - timedelta(days=first_recording_days_ago)
        return experiments.Facts(
            uid,
            user,
            now,
            pendant_history=lambda *_: history,
            proven_pendant=lambda *_: proven,
            first_pendant_end=lambda _: first,
        )

    return build


@pytest.mark.parametrize(
    'audience, account, enrolled',
    [
        ({}, facts(), True),
        ({'plans': ['trial']}, facts(plan='trial'), True),
        ({'plans': ['trial']}, facts(plan='paying'), False),
        ({'plans': ['paying']}, facts(plan='paying'), True),
        ({'plans': ['trial', 'paying']}, facts(plan='free'), False),
        ({'plans': ['free']}, facts(plan='free'), True),
        ({'owner': True}, facts(), False),
        ({'owner': True}, facts(paired_days_ago=300), True),
        ({'owner': True}, facts(wore_days_ago=40, first_recording_days_ago=90), True),
        # A pendant-source row nothing proves a pendant's does not make an owner.
        ({'owner': True}, facts(wore_days_ago=1, proven=False), False),
        ({'wore_within_days': 7}, facts(wore_days_ago=2, first_recording_days_ago=90), True),
        ({'wore_within_days': 7}, facts(wore_days_ago=9, first_recording_days_ago=90), False),
        ({'wore_within_days': 7}, facts(paired_days_ago=1), False),
        ({'first_connection_within_days': 7}, facts(paired_days_ago=3), True),
        ({'first_connection_within_days': 7}, facts(paired_days_ago=8), False),
        ({'first_connection_within_days': 7}, facts(wore_days_ago=0, first_recording_days_ago=2), True),
        # An owner of a year who pairs again on a newer build is not a new owner.
        (
            {'first_connection_within_days': 7},
            facts(paired_days_ago=1, wore_days_ago=0, first_recording_days_ago=365),
            False,
        ),
        ({'first_connection_within_days': 7, 'plans': ['trial']}, facts(plan='trial', paired_days_ago=1), True),
        ({'first_connection_within_days': 7, 'plans': ['trial']}, facts(plan='free', paired_days_ago=1), False),
    ],
)
def test_audience(audience, account, enrolled):
    world = World(rule('exp-a', {'audience': audience}), facts=account)
    assert (world.arm('account-1', 'exp-a') is not None) is enrolled
    assert len(world.exposures) == int(enrolled)


def test_the_allow_list_skips_the_audience_and_the_rollout():
    world = World(
        rule('exp-a', {'audience': {'owner': True}}, rollout_percentage=0, allow_uids=['account-1']), facts=facts()
    )
    assert world.arm('account-1', 'exp-a') is not None
    assert world.arm('account-2', 'exp-a') is None


def test_pendant_rows_are_not_read_for_a_plan_only_audience_or_a_stored_arm():
    reads = []

    def history(uid, rows):
        reads.append(uid)
        return None

    def build(uid, user, now):
        return experiments.Facts(uid, {'subscription': {'plan': 'free'}}, now, pendant_history=history)

    world = World(rule('exp-a', {'audience': {'plans': ['paying'], 'owner': True}}), rule('exp-b', {}), facts=build)
    assert world.ask('account-1', 'exp-a', 'exp-b').keys() == {'exp-b'}
    assert world.ask('account-1', 'exp-a', 'exp-b').keys() == {'exp-b'}
    assert reads == []


UNTIL = datetime(2027, 1, 8, tzinfo=timezone.utc)
OUTSIDE = {'outside_paywall_tests': {'hard_position': '2027-01-08T00:00:00Z'}}
ONBOARDED = {'onboarding': {'completed': True}}


@pytest.mark.parametrize(
    'user, before, after',
    [
        (ONBOARDED, True, True),
        ({'onboarding': {'device_onboarding_completed': True}}, True, True),
        ({**ONBOARDED, 'paywall_tests': {'hard_position': {'arm': 'hard_start'}}}, False, True),
        # An arm of another onboarding paywall test does not count.
        ({**ONBOARDED, 'paywall_tests': {'placement': {'arm': 'both'}}}, True, True),
        # Still in onboarding: the paywall test may draw it minutes later.
        ({}, False, True),
        ({'onboarding': {'completed': False}}, False, True),
    ],
)
def test_accounts_of_an_onboarding_paywall_test_wait_for_its_read(user, before, after):
    for now, enrolled in ((UNTIL - timedelta(seconds=1), before), (UNTIL, after)):
        world = World(rule('exp-a', {'audience': OUTSIDE}), users={'account-1': dict(user)})
        assert (world.arm('account-1', 'exp-a', now=now) is not None) is enrolled
        assert len(world.exposures) == int(enrolled)


def test_an_account_already_assigned_keeps_its_arm_when_a_paywall_test_is_left_out():
    world = World(rule('exp-a', {}))
    arm = world.arm('account-1', 'exp-a')
    world.users['account-1']['paywall_tests'] = {'hard_position': {'arm': 'soft_start'}}
    world.rules['exp-a'] = rule('exp-a', {'audience': OUTSIDE})
    assert arm is not None and world.arm('account-1', 'exp-a') == arm


def test_the_left_out_test_names_are_the_stored_ones_and_the_account_read_carries_them():
    assert set(experiments.PAYWALL_TESTS) == {
        paywall_tests.TRIAL_TERMS_FIELD,
        paywall_tests.PLACEMENT_FIELD,
        paywall_tests.HARD_POSITION_FIELD,
    }
    asked = []

    class Client:
        def collection(self, _):
            return self

        def document(self, _):
            return self

        def get(self, *, field_paths, timeout):
            asked.extend(field_paths)
            return SimpleNamespace(exists=True, to_dict=lambda: {})

    store.read_user('account-1', firestore_client=Client())
    assert {'paywall_tests', 'onboarding', 'subscription'} <= set(asked)


@pytest.mark.parametrize(
    'experiment',
    [
        {'audience': {'outside_paywall_tests': {'hard': '2027-01-08T00:00:00Z'}}},
        {'audience': {'outside_paywall_tests': {'hard_position': '2027-01-08'}}},
        {'audience': {'outside_paywall_tests': ['hard_position']}},
        {'arms': {'only': 1}},
        {'arms': {'control': 0, 'test': 1}},
        {'arms': {'control': True, 'test': 1}},
        {'audience': {'owners': True}},
        {'audience': {'wore_within_days': 0}},
        {'audience': {'plans': ['pro']}},
        {'audience': {'min_build': {'windows': 3}}},
        {'payloads': {'missing': {}}},
        {'overrides': {'account-1': 'missing'}},
        {'start': 'tomorrow'},
        {'start': '2026-12-22T00:00:00'},
        {'weights': {'control': 1}},
    ],
)
def test_an_unreadable_experiment_assigns_nobody_and_reports_it(monkeypatch, experiment):
    seen = []
    monkeypatch.setattr(experiments, 'record_fallback', lambda **labels: seen.append(labels['failure_subtype']))
    with pytest.raises(experiments.InvalidExperimentConfig):
        experiments.config_from(experiment)
    world = World(rule('exp-a', experiment))
    assert world.arm('account-1', 'exp-a') is None
    assert seen == ['invalid_experiment_config']


def test_the_exposure_event_is_the_one_posthog_experiments_read(monkeypatch):
    sent = []
    monkeypatch.setattr(experiments, 'emit_product_event', lambda **event: sent.append(event) or True)
    record = {'arm': 'test', 'assigned_at': NOW, 'platform': 'android', 'build': 1801}
    assert experiments._expose('account-1', 'exp-a', record)
    assert experiments._expose('account-1', 'exp-a', record)
    first, again = sent
    assert first['event'] == '$feature_flag_called' and first['uid'] == 'account-1'
    assert first['timestamp'] == NOW and first['server_assigned'] is True
    assert first['properties'] == {
        '$feature_flag': 'exp-a',
        '$feature_flag_response': 'test',
        '$feature/exp-a': 'test',
        'assignment': 'server',
        'source_platform': 'android',
        'app_build': 1801,
        '$insert_id': first['properties']['$insert_id'],
    }
    # A replay is the same PostHog event, and another experiment's is not.
    assert again['properties']['$insert_id'] == first['properties']['$insert_id']
    experiments._expose('account-1', 'exp-b', record)
    assert sent[2]['properties']['$insert_id'] != first['properties']['$insert_id']


@pytest.mark.parametrize('service', ['backend', ''])
def test_the_api_service_may_record_only_an_exposure_it_assigned(monkeypatch, service):
    monkeypatch.setenv('K_SERVICE', service)
    monkeypatch.setenv('POSTHOG_EXPERIMENT_CAPTURE_TOKEN', 'phc_experiment')
    monkeypatch.setenv('POSTHOG_PROJECT_API_KEY', 'disabled')
    telemetry.set_product_telemetry_client_for_tests(None)
    sdk = SimpleNamespace(capture=lambda **_: True)
    monkeypatch.setattr(telemetry.importlib, 'import_module', lambda _: SimpleNamespace(Posthog=lambda **_: sdk))
    assert telemetry.get_server_posthog_client('$feature_flag_called', server_assigned=True) is sdk
    assert telemetry.get_server_posthog_client('$feature_flag_called') is (None if service else sdk)
    assert telemetry.get_server_posthog_client('Skip Day Recording Days', server_assigned=True) is (
        None if service else sdk
    )
    telemetry.set_product_telemetry_client_for_tests(None)


# ------------------------------------------------------------------ route


def test_the_route_answers_only_the_experiments_the_caller_is_in(monkeypatch):
    asked = {}

    def assignments(uid, keys, *, platform, build):
        asked.update(uid=uid, keys=keys, platform=platform, build=build)
        return [
            experiments.Assignment('exp-a', 'test', '{"title":"Wear Omi"}'),
            experiments.Assignment('exp-b', 'control'),
        ]

    monkeypatch.setattr(router_module.flag_experiments, 'assignments', assignments)
    app = FastAPI()
    app.include_router(router_module.router)
    app.dependency_overrides[get_current_user_uid] = lambda: 'account-1'
    client = TestClient(app)
    response = client.post(
        '/v1/experiments/assignments',
        json={'keys': ['exp-a', 'exp-b', 'exp-c']},
        headers={'X-App-Platform': 'android', 'X-App-Build': '1801'},
    )
    assert response.status_code == 200
    assert response.json() == {
        'assignments': [
            {'key': 'exp-a', 'arm': 'test', 'payload_json': '{"title":"Wear Omi"}'},
            {'key': 'exp-b', 'arm': 'control', 'payload_json': None},
        ]
    }
    assert asked == {'uid': 'account-1', 'keys': ['exp-a', 'exp-b', 'exp-c'], 'platform': 'android', 'build': '1801'}
    too_many = client.post('/v1/experiments/assignments', json={'keys': [f'k{n}' for n in range(21)]})
    assert too_many.status_code == 422


# ------------------------------------------------------------------ CLI: start, change, preview

from unittest.mock import Mock  # noqa: E402

from scripts import flag_experiment_preview as preview  # noqa: E402
from scripts import omi_flags as cli  # noqa: E402

ENTRY = {
    'key': 'exp-a',
    'surfaces': ['backend'],
    'lifecycle': 'experiment',
    'posthog': {'row': 'expected', 'role': 'readout'},
}


@pytest.fixture
def flag_cli(monkeypatch):
    """The CLI over an in-memory store: ``state['rule']`` is the stored rule, ``state['per_day']`` the preview."""
    state = {'rule': None, 'per_day': 500, 'previews': 0, 'reasons': [], 'preflight': Mock()}

    def write(client, key, written, reason, *, expected):
        state['rule'] = written
        state['reasons'].append(reason)

    def estimate(parsed, config, *, now, sample):
        state['previews'] += 1
        return {'expected': {'first_day': 0, 'first_week': state['per_day'] * 7, 'per_day': state['per_day']}}

    monkeypatch.setattr(cli, 'load_registry', lambda: {'exp-a': ENTRY})
    monkeypatch.setattr(cli, '_client', lambda args: object())
    monkeypatch.setattr(cli.store, 'read_all', lambda client: (1, {'exp-a': state['rule']} if state['rule'] else {}))
    monkeypatch.setattr(cli, '_write', write)
    monkeypatch.setattr(cli.flag_experiment_preview, 'estimate', estimate)
    monkeypatch.setattr(cli.live_preflight, 'require', state['preflight'])
    return state


def start(*options):
    return cli.main(['experiment-start', 'exp-a', *options, '--reason', 'start', '--yes'])


def stored_experiment(state):
    return json.loads(state['rule']['payload'])['experiment']


@pytest.mark.parametrize('arms', [('control=50', 'test=50'), ('control=1', 'test=3')])
def test_start_does_not_warn_at_or_above_quarter_share(flag_cli, capsys, arms):
    assert start('--arms', *arms) == 0
    assert 'Warning:' not in capsys.readouterr().err


@pytest.mark.parametrize('arms, multiplier', [(('control=10', 'test=90'), '2.78x'), (('a=3', 'b=1', 'c=1'), '1.30x')])
def test_start_warns_about_uneven_split_without_blocking(flag_cli, capsys, arms, multiplier):
    assert start('--arms', *arms) == 0
    warning = capsys.readouterr().err
    assert 'Warning:' in warning and multiplier in warning and '50/50' in warning


def test_one_command_starts_an_experiment_the_server_can_serve(flag_cli):
    assert (
        start('--arms', 'control=20', 'test=80', '--audience', 'wearers', '--arm-payload', 'test={"title": "Hi"}') == 0
    )
    written = flag_cli['rule']
    assert written['active'] is True and written['rollout_percentage'] == 100 and written['surfaces'] == ['backend']
    assert stored_experiment(flag_cli) == {
        'arms': {'control': 20.0, 'test': 80.0},
        'audience': {'wore_within_days': 7},
        'payloads': {'test': {'title': 'Hi'}},
    }
    # A new rule raises exposure, so the live preflight is asked, as for `set`.
    flag_cli['preflight'].assert_called_once_with('exp-a', 100.0, None)
    world = World(
        omi_flags.FlagRule.from_doc('exp-a', written), facts=facts(wore_days_ago=1, first_recording_days_ago=30)
    )
    found = [world.ask(uid, 'exp-a').get('exp-a') for uid in UIDS[:400]]
    assert all(found) and 0.74 < [a.arm for a in found].count('test') / len(found) < 0.86


@pytest.mark.parametrize(
    'options, audience',
    [
        ((), {}),
        (('--audience', 'all'), {}),
        (('--audience', 'owners'), {'owner': True}),
        (('--audience', 'wearers', '--days', '3'), {'wore_within_days': 3}),
        (('--audience', 'new-owners'), {'first_connection_within_days': 7}),
        (('--audience', 'new-owners', '--plans', 'trial'), {'first_connection_within_days': 7, 'plans': ['trial']}),
        (
            ('--plans', 'paying', '--min-build', 'ios=1800', 'android=1801'),
            {'plans': ['paying'], 'min_build': {'ios': 1800, 'android': 1801}},
        ),
        (
            ('--plans', 'free', '--outside-paywall-test', 'hard_position=2027-01-08T00:00:00Z'),
            {'plans': ['free'], **OUTSIDE},
        ),
    ],
)
def test_audience_options(flag_cli, options, audience):
    assert start(*options) == 0
    assert stored_experiment(flag_cli).get('audience', {}) == audience


def test_expired_paywall_exclusion_warns_without_blocking_start(flag_cli, capsys):
    assert start('--outside-paywall-test', 'hard_position=2020-01-01T00:00:00Z') == 0
    assert 'hard_position has expired' in capsys.readouterr().err
    assert flag_cli['rule']['active']


def test_a_start_under_150_people_a_day_is_refused_unless_a_reason_is_given(flag_cli, capsys):
    flag_cli['per_day'] = 149
    assert start('--audience', 'new-owners') == 2
    assert 'about 149 people a day' in capsys.readouterr().err
    assert flag_cli['rule'] is None
    assert start('--audience', 'new-owners', '--accept-low-enrolment', 'short') == 2
    assert start('--audience', 'new-owners', '--accept-low-enrolment', 'a one-week pilot of the copy') == 0
    assert flag_cli['reasons'] == ['start accept_low_enrolment:a one-week pilot of the copy']
    flag_cli['per_day'] = 150
    assert start('--audience', 'wearers') == 0


def test_changing_the_split_keeps_the_rest_and_does_not_count_enrolment_again(flag_cli):
    assert start('--audience', 'wearers', '--arm-payload', 'test={"title": "Hi"}') == 0
    assert flag_cli['previews'] == 1
    assert start('--arms', 'control=10', 'test=90') == 0
    assert flag_cli['previews'] == 1
    assert stored_experiment(flag_cli) == {
        'arms': {'control': 10.0, 'test': 90.0},
        'audience': {'wore_within_days': 7},
        'payloads': {'test': {'title': 'Hi'}},
    }
    # Another audience can change who is enrolled: it is counted again.
    assert start('--audience', 'owners') == 0
    assert flag_cli['previews'] == 2
    # Neither change raised the rollout or the activation, so the live preflight ran once, at the start.
    assert flag_cli['preflight'].call_count == 1


@pytest.mark.parametrize(
    'options',
    [
        ('--arms', 'control=1'),
        ('--arms', 'control=1', 'control=2'),
        ('--arms', 'control=x', 'test=1'),
        ('--days', '7'),
        ('--audience', 'owners', '--days', '7'),
        ('--audience', 'wearers', '--days', '0'),
        ('--arm-payload', 'missing={}'),
        ('--arm-payload', 'test=not-json'),
        ('--override', 'account-1=missing'),
        ('--start', 'tomorrow'),
        ('--outside-paywall-test', 'hard_position=2027-01-08'),
        ('--outside-paywall-test', 'unknown=2027-01-08T00:00:00Z'),
    ],
)
def test_options_the_server_could_not_serve_write_nothing(flag_cli, options):
    assert start(*options) == 2
    assert flag_cli['rule'] is None and flag_cli['previews'] == 0


def test_a_key_outside_the_registry_is_not_started(flag_cli, monkeypatch):
    monkeypatch.setattr(cli, 'load_registry', lambda: {})
    assert start() == 2
    assert flag_cli['rule'] is None


def test_dry_run_prints_the_receipt_and_writes_nothing(flag_cli, monkeypatch, capsys):
    monkeypatch.setattr(cli, '_print_set_receipt', lambda *args: print('RECEIPT'))
    assert cli.main(['experiment-start', 'exp-a', '--reason', 'look', '--dry-run']) == 0
    assert capsys.readouterr().out == 'RECEIPT\n'
    assert flag_cli['rule'] is None


class _Docs:
    def __init__(self, rows):
        self.rows = rows

    def collection(self, name):
        return self

    def where(self, filter):
        return self

    def select(self, fields):
        return self

    def stream(self):
        return [SimpleNamespace(id=uid, to_dict=lambda user=user: user) for uid, user in self.rows.items()]


def _accounts(count, **user):
    return {
        f'account-{n}': {
            'last_active_at_mobile': NOW - timedelta(hours=2 if n % 2 else 60),
            'last_active_os': 'ios' if n % 4 else 'android',
            'subscription': {'plan': 'unlimited' if n % 5 == 0 else 'free'},
            **user,
        }
        for n in range(count)
    }


def test_preview_counts_the_accounts_the_rule_would_enrol():
    client = _Docs(_accounts(1000))
    everyone = preview.estimate(rule('exp-a', {}), experiments.Config(), now=NOW, firestore_client=client)
    assert everyone['active_accounts'] == {'last_24h': 500, 'last_7d': 1000}
    assert everyone['expected'] == {'first_day': 500, 'first_week': 1000, 'per_day': 143}
    paying = experiments.config_from({'audience': {'plans': ['paying']}})
    android = rule('exp-a', {'audience': {'plans': ['paying']}}, platforms=['android'])
    assert preview.estimate(android, paying, now=NOW, firestore_client=client)['expected']['first_week'] == 50
    half = preview.estimate(
        rule('exp-a', {}, rollout_percentage=50), experiments.Config(), now=NOW, firestore_client=client
    )
    assert 440 < half['expected']['first_week'] < 560
    off = preview.estimate(rule('exp-a', {}, active=False), experiments.Config(), now=NOW, firestore_client=client)
    assert off['expected']['first_week'] == 0
    outside = rule('exp-a', {'audience': OUTSIDE})
    outside_config = experiments.config_from({'audience': OUTSIDE})
    assert preview.estimate(outside, outside_config, now=NOW, firestore_client=client)['expected']['first_week'] == 0
    client.rows['account-1'].update(ONBOARDED)
    assert preview.estimate(outside, outside_config, now=NOW, firestore_client=client)['expected']['first_week'] == 1


def test_preview_scales_a_pendant_audience_from_a_sample_and_prints_no_account():
    client = _Docs(_accounts(1000))
    wearers = experiments.config_from({'audience': {'wore_within_days': 7}})

    def wears_if_even(uid, user, now):
        worn = 1 if int(uid.rsplit('-', 1)[1]) % 2 == 0 else None
        return facts(wore_days_ago=worn, first_recording_days_ago=90)(uid, user, now)

    found = preview.estimate(
        rule('exp-a', {'audience': {'wore_within_days': 7}}),
        wearers,
        now=NOW,
        sample=200,
        firestore_client=client,
        facts_for=wears_if_even,
    )
    assert found['sampled']['accounts'] == 200 and found['sampled']['of'] == 1000
    low, high = found['sampled']['first_week_95']
    assert low < 500 < high and low <= found['expected']['first_week'] <= high
    # Even accounts were last active 60 hours ago, so none of the wearers is in the first day.
    assert found['expected']['first_day'] == 0
    assert 'account-' not in json.dumps(found)


def test_the_emulator_check_seeds_rules_the_resolver_reads_as_experiments():
    """The store-shape check needs the Firestore emulator, so no unit run executes it. Its seed rule is checked
    here: a rule the resolver read as an ordinary flag would make that check pass on nothing."""
    from scripts import flag_experiments_emulator_test as emulator_check

    config = experiments.parse_payload(emulator_check._rule({})['payload'])
    assert config is not None and [name for name, _ in config.arms] == ['control', 'test']
    assert len(set(emulator_check.KEYS)) == 2
