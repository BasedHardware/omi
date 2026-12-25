"""Drops the screen text that released Windows apps put in front of every chat message.

They prepend the text of the current screen whatever "Screen Sharing in Chat" says, and the switch never leaves
the PC, so the server cannot tell who turned it off. `screenContext.ts` builds the block with one fixed first line,
the same in every version from 1.0.0 on. A Windows build that follows the switch must open it with a different line.

The message is [screen, local context, the person's words] joined with blank lines, and nothing marks the end of the
screen text, which can hold a blank line too. Never cut the person's words: when in doubt, some screen text stays.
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

# `formatContextBlock` in localAgentProtocol.ts. The heading can also be on the screen or in the person's words, so
# only the exact guard paragraph proves that a local context follows the screen.
_LOCAL_CONTEXT = '\n\nLocal context:\n'
_GUARD = (
    '\n\nThe Local context above is background reference about this machine, provided only to keep you accurate. '
    'Use it solely when it is relevant to the question. Do NOT recite or list these facts '
    '(especially programming languages or file counts) unless the user actually asks about them, '
    'and do NOT infer relationships between them — e.g. that all projects live in one folder/workspace. '
    'Answer the question naturally, and never introduce technologies, frameworks, or projects that are not listed above.'
    '\n\n'
)
_MAX_SCREEN = 4001  # screenContext.ts clips the screen text to 4000 characters and an ellipsis


def _after_screen(block: str) -> str:
    """The first guard is the app's own, also if the person pasted one; the last heading before it opens its block."""
    guard = f'{block}\n\n'.find(_GUARD)
    heading = block.rfind(_LOCAL_CONTEXT, 0, guard) if guard >= 0 else -1
    return block[heading + 2 :] if 0 <= heading <= _MAX_SCREEN else block.partition('\n\n')[2]


def drop_screen_text(text: str) -> str:
    before, *blocks = text.split(_FIRST_LINE)
    if not blocks:
        return text
    logger.info('chat_screen_text_dropped blocks=%d', len(blocks))
    return before + ''.join(_after_screen(block) for block in blocks)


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
