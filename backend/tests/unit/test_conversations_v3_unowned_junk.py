"""Unowned junk leaves Home: one-voice recognizer loops, transit announcements and under-a-minute background clips
(``CONVERSATIONS_V3_UNRESOLVED_LOOP_GUARD``). Speech whose owner is only unidentified stays. Synthetic text, no IO."""

from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations import admission
from utils.conversations.v3 import outline, planner, pre_filter, visibility

T0 = datetime(2026, 12, 17, 22, 18, tzinfo=timezone.utc)
KITCHEN = 'Nå skal vi se om det er noen som har hatt en kjøkken.'
SCOPE = 'final:batch:conversation:rec'
NEXT = 'Nå skal vi se på hva som skjer.'
# The shape of a six-minute near-silent card: copies in no fixed order, a kana run and a subtitle credit.
LOOP = f'{NEXT} Ok. {KITCHEN} フフフフ。 {KITCHEN} {NEXT} {KITCHEN} {KITCHEN} Nå er det en gang. {KITCHEN} Teksting av noen.'
SUBWAY = (
    'This is a Harbor Street bound 7 local train. The next stop is Orchard Plaza. '
    'Stand clear of the closing doors, please. Transfer is available to the N and W trains. '
    'Please keep your belongings in sight at all times.'
)


@pytest.fixture(autouse=True)
def production_listing(monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_HOME_LIST_SHORT', 'on')
    monkeypatch.delenv('CONVERSATIONS_V3_UNRESOLVED_LOOP_GUARD', raising=False)


def said(text, start=0, end=383, **extra):
    return {
        'text': text,
        'start': start,
        'end': end,
        'is_user': False,
        'speaker_id': 0,
        'speaker_id_scope': SCOPE,
        **extra,
    }


def build(segments, *, language='en', kind='conversation', prior=None, **window):
    recording = {'id': 'rec', 'started_at': T0, 'language': language, 'transcript_segments': segments}
    now = T0 + timedelta(hours=1)
    entry = {'first_line': 1, 'title': 'Kitchen plans', 'line': 'Someone spoke.', 'kind': kind}
    groups = outline.stretches([recording], now)
    planned = planner.windows(groups, [[dict(entry)] for _ in groups])[0]
    return planner.build('uid', {**planned, **window}, {'rec': recording}, prior)


def talk(words, *, voices=2, seconds=300, **extra):
    vocabulary = 'we should book the early train before friday and ask sam about the garden hose tomorrow'.split()
    turns = words // 10
    return [
        said(
            ' '.join(f'{vocabulary[(i * 7 + j * 3) % len(vocabulary)]}{i}' for j in range(10)),
            i * seconds / turns,
            (i + 1) * seconds / turns,
            speaker_id=i % voices,
            **extra,
        )
        for i in range(turns)
    ]


def test_recognizer_loop_leaves_home_with_its_transcript():
    row = build([said(LOOP)])
    assert (row['home_hidden'], row['home_hidden_reason']) == (True, 'recognizer_loop')
    assert row['transcript_segments'][0]['text'] == LOOP


@pytest.mark.parametrize('language', ['zh', 'ja', 'ko', 'multi', None])
def test_unspaced_multi_and_unlabelled_cards_are_never_loops(language):
    assert not pre_filter.hallucination_loop([said(LOOP)], language)


@pytest.mark.parametrize(
    'extra',
    [
        {'is_user': True},
        {'speaker_identity_status': 'user'},
        {'speaker_label_source': 'manual'},
        {'person_id': 'p1'},
    ],
)
def test_any_owner_or_known_person_keeps_the_card(extra):
    assert build([said(LOOP), said('Hello there friend.', 383, 385, **extra)])['home_hidden'] is False
    assert not pre_filter.transit_announcements([said(SUBWAY), said('Hello there friend.', **extra)])


def test_two_voices_and_ordinary_repetition_are_not_loops():
    assert not pre_filter.hallucination_loop([said(LOOP), said(LOOP, speaker_id=1)], 'en')
    speech = 'I do not know. We could take the bus to the lake. I do not know. Sam said it rains. I do not know.'
    assert not pre_filter.hallucination_loop([said(speech)], 'en')
    # One stray kana run on an English monologue proves nothing by itself.
    assert not pre_filter.hallucination_loop([said('We could take the bus to the lake. フフフフ。 Sam agreed.')], 'en')


@pytest.mark.parametrize(
    'label',
    [
        {'speaker_id': None, 'speaker': 'SPEAKER_00'},  # a fast-finish line, or a provider without diarization
        {'speaker_id_scope': None},
        {'speaker_id_scope': 'sync:part'},
        {'speaker_id': -1},
    ],
)
def test_undiarized_turns_never_count_as_one_voice(label):
    assert pre_filter.hallucination_loop([said(LOOP), said(LOOP)], 'en')
    assert not pre_filter.hallucination_loop([said(LOOP, **label), said(LOOP, **label)], 'en')


@pytest.mark.parametrize(
    'marker', [{'speaker': 'BATCH_UNASSIGNED_rec_1'}, {'speaker_match_source': 'batch_abstention'}]
)
def test_batch_abstention_with_default_speaker_zero_keeps_the_card(marker):
    segments = [said(LOOP, speaker_identity_status='ambiguous', **marker)]
    assert not pre_filter._one_voice(segments)
    assert build(segments)['home_hidden'] is False


def test_transit_announcements_leave_home_but_riders_stay():
    assert build([said(SUBWAY)])['home_hidden_reason'] == 'transit_announcement'
    row = build([said(SUBWAY, 0, 30), *[{**s, 'start': s['start'] + 31, 'end': s['end'] + 31} for s in talk(200)]])
    assert row['home_hidden'] is False
    assert not pre_filter.transit_announcements([said('The next stop is ours. Take your belongings.')])


@pytest.mark.parametrize(
    'sentence',
    [
        'Stand clear of the closing doors.',
        'This is a Queens bound local train.',
        'The next stop is Main Street.',
        'Stand back from the platform edge.',
        'Transfer is available at the next station.',
        'Allow passengers to exit first.',
        'Keep your belongings with you.',
        'If you see something, say something.',
        'This train will not stop at this station.',
        'Airline terminals are upstairs.',
    ],
)
def test_each_transit_cue_has_a_hint(sentence):
    key = pre_filter.normalize(sentence)
    assert any(cue.search(key) for cue in pre_filter._TRANSIT_CUES)
    assert any(hint in key for hint in pre_filter._TRANSIT_CUE_HINTS)


def test_background_clip_under_a_minute_leaves_home_only_below_word_minimum():
    assert build(talk(150, voices=5, seconds=35), kind='background')['home_hidden'] is False
    short = build(talk(60, seconds=35), kind='background')
    assert (short['home_hidden'], short['home_hidden_reason']) == (True, 'uncertain_background_below_word_minimum')


def test_real_talk_with_an_unidentified_owner_stays():
    assert build(talk(180, seconds=120), kind='background')['home_hidden'] is False  # longer than a clip
    assert build(talk(60, seconds=35))['home_hidden'] is False  # the outline heard a conversation
    named = talk(60, seconds=35, speaker_label_source='manual')
    assert build(named, kind='background')['home_hidden'] is False


@pytest.mark.parametrize('segments,kind', [([said(LOOP)], 'conversation'), (talk(60, seconds=35), 'background')])
def test_manual_curated_and_switched_off_cards_stay(monkeypatch, segments, kind):
    assert build(segments, kind=kind, manual_end=True)['home_hidden'] is False
    stored = build(segments, kind=kind)
    assert stored['home_hidden'] is True
    assert build(segments, kind=kind, prior={**stored, 'starred': True})['home_hidden'] is False
    monkeypatch.setenv('CONVERSATIONS_V3_UNRESOLVED_LOOP_GUARD', 'off')
    assert build(segments, kind=kind)['home_hidden'] is False


def test_hidden_junk_stays_out_of_the_life_graph():
    assert admission.excluded_by_r20261026_02(build([said(LOOP)]))
    assert visibility.unowned_junk(talk(200), 'en') is None
