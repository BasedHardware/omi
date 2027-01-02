import numpy as np

from utils.stt.conversation_speakers import (
    Identity,
    resolve_conversation_speakers,
    significant_capture_speaker_ids,
)
from utils.stt.speaker_identity import OMI_SPEAKER_ID_SENTINEL

DIM = 64


def _voices(count, seed=7):
    rng = np.random.default_rng(seed)
    voices = rng.normal(size=(count, DIM))
    return voices / np.linalg.norm(voices, axis=1, keepdims=True)


def _clip(voice, rng, noise=0.35):
    """A clip embedding: the voice plus the noise short far-field clips carry."""
    vector = voice + rng.normal(scale=noise / np.sqrt(DIM), size=DIM)
    return vector / np.linalg.norm(vector)


def _fragmented(voice_plan, *, seconds=4.0, seed=11):
    """Segments where capture minted a new speaker_id for every segment (chunked sync)."""
    rng = np.random.default_rng(seed)
    voices = _voices(max(voice_plan) + 1)
    segments, embeddings = [], {}
    for index, voice in enumerate(voice_plan):
        segment = {
            'id': f's{index}',
            'speaker_id': index,
            'speaker': f'SPEAKER_{index}',
            'speaker_id_scope': f'sync:{index // 3}',
            'start': index * seconds,
            'end': index * seconds + seconds - 0.2,
            'is_user': False,
        }
        segments.append(segment)
        embeddings[segment['id']] = _clip(voices[voice], rng)
    return segments, embeddings, voices


def _voice_of(resolution, segments, plan):
    ids = {}
    for segment, voice in zip(segments, plan):
        ids.setdefault(voice, set()).add(resolution.speaker_ids[segment['id']])
    return ids


def test_fragmented_capture_ids_resolve_to_one_id_per_voice():
    plan = [0, 1, 0, 2, 0, 1] * 8
    segments, embeddings, _ = _fragmented(plan)

    resolution = resolve_conversation_speakers(segments, embeddings)

    by_voice = _voice_of(resolution, segments, plan)
    assert all(len(ids) == 1 for ids in by_voice.values())
    assert len({next(iter(ids)) for ids in by_voice.values()}) == 3
    assert resolution.input_speaker_ids == len(plan)
    assert sorted(resolution.significant_speaker_ids) == sorted(next(iter(ids)) for ids in by_voice.values())


def test_resolution_is_stable_when_rerun_on_its_own_output():
    plan = [0, 1, 2, 1, 0, 2] * 6
    segments, embeddings, _ = _fragmented(plan)
    first = resolve_conversation_speakers(segments, embeddings)
    for segment in segments:
        segment['speaker_id'] = first.speaker_ids[segment['id']]

    second = resolve_conversation_speakers(segments, embeddings)

    assert second.speaker_ids == first.speaker_ids


def test_a_voice_that_barely_spoke_is_not_a_participant():
    plan = [0, 1] * 10 + [2]
    segments, embeddings, _ = _fragmented(plan, seconds=3.0)

    resolution = resolve_conversation_speakers(segments, embeddings)

    brief = resolution.speaker_ids[segments[-1]['id']]
    assert brief not in resolution.significant_speaker_ids
    assert len(resolution.significant_speaker_ids) == 2


def test_manually_labeled_speaker_keeps_its_id_and_labels_the_whole_voice():
    plan = [0, 1] * 10
    segments, embeddings, _ = _fragmented(plan)
    labeled = segments[2]['speaker_id']  # a voice-0 fragment the user named

    resolution = resolve_conversation_speakers(
        segments, embeddings, manual_speakers={labeled: Identity(is_user=False, person_id='nick')}
    )

    voice_zero = {resolution.speaker_ids[s['id']] for s, v in zip(segments, plan) if v == 0}
    assert voice_zero == {labeled}


def test_two_labeled_identities_are_never_merged_even_when_voices_match():
    plan = [0] * 12
    segments, embeddings, _ = _fragmented(plan)

    resolution = resolve_conversation_speakers(
        segments,
        embeddings,
        manual_speakers={
            segments[0]['speaker_id']: Identity(is_user=False, person_id='nick'),
            segments[5]['speaker_id']: Identity(is_user=False, person_id='tin'),
        },
    )

    assert resolution.speaker_ids['s0'] == segments[0]['speaker_id']
    assert resolution.speaker_ids['s5'] == segments[5]['speaker_id']


def test_fragments_labeled_with_one_person_merge_into_one_voice():
    plan = [0, 1] * 6
    segments, embeddings, _ = _fragmented(plan)
    nick = Identity(is_user=False, person_id='nick')

    resolution = resolve_conversation_speakers(
        segments,
        embeddings,
        manual_speakers={segments[1]['speaker_id']: nick, segments[7]['speaker_id']: nick},
    )

    assert resolution.speaker_ids['s1'] == resolution.speaker_ids['s7']


def test_shared_owner_voiceprint_does_not_merge_distinct_contended_clusters():
    # Two recording conditions (voices 0 and 1, orthogonal) split the owner into
    # two clusters too far apart to cluster or absorb; the voiceprint sits
    # between them and matches both. Voice 2 is someone else.
    plan = [0, 1, 2] * 10
    segments, embeddings, voices = _fragmented(plan)
    owner_print = voices[0] + voices[1]

    without_print = resolve_conversation_speakers(segments, embeddings)
    split = {without_print.speaker_ids[s['id']] for s, v in zip(segments, plan) if v in (0, 1)}
    assert len(split) == 2

    resolution = resolve_conversation_speakers(segments, embeddings, voiceprints={'user': owner_print})

    owner_ids = {resolution.speaker_ids[s['id']] for s, v in zip(segments, plan) if v in (0, 1)}
    assert len(owner_ids) == 2
    assert not resolution.voice_identities
    assert all(resolution.voice_identity_statuses[sid] == 'ambiguous' for sid in owner_ids)
    other = resolution.speaker_ids['s2']
    assert other not in owner_ids and other not in resolution.voice_identities


def test_voiceprint_never_overrides_a_manual_label():
    plan = [0, 1] * 8
    segments, embeddings, voices = _fragmented(plan)

    resolution = resolve_conversation_speakers(
        segments,
        embeddings,
        manual_speakers={segments[0]['speaker_id']: Identity(is_user=False, person_id='nick')},
        voiceprints={'user': voices[0]},
    )

    assert resolution.speaker_ids['s0'] not in resolution.voice_identities


def test_short_segments_require_same_scoped_capture_label():
    plan = [0, 1] * 6
    segments, embeddings, _ = _fragmented(plan)
    segments.append(
        {'id': 'short-a', 'speaker_id': 2, 'speaker_id_scope': 'sync:0', 'start': 8.1, 'end': 8.5, 'is_user': False}
    )
    segments.append({'id': 'short-b', 'speaker_id': 500, 'start': 41.0, 'end': 41.3, 'is_user': False})
    segments.append(
        {'id': 'short-c', 'speaker_id': 2, 'speaker_id_scope': 'sync:other', 'start': 8.1, 'end': 8.5, 'is_user': False}
    )

    resolution = resolve_conversation_speakers(segments, embeddings)

    assert resolution.speaker_ids['short-a'] == resolution.speaker_ids['s2']
    assert 'short-b' not in resolution.speaker_ids
    assert 'short-c' not in resolution.speaker_ids
    assert {'short-b', 'short-c'} <= resolution.contradicted_segment_ids


def test_onboarding_sentinel_segments_are_left_alone():
    plan = [0, 1] * 4
    segments, embeddings, _ = _fragmented(plan)
    segments.append({'id': 'omi', 'speaker_id': OMI_SPEAKER_ID_SENTINEL, 'start': 1, 'end': 3, 'is_user': False})
    embeddings['omi'] = embeddings['s0']

    resolution = resolve_conversation_speakers(segments, embeddings)

    assert 'omi' not in resolution.speaker_ids
    assert OMI_SPEAKER_ID_SENTINEL not in resolution.speaker_ids.values()


def test_new_ids_never_reuse_a_receipt_key_whose_segments_are_gone():
    plan = [0, 1, 2]
    segments, embeddings, _ = _fragmented(plan)
    for segment in segments:
        segment['speaker_id'] = 0  # everything collided on one capture id
    orphan = 3

    resolution = resolve_conversation_speakers(
        segments, embeddings, manual_speakers={orphan: Identity(is_user=False, person_id='gone')}
    )

    assert orphan not in resolution.speaker_ids.values()
    assert len(set(resolution.speaker_ids.values())) == 3


def test_nothing_to_resolve_without_embeddings():
    segments, _, _ = _fragmented([0, 1])
    assert resolve_conversation_speakers(segments, {}) is None


def test_capture_participants_are_the_voices_that_spoke_long_enough():
    segments = [
        {'speaker_id': 0, 'start': 0, 'end': 30},
        {'speaker_id': 1, 'start': 30, 'end': 33},
        {'speaker_id': OMI_SPEAKER_ID_SENTINEL, 'start': 33, 'end': 60},
    ]
    assert significant_capture_speaker_ids(segments) == [0]


def test_a_voice_near_but_not_at_the_owner_print_stays_someone_else():
    # Measured on a pendant goodbye: the owner's pooled voice sat 0.30 from the
    # voiceprint, while a far-field companion pooled at 0.63 — inside the per-clip
    # enrollment threshold, so it was named the owner and merged into them.
    plan = [0, 1] * 10
    segments, embeddings, voices = _fragmented(plan, seed=5)
    orthogonal = voices[1] - (voices[1] @ voices[0]) * voices[0]
    companion = 0.4 * voices[0] + np.sqrt(1 - 0.16) * orthogonal / np.linalg.norm(orthogonal)
    # Far-field clips are noisy: pairwise they sit past the clustering cut even
    # though the pooled companion voice is only 0.6 from the owner's voiceprint.
    rng = np.random.default_rng(8)
    for segment, voice in zip(segments, plan):
        embeddings[segment['id']] = _clip(companion if voice else voices[0], rng, noise=1.0)

    resolution = resolve_conversation_speakers(segments, embeddings, voiceprints={'user': voices[0]})

    owner = resolution.speaker_ids['s0']
    companion_id = resolution.speaker_ids['s1']
    assert companion_id != owner
    assert resolution.voice_identities[owner].is_user
    assert companion_id not in resolution.voice_identities


def test_segments_not_yet_embedded_keep_capture_ids_and_lower_coverage():
    plan = [0, 1] * 10
    segments, embeddings, _ = _fragmented(plan)
    for index in range(10, 20):  # the second half ran out of budget
        del embeddings[f's{index}']

    resolution = resolve_conversation_speakers(segments, embeddings)

    assert all(f's{index}' not in resolution.speaker_ids for index in range(10, 20))
    assert abs(resolution.coverage - 0.5) < 1e-9


def test_manual_owner_reserves_identity_without_merging_another_voice():
    segments, embeddings, voices = _fragmented([0, 1] * 10)
    result = resolve_conversation_speakers(
        segments,
        embeddings,
        manual_speakers={0: Identity(is_user=True, person_id=None)},
        voiceprints={'user': voices[1]},
    )
    assert result.speaker_ids['s0'] != result.speaker_ids['s1']
    assert not result.voice_identities
    assert result.voice_identity_statuses[result.speaker_ids['s1']] == 'ambiguous'


def test_resolve_conversation_speakers_null_start_or_end_timestamps():
    rng = np.random.default_rng(42)
    voice = rng.normal(size=256).astype(np.float32)
    voice /= np.linalg.norm(voice)
    segments = [
        {'id': 's0', 'speaker_id': 0, 'start': None, 'end': 3.0},
        {'id': 's1', 'speaker_id': 1, 'start': 4.0, 'end': None},
        {'id': 's2', 'speaker_id': 2, 'start': 8.0, 'end': 11.0},
    ]
    embeddings = {'s0': voice, 's1': voice, 's2': voice}
    resolution = resolve_conversation_speakers(segments, embeddings)
    assert resolution is not None
    assert 's0' in resolution.speaker_ids
    # Missing end provides no usable duration or scoped long-clip vote. Even
    # a supplied vector cannot authorize temporal borrowing from s0 or s2.
    assert 's1' not in resolution.speaker_ids
    assert 's1' in resolution.contradicted_segment_ids
    assert 's2' in resolution.speaker_ids


def test_abstained_segment_is_excluded_from_resolution():
    segments, embeddings, voices = _fragmented([0] * 4, seconds=6)
    segments[3]['speaker_id'] = segments[0]['speaker_id']

    resolution = resolve_conversation_speakers(
        segments,
        embeddings,
        voiceprints={'user': voices[0]},
        abstained_segment_ids={'s3'},
    )

    assert 's3' not in resolution.speaker_ids
    assert all(sid != segments[3]['speaker_id'] for sid in resolution.speaker_ids.values())
    assert all(resolution.voice_identities[sid].is_user for sid in resolution.speaker_ids.values())
    assert abs(resolution.coverage - 0.75) < 1e-9
    assert resolution.embedded_segments == 3


def test_abstained_short_segments_do_not_inherit_a_voice():
    segments, embeddings, _ = _fragmented([0, 1] * 6)
    segments.append({'id': 'short-a', 'speaker_id': 2, 'start': 8.1, 'end': 8.5, 'is_user': False})
    segments.append({'id': 'short-b', 'speaker_id': 500, 'start': 41.0, 'end': 41.3, 'is_user': False})

    resolution = resolve_conversation_speakers(
        segments,
        embeddings,
        abstained_segment_ids={'short-a', 'short-b'},
    )

    assert 'short-a' not in resolution.speaker_ids
    assert 'short-b' not in resolution.speaker_ids


def test_abstained_segment_sharing_a_manual_id_keeps_the_receipt():
    segments, embeddings, voices = _fragmented([0, 1] * 10)
    segments[1]['speaker_id'] = segments[0]['speaker_id']

    resolution = resolve_conversation_speakers(
        segments,
        embeddings,
        manual_speakers={segments[0]['speaker_id']: Identity(is_user=False, person_id='nick')},
        voiceprints={'user': voices[0]},
        abstained_segment_ids={'s1'},
    )

    assert resolution.speaker_ids['s0'] == segments[0]['speaker_id']
    assert 's1' not in resolution.speaker_ids
    assert resolution.speaker_ids['s0'] not in resolution.voice_identities
    assert abs(resolution.coverage - 19 / 20) < 1e-9


def test_status_coverage_leaves_out_only_unplaced_exempt_rows():
    segments, embeddings, _ = _fragmented([0, 1] * 5)
    gaps = {'s8', 's9'}

    raw = resolve_conversation_speakers(segments, embeddings, abstained_segment_ids={'s7'} | gaps)
    resolution = resolve_conversation_speakers(
        segments,
        embeddings,
        abstained_segment_ids={'s7'} | gaps,
        # s0 is placed, so exempting it changes nothing; s7 is unplaced but not exempt and still counts.
        coverage_exempt_segment_ids=gaps | {'s0'},
    )

    assert abs(resolution.coverage - 7 / 10) < 1e-9
    assert abs(resolution.status_coverage - 7 / 8) < 1e-9
    assert raw.status_coverage == raw.coverage == resolution.coverage
    assert resolution.speaker_ids == raw.speaker_ids


def test_exempt_speech_over_a_third_is_not_left_out():
    segments, embeddings, _ = _fragmented([0, 1, 0] * 3)
    gaps = {'s6', 's7', 's8'}

    def resolve():
        return resolve_conversation_speakers(
            segments, embeddings, abstained_segment_ids=gaps, coverage_exempt_segment_ids=gaps
        )

    at_limit = resolve()
    assert abs(at_limit.coverage - 2 / 3) < 1e-9 and at_limit.status_coverage == 1.0

    segments[8]['end'] += 0.01
    over = resolve()
    assert over.status_coverage == over.coverage < 2 / 3


def test_abstaining_every_segment_returns_none():
    segments, embeddings, _ = _fragmented([0, 1])
    assert resolve_conversation_speakers(segments, embeddings, abstained_segment_ids={'s0', 's1'}) is None


def test_significant_capture_speaker_ids_guards_non_int_and_boolean():
    from utils.stt.conversation_speakers import significant_capture_speaker_ids

    segments = [
        {'id': 's0', 'speaker_id': 0, 'start': 0.0, 'end': 15.0},
        {'id': 's1', 'speaker_id': 'SPEAKER_01', 'start': 15.0, 'end': 30.0},
        {'id': 's2', 'speaker_id': False, 'start': 30.0, 'end': 45.0},
        {'id': 's3', 'speaker_id': None, 'start': 45.0, 'end': 60.0},
        {'id': 's4', 'speaker_id': '2', 'start': 60.0, 'end': 75.0},
    ]
    participants = significant_capture_speaker_ids(segments)
    assert participants == [0, 2]
