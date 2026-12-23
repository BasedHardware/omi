"""wave_observe.py: the observation it builds from load-balancer log fields and pod reads."""

from datetime import datetime, timedelta, timezone
import json
import re
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import wave_observe  # noqa: E402
import wave_plan  # noqa: E402

APID = wave_observe.canary.CONTRACT['canaryBackendService']
BACKEND = wave_observe.canary.CONTRACT['incumbentBackendService']
REVISION = 'a' * 40


def entry(method, status, path, arm=APID, latency='0.100s'):
    return (method, str(status), latency, f'https://api.omi.me{path}', arm)


def observe(name, entries, weight=10, baseline=None):
    return wave_observe.aggregate(wave_plan.wave(name), weight, 60, entries, baseline)


def test_filter_names_every_wave_path_and_the_window():
    flt = wave_observe.log_filter(wave_plan.wave('2D'), '2026-12-15T03:00:00Z', '2026-12-15T04:00:00Z')
    assert 'resource.labels.url_map_name="custom-domains-49a4"' in flt
    assert r'/v1/proactivity/items/.*' in flt and r'/v2/agent/provision' in flt
    assert 'timestamp>="2026-12-15T03:00:00Z" AND timestamp<"2026-12-15T04:00:00Z"' in flt


def test_url_level_parity_compares_status_codes_per_url():
    obs = observe('2A', [
        entry('GET', 200, '/v2/firmware/latest?device=a'), entry('GET', 200, '/v2/firmware/latest?device=a', BACKEND),
        entry('GET', 404, '/v2/firmware/stable?x=1'), entry('GET', 200, '/v2/firmware/stable?x=1', BACKEND),
    ])
    routes = obs['parity']['routes']
    assert (routes['GET /v2/firmware/latest']['level'], routes['GET /v2/firmware/latest']['mismatches']) == ('url', 0)
    assert (routes['GET /v2/firmware/stable']['level'], routes['GET /v2/firmware/stable']['mismatches']) == ('url', 1)
    assert routes['GET /v2/agent/status']['level'] == 'unobserved'


def test_pattern_level_parity_compares_status_classes_when_no_url_pairs():
    obs = observe('2D', [
        entry('POST', 200, '/v1/proactivity/items/a/outcomes'), entry('POST', 404, '/v1/proactivity/items/a/outcomes'),
        entry('POST', 200, '/v1/proactivity/items/b/outcomes', BACKEND),
        entry('POST', 410, '/v2/agent/provision'), entry('POST', 503, '/v2/agent/provision'),
        entry('POST', 410, '/v2/agent/provision?x', BACKEND),
    ])
    routes = obs['parity']['routes']
    outcomes = routes['POST /v1/proactivity/items/{item_id}/outcomes']
    assert (outcomes['level'], outcomes['samples'], outcomes['mismatches']) == ('pattern', 2, 1)  # 4xx never from backend
    assert routes['POST /v2/agent/provision']['mismatches'] == 1  # 5xx
    assert routes['POST /v2/agent/provision']['canary_classes'] == ['4xx', '5xx']
    assert obs['canary']['status_5xx'] == 1 and obs['canary']['requests'] == 4


def test_unobserved_reports_the_incumbent_count_and_unpaired_has_no_incumbent_answer():
    obs = observe('2D', [entry('POST', 410, '/v2/agent/vm/stop-self', BACKEND)] * 3 +
                  [entry('POST', 200, '/v1/staged-tasks/migrate')])
    routes = obs['parity']['routes']
    assert routes['POST /v2/agent/vm/stop-self']['level'] == 'unobserved'
    assert routes['POST /v2/agent/vm/stop-self']['incumbent_requests'] == 3
    assert routes['POST /v1/staged-tasks/migrate']['level'] == 'unpaired'
    # The incumbent count the lead reads includes requests the client left before any status.
    gone = ('POST', '', '30.000s', 'https://api.omi.me/v2/agent/vm/stop-self', BACKEND)
    assert observe('2D', [gone, gone])['parity']['routes']['POST /v2/agent/vm/stop-self']['incumbent_requests'] == 2


def test_at_100_the_incumbent_classes_and_arm_come_from_the_baseline():
    before = observe('receipts-wait', [entry('POST', 200, '/v2/sync-local-files/receipts/wait', BACKEND, '20.000s')] * 9 +
                     [entry('POST', 200, '/v2/sync-local-files/receipts/wait', APID, '20.000s')])
    full = observe('receipts-wait', [entry('POST', 200, '/v2/sync-local-files/receipts/wait', latency='20.100s'),
                                     entry('POST', 429, '/v2/sync-local-files/receipts/wait')], weight=100, baseline=before)
    route = full['parity']['routes']['POST /v2/sync-local-files/receipts/wait']
    assert (route['level'], route['mismatches'], route['incumbent_classes']) == ('pattern', 1, ['2xx'])
    assert full['baseline'] == {'requests': 9, 'status_5xx': 0, 'p99_ms': 20000.0}
    # The 50% stage's own baseline is carried forward when its incumbent arm was empty.
    assert observe('receipts-wait', [], weight=100, baseline=full)['baseline'] == full['baseline']


def test_at_100_leftover_python_answers_add_to_the_baseline_classes():
    path = '/v2/sync-local-files/receipts/wait'
    before = observe('receipts-wait', [entry('POST', 200, path, BACKEND), entry('POST', 429, path, BACKEND)])
    # The leftover's URL differs, so no URL pairs and the route is judged by status class.
    full = observe('receipts-wait', [entry('POST', 429, path), entry('POST', 200, f'{path}?guarded', BACKEND)],
                   weight=100, baseline=before)
    route = full['parity']['routes'][f'POST {path}']
    assert (route['level'], route['mismatches'], route['incumbent_classes']) == ('pattern', 0, ['2xx', '4xx'])


def test_at_100_a_leftover_on_the_same_url_is_neither_a_pair_nor_the_next_baseline():
    path = '/v2/sync-local-files/receipts/wait'
    before = observe('receipts-wait', [entry('POST', 200, path, BACKEND), entry('POST', 429, path, BACKEND)])
    entries = [entry('POST', 429, path), entry('POST', 200, path, BACKEND, '9.000s')]
    full = observe('receipts-wait', entries, weight=100, baseline=before)
    route = full['parity']['routes'][f'POST {path}']
    assert (route['level'], route['mismatches']) == ('pattern', 0)
    # A later 100% window keeps the last ramp stage as its reference, not this window's leftover.
    again = observe('receipts-wait', entries, weight=100, baseline=full)
    assert again['baseline'] == full['baseline'] and again['baseline']['requests'] == 2
    # A class Python never answered still counts against Go.
    broken = observe('receipts-wait', [entry('POST', 503, path), *entries], weight=100, baseline=before)
    assert broken['parity']['routes'][f'POST {path}']['mismatches'] == 1


def test_methods_no_wave_route_serves_count_as_foreign_on_the_canary_arm_only():
    obs = observe('receipts-wait', [
        entry('GET', 405, '/v2/sync-local-files/receipts/wait'),
        entry('OPTIONS', 200, '/v2/sync-local-files/receipts/wait'),
        entry('PUT', 404, '/v2/sync-local-files/receipts/wait'),
        entry('DELETE', 200, '/v2/sync-local-files/receipts/wait'),
        entry('GET', 200, '/v2/sync-local-files/receipts/wait', BACKEND),
    ])
    assert obs['canary']['non_get'] == {'requests': 4, 'status_405': 1, 'status_404': 1, 'options_status_200_or_400': 1}
    assert obs['canary']['requests'] == 0 and obs['incumbent']['requests'] == 0


def test_head_belongs_to_a_get_route_unless_the_wave_lists_head():
    obs = observe('2A', [entry('HEAD', 200, '/v2/firmware/latest'), entry('HEAD', 200, '/v1/health')])
    assert obs['parity']['routes']['GET /v2/firmware/latest']['canary_requests'] == 1
    assert obs['canary']['non_get']['requests'] == 0  # /v1/health is not a 2A path at all
    obs = observe('2B', [entry('HEAD', 200, '/v1/health'), entry('GET', 200, '/v1/health')])
    routes = obs['parity']['routes']
    assert routes['HEAD /v1/health']['canary_requests'] == routes['GET /v1/health']['canary_requests'] == 1


def test_only_the_waves_exact_paths_count():
    obs = observe('receipts-wait', [entry('POST', 200, '/v2/sync-local-files'), entry('POST', 200, '/v2/sync-local-files/x'),
                                    entry('POST', 200, '/v2/sync-local-files/receipts/wait/', APID),
                                    entry('POST', 200, '/v2/sync-local-files/receipts/wait', 'other-be')])
    assert obs['canary']['requests'] == obs['incumbent']['requests'] == obs['canary']['non_get']['requests'] == 0
    assert obs['other_backends'] == {'other-be': 1}


def test_a_client_that_left_before_any_status_counts_as_a_request_without_a_class():
    obs = observe('receipts-wait', [('POST', '', '30.000s', 'https://api.omi.me/v2/sync-local-files/receipts/wait', APID)])
    assert (obs['canary']['requests'], obs['canary']['no_status'], obs['canary']['p99_ms']) == (1, 1, 30000.0)
    assert obs['parity']['routes']['POST /v2/sync-local-files/receipts/wait']['level'] == 'unobserved'


def test_p99_is_nearest_rank():
    assert wave_observe._p99([float(i) for i in range(1, 101)]) == 99.0 and wave_observe._p99([]) == 0


def pod(revision=REVISION, restarts=0, memory='512Mi', name='apid-a', created='2026-12-15T14:56:51Z'):
    return {'metadata': {'labels': {'omi_image_revision': revision}, 'name': name, 'creationTimestamp': created},
            'spec': {'containers': [{'name': 'apid', 'resources': {'limits': {'memory': memory}}}]},
            'status': {'containerStatuses': [{'restartCount': restarts}]}}


def test_pods_reads_revisions_restarts_and_peak_memory():
    revisions, health = wave_observe.pods({'items': [pod(), pod(restarts=2, name='apid-b', created='2026-12-15T17:27:59Z')]},
                                          'apid-a 3m 100Mi\napid-b 4m 200Mi\n')
    assert revisions == [REVISION]
    assert health == {'pods': 2, 'restarts': 2, 'max_memory_bytes': 200 * 2**20, 'memory_limit_bytes': 512 * 2**20,
                      'created': {'apid-a': '2026-12-15T14:56:51Z', 'apid-b': '2026-12-15T17:27:59Z'}}


@pytest.mark.parametrize(('items', 'top'), [
    ([], ''),
    ([pod()], ''),  # top missed a pod
    ([pod(), pod(memory='1Gi')], 'a 1m 1Mi\nb 1m 1Mi'),  # mixed limits
    ([{**pod(), 'spec': {'containers': [{'name': 'apid'}]}}], 'a 1m 1Mi'),
])
def test_pods_refuses_what_it_cannot_judge(items, top):
    with pytest.raises(ValueError):
        wave_observe.pods({'items': items}, top)


def test_observation_feeds_the_gate(monkeypatch):
    receipts = '/v2/sync-local-files/receipts/wait'
    entries = [entry('POST', 200, receipts + f'?n={i % 50}', latency='20.000s') for i in range(400)] + \
        [entry('POST', 200, receipts + f'?n={i % 50}', BACKEND, '20.000s') for i in range(3600)]
    obs = observe('receipts-wait', entries)
    _, health = wave_observe.pods({'items': [pod(memory='1Gi')]}, 'a 1m 100Mi')
    obs.update(revisions=[REVISION], pods=health, window={'start': '2026-12-15T16:39:10Z', 'end': '2026-12-15T17:39:10Z'})
    result = wave_plan.gate(obs, 'receipts-wait', REVISION, 10)
    assert result['decision'] == 'ADVANCE' and result['to_weight'] == 100
    assert result['routes'] == {'POST /v2/sync-local-files/receipts/wait': 'url'}


def test_cli_refuses_a_window_inside_the_log_lag():
    end = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
    out = subprocess.run([sys.executable, HERE / 'wave_observe.py', '--wave', '2A', '--weight', '10',
                          '--start', '2026-12-15T00:00:00Z', '--end', end], capture_output=True, text=True)
    assert out.returncode == 2 and 'log ingestion lag' in out.stderr and out.stdout == ''


def test_refusals_come_from_managed_prometheus_with_coverage():
    coverage, series, sampled, counts = wave_observe.refusal_queries('omi_apid_conversation_read_refused_total', 60)
    sel = 'job="prod-omi-apid",namespace="prod-omi-backend"'
    # Coverage is the fewest targets up at any minute; the gate compares it with kubectl's pods (F3).
    assert coverage == f'min_over_time((count by (revision) (up{{{sel}}} == 1))[60m:1m])'
    one = wave_observe.refusals('c', [{'metric': {'revision': 'r1'}, 'value': [0, '1']}], [], [], [], {'r1': 2})
    assert one['scraped_targets'] == {'r1': 1} and one['pods'] == {'r1': 2}
    assert wave_observe.pods_by_revision({'items': [pod(), pod(), pod('r2')]}) == {REVISION: 2, 'r2': 1}
    assert series == ('count by (revision) (last_over_time(omi_apid_conversation_read_refused_total'
                      '{job="prod-omi-apid",namespace="prod-omi-backend"}[60m]))')
    assert sampled == ('count by (revision) (count_over_time(omi_apid_conversation_read_refused_total'
                       '{job="prod-omi-apid",namespace="prod-omi-backend"}[60m]) >= 2)')
    assert counts.startswith('sum by (revision, route, reason) (increase(omi_apid_conversation_read_refused_total{')
    vec = lambda value, **metric: {'metric': metric, 'value': [0, value]}
    seen = wave_observe.refusals('c', [vec('2', revision='r1')], [vec('4', revision='r1')], [vec('3', revision='r1')],
                                 [vec('0', revision='r1', route='GET /v1/conversations', reason='a'),
                                  vec('0.4', revision='r1', route='GET /v1/conversations', reason='b')])
    # increase() extrapolates: a fraction of a refusal is still a refusal.
    assert seen == {'counter': 'c', 'pods': {}, 'scraped_targets': {'r1': 2}, 'series': {'r1': 4}, 'sampled': {'r1': 3},
                    'counts': {'r1': {'GET /v1/conversations a': 0, 'GET /v1/conversations b': 1}}}
    assert wave_observe.refusals('c', [], [], [], []) == {'counter': 'c', 'pods': {}, 'scraped_targets': {}, 'series': {}, 'sampled': {},
                                                          'counts': {}}


def test_a_template_wave_path_matches_one_segment():
    """Panel F1 (#28725): P2's `{conversation_id}` is one path segment in the log filter and the
    aggregate, not the literal template."""
    rx = re.compile("^" + wave_observe._path_re("/v1/conversations/{conversation_id}") + "$")
    assert rx.match("/v1/conversations/abc") and not rx.match("/v1/conversations/a/b") and not rx.match("/v1/conversations/")
    assert "/v1/conversations/[^/]+" in wave_observe.log_filter(wave_plan.wave("P2"), "a", "b")


def test_the_backend_read_keeps_only_drift_names_and_secret_references(monkeypatch):
    service = {'status': {'traffic': [{'revisionName': 'backend-1', 'percent': 100},
                                      {'revisionName': 'backend-0', 'percent': 0}, {'percent': 0, 'tag': 'x'}]}}
    revision = {'spec': {'containers': [{'env': [
        {'name': 'REVIEW_SURFACE_MODE', 'value': 'on'},
        {'name': 'OPENAI_API_KEY', 'valueFrom': {'secretKeyRef': {'name': 's', 'key': 'k'}}},
        {'name': 'CONVERSATIONS_V3_LIVE_RECAP_COHORT', 'valueFrom': {'secretKeyRef': {'name': 'c', 'key': '1'}}},
        {'name': 'BUCKET_OBJECT_LAKE'}]}]}}
    calls = []

    def run(argv):
        calls.append(argv)
        return json.dumps(service if 'services' in argv else revision)
    monkeypatch.setattr(wave_observe, '_run', run)
    names = ['BUCKET_OBJECT_LAKE', 'CONVERSATIONS_V3_LIVE_RECAP_COHORT', 'REVIEW_SURFACE_MODE']
    got = wave_observe.backend_env(names)
    assert list(got) == ['backend-1']  # only revisions with positive traffic
    assert got['backend-1'] == [{'name': 'REVIEW_SURFACE_MODE', 'value': 'on'},
                                {'name': 'CONVERSATIONS_V3_LIVE_RECAP_COHORT',
                                 'valueFrom': {'secretKeyRef': {'name': 'c', 'key': '1'}}},
                                {'name': 'BUCKET_OBJECT_LAKE'}]
    assert all('--project' in a and 'us-central1' in a for a in calls)
    assert 'backend' in calls[0]
    assert wave_observe.backend_service(wave_plan.wave('2A')) == 'backend'
    for name in ('mcp-hosted', 'mcp-read-post'):
        assert wave_observe.backend_service(wave_plan.wave(name)) == 'backend-integration'
    for name in ('sync-upload', 'user-migration'):
        calls.clear()
        wave_observe.backend_env(names, service_name=wave_observe.backend_service(wave_plan.wave(name)))
        assert 'backend-sync' in calls[0]
    # Panel F2 (#28730): a secretRefs name set as a plain value keeps its name, never its value.
    plain = {'spec': {'containers': [{'env': [{'name': 'CONVERSATIONS_V3_LIVE_RECAP_COHORT', 'value': 'leak'}]}]}}
    assert wave_observe.drift_entries(plain, names, ('CONVERSATIONS_V3_LIVE_RECAP_COHORT',)) == [
        {'name': 'CONVERSATIONS_V3_LIVE_RECAP_COHORT'}]
    plain['spec']['containers'][0]['env'][0]['name'] = 'SYNC_CONTENT_ID_SECRET'
    assert wave_observe.drift_entries(plain, ['SYNC_CONTENT_ID_SECRET']) == [{'name': 'SYNC_CONTENT_ID_SECRET'}]
    with pytest.raises(ValueError, match='positive traffic'):
        wave_observe.serving_revisions({'status': {'traffic': [{'revisionName': 'r', 'percent': 0}]}})


def test_status_poll_sample_includes_short_hex_but_excludes_legacy_and_head():
    path = '/v2/sync-local-files/bp_go_' + 'ab' * 32
    obs = observe('status-poll', [
        entry('GET', 200, path + '?surface_open=true'), entry('GET', 200, path, BACKEND),
        entry('GET', 404, path[:-1], BACKEND), entry('GET', 200, path.replace('bp_go_', 'bp_'), BACKEND),
        entry('HEAD', 200, path, BACKEND), entry('HEAD', 200, path),
    ])
    assert obs['canary']['requests'] == 1 and obs['incumbent']['requests'] == 2
    assert obs['canary']['non_get']['requests'] == 1
    assert '/v2/sync-local-files/bp_go_[a-f0-9]+' in wave_observe.log_filter(wave_plan.wave('status-poll'), 'a', 'b')


def test_detail_and_poll_cannot_count_each_others_requests():
    rows = [entry('GET', 200, '/v1/conversations/id?status_poll=1'),
            entry('GET', 500, '/v1/conversations/id?source=omi'),
            entry('GET', 200, '/v1/conversations/id?status_poll=', BACKEND),
            entry('GET', 200, '/v1/conversations/live', BACKEND),
            entry('GET', 200, '/v1/conversations/id?translation_cursor=', BACKEND)]
    for name, failures in [('P2', 0), ('D1', 1)]:
        obs = observe(name, rows)
        assert obs['canary']['requests'] == 1 and obs['canary']['status_5xx'] == failures
        assert obs['incumbent']['requests'] == 0


def test_migration_compares_against_sync_only():
    path = '/v1/users/migration/batch-requests'
    obs = observe('user-migration', [
        entry('POST', 200, path), entry('POST', 200, path, 'custom-domains-api-omi-me-backend-sync-49a4-be'),
        entry('POST', 500, path, BACKEND),
    ])
    assert obs['incumbent']['requests'] == 1 and obs['incumbent']['status_5xx'] == 0
    assert obs['other_backends'] == {BACKEND: 1}


def test_short_window_is_refused_before_collection(monkeypatch, capsys):
    monkeypatch.setattr(wave_observe, '_entries', lambda *_: pytest.fail('unexpected collection'))
    assert wave_observe.main(['--wave', 'D1', '--weight', '10', '--start', '2026-12-15T00:00:00Z',
                              '--end', '2026-12-15T00:00:59.999Z']) == 2
    out = capsys.readouterr()
    assert not out.out and 'at least 1 full minute' in out.err
    with pytest.raises(ValueError, match='1 full minute'):
        wave_observe.refusal_queries('c', 0)
    assert '[1m:1m]' in wave_observe.refusal_queries('c', 1)[0]


def test_failed_prom_query_keeps_auth_out_of_argv_and_errors(monkeypatch, capsys):
    token = 'ya29.synthetic'
    header = f'Authorization: Bearer {token}'
    monkeypatch.setattr(wave_observe, '_run', lambda argv: token)

    def fail_curl(argv, **kwargs):
        assert argv[0] == 'curl' and argv[argv.index('-H') + 1] == '@-'
        assert token not in str(argv) and 'Authorization' not in str(argv)
        assert kwargs['input'] == header + '\n' and kwargs['capture_output']
        raise subprocess.CalledProcessError(56, argv, stderr=header)

    monkeypatch.setattr(subprocess, 'run', fail_curl)
    monkeypatch.setattr(wave_observe, '_entries', lambda *_: wave_observe._prom('up', 'now'))
    assert wave_observe.main(['--wave', 'D1', '--weight', '10', '--start', '2026-12-15T00:00:00Z',
                              '--end', '2026-12-15T00:01:00Z']) == 2
    out = capsys.readouterr()
    assert not out.out and out.err == 'error: collector command exited 56\n'


@pytest.mark.parametrize('detail', ['Authorization: Bearer synthetic', 'ya29.synthetic'])
def test_observer_redacts_exception_details(monkeypatch, capsys, detail):
    def fail(*_):
        raise RuntimeError(detail)

    monkeypatch.setattr(wave_observe, '_entries', fail)
    assert wave_observe.main(['--wave', 'D1', '--weight', '10', '--start', '2026-12-15T00:00:00Z',
                              '--end', '2026-12-15T00:01:00Z']) == 2
    out = capsys.readouterr()
    assert not out.out and out.err == 'error: collector error (details redacted)\n'
