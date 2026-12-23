from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import NotFound

import database.memories as memories_module


class _FakeDb:
    def __init__(self, memory_ref):
        self.memory_ref = memory_ref

    def collection(self, _name):
        return self

    def document(self, _name):
        return self

    def update(self, payload):
        return self.memory_ref.update(payload)


@pytest.fixture
def patch_memories(monkeypatch):
    """Wire ``database.memories`` to a fake db rooted at ``memory_ref``.

    ``database.memories`` imports cleanly now (``db`` is a lazy proxy, no import-time
    side effects), so the sanctioned seam is ``monkeypatch.setattr`` on the module
    attributes rather than ``sys.modules`` mutation. See backend/docs/test_isolation.md.
    """

    def _configure(memory_ref):
        fake_db = _FakeDb(memory_ref)
        monkeypatch.setattr(memories_module, 'get_firestore_client', lambda: fake_db)
        return memories_module

    return _configure


def test_set_memory_kg_extracted_missing_doc_is_idempotent(caplog, patch_memories):
    memory_ref = MagicMock()
    memory_ref.update.side_effect = NotFound('No document to update: users/u/memories/m')
    memories = patch_memories(memory_ref)

    assert memories.set_memory_kg_extracted('uid-abc', 'memory-1') is None

    memory_ref.update.assert_called_once_with({'kg_extracted': True})
    assert 'memory-1' not in caplog.text
    assert 'No document to update' not in caplog.text
