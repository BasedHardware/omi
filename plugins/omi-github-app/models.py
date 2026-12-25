"""
Pydantic models for the GitHub Omi plugin.
"""
from typing import Optional
from pydantic import BaseModel


class ChatToolResponse(BaseModel):
    """Response model for Omi chat tools."""
    result: Optional[str] = None
    error: Optional[str] = None


class GitHubRepo(BaseModel):
    """GitHub repository information."""
    name: str
    full_name: str
    owner: str
    private: bool
    description: Optional[str] = None
    url: str
