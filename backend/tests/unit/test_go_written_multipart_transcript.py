"""Python reads a multipart transcript that the Go session writer stored.

The vector is backend-go/internal/platform/transcriptparts/testdata/go_written_vectors.json,
written by transcriptparts.Prepare (TRANSCRIPTPARTS_WRITE_VECTORS=1) with this suite's
synthetic ENCRYPTION_SECRET. Every part goes through Python's own checks: content address,
encrypted codec, decoded size, and the retirement lineage fingerprint.
"""

import base64
import json
from pathlib import Path
from typing import Any

import pytest

from database import transcript_multipart as tm
from database import transcript_part_retirement as retirement

VECTORS = (
    Path(__file__).resolve().parents[3]
    / 'backend-go/internal/platform/transcriptparts/testdata/go_written_vectors.json'
)


def _unwire(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {'bytes_b64'}:
            return base64.b64decode(value['bytes_b64'])
        return {key: _unwire(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_unwire(item) for item in value]
    return value


class _Snapshot:
    def __init__(self, key, blobs):
        self.id, self.exists = key, key in blobs
        self._data = {'blob': blobs[key]} if self.exists else None

    def to_dict(self):
        return self._data


class _Ref:
    def __init__(self, key, store):
        self.id, self._store = key, store

    def collection(self, _):
        return self._store


class _Store:
    """Stands in for Firestore so _load_part_snapshots runs its checks on the stored blobs."""

    def __init__(self, blobs):
        self.blobs = blobs

    def collection(self, _):
        return self

    def document(self, key):
        return _Ref(key, self)

    def get_all(self, references, **_):
        return [_Snapshot(ref.id, self.blobs) for ref in references]


@pytest.fixture
def vector(monkeypatch):
    from utils import encryption

    data = json.loads(VECTORS.read_text())
    # The vector is sealed under a synthetic secret. Key the owner with it for this test only.
    monkeypatch.setattr(encryption, 'ENCRYPTION_SECRET', data['secret'].encode())
    monkeypatch.setattr(encryption, '_DERIVED_KEY_CACHE', {})
    return data


def test_python_reads_every_go_written_part(vector, monkeypatch):
    manifest = _unwire(vector['manifest'])
    blobs = {}
    for encoded in vector['parts_b64']:
        blob = base64.b64decode(encoded)
        blobs[tm.part_id(blob)] = blob
    monkeypatch.setattr(tm, 'get_data_plane_firestore_client', lambda: _Store(blobs))

    parsed = tm.Manifest.parse(manifest)
    segments = [segment for part in parsed.decode(vector['owner']) for segment in part]

    assert parsed.conversation_id == vector['conversation_id']
    assert parsed.uses_encrypted_codec()
    assert segments == vector['segments']
    live = retirement.live_ids(manifest, cid=vector['conversation_id'])
    assert retirement.live_fingerprint(live) == vector['tracked']


def test_go_stores_pythons_fingerprint_for_every_part(vector, monkeypatch):
    """A later Python edit reuses each unchanged Go-written part instead of rewriting it."""
    from utils.encryption import derive_key

    manifest = _unwire(vector['manifest'])
    blobs = {}
    for encoded in vector['parts_b64']:
        blob = base64.b64decode(encoded)
        blobs[tm.part_id(blob)] = blob
    monkeypatch.setattr(tm, 'get_data_plane_firestore_client', lambda: _Store(blobs))

    parts = list(tm.Manifest.parse(manifest).decode(vector['owner']))
    prints = []
    for part in parts:
        evidence = tm._protect_part(vector['owner'], part)  # pyright: ignore[reportPrivateUsage]
        assert evidence is not None
        prints.append(
            tm._fingerprint(  # pyright: ignore[reportPrivateUsage]
                derive_key(vector['owner']), tm.ENCRYPTED_BODY_CODEC, evidence[1]
            )
        )
    assert any('speaker_grouping_internal' in segment for part in parts for segment in part)
    assert prints == [*manifest['fingerprints'], manifest['tail_fingerprint']]


def test_python_refuses_a_go_written_part_that_was_changed(vector, monkeypatch):
    manifest = _unwire(vector['manifest'])
    blobs = {}
    for encoded in vector['parts_b64']:
        blob = base64.b64decode(encoded)
        blobs[tm.part_id(blob)] = blob
    first = manifest['parts'][0]
    blobs[first] = blobs[first][:-1] + bytes([blobs[first][-1] ^ 1])
    monkeypatch.setattr(tm, 'get_data_plane_firestore_client', lambda: _Store(blobs))

    with pytest.raises(tm.InvalidMultipartTranscript):
        list(tm.Manifest.parse(manifest).decode(vector['owner']))
