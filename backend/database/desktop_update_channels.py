from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any, cast

from google.api_core.exceptions import AlreadyExists
from google.cloud.firestore import SERVER_TIMESTAMP, transactional
from google.cloud.firestore_v1.base_query import FieldFilter

from database._client import get_firestore_client
from desktop_release_manifest import ManifestError, validate_manifest

CHANNELS_COLLECTION = "desktop_update_channels"
MANIFESTS_COLLECTION = "desktop_release_manifests"
VALID_CHANNELS = frozenset({"stable", "beta"})
BETA_ADMISSION_COLLECTION = "desktop_beta_admission"
BETA_ADMISSION_DOCUMENT = "control"
#: One record per move of the Beta pointer, named by the generation the move created. Only ever added to.
BETA_HISTORY_COLLECTION = "desktop_beta_history"
#: How long ago an earlier Beta must have become the Beta before Stable may take it.
PAST_BETA_MIN_AGE = timedelta(hours=24)
_BETA_TAG_RE = re.compile(r"^v(?P<version>[0-9]+\.[0-9]+(?:\.[0-9]+)?)\+(?P<build>[1-9][0-9]*)-macos$")
_BETA_ADMISSION_FIELDS = frozenset(
    {
        "schema_version",
        "promotion_enabled",
        "latest_reserved_tag",
        "latest_reserved_build_number",
        "control_generation",
        "latest_reserved_at",
        "admission_updated_at",
    }
)
_RELEASE_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SERVING_BACKENDS_REQUIRED = frozenset({"desktop_backend", "api_backend", "captured_at"})
_DESKTOP_BACKEND_SERVING_REQUIRED = frozenset({"health_url"})
_DESKTOP_BACKEND_SERVING_ALLOWED = frozenset({"release_sha", "release_channel", "chat_contract_version", "health_url"})
_API_BACKEND_SERVING_REQUIRED = frozenset({"health_url"})
_API_BACKEND_SERVING_ALLOWED = frozenset({"release_sha", "health_url"})


def _generation(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    raise ValueError("pointer generation must be a non-negative integer")


def _canonical_beta_tag(tag: object) -> tuple[str, tuple[int, int, int], int]:
    if not isinstance(tag, str):
        raise ValueError("candidate tag must be a canonical macOS tag")
    match = _BETA_TAG_RE.fullmatch(tag)
    if match is None:
        raise ValueError("candidate tag must be a canonical macOS tag")
    raw_version = match.group("version").split(".")
    version = tuple(int(part) for part in (*raw_version, "0")[:3])
    return tag, cast(tuple[int, int, int], version), int(match.group("build"))


def _timestamp(value: object) -> datetime:
    # Firestore returns native datetime values (including its datetime subclass).
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("beta admission control timestamps are invalid")
    return value


def _utc_rfc3339(value: object) -> str:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError("captured_at must be ISO-8601 UTC")
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("captured_at must be ISO-8601 UTC")
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _optional_release_sha(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and _RELEASE_SHA_RE.fullmatch(value):
        return value
    raise ValueError("serving backend release_sha must be 40 lowercase hex or null")


def _optional_text(value: object, field: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and value:
        return value
    raise ValueError(f"{field} must be a string or null")


def _required_text(value: object, field: str) -> str:
    if isinstance(value, str) and value:
        return value
    raise ValueError(f"{field} is required")


def _validate_serving_object(
    value: object, *, required: frozenset[str], allowed: frozenset[str], label: str
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} serving schema is invalid")
    keys = frozenset(value.keys())
    if not required <= keys or not keys <= allowed:
        raise ValueError(f"{label} serving schema is invalid")
    return cast(dict[str, Any], value)


def normalize_serving_backends(value: object) -> dict[str, Any]:
    """Canonicalize pointer provenance. Unknown keys fail closed; missing SHAs stay null."""
    if not isinstance(value, dict) or frozenset(value.keys()) != _SERVING_BACKENDS_REQUIRED:
        raise ValueError("serving_backends schema is invalid")
    desktop = _validate_serving_object(
        value.get("desktop_backend"),
        required=_DESKTOP_BACKEND_SERVING_REQUIRED,
        allowed=_DESKTOP_BACKEND_SERVING_ALLOWED,
        label="desktop_backend",
    )
    api = _validate_serving_object(
        value.get("api_backend"),
        required=_API_BACKEND_SERVING_REQUIRED,
        allowed=_API_BACKEND_SERVING_ALLOWED,
        label="api_backend",
    )
    return {
        "desktop_backend": {
            "release_sha": _optional_release_sha(desktop.get("release_sha")),
            "release_channel": _optional_text(desktop.get("release_channel"), "release_channel"),
            "chat_contract_version": _optional_text(desktop.get("chat_contract_version"), "chat_contract_version"),
            "health_url": _required_text(desktop.get("health_url"), "health_url"),
        },
        "api_backend": {
            "release_sha": _optional_release_sha(api.get("release_sha")),
            "health_url": _required_text(api.get("health_url"), "health_url"),
        },
        "captured_at": _utc_rfc3339(value.get("captured_at")),
    }


def _validate_beta_admission_control(data: object) -> dict[str, Any]:
    """Decode the sole Beta admission document exactly; unknown schemas fail closed."""
    if not isinstance(data, dict) or frozenset(data.keys()) != _BETA_ADMISSION_FIELDS:
        raise ValueError("beta admission control schema is invalid")
    schema_version = data.get("schema_version")
    enabled = data.get("promotion_enabled")
    generation = data.get("control_generation")
    tag = data.get("latest_reserved_tag")
    build = data.get("latest_reserved_build_number")
    if isinstance(schema_version, bool) or schema_version != 1:
        raise ValueError("beta admission control schema is invalid")
    if not isinstance(enabled, bool):
        raise ValueError("beta admission control schema is invalid")
    if not isinstance(generation, int) or isinstance(generation, bool) or generation < 0:
        raise ValueError("beta admission control schema is invalid")
    if tag is None:
        if build is not None or data.get("latest_reserved_at") is not None:
            raise ValueError("beta admission control schema is invalid")
        _timestamp(data.get("admission_updated_at"))
    else:
        _, _, parsed_build = _canonical_beta_tag(tag)
        if not isinstance(build, int) or isinstance(build, bool) or build <= 0 or build != parsed_build:
            raise ValueError("beta admission control schema is invalid")
        _timestamp(data.get("latest_reserved_at"))
        _timestamp(data.get("admission_updated_at"))
    return cast(dict[str, Any], data)


def _beta_admission_ref(client: Any) -> Any:
    return client.collection(BETA_ADMISSION_COLLECTION).document(BETA_ADMISSION_DOCUMENT)


def _control_now() -> datetime:
    return datetime.now(timezone.utc)


@transactional
def _reserve_beta_candidate_transaction(transaction: Any, control_ref: Any, tag: str) -> dict[str, Any]:
    snapshot = control_ref.get(transaction=transaction)
    target_tag, target_version, target_build = _canonical_beta_tag(tag)
    now = _control_now()
    if not getattr(snapshot, "exists", False):
        control = {
            "schema_version": 1,
            "promotion_enabled": False,
            "latest_reserved_tag": target_tag,
            "latest_reserved_build_number": target_build,
            "control_generation": 1,
            "latest_reserved_at": now,
            "admission_updated_at": now,
        }
        transaction.set(control_ref, control)
        return control
    raw: object = snapshot.to_dict()
    current = _validate_beta_admission_control(raw)
    current_tag = current["latest_reserved_tag"]
    if current_tag == target_tag:
        return current
    if current_tag is not None:
        _, current_version, current_build = _canonical_beta_tag(current_tag)
        if target_build <= current_build or target_version < current_version:
            raise ValueError("candidate reservation must roll forward")
    control = {
        **current,
        "latest_reserved_tag": target_tag,
        "latest_reserved_build_number": target_build,
        "control_generation": current["control_generation"] + 1,
        "latest_reserved_at": now,
        "admission_updated_at": now,
    }
    transaction.set(control_ref, control)
    return control


def reserve_beta_candidate(tag: str, *, firestore_client: Any = None) -> dict[str, Any]:
    """Reserve one higher immutable candidate without enabling its promotion."""
    _canonical_beta_tag(tag)
    client = firestore_client if firestore_client is not None else get_firestore_client()
    return _reserve_beta_candidate_transaction(client.transaction(), _beta_admission_ref(client), tag)


@transactional
def _set_beta_admission_enabled_transaction(transaction: Any, control_ref: Any, enabled: bool) -> dict[str, Any]:
    snapshot = control_ref.get(transaction=transaction)
    if not getattr(snapshot, "exists", False):
        if enabled:
            raise ValueError("beta admission cannot resume without a reservation")
        # An explicit initial pause is a state transition, even before a candidate.
        now = _control_now()
        control = {
            "schema_version": 1,
            "promotion_enabled": False,
            "latest_reserved_tag": None,
            "latest_reserved_build_number": None,
            "control_generation": 1,
            "latest_reserved_at": None,
            "admission_updated_at": now,
        }
        transaction.set(control_ref, control)
        return control
    raw: object = snapshot.to_dict()
    current = _validate_beta_admission_control(raw)
    if current["promotion_enabled"] is enabled:
        return current
    if enabled and current["latest_reserved_tag"] is None:
        raise ValueError("beta admission cannot resume without a reservation")
    control = {
        **current,
        "promotion_enabled": enabled,
        "control_generation": current["control_generation"] + 1,
        "admission_updated_at": _control_now(),
    }
    transaction.set(control_ref, control)
    return control


def set_beta_admission_enabled(enabled: bool, *, firestore_client: Any = None) -> dict[str, Any]:
    if type(enabled) is not bool:
        raise ValueError("beta admission enabled must be a boolean")
    client = firestore_client if firestore_client is not None else get_firestore_client()
    return _set_beta_admission_enabled_transaction(client.transaction(), _beta_admission_ref(client), enabled)


def capture_beta_admission(tag: str, *, firestore_client: Any = None) -> dict[str, Any]:
    """Capture the server-owned generation before untrusted, expensive GitHub reads."""
    tag, _, build = _canonical_beta_tag(tag)
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = _beta_admission_ref(client).get()
    if not getattr(snapshot, "exists", False):
        raise ValueError("beta admission control is unavailable")
    raw: object = snapshot.to_dict()
    control = _validate_beta_admission_control(raw)
    if not control["promotion_enabled"]:
        raise ValueError("beta admission is disabled")
    if control["latest_reserved_tag"] != tag or control["latest_reserved_build_number"] != build:
        raise ValueError("beta admission reservation does not match candidate")
    return control


def normalize_release_manifest(data: dict[str, Any]) -> dict[str, Any]:
    """Use the one v1 executable contract for every persisted manifest."""
    try:
        return validate_manifest(data)
    except ManifestError as exc:
        raise ValueError(str(exc)) from exc


def register_release_manifest(data: dict[str, Any], *, firestore_client: Any = None) -> dict[str, Any]:
    """Create an immutable release manifest, allowing exact idempotent retries."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    manifest = normalize_release_manifest(data)
    ref = client.collection(MANIFESTS_COLLECTION).document(manifest["release_id"])
    snapshot = ref.get()
    if not snapshot.exists:
        try:
            # Keep the canonical RFC3339 bytes intact for the immutable digest.
            ref.create(manifest)
            return manifest
        except AlreadyExists:
            snapshot = ref.get()

    existing_raw: object = snapshot.to_dict()
    existing_data = cast(dict[str, Any], existing_raw) if isinstance(existing_raw, dict) else {}
    existing = normalize_release_manifest(existing_data)
    if existing != manifest:
        raise ValueError("release_id already exists with different immutable metadata")
    return existing


#: Pointer transitions differ only in which preconditions they enforce, so the
#: policy is data and :func:`_build_pointer` is the single mutation authority.
#: ``direction`` is the permitted build-number movement. ``qualification_tier``
#: and ``qualification_passed`` are legacy evidence-class fields; ``signed-smoke``
#: is the only tier new manifests carry. The set still accepts retained T2
#: evidence so historical manifests keep resolving. Emergency manifests stay
#: out of the Stable path.
TRANSITIONS: dict[str, dict[str, Any]] = {
    "promote": {
        "direction": "forward",
        "accepted_evidence": {("T2", True), ("signed-smoke", False)},
        "require_current_release_id": False,
    },
    "repoint": {
        "direction": "either",
        "accepted_evidence": {("T2", True), ("signed-smoke", False)},
        "require_current_release_id": True,
    },
    # Private to desktop_beta_breakglass.  The public generic promotion API
    # rejects it, so an emergency manifest can never become Stable or bypass
    # the dedicated audit/admission-pause transaction.
    "breakglass": {"direction": "either", "accepted_evidence": None, "require_current_release_id": True},
}


def _build_pointer(
    current: dict[str, Any],
    manifest: dict[str, Any],
    *,
    transition: str,
    platform: str,
    channel: str,
    release_id: str,
    expected_generation: int | None,
    expected_current_release_id: str | None = None,
    updated_at: datetime | None = None,
    serving_backends: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the next channel pointer under the named transition policy.

    This is the only place a channel pointer is constructed. A repoint is an
    explicit compare-and-swap to an existing qualified manifest.
    """
    policy = TRANSITIONS[transition]

    if manifest["platform"] != platform:
        raise ValueError("release manifest platform does not match pointer platform")
    accepted_evidence = policy["accepted_evidence"]
    evidence = (manifest["qualification_tier"], manifest["qualification_passed"])  # legacy evidence-class fields
    if accepted_evidence is not None and evidence not in accepted_evidence:
        raise ValueError("release manifest qualification is missing accepted normal-path evidence")

    current_release_id = current.get("release_id")
    # An acknowledged pointer target is a safe exact retry. It still had to
    # resolve to this qualified immutable manifest above, but does not require
    # callers to guess the generation created by a lost response.
    if current_release_id == release_id:
        return current

    if policy["require_current_release_id"] or expected_current_release_id is not None:
        if current_release_id != expected_current_release_id:
            raise ValueError(
                f"current release mismatch: expected {expected_current_release_id}, "
                f"current {current_release_id or 'missing'}"
            )

    current_generation = _generation(current.get("generation", 0))
    if expected_generation is not None and expected_generation != current_generation:
        raise ValueError(f"generation mismatch: expected {expected_generation}, current {current_generation}")

    current_build_raw = current.get("build_number")
    if policy["direction"] == "forward":
        if current_build_raw is not None and manifest["build_number"] <= _generation(current_build_raw):
            raise ValueError(
                f"channel pointers are roll-forward only: current build {_generation(current_build_raw)}, "
                f"requested build {manifest['build_number']}"
            )

    pointer = {
        "platform": platform,
        "channel": channel,
        "release_id": release_id,
        "version": manifest["version"],
        "build_number": manifest["build_number"],
        "generation": current_generation + 1,
        "updated_at": updated_at or datetime.now(timezone.utc),
    }
    if serving_backends is not None:
        pointer["serving_backends"] = normalize_serving_backends(serving_backends)
    return pointer


def manifest_digest(manifest: dict[str, Any]) -> str:
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def record_beta_move(
    transaction: Any, client: Any, pointer: dict[str, Any], manifest: dict[str, Any], operation: str
) -> None:
    """Record a Beta move in the transaction that makes it, so neither can exist without the other."""
    generation = pointer["generation"]
    transaction.create(
        client.collection(BETA_HISTORY_COLLECTION).document(f"{generation:08d}"),
        {
            "schema_version": 1,
            "platform": "macos",
            "channel": "beta",
            "operation": operation,
            "release_id": manifest["release_id"],
            "build_number": manifest["build_number"],
            "generation": generation,
            "manifest_sha256": manifest_digest(manifest),
            "committed_at": SERVER_TIMESTAMP,
        },
    )


def _beta_moves(query: Any, transaction: Any) -> list[dict[str, Any]]:
    """The recorded moves of a query, oldest first. A record that is not exactly one refuses the promotion."""
    moves: list[dict[str, Any]] = []
    for snapshot in query.stream(transaction=transaction):
        move = snapshot.to_dict() or {}
        if (
            (move.get("schema_version"), move.get("platform"), move.get("channel")) != (1, "macos", "beta")
            or type(move.get("generation")) is not int
            or snapshot.id != f"{move['generation']:08d}"
            or not isinstance(move.get("committed_at"), datetime)
        ):
            raise ValueError("a recorded Beta move is unreadable")
        moves.append(move)
    return sorted(moves, key=lambda move: move["generation"])


def _require_untroubled_past_beta(transaction: Any, client: Any, release_id: str, manifest: dict[str, Any]) -> None:
    """Refuse a release unless it became the Beta at least 24 hours ago and Beta only moved forward since.

    The evidence is one record per Beta move, without a gap from the release's first one to the present Beta.
    A rollback, also of a release that was admitted again later, is such a move. These reads belong to the
    transaction that writes Stable, and both times are the database's own.
    """
    history = client.collection(BETA_HISTORY_COLLECTION)
    own = _beta_moves(history.where(filter=FieldFilter("release_id", "==", release_id)), transaction)
    if not own:
        raise ValueError("the release has no record of becoming the Beta")
    first = own[0]
    if (first.get("build_number"), first.get("manifest_sha256")) != (
        manifest["build_number"],
        manifest_digest(manifest),
    ):
        raise ValueError("the release manifest is not the one that became the Beta")
    beta_snapshot = client.collection(CHANNELS_COLLECTION).document("macos-beta").get(transaction=transaction)
    beta = beta_snapshot.to_dict() or {}
    since = _beta_moves(history.where(filter=FieldFilter("generation", ">=", first["generation"])), transaction)
    generations = [move["generation"] for move in since]
    if generations != list(range(first["generation"], _generation(beta.get("generation")) + 1)):
        raise ValueError("the recorded Beta moves do not reach the present Beta without a gap")
    if since[-1].get("release_id") != beta.get("release_id"):
        raise ValueError("the present Beta is not the last recorded one")
    if any(move.get("operation") != "admission" for move in since):
        raise ValueError("Beta was rolled back or replaced in an emergency since the release became the Beta")
    if not isinstance(beta_snapshot.read_time, datetime):
        raise ValueError("the database gave no time")
    if beta_snapshot.read_time - first["committed_at"] < PAST_BETA_MIN_AGE:
        raise ValueError("the release became the Beta less than 24 hours ago")


@transactional
def _promote_channel_transaction(
    transaction: Any,
    pointer_ref: Any,
    manifest_ref: Any,
    *,
    client: Any,
    past_beta: bool,
    transition: str,
    platform: str,
    channel: str,
    release_id: str,
    expected_generation: int | None,
    expected_current_release_id: str | None = None,
    serving_backends: dict[str, Any] | None = None,
) -> dict[str, Any]:
    manifest_snapshot = manifest_ref.get(transaction=transaction)
    if not getattr(manifest_snapshot, "exists", False):
        raise ValueError("release manifest does not exist")
    raw_manifest: object = manifest_snapshot.to_dict()
    manifest_data = cast(dict[str, Any], raw_manifest) if isinstance(raw_manifest, dict) else {}
    manifest = normalize_release_manifest(manifest_data)
    if past_beta:
        _require_untroubled_past_beta(transaction, client, release_id, manifest)

    pointer_snapshot = pointer_ref.get(transaction=transaction)
    current_raw: object = pointer_snapshot.to_dict() if getattr(pointer_snapshot, "exists", False) else {}
    current = cast(dict[str, Any], current_raw) if isinstance(current_raw, dict) else {}
    pointer = _build_pointer(
        current,
        manifest,
        transition=transition,
        platform=platform,
        channel=channel,
        release_id=release_id,
        expected_generation=expected_generation,
        expected_current_release_id=expected_current_release_id,
        serving_backends=serving_backends,
    )
    if pointer is not current:
        transaction.set(pointer_ref, pointer)
    return pointer


def promote_channel(
    platform: str,
    channel: str,
    release_id: str,
    *,
    expected_generation: int | None = None,
    expected_current_release_id: str | None = None,
    operation: str = "promote",
    serving_backends: dict[str, Any] | None = None,
    past_beta: bool = False,
    firestore_client: Any = None,
) -> dict[str, Any]:
    """Advance or explicitly repoint a channel pointer to a qualified manifest.

    ``past_beta`` names a release that a newer Beta has replaced. The write then proves from the recorded Beta
    moves that nothing went wrong since.
    """
    platform = platform.strip().lower()
    channel = channel.strip().lower()
    release_id = release_id.strip()
    if platform != "macos":
        raise ValueError("invalid platform")
    if channel != "stable":
        raise ValueError("generic channel promotion is stable-only")
    if channel not in VALID_CHANNELS:
        raise ValueError("invalid channel")
    if not release_id:
        raise ValueError("release_id is required")
    if operation not in {"promote", "repoint"}:
        raise ValueError("invalid pointer operation")
    if operation == "repoint" and (expected_current_release_id is None or expected_generation is None):
        raise ValueError("repoint requires expected_current_release_id and expected_generation")
    if past_beta and operation != "promote":
        raise ValueError("past_beta applies to promote only")

    client = firestore_client if firestore_client is not None else get_firestore_client()
    pointer_ref = client.collection(CHANNELS_COLLECTION).document(f"{platform}-{channel}")
    manifest_ref = client.collection(MANIFESTS_COLLECTION).document(release_id)
    transaction = client.transaction()
    return _promote_channel_transaction(
        transaction,
        pointer_ref,
        manifest_ref,
        client=client,
        past_beta=past_beta,
        transition=operation,
        platform=platform,
        channel=channel,
        release_id=release_id,
        expected_generation=expected_generation,
        expected_current_release_id=expected_current_release_id,
        serving_backends=serving_backends,
    )


@transactional
def _admit_qualified_beta_transaction(
    transaction: Any,
    client: Any,
    control_ref: Any,
    pointer_ref: Any,
    manifest_ref: Any,
    manifest: dict[str, Any],
    control_generation: int,
) -> dict[str, Any]:
    """Atomically retain one canonical manifest and advance only macOS Beta."""
    # Firestore requires every read before the first write. Read the control
    # document first so a reservation/pause committed during evidence validation
    # necessarily conflicts or fails this generation check before any mutation.
    control_snapshot = control_ref.get(transaction=transaction)
    if not getattr(control_snapshot, "exists", False):
        raise ValueError("beta admission control is unavailable")
    control_raw: object = control_snapshot.to_dict()
    control = _validate_beta_admission_control(control_raw)
    tag, _, build = _canonical_beta_tag(manifest["release_id"])
    if not control["promotion_enabled"]:
        raise ValueError("beta admission is disabled")
    if control["control_generation"] != control_generation:
        raise ValueError("beta admission generation changed")
    if control["latest_reserved_tag"] != tag or control["latest_reserved_build_number"] != build:
        raise ValueError("beta admission reservation does not match candidate")
    manifest_snapshot = manifest_ref.get(transaction=transaction)
    manifest_exists = getattr(manifest_snapshot, "exists", False)
    if manifest_exists:
        raw_existing: object = manifest_snapshot.to_dict()
        existing = normalize_release_manifest(
            cast(dict[str, Any], raw_existing) if isinstance(raw_existing, dict) else {}
        )
        if existing != manifest:
            raise ValueError("release_id already exists with different immutable metadata")
    pointer_snapshot = pointer_ref.get(transaction=transaction)
    raw_pointer: object = pointer_snapshot.to_dict() if getattr(pointer_snapshot, "exists", False) else {}
    current = cast(dict[str, Any], raw_pointer) if isinstance(raw_pointer, dict) else {}
    pointer = _build_pointer(
        current,
        manifest,
        transition="promote",
        platform="macos",
        channel="beta",
        release_id=manifest["release_id"],
        expected_generation=None,
    )
    if not manifest_exists:
        transaction.create(manifest_ref, manifest)
    if pointer is not current:
        transaction.set(pointer_ref, pointer)
        record_beta_move(transaction, client, pointer, manifest, "admission")
    return {"manifest": manifest, "pointer": pointer, "idempotent": manifest_exists and pointer is current}


def admit_qualified_beta_manifest(
    data: dict[str, Any], *, control_generation: int, firestore_client: Any = None
) -> dict[str, Any]:
    """Commit the narrow server-owned Beta transaction after admission succeeds."""
    manifest = normalize_release_manifest(data)
    client = firestore_client if firestore_client is not None else get_firestore_client()
    if type(control_generation) is not int or control_generation < 0:
        raise ValueError("beta admission generation is invalid")
    control_ref = _beta_admission_ref(client)
    pointer_ref = client.collection(CHANNELS_COLLECTION).document("macos-beta")
    manifest_ref = client.collection(MANIFESTS_COLLECTION).document(manifest["release_id"])
    return _admit_qualified_beta_transaction(
        client.transaction(), client, control_ref, pointer_ref, manifest_ref, manifest, control_generation
    )


# Public reuse surface for the dedicated Beta break-glass transaction. Keeping
# these aliases here preserves one pointer/admission implementation without
# requiring another module to import private names or duplicate safety logic.
parse_pointer_generation = _generation
validate_beta_admission_control = _validate_beta_admission_control
build_channel_pointer = _build_pointer
