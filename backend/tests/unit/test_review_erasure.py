"""Which Review rows belong to a deleted conversation. The erasure itself is tested on the emulator."""

import pytest

from database.review_erasure import _is_about, _names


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
