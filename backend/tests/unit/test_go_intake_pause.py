"""The Go intake pause (rollout_cohorts/go-batch-intake) and the one-way percent (SCA-10339)."""

import asyncio
from unittest.mock import MagicMock

import pytest

from config import go_batch
from config import rollout_cohorts as policy
from database import batch_engine_pin
from database import rollout_cohorts as store
from database.batch_engine_pin import EnginePin
from utils.batch_pipeline import go_session_intake
from utils.rollout import runtime_percent as rp

GO = store.GO_BATCH_BUCKET_PERCENT
OWNER = 'external-owner'


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rp.time, 'monotonic', lambda: now[0])
    return now


def serving(monkeypatch, clock, *, percent, intake):
    """Real runtime caches over scripted Firestore reads. ``intake`` is the go-batch-intake document."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.delenv('OMI_DEPLOYMENT', raising=False)
    monkeypatch.setattr(rp, '_background_submitter', lambda fn: fn())
    ramp = {'schema_version': 1, 'revision': 9, 'envs': {'prod': {'percents': {GO: percent}, 'legacy_sync': 'dark'}}}
    monkeypatch.setattr(rp, '_cache', rp._RampCache(lambda: store.normalize_ramp_document(ramp)))
    reads = {'intake': intake}

    def read_intake():
        if isinstance(reads['intake'], Exception):
            raise reads['intake']
        return reads['intake']

    monkeypatch.setattr(rp, '_go_intake', rp._GoIntakeCache(read_intake, clock=lambda: clock[0]))
    monkeypatch.setattr(
        policy, '_percent_resolver', lambda name, default: rp.runtime_percent(name, env_default=default)
    )
    monkeypatch.setattr(policy, '_go_intake_resolver', rp.go_intake_open)
    return reads


OPEN = {'schema_version': 1, 'environment': 'prod', 'open': True}


def test_production_values_keep_go_closed_for_enrolled_and_new_owners(monkeypatch, clock):
    """Percent 0 and no go-batch-intake document, as production is now."""
    serving(monkeypatch, clock, percent=0.0, intake=None)
    point_read = MagicMock(return_value=EnginePin('go', 4))
    monkeypatch.setattr(go_session_intake, 'owner_pin', point_read)
    assert go_batch.external_intake_open() is False
    for established in (False, True):
        assert go_batch.external_session_cohort_contains(OWNER, established=established) is False
        assert go_batch.session_cohort_contains(OWNER, established=established) is False
    # No pin read and no custody move: the Python owner fence refuses a Go owner with a 503.
    assert asyncio.run(go_session_intake.admission_pin(OWNER)) == EnginePin()
    point_read.assert_not_called()
    # Nothing in serving can park an owner.
    assert not hasattr(go_session_intake, 'park_external_go_owner')


def test_percent_never_applies_to_an_established_owner_once_intake_is_open(monkeypatch, clock):
    serving(monkeypatch, clock, percent=0.0, intake=OPEN)
    assert go_batch.external_intake_open() is True
    assert go_batch.external_bucket_contains(OWNER) is False
    assert go_batch.external_session_cohort_contains(OWNER) is False  # a first move needs the bucket
    assert go_batch.external_session_cohort_contains(OWNER, established=True) is True
    monkeypatch.setattr(go_session_intake, 'owner_pin', MagicMock(return_value=EnginePin('go', 4)))
    assert asyncio.run(go_session_intake.admission_pin(OWNER)) == EnginePin('go', 4)


def test_pause_stops_enrollment_and_established_admission_but_not_the_bucket_denial(monkeypatch, clock):
    serving(monkeypatch, clock, percent=100.0, intake={**OPEN, 'open': False})
    assert go_batch.external_bucket_contains(OWNER) is True
    assert go_batch.session_bucket_contains(OWNER) is True  # pendant journals keep denying a bucket owner
    assert go_batch.external_session_cohort_contains(OWNER) is False
    assert go_batch.external_session_cohort_contains(OWNER, established=True) is False
    with pytest.raises(go_session_intake.GoCohortRefused):
        batch_engine_pin._require_session_route(OWNER)


@pytest.mark.parametrize(
    'doc',
    [
        None,
        {},
        {'schema_version': 1, 'environment': 'prod', 'open': 'true'},
        {'schema_version': 1, 'environment': 'prod', 'open': 1},
        {'schema_version': True, 'environment': 'prod', 'open': True},
        {'schema_version': 2, 'environment': 'prod', 'open': True},
        {'schema_version': 1, 'environment': 'dev', 'open': True},
        {'environment': 'prod', 'open': True},
        [],
    ],
)
def test_only_an_exact_prod_document_opens(monkeypatch, clock, doc):
    serving(monkeypatch, clock, percent=100.0, intake=doc)
    assert store.go_batch_intake_open(doc) is False
    assert go_batch.external_intake_open() is False


def test_read_failure_serves_the_last_value_for_two_minutes_then_pauses(monkeypatch, clock):
    reads = serving(monkeypatch, clock, percent=100.0, intake=OPEN)
    assert go_batch.external_intake_open() is True
    reads['intake'] = RuntimeError('firestore down')
    clock[0] += rp.TTL_SECONDS + 1
    assert go_batch.external_intake_open() is True
    clock[0] += rp.GO_INTAKE_FAIL_CLOSED_SECONDS
    assert go_batch.external_intake_open() is False
    reads['intake'] = OPEN
    clock[0] += rp.TTL_SECONDS + 1
    assert go_batch.external_intake_open() is True


def test_an_operator_pause_takes_effect_within_one_ttl(monkeypatch, clock):
    reads = serving(monkeypatch, clock, percent=100.0, intake=OPEN)
    assert go_batch.external_intake_open() is True
    reads['intake'] = {**OPEN, 'open': False}
    clock[0] += rp.TTL_SECONDS + 1
    assert go_batch.external_intake_open() is False


def test_cold_start_before_the_first_read_is_paused(monkeypatch, clock):
    serving(monkeypatch, clock, percent=100.0, intake=OPEN)
    monkeypatch.setattr(rp, '_background_submitter', lambda fn: None)  # the read never completes
    monkeypatch.setattr(rp, '_go_intake', rp._GoIntakeCache(lambda: OPEN, clock=lambda: clock[0]))
    monkeypatch.setattr(rp, 'COLD_READ_WAIT_SECONDS', 0.01)
    assert go_batch.external_intake_open() is False


def test_unbound_process_and_other_stages_stay_paused(monkeypatch):
    monkeypatch.setattr(policy, '_go_intake_resolver', None)
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    assert go_batch.external_intake_open() is False
    monkeypatch.setattr(policy, '_go_intake_resolver', lambda: True)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    assert go_batch.external_intake_open() is False


def test_the_ramp_document_gains_no_name(monkeypatch):
    """An unknown name inside `_ramp` makes every older reader reject the whole document."""
    assert 'go-batch-intake' not in store.RAMP_NAMES
    assert store.GO_BATCH_INTAKE_DOCUMENT == 'go-batch-intake'
    assert policy.valid_uid(store.GO_BATCH_INTAKE_DOCUMENT)  # a plain id beside held-content, never under `_ramp`


def test_a_quiet_instance_refreshes_once_instead_of_reporting_paused(monkeypatch, clock):
    """Idle past the fail-closed window with a healthy open document: the next check reads, not refuses."""
    reads = serving(monkeypatch, clock, percent=100.0, intake=OPEN)
    assert go_batch.external_intake_open() is True
    clock[0] += rp.GO_INTAKE_FAIL_CLOSED_SECONDS + 500
    assert go_batch.external_intake_open() is True  # sync caller waits for one bounded refresh
    clock[0] += rp.GO_INTAKE_FAIL_CLOSED_SECONDS + 500
    asyncio.run(rp.warm_go_intake())  # async caller awaits it before the synchronous check
    assert go_batch.external_intake_open() is True
    # A failing read stays closed, and a document that says paused stays paused.
    reads['intake'] = RuntimeError('down')
    clock[0] += rp.GO_INTAKE_FAIL_CLOSED_SECONDS + 500
    asyncio.run(rp.warm_go_intake())
    assert go_batch.external_intake_open() is False


@pytest.mark.parametrize('percent', [0.0, 100.0])
def test_an_unfinished_handback_finishes_on_retry_and_serving_never_starts_one(monkeypatch, clock, percent):
    """Rollout overlap: an old revision parked an owner. The new code only finishes that, at any percent."""
    serving(monkeypatch, clock, percent=percent, intake=OPEN)
    finish = MagicMock(return_value=EnginePin('python', 5))
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', finish)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: EnginePin('to_python', 4))
    assert asyncio.run(go_session_intake.admission_pin(OWNER, store=object())) == EnginePin('python', 5)
    finish.assert_called_once()
    assert finish.call_args.args[2] == 4
    for engine in ('to_go', 'go'):
        finish.reset_mock()
        monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None, engine=engine: EnginePin(engine, 4))
        assert asyncio.run(go_session_intake.admission_pin(OWNER, store=object())) == EnginePin(engine, 4)
        finish.assert_not_called()


def test_late_audio_on_a_go_owned_recording_is_stopped_by_the_pause_alone(monkeypatch, clock):
    """A recording Go already owns keeps resealing at percent 0; only a new claim needs the percent."""
    monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', 'on')
    serving(monkeypatch, clock, percent=0.0, intake=OPEN)
    assert go_batch.external_native_record_enabled(OWNER) is False
    assert go_batch.external_native_record_enabled(OWNER, go_owns=True) is True
    assert go_batch.native_record_cohort_contains(OWNER, go_owns=True) is True
    serving(monkeypatch, clock, percent=0.0, intake=None)  # paused
    assert go_batch.external_native_record_enabled(OWNER, go_owns=True) is False
    assert go_batch.native_record_cohort_contains(OWNER, go_owns=True) is False


@pytest.mark.parametrize('percent', [0.0, 100.0])
@pytest.mark.parametrize(
    'engine,intake,result',
    [
        ('go', OPEN, 'pin'),
        ('to_go', OPEN, 'pin'),
        ('go', None, 'paused'),
        ('to_go', {'schema_version': 1, 'environment': 'prod', 'open': False}, 'paused'),
        ('python', OPEN, 'python'),
        ('python', None, 'python'),
    ],
)
def test_a_record_upload_obeys_the_routing_decision(monkeypatch, clock, percent, engine, intake, result):
    """Record uploads skip the Python owner fence, so they read the pin: paused is a 503, never a Python pin."""
    serving(monkeypatch, clock, percent=percent, intake=intake)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: EnginePin(engine, 4))
    run = lambda: asyncio.run(go_session_intake.record_upload_pin(OWNER, store=object()))  # noqa: E731
    if result == 'paused':
        with pytest.raises(go_session_intake.GoIntakePaused):
            run()
    elif result == 'pin':
        assert run() == EnginePin(engine, 4)
    else:
        assert run() == go_session_intake.PYTHON_PIN


def test_a_record_upload_whose_pin_cannot_be_read_waits_instead_of_going_to_python(monkeypatch, clock):
    serving(monkeypatch, clock, percent=0.0, intake=OPEN)
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)

    def unreadable(uid, store=None):
        raise RuntimeError('deadline')

    monkeypatch.setattr(go_session_intake, 'owner_pin', unreadable)
    with pytest.raises(go_session_intake.GoIntakePaused):
        asyncio.run(go_session_intake.record_upload_pin(OWNER, store=object()))


def test_a_parked_record_owner_finishes_its_handback_at_any_intake_state(monkeypatch, clock):
    serving(monkeypatch, clock, percent=0.0, intake=None)  # paused
    monkeypatch.setattr(go_session_intake, 'step0_session_cohort_contains', lambda _: False)
    monkeypatch.setattr(go_session_intake, 'owner_pin', lambda uid, store=None: EnginePin('to_python', 4))
    finish = MagicMock(return_value=EnginePin('python', 5))
    monkeypatch.setattr(go_session_intake, 'finish_external_go_handback', finish)
    assert asyncio.run(go_session_intake.record_upload_pin(OWNER, store=object())) == EnginePin('python', 5)
    finish.assert_called_once()


@pytest.mark.parametrize(
    'go_owns,percent,intake,expected', [(True, 0.0, OPEN, True), (False, 0.0, OPEN, False), (True, 0.0, None, False)]
)
def test_the_live_admission_gate_obeys_the_decision(monkeypatch, clock, go_owns, percent, intake, expected):
    from utils.batch_pipeline import live

    monkeypatch.setenv('GO_BATCH_EXTERNAL_NATIVE_RECORD_ROUTE', 'on')
    serving(monkeypatch, clock, percent=percent, intake=intake)

    async def no_warm():
        return None

    monkeypatch.setattr(live, 'warm_ramp', no_warm)
    assert asyncio.run(live._native_record_cohort_contains(OWNER, go_owns=go_owns)) is expected
