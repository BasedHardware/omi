"""The signed-in owner lists their own sensitive memories; every other reader never receives them."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json
import time

from fastapi import HTTPException
import pytest

from config import firestore_read_levers
from config.memory_own_sensitive import MEMORY_OWN_SENSITIVE_ENV
from models.product_memory import (
    MemoryAccessPolicy,
    MemoryItem,
    is_default_access_eligible,
)
from routers import memories as memories_router
from tests.unit.test_indexed_list_read_path import Db, Query, _row
from tests.unit.test_required_memory_intake import UID as REQUIRED_UID
from tests.unit.test_required_memory_intake import db as required_db
from tests.unit.test_required_memory_intake import item as required_item
from tests.unit.test_required_memory_intake import stored
from utils.memory import canonical_consolidation as consolidation
from utils.memory import canonical_required_processing as processing
from utils.memory import knowledge_ledger, memory_service, read_resilience
from utils.memory import required_intake as intake
from utils.other import endpoints as auth

UID = 'list-user'
OWNER = SimpleNamespace(state=SimpleNamespace(signed_in_uid=UID), url=SimpleNamespace(path='/v3/memories'), headers={})
PLAIN = 'Likes oat milk'
ALLERGY = 'Allergic to penicillin'
RENT = 'Rent is 1,450 a month'


class Account(Db):
    """Canonical rows only: every other collection is empty."""

    def collection(self, path):
        return Query(self if path.endswith('memory_items') else Db([]))

    def get_all(self, refs, **_):
        return [ref.get() for ref in refs]

    def document(self, path):
        absent = SimpleNamespace(id=path.rsplit('/', 1)[-1], exists=False, to_dict=lambda: None)
        return SimpleNamespace(id=absent.id, path=path, get=lambda *_, **__: absent)


def row(memory_id, content, labels=(), *, minute=0, **overrides):
    payload = _row(memory_id)
    now = datetime.now(timezone.utc)
    payload.update(
        content=content,
        sensitivity_labels=list(labels),
        user_asserted=False,
        source_state='missing',
        captured_at=now - timedelta(hours=1),
        updated_at=now - timedelta(minutes=minute),
        expires_at=now + timedelta(days=1),
    )
    payload.update(overrides)
    return payload


@pytest.fixture
def account(monkeypatch):
    monkeypatch.setenv('MEMORY_V3_CURSOR_SECRET', 'own-sensitive-test-secret')
    monkeypatch.delenv(MEMORY_OWN_SENSITIVE_ENV, raising=False)
    monkeypatch.setattr(firestore_read_levers, 'lever_enabled', lambda *_: False)
    # Each test gets its own read allowance; the process-wide one refills on wall time.
    monkeypatch.setenv('OMI_MEMORY_READ_RETRY_BURST', '64')
    monkeypatch.setattr(read_resilience, '_retry_allowance', read_resilience.RetryAllowance())
    database = Account(
        [
            row('plain', PLAIN, minute=0),
            row('allergy', ALLERGY, ['secret'], minute=1),
            row('rent', RENT, ['financial'], minute=2),
            row('pin', 'My PIN is 4821', ['secret'], minute=3),
            row('login', 'Uses a hardware key', ['credential'], minute=4),
            row('identity', 'Mother is called Ada', ['identity_authentication', 'health'], minute=5),
        ]
    )
    monkeypatch.setattr(memories_router.db_client_module, 'db', database)
    return database


def listed(request=OWNER, **params):
    params = {'limit': 100, 'offset': 0, 'include_archive': False, 'device_scope': 'all', **params}
    response = memories_router.get_memories(
        response=SimpleNamespace(headers={}),
        request=request,
        client_device_id=None,
        uid=UID,
        x_app_platform=None,
        x_device_id_hash=None,
        **params,
    )
    return json.loads(response.body), response.headers.get('X-Omi-Memory-Next-Cursor')


def contents(rows):
    return [item['content'] for item in rows]


# --- the owner's list ---------------------------------------------------------------------------


def test_the_list_is_unchanged_without_the_parameter(account):
    rows, _ = listed()
    assert contents(rows) == [PLAIN]
    assert 'owner_only' not in rows[0]


def test_the_owner_sees_sensitive_rows_marked_and_never_codes_or_credentials(account):
    rows, _ = listed(include_own_sensitive=True)
    assert contents(rows) == [PLAIN, ALLERGY, RENT]
    assert [item.get('owner_only') for item in rows] == [None, True, True]


def test_the_offset_reader_carries_the_parameter(account):
    rows, _ = listed(include_own_sensitive=True, offset=1)
    assert contents(rows) == [ALLERGY, RENT]
    assert all(item['owner_only'] for item in rows)
    assert contents(listed(offset=1)[0]) == []


def test_text_nothing_checked_is_withheld_from_a_marked_row(account):
    evidence = dict(
        evidence_id='ev',
        source_type='manual',
        source_id='quoted',
        source_version='1',
        artifact_preservation='preserved',
        quote_refs=[{'text': 'the code is 4821'}],
    )
    account.rows.append(row('quoted', 'Has asthma', ['health'], minute=9, evidence=[evidence], arguments={'x': '4821'}))
    marked = next(item for item in listed(include_own_sensitive=True)[0] if item['id'] == 'quoted')
    assert marked['evidence'][0]['quote_refs'] == [] and marked['arguments'] == {}
    assert '4821' not in json.dumps(marked['content']) + json.dumps(marked['evidence'])


@pytest.mark.parametrize('first, second', [(True, False), (False, True)])
def test_a_cursor_from_one_mode_is_refused_in_the_other(account, first, second):
    account.rows.append(row('plain-2', 'Walks to work', minute=8))
    _, cursor = listed(include_own_sensitive=first, limit=1)
    assert cursor
    with pytest.raises(HTTPException) as refused:
        listed(include_own_sensitive=second, limit=1, cursor=cursor)
    assert refused.value.status_code == 400
    assert refused.value.detail == 'invalid_or_stale_cursor:include_own_sensitive_mismatch'


def test_paging_with_the_parameter_reaches_every_row(account):
    seen, cursor = listed(include_own_sensitive=True, limit=1)
    while cursor:
        page, cursor = listed(include_own_sensitive=True, limit=1, cursor=cursor)
        seen += page
    assert contents(seen) == [PLAIN, ALLERGY, RENT]


@pytest.mark.parametrize('value', ['false', 'off', '0', 'no'])
def test_the_switch_restores_the_previous_list_at_once(account, monkeypatch, value):
    monkeypatch.setenv(MEMORY_OWN_SENSITIVE_ENV, value)
    assert contents(listed(include_own_sensitive=True)[0]) == [PLAIN]


@pytest.mark.parametrize(
    'request_', [None, SimpleNamespace(), SimpleNamespace(state=SimpleNamespace(signed_in_uid='someone-else'))]
)
def test_only_a_verified_login_of_the_owner_counts(account, monkeypatch, request_):
    assert not auth.is_signed_in_owner(request_, UID)
    monkeypatch.setattr(memories_router, 'list_read_budget_for_request', lambda _request, **kwargs: _budget())
    assert contents(listed(request_, include_own_sensitive=True)[0]) == [PLAIN]


def _budget():
    from utils.other.list_budget import ListReadBudget

    return ListReadBudget(route='memories', deadline_monotonic=time.monotonic() + 30)


def test_an_admin_key_is_not_the_owner_but_a_verified_token_is(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'synthetic-admin-key-value')
    monkeypatch.setattr(auth.auth, 'verify_id_token', lambda _token: {'uid': UID})
    request = SimpleNamespace(state=SimpleNamespace(), headers={}, client=None, url=None)
    monkeypatch.setattr(auth, 'log_admin_key_use', lambda *_, **__: None)
    assert auth.verify_token('synthetic-admin-key-value' + UID, request=request) == UID
    assert not auth.is_signed_in_owner(request, UID)
    assert auth.verify_token('synthetic-login-token', request=request) == UID
    assert auth.is_signed_in_owner(request, UID)


@pytest.mark.parametrize('token', ['omi_dev_synthetic', 'omi_mcp_synthetic', 'sk_synthetic'])
def test_api_keys_are_refused_by_the_route(monkeypatch, token):
    def reject(_token):
        raise auth.InvalidIdTokenError('not a login')

    monkeypatch.delenv('ADMIN_KEY', raising=False)
    monkeypatch.delenv('LOCAL_DEVELOPMENT', raising=False)
    monkeypatch.setattr(auth.auth, 'verify_id_token', reject)
    with pytest.raises(HTTPException) as refused:
        auth.get_current_user_uid(
            authorization=f'Bearer {token}', x_app_platform=None, x_device_id_hash=None, x_app_version=None
        )
    assert refused.value.status_code == 401


# --- memories the owner typed -------------------------------------------------------------------


def owner_sees(content, labels, **overrides):
    item = MemoryItem.model_validate(row('typed', content, labels, **overrides))
    return is_default_access_eligible(item, MemoryAccessPolicy.for_omi_chat(own_sensitive=True)).allowed


@pytest.mark.parametrize('label', ['health', 'financial'])
def test_a_typed_memory_survives_an_unsure_text_check(label):
    text = 'Runs Couch5K every week'
    assert not owner_sees('Customer 48210007 since March', [label], user_asserted=True)
    assert not owner_sees(text, [label], user_asserted=True, body='Customer 48210007 since March')
    assert owner_sees(text, [label], user_asserted=True)
    assert not owner_sees(text, [label], user_asserted=False)
    assert not owner_sees(text, [label, 'secret'], user_asserted=True)
    assert not owner_sees('My password is sunflower', [label], user_asserted=True)


@pytest.mark.parametrize('label', ['health', 'financial'])
def test_a_later_label_never_hides_a_typed_memory_from_its_owner(required_db, monkeypatch, label):
    def normalize(item, **_):
        return processing.ProcessedRequiredMemory(
            content=item.content, predicate='prefers', arguments={'drink': 'tea'}, sensitivity_labels=[label]
        )

    monkeypatch.setattr(intake, 'normalize', normalize)
    assert intake.after_capture(REQUIRED_UID, required_item(), db_client=required_db).processed
    monkeypatch.setattr(
        consolidation, 'list_receipted_required_processing_items', lambda *_, **__: [stored(required_db)]
    )

    def seen(own_sensitive):
        payload = stored(required_db)
        assert payload.sensitivity_labels == [label]
        policy = MemoryAccessPolicy.for_omi_chat(own_sensitive=own_sensitive)
        return is_default_access_eligible(payload, policy).allowed

    assert seen(True) and not seen(False)
    consolidation.complete_receipted_required_intake(
        REQUIRED_UID, db_client=required_db, now=datetime.now(timezone.utc), run_id='synthetic-run', limit=5
    )
    assert seen(True) and not seen(False)


# --- edits --------------------------------------------------------------------------------------


def test_an_edit_keeps_the_labels(monkeypatch):
    writes = []
    monkeypatch.setattr(knowledge_ledger, 'save_ledger_write', lambda _uid, write, **_: writes.append(write) or 'n')
    prior = MemoryItem.model_validate(
        row(
            'ledger',
            ALLERGY,
            ['health'],
            tier='long_term',
            ledger_schema_version='knowledge_ledger.v1',
            ledger_commit_id='c',
            ledger_sequence=1,
            intent_backed=True,
            write_reason='direct_user_statement',
            kind='fact',
            subject_scope='primary_user',
            user_asserted=True,
            source_state='active',
            expires_at=None,
        )
    )
    service = memory_service.MemoryService(db_client=Account([]))
    monkeypatch.setattr(service, '_canonical_item_for_lineage', lambda *_: None)
    monkeypatch.setattr(service, '_invalidate_prompt_cache', lambda *_: None)
    with pytest.raises(HTTPException, match='readback'):
        service._correct_ledger_fact(UID, prior, 'Allergic to penicillin and latex')
    assert [write.sensitivity_labels for write in writes] == [['health']]


@pytest.mark.parametrize('processing_state', ['pending', 'processed'])
def test_a_row_waiting_for_processing_follows_the_same_rule(account, processing_state):
    account.rows[:] = [
        row(
            'edited',
            ALLERGY,
            ['health'],
            processing_state=processing_state,
            promotion={'required': True},
            source_state='active',
            user_asserted=True,
        )
    ]
    assert listed()[0] == []
    rows, _ = listed(include_own_sensitive=True)
    assert contents(rows) == [ALLERGY] and rows[0]['owner_only'] is True
