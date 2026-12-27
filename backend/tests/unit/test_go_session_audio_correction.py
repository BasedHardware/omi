"""Which stored cloud sync off a save corrects before it stores a Go upload's audio, and which stay."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from models.conversation import Conversation
from routers.listen.runtime import _normalize_client_conversation_id
from tests.unit import test_go_session_audio, test_go_session_audio_redirects
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_go_session_audio import KEYS, SESSION, START, UID, _card, _segment, save, world  # noqa: F401
from tests.unit.test_go_session_audio_redirects import SURVIVOR, _merge
from tests.unit.test_go_session_audio_survivors import GO, OFF, ON, _merged_flag, listed  # noqa: F401
from tests.unit.test_sync_cross_job_assignment import chunk, intake
from utils.batch_pipeline import go_session, go_session_audio, record_projection_rebuild
from utils.conversations.v3 import audio

OTHER = 'bss_' + 'b' * 64


def _path(cid):
    return ('users', UID, 'conversations', cid)


@pytest.fixture
def created(listed, monkeypatch):
    """A row Go created, on which an old summary wrote its model's default."""
    rows = listed.client.rows
    rows[_path(SESSION)] = {**rows.pop(_path(test_go_session_audio.CID)), **OFF, 'id': SESSION}
    for module in (test_go_session_audio, test_go_session_audio_redirects):
        monkeypatch.setattr(module, 'CID', SESSION)
    return listed


def _count(outcome):
    return go_session_audio.SESSIONS.labels(outcome)._value.get()


def _left(world, reason, state='row_sync_off'):
    """The dry run and the save agree, nothing is stored, and the off stays."""
    outcome = {f'row_sync_off_{reason}': 1, 'row_sync_off': 1}
    before, counted = deepcopy(world.client.rows), _count(f'row_sync_off_{reason}')
    assert save(dry_run=True) == outcome and world.states == {}
    assert save() == outcome and _count(f'row_sync_off_{reason}') == counted + 1
    assert world.client.rows == before and world.bucket.names == set() and world.fetches == []
    assert world.states == dict.fromkeys(KEYS, state) and world.finished == 1


def test_a_default_off_on_a_row_go_created_is_corrected_and_its_audio_listed(created):
    before = deepcopy(created.client.rows)
    assert save(dry_run=True) == {'stored': 2, 'corrected_rows': 1, 'corrected_rows_voices_on': 1, 'saved': 1}
    assert created.client.rows == before and created.states == {} and created.bucket.names == set()
    assert save() == {'stored': 2, 'corrected_rows': 1, 'corrected_rows_voices_on': 1, 'saved': 1}
    assert created.row['private_cloud_sync_enabled'] is True
    assert created.row['audio_files'][0]['chunk_timestamps'] == [START, START + 10]
    created.states.clear()
    assert save() == {'present': 2, 'saved': 1}


def test_the_off_of_a_conversation_left_out_stays_and_its_audio_waits(created):
    created.listed, before = {SESSION}, deepcopy(created.client.rows)
    asked = len(created.checked)
    assert save(dry_run=True)['corrected_rows'] == 1 and len(created.checked) == asked  # It asks workerd nothing.
    assert save() == {'left_out': 1}
    assert created.client.rows == before and created.states == {} and created.finished == 0
    created.listed = set()
    assert save()['corrected_rows'] == 1 and created.row['private_cloud_sync_enabled'] is True


def test_a_dry_run_says_how_many_corrected_rows_belong_to_owners_who_save_other_voices(created):
    created.user['save_other_voice_profiles'] = False
    assert save(dry_run=True) == {'stored': 2, 'corrected_rows': 1, 'saved': 1}


def test_a_dry_run_opens_no_transaction(created, monkeypatch):
    monkeypatch.setattr(StrictFirestore, 'transaction', lambda *_a, **_k: pytest.fail('a transaction was opened'))
    assert save(dry_run=True)['corrected_rows'] == 1


def test_the_kill_switch_leaves_every_off_alone(created, monkeypatch):
    monkeypatch.setenv(go_session_audio.CORRECT_ENV, 'false')
    _left(created, 'disabled')


def test_no_live_recording_can_have_the_name_of_a_row_go_creates():
    assert _normalize_client_conversation_id(SESSION) is None


def test_an_off_on_a_live_recording_go_joined_stays(created, monkeypatch):
    """What listen stores for an owner whose sync was off (routers/listen/conversations.py)."""
    start = datetime.fromtimestamp(START, timezone.utc)
    live = Conversation(id='live', created_at=start, started_at=start, finished_at=start, structured={}, **OFF)
    row = created.client.rows.pop(_path(SESSION))
    created.client.rows[_path('live')] = {**row, **live.model_dump(include={'id', 'private_cloud_sync_enabled'})}
    monkeypatch.setattr(test_go_session_audio, 'CID', 'live')
    _left(created, 'joined')


def test_an_off_from_a_manual_merge_stays(created, monkeypatch):
    _merge(created, {'private_cloud_sync_enabled': _merged_flag(monkeypatch, GO, OFF)})
    _left(created, 'merged')


@pytest.mark.parametrize('scope', ['final:batch:' + '9' * 64, 'sync:unit', None, 'replaced'])
@pytest.mark.parametrize('stored', [{}, ON])
@pytest.mark.parametrize('flag', [OFF, {}])
def test_an_off_that_an_assignment_wrote_stays(created, scope, flag, stored):
    """Real assignments of a binding or of legacy sync without cloud sync (projection.py, legacy_segment_core.py)."""
    row = created.row
    row.pop('private_cloud_sync_enabled')
    row.update(stored)
    row.update(source='omi', client_device_id='pendant', finished_at=row['started_at'] + timedelta(seconds=20))
    store = StrictFirestore({('users', 'u', 'conversations', SESSION): deepcopy(row)})
    incoming = {**chunk('unit', START + 25), 'data_protection_level': 'standard', **flag}
    if scope and scope != 'replaced':
        incoming['transcript_segments'][0]['speaker_id_scope'] = scope
    result, new, _ = intake(store, incoming, target_id=SESSION)
    assert result['id'] == SESSION and not new
    written = store.rows[('users', 'u', 'conversations', SESSION)]
    assert written['private_cloud_sync_enabled'] is False and written['sync_merged_from'] == []
    row.update(written)
    if scope == 'replaced':  # Go's next publication replaced the line, so only the session's own are left.
        row['transcript_segments'] = [line for line in row['transcript_segments'] if line.get('id')]
        assert len(row['transcript_segments']) == 3
    _left(created, 'other_writer')


@pytest.mark.parametrize(
    'fields, reason',
    [
        ({'sync_merged_from': ['other']}, 'merged_sources'),
        ({'smart_merge': {'role': 'survivor', 'fragments': [{'id': 'other'}]}}, 'merged_sources'),
        ({'external_data': {'merge_metadata': {'source_conversation_ids': ['a', 'b']}}}, 'merged_sources'),
        ({'transcript_segments': []}, 'no_words'),
        ({'transcript_segments': 'damaged', 'transcript_segments_compressed': True}, 'unattributed'),
    ],
)
def test_an_off_on_a_row_that_others_wrote_or_nobody_can_read_stays(created, fields, reason):
    created.row.update(fields)
    _left(created, reason)


@pytest.mark.parametrize(
    'line, reason',
    [
        (_segment('9' * 64, 'x', 13.0, 14.0), 'other_speech'),
        ({'id': 'x', 'text': 'x', 'start': 13.0, 'end': 14.0, 'speaker_id_scope': 'sync:unit'}, 'unattributed'),
        ({'id': 'x', 'text': 'x', 'start': 13.0, 'end': 14.0}, 'unattributed'),
    ],
)
def test_one_line_that_is_not_from_the_sessions_pieces_keeps_the_off(created, line, reason):
    created.row['transcript_segments'].append(line)
    _left(created, reason)


def _one_piece_settled(world, state='saved'):
    """The first piece was settled before a summary wrote the off, and the second one arrived later."""
    world.row.update(ON)
    first, second = world.chunks
    world.chunks = [first]
    save()
    world.states[KEYS[0]] = state
    world.chunks = [first, second]
    world.fetches.clear()
    world.row.update(OFF)
    world.finished = 0


@pytest.mark.parametrize('state', ['saved', 'no_words', 'staged_missing'])
def test_lines_of_a_settled_piece_are_the_sessions_own(created, state):
    _one_piece_settled(created, state)
    before = dict(created.bucket.metadata)
    expected = {'stored': 1, 'corrected_rows': 1, 'corrected_rows_voices_on': 1, 'saved': 1}
    assert save(dry_run=True) == expected and created.row['private_cloud_sync_enabled'] is False
    assert save() == expected and created.row['private_cloud_sync_enabled'] is True
    assert created.states == {KEYS[0]: state, KEYS[1]: 'saved'}
    assert created.fetches == [created.name(KEYS[1])] and before.items() <= created.bucket.metadata.items()
    assert created.asked == [[KEYS[0]]] * 2  # Only the unlisted unit, once by each of the two.


def _left_after_one(world, reason, settled='saved'):
    before, names = deepcopy(world.client.rows), set(world.bucket.names)
    expected = {f'row_sync_off_{reason}': 1, 'row_sync_off': 1}
    assert save(dry_run=True) == expected and save() == expected
    assert world.client.rows == before and world.bucket.names == names and world.fetches == []
    assert world.states == {KEYS[0]: settled, KEYS[1]: 'row_sync_off'} and world.finished == 1


def test_a_piece_from_when_the_owner_had_sync_off_keeps_the_off(created):
    """Correcting the row would also permit voice learning on what was said then."""
    _one_piece_settled(created, 'sync_off')
    _left_after_one(created, 'other_speech', 'sync_off')


@pytest.mark.parametrize('unit', ['9' * 64, 'python-unit'])
def test_one_foreign_line_beside_a_settled_piece_keeps_the_off(created, unit):
    _one_piece_settled(created)
    created.row['transcript_segments'].append(_segment(unit, 'x', 13.0, 14.0))
    _left_after_one(created, 'other_speech')


def test_a_workerd_that_cannot_say_whose_the_lines_are_keeps_the_off(created):
    _one_piece_settled(created)
    created.old_workerd = True
    _left_after_one(created, 'unproven')
    created.old_workerd = False
    assert save()['corrected_rows'] == 1 and created.states == dict.fromkeys(KEYS, 'saved')


def test_a_row_whose_pieces_are_all_unsaved_asks_nothing(created):
    created.old_workerd = True
    assert save()['corrected_rows'] == 1


def test_ownership_is_asked_in_parts_and_every_part_must_pass(created, monkeypatch):
    monkeypatch.setattr(go_session, 'AUDIO_PIECES_PER_CALL', 1)
    assert go_session.owns_pieces(UID, SESSION, set(KEYS)) is True and created.asked == [[KEYS[0]], [KEYS[1]]]
    assert go_session.owns_pieces(UID, SESSION, {*KEYS, '9' * 64}) is False


@pytest.mark.parametrize('change', ['owner', 'account', 'merging', 'speech'])
def test_a_change_during_the_correction_wins(created, monkeypatch, change):
    real, seen = StrictFirestore.transaction, []

    def transaction(client, *args, **options):
        if not seen:
            seen.append(change)
            if change == 'owner':
                created.user.update(OFF)
            elif change == 'account':
                del created.client.rows[('users', UID)]
            elif change == 'merging':
                created.row['status'] = 'merging'
            else:
                created.row['transcript_segments'].append(_segment('9' * 64, 'x', 13.0, 14.0))
        return real(client, *args, **options)

    monkeypatch.setattr(StrictFirestore, 'transaction', transaction)
    result = save()
    assert seen and created.row['private_cloud_sync_enabled'] is False and created.bucket.names == set()
    if change == 'speech':
        assert result == {'row_sync_off_other_speech': 1, 'row_sync_off': 1}
    else:
        assert result == {'target_changed': 1} and created.states == {} and created.finished == 0
    if change == 'owner':
        assert save() == {'sync_off': 1} and created.finished == 1


def _with_card(world, others, card_flag=OFF, **card_fields):
    row = world.row
    row.update(recording=True, source='omi', finished_at=row['started_at'] + timedelta(seconds=20))
    card = {**_card(row), **card_flag, 'v3_recording_ids': [*others, SESSION], **card_fields}
    row['claims'] = [{'conversation_id': card['id'], **span} for span in card.pop('_v3_claims')[SESSION]]
    for rid, fields in others.items():
        if fields is not None:
            world.client.rows[_path(rid)] = {'id': rid, **fields}
    world.client.rows[_path(card['id'])] = card
    return world.client.rows, _path(card['id'])


@pytest.mark.parametrize(
    'others, corrected',
    [
        ({}, True),
        ({'live': ON}, True),
        ({OTHER: {'sync_batch_session_id': OTHER}}, True),
        ({'live': ON, OTHER: {'sync_batch_session_id': OTHER, **OFF}}, False),
        ({OTHER: {'sync_batch_session_id': OTHER, 'sync_merged_from': []}}, False),
        ({'live': {'sync_batch_session_id': OTHER}}, False),
        ({'live': OFF}, False),
        ({'live': {}}, False),
        ({'live': None}, False),
    ],
)
def test_a_card_is_corrected_only_if_every_recording_it_draws_on_passes(created, others, corrected):
    """The session's recording is the last one here: whichever is corrected last corrects the card."""
    rows, card = _with_card(created, others)
    rows_corrected = {'corrected_rows': 1, 'corrected_rows_voices_on': 1}
    expected = {'stored': 2, 'saved': 1, **rows_corrected, 'corrected_cards' if corrected else 'left_cards': 1}
    assert save(dry_run=True) == expected and rows[card]['private_cloud_sync_enabled'] is False
    assert save() == expected
    assert created.row['private_cloud_sync_enabled'] is True and rows[card]['private_cloud_sync_enabled'] is corrected


@pytest.mark.parametrize(
    'merged',
    [
        {'external_data': {'merge_metadata': {'source_conversation_ids': ['a', 'b']}}},
        {'smart_merge': {'role': 'survivor'}},
        {'sync_merged_from': ['other']},
    ],
)
def test_a_card_that_carries_any_merge_keeps_its_off(created, merged):
    rows, card = _with_card(created, {}, **merged)
    assert save()['left_cards'] == 1 and rows[card]['private_cloud_sync_enabled'] is False


@pytest.mark.parametrize('flag', [ON, OFF])
def test_nothing_is_stored_under_a_merged_card_that_would_not_list_it(created, flag):
    """A manual merge of a v3 card and an older Go row: its result has no recording of its own."""
    _merge(created, {**flag, 'v3_derived': True})
    before = _count('unlisted_card')
    assert save(dry_run=True) == {'unlisted_card': 1} and created.states == {}
    assert save() == {'unlisted_card': 1} and _count('unlisted_card') == before + 1
    assert created.bucket.names == set() and created.fetches == []
    assert created.states == dict.fromkeys(KEYS, 'unlisted_card') and created.finished == 1
    created.client.rows[_path(SURVIVOR)].update(ON, v3_derived=False)
    assert save() == {'stored': 2, 'saved': 1}


@pytest.mark.parametrize('own_audio', [False, True])
def test_a_merged_card_never_lists_audio_saved_after_the_merge(created, monkeypatch, own_audio):
    """A card with a copied piece of its own plays the file fixed at the merge, so later audio there has no player."""
    card = _merge(created, {**ON, 'v3_derived': True, 'recording_pieces': [], 'audio_files': []})
    if own_audio:  # What merge_conversations.py writes for audio it copied.
        file = {'id': 'file', 'conversation_id': SURVIVOR, 'chunk_timestamps': [START], 'duration': 10.0}
        piece = {'recording_id': SURVIVOR, 'audio_file_id': 'file', 'start': 0.0, 'end': 10.0}
        card.update(audio_files=[file], recording_pieces=[piece])
        created.bucket.names.add(f'chunks/{UID}/{SURVIVOR}/{START:.3f}.opus')
    names = set(created.bucket.names)
    assert save(dry_run=True) == save() == {'unlisted_card': 1}
    assert created.bucket.names == names and created.states == dict.fromkeys(KEYS, 'unlisted_card')
    # Why: with the next piece stored there, the real listing and player still know only the copied one.
    created.bucket.names.add(f'chunks/{UID}/{SURVIVOR}/{START + 10:.3f}.opus')
    record_projection_rebuild.persist_sync_playback(UID, SURVIVOR, card)
    read = lambda _uid, cid: dict(created.client.rows[_path(cid)])
    monkeypatch.setattr(go_session_audio.conversations_db, 'get_conversation', read)
    parts = audio.playback_snapshot(UID, card)['_v3_playback_parts']
    assert [part['source']['chunk_timestamps'] for part in parts] == [[START]] * own_audio
