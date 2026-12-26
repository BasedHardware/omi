import hmac
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any, Optional, Dict, Literal

from fastapi import APIRouter, HTTPException, Header
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from database.desktop_previews import delist_preview, publish_preview
from database.desktop_update_channels import (
    admit_qualified_beta_manifest,
    capture_beta_admission,
    promote_channel,
    register_release_manifest,
    reserve_beta_candidate,
    set_beta_admission_enabled,
)
from database.desktop_beta_breakglass import emergency_rollout_beta, rollback_beta
from utils.admin_key import has_valid_admin_key
from database.redis_db import delete_generic_cache
from database.desktop_update_cache import BetaCacheUnavailable, live_cache_key, publish_beta_pointer_release
from utils.executors import db_executor, run_blocking
from utils.beta_candidate_evidence import BetaCandidateAdmissionError
from utils.beta_breakglass_evidence import build_emergency_beta_manifest, build_signed_beta_manifest

router = APIRouter()
logger = logging.getLogger(__name__)


def _sanitize_update_error(exc: ValueError) -> str:
    """Sanitize internal ValueError strings to prevent API state leaks."""
    msg = str(exc)
    logger.warning("Sanitized internal exception: %s", msg)
    if "generation mismatch:" in msg:
        return "invalid_update_generation_state"
    if "current release mismatch" in msg:
        return "invalid_update_release_state"
    if "release_id already exists" in msg or "immutable metadata" in msg:
        return "invalid_update_immutable_conflict"
    if "invalid platform" in msg or "invalid channel" in msg:
        return "invalid_update_target"
    if "must be a" in msg or "is required" in msg or "is invalid" in msg or "must be 40" in msg or "must be ISO" in msg:
        return "invalid_update_parameter"
    if "missing" in msg or "does not exist" in msg or "unavailable" in msg or "disabled" in msg:
        return "invalid_update_precondition"
    return "invalid_update_state"


class ClearCacheResponse(BaseModel):
    """Ack for clearing the desktop releases cache."""

    success: bool = Field(description='Whether the cache was cleared.')
    message: str = Field(description='Human-readable confirmation.')


_SERVING_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class DesktopBackendServingObservation(BaseModel):
    """Live desktop-backend identity observed at pointer transition time."""

    model_config = ConfigDict(extra="forbid")

    release_sha: Optional[str] = None
    release_channel: Optional[str] = None
    chat_contract_version: Optional[str] = None
    health_url: str = Field(min_length=1)

    @field_validator("release_sha")
    @classmethod
    def _desktop_release_sha(cls, value: Optional[str]) -> Optional[str]:
        if value is None or _SERVING_SHA_RE.fullmatch(value):
            return value
        raise ValueError("release_sha must be 40 lowercase hex or null")


class ApiBackendServingObservation(BaseModel):
    """Live shared Python backend identity observed at pointer transition time."""

    model_config = ConfigDict(extra="forbid")

    release_sha: Optional[str] = None
    health_url: str = Field(min_length=1)

    @field_validator("release_sha")
    @classmethod
    def _api_release_sha(cls, value: Optional[str]) -> Optional[str]:
        if value is None or _SERVING_SHA_RE.fullmatch(value):
            return value
        raise ValueError("release_sha must be 40 lowercase hex or null")


class ServingBackendsObservation(BaseModel):
    """Provenance for the backends that were serving when a pointer moved."""

    model_config = ConfigDict(extra="forbid")

    desktop_backend: DesktopBackendServingObservation
    api_backend: ApiBackendServingObservation
    captured_at: str = Field(min_length=1)

    @field_validator("captured_at")
    @classmethod
    def _captured_at_utc(cls, value: str) -> str:
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("captured_at must be ISO-8601 UTC") from exc
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError("captured_at must be ISO-8601 UTC")
        return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class DesktopChannelPromotionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: str = Field(pattern="^(macos|windows|linux)$")
    channel: str = Field(pattern="^(beta|stable)$")
    release_id: str
    expected_generation: Optional[int] = Field(default=None, ge=0)
    expected_current_release_id: Optional[str] = None
    operation: Literal["promote", "repoint"] = "promote"
    serving_backends: Optional[ServingBackendsObservation] = None
    past_beta_generation: Optional[int] = Field(default=None, ge=1, strict=True)


class BetaCandidatePromotionRequest(BaseModel):
    """The caller can name one immutable macOS candidate and nothing else."""

    model_config = ConfigDict(extra="forbid")

    tag: str = Field(pattern=r"^v[0-9]+\.[0-9]+\.[0-9]+\+[1-9][0-9]*-macos$")


class BetaAdmissionControlRequest(BaseModel):
    """The operator can pause/resume only the one server-owned Beta fence."""

    model_config = ConfigDict(extra="forbid")

    promotion_enabled: StrictBool


class BetaBreakglassRequest(BaseModel):
    """Bound incident evidence and CAS inputs for one macOS Beta emergency."""

    model_config = ConfigDict(extra="forbid")

    operation: Literal["rollback", "rollout"]
    current_release_id: str = Field(pattern=r"^v[0-9]+\.[0-9]+(?:\.[0-9]+)?\+[1-9][0-9]*-macos$")
    target_release_id: str = Field(pattern=r"^v[0-9]+\.[0-9]+(?:\.[0-9]+)?\+[1-9][0-9]*-macos$")
    expected_generation: int = Field(ge=0)
    actor: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=1000)
    incident_url: str = Field(
        pattern=r"^https://github\.com/BasedHardware/omi/(?:issues|discussions)/[1-9][0-9]*(?:[/?#].*)?$"
    )
    request_id: str = Field(
        pattern=r"^https://github\.com/BasedHardware/omi/actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*$"
    )
    normal_path_unavailable: Optional[str] = Field(default=None, min_length=1, max_length=1000)


class DesktopPreviewPublishRequest(BaseModel):
    """Immutable metadata for a signed desktop preview artifact."""

    slug: str
    source_sha: str
    dmg_url: str
    dmg_sha256: str
    app_name: str
    bundle_id: str
    url_scheme: str
    built_at: str
    signer: str
    notarization: str
    notes: Optional[str] = None
    backend_url: Optional[str] = None
    expected_generation: Optional[int] = Field(default=None, ge=0)


class DesktopPreviewDelistRequest(BaseModel):
    """Compare-and-delete request for a mutable preview landing-page pointer."""

    expected_generation: int = Field(ge=0)


VALID_CHANNELS = {"beta", "stable"}


def _verify_admin_key(secret_key: str | None) -> None:
    if not has_valid_admin_key(secret_key):
        raise HTTPException(status_code=403, detail='You are not authorized to perform this action')


def _has_preview_publish_authorization(secret_key: str) -> bool:
    """Require a preview-only secret and fail closed when it is not configured."""
    preview_key = os.getenv("DESKTOP_PREVIEW_PUBLISH_KEY")
    return bool(preview_key) and hmac.compare_digest(secret_key.encode(), preview_key.encode())


def _has_beta_promotion_authorization(authorization: str | None) -> bool:
    """Keep the shared capability fail-closed and limited to this one route."""
    configured = os.getenv("BETA_PROMOTION_TOKEN")
    if not configured or not authorization or not authorization.startswith("Bearer "):
        return False
    return hmac.compare_digest(authorization.removeprefix("Bearer ").encode(), configured.encode())


@router.post("/v2/desktop/previews/publish", status_code=201)
async def publish_desktop_preview(request: DesktopPreviewPublishRequest, secret_key: str = Header(...)):
    """Register a preview artifact without touching normal desktop release state."""
    if not _has_preview_publish_authorization(secret_key):
        raise HTTPException(status_code=403, detail="You are not authorized to publish desktop previews")
    try:
        result = await run_blocking(
            db_executor,
            publish_preview,
            request.model_dump(exclude={"expected_generation"}),
            expected_generation=request.expected_generation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    return {"success": True, **result}


@router.delete("/v2/desktop/previews/{slug}")
async def delist_desktop_preview(
    slug: str,
    request: DesktopPreviewDelistRequest,
    secret_key: str = Header(...),
):
    """Remove only a slug's mutable landing-page pointer, retaining immutable artifacts."""
    if not _has_preview_publish_authorization(secret_key):
        raise HTTPException(status_code=403, detail="You are not authorized to delist desktop previews")
    try:
        result = await run_blocking(
            db_executor,
            delist_preview,
            slug,
            expected_generation=request.expected_generation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    return {"success": True, **result}


@router.post("/v2/desktop/clear-cache", response_model=ClearCacheResponse)
def clear_desktop_cache(secret_key: str = Header(...)):
    """
    Clear the GitHub releases cache for desktop updates.
    This forces the next appcast.xml request to fetch fresh data from GitHub.
    Last-known-good entries are deliberately preserved for incident recovery.
    """
    _verify_admin_key(secret_key)
    delete_generic_cache("github_releases_desktop")
    for platform in ("macos", "windows", "linux"):
        for channel in VALID_CHANNELS:
            delete_generic_cache(live_cache_key(platform, channel))
    return {"success": True, "message": "Desktop releases cache cleared successfully"}


@router.post("/v2/desktop/releases", status_code=201)
async def register_desktop_release(request: Dict[str, Any], secret_key: str = Header(...)):
    """Register an immutable release manifest without making it user-visible."""
    _verify_admin_key(secret_key)
    try:
        manifest = await run_blocking(db_executor, register_release_manifest, request)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    return {"success": True, "manifest": manifest}


@router.post("/v2/desktop/beta/promote-candidate")
async def promote_beta_candidate(
    request: BetaCandidatePromotionRequest,
    authorization: str | None = Header(default=None),
):
    """Authenticate, independently admit, then atomically advance macOS Beta only."""
    if not _has_beta_promotion_authorization(authorization):
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        control = await run_blocking(db_executor, capture_beta_admission, request.tag)
        manifest = await build_signed_beta_manifest(request.tag)
        receipt = await run_blocking(
            db_executor,
            admit_qualified_beta_manifest,
            manifest,
            control_generation=control["control_generation"],
        )
    except BetaCandidateAdmissionError:
        logger.info("beta_candidate_promotion tag=%s result=rejected", request.tag)
        raise HTTPException(status_code=422, detail="Beta candidate rejected") from None
    except ValueError:
        logger.info("beta_candidate_promotion tag=%s result=conflict", request.tag)
        raise HTTPException(status_code=409, detail="Beta candidate promotion conflict") from None
    # A prior successful commit can lose its cache deletion. Every committed
    # receipt, including an idempotent retry, repairs the Beta pointer and the
    # raw GitHub release projection used to resolve Omi.Beta.zip.
    await run_blocking(db_executor, delete_generic_cache, "github_releases_desktop")
    await run_blocking(db_executor, delete_generic_cache, live_cache_key("macos", "beta"))
    logger.info(
        "beta_candidate_promotion tag=%s result=%s", request.tag, "idempotent" if receipt["idempotent"] else "promoted"
    )
    return {
        "tag": receipt["manifest"]["release_id"],
        "release_id": receipt["manifest"]["release_id"],
        "generation": receipt["pointer"]["generation"],
        "idempotent": receipt["idempotent"],
    }


@router.post("/v2/desktop/beta/breakglass")
async def mutate_broken_beta(
    request: BetaBreakglassRequest,
    secret_key: str = Header(...),
):
    """Rollback or emergency-roll-forward only the hard-coded macOS Beta pointer."""
    # After an ambiguous rollback failure, retry the identical request (including
    # request_id). An uncommitted fence expires after five minutes. A committed
    # rollback is replayed from its audit and republishes the target.
    _verify_admin_key(secret_key)
    try:
        if request.operation == "rollback":
            receipt = await run_blocking(db_executor, rollback_beta, request.model_dump())
        else:
            if not request.normal_path_unavailable:
                raise HTTPException(
                    status_code=422, detail="Why normal Beta promotion cannot recover in time is required"
                )
            manifest = await build_emergency_beta_manifest(request.target_release_id)
            receipt = await run_blocking(db_executor, emergency_rollout_beta, request.model_dump(), manifest)
    except BetaCacheUnavailable:
        raise HTTPException(status_code=503, detail="Beta cache unavailable. Retry the same request.") from None
    except BetaCandidateAdmissionError:
        logger.info("beta_breakglass operation=rollout result=evidence_rejected")
        raise HTTPException(status_code=422, detail="Emergency Beta candidate rejected") from None
    except ValueError as exc:
        logger.info("beta_breakglass operation=%s result=conflict", request.operation)
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from None
    if request.operation == "rollback":
        release = {"pointer": receipt["pointer"], "manifest": receipt["manifest"]}
        if await run_blocking(db_executor, publish_beta_pointer_release, release) is None:
            raise HTTPException(
                status_code=503, detail="Beta pointer committed. Retry the same request to refresh the feed."
            )
    else:
        await run_blocking(db_executor, delete_generic_cache, live_cache_key("macos", "beta"))
    logger.warning(
        "beta_breakglass operation=%s request_id=%s actor=%s", request.operation, request.request_id, request.actor
    )
    return {
        "operation": request.operation,
        "release_id": receipt["pointer"]["release_id"],
        "generation": receipt["pointer"]["generation"],
    }


@router.post("/v2/desktop/beta/candidates/reserve")
async def reserve_beta_candidate_endpoint(
    request: BetaCandidatePromotionRequest,
    authorization: str | None = Header(default=None),
):
    """Fence an immutable candidate before GitHub makes it canonical."""
    if not _has_beta_promotion_authorization(authorization):
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        control = await run_blocking(db_executor, reserve_beta_candidate, request.tag)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    logger.info("beta_candidate_reservation tag=%s generation=%s", request.tag, control["control_generation"])
    return {"tag": control["latest_reserved_tag"], "generation": control["control_generation"]}


@router.put("/v2/desktop/beta/admission")
async def set_beta_admission(
    request: BetaAdmissionControlRequest,
    secret_key: str | None = Header(default=None),
):
    """Allow only ADMIN_KEY operators to pause or resume the Beta fence."""
    _verify_admin_key(secret_key)
    try:
        control = await run_blocking(db_executor, set_beta_admission_enabled, request.promotion_enabled)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    # The established admin-key surface has no principal header. Record only its
    # bounded actor class, never the supplied credential.
    logger.info(
        "beta_admission_control actor=admin_key promotion_enabled=%s generation=%s",
        control["promotion_enabled"],
        control["control_generation"],
    )
    return {"promotion_enabled": control["promotion_enabled"], "generation": control["control_generation"]}


@router.post("/v2/desktop/channels/promote")
async def promote_desktop_channel(request: DesktopChannelPromotionRequest, secret_key: str = Header(...)):
    """Atomically advance or repoint one explicit qualified channel pointer."""
    _verify_admin_key(secret_key)
    if request.channel != "stable":
        # This generic ADMIN_KEY route is deliberately unable to reach Beta's
        # database transaction or cache. Beta has one admission-only path.
        raise HTTPException(status_code=409, detail="generic channel promotion is stable-only")
    try:
        pointer = await run_blocking(
            db_executor,
            promote_channel,
            request.platform,
            request.channel,
            request.release_id,
            expected_generation=request.expected_generation,
            expected_current_release_id=request.expected_current_release_id,
            operation=request.operation,
            serving_backends=(
                None if request.serving_backends is None else request.serving_backends.model_dump(mode="json")
            ),
            past_beta_generation=request.past_beta_generation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=_sanitize_update_error(exc)) from exc
    await run_blocking(db_executor, lambda: delete_generic_cache(live_cache_key(request.platform, request.channel)))
    return {"success": True, "pointer": pointer}
