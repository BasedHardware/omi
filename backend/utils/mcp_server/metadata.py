"""OAuth discovery metadata documents for the hosted MCP server."""

import os

from utils.mcp_scopes import MCP_SUPPORTED_SCOPES

MCP_AUTHORIZATION_SERVER_URL = os.getenv("MCP_AUTHORIZATION_SERVER_URL", "https://api.omi.me")
MCP_AUTHORIZATION_ENDPOINT = f"{MCP_AUTHORIZATION_SERVER_URL}/authorize"
MCP_TOKEN_ENDPOINT = f"{MCP_AUTHORIZATION_SERVER_URL}/token"
# Protected-resource metadata is per path (RFC 9728 §3.3: ``resource`` equals
# the described URL): challenges on ``/v1/mcp`` advertise the canonical
# document, challenges on ``/v1/mcp/sse`` the legacy one.
MCP_PROTECTED_RESOURCE_METADATA_URL = f"{MCP_AUTHORIZATION_SERVER_URL}/.well-known/oauth-protected-resource/v1/mcp"
MCP_LEGACY_PROTECTED_RESOURCE_METADATA_URL = (
    f"{MCP_AUTHORIZATION_SERVER_URL}/.well-known/oauth-protected-resource/v1/mcp/sse"
)
MCP_SCOPES_SUPPORTED = list(MCP_SUPPORTED_SCOPES)

OPENAI_APPS_CHALLENGE_TOKEN = "ZsVB_wpc4R35_tHloCZCokY6H2fBkKyBJrz-4MtXjYE"

SCOPE_PERMISSION_TEXT = {
    "memories.read": "Read your Omi memories",
    "memories.write": "Create, edit, and delete your Omi memories",
    "conversations.read": "Search and read your Omi conversations",
    "action_items.read": "Read your Omi action items",
    "action_items.write": "Create, update, and delete your Omi action items",
    "goals.read": "Read your Omi goals",
    "chat.read": "Read your Omi chat history",
    "screen_activity.read": "Read your Omi screen activity",
    "people.read": "Read people saved in your Omi account",
    "people.rename": "Correct the names of people Omi has recognized",
    "people.cleanup": "Dismiss false-positive people from your Omi account",
}


def protected_resource_metadata_url(path_kind: str) -> str:
    """The well-known document URL a challenge on ``path_kind`` must advertise."""
    if path_kind == "legacy_sse":
        return MCP_LEGACY_PROTECTED_RESOURCE_METADATA_URL
    return MCP_PROTECTED_RESOURCE_METADATA_URL
