"""``read_live_product`` finds nothing once a conversation has a deletion marker, and every caller is accounted for.

The routes, tools and lists that use it: tests/integration/test_live_conversation_reads_emulator.py.
"""

import ast
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database.conversation_markers import ConversationMarkersUnavailable
from utils.conversations.layer import read_live_product

BACKEND = Path(__file__).resolve().parents[2]


class Markers:
    """The marker collection of one owner."""

    def __init__(self, *ids, down=False):
        self.ids, self.down, self.asked = set(ids), down, []

    def collection(self, *_):
        return self

    def document(self, key):
        return NS(id=key, collection=self.collection)

    def get_all(self, refs, **_):
        self.asked.append([ref.id for ref in refs])
        if self.down:
            raise ServiceUnavailable('down')
        return [NS(id=ref.id, exists=ref.id in self.ids) for ref in refs]


@pytest.mark.parametrize(
    'stored,marker,asked',
    [
        ('c1', None, ['c1']),
        ('c1', 'c1', ['c1']),
        ('former', 'c1', ['c1', 'former']),
        ('former', 'former', ['c1', 'former']),
        (None, 'c1', ['c1']),
        ('a/b', None, ['c1']),
        (7, None, ['c1']),
    ],
)
def test_a_marker_counts_under_both_ids(stored, marker, asked):
    markers = Markers(*filter(None, [marker]))
    row = {'id': stored, 'title': 'Camping'}
    found = read_live_product(lambda uid, cid, **_: row, 'owner', 'c1', firestore_client=markers)
    assert found == (None if marker else row)
    assert markers.asked == [asked]


@pytest.mark.parametrize('row', [None, {'id': 'c1', 'recording': True}, {'id': 'c1', 'deleted': True}])
def test_a_row_that_is_no_conversation_costs_no_second_read(row):
    markers = Markers()
    assert not read_live_product(lambda uid, cid, **_: row, 'owner', 'c1', firestore_client=markers)
    assert markers.asked == []


def test_an_unanswered_check_is_an_error_and_not_an_answer():
    with pytest.raises(ConversationMarkersUnavailable):
        read_live_product(lambda uid, cid, **_: {'id': 'c1'}, 'owner', 'c1', firestore_client=Markers(down=True))


def test_a_projection_also_asks_for_the_stored_id():
    seen = {}

    def reader(uid, cid, *, field_paths, firestore_client):
        seen['fields'] = field_paths
        return {'id': 'former'}

    fields = ['structured.title']
    assert not read_live_product(reader, 'owner', 'c1', field_paths=fields, firestore_client=Markers('former'))
    assert {'id', 'deleted', 'recording', 'structured.title'} <= set(seen['fields']) and fields == ['structured.title']


# Who may still read the row alone

ROW_ONLY = {
    # Checks the markers itself, next to the read.
    'routers/action_items.py': 1,
    'routers/developer.py': 3,
    'routers/speaker_tag_prompts.py': 1,
    'utils/developer_item_reads.py': 1,
    'utils/entity_pages.py': 1,
    'utils/recording_speakers.py': 2,
    'utils/speaker_tag_prompts/embedding_cache.py': 1,
    # Answers no text of the conversation: whether a link, a source or a target is usable.
    'routers/chat_first.py': 3,
    'routers/mobile_feedback.py': 3,
    'utils/retrieval/tool_services/action_items.py': 1,
    'utils/retrieval/tools/action_item_tools.py': 1,
    'utils/task_intelligence/task_source_validation.py': 1,
    # Background work on a row that its own writes fence.
    'routers/pending_work.py': 1,
    'utils/conversations/lazy_enrichment.py': 1,
    'utils/conversations/merge_conversations.py': 2,
    'utils/conversations/screen_frame_evidence.py': 1,
    'utils/conversations/summary_auto_retry.py': 1,
    'utils/speaker_auto_enroll.py': 1,
}


def _row_only_reads(path):
    tree = ast.parse(path.read_text())
    names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == 'utils.conversations.layer'
        for alias in node.names
        if alias.name == 'read_product'
    }
    return sum(isinstance(node, ast.Name) and node.id in names for node in ast.walk(tree))


def test_a_new_reader_asks_whether_the_conversation_was_deleted():
    """Use ``read_live_product``. A reader that needs the row alone says here why."""
    found = {
        str(path.relative_to(BACKEND)): count
        for folder in ('database', 'jobs', 'routers', 'services', 'utils')
        for path in (BACKEND / folder).rglob('*.py')
        if path.name != 'layer.py' and (count := _row_only_reads(path))
    }
    assert found == ROW_ONLY
