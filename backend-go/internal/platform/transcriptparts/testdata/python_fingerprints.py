"""Write Python _fingerprint vectors for Go's transcriptparts TestPythonFingerprints.

From backend/, with the test suite's synthetic secret:
  ENCRYPTION_SECRET=<SECRET below> .venv/bin/python -I \
    ../backend-go/internal/platform/transcriptparts/testdata/python_fingerprints.py \
    > ../backend-go/internal/platform/transcriptparts/testdata/python_fingerprints.json
"""
import json, sys, time
sys.path.insert(0, '.')
SECRET = 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv'
from utils import encryption
encryption.ENCRYPTION_SECRET = SECRET.encode()
encryption._DERIVED_KEY_CACHE = {}
from database import transcript_multipart as tm

uid = 'synthetic-uid-1'
now = time.time()
cases = []
def add(name, batch):
    evidence = tm._protect_part(uid, batch)
    assert evidence is not None, name
    protected, verified = evidence
    fp = tm._fingerprint(encryption.derive_key(uid), tm.ENCRYPTED_BODY_CODEC, verified)
    cases.append({'name': name, 'stored': json.dumps(protected), 'fingerprint': fp})

base = lambda i, text, **extra: {'id': f's{i}', 'text': text, 'speaker': 'SPEAKER_00', 'speaker_id': 0,
                                 'is_user': False, 'start': float(i), 'end': i + 0.5, 'person_id': None, **extra}
add('ascii', [base(0, 'plain words'), base(1, 'more words')])
add('non_ascii_and_html', [base(0, 'café – naïve 東京 😀'), base(1, 'a & b < c > d "q" \\ \n\t')])
add('floats', [base(0, 'x', start=3.0, end=1e-05), base(1, 'y', start=1e16, end=123456.789)])
add('sidecar', [base(0, 'with evidence', provider_speaker={'id': 2, 'scope': 'final:batch:abc', 'provider': 'deepgram', 'timing_store': 'batch'}),
                base(1, 'shadow', speaker_grouping_shadow={'label': 'B', 'score': 0.75})])
from copy import deepcopy

from utils.conversations import speaker_grouping_storage as sgs


def cap_case(name, total):
    """Two segments whose sidecar plaintexts sum to total bytes, and whether Python keeps them."""
    batch = [base(i, 'evidence', provider_speaker={'id': i, 'scope': 'final:batch:cap', 'pad': ''}) for i in range(2)]
    record = lambda segment: json.dumps({'id': segment['id'], 'values': {'provider_speaker': segment['provider_speaker']}})
    for segment, share in zip(batch, (total // 2, total - total // 2)):
        segment['provider_speaker']['pad'] = 'x' * (share - len(record(segment)))
    payloads = [record(segment) for segment in batch]
    assert sum(len(p.encode()) for p in payloads) == total
    protected = deepcopy(batch)
    sgs.protect_segments(protected, uid)
    caps.append({'name': name, 'payloads': payloads, 'kept': all(sgs.FIELD in s for s in protected)})


caps = []
cap_case('two_33_kib', 2 * 33 * 1024)
cap_case('at_64_kib', sgs.MAX_BYTES)
cap_case('one_over_64_kib', sgs.MAX_BYTES + 1)


def split_case(segments, blocks, pad):
    """A batch over the sidecar limits whole but within them once split for size: prepare_write
    limits each half from the original batch, so every part keeps its sidecars."""
    import hashlib, zlib
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    # Hex text compresses about twice, so the whole batch seals past MAX_PART_BYTES.
    text = lambda i: ''.join(hashlib.sha256(f'{i}:{j}'.encode()).hexdigest() for j in range(blocks))
    batch = [base(i, text(i), provider_speaker={'id': i, 'scope': 'final:batch:split', 'pad': 'x' * pad}) for i in range(segments)]
    whole = deepcopy(batch)
    sgs.protect_segments(whole, uid)
    assert not any(sgs.FIELD in s for s in whole), 'the whole batch must be over the sidecar limits'
    row = {'id': 'split-conversation', 'transcript_segments': batch, 'data_protection_level': 'enhanced'}
    plan = tm.prepare_write(uid, row, {}, {'transcript_segments': b'x' * (tm.INLINE_TARGET + 1)})
    manifest = plan['manifest']
    secret, aad = encryption.derive_key(uid), tm._body_aad(uid, row['id'])
    parts = []
    for blob in [plan['writes'][key] for key in manifest['parts']] + [manifest['tail']]:
        stored = json.loads(zlib.decompress(AESGCM(secret).decrypt(blob[:12], blob[12:], aad)))
        parts.append({'segments': len(stored), 'kept': all(sgs.FIELD in s for s in stored)})
    assert len(parts) > 1 and all(p['kept'] for p in parts), parts
    return {'segments': segments, 'blocks': blocks, 'pad': pad, 'parts': parts}


split = split_case(4, 4000, 20000)
json.dump({'secret': SECRET, 'owner': uid, 'now': now, 'cases': cases, 'sidecar_caps': caps, 'sidecar_split': split},
          sys.stdout, indent=1, ensure_ascii=True)
sys.stdout.write('\n')
