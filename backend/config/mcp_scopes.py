"""Hosted MCP OAuth scope list shared by the authorization server and helpers.

Pure module (no imports) so both ``database`` and ``utils`` layers can consume
the same literal without a database -> utils dependency.
"""

# Granted automatically to every MCP API key, including legacy keys repaired on
# their next authentication. Corrections belong here: renaming a misrecognised
# person is safe and reversible in place.
MCP_DEFAULT_API_KEY_SCOPES = [
    "memories.read",
    "memories.write",
    "conversations.read",
    "action_items.read",
    "action_items.write",
    "goals.read",
    "chat.read",
    "screen_activity.read",
    "people.read",
    "people.rename",
]

# Never granted implicitly -- not to legacy keys, not to newly created keys, not
# by default. Dismissal is reversible in storage but removes a record from normal
# product reads, so it requires an explicit request at key/consent time.
MCP_OPT_IN_SCOPES = ["people.cleanup"]

# Everything a caller may legitimately ask for.
MCP_SUPPORTED_SCOPES = MCP_DEFAULT_API_KEY_SCOPES + MCP_OPT_IN_SCOPES

# Connector product contract. OAuth required scopes are implied only by the
# authorization server's existing first-party ChatGPT policy. API-key defaults
# describe client minting, not the legacy key-repair/full-access policy above.
#
# Every default ``*.read`` scope, derived rather than listed, so a read scope
# added to MCP_DEFAULT_API_KEY_SCOPES joins read-only keys and connectors
# without a second edit (David, 2026-12-14). Opt-in scopes are never read
# defaults: they are outside MCP_DEFAULT_API_KEY_SCOPES by construction.
_CONNECTOR_READ_SCOPES = tuple(scope for scope in MCP_DEFAULT_API_KEY_SCOPES if scope.endswith(".read"))

CONNECTOR_ACCESS_REGISTRY = {
    "chatgpt": {
        "client_ids": ("omi-chatgpt-prod", "omi-chatgpt-dev"),
        "required_scopes": _CONNECTOR_READ_SCOPES,
        "default_scopes": _CONNECTOR_READ_SCOPES,
    },
    "mcp_api_key": {
        "client_ids": (),
        "required_scopes": (),
        "default_scopes": _CONNECTOR_READ_SCOPES,
    },
    "claude": {
        "client_ids": ("omi-claude-prod", "omi-claude-dev"),
        "required_scopes": (),
        "default_scopes": (),
    },
    # Pre-registered public client for Muse (config.mcp_agents.MUSE_CLIENT_ID);
    # default_scopes is also the client's allowed set.
    "muse": {
        "client_ids": ("meta-muse",),
        "required_scopes": (),
        "default_scopes": _CONNECTOR_READ_SCOPES,
    },
}

# Read-only scope set requested by Connect an Agent / Settings key minting.
MCP_READ_ONLY_API_KEY_SCOPES = list(CONNECTOR_ACCESS_REGISTRY["mcp_api_key"]["default_scopes"])

# Backward-compatible export. "Full access" historically meant the automatically
# granted key capabilities, so it stays aliased to the default grant -- risky new
# scopes are deliberately outside it.
MCP_FULL_ACCESS_SCOPES = list(MCP_DEFAULT_API_KEY_SCOPES)
