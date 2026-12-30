"""Bounded agent labels for MCP telemetry and registered agent OAuth clients.

Pure module (no imports beyond the standard library) so the database, auth and
analytics layers share one mapping. Every function returns a value from
``MCP_AGENTS``; raw key names, client IDs and free text never leave here.

Two sources name an agent:

- **API keys** made by the mobile Connect an Agent screen are named
  ``"<Agent> (Omi app)"``. A known agent maps to its label; any other name with
  that suffix is a person's own agent and maps to ``custom``. Keys named
  anywhere else (Settings, web, desktop) map to ``manual_key``.
- **OAuth clients** map by registered client ID, or by the host and path of a
  Client ID Metadata Document URL.

The mobile app keeps the same known-agent list in
``app/lib/services/agent_connect/agent_connections.dart``; a name the app
offers must map to the same label here.
"""

from typing import Optional
from urllib.parse import urlsplit

APP_KEY_SUFFIX = " (Omi app)"

# Muse (Meta's personal agent) asks the person to type a client ID; it has no
# metadata document and does not register itself.
MUSE_CLIENT_ID = "meta-muse"
MUSE_REDIRECT_URIS = ("https://agent.meta.ai/api/hatch/oauth/callback",)

_CHATGPT_CLIENT_IDS = frozenset({"omi-chatgpt-prod", "omi-chatgpt-dev"})
_CLAUDE_CLIENT_IDS = frozenset({"omi-claude-prod", "omi-claude-dev"})

# Agent names the app offers as rows, plus agents people commonly add by name.
# Keys are lowercase names; values are the telemetry label.
_KEY_NAME_AGENTS = {
    "grok bot": "grok_bot",
    "muse": "muse",
    "instinct": "instinct",
    "hermes": "hermes",
    "openclaw": "openclaw",
    "claude code": "claude_code",
    "codex": "codex",
    "cursor": "cursor",
    "chatgpt": "chatgpt",
    "claude": "claude",
    "gemini": "gemini",
    "perplexity": "perplexity",
    "comet": "perplexity",
    "manus": "manus",
    "copilot": "copilot",
    "windsurf": "windsurf",
    "opencode": "opencode",
    "goose": "goose",
    "cline": "cline",
}

# CIMD clients identified by exact metadata URL.
_METADATA_URL_AGENTS = {
    "https://claude.ai/oauth/claude-code-client-metadata": "claude_code",
    "https://chatgpt.com/oauth/codex/client.json": "codex",
    "https://chatgpt.com/oauth/client.json": "chatgpt",
}
_CLAUDE_HOSTS = ("claude.ai", "claude.com", "anthropic.com")

MCP_AGENTS = frozenset(
    set(_KEY_NAME_AGENTS.values())
    | set(_METADATA_URL_AGENTS.values())
    | {"custom", "manual_key", "other_oauth", "unknown"}
)

# Hosted agents that can neither hold a long-poll open nor take an inbound webhook, so a pendant
# prompt would wait in their voice inbox unread. The app hides Lead Agent for the same agents
# (``ComputerAgent.supportsLeadAgent``).
VOICE_INBOX_UNSUPPORTED_AGENTS = frozenset({"instinct"})

# Hosted agents that take pendant prompts without an MCP API key: ChatGPT through MCP Events, Claude
# through a routine. The Lead Agent pointer holds ``agent:<label>`` for them, so it survives a reconnect.
BUTTON_AGENT_NAMES = {"chatgpt": "ChatGPT", "claude": "Claude"}
_BUTTON_AGENT_PREFIX = "agent:"


def button_agent_id(agent: str) -> str:
    """Lead Agent id of a hosted agent. An API key id never contains a colon."""
    return f"{_BUTTON_AGENT_PREFIX}{agent}"


def button_agent_for_id(lead_agent_id: object) -> Optional[str]:
    """The hosted agent a Lead Agent id names, or None for an API key id."""
    if not isinstance(lead_agent_id, str) or not lead_agent_id.startswith(_BUTTON_AGENT_PREFIX):
        return None
    agent = lead_agent_id[len(_BUTTON_AGENT_PREFIX) :]
    return agent if agent in BUTTON_AGENT_NAMES else None


def agent_for_key_name(name: object) -> str:
    """Label for an MCP API key from its name."""
    if not isinstance(name, str) or not name.strip():
        return "manual_key"
    text = name.strip()
    if not text.endswith(APP_KEY_SUFFIX):
        return "manual_key"
    base = text[: -len(APP_KEY_SUFFIX)].strip().lower()
    return _KEY_NAME_AGENTS.get(base, "custom")


def is_same_app_agent(name: object, other: object) -> bool:
    """Whether two keys were made in the app for one agent. A key made anywhere else never joins another key's agent.

    The app groups an agent's keys the same way (``KeyAgent`` in ``agent_connections.dart``).
    """
    bases = [
        text.strip()[: -len(APP_KEY_SUFFIX)].strip().lower()
        for text in (name, other)
        if isinstance(text, str) and text.strip().endswith(APP_KEY_SUFFIX)
    ]
    return len(bases) == 2 and bool(bases[0]) and bases[0] == bases[1]


def key_supports_voice_inbox(name: object) -> bool:
    """Whether the agent holding a key with this name can receive pendant prompts."""
    return agent_for_key_name(name) not in VOICE_INBOX_UNSUPPORTED_AGENTS


def agent_for_oauth_client(client_id: Optional[str]) -> str:
    """Label for an OAuth client ID (registered ID or metadata document URL)."""
    if not isinstance(client_id, str) or not client_id:
        return "unknown"
    if client_id in _CHATGPT_CLIENT_IDS:
        return "chatgpt"
    if client_id in _CLAUDE_CLIENT_IDS:
        return "claude"
    if client_id == MUSE_CLIENT_ID:
        return "muse"
    if client_id in _METADATA_URL_AGENTS:
        return _METADATA_URL_AGENTS[client_id]
    if "/" in client_id:
        host = (urlsplit(client_id).hostname or "").lower()
        if any(host == known or host.endswith("." + known) for known in _CLAUDE_HOSTS):
            return "claude"
    return "other_oauth"


def bounded_agent(value: object) -> str:
    """Clamp an arbitrary value to the agent enum."""
    return value if isinstance(value, str) and value in MCP_AGENTS else "unknown"
