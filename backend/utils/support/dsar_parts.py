"""Private, create-only GCS staging for independent DSAR ZIP64 parts."""

from __future__ import annotations

import hashlib
import os
import zipfile
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from utils.support import dsar_export_audio

_GIB = 1024**3
_TARGET = 14 * _GIB
_LIMIT = 20 * _GIB
_RESERVE = 256 * 1024**2  # Central directory, manifests, labels.
_MAX_ITEMS = 200_000
_MAX_SEALED = 128 * 1024**2
_CHUNK = 8 * 1024**2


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

    def __init__(self, blob: Any):
        self.blob = blob
        self.output = blob.open(
            "wb",
            chunk_size=_CHUNK,
            ignore_flush=True,
            if_generation_match=0,
            content_type="application/zip",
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
        self._names: set[str] = set()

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

    def _finish_part(self):
        data = dsar_export_audio.serialize_audio_manifest(
            generated_at=self.generated_at, account_time_zone=self.timezone, entries=self.audio
        )
        for name, contents in (
            ("audio/audio_manifest.json", data),
            (
                "README.txt",
                b"Omi export. Open each ZIP separately. Account JSON is in part 1. See the final part for the full export notes.\n",
            ),
        ):
            self.archive.writestr(name, contents)
            self.manifest.append((hashlib.sha256(contents).hexdigest(), name))
        self.archive.writestr("MANIFEST.sha256", "".join(f"{h}  {n}\n" for h, n in self.manifest))
        self._close(True)
        self.audio.clear()
        self.manifest.clear()
        self._start()

    def prepare(self, name: str, size: Any):
        if (
            not isinstance(size, int)
            or not 0 < size <= _LIMIT - _RESERVE
            or len(self._names) >= _MAX_ITEMS
            or len(name.encode()) > 1024
            or any(c in name for c in "\r\n\\:\x00")
            or any(p in {"", ".", ".."} for p in name.split("/"))
            or name.casefold() in self._names
        ):
            raise PartError("Invalid, oversized or duplicate member")
        self._names.add(name.casefold())
        if self.sink.size >= _TARGET or self.sink.size + size > _LIMIT - _RESERVE:
            self._finish_part()

    def open(self, name: str, mode: Literal["w"], *, force_zip64: bool):
        return self.archive.open(name, mode, force_zip64=force_zip64)

    def writestr(self, name: str, data: str | bytes):
        self.archive.writestr(name, data)
