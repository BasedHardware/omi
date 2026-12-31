"""Same-account conversation deletes are accepted at once and erased in order.

Prod 2026-11-12: 1,021 phone cascade deletes, 848 answered 409 after the full
~20 s gate wait; one phone sent 53 deletes in the same second and only ~4 fit
behind a ~5 s serialized delete. A delete that finds a same-account delete
holding the account gate is now accepted (tombstone + hidden row + durable
erasure obligation in one commit, 204 at once) and the obligation runner
performs the request's own cascade under the gate, one at a time.
"""

from __future__ import annotations

import threading
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted, InvalidArgument

from database import conversation_batch_purge_jobs as purge_jobs
from database import conversation_tombstones, legal_holds, merged_sources
from database.account_deletion_projection_fence import ACCOUNT_DELETION_COLLECTION
from database.firestore_transaction_retry import run_with_transaction_contention_retry
from routers import conversations
from routers import users as users_router
from utils import cloud_tasks
from utils.conversations import deletion_batch_purge, merge_conversations
from utils.memory import memory_service
from utils.memory.memory_system import CanonicalApplyStateUnavailable, ensure_canonical_apply_control_state
from utils.other import storage
from utils.support import holds
from tests.support.pre_coalescing_worker import load_worker
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_conversation_delete_gate_wait import (  # noqa: F401 - fixtures
    GATE_PATH,
    HOLD_PATH,
    UID,
    _Snapshot,
    _Transaction,
    _gate_doc,
    gate_client,
)
from tests.unit.test_owner_storage_purge_and_gate import _Blob, _Bucket, _Client
from tests.unit.test_support_holds import _Client as HoldSupportClient
from utils.other.account_gate_app import register_account_gate_handlers

ERASURES = purge_jobs.ERASURE_COLLECTION


def _conversation_path(conversation_id):
    return f'users/{UID}/conversations/{conversation_id}'


def _tombstone(client, conversation_id):
    return client.docs.get(f'users/{UID}/{conversation_tombstones.COLLECTION}/{conversation_id}')


def _erasure(client, conversation_id):
    return client.docs.get(f'{ERASURES}/{purge_jobs.erasure_job_id(UID, conversation_id)}')


def _hidden(client, conversation_id):
    row = client.docs.get(_conversation_path(conversation_id))
    return row is None or conversations.conversations_db.is_soft_deleted(row)


def _hold(client, active=True):
    client.docs[HOLD_PATH] = {
        'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
        'issuer': 'legal_hold_service',
        'active': active,
    }


def _due(client, now=None, collection=purge_jobs.COLLECTION, limit=None, field='due_at'):
    now = now or purge_jobs._now()
    rows = sorted(
        (row[field], path)
        for path, row in client.docs.items()
        if path.startswith(f'{collection}/') and path.count('/') == 1 and row.get(field) and row[field] <= now
    )
    return [_RefSnapshot(client, path) for _due_at, path in rows][:limit]


class _RefSnapshot:
    def __init__(self, client, path):
        self.id = path.rsplit('/', 1)[-1]
        self._row = dict(client.docs[path])

    def to_dict(self):
        return dict(self._row)


def _advance(client, seconds):
    """Pretend every erasure obligation's timers elapsed."""
    for path, row in client.docs.items():
        if path.startswith(f'{ERASURES}/') and path.count('/') == 1:
            for field in ('due_at', 'lease_until'):
                if row.get(field) is not None:
                    row[field] = row[field] - purge_jobs.timedelta(seconds=seconds)


@pytest.fixture
def plane(monkeypatch, gate_client):
    """One in-memory Firestore for rows, tombstones, obligations, the gate and the hold."""
    client = gate_client

    def document(path):
        collection, document_id = path.split('/', 1)
        return client.collection(collection).document(document_id)

    monkeypatch.setattr(client, 'document', document, raising=False)
    monkeypatch.setattr(conversation_tombstones, 'db', client)
    monkeypatch.setattr(conversation_tombstones, '_in_transaction', lambda _c, body: body(_Transaction(client)))
    monkeypatch.setattr('database._client.get_firestore_client', lambda: client)
    monkeypatch.setattr(purge_jobs, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(purge_jobs, '_in_transaction', lambda _c, body: body(_Transaction(client)))
    from database import from_segments_chunks

    monkeypatch.setattr(from_segments_chunks, 'purge_chunks', lambda *args, **kwargs: None)
    monkeypatch.setattr(legal_holds, '_gate_wait_sleep', lambda seconds: time.sleep(min(seconds, 0.01)))
    monkeypatch.setattr(legal_holds, '_gate_wait_jitter', lambda: 0.0)
    for index in range(60):
        client.docs[_conversation_path(f'c{index}')] = {'created_at': 'original', 'sync_merged_from': []}
    return client


@pytest.fixture
def cascade(monkeypatch, plane):
    """The real route, gate, accept writer and eraser; only storage side effects are stubbed."""
    state = type('State', (), {})()
    state.erased, state.inside, state.peak = [], [0], [0]
    state.voices_hidden = []
    monkeypatch.setattr(
        'utils.conversations.merge_conversations.hide_held_voice_samples',
        lambda uid, conversation_id: state.voices_hidden.append(conversation_id),
    )
    lock = threading.Lock()
    for name in (
        'delete_owner_prompt_embedding_cache',
        'delete_conversation_screen_frames',
        'delete_privacy_conversation_audio',
        'delete_vector',
        'delete_transcript_chunk_vectors',
        'delete_action_item_vectors_batch',
        'record_product_event',
        'MemoryService',
    ):
        monkeypatch.setattr(conversations, name, MagicMock())
    monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', lambda *a, **k: {})
    # The gate store does not implement Firestore collection queries. The wire
    # contract exercises real sibling paging with an intervening legal hold.
    monkeypatch.setattr(conversations.conversations_db, 'delete_pipeline_ledger_row', MagicMock())
    monkeypatch.setattr(conversations, 'retraction_can_be_skipped', lambda *args, **kwargs: True)
    monkeypatch.setattr(conversations.action_items_db, 'get_action_items_by_conversation', lambda *a, **k: [])
    monkeypatch.setattr(conversations.action_items_db, 'get_action_items', lambda *a, **k: [])
    monkeypatch.setattr(conversations.action_items_db, 'delete_action_items_for_conversation', MagicMock())
    monkeypatch.setattr(conversations, 'db_client_module', MagicMock(db=plane))

    def hard_delete(uid, conversation_id):
        with lock:
            state.inside[0] += 1
            state.peak[0] = max(state.peak[0], state.inside[0])
        time.sleep(0.1)  # a real cascade holds the account gate for seconds
        with lock:
            state.inside[0] -= 1
            state.erased.append(conversation_id)
            plane.docs.pop(_conversation_path(conversation_id), None)

    monkeypatch.setattr(conversations, 'delete_conversation_and_frame_evidence', hard_delete)
    monkeypatch.setattr(deletion_batch_purge, 'is_conversation_batch_purge_dispatch_configured', lambda: True)
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_consumer_ready', lambda: True)
    state.sent = []
    monkeypatch.setattr(deletion_batch_purge, 'conversation_batch_purge_task_pending', lambda *a, **k: False)
    monkeypatch.setattr(
        deletion_batch_purge,
        'enqueue_conversation_batch_purge',
        lambda job, gen, erasure=False: state.sent.append((job, gen, erasure)),
    )
    monkeypatch.setattr(
        purge_jobs,
        'due_jobs',
        lambda *, now=None, collection=purge_jobs.COLLECTION, limit=None, post_window=False: _due(
            plane, now, collection, limit, 'post_window_due_at' if post_window else 'due_at'
        ),
    )
    app = FastAPI()
    register_account_gate_handlers(app)
    app.include_router(conversations.router)
    app.dependency_overrides[conversations.auth.get_current_user_uid] = lambda: UID
    state.app = app
    return state


def _drain_erasures(plane, cascade, *, passes=40):
    """Reconciler passes plus the consumer running each dispatched erasure, until none is owed."""
    outcomes, per_pass = [], []
    for _ in range(passes):
        if not any(path.startswith(f'{ERASURES}/') for path in plane.docs):
            break
        cascade.sent.clear()
        deletion_batch_purge.reconcile_conversation_batch_purges()
        erasures = [(job, gen) for job, gen, erasure in cascade.sent if erasure]
        per_pass.append(len(erasures))
        for job, gen in erasures:
            hide = lambda uid, cid: cascade.voices_hidden.append(cid)  # noqa: E731
            erase = conversations.erase_accepted_conversation
            outcomes.append(purge_jobs.run_erasure_job(job, gen, erase=erase, hide=hide))
        _advance(plane, deletion_batch_purge.ERASURE_SPREAD_SECONDS + purge_jobs.BUSY_RETRY_SECONDS)
    return outcomes, per_pass


def test_53_same_second_deletes_all_return_204_fast_and_all_end_erased(plane, cascade):
    statuses, elapsed = [], []
    record = threading.Lock()
    start = threading.Barrier(53)

    def delete(conversation_id):
        with TestClient(cascade.app) as client:
            start.wait()
            began = time.monotonic()
            status = client.delete(f'/v1/conversations/{conversation_id}?cascade=true').status_code
            with record:
                statuses.append(status)
                elapsed.append(time.monotonic() - began)

    threads = [threading.Thread(target=delete, args=(f'c{i}',)) for i in range(53)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert statuses == [204] * 53
    # Serialized behind the gate this took 53 x 0.1 s = 5.3 s, and past 20 s it answered 409.
    assert max(elapsed) < 3.0
    for index in range(53):
        assert _tombstone(plane, f'c{index}'), 'every accepted delete records its intent'
        assert _hidden(plane, f'c{index}'), 'the conversation disappears for the user at once'
    accepted = [f'c{i}' for i in range(53) if _erasure(plane, f'c{i}')]
    assert accepted, 'the burst must exercise the accept path'
    assert len(accepted) + len(cascade.erased) == 53

    outcomes, per_pass = _drain_erasures(plane, cascade)

    assert sorted(cascade.erased) == sorted(f'c{i}' for i in range(53))
    assert all(plane.docs.get(_conversation_path(f'c{i}')) is None for i in range(53))
    assert not any(path.startswith(f'{ERASURES}/') for path in plane.docs)
    assert cascade.peak[0] == 1, 'two same-account cascades ran inside the account gate at once'
    assert max(per_pass) <= deletion_batch_purge.MAX_ERASURES_PER_ACCOUNT
    assert outcomes.count('erased') == len(accepted)
    # Each erasure ran the request's cascade, which arms the batch purge next to its tombstone.
    for conversation_id in accepted:
        assert plane.docs.get(f'{purge_jobs.COLLECTION}/{purge_jobs.job_id(UID, conversation_id)}')
    # Untouched conversations stay.
    assert plane.docs.get(_conversation_path('c59')) is not None


def _accept_behind_peer(cascade, conversation_id='c1'):
    with TestClient(cascade.app) as client:
        return client.delete(f'/v1/conversations/{conversation_id}?cascade=true')


def _delete_from(cascade, platform, query='?cascade=true', intent=None):
    headers = {'X-App-Platform': platform, 'X-Delete-Intent': intent}
    headers = {name: value for name, value in headers.items() if value is not None}
    with TestClient(cascade.app) as client:
        assert client.delete(f'/v1/conversations/c1{query}', headers=headers).status_code == 204


@pytest.mark.parametrize('road', ['at_once', 'accepted', 'held'])
@pytest.mark.parametrize(
    'platform, query, voices_too',
    [
        *((platform, '?cascade=true', True) for platform in ('ios', 'android', 'macos', 'web')),
        *((platform, '?cascade=true', False) for platform in ('windows', 'linux', '', None)),
        *((platform, '', False) for platform in ('ios', 'windows', None)),
    ],
)
def test_only_a_delete_that_a_person_tapped_says_the_voice_samples_go(
    plane, cascade, road, platform, query, voices_too
):
    if road == 'accepted':
        plane.docs[GATE_PATH] = _gate_doc()
        if not query:
            pytest.skip('only a cascade delete is accepted behind another delete')
    if road == 'held':
        _hold(plane)
    _delete_from(cascade, platform, query)
    assert _tombstone(plane, 'c1')['erases_voice_samples'] is voices_too


@pytest.mark.parametrize(
    'query, intent, voices_too',
    [('?cascade=true', 'person', True), ('?cascade=true', 'cleanup', False), ('?cascade=true', '', False)]
    + [('', 'person', False)],
)
def test_an_app_that_also_deletes_by_itself_says_when_a_person_tapped(plane, cascade, query, intent, voices_too):
    _delete_from(cascade, 'windows', query, intent)
    assert _tombstone(plane, 'c1')['erases_voice_samples'] is voices_too


@pytest.mark.parametrize('platform, voices_too', [('ios', True), ('windows', False)])
def test_a_delete_that_meets_a_peer_only_at_the_gate_says_it_too(plane, cascade, monkeypatch, platform, voices_too):
    monkeypatch.setattr(conversations, '_same_account_delete_running', lambda uid, db_client: False)
    plane.docs[GATE_PATH] = _gate_doc()
    _delete_from(cascade, platform)
    assert cascade.erased == [] and _tombstone(plane, 'c1')['erases_voice_samples'] is voices_too


@pytest.mark.parametrize('platform, voices_too', [('ios', True), ('windows', False)])
def test_a_delete_whose_recording_has_no_room_for_the_cut_says_it_too(
    plane, cascade, monkeypatch, platform, voices_too
):
    owed = MagicMock(side_effect=conversation_tombstones.RecordingCutOwed)
    monkeypatch.setattr(conversation_tombstones, 'record_deletion', owed)
    _delete_from(cascade, platform)
    owed.assert_called_once()
    assert cascade.erased == [] and _tombstone(plane, 'c1')['erases_voice_samples'] is voices_too


def test_a_later_tap_adds_the_voice_samples_and_nothing_takes_them_back(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc()
    _delete_from(cascade, 'windows')
    first = dict(_tombstone(plane, 'c1'))
    assert first['erases_voice_samples'] is False
    _delete_from(cascade, 'ios')
    _delete_from(cascade, 'windows')
    assert _tombstone(plane, 'c1') == {**first, 'erases_voice_samples': True}

    plane.docs.pop(GATE_PATH)
    _drain_erasures(plane, cascade)
    assert cascade.erased == ['c1'] and _tombstone(plane, 'c1')['erases_voice_samples'] is True


def test_a_later_tap_that_erases_at_once_adds_the_voice_samples_too(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc()
    _delete_from(cascade, 'windows')
    first = dict(_tombstone(plane, 'c1'))
    plane.docs.pop(GATE_PATH)
    _delete_from(cascade, 'ios')
    assert cascade.erased == ['c1'] and _tombstone(plane, 'c1') == {**first, 'erases_voice_samples': True}


@pytest.fixture
def stored_rows(cascade, plane, monkeypatch):
    read = lambda uid, cid, **_kwargs: plane.docs.get(_conversation_path(cid))  # noqa: E731
    monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', read)


@pytest.mark.parametrize('query', ['', '?cascade=true'])
@pytest.mark.usefixtures('stored_rows')
def test_a_tap_takes_the_voice_samples_of_a_conversation_that_an_app_had_removed_by_itself(plane, cascade, query):
    _delete_from(cascade, 'windows', query)
    assert _conversation_path('c1') not in plane.docs
    first, erased = dict(_tombstone(plane, 'c1')), list(cascade.erased)
    # A repeat with more than the first delete covered is in test_wider_delete_firestore.py.
    for platform, asked in (('windows', query), (None, query), ('ios', '')):
        _delete_from(cascade, platform, asked)
    assert cascade.erased == erased and _tombstone(plane, 'c1') == first
    _delete_from(cascade, 'ios')
    # The row is gone, so a failed attempt would look finished to the next tap. The runner owes it instead.
    assert cascade.erased == erased and _erasure(plane, 'c1')
    assert _tombstone(plane, 'c1') == {**first, 'erases_voice_samples': True, 'delete_scope': 'everything'}
    _delete_from(cascade, 'ios')
    _drain_erasures(plane, cascade)
    assert cascade.erased == [*erased, 'c1'] and not _erasure(plane, 'c1')
    _delete_from(cascade, 'ios')
    assert not _erasure(plane, 'c1'), 'the next tap has nothing left to do'


@pytest.mark.usefixtures('stored_rows')
def test_a_tap_on_a_conversation_that_a_merge_removed_changes_nothing(plane, cascade):
    row = plane.docs.pop(_conversation_path('c1'))
    marker = conversation_tombstones._tombstone_payload('c1', row, None)
    plane.docs[f'users/{UID}/deleted_conversations/c1'] = dict(marker)
    _delete_from(cascade, 'ios')
    assert cascade.erased == [] and _tombstone(plane, 'c1') == marker and 'erases_voice_samples' not in marker


@pytest.fixture
def unlisted(monkeypatch):
    """No living conversation lists the ID. test_shared_conversation_audio.py runs the real queries."""
    lookup = MagicMock(return_value=False)
    monkeypatch.setattr(merged_sources, 'listed_by_a_living', lookup)
    return lookup


@pytest.mark.parametrize('road', ['at_once', 'accepted', 'held'])
@pytest.mark.parametrize('taught', [True, False])
@pytest.mark.usefixtures('stored_rows', 'unlisted')
def test_a_row_that_a_merge_took_over_keeps_its_voices(plane, cascade, monkeypatch, road, taught):
    """A merge by hand removes its sources and leaves no marker. An old list on a phone still shows them."""
    plane.docs.pop(_conversation_path('c1'))
    monkeypatch.setattr(conversations, 'has_voice_samples_taught_from', lambda uid, cid: taught and cid == 'c1')
    if road == 'accepted':
        plane.docs[GATE_PATH] = _gate_doc()
    if road == 'held':
        _hold(plane)
    for platform in ('windows', 'ios'):
        _delete_from(cascade, platform)
    marker = _tombstone(plane, 'c1')
    assert 'erases_voice_samples' not in marker if taught else marker['erases_voice_samples'] is True


@pytest.mark.usefixtures('stored_rows')
def test_a_delete_waits_if_it_cannot_tell_whether_a_merge_took_the_row_over(plane, cascade, monkeypatch, unlisted):
    plane.docs.pop(_conversation_path('c1'))
    monkeypatch.setattr(conversations, 'has_voice_samples_taught_from', MagicMock(side_effect=ConnectionError))
    assert _accept_behind_peer(cascade).status_code == 503
    assert _tombstone(plane, 'c1') is None and cascade.erased == []
    unlisted.assert_not_called()  # the merge check refused, before the lookup


@pytest.mark.parametrize('road', ['at_once', 'accepted', 'held'])
@pytest.mark.parametrize('moved', [True, False])
@pytest.mark.usefixtures('stored_rows')
def test_a_source_that_a_merge_has_not_removed_yet_keeps_its_voices(plane, cascade, road, moved):
    if moved:
        plane.docs[_conversation_path('c1')].update(status='merging', transcript_corrections_moved_to='merged')
    if road == 'accepted':
        plane.docs[GATE_PATH] = _gate_doc()
    if road == 'held':
        _hold(plane)
    _delete_from(cascade, 'ios')
    marker = _tombstone(plane, 'c1')
    assert 'erases_voice_samples' not in marker if moved else marker['erases_voice_samples'] is True


@pytest.mark.parametrize('road', ['at_once', 'accepted', 'held'])
@pytest.mark.parametrize('again', [False, True])
def test_a_merge_that_took_the_row_over_after_the_route_read_it_keeps_the_voices(plane, cascade, road, again):
    """Only the transaction that writes the marker sees the merge."""
    plane.docs[_conversation_path('c1')].update(status='merging', transcript_corrections_moved_to='merged')
    if again:
        plane.docs[f'users/{UID}/deleted_conversations/c1'] = {'erases_voice_samples': False}
    if road == 'accepted':
        plane.docs[GATE_PATH] = _gate_doc()
    if road == 'held':
        _hold(plane)
    _delete_from(cascade, 'ios')
    assert _tombstone(plane, 'c1').get('erases_voice_samples') is (False if again else None)


@pytest.mark.usefixtures('stored_rows')
def test_a_repeated_tap_waits_if_it_cannot_read_what_the_first_delete_left(plane, cascade, monkeypatch):
    _delete_from(cascade, 'windows')
    marker = dict(_tombstone(plane, 'c1'))
    monkeypatch.setattr(conversation_tombstones, 'left_voice_samples', MagicMock(side_effect=ConnectionError))
    with TestClient(cascade.app) as client:
        answer = client.delete('/v1/conversations/c1?cascade=true', headers={'X-App-Platform': 'ios'})
    assert answer.status_code == 503 and _tombstone(plane, 'c1') == marker


def test_busy_peer_gate_accepts_without_waiting_and_erases_nothing(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc()  # another delete of this account holds the gate
    began = time.monotonic()
    response = _accept_behind_peer(cascade)
    assert response.status_code == 204 and response.content == b''
    assert response.headers['X-Omi-Delete-Outcome'] == 'accepted_deferred'
    assert time.monotonic() - began < 1.0
    assert cascade.erased == []
    assert _tombstone(plane, 'c1') and _hidden(plane, 'c1')
    assert plane.docs[_conversation_path('c1')]['deleted'] is True  # retained until the runner erases
    owed = _erasure(plane, 'c1')
    assert owed['uid'] == UID and owed['conversation_id'] == 'c1' and owed['due_at']
    conversations.record_product_event.assert_called_once()


def test_the_mark_keeps_the_job_that_made_a_merged_card_after_its_row_is_gone(plane, cascade):
    plane.docs[_conversation_path('c1')]['merge_target_job_id'] = 'merge-job'
    plane.docs[GATE_PATH] = _gate_doc()
    for conversation_id in ('c1', 'c2'):
        assert _accept_behind_peer(cascade, conversation_id).status_code == 204
    del plane.docs[_conversation_path('c1')]
    conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=plane)
    assert _tombstone(plane, 'c1')['merge_target_job_id'] == 'merge-job'
    assert 'merge_target_job_id' not in _tombstone(plane, 'c2')


def test_hold_placed_after_acceptance_stops_erasure_and_keeps_it_hidden_and_retained(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    plane.docs.pop(GATE_PATH)
    _hold(plane)

    assert cascade.voices_hidden == []  # no hold yet when the delete was accepted
    outcomes, _per_pass = _drain_erasures(plane, cascade, passes=1)

    assert outcomes == ['held']
    assert cascade.erased == [] and cascade.voices_hidden == ['c1']
    assert plane.docs[_conversation_path('c1')]['deleted'] is True  # retained under the hold
    assert _tombstone(plane, 'c1') and _hidden(plane, 'c1')
    owed = _erasure(plane, 'c1')
    assert owed['last_outcome'] == 'held'
    drained = deletion_batch_purge.ERASURE_SPREAD_SECONDS + purge_jobs.BUSY_RETRY_SECONDS  # the helper's advance
    recheck = purge_jobs.HOLD_RECHECK_SECONDS - drained - 5
    assert owed['due_at'] >= purge_jobs._now() + purge_jobs.timedelta(seconds=recheck)

    _hold(plane, active=False)  # released: the hourly recheck erases it
    _advance(plane, purge_jobs.HOLD_RECHECK_SECONDS + 1)
    outcomes, _per_pass = _drain_erasures(plane, cascade, passes=1)
    assert outcomes == ['erased'] and cascade.erased == ['c1']


def test_a_runner_that_cannot_hide_a_held_delete_fails_and_tries_again(plane, cascade):
    def unavailable(*_args):
        raise RuntimeError('synthetic outage')

    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    plane.docs.pop(GATE_PATH)
    _hold(plane)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    job, gen = next((job, gen) for job, gen, erasure in cascade.sent if erasure)
    erase = conversations.erase_accepted_conversation
    with pytest.raises(RuntimeError, match='synthetic outage'):
        purge_jobs.run_erasure_job(job, gen, erase=erase, hide=unavailable)
    assert _erasure(plane, 'c1')['last_outcome'] == 'failed' and cascade.erased == []
    _advance(plane, 3600)
    outcomes, _per_pass = _drain_erasures(plane, cascade, passes=1)
    assert outcomes == ['held'] and cascade.voices_hidden == ['c1']


def test_hold_racing_the_gate_inside_the_eraser_still_wins(plane, cascade, monkeypatch):
    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    plane.docs.pop(GATE_PATH)
    # The preflight passed; the hold lands before the eraser's gate acquisition.
    monkeypatch.setattr(purge_jobs, 'assert_account_deletion_permitted', lambda *a, **k: _hold(plane))
    outcomes, _per_pass = _drain_erasures(plane, cascade, passes=1)
    assert outcomes == ['held']
    assert cascade.erased == []
    assert plane.docs[_conversation_path('c1')]['deleted'] is True


def test_account_deletion_supersedes_an_accepted_delete(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    plane.docs[GATE_PATH] = _gate_doc(kind='account_deletion')  # the wipe is running
    deletion_batch_purge.reconcile_conversation_batch_purges()
    job, gen, _erasure_kind = cascade.sent[-1]
    with pytest.raises(legal_holds.DestructiveOperationInProgress):
        purge_jobs.run_erasure_job(job, gen, erase=conversations.erase_accepted_conversation)
    assert cascade.erased == []
    assert _erasure(plane, 'c1')['last_outcome'] == 'failed'  # kept and redriven, never dropped
    # The wipe finishes: the user's subtree (row and tombstone) is gone.
    for path in [path for path in plane.docs if path.startswith(f'users/{UID}/')]:
        plane.docs.pop(path)
    plane.docs.pop(GATE_PATH)
    _advance(plane, purge_jobs.REDRIVE_SECONDS + 1)
    outcomes, _per_pass = _drain_erasures(plane, cascade, passes=1)
    assert outcomes == ['no_tombstone']
    assert cascade.erased == []
    assert _erasure(plane, 'c1') is None


@pytest.mark.parametrize('race', [False, True])
def test_account_deletion_projection_fence_holds_erasure(plane, cascade, monkeypatch, race):
    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    plane.docs.pop(GATE_PATH)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    job, generation, _ = cascade.sent[-1]
    marker_path = f'{ACCOUNT_DELETION_COLLECTION}/{UID}'
    marker = {'wipe_status': 'running'}
    if not race:
        plane.docs[marker_path] = marker

    def erase(uid, _cid, _sources):
        # The marker arrives after preflight but before canonical apply.
        plane.docs[marker_path] = marker
        client = StrictFirestore({(ACCOUNT_DELETION_COLLECTION, uid): marker})
        ensure_canonical_apply_control_state(uid, db_client=client)
        pytest.fail('canonical apply crossed the deletion fence')

    eraser = MagicMock(side_effect=erase)
    monkeypatch.setattr(conversations, 'erase_accepted_conversation', eraser)
    cascade.app.include_router(users_router.router)
    cascade.app.dependency_overrides[users_router.verify_conversation_batch_purge_cloud_tasks_oidc] = lambda: 0
    before = purge_jobs._now()
    with TestClient(cascade.app) as client:
        response = client.post(
            '/v1/conversations/deletion-batch-purges/run',
            json={'job_id': job, 'generation': generation, 'kind': 'erasure'},
        )
    assert response.status_code == 200 and response.json()['outcome'] == 'held'
    assert eraser.call_count == int(race)
    owed = _erasure(plane, 'c1')
    assert owed['last_outcome'] == 'held' and owed['lease_until'] is None
    assert owed['due_at'] >= before + timedelta(seconds=purge_jobs.HOLD_RECHECK_SECONDS)
    assert _hidden(plane, 'c1') and _tombstone(plane, 'c1') and not cascade.erased
    assert cascade.voices_hidden == []  # the wipe takes the people, nothing is kept back


@pytest.mark.parametrize('failure', ['unreadable', 'malformed'])
def test_canonical_apply_state_failures_still_fail_erasure(plane, cascade, failure):
    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    plane.docs.pop(GATE_PATH)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    job, generation, _ = cascade.sent[-1]
    eraser = MagicMock(side_effect=CanonicalApplyStateUnavailable(f'canonical apply control state is {failure}'))
    with pytest.raises(CanonicalApplyStateUnavailable, match=failure):
        purge_jobs.run_erasure_job(job, generation, erase=eraser)
    assert _erasure(plane, 'c1')['last_outcome'] == 'failed'
    assert _hidden(plane, 'c1') and not cascade.erased


def test_reconciler_redrives_a_lost_erasure_task_and_an_old_consumer_cannot_drop_it(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    plane.docs.pop(GATE_PATH)
    job = purge_jobs.erasure_job_id(UID, 'c1')
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert cascade.sent == [(job, 1, True)]
    # Generation 1 is lost, or reaches a consumer that predates erasures (it looks among purge jobs).
    assert purge_jobs.run_job(job, 1) == 'missing'
    assert _erasure(plane, 'c1')
    assert deletion_batch_purge.reconcile_conversation_batch_purges().get('erasures_dispatched', 0) == 0
    _advance(plane, purge_jobs.REDRIVE_SECONDS + 1)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    assert cascade.sent[-1] == (job, 2, True)
    names = {cloud_tasks.conversation_erasure_task_id(job, gen) for job, gen, _e in cascade.sent}
    assert len(names) == 2
    assert purge_jobs.run_erasure_job(job, 1, erase=conversations.erase_accepted_conversation) == 'superseded'
    assert purge_jobs.run_erasure_job(job, 2, erase=conversations.erase_accepted_conversation) == 'erased'
    assert cascade.erased == ['c1'] and _erasure(plane, 'c1') is None


def test_erasure_behind_a_busy_gate_retries_soon_without_failing(plane, cascade, monkeypatch):
    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    monkeypatch.setattr(conversations, 'ACCEPTED_ERASURE_GATE_WAIT_SECONDS', 0.05)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    job, gen, _erasure_kind = cascade.sent[-1]
    assert purge_jobs.run_erasure_job(job, gen, erase=conversations.erase_accepted_conversation) == 'busy'
    owed = _erasure(plane, 'c1')
    assert owed['last_outcome'] == 'busy' and owed['attempts'] == 0 and owed['lease_until'] is None
    assert owed['due_at'] <= purge_jobs._now() + purge_jobs.timedelta(seconds=purge_jobs.BUSY_RETRY_SECONDS + 1)
    assert cascade.erased == []


@pytest.fixture
def erasure_task(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    plane.docs.pop(GATE_PATH)
    deletion_batch_purge.reconcile_conversation_batch_purges()
    [(job, generation, _)] = cascade.sent
    payload = {'kind': 'erasure', 'job_id': job, 'generation': generation}
    cascade.app.include_router(users_router.router)
    cascade.app.dependency_overrides[users_router.verify_conversation_batch_purge_cloud_tasks_oidc] = lambda: 0
    with TestClient(cascade.app) as client:
        yield lambda: client.post(cloud_tasks.CONVERSATION_BATCH_PURGE_PATH, json=payload)


def _assert_erasure_retry(response, plane, cascade):
    assert response.status_code == 409
    assert response.json() == {'detail': 'account_gate_busy'}
    assert response.headers['Retry-After'] == '2'
    owed = _erasure(plane, 'c1')
    assert owed['last_outcome'] == 'busy' and owed['due_at'] and owed['lease_until'] is None
    assert _tombstone(plane, 'c1') and _hidden(plane, 'c1') and cascade.erased == []


@pytest.mark.parametrize(
    'target, operation, error_type, rollback',
    [
        (legal_holds, 'acquire_destructive_operation', InvalidArgument, False),
        (conversations, '_delete_conversation_under_gate', InvalidArgument, True),
        (conversations, '_delete_conversation_under_gate', Aborted, False),
    ],
)
def test_expired_erasure_transaction_is_retryable(
    plane, cascade, erasure_task, monkeypatch, target, operation, error_type, rollback
):
    error = error_type('The referenced transaction has expired or is no longer valid.')
    with monkeypatch.context() as patch:
        patch.setattr(target, operation, MagicMock(side_effect=error))
        response = erasure_task()
    _assert_erasure_retry(response, plane, cascade)

    if rollback:
        old = load_worker().jobs
        monkeypatch.setattr(old, '_in_transaction', purge_jobs._in_transaction)
        monkeypatch.setattr(old, 'get_firestore_client', lambda: plane)
        # The rolled-back handler called the frozen worker before the hide callback existed.
        old_run = old.run_erasure_job

        def run_old(job, generation, *, erase, hide):
            assert hide is merge_conversations.hide_held_voice_samples
            return old_run(job, generation, erase=erase)

        monkeypatch.setattr(old, 'run_erasure_job', run_old)
        monkeypatch.setattr(users_router, 'conversation_batch_purge_jobs', old)
    retry = erasure_task()
    assert retry.status_code == 200 and retry.json() == {'status': 'done', 'outcome': 'erased'}
    assert erasure_task().json()['outcome'] == 'missing'
    assert cascade.erased == ['c1'] and _erasure(plane, 'c1') is None


@pytest.mark.parametrize(
    'error, exhaust_retry, expected_status',
    [
        (InvalidArgument('The referenced transaction has expired or is no longer valid.'), False, 409),
        (Aborted('The referenced transaction has expired or is no longer valid.'), True, 409),
        (Aborted('Too much contention on these documents.'), True, 500),
        (ValueError('unrelated'), False, 500),
    ],
)
def test_erasure_memory_cleanup_wraps_storage_failure(
    plane, cascade, erasure_task, monkeypatch, error, exhaust_retry, expected_status
):
    # Exercise MemoryService's real 503 wrapper, including an exhausted transaction retry beneath it.
    def fail_purge(*args, **kwargs):
        if exhaust_retry:
            run_with_transaction_contention_retry(
                object, MagicMock(side_effect=error), operation_name='memory_cleanup', max_attempts=1
            )
        raise error

    with monkeypatch.context() as patch:
        patch.setenv('FIRESTORE_READ_LEVERS', '{"ledger_purge_coalesce": 0}')
        patch.setattr(conversations, 'MemoryService', memory_service.MemoryService)
        patch.setattr(conversations, 'retraction_can_be_skipped', lambda *args, **kwargs: False)
        patch.setattr(
            memory_service,
            'retract_conversation_sourced_memories',
            MagicMock(return_value={'retracted_memory_ids': ['m1']}),
        )
        patch.setattr(memory_service.memory_source_index, 'retraction_historical_ids', MagicMock(return_value=[]))
        patch.setattr(memory_service.MemoryService, '_write_historical_overrides', MagicMock())
        purge = MagicMock(side_effect=fail_purge)
        patch.setattr(memory_service, 'purge_canonical_memory_projections', purge)
        response = erasure_task()
    purge.assert_called_once()
    assert response.status_code == expected_status
    if expected_status == 500:
        assert response.json() == {'status': 'retry'}
        assert _erasure(plane, 'c1')['last_outcome'] == 'failed'
        return
    _assert_erasure_retry(response, plane, cascade)
    _advance(plane, purge_jobs.BUSY_RETRY_SECONDS + 1)
    assert _drain_erasures(plane, cascade)[0] == ['erased']
    assert cascade.erased == ['c1'] and _erasure(plane, 'c1') is None


@pytest.mark.parametrize('error', [ValueError('unrelated'), InvalidArgument('bad field')])
def test_unrelated_erasure_failure_still_returns_500(plane, erasure_task, monkeypatch, error):
    monkeypatch.setattr(conversations, '_delete_conversation_under_gate', MagicMock(side_effect=error))
    response = erasure_task()
    assert response.status_code == 500 and response.json() == {'status': 'retry'}
    assert _erasure(plane, 'c1')['last_outcome'] == 'failed'


def test_account_wipe_at_request_time_still_rejects_and_writes_nothing(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc(kind='account_deletion')
    with TestClient(cascade.app, raise_server_exceptions=False) as client:
        response = client.delete('/v1/conversations/c1?cascade=true')
    assert response.status_code == 409
    assert _tombstone(plane, 'c1') is None and _erasure(plane, 'c1') is None
    assert 'deleted' not in plane.docs[_conversation_path('c1')]


def test_held_cascade_delete_is_hidden_and_retained_until_release_then_erased(plane, cascade):
    # P7 Decision 4: a hold blocks physical disposal, never product access.
    _hold(plane)
    with TestClient(cascade.app) as client:
        response = client.delete('/v1/conversations/c1?cascade=true')
    assert response.status_code == 204
    assert response.headers['X-Omi-Delete-Outcome'] == 'held_deferred'
    tombstone = _tombstone(plane, 'c1')
    assert tombstone['legal_hold_deferred'] is True and tombstone['erasure_armed'] is True
    assert _hidden(plane, 'c1') and _erasure(plane, 'c1')
    assert cascade.voices_hidden == ['c1']

    outcomes, _ = _drain_erasures(plane, cascade, passes=2)
    assert outcomes and set(outcomes) == {'held'}
    assert cascade.erased == [] and plane.docs.get(_conversation_path('c1')) is not None

    _hold(plane, active=False)
    _advance(plane, 3600)
    outcomes, _ = _drain_erasures(plane, cascade)
    assert 'erased' in outcomes and cascade.erased == ['c1']
    assert _tombstone(plane, 'c1')['legal_hold_deferred'] is False


@pytest.mark.parametrize('stop', ['failure', 'new_hold'])
def test_released_source_keeps_its_deferral_until_the_erasure_commits(plane, cascade, monkeypatch, stop):
    _hold(plane)
    with TestClient(cascade.app) as client:
        assert client.delete('/v1/conversations/c1?cascade=true').status_code == 204
    _hold(plane, active=False)
    _advance(plane, purge_jobs.HOLD_RECHECK_SECONDS)

    def interrupted(*args, **kwargs):
        if stop == 'failure':
            raise RuntimeError('audio unavailable')
        plane.docs.pop(_conversation_path('c1'))
        _hold(plane)

    monkeypatch.setattr(conversations, 'erase_accepted_conversation', interrupted)
    if stop == 'failure':
        with pytest.raises(RuntimeError, match='audio unavailable'):
            _drain_erasures(plane, cascade, passes=1)
    else:
        assert _drain_erasures(plane, cascade, passes=1)[0] == ['held']
    assert _tombstone(plane, 'c1')['legal_hold_deferred'] is True
    assert _erasure(plane, 'c1') is not None


def test_held_non_cascade_delete_is_hidden_retained_and_arms_no_erasure(plane, cascade):
    _hold(plane)
    with TestClient(cascade.app) as client:
        response = client.delete('/v1/conversations/c1')
    assert response.status_code == 204
    assert response.headers['X-Omi-Delete-Outcome'] == 'held_deferred'
    tombstone = _tombstone(plane, 'c1')
    assert tombstone['legal_hold_deferred'] is True and tombstone['erasure_armed'] is False
    assert _hidden(plane, 'c1')
    assert cascade.voices_hidden == ['c1']
    assert _erasure(plane, 'c1') is None, 'the runner only cascades; a non-cascade delete must not arm it'
    assert cascade.erased == [] and plane.docs.get(_conversation_path('c1')) is not None
    conversations.delete_privacy_conversation_audio.assert_not_called()
    conversations.delete_conversation_screen_frames.assert_not_called()


def test_a_held_delete_that_cannot_hide_the_voices_asks_for_a_retry(plane, cascade, monkeypatch):
    def unavailable(*_args):
        raise RuntimeError('synthetic outage')

    _hold(plane)
    with monkeypatch.context() as outage, TestClient(cascade.app) as client:
        outage.setattr('utils.conversations.merge_conversations.hide_held_voice_samples', unavailable)
        assert client.delete('/v1/conversations/c1').status_code == 503
    with TestClient(cascade.app) as client:
        response = client.delete('/v1/conversations/c1')
    assert response.status_code == 204 and response.headers['X-Omi-Delete-Outcome'] == 'held_deferred'
    assert cascade.voices_hidden == ['c1'] and cascade.erased == []


def test_held_non_cascade_delete_with_kill_switch_off_answers_gate_busy(plane, cascade, monkeypatch):
    monkeypatch.setenv('LEGAL_HOLD_DEFER_SINGLE_DELETE', 'false')
    _hold(plane)
    with TestClient(cascade.app, raise_server_exceptions=False) as client:
        response = client.delete('/v1/conversations/c1')
    assert response.status_code == 409
    assert response.json() == {'detail': 'account_gate_busy'}
    assert cascade.erased == []
    assert _tombstone(plane, 'c1') is None
    assert plane.docs.get(_conversation_path('c1')) is not None
    conversations.delete_privacy_conversation_audio.assert_not_called()


def test_hold_released_during_a_held_non_cascade_delete_falls_through_to_normal_deletion(plane, cascade, monkeypatch):
    # The hold is on another Firestore client, so it cannot join the tombstone transaction.
    # A release (and its follow-up scan) that lands between them must not strand an unarmed tombstone.
    from database import conversation_tombstones as tombstones

    accept = tombstones.accept_deletion

    def accept_then_release(*args, **kwargs):
        accept(*args, **kwargs)
        _hold(plane, active=False)

    monkeypatch.setattr(tombstones, 'accept_deletion', accept_then_release)
    _hold(plane)
    with TestClient(cascade.app) as client:
        response = client.delete('/v1/conversations/c1')
    assert response.status_code == 204
    assert response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    assert cascade.erased == ['c1']
    assert _tombstone(plane, 'c1')['legal_hold_deferred'] is False, 'erased: release follow-up owes nothing'


def test_a_failed_normal_delete_after_release_keeps_the_follow_up_marker(plane, cascade, monkeypatch):
    from fastapi import HTTPException

    from database import conversation_tombstones as tombstones

    accept = tombstones.accept_deletion

    def accept_then_release(*args, **kwargs):
        accept(*args, **kwargs)
        _hold(plane, active=False)

    def lake_unavailable(*args, **kwargs):
        raise HTTPException(status_code=503, detail='lake unavailable')

    monkeypatch.setattr(tombstones, 'accept_deletion', accept_then_release)
    monkeypatch.setattr(conversations, '_delete_conversation_under_gate', lake_unavailable)
    _hold(plane)
    with TestClient(cascade.app, raise_server_exceptions=False) as client:
        response = client.delete('/v1/conversations/c1')
    assert response.status_code == 503
    assert _tombstone(plane, 'c1')['legal_hold_deferred'] is True, 'still retained: release follow-up must list it'


def test_held_non_cascade_delete_keeps_an_obligation_an_earlier_accept_armed(plane, cascade):
    plane.docs[f'users/{UID}/{conversation_tombstones.COLLECTION}/c1'] = {'conversation_id': 'c1'}
    plane.docs[f'{ERASURES}/{purge_jobs.erasure_job_id(UID, "c1")}'] = {'uid': UID, 'conversation_id': 'c1'}
    _hold(plane)
    with TestClient(cascade.app) as client:
        assert client.delete('/v1/conversations/c1').status_code == 204
    tombstone = _tombstone(plane, 'c1')
    assert tombstone['legal_hold_deferred'] is True and tombstone['erasure_armed'] is True


def test_held_retry_marks_the_existing_tombstone_and_never_unarms_erasure(plane, cascade):
    _hold(plane)
    plane.docs[f'users/{UID}/deleted_conversations/c1'] = {'conversation_id': 'c1'}  # earlier partial delete
    with TestClient(cascade.app) as client:
        assert client.delete('/v1/conversations/c1').status_code == 204
        tombstone = _tombstone(plane, 'c1')
        assert tombstone['legal_hold_deferred'] is True and tombstone['erasure_armed'] is False
        assert client.delete('/v1/conversations/c1?cascade=true').status_code == 204
        assert _tombstone(plane, 'c1')['erasure_armed'] is True and _erasure(plane, 'c1')
        assert client.delete('/v1/conversations/c1').status_code == 204
    assert _tombstone(plane, 'c1')['erasure_armed'] is True


def test_held_cascade_delete_with_kill_switch_off_answers_gate_busy(plane, cascade, monkeypatch):
    monkeypatch.setenv('LEGAL_HOLD_DEFER_SINGLE_DELETE', 'false')
    _hold(plane)
    with TestClient(cascade.app, raise_server_exceptions=False) as client:
        response = client.delete('/v1/conversations/c1?cascade=true')
    assert response.status_code == 409
    assert cascade.erased == []


def test_unreadable_hold_authority_answers_gate_busy_and_writes_nothing(plane, cascade):
    plane.docs[HOLD_PATH] = {'schema_version': 'unknown', 'issuer': 'admin', 'active': True}
    with TestClient(cascade.app, raise_server_exceptions=False) as client:
        response = client.delete('/v1/conversations/c1')
    assert response.status_code == 409
    assert _tombstone(plane, 'c1') is None and cascade.erased == []


def test_free_gate_keeps_the_synchronous_cascade(plane, cascade):
    response = _accept_behind_peer(cascade)
    assert response.status_code == 204
    assert cascade.erased == ['c1'] and _erasure(plane, 'c1') is None and cascade.voices_hidden == []
    assert plane.docs.get(f'{purge_jobs.COLLECTION}/{purge_jobs.job_id(UID, "c1")}')  # batch purge armed


def test_response_audio_purge_is_owed_before_the_204_and_settled_once_it_succeeds(plane, cascade, monkeypatch):
    owed_when_purged = []

    def purge(uid, conversation_id, *, source_ids, owner_delete, keep_shared_originals):
        owed_when_purged.append(_erasure(plane, conversation_id))

    monkeypatch.setattr(conversations, 'delete_privacy_conversation_audio', purge)
    response = _accept_behind_peer(cascade)
    assert response.status_code == 204 and response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    # Armed before the response, due only after the redrive delay; the successful purge retired it.
    (owed,) = owed_when_purged
    assert owed['audio_purge_revision'] and owed['due_at'] > purge_jobs._now()
    assert _erasure(plane, 'c1') is None
    assert 'erasure_armed' not in _tombstone(plane, 'c1')


@pytest.mark.parametrize('loss', ['purge_failed', 'worker_lost'])
def test_unfinished_response_audio_purge_stays_owed_and_the_runner_erases_it(plane, cascade, monkeypatch, loss):
    from database.account_deletion_operational_holds import StoragePrefixPurgeError

    attempts = []

    def purge_fails_once(uid, conversation_id, *, source_ids, owner_delete, keep_shared_originals):
        attempts.append(conversation_id)
        if len(attempts) == 1:
            raise StoragePrefixPurgeError('owner storage list failed in sync: backendError')

    monkeypatch.setattr(conversations, 'delete_privacy_conversation_audio', purge_fails_once)
    if loss == 'worker_lost':
        attempts.append('lost')  # the worker exits after the 204, before the background purge runs
        monkeypatch.setattr(conversations, '_delete_privacy_audio_after_response', lambda *a, **k: None)
    response = _accept_behind_peer(cascade)
    assert response.status_code == 204 and _conversation_path('c1') not in plane.docs
    assert _erasure(plane, 'c1') is not None  # the row is gone; its audio is owed, not only logged

    assert _drain_erasures(plane, cascade, passes=1)[0] == []  # not due before the redrive delay
    _advance(plane, purge_jobs.INTERRUPTED_DELETE_SECONDS)
    outcomes, _ = _drain_erasures(plane, cascade, passes=1)
    assert outcomes == ['erased'] and _erasure(plane, 'c1') is None
    assert len(attempts) == 2 and attempts[-1] == 'c1'


def test_an_undecided_source_is_accepted_and_the_runner_finishes_the_delete(plane, cascade, monkeypatch):
    finish = conversations.delete_conversation_and_frame_evidence
    undecided = MagicMock(side_effect=conversation_tombstones.SourcesUndecided('c1'))
    monkeypatch.setattr(conversations, 'delete_conversation_and_frame_evidence', undecided)
    monkeypatch.setattr(conversations, 'delete_privacy_conversation_audio', undecided)
    response = _accept_behind_peer(cascade)
    assert response.status_code == 204 and response.headers['X-Omi-Delete-Outcome'] == 'accepted_deferred'
    assert _hidden(plane, 'c1') and _erasure(plane, 'c1')['audio_purge_revision'] is None
    _advance(plane, conversations.AUDIO_PURGE_REDRIVE_SECONDS)
    with pytest.raises(conversation_tombstones.SourcesUndecided):
        _drain_erasures(plane, cascade, passes=1)
    assert _hidden(plane, 'c1') and _erasure(plane, 'c1')['last_outcome'] == 'failed'

    monkeypatch.setattr(conversations, 'delete_conversation_and_frame_evidence', finish)
    monkeypatch.setattr(conversations, 'delete_privacy_conversation_audio', MagicMock())
    _advance(plane, 3600)
    assert _drain_erasures(plane, cascade, passes=1)[0] == ['erased']
    assert _conversation_path('c1') not in plane.docs and _erasure(plane, 'c1') is None


def test_an_undecided_source_answers_503_where_no_runner_comes_back(plane, cascade, monkeypatch):
    undecided = MagicMock(side_effect=conversation_tombstones.SourcesUndecided('c1'))
    monkeypatch.setattr(conversations, 'delete_conversation_and_frame_evidence', undecided)
    with TestClient(cascade.app) as client:
        assert client.delete('/v1/conversations/c1').status_code == 503
    assert _conversation_path('c1') in plane.docs and _tombstone(plane, 'c1')


def test_delete_answers_503_when_the_audio_purge_cannot_be_owed(plane, cascade, monkeypatch):
    monkeypatch.setattr(
        conversation_tombstones, 'owe_audio_purge', MagicMock(side_effect=ValueError('transaction exhausted'))
    )
    response = _accept_behind_peer(cascade)
    assert response.status_code == 503
    assert plane.docs.get(_conversation_path('c1')) is not None  # nothing acknowledged; a retry deletes it
    conversations.delete_privacy_conversation_audio.assert_not_called()


def test_settle_leaves_a_later_or_wider_arm_owed(plane):
    first = conversation_tombstones.owe_audio_purge(UID, 'c1', source_ids=['a'], due_in_seconds=600)
    second = conversation_tombstones.owe_audio_purge(UID, 'c1', source_ids=['b'], due_in_seconds=600)
    assert not conversation_tombstones.settle_audio_purge(UID, 'c1', revision=first, source_ids=['a'])
    assert not conversation_tombstones.settle_audio_purge(UID, 'c1', revision=second, source_ids=['b'])
    assert _erasure(plane, 'c1')['audio_source_ids'] == ['a', 'b']
    assert conversation_tombstones.settle_audio_purge(UID, 'c1', revision=second, source_ids=['a', 'b'])
    assert _erasure(plane, 'c1') is None


def test_audio_purge_cannot_retire_a_full_cascade_obligation(plane):
    revision = conversation_tombstones.owe_audio_purge(UID, 'c1', source_ids=['a'], due_in_seconds=600)
    assert revision is not None
    conversation_tombstones.accept_deletion(UID, 'c1')

    assert conversation_tombstones.owe_audio_purge(UID, 'c1', source_ids=['a'], due_in_seconds=600) is None
    assert not conversation_tombstones.settle_audio_purge(UID, 'c1', revision=revision, source_ids=['a'])
    assert _erasure(plane, 'c1')['audio_source_ids'] == ['a']


def test_audio_purge_cannot_retire_a_job_with_an_active_lease(plane):
    revision = conversation_tombstones.owe_audio_purge(UID, 'c1', source_ids=[], due_in_seconds=600)
    assert revision is not None
    owed = _erasure(plane, 'c1')
    owed['lease_until'] = datetime.now(timezone.utc) + timedelta(seconds=60)

    assert not conversation_tombstones.settle_audio_purge(UID, 'c1', revision=revision, source_ids=[])
    assert _erasure(plane, 'c1') is not None


def test_failed_response_audio_purge_without_dispatch_only_logs(plane, cascade, monkeypatch):
    from database.account_deletion_operational_holds import StoragePrefixPurgeError

    monkeypatch.setattr(
        conversations, 'delete_privacy_conversation_audio', MagicMock(side_effect=StoragePrefixPurgeError('x'))
    )
    monkeypatch.setattr(conversations, 'accepts_conversation_deletes', lambda: False)
    monkeypatch.setattr(deletion_batch_purge, 'is_conversation_batch_purge_dispatch_configured', lambda: False)
    monkeypatch.setattr('database.batch_pipeline_purge.purge_batch_owner', MagicMock())
    assert _accept_behind_peer(cascade).status_code == 204
    assert _erasure(plane, 'c1') is None  # dev/local: nothing would ever dispatch it


@pytest.mark.parametrize('accepted', [False, True], ids=['response-cleanup', 'accepted-eraser'])
@pytest.mark.parametrize('canonical_enabled', [True, False], ids=['canonical', 'prefix-only'])
def test_delete_holds_one_audio_gate_through_every_blob_delete(
    plane, cascade, monkeypatch, accepted, canonical_enabled
):
    kind = 'audio_conversation_deletion'
    objects = {
        f'{prefix}/{UID}/c1/audio'
        for prefix in ('chunks', 'audio', 'merged', 'playback', 'raw-live', 'audio-outbox', 'record-wal')
    } | {f'{prefix}/{UID}/shared/audio' for prefix in ('raw-sync', 'raw-mobile-batch')}
    private = _Bucket(objects)
    if canonical_enabled:
        monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    else:
        monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: _Client({'private': private}))
    monkeypatch.setattr(storage, 'get_canonical_audio_bucket', lambda: 'canonical')
    monkeypatch.setattr(storage.audio_purge, '_open_paths', lambda _: set())
    monkeypatch.setattr(storage.audio_purge, '_left_before', lambda _: {})
    monkeypatch.setattr(storage.audio_purge, '_is_needed_by', lambda uid, deleting, name: name != deleting)
    monkeypatch.setattr(_Blob, 'metadata', {'conversation_id': 'c1'}, raising=False)
    monkeypatch.setattr(conversations, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)
    place_transaction = legal_holds._place_legal_hold_transaction.to_wrap
    monkeypatch.setattr(legal_holds, '_place_legal_hold_transaction', place_transaction)

    tokens, deleted = set(), []

    def check_gate():
        gate = plane.docs[GATE_PATH]
        assert (gate['kind'], gate['state']) == (kind, 'running')
        tokens.add(gate['token'])

    def delete_packs(bucket, uid, conversation_id):
        assert (bucket, uid, conversation_id) == ('canonical', UID, 'c1')
        check_gate()
        deleted.append('canonical')

    def delete_blob(blob):
        if deleted == (['canonical'] if canonical_enabled else []):
            # Try placing a hold after canonical erasure, just before the first prefix mutation.
            with pytest.raises(legal_holds.DestructiveOperationInProgress, match='legal hold cannot overtake'):
                legal_holds.place_legal_hold(UID, issuer='legal_hold_service', firestore_client=plane)
        check_gate()
        deleted.append(blob.name)
        private.names.remove(blob.name)

    monkeypatch.setattr(storage.audio_packs, 'delete_conversation', delete_packs)
    monkeypatch.setattr(_Blob, 'delete', delete_blob)

    if accepted:
        plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    if accepted:
        assert not deleted and _erasure(plane, 'c1')
        plane.docs.pop(GATE_PATH)
        outcomes, _ = _drain_erasures(plane, cascade, passes=1)
        assert outcomes == ['erased']

    canonical = ['canonical'] if canonical_enabled else []
    assert deleted[: len(canonical)] == canonical
    assert sorted(deleted[len(canonical) :]) == sorted(objects)
    assert len(tokens) == 1 and plane.docs[GATE_PATH]['token'] in tokens
    assert plane.docs[GATE_PATH]['state'] == 'completed'
    assert not private.names and HOLD_PATH not in plane.docs


def test_hold_between_request_and_response_audio_gates_leaves_release_follow_up(plane, cascade, monkeypatch):
    plane.docs[_conversation_path('c1')]['sync_merged_from'] = ['donor-a']
    monkeypatch.setattr(
        conversations.conversations_db,
        'get_conversation_raw_snapshot',
        lambda *a, **k: plane.docs.get(_conversation_path('c1')),
    )
    monkeypatch.setenv('BUCKET_CANONICAL_AUDIO', 'canonical')
    monkeypatch.setattr(storage, 'get_canonical_audio_bucket', lambda: 'canonical')
    delete_packs = MagicMock()
    delete_prefixes = MagicMock()
    monkeypatch.setattr('database.merged_sources.claim', lambda uid, cid, listed, **_: list(dict.fromkeys(listed)))
    monkeypatch.setattr(storage.audio_packs, 'delete_conversation', delete_packs)
    monkeypatch.setattr(storage, 'delete_conversation_audio_files', delete_prefixes)
    monkeypatch.setattr(legal_holds, '_place_legal_hold_transaction', legal_holds._place_legal_hold_transaction.to_wrap)

    def place_hold_before_first_audio_attempt(uid, conversation_id, *, source_ids, owner_delete, keep_shared_originals):
        assert plane.docs[GATE_PATH]['kind'] == 'explicit_memory_deletion'
        assert plane.docs[GATE_PATH]['state'] == 'completed'
        assert _conversation_path('c1') not in plane.docs
        legal_holds.place_legal_hold(UID, issuer='legal_hold_service', firestore_client=plane)
        # Later attempts from the durable runner take the real audio gate without this interposition.
        monkeypatch.setattr(
            conversations, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio
        )
        storage.delete_privacy_conversation_audio(uid, conversation_id, source_ids=source_ids)

    monkeypatch.setattr(conversations, 'delete_privacy_conversation_audio', place_hold_before_first_audio_attempt)
    response = _accept_behind_peer(cascade)
    assert response.status_code == 204 and response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    delete_packs.assert_not_called()
    delete_prefixes.assert_not_called()
    assert _erasure(plane, 'c1')['audio_source_ids'] == ['donor-a']

    outcomes, _ = _drain_erasures(plane, cascade, passes=1)
    assert outcomes == ['held']
    delete_packs.assert_not_called()
    delete_prefixes.assert_not_called()

    legal_holds.place_legal_hold(UID, issuer='legal_hold_service', active=False, firestore_client=plane)
    follow_up = holds._held_deferred_deletes(HoldSupportClient(plane.docs), UID)
    assert follow_up['conversations'] == [{'conversation_id': 'c1', 'erasure_armed': True}]

    _advance(plane, purge_jobs.HOLD_RECHECK_SECONDS)
    outcomes, _ = _drain_erasures(plane, cascade, passes=1)
    assert outcomes == ['erased'] and _erasure(plane, 'c1') is None
    assert {call.args for call in delete_packs.call_args_list} == {
        ('canonical', UID, 'c1'),
        ('canonical', UID, 'donor-a'),
    }
    delete_prefixes.assert_called_once_with(UID, 'c1', owner_delete=True, keep_shared_originals=True)


def test_eraser_owes_merge_donor_audio_recorded_at_acceptance(plane, cascade):
    plane.docs[_conversation_path('c1')]['sync_merged_from'] = ['donor-a', 'c1']
    plane.docs[GATE_PATH] = _gate_doc()
    assert _accept_behind_peer(cascade).status_code == 204
    assert _erasure(plane, 'c1')['audio_source_ids'] == ['donor-a']
    plane.docs[_conversation_path('c1')]['sync_merged_from'] = []  # a partial earlier attempt lost the link
    assert _accept_behind_peer(cascade).status_code == 204  # a retried delete keeps what was recorded
    assert _erasure(plane, 'c1')['audio_source_ids'] == ['donor-a']
    plane.docs.pop(GATE_PATH)
    _drain_erasures(plane, cascade, passes=1)
    audio = conversations.delete_privacy_conversation_audio
    audio.assert_called_once()
    assert audio.call_args.kwargs['source_ids'] == ['donor-a']


def test_erasure_completion_keeps_donors_recorded_after_worker_claim(plane, cascade, monkeypatch):
    conversation_tombstones.accept_deletion(UID, 'c1')
    attempts = []

    def erase(uid, conversation_id, source_ids):
        attempts.append(source_ids)
        if len(attempts) == 1:
            # A background task that observed a hold can record its deferral
            # after the hold was released and a queued worker claimed the job.
            conversation_tombstones.defer_audio_erasure(uid, conversation_id, source_ids=['donor-a'])

    monkeypatch.setattr(conversations, 'erase_accepted_conversation', erase)
    outcomes, _ = _drain_erasures(plane, cascade)
    assert outcomes == ['superseded', 'erased']
    assert attempts == [[], ['donor-a']]
    assert _erasure(plane, 'c1') is None


@pytest.mark.parametrize(
    'enabled, status', [('true', 'completed'), ('off', 'processing'), (None, 'processing'), ('unknown', 'processing')]
)
def test_accept_transaction_reads_before_it_writes_and_keeps_the_first_tombstone(monkeypatch, enabled, status):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    if enabled is None:
        monkeypatch.delenv('CONVERSATION_PARKED_TERMINAL_STATUS_ENABLED', raising=False)
    else:
        monkeypatch.setenv('CONVERSATION_PARKED_TERMINAL_STATUS_ENABLED', enabled)
    path = ('users', UID, 'conversations', 'c1')
    start = datetime.now(timezone.utc)
    row = {'created_at': 'original', 'started_at': start, 'sync_merged_from': ['donor'], 'status': 'processing'}
    store = StrictFirestore({path: row})
    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', lambda *a, **k: None)
    conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=store, expected_exists=True)
    first = dict(store.rows[('users', UID, conversation_tombstones.COLLECTION, 'c1')])
    assert first['started_at'] == start and first['has_merged_sources'] is True
    assert 'sync_merged_from' not in first
    store.rows[path].pop('started_at')
    conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=store)
    assert store.rows[('users', UID, conversation_tombstones.COLLECTION, 'c1')] == first
    assert store.rows[path]['deleted'] is True
    assert store.rows[path]['status'] == status
    owed = store.rows[(ERASURES, purge_jobs.erasure_job_id(UID, 'c1'))]
    assert owed['audio_source_ids'] == ['donor'] and owed['uid'] == UID


@pytest.mark.parametrize(
    'external, flagged',
    [({'merge_metadata': {'source_conversation_ids': ['a', 'b']}}, True), ({'recording_session_id': 'r'}, False)],
)
def test_accept_marks_a_manual_merge_without_copying_its_sources(monkeypatch, external, flagged):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    start = datetime.now(timezone.utc)
    row = {'created_at': start, 'started_at': start, 'external_data': external}
    store = StrictFirestore({('users', UID, 'conversations', 'c1'): row})
    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', lambda *a, **k: None)
    conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=store, expected_exists=True)
    marker = store.rows[('users', UID, conversation_tombstones.COLLECTION, 'c1')]
    assert marker.get('has_merged_sources', False) is flagged
    assert 'merge_metadata' not in str(marker)


def test_accept_rejects_a_stale_delete_after_undo_removed_the_observed_copy(monkeypatch):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore

    store = StrictFirestore({})
    monkeypatch.setattr(legal_holds, 'assert_account_deletion_permitted', lambda *a, **k: None)
    with pytest.raises(conversation_tombstones.ConversationDeleteTargetChanged):
        conversation_tombstones.accept_deletion(UID, 'c1', firestore_client=store, expected_exists=True)
    assert ('users', UID, conversation_tombstones.COLLECTION, 'c1') not in store.rows
    assert (ERASURES, purge_jobs.erasure_job_id(UID, 'c1')) not in store.rows


def test_task_handler_routes_erasures_to_the_eraser(monkeypatch):
    import asyncio

    calls = []

    def run_erasure_job(job, generation, *, erase, hide):
        calls.append((job, generation, erase, hide))
        return 'erased'

    monkeypatch.setattr(purge_jobs, 'run_erasure_job', run_erasure_job)
    monkeypatch.setattr(purge_jobs, 'run_job', MagicMock(side_effect=AssertionError('not a batch purge')))

    class _Request:
        async def json(self):
            return {'job_id': 'j1', 'generation': 3, 'kind': 'erasure'}

    response = asyncio.run(users_router.run_conversation_batch_purge(_Request(), 0))
    assert response.status_code == 200
    assert calls == [('j1', 3, conversations.erase_accepted_conversation, merge_conversations.hide_held_voice_samples)]


def test_non_cascade_delete_purges_primary_audio_under_audio_gate_without_cascading(plane, cascade, monkeypatch):
    objects = {
        f'{prefix}/{UID}/c1/audio'
        for prefix in ('chunks', 'audio', 'merged', 'playback', 'raw-live', 'audio-outbox', 'record-wal')
    } | {f'chunks/{UID}/c2/sibling-audio'}
    private = _Bucket(objects)
    monkeypatch.delenv('BUCKET_CANONICAL_AUDIO', raising=False)
    monkeypatch.delenv('BUCKET_AUDIO_DERIVED', raising=False)
    monkeypatch.setattr(storage, 'private_cloud_sync_bucket', 'private')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: _Client({'private': private}))
    monkeypatch.setattr(storage.audio_purge, '_left_before', lambda _: {})
    monkeypatch.setattr(conversations, 'delete_privacy_conversation_audio', storage.delete_privacy_conversation_audio)

    seen_gates = []
    real_delete = _Blob.delete

    def record_gate_and_delete(blob):
        gate = plane.docs[GATE_PATH]
        seen_gates.append((gate['kind'], gate['state'], gate['token']))
        real_delete(blob)

    monkeypatch.setattr(_Blob, 'delete', record_gate_and_delete)

    with TestClient(cascade.app) as client:
        response = client.delete('/v1/conversations/c1')

    assert response.status_code == 204 and response.content == b''
    assert response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    assert private.names == {f'chunks/{UID}/c2/sibling-audio'}
    assert len({token for _kind, _state, token in seen_gates}) == 1
    assert all(kind == 'audio_conversation_deletion' and state == 'running' for kind, state, _t in seen_gates)
    assert plane.docs[GATE_PATH]['state'] == 'completed'
    assert _erasure(plane, 'c1') is None, 'non-cascade must never arm full-cascade conversation_erasure_jobs'
    conversations.MemoryService.assert_not_called()
    conversations.action_items_db.delete_action_items_for_conversation.assert_not_called()
    assert cascade.erased == ['c1']
    assert _conversation_path('c1') not in plane.docs
    assert _conversation_path('c2') in plane.docs


@pytest.mark.parametrize('blocked', [False, True], ids=['failed', 'blocked'])
def test_non_cascade_audio_purge_error_returns_503_retains_parent_and_retries(plane, cascade, monkeypatch, blocked):
    from database.account_deletion_operational_holds import StoragePrefixPurgeBlocked, StoragePrefixPurgeError

    err = (
        StoragePrefixPurgeBlocked({('private', f'chunks/{UID}/c1/a', 1): 'objectUnderActiveHold'})
        if blocked
        else StoragePrefixPurgeError('gcs transient')
    )
    calls = []

    def flaky_purge(uid, conversation_id, *, source_ids=None, owner_delete=False, keep_shared_originals=False):
        calls.append((uid, conversation_id, list(source_ids or [])))
        if len(calls) == 1:
            raise err

    monkeypatch.setattr(conversations, 'delete_privacy_conversation_audio', flaky_purge)
    monkeypatch.setattr(
        conversations.conversations_db,
        'get_conversation_raw_snapshot',
        lambda uid, cid, **kw: plane.docs.get(_conversation_path(cid)),
    )

    with TestClient(cascade.app) as client:
        first = client.delete('/v1/conversations/c1')
        assert first.status_code == 503
        assert first.json()['detail'] == 'Conversation storage deletion is busy, please retry'
        assert _conversation_path('c1') in plane.docs
        assert _erasure(plane, 'c1') is None
        conversations.delete_conversation_screen_frames.assert_not_called()

        second = client.delete('/v1/conversations/c1')
        assert second.status_code == 204
        assert second.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
        assert _conversation_path('c1') not in plane.docs
        assert _erasure(plane, 'c1') is None

    assert calls == [(UID, 'c1', []), (UID, 'c1', [])]


@pytest.mark.parametrize('cascade_param', ['false', 'true'])
def test_delete_skips_merged_donor_redirect_without_touching_audio_or_survivor(
    plane, cascade, monkeypatch, cascade_param
):
    plane.docs[_conversation_path('donor')] = {'id': 'donor', 'deleted': True, 'sync_merged_into': 'c1'}
    monkeypatch.setattr(
        conversations.conversations_db,
        'get_conversation_raw_snapshot',
        lambda uid, cid, **kw: plane.docs.get(_conversation_path(cid)),
    )

    with TestClient(cascade.app) as client:
        response = client.delete(f'/v1/conversations/donor?cascade={cascade_param}')

    assert response.status_code == 204 and response.content == b''
    assert response.headers['X-Omi-Delete-Outcome'] == 'already_deleted'
    assert _tombstone(plane, 'donor') is None
    assert _erasure(plane, 'donor') is None
    assert _conversation_path('donor') in plane.docs
    assert _conversation_path('c1') in plane.docs
    conversations.delete_privacy_conversation_audio.assert_not_called()
    conversations.delete_conversation_screen_frames.assert_not_called()
    assert cascade.erased == []


def test_non_cascade_delete_under_active_account_wipe_returns_409_without_tombstone(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc(kind='account_deletion')
    with TestClient(cascade.app, raise_server_exceptions=False) as client:
        response = client.delete('/v1/conversations/c1')
    assert response.status_code == 409
    assert response.json() == {'detail': 'account_gate_busy'}
    assert _tombstone(plane, 'c1') is None and _erasure(plane, 'c1') is None
    assert _conversation_path('c1') in plane.docs
    conversations.delete_privacy_conversation_audio.assert_not_called()


def test_non_cascade_delete_waits_out_explicit_memory_deletion_peer_gate_and_returns_204(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc(kind='explicit_memory_deletion')

    def release_peer():
        time.sleep(0.05)
        plane.docs.pop(GATE_PATH, None)

    releaser = threading.Thread(target=release_peer)
    releaser.start()
    try:
        with TestClient(cascade.app) as client:
            response = client.delete('/v1/conversations/c1')
    finally:
        releaser.join(timeout=5)
    assert response.status_code == 204 and response.content == b''
    assert response.headers['X-Omi-Delete-Outcome'] == 'tombstoned'
    assert cascade.erased == ['c1']
    conversations.delete_privacy_conversation_audio.assert_called_once()


def test_cascade_delete_accepts_behind_running_audio_conversation_deletion_gate(plane, cascade):
    plane.docs[GATE_PATH] = _gate_doc(kind='audio_conversation_deletion')
    response = _accept_behind_peer(cascade)
    assert response.status_code == 204 and response.content == b''
    assert response.headers['X-Omi-Delete-Outcome'] == 'accepted_deferred'
    assert _erasure(plane, 'c1') is not None


@pytest.mark.parametrize('forbidden', ['account_deletion', ''])
def test_gate_wait_and_running_check_forbid_account_deletion_or_unreadable_as_peer(plane, forbidden):
    with pytest.raises(ValueError, match='never a transient peer'):
        legal_holds.same_kind_gate_running(
            UID, kind='explicit_memory_deletion', firestore_client=plane, peer_kinds=frozenset({forbidden})
        )
    with pytest.raises(ValueError, match='never a transient peer'):
        with legal_holds.destructive_operation_gate(
            UID,
            kind='audio_conversation_deletion',
            firestore_client=plane,
            wait_seconds=1.0,
            peer_kinds=frozenset({forbidden}),
        ):
            pass


EXPECTED = 'X-Omi-Expected-Updated-At'
EPOCH = '1970-01-01T00:00:00Z'  # _Snapshot.update_time


@pytest.mark.parametrize('road', ['immediate', 'busy', 'peer_at_gate', 'held', 'held_partial', 'partial'])
@pytest.mark.parametrize('change', ['microsecond', 'missing', 'redirect', 'manual_merge', 'unavailable'])
def test_conditional_delete_checks_the_transaction_before_any_effect(plane, cascade, monkeypatch, road, change):
    if road.startswith('held'):
        _hold(plane)
    elif road in ('busy', 'peer_at_gate'):
        plane.docs[GATE_PATH] = _gate_doc()
        if road == 'peer_at_gate':
            monkeypatch.setattr(conversations, '_same_account_delete_running', lambda *args: False)
    row = plane.docs[_conversation_path('c1')]
    row['updated_at'] = _Snapshot.update_time  # A stored timestamp has no authority.
    row['sync_merged_from'] = 'invalid'  # A stale request must not even enumerate the donors.
    if change == 'missing':
        del plane.docs[_conversation_path('c1')]
    elif change == 'redirect':
        row['sync_merged_into'] = 'c2'
    elif change == 'manual_merge':
        row['transcript_corrections_moved_to'] = 'c2'
    elif change == 'unavailable':
        monkeypatch.setattr(_Snapshot, 'update_time', None)
    else:
        monkeypatch.setattr(_Snapshot, 'update_time', _Snapshot.update_time + timedelta(microseconds=1))

    def state():
        return {key: value for key, value in plane.docs.items() if key != GATE_PATH}

    before = deepcopy(state())
    with TestClient(cascade.app) as client:
        url = '/v1/conversations/c1' + ('' if road.endswith('partial') else '?cascade=true')
        response = client.delete(url, headers={EXPECTED: EPOCH, 'X-Delete-Intent': 'person'})
    if change == 'unavailable':
        assert response.status_code == 503
    else:
        assert (response.status_code, response.json()) == (412, {'detail': 'conversation_revision_changed'})
    assert 'X-Omi-Delete-Outcome' not in response.headers
    assert state() == before and not cascade.erased and not cascade.voices_hidden and not cascade.sent
    conversations.delete_owner_prompt_embedding_cache.assert_not_called()
    conversations.delete_privacy_conversation_audio.assert_not_called()
    conversations.action_items_db.delete_action_items_for_conversation.assert_not_called()
    conversations.delete_vector.assert_not_called()
    conversations.record_product_event.assert_not_called()


@pytest.mark.parametrize('road', ['immediate', 'busy', 'peer_at_gate', 'held', 'held_partial', 'partial'])
def test_lost_204_never_rearms_changes_scope_or_accepts_a_live_reuse(plane, cascade, monkeypatch, road):
    if road.startswith('held'):
        _hold(plane)
    elif road in ('busy', 'peer_at_gate'):
        plane.docs[GATE_PATH] = _gate_doc()
        if road == 'peer_at_gate':
            monkeypatch.setattr(conversations, '_same_account_delete_running', lambda *args: False)
    partial = road.endswith('partial')
    path = '/v1/conversations/c1'
    url = path if partial else path + '?cascade=true'
    headers = {EXPECTED: EPOCH, 'X-Delete-Intent': 'person'}
    with TestClient(cascade.app) as client:
        first = client.delete(url, headers=headers)
        assert first.status_code == 204
        assert _tombstone(plane, 'c1')['owner_delete'] == {
            'revision': _Snapshot.update_time,
            'cascade': not partial,
            'voice_samples': not partial,
        }
        assert _hidden(plane, 'c1')
        if road in ('held', 'busy', 'peer_at_gate'):
            assert _erasure(plane, 'c1') and not cascade.erased
        before = deepcopy(plane.docs)
        effects = (list(cascade.erased), list(cascade.voices_hidden))
        monkeypatch.setattr(_Snapshot, 'update_time', _Snapshot.update_time + timedelta(seconds=5))
        retry = client.delete(url, headers={**headers, EXPECTED: '1970-01-01T01:00:00.000000+01:00'})
        assert (retry.status_code, retry.content, retry.headers['X-Omi-Delete-Outcome']) == (
            204,
            b'',
            'already_deleted',
        )
        assert client.delete(url, headers={**headers, EXPECTED: '1970-01-01T00:00:00.000001Z'}).status_code == 412
        assert client.delete(path + ('?cascade=true' if partial else ''), headers=headers).status_code == 412
        if not partial:
            assert client.delete(url, headers={EXPECTED: EPOCH}).status_code == 412
        assert before == plane.docs
        plane.docs[_conversation_path('c1')] = {'id': 'c1', 'deleted': False}
        assert client.delete(url, headers=headers).status_code == 412
        assert not _hidden(plane, 'c1')
        assert (cascade.erased, cascade.voices_hidden) == effects
        conversations.record_product_event.assert_called_once()


def test_conditional_retry_finds_a_delete_committed_during_the_owner_read(plane, cascade, monkeypatch):
    url = '/v1/conversations/c1?cascade=true'
    headers = {EXPECTED: EPOCH, 'X-Delete-Intent': 'person'}
    with TestClient(cascade.app) as client:
        original = deepcopy(plane.docs)
        assert client.delete(url, headers=headers).status_code == 204
        committed = deepcopy(plane.docs)
        assert _conversation_path('c1') not in committed

        # The first DELETE commits just as the retry reads the owner's conversation.
        plane.docs.clear()
        plane.docs.update(original)

        def finish_first_delete(*args, **kwargs):
            plane.docs.clear()
            plane.docs.update(deepcopy(committed))
            return None

        monkeypatch.setattr(conversations.conversations_db, 'get_conversation_raw_snapshot', finish_first_delete)
        retry = client.delete(url, headers=headers)
        assert (retry.status_code, retry.headers.get('X-Omi-Delete-Outcome')) == (204, 'already_deleted')
        # A cached negative from before the first commit must not mask its receipt either.
        monkeypatch.setattr(conversation_tombstones, 'decide', lambda *args, **kwargs: True)
        assert client.delete(url, headers=headers).status_code == 204
        assert client.delete(url, headers={EXPECTED: EPOCH}).status_code == 412
        assert plane.docs == committed
        assert cascade.erased == ['c1']
        conversations.record_product_event.assert_called_once()


def test_conditional_retry_keeps_held_voice_repair_with_the_runner(plane, cascade, monkeypatch):
    _hold(plane)
    url = '/v1/conversations/c1?cascade=true'
    headers = {EXPECTED: EPOCH, 'X-Delete-Intent': 'person'}
    with TestClient(cascade.app) as client:
        with monkeypatch.context() as outage:
            outage.setattr(
                'utils.conversations.merge_conversations.hide_held_voice_samples',
                MagicMock(side_effect=RuntimeError('synthetic outage')),
            )
            assert client.delete(url, headers=headers).status_code == 503
        assert _tombstone(plane, 'c1')[conversation_tombstones.ERASES_VOICE_SAMPLES] is True
        assert _erasure(plane, 'c1') and not cascade.voices_hidden
        before = deepcopy(plane.docs)
        retry = client.delete(url, headers=headers)
        assert (retry.status_code, retry.headers.get('X-Omi-Delete-Outcome')) == (204, 'already_deleted')
        assert plane.docs == before

    assert _drain_erasures(plane, cascade, passes=1)[0] == ['held']
    assert cascade.voices_hidden == ['c1'] and not cascade.erased
    _hold(plane, active=False)
    _advance(plane, purge_jobs.HOLD_RECHECK_SECONDS + 1)
    assert _drain_erasures(plane, cascade, passes=1)[0] == ['erased']
    assert cascade.erased == ['c1']


def test_held_partial_delete_continues_after_release_with_the_confirmed_scope(plane, cascade, monkeypatch):
    _hold(plane)
    accept = conversation_tombstones.accept_deletion

    def release_after_accept(*args, **kwargs):
        accept(*args, **kwargs)
        monkeypatch.setattr(_Snapshot, 'update_time', _Snapshot.update_time + timedelta(seconds=2))
        _hold(plane, active=False)

    monkeypatch.setattr(conversation_tombstones, 'accept_deletion', release_after_accept)
    with TestClient(cascade.app) as client:
        response = client.delete('/v1/conversations/c1', headers={EXPECTED: EPOCH})
    assert (response.status_code, response.headers['X-Omi-Delete-Outcome']) == (204, 'tombstoned')
    assert cascade.erased == ['c1'] and not _erasure(plane, 'c1')
    assert _tombstone(plane, 'c1')['legal_hold_deferred'] is False
    conversations.action_items_db.delete_action_items_for_conversation.assert_not_called()


def test_precommit_handoff_to_acceptance_still_requires_the_original_revision(plane, cascade, monkeypatch):
    def unresolved(*args, **kwargs):
        assert kwargs['condition'].revision == _Snapshot.update_time
        monkeypatch.setattr(_Snapshot, 'update_time', _Snapshot.update_time + timedelta(microseconds=1))
        raise conversation_tombstones.SourcesUndecided

    monkeypatch.setattr(conversation_tombstones, 'record_deletion', unresolved)
    with TestClient(cascade.app) as client:
        response = client.delete('/v1/conversations/c1?cascade=true', headers={EXPECTED: EPOCH})
    assert (response.status_code, response.json()) == (412, {'detail': 'conversation_revision_changed'})
    assert not _tombstone(plane, 'c1') and not _erasure(plane, 'c1') and not _hidden(plane, 'c1')
    conversations.record_product_event.assert_not_called()
