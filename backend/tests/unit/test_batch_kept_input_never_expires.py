"""Audio we hold or park ourselves is kept at any age (#27930): day 59 never ends it and never blocks its release."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import batch_pipeline_store
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from database.batch_pipeline_quarantine_recovery import RecoveryStore, expire_input_in_transaction
from tests.unit.test_batch_input_retention import ENQUEUED, KEPT_URI, URI, _seed_allowance, seed
from tests.unit.test_batch_input_retention_sweep import AgeClient, urgent_runner
from tests.unit.test_batch_pipeline_projection_release import rows as projection_rows, store_for
from tests.unit.test_batch_pipeline_quarantine_recovery import setup as setup, row
from utils.batch_pipeline import held_dead_letter as sweep
from utils.batch_pipeline.input_retention import TERMINAL_SECONDS, WARNING_SECONDS, age_deleted, held_input_leg

DAY = 86400
AGES = (59, 65, 120)
FAR_DEADLINE = ENQUEUED + 365 * DAY  # Isolate input age from the separate seven-day held_expired rule.


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_INPUT_EXPIRING_ENABLED', 'true')
    monkeypatch.setattr(batch_pipeline_store, 'service_frontier', lambda *a, **kw: 0.0)


def _hold(setup, held):
    """Seed one held class on a kept owners/ object and return its client, store and expected leg."""
    if held in ('allowance_held', 'retry', 'requeued_allowance_held'):
        state = 'retry' if held == 'retry' else 'allowance_held'
        client, store, _, _ = _seed_allowance(setup, state, 'held' if held.startswith('requeued') else None)
        leg = 'allowance'
    else:
        leg = 'assignment' if held == 'assignment' else 'gpu'
        client, store, _ = seed(setup, leg)
        row(client)['held_deadline_at'] = FAR_DEADLINE
        if held == 'failed_held':
            row(client)['recovery_state'] = 'failed_held'
    row(client)['audio_uri'] = KEPT_URI
    return client, store, leg


HELD_CLASSES = ('held', 'failed_held', 'assignment', 'allowance_held', 'requeued_allowance_held', 'retry')


@pytest.mark.parametrize(
    'uri, deleted',
    [
        (URI, True),
        (KEPT_URI, False),
        ('gs://other-bucket/session-staging/owners/synthetic/unit/audio', False),
        (KEPT_URI.replace('#1', '#/session-staging/'), False),
        (None, False),
        (7, False),
    ],
)
def test_only_session_staging_is_deleted_by_age(uri, deleted):
    assert age_deleted({'audio_uri': uri}) is deleted
    assert age_deleted({}) is False


@pytest.mark.parametrize('age_days', AGES)
@pytest.mark.parametrize('held', HELD_CLASSES)
def test_no_held_class_expires_by_age(setup, held, age_days):
    client, store, leg = _hold(setup, held)
    assert held_input_leg(row(client)) == leg  # The same rows the day-59 rule used to end.
    before = deepcopy(client.rows)
    assert RecoveryStore(store).expire_held('bad', ENQUEUED + age_days * DAY) == 'held'
    assert client.rows == before  # No state change, and the owner's held count is untouched.


@pytest.mark.parametrize('held', HELD_CLASSES)
def test_the_same_row_on_an_age_deleted_object_still_ends_at_day_59(setup, held):
    client, store, leg = _hold(setup, held)
    row(client)['audio_uri'] = URI
    assert RecoveryStore(store).expire_held('bad', ENQUEUED + TERMINAL_SECONDS - 1) == 'held'
    assert RecoveryStore(store).expire_held('bad', ENQUEUED + TERMINAL_SECONDS) == 'expired'
    assert row(client)['dead_letter_reason'] == 'input_expiring'
    assert row(client)['input_expiring_leg'] == leg


@pytest.mark.parametrize('age_days', AGES)
@pytest.mark.parametrize('held', ['held', 'failed_held'])
def test_old_quarantine_hold_is_still_requeued(setup, held, age_days):
    client, store, _ = _hold(setup, held)
    now = ENQUEUED + age_days * DAY
    recovery = RecoveryStore(store)
    assert recovery.expire_held('bad', now) == 'held'
    assert recovery.requeue_quarantined('bad', now)
    assert row(client)['state'] == 'ready' and row(client)['audio_uri'] == KEPT_URI


@pytest.mark.parametrize('age_days', AGES)
def test_old_assignment_hold_is_still_released_without_an_operator(monkeypatch, age_days):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    seeded = projection_rows()
    seeded['batch_pipeline_prod_jobs', 'held'].update(state='committed', audio_uri=KEPT_URI, enqueued_at=ENQUEUED)
    client, projection = store_for(seeded)
    now = ENQUEUED + age_days * DAY
    before = deepcopy(client.rows)
    assert not projection.store.run(lambda tx: expire_input_in_transaction(tx, tx.get('jobs', 'held'), now))
    assert client.rows == before
    assert ProjectionReleaseStore(projection).release('held', now)
    assert row(client, 'results', 'held')['projection_state'] == 'pending'


@pytest.mark.parametrize('age_days', AGES)
@pytest.mark.parametrize('held', ['allowance_held', 'requeued_allowance_held', 'retry'])
def test_old_allowance_hold_is_still_released_once_entitled(setup, held, age_days):
    client, store, _ = _hold(setup, held)
    now = ENQUEUED + age_days * DAY
    recovery = RecoveryStore(store)
    assert recovery.expire_held('bad', now) == 'held'
    assert not recovery.release_allowance_input('bad', now, entitled=False)
    assert recovery.release_allowance_input('bad', now, entitled=True)
    assert row(client)['state'] == 'ready'
    holds = [doc for key, doc in client.rows.items() if key[0].endswith('allowance_holds')]
    assert [doc['held_count'] for doc in holds] == ([] if held == 'retry' else [0])


@pytest.mark.parametrize('park_age, requeue_age', [(1, 59), (1, 120), (59, 60), (65, 120)])
def test_parked_audio_is_parked_and_requeued_at_any_age(setup, park_age, requeue_age):
    client, store, _ = _hold(setup, 'held')
    row(client)['quarantined_at'] = ENQUEUED
    recovery = RecoveryStore(store)
    parked_at, requeued_at = ENQUEUED + park_age * DAY, ENQUEUED + requeue_age * DAY
    assert recovery.park_quarantined('bad', parked_at, before=ENQUEUED + 1)
    parked = deepcopy(client.rows)
    assert row(client)['state'] == 'quarantine_parked'
    assert recovery.expire_held('bad', requeued_at) == 'held'
    assert client.rows == parked
    assert recovery.requeue_quarantined('bad', requeued_at)
    assert row(client)['state'] == 'ready' and row(client)['audio_uri'] == KEPT_URI


def test_parked_audio_the_bucket_deletes_by_age_is_still_refused_from_day_59(setup):
    client, store, _ = _hold(setup, 'held')
    row(client).update(audio_uri=URI, quarantined_at=ENQUEUED)
    recovery, terminal = RecoveryStore(store), ENQUEUED + TERMINAL_SECONDS
    assert not recovery.park_quarantined('bad', terminal, before=ENQUEUED + 1)
    assert recovery.park_quarantined('bad', terminal - 1, before=ENQUEUED + 1)
    assert not recovery.requeue_quarantined('bad', terminal)
    assert row(client)['state'] == 'quarantine_parked'
    assert recovery.requeue_quarantined('bad', terminal - 1)


@pytest.mark.parametrize('enqueued', [None, 0, float('nan')])
def test_a_parked_row_without_a_usable_clock_stays_refused(setup, enqueued):
    """Unchanged: without a clock the row is malformed, so neither park nor requeue guesses."""
    client, store, _ = _hold(setup, 'held')
    row(client).update(quarantined_at=ENQUEUED, enqueued_at=enqueued)
    assert not RecoveryStore(store).park_quarantined('bad', ENQUEUED + DAY, before=ENQUEUED + 1)
    row(client).update(state='quarantine_parked', recovery_state='parked')
    assert not RecoveryStore(store).requeue_quarantined('bad', ENQUEUED + DAY)


@pytest.mark.parametrize('age_days', AGES)
@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
def test_sweep_leaves_kept_rows_alone_and_spends_no_transaction_on_the_urgent_page(setup, monkeypatch, leg, age_days):
    client, store, _ = urgent_runner(setup, monkeypatch, leg)
    row(client).update(audio_uri=KEPT_URI, held_deadline_at=FAR_DEADLINE)
    before = deepcopy(row(client))
    runner = sweep.HeldDeadLetter(store)
    expire = Mock(side_effect=AssertionError('kept input reached the expiry transaction'))
    monkeypatch.setattr(runner.recovery, 'expire_held', expire)
    assert runner.tick(ENQUEUED + age_days * DAY) == {'expired': 0, 'requeued': 0}
    expire.assert_not_called()
    assert row(client) == before


@pytest.mark.parametrize('age_days', AGES)
@pytest.mark.parametrize('held', ['allowance_held', 'retry'])
def test_urgent_allowance_sweep_leaves_kept_rows_alone(setup, monkeypatch, held, age_days):
    from database import batch_pipeline_quarantine_recovery as queries

    client, store, _ = _hold(setup, held)
    age = AgeClient(client.rows)
    monkeypatch.setattr(
        sweep,
        'input_expiring_candidates',
        lambda _client, namespace, now, **kwargs: queries.input_expiring_candidates(age, namespace, now, **kwargs),
    )
    monkeypatch.setattr(sweep, 'held_candidates', lambda *args, **kwargs: [])
    monkeypatch.setattr(sweep, 'dead_held_candidates', lambda *args, **kwargs: [])
    monkeypatch.setattr(sweep, 'held_expired_stock', lambda *args: 0)
    before = deepcopy(row(client))
    runner = sweep.HeldDeadLetter(store)
    expire = Mock(side_effect=AssertionError('kept allowance input reached the expiry transaction'))
    monkeypatch.setattr(runner.recovery, 'expire_held', expire)
    assert runner.tick(ENQUEUED + age_days * DAY) == {'expired': 0, 'requeued': 0}
    expire.assert_not_called()
    assert row(client) == before


@pytest.mark.parametrize('leg', ['gpu', 'assignment'])
def test_ordinary_held_page_leaves_kept_rows_alone(setup, monkeypatch, leg):
    client, store, _ = urgent_runner(setup, monkeypatch, leg)
    row(client).update(audio_uri=KEPT_URI, held_deadline_at=FAR_DEADLINE)
    monkeypatch.setattr(sweep, 'held_candidates', lambda *a, **kw: [('bad', deepcopy(row(client)))])
    before = deepcopy(row(client))
    assert sweep.HeldDeadLetter(store).tick(ENQUEUED + 120 * DAY) == {'expired': 0, 'requeued': 0}
    assert row(client) == before


def test_a_kept_row_does_not_hide_an_age_deleted_one_from_the_sweep(setup, monkeypatch):
    client, store, _ = urgent_runner(setup, monkeypatch)
    older = {**deepcopy(row(client)), 'audio_uri': KEPT_URI, 'enqueued_at': ENQUEUED - DAY}
    client.rows['batch_pipeline_prod_jobs', 'kept'] = older
    assert sweep.HeldDeadLetter(store).tick(ENQUEUED + TERMINAL_SECONDS) == {'expired': 1, 'requeued': 0}
    assert row(client)['dead_letter_reason'] == 'input_expiring'
    assert row(client, sid='kept')['state'] == 'quarantined'


def test_the_seven_day_held_redrive_rule_is_unchanged(setup):
    """held_expired is a stuck-work deadline with a nightly redrive, not an input-age limit."""
    client, store, _ = _hold(setup, 'held')
    row(client)['held_deadline_at'] = ENQUEUED + 65 * DAY
    assert RecoveryStore(store).expire_held('bad', ENQUEUED + 65 * DAY) == 'expired'
    assert row(client)['dead_letter_reason'] == 'held_expired'
    assert RecoveryStore(store).requeue_quarantined('bad', ENQUEUED + 120 * DAY)
    assert row(client)['state'] == 'ready'


def test_operator_redrive_still_selects_and_releases_kept_rows_past_day_59(setup):
    from scripts import redrive_staging_inputs as cli

    client, store, _ = _hold(setup, 'allowance_held')
    now = ENQUEUED + 120 * DAY
    assert now - ENQUEUED > WARNING_SECONDS
    units = [{'id': 'bad', 'leg': 'allowance', 'job': deepcopy(row(client)), 'entry': {}}]
    digest = cli.plan_digest(units, now, 128, None, scope='allowance')
    storage = Mock()
    storage.bucket.return_value.blob.return_value = SimpleNamespace(generation=1, reload=Mock())
    assert cli.apply_plan(
        store, units, digest, digest, now, storage_client=storage, entitlement_check=lambda _uid: True
    ) == {'requeued': 1}
    assert row(client)['state'] == 'ready'


def test_kept_audio_past_day_59_does_not_fire_staged_input_age_alert_while_session_staging_does(monkeypatch):
    import json
    from pathlib import Path
    from typing import Any, cast

    from prometheus_client import CollectorRegistry

    from scripts import alert_backtest as b
    from tests.unit.test_batch_pipeline_timeliness import _sample, EPOCH
    from utils.batch_pipeline import metrics as metrics_module
    from utils.batch_pipeline.metrics import QueueMetrics

    rule = next(
        r
        for r in json.loads(
            (Path(__file__).resolve().parents[2] / 'charts/monitoring/alerts/batch-input-retention.json').read_text()
        )
        if r['uid'] == 'omi-batch-staged-input-age'
    )
    now = EPOCH + 100 * DAY
    kept_jobs = [
        {'state': 'allowance_held', 'audio_uri': KEPT_URI, 'enqueued_at': now - 75 * DAY + i} for i in range(135)
    ]
    kept_jobs.append(
        {
            'state': 'quarantined',
            'recovery_state': 'held',
            'quarantine_reason': 'worker_failed',
            'audio_uri': KEPT_URI,
            'enqueued_at': now - 65 * DAY,
        }
    )

    def exported_age(jobs):
        sample = _sample(jobs=jobs, now=now)
        registry = CollectorRegistry()
        metrics = QueueMetrics(registry)
        monkeypatch.setattr(metrics_module, 'timeliness_sample', lambda *a, **kw: sample)
        monkeypatch.setattr(metrics_module, 'lever_enabled', lambda _name: False)
        monkeypatch.setattr(metrics_module, 'batch_timeliness_alarm_enabled', lambda: True)
        metrics.refresh_timeliness(cast(Any, SimpleNamespace(client=None, namespace='ns')), now)
        return registry.get_sample_value('omi_batch_held_oldest_age_seconds', {'leg': 'staged_input'})

    kept_age = exported_age(kept_jobs)
    assert kept_age == 0
    assert b.evaluate(rule, {'A': {(): [kept_age]}}) == {(): 0.0}

    session_age = exported_age(
        [
            *kept_jobs,
            {'state': 'allowance_held', 'audio_uri': URI, 'input_age_deleted': True, 'enqueued_at': now - 52 * DAY},
        ]
    )
    assert session_age == 52 * DAY > WARNING_SECONDS
    assert b.evaluate(rule, {'A': {(): [session_age]}}) == {(): 1.0}
