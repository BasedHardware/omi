"""Private, create-only GCS staging for independent DSAR ZIP64 parts."""

from __future__ import annotations

import hashlib
import os
import zipfile
from datetime import datetime
from html import escape
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from utils.support import dsar_export_audio

_GIB = 1024**3
_TARGET = 14 * _GIB
_LIMIT = 20 * _GIB
_RESERVE = 256 * 1024**2  # Central directory and manifests. INDEX.html is budgeted separately.
_INDEX_END = "</tbody></table></html>\n"
_MAX_ITEMS = 200_000
_MAX_SEALED = 128 * 1024**2
_CHUNK = 8 * 1024**2

PROFILE_EXCLUDED = "Your voice profile is not included in this archive."
PROFILE_INCLUDED = "Your voice profile is included in this archive."
PROFILE_NOT_FOUND = "Your voice profile was not found."
PEOPLE_EXCLUDED = "Voice samples from other people's profiles are not included."


class PartError(RuntimeError):
    pass


_ID = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"


class Approval(BaseModel):
    """The operator pins this one-ticket secret version in the job specification."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    ticket: str = Field(pattern=_ID)
    uid: str = Field(pattern=_ID)
    approval_id: str = Field(pattern=_ID)
    approval_note_id: str = Field(pattern=_ID)
    actor: str = Field(min_length=1, max_length=200)
    release: str = Field(pattern=r"^[a-f0-9]{40}$")
    issued_at: int
    expires_at: int
    audio: bool
    include_staging_audio: bool
    include_speech_profile: bool

    def check(self, now: float) -> None:
        if not self.issued_at <= now < self.expires_at <= self.issued_at + 4 * 3600:
            raise PartError("Approval expired or out of scope")
        if os.getenv("OMI_BACKEND_RELEASE_SHA") != self.release or not self.actor.strip():
            raise PartError("Unapproved release or operator")
        if not self.audio and (self.include_staging_audio or self.include_speech_profile):
            raise PartError("Inconsistent audio selection")


class Inventory:
    """Bound retained metadata and reject unknown generations before processing."""

    def __init__(self, client: Any):
        self._client = client
        self._count = 0

    def bucket(self, name: str):
        return self._client.bucket(name)

    def list_blobs(self, bucket: Any, *, prefix: str):
        for blob in self._client.list_blobs(bucket, prefix=prefix):
            self._count += 1
            if self._count > _MAX_ITEMS or not blob.generation:
                raise PartError("Unverifiable or oversized inventory")
            yield blob


def read_sealed(blob: Any) -> bytes:
    if not isinstance(blob.size, int) or not 0 < blob.size <= _MAX_SEALED:
        raise PartError("Sealed object exceeds single-object budget")
    data = blob.download_as_bytes(if_generation_match=blob.generation, raw_download=True)
    if len(data) != blob.size:
        raise PartError("Incomplete sealed object")
    return data


class _Readback:
    def __init__(self):
        self.sha = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> int:
        self.sha.update(data)
        self.size += len(data)
        return len(data)


class _Stream:
    """Intentionally unseekable so zipfile emits descriptors instead of rewinding."""

    def __init__(self, blob: Any, *, content_type: str = "application/zip"):
        self.blob = blob
        self.output = blob.open(
            "wb",
            chunk_size=_CHUNK,
            ignore_flush=True,
            if_generation_match=0,
            content_type=content_type,
            timeout=300,
        )
        self.size = 0
        self.sha = hashlib.sha256()

    def write(self, data: Any) -> int:
        if self.size + len(data) > _LIMIT:
            raise PartError("Archive exceeds hard ceiling")
        for i in range(0, len(data), _CHUNK):
            block = bytes(data[i : i + _CHUNK])
            self.output.write(block)
            self.sha.update(block)
            self.size += len(block)
        return len(data)

    def close(self) -> None:
        self.output.close()

    def flush(self) -> None:
        self.output.flush()

    def receipt(self):
        self.blob.reload()
        generation = self.blob.generation
        if self.blob.size != self.size or not generation:
            raise PartError("Missing or truncated part")
        copy = _Readback()
        self.blob.download_to_file(copy, if_generation_match=generation, raw_download=True)
        if copy.size != self.size or copy.sha.digest() != self.sha.digest():
            raise PartError("Staged part verification failed")
        return dict(
            name=self.blob.name,
            generation=str(generation),
            size=self.size,
            sha256=self.sha.hexdigest(),
        )


_AUDIO_FOLDERS = {
    "recordings",
    "chunks",
    "playback",
    "raw-live",
    "audio-outbox",
    "staging",
    "session_staging",
    "speech_profile",
}
_AUDIO_SUFFIXES = (".batch.bin", ".bin", ".opus", ".mp3", ".wav", ".enc")

_CHECKS = """Keep PARTS.sha256 and every part-*.zip together with their original names.
One ZIP opens independently even when another is missing. Check every ZIP before using the export.
If PARTS.sha256 is missing, ask Support for the complete set. Open it as text for file sizes and hashes.
Run the check in the folder with your downloads. Expect one OK per listed ZIP.

Windows PowerShell
$lines = @(Get-Content -LiteralPath PARTS.sha256 -ErrorAction Stop)
if ($lines[0] -notmatch '^# ([1-9][0-9]*) ZIP files') { throw 'Invalid PARTS.sha256' }
if ($lines.Count -ne (1 + 2 * [int]$Matches[1])) { throw 'Incomplete PARTS.sha256' }
for ($i = 2; $i -lt $lines.Count; $i += 2) {
    if ($lines[$i] -notmatch '^([0-9a-f]{64})  (part-[0-9]+[.]zip)$') { throw 'Invalid PARTS.sha256' }
    $file = $Matches[2]
    $expected = $Matches[1]
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { "Missing $file" }
    elseif ((Get-FileHash -LiteralPath $file -Algorithm SHA256 -ErrorAction Stop).Hash -ne $expected) { "Damaged $file" }
    else { "OK $file" }
}

macOS Terminal
shasum -a 256 -c --strict PARTS.sha256

Download any missing or damaged ZIP again. Extract each ZIP into a separate folder.
Account JSON is in part-0001.zip. The last ZIP contains the full export notes.
Open INDEX.html after extracting to find audio by conversation, date and original name.
When present, audio/audio_manifest.json maps archive_path to original_archive_path.
"""


class ZipParts:
    """Rotate between whole entries. Each ZIP has its own README and digests."""

    def __init__(self, bucket: Any, prefix: str):
        self.bucket = bucket
        self.prefix = prefix
        self.parts: list[dict[str, Any]] = []
        self.manifest: list[tuple[str, str]] = []
        self.audio: list[dict[str, Any]] = []
        self.generated_at: datetime
        self.timezone: str | None = None
        self.profile_notice = PROFILE_EXCLUDED
        self.exclusions = ""
        self._names: set[str] = set()
        self._paths: dict[str, str] = {}
        self.cards: dict[str, dict[str, tuple[str, Any]]] = {}
        self.staging_cards: dict[str, list[str]] = {}
        self._index_rows_bytes = 0

    def _start(self):
        name = f"{self.prefix}/part-{len(self.parts)+1:04d}.zip"
        self.sink = _Stream(self.bucket.blob(name))
        self.archive = zipfile.ZipFile(self.sink, "w", compression=zipfile.ZIP_STORED, allowZip64=True)

    def __enter__(self):
        self._start()
        return self

    def _close(self, success: bool):
        try:
            self.archive.close()
        finally:
            self.sink.close()
        if success:
            self.parts.append(self.sink.receipt())

    def __exit__(self, exc_type: Any, exc: Any, tb: Any):
        self._close(exc_type is None)

    def write_checklist(self) -> dict[str, Any]:
        # The digest of the last ZIP becomes available only after it closes.
        sink = _Stream(self.bucket.blob(f"{self.prefix}/PARTS.sha256"), content_type="text/plain")
        try:
            total = sum(part["size"] for part in self.parts)
            sink.write(f"# {len(self.parts)} ZIP files, {total} bytes total\n".encode("ascii"))
            for part in self.parts:
                name = part["name"].rsplit("/", 1)[-1]
                sink.write(f"# {name} {part['size']} bytes\n{part['sha256']}  {name}\n".encode("ascii"))
        finally:
            sink.close()
        return sink.receipt()

    def audio_manifest(self) -> bytes:
        # Original names are data inside the ZIP only. Both digests and audio metadata
        # must point at the same portable names used in the directory.
        for entry in self.audio:
            original = entry["archive_path"]
            entry["original_archive_path"] = original
            entry["archive_path"] = self._paths[original]
        self.manifest[:] = [
            (digest, name if name == "export.json" else self._paths[name]) for digest, name in self.manifest
        ]
        return dsar_export_audio.serialize_audio_manifest(
            generated_at=self.generated_at, account_time_zone=self.timezone, entries=self.audio
        )

    def readme(self, notes: str = "") -> bytes:
        return (
            f"Omi export, part {len(self.parts) + 1}\n{self.profile_notice}\n{PEOPLE_EXCLUDED}\n\n"
            f"{_CHECKS}\n{notes}\n{self.exclusions}\n"
        ).encode("utf-8")

    def _index_row(self, entry: dict[str, Any], staging_ids: list[str] | None = None) -> str:
        original = entry["original_archive_path"]
        path = escape(entry["archive_path"])
        ids = staging_ids or self.staging_cards.get(original) or [entry.get("conversation_id")]
        # A source can have several claimants. Deduplicate by card ID, never by title.
        cards = {cid: label for source in ids if source for cid, label in self.cards.get(source, {}).items()}
        labels: list[str] = []
        for cid, (title, start) in cards.items():
            date = dsar_export_audio.iso_utc(start) or "Start unknown"
            labels.append(
                f"<bdi>{escape(title or 'Untitled conversation')}</bdi> ({escape(date)}) <small><bdi>{escape(cid)}</bdi></small>"
            )
        if not labels:
            labels.append("Voice profile" if entry["category"] == "speech_profile" else "No linked conversation")
        captured = escape(entry.get("captured_at_utc") or "Unknown")
        if entry.get("timestamp_source") == "gcs_object_created_at":
            captured += " (file creation)"
        return (
            f'<tr><td><a href="{path}">{path}</a></td><td>{captured}</td>'
            f'<td>{"<br>".join(labels)}</td><td><bdi>{escape(original)}</bdi></td></tr>\n'
        )

    def _index_header(self, count: int) -> str:
        return (
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
            '<title>Omi audio index</title><style>body{font:16px/1.5 system-ui;margin:2rem}'
            'table{border-collapse:collapse;width:100%;table-layout:fixed}th,td{text-align:left;'
            'padding:.6rem;vertical-align:top;border-bottom:1px solid #ccc;overflow-wrap:anywhere}</style>'
            f'<h1>Audio in part {len(self.parts)+1}</h1><p>{count} files. All times are UTC.</p>'
            f'<p>{self.profile_notice}<br>{PEOPLE_EXCLUDED}</p>'
            '<table><thead><tr><th>File</th><th>Audio date</th><th>Conversation and start time</th>'
            '<th>Original archive path</th></tr></thead><tbody>\n'
        )

    def write_index(self) -> None:
        digest = hashlib.sha256()
        with self.archive.open("INDEX.html", "w", force_zip64=True) as out:

            def emit(text: str) -> None:
                data = text.encode("utf-8")
                digest.update(data)
                out.write(data)

            emit(self._index_header(len(self.audio)))
            for entry in self.audio:
                emit(self._index_row(entry))
            emit(_INDEX_END)
        self.manifest.append((digest.hexdigest(), "INDEX.html"))

    def _finish_part(self):
        for name, contents in (("audio/audio_manifest.json", self.audio_manifest()), ("README.txt", self.readme())):
            self.archive.writestr(name, contents)
            self.manifest.append((hashlib.sha256(contents).hexdigest(), name))
        self.write_index()
        self.archive.writestr("MANIFEST.sha256", "".join(f"{h}  {n}\n" for h, n in self.manifest))
        self._close(True)
        self._paths.clear()
        self.staging_cards.clear()
        self._index_rows_bytes = 0
        self.audio.clear()
        self.manifest.clear()
        self._start()

    def prepare(self, entry: dict[str, Any], size: Any, staging_ids: list[str] | None = None):
        name = entry["archive_path"]
        if (
            not isinstance(size, int)
            or not 0 < size <= _LIMIT - _RESERVE
            or len(self._names) >= _MAX_ITEMS
            or not name.startswith("audio/")
            or len(name.encode()) > 1024
            or any(c in name for c in "\r\n\\:\x00")
            or any(p in {"", ".", ".."} for p in name.split("/"))
            or name.casefold() in self._names
        ):
            raise PartError("Invalid, oversized or duplicate member")
        self._names.add(name.casefold())
        # A global sequence avoids collisions even across ZIPs, reserved device names,
        # normalization differences and equally named files in different directories.
        folder = name.split("/", 2)[1]
        if folder not in _AUDIO_FOLDERS:
            folder = "speech_profile" if name == "audio/speech_profile.wav" else "other"
        lower = name.lower()
        suffix = next((ext for ext in _AUDIO_SUFFIXES if lower.endswith(ext)), ".bin")
        path = f"audio/{folder}/file-{len(self._names):06d}{suffix}"

        # Measure the rendered row before streaming the member. Escaping and multiple
        # claimants can expand a label considerably. Keep only its byte count.
        preview = dict(entry, original_archive_path=name, archive_path=path)
        row_bytes = len(self._index_row(preview, staging_ids).encode("utf-8"))

        def fits() -> bool:
            framing = self._index_header(len(self.audio) + 1) + _INDEX_END
            index_bytes = len(framing.encode("utf-8")) + self._index_rows_bytes + row_bytes
            return self.sink.size + size + index_bytes <= _LIMIT - _RESERVE

        if self.sink.size >= _TARGET or not fits():
            self._finish_part()
            if not fits():
                raise PartError("Audio and its index exceed the part budget")
        self._paths[name] = path
        if staging_ids:
            self.staging_cards[name] = staging_ids
        self._index_rows_bytes += row_bytes

    def open(self, name: str, mode: Literal["w"], *, force_zip64: bool):
        path = name if name == "export.json" else self._paths[name]
        return self.archive.open(path, mode, force_zip64=force_zip64)

    def writestr(self, name: str, data: str | bytes):
        if name not in {"audio/audio_manifest.json", "README.txt", "MANIFEST.sha256"}:
            raise PartError("Unexpected archive metadata")
        self.archive.writestr(name, data)
