"""A rebuilt card never plays the same second of a file twice, and an ordinary rebuild leaves its list alone."""

from copy import deepcopy
from datetime import timedelta
import random

import pytest

from tests.unit.test_go_session_audio import CID, START, _card, world as world
from utils.conversations.v3 import planner


def _piece(start, end, file='file', recording=CID):
    return {'recording_id': recording, 'audio_file_id': file, 'start': float(start), 'end': float(end)}


def _overlaps(pieces):
    last = {}
    for piece in sorted(pieces, key=lambda p: p['start']):
        key = piece['recording_id'], piece['audio_file_id']
        if piece['start'] < last.get(key, piece['start']):
            return True
        last[key] = max(last.get(key, 0.0), piece['end'])
    return False


@pytest.fixture
def finished(world):
    """A finished card whose claim covers 1 to 12 seconds of one file."""
    row = world.row
    row.update(recording=True, source='omi', finished_at=row['started_at'] + timedelta(seconds=20))
    row['audio_files'] = [{'id': 'file', 'chunk_timestamps': [START, START + 10], 'duration': 20.0}]
    card = _card(row)
    row['claims'] = [{'conversation_id': card['id'], **span} for span in card.pop('_v3_claims')[CID]]
    assert card['recording_pieces'] == [_piece(1, 12)]
    return row, {**card, 'status': 'completed'}


@pytest.mark.parametrize(
    'stored',
    [
        [(2, 10)],
        [(1, 6), (6, 12)],
        [(1, 12), (2, 10)],
        [(2, 10), (1, 2), (10, 12)],
    ],
)
def test_a_rebuild_plays_each_second_once_and_the_next_one_changes_nothing(finished, stored):
    row, card = finished
    card['recording_pieces'] = [_piece(a, b) for a, b in stored]
    first = _card(row, deepcopy(card))
    assert not _overlaps(first['recording_pieces'])
    assert sum(p['end'] - p['start'] for p in first['recording_pieces']) == 11.0
    if not _overlaps(card['recording_pieces']) and len(stored) > 1:
        assert first['recording_pieces'] == card['recording_pieces']
    second = _card(row, deepcopy({**first, 'status': 'completed'}))
    for field in ('recording_pieces', 'audio_files'):
        assert second[field] == first[field]


def test_a_file_without_overlap_keeps_its_pieces_and_order(finished):
    row, card = finished
    other = [_piece(5, 9, 'b', 'other'), _piece(0, 5, 'b', 'other')]
    card['recording_pieces'] = [*other, _piece(2, 10)]
    rebuilt = _card(row, deepcopy(card))['recording_pieces']
    assert rebuilt == [*other, _piece(2, 10), _piece(1, 2), _piece(10, 12)]


def test_lists_without_overlap_are_joined_as_before():
    rng = random.Random(7)
    for _ in range(300):
        cuts = {f: sorted(rng.sample(range(100), 12)) for f in 'ab'}
        pieces = [_piece(a, b, f) for f, c in cuts.items() for a, b in zip(c, c[1:])]
        rng.shuffle(pieces)
        built, previous = pieces[: rng.randrange(12)], pieces[rng.randrange(12) :]
        before = [*built, *(p for p in previous if p not in built)]
        assert planner._joined_pieces(previous, built) == before


def test_rounding_between_two_pieces_is_not_an_overlap():
    built, previous = [_piece(0, 5.000001)], [_piece(5, 9)]
    assert planner._joined_pieces(previous, built) == [*built, *previous]
