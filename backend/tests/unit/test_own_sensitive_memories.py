"""The signed-in owner lists their own sensitive memories; every other reader never receives them."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from models.product_memory import (
    MemoryAccessPolicy,
    MemoryItem,
    is_default_access_eligible,
)
from tests.unit.test_indexed_list_read_path import Db, Query, _row
from tests.unit.test_required_memory_intake import UID as REQUIRED_UID
from tests.unit.test_required_memory_intake import item as required_item
from tests.unit.test_required_memory_intake import db as required_db  # noqa: F401
from tests.unit.test_required_memory_intake import stored
from utils.memory import canonical_consolidation as consolidation
from utils.memory import canonical_required_processing as processing
from utils.memory import knowledge_ledger, memory_service
from utils.memory import required_intake as intake
from utils.other import endpoints as auth

UID = 'list-user'
ALLERGY = 'Allergic to penicillin'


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


# --- the owner's list ---------------------------------------------------------------------------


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
