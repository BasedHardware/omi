"""
Pydantic models for the Hive Omi plugin.
"""

from datetime import datetime
from typing import List, Optional, Any, Dict
from pydantic import BaseModel

from omi_plugin_sdk.models import Conversation, EndpointResponse, Structured, TranscriptSegment

# ============================================
# Hive Entity Models
# ============================================


class HiveProject(BaseModel):
    """Hive project information."""

    id: str
    name: str
    description: Optional[str] = None
    status: Optional[str] = None
    workspace_id: Optional[str] = None
    workspace_name: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class HiveTask(BaseModel):
    """Hive task (action card) information."""

    id: str
    name: str
    description: Optional[str] = None
    status: Optional[str] = None
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    assignees: List[str] = []
    due_date: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class HiveAction(BaseModel):
    """Hive action item (sub-task/checklist item)."""

    id: str
    name: str
    completed: bool = False
    task_id: Optional[str] = None
    task_name: Optional[str] = None
    assignee: Optional[str] = None
    due_date: Optional[datetime] = None


# ============================================
# Omi Chat Tool Models
# ============================================


class ChatToolResponse(BaseModel):
    """Response model for Omi chat tools."""

    result: Optional[str] = None
    error: Optional[str] = None
