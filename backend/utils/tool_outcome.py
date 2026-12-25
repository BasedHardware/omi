"""What a chat tool did, for the progress line the person sees.

A tool's text is written for the model and may be reworded at any time. The tool names its outcome here instead,
so nothing has to guess it from how a sentence begins. A tool that names none did not finish what it was asked.
"""

from contextvars import ContextVar
from typing import List, Optional

_outcomes: ContextVar[Optional[List[str]]] = ContextVar('chat_tool_outcome', default=None)


def watch_outcome() -> List[str]:
    """Start collecting for one tool call. The list is shared with the tool, whichever context it runs in."""
    outcomes: List[str] = []
    _outcomes.set(outcomes)
    return outcomes


def report_outcome(outcome: str) -> None:
    outcomes = _outcomes.get()
    if outcomes is not None:
        outcomes.append(outcome)
