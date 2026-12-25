"""X posts wait for the memory provider, cost a fixed number of paid calls, and are never written after a disconnect."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database import x_posts
from models.memory_contracts import MemoryExtractionError
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import x_connector
from utils.memory.promotion_flex import PromotionFlexDeferred

START = datetime(2026, 1, 5, 3, tzinfo=timezone.utc)
CONNECTION = ('users', 'u', 'integrations', 'x')
HALF_DAY = timedelta(hours=12)
CONNECTED = {
    'connected': True,
    'x_user_id': '7',
    'handle': 'sam',
    'access_token': 'synthetic',
    'expires_at': '2999-01-01T00:00:00+00:00',
}


def path(post_id):
    return ('users', 'u', 'x_posts', str(post_id))


class World:
    """One connected account, a clock, and a provider that is up or down. Syncs run the real code."""

    def __init__(self, monkeypatch):
        self.store = StrictFirestore({CONNECTION: CONNECTED})
        self.now = START
        self.down = False
        self.sent: list[str] = []
        self.during_call = lambda: None
        self.fallbacks = Mock()
        self.indexed: list[str] = []
        self.api = AsyncMock(return_value={})
        posts = SimpleNamespace(
            stream=self._stream,
            where=lambda **_k: SimpleNamespace(stream=self._stream),
            document=lambda post_id: path(post_id),
            count=lambda: SimpleNamespace(get=lambda: [[SimpleNamespace(value=0)]]),
        )
        monkeypatch.setattr(x_posts, '_posts_ref', lambda _uid: posts)
        monkeypatch.setattr(x_posts, 'get_firestore_client', lambda: self.store)
        monkeypatch.setattr(x_posts, 'account_deletion_blocks_user_work', lambda _uid: False)
        monkeypatch.setattr(x_posts, 'datetime', SimpleNamespace(now=lambda _tz: self.now))
        monkeypatch.setattr(x_posts, 'db', SimpleNamespace(get_all=self._get_all, batch=self._batch))
        monkeypatch.setattr(x_connector, 'account_deletion_blocks_user_work', lambda _uid: False)
        monkeypatch.setattr(x_connector, 'extract_memories_from_text', self._extract)
        monkeypatch.setattr(x_connector, 'record_fallback', self.fallbacks)
        monkeypatch.setattr(x_connector, '_api_get', self.api)
        monkeypatch.setattr(x_connector.users_db, 'get_integration', lambda *_a: deepcopy(self.store.rows[CONNECTION]))
        monkeypatch.setattr(x_connector.users_db, 'set_integration', lambda *_a: None)
        monkeypatch.setattr(
            x_connector,
            'upsert_x_post_vectors_batch',
            lambda _uid, items: self.indexed.extend(i['post_id'] for i in items),
        )

    def _stream(self):
        for key, row in list(self.store.rows.items()):
            if key[2] == 'x_posts':
                yield SimpleNamespace(id=key[3], to_dict=lambda row=row: deepcopy(row))

    def _get_all(self, keys):
        return [SimpleNamespace(id=key[3], exists=key in self.store.rows) for key in keys]

    def _batch(self):
        def merge(key, fields, merge):
            self.store.rows.setdefault(key, {}).update(fields)

        return SimpleNamespace(set=merge, commit=lambda: None)

    def _extract(self, _uid, text, _source, *, strict=False, llm=None):
        # The real extractor answers an outage with an empty list unless it is asked to be strict.
        self.sent.append(text)
        self.during_call()
        if self.down and strict:
            raise MemoryExtractionError('external_text_memory_extractor')
        return []

    def add(self, post_id, text='I moved to Lisbon', **fields):
        self.store.rows[path(post_id)] = {'id': str(post_id), 'text': text, 'ingested_at': self.now, **fields}

    def status(self, post_id):
        return self.store.rows[path(post_id)].get('memory_extraction_status')

    async def sync(self):
        return await x_connector.sync_x_for_user('u')


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


async def test_a_post_waits_out_an_outage_and_is_then_read(world):
    world.add(1)
    world.down = True
    await world.sync()
    assert world.status(1) is None

    world.down = False
    world.now += HALF_DAY
    await world.sync()
    assert (world.status(1), len(world.sent)) == (x_posts.MEMORY_EXTRACTION_COMPLETED, 2)


async def test_one_post_costs_at_most_eight_calls_and_then_is_given_up_not_completed(world):
    world.add(1)
    world.down = True
    for _ in range(20):
        await world.sync()
        world.now += HALF_DAY
    assert len(world.sent) == 8
    assert world.status(1) == x_posts.MEMORY_EXTRACTION_GIVEN_UP
    assert 'memory_extracted_at' not in world.store.rows[path(1)]
    outcomes = [call.kwargs['outcome'] for call in world.fallbacks.call_args_list]
    assert outcomes == ['degraded'] * 8 + ['exhausted']

    world.down = False
    await world.sync()
    assert len(world.sent) == 8


async def test_repeated_manual_syncs_do_not_use_up_the_tries(world):
    world.add(1)
    world.down = True
    for _ in range(30):
        await world.sync()
        world.now += timedelta(minutes=1)
    assert len(world.sent) == 1


async def test_two_syncs_at_once_make_one_call(world):
    world.add(1)

    def second_sync():
        world.during_call = lambda: None
        x_connector._extract_and_index('u', [dict(world.store.rows[path(1)])])

    world.during_call = second_sync
    await world.sync()
    assert len(world.sent) == 1
    assert world.store.rows[path(1)]['memory_extraction_attempts'] == 1


async def test_a_crash_during_the_call_still_counts(world):
    world.add(1)
    world.during_call = Mock(side_effect=SystemExit)
    with pytest.raises(SystemExit):
        await world.sync()
    assert world.store.rows[path(1)]['memory_extraction_attempts'] == 1


async def test_a_sync_after_a_long_outage_stays_small(world):
    """The newest 600 posts wait; one sync sends at most ten calls, and each post still gets its turn."""
    for number in range(1000):
        world.add(number, text=f'post {number} ' + 'x' * 1000, ingested_at=START + timedelta(seconds=number))
    await world.sync()
    assert len(world.sent) == 10
    given_up = [n for n in range(1000) if world.status(n) == x_posts.MEMORY_EXTRACTION_GIVEN_UP]
    assert given_up == list(range(400))
    assert {str(n) for n in given_up} <= set(world.indexed)  # still searchable
    for _ in range(8):
        await world.sync()
    assert all(world.status(n) == x_posts.MEMORY_EXTRACTION_COMPLETED for n in range(400, 1000))
    assert sum(text.count('post ') for text in world.sent) == 600


async def test_posts_that_keep_failing_do_not_hold_up_newer_ones(world):
    world.add(1, memory_extraction_attempts=3)
    world.add(2, ingested_at=START + timedelta(days=1))
    ready, _ = x_posts.get_pending_memory_extraction_posts('u')
    assert [post['id'] for post in ready] == ['2', '1']


@pytest.mark.parametrize(
    'change',
    [
        lambda rows: rows[CONNECTION].update(connected=False),
        lambda rows: rows.pop(CONNECTION),
        lambda rows: rows.pop(path(1)),
        lambda rows: rows.update({('account_deletions', 'u'): {'wipe_status': 'pending'}}),
    ],
    ids=['disconnected', 'never connected', 'post deleted', 'account being deleted'],
)
def test_nothing_is_sent_or_written_for_a_post_or_account_that_is_gone(world, change):
    world.add(1)
    post = dict(world.store.rows[path(1)])
    change(world.store.rows)
    before = deepcopy(world.store.rows)
    assert x_connector._extract_and_index('u', [post]) == 0
    assert world.sent == []
    assert world.store.rows == before


def test_a_post_deleted_during_the_call_is_not_created_again(world):
    world.add(1)
    world.add(2)
    world.during_call = lambda: world.store.rows.pop(path(1))
    x_connector._extract_and_index('u', [dict(world.store.rows[path(n)]) for n in (1, 2)])
    assert path(1) not in world.store.rows
    assert world.status(2) == x_posts.MEMORY_EXTRACTION_COMPLETED


def test_giving_up_does_not_replace_a_success(world):
    world.add(1, memory_extraction_status=x_posts.MEMORY_EXTRACTION_COMPLETED)
    assert x_posts.give_up_memory_extraction('u', ['1', 'gone']) == 0
    assert world.status(1) == x_posts.MEMORY_EXTRACTION_COMPLETED


def test_a_scheduled_run_without_time_left_costs_no_try(world):
    world.add(1)
    refuse = Mock(side_effect=PromotionFlexDeferred('job_budget'))
    with pytest.raises(PromotionFlexDeferred):
        x_connector._extract_and_index('u', [dict(world.store.rows[path(1)])], llm=object(), before_claim=refuse)
    assert world.sent == [] and 'memory_extraction_attempts' not in world.store.rows[path(1)]


def test_the_public_timeline_does_not_move_the_cursor_past_posts_it_did_not_return(world):
    world.add(100, fetched_from='oauth')
    world.add(900, fetched_from=x_posts.SOURCE_PUBLIC_TIMELINE)
    world.add(50)
    assert x_posts.get_newest_tweet_id('u') == '100'


async def test_a_fallback_sync_labels_its_posts(world, monkeypatch):
    tweet = SimpleNamespace(id='900', text='hello', created_at='2026-01-01')
    world.api.side_effect = TimeoutError()
    monkeypatch.setattr(x_connector.social, 'is_rapid_api_configured', lambda: True)
    monkeypatch.setattr(
        x_connector.social, 'get_twitter_timeline', AsyncMock(return_value=SimpleNamespace(timeline=[tweet]))
    )
    await world.sync()
    assert world.store.rows[path(900)]['fetched_from'] == x_posts.SOURCE_PUBLIC_TIMELINE


def test_a_post_the_official_api_returned_keeps_its_label(world):
    world.add(1, fetched_from='oauth')
    posts = [{'id': n, 'text': 'hi', 'fetched_from': x_posts.SOURCE_PUBLIC_TIMELINE} for n in ('1', '2')]
    assert x_posts.save_x_posts('u', posts) == 1
    assert world.store.rows[path(1)]['fetched_from'] == 'oauth'
    assert world.store.rows[path(2)]['fetched_from'] == x_posts.SOURCE_PUBLIC_TIMELINE
