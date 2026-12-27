"""SCA-6161 backend-sync trial telemetry: profile, pending age, staging bytes, completions, refusals."""

import inspect
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from prometheus_client import REGISTRY

from database.batch_pipeline_upload_metrics import FULL_COMPLETIONS, observe_full_completion
from utils.batch_pipeline import live_upload
from utils.conversations.v3 import metrics as v3_metrics
from utils.conversations.v3 import service as v3_service
from utils.sync import designed_refusal, staging_bytes

BACKEND = Path(__file__).resolve().parents[2]
TRIAL_PROFILE = BACKEND / 'deploy' / 'cloud_run_gmp_backend_sync.yaml'
SYNC_PROFILE = BACKEND / 'deploy' / 'cloud_run_gmp_sync.yaml'
TRACE = '0af7651916cd43dd8448eb211c80319c'


def _relabels(profile):
    return yaml.safe_load(profile.read_text(encoding='utf-8'))['spec']['endpoints'][0]['metricRelabeling']


def _kept(name, relabels, component=''):
    labels = {'__name__': name, 'component': component}
    for rule in relabels:
        value = ';'.join(labels.get(key, '') for key in rule['sourceLabels'])
        matched = re.fullmatch(rule['regex'], value)
        if rule['action'] == 'keep' and not matched:
            return False
        if rule['action'] == 'drop' and matched:
            return False
    return True


def _trial_config():
    return yaml.safe_load(TRIAL_PROFILE.read_text(encoding='utf-8'))


def test_trial_profile_adds_revision_attribution_and_keeps_service():
    config = _trial_config()
    assert config['kind'] == 'RunMonitoring'
    assert config['spec']['targetLabels']['metadata'] == ['service', 'revision']


@pytest.mark.parametrize('profile', [BACKEND / 'deploy/cloud_run_gmp_sidecar.yaml', TRIAL_PROFILE])
def test_go_finalization_signals_are_scraped_with_the_receiving_revision(profile):
    spec = yaml.safe_load(profile.read_text(encoding='utf-8'))['spec']
    assert 'revision' in spec['targetLabels']['metadata']
    endpoint = spec['endpoints'][0]
    assert (endpoint['port'], endpoint['path'], endpoint['interval']) == (9090, '/metrics', '120s')
    relabels = endpoint['metricRelabeling']
    assert _kept('omi_conversation_finalization_dead_letter_total', relabels)
    for suffix in ('bucket', 'count', 'sum'):
        assert _kept(f'omi_closed_to_summary_seconds_{suffix}', relabels)


def test_trial_profile_retains_the_exact_aggregate_worker_rss_family():
    assert _kept('process_resident_memory_bytes', _relabels(TRIAL_PROFILE))


@pytest.mark.parametrize('name', ['omi_sync_staging_local_bytes', 'omi_sync_staging_local_files'])
def test_trial_profile_keeps_the_staging_aggregates(name):
    assert _kept(name, _relabels(TRIAL_PROFILE))


def test_trial_profile_keeps_the_live_pending_age_histogram():
    for suffix in ('bucket', 'count', 'sum'):
        assert _kept(f'omi_conversations_v3_live_pending_age_seconds_{suffix}', _relabels(TRIAL_PROFILE))
    assert _kept('omi_batch_pipeline_full_completions_total', _relabels(TRIAL_PROFILE))


@pytest.mark.parametrize(
    'name',
    [
        'omi_batch_pipeline_vendor_attempt_audio_seconds_by_bucket_total',
        'omi_batch_pipeline_vendor_vad_audio_seconds_total',
        'omi_batch_pipeline_vendor_vad_speech_seconds_total',
        'omi_batch_pipeline_vendor_vad_candidate_retained_seconds_total',
    ],
)
def test_batch_vendor_audio_by_bucket_is_declared_and_kept_on_sync(name):
    inventory = json.loads((BACKEND / 'charts/monitoring/metric-inventory.prod.json').read_text())
    assert name in inventory['declared_metrics']
    assert _kept(name, _relabels(TRIAL_PROFILE))
    assert _kept(name, _relabels(SYNC_PROFILE))


def test_the_other_sync_services_keep_the_unchanged_profile():
    config = yaml.safe_load(SYNC_PROFILE.read_text(encoding='utf-8'))
    assert config['spec']['targetLabels']['metadata'] == ['service']
    assert not _kept('process_resident_memory_bytes', _relabels(SYNC_PROFILE))


def test_trial_profile_stays_within_the_sync_sample_budget():
    trial = _trial_config()
    sync = yaml.safe_load(SYNC_PROFILE.read_text(encoding='utf-8'))
    assert trial['spec']['limits'] == sync['spec']['limits']
    # Only backend-sync consumes C1 telemetry. Conversation counts, wake and age histograms,
    # and three finish events plus seconds per arm/class add 2 + 2*23 + 4*24 + 4*4 = 160 samples.
    # The shared Sync profile also keeps long Finish telemetry as a fallback.
    trial_regex = trial['spec']['endpoints'][0]['metricRelabeling'][0]['regex']
    sync_regex = sync['spec']['endpoints'][0]['metricRelabeling'][0]['regex']
    assert (
        trial_regex
        == '(process_resident_memory_bytes|list_read_(requests_total|documents_total|seconds_(bucket|sum|count))|'
        + sync_regex.replace('|pending_age_seconds|', '|pending_age_seconds|live_pending_age_seconds|', 1)
        .replace(
            '|late_follow_up_presence)_total|',
            '|late_follow_up_presence|c1_conversations|c1_finish_events|c1_finish_delay_seconds)_total|'
            'c1_(wake|finish)_seconds_(bucket|sum|count)|',
            1,
        )
        .replace('|batch_pipeline_.*|', '|batch_pipeline_.*|batch_realtime_webhook_dispatch_total|', 1)
        .replace(
            'conversations_v3_fast_finish_(scrape_ready|provider_audio_seconds_total|provider_requests_total)|', '', 1
        )
        # The audio resend paths run only on backend-sync.
        .replace(
            'omi_(batch_orphaned_receipts_total|',
            'omi_(batch_orphaned_receipts_total|audio_resend_(pieces|windows)_total|',
            1,
        )
        + ')'
    )


@pytest.mark.parametrize('profile', [SYNC_PROFILE, TRIAL_PROFILE])
@pytest.mark.parametrize(
    'name',
    [
        'omi_conversations_v3_park_decisions_total',
        'omi_conversations_v3_backoff_owners_total',
        'omi_conversations_v3_recent_speech_blocked_total',
        'omi_conversations_v3_blocked_total',
        'omi_conversations_v3_set_aside_total',
    ],
)
def test_v3_park_and_set_aside_counters_fit_the_scrape_allowlist(profile, name):
    # The builder runs on the sync services: a counter outside the keep rule never reaches Prometheus (#27655).
    assert _kept(name, _relabels(profile))


@pytest.mark.parametrize('profile', [SYNC_PROFILE, TRIAL_PROFILE])
def test_v3_final_refusals_export_only_the_declared_counter(profile):
    relabels = _relabels(profile)
    name = 'omi_conversations_v3_reconcile_final_refusals'
    assert _kept(f'{name}_total', relabels)
    assert not _kept(f'{name}_created', relabels)
    inventory = json.loads((BACKEND / 'charts/monitoring/metric-inventory.prod.json').read_text(encoding='utf-8'))
    assert f'{name}_total' in inventory['datasource_metrics']['gmp-cloud-run']['declared_metrics']


@pytest.mark.parametrize('profile', [SYNC_PROFILE, TRIAL_PROFILE])
def test_native_finish_metrics_fit_the_scrape_allowlist(profile):
    relabels = _relabels(profile)
    for suffix in ('bucket', 'count', 'sum'):
        assert _kept(f'omi_native_finish_to_durable_transcript_seconds_{suffix}', relabels)
    assert _kept('omi_native_finish_transcript_settlements_total', relabels)
    assert not _kept('omi_native_finish_to_durable_transcript_seconds_created', relabels)
    assert not _kept('omi_native_finish_transcript_settlements_created', relabels)


def _histogram_count(name):
    return REGISTRY.get_sample_value(f'{name}_count') or 0


def test_live_pending_age_counts_only_loaded_pending_rows():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    rows = [
        {'v3_pending': True, 'v3_pending_since': now - timedelta(minutes=5)},
        {'v3_pending': True, 'v3_pending_since': now - timedelta(minutes=45)},
        {'v3_pending': False, 'v3_pending_since': now - timedelta(minutes=5)},
        {'v3_pending': True, 'v3_pending_since': 'not-a-datetime'},
        {'v3_pending': True, 'v3_pending_since': now + timedelta(minutes=5)},
    ]
    before = _histogram_count('omi_conversations_v3_live_pending_age_seconds')
    v3_metrics.observe_live_pending_age(rows, now)
    assert _histogram_count('omi_conversations_v3_live_pending_age_seconds') - before == 3


def test_live_pending_age_has_no_identity_labels():
    assert v3_metrics.LIVE_PENDING_AGE._labelnames == ()


def test_reconcile_observes_pending_age_after_the_live_load_only():
    source = inspect.getsource(inspect.unwrap(v3_service.reconcile))
    load = source.index('eligible = [r for r in recordings.values() if policy.builder_eligible(r)]')
    observe = source.index('observe_live_pending_age(eligible, now)')
    assert observe > load
    assert 'if not derive and not on_open:' in source[load:observe]


@pytest.fixture()
def tree(tmp_path):
    root = tmp_path / 'syncing'
    (root / 'uid-a' / 'job-1').mkdir(parents=True)
    (root / 'uid-a' / 'job-1' / 'a.bin').write_bytes(b'x' * 11)
    (root / 'uid-b').mkdir()
    (root / 'uid-b' / 'b.bin').write_bytes(b'y' * 7)
    return root


def test_a_file_still_being_written_counts_once_at_its_current_size(tree):
    target = tree / 'uid-b' / 'partial.bin'
    with open(target, 'wb') as stream:
        stream.write(b'p' * 4)
        stream.flush()
        during = staging_bytes.measure(tree, entry_limit=1000, time_limit=5)
        stream.write(b'p' * 6)
    after = staging_bytes.measure(tree, entry_limit=1000, time_limit=5)
    assert (during.bytes, during.files) == (22, 3)
    assert (after.bytes, after.files) == (28, 3)


def test_a_replaced_worker_leaves_bytes_counted_once_by_the_new_sampler(tree):
    # The old worker wrote its subtree and died before cleanup; the replacement's single
    # sampler still sees that tree once, and a fresh come-and-go worker adds no second count.
    (tree / 'uid-orphan' / 'job-9').mkdir(parents=True)
    (tree / 'uid-orphan' / 'job-9' / 'd.bin').write_bytes(b'd' * 9)
    first = staging_bytes.measure(tree, entry_limit=1000, time_limit=5)
    second = staging_bytes.measure(tree, entry_limit=1000, time_limit=5)
    assert first.bytes == second.bytes == 27


def test_measure_sums_regular_files_without_paths(tree):
    sample = staging_bytes.measure(tree, entry_limit=1000, time_limit=5)
    assert (sample.bytes, sample.files, sample.complete) == (18, 2, True)


def test_missing_tree_is_a_complete_zero_not_an_absent_series(tmp_path):
    sample = staging_bytes.measure(tmp_path / 'syncing', entry_limit=1000, time_limit=5)
    assert (sample.bytes, sample.files, sample.complete) == (0, 0, True)


def test_a_bound_marks_the_walk_incomplete_and_keeps_readable_bytes(tree):
    sample = staging_bytes.measure(tree, entry_limit=1, time_limit=5)
    assert sample.complete is False


def test_symlinks_are_not_followed(tree, tmp_path):
    outside = tmp_path / 'outside.bin'
    outside.write_bytes(b'z' * 100)
    os.symlink(outside, tree / 'uid-b' / 'link.bin')
    sample = staging_bytes.measure(tree, entry_limit=1000, time_limit=5)
    assert (sample.bytes, sample.files, sample.complete) == (18, 2, True)


def test_cleanup_and_concurrent_writes_are_counted_once(tree):
    # A second job subtree on the same instance: two workers write to one tree, one walk.
    (tree / 'uid-a' / 'job-2').mkdir()
    (tree / 'uid-a' / 'job-2' / 'c.bin').write_bytes(b'c' * 5)
    first = staging_bytes.measure(tree, entry_limit=1000, time_limit=5)
    assert (first.bytes, first.files) == (23, 3)
    # A request-level failure removes its whole subtree; the next walk sees it gone.
    import shutil

    shutil.rmtree(tree / 'uid-a' / 'job-2')
    second = staging_bytes.measure(tree, entry_limit=1000, time_limit=5)
    assert (second.bytes, second.files) == (18, 2)


class _Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def _family(collector, name):
    for family in collector.collect():
        if family.name == name:
            return family
    return None


def test_scrape_uses_only_the_cached_background_sample(tree):
    clock = _Clock()
    collector = staging_bytes.StagingBytesCollector(tree, interval_seconds=lambda: 60, clock=clock)
    # An initial scrape exposes no byte totals while the first background walk is pending.
    assert _family(collector, 'omi_sync_staging_local_bytes') is None
    assert _family(collector, 'omi_sync_staging_scan_complete').samples[0].value == 0

    collector.refresh()
    bytes_family = _family(collector, 'omi_sync_staging_local_bytes')
    assert bytes_family.samples[0].value == 18
    assert _family(collector, 'omi_sync_staging_scan_complete').samples[0].value == 1

    # A slow walk is never started by collect(), even after the sample interval.
    (tree / 'uid-b' / 'late.bin').write_bytes(b'q' * 3)
    clock.now += 61
    assert _family(collector, 'omi_sync_staging_local_bytes').samples[0].value == 18
    assert _family(collector, 'omi_sync_staging_sample_age_seconds').samples[0].value == 61

    # The background refresher updates the snapshot independently of scrapes.
    collector.refresh()
    assert _family(collector, 'omi_sync_staging_local_bytes').samples[0].value == 21


@pytest.mark.asyncio
async def test_refresh_loop_offloads_walk_and_scrape_stays_available(monkeypatch, tree):
    import asyncio

    from utils import executors

    collector = staging_bytes.StagingBytesCollector(tree)
    started, release = asyncio.Event(), asyncio.Event()

    async def run_blocking(executor, fn, *args, **kwargs):
        assert executor is executors.storage_executor
        started.set()
        await release.wait()
        return fn(*args, **kwargs)

    async def stop_after_refresh(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(executors, 'run_blocking', run_blocking)
    monkeypatch.setattr(staging_bytes.asyncio, 'sleep', stop_after_refresh)
    task = asyncio.create_task(collector.refresh_forever())
    await started.wait()

    # The sample walk is still pending; a concurrent scrape returns immediately.
    assert _family(collector, 'omi_sync_staging_scan_complete').samples[0].value == 0
    assert _family(collector, 'omi_sync_staging_local_bytes') is None

    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _family(collector, 'omi_sync_staging_local_bytes').samples[0].value == 18


def test_sampler_registers_once_per_process(monkeypatch, tree):
    from prometheus_client import CollectorRegistry
    from utils import executors

    registry = CollectorRegistry()
    tasks = []

    def capture_task(coro, *, name):
        tasks.append((coro, name))

    monkeypatch.setattr(staging_bytes, '_started', False)
    monkeypatch.setattr(executors, 'start_background_task', capture_task)
    assert staging_bytes.start_staging_sampler(tree, registry=registry) is True
    assert staging_bytes.start_staging_sampler(tree, registry=registry) is False
    assert [name for _, name in tasks] == ['sync_staging_sample_refresh']
    for coro, _ in tasks:
        coro.close()


class _Binding:
    def __init__(self, ids, owner_id='synthetic-owner'):
        self.segment_ids = tuple(ids)
        self.owner_id = owner_id


def _completion(labels):
    return REGISTRY.get_sample_value('omi_batch_pipeline_full_completions_total', labels) or 0


@pytest.mark.parametrize(
    'ids,result,labels',
    [
        (('a',), {'outcome': 'success'}, {'unit': 'single', 'outcome': 'text'}),
        (('a', 'b'), {'outcome': 'success'}, {'unit': 'multipart', 'outcome': 'text'}),
        (('a',), {'outcome': 'expected_silence'}, {'unit': 'single', 'outcome': 'silence'}),
    ],
)
def test_full_completion_labels_are_closed_and_unit_scoped(ids, result, labels):
    before = _completion(labels)
    observe_full_completion(_Binding(ids), result)
    assert _completion(labels) - before == 1


def test_full_completion_skips_deleted_and_replayed_results():
    labels = {'unit': 'single', 'outcome': 'text'}
    before = _completion(labels)
    observe_full_completion(_Binding(('a',)), None)
    observe_full_completion(_Binding(('a',)), {'reason_code': 'source_deleted'})
    assert _completion(labels) - before == 0


def test_acknowledge_returns_true_once_and_false_on_replay(monkeypatch):
    from tests.unit.test_batch_pipeline_quarantine import projection_fixture

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    client, store, binding = projection_fixture()
    ledger = client.rows[('users', binding.owner_id, 'sync_content_ledger', binding.content_id)]
    ledger['status'] = 'completed'
    ledger['result'] = {'failed_segments': 0, 'total_segments': 2, 'errors': [], 'outcome': 'success'}
    assert store.acknowledge('good', binding, 1000.0) is True
    # A retry after the terminal state applied re-writes the same row but is not a new completion.
    assert store.acknowledge('good', binding, 1001.0) is False


def test_publish_completion_does_not_count_a_later_sibling_after_first_ack_is_terminal(monkeypatch):
    from types import SimpleNamespace

    from utils.batch_pipeline import projection as projection_module
    import utils.batch_pipeline.retention as retention

    monkeypatch.setattr(retention, 'expire_completed_segment', lambda *args, **kwargs: True)

    class _Store:
        def __init__(self, transitions):
            self.transitions = list(transitions)
            self.acks = []
            self.store = SimpleNamespace()

        def ref(self, _table, _key):
            return SimpleNamespace(get=lambda: SimpleNamespace(to_dict=lambda: {'projection_state': 'ready'}))

        def acknowledge(self, sibling, binding, clock, policy=None):
            self.acks.append(sibling)
            return self.transitions.pop(0)

    projector = object.__new__(projection_module.Projector)
    projector.publish = lambda binding, result: None
    projector.clock = lambda: 1.0
    binding = _Binding(('first', 'second'))
    labels = {'unit': 'multipart', 'outcome': 'text'}
    before = _completion(labels)
    projector.store = _Store([False, True])
    projector.publish_completion(binding, {'outcome': 'success'}, policy=None)
    assert projector.store.acks == ['first', 'second']
    assert _completion(labels) - before == 0


def test_publish_completion_retry_cannot_count_a_later_sibling_twice(monkeypatch):
    from types import SimpleNamespace

    from utils.batch_pipeline import projection as projection_module
    import utils.batch_pipeline.retention as retention

    monkeypatch.setattr(retention, 'expire_completed_segment', lambda *args, **kwargs: True)

    class _Store:
        def __init__(self, outcomes):
            self.outcomes = list(outcomes)
            self.store = SimpleNamespace()

        def ref(self, _table, _key):
            return SimpleNamespace(get=lambda: SimpleNamespace(to_dict=lambda: {'projection_state': 'ready'}))

        def acknowledge(self, _sibling, _binding, _clock, policy=None):
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    projector = object.__new__(projection_module.Projector)
    projector.publish = lambda binding, result: None
    projector.clock = lambda: 1.0
    binding = _Binding(('first', 'second'))
    labels = {'unit': 'multipart', 'outcome': 'text'}
    before = _completion(labels)

    # First ack commits, then the attempt is interrupted before the second ack.
    projector.store = _Store([True, projection_module.ProjectionBlocked('retention retry')])
    with pytest.raises(projection_module.ProjectionBlocked):
        projector.publish_completion(binding, {'outcome': 'success'}, policy=None)
    assert _completion(labels) - before == 1

    # Retry replays the first part and applies the second. Only the first live
    # sibling can represent this unit, so the second transition is not counted.
    projector.store = _Store([False, True])
    projector.publish_completion(binding, {'outcome': 'success'}, policy=None)
    assert _completion(labels) - before == 1


def test_acknowledge_returns_the_first_applied_transition_only():
    source = inspect.getsource(
        __import__('database.batch_pipeline_projection', fromlist=['ProjectionStore']).ProjectionStore.acknowledge
    )
    assert "first_applied = session.entry.get('projection_state') != 'completed'" in source
    assert 'return first_applied' in source


def test_completion_is_recorded_once_at_the_first_terminal_acknowledgment():
    from utils.batch_pipeline import projection

    source = inspect.getsource(projection.Projector.publish_completion)
    assert 'acknowledged = self.store.acknowledge(' in source
    assert source.count('observe_full_completion(binding, result)') == 1
    assert 'count_this_ack = sibling == binding.segment_ids[0]' in source
    assert 'if acknowledged and count_this_ack:' in source


@pytest.mark.asyncio
async def test_designed_wait_record_has_bounded_reason_trace_and_no_uid(caplog):
    @designed_refusal.designed_refusal_outcome
    async def handler():
        designed_refusal.bind_request(f'{TRACE}/1;o=1')
        return live_upload._pending(live_upload.RecordUploadWait.AUDIO_COVERAGE_UNPROVEN, 'synthetic')

    with caplog.at_level(logging.INFO, logger=designed_refusal.__name__):
        response = await designed_refusal.records_designed_refusals(handler)()
    assert response.status_code == 503
    assert caplog.records[-1].getMessage() == (
        f'sync_upload_refused status=503 class=designed reason=record_wait_audio_coverage_unproven trace={TRACE}'
    )
    assert 'uid=' not in caplog.records[-1].getMessage()


@pytest.mark.asyncio
async def test_a_failed_wait_shares_the_code_but_stays_unmarked(caplog):
    @designed_refusal.designed_refusal_outcome
    async def handler():
        designed_refusal.bind_request(f'{TRACE}/1;o=1')
        return live_upload._pending(live_upload.RecordUploadWait.COVERAGE_CHECK_FAILED, 'synthetic')

    with caplog.at_level(logging.INFO, logger=designed_refusal.__name__):
        response = await designed_refusal.records_designed_refusals(handler)()
    assert response.status_code == 503
    assert not [r for r in caplog.records if r.getMessage().startswith('sync_upload_refused ')]


def test_bounded_reason_folds_free_text():
    assert designed_refusal.bounded_reason('dispatch_hold') == 'dispatch_hold'
    assert designed_refusal.bounded_reason('Mixed Case') == 'other'
    assert designed_refusal.bounded_reason('x' * 65) == 'other'


def test_coalescing_wait_is_marked_as_a_designed_refusal():
    source = (BACKEND / 'utils/batch_pipeline/upload_coalescing.py').read_text(encoding='utf-8')
    assert "mark_designed_refusal('coalescing_wait')" in source


def test_guard_parser_accepts_the_structured_and_legacy_records():
    source = (BACKEND / 'scripts/guard_eval.py').read_text(encoding='utf-8')
    assert "(?: uid=\\S+)? status=(\\d{{3}})" in source
    assert "(?:class=designed )?reason=" in source


def test_main_starts_the_sampler_from_the_maintenance_path():
    source = (BACKEND / 'main.py').read_text(encoding='utf-8')
    maintenance = source[source.index('def _start_maintenance()') :]
    assert 'staging_telemetry_enabled()' in maintenance[:400]
    assert 'start_staging_sampler()' in maintenance[:400]
    assert '\n    _start_maintenance()\n' in source


@pytest.mark.parametrize('profile', ['sidecar', 'backend_sync', 'backend_integration'])
def test_conversation_list_metrics_are_scraped(profile):
    rules = _relabels(BACKEND / 'deploy' / f'cloud_run_gmp_{profile}.yaml')
    for suffix in ('requests_total', 'documents_total', 'seconds_bucket', 'seconds_count', 'seconds_sum'):
        assert _kept('list_read_' + suffix, rules)
    assert not _kept('list_read_seconds_created', rules)
    assert _kept('omi_mcp_get_conversations_read_failures_total', rules) == (profile != 'backend_sync')
    if profile == 'backend_integration':
        assert not _kept('omi_mcp_get_conversations_read_failures_created', rules)
    if profile != 'backend_sync':
        assert _kept('omi_external_list_http_requests_total', rules)
        assert _kept('omi_external_list_conversation_503_total', rules)
    if profile == 'backend_integration':
        assert _kept('omi_mcp_tool_calls_total', rules)
        assert _kept('omi_mcp_get_conversations_results_total', rules)
        assert not _kept('omi_mcp_get_conversations_results_created', rules)


def test_hosted_search_memory_outcomes_are_declared_and_scraped():
    name = 'omi_mcp_search_memories_outcomes_total'
    rules = _relabels(BACKEND / 'deploy/cloud_run_gmp_backend_integration.yaml')
    assert _kept(name, rules)
    assert not _kept('omi_mcp_search_memories_outcomes_created', rules)
    inventory = json.loads((BACKEND / 'charts/monitoring/metric-inventory.prod.json').read_text())
    assert name in inventory['datasource_metrics']['gmp-cloud-run']['declared_metrics']
