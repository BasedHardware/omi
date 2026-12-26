from datetime import datetime, timezone
from typing import Any

from database.redis_db import publish_beta_pointer_cache

LIVE_TTL_SECONDS = 300
LKG_TTL_SECONDS = 30 * 24 * 60 * 60


def live_cache_key(platform: str, channel: str) -> str:
    return f"desktop_update_pointer:{platform}:{channel}"


def lkg_cache_key(platform: str, channel: str) -> str:
    return f"{live_cache_key(platform, channel)}:lkg"


def publish_beta_pointer_release(release: dict[str, Any]) -> dict[str, Any] | None:
    return publish_beta_pointer_cache(
        live_cache_key("macos", "beta"),
        lkg_cache_key("macos", "beta"),
        {**release, "cached_at": datetime.now(timezone.utc).isoformat()},
        live_ttl=LIVE_TTL_SECONDS,
        # A dead writer must not fence an unchanged Firestore pointer for 30 days.
        # Replace both old values, then expire both markers together.
        lkg_ttl=LIVE_TTL_SECONDS if release.get("pending") else LKG_TTL_SECONDS,
    )


class BetaCacheUnavailable(Exception):
    pass


def fence_beta_pointer(generation: int) -> None:
    # Retrying renews a pending marker without replacing an already committed
    # release at the same generation. The marker itself has no servable manifest.
    marker = {"pointer": {"generation": generation}, "pending": True}
    if publish_beta_pointer_release(marker) is None:
        raise BetaCacheUnavailable
