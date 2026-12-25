from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Sequence

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NotesFrameImage:
    """One approved call screenshot, ready to attach to the notes call as an image part."""

    frame_id: str
    offset_label: str
    data_url: str


def screen_frames_message(frames: Sequence[NotesFrameImage], *, episode_mode: bool = False) -> dict[str, Any]:
    """The approved call screenshots as one user message: a caption line, then image parts.

    Every frame must reach the provider as an ``image_url`` part; a gateway or
    translator that drops image parts would silently produce a blind call, so
    tests pin the parts through the request payload.
    """
    labels = ', '.join(frame.offset_label for frame in frames)
    content: list[dict[str, Any]] = [
        {
            'type': 'text',
            'text': (
                f'CALL SCREENSHOTS ({len(frames)} approved frames, in capture order at {labels} from the start '
                'of the recording). They are evidence of what was on screen, not of what was said.'
            ),
        }
    ]
    for frame in frames:
        if episode_mode:
            content.append({'type': 'text', 'text': f'Evidence screen_frame:{frame.frame_id} at {frame.offset_label}'})
        content.append({'type': 'image_url', 'image_url': {'url': frame.data_url}})
    # A role/content dict: LangChain chat models accept it as a user message, and
    # this module stays free of client imports.
    return {'role': 'user', 'content': content}
