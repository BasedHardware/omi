"""With ``MEMORY_L1_JUDGEMENTS_ENABLED`` only asserted candidates bypass wording rules."""

import json
from types import SimpleNamespace

import pytest

from config.memory_l1_admission import MEMORY_L1_JUDGEMENTS_ENV
from models.transcript_segment import TranscriptSegment
from utils.conversations import quality_levers
from utils.llm import working_observations

SPANISH_STRANGER = 'David vive en Toledo desde hace años.'
NETHERLANDS = 'David lives in the Netherlands.'
QUOTE = 'we should renew the lease before March, I will do it'


def line(text='words', seconds=2.0):
    return TranscriptSegment(
        id='s', text=text, speaker='SPEAKER_01', speaker_id=1, is_user=False, start=0.0, end=seconds
    )


def drop(monkeypatch, content, support):
    monkeypatch.setattr(quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: [])
    return quality_levers.MemoryGate('synthetic', 'current', None).drop(
        {'content': content}, 'unknown', user_name='David', evidence_segments=[line()], support=support
    )


@pytest.mark.parametrize('support', ['not_literal', 'unclear'])
def test_an_unsupported_claim_in_any_language_is_dropped(monkeypatch, support):
    assert not drop(monkeypatch, SPANISH_STRANGER, support)  # off: no English pattern matches it
    monkeypatch.setenv(MEMORY_L1_JUDGEMENTS_ENV, 'true')
    assert drop(monkeypatch, SPANISH_STRANGER, support)


def test_only_enabled_assertions_bypass_wording_guards(monkeypatch):
    assert drop(monkeypatch, NETHERLANDS, 'asserted')
    monkeypatch.setenv(MEMORY_L1_JUDGEMENTS_ENV, 'true')
    assert not drop(monkeypatch, NETHERLANDS, 'asserted')


@pytest.mark.parametrize('support', [None, 'unknown'])
def test_unjudged_identity_still_needs_corroboration(monkeypatch, support):
    monkeypatch.setenv(MEMORY_L1_JUDGEMENTS_ENV, 'true')
    assert drop(monkeypatch, NETHERLANDS, support)


def test_the_extractor_asks_for_and_returns_the_judgements(monkeypatch):
    item = {
        'text': 'David will renew the lease before March.',
        'about': 'the user',
        'evidence_quotes': [QUOTE],
        'owner_voice': 'owner',
        'support': 'asserted',
    }
    seen = []

    def invoke(messages):
        seen.append(messages[0]['content'])
        return SimpleNamespace(content=json.dumps({'items': [item]}))

    def extract():
        return working_observations.extract_l1_memory_archive_items_from_text(
            uid='u',
            source_id='c',
            source_type='voice_transcript',
            text=QUOTE,
            persist_route_outcomes=False,
            llm=SimpleNamespace(invoke=invoke),
            strict=True,
        )[0]

    assert not hasattr(extract(), 'support') and 'JUDGE EACH ITEM' not in seen[-1]
    monkeypatch.setenv(MEMORY_L1_JUDGEMENTS_ENV, 'true')
    judged = extract()
    assert (judged.owner_voice, judged.support) == ('owner', 'asserted')
    assert 'JUDGE EACH ITEM' in seen[-1] and 'owner_voice' in seen[-1] and 'NOT LITERAL' not in seen[-1]
