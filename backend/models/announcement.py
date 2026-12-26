from datetime import datetime, timezone
from enum import Enum
from typing import Any, List, Mapping, Optional, TypeVar, cast

from pydantic import BaseModel, ValidationError, field_validator


def _ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _coerce_utc_datetime(value: Any, fallback: Optional[datetime] = None) -> Optional[datetime]:
    if isinstance(value, datetime):
        return _ensure_utc(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            return _ensure_utc(parsed)
        except ValueError:
            return fallback
    return fallback


class AnnouncementType(str, Enum):
    CHANGELOG = "changelog"
    FEATURE = "feature"
    ANNOUNCEMENT = "announcement"


class TriggerType(str, Enum):
    IMMEDIATE = "immediate"  # Check every app launch
    VERSION_UPGRADE = "version_upgrade"  # Check only when app version changes
    FIRMWARE_UPGRADE = "firmware_upgrade"  # Check only when firmware version changes


class Targeting(BaseModel):
    """Controls who sees the announcement"""

    app_version_min: Optional[str] = None  # Show to users >= this version
    app_version_max: Optional[str] = None  # Show to users <= this version
    firmware_version_min: Optional[str] = None
    firmware_version_max: Optional[str] = None
    device_models: Optional[List[str]] = None  # ["Omi DevKit 2", "Omi Pro"]
    platforms: Optional[List[str]] = None  # ["ios", "android"]
    trigger: TriggerType = TriggerType.VERSION_UPGRADE
    test_uids: Optional[List[str]] = None  # If set, only these users see the announcement (for testing)

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_version_min": self.app_version_min,
            "app_version_max": self.app_version_max,
            "firmware_version_min": self.firmware_version_min,
            "firmware_version_max": self.firmware_version_max,
            "device_models": self.device_models,
            "platforms": self.platforms,
            "trigger": self.trigger.value,
            "test_uids": self.test_uids,
        }


class Display(BaseModel):
    """Controls how/when the announcement is displayed"""

    priority: int = 0  # Higher = show first
    start_at: Optional[datetime] = None  # Don't show before this time
    expires_at: Optional[datetime] = None  # Don't show after this time
    dismissible: bool = True  # Can user skip?
    show_once: bool = True  # Only show once per user

    @field_validator("start_at", "expires_at", mode="after")
    @classmethod
    def _normalize_display_datetimes(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v)

    def to_dict(self) -> dict[str, Any]:
        return {
            "priority": self.priority,
            "start_at": self.start_at,
            "expires_at": self.expires_at,
            "dismissible": self.dismissible,
            "show_once": self.show_once,
        }


def _nested_dict(value: Any) -> Optional[dict[str, Any]]:
    if not isinstance(value, Mapping):
        return None
    return dict(cast(Mapping[str, Any], value))


# Main announcement model
_SubModel = TypeVar("_SubModel", bound=BaseModel)


def _optional_submodel(model_cls: type[_SubModel], sub_data: Optional[Mapping[str, Any]]) -> Optional[_SubModel]:
    # Tolerate a malformed targeting/display sub-document (a bad enum, a bad datetime) the same way a
    # bad top-level type is tolerated in from_dict: drop the sub-object rather than let one legacy
    # announcement 500 the whole list (the DB helpers loop from_dict with no per-item guard).
    if not sub_data:
        return None
    try:
        return model_cls(**sub_data)
    except ValidationError:
        return None


def _plain(fields: Mapping[str, Any], *keys: str) -> dict[str, Any]:
    return {k: fields[k] for k in keys if k in fields and not isinstance(fields[k], (Mapping, list))}


def _content_for_app(content: Mapping[str, Any]) -> dict[str, Any]:
    out = _plain(content, "title", "body", "image_url", "starts_on", "days")
    cta = _nested_dict(content.get("cta"))
    if cta is not None:
        out["cta"] = _plain(cta, "text", "action")
    lists = {
        "steps": ("title", "description", "image_url", "video_url", "highlight_text"),
        "changes": ("title", "description", "icon"),
    }
    for name, keys in lists.items():
        items = content.get(name)
        if isinstance(items, list):
            parts = [_nested_dict(item) for item in cast(List[Any], items)]
            out[name] = [_plain(part, *keys) for part in parts if part is not None]
    return out


class Announcement(BaseModel):
    id: str
    type: AnnouncementType
    created_at: datetime
    active: bool = True

    # Legacy version triggers (for backward compatibility with existing announcements)
    app_version: Optional[str] = None
    firmware_version: Optional[str] = None
    device_models: Optional[List[str]] = None

    # Legacy expiration (for backward compatibility)
    expires_at: Optional[datetime] = None

    # New flexible targeting and display options (optional)
    targeting: Optional[Targeting] = None
    display: Optional[Display] = None

    # Content - will be one of ChangelogContent, FeatureContent, or AnnouncementContent
    content: dict[str, Any]

    @field_validator("created_at", mode="after")
    @classmethod
    def _normalize_created_at(cls, v: datetime) -> datetime:
        return v if v.tzinfo is not None else v.replace(tzinfo=timezone.utc)

    @field_validator("expires_at", mode="after")
    @classmethod
    def _normalize_expires_at(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v)

    def get_effective_targeting(self) -> Targeting:
        """Get targeting config, falling back to legacy fields if not set."""
        if self.targeting:
            return self.targeting
        # Build targeting from legacy fields
        return Targeting(
            app_version_min=self.app_version,
            app_version_max=self.app_version,
            firmware_version_min=self.firmware_version,
            firmware_version_max=self.firmware_version,
            device_models=self.device_models,
            trigger=TriggerType.VERSION_UPGRADE,
        )

    def get_effective_display(self) -> Display:
        """Get display config, falling back to legacy fields if not set."""
        if self.display:
            return self.display
        # Build display from legacy fields
        return Display(
            expires_at=self.expires_at,
        )

    def for_app(self) -> "Announcement":
        """What an app receives: declared fields only. The stored record is for administrators.

        AnnouncementForApp in backend-go/internal/api/telemetry/rules is the same list.
        """
        targeting = self.targeting and Targeting(
            app_version_min=self.targeting.app_version_min,
            app_version_max=self.targeting.app_version_max,
            firmware_version_min=self.targeting.firmware_version_min,
            firmware_version_max=self.targeting.firmware_version_max,
            device_models=self.targeting.device_models,
            platforms=self.targeting.platforms,
            trigger=self.targeting.trigger,
        )
        return self.model_copy(update={"targeting": targeting, "content": _content_for_app(self.content)})

    @staticmethod
    def from_dict(data: Mapping[str, Any]) -> "Announcement":
        targeting_data = _nested_dict(data.get("targeting"))
        display_data = _nested_dict(data.get("display"))

        # Tolerate a missing or out-of-enum type so one malformed/legacy announcement document cannot
        # 500 the whole (public) announcements list. Fall back to the generic ANNOUNCEMENT type.
        raw_type = data.get("type")
        try:
            announcement_type = AnnouncementType(raw_type)
        except ValueError:
            announcement_type = AnnouncementType.ANNOUNCEMENT

        # Tolerate a legacy doc missing id or created_at the same way a missing type is tolerated above,
        # so a single malformed announcement cannot 500 the whole list. A missing created_at sorts as
        # the epoch.
        announcement_id = str(data.get("id") or "")
        created_at = _coerce_utc_datetime(
            data.get("created_at"),
            fallback=datetime.fromtimestamp(0, tz=timezone.utc),
        ) or datetime.fromtimestamp(0, tz=timezone.utc)
        expires_at = _coerce_utc_datetime(data.get("expires_at"), fallback=None)
        raw_active = data.get("active")
        active = raw_active if isinstance(raw_active, bool) else True
        content = _nested_dict(data.get("content")) or {}
        raw_devices = data.get("device_models")
        device_models = [str(d) for d in raw_devices if d is not None] if isinstance(raw_devices, list) else None
        return Announcement(
            id=announcement_id,
            type=announcement_type,
            created_at=created_at,
            active=active,
            app_version=str(data["app_version"]) if data.get("app_version") is not None else None,
            firmware_version=str(data["firmware_version"]) if data.get("firmware_version") is not None else None,
            device_models=device_models,
            expires_at=expires_at,
            targeting=_optional_submodel(Targeting, targeting_data),
            display=_optional_submodel(Display, display_data),
            content=content,
        )

    def to_dict(self) -> dict[str, Any]:
        result = {
            "id": self.id,
            "type": self.type.value,
            "created_at": self.created_at,
            "active": self.active,
            "app_version": self.app_version,
            "firmware_version": self.firmware_version,
            "device_models": self.device_models,
            "expires_at": self.expires_at,
            "content": self.content,
        }
        if self.targeting:
            result["targeting"] = self.targeting.to_dict()
        if self.display:
            result["display"] = self.display.to_dict()
        return result
