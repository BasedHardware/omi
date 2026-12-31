"""Chat sessions (v2) — response wire shapes.

Source of truth for the response schema of ``routers.chat_sessions``. The dict
shapes mirror what ``database.chat`` returns:

* ``save_message`` returns a small ack-shaped dict (``id`` / ``created_at`` as
  an ISO string / ``session_id`` / ``created``), not a full ``Message``.

Collection: users/{uid}/chat_sessions and users/{uid}/messages.
"""

from typing import Optional

from pydantic import BaseModel, Field


class SaveMessageResponse(BaseModel):
    """Ack for ``POST /v2/desktop/messages``.

    ``created_at`` is an ISO-8601 string (the persistence layer calls
    ``datetime.isoformat()``), not a ``datetime``. ``created`` is False for
    idempotent retries of an existing ``client_message_id``.
    """

    id: str = Field(description='Message identifier (client_message_id or generated UUID).')
    created_at: str = Field(description='ISO-8601 creation timestamp of the message.')
    session_id: Optional[str] = Field(default=None, description='Chat session the message belongs to.')
    created: bool = Field(description='True if a new message was created; False for an idempotent retry.')
    updated: bool = Field(default=False, description='True when a newer canonical journal revision replaced payload.')
    journal_revision: Optional[int] = Field(default=None, description='Highest canonical journal revision stored.')


class InitialMessageResponse(BaseModel):
    """Response for ``POST /v2/chat/initial-message``."""

    message: str = Field(description='Generated greeting message text.')
    message_id: str = Field(description='Identifier of the generated message.')


class GenerateTitleResponse(BaseModel):
    """Response for ``POST /v2/chat/generate-title``."""

    title: str = Field(description='Generated session title.')
