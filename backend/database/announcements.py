import logging
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple, cast

from google.api_core.exceptions import NotFound
from google.cloud.firestore_v1 import FieldFilter

from ._client import db
from models.announcement import Announcement, AnnouncementType, TriggerType

logger = logging.getLogger(__name__)


def _clean_uid(uid: Optional[str]) -> str:
    cleaned = (uid or "").strip()
    if not cleaned:
        raise ValueError("uid cannot be empty")
    return cleaned


def _clean_test_uids(values: Iterable[object]) -> set[str]:
    """Normalize legacy target values while retaining the runtime string check."""
    return {value.strip() for value in values if isinstance(value, str)}


def _has_uid(uid: Optional[str]) -> bool:
    return bool(uid and uid.strip())


def _clean_id(id_val: Optional[str], name: str = "id") -> str:
    cleaned = (id_val or "").strip()
    if not cleaned:
        raise ValueError(f"{name} cannot be empty")
    return cleaned


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _doc_to_announcement(doc: Any) -> Optional[Announcement]:
    if not getattr(doc, "exists", True):
        return None
    raw: object = getattr(doc, "to_dict", lambda: None)()
    if not isinstance(raw, dict):
        return None
    data = dict(cast(Dict[str, Any], raw))
    if not data.get("id") and getattr(doc, "id", None):
        data["id"] = str(doc.id)
    try:
        return Announcement.from_dict(data)
    except Exception as exc:
        logger.warning(f"Skipping malformed announcement doc {getattr(doc, 'id', 'unknown')}: {exc}")
        return None


def get_announcement_by_id(announcement_id: str, *, firestore_client: Optional[Any] = None) -> Optional[Announcement]:
    """Get a single announcement by ID."""
    clean_id = (announcement_id or "").strip()
    if not clean_id:
        return None
    client = firestore_client if firestore_client is not None else db
    try:
        doc_ref = client.collection("announcements").document(clean_id)
        doc = doc_ref.get()
        if getattr(doc, "exists", False):
            return _doc_to_announcement(doc)
    except Exception as exc:
        logger.warning(f"Failed to fetch announcement id={clean_id}: {exc}")
    return None


def get_app_changelogs(
    from_version: str, to_version: str, *, firestore_client: Optional[Any] = None
) -> List[Announcement]:
    """
    Get all app changelog announcements between two versions.
    Returns changelogs where from_version < app_version <= to_version.
    Sorted by app_version descending (newest first).
    """
    client = firestore_client if firestore_client is not None else db
    announcements_ref = client.collection("announcements")
    query = announcements_ref.where(filter=FieldFilter("type", "==", AnnouncementType.CHANGELOG.value)).where(
        filter=FieldFilter("active", "==", True)
    )

    try:
        docs = query.stream()
    except Exception as exc:
        logger.warning(f"Failed to stream app changelogs: {exc}")
        return []

    changelogs: List[Announcement] = []

    for doc in docs:
        announcement = _doc_to_announcement(doc)
        if not announcement:
            continue
        app_version = announcement.app_version
        # Skip entries without app_version, then filter by version range
        if (
            app_version
            and compare_versions(from_version, str(app_version)) < 0
            and compare_versions(str(app_version), to_version) <= 0
        ):
            changelogs.append(announcement)

    # Sort by version descending (newest first)
    changelogs.sort(key=lambda x: _version_tuple(x.app_version or "0"), reverse=True)
    return changelogs


def get_recent_changelogs(
    limit: int = 5, max_version: Optional[str] = None, *, firestore_client: Optional[Any] = None
) -> List[Announcement]:
    """
    Get the most recent app changelog announcements.
    Returns up to `limit` changelogs sorted by version descending.
    If max_version is provided, only returns changelogs with app_version <= max_version.
    """
    if limit <= 0:
        return []

    client = firestore_client if firestore_client is not None else db
    announcements_ref = client.collection("announcements")
    query = announcements_ref.where(filter=FieldFilter("type", "==", AnnouncementType.CHANGELOG.value)).where(
        filter=FieldFilter("active", "==", True)
    )

    try:
        docs = query.stream()
    except Exception as exc:
        logger.warning(f"Failed to stream recent changelogs: {exc}")
        return []

    changelogs: List[Announcement] = []

    for doc in docs:
        announcement = _doc_to_announcement(doc)
        if not announcement:
            continue
        app_version = announcement.app_version
        if app_version:
            app_version_str = str(app_version)
            # Filter out versions newer than max_version if specified
            if max_version and compare_versions(app_version_str, max_version) > 0:
                continue
            changelogs.append(announcement)

    # Sort by version descending
    changelogs.sort(key=lambda x: _version_tuple(x.app_version or "0"), reverse=True)

    # Return only the most recent N changelogs. Clamp defensively: a negative limit would
    # otherwise slice from the end (Python semantics) and return the wrong set.
    return changelogs[: max(0, limit)]


def get_firmware_features(
    firmware_version: str, device_model: Optional[str] = None, *, firestore_client: Optional[Any] = None
) -> List[Announcement]:
    """
    Get feature announcements for a specific firmware version.
    Optionally filter by device model.
    """
    client = firestore_client if firestore_client is not None else db
    announcements_ref = client.collection("announcements")
    query = (
        announcements_ref.where(filter=FieldFilter("type", "==", AnnouncementType.FEATURE.value))
        .where(filter=FieldFilter("active", "==", True))
        .where(filter=FieldFilter("firmware_version", "==", firmware_version))
    )

    try:
        docs = query.stream()
    except Exception as exc:
        logger.warning(f"Failed to stream firmware features: {exc}")
        return []

    features: List[Announcement] = []

    for doc in docs:
        announcement = _doc_to_announcement(doc)
        if not announcement:
            continue

        # Filter by device model if specified
        if device_model and announcement.device_models:
            if device_model not in announcement.device_models:
                continue

        features.append(announcement)

    return features


def get_app_features(app_version: str, *, firestore_client: Optional[Any] = None) -> List[Announcement]:
    """
    Get feature announcements for a specific app version.
    """
    client = firestore_client if firestore_client is not None else db
    announcements_ref = client.collection("announcements")
    query = (
        announcements_ref.where(filter=FieldFilter("type", "==", AnnouncementType.FEATURE.value))
        .where(filter=FieldFilter("active", "==", True))
        .where(filter=FieldFilter("app_version", "==", app_version))
    )

    try:
        docs = query.stream()
    except Exception as exc:
        logger.warning(f"Failed to stream app features: {exc}")
        return []

    out: List[Announcement] = []
    for doc in docs:
        announcement = _doc_to_announcement(doc)
        if announcement:
            out.append(announcement)
    return out


def get_general_announcements(
    last_checked_at: Optional[datetime] = None, *, firestore_client: Optional[Any] = None
) -> List[Announcement]:
    """
    Get active, non-expired general announcements.
    If last_checked_at is provided, only returns announcements created after that time.
    """
    now = datetime.now(timezone.utc)
    checked_at = _ensure_utc(last_checked_at)
    client = firestore_client if firestore_client is not None else db
    announcements_ref = client.collection("announcements")
    query = announcements_ref.where(filter=FieldFilter("type", "==", AnnouncementType.ANNOUNCEMENT.value)).where(
        filter=FieldFilter("active", "==", True)
    )

    try:
        docs = query.stream()
    except Exception as exc:
        logger.warning(f"Failed to stream general announcements: {exc}")
        return []

    announcements: List[Announcement] = []

    for doc in docs:
        announcement = _doc_to_announcement(doc)
        if not announcement:
            continue

        created_at = _ensure_utc(announcement.created_at) or datetime.fromtimestamp(0, tz=timezone.utc)
        expires_at = _ensure_utc(announcement.expires_at)

        # Skip if created before last check
        if checked_at and created_at <= checked_at:
            continue

        # Skip if expired
        if expires_at and expires_at < now:
            continue

        announcements.append(announcement)

    # Sort by created_at descending
    announcements.sort(
        key=lambda x: _ensure_utc(x.created_at) or datetime.fromtimestamp(0, tz=timezone.utc),
        reverse=True,
    )
    return announcements


def get_all_announcements(
    announcement_type: Optional[AnnouncementType] = None,
    active_only: bool = False,
    *,
    firestore_client: Optional[Any] = None,
) -> List[Announcement]:
    """
    Get all announcements with optional filtering.

    Args:
        announcement_type: Filter by type (changelog, feature, announcement)
        active_only: If True, only return active announcements
    """
    client = firestore_client if firestore_client is not None else db
    announcements_ref = client.collection("announcements")
    query = announcements_ref

    if announcement_type:
        query = query.where(filter=FieldFilter("type", "==", announcement_type.value))

    if active_only:
        query = query.where(filter=FieldFilter("active", "==", True))

    try:
        docs = query.stream()
    except Exception as exc:
        logger.warning(f"Failed to stream all announcements: {exc}")
        return []

    announcements: List[Announcement] = []
    for doc in docs:
        announcement = _doc_to_announcement(doc)
        if announcement:
            announcements.append(announcement)

    # Sort by created_at descending
    announcements.sort(
        key=lambda x: _ensure_utc(x.created_at) or datetime.fromtimestamp(0, tz=timezone.utc),
        reverse=True,
    )
    return announcements


def create_announcement(announcement: Announcement, *, firestore_client: Optional[Any] = None) -> Announcement:
    """Create a new announcement."""
    client = firestore_client if firestore_client is not None else db
    doc_ref = client.collection("announcements").document(announcement.id)
    doc_ref.create(announcement.to_dict())
    return announcement


def update_announcement(
    announcement_id: str, updates: Dict[str, Any], *, firestore_client: Optional[Any] = None
) -> Optional[Announcement]:
    """Update an existing announcement."""
    clean_id = (announcement_id or "").strip()
    if not clean_id:
        return None
    client = firestore_client if firestore_client is not None else db
    doc_ref = client.collection("announcements").document(clean_id)
    doc = doc_ref.get()
    if not getattr(doc, "exists", False):
        return None

    try:
        doc_ref.update(updates)
    except NotFound:
        return None
    return get_announcement_by_id(clean_id, firestore_client=client)


def delete_announcement(announcement_id: str, *, firestore_client: Optional[Any] = None) -> bool:
    """Delete an announcement."""
    clean_id = (announcement_id or "").strip()
    if not clean_id:
        return False
    client = firestore_client if firestore_client is not None else db
    doc_ref = client.collection("announcements").document(clean_id)
    doc = doc_ref.get()
    if not getattr(doc, "exists", False):
        return False

    try:
        doc_ref.delete()
    except NotFound:
        return False
    return True


def deactivate_announcement(announcement_id: str, *, firestore_client: Optional[Any] = None) -> bool:
    """Soft delete - set active to False."""
    clean_id = (announcement_id or "").strip()
    if not clean_id:
        return False
    client = firestore_client if firestore_client is not None else db
    doc_ref = client.collection("announcements").document(clean_id)
    doc = doc_ref.get()
    if not getattr(doc, "exists", False):
        return False

    try:
        doc_ref.update({"active": False})
    except NotFound:
        return False
    return True


# Helper functions for version comparison
def _parse_version(version: str) -> Tuple[Any, ...]:
    """
    Parse version string into semantic tuple, build number, and has_build flag.

    Returns: (semantic_tuple, build_number, has_build)

    Examples:
    - '1.0.10' -> ((1, 0, 10), 0, False)
    - 'v1.0.10' -> ((1, 0, 10), 0, False)
    - '1.0.510+240' -> ((1, 0, 510), 240, True)
    """
    if not version:
        return ((0, 0, 0), 0, False)

    # Remove 'v' prefix if present
    version = version.lstrip("v")

    # Extract build number if present (e.g., '1.0.510+240')
    build_number = 0
    has_build = False
    if "+" in version:
        has_build = True
        version, build_str = version.split("+", 1)
        try:
            build_number = int(build_str)
        except ValueError:
            build_number = 0

    try:
        parts = version.split(".")
        version_parts = tuple(int(p) for p in parts)
        # Pad to 3 components
        while len(version_parts) < 3:
            version_parts = version_parts + (0,)
        return (version_parts[:3], build_number, has_build)
    except (ValueError, AttributeError):
        return ((0, 0, 0), 0, False)


def _version_tuple(version: str) -> Tuple[Any, ...]:
    """
    Convert version string to tuple for sorting.
    Returns full tuple including build number for proper sorting.
    """
    semantic, build, _ = _parse_version(version)
    return tuple(semantic) + (build,)


def compare_versions(v1: str, v2: str) -> int:
    """
    Two-pass version comparison.

    Pass 1: Compare semantic versions (major.minor.patch)
    Pass 2: If semantic versions are equal, compare build numbers
            BUT if either version has no build number, consider them equal

    This allows:
    - '1.0.521' to match all builds like '1.0.521+607', '1.0.521+608', etc.
    - '1.0.521+607' < '1.0.521+608' (when both have build numbers)
    - '1.0.521' < '1.0.522' (semantic comparison)

    Returns: -1 if v1 < v2, 0 if v1 == v2, 1 if v1 > v2
    """
    sem1, build1, has_build1 = _parse_version(v1)
    sem2, build2, has_build2 = _parse_version(v2)

    # First pass: semantic version comparison
    if sem1 < sem2:
        return -1
    if sem1 > sem2:
        return 1

    # Semantic versions are equal
    # Second pass: build number comparison (only if BOTH have build numbers)
    if not has_build1 or not has_build2:
        # If either version lacks a build number, consider them equal
        # This means '1.0.521' matches '1.0.521+607'
        return 0

    # Both have build numbers, compare them
    if build1 < build2:
        return -1
    if build1 > build2:
        return 1
    return 0


# ============================================================================
# Per-user dismissal tracking
# ============================================================================


def get_dismissed_announcement_ids(uid: str, *, firestore_client: Optional[Any] = None) -> set[str]:
    """Get the set of announcement IDs that a user has dismissed."""
    if not _has_uid(uid):
        return set()
    client = firestore_client if firestore_client is not None else db
    try:
        dismissed_ref = client.collection("users").document(uid.strip()).collection("dismissed_announcements")
        docs = dismissed_ref.stream()
        return {str(doc.id) for doc in docs if getattr(doc, "id", None)}
    except Exception as exc:
        logger.warning(f"Failed to fetch dismissed announcements for uid={uid.strip()}: {exc}")
        return set()


def dismiss_announcement(
    uid: str, announcement_id: str, cta_clicked: bool = False, *, firestore_client: Optional[Any] = None
) -> bool:
    """
    Mark an announcement as dismissed for a user.
    Returns True if successful.
    """
    clean_uid = _clean_uid(uid)
    clean_announcement_id = _clean_id(announcement_id, "announcement_id")
    client = firestore_client if firestore_client is not None else db
    dismissed_ref = (
        client.collection("users")
        .document(clean_uid)
        .collection("dismissed_announcements")
        .document(clean_announcement_id)
    )
    dismissed_ref.set(
        {
            "dismissed_at": datetime.now(timezone.utc),
            "cta_clicked": cta_clicked,
        }
    )
    return True


def is_announcement_dismissed(uid: str, announcement_id: str, *, firestore_client: Optional[Any] = None) -> bool:
    """Check if a user has dismissed a specific announcement."""
    if not _has_uid(uid) or not (announcement_id and announcement_id.strip()):
        return False
    client = firestore_client if firestore_client is not None else db
    try:
        dismissed_ref = (
            client.collection("users")
            .document(uid.strip())
            .collection("dismissed_announcements")
            .document(announcement_id.strip())
        )
        doc = dismissed_ref.get()
        return bool(getattr(doc, "exists", False))
    except Exception as exc:
        logger.warning(f"Failed to check announcement dismissal uid={uid.strip()} id={announcement_id.strip()}: {exc}")
        return False


# ============================================================================
# Unified pending announcements query
# ============================================================================


def get_pending_announcements(
    uid: str,
    app_version: str,
    platform: str,
    trigger: str,
    firmware_version: Optional[str] = None,
    device_model: Optional[str] = None,
    *,
    firestore_client: Optional[Any] = None,
) -> List[Announcement]:
    """Get all active, non-dismissed announcements matching the user's version, platform, and trigger, sorted by priority descending."""
    clean_uid = uid.strip() if uid else ""
    if not clean_uid:
        return []

    now = datetime.now(timezone.utc)

    # Map trigger string to enum
    trigger_map = {
        "app_launch": TriggerType.IMMEDIATE,
        "version_upgrade": TriggerType.VERSION_UPGRADE,
        "firmware_upgrade": TriggerType.FIRMWARE_UPGRADE,
    }
    requested_trigger = trigger_map.get(trigger, TriggerType.IMMEDIATE)

    # Get user's dismissed announcements
    dismissed_ids = get_dismissed_announcement_ids(clean_uid, firestore_client=firestore_client)

    # Query all active announcements
    client = firestore_client if firestore_client is not None else db
    try:
        announcements_ref = client.collection("announcements")
        query = announcements_ref.where(filter=FieldFilter("active", "==", True))
        docs = query.stream()
    except Exception as exc:
        logger.warning(f"Failed to stream active announcements: {exc}")
        return []

    pending: List[Announcement] = []

    for doc in docs:
        announcement = _doc_to_announcement(doc)
        if not announcement:
            continue

        targeting = announcement.get_effective_targeting()
        display = announcement.get_effective_display()

        if display.show_once and announcement.id in dismissed_ids:
            continue

        effective_start = _ensure_utc(display.start_at)
        effective_expires = _ensure_utc(display.expires_at or announcement.expires_at)

        if effective_start and now < effective_start:
            continue
        if effective_expires and now > effective_expires:
            continue

        # 3. Check trigger type
        if targeting.trigger != requested_trigger:
            # Special case: IMMEDIATE trigger announcements should also show on version/firmware upgrades
            if targeting.trigger != TriggerType.IMMEDIATE:
                continue

        # 4. Check platform targeting
        if targeting.platforms and platform not in targeting.platforms:
            continue

        # 5. Check app version range
        if targeting.app_version_min:
            if compare_versions(app_version, targeting.app_version_min) < 0:
                continue
        if targeting.app_version_max:
            if compare_versions(app_version, targeting.app_version_max) > 0:
                continue

        # 6. Check firmware version range (only if firmware_version provided)
        if targeting.firmware_version_min or targeting.firmware_version_max:
            if not firmware_version:
                continue
            if targeting.firmware_version_min:
                if compare_versions(firmware_version, targeting.firmware_version_min) < 0:
                    continue
            if targeting.firmware_version_max:
                if compare_versions(firmware_version, targeting.firmware_version_max) > 0:
                    continue

        # 7. Check device model targeting
        if targeting.device_models:
            if not device_model or device_model not in targeting.device_models:
                continue

        # 8. Check test_uids (if set, only those users see the announcement)
        if targeting.test_uids:
            test_uids: List[Any] = targeting.test_uids
            clean_test_uids = _clean_test_uids(test_uids)
            if clean_uid not in clean_test_uids:
                continue

        pending.append(announcement)

    # Sort by priority (highest first)
    pending.sort(key=lambda x: x.get_effective_display().priority, reverse=True)

    return pending
