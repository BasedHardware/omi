"""First multipart publication when metadata pushes a locked row over the document limit."""

import base64
import random

import pytest

from database import conversations, conversations_v3, conversations_v3_leases, transcript_multipart
from database.conversations import _prepare_conversation_for_write as real_prepare
from database.conversations_v3_row_codec import CHECKED_ENCODING, HARD_DOCUMENT_LIMIT
from tests.unit.test_conversations_v3_claim_growth import UID, owners_import, path, strict  # noqa: F401
from utils.conversations.v3 import Conflict, UnlockedPage, service, size_check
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


@pytest.mark.parametrize('segments', [1, 192], ids=['single_part', 'parent_still_too_large'])
def test_unusable_first_conversion_preserves_size_quarantine(strict, monkeypatch, segments):
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', 'all')
    monkeypatch.setattr(conversations, '_prepare_conversation_for_write', real_prepare)
    # StrictFirestore references use tuple paths where the SDK supplies a slash-separated string.
    monkeypatch.setattr(
        conversations_v3,
        'estimate_firestore_document_bytes',
        lambda data, parts: estimate_firestore_document_bytes(data, '/'.join(parts)),
    )
    token = conversations_v3_leases.acquire(UID, 'builder', firestore_client=strict)
    prior = {'id': 'card', 'status': 'completed', 'v3_derived': True, 'v3_recording_ids': ['source']}
    strict.rows[path('card')] = prior.copy()
    strict.rows[path('source')] = {'id': 'source', 'recording': True, 'v3_pending': True, 'status': 'completed'}
    recordings = {'source': {**strict.rows[path('source')], '_v3_revision': 1}}
    existing = {'card': {**prior, '_v3_revision': 1}}
    rng = random.Random(7)
    row = {
        **prior,
        'metadata': 'm' * (950 * 1024),
        'transcript_segments': [
            {'id': str(i), 'start': i, 'end': i + 1, 'text': rng.randbytes(120_000 // segments).hex()}
            for i in range(segments)
        ],
    }
    size_check.check(UID, [row], existing, multipart=True)
    with pytest.raises(Conflict, match='document_too_large') as caught:
        service._commit(UID, token, recordings, existing, [row], [])
    assert caught.value.size_commit == (recordings, existing, [row])
    assert service.size_error_document(caught.value.__cause__) == 'card'
    page = UnlockedPage(seeds=(1, 0), pending_ids=('source',))
    assert service._quarantine_park(caught.value, 1, page) == {'quarantine': ('source',)}
    assert strict.rows[path('card')] == prior
    assert strict.rows[path('source')]['v3_pending']


def test_closed_pilot_requires_one_explicit_uid_without_general_writes(monkeypatch):
    from config import conversations_v3 as config

    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_RECLAIM', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'closed')
    for cohort in (
        '',
        'all',
        'pct:100',
        'uid:other',
        'uid:synthetic,pct:0',
        'uid:synthetic,uid:other',
        'uid:synthetic,bad',
    ):
        monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', cohort)
        assert not config.closed_multipart_pilot(UID)
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', f'uid:{UID}')
    assert config.closed_multipart_pilot(UID)
    assert not config.multipart_transcript_write_enabled(UID)
    assert not config.multipart_transcript_reclamation_enabled()
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'off')
    assert not config.closed_multipart_pilot(UID)
    monkeypatch.delenv('CONVERSATIONS_V3_MULTIPART_WRITES')
    monkeypatch.setenv('CONVERSATIONS_V3_TRANSCRIPT_SIZE_CAP', 'on')
    assert not config.closed_multipart_pilot(UID)


@pytest.mark.parametrize(
    'change',
    [
        {'status': 'in_progress'},
        {'v3_unlocked': True},
        {'visibility': 'public'},
        {'visibility': 'shared'},
        {'backfilled': True},
        {'v3_derived': False},
        {'is_locked': True},
        {'deleted': True},
        {'pre_pairing_quarantined': True},
        {'transcript_segments': [{'recurring_voice_id': 'link'}]},
        {'_v3_absorbed': ['other']},
    ],
)
def test_closed_pilot_refuses_other_cards(monkeypatch, change):
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITES', 'closed')
    monkeypatch.setenv('CONVERSATIONS_V3_MULTIPART_WRITE_COHORT', f'uid:{UID}')
    prior = dict(id='card', status='completed', v3_derived=True)
    row = {**prior, **change}
    monkeypatch.setattr(
        size_check,
        'prepare',
        lambda *_: ({'transcript_segments': b'inline'}, 500, HARD_DOCUMENT_LIMIT + 1, True, False, None),
    )
    size_check.check(UID, [row], {'card': prior})
    assert transcript_multipart.DOCUMENT_OVERFLOW not in row and CHECKED_ENCODING not in row


@pytest.mark.parametrize(
    'change',
    [
        {'status': 'in_progress'},
        {'pre_pairing_quarantined': True},
        {'pre_pairing_quarantine_hold': True},
        {'home_hidden_reason': 'pre_account_untrusted_capture'},
        {'home_hidden': True},
        {'v3_audio_purge_pending': True},
        {'record_audio_removal_pending': True},
        {'visibility': 'public'},
        {'is_locked': True},
        {'backfilled': True},
        {'v3_backfill_prior': 'old'},
    ],
)
def test_closed_pilot_excludes_ineligible_source_and_card(change):
    from database.conversations_v3_row_codec import closed_source

    assert not closed_source({'status': 'completed', 'recording': True, **change})
    assert not transcript_multipart.closed_card({'status': 'completed', 'v3_derived': True, **change})
