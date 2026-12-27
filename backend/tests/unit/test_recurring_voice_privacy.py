"""Consent commits before physical cleanup, and scheduled retries resume safely."""

from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.api_core.exceptions import DeadlineExceeded, InternalServerError
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.types import firestore as firestore_pb

from database import (
    conversations,
    legal_holds,
    recurring_voice_privacy as scrub,
    recurring_voices,
    rpc_deadline,
    speaker_auto_enroll,
    voice_profiles,
)
from tests.support.dream_firestore import DreamFirestore
from utils.other.account_gate_app import register_account_gate_handlers
from utils.other.timeout import TimeoutMiddleware

UID = 'synthetic-owner'
OWNER = ('users', UID)
TRACE_ID = '1234567890abcdef1234567890abcdef'
CONVERSATIONS = ('a', 'b', 'c', 'd')


def conversation_path(cid):
    return (*OWNER, 'conversations', cid)


@pytest.fixture
def clock(monkeypatch):
    state = SimpleNamespace(now=100.0)
    monkeypatch.setattr(rpc_deadline, 'now', lambda: state.now)
    return state


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(speaker_auto_enroll, 'account_authority_writer_enabled', lambda: False)
    monkeypatch.delenv('PRIVACY_SCRUB_BUDGET_SECONDS', raising=False)
    fake = DreamFirestore()
    fake.rows[OWNER] = {'private_cloud_sync_enabled': True, recurring_voices.INDEX: {'revoked-id': 'token'}}
    for cid in CONVERSATIONS:
        fake.rows[conversation_path(cid)] = {
            'transcript_segments': [{'recurring_voice_id': 'revoked-id', 'text': 'synthetic words'}],
        }
    return fake


def toggle(store, value=False):
    speaker_auto_enroll.update_privacy(
        UID,
        {'private_cloud_sync_enabled': value},
        firestore_client=store,
        request_deadline=rpc_deadline.now() + 20,
        trace_id=TRACE_ID,
    )


def read_segments(store, cid):
    row = store.rows[conversation_path(cid)]
    return conversations.decode_transcript_segments_blob(
        UID,
        row['transcript_segments'],
        bool(row.get('transcript_segments_compressed')),
        require_decryption=True,
    )


def test_privacy_scrub_defers_after_commit_and_readers_hide_revoked_links(store, caplog):
    caplog.set_level('INFO', logger=scrub.__name__)
    toggle(store)
    assert store.rows[OWNER]['private_cloud_sync_enabled'] is False
    assert store.rows[OWNER][scrub.SCRUB_FIELD]['cursor'] is None
    assert not any(len(path) == 4 and path[2] == 'conversations' for path in store.reads)
    assert read_segments(store, 'a')[0]['recurring_voice_id'] == 'revoked-id'
    for reenabled in (False, True):
        if reenabled:
            toggle(store, value=True)
        response_segments = read_segments(store, 'a')
        scrub.filter_segments(UID, response_segments, firestore_client=store)
        assert response_segments == [{'text': 'synthetic words'}]
    lines = [record.getMessage() for record in caplog.records if record.name == scrub.__name__]
    assert [line.split(' phase=')[1].split()[0] for line in lines[:3]] == ['start', 'committed', 'scrub_exhausted']
    assert lines[2].endswith('reason=deferred')
    for line in lines:
        assert f'trace_id={TRACE_ID}' in line
        assert 'elapsed_ms=' in line and 'pages=0 documents=0' in line
        assert all(value not in line for value in (UID, 'revoked-id', 'synthetic words'))


@pytest.mark.parametrize('legacy_index', [False, True])
def test_privacy_scrub_skips_empty_index(store, legacy_index, monkeypatch, caplog):
    caplog.set_level('INFO', logger=scrub.__name__)
    del store.rows[OWNER][recurring_voices.INDEX]
    if legacy_index:
        store.rows[OWNER][recurring_voices.INDEX] = {}
    never_scrub = Mock(side_effect=AssertionError('empty index started a sweep'))
    monkeypatch.setattr(scrub, 'scrub_transcripts', never_scrub)
    toggle(store)
    never_scrub.assert_not_called()
    assert scrub.SCRUB_FIELD not in store.rows[OWNER]
    assert (recurring_voices.INDEX in store.rows[OWNER]) == legacy_index
    assert 'phase=scrub_done' in caplog.text and 'reason=skipped' in caplog.text


@pytest.mark.parametrize('opt_out_first', [True, False])
def test_legacy_revocation_without_marker_is_scrubbed_once(store, opt_out_first):
    # Pre-marker revoke_person left this owner shape with links still on disk.
    owner = store.rows[OWNER]
    owner[recurring_voices.INDEX] = {}
    if opt_out_first:
        toggle(store)
        assert scrub.SCRUB_FIELD not in owner
    else:
        assert scrub.resume_pending_scrubs(firestore_client=store)['visited'] == 0
        assert owner[recurring_voices.REVOKED_LINKS] is True
        toggle(store)
    assert read_segments(store, 'a')[0]['recurring_voice_id'] == 'revoked-id'
    assert scrub.resume_pending_scrubs(firestore_client=store) == {'visited': 1, 'completed': 1}
    assert all(read_segments(store, cid) == [{'text': 'synthetic words'}] for cid in CONVERSATIONS)
    toggle(store)
    assert scrub.resume_pending_scrubs(firestore_client=store)['visited'] == 0


def test_legacy_retirement_pages_past_fenced_owners(store, monkeypatch):
    monkeypatch.setattr(scrub, 'OWNER_PAGE_SIZE', 1)
    fenced = ('users', 'fenced')
    store.rows[fenced] = {recurring_voices.INDEX: {}}
    store.rows[('account_deletions', 'fenced')] = {'wipe_status': 'pending_deletion'}
    store.rows[OWNER][recurring_voices.INDEX] = {}
    toggle(store)
    assert scrub.resume_pending_scrubs(firestore_client=store)['completed'] == 1
    assert store.rows[fenced] == {recurring_voices.INDEX: {}}
    assert 'recurring_voice_id' not in read_segments(store, 'a')[0]


def test_legacy_retirement_preserves_new_enrollment(store):
    before = store.rows[OWNER].copy()
    scrub._retire_legacy_index(store, store.collection('users').document(UID))
    assert store.rows[OWNER] == before


def test_privacy_scrub_still_runs_after_last_profile_was_revoked(store):
    # Revoking the last profile leaves an empty index while transcripts keep recurring_voice_id links.
    user = store.collection('users').document(UID)
    recurring_voices.write_profiles(store.transaction(), user, store.rows[OWNER], {})
    assert store.rows[OWNER][recurring_voices.INDEX] is None
    toggle(store)
    assert scrub.resume_pending_scrubs(firestore_client=store) == {'visited': 1, 'completed': 1}
    assert all('recurring_voice_id' not in segment for segment in read_segments(store, 'a'))
    toggle(store)
    assert scrub.SCRUB_FIELD not in store.rows[OWNER]


def test_privacy_scrub_resumes_after_budget_and_replayed_toggle(store, clock, monkeypatch, caplog):
    caplog.set_level('INFO', logger=scrub.__name__)
    monkeypatch.setenv('PRIVACY_SCRUB_BUDGET_SECONDS', '5')
    monkeypatch.setattr(scrub, 'SCRUB_PAGE_SIZE', 2)
    toggle(store)
    scrub_document = scrub._scrub_document

    def expire_at_second_document(client, user, reference, expected_job):
        if reference.id == 'b':
            clock.now += 5.1
            assert rpc_deadline.remaining() < 0
            raise rpc_deadline.RpcDeadlineExceeded()
        return scrub_document(client, user, reference, expected_job)

    monkeypatch.setattr(scrub, '_scrub_document', expire_at_second_document)
    assert scrub.resume_pending_scrubs(firestore_client=store) == {'visited': 1, 'completed': 0}
    pending = store.rows[OWNER][scrub.SCRUB_FIELD].copy()
    assert pending['cursor'] == 'a'
    toggle(store)
    assert store.rows[OWNER][scrub.SCRUB_FIELD] == pending

    # The cursor is an identity, so a delete of the last processed row cannot
    # derail start_after on the next tick.
    del store.rows[conversation_path('a')]
    monkeypatch.setattr(scrub, '_scrub_document', scrub_document)
    assert scrub.resume_pending_scrubs(firestore_client=store) == {'visited': 1, 'completed': 0}
    assert store.rows[OWNER][scrub.SCRUB_FIELD]['cursor'] == 'c'
    assert scrub.resume_pending_scrubs(firestore_client=store) == {'visited': 1, 'completed': 1}
    assert scrub.resume_pending_scrubs(firestore_client=store) == {'visited': 0, 'completed': 0}
    assert scrub.SCRUB_FIELD not in store.rows[OWNER]
    assert all(read_segments(store, cid) == [{'text': 'synthetic words'}] for cid in ('b', 'c', 'd'))
    writes = Counter(path for tx in store.transactions for path, _ in tx.updates if len(path) == 4)
    assert writes == {conversation_path(cid): 1 for cid in CONVERSATIONS}
    assert 'phase=scrub_exhausted elapsed_ms=5100 pages=1 documents=2' in caplog.text
    assert 'phase=scrub_done elapsed_ms=0 pages=1 documents=1' in caplog.text


def test_privacy_scrub_paginates_past_fenced_owners(store, monkeypatch):
    monkeypatch.setattr(scrub, 'OWNER_PAGE_SIZE', 2)
    toggle(store)
    pending = store.rows[OWNER][scrub.SCRUB_FIELD].copy()
    for uid in ('fenced-a', 'fenced-b'):
        store.rows[('users', uid)] = {scrub.SCRUB_FIELD: pending.copy()}
        store.rows[('users', uid, 'conversations', 'a')] = {
            'transcript_segments': [{'recurring_voice_id': 'revoked-id'}],
        }
        store.rows[('account_deletions', uid)] = {'wipe_status': 'pending_deletion'}

    assert scrub.resume_pending_scrubs(firestore_client=store) == {'visited': 3, 'completed': 1}
    assert scrub.SCRUB_FIELD not in store.rows[OWNER]
    for uid in ('fenced-a', 'fenced-b'):
        assert store.rows[('users', uid)][scrub.SCRUB_FIELD] == pending
        assert store.rows[('users', uid, 'conversations', 'a')]['transcript_segments'] == [
            {'recurring_voice_id': 'revoked-id'}
        ]


def test_voice_profile_settings_retry_preserves_scrub_after_commit(store, monkeypatch):
    scrub_document = scrub._scrub_document

    def fail_second_document(client, user, reference, expected_job):
        if reference.id == 'b':
            raise DeadlineExceeded('cleanup interrupted after consent commit')
        return scrub_document(client, user, reference, expected_job)

    monkeypatch.setattr(scrub, '_scrub_document', fail_second_document)
    settings = {'save_other_voice_profiles': False}
    with pytest.raises(DeadlineExceeded):
        voice_profiles.set_voice_profile_settings(UID, settings, firestore_client=store)

    assert store.rows[OWNER]['save_other_voice_profiles'] is False
    assert not store.rows[OWNER].get(recurring_voices.INDEX)
    assert scrub.SCRUB_FIELD in store.rows[OWNER]
    assert read_segments(store, 'b')[0]['recurring_voice_id'] == 'revoked-id'

    monkeypatch.setattr(scrub, '_scrub_document', scrub_document)
    voice_profiles.set_voice_profile_settings(UID, settings, firestore_client=store)
    assert scrub.SCRUB_FIELD not in store.rows[OWNER]
    assert all(read_segments(store, cid) == [{'text': 'synthetic words'}] for cid in CONVERSATIONS)
    writes = Counter(path for tx in store.transactions for path, _ in tx.updates if len(path) == 4)
    assert writes == {conversation_path(cid): 1 for cid in CONVERSATIONS}


def test_privacy_scrub_rollback_switch_runs_inline(store, monkeypatch):
    monkeypatch.setenv('PRIVACY_SCRUB_BUDGET_SECONDS', '0')
    toggle(store)
    assert scrub.SCRUB_FIELD not in store.rows[OWNER]
    assert all(read_segments(store, cid) == [{'text': 'synthetic words'}] for cid in CONVERSATIONS)


def test_privacy_scrub_superseded_cursor_cannot_advance_new_revocations(store):
    toggle(store)
    previous = store.rows[OWNER][scrub.SCRUB_FIELD].copy()
    toggle(store, value=True)
    store.rows[OWNER][recurring_voices.INDEX] = {'second-revocation': 'token'}
    toggle(store)
    pending = store.rows[OWNER][scrub.SCRUB_FIELD].copy()
    assert pending['version'] > previous['version'] and pending['cursor'] is None

    assert scrub._resume(store, store.collection('users').document(UID), previous, rpc_deadline.now() + 10) is False
    assert store.rows[OWNER][scrub.SCRUB_FIELD] == pending
    assert read_segments(store, 'a')[0]['recurring_voice_id'] == 'revoked-id'
    assert scrub.resume_pending_scrubs(firestore_client=store) == {'visited': 1, 'completed': 1}


def privacy_http_client(monkeypatch, store):
    from routers import users as users_router

    monkeypatch.setattr(speaker_auto_enroll._client, 'get_data_plane_firestore_client', lambda: store)
    app = FastAPI()
    app.include_router(users_router.router)
    app.add_middleware(TimeoutMiddleware, methods_timeout={'POST': 600})
    register_account_gate_handlers(app)
    app.dependency_overrides[users_router.auth.get_current_user_uid] = lambda: UID
    return TestClient(app)


def test_private_cloud_sync_returns_200_before_scrub(store, monkeypatch):
    client = privacy_http_client(monkeypatch, store)
    response = client.post('/v1/users/private-cloud-sync', params={'value': 'false'})
    assert response.status_code == 200
    assert response.json() == {'status': 'ok', 'message': None}
    assert store.rows[OWNER]['private_cloud_sync_enabled'] is False
    assert store.rows[OWNER][scrub.SCRUB_FIELD]['cursor'] is None
    assert read_segments(store, 'a')[0]['recurring_voice_id'] == 'revoked-id'


GATE = (legal_holds.LEGAL_HOLD_DELETION_GATES_COLLECTION, UID)


@pytest.fixture
def switch(store, monkeypatch, clock):
    """Press the switch while an erase holds the account; ``waited`` sums the seconds the request slept."""
    state = SimpleNamespace(waited=0.0, on_sleep=lambda: None)

    def sleep(seconds):
        state.waited += seconds
        clock.now += seconds
        state.on_sleep()

    monkeypatch.setattr(legal_holds, '_gate_wait_sleep', sleep)
    client = privacy_http_client(monkeypatch, store)
    monkeypatch.setattr('utils.other.timeout.time', SimpleNamespace(monotonic=lambda: clock.now, time=lambda: 0.0))
    state.press = lambda value='false': client.post('/v1/users/private-cloud-sync', params={'value': value})
    state.hold = lambda kind='explicit_memory_deletion': store.rows.__setitem__(
        GATE,
        {
            'schema_version': legal_holds.LEGAL_HOLD_DELETION_GATE_SCHEMA_VERSION,
            'uid': UID,
            'kind': kind,
            'state': 'running',
            'token': 'erase',
            'started_at': datetime.now(timezone.utc),
        },
    )
    return state


@pytest.mark.parametrize('value', ['false', 'true'])
def test_cloud_switch_waits_for_a_short_erase_and_is_saved(store, switch, value):
    store.rows[OWNER]['private_cloud_sync_enabled'] = value == 'false'
    switch.hold('audio_conversation_deletion')
    # One step per sleep: the next short erase takes the account between the release and the retry.
    steps = [(4, lambda: store.rows.pop(GATE)), (4, switch.hold), (8, lambda: store.rows.pop(GATE))]

    def on_sleep():
        if steps and switch.waited >= steps[0][0]:
            steps.pop(0)[1]()

    switch.on_sleep = on_sleep
    assert switch.press(value).status_code == 200
    assert store.rows[OWNER]['private_cloud_sync_enabled'] is (value == 'true')
    assert 8 <= switch.waited < 9


@pytest.mark.parametrize('older, newer', [('false', 'true'), ('true', 'false')])
def test_a_waiting_cloud_switch_does_not_undo_a_later_one(store, switch, older, newer):
    switch.hold()
    later = []

    def on_sleep():
        switch.on_sleep = lambda: None
        store.rows.pop(GATE)
        later.append(switch.press(newer).status_code)
        switch.hold()
        switch.on_sleep = lambda: store.rows.pop(GATE, None)

    switch.on_sleep = on_sleep
    response = switch.press(older)
    assert (response.status_code, later) == (409, [200])
    assert response.json()['detail'] == {'code': 'privacy_choice_superseded'}
    assert store.rows[OWNER]['private_cloud_sync_enabled'] is (newer == 'true')


def test_cloud_switch_answers_in_time_when_the_erase_goes_on(store, switch):
    switch.hold()
    response = switch.press()
    assert response.status_code == 503
    assert store.rows[OWNER]['private_cloud_sync_enabled'] is True
    assert switch.waited == pytest.approx(15)


@pytest.mark.parametrize('blocker', ['account wipe', 'deleted account', 'unreadable gate', 'unreadable account'])
def test_cloud_switch_stops_waiting_for_an_account_deletion_or_an_unreadable_record(
    store, switch, monkeypatch, blocker
):
    marker = f'account_deletions/{UID}'
    document = legal_holds._document

    def refuse_marker(client, path):
        if path == marker:
            raise InternalServerError('synthetic read failure')
        return document(client, path)

    def block():
        if blocker == 'account wipe':
            switch.hold('account_deletion')
        elif blocker == 'deleted account':
            store.rows[('account_deletions', UID)] = {'wipe_status': 'pending'}
        elif blocker == 'unreadable gate':
            store.rows[GATE] = {'uid': UID, 'state': 'running'}
        else:
            monkeypatch.setattr(legal_holds, '_document', refuse_marker)

    switch.hold()
    switch.on_sleep = lambda: block() if switch.waited >= 2 else None
    assert switch.press().status_code == 503
    assert store.rows[OWNER]['private_cloud_sync_enabled'] is True
    assert switch.waited < 3


@pytest.mark.parametrize('blocker', ['account wipe', 'deleted account'])
def test_cloud_switch_is_refused_at_once_for_an_account_deletion(store, switch, blocker):
    if blocker == 'account wipe':
        switch.hold('account_deletion')
    else:
        store.rows[('account_deletions', UID)] = {'wipe_status': 'pending'}
    assert switch.press().status_code == 503
    assert store.rows[OWNER]['private_cloud_sync_enabled'] is True
    assert switch.waited == 0


@pytest.mark.parametrize('expiry', ['before_begin', 'begin', 'before_commit', 'commit'])
def test_privacy_write_deadline_returns_typed_503(expiry, monkeypatch, clock, caplog):
    caplog.set_level('INFO', logger=scrub.__name__)
    monkeypatch.setattr(speaker_auto_enroll, 'account_authority_writer_enabled', lambda: False)
    sdk = firestore.Client(project='synthetic-deadline-project', credentials=AnonymousCredentials())

    def read(request, **_kwargs):
        name = request['documents'][0]
        if expiry == 'before_commit' and name.endswith(f'/users/{UID}'):
            clock.now += 21
        return iter([firestore_pb.BatchGetDocumentsResponse(missing=name)])

    calls = {
        'begin_transaction': Mock(return_value=firestore_pb.BeginTransactionResponse(transaction=b'txn')),
        'batch_get_documents': Mock(side_effect=read),
        'commit': Mock(side_effect=DeadlineExceeded('synthetic provider timeout')),
        'rollback': Mock(),
    }
    if expiry == 'begin':
        calls['begin_transaction'].side_effect = DeadlineExceeded('synthetic begin timeout')
    sdk._firestore_api_internal = SimpleNamespace(**calls)
    client = privacy_http_client(monkeypatch, sdk)

    if expiry == 'before_begin':

        def resolve_after_deadline():
            clock.now += 21
            return sdk

        monkeypatch.setattr(speaker_auto_enroll._client, 'get_data_plane_firestore_client', resolve_after_deadline)
    # The handler and middleware share the same monotonic clock.
    monkeypatch.setattr('utils.other.timeout.time', SimpleNamespace(monotonic=lambda: clock.now, time=lambda: 0.0))
    result = client.post(
        '/v1/users/private-cloud-sync',
        params={'value': 'false'},
        headers={'X-Cloud-Trace-Context': f'{TRACE_ID}/42;o=1'},
    )
    assert result.status_code == 503
    assert result.json() == {'detail': {'code': 'privacy_write_unavailable', 'retryable': True}}
    assert result.headers['Retry-After'] == '1'
    if expiry == 'before_begin':
        calls['begin_transaction'].assert_not_called()
    else:
        assert calls['begin_transaction'].call_args.kwargs['timeout'] == 20
    assert all(call.kwargs['retry'] is None for call in calls['batch_get_documents'].call_args_list)
    if expiry == 'commit':
        calls['commit'].assert_called_once()
        assert calls['commit'].call_args.kwargs['timeout'] == 20
    else:
        calls['commit'].assert_not_called()
    if expiry == 'before_commit':
        assert calls['rollback'].call_args.kwargs['timeout'] == rpc_deadline.ROLLBACK_GRACE_SECONDS
    assert 'phase=start' in caplog.text and f'trace_id={TRACE_ID}' in caplog.text
    assert 'phase=committed' not in caplog.text and 'phase=scrub_done' not in caplog.text


def test_cloud_opt_out_clock_restarts_on_last_disable(store, monkeypatch):
    from datetime import timedelta
    from utils.sync import retained_sources as retained

    http = privacy_http_client(monkeypatch, store)
    recheck = Mock()
    monkeypatch.setattr(retained, 'recheck_owner', recheck)
    client = Mock()
    snap = client.collection.return_value.document.return_value.get.return_value
    monkeypatch.setattr(retained.cap_hold, 'get_firestore_client', lambda: client)
    first = datetime(2026, 12, 25, tzinfo=timezone.utc)
    for value, moment in ((False, first), (True, first + timedelta(hours=22)), (False, first + timedelta(hours=23))):
        response = http.post('/v1/users/private-cloud-sync', params={'value': str(value).lower()})
        assert response.status_code == 200
        recheck.assert_not_called()
        owner = store.rows[OWNER]
        if value:
            assert owner['private_cloud_sync_disabled_at'] is None
            assert owner['private_cloud_sync_disabled_version'] is None
        else:
            assert owner['private_cloud_sync_disabled_at'] == firestore.SERVER_TIMESTAMP
            assert owner['private_cloud_sync_disabled_version'] == owner[retained.SPEAKER_PRIVACY_VERSION]
            # Resolve the commit transform at the synthetic server time.
            owner['private_cloud_sync_disabled_at'] = moment
        snap.to_dict.return_value = dict(owner)
        snap.read_time = moment
        assert not retained._off_for_day(UID)
    snap.read_time = first + timedelta(hours=47) - timedelta(microseconds=1)
    assert not retained._off_for_day(UID)
    snap.read_time += timedelta(microseconds=1)
    assert retained._off_for_day(UID)
    speaker_auto_enroll.update_privacy(UID, {'save_other_voice_profiles': False}, firestore_client=store)
    snap.to_dict.return_value = dict(store.rows[OWNER])
    assert retained._off_for_day(UID)
    snap.read_time = first
    assert not retained._off_for_day(UID)
    snap.read_time = first + timedelta(hours=48)
    snap.to_dict.return_value[retained.SPEAKER_PRIVACY_VERSION] += 1
    assert not retained._off_for_day(UID)
