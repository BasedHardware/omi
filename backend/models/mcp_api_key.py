from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from models.connector_access import ConnectorAccess, connector_access


class VoiceInboxStatus(BaseModel):
    """Whether this key's agent can receive pendant prompts. Never carries the webhook secret."""

    mode: Optional[Literal["webhook", "long_poll"]] = None
    ready: bool = False
    listening: bool = False
    last_seen_at: Optional[datetime] = None


class McpApiKey(BaseModel):
    id: str
    name: str
    key_prefix: str
    created_at: datetime
    last_used_at: Optional[datetime] = None
    app_id: Optional[str] = None
    scopes: Optional[list[str]] = None
    voice_inbox: Optional[VoiceInboxStatus] = None


class McpApiKeyDB(McpApiKey):
    user_id: str
    hashed_key: str


class McpApiKeyCreate(BaseModel):
    name: str
    scopes: Optional[list[str]] = None
    unclaimed_ttl_seconds: Optional[int] = None


class McpApiKeyCreated(McpApiKey):
    key: str
    connector_access: ConnectorAccess = Field(default_factory=lambda: connector_access("mcp_api_key"))
