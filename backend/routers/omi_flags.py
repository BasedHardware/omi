"""Client feature flags resolved from the Omi flag store (replaces client PostHog `/flags` reads)."""

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from utils import omi_flags
from utils.other.endpoints import get_current_user_uid

router = APIRouter()


class ClientFlag(BaseModel):
    key: str
    enabled: bool
    variant: str | None = Field(default=None, description='Multivariate value when enabled; null for boolean flags')
    payload_json: str | None = Field(default=None, description='JSON-encoded payload when enabled')


class ClientFlagsResponse(BaseModel):
    version: int | None = Field(description='Store version; null when the store is unconfigured or unreadable')
    flags: list[ClientFlag] = Field(
        description='Only keys the Omi store owns. A key not listed keeps the client\'s previous source.'
    )


@router.get('/v1/flags', response_model=ClientFlagsResponse)
def client_flags(
    request: Request,
    surface: Literal['macos', 'mobile', 'web-app', 'windows'] = Query(...),
    uid: str = Depends(get_current_user_uid),
) -> ClientFlagsResponse:
    # In-memory evaluation; the snapshot refresh is bounded by the store read timeout.
    platforms = request.headers.getlist('X-App-Platform')
    platform = platforms[0] if len(platforms) == 1 else None
    builds = request.headers.getlist('X-App-Build')
    app_build = builds[0] if len(builds) == 1 else None
    version, resolved = omi_flags.resolve_surface(uid, surface, platform, app_build=app_build)
    return ClientFlagsResponse(
        version=version,
        flags=[
            ClientFlag(key=key, enabled=r.enabled, variant=r.variant, payload_json=r.payload)
            for key, r in resolved.items()
        ],
    )


class EmergencySwitchesResponse(BaseModel):
    version: int | None = Field(description='Store version; null when the store is unconfigured or unreadable')
    switches: dict[str, bool] = Field(description='Emergency switches with one answer for everyone on the platform')


@router.get('/v1/flags/emergency', response_model=EmergencySwitchesResponse, include_in_schema=False)
def emergency_switches(platform: Literal['android', 'ios'] = Query(...)) -> EmergencySwitchesResponse:
    """For phones with analytics off. No account on purpose: the caller stays unknown, and nothing is recorded."""
    version, switches = omi_flags.emergency_switches(platform)
    return EmergencySwitchesResponse(version=version, switches=switches)
