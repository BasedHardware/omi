import os
from enum import Enum
import json
from typing import List, Optional
from datetime import datetime, timedelta
import requests
import logging
import time
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool
from pydantic import BaseModel, Field

# Shared FieldInfo for the api_key parameter repeated across every MCP tool.
_API_KEY_FIELD = Field(
    description="The user's MCP API key. If not provided, it will be read from the OMI_API_KEY environment variable. For more details, see https://docs.omi.me/doc/developer/MCP",
    default=None,
)


class MemoryCategory(str, Enum):
    core = "core"
    hobbies = "hobbies"
    lifestyle = "lifestyle"
    interests = "interests"
    habits = "habits"
    work = "work"
    skills = "skills"
    learnings = "learnings"
    other = "other"


class ConversationCategory(str, Enum):
    personal = "personal"
    education = "education"
    health = "health"
    finance = "finance"
    legal = "legal"
    philosophy = "philosophy"
    spiritual = "spiritual"
    science = "science"
    entrepreneurship = "entrepreneurship"
    parenting = "parenting"
    romance = "romantic"
    travel = "travel"
    inspiration = "inspiration"
    technology = "technology"
    business = "business"
    social = "social"
    work = "work"
    sports = "sports"
    politics = "politics"
    literature = "literature"
    history = "history"
    architecture = "architecture"
    music = "music"
    weather = "weather"
    news = "news"
    entertainment = "entertainment"
    psychology = "psychology"
    real = "real"
    design = "design"
    family = "family"
    economics = "economics"
    environment = "environment"
    other = "other"


base_url = os.getenv("OMI_API_BASE_URL", "https://api.omi.me/v1/mcp/")
if not base_url or base_url == "":
    raise Exception("Base URL not found")


class OmiTools(str, Enum):
    GET_MEMORIES = "get_memories"
    SEARCH_MEMORIES = "search_memories"
    CREATE_MEMORY = "create_memory"
    DELETE_MEMORY = "delete_memory"
    EDIT_MEMORY = "edit_memory"
    GET_CONVERSATIONS = "get_conversations"
    GET_CONVERSATION_BY_ID = "get_conversation_by_id"
    SEARCH_CONVERSATIONS = "search_conversations"


class GetMemories(BaseModel):
    api_key: Optional[str] = _API_KEY_FIELD
    categories: List[MemoryCategory] = Field(description="The categories of memories to filter by.", default=[])
    limit: int = Field(description="The number of memories to retrieve.", default=100)
    offset: int = Field(description="The offset of the memories to retrieve.", default=0)


class CreateMemory(BaseModel):
    api_key: Optional[str] = _API_KEY_FIELD
    content: str = Field(description="The content of the memory.")
    category: MemoryCategory = Field(description="The category of the memory to create.")


class DeleteMemory(BaseModel):
    api_key: Optional[str] = _API_KEY_FIELD
    memory_id: str = Field(description="The ID of the memory to delete.")


class EditMemory(BaseModel):
    api_key: Optional[str] = _API_KEY_FIELD
    memory_id: str = Field(description="The ID of the memory to edit.")
    content: str = Field(description="The new content for the memory.")


class SearchMemories(BaseModel):
    api_key: Optional[str] = _API_KEY_FIELD
    query: str = Field(description="Natural language search query to find relevant memories.")
    limit: int = Field(description="Maximum number of results to return.", default=10)


class GetConversations(BaseModel):
    api_key: Optional[str] = _API_KEY_FIELD
    start_date: Optional[str] = Field(description="Filter conversations after this date (yyyy-mm-dd)", default=None)
    end_date: Optional[str] = Field(description="Filter conversations before this date (yyyy-mm-dd)", default=None)
    categories: List[ConversationCategory] = Field(description="Filter by conversation categories.", default=[])
    limit: int = Field(description="The number of conversations to retrieve.", default=100)
    offset: int = Field(description="The offset of the conversations to retrieve.", default=0)


class GetConversationById(BaseModel):
    api_key: Optional[str] = _API_KEY_FIELD
    conversation_id: str = Field(description="The ID of the conversation to retrieve.")


class SearchConversations(BaseModel):
    api_key: Optional[str] = _API_KEY_FIELD
    query: str = Field(description="Natural language search query to find relevant conversations.")
    limit: int = Field(description="Maximum number of results to return.", default=10)
    start_date: Optional[str] = Field(description="Filter conversations after this date (yyyy-mm-dd).", default=None)
    end_date: Optional[str] = Field(description="Filter conversations before this date (yyyy-mm-dd).", default=None)


def _response_json(response: requests.Response):
    """Reject failed API calls without exposing query strings or response bodies."""
    try:
        response.raise_for_status()
    except requests.HTTPError:
        raise requests.HTTPError(
            f"Omi API request failed (HTTP {response.status_code})",
            response=response,
        ) from None
    return response.json()


# Longer than the server's own limit for a read, shorter than the minute many MCP hosts wait for a tool.
_TIMEOUT_SECONDS = 45
_CONNECT_TIMEOUT_SECONDS = 10
# A page the server cut short is continued from the server's position: this many reads at most,
# and _TIMEOUT_SECONDS for all of them together.
_MAX_LIST_READS = 5


def _request(method: str, path: str, api_key: str, *, seconds: float = _TIMEOUT_SECONDS, **kwargs) -> requests.Response:
    """Send one request that always ends. Its errors never carry the URL, which can hold a memory's text."""
    try:
        return getattr(requests, method)(
            f"{base_url}{path}",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=(min(_CONNECT_TIMEOUT_SECONDS, seconds), seconds),
            **kwargs,
        )
    except requests.RequestException as e:
        message = "Omi API did not answer in time." if isinstance(e, requests.Timeout) else "Could not reach the Omi API."
        if method != "get" and not isinstance(e, requests.ConnectTimeout):
            message += " The change may have been saved: check before trying again."
        raise type(e)(message) from None


class UnfinishedRead(requests.RequestException):
    """A list was not read to the end. ``rows`` is the part that was."""

    def __init__(self, reason: str, rows: list):
        super().__init__(f"{reason} Retry, or ask for a smaller range.")
        self.rows = rows


def _get_list(path: str, params: dict, api_key: str) -> list:
    """Read one list, continuing pages the server cut short. Never returns part of it as the whole."""
    query = dict(params)
    rows: list = []
    reason = "Omi API could not finish this read in time."
    deadline = time.monotonic() + _TIMEOUT_SECONDS
    for _ in range(_MAX_LIST_READS):
        left = deadline - time.monotonic()
        if left < 1:
            break
        try:
            response = _request("get", path, api_key, seconds=left, params=query)
            page = _response_json(response)
        except requests.RequestException as e:
            if not rows:
                raise
            reason = f"{str(e).rstrip('.')}."
            break
        if not isinstance(page, list):
            return page
        rows += page
        if response.headers.get("X-Omi-List-Truncated") != "true" or len(rows) >= params["limit"]:
            return rows
        cursor = response.headers.get("X-Next-Cursor")
        if not page or not cursor:
            break
        query.update(cursor=cursor, offset=0, limit=params["limit"] - len(rows))
    raise UnfinishedRead(reason, rows)


def _list_content(read) -> list[TextContent]:
    """The rows of a list, and a plain statement when they are not all of it."""
    try:
        return [TextContent(type="text", text=json.dumps(read(), indent=2))]
    except UnfinishedRead as e:
        if not e.rows:
            raise
        return [
            TextContent(type="text", text=json.dumps(e.rows, indent=2)),
            TextContent(type="text", text=f"Incomplete: only the first {len(e.rows)} results are above. {e}"),
        ]


def _parse_categories(categories, category_cls: type, logger: logging.Logger) -> list:
    """Parse a category filter, failing closed on any value this tool cannot use.

    An unknown category used to be logged and dropped. Dropping every value of a
    filter leaves an *empty* list, and both dispatchers only send the filter when
    it is non-empty -- so "get my finance memories" (a conversation category, not
    a memory one) requested the unfiltered list and the model reasoned over every
    memory the user has, with nothing in the response to say the filter was gone.
    That is the same silent-widening failure #13941 removed from the date filters
    just below; categories now surface the same field-naming ValueError instead.
    """
    if not isinstance(categories, list):
        raise ValueError(f"categories must be a list, got {type(categories)}")
    parsed = []
    for category in categories:
        try:
            parsed.append(category_cls(category))
        except ValueError:
            logger.warning(f"Rejecting unknown category: {category}")
            valid = ", ".join(member.value for member in category_cls)
            raise ValueError(f"Invalid category '{category}'. Expected one of: {valid}.") from None
    return parsed


def _parse_date_only(value: str, field: str) -> datetime:
    """Parse a YYYY-MM-DD date filter, naming the field when it is malformed.

    A date filter that cannot be parsed must surface as an error to the model
    instead of being silently dropped (which would return unfiltered results).
    """
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"Invalid {field} '{value}'. Expected YYYY-MM-DD.") from None


def get_memories(
    logger: logging.Logger,
    api_key: str,
    offset: int = 0,
    limit: int = 100,
    categories: List[MemoryCategory] = [],
) -> List:
    logger.info(f"Getting memories with params: {offset}, {limit}, {categories}")
    params = {"offset": offset, "limit": limit}
    if categories:
        params["categories"] = ",".join([c.value for c in categories])
    logger.info(f"get_memories params: {params}")
    try:
        return _get_list("memories", params, api_key)
    except Exception as e:
        logger.error(f"Error getting memories: {e}")
        raise e


def create_memory(api_key: str, content: str, category: MemoryCategory) -> dict:
    response = _request(
        "post",
        "memories",
        api_key,
        json={"content": content, "category": category},
    )
    return _response_json(response)


def delete_memory(api_key: str, memory_id: str) -> dict:
    response = _request(
        "delete",
        f"memories/{memory_id}",
        api_key,
    )
    return _response_json(response)


def edit_memory(api_key: str, memory_id: str, content: str) -> dict:
    response = _request(
        "patch",
        f"memories/{memory_id}",
        api_key,
        params={"value": content},
    )
    return _response_json(response)


def search_memories(
    logger: logging.Logger,
    api_key: str,
    query: str,
    limit: int = 10,
) -> List:
    logger.info(f"Searching memories with limit={limit}")
    response = _request(
        "get",
        "memories/search",
        api_key,
        params={"query": query, "limit": limit},
    )
    return _response_json(response)


def get_conversations(
    logger: logging.Logger,
    api_key: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    categories: List[ConversationCategory] = [],
    limit: int = 100,
    offset: int = 0,
) -> List:
    params = {"limit": limit, "offset": offset}
    if start_date:
        params["start_date"] = _parse_date_only(start_date, "start_date").isoformat()
    if end_date:
        # Set to end of day (23:59:59) so the entire day is included
        params["end_date"] = (_parse_date_only(end_date, "end_date") + timedelta(days=1) - timedelta(seconds=1)).isoformat()
    if categories:
        params["categories"] = ",".join([c.value for c in categories])

    logger.info(f"Getting conversations with params: {params}")
    return _get_list("conversations", params, api_key)


def get_conversation_by_id(api_key: str, conversation_id: str) -> dict:
    response = _request(
        "get",
        f"conversations/{conversation_id}",
        api_key,
    )
    return _response_json(response)


def search_conversations(
    logger: logging.Logger,
    api_key: str,
    query: str,
    limit: int = 10,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> List:
    params = {"query": query, "limit": limit}
    if start_date:
        # The backend's /v1/mcp/conversations/search parses YYYY-MM-DD and 400s
        # on anything else; validate here so the error names the bad argument
        # instead of surfacing as an opaque HTTP 400.
        params["start_date"] = _parse_date_only(start_date, "start_date").strftime("%Y-%m-%d")
    if end_date:
        params["end_date"] = _parse_date_only(end_date, "end_date").strftime("%Y-%m-%d")

    logger.info(f"Searching conversations with limit={limit}")
    response = _request(
        "get",
        "conversations/search",
        api_key,
        params=params,
    )
    return _response_json(response)


def _get_tools() -> list[Tool]:
    return [
        Tool(
            name=OmiTools.GET_MEMORIES,
            description="Retrieve a list of memories. A memory is a known fact about the user across multiple domains.",
            inputSchema=GetMemories.model_json_schema(),
        ),
        Tool(
            name=OmiTools.SEARCH_MEMORIES,
            description="Semantic search across memories. Returns memories ranked by relevance to a natural language query.",
            inputSchema=SearchMemories.model_json_schema(),
        ),
        Tool(
            name=OmiTools.CREATE_MEMORY,
            description="Create a new memory. A memory is a known fact about the user across multiple domains.",
            inputSchema=CreateMemory.model_json_schema(),
        ),
        Tool(
            name=OmiTools.DELETE_MEMORY,
            description="Delete a memory by ID. A memory is a known fact about the user across multiple domains.",
            inputSchema=DeleteMemory.model_json_schema(),
        ),
        Tool(
            name=OmiTools.EDIT_MEMORY,
            description="Edit a memory's content. A memory is a known fact about the user across multiple domains.",
            inputSchema=EditMemory.model_json_schema(),
        ),
        Tool(
            name=OmiTools.GET_CONVERSATIONS,
            description="Retrieve a list of conversation metadata. To get full transcripts, use get_conversation_by_id.",
            inputSchema=GetConversations.model_json_schema(),
        ),
        Tool(
            name=OmiTools.GET_CONVERSATION_BY_ID,
            description="Retrieve a conversation by ID including each segment of the transcript.",
            inputSchema=GetConversationById.model_json_schema(),
        ),
        Tool(
            name=OmiTools.SEARCH_CONVERSATIONS,
            description="Semantic search across conversations. Returns conversations ranked by relevance to a natural language query.",
            inputSchema=SearchConversations.model_json_schema(),
        ),
    ]


async def _execute_tool(name: str, arguments: dict, logger: logging.Logger) -> list[TextContent]:
    log_args = {k: (v if k != "api_key" else "***") for k, v in arguments.items()}
    logger.info(f"Calling tool: {name} with arguments: {log_args}")

    api_key = arguments.get("api_key") or os.getenv("OMI_API_KEY")
    if not api_key:
        raise ValueError("API key not provided and OMI_API_KEY environment variable not set.")

    if name == OmiTools.GET_MEMORIES:
        categories_enum = _parse_categories(arguments.get("categories", []), MemoryCategory, logger)

        return _list_content(
            lambda: get_memories(
                logger,
                api_key,
                offset=arguments.get("offset", 0),
                limit=arguments.get("limit", 100),
                categories=categories_enum,
            )
        )

    elif name == OmiTools.SEARCH_MEMORIES:
        query = arguments.get("query")
        if not query:
            raise ValueError("query is required for search_memories")
        result = search_memories(
            logger,
            api_key,
            query=query,
            limit=arguments.get("limit", 10),
        )
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    elif name == OmiTools.CREATE_MEMORY:
        result = create_memory(
            api_key,
            content=arguments["content"],
            category=arguments["category"],
        )
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    elif name == OmiTools.DELETE_MEMORY:
        result = delete_memory(api_key, memory_id=arguments["memory_id"])
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    elif name == OmiTools.EDIT_MEMORY:
        result = edit_memory(
            api_key,
            memory_id=arguments["memory_id"],
            content=arguments["content"],
        )
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    elif name == OmiTools.GET_CONVERSATIONS:
        categories_enum = _parse_categories(arguments.get("categories", []), ConversationCategory, logger)

        return _list_content(
            lambda: get_conversations(
                logger,
                api_key,
                start_date=arguments.get("start_date"),
                end_date=arguments.get("end_date"),
                categories=categories_enum,
                limit=arguments.get("limit", 20),
                offset=arguments.get("offset", 0),
            )
        )

    elif name == OmiTools.GET_CONVERSATION_BY_ID:
        result = get_conversation_by_id(api_key, conversation_id=arguments["conversation_id"])
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    elif name == OmiTools.SEARCH_CONVERSATIONS:
        query = arguments.get("query")
        if not query:
            raise ValueError("query is required for search_conversations")
        result = search_conversations(
            logger,
            api_key,
            query=query,
            limit=arguments.get("limit", 10),
            start_date=arguments.get("start_date"),
            end_date=arguments.get("end_date"),
        )
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    raise ValueError(f"Unknown tool: {name}")


def create_server(logger: Optional[logging.Logger] = None) -> Server:
    log = logger or logging.getLogger(__name__)

    if hasattr(Server, "list_tools"):
        server = Server("mcp-omi")

        @server.list_tools()
        async def list_tools() -> list[Tool]:
            return _get_tools()

        @server.call_tool()
        async def call_tool(name: str, arguments: dict) -> list[TextContent]:
            return await _execute_tool(name, arguments, log)

        return server
    else:
        async def on_list_tools(ctx, params):
            from mcp.types import ListToolsResult
            return ListToolsResult(tools=_get_tools())

        async def on_call_tool(ctx, params):
            from mcp.types import CallToolResult
            name = params.name
            arguments = params.arguments or {}
            try:
                content = await _execute_tool(name, arguments, log)
            except Exception as e:
                log.warning(f"Tool {name} failed: {type(e).__name__}")
                return CallToolResult(content=[TextContent(type="text", text=str(e))], isError=True)
            return CallToolResult(content=content)

        return Server(
            "mcp-omi",
            on_list_tools=on_list_tools,
            on_call_tool=on_call_tool,
        )


async def serve(uid: str | None) -> None:
    logger = logging.getLogger(__name__)
    server = create_server(logger)
    logger.info("mcp-omi server started")

    options = server.create_initialization_options()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, options, raise_exceptions=True)


