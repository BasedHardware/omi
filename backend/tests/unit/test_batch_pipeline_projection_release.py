"""Restore redrive: a held record unit re-enters projection only when its target returns.

The quarantined receipt is replay-fenced, so the reset is a deliberate
transaction: it must refuse everything except a genuinely restorable record
target, clear the held disposition without touching audio, and stamp
``projection_redriven_at`` so the re-assignment cannot drag the owner
watermark backward onto already-terminal rows.
"""

from dataclasses import asdict
from copy import deepcopy

import pytest

from database.batch_pipeline_projection import ProjectionStore
from database.batch_pipeline_projection_release import (
    MAX_RELEASE_ATTEMPTS,
    ProjectionReleaseStore,
)
from database.batch_pipeline_store import FirestoreStore
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_owner_chain_projection import BURST, ResultLog, projector_for
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.scheduler import owner_key

OWNER = 'synthetic-owner'
TARGET = 'rec-target'
BINDING = ProjectionBinding(OWNER, 'bp_upload', 'content', ('held',), target_conversation_id=TARGET, record_origin=True)


@pytest.fixture(autouse=True)
def runtime_stage(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_RESTORABLE_CAP_EXPIRY_ENABLED', raising=False)


def rows(*, discarded=False, target_missing=False, **result_extra):
    conversation = (
        {}
        if target_missing
        else {
            'record_lane_owner': 'batch_sync_v1',
            'status': 'completed',
            **({'discarded': True} if discarded else {}),
        }
    )
    seeded = {
        ('users', OWNER): {},
        ('users', OWNER, 'conversations', TARGET): conversation,
        ('batch_pipeline_prod_jobs', 'held'): {
            'owner_id': OWNER,
            'projection_binding': asdict(BINDING),
            'recovery_state': 'held',
            'audio_uri': 'gs://synthetic/audio',
        },
        ('batch_pipeline_prod_results', 'held'): {
            'segment_id': 'held',
            'owner_key': owner_key(OWNER),
            'projection_state': 'quarantine_held',
            'protocol_version': 2,
            'lineage_quarantine_version': 1,
            'projection': {
                'state': 'quarantined',
                'disposition': 'ambiguous_generation',
                'quarantine_version': 1,
                'held_speech_seconds': 3.0,
            },
            **result_extra,
        },
        ('batch_pipeline_prod_owners', owner_key(OWNER)): {'projection_watermark': 'later-row'},
    }
    return seeded


def store_for(seeded):
    client = StrictFirestore(seeded)
    store = FirestoreStore('batch_pipeline_prod', firestore_client=client)
    return client, ProjectionStore(store)


def test_release_refuses_still_discarded_target():
    client, store = store_for(rows(discarded=True))
    assert ProjectionReleaseStore(store).release('held', 500.0) is False
    result = client.rows[('batch_pipeline_prod_results', 'held')]
    job = client.rows[('batch_pipeline_prod_jobs', 'held')]
    assert result['projection_state'] == 'quarantine_held'
    assert result['projection']['state'] == 'quarantined'
    assert job['recovery_state'] == 'held'


def test_release_resets_held_unit_when_target_restored():
    client, store = store_for(rows(projection_blocked_since=100.0, projection_block_type='ValueError'))
    assert ProjectionReleaseStore(store).release('held', 500.0) is True
    result = client.rows[('batch_pipeline_prod_results', 'held')]
    job = client.rows[('batch_pipeline_prod_jobs', 'held')]
    assert result['projection_state'] == 'pending'
    assert result['projection_redriven_at'] == 500.0
    assert result['projection'] == {}
    assert result['projection_blocked_since'] is None
    assert result['projection_block_type'] is None
    assert result['lineage_quarantine_version'] == 0
    assert result['protocol_version'] == 2
    assert result['projection_release_version'] == 1
    assert job['recovery_state'] is None
    # Audio is never touched by the reset.
    assert job['audio_uri'] == 'gs://synthetic/audio'
    # The owner watermark stays where the chain already is.
    assert client.rows[('batch_pipeline_prod_owners', owner_key(OWNER))]['projection_watermark'] == 'later-row'


@pytest.mark.parametrize(
    'mutation',
    [
        lambda seeded: seeded.pop(('users', OWNER, 'conversations', TARGET)),
        lambda seeded: seeded[('batch_pipeline_prod_jobs', 'held')].pop('recovery_state'),
        lambda seeded: seeded[('batch_pipeline_prod_results', 'held')].update(projection_state='pending'),
        lambda seeded: seeded[('batch_pipeline_prod_results', 'held')].update(projection={'state': 'ready'}),
        lambda seeded: seeded[('batch_pipeline_prod_results', 'held')].update(projection_release_attempts=3),
        lambda seeded: seeded[('users', OWNER, 'conversations', TARGET)].update(status='processing'),
        lambda seeded: seeded[('users', OWNER, 'conversations', TARGET)].update(deleted=True),
    ],
)
def test_release_refuses_everything_but_a_restored_held_record_unit(mutation):
    seeded = rows()
    mutation(seeded)
    client, store = store_for(seeded)
    assert ProjectionReleaseStore(store).release('held', 500.0) is False
    result = client.rows[('batch_pipeline_prod_results', 'held')]
    # No reset side effects: the held receipt survives untouched.
    assert result.get('projection', {}).get('state') in {'quarantined', 'ready'}
    assert result.get('projection_redriven_at') in (None, 499.0)


def test_release_is_idempotent_after_one_reset():
    client, store = store_for(rows())
    release = ProjectionReleaseStore(store)
    assert release.release('held', 500.0) is True
    assert release.release('held', 501.0) is False
    assert client.rows[('batch_pipeline_prod_results', 'held')]['projection_redriven_at'] == 500.0


def test_redriven_reassignment_does_not_regress_the_watermark():
    """The fake-session mirror of ProjectionSession.persist's guard: a released
    unit behind the watermark persists its receipt without moving the chain."""
    log = ResultLog()
    ids = [f'd-{n}' for n in range(2)]
    for sid in ids:
        log.commit(BURST, 'd', sid, ids)
    projector = projector_for(log)
    projector.project_owner(BURST)
    assert log.projection_watermark(owner_key(BURST)) == ids[-1]
    # A released held row behind the watermark re-assigns.
    log.results[ids[0]]['projection_redriven_at'] = 123.0
    log.results[ids[0]].pop('projection')
    log.results[ids[0]]['projection_state'] = 'pending'
    log.session(ids[0], log.bindings[ids[0]], 124.0).persist_empty()
    assert log.results[ids[0]]['projection']['state'] == 'persisted'
    assert log.projection_watermark(owner_key(BURST)) == ids[-1]


@pytest.mark.parametrize('summary', ['quarantined', 'persisted'])
@pytest.mark.parametrize('blocked', [None, 'target', 'attempts', 'privacy', 'operator'])
def test_persisted_multipart_release_preserves_proven_suffix(monkeypatch, summary, blocked):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    held_part = {'state': 'quarantined', 'disposition': 'ambiguous_generation'}
    suffix = {'state': 'persisted', 'conversation_id': 'proven-suffix', 'audio_required': True}
    seeded = rows(
        projection_state='persisted',
        projection={'state': summary, **({'disposition': 'ambiguous_generation'} if summary == 'quarantined' else {})},
        projection_parts={'0': held_part, '1': suffix},
    )
    if blocked == 'target':
        seeded[('users', OWNER, 'conversations', TARGET)]['discarded'] = True
    elif blocked == 'attempts':
        seeded[('batch_pipeline_prod_results', 'held')]['projection_release_attempts'] = 3
    elif blocked == 'privacy':
        seeded[('batch_pipeline_prod_results', 'held')]['projection_privacy_refusal'] = True
    elif blocked == 'operator':
        from utils.batch_pipeline.held_terminal import OPERATOR_INTENTS

        seeded[('batch_pipeline_prod_jobs', 'held')][next(iter(OPERATOR_INTENTS))] = {'state': 'pending'}
    client, store = store_for(seeded)
    assert ProjectionReleaseStore(store).release('held', 500.0) is (blocked is None)
    if blocked:
        assert client.rows == seeded
    else:
        result = client.rows[('batch_pipeline_prod_results', 'held')]
        assert result['projection_state'] == 'pending'
        assert result['projection_parts'] == {'1': suffix}
        assert result['projection_release_attempts'] == 1
        assert client.rows[('batch_pipeline_prod_jobs', 'held')]['recovery_state'] is None


def test_persisted_release_requires_ambiguous_quarantine_and_enabled_recovery(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    for receipt in ({'state': 'ready'}, {'state': 'quarantined', 'disposition': 'other'}):
        client, store = store_for(rows(projection_state='persisted', projection=receipt))
        assert not ProjectionReleaseStore(store).release('held', 500.0)
        assert not client.transactions[-1].updates
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'false')
    client, store = store_for(rows(projection_state='persisted'))
    assert not ProjectionReleaseStore(store).release('held', 500.0)
    assert not client.transactions[-1].updates


def test_recovery_off_refuses_ready_summary_with_ambiguous_quarantined_part(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'false')
    seeded = rows(
        projection={'state': 'ready'},
        projection_parts={'0': {'state': 'quarantined', 'disposition': 'ambiguous_generation'}},
    )
    client, store = store_for(seeded)
    assert not ProjectionReleaseStore(store).release('held', 500.0)
    assert client.rows == seeded
    assert not client.transactions[-1].updates


def test_recovery_off_releases_former_summary_shape(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'false')
    client, store = store_for(rows())
    assert ProjectionReleaseStore(store).release('held', 500.0)
    result = client.rows[('batch_pipeline_prod_results', 'held')]
    assert result['projection_state'] == 'pending'
    assert result['protocol_version'] == 1
    assert 'projection_release_version' not in result
    assert client.rows[('batch_pipeline_prod_jobs', 'held')]['recovery_state'] is None


RESULT_KEY = ('batch_pipeline_prod_results', 'held')
JOB_KEY = ('batch_pipeline_prod_jobs', 'held')
CAP_EXPIRY_FLAG = 'BATCH_PIPELINE_PROJECTION_RESTORABLE_CAP_EXPIRY_ENABLED'


def capped_multipart_rows(**result_extra):
    seeded = rows(projection_release_attempts=MAX_RELEASE_ATTEMPTS, **result_extra)
    seeded[JOB_KEY]['state'] = 'committed'
    held = seeded[RESULT_KEY]['projection']
    seeded[RESULT_KEY]['projection_parts'] = {
        '0': {'state': 'ready', 'conversation_id': 'proven-prefix'},
        '1': deepcopy(held),
        '2': deepcopy(held),
    }
    return seeded


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('deadline', [None, 100.0])
@pytest.mark.parametrize('privacy_location', ['summary', 'held_part', 'ready_part', 'refusal'])
@pytest.mark.parametrize('privacy_reason', ['conversation_deleted', 'privacy_withdrawn'])
def test_restorable_at_cap_multipart_privacy_is_read_only(
    monkeypatch, enabled, deadline, privacy_location, privacy_reason
):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    monkeypatch.setenv(CAP_EXPIRY_FLAG, str(enabled).lower())
    seeded = capped_multipart_rows()
    entry = seeded[RESULT_KEY]
    if deadline is not None:
        entry['held_deadline_at'] = deadline
    if privacy_location == 'refusal':
        entry['projection_privacy_refusal'] = True
    else:
        receipt = (
            entry['projection']
            if privacy_location == 'summary'
            else entry['projection_parts']['2' if privacy_location == 'held_part' else '0']
        )
        receipt['privacy_reason'] = privacy_reason
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert release.release('held', 500.0) is False
    assert not release.expired
    assert not client.transactions[-1].updates
    assert client.rows == before


def test_restorable_at_cap_multipart_without_privacy_expires_once(monkeypatch):
    from config.batch_pipeline import HELD_DEAD_LETTER_SECONDS

    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    monkeypatch.setenv(CAP_EXPIRY_FLAG, 'true')
    seeded = capped_multipart_rows()
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert release.release('held', 500.0) is False
    deadline = 500.0 + HELD_DEAD_LETTER_SECONDS
    stamped = {**seeded[RESULT_KEY], 'held_deadline_at': deadline}
    assert not release.expired
    assert client.rows == {**seeded, RESULT_KEY: stamped}
    assert len(client.transactions[-1].updates) == 1
    assert release.release('held', deadline) is False
    assert release.expired
    expired = {
        **stamped,
        'held_expired_reason': 'held_expired',
        'held_expired_at': deadline,
        'held_expired_release_attempts': MAX_RELEASE_ATTEMPTS,
        'projection_release_attempts': 0,
    }
    assert client.rows == {**seeded, RESULT_KEY: expired}
    assert len(client.transactions[-1].updates) == 1
    for now in (deadline, deadline + 1):
        release = ProjectionReleaseStore(store)
        assert release.release('held', now) is False
        assert not release.expired
        assert not client.transactions[-1].updates
        assert client.rows == {**seeded, RESULT_KEY: expired}


@pytest.mark.parametrize('privacy_location', ['summary', 'held_part'])
def test_nightly_redrive_cannot_release_privacy_marked_multipart(monkeypatch, privacy_location):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    monkeypatch.setenv(CAP_EXPIRY_FLAG, 'true')
    seeded = capped_multipart_rows(
        held_expired_reason='held_expired', held_expired_at=200.0, held_expired_release_attempts=MAX_RELEASE_ATTEMPTS
    )
    entry = seeded[RESULT_KEY]
    entry['projection_release_attempts'] = 0
    receipt = entry['projection'] if privacy_location == 'summary' else entry['projection_parts']['2']
    receipt['privacy_reason'] = 'conversation_deleted'
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert release.release('held', 500.0, dead_before=201.0) is False
    assert not release.expired
    assert not client.transactions[-1].updates
    assert client.rows == before


@pytest.mark.parametrize('mode', ['off', 'shadow', 'serve'])
@pytest.mark.parametrize(
    'raw,enabled', [(None, False), ('false', False), ('off', False), ('bad', False), (' TRUE ', True)]
)
def test_restorable_cap_expiry_flag_is_strict_opt_in(monkeypatch, mode, raw, enabled):
    from config.batch_pipeline import projection_restorable_cap_expiry_enabled

    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', mode)
    if raw is not None:
        monkeypatch.setenv(CAP_EXPIRY_FLAG, raw)
    assert projection_restorable_cap_expiry_enabled() is enabled


@pytest.mark.parametrize('raw', [None, 'false'])
@pytest.mark.parametrize('deadline', [None, 100.0])
def test_restorable_at_cap_expiry_off_is_unchanged(monkeypatch, raw, deadline):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    if raw is not None:
        monkeypatch.setenv(CAP_EXPIRY_FLAG, raw)
    seeded = rows(projection_release_attempts=MAX_RELEASE_ATTEMPTS)
    if deadline is not None:
        seeded[RESULT_KEY]['held_deadline_at'] = deadline
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert release.release('held', 500.0) is False
    assert not release.expired
    assert client.rows == before
    assert not client.transactions[-1].updates


@pytest.mark.parametrize('attempts', [MAX_RELEASE_ATTEMPTS, MAX_RELEASE_ATTEMPTS + 2])
def test_restorable_at_cap_stamps_then_expires_once_without_same_pass_release(monkeypatch, attempts):
    from config.batch_pipeline import HELD_DEAD_LETTER_SECONDS

    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv(CAP_EXPIRY_FLAG, 'true')
    seeded = rows(projection_release_attempts=attempts, payload={'retained': True})
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert release.release('held', 500.0) is False
    deadline = 500.0 + HELD_DEAD_LETTER_SECONDS
    stamped = {**before[RESULT_KEY], 'held_deadline_at': deadline}
    assert client.rows == {**before, RESULT_KEY: stamped}
    assert len(client.transactions[-1].updates) == 1
    assert not release.expired
    assert release.release('held', deadline - 1) is False
    assert not client.transactions[-1].updates
    assert release.release('held', deadline) is False
    assert release.expired
    assert client.rows == {
        **before,
        RESULT_KEY: {
            **stamped,
            'held_expired_reason': 'held_expired',
            'held_expired_at': deadline,
            'held_expired_release_attempts': attempts,
            'projection_release_attempts': 0,
        },
    }
    assert len(client.transactions[-1].updates) == 1
    expired_rows = deepcopy(client.rows)
    # Both the jobs leg of this scan and later ordinary scans must wait for
    # nightly redrive, even when each call constructs a new release store.
    for now in (deadline, deadline + 1):
        release = ProjectionReleaseStore(store)
        assert release.release('held', now) is False
        assert not release.expired
        assert not client.transactions[-1].updates
        assert client.rows == expired_rows
    assert release.release('held', deadline + 2, dead_before=deadline) is False
    assert not client.transactions[-1].updates
    assert client.rows == expired_rows
    assert release.release('held', deadline + 2, dead_before=deadline + 1) is True
    assert not release.expired
    assert client.rows[RESULT_KEY]['projection_release_attempts'] == 1
    assert client.rows[RESULT_KEY]['held_expired_release_attempts'] == attempts


@pytest.mark.parametrize('dead_before', [None, 200.0, 500.0])
def test_restorable_at_cap_already_expired_is_not_reset_again(monkeypatch, dead_before):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv(CAP_EXPIRY_FLAG, 'true')
    seeded = rows(
        projection_release_attempts=MAX_RELEASE_ATTEMPTS,
        held_deadline_at=100.0,
        held_expired_reason='held_expired',
        held_expired_at=200.0,
        held_expired_release_attempts=MAX_RELEASE_ATTEMPTS + 2,
    )
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    for now in (500.0, 501.0):
        assert release.release('held', now, dead_before=dead_before) is False
        assert not release.expired
        assert not client.transactions[-1].updates
        assert client.rows == before


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('dead_before', [None, 199.0, 200.0, 201.0])
def test_marked_restorable_row_requires_nightly_cutoff_only_when_enabled(monkeypatch, enabled, dead_before):
    monkeypatch.setenv(CAP_EXPIRY_FLAG, str(enabled).lower())
    seeded = rows(
        held_deadline_at=100.0,
        held_expired_at=200.0,
        held_expired_reason='held_expired',
        held_expired_release_attempts=MAX_RELEASE_ATTEMPTS,
        projection_release_attempts=0,
    )
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    expected = (not enabled) if dead_before is None else dead_before > 200.0
    assert release.release('held', 500.0, dead_before=dead_before) is expected
    assert not release.expired
    if not expected:
        assert client.rows == before
        assert not client.transactions[-1].updates
    else:
        assert client.rows[RESULT_KEY]['projection_state'] == 'pending'
        assert client.rows[RESULT_KEY]['projection_release_attempts'] == 1
        assert client.rows[RESULT_KEY]['held_expired_release_attempts'] == MAX_RELEASE_ATTEMPTS
        assert client.rows[RESULT_KEY]['held_expired_at'] is None


@pytest.mark.parametrize('enabled', [False, True])
def test_noncompleted_target_expiry_then_restoration_preserves_off_behavior(monkeypatch, enabled):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv(CAP_EXPIRY_FLAG, str(enabled).lower())
    seeded = rows(projection_release_attempts=MAX_RELEASE_ATTEMPTS, held_deadline_at=100.0)
    target = ('users', OWNER, 'conversations', TARGET)
    seeded[target]['status'] = 'processing'
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert release.release('held', 500.0) is False
    assert release.expired
    assert client.rows == {
        **before,
        RESULT_KEY: {
            **before[RESULT_KEY],
            'held_expired_reason': 'held_expired',
            'held_expired_at': 500.0,
            'held_expired_release_attempts': MAX_RELEASE_ATTEMPTS,
            'projection_release_attempts': 0,
        },
    }
    client.rows[target]['status'] = 'completed'
    marked = deepcopy(client.rows)
    assert ProjectionReleaseStore(store).release('held', 500.0) is (not enabled)
    if enabled:
        assert client.rows == marked
        assert not client.transactions[-1].updates
    else:
        assert client.rows[RESULT_KEY]['projection_state'] == 'pending'
        assert client.rows[RESULT_KEY]['held_expired_at'] is None
        assert client.rows[RESULT_KEY]['projection_release_attempts'] == 1


def test_null_expiry_stamp_does_not_fence_fresh_hold_when_enabled(monkeypatch):
    monkeypatch.setenv(CAP_EXPIRY_FLAG, 'true')
    client, store = store_for(rows(held_expired_at=None, projection_release_attempts=0))
    assert ProjectionReleaseStore(store).release('held', 500.0) is True
    assert client.rows[RESULT_KEY]['projection_state'] == 'pending'


@pytest.mark.parametrize('marker', [0.0, 200.0])
@pytest.mark.parametrize('legacy_receipt', [False, True])
def test_expiry_stamp_alone_fences_ordinary_writes_when_enabled(monkeypatch, marker, legacy_receipt):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv(CAP_EXPIRY_FLAG, 'true')
    seeded = rows(
        projection_release_attempts=MAX_RELEASE_ATTEMPTS,
        held_deadline_at=100.0,
        held_expired_at=marker,
        held_expired_release_attempts=MAX_RELEASE_ATTEMPTS + 2,
    )
    seeded[JOB_KEY]['state'] = 'committed'
    if legacy_receipt:
        seeded[RESULT_KEY]['projection'] = {}
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    assert ProjectionReleaseStore(store).release('held', 500.0) is False
    assert client.rows == before
    assert not client.transactions[-1].updates


@pytest.mark.parametrize('deadline', [None, 100.0])
@pytest.mark.parametrize('fence', ['privacy', 'operator', 'persisted', 'dead-letter-off', 'nightly-unmarked'])
def test_restorable_at_cap_expiry_keeps_existing_fences(monkeypatch, deadline, fence):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv(CAP_EXPIRY_FLAG, 'true')
    seeded = rows(projection_release_attempts=MAX_RELEASE_ATTEMPTS)
    if deadline is not None:
        seeded[RESULT_KEY]['held_deadline_at'] = deadline
    if fence == 'privacy':
        seeded[RESULT_KEY]['projection_privacy_refusal'] = {'reason': 'conversation_deleted'}
    elif fence == 'operator':
        seeded[JOB_KEY]['speech_redrive'] = {'state': 'pending'}
    elif fence == 'persisted':
        seeded[RESULT_KEY].update(
            projection_state='persisted',
            projection_parts={'0': seeded[RESULT_KEY]['projection'], '1': {'state': 'persisted'}},
        )
    elif fence == 'dead-letter-off':
        monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert release.release('held', 500.0, dead_before=400.0 if fence == 'nightly-unmarked' else None) is False
    assert not release.expired
    assert not client.transactions[-1].updates
    assert client.rows == before


@pytest.mark.parametrize('receipt', [{}, {'state': 'quarantined', 'disposition': 'legacy_assignment'}])
def test_aged_assignment_gate_fail_uses_identical_expiry_markers(monkeypatch, receipt):
    from copy import deepcopy

    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    seeded = rows(projection=receipt, held_deadline_at=100.0, payload={'retained': True})
    seeded[('batch_pipeline_prod_jobs', 'held')]['state'] = 'committed'
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert release.release('held', 100.0) is False
    assert release.expired
    result = ('batch_pipeline_prod_results', 'held')
    assert client.rows == {
        **before,
        result: {
            **before[result],
            'held_expired_reason': 'held_expired',
            'held_expired_at': 100.0,
        },
    }
    assert len(client.transactions[-1].updates) == 1
    assert release.release('held', 101.0) is False
    assert not release.expired
    assert not client.transactions[-1].updates


@pytest.mark.parametrize(
    'block',
    [
        'speech_redrive',
        'terminal_disposition',
        'silence_disposition',
        'privacy',
        'wrong-owner',
        'wrong-segment',
        'no-binding',
        'not-committed',
        'not-held',
        'persisted',
        'flag-off',
    ],
)
def test_assignment_gate_failure_never_expires_through_fences(monkeypatch, block):
    from copy import deepcopy

    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    seeded = rows(projection={}, held_deadline_at=1)
    job, result = seeded[('batch_pipeline_prod_jobs', 'held')], seeded[('batch_pipeline_prod_results', 'held')]
    job['state'] = 'committed'
    if block in {'speech_redrive', 'terminal_disposition', 'silence_disposition'}:
        job[block] = {'state': 'pending'}
    elif block == 'privacy':
        result['projection_privacy_refusal'] = {'reason': 'retained'}
    elif block == 'wrong-owner':
        result['owner_key'] = 'other'
    elif block == 'wrong-segment':
        result['segment_id'] = 'other'
    elif block == 'no-binding':
        job.pop('projection_binding')
    elif block == 'not-committed':
        job['state'] = 'ready'
    elif block == 'not-held':
        job['recovery_state'] = 'running'
    elif block == 'persisted':
        result['projection_state'] = 'persisted'
    else:
        monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    before = deepcopy(seeded)
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert not release.release('held', 100)
    assert not release.expired
    assert client.rows == before
    assert not client.transactions[-1].updates


@pytest.mark.parametrize('deadline', [True, '1', float('nan'), float('inf'), {}, []])
def test_assignment_gate_fail_malformed_anchor_stays_held(monkeypatch, deadline):
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    seeded = rows(projection={}, held_deadline_at=deadline)
    seeded[('batch_pipeline_prod_jobs', 'held')]['state'] = 'committed'
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert not release.release('held', 1_000_000)
    assert not release.expired
    assert not client.transactions[-1].updates


def test_assignment_gate_fail_backfills_full_window_then_expires(monkeypatch):
    from config.batch_pipeline import HELD_DEAD_LETTER_SECONDS

    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    seeded = rows(projection={}, committed_at=1)
    seeded[('batch_pipeline_prod_jobs', 'held')]['state'] = 'committed'
    client, store = store_for(seeded)
    release = ProjectionReleaseStore(store)
    assert not release.release('held', 1_000_000)
    deadline = client.rows[('batch_pipeline_prod_results', 'held')]['held_deadline_at']
    assert deadline == 1_000_000 + HELD_DEAD_LETTER_SECONDS
    assert not release.release('held', deadline - 1)
    assert not release.expired
    assert not release.release('held', deadline)
    assert release.expired
