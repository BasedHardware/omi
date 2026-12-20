"""Offline checks for the Cloud Run evidence-ramp executor, guard and serving helpers.

No test reaches Cloud Run, Cloud Logging or GMP: transports, guards and floor
checks are in-memory fakes, and git fixtures are throwaway repositories.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from scripts import cloud_run_split_canary as canary
from scripts import guard_eval
from scripts import serving_has

ROOT = Path(__file__).resolve().parents[3]


def git(repo, *args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
    for name in ('GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL'):
        env.pop(name, None)
    return subprocess.run(
        ['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-C', str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


class FakeTransport:
    def __init__(self, traffic, tags=()):
        self.tags = tuple(tags)
        self.state = canary.TrafficState('uid', 'etag-0', dict(traffic), dict(traffic), self.tags)
        self.moves = []

    def read(self, timeout=15):
        return self.state

    def replace(self, state, target):
        assert state.etag == self.state.etag
        self.moves.append(dict(target))
        etag = f'etag-{len(self.moves)}'
        self.state = canary.TrafficState('uid', etag, dict(target), dict(target), self.tags)


PLAN = 'holdback-v1;backend-old;backend-old=100;0;900'
LEGACY_PLAN = 'holdback-v1;backend-old;backend-old=100;5;7200'
NOW = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)


def run_promote(transport, guard_verdict, floor):
    checked = []

    def floor_check(revision):
        checked.append(revision)
        return floor(revision)

    clock = [NOW]

    def sleep(seconds):
        clock[0] += timedelta(seconds=max(seconds, 0))

    result = None
    error = None
    try:
        result = canary.promote(
            'backend',
            PLAN,
            'backend-new',
            transport,
            lambda *_args: (guard_verdict, False),
            floor_check=floor_check,
            sleep=sleep,
            now=lambda: clock[0],
        )
    except (ValueError, RuntimeError) as exc:
        error = exc
    return result, error, checked


def test_inverse_below_release_floor_refuses_before_any_traffic_move():
    transport = FakeTransport({'backend-old': 100})
    _, error, checked = run_promote(transport, 'TRIP', lambda revision: revision != 'backend-old')
    assert str(error) == 'release_floor_rejected'
    assert checked == ['backend-old']
    assert transport.moves == []


def test_candidate_below_release_floor_refuses_before_any_traffic_move():
    transport = FakeTransport({'backend-old': 100})
    _, error, checked = run_promote(transport, 'PASS', lambda revision: revision != 'backend-new')
    assert str(error) == 'release_floor_rejected'
    assert checked == ['backend-old', 'backend-new']
    assert transport.moves == []


@pytest.mark.parametrize('answer', [None, 1, 'true'])
def test_floor_check_must_answer_exactly_true(answer):
    transport = FakeTransport({'backend-old': 100})
    _, error, _ = run_promote(transport, 'PASS', lambda _revision: answer)
    assert str(error) == 'release_floor_rejected'
    assert transport.moves == []


def test_trip_restores_only_a_floor_checked_inverse():
    transport = FakeTransport({'backend-old': 100})
    _, error, checked = run_promote(transport, 'TRIP', lambda _revision: True)
    assert str(error) == 'holdback_guard_tripped'
    assert checked == ['backend-old', 'backend-new', 'backend-old']
    assert transport.moves == [{'backend-new': 10, 'backend-old': 90}, {'backend-old': 100}]


def test_pass_promotes_after_floor_checks():
    transport = FakeTransport({'backend-old': 100})
    result, error, checked = run_promote(transport, 'PASS', lambda _revision: True)
    assert error is None and result == {'backend-new': 100}
    assert checked == ['backend-old', 'backend-new']


def test_below_floor_zero_percent_tagged_revision_refuses_before_any_move():
    # Cloud Run keeps a 0% tagged revision routable through its tag URL, and replace() preserves tags.
    transport = FakeTransport({'backend-old': 100}, tags=(('pinned', 'backend-ancient'), ('stable', 'backend-old')))
    _, error, checked = run_promote(transport, 'PASS', lambda revision: revision != 'backend-ancient')
    assert str(error) == 'release_floor_rejected'
    assert checked == ['backend-ancient']
    assert transport.moves == []


def test_tagged_revisions_are_floor_checked_before_promotion():
    transport = FakeTransport({'backend-old': 100}, tags=(('pinned', 'backend-ancient'),))
    result, error, checked = run_promote(transport, 'PASS', lambda _revision: True)
    assert error is None and result == {'backend-new': 100}
    assert checked == ['backend-ancient', 'backend-old', 'backend-new']


VERIFIER = ROOT / '.github' / 'scripts' / 'verify_backend_release_floor.py'
IMAGE = 'us-central1-docker.pkg.dev/proj/backend/backend@sha256:' + 'a' * 64


@pytest.fixture
def floored(tmp_path):
    """Repository with below -> floor -> above and origin/main publishing the floor."""
    repo = tmp_path / 'floored'
    repo.mkdir()
    git(repo, 'init', '-q')
    git(repo, 'commit', '-q', '--allow-empty', '-m', 'below')
    below = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'commit', '-q', '--allow-empty', '-m', 'floor')
    floor = git(repo, 'rev-parse', 'HEAD')
    (repo / 'backend' / 'deploy').mkdir(parents=True)
    (repo / 'backend' / 'deploy' / 'release_floor.json').write_text(
        json.dumps({'floor': floor, 'reason': 'test floor', 'since': '2026-11-18'})
    )
    git(repo, 'add', '.')
    git(repo, 'commit', '-q', '-m', 'above')
    above = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'update-ref', 'refs/remotes/origin/main', above)
    return repo, below, floor, above


class FakeRegistry:
    def __init__(self, sources):
        self.sources = sources

    def revision(self, image):
        if image not in self.sources:
            raise serving_has.Unknown('image_revision_label_missing')
        return self.sources[image], 'label'


def revision_document(name, image, stamp):
    env = [{'name': 'OMI_BACKEND_RELEASE_SHA', 'value': stamp}]
    return {'metadata': {'name': name}, 'spec': {'containers': [{'image': image, 'env': env}]}}


def floor_check_for(repo, documents, sources, monkeypatch):
    monkeypatch.chdir(repo)
    return canary.release_floor_command(
        VERIFIER,
        'proj',
        'us-central1',
        repo=repo,
        describe=lambda name: documents[name],
        registry=FakeRegistry(sources),
    )


def test_floor_qualified_env_stamp_on_below_floor_image_is_refused(floored, monkeypatch):
    repo, below, _floor, above = floored
    documents = {'backend-stale': revision_document('backend-stale', IMAGE, above)}
    check = floor_check_for(repo, documents, {IMAGE: below}, monkeypatch)
    assert check('backend-stale') is False


def test_floor_passes_on_proven_image_source_even_with_a_stale_stamp(floored, monkeypatch):
    repo, below, floor, above = floored
    documents = {
        'backend-at-floor': revision_document('backend-at-floor', IMAGE, below),
        'backend-above': revision_document('backend-above', IMAGE.replace('a' * 64, 'b' * 64), below),
    }
    sources = {IMAGE: floor, IMAGE.replace('a' * 64, 'b' * 64): above}
    check = floor_check_for(repo, documents, sources, monkeypatch)
    assert check('backend-at-floor') is True
    assert check('backend-above') is True


@pytest.mark.parametrize(
    'document',
    [
        revision_document('backend-other', IMAGE, 'f' * 40),  # describe answered for another revision
        revision_document('backend-x', IMAGE.replace('a' * 64, 'c' * 64), 'f' * 40),  # registry proves nothing
        revision_document('backend-x', 'us-central1-docker.pkg.dev/proj/backend/backend:latest', 'f' * 40),
        {'metadata': {'name': 'backend-x'}, 'spec': {'containers': []}},
    ],
)
def test_unprovable_image_source_fails_closed(floored, monkeypatch, document):
    repo, _below, _floor, above = floored
    check = floor_check_for(repo, {'backend-x': document}, {IMAGE: above}, monkeypatch)
    assert check('backend-x') is False


def test_unresolvable_image_source_commit_fails_closed(floored, monkeypatch):
    repo, *_ = floored
    monkeypatch.setattr(serving_has, 'GIT', 'git')
    documents = {'backend-x': revision_document('backend-x', IMAGE, 'f' * 40)}
    check = floor_check_for(repo, documents, {IMAGE: 'e' * 40}, monkeypatch)
    assert check('backend-x') is False


def test_release_floor_command_passes_only_the_image_source_to_the_verifier(floored):
    repo, below, _floor, above = floored
    calls = []

    def run(argv, *, cwd, timeout):
        assert cwd == str(repo)
        calls.append(argv)
        return SimpleNamespace(returncode=0)

    check = canary.release_floor_command(
        Path('/w/verify_backend_release_floor.py'),
        'proj',
        'us-central1',
        repo=repo,
        run=run,
        describe=lambda name: revision_document(name, IMAGE, below),
        registry=FakeRegistry({IMAGE: above}),
    )
    assert check('backend-ok') is True
    assert calls == [[calls[0][0], '-I', '/w/verify_backend_release_floor.py', '--sha', above]]

    def broken(argv, *, cwd, timeout):
        raise subprocess.TimeoutExpired(argv, timeout)

    timed_out = canary.release_floor_command(
        Path('/w/v.py'),
        'proj',
        'us-central1',
        repo=repo,
        run=broken,
        describe=lambda name: revision_document(name, IMAGE, below),
        registry=FakeRegistry({IMAGE: above}),
    )
    assert timed_out('backend-x') is False


def test_promote_cli_requires_release_floor_check():
    with pytest.raises(SystemExit) as exit_info:
        canary.main(
            [
                'promote',
                '--service',
                'backend',
                '--plan',
                PLAN,
                '--binding',
                'x',
                '--promotion-receipt',
                'receipt.json',
                '--source',
                'a' * 40,
                '--control',
                'b' * 40,
                '--run-id',
                '1',
                '--run-attempt',
                '1',
                '--candidate',
                'backend-new',
                '--project',
                'p',
                '--region',
                'r',
            ]
        )
    assert exit_info.value.code == 2


@pytest.mark.parametrize(
    ('error', 'expected'),
    [
        (ValueError('unexpected_backend_stage_interval'), 'ValueError: unexpected_backend_stage_interval'),
        (KeyError('count'), 'KeyError: count'),
        (RuntimeError('backend_stage_gate_failed'), 'RuntimeError: backend_stage_gate_failed'),
        (RuntimeError('secret_token_abc123'), 'RuntimeError: unclassified'),
        (KeyError('secret_token_abc123'), 'KeyError: unclassified'),
        (ValueError('unexpected_backend_stage_interval\nAuthorization: Bearer secret'), 'ValueError: unclassified'),
        (OSError('https://example.invalid/?token=private' + 'x' * 8000), 'OSError: unclassified'),
        (TypeError({'secret': 'private'}), 'TypeError: unclassified'),
        (subprocess.CalledProcessError(1, ['curl', 'private']), 'SubprocessError: unclassified'),
    ],
)
def test_holdback_failure_exposes_only_public_codes(error, expected, tmp_path, monkeypatch, capsys):
    def fail(*args):
        raise error

    summary = tmp_path / 'summary'
    summary.write_text('Earlier evidence\n')
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    monkeypatch.setattr(canary, 'decode_plan', fail)
    binding = hashlib.sha256(PLAN.encode()).hexdigest()
    assert canary.main(['validate-plan', '--service', 'backend', '--plan', PLAN, '--binding', binding]) == 1
    message = f'HOLDBACK_FAILED {expected} — inspect workflow traffic and guard evidence'
    captured = capsys.readouterr()
    assert captured.out == ''
    assert captured.err == message + '\n'
    assert summary.read_text() == f'Earlier evidence\n\n    {message}\n'


# guard_eval sampling and refusals


def side(service_classes, service_logs, routes):
    return {'service': service_classes, 'service_logs': service_logs, 'routes': routes}


def sampled(true_success, true_429, errors):
    """Return (GMP classes, 4xx/5xx service logs, route logs) for one revision's true counts."""
    classes = {'2xx': true_success, '4xx': true_429, '5xx': errors}
    logs = {'500': errors, **({'429': true_429 // 10} if true_429 else {})}
    route = {'200': true_success // 10, **logs}
    return classes, logs, route


def test_identical_5xx_rates_with_different_429_mix_do_not_trip():
    policy = guard_eval.policy_for('backend', ['from-segments'])
    cand = sampled(50_000, 49_000, 1_000)
    inv = sampled(99_000, 0, 1_000)
    result = guard_eval.evaluate(
        policy,
        side(cand[0], cand[1], {'from-segments': cand[2]}),
        side(inv[0], inv[1], {'from-segments': inv[2]}),
    )
    assert result['verdict'] == 'PASS', result
    route = result['checks']['from-segments']
    assert route['candidate']['requests'] == route['inverse']['requests'] == 100_000
    assert route['candidate']['4xx'] == 49_000


def test_real_5xx_regression_still_trips_with_429_mix():
    policy = guard_eval.policy_for('backend', ['from-segments'])
    cand = sampled(46_000, 49_000, 5_000)
    inv = sampled(99_000, 0, 1_000)
    result = guard_eval.evaluate(
        policy,
        side(cand[0], cand[1], {'from-segments': cand[2]}),
        side(inv[0], inv[1], {'from-segments': inv[2]}),
    )
    assert result['verdict'] == 'TRIP', result


def test_guard_policy_requires_rate_limited_log_weight(monkeypatch, tmp_path):
    config = json.loads(guard_eval.CONFIG.read_text())
    assert config['rate_limited_log_weight'] == 10
    del config['rate_limited_log_weight']
    broken = tmp_path / 'guard.json'
    broken.write_text(json.dumps(config))
    monkeypatch.setattr(guard_eval, 'CONFIG', broken)
    with pytest.raises(KeyError):
        guard_eval.policy_for('backend')


@pytest.mark.parametrize(
    'wire, canary_share, final',
    [
        (PLAN, 10, 100),
        ('holdback-v1;backend-old;backend-old=70,backend-other=30;0;900', 10, 70),
        ('holdback-v1;backend-old;backend-old=2,backend-other=98;0;900', 1, 2),
    ],
)
@pytest.mark.parametrize('failed_stage', [None, 'baseline', 'canary', 'final'])
def test_scored_backend_uses_one_executor_and_restores_exact_inverse(wire, canary_share, final, failed_stage):
    plan = canary.decode_plan('backend', wire)
    inverse = plan['inverse']
    transport = FakeTransport(inverse)
    canary_minutes = []
    guard_calls = []
    receipts = []
    clock = [NOW]

    def sleep(seconds):
        clock[0] += timedelta(seconds=seconds)

    class Stage:
        def capture(self, start, end):
            assert transport.moves == []
            assert end - start == timedelta(minutes=guard_eval.STAGE_BASELINE_MINUTES)
            if failed_stage == 'baseline':
                raise RuntimeError('baseline missing')

        def score(self, traffic, start, end):
            assert traffic == transport.state.observed
            assert end - start == timedelta(minutes=1)
            assert end + timedelta(seconds=canary.STAGE_SETTLE_SECONDS) <= clock[0]
            share = traffic['backend-new']
            if share == canary_share:
                canary_minutes.append(start)
                if failed_stage == 'canary' and len(canary_minutes) == 2:
                    raise RuntimeError('score failed')
            if failed_stage == 'final' and share == final:
                raise RuntimeError('score failed')

    def guard(service, candidate, donor, start, end):
        guard_calls.append((start, end))
        assert end == start + timedelta(seconds=canary.RAMP_MIN_BAKE_SECONDS)
        # Every canary minute of the look is scored before the guard reads it.
        assert canary_minutes == [start + timedelta(minutes=offset) for offset in range(5)]
        assert clock[0] == end + timedelta(seconds=canary.SETTLE_SECONDS)
        return 'PASS', True

    def promote():
        return canary.promote(
            'backend',
            wire,
            'backend-new',
            transport,
            guard,
            floor_check=lambda _: True,
            backend_stage=Stage(),
            sleep=sleep,
            now=lambda: clock[0],
            on_promoted=receipts.append,
        )

    if failed_stage:
        with pytest.raises(RuntimeError, match='missing|failed'):
            promote()
        assert transport.state.requested == inverse
        assert receipts == []
        if failed_stage == 'baseline':
            assert transport.moves == []
        elif failed_stage == 'canary':
            assert [move['backend-new'] for move in transport.moves[:-1]] == [canary_share]
            assert clock[0] == canary_minutes[0] + timedelta(minutes=2, seconds=canary.STAGE_SETTLE_SECONDS)
            assert guard_calls == []
        else:
            assert [move.get('backend-new') for move in transport.moves[:-1]] == [canary_share, final]
    else:
        assert promote()['backend-new'] == final
        assert [move['backend-new'] for move in transport.moves] == [canary_share, final]
        assert len(guard_calls) == 1
        assert len(receipts) == 1
        for move in transport.moves:
            assert move.get('backend-other') == inverse.get('backend-other')


def ramp(verdicts, *, wire=PLAN, service='backend-sync'):
    """Promote with a guard answering one (verdict, clean) per look."""
    wire = wire.replace('backend-', service + '-')
    plan = canary.decode_plan(service, wire)
    transport = FakeTransport(plan['inverse'])
    answers = iter(verdicts)
    looks = []
    clock = [NOW]

    def guard(_service, _candidate, _donor, start, end):
        assert transport.state.observed == {f'{service}-new': 10, f'{service}-old': 90}
        assert clock[0] == end + timedelta(seconds=canary.SETTLE_SECONDS)
        looks.append(int((end - start).total_seconds()))
        return next(answers)

    result = error = None
    try:
        result = canary.promote(
            service,
            wire,
            f'{service}-new',
            transport,
            guard,
            floor_check=lambda _: True,
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + timedelta(seconds=max(seconds, 0))),
            now=lambda: clock[0],
        )
    except (RuntimeError, ValueError) as exc:
        error = exc
    return result, error, looks, transport


def test_ramp_promotes_on_the_first_clean_look_after_the_settle():
    result, error, looks, transport = ramp([('PASS', True)])
    assert error is None and result == {'backend-sync-new': 100}
    assert looks == [canary.RAMP_MIN_BAKE_SECONDS]
    assert [move['backend-sync-new'] for move in transport.moves] == [10, 100]


def test_ramp_keeps_baking_until_a_clean_pass():
    result, _, looks, _ = ramp([('INSUFFICIENT_DATA', False), ('PASS', False), ('PASS', True)])
    assert result == {'backend-sync-new': 100}
    assert looks == [300, 360, 420]


def test_ramp_promotes_a_pass_at_the_max_bake_without_the_early_sample():
    result, _, looks, _ = ramp([('PASS', False)] * 11)
    assert result == {'backend-sync-new': 100}
    assert looks == list(range(300, canary.RAMP_MAX_BAKE_SECONDS + 1, 60))


@pytest.mark.parametrize('verdict', ['INSUFFICIENT_DATA', 'NO_COMPARATOR'])
def test_ramp_holds_the_canary_without_a_pass_at_the_max_bake(verdict):
    _, error, looks, transport = ramp([(verdict, False)] * 11)
    assert isinstance(error, canary.Hold) and str(error) == verdict
    assert len(looks) == 11
    assert transport.state.requested == {'backend-sync-new': 10, 'backend-sync-old': 90}


def test_ramp_trip_on_a_later_look_restores_the_inverse():
    _, error, looks, transport = ramp([('INSUFFICIENT_DATA', False), ('TRIP', False)])
    assert str(error) == 'holdback_guard_tripped'
    assert looks == [300, 360]
    assert transport.moves[-1] == {'backend-sync-old': 100}


@pytest.mark.parametrize('answer', ['PASS', ('MAYBE', True), ('PASS',)])
def test_ramp_restores_on_a_malformed_guard_answer(answer):
    _, error, _, transport = ramp([answer])
    assert error is not None
    assert transport.state.requested == {'backend-sync-old': 100}


@pytest.mark.parametrize(
    'wire',
    [
        LEGACY_PLAN,  # the retired 95/5 two-hour hold-back
        'holdback-v1;backend-old;backend-old=100;0;240',  # below the settle
        'holdback-v1;backend-old;backend-old=100;0;3660',  # past one guard read
        'holdback-v1;backend-old;backend-old=100;0;930',
        'holdback-v1;backend-old;backend-old=1,backend-other=99;0;900',  # no share to lend
    ],
)
def test_promote_and_validate_refuse_anything_but_the_evidence_ramp(wire):
    transport = FakeTransport({'backend-old': 100})
    with pytest.raises(ValueError, match='invalid_'):
        canary.promote('backend', wire, 'backend-new', transport, None, floor_check=lambda _: True)
    assert transport.moves == []
    binding = hashlib.sha256(wire.encode()).hexdigest()
    assert canary.main(['validate-plan', '--service', 'backend', '--plan', wire, '--binding', binding]) == 1


def test_plan_for_emits_the_evidence_ramp_wire():
    plan = canary.plan_for('backend-sync', 'backend-sync-a=100', 'backend-sync-a', split=False)
    assert canary.encode_plan(plan) == 'holdback-v1;backend-sync-a;backend-sync-a=100;0;900'
    split = canary.plan_for('backend', 'backend-a=90,backend-b=10', 'backend-a', split=True)
    assert canary.encode_plan(split) == 'holdback-v1;backend-a;backend-a=90,backend-b=10;0;900'
    binding = hashlib.sha256(canary.encode_plan(split).encode()).hexdigest()
    assert (
        canary.main(
            ['validate-plan', '--service', 'backend', '--plan', canary.encode_plan(split), '--binding', binding]
        )
        == 0
    )


def test_a_legacy_hold_back_plan_still_decodes_for_recovery():
    plan = canary.decode_plan('backend', LEGACY_PLAN)
    assert plan['holdback'] == 5 and plan['guard_seconds'] == 7200
    assert list(canary.promotion_shares(plan)) == [5, 0]
    assert list(canary.promotion_shares(plan, staged_backend=True)) == [90, 50, 5, 0]


def guard_evidence(verdict, requests, errors, **changes):
    window = '2026-11-26T12:01:00Z/2026-11-26T12:06:00Z'
    evidence = dict(
        service='backend-sync',
        candidate='backend-sync-new',
        inverse='backend-sync-old',
        project='p',
        region='r',
        window=window,
        verdict=verdict,
        checks={'service': {'candidate': {'requests': requests, '5xx': errors}}},
    )
    return SimpleNamespace(returncode=guard_eval.EXIT[verdict], stdout=json.dumps(dict(evidence, **changes)))


@pytest.mark.parametrize(
    'verdict, requests, errors, clean',
    [
        ('PASS', 300.0, 0.0, True),
        ('PASS', 299.0, 0.0, False),
        ('PASS', 5000.0, 1.0, False),
        ('INSUFFICIENT_DATA', 5000.0, 0.0, False),
    ],
)
def test_guard_command_marks_a_clean_sample(verdict, requests, errors, clean):
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return guard_evidence(verdict, requests, errors)

    evaluate = canary.guard_command(['guard'], 'p', 'r', run=run)
    start = NOW + timedelta(minutes=1)
    assert evaluate('backend-sync', 'backend-sync-new', 'backend-sync-old', start, start + timedelta(minutes=5)) == (
        verdict,
        clean,
    )
    assert len(calls) == 1 and calls[0][-1] == '2026-11-26T12:01:00Z/2026-11-26T12:06:00Z'


def test_guard_command_refuses_evidence_for_another_window():
    evaluate = canary.guard_command(
        ['guard'], 'p', 'r', run=lambda *_a, **_k: guard_evidence('PASS', 900, 0, window='other')
    )
    start = NOW + timedelta(minutes=1)
    with pytest.raises(RuntimeError, match='guard_evaluation_unproved'):
        evaluate('backend-sync', 'backend-sync-new', 'backend-sync-old', start, start + timedelta(minutes=5))


def stage_guard():
    """A guard holding a production-shaped 30-minute baseline: 0.27% 5xx, 9% past 5s, 0.4% edge 5xx."""
    guard = guard_eval.BackendStageGuard(lambda: None, 'backend-new', 'backend-old', {'backend-old': 100})
    guard.baseline = (150000, 136500, 400), 20, guard_eval.Population(150000, 600, 0)
    guard.throttle.extend([(5000, 5)] * 5)
    return guard


def stage_minute(new, old=None, edge=(5000, 20), throttled=5):
    arms = {'backend-new': new} if old is None else {'backend-new': new, 'backend-old': old}
    return (arms, 25, set(arms), guard_eval.Population(*edge, 0), throttled)


def test_backend_stage_rejects_cold_latency_and_requires_each_minute(monkeypatch):
    guard = stage_guard()
    # Production keeps about 9% of requests past 5s (streams); the donor sets the bar.
    healthy = stage_minute((500, 455, 0), (4500, 4095, 12))
    cold = stage_minute((500, 400, 0), (4500, 4095, 12))
    monkeypatch.setattr(guard, 'read', lambda *_: [healthy])
    guard.score({'backend-new': 10, 'backend-old': 90}, NOW, NOW + timedelta(minutes=1))
    monkeypatch.setattr(guard, 'read', lambda *_: [healthy, cold])
    with pytest.raises(RuntimeError, match='backend_stage_gate_failed'):
        guard.score({'backend-new': 10, 'backend-old': 90}, NOW, NOW + timedelta(minutes=2))


@pytest.mark.parametrize(
    'minute, passes',
    [
        (stage_minute((10000, 9100, 27)), True),
        # Production's own worst minutes in the backtest: 0.79% arm 5xx, 10.1% slow, 0.99% edge 5xx.
        (stage_minute((10000, 8990, 79), edge=(10000, 99)), True),
        # Review case: all three rise together in the one minute at full traffic.
        (stage_minute((10000, 8300, 200), edge=(10000, 300)), False),
        (stage_minute((10000, 9100, 200)), False),  # 2% arm 5xx against 0.27%
        (stage_minute((10000, 8300, 27)), False),  # 17% past 5s against 9%
        (stage_minute((10000, 9100, 27), edge=(10000, 300)), False),  # 3% edge 5xx against 0.4%
        # With the donor still in traffic the same regressions trip at a tenth of the requests.
        (stage_minute((1000, 910, 3), (9000, 8190, 24)), True),
        (stage_minute((1000, 910, 20), (9000, 8190, 24)), False),
        (stage_minute((1000, 830, 3), (9000, 8190, 24)), False),
    ],
)
def test_backend_stage_scores_regressions_and_production_swings(monkeypatch, minute, passes):
    guard = stage_guard()
    monkeypatch.setattr(guard, 'read', lambda *_: [minute])
    traffic = {'backend-new': 100} if len(minute[0]) == 1 else {'backend-new': 10, 'backend-old': 90}
    if passes:
        guard.score(traffic, NOW, NOW + timedelta(minutes=1))
    else:
        with pytest.raises(RuntimeError, match='backend_stage_gate_failed'):
            guard.score(traffic, NOW, NOW + timedelta(minutes=1))


def test_backend_stage_ceilings_hold_when_the_baseline_is_already_degraded(monkeypatch):
    guard = stage_guard()
    guard.baseline = (150000, 127500, 1800), 20, guard_eval.Population(150000, 1800, 0)  # 1.2% 5xx, 15% slow
    monkeypatch.setattr(guard, 'read', lambda *_: [stage_minute((10000, 8500, 120), edge=(10000, 120))])
    guard.score({'backend-new': 100}, NOW, NOW + timedelta(minutes=1))
    for regressed in (
        stage_minute((10000, 8500, 250), edge=(10000, 120)),  # 2.5% is x2 of this baseline, past the 2% ceiling
        stage_minute((10000, 7900, 120), edge=(10000, 120)),  # 21% slow is x1.4, past the 20% ceiling
        stage_minute((10000, 8500, 120), edge=(10000, 250)),
    ):
        monkeypatch.setattr(guard, 'read', lambda *_, minute=regressed: [minute])
        with pytest.raises(RuntimeError, match='backend_stage_gate_failed'):
            guard.score({'backend-new': 100}, NOW, NOW + timedelta(minutes=1))


def test_backend_stage_rejects_sustained_throttling_but_not_one_burst(monkeypatch):
    guard = stage_guard()
    burst = stage_minute((10000, 9100, 27), edge=(10000, 20), throttled=490)  # 4.9%: the worst backtest minute
    calm = stage_minute((10000, 9100, 27), edge=(10000, 20), throttled=10)
    for minute in (burst, calm, calm, calm, calm, burst):
        monkeypatch.setattr(guard, 'read', lambda *_, minute=minute: [minute])
        guard.score({'backend-new': 100}, NOW, NOW + timedelta(minutes=1))
    throttled = stage_minute((10000, 9100, 27), edge=(10000, 20), throttled=400)  # 4% of every minute
    monkeypatch.setattr(guard, 'read', lambda *_: [throttled])
    guard.score({'backend-new': 100}, NOW, NOW + timedelta(minutes=1))
    guard.score({'backend-new': 100}, NOW, NOW + timedelta(minutes=1))
    with pytest.raises(RuntimeError, match='backend_stage_gate_failed'):
        guard.score({'backend-new': 100}, NOW, NOW + timedelta(minutes=1))


@pytest.mark.parametrize(
    'full_traffic_429, promoted',
    [
        ([10] * 5, True),
        ([490, 10, 10, 10, 10], True),  # one burst, as production has with no release in flight
        ([400] * 5, False),  # 4% of every full-traffic minute
    ],
)
def test_executor_scores_five_full_traffic_minutes_before_the_receipt(monkeypatch, full_traffic_429, promoted):
    inverse = canary.decode_plan('backend', PLAN)['inverse']
    transport = FakeTransport(inverse)
    stage = guard_eval.BackendStageGuard(lambda: None, 'backend-new', 'backend-old', inverse)
    receipts = []
    clock = [NOW]
    full_minutes = iter(full_traffic_429)
    edge = guard_eval.Population(10000, 30, 0)

    def read(revisions, start, end):
        minutes = int((end - start).total_seconds()) // 60
        if revisions == ('backend-old',):
            return [({'backend-old': (10000, 9100, 27)}, 16, {'backend-old'}, edge, 10)] * minutes
        assert minutes == 1 and end + timedelta(seconds=canary.STAGE_SETTLE_SECONDS) <= clock[0]
        share = transport.state.observed['backend-new']
        if share == 100:
            return [({'backend-new': (10000, 9100, 27)}, 17, {'backend-new'}, edge, next(full_minutes))]
        new, old = 100 * share, 100 * (100 - share)
        arms = {'backend-new': (new, new * 91 // 100, new // 400), 'backend-old': (old, old * 91 // 100, old // 400)}
        return [(arms, 17, set(arms), edge, 10)]

    monkeypatch.setattr(stage, 'read', read)

    def promote():
        return canary.promote(
            'backend',
            PLAN,
            'backend-new',
            transport,
            lambda *_: ('PASS', True),
            floor_check=lambda _: True,
            backend_stage=stage,
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + timedelta(seconds=max(seconds, 0))),
            now=lambda: clock[0],
            on_promoted=receipts.append,
        )

    if promoted:
        assert promote() == {'backend-new': 100}
        assert len(receipts) == 1 and next(full_minutes, None) is None
    else:
        with pytest.raises(RuntimeError, match='backend_stage_gate_failed'):
            promote()
        assert receipts == [] and transport.state.requested == inverse
        assert transport.moves[-2:] == [{'backend-new': 100}, inverse]


def test_backend_stage_baseline_pools_thirty_proved_minutes(monkeypatch):
    guard = guard_eval.BackendStageGuard(lambda: None, 'backend-new', 'backend-old', {'backend-old': 100})
    minute = ({'backend-old': (5000, 4550, 13)}, 16, {'backend-old'}, guard_eval.Population(5000, 20, 0), 6)
    window = timedelta(minutes=guard_eval.STAGE_BASELINE_MINUTES)
    monkeypatch.setattr(guard, 'read', lambda *_: [minute] * 30)
    guard.capture(NOW - window, NOW)
    assert guard.baseline == ((150000, 136500, 390), 16, guard_eval.Population(150000, 600, 0))
    assert list(guard.throttle) == [(5000, 6)] * guard_eval.STAGE_THROTTLE_MINUTES
    with pytest.raises(RuntimeError, match='backend_stage_baseline_unproved'):
        guard.capture(NOW - timedelta(minutes=1), NOW)
    quiet = ({'backend-old': (50, 50, 0)}, 16, {'backend-old'}, guard_eval.Population(5000, 20, 0), 0)
    monkeypatch.setattr(guard, 'read', lambda *_: [minute] * 29 + [quiet])
    with pytest.raises(RuntimeError, match='backend_stage_baseline_unproved'):
        guard.capture(NOW - window, NOW)


STAGE_MINUTE = int(datetime(2026, 12, 11, 21, 14, tzinfo=timezone.utc).timestamp())


class MonitoringPages:
    """Monitoring v3 timeSeries.list answers in the shape production returns."""

    project, region = 'based-hardware', 'us-central1'

    def __init__(self, series):
        self.series = series
        self.monitoring_pages_left = 8

    def request(self, url, params):
        metric = params['filter'].split('"')[1]
        revision = params['filter'].partition('revision_name = "')[2].partition('"')[0]
        return {
            'timeSeries': [
                row
                for row in self.series
                if row['metric']['type'] == metric
                and (not revision or row['resource']['labels'].get('revision_name') == revision)
            ]
        }


def monitoring_series(metric, resource, resource_labels, metric_labels, value, *, start='2026-12-11T21:13:00.001Z'):
    resource_labels = dict(resource_labels, project_id='based-hardware')
    interval = {'startTime': start, 'endTime': '2026-12-11T21:14:00Z'}
    return {
        'metric': {'type': metric, 'labels': metric_labels},
        'resource': {'type': resource, 'labels': resource_labels},
        'points': [{'interval': interval, 'value': value}],
    }


def backend_stage_series(**overrides):
    revision = {'location': 'us-central1', 'service_name': 'backend', 'revision_name': 'backend-old'}
    buckets = {'exponentialBuckets': {'numFiniteBuckets': 168, 'growthFactor': 1.1, 'scale': 10}}
    counts = ['0'] * 60 + ['90'] + ['0'] * 20 + ['10']  # 90 near 3s, 10 near 22s.

    def latency(code, value):
        return monitoring_series(
            guard_eval.BACKEND_LATENCY, 'cloud_run_revision', revision, {'response_code': code}, value, **overrides
        )

    return [
        latency('200', {'distributionValue': {'count': '100', 'bucketOptions': buckets, 'bucketCounts': counts}}),
        # A code with no samples in the minute: Monitoring omits count and bucketCounts.
        latency('201', {'distributionValue': {'bucketOptions': buckets}}),
        latency('503', {'distributionValue': {'count': '2', 'bucketOptions': buckets, 'bucketCounts': ['2']}}),
        monitoring_series(
            guard_eval.ACTIVE_INSTANCES,
            'cloud_run_revision',
            revision,
            {'state': 'active'},
            {'int64Value': '16'},
            start='2026-12-11T21:14:00Z',
        ),
        monitoring_series(
            'loadbalancing.googleapis.com/https/request_count',
            'https_lb_rule',
            {'backend_target_name': guard_eval.BACKEND_EDGE},
            {'response_code': '503'},
            {'int64Value': '4'},
            **overrides,
        ),
        monitoring_series(
            'loadbalancing.googleapis.com/https/request_count',
            'https_lb_rule',
            {'backend_target_name': guard_eval.BACKEND_EDGE},
            {'response_code': '429'},
            {'int64Value': '3'},
            **overrides,
        ),
    ]


def test_backend_stage_reads_the_monitoring_answer_production_returns():
    ((arms, active, observed, edge, throttled),) = guard_eval.backend_stage_metrics(
        MonitoringPages(backend_stage_series()), ('backend-old',), STAGE_MINUTE - 60, STAGE_MINUTE
    )
    assert arms == {'backend-old': (102, 92, 2)}
    assert (active, observed) == (16, {'backend-old'})
    assert (edge.requests, edge.errors, throttled) == (7, 4, 3)


def test_backend_stage_reads_again_after_an_incomplete_answer():
    answers = [{'unreachable': ['projects/based-hardware']}] * 2
    pauses = []

    class Flaky(MonitoringPages):
        def request(self, url, params):
            return answers.pop() if answers else super().request(url, params)

    guard = guard_eval.BackendStageGuard(
        lambda: Flaky(backend_stage_series()), 'backend-new', 'backend-old', {'backend-old': 100}, sleep=pauses.append
    )
    minute = datetime.fromtimestamp(STAGE_MINUTE, timezone.utc)
    ((arms, *_),) = guard.read(('backend-old',), minute - timedelta(minutes=1), minute)
    assert arms == {'backend-old': (102, 92, 2)}
    assert pauses == [guard_eval.STAGE_READ_PAUSE_SECONDS] * 2
    answers.extend([{'unreachable': ['projects/based-hardware']}] * 3)
    with pytest.raises(ValueError, match='incomplete_backend_stage_metrics'):
        guard.read(('backend-old',), minute - timedelta(minutes=1), minute)


@pytest.mark.parametrize('start', ['2026-12-11T21:12:59.999Z', '2026-12-11T21:13:01Z', '2026-12-11T21:12:00.001Z'])
def test_backend_stage_rejects_a_delta_point_that_is_not_one_minute(start):
    with pytest.raises(ValueError, match='unexpected_backend_stage_interval'):
        guard_eval.backend_stage_metrics(
            MonitoringPages(backend_stage_series(start=start)), ('backend-old',), STAGE_MINUTE - 60, STAGE_MINUTE
        )


def test_backend_latency_does_not_count_a_bucket_crossing_five_seconds():
    assert guard_eval.latency_buckets(
        {
            'bucketOptions': {'explicitBuckets': {'bounds': [1000, 4000, 6000]}},
            'bucketCounts': ['1', '98', '1'],
            'count': '100',
        }
    ) == (100, 99)
