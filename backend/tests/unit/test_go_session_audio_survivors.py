"""Cloud sync on a merge survivor of Go Batch recordings, and what a save still owed to it does."""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from database import conversations_v3
from tests.unit import test_go_session_audio
from tests.unit.test_go_session_audio import CID, KEYS, SESSION, START, UID, _card, save, world  # noqa: F401
from tests.unit.test_go_session_audio_redirects import SURVIVOR, _merge
from tests.unit.test_historical_tier_merge_and_persistence import _merged, _source
from utils.batch_pipeline import go_session_audio, record_projection_rebuild
from utils.conversations.smart_merge_policy import absorb_payloads
from utils.conversations.v3 import audio, outline, planner, triggers

GO = {'sync_batch_session_id': SESSION}
ON, OFF = {'private_cloud_sync_enabled': True}, {'private_cloud_sync_enabled': False}


def _merged_flag(monkeypatch, *sources):
    """What the real manual merge writes on its survivor."""
    rows = [_source(f'source-{i}', len(sources) - i + 1, **fields) for i, fields in enumerate(sources)]
    with monkeypatch.context() as patch:
        return _merged(patch, rows)['private_cloud_sync_enabled']


@pytest.fixture
def listed(world, monkeypatch):
    """The real projection: a survivor gets a player only if its row permits one."""

    def discover(_uid, cid, **_options):
        stamps = sorted(
            float(name.split('/')[3].split('.opus')[0]) for name in world.bucket.names if f'/{cid}/' in name
        )
        file = {'id': 'file', 'uid': UID, 'conversation_id': cid, 'chunk_timestamps': stamps, 'duration': 20.0}
        return [], [], [SimpleNamespace(model_dump=lambda: file)] if stamps else [], True

    monkeypatch.setattr(go_session_audio, 'persist_sync_playback', record_projection_rebuild.persist_sync_playback)
    monkeypatch.setattr(record_projection_rebuild, 'discover', discover)
    return world


def _count(outcome):
    return go_session_audio.SESSIONS.labels(outcome)._value.get()


@pytest.mark.parametrize(
    'sources, expected',
    [
        ([GO, GO], True),
        ([GO, {}], True),
        ([GO, GO | OFF], False),
        ([GO, OFF], False),
        ([GO, OFF, ON], True),
        ([ON, OFF], True),
        ([OFF, {}], False),
        ([{}, {}], False),
    ],
)
def test_a_go_upload_without_the_flag_counts_as_on_unless_a_source_says_off(monkeypatch, sources, expected):
    assert _merged_flag(monkeypatch, *sources) is expected


@pytest.mark.parametrize(
    'survivor, donor, expected', [(GO, GO, True), (GO, OFF, False), (OFF, ON, True), ({}, {}, False)]
)
def test_an_automatic_merge_uses_the_same_rule(survivor, donor, expected):
    rows = [_source('a', 9, **survivor), _source('b', 5, **donor)]
    update, _ = absorb_payloads(rows[0], [], rows[1], [], merged_at=rows[1]['finished_at'], decision={})
    assert update['private_cloud_sync_enabled'] is expected


def test_a_save_still_owed_after_a_merge_of_go_uploads_gets_a_player(listed, monkeypatch):
    listed.row.pop('private_cloud_sync_enabled')
    survivor = _merge(listed, {'private_cloud_sync_enabled': _merged_flag(monkeypatch, GO, GO)})
    assert save() == {'stored': 2, 'saved': 1}
    assert survivor['audio_files'][0]['chunk_timestamps'] == [START, START + 10]
    assert listed.states == dict.fromkeys(KEYS, 'saved')


@pytest.mark.parametrize('source', ['redirect', 'gone'])
def test_a_survivor_with_sync_off_stores_nothing_and_stays_off(listed, monkeypatch, source):
    survivor = _merge(listed, {'private_cloud_sync_enabled': _merged_flag(monkeypatch, GO, OFF)})
    survivor['sync_merged_from'] = [CID, *(['other'] if source == 'gone' else [])]  # The other row no longer exists.
    before = _count('row_sync_off_merged')
    assert save() == {'row_sync_off': 1}  # The owner's sync is on now.
    assert listed.bucket.names == set() and listed.fetches == [] and not survivor.get('audio_files')
    assert survivor['private_cloud_sync_enabled'] is False and _count('row_sync_off_merged') == before + 1
    assert listed.states == dict.fromkeys(KEYS, 'row_sync_off') and listed.finished == 1


@pytest.mark.parametrize('merged', [False, True])
def test_the_owners_sync_off_is_final_also_for_a_survivor(listed, merged):
    if merged:
        _merge(listed, OFF)
    listed.user['private_cloud_sync_enabled'] = False
    assert save() == {'sync_off': 1}
    assert listed.bucket.names == set() and listed.states == dict.fromkeys(KEYS, 'sync_off') and listed.finished == 1


@pytest.mark.parametrize('kind', ['created', 'joined'])
def test_an_unmerged_row_with_sync_off_stores_nothing_and_can_be_looked_at_again(listed, monkeypatch, kind):
    if kind == 'created':  # Go names the rows it creates after their session.
        listed.client.rows[('users', UID, 'conversations', SESSION)] = {**listed.row, 'id': SESSION}
        monkeypatch.setattr(test_go_session_audio, 'CID', SESSION)
    listed.client.rows[('users', UID, 'conversations', test_go_session_audio.CID)].update(OFF)
    before = _count(f'row_sync_off_{kind}')
    pieces = go_session_audio.PIECES.labels('row_sync_off')._value
    counted = pieces.get()
    assert save() == {'row_sync_off': 1} and _count(f'row_sync_off_{kind}') == before + 1
    assert pieces.get() == counted + 2  # The unsaved-share alert counts pieces, not saves.
    assert listed.bucket.names == set() and listed.states == dict.fromkeys(KEYS, 'row_sync_off')
    listed.client.rows[('users', UID, 'conversations', test_go_session_audio.CID)].update(ON)
    assert save() == {'stored': 2, 'saved': 1}


def test_a_merge_that_lands_during_the_save_is_refused_by_the_next_one(listed):
    listed.on_fetch = lambda: _merge(listed, OFF) if len(listed.fetches) == 2 else None
    assert save()['target_changed'] == 1 and listed.states == {} and listed.finished == 0
    assert save() == {'row_sync_off': 1} and listed.finished == 1


def test_a_merged_v3_card_plays_audio_saved_after_the_merge(listed, monkeypatch):
    row = listed.row
    row.update(recording=True, source='omi', finished_at=row['started_at'] + timedelta(seconds=20))
    row.pop('private_cloud_sync_enabled')
    card = _card(row)
    claims = [{'conversation_id': card['id'], **span} for span in card.pop('_v3_claims')[CID]]
    row['claims'] = claims
    path = lambda cid: ('users', UID, 'conversations', cid)
    listed.client.rows[path(card['id'])] = card
    assert 'private_cloud_sync_enabled' not in card
    merged = {**card, **OFF, 'id': SURVIVOR, 'status': 'completed', 'tile_state': 'done'}
    merged['external_data'] = {'merge_metadata': {'source_conversation_ids': [card['id'], 'other']}}
    listed.client.rows[path(SURVIVOR)] = merged
    conversations_v3.transfer_claims(UID, [card], merged, firestore_client=listed.client)
    del listed.client.rows[path(card['id'])]

    def rebuild(_uid, _rid, **_options):
        recordings, existing = {CID: {**row, 'id': CID}}, {SURVIVOR: listed.client.rows[path(SURVIVOR)]}
        groups = outline.stretches(list(recordings.values()), row['started_at'] + timedelta(hours=1))
        entry = {'first_line': 1, 'kind': 'conversation', 'title': 'A', 'line': ''}
        (window,) = planner.preserve_finished_windows(planner.windows(groups, [[entry]]), existing, recordings)
        built = planner.build(UID, window, recordings, existing[window['existing_id']])
        built.pop('_v3_claims')
        listed.client.rows[path(built['id'])] = built

    monkeypatch.setattr(triggers, 'changed', rebuild)
    assert save() == {'stored': 2, 'saved': 1}
    visible = listed.client.rows[path(SURVIVOR)]
    assert row['private_cloud_sync_enabled'] is True and visible['private_cloud_sync_enabled'] is False
    read = lambda _uid, cid: dict(listed.client.rows[path(cid)])
    monkeypatch.setattr(go_session_audio.conversations_db, 'get_conversation', read)
    (part,) = audio.playback_snapshot(UID, visible)['_v3_playback_parts']
    assert part['recording_id'] == CID and part['source']['chunk_timestamps'] == [START, START + 10]
