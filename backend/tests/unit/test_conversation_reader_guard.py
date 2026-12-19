"""The reader registry uses repository paths for every discovered operation."""

from scripts import check_conversation_readers as guard


def test_nested_reader_uses_exact_registry_keys(tmp_path, capsys):
    module = 'backend/utils/nested/reader.py'
    path = tmp_path / module
    path.parent.mkdir(parents=True)
    path.write_text(
        "from database.conversations import get_conversation as read_one\n"
        "def read(db, uid, cid):\n"
        "    read_one(uid, cid)\n"
        "    db.get_conversation(uid, cid)\n"
        "    db.collection('conversations')\n"
        "    return db.document(f'users/{uid}/conversations/{cid}').get()\n",
        encoding='utf-8',
    )
    registry = {
        f'{module}:{operation}': {'policy': 'conversations', 'reason': 'Test reader'}
        for operation in ('read_one', 'get_conversation', 'collection', 'document_path')
    }
    assert {f'{name}:{op}' for name, op, _ in guard.references(tmp_path)} == set(registry)
    assert guard.check(registry, root=tmp_path) == 0
    del registry[f'{module}:get_conversation']
    assert guard.check(registry, root=tmp_path) == 1
    assert f'{module}:4 unclassified get_conversation' in capsys.readouterr().out
