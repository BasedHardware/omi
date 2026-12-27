"""Every reason an owner fact loses its subject is counted once, and counting never changes the subject (SCA-10895)."""

import re
from pathlib import Path

import pytest
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from models.memories import SubjectAttribution
from models.transcript_segment import TranscriptSegment
from tests.support.memory_process_conversation import pc  # noqa: F401  # pyright: ignore[reportUnusedImport]
from utils.conversations.owner_attribution import (
    OwnerSubjectReason,
    explicitly_self_referential,
    owner_subject_reason,
)

BACKEND = Path(__file__).resolve().parents[2]
UNKNOWN = (None, SubjectAttribution.unknown, 'unknown')
OWNER = ('user', SubjectAttribution.user, 'user')
TEA = 'I prefer tea.'


def row(text=TEA, voice=0, *, owner=False, source=None, person=None):
    return TranscriptSegment(
        id=f'{voice}-{text}',
        speaker_id=voice,
        speaker_id_scope='recording',
        text=text,
        start=0,
        end=8,
        is_user=owner,
        person_id=person,
        speaker_label_source=source,
        speaker_match_source='conversation_voice' if source == 'auto' else None,
        speaker_identity_status='user' if owner else 'unknown',
    )


def me(text=TEA, voice=0):
    return row(text, voice, owner=True, source='auto')


def without_voice_ids():
    return TranscriptSegment(text=TEA, is_user=True, start=0, end=1)


CASES = {
    'attributed': ([me()], [TEA], OWNER),
    'third_party': (
        [me('I live in Boston.'), row(voice=1, person='sam')],
        [TEA],
        ('person:sam', SubjectAttribution.third_party, 'person'),
    ),
    'ungrounded_quote': ([me(), row(voice=1)], [TEA], UNKNOWN),
    'partial_segment_quote': ([me('Sam said, "I prefer tea."')], [TEA], UNKNOWN),
    'unlisted_first_person_form': ([me('I like tea.')], ['I like tea.'], UNKNOWN),
    'no_first_person_opening': ([me('Prefiero el té.')], ['Prefiero el té.'], UNKNOWN),
    'no_speaker_ids': ([without_voice_ids()], [TEA], UNKNOWN),
    'no_owner': ([row(), row('Hello.', 1)], [TEA], UNKNOWN),
    'multi_owner': ([me(), me('I live in Boston.', 1)], [TEA], UNKNOWN),
    'owner_unconfirmed': ([row(owner=True, source='carried')], [TEA], UNKNOWN),
    # A manual label on one row does not make its voice's other rows the owner's.
    'quote_not_owner_speech': ([row('I live in Boston.', owner=True, source='manual'), row()], [TEA], UNKNOWN),
}


def counts(pc):
    metric = pc.observe_owner_subject.__globals__['OWNER_SUBJECT']
    return {reason.value: metric.labels(reason=reason.value)._value.get() for reason in OwnerSubjectReason}


def subject(pc, segments, quotes, about='user'):
    return pc._l1_candidate_subject(
        source_id='synthetic',
        about=about,
        speaker_label=None,
        evidence_quotes=quotes,
        user_name='David',
        segments=segments,
    )


def test_cases_cover_the_whole_vocabulary():
    assert set(CASES) | {'unknown'} == {reason.value for reason in OwnerSubjectReason}


@pytest.mark.parametrize('about', ['user', 'David'])
@pytest.mark.parametrize('reason', CASES)
def test_each_guard_counts_one_reason_and_keeps_its_result(pc, reason, about):
    segments, quotes, expected = CASES[reason]
    before = counts(pc)
    assert subject(pc, segments, quotes, about) == expected
    after = counts(pc)
    assert {key: after[key] - before[key] for key in after if after[key] != before[key]} == {reason: 1}


def test_missing_quote_and_mixed_authors():
    segments = [me(), row('I live in Boston.', 1)]
    assert owner_subject_reason('user', [], segments) == 'ungrounded_quote'
    assert owner_subject_reason('unknown', [TEA, 'I live in Boston.'], segments) == 'quote_not_owner_speech'
    # The first failing quote names the reason.
    segments = [me(), me('I like tea with milk.')]
    assert owner_subject_reason('user', [row.text for row in segments], segments) == 'unlisted_first_person_form'


def test_disagreement_between_binding_and_owner_speech_is_visible():
    assert owner_subject_reason('unknown', [TEA], [me()]) == 'unknown'


@pytest.mark.parametrize(
    'text,accepted',
    [
        ("I'm tall.", True),
        ('I’m tall.', True),
        ('  i need tea.', True),
        ("I've moved.", False),
        ('Ich mag Tee.', False),
    ],
)
def test_self_reference_wording_is_unchanged(text, accepted):
    assert explicitly_self_referential([text], [me(text)]) == accepted


def test_facts_about_someone_else_and_the_rollback_switch_are_not_counted(pc, monkeypatch):
    before = counts(pc)
    assert subject(pc, [me('Sam is my teammate.')], ['Sam is my teammate.'], 'Sam')[1] == SubjectAttribution.third_party
    assert subject(pc, [me()], [TEA], 'unknown') == UNKNOWN
    monkeypatch.setenv('SPEAKER_ROLE_PROJECTION_ENABLED', 'false')
    assert subject(pc, [me()], [TEA]) == OWNER
    assert counts(pc) == before


@pytest.mark.parametrize('profile', ['sync', 'backend_sync', 'backend_integration'])
def test_cloud_run_scrape_keeps_the_counter(profile):
    config = yaml.safe_load((BACKEND / f'deploy/cloud_run_gmp_{profile}.yaml').read_text())
    rules = effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
    names = [rule for rule in rules if rule['sourceLabels'] == ['__name__']]
    matched = {rule['action'] for rule in names if re.fullmatch(rule['regex'], 'omi_memory_owner_subject_total')}
    assert matched == {'keep'}
