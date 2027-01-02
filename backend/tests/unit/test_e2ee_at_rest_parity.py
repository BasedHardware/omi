"""'e2ee' accounts store content encrypted at rest, keep reading the plaintext written before that,
and stay excluded from server processing."""

import base64
import contextlib
import json
import os
import zlib

import pytest

from database import chat as chat_db
from database import conversations as conversations_db
from database import memories as memories_db
from database import transcript_multipart
from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules
from utils import encryption
from utils.other.portability_read import portability_read_scope

UID = 'synthetic-owner'
SEGMENT = {
    'id': 's1',
    'text': 'synthetic words',
    'speaker': 'SPEAKER_00',
    'speaker_id': 0,
    'is_user': False,
    'start': 0.0,
    'end': 1.0,
}
# Both are valid base64. The long one also has the shape of an AES-GCM envelope.
LEGACY_PHOTOS = [base64.b64encode(b'jpg').decode(), base64.b64encode(bytes(range(96))).decode()]
PCM = b'\x01\x02' * 1600
_STORAGE_PY = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', 'utils', 'other', 'storage.py'))


@pytest.fixture(params=['normal', 'portability'])
def read_scope(request):
    return portability_read_scope if request.param == 'portability' else contextlib.nullcontext


def _encoded(level='e2ee'):
    row = {
        'id': 'c1',
        'data_protection_level': level,
        'transcript_segments': [dict(SEGMENT)],
        'user_corrections': [{'wrong': 'omy', 'right': 'omi'}],
        'manual_speaker_assignments': {'s1': {'person_id': 'p1'}},
        'record_lane_owner': 'batch_live_v1',
    }
    return conversations_db.encode_conversation_for_write(UID, row, level, allow_offload=False)


def test_e2ee_conversation_is_encrypted_at_rest_and_reads_back(read_scope):
    stored = _encoded()
    assert stored['data_protection_level'] == 'e2ee'
    for field in ('transcript_segments', 'user_corrections', 'manual_speaker_assignments'):
        assert isinstance(stored[field], str), field
        assert encryption.decrypt(stored[field], UID, strict=True)

    with read_scope():
        row = conversations_db.prepare_conversation_for_read(stored, UID)

    assert [segment['text'] for segment in row['transcript_segments']] == [SEGMENT['text']]
    assert row['user_corrections'] == [{'wrong': 'omy', 'right': 'omi'}]
    assert row['manual_speaker_assignments'] == {'s1': {'person_id': 'p1'}}
    assert row['data_protection_level'] == 'e2ee'


def test_legacy_e2ee_zlib_transcript_reads_back(read_scope):
    stored = {
        'id': 'c1',
        'data_protection_level': 'e2ee',
        'transcript_segments': zlib.compress(json.dumps([SEGMENT]).encode()),
        'transcript_segments_compressed': True,
    }

    with read_scope():
        row = conversations_db.prepare_conversation_for_read(stored, UID)

    assert [segment['text'] for segment in row['transcript_segments']] == [SEGMENT['text']]


def test_e2ee_photo_is_encrypted_at_rest_and_reads_back(read_scope):
    stored = conversations_db.prepare_photo_for_write({'base64': LEGACY_PHOTOS[1]}, UID, 'e2ee')
    assert stored['data_protection_level'] == 'e2ee'
    assert encryption.decrypt(stored['base64'], UID, strict=True) == LEGACY_PHOTOS[1]

    with read_scope():
        assert conversations_db.prepare_photo_for_read(stored, UID)['base64'] == LEGACY_PHOTOS[1]


@pytest.mark.parametrize('photo', LEGACY_PHOTOS)
def test_legacy_e2ee_plaintext_photo_reads_back(read_scope, photo):
    with read_scope():
        row = conversations_db.prepare_photo_for_read({'base64': photo, 'data_protection_level': 'e2ee'}, UID)

    assert row['base64'] == photo


def test_e2ee_memory_is_encrypted_at_rest_and_reads_back(read_scope):
    evidence = [{'evidence_id': 'e1', 'source_id': 'c1'}]
    stored = memories_db._prepare_data_for_write(
        {'content': 'synthetic fact', 'evidence': evidence, 'data_protection_level': 'e2ee'}, UID, 'e2ee'
    )
    assert stored['data_protection_level'] == 'e2ee'
    assert encryption.decrypt(stored['content'], UID, strict=True) == 'synthetic fact'
    assert isinstance(stored['evidence'], str)

    with read_scope():
        row = memories_db.prepare_memory_for_read(stored, UID)

    assert (row['content'], row['evidence']) == ('synthetic fact', evidence)


@pytest.mark.parametrize('content', ['a short fact', 'A' * 64])
def test_legacy_e2ee_plaintext_memory_reads_back(read_scope, content):
    stored = {'content': content, 'evidence': [{'evidence_id': 'e1'}], 'data_protection_level': 'e2ee'}

    with read_scope():
        assert memories_db.prepare_memory_for_read(stored, UID) == stored


def test_e2ee_chat_text_and_preview_are_encrypted_at_rest_and_read_back(read_scope):
    stored = chat_db._prepare_data_for_write(
        {'text': 'synthetic message', 'data_protection_level': 'e2ee'}, UID, 'e2ee'
    )
    preview = chat_db._protected_preview(UID, 'synthetic message', 'e2ee')
    assert stored['data_protection_level'] == 'e2ee'
    assert encryption.decrypt(stored['text'], UID, strict=True) == 'synthetic message'
    assert preview['preview'] is None

    with read_scope():
        assert chat_db.decrypt_message_payload(stored, UID)['text'] == 'synthetic message'
    assert chat_db._session_preview(preview, UID) == 'synthetic message'


@pytest.mark.parametrize('text', ['a short message', 'A' * 64])
def test_legacy_e2ee_plaintext_chat_message_reads_back(read_scope, text):
    with read_scope():
        row = chat_db.decrypt_message_payload({'text': text, 'data_protection_level': 'e2ee'}, UID)

    assert row['text'] == text


class _Blob:
    def __init__(self, bucket, name):
        self.bucket, self.name, self.metadata = bucket, name, None
        self.generation, self.crc32c = 1, None

    def _stored(self):
        from google.api_core.exceptions import NotFound

        if self.name not in self.bucket.objects:
            raise NotFound(self.name)
        return self.bucket.objects[self.name]

    @property
    def size(self):
        return len(self._stored()[0])

    def upload_from_string(self, data, **_):
        self.bucket.objects[self.name] = (data, dict(self.metadata or {}))

    @contextlib.contextmanager
    def open(self, *_, **__):
        written = bytearray()
        yield written.extend
        self.upload_from_string(bytes(written))

    def exists(self):
        return self.name in self.bucket.objects

    def reload(self, **_):
        self.metadata = self._stored()[1]

    def download_as_bytes(self, **_):
        return self._stored()[0]


class _Writer:
    def __init__(self, write):
        self.write = write


class _Bucket:
    name = 'synthetic-bucket'

    def __init__(self):
        self.objects = {}

    def blob(self, name):
        blob = _Blob(self, name)
        opened = blob.open

        @contextlib.contextmanager
        def open_writer(*args, **kwargs):
            with opened(*args, **kwargs) as write:
                yield _Writer(write)

        blob.open = open_writer
        return blob


@pytest.fixture(scope='module')
def storage_mod():
    with stub_modules({'google.cloud.storage': AutoMockModule('google.cloud.storage')}):
        yield load_module_fresh('utils.other.storage', _STORAGE_PY)


@pytest.fixture
def bucket(storage_mod, monkeypatch):
    bucket = _Bucket()

    class _Client:
        def bucket(self, _name):
            return bucket

    monkeypatch.setattr(storage_mod, '_get_storage_client', lambda: _Client())
    monkeypatch.setattr(storage_mod, 'get_private_cloud_sync_bucket', lambda: bucket)
    monkeypatch.setattr(storage_mod, 'owner_storage_write_gate', lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(storage_mod, 'sync_audio_writer', lambda *a, **k: contextlib.nullcontext())
    monkeypatch.setattr(storage_mod, 'encode_pcm_to_opus', lambda data: data)
    monkeypatch.setattr(storage_mod, 'decode_opus_to_pcm', lambda data, **_: data)
    monkeypatch.setattr(storage_mod.audio_archive, 'regional_chunk_bucket', lambda uid, private: private)
    monkeypatch.setattr(storage_mod.users_db, 'get_data_protection_level', lambda uid: 'e2ee')
    return bucket


def test_e2ee_audio_chunk_is_encrypted_at_rest_and_reads_back(storage_mod, bucket):
    path = storage_mod.upload_audio_chunk(PCM, UID, 'c1', 1000.0)

    assert path.endswith('.opus.enc')
    assert encryption.decrypt_audio_file(bucket.objects[path][0], UID) == PCM
    assert storage_mod.download_and_decode_chunk_blob(bucket, path, UID, 16000) == PCM


def test_e2ee_audio_batch_is_encrypted_at_rest_and_reads_back(storage_mod, bucket):
    paths = storage_mod.upload_audio_chunks_batch([{'data': PCM, 'timestamp': 1000.0}], UID, 'c1')

    assert paths == [f'chunks/{UID}/c1/1000.000.batch.enc']
    assert encryption.decrypt_audio_file(bucket.objects[paths[0]][0], UID) == PCM
    assert storage_mod.download_and_decode_chunk_blob(bucket, paths[0], UID, 16000) == PCM


@pytest.mark.parametrize('name', ['1000.000.opus', '1000.000.batch.bin'])
def test_legacy_e2ee_plaintext_audio_reads_back(storage_mod, bucket, name):
    path = f'chunks/{UID}/c1/{name}'
    bucket.objects[path] = (PCM, {})

    assert storage_mod.download_and_decode_chunk_blob(bucket, path, UID, 16000) == PCM


@pytest.mark.parametrize('encrypted', [True, False])
def test_e2ee_archived_original_is_found_in_either_form(storage_mod, bucket, tmp_path, encrypted):
    upload = tmp_path / 'audio_synthetic_opus_16000_1_fs160_1000.bin'
    upload.write_bytes(PCM)
    # An original archived before 'e2ee' was encrypted at rest is the plaintext one.
    storage_mod.archive_capture_bytes(
        UID,
        PCM,
        'raw-sync',
        upload.name,
        {'conversation_ids': '["c1"]'},
        data_protection_level='e2ee' if encrypted else 'standard',
    )
    (path,) = bucket.objects
    assert path.endswith('.bin.enc' if encrypted else '.bin')
    assert (bucket.objects[path][0] != PCM) is encrypted

    assert storage_mod.linked_conversations(UID, [str(upload)]) == {'c1'}


def test_e2ee_stays_excluded_from_server_processing():
    stored = _encoded()
    assert 'record_lane_owner' not in conversations_db.prepare_conversation_for_read(stored, UID)
    assert conversations_db.compact_inline_transcript(UID, stored['transcript_segments'], 'e2ee') is None
    with pytest.raises(transcript_multipart.InvalidMultipartTranscript):
        transcript_multipart.prepare_write(
            UID, {'data_protection_level': 'e2ee', 'transcript_segments': [SEGMENT]}, {}, {}, prepared=True
        )


def test_smart_merge_preserves_e2ee_protection_level():
    from utils.conversations import smart_merge_policy

    assert smart_merge_policy._stronger_protection('e2ee', 'e2ee') == 'e2ee'
    assert smart_merge_policy._stronger_protection('e2ee', 'enhanced') == 'e2ee'
    assert smart_merge_policy._stronger_protection('standard', 'e2ee') == 'e2ee'
    assert smart_merge_policy._stronger_protection('standard', 'enhanced') == 'enhanced'
    assert smart_merge_policy._stronger_protection('standard', 'standard') == 'standard'


def test_e2ee_screen_frame_roundtrip_and_legacy_plaintext():
    from database import screen_frames

    frame = {
        'id': 'f1',
        'caption': 'Roadmap slides',
        'screen_summary': 'Quarterly budget review',
        'visible_participant_names': ['Alice', 'Bob'],
    }
    written = screen_frames._prepare_screen_frame_for_write(frame, UID, 'e2ee')
    assert written['data_protection_level'] == 'e2ee'
    assert written['caption'] != 'Roadmap slides'
    assert written['screen_summary'] != 'Quarterly budget review'
    assert written['visible_participant_names'] != ['Alice', 'Bob']

    restored = screen_frames._prepare_screen_frame_for_read(written, UID)
    assert restored['caption'] == 'Roadmap slides'
    assert restored['screen_summary'] == 'Quarterly budget review'
    assert restored['visible_participant_names'] == ['Alice', 'Bob']

    legacy = {**frame, 'data_protection_level': 'e2ee'}
    restored_legacy = screen_frames._prepare_screen_frame_for_read(legacy, UID)
    assert restored_legacy['caption'] == 'Roadmap slides'
    assert restored_legacy['screen_summary'] == 'Quarterly budget review'
    assert restored_legacy['visible_participant_names'] == ['Alice', 'Bob']


def test_e2ee_phone_number_roundtrip_and_legacy_plaintext():
    from database import phone_calls

    row = {'id': 'p1', 'phone_number': '+14155550199'}
    written = phone_calls._prepare_phone_number_for_write(row, UID, 'e2ee')
    assert written['phone_number'] != '+14155550199'
    assert written['phone_number_hash'] == phone_calls._hash_phone_number('+14155550199')

    written['data_protection_level'] = 'e2ee'
    assert phone_calls._prepare_phone_number_for_read(written, UID)['phone_number'] == '+14155550199'

    legacy = {'id': 'p2', 'phone_number': '+14155550199', 'data_protection_level': 'e2ee'}
    assert phone_calls._prepare_phone_number_for_read(legacy, UID)['phone_number'] == '+14155550199'
