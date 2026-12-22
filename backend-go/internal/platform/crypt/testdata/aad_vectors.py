"""Write aad_vectors.json: AES-GCM envelopes with associated data, sealed and judged by Python.

Run from backend/ with a synthetic secret (never a real one):

    ENCRYPTION_SECRET=omi-synthetic-test-secret-0123456789abcdef \
        PYTHONPATH=. .venv/bin/python ../backend-go/internal/platform/crypt/testdata/aad_vectors.py

Each case records the envelope, the associated data Python's recurring-voice profile uses
(database/recurring_voices.py:_aad), whether Python's open_profile opens it, and the
plaintext when AES-GCM accepts it. crypt.Codec.OpenAAD must agree on every case.
"""

import base64
import json
import os
import sys

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from database import recurring_voices as rv
from utils import encryption
from utils.speakers import auto_enroll as pools

UID = 'synthetic-uid-1'
NOW = 1_765_000_000.0


def profile():
    vector = [((i * 7) % 11 - 5) / 10.0 + 0.01 for i in range(pools.DIM)]
    return {
        'state': 'recurring',
        'entries': [
            {'vector': vector, 'conversation_id': 'c1', 'at': NOW - 86400},
            {'vector': vector[::-1], 'conversation_id': 'c2', 'at': NOW},
        ],
    }


def plaintext(uid, aad, envelope):
    try:
        raw = base64.b64decode(envelope, validate=True)
        return base64.b64encode(AESGCM(encryption.derive_key(uid)).decrypt(raw[:12], raw[12:], aad)).decode()
    except (InvalidTag, ValueError):
        return None


def case(name, uid, voice_id, envelope):
    aad = rv._aad(uid, voice_id)
    return {
        'name': name,
        'uid': uid,
        'aad_b64': base64.b64encode(aad).decode(),
        'envelope': envelope,
        'python_open_profile_ok': rv.open_profile(uid, voice_id, envelope) is not None,
        'plaintext_b64': plaintext(uid, aad, envelope),
    }


def main():
    sealed = rv.seal(UID, 'v1', profile())
    odd_id = 'v<é"2'
    sealed_odd = rv.seal(UID, odd_id, profile())
    raw = bytearray(base64.b64decode(sealed))
    raw[-1] ^= 1
    tampered = base64.b64encode(bytes(raw)).decode()
    no_aad = encryption.encrypt(json.dumps({'v': 1}), UID)
    cases = [
        case('valid', UID, 'v1', sealed),
        case('valid_non_ascii_voice_id', UID, odd_id, sealed_odd),
        case('wrong_voice_id', UID, 'v2', sealed),
        case('wrong_uid', 'synthetic-uid-2', 'v1', sealed),
        case('tampered_tag', UID, 'v1', tampered),
        case('empty', UID, 'v1', ''),
        case('shorter_than_nonce_and_tag', UID, 'v1', base64.b64encode(os.urandom(20)).decode()),
        case('not_base64', UID, 'v1', 'not base64!'),
        case('sealed_without_aad', UID, 'v1', no_aad),
    ]
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'aad_vectors.json')
    with open(out, 'w') as f:
        json.dump({'secret': os.environ['ENCRYPTION_SECRET'], 'cases': cases}, f, indent=1, ensure_ascii=True)
        f.write('\n')
    print(f'wrote {len(cases)} cases to {out}', file=sys.stderr)


if __name__ == '__main__':
    main()
