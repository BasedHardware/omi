"""The minutes of a deleted conversation: which they are, who speaks in them, what is remembered and what is read."""

from datetime import timedelta
from uuid import NAMESPACE_URL, uuid5

import pytest

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_deleted_talk import (  # noqa: F401 -- fixtures
    at,
    card,
    delete_conversation,
    real,
    recording,
    refused,
    talk_of,
)
from tests.unit.test_conversations_v3_derived_budget import claim
from tests.unit.test_conversations_v3_head_set_aside import budget_group, frozen, switched_on  # noqa: F401
from tests.unit.test_conversations_v3_engine import entry
from tests.unit.test_conversations_v3_review import AT
from tests.unit.test_conversations_v3_size_quarantine import lease, owner  # noqa: F401
from utils.conversations.v3 import outline, planner, refused_talks


def saying(**said):
    """Recordings by id with their lines, (start, end) in seconds. ``landed`` is on a card already."""
    return {
        rid: {
            'started_at': at(lines[0][0] if lines else 0),
            'v3_pending': rid != 'landed',
            'claims': [],
            'transcript_segments': [
                {'text': 'words', 'start': start - lines[0][0], 'end': end - lines[0][0]} for start, end in lines
            ],
        }
        for rid, lines in said.items()
    }


def refusal(rows, recordings, marker=None, existing=(), begins=None):
    found = refused_talks.refusal(
        {'dead': marker or {}},
        rows,
        dict.fromkeys(existing),
        recordings,
        begins={cid: {'start': at(start), 'recordings': rids} for cid, (start, rids) in (begins or {}).items()},
        sources=store._direct_documents,
        gap=timedelta(minutes=5),
    )
    if 'dead' not in found:
        return None
    start, end = ((found['dead'][name] - AT).total_seconds() for name in ('start', 'end'))
    return start, end, found['dead']['recordings']


def test_a_refusal_names_the_minutes_and_every_waiting_recording_that_speaks_in_them():
    rows = [card('dead', 0, 60, b=(40, 60), a=(0, 9), silent=(3, 3), landed=(1, 5)), card('n', 90, 300, d=(90, 300))]
    recordings = saying(b=[(40, 60)], a=[(0, 9)], silent=[], landed=[(1, 5)], d=[(90, 300)])
    # The plan leaves out what repeats another recording: z is on no card.
    recordings |= saying(z=[(-2, 8)], before=[(-20, 0)], after=[(60, 70)], around=[(-30, -20), (70, 80)])
    recordings['silent']['started_at'] = at(3)
    assert refusal(rows, recordings) == (0, 60, ['z', 'a', 'silent', 'b'])
    assert refusal(rows, recordings, existing=['dead']) is None  # The owner has that card.
    assert refusal(rows[1:], recordings) is None  # The id is that of a neighbour the commit changes.


@pytest.mark.parametrize(
    'marker, end, waiting',
    [
        ({'finished_at': 30}, 30, ['a']),
        ({'finished_at': 95}, 95, ['a', 'b', 'd']),
        ({'finished_at': 30, 'deleted_at': 45}, 30, ['a']),
        ({'finished_at': 30, 'deleted_at': 45, 'has_merged_sources': True}, 45, ['a', 'b']),
        ({'finished_at': None, 'deleted_at': 35}, 35, ['a']),
        ({'deleted_at': 1000}, 60, ['a', 'b']),
        ({'deleted_at': -10}, 60, ['a', 'b']),
        ({'finished_at': -5}, 60, ['a', 'b']),
        ({'finished_at': 0}, 0, ['a']),
    ],
)
def test_the_marker_tells_where_the_deleted_conversation_ended(marker, end, waiting):
    """What was said after it, or after the delete, is planned with it and was never a part of it."""
    marker = {name: at(value) if type(value) is int else value for name, value in marker.items()}
    rows = [card('dead', 0, 60, a=(0, 9), b=(40, 60)), card('n', 90, 300, d=(90, 300))]
    assert refusal(rows, saying(a=[(0, 9)], b=[(40, 60)], d=[(90, 300)]), marker) == (0, end, waiting)


def test_a_talk_behind_other_speech_goes_on_with_what_followed_it_then():
    said = saying(e=[(-60, -50), (25, 28), (45, 90)], a=[(0, 9)], b=[(20, 40)], late=[(341, 350)])
    rows, begins = [card('n', -60, 350, e=(-60, 90), a=(0, 9), b=(20, 40), late=(341, 350))], {'dead': (0, ['a'])}
    # e speaks just before the talk began, so it was no part of it. What it says in the minutes waits all the same.
    assert refusal(rows, said, begins=begins) == (0, 40, ['e', 'a', 'b'])
    said['late'] = saying(late=[(340, 350)])['late']
    assert refusal(rows, said, begins=begins) == (0, 350, ['e', 'a', 'b', 'late'])
    assert refusal(rows, said, {'finished_at': at(9)}, begins=begins) == (0, 9, ['a'])
    # Long before is another conversation, and what is on a card already is not said anew.
    said['e'] = saying(e=[(-900, -800), (45, 90)])['e']
    said['b']['claims'] = [{'conversation_id': 'shown', 'start': at(20), 'end': at(40)}]
    del said['late']
    assert refusal(rows, said, begins=begins) == (0, 90, ['e', 'a'])


@pytest.mark.parametrize('over', [None, 20])
def test_a_remembered_talk_keeps_its_minutes(over):
    rows = [card('dead', 0, 60, a=(0, 9), e=(40, 60))]
    recordings = saying(a=[(0, 9)], e=[(40, 60)])
    recordings['a'][refused_talks.MARK] = {'dead': {'start': at(0), 'end': at(20), 'since': AT, 'recordings': ['a']}}
    if over:
        recordings['a'][refused_talks.MARK]['dead']['over'] = at(over)
    found = refused_talks.refusal(
        {'dead': {}}, rows, {}, recordings, begins={}, sources=store._direct_documents, gap=timedelta(minutes=5)
    )
    end = at(over) if over else refused_talks.FOREVER
    assert found == {'dead': {'start': at(0), 'end': at(20), 'over': end, 'recordings': ['a']}}


@pytest.mark.parametrize(
    'markers, head, feeders',
    [
        ({'dead'}, 'a', ('a', 'b')),
        ({'dead', 'later'}, 'a', ('a', 'b', 'd')),
        ({'dead', 'neighbour'}, None, ()),
        ({'dead', 'stored'}, None, ()),
        ({'stored'}, None, ()),
        ({'landed'}, None, ()),
        ({'nothing'}, None, ()),
    ],
)
def test_a_refusal_is_pinned_only_when_new_cards_alone_explain_it(markers, head, feeders):
    rows = [
        card('later', 200, 300, d=(200, 300)),
        card('dead', 0, 60, a=(0, 9), b=(40, 60)),
        card('stored', 400, 500, f=(400, 500)),
        card('landed', 600, 700, landed=(600, 700)),
        card('nothing', 800, 900),
    ]
    recordings = saying(a=[(0, 9)], b=[(40, 60)], d=[(200, 300)], f=[(400, 500)], landed=[(600, 700)])
    error = store._deleted_conflict(dict.fromkeys(markers, {}), {}, rows, rows, {'stored': {}}, recordings)
    assert (error.head, error.feeders) == (head, feeders) and error.loaded == {*'abdf', 'landed'}
    assert error.refused.keys() == markers - {'neighbour', 'stored'}


def test_a_recording_that_starts_with_the_talk_by_another_clock_is_a_part_of_it():
    """Its first line is before the talk began, or after all that the talk said."""
    rows, begins = [card('n', -60, 350, e=(-60, -50), a=(0, 9), z=(-3, 40))], {'dead': (0, ['a', 'z', 'y'])}
    said = saying(e=[(-60, -50)], a=[(0, 9)], z=[(-3, 6), (30, 40)], y=[(9, 12)])
    assert refusal(rows, said, begins=begins) == (0, 40, ['z', 'a', 'y'])
    assert refusal(rows, said, {'finished_at': at(9)}, begins=begins) == (0, 9, ['z', 'a', 'y'])
    begins['dead'][1].remove('z')  # Without that it is speech from before.
    assert refusal(rows, said, begins=begins) == (0, 12, ['z', 'a', 'y'])
    said['a'][refused_talks.MARK] = {'dead': {'start': at(0), 'end': at(9), 'since': AT, 'recordings': ['a']}}
    assert refusal(rows, said, begins=begins) == (0, 9, ['z', 'a', 'y'])


GAP, NEAR = timedelta(minutes=5), timedelta(seconds=10)


@pytest.mark.parametrize(
    'case, starts',
    [
        ('one line', [0]),
        ('two talks', [0, 400]),
        ('no silence between them', [0]),
        ('goes on with what is on a card', []),
        ('begins again after what is on a card', [400]),
        ('hidden by a mark', []),
        ('hidden by a mark, then goes on', [20]),
        ('hidden by a mark in part', []),
        ('a short line inside a long one', [0, 791]),
    ],
)
def test_a_recording_starts_to_speak_after_a_silence(case, starts):
    lines = {
        'two talks': [(0, 9), (400, 410)],
        'no silence between them': [(0, 9), (309, 320), (15, 20)],
        'goes on with what is on a card': [(0, 9), (20, 30)],
        'begins again after what is on a card': [(0, 9), (400, 410)],
        'hidden by a mark, then goes on': [(0, 9), (20, 30)],
        'a short line inside a long one': [(0, 200), (10, 20), (480, 490), (791, 800)],
    }.get(case, [(0, 9)])
    recording = saying(a=lines)['a']
    if 'on a card' in case:
        recording['claims'] = [{'conversation_id': 'x', 'start': at(0), 'end': at(9)}]
    elif case.startswith('hidden'):
        begins = at(5 if 'in part' in case else 0)
        recording['deleted_spans'] = [{'conversation_id': 'x', 'start': begins, 'end': at(9)}]
    assert [start for start, _ in refused_talks.starts(recording, GAP)] == [at(start) for start in starts]


def id_of(seconds):
    return str(uuid5(NAMESPACE_URL, f'v3:u:{at(seconds).isoformat()}'))


BEGAN, MARK = refused_talks.BEGAN, refused_talks.MARK


@pytest.mark.parametrize(
    'said, marker, mark, found',
    [
        (0, {}, None, BEGAN),
        (10, {}, None, BEGAN),
        (-10, {}, None, BEGAN),
        (11, {}, None, None),
        (-11, {}, None, None),
        (0, {'conversation_id': 'moved'}, None, None),  # Not a card of the builder, as far as anyone can tell.
        (0, {'conversation_id': 'moved', 'v3_derived': True}, None, BEGAN),
        (5, {}, 'dead', None),  # What the recording says right after its own deleted words.
        (-5, {}, 'dead', None),
        (0, {}, 'dead', BEGAN),
        (5, {'finished_at': 9}, 'dead', MARK),  # The mark is not complete.
        (9, {'finished_at': 9}, 'dead', None),
        (5, {}, 'another', BEGAN),
        (0, {'finished_at': 9}, None, MARK),
        (8, {'finished_at': 9}, None, MARK),
        (9, {'finished_at': 9}, None, None),  # Said right after it.
        (-4, {'finished_at': 9}, None, MARK),
        (-5, {'finished_at': 9}, None, BEGAN),
        (-10, {'finished_at': 9}, None, BEGAN),
        (-11, {'finished_at': 9}, None, None),
        (-5, {'finished_at': 9}, 'dead', None),
        (3, {'finished_at': 0}, None, None),
        (200, {'finished_at': 300}, None, MARK),
        (200, {'finished_at': 300, 'has_merged_sources': True}, None, None),  # The end of one of its sources.
        (5, {'finished_at': 300, 'has_merged_sources': True}, None, BEGAN),
        (5, {'finished_at': -1}, None, BEGAN),
    ],
)
def test_a_recording_that_speaks_in_deleted_minutes_or_starts_when_they_began_is_marked(said, marker, mark, found):
    recordings = saying(a=[(said, said + 5)], landed=[(0, 5)])
    if mark:
        recordings['a']['deleted_spans'] = [{'conversation_id': mark, 'start': at(-90), 'end': at(-80)}]
        recordings['a']['deleted_spans'][0]['conversation_id'] = id_of(0) if mark == 'dead' else mark
    marker = {name: at(value) if type(value) is int else value for name, value in marker.items()}
    cid = marker.pop('conversation_id', id_of(0))
    waiting = {'a': refused_talks.waiting_lines(recordings['a'])}
    started = {'a': refused_talks.starts(recordings['a'], GAP)}
    refused_talks.mark_deleted('u', recordings, waiting, started, cid, {'created_at': at(0), **marker}, NEAR)
    line, ended = (at(said), at(said + 5)), marker.get('finished_at')
    marks = {BEGAN: {cid: (at(0), line)}, MARK: {cid: {'start': at(0), 'end': ended, 'over': ended}}}
    assert {field: recordings['a'][field] for field in marks if field in recordings['a']} == (
        {found: marks[found]} if found else {}
    )
    assert not marks.keys() & recordings['landed'].keys()


def test_only_the_line_that_starts_beside_the_deleted_minutes_makes_it_a_copy():
    """What goes on without a silence before them is other speech, and so is what comes later."""
    recordings, started = saying(a=[(-300, -290), (-8, -4), (100, 110)]), {'a': [(at(-300), at(-290))]}
    waiting = {'a': refused_talks.waiting_lines(recordings['a'])}
    refused_talks.mark_deleted('u', recordings, waiting, started, id_of(0), {'created_at': at(0)}, NEAR)
    refused_talks.mark_deleted(
        'u', recordings, waiting, started, id_of(0), {'created_at': at(0), 'finished_at': at(50)}, NEAR
    )
    assert not {MARK, BEGAN} & recordings['a'].keys()


def delete(recordings, start, end=None):
    """Mark ``recordings`` for the deleted conversation of these seconds."""
    waiting = {rid: refused_talks.waiting_lines(row) for rid, row in recordings.items()}
    started = {rid: refused_talks.starts(row, GAP) for rid, row in recordings.items()}
    marker = {'created_at': at(start), **({} if end is None else {'finished_at': at(end)})}
    refused_talks.mark_deleted('u', recordings, waiting, started, id_of(start), marker, NEAR)


@pytest.mark.parametrize('case', ['known end', 'no end', 'remembered'])
def test_a_recording_that_waits_for_nothing_is_planned_without_the_deleted_minutes(case):
    """Its words there were a copy of the deleted ones. What a card has of it stays, and so does the rest."""
    said = [(-400, -390), (-5, -1), (3, 9), (10, 20), (30, 40), (400, 410)]
    recordings = saying(landed=said, b=said)
    recordings['landed']['claims'] = [{'conversation_id': 'x', 'start': at(10), 'end': at(20)}]
    if case == 'remembered':
        refused_talks.mark(recordings, {id_of(0): {'start': at(0), 'end': at(40)}})
    else:
        delete(recordings, 0, 40 if case == 'known end' else None)
    gone = {'known end': {(-5, -1), (3, 9), (30, 40)}, 'remembered': {(3, 9), (30, 40)}}.get(case, set())
    left = [(at(start), at(end)) for start, end in said if (start, end) not in gone]
    assert refused_talks.lines(recordings['landed']) == left and BEGAN not in recordings['landed']
    runs = {'known end': [(-5, 9), (30, 40)], 'remembered': [(3, 9), (30, 40)]}.get(case, [])
    assert recordings['landed'].get(refused_talks.LEFT_OUT, []) == [(at(start), at(end)) for start, end in runs]
    assert len(refused_talks.lines(recordings['b'])) == len(said) and {MARK, BEGAN} & recordings['b'].keys()


def test_a_recording_can_speak_in_several_deleted_conversations():
    recordings = saying(a=[(0, 9), (400, 409), (800, 809)])
    delete(recordings, 0, 9)
    delete(recordings, 400, 409)
    refused_talks.mark(recordings, {'remembered': {'start': at(800), 'end': at(809)}})
    assert recordings['a'][MARK].keys() == {id_of(0), id_of(400), 'remembered'}


@pytest.mark.parametrize('end, said, mark', [(None, [0, 6, 400], {BEGAN}), (9, [400], set())])
def test_a_recording_that_still_goes_on_is_planned_without_lines_of_known_minutes(end, said, mark):
    """Without an end it is marked like every other one. What was read from the document stays whole."""
    recordings = saying(a=[(0, 5), (6, 8), (400, 405)])
    recordings['a']['status'] = 'in_progress'
    read = recordings['a']['transcript_segments']
    delete(recordings, 0, end)
    assert [line['start'] for line in recordings['a']['transcript_segments']] == said and len(read) == 3
    assert {MARK, BEGAN} & recordings['a'].keys() == mark


def test_the_minutes_of_every_deleted_conversation_are_left_out():
    recordings = saying(a=[(0, 5), (100, 105), (200, 209), (201, 203)])
    recordings['a']['status'] = 'in_progress'
    delete(recordings, 0, 5)
    delete(recordings, 200, 209)
    assert recordings['a'][refused_talks.LEFT_OUT] == [(at(0), at(5)), (at(200), at(209))]


@pytest.mark.parametrize('card', ['new', 'closed', 'closed and takes late speech'])
def test_a_card_does_not_claim_what_it_leaves_out(card):
    said = [(0, 9), (20, 29), (40, 49), (60, 69)]
    recording = {**saying(a=said)['a'], 'id': 'a', 'recording': True, 'source': 'omi'}
    (window,) = planner.windows(outline.stretches([recording], AT + timedelta(hours=9)), [[entry()]])
    left = [line for line in window['lines'] if line['start'] != at(20)]
    recording[refused_talks.LEFT_OUT] = [(at(20), at(29))]
    existing, claims = None, [(0, 20), (29, 69)]
    if card != 'new':
        recording['claims'] = [{'conversation_id': 'x', 'start': at(40), 'end': at(49)}]
        existing = {'id': 'x', 'status': 'completed', 'started_at': at(40), 'finished_at': at(49), 'structured': {}}
        existing |= {'transcript_segments': [], 'v3_recording_ids': ['a']}
        claims = [(40, 49)] if card == 'closed' else [(0, 20), (29, 40), (40, 49), (49, 69)]
    window = {**window, 'lines': left, '_absorbed_late': card == 'closed and takes late speech'}
    row = planner.build('u', window, {'a': recording}, existing)
    assert row['_v3_claims'] == {'a': [{'start': at(start), 'end': at(end)} for start, end in claims]}


@pytest.mark.parametrize('claims', [['x'], [{'start': str(AT), 'end': str(at(9))}], [{'start': at(0)}], [{}]])
@pytest.mark.parametrize('spans', [None, [{}], [{'start': None, 'end': None}], [{'start': str(at(20)), 'end': at(30)}]])
def test_odd_stored_rows_are_read(claims, spans):
    """Times stored as text count. What has no times says nothing."""
    recording = {**saying(a=[(0, 9), (20, 29)])['a'], 'claims': claims, 'deleted_spans': spans}
    left = [(0, 9)] if spans and spans[0].get('end') else [(0, 9), (20, 29)]
    placed = [(0, 9)] if claims[0] != 'x' and claims[0].get('end') else []
    assert refused_talks.lines(recording) == [(at(a), at(b)) for a, b in left]
    assert refused_talks.waiting_lines(recording) == [(at(a), at(b)) for a, b in left if (a, b) not in placed]


@pytest.mark.parametrize(
    'start, end, found',
    [
        (-60, 90, True),
        (0, 9, True),
        (19, 90, True),  # The words are left out for a copy that begins ten seconds after they end.
        (20, 90, False),
        (-60, 0, True),
        (-60, -1, False),
    ],
)
def test_only_a_card_of_that_time_is_asked_about_the_deleted_conversation(start, end, found):
    recordings = {**saying(a=[(0, 9)], b=[(0, 9)], c=[(0, 9)]), 'd': {}}
    for rid in 'ab':
        recordings[rid][refused_talks.BEGAN] = {'dead': (at(1), (at(0), at(9)))}
    rows = [card('far', 5000, 5090, x=(5000, 5090)), card('n', start, end, a=(start, end))]
    expected = {'dead': {'start': at(1), 'recordings': ['a', 'b']}} if found else {}
    assert refused_talks.begun(rows, recordings, NEAR) == expected


@pytest.mark.parametrize(
    'said, end, found',
    [
        ({'b': [(30, 40)]}, 40, ['b']),
        ({'b': [(310, 320)]}, 320, ['b']),
        ({'b': [(311, 320)]}, 10, []),
        ({'d': [(300, 400)], 'b': [(30, 40)]}, 400, ['d', 'b']),
        ({'b': [(30, 40), (330, 335), (900, 950)]}, 335, ['b']),
        ({'b': [(-20, -10), (30, 40)]}, 10, []),  # It spoke before the talk began.
        ({'b': [(-20, 5), (30, 40)]}, 10, ['b']),
        ({'b': [(0, 0)]}, 10, ['b']),
        ({'b': []}, 10, []),
        ({'b': [(499, 700)], 'd': [(250, 260)]}, 500, ['b', 'd']),
        ({'b': [(500, 700)], 'd': [(250, 260)]}, 260, ['d']),  # Said after it was over.
    ],
)
def test_what_a_pass_did_not_load_belongs_to_the_talk_it_goes_on_with(said, end, found):
    talk = {**talk_of('a', end=10)['dead'], 'over': at(500)}
    said = {rid: [(at(start), at(stop)) for start, stop in each] for rid, each in said.items()}
    whole = refused_talks.with_unloaded(talk, said, timedelta(minutes=5))
    assert whole == {**talk, 'end': at(end), 'recordings': ['a', *found]}


def test_the_rest_of_a_talk_is_read_in_pages_without_what_the_pass_had(real, monkeypatch):
    monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 2)
    for rid, start in {'n0': 11, 'n1': 12, 'n2': 13, 'n3': 14, 'b': 200, 'd': 450, 'x': 800, 'y': -1300}.items():
        recording(real.rows, rid, start, [(0, 'something else')])
    recording(real.rows, 'earlier', -600, [(0, 'something else'), (605, 'and in the minutes too')])
    recording(real.rows, 'shown', 15, [(0, 'something else')], claims=[claim('live', at(15), 10)])
    loaded, talks = frozenset(('a', 'n1', 'n2', 'n3')), talk_of('a', end=10)
    look = lambda known={}: store._whole_talks(real.strict, 'u', talks, loaded, known)
    assert look()['dead'] == {**talks['dead'], 'end': at(210), 'recordings': ['a', 'earlier', 'n0', 'b']}  # Four reads.
    monkeypatch.setattr(store, 'WHOLE_TALK_PAGES', 5)
    assert look()['dead'] == {**talks['dead'], 'end': at(460), 'recordings': ['a', 'earlier', 'n0', 'b', 'd']}
    assert look({'dead': {}}) == talks  # Known already.
    monkeypatch.setattr(store, 'WHOLE_TALK_PAGES', 1)
    assert look()['dead']['recordings'] == ['a', 'earlier']
    monkeypatch.setattr(store, 'HEAD_PEERS_LIMIT', 32)
    assert look()['dead']['recordings'] == ['a', 'earlier', 'n0', 'b']  # What goes on is in the first page.
    monkeypatch.setattr(store, '_pending_started_between', lambda *_: 1 / 0)
    assert look() == {} and look({'dead': {}}) == talks


async def test_a_talk_that_could_not_be_read_whole_is_remembered_the_next_time(real, monkeypatch):
    recording(real.rows, 'b', 30)
    delete_conversation(real.rows)
    look = store._pending_started_between
    monkeypatch.setattr(store, '_pending_started_between', lambda *_: 1 / 0)
    assert await real.run(1) == ['blocked'] and refused(real.rows) == {}
    monkeypatch.setattr(store, '_pending_started_between', look)
    assert await real.run(1) == ['blocked'] and refused(real.rows) == {0: ['a', 'b']}


def test_the_recordings_of_talks_that_share_one_are_set_aside_together():
    talks = {
        **talk_of('b', 'd', start=100, cid='second'),
        **talk_of('a', 'b', cid='first'),
        **talk_of('d', 'f', start=200, cid='third'),
        **talk_of('g', start=300, cid='apart'),
    }
    assert refused_talks.together(talks, talks) == ('a', 'b', 'd', 'f')
    assert refused_talks.together(talks, {'third', 'apart', 'unknown'}) == ('d', 'f')
    assert refused_talks.together(talks, {'unknown'}) == ()


def test_what_is_remembered_keeps_its_first_minutes_and_stays_bounded():
    now = lambda minutes: AT + timedelta(minutes=minutes)
    stored = refused_talks.merged(None, talk_of('a', 'b', end=9), frozenset(), now(20))
    assert stored == {'dead': {'start': at(0), 'end': at(9), 'since': now(20), 'recordings': ['a', 'b']}}
    stored['dead']['counted'] = now(30)
    again = refused_talks.merged(stored, talk_of('z', 'a', end=70), frozenset('b'), now(40))
    assert again == {'dead': {**stored['dead'], 'recordings': ['a', 'z']}}
    assert refused_talks.merged(again, {}, frozenset('az'), None) == {}
    marked = refused_talks.merged(again, talk_of('z'), frozenset(), now(40), frozenset('azb'))
    assert marked['dead']['recordings'] == ['z']  # a was read and says nothing in the minutes any more.
    assert refused_talks.merged(again, {}, frozenset(), now(40), frozenset('az')) == again
    assert refused_talks.merged(again, talk_of('d', cid='new'), frozenset('d'), now(41)) == again
    new = talk_of(*(f'r{number}' for number in range(refused_talks.LIMIT - 4)), cid='new')
    full = refused_talks.merged({**again, **talk_of('x', cid='old')}, new, frozenset(), now(50))
    assert list(full) == ['new', 'dead'] and full['dead']['recordings'] == ['a', 'z']  # The oldest one goes.
    large = refused_talks.merged(again, talk_of(*(f'r{n}' for n in range(500)), cid='new'), frozenset(), now(50))
    assert len(large['new']['recordings']) == refused_talks.LIMIT - 1 and list(large) == ['new']


def test_a_lease_has_room_for_all_that_is_remembered_beside_full_hold_lists():
    """The outline cache leaves 16 KiB of the lease free, and both can fill up before it is saved again."""
    from utils.firestore_document_size import estimate_firestore_document_bytes as size

    ids = [f'{number:036d}' for number in range(refused_talks.LIMIT)]
    many = refused_talks.merged(
        None, {k: v for cid in ids for k, v in talk_of(cid, cid=cid).items()}, frozenset(), at(0)
    )
    few = refused_talks.merged(None, talk_of(*ids, cid=ids[0]), frozenset(), at(0))
    listed = [f'{number:036d}' for number in range(store.SIZE_QUARANTINE_MAX)]
    holds = {
        store.SIZE_QUARANTINE_FIELD: listed,
        store.SIZE_QUARANTINE_AT_FIELD: dict.fromkeys(listed, at(0)),
        store.SET_ASIDE_REASON_FIELD: dict.fromkeys(listed, max(store.HEAD_SET_ASIDE_REASONS, key=len)),
    }
    for talks in (many, few):
        for talk in talks.values():
            talk['counted'] = at(0)
        assert size({refused_talks.FIELD: talks, **holds}, 'users/u/conversation_v3_leases/builder') < 16 * 1024


def test_a_long_wait_is_told_once_a_day():
    since, refused_now = {'dead': 3, 'old': 5, 'young': 1, 'other': 9}, ('dead', 'old', 'young', 'gone')
    talks = {k: v for cid in since for k, v in talk_of('a', cid, cid=cid).items()}
    now = AT + timedelta(days=10)
    for cid, days in since.items():
        talks[cid]['since'] = now - timedelta(days=days)
    tell = lambda after: refused_talks.long_waits(talks, dict.fromkeys(refused_now), after, timedelta(days=2))
    assert tell(now) == {'a': talks['old']['since'], 'dead': talks['dead']['since'], 'old': talks['old']['since']}
    assert tell(now + timedelta(hours=23)) == {}
    assert tell(now + timedelta(hours=24)).keys() == {'a', 'dead', 'old', 'young'}


@pytest.mark.parametrize(
    'case, back',
    [
        ('takes them', True),
        ('takes only what is said around them', False),
        ('begins right after them', False),
        ('had them already', False),
        ('had a part of them', True),
        ('they were on another card', True),
        ('they are marked', False),
        ('they are marked in part', True),
        ('nothing is said in them', False),
        ('a line without a length', True),
        ('a line that ends before it begins', True),
        ('the deleted conversation itself', False),
    ],
)
def test_only_a_card_that_would_show_the_deleted_words_anew_brings_them_back(case, back):
    """The recording says two things in the deleted minutes and one after them, and the card's minutes span them all."""
    claim_of = lambda cid, end: {'conversation_id': cid, 'start': at(0), 'end': at(end)}
    said = [
        {'text': text, 'start': start, 'end': start + 10} for start, text in ((0, 'one'), (20, 'two'), (40, 'kept'))
    ]
    a = {'started_at': at(0), 'claims': [], 'transcript_segments': said}
    a[refused_talks.MARK] = {'dead': {'start': at(0), 'end': at(30)}}
    row = {'id': 'card', '_v3_claims': {'a': [{'start': at(0), 'end': at(50)}]}}
    if case == 'takes only what is said around them':  # Its one claim goes from the first line to the last.
        a['transcript_segments'] = [{'text': 'before', 'start': -9, 'end': 0}, said[2]]
        row['_v3_claims'] = {'a': [{'start': at(-9), 'end': at(50)}]}
    elif case == 'begins right after them':
        row['_v3_claims'] = {'a': [{'start': at(30), 'end': at(50)}]}
    elif case.startswith('had'):
        a['claims'] = [claim_of('card', 30 if 'already' in case else 10)]
    elif case == 'they were on another card':
        a['claims'] = [claim_of('other', 30)]
    elif case.startswith('they are marked'):
        a['deleted_spans'] = [claim_of('dead', 10 if 'part' in case else 30)]
    elif case == 'nothing is said in them':
        a['transcript_segments'] = [*({**s, 'text': ' '} for s in said[:2]), said[2]]
    elif case == 'the deleted conversation itself':
        row['id'] = 'dead'
    elif case.startswith('a line'):
        a['transcript_segments'] = [{'text': 'one', 'start': 30, 'end': 30 if 'length' in case else 0}]
    assert refused_talks.returning([row], {'a': a}) == ({'dead'} if back else set())
