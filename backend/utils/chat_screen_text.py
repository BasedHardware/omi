"""Drops the screen text that released Windows apps put in front of every chat message.

They prepend the text of the current screen whatever "Screen Sharing in Chat" says, and the switch never leaves
the PC, so the server cannot tell who turned it off. `screenContext.ts` builds the block with one fixed first line,
the same in every version from 1.0.0 on. The recognised lines are joined with single newlines, so the first blank
line ends the block. A Windows build that follows the switch must open it with a different line.
"""

import logging

logger = logging.getLogger(__name__)

_FIRST_LINE = (
    "[Screen context — OCR of what is on the user's screen right now, provided as background only. "
    "Use it ONLY if the user's message is about what is on their screen. If it is not, ignore this completely: "
    "do not describe, summarize, or mention the screen.]\n"
)


def drop_screen_text(text: str) -> str:
    before, *blocks = text.split(_FIRST_LINE)
    if not blocks:
        return text
    logger.info('chat_screen_text_dropped blocks=%d', len(blocks))
    return before + ''.join(block.partition('\n\n')[2] for block in blocks)


def drop_screen_text_from_messages(messages: object) -> None:
    """Cleans an OpenAI-style message list in place; earlier turns carry their own block."""
    for message in messages if isinstance(messages, list) else ():
        if not isinstance(message, dict):
            continue
        content = message.get('content')
        if isinstance(content, str):
            message['content'] = drop_screen_text(content)
            continue
        for part in content if isinstance(content, list) else ():
            if isinstance(part, dict) and isinstance(part.get('text'), str):
                part['text'] = drop_screen_text(part['text'])
