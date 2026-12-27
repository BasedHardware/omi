"""Playable audio for conversations Go Batch published, saved from the audio workerd keeps in staging."""

import asyncio
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import io
from itertools import count
import json
import random
import re
from types import SimpleNamespace
from unittest.mock import Mock
import wave

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from google.api_core.exceptions import NotFound, PreconditionFailed, ServiceUnavailable
import pytest

from database import _client, record_projection_rebuild as record_projection_jobs
from routers import enrichment
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils.batch_pipeline import go_session, go_session_audio, piece_audio, record_projection_rebuild
from utils.batch_pipeline.go_transport import GoAdmissionUnavailable
from utils.conversations.speaker_grouping_storage import protect_segments
from utils.encryption import derive_key
from utils.other import storage

UID = 'synthetic-owner'
SESSION = 'bss_' + 'a' * 64
CID = 'conversation'
START = 1_790_000_000.0
KEYS = ('1' * 64, '2' * 64)


def _wav(seconds):
    output = io.BytesIO()
    with wave.open(output, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b'\x01\x00' * int(seconds * 16000))
    return output.getvalue()


def _segment(key, name, start, end, scope=None):
    unit = f'final:batch:{key}'
    row = {'id': name, 'text': name, 'start': start, 'end': end, 'speaker': 'SPEAKER_00', 'speaker_id': 0}
    row.update(is_user=False, person_id=None, speaker_id_scope=scope or unit)
    row['provider_speaker'] = {'id': 0, 'scope': unit}
    protect_segments([row], UID)  # Stored rows carry the original speaker only sealed.
    return row


class Bucket:
    """The owner's private bucket: names, their metadata and hooks around each upload.

    A test may add a bare name: an object somebody else wrote, without the metadata of a save.
    """

    name = 'private'

    def __init__(self):
        self.names, self.metadata, self.before, self.after = set(), {}, None, None
        self.payloads = {}
        self.generations, self.versions = {}, count(1001)

    def blob(self, name):
        return _Blob(self, name)

    def list_blobs(self, prefix, start_offset='', end_offset='~', **_options):
        blobs = [_Blob(self, n) for n in sorted(self.names) if n.startswith(prefix) and start_offset <= n < end_offset]
        for blob in blobs:
            blob.reload()
        return blobs

    def purge(self, uid, cid, **_options):
        self.names = {n for n in self.names if not n.startswith(f'chunks/{uid}/{cid}/')}

    def held_by(self):
        return {n.split('/')[2] for n in self.names if n.startswith('chunks/')}


class _Blob:
    def __init__(self, bucket, name):
        self.bucket, self.name, self.metadata = bucket, name, None
        self.generation = self.metageneration = None

    def reload(self, **_options):
        if self.name not in self.bucket.names:
            raise NotFound('no object')
        self.metadata = self.bucket.metadata.get(self.name)
        self.generation, self.metageneration = self.bucket.generations.get(self.name), 1

    def upload_from_string(self, payload, *, if_generation_match, **_options):
        assert if_generation_match == 0  # Create-only: the save never replaces an object.
        _, _uid, cid, file = self.name.split('/')
        start = float(file.split('.opus')[0])
        if self.bucket.before:
            self.bucket.before(cid, start)
        if self.name in self.bucket.names:
            raise PreconditionFailed('exists')
        self.bucket.names.add(self.name)
        self.bucket.metadata[self.name], self.bucket.payloads[self.name] = dict(self.metadata), payload
        self.generation = self.bucket.generations[self.name] = next(self.bucket.versions)
        self.metageneration = 1
        if self.bucket.after:
            self.bucket.after(cid, start)

    def delete(self, *, if_generation_match=None, if_metageneration_match=None, **_options):
        assert if_metageneration_match == (1 if if_generation_match else None)  # Both, or a purge of the whole folder.
        if if_generation_match and self.bucket.generations.get(self.name) != if_generation_match:
            raise PreconditionFailed('another generation', response=SimpleNamespace())
        self.bucket.names.discard(self.name)


class _World:
    """workerd, the staging bucket, the owner's bucket and Firestore, all in memory."""

    def __init__(self):
        self.client = StrictFirestore(
            {
                ('users', UID): {'data_protection_level': 'standard', 'private_cloud_sync_enabled': True},
                ('users', UID, 'conversations', CID): {
                    'id': CID,
                    'status': 'completed',
                    'sync_batch_session_id': SESSION,
                    'data_protection_level': 'standard',
                    'private_cloud_sync_enabled': True,
                    'started_at': datetime.fromtimestamp(START, timezone.utc),
                    'transcript_segments': [
                        _segment(KEYS[0], 'a0', 1.0, 2.0),
                        _segment(KEYS[0], 'a1', 3.0, 4.0),
                        _segment(KEYS[1], 'b0', 11.0, 12.0),
                    ],
                },
            }
        )
        self.staged, self.bucket, self.projected, self.relisted = {}, Bucket(), [], []
        self.states, self.finished, self.gone, self.routed = {}, 0, False, True
        self.fetches, self.fetch_error, self.on_fetch, self.on_settle = [], None, None, None
        self.chunks, self.asked, self.old_workerd = [], [], False
        self.listed, self.checked = set(), []  # Conversations on workerd's leave-out list; what it was asked about.
        for i, (key, segments) in enumerate(zip(KEYS, (2, 1))):
            self.stage(key, 10.0)
            start = START + 10 * i
            uri = f'gs://staging/{self.name(key)}#7'
            self.chunks.append(
                {'key': key, 'capture_start': start, 'capture_end': start + 10, 'audio_uri': uri, 'segments': segments}
            )

    @property
    def user(self):
        return self.client.rows[('users', UID)]

    @property
    def row(self):
        return self.client.rows[('users', UID, 'conversations', CID)]

    @property
    def stored(self):
        """``{timestamp: (seconds, protection level)}`` of what saves wrote, for one conversation."""
        found = {}
        for name in self.bucket.names:
            level = 'enhanced' if name.endswith('.enc') else 'standard'
            samples = int((self.bucket.metadata.get(name) or {}).get('v2_samples', 0))
            found[name.split('/')[3].split('.opus')[0]] = (samples / 16000, level)
        return found

    def name(self, key):
        owner = hashlib.sha256(UID.encode()).hexdigest()
        return f'batch-pipeline/batch_pipeline_dev/session-staging/owners/{owner}/{key}/audio'

    def stage(self, key, seconds, bound=None, wav=None):
        nonce = b'n' * 12
        body = f'audio:{bound or key}:'.encode() + (wav or _wav(seconds))
        self.staged[self.name(key)] = base64.b64encode(nonce + AESGCM(derive_key(UID)).encrypt(nonce, body, None))

    def blob(self, name, generation=None):
        assert generation == 7 or name not in self.staged

        def download(**_options):
            self.fetches.append(name)
            if self.fetch_error:
                raise self.fetch_error
            if self.on_fetch:
                self.on_fetch()
            if name not in self.staged:
                raise NotFound('gone')
            return self.staged[name]

        return SimpleNamespace(download_as_bytes=download, exists=lambda: name in self.staged)

    def workerd(self, _method, path, uid, body, **_options):
        request = json.loads(body)
        assert uid == UID and request['session'] == SESSION
        if not self.routed:
            return None
        if self.gone:
            return {'version': 1, 'gone': True}
        if path == go_session.AUDIO_SAVED_PATH:
            if self.on_settle:
                self.on_settle()
            assert set(request) <= {'session', 'pieces', 'finished', 'into'}  # It refuses any other field.
            self.checked.append(request.get('into', CID))
            if {CID, request.get('into', CID)} & self.listed:
                return {'version': 1, 'saved': False}
            for state, keys in request['pieces'].items():
                self.states.update({key: state for key in keys if self.states.get(key) != 'saved'})
            self.finished += request['finished']
            return {'version': 1, 'saved': True}
        if path == go_session.AUDIO_OWNED_PATH:
            if self.old_workerd:
                return None  # Its answer to an unknown route is 404.
            assert 0 < len(request['keys']) <= go_session.AUDIO_PIECES_PER_CALL
            assert all(re.fullmatch('[0-9a-f]{64}', key) for key in request['keys'])  # It refuses any other.
            self.asked.append(request['keys'])
            mine = {chunk['key'] for chunk in self.chunks if self.states.get(chunk['key']) != 'sync_off'}
            recorded = [key for key in request['keys'] if self.states.get(key) == 'saved']
            return {'version': 1, 'owned': set(request['keys']) <= mine, 'recorded': recorded}
        assert path == go_session.AUDIO_PATH
        looked_at_again = (
            None,
            'no_retained_text',
            'conflict',
            'row_sync_off',
            'unlisted_card',
        )  # sessionstore's ``unsavedAudio``.
        assert set(request) <= {'session', 'after', 'saved'}
        wanted = (*looked_at_again, 'saved', 'staged_missing') if request.get('saved') else looked_at_again
        listed = [{**c, 'saved': self.states.get(c['key']) == 'saved'} for c in self.chunks]
        listed = [chunk for chunk in listed if self.states.get(chunk['key']) in wanted]
        rows = [chunk for chunk in listed if chunk['key'] > request['after']]
        reply = {'version': 1, 'conversation_id': CID}
        return {**reply, 'chunks': rows[:1], 'more': len(rows) > 1}  # One chunk a page.


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    world = _World()
    monkeypatch.setattr(_client, '_firestore_client', world.client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', world.client)  # The account gate.
    artifacts = SimpleNamespace(bucket=world, bucket_name='staging', namespace='batch_pipeline_dev')
    monkeypatch.setattr(go_session_audio, 'artifacts_for', lambda _store: artifacts)
    monkeypatch.setattr(go_session, '_call', world.workerd)
    monkeypatch.setattr(storage, 'get_private_cloud_sync_bucket', lambda: world.bucket)
    monkeypatch.setattr(storage, 'encode_pcm_to_opus', _encode)
    project = lambda uid, cid, _row, on_listing, **_: (on_listing(), world.projected.append((uid, cid)))
    monkeypatch.setattr(go_session_audio, 'persist_sync_playback', project)
    monkeypatch.setattr(record_projection_jobs, 'mark_due', lambda uid, cid: world.relisted.append((uid, cid)))
    return world


def save(**options):
    return go_session_audio.save(UID, SESSION, **options)


@pytest.mark.parametrize(
    'owner, conversation, expected',
    [('standard', 'standard', 'standard'), ('enhanced', 'standard', 'enhanced'), ('standard', 'enhanced', 'enhanced')],
)
def test_each_chunk_is_stored_at_the_stricter_protection(world, owner, conversation, expected):
    world.user['data_protection_level'], world.row['data_protection_level'] = owner, conversation
    assert save() == {'stored': 2, 'saved': 1}
    assert world.stored == {'1790000000.000': (10.0, expected), '1790000010.000': (10.0, expected)}
    assert world.projected == [(UID, CID)] and world.finished == 1
    assert world.states == dict.fromkeys(KEYS, 'saved')


def test_a_second_save_reads_and_writes_no_audio(world):
    save()
    fetched, names = list(world.fetches), set(world.bucket.names)
    assert save() == {'saved': 1}
    assert world.fetches == fetched and world.bucket.names == names and world.finished == 2


def test_a_save_repeated_before_its_answer_arrived_finds_its_own_audio(world):
    save()
    world.states.clear()
    before = dict(world.bucket.metadata)
    assert save() == {'present': 2, 'saved': 1}
    assert world.bucket.metadata == before and world.states == dict.fromkeys(KEYS, 'saved')


def test_audio_files_never_stand_in_for_the_stored_objects(world):
    world.row['audio_files'] = [{'id': 'f', 'chunk_timestamps': [START, START + 10], 'duration': 20}]
    assert save() == {'stored': 2, 'saved': 1}
    assert set(world.stored) == {'1790000000.000', '1790000010.000'}


def _encode(pcm, complexity=9):
    """Like libopus, the bytes depend on the effort. 9 is its default."""
    return b'opus%d' % complexity + pcm


def stored_metadata(world, **changes):
    """What a save of the first piece stores, with some fields changed or, for None, missing."""
    save()
    (name,) = [n for n in world.bucket.names if '1790000000.000' in n]
    fields = {**world.bucket.metadata[name], **changes}
    world.bucket.names, world.bucket.metadata, world.states = {name}, {}, {}
    world.bucket.metadata[name] = {key: value for key, value in fields.items() if value is not None}
    world.projected.clear()
    return name


OTHER_AUDIO = {
    'other content': {'sha256': 'x', 'pcm_sha256': 'y'},
    'other content in an older save': {'sha256': 'x', 'pcm_sha256': None},
    'other content, shorter': {'v2_samples': '80000'},
    'a longer recording': {'v2_samples': '160001'},
    'another start': {'v2_start': '1789999999.9'},
    'no content hash': {'sha256': None, 'pcm_sha256': None},
    'no length': {'v2_samples': None},
    'another sample rate': {'v2_sample_rate': '8000'},
}


@pytest.mark.parametrize('case', OTHER_AUDIO)
def test_other_audio_under_a_pieces_name_is_kept_and_the_piece_is_saved_beside_it(world, case):
    name = stored_metadata(world, **OTHER_AUDIO[case])
    before = dict(world.bucket.metadata[name])
    assert save() == {'stored': 2, 'saved': 1}
    assert world.bucket.metadata[name] == before and len(world.bucket.names) == 3
    assert f'chunks/{UID}/{CID}/1790000000.001.opus' in world.bucket.names
    assert world.states == dict.fromkeys(KEYS, 'saved')
    assert world.projected == [(UID, CID)]  # The session's other audio is still listed.
    world.states.clear()
    assert save() == {'present': 2, 'saved': 1}  # A repeat adds nothing.


def test_a_piece_with_no_free_name_near_its_start_stays_owed(world):
    taken = [f'chunks/{UID}/{CID}/1790000000.{ms:03}.opus' for ms in range(piece_audio.BESIDE + 1)]
    world.bucket.names.update(taken)
    conflicts = go_session_audio.PIECES.labels('conflict')._value.get()
    assert save() == {'conflict': 1, 'stored': 1, 'saved': 1}
    assert go_session_audio.PIECES.labels('conflict')._value.get() == conflicts + 1
    assert save() == {'conflict': 1, 'saved': 1}  # Looked at again whenever the session is saved.
    world.bucket.names.discard(taken[0])
    assert save() == {'stored': 1, 'saved': 1} and world.states[KEYS[0]] == 'saved'


def test_live_capture_audio_with_the_same_encoded_bytes_counts_as_saved(world):
    """Live capture keeps only the hash of its own encoding, which a save makes at another effort."""
    ours = stored_metadata(world, pcm_sha256=None)
    samples = int(world.bucket.metadata[ours]['v2_samples'])
    theirs = hashlib.sha256(_encode(b'\x01\x00' * samples)).hexdigest()
    assert world.bucket.metadata[ours].pop('sha256') != theirs
    world.bucket.metadata[ours]['sha256'] = theirs
    assert save() == {'present': 1, 'stored': 1, 'saved': 1}


def test_audio_saved_before_the_protection_level_changed_is_not_saved_twice(world):
    save()
    world.states.clear()
    world.user['data_protection_level'] = 'enhanced'
    assert save() == {'present': 2, 'saved': 1} and len(world.bucket.names) == 2


def test_an_object_that_vanishes_after_refusing_the_upload_is_retried(world):
    def appears_then_vanishes(cid, _start):
        world.bucket.names.add(f'chunks/{UID}/{cid}/1790000000.000.opus')
        world.bucket.before = None

    class Vanishing(_Blob):
        def upload_from_string(self, *args, **options):
            try:
                super().upload_from_string(*args, **options)
            except PreconditionFailed:
                self.bucket.names.clear()
                raise

    world.bucket.before = appears_then_vanishes
    world.bucket.blob = lambda name: Vanishing(world.bucket, name)
    with pytest.raises(ConnectionError) as raised:
        save()
    assert go_session_audio.transient(raised.value) and world.states == {} and world.finished == 0
    assert save() == {'stored': 2, 'saved': 1}


def test_a_piece_that_finished_late_is_saved_by_the_next_save(world):
    early, late = world.chunks
    world.chunks = [late]  # The piece captured first is still being transcribed.
    assert save() == {'stored': 1, 'saved': 1}
    world.chunks = [early, late]
    assert save() == {'stored': 1, 'saved': 1}
    assert set(world.stored) == {'1790000000.000', '1790000010.000'} and len(world.fetches) == 2


def test_text_that_moves_into_the_conversation_later_gets_its_audio(world):
    segments = world.row['transcript_segments']
    world.row['transcript_segments'] = segments[2:]
    assert save() == {'no_retained_text': 1, 'stored': 1, 'saved': 1}
    assert world.states == {KEYS[0]: 'no_retained_text', KEYS[1]: 'saved'}
    world.row['transcript_segments'] = segments
    assert save() == {'stored': 1, 'saved': 1} and world.states[KEYS[0]] == 'saved'


def test_a_save_lists_the_bucket_once_whatever_its_size(world):
    for index in range(3, 8):
        _add_piece(world, index)
    listings = go_session_audio.LISTINGS._value.get()
    assert save() == {'stored': 7, 'saved': 1}
    assert go_session_audio.LISTINGS._value.get() == listings + 1


def _add_piece(world, index):
    key = f'{index:x}' * 64
    world.stage(key, 10.0)
    start = 10 * (index - 1)
    uri = f'gs://staging/{world.name(key)}#7'
    span = {'capture_start': START + start, 'capture_end': START + start + 10}
    world.chunks.append({'key': key, **span, 'audio_uri': uri, 'segments': 1})
    world.row['transcript_segments'].append(_segment(key, f's{index}', start + 1.0, start + 2.0))


def test_a_long_save_records_its_progress_and_a_repeat_lists_what_it_did_not(world, monkeypatch):
    monkeypatch.setattr(go_session_audio, 'BATCH', 1)
    _add_piece(world, 3)
    fetches = world.fetches

    def dies_after_the_second_piece():  # The first is recorded once the second one's look at the settings confirms it.
        if len(fetches) == 3:
            raise ServiceUnavailable('later')

    world.on_fetch = dies_after_the_second_piece
    with pytest.raises(ServiceUnavailable):
        save()
    assert world.states == {KEYS[0]: 'saved'} and world.finished == 0 and world.projected == []
    world.on_fetch = None
    world.chunks[2]['segments'] = 0  # Nothing else is stored, and the first two pieces still have to be listed.
    assert save() == {'present': 1, 'no_words': 1, 'saved': 1}
    assert world.projected == [(UID, CID)] and world.finished == 1


def test_only_the_retained_part_of_a_chunk_is_stored(world):
    world.row['transcript_segments'] = [_segment(KEYS[0], 'a1', 3.0, 4.0)]
    assert save() == {'stored': 1, 'no_retained_text': 1, 'saved': 1}
    assert world.stored == {'1790000003.000': (1.0, 'standard')}
    assert save() == {'no_retained_text': 1, 'saved': 1}


def test_split_and_named_segments_still_store_the_whole_chunk(world):
    scope = f'final:batch:conversation:{CID}'
    named = [{**s, 'speaker_id_scope': scope} for s in world.row['transcript_segments']]
    world.row['transcript_segments'] = named
    assert save() == {'stored': 2, 'saved': 1}
    assert world.stored['1790000000.000'][0] == 10.0


def test_audio_that_expired_from_staging_is_recorded_and_not_asked_for_again(world):
    world.staged.pop(world.name(KEYS[0]))
    world.chunks[1]['audio_uri'] = ''
    assert save() == {'staged_missing': 2, 'saved': 1}
    assert world.stored == {} and world.states == dict.fromkeys(KEYS, 'staged_missing') and world.finished == 1
    assert save() == {'saved': 1}


def test_a_missing_copy_reports_when_the_newest_was_uploaded(world, monkeypatch):
    monkeypatch.setattr(go_session_audio, '_newest_missing', 0.0)
    shown = lambda: go_session_audio.NEWEST_MISSING.collect()[0].samples[0].value
    go_session_audio.NEWEST_MISSING.set(0)
    world.chunks[1]['audio_uri'] = ''
    save()
    assert shown() == 0  # Never uploaded, or already erased: there is no copy to date.
    for generation in (1_790_000_500_250_000, 1_790_000_100_000_000):
        world.chunks[0]['audio_uri'] = f'gs://staging/{world.name(KEYS[0])}#{generation}'
        world.staged.pop(world.name(KEYS[0]), None)
        world.states.clear()
        assert save() == {'staged_missing': 2, 'saved': 1}
        assert shown() == 1_790_000_500.25


def test_a_conversation_left_out_is_never_written(world):
    world.listed = {CID}
    assert save() == {'left_out': 1}
    assert world.stored == {} and world.states == {} and world.projected == [] and world.finished == 0
    assert len(world.fetches) == len(world.checked) == 1  # The first refusal ends it.


def test_a_person_left_out_during_the_save_keeps_nothing_of_it(world):
    asked = iter([None, lambda: world.listed.add(CID)])  # Before the first upload, and before the listing.
    world.on_settle = lambda: (next(asked) or (lambda: None))()
    counts = save()
    assert counts['left_out'] == 1 and not counts.get('stored') and 'saved' not in counts
    assert world.stored == {} and world.projected == [] and world.states == {} and world.finished == 0


def test_only_what_workerd_never_recorded_is_erased(world, monkeypatch):
    monkeypatch.setattr(go_session_audio, 'BATCH', 1)
    asked = iter([None, None, lambda: world.listed.add(CID)])
    world.on_settle = lambda: (next(asked) or (lambda: None))()
    assert save()['left_out'] == 1
    assert set(world.stored) == {'1790000000.000'} and world.states == {KEYS[0]: 'saved'} and world.projected == []


def test_a_refused_part_of_a_save_ends_it(world, monkeypatch):
    monkeypatch.setattr(go_session_audio, 'BATCH', 1)
    _add_piece(world, 3)
    asked = iter([None, lambda: world.listed.add(CID)])
    world.on_settle = lambda: (next(asked) or (lambda: None))()
    assert save()['left_out'] == 1
    assert len(world.fetches) == 2 and world.stored == {} and world.states == {}


def test_sound_found_in_place_is_not_erased_when_left_out(world):
    save()
    stored = dict(world.stored)
    world.states.clear()
    world.listed = {CID}
    assert save() == {'left_out': 1}
    assert world.stored == stored


def test_a_refusal_ends_a_save_that_found_sound_in_place(world):
    save()
    stored = dict(world.stored)
    world.states.clear()
    _add_piece(world, 3)
    before, asked = len(world.checked), iter([None, lambda: world.listed.add(CID)])
    world.on_settle = lambda: (next(asked, None) or (lambda: None))()
    counts = save()
    assert counts['left_out'] == 1 and counts['present'] == 2
    assert world.stored == stored and world.states == {} and world.finished == 1  # The first save's.
    assert len(world.checked) == before + 2  # The states of what it found are not sent after the refusal.


def test_sync_turned_off_before_the_write_stores_nothing(world):
    world.user['private_cloud_sync_enabled'] = False
    assert save() == {'sync_off': 1}
    assert world.stored == {} and world.fetches == [] and world.states == dict.fromkeys(KEYS, 'sync_off')


def test_sync_turned_off_during_the_fetch_stores_nothing(world):
    world.on_fetch = lambda: world.user.update(private_cloud_sync_enabled=False)
    assert save() == {'sync_off': 1}
    assert world.stored == {} and world.projected == [] and world.states == dict.fromkeys(KEYS, 'sync_off')


def test_end_to_end_encryption_stores_nothing(world):
    world.user['data_protection_level'] = 'e2ee'
    (outcome,) = save()
    assert outcome in ('sync_off', 'unsupported_protection')
    assert world.stored == {} and world.fetches == [] and world.states == dict.fromkeys(KEYS, outcome)


@pytest.mark.parametrize('change', ['tombstone', 'removed', 'other_session', 'workerd'])
def test_a_deleted_conversation_gets_no_audio(world, change):
    if change == 'tombstone':
        world.client.rows[('users', UID, 'deleted_conversations', CID)] = {'deleted': True}
    elif change == 'removed':
        world.client.rows.pop(('users', UID, 'conversations', CID))
    elif change == 'other_session':
        world.row['sync_batch_session_id'] = 'bss_' + 'b' * 64
    else:
        world.gone = True
    assert save() == {'gone': 1}
    assert world.stored == {} and world.fetches == []


def test_a_conversation_deleted_during_the_write_is_not_acknowledged(world):
    tombstone = lambda: world.client.rows.update({('users', UID, 'deleted_conversations', CID): {'deleted': True}})
    world.on_fetch = tombstone
    assert save()['target_changed'] == 1  # The delete path erases the audio; this request only stays owed.
    assert world.finished == 0 and world.states == {} and world.projected == []
    assert save() == {'gone': 1} and world.states == dict.fromkeys(KEYS, 'gone')


def test_an_account_being_deleted_gets_no_audio(world):
    world.client.rows[('batch_pipeline_privacy', UID)] = {'state': 'deleting', 'generation': 1}
    blocked = Mock(side_effect=go_session_audio.BatchPrivacyBlocked('account_deleting'))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(go_session_audio, 'assert_batch_write_allowed', blocked)
        assert save() == {'blocked': 1}
    assert world.stored == {} and world.fetches == [] and world.states == {} and world.finished == 0
    assert blocked.call_args.kwargs['live'] is True


def _later(*_args):
    raise ServiceUnavailable('later')


@pytest.mark.parametrize('where', ['fetch', 'store'])
def test_temporary_failures_stay_owed(world, where):
    if where == 'fetch':
        world.fetch_error = ServiceUnavailable('later')
    else:
        world.bucket.before = _later
    with pytest.raises(Exception) as raised:
        save()
    assert go_session_audio.transient(raised.value) and world.finished == 0 and world.states == {}
    world.fetch_error = world.bucket.before = None
    assert save() == {'stored': 2, 'saved': 1}


def test_one_unreadable_chunk_does_not_hold_back_the_others(world):
    world.stage(KEYS[0], 10.0, bound='3' * 64)
    outcome = save()
    assert outcome['stored'] == 1 and outcome['failed'] >= 1
    assert set(world.stored) == {'1790000010.000'}
    assert world.states == {KEYS[1]: 'saved'} and world.finished == 0  # The session stays owed.
    assert world.projected == [(UID, CID)]


def test_dry_run_checks_every_piece_and_writes_nothing(world):
    world.row['audio_files'] = [{'id': 'f'}]
    name = stored_metadata(world)
    before, finished = json.dumps(sorted(map(str, world.client.rows.items()))), world.finished
    assert save(dry_run=True) == {'present': 1, 'stored': 1, 'saved': 1}
    world.bucket.metadata[name].pop('v2_samples')
    assert save(dry_run=True) == {'stored': 2, 'saved': 1}  # Other audio has the name: the save goes beside it.
    taken = {f'chunks/{UID}/{CID}/1790000000.{ms:03}.opus' for ms in range(piece_audio.BESIDE + 1)}
    world.bucket.names.update(taken)
    world.staged.clear()
    assert save(dry_run=True) == {'conflict': 1, 'staged_missing': 1, 'saved': 1}
    assert world.bucket.names == taken and world.finished == finished and world.projected == []
    assert json.dumps(sorted(map(str, world.client.rows.items()))) == before and world.states == {}


def test_a_row_published_before_the_flag_gets_it_with_its_audio(world):
    world.row.pop('private_cloud_sync_enabled')
    assert save(dry_run=True) == {'stored': 2, 'saved': 1}
    assert 'private_cloud_sync_enabled' not in world.row
    assert save() == {'stored': 2, 'saved': 1}
    assert world.row['private_cloud_sync_enabled'] is True


@pytest.mark.parametrize('case', ['row_opted_out', 'owner_opted_out', 'opted_out_meanwhile'])
def test_the_flag_never_overrides_a_refusal(world, case):
    if case == 'row_opted_out':
        world.row['private_cloud_sync_enabled'] = False
    else:
        world.row.pop('private_cloud_sync_enabled')
    off = lambda: world.user.update(private_cloud_sync_enabled=False)
    if case == 'owner_opted_out':
        off()
    elif case == 'opted_out_meanwhile':
        world.on_fetch = off
    save()
    assert world.row.get('private_cloud_sync_enabled') is not True


def _card(recording, existing=None):
    """The visible card v3 builds from one hidden recording."""
    from utils.conversations.v3 import outline, planner

    recordings = {CID: {**recording, 'id': CID}}
    groups = outline.stretches(list(recordings.values()), recording['started_at'] + timedelta(hours=1))
    entry = {'first_line': 1, 'kind': 'conversation', 'title': 'A', 'line': ''}
    window = planner.windows(groups, [[entry]])[0]
    return planner.build(UID, window, recordings, existing)


def test_a_v3_card_plays_the_audio_saved_on_its_hidden_recording(world, monkeypatch):
    from utils.conversations.v3 import audio, triggers

    world.row.update(recording=True, source='omi', finished_at=world.row['started_at'] + timedelta(seconds=20))
    world.row.pop('private_cloud_sync_enabled')
    card = _card(world.row)  # Built when the text landed, before its audio was saved.
    assert card['recording_pieces'] == [] and 'private_cloud_sync_enabled' not in card
    cid = card['id']
    claims = [{'conversation_id': cid, **span} for span in card.pop('_v3_claims')[CID]]
    world.row['claims'] = claims
    path = ('users', UID, 'conversations', cid)
    world.client.rows[path] = card

    def discover(_uid, rid, **_options):
        assert rid == CID
        stamps = sorted(map(float, world.stored))
        file = {'id': 'file', 'chunk_timestamps': stamps, 'duration': 20.0}
        return [], [], [SimpleNamespace(model_dump=lambda: file)], True

    def apply(_uid, rid, payload, *, expected_audio_files):
        world.client.rows[('users', UID, 'conversations', rid)].update(payload)
        return True

    def rebuild_card(_uid, rid, **_options):
        assert world.row['private_cloud_sync_enabled'] is True  # Marked before the wake.
        rebuilt = _card(world.row, world.client.rows[path])
        rebuilt.pop('_v3_claims')
        world.client.rows[path] = rebuilt

    monkeypatch.setattr(go_session_audio, 'persist_sync_playback', record_projection_rebuild.persist_sync_playback)
    monkeypatch.setattr(record_projection_rebuild, 'discover', discover)
    monkeypatch.setattr(record_projection_rebuild.jobs, 'preflight_projection', lambda *_args: True)
    monkeypatch.setattr(record_projection_rebuild.jobs, 'apply_projection', apply)
    monkeypatch.setattr(triggers, 'changed', rebuild_card)
    assert save() == {'stored': 2, 'saved': 1}

    visible = world.client.rows[path]
    assert visible['private_cloud_sync_enabled'] is True
    # The decoded read also lists photos, which the strict store does not model.
    read = lambda _uid, rid: dict(world.client.rows[('users', UID, 'conversations', rid)])
    monkeypatch.setattr(go_session_audio.conversations_db, 'get_conversation', read)
    parts = audio.playback_snapshot(UID, visible)['_v3_playback_parts']
    assert [part['recording_id'] for part in parts] == [CID]
    assert parts[0]['intervals'] == [(1.0, 12.0)] and parts[0]['source']['chunk_timestamps'] == [START, START + 10]


def test_a_list_over_its_limit_is_given_up_at_once(world, monkeypatch):
    monkeypatch.setattr(go_session_audio, 'persist_sync_playback', lambda *_args, on_listing, **_: 'too_large')
    assert save() == {'stored': 2, 'unlisted': 1} and world.finished


@pytest.mark.parametrize('outcome', ['error', 'deferred', 'held'])
def test_an_unwritten_list_leaves_the_session_owed(world, monkeypatch, outcome):
    """Nothing drains the list repair queue in production, so only another save can make the recording play."""
    monkeypatch.setattr(go_session_audio, 'persist_sync_playback', lambda *_args, on_listing, **_: outcome)
    with pytest.raises(GoAdmissionUnavailable) as raised:
        save()
    assert go_session_audio.transient(raised.value) and len(world.stored) == 2 and not world.finished
    given_up = go_session_audio.SESSIONS.labels('unlisted')._value.get()
    assert world.states == dict.fromkeys(KEYS, 'saved')  # Recorded before the list, and never uploaded again.
    assert save(last_try=True) == {'unlisted': 1} and world.finished
    assert go_session_audio.SESSIONS.labels('unlisted')._value.get() == given_up + 1
    world.finished = 0
    world.states.clear()
    listed = []
    monkeypatch.setattr(
        go_session_audio, 'persist_sync_playback', lambda _uid, cid, *_args, on_listing, **_: listed.append(cid)
    )
    assert save() == {'present': 2, 'saved': 1}
    assert listed == [CID] and world.finished


def _post(payload, retry_count=0):
    async def body():
        return payload

    return asyncio.run(enrichment._run_enrichment(SimpleNamespace(json=body), SimpleNamespace(path=''), retry_count))


def test_route_consumes_retries_and_refuses(monkeypatch):
    calls = Mock()
    monkeypatch.setattr(go_session_audio, 'save', calls)
    payload = {'kind': 'go_session_audio', 'uid': UID, 'session': SESSION}
    assert _post(payload).status_code == 200
    calls.assert_called_once_with(UID, SESSION, last_try=False)
    assert _post(payload, enrichment.LAST_AUDIO_RETRY).status_code == 200
    assert calls.call_args.kwargs == {'last_try': True}
    calls.side_effect = GoAdmissionUnavailable('later')
    assert _post(payload).status_code == 409
    calls.side_effect = KeyError('bug')
    with pytest.raises(KeyError):
        _post(payload)
    calls.reset_mock()
    for bad in ({'uid': 'a/b'}, {'uid': ''}, {'uid': 3}, {'session': 'bss_x'}, {'extra': 1}, {'kind': 'enrichment'}):
        assert _post({**payload, **bad}).status_code == 400
    calls.assert_not_called()


def test_a_worker_without_the_route_is_retried_not_treated_as_gone(world):
    world.routed = False
    with pytest.raises(GoAdmissionUnavailable):
        go_session.unsaved_audio(UID, SESSION)


def of_first(samples):
    """What a save of only the first ``samples`` of the first piece would have stored."""
    return {'v2_samples': str(samples), 'pcm_sha256': hashlib.sha256(b'\x01\x00' * samples).hexdigest()}


def test_a_piece_adds_exact_samples_across_occupied_starts(world):
    first = stored_metadata(world, **of_first(80001))
    before = dict(world.bucket.metadata[first])
    assert save() == {'stored': 2, 'saved': 1}
    tail = f'chunks/{UID}/{CID}/{START + 5:.3f}.opus'
    assert world.bucket.metadata[first] == before
    assert int(world.bucket.metadata[tail]['v2_samples']) == 79999
    assert float(world.bucket.metadata[tail]['v2_start']) == START + 80001 / 16000
    world.states.clear()
    assert save() == {'present': 2, 'saved': 1}
    world.bucket.metadata[tail].update(of_first(32000))
    world.states.clear()
    assert save() == {'stored': 1, 'present': 1, 'saved': 1}
    last = world.bucket.metadata[f'chunks/{UID}/{CID}/{START + 7:.3f}.opus']
    assert int(last['v2_samples']) == 47999
    assert float(last['v2_start']) == START + 112001 / 16000
    world.states.clear()
    assert save() == {'present': 2, 'saved': 1}


def test_tail_uses_only_the_suffix_and_sync_off_erases_only_that_generation(world):
    name = stored_metadata(world, **of_first(80000))
    world.bucket.after = lambda *_: world.user.update(private_cloud_sync_enabled=False)
    erased = go_session_audio.PIECES.labels('erased')._value.get()
    assert save() == {'stored': 0, 'sync_off': 1}
    assert go_session_audio.PIECES.labels('erased')._value.get() == erased + 1
    assert world.bucket.names == {name}
    assert world.states == dict.fromkeys(KEYS, 'sync_off')
    # Another save may have listed what this one erased: the list is rebuilt once sync is on again.
    assert world.relisted == [(UID, CID)]


def test_an_erased_piece_stays_erased_when_the_list_repair_cannot_be_queued(world, monkeypatch):
    monkeypatch.setattr(record_projection_jobs, 'mark_due', Mock(side_effect=ServiceUnavailable('busy')))
    world.bucket.after = lambda *_: world.user.update(private_cloud_sync_enabled=False)
    assert save() == {'stored': 0, 'sync_off': 1}
    assert not world.bucket.names


@pytest.fixture
def store(world):
    created = []

    found = []

    def run(pcm):
        return piece_audio.store(UID, CID, START, pcm, 'standard', created.append, on_found=found.append)

    run.created, run.found = created, found
    return run


def _sound(seed, seconds):
    return random.Random(seed).randbytes(2 * int(seconds * 16000))


def test_a_longer_piece_adds_only_its_exact_rest(store):
    a, b = _sound('a', 5.0001), _sound('b', 5)
    assert [store(a), store(a + b), store(a + b)] == ['stored', 'stored', 'present']
    assert len(store.created) == 2
    assert store.created[1].metadata['pcm_sha256'] == hashlib.sha256(b).hexdigest()
    first, rest = (blob.name for blob in store.created)
    assert [blob.name for blob in store.found] == [first, first, rest]


@pytest.mark.parametrize('first, second', [(5, 10), (10, 5), (5, 5)])
def test_other_audio_at_the_same_start_is_saved_whole_beside_it(store, first, second):
    other = _sound('other', second)
    assert [store(_sound('a', first)), store(other)] == ['stored', 'stored'] and store.found == []
    assert store(other) == 'present' and [blob.name for blob in store.found] == [store.created[1].name]
    assert len(store.created) == 2
    assert store.created[1].metadata['pcm_sha256'] == hashlib.sha256(other).hexdigest()
    assert store.created[1].name.endswith('.001.opus') and float(store.created[1].metadata['v2_start']) == START + 0.001


@pytest.mark.parametrize('samples', [8, 9, 16000])
def test_a_rest_too_short_for_its_own_name_is_saved_beside_it(store, samples):
    silence = bytes(2 * samples)
    assert store(silence[:8]) == 'stored'
    assert store(silence) == 'stored'  # Eight samples are the first four twice, under one name.
    assert [int(blob.metadata['v2_samples']) for blob in store.created] == [4, samples - 4]


def test_a_stored_object_on_another_clock_proves_no_first_part(store):
    sound = _sound('a', 10)
    assert store(sound[:160000]) == 'stored'
    assert piece_audio.store(UID, CID, START + 0.0002, sound, 'standard', store.created.append) == 'stored'
    assert [int(blob.metadata['v2_samples']) for blob in store.created] == [80000, 160000]


def test_a_shorter_piece_is_not_proven_by_a_longer_one(store):
    sound = _sound('a', 10)
    assert [store(sound), store(sound[:160000]), store(sound[:160000])] == ['stored', 'stored', 'present']


def test_other_audio_where_the_rest_would_start_does_not_stop_the_piece(store):
    a, b, c = _sound('a', 5), _sound('b', 2), _sound('c', 3)
    assert [store(a), store(a + b), store(a + c), store(a + b + c)] == ['stored'] * 4
    kept = [blob.metadata['pcm_sha256'] for blob in store.created]
    assert kept == [hashlib.sha256(part).hexdigest() for part in (a, b, c, c)]


def test_a_piece_is_encoded_once_however_many_names_are_taken(store, monkeypatch):
    for kind in 'abc':
        assert store(_sound(kind, 2)) == 'stored'
    encoded, encode = [], piece_audio.storage.encode_pcm_to_opus
    monkeypatch.setattr(
        piece_audio.storage, 'encode_pcm_to_opus', lambda pcm, **how: encoded.append(how) or encode(pcm, **how)
    )
    assert store(_sound('d', 2)) == 'stored'
    assert encoded == [{'complexity': piece_audio.OPUS_COMPLEXITY}]


@pytest.mark.parametrize('during_fetch', [False, True])
def test_deletion_requested_after_claim_blocks_save_before_any_write(world, monkeypatch, during_fetch):
    def claim(method, path, uid, body, **options):
        if path == go_session.AUDIO_CLAIM_PATH:
            return {'version': 1, 'sessions': [{'uid': UID, 'session': SESSION}]}
        return world.workerd(method, path, uid, body, **options)

    monkeypatch.setattr(go_session, '_call', claim)
    [target] = go_session.claim_audio()

    def request_deletion():
        world.client.rows[('account_deletions', UID)] = {'wipe_status': 'pending_deletion'}

    if during_fetch:
        monkeypatch.setattr(storage, 'uses_real_gcs_bucket', lambda _: True)
        monkeypatch.setenv('PROVIDER_MODE', 'test')
        world.on_fetch = request_deletion
        with pytest.raises(go_session_audio.legal_holds.DestructiveOperationInProgress):
            go_session_audio.save(*target)
        assert len(world.fetches) == 1
    else:
        request_deletion()
        assert go_session_audio.save(*target) == {'blocked': 1}
        assert world.fetches == []
    assert world.stored == {} and world.projected == []
    assert world.finished == 0 and world.states == {}
