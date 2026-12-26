"""Two people speak at once at the edge of a deleted conversation (utils/conversations/v3/deleted_copies.py)."""

from copy import deepcopy
from datetime import timedelta
import random

import pytest

from tests.unit.fixtures.deleted_copies_owner import (  # noqa: F401 -- owner is a fixture
    FIRST,
    MARK,
    OTHER,
    at,
    cards_after,
    delete,
    lines_of,
    owner,
    recording,
    still_goes_on,
    words,
)
from tests.unit.test_hidden_speech_term import go, sweep, until  # noqa: F401 -- fixtures
from utils.conversations.v3 import deleted_copies

# The first minute is deleted, and five seconds more are its margin.
CASES = {
    'it goes on under the next line': ([(50, 68), (55, 90)], [55]),
    'under the next conversation for long': ([(2, 40), (50, 68), (57, 120)], [57]),
    'under two lines': ([(50, 69), (56, 80), (58, 100)], [56, 58]),
    'three people, each over the one before': ([(47, 66), (56, 72), (60, 110)], [60]),
    'it began under the line before': ([(-40, 0), (-14, 12), (20, 58)], [-40]),
    'said wholly during the next line': ([(5, 30), (50, 95), (54, 58)], [50, 54]),
    'said during a line that is said during another': ([(50, 95), (54, 60), (55, 59.5)], [50, 54, 55]),
    'a second longer than the next line': ([(51.2, 58), (52, 90)], [51.2, 52]),
    'each a little longer than the next': ([(50.4, 56), (51.2, 58), (52, 90)], [50.4, 51.2, 52]),
    'a short word before the next line': ([(58, 58.6), (59, 90)], [59]),
    'they do not meet': ([(5, 30), (50, 58), (70, 95)], [70]),
}
SINCE = {
    'nothing': lambda rows: None,
    'the mark is gone': lambda rows: rows.pop(MARK),
    'the deleted recording is gone': lambda rows: rows.pop(FIRST),
    'its clock is in doubt': lambda rows: rows[OTHER].update(capture_time_trust='untrusted'),
}


def begins(cards):
    return [round(begin, 3) for begin, _ in lines_of(cards)]


async def each_pass(client, monkeypatch, held, since=None, passes=3):
    """What the conversations show after each pass, and what changes after the first."""
    seen = []
    for _ in range(passes):
        seen.append(begins(await cards_after(client, monkeypatch, held, passes=1)))
        held = client.rows[OTHER]
        if len(seen) == 1 and since:
            since(client.rows)
    return seen


@pytest.mark.asyncio
@pytest.mark.parametrize('since', SINCE.values(), ids=SINCE.keys())
@pytest.mark.parametrize('said,shown', CASES.values(), ids=CASES.keys())
async def test_a_line_that_the_next_one_covers_in_part_stays_hidden(owner, monkeypatch, said, shown, since):
    held = recording(*(words(*line) for line in said))
    if said[0][0] < 0:
        held = recording(*(words(low + 40, high + 40) for low, high in said), started_at=at(-40))
    assert await each_pass(owner, monkeypatch, held, since) == [shown] * 3
    assert bool(owner.rows[OTHER].get('v3_hidden_spans')) is (len(shown) < len(said))


@pytest.mark.asyncio
@pytest.mark.parametrize('seed', range(15))
async def test_no_pass_changes_what_the_first_one_showed(owner, monkeypatch, seed):
    random_ = random.Random(seed)
    before = deepcopy(dict(owner.rows))
    for _ in range(10):
        owner.rows.clear()
        owner.rows.update(deepcopy(before))
        starts = sorted(random_.uniform(0, 90) for _ in range(random_.randint(2, 6)))
        said = [(round(low, 3), round(low + random_.choice([0.4, 1, 6, 15, 40]), 3)) for low in starts]
        since = random_.choice(list(SINCE.values()))
        seen = await each_pass(owner, monkeypatch, recording(*(words(*line) for line in said)), since)
        assert seen == seen[:1] * 3, said
        row = owner.rows[OTHER]
        hidden = [low for low, _ in said if low not in seen[0]]
        assert row.get('v3_hides_speech', False) is bool(hidden), said
        # Each hidden line has a time of its own to be cut in, which touches no line that is shown.
        spans = [
            ((span['start'] - at(0)).total_seconds(), (span['end'] - at(0)).total_seconds())
            for span in row.get('v3_hidden_spans') or []
        ]
        assert [low for low, high in said if any(low < b and high > a for a, b in spans)] == hidden, said


@pytest.mark.asyncio
async def test_a_deleted_line_that_arrives_after_the_one_over_it(owner, monkeypatch):
    assert await each_pass(owner, monkeypatch, recording(words(55, 90)), passes=1) == [[55]]
    late = {**recording(words(50, 68), words(55, 90)), 'claims': owner.rows[OTHER]['claims']}
    assert await each_pass(owner, monkeypatch, late) == [[55]] * 3


@pytest.mark.asyncio
async def test_a_longer_line_that_arrives_over_a_hidden_one_brings_it_back(owner, monkeypatch):
    """The one exception to what stays hidden. Its sound plays in the line that stays, and no cut could take it alone."""
    assert begins(await cards_after(owner, monkeypatch, recording(words(50, 58), words(100, 158)))) == [100]
    more = recording(words(49, 90), words(50, 58), words(100, 158))['transcript_segments']
    held = {**owner.rows[OTHER], 'transcript_segments': more}
    assert await each_pass(owner, monkeypatch, held) == [[49, 50, 100]] * 3
    assert not owner.rows[OTHER]['v3_hides_speech'] and until(owner) is None


@pytest.mark.asyncio
async def test_a_deletion_that_comes_between_two_passes(owner, monkeypatch):
    """The first pass showed one line. Then the minute before it is deleted, and its lines arrive here too."""
    deletion = {path: owner.rows.pop(path) for path in (MARK, FIRST)}
    assert await each_pass(owner, monkeypatch, recording(words(55, 90)), passes=1) == [[55]]
    owner.rows.update(deletion)
    more = recording(words(20, 40), words(44, 57), words(50, 68), words(55, 90))
    late = {**more, 'claims': owner.rows[OTHER]['claims']}
    assert await each_pass(owner, monkeypatch, late) == [[55]] * 3
    assert owner.rows[OTHER]['v3_hides_speech']


@pytest.mark.asyncio
async def test_a_deletion_between_two_passes_takes_nothing_that_is_shown(owner, monkeypatch):
    deletion = {path: owner.rows.pop(path) for path in (MARK, FIRST)}
    held = recording(words(47, 66), words(56, 72), words(60, 110))
    seen = await each_pass(owner, monkeypatch, held, lambda rows: rows.update(deletion))
    assert seen == [[47, 56, 60]] * 3 and not owner.rows[OTHER].get('v3_hides_speech')


@pytest.mark.parametrize('end,hidden', [(75, False), (66, True)], ids=['after it', 'deleted too'])
def test_a_line_whose_beginning_a_conversation_has(owner, end, hidden):
    """Only its rest, from second 60 on, is asked about."""
    claim = {'conversation_id': 'card', 'start': at(20), 'end': at(60)}
    held = {**recording(words(20, 25), words(30, end), claims=[claim]), 'id': 'other'}
    deleted_copies.find(owner, 'u', [held])
    assert deleted_copies.hides(held, at(30), at(end)) is hidden


def test_a_line_mostly_after_the_deletion_stays_when_another_covers_its_end(owner):
    claim = {'conversation_id': 'card', 'start': at(70), 'end': at(120)}
    held = {**recording(words(55, 90), words(70, 120), claims=[claim]), 'id': 'other'}
    deleted_copies.find(owner, 'u', [held])
    assert not deleted_copies.hides_speech(held)


@pytest.mark.asyncio
async def test_a_second_recording_of_both_people_does_not_bring_it_back(owner, monkeypatch):
    """Each of the two holds both lines. What one shows is not a reason to show the deleted line of the other."""
    second = recording(words(49, 67), words(54, 89), started_at=at(1), v3_pending_since=at(1))
    owner.rows[('users', 'u', 'conversations', 'second')] = second
    seen = await each_pass(owner, monkeypatch, recording(words(50, 68), words(55, 90)))
    assert seen == [[55]] * 3
    assert second['v3_hides_speech'] and owner.rows[OTHER]['v3_hides_speech']


@pytest.mark.asyncio
async def test_the_end_of_the_term_takes_the_hidden_line_and_not_the_one_over_it(owner, monkeypatch, sweep, go):
    await each_pass(owner, monkeypatch, recording(words(50, 68), words(55, 90)))
    assert await sweep(until(owner) + timedelta(minutes=1)) == (['cut'], 0)
    row = owner.rows[OTHER]
    assert row['v3_hides_speech'] is False and not row['v3_hidden_spans']
    held = {**row, 'v3_pending': True}
    assert deleted_copies.left_out(held, at(50), at(68)) and not deleted_copies.left_out(held, at(55), at(90))
    assert await each_pass(owner, monkeypatch, held) == [[55]] * 3


@pytest.mark.asyncio
async def test_an_opened_deletion_shows_the_line_again(owner, monkeypatch):
    held = recording(words(50, 68), words(55, 90))
    opened = lambda rows: rows[MARK].update(late_sound_shown_at=at(4000))
    assert await each_pass(owner, monkeypatch, held, opened) == [[55], [50, 55], [50, 55]]


@pytest.mark.asyncio
async def test_a_line_during_one_that_goes_on_is_shown_from_the_start(owner, monkeypatch):
    still_goes_on(monkeypatch)
    delete(owner, 0, 60, deleted_at=at(62))
    fields = {'finished_at': at(95), 'started_at': at(0), 'v3_pending_since': at(0), 'created_at': at(0)}
    held = recording(words(50, 95), words(54, 60), status='in_progress', **fields)
    seen = []
    for more in (None, (100, 120), (125, 140)):
        if more:
            held['transcript_segments'].append({'id': f's{more[0]}', 'is_user': True, **words(*more)})
            held['finished_at'] = at(more[1])
        seen.append(begins(await cards_after(owner, monkeypatch, held, passes=1)))
        held = owner.rows[OTHER]
    assert seen == [[50, 54], [50, 54, 100], [50, 54, 100, 125]]
