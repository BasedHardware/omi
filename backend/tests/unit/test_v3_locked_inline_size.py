"""The same closed Home card can fit if the inline transcript uses compact JSON."""

import json
import random
from datetime import timedelta

import pytest

from database import conversations, conversations_v3_leases, transcript_pointer
from database.conversations import _prepare_conversation_for_write as real_prepare
from database.conversations_v3_row_codec import CHECKED_ENCODING, HARD_DOCUMENT_LIMIT, staged_sizes
from tests.unit.test_conversations_v3_claim_growth import T0, UID, owners_import, path, strict  # noqa: F401
from utils.conversations import speaker_grouping_storage
from utils.conversations.v3 import service, size_check


def card(level):
    rng = random.Random(28)
    words = [''.join(rng.choices('абвгдеёжзийклмнопрстуфхцчшщыьэюя', k=8)) for _ in range(1400)]
    count = 430 if level == 'enhanced' else 900
    prior = dict(
        id='card',
        status='completed',
        v3_derived=True,
        v3_recording_ids=['source'],
        data_protection_level=level,
        started_at=T0,
        finished_at=T0 + timedelta(seconds=count),
    )
    segments = [
        dict(
            id=str(i),
            start=i,
            end=i + 0.75,
            text=' '.join(rng.choices(words, k=14)),
            speaker='SPEAKER_00',
            is_user=True,
            translations=[{'lang': 'zh', 'text': '你好 👋'}],
        )
        for i in range(count)
    ]
    segments[0]['provider_speaker'] = {
        'provider': 'soniox',
        'id': 0,
        'scope': 'final:batch:fixture:0',
        'timing_store': 'batch',
    }
    row = dict(prior, transcript_segments=segments, metadata='')
    _, _, size = size_check.sizes(UID, row, prior)
    row['metadata'] = 'm' * (HARD_DOCUMENT_LIMIT + 8192 - size)
    return row, prior


def decode(encoded):
    segments = transcript_pointer.decode_stored_transcript(
        UID, encoded['transcript_segments'], encoded['transcript_segments_compressed'], require_decryption=True
    )
    assert speaker_grouping_storage.reveal_segments(segments, UID)
    assert segments[0]['provider_speaker']['scope'] == 'final:batch:fixture:0'
    return segments


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
def test_existing_card_commits_same_segments_and_clears_pending(strict, monkeypatch, level):
    monkeypatch.setattr(conversations, '_prepare_conversation_for_write', real_prepare)
    monkeypatch.delenv('CONVERSATIONS_V3_MULTIPART_WRITES', raising=False)
    row, prior = card(level)
    original, field, size = size_check.sizes(UID, row, prior)
    assert field < size_check.HARD_FIELD_LIMIT and size > HARD_DOCUMENT_LIMIT
    strict.rows[path('card')] = prior.copy()
    strict.rows[path('source')] = {'id': 'source', 'recording': True, 'v3_pending': True, 'status': 'completed'}
    recordings = {'source': {**strict.rows[path('source')], '_v3_revision': 1}}
    existing = {'card': {**prior, '_v3_revision': 1}}
    token = conversations_v3_leases.acquire(UID, 'builder', firestore_client=strict)
    size_check.check(UID, [row], existing)
    service._commit(UID, token, recordings, existing, [row], [])
    stored = strict.rows[path('card')]
    assert not strict.rows[path('source')].get('v3_pending')
    assert stored['transcript_segments'] == row[CHECKED_ENCODING]['transcript_segments']
    assert isinstance(stored['transcript_segments'], str if level == 'enhanced' else bytes)
    assert json.dumps(decode(stored)) == json.dumps(decode(original))
    assert size_check.evidence_kept(UID, row, stored) == (True, False)
    assert stored['metadata'] == original['metadata']
    assert staged_sizes(stored, '/'.join(path('card')))[1] <= HARD_DOCUMENT_LIMIT


@pytest.mark.parametrize(
    'case',
    ['new', 'unlocked', 'shared', 'multipart', 'recurring', 'evidence', 'failed', 'chosen', 'fits', 'oversize_field'],
)
def test_only_attempts_compaction_for_verified_locked_inline_overflow(case, monkeypatch):
    row = dict(id='card', transcript_segments=[{'start': 0, 'end': 1, 'text': 'ok'}])
    prior = dict(status='in_progress' if case == 'unlocked' else 'completed')
    if case == 'shared':
        prior['visibility'] = 'shared'
    if case == 'recurring':
        row['transcript_segments'][0]['recurring_voice_id'] = 'voice'
    if case == 'multipart':
        prior['transcript_parts_present'] = True
    if case == 'chosen':
        row[size_check.CHOICE] = ({'one'}, set())
    encoded = {'transcript_segments_compressed': True, 'transcript_segments': b'compressed'}
    field = size_check.HARD_FIELD_LIMIT + 1 if case == 'oversize_field' else 80
    document = HARD_DOCUMENT_LIMIT + int(case != 'fits')
    monkeypatch.setattr(
        size_check, 'prepare', lambda *_: (encoded, field, document, case != 'evidence', case == 'failed', None)
    )
    monkeypatch.setattr(
        conversations, 'decode_transcript_segments_blob', lambda *a, **kw: pytest.fail('unexpected extra decode')
    )
    _, hard = size_check.check(UID, [row], {} if case == 'new' else {'card': prior})
    assert hard == (set() if case == 'fits' else {'card'})


@pytest.mark.parametrize('fault', ['encode', 'mismatch', 'truncated', 'still_too_big', 'wrong_protection'])
def test_bad_or_insufficient_rewrite_keeps_original_refusal(monkeypatch, fault):
    row, prior = card('enhanced')
    original = conversations._protect_json_value
    if fault == 'still_too_big':
        row['metadata'] = 'x' * HARD_DOCUMENT_LIMIT

    def protect(value, uid, level, **kwargs):
        if not kwargs.get('compact'):
            return original(value, uid, level)
        if fault == 'encode':
            raise ValueError('codec unavailable')
        if fault == 'truncated':
            return 'bad'
        if fault == 'mismatch':
            return original(value[:-1], uid, level, compact=True)
        return original(value, uid, 'standard' if fault == 'wrong_protection' else level, compact=True)

    monkeypatch.setattr(conversations, '_protect_json_value', protect)
    assert size_check.check(UID, [row], {'card': prior}) == (set(), {'card'})
    assert CHECKED_ENCODING not in row


@pytest.mark.parametrize('level', ['standard', 'enhanced'])
@pytest.mark.parametrize('change', ['speaker', 'translation'])
def test_editing_rescued_card_does_not_reinflate_transcript(level, change):
    row, prior = card(level)
    size_check.check(UID, [row], {'card': prior})
    saved = row[CHECKED_ENCODING]
    segments = decode(saved)
    if change == 'speaker':
        segments[1]['is_user'] = False
    else:
        segments[1]['translations'].append({'lang': 'es', 'text': 'Una prueba.'})
    patch = conversations.encode_conversation_for_write(
        UID, {'transcript_segments': segments}, level, conversation_state=saved
    )
    assert staged_sizes({**saved, **patch}, '/'.join(path('card')))[1] <= HARD_DOCUMENT_LIMIT
    assert json.dumps(decode(patch)) == json.dumps(segments)
