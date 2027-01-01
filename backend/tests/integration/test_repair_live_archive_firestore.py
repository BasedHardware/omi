"""The live-archive repair on real Firestore: claim, write, settle, undo and purge (SCA-10898).

The commit hook adds Home fields to every conversation write, so an in-memory store can't show whether
settle and undo recognise the repair's own rows. Storage and the paid calls are stubbed.
"""

from collections import Counter
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import _client, audio_timeline
from database.home_feed_fields import COMMIT_STAMPED_FIELDS, LIST_TRANSCRIPT, LIST_TRANSCRIPT_SOURCE_VERSION
from scripts import repair_live_archive as tool
from tests.unit.fixtures.live_archive_repair import CARD, DB, JOB, LEDGER, ROW, START, blob, failed_card, word

pytestmark = pytest.mark.integration


@pytest.fixture
def repair(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required; no cloud fallback')
    client = firestore.Client(project=f'demo-repair-{os.urandom(5).hex()}', credentials=AnonymousCredentials())
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)
    monkeypatch.setattr(tool, 'prepare', lambda *_: None)
    monkeypatch.setattr(tool, 'recognize', lambda *_: [word()])
    enqueue = Mock(return_value=True)
    monkeypatch.setattr(tool.quiet, 'check_summary_queues', lambda: None)
    monkeypatch.setattr(tool.quiet.triggers, 'enqueue_summary', enqueue)
    bucket = SimpleNamespace(list_blobs=lambda **_: [blob(0, 20)])
    mod, storage = SimpleNamespace(timeline=audio_timeline), SimpleNamespace(bucket=lambda _: bucket)

    def item():
        return tool.Recording(client, 'job', Counter(), Counter())

    def run(*, reapply=False):
        recording = item()
        recording.reapply_undone = reapply
        return recording.repair(mod, storage, True)

    return SimpleNamespace(
        item=item,
        enqueue=enqueue,
        get=lambda path: client.document(path).get().to_dict(),
        put=lambda path, data: client.document(path).set(data),
        run=run,
        purge=lambda: tool.Purge(client, 'job', Counter(), Counter()).finish(False, True),
    )


def content(row):
    return {k: v for k, v in row.items() if k not in COMMIT_STAMPED_FIELDS and k != tool.MARK}


@pytest.mark.parametrize('settle', [False, True])
def test_plain_recording(repair, settle):
    rows = DB().rows
    rows[ROW].update(
        id='rec',
        created_at=START,
        structured={'title': 'Original', 'overview': 'Kept notes'},
        transcript_segments=[word('existing', 12, 18)],
    )
    rows[ROW][LIST_TRANSCRIPT] = 'cached words'
    for path, data in rows.items():
        repair.put(path, data)
    before = repair.get(ROW)

    assert repair.run() == 'words'
    row = repair.get(ROW)
    assert row['home_source_version'] != before['home_source_version']
    assert not {LIST_TRANSCRIPT, LIST_TRANSCRIPT_SOURCE_VERSION} & row.keys()
    if settle:
        assert repair.item().finish(False, True) == 'notes_landed'
    assert repair.item().finish(True, True) == 'undone'
    assert content(repair.get(ROW)) == content(before)
    assert repair.purge() == 'purged'
    assert repair.get(LEDGER) is None


def test_purge_after_the_owner_deletes(repair):
    rows = DB().rows
    rows[ROW]['claims'] = [dict(conversation_id='card', start=START, end=rows[ROW]['finished_at'])]
    rows[CARD] = failed_card('card')
    for path, data in rows.items():
        repair.put(path, data)
    assert repair.run() == 'words'
    with pytest.raises(tool.Refused, match='not_settled'):
        repair.purge()
    assert repair.get(LEDGER)
    repair.put(CARD, {**repair.get(CARD), 'deleted': True})
    assert repair.purge() == 'purged'
    assert repair.get(LEDGER) is None and repair.get(CARD)['deleted']


def test_failed_conversation(repair):
    rows = DB().rows
    rows[ROW]['claims'] = [dict(conversation_id='card', start=START, end=rows[ROW]['finished_at'])]
    rows[CARD] = failed_card('card')
    for path, data in rows.items():
        repair.put(path, data)
    before = {path: repair.get(path) for path in (ROW, CARD, JOB)}

    assert repair.run() == 'words'
    assert repair.get(CARD)['v3_process_pending']
    repair.enqueue.assert_called_once_with('secret', repair.get(CARD), source='summary_handoff', user_ended=False)
    token = repair.get(ROW)[tool.MARK]['token']
    assert repair.item().summaries(True) == 'summaries_dispatched'
    assert repair.enqueue.call_count == 2
    assert repair.item().finish(False, True) == 'waiting'
    assert repair.item().finish(True, True) == 'undone'
    assert repair.run(reapply=True) == 'words'
    assert repair.get(ROW)[tool.MARK]['token'] != token
    assert repair.enqueue.call_count == 3
    assert repair.item().finish(True, True) == 'undone'
    assert {path: content(repair.get(path)) for path in before} == {path: content(row) for path, row in before.items()}


def test_an_owner_edit_blocks_undo(repair):
    rows = DB().rows
    rows[ROW].update(id='rec', created_at=START, structured={'title': 'Original', 'overview': 'Kept notes'})
    for path, data in rows.items():
        repair.put(path, data)
    assert repair.run() == 'words'
    repair.put(ROW, {**repair.get(ROW), 'structured': {'title': 'Mine', 'overview': 'Kept notes'}})
    with pytest.raises(tool.Refused, match='changed'):
        repair.item().finish(True, True)
