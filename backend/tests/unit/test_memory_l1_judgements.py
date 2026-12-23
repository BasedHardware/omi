"""With ``MEMORY_L1_JUDGEMENTS_ENABLED`` assertions still need source evidence."""

import json
from types import SimpleNamespace

import pytest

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


def drop(monkeypatch, content, support, *, judged=False):
    monkeypatch.setattr(quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: [])
    return quality_levers.MemoryGate('synthetic', 'current', None, judged=judged).drop(
        {'content': content}, 'unknown', user_name='David', evidence_segments=[line()], support=support
    )


@pytest.mark.parametrize('support', ['not_literal', 'unclear'])
def test_an_unsupported_claim_in_any_language_is_dropped(monkeypatch, support):
    assert not drop(monkeypatch, SPANISH_STRANGER, support)  # off: no English pattern matches it
    assert drop(monkeypatch, SPANISH_STRANGER, support, judged=True)


def test_assertions_cannot_replace_identity_evidence(monkeypatch):
    assert drop(monkeypatch, NETHERLANDS, 'asserted')
    assert drop(monkeypatch, NETHERLANDS, 'asserted', judged=True)


def test_only_judged_assertions_bypass_spec_pattern(monkeypatch):
    spec = 'The puzzle should make lanterns burn oil as well as give light.'
    assert drop(monkeypatch, spec, 'asserted')
    assert drop(monkeypatch, spec, None, judged=True)
    assert not drop(monkeypatch, spec, 'asserted', judged=True)


@pytest.mark.parametrize('support', [None, 'unknown'])
def test_unjudged_identity_still_needs_corroboration(monkeypatch, support):
    assert drop(monkeypatch, NETHERLANDS, support, judged=True)


def test_the_extractor_asks_for_and_returns_the_judgements():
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

    def extract(judged=False):
        return working_observations.extract_l1_memory_archive_items_from_text(
            uid='u',
            judged=judged,
            source_id='c',
            source_type='voice_transcript',
            text=QUOTE,
            persist_route_outcomes=False,
            llm=SimpleNamespace(invoke=invoke),
            strict=True,
        )[0]

    assert not hasattr(extract(), 'support') and 'JUDGE EACH ITEM' not in seen[-1]
    judged = extract(judged=True)
    assert (judged.owner_voice, judged.support) == ('owner', 'asserted')
    assert 'JUDGE EACH ITEM' in seen[-1] and 'owner_voice' in seen[-1] and 'NOT LITERAL' not in seen[-1]
