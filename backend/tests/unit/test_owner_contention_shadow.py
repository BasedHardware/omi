"""The closest-voice owner rule is only counted: arbitration answers the same with the shadow on or off."""

import logging

from prometheus_client import REGISTRY
import pytest

from utils.stt import owner_contention_shadow as shadow
from utils.stt.speaker_match import arbitrate_owner_matches, select_speaker_match

SWITCH = 'OWNER_SELF_CONTENTION_SHADOW_ENABLED'
PEOPLE = 0.9


def rows(*owner, person=PEOPLE):
    return {i: {'user': score, 'person-a': person} for i, score in enumerate(owner)}


def counts():
    return {
        (phase, outcome): REGISTRY.get_sample_value(shadow._NAME, {'phase': phase, 'outcome': outcome})
        for phase in shadow.PHASES
        for outcome in shadow.OUTCOMES
    }


@pytest.fixture
def recorded(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)
    before = counts()
    return lambda: {key: value - before[key] for key, value in counts().items() if value != before[key]}


def arbitrate(distances, **kwargs):
    decisions = {i: select_speaker_match(row, threshold=0.5) for i, row in distances.items()}
    return arbitrate_owner_matches(distances, decisions, **kwargs)


def test_every_series_exists_before_the_first_event():
    assert None not in counts().values()


@pytest.mark.parametrize(
    'distances, outcome',
    [
        (rows(0.184, 0.232), 'would_recover'),
        (rows(0.232, 0.184), 'would_recover'),
        ({0: {'user': 0.184}, 1: {'user': 0.232}}, 'would_recover'),  # Nobody else is enrolled.
        (rows(0.280, 0.322), 'rejected_threshold'),
        (rows(0.305, 0.34), 'rejected_threshold'),
        (rows(0.25, 0.26), 'rejected_threshold'),  # Strictly below.
        ({0: {'user': 0.184, 'person-a': 0.25}, 1: {'user': 0.232, 'person-a': 0.9}}, 'rejected_person_margin'),
    ],
)
def test_contended_owner_is_counted_and_never_labelled(recorded, monkeypatch, distances, outcome):
    on = arbitrate(distances)
    assert recorded() == {('finished', outcome): 1}
    monkeypatch.setenv(SWITCH, 'false')
    assert arbitrate(distances) == on
    assert recorded() == {('finished', outcome): 1}  # The switch stops counting.
    assert not any(decision.accepted for decision in on.values())


@pytest.mark.parametrize(
    'distances, kwargs',
    [
        (rows(0.184), {}),  # One voice, accepted.
        (rows(0.184, 0.40), {}),  # A clear winner.
        (rows(0.20, 0.33, 0.45), {}),  # The clear winner keeps the owner although others were rejected.
        (rows(0.7, 0.75), {}),  # Nobody sounded like the owner.
        (rows(0.184, 0.232), {'owner_reserved': True}),  # A manual owner already holds the identity.
    ],
)
def test_no_lost_owner_means_no_count(recorded, monkeypatch, distances, kwargs):
    on = arbitrate(distances, **kwargs)
    assert recorded() == {}
    monkeypatch.setenv(SWITCH, 'false')
    assert arbitrate(distances, **kwargs) == on


def test_live_rearbitration_is_counted_apart_and_not_logged(recorded, caplog):
    caplog.set_level(logging.INFO)
    arbitrate(rows(0.184, 0.232), voice_scopes={0: 'a', 1: 'a'}, evidence_seconds={0: 9.0, 1: 9.0})
    assert recorded() == {('live', 'would_recover'): 1}
    assert 'owner_self_contention_shadow' not in caplog.text


def test_log_line_holds_distances_and_no_identifiers(recorded, caplog):
    caplog.set_level(logging.INFO)
    arbitrate(rows(0.184, 0.232))
    assert [r.getMessage() for r in caplog.records if 'owner_self_contention_shadow' in r.getMessage()] == [
        'event=owner_self_contention_shadow outcome=would_recover closest=0.184 rival=0.232 voices=2 people=1'
    ]


def test_a_broken_shadow_cannot_change_the_answer(recorded, monkeypatch):
    expected = arbitrate(rows(0.184, 0.232))
    monkeypatch.setattr(shadow, 'SHADOW', None)
    assert arbitrate(rows(0.184, 0.232)) == expected


def test_sync_family_gmp_profiles_keep_shadow_counter():
    from scripts.check_prometheus_gmp_keep import REPO_ROOT, SYNC_FAMILY_PROFILES, kept, profile_rules

    for profile in SYNC_FAMILY_PROFILES:
        rules = profile_rules((REPO_ROOT / profile).read_text(encoding='utf-8'))
        assert kept(rules, shadow._NAME), f'{shadow._NAME} dropped by {profile}'
