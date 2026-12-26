"""``dsar export``: an operator-side GDPR Article 15 data copy for one account.

    scripts/support/ops.py ... dsar export UID --approval NOTE_ID [--audio/--no-audio] [--url-days 7] [--apply]

The JSON body is produced by the same code path as the in-app "Export All Data"
(``GET /v1/users/export`` -> ``services.users.data_export.iter_user_data_export``),
so the operator copy contains exactly what the owner would download. With
``--audio`` the account's retained audio objects under ``chunks/{uid}/`` and
``playback/{uid}/`` in the private-cloud-sync bucket are added; encrypted chunk
objects are decrypted one object at a time with ``utils.encryption`` and kept in
their stored codec.

Without ``--apply`` the command is a dry run: it builds the export locally to
count sections and lists audio objects, and writes nothing to GCS. With
``--apply`` it streams a zip to a local temp file, uploads it to
``gs://based-hardware-privacy-exports/{ticket}/{uid[:6]}-{UTC}.zip`` with
``if_generation_match=0`` and returns a V4 signed GET URL signed through IAM
``signBlob`` with the operator's credentials (never a JSON key).

The export chain reads through the process's default Firestore clients. Before
any read (dry run or apply) the command verifies that the default, customer and
data-plane clients all target the production customer database
(``based-hardware`` / a ``PROD_NAMED_DATABASES`` name such as ``omi-uc1``). Under
operator credentials whose ADC project is ``based-hardware-dev`` the export
would otherwise read an unrelated database and hand the customer an empty or
wrong copy; it refuses instead.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from typing import IO, Any, Iterable, Iterator

import google.auth
from google.auth.transport import requests as google_auth_requests
from google.cloud import storage

from config.record_wal_storage import canonical_regional_bucket, private_archive_bucket
from database import support_actions
from database._client import get_customer_firestore_client, get_data_plane_firestore_client, get_firestore_client
from database.audio_timeline import get_extension_for_path
from database.support_actions import ActionContext, ActionRecord
from services.users.export_audio import AUDIO_REASONS, ExportAudio
from utils.staging_fence import PROD_FIRESTORE_PROJECT, PROD_NAMED_DATABASES
from utils.support import dsar_coverage, dsar_export_audio, dsar_parts

EXPORT_BUCKET = "based-hardware-privacy-exports"
# Keep in sync with the production backend and plugins target in prod.overlay.yaml.
PROD_REDIS_DB_HOST = "redis-13151.c1.us-central1-2.gce.redns.redis-cloud.com"
PROD_REDIS_DB_PORT = "13151"
MAX_URL_DAYS = 7
DEFAULT_URL_DAYS = 7
MAX_README_NOTE_CHARS = 2000
UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024
UPLOAD_TIMEOUT_SECONDS = 300
AUDIO_PREFIXES = ("chunks", "playback")
# Live-capture custody copies: {prefix}/{uid}/{conversation_id or "unlinked"}/...
CUSTODY_AUDIO_PREFIXES = ("raw-live", "audio-outbox")
CHUNK_EXTENSIONS = (".batch.enc", ".batch.bin", ".opus.enc", ".opus", ".enc", ".bin")
PLAYBACK_EXTENSIONS = (".mp3",)
# Conversation recordings: {uid}/{conversation_id}.wav in BUCKET_MEMORIES_RECORDINGS.
DEFAULT_MEMORIES_RECORDINGS_BUCKET = "memories-recordings"
RECORDING_EXTENSIONS = (".wav",)
# Encrypted stored extension -> extension of the decrypted bytes (same codec as
# the unencrypted variant the pipeline writes).
_DECRYPTED_SUFFIX = {"batch.enc": ".batch.bin", "opus.enc": ".opus", "enc": ".bin"}
_SUMMARY_SECTIONS = ("conversations", "memories", "chat_messages", "action_items", "people")
_SINGLE_RECORD_SECTIONS = frozenset({"profile"})
_COPY_CHUNK = 1024 * 1024
_TICKET_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"


class DsarExportError(RuntimeError):
    """The export request is invalid or could not be completed safely."""


class _IncompleteAccount(DsarExportError):
    def __init__(self, audio: ExportAudio):
        super().__init__("Account JSON incomplete")
        self.counts = audio.audit()


# --- seams (tests patch these with patch.object) -----------------------------


def _credentials() -> Any:
    """Operator ADC with the cloud-platform scope (needed for IAM signBlob)."""

    credentials, _project = google.auth.default(scopes=[_CLOUD_PLATFORM_SCOPE])
    return credentials


def _storage_client() -> Any:
    return storage.Client(credentials=_credentials())


def _export_chunks(
    uid: str, *, audio: ExportAudio | None = None, recheck: bool = False, streaming: bool = False
) -> Iterator[str]:
    """Share in-app visibility rules with both the API and the private preparation job."""

    # Imported here: the data-export chain imports utils.encryption, which needs
    # ENCRYPTION_SECRET at import time. Other operator commands must not need it.
    from services.users.data_export import (
        iter_user_data_export,
        iter_user_data_export_streaming,
        recheck_audio_visibility,
    )
    from utils.other.portability_read import PortabilityReadContext

    if recheck:
        assert audio is not None
        return recheck_audio_visibility(uid, audio)
    factory = iter_user_data_export_streaming if streaming else iter_user_data_export
    return factory(uid, audio=audio, read_context=PortabilityReadContext())


def _decrypt_audio(data: bytes, uid: str) -> bytes:
    from utils import encryption

    return encryption.decrypt_audio_file(data, uid)


def _account_metadata(firestore_client: Any, uid: str) -> dict[str, Any]:
    return dsar_export_audio.fetch_account_metadata(firestore_client, uid)


def _conversation_start_times(firestore_client: Any, uid: str, conversation_ids: set[str]) -> dict[str, str]:
    return dsar_export_audio.fetch_conversation_start_times(firestore_client, uid, conversation_ids)


def _staging_audio_selection(
    storage_client: Any,
    firestore_client: Any,
    uid: str,
    exported_chunk_blobs: list[Any],
    *,
    chunk_coverage: dict[str, list[tuple[float, float]]] | None = None,
) -> dict[str, Any]:
    return dsar_export_audio.select_staging_audio(
        storage_client,
        firestore_client,
        uid,
        exported_chunk_blobs,
        chunk_coverage=chunk_coverage,
    )


def _speech_profile_blobs(storage_client: Any, uid: str) -> list[Any]:
    return dsar_export_audio.select_speech_profile_blobs(storage_client, uid)


def _decrypt_staging_owner_audio(
    sealed: bytes,
    *,
    uid: str,
    namespace: str,
    segment_id: str,
    job: dict[str, Any] | None,
    artifact: dict[str, Any] | None,
    preferred_protection: str = "enhanced",
) -> bytes:
    return dsar_export_audio.decrypt_staging_owner_audio(
        sealed,
        uid=uid,
        namespace=namespace,
        segment_id=segment_id,
        job=job,
        artifact=artifact,
        preferred_protection=preferred_protection,
    )


def _decrypt_session_staging_audio(sealed: bytes, *, uid: str, segment_id: str) -> bytes:
    return dsar_export_audio.decrypt_session_staging_audio(sealed, uid=uid, segment_id=segment_id)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _export_firestore_clients() -> dict[str, Any]:
    """The Firestore clients the in-app export chain reads through."""

    return {
        "default": get_firestore_client(),
        "customer": get_customer_firestore_client(),
        "data_plane": get_data_plane_firestore_client(),
    }


def _resolve_customer_data_plane() -> tuple[dict[str, str], Any]:
    """Verify export clients target production Firestore and shared Redis; return targets and data-plane client."""

    try:
        clients = _export_firestore_clients()
    except Exception as exc:  # noqa: BLE001 - an unresolvable client is a refusal, not a partial export
        raise DsarExportError(f"the customer data plane could not be resolved ({type(exc).__name__})") from None
    targets = {}
    for name, client in clients.items():
        project = getattr(client, "project", None)
        database = getattr(client, "_database", None)
        if project != PROD_FIRESTORE_PROJECT or database not in PROD_NAMED_DATABASES:
            raise DsarExportError(
                f"the {name} Firestore client targets {project}/{database}, not the customer data plane "
                f"({PROD_FIRESTORE_PROJECT}/{'|'.join(sorted(PROD_NAMED_DATABASES))}); set GOOGLE_CLOUD_PROJECT, "
                "OMI_CUSTOMER_DATA_PROJECT, OMI_FIRESTORE_DATA_PLANE_PROJECT and FIRESTORE_DATABASE_ID"
            )
        targets[name] = f"{project}/{database}"
    redis_host = os.getenv("REDIS_DB_HOST", "").strip().lower().rstrip(".")
    redis_port = os.getenv("REDIS_DB_PORT", "").strip()
    redis_password = os.getenv("REDIS_DB_PASSWORD", "")
    if redis_host != PROD_REDIS_DB_HOST or redis_port != PROD_REDIS_DB_PORT or not redis_password:
        raise DsarExportError(
            "REDIS_DB_HOST/REDIS_DB_PORT must target production plugins Redis and REDIS_DB_PASSWORD must be set; "
            "load REDIS_DB_* from the production operator environment"
        )
    data_plane_client = clients.get("data_plane") or clients.get("customer") or clients.get("default")
    return targets, data_plane_client


def assert_customer_data_plane() -> dict[str, str]:
    """Refuse unless export clients target production Firestore and shared Redis."""

    targets, _ = _resolve_customer_data_plane()
    return targets


# --- CLI ---------------------------------------------------------------------


def _url_days(value: str) -> int:
    try:
        days = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("--url-days must be an integer") from exc
    if not 1 <= days <= MAX_URL_DAYS:
        raise argparse.ArgumentTypeError(f"--url-days must be between 1 and {MAX_URL_DAYS}")
    return days


def register(groups: Any) -> None:
    group = groups.add_parser("dsar", help="data subject access requests (GDPR Article 15)")
    commands = group.add_subparsers(dest="dsar_command", required=True)
    export_parser = commands.add_parser("export", help="build and upload a data copy for one account")
    export_parser.add_argument("uid")
    export_parser.add_argument(
        "--approval", required=True, help="reference to the recorded approval (Intercom note id)"
    )
    export_parser.add_argument(
        "--audio",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="include retained audio objects (default: on)",
    )
    export_parser.add_argument(
        "--include-staging-audio",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="include eligible batch-staging audio (requires --audio; default: off)",
    )
    export_parser.add_argument(
        "--include-speech-profile",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="include voiceprint speech-profile audio if present (requires --audio; default: off)",
    )
    export_parser.add_argument(
        "--readme-note",
        default=None,
        help=f"optional operator note appended to README.txt (max {MAX_README_NOTE_CHARS} characters)",
    )
    export_parser.add_argument(
        "--workdir",
        default=None,
        help="existing local directory for temporary archive spooling (default: system temp directory)",
    )
    export_parser.add_argument(
        "--url-days", type=_url_days, default=DEFAULT_URL_DAYS, help=f"signed URL lifetime, 1-{MAX_URL_DAYS} days"
    )
    export_parser.set_defaults(action="export", handler=export)


# --- section counting ----------------------------------------------------------


class SectionCounter:
    """Count top-level export sections from a JSON text stream in O(depth) memory.

    A top-level array counts its elements; a top-level object whose values are
    arrays (``task_data``, ``jit_data``...) counts each array; any other
    top-level object counts as one record. Scalars (``export_complete``) are
    not sections.
    """

    def __init__(self) -> None:
        self.audio = ExportAudio()
        self.counts: dict[str, Any] = {}
        self._stack: list[str] = []
        self._expect_key: list[bool] = []
        self._expect_value: list[bool] = []
        self._in_string = False
        self._escape = False
        self._key_buf: list[str] | None = None
        self._keys: list[str | None] = [None, None]

    def feed(self, text: str) -> None:
        for ch in text:
            if self._in_string:
                if self._escape:
                    self._escape = False
                    if self._key_buf is not None:
                        self._key_buf.append(ch)
                elif ch == "\\":
                    self._escape = True
                elif ch == '"':
                    self._in_string = False
                    if self._key_buf is not None:
                        self._keys[len(self._stack) - 1] = "".join(self._key_buf)
                        self._key_buf = None
                elif self._key_buf is not None:
                    self._key_buf.append(ch)
                continue
            if ch in " \t\r\n":
                continue
            depth = len(self._stack)
            if depth and self._stack[-1] == "{" and self._expect_key[-1]:
                if ch == '"':
                    self._in_string = True
                    self._expect_key[-1] = False
                    self._key_buf = [] if depth <= 2 else None
                # '}' closing an empty object falls through below.
                if ch != "}":
                    continue
            if ch == ":":
                self._expect_value[-1] = True
                continue
            if ch == ",":
                if self._stack[-1] == "{":
                    self._expect_key[-1] = True
                else:
                    self._expect_value[-1] = True
                continue
            if ch in "}]":
                self._stack.pop()
                self._expect_key.pop()
                self._expect_value.pop()
                continue
            # A value starts here.
            if depth and self._expect_value[-1]:
                self._expect_value[-1] = False
                self._on_value(ch)
            if ch == '"':
                self._in_string = True
            elif ch in "{[":
                self._stack.append(ch)
                self._expect_key.append(ch == "{")
                self._expect_value.append(ch == "[")

    def _on_value(self, ch: str) -> None:
        stack, keys = self._stack, self._keys
        if stack == ["{"]:
            key = keys[0]
            if key is None:
                return
            if ch == "[":
                self.counts[key] = 0
            elif ch == "{":
                self.counts[key] = 1
        elif stack == ["{", "["]:
            if keys[0] is not None:
                self.counts[keys[0]] = self.counts.get(keys[0], 0) + 1
        elif stack == ["{", "{"]:
            top, sub = keys[0], keys[1]
            # A single-record section (the profile) may hold arrays of its own; it stays one record.
            if top is not None and sub is not None and ch == "[" and top not in _SINGLE_RECORD_SECTIONS:
                section = self.counts.get(top)
                if not isinstance(section, dict):
                    section = {}
                    self.counts[top] = section
                section[sub] = 0
        elif stack == ["{", "{", "["]:
            top, sub = keys[0], keys[1]
            section = self.counts.get(top) if top is not None else None
            if isinstance(section, dict) and sub in section:
                section[sub] += 1


def _section_totals(counts: dict[str, Any]) -> dict[str, int]:
    """Flatten nested section counts to one integer per top-level section."""

    return {key: sum(value.values()) if isinstance(value, dict) else int(value) for key, value in counts.items()}


# --- audio ---------------------------------------------------------------------


def _audio_blobs(client: Any, uid: str) -> list[Any]:
    bucket = client.bucket(private_archive_bucket())
    selected: list[Any] = []
    for prefix in AUDIO_PREFIXES:
        allowed = CHUNK_EXTENSIONS if prefix == "chunks" else PLAYBACK_EXTENSIONS
        for blob in client.list_blobs(bucket, prefix=f"{prefix}/{uid}/"):
            if prefix == "chunks" and blob.name.endswith(".metadata.enc"):
                continue
            if blob.name.endswith(allowed):
                selected.append(blob)
    recordings = client.bucket(_memories_recordings_bucket())
    for blob in client.list_blobs(recordings, prefix=f"{uid}/"):
        if blob.name.endswith(RECORDING_EXTENSIONS):
            selected.append(blob)
    selected.sort(key=lambda blob: blob.name)
    return selected


def _custody_audio_blobs(client: Any, uid: str) -> list[Any]:
    """Live-capture custody objects (raw-live packs, audio-outbox copies) on the private and
    canonical regional buckets.

    Keep eligible copies: a chunk or playback for the same conversation can cover only part
    of a pack's samples, and a redundant copy in a DSAR costs bytes while a missing one is lost audio.
    """
    buckets = [private_archive_bucket()]
    if regional := canonical_regional_bucket():
        buckets.append(regional)
    selected: list[Any] = []
    seen: set[str] = set()
    for bucket_name in buckets:
        bucket = client.bucket(bucket_name)
        for prefix in CUSTODY_AUDIO_PREFIXES:
            for blob in client.list_blobs(bucket, prefix=f"{prefix}/{uid}/"):
                if blob.name not in seen:  # skip the same object in the regional copy
                    seen.add(blob.name)
                    selected.append(blob)
    selected.sort(key=lambda blob: blob.name)
    return selected


def _custody_conversation_id(blob_name: str, uid: str) -> str | None:
    prefix, _, rest = blob_name.partition(f"/{uid}/")
    owner = rest.split("/", 1)[0]
    return None if prefix not in CUSTODY_AUDIO_PREFIXES or owner in ("", "unlinked") else owner


def _memories_recordings_bucket() -> str:
    return (os.getenv("BUCKET_MEMORIES_RECORDINGS") or "").strip() or DEFAULT_MEMORIES_RECORDINGS_BUCKET


def _audio_member_name(blob_name: str, uid: str, decrypted: bool) -> str:
    if blob_name.startswith(f"{uid}/"):
        return f"audio/recordings/{blob_name[len(uid) + 1:]}"
    kind, _, rest = blob_name.partition(f"/{uid}/")
    if decrypted and rest.endswith(".bin.enc"):
        # Live-capture custody objects are <digest>.bin.enc: drop only the .enc.
        rest = rest[: -len(".enc")]
    elif decrypted:
        ext = get_extension_for_path(blob_name)
        rest = rest[: -len("." + ext)] + _DECRYPTED_SUFFIX[ext]
    return f"audio/{kind}/{rest}"


class _HashingWriter:
    """File-like wrapper that hashes, counts, and captures the first 8 bytes passing through it."""

    def __init__(self, target: IO[bytes]) -> None:
        self._target = target
        self.sha256 = hashlib.sha256()
        self.size = 0
        self._head = bytearray()

    @property
    def head(self) -> bytes:
        return bytes(self._head)

    def write(self, data: bytes) -> int:
        if len(self._head) < 8:
            need = 8 - len(self._head)
            self._head.extend(data[:need])
        self._target.write(data)
        self.sha256.update(data)
        self.size += len(data)
        return len(data)


# --- zip ---------------------------------------------------------------------


def _write_member(archive: zipfile.ZipFile | dsar_parts.ZipParts, name: str, source: Any) -> _HashingWriter:
    streaming = isinstance(archive, dsar_parts.ZipParts)
    with archive.open(name, "w", force_zip64=True) as member:
        writer = _HashingWriter(member)
        if isinstance(source, bytes):
            writer.write(source)
        elif streaming:
            source.download_to_file(writer, if_generation_match=source.generation, raw_download=True)
            if writer.size != source.size:
                raise DsarExportError("Incomplete object")
        else:
            source.download_to_file(writer)
    return writer


def _file_sha256(path: str) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as handle:
        while block := handle.read(_COPY_CHUNK):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def _spool_export(uid: str, target: IO[bytes], *, streaming: bool = False) -> tuple[SectionCounter, str, int]:
    counter = SectionCounter()
    if streaming:
        counter.audio.labels = {}
    writer = _HashingWriter(target)
    chunks = (
        _export_chunks(uid, audio=counter.audio, streaming=True)
        if streaming
        else _export_chunks(uid, audio=counter.audio)
    )
    tail = ""
    try:
        for chunk in chunks:
            if streaming:
                tail = (tail + chunk[-80:])[-80:]
            counter.feed(chunk)
            writer.write(chunk.encode("utf-8"))
    finally:
        close = getattr(chunks, "close", None)
        if callable(close):
            close()
    if streaming and not tail.endswith('\n  "export_complete": true\n}\n'):
        raise _IncompleteAccount(counter.audio)
    return counter, writer.sha256.hexdigest(), writer.size


def _readme(
    *,
    generated_at: datetime,
    sections: dict[str, int],
    include_audio: bool,
    audio_decrypted: int,
    audio_raw: int,
    audio_undecryptable: list[str],
    include_staging_audio: bool = False,
    held_deferred_deletes_count: int = 0,
    account_time_zone: str | None = None,
    readme_note: str | None = None,
    custody_included: int = 0,
    omitted: int = 0,
    reasons: dict[str, int] | None = None,
    audio_needs_review: bool = False,
) -> str:
    lines = [
        "Omi personal data export (GDPR Article 15 / CCPA copy)",
        f"Generated at (UTC): {generated_at.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "",
        "Included:",
        "- export.json: account data from the in-app export:",
        "  profile, conversations (including discarded ones and recordings metadata),",
        "  memories (including archived), people, action items, tasks, chat messages,",
        "  conversation photo manifests, frame requests and related product history.",
    ]
    for name in sorted(sections):
        lines.append(f"    {name}: {sections[name]} record(s)")
    if include_audio:
        tz_line = f"  Account time zone on file: {account_time_zone}." if account_time_zone else None
        lines += [
            "- audio/: stored recording chunks, playback MP3s and per-conversation WAV recordings",
            "  for this account (see Not included for redundant or derived audio not copied here).",
            "  audio/audio_manifest.json: maps every file under audio/ to its authoritative UTC",
            "  capture timestamp (captured_at_utc, ISO-8601 UTC ending in Z) and timestamp_source.",
            "  Archive entry timestamps and storage creation times can reflect upload or export",
            "  time rather than capture time; use audio/audio_manifest.json for capture times.",
            *([] if tz_line is None else [tz_line]),
            "  audio/chunks/: stored recording chunks, decrypted (including chunks from discarded",
            "  or incomplete recording sessions where retained on the account). *.bin and",
            "  *.batch.bin are raw 16-bit little-endian mono PCM. *.opus files hold Opus packets",
            "  in Omi's own framing: a 4-byte little-endian packet count, a 4-byte little-endian",
            "  length of the original PCM in bytes, then each packet as a 2-byte little-endian",
            "  length followed by the packet bytes. Decode each packet as Opus, 16 kHz mono,",
            "  20 ms frames.",
            "  audio/playback/: MP3 playback files built from those chunks.",
            "  audio/recordings/: per-conversation WAV recordings.",
        ]
        if custody_included:
            lines += [
                "  audio/raw-live/ and audio/audio-outbox/: audio linked to eligible conversations.",
                "  It can overlap audio/chunks/ for the same conversation. *.bin is raw 16-bit",
                "  little-endian mono PCM.",
            ]
        if include_staging_audio:
            lines += [
                "  audio/staging/: decrypted original audio retained in batch processing staging",
                "  that is not already represented in audio/chunks/ (deduplicated against chunks).",
            ]
        lines.append(f"  Decrypted objects: {audio_decrypted}; objects stored unencrypted: {audio_raw}.")
        if omitted:
            lines.append(f"  Excluded {omitted} audio file(s).")
            for key, label in AUDIO_REASONS.items():
                lines.append(f"    {label} ({(reasons or {}).get(key, 0)})")
        if audio_undecryptable:
            lines.append(
                f"  {len(audio_undecryptable)} object(s) could not be decrypted and are included as stored (encrypted):"
            )
            lines += [f"    {name}" for name in audio_undecryptable]
    elif audio_needs_review:
        lines += [
            "- Audio is not included in this copy. Some conversations were deleted or merged, or are still being",
            "  processed, and we cannot yet make sure which audio belongs in this copy. This copy does not change the",
            "  recordings in your account. If you need them, reply to your request and we will review it.",
        ]
    else:
        lines.append(
            "- Audio is not included in this copy. If you need it, reply to your request and we will review it."
        )
    lines.append("- MANIFEST.sha256: SHA-256 of every other file in this archive (sha256sum format).")
    if held_deferred_deletes_count > 0:
        lines += [
            "",
            "Conversations you deleted that we are keeping under a legal preservation",
            "obligation remain hidden. This export excludes those conversations and their audio.",
        ]
    if readme_note:
        lines += ["", "Notes:", readme_note]
    lines.append("")
    return "\n".join(lines)


def _base_audio_category(blob_name: str, uid: str) -> str:
    if blob_name.startswith(f"{uid}/"):
        return "recording"
    if blob_name.startswith(f"chunks/{uid}/"):
        return "chunk"
    return "playback"


def _staging_member_name(
    namespace: str,
    segment_id: str,
    filename: str,
    *,
    ext: str | None,
    part_index: int | None = None,
) -> str:
    ns_prefix = "" if namespace == "batch_pipeline_prod" else f"{namespace}/"
    if ext is None:
        return f"audio/staging/{ns_prefix}{segment_id}/{filename}"
    stem = filename[:-4] if filename.endswith(".enc") else filename
    suffix = f"_{part_index:02d}{ext}" if part_index is not None else ext
    return f"audio/staging/{ns_prefix}{segment_id}/{stem}{suffix}"


def _session_staging_member_name(namespace: str, segment_id: str, *, ext: str) -> str:
    ns_prefix = "" if namespace == "batch_pipeline_prod" else f"{namespace}/"
    return f"audio/session_staging/{ns_prefix}{segment_id}{ext}"


def _safe_audio_path(name: str) -> bool:
    return '\\' not in name and all(part not in ('', '.', '..') for part in name.split('/'))


def _eligible_blobs(client: Any, uid: str, audio: ExportAudio) -> tuple[list[Any], list[Any]]:
    allowed = audio.allowed()
    base = _audio_blobs(client, uid)
    custody = _custody_audio_blobs(client, uid)
    confirmed, linked = [], []
    for blob in base:
        cid = dsar_export_audio.conversation_id_from_audio_path(blob.name, uid)
        if not _safe_audio_path(blob.name) or (blob.name.startswith(f"{uid}/") and blob.name.count("/") != 1):
            audio.omit()
        elif cid in allowed:
            confirmed.append(blob)
        else:
            audio.omit(cid)
    for blob in custody:
        cid = _custody_conversation_id(blob.name, uid)
        if cid in allowed and _safe_audio_path(blob.name) and blob.name.count('/') >= 3:
            linked.append(blob)
        else:
            audio.omit(cid)
    return confirmed, linked


def _staging_allowed(item: dict[str, Any], allowed: set[str], audio: ExportAudio) -> bool:
    ids: list[Any] = []
    for source in (item.get("job"), item.get("artifact")):
        if source is None:
            continue
        if not isinstance(source, dict) or not isinstance(source.get("conversation_ids", []), list):
            audio.omit()
            return False
        if source.get("state") in ("quarantined", "quarantine_parked", "deleted"):
            audio.omit(reason='deleted' if source['state'] == 'deleted' else 'prohibited')
            return False
        if "conversation_id" in source:
            ids.append(source["conversation_id"])
        ids.extend(source.get("conversation_ids", []))
        # Every other recording the sound may come from, as in the erasure code (batch_pipeline_purge).
        binding, earlier = source.get("projection_binding") or {}, source.get("source_alias_fallback") or {}
        for one in (source.get("capture_source_conversation_id"), binding.get("target_conversation_id")):
            ids.extend([one] if one else [])
        for some in (source.get("source_conversation_ids"), earlier.get("prior_dependencies")):
            ids.extend(some or [])
    if not ids or not all(isinstance(cid, str) and cid for cid in ids):
        audio.omit()
        return False
    for cid in ids:
        if cid not in allowed:
            audio.omit(cid)
            return False
    item["index_card_ids"] = sorted(set(ids))
    return True


def _filter_staging(selection: dict[str, Any], audio: ExportAudio) -> None:
    allowed = audio.allowed()
    for key in ("staging_items", "session_staging_items"):
        selection[key] = [item for item in selection.get(key, []) if _staging_allowed(item, allowed, audio)]


def _eligible_profiles(client: Any, uid: str, audio: ExportAudio) -> list[Any]:
    kept = []
    for blob in _speech_profile_blobs(client, uid):
        if blob.name.startswith(f"{uid}/people_profiles/"):
            audio.omit(reason='other_voice')
        elif blob.name != f"{uid}/speech_profile.wav":
            audio.omit()
        elif not audio.owner_allowed:
            audio.omit(reason='prohibited' if audio.owner_known else 'unrecognized')
        else:
            kept.append(blob)
    return kept


def _require_audio_clearance(client: Any, uid: str, sections: dict[str, Any]) -> None:
    # The raw storage walk includes unlinked and multi-conversation objects. A filtered
    # JSON transcript cannot certify that those attachments exclude an erased range.
    if "recording_redactions" in sections or list(
        client.collection(f"users/{uid}/deleted_conversations").select([]).limit(1).stream()
    ):
        raise DsarExportError(
            "Cannot certify raw audio after a deletion or while a recording is processed. Export with --no-audio."
        )


def _audio_needs_review(client: Any, uid: str, sections: dict[str, Any]) -> bool:
    try:
        _require_audio_clearance(client, uid, sections)
    except DsarExportError:
        return True
    return False


def _build_zip(
    uid: str,
    zip_path: str,
    *,
    include_audio: bool,
    client: Any | None,
    firestore_client: Any | None = None,
    include_staging_audio: bool = False,
    include_speech_profile: bool = False,
    readme_note: str | None = None,
    parts: dsar_parts.ZipParts | None = None,
) -> dict[str, Any]:
    generated_at = _now()
    manifest: list[tuple[str, str]] = []
    audio_manifest_entries: list[dict[str, Any]] = []
    audio_objects = audio_bytes = audio_decrypted = audio_raw = 0
    staging_objects = staging_deduped = staging_manifests_skipped = 0
    custody_blobs: list[Any] = []
    session_staging_objects = speech_profile_objects = 0
    profile_notice = dsar_parts.PROFILE_EXCLUDED
    undecryptable: list[str] = []

    account_meta = _account_metadata(firestore_client, uid)
    account_time_zone = account_meta.get("time_zone")
    preferred_protection = str(account_meta.get("data_protection_level") or "enhanced")
    held_deferred_deletes_count = int(account_meta.get("held_deferred_deletes_count", 0) or 0)

    if parts is not None:
        parts.generated_at = generated_at
        parts.timezone = account_time_zone
        manifest, audio_manifest_entries = parts.manifest, parts.audio
    with parts or zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        with archive.open("export.json", "w", force_zip64=True) as member:
            counter, export_sha, _ = _spool_export(uid, member, streaming=True) if parts else _spool_export(uid, member)
        manifest.append((export_sha, "export.json"))
        exclusions = dsar_coverage.exclusions(counter.counts, audio=include_audio, staging=include_staging_audio)
        if parts:
            parts.exclusions = exclusions

        if include_audio:
            assert client is not None
            _require_audio_clearance(firestore_client, uid, counter.counts)
            base_blobs, custody_blobs = _eligible_blobs(client, uid, counter.audio)
            profiles = _eligible_profiles(client, uid, counter.audio) if include_speech_profile else []
            if include_speech_profile and counter.audio.owner_allowed and not profiles:
                profile_notice = dsar_parts.PROFILE_NOT_FOUND
            if parts:
                parts.cards = counter.audio.index_cards()
                parts.profile_notice = profile_notice

            def write_audio(
                name: str,
                source: Any,
                blob: Any,
                category: str,
                decrypted: bool,
                *,
                staging: dict[str, Any] | None = None,
                conversation_id: str | None = None,
                conversation_starts: dict[str, str] | None = None,
            ) -> _HashingWriter:
                # All fields shown in the index are known before streaming. Fill in
                # the measured size and digest only after a successful write.
                entry = dsar_export_audio.build_audio_manifest_entry(
                    archive_path=name,
                    category=category,
                    blob=blob,
                    uid=uid,
                    size_bytes=0,
                    sha256_hex="",
                    decrypted=decrypted,
                    conversation_id=conversation_id,
                    conversation_starts=conversation_starts,
                    job=staging["job"] if staging and category == "staging" else None,
                    artifact=staging["artifact"] if staging and category == "staging" else None,
                )
                if parts:
                    parts.prepare(
                        entry,
                        len(source) if isinstance(source, bytes) else source.size,
                        staging["index_card_ids"] if staging else None,
                    )
                writer = _write_member(archive, name, source)
                file_sha = writer.sha256.hexdigest()
                entry.update(size_bytes=writer.size, sha256=file_sha)
                manifest.append((file_sha, name))
                audio_manifest_entries.append(entry)
                owners = (
                    staging["index_card_ids"]
                    if staging
                    else [conversation_id or dsar_export_audio.conversation_id_from_audio_path(blob.name, uid)]
                )
                if not counter.audio.path_owned.isdisjoint(owners):
                    counter.audio.path_audio_objects += 1
                return writer

            needed_cids: set[str] = set()
            for blob in base_blobs:
                cat = _base_audio_category(blob.name, uid)
                if cat in ("playback", "recording") or (
                    cat == "chunk" and dsar_export_audio.epoch_from_chunk_filename(blob.name) is None
                ):
                    cid = dsar_export_audio.conversation_id_from_audio_path(blob.name, uid)
                    if cid:
                        needed_cids.add(cid)
            conversation_starts = _conversation_start_times(firestore_client, uid, needed_cids)
            exported_chunk_intervals: list[tuple[str, float, float]] = []

            audio_sources = [(blob, _base_audio_category(blob.name, uid)) for blob in base_blobs]
            audio_sources += [(blob, blob.name.split("/", 1)[0]) for blob in custody_blobs]
            for blob, category in audio_sources:
                encrypted = blob.name.endswith(".enc")
                if encrypted:
                    stored = dsar_parts.read_sealed(blob) if parts else blob.download_as_bytes()
                    try:
                        payload, decrypted = _decrypt_audio(stored, uid), True
                    except Exception:  # noqa: BLE001 - keep the object, flag it in README
                        payload, decrypted = stored, False
                        undecryptable.append(_audio_member_name(blob.name, uid, False))
                    del stored
                    name = _audio_member_name(blob.name, uid, decrypted)
                    audio_decrypted += int(decrypted)
                else:
                    payload = blob
                    decrypted = False
                    name = _audio_member_name(blob.name, uid, False)
                    audio_raw += 1
                writer = write_audio(
                    name,
                    payload,
                    blob,
                    category,
                    decrypted,
                    conversation_id=_custody_conversation_id(blob.name, uid),
                    conversation_starts=conversation_starts,
                )
                del payload
                if category == "chunk" and (not encrypted or decrypted) and writer.size > 0:
                    interval = dsar_export_audio.exact_chunk_coverage_interval(
                        blob.name,
                        uid,
                        decrypted_size=writer.size,
                        decrypted_header=writer.head,
                    )
                    if interval is not None:
                        exported_chunk_intervals.append(interval)
                audio_objects += 1
                audio_bytes += writer.size

            if include_staging_audio:
                chunk_coverage = dsar_export_audio.build_chunk_coverage_index(exported_chunk_intervals)
                staging_sel = _staging_audio_selection(
                    client, firestore_client, uid, base_blobs, chunk_coverage=chunk_coverage
                )
                _filter_staging(staging_sel, counter.audio)
                staging_deduped = int(staging_sel.get("deduped_count", 0) or 0)
                for item in staging_sel.get("staging_items", []):
                    blob = item["blob"]
                    stored = dsar_parts.read_sealed(blob) if parts else blob.download_as_bytes()
                    try:
                        payload = _decrypt_staging_owner_audio(
                            stored,
                            uid=uid,
                            namespace=item["namespace"],
                            segment_id=item["segment_id"],
                            job=item["job"],
                            artifact=item["artifact"],
                            preferred_protection=preferred_protection,
                        )
                        decrypted = True
                    except Exception:  # noqa: BLE001 - keep encrypted blob and flag in README
                        payload = stored
                        decrypted = False
                    del stored
                    if decrypted:
                        try:
                            payload_kind, unpacked = dsar_export_audio.unpack_staging_payload(payload)
                        except ValueError:
                            raise DsarExportError(
                                "Incomplete staging audio. Review required before delivery."
                            ) from None
                        del payload
                        if payload_kind == "manifest":
                            staging_manifests_skipped += 1
                            continue
                        multi = payload_kind == "coalesced" and len(unpacked) > 1
                        for idx, (ext, part_bytes) in enumerate(unpacked):
                            name = _staging_member_name(
                                item["namespace"],
                                item["segment_id"],
                                item["filename"],
                                ext=ext,
                                part_index=idx if multi else None,
                            )
                            writer = write_audio(name, part_bytes, blob, "staging", True, staging=item)
                            del part_bytes
                            audio_decrypted += 1
                            staging_objects += 1
                            audio_objects += 1
                            audio_bytes += writer.size
                    else:
                        name = _staging_member_name(item["namespace"], item["segment_id"], item["filename"], ext=None)
                        undecryptable.append(name)
                        writer = write_audio(name, payload, blob, "staging", False, staging=item)
                        del payload
                        staging_objects += 1
                        audio_objects += 1
                        audio_bytes += writer.size

                for item in staging_sel.get("session_staging_items", []):
                    blob = item["blob"]
                    stored = dsar_parts.read_sealed(blob) if parts else blob.download_as_bytes()
                    try:
                        payload = _decrypt_session_staging_audio(stored, uid=uid, segment_id=item["segment_id"])
                        decrypted = True
                    except Exception:  # noqa: BLE001 - keep sealed blob and flag in README
                        payload = stored
                        decrypted = False
                    del stored
                    if decrypted:
                        ext = dsar_export_audio.staging_payload_extension(payload)
                        name = _session_staging_member_name(item["namespace"], item["segment_id"], ext=ext)
                        audio_decrypted += 1
                    else:
                        name = _session_staging_member_name(item["namespace"], item["segment_id"], ext=".enc")
                        undecryptable.append(name)
                    writer = write_audio(name, payload, blob, "session_staging", decrypted, staging=item)
                    del payload
                    session_staging_objects += 1
                    audio_objects += 1
                    audio_bytes += writer.size

            if include_speech_profile:
                for blob in profiles:
                    encrypted = blob.name.endswith(".enc")
                    if encrypted:
                        stored = dsar_parts.read_sealed(blob) if parts else blob.download_as_bytes()
                        try:
                            payload, decrypted = _decrypt_audio(stored, uid), True
                        except Exception:  # noqa: BLE001 - keep encrypted blob and flag in README
                            payload, decrypted = stored, False
                            undecryptable.append(
                                dsar_export_audio.speech_profile_member_name(blob.name, uid, decrypted=False)
                            )
                        del stored
                        name = dsar_export_audio.speech_profile_member_name(blob.name, uid, decrypted=decrypted)
                        audio_decrypted += int(decrypted)
                    else:
                        payload = blob
                        decrypted = False
                        name = dsar_export_audio.speech_profile_member_name(blob.name, uid, decrypted=False)
                        audio_raw += 1
                    writer = write_audio(name, payload, blob, "speech_profile", decrypted)
                    # Writing the profile can close the preceding ZIP. Only its own part includes it.
                    profile_notice = dsar_parts.PROFILE_INCLUDED
                    if parts:
                        parts.profile_notice = profile_notice
                    del payload
                    speech_profile_objects += 1
                    audio_objects += 1
                    audio_bytes += writer.size

            audio_manifest_bytes = (
                parts.audio_manifest()
                if parts
                else dsar_export_audio.serialize_audio_manifest(
                    generated_at=generated_at,
                    account_time_zone=account_time_zone,
                    entries=audio_manifest_entries,
                )
            )
            archive.writestr("audio/audio_manifest.json", audio_manifest_bytes)
            manifest.append((dsar_export_audio.sha256_bytes(audio_manifest_bytes), "audio/audio_manifest.json"))

        sections = _section_totals(counter.counts)
        readme = _readme(
            generated_at=generated_at,
            sections=sections,
            include_audio=include_audio,
            audio_decrypted=audio_decrypted,
            audio_raw=audio_raw,
            audio_undecryptable=undecryptable,
            include_staging_audio=include_staging_audio,
            held_deferred_deletes_count=held_deferred_deletes_count,
            account_time_zone=account_time_zone,
            readme_note=readme_note,
            custody_included=len(custody_blobs),
            omitted=counter.audio.omitted,
            reasons=counter.audio.reasons,
            audio_needs_review=not include_audio and _audio_needs_review(firestore_client, uid, counter.counts),
        )
        readme_bytes = (
            parts.readme(readme)
            if parts
            else f"{profile_notice}\n{dsar_parts.PEOPLE_EXCLUDED}\n\n{readme}\n{exclusions}\n".encode("utf-8")
        )
        archive.writestr("README.txt", readme_bytes)
        manifest.append((hashlib.sha256(readme_bytes).hexdigest(), "README.txt"))
        if parts:
            parts.write_index()
        archive.writestr("MANIFEST.sha256", "".join(f"{sha}  {name}\n" for sha, name in manifest))

    return {
        "generated_at": generated_at,
        "_audio_scope": counter.audio,
        "sections": sections,
        **counter.audio.report(),
        "audio_objects": audio_objects,
        "audio_bytes": audio_bytes,
        "audio_decrypted": audio_decrypted,
        "audio_raw": audio_raw,
        "audio_undecryptable": len(undecryptable),
        "staging_audio_objects": staging_objects,
        "staging_audio_deduped": staging_deduped,
        "staging_manifests_skipped": staging_manifests_skipped,
        "session_staging_objects": session_staging_objects,
        "speech_profile_objects": speech_profile_objects,
        "held_deferred_deletes_count": held_deferred_deletes_count,
        "account_time_zone": account_time_zone,
    }


# --- upload + sign -------------------------------------------------------------


def _signing_kwargs(credentials: Any) -> dict[str, str]:
    if not credentials.valid:
        credentials.refresh(google_auth_requests.Request())
    email = getattr(credentials, "service_account_email", None) or getattr(credentials, "signer_email", None)
    token = getattr(credentials, "token", None)
    if not isinstance(email, str) or "@" not in email or not token:
        raise DsarExportError(
            "operator credentials cannot sign through IAM signBlob: use a service-account identity "
            "(impersonated operator tier), not a user login or JSON key"
        )
    return {"service_account_email": email, "access_token": token}


def _summary_sections(sections: dict[str, int]) -> dict[str, int]:
    """Content-free section counts that fit the audit summary's flat scalar shape."""

    summary = {"sections": len(sections), "section_records": sum(sections.values())}
    for name in _SUMMARY_SECTIONS:
        if name in sections:
            summary[f"section_{name}"] = sections[name]
    return summary


def _validate(
    args: argparse.Namespace, ctx: ActionContext
) -> tuple[str, str, int, bool, bool, bool, str | None, str | None]:
    uid = (getattr(args, "uid", "") or "").strip()
    if not uid or "/" in uid:
        raise DsarExportError("uid is required")
    approval = (getattr(args, "approval", "") or "").strip()
    if not approval:
        raise DsarExportError("--approval is required: reference the recorded approval (Intercom note id)")
    if len(approval) > 200:
        raise DsarExportError("--approval reference is too long")
    url_days = getattr(args, "url_days", DEFAULT_URL_DAYS)
    if not isinstance(url_days, int) or isinstance(url_days, bool) or not 1 <= url_days <= MAX_URL_DAYS:
        raise DsarExportError(f"--url-days must be between 1 and {MAX_URL_DAYS}")
    if not _TICKET_RE.match(ctx.ticket):
        raise DsarExportError("ticket must be a plain id (letters, digits, '.', '_', '-') to form the object path")
    include_audio = bool(getattr(args, "audio", True))
    include_staging_audio = bool(getattr(args, "include_staging_audio", False))
    include_speech_profile = bool(getattr(args, "include_speech_profile", False))
    if not include_audio and (include_staging_audio or include_speech_profile):
        raise DsarExportError("--include-staging-audio and --include-speech-profile require --audio")
    raw_note = getattr(args, "readme_note", None)
    readme_note: str | None = None
    if raw_note is not None:
        if not isinstance(raw_note, str):
            raise DsarExportError("--readme-note must be text")
        cleaned = raw_note.strip()
        if len(cleaned) > MAX_README_NOTE_CHARS:
            raise DsarExportError(f"--readme-note must be at most {MAX_README_NOTE_CHARS} characters")
        readme_note = cleaned or None
    raw_workdir = getattr(args, "workdir", None)
    workdir_parent: str | None = None
    if raw_workdir is not None:
        cleaned_dir = str(raw_workdir).strip()
        if not cleaned_dir or not os.path.isdir(cleaned_dir):
            raise DsarExportError("--workdir must be an existing directory")
        workdir_parent = cleaned_dir
    return (
        uid,
        approval,
        url_days,
        include_audio,
        include_staging_audio,
        include_speech_profile,
        readme_note,
        workdir_parent,
    )


def _recheck_visibility(uid: str, firestore_client: Any, built: dict[str, Any], *, audio: bool) -> None:
    # A large archive can take minutes. Repeat only the conversation pass
    # before publishing and refuse if any previously eligible source changed.
    previous = built["_audio_scope"]
    current = ExportAudio()
    for _ in _export_chunks(uid, audio=current, recheck=True):
        pass
    if (
        not current.complete
        or (previous.owner_known and not current.owner_known)
        or (previous.owner_allowed and not current.owner_allowed)
        or previous.allowed() - current.allowed()
    ):
        raise DsarExportError("Audio visibility changed during export. Retry the export.")
    if audio:
        _require_audio_clearance(firestore_client, uid, built["sections"])


def export(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    (
        uid,
        approval,
        url_days,
        include_audio,
        include_staging_audio,
        include_speech_profile,
        readme_note,
        workdir_parent,
    ) = _validate(args, ctx)
    data_plane, firestore_client = _resolve_customer_data_plane()
    client = _storage_client() if (include_audio or ctx.apply) else None

    if not ctx.apply:
        with tempfile.TemporaryFile(dir=workdir_parent) as scratch:
            counter, _, export_bytes = _spool_export(uid, scratch)
        if not counter.audio.complete:
            raise DsarExportError("Account export incomplete. Review unavailable records before delivery.")
        sections = _section_totals(counter.counts)
        account_meta = _account_metadata(firestore_client, uid)
        if include_audio:
            _require_audio_clearance(firestore_client, uid, counter.counts)
        blobs, custody_blobs = _eligible_blobs(client, uid, counter.audio) if include_audio else ([], [])
        base_audio_bytes = sum(int(getattr(blob, "size", 0) or 0) for blob in [*blobs, *custody_blobs])
        staging_items: list[dict[str, Any]] = []
        session_staging_items: list[dict[str, Any]] = []
        staging_deduped = 0
        if include_audio and include_staging_audio:
            staging_sel = _staging_audio_selection(client, firestore_client, uid, blobs)
            _filter_staging(staging_sel, counter.audio)
            staging_items = list(staging_sel.get("staging_items", []))
            session_staging_items = list(staging_sel.get("session_staging_items", []))
            staging_deduped = int(staging_sel.get("deduped_count", 0) or 0)
        speech_blobs = (
            _eligible_profiles(client, uid, counter.audio) if (include_audio and include_speech_profile) else []
        )
        staging_bytes = sum(int(getattr(item["blob"], "size", 0) or 0) for item in staging_items)
        session_staging_bytes = sum(int(getattr(item["blob"], "size", 0) or 0) for item in session_staging_items)
        speech_bytes = sum(int(getattr(blob, "size", 0) or 0) for blob in speech_blobs)
        total_audio_objects = (
            len(blobs) + len(custody_blobs) + len(staging_items) + len(session_staging_items) + len(speech_blobs)
        )
        total_audio_bytes = base_audio_bytes + staging_bytes + session_staging_bytes + speech_bytes
        record.summary = {
            "dry_run": True,
            "approval": approval,
            **_summary_sections(sections),
            "audio": include_audio,
            **counter.audio.audit(),
            "audio_objects": total_audio_objects,
            "audio_bytes": total_audio_bytes,
            "include_staging_audio": include_staging_audio,
            "include_speech_profile": include_speech_profile,
            "staging_audio_objects": len(staging_items),
            "session_staging_objects": len(session_staging_items),
            "speech_profile_objects": len(speech_blobs),
            "readme_note_provided": readme_note is not None,
            "url_days": url_days,
        }
        return {
            "dry_run": True,
            "approval": approval,
            "sections": sections,
            "export_json_bytes": export_bytes,
            "audio": include_audio,
            "include_staging_audio": include_staging_audio,
            "include_speech_profile": include_speech_profile,
            **counter.audio.report(),
            "audio_objects": total_audio_objects,
            "audio_stored_bytes": total_audio_bytes,
            "staging_audio_objects": len(staging_items),
            "staging_audio_stored_bytes": staging_bytes,
            "staging_audio_deduped": staging_deduped,
            "session_staging_objects": len(session_staging_items),
            "session_staging_stored_bytes": session_staging_bytes,
            "speech_profile_objects": len(speech_blobs),
            "speech_profile_stored_bytes": speech_bytes,
            "held_deferred_deletes_count": int(account_meta.get("held_deferred_deletes_count", 0) or 0),
            "account_time_zone": account_meta.get("time_zone"),
            "url_days": url_days,
            "would_upload_to": f"gs://{EXPORT_BUCKET}/{ctx.ticket}/{uid[:6]}-<UTC>.zip",
            "data_plane": data_plane,
        }

    # Fail before any read or upload when these credentials cannot sign.
    _signing_kwargs(_credentials())
    workdir = tempfile.mkdtemp(prefix="dsar-export-", dir=workdir_parent)
    try:
        zip_path = os.path.join(workdir, "export.zip")
        built = _build_zip(
            uid,
            zip_path,
            include_audio=include_audio,
            client=client,
            firestore_client=firestore_client,
            include_staging_audio=include_staging_audio,
            include_speech_profile=include_speech_profile,
            readme_note=readme_note,
        )
        if not built["_audio_scope"].complete:
            raise DsarExportError("Account export incomplete. Review unavailable records before delivery.")
        zip_sha, zip_bytes = _file_sha256(zip_path)
        if include_audio:
            _recheck_visibility(uid, firestore_client, built, audio=True)
        stamp = built["generated_at"].strftime("%Y%m%dT%H%M%SZ")
        object_name = f"{ctx.ticket}/{uid[:6]}-{stamp}.zip"
        assert client is not None  # resolved above whenever ctx.apply
        blob = client.bucket(EXPORT_BUCKET).blob(object_name)
        blob.chunk_size = UPLOAD_CHUNK_BYTES
        blob.metadata = {"sha256": zip_sha, "approval": approval}
        # Sign before upload (a V4 URL does not need the object to exist): a
        # signing failure then leaves no export behind without a link.
        requires_review = built["audio_review_required"]
        expires_at = None if requires_review else _now() + timedelta(days=url_days)
        signed_url = (
            None
            if requires_review
            else blob.generate_signed_url(
                version="v4",
                expiration=timedelta(days=url_days),
                method="GET",
                **_signing_kwargs(_credentials()),
            )
        )
        blob.upload_from_filename(
            zip_path,
            content_type="application/zip",
            if_generation_match=0,
            timeout=UPLOAD_TIMEOUT_SECONDS,
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    record.after_digest = zip_sha
    record.summary = {
        "approval": approval,
        **_summary_sections(built["sections"]),
        "audio": include_audio,
        **built["_audio_scope"].audit(),
        "audio_objects": built["audio_objects"],
        "audio_decrypted": built["audio_decrypted"],
        "audio_undecryptable": built["audio_undecryptable"],
        "include_staging_audio": include_staging_audio,
        "include_speech_profile": include_speech_profile,
        "staging_audio_objects": built["staging_audio_objects"],
        "session_staging_objects": built["session_staging_objects"],
        "speech_profile_objects": built["speech_profile_objects"],
        "readme_note_provided": readme_note is not None,
        "zip_bytes": zip_bytes,
        "url_days": url_days,
    }
    return {
        "object": f"gs://{EXPORT_BUCKET}/{object_name}",
        "zip_bytes": zip_bytes,
        "zip_sha256": zip_sha,
        "signed_url": signed_url,
        "url_expires_at": expires_at.isoformat() if expires_at else None,
        "url_days": url_days,
        "approval": approval,
        "sections": built["sections"],
        "audio": include_audio,
        "include_staging_audio": include_staging_audio,
        "include_speech_profile": include_speech_profile,
        **built["_audio_scope"].report(),
        "audio_objects": built["audio_objects"],
        "audio_bytes": built["audio_bytes"],
        "audio_decrypted": built["audio_decrypted"],
        "audio_undecryptable": built["audio_undecryptable"],
        "staging_audio_objects": built["staging_audio_objects"],
        "staging_audio_deduped": built["staging_audio_deduped"],
        "staging_manifests_skipped": built["staging_manifests_skipped"],
        "session_staging_objects": built["session_staging_objects"],
        "speech_profile_objects": built["speech_profile_objects"],
        "held_deferred_deletes_count": built["held_deferred_deletes_count"],
        "account_time_zone": built["account_time_zone"],
        "data_plane": data_plane,
    }


def _write_once(bucket: Any, path: str, payload: dict[str, Any]) -> None:
    blob = bucket.blob(path)
    if path.endswith("/claim.json"):
        blob.metadata = {"attempt": support_actions.digest(os.environ["CLOUD_RUN_EXECUTION"])}
    blob.upload_from_string(
        json.dumps(payload, sort_keys=True),
        content_type="application/json",
        if_generation_match=0,
        checksum="crc32c",
        retry=None,
    )


def _record_failed_parts(bucket: Any, prefix: str, record: ActionRecord) -> None:
    """Private operator inventory only. Never log object names or remove a generation."""
    scope = prefix + "/"
    remaining = []
    verified = False
    try:
        for obj in bucket.list_blobs(prefix=scope, versions=True, fields="items(name,generation),nextPageToken"):
            if not obj.name.startswith(scope) or not obj.generation:
                raise dsar_parts.PartError("Invalid failure inventory")
            remaining.append({"name": obj.name, "generation": str(obj.generation)})
        verified = any(item["name"] == scope + "claim.json" for item in remaining)
    except Exception:
        # A partial inventory must never look like an empty or verified one.
        verified = False
    _write_once(
        bucket,
        scope + "failed.json",
        dict(
            status="failed",
            export_complete=False,
            action=record.action_id,
            inventory_complete=verified,
            objects=remaining,
            audio_unverified=record.summary.get("audio_omitted_unrecognized", 0),
            owner_mismatch=record.summary.get("owner_mismatch", 0),
        ),
    )


def prepare_parts(approval: dsar_parts.Approval) -> dict[str, int]:
    approval.check(_now().timestamp())
    ctx = support_actions.ActionContext(
        ticket=approval.ticket,
        actor=approval.actor,
        reason="Approved DSAR preparation",
        agent="support-dsar-job",
        apply=True,
        principal=os.environ["CLOUD_RUN_EXECUTION"],
    )
    args = dict(
        uid=approval.uid,
        approval=approval.approval_note_id,
        audio=approval.audio,
        include_staging_audio=approval.include_staging_audio,
        include_speech_profile=approval.include_speech_profile,
    )
    _validate(argparse.Namespace(**args), ctx)
    _, db = _resolve_customer_data_plane()
    client = _storage_client()
    bucket = client.bucket(EXPORT_BUCKET)
    token = support_actions.digest(approval.model_dump())
    # The stable claim is per approval, including across retries with a refreshed expiry.
    prefix = f"{ctx.ticket}/private/{approval.approval_id}"
    claimed = None
    try:
        with support_actions.record_action(
            ctx,
            "dsar export",
            args,
            firestore_client=db,
            single_use_key=prefix,
            attributes={
                "approval_id": approval.approval_id,
                "approval_note_id": approval.approval_note_id,
                "scope": token,
            },
        ) as record:
            preflight = ExportAudio()
            for _ in _export_chunks(approval.uid, audio=preflight, recheck=True):
                pass
            record.summary = preflight.audit()
            if not preflight.owner_known or not preflight.complete:
                raise dsar_parts.PartError("Ownership or visibility could not be verified")
            approval.check(_now().timestamp())
            claim_path = prefix + "/claim.json"
            try:
                _write_once(bucket, claim_path, dict(scope=token, action=record.action_id))
            except Exception:
                # The server may have committed the write before the response was lost.
                # Never mark an older approval or another execution as failed.
                existing = bucket.get_blob(claim_path)
                if existing and (existing.metadata or {}).get("attempt") == support_actions.digest(ctx.principal):
                    claimed = record
                raise
            claimed = record
            parts = dsar_parts.ZipParts(bucket, prefix)
            try:
                built = _build_zip(
                    approval.uid,
                    "",
                    include_audio=approval.audio,
                    client=dsar_parts.Inventory(client),
                    firestore_client=db,
                    include_staging_audio=approval.include_staging_audio,
                    include_speech_profile=approval.include_speech_profile,
                    parts=parts,
                )
            except _IncompleteAccount as exc:
                record.summary = exc.counts
                raise
            counts = dict(
                parts=len(parts.parts),
                zip_bytes=sum(p["size"] for p in parts.parts),
                audio_objects=built["audio_objects"],
                audio_omitted=built["audio_omitted"],
                audio_owner_from_path=built["_audio_scope"].path_audio_objects,
                **built["_audio_scope"].owner_counts,
            )
            record.summary = {**counts, **built["_audio_scope"].audit()}
            if (
                not built["_audio_scope"].owner_known
                or built["_audio_scope"].complete is not True
                or built["audio_undecryptable"]
                or built["audio_review_required"] is not False
            ):
                raise dsar_parts.PartError("Invalid or unverified export. Review required")
            _recheck_visibility(approval.uid, db, built, audio=approval.audio)
            approval.check(_now().timestamp())
            receipt = dict(
                parts=parts.parts,
                speech_profile=parts.profile_notice,
                people_profiles=dsar_parts.PEOPLE_EXCLUDED,
                checklist=parts.write_checklist(),
                scope=token,
                action=record.action_id,
                totals=counts,
                audio_omitted_reasons=built["audio_omitted_reasons"],
            )
            record.after_digest = support_actions.digest(receipt)
        # Publish only after the audit commits.
        approval.check(_now().timestamp())
        _write_once(bucket, prefix + "/complete.json", receipt)
    except BaseException:
        if claimed is not None:
            try:
                _record_failed_parts(bucket, prefix, claimed)
            except Exception as marker_error:
                raise dsar_parts.PartError("Failed export. Private inventory unavailable") from marker_error
        raise
    return counts


__all__: Iterable[str] = ("register", "export", "prepare_parts", "SectionCounter", "DsarExportError")
