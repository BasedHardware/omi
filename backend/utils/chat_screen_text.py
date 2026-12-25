"""Drops the screen text that released Windows apps put in front of every chat message.

Windows up to 1.0.38 prepends the text of the current screen whatever "Screen Sharing in Chat" says, and the
switch never leaves the PC, so the server cannot tell who turned it off. `screenContext.ts` builds the block with
one fixed first line. The recognised lines are joined with single newlines, so the first blank line ends it.
A Windows build that follows the switch must open the block with a different line.
"""

import logging
import re

logger = logging.getLogger(__name__)

_FIRST_LINE = "[Screen context — OCR of what is on the user's screen right now, "
_BLOCK = re.compile(re.escape(_FIRST_LINE) + r'[^\n]*\n.*?(?:\n\n|\Z)', re.DOTALL)


def drop_screen_text(text: str) -> str:
    if _FIRST_LINE not in text:
        return text
    kept, blocks = _BLOCK.subn('', text)
    logger.info('chat_screen_text_dropped blocks=%d', blocks)
    return kept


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
