"""
Server-driven config for toggling subscription-surface visibility per
platform and app version.

Stored in Firestore so the flag can be flipped without a redeploy:

  Collection: app_review_config
  Document ID: ios | android | macos
  Fields:
    hidden_versions: list[str]   # e.g. ["1.0.531", "1.0.531+607"]
    reviewer_uids:   list[str]   # specific UIDs to always hide for

A version in `hidden_versions` matches the app version using the same
semantic-vs-build comparison the announcements module already uses, so an
entry like "1.0.531" matches every build of that semantic version.
"""

import logging
from typing import Any, cast

from database._client import db
from database.announcements import compare_versions
from database.cache import get_memory_cache
from utils.other.list_budget import ListReadBudgetExhausted

logger = logging.getLogger(__name__)

logger = logging.getLogger(__name__)

_CACHE_KEY_PREFIX = "app_review_config:"
_CACHE_TTL_SECONDS = 60  # short so flag flips propagate within a minute
_SUPPORTED_PLATFORMS = {"ios", "macos"}


def _fetch_review_config(platform: object, client: Any = None) -> dict[str, Any]:
    if not isinstance(platform, str) or not platform.strip():
        return {}
    target_db = client if client is not None else db
    try:
        doc = target_db.collection("app_review_config").document(platform.strip().lower()).get()
        if not getattr(doc, "exists", False):
            return {}
        raw: object = doc.to_dict()
        return cast(dict[str, Any], raw) if isinstance(raw, dict) else {}
    except ListReadBudgetExhausted:
        raise
    except Exception as e:
        logger.warning("Failed to fetch review config for platform %s: %s", platform, type(e).__name__)
        return {}


def get_review_config(platform: object, client: Any = None) -> dict[str, Any]:
    """Return the review-config doc for a platform, cached for 60s."""
    if not isinstance(platform, str) or not platform.strip():
        return {}
    normalized = platform.strip().lower()
    cache_key = f"{_CACHE_KEY_PREFIX}{normalized}"
    fetched = get_memory_cache().get_or_fetch(
        cache_key, lambda: _fetch_review_config(normalized, client=client), ttl=_CACHE_TTL_SECONDS
    )
    return cast(dict[str, Any], fetched) if isinstance(fetched, dict) else {}


_SUPPORTED_PLATFORMS = {"ios", "android", "macos"}


def _config_hides_version(cfg: dict[str, Any], app_version: object) -> bool:
    if not isinstance(app_version, str) or not app_version.strip():
        return False

    normalized_version = app_version.strip()
    hidden_versions_raw = cfg.get("hidden_versions")
    hidden_versions: list[object] = (
        cast(list[object], hidden_versions_raw) if isinstance(hidden_versions_raw, list) else []
    )
    for hidden in [v.strip() for v in hidden_versions if isinstance(v, str) and v.strip()]:
        try:
            if compare_versions(normalized_version, hidden) == 0:
                return True
        except Exception as e:
            logger.warning(f"Error comparing version '{normalized_version}' with '{hidden}': {e}")
            continue

    return False


def version_is_hidden(platform: object, app_version: object, client: Any = None) -> bool:
    """True when ``hidden_versions`` hides subscription surfaces for every caller on this version."""
    if not isinstance(platform, str) or platform.strip().lower() not in _SUPPORTED_PLATFORMS:
        return False
    return _config_hides_version(get_review_config(platform, client=client) or {}, app_version)


def should_hide_subscription_ui(uid: object, platform: object, app_version: object, client: Any = None) -> bool:
    """True when subscription surfaces should be hidden for this caller."""
    if not isinstance(platform, str):
        return False
    normalized = platform.strip().lower()
    if normalized not in _SUPPORTED_PLATFORMS:
        return False

    cfg = get_review_config(normalized, client=client) or {}

    if isinstance(uid, str) and uid.strip():
        reviewer_uids_raw = cfg.get("reviewer_uids")
        reviewer_uids: list[object] = (
            cast(list[object], reviewer_uids_raw) if isinstance(reviewer_uids_raw, list) else []
        )
        if uid.strip() in {r.strip() for r in reviewer_uids if isinstance(r, str) and r.strip()}:
            return True

    return _config_hides_version(cfg, app_version)
