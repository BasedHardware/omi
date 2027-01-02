from unittest.mock import AsyncMock

import httpx
import pytest

from utils import social


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [404, 408, 429, 500])
async def test_social_retries_only_transient_http_errors(monkeypatch, status):
    response = httpx.Response(status, request=httpx.Request('GET', 'https://example.com'))
    with pytest.raises(httpx.HTTPStatusError) as error:
        response.raise_for_status()
    fetch = AsyncMock(side_effect=[error.value, 'ok'])
    sleep = AsyncMock()
    monkeypatch.setattr(social.asyncio, 'sleep', sleep)
    if status == 404:
        with pytest.raises(httpx.HTTPStatusError):
            await social.async_with_retry('lookup', fetch)
        fetch.assert_awaited_once()
        sleep.assert_not_awaited()
    else:
        assert await social.async_with_retry('lookup', fetch) == 'ok'
        assert fetch.await_count == 2
        sleep.assert_awaited_once_with(1)
