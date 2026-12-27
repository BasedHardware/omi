"""Internal support API (``support_api.py``): caller auth, audit-first, consent and approval gates."""

from __future__ import annotations

import json
import zlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

import support_api
from database import conversation_tombstones
from database import conversations as conversations_db
from database import support_actions
from routers import support_ops
from utils.conversations import pre_pairing_quarantine as policy
from utils import encryption
from utils import support_api_auth
from utils.batch_pipeline.owner_cancel import CancelResult, Outcome
from utils.support import account, dsar_export, early_recordings, held_uploads, holds, transcription_credit

AUDIENCE = 'https://omi-support-api.example.run.app'
CALLER = 'support-operator@based-hardware.iam.gserviceaccount.com'
UID = 'uid-support-target'
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
OPERATOR_HEADERS = {
    'X-Support-Ticket': '215476871538429',
    'X-Support-Actor': 'Support%20Person%20(telegram%3A42)',
    'X-Support-Reason': 'customer reports a missing transcript',
}


class _AuditDocument:
    def __init__(self, store, path):
        self.store, self.path = store, path

    def set(self, payload, merge=False):
        if self.store.fail:
            raise RuntimeError('audit write refused')
        current = dict(self.store.docs.get(self.path, {})) if merge else {}
        self.store.docs[self.path] = {**current, **payload}


class _AuditCollection:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def document(self, document_id):
        return _AuditDocument(self.store, f'{self.name}/{document_id}')


class _AuditStore:
    def __init__(self):
        self.docs: dict[str, dict] = {}
        self.fail = False

    def collection(self, name):
        assert name == support_actions.SUPPORT_ACTIONS_COLLECTION
        return _AuditCollection(self, name)

    def records(self):
        return list(self.docs.values())


def _claims(token: str, audience: str) -> dict:
    """Stand-in for Google's verifier: tokens are 'aud|email|verified'."""
    token_audience, email, verified = token.split('|')
    if token_audience != audience:
        raise ValueError('Token has wrong audience')
    return {
        'aud': token_audience,
        'iss': 'https://accounts.google.com',
        'email': email,
        'email_verified': verified == '1',
    }


def _bearer(email: str = CALLER, audience: str = AUDIENCE, verified: bool = True) -> dict[str, str]:
    return {'Authorization': f'Bearer {audience}|{email}|{"1" if verified else "0"}'}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(conversation_tombstones, "is_deleted", lambda uid, cid: False)

    monkeypatch.setenv(support_api_auth.AUDIENCE_ENV, AUDIENCE)
    monkeypatch.delenv(support_api_auth.ALLOWED_CALLERS_ENV, raising=False)
    verifier = Mock(side_effect=_claims)
    monkeypatch.setattr(support_api_auth, '_verify_id_token', verifier)
    audit = _AuditStore()
    monkeypatch.setattr(support_ops, '_audit_firestore_client', lambda: audit)
    monkeypatch.setattr(support_ops, '_now', lambda: NOW)
    client = TestClient(support_api.create_app())
    return SimpleNamespace(client=client, audit=audit, verifier=verifier)


def _get(api, path, *, headers=None, **params):
    return api.client.get(path, headers={**_bearer(), **OPERATOR_HEADERS, **(headers or {})}, params=params)


def _post(api, path, body, *, headers=None):
    return api.client.post(path, headers={**_bearer(), **OPERATOR_HEADERS, **(headers or {})}, json=body)


# --- service shape -----------------------------------------------------------------


def test_health_needs_no_auth_and_reports_release(api, monkeypatch):
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'abc123')
    response = api.client.get('/v1/support/health')
    assert response.status_code == 200
    assert response.json() == {'status': 'ok', 'service': 'omi-support-api', 'release_sha': 'abc123'}
    assert api.audit.records() == []


def test_operator_routes_are_not_on_the_public_backend_route_table():
    # Source check: importing the public app's route table pulls in every router.
    backend = Path(__file__).resolve().parents[2]
    for entrypoint in ('main.py', 'app_roles.py', 'backend_server.py'):
        assert 'support_ops' not in (backend / entrypoint).read_text(encoding='utf-8'), entrypoint


def test_support_api_publishes_no_openapi_or_docs(api):
    assert api.client.get('/openapi.json').status_code == 404
    assert api.client.get('/docs').status_code == 404


# --- fail-closed caller authentication --------------------------------------------


def test_missing_token_is_refused_before_any_audit_or_read(api, monkeypatch):
    summary = Mock()
    monkeypatch.setattr(account, 'summary', summary)
    response = api.client.get(f'/v1/support/account/{UID}', headers=OPERATOR_HEADERS)
    assert response.status_code == 401
    summary.assert_not_called()
    assert api.audit.records() == []


def test_wrong_audience_is_refused(api, monkeypatch):
    summary = Mock()
    monkeypatch.setattr(account, 'summary', summary)
    response = _get(api, f'/v1/support/account/{UID}', headers=_bearer(audience='https://api.omi.me'))
    assert response.status_code == 401
    summary.assert_not_called()
    assert api.audit.records() == []


def test_verifier_audience_is_the_configured_audience(api, monkeypatch):
    monkeypatch.setattr(account, 'summary', lambda args, ctx, record: {'uid': args.uid, 'exists': False})
    assert _get(api, f'/v1/support/account/{UID}').status_code == 200
    assert api.verifier.call_args.args[1] == AUDIENCE


def test_claims_with_a_different_audience_are_refused_even_if_the_verifier_passes(api, monkeypatch):
    monkeypatch.setattr(
        support_api_auth,
        '_verify_id_token',
        lambda token, audience: {'aud': 'other', 'iss': 'accounts.google.com', 'email': CALLER, 'email_verified': True},
    )
    assert _get(api, f'/v1/support/account/{UID}').status_code == 401


def test_other_service_account_is_refused(api, monkeypatch):
    summary = Mock()
    monkeypatch.setattr(account, 'summary', summary)
    response = _get(
        api, f'/v1/support/account/{UID}', headers=_bearer(email='backend@based-hardware.iam.gserviceaccount.com')
    )
    assert response.status_code == 403
    summary.assert_not_called()
    assert api.audit.records() == []


def test_unverified_email_is_refused(api):
    assert _get(api, f'/v1/support/account/{UID}', headers=_bearer(verified=False)).status_code == 403


def test_missing_audience_config_fails_closed(api, monkeypatch):
    monkeypatch.delenv(support_api_auth.AUDIENCE_ENV)
    response = _get(api, f'/v1/support/account/{UID}')
    assert response.status_code == 503
    api.verifier.assert_not_called()


def test_empty_caller_allowlist_fails_closed(api, monkeypatch):
    monkeypatch.setenv(support_api_auth.ALLOWED_CALLERS_ENV, ' , ')
    assert _get(api, f'/v1/support/account/{UID}').status_code == 503


def test_configured_allowlist_replaces_the_default(api, monkeypatch):
    monkeypatch.setenv(support_api_auth.ALLOWED_CALLERS_ENV, 'other-operator@example.iam.gserviceaccount.com')
    monkeypatch.setattr(account, 'summary', lambda args, ctx, record: {'uid': args.uid, 'exists': False})
    assert _get(api, f'/v1/support/account/{UID}').status_code == 403
    other = _bearer(email='Other-Operator@example.iam.gserviceaccount.com')
    assert _get(api, f'/v1/support/account/{UID}', headers=other).status_code == 200


def test_valid_caller_is_recorded_as_the_principal(api, monkeypatch):
    monkeypatch.setattr(account, 'summary', lambda args, ctx, record: {'uid': args.uid, 'exists': False})
    response = _get(api, f'/v1/support/account/{UID}')
    assert response.status_code == 200
    [record] = api.audit.records()
    assert record['principal'] == CALLER
    assert record['actor'] == 'Support Person (telegram:42)'
    assert record['agent'] == 'omi-support-bot'
    assert record['ticket'] == '215476871538429'
    assert record['command'] == 'account dossier'
    assert record['outcome'] == 'succeeded'
    assert record['attributes']['caller'] == CALLER


@pytest.mark.parametrize('missing', ['X-Support-Ticket', 'X-Support-Actor', 'X-Support-Reason'])
def test_operator_context_is_required(api, monkeypatch, missing):
    summary = Mock()
    monkeypatch.setattr(account, 'summary', summary)
    headers = {**_bearer(), **{key: value for key, value in OPERATOR_HEADERS.items() if key != missing}}
    response = api.client.get(f'/v1/support/account/{UID}', headers=headers)
    assert response.status_code == 422
    summary.assert_not_called()
    assert api.audit.records() == []


def test_multiline_reason_is_refused(api):
    response = _get(api, f'/v1/support/account/{UID}', headers={'X-Support-Reason': 'one%0Atwo'})
    assert response.status_code == 422


# --- fail-closed audit --------------------------------------------------------------


def test_audit_write_failure_returns_503_and_runs_nothing(api, monkeypatch):
    api.audit.fail = True
    summary = Mock()
    monkeypatch.setattr(account, 'summary', summary)
    response = _get(api, f'/v1/support/account/{UID}')
    assert response.status_code == 503
    assert response.json()['detail'] == 'Support audit unavailable'
    summary.assert_not_called()


def test_audit_failure_blocks_a_consented_conversation_read(api, monkeypatch):
    api.audit.fail = True
    read = Mock()
    monkeypatch.setattr(conversations_db, 'get_conversation', read)
    response = _get(api, f'/v1/support/conversation/{UID}/conv-1', customer_consent='true')
    assert response.status_code == 503
    read.assert_not_called()


def test_audit_failure_blocks_an_applied_write(api, monkeypatch):
    api.audit.fail = True
    release = Mock()
    monkeypatch.setattr(holds, 'release', release)
    response = _post(api, f'/v1/support/holds/{UID}/release', {'apply': True, 'approval_id': 'APR-1'})
    assert response.status_code == 503
    release.assert_not_called()


def test_handler_failure_is_recorded_and_not_echoed(api, monkeypatch):
    def broken(args, ctx, record):
        raise RuntimeError(f'secret customer detail for {args.uid}')

    monkeypatch.setattr(account, 'summary', broken)
    response = _get(api, f'/v1/support/account/{UID}')
    assert response.status_code == 500
    assert 'secret' not in response.text
    [record] = api.audit.records()
    assert record['outcome'] == 'failed'
    assert record['error_type'] == 'RuntimeError'
    assert response.json()['detail']['action_id']


def test_command_errors_are_409_with_the_operator_message(api, monkeypatch):
    def refuse(args, ctx, record):
        raise holds.HoldCommandError('no active legal hold to release')

    monkeypatch.setattr(holds, 'release', refuse)
    response = _post(api, f'/v1/support/holds/{UID}/release', {})
    assert response.status_code == 409
    assert response.json()['detail']['error'] == 'no active legal hold to release'


# --- consented conversation read -----------------------------------------------------


def test_conversation_read_refuses_without_customer_consent(api, monkeypatch):
    read = Mock()
    monkeypatch.setattr(conversations_db, 'get_conversation', read)
    for params in ({}, {'customer_consent': 'false'}):
        response = _get(api, f'/v1/support/conversation/{UID}/conv-1', **params)
        assert response.status_code == 403
    read.assert_not_called()
    assert api.audit.records() == []


def test_conversation_read_refuses_without_ticket_even_with_consent(api, monkeypatch):
    read = Mock()
    monkeypatch.setattr(conversations_db, 'get_conversation', read)
    headers = {**_bearer(), 'X-Support-Actor': 'A', 'X-Support-Reason': 'R'}
    response = api.client.get(
        f'/v1/support/conversation/{UID}/conv-1', headers=headers, params={'customer_consent': 'true'}
    )
    assert response.status_code == 422
    read.assert_not_called()


def _stored_conversation(uid: str, conversation_id: str) -> dict:
    segments = [
        {
            'id': 's1',
            'text': 'hello from the customer',
            'speaker': 'SPEAKER_00',
            'is_user': True,
            'start': 0.0,
            'end': 1.5,
        },
        {'id': 's2', 'text': 'and a reply', 'speaker': 'SPEAKER_01', 'is_user': False, 'start': 1.5, 'end': 3.0},
    ]
    blob = encryption.encrypt(zlib.compress(json.dumps(segments).encode('utf-8')).hex(), uid)
    return {
        'id': conversation_id,
        'created_at': NOW,
        'started_at': NOW - timedelta(minutes=5),
        'finished_at': NOW,
        'status': 'completed',
        'language': 'en',
        'discarded': False,
        'deleted': False,
        'transcript_segments': blob,
        'transcript_segments_compressed': True,
        'structured': {
            'title': 'Weekly sync',
            'overview': 'A short overview.',
            'emoji': 'x',
            'category': 'work',
            'action_items': [{'description': 'Send notes', 'completed': False}],
        },
        'photos': [],
        'audio_files': [{'id': 'a1'}],
        'apps_results': [{'app_id': 'private', 'content': 'not for support'}],
    }


def test_consented_conversation_read_decrypts_one_document_and_audits_it(api, monkeypatch):
    reads = []

    def stored(uid, conversation_id, **kwargs):
        reads.append((uid, conversation_id))
        data = _stored_conversation(uid, conversation_id)
        assert kwargs['include_transcript_decode_status'] is True
        conversations_db._mark_transcript_decode_status(uid, data)
        return data

    monkeypatch.setattr(conversations_db, '_get_conversation_with_photos', stored)
    response = _get(api, f'/v1/support/conversation/{UID}/conv-1', customer_consent='true')
    assert response.status_code == 200, response.text
    body = response.json()
    assert reads == [(UID, 'conv-1')]
    assert [segment['text'] for segment in body['transcript_segments']] == ['hello from the customer', 'and a reply']
    assert body['metadata']['transcript_decoded'] is True
    assert body['metadata']['audio_files'] == 1
    assert body['structured']['title'] == 'Weekly sync'
    assert body['structured']['action_items'] == [{'description': 'Send notes', 'completed': False}]
    assert 'apps_results' not in json.dumps(body)
    [record] = api.audit.records()
    assert record['command'] == 'conversation show'
    assert record['attributes']['conversation_id'] == 'conv-1'
    assert record['attributes']['customer_consent'] is True
    assert record['outcome'] == 'succeeded'
    # The audit trail never holds customer content.
    assert 'hello from the customer' not in json.dumps(record, default=str)


def test_missing_conversation_is_404_and_audited(api, monkeypatch):
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda *args, **kwargs: None)
    response = _get(api, f'/v1/support/conversation/{UID}/conv-missing', customer_consent='true')
    assert response.status_code == 404
    [record] = api.audit.records()
    assert record['outcome'] == 'failed'


# --- dry-run defaults and approvals ---------------------------------------------------


def _capture(calls):
    def handler(args, ctx, record):
        calls.append((vars(args), ctx))
        return {'uid': getattr(args, 'uid', None), 'dry_run': not ctx.apply}

    return handler


@pytest.mark.parametrize(
    'path, module, name, body',
    [
        (f'/v1/support/holds/{UID}/release', holds, 'release', {}),
        (f'/v1/support/holds/{UID}/place', holds, 'place', {}),
        (f'/v1/support/credits/{UID}/grant', transcription_credit, 'grant', {'hours': 2}),
        (f'/v1/support/credits/{UID}/revoke', transcription_credit, 'revoke', {'grant_id': 'g-1'}),
        (f'/v1/support/early-recordings/{UID}/open', early_recordings, 'open_listed', {'recordings': ['r-1']}),
        (f'/v1/support/early-recordings/{UID}/undo', early_recordings, 'undo', {}),
        (f'/v1/support/dsar/{UID}/export', dsar_export, 'export', {'approval_note_id': 'note-1'}),
    ],
)
def test_writes_are_dry_runs_by_default(api, monkeypatch, path, module, name, body):
    calls = []
    monkeypatch.setattr(module, name, _capture(calls))
    response = _post(api, path, body)
    assert response.status_code == 200, response.text
    assert response.json()['apply'] is False
    [(_, ctx)] = calls
    assert ctx.apply is False


@pytest.mark.parametrize(
    'path, module, name, body',
    [
        (f'/v1/support/holds/{UID}/release', holds, 'release', {'apply': True}),
        (f'/v1/support/credits/{UID}/grant', transcription_credit, 'grant', {'apply': True, 'hours': 2}),
        (f'/v1/support/credits/{UID}/revoke', transcription_credit, 'revoke', {'apply': True, 'grant_id': 'g-1'}),
        (
            f'/v1/support/early-recordings/{UID}/open',
            early_recordings,
            'open_listed',
            {'apply': True, 'recordings': ['r-1'], 'sha256': 'x'},
        ),
        (f'/v1/support/dsar/{UID}/export', dsar_export, 'export', {'apply': True, 'approval_note_id': 'note-1'}),
    ],
)
def test_applied_writes_require_an_approval_id(api, monkeypatch, path, module, name, body):
    calls = []
    monkeypatch.setattr(module, name, _capture(calls))
    for approval in (None, '', '   '):
        payload = body if approval is None else {**body, 'approval_id': approval}
        response = _post(api, path, payload)
        assert response.status_code == 422
        assert 'approval_id' in response.text
    assert calls == []
    assert api.audit.records() == []

    response = _post(api, path, {**body, 'approval_id': 'APR-77'})
    assert response.status_code == 200, response.text
    [(_, ctx)] = calls
    assert ctx.apply is True
    [record] = api.audit.records()
    assert record['apply'] is True
    assert record['attributes']['approval_id'] == 'APR-77'


def test_dsar_export_requires_the_approval_note_and_passes_it_to_the_handler(api, monkeypatch):
    calls = []
    monkeypatch.setattr(dsar_export, 'export', _capture(calls))
    assert _post(api, f'/v1/support/dsar/{UID}/export', {'apply': True, 'approval_id': 'APR-1'}).status_code == 422
    assert calls == []
    response = _post(
        api,
        f'/v1/support/dsar/{UID}/export',
        {'apply': True, 'approval_id': 'APR-1', 'approval_note_id': 'note-9', 'url_days': 7},
    )
    assert response.status_code == 200
    [(args, _)] = calls
    assert args == {
        'uid': UID,
        'approval': 'note-9',
        'audio': True,
        'include_staging_audio': False,
        'include_speech_profile': False,
        'readme_note': None,
        'url_days': 7,
    }
    assert api.audit.records()[0]['attributes']['approval_note_id'] == 'note-9'


def test_dsar_export_forwards_optional_flags_and_rejects_audio_mismatch(api, monkeypatch):
    calls = []
    monkeypatch.setattr(dsar_export, 'export', _capture(calls))
    for bad_body in (
        {'approval_note_id': 'note-9', 'audio': False, 'include_staging_audio': True},
        {'approval_note_id': 'note-9', 'audio': False, 'include_speech_profile': True},
        {'approval_note_id': 'note-9', 'workdir': '/tmp'},
        {'approval_note_id': 'note-9', 'readme_note': 'x' * (dsar_export.MAX_README_NOTE_CHARS + 1)},
    ):
        assert _post(api, f'/v1/support/dsar/{UID}/export', bad_body).status_code == 422
    assert calls == []

    response = _post(
        api,
        f'/v1/support/dsar/{UID}/export',
        {
            'approval_note_id': 'note-9',
            'include_staging_audio': True,
            'include_speech_profile': True,
            'readme_note': 'Scoped note',
        },
    )
    assert response.status_code == 200
    [(args, _)] = calls
    assert args['include_staging_audio'] is True
    assert args['include_speech_profile'] is True
    assert args['readme_note'] == 'Scoped note'
    assert 'Scoped note' not in json.dumps(api.audit.records()[0], default=str)


def test_dsar_export_rejects_an_out_of_range_url_lifetime(api, monkeypatch):
    calls = []
    monkeypatch.setattr(dsar_export, 'export', _capture(calls))
    response = _post(api, f'/v1/support/dsar/{UID}/export', {'approval_note_id': 'note-1', 'url_days': 8})
    assert response.status_code == 422
    assert calls == []


def test_credit_grant_needs_exactly_one_amount(api, monkeypatch):
    calls = []
    monkeypatch.setattr(transcription_credit, 'grant', _capture(calls))
    for body in ({}, {'hours': 1, 'seconds': 3600}):
        assert _post(api, f'/v1/support/credits/{UID}/grant', body).status_code == 422
    assert calls == []


def test_unknown_body_fields_are_rejected(api, monkeypatch):
    calls = []
    monkeypatch.setattr(holds, 'release', _capture(calls))
    response = _post(api, f'/v1/support/holds/{UID}/release', {'apply': True, 'approval_id': 'A', 'force': True})
    assert response.status_code == 422
    assert calls == []


def test_hold_release_dry_run_through_the_real_handler_writes_nothing(api, monkeypatch):
    state = {
        'hold': {'active': True, 'ticket': 'old'},
        'deletion_gate': None,
        'account_deletion_exists': False,
        'events': [],
        'held_deferred_deletes': {
            'count': 0,
            'without_armed_erasure': 0,
            'conversations': [],
            'tombstones_scanned': 0,
            'capped': False,
        },
    }
    place = Mock()
    monkeypatch.setattr(holds, '_firestore_client', lambda: object())
    monkeypatch.setattr(holds, '_storage_client', lambda: SimpleNamespace(list_blobs=lambda *args, **kwargs: iter(())))
    monkeypatch.setattr(holds, '_state', lambda client, uid: state)
    monkeypatch.setattr(holds.legal_holds, 'place_legal_hold', place)
    response = _post(api, f'/v1/support/holds/{UID}/release', {})
    assert response.status_code == 200, response.text
    assert response.json()['dry_run'] is True
    assert response.json()['would_release'] is True
    place.assert_not_called()


# --- reads -------------------------------------------------------------------------


def test_hold_list_and_status_route_to_the_shared_handlers(api, monkeypatch):
    calls = []
    monkeypatch.setattr(holds, 'list_holds', _capture(calls))
    monkeypatch.setattr(holds, 'status', _capture(calls))
    assert _get(api, '/v1/support/holds', all='true').status_code == 200
    assert _get(api, f'/v1/support/holds/{UID}').status_code == 200
    assert [args for args, _ in calls] == [{'all': True}, {'uid': UID}]
    assert [record['command'] for record in api.audit.records()] == ['hold list', 'hold status']


def test_retention_needs_a_conversation_or_month(api, monkeypatch):
    calls = []
    monkeypatch.setattr(support_ops.retention, 'check', _capture(calls))
    assert _get(api, f'/v1/support/retention/{UID}').status_code == 422
    assert _get(api, f'/v1/support/retention/{UID}', month='2025-13').status_code == 422
    assert _get(api, f'/v1/support/retention/{UID}', month='2025-08').status_code == 200
    assert calls[0][0] == {'uid': UID, 'conversation': None, 'month': '2025-08'}


def test_trace_window_is_bounded(api, monkeypatch):
    read = Mock(return_value=[])
    monkeypatch.setattr(conversations_db, 'get_conversations', read)
    start = NOW - timedelta(days=8)
    response = _get(api, f'/v1/support/trace/{UID}', **{'from': start.isoformat(), 'to': NOW.isoformat()})
    assert response.status_code == 422
    read.assert_not_called()
    response = _get(
        api, f'/v1/support/trace/{UID}', **{'from': (NOW - timedelta(days=1)).isoformat(), 'to': NOW.isoformat()}
    )
    assert response.status_code == 200, response.text
    assert read.call_args.kwargs['limit'] == support_ops.TRACE_ROW_LIMIT + 1
    assert read.call_args.kwargs['metadata_only'] is True


def test_resolve_email_is_exact_and_audited_without_the_address(api, monkeypatch):
    monkeypatch.setattr(support_ops.auth, 'get_user_by_email', lambda email: SimpleNamespace(uid=UID))
    assert _get(api, '/v1/support/account/resolve', email='a@b.com,c@d.com').status_code == 422
    response = _get(api, '/v1/support/account/resolve', email=' Customer@Example.com ')
    assert response.status_code == 200
    assert response.json()['uid'] == UID
    [record] = api.audit.records()
    assert record['command'] == 'account resolve'
    assert 'example.com' not in json.dumps(record, default=str).lower()


def test_resolve_unknown_email_is_404(api, monkeypatch):
    def missing(email):
        raise support_ops.auth.UserNotFoundError('not found')

    monkeypatch.setattr(support_ops.auth, 'get_user_by_email', missing)
    assert _get(api, '/v1/support/account/resolve', email='nobody@example.com').status_code == 404


# --- bounded account dossier -----------------------------------------------------------


def _metadata_row(index: int, *, status='completed', age=timedelta(hours=2), **extra) -> dict:
    return {
        'id': f'c{index}',
        'started_at': NOW - age,
        'finished_at': NOW - age + timedelta(minutes=1),
        'status': status,
        'transcript_segments_compressed': True,
        'audio_files': [{'id': 'a'}],
        **extra,
    }


def test_dossier_combines_account_usage_credit_and_bounded_health(api, monkeypatch):
    monkeypatch.setattr(
        account,
        'summary',
        lambda args, ctx, record: {
            'uid': args.uid,
            'exists': True,
            'profile': {'language': 'en'},
            'subscription': {'plan': 'unlimited'},
            'legal_hold_active': False,
            'account_deletion_exists': False,
        },
    )
    monkeypatch.setattr(
        support_ops,
        'transcription_usage',
        lambda uid: {
            'plan': 'basic',
            'used_seconds': 100,
            'limit_seconds': 3600,
            'remaining_seconds': 3500,
            'fair_use_stage': 'none',
        },
    )
    monkeypatch.setattr(transcription_credit, 'grants_summary', lambda uid: {'active_grants': 1})
    rows = [
        _metadata_row(1),
        _metadata_row(2, status='in_progress', age=timedelta(hours=3)),
        _metadata_row(3, status='processing', age=timedelta(minutes=10)),
        _metadata_row(4, status='failed', age=timedelta(days=10)),
        _metadata_row(5, discarded=True, age=timedelta(days=20)),
        _metadata_row(6, transcript_segments_compressed=False, age=timedelta(days=1)),
    ]
    read = Mock(return_value=rows)
    monkeypatch.setattr(conversations_db, 'get_conversations', read)
    response = _get(api, f'/v1/support/account/{UID}')
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['transcription']['remaining_seconds'] == 3500
    assert body['transcription_credit'] == {'active_grants': 1}
    health = body['conversation_health']
    assert health['last_30d'] == 6
    assert health['last_7d'] == 4
    assert health['open'] == 2
    assert health['stuck'] == 1
    assert health['failed'] == 1
    assert health['discarded'] == 1
    assert health['completed_without_transcript'] == 1
    assert health['truncated'] is False
    assert body['unavailable_sections'] == []
    kwargs = read.call_args.kwargs
    assert kwargs['limit'] == support_ops.HEALTH_SCAN_LIMIT + 1
    assert kwargs['metadata_only'] is True
    assert kwargs['date_field'] == 'started_at'
    assert kwargs['start_date'] == NOW - support_ops.HEALTH_WINDOW


def test_dossier_health_reports_truncation(api, monkeypatch):
    rows = [_metadata_row(index) for index in range(support_ops.HEALTH_SCAN_LIMIT + 1)]
    monkeypatch.setattr(conversations_db, 'get_conversations', lambda *args, **kwargs: rows)
    health = support_ops.conversation_health(UID)
    assert health['truncated'] is True
    assert health['scanned'] == support_ops.HEALTH_SCAN_LIMIT


def test_dossier_section_failure_is_reported_not_hidden(api, monkeypatch):
    monkeypatch.setattr(account, 'summary', lambda args, ctx, record: {'uid': args.uid, 'exists': True})
    monkeypatch.setattr(support_ops, 'transcription_usage', Mock(side_effect=RuntimeError('down')))
    monkeypatch.setattr(transcription_credit, 'grants_summary', lambda uid: {'active_grants': 0})
    monkeypatch.setattr(conversations_db, 'get_conversations', lambda *args, **kwargs: [])
    response = _get(api, f'/v1/support/account/{UID}')
    assert response.status_code == 200
    assert response.json()['transcription'] is None
    assert response.json()['unavailable_sections'] == ['transcription']
    assert api.audit.records()[0]['summary']['unavailable_sections'] == 'transcription'


def test_dossier_skips_extra_reads_for_a_missing_account(api, monkeypatch):
    monkeypatch.setattr(account, 'summary', lambda args, ctx, record: {'uid': args.uid, 'exists': False})
    read = Mock()
    monkeypatch.setattr(conversations_db, 'get_conversations', read)
    assert _get(api, f'/v1/support/account/{UID}').status_code == 200
    read.assert_not_called()


def test_grants_summary_counts_only_live_grants(monkeypatch):
    now = NOW.timestamp()
    raw = {
        'live': {
            'seconds': 3600,
            'granted_at': int(now) - 10,
            'expires_at': int(now) + 86400,
            'baseline_seconds': 0,
            'allowance_seconds': 100,
        },
        'old': {
            'seconds': 7200,
            'granted_at': int(now) - 90000,
            'expires_at': int(now) - 10,
            'baseline_seconds': 0,
            'allowance_seconds': 100,
        },
    }
    monkeypatch.setattr(transcription_credit, '_now', lambda: now)
    monkeypatch.setattr(transcription_credit, '_stored', lambda client, uid: (True, raw))
    summary = transcription_credit.grants_summary(UID, firestore_client=object())
    assert summary['grants'] == 2
    assert summary['active_grants'] == 1
    assert summary['active_granted_seconds'] == 3600


# --- DSAR data plane -----------------------------------------------------------------


def test_dsar_export_outside_the_customer_data_plane_is_refused(api, monkeypatch):
    dev = SimpleNamespace(project='based-hardware-dev', _database='(default)')
    monkeypatch.setattr(dsar_export, '_export_firestore_clients', lambda: {'default': dev})
    export_chunks = Mock()
    monkeypatch.setattr(dsar_export, '_export_chunks', export_chunks)
    response = _post(api, f'/v1/support/dsar/{UID}/export', {'approval_note_id': 'note-1'})
    assert response.status_code == 409
    assert 'customer data plane' in response.json()['detail']['error']
    export_chunks.assert_not_called()
    [record] = api.audit.records()
    assert record['outcome'] == 'failed' and record['error_type'] == 'DsarExportError'


# --- approver-gated held-upload cancellation -----------------------------------------


class _LedgerRow:
    def __init__(self, data):
        self.data = data

    def to_dict(self):
        return self.data


@pytest.fixture
def held(monkeypatch):
    ledger = [
        _LedgerRow(
            {'job_id': 'job-a', 'dispatch_protocol': 'stt_cap_hold_v1', 'status': 'held', 'cap_hold_ids': ['h1', 'h2']}
        ),
        _LedgerRow(
            {'job_id': 'job-b', 'dispatch_protocol': 'stt_cap_hold_v1', 'status': 'held', 'cap_hold_ids': ['h3']}
        ),
        _LedgerRow({'job_id': 'bp_batch', 'dispatch_protocol': 'batch_v1', 'status': 'held'}),
    ]
    holds_by_id = {
        'h1': {'state': 'held', 'seconds': 60.0},
        'h2': {'state': 'held', 'seconds': 30.0},
        'h3': {'state': 'retained', 'seconds': 90.0},
    }
    state = SimpleNamespace(legal_hold=None, gate=[], cancelled=[], ledger=ledger, enabled=True)
    monkeypatch.setattr(held_uploads, '_legacy_store', lambda: SimpleNamespace(client=object()))
    monkeypatch.setattr(held_uploads, '_eraser', lambda: 'eraser')
    monkeypatch.setattr(held_uploads, '_now', lambda: 1000.0)
    monkeypatch.setattr(held_uploads, '_held_ledger_rows', lambda client, uid, limit: state.ledger[:limit])
    monkeypatch.setattr(held_uploads, '_hold_rows', lambda client, uid, ids: [holds_by_id.get(i, {}) for i in ids])
    monkeypatch.setattr(held_uploads.legal_holds, 'read_legal_hold', lambda uid: state.legal_hold)
    monkeypatch.setattr(held_uploads.sync_owner_cancel, 'enabled', lambda: state.enabled)

    @contextmanager
    def gate(uid, **kwargs):
        state.gate.append((uid, kwargs['kind']))
        yield 'token'

    def cancel_owner_upload(uid, job_id, *, store, eraser, legacy, now):
        state.cancelled.append((uid, job_id, eraser, now))
        return CancelResult(Outcome.CANCELLED, erasure='complete')

    monkeypatch.setattr(held_uploads.legal_holds, 'destructive_operation_gate', gate)
    monkeypatch.setattr(held_uploads.owner_cancel, 'cancel_owner_upload', cancel_owner_upload)
    return state


def test_held_upload_listing_is_audited_and_legacy_only(api, held):
    response = _get(api, f'/v1/support/held-uploads/{UID}')
    assert response.status_code == 200, response.text
    body = response.json()
    assert [upload['job_id'] for upload in body['uploads']] == ['job-a', 'job-b']
    # Retained holds no longer count as waiting audio (cap_hold.remaining_seconds).
    assert [upload['held_seconds'] for upload in body['uploads']] == [90, 0]
    assert body['truncated'] is False
    assert api.audit.records()[0]['command'] == 'held-uploads status'


def test_held_upload_cancel_is_a_dry_run_by_default(api, held):
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', {'job_ids': ['job-a']})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['dry_run'] is True and body['apply'] is False
    assert body['would_cancel'] == [{'job_id': 'job-a', 'holds': 2, 'held_seconds': 90}]
    assert held.cancelled == [] and held.gate == []


def test_held_upload_cancel_apply_needs_an_approval_id(api, held):
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', {'job_ids': ['job-a'], 'apply': True})
    assert response.status_code == 422
    assert held.cancelled == []
    assert api.audit.records() == []


def test_held_upload_handler_also_refuses_apply_without_approval(held):
    args = SimpleNamespace(uid=UID, job_ids=['job-a'], all_legacy=False, expected_count=None, approval_id=' ')
    ctx = support_actions.ActionContext(ticket='t', actor='a', reason='r', agent='g', apply=True)
    with pytest.raises(held_uploads.HeldUploadError, match='approval_id'):
        held_uploads.cancel(args, ctx, support_actions.ActionRecord(action_id='x'))
    assert held.cancelled == []


@pytest.mark.parametrize('apply', [False, True])
def test_held_upload_cancel_is_refused_under_an_active_legal_hold(api, held, apply):
    held.legal_hold = {'active': True}
    body = {'job_ids': ['job-a'], 'apply': apply, 'approval_id': 'APR-1'}
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', body)
    assert response.status_code == 409
    assert 'legal hold' in response.json()['detail']['error']
    assert held.cancelled == [] and held.gate == []


def test_held_upload_cancel_refuses_an_expected_count_mismatch(api, held):
    body = {'all_legacy': True, 'expected_count': 3, 'apply': True, 'approval_id': 'APR-1'}
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', body)
    assert response.status_code == 409
    assert 'expected 3' in response.json()['detail']['error']
    assert held.cancelled == []


def test_held_upload_cancel_all_legacy_needs_expected_count(api, held):
    body = {'all_legacy': True, 'apply': True, 'approval_id': 'APR-1'}
    assert _post(api, f'/v1/support/held-uploads/{UID}/cancel', body).status_code == 422
    both = {'all_legacy': True, 'expected_count': 2, 'job_ids': ['job-a']}
    assert _post(api, f'/v1/support/held-uploads/{UID}/cancel', both).status_code == 422
    assert held.cancelled == []


def test_held_upload_cancel_refuses_jobs_that_are_not_legacy_held_uploads(api, held):
    body = {'job_ids': ['bp_batch'], 'apply': True, 'approval_id': 'APR-1'}
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', body)
    assert response.status_code == 409
    assert held.cancelled == []


def test_held_upload_cancel_refuses_a_truncated_listing_for_all_legacy(api, held, monkeypatch):
    monkeypatch.setattr(held_uploads, 'LEDGER_SCAN_LIMIT', 1)
    body = {'all_legacy': True, 'expected_count': 1, 'apply': True, 'approval_id': 'APR-1'}
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', body)
    assert response.status_code == 409
    assert held.cancelled == []


def test_held_upload_cancel_happy_path_runs_the_owner_cancel_under_the_gate(api, held):
    body = {'all_legacy': True, 'expected_count': 2, 'apply': True, 'approval_id': 'APR-9'}
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert [row['job_id'] for row in result['results']] == ['job-a', 'job-b']
    assert {row['outcome'] for row in result['results']} == {'cancelled'}
    assert result['cancelled'] == 2 and result['erasure_pending'] == 0
    assert held.gate == [(UID, 'audio_conversation_deletion')]
    assert held.cancelled == [(UID, 'job-a', 'eraser', 1000.0), (UID, 'job-b', 'eraser', 1000.0)]
    [record] = api.audit.records()
    assert record['command'] == 'held-uploads cancel'
    assert record['attributes']['approval_id'] == 'APR-9'
    assert record['summary']['cancelled'] == 2 and record['outcome'] == 'succeeded'


def test_held_upload_cancel_respects_the_owner_cancel_kill_switch(api, held):
    held.enabled = False
    body = {'job_ids': ['job-a'], 'apply': True, 'approval_id': 'APR-1'}
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', body)
    assert response.status_code == 409
    assert held.cancelled == []


def test_held_upload_cancel_resumes_owner_cancelled_row_with_pending_erasure(api, held, monkeypatch):
    resumable_row = {
        'job_id': 'job-retry',
        'dispatch_protocol': 'stt_cap_hold_v1',
        'status': 'owner_cancelled',
        'cap_hold_ids': ['h1'],
        'owner_cancel_erased_at': None,
    }
    monkeypatch.setattr(
        held_uploads,
        '_resumable_ledger_row',
        lambda store, uid, job_id: resumable_row if job_id == 'job-retry' else None,
    )
    body = {'job_ids': ['job-retry'], 'apply': True, 'approval_id': 'APR-RETRY'}
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert [row['job_id'] for row in result['results']] == ['job-retry']
    assert result['cancelled'] == 1 and result['erasure_pending'] == 0
    assert held.cancelled == [(UID, 'job-retry', 'eraser', 1000.0)]


def test_held_upload_cancel_refuses_owner_cancelled_row_already_erased(api, held, monkeypatch):
    erased_row = {
        'job_id': 'job-done',
        'dispatch_protocol': 'stt_cap_hold_v1',
        'status': 'owner_cancelled',
        'cap_hold_ids': ['h1'],
        'owner_cancel_erased_at': 999.0,
    }
    monkeypatch.setattr(
        held_uploads,
        '_resumable_ledger_row',
        lambda store, uid, job_id: erased_row if job_id == 'job-done' else None,
    )
    body = {'job_ids': ['job-done'], 'apply': True, 'approval_id': 'APR-RETRY'}
    response = _post(api, f'/v1/support/held-uploads/{UID}/cancel', body)
    assert response.status_code == 409
    assert held.cancelled == []


@pytest.mark.parametrize('deleted', [False, True])
def test_support_read_never_returns_removed_recording_text(api, monkeypatch, deleted):
    row = _stored_conversation(UID, 'conv-1')
    row.update(
        recording=True,
        deleted=deleted,
        deleted_spans=[{'start': row['started_at'], 'end': row['started_at'] + timedelta(seconds=1.5)}],
    )
    conversations_db._mark_transcript_decode_status(UID, row)
    monkeypatch.setattr(conversations_db, '_get_conversation_with_photos', lambda *a, **kw: row)
    response = _get(api, f'/v1/support/conversation/{UID}/conv-1', customer_consent='true')
    assert response.status_code == (404 if deleted else 200)
    assert 'hello from the customer' not in response.text
    assert 'Weekly sync' not in response.text
    if not deleted:
        assert [s['text'] for s in response.json()['transcript_segments']] == ['and a reply']


@pytest.mark.parametrize('reason', ['tombstone', 'before_pairing', 'no_anchor'])
def test_support_show_requires_current_authority(api, monkeypatch, reason):
    row = _stored_conversation(UID, 'conv-1')
    row['capture_time_trust'] = 'untrusted'
    anchor = {'before_pairing': NOW + timedelta(days=1), 'tombstone': NOW - timedelta(days=1), 'no_anchor': None}[
        reason
    ]
    monkeypatch.setattr(policy, 'resolve_pairing_anchor', lambda *a, **kw: anchor)
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: reason == 'tombstone')
    monkeypatch.setattr(conversations_db, '_get_conversation_with_photos', lambda *a, **kw: row)
    response = _get(api, f'/v1/support/conversation/{UID}/conv-1', customer_consent='true')
    assert response.status_code == 404
    assert 'Weekly sync' not in response.text


@pytest.mark.parametrize('reason', ['unclaimed', 'erased', 'separate', 'partial'])
def test_support_requires_a_current_source(api, monkeypatch, reason):
    row = _stored_conversation(UID, 'conv-1')
    row.update(v3_derived=True, v3_recording_ids=['source'])
    conversations_db._mark_transcript_decode_status(UID, row)
    source = {
        'id': 'source',
        'recording': True,
        'claims': [{'conversation_id': 'conv-1', 'start': NOW - timedelta(minutes=5), 'end': NOW}],
        'deleted_spans': [{'start': NOW, 'end': NOW + timedelta(minutes=2)}],
    }
    if reason == 'partial':
        split = row['started_at'] + timedelta(seconds=1.5)
        source['claims'][0]['start'] = split
        source['deleted_spans'] = [{'start': row['started_at'], 'end': split}]
    if reason == 'unclaimed':
        source['claims'].clear()
    if reason == 'erased':
        source['v3_audio_erased'] = True
    client = Mock()
    user = client.collection.return_value.document.return_value
    user.collection.side_effect = lambda key: SimpleNamespace(
        document=lambda rid: SimpleNamespace(id=rid, path=f'{key}/{rid}')
    )

    def read(refs, field_paths):
        assert not {'audio_files', 'transcript_segments', 'structured'}.intersection(field_paths)
        return [
            SimpleNamespace(reference=ref, exists=ref.path == 'conversations/source', to_dict=lambda: source)
            for ref in reversed(refs)
        ]

    client.get_all.side_effect = read
    monkeypatch.setattr(support_ops.media_disclosure, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(conversations_db, '_get_conversation_with_photos', lambda *a, **kw: row)
    response = _get(api, f'/v1/support/conversation/{UID}/conv-1', customer_consent='true')
    assert response.status_code == (200 if reason in ('separate', 'partial') else 404)
    if reason == 'partial':
        assert 'hello from the customer' not in response.text
        assert 'and a reply' in response.text
        assert response.json()['metadata']['audio_files'] == 0
    assert ('Weekly sync' in response.text) is (reason == 'separate')
    client.get_all.assert_called_once()


def test_uploads_gate_read_is_authenticated_and_audited_before_access(api, monkeypatch):
    client = Mock()
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    monkeypatch.setattr(support_ops.uploads, 'account_deletion_firestore_client', lambda: client)
    ledger = client.collection.return_value.document.return_value.collection.return_value
    doc = Mock(create_time=NOW)
    doc.to_dict.return_value = {'status': 'held', 'result': 'private'}
    ledger.select.return_value.limit.return_value.stream.return_value = [doc]
    url = f'/v1/support/uploads/{UID}'
    assert api.client.get(url).status_code == 401
    api.audit.fail = True
    assert _get(api, url).status_code == 503
    client.collection.assert_not_called()
    api.audit.fail = False
    response = _get(api, url)
    assert response.status_code == 200
    data = response.json()
    assert data['apply'] is False
    assert data['uploads']['held']['count'] == 1
    assert data['newest'] == NOW.isoformat()
    assert 'private' not in response.text
    client.collection.return_value.document.assert_called_once_with(UID)
    assert 'result' not in ledger.select.call_args.args[0]
    (audit,) = api.audit.records()
    assert audit['command'] == 'uploads status'
    assert audit['outcome'] == 'succeeded'
    assert 'private' not in str(audit)


@pytest.mark.parametrize(
    'verb,payload', [('retry', {}), ('restore', {'conversation': 'private-id', 'customer_consent': True})]
)
def test_recovery_audit_and_explicit_preview(api, monkeypatch, verb, payload):
    execute = Mock(return_value={'attempted': False})
    monkeypatch.setattr(support_ops.recovery, 'recover', execute)
    path = f'/v1/support/recovery/{UID}/{verb}'
    assert api.client.post(path, json=payload).status_code == 401
    assert _post(api, path, {**payload, 'apply': 'true'}).status_code == 422
    api.audit.fail = True
    assert _post(api, path, payload).status_code == 503
    execute.assert_not_called()
    api.audit.fail = False
    assert _post(api, path, payload).json()['apply'] is False
    assert execute.call_args.args[1].apply is False
    assert 'private-id' not in str(api.audit.records())


def test_storage_cannot_write(api, monkeypatch):
    path = f'/v1/support/recovery/{UID}/storage/one'
    execute = Mock(return_value={'state': 'present', 'apply_available': False})
    monkeypatch.setattr(support_ops.recovery, 'recover', execute)
    assert api.client.get(path).status_code == 401
    assert _post(api, path, {'operation': 'remove', 'apply': True}).status_code == 405
    execute.assert_not_called()
    assert _get(api, path, operation='remove').json()['apply'] is False
    assert execute.call_args.args[1].apply is False
