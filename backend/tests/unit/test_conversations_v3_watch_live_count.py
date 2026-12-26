"""Counting live Watch recordings as builder sources (``utils/conversations/v3/watch_live_count``).

Synthetic speech through the real ``outline.stretches``. The mode only counts: a builder pass commits the same rows
with it on, and with it off nothing is read.
"""

import logging
from copy import deepcopy
from datetime import timedelta

import pytest

from database import conversations_v3_watch_live as store
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, put_recording, reconcile_at, speech
from utils.conversations.v3 import metrics, sync_repeats, watch_live_count
from utils.conversations.v3.watch_live_count import Verdict, is_copy, judge, observe

NOW = T0 + timedelta(minutes=3)  # the live conversation is still open
LATER = T0 + timedelta(hours=2)
DEVICE = 'ios_synthetic'
MEETING = 'We should move the planning meeting to Thursday because the venue is booked on Wednesday.'
CATERER = 'Can you call the caterer before lunch and ask about the vegetarian menu?'
PLANS = 'I will also bring the printed plans for the garden and the new lights.'


@pytest.fixture(autouse=True)
def default_modes(monkeypatch):
    monkeypatch.delenv(watch_live_count.WATCH_LIVE_MODE_ENV, raising=False)
    monkeypatch.delenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, raising=False)


@pytest.fixture
def shadow(monkeypatch):
    # The shadow table stops the mode a week after its registry row was created; that rule has its own tests.
    monkeypatch.setattr('config.refactor_modes.SHADOW_EXPIRES', {})
    monkeypatch.setenv(watch_live_count.WATCH_LIVE_MODE_ENV, 'shadow')


def row(rid, scope, *lines, started=T0, **extra):
    segments = [
        {'id': f'{rid}-{i}', 'start': a, 'end': b, 'text': text, 'speaker': 'SPEAKER_00', 'is_user': True,
         'speaker_id_scope': scope}
        for i, (a, b, text) in enumerate(lines)
    ]  # fmt: skip
    return {'id': rid, 'started_at': started, 'finished_at': started + timedelta(minutes=1), 'status': 'completed',
            'client_device_id': DEVICE, 'transcript_segments': segments, **extra}  # fmt: skip


def live(*lines, **extra):
    return row('live', 'socket:0', *lines, **{'source': 'apple_watch', **extra})


def copy(*lines, **extra):
    fields = {'source': 'omi', 'recording': True, 'v3_pending': True, 'sync_live_target': False,
              'sync_content_revision': 1, 'sync_batch_session_id': 'copy'}  # fmt: skip
    return row('copy', 'final:batch:unit', *lines, **{**fields, **extra})


def total(counter):
    return {
        tuple(sample.labels.values()): sample.value
        for family in counter.collect()
        for sample in family.samples
        if sample.name.endswith('_total') and sample.value
    }


def counted(counter, before):
    return {key: value - before.get(key, 0) for key, value in total(counter).items() if value != before.get(key, 0)}


# Of two equal lines the builder keeps the one whose recording sorts first, so each order is its own case.
ORDERS = pytest.mark.parametrize('live_id', ['a-live', 'live'])


@ORDERS
def test_a_repeated_sentence_becomes_one_card_and_shows_once(live_id):
    verdict = judge(copy((0.4, 6.2, MEETING.lower()), (20, 26, PLANS)), [live((0, 6, MEETING), id=live_id)], NOW)
    hidden = 1 if live_id == 'a-live' else 0  # else the live line is the one left out
    assert verdict == Verdict('one_card', joins=True, lines=2, repeats=1, hidden=hidden)


@ORDERS
@pytest.mark.parametrize('clock', [0, 9])
def test_reworded_line_breaks_and_a_shifted_clock_show_nothing_twice(clock, live_id):
    verdict = judge(
        copy((0.4 + clock, 9.5 + clock, f'{MEETING} Can you call'),
             (9.6 + clock, 14 + clock, CATERER.removeprefix('Can you call ')), (20 + clock, 26 + clock, PLANS)),
        [live((0, 6, MEETING), (8, 13, CATERER), id=live_id)],
        NOW,
    )  # fmt: skip
    assert (verdict.outcome, verdict.lines, verdict.repeats) == ('one_card', 3, 2)
    assert (verdict.twice, verdict.lost) == (0, 0)


def test_a_sentence_the_builder_keeps_twice_is_counted_twice(monkeypatch):
    # The rule that hides repeats is switched off: the count must see what a person would.
    monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, 'off')
    verdict = judge(copy((3, 11, f'{MEETING} And one more thing')), [live((0, 6, MEETING))], NOW)
    assert (verdict.repeats, verdict.hidden, verdict.twice) == (1, 0, 1)


def test_a_partly_new_line_is_trimmed_and_not_twice():
    verdict = judge(copy((0.4, 12, f'{MEETING} {PLANS}')), [live((0, 6, MEETING))], NOW)
    assert (verdict.trimmed, verdict.hidden, verdict.twice, verdict.lost) == (1, 0, 0, 0)


@ORDERS
def test_unspaced_scripts_are_compared_by_character(live_id):
    said = '会議を木曜日に移動しましょう会場は水曜日に予約されています'
    verdict = judge(copy((0.4, 6.2, said)), [live((0, 6, said), id=live_id)], NOW)
    assert (verdict.outcome, verdict.repeats, verdict.twice) == ('one_card', 1, 0)


def test_recordings_further_apart_than_the_silence_stay_separate_cards():
    later = {'started': T0 + timedelta(minutes=20)}
    verdict = judge(copy((0, 6, PLANS), **later), [live((0, 6, MEETING))], LATER)
    assert (verdict.outcome, verdict.repeats, verdict.twice) == ('apart', 0, 0)


@ORDERS
@pytest.mark.parametrize(
    'after, outcome',
    [
        (timedelta(minutes=5, seconds=-1), 'one_card'),
        (timedelta(minutes=5), 'closed'),
        (timedelta(days=1), 'closed'),
        (timedelta(days=1, seconds=1), 'closed_day'),
    ],
)
def test_a_file_placed_after_the_live_conversation_closed_is_not_one_card(after, outcome, live_id):
    # The live words end six seconds in. The file repeats them and holds one sentence only it heard.
    pair = copy((0.4, 6.2, MEETING.lower()), (20, 26, PLANS)), [live((0, 6, MEETING), id=live_id)]
    verdict = judge(*pair, T0 + timedelta(seconds=6) + after)
    assert (verdict.outcome, verdict.lines, verdict.repeats) == (outcome, 2, 1)


def test_the_close_follows_the_configured_lock_delay():
    pair = copy((0.4, 6.2, MEETING)), [live((0, 6, MEETING))]
    assert judge(*pair, LATER, lock_delay=timedelta(hours=3)).outcome == 'one_card'
    assert judge(*pair, LATER, lock_delay=timedelta(minutes=10)).outcome == 'closed'


@ORDERS
def test_only_the_live_stretch_beside_the_file_decides(live_id):
    # The live recording went on: its first conversation closed when the second one began.
    lives = [live((0, 6, MEETING), (1200, 1206, CATERER), id=live_id)]
    now = T0 + timedelta(minutes=21)
    assert judge(copy((0.4, 6.2, MEETING)), lives, now).outcome == 'closed'
    assert judge(copy((1200.4, 1206.2, CATERER)), lives, now).outcome == 'one_card'


def test_a_live_recording_left_open_by_a_dropped_connection_is_judged():
    lives = [live((0, 6, MEETING), status='in_progress')]
    assert judge(copy((0.4, 6.2, MEETING)), lives, NOW).outcome == 'live_open'
    assert judge(copy((0.4, 6.2, MEETING)), lives, LATER).outcome == 'closed'


def test_more_words_for_a_file_that_has_a_card_are_kept_apart():
    placed = copy((0.4, 6.2, MEETING), claims=[{'conversation_id': 'card', 'start': T0, 'end': T0}])
    assert judge(placed, [live((0, 6, MEETING))], NOW).outcome == 'one_card'
    assert judge(placed, [live((0, 6, MEETING))], LATER).outcome == 'placed_before'


@pytest.mark.parametrize(
    'lives, outcome',
    [
        (None, 'unknown'),
        ([], 'no_live'),
        ([live((0, 6, MEETING), status='in_progress')], 'live_open'),
        ([live()], 'live_silent'),
    ],
)
def test_pairs_with_nothing_to_plan(lives, outcome):
    verdict = judge(copy((0, 6, MEETING)), lives, NOW)
    assert (verdict.outcome, verdict.lines) == (outcome, 0)


@pytest.mark.parametrize(
    'extra', [{'client_device_id': 'ios_other'}, {'uses_custom_stt': True}, {'sync_batch_session_id': 'earlier'}]
)
def test_a_live_row_go_batch_would_not_write_into_does_not_join(extra):
    assert judge(copy((0, 6, MEETING)), [live((0, 6, MEETING), **extra)], NOW).joins is False


def test_judging_changes_neither_recording():
    mine, theirs = copy((0.4, 6.2, MEETING)), live((0, 6, MEETING))
    before = deepcopy((mine, theirs))
    judge(mine, [theirs], NOW)
    assert (mine, theirs) == before


@pytest.mark.parametrize(
    'extra',
    [{'v3_pending': False}, {'sync_live_target': True}, {'sync_content_revision': 0},
     {'client_device_id': 'android_synthetic'}, {'client_device_id': None}, {'finished_at': None},
     {'transcript_segments': []}],
)  # fmt: skip
def test_only_placed_iphone_sync_recordings_with_words_are_judged(extra):
    assert is_copy(copy((0, 6, MEETING)))
    assert not is_copy(copy((0, 6, MEETING), **extra))


def test_a_failed_read_is_counted_and_logs_only_its_type(monkeypatch, caplog):
    def fail(*args):
        raise RuntimeError(f'users/{UID}/conversations/copy')

    monkeypatch.setattr(store, 'meeting', fail)
    before = total(metrics.WATCH_LIVE_PAIRS)
    with caplog.at_level(logging.INFO):
        observe(UID, [copy((0, 6, MEETING))], NOW)
    assert counted(metrics.WATCH_LIVE_PAIRS, before) == {('error', 'no'): 1}
    assert 'RuntimeError' in caplog.text
    assert UID not in caplog.text and 'copy' not in caplog.text


def test_one_pass_reads_a_bounded_number_of_times(monkeypatch):
    reads = []
    monkeypatch.setattr(store, 'meeting', lambda *args: reads.append(args) or [])
    observe(UID, [copy((0, 6, MEETING), id=f'copy-{i}') for i in range(9)], NOW)
    assert len(reads) == watch_live_count.MAX_COPIES


class Rows:
    """The one query ``meeting`` makes, answered from a list."""

    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *args, **kwargs: self

    def stream(self, **kwargs):
        return [Snapshot(data) for data in self.rows]


class Snapshot:
    exists = True

    def __init__(self, data):
        self.data, self.id = data, data['id']

    def to_dict(self):
        return deepcopy(self.data)


def meeting(*rows):
    found = store.meeting(UID, T0, T0 + timedelta(minutes=1), firestore_client=Rows(rows))
    return found if found is None else [found_row['id'] for found_row in found]


def test_the_read_returns_only_live_conversations_of_the_same_minutes(monkeypatch):
    monkeypatch.setattr(store, 'decode_row', lambda uid, snapshot, data=None: data)
    said = (0, 6, MEETING)
    assert meeting(live(said), live(said, id='open', finished_at=None)) == ['live', 'open']
    assert meeting(live(said, finished_at=T0 - timedelta(seconds=1)), live(said, started_at=LATER)) == []
    for field in ('recording', 'v3_derived', 'deleted', 'discarded', 'sync_merged_into'):
        assert meeting(live(said, **{field: True})) == []


def test_an_incomplete_read_is_not_an_answer(monkeypatch):
    monkeypatch.setattr(store, 'decode_row', lambda uid, snapshot, data=None: data)
    said = (0, 6, MEETING)
    assert meeting(*[live(said, id=str(i)) for i in range(store.LIMIT + 1)]) is None
    assert meeting(live(said, data_protection_level='private')) is None
    assert meeting(live(said, _v3_unreadable=True)) is None


def put_pair(rows):
    put_recording(rows, speech(4), status='completed', landed=T0)
    rows.rows[path('r')] |= {'client_device_id': DEVICE, 'sync_content_revision': 1, 'sync_live_target': False}


def committed(rows):
    return {
        key: {field: value for field, value in stored.items() if 'revision' not in field}
        for key, stored in deepcopy(rows.rows).items()
        if key[-2] == 'conversations'
    }


@pytest.mark.asyncio
@pytest.mark.parametrize('value', ['', 'off', 'serve'])
async def test_any_value_but_shadow_reads_nothing(strict, monkeypatch, value):  # noqa: F811
    monkeypatch.setenv(watch_live_count.WATCH_LIVE_MODE_ENV, value)
    monkeypatch.setattr(store, 'meeting', lambda *args: pytest.fail('off must not read'))
    put_pair(strict)
    await reconcile_at(strict, monkeypatch, NOW)


@pytest.mark.asyncio
@pytest.mark.parametrize('now, outcome', [(NOW, 'one_card'), (LATER, 'closed')])
async def test_a_pass_counts_and_commits_the_same_rows(strict, monkeypatch, shadow, now, outcome):  # noqa: F811
    put_pair(strict)
    initial = deepcopy(strict.rows)
    words = [(s['start'], s['end'], s['text']) for s in speech(4)]
    monkeypatch.setattr(store, 'meeting', lambda *args: [live(*words)])
    pairs, lines = total(metrics.WATCH_LIVE_PAIRS), total(metrics.WATCH_LIVE_LINES)
    await reconcile_at(strict, monkeypatch, now)
    counting = committed(strict)
    assert counted(metrics.WATCH_LIVE_PAIRS, pairs) == {(outcome, 'yes'): 1}
    assert counted(metrics.WATCH_LIVE_LINES, lines)[('lines', outcome)] == 4

    monkeypatch.setenv(watch_live_count.WATCH_LIVE_MODE_ENV, 'off')
    strict.rows.clear()
    strict.rows.update(initial)
    await reconcile_at(strict, monkeypatch, now)
    assert committed(strict) == counting
