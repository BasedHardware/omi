"""An MCP tool keeps the shape of its inputs."""

from unittest.mock import AsyncMock, patch

import pytest

import utils.retrieval.tools.app_tools as app_tools
from models.app import ChatTool
from utils.retrieval.agentic import _langchain_tool_to_openai

URL = 'https://mcp.example/inputs'
PARAMETERS = {
    'properties': {
        'parent': {
            'type': 'object',
            'description': 'Where the page goes.',
            'properties': {'page_id': {'type': 'string'}},
            'required': ['page_id'],
        },
        'children': {'type': 'array', 'items': {'type': 'object'}},
        'icon': {'type': ['object', 'null']},
        'cover': {'anyOf': [{'type': 'object', 'properties': {'url': {'type': 'string'}}}, {'type': 'null'}]},
        'limit': {'type': ['integer', 'null']},
        'mode': {'type': 'string', 'enum': ['draft', 'live']},
        'title': {'type': 'string', 'description': 'Title.'},
    },
    'required': ['parent'],
}


def _tool(parameters=None):
    tool = ChatTool(name='create_page', description='d', endpoint='', is_mcp=True, parameters=parameters)
    return app_tools.create_app_tool(tool, 'app-mcp', 'Mcp', mcp_server_url=URL)


@pytest.fixture(autouse=True)
def _no_storage():
    with (
        patch.object(app_tools, 'is_app_webhook_disabled', return_value=False),
        patch.object(app_tools, 'record_app_webhook_success'),
        patch.object(app_tools, 'record_app_webhook_failure', return_value=0),
    ):
        yield


@pytest.mark.asyncio
async def test_objects_reach_the_server_as_objects():
    arguments = {
        'parent': {'page_id': 'p1'},
        'children': [{'text': 'hi'}],
        'icon': {'emoji': 'x'},
        'cover': {'url': 'https://example.com/a.png'},
        'limit': 3,
    }
    with patch.object(app_tools, 'call_mcp_tool', new_callable=AsyncMock, return_value='ok') as call:
        await _tool(PARAMETERS).ainvoke(arguments)

    assert call.call_args.args[2] == arguments


def test_model_sees_the_shape_and_allowed_values():
    properties = _langchain_tool_to_openai(_tool(PARAMETERS))['function']['parameters']['properties']

    assert properties['parent']['type'] == 'object'
    assert properties['parent']['description'].startswith('Where the page goes. JSON schema: ')
    assert '"page_id"' in properties['parent']['description']
    assert '{"type": "object"}' in properties['children']['description']
    assert '["draft", "live"]' in properties['mode']['description']
    assert properties['title']['description'] == 'Title.'


@pytest.mark.parametrize('options', [[True, {'type': 'null'}], [None], 'object', {'type': 'object'}])
def test_a_malformed_choice_of_shapes_is_sent_as_text(options):
    properties = _tool({'properties': {'cover': {'anyOf': options}}}).args_schema.model_json_schema()['properties']

    assert {'type': 'string'} in properties['cover']['anyOf']


def test_a_huge_input_shape_is_cut():
    parameters = {'properties': {'mode': {'type': 'string', 'enum': [f'option-{i}' for i in range(5000)]}}}
    properties = _tool(parameters).args_schema.model_json_schema()['properties']

    assert '"option-0"' in properties['mode']['description']
    assert len(properties['mode']['description']) < 2100
