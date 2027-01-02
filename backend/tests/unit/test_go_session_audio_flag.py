"""Nothing turns a Go upload's missing cloud sync flag into an explicit off, and what that means for its player."""

from datetime import datetime, timedelta, timezone
import pytest

from database import conversations as db
from tests.unit.test_go_session_audio import CID, START, UID, _card, save, world  # noqa: F401
from tests.unit.test_go_session_audio_survivors import GO, OFF, ON, listed  # noqa: F401
from tests.unit.test_summary_persistence import writer  # noqa: F401
from tests.unit.test_reliability_experiment_end_record import end
from models.conversation import Conversation
from utils.conversations.process_conversation import _normal_persist_payload
from utils.conversations.v3 import end_record, silent_finish

NAMED = {'sync_batch_session_id': 'other'}  # Go names a row it creates after its session.
PERSIST = db.persist_processing_result_with_lifecycle


def _summary(row):
    """The whole-model write of a processor that read ``row``."""
    conversation = Conversation(**{**row, 'structured': {'title': 'Planning the garden', 'overview': 'We chose.'}})
    return _normal_persist_payload(conversation, clear_terminal_marker=False)


@pytest.mark.parametrize('masked', ['true', 'false'])
@pytest.mark.parametrize('stored', [None, True, False])
def test_a_summary_never_writes_cloud_sync_off(writer, monkeypatch, stored, masked):
    monkeypatch.setattr(db, 'masked_writes_enabled', lambda: masked == 'true')
    snapshot = {**writer.document, 'created_at': None, 'started_at': None, 'finished_at': None}
    snapshot['created_at'] = '2026-12-23T00:00:00Z'
    if stored is not None:
        writer.document['private_cloud_sync_enabled'] = stored
    assert PERSIST('u', _summary(snapshot))
    expected = {'private_cloud_sync_enabled': stored} if stored is False else {}
    written = {k: v for k, v in writer.commits[-1].items() if k == 'private_cloud_sync_enabled'}
    assert written in ({}, expected)  # A masked write also leaves out an unchanged False.


@pytest.mark.parametrize('summary', ['before the save', 'after the save', 'read before and written after the save'])
def test_a_summary_and_a_save_in_any_order_leave_a_player(listed, monkeypatch, summary):
    row = listed.row
    row.pop('private_cloud_sync_enabled')
    row.update(created_at=row['started_at'], finished_at=row['started_at'] + timedelta(seconds=20))
    monkeypatch.setattr(db, 'db', listed.client)
    for name in (
        'invalidate_people_stats_cache',
        '_sync_conversation_search_index',
        'stop_quiet_check_for_conversation',
    ):
        monkeypatch.setattr(db, name, lambda *_a, **_k: None)

    def read():
        return db.prepare_conversation_for_read(dict(row), UID)

    snapshot = read()
    if summary == 'before the save':
        assert PERSIST(UID, _summary(snapshot))
        assert 'private_cloud_sync_enabled' not in row
    assert save() == {'stored': 2, 'saved': 1}
    if summary != 'before the save':
        assert PERSIST(UID, _summary(read() if summary == 'after the save' else snapshot))
    assert row['structured']['overview'] == 'We chose.'
    assert row['private_cloud_sync_enabled'] is True
    assert row['audio_files'][0]['chunk_timestamps'] == [START, START + 10]


@pytest.mark.parametrize(
    'other, corrected',
    [(GO, False), (NAMED, True), (ON, True), (GO | OFF, False), ({}, False), (None, False), ('merge', False)],
)
def test_a_v3_card_is_corrected_only_if_every_recording_allows_it(world, other, corrected):
    row = world.row
    row.update(recording=True, source='omi', finished_at=row['started_at'] + timedelta(seconds=20))
    row['v3_speech_landed_at'] = datetime.now(timezone.utc)  # An older one is listed without a wake.
    row.pop('private_cloud_sync_enabled')
    card = {**_card(row), 'v3_recording_ids': [CID, 'other']}
    row['claims'] = [{'conversation_id': card['id'], **span} for span in card.pop('_v3_claims')[CID]]
    if other == 'merge':
        card.update(OFF, external_data={'merge_metadata': {'source_conversation_ids': ['a', 'b']}})
        other = ON
    if other is not None:
        world.client.rows[('users', UID, 'conversations', 'other')] = {'id': 'other', **other}
    path = ('users', UID, 'conversations', card['id'])
    world.client.rows[path] = card
    assert save() == {'stored': 2, 'saved': 1}
    assert row['private_cloud_sync_enabled'] is True
    assert (world.client.rows[path].get('private_cloud_sync_enabled') is True) is corrected


@pytest.mark.parametrize('stored', [{}, ON, OFF])
def test_v3_cards_keep_a_missing_flag_missing(world, stored):
    row = world.row
    row.update(recording=True, source='omi', finished_at=row['started_at'] + timedelta(seconds=20))
    row.pop('private_cloud_sync_enabled')
    row.update(stored)
    flag = lambda card: {k: v for k, v in card.items() if k == 'private_cloud_sync_enabled'}
    assert flag(_card(row)) == stored
    recording = {**row, 'v3_manual_end': True}
    (ended,) = end_record.rows(UID, [end(recording=recording)], [], {})
    (silent,) = silent_finish.rows_for_sources(UID, {CID: {**recording, 'transcript_segments': []}}, {}, [])
    assert flag(ended) == flag(silent) == stored
