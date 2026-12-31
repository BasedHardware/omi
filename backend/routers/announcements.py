"""Request models and router imported by the telemetry parity vector generators."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from models.announcement import AnnouncementType, Display, Targeting

router = APIRouter()


class DismissAnnouncementRequest(BaseModel):
    """Request body for dismissing an announcement."""

    cta_clicked: bool = False


class CreateAnnouncementRequest(BaseModel):
    """Request body for creating an announcement."""

    id: str
    type: AnnouncementType
    active: bool = True
    # Legacy fields (for backward compatibility)
    app_version: Optional[str] = None
    firmware_version: Optional[str] = None
    device_models: Optional[List[str]] = None
    expires_at: Optional[datetime] = None
    # New flexible targeting and display options
    targeting: Optional[Targeting] = None
    display: Optional[Display] = None
    content: Dict[str, Any]


class UpdateAnnouncementRequest(BaseModel):
    """Request body for updating an announcement."""

    active: Optional[bool] = None
    # Legacy fields
    app_version: Optional[str] = None
    firmware_version: Optional[str] = None
    device_models: Optional[List[str]] = None
    expires_at: Optional[datetime] = None
    # New fields
    targeting: Optional[Targeting] = None
    display: Optional[Display] = None
    content: Optional[Dict[str, Any]] = None
