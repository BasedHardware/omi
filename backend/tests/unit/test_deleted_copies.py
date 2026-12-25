"""An export leaves out the second copy of words the owner deleted, by the rules the builder hides copies with."""

from datetime import datetime, timedelta, timezone

from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import deleted_parts
from database.conversation_disclosure import Disclosure
from database.transcript_pointer import TranscriptShredded
from utils.conversations.deleted_copies import DeletedCopies

AT = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
WORDS = 'please move the green chairs into the big hall before noon'
OTHER_WORDS = 'the bus to the lake leaves at a quarter past seven today'


def _segment(name, start, text=WORDS, **fields):
    return {'id': name, 'start': start, 'end': start + 5, 'text': text, **fields}


def _span(start, end):
    return {'start': AT + timedelta(seconds=start), 'end': AT + timedelta(seconds=end), 'conversation_id': 'gone'}


def _recording(rid, segments, **fields):
    row = {'id': rid, 'recording': True, 'client_device_id': 'phone', 'started_at': AT}
    return {**row, 'transcript_segments': segments, **fields}


@pytest.fixture
def rows(monkeypatch):
    """The stored rows. An exception in the place of a row or its lines is what reading them raises."""
    stored = {}

    def raw(uid, cid, **_):
        row = stored.get(cid)
        if isinstance(row, Exception):
            raise row
        return row

    def decode(uid, segments, compressed):
        if isinstance(segments, Exception):
            raise segments
        return segments

    monkeypatch.setattr(deleted_parts.conversations, 'get_conversation_raw_snapshot', raw)
    monkeypatch.setattr(deleted_parts.conversations, 'decode_transcript_segments_verified', decode)
    return stored


def _export(monkeypatch, recording, marked):
    monkeypatch.setattr(deleted_parts, 'recordings', lambda uid, **_: marked)
    result = DeletedCopies('synthetic-owner', None).leave_out(recording, Disclosure(recording))
    lines = [(line['id'], line['text']) for line in (result.row or {}).get('transcript_segments', [])]
    return result, lines


def _marked(rid='deleted', device='phone', span=(0, 5)):
    return {'id': rid, 'client_device_id': device, 'deleted_spans': [_span(*span)]}


@pytest.mark.parametrize('device', ['phone', 'another phone'])
def test_a_second_copy_of_deleted_words_is_left_out(rows, monkeypatch, device):
    rows['deleted'] = _recording('deleted', [_segment('a', 0)])
    copy = _recording('copy', [_segment('b', 2), _segment('c', 60, OTHER_WORDS)])
    result, lines = _export(monkeypatch, copy, [_marked(device=device)])
    assert lines == [('c', OTHER_WORDS)] and not result.incomplete


def test_other_words_at_the_same_time_stay(rows, monkeypatch):
    rows['deleted'] = _recording('deleted', [_segment('a', 0)])
    other = _recording('other', [_segment('b', 0, OTHER_WORDS)])
    assert _export(monkeypatch, other, [_marked()])[0].row is other


def test_the_same_words_at_another_time_stay(rows, monkeypatch):
    rows['deleted'] = _recording('deleted', [_segment('a', 0)])
    later = _recording('later', [_segment('b', 600)])
    assert _export(monkeypatch, later, [_marked()])[0].row is later


def test_words_beside_the_deleted_part_are_no_reason_to_hide_a_copy(rows, monkeypatch):
    rows['deleted'] = _recording('deleted', [_segment('a', 0, OTHER_WORDS), _segment('b', 10)])
    copy = _recording('copy', [_segment('c', 10)])
    assert _export(monkeypatch, copy, [_marked()])[0].row is copy


def test_nothing_deleted_nothing_read(rows, monkeypatch):
    rows['copy'] = AssertionError('must not be read')
    copy = _recording('copy', [_segment('b', 0)])
    assert _export(monkeypatch, copy, [])[0].row is copy


def test_a_living_conversation_keeps_the_words_it_shows(rows, monkeypatch):
    rows['deleted'] = _recording('deleted', [_segment('a', 0)])
    rows['living'] = {'id': 'living', 'started_at': AT, 'transcript_segments': [_segment('b', 0)]}
    copy = _recording('copy', [_segment('b', 0)], claims=[{'conversation_id': 'living'}])
    assert _export(monkeypatch, copy, [_marked()])[0].row is copy


def test_a_deleted_conversation_keeps_nothing(rows, monkeypatch):
    rows['deleted'] = _recording('deleted', [_segment('a', 0)])
    rows['dead'] = {'id': 'dead', 'started_at': AT, 'deleted': True, 'transcript_segments': [_segment('b', 0)]}
    copy = _recording('copy', [_segment('b', 0)], claims=[{'conversation_id': 'dead'}])
    assert _export(monkeypatch, copy, [_marked()])[0] == Disclosure(None, False)


def test_a_conversation_that_cannot_be_read_leaves_the_words_out_and_says_so(rows, monkeypatch):
    rows['deleted'] = _recording('deleted', [_segment('a', 0)])
    rows['living'] = ServiceUnavailable('synthetic')
    copy = _recording('copy', [_segment('b', 0)], claims=[{'conversation_id': 'living'}])
    assert _export(monkeypatch, copy, [_marked()])[0] == Disclosure(None, True)


def test_a_neighbour_that_cannot_be_read_hides_its_time_and_says_so(rows, monkeypatch):
    rows['deleted'] = ServiceUnavailable('synthetic')
    copy = _recording('copy', [_segment('b', 0, OTHER_WORDS), _segment('c', 60, OTHER_WORDS)])
    result, lines = _export(monkeypatch, copy, [_marked()])
    assert lines == [('c', OTHER_WORDS)] and result.incomplete


def test_deleted_parts_that_cannot_be_listed_leave_every_line_out(rows, monkeypatch):
    def broken(uid, **_):
        raise ServiceUnavailable('synthetic')

    recording = _recording('copy', [_segment('b', 0)])
    monkeypatch.setattr(deleted_parts, 'recordings', broken)
    copies = DeletedCopies('synthetic-owner', None)
    assert copies.leave_out(recording, Disclosure(recording)) == Disclosure(None, True)


@pytest.mark.parametrize('erased', [[], TranscriptShredded('synthetic')])
def test_once_the_deleted_words_are_erased_the_phone_and_the_time_decide(rows, monkeypatch, erased):
    rows['deleted'] = _recording('deleted', erased)
    for device, expected in (('phone', [('c', OTHER_WORDS)]), ('another phone', [('b', WORDS), ('c', OTHER_WORDS)])):
        copy = _recording('copy', [_segment('b', 0), _segment('c', 60, OTHER_WORDS)])
        result, lines = _export(monkeypatch, copy, [_marked(device=device)])
        assert lines == expected and not result.incomplete


def test_a_device_sync_copy_keeps_only_what_the_deleted_part_did_not_hold(rows, monkeypatch):
    rows['deleted'] = _recording('deleted', [_segment('a', 0)])
    extra = 'and bring seven blankets for the children too'
    copy = _recording('copy', [{**_segment('b', 0, f'{WORDS} {extra}', speaker_id_scope='sync:x'), 'end': 9}])
    result, lines = _export(monkeypatch, copy, [_marked(span=(0, 9))])
    assert len(lines) == 1 and 'chairs' not in lines[0][1] and 'blankets for the children too' in lines[0][1]
    assert not result.incomplete
