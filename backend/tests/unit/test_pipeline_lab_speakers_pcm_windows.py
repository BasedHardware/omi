"""PCM-cut embedding windows: they come from the audio alone and beat a one-second finalize clock on the public corpus."""

import numpy as np

from routers.listen.contracts import ListenLimits
from testing.pipeline_lab.speakers import corpus, pcm_windows

RATE = 16000


def _audio(*parts):
    """(seconds, amplitude) stretches of noise as PCM16."""
    rng = np.random.default_rng(0)
    return np.concatenate(
        [(rng.uniform(-1, 1, int(seconds * RATE)) * level * 32767).astype('<i2') for seconds, level in parts]
    ).tobytes()


def test_windows_follow_the_sound_and_split_a_long_run():
    pcm = _audio((1.0, 0.001), (3.0, 0.3), (1.0, 0.001), (6.0, 0.3), (1.0, 0.001))
    assert np.allclose(pcm_windows.pcm_windows(pcm), [(1.0, 4.0), (5.0, 8.0), (8.0, 11.0)], atol=0.03)


def test_a_short_pause_does_not_split_a_window():
    pcm = _audio((1.0, 0.001), (1.5, 0.3), (0.2, 0.001), (1.5, 0.3), (1.0, 0.001))
    assert np.allclose(pcm_windows.pcm_windows(pcm), [(1.0, 4.2)], atol=0.03)


def test_speech_without_a_pause_is_still_found():
    assert np.allclose(pcm_windows.pcm_windows(_audio((6.0, 0.3))), [(0.0, 3.0), (3.0, 6.0)], atol=0.03)


def test_steady_background_noise_is_not_speech():
    assert pcm_windows.pcm_windows(_audio((6.0, 0.03))) == []
    pcm = _audio((1.0, 0.03), (3.0, 0.3), (1.0, 0.03))
    assert np.allclose(pcm_windows.pcm_windows(pcm), [(1.0, 4.0)], atol=0.03)


def test_the_minimum_is_the_live_matchers():
    assert pcm_windows.MIN_SECONDS == ListenLimits().speaker_id_min_audio


def test_empty_and_silent_audio_have_no_windows():
    assert pcm_windows.pcm_windows(b'') == []
    assert pcm_windows.pcm_windows(bytes(2 * RATE)) == []


def test_finalize_windows_span_only_the_words_of_one_tick():
    words = [{'start': 0.1, 'end': 0.4}, {'start': 0.5, 'end': 0.9}, {'start': 1.0, 'end': 1.3}]
    assert pcm_windows.finalize_windows(words, 1.0) == [(0.1, 0.9), (1.0, 1.3)]


def test_scorecard_counts_short_mixed_and_reached_windows():
    turns = [{'start': 0.0, 'end': 4.0, 'speaker': 'a'}, {'start': 4.0, 'end': 8.0, 'speaker': 'b'}]
    card = pcm_windows.scorecard([(0.0, 3.0), (3.0, 6.0), (7.0, 7.5)], turns)
    assert (card['windows'], card['too_short'], card['mixed']) == (3, 1, 1)
    assert (card['voices'], card['voices_reached'], card['covered_seconds']) == (2, 1, 6.0)


def test_public_corpus_pcm_windows_beat_the_finalize_clock_without_mixing_voices():
    report = pcm_windows.evaluate(corpus.load('public-libri'), cadence=1.0)
    finalize, pcm = report['stt_finalize'], report['pcm']
    assert finalize['too_short_rate'] == 1.0  # a one-second clock never yields a two-second clip
    assert pcm['too_short_rate'] < 0.5
    assert pcm['speech_coverage'] > 0.5
    assert pcm['mixed_rate'] == 0.0
