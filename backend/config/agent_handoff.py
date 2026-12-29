"""Whether what a person says may go to their own agent. Read at each request, never at import."""

from config.refactor_modes import default_on

# Kill switch: on unless set to a false word. Off, Omi answers every press of the pendant itself.
BUTTON_TO_AGENT_ENV = 'BUTTON_TO_AGENT_ENABLED'
# Kill switch: on unless set to a false word. Off withholds send_to_agent from the chat agent.
AGENT_HANDOFF_TOOL_ENV = 'CHAT_AGENT_HANDOFF_TOOL_ENABLED'
# Who has the tool, and Omi's line about a press: a rule in the Omi flag store. Without a rule, or while the store cannot be read, nobody.
AGENT_HANDOFF_FLAG_KEY = 'chat-agent-handoff'

# A client sends this with a chat request when it can show "Send this to ChatGPT?" with its two buttons.
CAN_ASK_HEADER = 'X-Omi-Agent-Question'
# ``delivery_error`` of a request the person did not want passed on.
DECLINED = 'declined'
# ``delivery_error`` of a request that ChatGPT or Claude may have, although no answer came back. It is never sent a
# second time, also not to another agent.
UNCONFIRMED = 'unconfirmed'
# ``delivery_error`` of a request without an answer whose words went along with a later one, after a tap on its card.
INCLUDED = 'included'


def button_to_agent_enabled() -> bool:
    return default_on(BUTTON_TO_AGENT_ENV)


def tool_enabled(uid: str) -> bool:
    """May read the flag store: call it off the event loop."""
    if not default_on(AGENT_HANDOFF_TOOL_ENV):
        return False
    from utils import omi_flags

    rule = omi_flags.resolve(AGENT_HANDOFF_FLAG_KEY, uid)
    return rule is not None and rule.enabled
