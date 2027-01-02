"""Owner-chain projection wake after recovery; ordering fences stay authoritative.

``ResultLog`` models only the projection contract the real ``Projector`` relies
on: a per-owner singly linked result log (``previous_segment_id``), the owner
projection watermark, and a predecessor check that blocks any row whose
predecessor (through erased receipts) is not the watermark. The real sweep,
discovery cursors, follow-up scheduler and ``Serving.reconcile`` run on it.
"""

import asyncio
import itertools
import logging
import threading
from contextlib import contextmanager
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

# build_incoming imports these lazily. Load at collection so the first
# assignment does not pay unrelated provider/model imports in its CPU budget.
import models.conversation  # noqa: F401
import utils.conversations.deterministic_minimum  # noqa: F401
import utils.stt.pre_recorded  # noqa: F401
import utils.sync.capture  # noqa: F401

from database.firestore_transaction_retry import FirestoreContentionExhausted
from database.legal_holds import DestructiveOperationInProgress
from google.api_core import exceptions as api_exceptions

from config.policy import ProjectionPolicy
from database.batch_pipeline_projection import ProjectionBlocked, ProjectionReplay
from database.batch_pipeline_projection_protocol import ProjectionPredecessorPending
from database.batch_pipeline_store import projection_successor
from utils.batch_pipeline import projection, projection_followup, push_pace
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.scheduler import owner_key
from utils.batch_pipeline.serving import Serving
from database.batch_pipeline_projection_finish import projection_finish_entry_fields
from tests.unit.test_batch_pipeline_scheduler import MemoryStore

BURST = 'burst-owner'


class Doc(SimpleNamespace):
    def get(self, **_):
        return SimpleNamespace(to_dict=lambda: dict(self.row()) if self.row() is not None else None)


class Tx:
    """Fake transaction: routes updates to the durable rows behind a Doc."""

    def __init__(self, log):
        self.log = log

    def update(self, ref, changes):
        rows = self.log.results if ref.table == 'results' else self.log.jobs
        rows[ref.sid].update(changes)


class ResultLog:
    """Durable rows; ``ProjectionStore`` and ``FirestoreStore`` facades over them."""

    namespace = 'batch_pipeline_test_chain'
    client = None

    def __init__(self, *, async_projection=True):
        self.results: dict[str, dict] = {}
        self.jobs: dict[str, dict] = {}
        self.bindings: dict[str, ProjectionBinding] = {}
        self.owners: dict[str, dict] = {}
        self.tails: dict[str, str | None] = {}
        self.clock = 0.0
        self.policy = ProjectionPolicy(async_projection=async_projection).to_dict()
        self.blocked_checks = 0
        self.persist_order: list[str] = []
        self.store = self  # Projector.store.store is the FirestoreStore facade.

    # --- writers ---------------------------------------------------------
    def commit(
        self,
        owner,
        content,
        segment,
        siblings,
        *,
        state='pending',
        erased=False,
        record=False,
        fresh_capture=None,
        outcome='silence',
    ):
        """OrderedMerge.commit_next: append at this owner's log tail."""
        key = owner_key(owner)
        self.clock += 1
        self.results[segment] = {
            'owner_key': key,
            'segment_id': segment,
            'previous_segment_id': self.tails.get(key),
            'committed_at': self.clock,
            'projection_state': 'erased' if erased else state,
            'result': (
                {'outcome': outcome, 'result_uri': f'gs://synthetic/results/{segment}'}
                if outcome != 'silence'
                else {'outcome': 'silence'}
            ),
        }
        if state != 'pending' and not erased:
            self.results[segment]['projection'] = {'state': state}
            self.owners.setdefault(key, {})['projection_watermark'] = segment
        self.tails[key] = segment
        binding = ProjectionBinding(owner, f'job-{content}', content, tuple(siblings), record_origin=record)
        self.bindings[segment] = binding
        self.jobs[segment] = {
            **asdict(WorkItem(segment, owner, self.clock, 'gs://synthetic/audio', 1, Priority.DEEP)),
            'policy_parts': {'projection': self.policy},
            **({} if fresh_capture is None else {'fresh_capture': fresh_capture}),
        }

    # --- FirestoreStore facade --------------------------------------------
    def projection_page(
        self,
        limit=100,
        *,
        after=None,
        states=('pending', 'persisted', 'ready'),
        due_before=None,
        exclude_async=False,
        followup_due_before=None,
    ):
        if due_before is not None and followup_due_before is not None:
            raise ValueError('finish and follow-up discovery clocks cannot be combined')
        cutoff = followup_due_before if followup_due_before is not None else due_before
        clock_field = 'projection_followup_due_at' if followup_due_before is not None else 'projection_finish_due_at'

        def key(sid):
            row = self.results[sid]
            if cutoff is None:
                return (row['committed_at'], sid)
            return (row[clock_field], row['committed_at'], sid)

        rows = sorted(
            (
                key(sid)
                for sid, row in self.results.items()
                if row['projection_state'] in states
                and (not exclude_async or due_before is None or row.get('projection_finish_due_at', -1) >= 0)
                # Firestore range filters exclude a document missing the field;
                # a missing clock is not due.
                and (cutoff is None or (clock_field in row and row[clock_field] <= cutoff))
            )
        )
        if after is not None:
            if cutoff is not None and len(after) != 3 or cutoff is None and after[1] == '':
                rows = [row for row in rows if row[0] >= after[0]]
            else:
                rows = [row for row in rows if row > after]
        page = rows[:limit]
        return [row[-1] for row in page], (page[-1] if len(page) == limit else None)

    def projection_pending(self, limit=100):
        return self.projection_page(limit)[0]

    def projection_successor(self, key, previous):
        matches = [
            sid
            for sid, row in self.results.items()
            if row['owner_key'] == key and row['previous_segment_id'] == previous
        ]
        return matches[0] if len(matches) == 1 else None

    # --- ProjectionStore facade -------------------------------------------
    def ref(self, table, sid):
        assert table in ('results', 'jobs')
        return Doc(table=table, sid=sid, row=lambda: (self.results if table == 'results' else self.jobs).get(sid))

    def run(self, operation, **_):
        return operation(Tx(self))

    def note_head_blocked(self, sid, now, block_type):
        row = self.results.get(sid)
        if row is None:
            return False
        if row.get('projection_blocked_since') is not None or row.get('projection_state') not in (
            'pending',
            'persisted',
            'ready',
        ):
            return False
        row.update({'projection_blocked_since': now, 'projection_block_type': block_type})
        return True

    def read(self, sid):
        if sid not in self.results:
            raise ProjectionBlocked('committed result and durable intake binding required')
        return dict(self.jobs[sid]), dict(self.results[sid]), self.bindings[sid]

    def projection_watermark(self, key):
        return self.owners.get(key, {}).get('projection_watermark')

    def session(self, sid, binding, now, **_):
        log = self

        class Session:
            policy = SimpleNamespace(projection_contention=False, projection_timing=False)
            # Mirrors ProjectionSession.now for the shared finish clock.
            session_now = now

            def prepare(self, transaction, **_):
                log.check(self)

            def validate_plan(self, transaction, planned):
                pass

            def persist(self, transaction, planned=None, **_):
                return self.persist_empty()

            def persist_empty(self, *, superseded=False, quarantined=False, privacy_deleted=False, silence=False):
                log.check(self)
                receipt = {
                    'state': (
                        'quarantined'
                        if quarantined
                        else 'superseded' if superseded else 'ready' if silence else 'persisted'
                    ),
                    'conversation_id': None,
                    'enrichment_required': False,
                    'audio_required': False,
                }
                state = 'quarantine_held' if quarantined else 'ready' if silence else 'persisted'
                log.results[sid].update(projection=receipt, projection_state=state)
                log.results[sid].pop('projection_finish_due_at', None)
                log.results[sid].pop('projection_finish_backoff_step', None)
                log.results[sid].update(projection_finish_entry_fields(state, self.session_now))
                # Mirrors ProjectionSession.persist: a released held unit sits
                # behind the watermark; its re-assignment must not drag the
                # chain backward onto already-terminal rows.
                if not log.results[sid].get('projection_redriven_at'):
                    log.owners.setdefault(owner_key(binding.owner_id), {})['projection_watermark'] = sid
                if quarantined:
                    # Same transaction as the receipt: recovery owns the unit.
                    log.jobs[sid]['recovery_state'] = 'held'
                log.persist_order.append(sid)
                return receipt

        session = Session()
        session.segment_id, session.binding = sid, binding
        return session

    def ready(self, sid, binding, now, *, part_index=None, policy=None):
        receipt = {**(self.results[sid].get('projection') or {}), 'state': 'ready'}
        self.results[sid].update(projection=receipt, projection_state='ready')
        self.results[sid].pop('projection_finish_due_at', None)
        self.results[sid].pop('projection_finish_backoff_step', None)
        self.results[sid].update(projection_finish_entry_fields('ready', now))
        return receipt

    def projection_finish_backfill_complete(self):
        return False

    def retire_async_finish(self, sid):
        if self.jobs[sid]['policy_parts']['projection']['async_projection'] and self.results[sid][
            'projection_state'
        ] in {'persisted', 'ready'}:
            self.results[sid]['projection_finish_due_at'] = -1.0
            return True
        return False

    def check(self, session, *, precheck=False):
        row = self.results[session.segment_id]
        if row.get('projection'):
            raise ProjectionReplay(row['projection'])
        if row.get('projection_redriven_at'):
            # Mirrors ProjectionSession.prepare: released held units re-enter
            # behind the watermark, past which the hold already advanced.
            return
        predecessor, watermark = row['previous_segment_id'], self.projection_watermark(row['owner_key'])
        while predecessor != watermark:
            earlier = self.results.get(predecessor or '')
            if not earlier or earlier['projection_state'] != 'erased':
                self.blocked_checks += 1
                raise ProjectionPredecessorPending('earlier committed projection must persist first')
            predecessor = earlier['previous_segment_id']

    def persisted(self, owner):
        key = owner_key(owner)
        return all(
            row.get('projection') or row['projection_state'] == 'erased'
            for row in self.results.values()
            if row['owner_key'] == key
        )


@pytest.fixture(autouse=True)
def advisory_claim(monkeypatch):
    @contextmanager
    def claim(*_):
        yield True

    monkeypatch.setattr(projection, 'projection_claim', claim)
    monkeypatch.setattr(projection_followup, 'projection_claim', claim)
    monkeypatch.delenv('BATCH_PIPELINE_OWNER_CHAIN_PROJECTION_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_PAGINATION_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_SWEEP_OWNER_CHAIN_ENABLED', raising=False)
    monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_PENDING_PAGE_ENABLED', raising=False)


def projector_for(log, load_result=None):
    projector = projection.Projector(log, load_result or Mock())
    projector.store = log
    return projector


def chain(log, owner, content, count, *, prefix=None):
    ids = [f'{prefix or content}-{n}' for n in range(count)]
    for sid in ids:
        log.commit(owner, content, sid, ids)
    return ids


# --- chain walk ---------------------------------------------------------------


def test_busy_walk_keeps_its_result_and_debug_diagnostics(monkeypatch, caplog):
    @contextmanager
    def busy(*_):
        yield False

    monkeypatch.setattr(projection, 'owner_drain_enabled', lambda: True)
    monkeypatch.setattr(projection, 'projection_claim', busy)
    with caplog.at_level(logging.DEBUG, logger=projection.logger.name):
        walk = projector_for(ResultLog()).walk_owner(BURST, budget_seconds=1)
    assert walk.stop == 'claim_busy'
    events = [r for r in caplog.records if 'action=owner_chain' in r.getMessage()]
    assert len(events) == 2
    assert all(r.levelno == logging.DEBUG for r in events)


def test_walk_assigns_owner_rows_in_chain_order_and_skips_other_owners():
    log = ResultLog()
    first = chain(log, BURST, 'a', 3)
    log.commit('other', 'x', 'other-0', ['other-0'])
    second = chain(log, BURST, 'b', 2)
    followups = projector_for(log).project_owner(BURST)
    assert log.persist_order == first + second
    assert log.blocked_checks == 0
    assert log.results['other-0']['projection_state'] == 'pending'
    assert followups == first + second


def test_walk_follows_erased_receipts_and_resumes_after_watermark():
    log = ResultLog()
    log.commit(BURST, 'a', 'done', ['done'], state='ready')
    log.commit(BURST, 'gone', 'gone', ['gone'], erased=True)
    later = chain(log, BURST, 'b', 2)
    assert projector_for(log).project_owner(BURST) == later
    assert log.persist_order == later


def test_walk_is_bounded_by_rows_and_time(monkeypatch):
    # This test controls row/time boundaries, independently of read-ahead I/O.
    # With prefetch on, its third scripted tick expires take() before an async
    # load completes, so scheduler timing determines whether a third row lands.
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PREFETCH', '0')
    log = ResultLog()
    ids = chain(log, BURST, 'a', 5)
    projector = projector_for(log)
    projector.project_owner(BURST, limit=2)
    assert log.persist_order == ids[:2]
    ticks = itertools.chain([0.0, 0.0], itertools.repeat(2.0))
    # Keep other threads and libraries from consuming this walk's clock ticks.
    walk_thread = threading.get_ident()

    def monotonic():
        assert threading.get_ident() == walk_thread, 'walk clock consumed by another thread'
        return next(ticks)

    monkeypatch.setattr(projection, 'time', SimpleNamespace(monotonic=monotonic))
    projector.project_owner(BURST, budget_seconds=1.0)
    assert log.persist_order == ids[:3]
    projector.project_owner(BURST, limit=projection.OWNER_CHAIN_LIMIT, budget_seconds=60)
    assert log.persist_order == ids


def test_walk_stops_at_first_fenced_row_and_never_skips_it():
    from database.batch_pipeline_privacy import BatchPrivacyBlocked

    log = ResultLog()
    ids = chain(log, BURST, 'a', 4)
    projector = projector_for(log)
    real = log.session

    def fenced(sid, *args, **kwargs):
        if sid == ids[1]:
            raise BatchPrivacyBlocked('synthetic deletion')
        return real(sid, *args, **kwargs)

    log.session = fenced
    assert projector.project_owner(BURST) == [ids[0]]
    assert log.persist_order == [ids[0]]
    log.session = Mock(side_effect=RuntimeError('synthetic outage'))
    assert projector.project_owner(BURST) == []
    log.session = real
    # The silent sibling is already ready; only the unassigned tail needs walking.
    assert projector.project_owner(BURST) == ids[1:]


# --- record-target conflicts cannot wedge the owner chain ------------------------


SUCCESS_PAYLOAD = {
    'audio_seconds': 1.0,
    'speech_seconds': 0.5,
    'speech_spans': [{'start': 0.0, 'end': 0.5}],
    'diarization': {'turns': [{'start': 0.0, 'end': 0.5, 'speaker': 'a'}]},
    'words': [{'word': 'Hello.', 'timestamp': [0.0, 0.5]}],
}


def patch_conversation_assignment(monkeypatch, subtype, *, fail_first_n):
    """``database.conversations`` fakes: the first ``fail_first_n`` assignment
    calls raise the record-target conflict; the rest assign through the
    projection session exactly as the real seam does."""
    from utils.sync.assignment_errors import SyncAssignmentConflict

    calls = {'n': 0}

    def assign_sync_conversation(
        uid,
        incoming,
        *,
        target_id=None,
        candidate_id=None,
        before_assign=None,
        validate_plan=None,
        after_assign=None,
        **_,
    ):
        calls['n'] += 1
        if calls['n'] <= fail_first_n:
            raise SyncAssignmentConflict('record target discarded', subtype=subtype)
        transaction = object()
        if before_assign is not None:
            before_assign(transaction)
        planned = ({**incoming}, False, [])
        if validate_plan is not None:
            validate_plan(transaction, planned[0])
        if after_assign is not None:
            after_assign(transaction, planned)
        return planned

    monkeypatch.setattr('database.conversations.assign_sync_conversation', assign_sync_conversation)
    monkeypatch.setattr('database.conversations.get_closest_conversation_to_timestamps', lambda *args, **_: None)
    return calls


def test_discarded_record_target_cannot_wedge_the_owner_chain(monkeypatch):
    """reentry29 10-29: a discarded record conversation raised at the chain head
    on every sweep (live_projection.py), so every later capture for the owner
    stayed pending behind it. The strike rule must take the held disposition
    and let the chain advance."""
    from utils.sync.assignment_errors import SyncAssignmentConflictReason

    log = ResultLog()
    ids = [f'w-{n}' for n in range(3)]
    for sid in ids:
        log.commit(BURST, 'w', sid, ids, record=True, fresh_capture=False, outcome='success')
    patch_conversation_assignment(monkeypatch, SyncAssignmentConflictReason.RECORD_TARGET_DISCARDED, fail_first_n=1)
    projector = projector_for(log, lambda item, uri: dict(SUCCESS_PAYLOAD))
    projector.project_owner(BURST)
    assert log.persist_order == ids
    assert log.results[ids[0]]['projection_state'] == 'quarantine_held'
    assert log.results[ids[0]]['projection']['state'] == 'quarantined'
    # The job lands in the held scan in the same transaction, so the upload
    # can complete as a client partial and the redrive queue owns the unit.
    assert log.jobs[ids[0]]['recovery_state'] == 'held'
    assert log.projection_watermark(owner_key(BURST)) == ids[-1]
    # A later pass neither reassigns nor drops the held receipt: recovery owns it.
    projector.project_owner(BURST)
    assert log.persist_order == ids
    assert log.results[ids[0]]['projection_state'] == 'quarantine_held'
    assert log.jobs[ids[0]]['recovery_state'] == 'held'


def test_discarded_record_silence_head_quarantines_and_advances(monkeypatch):
    from utils.sync.assignment_errors import SyncAssignmentConflictReason

    log = ResultLog()
    ids = [f's-{n}' for n in range(2)]
    for sid in ids:
        log.commit(BURST, 's', sid, ids, record=True, fresh_capture=False)
    patch_conversation_assignment(monkeypatch, SyncAssignmentConflictReason.RECORD_TARGET_DISCARDED, fail_first_n=1)
    projector_for(log).project_owner(BURST)
    assert log.persist_order == ids
    assert log.results[ids[0]]['projection_state'] == 'quarantine_held'
    assert log.projection_watermark(owner_key(BURST)) == ids[-1]


def test_fresh_finalize_pending_record_target_keeps_waiting(monkeypatch):
    """Awaiting-writer conflicts on fresh rows keep waiting: the record may be
    finalized by its writer, so the head stays pending and nothing quarantines."""
    from utils.sync.assignment_errors import SyncAssignmentConflictReason

    log = ResultLog()
    ids = [f'f-{n}' for n in range(2)]
    for sid in ids:
        log.commit(BURST, 'f', sid, ids, record=True, fresh_capture=True, outcome='success')
    patch_conversation_assignment(monkeypatch, SyncAssignmentConflictReason.RECORD_FINALIZE_PENDING, fail_first_n=10)
    projector = projector_for(log, lambda item, uri: dict(SUCCESS_PAYLOAD))
    assert projector.project_owner(BURST) == []
    assert log.persist_order == []
    assert log.results[ids[0]]['projection_state'] == 'pending'


def test_retired_record_target_quarantines_even_on_fresh_rows(monkeypatch):
    """Structural conflicts strike on every lane: no writer will ever resolve them."""
    from utils.sync.assignment_errors import SyncAssignmentConflictReason

    log = ResultLog()
    ids = [f'r-{n}' for n in range(2)]
    for sid in ids:
        log.commit(BURST, 'r', sid, ids, record=True, fresh_capture=True, outcome='success')
    patch_conversation_assignment(monkeypatch, SyncAssignmentConflictReason.RECORD_TARGET_RETIRED, fail_first_n=1)
    projector = projector_for(log, lambda item, uri: dict(SUCCESS_PAYLOAD))
    projector.project_owner(BURST)
    assert log.persist_order == ids
    assert log.results[ids[0]]['projection_state'] == 'quarantine_held'
    assert log.projection_watermark(owner_key(BURST)) == ids[-1]


# --- the generic poison-head rule (lead ruling 5d2ae7) --------------------------


@pytest.mark.parametrize(
    'error,transient',
    [
        (ConnectionError('synthetic'), True),
        (TimeoutError('synthetic'), True),
        (PermissionError('authorization wait'), True),
        (OSError('storage error'), True),
        (FirestoreContentionExhausted('exhausted'), True),
        (api_exceptions.BadGateway('502'), True),
        (api_exceptions.ServiceUnavailable('503'), True),
        (api_exceptions.Aborted('409'), True),
        (api_exceptions.TooManyRequests('429'), True),
        (DestructiveOperationInProgress('account gate held'), True),
        (ValueError('payload contract'), False),
        (TypeError('bug'), False),
        (KeyError('bug'), False),
    ],
)
def test_head_retry_classification(error, transient):
    """Review r1/r2: every availability-shaped API error, storage error and
    authorization wait retries (the taxonomy-declared kinds included); only
    content poison and unknown permanent kinds hold."""
    assert projection.projection_exception_transient(error) is transient
    assert projection.head_holds_without_retry(error, None) is not transient


def test_generic_poison_head_holds_and_unblocks_the_chain():
    """Any non-transient exception at a chain head holds that unit (audio
    retained, quarantine_held receipt) and advances the watermark; an unknown
    decoder bug must not freeze every later capture behind it."""
    log = ResultLog()
    ids = chain(log, BURST, 'a', 3)
    projector = projector_for(log)
    real = log.session
    raised = set()

    def poisoned(sid, *args, **kwargs):
        if sid == ids[0] and sid not in raised:
            raised.add(sid)
            raise ValueError('synthetic decoder bug')
        return real(sid, *args, **kwargs)

    log.session = poisoned
    projector.project_owner(BURST)
    assert log.persist_order == ids
    assert log.results[ids[0]]['projection_state'] == 'quarantine_held'
    assert log.results[ids[0]]['projection']['state'] == 'quarantined'
    assert log.jobs[ids[0]]['recovery_state'] == 'held'
    assert log.results[ids[1]]['projection_state'] == 'ready'
    assert log.projection_watermark(owner_key(BURST)) == ids[-1]
    # Held rows never arm retention: the hold path writes no expiry receipt.
    assert 'expires_at' not in log.results[ids[0]]
    assert 'expires_at' not in log.jobs[ids[0]]
    # A later pass neither reassigns nor drops the held receipt.
    log.session = real
    projector.project_owner(BURST)
    assert log.persist_order == ids
    assert log.results[ids[0]]['projection_state'] == 'quarantine_held'


def test_transient_head_failure_retries_then_holds_at_the_bound():
    """Infrastructure contention retries, but not forever: past the durable
    bound the head takes the held disposition so the chain can advance."""
    log = ResultLog()
    ids = chain(log, BURST, 'a', 2)
    projector = projection.Projector(log, Mock(), clock=lambda: 1000.0)
    projector.store = log
    real = log.session
    # The outage outlives both in-bound passes (assignment attempts 1 and 2)
    # and the past-bound assignment (attempt 3); only the past-bound hold's
    # own session call (attempt 4) must go through.
    attempts: dict[str, int] = {}

    def outage(sid, *args, **kwargs):
        if sid == ids[0]:
            attempts[sid] = attempts.get(sid, 0) + 1
            if attempts[sid] <= 3:
                raise api_exceptions.ServiceUnavailable('synthetic outage')
        return real(sid, *args, **kwargs)

    log.session = outage
    assert projector.project_owner(BURST) == []
    assert log.results[ids[0]]['projection_state'] == 'pending'
    assert log.results[ids[0]]['projection_blocked_since'] == 1000.0
    assert log.results[ids[0]]['projection_block_type'] == 'ServiceUnavailable'
    assert log.projection_watermark(owner_key(BURST)) is None
    # Within the bound a second outage still only retries.
    assert projector.project_owner(BURST) == []
    assert log.results[ids[0]]['projection_state'] == 'pending'
    # Past the bound the same transient failure holds the head.
    log.results[ids[0]]['projection_blocked_since'] = 1000.0 - projection.PROJECTION_HEAD_RETRY_SECONDS - 1
    projector.project_owner(BURST)
    assert log.results[ids[0]]['projection_state'] == 'quarantine_held'
    assert log.projection_watermark(owner_key(BURST)) == ids[-1]


def test_fresh_awaiting_writer_conflict_is_bounded_not_forever(monkeypatch):
    """The #23932 keep-waiting lane still gets the bound: a writer that never
    lands can no longer wedge the owner chain indefinitely."""
    from utils.sync.assignment_errors import SyncAssignmentConflictReason

    log = ResultLog()
    ids = [f'fw-{n}' for n in range(2)]
    for sid in ids:
        log.commit(BURST, 'fw', sid, ids, record=True, fresh_capture=True, outcome='success')
    patch_conversation_assignment(monkeypatch, SyncAssignmentConflictReason.RECORD_FINALIZE_PENDING, fail_first_n=10**6)
    projector = projector_for(log, lambda item, uri: dict(SUCCESS_PAYLOAD))
    assert projector.project_owner(BURST) == []
    assert log.results[ids[0]]['projection_state'] == 'pending'
    assert 'projection_blocked_since' in log.results[ids[0]]
    # The writer never lands; past the bound the head holds and the chain moves
    # one row — the next row's own bound is what protects it, not the head's.
    log.results[ids[0]]['projection_blocked_since'] -= projection.PROJECTION_HEAD_RETRY_SECONDS + 1
    projector.project_owner(BURST)
    assert log.results[ids[0]]['projection_state'] == 'quarantine_held'
    assert log.projection_watermark(owner_key(BURST)) == ids[0]
    assert log.results[ids[1]]['projection_state'] == 'pending'


def test_transient_stamp_writes_once_per_episode():
    log = ResultLog()
    ids = chain(log, BURST, 'a', 1)
    projector = projection.Projector(log, Mock(), clock=lambda: 1000.0)
    projector.store = log
    real = log.session

    def outage(sid, *args, **kwargs):
        raise TimeoutError('synthetic network')

    log.session = outage
    projector.project_owner(BURST)
    stamped = log.results[ids[0]]['projection_blocked_since']
    projector._note_head_blocked(ids[0], TimeoutError('again'))
    assert log.results[ids[0]]['projection_blocked_since'] == stamped


def test_sweep_page_poison_row_holds_instead_of_erroring_forever():
    """The sweep's own page rows take the same generic rule: a terminally
    failing row is held once instead of erroring on every pass."""
    log = ResultLog()
    ids = chain(log, BURST, 'a', 1)
    projector = projection.Projector(log, Mock(), clock=lambda: 1000.0)
    projector.store = log
    real = log.session
    raised = set()

    def poisoned(sid, *args, **kwargs):
        if sid not in raised:
            raised.add(sid)
            raise TypeError('synthetic sweep bug')
        return real(sid, *args, **kwargs)

    log.session = poisoned
    counts = projector.sweep()
    assert counts['error'] == 1
    assert counts['blocked'] == 1
    assert log.results[ids[0]]['projection_state'] == 'quarantine_held'
    assert log.jobs[ids[0]]['recovery_state'] == 'held'


def test_walk_stops_when_watermark_does_not_advance():
    log = ResultLog()
    ids = chain(log, BURST, 'a', 3)
    projector = projector_for(log)
    projector._persist_read = Mock()  # Busy claim / partial multipart: no receipt.
    assert projector.project_owner(BURST) == []
    projector._persist_read.assert_called_once()
    assert log.projection_watermark(owner_key(BURST)) is None
    assert log.results[ids[1]]['projection_state'] == 'pending'


def test_walk_returns_unready_siblings_of_touched_content_once():
    log = ResultLog()
    siblings = ['a-0', 'a-1', 'a-2']
    log.commit(BURST, 'a', 'a-0', siblings, state='persisted')
    log.commit(BURST, 'a', 'a-1', siblings, state='ready')
    log.commit(BURST, 'a', 'a-2', siblings)
    assert projector_for(log).project_owner(BURST) == ['a-0', 'a-2']


def test_recovered_content_followups_lead_the_backlog():
    log = ResultLog()
    backlog = chain(log, BURST, 'b', 2)
    log.commit(BURST, 'r', 'r-early', ['r-early', 'r'], state='persisted')
    log.commit(BURST, 'r', 'r', ['r-early', 'r'])
    # r-early persisted after b-*, so the walk starts at the tail's predecessor.
    log.owners[owner_key(BURST)]['projection_watermark'] = None
    log.results['r-early'].pop('projection')
    log.results['r-early']['projection_state'] = 'pending'
    assert projector_for(log).project_owner(BURST, recovered='r') == ['r-early', 'r', *backlog]
    assert log.persist_order == [*backlog, 'r-early', 'r']


def test_synchronous_policy_projects_and_finishes_without_followups():
    log = ResultLog(async_projection=False)
    ids = chain(log, BURST, 'a', 2)
    projector = projector_for(log)
    projector._finish = Mock(return_value=None)
    assert projector.project_owner(BURST) == []
    assert log.persist_order == ids
    assert [call.args[0] for call in projector._finish.call_args_list] == ids


def test_successor_query_fails_closed_on_ambiguous_link():
    rows = [SimpleNamespace(id='one'), SimpleNamespace(id='two')]
    query = Mock()
    query.where.return_value = query
    query.order_by.return_value = query
    query.limit.return_value = query
    query.stream.return_value = rows
    client = Mock()
    client.collection.return_value = query
    assert projection_successor(client, 'batch_pipeline_dev', 'owner', 'head') is None
    query.stream.return_value = rows[:1]
    assert projection_successor(client, 'batch_pipeline_dev', 'owner', 'head') == 'one'
    client.collection.assert_called_with('batch_pipeline_dev_results')
    assert [call.args for call in query.where.call_args_list[:2]] == [
        ('owner_key', '==', 'owner'),
        ('previous_segment_id', '==', 'head'),
    ]


# --- serving wiring -------------------------------------------------------------


def test_reconcile_drains_then_walks_owner_before_generic_sweep(monkeypatch):
    calls = []
    projector = Mock(has_async_followups=False)
    projector.project_owner.side_effect = lambda owner, recovered: calls.append(('chain', owner, recovered)) or ['seg']
    projector.sweep.side_effect = lambda: calls.append(('sweep',))
    service = Serving(MemoryStore(), projector=projector)
    monkeypatch.setattr(service, 'drain_owner', lambda owner, recovered=None: calls.append(('drain', owner, recovered)))
    assert service.reconcile(owner_id=BURST, recovered='r') == ['seg']
    assert calls == [('drain', BURST, 'r'), ('chain', BURST, 'r'), ('sweep',)]
    calls.clear()
    assert service.reconcile() == []
    assert calls == [('sweep',)]


def test_failed_chain_wake_still_runs_generic_sweep():
    projector = Mock(has_async_followups=False)
    projector.project_owner.side_effect = RuntimeError('synthetic index unavailable')
    service = Serving(MemoryStore(), projector=projector)
    assert service.reconcile(owner_id=BURST) == []
    projector.sweep.assert_called_once()


def test_kill_switch_restores_generic_reconcile(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_CHAIN_PROJECTION_ENABLED', 'false')
    projector = Mock(has_async_followups=False)
    service = Serving(MemoryStore(), projector=projector)
    assert service.reconcile(owner_id=BURST) == []
    projector.project_owner.assert_not_called()
    projector.sweep.assert_called_once()


@pytest.mark.asyncio
async def test_reconcile_async_hands_priority_to_followups():
    projector = Mock(has_async_followups=False)
    projector.project_owner.return_value = ['a-2', 'a-0']
    projector.start_followups = AsyncMock()
    await Serving(MemoryStore(), projector=projector).reconcile_async(owner_id=BURST)
    projector.start_followups.assert_awaited_once_with(['a-2', 'a-0'])


@pytest.mark.asyncio
async def test_priority_followups_jump_discovered_queue_within_slot_bound(monkeypatch):
    monkeypatch.setattr(projection_followup, 'MAX_FOLLOWUPS', 1)
    release = asyncio.Event()
    runner = projection_followup.ProjectionFollowups(Mock())
    started = []

    async def run(segment, *, source='discovered'):
        started.append(segment)
        await release.wait()

    runner.run = run
    runner.pending.extend(['busy', 'queued', 'shared'])
    runner.launch()
    await runner.schedule(['shared', 'busy', 'urgent', 'shared'])
    # 'busy' is running and not requeued; priority keeps its order, then the rest.
    assert list(runner.pending) == ['shared', 'urgent', 'queued']
    assert list(runner.tasks) == ['busy']
    release.set()
    while runner.tasks:
        await asyncio.gather(*list(runner.tasks.values()))
    assert started == ['busy', 'shared', 'urgent', 'queued']


@pytest.mark.asyncio
async def test_suspended_discovery_read_keeps_wake_rows_queued_behind_full_slots(monkeypatch):
    """A discovery read in flight must not replace rows a wake queued meanwhile."""
    monkeypatch.setattr(projection_followup, 'MAX_FOLLOWUPS', 4)
    release, reading, resume = asyncio.Event(), threading.Event(), threading.Event()
    runner = projection_followup.ProjectionFollowups(Mock())

    def candidates(hints=None):
        reading.set()
        assert resume.wait(5)
        return ['busy-0', 'page-a', 'page-b']

    runner.candidates = candidates

    async def run(segment, *, source='discovered'):
        await release.wait()

    runner.run = run
    runner.pending.extend(f'busy-{n}' for n in range(4))
    runner.launch()
    runner.after = 'busy-3'
    assert len(runner.tasks) == 4 and not runner.pending
    discovery = asyncio.create_task(runner.schedule())
    assert await asyncio.to_thread(reading.wait, 2)
    await runner.schedule(['recovered'])
    assert list(runner.pending) == ['recovered']
    resume.set()
    await discovery
    assert list(runner.pending) == ['recovered', 'page-a', 'page-b']
    release.set()
    while runner.tasks:
        await asyncio.gather(*list(runner.tasks.values()))
    # The wake row launched out of order without moving the discovery rotation.
    assert runner.after == 'page-b'
    assert not runner.prioritized


# --- characterization: recovered predecessor committed late -----------------------


def backlog_log():
    """Run 6 shape: one owner's backlog behind a busy page of other owners.

    The burst owner's chain head X0 was attempted last pass while another
    replica held the owner claim, so this instance's assignment cursor already
    sits past it. Its successors (and the recovered unit R, which settles last
    and commits at the log tail) are blocked behind X0 until the cursor wraps.
    The follow-up page is full of other owners' persisted receipts.
    """
    log = ResultLog()
    siblings = ['r-held', 'r']
    log.commit(BURST, 'r', 'r-held', siblings, state='ready')  # persisted before its sibling quarantined
    log.results['r-held']['projection_state'] = 'quarantine_held'
    backlog = ['x-0']
    log.commit(BURST, 'x', 'x-0', backlog)
    for n in range(60):
        log.commit(f'noise-{n}', f'n{n}', f'noise-{n}', [f'noise-{n}'], state='persisted')
    for content in 'bcdef':
        ids = [f'{content}-{n}' for n in range(4)]
        for sid in ids:
            log.commit(BURST, content, sid, ids)
            log.commit(f'noise-{sid}', f'n{sid}', f'noise-{sid}', [f'noise-{sid}'], state='persisted')
        backlog.extend(ids)
    for n in range(60, 120):
        log.commit(f'noise-{n}', f'n{n}', f'noise-{n}', [f'noise-{n}'], state='persisted')
    log.commit(BURST, 'r', 'r', siblings)  # recovered unit, committed at the tail
    return log, backlog + ['r']


async def passes_until_recovered_followup(monkeypatch, *, owner_chain, sweep_chain=False):
    """Count serving passes until R is persisted and its follow-up has started.

    Each pass is one ``reconcile_async``; the first is the recover-quarantine
    handler's own pass. Follow-ups take longer than a pass to finish, and a
    pass releases the previous pass's follow-ups first. ``sweep_chain`` drives
    the sweep's own owner-chain continuation and pending-only assignment page.
    """
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_CHAIN_PROJECTION_ENABLED', str(owner_chain).lower())
    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_OWNER_CHAIN_ENABLED', str(sweep_chain).lower())
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PENDING_PAGE_ENABLED', str(sweep_chain).lower())
    monkeypatch.delenv('BATCH_PIPELINE_PROJECTION_FOLLOWUP_DISCOVERY_INTERVAL_SECONDS', raising=False)
    monkeypatch.setattr(push_pace, 'SCAN_PACE_SECONDS', 0.0)  # every counted pass is due its reads
    log, burst = backlog_log()
    projector = projector_for(log)
    cursor = (log.results['x-0']['committed_at'], 'x-0')
    projector.discovery.after = projector.assignment_discovery.after = cursor
    service = Serving(MemoryStore(), projector=projector)
    started, gates, stopping = [], [], []

    async def run(self, segment, *, source='discovered'):
        if stopping:
            return
        started.append(segment)
        gate = asyncio.Event()
        gates.append(gate)
        await gate.wait()

    monkeypatch.setattr(projection_followup.ProjectionFollowups, 'run', run)
    try:
        for completed in range(1, 100):
            for gate in gates:
                gate.set()
            await asyncio.sleep(0)
            if completed == 1:  # the recover-quarantine handler's pass
                await service.reconcile_async(owner_id=BURST, recovered='r')
            else:
                await service.reconcile_async(periodic=True)
            await asyncio.sleep(0)
            if log.persisted(BURST) and 'r' in started:
                assert log.persist_order == burst  # chain order, never skipped
                return completed, log.blocked_checks
        raise AssertionError('recovered unit never reached a follow-up')
    finally:
        stopping.append(True)
        for gate in gates:
            gate.set()
        followups = projector.followups
        while followups and followups.tasks:
            await asyncio.gather(*list(followups.tasks.values()))


@pytest.mark.asyncio
async def test_recovered_tail_unit_projects_in_the_recovery_pass(monkeypatch):
    with_chain, blocked_with = await passes_until_recovered_followup(monkeypatch, owner_chain=True)
    without_chain, blocked_without = await passes_until_recovered_followup(monkeypatch, owner_chain=False)
    assert with_chain == 1
    assert blocked_with == 0
    # Without the wake: cursor wrap for assignment, then a follow-up page full
    # of other owners' receipts, four slots at a time, ahead of R.
    assert without_chain >= 30  # 36 for this deterministic shape
    assert blocked_without > 0


@pytest.mark.parametrize('sweep_chain', [True, False])
def test_sweep_chain_persists_backlog_in_the_pass_that_reaches_its_head(monkeypatch, sweep_chain):
    """Without the recovery wake, the sweep itself walks the owner's chain.

    The assignment cursor sits past the head. With predecessor replay, the
    first blocked successor wakes the head and persists the chain immediately.
    """
    monkeypatch.setenv('BATCH_PIPELINE_SWEEP_OWNER_CHAIN_ENABLED', str(sweep_chain).lower())
    monkeypatch.setenv('BATCH_PIPELINE_PROJECTION_PENDING_PAGE_ENABLED', str(sweep_chain).lower())
    # The sweep's own walk; test_batch_pipeline_owner_drain.py covers the drain.
    monkeypatch.setenv('BATCH_PIPELINE_OWNER_DRAIN_ENABLED', 'false')
    log, burst = backlog_log()
    projector = projector_for(log)
    cursor = (log.results['x-0']['committed_at'], 'x-0')
    projector.discovery.after = projector.assignment_discovery.after = cursor
    passes = 0
    while not log.persisted(BURST):
        passes += 1
        assert passes < 200
        projector.sweep()
    assert log.persist_order == burst
    assert (passes, log.blocked_checks) == ((1, 1) if sweep_chain else (4, 21))
