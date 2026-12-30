"""Owner readers recognize their card's own claim without extending other readers."""

import json
from copy import deepcopy

import pytest
from fastapi import HTTPException

from database import redis_db
from routers import conversations as routes, screen_frames
from tests.unit.test_integration_deleted_pieces import SHAPES, SPEECH, _add, _by_id, _claim, _install, _source, app
from tests.unit.test_mcp_developer_deleted_pieces import (
    AT,
    UID,
    BY_TITLE,
    CARDS,
    READS,
    WITH_LINES,
    _lines,
    _newer,
    _store,
    _title,
    client,
    read,
    store,
)
from utils.conversations import media_disclosure, recap_cards, shared_chat


@pytest.mark.parametrize('name', sorted((CARDS | READS).keys() - {'dev_rename'}))
@pytest.mark.parametrize('cut', [False, True])
def test_owner_protocols(store, read, name, cut):
    _add(store, 'card', sources=['source'], starred=True, arrival_at=AT)
    source = _source(store, 'source', [_claim('card')])
    source['recording'] = False
    if cut:
        source['deleted_spans'] = [_claim('past', 0, 1)]
    _newer(store)
    result = read(name)
    assert result.status == 200
    if cut and name in BY_TITLE:
        assert 'card' not in result.cards and 'newer' in result.cards
        return
    card = result.cards['card']
    assert _title(card) == ('' if cut else 'card')
    if name in WITH_LINES:
        assert _lines(card) == (['retained'] if cut else [line['text'] for line in SPEECH])
    if name in ('tool_words', 'tool_words_one'):
        match = next(item for item in result.payload['matches'] if item['conversation']['id'] == 'card')
        assert [hit['text'] for hit in match['hits']] == ['You: retained']


def test_claim_is_per_card_and_checked_on_the_survivor(store, read):
    _add(store, 'card', sources=_install(store, 'merged'))
    source = store._rows['target']
    source['recording'] = False
    _add(store, 'other', sources=['target'])
    assert read('dev_one').status == 200
    assert read('dev_one', 'other').status == 404
    assert read('dev_rename').status == 404
    source['is_locked'] = True
    assert read('dev_one').status == 404
    source['is_locked'] = False
    source['claims'] = []
    assert read('dev_one').status == 404


def _observe_page(store, row, owner, **options):
    store.queries.clear()
    store.points.clear()
    cards = media_disclosure.visible_cards(UID, [deepcopy(row)], owner=owner, **options)
    return json.dumps(cards, default=str).encode(), store.queries[:], store.points[:]


@pytest.mark.parametrize('owner', [False, True])
@pytest.mark.parametrize('shape', SHAPES)
def test_ordinary_pages_keep_their_bytes_and_reads(store, owner, shape):
    row = _add(store, 'card', sources=_install(store, shape))
    row.update(transcript_segments=SPEECH, transcript_segments_compressed=False)

    baseline = _observe_page(store, row, owner)
    assert _observe_page(store, row, owner, allow_claimed_sources=False) == baseline
    if owner:
        assert _observe_page(store, row, owner, allow_claimed_sources=True) == baseline
    else:
        with pytest.raises(ValueError):
            _observe_page(store, row, owner, allow_claimed_sources=True)
        assert store.queries == store.points == []


@pytest.mark.parametrize('donor', ['source', 'middle'])
@pytest.mark.parametrize('locked', [False, True])
@pytest.mark.parametrize('recording', [True, False, None])
def test_merged_pages_keep_their_bytes_and_reads(store, donor, locked, recording):
    row = _add(store, 'card', sources=_install(store, 'merged'))
    row.update(transcript_segments=SPEECH, transcript_segments_compressed=False)
    source = store._rows[donor]
    source['is_locked'] = locked
    if recording is None:
        source.pop('recording')
    else:
        source['recording'] = recording

    baseline = _observe_page(store, row, True, allow_claimed_sources=False)
    assert json.loads(baseline[0])[0]['id'] == 'card'
    assert _observe_page(store, row, True, allow_claimed_sources=True) == baseline

    store._rows['target'].update(recording=False, is_locked=True)
    assert _observe_page(store, row, True, allow_claimed_sources=True)[0] == b'[]'


def test_other_readers_stay_strict(store, app, monkeypatch):
    _add(store, 'card', sources=['source'])
    source = _source(store, 'source', [_claim('card')])
    redis_db.store_conversation_to_uid('card', UID)
    monkeypatch.setattr(screen_frames, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(screen_frames.screen_frames_db, 'get_conversation_screenshot_sharing_enabled', lambda row: True)
    monkeypatch.setattr(screen_frames.users_db, 'get_meeting_note_screenshots_enabled', lambda uid: True)
    frames = object()
    monkeypatch.setattr(screen_frames.enforcement, 'build_frame_set_response', lambda *args: frames)

    def recap():
        row = routes.conversations_db.get_conversation(UID, 'card')
        return recap_cards.app_cards(UID, [row])

    assert routes._get_conversation_to_email(UID, 'card')
    assert screen_frames.get_shared_conversation_screenshots('card') is frames
    assert shared_chat.resolve_shared_public_conversation('card')
    assert recap()
    for endpoint in ('list', 'search'):
        assert 'card' in _by_id(app(endpoint))

    source['recording'] = False
    for endpoint in ('list', 'search'):
        assert 'card' not in _by_id(app(endpoint))
    with pytest.raises(HTTPException) as error:
        routes._get_conversation_to_email(UID, 'card')
    assert error.value.status_code == 404
    assert screen_frames.get_shared_conversation_screenshots('card') is screen_frames.EMPTY_FRAME_SET
    with pytest.raises(shared_chat.SharedConversationUnavailable):
        shared_chat.resolve_shared_public_conversation('card')
    assert not recap()
