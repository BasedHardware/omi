"""Which Review rows belong to a deleted conversation. The erasure itself is tested on the emulator."""

from datetime import datetime, timedelta, timezone

import pytest

from database.review_change_sources import _asked_about
from database.review_erasure import _is_about, _names, _quotes, _without_quote
from models.review import ReviewItem, SpellingItem


@pytest.mark.parametrize(
    'value, named',
    [
        ('c1', True),
        ('conversations/c1', True),
        ('conversations/c1#s1', True),
        ({'records': {'conversations/c1': {}}}, True),
        ([{'refs': ({'id': 'c1'},)}], True),
        ('c10', False),
        ('memory_items/c1', False),
        ('We spoke of c1.', False),
        ({'records': {'conversations/c2#c1': {}}}, False),
        (None, False),
    ],
)
def test_a_row_names_a_conversation_by_its_id_or_its_ref(value, named):
    assert _names(value, {'c1'}) is named


@pytest.mark.parametrize('collection, about', [('conversations', True), ('people', False)])
def test_only_an_edit_of_the_conversation_itself_is_about_it(collection, about):
    assert _is_about({'edits': [{'collection': collection, 'document_id': 'c1'}]}, {'c1'}) is about


START = datetime(2026, 12, 1, 9, 0, 0, 123456, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    'kept',
    [
        START,
        START.astimezone(timezone(timedelta(hours=5))),
        START.replace(tzinfo=None),
        '2026-12-01T09:00:00.123456Z',
        '2026-12-01T09:00:00.123456',
        '2026-12-01T14:00:00.123456+05:00',
    ],
)
@pytest.mark.parametrize('started', [START, START.replace(tzinfo=None)])
@pytest.mark.parametrize('where', ['context', 'diff'])
def test_a_quote_is_found_by_its_time_however_that_was_stored(where, started, kept):
    quote = {'context': {'conversation_date': kept}} if where == 'context' else {'diff': {'source_started_at': kept}}
    assert _quotes({'change': quote}, {'c1': started})
    assert not _quotes({'change': quote}, {'c1': started + timedelta(microseconds=1)})
    assert not _quotes({'change': quote}, {'c1': None})


@pytest.mark.parametrize('row', [{}, {'change': None}, {'change': 'x'}, {'change': {'context': 'x', 'refs': ['x']}}])
def test_a_row_without_a_quote_has_none(row):
    assert not _quotes(row, {'c1': START, 'c2': None})
    assert not _is_about({**row, 'edits': [None], 'transcript_overlay': None}, {'c1'})


def test_only_a_quote_written_before_the_merge_is_found_by_its_time():
    row = {'created_at': START, 'change': {'context': {'conversation_date': START}}}
    assert _quotes(row, {'c1': START}, START) and not _quotes(row, {'c1': START}, START - timedelta(seconds=1))
    named = {**row, 'change': {**row['change'], 'refs': [{'type': 'conversation', 'id': 'c1', 'label': ''}]}}
    assert _quotes(named, {'c1': START}, START - timedelta(seconds=1))


@pytest.mark.parametrize('edit_kind, rest', [('memory', {'after': 'b'}), ('merge_conversations', {})])
def test_a_stored_excerpt_loses_what_it_took_from_the_conversation(edit_kind, rest):
    own = {'field': 'content', 'before': 'a', 'occurrences': 1}
    taken = {'source_title': 't', 'source_started_at': START, 'context_before': 'x', 'context_after': 'y'}
    change = {'edit_kind': edit_kind, 'diff': {**own, 'after': 'b', **taken}}
    left = _without_quote({'change': change}, {'c1'})
    assert left['change']['diff'] == {**own, **rest}
    assert change['diff']['source_title'] == 't'  # The row that was read stays as it is.
    assert not _quotes(left, {'c1': START})


def test_a_question_is_about_the_cards_it_names_itself():
    item = ReviewItem(
        item_id='spelling:s',
        kind='spelling',
        title='Which?',
        created_at=START,
        source_ref='conversations/quoted#s1',
        spelling=SpellingItem(term_id='1', options=['a', 'b'], allow_custom=True),
    )
    source = {
        'conversation_id': 'prompt',
        'spelling_edit': {'evidence': ['conversations/cited#s2'], 'refs': ({'type': 'conversation', 'id': 'typed'},)},
        'origin': {'source_type': 'conversation', 'source_id': 'origin'},
        'evidence_refs': [{'kind': 'conversation', 'id': 'one-of-several'}],
        'records': {
            'conversations/record': {'sync_merged_from': ['x'], 'audio_files': [{'conversation_id': 'merged'}]},
            'memory_items/m': {'evidence': [{'conversation_id': 'behind-memory'}]},
        },
        'fences': {'conversations/record': {'conversation_id': 'merged'}},
        'odd': [None, 1, {'conversation_id': None}, 'conversations/', {'conversation_id': 'a/b'}],
    }
    assert _asked_about(item, source) == {'quoted', 'prompt', 'cited', 'typed', 'origin', 'record'}
