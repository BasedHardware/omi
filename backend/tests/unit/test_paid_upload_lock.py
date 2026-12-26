"""Words saved after their owner started to pay are not locked by the older upload."""

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from database import users as users_db
from models.users import PlanType, Subscription, SubscriptionStatus
from routers import conversations as routes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_sync_cross_job_assignment import chunk, conversations, intake
from utils import subscription as subscription_utils
from utils.batch_pipeline import projection
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.conversations import paid_lock_recovery
from utils.conversations.v3 import triggers

NOW = 1_800_000_000.0
OWNER = 'synthetic-owner'


def running(plan, **fields):
    end = int((datetime.now(timezone.utc) + timedelta(days=9)).timestamp())
    return Subscription(**{'plan': plan, 'current_period_end': end, **fields})


@pytest.fixture
def owner(monkeypatch):
    """The owner's stored plan and month, below the production rule."""
    state = {'subscription': running(PlanType.unlimited_v2), 'usage': {'transcription_seconds': 0}}

    def usage(uid, **_):
        if isinstance(state['usage'], Exception):
            raise state['usage']
        return state['usage']

    def stored(uid, fields, **_):
        if isinstance(state['subscription'], Exception):
            raise state['subscription']
        return state['subscription'], {}

    monkeypatch.setattr(users_db, 'get_existing_user_subscription_and_fields', stored)
    monkeypatch.setattr(subscription_utils, 'get_monthly_usage_for_subscription', usage)
    return state


def project(monkeypatch, **binding_fields):
    """One committed unit through ``assign_parts``; returns the row handed to assignment."""
    binding = ProjectionBinding(OWNER, 'job', 'content', ('segment',), is_locked=True, **binding_fields)
    item = WorkItem('segment', OWNER, 0, 'gs://synthetic/audio', 1, Priority.DEEP)
    payload = {
        'words': [{'word': 'Fixture speech.', 'timestamp': [0, 1]}],
        'audio_seconds': 1,
        'speech_seconds': 1,
        'diarization': {'turns': []},
    }
    projector = projection.Projector(Mock(), Mock(return_value=payload), clock=lambda: NOW)
    projector.store = Mock()
    projector.store.session.return_value.persist.return_value = {'state': 'persisted', 'conversation_id': 'row'}
    rows = []

    def assign(uid, row, **kwargs):
        rows.append(dict(row))
        kwargs['after_assign'](Mock(), (rows[-1], True, []))
        return rows[-1], True, []

    monkeypatch.setattr(projection.owner_cloud_sync, 'owner_cloud_sync', lambda *a: True)
    monkeypatch.setattr(projection.conversations_db, 'get_closest_conversation_to_timestamps', lambda *a: None)
    monkeypatch.setattr(projection.conversations_db, 'assign_sync_conversation', assign)
    monkeypatch.setattr(triggers, 'conversations_v3_enabled', lambda uid: False)
    projector.finish_part = lambda *a, **kw: None
    projector.assign_parts(item, {'result': {'result_uri': 'fixture'}}, binding)
    return rows[0]


@pytest.mark.parametrize(
    'plan,used,locked',
    [
        (running(PlanType.unlimited_v2), 0, False),
        (running(PlanType.operator, trial_end=4_000_000_000), 0, False),
        (running(PlanType.unlimited, cancel_at_period_end=True), 0, False),
        (running(PlanType.plus), 89_999, False),
        (running(PlanType.plus), 90_000, True),
        (running(PlanType.plus), 'many', True),
        (running(PlanType.unlimited_v2, status=SubscriptionStatus.inactive), 0, True),
        (running(PlanType.unlimited_v2, current_period_end=1), 0, True),
        # A refund that ended the plan, a paused subscription and a failed payment are stored as Free.
        (Subscription(plan=PlanType.basic), 0, True),
    ],
    ids=['paid', 'trial', 'cancelled', 'plus', 'plus-spent', 'usage-invalid', 'inactive', 'period-over', 'free'],
)
def test_lock_of_an_old_upload_follows_the_plan_at_save(monkeypatch, owner, plan, used, locked):
    owner.update(subscription=plan, usage={'transcription_seconds': used})
    row = project(monkeypatch)
    assert row['is_locked'] is locked
    assert row['_batch_opens_paid_lock'] is not locked


def test_opening_keeps_the_upload_identity(monkeypatch, owner):
    opened = project(monkeypatch)
    owner['subscription'] = Subscription(plan=PlanType.basic)
    assert opened['id'] == project(monkeypatch)['id']


FAULTS = {
    'plan read fails': ('subscription', ConnectionError('synthetic outage')),
    'plan does not parse': ('subscription', TypeError('synthetic malformed plan')),
    'usage read fails': ('usage', ConnectionError('synthetic outage')),
    'usage invalid': ('usage', {'transcription_seconds': 'many'}),
}


@pytest.mark.parametrize('pays', [True, False])
@pytest.mark.parametrize('fault', FAULTS)
def test_an_unreadable_plan_saves_locked_at_once_and_opening_asks_again(monkeypatch, owner, caplog, fault, pays):
    """The read fails while the save works. Nothing waits, and only an owner who pays gets in later."""
    plan = running(PlanType.plus) if pays else Subscription(plan=PlanType.basic)
    field, broken = FAULTS[fault]
    owner.update(subscription=plan)
    owner[field] = broken
    assert project(monkeypatch)['is_locked'] is True
    # A Free owner's usage is never read, so only a failed plan read counts for them.
    assert ('from=paid_upload_lock to=keep_lock' in caplog.text) is (pays or field == 'subscription')

    saved = []
    monkeypatch.setattr(paid_lock_recovery, 'external_write_fence', lambda uid: nullcontext())
    monkeypatch.setattr(paid_lock_recovery.redis_db, 'set_credits_invalidation_signal', lambda uid: None)
    monkeypatch.setattr(
        paid_lock_recovery.conversations_db, 'update_conversation', lambda uid, cid, patch: saved.append(patch) or True
    )
    monkeypatch.setattr(
        routes.conversations_db, 'get_conversation', lambda *a, **k: {'id': 'row', 'is_locked': not saved}
    )
    monkeypatch.setattr(routes, '_require_shareable_conversation', lambda *a: None)
    monkeypatch.setattr(routes.media_disclosure, 'pairing_allows', lambda *a: True)

    def open_conversation():
        try:
            return routes._get_valid_conversation_by_id(OWNER, 'row')['is_locked']
        except HTTPException as answer:
            return answer.status_code

    if pays or field == 'subscription':
        assert open_conversation() == 503, 'retry, never a purchase prompt'
    owner.update(subscription=plan, usage={'transcription_seconds': 0})
    assert open_conversation() == (False if pays else 402)
    assert saved == ([{'is_locked': False}] if pays else [])


def test_plan_is_not_read_for_an_unlocked_upload_or_a_live_recording(monkeypatch):
    from utils.batch_pipeline import paid_upload_lock

    monkeypatch.setattr(paid_upload_lock, 'eligible', Mock(side_effect=AssertionError('plan read')))
    base = ProjectionBinding(OWNER, 'job', 'content', ('segment',))
    assert paid_upload_lock.opens(base) is False
    assert paid_upload_lock.opens(Mock(is_locked=True, record_origin=True)) is False


def test_opened_speech_joins_and_opens_the_locked_part_of_its_recording():
    store = StrictFirestore()
    intake(store, {**chunk('first', 1000), 'is_locked': True})
    later = {**chunk('second', 1060, text='Words that were saved after paying.'), 'is_locked': False}
    result, created, _ = intake(store, {**later, '_batch_opens_paid_lock': True})
    assert (result['id'], created) == ('first', False)
    (row,) = conversations(store)
    assert row['is_locked'] is False and '_batch_opens_paid_lock' not in row


@pytest.mark.parametrize(
    'stored, deferred, pays, locked',
    [
        (True, False, True, False),
        (True, True, True, True),
        (False, False, False, False),
        (True, False, False, True),
        (False, False, True, False),
    ],
    ids=['pays now', 'waits for another reason', 'plan ended since', 'still free', 'still pays'],
)
def test_a_piece_saved_again_joins_its_own_row(stored, deferred, pays, locked):
    store = StrictFirestore()
    intake(store, {**chunk('first', 1000), 'is_locked': stored})
    row = store.rows[('users', 'u', 'conversations', 'first')]
    if deferred:
        row['processing_deferred'] = True
    again = {**chunk('first', 1000), 'is_locked': not pays, '_batch_opens_paid_lock': pays}
    result, created, _ = intake(store, again)
    assert (result['id'], created) == ('first', False)
    (row,) = conversations(store)
    assert row['is_locked'] is locked and len(row['transcript_segments']) == 1


def test_locked_row_that_waits_for_another_reason_is_left_alone():
    store = StrictFirestore()
    intake(store, {**chunk('first', 1000), 'is_locked': True})
    key = ('users', 'u', 'conversations', 'first')
    store.rows[key]['processing_deferred'] = True
    before = dict(store.rows[key])
    later = {**chunk('second', 1060, text='Words that were saved after paying.'), 'is_locked': False}
    result, created, _ = intake(store, {**later, '_batch_opens_paid_lock': True})
    assert (result['id'], created) == ('second', True)
    assert store.rows[key] == before
