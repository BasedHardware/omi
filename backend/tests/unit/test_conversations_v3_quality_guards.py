"""Cross-speaker echo trim on the v3 card projection. All examples are synthetic."""

import pytest

from config import conversations_v3 as v3_config
from utils.conversations.v3 import quality_guards
from utils.conversations.v3.quality_guards import ECHO_GAP, trim_echoes


@pytest.fixture(autouse=True)
def guards_on(monkeypatch):
    monkeypatch.delenv(v3_config.QUALITY_GUARDS_ENV, raising=False)


def seg(text, start, *, speaker='SPEAKER_00', end=None, is_user=False, scope=None):
    row = {'text': text, 'start': start, 'end': start + 2 if end is None else end, 'speaker': speaker}
    row['is_user'] = is_user
    if scope is not None:
        row['speaker_id_scope'] = scope
    return row


SENTENCE = 'we should leave for the station before noon'


def test_echo_gap_requires_true_overlap():
    assert ECHO_GAP == 0.0


def test_later_echo_from_another_label_is_dropped():
    segments = [seg(SENTENCE, 10.0), seg('leave for the station before noon', 10.4, speaker='SPEAKER_01')]
    kept, changed = trim_echoes(segments)
    assert changed == 1
    assert [s['text'] for s in kept] == [SENTENCE]


def test_earlier_shorter_echo_is_dropped_when_later_keeps_too_few_own_words():
    segments = [seg('we should leave for the station', 10.0), seg(SENTENCE, 10.5, speaker='SPEAKER_01')]
    kept, changed = trim_echoes(segments)
    assert changed == 1
    assert [s['speaker'] for s in kept] == ['SPEAKER_01']


def test_later_segment_keeps_its_own_words_when_three_or_more_remain():
    later = 'We should leave for the station, and bring the blue umbrella too.'
    segments = [seg('We should leave for the station.', 10.0), seg(later, 10.3, speaker='SPEAKER_01')]
    kept, changed = trim_echoes(segments)
    assert changed == 1
    assert [s['text'] for s in kept] == ['We should leave for the station.', 'and bring the blue umbrella too.']


def test_containment_of_eighty_percent_counts_as_echo():
    segments = [
        seg('so then we should leave for the station before noon okay', 5.0),
        seg('um we should leave for the station before', 5.2, speaker='SPEAKER_01'),
    ]
    kept, changed = trim_echoes(segments)
    assert changed == 1
    assert len(kept) == 1


@pytest.mark.parametrize(
    'segments',
    [
        # Owner speech is never dropped or trimmed, either side.
        [seg(SENTENCE, 10.0), seg(SENTENCE, 10.2, speaker='SPEAKER_01', is_user=True)],
        [seg(SENTENCE, 10.0, is_user=True), seg(SENTENCE, 10.2, speaker='SPEAKER_01')],
        # One speaker repeating themselves.
        [seg(SENTENCE, 10.0), seg(SENTENCE, 10.5)],
        # Short agreements under five tokens.
        [seg('yeah right exactly', 10.0), seg('yeah right exactly', 10.1, speaker='SPEAKER_01')],
        [seg('yes that is true', 10.0), seg('yes that is true', 10.1, speaker='SPEAKER_01')],
        # Starts more than two seconds apart.
        [seg(SENTENCE, 10.0, end=10.4), seg(SENTENCE, 12.5, speaker='SPEAKER_01')],
        # Within two seconds but separated by a silence: a restatement, not an echo.
        [seg(SENTENCE, 10.0, end=10.5), seg(SENTENCE, 11.5, speaker='SPEAKER_01')],
        [seg(SENTENCE, 10.0, end=10.5), seg(SENTENCE, 10.8, speaker='SPEAKER_01')],
        # Touching but not overlapping.
        [seg(SENTENCE, 10.0, end=11.0), seg(SENTENCE, 11.0, speaker='SPEAKER_01')],
        # Different scopes.
        [seg(SENTENCE, 10.0, scope='a'), seg(SENTENCE, 10.2, speaker='SPEAKER_01', scope='b')],
        # Missing label.
        [seg(SENTENCE, 10.0), seg(SENTENCE, 10.2, speaker='')],
        # Different words.
        [seg(SENTENCE, 10.0), seg('the blue umbrella is in the hallway closet', 10.2, speaker='SPEAKER_01')],
    ],
)
def test_echo_negatives(segments):
    kept, changed = trim_echoes(segments)
    assert changed == 0
    assert kept == segments


def test_echo_trim_is_projection_only():
    segments = [seg(SENTENCE, 10.0), seg('leave for the station before noon', 10.4, speaker='SPEAKER_01')]
    original = [dict(s) for s in segments]
    quality_guards.project_segments(segments)
    assert segments == original


def test_projection_collapses_loops_then_trims_echoes():
    loop = [seg('turn it up now please', 1.0 + i, speaker='SPEAKER_02') for i in range(3)]
    echo = [seg(SENTENCE, 10.0), seg('leave for the station before noon', 10.4, speaker='SPEAKER_01')]
    kept, changed = quality_guards.project_segments(loop + echo)
    assert [s['text'] for s in kept] == ['turn it up now please', SENTENCE]
    assert changed == 3
