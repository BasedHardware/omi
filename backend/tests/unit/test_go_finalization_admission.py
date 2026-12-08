"""SCA-3883 item 3: Go finalization admission is runtime config that fails closed."""

import asyncio
from pathlib import Path

import pytest

from config import rollout_cohorts as policy
from database import rollout_cohorts as store
from scripts import rollout_cohort
from scripts.rollout import go_finalization_cohort as cli, live_preflight
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import rollout_cohorts as resolver
from utils.rollout import go_finalization_admission as admission

UID = 'synthetic-owner-1'


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Reader:
    """Scripted switch reads; each call pops the next outcome (env dict, None, or Exception)."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        value = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(value, Exception):
            raise value
        return value


def env(percent, **other_percents):
    percents = dict(other_percents)
    if percent is not None:
        percents['go-finalization'] = percent
    return {'percents': percents}


@pytest.fixture
def member(monkeypatch):
    members = {UID}
    monkeypatch.setattr(policy, 'in_rollout_cohort', lambda uid, name: name == 'go-finalization' and uid in members)
    return members


def configure(*outcomes):
    clock = Clock()
    reader = Reader(*outcomes)
    admission.configure_switch_reader(reader, clock)
    return reader, clock


@pytest.mark.parametrize(
    'outcome',
    [None, env(None), env(99.9), env(0), env('100'), env(True), {'percents': 'x'}, RuntimeError('unavailable')],
)
def test_switch_fails_closed_unless_exactly_100(member, outcome):
    configure(outcome)
    assert admission.go_finalization_decision(UID) == ('python', 'closed')


def test_open_switch_admits_members_only(member):
    configure(env(100))
    assert admission.go_finalization_decision(UID) == ('go', 'admitted')
    assert admission.go_finalization_decision('synthetic-other') == ('python', 'not_member')


def test_owner_bucket_stability():
    assert admission._owner_bucket('synthetic-owner-1') == 2155
    assert admission._owner_bucket('synthetic-other') == 4669
    assert admission._owner_bucket('őwner') == 6181


def test_bucket_ramp_is_monotonic_and_uses_one_read_per_refresh(member):
    reader, clock = configure(*(env(100, **{store.GO_FINALIZATION_BUCKET_PERCENT: p}) for p in (0, 20, 50, 100)))
    owners = {UID, *(f'synthetic-{i}' for i in range(200))}
    cohorts = []
    for _ in range(4):
        cohorts.append({uid for uid in owners if admission.go_finalization_decision(uid)[0] == 'go'})
        clock.now += admission.TTL_SECONDS
    assert cohorts[0] == member
    assert cohorts[0] < cohorts[1] < cohorts[2] < cohorts[3] == owners
    assert reader.calls == 4


def test_bucket_threshold_is_exclusive_and_skips_membership(monkeypatch, member):
    reader, clock = configure(
        env(100, **{store.GO_FINALIZATION_BUCKET_PERCENT: 33.34}),
        env(100, **{store.GO_FINALIZATION_BUCKET_PERCENT: 33.35}),
    )
    assert admission.go_finalization_decision('synthetic-33') == ('python', 'not_member')
    monkeypatch.setattr(policy, 'in_rollout_cohort', lambda *args: pytest.fail('bucket must bypass membership'))
    clock.now += admission.TTL_SECONDS
    assert admission.go_finalization_decision('synthetic-33') == ('go', 'bucket')
    assert reader.calls == 2


def test_close_overrides_bucket_and_membership_after_refresh(member):
    reader, clock = configure(
        env(100, **{store.GO_FINALIZATION_BUCKET_PERCENT: 100}),
        env(0, **{store.GO_FINALIZATION_BUCKET_PERCENT: 100}),
    )
    assert admission.go_finalization_decision('synthetic-other') == ('go', 'bucket')
    clock.now += admission.TTL_SECONDS
    assert admission.go_finalization_decision('synthetic-other') == ('python', 'closed')
    assert admission.go_finalization_decision(UID) == ('python', 'closed')
    assert reader.calls == 2


@pytest.mark.parametrize('value', [None, '20', True, [], {}, -1, 101, float('nan'), float('inf')])
def test_malformed_bucket_reads_as_zero_from_firestore(monkeypatch, member, value):
    db = StrictFirestore()
    db.rows[(store.COLLECTION, store.RAMP_DOC_ID)] = {
        'schema_version': store.RAMP_SCHEMA_VERSION,
        'revision': 1,
        'envs': {'local': env(100, **{store.GO_FINALIZATION_BUCKET_PERCENT: value})},
    }
    monkeypatch.setattr(store, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(admission, 'deployment_env', lambda: 'local')
    admission.configure_switch_reader(admission._default_read, Clock())
    assert store.read_ramp(firestore_client=db)['envs']['local']['percents'][store.GO_FINALIZATION_BUCKET_PERCENT] == 0
    assert admission.go_finalization_decision('synthetic-other') == ('python', 'not_member')
    assert admission.go_finalization_decision(UID) == ('go', 'admitted')


def test_membership_error_is_a_negative_grant(monkeypatch):
    configure(env(100.0))

    def boom(uid, name):
        raise policy.RolloutCohortUnavailable('unknown')

    monkeypatch.setattr(policy, 'in_rollout_cohort', boom)
    assert admission.go_finalization_decision(UID) == ('python', 'not_member')


def test_cached_value_bounds_how_long_open_survives_a_close(member):
    reader, clock = configure(env(100), env(0))
    assert admission.go_finalization_decision(UID)[0] == 'go'
    clock.now += admission.TTL_SECONDS - 1
    assert admission.go_finalization_decision(UID)[0] == 'go'  # within TTL: no second read
    assert reader.calls == 1
    clock.now += 1
    assert admission.go_finalization_decision(UID) == ('python', 'closed')
    assert reader.calls == 2


def test_read_error_closes_and_never_serves_last_known_good(member):
    reader, clock = configure(env(100), RuntimeError('down'), env(100))
    assert admission.go_finalization_decision(UID)[0] == 'go'
    clock.now += admission.TTL_SECONDS
    assert admission.go_finalization_decision(UID) == ('python', 'closed')
    # The failure is cached closed for the backoff, so waiters share one failed read.
    assert admission.go_finalization_decision(UID) == ('python', 'closed')
    assert reader.calls == 2
    clock.now += admission.ERROR_BACKOFF_SECONDS
    assert admission.go_finalization_decision(UID)[0] == 'go'
    assert reader.calls == 3


def test_event_loop_caller_uses_only_a_fresh_switch_snapshot(member):
    reader, _clock = configure(env(100))

    async def on_loop():
        return admission.go_finalization_decision(UID)

    assert asyncio.run(on_loop()) == ('python', 'closed')
    assert reader.calls == 0
    assert admission.go_finalization_decision(UID) == ('go', 'admitted')
    assert asyncio.run(on_loop()) == ('go', 'admitted')
    assert reader.calls == 1


def test_read_and_membership_errors_report_a_python_fallback(member, monkeypatch):
    calls = []
    monkeypatch.setattr(admission, 'record_fallback', lambda **kw: calls.append(kw))
    configure(RuntimeError('down'))
    assert admission.go_finalization_decision(UID) == ('python', 'closed')
    configure(env(100))

    def boom(uid, name):
        raise RuntimeError('unknown')

    monkeypatch.setattr(policy, 'in_rollout_cohort', boom)
    assert admission.go_finalization_decision(UID) == ('python', 'not_member')
    assert [(c['component'], c['to_mode'], c['reason'], c['outcome']) for c in calls] == [
        ('sync_dispatch', 'python_finalization', 'unavailable', 'degraded')
    ] * 2


def test_membership_write_refuses_to_write_back_a_malformed_sibling_flag():
    db = StrictFirestore()
    db.rows[('rollout_cohorts', UID)] = {'cohorts': {'dev': {'dream-agent': 'yes'}}}
    with pytest.raises(ValueError):
        store.write_go_finalization_membership(
            UID, 'prod', True, actor='lead', reason='ok', at='t', firestore_client=db
        )
    assert db.rows[('rollout_cohorts', UID)] == {'cohorts': {'dev': {'dream-agent': 'yes'}}}


def test_live_preflight_knows_every_ramp_name():
    assert live_preflight.RAMP_NAMES == frozenset(store.RAMP_NAMES)


def test_closed_and_non_member_paths_add_no_firestore_operations(monkeypatch):
    """The only Firestore access is the switch refresh; membership uses the shared cache."""
    reader, _clock = configure(env(None))
    seen = []
    monkeypatch.setattr(policy, 'in_rollout_cohort', lambda uid, name: seen.append(uid) or False)
    for _ in range(50):
        admission.go_finalization_decision(UID)
    assert reader.calls == 1 and seen == []  # closed never consults membership
    configure(env(100))
    for _ in range(50):
        assert admission.go_finalization_decision('synthetic-other') == ('python', 'not_member')


def test_admission_labels_exist_before_the_first_decision():
    labels = {tuple(sample.labels.values()) for sample in admission.ADMISSIONS.collect()[0].samples}
    assert labels == {
        ('python', 'closed'),
        ('python', 'not_member'),
        ('python', 'pin_declined'),
        ('go', 'admitted'),
        ('go', 'bucket'),
    }


@pytest.mark.parametrize('reason', ['admitted', 'bucket'])
def test_admission_counter_is_labelled_by_engine_and_reason_only(reason):
    before = admission.ADMISSIONS.labels('go', reason)._value.get()
    admission.record_admission('go', reason)
    assert admission.ADMISSIONS.labels('go', reason)._value.get() == before + 1
    assert admission.ADMISSIONS._labelnames == ('engine', 'reason')


def test_cohort_has_no_env_fallback_and_ramp_name_is_known():
    assert policy.COHORT_ENVS['go-finalization']() == ''
    assert 'go-finalization' in store.RAMP_NAMES


def test_membership_write_is_atomic_with_its_audit_row():
    db = StrictFirestore()
    db.rows[('rollout_cohorts', UID)] = {'cohorts': {'prod': {'dream-agent': True}}}
    before, after = store.write_go_finalization_membership(
        UID,
        'prod',
        True,
        actor='release-lead',
        reason='release_go_test',
        at='2026-11-23T09:00:00+00:00',
        firestore_client=db,
    )
    assert (before, after) == (None, True)
    assert db.rows[('rollout_cohorts', UID)]['cohorts']['prod'] == {'dream-agent': True, 'go-finalization': True}
    entries = [row for path, row in db.rows.items() if path[:3] == ('rollout_cohorts', UID, 'go_finalization_audit')]
    assert len(entries) == 1
    assert entries[0] | {} == {
        'cohort': 'go-finalization',
        'env': 'prod',
        'before': None,
        'after': True,
        'actor': 'release-lead',
        'reason': 'release_go_test',
        'at': '2026-11-23T09:00:00+00:00',
    }
    store.write_go_finalization_membership(
        UID, 'prod', False, actor='release-lead', reason='close', at='2026-11-23T09:01:00+00:00', firestore_client=db
    )
    entries = [row for path, row in db.rows.items() if path[:3] == ('rollout_cohorts', UID, 'go_finalization_audit')]
    assert sorted((str(row['before']), row['after']) for row in entries) == [('None', True), ('True', False)]


@pytest.mark.parametrize(
    'kwargs',
    [
        {'uid': '_ramp'},
        {'uid': '_audit-go-finalization'},
        {'env': 'staging'},
        {'member': 1},
        {'actor': ''},
        {'reason': 'Has Spaces'},
    ],
)
def test_membership_write_refuses_invalid_input_and_writes_nothing(kwargs):
    db = StrictFirestore()
    args = {'uid': UID, 'env': 'prod', 'member': True, 'actor': 'lead', 'reason': 'ok'} | kwargs
    with pytest.raises(ValueError):
        store.write_go_finalization_membership(
            args['uid'],
            args['env'],
            args['member'],
            actor=args['actor'],
            reason=args['reason'],
            at='t',
            firestore_client=db,
        )
    assert db.rows == {}


def _cli(tmp_path, *extra, uid=UID, factory=None):
    uid_file = tmp_path / 'uid'
    uid_file.write_text(uid)
    argv = ['--env', 'dev', '--uid-file', str(uid_file), '--add', '--actor', 'lead', '--reason', 'smoke', *extra]
    return cli.main(argv, client_factory=factory)


def test_cli_defaults_to_dry_run_and_writes_nothing(tmp_path, capsys):
    db = StrictFirestore()
    assert _cli(tmp_path, factory=lambda **kw: db) == 0
    out = capsys.readouterr().out
    assert '"dry_run": true' in out and UID not in out and db.rows == {}


def test_cli_apply_binds_env_to_project_and_never_prints_uid(tmp_path, capsys):
    db = StrictFirestore()
    calls = []
    assert _cli(tmp_path, '--apply', factory=lambda **kw: calls.append((kw['project'], kw['database'])) or db) == 0
    out = capsys.readouterr().out
    # Dev membership lives on the shared customer data plane the dev runtime reads.
    assert calls == [('based-hardware', 'omi-uc1')] and UID not in out and '"after": true' in out
    assert db.rows[('rollout_cohorts', UID)]['cohorts']['dev']['go-finalization'] is True
    assert _cli(tmp_path, '--database', '(default)') == 2


def test_cli_apply_requires_the_matching_operator_tier(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    assert _cli(tmp_path, '--apply') == 2
    assert 'prod-operator' in capsys.readouterr().err


def test_cli_hides_sdk_errors_and_rejects_multiline_uid_files(tmp_path, capsys):
    def broken(**kw):
        raise RuntimeError('projects/x/databases/(default)/documents/rollout_cohorts/' + UID)

    assert _cli(tmp_path, '--apply', factory=broken) == 1
    assert UID not in capsys.readouterr().err
    assert _cli(tmp_path, uid=UID + '\nsecond') == 2


def test_generic_cohort_cli_refuses_go_finalization(tmp_path):
    uid_file = tmp_path / 'uid'
    uid_file.write_text(UID)
    with pytest.raises(SystemExit):
        rollout_cohort.main(
            [
                '--uid-file',
                str(uid_file),
                '--cohort',
                'go-finalization',
                '--project',
                'based-hardware-dev',
                '--environment',
                'dev',
                '--add',
            ]
        )


def test_switch_reads_stay_outside_transaction_callbacks():
    """The decision is made before the creating transaction; the module never opens one."""
    text = (Path(__file__).parents[2] / 'utils/rollout/go_finalization_admission.py').read_text()
    assert 'transactional' not in text and 'run_transactional' not in text


def test_real_resolver_reports_unavailable_membership_as_a_fallback(monkeypatch):
    """A membership-store outage reaches the admission handler instead of reading as a miss."""
    calls = []
    monkeypatch.setattr(admission, 'record_fallback', lambda **kw: calls.append(kw))
    monkeypatch.setattr(policy, '_membership_resolver', resolver._in_rollout_cohort)
    monkeypatch.setattr(resolver._cache, 'get', lambda uid: None)  # the TTL reader's outage value
    configure(env(100))
    assert admission.go_finalization_decision(UID) == ('python', 'not_member')
    assert len(calls) == 1 and calls[0]['reason'] == 'unavailable'


def test_unbound_resolver_is_reported_as_unavailable(monkeypatch):
    calls = []
    monkeypatch.setattr(admission, 'record_fallback', lambda **kw: calls.append(kw))
    monkeypatch.setattr(policy, '_membership_resolver', None)
    configure(env(100))
    assert admission.go_finalization_decision(UID) == ('python', 'not_member')
    assert len(calls) == 1
