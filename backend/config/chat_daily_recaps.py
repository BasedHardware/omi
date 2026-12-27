"""Chat daily-recap tool controls. Read at each chat turn, never at import."""

from config.refactor_modes import default_on

# Kill switch: on unless set to a false word. Off withholds get_daily_recaps_tool from the chat agent,
# restoring conversation-only retrieval for multi-day questions.
CHAT_DAILY_RECAPS_TOOL_ENV = 'CHAT_DAILY_RECAPS_TOOL_ENABLED'

# Longest local-date range one tool call reads (one Firestore document per recap day).
MAX_RECAP_RANGE_DAYS = 31


def tool_enabled() -> bool:
    return default_on(CHAT_DAILY_RECAPS_TOOL_ENV)
