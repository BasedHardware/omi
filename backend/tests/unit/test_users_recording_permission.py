from routers import users


def test_delete_permission_revokes_before_deleting_recordings(monkeypatch):
    calls = []
    monkeypatch.setattr(users, 'set_user_store_recording_permission', lambda uid, value: calls.append((uid, value)))
    monkeypatch.setattr(users, 'delete_all_conversation_recordings', lambda uid: calls.append(uid))
    assert users.delete_permission_and_recordings('test') == {'status': 'ok'}
    assert calls == [('test', False), 'test']
