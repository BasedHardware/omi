"""
Pydantic models for the Google Calendar Omi plugin.
"""
from typing import Optional
from pydantic import BaseModel


class ChatToolResponse(BaseModel):
    """Response model for Omi chat tools."""
    result: Optional[str] = None
    error: Optional[str] = None


class Calendar(BaseModel):
    """Google Calendar."""
    id: str
    summary: str
    description: Optional[str] = None
    primary: bool = False
    background_color: Optional[str] = None
