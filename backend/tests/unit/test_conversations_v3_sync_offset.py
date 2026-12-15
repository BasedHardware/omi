"""A device-sync copy whose clock runs off the live one is still hidden (``v3/sync_offset`` via ``sync_repeats``).

Every case runs the real ``outline.stretches`` on synthetic recordings: a live row and a ``sync:`` copy whose
clock runs 40 s behind at the start and 60 s behind at the end (the drift measured on real owner days).
"""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from utils.conversations.v3 import outline, sync_offset, sync_repeats

T0 = datetime(2026, 3, 14, 9, 0, tzinfo=timezone.utc)
NOW = T0 + timedelta(hours=2)
SENTENCES = [
    'We should move the planning meeting to Thursday because the venue is booked',
    'Can you call the caterer before lunch and confirm the vegetarian options please',
    'The quarterly numbers look better than expected after the spring marketing push',
    'Remember to bring the signed contract to the office first thing tomorrow morning',
    'My sister is flying in from Denver on Saturday with her two kids',
    'The printer on the third floor keeps jamming whenever somebody prints double sided',
    'Let us try the new ramen place across from the station this weekend',
    'I think the bug only appears when the cache expires during a deploy',
    'Her presentation on battery chemistry was the clearest talk of the whole conference',
    'We still need volunteers for the river cleanup event next month near the bridge',
    'The landlord promised to fix the heating before the cold weather arrives here',
    'Grandpa finally learned how to send voice messages from his new phone yesterday',
]
SPACING = 30.0  # seconds between live sentences
LENGTH = 5.0


@pytest.fixture(autouse=True)
def flag_default(monkeypatch):
    monkeypatch.delenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, raising=False)


def rec(rid, scope, lines) -> dict[str, Any]:
    segments = [
        {'id': f'{rid}-{i}', 'start': a, 'end': b, 'text': text, 'speaker': 'SPEAKER_00', 'is_user': False,
         'speaker_id_scope': scope}
        for i, (a, b, text) in enumerate(lines)
    ]  # fmt: skip
    return {'id': rid, 'started_at': T0, 'finished_at': T0 + timedelta(minutes=30), 'transcript_segments': segments}


def live(sentences=SENTENCES):
    return rec('live', 'socket:0', [(i * SPACING, i * SPACING + LENGTH, s) for i, s in enumerate(sentences)])


def drifting(at: float) -> float:
    """The copy's clock: 40 s behind at the first sentence, 60 s behind at the last."""
    return 40.0 + 20.0 * at / ((len(SENTENCES) - 1) * SPACING)


def copy(entries):
    """``entries`` are ``(live instant, text)``; each lands on the drifting sync clock."""
    return rec('copy', 'sync:wal-1', [(at + drifting(at), at + drifting(at) + LENGTH, text) for at, text in entries])


def shown(*rows):
    lines = [line for group in outline.stretches(list(rows), NOW) for line in group['lines']]
    return [(line['conversation_id'], line['text']) for line in lines if not line.get(sync_repeats.HIDDEN)]


def test_copy_on_a_drifting_clock_is_hidden():
    rows = live(), copy([(i * SPACING, s) for i, s in enumerate(SENTENCES)])
    assert shown(*rows) == [('live', s) for s in SENTENCES]


def test_without_the_offset_the_drifting_copy_shows_as_before(monkeypatch):
    monkeypatch.setattr(sync_offset, 'MIN_ANCHORS', 10_000)
    rows = live(), copy([(i * SPACING, s) for i, s in enumerate(SENTENCES)])
    assert [cid for cid, _ in shown(*rows)].count('copy') == len(SENTENCES)


def test_estimated_offset_follows_the_drift():
    covering = [
        sync_repeats.Cover(T0 + timedelta(seconds=i * SPACING), T0 + timedelta(seconds=i * SPACING + LENGTH), s)
        for i, s in enumerate(SENTENCES)
    ]
    index = sync_offset.covering_index((c.start.timestamp(), c.tokens, LENGTH / c.size) for c in covering)
    streams: list[tuple[list[str], list[float]]] = []
    for i, sentence in enumerate(SENTENCES):
        at = (T0 + timedelta(seconds=i * SPACING + drifting(i * SPACING))).timestamp()
        tokens = sync_repeats._tokens(sentence)  # pyright: ignore[reportPrivateUsage]
        streams.append((tokens, [at + LENGTH / len(tokens) * (k + 0.5) for k in range(len(tokens))]))
    kept = sync_offset.agreeing(sync_offset.anchors(streams, index))
    assert len(kept) >= sync_offset.MIN_ANCHORS
    shift = sync_offset.shift(kept)
    first, last = streams[0][1][0], streams[-1][1][0]
    assert shift(first) == pytest.approx(-40.0, abs=4.0)
    assert shift(last) == pytest.approx(-60.0, abs=4.0)


def test_one_anchor_is_not_enough_and_keeps_todays_behaviour():
    # A single copied sentence 45 s off: one anchor cannot agree with another, so the 10 s window applies.
    rows = live(), rec('copy', 'sync:wal-1', [(45.0, 45.0 + LENGTH, SENTENCES[0])])
    assert ('copy', SENTENCES[0]) in shown(*rows)


def test_anchors_that_disagree_keep_todays_behaviour():
    # Each copied sentence sits at an unrelated offset (40, 120, -90 s): no two agree within 5 s.
    offsets = [40.0, 120.0, -90.0]
    entries = [(i * SPACING + off, i * SPACING + off + LENGTH, SENTENCES[i]) for i, off in enumerate(offsets)]
    rows = live(SENTENCES[:3]), rec(
        'copy', 'sync:wal-1', [(max(a, 0.0), max(a, 0.0) + LENGTH, t) for a, _, t in entries]
    )
    assert [cid for cid, _ in shown(*rows)].count('copy') == 3


def test_a_sentence_genuinely_said_again_stays():
    # The copy holds every sentence once, plus the fourth sentence said again two minutes later (live dropped then).
    entries = [(i * SPACING, s) for i, s in enumerate(SENTENCES)] + [(3 * SPACING + 120.0, SENTENCES[3])]
    entries.sort()
    result = shown(live(), copy(entries))
    assert result.count(('copy', SENTENCES[3])) == 1
    assert [cid for cid, _ in result].count('copy') == 1


def test_sync_lines_without_covering_capture_are_untouched():
    # The 2026-11-28 shape: sync speech no other capture heard.
    rows = (copy([(i * SPACING, s) for i, s in enumerate(SENTENCES)]),)
    assert shown(*rows) == [('copy', s) for s in SENTENCES]


JA_SENTENCES = [
    '港の近くにある小さな灯台では毎朝みんなが集まって今日の天気と海の様子について話しています',
    '来週の遠足では森の中をゆっくり歩いて途中の小川でお弁当を食べてから博物館へ行く予定です',
    '雨が降ったときは体育館で折り紙と歌の練習をすることにしましょうと先生が説明しました',
    '新しいプロジェクトのスケジュールについては月曜日の午前に会議室で確認するつもりです',
    '駅前の図書館は今月から水曜日の夜八時まで開館することになったと案内が出ていました',
    '昨日の夕方に届いた荷物は二階の倉庫に運んでおいたので必要なときに確認してください',
    '来月の展示会に向けて試作品の最終チェックと資料の印刷を金曜日までに終わらせましょう',
    '公園の桜は来週の初めごろには満開になりそうなので週末にお花見を計画しています',
]


def test_japanese_drifting_sync_and_batch_sync_clocks_still_hide():
    live_row = rec(
        'live',
        'socket:0',
        [(i * SPACING, i * SPACING + LENGTH, text) for i, text in enumerate(JA_SENTENCES)],
    )
    drifting_lines = [(i * SPACING + 45.0, i * SPACING + 45.0 + LENGTH, text) for i, text in enumerate(JA_SENTENCES)]
    for scope, extra in [
        ('sync:wal-1', {}),
        ('final:batch:sync-ja', {'record_lane_owner': None, 'sync_content_revision': 1, 'sync_live_target': False}),
    ]:
        sync_row = {**rec('copy', scope, drifting_lines), **extra}
        # Only live lines remain when clock alignment corrects the 45 s drift on Japanese lines.
        assert shown(live_row, sync_row) == [('live', s) for s in JA_SENTENCES]


def test_short_unspaced_greetings_do_not_form_offset_anchors():
    # 9-char greeting has weight 9 < anchor weight threshold (24), even if repeated across a drifted clock.
    short_ja = 'おはようございます'
    lines = [(i * 100.0, i * 100.0 + 3.0, short_ja) for i in range(4)]
    live_row = rec('live', 'socket:0', lines)
    sync_row = rec('copy', 'sync:wal-1', [(a + 45.0, b + 45.0, t) for a, b, t in lines])
    # Without an anchor, sync lines 45 s away are outside COVER_WINDOW and stay shown rather than misfiring.
    result = shown(live_row, sync_row)
    assert (
        result
        == sorted(
            [('live', short_ja)] * 4 + [('copy', short_ja)] * 4,
            key=lambda item: 0 if item[0] == 'live' else 1,
        )
        or result.count(('copy', short_ja)) == 4
        and result.count(('live', short_ja)) == 4
    )
