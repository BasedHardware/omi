"""Staging audio, speech-profile discovery/decryption, and UTC audio manifest for ``dsar export``.

Owns optional batch-staging (``owners/{owner_key}/audio/`` and the two session audio folders) and
``speech-profiles/`` inclusion plus ``audio/audio_manifest.json`` generation for DSAR exports.
Upholds three constraints:
1. No import-time dependency on ``utils.encryption``, ``ENCRYPTION_SECRET``, or Prometheus
   collectors (every import but pure ``config`` stays lazy so lightweight CLI commands never load them).
2. Bounded Firestore reads: direct document reads (``get`` / ``get_all`` with ``field_paths``) for
   user, conversation, job, result, and artifact metadata; the bounded ``holds.held_deferred_deletes``
   tombstone scan runs only when ``legal_holds/{uid}`` exists.
3. Fail-safe deduplication against ``audio/chunks/``: a staging audio segment is skipped ONLY when
   ``job.state == "committed"``, ``job.recovery_state is None``, ``{ns}_results/{seg}.projection_state
   == "completed"``, and verified non-empty, decrypted/unencrypted non-``cap-held/`` chunks cover the
   entire ``[capture_at, capture_at + duration_seconds]`` span without interior gaps.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import struct
from datetime import datetime, timezone
from typing import Any

from config.batch_pipeline_retention import SESSION_AUDIO_FOLDERS

DEFAULT_STAGING_BUCKET = "based-hardware-batch-pipeline-staging"
STAGING_BUCKET_ENV = "BUCKET_BATCH_PIPELINE"
STAGING_NAMESPACES = ("batch_pipeline_prod", "batch_pipeline_dev")
DEFAULT_SPEECH_PROFILES_BUCKET = "speech-profiles"
SPEECH_PROFILES_BUCKET_ENV = "BUCKET_SPEECH_PROFILES"
SPEECH_PROFILE_EXTENSIONS = (".wav", ".opus", ".bin", ".enc")

BATCH_ARTIFACT_MAGIC = b"OMIBP1"
RECORD_MANIFEST_MAGIC = b"OMIRECORD1"
AUDIO_MANIFEST_SCHEMA_VERSION = "dsar_audio_manifest.v1"

# Matches both single-epoch (`1700000000.567.opus.enc`) and batch range
# (`1700000000.567-1700000055.890.batch.enc` or `1700000000-1700000055.batch.enc`) filenames.
_EPOCH_FILENAME_RE = re.compile(r"^(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?\.")
_PCM16_16KHZ_MONO_BYTES_PER_SECOND = 32000.0
_COVERAGE_TOLERANCE_SECONDS = 2.0
_GET_ALL_BATCH_SIZE = 200

_JOB_FIELD_PATHS = [
    "state",
    "recovery_state",
    "capture_at",
    "invalid_capture_at",
    "duration_seconds",
    "unit_kind",
    "conversation_id",
    "conversation_ids",
    "capture_source_conversation_id",
    "source_conversation_ids",
    "source_alias_fallback.prior_dependencies",
    "projection_binding.target_conversation_id",
    "privacy_generation",
    "shadow",
]
_RESULT_FIELD_PATHS = ["projection_state"]
_ARTIFACT_FIELD_PATHS = [
    "state",
    "capture_at",
    "duration_seconds",
    "conversation_ids",
    "source_conversation_ids",
    "privacy_generation",
    "kind",
]


def staging_bucket_name() -> str:
    return (os.getenv(STAGING_BUCKET_ENV) or "").strip() or DEFAULT_STAGING_BUCKET


def speech_profiles_bucket_name() -> str:
    return (os.getenv(SPEECH_PROFILES_BUCKET_ENV) or "").strip() or DEFAULT_SPEECH_PROFILES_BUCKET


def iso_utc(value: Any) -> str | None:
    """Format a datetime or Unix epoch float/int as an ISO-8601 UTC string ending in ``Z``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    if isinstance(value, (int, float)):
        if value <= 0:
            return None
        try:
            dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
        return dt.isoformat().replace("+00:00", "Z")
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            dt = datetime.fromisoformat(stripped.replace("Z", "+00:00"))
        except ValueError:
            return None
        dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    return None


def epoch_range_from_chunk_filename(blob_name: str) -> tuple[float, float | None] | None:
    """Extract ``(start_epoch, optional_end_epoch)`` from a chunk or batch-range object basename."""
    basename = blob_name.rsplit("/", 1)[-1]
    match = _EPOCH_FILENAME_RE.match(basename)
    if not match:
        return None
    try:
        start = float(match.group(1))
    except ValueError:
        return None
    if start <= 0:
        return None
    end: float | None = None
    if match.group(2) is not None:
        try:
            parsed_end = float(match.group(2))
            if parsed_end >= start:
                end = parsed_end
        except ValueError:
            end = None
    return start, end


def epoch_from_chunk_filename(blob_name: str) -> float | None:
    """Extract leading Unix epoch timestamp from a chunk object basename, if present."""
    parsed = epoch_range_from_chunk_filename(blob_name)
    return parsed[0] if parsed is not None else None


def is_cap_held_chunk(blob_name: str, uid: str) -> bool:
    return blob_name.startswith(f"chunks/{uid}/cap-held/")


def conversation_id_from_audio_path(blob_name: str, uid: str) -> str | None:
    """Extract the conversation/recording directory segment from a chunk, playback, or recording path."""
    if blob_name.startswith(f"{uid}/"):
        stem = blob_name[len(uid) + 1 :].rsplit("/", 1)[-1]
        return stem.rsplit(".", 1)[0] if "." in stem else stem
    for prefix in (f"chunks/{uid}/", f"playback/{uid}/"):
        if blob_name.startswith(prefix):
            rest = blob_name[len(prefix) :]
            parts = rest.split("/")
            if len(parts) < 2:
                return None
            if parts[0] == "cap-held":
                return parts[1] if len(parts) >= 3 else None
            return parts[0]
    return None


def exact_chunk_coverage_interval(
    blob_name: str,
    uid: str,
    *,
    decrypted_size: int | None = None,
    decrypted_header: bytes | None = None,
    stored_size: int | None = None,
) -> tuple[str, float, float] | None:
    """Compute a provable ``(conversation_id, start_epoch, end_epoch)`` interval for one exported chunk.

    Returns ``None`` whenever the chunk is under ``cap-held/``, lacks a valid conversation id or
    start epoch, or has an unknown duration (fail-safe: never guesses duration).
    """
    if not blob_name.startswith(f"chunks/{uid}/") or is_cap_held_chunk(blob_name, uid):
        return None
    cid = conversation_id_from_audio_path(blob_name, uid)
    if not cid:
        return None
    parsed = epoch_range_from_chunk_filename(blob_name)
    if parsed is None:
        return None
    start, filename_end = parsed
    end = filename_end

    # Exact duration from decrypted bytes when available (apply path).
    if decrypted_size is not None and decrypted_size > 0:
        if blob_name.endswith((".opus", ".opus.enc")):
            if decrypted_header is not None and len(decrypted_header) >= 8:
                _pkt_count, pcm_bytes = struct.unpack("<II", decrypted_header[:8])
                if pcm_bytes > 0:
                    pcm_end = start + (pcm_bytes / _PCM16_16KHZ_MONO_BYTES_PER_SECOND)
                    end = max(end, pcm_end) if end is not None else pcm_end
        elif blob_name.endswith((".bin", ".enc", ".batch.bin", ".batch.enc")):
            pcm_end = start + (decrypted_size / _PCM16_16KHZ_MONO_BYTES_PER_SECOND)
            end = max(end, pcm_end) if end is not None else pcm_end
    elif stored_size is not None and stored_size > 0 and blob_name.endswith((".bin", ".batch.bin")):
        # Unencrypted raw PCM on dry-run path.
        pcm_end = start + (stored_size / _PCM16_16KHZ_MONO_BYTES_PER_SECOND)
        end = max(end, pcm_end) if end is not None else pcm_end

    if end is None or end <= start:
        return None
    return cid, start, end


def _get_all_docs(
    firestore_client: Any,
    refs: list[Any],
    *,
    field_paths: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch documents by exact reference in bounded batches (zero queries)."""
    if not refs or firestore_client is None:
        return {}
    results: dict[str, dict[str, Any]] = {}
    get_all: Any = getattr(firestore_client, "get_all", None)
    for start in range(0, len(refs), _GET_ALL_BATCH_SIZE):
        batch = refs[start : start + _GET_ALL_BATCH_SIZE]
        if callable(get_all):
            snaps: Any = get_all(batch, field_paths=field_paths) if field_paths else get_all(batch)
        else:
            snaps = [ref.get(field_paths=field_paths) if field_paths else ref.get() for ref in batch]
        for snap in snaps:
            if getattr(snap, "exists", False):
                results[snap.id] = snap.to_dict() or {}
    return results


def fetch_account_metadata(firestore_client: Any, uid: str) -> dict[str, Any]:
    """Read non-content account timezone, protection level, and held-deferred-delete count."""
    meta: dict[str, Any] = {
        "time_zone": None,
        "data_protection_level": "enhanced",
        "held_deferred_deletes_count": 0,
    }
    if firestore_client is None or not hasattr(firestore_client, "document"):
        return meta
    user_snap = firestore_client.document(f"users/{uid}").get(field_paths=["time_zone", "data_protection_level"])
    if getattr(user_snap, "exists", False):
        data = user_snap.to_dict() or {}
        tz = data.get("time_zone")
        if isinstance(tz, str) and tz.strip():
            meta["time_zone"] = tz.strip()
        dpl = data.get("data_protection_level")
        if dpl in ("standard", "enhanced"):
            meta["data_protection_level"] = dpl
    # Only scan deleted_conversations when legal_holds/{uid} exists (remains present after release).
    hold_snap = firestore_client.document(f"legal_holds/{uid}").get(field_paths=["active"])
    if getattr(hold_snap, "exists", False) and hasattr(firestore_client, "collection"):
        from utils.support import holds

        deferred = holds.held_deferred_deletes(firestore_client, uid)
        meta["held_deferred_deletes_count"] = int(deferred.get("count", 0) or 0)
    return meta


def fetch_conversation_start_times(
    firestore_client: Any,
    uid: str,
    conversation_ids: set[str],
) -> dict[str, str]:
    """Direct-reference fetch of ``started_at`` (UTC ISO-8601) for a bounded set of conversation IDs."""
    if not conversation_ids or firestore_client is None or not hasattr(firestore_client, "collection"):
        return {}
    conv_col = firestore_client.collection(f"users/{uid}/conversations")
    refs = [conv_col.document(cid) for cid in sorted(conversation_ids)]
    docs = _get_all_docs(firestore_client, refs, field_paths=["started_at"])
    out: dict[str, str] = {}
    for cid, payload in docs.items():
        started = iso_utc(payload.get("started_at"))
        if started:
            out[cid] = started
    return out


def parse_staging_owner_audio_path(blob_name: str, owner_key: str) -> tuple[str, str, str] | None:
    """Return ``(namespace, segment_id, filename)`` for ``batch-pipeline/{ns}/owners/{ok}/audio/{seg}/{file}``."""
    for ns in STAGING_NAMESPACES:
        prefix = f"batch-pipeline/{ns}/owners/{owner_key}/audio/"
        if blob_name.startswith(prefix):
            rest = blob_name[len(prefix) :]
            parts = rest.split("/")
            if len(parts) == 2 and parts[0] and parts[1].endswith(".enc"):
                return ns, parts[0], parts[1]
    return None


def _session_audio_prefixes(namespace: str, owner_key: str) -> list[str]:
    return [f"batch-pipeline/{namespace}/{folder}/owners/{owner_key}/" for folder in SESSION_AUDIO_FOLDERS]


def parse_session_staging_audio_path(blob_name: str, owner_key: str) -> tuple[str, str] | None:
    """Return ``(namespace, segment_id)`` for ``{owner's session folder}/{seg}/audio`` in either folder."""
    for ns in STAGING_NAMESPACES:
        for prefix in _session_audio_prefixes(ns, owner_key):
            if blob_name.startswith(prefix):
                rest = blob_name[len(prefix) :]
                parts = rest.split("/")
                if len(parts) == 2 and parts[0] and parts[1] == "audio":
                    return ns, parts[0]
    return None


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged: list[tuple[float, float]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end + _COVERAGE_TOLERANCE_SECONDS:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def build_chunk_coverage_index(
    intervals: list[tuple[str, float, float]],
) -> dict[str, list[tuple[float, float]]]:
    """Merge verified exported chunk intervals per conversation id."""
    by_cid: dict[str, list[tuple[float, float]]] = {}
    for cid, start, end in intervals:
        by_cid.setdefault(cid, []).append((start, end))
    return {cid: _merge_intervals(spans) for cid, spans in by_cid.items()}


def chunk_coverage_from_blobs(blobs: list[Any], uid: str) -> dict[str, list[tuple[float, float]]]:
    """Build conservative dry-run coverage intervals from blob filenames/unencrypted sizes (no downloads)."""
    intervals: list[tuple[str, float, float]] = []
    for blob in blobs:
        size = int(getattr(blob, "size", 0) or 0)
        entry = exact_chunk_coverage_interval(blob.name, uid, stored_size=size)
        if entry is not None:
            intervals.append(entry)
    return build_chunk_coverage_index(intervals)


def _to_float_epoch(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return dt.timestamp()
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    return None


def _span_fully_covered(
    capture_at: float,
    duration_seconds: float,
    merged_spans: list[tuple[float, float]],
) -> bool:
    """True iff one contiguous merged interval covers ``[capture_at, capture_at + duration_seconds]``."""
    capture_end = capture_at + duration_seconds
    for start, end in merged_spans:
        if start - _COVERAGE_TOLERANCE_SECONDS <= capture_at and capture_end <= end + _COVERAGE_TOLERANCE_SECONDS:
            return True
    return False


def _is_provably_duplicated_in_chunks(
    job: dict[str, Any] | None,
    result_doc: dict[str, Any] | None,
    coverage_by_cid: dict[str, list[tuple[float, float]]],
) -> bool:
    """Fail-safe deduplication: skip ONLY when committed, projection completed, and full span covered."""
    if not job or job.get("state") != "committed" or job.get("recovery_state") is not None:
        return False
    if not result_doc or result_doc.get("projection_state") != "completed":
        return False
    capture_at = _to_float_epoch(job.get("capture_at"))
    raw_dur = job.get("duration_seconds")
    if capture_at is None or not isinstance(raw_dur, (int, float)) or isinstance(raw_dur, bool) or raw_dur <= 0:
        return False
    duration = float(raw_dur)

    cids: list[str] = []
    primary = job.get("conversation_id")
    if isinstance(primary, str) and primary:
        cids.append(primary)
    for cid in job.get("conversation_ids") or ():
        if isinstance(cid, str) and cid and cid not in cids:
            cids.append(cid)
    if not cids:
        return False
    for cid in cids:
        spans = coverage_by_cid.get(cid)
        if spans and _span_fully_covered(capture_at, duration, spans):
            return True
    return False


def select_staging_audio(
    storage_client: Any,
    firestore_client: Any,
    uid: str,
    exported_chunk_blobs: list[Any],
    *,
    chunk_coverage: dict[str, list[tuple[float, float]]] | None = None,
) -> dict[str, Any]:
    """List and classify sole-copy staging audio and session audio of both folders for one account."""
    from database.batch_pipeline_privacy import privacy_owner_key
    from database.batch_pipeline_staging import artifact_id as batch_artifact_id

    owner_key = privacy_owner_key(uid)
    bucket_name = staging_bucket_name()
    bucket = storage_client.bucket(bucket_name)
    coverage_by_cid = (
        chunk_coverage if chunk_coverage is not None else chunk_coverage_from_blobs(exported_chunk_blobs, uid)
    )

    owners_candidates: list[tuple[str, str, str, Any]] = []
    session_by_chunk: dict[tuple[str, str], dict[str, Any]] = {}

    for ns in STAGING_NAMESPACES:
        audio_prefix = f"batch-pipeline/{ns}/owners/{owner_key}/audio/"
        for blob in storage_client.list_blobs(bucket, prefix=audio_prefix):
            parsed = parse_staging_owner_audio_path(blob.name, owner_key)
            if parsed is not None:
                owners_candidates.append((*parsed, blob))

        for ss_prefix in _session_audio_prefixes(ns, owner_key):
            for blob in storage_client.list_blobs(bucket, prefix=ss_prefix):
                parsed_ss = parse_session_staging_audio_path(blob.name, owner_key)
                if parsed_ss is not None:
                    ss_ns, seg_id = parsed_ss
                    # The key comes from the sound itself, so a chunk in both folders is one sound. The later
                    # folder's copy replaces the first, which goes by age or at the end of a move.
                    session_by_chunk[parsed_ss] = {
                        "kind": "session_staging",
                        "namespace": ss_ns,
                        "segment_id": seg_id,
                        "blob": blob,
                        "job": None,
                        "artifact": None,
                    }

    jobs_by_ns: dict[str, dict[str, dict[str, Any]]] = {}
    results_by_ns: dict[str, dict[str, dict[str, Any]]] = {}
    artifacts_by_ns_uri: dict[tuple[str, str], dict[str, Any]] = {}
    if firestore_client is not None and hasattr(firestore_client, "collection"):
        segs_by_ns: dict[str, set[str]] = {}
        for ns, seg_id, _, _ in owners_candidates:
            segs_by_ns.setdefault(ns, set()).add(seg_id)
        for ns, seg_ids in segs_by_ns.items():
            jobs_col = firestore_client.collection(f"{ns}_jobs")
            job_refs = [jobs_col.document(seg_id) for seg_id in sorted(seg_ids)]
            jobs_by_ns[ns] = _get_all_docs(firestore_client, job_refs, field_paths=_JOB_FIELD_PATHS)

            committed_segs = sorted(
                seg_id
                for seg_id, job in jobs_by_ns[ns].items()
                if job.get("state") == "committed" and job.get("recovery_state") is None
            )
            if committed_segs:
                res_col = firestore_client.collection(f"{ns}_results")
                res_refs = [res_col.document(seg_id) for seg_id in committed_segs]
                results_by_ns[ns] = _get_all_docs(firestore_client, res_refs, field_paths=_RESULT_FIELD_PATHS)

    # Filter out provably duplicated committed+completed segments before fetching artifact docs.
    surviving_candidates: list[tuple[str, str, str, Any, dict[str, Any] | None]] = []
    deduped_count = 0
    for ns, seg_id, filename, blob in sorted(owners_candidates, key=lambda row: row[3].name):
        job = jobs_by_ns.get(ns, {}).get(seg_id)
        result_doc = results_by_ns.get(ns, {}).get(seg_id)
        if _is_provably_duplicated_in_chunks(job, result_doc, coverage_by_cid):
            deduped_count += 1
            continue
        surviving_candidates.append((ns, seg_id, filename, blob, job))

    # Fetch field-masked artifact docs for ALL surviving candidates (covers orphaned artifacts,
    # promoted/repaired jobs, or privacy_generation differences between job and stored blob).
    if firestore_client is not None and hasattr(firestore_client, "collection") and surviving_candidates:
        art_refs_by_ns: dict[str, list[tuple[str, str, Any]]] = {}
        for ns, seg_id, _, blob, _ in surviving_candidates:
            gs_uri = f"gs://{bucket_name}/{blob.name}"
            aid = batch_artifact_id(seg_id, gs_uri)
            arts_col = firestore_client.collection(f"{ns}_artifacts")
            art_refs_by_ns.setdefault(ns, []).append((gs_uri, aid, arts_col.document(aid)))
        for ns, items in art_refs_by_ns.items():
            docs = _get_all_docs(firestore_client, [ref for _, _, ref in items], field_paths=_ARTIFACT_FIELD_PATHS)
            for gs_uri, aid, _ in items:
                if aid in docs:
                    artifacts_by_ns_uri[(ns, gs_uri)] = docs[aid]

    staging_items: list[dict[str, Any]] = []
    for ns, seg_id, filename, blob, job in surviving_candidates:
        gs_uri = f"gs://{bucket_name}/{blob.name}"
        artifact = artifacts_by_ns_uri.get((ns, gs_uri))
        staging_items.append(
            {
                "kind": "staging",
                "namespace": ns,
                "segment_id": seg_id,
                "filename": filename,
                "blob": blob,
                "job": job,
                "artifact": artifact,
            }
        )

    session_items = sorted(session_by_chunk.values(), key=lambda item: item["blob"].name)
    return {
        "staging_items": staging_items,
        "session_staging_items": session_items,
        "deduped_count": deduped_count,
    }


def select_speech_profile_blobs(storage_client: Any, uid: str) -> list[Any]:
    """List speech-profile audio blobs under ``{uid}/`` in the speech-profiles bucket."""
    bucket = storage_client.bucket(speech_profiles_bucket_name())
    selected: list[Any] = []
    for blob in storage_client.list_blobs(bucket, prefix=f"{uid}/"):
        if blob.name.endswith(SPEECH_PROFILE_EXTENSIONS):
            selected.append(blob)
    selected.sort(key=lambda blob: blob.name)
    return selected


def speech_profile_member_name(blob_name: str, uid: str, *, decrypted: bool) -> str:
    rest = blob_name[len(f"{uid}/") :] if blob_name.startswith(f"{uid}/") else blob_name
    if decrypted and rest.endswith(".enc"):
        rest = rest[:-4] + ".bin"
    if rest == "speech_profile.wav":
        return "audio/speech_profile.wav"
    return f"audio/speech_profile/{rest}"


def _derive_owner_key(uid: str) -> bytes:
    from utils.encryption import derive_key

    return derive_key(uid)


def _numeric_json_variants(raw: Any, *, allow_zero: bool = False) -> list[int | float]:
    """Return exact Firestore numeric representation first, plus int/float alternate if integral."""
    if isinstance(raw, bool) or raw is None:
        return []
    if isinstance(raw, int):
        if raw < 0 or (raw == 0 and not allow_zero):
            return []
        return [raw, float(raw)]
    if isinstance(raw, float):
        if raw < 0.0 or (raw == 0.0 and not allow_zero):
            return []
        if raw.is_integer():
            return [raw, int(raw)]
        return [raw]
    epoch = _to_float_epoch(raw)
    if epoch is None:
        return []
    return [epoch, int(epoch)] if epoch.is_integer() else [epoch]


def _append_unique(items: list[Any], value: Any) -> None:
    if value not in items:
        items.append(value)


def _staging_aad_candidates(
    *,
    uid: str,
    namespace: str,
    segment_id: str,
    job: dict[str, Any] | None,
    artifact: dict[str, Any] | None,
    preferred_protection: str,
) -> list[bytes]:
    """Construct exact ``ArtifactStore._aad`` candidates for decrypting an ``owners/audio/*.enc`` blob."""
    capture_variants: list[int | float] = []
    duration_variants: list[int | float] = []
    for source in (job, artifact):
        if not source:
            continue
        for field in ("capture_at", "invalid_capture_at"):
            for val in _numeric_json_variants(source.get(field), allow_zero=True):
                _append_unique(capture_variants, val)
        for val in _numeric_json_variants(source.get("duration_seconds"), allow_zero=False):
            _append_unique(duration_variants, val)

    # Support stage_record_plan continuation blobs (record_partial.seed_for uses capture_at=0, duration_seconds=1)
    # so they decrypt and are cleanly skipped as internal plans instead of flagged as undecryptable audio.
    if not capture_variants or all(v == 0 for v in capture_variants):
        _append_unique(capture_variants, 0)
        _append_unique(duration_variants, 1)
    if not capture_variants or not duration_variants:
        return []

    privacy_gens: list[int] = []
    for source in (job, artifact):
        if source and source.get("privacy_generation") is not None:
            gen = int(source["privacy_generation"])
            if gen >= 0:
                _append_unique(privacy_gens, gen)
    if not privacy_gens:
        privacy_gens = [0]

    if job and job.get("unit_kind") in ("conversation", "capture_span"):
        unit_kinds = [job["unit_kind"]]
        other = "capture_span" if job["unit_kind"] == "conversation" else "conversation"
        if artifact is not None:
            unit_kinds.append(other)
    else:
        unit_kinds = ["conversation", "capture_span"]

    if job and "shadow" in job:
        shadows = [bool(job["shadow"])]
    else:
        shadows = [False, True]

    conv_candidates: list[str | None] = []
    if job and "conversation_id" in job:
        _append_unique(conv_candidates, job.get("conversation_id"))
    if artifact:
        art_cids = artifact.get("conversation_ids") or []
        if isinstance(art_cids, list):
            for cid in art_cids[:5]:
                if isinstance(cid, str):
                    _append_unique(conv_candidates, cid)
    _append_unique(conv_candidates, None)

    protections = [preferred_protection, "standard" if preferred_protection == "enhanced" else "enhanced"]
    candidates: list[bytes] = []
    seen: set[bytes] = set()
    for protection in protections:
        for privacy_gen in privacy_gens:
            for conv_id in conv_candidates:
                for unit_kind in unit_kinds:
                    for shadow in shadows:
                        for capture_at in capture_variants:
                            for duration in duration_variants:
                                identity: dict[str, Any] = {
                                    "version": 1,
                                    "namespace": namespace,
                                    "owner_id": uid,
                                    "segment_id": segment_id,
                                    "capture_at": capture_at,
                                    "duration_seconds": duration,
                                    "unit_kind": unit_kind,
                                    "conversation_id": conv_id,
                                    "kind": "audio",
                                    "protection": protection,
                                    "privacy_generation": privacy_gen,
                                    "audio_uri": "",
                                }
                                if shadow:
                                    identity["shadow"] = True
                                encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
                                if encoded not in seen:
                                    seen.add(encoded)
                                    candidates.append(encoded)
    return candidates


def decrypt_staging_owner_audio(
    sealed: bytes,
    *,
    uid: str,
    namespace: str,
    segment_id: str,
    job: dict[str, Any] | None,
    artifact: dict[str, Any] | None,
    preferred_protection: str = "enhanced",
) -> bytes:
    """Decrypt an ``OMIBP1`` AES-GCM staging audio artifact using its exact AAD contract."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not sealed.startswith(BATCH_ARTIFACT_MAGIC) or len(sealed) <= len(BATCH_ARTIFACT_MAGIC) + 28:
        raise ValueError("invalid batch artifact envelope")
    offset = len(BATCH_ARTIFACT_MAGIC)
    nonce = sealed[offset : offset + 12]
    ciphertext = sealed[offset + 12 :]
    aesgcm = AESGCM(_derive_owner_key(uid))
    candidates = _staging_aad_candidates(
        uid=uid,
        namespace=namespace,
        segment_id=segment_id,
        job=job,
        artifact=artifact,
        preferred_protection=preferred_protection,
    )
    if not candidates:
        raise ValueError("missing batch artifact AAD metadata")
    last_error: Exception | None = None
    for aad in candidates:
        try:
            return aesgcm.decrypt(nonce, ciphertext, aad)
        except Exception as exc:  # noqa: BLE001 - try fallback protection/conversation candidate
            last_error = exc
    assert last_error is not None
    raise last_error


def decrypt_session_staging_audio(sealed: bytes, *, uid: str, segment_id: str) -> bytes:
    """Decrypt a Go-batch session ``audio`` object of either folder per ``session_objects.py``."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    raw = base64.b64decode(sealed, validate=True)
    if len(raw) <= 28:
        raise ValueError("session staging ciphertext too short")
    opened = AESGCM(_derive_owner_key(uid)).decrypt(raw[:12], raw[12:], None)
    binding = f"audio:{segment_id}:".encode()
    if not opened.startswith(binding):
        raise ValueError("session staging audio binding mismatch")
    return opened[len(binding) :]


def staging_payload_extension(payload: bytes) -> str:
    if payload.startswith(b"RIFF") and payload[8:12] == b"WAVE":
        return ".wav"
    return ".bin"


def unpack_staging_payload(payload: bytes) -> tuple[str, list[tuple[str, bytes]]]:
    """Classify a decrypted ``owners/.../audio/*.enc`` payload so internal JSON/manifests never leak.

    Returns ``(kind, parts)`` where ``kind`` is:
    - ``"manifest"``: internal retained-source manifest (``OMIRECORD1``) or ``stage_record_plan``
      continuation JSON — skip completely (never audio, contains internal GCS URIs).
    - ``"coalesced"``: ``upload_coalescing`` JSON wrapper — strip ``arguments`` completely and return
      only the base64-decoded audio file bytes as ``[(ext, audio_bytes), ...]``.
    - ``"audio"``: raw audio bytes (WAV or PCM/binary) as ``[(ext, payload)]``.
    """
    if payload.startswith(b"RIFF") and payload[8:12] == b"WAVE":
        return "audio", [(".wav", payload)]
    if payload.startswith(RECORD_MANIFEST_MAGIC):
        return "manifest", []
    if not payload.lstrip().startswith(b"{"):
        return "audio", [(".bin", payload)]
    try:
        parsed = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        # Ordinary binary audio can start with a brace. Never emit a recognizable
        # truncated wrapper as raw audio with its internal arguments.
        if b'"files"' in payload or b'"arguments"' in payload:
            raise ValueError("Incomplete staging wrapper") from None
        return "audio", [(".bin", payload)]
    if "files" not in parsed and "arguments" not in parsed and "fingerprint" in parsed and "units" in parsed:
        return "manifest", []
    # upload_coalescing._pack writes one body per file. Do not return a subset
    # or mistake an empty/undecodable wrapper for a non-audio continuation.
    files = parsed.get("files")
    if not isinstance(files, list) or not files or not isinstance(parsed.get("arguments"), dict):
        raise ValueError("Invalid staging wrapper")
    extracted: list[tuple[str, bytes]] = []
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("body"), str):
            raise ValueError("Invalid staging file")
        try:
            raw = base64.b64decode(item["body"], validate=True)
        except (ValueError, binascii.Error):
            raise ValueError("Invalid staging file encoding") from None
        if not raw or ("sha256" in item and item["sha256"] != hashlib.sha256(raw).hexdigest()):
            raise ValueError("Empty or inconsistent staging file")
        ext = staging_payload_extension(raw)
        if ext == ".bin" and str(item.get("name") or "").endswith(".opus"):
            ext = ".opus"
        extracted.append((ext, raw))
    return "coalesced", extracted


def build_audio_manifest_entry(
    *,
    archive_path: str,
    category: str,
    blob: Any,
    uid: str,
    size_bytes: int,
    sha256_hex: str,
    decrypted: bool,
    conversation_id: str | None = None,
    job: dict[str, Any] | None = None,
    artifact: dict[str, Any] | None = None,
    conversation_starts: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build one manifest entry mapping an exported audio path to its authoritative UTC timestamp."""
    gcs_created = iso_utc(getattr(blob, "time_created", None))
    captured_at: str | None = None
    timestamp_source = "gcs_object_created_at"
    duration_seconds: float | None = None

    if category == "staging":
        meta = job if (job and job.get("capture_at") is not None) else artifact
        if meta:
            captured_at = iso_utc(meta.get("capture_at"))
            if captured_at:
                timestamp_source = (
                    "batch_job_capture_at"
                    if (job and job.get("capture_at") is not None)
                    else "batch_artifact_capture_at"
                )
            dur = meta.get("duration_seconds")
            if isinstance(dur, (int, float)) and not isinstance(dur, bool):
                duration_seconds = float(dur)
            if not conversation_id:
                if job and isinstance(job.get("conversation_id"), str):
                    conversation_id = job["conversation_id"]
                elif artifact and isinstance(artifact.get("conversation_ids"), list) and artifact["conversation_ids"]:
                    conversation_id = str(artifact["conversation_ids"][0])
    elif category == "chunk":
        if not conversation_id:
            conversation_id = conversation_id_from_audio_path(blob.name, uid)
        epoch = epoch_from_chunk_filename(blob.name)
        if epoch is not None:
            captured_at = iso_utc(epoch)
            if captured_at:
                timestamp_source = "chunk_filename_epoch"
        if captured_at is None and conversation_id and conversation_starts and conversation_id in conversation_starts:
            captured_at = conversation_starts[conversation_id]
            timestamp_source = "conversation_started_at"
    elif category in ("playback", "recording"):
        if not conversation_id:
            conversation_id = conversation_id_from_audio_path(blob.name, uid)
        if conversation_id and conversation_starts and conversation_id in conversation_starts:
            captured_at = conversation_starts[conversation_id]
            timestamp_source = "conversation_started_at"

    if captured_at is None:
        captured_at = gcs_created
        timestamp_source = "gcs_object_created_at" if gcs_created else "unavailable"

    return {
        "archive_path": archive_path,
        "category": category,
        "captured_at_utc": captured_at,
        "timestamp_source": timestamp_source,
        "gcs_created_at_utc": gcs_created,
        "conversation_id": conversation_id,
        "duration_seconds": duration_seconds,
        "size_bytes": size_bytes,
        "sha256": sha256_hex,
        "decrypted": decrypted,
    }


def serialize_audio_manifest(
    *,
    generated_at: datetime,
    account_time_zone: str | None,
    entries: list[dict[str, Any]],
) -> bytes:
    gen_utc = (
        generated_at.replace(tzinfo=timezone.utc)
        if generated_at.tzinfo is None
        else generated_at.astimezone(timezone.utc)
    )
    payload = {
        "schema_version": AUDIO_MANIFEST_SCHEMA_VERSION,
        "generated_at_utc": gen_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "account_time_zone": account_time_zone,
        "total_files": len(entries),
        "entries": sorted(entries, key=lambda item: item["archive_path"]),
    }
    return (json.dumps(payload, indent=2, sort_keys=False) + "\n").encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
