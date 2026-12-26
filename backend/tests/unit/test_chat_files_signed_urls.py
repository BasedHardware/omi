"""Unit tests for private chat-files storage and read-time V4 signed URLs (SCA-7071)."""

import datetime
import json
from unittest.mock import MagicMock

import pytest

from utils.other import chat_file_thumbnails, storage


def _setup_signing_mocks(
    monkeypatch,
    *,
    cached_url: str = '',
    cached_ttl: int = 0,
    signed_url: str = 'https://signed.example/v4',
):
    blob = MagicMock()
    blob.client = object()
    blob.generate_signed_url.return_value = signed_url
    bucket = MagicMock()
    bucket.blob.return_value = blob
    client = MagicMock()
    client.bucket.return_value = bucket

    monkeypatch.setattr(storage, 'chat_files_bucket', '39o4cj6tj7rcgcoy_chat_files')
    monkeypatch.setattr(storage, '_get_storage_client', lambda: client)
    monkeypatch.setattr(
        storage,
        'iam_signing_kwargs',
        lambda _c: {'service_account_email': 'sa@proj', 'access_token': 'tok'},
    )
    get_cache = MagicMock(return_value=cached_url)
    get_ttl = MagicMock(return_value=cached_ttl)
    set_cache = MagicMock()
    del_cache = MagicMock()
    monkeypatch.setattr(storage, 'get_cached_signed_url', get_cache)
    monkeypatch.setattr(storage, 'get_cached_signed_url_ttl', get_ttl)
    monkeypatch.setattr(storage, 'cache_signed_url', set_cache)
    monkeypatch.setattr(storage, 'delete_cached_signed_url', del_cache)
    monkeypatch.delenv('CHAT_FILES_SIGNED_URLS_ENABLED', raising=False)

    return blob, bucket, get_cache, get_ttl, set_cache, del_cache


class TestUploadMultiChatFiles:
    def test_uploads_private_blob_evicts_cache_and_returns_object_path(self, monkeypatch, tmp_path):
        source = tmp_path / 'abc123_photo_thumbnail.jpeg'
        source.write_bytes(b'jpeg')
        blob, bucket, _, _, _, del_cache = _setup_signing_mocks(monkeypatch)
        monkeypatch.setattr(storage, 'owner_storage_write_gate', MagicMock())

        result = storage.upload_multi_chat_files([str(source)], 'user-1')

        bucket.blob.assert_called_once_with('user-1/abc123_photo_thumbnail.jpeg')
        blob.upload_from_filename.assert_called_once_with(str(source))
        blob.make_public.assert_not_called()
        assert blob.cache_control == 'private, max-age=3600'
        del_cache.assert_called_once_with('chat_files/39o4cj6tj7rcgcoy_chat_files/user-1/abc123_photo_thumbnail.jpeg')
        assert result == {str(source): 'user-1/abc123_photo_thumbnail.jpeg'}

    def test_cache_eviction_failure_is_fail_open(self, monkeypatch, tmp_path):
        source = tmp_path / 'img_thumbnail.png'
        source.write_bytes(b'png')
        _setup_signing_mocks(monkeypatch)
        monkeypatch.setattr(storage, 'owner_storage_write_gate', MagicMock())
        monkeypatch.setattr(storage, 'delete_cached_signed_url', MagicMock(side_effect=RuntimeError('redis down')))

        result = storage.upload_multi_chat_files([str(source)], 'user-1')

        assert result == {str(source): 'user-1/img_thumbnail.png'}


class TestSignChatFileThumbnail:
    def test_signs_canonical_path_and_caches_under_namespaced_key(self, monkeypatch):
        blob, bucket, _, _, set_cache, _ = _setup_signing_mocks(
            monkeypatch, signed_url='https://storage.googleapis.com/signed?sig=1'
        )

        url = chat_file_thumbnails.sign_chat_file_thumbnail('user-1', 'user-1/abc_thumbnail.jpeg')

        assert url == 'https://storage.googleapis.com/signed?sig=1'
        bucket.blob.assert_called_once_with('user-1/abc_thumbnail.jpeg')
        blob.generate_signed_url.assert_called_once_with(
            version='v4',
            expiration=datetime.timedelta(minutes=chat_file_thumbnails.CHAT_FILES_SIGNED_URL_MINUTES),
            method='GET',
            service_account_email='sa@proj',
            access_token='tok',
        )
        set_cache.assert_called_once_with(
            'chat_files/39o4cj6tj7rcgcoy_chat_files/user-1/abc_thumbnail.jpeg',
            'https://storage.googleapis.com/signed?sig=1',
            chat_file_thumbnails.CHAT_FILES_SIGNED_URL_MINUTES * 60,
        )

    def test_reuses_cached_url_with_sufficient_remaining_ttl(self, monkeypatch):
        blob, _, _, _, set_cache, _ = _setup_signing_mocks(
            monkeypatch,
            cached_url='https://cached.example/v4',
            cached_ttl=chat_file_thumbnails.CHAT_FILES_SIGNED_URL_MIN_REUSE_SECONDS,
        )

        url = chat_file_thumbnails.sign_chat_file_thumbnail('user-1', 'user-1/abc_thumbnail.jpeg')

        assert url == 'https://cached.example/v4'
        blob.generate_signed_url.assert_not_called()
        set_cache.assert_not_called()

    def test_remints_when_cached_ttl_below_reuse_floor(self, monkeypatch):
        blob, _, _, _, set_cache, _ = _setup_signing_mocks(
            monkeypatch,
            cached_url='https://stale.example/v4',
            cached_ttl=chat_file_thumbnails.CHAT_FILES_SIGNED_URL_MIN_REUSE_SECONDS - 1,
            signed_url='https://fresh.example/v4',
        )

        url = chat_file_thumbnails.sign_chat_file_thumbnail('user-1', 'user-1/abc_thumbnail.jpeg')

        assert url == 'https://fresh.example/v4'
        blob.generate_signed_url.assert_called_once()
        set_cache.assert_called_once()

    @pytest.mark.parametrize(
        'raw_input,expected_blob_path',
        [
            (
                'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/user-1/legacy_thumb.jpg',
                'user-1/legacy_thumb.jpg',
            ),
            (
                'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/user-1/legacy_thumb.jpg?X-Goog-Algorithm=GOOG4-RSA-SHA256&X-Goog-Signature=old',
                'user-1/legacy_thumb.jpg',
            ),
            (
                'https://39o4cj6tj7rcgcoy_chat_files.storage.googleapis.com/user-1/my%20photo_thumb.png?X-Goog-Signature=old',
                'user-1/my photo_thumb.png',
            ),
        ],
    )
    def test_signs_legacy_public_and_previously_signed_urls(self, monkeypatch, raw_input, expected_blob_path):
        blob, bucket, _, _, _, _ = _setup_signing_mocks(monkeypatch, signed_url='https://fresh.example/v4')

        url = chat_file_thumbnails.sign_chat_file_thumbnail('user-1', raw_input)

        assert url == 'https://fresh.example/v4'
        bucket.blob.assert_called_once_with(expected_blob_path)
        blob.generate_signed_url.assert_called_once()

    @pytest.mark.parametrize(
        'malicious_input',
        [
            'other-user/secret_thumb.jpg',
            '/user-1/leading_slash.jpg',
            'user-1/../other-user/secret_thumb.jpg',
            'user-1\\..\\other-user\\secret_thumb.jpg',
            'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/other-user/secret_thumb.jpg',
            'https://39o4cj6tj7rcgcoy_chat_files.storage.googleapis.com/other-user/secret_thumb.jpg',
            'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/user-1%2F..%2Fother-user%2Fsecret_thumb.jpg',
            'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/user-1/..%2Fother-user/secret_thumb.jpg',
            'user-1/',
            'only-one-segment.jpg',
            'http://[',
            'https://[::1:bad',
        ],
    )
    def test_owner_fence_rejects_cross_tenant_and_traversal_inputs(self, monkeypatch, malicious_input):
        blob, _, _, _, _, _ = _setup_signing_mocks(monkeypatch)

        url = chat_file_thumbnails.sign_chat_file_thumbnail('user-1', malicious_input)

        assert url == ''
        blob.generate_signed_url.assert_not_called()

    def test_invalid_uid_is_rejected(self, monkeypatch):
        blob, _, _, _, _, _ = _setup_signing_mocks(monkeypatch)

        assert chat_file_thumbnails.sign_chat_file_thumbnail('../other', '../other/a.jpg') == ''
        blob.generate_signed_url.assert_not_called()

    @pytest.mark.parametrize(
        'external_url',
        [
            'http://127.0.0.1:8080/local-storage/chat-files/user-1/thumb.png',
            'https://cdn.example.com/other-bucket/thumb.png',
            'https://storage.googleapis.com/other_bucket/user-1/thumb.png',
        ],
    )
    def test_non_chat_files_urls_pass_through_unchanged(self, monkeypatch, external_url):
        blob, _, _, _, _, _ = _setup_signing_mocks(monkeypatch)

        assert chat_file_thumbnails.sign_chat_file_thumbnail('user-1', external_url) == external_url
        blob.generate_signed_url.assert_not_called()

    def test_kill_switch_off_returns_public_url_without_signing(self, monkeypatch):
        blob, _, _, _, _, _ = _setup_signing_mocks(monkeypatch)
        monkeypatch.setenv('CHAT_FILES_SIGNED_URLS_ENABLED', 'false')
        monkeypatch.setattr(storage, 'local_public_url', lambda *_args: None)

        url = chat_file_thumbnails.sign_chat_file_thumbnail('user-1', 'user-1/a_thumb.jpg')

        assert url == 'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/user-1/a_thumb.jpg'
        blob.generate_signed_url.assert_not_called()

    def test_redis_failure_fails_open_to_signing(self, monkeypatch):
        blob, _, _, _, _, _ = _setup_signing_mocks(monkeypatch, signed_url='https://fresh.example/v4')
        fallback_spy = MagicMock()
        monkeypatch.setattr(chat_file_thumbnails, 'record_fallback', fallback_spy)
        monkeypatch.setattr(storage, 'get_cached_signed_url', MagicMock(side_effect=RuntimeError('redis down')))
        monkeypatch.setattr(storage, 'cache_signed_url', MagicMock(side_effect=RuntimeError('redis down')))

        url = chat_file_thumbnails.sign_chat_file_thumbnail('user-1', 'user-1/a_thumb.jpg')

        assert url == 'https://fresh.example/v4'
        blob.generate_signed_url.assert_called_once()
        assert fallback_spy.call_count == 2

    def test_signing_failure_fails_safe_to_empty_string(self, monkeypatch):
        blob, _, _, _, _, _ = _setup_signing_mocks(monkeypatch)
        fallback_spy = MagicMock()
        monkeypatch.setattr(chat_file_thumbnails, 'record_fallback', fallback_spy)
        blob.generate_signed_url.side_effect = RuntimeError('iam signBlob 503')

        assert chat_file_thumbnails.sign_chat_file_thumbnail('user-1', 'user-1/a_thumb.jpg') == ''
        fallback_spy.assert_called_once()


class TestSignMessageChatThumbnails:
    def test_signs_files_and_desktop_metadata_without_mutating_inputs(self, monkeypatch):
        _setup_signing_mocks(monkeypatch, signed_url='https://signed.example/v4')

        raw_metadata = json.dumps(
            {
                'attachments': [
                    {
                        'id': 'f1',
                        'name': 'pic.png',
                        'mime_type': 'image/png',
                        'thumbnail': 'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/user-1/pic_thumb.png?X-Goog-Signature=expired',
                    },
                    {
                        'id': 'f2',
                        'name': 'hijack.png',
                        'mime_type': 'image/png',
                        'thumbnail': 'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/victim/secret.png',
                    },
                ],
                'other_key': 42,
            }
        )
        original_file = {
            'id': 'f1',
            'name': 'pic.png',
            'mime_type': 'image/png',
            'openai_file_id': 'file-1',
            'thumbnail': 'user-1/pic_thumb.png',
            'created_at': datetime.datetime.now(datetime.timezone.utc),
        }
        original_messages = [
            {'id': 'm1', 'text': 'hello', 'files': [original_file], 'metadata': raw_metadata},
            {'id': 'm2', 'text': 'plain'},
        ]

        signed = chat_file_thumbnails.sign_message_chat_thumbnails('user-1', original_messages)

        assert signed[0]['files'][0]['thumbnail'] == 'https://signed.example/v4'
        assert original_file['thumbnail'] == 'user-1/pic_thumb.png'

        parsed_meta = json.loads(signed[0]['metadata'])
        assert parsed_meta['other_key'] == 42
        assert parsed_meta['attachments'][0]['thumbnail'] == 'https://signed.example/v4'
        assert 'thumbnail' not in parsed_meta['attachments'][1]

        assert signed[1] is original_messages[1]

    def test_preserves_poisoned_non_dict_rows_and_malformed_metadata(self, monkeypatch):
        _setup_signing_mocks(monkeypatch, signed_url='https://signed.example/v4')
        malformed_bracket_meta = json.dumps({'attachments': [{'id': 'f1', 'thumbnail': 'http://['}]})
        messages = [
            'not-a-dict',
            None,
            {'id': 'm1', 'metadata': '{not valid json attachments'},
            {'id': 'm2', 'metadata': malformed_bracket_meta},
        ]

        signed = chat_file_thumbnails.sign_message_chat_thumbnails('user-1', messages)

        assert signed[0] == 'not-a-dict'
        assert signed[1] is None
        assert signed[2]['metadata'] == '{not valid json attachments'
        parsed = json.loads(signed[3]['metadata'])
        assert 'thumbnail' not in parsed['attachments'][0]

    def test_signs_and_fences_desktop_resource_card_thumbnails(self, monkeypatch):
        _setup_signing_mocks(monkeypatch, signed_url='https://signed.example/resource-v4')
        raw_metadata = json.dumps(
            {
                'resources': [
                    {
                        'id': 'attachment:1',
                        'origin': 'userAttachment',
                        'thumbnailURL': 'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/user-1/card_thumb.png?X-Goog-Signature=old',
                    },
                    {
                        'id': 'attachment:2',
                        'origin': 'userAttachment',
                        'thumbnailURL': 'https://storage.googleapis.com/39o4cj6tj7rcgcoy_chat_files/victim/secret.png',
                    },
                ]
            }
        )
        signed = chat_file_thumbnails.sign_message_chat_thumbnails('user-1', [{'id': 'm1', 'metadata': raw_metadata}])

        parsed = json.loads(signed[0]['metadata'])
        assert parsed['resources'][0]['thumbnailURL'] == 'https://signed.example/resource-v4'
        assert 'thumbnailURL' not in parsed['resources'][1]


class TestRouterResponseSigning:
    def test_v2_and_v1_file_upload_persist_object_path_and_return_signed_url(self):
        import io

        from PIL import Image

        from tests.unit import _chat_router_test_harness as harness
        from tests.unit.test_chat_file_upload_picked_name import _make_chat_client

        client, chat_mod, saved = _make_chat_client()
        try:
            buf = io.BytesIO()
            Image.new('RGB', (16, 16), (10, 20, 30)).save(buf, format='PNG')
            png_bytes = buf.getvalue()

            chat_mod.FileChatTool.upload = MagicMock(
                return_value={
                    'file_name': 'photo.png',
                    'file_id': 'file-1',
                    'mime_type': 'image/png',
                    'thumbnail': '/tmp/fake_thumb.png',
                    'thumbnail_name': 'fake_thumb.png',
                }
            )
            chat_mod.storage.upload_multi_chat_files = MagicMock(
                return_value={'/tmp/fake_thumb.png': 'test-uid/fake_thumb.png'}
            )
            chat_mod.chat_file_thumbnails.sign_chat_file_dict = MagicMock(
                side_effect=lambda uid, item: {**item, 'thumbnail': f'https://signed.example/{uid}/{item["thumbnail"]}'}
            )
            persisted = []
            chat_mod.chat_db.add_multi_files = MagicMock(side_effect=lambda uid, rows: persisted.extend(rows))

            for route in ('/v2/files', '/v1/files'):
                persisted.clear()
                resp = client.post(route, files=[('files', ('photo.png', png_bytes, 'image/png'))])
                assert resp.status_code == 200
                body = resp.json()
                assert body[0]['thumbnail'] == 'https://signed.example/test-uid/test-uid/fake_thumb.png'
                assert persisted[0]['thumbnail'] == 'test-uid/fake_thumb.png'
        finally:
            harness.cleanup(saved)

    def test_v2_messages_signs_thumbnails_on_read(self):
        from tests.unit import _chat_router_test_harness as harness
        from tests.unit.test_chat_file_upload_picked_name import _make_chat_client

        client, chat_mod, saved = _make_chat_client()
        try:
            now = datetime.datetime.now(datetime.timezone.utc)
            raw_messages = [
                {
                    'id': 'm1',
                    'text': 'look',
                    'created_at': now,
                    'sender': 'human',
                    'type': 'text',
                    'files_id': ['f1'],
                    'files': [
                        {
                            'id': 'f1',
                            'name': 'pic.png',
                            'mime_type': 'image/png',
                            'openai_file_id': 'file-1',
                            'thumbnail': 'test-uid/pic_thumb.png',
                            'created_at': now,
                        }
                    ],
                }
            ]
            chat_mod.chat_db.get_messages = MagicMock(return_value=raw_messages)
            chat_mod.chat_file_thumbnails.sign_message_chat_thumbnails = MagicMock(
                side_effect=lambda uid, msgs: [
                    {**m, 'files': [{**f, 'thumbnail': 'https://signed.example/read'} for f in m['files']]}
                    for m in msgs
                ]
            )

            resp = client.get('/v2/messages')
            assert resp.status_code == 200
            body = resp.json()
            assert body[0]['files'][0]['thumbnail'] == 'https://signed.example/read'
            chat_mod.chat_file_thumbnails.sign_message_chat_thumbnails.assert_called_once()
        finally:
            harness.cleanup(saved)

    def test_chat_video_route_returns_signed_thumbnail(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from routers import chat_video

        now = datetime.datetime.now(datetime.timezone.utc)
        row = {
            'id': 'v1',
            'name': 'clip.jpg',
            'mime_type': 'image/jpeg',
            'openai_file_id': 'file-v1',
            'created_at': now,
            'thumbnail': 'u1/clip_thumb.jpeg',
            'video': {'duration_seconds': 5.0},
        }
        monkeypatch.setattr(chat_video.video_upload, 'video_from_frames', MagicMock(return_value=row))
        monkeypatch.setattr(
            chat_video.chat_file_thumbnails,
            'sign_chat_file_dict',
            MagicMock(side_effect=lambda uid, item: {**item, 'thumbnail': 'https://signed.example/video-poster'}),
        )

        app = FastAPI()
        app.include_router(chat_video.router)
        app.dependency_overrides[chat_video.auth.get_current_user_uid] = lambda: 'u1'
        for route in app.routes:
            if getattr(route, 'path', None) == '/v2/files/video':
                for dep in route.dependant.dependencies:
                    app.dependency_overrides[dep.call] = lambda: 'u1'

        client = TestClient(app)
        resp = client.post(
            '/v2/files/video',
            files=[('frames', ('f0.jpg', b'\xff\xd8\xff', 'image/jpeg'))],
            data={'frame_times': '[0.0]', 'duration_seconds': '5.0', 'name': 'clip.mov'},
        )
        assert resp.status_code == 200
        assert resp.json()[0]['thumbnail'] == 'https://signed.example/video-poster'

    def test_desktop_messages_and_reconcile_sign_metadata_thumbnails(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from routers import chat_sessions

        now = datetime.datetime.now(datetime.timezone.utc)
        raw_meta = json.dumps(
            {
                'attachments': [
                    {
                        'id': 'f1',
                        'name': 'shot.png',
                        'mime_type': 'image/png',
                        'thumbnail': 'u1/shot_thumb.png',
                    }
                ]
            }
        )
        msg_row = {
            'id': 'm1',
            'text': 'desktop msg',
            'created_at': now,
            'sender': 'human',
            'type': 'text',
            'metadata': raw_meta,
        }
        monkeypatch.setattr(chat_sessions.chat_db, 'get_messages', MagicMock(return_value=[msg_row]))
        monkeypatch.setattr(
            chat_sessions.chat_db,
            'get_messages_reconcile_page',
            MagicMock(return_value=([msg_row], None, False)),
        )
        _setup_signing_mocks(monkeypatch, signed_url='https://signed.example/desktop-v4')

        app = FastAPI()
        app.include_router(chat_sessions.router)
        app.dependency_overrides[chat_sessions.auth.get_current_user_uid] = lambda: 'u1'
        client = TestClient(app)

        r1 = client.get('/v2/desktop/messages')
        assert r1.status_code == 200
        meta1 = json.loads(r1.json()[0]['metadata'])
        assert meta1['attachments'][0]['thumbnail'] == 'https://signed.example/desktop-v4'

        r2 = client.get('/v2/desktop/messages/reconcile')
        assert r2.status_code == 200
        meta2 = json.loads(r2.json()['messages'][0]['metadata'])
        assert meta2['attachments'][0]['thumbnail'] == 'https://signed.example/desktop-v4'


@pytest.mark.parametrize(
    ('minutes', 'seconds_left', 'expected'),
    [
        (60, 15 * 60, 'https://cached'),
        (60, 15 * 60 - 1, 'https://new'),
        (15, 225, 'https://cached'),
        (15, 30, 'https://new'),
    ],
)
def test_audio_link_about_to_expire_is_signed_again(monkeypatch, minutes, seconds_left, expected):
    blob, _, _, _, set_cache, _ = _setup_signing_mocks(
        monkeypatch, cached_url='https://cached', cached_ttl=seconds_left, signed_url='https://new'
    )
    blob.name = 'audio/a.wav'

    assert storage._get_signed_url(blob, minutes) == expected
    assert set_cache.called is (expected == 'https://new')
