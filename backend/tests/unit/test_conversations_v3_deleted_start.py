"""Copies of a deleted conversation that speak in its minutes or start a moment beside it: its words stay hidden."""

from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_deleted_talk import (  # noqa: F401 -- fixtures
    AGAIN,
    DELETED_WORDS,
    KEPT_WORDS,
    MARKERS,
    WORDS,
    arrives,
    at,
    cards,
    delete_conversation,
    held_talk,
    hidden,
    interval,
    lapse,
    outside_recordings,
    owed,
    real,
    recording,
    refused,
    ripen,
    today,
)
from tests.unit.test_conversations_v3_derived_budget import claim, derived
from tests.unit.test_conversations_v3_head_set_aside import budget_group, frozen, switched_on  # noqa: F401
from tests.unit.test_conversations_v3_size_quarantine import C, LEASE, lease, owner  # noqa: F401


async def passes(real, times=6):
    """What the builder does in a few hours, with the clock moved on so that a refused talk is set aside."""
    outcomes = await real.run(5)
    if real.rows[LEASE].get(store.BLOCKED_HEAD_FIELD):
        ripen(real.rows[LEASE])
        old = datetime.now(timezone.utc) - timedelta(minutes=90)
        for rid in owed(real.rows):
            real.rows[C + rid]['v3_pending_since'] = real.revisions[rid] = old
    return outcomes + await real.run(times)


def says_it_all(rows, rid, seconds, after=0.0):
    """A recording that begins there and says the deleted words from ``after`` seconds later on."""
    recording(rows, rid, seconds, [(after + 20 * number, text) for number, text in enumerate(DELETED_WORDS)])


@pytest.mark.parametrize('ended', [False, True])
@pytest.mark.parametrize('before', [1, 7, 60])
@pytest.mark.parametrize('later', [0.1, 0.4, 2, 3, 11])
async def test_a_device_that_was_on_before_and_heard_it_a_moment_later_does_not_show_it(today, before, later, ended):
    """The plan keeps the recording that began first, so the card begins with its line and gets another id."""
    says_it_all(today.rows, 'a', 0)
    says_it_all(today.rows, 'z', -before, before + later)
    today.revisions['z'] = at(60)
    dead = delete_conversation(today.rows)
    if ended:
        today.rows[MARKERS + dead]['finished_at'] = at(50)
    await passes(today)
    assert hidden(today, *DELETED_WORDS) and owed(today.rows) == {'a', 'z'} and cards(today.rows) == [('c',)]


@pytest.mark.parametrize('gap', [20, 60, 200, 280])
async def test_a_card_the_owner_kept_does_not_grow_back_over_the_deleted_words(today, gap):
    """It begins up to five minutes after them, would take them in and keep its own id."""
    recording(today.rows, 'e', gap, v3_pending=False, claims=[claim('live', at(gap), 10)])
    today.rows[C + 'live'] = derived('live', at(gap), 10, ['e'])
    delete_conversation(today.rows)
    arrives(today, 'n', 3000, [(0, KEPT_WORDS)])
    await passes(today)
    assert hidden(today) and owed(today.rows) == {'a'} and KEPT_WORDS in outside_recordings(today.rows)


@pytest.mark.parametrize('few', ['one at a time', 'behind a full page'])
@pytest.mark.parametrize('shift', [-1, 1, 10])
async def test_a_copy_that_is_met_before_the_original_is_refused_too(real, few, shift):
    """Nothing was refused before, and the pass does not have the recording that gave the deleted card its id."""
    says_it_all(real.rows, 'a', 0)
    says_it_all(real.rows, 'z', shift)
    real.rows[C + 'z']['v3_pending_since'] = real.revisions['z'] = at(-3 * 24 * 3600)
    real.rows[C + 'a']['v3_pending_since'] = real.revisions['a'] = at(2 * 24 * 3600)
    if few == 'one at a time':
        real.rows[LEASE]['v3_bounded_pending_limit'] = 1
    else:
        for number in range(34):
            words = [(0, f'unrelated talk number {number} about something else entirely')]
            recording(real.rows, f'n{number}', (10 + number) * 3600, words)
            real.rows[C + f'n{number}']['v3_pending_since'] = at(60 * number)
    delete_conversation(real.rows)
    assert await real.run(1) == ['blocked'] and set(refused(real.rows)[0]) == {'a', 'z'}
    await passes(real, 10)
    assert hidden(real, *DELETED_WORDS) and owed(real.rows) == {'a', 'z'} and ('c',) in cards(real.rows)


@pytest.mark.parametrize('shift, ended', [(-6, False), (-4, False), (6, False), (-6, True), (-4, True)])
@pytest.mark.parametrize('when', ['late', 'from the start'])
async def test_a_copy_of_one_short_sentence_by_another_clock_waits_with_it(today, shift, ended, when):
    """No line of the copy is in the deleted minutes."""
    recording(today.rows, 'a', 0, [(0, DELETED_WORDS[0])])
    today.rows[C + 'a']['transcript_segments'][0]['end'] = 3
    dead = delete_conversation(today.rows)
    if ended:
        today.rows[MARKERS + dead]['finished_at'] = at(3)
    if when == 'late':
        await passes(today)
    arrives(today, 'z', shift, [(0, DELETED_WORDS[0])])
    today.rows[C + 'z']['transcript_segments'][0]['end'] = 3
    await passes(today)
    assert hidden(today, DELETED_WORDS[0]) and owed(today.rows) == {'a', 'z'} and cards(today.rows) == [('c',)]


def deleted_until(rows, original, seconds=50):
    """The owner deleted the conversation of ``a``. Its marker says when it ended."""
    says_it_all(rows, 'a', 0)
    dead = delete_conversation(rows)
    rows[MARKERS + dead].update(finished_at=at(seconds), v3_derived=True)
    if original == 'erased':
        del rows[C + 'a']
    elif original == 'marked':
        rows[C + 'a'].update(v3_pending=False, claims=[], deleted_spans=[interval(dead, 0, seconds)])
    return dead


ORIGINAL = pytest.mark.parametrize('original', ['erased', 'marked', 'waits'])


@ORIGINAL
@pytest.mark.parametrize('seconds', [9, 11, 20.4, 30, 49])
async def test_a_device_that_was_switched_on_in_the_middle_does_not_show_the_rest(today, original, seconds):
    deleted_until(today.rows, original)
    recording(today.rows, 'z', seconds, [(0, DELETED_WORDS[1]), (12, DELETED_WORDS[2])])
    today.revisions['z'] = at(60)
    await passes(today)
    assert hidden(today, *DELETED_WORDS) and cards(today.rows) == [('c',)]
    assert owed(today.rows) == {'z', *('a' if original == 'waits' else '')}


@ORIGINAL
async def test_a_device_that_heard_other_speech_just_before_does_not_show_it_either(today, original):
    """It did not start to speak when the deleted conversation began. The other speech is shown once a mark is there."""
    dead = deleted_until(today.rows, original)
    said = [(0, WORDS['e']), *((60.4 + 20 * number, words) for number, words in enumerate(DELETED_WORDS))]
    recording(today.rows, 'z', -60, said)
    today.revisions['z'] = at(60)
    await passes(today)
    assert hidden(today, WORDS['e'], *DELETED_WORDS) and 'z' in owed(today.rows)
    today.rows[C + 'z']['deleted_spans'] = [interval(dead, 0, 51)]
    lapse(today, {'z'})
    await today.run(3)
    assert hidden(today, *DELETED_WORDS) and WORDS['e'] in outside_recordings(today.rows)


@pytest.mark.parametrize('seconds, ended', [(0, True), (0.4, True), (2, True), (0, False)])
async def test_a_second_device_that_was_hidden_as_a_copy_does_not_bring_the_words_back(today, seconds, ended):
    """It waits for nothing, and the original is not planned with it when a later recording joins its later speech."""
    said = [*((20 * number, words) for number, words in enumerate(DELETED_WORDS)), (720, KEPT_WORDS)]
    recording(today.rows, 'z', seconds, said)
    says_it_all(today.rows, 'a', 0)
    assert await today.run(2) == ['committed'] * 2 and ('a',) in cards(today.rows) and ('z',) in cards(today.rows)
    dead = deleted_until(today.rows, 'marked')
    del today.rows[C + dead]
    if not ended:  # Then only what is remembered tells its minutes.
        del today.rows[MARKERS + dead]['finished_at']
        talk = {'start': at(0), 'end': at(50), 'since': at(60), 'recordings': ['q']}
        today.rows[LEASE][store.refused_talks.FIELD] = {dead: talk}
        recording(today.rows, 'q', 3, [(0, DELETED_WORDS[0])])
    arrives(today, 'b', 725, [(0, WORDS['b'])])
    await passes(today)
    assert hidden(today, *DELETED_WORDS) and owed(today.rows) == (set() if ended else {'q'})
    shown = outside_recordings(today.rows)
    assert KEPT_WORDS in shown and WORDS['b'] in shown


async def test_a_copy_that_comes_when_nothing_is_remembered_any_more_is_held_too(today):
    dead = deleted_until(today.rows, 'waits')
    await passes(today)
    today.rows[C + 'a']['deleted_spans'] = [interval(dead, 0, 50)]
    lapse(today, {'a'})
    await today.run(3)
    assert refused(today.rows) == {} and owed(today.rows) == set()
    arrives(today, 'z', 20.4, [(0, DELETED_WORDS[1])])
    await passes(today)
    assert hidden(today, *DELETED_WORDS) and owed(today.rows) == {'z'}


@pytest.mark.parametrize('original', ['erased', 'marked'])
@pytest.mark.parametrize('status', ['completed', 'in_progress'])
async def test_what_is_said_right_after_a_short_deleted_conversation_is_shown(today, original, status):
    deleted_until(today.rows, original, 3)
    recording(today.rows, 'z', 8, [(0, KEPT_WORDS), (60, WORDS['e'])], status=status)
    today.revisions['z'] = at(80)
    assert 'blocked' not in await today.run(4)
    assert KEPT_WORDS in outside_recordings(today.rows) and cards(today.rows) == [('c',), ('z',)]


@pytest.mark.parametrize('seconds', [20, -4])
async def test_a_recording_that_still_goes_on_shows_the_rest_and_is_held_when_it_ends(today, seconds):
    """Its words of the deleted minutes, or just before them, are left out and stay in it."""
    deleted_until(today.rows, 'erased')
    words = [(0, DELETED_WORDS[1]), (400, KEPT_WORDS)]
    recording(today.rows, 'z', seconds, words, status='in_progress')
    today.rows[C + 'z']['transcript_segments'][0]['end'] = 3
    stored = repr(today.rows[C + 'z']['transcript_segments'])
    assert 'blocked' not in await today.run(4)
    assert hidden(today, *DELETED_WORDS) and KEPT_WORDS in outside_recordings(today.rows)
    today.rows[C + 'z'].update(status='completed', v3_pending=True, v3_pending_since=at(500))
    today.revisions['z'] = at(500)
    await passes(today)
    assert hidden(today, *DELETED_WORDS) and owed(today.rows) == {'z'} and ('z',) in cards(today.rows)
    assert repr(today.rows[C + 'z']['transcript_segments']) == stored and store.size_quarantined('u') == {'z'}


@pytest.mark.parametrize('ended', ['waits', 'waits for nothing'])
async def test_what_a_card_leaves_out_between_two_of_its_lines_stays_out(today, ended):
    """The card claims what the recording said around the deleted minutes, not them: nothing takes them for a part of it
    when the recording has ended or when somebody else speaks later, and its sound does not have them either."""
    deleted_until(today.rows, 'erased')
    said = [(0, WORDS['b']), (60, DELETED_WORDS[1]), (80, DELETED_WORDS[2]), (120, KEPT_WORDS)]
    recording(today.rows, 'z', -40, said, status='in_progress')
    today.rows[C + 'z']['audio_files'] = [{'id': 'sound', 'duration': 130, 'started_at': at(-40)}]
    assert 'blocked' not in await today.run(4) and cards(today.rows) == [('c',), ('z',)]
    claims = [(span['start'], span['end']) for span in today.rows[C + 'z']['claims']]
    assert claims == [(at(-40), at(20)), (at(50), at(90))]
    today.rows[C + 'z'].update(status='completed', v3_pending=ended == 'waits', v3_pending_since=at(500))
    arrives(today, 'n', 200, [(0, AGAIN)])
    today.revisions.update(z=at(500), n=at(500))
    await passes(today)
    shown = outside_recordings(today.rows)
    assert hidden(today, *DELETED_WORDS) and all(words in shown for words in (WORDS['b'], KEPT_WORDS, AGAIN))
    assert owed(today.rows) == ({'z'} if ended == 'waits' else set())
    card = next(row for row in today.rows.values() if 'z' in (row.get('v3_recording_ids') or ()))
    sound = [(piece['start'], piece['end']) for piece in card['recording_pieces'] if piece['recording_id'] == 'z']
    assert sound == [(0, 60), (90, 130)]


@pytest.mark.parametrize('seconds, beside', [(2, 420), (-4, 420), (-4, -100)])
async def test_two_devices_that_went_on_after_the_deletion_do_not_stop_what_comes_later(today, seconds, beside):
    """They share a card when they end, so that the one that does not wait is planned with the one that does, also when
    that card began before the deleted words. Another copy of them waits with it."""
    deleted_until(today.rows, 'erased')
    go_on = 400 if beside > 0 else 90
    recording(today.rows, 'z', seconds, [(0, DELETED_WORDS[1]), (go_on, KEPT_WORDS)], status='in_progress')
    today.rows[C + 'z']['transcript_segments'][0]['end'] = 3
    recording(today.rows, 'b', beside, [(0, WORDS['b']), (200 if beside < 0 else 20, AGAIN)], status='in_progress')
    assert 'blocked' not in await today.run(4) and any({'b', 'z'} <= set(card) for card in cards(today.rows))
    for rid in 'zb':
        today.rows[C + rid].update(status='completed', v3_pending=True, v3_pending_since=at(500))
    today.revisions.update(z=at(500), b=at(500))
    await passes(today)
    arrives(today, 'n', 3500, [(0, WORDS['e'])])
    assert 'blocked' not in await today.run(4) and owed(today.rows) == {'z'}
    said = [*((20 * number, words) for number, words in enumerate(DELETED_WORDS)), (go_on + 30, 'the third device')]
    recording(today.rows, 'y', 1, said)  # Its last line belongs on the card that z has a part of.
    today.revisions['y'] = at(500)
    await passes(today)
    assert owed(today.rows) == {'z', 'y'} == set(*refused(today.rows).values()) and hidden(today, *DELETED_WORDS)
    shown = outside_recordings(today.rows)
    assert all(words in shown for words in (KEPT_WORDS, WORDS['b'], AGAIN, WORDS['e']))


@pytest.mark.parametrize('seconds', [-5, 5])
@pytest.mark.parametrize('alone', [False, True])
async def test_a_recording_with_a_part_on_a_card_is_held_and_the_rest_goes_on(today, seconds, alone):
    """Its later line is said in the deleted minutes. The owner got no new conversation until it was set aside."""
    await held_talk(today, 'one recording')
    start = at(-4000)
    arrives(today, 'z', -4000, [(0, KEPT_WORDS), (4000 + seconds, AGAIN)], claims=[claim('live', start, 10)])
    today.rows[C + 'live'] = derived('live', start, 10, ['z'])
    if alone:
        await today.run(1)
        del today.rows[C + 'a']
    arrives(today, 'n', 3500, [(0, WORDS['e'])])
    await passes(today)
    assert hidden(today, WORDS['a'], AGAIN) and WORDS['e'] in outside_recordings(today.rows)
    assert 'z' in owed(today.rows) and ('z',) in cards(today.rows)


def reads(real):
    """How many documents each read of the deletion markers by time asked for."""
    return [cap for filters, cap, _ in real.client.calls if filters and filters[0][0] == 'created_at']


async def test_the_markers_are_read_once_for_all_lines_and_not_without_a_new_one(real):
    recording(real.rows, 'a', 5, [(320 * number, f'short {number}') for number in range(40)])
    recording(real.rows, 'b', 0, [(60 * number, f'a long talk without a break {number}') for number in range(214)])
    assert await real.run(1) == ['committed'] and reads(real) == [store.MARKERS_PAGE]
    del real.client.calls[:]
    assert await real.run(1) != ['blocked'] and reads(real) == []


def marked(real, *rids):
    """How many deleted conversations each of the recordings is marked with."""
    recordings = {rid: dict(real.rows[C + rid]) for rid in rids}
    store._mark_deleted_talks(real.client, 'u', recordings)
    fields = store.refused_talks.MARK, store.refused_talks.BEGAN
    return [len({cid for field in fields for cid in recordings[rid].get(field) or ()}) for rid in rids]


async def test_a_conversation_that_began_within_a_long_line_is_found(real):
    real.rows[C + 'a']['transcript_segments'][0]['end'] = 90
    real.rows[MARKERS + delete_conversation(real.rows, 60)]['finished_at'] = at(80)
    assert marked(real, 'a') == [1]


async def test_a_recording_that_is_on_a_card_with_all_it_says_is_not_asked_about(real):
    delete_conversation(real.rows)
    real.rows[C + 'a'].update(v3_pending=False, claims=[claim('live', at(0), 10)])
    assert marked(real, 'a') == [0] and reads(real) == []


@pytest.mark.parametrize('others', [0, 3, 300])
async def test_many_deletions_in_a_long_time_without_new_lines_are_passed_over(real, others):
    """d starts a day after a. Both conversations were deleted, and so were many between them, the last one first."""
    recording(real.rows, 'd', 24 * 3600, [(0, 'something new')])
    for seconds in (24 * 3600, *reversed(range(600, 600 + others)), 0):
        delete_conversation(real.rows, seconds)
    assert marked(real, 'a', 'd') == [1, 1] and reads(real) == ([32, 256] if others == 300 else [32])


@pytest.mark.parametrize('before, found', [(12 * 3600, 1), (12 * 3600 + 1, 0)])
async def test_a_long_deleted_conversation_is_found_by_what_was_said_at_its_end(real, before, found):
    real.rows[MARKERS + delete_conversation(real.rows, -before)]['finished_at'] = at(1)
    assert marked(real, 'a') == [found]


@pytest.mark.parametrize('moment', [3, 10])  # 10 is the last one that is looked for.
@pytest.mark.parametrize('others', [31, 32, 100, 287, 288])
async def test_more_deletions_of_one_moment_than_a_read_takes_are_all_seen(real, others, moment):
    """Those of the same time too: the next read goes on after the last document and not after its time."""
    for number in range(others):
        cid = delete_conversation(real.rows, number / 10 if number < 30 else moment)
        real.rows[MARKERS + f'{cid}{number}'] = {**real.rows.pop(MARKERS + cid), 'v3_derived': True}
    assert marked(real, 'a') == [others]
    assert reads(real) == [32, 256, 256][: 1 + (others >= 32) + (others >= 288)]


@pytest.mark.parametrize('mark', ['sync_merged_into', 'kept_by_merge'])
async def test_a_card_that_a_merge_removed_marks_nothing(real, mark):
    real.rows[MARKERS + delete_conversation(real.rows)][mark] = 'other'
    assert marked(real, 'a') == [0]


@pytest.mark.parametrize('merged', [False, True])
async def test_a_deletion_that_is_undone_before_the_save_stops_nothing(today, monkeypatch, merged):
    """The save reads the marker again. One of a merge can have taken its place."""
    says_it_all(today.rows, 'z', -1)
    del today.rows[C + 'a']
    dead = delete_conversation(today.rows)
    look = store._mark_deleted_talks

    def undone(*args):
        look(*args)
        if merged:
            today.rows[MARKERS + dead]['kept_by_merge'] = 'other'
        else:
            today.rows.pop(MARKERS + dead, None)

    monkeypatch.setattr(store, '_mark_deleted_talks', undone)
    assert await today.run(1) == ['committed'] and not hidden(today, DELETED_WORDS[0])


@pytest.mark.parametrize('seconds, found', [(-14, 0), (-10, 0), (-4, 1), (0, 1), (4, 1), (10, 0), (20, 0)])
async def test_a_recording_with_the_mark_of_the_deletion_keeps_what_it_said_beside_the_deleted_minutes(
    real, seconds, found
):
    dead = delete_conversation(real.rows)
    real.rows[MARKERS + dead]['finished_at'] = at(10)
    recording(real.rows, 'z', seconds, [(0, AGAIN)])
    real.rows[C + 'z']['deleted_spans'] = [{'conversation_id': dead, 'start': at(100), 'end': at(110)}]
    assert marked(real, 'z') == [found]


async def test_where_a_recording_starts_to_speak_does_not_depend_on_the_order_of_its_lines(real):
    recording(real.rows, 'z', 0, [(400, 'third'), (0, 'first'), (12, 'second')])
    row = {**real.rows[C + 'z'], 'claims': [{'conversation_id': 'live'}]}  # an old claim has no times
    assert [
        (start - at(0)).total_seconds() for start, _ in store.refused_talks.starts(row, timedelta(seconds=120))
    ] == [
        0,
        400,
    ]
