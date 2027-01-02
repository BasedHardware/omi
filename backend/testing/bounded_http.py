"""Adapters for tests whose HTTP spies inspect the outgoing request only."""


async def mock_post(client, method, url, *, max_bytes, **kwargs):
    assert method == 'POST'
    return await client.post(url, **kwargs)


async def mock_request(client, method, url, *, max_bytes, **kwargs):
    return await client.request(method, url, **kwargs)
