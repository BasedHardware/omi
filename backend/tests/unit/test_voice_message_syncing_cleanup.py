import io
import struct
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from tests.unit.test_chat_quota_counting_router import _cleanup, _make_chat_client
from utils.other.owned_paths import cleanup_temp_voice_wavs
from utils.sync.files import decode_files_to_wav, retrieve_file_paths, sync_wav_path


def test_voice_question_wav_in_syncing_dir_is_deleted_after_the_stream(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    wav = Path('syncing', 'test-uid', 'recording_fs160_1726790400.wav')
    wav.parent.mkdir(parents=True)
    wav.write_bytes(b'RIFF')

    client, module, saved = _make_chat_client()
    try:

        async def fake_voice_stream(*args, **kwargs):
            yield 'done: e30=\n\n'

        with patch.object(module, 'retrieve_file_paths', return_value=[str(wav.with_suffix('.bin'))]):
            with patch.object(module, 'decode_files_to_wav', return_value=[str(wav)]):
                with patch.object(module, 'process_voice_message_segment_stream', side_effect=fake_voice_stream):
                    response = client.post(
                        '/v2/voice-messages',
                        files=[('files', ('recording_fs160_1726790400.bin', io.BytesIO(b'\x00' * 100), 'audio/ogg'))],
                        headers={'X-App-Platform': 'ios'},
                    )

        assert response.status_code == 200
        assert not wav.exists()
    finally:
        _cleanup(saved)


def test_cleanup_leaves_other_users_and_other_folders_alone(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    other_user = Path('syncing', 'other-uid', 'voice.wav')
    nested = Path('syncing', 'test-uid', 'nested', 'voice.wav')
    for path in (other_user, nested):
        path.parent.mkdir(parents=True)
        path.write_bytes(b'RIFF')

    client, module, saved = _make_chat_client()
    try:
        module._cleanup_temp_voice_wavs([str(other_user), str(nested)], 'test-uid')
    finally:
        _cleanup(saved)

    assert other_user.exists()
    assert nested.exists()


def test_cleanup_requires_a_direct_child_of_the_owned_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    other = tmp_path / 'other'
    other.mkdir()
    (tmp_path / 'syncing').mkdir()
    (tmp_path / 'syncing' / 'test-uid').symlink_to(other, target_is_directory=True)
    _, module, saved = _make_chat_client()
    try:
        with patch.object(Path, 'unlink', autospec=True) as unlink:
            module._cleanup_temp_voice_wavs(
                [
                    '/tmp/test-uid_nested/voice.wav',
                    '/tmp/test-uid_other_clip.wav',
                    'syncing/test-uid/voice.wav',
                    '/tmp/test-uid_clip.wav',
                ],
                'test-uid',
            )
            module._cleanup_temp_voice_wavs(['syncing/../other/voice.wav'], '../other')
            unlink.assert_called_once_with(Path('/tmp/test-uid_clip.wav'))
    finally:
        _cleanup(saved)


def test_two_uploads_of_one_recording_keep_their_own_sound(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    name = 'recording_pcm16_16000_1_fs160_1726790400.bin'
    first, second = (
        retrieve_file_paths([UploadFile(io.BytesIO(sound), filename=name)], 'test-uid') for sound in (b'one', b'two')
    )
    wavs = [sync_wav_path(path) for path in first + second]
    assert len(set(wavs)) == 2
    cleanup_temp_voice_wavs(first, 'test-uid')
    assert Path(second[0]).read_bytes() == b'two' and not Path(first[0]).exists()


NAME = 'recording_pcm16_16000_1_fs160_1726790400.bin'


def left(folder):
    return [path for path in Path(folder).rglob('*') if path.is_file()]


@pytest.mark.parametrize('bad', ['no-time.bin', '../x_1726790400.bin', 'x_1726790400.txt', 'x_99999999999.bin', ''])
def test_a_refused_file_takes_the_whole_batch_with_it(monkeypatch, tmp_path, bad):
    monkeypatch.chdir(tmp_path)
    for _ in range(3):
        with pytest.raises(HTTPException) as refused:
            retrieve_file_paths(
                [UploadFile(io.BytesIO(b'one'), filename=NAME), UploadFile(io.BytesIO(b'two'), filename=bad)],
                'test-uid',
            )
        assert refused.value.status_code == 400
    assert left(tmp_path) == []


def test_a_write_that_fails_takes_the_whole_batch_with_it(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    class Broken(io.BytesIO):
        pieces = iter([b'part'])

        def read(self, *_):
            for piece in self.pieces:
                return piece
            raise OSError('disk full')

    with pytest.raises(HTTPException) as failed:
        retrieve_file_paths(
            [UploadFile(io.BytesIO(b'one'), filename=NAME), UploadFile(Broken(), filename=NAME)], 'test-uid'
        )
    assert failed.value.status_code == 500
    assert left(tmp_path) == []


def test_a_decode_that_stops_halfway_leaves_no_sound(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    sound = struct.pack('<I', 320) + b'\x01' * 320
    paths = retrieve_file_paths([UploadFile(io.BytesIO(sound), filename=NAME) for _ in range(2)], 'test-uid')
    Path(sync_wav_path(paths[1])).symlink_to('elsewhere')
    with pytest.raises(HTTPException):
        decode_files_to_wav(paths)
    assert sorted(path.suffix for path in left(tmp_path)) == ['.bin', '.wav']

    cleanup_temp_voice_wavs(paths, 'test-uid')  # What the route does with the paths it has.
    assert left(tmp_path) == []


@pytest.mark.parametrize('start', ['a' * 185, 'é' * 92])
def test_a_long_name_still_gets_its_file(monkeypatch, tmp_path, start):
    monkeypatch.chdir(tmp_path)
    name = f'{start}_{NAME}'
    assert 229 <= len(name.encode()) <= 231
    (path,) = retrieve_file_paths([UploadFile(io.BytesIO(b'one'), filename=name)], 'test-uid')
    assert Path(path).read_bytes() == b'one'
    assert path.endswith(f'_{NAME}') and len(Path(path).name.encode()) <= 255


def test_a_wav_that_could_not_be_written_to_its_end_is_removed(monkeypatch, tmp_path):
    client, module, saved = _make_chat_client()
    written = []

    def half(_, target):
        target.write(b'RIFF')
        written.append(Path(target.name))
        raise OSError('disk full')

    try:
        with patch.object(module.shutil, 'copyfileobj', side_effect=half):
            response = client.post(
                '/v2/voice-message/transcribe', files=[('files', ('a.wav', io.BytesIO(b'RIFF'), 'audio/wav'))]
            )
        assert response.status_code >= 400
        assert len(written) == 1 and not written[0].exists()
    finally:
        _cleanup(saved)
