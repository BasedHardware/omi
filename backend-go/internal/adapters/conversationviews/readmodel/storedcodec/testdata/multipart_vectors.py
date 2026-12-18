"""Write multipart_vectors.json: multipart transcripts sealed by Python's current writer.

Run from backend/ with a synthetic secret (never a real one) and no cloud credentials:

    ENCRYPTION_SECRET=omi-synthetic-test-secret-0123456789abcdef GOOGLE_APPLICATION_CREDENTIALS=/dev/null \
        PYTHONPATH=. .venv/bin/python ../backend-go/internal/adapters/conversationviews/readmodel/storedcodec/testdata/multipart_vectors.py

transcript_multipart.prepare_write seals every part and the tail with owner_encrypted_binary_v2
(AES-GCM, associated data [format, codec, uid, conversation_id]). Each case records the manifest,
the stored part blobs, and what Python's Manifest.decode returns for the reading owner: the
flattened segments, or null when it raises. storedcodec.Transcript must agree on every case.
"""

import base64
import json
import os
import sys

from database import transcript_multipart as tm

OWNER = 'synthetic-uid-1'


def segments(n):
    return [{'id': f's{i}', 'text': f'word {i}', 'speaker': 'SPEAKER_00', 'speaker_id': 0,
             'is_user': False, 'start': float(i), 'end': i + 0.5} for i in range(n)]


def written(cid):
    row = {'id': cid, 'transcript_segments': segments(200), 'data_protection_level': 'enhanced',
           tm.DOCUMENT_OVERFLOW: True}
    prepared = tm.prepare_write(OWNER, row, {}, {'transcript_segments': 'inline'})
    return prepared['manifest'], prepared['writes']


class _Snapshot:
    def __init__(self, key, writes):
        self.id, self.exists = key, key in writes
        self._data = {'blob': writes[key]} if self.exists else None

    def to_dict(self):
        return self._data


class _Store:
    """Stands in for Firestore so Python's own part checks (_load_part_snapshots) run."""

    def __init__(self, writes):
        self.writes = writes

    def collection(self, _):
        return self

    def document(self, key):
        return _Ref(key)

    def get_all(self, references, **_):
        return [_Snapshot(ref.id, self.writes) for ref in references]


class _Ref:
    def __init__(self, key):
        self.id = key

    def collection(self, _):
        return _Store(None)


def decode(uid, manifest, writes):
    try:
        parsed = tm.Manifest.parse(manifest)
        original = tm.get_data_plane_firestore_client
        tm.get_data_plane_firestore_client = lambda: _Store(writes)
        try:
            return [segment for part in parsed.decode(uid) for segment in part]
        finally:
            tm.get_data_plane_firestore_client = original
    except (ValueError, TypeError):
        return None


def wire(value):
    if isinstance(value, bytes):
        return {'bytes_b64': base64.b64encode(value).decode()}
    if isinstance(value, dict):
        return {key: wire(item) for key, item in value.items()}
    if isinstance(value, list):
        return [wire(item) for item in value]
    return value


def case(name, uid, manifest, writes):
    return {'name': name, 'owner': uid, 'manifest': wire(manifest),
            'parts': [wire(writes.get(key)) for key in manifest['parts']],
            'python_segments': decode(uid, manifest, writes)}


def flipped(blob, index):
    raw = bytearray(blob)
    raw[index] ^= 1
    return bytes(raw)


def main():
    manifest, writes = written('c1')
    odd, odd_writes = written('c<é"1')
    first = manifest['parts'][0]
    cases = [
        case('valid', OWNER, manifest, writes),
        case('valid_non_ascii_conversation_id', OWNER, odd, odd_writes),
        case('wrong_owner', 'synthetic-uid-2', manifest, writes),
        case('tampered_aad_conversation_id', OWNER, {**manifest, 'conversation_id': 'c2'}, writes),
        case('tampered_tail_ciphertext', OWNER, {**manifest, 'tail': flipped(manifest['tail'], 20)}, writes),
        case('tampered_tail_tag', OWNER, {**manifest, 'tail': flipped(manifest['tail'], -1)}, writes),
        case('truncated_tail', OWNER, {**manifest, 'tail': manifest['tail'][:40]}, writes),
        case('tampered_part_blob', OWNER, manifest, {**writes, first: flipped(writes[first], 20)}),
        case('part_absent', OWNER, manifest, {k: v for k, v in writes.items() if k != first}),
    ]
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'multipart_vectors.json')
    with open(out, 'w') as f:
        json.dump({'secret': os.environ['ENCRYPTION_SECRET'], 'cases': cases}, f, indent=1, ensure_ascii=True)
        f.write('\n')
    print(f'wrote {len(cases)} cases to {out}', file=sys.stderr)


if __name__ == '__main__':
    main()
