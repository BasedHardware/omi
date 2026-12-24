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
json.dump({'secret': SECRET, 'owner': uid, 'now': now, 'cases': cases, 'sidecar_caps': caps}, sys.stdout, indent=1, ensure_ascii=True)
sys.stdout.write('\n')
