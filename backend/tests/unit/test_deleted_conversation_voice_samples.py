"""Deleting a conversation takes the voice samples taught from it; a merge keeps them. Synthetic data only.

Firestore and the storage client are fakes; teaching, merging, deleting and the People reads are production code.
"""

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest
from google.api_core.exceptions import Forbidden, NotFound, ServiceUnavailable

from models.other import Person
from services.users import data_export
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreCollection, StrictFirestoreSnapshot
from tests.unit.test_historical_tier_merge_and_persistence import _merged, _source
from tests.unit.test_pre_pairing_quarantine_export import export_env  # noqa: F401
from tests.unit.test_taught_speaker_persistence import teach, world  # noqa: F401
from utils import speaker_identification as teaching
from utils import speech_profile_deletion
from utils.conversations import merge_conversations
from utils.other import storage
from utils.speakers.person_pool import pool_profile
from utils.speech_profile_deletion import delete_voice_samples_taught_from

UID, SOURCE = 'account-a', 'teach-1'


@pytest.fixture(autouse=True)
def people_reads(world, monkeypatch):  # noqa: F811
    """Collection scans on the in-memory store, which models documents only."""
    reads = []

    def stream(self):
        assert self.id == 'people'
        reads.append(self._path)
        for path, row in list(self._database.rows.items()):
            if path[:-1] == self._path:
                snapshot = StrictFirestoreSnapshot(row)
                snapshot.reference = self.document(path[-1])
                yield snapshot

    monkeypatch.setattr(StrictFirestoreCollection, 'stream', stream)
    monkeypatch.setattr(speech_profile_deletion, 'get_firestore_client', lambda: world.store)
    return reads


@pytest.fixture
def bucket(monkeypatch):
    """The voice sample files. ``before_delete`` runs once, ahead of the next file delete."""
    files, gone, state = set(), [], SimpleNamespace(before_delete=None, asked=[])

    def delete(path):
        state.asked.append(path)
        hook, state.before_delete = state.before_delete, None
        if hook:
            hook()
        if path not in files:
            raise NotFound(path)
        files.remove(path)
        gone.append(path)

    blob = lambda path: SimpleNamespace(delete=lambda **kwargs: delete(path))  # noqa: E731
    client = SimpleNamespace(bucket=lambda name: SimpleNamespace(blob=blob))
    monkeypatch.setattr(storage, 'speech_profiles_bucket', 'synthetic-samples')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    state.files, state.gone = files, gone
    return state


@pytest.fixture
def taught(world, bucket):  # noqa: F811
    teach()
    person = world.store.rows[world.person_path]
    assert person['speech_samples'] == world.uploads and person['speech_sample_transcripts'][0]
    bucket.files.update(world.uploads)
    world.store.transactions.clear()
    return world


def outage():
    raise ServiceUnavailable('synthetic outage')


def storage_hold():
    raise Forbidden('synthetic hold', errors=[{'reason': 'objectUnderActiveHold'}])


def add_person(world, person_id, *samples, pooled=False, **fields):  # noqa: F811
    """A person taught once from each ``(conversation, path)`` in ``samples``."""
    person = {'id': person_id, 'name': 'Synthetic ' + person_id, 'speech_samples_version': 3}
    for conversation_id, path in samples:
        profile = {
            'speech_samples': [path],
            'speech_sample_transcripts': [f'words of {path}'],
            'speech_samples_version': 3,
            'speaker_embedding': [1.0, 0.0, 0.0],
            'speech_sample_source': {'conversation_id': conversation_id, 'segment_ids': ['s1']},
        }
        person.update(pool_profile(person, profile)[0] if pooled else profile)
    path = ('users', UID, 'people', person_id)
    world.store.rows[path] = {**person, **fields}
    return path


def assert_forgotten(world, path):  # noqa: F811
    person = world.store.rows[path]
    assert (person['speech_samples'], person['speech_sample_transcripts']) == ([], [])
    assert person['speaker_embedding'] is None and person['speech_sample_source'] is None


def test_the_sample_its_words_and_its_voiceprint_go(taught, bucket):
    delete_voice_samples_taught_from(UID, [SOURCE])
    assert_forgotten(taught, taught.person_path)
    assert taught.store.rows[taught.person_path]['name'] == 'Synthetic Alex'
    assert bucket.asked == bucket.gone == taught.uploads and not bucket.files


def test_a_delete_that_taught_nobody_reads_people_once_and_opens_no_transaction(taught, bucket, people_reads):
    for number in range(3):
        job = {'conversation_id': f'other-{number}', 'job_id': f'job-{number}'}
        add_person(taught, f'person-{number}-more', (f'other-{number}', f'{number}.wav'), voice_learning_job=job)
    before = deepcopy(taught.store.rows)
    delete_voice_samples_taught_from(UID, ['another-conversation', 'its-donor'])
    assert people_reads == [('users', UID, 'people')]
    assert taught.store.transactions == []
    assert taught.store.rows == before and bucket.gone == []


def test_another_account_keeps_its_samples(taught, bucket):
    before = deepcopy(taught.store.rows)
    delete_voice_samples_taught_from('account-b', [SOURCE])
    assert taught.store.rows == before and bucket.gone == []


def test_a_storage_outage_is_raised_and_the_next_try_finishes(taught, bucket):
    before = deepcopy(taught.store.rows[taught.person_path])
    bucket.before_delete = outage
    with pytest.raises(RuntimeError, match='voice sample delete failed'):
        delete_voice_samples_taught_from(UID, [SOURCE])
    assert taught.store.rows[taught.person_path] == before, 'the person still names the file for the retry'
    assert bucket.files == set(taught.uploads)

    delete_voice_samples_taught_from(UID, [SOURCE])
    assert_forgotten(taught, taught.person_path)
    assert not bucket.files


def test_a_file_that_is_already_gone_does_not_stop_the_rest(taught, bucket):
    bucket.files.clear()
    delete_voice_samples_taught_from(UID, [SOURCE])
    assert_forgotten(taught, taught.person_path)


def test_a_sample_replaced_during_the_delete_goes_too(taught, bucket):
    def replace():
        taught.store.rows[taught.person_path]['speech_samples'] = ['replaced.wav']
        bucket.files.add('replaced.wav')

    bucket.before_delete = replace
    delete_voice_samples_taught_from(UID, [SOURCE])
    assert_forgotten(taught, taught.person_path)
    assert bucket.gone == [*taught.uploads, 'replaced.wav']


def test_a_dismissed_person_is_covered(world, bucket):  # noqa: F811
    path = add_person(world, 'dismissed', (SOURCE, 'dismissed.wav'), is_dismissed=True)
    bucket.files.add('dismissed.wav')
    delete_voice_samples_taught_from(UID, [SOURCE])
    assert_forgotten(world, path)
    assert not bucket.files


def test_every_conversation_and_every_person_is_covered(taught, bucket):
    second = add_person(taught, 'person-2', ('donor', 'donor.wav'))
    kept = add_person(taught, 'person-3', ('unrelated', 'unrelated.wav'))
    bucket.files.update({'donor.wav', 'unrelated.wav'})
    del taught.store.rows[taught.conversation_path]
    delete_voice_samples_taught_from(UID, ['merged', SOURCE, 'donor', SOURCE])
    assert_forgotten(taught, taught.person_path)
    assert_forgotten(taught, second)
    assert taught.store.rows[kept]['speech_samples'] == ['unrelated.wav']
    assert bucket.files == {'unrelated.wav'}
    assert bucket.asked == [*taught.uploads, 'donor.wav'], 'one request for each file'


def test_a_pooled_person_keeps_what_other_conversations_taught(world, bucket):  # noqa: F811
    path = add_person(world, 'pooled', (SOURCE, 'a.wav'), ('kept', 'b.wav'), pooled=True)
    bucket.files.update({'a.wav', 'b.wav'})
    delete_voice_samples_taught_from(UID, [SOURCE])
    person = world.store.rows[path]
    assert (person['speech_samples'], person['speech_sample_transcripts']) == (['b.wav'], ['words of b.wav'])
    assert [entry['sample_path'] for entry in person['person_voice_confirmations']] == ['b.wav']
    assert person['speaker_embedding']
    assert bucket.files == {'b.wav'}


def test_a_pooled_base_with_several_files_goes_as_one(world, bucket):  # noqa: F811
    path = add_person(world, 'pooled', (SOURCE, 'a.wav'))
    old = {**world.store.rows[path], 'speech_samples': ['a.wav', 'b.wav'], 'speech_sample_transcripts': ['a', 'b']}
    newer = {
        'speech_samples': ['c.wav'],
        'speech_sample_transcripts': ['c'],
        'speaker_embedding': [1.0, 0.0, 0.0],
        'speech_sample_source': {'conversation_id': 'kept', 'segment_ids': ['s1']},
    }
    world.store.rows[path] = {**old, **pool_profile(old, newer)[0]}
    bucket.files.update({'a.wav', 'b.wav', 'c.wav'})
    delete_voice_samples_taught_from(UID, [SOURCE])
    person = world.store.rows[path]
    assert person['speech_samples'] == ['c.wav'] and person['person_voice_base'] == {}
    assert bucket.files == {'c.wav'}


def mark_deleted(world, conversation_id, tapped=True):  # noqa: F811
    """The deletion marker. Only a delete that a person started says that the voices go too."""
    marker = {'conversation_id': conversation_id, 'client_session_id': None}
    path = ('users', UID, 'deleted_conversations', conversation_id)
    world.store.rows[path] = {**marker, 'erases_voice_samples': True} if tapped else marker


@pytest.mark.parametrize('removed_by', ['person', 'unsaid', 'merge'])
def test_a_sample_still_being_cut_is_published_only_if_its_conversation_stays_or_merges(
    world, monkeypatch, removed_by  # noqa: F811
):
    """A delete that does not say who asked may still be a person's, so only a merge lets the sample through."""

    def embed(*_args):
        mark_deleted(world, SOURCE, removed_by == 'person')
        if removed_by == 'merge':
            world.store.rows['users', UID, 'deleted_conversations', SOURCE]['kept_by_merge'] = True
        return world.vector

    monkeypatch.setattr(teaching, 'extract_embedding_from_bytes', embed)
    outcome = asyncio.run(teaching.extract_speaker_samples(UID, 'person-1', SOURCE, ['s1', 's2']))
    person = world.store.rows[world.person_path]
    if removed_by == 'merge':
        assert outcome == 'stored'
        assert person['speech_samples'] == world.uploads and person['speaker_embedding'] and not world.deleted
    else:
        assert outcome == 'stale_assignment'
        assert not person.get('speech_samples') and not person.get('speaker_embedding')
        assert world.deleted == world.uploads, 'the unpublished audio is removed'


@pytest.fixture
def delete_row(world, monkeypatch):  # noqa: F811
    """The Firestore writes around the voice step; returns the conversation rows deleted. A person deletes both."""
    deleted = []
    monkeypatch.setattr(merge_conversations.conversation_tombstones, 'db', world.store)
    for conversation_id in (SOURCE, 'merged'):
        mark_deleted(world, conversation_id)
    monkeypatch.setattr(
        merge_conversations.conversations_v3_backfill_runs, 'purge_conversation_priors', lambda *a: None
    )
    monkeypatch.setattr(
        merge_conversations.conversations_db, 'delete_conversation', lambda uid, cid, **kwargs: deleted.append(cid)
    )
    return deleted


def test_a_failed_removal_keeps_the_row_and_the_retry_deletes_both(taught, bucket, delete_row):
    row = {'external_data': {'merge_metadata': {'source_conversation_ids': ['first', SOURCE]}}}
    del taught.store.rows[taught.conversation_path]
    bucket.before_delete = outage
    with pytest.raises(RuntimeError, match='voice sample delete failed'):
        merge_conversations.delete_conversation_with_sync_sources(UID, 'merged', conversation_row=row)
    assert delete_row == [] and bucket.files == set(taught.uploads)

    merge_conversations.delete_conversation_with_sync_sources(UID, 'merged', conversation_row=row)
    assert_forgotten(taught, taught.person_path)
    assert delete_row == ['merged'] and not bucket.files


@pytest.mark.parametrize('marker', [None, {}, {'erases_voice_samples': False}, {'erases_voice_samples': 'yes'}])
def test_a_delete_that_no_person_started_keeps_the_voices(taught, bucket, delete_row, marker):
    path = ('users', UID, 'deleted_conversations', SOURCE)
    del taught.store.rows[path]
    if marker is not None:
        taught.store.rows[path] = {'conversation_id': SOURCE, 'client_session_id': None, **marker}
    row = taught.store.rows.pop(taught.conversation_path)
    before = deepcopy(taught.store.rows)
    merge_conversations.delete_conversation_with_sync_sources(UID, SOURCE, conversation_row=row)
    assert delete_row == [SOURCE], 'the conversation itself goes'
    assert taught.store.rows == before and bucket.asked == []


def test_an_unreadable_marker_erases_nothing(taught, bucket, delete_row, monkeypatch):
    before = deepcopy(taught.store.rows)
    monkeypatch.setattr(
        merge_conversations.conversation_tombstones, 'db', SimpleNamespace(collection=lambda name: outage())
    )
    with pytest.raises(ServiceUnavailable):
        merge_conversations.delete_conversation_with_sync_sources(UID, SOURCE, conversation_row={})
    with pytest.raises(ServiceUnavailable):
        merge_conversations.hide_held_voice_samples(UID, SOURCE)
    assert taught.store.rows == before and bucket.asked == [] and delete_row == []


@pytest.mark.parametrize('pooled', [False, True])
@pytest.mark.parametrize('dismissed', [False, True])
def test_whether_a_sample_was_cut_from_a_conversation(world, pooled, dismissed):  # noqa: F811
    path = add_person(world, 'second', ('source', 'a.wav'), pooled=pooled, is_dismissed=dismissed)
    assert speech_profile_deletion.has_voice_samples_taught_from(UID, 'source')
    assert not speech_profile_deletion.has_voice_samples_taught_from(UID, 'other')
    del world.store.rows[path]
    assert not speech_profile_deletion.has_voice_samples_taught_from(UID, 'source')


def test_a_merge_keeps_the_voices(taught, bucket, delete_row):
    before = deepcopy(taught.store.rows)
    merge_conversations.delete_conversation_with_sync_sources(
        UID, SOURCE, merged_into='survivor', conversation_row=before[taught.conversation_path]
    )
    assert taught.store.rows == before and bucket.gone == []
    assert delete_row == [SOURCE]


def test_deleting_an_unfinished_merge_keeps_the_voices_of_what_it_was_merging(taught, bucket, delete_row):
    row = {'external_data': {'merge_metadata': {'source_conversation_ids': [SOURCE, 'b']}}}
    before = deepcopy(taught.store.rows)
    merge_conversations.delete_conversation_with_sync_sources(UID, 'merged', conversation_row=row)
    assert taught.store.rows == before and bucket.gone == [], 'the failed merge gives this conversation back'


@pytest.mark.parametrize(
    'donor_row', [None, {'deleted': True, 'sync_merged_into': 'a'}], ids=['merged_by_hand', 'joined']
)
def test_an_unfinished_merge_also_keeps_what_its_sources_had_absorbed(taught, bucket, delete_row, donor_row):
    rows, conversations = taught.store.rows, taught.conversation_path[:-1]
    del rows[taught.conversation_path]  # The first conversation is part of 'a' now.
    if donor_row:
        rows[taught.conversation_path] = donor_row
    rows[(*conversations, 'a')] = {'id': 'a', 'status': 'merging'}
    rows[(*conversations, 'b')] = {'id': 'b', 'status': 'merging'}
    own = add_person(taught, 'own', ('merged', 'own.wav'), ('joined', 'joined.wav'))
    bucket.files.add('joined.wav')
    row = {
        'sync_merged_from': ['joined'],
        'external_data': {
            'merge_metadata': {
                'source_conversation_ids': ['a', 'b'],
                'earlier_source_ids': [SOURCE],
            }
        },
    }
    before = deepcopy(rows[taught.person_path])
    delete_voice_samples_taught_from(UID, ['merged', 'joined'], **merge_conversations._merged_by_hand(row))
    assert rows[taught.person_path] == before, "'a' comes back with everything it had absorbed"
    assert_forgotten(taught, own)  # What was joined into the deleted conversation itself goes with it.

    for source_id in ('a', 'b'):
        rows[(*conversations, source_id)]['transcript_corrections_moved_to'] = 'merged'
    delete_voice_samples_taught_from(UID, ['merged', 'joined'], **merge_conversations._merged_by_hand(row))
    assert_forgotten(taught, taught.person_path)


@pytest.mark.parametrize('field', [{'deleted': True}, {'transcript_corrections_moved_to': 'merged'}])
def test_a_source_the_merge_has_taken_over_loses_its_voices(taught, bucket, delete_row, field):
    taught.store.rows[taught.conversation_path].update(field)
    row = {'external_data': {'merge_metadata': {'source_conversation_ids': [SOURCE, 'b']}}}
    merge_conversations.delete_conversation_with_sync_sources(UID, 'merged', conversation_row=row)
    assert_forgotten(taught, taught.person_path)
    assert not bucket.files


def test_deleting_a_merge_of_a_merge_reaches_the_first_conversation(taught, bucket, monkeypatch, delete_row):
    first = _merged(monkeypatch, [_source(SOURCE, 4), _source('b', 3)])
    second = _merged(monkeypatch, [first, _source('c', 1, sync_merged_from=['donor'])])
    metadata = second['external_data']['merge_metadata']
    assert metadata['source_conversation_ids'] == [first['id'], 'c'], 'released clients read this as before'
    assert metadata['earlier_source_ids'] == sorted([SOURCE, 'b']) and metadata['joined_source_ids'] == ['donor']

    del taught.store.rows[taught.conversation_path]
    mark_deleted(taught, second['id'])
    merge_conversations.delete_conversation_with_sync_sources(UID, second['id'], conversation_row=second)
    assert_forgotten(taught, taught.person_path)
    assert not bucket.files


def test_a_third_merge_still_names_the_first_conversation(monkeypatch):
    first = _merged(monkeypatch, [_source(SOURCE, 5, sync_merged_from=['donor']), _source('b', 4)])
    second = _merged(monkeypatch, [first, _source('c', 3)])
    third = _merged(monkeypatch, [second, _source('d', 2)])
    named = merge_conversations._merged_by_hand(third)
    assert set(named['merge_sources']) == {second['id'], 'd'}
    assert set(named['merge_ancestors']) == {SOURCE, 'b', first['id'], 'c', 'donor'}


def test_a_source_that_is_gone_loses_its_voices_while_another_can_come_back(taught, bucket):
    rows = taught.store.rows
    del rows[taught.conversation_path]
    rows[(*taught.conversation_path[:-1], 'b')] = {'id': 'b', 'status': 'merging'}
    kept = add_person(taught, 'kept', ('b', 'b.wav'))
    before = deepcopy(rows[kept])
    delete_voice_samples_taught_from(UID, ['merged'], merge_sources=[SOURCE, 'b'], merge_ancestors=[SOURCE, 'b'])
    assert_forgotten(taught, taught.person_path)
    assert rows[kept] == before


def test_the_stored_ancestry_is_bounded(monkeypatch):
    donors = [f'donor-{number}' for number in range(2000)]
    merged = _merged(monkeypatch, [_source('a', 2, sync_merged_from=donors), _source('b', 1)])
    metadata = merged['external_data']['merge_metadata']
    assert metadata['joined_source_ids'] == donors[:500]
    assert metadata['source_conversation_ids'] == ['a', 'b']


def test_a_delete_covers_every_conversation_merged_into_it(taught, monkeypatch, delete_row):
    row = {
        'sync_merged_from': [],
        'external_data': {
            'merge_metadata': {
                'source_conversation_ids': ['first'],
                'earlier_source_ids': ['older'],
                'joined_source_ids': ['donor'],
            }
        },
    }
    asked = []
    monkeypatch.setattr(
        merge_conversations,
        'delete_voice_samples_taught_from',
        lambda uid, ids, merge_sources, merge_ancestors: asked.append((uid, [*ids, *merge_sources, *merge_ancestors])),
    )
    merge_conversations.delete_conversation_with_sync_sources(UID, 'merged', conversation_row=row)
    assert [(uid, set(ids)) for uid, ids in asked] == [(UID, {'merged', 'first', 'older', 'donor'})]


def held_copy(person, *paths):
    """The stored form of the samples a hold keeps, from the person as it was before."""
    entries = person.get('person_voice_confirmations') or [
        {
            'embedding': person['speaker_embedding'],
            'sample_path': person['speech_samples'][0],
            'transcript': person['speech_sample_transcripts'][0],
            'source': person['speech_sample_source'],
        }
    ]
    return [
        {
            'embedding': entry['embedding'],
            'samples': [entry['sample_path']],
            'transcripts': [entry['transcript']],
            'source': entry['source'],
            'speaker_embedding_model_version': person.get('speaker_embedding_model_version'),
        }
        for entry in entries
        if entry['sample_path'] in paths
    ]


@pytest.mark.parametrize('pooled', [False, True], ids=['one', 'pooled'])
def test_under_a_hold_the_sample_is_hidden_and_kept_until_the_delete_after_it(world, bucket, pooled):  # noqa: F811
    path = add_person(world, 'held', (SOURCE, 'a.wav'), pooled=pooled)
    bucket.files.update({'a.wav', 'b.wav'})
    world.store.rows[path]['speaker_embedding_model_version'] = 'model-1'
    before = deepcopy(world.store.rows[path])
    for _again in range(2):  # A second delete request must not store it twice.
        delete_voice_samples_taught_from(UID, [SOURCE], retain=True)
        assert_forgotten(world, path)
        assert world.store.rows[path]['held_voice_samples'] == held_copy(before, 'a.wav')
    assert bucket.asked == [], 'no file is touched'
    assert 'a.wav' not in Person(**world.store.rows[path]).model_dump_json()

    # The person is taught again from another conversation before the hold ends.
    taught_again = {
        'speech_samples': ['b.wav'],
        'speech_sample_transcripts': ['b'],
        'speaker_embedding': [1.0, 0.0, 0.0],
        'speech_sample_source': {'conversation_id': 'kept', 'segment_ids': ['s1']},
    }
    row = world.store.rows[path]
    row.update(pool_profile(row, taught_again)[0] if pooled else taught_again)
    delete_voice_samples_taught_from(UID, [SOURCE])
    person = world.store.rows[path]
    assert person['held_voice_samples'] == [] and person['speech_samples'] == ['b.wav'] and person['speaker_embedding']
    assert bucket.gone == ['a.wav'] and bucket.files == {'b.wav'}


@pytest.mark.parametrize('late', [False, True])
@pytest.mark.parametrize('stream', [False, True])
def test_the_account_export_leaves_out_what_a_hold_keeps(world, export_env, monkeypatch, late, stream):  # noqa: F811
    path = add_person(world, 'held', (SOURCE, 'a.wav'))
    export_env(datetime(2026, 12, 16, tzinfo=timezone.utc), {}, [])

    def update(_uid):
        delete_voice_samples_taught_from(UID, [SOURCE], retain=True)
        return []

    if late:
        monkeypatch.setattr(data_export, '_list_user_collections', update)
    else:
        update(UID)
    monkeypatch.setattr(data_export, 'get_people', lambda uid, **kwargs: [deepcopy(world.store.rows[path])])
    read = data_export.iter_user_data_export_streaming if stream else data_export.iter_user_data_export
    text = ''.join(read(UID))
    result = json.loads(text)
    assert [person['name'] for person in result['people']] == ['Synthetic held']
    assert result['export_complete'] is False
    assert result['export_notice'] == 'Some data was not included in this copy.'
    assert 'a.wav' not in text and SOURCE not in text


def test_under_a_hold_each_deleted_conversation_adds_only_its_own_sample(world, bucket):  # noqa: F811
    path = add_person(world, 'pooled', (SOURCE, 'a.wav'), ('later', 'b.wav'), ('kept', 'c.wav'), pooled=True)
    base = {'embedding': None, 'samples': [], 'transcripts': [], 'source': {'conversation_id': 'kept'}}
    world.store.rows[path]['person_voice_base'] = base
    before = deepcopy(world.store.rows[path])
    delete_voice_samples_taught_from(UID, [SOURCE], retain=True)
    person = world.store.rows[path]
    assert person['speech_samples'] == ['b.wav', 'c.wav'] and person['speaker_embedding']
    assert person['held_voice_samples'] == held_copy(before, 'a.wav')
    delete_voice_samples_taught_from(UID, ['later'], retain=True)
    person = world.store.rows[path]
    assert (person['speech_samples'], person['speech_sample_transcripts']) == (['c.wav'], ['words of c.wav'])
    assert person['held_voice_samples'] == held_copy(before, 'a.wav', 'b.wav')

    bucket.files.update({'a.wav', 'b.wav', 'c.wav'})
    delete_voice_samples_taught_from(UID, ['later'])
    assert world.store.rows[path]['held_voice_samples'] == held_copy(before, 'a.wav')
    assert bucket.files == {'a.wav', 'c.wav'}


def test_under_a_hold_a_pooled_base_is_kept_whole(world, bucket):  # noqa: F811
    path = add_person(world, 'pooled', ('kept', 'c.wav'), pooled=True)
    base = {
        'embedding': [1.0, 0.0, 0.0],
        'samples': ['a.wav', 'b.wav'],
        'transcripts': ['a', 'b'],
        'source': {'conversation_id': SOURCE, 'segment_ids': ['s1']},
    }
    world.store.rows[path]['person_voice_base'] = deepcopy(base)
    delete_voice_samples_taught_from(UID, [SOURCE], retain=True)
    person = world.store.rows[path]
    assert person['speech_samples'] == ['c.wav'] and person['held_voice_samples'] == [
        {**base, 'speaker_embedding_model_version': None}
    ]


@pytest.mark.parametrize('tapped', [True, False])
def test_a_held_delete_hides_the_voices_of_everything_joined_into_the_conversation(
    taught, bucket, delete_row, monkeypatch, tapped
):
    mark_deleted(taught, 'merged', tapped)
    joined = add_person(taught, 'person-2', ('joined', 'joined.wav'))
    kept = add_person(taught, 'person-3', ('unrelated', 'unrelated.wav'))
    before = deepcopy(taught.store.rows[kept])
    del taught.store.rows[taught.conversation_path]
    row = {
        'sync_merged_from': ['joined'],
        'external_data': {'merge_metadata': {'source_conversation_ids': [SOURCE, 'b']}},
    }
    monkeypatch.setattr(
        merge_conversations.conversations_db, 'get_conversation_raw_snapshot', lambda uid, cid, field_paths: row
    )
    untouched = deepcopy(taught.store.rows)
    merge_conversations.hide_held_voice_samples(UID, 'merged')
    if not tapped:
        assert taught.store.rows == untouched and bucket.asked == []
        return
    for path in (taught.person_path, joined):
        assert_forgotten(taught, path)
        assert len(taught.store.rows[path]['held_voice_samples']) == 1
    assert taught.store.rows[kept] == before and bucket.asked == []


@pytest.mark.parametrize('said', [True, False, None])
def test_what_a_marker_does_not_say_is_not_said_about_what_was_joined_to_it(taught, delete_row, monkeypatch, said):
    """The marker of a source that a merge took over does not say. Its donors must not say more."""
    marker = {} if said is None else {'erases_voice_samples': said}
    taught.store.rows['users', UID, 'deleted_conversations', SOURCE] = {'conversation_id': SOURCE, **marker}
    joined = MagicMock()
    monkeypatch.setattr(merge_conversations.merged_sources, 'claim', lambda uid, cid, listed, **_: list(listed))
    monkeypatch.setattr(merge_conversations.conversation_tombstones, 'record_deletion', joined)
    monkeypatch.setattr(merge_conversations, '_delete_conversation_and_related_data', MagicMock())
    merge_conversations.delete_conversation_with_sync_sources(
        UID, SOURCE, conversation_row={**taught.store.rows[taught.conversation_path], 'sync_merged_from': ['joined']}
    )
    assert joined.call_args_list == [call(UID, 'joined', voice_samples_too=said)]


def test_a_file_that_only_storage_holds_does_not_stop_the_delete(taught, bucket, delete_row):
    before = deepcopy(taught.store.rows[taught.person_path])
    other = add_person(taught, 'person-2', (SOURCE, 'a.wav'))
    bucket.files.add('a.wav')
    bucket.before_delete = storage_hold
    merge_conversations.delete_conversation_with_sync_sources(
        UID, SOURCE, conversation_row=taught.store.rows[taught.conversation_path]
    )
    assert delete_row == [SOURCE] and bucket.files == set(taught.uploads)
    assert_forgotten(taught, other)
    assert_forgotten(taught, taught.person_path)
    held = held_copy(before, *taught.uploads)
    assert taught.store.rows[taught.person_path]['held_voice_samples'] == held

    # Taught again meanwhile: a next try that storage refuses too changes nothing.
    taught.store.rows[taught.person_path].update(
        speech_samples=['b.wav'], speech_sample_source={'conversation_id': 'kept', 'segment_ids': ['s1']}
    )
    bucket.before_delete = storage_hold
    delete_voice_samples_taught_from(UID, [SOURCE])
    person = taught.store.rows[taught.person_path]
    assert person['held_voice_samples'] == held and person['speech_samples'] == ['b.wav']

    delete_voice_samples_taught_from(UID, [SOURCE])  # The hold has ended.
    person = taught.store.rows[taught.person_path]
    assert person['held_voice_samples'] == [] and person['speech_samples'] == ['b.wav']
    assert not bucket.files
