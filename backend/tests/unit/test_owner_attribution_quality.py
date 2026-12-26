"""Owner attribution across memories, the daily summary and tasks (SCA-10325).

Synthetic reproductions of five incidents: a stranger's college (00ccde7d), a car joke (e0d8c766), a misheard company
name (464bc315), a colleague's task (3d7c9912) and a colleague's decision (e27d4e32).
"""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from config.memory_l1_admission import MEMORY_BIOGRAPHY_GUARD_ENV, MEMORY_CLAIM_DEDUPE_ENV, MEMORY_SOURCE_GUARD_ENV
from models.transcript_segment import TranscriptSegment
from utils.conversations import llm_input_dedupe, quality_levers
from utils.conversations.v3 import daily_synthesis
from utils.llm import known_spellings, memories, notes_agent_prompt, working_observations
from utils.llm.conversation_notes_prompts import (
    ACTION_ITEM_EXTRACTION_RULES,
    ACTION_ITEM_OWNERSHIP_ENV,
    ACTION_ITEM_OWNERSHIP_RULES,
    action_item_extraction_rules,
)
from utils.llm.conversation_processing import notes_mount

OLIN = 'David attended Olin College, which he described as tiny.'
UID = 'synthetic-owner'


@pytest.fixture(autouse=True)
def switches_on(monkeypatch):
    for name in (
        MEMORY_BIOGRAPHY_GUARD_ENV,
        MEMORY_CLAIM_DEDUPE_ENV,
        MEMORY_SOURCE_GUARD_ENV,
        daily_synthesis.OWNER_SHARE_ENV,
        ACTION_ITEM_OWNERSHIP_ENV,
        'CONVERSATIONS_V3_MEMORY_HYGIENE',
        'CONVERSATION_KNOWN_SPELLINGS',
    ):
        monkeypatch.delenv(name, raising=False)


def line(text='words', *, is_user=False, sid='s', seconds=6.0):
    return TranscriptSegment(
        id=sid, text=text, speaker='SPEAKER_01', speaker_id=1, is_user=is_user, start=0.0, end=seconds
    )


def gate(monkeypatch, recent=()):
    rows = [{'content': content, 'conversation_id': f'older-{i}'} for i, content in enumerate(recent)]
    monkeypatch.setattr(quality_levers.memories_db, 'get_non_filtered_memories', lambda uid, **kw: rows)
    return quality_levers.MemoryGate(UID, 'current', None)


def drops(monkeypatch, content, segments, subject='unknown', recent=()):
    return gate(monkeypatch, recent).drop(
        {'content': content}, subject, user_name='David Zhang', evidence_segments=segments
    )


# --- memories: biography needs owner evidence ---------------------------------------------------------------------


def test_a_strangers_college_is_never_the_owners(monkeypatch):
    counter = quality_levers.MEMORY_GATE_DROPPED.labels(reason='non_owner_biography')._value
    before = counter.get()
    assert drops(monkeypatch, OLIN, [line('I went to Olin College, it is tiny.')])
    assert counter.get() == before + 1


@pytest.mark.parametrize(
    'content',
    [
        'David owns or drives a Honda Civic.',
        'David graduated in 2015.',
        "David's car is a Honda Civic.",
        'David rented a van because his personal insurance covers vehicles with up to 12 seats.',
        "Face Hardware is the legal name of David's company.",
        'Face Hardware is the legal name of the company.',
        "David's company is Face Hardware.",
        'David founded a robotics startup.',
        'The User lives in Lisbon.',
    ],
)
def test_owner_biography_from_one_other_voice_is_dropped(monkeypatch, content):
    assert drops(monkeypatch, content, [line()])


@pytest.mark.parametrize(
    'segments',
    [
        [line(is_user=True)],
        [line(sid='a'), line(sid='b')],
        [],
        None,  # imported text has no quotes
    ],
)
def test_owner_voice_corroboration_and_imported_text_are_kept(monkeypatch, segments):
    assert not drops(monkeypatch, OLIN, segments)


@pytest.mark.parametrize(
    'content',
    [
        # K-063: an unlabelled owner keeps every memory that is not biography.
        'David prefers window seats on long flights.',
        'David attended the standup and asked for a rollback plan.',
        'David owns the backend migration.',
        # Somebody else's biography that only mentions the owner.
        "Jan joined David's company in March.",
        'Coral attended Lakeside College.',
        "David's friend Sam lives in Boston.",
        "David Zhang's friend Sam joined Acme.",
        'David joined the standup and asked for a rollback plan.',
    ],
)
def test_other_memories_survive_an_unresolved_speaker(monkeypatch, content):
    assert not drops(monkeypatch, content, [line()])


def test_biography_switch_off_restores_the_write(monkeypatch):
    monkeypatch.setenv(MEMORY_BIOGRAPHY_GUARD_ENV, 'false')
    assert not drops(monkeypatch, OLIN, [line()])


# --- memories: elapsed-time restatements --------------------------------------------------------------------------

SKI = 'David has not skied regularly for about ten years.'
SKI_AGAIN = 'David used to ski a lot, but his last skiing was more than ten years ago.'


@pytest.mark.parametrize(
    ('content', 'reason'),
    [(SKI_AGAIN, 'claim_duplicate'), ('David last skied about two winters ago.', 'claim_conflict')],
)
def test_elapsed_time_restatements_do_not_pile_up(monkeypatch, content, reason):
    counter = quality_levers.MEMORY_GATE_DROPPED.labels(reason=reason)._value
    before = counter.get()
    assert drops(monkeypatch, content, None, recent=[SKI])
    assert counter.get() == before + 1
    batch = gate(monkeypatch)
    assert not batch.drop({'content': SKI}, 'unknown')
    assert batch.drop({'content': content}, 'unknown')


def test_the_place_is_part_of_an_elapsed_claim(monkeypatch):
    paris = 'David has not lived in Paris for ten years.'
    assert not drops(monkeypatch, 'David has not lived in London for five years.', None, recent=[paris])
    colorado = 'David has not skied in Colorado for more than ten years.'
    assert drops(monkeypatch, 'David last skied in Colorado five years ago.', None, recent=[colorado])


def test_a_different_activity_or_object_is_another_claim(monkeypatch):
    assert not drops(monkeypatch, 'David last surfed ten years ago.', None, recent=[SKI])
    assert not drops(
        monkeypatch,
        'David last worked at Initech five years ago.',
        None,
        recent=['He has not worked at Acme for five years.'],
    )
    monkeypatch.setenv(MEMORY_BIOGRAPHY_GUARD_ENV, 'false')
    assert not drops(monkeypatch, SKI_AGAIN, None, recent=[SKI])


# --- memories: prompt rules and learned names ---------------------------------------------------------------------


def l1_system():
    return working_observations._build_l1_messages('David', 'voice_transcript', 'text', '{}')[0][1]


def test_l1_prompt_refuses_jokes_introductions_and_loose_insurance(monkeypatch):
    system = l1_system()
    for rule in ('NOT LITERAL', 'SELF-INTRODUCTIONS BELONG TO THE SPEAKER', 'not personal insurance'):
        assert rule in system
    rules = working_observations._fidelity_rules('David')
    monkeypatch.setenv(MEMORY_BIOGRAPHY_GUARD_ENV, 'false')
    assert l1_system() == system.replace(rules, '')


@pytest.fixture
def vocabulary(monkeypatch):
    reads = []
    rows = [
        {'kind': 'company', 'spelling': 'Based Hardware', 'aliases': ['Bass Hardwear']},
        {'kind': 'product', 'spelling': 'Claude', 'aliases': ['Cloud']},
        {'kind': 'term', 'spelling': 'Dana Lee'},
    ]
    monkeypatch.setattr(known_spellings.dream_store, 'vocabulary', lambda uid: reads.append(uid) or rows)
    monkeypatch.setattr(known_spellings, '_people_spellings', lambda uid: [{'name': 'Dana Lee'}])
    return reads


@pytest.mark.parametrize(
    ('heard', 'written'),
    [
        ('Face Hardware is the legal name of the company.', 'Based Hardware is the legal name of the company.'),
        ('At Face Hardware he runs bass hardwear tests.', 'At Based Hardware he runs Based Hardware tests.'),
        ('Based Hardware ships firmware.', 'Based Hardware ships firmware.'),
        ('Acme Hardware is a supplier.', 'Acme Hardware is a supplier.'),
        ('Dan Lee uses Cloud storage.', 'Dan Lee uses Cloud storage.'),  # people and single words are untouched
    ],
)
def test_learned_names_replace_a_same_sounding_form_without_a_read(vocabulary, heard, written):
    with known_spellings.spelling_context():
        known_spellings.conversation_known_spellings(UID)
        assert known_spellings.canonicalize_known_terms(UID, heard) == written
        assert known_spellings.canonicalize_known_terms('someone-else', heard) == heard
    assert known_spellings.canonicalize_known_terms(UID, heard) == heard
    assert vocabulary == [UID]


def test_l1_candidates_carry_the_learned_company_name(monkeypatch, vocabulary):
    quote = 'the legal name is Face Hardware'
    item = SimpleNamespace(
        text='Face Hardware is the legal name of the company.',
        archive_class='general',
        evidence_quotes=[quote],
        speaker_label=None,
        speaker_scope='session-local',
        about='company',
        subject_scope=None,
        valid_to=None,
        confidence='high',
        risk_flags=[],
    )
    monkeypatch.setattr(working_observations, 'extract_l1_memory_archive_items_from_text', lambda **kw: [item])

    def extract():
        with known_spellings.spelling_context():
            known_spellings.conversation_known_spellings(UID)
            return memories.extract_canonical_l1_memory_candidates(
                UID, 'conversation', [line(quote)], user_name='David', language='en'
            )[0]

    candidate = extract()
    assert candidate.content == 'Based Hardware is the legal name of the company.'
    assert candidate.evidence_quotes == [quote]
    monkeypatch.setenv(MEMORY_BIOGRAPHY_GUARD_ENV, 'false')
    assert extract().content == item.text


def test_an_l1_checkpoint_from_the_previous_prompt_is_not_bought_again():
    inputs = {'text': 'same words'}
    suffix = llm_input_dedupe.stable_implementation('l1').split(':', 1)[1]
    digest = llm_input_dedupe.fingerprint('l1', inputs)
    saved = llm_input_dedupe._fingerprint('l1', inputs, f'l1-1:{suffix}')
    assert saved != digest and llm_input_dedupe._matches(saved, 'l1', inputs, digest)
    assert not llm_input_dedupe._matches(saved, 'l1', {'text': 'other words'}, digest)


# --- daily summary ------------------------------------------------------------------------------------------------


def episode(owner_lines, other_lines):
    began = datetime(2026, 1, 5, 9, tzinfo=timezone.utc)
    segments = [line('we settled the bounty', is_user=i < owner_lines) for i in range(owner_lines + other_lines)]
    return {
        'id': 'synthetic',
        'started_at': began,
        'finished_at': began + timedelta(minutes=13),
        'structured': {'title': 'Creator bounty', 'overview': 'The bounty was settled.', 'action_items': []},
        'transcript_segments': segments,
    }


def test_a_low_owner_share_reaches_the_prompt_with_the_neutral_rule(monkeypatch):
    prompt = daily_synthesis.messages([episode(6, 21)], [], timezone.utc)
    assert json.loads(prompt[-1][1])['episodes'][0]['owner_share'] == 0.22
    assert ('system', daily_synthesis.OWNER_SHARE_RULE) in prompt
    assert 'below 0.30' in daily_synthesis.OWNER_SHARE_RULE and 'You settled' in daily_synthesis.OWNER_SHARE_RULE
    monkeypatch.setenv(daily_synthesis.OWNER_SHARE_ENV, 'off')
    prompt = daily_synthesis.messages([episode(6, 21)], [], timezone.utc)
    assert 'owner_share' not in json.dumps(prompt)


def test_a_share_just_under_the_threshold_is_not_rounded_up_to_it():
    rows = [line('word ' * 37, is_user=True), line('word ' * 88)]
    assert daily_synthesis.owner_share({'transcript_segments': rows}) == 0.29


def test_an_unrecognised_owner_has_no_share_and_no_rule():
    assert 'owner_share' not in json.dumps(daily_synthesis.messages([episode(0, 27)], [], timezone.utc))


# --- tasks --------------------------------------------------------------------------------------------------------


def test_every_notes_writer_gets_the_task_ownership_rules(monkeypatch):
    for text in (action_item_extraction_rules(), notes_mount().instructions, notes_agent_prompt.instructions_for_run()):
        assert text.count(ACTION_ITEM_EXTRACTION_RULES + ACTION_ITEM_OWNERSHIP_RULES) == 1
    for rule in ("I'll take that sign down", 'profile the scroll lag', 'Carry some water for everyone'):
        assert rule in ACTION_ITEM_OWNERSHIP_RULES
    monkeypatch.setenv(ACTION_ITEM_OWNERSHIP_ENV, 'off')
    for text in (action_item_extraction_rules(), notes_mount().instructions, notes_agent_prompt.instructions_for_run()):
        assert ACTION_ITEM_EXTRACTION_RULES in text and 'WHOSE TASK' not in text
