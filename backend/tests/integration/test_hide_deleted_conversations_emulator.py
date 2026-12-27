"""The script that hides rows with a tombstone and no flag, on a real Firestore.

    firebase emulators:exec --only firestore --project demo-hide-deleted \
      "PYTHONPATH=backend backend/.venv/bin/pytest -q \
      backend/tests/integration/test_hide_deleted_conversations_emulator.py"
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import pytest

PROJECT_ID = os.environ.setdefault('GOOGLE_CLOUD_PROJECT', 'demo-hide-deleted')
os.environ.setdefault('GCLOUD_PROJECT', PROJECT_ID)
os.environ.setdefault('FIREBASE_PROJECT_ID', PROJECT_ID)

from database._client import get_firestore_client  # noqa: E402
from scripts import hide_deleted_conversations as repair  # noqa: E402

LIVE = [('a', 'conv-1'), ('a', 'conv-2'), ('b', 'conv-3'), ('c', 'conv-4'), ('c', 'conv-5')]


@pytest.fixture
def client(monkeypatch):
    hostname = urlparse(f"//{(os.environ.get('FIRESTORE_EMULATOR_HOST') or '').strip()}").hostname
    if hostname not in {'127.0.0.1', 'localhost', '::1'}:
        pytest.fail('FIRESTORE_EMULATOR_HOST must point to a loopback Firestore emulator')
    monkeypatch.setattr(repair, 'APPLY_READY', True)
    monkeypatch.setattr(repair, 'PAGE', 2)
    monkeypatch.setattr(repair.time, 'sleep', lambda _seconds: None)
    client = get_firestore_client()

    def put(uid, collection, cid, data):
        client.document(f'users/{uid}/{collection}/{cid}').set(data)

    for uid, cid in LIVE:
        put(uid, 'conversations', cid, {'title': 'invented', 'status': 'completed'})
        put(uid, 'deleted_conversations', cid, {'conversation_id': cid})
    put('b', 'conversations', 'hidden', {'deleted': True})
    put('b', 'deleted_conversations', 'hidden', {'conversation_id': 'hidden'})
    put('b', 'deleted_conversations', 'gone', {'conversation_id': 'gone'})
    put('b', 'conversations', 'kept', {'title': 'invented'})
    yield client
    client.recursive_delete(client.collection('users'))


def rows(client):
    # The client stamps every write that changes a list with a new version.
    return {
        snap.reference.path: {key: value for key, value in snap.to_dict().items() if key != 'home_source_version'}
        for snap in client.collection_group('conversations').stream()
    }


def run(capsys, *argv):
    code = repair.main(list(argv))
    out = capsys.readouterr().out
    assert not any(cid in out for _uid, cid in LIVE)
    return code, json.loads(out)


def test_dry_run_counts_and_writes_nothing(client, capsys):
    before = rows(client)
    code, counts = run(capsys)
    assert code == 0 and counts['complete'] is True
    assert (counts['tombstones'], counts['to_hide'], counts['already_hidden'], counts['gone']) == (7, 5, 1, 1)
    assert rows(client) == before


def test_apply_hides_only_deleted_rows_and_keeps_their_content(client, capsys):
    code, counts = run(capsys, '--apply')
    assert (code, counts['hidden']) == (0, 5)
    after = rows(client)
    for uid, cid in LIVE:
        assert after[f'users/{uid}/conversations/{cid}'] == {
            'title': 'invented',
            'status': 'completed',
            'deleted': True,
        }
    assert after['users/b/conversations/kept'] == {'title': 'invented'}
    assert 'users/b/conversations/gone' not in after
    owed = {
        (snap.reference.parent.parent.id, snap.id)
        for snap in client.collection_group('deleted_conversations').stream()
        if snap.to_dict().get('erase_owed') is True
    }
    assert owed == set(LIVE)
    assert run(capsys)[1].get('to_hide', 0) == 0


def test_a_row_newer_than_its_tombstone_is_left_alone(client, capsys):
    deleted_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    for cid, offset in (('earlier', -1), ('later', 1)):
        row = {'title': 'invented', 'created_at': deleted_at + timedelta(minutes=offset)}
        client.document(f'users/d/conversations/{cid}').set(row)
        client.document(f'users/d/deleted_conversations/{cid}').set({'deleted_at': deleted_at})
    dry = run(capsys)[1]
    assert (dry['to_hide'], dry['newer']) == (6, 1)
    counts = run(capsys, '--apply')[1]
    assert (counts['hidden'], counts['newer']) == (6, 1)
    owed = {
        cid: client.document(f'users/d/deleted_conversations/{cid}').get().to_dict() for cid in ('earlier', 'later')
    }
    assert owed['earlier']['erase_owed'] is True and 'erase_owed' not in owed['later']
    later = client.document('users/d/conversations/later').get().to_dict()
    assert 'deleted' not in later and later['title'] == 'invented'


def test_a_stopped_run_resumes_from_its_checkpoint(client, capsys, tmp_path):
    checkpoint = tmp_path / 'position.json'
    argv = ['--apply', '--checkpoint', str(checkpoint)]
    code, counts = run(capsys, *argv, '--limit', '4')
    assert code == 0 and counts['complete'] is False and counts['tombstones'] == 4
    assert checkpoint.stat().st_mode & 0o777 == 0o600
    assert repair.main(['--checkpoint', str(checkpoint)]) == 2  # a dry run may not use an apply position
    capsys.readouterr()

    code, counts = run(capsys, *argv)
    assert code == 0 and counts['complete'] is True
    assert (counts['tombstones'], counts['hidden']) == (7, 5)
    assert not checkpoint.exists()


def test_a_row_that_changed_since_the_scan_is_left_alone(client, capsys, monkeypatch):
    original = repair._hide

    def tombstone_removed_first(db, tombstone_ref, conversation_ref):
        tombstone_ref.delete()
        return original(db, tombstone_ref, conversation_ref)

    monkeypatch.setattr(repair, '_hide', tombstone_removed_first)
    assert run(capsys, '--apply')[1]['changed'] == 5
    assert not any(row.get('deleted') for path, row in rows(client).items() if not path.endswith('/hidden'))
