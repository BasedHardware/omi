"""What becomes of a day summary when its owner deletes a conversation it names, on the Firestore emulator.

The delete route, the transactions, the dispatcher, the task handler, the legal hold and its gate are the real
ones. The model, Redis and Cloud Tasks are stand-ins. Run as ``test_conversation_batch_purge_emulator.py`` says.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from database import conversation_tombstones, daily_summaries, legal_holds, redis_db
from database import daily_summary_rebuild_jobs as jobs
from routers import users as users_router
from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401
from tests.support.purge_dispatch import purge_tasks  # noqa: F401  (pytest fixture)
from utils.conversations import deletion_batch_purge
from utils.observability.daily_summary_rebuild_reasons import DailySummaryRebuildOutcome as Outcome
from utils.other import daily_summary_rebuild as rebuild
from utils.other.daily_summary_metrics import REBUILDS

pytestmark = pytest.mark.integration
DAY = '2026-12-20'
NOON = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
SWITCH = 'DAILY_SUMMARY_REBUILD_AFTER_DELETION_ENABLED'
CREATED = '2026-12-20T22:00:00+00:00'


class World:
    """One synthetic person, their stand-in model and what the day's rebuild did."""

    def __init__(self, plane, route, sent):
        self.client, self.uid, self.sent = plane.client, plane.uid, sent
        self.app = TestClient(route.app)
        self.user = self.client.document(f'users/{self.uid}')
        self.calls: list[list[str]] = []
        self.started: dict[str, int] = {}
        self.unshared: list[str] = []
        self.during_model = lambda: None
        self.base = self._counts()

    def _counts(self):
        return {name.value: REBUILDS.labels(outcome=name)._value.get() for name in Outcome}

    def counted(self):
        """The outcomes counted since the test began."""
        now = self._counts()
        return {name: int(now[name] - self.base[name]) for name in now if now[name] != self.base[name]}

    def talk(self, *ids):
        for index, cid in enumerate(ids):
            start = NOON + timedelta(minutes=30 * index)
            self.user.collection('conversations').document(cid).set(
                {
                    'id': cid,
                    'status': 'completed',
                    'discarded': False,
                    'created_at': start,
                    'started_at': start,
                    'finished_at': start + timedelta(minutes=10),
                    'structured': {'title': f'Title {cid}', 'overview': f'Overview {cid}', 'category': 'other'},
                    'transcript_segments': [
                        {'id': cid, 'text': f'words {cid}', 'speaker': 'SPEAKER_00', 'is_user': True}
                        | {'start': 0.0, 'end': 5.0}
                    ],
                }
            )

    def summary(self, sid, *ids, **fields):
        row = {**_payload(ids), 'id': sid, 'date': DAY, 'created_at': CREATED, 'visibility': 'shared', **fields}
        self.user.collection('daily_summaries').document(sid).set({'coverage_basis': rebuild_basis(), **row})

    def stored(self, sid='day'):
        return self.user.collection('daily_summaries').document(sid).get().to_dict()

    def delete(self, cid, cascade='true'):
        response = self.app.delete(f'/v1/conversations/{cid}?cascade={cascade}')
        assert response.status_code == 204, response.text

    def owed(self):
        return {item.id: item.to_dict() for item in self.client.collection(jobs.COLLECTION).stream()}

    def make_due(self):
        past = datetime.now(timezone.utc) - timedelta(seconds=1)
        for job, row in self.owed().items():
            tries = {sid: {**entry, 'after': past} for sid, entry in (row.get('tries') or {}).items()}
            self.client.collection(jobs.COLLECTION).document(job).update({'due_at': past, 'tries': tries})

    def run(self):
        """The next pass of the dispatcher, once everything is due. Returns the handler's outcomes."""
        self.make_due()
        self.sent.clear()
        deletion_batch_purge.reconcile_conversation_batch_purges()
        return [self.deliver(task) for task in self.sent if task.get('daily_summary')]

    def deliver(self, task):
        async def body():
            return {'job_id': task['job_id'], 'generation': task['generation'], 'kind': 'daily_summary'}

        response = asyncio.run(users_router.run_conversation_batch_purge(SimpleNamespace(json=body), 0))
        assert response.status_code == 200, response.body
        return response.body.decode().split('"outcome":"')[1].rstrip('"}')

    def hold(self, active=True):
        legal_holds.place_legal_hold(self.uid, issuer='admin', active=active)

    def everything(self):
        """Every stored document of this person."""

        def walk(collection):
            for item in collection.stream():
                yield item.reference.path, item.to_dict()
                for child in item.reference.collections():
                    yield from walk(child)

        return dict(entry for collection in self.user.collections() for entry in walk(collection))


def rebuild_basis():
    from utils.other import recap_window

    return recap_window.COVERAGE_BASIS


def _payload(ids):
    return {
        'headline': ' and '.join(ids),
        'overview': f'You spoke about {", ".join(ids)}.',
        'day_emoji': '📅',
        'stats': {'summarized_conversations': len(ids)},
        'highlights': [
            {'topic': cid, 'emoji': '💡', 'summary': f'about {cid}', 'conversation_ids': [cid]} for cid in ids
        ],
        'action_items': [],
        'unresolved_questions': [{'question': f'what of {cid}?', 'conversation_id': cid} for cid in ids],
        'decisions_made': [],
        'knowledge_nuggets': [],
        'memories_learned': [],
        'locations': [],
        'conversation_refs': [{'id': cid, 'title': cid} for cid in ids],
    }


@pytest.fixture
def world(plane, route, purge_tasks, monkeypatch):  # noqa: F811  (pytest fixtures)
    real = conversation_tombstones._tombstone_payload
    # What the delete routes store once the ``deleted_by_owner`` is there. A merge does not pass here.
    marked = lambda *args, **kwargs: {**real(*args, **kwargs), jobs.OWNER_DELETED_FIELD: True}
    monkeypatch.setattr(conversation_tombstones, '_tombstone_payload', marked)
    monkeypatch.setattr(route.routes, 'delete_conversation_and_frame_evidence', _drop_row(plane))
    monkeypatch.setattr(rebuild, 'GATE_PAUSES', (0.05, 0.05))
    here = World(plane, route, purge_tasks)
    here.unmarked_payload = real

    def generate(uid, conversations, date_str, start, end, memories_learned=None):
        ids = [conversation.id for conversation in conversations]
        here.calls.append(ids)
        here.during_model()
        return {**_payload(ids), 'id': 'fresh', 'date': date_str, 'created_at': '2026-12-25T00:00:00+00:00'}

    def limit(uid, policy, most, window):
        here.started[policy] = here.started.get(policy, 0) + 1
        return here.started[policy] <= most, 0, 0

    monkeypatch.setattr(rebuild, 'generate_comprehensive_daily_summary', generate)
    monkeypatch.setattr(rebuild, 'memories_learned_payload', lambda *args: [])
    monkeypatch.setattr(redis_db, 'check_rate_limit', limit)
    monkeypatch.setattr(redis_db, 'remove_daily_summary_to_uid', here.unshared.append)
    return here


def _drop_row(plane):  # noqa: F811
    return lambda uid, cid: plane.client.document(f'users/{plane.uid}/conversations/{cid}').delete()


@pytest.mark.parametrize('cascade', ['true', 'false'])
def test_the_summary_is_rebuilt_in_place_without_the_deleted_conversation(world, cascade):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden', notification_delivery_completed=True, window_basis='kept')
    world.summary('other', 'garden', date='2026-12-21')
    other = world.stored('other')
    world.delete('secret', cascade)
    assert daily_summaries.get_daily_summary(world.uid, 'day') is None  # hidden, as before this change
    assert 'secret' in str(world.stored())

    assert world.run() == ['done']

    now = world.stored()
    assert 'secret' not in str(now) and world.calls == [['garden']]
    assert (now['id'], now['date'], now['created_at'], now['visibility']) == ('day', DAY, CREATED, 'shared')
    assert now['notification_delivery_completed'] is True and now['window_basis'] == 'kept' and now['regenerated_at']
    assert daily_summaries.get_daily_summary(world.uid, 'day') == now
    assert world.stored('other') == other and world.owed() == {} and world.unshared == []
    assert world.counted() == {'rebuilt': 1}


def test_the_summary_is_erased_when_nothing_of_the_day_is_left(world):
    world.talk('secret')
    world.summary('day', 'secret')
    world.delete('secret')
    assert world.run() == ['done']
    assert world.stored() is None and world.unshared == ['day'] and world.calls == [] and world.owed() == {}
    assert world.counted() == {'erased_nothing_left': 1}


def test_deletions_in_a_row_cost_one_rebuild(world):
    world.talk('a', 'b', 'c', 'garden')
    world.summary('day', 'a', 'b', 'c', 'garden')
    for cid in ('a', 'b', 'c'):
        world.delete(cid)
    assert len(world.owed()) == 3
    assert world.run() == ['done']
    assert world.calls == [['garden']] and world.owed() == {} and world.run() == []
    assert world.counted() == {'rebuilt': 1, 'debounced': 2}


def test_a_deletion_is_not_due_before_the_pause(world):
    world.talk('a', 'garden')
    world.summary('day', 'a', 'garden')
    world.delete('a')
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert not [task for task in world.sent if task.get('daily_summary')]


def test_a_conversation_deleted_during_the_model_call_never_reaches_the_summary(world):
    world.talk('a', 'b', 'garden')
    world.summary('day', 'a', 'b', 'garden')
    world.delete('a')
    before = world.stored()

    def delete_b():
        world.during_model = lambda: None
        world.delete('b')

    world.during_model = delete_b
    assert world.run() == ['again']
    assert world.stored() == before and daily_summaries.get_daily_summary(world.uid, 'day') is None
    assert world.run() == ['done']
    assert world.calls == [['b', 'garden'], ['garden']] and world.owed() == {}
    assert world.stored()['headline'] == 'garden'


def test_the_old_text_goes_when_the_model_keeps_failing(world):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')
    before = world.stored()

    def fail():
        raise RuntimeError(f'{world.uid} secret')

    world.during_model = fail
    for _ in range(rebuild.MAX_TRIES - 1):
        assert world.run() == ['again'] and world.stored() == before
    # Before the next try is due, a run spends nothing.
    (job,) = world.owed()
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    later = datetime.now(timezone.utc) + timedelta(hours=1)
    entry = {'day': {'count': rebuild.MAX_TRIES - 1, 'after': later}}
    world.client.collection(jobs.COLLECTION).document(job).update({'due_at': past, 'tries': entry})
    world.sent.clear()
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert [world.deliver(task) for task in world.sent if task.get('daily_summary')] == ['again']
    assert len(world.calls) == rebuild.MAX_TRIES - 1
    assert world.run() == ['done']
    assert world.stored() is None and world.owed() == {} and len(world.calls) == rebuild.MAX_TRIES
    assert world.counted() == {'retry': rebuild.MAX_TRIES - 1, 'erased_failed': 1}


def test_a_worker_that_dies_in_every_try_still_ends_in_an_erase(world):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')

    class Killed(BaseException):
        pass

    def die():
        raise Killed

    world.during_model = die
    for _ in range(rebuild.MAX_TRIES):
        world.make_due()
        world.sent.clear()
        deletion_batch_purge.reconcile_conversation_batch_purges()
        (task,) = [task for task in world.sent if task.get('daily_summary')]
        with pytest.raises(Killed):
            rebuild.run(task['job_id'], task['generation'])
        world.client.collection(jobs.COLLECTION).document(task['job_id']).update({'lease_until': None})
    assert world.run() == ['done'] and world.stored() is None and len(world.calls) == rebuild.MAX_TRIES


@pytest.mark.parametrize('remaining', [['garden'], []])
def test_a_hold_keeps_everything_until_it_is_lifted(world, remaining):
    world.talk('secret', *remaining)
    world.summary('day', 'secret', *remaining)
    world.delete('secret')
    before = world.stored()
    world.hold()
    assert world.run() == ['held'] and world.stored() == before and world.calls == []
    (row,) = world.owed().values()
    assert row['due_at'] > datetime.now(timezone.utc) + timedelta(minutes=55)
    world.hold(active=False)
    assert world.run() == ['done']
    assert (world.stored() or {}).get('headline') == ('garden' if remaining else None)


def test_a_hold_placed_during_the_model_call_keeps_everything(world):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')
    before = world.stored()
    world.during_model = world.hold
    assert world.run() == ['held'] and world.stored() == before
    assert world.counted() == {'held': 1}
    assert all(not row.get('tries') for row in world.owed().values())  # the hold costs no try


def test_a_hold_cannot_be_placed_while_a_write_is_possible(world, monkeypatch):
    world.talk('secret')
    world.summary('day', 'secret')
    world.delete('secret')
    refused = []
    real = jobs.OwnerRun.settle

    def settle(self, *args):
        with pytest.raises(legal_holds.DestructiveOperationInProgress):
            world.hold()
        refused.append(True)
        return real(self, *args)

    monkeypatch.setattr(jobs.OwnerRun, 'settle', settle)
    assert world.run() == ['done'] and refused == [True]


@pytest.mark.parametrize('when', ['before the run', 'during the model call'])
def test_a_hold_that_cannot_be_read_stops_the_run(world, when):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')
    before = world.stored()
    hold = world.client.document(f'legal_holds/{world.uid}')
    unreadable = lambda: hold.set({'active': 'perhaps'})
    if when == 'before the run':
        unreadable()
    else:
        world.during_model = unreadable
    for _ in range(rebuild.MAX_TRIES + 1):
        assert world.run() == ['unreadable'] and world.stored() == before
    hold.delete()
    world.during_model = lambda: None
    assert world.run() == ['done'] and world.stored()['headline'] == 'garden'


def test_a_merge_leaves_the_summary_as_it_is_today(world, monkeypatch):
    world.talk('source', 'garden')
    world.summary('day', 'source', 'garden')
    before = world.stored()
    monkeypatch.setattr(conversation_tombstones, '_tombstone_payload', world.unmarked_payload)
    with deletion_batch_purge.deferred_batch_purges(world.uid):
        conversation_tombstones.record_deletion(world.uid, 'source')
    assert world.owed() == {} and world.run() == []
    assert world.stored() == before and daily_summaries.get_daily_summary(world.uid, 'day') is None


@pytest.mark.parametrize('mark', [{}, {'deleted_by_owner': True}])
def test_a_deletion_accepted_before_this_shipped_changes_nothing(world, mark):
    """Not when it is repeated, and not when a new deletion of the same person runs."""
    world.talk('old', 'new', 'garden')
    world.user.collection('deleted_conversations').document('old').set({'conversation_id': 'old', **mark})
    world.summary('old-day', 'old', 'garden', date='2026-10-10')
    world.summary('day', 'new', 'garden')
    before = world.stored('old-day')
    world.delete('old')
    assert world.owed() == {}
    world.delete('new')
    assert world.run() == ['done']
    assert world.stored('old-day') == before and world.stored()['headline'] == 'garden'


def test_an_item_carried_into_a_later_summary_goes_too(world):
    world.talk('secret', 'garden', 'later')
    question = {'question': 'what of secret?', 'conversation_id': 'secret'}
    world.summary('next', 'later', date='2026-12-21', unresolved_questions=[question])
    world.summary('carried', 'garden', date='2026-12-22', carry_conversation_ids=['secret', 'garden'])
    carried = world.stored('carried')
    world.delete('secret')
    assert world.run() == ['done']
    assert 'secret' not in str(world.stored('next')) and world.calls == [['later']]
    assert world.stored('carried') == {**carried, 'carry_conversation_ids': ['garden']}
    assert world.counted() == {'rebuilt': 1, 'carry_dropped': 1}


def _allowance(monkeypatch, reason):
    monkeypatch.setattr(rebuild, 'generated_compute_allowed', lambda *args: False)
    answer = SimpleNamespace(managed=False, reason=reason)
    monkeypatch.setattr(rebuild.funded_processing, 'allowance', lambda uid: answer)


def test_a_person_without_the_right_to_summaries_gets_the_erase(world, monkeypatch):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')
    _allowance(monkeypatch, 'plan_exhausted')
    assert world.run() == ['done'] and world.stored() is None and world.calls == []
    assert world.counted() == {'erased_no_entitlement': 1}


def test_a_right_that_cannot_be_read_is_a_failed_try(world, monkeypatch):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')
    _allowance(monkeypatch, 'allowance_unavailable')
    assert world.run() == ['again'] and world.stored() is not None
    assert world.counted() == {'retry': 1}


def test_past_the_daily_limit_the_summary_is_erased(world, monkeypatch):
    monkeypatch.setattr(rebuild, 'MAX_REBUILDS_PER_DAY', 1)
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.summary('older', 'secret', 'garden', date='2026-12-19')
    world.delete('secret')
    assert world.run() == ['done']
    assert world.stored()['headline'] == 'garden' and world.stored('older') is None and len(world.calls) == 1
    assert world.counted() == {'rebuilt': 1, 'erased_over_limit': 1}


def test_a_repeated_delivery_changes_nothing(world):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')
    assert world.run() == ['done']
    now = world.stored()
    assert world.deliver(world.sent[-1]) == 'missing'
    world.delete('secret')  # the app repeats the delete
    assert world.owed() == {} and world.stored() == now and len(world.calls) == 1


def test_a_run_that_dies_after_the_write_does_not_ask_the_model_again(world, monkeypatch):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')
    world.make_due()
    deletion_batch_purge.reconcile_conversation_batch_purges()
    task = [task for task in world.sent if task.get('daily_summary')][-1]
    with monkeypatch.context() as dying:
        dying.setattr(jobs.OwnerRun, 'finish', MagicMock(side_effect=RuntimeError('gone')))
        with pytest.raises(rebuild.RebuildFailed):
            rebuild.run(task['job_id'], task['generation'])
    now = world.stored()
    world.client.collection(jobs.COLLECTION).document(task['job_id']).update({'lease_until': None})
    assert world.run() == ['done'] and world.stored() == now and len(world.calls) == 1 and world.owed() == {}


def test_nothing_is_announced_and_nothing_else_is_written(world, monkeypatch):
    import utils.notifications
    import utils.other.notifications as daily_job
    import utils.webhooks

    announced = MagicMock()
    for module, name in (
        (utils.notifications, 'send_notification'),
        (daily_job, 'send_notification_result'),
        (daily_job, '_deliver_current_day_summary'),
        (daily_job, '_deliver_day_summary_webhook'),
        (utils.webhooks, 'day_summary_webhook'),
    ):
        monkeypatch.setattr(module, name, announced)
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')
    before = world.everything()
    assert world.run() == ['done']
    after = world.everything()
    changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    assert changed == {f'users/{world.uid}/daily_summaries/day'} and not announced.called


def test_switched_off_neither_owes_nor_runs(world, monkeypatch):
    world.talk('first', 'second', 'garden')
    world.summary('day', 'first', 'second', 'garden')
    before = world.stored()
    world.delete('first')
    monkeypatch.setenv(SWITCH, 'false')
    world.delete('second')
    assert len(world.owed()) == 1 and world.run() == []
    (job,) = world.owed()
    assert rebuild.run(job, 1) == 'switched_off' and world.stored() == before
    monkeypatch.setenv(SWITCH, 'true')
    # What was owed before runs. Without its own row 'second' still never comes back: it no longer lives.
    assert world.run() == ['done'] and world.stored()['headline'] == 'garden'


def test_until_the_owner_mark_exists_nothing_is_owed(world, monkeypatch):
    monkeypatch.setattr(
        conversation_tombstones, '_tombstone_payload', lambda *args, **kwargs: {'conversation_id': args[0]}
    )
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    before = world.stored()
    world.delete('secret')
    assert world.owed() == {} and world.run() == [] and world.stored() == before


def test_a_quarantined_summary_and_a_wiped_account_are_left_alone(world):
    world.talk('secret')
    world.summary('day', 'secret', pre_pairing_quarantined=True)
    before = world.stored()
    world.delete('secret')
    assert world.run() == ['done'] and world.stored() == before
    assert world.counted() == {'no_summary': 1}
    world.talk('second')
    world.summary('new', 'second')
    world.delete('second')
    world.user.collection('deleted_conversations').document('second').delete()  # as an account wipe does
    assert world.run() == ['done'] and world.stored('new') is not None and world.owed() == {}


def test_a_newer_summary_of_the_date_replaces_the_hidden_one(world):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')
    made_since = (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat()
    world.summary('again', 'garden', created_at=made_since)
    assert world.run() == ['done'] and world.stored() is None and world.calls == []
    assert world.stored('again')['created_at'] == made_since
    assert world.counted() == {'erased_replaced': 1}


def test_a_source_that_sync_merged_goes_with_its_conversation(world):
    world.talk('merged', 'secret', 'garden')
    conversations = world.user.collection('conversations')
    conversations.document('merged').update({'sync_merged_into': 'secret', 'deleted': True, 'discarded': True})
    conversations.document('secret').update({'sync_merged_from': ['merged', 'garden']})  # 'garden' lives again
    world.summary('day', 'merged', 'garden')
    world.summary('garden-only', 'garden', date='2026-12-21')
    before = world.stored('garden-only')
    world.delete('secret')
    assert world.run() == ['done']
    assert world.stored()['headline'] == 'garden' and world.stored('garden-only') == before


def test_logs_and_errors_hold_no_id_and_no_text(world, caplog):
    world.talk('secret', 'garden')
    world.summary('day', 'secret', 'garden')
    world.delete('secret')

    def fail():
        raise RuntimeError(f'{world.uid} secret day')

    world.during_model = fail
    with caplog.at_level(logging.DEBUG):
        caplog.clear()
        for _ in range(rebuild.MAX_TRIES):
            world.run()
    ours = [
        record.getMessage() for record in caplog.records if record.name in (rebuild.__name__, users_router.__name__)
    ]
    assert any('RuntimeError' in message for message in ours)
    assert not [message for message in ours if world.uid in message or 'secret' in message or "'day'" in message]
