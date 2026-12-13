"""Backlog units whose named live target never persisted: forward placement, release and stored hold reason.

Every case runs the real projector, assignment transaction, receipt session and release on the
strict Firestore fake.
"""

import hashlib

from copy import deepcopy
from datetime import datetime, timezone
from dataclasses import asdict, replace
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock

from google.cloud.firestore_v1.transforms import ArrayUnion
from prometheus_client import REGISTRY
import pytest
import yaml

from config.batch_pipeline import PLACEMENT_RUN_FIELD as RUN_FIELD
from config.policy import ProjectionPolicy
from database import conversations, missing_target_placement_reads as reads
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_owner_chain_projection import SUCCESS_PAYLOAD
from utils.batch_pipeline import missing_target_placement, projection
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.scheduler import owner_key
from utils.sync.assignment_errors import SyncAssignmentConflict

OWNER = 'synthetic-owner'
CAPTURE_AT, DURATION = datetime(2026, 11, 20, 9, tzinfo=timezone.utc).timestamp(), 10
SETTLED = CAPTURE_AT + DURATION + 6 * 3600  # The backfill-lane writer-wait threshold, exactly.
ENABLED = 'BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_ENABLED'
OWNERS = 'BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_OWNERS'
RUN_ID = 'BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_RUN_ID'
RUN = 'pilot-1'
NAMESPACE = 'batch_pipeline_missing_target_test'
BACKEND = Path(__file__).resolve().parents[2]


def counted(path, outcome):
    sample = REGISTRY.get_sample_value(
        'omi_batch_pipeline_missing_target_placement_total', {'path': path, 'outcome': outcome}
    )
    return sample or 0.0


def tag(uid):
    return hashlib.sha256(uid.encode()).hexdigest()[:12]


def moment(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc)


def admit(monkeypatch, owners=None, enabled='true', run=RUN):
    monkeypatch.setenv(ENABLED, enabled)
    monkeypatch.setenv(OWNERS, tag(OWNER) if owners is None else owners)
    if run is None:
        monkeypatch.delenv(RUN_ID, raising=False)
    else:
        monkeypatch.setenv(RUN_ID, run)


def bounded_reads(monkeypatch, client):
    """The guard's three indexed queries over the strict fake's rows, same predicates and page sizes."""

    def page(rows, size):
        return None if len(rows) >= size else rows

    def owned(uid, collection):
        return [
            (key[3], row)
            for key, row in client.rows.items()
            if len(key) == 4 and key[:3] == ('users', uid, collection) and row
        ]

    def tombstones(_client, uid, start, end):
        rows = [
            {'created_at': row['created_at'], 'deleted_at': row.get('deleted_at')}
            for _, row in owned(uid, 'deleted_conversations')
            if isinstance(row.get('created_at'), datetime) and start <= row['created_at'] <= end
        ]
        return page(rows, reads.TOMBSTONE_PAGE)

    def touching(_client, uid, start, end):
        rows = [
            {**{field: row[field] for field in reads.ROW_FIELDS if field in row}, 'id': conversation_id}
            for conversation_id, row in owned(uid, 'conversations')
            if isinstance(row.get('finished_at'), datetime)
            and isinstance(row.get('started_at'), datetime)
            and row['finished_at'] >= start
            and row['started_at'] <= end
        ]
        return page(rows, reads.ROW_PAGE)

    def committed(_client, namespace, key, start, end):
        rows = sorted(
            (
                {
                    'segment_id': row['segment_id'],
                    'capture_at': row['capture_at'],
                    'duration_seconds': row.get('duration_seconds'),
                    'recovery_state': row.get('recovery_state'),
                    'projection_binding': {
                        'target_conversation_id': (row.get('projection_binding') or {}).get('target_conversation_id')
                    },
                    'result': {'outcome': (row.get('result') or {}).get('outcome')},
                }
                for path, row in client.rows.items()
                if len(path) == 2
                and path[0] == f'{namespace}_jobs'
                and row.get('state') == 'committed'
                and row.get('owner_key') == key
                and isinstance(row.get('capture_at'), (int, float))
                and start <= row['capture_at'] <= end
            ),
            key=lambda row: (row['capture_at'], row['segment_id']),
        )
        return rows[: reads.NEIGHBOUR_PAGE]

    monkeypatch.setattr(reads, 'tombstones_created_between', tombstones)
    monkeypatch.setattr(reads, 'rows_touching', touching)
    monkeypatch.setattr(reads, 'committed_from', committed)


def build_lane(monkeypatch, units):
    """Held-target units of one owner, oldest first: ``(segment_id, capture_at, duration_seconds[, speech])``."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', 'off')
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'true')
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_HOLD_RECOVERY_ENABLED', 'true')
    for name in (ENABLED, OWNERS, RUN_ID):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(conversations, 'index_sync_assignment', lambda *a: None)
    monkeypatch.setattr(conversations, 'find_sync_live_overlap_candidates', lambda *a, **k: ())
    client = StrictFirestore()
    bounded_reads(monkeypatch, client)
    namespace = NAMESPACE
    client.rows[('users', OWNER)] = {'data_protection_level': 'standard'}
    client.rows[(namespace + '_owners', owner_key(OWNER))] = {}
    bindings, payloads, previous = {}, {}, None
    units = [(*unit, unit[2])[:4] for unit in units]
    for index, (segment, capture_at, duration, speech) in enumerate(units):
        suffix = '' if len(units) == 1 else f'-{segment}'
        binding = ProjectionBinding(
            OWNER,
            'job' + suffix,
            'content' + suffix,
            (segment,),
            target_conversation_id='target',
            data_protection_level='standard',
        )
        work = WorkItem(
            segment, OWNER, capture_at, f'gs://synthetic/audio{suffix}', duration, Priority.DEEP, privacy_generation=0
        )
        result = {'outcome': 'success', 'result_uri': f'gs://synthetic/result{suffix}'}
        client.rows[(namespace + '_jobs', segment)] = {
            **asdict(work),
            'owner_key': owner_key(OWNER),
            'projection_binding': asdict(binding),
            'result': result,
            'state': 'committed',
            'fresh_capture': False,
            'policy_parts': {'projection': ProjectionPolicy(require_live_target=True).to_dict()},
        }
        client.rows[(namespace + '_results', segment)] = {
            'protocol_version': 1,
            'segment_id': segment,
            'owner_key': owner_key(OWNER),
            'capture_at': capture_at,
            'previous_segment_id': previous,
            'committed_at': capture_at + 1,
            'projection_state': 'pending',
            'result': result,
        }
        client.rows[sync_content_ledger_ref(client, OWNER, binding.content_id).path] = {
            'dispatch_protocol': 'batch_v1',
            'status': 'processing',
            'job_id': binding.job_id,
            'batch_pipeline': {'protocol_version': 1, 'namespace': namespace, 'segment_ids': [segment]},
        }
        payloads[result['result_uri']] = {
            **deepcopy(SUCCESS_PAYLOAD),
            'audio_seconds': duration,
            'speech_seconds': speech,
            'speech_spans': [{'start': 0.0, 'end': speech}],
            'diarization': {'turns': [{'start': 0.0, 'end': speech, 'speaker': 'a'}]},
            'words': [{'word': f'Word{index}.', 'timestamp': [0.0, speech]}],
        }
        bindings[segment], previous = binding, segment
    segment = units[0][0]
    binding = bindings[segment]
    job_key, result_key = (namespace + '_jobs', segment), (namespace + '_results', segment)
    job = deepcopy(client.rows[job_key])
    clock = {'now': max(capture_at + duration for _, capture_at, duration, _ in units) + 6 * 3600}
    projector = projection.Projector(
        SimpleNamespace(client=client, namespace=namespace),
        Mock(side_effect=lambda _work, uri: deepcopy(payloads[uri])),
        clock=lambda: clock['now'],
    )
    target_key = ('users', OWNER, 'conversations', 'target')
    tombstone_key = ('users', OWNER, 'deleted_conversations', 'target')
    transaction = client.transaction

    def next_transaction(*args, **kwargs):
        # StrictFirestore does not model transforms; apply the one union this lane writes.
        for key, value in client.rows.items():
            ids = value.get('conversation_ids') if key[0].startswith(namespace) else None
            if isinstance(ids, ArrayUnion):
                value['conversation_ids'] = list(ids.values)
        return transaction(*args, **kwargs)

    monkeypatch.setattr(client, 'transaction', next_transaction)

    def assign(unit=segment):
        current_job, current_entry, current_binding = projector.store.read(unit)
        projector._assign(unit, current_job, current_entry, current_binding, finish=False)

    def conversations_of_owner():
        return {key[3]: row for key, row in client.rows.items() if key[:3] == ('users', OWNER, 'conversations') and row}

    def row(unit=segment):
        return client.rows[(namespace + '_results', unit)]

    def release(now=None, unit=segment):
        return ProjectionReleaseStore(projector.store).release(unit, clock['now'] if now is None else now)

    def held(*units_to_hold):
        """Hold the units with the switch off (today's behavior), then restore the environment."""
        with monkeypatch.context() as scoped:
            scoped.delenv(ENABLED, raising=False)
            for unit in units_to_hold or (segment,):
                assign(unit)
                assert row(unit)['projection_state'] == 'quarantine_held'
                assert client.rows[(namespace + '_jobs', unit)]['recovery_state'] == 'held'

    return SimpleNamespace(**locals())


@pytest.fixture
def lane(monkeypatch):
    return build_lane(monkeypatch, [('unit', CAPTURE_AT, DURATION)])


def assert_placed(lane):
    row = lane.row()
    assert row['projection']['state'] == 'persisted'
    assert row['projection']['conversation_id'] not in {None, 'target'}
    assert not lane.client.rows[lane.job_key].get('recovery_state')
    assert set(lane.conversations_of_owner()) == {row['projection']['conversation_id']}
    assert lane.target_key not in lane.client.rows


def assert_held(lane, subtype=None, unit=None):
    unit = unit or lane.segment
    row = lane.row(unit)
    assert row['projection_state'] == 'quarantine_held'
    assert row['projection']['state'] == 'quarantined'
    assert lane.client.rows[(NAMESPACE + '_jobs', unit)]['recovery_state'] == 'held'
    if subtype is not None:
        assert row['projection']['hold_conflict_subtype'] == subtype
    assert not any(unit in (row.get('sync_merged_from') or ()) for row in lane.conversations_of_owner().values())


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
        missing_target_placement.assign_or_place(assign, binding, job, SimpleNamespace(clock=lambda: SETTLED))(
            OWNER, incoming
        )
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


# Rule 1: a deleted conversation that could hold the speech keeps the unit held


def tombstone(lane, conversation_id, created_at, deleted_at):
    """The shape conversation_tombstones._tombstone_payload writes: id, deletion time and created_at only."""
    lane.client.rows[('users', OWNER, 'deleted_conversations', conversation_id)] = {
        'conversation_id': conversation_id,
        'deleted_at': None if deleted_at is None else moment(deleted_at),
        'client_session_id': None,
        'created_at': moment(created_at),
    }


def test_speech_in_another_conversation_the_user_deleted_stays_held(lane, monkeypatch):
    # The user deleted a different conversation that began an hour before this capture and ran over it.
    tombstone(lane, 'deleted-elsewhere', CAPTURE_AT - 3600, CAPTURE_AT + 2 * 86400)
    admit(monkeypatch)
    forward, release = counted('forward', 'deleted_nearby'), counted('release', 'deleted_nearby')
    lane.assign()
    assert_held(lane, 'placement_deleted_nearby')
    assert counted('forward', 'deleted_nearby') == forward + 1
    assert not unchanged_after_release(lane)
    assert counted('release', 'deleted_nearby') == release + 1


@pytest.mark.parametrize(
    'created, deleted',
    [
        (CAPTURE_AT + 1, CAPTURE_AT + 86400),  # began inside the capture
        (CAPTURE_AT + DURATION - 24 * 3600, CAPTURE_AT + 86400),  # began at the far edge of the bound
        (CAPTURE_AT - 3600, None),  # no deletion time: cannot rule it out
    ],
)
def test_any_deletion_that_could_cover_the_capture_holds_it(lane, monkeypatch, created, deleted):
    tombstone(lane, 'deleted-elsewhere', created, deleted)
    admit(monkeypatch)
    lane.assign()
    assert_held(lane, 'placement_deleted_nearby')


@pytest.mark.parametrize(
    'created, deleted',
    [
        (CAPTURE_AT - 3600, CAPTURE_AT - 60),  # deleted before the capture began
        (CAPTURE_AT + DURATION - 24 * 3600 - 1, CAPTURE_AT + 86400),  # began more than a day before it ended
        (CAPTURE_AT + DURATION + 1, CAPTURE_AT + 86400),  # began after it ended
    ],
)
def test_deletions_that_cannot_hold_the_speech_do_not_block(lane, monkeypatch, created, deleted):
    tombstone(lane, 'deleted-elsewhere', created, deleted)
    admit(monkeypatch)
    lane.assign()
    assert_placed(lane)


def test_an_overlapping_soft_deleted_conversation_holds_the_unit(lane, monkeypatch):
    lane.client.rows[('users', OWNER, 'conversations', 'soft-deleted')] = {
        'started_at': moment(CAPTURE_AT - 60),
        'finished_at': moment(CAPTURE_AT + 5),
        'deleted': True,
    }
    admit(monkeypatch)
    lane.assign()
    assert_held(lane, 'placement_deleted_nearby')


def test_a_full_tombstone_page_holds_the_unit(lane, monkeypatch):
    for index in range(reads.TOMBSTONE_PAGE):
        tombstone(lane, f'old-{index}', CAPTURE_AT - 3600 - index, CAPTURE_AT - 60)  # each harmless alone
    admit(monkeypatch)
    lane.assign()
    assert_held(lane, 'placement_deleted_nearby')


def test_a_capture_older_than_stored_tombstone_times_stays_held(monkeypatch):
    early = datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp()
    lane = build_lane(monkeypatch, [('unit', early, DURATION)])
    admit(monkeypatch)
    lane.assign()
    assert_held(lane, 'placement_deleted_nearby')


# Rule 2: speech another conversation already covers keeps the unit held


def existing(lane, conversation_id, started, finished, **fields):
    lane.client.rows[('users', OWNER, 'conversations', conversation_id)] = {
        'id': conversation_id,
        'started_at': moment(started),
        'finished_at': moment(finished),
        **fields,
    }


@pytest.mark.parametrize('fields', [{}, {'has_content': True, 'source': 'phone', 'client_device_id': 'other'}])
def test_speech_already_in_another_conversation_stays_held(lane, monkeypatch, fields):
    existing(lane, 'covering', CAPTURE_AT - 60, CAPTURE_AT + 5, **fields)
    before_row = deepcopy(lane.client.rows[('users', OWNER, 'conversations', 'covering')])
    admit(monkeypatch)
    forward, release = counted('forward', 'covered'), counted('release', 'covered')
    lane.assign()
    assert lane.row()['projection']['hold_conflict_subtype'] == 'placement_covered'
    assert lane.client.rows[lane.job_key]['recovery_state'] == 'held'
    assert lane.conversations_of_owner() == {'covering': before_row}
    assert counted('forward', 'covered') == forward + 1
    assert not unchanged_after_release(lane)
    assert counted('release', 'covered') == release + 1


def test_an_empty_overlapping_stub_does_not_cover(lane, monkeypatch):
    existing(lane, 'stub', CAPTURE_AT - 60, CAPTURE_AT + 5, has_content=False)
    admit(monkeypatch)
    lane.assign()
    placed = lane.row()['projection']['conversation_id']
    assert placed != 'stub' and lane.client.rows[('users', OWNER, 'conversations', placed)][RUN_FIELD] == RUN


def test_a_full_row_page_holds_the_unit(lane, monkeypatch):
    for index in range(reads.ROW_PAGE):
        existing(lane, f'empty-{index}', CAPTURE_AT - 60, CAPTURE_AT + 5, has_content=False)
    admit(monkeypatch)
    lane.assign()
    assert lane.row()['projection']['hold_conflict_subtype'] == 'placement_covered'


# Rule 3: neighbours group first; a scrap alone never becomes a conversation

SCRAPS = [(f'piece-{index:02d}', CAPTURE_AT + index * 1.5, 1.0, 0.9) for index in range(12)]


def test_short_adjacent_units_become_one_conversation(monkeypatch):
    lane = build_lane(monkeypatch, SCRAPS)
    units = [unit[0] for unit in SCRAPS]
    lane.held(*units)
    admit(monkeypatch)
    released = counted('release', 'released')
    # One release admits the chain (10.8 s of speech) and pulls its held members along.
    assert lane.release(unit=units[0])
    assert counted('release', 'released') == released + len(units)
    assert all(lane.row(unit)['projection_state'] == 'pending' for unit in units)
    for unit in units:
        lane.assign(unit)
    owned = lane.conversations_of_owner()
    assert len(owned) == 1
    ((conversation_id, conversation),) = owned.items()
    assert conversation[RUN_FIELD] == RUN
    assert {lane.row(unit)['projection']['conversation_id'] for unit in units} == {conversation_id}


def test_a_lone_scrap_stays_held(monkeypatch):
    lane = build_lane(monkeypatch, [('piece', CAPTURE_AT, 1.0, 0.9)])
    admit(monkeypatch)
    forward, release = counted('forward', 'scrap'), counted('release', 'scrap')
    lane.assign()
    assert_held(lane, 'placement_scrap')
    assert counted('forward', 'scrap') == forward + 1
    assert not unchanged_after_release(lane)
    assert counted('release', 'scrap') == release + 1


def test_speech_not_audio_length_decides_a_scrap(monkeypatch):
    lane = build_lane(monkeypatch, [('quiet', CAPTURE_AT, 45.0, 2.0)])
    admit(monkeypatch)
    lane.assign()
    assert_held(lane, 'placement_scrap')


def test_a_scrap_beyond_the_grouping_gap_stays_held(monkeypatch):
    lane = build_lane(monkeypatch, [('piece', CAPTURE_AT, 1.0, 0.9), ('far', CAPTURE_AT + 200, 20.0)])
    lane.held('piece', 'far')
    admit(monkeypatch)
    assert not lane.release(unit='piece')
    assert lane.release(unit='far')
    assert lane.row('piece')['projection_state'] == 'quarantine_held'


# Rule 4: placement is quiet


def test_placed_rows_are_historical_and_stay_out_of_v3_intake(lane, monkeypatch):
    from utils.conversations import historical_minimum
    from utils.conversations.processing_trigger import ProcessingTrigger
    from utils.conversations.v3 import triggers as v3_triggers

    monkeypatch.setattr(v3_triggers, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(v3_triggers, 'v3_intake_held_out', lambda uid: False)
    marked = []
    mark_new = v3_triggers.mark_new

    def spy(uid, row, **kwargs):
        mark_new(uid, row, **kwargs)
        marked.append(bool(row.get('recording')))

    monkeypatch.setattr(v3_triggers, 'mark_new', spy)
    lane.client.rows[lane.job_key]['projection_binding']['source'] = 'omi'
    admit(monkeypatch)
    lane.assign()
    assert marked == [True]  # v3 intake admitted the unit before placement took it back
    (row,) = lane.conversations_of_owner().values()
    assert row[RUN_FIELD] == RUN
    assert row['processing_tier'] == 'historical' and row['terminal_no_derived_effects'] is True
    assert not row.get('recording') and not row.get('v3_pending') and not row.get('v3_pending_since')
    # process_conversation stores historical rows without model, task, memory, app, webhook or push work.
    for trigger in (ProcessingTrigger.SYNC_UPDATE, ProcessingTrigger.CAPTURE_END, ProcessingTrigger.SERVER_RECOVERY):
        assert historical_minimum.short_circuits(row, trigger)


# Rule 5: user edits win


@pytest.mark.parametrize(
    'edit, fenced',
    [
        # Markers assignment would still append past: the placement fence refuses the plan.
        ({'title_locked': True}, True),
        ({'manual_speaker_assignments': {'0': 'person'}}, True),
        ({'external_data': {'merge_metadata': {'merged_from': ['a', 'b']}}}, True),
        # Markers assignment.auto_mergeable already refuses: the unit gets its own run row.
        ({'user_title': 'Renamed'}, False),
        ({'starred': True}, False),
    ],
)
def test_placement_never_changes_a_conversation_the_user_edited(monkeypatch, edit, fenced):
    lane = build_lane(monkeypatch, [('first', CAPTURE_AT, DURATION), ('second', CAPTURE_AT + DURATION + 5, DURATION)])
    admit(monkeypatch)
    lane.assign('first')
    (conversation_id,) = lane.conversations_of_owner()
    key = ('users', OWNER, 'conversations', conversation_id)
    lane.client.rows[key].update(edit)
    edited = deepcopy(lane.client.rows[key])
    refused = counted('forward', 'user_edited')
    lane.assign('second')
    assert lane.client.rows[key] == edited
    if fenced:
        assert_held(lane, 'placement_user_edited', unit='second')
        assert counted('forward', 'user_edited') == refused + 1
    else:
        placed = lane.row('second')['projection']['conversation_id']
        assert placed != conversation_id and lane.conversations_of_owner()[placed][RUN_FIELD] == RUN


def test_placement_never_appends_into_a_conversation_it_did_not_create(monkeypatch):
    lane = build_lane(monkeypatch, [('first', CAPTURE_AT, DURATION), ('second', CAPTURE_AT + DURATION + 5, DURATION)])
    admit(monkeypatch, run='pilot-0')
    lane.assign('first')
    (conversation_id,) = lane.conversations_of_owner()
    key = ('users', OWNER, 'conversations', conversation_id)
    before = deepcopy(lane.client.rows[key])
    admit(monkeypatch, run=RUN)
    refused = counted('forward', 'existing_row')
    lane.assign('second')
    assert lane.client.rows[key] == before
    assert_held(lane, 'placement_existing_row', unit='second')
    assert counted('forward', 'existing_row') == refused + 1


def test_this_runs_adjacent_units_join_one_conversation(monkeypatch):
    lane = build_lane(monkeypatch, [('first', CAPTURE_AT, DURATION), ('second', CAPTURE_AT + DURATION + 5, 2.0)])
    admit(monkeypatch)
    lane.assign('first')
    lane.assign('second')  # 2 s alone is a scrap; it joins this run's row instead
    (conversation_id,) = lane.conversations_of_owner()
    assert lane.row('second')['projection']['conversation_id'] == conversation_id


# Rule 6: run id


@pytest.mark.parametrize('run', [None, '', 'has space', '-leading', 'x' * 65])
def test_no_valid_run_id_keeps_the_hold(lane, monkeypatch, run):
    admit(monkeypatch, run=run)
    lane.assign()
    assert_held(lane)


def test_created_rows_carry_the_run_id(lane, monkeypatch):
    admit(monkeypatch)
    lane.assign()
    (row,) = lane.conversations_of_owner().values()
    assert row[RUN_FIELD] == RUN
