"""Listing saved sound is independent of building a conversation from its words."""

import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import struct
from types import SimpleNamespace
from unittest.mock import Mock
import zlib

import pytest

from database import conversations_v3_row_codec, conversations_v3_write_equality
from models.playback_spans import pack_audio_file, unpack_audio_file
from utils.firestore_document_size import estimate_firestore_document_bytes
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreSnapshot
from tests.unit.test_go_session_audio import CID, START, UID, _card, save, world as world
from utils.batch_pipeline import (
    go_session_audio,
    go_session_audio_listing as quiet,
    record_projection_rebuild as rebuild,
)
from utils.conversations.v3 import audio, outline, planner


def _path(cid):
    return ('users', UID, 'conversations', cid)


@pytest.fixture
def listing(world, monkeypatch):
    monkeypatch.setattr(
        StrictFirestoreSnapshot,
        'update_time',
        property(lambda s: (s.to_dict() or {}).get('_version', 1)),
        raising=False,
    )
    world.row.update(recording=True, source='omi', finished_at=world.row['started_at'] + timedelta(seconds=20))
    card = _card(world.row)
    world.row['claims'] = [{'conversation_id': card['id'], **span} for span in card.pop('_v3_claims')[CID]]
    world.client.rows[_path(card['id'])] = card
    world.cid = card['id']
    world.card = card
    world.file = {'id': 'file', 'chunk_timestamps': [START, START + 10], 'duration': 20.0}
    world.wake = Mock()

    def discover(*args, **kwargs):
        return world.row.get('audio_files', []), [], [SimpleNamespace(model_dump=lambda: world.file)], True

    monkeypatch.setattr(go_session_audio, 'persist_sync_playback', rebuild.persist_sync_playback)
    monkeypatch.setattr(rebuild, 'discover', discover)
    monkeypatch.setattr(rebuild, '_wake_v3', world.wake)
    return world


@pytest.mark.parametrize('missing', [False, True])
def test_old_save_only_lists_claimed_sound(listing, missing, monkeypatch):
    w = listing
    if not missing:
        w.row['v3_speech_landed_at'] = datetime.now(timezone.utc) - timedelta(hours=25)
    w.card.update(updated_at=w.card['started_at'], user_title='Mine', v3_notes_written=True, sync_content_revision=7)
    w.client.rows[('users', UID, 'tasks', 'task')] = {'conversation_id': w.cid}
    before = deepcopy(w.client.rows)
    assert save() == {'stored': 2, 'saved': 1}
    w.wake.assert_not_called()
    before[_path(CID)]['audio_files'] = [w.file]
    card = before[_path(w.cid)]
    later = _card(w.row, card)
    for field in ('audio_files', 'recording_pieces'):
        assert later[field]
        card[field] = later[field]
    assert w.client.rows == before
    assert not w.relisted
    monkeypatch.setattr(audio.conversations_db, 'get_conversation', lambda uid, cid: w.client.rows[_path(cid)])
    (part,) = audio.playback_snapshot(UID, w.card)['_v3_playback_parts']
    assert part['intervals'] == [(1.0, 12.0)]


def test_later_builder_needs_no_sound_write(listing):
    w = listing
    # The original commit stamps arrival_at once. Both encodings see that same stored stamp.
    w.card['arrival_at'] = w.card['started_at']
    save()
    assert w.card['recording_pieces']
    rebuilt = _card(w.row, w.card)
    patch = {field: rebuilt[field] for field in ('audio_files', 'recording_pieces')}
    assert conversations_v3_write_equality.same_patch(w.card, patch)
    # The builder compares encoded whole rows at commit, including both playback fields.
    stored = conversations_v3_row_codec.encode_row(UID, deepcopy(w.card), allow_offload=False)
    planned = conversations_v3_row_codec.encode_row(UID, rebuilt, w.card, allow_offload=False)
    assert conversations_v3_write_equality.same_conversation(UID, stored, planned)
    w.client.rewritten.clear()
    assert save() == {'saved': 1}
    assert _path(w.cid) not in w.client.rewritten
    w.wake.assert_not_called()


@pytest.mark.parametrize('clock', ['v3_speech_landed_at', 'v3_pending_since', 'repair'])
def test_recent_words_on_old_recording_still_wake(listing, clock):
    w = listing
    recent = datetime.now(timezone.utc) - timedelta(hours=1)
    if clock == 'repair':
        w.row.update(v3_speech_landed_at=w.row['started_at'], record_audio_partial={'applied_at': recent})
    else:
        w.row[clock] = recent
    assert save()['saved'] == 1
    w.wake.assert_called_once_with(UID, CID)
    assert w.row['audio_files'] and not w.card['audio_files']


def test_switch_off_stores_without_listing(listing, monkeypatch):
    w = listing
    monkeypatch.setenv(quiet.SWITCH, 'false')
    before = deepcopy(w.client.rows)
    assert save() == {'stored': 2, 'unlisted': 1}
    assert w.stored and w.client.rows == before and not w.relisted
    w.wake.assert_not_called()


def test_no_card_then_an_ordinary_build(listing):
    w = listing
    w.row.pop('claims')
    del w.client.rows[_path(w.cid)]
    before = deepcopy(w.client.rows)
    assert save()['saved'] == 1
    before[_path(CID)]['audio_files'] = [w.file]
    assert w.client.rows == before
    w.wake.assert_not_called()
    assert _card(w.row)['recording_pieces']


def test_two_cards_and_unpublished_words(listing):
    w = listing
    start = w.row['started_at']

    def span(cid, left, right):
        return {
            'conversation_id': cid,
            'start': start + timedelta(seconds=left),
            'end': start + timedelta(seconds=right),
        }

    w.row['claims'] = [span(w.cid, 1, 2), span('second', 11, 12)]
    w.card['transcript_segments'] = w.card['transcript_segments'][:1]
    second = {**w.card, 'id': 'second', 'transcript_segments': []}
    w.client.rows[_path('second')] = second
    before = deepcopy(w.client.rows)
    count = quiet.CARDS.labels('updated')._value.get()
    assert save()['saved'] == 1
    assert quiet.CARDS.labels('updated')._value.get() == count + 2
    for card, left in ((w.card, 1), (second, 11)):
        assert card['recording_pieces'] == [
            {'recording_id': CID, 'audio_file_id': 'file', 'start': left, 'end': left + 1}
        ]
        assert card['transcript_segments'] == before[_path(card['id'])]['transcript_segments']
    assert set(before) == set(w.client.rows)
    w.wake.assert_not_called()


def test_many_recordings_keep_their_sound_in_planner_order(listing):
    w = listing
    source = {**deepcopy(w.row), 'id': 'other', 'audio_files': [{**w.file, 'id': 'previous'}]}
    source['transcript_segments'] = [source['transcript_segments'][0]]
    w.row['transcript_segments'] = w.row['transcript_segments'][1:]
    recordings = {'other': source, CID: w.row}
    groups = outline.stretches(list(recordings.values()), w.row['started_at'] + timedelta(hours=1))
    entry = {'first_line': 1, 'kind': 'conversation', 'title': 'A', 'line': ''}
    window = planner.windows(groups, [[entry]])[0]
    card = planner.build(UID, window, recordings)
    for rid, spans in card.pop('_v3_claims').items():
        recordings[rid]['claims'] = [{'conversation_id': card['id'], **s} for s in spans]
    assert card['id'] == w.cid
    w.client.rows[_path('other')] = source
    w.client.rows[_path(w.cid)] = card
    prior = deepcopy(card)
    assert save()['saved'] == 1
    later = planner.build(UID, window, recordings, prior)
    assert [a['recording_file_id'] for a in card['audio_files']] == ['previous', 'file']
    for field in ('audio_files', 'recording_pieces'):
        assert card[field] == later[field]


def test_encrypted_card_keeps_its_bytes(listing):
    w = listing
    w.card.update(data_protection_level='enhanced')
    stored = conversations_v3_row_codec.encode_row(UID, w.card, allow_offload=False)
    assert isinstance(stored['transcript_segments'], str)
    w.client.rows[_path(w.cid)] = stored
    before = deepcopy(stored)
    assert save()['saved'] == 1
    assert stored['recording_pieces']
    assert stored == {**before, 'audio_files': stored['audio_files'], 'recording_pieces': stored['recording_pieces']}


def _during_card_read(w, monkeypatch, change):
    original = quiet.run_transactional

    def race(*args, **kwargs):
        change()
        return original(*args, **kwargs)

    monkeypatch.setattr(quiet, 'run_transactional', race)


def test_builder_commit_between_read_and_write_wins(listing, monkeypatch):
    w = listing
    newer = {**w.card, '_version': 2, 'structured': {'title': 'new'}, 'transcript_segments': [{'text': 'corrected'}]}
    count = quiet.CARDS.labels('changed')._value.get()
    with monkeypatch.context() as patch:
        _during_card_read(w, patch, lambda: w.card.update(deepcopy(newer)))
        with pytest.raises(go_session_audio.GoAdmissionUnavailable):
            save()
    assert w.card == newer
    assert quiet.CARDS.labels('changed')._value.get() == count + 1
    # The recording stays owed, and its next save lists the sound on the newer card.
    assert save()['saved'] == 1
    assert w.card['recording_pieces']
    assert w.card == {**newer, **{field: w.card[field] for field in ('audio_files', 'recording_pieces')}}
    w.wake.assert_not_called()


@pytest.mark.parametrize(
    'change,reason',
    [
        (lambda w: w.card.update(deleted=True), 'conversation_deleted'),
        (lambda w: w.client.rows.pop(_path(w.cid)), 'deleted'),
        (lambda w: w.client.rows.update({('users', UID, 'deleted_conversations', w.cid): {}}), 'conversation_deleted'),
        (lambda w: w.card.update(v3_claims_transferred_to='survivor'), 'transferred'),
        (lambda w: w.card.update(sync_merged_into='survivor'), 'merged'),
        (lambda w: w.card.update(v3_manual_cut_at=w.row['started_at']), 'cut'),
        (lambda w: w.row.update(deleted_spans=w.row['claims']), 'cut'),
        (lambda w: w.row.update(hidden=True), 'withheld'),
        (lambda w: w.row.update(pre_pairing_quarantined=True), 'withheld'),
        (lambda w: w.row.update(claims=[]), 'changed'),
        (lambda w: w.row.update(private_cloud_sync_enabled=False), 'storage_off'),
        (lambda w: w.card.update(private_cloud_sync_enabled=False), 'storage_off'),
        (lambda w: w.user.update(private_cloud_sync_enabled=False), 'storage_off'),
        (
            lambda w: w.client.rows.update(
                {('legal_holds', UID): {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': True}}
            ),
            'legal_hold',
        ),
    ],
)
def test_write_time_refusal(listing, monkeypatch, change, reason):
    w = listing
    _during_card_read(w, monkeypatch, lambda: change(w))
    count = quiet.CARDS.labels(reason)._value.get()
    save(last_try=True)
    assert _path(w.cid) not in w.client.rewritten
    assert quiet.CARDS.labels(reason)._value.get() == count + 1
    assert not w.relisted
    w.wake.assert_not_called()


def test_already_deleted_card_stays_deleted(listing):
    w = listing
    w.card['deleted'] = True
    save()
    assert _path(w.cid) not in w.client.rewritten
    w.wake.assert_not_called()


def test_card_over_limit_is_counted(listing, monkeypatch):
    w = listing
    original = deepcopy(w.card)
    monkeypatch.setattr(rebuild.jobs, 'MAX_ROW_BYTES', 5000)
    w.card['padding'] = 'x' * 5000
    count = quiet.CARDS.labels('too_large')._value.get()
    assert save()['unlisted'] == 1
    assert w.card == {**original, 'padding': 'x' * 5000}
    assert quiet.CARDS.labels('too_large')._value.get() == count + 1
    w.wake.assert_not_called()


def test_locked_card_is_listed_and_stays_locked(listing):
    # Playback reads the lock when it serves; a later unlock never lists the sound.
    w = listing
    w.row['is_locked'] = w.card['is_locked'] = True
    assert save()['saved'] == 1
    assert w.card['audio_files'] and w.card['is_locked'] and w.row['is_locked']
    w.wake.assert_not_called()


def test_packed_spans_stay_packed(listing):
    w = listing
    spans = struct.pack('!dddd', START, START + 10, START + 10, START + 20)
    packed = 'z1:' + base64.b64encode(zlib.compress(spans)).decode()
    w.file['chunk_spans'] = packed
    assert save()['saved'] == 1
    assert w.card['audio_files'][0]['chunk_spans'] == packed


def test_failed_card_is_counted_and_replay_repairs_it(listing, monkeypatch):
    w = listing
    count = quiet.CARDS.labels('failed')._value.get()
    with monkeypatch.context() as patch:
        patch.setattr(quiet, 'run_transactional', Mock(side_effect=RuntimeError()))
        assert save(last_try=True)['unlisted'] == 1
    assert quiet.CARDS.labels('failed')._value.get() == count + 1
    assert not w.card['audio_files'] and w.row['audio_files']
    assert save()['saved'] == 1
    assert w.card['audio_files']
    w.wake.assert_not_called()


@pytest.mark.parametrize('old', [[(2, 10)], [(1, 6), (6, 12)], [(1, 12)]])
def test_sound_a_card_already_plays_is_not_added_twice(listing, old):
    w = listing
    claim = w.row['claims'][0]
    assert [(claim[k] - w.row['started_at']).total_seconds() for k in ('start', 'end')] == [1.0, 12.0]
    w.row['audio_files'] = [w.file]
    w.card['audio_files'] = _card(w.row)['audio_files']
    w.card['recording_pieces'] = [
        {'recording_id': CID, 'audio_file_id': 'file', 'start': float(a), 'end': float(b)} for a, b in old
    ]
    count = quiet.CARDS.labels('unchanged')._value.get()
    assert save()['saved'] == 1
    spans = sorted((p['start'], p['end']) for p in w.card['recording_pieces'])
    assert (spans[0][0], spans[-1][1]) == (1.0, 12.0)
    assert all(left[1] == right[0] for left, right in zip(spans, spans[1:]))
    assert quiet.CARDS.labels('unchanged')._value.get() == count + (old != [(2, 10)])


@pytest.mark.parametrize('retry', ['failed', 'changed'])
@pytest.mark.parametrize('first', [True, False])
def test_a_card_that_needs_a_retry_keeps_the_session_owed(listing, monkeypatch, retry, first):
    w = listing
    outcomes = {w.cid: retry, 'other': 'cut'}
    w.row['claims'] = [{**w.row['claims'][0], 'conversation_id': cid} for cid in sorted(outcomes, key='other'.__eq__)]
    if not first:
        w.row['claims'].reverse()
    monkeypatch.setattr(quiet, '_card', lambda client, uid, rid, row, cid: outcomes[cid])
    with pytest.raises(go_session_audio.GoAdmissionUnavailable):
        save()


def test_an_old_recordings_wrong_off_is_still_corrected(listing, monkeypatch):
    """The correction itself is decided as for any recording; listing then only touches the player."""
    w = listing
    w.row['private_cloud_sync_enabled'] = False

    def correct(client, uid, session, target, keys=(), *, dry_run=False):
        w.row['private_cloud_sync_enabled'] = True
        return None, {'corrected_rows': 1}

    monkeypatch.setattr(go_session_audio, '_kept_off', lambda *_: None)
    monkeypatch.setattr(go_session_audio, '_mark_synced', correct)
    result = save()
    assert result['corrected_rows'] == 1 and result['saved'] == 1
    assert w.row['audio_files'] and w.card['audio_files']
    w.wake.assert_not_called()


def test_an_old_row_without_the_flag_gets_it_in_the_same_save(listing):
    w = listing
    for row in (w.row, w.card):
        row.pop('private_cloud_sync_enabled', None)
    assert save()['saved'] == 1
    assert w.row['private_cloud_sync_enabled'] is True and w.card['private_cloud_sync_enabled'] is True
    assert w.row['audio_files'] and w.card['audio_files'] and w.card['recording_pieces']
    w.wake.assert_not_called()


def test_a_conversation_the_person_finished_is_listed(listing):
    w = listing
    w.row.update(v3_manual_end=True, v3_manual_end_requested=True)
    w.card['manual_end'] = True
    assert save()['saved'] == 1
    assert w.row['audio_files'] and w.card['audio_files'] and w.card['recording_pieces']
    assert w.card['manual_end'] is True
    w.wake.assert_not_called()


def test_a_failure_logs_its_type_only(listing, monkeypatch, caplog):
    w = listing
    monkeypatch.setattr(quiet, 'run_transactional', Mock(side_effect=RuntimeError('secret ' + w.cid)))
    save(last_try=True)
    (line,) = [r.getMessage() for r in caplog.records if r.name == quiet.__name__]
    assert line == 'quiet playback listing failed type=RuntimeError'


@pytest.mark.parametrize('field', ['deleted_spans', 'pre_pairing_quarantined', 'hidden', 'private_cloud_sync_enabled'])
def test_recording_changed_during_listing(listing, monkeypatch, field):
    w = listing
    discover = rebuild.discover

    def change(*args, **kwargs):
        w.row[field] = False if field == 'private_cloud_sync_enabled' else True
        return discover(*args, **kwargs)

    monkeypatch.setattr(rebuild, 'discover', change)
    save(last_try=True)
    assert not w.row.get('audio_files') and not w.card['audio_files'] and not w.relisted
    w.wake.assert_not_called()


@pytest.mark.parametrize(
    'packed,switch,expected', [(True, 'true', 'updated'), (False, 'false', 'too_large'), (False, 'true', 'updated')]
)
def test_large_quiet_card_adds_sound_only_when_it_fits(listing, monkeypatch, packed, switch, expected):
    w = listing
    monkeypatch.setenv('PLAYBACK_SPAN_READER_VERSION', 'z1')
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', switch)
    stamps = [START + i * 0.005 for i in range(4000)]
    w.file.update(chunk_timestamps=stamps, chunk_spans=[{'start': t, 'end': t + 0.005} for t in stamps])
    w.row['audio_files'] = [w.file]
    built = _card(w.row, w.card)
    plain = {k: built[k] for k in ('audio_files', 'recording_pieces')}
    w.card['padding'] = ''
    w.card['padding'] = 'x' * (1_054_000 - estimate_firestore_document_bytes({**w.card, **plain}, None))
    assert estimate_firestore_document_bytes({**w.card, **plain}, None) == 1_054_000
    if packed:
        old = dict(plain['audio_files'][0], chunk_timestamps=stamps[:2], chunk_spans=w.file['chunk_spans'][:2])
        w.card['audio_files'] = [pack_audio_file(old)]
    cards = quiet.CARDS.labels(expected)._value
    recordings = quiet.RECORDINGS.labels('unchanged')._value
    before = cards.get(), recordings.get()
    save()
    assert (cards.get(), recordings.get()) == (before[0] + 1, before[1] + 1)
    if expected == 'updated':
        assert [unpack_audio_file(f) for f in w.card['audio_files']] == plain['audio_files']
        assert w.card['recording_pieces'] == plain['recording_pieces']
        assert estimate_firestore_document_bytes(w.card, None) <= rebuild.jobs.MAX_ROW_BYTES
    else:
        assert _path(w.cid) not in w.client.rewritten


def test_small_packed_card_is_not_rewritten(listing):
    w = listing
    w.file['chunk_spans'] = [dict(start=float(t), end=t + 10.0) for t in w.file['chunk_timestamps']]
    assert save()['saved'] == 1
    assert isinstance(w.card['audio_files'][0]['chunk_spans'], list)
    w.card['audio_files'] = [pack_audio_file(w.card['audio_files'][0])]
    assert isinstance(w.card['audio_files'][0]['chunk_spans'], str)
    w.client.rewritten.clear()
    assert save()['saved'] == 1
    assert _path(w.cid) not in w.client.rewritten


def test_plain_card_missing_list_keeps_main_patch_semantics(monkeypatch):
    monkeypatch.setenv('PLAYBACK_PACK_SPANS_ENABLED', 'false')
    card = {'recording_pieces': []}
    sound = {'recording_pieces': [], 'audio_files': []}
    assert quiet._same_sound(card, sound) == conversations_v3_write_equality.same_patch(card, sound)
