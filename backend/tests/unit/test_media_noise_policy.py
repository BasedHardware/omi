"""Synthetic evidence only: owner speech seconds and stored content kind."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from models.speaker_evidence import SpeakerCandidate, SpeakerEvidence, VoiceCluster
from utils.conversations.relevance_content import owner_speech_seconds
from utils.speakers.evidence import build_evidence
from utils.stt.conversation_speakers import resolve_conversation_speakers

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def segment(text='Synthetic sample words.', *, id='segment-a'):
    return dict(id=id, text=text, start=0, end=1)


def evidence(segments, *, owner=0, status='resolved', voices=1, band='confident', source='voice'):
    clusters = [
        VoiceCluster(
            id='v0',
            segment_ids=[segments[0]['id']],
            speech_seconds=max(owner, 1),
            candidates=[
                SpeakerCandidate(person_id='owner' if owner else 'other', probability=0.9, band=band, source=source)
            ],
        )
    ]
    if len(segments) > 1:
        clusters.append(VoiceCluster(id='v1', segment_ids=[s['id'] for s in segments[1:]], speech_seconds=30))
    assert voices == 1 or len(clusters) > 1
    return SpeakerEvidence(status=status, policy_version='synthetic', clusters=clusters)


@pytest.mark.parametrize(
    'band,source,expected',
    [('likely', 'voice', 10), ('confident', 'manual', 10), ('unknown', 'voice', 0), ('confident', 'roster', 0)],
)
def test_owner_candidates_use_producer_bands_not_probabilities(band, source, expected):
    segments = [segment()]
    segments[0]['end'] = 10
    ev = evidence(segments, owner=10, band=band, source=source)
    if source == 'manual':
        ev.clusters[0].candidates[0].segment_ids = [segments[0]['id']]
    ev.clusters[0].candidates[0].probability = 0.01
    assert owner_speech_seconds(ev, segments) == expected


@pytest.mark.parametrize('excerpt_seconds', [1, 6])
def test_manual_excerpt_counts_only_its_own_duration_in_real_evidence(excerpt_seconds):
    segments = [
        dict(segment(id='excerpt'), speaker_id=0, speaker_id_scope='live:1', start=0, end=excerpt_seconds),
        dict(segment(id='bystander-a'), speaker_id=0, speaker_id_scope='live:1', start=excerpt_seconds, end=600),
        dict(segment(id='bystander-b'), speaker_id=1, speaker_id_scope='live:1', start=600, end=1200),
    ]
    for row in segments:
        row['text'] = ' '.join(['synthetic'] * 12)
    resolution = resolve_conversation_speakers(
        segments,
        {'excerpt': [1, 0], 'bystander-a': [1, 0], 'bystander-b': [0, 1]},
        voiceprints={'user': [-1, -1]},
    )
    receipt = {'segments': {'excerpt': {'generation': 1, 'is_user': True, 'segment_only': True}}}
    ev = build_evidence(segments, resolution, receipt=receipt)
    assert ev.status == 'resolved'
    assert owner_speech_seconds(ev, segments) == excerpt_seconds


def test_older_unscoped_manual_evidence_abstains_instead_of_expanding_to_a_voice():
    rows = [segment()]
    ev = evidence(rows, owner=10, source='manual')
    assert owner_speech_seconds(ev, rows) is None


@pytest.mark.parametrize('first_excerpt_seconds', [1, 6])
def test_surplus_merge_retains_every_manual_owner_excerpt(first_excerpt_seconds):
    durations = [first_excerpt_seconds, 7 - first_excerpt_seconds, 400, 400, 393]
    rows, offset = [], 0
    for index, duration in enumerate(durations):
        rows.append(
            dict(
                segment(' '.join(['synthetic'] * 12), id=f's{index}'),
                speaker_id=index,
                speaker_id_scope='live:1',
                start=offset,
                end=offset + duration,
            )
        )
        offset += duration
    result = SimpleNamespace(
        speaker_ids={row['id']: row['speaker_id'] for row in rows},
        voice_centroids={index: [1, 0] if index < 2 else [0, 1] for index in range(5)},
        voice_distances={},
        voice_identities={},
        voice_identity_statuses={},
        coverage=1,
    )
    receipt = {
        'segments': {f's{index}': {'generation': 1, 'is_user': True, 'segment_only': True} for index in range(2)}
    }
    ev = build_evidence(rows, result, receipt=receipt, roster=[{'name': 'Synthetic attendee'}])
    assert len(ev.clusters) == 2
    assert owner_speech_seconds(ev, rows) == 7


@pytest.mark.parametrize('manual_excerpt', [False, True])
def test_likely_acoustic_owner_protects_capture_independently_of_manual_excerpt(manual_excerpt):
    from math import sqrt
    from utils.speakers.evidence import project_labels

    rows = [
        dict(segment(id='excerpt'), speaker_id=0, speaker_id_scope='live:1', start=0, end=1),
        dict(segment(id='voice-rest'), speaker_id=0, speaker_id_scope='live:1', start=1, end=600),
        dict(segment(id='other'), speaker_id=1, speaker_id_scope='live:1', start=600, end=1200),
    ]
    result = resolve_conversation_speakers(
        rows,
        {'excerpt': [1, 0], 'voice-rest': [1, 0], 'other': [-1, 0]},
        voiceprints={'user': [0.45, sqrt(1 - 0.45**2)]},
    )
    receipt = (
        {'segments': {'excerpt': {'generation': 1, 'is_user': True, 'segment_only': True}}} if manual_excerpt else {}
    )
    ev = build_evidence(rows, result, receipt=receipt)
    plausible = [candidate for cluster in ev.clusters for candidate in cluster.candidates if candidate.band == 'likely']
    assert len(plausible) == 1
    assert plausible[0].source == 'voice' and not plausible[0].label_eligible
    assert project_labels(ev, receipt) == ({'excerpt': (True, None)} if manual_excerpt else {})
    # A plausible acoustic owner protects against false exclusion without
    # granting owner attribution; the manual excerpt does not cause this.
    assert owner_speech_seconds(ev, rows) == 600


@pytest.mark.parametrize('unscoped_cluster', [0, 1])
def test_surplus_merge_preserves_unknown_manual_scope_from_either_side(unscoped_cluster):
    from utils.speakers.refinement import merge_surplus

    rows = [dict(segment(id=f's{i}'), start=i * 6, end=(i + 1) * 6) for i in range(5)]
    clusters = [
        VoiceCluster(
            id=f'v{i}',
            segment_ids=[row['id']],
            speech_seconds=6,
            candidates=(
                [
                    SpeakerCandidate(
                        person_id='owner',
                        probability=1,
                        band='confident',
                        source='manual',
                        segment_ids=None if i == unscoped_cluster else [row['id']],
                    )
                ]
                if i < 2
                else []
            ),
        )
        for i, row in enumerate(rows)
    ]
    merged, _, _ = merge_surplus(clusters, {f'v{i}': [1, 0] if i < 2 else [0, 1] for i in range(5)}, 2)
    ev = SpeakerEvidence(status='resolved', policy_version='synthetic', clusters=merged)
    assert len(merged) == 2
    assert owner_speech_seconds(ev, rows) is None


def test_nonfinite_or_uncovered_evidence_abstains():
    ev = evidence([segment()])
    ev.clusters[0].speech_seconds = float('nan')
    assert owner_speech_seconds(ev, [segment()]) is None
    assert owner_speech_seconds(evidence([segment()]), [segment(), segment(id='new')]) is None


@pytest.mark.parametrize('kind', ['conversation', 'media', 'noise'])
def test_client_cannot_author_content_classification(kind):
    from models.conversation import Conversation, CreateConversation, ExternalIntegrationCreateConversation, Structured

    create = CreateConversation(
        started_at=START, finished_at=START + timedelta(seconds=30), transcript_segments=[], content_kind=kind
    )
    external = ExternalIntegrationCreateConversation(text='Synthetic import.', content_kind=kind)
    assert create.content_kind is None and external.content_kind is None
    assert 'content_kind' not in CreateConversation.model_json_schema()['properties']
    assert 'content_kind' not in ExternalIntegrationCreateConversation.model_json_schema()['properties']
    assert 'content_kind' in Conversation.model_json_schema()['properties']
    # The server may assign its evidence decision after request validation.
    create.content_kind = kind
    stored = Conversation(id='synthetic-capture', created_at=START, structured=Structured(), **create.model_dump())
    assert stored.content_kind == kind
