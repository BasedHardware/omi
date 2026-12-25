"""Deleting a conversation takes the voice samples taught from it; a merge keeps them. Synthetic data only."""

import pytest

from database import users
from tests.unit.test_taught_speaker_persistence import teach, world  # noqa: F401
from utils import speaker_identification as teaching
from utils.conversations import merge_conversations
from utils.other import storage
from utils.speech_profile_deletion import delete_voice_samples_taught_from

UID, SOURCE = 'account-a', 'teach-1'


@pytest.fixture
def blobs(monkeypatch):
    deleted = []
    monkeypatch.setattr(storage, 'delete_speech_profile_blob', deleted.append)
    return deleted


@pytest.fixture
def taught(world):  # noqa: F811
    teach()
    person = world.store.rows[world.person_path]
    assert person['speech_samples'] == world.uploads and person['speech_sample_transcripts'][0]
    return world


def test_the_sample_its_words_and_its_voiceprint_go(taught, blobs):
    delete_voice_samples_taught_from(UID, [SOURCE])
    person = taught.store.rows[taught.person_path]
    assert (person['speech_samples'], person['speech_sample_transcripts']) == ([], [])
    assert person['speaker_embedding'] is None and person['speech_sample_source'] is None
    assert person['name'] == 'Synthetic Alex'
    assert blobs == taught.uploads


def test_samples_from_other_conversations_and_people_stay(taught, blobs):
    before = dict(taught.store.rows[taught.person_path])
    delete_voice_samples_taught_from(UID, ['another-conversation'])
    delete_voice_samples_taught_from('account-b', [SOURCE])
    assert taught.store.rows[taught.person_path] == before and blobs == []


def test_a_sample_still_being_cut_is_not_published_after_the_delete(world, monkeypatch):  # noqa: F811
    def embed(*_args):
        world.store.rows[('users', UID, 'deleted_conversations', SOURCE)] = {'conversation_id': SOURCE}
        return world.vector

    monkeypatch.setattr(teaching, 'extract_embedding_from_bytes', embed)
    teach()
    person = world.store.rows[world.person_path]
    assert not person.get('speech_samples') and not person.get('speaker_embedding')
    assert world.deleted == world.uploads, 'the unpublished audio is removed'


@pytest.fixture
def deletion(monkeypatch):
    order = []
    monkeypatch.setattr(merge_conversations, '_purge_rederive_priors', lambda *a: None)
    monkeypatch.setattr(merge_conversations, '_go_bound', lambda *a, **k: False)
    monkeypatch.setattr(merge_conversations.conversation_tombstones, 'record_deletion', lambda *a, **k: None)
    monkeypatch.setattr(merge_conversations, '_delete_conversation_and_related_data', lambda *a, **k: None)
    monkeypatch.setattr(merge_conversations, 'record_survivor_deleted', lambda *a: None)
    monkeypatch.setattr(merge_conversations, '_delete_document', lambda *a: order.append('row'))
    monkeypatch.setattr(
        merge_conversations, 'delete_voice_samples_taught_from', lambda uid, ids: order.append((uid, list(ids)))
    )
    return order


def test_a_delete_covers_every_conversation_merged_into_it_before_the_row_goes(deletion):
    row = {
        'sync_merged_from': ['donor'],
        'external_data': {'merge_metadata': {'source_conversation_ids': ['first', 'second']}},
    }
    merge_conversations.delete_conversation_with_sync_sources(UID, 'merged', conversation_row=row)
    assert deletion == [(UID, ['merged', 'donor', 'first', 'second']), 'row']


def test_a_merge_keeps_the_voices(deletion):
    merge_conversations.delete_conversation_with_sync_sources(
        UID, 'absorbed', merged_into='survivor', conversation_row={'sync_merged_from': ['donor']}
    )
    assert deletion == ['row']


def test_a_failed_removal_keeps_the_row_for_a_retry(deletion, monkeypatch):
    def fail(*_args):
        raise RuntimeError('synthetic outage')

    monkeypatch.setattr(merge_conversations, 'delete_voice_samples_taught_from', fail)
    with pytest.raises(RuntimeError):
        merge_conversations.delete_conversation_with_sync_sources(UID, 'conversation', conversation_row={})
    assert deletion == []
