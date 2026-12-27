"""Whether what a person says may go to their own agent. Read at each request, never at import."""

from config.refactor_modes import default_on

# Kill switch: on unless set to a false word. Off, Omi answers every press of the pendant itself.
BUTTON_TO_AGENT_ENV = 'BUTTON_TO_AGENT_ENABLED'
# Kill switch: on unless set to a false word. Off withholds send_to_agent from the chat agent.
AGENT_HANDOFF_TOOL_ENV = 'CHAT_AGENT_HANDOFF_TOOL_ENABLED'


def button_to_agent_enabled() -> bool:
    return default_on(BUTTON_TO_AGENT_ENV)


def tool_enabled() -> bool:
    return default_on(AGENT_HANDOFF_TOOL_ENV)
