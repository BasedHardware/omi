"""A finished transcript that waits for a person steps aside, and comes back when the person lets it through."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.deleted_time import Account
from config.policy import ProjectionPolicy
from database.batch_pipeline_projection import ProjectionStore
from database.batch_pipeline_projection_release import release_counts
from tests.unit.fixtures.deleted_time import before, nothing_can_be_listed, switch_on, switch_on_unreadable
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreTransaction
from tests.unit.test_batch_projection_privacy_hold import add, lane
from utils.batch_pipeline import projection
from utils.batch_pipeline.scheduler import owner_key

__all__ = ['lane']
DAY = 86400.0
BORDER = 5000.0


class Chain:
    """One owner's queue: an old result, then two newer ones, each its own upload from a phone."""

    def __init__(self, lane, monkeypatch, *, asynchronous: bool) -> None:
        self.client, _, binding = lane
        self.owner, self.monkeypatch = binding.owner_id, monkeypatch
        names = {None: 'old', 'old': 'new', 'new': 'newer', 'newer': None}
        queue = SimpleNamespace(client=self.client, namespace='privacy_hold')
        queue.projection_successor = lambda _key, previous: names[previous]
        self.store = ProjectionStore(queue)
        for key in [key for key in self.client.rows if key[0].startswith('privacy_hold_')]:
            if key[0] != 'privacy_hold_owners':
                del self.client.rows[key]
        policy = {'projection': ProjectionPolicy(async_projection=asynchronous).to_dict()}
        for name, at, previous in (('old', 1200.0, None), ('new', 600_000.0, 'old'), ('newer', 600_100.0, 'new')):
            one = replace(
                binding,
                job_id=f'job-{name}',
                content_id=f'content-{name}',
                segment_ids=(name,),
                client_device_id='ios_1',
            )
            add(self.store, one, name, at, previous)
            job = self.client.rows['privacy_hold_jobs', name]
            job.update(segment_id=name, conversation_id=f'card-{name}', duration_seconds=5.0, priority=0)
            job.update(audio_uri=f'gs://synthetic/{name}', policy_parts=policy, enqueued_at=650_000.0)
        self.projector = projection.Projector(queue, Mock(), clock=lambda: 700_000.0, projection_store=self.store)
        self.saved: list[str] = []
        monkeypatch.setattr(self.projector, 'assign_parts', self._save)
        monkeypatch.setattr(self.projector, '_finish', Mock(return_value=None))
        self.held = self.knows(before(BORDER))

    def _save(self, item, entry, binding, *, policy, **_how) -> None:
        session = self.store.session(item.segment_id, binding, 700_000.0, policy=policy)
        transaction = self.client.transaction()
        session.prepare(transaction)
        session.speech_seconds = 3
        session.persist(transaction, ({'id': f'card-{item.segment_id}'}, True, []))
        self.saved.append(item.segment_id)

    def knows(self, account: Account, **given):
        return switch_on(self.monkeypatch, {self.owner: account}, **given)

    def walk(self):
        return self.projector._walk_rows(
            self.owner,
            recovered=None,
            limit=6,
            budget_seconds=10,
            seed=None,
            drain=True,
            prefetch=None,
            deferred=False,
        )

    def scan(self) -> None:
        """The scan of held rows finds this one. Its own question about restored cards changes nothing here."""
        self.monkeypatch.setattr('database.batch_pipeline_projection_release.release_scan_pass_settled', self._page)
        self.projector.release_held_scan()

    def _page(self, _store, *, deleted_time, **_how):
        deleted_time.extend(name for name in ('old', 'new', 'newer') if self.state(name) == 'quarantine_held')
        return release_counts(), None, []

    def state(self, name: str) -> str:
        return self.client.rows['privacy_hold_results', name]['projection_state']

    @property
    def watermark(self) -> str:
        return self.store.projection_watermark(owner_key(self.owner))


@pytest.fixture(params=[True, False], ids=['async', 'sync'])
def chain(request, lane, monkeypatch) -> Chain:
    return Chain(lane, monkeypatch, asynchronous=request.param)


def test_what_waits_does_not_hold_up_what_came_later(chain):
    """Reviewer's case. Its result and its place in the queue stay."""
    result = deepcopy(chain.client.rows['privacy_hold_results', 'old']['result'])
    chain.walk()
    assert chain.saved == ['new', 'newer'] and chain.watermark == 'newer'
    row = chain.client.rows['privacy_hold_results', 'old']
    assert (
        row['projection_state'] == 'quarantine_held' and row['projection_privacy_refusal']['reason'] == 'deleted_time'
    )
    assert row['result'] == result and 'expires_at' not in row
    assert [one['reason'] for one in chain.held.of(chain.owner)] == ['deleted_time']


def test_it_stays_untouched_for_as_long_as_it_waits(chain, monkeypatch):
    chain.walk()
    was, writes = deepcopy(chain.client.rows), Mock()
    monkeypatch.setattr(StrictFirestoreTransaction, 'set', writes)
    monkeypatch.setattr(StrictFirestoreTransaction, 'update', writes)
    for _ in range(3):
        chain.scan()
    assert chain.projector.project('old') is None
    assert chain.client.rows == was and chain.saved == ['new', 'newer']
    writes.assert_not_called()


@pytest.mark.parametrize('how', ['let_through', 'taken_back', 'item'])
def test_it_joins_its_conversation_once_a_person_says_so(chain, how):
    chain.walk()
    spans = before(BORDER).spans
    ((_, item),) = chain.held.rows
    chain.knows(
        {
            'let_through': before(BORDER, (1100.0, 1300.0)),
            'taken_back': Account((), (), spans),
            'item': Account(spans, items=frozenset({item})),
        }[how]
    )
    chain.scan()
    assert chain.saved == ['new', 'newer', 'old']
    assert chain.watermark == 'newer'  # never moved back
    row = chain.client.rows['privacy_hold_results', 'old']
    assert row['projection_state'] == 'persisted' and not row.get('projection_privacy_refusal')
    chain.scan()
    assert chain.saved == ['new', 'newer', 'old']


@pytest.mark.parametrize('why', ['unreadable', 'not_listed'])
def test_what_is_not_known_or_not_listed_waits_in_its_place(chain, monkeypatch, why):
    """A failed read ends soon. Nothing is parked because of it."""
    switch_on_unreadable(monkeypatch) if why == 'unreadable' else nothing_can_be_listed(monkeypatch)
    was = deepcopy(chain.client.rows)
    assert chain.walk().stop == 'privacy_blocked'
    assert chain.saved == [] and chain.client.rows == was
    chain.knows(before(BORDER))
    chain.walk()
    assert chain.saved == ['new', 'newer']


def test_another_privacy_reason_wins(chain):
    chain.client.rows['users', chain.owner]['migration_status'] = 'pending'
    chain.walk()
    for name in ('old', 'new', 'newer'):
        assert chain.state(name) in ('quarantine_held', 'pending')
    assert chain.saved == []
