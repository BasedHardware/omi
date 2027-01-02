"""The page reader finds the account the way chat sets it, with modules loaded in the server's order."""

import main  # noqa: F401  # isort: skip  # First: the import order decides which context the tools share.

import httpx

from utils import webhook_delivery
from utils.retrieval import agentic
from utils.retrieval.tools import web_tools


async def test_page_reader_uses_the_account_that_chat_sets(monkeypatch):
    checked = []

    def not_blocked(uid, *, fresh):
        checked.append((uid, fresh))
        return False

    def page(_request):
        return httpx.Response(200, headers={'Content-Type': 'text/html'}, text='<p>Ordinary page</p>')

    client = httpx.AsyncClient(transport=httpx.MockTransport(page))
    monkeypatch.setattr(webhook_delivery, 'account_deletion_blocks_user_work', not_blocked)
    monkeypatch.setattr(web_tools, 'get_page_reader_client', lambda: client)
    monkeypatch.setattr(web_tools, 'safe_request_targets', lambda url: [(url, {'headers': {}, 'extensions': {}})])

    token = agentic.agent_config_context.set({'configurable': {'user_id': 'uid-1'}})
    try:
        result = await web_tools.fetch_url_tool.coroutine('https://page.example/')
    finally:
        agentic.agent_config_context.reset(token)
        await client.aclose()

    assert 'Ordinary page' in result
    assert checked == [('uid-1', True)]
