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
json.dump({'secret': SECRET, 'owner': uid, 'now': now, 'cases': cases}, sys.stdout, indent=1, ensure_ascii=True)
sys.stdout.write('\n')
