"""Words saved after their owner started to pay are not locked by the older upload."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from database import users as users_db
from database.batch_pipeline_projection_protocol import PROJECTION_HEAD_BLOCKED_SINCE
from models.users import PlanType, Subscription, SubscriptionStatus
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_sync_cross_job_assignment import chunk, conversations, intake
from utils import subscription as subscription_utils
from utils.batch_pipeline import projection
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.projection_errors import projection_exception_transient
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


def project(monkeypatch, entry=None, **binding_fields):
    """One committed unit through ``assign_parts``; returns the row handed to assignment, or None."""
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
    projector.assign_parts(item, {'result': {'result_uri': 'fixture'}, **(entry or {})}, binding)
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
    entry = {PROJECTION_HEAD_BLOCKED_SINCE: NOW - 3600} if used == 'many' else None
    assert project(monkeypatch, entry)['is_locked'] is locked


def test_opening_keeps_the_upload_identity(monkeypatch, owner):
    opened = project(monkeypatch)
    owner['subscription'] = Subscription(plan=PlanType.basic)
    assert opened['id'] == project(monkeypatch)['id']


@pytest.mark.parametrize('broken', ['subscription', 'usage'])
def test_unreadable_plan_waits_then_saves_locked(monkeypatch, owner, broken):
    owner['subscription'] = running(PlanType.plus)
    owner[broken] = ConnectionError('synthetic outage')
    with pytest.raises(ConnectionError) as waiting:
        project(monkeypatch)
    assert projection_exception_transient(waiting.value)
    with pytest.raises(ConnectionError):
        project(monkeypatch, {PROJECTION_HEAD_BLOCKED_SINCE: NOW - 60})
    # Past the wait the words are not kept back; opening the conversation asks for the plan again.
    assert project(monkeypatch, {PROJECTION_HEAD_BLOCKED_SINCE: NOW - 3600})['is_locked'] is True


def test_plan_is_not_read_for_an_unlocked_upload_or_a_live_recording(monkeypatch):
    from utils.batch_pipeline import paid_upload_lock

    monkeypatch.setattr(paid_upload_lock, 'eligible', Mock(side_effect=AssertionError('plan read')))
    base = ProjectionBinding(OWNER, 'job', 'content', ('segment',))
    assert paid_upload_lock.opens(base, {}, NOW) is False
    assert paid_upload_lock.opens(Mock(is_locked=True, record_origin=True), {}, NOW) is False


def test_opened_speech_joins_and_opens_the_locked_part_of_its_recording():
    store = StrictFirestore()
    intake(store, {**chunk('first', 1000), 'is_locked': True})
    later = {**chunk('second', 1060, text='Words that were saved after paying.'), 'is_locked': False}
    result, created, _ = intake(store, {**later, '_batch_opens_paid_lock': True})
    assert (result['id'], created) == ('first', False)
    (row,) = conversations(store)
    assert row['is_locked'] is False and '_batch_opens_paid_lock' not in row


def test_retry_of_a_part_saved_locked_is_not_a_conflict():
    store = StrictFirestore()
    intake(store, {**chunk('first', 1000), 'is_locked': True})
    result, created, _ = intake(store, {**chunk('first', 1000), 'is_locked': False, '_batch_opens_paid_lock': True})
    assert (result['id'], created) == ('first', False)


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
