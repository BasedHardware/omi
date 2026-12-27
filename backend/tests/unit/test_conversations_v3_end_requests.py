"""End request measurement, the same for every account (utils/conversations/v3/end_requests.py).

The arrival of an End request is stored for every account, whatever its experiments, as one small document
(database/conversations_v3_end_requests.py), and two stamps on the derived conversation row
(``v3_end_requested_at``, ``v3_first_title_at``) plus the End request series are produced by one rule for
accounts with and without ``end_open_conversation``. Nothing here may change an End, a builder pass or
another write: the stamps ride writes that happen anyway and a database fault only leaves a conversation
unmeasured.

The tap instant the app sends with every End request (``X-Omi-End-Tapped-At``) is read for every account
too, stored in the same document, stamped by the same settle write (``v3_end_tapped_at``) and timed by the
End tap series. A request without the header, or with an unusable one, is handled exactly as before.
"""

import inspect
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from google.api_core.exceptions import DeadlineExceeded
from prometheus_client import REGISTRY

from config import reliability_experiments
from database import conversations as conversations_db
from database import conversations_v3 as store, conversations_v3_leases as leases
from database import conversations_v3_collisions as collisions
from database import conversations_v3_end_requests as requests_db
from database import conversations_v3_processing as writers
from database.firestore_retry import FIRESTORE_NO_RETRY
from routers import conversations
from scripts.batch_pipeline_ttl import ttl_resources
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from tests.unit.test_conversation_persistence_transaction_expiry import _FakeFirestoreClient
from utils.conversations import lifecycle, process_conversation as process
from utils.conversations.v3 import end_requests, manual_cuts, metrics, planner, policy, service, summary_wake


# The last speech of the conversation under test, a minute before the pass that stores its summary, so the
# End-to-summary sample reads about 55 s. It is anchored per test, not at import: this file's own tests take
# longer than the 30 s of slack the sample allows, and a clock read once at collection made the last of them
# fail on a loaded runner (the pass stored its summary minutes after the anchor was taken).
def last_speech():
    return datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=60)


AT = last_speech()
UID = 'synthetic'
CID = ('users', UID, 'conversations', 'c')
ARMS = ['', 'end_open_conversation']
FAULTS = [ConnectionError('the database is unreachable'), DeadlineExceeded('the deadline passed')]
UNUSABLE_TAPS = [(None, 'absent'), ('soon', 'malformed'), (3600, 'ahead'), (-3600, 'stale')]


def after(seconds):
    return AT + timedelta(seconds=seconds)


@pytest.fixture(autouse=True)
def anchor_last_speech():
    """Re-anchor the module's last-speech instant for every test: the passes below store their summary now."""
    global AT
    AT = last_speech()


def header(seconds):
    """The tap header as the app writes it, for the instant ``seconds`` after the last speech."""
    return f'{after(seconds).timestamp():.3f}'


def stored(at, tapped=None):
    """The document of a request that arrived ``at`` seconds after the last speech, with its tap if any."""
    tap = {} if tapped is None else {'tapped_at': after(tapped)}
    return {'at': after(at), 'expires_at': after(at) + requests_db.RETENTION, **tap}


class _Collection:
    def __init__(self, owner, uid, name):
        assert name == requests_db.COLLECTION
        self.owner, self.rows, self.shape = owner, owner.docs.setdefault(uid, []), []

    def document(self):
        return SimpleNamespace(set=self._set)

    def _set(self, row, *, timeout, retry):
        self.owner.rpc('set', timeout, retry)
        self.rows.append(dict(row))

    def where(self, *, filter):
        assert (filter.field_path, filter.op_string) == ('at', '>=')
        self.shape.append(filter.value)
        return self

    def order_by(self, field):
        self.shape.append(field)
        return self

    def limit(self, count):
        self.shape.append(count)
        return self

    def stream(self, *, retry, timeout):
        self.owner.rpc('query', timeout, retry)
        low, *rest = self.shape
        assert rest == ['at', 1], 'one filter on the arrival, in its order, one row: a single-field index serves it'
        for row in sorted((row for row in self.rows if row['at'] >= low), key=lambda row: row['at'])[:1]:
            yield SimpleNamespace(to_dict=lambda row=row: dict(row))


class FakeRequests:
    """``users/{uid}/conversation_v3_end_requests`` in memory: the calls the database module makes, no others."""

    def __init__(self):
        self.docs, self.calls, self.down = {}, [], None

    def collection(self, name):
        assert name == 'users'
        return SimpleNamespace(document=lambda uid: SimpleNamespace(collection=lambda sub: _Collection(self, uid, sub)))

    def rpc(self, operation, timeout, retry):
        self.calls.append((operation, timeout, retry))
        if self.down is not None:
            raise self.down


@pytest.fixture
def log(monkeypatch):
    fake = FakeRequests()
    monkeypatch.setattr(requests_db, 'get_firestore_client', lambda: fake)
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
    # Collect only the requested series from the shared process registry.
    for metric in REGISTRY.restricted_registry([name]).collect():
        for value in metric.samples:
            if value.name == name and value.labels == labels:
                return value.value
    return 0.0


def registry_samples():
    """Every sample in the registry, from one collection pass, keyed by name and its labels.

    ``get_sample_value`` collects every family in the registry on each call, so a series read that asks
    for its samples one by one pays that whole pass once per sample. A read is one pass instead.
    """
    return {
        (row.name, tuple(sorted(row.labels.items()))): row.value
        for family in REGISTRY.collect()
        for row in family.samples
    }


class Series:
    """What the End request series were given since the test began, read from the registry."""

    def __init__(self):
        self.start = self.read()

    @staticmethod
    def read():
        values = registry_samples()

        def value(name, **labels):
            return values.get((name, tuple(sorted(labels.items()))), 0.0)

        return {
            'matched': value('omi_conversations_v3_end_request_matches_total', result='matched'),
            'missing': value('omi_conversations_v3_end_request_matches_total', result='missing'),
            'summary': value('omi_conversations_v3_end_request_to_summary_seconds_count'),
            'summary_sum': value('omi_conversations_v3_end_request_to_summary_seconds_sum'),
            'title': value('omi_conversations_v3_end_request_to_title_seconds_count'),
            'title_sum': value('omi_conversations_v3_end_request_to_title_seconds_sum'),
            **{
                f'tap_{name}{suffix}': value(f'omi_conversations_v3_end_tap_to_{name}_seconds{kind}')
                for name in ('request', 'summary', 'title')
                for suffix, kind in (('', '_count'), ('_sum', '_sum'))
            },
            **{
                f'tap_{result}': value('omi_conversations_v3_end_request_taps_total', result=result)
                for result in metrics.END_TAP_RESULTS
            },
        }

    def moved(self):
        # Differences of process-wide totals: rounded, so a sum does not depend on what ran before.
        now = self.read()
        return {name: round(now[name] - self.start[name], 6) for name in now if now[name] != self.start[name]}


@pytest.fixture
def series():
    return Series()


# --- the store: one small document per request (database/conversations_v3_end_requests.py) -----------------


def test_record_is_one_bounded_write_of_one_small_document(log):
    requests_db.record(UID, after(5))
    requests_db.record(UID, after(9), after(7))
    assert log.docs == {UID: [stored(5), stored(9, 7)]}
    assert requests_db.RETENTION == timedelta(days=7)
    # The End route waits for this write: one RPC, a short deadline, no retry.
    assert log.calls == [('set', requests_db.RPC_TIMEOUT_SECONDS, None)] * 2 and requests_db.RPC_TIMEOUT_SECONDS <= 1


@pytest.mark.parametrize(
    'requests,expected',
    [
        ([], None),
        ([(0, None)], (0, None)),  # both ends of the range are inside it
        ([(10, 8)], (10, 8)),
        ([(-1, None), (11, 9)], None),  # the first request at or after the low end is past the high end
        ([(7, 6), (3, None), (-5, -6)], (3, None)),  # the earliest in the range, with its own tap or none
        ([(7, None), (3, 2)], (3, 2)),
    ],
)
def test_first_between_is_one_bounded_range_read_of_the_earliest_request(log, requests, expected):
    for at, tapped in requests:
        requests_db.record(UID, after(at), None if tapped is None else after(tapped))
    requests_db.record('someone else', after(1))  # another account's request is never this account's
    log.calls.clear()
    found = requests_db.first_between(UID, after(0), after(10))
    assert found == (expected and (after(expected[0]), None if expected[1] is None else after(expected[1])))
    assert log.calls == [('query', requests_db.RPC_TIMEOUT_SECONDS, FIRESTORE_NO_RETRY)]


def test_a_stored_tap_that_is_not_an_instant_is_no_tap(log):
    log.docs[UID] = [{'at': after(5), 'tapped_at': 'soon'}]
    assert requests_db.first_between(UID, after(0), after(10)) == (after(5), None)
    assert end_requests.match(UID, AT, after(60)) == end_requests.EndRequest(after(5), None)


@pytest.mark.parametrize('fault', FAULTS)
def test_the_store_raises_its_fault_and_the_measurement_absorbs_it(log, series, fault):
    log.down = fault
    for call in (lambda: requests_db.record(UID, AT), lambda: requests_db.first_between(UID, AT, after(60))):
        with pytest.raises(type(fault)):
            call()
    assert end_requests.note(UID, AT) is None
    assert end_requests.match(UID, AT, after(60)) is None
    assert end_requests.at_summary(UID, derived(manual_end=True), after(40), titled('Launch plan')) == {}
    assert log.docs.get(UID, []) == [] and series.moved() == {'missing': 1}
    assert len(log.calls) == 5, 'one attempt each, never a second'


def test_the_ttl_declaration_names_the_collection_group_and_the_expiry_field():
    declaration = Path(__file__).resolve().parents[2] / 'deploy' / 'conversations-v3-end-requests-retention.json'
    assert json.loads(declaration.read_text())['request_retention_days'] == requests_db.RETENTION.days
    assert ttl_resources('demo-synthetic', policy_path=declaration) == [
        f'projects/demo-synthetic/databases/(default)/collectionGroups/{requests_db.COLLECTION}/fields/expires_at'
    ]


# --- the match rule ----------------------------------------------------------------------------------------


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


@pytest.mark.parametrize('finished,reads', [(None, 0), ('yesterday', 0), (0, 0), ('naive', 1)])
def test_match_reads_only_for_a_usable_last_speech_and_a_naive_one_is_utc(log, finished, reads):
    end_requests.note(UID, after(4))
    found = end_requests.match(UID, AT.replace(tzinfo=None) if finished == 'naive' else finished, after(60))
    assert found == (end_requests.EndRequest(after(4), None) if reads else None)
    assert len(log.calls) == 1 + reads


def test_the_earliest_request_brings_its_own_tap(log):
    end_requests.note(UID, after(20), after(19))  # the same End sent again
    end_requests.note(UID, after(5), after(3))
    end_requests.note(UID, after(40))
    assert log.docs[UID] == [stored(20, 19), stored(5, 3), stored(40)]
    assert end_requests.match(UID, AT, after(60)) == end_requests.EndRequest(after(5), after(3))
    # One write per note and one read per match, with or without a tap.
    assert [operation for operation, _, _ in log.calls] == ['set', 'set', 'set', 'query']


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
@pytest.mark.parametrize('tap,result', [*UNUSABLE_TAPS, (3, 'accepted')])
def test_the_end_route_stores_the_request_with_the_experiment_off_and_on(
    monkeypatch, log, series, end_route, experiments, tap, result
):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    value = header(tap) if isinstance(tap, int) else tap
    with pytest.raises(HTTPException) as missing:
        conversations.process_in_progress_conversation(None, UID, None, None, None, after(5), value)
    assert missing.value.status_code == 404
    # The same document and the same samples for both accounts. A request without the header (an app build
    # from before it) or with an unusable one is stored as the arrival alone, as it always was.
    accepted = result == 'accepted'
    assert log.docs == {UID: [stored(5, 3) if accepted else stored(5)]}
    assert series.moved() == {f'tap_{result}': 1, **({'tap_request': 1, 'tap_request_sum': 2.0} if accepted else {})}
    # Only the flagged account also stores the experiment's own End: at the arrival, never at the tap.
    assert end_route.called is bool(experiments)
    if experiments:
        assert abs(end_route.call_args.args[1] - datetime.now(timezone.utc)) < timedelta(seconds=30)
        assert end_route.call_args.args[1] != after(3)


@pytest.mark.parametrize('fault', FAULTS)
@pytest.mark.parametrize('tap', [None, 3])
def test_the_end_route_is_unchanged_by_a_store_fault(monkeypatch, log, series, end_route, fault, tap):
    monkeypatch.setenv(reliability_experiments.ENV, 'end_open_conversation')
    log.down = fault
    with pytest.raises(HTTPException) as missing:
        conversations.process_in_progress_conversation(None, UID, None, None, None, after(5), tap and header(tap))
    assert missing.value.status_code == 404 and end_route.called and log.docs == {UID: []}
    # The wait from the tap to the arrival needs no database.
    expected = {'tap_accepted': 1, 'tap_request': 1, 'tap_request_sum': 2.0} if tap else {'tap_absent': 1}
    assert series.moved() == expected and len(log.calls) == 1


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


def test_finalize_by_id_stores_a_client_request_without_a_tap_and_not_the_end_routes_inner_call(
    monkeypatch, log, series
):
    def gone(uid, cid, **kwargs):
        raise HTTPException(status_code=404, detail='gone')

    monkeypatch.setattr(conversations, '_get_valid_conversation_by_id', gone)
    with pytest.raises(HTTPException):
        conversations.finalize_conversation('c', None, None, UID)
    assert log.docs == {}
    with pytest.raises(HTTPException):
        conversations.finalize_conversation('c', None, SimpleNamespace(headers={}), UID)
    assert len(log.docs[UID]) == 1 and 'tapped_at' not in log.docs[UID][0]
    assert series.moved() == {}, 'not counted as an End request without a tap'


# --- the tap instant the app sends with every End request --------------------------------------------------


# The tap the app sends, as seconds after the last speech (a header offset) or as a raw string that is not
# one. The epoch header is built per test, so the plausible-against-the-arrival bounds below stay exact.
@pytest.mark.parametrize(
    'tap,expected',
    [
        (None, 'absent'),  # an app build from before the header
        ('', 'malformed'),
        ('soon', 'malformed'),
        ('nan', 'malformed'),
        ('inf', 'malformed'),
        ('1e400', 'malformed'),
        (0, 'accepted'),
        (-2, 'accepted'),
        (5, 'accepted'),  # the phone's clock slightly ahead of the server's
        (5.002, 'ahead'),
        (3600, 'ahead'),
        (-600, 'accepted'),
        (-600.002, 'stale'),
        (-86400, 'stale'),
        ('0', 'stale'),
    ],
)
def test_a_tap_is_accepted_only_when_plausible_against_the_arrival(tap, expected):
    value = header(tap) if isinstance(tap, (int, float)) else tap
    tapped, result = end_requests.read_tap(value, AT)
    assert result == expected and result in metrics.END_TAP_RESULTS
    assert (tapped is not None) == (expected == 'accepted')
    if tapped is not None:
        assert tapped == datetime.fromtimestamp(float(value), timezone.utc)


def test_a_header_value_that_is_not_a_string_is_no_tap():
    # The route hands read_tap whatever it got; anything but a string is a build that sent none.
    assert end_requests.read_tap(12.5, AT) == (None, 'absent')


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


def test_the_route_reads_the_tap_header_for_every_account_and_hides_it_from_the_schema():
    for route in (conversations.end_conversation_with_checkpoint,):
        tapped = inspect.signature(route).parameters['tapped_at'].default
        assert tapped.alias == end_requests.TAPPED_AT_HEADER == 'X-Omi-End-Tapped-At'
        assert tapped.default is None and tapped.include_in_schema is False
    # The End time header of end_open_conversation keeps its own name and its own reader.
    assert manual_cuts.ENDED_AT_HEADER == 'X-Omi-Ended-At' != end_requests.TAPPED_AT_HEADER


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


def test_an_early_name_is_never_timed_as_the_first_title():
    prior = {
        'v3_derived': True,
        'status': 'in_progress',
        'tile_state': 'live',
        'structured': {'title': 'Launch plan'},
        policy.LIVE_TITLE_STATE: 'published',
    }
    now = datetime.now(timezone.utc)
    assert not metrics.first_title_stamp(prior, prior, now)
    assert metrics.first_title_stamp(prior, {**prior, 'status': 'completed'}, now) == {metrics.FIRST_TITLE_FIELD: now}
    outlined = {**prior, 'structured': {'title': 'Launch review'}, policy.LIVE_TITLE_STATE: 'attempted'}
    assert metrics.first_title_stamp(prior, outlined, now) == {metrics.FIRST_TITLE_FIELD: now}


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
@pytest.mark.parametrize('tap', [None, 3])
def test_both_kinds_of_account_get_the_same_row_stamps_and_the_same_samples(
    monkeypatch, log, series, summary_pass, end_route, experiments, tap
):
    monkeypatch.setenv(reliability_experiments.ENV, experiments)
    # The request arrives 5 s after the last speech; with a tap, the person pressed End 2 s before that.
    # The flagged account's row also carries the experiment's own cut, which the measurement does not read.
    with pytest.raises(HTTPException):
        conversations.process_in_progress_conversation(None, UID, None, None, None, after(5), tap and header(tap))
    extra = {planner.CUT_FIELD: after(3)} if experiments else {}
    row = summary_pass.run(derived(manual_end=True, **extra))
    assert row['v3_notes_written'] is True and row['tile_state'] == 'done'
    assert row[metrics.END_REQUESTED_FIELD] == summary_pass.settles[-1]['end_requested_at'] == after(5)
    # An app build that sends no tap: no tap stamp, no tap sample, the request counted as carrying none.
    assert row.get(metrics.END_TAPPED_FIELD) == summary_pass.settles[-1].get('end_tapped_at') == (tap and after(tap))
    assert (metrics.END_TAPPED_FIELD in row) is ('end_tapped_at' in summary_pass.settles[-1]) is bool(tap)
    moved = series.moved()
    tap_side = (
        {'tap_absent'}
        if tap is None
        else {'tap_accepted', 'tap_request', 'tap_request_sum', 'tap_summary', 'tap_summary_sum', 'tap_title'}
        | {'tap_title_sum'}
    )
    assert set(moved) == {'matched', 'summary', 'summary_sum', 'title', 'title_sum'} | tap_side
    # One sample each, the same for both accounts: from the request (55 s ago) to the summary stored just
    # now, and to the title that summary brought. The tap-based ones start 2 s earlier.
    assert (moved['matched'], moved['summary'], moved['title']) == (1, 1, 1)
    assert 55 <= moved['summary_sum'] < 85 and moved['title_sum'] == pytest.approx(moved['summary_sum'])
    if tap is not None:
        assert (moved['tap_accepted'], moved['tap_request'], moved['tap_summary'], moved['tap_title']) == (1, 1, 1, 1)
        assert moved['tap_request_sum'] == pytest.approx(2.0)
        assert moved['tap_summary_sum'] == pytest.approx(moved['summary_sum'] + 2.0)
        assert moved['tap_title_sum'] == pytest.approx(moved['tap_summary_sum'])


def test_a_title_from_before_the_end_counts_as_zero_and_a_later_one_as_its_delay(log, series, summary_pass):
    end_requests.note(UID, after(5), after(3))
    summary_pass.run(
        derived(manual_end=True, structured={'title': 'Named live'}, **{metrics.FIRST_TITLE_FIELD: after(-90)})
    )
    moved = series.moved()
    assert set(moved) == {'matched', 'summary', 'summary_sum', 'title', 'tap_summary', 'tap_summary_sum', 'tap_title'}
    assert (moved['title'], moved['tap_title']) == (1, 1), 'zero seconds from the request and from the tap'
    summary_pass.run(
        derived(manual_end=True, structured={'title': 'From outline'}, **{metrics.FIRST_TITLE_FIELD: after(12)})
    )
    moved = series.moved()
    assert (moved['title'], moved['tap_title']) == (2, 2)
    assert (moved['title_sum'], moved['tap_title_sum']) == pytest.approx((7.0, 9.0))


def test_a_title_older_than_the_stamp_is_not_timed(log, series, summary_pass):
    end_requests.note(UID, after(5))
    row = summary_pass.run(derived(manual_end=True, structured={'title': 'Titled before the stamp existed'}))
    assert set(series.moved()) == {'matched', 'summary', 'summary_sum'}
    assert row[metrics.END_REQUESTED_FIELD] == after(5)


def test_the_stamps_are_written_once_and_a_retried_pass_observes_nothing_again(log, series, summary_pass):
    end_requests.note(UID, after(5), after(3))
    first = summary_pass.run(derived(manual_end=True))
    assert (first[metrics.END_REQUESTED_FIELD], first[metrics.END_TAPPED_FIELD]) == (after(5), after(3))
    assert (series.moved()['summary'], series.moved()['tap_summary']) == (1, 1)
    # A later pass over the same conversation (a retry), with an earlier request and tap stored since,
    # changes neither.
    end_requests.note(UID, after(-10), after(-12))
    calls = len(log.calls)
    again = summary_pass.run({**first, 'id': 'c'})
    assert (again[metrics.END_REQUESTED_FIELD], again[metrics.END_TAPPED_FIELD]) == (after(5), after(3))
    assert not {'end_requested_at', 'end_tapped_at'} & set(summary_pass.settles[-1]), 'settled exactly as before'
    assert len(log.calls) == calls, 'a stamped row costs no read'
    moved = series.moved()
    assert (moved['matched'], moved['summary'], moved['tap_summary']) == (1, 1, 1)


def test_a_pass_that_failed_after_its_summary_stamps_on_the_retry_without_a_second_sample(log, series, summary_pass):
    end_requests.note(UID, after(5), after(3))
    # The first attempt stored the summary (its receipt is on the row) and failed before the settle.
    row = summary_pass.run(derived(manual_end=True, **{metrics.FIRST_SUMMARY_STORED_FIELD: True}))
    assert (row[metrics.END_REQUESTED_FIELD], row[metrics.END_TAPPED_FIELD]) == (after(5), after(3))
    assert series.moved() == {}


def test_a_row_stamped_without_a_tap_never_gets_one_later(log, series, summary_pass):
    # Stamped by a request that carried no tap (an older app build); a request with a tap stored afterwards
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


def test_a_skipped_settle_carries_no_stamp(strict):
    strict.rows[CID] = {'id': 'c', 'status': 'completed', 'tile_state': 'writing', 'v3_process_pending': True}
    token = leases.acquire(UID, 'summary-c', firestore_client=strict)
    stamps = {'end_requested_at': after(5), 'end_tapped_at': after(3)}
    writers.settle_processing(UID, 'c', token, None, None, skipped=True, firestore_client=strict, **stamps)
    assert not {metrics.END_REQUESTED_FIELD, metrics.END_TAPPED_FIELD} & set(strict.rows[CID])


def test_both_stamps_belong_to_the_summary_pass_settle_write():
    for name in (metrics.END_REQUESTED_FIELD, metrics.END_TAPPED_FIELD):
        assert collisions.writer_of(collisions.CONVERSATION, [name]) == 'processing'


@pytest.mark.parametrize('experiments', ARMS)
def test_the_by_arm_twins_carry_the_arm_as_a_label_only(monkeypatch, series, experiments):
    monkeypatch.setenv(reliability_experiments.ENV, 'fast_end_feedback' if experiments else '')
    labels = {'end': 'manual', 'experiment': 'fast_end_feedback', 'arm': 'on' if experiments else 'off'}
    families = [f'end_request_to_{name}' for name in ('summary', 'title')]
    families += [f'end_tap_to_{name}' for name in ('request', 'summary', 'title')]

    def twins():
        return [sample(f'omi_conversations_v3_{family}_by_arm_seconds_count', **labels) for family in families]

    before = twins()
    metrics.observe_end_tap(UID, 'accepted', after(5), after(3))
    metrics.observe_end_request(UID, after(5), after(40), after(-90), after(3))
    assert twins() == [count + 1 for count in before]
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
    assert twins() == [before[0] + 2, before[1] + 2, before[2] + 1, before[3] + 1, before[4] + 1]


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
    assert end_requests.at_summary(UID, row, after(40), titled('Launch plan')) == {}
    assert len(log.calls) == 1 and series.moved() == {}, 'no read for a row that is not measured'


def test_no_request_found_is_counted_and_nothing_is_stamped(log, series, summary_pass):
    row = summary_pass.run(derived(manual_end=True))
    assert metrics.END_REQUESTED_FIELD not in row and row['v3_notes_written'] is True
    assert 'end_requested_at' not in summary_pass.settles[-1]
    assert series.moved() == {'missing': 1}


@pytest.mark.parametrize('fault', FAULTS)
def test_a_store_fault_at_the_read_does_not_change_the_summary_pass(log, series, summary_pass, fault):
    end_requests.note(UID, after(5), after(3))  # stored; only the summary pass's read fails
    log.down = fault
    row = summary_pass.run(derived(manual_end=True))
    assert row['v3_notes_written'] is True and row['tile_state'] == 'done' and row['v3_process_pending'] is False
    assert not {metrics.END_REQUESTED_FIELD, metrics.END_TAPPED_FIELD} & set(row)
    assert series.moved() == {'missing': 1} and len(log.calls) == 2


def test_a_pass_that_wrote_no_summary_stamps_the_request_and_observes_nothing(monkeypatch, log, series, summary_pass):
    monkeypatch.setattr(lifecycle, 'complete', lambda *a: None)
    end_requests.note(UID, after(5))
    row = summary_pass.run(derived(manual_end=True, kind='media'))
    assert row[metrics.END_REQUESTED_FIELD] == after(5) and series.moved() == {}
