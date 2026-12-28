"""No model is given words that were deleted, and no result puts them back, whichever path has a conversation processed."""

import ast
import re
from datetime import timedelta
from functools import cache
from pathlib import Path
from types import SimpleNamespace

from google.api_core.exceptions import ServiceUnavailable
import pytest

from database.conversation_disclosure import CLEAN_OF, CLEANED_AT, UNMARKED
from database.conversations_v3_fence import ProcessingPersistenceFenced
from models.conversation import Conversation
from models.structured import Structured
from tests.unit.test_card_deletion_marks import _mark, _stored
from tests.unit.test_integration_deleted_pieces import _at, _claim
from tests.unit.test_recording_reader_visibility import UID, store  # noqa: F401
from utils.conversations import media_disclosure, process_conversation as processing
from utils.conversations.processing_trigger import ProcessingTrigger

BACKEND = Path(__file__).parents[2]
# These have a conversation processed that is not stored yet, so nothing can have been deleted from it.
NEW = {'routers/developer.py': 3, 'routers/integration.py': 1}


@cache
def _sources():
    folders = (BACKEND / name for name in ('routers', 'utils', 'services', 'jobs', 'database'))
    return {
        path.relative_to(BACKEND).as_posix(): path.read_bytes()
        for folder in folders
        for path in sorted(folder.rglob('*.py'))
    }


def _parsed(text, names):
    """The functions and classes of a file that say one of the names. To parse everything takes seconds."""
    if not any(name.encode() in text for name in names):
        return []
    word = re.compile(rb'(?<![.\w])(?:%s)\b' % '|'.join(names).encode())  # not the module of the same name
    try:
        return [ast.parse(piece) for piece in re.split(rb'\n(?=async def |def |class |@)', text) if word.search(piece)]
    except SyntaxError:  # cut inside a string
        return [ast.parse(text)]


def _calls(*names):
    """Where one of these is called, or handed to another thread: run_blocking(executor, process_conversation, ...)."""
    for path, text in _sources().items():
        for node in (node for piece in _parsed(text, names) for node in ast.walk(piece)):
            if isinstance(node, ast.Call):
                named = [getattr(part, 'id', None) for part in (node.func, *node.args)]
                yield from ((path, name, node) for name in names if name in named)


def test_every_path_asks_before_the_model_and_before_the_save():
    unasked, asked = {}, {}
    for path, _, call in _calls('process_conversation'):
        given = {keyword.arg for keyword in call.keywords} & {'stored_row', 'before_persist'}
        found = asked if given else unasked
        found.setdefault(path, []).append(given)
    assert {path: len(calls) for path, calls in unasked.items()} == NEW
    assert {path for path, calls in asked.items() if any('stored_row' in given for given in calls)} == {
        'routers/conversations.py',
        'utils/conversations/capture_group_notes_refresh.py',
        'utils/conversations/finalizer.py',
        'utils/conversations/smart_merge.py',
        'utils/enrichment/callback.py',
        'utils/processing_backlog_worker.py',
        'utils/sync/legacy_segment_core.py',
    }
    # These check the text themselves before they start.
    assert {path for path, calls in asked.items() if any('stored_row' not in given for given in calls)} == {
        'routers/conversations.py',
        'utils/conversations/historical_summary.py',
        'utils/conversations/merge_conversations.py',
        'utils/conversations/v3/service.py',
    }


# What else gives the text of a stored conversation to a model, and the file that asks first whether it is whole.
STEPS = {
    'extract_memories': {'utils/conversations/finalizer.py', 'utils/conversations/v3/memory.py'},
    'replay_finalization_tasks': {'utils/conversations/finalizer.py'},
    'apply_settled_enrichment': {'utils/conversations/lazy_enrichment.py'},
    'get_structured': {'utils/conversations/late_meeting_notes.py'},
    'ask_jev': {'utils/conversations/smart_merge.py'},
    'generate_title': {'utils/sync/minimal_redrive.py'},
    '_get_structured': {'utils/conversations/v3/summary.py'},
}
# This one asks with the same check before the model and before the save (test_summary_stream_deleted_lines.py).
ASKS_TWICE = {'utils/conversations/v3/summary.py'}
# These run inside process_conversation, or read what the assistant was already shown, or no conversation.
INSIDE = {
    'utils/conversations/process_conversation.py',
    'utils/conversations/historical_minimum.py',
    'utils/conversations/relevance_jev.py',
    'utils/agent_capabilities/verifiers.py',
    'utils/llm/screen_task_gate.py',
}


def test_every_other_step_that_gives_a_conversation_to_a_model_asks_first():
    found = {}
    for path, step, _ in _calls(*STEPS):
        if path not in INSIDE:
            asks = (b'refuse_deleted_text(',) if path in ASKS_TWICE else (b'text_is_whole(', b'text_is_whole,')
            assert any(word in _sources()[path] for word in asks), (path, step)
            found.setdefault(step, set()).add(path)
    assert found == STEPS


@pytest.mark.parametrize('trigger', list(ProcessingTrigger))
def test_a_named_line_stops_the_real_processing_before_anything_else(store, trigger):  # noqa: F811
    row = _stored(store, _mark(ids=['c']))
    row['v3_recording_ids'] = None
    with pytest.raises(ProcessingPersistenceFenced, match=media_disclosure.PIECE_DELETED):
        processing.process_conversation(UID, 'en', _loaded('card'), trigger=trigger, stored_row=row)


def _loaded(cid):
    return Conversation(
        id=cid, created_at=_at(0), started_at=_at(0), finished_at=_at(60), structured=Structured(), source='omi'
    )


def _process(row, *, meanwhile=lambda: None, before_persist=None):
    """What a path does between the row it read and the save, with a model that only counts."""
    done = []

    def model(uid, language, conversation, *, before_persist):
        done.append('read')
        meanwhile()
        if before_persist is not None:
            before_persist(conversation)
        done.append('saved')

    guarded = processing._refuse_deleted_text(model)
    try:
        guarded(UID, 'en', SimpleNamespace(id='card'), stored_row=row, before_persist=before_persist)
    except ProcessingPersistenceFenced as error:
        done.append(str(error))
    return done


@pytest.mark.parametrize('derived', [True, False])
def test_text_with_a_deleted_line_is_given_to_no_model(store, derived):  # noqa: F811
    row = _stored(store, _mark(ids=['c']))
    row['v3_recording_ids'] = ['source'] if derived else None
    assert _process(row) == [media_disclosure.PIECE_DELETED]


def test_text_from_a_recording_that_lost_the_time_is_given_to_no_model(store):  # noqa: F811
    row = _stored(store, None)
    assert _process(row) == ['read', 'saved']
    store._rows['source']['deleted_spans'] = [_claim('gone', 2, 3)]
    assert _process(row) == [media_disclosure.PIECE_DELETED]


@pytest.mark.parametrize(
    'since',
    [
        {UNMARKED: _mark(ids=['c'])},
        {UNMARKED: _mark(start=_at(2), end=_at(3))},
        # Written without the line already. The model still read it.
        {CLEAN_OF: ['gone'], CLEANED_AT: _at(0) + timedelta(days=1), 'transcript_segments': []},
    ],
)
def test_what_was_deleted_while_the_model_read_is_not_saved(store, since):  # noqa: F811
    row = _stored(store, None)
    seen = []
    done = _process(dict(row), meanwhile=lambda: row.update(since), before_persist=seen.append)
    assert done == ['read', media_disclosure.PIECE_DELETED] and not seen


def test_a_row_cleaned_before_it_was_read_is_processed(store):  # noqa: F811
    row = _stored(store, None, **{CLEAN_OF: ['gone'], CLEANED_AT: _at(0) + timedelta(days=1)})
    seen = []
    assert _process(dict(row), before_persist=seen.append) == ['read', 'saved'] and len(seen) == 1


def test_an_unreadable_deletion_stops_the_model_and_the_save(store, monkeypatch):  # noqa: F811
    def unavailable(*_, **__):
        raise ServiceUnavailable('synthetic')

    row = _stored(store, None)
    done = _process(row, meanwhile=lambda: monkeypatch.setattr(media_disclosure, '_marked_now', unavailable))
    assert done == ['read', 'deletion_state_unreadable']
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', unavailable)
    assert _process(row) == ['deletion_state_unreadable']


def test_a_conversation_nothing_was_deleted_beside_costs_one_read(store, monkeypatch):  # noqa: F811
    """Without recordings and without a mark: nothing before the model, one masked read before the save."""
    row = _stored(store, None)
    row['v3_recording_ids'] = None
    reads, real = [], media_disclosure.get_firestore_client
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: reads.append(1) or real())
    assert _process(row, meanwhile=lambda: reads.append('model')) == ['read', 'saved']
    assert reads == ['model', 1]
