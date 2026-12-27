"""Whether Omi may pass a chat request to the person's own agent. Read at each chat turn, never at import."""

from config.refactor_modes import default_on

# Kill switch: on unless set to a false word. Off withholds send_to_agent from the chat agent.
AGENT_HANDOFF_TOOL_ENV = 'CHAT_AGENT_HANDOFF_TOOL_ENABLED'


def tool_enabled() -> bool:
    return default_on(AGENT_HANDOFF_TOOL_ENV)
