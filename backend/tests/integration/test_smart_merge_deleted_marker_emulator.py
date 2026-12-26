"""A finished conversation is never folded into, or out of, one the user deleted, on a real database.

A delete commits the marker `users/{uid}/deleted_conversations/{id}` first. If it stops there, the row looks
live, and a merge would move live speech into a conversation nobody can see, or deleted speech into a live one.

Run: firebase emulators:exec --only firestore --project demo-smart-merge-deleted \\
     "cd backend && GOOGLE_CLOUD_PROJECT=demo-smart-merge-deleted ENCRYPTION_SECRET=<32 characters or more> \\
      .venv/bin/python -m pytest tests/integration/test_smart_merge_deleted_marker_emulator.py"
"""

import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import _client, conversations as conversations_db, smart_merge as merge_db
from utils.conversations import merge_before_processing, smart_merge
from utils.conversations.factory import deserialize_conversation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.enrichment.admission import ConversationAbsorbed

T0 = datetime(2026, 12, 1, 18, tzinfo=timezone.utc)
EARLIER, NEWER = 'synthetic-earlier', 'synthetic-newer'
BOTH = (EARLIER, NEWER)


class Pair:
    """Two finished halves of one occasion, five minutes apart, and a model that calls them the same."""

    def __init__(self, user):
        self.user, self.uid = user, user.id
        self.asked = 0
        self.on_ask = lambda: None
        self.add(EARLIER, 0, status='completed', structured={'title': 'Earlier', 'overview': 'Synthetic'})
        self.add(NEWER, 15, status='processing', structured={})

    def add(self, cid, minute, **fields):
        start = T0 + timedelta(minutes=minute)
        words = ' '.join(['synthetic'] * 20)
        row = {
            'id': cid,
            'source': 'omi',
            'client_device_id': 'pendant',
            'discarded': False,
            'language': 'en',
            'created_at': start,
            'started_at': start,
            'finished_at': start + timedelta(minutes=10),
            'transcript_segments': [
                {'id': f'{cid}-{i}', 'text': words, 'speaker': 'SPEAKER_00', 'is_user': True, 'start': s, 'end': s + 60}
                for i, s in enumerate((0, 540))
            ],
            **fields,
        }
        self.row(cid).set(conversations_db.encode_conversation_for_write(self.uid, row, 'standard'))

    def row(self, cid):
        return self.user.collection('conversations').document(cid)

    def stored(self):
        return {cid: self.row(cid).get().to_dict() for cid in BOTH}

    def speech(self):
        return {cid: self.read(cid)['transcript_segments'] for cid in BOTH}

    def read(self, cid):
        return conversations_db.get_conversation(self.uid, cid)

    def mark_deleted(self, cid):
        self.user.collection('deleted_conversations').document(cid).set({'conversation_id': cid})

    def ask(self, *_args, **_kwargs):
        self.asked += 1
        self.on_ask()
        return SimpleNamespace(noul=lambda _name: 0.9)

    def finish(self):
        """What the newer half meets right before its notes. Returning means: write its own notes."""
        merge_before_processing.before_notes(
            self.uid, deserialize_conversation(self.read(NEWER)), ProcessingTrigger.CAPTURE_END
        )


@pytest.fixture
def pair(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'):
        pytest.skip('requires a loopback Firestore emulator')
    monkeypatch.setenv('CONVERSATION_SMART_MERGE_MODE', 'merge')
    monkeypatch.delenv('CONVERSATION_MERGE_BEFORE_PROCESSING', raising=False)
    client = _client.get_firestore_client()
    user = client.collection('users').document('smart-merge-deleted-' + uuid4().hex[:12])
    user.set({'time_zone': 'UTC', 'data_protection_level': 'standard'})
    halves = Pair(user)
    monkeypatch.setattr(smart_merge, 'ask_jev', halves.ask)
    # After the commit: storage, vectors and a new summary. The merge itself is what is under test.
    monkeypatch.setattr(smart_merge, 'finish_absorb', lambda *a, **k: None)
    try:
        yield halves
    finally:
        client.recursive_delete(user)


def assert_apart(pair, speech):
    rows = pair.stored()
    assert pair.speech() == speech
    assert not rows[EARLIER].get('smart_merge') and not rows[EARLIER].get('sync_merged_from')
    assert not rows[NEWER].get('deleted') and not rows[NEWER].get('sync_merged_into')


def test_two_live_halves_still_merge(pair):
    speech = pair.speech()
    with pytest.raises(ConversationAbsorbed) as absorbed:
        pair.finish()
    rows = pair.stored()
    assert absorbed.value.canonical_id == EARLIER and pair.asked == 1
    assert rows[NEWER]['deleted'] and rows[NEWER]['sync_merged_into'] == EARLIER
    assert rows[EARLIER]['sync_merged_from'] == [NEWER]
    assert len(pair.speech()[EARLIER]) == len(speech[EARLIER]) + len(speech[NEWER])


@pytest.mark.parametrize('deleted', BOTH)
def test_a_half_already_deleted_is_left_alone_and_its_speech_goes_nowhere(pair, deleted):
    before, speech = pair.stored(), pair.speech()
    pair.mark_deleted(deleted)
    pair.finish()
    assert_apart(pair, speech)
    assert pair.stored() == before and pair.asked == 0


@pytest.mark.parametrize('deleted', BOTH)
def test_a_half_deleted_while_the_merge_is_decided_is_refused_at_the_commit(pair, deleted):
    speech = pair.speech()
    pair.on_ask = lambda: pair.mark_deleted(deleted)
    pair.finish()
    assert pair.asked == 1
    assert_apart(pair, speech)
    assert pair.stored()[NEWER]['smart_merge_decision']['decision'] == 'kept'


@pytest.mark.parametrize(
    'reader',
    [(smart_merge, 'deleted_ids'), (merge_db, 'require_conversation_not_tombstoned')],
    ids=['decide', 'commit'],
)
def test_an_unreadable_marker_means_no_merge_now_and_a_retry_merges(pair, reader):
    speech = pair.speech()
    with pytest.MonkeyPatch.context() as outage:
        outage.setattr(*reader, Mock(side_effect=ServiceUnavailable('synthetic')))
        pair.finish()
    assert_apart(pair, speech)
    with pytest.raises(ConversationAbsorbed):
        pair.finish()


def test_a_replayed_merge_still_finishes_after_the_joined_conversation_is_deleted(pair, monkeypatch):
    # The speech moved before the delete. "Rejected" here would send the donor, now a redirect, to write notes.
    absorb = Mock(side_effect=merge_db.absorb_conversation)
    monkeypatch.setattr(merge_db, 'absorb_conversation', absorb)
    with pytest.raises(ConversationAbsorbed):
        pair.finish()
    pair.mark_deleted(EARLIER)
    merged = pair.stored()
    again = merge_db.absorb_conversation(*absorb.call_args.args, **absorb.call_args.kwargs)
    assert again.outcome == 'already_absorbed'
    assert pair.stored() == merged
