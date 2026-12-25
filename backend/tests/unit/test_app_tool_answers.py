"""What the chat model reads from an app's JSON answer.

Apps answer ``{"result": null, "error": "..."}`` with status 200, and some keep the content
in ``data``. The model used to read the word "None", or a count without the list.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import utils.retrieval.tools.app_tools as app_tools
from models.app import ChatTool

pytestmark = pytest.mark.usefixtures('public_dns')


async def _answer(body, configurable=None):
    tool = ChatTool(name='lookup', description='d', endpoint='https://app.example/tools/lookup')
    response = MagicMock(status_code=200)
    response.json.return_value = body
    client = AsyncMock()
    client.request = AsyncMock(return_value=response)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    with (
        patch.object(app_tools, 'is_app_webhook_disabled', return_value=False),
        patch.object(app_tools, 'get_cached_user_geolocation', return_value=None),
        patch.object(app_tools, 'get_webhook_circuit_breaker', return_value=MagicMock()),
        patch.object(app_tools, 'record_app_webhook_success'),
        patch('httpx.AsyncClient', return_value=client),
    ):
        config = {'configurable': {'user_id': 'uid-1', **(configurable or {})}}
        return await app_tools._call_tool_endpoint({}, config, tool, 'app-1')


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('body', 'expected'),
    [
        ({'result': None, 'error': 'Please connect your account first.'}, 'Please connect your account first.'),
        ({'result': None, 'error': None, 'message': 'Saved.'}, 'Saved.'),
        ({'success': True, 'message': 'Found 1 event(s).', 'data': [{'place': 'Alaska'}]}, "Alaska"),
        ({'success': True, 'message': 'Found 1 event(s).', 'data': [{'place': 'Alaska'}]}, 'Found 1 event(s).'),
        ({'success': False, 'error': '', 'message': 'No match.', 'data': None}, 'No match.'),
        ({'error': True, 'message': 'Not connected.'}, 'Not connected.'),
        ({'error': 'No such city.'}, 'No such city.'),
        ({'result': '3 open tasks', 'error': None}, '3 open tasks'),
        ({'result': '', 'error': None}, ''),
        ({'temperature': 21}, "{'temperature': 21}"),
    ],
)
async def test_model_reads_the_part_that_carries_the_answer(body, expected):
    rendered = await _answer(body)

    assert expected in rendered
    assert 'None' not in rendered


@pytest.mark.asyncio
async def test_false_and_zero_results_are_still_results():
    assert '\n0\n' in await _answer({'result': 0, 'error': 'ignored'})
    assert '\nFalse\n' in await _answer({'result': False, 'message': 'ignored'})


@pytest.mark.asyncio
async def test_large_app_data_is_cut_and_says_so():
    rendered = await _answer({'message': 'Found it.', 'data': 'x' * 50_000})

    assert 'Found it.' in rendered and len(rendered) < 10_000
    assert '50,000' in rendered or '50000' in rendered
