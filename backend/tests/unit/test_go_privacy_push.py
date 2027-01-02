"""Exercise the Python writer boundaries with no network or service credentials."""

import io
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests
from google.api_core.datetime_helpers import DatetimeWithNanoseconds
from google.cloud import firestore
from google.oauth2 import id_token

from database import _client, account_deletion_grace, batch_go_privacy, batch_pipeline_privacy, users
from database import batch_pipeline_purge, speaker_auto_enroll
from utils.batch_pipeline import session_objects


@pytest.fixture
def destination(monkeypatch):
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'fixture-audience')
    monkeypatch.delenv('BATCH_GO_PRIVACY_PUSH_ENABLED', raising=False)


def test_push_enabled_by_default_and_kill_switch_skips_io(destination, monkeypatch):
    client = MagicMock()
    snapshot = client.collection.return_value.document.return_value.get
    snapshot.return_value.to_dict.return_value = {
        'go_revision': DatetimeWithNanoseconds.from_rfc3339('2026-12-04T13:00:00.123456Z'),
        'generation': 9,
        'memo_token': 'opaque-token',
        'go_user_refused': True,
    }
    send = MagicMock()
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    batch_go_privacy.push_owner_privacy(client, 'fixture')
    send.assert_called_once_with(
        ('https://fixture.invalid/internal/batch/privacy', 'fixture-audience'),
        {
            'uid': 'fixture',
            'revision': '2026-12-04T13:00:00.123456Z',
            'generation': 9,
            'memo_token': 'opaque-token',
            'state': 'refused',
            'deleting': False,
            'purge_staging': True,
        },
        read_timeout=5,
    )
    assert snapshot.call_count == 1
    monkeypatch.setenv('BATCH_GO_PRIVACY_PUSH_ENABLED', 'false')
    batch_go_privacy.push_owner_privacy(client, 'fixture')
    assert snapshot.call_count == send.call_count == 1


@pytest.mark.parametrize(('answer_seconds', 'delivered'), [(4, True), (6, False)])
def test_cloud_sync_switch_waits_for_a_slow_answer_but_never_longer(
    destination, monkeypatch, caplog, answer_seconds, delivered
):
    client = MagicMock()
    client.collection.return_value.document.return_value.get.return_value.to_dict.return_value = {
        'go_revision': DatetimeWithNanoseconds.from_rfc3339('2026-12-04T13:00:00Z'),
        'go_user_refused': True,
    }
    monkeypatch.setattr(users, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(users, 'account_authority_writer_enabled', lambda: True)
    monkeypatch.setattr(_client, 'run_transactional', lambda *args, **kwargs: (False, None))
    monkeypatch.setattr(id_token, 'fetch_id_token', lambda request, audience: 'fixture-token')
    waits = []

    def answer(self, request, *, timeout, **kwargs):
        waits.append(timeout)
        if answer_seconds > timeout[1]:
            raise requests.ReadTimeout('synthetic slow workerd')
        response = requests.Response()
        response.status_code, response.url, response.raw = 204, request.url, io.BytesIO()
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, 'send', answer)

    users.set_user_private_cloud_sync_enabled('fixture', False)

    assert waits == [(1, 5)]  # one attempt: at most 1 s to connect and 5 s for the answer
    assert ('Go batch privacy push failed (ReadTimeout)' not in caplog.text) is delivered


OFF = {'private_cloud_sync_enabled': False}
E2EE = {'data_protection_level': 'e2ee'}
MIGRATING = {'migration_status': {'status': 'running'}}
GRACE = {'wipe_status': 'pending_deletion'}
OLDER_SERVER = 'users, written by a server without go_sync_off'


@pytest.mark.parametrize(
    ('patches', 'state', 'purge_staging'),
    [
        # Cloud sync off alone lets workerd finish what it accepted and keep no audio of it.
        ([('users', OFF)], 'allowed', True),
        ([('users', OFF), ('users', {'private_cloud_sync_enabled': True})], 'allowed', False),
        ([('users', E2EE)], 'refused', True),
        ([('users', E2EE), ('users', OFF)], 'refused', True),
        ([('users', OFF), ('users', MIGRATING)], 'refused', True),
        ([('users', OFF), ('users', None)], 'refused', True),
        ([('account_deletions', GRACE)], 'refused', False),
        # A deletion that can still be cancelled must not end the work a restore resumes.
        ([('users', OFF), ('account_deletions', GRACE)], 'refused', False),
        # Two versions of this server run side by side during a deploy. The older one leaves the reason behind.
        ([('users', OFF), (OLDER_SERVER, E2EE)], 'refused', True),
        ([('users', OFF), (OLDER_SERVER, MIGRATING)], 'refused', True),
        ([('users', OFF), (OLDER_SERVER, None)], 'refused', True),
        ([('users', OFF), (OLDER_SERVER, E2EE), ('account_deletions', GRACE)], 'refused', True),
        ([(OLDER_SERVER, OFF)], 'refused', True),
    ],
)
def test_notice_tells_cloud_sync_off_from_a_refusal(destination, monkeypatch, patches, state, purge_staging):
    projection, account = {}, {}
    for writer, patch in patches:
        family = 'users' if writer == OLDER_SERVER else writer
        fields = batch_go_privacy.authority_fields(family, account if family == 'users' else {}, patch, True)
        if writer == OLDER_SERVER:
            del fields['go_sync_off']
        projection.update(fields)
        if family == 'users':
            account = None if patch is None else {**(account or {}), **patch}
    projection['go_revision'] = DatetimeWithNanoseconds.from_rfc3339('2026-12-05T02:00:00Z')
    client = MagicMock()
    rows = {'batch_pipeline_privacy': projection, 'users': account}

    def read(name):
        reference = MagicMock()
        reference.document.return_value.get.return_value = SimpleNamespace(
            exists=rows[name] is not None, to_dict=lambda: rows[name]
        )
        return reference

    client.collection.side_effect = read
    send = MagicMock()
    monkeypatch.setattr(batch_go_privacy, '_send', send)

    batch_go_privacy.push_owner_privacy(client, 'fixture')

    send.assert_called_once()
    body = send.call_args.args[1]
    assert body['state'] == state
    assert body['deleting'] is False
    assert body.get('purge_staging', False) is purge_staging


@pytest.mark.parametrize(
    ('reasons', 'sent'),
    [({}, None), ({'go_deletion_refused': True}, 'refused'), ({'purging': True}, 'refused')],
)
def test_unreadable_account_never_allows_and_never_delays_a_refusal(destination, monkeypatch, reasons, sent):
    projection = {'go_user_refused': True, 'go_sync_off': True, **reasons}
    projection['go_revision'] = DatetimeWithNanoseconds.from_rfc3339('2026-12-05T02:00:00Z')

    def read(name):
        reference = MagicMock()
        get = reference.document.return_value.get
        get.return_value = SimpleNamespace(exists=True, to_dict=lambda: projection)
        get.side_effect = TimeoutError if name == 'users' else None
        return reference

    client = MagicMock()
    client.collection.side_effect = read
    send = MagicMock()
    monkeypatch.setattr(batch_go_privacy, '_send', send)

    batch_go_privacy.push_owner_privacy(client, 'fixture')

    bodies = [call.args[1] for call in send.call_args_list]
    assert [(body['state'], 'purge_staging' in body) for body in bodies] == ([(sent, False)] if sent else [])


@pytest.mark.parametrize('change', ['level', 'migration-start', 'migration-finalize', 'cloud-sync'])
def test_protection_and_cloud_sync_push_after_commit(destination, monkeypatch, change):
    client = MagicMock()
    committed = False
    monkeypatch.setattr(users, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(users, 'account_authority_writer_enabled', lambda: True)
    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', MagicMock())

    def commit(*args, **kwargs):
        nonlocal committed
        committed = True
        return (False, None) if change == 'cloud-sync' else SimpleNamespace(purge_generation=9)

    def push(db, uid):
        assert committed and db is client and uid == 'fixture'

    send = MagicMock(side_effect=push)
    monkeypatch.setattr(_client, 'run_transactional', commit)
    monkeypatch.setattr(users, 'push_owner_privacy', send)
    monkeypatch.setattr(speaker_auto_enroll, 'push_owner_privacy', send)
    if change == 'level':
        users.set_data_protection_level('fixture', 'e2ee')
    elif change == 'migration-start':
        users.set_migration_status('fixture', 'e2ee')
    elif change == 'migration-finalize':
        users.finalize_migration('fixture', 'e2ee')
    else:
        users.set_user_private_cloud_sync_enabled('fixture', False)
    send.assert_called_once()


def test_close_is_true_only_when_workerd_says_nothing_waits(destination, monkeypatch):
    send = MagicMock()
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    assert batch_go_privacy.close_conversation('fixture', 'conv') is True
    send.assert_called_once_with(
        ('https://fixture.invalid/internal/batch/privacy/conversation-close', 'fixture-audience'),
        {'uid': 'fixture', 'conversation_id': 'conv'},
    )
    send.side_effect = batch_go_privacy.NoticeRejected(409)
    assert batch_go_privacy.close_conversation('fixture', 'conv') is False
    assert batch_go_privacy.close_conversation('fixture', 'x' * 257) is True  # Go holds nothing it would refuse.
    monkeypatch.setenv('BATCH_GO_PRIVACY_PUSH_ENABLED', 'false')
    assert batch_go_privacy.close_conversation('fixture', 'conv') is False
    assert send.call_count == 2


def test_only_a_workerd_reply_can_defer_the_purge_notice(destination, monkeypatch):
    send = MagicMock(
        side_effect=[requests.ConnectionError(), requests.ReadTimeout(), batch_go_privacy.NoticeRejected(503)]
    )
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    monkeypatch.setattr(batch_go_privacy, 'in_privacy_scope', lambda _: True)
    for _ in range(2):
        assert batch_go_privacy.push_conversation_deletion('fixture', 'conv') is False
    with pytest.raises(batch_go_privacy.NoticeRejected) as refused:
        batch_go_privacy.push_conversation_deletion('fixture', 'conv')
    assert refused.value.status_code == 503


def test_a_workerd_that_does_not_answer_holds_up_one_close_not_every_one(destination, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(batch_go_privacy, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(batch_go_privacy, '_close_silent_until', 0.0)
    send = MagicMock(side_effect=TimeoutError)
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    assert [batch_go_privacy.close_conversation('fixture', f'conv-{n}') for n in range(3)] == [False] * 3
    assert send.call_count == 1
    now[0] += batch_go_privacy.CLOSE_SILENT_SECONDS
    send.side_effect = None
    assert batch_go_privacy.close_conversation('fixture', 'conv') is True


def test_generation_pushes_after_the_transaction_returns(monkeypatch):
    client = MagicMock()
    reference = client.collection.return_value.document.return_value
    reference.get.return_value.to_dict.return_value = {'generation': 1}
    events = []

    def after_commit(body):
        def execute(transaction):
            result = body(transaction)
            events.append('commit')
            return result

        return execute

    monkeypatch.setattr(firestore, 'transactional', after_commit)
    monkeypatch.setattr(batch_pipeline_privacy, 'push_owner_privacy', lambda *args: events.append('push'))
    assert batch_pipeline_privacy.advance_privacy_generation(client, 'fixture', blocked=False) == 2
    batch_pipeline_privacy.finish_privacy_purge(client, 'fixture', 1)
    assert events == ['commit', 'push', 'commit', 'push']


def test_deletion_push_failure_cannot_fail_committed_intent(destination, monkeypatch, caplog):
    client = MagicMock()
    monkeypatch.setattr(users, 'account_deletion_firestore_client', lambda: client)
    intent = {'wipe_job_id': 'fixture-job', 'dispatch_claimed': True}
    commit = MagicMock(return_value=intent)
    monkeypatch.setattr(users, '_mark_user_deletion_wipe_intent_txn', commit)
    client.collection.return_value.document.return_value.get.return_value.to_dict.return_value = {
        'go_revision': DatetimeWithNanoseconds.from_rfc3339('2026-12-04T13:00:00Z'),
        'go_deleting': True,
    }

    def broken_send(target, body, *, read_timeout):
        commit.assert_called_once()
        assert body['deleting'] is True and body['state'] == 'refused'
        raise TimeoutError('synthetic notice failure')

    send = MagicMock(side_effect=broken_send)
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    assert users.mark_user_deletion_wipe_intent('fixture') == intent
    send.assert_called_once()
    assert 'Go batch privacy push failed (TimeoutError)' in caplog.text


def test_grace_and_restore_push_after_commit(monkeypatch):
    from datetime import datetime, timezone

    client = MagicMock()
    events = []
    monkeypatch.setattr(account_deletion_grace, 'account_deletion_firestore_client', lambda: client)
    monkeypatch.setattr(account_deletion_grace, 'push_owner_privacy', lambda *args: events.append('push'))

    def grace(*args):
        events.append('grace')
        return {'dispatch_claimed': True}

    def restore(*args, **kwargs):
        events.append('restore')
        return 'restored'

    monkeypatch.setattr(account_deletion_grace, '_mark_user_deletion_grace_intent_txn', grace)
    monkeypatch.setattr(account_deletion_grace, '_restore_user_deletion_txn', restore)
    account_deletion_grace.mark_user_deletion_grace_intent('fixture', datetime.now(timezone.utc))
    account_deletion_grace.restore_user_deletion('fixture')
    assert events == ['grace', 'push', 'restore', 'push']
    assert batch_go_privacy.deletion_fields(True, {'wipe_status': 'pending_deletion'}) == {
        'go_deletion_refused': True,
        'go_deleting': False,
    }


def test_gpu_session_artifacts_use_the_lifecycle_prefix():
    import hashlib

    bucket = 'synthetic'
    namespace = 'batch_pipeline_dev'
    uid = 'fixture'
    owner = hashlib.sha256(uid.encode()).hexdigest()
    key = 'a' * 64
    artifacts = SimpleNamespace(bucket_name=bucket, namespace=namespace)
    uri = f'gs://{bucket}/batch-pipeline/{namespace}/session-staging/owners/{owner}/{key}/audio#42'
    item = SimpleNamespace(owner_id=uid, segment_id=key, engine_epoch=1, audio_uri=uri)
    assert session_objects.is_session_item(artifacts, item)


def test_prod_privacy_uses_the_durable_custody_marker_with_the_writer_off(destination, monkeypatch):
    from types import SimpleNamespace

    from database import _client, batch_account_authority

    monkeypatch.setattr(batch_account_authority, 'account_authority_writer_enabled', lambda: False)
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setenv('GO_BATCH_SESSION_UID_ALLOWLIST', 'cohort-owner')
    client = MagicMock()
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: client)
    send = MagicMock()
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    snapshot = client.collection.return_value.document.return_value.get.return_value
    snapshot.to_dict.return_value = {}
    assert batch_go_privacy.in_privacy_scope('cohort-owner')
    assert not batch_go_privacy.in_privacy_scope('ordinary-python')
    batch_go_privacy.push_owner_privacy(client, 'ordinary-python')
    send.assert_not_called()

    snapshot.to_dict.return_value = {
        batch_go_privacy.GO_BATCH_CUSTODY: True,
        'go_revision': SimpleNamespace(rfc3339=lambda: '2026-12-09T00:00:00Z'),
        'go_user_refused': True,
    }
    assert batch_go_privacy.in_privacy_scope('prior-owner')
    batch_go_privacy.push_owner_privacy(client, 'prior-owner')
    assert send.call_args.args[1]['state'] == 'refused'
    assert send.call_args.args[1]['purge_staging'] is True
    assert batch_go_privacy.push_conversation_deletion('prior-owner', 'go-conversation')
    assert send.call_args.args[1] == {'uid': 'prior-owner', 'conversation_id': 'go-conversation'}


@pytest.mark.parametrize(
    'failure', ['disabled', 'audience', 'send', 'revision', 'not_deleting', 409, 404, 503, 403, 'timeout', None]
)
def test_wipe_completion_requires_deletion_ack_and_empty_sessions(destination, monkeypatch, failure):
    client = MagicMock()
    row = {'go_deleting': failure != 'not_deleting'}
    if failure != 'revision':
        row['go_revision'] = DatetimeWithNanoseconds.from_rfc3339('2026-12-05T02:00:00Z')
    client.collection.return_value.document.return_value.get.return_value.to_dict.return_value = row
    if failure == 'disabled':
        monkeypatch.setenv('BATCH_GO_PRIVACY_PUSH_ENABLED', 'false')
    if failure == 'audience':
        monkeypatch.delenv('GO_BATCH_WORKERD_AUDIENCE')
    probe_error = batch_go_privacy.NoticeRejected(failure) if isinstance(failure, int) else None
    if failure == 'timeout':
        probe_error = TimeoutError()
    send = MagicMock(side_effect=[TimeoutError if failure == 'send' else None, probe_error])
    complete, failed = MagicMock(return_value=True), MagicMock()
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    monkeypatch.setattr(users, 'account_deletion_firestore_client', lambda: client)
    monkeypatch.setattr(users, 'account_deletion_document', MagicMock())
    monkeypatch.setattr(users, '_mark_user_deletion_wipe_completed_txn', complete)
    monkeypatch.setattr(users, 'mark_user_deletion_wipe_failed', failed)

    accepted = failure is None
    assert users.mark_user_deletion_wipe_completed('fixture') is accepted
    if failure in (None, 404, 409, 503, 403, 'timeout'):
        assert send.call_args_list[0].args[1]['deleting'] is True
        send.assert_called_with(
            ('https://fixture.invalid/internal/batch/privacy/account-erased', 'fixture-audience'), {'uid': 'fixture'}
        )
    if not accepted:
        complete.assert_not_called()
        failed.assert_called_once_with('fixture')
    else:
        complete.assert_called_once()
        failed.assert_not_called()


def test_unconfigured_worker_needs_no_deletion_ack(monkeypatch):
    monkeypatch.delenv('GO_BATCH_WORKERD_URL', raising=False)
    monkeypatch.delenv('GO_BATCH_WORKERD_AUDIENCE', raising=False)
    client = MagicMock()
    batch_go_privacy.push_owner_privacy(client, 'fixture', require_deleting_ack=True)
    client.collection.assert_not_called()
    assert batch_go_privacy.account_session_erased('fixture') is None


@pytest.mark.parametrize(('status', 'expected'), [(204, True), (409, False)])
def test_account_session_erased(destination, monkeypatch, status, expected):
    monkeypatch.setattr(id_token, 'fetch_id_token', lambda *_: 'token')
    response = requests.Response()
    response.status_code = status
    response.raw = io.BytesIO()
    monkeypatch.setattr(requests.Session, 'post', lambda *_a, **_kw: response)
    assert batch_go_privacy.account_session_erased('fixture') is expected
    monkeypatch.setenv('BATCH_GO_PRIVACY_PUSH_ENABLED', 'false')
    assert batch_go_privacy.account_session_erased('fixture') is None


def test_account_session_erased_fails_closed_on_404(destination, monkeypatch):
    monkeypatch.setattr(id_token, 'fetch_id_token', lambda *_: 'token')
    response = requests.Response()
    response.status_code = 404
    response.raw = io.BytesIO()
    monkeypatch.setattr(requests.Session, 'post', lambda *_a, **_kw: response)
    with pytest.raises(batch_go_privacy.NoticeRejected) as refused:
        batch_go_privacy.account_session_erased('fixture')
    assert refused.value.status_code == 404


def test_out_of_cohort_non_go_account_completes_wipe_without_projection(destination, monkeypatch):
    client = MagicMock()
    client.collection.return_value.document.return_value.get.return_value.to_dict.return_value = {}
    monkeypatch.setattr(batch_go_privacy, 'production_session_cohort', lambda: True)
    monkeypatch.setattr(batch_go_privacy, 'step0_session_cohort_contains', lambda _uid: False)
    send = MagicMock()
    complete, failed = MagicMock(return_value=True), MagicMock()
    monkeypatch.setattr(batch_go_privacy, '_send', send)
    monkeypatch.setattr(users, 'account_deletion_firestore_client', lambda: client)
    monkeypatch.setattr(users, 'account_deletion_document', MagicMock())
    monkeypatch.setattr(users, '_mark_user_deletion_wipe_completed_txn', complete)
    monkeypatch.setattr(users, 'mark_user_deletion_wipe_failed', failed)

    assert users.mark_user_deletion_wipe_completed('non-go-uid') is True
    send.assert_not_called()
    complete.assert_called_once()
    failed.assert_not_called()


def test_account_session_erased_require_configured_raises_when_disabled(destination, monkeypatch):
    monkeypatch.setenv('BATCH_GO_PRIVACY_PUSH_ENABLED', 'false')
    with pytest.raises(RuntimeError, match='disabled'):
        batch_go_privacy.account_session_erased('fixture', require_configured=True)
