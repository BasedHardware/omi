"""
Pydantic models for the Notion Omi plugin.
"""
from typing import Optional
from pydantic import BaseModel


class ChatToolResponse(BaseModel):
    """Response model for Omi chat tools."""
    result: Optional[str] = None
    error: Optional[str] = None
