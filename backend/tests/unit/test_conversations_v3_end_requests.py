"""End request measurement, the same for every account (utils/conversations/v3/end_requests.py).

The arrival of an End request is kept for every account, whatever its experiments, and two stamps on
the derived conversation row (``v3_end_requested_at``, ``v3_first_title_at``) plus the End request series
are produced by one rule for accounts with and without ``end_open_conversation``. Nothing here may
change an End, a builder pass or a write: the stamps ride writes that happen anyway and a Redis fault
only leaves a conversation unmeasured.

The tap instant the app sends with every End request (``X-Omi-End-Tapped-At``) is read for every account
too, kept beside the arrival, stamped by the same settle write (``v3_end_tapped_at``) and timed by the End
tap series. A request without the header, or with an unusable one, is handled exactly as before.
"""

import inspect
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from prometheus_client import REGISTRY

from config import reliability_experiments
from database import conversations as conversations_db
from database import conversations_v3 as store, conversations_v3_leases as leases
from database import conversations_v3_collisions as collisions
from database import conversations_v3_processing as writers
from routers import conversations
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from tests.unit.test_conversation_persistence_transaction_expiry import _FakeFirestoreClient
from utils.conversations import lifecycle, process_conversation as process
from utils.conversations.v3 import end_requests, manual_cuts, metrics, planner, policy, service, summary_wake

# The last speech of the conversation under test, a minute ago: the passes below store their summary now.
AT = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=60)
UID = 'synthetic'
CID = ('users', UID, 'conversations', 'c')
ARMS = ['', 'end_open_conversation']


def after(seconds):
    return AT + timedelta(seconds=seconds)


def header(seconds):
    """The tap header as the app writes it, for the instant ``seconds`` after the last speech."""
    return f'{after(seconds).timestamp():.3f}'


class _Pipeline:
    def __init__(self, owner):
        self.owner, self.steps = owner, []

    def zadd(self, key, mapping):
        self.steps.append(lambda: self.owner.sets.setdefault(key, {}).update(mapping))

    def zremrangebyscore(self, key, low, high):
        def run():
            kept = self.owner.sets.get(key, {})
            for member in [m for m, score in kept.items() if score <= high]:
                del kept[member]

        self.steps.append(run)

    def zremrangebyrank(self, key, first, last):
        def run():
            kept = self.owner.sets.get(key, {})
            ordered = sorted(kept, key=kept.get)
            # Redis counts a negative rank from the end; a range that ends before the first rank is empty.
            for member in ordered[first : max(0, len(ordered) + last + 1)]:
                del kept[member]

        self.steps.append(run)

    def expire(self, key, seconds):
        self.steps.append(lambda: self.owner.expiry.__setitem__(key, seconds))

    def execute(self):
        self.owner.round_trips += 1
        if self.owner.down:
            raise ConnectionError('redis is down')
        for step in self.steps:
            step()


class FakeRedis:
    """The sorted-set calls the module makes, in memory."""

    def __init__(self):
        self.sets, self.expiry, self.round_trips, self.down = {}, {}, 0, False

    def pipeline(self, transaction=True):
        assert transaction is False
        return _Pipeline(self)

    def zrangebyscore(self, key, low, high, start=None, num=None, withscores=False):
        self.round_trips += 1
        if self.down:
            raise ConnectionError('redis is down')
        assert withscores and (start, num) == (0, 1)
        found = sorted((score, member) for member, score in self.sets.get(key, {}).items() if low <= score <= high)
        return [(member.encode(), score) for score, member in found[:num]]

    def instants(self, uid=UID):
        return sorted(
            datetime.fromtimestamp(s, timezone.utc) for s in self.sets.get(end_requests._key(uid), {}).values()
        )

    def members(self, uid=UID):
        return sorted(self.sets.get(end_requests._key(uid), {}))


@pytest.fixture
def log(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(end_requests, '_client', lambda: fake)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')  # the key is staged, as every shared Redis key is
    return fake


@pytest.fixture
def strict(monkeypatch):
    client = StrictFirestore()
    monkeypatch.setattr(leases, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: client)

    def transactional(body):
        def run(tx, *args, **kwargs):
            with client.lock:
                return body(tx, *args, **kwargs)

        return run

    monkeypatch.setattr(store.firestore, 'transactional', transactional)
    return client


def sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


class Series:
    """What the End request series were given since the test began, read from the registry."""

    def __init__(self):
        self.start = self.read()

    @staticmethod
    def read():
        return {
            'matched': sample('omi_conversations_v3_end_request_matches_total', result='matched'),
            'missing': sample('omi_conversations_v3_end_request_matches_total', result='missing'),
            'summary': sample('omi_conversations_v3_end_request_to_summary_seconds_count'),
            'summary_sum': sample('omi_conversations_v3_end_request_to_summary_seconds_sum'),
            'title': sample('omi_conversations_v3_end_request_to_title_seconds_count'),
            'title_sum': sample('omi_conversations_v3_end_request_to_title_seconds_sum'),
            **{
                f'tap_{name}{suffix}': sample(f'omi_conversations_v3_end_tap_to_{name}_seconds{kind}')
                for name in ('request', 'summary', 'title')
                for suffix, kind in (('', '_count'), ('_sum', '_sum'))
            },
            **{
                f'tap_{result}': sample('omi_conversations_v3_end_request_taps_total', result=result)
                for result in metrics.END_TAP_RESULTS
            },
        }

    def moved(self):
        now = self.read()
        return {name: now[name] - self.start[name] for name in now if now[name] != self.start[name]}


@pytest.fixture
def series():
    return Series()


# --- the request log and the match rule -------------------------------------------------------------------


@pytest.mark.parametrize(
    'arrivals,expected',
    [
        ([], None),
        ([-61], None),
        ([-60], -60),
        ([600], 600),
        ([601], None),
        ([-61, 601], None),
        ([5, 20], 5),  # a repeated or retried End follows the one the person pressed
        ([-300, 12, 900], 12),
    ],
)
def test_match_is_the_earliest_request_within_the_window_around_the_last_speech(log, arrivals, expected):
    for seconds in arrivals:
        end_requests.note(UID, after(seconds))
    found = end_requests.match(UID, AT, after(3600))
    assert found == (None if expected is None else end_requests.EndRequest(after(expected), None))
    # Another account's requests are never this account's.
    assert end_requests.match('someone else', AT, after(3600)) is None


def test_match_leaves_out_the_end_of_the_conversation_before_a_short_one(log):
    end_requests.note(UID, after(-25))  # the End of the conversation before
    end_requests.note(UID, after(3))  # this conversation's own End
    assert end_requests.match(UID, AT, after(60), started_at=after(-20)).at == after(3)
    # Without the first-speech bound the earlier End is inside the window: that is what the bound is for.
    assert end_requests.match(UID, AT, after(60)).at == after(-25)


def test_match_never_takes_a_request_from_after_now(log):
    end_requests.note(UID, after(30))
    assert end_requests.match(UID, AT, after(10)) is None
    assert end_requests.match(UID, AT, after(30)).at == after(30)


@pytest.mark.parametrize('finished', [None, 'yesterday', 0])
def test_match_without_a_usable_last_speech_reads_nothing(log, finished):
    end_requests.note(UID, AT)
    trips = log.round_trips
    assert end_requests.match(UID, finished, after(60)) is None
    assert log.round_trips == trips


def test_a_naive_last_speech_is_read_as_utc(log):
    end_requests.note(UID, after(4))
    assert end_requests.match(UID, AT.replace(tzinfo=None), after(60)).at == after(4)


def test_note_keeps_a_bounded_recent_list_that_expires(log):
    end_requests.note(UID, AT - end_requests.KEEP - timedelta(seconds=1))
    for seconds in range(end_requests.MAX_PER_ACCOUNT + 5):
        end_requests.note(UID, after(seconds))
    kept = log.instants()
    assert len(kept) == end_requests.MAX_PER_ACCOUNT and kept[0] == after(5) and kept[-1] == after(36)
    assert log.expiry[end_requests._key(UID)] == end_requests.KEEP.total_seconds()
    # One round trip per note, whatever it trims.
    assert log.round_trips == end_requests.MAX_PER_ACCOUNT + 6


def test_a_redis_fault_is_harmless_everywhere(log, series):
    log.down = True
    assert end_requests.note(UID, AT) is None
    assert end_requests.match(UID, AT, after(60)) is None
    row = derived(manual_end=True)
    assert end_requests.at_summary(UID, row, after(40), titled('Launch plan')) == {}
    assert series.moved() == {'missing': 1}


def test_the_client_is_bounded(monkeypatch):
    from database import redis_connection

    made = []
    monkeypatch.setattr(redis_connection, 'create_bounded_redis_client', lambda seconds: made.append(seconds) or 'c')
    end_requests._client.cache_clear()
    try:
        assert end_requests._client() == 'c' and end_requests._client() == 'c'
        assert made == [end_requests.REDIS_TIMEOUT_SECONDS] and made[0] <= 0.25
    finally:
        end_requests._client.cache_clear()


# --- the End routes note every account's request -----------------------------------------------------------


@pytest.fixture
def end_route(monkeypatch):
    """POST /v1/conversations with nothing in progress: the route's own steps, no database."""
    record = Mock(return_value='cut-1')
    monkeypatch.setattr(manual_cuts.cuts_db, 'record', record)
    monkeypatch.setattr(manual_cuts.triggers, 'enqueue', Mock())
    monkeypatch.setattr(manual_cuts, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(manual_cuts, 'v3_intake_held_out', lambda uid: False)
    monkeypatch.setattr(conversations, 'retrieve_in_progress_conversation', lambda uid: None)
    monkeypatch.setattr(conversations, 'finish_live_window', lambda uid, window_id=None, **kw: None)
    return record


@pytest.mark.parametrize('experiments', ARMS)
def test_the_end_route_notes_the_request_with_the_experiment_off_and_on(monkeypatch, log, end_route, experiments):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    with pytest.raises(HTTPException) as missing:
        conversations.process_in_progress_conversation(None, UID, None, None, None, after(2))
    assert missing.value.status_code == 404
    # The same note for both accounts; only the flagged one also stores the experiment's own cut.
    assert log.instants() == [after(2)]
    assert end_route.called is bool(experiments)
    # An app build from before the tap header: the kept member is the arrival alone, as it always was.
    assert log.members() == [f'{after(2).timestamp():.3f}']


def test_the_end_route_is_unchanged_by_a_redis_fault(monkeypatch, log, end_route):
    monkeypatch.setenv(reliability_experiments.ENV, 'end_open_conversation')
    log.down = True
    with pytest.raises(HTTPException) as missing:
        conversations.process_in_progress_conversation(None, UID, None)
    assert missing.value.status_code == 404 and end_route.called and log.instants() == []


@pytest.mark.asyncio
async def test_the_arrival_is_taken_before_the_end_checkpoint_wait(monkeypatch):
    seen = {}

    async def wait(uid, checkpoint_id, lane):
        seen['waited'] = datetime.now(timezone.utc)
        return {'conversation_id': 'r'}

    def ended(request, uid, ended_at, response, checkpoint, arrived_at, tapped_at):
        seen.update(arrived=arrived_at, checkpoint=checkpoint, tapped=tapped_at)
        return 'answer'

    monkeypatch.setattr(conversations.end_checkpoint, 'identifier', lambda end_id: end_id)
    monkeypatch.setattr(conversations.end_checkpoint, 'wait', wait)
    monkeypatch.setattr(conversations, 'process_in_progress_conversation', ended)
    before = datetime.now(timezone.utc)
    answer = await conversations.end_conversation_with_checkpoint(None, UID, None, 'end-1', 'live', None, None, '12.5')
    assert answer == 'answer'
    assert before <= seen['arrived'] <= seen['waited'] and seen['checkpoint'] == {'conversation_id': 'r'}
    # The tap header goes on as sent; the wait neither reads nor moves it.
    assert seen['tapped'] == '12.5'


def test_finalize_by_id_notes_a_client_request_and_not_the_end_routes_inner_call(monkeypatch, log):
    def gone(uid, cid, **kwargs):
        raise HTTPException(status_code=404, detail='gone')

    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', gone)
    with pytest.raises(HTTPException):
        conversations.finalize_conversation('c', None, None, UID)
    assert log.instants() == []
    with pytest.raises(HTTPException):
        conversations.finalize_conversation('c', None, SimpleNamespace(headers={}), UID)
    assert len(log.instants()) == 1


# --- the tap instant the app sends with every End request --------------------------------------------------


@pytest.mark.parametrize(
    'value,expected',
    [
        (None, 'absent'),  # an app build from before the header
        (12.5, 'absent'),  # not a header value at all (the route called without one)
        ('', 'malformed'),
        ('soon', 'malformed'),
        ('nan', 'malformed'),
        ('inf', 'malformed'),
        ('1e400', 'malformed'),
        (header(0), 'accepted'),
        (header(-2), 'accepted'),
        (header(5), 'accepted'),  # the phone's clock slightly ahead of the server's
        (header(5.002), 'ahead'),
        (header(3600), 'ahead'),
        (header(-600), 'accepted'),
        (header(-600.002), 'stale'),
        (header(-86400), 'stale'),
        ('0', 'stale'),
    ],
)
def test_a_tap_is_accepted_only_when_plausible_against_the_arrival(value, expected):
    tapped, result = end_requests.read_tap(value, AT)
    assert result == expected and result in metrics.END_TAP_RESULTS
    assert (tapped is not None) == (expected == 'accepted')
    if tapped is not None:
        assert tapped == datetime.fromtimestamp(float(value), timezone.utc)


def test_the_bounds_follow_the_waits_between_the_tap_and_the_request():
    # Ahead is clock skew only; behind covers the app's bounded waits many times over and no more than the
    # tap-to-request series can show.
    assert end_requests.TAP_MAX_AHEAD == manual_cuts.ENDED_AT_MAX_AHEAD == timedelta(seconds=5)
    assert end_requests.TAP_MAX_BEHIND == manual_cuts.ENDED_AT_MAX_BEHIND == timedelta(minutes=10)
    assert metrics.TAP_TO_REQUEST_SECONDS_BUCKETS[-1] == end_requests.TAP_MAX_BEHIND.total_seconds()


@pytest.mark.parametrize('experiments', ARMS)
def test_tap_counts_every_request_and_times_an_accepted_tap_for_both_kinds_of_account(monkeypatch, series, experiments):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    assert end_requests.tap(UID, header(3), after(5)) == after(3)
    assert series.moved() == {'tap_accepted': 1, 'tap_request': 1, 'tap_request_sum': 2.0}
    # A tap the phone's clock puts after the arrival is zero seconds, never negative.
    assert end_requests.tap(UID, header(7), after(5)) == after(7)
    assert series.moved() == {'tap_accepted': 2, 'tap_request': 2, 'tap_request_sum': 2.0}
    # Anything else is counted and timed nowhere.
    for value, result in ((None, 'absent'), ('soon', 'malformed'), (header(60), 'ahead'), (header(-900), 'stale')):
        assert end_requests.tap(UID, value, after(5)) is None
        assert series.moved()[f'tap_{result}'] == 1
    assert series.moved()['tap_request'] == 2


def test_tap_never_raises(monkeypatch, series):
    monkeypatch.setattr(end_requests, 'read_tap', Mock(side_effect=RuntimeError('boom')))
    assert end_requests.tap(UID, header(3), after(5)) is None
    monkeypatch.undo()
    monkeypatch.setattr(metrics, 'observe_end_tap', Mock(side_effect=RuntimeError('boom')))
    assert end_requests.tap(UID, header(3), after(5)) == after(3)
    assert series.moved() == {}


def test_note_keeps_the_tap_beside_the_arrival_and_match_returns_both(log):
    end_requests.note(UID, after(5), after(3))
    assert log.instants() == [after(5)], 'the score is still the arrival'
    assert end_requests.match(UID, AT, after(60)) == end_requests.EndRequest(after(5), after(3))
    # One round trip per note, with or without a tap.
    assert log.round_trips == 2


def test_the_earliest_request_brings_its_own_tap(log):
    end_requests.note(UID, after(20), after(19))  # the same End sent again
    end_requests.note(UID, after(5), after(3))
    end_requests.note(UID, after(40))
    assert end_requests.match(UID, AT, after(60)) == end_requests.EndRequest(after(5), after(3))


@pytest.mark.parametrize('member', ['{at}', '{at}:', '{at}:soon', '{at}:nan', '{at}:1e400'])
def test_a_kept_request_without_a_readable_tap_is_matched_by_its_arrival(log, member):
    # A member written before the tap existed, or one whose tap part cannot be read.
    at = after(5).timestamp()
    log.sets[end_requests._key(UID)] = {member.format(at=f'{at:.3f}'): at}
    assert end_requests.match(UID, AT, after(60)) == end_requests.EndRequest(after(5), None)


def test_the_route_reads_the_tap_header_for_every_account_and_hides_it_from_the_schema():
    for route in (conversations.end_conversation_with_checkpoint,):
        tapped = inspect.signature(route).parameters['tapped_at'].default
        assert tapped.alias == end_requests.TAPPED_AT_HEADER == 'X-Omi-End-Tapped-At'
        assert tapped.default is None and tapped.include_in_schema is False
    # The End time header of end_open_conversation keeps its own name and its own reader.
    assert manual_cuts.ENDED_AT_HEADER == 'X-Omi-Ended-At' != end_requests.TAPPED_AT_HEADER


@pytest.mark.parametrize('experiments', ARMS)
def test_the_end_route_keeps_the_tap_with_the_experiment_off_and_on(monkeypatch, log, series, end_route, experiments):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    with pytest.raises(HTTPException) as missing:
        conversations.process_in_progress_conversation(None, UID, None, None, None, after(5), header(3))
    assert missing.value.status_code == 404
    # The same note and the same samples for both accounts.
    assert end_requests.match(UID, AT, after(60)) == end_requests.EndRequest(after(5), after(3))
    assert series.moved() == {'tap_accepted': 1, 'tap_request': 1, 'tap_request_sum': 2.0}
    # The experiment's own End is stored exactly as without the tap: at the arrival, never at the tap.
    assert end_route.called is bool(experiments)
    if experiments:
        assert abs(end_route.call_args.args[1] - datetime.now(timezone.utc)) < timedelta(seconds=30)
        assert end_route.call_args.args[1] != after(3)


@pytest.mark.parametrize('experiments', ARMS)
@pytest.mark.parametrize(
    'value,result', [(None, 'absent'), ('soon', 'malformed'), (header(3600), 'ahead'), (header(-3600), 'stale')]
)
def test_an_unusable_tap_changes_nothing_but_its_count(monkeypatch, log, series, end_route, experiments, value, result):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    with pytest.raises(HTTPException) as missing:
        conversations.process_in_progress_conversation(None, UID, None, None, None, after(5), value)
    assert missing.value.status_code == 404
    assert log.members() == [f'{after(5).timestamp():.3f}'], 'kept as a request without a tap'
    assert end_route.called is bool(experiments)
    assert series.moved() == {f'tap_{result}': 1}


def test_the_end_route_with_a_tap_is_unchanged_by_a_redis_fault(monkeypatch, log, series, end_route):
    monkeypatch.setenv(reliability_experiments.ENV, 'end_open_conversation')
    log.down = True
    with pytest.raises(HTTPException) as missing:
        conversations.process_in_progress_conversation(None, UID, None, None, None, after(5), header(3))
    assert missing.value.status_code == 404 and end_route.called and log.instants() == []
    # The wait from the tap to the arrival needs no Redis.
    assert series.moved() == {'tap_accepted': 1, 'tap_request': 1, 'tap_request_sum': 2.0}


def test_finalize_by_id_carries_no_tap_and_is_not_counted_as_a_request_without_one(monkeypatch, log, series):
    def gone(uid, cid, **kwargs):
        raise HTTPException(status_code=404, detail='gone')

    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', gone)
    with pytest.raises(HTTPException):
        conversations.finalize_conversation('c', None, SimpleNamespace(headers={}), UID)
    assert len(log.members()) == 1 and ':' not in log.members()[0]
    assert series.moved() == {}


# --- the title stamp ---------------------------------------------------------------------------------------


def derived(**extra):
    return {
        'id': 'c',
        'v3_derived': True,
        'kind': 'conversation',
        'created_at': after(-300),
        'started_at': after(-300),
        'finished_at': AT,
        'structured': {},
        'transcript_segments': [{'text': 'word ' * 400, 'start': 0, 'end': 10, 'is_user': False}],
        **extra,
    }


def titled(title):
    return SimpleNamespace(status='completed', structured=SimpleNamespace(title=title))


@pytest.mark.parametrize(
    'prior,write,stamped',
    [
        ({}, {'v3_derived': True, 'structured': {'title': 'Launch plan'}}, True),
        ({'v3_derived': True, 'structured': {'title': ''}}, {'structured': {'title': 'Launch plan'}}, True),
        # A placeholder is not a title yet.
        ({'v3_derived': True, 'structured': {'title': 'Untitled'}}, {'structured': {'title': 'Launch plan'}}, True),
        ({'v3_derived': True}, {'structured': {'title': 'Processing...'}}, False),
        ({'v3_derived': True}, {'structured': {'title': ''}}, False),
        ({'v3_derived': True}, {'structured': None}, False),
        # Already titled, with or without the stamp: never set afterwards.
        ({'v3_derived': True, 'structured': {'title': 'Old'}}, {'structured': {'title': 'New'}}, False),
        (
            {'v3_derived': True, metrics.FIRST_TITLE_FIELD: AT, 'structured': {'title': ''}},
            {'structured': {'title': 'Again'}},
            False,
        ),
        ({'v3_derived': True}, {metrics.FIRST_TITLE_FIELD: AT, 'structured': {'title': 'Kept'}}, False),
        # Not a derived conversation, or a backfilled one.
        ({}, {'structured': {'title': 'Legacy'}}, False),
        ({'recording': True}, {'structured': {'title': 'Recording'}}, False),
        ({'v3_derived': True, 'backfilled': True}, {'structured': {'title': 'History'}}, False),
    ],
)
def test_first_title_stamp_is_set_once_by_the_write_that_brings_the_first_valid_title(prior, write, stamped):
    assert metrics.first_title_stamp(prior, write, AT) == ({metrics.FIRST_TITLE_FIELD: AT} if stamped else {})


@pytest.fixture
def notes_writer(monkeypatch):
    client = _FakeFirestoreClient(
        {'id': 'c', 'status': 'completed', 'data_protection_level': 'standard', 'sync_content_revision': 3}
    )
    monkeypatch.setattr(conversations_db, 'db', client)
    monkeypatch.setattr(conversations_db, 'invalidate_people_stats_cache', lambda _: None)
    monkeypatch.setattr(conversations_db, '_sync_conversation_search_index', lambda *_: None)
    monkeypatch.setattr(conversations_db, '_delete_conversation_search_index', lambda *_: None)
    return client


def notes(title='Launch plan'):
    return {
        'id': 'c',
        'status': 'completed',
        'sync_content_revision': 3,
        'data_protection_level': 'standard',
        'structured': {'title': title, 'overview': 'Synthetic summary'},
    }


@pytest.mark.parametrize('experiments', ARMS)
def test_the_notes_write_stamps_the_first_title_in_its_own_write_and_only_once(monkeypatch, notes_writer, experiments):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    notes_writer.document.update(v3_derived=True, manual_end=True, finished_at=AT)
    before = datetime.now(timezone.utc)
    assert conversations_db.persist_processing_result_with_lifecycle(UID, notes())
    assert len(notes_writer.commits) == 1, 'the stamp rides the notes write'
    assert before <= notes_writer.commits[0][metrics.FIRST_TITLE_FIELD] <= datetime.now(timezone.utc)
    notes_writer.document.update(notes_writer.commits[0])
    assert conversations_db.persist_processing_result_with_lifecycle(UID, notes('Another title'))
    assert metrics.FIRST_TITLE_FIELD not in notes_writer.commits[1]


def test_the_notes_write_leaves_other_rows_without_a_title_stamp(notes_writer):
    assert conversations_db.persist_processing_result_with_lifecycle(UID, notes())  # not a derived conversation
    assert metrics.FIRST_TITLE_FIELD not in notes_writer.commits[0]
    notes_writer.document.update(v3_derived=True, structured={'title': 'Titled before the stamp existed'})
    assert conversations_db.persist_processing_result_with_lifecycle(UID, notes())
    assert metrics.FIRST_TITLE_FIELD not in notes_writer.commits[1]


def test_the_live_title_write_stamps_the_title_it_publishes(strict):
    strict.rows[CID] = {
        'v3_derived': True,
        'status': 'in_progress',
        'tile_state': 'live',
        'sync_content_revision': 1,
        policy.LIVE_TITLE_STATE: 'attempted',
    }
    token = leases.acquire(UID, 'builder', firestore_client=strict)
    before = datetime.now(timezone.utc)
    assert store.write_live_title_preview(UID, token, 'c', 1, title='Launch plan', firestore_client=strict)
    assert strict.rows[CID]['structured']['title'] == 'Launch plan'
    assert before <= strict.rows[CID][metrics.FIRST_TITLE_FIELD] <= datetime.now(timezone.utc)


def test_the_builder_commit_stamps_a_first_title_and_keeps_it_on_later_commits(monkeypatch, strict):
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', property(lambda snapshot: 1), raising=False)
    monkeypatch.setattr(store, 'encrypt', lambda value, uid: value)
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', lambda row, *a, **kw: deepcopy(row))
    monkeypatch.setenv('CONVERSATIONS_V3_SKIP_UNCHANGED_WRITES', 'on')
    source = ('users', UID, 'conversations', 'r')
    strict.rows[source] = {'recording': True, 'v3_pending': True}
    token = leases.acquire(UID, 'builder', firestore_client=strict)
    row = {
        'id': 'c',
        'v3_derived': True,
        'status': 'in_progress',
        'started_at': AT,
        'finished_at': AT,
        'v3_recording_ids': ['r'],
        'transcript_segments': [],
        'structured': {'title': ''},
    }

    def commit(planned, existing):
        recordings = {'r': {**strict.rows[source], 'id': 'r', '_v3_revision': 1}}
        loaded = {'c': {**existing, '_v3_revision': 1}} if existing else {}
        store.commit_projection(UID, token, recordings, loaded, [planned], [], firestore_client=strict)
        return dict(strict.rows[CID])

    untitled = commit(row, None)
    assert metrics.FIRST_TITLE_FIELD not in untitled
    before = datetime.now(timezone.utc)
    first = commit({**untitled, 'structured': {'title': 'Launch plan'}}, untitled)
    stamp = first[metrics.FIRST_TITLE_FIELD]
    assert before <= stamp <= datetime.now(timezone.utc)
    # The planner builds the next row from the stored one, so the stamp is carried, never moved.
    again = commit({**first, 'structured': {'title': 'A better title'}}, first)
    assert again['structured']['title'] == 'A better title' and again[metrics.FIRST_TITLE_FIELD] == stamp


# --- the End request stamp and the series, one rule for both kinds of account -----------------------------


@pytest.fixture
def summary_pass(monkeypatch, strict):
    """service._process with the notes call stubbed and the real settle against the strict store."""
    monkeypatch.setattr(writers, 'begin_processing', lambda *a, **kw: True)
    monkeypatch.setattr(lifecycle, 'complete', lambda *a: pytest.fail('skipped notes'))
    monkeypatch.setattr(summary_wake, 'publish', lambda *a: None)
    monkeypatch.setattr(writers, 'show_summary_stored', lambda *a, **kw: False)
    state = SimpleNamespace(title='Launch plan', settles=[])

    def notes_call(uid, language, conversation, **kw):
        kw['persistence_observer'](True)
        return titled(state.title)

    monkeypatch.setattr(process, 'process_conversation', notes_call)
    real_settle = writers.settle_processing

    def settle(*args, **kwargs):
        state.settles.append(kwargs)
        return real_settle(*args, **kwargs)

    monkeypatch.setattr(writers, 'settle_processing', settle)

    def run(row):
        stored = {
            **row,
            'status': 'completed',
            'tile_state': 'writing',
            'v3_process_pending': True,
            'summary_output_present': True,
        }
        strict.rows[CID] = dict(stored)
        token = leases.acquire(UID, 'summary-c', firestore_client=strict)
        service._process(UID, stored, token)
        leases.release(UID, 'summary-c', token, firestore_client=strict)
        return strict.rows[CID]

    state.run = run
    return state


@pytest.mark.parametrize('experiments', ARMS)
def test_both_kinds_of_account_get_the_same_row_stamp_and_the_same_samples(
    monkeypatch, log, series, summary_pass, end_route, experiments
):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    # The End request arrives 5 s after the last speech; the flagged account's row also carries the
    # experiment's own cut, which the measurement does not read.
    with pytest.raises(HTTPException):
        conversations.process_in_progress_conversation(None, UID, None, None, None, after(5))
    extra = {planner.CUT_FIELD: after(3)} if experiments else {}
    row = summary_pass.run(derived(manual_end=True, **extra))
    assert row[metrics.END_REQUESTED_FIELD] == after(5)
    assert row['v3_notes_written'] is True and row['tile_state'] == 'done'
    assert summary_pass.settles[-1]['end_requested_at'] == after(5)
    # An app build that sends no tap: no tap stamp, no tap sample, the request counted as carrying none.
    assert metrics.END_TAPPED_FIELD not in row and 'end_tapped_at' not in summary_pass.settles[-1]
    # One sample each, the same for both accounts: from the request (55 s ago) to the summary stored just
    # now, and to the title that summary brought.
    moved = series.moved()
    assert moved.pop('tap_absent') == 1
    assert set(moved) == {'matched', 'summary', 'summary_sum', 'title', 'title_sum'}
    assert (moved['matched'], moved['summary'], moved['title']) == (1, 1, 1)
    assert 55 <= moved['summary_sum'] < 85 and moved['title_sum'] == moved['summary_sum']


def test_a_title_that_was_there_before_the_end_counts_as_zero_and_a_later_one_as_its_delay(log, series, summary_pass):
    end_requests.note(UID, after(5))
    summary_pass.run(
        derived(manual_end=True, structured={'title': 'Named live'}, **{metrics.FIRST_TITLE_FIELD: after(-90)})
    )
    moved = series.moved()
    assert set(moved) == {'matched', 'summary', 'summary_sum', 'title'} and moved['title'] == 1, 'zero seconds'
    summary_pass.run(
        derived(manual_end=True, structured={'title': 'From outline'}, **{metrics.FIRST_TITLE_FIELD: after(12)})
    )
    assert series.moved()['title_sum'] == 7.0 and series.moved()['title'] == 2


def test_a_title_older_than_the_stamp_is_not_timed(log, series, summary_pass):
    end_requests.note(UID, after(5))
    row = summary_pass.run(derived(manual_end=True, structured={'title': 'Titled before the stamp existed'}))
    assert set(series.moved()) == {'matched', 'summary', 'summary_sum'}
    assert row[metrics.END_REQUESTED_FIELD] == after(5)


def test_the_stamp_is_written_once_and_a_retried_pass_observes_nothing_again(log, series, summary_pass):
    end_requests.note(UID, after(5))
    first = summary_pass.run(derived(manual_end=True))
    assert first[metrics.END_REQUESTED_FIELD] == after(5) and series.moved()['summary'] == 1
    # A later pass over the same conversation (a retry, or a second End noted since) changes neither.
    end_requests.note(UID, after(-10))
    trips = log.round_trips
    again = summary_pass.run({**first, 'id': 'c'})
    assert again[metrics.END_REQUESTED_FIELD] == after(5)
    assert 'end_requested_at' not in summary_pass.settles[-1], 'a stamped row is settled exactly as before'
    assert log.round_trips == trips, 'a stamped row costs no Redis read'
    assert series.moved()['summary'] == 1 and series.moved()['matched'] == 1


def test_a_pass_that_failed_after_its_summary_stamps_on_the_retry_without_a_second_sample(log, series, summary_pass):
    end_requests.note(UID, after(5))
    # The first attempt stored the summary (its receipt is on the row) and failed before the settle.
    row = summary_pass.run(derived(manual_end=True, **{metrics.FIRST_SUMMARY_STORED_FIELD: True}))
    assert row[metrics.END_REQUESTED_FIELD] == after(5)
    assert series.moved() == {}


def test_the_settle_never_rewrites_a_stamp(strict):
    strict.rows[CID] = {
        'id': 'c',
        'status': 'completed',
        'tile_state': 'writing',
        'v3_process_pending': True,
        metrics.END_REQUESTED_FIELD: after(5),
    }
    token = leases.acquire(UID, 'summary-c', firestore_client=strict)
    writers.settle_processing(
        UID, 'c', token, None, AT, notes=True, end_requested_at=after(99), firestore_client=strict
    )
    assert strict.rows[CID][metrics.END_REQUESTED_FIELD] == after(5)
    assert strict.rows[CID]['v3_process_pending'] is False


def test_a_skipped_settle_carries_no_stamp(strict):
    strict.rows[CID] = {'id': 'c', 'status': 'completed', 'tile_state': 'writing', 'v3_process_pending': True}
    token = leases.acquire(UID, 'summary-c', firestore_client=strict)
    writers.settle_processing(
        UID, 'c', token, None, None, skipped=True, end_requested_at=after(5), firestore_client=strict
    )
    assert metrics.END_REQUESTED_FIELD not in strict.rows[CID]


# --- the tap stamp and the End tap series, one rule for both kinds of account ------------------------------


@pytest.mark.parametrize('experiments', ARMS)
def test_both_kinds_of_account_get_the_same_tap_stamp_and_the_same_tap_samples(
    monkeypatch, log, series, summary_pass, end_route, experiments
):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    # The person pressed End 3 s after the last speech; the request arrived 2 s later.
    with pytest.raises(HTTPException):
        conversations.process_in_progress_conversation(None, UID, None, None, None, after(5), header(3))
    extra = {planner.CUT_FIELD: after(3)} if experiments else {}
    row = summary_pass.run(derived(manual_end=True, **extra))
    assert row[metrics.END_REQUESTED_FIELD] == after(5) and row[metrics.END_TAPPED_FIELD] == after(3)
    assert row['v3_notes_written'] is True and row['tile_state'] == 'done'
    assert summary_pass.settles[-1]['end_requested_at'] == after(5)
    assert summary_pass.settles[-1]['end_tapped_at'] == after(3)
    moved = series.moved()
    assert set(moved) == {
        *('matched', 'summary', 'summary_sum', 'title', 'title_sum'),
        *('tap_accepted', 'tap_request', 'tap_request_sum'),
        *('tap_summary', 'tap_summary_sum', 'tap_title', 'tap_title_sum'),
    }
    assert (moved['matched'], moved['summary'], moved['title']) == (1, 1, 1)
    assert (moved['tap_accepted'], moved['tap_request'], moved['tap_summary'], moved['tap_title']) == (1, 1, 1, 1)
    # The arrival-based samples are what they are without a tap; the tap-based ones start 2 s earlier.
    assert 55 <= moved['summary_sum'] < 85 and moved['title_sum'] == moved['summary_sum']
    assert moved['tap_request_sum'] == 2.0
    assert moved['tap_summary_sum'] == pytest.approx(moved['summary_sum'] + 2.0)
    assert moved['tap_title_sum'] == moved['tap_summary_sum']


def test_a_title_from_before_the_tap_counts_as_zero_and_a_later_one_as_its_delay(log, series, summary_pass):
    end_requests.note(UID, after(5), after(3))
    summary_pass.run(
        derived(manual_end=True, structured={'title': 'Named live'}, **{metrics.FIRST_TITLE_FIELD: after(-90)})
    )
    moved = series.moved()
    assert moved['tap_title'] == 1 and 'tap_title_sum' not in moved, 'zero seconds'
    summary_pass.run(
        derived(manual_end=True, structured={'title': 'From outline'}, **{metrics.FIRST_TITLE_FIELD: after(12)})
    )
    assert series.moved()['tap_title_sum'] == 9.0 and series.moved()['title_sum'] == 7.0


def test_the_tap_stamp_is_written_once_and_a_retried_pass_observes_nothing_again(log, series, summary_pass):
    end_requests.note(UID, after(5), after(3))
    first = summary_pass.run(derived(manual_end=True))
    assert first[metrics.END_TAPPED_FIELD] == after(3) and series.moved()['tap_summary'] == 1
    # A later pass over the same conversation, with an earlier request and tap noted since, changes neither.
    end_requests.note(UID, after(-10), after(-12))
    trips = log.round_trips
    again = summary_pass.run({**first, 'id': 'c'})
    assert (again[metrics.END_REQUESTED_FIELD], again[metrics.END_TAPPED_FIELD]) == (after(5), after(3))
    assert not {'end_requested_at', 'end_tapped_at'} & set(summary_pass.settles[-1])
    assert log.round_trips == trips, 'a stamped row costs no Redis read'
    assert series.moved()['tap_summary'] == 1 and series.moved()['summary'] == 1


def test_a_pass_that_failed_after_its_summary_stamps_the_tap_on_the_retry_without_a_sample(log, series, summary_pass):
    end_requests.note(UID, after(5), after(3))
    row = summary_pass.run(derived(manual_end=True, **{metrics.FIRST_SUMMARY_STORED_FIELD: True}))
    assert (row[metrics.END_REQUESTED_FIELD], row[metrics.END_TAPPED_FIELD]) == (after(5), after(3))
    assert series.moved() == {}


def test_a_row_stamped_without_a_tap_never_gets_one_later(log, series, summary_pass):
    # Stamped by a request that carried no tap (an older app build); a request with a tap noted afterwards
    # is not this row's.
    end_requests.note(UID, after(5), after(3))
    row = summary_pass.run(derived(manual_end=True, **{metrics.END_REQUESTED_FIELD: after(8)}))
    assert row[metrics.END_REQUESTED_FIELD] == after(8) and metrics.END_TAPPED_FIELD not in row
    assert set(series.moved()) == {'matched', 'summary', 'summary_sum', 'title', 'title_sum'}


def test_the_settle_writes_the_tap_only_together_with_the_request_and_never_rewrites_either(strict):
    def settle(row, **kwargs):
        strict.rows[CID] = {'id': 'c', 'status': 'completed', 'tile_state': 'writing', 'v3_process_pending': True}
        strict.rows[CID].update(row)
        token = leases.acquire(UID, 'summary-c', firestore_client=strict)
        writers.settle_processing(UID, 'c', token, None, AT, notes=True, firestore_client=strict, **kwargs)
        leases.release(UID, 'summary-c', token, firestore_client=strict)
        assert strict.rows[CID]['v3_process_pending'] is False
        return {
            name: strict.rows[CID][name]
            for name in (metrics.END_REQUESTED_FIELD, metrics.END_TAPPED_FIELD)
            if name in strict.rows[CID]
        }

    both = {metrics.END_REQUESTED_FIELD: after(5), metrics.END_TAPPED_FIELD: after(3)}
    assert settle({}, end_requested_at=after(5), end_tapped_at=after(3)) == both
    assert settle({}, end_requested_at=after(5)) == {metrics.END_REQUESTED_FIELD: after(5)}
    assert settle({}, end_tapped_at=after(3)) == {}, 'a tap alone is nobody\'s'
    assert settle(both, end_requested_at=after(99), end_tapped_at=after(98)) == both
    stamped = {metrics.END_REQUESTED_FIELD: after(5)}
    assert settle(stamped, end_requested_at=after(99), end_tapped_at=after(98)) == stamped


def test_a_skipped_settle_carries_no_tap_stamp(strict):
    strict.rows[CID] = {'id': 'c', 'status': 'completed', 'tile_state': 'writing', 'v3_process_pending': True}
    token = leases.acquire(UID, 'summary-c', firestore_client=strict)
    writers.settle_processing(
        UID,
        'c',
        token,
        None,
        None,
        skipped=True,
        end_requested_at=after(5),
        end_tapped_at=after(3),
        firestore_client=strict,
    )
    assert not {metrics.END_REQUESTED_FIELD, metrics.END_TAPPED_FIELD} & set(strict.rows[CID])


def test_both_stamps_belong_to_the_summary_pass_settle_write():
    for name in (metrics.END_REQUESTED_FIELD, metrics.END_TAPPED_FIELD):
        assert collisions.writer_of(collisions.CONVERSATION, [name]) == 'processing'


@pytest.mark.parametrize('experiments', ARMS)
def test_the_tap_by_arm_twins_carry_the_arm_as_a_label_only(monkeypatch, series, experiments):
    monkeypatch.setenv(reliability_experiments.ENV, 'fast_end_feedback' if experiments else '')
    arm = 'on' if experiments else 'off'

    def twin(name):
        family = f'omi_conversations_v3_end_tap_to_{name}_by_arm_seconds_count'
        return sample(family, end='manual', experiment='fast_end_feedback', arm=arm)

    before = twin('request'), twin('summary'), twin('title')
    metrics.observe_end_tap(UID, 'accepted', after(5), after(3))
    metrics.observe_end_request(UID, after(5), after(40), after(-90), after(3))
    assert (twin('request'), twin('summary'), twin('title')) == tuple(count + 1 for count in before)
    # The plain series take the same samples whatever the arm.
    assert series.moved() == {
        **{'matched': 1, 'summary': 1, 'summary_sum': 35.0, 'title': 1},
        **{'tap_accepted': 1, 'tap_request': 1, 'tap_request_sum': 2.0},
        **{'tap_summary': 1, 'tap_summary_sum': 37.0, 'tap_title': 1},
    }
    # A request found without a tap is timed from its arrival only; a missing request is timed nowhere.
    metrics.observe_end_request(UID, after(5), after(40), after(-90))
    metrics.observe_end_request(UID, None, after(40), after(-90), after(3))
    moved = series.moved()
    assert (moved['summary'], moved['missing'], moved['tap_summary'], moved['tap_title']) == (2, 1, 1, 1)


@pytest.mark.parametrize(
    'row',
    [
        derived(),  # closed by silence
        derived(manual_end=True, backfilled=True),
        derived(manual_end=True, v3_rewrites=1),
        {**derived(manual_end=True), 'v3_derived': False},
    ],
)
def test_other_conversations_are_settled_exactly_as_before(log, series, summary_pass, row):
    end_requests.note(UID, after(5))
    trips = log.round_trips
    assert end_requests.at_summary(UID, row, after(40), titled('Launch plan')) == {}
    assert log.round_trips == trips and series.moved() == {}


def test_no_request_found_is_counted_and_nothing_is_stamped(log, series, summary_pass):
    row = summary_pass.run(derived(manual_end=True))
    assert metrics.END_REQUESTED_FIELD not in row and row['v3_notes_written'] is True
    assert 'end_requested_at' not in summary_pass.settles[-1]
    assert series.moved() == {'missing': 1}


def test_a_redis_fault_does_not_change_the_summary_pass(log, series, summary_pass):
    log.down = True
    row = summary_pass.run(derived(manual_end=True))
    assert row['v3_notes_written'] is True and row['tile_state'] == 'done' and row['v3_process_pending'] is False
    assert metrics.END_REQUESTED_FIELD not in row and series.moved() == {'missing': 1}


def test_a_pass_that_wrote_no_summary_stamps_the_request_and_observes_nothing(monkeypatch, log, series, summary_pass):
    monkeypatch.setattr(lifecycle, 'complete', lambda *a: None)
    end_requests.note(UID, after(5))
    row = summary_pass.run(derived(manual_end=True, kind='media'))
    assert row[metrics.END_REQUESTED_FIELD] == after(5) and series.moved() == {}


@pytest.mark.parametrize('experiments', ARMS)
def test_the_by_arm_twins_carry_the_arm_as_a_label_only(monkeypatch, series, experiments):
    monkeypatch.setenv(reliability_experiments.ENV, 'fast_end_feedback' if experiments else '')
    arm = 'on' if experiments else 'off'

    def twin(name):
        family = f'omi_conversations_v3_end_request_to_{name}_by_arm_seconds_count'
        return sample(family, end='manual', experiment='fast_end_feedback', arm=arm)

    before = twin('summary'), twin('title')
    metrics.observe_end_request(UID, after(5), after(40), after(-90))
    assert (twin('summary'), twin('title')) == (before[0] + 1, before[1] + 1)
    # The plain series take the same sample whatever the arm.
    assert series.moved() == {'matched': 1, 'summary': 1, 'summary_sum': 35.0, 'title': 1}
    # A missing request is counted and timed nowhere.
    metrics.observe_end_request(UID, None, after(40), after(-90))
    assert series.moved() == {'matched': 1, 'missing': 1, 'summary': 1, 'summary_sum': 35.0, 'title': 1}
