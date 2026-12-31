"""Experiment ``pending_audio_card``: Home shows one "Transcribing…" row for audio that is not a conversation yet.

Off (the default) the list and the detail read are production's: nothing is read from the batch store and
no row is added. On, the first default Home page of the phone app carries one unstored row while the owner
has a stretch of waiting audio, and the read of that row by id answers it until the audio is merged.
"""

from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from starlette.requests import Request

from config import reliability_experiments
from database.firestore_retry import FIRESTORE_NO_RETRY
from models.conversation import Conversation
from routers import conversations as routes
from utils.conversations.v3 import pending_audio
from utils.other.list_budget import ListReadBudget

EXPERIMENT = 'pending_audio_card'
UID = 'owner'
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
T = NOW.timestamp()


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)


def unit(ago, length=40.0, *, queued_ago=None, state='ready', **extra):
    """A pending unit whose audio began ``ago`` seconds before NOW."""
    return {
        'capture_at': T - ago,
        'duration_seconds': length,
        'enqueued_at': T - (ago - length if queued_ago is None else queued_ago),
        'state': state,
        **extra,
    }


def test_registered():
    assert EXPERIMENT in reliability_experiments.EXPERIMENTS
    assert pending_audio.EXPERIMENT == EXPERIMENT


def test_units_within_the_conversation_gap_are_one_stretch():
    units = [unit(900), unit(840), unit(600, 30.0)]
    assert pending_audio.newest_stretch(units, T) == (T - 900, T - 570)


def test_the_newest_stretch_that_qualifies_is_the_card():
    old = [unit(3600, 120.0)]
    new = [unit(700, 50.0), unit(640, 50.0)]
    assert pending_audio.newest_stretch(old + new, T) == (T - 700, T - 590)
    # The newest audio is too short for a card: the older stretch still is one.
    assert pending_audio.newest_stretch(old + [unit(700, 20.0)], T) == (T - 3600, T - 3480)


@pytest.mark.parametrize(
    'units',
    [
        [],
        [unit(600, 59.0)],  # under a minute of audio
        [unit(200, 90.0, queued_ago=150)],  # ended 110 s ago: it may still be arriving
        [unit(600, 90.0, state='allowance_held')],
        [unit(600, 90.0, state='dead')],
        [unit(600, 90.0, state='committed')],
        [unit(600, 90.0, compute_decision={'outcome': 'held', 'reason': 'exhausted'})],
        [unit(600, 90.0, recovery_state='held')],
        [{'duration_seconds': 90.0, 'state': 'ready'}],  # malformed: no capture time
    ],
)
def test_no_card_without_a_waiting_stretch(units):
    assert pending_audio.newest_stretch(units, T) is None


def test_audio_has_its_card_from_the_moment_it_is_queued():
    # Uploaded this second: the row does not wait for the audio to have queued for a while.
    assert pending_audio.newest_stretch([unit(400, 90.0, queued_ago=0)], T) == (T - 400, T - 310)


@pytest.mark.parametrize('state', ['ready', 'leased', 'retry'])
def test_every_waiting_state_counts(state):
    assert pending_audio.newest_stretch([unit(600, 90.0, state=state)], T) is not None


def test_transcribed_audio_is_not_waiting_however_long_its_merge_takes():
    # A silent result keeps merge_pending for hours: no row says "Transcribing…" over it.
    assert pending_audio.newest_stretch([unit(3600, 90.0, state='result_ready')], T) is None
    assert pending_audio.newest_stretch([unit(600, 90.0, state='result_ready'), unit(500, 30.0)], T) is None


def at(ago):
    return NOW - timedelta(seconds=ago)


def window(began, finished, status='completed', **extra):
    return {'started_at': at(began), 'finished_at': at(finished), 'status': status, **extra}


def test_a_conversation_over_the_same_time_has_the_audio():
    stretch = (T - 900, T - 600)
    assert pending_audio.represented(stretch, [window(2000, 1000), window(1000, 700)])
    assert pending_audio.represented(stretch, [window(1000, 700, home_hidden=True)])  # media or background
    assert not pending_audio.represented(stretch, [window(2000, 1000), {'started_at': None, 'finished_at': at(700)}])
    assert not pending_audio.represented(stretch, [])


@pytest.mark.parametrize('field', ['recording', 'deleted', 'discarded'])
def test_a_row_that_is_not_a_conversation_on_home_does_not_have_it(field):
    assert not pending_audio.represented((T - 900, T - 600), [window(1000, 700, **{field: True})])


def test_an_open_conversation_has_audio_within_the_gap_of_it():
    stretch = (T - 900, T - 600)
    assert pending_audio.represented(stretch, [window(2000, 1100, 'in_progress')])  # 200 s before the audio
    assert not pending_audio.represented(stretch, [window(2000, 1300, 'in_progress')])  # more than the gap
    assert not pending_audio.represented(stretch, [window(2000, 1100)])  # a closed one is not extended
    assert pending_audio.represented(stretch, [window(400, 100, 'in_progress')])  # 200 s after the audio
    assert not pending_audio.represented(stretch, [window(200, 100, 'in_progress')])


def readers(units, windows=(), calls=None):
    calls = calls if calls is not None else []

    def read_units(uid, now, *, deadline):
        calls.append('units')
        return units

    def read_windows(uid, now, since, *, deadline):
        calls.append(('windows', since))
        return list(windows)

    return {'read_units': read_units, 'read_windows': read_windows}, calls


def test_the_card_is_a_processing_row_the_wire_model_accepts():
    kwargs, calls = readers([unit(900, 200.0)])
    row = pending_audio.card(UID, now=NOW, **kwargs)
    assert calls == ['units', ('windows', at(900 + 300))]  # conversations since the gap before the audio
    assert row['id'] == pending_audio.card_id(UID) == pending_audio.card_id(UID)
    assert pending_audio.card_id('someone-else') != row['id']
    assert (row['started_at'], row['finished_at']) == (at(900), at(700))
    wire = Conversation(**row).model_dump(mode='json', exclude_none=True)
    assert (wire['status'], wire['tile_state'], wire['structured']['title']) == ('processing', 'transcribing', '')
    assert wire['transcript_segments'] == [] and 'recording' not in wire and wire['discarded'] is False


def test_audio_that_arrived_late_has_only_now_begun_to_wait():
    # Recorded an hour ago, uploaded 30 s ago: the app counts its "taking longer" deadline from finished_at.
    kwargs, _ = readers([unit(3600, 200.0, queued_ago=40), unit(3390, 90.0, queued_ago=30)])
    row = pending_audio.card(UID, now=NOW, **kwargs)
    assert (row['started_at'], row['finished_at']) == (at(3600), at(30))
    # A unit that is no longer waiting, or one outside the stretch, does not move it.
    late = [unit(3600, 200.0, queued_ago=40), unit(3390, 90.0, queued_ago=5, state='result_ready')]
    assert pending_audio.arrived_at(late + [unit(100, 30.0, queued_ago=1)], (T - 3600, T - 3300)) == T - 40


def test_conversations_are_read_only_when_a_stretch_qualifies():
    kwargs, calls = readers([unit(600, 20.0)])
    assert pending_audio.card(UID, now=NOW, **kwargs) is None
    assert calls == ['units']
    kwargs, calls = readers([unit(900, 200.0)], [window(1000, 800)])
    assert pending_audio.card(UID, now=NOW, **kwargs) is None
    assert len(calls) == 2


def test_a_failed_read_preserves_the_home_page_and_is_counted(on, home, monkeypatch):
    seen = []
    monkeypatch.setattr(routes, 'record_fallback', lambda **labels: seen.append(labels))

    def broken(uid):
        raise pending_audio.CardReadError()

    monkeypatch.setattr(pending_audio, 'card', broken)
    assert listing()[0] == ['listed']
    assert seen == [
        {
            'component': 'other',
            'from_mode': 'pending_audio_card',
            'to_mode': 'none',
            'reason': 'other',
            'outcome': 'degraded',
        }
    ]


def test_a_page_whose_read_budget_is_spent_carries_no_card(on, home, monkeypatch):
    def spent_budget(*args, **kwargs):
        budget = ListReadBudget.for_request(*args, **kwargs)
        budget.mark_exhausted('documents')
        return budget

    monkeypatch.setattr(routes, 'list_read_budget_for_request', spent_budget)
    ids, response = listing(limit=50)
    assert ids == ['listed'] and home == []
    assert response.headers['X-Omi-List-Truncated'] == 'true'
    with pytest.raises(HTTPException) as failure:
        listing()
    assert failure.value.status_code == 429
    assert failure.value.headers == {'Retry-After': '2'}
    assert home == []


@pytest.mark.parametrize('state', ['provider_pending', 'provider_running'])
def test_a_unit_at_the_vendor_is_still_waiting(state):
    assert pending_audio.newest_stretch([unit(600, 90.0, state=state)], T) is not None


def test_a_full_page_of_units_is_followed_to_the_newest_audio(monkeypatch):
    pages = [
        [unit(7000 - i, 1.0) for i in range(160)],
        [unit(6841, 1.0), unit(900, 200.0)],
    ]
    floors = []

    def recent_pending(client, namespace, owner, since, limit, *, timeout):
        assert timeout == 1.5
        floors.append(since)
        return pages[len(floors) - 1]

    monkeypatch.setattr(pending_audio, 'current_stage', lambda: 'prod')
    monkeypatch.setattr(
        pending_audio.batch_pipeline_store,
        'FirestoreStore',
        lambda namespace: SimpleNamespace(client=None, namespace=namespace),
    )
    monkeypatch.setattr(pending_audio.batch_pipeline_store, 'recent_pending', recent_pending)
    units = pending_audio._read_units(UID, NOW)
    assert floors == [T - 7200, T - 6841] and len(units) == 161  # the repeated boundary row counts once
    assert pending_audio.newest_stretch(units, T) == (T - 900, T - 700)


def test_a_slow_conversation_read_raises_and_cancels_the_future(monkeypatch):
    future = Mock(spec=Future)
    future.result.side_effect = TimeoutError('conversation window read timed out')
    monkeypatch.setattr(pending_audio.conversation_list_executor, 'submit', lambda *a, **k: future)
    kwargs, _ = readers([unit(900, 200.0)])
    with pytest.raises(pending_audio.CardReadError):
        pending_audio.card(UID, now=NOW, read_units=kwargs['read_units'])
    future.result.assert_called_once_with(timeout=1.5)
    future.cancel.assert_called_once_with()


def test_a_failed_conversation_read_is_retryable(on, stored, monkeypatch):
    def broken(uid, now, since, *, deadline):
        raise TimeoutError('conversations')

    kwargs, _ = readers([unit(900, 200.0)])
    kwargs['read_windows'] = broken
    monkeypatch.setattr(pending_audio, 'card', partial(pending_audio.card, now=NOW, **kwargs))
    with pytest.raises(HTTPException) as failed:
        detail(pending_audio.card_id(UID))
    assert failed.value.status_code == 503
    assert failed.value.headers['Retry-After'] == '2'


def test_the_conversation_read_is_the_bounded_window_read(monkeypatch):
    from database import conversations_v3_live

    seen = {}

    def recent_windows(uid, **kwargs):
        seen.update(kwargs, uid=uid)
        return [window(1000, 700)], 1

    monkeypatch.setattr(conversations_v3_live, 'recent_windows', recent_windows)
    assert pending_audio._read_windows(UID, NOW, at(1200)) == [window(1000, 700)]
    assert seen == {'uid': UID, 'now': NOW, 'max_idle': timedelta(seconds=1200), 'max_rows': 100}


@pytest.mark.parametrize('platform', [None, '', 'macos', 'web'])
def test_only_the_phone_app_is_served(on, platform):
    assert not pending_audio.serves(UID, platform)


def test_off_nobody_is_served(off):
    assert not pending_audio.serves(UID, 'ios')


def test_on_the_phone_app_is_served(on):
    assert pending_audio.serves(UID, 'ios') and pending_audio.serves(UID, ' Android ')


LISTED = {'id': 'listed', 'status': 'completed', 'started_at': NOW - timedelta(hours=5), 'finished_at': NOW}
CARD = {'id': 'card', 'status': 'processing', 'tile_state': 'transcribing'}


def request(platform='ios', path='/v1/conversations'):
    headers = [(b'x-app-platform', platform.encode())] if platform else []
    return Request({'type': 'http', 'path': path, 'headers': headers, 'query_string': b''})


@pytest.fixture
def home(monkeypatch):
    """The default v3 Home list over one stored row, and the card reads this page makes."""
    reads = []

    def card(uid):
        reads.append(uid)
        return dict(CARD)

    monkeypatch.setenv('HOME_STEP_PROJECTION', 'off')
    monkeypatch.setattr(routes.conversations_db, 'get_conversations_without_photos', lambda *a, **k: [dict(LISTED)])
    monkeypatch.setattr(routes, '_heal_locked_conversations_if_eligible', lambda uid, page: None)
    monkeypatch.setattr(routes, 'redact_conversations_for_list', lambda page: None)
    monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(routes, 'v3_intake_held_out', lambda uid: False)
    monkeypatch.setattr(routes.home_visibility_index, 'audit_enabled', lambda uid: False)
    monkeypatch.setattr(
        routes,
        'list_read_budget_for_request',
        lambda *a, **k: SimpleNamespace(
            truncated=False,
            exhaustion_reason=None,
            remaining_seconds=30.0,
            remaining_documents=1000,
            observe=lambda outcome: None,
        ),
    )
    monkeypatch.setattr(routes.v3_pending_audio, 'card', card)
    return reads


def listing(platform='ios', **overrides):
    params = dict(
        request=request(platform),
        response=Response(),
        uid=UID,
        limit=100,
        offset=0,
        statuses='processing,completed',
        sources=None,
        start_date=None,
        end_date=None,
        folder_id=None,
        starred=None,
        cursor=None,
    )
    params.update(overrides)
    return [row['id'] for row in routes.get_conversations(**params)], params['response']


def test_on_the_first_home_page_starts_with_the_card(on, home):
    ids, response = listing()
    assert ids == ['card', 'listed']
    assert home == [UID]
    plain, plain_response = listing(platform='macos')
    assert plain == ['listed']
    # The card is not a storage row: the paging headers are the ones of the page without it.
    assert dict(response.headers) == dict(plain_response.headers)


def test_off_the_list_is_production_and_reads_nothing(off, home):
    assert listing()[0] == ['listed']
    assert home == []


@pytest.mark.parametrize(
    'overrides',
    [
        {'offset': 100},
        {'cursor': 'next'},
        {'start_date': NOW - timedelta(days=1)},
        {'include_discarded': True},
        {'statuses': 'completed'},
        {'folder_id': 'folder'},
        {'starred': True},
    ],
)
def test_on_only_the_first_default_home_page_carries_the_card(on, home, overrides):
    assert 'card' not in listing(**overrides)[0]
    assert home == []


@pytest.mark.parametrize('legacy', ['not_v3', 'held_out'])
def test_on_a_legacy_home_carries_no_card(on, home, monkeypatch, legacy):
    if legacy == 'not_v3':
        monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: False)
    else:
        monkeypatch.setattr(routes, 'v3_intake_held_out', lambda uid: True)
    assert listing()[0] == ['listed']


def detail(conversation_id, platform='ios'):
    return routes.get_conversation_by_id(
        conversation_id,
        source=None,
        include_discarded=None,
        uid=UID,
        include_translations=False,
        translation_cursor=None,
        response=Response(),
        request=request(platform, f'/v1/conversations/{conversation_id}'),
    )


@pytest.fixture
def stored(monkeypatch):
    """Any stored lookup answers 404, as it does for an id that is not a listed conversation."""

    def missing(uid, conversation_id, **kwargs):
        raise HTTPException(status_code=404, detail='Conversation not found')

    monkeypatch.setattr(routes, '_get_valid_conversation_by_id', missing)
    monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: True)
    monkeypatch.setattr(routes, 'v3_intake_held_out', lambda uid: False)


def test_on_the_card_is_read_back_by_its_id_until_the_audio_is_merged(on, stored, monkeypatch):
    windows = []
    kwargs, _ = readers([unit(900, 200.0)], windows)
    monkeypatch.setattr(pending_audio, 'card', partial(pending_audio.card, now=NOW, **kwargs))
    assert detail(pending_audio.card_id(UID))['status'] == 'processing'
    windows.append(window(1000, 800))
    with pytest.raises(HTTPException) as gone:
        detail(pending_audio.card_id(UID))
    assert gone.value.status_code == 404


@pytest.fixture
def phone(on, stored):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.auth.get_current_user_uid] = lambda: UID
    with TestClient(app, headers={'X-App-Platform': 'ios'}) as client:
        yield client


@pytest.mark.parametrize('delay', [0.5, 2.5, 4.5])
def test_detail_shares_one_budget_across_pending_pages_and_windows(phone, monkeypatch, delay):
    elapsed = 0.0
    timeouts = []

    def recent_pending(client, namespace, owner, since, limit, *, timeout):
        nonlocal elapsed
        timeouts.append(timeout)
        if len(timeouts) == 1:
            if delay > timeout:
                raise DeadlineExceeded('pending units')
            elapsed += delay
            return [unit(7000 - i, 1.0) for i in range(limit)]
        elapsed += 0.25
        return [unit(900, 200.0)]

    monkeypatch.setattr(pending_audio, 'monotonic', lambda: elapsed)
    monkeypatch.setattr(pending_audio, 'current_stage', lambda: 'dev')
    monkeypatch.setattr(pending_audio, 'card', partial(pending_audio.card, now=NOW))
    monkeypatch.setattr(pending_audio.batch_pipeline_store, 'FirestoreStore', Mock())
    monkeypatch.setattr(pending_audio.batch_pipeline_store, 'recent_pending', recent_pending)
    future = Mock(spec=Future)
    future.result.return_value = []
    monkeypatch.setattr(pending_audio.conversation_list_executor, 'submit', Mock(return_value=future))

    response = phone.get(f'/v1/conversations/{pending_audio.card_id(UID)}')
    if delay > 4.0:
        assert response.status_code == 503
        assert response.headers['Retry-After'] == '2'
        assert timeouts == [4.0]
        future.result.assert_not_called()
    else:
        assert response.status_code == 200
        assert response.json()['id'] == pending_audio.card_id(UID)
        assert response.json()['tile_state'] == 'transcribing'
        assert timeouts == [4.0, 4.0 - delay]
        future.result.assert_called_once_with(timeout=4.0 - delay - 0.25)


def test_detail_does_not_discard_the_card_when_an_empty_read_returns_too_late(phone, monkeypatch):
    clock = Mock(return_value=0.0)

    def late_empty(uid, now, *, deadline):
        clock.return_value = deadline + 0.1
        return []

    monkeypatch.setattr(pending_audio, 'monotonic', clock)
    monkeypatch.setattr(pending_audio, 'card', partial(pending_audio.card, read_units=late_empty))
    response = phone.get(f'/v1/conversations/{pending_audio.card_id(UID)}')
    assert response.status_code == 503
    assert response.headers['Retry-After'] == '2'


def test_detail_stream_failure_is_retryable_and_empty_result_is_gone(phone, monkeypatch, caplog):
    # Keep the real Firestore stream and retry hook. Only the RPC transport is synthetic.
    def interrupted():
        yield from ()
        raise DeadlineExceeded('injected deadline')

    client = firestore.Client(project='synthetic-card', credentials=AnonymousCredentials())
    run_query = Mock(side_effect=[interrupted(), iter(())])
    client._firestore_api_internal = SimpleNamespace(run_query=run_query)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(pending_audio.batch_pipeline_store, 'get_data_plane_firestore_client', lambda: client)
    path = f'/v1/conversations/{pending_audio.card_id(UID)}'
    failed = phone.get(path)
    assert failed.status_code == 503
    assert failed.headers['Retry-After'] == '2'
    assert 'injected deadline' not in failed.text
    assert run_query.call_count == 1
    assert any(
        'outcome=read_failed type=DeadlineExceeded' in record.message and record.exc_info for record in caplog.records
    )
    assert phone.get(path).status_code == 404
    assert run_query.call_count == 2


@pytest.mark.parametrize('legacy', ['not_v3', 'held_out'])
def test_on_a_legacy_home_reads_the_card_id_as_a_stored_conversation(on, stored, monkeypatch, legacy):
    monkeypatch.setattr(routes.v3_pending_audio, 'card', lambda uid: dict(CARD))
    if legacy == 'not_v3':
        monkeypatch.setattr(routes, 'conversations_v3_enabled', lambda uid: False)
    else:
        monkeypatch.setattr(routes, 'v3_intake_held_out', lambda uid: True)
    with pytest.raises(HTTPException) as missing:
        detail(pending_audio.card_id(UID))
    assert missing.value.status_code == 404


def test_other_ids_and_other_clients_read_the_stored_conversation(on, stored, monkeypatch):
    def unexpected(uid):
        raise AssertionError('the card is read only for its own id from the phone app')

    monkeypatch.setattr(routes.v3_pending_audio, 'card', unexpected)
    for conversation_id, platform in (('another-id', 'ios'), (pending_audio.card_id(UID), 'macos')):
        with pytest.raises(HTTPException) as missing:
            detail(conversation_id, platform)
        assert missing.value.status_code == 404


def test_off_the_card_id_is_an_ordinary_missing_conversation(off, stored, monkeypatch):
    monkeypatch.setattr(routes.v3_pending_audio, 'card', lambda uid: dict(CARD))
    with pytest.raises(HTTPException) as missing:
        detail(pending_audio.card_id(UID))
    assert missing.value.status_code == 404


def test_the_store_read_is_the_owner_pending_index_with_a_capture_floor():
    from database import batch_pipeline_store

    steps = []

    class Query:
        def where(self, field, op, value):
            steps.append(('where', field, op, value))
            return self

        def order_by(self, field):
            steps.append(('order_by', field))
            return self

        def select(self, fields):
            steps.append(('select', tuple(fields)))
            return self

        def limit(self, count):
            steps.append(('limit', count))
            return self

        def stream(self, **kwargs):
            steps.append(('stream', kwargs))
            return [SimpleNamespace(to_dict=lambda: {'state': 'ready'})]

    client = SimpleNamespace(collection=lambda name: steps.append(('collection', name)) or Query())
    rows = batch_pipeline_store.recent_pending(client, 'batch_pipeline_prod', 'key', 123.0, 500, timeout=1.5)
    assert rows == [{'state': 'ready'}]
    assert steps == [
        ('collection', 'batch_pipeline_prod_jobs'),
        ('where', 'owner_key', '==', 'key'),
        ('where', 'merge_pending', '==', True),
        ('where', 'capture_at', '>=', 123.0),
        ('order_by', 'capture_at'),
        ('order_by', 'segment_id'),
        ('select', batch_pipeline_store.RECENT_PENDING_FIELDS),
        ('limit', 160),
        ('stream', {'timeout': 1.5, 'retry': FIRESTORE_NO_RETRY}),
    ]
