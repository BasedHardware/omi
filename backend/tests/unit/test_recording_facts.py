from datetime import datetime, timedelta, timezone

from database import recording_facts
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


def test_facts_are_content_free_immutable_siblings(monkeypatch):
    db = StrictFirestore()
    ref = db.document('users/owner/conversations/c')
    tx = db.transaction()
    monkeypatch.setenv('GO_RECORDING_SHADOW', 'false')
    recording_facts.emit(tx, ref, 'open')
    assert not tx.has_written
    monkeypatch.delenv('GO_RECORDING_SHADOW', raising=False)
    before = datetime.now(timezone.utc)
    tx.create(ref, {'private': 'never in the outbox'})
    recording_facts.emit(tx, ref, 'open', origin_id='capture')
    recording_facts.project(tx, ref, {'transcript_segments': ['synthetic']}, 'builder', 1, 450)
    recording_facts.summary(tx, ref.parent.parent, ref.id, ('noted', 'done'))
    recording_facts.summary(tx, ref.parent.parent, ref.id, ())
    facts = [(key, row) for key, row in tx.creates if key != ref.path]
    assert [row['state'] for _, row in facts] == ['open', 'words_saved', 'visible']
    assert len(set(key for key, _ in facts)) == 3
    for key, row in facts:
        assert key[:-1] == ('users', 'owner', 'recording_facts')
        assert row['conversation_id'] == 'c'
        assert set(row) == {'conversation_id', 'origin_id', 'state', 'expires_at', 'engine'}
        assert before <= row['expires_at'] - timedelta(days=7) <= datetime.now(timezone.utc)


def test_sibling_delete_pages_and_preserves_other_spans_and_owners():
    db = StrictFirestore({('users', 'a', 'pipeline_ledger', 'target'): {'state': 'open'}})
    for i in range(101):
        db.rows['users', 'a', 'recording_facts', str(i)] = {'conversation_id': 'target'}
    survivors = {
        ('users', 'a', 'recording_facts', 'sibling'): {'conversation_id': 'other'},
        ('users', 'b', 'recording_facts', 'sibling'): {'conversation_id': 'target'},
    }
    db.rows.update(survivors)
    for _ in range(2):
        recording_facts.delete_for_conversation('a', 'target', firestore_client=db)
        assert db.rows == survivors


def test_sibling_delete_enforces_legal_hold_for_user_delete_but_permits_merge():
    import pytest

    from database import legal_holds

    held = {
        ('legal_holds', 'a'): {
            'active': True,
            'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION,
            'issuer': 'legal_hold_service',
        },
        ('users', 'a', 'pipeline_ledger', 'target'): {'state': 'open'},
        ('users', 'a', 'recording_facts', 'f1'): {'conversation_id': 'target'},
    }
    db = StrictFirestore(dict(held))
    with pytest.raises(legal_holds.LegalHoldActive):
        recording_facts.delete_for_conversation('a', 'target', firestore_client=db)
    assert ('users', 'a', 'pipeline_ledger', 'target') in db.rows
    assert ('users', 'a', 'recording_facts', 'f1') in db.rows

    recording_facts.delete_for_conversation('a', 'target', firestore_client=db, enforce_legal_hold=False)
    assert ('users', 'a', 'pipeline_ledger', 'target') not in db.rows
    assert ('users', 'a', 'recording_facts', 'f1') not in db.rows


def test_only_live_capture_needs_a_fact_during_large_rebuilds(monkeypatch):
    monkeypatch.delenv('GO_RECORDING_SHADOW', raising=False)
    db = StrictFirestore()
    tx = db.transaction()
    ref = db.document('users/owner/conversations/c')
    row = {'status': 'completed', 'transcript_segments': ['synthetic']}
    recording_facts.project(tx, ref, row, 'backfill', 1, 450)
    recording_facts.project(tx, ref, row, 'builder', 51, 450)
    assert not tx.has_written
    recording_facts.project(tx, ref, row, 'builder', 50, 450)
    recording_facts.project(tx, ref, {**row, 'status': 'in_progress'}, 'builder', 300, 450)
    assert len(tx.creates) == 2


def test_project_skips_unchanged_projected_state_across_streaming_commits(monkeypatch):
    monkeypatch.delenv('GO_RECORDING_SHADOW', raising=False)
    db = StrictFirestore()
    ref = db.document('users/owner/conversations/c')
    tx = db.transaction()

    empty_row = {'status': 'in_progress', 'transcript_segments': []}
    words_row = {'status': 'in_progress', 'transcript_segments': [{'text': 'hello'}]}
    more_words_row = {'status': 'in_progress', 'transcript_segments': [{'text': 'hello'}, {'text': 'world'}]}
    visible_row = {
        'status': 'completed',
        'transcript_segments': [{'text': 'hello'}, {'text': 'world'}],
        'structured': {'overview': 'Synthetic summary'},
    }
    reprojected_visible = {**visible_row, 'transcript_parts_present': True}

    # Initial words transition emits once.
    recording_facts.project(tx, ref, words_row, 'builder', 1, 450, previous=empty_row)
    # Subsequent streaming flushes in words_saved emit nothing.
    recording_facts.project(tx, ref, more_words_row, 'builder', 1, 450, previous=words_row)
    # Transition from words_saved -> visible emits once.
    recording_facts.project(tx, ref, visible_row, 'builder', 1, 450, previous=more_words_row)
    # Re-projecting an already-visible conversation emits nothing.
    recording_facts.project(tx, ref, reprojected_visible, 'builder', 1, 450, previous=visible_row)
    # Reopening a visible row back to words_saved emits again.
    recording_facts.project(tx, ref, more_words_row, 'builder', 1, 450, previous=visible_row)

    assert [row['state'] for _, row in tx.creates] == ['words_saved', 'visible', 'words_saved']


def test_project_emits_words_saved_on_completion_after_shadow_enablement(monkeypatch):
    db = StrictFirestore()
    ref = db.document('users/owner/conversations/c')
    tx = db.transaction()

    in_progress_words = {'status': 'in_progress', 'transcript_segments': [{'text': 'hello'}]}
    more_in_progress = {'status': 'in_progress', 'transcript_segments': [{'text': 'hello'}, {'text': 'world'}]}
    completed_no_notes = {'status': 'completed', 'transcript_segments': [{'text': 'hello'}, {'text': 'world'}]}
    completed_reprojected = {**completed_no_notes, 'transcript_parts_present': True}

    # Initial in_progress words landed while GO_RECORDING_SHADOW was off.
    monkeypatch.setenv('GO_RECORDING_SHADOW', 'false')
    recording_facts.project(tx, ref, in_progress_words, 'builder', 1, 450, previous={})
    assert not tx.creates

    # Shadow turns on: another in_progress flush stays suppressed, but completion
    # without notes still emits words_saved once so the Go shadow receives it.
    monkeypatch.delenv('GO_RECORDING_SHADOW', raising=False)
    recording_facts.project(tx, ref, more_in_progress, 'builder', 1, 450, previous=in_progress_words)
    assert not tx.creates
    recording_facts.project(tx, ref, completed_no_notes, 'builder', 1, 450, previous=more_in_progress)
    recording_facts.project(tx, ref, completed_reprojected, 'builder', 1, 450, previous=completed_no_notes)
    assert [row['state'] for _, row in tx.creates] == ['words_saved']


def test_recording_expiry_is_release_owned_and_separate_from_index_config():
    from database.firestore_index_registry import firebase_index_manifest
    from scripts.batch_pipeline_ttl import POLICY, ttl_resources

    policy = POLICY.with_name('recording-facts-retention.json')
    assert ttl_resources('demo-synthetic', 'synthetic-db', policy_path=policy) == [
        'projects/demo-synthetic/databases/synthetic-db/collectionGroups/recording_facts/fields/expires_at'
    ]
    assert [f for f in firebase_index_manifest()['fieldOverrides'] if f['collectionGroup'] == 'recording_facts'] == [
        {'collectionGroup': 'recording_facts', 'fieldPath': 'expires_at', 'indexes': []}
    ]
