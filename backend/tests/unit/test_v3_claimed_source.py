"""Playback follows the card's claim across changes in source visibility."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from database import conversation_tombstones
from tests.unit.test_merge_own_audio import AT, world  # noqa: F401
from utils.conversations.v3 import audio
from utils.sync import playback


@pytest.fixture
def card(world):
    world.v3('card', 'source', 0, 6, 1)
    world.rows['source']['recording'] = False
    return world.rows['card']


def test_visible_source_plays_only_the_cards_window(world, card):
    card['recording_pieces'][0].update(start=1, end=5)
    assert audio.resolve(world.uid, card, card['audio_files'][0])[0] == 'source'
    assert world.heard('card') == [(1, 4, 1)]

    world.rows['source']['deleted_spans'] = [{'start': AT + timedelta(seconds=2), 'end': AT + timedelta(seconds=4)}]
    assert world.heard('card') == [(1, 1, 1), (4, 1, 1)]
    with pytest.raises(HTTPException) as denied:
        audio.resolve(world.uid, card, card['audio_files'][0])
    assert denied.value.status_code == 404


@pytest.mark.parametrize(
    'change',
    [
        {'claims': []},
        {'claims': [{'conversation_id': 'neighbor'}]},
        {'owner_uid': 'different'},
        {'deleted': True},
        {'v3_audio_erased': True},
        {'deleted_spans': [{'start': AT, 'end': AT + timedelta(seconds=6)}]},
        {'is_locked': True},
        {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': False},
    ],
)
def test_visible_source_requires_current_authority(world, card, change):
    world.rows['source'].update(change)
    with pytest.raises(HTTPException) as denied:
        audio.resolve(world.uid, card, card['audio_files'][0])
    assert denied.value.status_code == 404
    with pytest.raises(FileNotFoundError):
        world.heard('card')


def test_visible_source_still_checks_every_claimant(world, card, monkeypatch):
    world.rows['source']['claims'].append({'conversation_id': 'neighbor'})
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: cid == 'neighbor')
    with pytest.raises(HTTPException) as denied:
        audio.resolve(world.uid, card, card['audio_files'][0])
    assert denied.value.status_code == 404
    with pytest.raises(FileNotFoundError):
        world.heard('card')


def test_mixed_visibility_plays_both_sources(world, card):
    world.v3('second', 'hidden', 10, 3, 2)
    world.rows['hidden']['claims'][0]['conversation_id'] = 'card'
    for key in ('v3_recording_ids', 'audio_files', 'recording_pieces'):
        card[key].extend(world.rows['second'][key])
    assert world.heard('card') == [(0, 6, 1), (10, 3, 2)]


def test_prior_unavailable_fingerprint_does_not_block_playback(world, card, monkeypatch):
    def status():
        return playback.get_audio_signed_urls(world.uid, 'card', card['audio_files'], card)['conversation_audio'][
            'status'
        ]

    enqueue = Mock()
    monkeypatch.setattr(playback, 'enqueue_conversation_artifact_build', enqueue)
    monkeypatch.setattr(playback, 'get_playback_failure_retry_epoch', lambda *args, **kwargs: None)
    # Reproduce the old absent part without changing either stored row.
    with monkeypatch.context() as prior:
        prior.setattr(audio, '_resolve', Mock(side_effect=HTTPException(404)))
        failed = audio.playback_snapshot(world.uid, card)['_v3_playback_fingerprint']
        monkeypatch.setattr(playback, 'get_conversation_playback_unavailable_fingerprint', lambda *args: failed)
        assert status() == 'unavailable'
    current = audio.playback_snapshot(world.uid, card)['_v3_playback_fingerprint']
    assert current != failed
    assert status() == 'pending'
    enqueue.assert_called_once_with(world.uid, 'card', current, caller='sync_urls')
    assert world.heard('card') == [(0, 6, 1)]
