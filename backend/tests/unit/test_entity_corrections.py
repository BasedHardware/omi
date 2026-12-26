"""Exercise entity corrections through both writer admission checks and the apply transaction."""

from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from models.memory_apply import ApplyStatus, MemoryControlState, WriterMode
from models.product_memory import LedgerWriteReason, MemoryItem, MemoryLayer, MemorySubjectScope
from routers import review
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import entity_pages
from utils.memory import canonical_memory_adapter, required_intake
from utils.memory.canonical_consolidation import complete_required_memory_item
from utils.memory.canonical_required_processing import ProcessedRequiredMemory, is_pending_required_processing

UID = 'correction-owner'
CONTROL = ('users', UID, 'memory_state', 'apply_control')
URL = '/v1/entities/person:alias/corrections'
TEXT = 'Alex works in design.'


@pytest.fixture
def db(monkeypatch):
    client = StrictFirestore()
    monkeypatch.setattr(entity_pages.store, 'client', lambda: client)
    monkeypatch.setattr(entity_pages, 'resolve_entity', lambda uid, entity_id: {'entity_id': 'person:alex'})
    monkeypatch.setenv('MEMORY_REQUIRED_INTAKE_ENABLED', 'false')
    return client


@pytest.fixture
def http(monkeypatch):
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    app = FastAPI()
    app.include_router(review.router)
    app.dependency_overrides[review.WriteUser.dependency] = lambda: UID
    with TestClient(app) as client:
        yield client


def set_mode(db, mode):
    db.rows[CONTROL] = MemoryControlState(
        uid=UID,
        head_commit_id='head0',
        account_generation=1,
        source_generation=1,
        writer_mode=mode,
        writer_epoch=1,
        writer_transition_owner='migration' if mode.value.startswith('transitioning') else None,
    ).model_dump(mode='json')


def facts(db):
    return [
        MemoryItem.model_validate(row) for path, row in db.rows.items() if path[:-1] == ('users', UID, 'memory_items')
    ]


@pytest.mark.parametrize('mode', [WriterMode.compatibility, WriterMode.ledger])
def test_correction_persists_user_fact(http, db, mode):
    set_mode(db, mode)
    response = http.post(URL, json={'text': TEXT})
    assert response.status_code == 204
    assert not response.content
    (fact,) = facts(db)
    assert fact.content == TEXT
    assert fact.subject_entity_id == 'person:alex'
    assert fact.subject_scope == MemorySubjectScope.third_party
    assert fact.user_asserted and fact.visibility == 'private'
    assert fact.evidence[0].source_type == 'explicit_user_statement'
    assert fact.evidence[0].source_id == 'person:alex'
    if mode == WriterMode.ledger:
        assert fact.ledger_schema_version == 'knowledge_ledger.v1'
        assert fact.write_reason == LedgerWriteReason.direct_user_statement
    else:
        assert fact.ledger_schema_version is None
        assert is_pending_required_processing(fact)
    assert db.rows[CONTROL]['writer_mode'] == mode.value


def test_compatibility_correction_promotes_through_required_intake(http, db, monkeypatch):
    set_mode(db, WriterMode.compatibility)
    monkeypatch.setenv('MEMORY_REQUIRED_INTAKE_ENABLED', 'true')
    monkeypatch.setattr(
        required_intake,
        'normalize',
        lambda item, **kwargs: ProcessedRequiredMemory(
            content=item.content,
            subject_entity_id=item.subject_entity_id,
            predicate='works_in',
            arguments={'field': 'design'},
        ),
    )

    assert http.post(URL, json={'text': TEXT}).status_code == 204
    (submitted,) = facts(db)
    assert complete_required_memory_item(
        UID, submitted, db_client=db, now=datetime.now(timezone.utc), run_id='correction-intake'
    )
    (promoted,) = facts(db)
    assert promoted.memory_id == submitted.memory_id
    assert promoted.tier == MemoryLayer.long_term
    assert promoted.expires_at is None
    assert promoted.content == TEXT
    assert promoted.subject_entity_id == 'person:alex'
    assert promoted.promotion['admission_receipt']


@pytest.mark.parametrize('mode', [WriterMode.transitioning_to_ledger, WriterMode.transitioning_to_compatibility])
def test_correction_rejected_during_transition(http, db, mode):
    set_mode(db, mode)
    response = http.post(URL, json={'text': TEXT})
    assert response.status_code == 503
    assert response.json() == {'detail': 'entity_correction_writer_unavailable'}
    assert not facts(db)


def test_unknown_writer_mode_fails_closed(http, db):
    set_mode(db, WriterMode.compatibility)
    db.rows[CONTROL]['writer_mode'] = 'future_mode'
    response = http.post(URL, json={'text': TEXT})
    assert response.status_code == 503
    assert response.json() == {'detail': 'entity_correction_writer_unavailable'}
    assert not facts(db)


@pytest.mark.parametrize('mode', [WriterMode.compatibility, WriterMode.ledger])
def test_mode_switch_before_apply_rejects_stale_writer(http, db, monkeypatch, mode):
    set_mode(db, mode)
    apply_patch = canonical_memory_adapter.apply_direct_user_long_term_patch_firestore

    def switch_mode(**kwargs):
        set_mode(db, WriterMode.ledger if mode == WriterMode.compatibility else WriterMode.compatibility)
        return apply_patch(**kwargs)

    monkeypatch.setattr(canonical_memory_adapter, 'apply_direct_user_long_term_patch_firestore', switch_mode)
    response = http.post(URL, json={'text': TEXT})
    assert response.status_code == 503
    assert response.json() == {'detail': 'entity_correction_writer_unavailable'}
    assert not facts(db)


def test_unrelated_invalid_patch_is_not_a_writer_rejection(http, db, monkeypatch):
    def fail(*args):
        raise RuntimeError(f'canonical write failed: {ApplyStatus.invalid_patch} (invalid evidence)')

    monkeypatch.setattr(entity_pages, 'save_user_fact', fail)
    with pytest.raises(RuntimeError, match='invalid evidence'):
        http.post(URL, json={'text': TEXT})


def test_compatibility_spelling_retry_preserves_action_and_predicate(db):
    def save():
        return entity_pages.save_user_fact(
            UID, 'vocabulary:term', 'URL', action_id='review:term', predicate='vocabulary'
        )

    memory_id = save()
    assert save() == memory_id
    (fact,) = facts(db)
    assert fact.memory_id == memory_id
    assert fact.predicate == 'vocabulary'
