"""SCA-6559: `_ramp_ceiling` lowers raw-live regional routing without a deploy and can never raise it."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import time

import pytest
from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.parser import text_string_to_metric_families

from config import rollout_cohorts as policy
from config.record_wal_storage import new_raw_live_route, new_record_wal_route
from database import raw_live_route_writes, rollout_cohorts as store
from scripts.rollout import ramp_set
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.rollout import runtime_percent as rp

NAME = 'canonical-regional-raw-live'
DOC = ('rollout_cohorts', '_ramp_ceiling')
ENV = 'AUDIO_CANONICAL_REGIONAL_RAW_LIVE_PERCENT'
UIDS = [f'synthetic-owner-{index}' for index in range(400)]


class World:
    """One Firestore, a controllable clock and any number of fresh serving processes."""

    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.db = StrictFirestore()
        self.now = [1000.0]
        self.reads = 0
        self.broken = False
        monkeypatch.setattr(rp.time, 'monotonic', lambda: self.now[0])
        monkeypatch.setattr(rp, '_background_submitter', lambda fn: fn())
        for resolver in ('_percent_resolver', '_legacy_sync_resolver', '_ceiling_resolver'):
            monkeypatch.setattr(policy, resolver, None)
        monkeypatch.setattr(rp.RAMP_CEILING, '_metrics', {})
        self.start_process()

    def _read(self):
        self.reads += 1
        if self.broken:
            raise OSError('unavailable')
        return store.read_ramp_ceiling(firestore_client=self.db)

    def start_process(self):
        self.monkeypatch.setattr(rp, '_ceiling_cache', rp._CeilingCache(self._read))
        policy.configure_runtime_percent(lambda name, default: default, lambda uid: 'on', rp.runtime_ceiling)

    def write(self, value, *, revision, **kwargs):
        return rp.write_ramp_ceiling(
            'prod',
            NAME,
            value,
            expected_revision=revision,
            actor='lead',
            reason='trip',
            firestore_client=self.db,
            **kwargs,
        )


@pytest.fixture
def world(monkeypatch):
    for key, value in {
        'OMI_ENV_STAGE': 'prod',
        'BUCKET_AUDIO_CANONICAL_REGIONAL': 'regional',
        'AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED': 'true',
        'AUDIO_CANONICAL_REGIONAL_WAL_PERCENT': '100',
        ENV: '100',
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    return World(monkeypatch)


def regional_uids():
    return {uid for uid in UIDS if new_raw_live_route(uid) == 'regional'}


def ceiling_doc(value=0, **overrides):
    document = {'schema_version': 1, 'revision': 7, 'envs': {'prod': {'ceilings': {NAME: value}}}}
    return {**document, **overrides}


def test_trip_routes_new_reservations_private_and_keeps_existing_ones(world, monkeypatch):
    monkeypatch.setattr(raw_live_route_writes, 'get_firestore_client', lambda: world.db)

    def reserve(path):
        choose = lambda: new_raw_live_route('synthetic-owner') or 'private'
        return raw_live_route_writes.reserve('synthetic-owner', 'conversation', path, choose)['bucket']

    assert reserve('raw-live/synthetic-owner/a') == 'regional'
    world.write(0, revision=0)
    world.now[0] += 60
    assert reserve('raw-live/synthetic-owner/b') == 'private'
    assert reserve('raw-live/synthetic-owner/a') == 'regional'
    # A redeploy with env still at 100 is a new process on the same document.
    world.start_process()
    assert reserve('raw-live/synthetic-owner/c') == 'private'
    assert new_record_wal_route('synthetic-owner') == 'regional'


def test_another_process_sees_the_write_within_sixty_seconds_even_after_idling(world):
    assert new_raw_live_route('synthetic-owner') == 'regional'
    # Written by another process: this cache is not invalidated.
    store.write_ramp_ceiling(
        'prod', NAME, 0, expected_revision=0, actor='lead', reason='trip', at='t', firestore_client=world.db
    )
    with ThreadPoolExecutor(max_workers=1) as executor:

        def slow(fn):
            return executor.submit(lambda: (time.sleep(0.05), fn()))

        world.monkeypatch.setattr(rp, '_background_submitter', slow)
        world.now[0] += 61
        # The idle process waits for the fresh read instead of routing on the value from before the trip.
        assert new_raw_live_route('synthetic-owner') is None


def test_cached_value_is_served_without_a_read_or_wait_inside_the_ttl(world):
    assert regional_uids() == set(UIDS)
    assert world.reads == 1
    queued = []
    world.monkeypatch.setattr(rp, '_background_submitter', queued.append)
    world.now[0] += 31
    assert new_raw_live_route('synthetic-owner') == 'regional'
    assert len(queued) == 1  # refresh scheduled, never run or awaited on this path


def test_cold_event_loop_never_waits_and_serves_private(world):
    world.monkeypatch.setattr(rp, '_background_submitter', lambda fn: None)

    async def route():
        started = time.perf_counter()
        return new_raw_live_route('synthetic-owner'), time.perf_counter() - started

    result, elapsed = asyncio.run(route())
    assert result is None and elapsed < 0.5


@pytest.mark.parametrize('percent', ['100', '25', '1'])
def test_ceiling_above_env_never_raises(world, monkeypatch, percent):
    monkeypatch.setenv(ENV, percent)
    baseline = regional_uids()
    world.db.rows[DOC] = ceiling_doc(100)
    world.start_process()
    assert regional_uids() == baseline
    if percent == '1':
        assert len(baseline) < 20


@pytest.mark.parametrize('value', [0, 1, 50, 100])
def test_no_ceiling_value_exceeds_env(world, monkeypatch, value):
    monkeypatch.setenv(ENV, '10')
    baseline = regional_uids()
    world.db.rows[DOC] = ceiling_doc(value)
    world.start_process()
    assert regional_uids() <= baseline


@pytest.mark.parametrize('key,value', [(ENV, '0'), (ENV, 'x'), ('AUDIO_CANONICAL_REGIONAL_RAW_LIVE_ENABLED', 'false')])
def test_document_is_not_read_unless_env_can_route_regional(world, monkeypatch, key, value):
    world.db.rows[DOC] = ceiling_doc(100)
    monkeypatch.setenv(key, value)
    assert regional_uids() == set()
    registry = CollectorRegistry()
    registry.register(rp.RuntimePercentCollector())
    generate_latest(registry)
    assert world.reads == 0


def test_absent_document_and_absent_entry_leave_env(world):
    assert regional_uids() == set(UIDS)
    world.db.rows[DOC] = {'schema_version': 1, 'revision': 1, 'envs': {'dev': {'ceilings': {NAME: 0}}}}
    world.start_process()
    assert regional_uids() == set(UIDS)


def test_read_error_before_first_success_is_private(world):
    world.broken = True
    assert regional_uids() == set()
    world.broken = False
    world.now[0] += 31
    assert new_raw_live_route('synthetic-owner') == 'regional'


@pytest.mark.parametrize('held', [None, 0])
def test_read_error_after_success_holds_the_last_value_for_five_minutes(world, held):
    if held is not None:
        world.db.rows[DOC] = ceiling_doc(held)
    before = regional_uids()
    world.broken = True
    world.db.rows.pop(DOC, None)
    for elapsed in (31, 200, 69):  # 300 s after the last successful read
        world.now[0] += elapsed
        assert regional_uids() == before == (set(UIDS) if held is None else set())


def test_read_errors_past_five_minutes_are_private_until_a_read_succeeds(world, monkeypatch):
    monkeypatch.setattr(rp, '_cache', rp._RampCache(lambda: None))
    world.db.rows[DOC] = ceiling_doc(100)
    assert gauge() == [(NAME, 100.0)]
    world.broken = True
    world.now[0] += 290  # the first error is late: the limit runs from the successful read
    assert regional_uids() == set(UIDS)
    world.now[0] += 11
    assert regional_uids() == set()
    assert gauge() == [(NAME, 0.0)]
    world.broken = False
    world.now[0] += 31
    assert regional_uids() == set(UIDS)
    assert gauge() == [(NAME, 100.0)]


def test_first_read_after_a_long_gap_failing_is_private(world):
    assert regional_uids() == set(UIDS)
    world.broken = True
    world.now[0] += 3600
    assert regional_uids() == set()


def test_ramp_percents_keep_the_last_value_past_the_ceiling_limit(world, monkeypatch):
    documents = [{'revision': 1, 'envs': {'prod': {**store.empty_ramp_env(), 'percents': {'batch-pipeline': 25.0}}}}]
    monkeypatch.setattr(rp, '_cache', rp._RampCache(lambda: documents.pop()))
    assert rp.runtime_percent('batch-pipeline', env_default=7.0) == 25.0
    world.now[0] += 3600  # every later read raises
    assert rp.runtime_percent('batch-pipeline', env_default=7.0) == 25.0
    assert rp.ramp_snapshot().source == 'lkg'


MALFORMED = [
    {},
    ceiling_doc(schema_version=2),
    ceiling_doc('0'),
    ceiling_doc(-1),
    ceiling_doc(101),
    ceiling_doc(True),
    ceiling_doc(revision='7'),
    {'schema_version': 1, 'revision': 1},
    ceiling_doc(envs={'production': {'ceilings': {}}}),
    ceiling_doc(envs={'prod': {'ceiling': {NAME: 0}}}),
    ceiling_doc(envs={'prod': {'ceilings': [NAME]}}),
]


@pytest.mark.parametrize('document', MALFORMED)
def test_malformed_or_unknown_document_is_a_read_error(world, document):
    world.db.rows[DOC] = document
    assert regional_uids() == set()  # never read: private
    world.db.rows[DOC] = ceiling_doc(100)
    world.now[0] += 31
    assert new_raw_live_route('synthetic-owner') == 'regional'
    world.db.rows[DOC] = document
    world.now[0] += 61
    assert regional_uids() == set(UIDS)  # holds the last good value


def test_unknown_ceiling_name_is_ignored_and_survives_a_rewrite(world):
    world.db.rows[DOC] = ceiling_doc(envs={'prod': {'ceilings': {'a-later-ramp': 0}}}, revision=1)
    assert regional_uids() == set(UIDS)
    world.write(0, revision=1)
    assert world.db.rows[DOC]['envs']['prod']['ceilings'] == {'a-later-ramp': 0.0, NAME: 0.0}


@pytest.mark.parametrize('value', [1, 50, 100, True, -1])
def test_writer_accepts_only_zero(world, value):
    with pytest.raises(store.RampDocumentError):
        world.write(value, revision=0)
    assert DOC not in world.db.rows


def test_concurrent_writers_one_wins_and_history_records_it(world):
    assert world.write(0, revision=0) == 1
    with pytest.raises(store.RampRevisionConflict):
        world.write(None, revision=0, release_go='Release GO SCA-2814 12-22 07:00Z')
    assert world.db.rows[DOC]['revision'] == 1
    history = world.db.rows[DOC + ('history', '0000000001')]
    assert history['actor'] == 'lead' and history['after']['ceilings'] == {NAME: 0.0}
    assert DOC + ('history', '0000000002') not in world.db.rows


@pytest.mark.parametrize('release_go', [None, '', 'ok'])
def test_clear_needs_a_release_go(world, release_go):
    world.write(0, revision=0)
    with pytest.raises(store.RampDocumentError):
        world.write(None, revision=1, release_go=release_go)
    assert regional_uids() == set()


def test_clear_with_release_go_restores_env_and_records_it(world):
    world.write(0, revision=0)
    assert world.write(None, revision=1, release_go='Release GO SCA-2814 12-22 07:00Z') == 2
    assert regional_uids() == set(UIDS)
    assert 'SCA-2814' in world.db.rows[DOC + ('history', '0000000002')]['reason']
    assert world.db.rows[DOC]['envs']['prod']['reason'] == 'trip'
    with pytest.raises(store.RampDocumentError):
        world.write(None, revision=2, release_go='Release GO SCA-2814 12-22 07:00Z')


def test_cli_lowers_without_reading_ramp_and_refuses_unsafe_requests(world, monkeypatch, capsys):
    monkeypatch.setattr(store, 'read_ramp', lambda **kwargs: pytest.fail('a ceiling operation must not read _ramp'))

    monkeypatch.setattr(
        store,
        'read_ramp_ceiling',
        lambda **kwargs: (store.normalize_ceiling_document(world.db.rows[DOC]) if DOC in world.db.rows else None),
    )

    def run(*args):
        return ramp_set.main(['--env', 'prod', *args], client_factory=lambda **kwargs: world.db)

    write = ['--ceiling', f'{NAME}=0', '--actor', 'lead', '--reason', 'trip', '--expected-revision', '0']
    assert run(*write) == 0 and DOC not in world.db.rows  # dry run
    monkeypatch.setenv('GCP_AGENT_TIER', 'ro-prod')
    assert run(*write, '--apply') == 2
    monkeypatch.setenv('GCP_AGENT_TIER', 'prod-operator')
    for bad in (f'{NAME}=1', f'{NAME}=100', 'canonical-regional-wal=0'):
        with pytest.raises(SystemExit):
            run('--ceiling', bad)
    assert run(*write, '--apply') == 0
    assert run(*write, '--apply') == 3
    clear = ['--clear-ceiling', NAME, '--actor', 'lead', '--reason', 'reconciled', '--expected-revision', '1']
    assert run(*clear, '--apply') == 2
    assert world.db.rows[DOC]['revision'] == 1
    capsys.readouterr()
    assert run('--show-ceiling') == 0
    assert f'"{NAME}": 0.0' in capsys.readouterr().out


def gauge():
    registry = CollectorRegistry()
    registry.register(rp.RuntimePercentCollector())
    exposition = generate_latest(registry).decode()
    return [
        (sample.labels['name'], sample.value)
        for family in text_string_to_metric_families(exposition)
        for sample in family.samples
        if sample.name == 'omi_ramp_ceiling'
    ]


def test_gauge_reports_no_ceiling_then_zero_on_an_idle_process(world, monkeypatch):
    monkeypatch.setattr(rp, '_cache', rp._RampCache(lambda: None))
    assert gauge() == [(NAME, 100.0)]
    store.write_ramp_ceiling(
        'prod', NAME, 0, expected_revision=0, actor='lead', reason='trip', at='t', firestore_client=world.db
    )
    world.now[0] += 31
    assert gauge() == [(NAME, 0.0)]


def test_wal_routing_never_reads_the_ceiling(world):
    world.broken = True
    world.db.rows[DOC] = ceiling_doc(envs={'prod': {'ceilings': {'canonical-regional-wal': 0, NAME: 0}}})
    assert all(new_record_wal_route(uid) == 'regional' for uid in UIDS)
    assert world.reads == 0


def test_gauge_on_an_idle_process_does_not_report_the_value_from_before_a_trip(world, monkeypatch):
    monkeypatch.setattr(rp, '_cache', rp._RampCache(lambda: None))
    assert new_raw_live_route('synthetic-owner') == 'regional'
    store.write_ramp_ceiling(
        'prod', NAME, 0, expected_revision=0, actor='lead', reason='trip', at='t', firestore_client=world.db
    )
    with ThreadPoolExecutor(max_workers=1) as executor:
        world.monkeypatch.setattr(
            rp, '_background_submitter', lambda fn: executor.submit(lambda: (time.sleep(0.05), fn()))
        )
        world.now[0] += 61
        assert gauge() == [(NAME, 0.0)]


def test_stale_value_with_a_queued_refresh_is_private_and_not_reported(world, monkeypatch):
    monkeypatch.setattr(rp, '_cache', rp._RampCache(lambda: None))
    monkeypatch.setattr(rp, 'COLD_READ_WAIT_SECONDS', 0.01)
    assert new_raw_live_route('synthetic-owner') == 'regional'
    queued = []
    monkeypatch.setattr(rp, '_background_submitter', queued.append)
    world.now[0] += 61
    assert new_raw_live_route('synthetic-owner') is None
    assert gauge() == []
    for refresh in queued:  # the ceiling's read and the gauge scrape's `_ramp` read
        refresh()
    assert new_raw_live_route('synthetic-owner') == 'regional'


def test_queued_refresh_after_a_read_error_still_holds_the_last_value(world, monkeypatch):
    monkeypatch.setattr(rp, 'COLD_READ_WAIT_SECONDS', 0.01)
    assert new_raw_live_route('synthetic-owner') == 'regional'
    world.broken = True
    world.now[0] += 31
    assert new_raw_live_route('synthetic-owner') == 'regional'
    monkeypatch.setattr(rp, '_background_submitter', lambda fn: None)
    world.now[0] += 61
    assert new_raw_live_route('synthetic-owner') == 'regional'
