import pytest
from fastapi import HTTPException

from routers import desktop_tts_updates as router
from routers.desktop_tts_updates import ReleaseInfo, _appcast_xml, _manual_download_url


def _release(**overrides):
    values = {
        "version": "1.0.0",
        "build_number": 1,
        "download_url": "https://example.com/Omi.zip",
        "ed_signature": "signature",
        "published_at": "2026-07-26T00:00:00Z",
        "is_live": True,
    }
    values.update(overrides)
    return ReleaseInfo(**values)


def test_appcast_deduplicates_staging_and_preserves_stable_default_channel():
    xml = _appcast_xml(
        [
            _release(version="2.0.0"),
            _release(version="1.0.0", channel="staging"),
            _release(version="3.0.0", channel="stable"),
        ],
        "macos",
    )
    assert "Omi 2.0.0" in xml
    assert "Omi 1.0.0" not in xml
    assert "Omi 3.0.0" in xml
    assert xml.count("<sparkle:channel>") == 1


def test_release_secret_comparison_handles_non_ascii_header(monkeypatch):
    monkeypatch.setenv('RELEASE_SECRET', 'synthetic-secret')
    assert router._release_authorized('synthetic-secret')
    assert not router._release_authorized('synthetic-sécret')


def test_manual_download_prefers_explicit_dmg_then_github_zip_derivation():
    assert (
        _manual_download_url(_release(manual_download_url="https://example.com/custom.dmg"))
        == "https://example.com/custom.dmg"
    )
    assert _manual_download_url(_release()) == "https://example.com/Omi.dmg"


async def _audio_chunks():
    yield b'mp3'


async def _run_blocking(_executor, function, *_args, **_kwargs):
    if function is router.redis_db.check_tts_rate_limit_for_user:
        return 0, None
    raise AssertionError(function)


@pytest.mark.asyncio
@pytest.mark.parametrize('provider', ['gemini', 'legacy'])
async def test_desktop_answers_through_gemini_whatever_the_phone_provider_is(monkeypatch, provider):
    monkeypatch.setenv('TTS_PROVIDER', provider)
    calls = []

    async def open_stream(**kwargs):
        calls.append(kwargs)
        return _audio_chunks()

    async def run_blocking(executor, function, *args, **kwargs):
        assert kwargs['char_count'] == len('hello') + len('warm and calm')
        return await _run_blocking(executor, function, *args, **kwargs)

    monkeypatch.setattr(router, 'run_blocking', run_blocking)
    monkeypatch.setattr(router, 'open_gemini_mp3_stream', open_stream)

    response = await router.tts_synthesize(
        router.TtsSynthesizeRequest(text='hello', voice_id='future_voice', instructions='warm and calm'), uid='u'
    )
    body = b''.join([chunk async for chunk in response.body_iterator])

    assert response.media_type == 'audio/mpeg'
    assert body == b'mp3'
    assert calls == [
        {
            'text': 'hello',
            'voice_id': 'future_voice',
            'client': 'desktop',
            'style': 'warm and calm',
        }
    ]


@pytest.mark.asyncio
async def test_desktop_always_applies_the_rate_limit(monkeypatch):
    calls = []

    async def run_blocking(_executor, function, *_args, **kwargs):
        calls.append((function, kwargs))
        return (0, None)

    async def open_stream(**_kwargs):
        return _audio_chunks()

    monkeypatch.setattr(router, 'run_blocking', run_blocking)
    monkeypatch.setattr(router, 'open_gemini_mp3_stream', open_stream)

    await router.tts_synthesize(router.TtsSynthesizeRequest(text='hello', voice_id='shimmer'), uid='u')

    assert any(function is router.redis_db.check_tts_rate_limit_for_user for function, _kwargs in calls)


@pytest.mark.asyncio
async def test_desktop_gemini_provider_401_cannot_invalidate_omi_session(monkeypatch):
    async def fail_stream(**_kwargs):
        raise router.TtsUpstreamError(401)

    monkeypatch.setattr(router, 'run_blocking', _run_blocking)
    monkeypatch.setattr(router, 'open_gemini_mp3_stream', fail_stream)

    with pytest.raises(HTTPException) as exc_info:
        await router.tts_synthesize(router.TtsSynthesizeRequest(text='hello', voice_id='shimmer'), uid='u')

    assert exc_info.value.status_code == 502


def test_desktop_route_rejects_overlong_instructions(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[router.get_current_user_uid] = lambda: 'synthetic-owner'
    monkeypatch.setattr(router, 'run_blocking', lambda *_a, **_k: pytest.fail('request admitted'))

    with TestClient(app) as client:
        response = client.post(
            '/v1/tts/synthesize', json={'text': 'hi', 'instructions': 'x' * (router._MAX_TTS_INSTRUCTION_CHARS + 1)}
        )
    assert response.status_code == 400, response.text
