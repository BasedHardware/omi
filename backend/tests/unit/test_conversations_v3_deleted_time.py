"""Recordings are planned without the time of the deleted conversations around them; all their other speech goes on."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

import pytest

from database import conversations_v3 as store
from database import conversations_v3_deleted_time as deleted_time
from database.conversation_disclosure import NO_SPEECH_TITLE
from database.conversation_tombstones import deletion_metadata, deletion_of
from database.conversations_v3_source_fence import source_fence
from tests.unit.test_conversations_v3_head_set_aside import budget_group, frozen, switched_on  # noqa: F401 -- fixtures
from tests.unit.test_conversations_v3_review import AT, MemoryQuery, source
from tests.unit.test_conversations_v3_size_quarantine import C, LEASE, lease, owner  # noqa: F401 -- fixtures
from utils.conversations.v3 import service

DELETED = 'the doctor said the results will arrive on tuesday'
AGAIN = 'as the doctor said to us the results arrive on tuesday'
KEPT = 'afterwards we talked about tickets for the summer concert'
OTHER = 'please remember the invoice for the new office chairs'
BEFORE = 'the train to the coast leaves early on saturday morning'
MARKERS = '/users/u/deleted_conversations/'


def at(seconds):
    return AT + timedelta(seconds=seconds)


def recording(rows, rid, seconds, said, **updates):
    """A waiting recording that starts ``seconds`` after AT; ``said`` is (offset, words) of ten-second lines."""
    rows[C + rid] = source(
        rid,
        **{
            'started_at': at(seconds),
            'finished_at': at(seconds + said[-1][0] + 10),
            'v3_pending_since': at(seconds),
            'transcript_segments': [
                {'id': f'{rid}{n}', 'text': text, 'start': a, 'end': a + 10} for n, (a, text) in enumerate(said)
            ],
            **updates,
        },
    )


def deleted(rows, start=0, end=60, **updates):
    """The owner deleted the conversation of these seconds: its card is gone and its marker stays."""
    cid = str(uuid5(NAMESPACE_URL, f'v3:u:{at(start).isoformat()}'))
    row = {'created_at': at(start), 'started_at': at(start), 'finished_at': at(end), 'v3_derived': True}
    rows[MARKERS + cid] = {**deletion_metadata(cid, row, at(end)), **updates}
    return cid


def interval(cid, start, end):
    return {'conversation_id': cid, 'start': at(start), 'end': at(end)}


def card(rows, cid, start, end, *rids):
    """A card that people see, with its time claimed on each of its recordings."""
    rows[C + cid] = {
        'id': cid,
        'v3_derived': True,
        'status': 'completed',
        'created_at': at(start),
        'started_at': at(start),
        'finished_at': at(end),
        'v3_recording_ids': list(rids),
        'transcript_segments': [],
    }
    for rid in rids:
        rows[C + rid].setdefault('claims', []).append(interval(cid, start, end))


@pytest.fixture
def real(frozen, budget_group, monkeypatch):  # noqa: F811
    """The builder's pass with the real commit. ``c`` waits six hours after AT and has nothing to do with the rest."""
    rows, lease_row = frozen.rows, frozen.rows[LEASE]
    rows.clear()
    rows[LEASE] = lease_row
    recording(rows, 'c', 6 * 3600, [(0, 'my sister asked about the garden fence and the gate')])
    monkeypatch.setattr(store, 'DERIVED_LIMIT', 1024)
    monkeypatch.setattr(store, 'encrypt', lambda value, uid: value)
    monkeypatch.setattr(store, 'decrypt', lambda value, uid: value)
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', lambda row, *a, **kw: deepcopy(row))
    monkeypatch.setattr(
        store,
        'decode_row',
        lambda uid, snap: {**snap.to_dict(), '_v3_revision': snap.update_time} if snap.exists else None,
    )
    frozen.refusals, frozen.before_commit = [], lambda: None

    def commit(uid, token, recordings, existing, planned, cache, **kw):
        frozen.before_commit()
        try:
            return store.commit_projection(
                uid, token, recordings, existing, planned, cache, firestore_client=frozen.strict, **kw
            )
        except service.Conflict as error:
            frozen.refusals.append(str(error))
            raise

    monkeypatch.setattr(service, '_commit', commit)
    return frozen


def cards(rows):
    return {
        tuple(sorted(row['v3_recording_ids'])): row
        for key, row in rows.items()
        if key.startswith(C) and row.get('v3_derived')
    }


def owed(rows):
    return {key[len(C) :] for key, row in rows.items() if key.startswith(C) and row.get('v3_pending')}


def shown(rows, words):
    """Whether anything that is not a recording has the words: the cards of the list, the text and the search, and the
    lease with its caches."""
    return words in repr({key: row for key, row in rows.items() if not (key.startswith(C) and row.get('recording'))})


def claimed(rows, rid):
    """The seconds of the recording that belong to cards."""
    return [
        ((claim['start'] - AT).total_seconds(), (claim['end'] - AT).total_seconds())
        for claim in rows[C + rid].get('claims') or ()
    ]


def lines(place):
    return deleted_time.LEFT_OUT_LINES.labels(place)._value.get()


async def settled(real, passes=3):
    await real.run(passes)
    assert real.refusals == [] and owed(real.rows) == set()


async def test_the_words_of_a_copy_that_comes_after_the_deletion_are_not_shown_and_nothing_waits(real):
    dead, before = deleted(real.rows), (lines('inside'), lines('beside'))
    said = [(0, DELETED), (30, DELETED)]
    recording(real.rows, 'a', 5, said)
    stored = deepcopy(real.rows[C + 'a'])
    await settled(real)
    assert list(cards(real.rows)) == [('c',)] and C + dead not in real.rows and not shown(real.rows, DELETED)
    # Its own row keeps its words, its sound and no mark, and it has left the queue once.
    kept = real.rows[C + 'a']
    assert kept['transcript_segments'] == stored['transcript_segments'] and not kept.get('claims')
    assert not any(kept.get(mark) for mark in ('deleted', 'deleted_spans', 'v3_audio_purge_pending'))
    assert not TRANSIENT & kept.keys()
    assert (lines('inside'), lines('beside')) == (before[0] + 2, before[1])


TRANSIENT = {deleted_time.LEFT_OUT, deleted_time.LINES}


@pytest.mark.parametrize('begins', [-900, 0], ids=['words before it', 'nothing before it'])
async def test_all_other_speech_of_the_recording_is_shown_and_no_card_claims_the_deleted_time(real, begins):
    deleted(real.rows)
    said = [(0, DELETED), (50, DELETED), (900, KEPT)]
    if begins:
        said = [(0, BEFORE)] + [(second - begins, text) for second, text in said]
    recording(
        real.rows,
        'a',
        begins,
        said,
        audio_files=[{'id': 'f', 'started_at': at(begins), 'duration': 910 - begins, 'chunk_timestamps': []}],
    )
    await settled(real)
    assert shown(real.rows, KEPT) and not shown(real.rows, DELETED) and shown(real.rows, BEFORE) == bool(begins)
    assert claimed(real.rows, 'a') and all(end <= 0 or start >= 60 for start, end in claimed(real.rows, 'a'))
    assert 'a' not in owed(real.rows) and not TRANSIENT & real.rows[C + 'a'].keys()


async def test_speech_on_both_sides_of_the_deleted_time_in_one_card_leaves_its_sound_out(real):
    """Three minutes apart they are one conversation, and its playback skips the deleted minute."""
    deleted(real.rows)
    sound = {'id': 'f', 'started_at': at(-60), 'duration': 190.0, 'chunk_timestamps': []}
    recording(real.rows, 'a', -60, [(0, BEFORE), (60, DELETED), (110, DELETED), (180, KEPT)], audio_files=[sound])
    await settled(real)
    (found,) = [row for rids, row in cards(real.rows).items() if rids == ('a',)]
    words = [segment['text'] for segment in found['transcript_segments']]
    assert BEFORE in words and KEPT in words and not shown(real.rows, DELETED)
    assert claimed(real.rows, 'a') == [(-60, 0), (60, 130)]
    pieces = [(piece['start'], piece['end']) for piece in found['recording_pieces']]
    assert pieces and all(end <= 60 or start >= 120 for start, end in pieces)


async def test_words_that_come_later_into_the_deleted_gap_of_a_card_are_checked_again(real):
    deleted(real.rows)
    recording(real.rows, 'a', -60, [(0, BEFORE), (180, KEPT)])
    await settled(real)
    row = real.rows[C + 'a']
    late = {'id': 'late', 'text': DELETED, 'start': 70, 'end': 80}
    row.update(v3_pending=True, transcript_segments=[*row['transcript_segments'], late])
    await settled(real)
    assert not shown(real.rows, DELETED) and shown(real.rows, BEFORE) and shown(real.rows, KEPT)


BESIDE = {
    'just before it': (-10, 0, True),
    'just after it': (60, 70, True),
    'one second farther': (61, 71, False),
    'half a minute later': (90, 100, False),
}


@pytest.mark.parametrize('start, end, near', BESIDE.values(), ids=BESIDE.keys())
@pytest.mark.parametrize('speaks_inside', [True, False])
async def test_a_line_beside_it_belongs_to_it_only_in_a_copy_of_the_same_talk(real, start, end, near, speaks_inside):
    """Two devices time one line differently. Without a word inside, it is somebody else's speech."""
    deleted(real.rows)
    inside = [(20, DELETED)] if speaks_inside else []
    before = lines('beside')
    recording(real.rows, 'a', -10, sorted([(start + 10, KEPT), *((second + 10, text) for second, text in inside)]))
    await settled(real)
    assert shown(real.rows, KEPT) != (near and speaks_inside) and not shown(real.rows, DELETED)
    assert lines('beside') - before == (near and speaks_inside)


@pytest.mark.parametrize('ended', [True, False], ids=['new marker', 'marker without an end'])
async def test_the_conversation_s_own_recording_shows_what_it_says_beside_it(real, ended):
    """Its device timed both, so the line after the end is another one."""
    dead = deleted(real.rows)
    if not ended:
        del real.rows[MARKERS + dead]['finished_at'], real.rows[MARKERS + dead]['v3_derived']
    recording(real.rows, 'a', 0, [(0, DELETED), (50, AGAIN), (60, KEPT)], deleted_spans=[interval(dead, 0, 60)])
    await settled(real)
    assert shown(real.rows, KEPT) and not shown(real.rows, DELETED) and not shown(real.rows, AGAIN)


async def test_an_own_recording_with_an_incomplete_old_mark_does_not_bring_the_conversation_back(real):
    """The mark covers the second minute only. The marker says when it began, the mark until when it went on."""
    dead = deleted(real.rows)
    del real.rows[MARKERS + dead]['finished_at'], real.rows[MARKERS + dead]['v3_derived']
    recording(
        real.rows,
        'a',
        0,
        [(0, DELETED), (60, AGAIN), (120, KEPT)],
        deleted_spans=[interval(dead, 60, 120)],
    )
    await settled(real)
    assert C + dead not in real.rows and not shown(real.rows, DELETED) and not shown(real.rows, AGAIN)
    assert shown(real.rows, KEPT)


async def test_another_recording_of_a_conversation_with_an_old_marker_is_refused_by_its_id_as_before(real):
    dead = deleted(real.rows)
    del real.rows[MARKERS + dead]['finished_at'], real.rows[MARKERS + dead]['v3_derived']
    recording(real.rows, 'a', 0, [(0, DELETED)])
    await real.run(1)
    assert real.refusals == ['target_deleted'] and 'a' in owed(real.rows) and C + dead not in real.rows


@pytest.mark.parametrize('shift', [-5, 5], ids=['begins earlier', 'begins later'])
@pytest.mark.parametrize('together', [True, False], ids=['in one pass', 'one after the other'])
async def test_a_copy_whose_clock_differs_does_not_bring_the_words_back_under_another_id(real, shift, together):
    dead = deleted(real.rows)
    recording(real.rows, 'a', 0, [(0, DELETED), (50, DELETED)], deleted_spans=[interval(dead, 0, 60)])
    if not together:
        await settled(real)
    recording(real.rows, 'b', shift, [(0, AGAIN), (50, AGAIN), (400, KEPT)])
    await settled(real)
    assert not shown(real.rows, DELETED) and not shown(real.rows, AGAIN) and shown(real.rows, KEPT)


async def test_speech_of_another_device_before_the_deleted_time_does_not_take_its_words_along(real):
    """Together they would make one conversation that begins earlier and so has another id."""
    deleted(real.rows)
    recording(real.rows, 'a', 0, [(0, DELETED), (50, DELETED)])
    recording(real.rows, 'b', -40, [(0, BEFORE), (10, OTHER)])
    await settled(real)
    assert shown(real.rows, BEFORE) and shown(real.rows, OTHER) and not shown(real.rows, DELETED)
    assert not claimed(real.rows, 'a')


async def test_a_deletion_between_the_load_and_the_save_is_seen_by_the_next_pass(real):
    recording(real.rows, 'a', 0, [(0, DELETED)])
    real.rows[C + 'a']['v3_pending_since'] = AT
    real.before_commit = lambda: deleted(real.rows, 0, 10)
    await real.run(1)
    assert real.refusals == ['target_deleted'] and not shown(real.rows, DELETED) and 'a' in owed(real.rows)
    real.refusals.clear()
    await settled(real)
    assert not shown(real.rows, DELETED) and list(cards(real.rows)) == [('c',)]


async def test_what_a_card_already_has_stays_there_and_is_still_claimed(real):
    """Deleted with one device's card, the words can be on another card of the same minutes that the owner kept."""
    recording(real.rows, 'a', 0, [(0, KEPT), (50, OTHER)])
    await settled(real)
    ((_, kept),) = [item for item in cards(real.rows).items() if item[0] == ('a',)]
    claims = claimed(real.rows, 'a')
    # The other one began a little later, so its id is another one.
    deleted(real.rows, 3, 58)
    real.rows[C + 'a']['v3_pending'] = True
    await settled(real)
    assert claimed(real.rows, 'a') == claims and C + kept['id'] in real.rows
    assert shown(real.rows, KEPT) and shown(real.rows, OTHER)


async def test_a_claim_of_the_deleted_conversation_that_is_not_cut_yet_does_not_place_its_words(real):
    dead = deleted(real.rows)
    recording(real.rows, 'a', 0, [(0, DELETED), (900, KEPT)], claims=[interval(dead, 0, 60)])
    await settled(real)
    assert not shown(real.rows, DELETED) and shown(real.rows, KEPT) and C + dead not in real.rows


MERGES = {
    'it was made by a merge': {'has_merged_sources': True},
    'it went into another one': {'sync_merged_into': 'x'},
    'it stayed as the merge': {'kept_by_merge': True},
}


@pytest.mark.parametrize('mark', MERGES.values(), ids=MERGES.keys())
def test_the_times_of_a_merged_conversation_leave_nothing_out(mark):
    """They come from one of its sources and say nothing about the others."""
    rows = {}
    deleted(rows, **mark)
    recording(rows, 'a', 0, [(0, KEPT)])
    loaded = {'a': deepcopy(rows[C + 'a'])}
    deleted_time.leave_out(MemoryQuery(rows), 'u', loaded)
    assert loaded == {'a': rows[C + 'a']}


@pytest.mark.parametrize('mark', [MERGES['it went into another one'], MERGES['it stayed as the merge']])
def test_only_a_deletion_by_a_person_is_a_deletion(mark):
    rows = {}
    ids = deleted(rows), deleted(rows, 600, 660, **mark)
    assert [bool(deletion_of(MemoryQuery(rows), 'u', cid)) for cid in ids] == [True, False]


async def test_a_recording_that_is_still_going_on_leaves_the_deleted_time_out_and_is_not_counted(real):
    deleted(real.rows)
    before = lines('inside')
    recording(real.rows, 'a', 0, [(0, DELETED), (400, KEPT)], status='in_progress')
    await real.run(3)
    assert real.refusals == [] and not shown(real.rows, DELETED) and shown(real.rows, KEPT)
    assert lines('inside') == before


async def test_a_refused_save_counts_nothing(real):
    deleted(real.rows)
    before = lines('inside')
    recording(real.rows, 'a', 0, [(0, DELETED), (400, KEPT)])
    real.before_commit = lambda: deleted(real.rows, 400, 410)
    await real.run(1)
    assert real.refusals == ['target_deleted'] and lines('inside') == before


@pytest.mark.parametrize('said', [True, False], ids=['only deleted speech', 'nothing'])
async def test_a_finished_recording_with_only_deleted_speech_gets_no_card_that_says_nothing_was_said(real, said):
    deleted(real.rows)
    recording(real.rows, 'a', 0, [(0, DELETED)], v3_manual_end=True, v3_manual_finish_empty=not said)
    if not said:
        real.rows[C + 'a']['transcript_segments'] = []
    await settled(real)
    assert not shown(real.rows, DELETED) and shown(real.rows, NO_SPEECH_TITLE) != said


def built(**updates):
    return {
        'created_at': at(0),
        'started_at': at(0),
        'finished_at': at(60),
        'v3_derived': True,
        'structured': {'title': 'A plan'},
        **updates,
    }


SILENT = {'terminal_no_derived_effects': True, 'structured': {'title': NO_SPEECH_TITLE}}


@pytest.mark.parametrize(
    'row, counts',
    [
        (built(), True),
        (built(**SILENT), False),
        (built(terminal_no_derived_effects=True), True),
        (built(structured={'title': NO_SPEECH_TITLE}), True),
        (built(v3_derived=None), False),
    ],
    ids=['speech', 'silent Finish', 'no effects', 'title only', 'not by the builder'],
)
def test_a_marker_keeps_when_the_conversation_ended_and_whether_it_was_made_from_speech(row, counts):
    marker = deletion_metadata('d', row, at(99))
    assert (marker['created_at'], marker['finished_at']) == (at(0), at(60))
    assert marker.get('v3_derived') is (True if counts else None)
    rows = {MARKERS + 'd': marker}
    recording(rows, 'a', 0, [(0, KEPT)])
    loaded = {'a': deepcopy(rows[C + 'a'])}
    deleted_time.leave_out(MemoryQuery(rows), 'u', loaded)
    assert bool(loaded['a']['transcript_segments']) != counts


def test_the_markers_are_read_in_one_query_for_each_time_of_speech_and_in_none_without_speech():
    rows = {}
    for minute in range(200):
        deleted(rows, minute * 60, minute * 60 + 30)
    recording(rows, 'a', 0, [(0, KEPT)])
    recording(rows, 'b', 3600, [(0, KEPT)])
    recording(rows, 'far', 5 * 86400, [(0, KEPT)])
    recording(rows, 'silent', 9 * 86400, [(0, ' ')])
    for loaded, queries in (('ab', 1), (('a', 'b', 'far'), 2), (('silent',), 0), ((), 0)):
        client = MemoryQuery(rows)
        deleted_time.leave_out(client, 'u', {rid: deepcopy(rows[C + rid]) for rid in loaded})
        assert len(client.calls) == queries


@pytest.mark.parametrize('hours, left_out', [(11, True), (13, False)])
def test_a_conversation_that_began_up_to_half_a_day_before_is_found(hours, left_out):
    """None is longer, so the marker is found by when it began."""
    rows = {}
    deleted(rows, -hours * 3600, 60)
    recording(rows, 'a', 0, [(0, DELETED)])
    loaded = {'a': deepcopy(rows[C + 'a'])}
    deleted_time.leave_out(MemoryQuery(rows), 'u', loaded)
    assert bool(loaded['a']['transcript_segments']) != left_out


UNUSABLE = {
    'no start': {'created_at': None},
    'no end': {'finished_at': None},
    'an end before its start': {'finished_at': at(-60)},
}


@pytest.mark.parametrize('mark', UNUSABLE.values(), ids=UNUSABLE.keys())
def test_a_marker_without_usable_times_leaves_the_save_to_refuse_it(mark):
    rows = {}
    deleted(rows, **mark)
    recording(rows, 'a', 0, [(0, DELETED)])
    loaded = {'a': deepcopy(rows[C + 'a'])}
    deleted_time.leave_out(MemoryQuery(rows), 'u', loaded)
    assert loaded == {'a': rows[C + 'a']}


def test_a_line_without_length_counts_where_it_stands():
    rows = {}
    deleted(rows)
    recording(rows, 'a', 0, [(0, KEPT)])
    segments = [{'id': str(second), 'text': str(second), 'start': second, 'end': second} for second in (0, 60, 75)]
    rows[C + 'a']['transcript_segments'] = segments
    loaded = {'a': deepcopy(rows[C + 'a'])}
    deleted_time.leave_out(MemoryQuery(rows), 'u', loaded)
    assert [segment['text'] for segment in loaded['a']['transcript_segments']] == ['75']


def left_out(rows):
    """What one planning takes out of recording ``a``: its remaining lines, the seconds no card may claim, the count."""
    loaded = {'a': deepcopy(rows[C + 'a'])}
    deleted_time.leave_out(MemoryQuery(rows), 'u', loaded)
    row = loaded['a']
    spans = [tuple((edge - AT).total_seconds() for edge in span) for span in row.get(deleted_time.LEFT_OUT, ())]
    return [segment['text'] for segment in row['transcript_segments']], spans, row.get(deleted_time.LINES)


def said(rows, *times, begins=0, **updates):
    """Recording ``a`` with one line for each (start, end) of ``times``. The line's text is its start."""
    recording(rows, 'a', begins, [(0, KEPT)], **updates)
    rows[C + 'a']['transcript_segments'] = [
        {'id': str(n), 'text': str(start), 'start': start - begins, **({'end': end - begins} if end else {})}
        for n, (start, end) in enumerate(times)
    ]


def test_only_a_line_that_lies_whole_in_a_card_stays_with_it():
    rows = {}
    deleted(rows)
    said(rows, (0, 10), (20, 30), claims=[interval('card', 0, 25), {'conversation_id': 'card', 'start': at(40)}])
    assert left_out(rows) == (['0'], [(25, 60)], {'inside': 1, 'beside': 0})


def test_the_time_of_a_line_across_the_edge_goes_whole_and_another_line_keeps_its_own():
    rows = {}
    deleted(rows)
    said(rows, (-20, 5), (55, 90), (75, 80), begins=-20)
    assert left_out(rows) == (['75'], [(-20, 75), (80, 90)], {'inside': 2, 'beside': 0})


def test_a_line_that_an_earlier_deletion_hides_is_not_taken_out_again():
    rows = {}
    deleted(rows)
    said(rows, (0, 10), (20, 30), deleted_spans=[interval('other', 0, 10)])
    assert left_out(rows) == (['0'], [(0, 60)], {'inside': 1, 'beside': 0})


def test_the_mark_of_another_conversation_does_not_tell_when_this_one_ended():
    rows = {}
    deleted(rows, finished_at=None)
    said(rows, (20, 30), deleted_spans=[interval('other', 40, 50)])
    assert left_out(rows) == (['20'], [], None)


def test_the_last_of_its_own_marks_tells_when_a_conversation_without_an_end_ended():
    rows = {}
    dead = deleted(rows, finished_at=None)
    said(rows, (20, 30), (70, 80), deleted_spans=[interval(dead, 0, 20), interval(dead, 40, 60)])
    assert left_out(rows) == (['70'], [(0, 60)], {'inside': 1, 'beside': 0})


def test_a_line_inside_one_deleted_conversation_and_beside_another_counts_once():
    rows = {}
    deleted(rows)
    deleted(rows, 66, 120)
    said(rows, (20, 30), (56, 60), (80, 90))
    assert left_out(rows) == ([], [(0, 60), (56, 120)], {'inside': 3, 'beside': 0})


def test_a_line_without_an_end_counts_where_it_starts():
    rows = {}
    deleted(rows)
    said(rows, (30, None), (75, None))
    assert left_out(rows) == (['75'], [(0, 60)], {'inside': 1, 'beside': 0})


def test_a_short_line_within_a_long_one_does_not_shorten_the_search():
    rows = {}
    deleted(rows, 300, 360)
    said(rows, (0, 600), (10, 20))
    assert left_out(rows) == (['10'], [(0, 10), (20, 600)], {'inside': 1, 'beside': 0})


def test_the_search_ends_with_the_speech_and_takes_a_conversation_that_began_right_there():
    rows = {}
    found = deleted(rows, 10, 60)
    deleted(rows, 11, 60)
    deleted(rows, 86400, 86460)
    assert set(deleted_time._markers(MemoryQuery(rows), 'u', [(at(0), at(10))])) == {found}


async def test_a_pass_that_leaves_the_queue_alone_counts_nothing(real, monkeypatch):
    deleted(real.rows)
    before, commit = lines('inside'), service._commit
    monkeypatch.setattr(service, '_commit', lambda *args, **kw: commit(*args, **{**kw, 'clear_pending': False}))
    recording(real.rows, 'a', 0, [(0, DELETED), (400, KEPT)])
    await real.run(1)
    assert real.refusals == [] and 'a' in owed(real.rows) and lines('inside') == before


async def test_a_recording_that_has_left_the_queue_is_not_counted_again_with_another_one(real):
    deleted(real.rows)
    recording(real.rows, 'a', 0, [(0, DELETED), (400, KEPT)])
    await settled(real)
    before = lines('inside')
    recording(real.rows, 'b', 420, [(0, OTHER)])
    await settled(real)
    assert ('a', 'b') in cards(real.rows) and shown(real.rows, OTHER) and lines('inside') == before


async def test_a_recording_that_got_words_during_the_save_is_counted_by_the_pass_that_takes_them(real, monkeypatch):
    deleted(real.rows)
    before, commit = lines('inside'), service._commit
    recording(real.rows, 'a', 0, [(0, DELETED), (400, KEPT)])

    def late(uid, token, recordings, *args, **kw):
        monkeypatch.setattr(service, '_commit', commit)
        row = real.rows[C + 'a']
        recordings['a'].update(_v3_fence=source_fence(row), _v3_revision=0)  # The row has had a write since.
        row['transcript_segments'] = [*row['transcript_segments'], {'id': 'z', 'text': OTHER, 'start': 420, 'end': 430}]
        return commit(uid, token, recordings, *args, **kw)

    monkeypatch.setattr(service, '_commit', late)
    await real.run(1)
    assert real.refusals == [] and 'a' in owed(real.rows) and lines('inside') == before
    await settled(real)
    assert shown(real.rows, OTHER) and lines('inside') == before + 1
