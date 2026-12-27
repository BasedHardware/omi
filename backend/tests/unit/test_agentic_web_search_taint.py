"""The chat agent never offers a provider-executed web search tool."""

from utils.retrieval import agentic

WEB_SEARCH_NAME = 'web_search'


def test_convert_tools_does_not_offer_anthropic_server_web_search():
    """Live composition is OpenAI function tools."""
    schemas, _ = agentic._convert_tools([], [])
    top_level_names = [schema.get('name') for schema in schemas]
    function_names = [schema.get('function', {}).get('name') for schema in schemas if isinstance(schema, dict)]
    assert WEB_SEARCH_NAME not in top_level_names
    assert WEB_SEARCH_NAME not in function_names
