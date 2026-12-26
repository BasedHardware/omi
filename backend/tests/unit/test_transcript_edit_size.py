"""The size mark of a person's own transcript line edit: a class and a time, never text or a length."""

import pytest

from database import review_changes, review_store, review_transcript_changes
from tests.unit.test_agent_transcript_overlay import correction, setup
from tests.unit.test_dream_cleanup_edits import UID, store
from utils.agent_capabilities import tools

__all__ = ['store']
OVERLAY = ('users', UID, 'transcript_corrections', 'one')
CONVERSATION = ('users', UID, 'conversations', 'one')


def _edit(text):
    return review_transcript_changes.edit_user_segment(UID, 'one', 'segment-one', text)


@pytest.mark.parametrize(
    'before, after, size',
    [
        ('A synthetic line.', '', 'blank'),
        ('A synthetic line.', '.', 'short'),
        ('A synthetic line.', 'ok', 'short'),
        ('A synthetic line.', 'yes', 'small'),
        ('A synthetic line with Qorby in it.', 'A synthetic line with Qorbi in it.', 'small'),
        ('aaaa', 'aaaaaa', 'small'),
        ('', 'x' * 20, 'small'),
        ('', 'x' * 21, 'large'),
        ('Qorby hosts a long synthetic workshop here.', 'Someone else said something quite different.', 'large'),
    ],
)
def test_size_classes(before, after, size):
    assert review_transcript_changes.edit_size(before, after) == size


def test_each_edit_leaves_a_mark_without_text(store, monkeypatch):
    seen, _ = setup(store, monkeypatch)
    assert _edit('Qorby hosts nobody and nothing at this synthetic place today.') == 'ok'
    assert _edit(' ') == 'ok'
    marks = store.rows[OVERLAY]['edit_sizes']
    assert [mark['size'] for mark in marks] == ['large', 'blank']
    assert all(set(mark) == {'size', 'at'} for mark in marks)
    assert marks[0]['at'] < marks[1]['at']
    assert set(store.rows[OVERLAY]) == {'source', 'edit_sizes'}
    assert set(store.rows[CONVERSATION]['transcript_correction_overlay']) == {'source'}
    assert seen()['transcript_segments'][0]['text'] == ''


def test_automatic_corrections_and_undo_keep_the_marks_as_they_are(store, monkeypatch):
    seen, _ = setup(store, monkeypatch)
    tools.apply_edit(UID, correction(), {'conversations/one': seen()}, authority='dream')
    assert 'edit_sizes' not in store.rows[OVERLAY]
    assert _edit('') == 'ok'
    marks = store.rows[OVERLAY]['edit_sizes']
    change = next(
        data['change']['change_id']
        for data in (review_store.decode_doc(UID, row) for path, row in store.rows.items() if 'review_changes' in path)
        if data['edit_key'].startswith('user:transcript:')
    )
    review_changes.set_undone(UID, change, True)
    assert store.rows[OVERLAY]['edit_sizes'] == marks
    assert seen()['transcript_segments'][0]['text'].startswith('Qorbi')


def test_a_failing_mark_never_stops_the_edit(store, monkeypatch, caplog):
    seen, _ = setup(store, monkeypatch)

    def fail(*_args):
        raise RuntimeError('Private synthetic words')

    monkeypatch.setattr(review_transcript_changes, 'edit_size', fail)
    assert _edit('An owner line.') == 'ok'
    assert seen()['transcript_segments'][0]['text'] == 'An owner line.'
    assert 'edit_sizes' not in store.rows[OVERLAY]
    assert 'RuntimeError' in caplog.text and 'Private synthetic words' not in caplog.text


def test_unreadable_stored_marks_never_stop_the_edit(store, monkeypatch):
    seen, _ = setup(store, monkeypatch)
    assert _edit('An owner line.') == 'ok'
    store.rows[OVERLAY]['edit_sizes'] = 7
    assert _edit('Another owner line.') == 'ok'
    assert seen()['transcript_segments'][0]['text'] == 'Another owner line.'


def test_only_the_newest_marks_are_kept(monkeypatch):
    monkeypatch.setattr(review_transcript_changes, '_EDIT_SIZES_KEPT', 2)
    marks = [{'size': 'small', 'at': at} for at in (3, 1, 2)]
    assert review_transcript_changes.edit_sizes([{'edit_sizes': marks}, None]) == {
        'edit_sizes': [{'size': 'small', 'at': 2}, {'size': 'small', 'at': 3}]
    }
