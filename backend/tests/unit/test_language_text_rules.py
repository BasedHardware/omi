"""Word-count rules over 300 invented texts in 25 languages. Offline; Go reads the same fixture."""

import json
from pathlib import Path

import pytest

from config.memory_l1_admission import L1_MIN_OWNER_WORDS
from models.transcript_segment import TranscriptSegment
from tests.unit.test_process_conversation_free_tier_branch import _existing_desktop
from utils.conversations import l1_admission
from utils.conversations.v3.word_floor import text_word_count
from utils.stt.transcript_admission import hallucination_rule

TEXTS = json.loads((Path(__file__).parents[1] / 'fixtures/language_text_rules.json').read_text(encoding='utf-8'))[
    'texts'
]
# Lao, Khmer, Burmese and Tibetan are in the set, but no counter reads their letters yet.
SUPPORTED = [row for row in TEXTS if row.get('supported', True)]
PARAGRAPHS = [row for row in SUPPORTED if row['id'].endswith('-paragraph')]


def _owner_says(text):
    conversation = _existing_desktop('language-rules')
    conversation.transcript_segments = [
        TranscriptSegment(
            id='owner',
            speaker_id=0,
            speaker_id_scope='synthetic:0',
            text=text,
            is_user=True,
            speaker_identity_status='user',
            speaker_match_source='conversation_voice',
            start=0.0,
            end=60.0,
        )
    ]
    return conversation


def test_the_set_covers_its_languages():
    assert len(TEXTS) == 300
    assert len({row['lang'] for row in TEXTS}) == 25
    assert {row['lang'] for row in TEXTS} - {row['lang'] for row in SUPPORTED} == {'lo', 'km', 'my', 'bo'}


def test_every_text_counts_at_least_the_words_a_reader_hears():
    assert not [row['id'] for row in SUPPORTED if text_word_count(row['text']) < row['words']]


def test_unsupported_languages_keep_the_whitespace_count():
    for row in TEXTS:
        if row not in SUPPORTED:
            assert text_word_count(row['text']) == len(row['text'].split()), row['id']


def test_counts_match_the_go_counter():
    assert {row['id']: text_word_count(row['text']) for row in TEXTS} == {row['id']: row['count'] for row in TEXTS}


def test_spaced_languages_keep_the_whitespace_count():
    for row in TEXTS:
        if row['spaced'] and row['lang'] != 'ko':
            assert text_word_count(row['text']) == len(row['text'].split()), row['id']


@pytest.mark.parametrize('row', PARAGRAPHS, ids=lambda row: row['lang'])
def test_the_memory_floor_admits_what_a_reader_calls_thirty_words(row):
    skipped = l1_admission.skip_reason(_owner_says(row['text']))
    if row['words'] >= L1_MIN_OWNER_WORDS:
        assert skipped is None


def test_english_memory_floor_is_unchanged():
    english = [row for row in TEXTS if row['lang'] == 'en']
    for row in english:
        expected = l1_admission.SHORT_OWNER_SPEECH if len(row['text'].split()) < L1_MIN_OWNER_WORDS else None
        assert l1_admission.skip_reason(_owner_says(row['text'])) == expected, row['id']


def test_a_single_statement_is_never_a_repeat_loop():
    for row in TEXTS:
        if not row['repeats']:
            assert hallucination_rule({'text': row['text']}) is None, row['id']
