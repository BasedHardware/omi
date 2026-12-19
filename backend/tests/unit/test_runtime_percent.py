"""Contract (f): `_ramp` runtime percents, LKG fail-safe, CAS writes and behaviour-neutral wiring."""

import asyncio
import contextvars
import math
from pathlib import Path

import pytest

from config import batch_live_preview, summary_guarantee
from config import rollout_cohorts as policy
from config.policy import resolve_batch_policy
from database import rollout_cohorts as store
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.rollout import runtime_percent as rp


def ramp_doc(revision=3, env='prod', **entry):
    base = {'percents': {'batch-pipeline': 10.0, 'first-summary': 10.0}, 'legacy_sync': 'on', 'locked_by': None}
    base.update(entry)
    return {'schema_version': 1, 'revision': revision, 'envs': {env: base}}


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rp.time, 'monotonic', lambda: now[0])
    return now


@pytest.fixture
def reader(monkeypatch, clock):
    """A synchronous cache over a scripted reader; each call pops the next outcome (dict/None/Exception)."""
    outcomes = []
    calls = []

    def read():
        calls.append(1)
        value = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
        if isinstance(value, Exception):
            raise value
        return None if value is None else store.normalize_ramp_document(value)

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    monkeypatch.setattr(rp, '_background_submitter', lambda fn: fn())
    monkeypatch.setattr(rp, '_cache', rp._RampCache(read))
    return outcomes, calls


def test_valid_uid_rejects_reserved_ramp_ids():
    assert not policy.valid_uid('_ramp')
    assert not policy.valid_uid('_ramp_staging')
    assert policy.valid_uid('ramp_user')
    assert policy.valid_uid('synthetic-owner')


def test_unbound_seam_returns_env_values(monkeypatch):
    monkeypatch.setattr(policy, '_percent_resolver', None)
    monkeypatch.setattr(policy, '_legacy_sync_resolver', None)
    assert policy.runtime_percent('batch-pipeline', env_default=7.0) == 7.0
    assert policy.legacy_sync_mode() == 'on'


def test_no_document_is_behaviour_neutral(reader):
    outcomes, calls = reader
    outcomes.append(None)
    assert rp.runtime_percent('batch-pipeline', env_default=5.0) == 5.0
    assert rp.legacy_sync_mode() == 'on'
    assert rp.ramp_snapshot().source == 'env_default'
    assert len(calls) == 1


def test_document_values_cached_for_thirty_seconds(reader, clock):
    outcomes, calls = reader
    outcomes.append(ramp_doc())
    for _ in range(100):
        assert rp.runtime_percent('batch-pipeline', env_default=5.0) == 10.0
    assert len(calls) == 1
    clock[0] += 29.9
    rp.runtime_percent('batch-pipeline', env_default=5.0)
    assert len(calls) == 1
    clock[0] += 0.2
    rp.runtime_percent('batch-pipeline', env_default=5.0)
    assert len(calls) == 2
    assert rp.ramp_snapshot().source == 'firestore'


def test_missing_name_uses_env_default(reader):
    outcomes, _ = reader
    outcomes.append(ramp_doc(percents={'batch-pipeline': 25.0}))
    assert rp.runtime_percent('first-summary', env_default=5.0) == 5.0
    assert rp.runtime_percent('unknown-name', env_default=3.0) == 3.0


def test_error_serves_last_known_good_indefinitely(reader, clock):
    outcomes, calls = reader
    outcomes.extend([ramp_doc(), RuntimeError('private path rollout_cohorts/_ramp')])
    assert rp.runtime_percent('batch-pipeline', env_default=0.0) == 10.0
    for _ in range(20):
        clock[0] += 31
        assert rp.runtime_percent('batch-pipeline', env_default=50.0) == 10.0
    snap = rp.ramp_snapshot()
    assert snap.source == 'lkg'
    assert snap.error_seconds >= 300
    assert (
        rp.RUNTIME_PERCENT_SOURCE.labels(
            source='lkg', revision=rp.runtime_revision(), revision_name=rp.os.getenv('K_REVISION', '')
        )._value.get()
        == 1
    )


def test_malformed_document_is_an_error_not_a_value(reader, clock):
    outcomes, _ = reader
    outcomes.extend([ramp_doc(), ramp_doc(percents={'batch-pipeline': 150.0})])
    assert rp.runtime_percent('batch-pipeline', env_default=0.0) == 10.0
    clock[0] += 31
    assert rp.runtime_percent('batch-pipeline', env_default=0.0) == 10.0
    assert rp.ramp_snapshot().source == 'lkg'


@pytest.mark.parametrize('bad', [float('nan'), float('inf'), -1.0, 100.01, True, '5'])
def test_out_of_range_or_non_numeric_rejected(bad):
    with pytest.raises(store.RampDocumentError):
        store.normalize_ramp_document(ramp_doc(percents={'batch-pipeline': bad}))


def test_cold_start_error_returns_env_default(reader, caplog):
    outcomes, _ = reader
    outcomes.append(RuntimeError('rollout_cohorts/_ramp secret'))
    assert rp.runtime_percent('batch-pipeline', env_default=5.0) == 5.0
    assert rp.legacy_sync_mode() == 'on'
    assert rp.ramp_snapshot().source == 'env_default'
    assert 'secret' not in caplog.text


def test_nesting_clamped_at_read_time(reader):
    outcomes, _ = reader
    doc = ramp_doc(percents={'batch-pipeline': 10.0, 'batch-live-stt-retire': 25.0})
    outcomes.append(doc)
    assert rp.runtime_percent('batch-live-stt-retire', env_default=0.0) == 10.0


def test_legacy_sync_mode_and_staging_identity(reader, monkeypatch):
    outcomes, _ = reader
    monkeypatch.setenv('OMI_DEPLOYMENT', 'staging')
    outcomes.append(
        ramp_doc(env='staging', legacy_sync='draining', percents={'legacy-sync': 100, 'batch-pipeline': 100})
    )
    assert rp.legacy_sync_mode() == 'draining'
    assert rp.ramp_snapshot().env == 'staging'


@pytest.mark.parametrize('mode', ['draining', 'dark'])
@pytest.mark.parametrize('percent', range(101))
def test_legacy_retirement_uses_the_deployed_batch_bucket(reader, monkeypatch, mode, percent):
    outcomes, _ = reader
    outcomes.append(ramp_doc(legacy_sync=mode, percents={'legacy-sync': percent, 'batch-pipeline': 100}))
    for bucket in range(100):
        monkeypatch.setattr(rp, 'cohort_bucket', lambda uid, salt, bucket=bucket: bucket)
        expected = mode if bucket < percent else 'on'
        assert rp.legacy_sync_mode('synthetic-owner') == expected
    assert rp.legacy_sync_mode() == (mode if percent == 100 else 'on')


@pytest.mark.parametrize('mode', ['draining', 'dark'])
def test_missing_retirement_scope_and_invalid_owner_keep_legacy_on(reader, mode):
    outcomes, _ = reader
    outcomes.append(ramp_doc(legacy_sync=mode))
    assert rp.legacy_sync_mode('synthetic-owner') == 'on'
    outcomes[0] = ramp_doc(legacy_sync=mode, percents={'legacy-sync': 100, 'batch-pipeline': 100})
    rp._cache.invalidate()
    assert rp.legacy_sync_mode('') == 'on'
    assert rp.legacy_sync_mode('_ramp') == 'on'


def test_one_mode_write_rolls_every_bucket_back_without_changing_percent(reader, clock, monkeypatch):
    outcomes, _ = reader
    outcomes.extend(
        [
            ramp_doc(legacy_sync='dark', percents={'legacy-sync': 100, 'batch-pipeline': 100}),
            ramp_doc(revision=4, legacy_sync='on', percents={'legacy-sync': 100, 'batch-pipeline': 100}),
        ]
    )
    assert rp.legacy_sync_mode('synthetic-owner') == 'dark'
    clock[0] += 31
    for bucket in range(100):
        monkeypatch.setattr(rp, 'cohort_bucket', lambda uid, salt, bucket=bucket: bucket)
        assert rp.legacy_sync_mode('synthetic-owner') == 'on'


def test_legacy_retirement_read_error_keeps_a_dark_lkg(reader, clock, monkeypatch):
    # SCA-2965: serving 'on' on a read error re-created legacy jobs after legacy went dark.
    outcomes, _ = reader
    monkeypatch.setattr(rp, 'cohort_bucket', lambda uid, salt: 0)
    outcomes.extend(
        [
            ramp_doc(legacy_sync='dark', percents={'legacy-sync': 100, 'batch-pipeline': 25}),
            RuntimeError('synthetic read failure'),
        ]
    )
    assert rp.legacy_sync_mode('synthetic-owner') == 'dark'
    clock[0] += 31
    assert rp.legacy_sync_mode('synthetic-owner') == 'dark'
    assert rp.legacy_sync_mode() == 'on'  # ownerless needs legacy-sync AND batch at 100
    assert rp.ramp_snapshot().source == 'lkg'
    assert rp.runtime_percent('batch-pipeline', env_default=100) == 25


def test_legacy_retirement_read_error_keeps_an_on_lkg(reader, clock):
    # The kill switch: an explicit 'on' survives a read error too.
    outcomes, _ = reader
    outcomes.extend(
        [
            ramp_doc(legacy_sync='on', percents={'legacy-sync': 100, 'batch-pipeline': 100}),
            RuntimeError('synthetic read failure'),
        ]
    )
    assert rp.legacy_sync_mode('synthetic-owner') == 'on'
    clock[0] += 31
    assert rp.legacy_sync_mode('synthetic-owner') == 'on'
    assert rp.ramp_snapshot().source == 'lkg'


@pytest.mark.parametrize('batch_percent,legacy_percent', [(0, 0), (5, 5), (25, 25), (50, 25), (100, 50), (25, 50)])
def test_legacy_retirement_nests_inside_real_batch_policy(reader, monkeypatch, batch_percent, legacy_percent):
    outcomes, _ = reader
    outcomes.append(
        ramp_doc(legacy_sync='dark', percents={'batch-pipeline': batch_percent, 'legacy-sync': legacy_percent})
    )
    for uid in ('synthetic-owner', 'test-uid', 'synthetic-user'):
        batch = resolve_batch_policy(
            uid,
            flags={
                'BATCH_PIPELINE_ENABLED': 'true',
                'BATCH_PIPELINE_PERCENT': str(batch_percent),
            },
        )
        retired = rp.legacy_sync_mode(uid) == 'dark'
        expected = batch.batch_enabled and rp.cohort_bucket(uid, rp.COHORT_SALTS['batch-pipeline']) < min(
            batch_percent, legacy_percent
        )
        assert retired == expected
        assert not retired or batch.batch_enabled


def test_batch_percent_rollback_clamps_retirement_without_a_second_write():
    before = store.empty_ramp_env()
    before['percents'] = {'batch-pipeline': 50, 'legacy-sync': 25}
    before['legacy_sync'] = 'dark'
    after = store.apply_ramp_change(before, {'percents': {'batch-pipeline': 0}})
    assert rp.clamp_nesting(after['percents'])['legacy-sync'] == 0
    with pytest.raises(store.RampDocumentError, match='legacy-sync exceeds'):
        store.apply_ramp_change(before, {'percents': {'legacy-sync': 51}})


def test_unknown_deployment_identity_fails_safe(reader, monkeypatch):
    outcomes, _ = reader
    monkeypatch.setenv('OMI_DEPLOYMENT', 'canary')
    outcomes.append(ramp_doc())
    assert rp.runtime_percent('batch-pipeline', env_default=5.0) == 5.0


def test_event_loop_cold_path_never_blocks(monkeypatch, clock):
    submitted = []
    monkeypatch.setattr(rp, '_background_submitter', submitted.append)
    monkeypatch.setattr(rp, '_cache', rp._RampCache(lambda: store.normalize_ramp_document(ramp_doc())))
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')

    async def call():
        return rp.runtime_percent('batch-pipeline', env_default=5.0)

    assert asyncio.run(call()) == 0.0  # pending remote state cannot admit via a stale env fallback
    assert rp.ramp_snapshot().source == 'pending'
    assert len(submitted) == 1
    submitted[0]()
    assert rp.runtime_percent('batch-pipeline', env_default=5.0) == 10.0


def test_bound_config_modules_read_runtime_percent(monkeypatch):
    monkeypatch.setattr(policy, '_percent_resolver', lambda name, default: {'first-summary': 100.0}.get(name, default))
    assert summary_guarantee.first_summary_pending({'uid': 'synthetic-owner'})
    monkeypatch.setattr(policy, '_percent_resolver', lambda name, default: default)
    assert summary_guarantee.first_summary_pending({'uid': 'synthetic-owner'})
    # After E1 the batch and retire percents come from the policy resolver, which reads _ramp
    # through the same seam (production only; explicit replay flags never read it).
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '10')
    monkeypatch.setenv('BATCH_LIVE_STT_RETIRE_PERCENT', '7')
    assert batch_live_preview.rollout_percent() == 7.0  # env default (no _ramp value)
    ramped = {'batch-pipeline': 50.0, 'batch-live-stt-retire': 25.0}
    monkeypatch.setattr(policy, '_percent_resolver', lambda name, default: ramped.get(name, default))
    assert batch_live_preview.rollout_percent() == 25.0
    assert resolve_batch_policy('synthetic-owner').batch_percent == 50.0
    ramped['batch-live-stt-retire'] = 80.0  # clamped to batch percent
    assert batch_live_preview.rollout_percent() == 50.0
    replay = resolve_batch_policy(
        'synthetic-owner', flags={'BATCH_PIPELINE_ENABLED': 'true', 'BATCH_PIPELINE_PERCENT': '10'}
    )
    assert replay.batch_percent == 10.0  # hermetic flags never read _ramp


def test_batch_policy_ramp_source_cases(monkeypatch):
    """Lead ruling 10-19 (E1 sync): (a) a _ramp value wins and is recorded in the snapshot, (b) with no
    _ramp value the env wins, (c) explicit flags (hermetic replay) never read _ramp."""
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '10')
    monkeypatch.setenv('BATCH_LIVE_STT_RETIRE_PERCENT', '7')
    calls: list[str] = []

    def resolver(values):
        def read(name, default):
            calls.append(name)
            return values.get(name, default)

        return read

    # (a) flags=None with a _ramp document: the document wins and lands in the snapshot.
    monkeypatch.setattr(policy, '_percent_resolver', resolver({'batch-pipeline': 50.0, 'batch-live-stt-retire': 25.0}))
    snapshot = resolve_batch_policy('synthetic-owner')
    assert (snapshot.batch_percent, snapshot.retire_percent) == (50.0, 25.0)
    assert {'batch-pipeline', 'batch-live-stt-retire'} <= set(calls)
    # (b) flags=None with no _ramp value: the env values win, exactly as before E1.
    calls.clear()
    monkeypatch.setattr(policy, '_percent_resolver', resolver({}))
    snapshot = resolve_batch_policy('synthetic-owner')
    assert (snapshot.batch_percent, snapshot.retire_percent) == (10.0, 7.0)
    # (c) explicit flags: _ramp is never read, even when a document would say otherwise.
    calls.clear()
    monkeypatch.setattr(policy, '_percent_resolver', resolver({'batch-pipeline': 90.0, 'batch-live-stt-retire': 90.0}))
    replay = resolve_batch_policy(
        'synthetic-owner',
        flags={'BATCH_PIPELINE_ENABLED': 'true', 'BATCH_PIPELINE_PERCENT': '10', 'BATCH_LIVE_STT_RETIRE_PERCENT': '7'},
    )
    assert (replay.batch_percent, replay.retire_percent) == (10.0, 7.0)
    assert calls == []


def test_batch_policy_runtime_retire_clamped_after_runtime_batch(monkeypatch):
    """Sol 10-19: the nested-retire clamp runs after both runtime reads (retire <= ramped batch)."""
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '10')
    monkeypatch.setenv('BATCH_LIVE_STT_RETIRE_PERCENT', '0')
    ramped = {'batch-pipeline': 5.0, 'batch-live-stt-retire': 50.0}
    monkeypatch.setattr(policy, '_percent_resolver', lambda name, default: ramped.get(name, default))
    snapshot = resolve_batch_policy('synthetic-owner')
    assert (snapshot.batch_percent, snapshot.retire_percent) == (5.0, 5.0)


def test_batch_policy_id_is_source_blind(monkeypatch):
    """Sol 10-19: policy_id hashes resolved values only; env 5 and _ramp 5 yield the same policy_id."""
    monkeypatch.setenv('BATCH_PIPELINE_ENABLED', 'true')
    monkeypatch.setenv('BATCH_LIVE_STT_RETIRE_PERCENT', '0')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '5')
    monkeypatch.setattr(policy, '_percent_resolver', lambda name, default: default)
    from_env = resolve_batch_policy('synthetic-owner')
    monkeypatch.setenv('BATCH_PIPELINE_PERCENT', '0')
    monkeypatch.setattr(policy, '_percent_resolver', lambda name, default: {'batch-pipeline': 5.0}.get(name, default))
    from_ramp = resolve_batch_policy('synthetic-owner')
    assert from_env.batch_percent == from_ramp.batch_percent == 5.0
    assert from_env.policy_id == from_ramp.policy_id


def test_write_is_cas_with_history_row():
    db = StrictFirestore()
    revision = rp.write_ramp(
        'prod',
        {'percents': {'batch-pipeline': 5.0, 'first-summary': 5.0}},
        expected_revision=0,
        actor='lead',
        reason='seed',
        firestore_client=db,
    )
    assert revision == 1
    doc = store.normalize_ramp_document(db.rows[('rollout_cohorts', '_ramp')])
    assert doc['envs']['prod']['percents'] == {'batch-pipeline': 5.0, 'first-summary': 5.0}
    assert doc['envs']['prod']['updated_by'] == 'lead'
    history = db.rows[('rollout_cohorts', '_ramp', 'history', '0000000001')]
    assert history['before']['percents'] == {} and history['after']['percents']['batch-pipeline'] == 5.0
    assert history['actor'] == 'lead' and history['env'] == 'prod'
    with pytest.raises(store.RampRevisionConflict):
        rp.write_ramp(
            'prod', {'legacy_sync': 'draining'}, expected_revision=0, actor='lead', reason='x', firestore_client=db
        )


@pytest.mark.parametrize(
    'change',
    [
        {'percents': {'batch-live-stt-retire': 10.0}},  # nesting: retire > batch-pipeline
        {'percents': {'batch-pipeline': 101.0}},
        {'percents': {'other': 1.0}},
        {'legacy_sync': 'off'},
        {'allowlist': ['x']},
    ],
)
def test_writer_refuses_invalid_changes(change):
    db = StrictFirestore()
    rp.write_ramp(
        'prod',
        {'percents': {'batch-pipeline': 5.0}},
        expected_revision=0,
        actor='lead',
        reason='seed',
        firestore_client=db,
    )
    with pytest.raises(store.RampDocumentError):
        rp.write_ramp('prod', change, expected_revision=1, actor='lead', reason='bad', firestore_client=db)
    assert ('rollout_cohorts', '_ramp', 'history', '0000000002') not in db.rows


def test_composition_root_binds_runtime_percent():
    text = (Path(__file__).parents[2] / 'utils/rollout_cohorts.py').read_text()
    assert 'configure_runtime_percent()' in text


def test_shared_read_never_inherits_request_context():
    request_uid = contextvars.ContextVar('request_uid', default=None)
    request_uid.set('synthetic-owner')
    seen = []
    rp._submit_read(lambda: seen.append(request_uid.get())).result(timeout=5)
    assert seen == [None]


def test_external_batch_keeps_other_last_known_good_but_refuses_stale_grants(monkeypatch):
    from dataclasses import replace

    snapshot = rp.RampSnapshot(
        revision=2,
        percents={store.GO_BATCH_BUCKET_PERCENT: 10, 'batch-pipeline': 100},
        legacy_sync='dark',
        locked_by=None,
        source='firestore',
    )
    monkeypatch.setattr(rp, 'ramp_snapshot', lambda: snapshot)
    assert rp.runtime_percent(store.GO_BATCH_BUCKET_PERCENT, env_default=-1) == 10
    snapshot = replace(snapshot, source='lkg')
    assert rp.runtime_percent(store.GO_BATCH_BUCKET_PERCENT, env_default=-1) == -1
    assert rp.runtime_percent('batch-pipeline', env_default=0) == 100


GO = store.GO_BATCH_BUCKET_PERCENT


def bind_go_batch(monkeypatch):
    from config import go_batch

    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(
        policy, '_percent_resolver', lambda name, default: rp.runtime_percent(name, env_default=default)
    )
    return go_batch


def test_external_batch_grant_ends_at_expiry_of_the_firestore_read(monkeypatch, clock):
    """SCA-9064: a firestore value past its TTL grants nothing and observes no rollback."""
    from dataclasses import replace

    go_batch = bind_go_batch(monkeypatch)
    for percent, granted, rollback in ((100.0, True, False), (0.0, False, True)):
        snapshot = rp.RampSnapshot(
            revision=2, percents={GO: percent}, legacy_sync='dark', locked_by=None, source='firestore'
        )
        monkeypatch.setattr(rp, 'ramp_snapshot', lambda: snapshot)
        snapshot = replace(snapshot, expires=clock[0] + 1e-6)
        assert rp.runtime_percent(GO, env_default=-1) == percent
        assert go_batch.external_session_cohort_contains('synthetic-owner') is granted
        assert go_batch.external_batch_rollback_active() is rollback
        for expires in (clock[0], clock[0] - 30.0):
            snapshot = replace(snapshot, expires=expires)
            assert rp.runtime_percent(GO, env_default=-1) == -1
            assert go_batch.external_session_cohort_contains('synthetic-owner') is False
            assert go_batch.external_batch_rollback_active() is False


def test_refresh_in_flight_past_expiry_serves_env_default_for_external_batch(monkeypatch, clock):
    """The only firestore snapshot past expiry is one whose next read has not finished."""
    go_batch = bind_go_batch(monkeypatch)
    submitted = []
    monkeypatch.setattr(rp, '_background_submitter', submitted.append)
    monkeypatch.setattr(
        rp, '_cache', rp._RampCache(lambda: store.normalize_ramp_document(ramp_doc(percents={GO: 100.0})))
    )
    rp.runtime_percent(GO, env_default=-1)
    submitted.pop()()  # the first read completes at t=1000
    assert rp.runtime_percent(GO, env_default=-1) == 100.0
    clock[0] += rp.TTL_SECONDS - 1e-3
    assert go_batch.external_session_cohort_contains('synthetic-owner') is True
    assert not submitted  # still fresh: no read scheduled
    clock[0] += 1e-3
    assert go_batch.external_session_cohort_contains('synthetic-owner') is False
    assert len(submitted) == 1  # the refresh is scheduled and still in flight
    assert rp.ramp_snapshot().source == 'firestore'
    clock[0] += 600.0  # a refresh that never finishes never re-grants
    assert rp.runtime_percent(GO, env_default=-1) == -1
    assert go_batch.external_session_cohort_contains('synthetic-owner') is False
    assert go_batch.external_batch_rollback_active() is False
    submitted.pop()()
    assert rp.runtime_percent(GO, env_default=-1) == 100.0


def held_reader(monkeypatch, read):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    submitted = []
    monkeypatch.setattr(rp, '_background_submitter', submitted.append)
    monkeypatch.setattr(rp, '_cache', rp._RampCache(read))
    return submitted


def test_idle_scrape_reports_last_go_control_without_extending_admission(monkeypatch, clock):
    submitted = held_reader(monkeypatch, lambda: store.normalize_ramp_document(ramp_doc(percents={GO: 1.0})))
    monkeypatch.setenv('K_REVISION', 'idle-scrape')
    rp._cache.start_refresh()
    submitted.pop()()
    assert rp.runtime_percent(GO, env_default=0) == 1.0

    clock[0] += 60
    samples = [sample for metric in rp.RuntimePercentCollector().collect() for sample in metric.samples]
    assert [s.value for s in samples if s.labels.get('name') == GO and s.labels['revision_name'] == 'idle-scrape'] == [
        1.0
    ]
    assert len(submitted) == 1
    assert rp.runtime_percent(GO, env_default=0) == 0
    submitted.pop()()
    assert rp.runtime_percent(GO, env_default=0) == 1.0


def test_a_positive_read_held_across_the_zero_write_never_outlives_its_start(monkeypatch, clock):
    """SCA-9064 F1: the read saw 100 before the zero write, then stalled past its 30 s life."""
    go_batch = bind_go_batch(monkeypatch)
    control = [100.0]

    def read():
        seen = control[0]
        if seen:
            control[0] = 0.0  # the operator writes zero while this read is held
            clock[0] += rp.TTL_SECONDS + 1  # released after its original lifetime
        return store.normalize_ramp_document(ramp_doc(percents={GO: seen}))

    submitted = held_reader(monkeypatch, read)
    rp.runtime_percent(GO, env_default=-1)
    started = clock[0]
    submitted.pop()()
    assert rp._cache.expires == started + rp.TTL_SECONDS < clock[0]
    assert rp.runtime_percent(GO, env_default=-1) == -1
    assert go_batch.external_session_cohort_contains('synthetic-owner') is False
    assert go_batch.external_batch_rollback_active() is False
    submitted.pop()()  # the next read sees the zero
    assert go_batch.external_batch_rollback_active() is True


def test_a_slow_read_is_usable_only_until_30_s_after_it_started(monkeypatch, clock):
    def read():
        clock[0] += 10.0
        return store.normalize_ramp_document(ramp_doc(percents={GO: 100.0}))

    submitted = held_reader(monkeypatch, read)
    rp.runtime_percent(GO, env_default=-1)
    started = clock[0]
    submitted.pop()()
    clock[0] = started + rp.TTL_SECONDS - 1e-3
    assert rp.runtime_percent(GO, env_default=-1) == 100.0
    clock[0] = started + rp.TTL_SECONDS
    assert rp.runtime_percent(GO, env_default=-1) == -1


def test_error_and_unscheduled_refreshes_stamp_expiry_from_their_start(monkeypatch, clock):
    def read():
        clock[0] += 5.0
        raise TimeoutError('read timed out')

    submitted = held_reader(monkeypatch, read)
    rp.runtime_percent(GO, env_default=-1)
    started = clock[0]
    submitted.pop()()
    assert rp._cache.expires == started + rp.TTL_SECONDS
    assert rp.runtime_percent(GO, env_default=-1) == -1

    def refuse(fn):
        raise RuntimeError('executor shut down')

    monkeypatch.setattr(rp, '_background_submitter', refuse)
    clock[0] = rp._cache.expires
    attempted = clock[0]
    assert rp.runtime_percent(GO, env_default=-1) == -1
    assert rp._cache.expires == attempted + rp.TTL_SECONDS
