"""Drops the screen text that released Windows apps put in front of every chat message.

They prepend the text of the current screen whatever "Screen Sharing in Chat" says, and the switch never leaves
the PC, so the server cannot tell who turned it off. `screenContext.ts` builds the block with one fixed first line,
the same in every version from 1.0.0 on. A Windows build that follows the switch must open it with a different line.

The message is [screen, local context, the person's words] joined with blank lines, and the recognised lines are joined
with single newlines, so the first blank line ends the block. Never look further for its end: a person's words can
hold anything, also a pasted local context, and some screen text left over is better than a lost word.
"""

import logging
from functools import wraps
from typing import Any, Callable, Dict, TypeVar, cast

F = TypeVar('F', bound=Callable[..., Any])

logger = logging.getLogger(__name__)

_FIRST_LINE = (
    "[Screen context — OCR of what is on the user's screen right now, provided as background only. "
    "Use it ONLY if the user's message is about what is on their screen. If it is not, ignore this completely: "
    "do not describe, summarize, or mention the screen.]\n"
)


def drop_screen_text(text: str) -> str:
    """Every released app puts the block first and a blank line after it; anything else is the person's own text."""
    _, blank_line, rest = text.partition('\n\n')
    if not text.startswith(_FIRST_LINE) or not blank_line:
        return text
    logger.info('chat_screen_text_dropped blocks=1')
    return rest


def drop_every_screen_block(text: str) -> str:
    """Only for a model's copy that an app wrapped or trimmed: a block without a blank line goes to its end."""
    before, *blocks = text.split(_FIRST_LINE)
    if not blocks:
        return text
    logger.info('chat_screen_text_dropped blocks=%d', len(blocks))
    return before + ''.join(block.partition('\n\n')[2] for block in blocks)


def without_screen_text(message: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of a stored chat message for reading. Never write it back: the stored text stays whole."""
    text = message.get('text')
    return {**message, 'text': drop_screen_text(text)} if isinstance(text, str) else message


def cut_screen_text_on_read(read: F) -> F:
    """For readers of stored messages. A row that was only a block stays, with empty text, so pages keep their size."""

    @wraps(read)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        rows = read(*args, **kwargs)
        return rows if kwargs.get('keep_screen_text') else [without_screen_text(row) for row in rows]

    return cast(F, wrapper)


def drop_screen_text_from_messages(messages: object) -> None:
    """Cleans an OpenAI-style message list in place; earlier turns carry their own block, also inside a wrapper."""
    for message in messages if isinstance(messages, list) else ():
        if not isinstance(message, dict):
            continue
        content = message.get('content')
        if isinstance(content, str):
            message['content'] = drop_every_screen_block(content)
            continue
        for part in content if isinstance(content, list) else ():
            if isinstance(part, dict) and isinstance(part.get('text'), str):
                part['text'] = drop_every_screen_block(part['text'])
