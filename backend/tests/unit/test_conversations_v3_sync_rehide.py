"""A finished card that stored a sync copy whole hides its repeat once the covering capture joins it.

``sync_repeats.stored_segments`` through ``planner.build``: the 12-07 shape where the ``sync:`` copy landed first,
the card finished and locked its title, and the live capture landed minutes later. Synthetic rows only.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from utils.conversations.v3 import outline, planner, sync_repeats
from utils.conversations.v3.deleted_copies import TERM_CUT

T0 = datetime(2026, 3, 14, 9, 0, tzinfo=timezone.utc)
NOW = T0 + timedelta(hours=2)
FIRST = 'We should move the planning meeting to Thursday because the venue is booked on Wednesday.'
SECOND = 'Please bring the signed contract along tomorrow morning before the board review starts.'
THIRD = 'The quarterly numbers look better than expected after the spring marketing push.'
ONLY_COPY = 'Can you call the caterer before lunch and ask about the vegetarian menu?'
ENTRY = {'first_line': 1, 'title': 'A plan', 'line': 'A plan.', 'kind': 'conversation', 'emoji': '🛠',
         'people': [], 'sections': []}  # fmt: skip


@pytest.fixture(autouse=True)
def flag_default(monkeypatch):
    monkeypatch.delenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, raising=False)


def rec(rid, scope, lines, started=T0) -> dict[str, Any]:
    segments = [
        {'id': f'{rid}-{i}', 'start': a, 'end': b, 'text': text, 'speaker': 'SPEAKER_00', 'is_user': False,
         'speaker_id_scope': scope}
        for i, (a, b, text) in enumerate(lines)
    ]  # fmt: skip
    return {'id': rid, 'started_at': started, 'finished_at': started + timedelta(minutes=5),
            'transcript_segments': segments}  # fmt: skip


# The copy's clock runs 30 s behind the live one, as the 12-07 copies did (outside the outline's 20 s duplicate rule).
COPY = rec(
    'copy',
    'sync:wal-1',
    [(0.5, 6.5, FIRST), (7.0, 13.0, SECOND), (13.5, 19.5, THIRD), (20.0, 26.0, ONLY_COPY)],
    T0 + timedelta(seconds=30),
)
LIVE = rec('live', 'socket:0', [(0.0, 6.0, FIRST), (6.5, 12.5, SECOND), (13.0, 19.0, THIRD)])


def window_of(*rows):
    return planner.windows([outline.stretches(list(rows), NOW)[0]], [[ENTRY]])[0]


def finished_copy_card(copy=COPY) -> Any:
    """The card the copy alone made before live landed: finished, title locked, every copy line stored whole."""
    stored: dict[str, Any] = dict(planner.build('synthetic', window_of(copy), {'copy': copy}), status='completed')
    assert [s['text'] for s in stored['transcript_segments']] == [FIRST, SECOND, THIRD, ONLY_COPY]
    return stored


def texts(row):
    return [(s['id'].split('-')[0], s['text']) for s in row['transcript_segments']]


def test_late_covering_capture_hides_the_stored_copy_repeat():
    stored = finished_copy_card()
    rebuilt = planner.build('synthetic', window_of(LIVE, COPY), {'copy': COPY, 'live': LIVE}, stored)
    assert texts(rebuilt) == [('live', FIRST), ('live', SECOND), ('live', THIRD), ('copy', ONLY_COPY)]


def test_a_user_edited_copy_line_is_never_changed():
    stored = finished_copy_card()
    stored['transcript_segments'][0]['text'] = FIRST.replace('Thursday', 'Friday')  # a user's correction
    rebuilt = planner.build('synthetic', window_of(LIVE, COPY), {'copy': COPY, 'live': LIVE}, stored)
    shown = texts(rebuilt)
    assert ('copy', FIRST.replace('Thursday', 'Friday')) in shown
    assert ('copy', SECOND) not in shown and ('copy', THIRD) not in shown


def test_covering_speech_outside_this_card_never_hides_its_lines():
    stored = finished_copy_card()
    window = window_of(COPY)  # this card's window holds no covering line
    assert (
        sync_repeats.stored_segments(stored, window['lines'], {'copy': COPY, 'live': LIVE})
        == stored['transcript_segments']
    )


def test_kill_switch_off_keeps_every_stored_line(monkeypatch):
    stored = finished_copy_card()
    monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, 'off')
    window = window_of(LIVE, COPY)
    assert (
        sync_repeats.stored_segments(stored, window['lines'], {'copy': COPY, 'live': LIVE})
        == stored['transcript_segments']
    )


def test_stored_segments_never_grow_and_recordings_are_untouched():
    stored = finished_copy_card()
    recordings = {'copy': deepcopy(COPY), 'live': deepcopy(LIVE)}
    before = deepcopy(recordings)
    result = sync_repeats.stored_segments(stored, window_of(LIVE, COPY)['lines'], recordings)
    original = {s['id']: s['text'] for s in stored['transcript_segments']}
    assert all(len(s['text']) <= len(original[s['id']]) for s in result)
    assert recordings == before


def test_deleted_live_segments_still_hide_their_stored_sync_copy():
    stored = finished_copy_card()
    live_deleted = deepcopy(LIVE)
    live_deleted['deleted_spans'] = [{'start': T0, 'end': T0 + timedelta(seconds=12.8)}]
    rebuilt = planner.build('synthetic', window_of(live_deleted, COPY), {'copy': COPY, 'live': live_deleted}, stored)
    # FIRST and SECOND were deleted from live and must not resurrect from the stored sync copy.
    assert texts(rebuilt) == [('live', THIRD), ('copy', ONLY_COPY)]


@pytest.mark.parametrize('cut_by,shown', [('the owner', SECOND), (TERM_CUT, f'{FIRST} {SECOND}')])
def test_only_the_owners_cut_takes_the_words_from_a_longer_stored_line(cut_by, shown):
    """The end of a hidden term says nothing about this copy, so the finished conversation keeps its line whole."""
    longer = rec('copy', 'sync:wal-1', [(0.5, 13.0, f'{FIRST} {SECOND}')])
    stored = dict(planner.build('synthetic', window_of(longer), {'copy': longer}), status='completed')
    live = rec('live', 'socket:0', [(0.0, 6.0, FIRST), (40.0, 46.0, THIRD)])
    live['deleted_spans'] = [{'conversation_id': cut_by, 'start': T0, 'end': T0 + timedelta(seconds=6.2)}]
    rebuilt = planner.build('synthetic', window_of(live, longer), {'copy': longer, 'live': live}, stored)
    assert texts(rebuilt) == [('copy', shown), ('live', THIRD)]


def test_all_live_segments_deleted_still_hides_their_stored_sync_copies():
    stored = finished_copy_card()
    live_deleted = deepcopy(LIVE)
    live_deleted['deleted_spans'] = [{'start': T0, 'end': T0 + timedelta(seconds=25)}]
    rebuilt = planner.build('synthetic', window_of(live_deleted, COPY), {'copy': COPY, 'live': live_deleted}, stored)
    assert texts(rebuilt) == [('copy', ONLY_COPY)]


def test_batch_sync_and_japanese_stored_card_rehide_and_switch_off(monkeypatch):
    ja_first = '港の近くにある小さな灯台では毎朝みんなが集まって今日の天気と海の様子について話しています'
    ja_second = '来週の遠足では森の中をゆっくり歩いて途中の小川でお弁当を食べてから博物館へ行く予定です'
    ja_only = '雨が降ったときは体育館で折り紙と歌の練習をすることにしましょう'
    batch_copy = {
        **rec(
            'copy',
            'final:batch:sync-ja',
            [(0.5, 6.5, ja_first), (7.0, 13.0, ja_second), (13.5, 19.5, ja_only)],
            T0 + timedelta(seconds=30),
        ),
        'record_lane_owner': None,
        'sync_content_revision': 1,
        'sync_live_target': False,
    }
    ja_live = rec('live', 'socket:0', [(0.0, 6.0, ja_first), (6.5, 12.5, ja_second)])

    card = planner.build('synthetic', window_of(batch_copy), {'copy': batch_copy})
    stored = {
        **card,
        'structured': ENTRY,
        'v3_recording_ids': ['copy'],
        'v3_unlocked': False,
        'status': 'completed',
    }
    rebuilt = planner.build('synthetic', window_of(ja_live, batch_copy), {'copy': batch_copy, 'live': ja_live}, stored)
    assert texts(rebuilt) == [('live', ja_first), ('live', ja_second), ('copy', ja_only)]

    monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, 'off')
    unhidden = planner.build('synthetic', window_of(ja_live, batch_copy), {'copy': batch_copy, 'live': ja_live}, stored)
    assert texts(unhidden) == [
        ('live', ja_first),
        ('live', ja_second),
        ('copy', ja_first),
        ('copy', ja_second),
        ('copy', ja_only),
    ]
