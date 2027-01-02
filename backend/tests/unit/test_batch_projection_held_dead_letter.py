"""Retained projection expiry and nightly target-only release contracts."""

from copy import deepcopy

import pytest

from config.batch_pipeline import HELD_DEAD_LETTER_SECONDS
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from tests.unit.test_batch_pipeline_projection_release import rows, store_for, OWNER, TARGET

RESULT = ('batch_pipeline_prod_results', 'held')
JOB = ('batch_pipeline_prod_jobs', 'held')
CONVERSATION = ('users', OWNER, 'conversations', TARGET)


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')


def test_expiry_preserves_payload_receipt_job_and_watermark_and_is_idempotent():
    seeded = rows(discarded=True, held_deadline_at=100, payload={'words': [{'word': 'retained'}]})
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert not release.release('held', 101)
    assert release.expired
    expected = {
        **before[RESULT],
        'held_expired_reason': 'held_expired',
        'held_expired_at': 101,
    }
    assert client.rows == {**before, RESULT: expected}
    assert not release.release('held', 102)
    assert not release.expired
    assert client.rows[RESULT] == expected


def test_old_rows_receive_a_full_window_and_malformed_deadlines_never_expire():
    client, store = store_for(rows(discarded=True))
    assert not ProjectionReleaseStore(store).release('held', 100)
    assert client.rows[RESULT]['held_deadline_at'] == 100 + HELD_DEAD_LETTER_SECONDS
    for value in (True, '1', float('nan'), float('inf')):
        client, store = store_for(rows(discarded=True, held_deadline_at=value))
        assert not ProjectionReleaseStore(store).release('held', 100)
        assert client.rows[RESULT]['projection_state'] == 'quarantine_held'
        assert not client.transactions[-1].updates


@pytest.mark.parametrize('blocked', ['privacy', 'operator', 'persisted', 'wrong-reason', 'wrong-owner'])
def test_expiry_never_bypasses_original_eligibility(blocked):
    seeded = rows(discarded=True, held_deadline_at=1)
    if blocked == 'privacy':
        seeded[RESULT]['projection_privacy_refusal'] = True
    elif blocked == 'operator':
        seeded[JOB]['speech_redrive'] = {'state': 'pending'}
    elif blocked == 'persisted':
        seeded[RESULT]['projection_state'] = 'persisted'
    elif blocked == 'wrong-reason':
        seeded[RESULT]['projection']['disposition'] = 'privacy_blocked'
    elif blocked == 'wrong-owner':
        seeded[RESULT]['owner_key'] = 'someone-else'
    client, store = store_for(seeded)
    assert not ProjectionReleaseStore(store).release('held', 100)
    assert client.rows == seeded


def test_flag_off_old_held_behavior_is_byte_identical(monkeypatch):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    for extra in ({}, {'held_deadline_at': 1}):
        seeded = rows(discarded=True, **extra)
        client, store = store_for(seeded)
        assert not ProjectionReleaseStore(store).release('held', 100)
        assert client.rows == seeded
        assert not client.transactions[-1].updates


@pytest.mark.parametrize('target', ['missing', 'discarded', 'deleted', 'processing', 'byok', 'custody', 'restored'])
def test_expired_redrive_requires_restorable_target_even_with_flag_off(monkeypatch, target):
    seeded = rows(held_deadline_at=1)
    client, store = store_for(seeded)
    client.rows[CONVERSATION]['discarded'] = True
    assert not ProjectionReleaseStore(store).release('held', 2)
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    client.rows[CONVERSATION].pop('discarded')
    if target == 'missing':
        client.rows.pop(CONVERSATION)
    elif target in ('discarded', 'deleted'):
        client.rows[CONVERSATION][target] = True
    elif target == 'processing':
        client.rows[CONVERSATION]['status'] = 'processing'
    elif target == 'byok':
        client.rows[CONVERSATION]['uses_custom_stt'] = True
    elif target == 'custody':
        client.rows[CONVERSATION]['data_protection_level'] = 'e2ee'
    before = deepcopy(client.rows)
    release = ProjectionReleaseStore(store)
    assert release.release('held', 86401, dead_before=86400) is (target == 'restored')
    if target != 'restored':
        assert client.rows == before
    else:
        assert client.rows[RESULT]['projection_state'] == 'pending'
        assert client.rows[RESULT]['projection_release_attempts'] == 1
        assert client.rows[JOB]['audio_uri'] == seeded[JOB]['audio_uri']
        assert not release.release('held', 86402, dead_before=86400)


def test_restorable_held_releases_instead_of_expiring():
    client, store = store_for(rows(held_deadline_at=1))
    release = ProjectionReleaseStore(store)
    assert release.release('held', 100)
    assert not release.expired
    assert client.rows[RESULT]['projection_state'] == 'pending'


def test_expired_rechecks_previous_day_cutoff_and_does_not_hot_loop():
    client, store = store_for(rows(held_expired_at=100, held_deadline_at=1, held_expired_reason='held_expired'))
    release = ProjectionReleaseStore(store)
    assert not release.release('held', 101, dead_before=100)
    assert not client.transactions[-1].updates
    assert release.release('held', 101, dead_before=101)


def test_flag_off_restored_hold_preserves_legacy_metadata(monkeypatch):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    client, store = store_for(rows(held_deadline_at=1))
    assert ProjectionReleaseStore(store).release('held', 100)
    assert client.rows[RESULT]['held_deadline_at'] == 1


def test_expired_stock_is_visible_but_not_a_runnable_projection():
    from tests.unit.test_batch_pipeline_timeliness import _sample, EPOCH
    from database.batch_pipeline_store import PROJECTION_OBLIGATION_STATES

    sample = _sample(
        results=[
            {'projection_state': 'quarantine_held', 'held_expired_reason': 'held_expired', 'committed_at': EPOCH + 100}
        ]
    )
    assert sample['new_over_sla']['held_expired_rows'] == 1
    assert sample['held_oldest']['held_expired'] == EPOCH + 100
    assert sample['new_oldest']['held_expired_rows'] == EPOCH + 100
    assert sample['drain_oldest'] is None
    assert 'quarantine_held' in PROJECTION_OBLIGATION_STATES
    assert 'held_expired' not in PROJECTION_OBLIGATION_STATES


@pytest.mark.parametrize('attempts', [0, 2, 3])
def test_expired_row_remains_releasable_by_unchanged_pre_change_code(monkeypatch, attempts):
    from tests.unit.fixtures.legacy_projection_release import ProjectionReleaseStore as LegacyReleaseStore

    seeded = rows(
        discarded=True, held_deadline_at=1, projection_release_attempts=attempts, payload={'transcript': 'retained'}
    )
    client, store = store_for(seeded)
    assert not ProjectionReleaseStore(store).release('held', 2)
    expired = deepcopy(client.rows[RESULT])
    assert expired['projection_state'] == 'quarantine_held'
    assert expired['held_expired_reason'] == 'held_expired'
    if attempts == 3:
        assert expired['held_expired_release_attempts'] == 3
        assert expired['projection_release_attempts'] == 0
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    assert not LegacyReleaseStore(store).release('held', 3)
    assert client.rows[RESULT] == expired
    client.rows[CONVERSATION]['discarded'] = False
    assert LegacyReleaseStore(store).release('held', 4)
    assert client.rows[RESULT]['projection_state'] == 'pending'
    assert client.rows[RESULT]['payload'] == seeded[RESULT]['payload']
    assert not LegacyReleaseStore(store).release('held', 5)
