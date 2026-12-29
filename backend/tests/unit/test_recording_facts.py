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


def test_sibling_delete_pages_and_preserves_other_spans_and_owners():
    class Batch:
        def __init__(self):
            self.paths = []

        def delete(self, ref):
            self.paths.append(ref.path)

        def commit(self):
            assert 0 < len(self.paths) <= 100
            for path in self.paths:
                del db.rows[path]

    class Client(StrictFirestore):
        batch = Batch

    db = Client()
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
