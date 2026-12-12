"""First multipart publication when metadata pushes a locked row over the document limit."""

import base64
import random

import pytest

from database import transcript_multipart
from database.conversations_v3_row_codec import CHECKED_ENCODING, HARD_DOCUMENT_LIMIT
from utils.conversations.v3 import size_check
from utils.firestore_document_size import estimate_firestore_document_bytes


@pytest.mark.parametrize(('level', 'noise'), [('standard', 3800), ('enhanced', 1420)])
def test_locked_document_overflow_with_intact_evidence_selects_parts(level, noise):
    rng = random.Random(42)
    uid, cid = 'synthetic', 'locked'
    prior = {'id': cid, 'status': 'completed'}
    row = {
        **prior,
        'data_protection_level': level,
        'metadata': 'm' * (340 * 1024),
        'transcript_segments': [
            {'id': str(i), 'start': i, 'end': i + 1, 'text': base64.b64encode(rng.randbytes(noise)).decode()}
            for i in range(192)
        ],
    }
    encoded, field, document, kept, failed, _ = size_check.prepare(uid, row, prior)
    assert kept and not failed
    assert 700 * 1024 < field < transcript_multipart.INLINE_TARGET
    assert document > HARD_DOCUMENT_LIMIT
    assert size_check.check(uid, [row], {cid: prior}, multipart=False) == (set(), {cid})
    assert size_check.check(uid, [row], {cid: prior}, multipart=True) == (set(), set())
    encoded = row[CHECKED_ENCODING]
    candidate = transcript_multipart.prepare_write(uid, row, prior, encoded)
    assert candidate and candidate['writes']
    parent = {**encoded, 'transcript_segments': candidate['manifest'], 'transcript_parts_present': True}
    assert estimate_firestore_document_bytes(parent, f'users/{uid}/conversations/{cid}') < 900 * 1024

    # A smaller replan of the same row must not inherit the first conversion decision.
    row['metadata'] = 'm' * (240 * 1024)
    assert size_check.check(uid, [row], {cid: prior}, multipart=True) == (set(), set())
    assert transcript_multipart.prepare_write(uid, row, prior, row[CHECKED_ENCODING]) is None


@pytest.mark.parametrize('case', ['at_limit', 'unlocked', 'new', 'recurring', 'codec_failure'])
def test_document_size_does_not_bypass_existing_inline_rules(monkeypatch, case):
    segment = {'start': 0, 'end': 1, 'text': 'Synthetic speech'}
    if case == 'recurring':
        segment['recurring_voice_id'] = 'revocable'
    row = {'id': 'card', 'transcript_segments': [segment]}
    prior = {'status': 'in_progress' if case == 'unlocked' else 'completed'}
    existing = {} if case == 'new' else {'card': prior}
    document = HARD_DOCUMENT_LIMIT + int(case != 'at_limit')
    encoded = {'transcript_segments': b'inline'}
    monkeypatch.setattr(size_check, 'prepare', lambda *_: (encoded, 6, document, True, case == 'codec_failure', None))

    _, hard = size_check.check('synthetic', [row], existing, multipart=True)
    assert hard == (set() if case == 'at_limit' else {'card'})
    assert not transcript_multipart.should_partition(row, existing.get('card'), encoded)
