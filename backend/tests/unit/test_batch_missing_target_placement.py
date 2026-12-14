"""Backlog units whose named live target never persisted: forward placement, release and stored hold reason.

Every case runs the real projector, assignment transaction, receipt session and release on the
strict Firestore fake.
"""

import hashlib
import random

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from dataclasses import asdict, replace
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import Mock

from google.cloud.firestore_v1.transforms import DELETE_FIELD, ArrayUnion
from prometheus_client import REGISTRY
import pytest
import yaml

from config.batch_pipeline import PLACEMENT_RUN_FIELD as RUN_FIELD
from config.policy import ProjectionPolicy
from database import conversations, missing_target_placement_reads as reads
from database.batch_pipeline_projection_release import ProjectionReleaseStore
from database.conversation_idle_policy import OVERVIEW_TITLE_ATTEMPTS, TITLE_CLAIM_LEASE_SECONDS, claim_operator_title
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_batch_pipeline_owner_chain_projection import SUCCESS_PAYLOAD
from utils.batch_pipeline import (
    missing_target_placement,
    missing_target_placement_guard as guard,
    projection,
    projection_parts,
)
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.held_terminal import OPERATOR_INTENTS
from utils.batch_pipeline.projection_park import PARK_REASON_FIELD
from utils.batch_pipeline.scheduler import owner_key
from utils.conversations.relevance_content import FLAG as MEDIA_NOISE
from utils.sync.assignment_errors import SyncAssignmentConflict

OWNER = 'synthetic-owner'
CAPTURE_AT, DURATION = datetime(2026, 11, 20, 9, tzinfo=timezone.utc).timestamp(), 10
SETTLED = CAPTURE_AT + DURATION + 6 * 3600  # The backfill-lane writer-wait threshold, exactly.
ENABLED = 'BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_ENABLED'
OWNERS = 'BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_OWNERS'
RUN_ID = 'BATCH_PIPELINE_MISSING_TARGET_PLACEMENT_RUN_ID'
RUN = 'pilot-1'
WORDS = 160  # Over guard.MIN_HOME_WORDS: a unit that becomes a conversation on its own.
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


class QueryFake:
    """Firestore's query semantics over the strict fake's rows, for the guard's real queries.

    Equality and range filters, ordering, field masks (dotted paths) and limits are evaluated, not assumed: a
    document missing a filtered or ordered field never matches, values of another type never compare, and a mask
    returns only the fields it names.
    """

    def __init__(self, rows, path=(), filters=(), orders=(), fields=None, count=None):
        self.rows, self.path, self.filters, self.orders, self.fields, self.count = (
            rows,
            path,
            tuple(filters),
            tuple(orders),
            fields,
            count,
        )

    def _but(self, **changes):
        state = dict(path=self.path, filters=self.filters, orders=self.orders, fields=self.fields, count=self.count)
        return QueryFake(self.rows, **{**state, **changes})

    def collection(self, name):
        return self._but(path=(*self.path, name))

    def document(self, name):
        return self._but(path=(*self.path, name))

    def where(self, *, filter):
        return self._but(filters=(*self.filters, (filter.field_path, filter.op_string, filter.value)))

    def order_by(self, field, direction='ASCENDING'):
        return self._but(orders=(*self.orders, (field, direction == 'DESCENDING')))

    def select(self, fields):
        return self._but(fields=list(fields))

    def limit(self, count):
        return self._but(count=count)

    @staticmethod
    def value(row, field):
        for part in field.split('.'):
            if not isinstance(row, dict) or part not in row:
                return None
            row = row[part]
        return row

    @staticmethod
    def comparable(left, right):
        numbers = (int, float)
        return (isinstance(left, numbers) and isinstance(right, numbers)) or type(left) is type(right)

    def matches(self, row):
        for field, op, value in self.filters:
            actual = self.value(row, field)
            if actual is None or not self.comparable(actual, value):
                return False
            if not {'==': actual == value, '>=': actual >= value, '<=': actual <= value}[op]:
                return False
        return all(self.value(row, field) is not None for field, _ in self.orders)

    def get(self, field_paths=None):
        # One document, through its collection and a mask as ``select`` applies it.
        found = self._but(path=self.path[:-1], fields=field_paths).stream()
        data = next((doc.to_dict() for doc in found if doc.id == self.path[-1]), None)
        return SimpleNamespace(exists=data is not None, to_dict=lambda: data)

    def stream(self):
        depth = len(self.path) + 1
        docs = [(key[-1], row) for key, row in self.rows.items() if len(key) == depth and key[:-1] == self.path]
        docs = sorted((doc for doc in docs if doc[1] and self.matches(doc[1])), key=lambda doc: doc[0])
        for field, descending in reversed(self.orders):
            docs.sort(key=lambda doc: self.value(doc[1], field), reverse=descending)
        snapshots = []
        for doc_id, row in docs[: self.count]:
            masked = row
            if self.fields is not None:
                masked = {}
                for field in self.fields:
                    found = self.value(row, field)
                    if found is not None:
                        *parents, leaf = field.split('.')
                        target = masked
                        for part in parents:
                            target = target.setdefault(part, {})
                        target[leaf] = deepcopy(found)
            snapshots.append(SimpleNamespace(id=doc_id, to_dict=lambda masked=masked: deepcopy(masked)))
        return snapshots


READS = ('tombstones_created_between', 'rows_created_between', 'rows_touching', 'committed_between', 'row')


def bounded_reads(monkeypatch, client):
    """The guard's real reads, evaluated over the strict fake's rows by ``QueryFake``."""
    for name in READS:
        real = getattr(reads, name)
        monkeypatch.setattr(reads, name, lambda _client, *args, real=real: real(QueryFake(client.rows), *args))


def build_lane(monkeypatch, units):
    """Held-target units of one owner, oldest first: ``(segment_id, capture_at, duration_seconds[, words])``."""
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
    units = [(*unit, WORDS)[:4] for unit in units]
    for index, (segment, capture_at, duration, count) in enumerate(units):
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
            'speech_seconds': duration,
            'speech_spans': [{'start': 0.0, 'end': duration}],
            'diarization': {'turns': [{'start': 0.0, 'end': duration, 'speaker': 'a'}]},
            'words': [
                {'word': f'word{index}x{n}', 'timestamp': [n * duration / count, (n + 0.9) * duration / count]}
                for n in range(count)
            ],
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
        return ProjectionReleaseStore(projector.store, placement=missing_target_placement).release(
            unit, clock['now'] if now is None else now
        )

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


def assert_placed_beside(lane, *others):
    row = lane.row()
    placed = row['projection']['conversation_id']
    assert row['projection']['state'] == 'persisted' and placed not in {None, 'target', *others}
    assert lane.conversations_of_owner()[placed][RUN_FIELD] == RUN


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
    release = ProjectionReleaseStore(lane.projector.store, placement=missing_target_placement)
    assert not release.release('unit', deadline + 1)
    assert release.expired
    assert lane.row()['held_expired_reason'] == 'held_expired'
    # Expired rows stay put for owners the switch does not admit.
    assert not lane.release(deadline + 2)
    assert not ProjectionReleaseStore(lane.projector.store, placement=missing_target_placement).release(
        'unit', deadline + 86400 * 2, dead_before=deadline + 86400
    )
    admit(monkeypatch)
    if scan == 'automatic':
        assert lane.release(deadline + 3)
    else:
        assert ProjectionReleaseStore(lane.projector.store, placement=missing_target_placement).release(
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
    release = ProjectionReleaseStore(lane.projector.store, placement=missing_target_placement)
    assert release.release('unit', deadline + 1)
    assert not release.expired
    assert lane.row().get('held_expired_reason') is None


def test_the_projectors_held_scan_places_through_the_placement_hook(lane, monkeypatch):
    from database import batch_pipeline_projection_release as release_module

    lane.held()
    admit(monkeypatch)
    # The strict fake has no held-page queries; the scan's own release and its hook are what run.
    pages = iter([[lane.segment]])
    monkeypatch.setattr(release_module, 'held_page_ids', lambda *a, **k: next(pages, []))
    monkeypatch.setattr(release_module, 'assignment_held_page_ids', lambda *a, **k: next(pages, []))
    assert lane.projector.release_held_scan()['released'] == 1
    lane.assign()
    assert_placed(lane)


def test_the_nightly_redrive_places_through_the_placement_hook(monkeypatch):
    from utils.batch_pipeline import held_dead_letter

    stores = []

    class Release:
        def __init__(self, store, **options):
            stores.append(options)

        def release(self, *args, **kwargs):
            return True

    monkeypatch.setattr(held_dead_letter, 'ProjectionReleaseStore', Release)
    monkeypatch.setattr(held_dead_letter, 'ProjectionStore', lambda store: store)
    monkeypatch.setattr(held_dead_letter, 'expired_page_ids', lambda *args: ['held'])
    transaction = SimpleNamespace(get=lambda *args: {}, put=lambda *args: None)
    store = SimpleNamespace(run=lambda body: body(transaction), client=None, namespace=NAMESPACE)
    assert held_dead_letter.ProjectionHeldDeadLetter(store).tick(3 * 86400) == 1
    assert stores == [{'placement': missing_target_placement}]


def unchanged_after_release(lane, now=None):
    before = deepcopy(lane.client.rows)
    assert not lane.release(now)
    return {key for key in set(before) | set(lane.client.rows) if before.get(key) != lane.client.rows.get(key)}


def test_release_leaves_a_privacy_refused_hold_alone(lane, monkeypatch):
    lane.held()
    lane.client.rows[lane.result_key]['projection_privacy_refusal'] = {'version': 1, 'reason': 'account_deleted'}
    admit(monkeypatch)
    assert not unchanged_after_release(lane)


def test_an_expired_privacy_refused_hold_stays_out_of_ghost_counts(lane, monkeypatch):
    """An admitted owner's expired row is open to placement only; a privacy refusal there is no ghost sighting."""
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_RESTORABLE_CAP_EXPIRY_ENABLED', 'true')
    lane.held()
    deadline = lane.row()['held_deadline_at']
    assert not ProjectionReleaseStore(lane.projector.store, placement=missing_target_placement).release(
        'unit', deadline + 1
    )
    lane.client.rows[lane.result_key]['projection_privacy_refusal'] = {'version': 1, 'reason': 'account_deleted'}
    admit(monkeypatch)
    before = deepcopy(lane.client.rows)
    release = ProjectionReleaseStore(lane.projector.store, placement=missing_target_placement)
    assert not release.release('unit', deadline + 2)
    assert (release.ghost_skip, release.ghost_age, release.expired) == (None, None, False)
    assert lane.client.rows == before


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
    assert not ProjectionReleaseStore(lane.projector.store, placement=missing_target_placement).release(
        'unit', SETTLED, operator=operator
    )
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
    for field in ('hold_reason', 'hold_conflict_subtype'):  # held before reasons were stored
        lane.client.rows[lane.result_key]['projection'].pop(field)
    admit(monkeypatch)
    assert not unchanged_after_release(lane)


@pytest.mark.parametrize('subtype', [None, 'live_target_not_persisted'])
@pytest.mark.parametrize('reason', ['poison_head', 'payload_contract', 'ambiguous_generation', 'sibling'])
def test_release_leaves_holds_that_are_not_assignment_conflicts_alone(lane, monkeypatch, reason, subtype):
    lane.held()
    receipt = lane.client.rows[lane.result_key]['projection']
    receipt['hold_reason'] = reason
    receipt['hold_conflict_subtype'] = subtype
    if subtype is None:
        receipt.pop('hold_conflict_subtype')
    admit(monkeypatch)
    assert not unchanged_after_release(lane)


def test_release_places_a_hold_stored_before_hold_reasons(lane, monkeypatch):
    lane.held()
    for field in ('hold_reason', 'hold_conflict_subtype'):
        lane.client.rows[lane.result_key]['projection'].pop(field)
    admit(monkeypatch)
    assert lane.release()
    lane.assign()
    assert_placed(lane)


@pytest.mark.parametrize('reason', ['canonical_source_unavailable', 'deleted_target'])
def test_release_leaves_a_parked_head_alone(lane, monkeypatch, reason):
    """A parked head stores no hold reason, like a hold from before reasons, but its park reason refuses it."""
    lane.held()
    for field in ('hold_reason', 'hold_conflict_subtype'):
        lane.client.rows[lane.result_key]['projection'].pop(field)
    lane.client.rows[lane.result_key][PARK_REASON_FIELD] = reason
    admit(monkeypatch)
    assert not unchanged_after_release(lane)


@pytest.mark.parametrize(
    'block_type, placed',
    [('TimeoutError', False), ('FirestoreContentionExhausted', False), ('SyncAssignmentConflict', True)],
)
def test_a_hold_from_before_reasons_whose_head_waited_on_an_error_stays_held(lane, monkeypatch, block_type, placed):
    """Part receipts only: a part held before reasons stored none, and its head may carry a wait's stamp. One that
    waited on a transient error stays held, since releasing it would restart its 24 h retry window in front of the
    owner's later units; one that waited on the live-target conflict goes back. The unit receipt a fresh capture's
    expired wait leaves is ``test_a_fresh_capture_whose_writer_wait_ran_out_is_placed``."""
    lane.held()
    for field in ('hold_reason', 'hold_conflict_subtype'):
        lane.client.rows[lane.result_key]['projection'].pop(field)
    lane.client.rows[lane.result_key].update(projection_blocked_since=CAPTURE_AT, projection_block_type=block_type)
    admit(monkeypatch)
    if not placed:
        assert not unchanged_after_release(lane)
        return
    assert lane.release()
    lane.assign()
    assert_placed(lane)


CONFLICT_PART = {
    'state': 'quarantined',
    'disposition': 'ambiguous_generation',
    'hold_reason': 'conflict',
    'hold_conflict_subtype': 'live_target_not_persisted',
}


@pytest.mark.parametrize('reason', ['poison_head', 'payload_contract'])
def test_a_multipart_unit_with_any_part_held_for_another_reason_stays_held(lane, monkeypatch, reason):
    """The summary names only its first held part; a later part held for another reason keeps the unit held."""
    lane.held()
    later = {**CONFLICT_PART, 'hold_reason': reason, 'hold_conflict_subtype': None}
    lane.client.rows[lane.result_key]['projection_parts'] = {'0': dict(CONFLICT_PART), '1': later}
    admit(monkeypatch)
    assert not unchanged_after_release(lane)
    assert missing_target_placement.releasable_hold(
        {'projection_parts': {'0': CONFLICT_PART, '1': dict(CONFLICT_PART), '2': {'state': 'ready'}}}, CONFLICT_PART
    )


@pytest.mark.parametrize('hold', ['poison_head', 'payload_contract'])
def test_a_unit_hold_from_before_reasons_is_never_taken_or_counted(monkeypatch, hold):
    """A poison head held on its first failure and a payload-contract hold before any part write a unit receipt,
    and before reasons were stored they carried neither a reason nor a stamp. Nothing shows them to be live-target
    conflicts: release leaves them held, and their words never count toward a neighbour's row."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 10.0, 100), ('b', CAPTURE_AT + 20, 10.0, 100)])
    lane.held('a')
    job, _, binding = lane.projector.store.read('b')
    if hold == 'poison_head':
        assert lane.projector._hold_failing_head('b', job, binding, RuntimeError('poison'))
    else:
        item = WorkItem(**{key: job[key] for key in WorkItem.__dataclass_fields__ if key in job})
        policy = ProjectionPolicy.from_dict(job['policy_parts']['projection'])
        lane.projector._quarantine_payload_contract(item, binding, policy, ValueError('contract'))
    receipt = lane.row('b')['projection']
    assert receipt.pop('hold_reason') == hold and 'part_index' not in receipt  # as stored before reasons
    admit(monkeypatch)
    before = deepcopy(lane.client.rows)
    assert not lane.release(unit='b')
    assert lane.client.rows == before
    assert lane.release(unit='a')
    lane.assign('a')
    assert_held(lane, 'placement_scrap', unit='a')
    assert not lane.conversations_of_owner()


def expire_head_wait(lane, error=None):
    """Fail the head, then again past its 24 h retry bound, through ``resolve_failing_head``; switch off."""
    for attempt in range(2):
        failure = error
        if failure is None:
            with pytest.raises(SyncAssignmentConflict) as raised:
                lane.assign()
            failure = raised.value
        job, entry, binding = lane.projector.store.read(lane.segment)
        assert lane.projector.resolve_failing_head(lane.segment, job, entry, binding, failure) is bool(attempt)
        lane.clock['now'] += projection.PROJECTION_HEAD_RETRY_SECONDS + 1
    return failure


@pytest.mark.parametrize('stored', [True, False])
def test_a_fresh_capture_whose_writer_wait_ran_out_is_placed(lane, monkeypatch, stored):
    """A fresh capture's live-target wait is held at its 24 h bound on a unit receipt (``_hold_failing_head``). The
    hold stores the conflict and its subtype, and release places it. A hold from before reasons stored neither, but
    its head keeps the conflict's stamp, and that admits it."""
    lane.client.rows[lane.job_key]['fresh_capture'] = True
    assert expire_head_wait(lane).subtype == 'live_target_not_persisted'
    assert_held(lane, 'live_target_not_persisted')
    receipt = lane.row()['projection']
    assert receipt['hold_reason'] == 'conflict' and 'part_index' not in receipt
    assert lane.row()['projection_block_type'] == 'SyncAssignmentConflict'
    if not stored:
        as_stored_before_reasons(lane, lane.segment)
    admit(monkeypatch)
    assert lane.release()
    lane.assign()
    assert_placed(lane)


def test_a_unit_hold_whose_head_waited_on_another_error_stays_held(lane, monkeypatch):
    """A head that waited on a transient error and then ran out its bound is a poison head on a unit receipt. Before
    reasons it stored none, and its stamp names that error, so release leaves it held."""
    expire_head_wait(lane, TimeoutError())
    assert lane.row()['projection']['hold_reason'] == 'poison_head'
    as_stored_before_reasons(lane, lane.segment)
    assert lane.row()['projection_block_type'] == 'TimeoutError'
    admit(monkeypatch)
    assert not unchanged_after_release(lane)


def as_stored_before_reasons(lane, unit):
    row = lane.row(unit)
    for receipt in (row['projection'], *(row.get('projection_parts') or {}).values()):
        for field in ('hold_reason', 'hold_conflict_subtype'):
            receipt.pop(field, None)


def test_a_chain_held_before_reasons_lands_as_one_listed_row(monkeypatch):
    """A hold from before reasons proves nothing about its words, so a neighbour counts none of them. Release still
    takes each back (it was held per part); one comes back as a scrap with its reason stored, and the chain lands
    as one listed row."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 10.0, 100), ('b', CAPTURE_AT + 20, 10.0, 100)])
    lane.held('a', 'b')
    for unit in ('a', 'b'):
        as_stored_before_reasons(lane, unit)
    admit(monkeypatch)
    assert lane.release(unit='a')
    lane.assign('a')
    assert_held(lane, 'placement_scrap', unit='a')
    assert lane.release(unit='b')
    lane.assign('b')
    placed = lane.row('b')['projection']['conversation_id']
    assert lane.release(unit='a')
    lane.assign('a')
    assert lane.row('a')['projection']['conversation_id'] == placed
    assert set(lane.conversations_of_owner()) == {placed}
    assert not lane.conversations_of_owner()[placed].get('home_hidden')


@pytest.mark.parametrize('order', [('a', 'b'), ('b', 'a')])
@pytest.mark.parametrize('fields', [{'source': 'phone'}, {'source': None, 'client_device_id': None}])
def test_a_member_beside_an_existing_conversation_counts_no_words(monkeypatch, order, fields):
    """A reaches 150 words only with B's. B is 90 s from another conversation, which A is not, so the write would
    refuse B: counting it would leave A a short row for good."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 10.0, 80), ('b', CAPTURE_AT + 100, 10.0, 80)])
    existing(lane, 'other', CAPTURE_AT + 200, CAPTURE_AT + 210, **fields)
    other = deepcopy(lane.client.rows[('users', OWNER, 'conversations', 'other')])
    lane.held('a', 'b')
    admit(monkeypatch)
    for unit in order:
        if lane.release(unit=unit):
            lane.assign(unit)
    assert_held(lane, 'placement_scrap', unit='a')
    assert lane.row('b')['placement_refusal'] == 'placement_near_existing'
    assert lane.conversations_of_owner() == {'other': other}


@pytest.mark.parametrize('order', [('a', 'b'), ('b', 'a')])
def test_a_member_that_will_not_land_breaks_the_chain(monkeypatch, order):
    """A and B (80 words each) are joined only through C, which another conversation keeps held. Without C they are
    243 s apart: two chains of 80 words, both held as scraps."""
    units = [('a', CAPTURE_AT, 1.0, 80), ('c', CAPTURE_AT + 115, 10.0, 50), ('b', CAPTURE_AT + 244, 1.0, 80)]
    lane = build_lane(monkeypatch, units)
    existing(lane, 'phone', CAPTURE_AT + 122, CAPTURE_AT + 123, source='phone')
    phone = deepcopy(lane.client.rows[('users', OWNER, 'conversations', 'phone')])
    lane.held('a', 'c', 'b')
    admit(monkeypatch)
    for unit in order:
        assert lane.release(unit=unit)
        lane.assign(unit)
        assert_held(lane, 'placement_scrap', unit=unit)
    assert not lane.release(unit='c')
    assert lane.row('c')['placement_refusal'] == 'placement_near_existing'
    assert lane.conversations_of_owner() == {'phone': phone}


@pytest.mark.parametrize('kind', ['tombstone', 'soft_deleted'])
def test_a_chain_member_deleted_near_counts_no_words(monkeypatch, kind):
    """A deletion within B's 12 h window but outside A's keeps B held, so A's chain stops at its own 100 words."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 100.0, 100), ('b', CAPTURE_AT + 150, 100.0, 100)])
    created = CAPTURE_AT + 250 + WINDOW - 60
    if kind == 'tombstone':
        tombstone(lane, 'deleted-elsewhere', created, created + 60)
    else:
        existing(lane, 'deleted-elsewhere', created, created + 30, deleted=True)
    lane.held('a', 'b')
    admit(monkeypatch)
    assert lane.release(unit='a')
    lane.assign('a')
    assert_held(lane, 'placement_scrap', unit='a')
    assert not lane.release(unit='b')
    assert lane.row('b')['placement_refusal'] == 'placement_deleted_nearby'
    assert not any(row.get(RUN_FIELD) for row in lane.conversations_of_owner().values())


@pytest.mark.parametrize('kind', ['tombstone', 'soft_deleted'])
def test_a_deletion_near_one_member_leaves_the_others_counted(monkeypatch, kind):
    """Each member's deletion window is its own: a deletion within 12 h of C only keeps C out, and A lands with B."""
    units = [('a', CAPTURE_AT, 100.0, 100), ('b', CAPTURE_AT + 150, 100.0, 60), ('c', CAPTURE_AT + 300, 100.0, 100)]
    lane = build_lane(monkeypatch, units)
    created = CAPTURE_AT + 400 + WINDOW - 60
    if kind == 'tombstone':
        tombstone(lane, 'deleted-elsewhere', created, created + 60)
    else:
        existing(lane, 'deleted-elsewhere', created, created + 30, deleted=True)
    admit(monkeypatch)
    lane.assign('a')
    assert_placed_beside(lane, 'deleted-elsewhere')


@pytest.mark.parametrize('full', ['rows', 'conversations', 'units', 'tombstones'])
def test_a_full_page_around_the_chain_holds_its_units(monkeypatch, full):
    """A page too full to read whole around any unit the chain may count cannot clear that unit."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 100.0, 100), ('b', CAPTURE_AT + 150, 100.0, 100)])
    page = {'rows': 'ROW_PAGE', 'conversations': 'CREATED_PAGE', 'units': 'UNIT_PAGE', 'tombstones': 'TOMBSTONE_PAGE'}[
        full
    ]
    monkeypatch.setattr(reads, page, 2)
    if full == 'rows':
        for index in range(2):  # out of reach of both units
            existing(lane, f'far-{index}', CAPTURE_AT + 500, CAPTURE_AT + 510)
    elif full == 'conversations':  # created in B's deletion window, past A's
        for index in range(2):
            start = CAPTURE_AT + 250 + WINDOW - 60 + index
            existing(lane, f'later-{index}', start, start + 0.5)
    elif full == 'tombstones':  # past both units' windows: only what the page may hide keeps A held
        for index in range(2):
            tombstone(lane, f'later-{index}', CAPTURE_AT + 300 + WINDOW, CAPTURE_AT + 2 * WINDOW)
    admit(monkeypatch)
    lane.assign('a')
    assert_held(lane, f"placement_{'deleted_nearby' if full == 'tombstones' else 'window_full'}", unit='a')


def test_a_chain_is_checked_with_one_read_of_each_kind(monkeypatch):
    """However long the chain, one survey answers for every member, and each transcript is read once at most."""
    lane = build_lane(monkeypatch, SCRAPS)
    calls = []
    for name in READS:
        real = getattr(reads, name)
        monkeypatch.setattr(reads, name, lambda *args, real=real, name=name: calls.append(name) or real(*args))
    admit(monkeypatch)
    lane.assign(UNITS[0])
    assert lane.row(UNITS[0])['projection']['state'] == 'persisted'
    assert sorted(calls) == sorted(set(READS) - {'row'})
    read = [call.args[1] for call in lane.projector.load_result.call_args_list]
    assert len(read) == len(set(read)) == len(UNITS)


def test_a_release_takes_back_only_its_own_unit(monkeypatch):
    """The held scan visits every unit of a chain on its own; one release never adds a chain's worth of work to
    a scan page or its deadline."""
    lane = build_lane(monkeypatch, SCRAPS)
    lane.held(*UNITS)
    admit(monkeypatch)
    released = counted('release', 'released')
    assert lane.release(unit=UNITS[5])
    assert [lane.row(unit)['projection_state'] for unit in UNITS].count('pending') == 1
    assert lane.row(UNITS[5])['projection_state'] == 'pending'
    assert counted('release', 'released') == released + 1


def test_a_refusal_found_on_release_is_counted_once(lane, monkeypatch):
    """Counted after the commit, once: the row notes it, so later scan passes do not count it again; a release
    clears the note."""
    lane.held()  # a live-target hold: nothing counted a placement refusal for it yet
    tombstone(lane, 'deleted-elsewhere', CAPTURE_AT - 3600, CAPTURE_AT + 86400)
    admit(monkeypatch)
    refused = counted('release', 'deleted_nearby')
    assert unchanged_after_release(lane) == {lane.result_key}
    assert lane.row()['placement_refusal'] == 'placement_deleted_nearby'
    assert counted('release', 'deleted_nearby') == refused + 1
    assert not unchanged_after_release(lane)
    assert counted('release', 'deleted_nearby') == refused + 1
    del lane.client.rows[('users', OWNER, 'deleted_conversations', 'deleted-elsewhere')]
    assert lane.release()
    assert lane.row()['placement_refusal'] is None


def test_a_retried_release_counts_only_what_its_committed_attempt_found(lane, monkeypatch):
    """An attempt lost to contention leaves no refusal behind: the deletion it saw is gone by the retry, which
    places the unit and counts only the release."""
    lane.held()
    gone = ('users', OWNER, 'deleted_conversations', 'deleted-elsewhere')
    tombstone(lane, gone[3], CAPTURE_AT - 3600, CAPTURE_AT + 86400)
    admit(monkeypatch)
    store, rows = lane.projector.store, lane.client.rows
    run = store.run

    def contended(operation, **options):
        before = deepcopy(rows)
        run(operation, **options)  # lost: none of its writes land
        rows.clear()
        rows.update({key: value for key, value in before.items() if key != gone})
        return run(operation, **options)

    monkeypatch.setattr(store, 'run', contended)
    refused, released = counted('release', 'deleted_nearby'), counted('release', 'released')
    assert lane.release()
    assert (counted('release', 'deleted_nearby'), counted('release', 'released')) == (refused, released + 1)
    assert lane.row().get('placement_refusal') is None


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
    assert counted('release', 'deleted_nearby') == release  # counted once, by the forward path that stored it


WINDOW = guard.DELETION_WINDOW_SECONDS


@pytest.mark.parametrize(
    'created, deleted',
    [
        (CAPTURE_AT + 1, CAPTURE_AT + 86400),  # began inside the capture
        (CAPTURE_AT - WINDOW, CAPTURE_AT + 86400),  # 12 h before the capture began
        (CAPTURE_AT + DURATION + WINDOW, CAPTURE_AT + 2 * 86400),  # 12 h after it ended
        (CAPTURE_AT - 3600, CAPTURE_AT - 60),  # deleted before the capture: within 12 h all the same
        (CAPTURE_AT - 3600, None),  # no deletion time
    ],
)
def test_any_deletion_within_12_hours_of_the_capture_holds_it(lane, monkeypatch, created, deleted):
    tombstone(lane, 'deleted-elsewhere', created, deleted)
    admit(monkeypatch)
    lane.assign()
    assert_held(lane, 'placement_deleted_nearby')


@pytest.mark.parametrize('created', [CAPTURE_AT - WINDOW - 1, CAPTURE_AT + DURATION + WINDOW + 1])
def test_deletions_further_than_12_hours_do_not_block(lane, monkeypatch, created):
    tombstone(lane, 'deleted-elsewhere', created, created + 60)
    lane.client.rows[('users', OWNER, 'conversations', 'soft-deleted')] = {
        'created_at': moment(created),
        'deleted': True,
    }
    admit(monkeypatch)
    lane.assign()
    assert_placed_beside(lane, 'soft-deleted')


@pytest.mark.parametrize('created', [CAPTURE_AT - WINDOW, CAPTURE_AT + 5, CAPTURE_AT + DURATION + WINDOW])
def test_a_soft_deleted_conversation_within_12_hours_holds_the_unit(lane, monkeypatch, created):
    # Soft-deleted rows write no tombstone: the conversation document itself carries ``deleted``.
    lane.client.rows[('users', OWNER, 'conversations', 'soft-deleted')] = {
        'created_at': moment(created),
        'deleted': True,
    }
    admit(monkeypatch)
    forward, release = counted('forward', 'deleted_nearby'), counted('release', 'deleted_nearby')
    lane.assign()
    assert_held(lane, 'placement_deleted_nearby')
    assert counted('forward', 'deleted_nearby') == forward + 1
    assert not unchanged_after_release(lane)
    assert counted('release', 'deleted_nearby') == release  # counted once, by the forward path that stored it


@pytest.mark.parametrize('start, end', [(-13 * 3600, 5), (-13 * 3600, 0), (DURATION, 13 * 3600 + DURATION)])
def test_a_soft_deleted_conversation_touching_the_unit_holds_it(lane, monkeypatch, start, end):
    # Over 12 h long and created outside the window, its span runs into the capture or meets it at one instant.
    lane.client.rows[('users', OWNER, 'conversations', 'soft-deleted')] = {
        'created_at': moment(CAPTURE_AT - 13 * 3600),
        'started_at': moment(CAPTURE_AT + start),
        'finished_at': moment(CAPTURE_AT + end),
        'deleted': True,
    }
    admit(monkeypatch)
    lane.assign()
    assert_held(lane, 'placement_deleted_nearby')


def test_a_full_page_of_conversations_around_the_capture_holds_it_with_its_own_reason(lane, monkeypatch):
    # None is deleted, but past one page the window cannot be read whole.
    for index in range(reads.CREATED_PAGE):
        lane.client.rows[('users', OWNER, 'conversations', f'other-{index}')] = {
            'created_at': moment(CAPTURE_AT - 3 * 3600 - index)
        }
    admit(monkeypatch)
    forward, release = counted('forward', 'window_full'), counted('release', 'window_full')
    lane.assign()
    assert_held(lane, 'placement_window_full')
    assert counted('forward', 'window_full') == forward + 1
    assert not unchanged_after_release(lane)
    assert counted('release', 'window_full') == release  # counted once, by the forward path that stored it


def test_tombstone_times_are_trusted_from_12_hours_after_their_first_production_deploy():
    deployed = datetime(2026, 10, 9, 15, 3, 9, tzinfo=timezone.utc)
    assert guard.CREATED_AT_TOMBSTONES_DEPLOYED == deployed
    assert guard.TOMBSTONE_CREATED_AT_SINCE == datetime(2026, 10, 10, 3, 3, 9, tzinfo=timezone.utc)


@pytest.mark.parametrize('offset, held', [(-1, True), (0, False)])
def test_a_capture_older_than_stored_tombstone_times_stays_held(monkeypatch, offset, held):
    start = guard.TOMBSTONE_CREATED_AT_SINCE.timestamp() + offset
    lane = build_lane(monkeypatch, [('unit', start, DURATION)])
    admit(monkeypatch)
    lane.assign()
    if held:
        assert_held(lane, 'placement_deleted_nearby')
    else:
        assert_placed(lane)


# Rule 2: another conversation within the grouping gap keeps the unit held


def existing(lane, conversation_id, started, finished, **fields):
    lane.client.rows[('users', OWNER, 'conversations', conversation_id)] = {
        'id': conversation_id,
        'created_at': moment(started),
        'started_at': moment(started),
        'finished_at': moment(finished),
        **fields,
    }


@pytest.mark.parametrize(
    'low, high, held',
    [
        (-60, DURATION + 5, True),  # over the whole capture
        (3, 4, True),
        (-600, -119.9, True),  # assignment would join them
        (DURATION + 119.9, DURATION + 600, True),
        (-600, -120, False),
        (DURATION + 120, DURATION + 600, False),
    ],
)
@pytest.mark.parametrize(
    'fields', [{}, {'has_content': True, 'source': 'phone', 'client_device_id': 'other'}, {'has_content': False}]
)
def test_a_unit_within_the_grouping_gap_of_another_conversation_stays_held(lane, monkeypatch, low, high, held, fields):
    existing(lane, 'other', CAPTURE_AT + low, CAPTURE_AT + high, **fields)
    before_row = deepcopy(lane.client.rows[('users', OWNER, 'conversations', 'other')])
    admit(monkeypatch)
    forward, release = counted('forward', 'near_existing'), counted('release', 'near_existing')
    lane.assign()
    assert lane.conversations_of_owner()['other'] == before_row
    if not held:
        assert_placed_beside(lane, 'other')
        return
    assert_held(lane, 'placement_near_existing')
    assert set(lane.conversations_of_owner()) == {'other'}
    assert counted('forward', 'near_existing') == forward + 1
    assert not unchanged_after_release(lane)
    assert counted('release', 'near_existing') == release  # counted once, by the forward path that stored it


# Rule 3: neighbours group first; a conversation under the Home word minimum is never created

# Twelve one-second pieces of 13 words: 156 words together, a scrap each alone.
SCRAPS = [(f'piece-{index:02d}', CAPTURE_AT + index * 1.5, 1.0, 13) for index in range(12)]


def test_short_adjacent_units_become_one_conversation(monkeypatch):
    lane = build_lane(monkeypatch, SCRAPS)
    units = [unit[0] for unit in SCRAPS]
    lane.held(*units)
    admit(monkeypatch)
    released = counted('release', 'released')
    # The held scan visits each unit on its own; the chain decides where each lands, whatever the order.
    for unit in units:
        assert lane.release(unit=unit)
    assert counted('release', 'released') == released + len(units)
    assert all(lane.row(unit)['projection_state'] == 'pending' for unit in units)
    for unit in units:
        lane.assign(unit)
    owned = lane.conversations_of_owner()
    assert len(owned) == 1
    ((conversation_id, conversation),) = owned.items()
    assert conversation[RUN_FIELD] == RUN
    assert {lane.row(unit)['projection']['conversation_id'] for unit in units} == {conversation_id}


def test_the_scrap_floor_is_the_home_word_minimum():
    from utils.conversations.v3 import word_floor

    assert guard.MIN_HOME_WORDS is word_floor.MIN_HOME_WORDS == 150


@pytest.mark.parametrize('words, held', [(guard.MIN_HOME_WORDS - 1, True), (guard.MIN_HOME_WORDS, False)])
def test_a_lone_unit_under_the_home_word_minimum_stays_held(monkeypatch, words, held):
    lane = build_lane(monkeypatch, [('piece', CAPTURE_AT, DURATION, words)])
    admit(monkeypatch)
    forward = counted('forward', 'scrap')
    lane.assign()
    if not held:
        assert_placed(lane)
        return
    assert_held(lane, 'placement_scrap')
    assert counted('forward', 'scrap') == forward + 1
    # Release counts no words: with no row of this run beside it, a scrap stays held.
    released = counted('release', 'scrap')
    assert not unchanged_after_release(lane)
    assert counted('release', 'scrap') == released  # counted once, by the forward path that stored it


def test_words_not_audio_length_decide_a_scrap(monkeypatch):
    lane = build_lane(monkeypatch, [('quiet', CAPTURE_AT, 110.0, 40)])
    admit(monkeypatch)
    lane.assign()
    assert_held(lane, 'placement_scrap')


def test_a_scrap_beyond_the_grouping_gap_stays_held(monkeypatch):
    lane = build_lane(monkeypatch, [('piece', CAPTURE_AT, 1.0, 20), ('far', CAPTURE_AT + 200, 20.0)])
    lane.held('piece', 'far')
    admit(monkeypatch)
    assert lane.release(unit='piece') and lane.release(unit='far')
    lane.assign('piece')
    lane.assign('far')
    assert_held(lane, 'placement_scrap', unit='piece')
    assert lane.row('far')['projection']['state'] == 'persisted'
    assert not lane.release(unit='piece')  # that row is not beside it


@pytest.mark.parametrize('why', ['unreadable', 'held_for_good'])
def test_a_member_that_cannot_land_never_bridges(monkeypatch, why):
    """SECOND joins FIRST to THIRD (130 s past FIRST, 115 s past SECOND). When SECOND will not land, because its
    words cannot be read or it is held for good, it counts nothing and the chain breaks there: FIRST holds 100
    words alone."""
    units = [
        ('first', CAPTURE_AT, 10.0, 100),
        ('second', CAPTURE_AT + 15, 10.0, 100),
        ('third', CAPTURE_AT + 140, 10.0, 100),
    ]
    lane = build_lane(monkeypatch, units)
    lane.held('first', 'second', 'third')
    if why == 'unreadable':  # its committed result is read all the same, here unsuccessfully
        load = lane.projector.load_result.side_effect
        lane.projector.load_result.side_effect = lambda work, uri: (
            (_ for _ in ()).throw(TimeoutError()) if uri.endswith('-second') else load(work, uri)
        )
    else:
        lane.row('second')['projection'].update(hold_reason='poison_head', hold_conflict_subtype=None)
    admit(monkeypatch)
    assert lane.release(unit='first')
    lane.projector.load_result.reset_mock()
    lane.assign('first')
    assert_held(lane, 'placement_scrap', unit='first')
    # A member the chain never reaches is never read.
    assert not any(call.args[1].endswith('-third') for call in lane.projector.load_result.call_args_list)


def test_a_landed_member_counts_as_it_did_before_it_landed(monkeypatch):
    """Release order changes nothing: PLACED lands first, and the pieces before it still find the same chain, so
    FIRST lands 190 s away, BESIDE bridges them, and every piece ends in one conversation."""
    units = [
        ('first', CAPTURE_AT, 10.0, 100),
        ('beside', CAPTURE_AT + 100, 10.0, 10),
        ('placed', CAPTURE_AT + 200, 10.0, 160),
    ]
    lane = build_lane(monkeypatch, units)
    lane.held('first', 'beside', 'placed')
    admit(monkeypatch)
    for unit in ('placed', 'first', 'beside'):
        assert lane.release(unit=unit)
        lane.assign(unit)
    live = {key: row for key, row in lane.conversations_of_owner().items() if not row.get('deleted')}
    ((conversation_id, row),) = live.items()
    assert words_of(row) == 270
    # A merge's donor redirects; the receipt still names the row its words went to.
    for unit in ('first', 'placed'):
        landed = lane.conversations_of_owner()[lane.row(unit)['projection']['conversation_id']]
        assert conversation_id in (landed['id'], landed.get('sync_merged_into'))


@pytest.mark.parametrize('unit', ['first', 'second', 'third'])
def test_a_chain_reaches_through_its_members(monkeypatch, unit):
    """THIRD is 190 s past FIRST but 90 s past SECOND, which is 90 s past FIRST. From either end the chain grows
    through SECOND; SECOND itself, in the middle, needs the neighbours on both sides."""
    units = [
        ('first', CAPTURE_AT, 10.0, 70),
        ('second', CAPTURE_AT + 100, 10.0, 20),
        ('third', CAPTURE_AT + 200, 10.0, 60),
    ]
    lane = build_lane(monkeypatch, units)
    lane.held('first', 'second', 'third')
    admit(monkeypatch)
    assert lane.release(unit=unit)
    lane.assign(unit)
    assert lane.row(unit)['projection']['state'] == 'persisted'


def test_a_run_of_neighbours_counts_only_within_its_reach(monkeypatch):
    """Pieces 100 s apart with 10 words each never hold 150 within ``REACH_SECONDS``, however long the chain, and
    from no piece of it does the chain look longer."""
    units = [(f'piece-{index:02d}', CAPTURE_AT + index * 100, 10.0, 10) for index in range(20)]
    lane = build_lane(monkeypatch, units)
    admit(monkeypatch)
    for unit, *_ in units:
        lane.assign(unit)
        assert_held(lane, 'placement_scrap', unit=unit)


@pytest.mark.parametrize('order', [('a', 'b'), ('b', 'a')])
@pytest.mark.parametrize(
    'why, subtype',
    [
        ('untrusted', 'placement_unclear'),
        ('locked', 'placement_unclear'),
        ('other_source', 'placement_unclear'),
        ('other_device', 'placement_unclear'),
        ('twice', 'placement_unclear'),
        ('long', 'placement_unclear'),
        ('no_releases_left', None),
        ('privacy', None),
        ('operator_redrive', None),
        ('recovering', None),
        ('other_policy', None),
        ('target_persisted', None),
        ('target_deleted', None),
    ],
)
def test_an_unclear_neighbour_is_never_counted(monkeypatch, order, why, subtype):
    """A (80 words) needs B's. B will not land, or not in A's conversation, so neither does A, in either order."""
    start = CAPTURE_AT + (3 if why == 'twice' else 20)
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 10.0, 80), ('b', start, 130.0 if why == 'long' else 10.0, 80)])
    job = lane.client.rows[(NAMESPACE + '_jobs', 'b')]
    if why == 'untrusted':
        job['capture_time_trust'] = 'untrusted'
    elif why == 'locked':
        job['projection_binding']['is_locked'] = True
    elif why == 'other_source':
        job['projection_binding']['source'] = 'phone'
    elif why == 'other_device':
        job['projection_binding']['client_device_id'] = 'other'
    elif why.startswith('target'):
        job['projection_binding']['target_conversation_id'] = 'b-target'
    lane.held('a', 'b')
    if why == 'no_releases_left':
        lane.row('b')['projection_release_attempts'] = 3
    elif why == 'privacy':
        lane.row('b')['projection_privacy_refusal'] = {'reason': 'account'}
    elif why == 'operator_redrive':
        job[OPERATOR_INTENTS[0]] = {'state': 'pending'}
    elif why == 'recovering':
        job['recovery_state'] = 'redriving'
    elif why == 'other_policy':
        job['policy_parts'] = {'projection': ProjectionPolicy().to_dict()}
    elif why == 'target_persisted':  # far away, so only B's own target rule can refuse it
        existing(lane, 'b-target', CAPTURE_AT + 86400, CAPTURE_AT + 86410)
    elif why == 'target_deleted':
        tombstone(lane, 'b-target', CAPTURE_AT + 86400, CAPTURE_AT + 86500)
    admit(monkeypatch)
    for _ in range(2):
        for unit in order:
            if lane.release(unit=unit):
                lane.assign(unit)
    assert_held(lane, unit='a')
    assert lane.row('b')['projection']['state'] == 'quarantined'
    assert not any(row.get(RUN_FIELD) for row in lane.conversations_of_owner().values())
    if subtype:
        assert lane.row('b')['placement_refusal'] == subtype


def test_speech_not_audio_links_a_neighbour(monkeypatch):
    """A's audio ends 90 s before B, its last word 180 s before: the write keeps them apart, so the count does."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 100.0, 80), ('b', CAPTURE_AT + 190, 10.0, 80)])
    for index, word in enumerate(lane.payloads['gs://synthetic/result-a']['words']):
        word['timestamp'] = [index * 0.1, index * 0.1 + 0.05]
    lane.held('a', 'b')
    admit(monkeypatch)
    for unit in ('a', 'b'):
        assert lane.release(unit=unit)
        lane.assign(unit)
        assert_held(lane, 'placement_scrap', unit=unit)


@pytest.mark.parametrize('rich, far', [(8, 0), (0, 8)])
def test_words_past_the_reach_do_not_lift_a_piece_that_cannot_count_them(monkeypatch, rich, far):
    """RICH lies 800 s from the far piece, either side, linked by pieces of 5 words. A piece within
    ``REACH_SECONDS`` of it lands; the far one would be lifted by a run that does not hold it."""
    units = [(f'u{index}', CAPTURE_AT + index * 100, 10.0, 160 if index == rich else 5) for index in range(9)]
    lane = build_lane(monkeypatch, units)
    lane.held(*(unit[0] for unit in units))
    admit(monkeypatch)
    for index in (far, 4):
        assert lane.release(unit=f'u{index}')
        lane.assign(f'u{index}')
    assert_held(lane, 'placement_scrap', unit=f'u{far}')
    assert lane.row('u4')['projection']['state'] == 'persisted'


def test_a_landed_neighbour_whose_row_is_gone_is_not_counted(monkeypatch):
    """An operator undo deletes the run's row and writes no tombstone. Its pieces stay persisted and land nowhere."""
    units = [('a', CAPTURE_AT, 10.0, 80), ('b', CAPTURE_AT + 20, 10.0, 80), ('c', CAPTURE_AT + 40, 10.0, 80)]
    lane = build_lane(monkeypatch, [('earlier', CAPTURE_AT - 400, 10.0), *units])
    admit(monkeypatch)
    for unit in ('earlier', 'a', 'b'):
        lane.assign(unit)
    earlier, conversation_id = (lane.row(unit)['projection']['conversation_id'] for unit in ('earlier', 'b'))
    lane.client.rows.pop(('users', OWNER, 'conversations', conversation_id))
    lane.assign('c')
    assert_held(lane, 'placement_scrap', unit='c')
    assert set(lane.conversations_of_owner()) == {earlier}


def test_a_unit_without_a_result_is_no_neighbour(monkeypatch):
    """The same audio committed with no words is no copy of this speech."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 10.0, 160), ('b', CAPTURE_AT + 1, 10.0)])
    lane.client.rows[(NAMESPACE + '_jobs', 'b')]['result'] = {'outcome': 'empty'}
    admit(monkeypatch)
    lane.assign('a')
    assert lane.row('a')['projection']['state'] == 'persisted'


def test_neighbours_on_the_far_side_of_an_end_are_not_counted(monkeypatch):
    """The owner pressed End between A and B, so assignment keeps them apart and neither reaches the minimum."""
    from utils.conversations.v3 import manual_cuts

    end = moment(CAPTURE_AT + 15)
    monkeypatch.setattr(
        manual_cuts,
        'ends_around',
        lambda uid, incoming, **_: (end, None) if incoming['started_at'] >= end else (None, end),
    )
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 10.0, 80), ('b', CAPTURE_AT + 20, 10.0, 80)])
    admit(monkeypatch)
    for unit in ('a', 'b'):
        lane.assign(unit)
        assert_held(lane, 'placement_scrap', unit=unit)


@pytest.mark.parametrize('words, placed', [(guard.MIN_HOME_WORDS, True), (guard.MIN_HOME_WORDS - 1, False)])
def test_a_piece_of_no_length_counts_like_any_other(monkeypatch, words, placed):
    """Its speech is one instant; it links to what lies within the gap of that instant."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 10.0, words - 1), ('instant', CAPTURE_AT + 100, 10.0, 1)])
    lane.payloads['gs://synthetic/result-instant']['words'][0]['timestamp'] = [0.0, 0.0]
    lane.held('a', 'instant')
    admit(monkeypatch)
    for unit in ('instant', 'a'):
        assert lane.release(unit=unit)
        lane.assign(unit)
        if not placed:
            assert_held(lane, 'placement_scrap', unit=unit)
    if placed:
        assert words_of(assert_one_conversation(lane, ['a', 'instant'])) == words


def lives_in(lane, conversation_id):
    """The live row a receipt's conversation is, or was merged into; None when its words are in no live row."""
    rows = lane.conversations_of_owner()
    row = rows.get(conversation_id)
    while row is not None and row.get('sync_merged_into'):
        row = rows.get(row['sync_merged_into'])
    return None if row is None or row.get('deleted') else row


@pytest.mark.parametrize('seed', range(25))
def test_whatever_the_layout_and_order_a_piece_lands_in_a_full_conversation_or_stays_held(monkeypatch, seed):
    """The count and the write are one decision: with no short row ever left, every landed piece's words in exactly
    one live row, and no held piece's words in any."""
    rng = random.Random(seed)
    at, units = CAPTURE_AT, []
    for index in range(rng.randint(4, 9)):
        length = rng.choice([0.5, 5.0, 45.0, 60.0])
        units.append((f'u{index}', at, length, rng.choice([1, 10, 40, 75, 160])))
        at += length + rng.choice([0, 30, 90, 118, 119.5, 120, 121, 300])
    lane = build_lane(monkeypatch, units)
    names = [unit[0] for unit in units]
    for name in names:
        if rng.random() < 0.15:
            job = lane.client.rows[(NAMESPACE + '_jobs', name)]
            job.update(rng.choice([{'capture_time_trust': 'untrusted'}, {'duration_seconds': 121.0}]))
    lane.held(*names)
    if rng.random() < 0.5:
        start = rng.uniform(CAPTURE_AT - 100, at)
        existing(lane, 'phone', start, start + 5, source='phone')
    admit(monkeypatch)
    for _ in range(4):
        rng.shuffle(names)
        for name in names:
            if lane.release(unit=name):
                lane.assign(name)
    rows = {key: row for key, row in lane.conversations_of_owner().items() if row.get(RUN_FIELD)}
    live = [row for row in rows.values() if not row.get('deleted')]
    assert all(words_of(row) >= guard.MIN_HOME_WORDS and listed_on_home(row) for row in live)
    landed = [unit for unit in units if lane.row(unit[0])['projection']['state'] == 'persisted']
    for unit in landed:
        assert lives_in(lane, lane.row(unit[0])['projection']['conversation_id'])[RUN_FIELD] == RUN
    assert sum(words_of(row) for row in live) == sum(unit[3] for unit in landed)


def merged_rows(monkeypatch):
    """Two rows of this run, 190 s apart, that this run's bridge merged into one; LATE waits 90 s past them."""
    units = [
        ('first', CAPTURE_AT, 10.0, 160),
        ('bridge', CAPTURE_AT + 100, 10.0, 20),
        ('last', CAPTURE_AT + 200, 10.0, 160),
        ('late', CAPTURE_AT + 300, 10.0, 40),
    ]
    lane = build_lane(monkeypatch, units)
    lane.held('first', 'bridge', 'last', 'late')
    admit(monkeypatch)
    for unit in ('first', 'last', 'bridge'):
        assert lane.release(unit=unit)
        lane.assign(unit)
    rows = lane.conversations_of_owner()
    (donor,) = (key for key, row in rows.items() if row.get('deleted'))
    return (
        lane,
        ('users', OWNER, 'conversations', donor),
        ('users', OWNER, 'conversations', rows[donor]['sync_merged_into']),
    )


@pytest.mark.parametrize(
    'change, lands',
    [
        ('none', True),
        ('donor_not_of_this_run', False),  # an ordinary sync merge, a record merge
        ('donor_names_no_survivor', False),  # a smart-merge donor, or the user's own deletion
        ('survivor_not_of_this_run', False),
        ('survivor_deleted_by_the_user', False),
        ('survivor_hard_deleted_by_the_user', False),
    ],
)
def test_only_a_row_this_run_absorbed_into_its_own_live_row_is_no_deletion(monkeypatch, change, lands):
    lane, donor, survivor = merged_rows(monkeypatch)
    rows = lane.client.rows
    if change == 'donor_not_of_this_run':
        rows[donor].pop(RUN_FIELD)
    elif change == 'donor_names_no_survivor':
        rows[donor].pop('sync_merged_into')
    elif change == 'survivor_not_of_this_run':
        far = moment(CAPTURE_AT + 20 * 86400)  # far, so only the deletion rule can refuse
        rows[survivor].update({RUN_FIELD: 'pilot-0', 'created_at': far, 'started_at': far, 'finished_at': far})
    elif change == 'survivor_deleted_by_the_user':
        rows[survivor]['deleted'] = True
    elif change == 'survivor_hard_deleted_by_the_user':
        rows.pop(survivor)
    released = lane.release(unit='late')
    assert released is lands
    if lands:
        lane.assign('late')
        assert words_of(rows[survivor]) == 380
    else:
        assert lane.row('late')['placement_refusal'] == 'placement_deleted_nearby'


def test_a_deletion_anywhere_along_this_runs_merges_wins(monkeypatch):
    """A row this run absorbed, whose survivor it absorbed in turn: the last row decides."""
    lane, donor, survivor = merged_rows(monkeypatch)
    rows = lane.client.rows
    final = ('users', OWNER, 'conversations', 'final')
    rows[final] = {**deepcopy(rows[survivor]), 'id': 'final'}
    rows[survivor].update(deleted=True, sync_merged_into='final')
    view = missing_target_placement._survey(lane.projector.store, lane.client.rows[(NAMESPACE + '_jobs', 'late')], RUN)
    assert view.deletions == []
    far = moment(CAPTURE_AT + 20 * 86400)  # outside every page, the survivor is read by id
    rows[final].update(created_at=far, started_at=far, finished_at=far)
    view = missing_target_placement._survey(lane.projector.store, lane.client.rows[(NAMESPACE + '_jobs', 'late')], RUN)
    assert view.deletions == []
    rows[final]['deleted'] = True
    view = missing_target_placement._survey(lane.projector.store, lane.client.rows[(NAMESPACE + '_jobs', 'late')], RUN)
    assert {row['id'] for row in view.deletions} == {donor[3], survivor[3]}
    rows[survivor]['sync_merged_into'] = donor[3]  # a loop names no live row
    rows[donor]['sync_merged_into'] = survivor[3]
    assert not lane.release(unit='late')


def test_a_chunk_deleted_mid_run_never_comes_back(monkeypatch):
    """The user deletes the half-built row: its words stay gone, and the pieces still held stay held."""
    lane = build_lane(monkeypatch, SCRAPS)
    lane.held(*UNITS)
    admit(monkeypatch)
    for unit in UNITS[:4]:
        assert lane.release(unit=unit)
        lane.assign(unit)
    ((conversation_id, row),) = lane.conversations_of_owner().items()
    lane.client.rows.pop(('users', OWNER, 'conversations', conversation_id))
    tombstone(lane, conversation_id, row['created_at'].timestamp(), lane.clock['now'])
    for unit in UNITS[4:]:
        assert not lane.release(unit=unit)
        assert lane.row(unit)['placement_refusal'] == 'placement_deleted_nearby'
    assert not lane.conversations_of_owner()


def member_item(lane, unit):
    job, _, binding = lane.projector.store.read(unit)
    item = WorkItem(**{key: job[key] for key in WorkItem.__dataclass_fields__ if key in job})
    policy = ProjectionPolicy.from_dict(job['policy_parts']['projection'])
    return item, binding, policy, lane.payloads[job['result']['result_uri']]


def test_a_record_origin_member_counts_no_words(monkeypatch):
    """Release never takes a record-origin unit back (``admits``), so its 100 words never reach U's row."""
    lane = build_lane(monkeypatch, [('record', CAPTURE_AT, 10.0, 100), ('u', CAPTURE_AT + 20, 10.0, 60)])
    lane.held('record', 'u')
    key = (NAMESPACE + '_jobs', 'record')
    lane.client.rows[key]['projection_binding'].update(record_origin=True, partial_record=True)
    assert lane.projector.store.read('record')[2].record_origin
    admit(monkeypatch)
    assert not lane.release(unit='record')
    assert lane.release(unit='u')
    lane.assign('u')
    assert_held(lane, 'placement_scrap', unit='u')
    assert not lane.conversations_of_owner()


@pytest.mark.parametrize('serving, placed', [(True, False), (False, True)])
def test_a_member_counts_only_the_words_its_row_would_receive(monkeypatch, serving, placed):
    """A has 149 words; its neighbour's only word is a silence marker. Where sync admission drops the marker, the
    neighbour brings nothing and A stays a scrap; where admission keeps it, the row would hold it, and A lands with
    150."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 10.0, 149), ('marker', CAPTURE_AT + 15, 10.0, 1)])
    lane.payloads['gs://synthetic/result-marker']['words'] = [{'word': '[silence]', 'timestamp': [1.0, 2.0]}]
    lane.held('a', 'marker')
    if serving:
        monkeypatch.setenv(MEDIA_NOISE, 'shadow')
        monkeypatch.setenv(MEDIA_NOISE + '_SERVE_PERCENT', '100')
    admit(monkeypatch)
    assert lane.release(unit='a')
    lane.assign('a')
    if placed:
        assert lane.row('a')['projection']['state'] == 'persisted'
    else:
        assert_held(lane, 'placement_scrap', unit='a')


def test_a_member_admission_empties_never_bridges(monkeypatch):
    """MARKER lies between A and B, 130 s apart. Once admission drops its only word it makes no row
    (``persist_empty``), so it joins A to nothing, and A's 100 words stay held."""
    units = [
        ('a', CAPTURE_AT, 10.0, 100),
        ('marker', CAPTURE_AT + 70, 10.0, 1),
        ('b', CAPTURE_AT + 140, 10.0, 100),
    ]
    lane = build_lane(monkeypatch, units)
    lane.payloads['gs://synthetic/result-marker']['words'] = [{'word': '[silence]', 'timestamp': [1.0, 2.0]}]
    monkeypatch.setenv(MEDIA_NOISE, 'shadow')
    monkeypatch.setenv(MEDIA_NOISE + '_SERVE_PERCENT', '100')
    admit(monkeypatch)
    lane.assign('a')
    assert_held(lane, 'placement_scrap', unit='a')


LOOP = 'Увидимся завтра ровно в полдень.'
CREDIT = 'Thanks for watching!'


def voiced(sentences, seconds=2.0):
    """``(speech spans, turns, words)`` of one sentence per turn, a new voice each."""
    spans = [(index * seconds, index * seconds + seconds - 0.5) for index in range(len(sentences))]
    turns = [{'start': low, 'end': high, 'speaker': f'v{index}'} for index, (low, high) in enumerate(spans)]
    words = []
    for (low, high), sentence in zip(spans, sentences):
        tokens = sentence.split()
        step = (high - low) / len(tokens)
        words += [
            {'word': token, 'timestamp': [low + n * step, low + (n + 0.9) * step]} for n, token in enumerate(tokens)
        ]
    return [{'start': 0.0, 'end': 10.0}], turns, words


@pytest.mark.parametrize(
    'case, expected',
    [
        ('marker_served', []),
        ('marker_shadow', [1]),
        ('marker_off', [1]),
        # One sentence from three voices: the third is the run the quality guards drop. No turn covers it, so only the
        # unit's own label policy keeps it a segment of its own.
        ('repeated_run', [10]),
        ('recovery_credit', [3]),
    ],
)
def test_a_member_is_counted_as_build_incoming_builds_it(monkeypatch, case, expected):
    """Its span and words equal those ``build_incoming`` gives the row it would start."""
    lane = build_lane(monkeypatch, [('m', CAPTURE_AT, 10.0, 5), ('u', CAPTURE_AT + 20, 10.0)])
    payload = lane.payloads['gs://synthetic/result-m']
    if case.startswith('marker'):
        payload['words'] = [{'word': '[silence]', 'timestamp': [1.0, 2.0]}]
        if case != 'marker_off':
            monkeypatch.setenv(MEDIA_NOISE, 'shadow')
        if case == 'marker_served':
            monkeypatch.setenv(MEDIA_NOISE + '_SERVE_PERCENT', '100')
    elif case == 'repeated_run':
        monkeypatch.setenv('CONVERSATIONS_V3_QUALITY_GUARDS', 'true')
        job = lane.client.rows[lane.job_key]
        job['policy_parts']['projection'] = ProjectionPolicy(
            require_live_target=True, authoritative_labels=True
        ).to_dict()
        payload['speech_spans'], payload['diarization']['turns'], payload['words'] = voiced([LOOP] * 3)
        payload['diarization']['turns'].pop()
    elif case == 'recovery_credit':
        monkeypatch.setenv('CONVERSATIONS_V3_QUALITY_GUARDS', 'true')
        _, _, payload['words'] = voiced(['See you tomorrow.', CREDIT], seconds=5.0)
        payload.update(recovery_version=1, speech_spans=[{'start': 0.0, 'end': 4.5}], speech_seconds=4.5)
        for word in payload['words']:
            word['speaker'] = 'SPEAKER_00' if word['timestamp'][0] < 5 else 'SPEAKER_01'
    admit(monkeypatch)
    item, binding, policy, payload = member_item(lane, 'm')
    rows = [
        projection.build_incoming(part, binding, deepcopy(part_payload), batch_segment_id='m', policy=policy)
        for part, part_payload in projection_parts.split_result(item, deepcopy(payload))
        if part_payload['words']
    ]
    built = [
        (row['started_at'], row['finished_at'], guard.segment_words(row['transcript_segments']))
        for row in rows
        if row['transcript_segments']  # an empty one is never assigned (``persist_empty``)
    ]
    assert [words for *_, words in built] == expected
    job = lane.client.rows[(NAMESPACE + '_jobs', 'u')]
    speech = missing_target_placement._neighbour_speech(
        lane.projector, missing_target_placement._survey(lane.projector.store, job, RUN)
    )
    found = speech({'segment_id': 'm'})
    assert [found] == (built or [(found[0], found[1], 0)])


@pytest.mark.parametrize('gap, joined', [(119.0, True), (120.0, False)])
def test_a_scrap_joins_this_runs_row_only_under_the_grouping_gap(monkeypatch, gap, joined):
    """Assignment starts a new conversation at a gap of 120 s, so a scrap exactly that far from the run's row
    takes the scrap rule."""
    lane = build_lane(monkeypatch, [('row', CAPTURE_AT, 10.0, 160), ('u', CAPTURE_AT + 10 + gap, 10.0, 60)])
    lane.payloads['gs://synthetic/result-row']['words'][-1]['timestamp'][1] = 10.0  # the row ends with the unit
    admit(monkeypatch)
    lane.assign('row')
    lane.assign('u')
    if joined:
        assert_one_conversation(lane, ['row', 'u'])
    else:
        assert_held(lane, 'placement_scrap', unit='u')


@pytest.mark.parametrize('gap, joined', [(119.0, True), (120.0, False)])
@pytest.mark.parametrize('unit', ['a', 'b'])
def test_a_gap_of_120_seconds_breaks_the_chain(monkeypatch, gap, joined, unit):
    """A and B (100 words each) are linked only through C, held for good. Without C, the gap from A's end to B's
    start decides, seen from either side: under ``CONTINUE_GAP_SECONDS`` one chain, at exactly 120 s two."""
    units = [('a', CAPTURE_AT, 10.0, 100), ('c', CAPTURE_AT + 10, 110.0, 100), ('b', CAPTURE_AT + 10 + gap, 10.0, 100)]
    lane = build_lane(monkeypatch, units)
    for name in ('a', 'b'):  # speech ends exactly with its unit
        lane.payloads[f'gs://synthetic/result-{name}']['words'][-1]['timestamp'][1] = 10.0
    lane.held('a', 'c', 'b')
    lane.row('c')['projection'].update(hold_reason='poison_head', hold_conflict_subtype=None)
    admit(monkeypatch)
    assert lane.release(unit=unit)
    lane.assign(unit)
    if joined:
        assert lane.row(unit)['projection']['state'] == 'persisted'
    else:
        assert_held(lane, 'placement_scrap', unit=unit)


@pytest.mark.parametrize('beyond, joined', [(0, False), (1, True)])
@pytest.mark.parametrize('side', ['after', 'before'])
def test_a_members_deletion_window_includes_its_12_hour_edges(monkeypatch, side, beyond, joined):
    """A deletion created exactly 12 h after the member's end, or before its start, keeps the member out; one second
    further does not. Either way it lies outside the unit's own window."""
    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 100.0, 100), ('b', CAPTURE_AT + 150, 100.0, 100)])
    if side == 'after':
        unit, created = 'a', CAPTURE_AT + 250 + WINDOW + beyond
    else:
        unit, created = 'b', CAPTURE_AT - WINDOW - beyond
    tombstone(lane, 'deleted-elsewhere', created, created + 60)
    lane.held('a', 'b')
    admit(monkeypatch)
    assert lane.release(unit=unit)
    lane.assign(unit)
    if joined:
        assert lane.row(unit)['projection']['state'] == 'persisted'
    else:
        assert_held(lane, 'placement_scrap', unit=unit)


@pytest.mark.parametrize('offset, joined', [(-1, False), (0, True)])
def test_a_member_captured_before_tombstones_stored_their_times_never_lands(monkeypatch, offset, joined):
    """Deletions near a capture before ``TOMBSTONE_CREATED_AT_SINCE`` cannot be ruled out, so such a member never
    lands beside a later unit; one captured at the cutoff does."""
    since = guard.TOMBSTONE_CREATED_AT_SINCE.timestamp()
    lane = build_lane(monkeypatch, [('early', since + offset, 10.0, 100), ('a', since + 60, 10.0, 100)])
    lane.held('early', 'a')
    admit(monkeypatch)
    assert lane.release(unit='a')
    lane.assign('a')
    if joined:
        assert lane.row('a')['projection']['state'] == 'persisted'
    else:
        assert_held(lane, 'placement_scrap', unit='a')


def words_of(row):
    return guard.segment_words(
        conversations.decode_transcript_segments_verified(OWNER, row['transcript_segments'], True)
    )


def listed_on_home(row):
    """Home's own reader predicate (the default list hides ``home_hidden``) and its indexed bit agree."""
    listed = conversations.is_visible_conversation(row, presentation=True, hide_home=True)
    assert row['home_list_visible'] is listed
    return listed


def assert_one_conversation(lane, units):
    """Every unit of the chain in one conversation of this run, none left held beside it."""
    ((conversation_id, conversation),) = lane.conversations_of_owner().items()
    assert conversation[RUN_FIELD] == RUN
    for unit in units:
        assert lane.row(unit)['projection']['conversation_id'] == conversation_id
        assert not lane.client.rows[(NAMESPACE + '_jobs', unit)].get('recovery_state')
    return conversation


UNITS = [unit[0] for unit in SCRAPS]
# The held scan walks results by document name; segment ids are hashes, so its order is not capture order.
ORDERS = [[*range(5, 12), *range(5)], [11, 0, 6, 3, 9, 1, 10, 4, 7, 2, 8, 5]]


def test_a_chain_released_middle_first_lands_as_one_listed_conversation(monkeypatch):
    lane = build_lane(monkeypatch, SCRAPS)
    lane.held(*UNITS)
    admit(monkeypatch)
    # The scan reaches the middle of the chain first; each unit goes back on its own visit.
    for unit in UNITS[5:] + UNITS[:5]:
        assert lane.release(unit=unit)
    for unit in UNITS[5:] + UNITS[:5]:
        lane.assign(unit)
    conversation = assert_one_conversation(lane, UNITS)
    assert words_of(conversation) == 156 and listed_on_home(conversation)


@pytest.mark.parametrize('order', ORDERS)
def test_a_chain_lands_as_one_conversation_whatever_order_its_units_release_in(monkeypatch, order):
    lane = build_lane(monkeypatch, SCRAPS)
    lane.held(*UNITS)
    admit(monkeypatch)
    for index in order:
        assert lane.release(unit=UNITS[index])
        lane.assign(UNITS[index])
        (row,) = lane.conversations_of_owner().values()
        # Home lists the row only once it holds the minimum, however far its chain has landed.
        assert listed_on_home(row) is (words_of(row) >= guard.MIN_HOME_WORDS)
    conversation = assert_one_conversation(lane, UNITS)
    assert words_of(conversation) == 156 and listed_on_home(conversation)


def test_a_chain_under_the_minimum_stays_held_whatever_order_its_units_release_in(monkeypatch):
    short = SCRAPS[:11]  # 143 words
    lane = build_lane(monkeypatch, short)
    lane.held(*UNITS[:11])
    admit(monkeypatch)
    for index in (5, 0, 10, 3, 8, 1, 9, 4, 7, 2, 6):
        assert lane.release(unit=UNITS[index])
        lane.assign(UNITS[index])
        assert_held(lane, 'placement_scrap', unit=UNITS[index])
    assert not lane.conversations_of_owner()


def test_a_placed_conversation_stays_off_home_until_it_holds_the_minimum(monkeypatch):
    lane = build_lane(monkeypatch, SCRAPS)
    admit(monkeypatch)
    for count, unit in enumerate(UNITS, 1):
        lane.assign(unit)
        (row,) = lane.conversations_of_owner().values()
        short = count * 13 < guard.MIN_HOME_WORDS
        assert row.get('home_hidden') is short
        assert row.get('home_hidden_reason') == ('below_word_minimum' if short else None)
        assert listed_on_home(row) is not short


@pytest.mark.parametrize('edit', [{'user_title': 'Renamed'}, {'starred': True}])
def test_a_scrap_beside_a_conversation_the_user_edited_stays_held(monkeypatch, edit):
    lane = build_lane(monkeypatch, SCRAPS)
    admit(monkeypatch)
    for unit in UNITS[:6]:
        lane.assign(unit)
    (conversation_id,) = lane.conversations_of_owner()
    key = ('users', OWNER, 'conversations', conversation_id)
    lane.client.rows[key].update(edit)
    edited = deepcopy(lane.client.rows[key])
    for unit in UNITS[6:]:
        lane.assign(unit)
        assert_held(lane, 'placement_near_existing', unit=unit)
    assert set(lane.conversations_of_owner()) == {conversation_id}
    assert lane.client.rows[key] == edited
    for unit in UNITS[6:]:
        assert not lane.release(unit=unit)


def test_a_held_scrap_joins_this_runs_row_once_one_lands_beside_it(monkeypatch):
    lane = build_lane(monkeypatch, SCRAPS)
    early, late = UNITS[:5], UNITS[5:]
    for unit in late:  # still being transcribed
        lane.client.rows[(NAMESPACE + '_jobs', unit)]['state'] = 'running'
    admit(monkeypatch)
    for unit in early:
        lane.assign(unit)
        assert_held(lane, 'placement_scrap', unit=unit)  # 65 words is all the chain has so far
    refused = counted('release', 'scrap')
    assert not lane.release(unit=early[0])
    assert counted('release', 'scrap') == refused  # the forward path counted it
    for unit in late:
        lane.client.rows[(NAMESPACE + '_jobs', unit)]['state'] = 'committed'
    for unit in late:
        lane.assign(unit)  # the held scraps count toward the chain: 156 words
    (row,) = lane.conversations_of_owner().values()
    assert words_of(row) == 91 and not listed_on_home(row)
    for unit in early:  # this run's row is beside each now
        assert lane.release(unit=unit)
    for unit in early:
        lane.assign(unit)
    conversation = assert_one_conversation(lane, UNITS)
    assert words_of(conversation) == 156 and listed_on_home(conversation)


def test_chain_members_held_for_good_count_no_words(monkeypatch):
    """A member held for a reason release never takes back never lands, so its words never reach the row."""
    lane = build_lane(monkeypatch, SCRAPS)
    lane.held(*UNITS)
    for unit in UNITS[6:]:
        lane.row(unit)['projection'].update(hold_reason='poison_head', hold_conflict_subtype=None)
    admit(monkeypatch)
    assert lane.release(unit=UNITS[0])
    lane.assign(UNITS[0])  # 13 + 5 x 13 words of live-target holds; the 6 poison-held members add nothing
    assert_held(lane, 'placement_scrap', unit=UNITS[0])
    assert not lane.conversations_of_owner()


def test_a_chain_landing_piece_by_piece_is_titled_once_over_all_of_it(monkeypatch):
    """Every join runs the row's automatic processing. Under the Home minimum it claims no title, so the one call
    reads the whole chain, not the first 13 words."""
    lane = build_lane(monkeypatch, SCRAPS)
    admit(monkeypatch)
    calls = title_replies(monkeypatch, ['{"title": "Launch plan", "overview": "They set dates."}'])
    claims = []
    for unit in UNITS:
        lane.assign(unit)
        (conversation_id,) = lane.conversations_of_owner()
        claims.append(process_automatically(lane, monkeypatch, conversation_id).claim_title)
    assert claims == [False] * 11 + [True]  # the 12th piece brings it to 156 words
    (prompt,) = calls
    assert 'Word0x0' in prompt and 'word11x12' in prompt  # the first piece and the last
    row = lane.conversations_of_owner()[conversation_id]
    assert row['structured']['overview'] == 'They set dates.' and listed_on_home(row)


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


def v3_on(lane, monkeypatch):
    from utils.conversations.v3 import triggers as v3_triggers

    monkeypatch.setattr(v3_triggers, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(v3_triggers, 'v3_intake_held_out', lambda uid: False)
    lane.client.rows[lane.job_key]['projection_binding']['source'] = 'omi'


def process_automatically(lane, monkeypatch, conversation_id):
    """process_conversation for an automatic trigger on a historical row: the idle policy's real claim
    transaction, the model-free store and the title step, persisted as the processing write would."""
    from database import _client
    from models.conversation import Conversation
    from utils import generated_compute
    from utils.conversations import historical_minimum
    from utils.conversations.processing_trigger import ProcessingTrigger

    monkeypatch.setattr(_client, 'get_firestore_client', lambda: lane.client)
    monkeypatch.setattr(generated_compute, 'authorize_idle_dispatch', lambda *a, **k: None)
    key = ('users', OWNER, 'conversations', conversation_id)
    # The strict fake stores a join's field deletions as the DELETE_FIELD sentinel; Firestore drops the field.
    row = {field: value for field, value in lane.client.rows[key].items() if value is not DELETE_FIELD}
    assert historical_minimum.short_circuits(row, ProcessingTrigger.SYNC_UPDATE)
    segments = conversations.decode_transcript_segments_verified(OWNER, row['transcript_segments'], True)
    conversation = Conversation(**{**row, 'transcript_segments': segments, 'user_corrections': []})
    idle = historical_minimum.idle_policy(OWNER, conversation, ProcessingTrigger.SYNC_UPDATE, None)
    write = historical_minimum.payload(OWNER, conversation)
    historical_minimum.apply_idle_minimum(OWNER, conversation, write, idle)
    # The model-free minimum: no task, memory, app, webhook or push work follows it.
    assert write['terminal_no_derived_effects'] is True and write['summary_blocked_reason'] == 'idle_backlog'
    lane.client.rows[key]['structured'] = write['structured']
    return idle


def title_replies(monkeypatch, replies):
    """The title model's raw replies; generate_title itself parses them."""
    from utils.sync import minimal_redrive

    calls, replies = [], iter(replies)
    monkeypatch.setattr(
        minimal_redrive, '_company_title_call', lambda uid, prompt: calls.append(prompt) or next(replies)
    )
    return calls


@pytest.mark.parametrize('v3', [False, True])
def test_each_placed_row_gets_one_title_and_summary_and_nothing_else(lane, monkeypatch, v3):
    """The idle backlog's title_emoji marker: past the 72 h age gate, one title call through the real claim,
    its overview kept. v3 intake clears the stand-in title the claim needs; placement puts it back."""
    from utils.enrichment import age_gate

    if v3:
        v3_on(lane, monkeypatch)
    admit(monkeypatch)
    lane.assign()
    ((conversation_id, row),) = lane.conversations_of_owner().items()
    marker = row['idle_backlog']
    assert marker['mode'] == 'title_emoji' and marker['overview'] is True and marker['run'] == RUN
    assert marker['conversation_id'] == conversation_id and not marker['opened_at']
    assert row['processing_tier'] == 'historical' and row['summary_blocked_reason'] == 'idle_backlog'
    assert row['structured']['title_provenance'] == 'server_minimum' and row['structured']['title']
    # The enrichment age gate dates the row from its projection, not its weeks-old capture.
    snapshot = SimpleNamespace(
        exists=True, to_dict=lambda: {key: row[key] for key in ('created_at', 'idle_backlog') if key in row}
    )
    document = SimpleNamespace(get=lambda **_: snapshot)
    owner = SimpleNamespace(collection=lambda _name: SimpleNamespace(document=lambda _id: document))
    client = SimpleNamespace(collection=lambda _name: SimpleNamespace(document=lambda _uid: owner))
    created = age_gate.conversation_created_at({'uid': OWNER, 'conversation_id': conversation_id}, client)
    assert created == lane.clock['now'] and moment(created) > row['created_at']

    calls = title_replies(monkeypatch, ['{"title": "Launch plan", "overview": "They set dates."}'])
    assert process_automatically(lane, monkeypatch, conversation_id).claim_title
    structured = lane.conversations_of_owner()[conversation_id]['structured']
    assert (structured['title'], structured['overview']) == ('Launch plan', 'They set dates.')
    assert structured['title_provenance'] is None
    # The title landed, so no later trigger claims another call.
    assert not process_automatically(lane, monkeypatch, conversation_id).claim_title
    assert len(calls) == 1


@pytest.mark.parametrize('succeeds_on', [2, None])
def test_a_failed_title_call_is_retried_a_bounded_number_of_times(lane, monkeypatch, succeeds_on):
    v3_on(lane, monkeypatch)
    admit(monkeypatch)
    lane.assign()
    (conversation_id,) = lane.conversations_of_owner()
    good = '{"title": "Launch plan", "overview": "They set dates."}'
    replies = [good if attempt == succeeds_on else '{"title": "No summary"}' for attempt in range(1, 6)]
    calls = title_replies(monkeypatch, replies)
    failed = counted('title', 'failed')
    claims = [process_automatically(lane, monkeypatch, conversation_id).claim_title for _ in range(5)]
    row = lane.conversations_of_owner()[conversation_id]
    if succeeds_on:
        assert claims == [True, True, False, False, False]
        assert row['structured']['title'] == 'Launch plan' and row['structured']['overview'] == 'They set dates.'
    else:
        assert claims == [True, True, True, False, False]  # three attempts, then the stand-in stays
        assert row['structured']['title_provenance'] == 'server_minimum'
    assert len(calls) == row['idle_backlog']['title_attempts'] == claims.count(True)
    assert counted('title', 'failed') == failed + (succeeds_on or 4) - 1


def test_the_post_step_listing_finds_placed_rows_still_without_a_summary(monkeypatch, capsys):
    """A single-piece row whose title call failed has no later join to retry it: the post-step listing names it,
    and ``--retitle`` takes the title claim and titles it through minimal redrive's operator title path. A row
    still waiting once the step has drained is a failure to undo."""
    from scripts import missing_target_placement_rows as listing

    lone, done = ('lone', CAPTURE_AT + 3600, DURATION), ('done', CAPTURE_AT + 7200, DURATION)
    lane = build_lane(monkeypatch, [*SCRAPS, lone, done])
    lane.held(*UNITS, 'lone', 'done')
    admit(monkeypatch)
    for unit in (UNITS[0], 'lone', 'done'):  # the first piece of a chain still landing, and two lone rows
        assert lane.release(unit=unit)
        lane.assign(unit)
    ids = {unit: lane.row(unit)['projection']['conversation_id'] for unit in (UNITS[0], 'lone', 'done')}
    calls = title_replies(
        monkeypatch, ['{"title": "Launch plan", "overview": "They set dates."}', '{"title": "No summary"}']
    )
    process_automatically(lane, monkeypatch, ids['done'])
    process_automatically(lane, monkeypatch, ids['lone'])  # fails; nothing triggers this row again
    for other in ({}, {RUN_FIELD: f'{RUN}-later'}):  # an ordinary row, and one from another run
        lane.client.rows[('users', OWNER, 'conversations', f'other{len(other)}')] = {**other, 'structured': {}}
    rows = listing.run_rows(QueryFake(lane.client.rows), OWNER, RUN)
    assert {row['id']: listing.status(row) for row in rows} == {
        ids[UNITS[0]]: 'waiting',
        ids['lone']: 'untitled',
        ids['done']: 'titled',
    }
    retitled = []
    monkeypatch.setattr(listing, 'get_firestore_client', lambda: QueryFake(lane.client.rows))
    monkeypatch.setattr(listing, 'title_new_conversation', lambda uid, cid: retitled.append((uid, cid)) or 'titled')
    assert listing.main(['--uid', OWNER, '--run', RUN]) == 0 and not retitled
    out = capsys.readouterr().out
    assert f'untitled {ids["lone"]}' in out and f'waiting {ids[UNITS[0]]}' in out
    assert listing.main(['--uid', OWNER, '--run', RUN, '--drained']) == 1
    # The automatic call claimed a moment ago may still be running: the operator claim waits out its lease.
    assert listing.main(['--uid', OWNER, '--run', RUN, '--retitle']) == 0 and not retitled
    lone_row = lane.client.rows[('users', OWNER, 'conversations', ids['lone'])]
    lone_row['idle_backlog']['title_claimed_at'] -= timedelta(seconds=TITLE_CLAIM_LEASE_SECONDS)
    assert listing.main(['--uid', OWNER, '--run', RUN, '--retitle']) == 0
    assert retitled == [(OWNER, ids['lone'])]
    # The operator claim spends every automatic attempt, so no automatic call races it.
    assert lone_row['idle_backlog']['title_attempts'] == OVERVIEW_TITLE_ATTEMPTS
    process_automatically(lane, monkeypatch, ids['lone'])
    assert len(calls) == 2
    # Only a stand-in title outside the Home gate is claimed: never a titled row, never a waiting one.
    done_row = lane.client.rows[('users', OWNER, 'conversations', ids['done'])]
    done_row['idle_backlog']['title_claimed_at'] -= timedelta(seconds=TITLE_CLAIM_LEASE_SECONDS)
    assert not any(claim_operator_title(OWNER, ids[unit]) for unit in (UNITS[0], 'done'))


def test_the_listing_flags_a_title_a_later_piece_of_its_chain_never_reached(monkeypatch):
    """The first piece to land with the minimum is titled at once, so a later piece that joins is not in its title.
    The claim stores the end of the speech it covered, and the listing flags the row."""
    from scripts import missing_target_placement_rows as listing

    lane = build_lane(monkeypatch, [('a', CAPTURE_AT, 10.0), ('b', CAPTURE_AT + 20, 10.0, 40)])
    lane.held('a', 'b')
    admit(monkeypatch)
    assert lane.release(unit='a')
    lane.assign('a')
    placed = lane.row('a')['projection']['conversation_id']
    title_replies(monkeypatch, ['{"title": "Launch plan", "overview": "They set dates."}'])
    process_automatically(lane, monkeypatch, placed)
    (row,) = listing.run_rows(QueryFake(lane.client.rows), OWNER, RUN)
    assert listing.status(row) == 'titled'
    assert lane.release(unit='b')
    lane.assign('b')
    assert lane.row('b')['projection']['conversation_id'] == placed
    (row,) = listing.run_rows(QueryFake(lane.client.rows), OWNER, RUN)
    assert listing.status(row) == 'titled_early'


def test_a_row_whose_processing_hold_skipped_its_title_is_listed_untitled(lane, monkeypatch):
    """The processing hold's unchanged, late_cap and immaterial outcomes settle the hold and claim no title: the row
    keeps its stand-in title, and the listing names it untitled for ``--retitle``."""
    from scripts import missing_target_placement_rows as listing

    admit(monkeypatch)
    lane.assign()
    ((placed, row),) = lane.conversations_of_owner().items()
    assert conversations.complete_sync_processing_hold(
        OWNER, placed, row.get('sync_content_revision'), None, firestore_client=lane.client
    )
    assert row['structured']['title_provenance'] == 'server_minimum'
    (listed,) = listing.run_rows(QueryFake(lane.client.rows), OWNER, RUN)
    assert listing.status(listed) == 'untitled'


@pytest.mark.parametrize('words, listed', [(guard.MIN_HOME_WORDS - 1, False), (guard.MIN_HOME_WORDS, True)])
def test_an_ordinary_unit_joining_a_placed_row_keeps_it_quiet(words, listed):
    from utils.sync.assignment_policy import apply_idle_contribution

    quiet = {
        RUN_FIELD: RUN,
        'processing_tier': 'historical',
        'terminal_no_derived_effects': True,
        'summary_blocked_reason': 'idle_backlog',
        'idle_backlog': {'mode': 'title_emoji', 'conversation_id': 'placed'},
    }
    placed = {
        'id': 'placed',
        **quiet,
        'home_hidden': True,
        'home_hidden_reason': 'below_word_minimum',
        'transcript_segments': [{'text': 'recovered'}],
    }
    result = {**deepcopy(placed), 'transcript_segments': [{'text': ' '.join(['word'] * words)}]}
    apply_idle_contribution(result, {}, [deepcopy(placed)], [{'text': 'new'}])
    assert {key: result[key] for key in quiet} == quiet
    # Home rechecks the minimum on every join; it never lists a placed row under it.
    assert (result['home_hidden'], result['home_hidden_reason']) == (
        (False, None) if listed else (True, 'below_word_minimum')
    )


@pytest.mark.parametrize('placed', [True, False])
def test_an_ordinary_chunk_never_absorbs_a_placed_row(placed):
    """A chunk bridging an ordinary row and a placed one joins the ordinary row and leaves the placed row whole:
    absorbed, its quiet speech would lose the mark. An ordinary neighbour is absorbed as before."""
    from tests.unit.test_sync_cross_job_assignment import chunk, intake

    store = StrictFirestore()
    intake(store, chunk('a', 1000))
    intake(store, chunk('b', 1240))
    later = ('users', 'u', 'conversations', 'b')
    if placed:
        store.rows[later][RUN_FIELD] = RUN
    before = deepcopy(store.rows[later])
    result, _, _ = intake(store, chunk('bridge', 1120))
    assert result['id'] == 'a' and RUN_FIELD not in result
    assert result['sync_merged_from'] == ([] if placed else ['b'])
    assert (store.rows[later] == before) is placed


def test_an_ordinary_plan_never_absorbs_a_placed_row():
    """A placed row's quiet speech never folds into a row without its mark; assignment replans without it."""
    from utils.sync.assignment_policy import placed_donors

    matched = {'ordinary': {}, 'placed': {RUN_FIELD: RUN}, 'other-run': {RUN_FIELD: 'pilot-0'}}
    assert placed_donors(matched, 'ordinary', {}) == {'placed', 'other-run'}
    assert placed_donors(matched, 'new-row', {}) == {'placed', 'other-run'}
    # A survivor that carries the mark keeps it, and takes the other rows in as before.
    assert placed_donors(matched, 'placed', {}) == set()
    assert placed_donors(matched, 'new-row', {RUN_FIELD: RUN}) == set()


# Rule 5: user edits win


@pytest.mark.parametrize(
    'edit',
    [
        {'title_locked': True},
        {'manual_speaker_assignments': {'0': 'person'}},
        {'external_data': {'merge_metadata': {'merged_from': ['a', 'b']}}},
        {'user_title': 'Renamed'},
        {'starred': True},
        {RUN_FIELD: 'pilot-0'},  # another run's row
        {'client_device_id': 'other'},  # another capture's
    ],
)
@pytest.mark.parametrize('raced', [False, True])
def test_placement_never_changes_a_conversation_that_is_not_its_own(monkeypatch, edit, raced):
    """The survey holds a unit beside such a row. When the change lands after the survey, the write fence refuses a
    plan that would still touch the row."""
    lane = build_lane(monkeypatch, [('first', CAPTURE_AT, DURATION), ('second', CAPTURE_AT + DURATION + 5, DURATION)])
    admit(monkeypatch)
    lane.assign('first')
    (conversation_id,) = lane.conversations_of_owner()
    key = ('users', OWNER, 'conversations', conversation_id)
    survey = guard.survey

    def change(*args):
        view = survey(*args) if raced else None
        lane.client.rows[key].update(edit)
        return view or survey(*args)

    monkeypatch.setattr(guard, 'survey', change)
    lane.assign('second')
    row = lane.client.rows[key]
    assert words_of(row) == WORDS and all(row[field] == value for field, value in edit.items())
    if not raced:
        assert_held(lane, 'placement_near_existing', unit='second')
    elif not {'user_title', 'starred', 'client_device_id'} & set(
        edit
    ):  # assignment itself never joins those; the unit got its own row
        assert_held(lane, 'placement_would_change_existing', unit='second')


def test_this_runs_adjacent_units_join_one_conversation(monkeypatch):
    lane = build_lane(monkeypatch, [('first', CAPTURE_AT, DURATION), ('second', CAPTURE_AT + DURATION + 5, 2.0, 5)])
    admit(monkeypatch)
    lane.assign('first')
    lane.assign('second')  # 5 words alone is a scrap; it joins this run's row instead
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
