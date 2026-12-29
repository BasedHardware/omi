from datetime import datetime, timedelta, timezone

from database import recording_facts
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore


def test_facts_are_content_free_immutable_siblings(monkeypatch):
    db = StrictFirestore()
    ref = db.document('users/owner/conversations/c')
    tx = db.transaction()
    monkeypatch.delenv('GO_RECORDING_SHADOW', raising=False)
    recording_facts.emit(tx, ref, 'open')
    assert not tx.has_written
    monkeypatch.setenv('GO_RECORDING_SHADOW', 'true')
    before = datetime.now(timezone.utc)
    tx.create(ref, {'private': 'never in the outbox'})
    recording_facts.emit(tx, ref, 'open', origin_id='capture')
    recording_facts.project(tx, ref, {'transcript_segments': ['synthetic']})
    recording_facts.summary(tx, ref, ('noted', 'done'))
    recording_facts.summary(tx, ref, ())
    facts = [(key, row) for key, row in tx.creates if key != ref.path]
    assert [row['state'] for _, row in facts] == ['open', 'words_saved', 'visible']
    assert len(set(key for key, _ in facts)) == 3
    for key, row in facts:
        assert key[:-1] == ('users', 'owner', 'recording_facts')
        assert row['conversation_id'] == 'c'
        assert set(row) == {'conversation_id', 'origin_id', 'state', 'expires_at', 'engine'}
        assert before <= row['expires_at'] - timedelta(days=7) <= datetime.now(timezone.utc)
