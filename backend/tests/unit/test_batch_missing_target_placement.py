"""Backlog units whose named live target never persisted: forward placement, release and stored hold reason.

Every case runs the real projector, assignment transaction, receipt session and release on the
strict Firestore fake.
"""

import hashlib

from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock

from google.cloud.firestore_v1.transforms import ArrayUnion
from prometheus_client import REGISTRY
import pytest
import yaml

from config.policy import ProjectionPolicy
from database import conversations
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_owner_chain_projection import SUCCESS_PAYLOAD
from utils.batch_pipeline import missing_target_placement, projection
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.assignment_errors import SyncAssignmentConflict

OWNER = 'synthetic-owner'
CAPTURE_AT, DURATION = 1000, 10
SETTLED = CAPTURE_AT + DURATION + 6 * 3600  # The backfill-lane writer-wait threshold, exactly.
ENABLED = 'BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_ENABLED'
OWNERS = 'BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_OWNERS'
BACKEND = Path(__file__).resolve().parents[2]


def counted(path, outcome):
    sample = REGISTRY.get_sample_value(
        'omi_batch_pipeline_missing_target_placement_total', {'path': path, 'outcome': outcome}
    )
    return sample or 0.0


def tag(uid):
    return hashlib.sha256(uid.encode()).hexdigest()[:12]


def admit(monkeypatch, owners=None, enabled='true'):
    monkeypatch.setenv(ENABLED, enabled)
    monkeypatch.setenv(OWNERS, tag(OWNER) if owners is None else owners)


@pytest.fixture
def lane(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'off')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    monkeypatch.delenv(ENABLED, raising=False)
    monkeypatch.delenv(OWNERS, raising=False)
    monkeypatch.setattr(conversations, 'index_sync_assignment', lambda *a: None)
    monkeypatch.setattr(conversations, 'find_sync_live_overlap_candidates', lambda *a, **k: ())
    client = StrictFirestore()
    namespace = 'batch_pipeline_missing_target_test'
    binding = ProjectionBinding(
        OWNER, 'job', 'content', ('unit',), target_conversation_id='target', data_protection_level='standard'
    )
    work = WorkItem('unit', OWNER, CAPTURE_AT, 'gs://synthetic/audio', DURATION, Priority.DEEP, privacy_generation=0)
    result = {'outcome': 'success', 'result_uri': 'gs://synthetic/result'}
    job = {
        **asdict(work),
        'projection_binding': asdict(binding),
        'result': result,
        'state': 'committed',
        'fresh_capture': False,
        'policy_parts': {'projection': ProjectionPolicy(require_live_target=True).to_dict()},
    }
    entry = {
        'protocol_version': 1,
        'segment_id': 'unit',
        'owner_key': owner_key(OWNER),
        'capture_at': CAPTURE_AT,
        'previous_segment_id': None,
        'committed_at': CAPTURE_AT + 1,
        'projection_state': 'pending',
        'result': result,
    }
    job_key, result_key = (namespace + '_jobs', 'unit'), (namespace + '_results', 'unit')
    client.rows[('users', OWNER)] = {'data_protection_level': 'standard'}
    client.rows[job_key] = job
    client.rows[result_key] = entry
    client.rows[(namespace + '_owners', owner_key(OWNER))] = {}
    client.rows[sync_content_ledger_ref(client, OWNER, 'content').path] = {
        'dispatch_protocol': 'batch_v1',
        'status': 'processing',
        'job_id': 'job',
        'batch_pipeline': {'protocol_version': 1, 'namespace': namespace, 'segment_ids': ['unit']},
    }
    payload = {**deepcopy(SUCCESS_PAYLOAD), 'audio_seconds': DURATION}
    clock = {'now': SETTLED}
    projector = projection.Projector(
        SimpleNamespace(client=client, namespace=namespace), Mock(return_value=payload), clock=lambda: clock['now']
    )
    target_key = ('users', OWNER, 'conversations', 'target')
    tombstone_key = ('users', OWNER, 'deleted_conversations', 'target')
    transaction = client.transaction

    def next_transaction(*args, **kwargs):
        # StrictFirestore does not model transforms; apply the one union this lane writes.
        for key in (job_key, result_key):
            ids = client.rows[key].get('conversation_ids')
            if isinstance(ids, ArrayUnion):
                client.rows[key]['conversation_ids'] = list(ids.values)
        return transaction(*args, **kwargs)

    monkeypatch.setattr(client, 'transaction', next_transaction)

    def assign():
        current_job, current_entry, current_binding = projector.store.read('unit')
        projector._assign('unit', current_job, current_entry, current_binding, finish=False)

    def conversations_of_owner():
        return {key[3]: row for key, row in client.rows.items() if key[:3] == ('users', OWNER, 'conversations') and row}

    def row():
        return client.rows[result_key]

    def release(now=None):
        return ProjectionReleaseStore(projector.store).release('unit', clock['now'] if now is None else now)

    def held(holder=None):
        """Hold the unit with the switch off (today's behavior), then restore the environment."""
        with monkeypatch.context() as scoped:
            scoped.delenv(ENABLED, raising=False)
            assign()
        assert row()['projection_state'] == 'quarantine_held'
        assert client.rows[job_key]['recovery_state'] == 'held'

    return SimpleNamespace(**locals())


def assert_placed(lane):
    row = lane.row()
    assert row['projection']['state'] == 'persisted'
    assert row['projection']['conversation_id'] not in {None, 'target'}
    assert not lane.client.rows[lane.job_key].get('recovery_state')
    assert set(lane.conversations_of_owner()) == {row['projection']['conversation_id']}
    assert lane.target_key not in lane.client.rows


def assert_held(lane):
    row = lane.row()
    assert row['projection_state'] == 'quarantine_held'
    assert row['projection']['state'] == 'quarantined'
    assert lane.client.rows[lane.job_key]['recovery_state'] == 'held'
    assert not lane.conversations_of_owner()


# Forward path


@pytest.mark.parametrize('owners', [tag(OWNER), '*', f'someone-else, {tag(OWNER).upper()}'])
def test_admitted_backlog_unit_is_placed_by_its_own_time(lane, monkeypatch, owners):
    admit(monkeypatch, owners)
    before = counted('forward', 'placed')
    lane.assign()
    assert_placed(lane)
    assert counted('forward', 'placed') == before + 1
    # A replay never appends again.
    placed = deepcopy(lane.conversations_of_owner())
    lane.assign()
    assert lane.conversations_of_owner() == placed


@pytest.mark.parametrize(
    'scope',
    [
        {'enabled': 'false'},
        {'enabled': 'TRUE-ish'},
        {'owners': ''},
        {'owners': 'someone-else'},
        {'owners': ' , '},
        {'owners': OWNER},  # a raw uid is not a tag
    ],
)
def test_switch_off_or_owner_not_admitted_keeps_the_hold(lane, monkeypatch, scope):
    admit(monkeypatch, **scope)
    before = counted('forward', 'placed')
    lane.assign()
    assert_held(lane)
    assert counted('forward', 'placed') == before


def test_fresh_capture_keeps_the_live_target_wait(lane, monkeypatch):
    admit(monkeypatch)
    lane.clock['now'] = SETTLED - 1
    with pytest.raises(SyncAssignmentConflict) as raised:
        lane.assign()
    assert raised.value.subtype == 'live_target_not_persisted'
    assert lane.row()['projection_state'] == 'pending'
    assert not lane.conversations_of_owner()


@pytest.mark.parametrize('capture', [None, float('nan'), -1])
def test_unknown_capture_age_is_never_settled(lane, monkeypatch, capture):
    admit(monkeypatch)
    job = {**lane.job, 'capture_at': capture}
    assert not missing_target_placement.admits(lane.binding, job, SETTLED + 10**6)


def test_record_origin_unit_keeps_the_fence(lane, monkeypatch):
    admit(monkeypatch, '*')
    record = replace(lane.binding, record_origin=True)
    assert not missing_target_placement.admits(record, lane.job, SETTLED)
    lane.client.rows[lane.job_key]['projection_binding'] = asdict(record)
    lane.assign()
    assert_held(lane)


def test_tombstoned_target_still_supersedes(lane, monkeypatch):
    admit(monkeypatch)
    lane.client.rows[lane.tombstone_key] = {'deleted_at': 1}
    lane.assign()
    assert lane.row()['projection']['disposition'] == 'superseded'
    assert not lane.conversations_of_owner()


def test_deletion_between_the_refusal_and_the_retry_wins(lane, monkeypatch):
    admit(monkeypatch)
    calls = []

    def assign_then_delete(*args, **kwargs):
        calls.append(kwargs.get('target_id'))
        if len(calls) == 2:
            lane.client.rows[lane.tombstone_key] = {'deleted_at': 1}
        return conversations.assign_sync_conversation(*args, **kwargs)

    lane.projector.assign_conversation = assign_then_delete
    before = counted('forward', 'privacy')
    lane.assign()
    assert calls == ['target', 'target']
    receipt = lane.row()['projection']
    assert receipt['disposition'] == 'superseded' and receipt['privacy_reason'] == 'conversation_deleted'
    assert not lane.conversations_of_owner()
    assert counted('forward', 'privacy') == before + 1


def test_other_conflicts_are_never_retried(monkeypatch):
    admit(monkeypatch, '*')
    error = SyncAssignmentConflict('synthetic', subtype='record_target_missing')
    assign = Mock(side_effect=error)
    binding = ProjectionBinding(OWNER, 'job', 'content', ('unit',), target_conversation_id='target')
    job = {'capture_at': CAPTURE_AT, 'duration_seconds': DURATION}
    incoming = {'_batch_require_live_target': True}
    with pytest.raises(SyncAssignmentConflict):
        missing_target_placement.assign_or_place(assign, binding, job, SETTLED)(OWNER, incoming)
    assert assign.call_count == 1
    assert incoming == {'_batch_require_live_target': True}


# Stored hold reason


def test_hold_stores_reason_and_conflict_subtype(lane):
    lane.held()
    receipt = lane.row()['projection']
    assert receipt['hold_reason'] == 'conflict'
    assert receipt['hold_conflict_subtype'] == 'live_target_not_persisted'
    assert receipt['disposition'] == 'ambiguous_generation'


def test_multipart_summary_names_the_first_held_part(lane):
    from utils.batch_pipeline.projection_disposition import persist_disposition

    session = lane.projector.store.session(
        'unit', lane.binding, SETTLED, policy=ProjectionPolicy(), part_index=0, part_count=2
    )
    persist_disposition(session, quarantined=True, hold_reason='conflict', conflict_subtype='live_target_not_persisted')
    session = lane.projector.store.session(
        'unit', lane.binding, SETTLED, policy=ProjectionPolicy(), part_index=1, part_count=2
    )
    persist_disposition(session, quarantined=True, hold_reason='payload_contract')
    row = lane.row()
    assert row['projection_parts']['0']['hold_conflict_subtype'] == 'live_target_not_persisted'
    assert row['projection_parts']['1']['hold_reason'] == 'payload_contract'
    assert 'hold_conflict_subtype' not in row['projection_parts']['1']
    assert row['projection']['hold_reason'] == 'conflict'
    assert row['projection']['hold_conflict_subtype'] == 'live_target_not_persisted'


def test_unbounded_subtype_is_stored_as_other(lane):
    from utils.batch_pipeline.projection_disposition import persist_disposition

    session = lane.projector.store.session('unit', lane.binding, SETTLED, policy=ProjectionPolicy())
    persist_disposition(session, quarantined=True, hold_reason='conflict', conflict_subtype='private-text')
    assert lane.row()['projection']['hold_conflict_subtype'] == 'other'


# Release path


def test_release_resets_a_missing_target_hold_and_projection_places_it(lane, monkeypatch):
    lane.held()
    assert not lane.release()  # Switch off: today's behavior.
    admit(monkeypatch)
    before = counted('release', 'released')
    assert lane.release(SETTLED + 1)
    row = lane.row()
    assert row['projection_state'] == 'pending'
    assert row['projection_redriven_at'] == SETTLED + 1
    assert row['projection_release_attempts'] == 1
    assert not lane.client.rows[lane.job_key].get('recovery_state')
    assert counted('release', 'released') == before + 1
    lane.assign()
    assert_placed(lane)
    assert lane.row()['projection_release_attempts'] == 0


@pytest.mark.parametrize('scan', ['automatic', 'nightly'])
def test_release_resets_an_expired_missing_target_hold(lane, monkeypatch, scan):
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_RESTORABLE_CAP_EXPIRY_ENABLED', 'true')
    lane.held()
    deadline = lane.row()['held_deadline_at']
    release = ProjectionReleaseStore(lane.projector.store)
    assert not release.release('unit', deadline + 1)
    assert release.expired
    assert lane.row()['held_expired_reason'] == 'held_expired'
    # Expired rows stay put for owners the switch does not admit.
    assert not lane.release(deadline + 2)
    assert not ProjectionReleaseStore(lane.projector.store).release(
        'unit', deadline + 86400 * 2, dead_before=deadline + 86400
    )
    admit(monkeypatch)
    if scan == 'automatic':
        assert lane.release(deadline + 3)
    else:
        assert ProjectionReleaseStore(lane.projector.store).release(
            'unit', deadline + 86400 * 2, dead_before=deadline + 86400
        )
    row = lane.row()
    assert row['projection_state'] == 'pending'
    assert row['held_expired_reason'] is None and row['held_expired_at'] is None
    lane.assign()
    assert_placed(lane)


def test_release_places_a_hold_that_has_not_expired_before_its_deadline_stamps(lane, monkeypatch):
    lane.held()
    deadline = lane.row()['held_deadline_at']
    admit(monkeypatch)
    release = ProjectionReleaseStore(lane.projector.store)
    assert release.release('unit', deadline + 1)
    assert not release.expired
    assert lane.row().get('held_expired_reason') is None


def unchanged_after_release(lane, now=None):
    before = deepcopy(lane.client.rows)
    assert not lane.release(now)
    return {key for key in set(before) | set(lane.client.rows) if before.get(key) != lane.client.rows.get(key)}


def test_release_leaves_a_privacy_refused_hold_alone(lane, monkeypatch):
    lane.held()
    lane.client.rows[lane.result_key]['projection_privacy_refusal'] = {'version': 1, 'reason': 'account_deleted'}
    admit(monkeypatch)
    assert not unchanged_after_release(lane)


def test_release_leaves_a_non_admitted_owner_alone(lane, monkeypatch):
    lane.held()
    admit(monkeypatch, 'someone-else')
    assert not unchanged_after_release(lane)


@pytest.mark.parametrize('status', ['in_progress', 'processing'])
def test_release_leaves_an_existing_unfinished_target_alone(lane, monkeypatch, status):
    lane.held()
    lane.client.rows[lane.target_key] = {'id': 'target', 'status': status, 'data_protection_level': 'standard'}
    admit(monkeypatch)
    assert not unchanged_after_release(lane)


def test_release_leaves_a_tombstoned_target_alone(lane, monkeypatch):
    lane.held()
    lane.client.rows[lane.tombstone_key] = {'deleted_at': 1}
    admit(monkeypatch)
    assert not unchanged_after_release(lane)


@pytest.mark.parametrize('operator', [False, True])
def test_release_keeps_the_input_expiring_rule(lane, monkeypatch, operator):
    lane.held()
    lane.client.rows[lane.job_key].update(state='dead', dead_letter_reason='input_expiring', input_expiring_leg='gpu')
    admit(monkeypatch)
    before = deepcopy(lane.client.rows)
    assert not ProjectionReleaseStore(lane.projector.store).release('unit', SETTLED, operator=operator)
    assert lane.client.rows == before


def test_release_leaves_record_origin_and_other_stored_holds_alone(lane, monkeypatch):
    lane.held()
    admit(monkeypatch, '*')
    lane.client.rows[lane.result_key]['projection']['hold_conflict_subtype'] = 'lineage_ownership_ambiguous'
    assert not unchanged_after_release(lane)
    lane.client.rows[lane.result_key]['projection']['hold_conflict_subtype'] = 'live_target_not_persisted'
    lane.client.rows[lane.job_key]['projection_binding'] = asdict(replace(lane.binding, record_origin=True))
    assert not unchanged_after_release(lane)


def test_release_leaves_a_unit_whose_policy_never_required_the_live_target(lane, monkeypatch):
    lane.held()
    lane.client.rows[lane.job_key]['policy_parts'] = {'projection': ProjectionPolicy().to_dict()}
    lane.client.rows[lane.result_key]['projection'].pop('hold_conflict_subtype', None)
    admit(monkeypatch)
    assert not unchanged_after_release(lane)


@pytest.mark.parametrize('service', ['backend_integration', 'backend_sync', 'sync'])
@pytest.mark.parametrize('path', sorted(missing_target_placement.OUTCOMES))
def test_placement_counter_survives_every_cloud_run_scrape_filter(service, path):
    config = yaml.safe_load((BACKEND / f'deploy/cloud_run_gmp_{service}.yaml').read_text())
    for outcome in missing_target_placement.OUTCOMES[path]:
        labels = {'__name__': 'omi_batch_pipeline_missing_target_placement_total', 'path': path, 'outcome': outcome}
        for rule in config['spec']['endpoints'][0]['metricRelabeling']:
            value = ';'.join(labels.get(label, '') for label in rule['sourceLabels'])
            matched = re.fullmatch(rule['regex'], value) is not None
            assert matched if rule['action'] == 'keep' else not matched, f'{service} drops the placement counter'
