"""POST /v1|/v2/files answers 400 for a file type the pipeline cannot process, never 500.

Live prod signature (backend image c5b0b5d, api.omi.me):
  * ``PIL.UnidentifiedImageError: cannot identify image file '/tmp/<uuid>_<name>.heic'``
    - mimetypes maps .heic to image/heic, so File.is_image() is true and generate_thumbnail()
      runs, but Pillow ships no HEIF decoder. An iPhone camera-roll photo 500'd.
  * ``openai.BadRequestError: Invalid extension ogg`` from openai.files.create - the provider's
    accepted-extension list has no audio formats. An .ogg voice note 500'd.

Both are ordinary user input arriving over a public route, so both belong on the 4xx side of the
request boundary. The route is driven over HTTP here (real routers.chat, real utils.other.chat_file)
so the assertion is the status code the client actually receives.
"""

import errno
import sys
from io import BytesIO
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import openai
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from tests.unit import _chat_router_test_harness as harness
from tests.unit._chat_router_test_harness import BACKEND_DIR

# A one-byte payload with a .heic name: mimetypes keys off the extension, and Pillow fails to
# identify the bytes exactly as it does for real HEIC input.
HEIC_BYTES = b'\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heicmif1'
OGG_BYTES = b'OggS\x00\x02' + b'\x00' * 20


def _make_chat_client():
    saved = {k: v for k, v in sys.modules.items()}

    harness.install_package('models', BACKEND_DIR / 'models')
    harness.install_package('database', BACKEND_DIR / 'database')
    harness.install_package('utils', BACKEND_DIR / 'utils')
    harness.install_package('utils.other', BACKEND_DIR / 'utils' / 'other')
    harness.install_package('utils.sync', BACKEND_DIR / 'utils' / 'sync')
    harness.install_package('utils.stt', BACKEND_DIR / 'utils' / 'stt')
    harness.install_package('utils.llm', BACKEND_DIR / 'utils' / 'llm')
    harness.install_package('utils.retrieval', BACKEND_DIR / 'utils' / 'retrieval')

    harness.wire_common_stubs(harness.install_module)
    harness.install_module('models.app')

    # wire_common_stubs replaces chat_file with a MagicMock; this suite needs the real module,
    # because the defect lives in its PIL and provider error handling.
    harness.load_real_module('utils.other.chat_file', BACKEND_DIR / 'utils' / 'other' / 'chat_file.py')

    chat_utils = harness.install_module('utils.chat', ModuleType('utils.chat'))
    for name in (
        'acquire_chat_session',
        'emit_stream_error_fallback',
        'initial_message_util',
        'process_voice_message_segment_stream',
        'resolve_voice_message_language',
        'transcribe_voice_message_segment',
        'transcribe_pcm_bytes',
    ):
        setattr(chat_utils, name, MagicMock())

    graph = harness.install_module('utils.retrieval.graph', ModuleType('utils.retrieval.graph'))
    graph.execute_chat_stream = MagicMock()

    sys.modules.pop('routers.chat', None)
    module = harness.load_real_module('routers.chat', BACKEND_DIR / 'routers' / 'chat.py')

    app = FastAPI()
    app.include_router(module.router)
    return TestClient(app), module, saved


@pytest.fixture
def chat_client():
    client, module, saved = _make_chat_client()
    try:
        yield client, module
    finally:
        harness.cleanup(saved)


def _bad_request(**_kwargs):
    raise openai.BadRequestError(
        message="Error code: 400 - Invalid extension ogg.",
        response=SimpleNamespace(request=None, status_code=400, headers={}),
        body=None,
    )


@pytest.mark.parametrize('route', ['/v2/files', '/v1/files'])
@pytest.mark.parametrize('image_format', ['PNG', 'JPEG', None], ids=['truncated-png', 'truncated-jpeg', 'empty'])
def test_corrupt_image_is_bad_request(chat_client, route, monkeypatch, image_format):
    client, module = chat_client
    chat_file = sys.modules['utils.other.chat_file']
    monkeypatch.setattr(chat_file.openai, 'files', SimpleNamespace(create=_unreachable))

    payload = b''
    if image_format:
        buffer = BytesIO()
        Image.new('RGB', (64, 64), 'blue').save(buffer, image_format)
        payload = buffer.getvalue()[:-24]
        # Keep the header intact so the failure happens during pixel decoding.
        with Image.open(BytesIO(payload)) as image:
            assert image.format == image_format

    extension = (image_format or 'PNG').lower()
    response = client.post(route, files={'files': (f'photo.{extension}', payload, f'image/{extension}')})

    assert response.status_code == 400
    assert extension in response.json()['detail']
    module.chat_db.add_multi_files.assert_not_called()


def test_thumbnail_disk_error_propagates(chat_client, monkeypatch, tmp_path):
    chat_file = sys.modules['utils.other.chat_file']
    photo = tmp_path / 'photo.png'
    Image.new('RGB', (64, 64)).save(photo)
    monkeypatch.setattr(Image.Image, 'save', MagicMock(side_effect=OSError(errno.ENOSPC, 'disk full')))

    with pytest.raises(OSError) as exc:
        chat_file.FileChatTool.upload(photo)
    assert exc.value.errno == errno.ENOSPC


@pytest.mark.parametrize('route', ['/v2/files', '/v1/files'])
def test_heic_photo_is_rejected_as_bad_request(chat_client, route, monkeypatch):
    client, module = chat_client
    chat_file = sys.modules['utils.other.chat_file']
    # Nothing should reach the provider: the failure is local, in thumbnail generation.
    monkeypatch.setattr(chat_file.openai, 'files', SimpleNamespace(create=_unreachable))

    response = client.post(route, files={'files': ('photo.heic', HEIC_BYTES, 'image/heic')})

    assert response.status_code == 400
    assert 'heic' in response.json()['detail']
    module.chat_db.add_multi_files.assert_not_called()


@pytest.mark.parametrize('route', ['/v2/files', '/v1/files'])
def test_provider_rejected_extension_is_bad_request(chat_client, route, monkeypatch):
    client, module = chat_client
    chat_file = sys.modules['utils.other.chat_file']
    monkeypatch.setattr(chat_file.openai, 'files', SimpleNamespace(create=_bad_request))

    response = client.post(route, files={'files': ('note.ogg', OGG_BYTES, 'audio/ogg')})

    assert response.status_code == 400
    assert 'ogg' in response.json()['detail']
    module.chat_db.add_multi_files.assert_not_called()


def test_supported_file_still_uploads(chat_client, monkeypatch):
    """The guard must not swallow the happy path."""
    client, module = chat_client
    chat_file = sys.modules['utils.other.chat_file']
    created: dict[str, object] = {}

    def _create(*, file, purpose):
        created['purpose'] = purpose
        return SimpleNamespace(id='file-1', filename='note.pdf')

    monkeypatch.setattr(chat_file.openai, 'files', SimpleNamespace(create=_create))

    response = client.post('/v2/files', files={'files': ('note.pdf', b'%PDF-1.1\n%%EOF\n', 'application/pdf')})

    assert response.status_code == 200
    assert response.json()[0]['openai_file_id'] == 'file-1'
    assert created['purpose'] == 'user_data'
    module.chat_db.add_multi_files.assert_called_once()


@pytest.mark.parametrize('route', ['/v2/files', '/v1/files'])
def test_unsupported_archive_is_rejected_at_attach(chat_client, route, monkeypatch):
    client, module = chat_client
    chat_file = sys.modules['utils.other.chat_file']
    monkeypatch.setattr(chat_file.openai, 'files', SimpleNamespace(create=_unreachable))

    response = client.post(route, files={'files': ('archive.zip', b'PK\x03\x04', 'application/zip')})

    assert response.status_code == 400
    assert 'zip' in response.json()['detail']
    module.chat_db.add_multi_files.assert_not_called()


@pytest.mark.parametrize(
    'filename,mime,payload',
    [
        ('note.txt', 'text/plain', b'hello'),
        ('readme.md', 'text/markdown', b'# hello'),
        ('table.csv', 'text/csv', b'a,b\nhello,2\n'),
    ],
)
@pytest.mark.parametrize('route', ['/v2/files', '/v1/files'])
def test_document_text_is_kept_at_upload_and_not_returned(chat_client, monkeypatch, route, filename, mime, payload):
    client, module = chat_client
    chat_file = sys.modules['utils.other.chat_file']
    created: dict[str, object] = {}

    def _create(*, file, purpose):
        created['purpose'] = purpose
        return SimpleNamespace(id='file-doc', filename=filename)

    monkeypatch.setattr(chat_file.openai, 'files', SimpleNamespace(create=_create))
    monkeypatch.setattr(
        chat_file, 'encryption', SimpleNamespace(encrypt=lambda text, uid: f'encrypted for {uid}: {text}')
    )

    response = client.post(route, files={'files': (filename, payload, mime)})

    assert response.status_code == 200
    assert response.json()[0]['openai_file_id'] == 'file-doc'
    assert 'document_text' not in response.json()[0]
    assert created['purpose'] == 'user_data'
    (_, rows), _ = module.chat_db.add_multi_files.call_args
    assert rows[0]['document_text'].startswith('encrypted for ')
    assert rows[0]['document_text'].endswith(payload.decode())


@pytest.mark.parametrize(
    'filename,payload',
    [
        ('letter.doc', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'\x00' * 32),
        ('broken.docx', b'PK\x03\x04docx'),
        ('empty.txt', b''),
    ],
)
@pytest.mark.parametrize('route', ['/v2/files', '/v1/files'])
def test_document_without_readable_text_is_kept_so_the_chat_can_say_so(
    chat_client, monkeypatch, route, filename, payload
):
    """Released apps show no reason for a refused upload; they do show the chat reply."""
    client, module = chat_client
    chat_file = sys.modules['utils.other.chat_file']
    provider = SimpleNamespace(create=lambda **_kwargs: SimpleNamespace(id='file-doc', filename=filename))
    monkeypatch.setattr(chat_file.openai, 'files', provider)

    response = client.post(route, files={'files': (filename, payload, 'application/octet-stream')})

    assert response.status_code == 200
    (_, rows), _ = module.chat_db.add_multi_files.call_args
    assert rows[0]['document_text'] == ''


def test_no_text_is_kept_for_the_mac_app(chat_client, monkeypatch):
    """It answers from its own copy and links the upload to no chat, so nothing would remove the text."""
    client, module = chat_client
    chat_file = sys.modules['utils.other.chat_file']
    provider = SimpleNamespace(create=lambda **_kwargs: SimpleNamespace(id='file-doc', filename='note.txt'))
    monkeypatch.setattr(chat_file.openai, 'files', provider)

    response = client.post(
        '/v2/files', files={'files': ('note.txt', b'hello', 'text/plain')}, headers={'X-App-Platform': 'macos'}
    )

    assert response.status_code == 200
    (_, rows), _ = module.chat_db.add_multi_files.call_args
    assert 'document_text' not in rows[0]


def _unreachable(**_kwargs):
    raise AssertionError('provider upload must not be attempted for an undecodable image')
