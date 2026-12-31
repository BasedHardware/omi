"""Pusher's production HTTP guard distinguishes healthy, errors, and unavailable evidence."""

from __future__ import annotations

import json
import runpy
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'verify_pusher_http_guard.py'
NOW = 1_800_000_000.0
PODS = {'pusher-one', 'pusher-two'}
DIGEST = 'sha256:' + 'a' * 64


@pytest.fixture(scope='module')
def guard() -> SimpleNamespace:
    namespace = runpy.run_path(str(SCRIPT))
    return SimpleNamespace(**namespace, scrape_query=sys.modules["pusher_request_guard"].scrape_query)


def _vector(samples, *, status='success'):
    return {'status': status, 'data': {'resultType': 'vector', 'result': samples}}


def _sample(value, **labels):
    return {'metric': labels, 'value': [NOW, str(value)]}


def _http(*, total=1000, errors=0, pods=PODS):
    by_class = {'1xx': 0, '2xx': (total - errors) / len(pods), '3xx': 0, '4xx': 0, '5xx': errors / len(pods)}
    return _vector([_sample(count, pod=pod, status_class=status) for pod in pods for status, count in by_class.items()])


def _counter_query(guard, pods):
    return f'sum by (pod, status_class) (omi_pusher_http_requests_total{{{guard.selector_for(pods)}}})'


def _queries(guard, http, scrapes, restarts, pods=PODS):
    selector = guard.selector_for(pods)
    return {
        guard.http_query(selector): http,
        guard.scrape_query(selector): (
            scrapes if scrapes is not None else _vector([_sample(15, pod=pod) for pod in pods])
        ),
        guard.restarts_query(pods): _vector([] if restarts is None else [_sample(restarts)]),
    }


def _run(guard, http, scrapes=None, *, errors=0, ready=2, desired=2, restarts=0):
    queries = _queries(guard, http, scrapes, restarts)
    return guard.run_guard(queries.__getitem__, PODS, lambda: (ready, desired), lambda: errors)


def test_queries_use_only_the_primary_managed_pusher_job_and_serving_pods(guard):
    selector = guard.selector_for(PODS)
    query = guard.http_query(selector)
    assert 'omi_pusher_http_requests_total' in query
    assert 'job="prod-omi-pusher"' in query
    assert '15m' in query
    assert 'prod-omi-pusher-bulk' not in query
    assert 'internal_http_lb_rule' not in query
    assert 'pod=~"pusher-one|pusher-two"' in query
    assert 'count_over_time(' in query
    assert '>= 14' in query
    assert 'timestamp(' in query and '<= 75' in query
    scrapes = guard.scrape_query(selector)
    assert 'timestamp(' in scrapes
    assert 'min_over_time(' in scrapes
    assert 'count_over_time(' in scrapes
    assert '>= 14' in scrapes


@pytest.mark.parametrize('age', [59, 60, 75])
def test_primary_gmp_scrapes_pass_through_freshness_limit(guard, age):
    scrapes = _vector([_sample(age, pod=pod) for pod in PODS])
    assert _run(guard, _http(), scrapes=scrapes).verdict == 'PASS'


def test_nonzero_http_denominator_and_zero_5xx_pass_without_diagnostics(guard):
    result = _run(guard, _http(), errors=99)

    assert result.verdict == 'PASS'
    assert result.source == 'http'
    assert result.requests == 1000
    assert result.errors_5xx == 0
    assert result.error_rate == 0
    assert result.oldest_scrape_age_seconds == 15
    assert result.container_errors is None


def test_measured_http_5xx_fails_without_diagnostics(guard):
    def unexpected_diagnostic():
        pytest.fail('measured 5xx regression triggered diagnostics')

    queries = _queries(guard, _http(total=100, errors=2), scrapes=None, restarts=0)
    result = guard.run_guard(queries.__getitem__, PODS, unexpected_diagnostic, unexpected_diagnostic)

    assert result.verdict == 'FAIL'
    assert result.source == 'http'
    assert result.error_rate == 0.02


@pytest.mark.parametrize(
    'http',
    [
        _vector([]),
        _vector([], status='error'),
        _http(total=0),
        _vector([_sample(100, status_class='2xx', pod='pusher-one')]),
        _http(pods={'pusher-one'}),
    ],
)
def test_clean_diagnostics_do_not_pass_missing_zero_or_partial_http_evidence(guard, http):
    result = _run(guard, http)

    assert result.verdict == 'UNAVAILABLE'
    assert result.source == 'http-with-container-readiness-diagnostics'
    assert result.ready_replicas == result.desired_replicas == 2
    assert result.container_restarts == 0
    assert result.container_errors == 0


@pytest.mark.parametrize(
    'rows',
    [
        [_sample(15, pod='pusher-one')],
        [_sample(15, pod='pusher-one'), _sample(76, pod='pusher-two')],
        [_sample(15, pod='pusher-one'), _sample(-31, pod='pusher-two')],
    ],
)
def test_stale_or_missing_scrape_for_one_serving_pod_blocks_pass(guard, rows):
    result = _run(guard, _http(), scrapes=_vector(rows))

    assert result.verdict == 'UNAVAILABLE'
    assert 'Pusher scrape coverage is incomplete or stale' in result.findings


@pytest.mark.parametrize(
    ('ready', 'desired', 'restarts', 'errors', 'finding'),
    [
        (1, 2, 0, 0, 'Ready replicas'),
        (0, 0, 0, 0, 'Ready replicas'),
        (2, 2, 1, 0, 'restarted'),
        (2, 2, 0, 1, 'ERROR logs'),
    ],
)
def test_unhealthy_diagnostics_fail_closed(guard, ready, desired, restarts, errors, finding):
    result = _run(guard, _vector([]), errors=errors, ready=ready, desired=desired, restarts=restarts)

    assert result.verdict == 'FAIL'
    assert result.source == 'http-with-container-readiness-diagnostics'
    assert any(finding in item for item in result.findings)


def test_missing_container_diagnostics_fail_closed(guard):
    result = _run(guard, _vector([]), restarts=None)

    assert result.verdict == 'UNAVAILABLE'
    assert result.ready_replicas is None
    assert any('diagnostics are missing' in item for item in result.findings)


def test_malformed_status_class_fails_closed(guard):
    result = _run(guard, _vector([_sample(10, status_class='uid-123', pod='pusher-one')]))

    assert result.verdict == 'FAIL'
    assert result.source == 'http'


def test_departed_pod_is_scored_on_whatever_it_reported_inside_the_window(guard):
    live, gone = {'pusher-one'}, {'pusher-two'}
    departed_query = guard.departed_http_query(guard.selector_for(gone))
    # No freshness filter: a deleted pod has no sample near the window end.
    assert 'count_over_time' in departed_query and 'time() - timestamp' not in departed_query

    def run(response):
        queries = _queries(guard, _http(pods=live), scrapes=None, restarts=0, pods=live)
        queries[departed_query] = response
        return guard.run_guard(queries.__getitem__, live | gone, lambda: (2, 2), lambda: 0, departed=frozenset(gone))

    clean = run(_http(total=600, pods=gone))
    assert clean.verdict == 'PASS'
    assert clean.requests == 1600
    assert clean.errors_5xx == 0
    bad = run(_http(total=3000, errors=2000, pods=gone))
    assert bad.verdict == 'FAIL'
    assert bad.error_rate == 0.5
    # No sample inside the window leaves nothing to score for that pod.
    assert run(_vector([])).requests == 1000
    partial = run(_vector([_sample(5, pod='pusher-two', status_class='5xx')]))
    assert partial.verdict == 'UNAVAILABLE'
    foreign = run(_http(pods={'pusher-other'}))
    assert foreign.verdict == 'UNAVAILABLE'


def test_read_only_check_keeps_a_single_read_because_no_cohort_was_recorded(guard, monkeypatch, capsys):
    monkeypatch.setattr(sys, 'argv', [str(SCRIPT)])
    namespace = guard.main.__globals__
    reads, slept = [], []
    image = f'pusher@{DIGEST}'
    short = {
        'metadata': {'name': guard.WORKLOAD, 'uid': 'deployment-uid', 'generation': 3},
        'spec': {'template': {'spec': {'containers': [{'name': 'pusher', 'image': image}]}}},
        'status': {'replicas': 2, 'readyReplicas': 1, 'availableReplicas': 2, 'observedGeneration': 3},
    }

    def command_json(args):
        reads.append(args[6])
        return short

    monkeypatch.setitem(namespace, 'time', SimpleNamespace(time=lambda: NOW, sleep=slept.append))
    monkeypatch.setitem(namespace, 'command_json', command_json)
    monkeypatch.setitem(namespace, 'Prometheus', lambda _project: pytest.fail('queried before a ready identity'))

    assert guard.main() == 1

    result = json.loads(capsys.readouterr().out)
    assert result['verdict'] == 'UNAVAILABLE'
    assert result['findings'] == [
        'Pusher cohort or template mismatch: live Pusher Deployment is not fully ready and available'
    ]
    assert reads == ['deployment', 'pods']
    assert slept == []


@pytest.mark.parametrize('scenario', ['late-counter', 'never-scraped', 'unscraped-scale-down', 'transient-scale-up'])
def test_rollout_waits_for_every_serving_counter(guard, monkeypatch, tmp_path, capsys, scenario):
    created = int(NOW) - 30
    first_sample = created + 160 if scenario == 'late-counter' else float('inf')
    if scenario == 'transient-scale-up':
        first_sample = NOW + 60
    identity = {
        'deployment_uid': 'deployment',
        'deployment_template_sha256': 'template',
        'pod_template_hash': 'candidate',
        'pods': [{'name': pod} for pod in PODS],
        'pod_created_at': {pod: datetime.fromtimestamp(created, timezone.utc).isoformat() for pod in PODS},
        'ready_replicas': 2,
        'replicas': 2,
    }
    receipt = tmp_path / 'receipt.json'
    receipt.write_text(
        json.dumps(
            {
                'image': {'repository': 'pusher', 'digest': DIGEST},
                'live_identity': identity,
                'recorded_at': datetime.fromtimestamp(NOW, timezone.utc).isoformat(),
            }
        )
    )
    monkeypatch.setattr(
        sys, 'argv', [str(SCRIPT), '--rollout-completed-at', str(int(NOW)), '--deployment-receipt', str(receipt)]
    )
    if scenario == 'unscraped-scale-down':
        identity.update(pods=[{'name': 'pusher-one'}], ready_replicas=1, replicas=1)
    now = NOW
    starts = []
    ends = []
    selector = guard.selector_for(PODS)

    def sleep(seconds):
        nonlocal now
        now += seconds

    def read_identity(image):
        # Visible at the first settled probe, gone by the second. The shifted
        # start now includes this pod, which never exported any counters.
        if scenario == 'transient-scale-up' and now < NOW + 150:
            added = datetime.fromtimestamp(NOW + 30, timezone.utc).isoformat()
            return {
                **identity,
                'pods': [*identity['pods'], {'name': 'pusher-added'}],
                'pod_created_at': {**identity['pod_created_at'], 'pusher-added': added},
                'ready_replicas': 3,
                'replicas': 3,
            }
        return identity

    def query(expression, end):
        assert now >= end + guard.SETTLE_SECONDS
        expected = PODS | {'pusher-added'} if scenario == 'transient-scale-up' and end >= NOW + 30 else PODS
        if expression == _counter_query(guard, expected):
            starts.append(end)
            return _http(pods=PODS if end >= first_sample else {'pusher-one'})
        if expression == guard.http_query(selector):
            ends.append(end)
            # GMP omits the new pod until at least 14 one-minute samples fit.
            return _http(pods=PODS if end >= first_sample + 13 * 60 else {'pusher-one'})
        return _queries(guard, _http(), scrapes=None, restarts=0)[expression]

    namespace = guard.main.__globals__
    monkeypatch.setitem(namespace, 'time', SimpleNamespace(time=lambda: now, sleep=sleep))
    monkeypatch.setitem(namespace, 'Prometheus', lambda _project: SimpleNamespace(query=query))
    monkeypatch.setitem(namespace, 'read_live_identity', read_identity)
    monkeypatch.setitem(namespace, 'container_error_count', lambda *_: 1)
    exit_code = guard.main()
    result = json.loads(capsys.readouterr().out)
    if scenario != 'late-counter':
        assert exit_code == 1
        assert result['verdict'] == 'UNAVAILABLE'
        assert 'counter' in result['findings'][0]
        assert not ends
        wait = 360 if scenario == 'transient-scale-up' else 300
        assert now == NOW + 1 + wait + guard.SETTLE_SECONDS
    else:
        assert exit_code == 0
        assert result['verdict'] == 'PASS'
        assert starts[0] < first_sample <= starts[-1]
        assert ends == [starts[-1] + 900]
        assert now == ends[0] + guard.SETTLE_SECONDS


def test_continuous_scale_up_cannot_extend_startup_past_ten_minutes(guard, monkeypatch):
    now = int(NOW)
    initial = now + 1
    created = {'initial': datetime.fromtimestamp(now, timezone.utc).isoformat()}

    def identity():
        return {'pods': [{'name': pod} for pod in created], 'pod_created_at': created.copy()}

    receipt = {'recorded_at': created['initial'], 'live_identity': identity()}

    def serving_identity():
        start = now - guard.SETTLE_SECONDS
        created[f'new-{start}'] = datetime.fromtimestamp(start, timezone.utc).isoformat()
        return identity()

    def query(expression, start):
        assert expression == _counter_query(guard, set(created))
        return _http(pods=set(created) - {f'new-{start}'})

    def sleep(seconds):
        nonlocal now
        now += seconds

    namespace = guard.window_end.__globals__
    monkeypatch.setitem(namespace, 'time', SimpleNamespace(time=lambda: now, sleep=sleep))
    monkeypatch.setitem(namespace, 'Prometheus', lambda _project: SimpleNamespace(query=query))
    with pytest.raises(guard.PodCohortError, match='startup deadline'):
        guard.window_end(int(NOW), receipt, guard.PROJECT, serving_identity)
    assert now == initial + 600 + guard.SETTLE_SECONDS


def _startup_window(guard, monkeypatch, ready_at):
    """Drive window_end: pusher-two reports at +360s and readiness is chosen per probe offset."""
    state = {'now': int(NOW)}
    initial = state['now'] + 1
    created = {pod: datetime.fromtimestamp(state['now'], timezone.utc).isoformat() for pod in PODS}
    reads = []

    def serving_identity():
        offset = state['now'] - guard.SETTLE_SECONDS - initial
        reads.append(offset)
        if not ready_at(offset):
            raise guard.ReceiptNotReady('live Pusher Deployment is not fully ready and available')
        return {'pods': [{'name': pod} for pod in created], 'pod_created_at': created.copy()}

    def query(expression, start):
        assert expression == _counter_query(guard, PODS)
        return _http(pods=PODS if start >= initial + 360 else {'pusher-one'})

    def sleep(seconds):
        state['now'] += seconds

    namespace = guard.window_end.__globals__
    monkeypatch.setitem(namespace, 'time', SimpleNamespace(time=lambda: state['now'], sleep=sleep))
    monkeypatch.setitem(namespace, 'Prometheus', lambda _project: SimpleNamespace(query=query))
    receipt = {'recorded_at': created['pusher-one'], 'live_identity': {'pods': [], 'pod_created_at': created}}

    def run():
        return guard.window_end(int(NOW), receipt, guard.PROJECT, serving_identity)

    return run, reads, state, initial


def test_scale_down_after_the_startup_deadline_waits_for_the_replacement(guard, monkeypatch):
    # The autoscaler deletes one pod at +300s, past the startup deadline; its
    # replacement passes startup before the +360s probe.
    run, reads, state, initial = _startup_window(guard, monkeypatch, lambda offset: offset != 300)

    end = run()

    assert reads == [0, 60, 120, 180, 240, 300, 360]
    assert end == initial + 360 + guard.WINDOW_SECONDS
    assert state['now'] == end + guard.SETTLE_SECONDS


def test_readiness_wait_ends_five_minutes_after_the_last_ready_read(guard, monkeypatch):
    # Ready at +0s, then short from +60s on: the stretch that began at +60s
    # ends at +300s even though the first read was ready.
    run, reads, state, initial = _startup_window(guard, monkeypatch, lambda offset: offset < 60)

    with pytest.raises(guard.ReceiptNotReady, match='not fully ready'):
        run()

    assert reads == [0, 60, 120, 180, 240, 300]
    assert state['now'] == initial + 300 + guard.SETTLE_SECONDS


def test_settled_identity_waits_out_a_replacement_but_not_a_permanent_shortfall(guard, monkeypatch):
    clock = {'slept': 0}

    def sleep(seconds):
        clock['slept'] += seconds

    monkeypatch.setitem(guard.settled_identity.__globals__, 'time', SimpleNamespace(sleep=sleep))

    def identity(short_reads):
        def read():
            nonlocal short_reads
            if short_reads > 0:
                short_reads -= 1
                raise guard.ReceiptNotReady('live Pusher Deployment is not fully ready and available')
            return 'identity'

        return read

    assert guard.settled_identity(identity(2)) == 'identity'
    assert clock['slept'] == 2 * guard.SCRAPE_INTERVAL_SECONDS
    with pytest.raises(guard.ReceiptNotReady, match='not fully ready'):
        guard.settled_identity(identity(10**6))
    assert clock['slept'] == 2 * guard.SCRAPE_INTERVAL_SECONDS + guard.MAX_COUNTER_WAIT_SECONDS


@pytest.mark.parametrize(
    ('scenario', 'verdict', 'finding'),
    [
        ('empty-http', 'UNAVAILABLE', 'request series are missing'),
        ('scale-up', 'PASS', None),
        ('late-scale-up', 'PASS', None),
        ('replica-pending', 'PASS', None),
        ('pod-not-ready', 'PASS', None),
        ('pods-lag-deployment', 'PASS', None),
        ('never-ready', 'UNAVAILABLE', 'not fully ready'),
        ('final-not-ready', 'UNAVAILABLE', 'not fully ready'),
        ('final-scale-down', 'PASS', None),
        ('final-departed-5xx', 'FAIL', '5xx rate exceeds the rollout cap'),
        ('scale-down', 'PASS', None),
        ('zero-replicas', 'UNAVAILABLE', 'not fully ready'),
        ('changed-template', 'UNAVAILABLE', 'template changed'),
        ('missing-receipt-template', 'UNAVAILABLE', 'template is missing or mixed'),
        ('mixed-template', 'UNAVAILABLE', 'template is missing or mixed'),
        ('wrong-digest', 'UNAVAILABLE', 'exact candidate digest'),
        ('no-full-window-pods', 'UNAVAILABLE', 'No serving Pusher pods span'),
    ],
)
def test_full_chart_cli_binds_the_settled_window_to_the_rollout_template(
    guard, monkeypatch, tmp_path, capsys, scenario, verdict, finding
):
    rollout_completed = int(NOW - 10)
    recorded_at = datetime.fromtimestamp(NOW - 5, timezone.utc).isoformat()
    image = f'pusher@{DIGEST}'
    containers = [{'name': 'pusher', 'image': image}]

    def deployment(replicas, generation):
        return {
            'metadata': {'name': guard.WORKLOAD, 'uid': 'deployment-uid', 'generation': generation},
            'spec': {'template': {'spec': {'containers': containers}}},
            'status': dict.fromkeys(('replicas', 'readyReplicas', 'availableReplicas'), replicas)
            | {'observedGeneration': generation},
        }

    def ready_pod(name, created, pod_hash):
        return {
            'metadata': {
                'name': name,
                'uid': name + '-uid',
                'creationTimestamp': datetime.fromtimestamp(created, timezone.utc).isoformat(),
                'labels': {'pod-template-hash': pod_hash},
            },
            'spec': {'containers': containers},
            'status': {
                'phase': 'Running',
                'containerStatuses': [{'name': 'pusher', 'ready': True, 'imageID': image}],
            },
        }

    original_pods = [ready_pod(name, NOW - 30, 'candidate') for name in sorted(PODS)]
    live_pods = original_pods.copy()
    departing = {'final-scale-down', 'final-departed-5xx'}
    departed_pod = 'pusher-two' if scenario in departing else 'pusher-removed'
    if scenario == 'scale-down':
        original_pods.append(ready_pod('pusher-removed', NOW - 30, 'candidate'))
    identity = guard.validate_live_identity(
        deployment(len(original_pods), 1),
        {'items': original_pods},
        namespace=guard.NAMESPACE,
        repository='pusher',
        digest=DIGEST,
    )
    if scenario == 'missing-receipt-template':
        identity.pop('pod_template_hash')
    if scenario == 'zero-replicas':
        live_pods = []
    elif scenario not in {'empty-http', 'scale-down'} | departing:
        created = NOW + 150 if scenario == 'late-scale-up' else NOW + 90
        live_pods.append(ready_pod('pusher-added', created, 'candidate'))
    if scenario == 'changed-template':
        live_pods = [ready_pod(pod['metadata']['name'], NOW + 300, 'other') for pod in live_pods]
    if scenario == 'mixed-template':
        live_pods[-1]['metadata']['labels']['pod-template-hash'] = 'other'
    if scenario == 'wrong-digest':
        live_pods[-1]['status']['containerStatuses'][0]['imageID'] = 'pusher@sha256:' + 'b' * 64
    if scenario == 'no-full-window-pods':
        live_pods = live_pods[-1:]
    live_deployment = deployment(len(live_pods), 2)
    receipt = tmp_path / 'receipt.json'
    receipt.write_text(
        json.dumps(
            {
                'image': {'repository': 'pusher', 'digest': DIGEST},
                'live_identity': identity,
                'recorded_at': recorded_at,
            }
        )
    )
    monkeypatch.setattr(
        sys,
        'argv',
        [
            str(SCRIPT),
            '--rollout-completed-at',
            str(rollout_completed),
            '--deployment-receipt',
            str(receipt),
        ],
    )
    namespace = guard.main.__globals__
    state = {'time': NOW}
    initial_start = int(NOW - 5) + 1
    retries = {'replica-pending', 'pod-not-ready', 'pods-lag-deployment'}
    start = initial_start + (60 if scenario in retries else 0)
    measured = PODS
    if scenario == 'late-scale-up':
        start += 360
        measured = PODS | {'pusher-added'}
    # Only pods still serving at the final read need fresh scrapes and full coverage.
    live = PODS - {departed_pod} if scenario in departing | {'scale-down'} else measured
    live_http = _vector([]) if scenario == 'empty-http' else _http(pods=live)
    queries = _queries(guard, live_http, scrapes=None, restarts=0, pods=live)
    departed_query = guard.departed_http_query(guard.selector_for({departed_pod}))
    seen_ends = []

    def sleep(seconds):
        state['time'] += seconds

    def command_json(args):
        first = state['time'] == initial_start + guard.SETTLE_SECONDS
        final = state['time'] >= start + guard.WINDOW_SECONDS
        if args[6] == 'deployment':
            if first and scenario == 'late-scale-up':
                return deployment(len(original_pods), 1)
            # The autoscaler deleted one pod just before the final read; its
            # replacement passes startup before the next probe.
            scale_down = final and scenario == 'final-scale-down' and not state.get('scaled_down')
            if scale_down:
                state['scaled_down'] = True
            # The autoscaler deleted pusher-two during the window; its replacement is ready one read later.
            departing_now = final and scenario in departing and not state.get('departed')
            if departing_now:
                state['departed'] = True
            if (
                (first and scenario == 'replica-pending')
                or scenario == 'never-ready'
                or (final and scenario == 'final-not-ready')
                or scale_down
                or departing_now
            ):
                pending = deployment(len(live_pods), 2)
                pending['status']['readyReplicas'] -= 1
                return pending
            return live_deployment
        if first and scenario in {'pods-lag-deployment', 'late-scale-up'}:
            return {'items': original_pods}
        if first and scenario == 'pod-not-ready':
            pending = ready_pod('pusher-added', NOW + 90, 'candidate')
            pending['status']['containerStatuses'][0]['ready'] = False
            return {'items': [*original_pods, pending]}
        if final and scenario in departing:
            return {'items': [original_pods[0], ready_pod('pusher-added', NOW + 300, 'candidate')]}
        return {'items': live_pods}

    def query(expression, end):
        assert state['time'] >= end + guard.SETTLE_SECONDS
        if scenario == 'late-scale-up' and end <= start:
            # Both pods take 160s to report. The scale-up first appears at
            # +310s, after the initial deadline but well within its own.
            assert expression == _counter_query(guard, measured if end >= NOW + 150 else PODS)
            if end < NOW + 130:
                return _http(pods={'pusher-one'})
            return _http(pods=PODS if end < NOW + 310 else measured)
        receipt_pods = {pod['name'] for pod in identity['pods']}
        if expression == _counter_query(guard, receipt_pods):
            assert end == start
            return _http(pods=receipt_pods)
        seen_ends.append(end)
        if expression == departed_query:
            assert scenario in departing | {'scale-down'}
            # The deleted pod reported for part of the window only.
            if scenario == 'final-departed-5xx':
                return _http(total=3000, errors=2000, pods={departed_pod})
            return _http(total=600, pods={departed_pod})
        return queries[expression]

    diagnostic_windows = []

    def container_errors(_project, end, pods):
        diagnostic_windows.append((end, pods))
        return 0

    monkeypatch.setitem(namespace, 'time', SimpleNamespace(time=lambda: state['time'], sleep=sleep))
    monkeypatch.setitem(namespace, 'Prometheus', lambda _project: SimpleNamespace(query=query))
    monkeypatch.setitem(namespace, 'command_json', command_json)
    monkeypatch.setitem(namespace, 'container_error_count', container_errors)

    end = start + guard.WINDOW_SECONDS
    assert guard.main() == (0 if verdict == 'PASS' else 1)
    result = json.loads(capsys.readouterr().out)
    assert result['verdict'] == verdict
    if scenario == 'never-ready':
        assert state['time'] == initial_start + 300 + guard.SETTLE_SECONDS
    if scenario in {'wrong-digest', 'changed-template', 'mixed-template'}:
        assert state['time'] == initial_start + guard.SETTLE_SECONDS
    if scenario == 'final-departed-5xx':
        # Live pods: 1000 clean. Departed pod: 2000 of its 3000 in-window requests were 5xx.
        assert seen_ends == [end, end]
        assert result['requests'] == 4000
        assert result['error_rate'] == 0.5
    elif scenario == 'empty-http' or verdict == 'PASS':
        departed_reads = 1 if scenario in departing | {'scale-down'} else 0
        assert seen_ends == [end] * (2 + departed_reads)
        if scenario in departing | {'scale-down'}:
            assert result['requests'] == 1600
        assert diagnostic_windows == ([(end, PODS)] if scenario == 'empty-http' else [])
    else:
        assert not seen_ends
        assert result['findings'][0].startswith('Pusher cohort or template mismatch')
    if finding:
        assert finding in result['findings'][0]
