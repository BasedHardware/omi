"""Every function that builds a conversation row, in Go or Python, against the readers of that row.

Go and Python store the same documents, so a unit test of one side cannot see a field the other side needs.
This test finds the writers in the source, so a new one is checked without being registered here. It then runs
Python's real Home readers on rows made only of the fields the Go source writes. Go's Home readers are held to
Python's by ``homeproject`` and ``rowvisible`` in ``backend-go/internal/adapters/conversationviews/readmodel``.
"""

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

import pytest

from database import conversations as conversations_db
from utils.conversations import historical_projection, home_step

BACKEND = Path(__file__).parents[2]
GO = BACKEND.parent / 'backend-go/internal'
BATCH = GO / 'adapters/batchconv'

# What a row must carry the first time it is stored, and a reader that loses the row or misreads it without the field.
REQUIRED = {
    'id': ('database/conversations.py', "conversation['id']"),
    'created_at': ('database/conversations.py', "order_by('created_at'"),
    'started_at': ('utils/conversations/recorded_time.py', "'started_at'"),
    'finished_at': ('utils/conversations/home_step.py', "'finished_at'"),
    'status': ('database/conversations.py', "FieldFilter('status'"),
    'discarded': ('database/conversations.py', "FieldFilter('discarded', '==', False)"),
    'source': ('utils/conversations/v3/triggers.py', "row.get('source')"),
    'structured': ('utils/conversations/home_step.py', "row.get('structured')"),
    'transcript_segments': ('utils/conversations/home_step.py', "row.get('transcript_segments')"),
    'data_protection_level': ('database/conversations.py', "get('data_protection_level')"),
}
# A stored row, as opposed to a patch or a search hit.
ROW = {'created_at', 'started_at', 'status'}
BODY = {'structured', 'transcript_segments'}
# These build a wire answer for audio that has no row yet, and store nothing.
SERVED = ('conversationviews', 'pending_audio.py')


def go_functions(path):
    for body in re.split(r'(?m)^(?=func )', path.read_text())[1:]:
        yield re.match(r'func (?:\([^)]*\) )?(\w+)', body)[1], body


def go_fields(body):
    """The keys a Go function gives a value: map literals, assignments and setDefault. A stored nil is no value."""
    keys = set(re.findall(r'"([a-z][a-z0-9_]*)":(?! *nil\b)', body))
    keys |= set(re.findall(r'setDefault\(\w+, "([a-z][a-z0-9_]*)"', body))
    for line in body.splitlines():
        target, assigned, _ = line.partition(' = ')
        if assigned:
            keys |= set(re.findall(r'\w+\["([a-z][a-z0-9_]*)"\]', target))
    return keys


def writers():
    found = {}
    for path in sorted(GO.rglob('*.go')):
        if path.name.endswith('_test.go') or any(part in str(path) for part in SERVED):
            continue
        if '"started_at"' not in path.read_text():
            continue
        for name, body in go_functions(path):
            found[f'{path.relative_to(GO)}:{name}'] = go_fields(body)
    for folder in ('database', 'routers', 'services', 'utils'):
        for path in sorted((BACKEND / folder).rglob('*.py')):
            source = path.read_text()
            if path.name in SERVED or not all(f"'{key}':" in source for key in ROW):  # parsing every file is slow
                continue
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Dict):
                    keys = {key.value for key in node.keys if isinstance(key, ast.Constant)}
                    found[f'{path.relative_to(BACKEND)}:{node.lineno}'] = keys
    return {name: keys for name, keys in found.items() if ROW <= keys and BODY & keys}


def missing(found):
    return {name: sorted(REQUIRED.keys() - keys) for name, keys in found.items() if REQUIRED.keys() - keys}


def test_every_writer_stores_what_the_readers_need():
    found = writers()
    assert any('createSessionPlaceholder' in name for name in found), 'the scan no longer finds Go Batch'
    assert any('emptyCapture' in name for name in found), 'the scan no longer finds Go Listen'
    assert any(name.startswith('utils/conversations/v3/planner.py') for name in found), 'nor the v3 cards'
    assert not missing(found)


@pytest.mark.parametrize('field', sorted(REQUIRED))
def test_the_named_reader_still_reads_the_field(field):
    path, read = REQUIRED[field]
    assert read in (BACKEND / path).read_text()


def test_a_new_writer_that_omits_a_field_is_found():
    body = 'func newRow() {\n\trow := m{"created_at": at, "started_at": at, "structured": s}\n\trow["status"] = "completed"\n}'
    keys = go_fields(body)
    assert ROW <= keys and 'discarded' in missing({'new': keys})['new']


def _written(*names):
    """The fields these functions of the Go batch lane write, read from their source."""
    sources = {}
    for path in (*BATCH.glob('*.go'), GO / 'batch/rules/assign_session.go'):
        if not path.name.endswith('_test.go'):
            sources.update(go_functions(path))
    return set().union(*(go_fields(sources[name]) for name in names))


PLACEHOLDER = ('createSessionPlaceholder', 'stampStorageMetadata')
FIRST_TEXT = (*PLACEHOLDER, 'sessionFields', 'completeFirstText')
OLD_UPLOAD = (*PLACEHOLDER, 'sessionFields', 'SettleHistoricalSession', 'stampHistorical')


def _row(names, captured, **values):
    """A stored row with a value only for the fields the Go functions write."""
    minimum = {'title': 'Recording · 3:04 PM', 'overview': '', 'title_provenance': 'server_minimum'}
    values = {
        **dict.fromkeys(('created_at', 'started_at', 'finished_at', 'sync_recorded_end_at'), captured),
        **{'id': 'bss_a', 'sync_batch_session_id': 'bss_a', 'source': 'friend', 'data_protection_level': 'standard'},
        **{'discarded': False, 'deleted': False, 'recording': False, 'transcript_segments': []},
        'structured': minimum,
        **values,
    }
    written = _written(*names) | {'sync_batch_session_id'}  # written through the sessionBinding constant
    return {key: value for key, value in values.items() if key in written}


@pytest.mark.parametrize('age', [timedelta(minutes=5), timedelta(days=2), timedelta(days=9)])
def test_a_go_upload_is_a_wait_on_home_while_it_is_transcribed(age):
    now = datetime.now(timezone.utc)
    row = _row(PLACEHOLDER, now - age, status='processing', has_content=False, arrival_at=now)
    assert conversations_db.is_visible_conversation(row, presentation=True, show_held=True)
    assert home_step.classify(row, show_held=True) in (home_step.TRANSCRIBING, home_step.WRITING_NOTES)


@pytest.mark.parametrize('age', [timedelta(minutes=5), timedelta(days=2)])
def test_a_go_upload_stays_on_home_while_its_notes_are_written(age):
    now = datetime.now(timezone.utc)
    row = _row(
        FIRST_TEXT,
        now - age,
        status='completed',
        has_content=True,
        arrival_at=now,
        summary_first_pending_at=now.timestamp(),
        summary_due_at=now.timestamp() + 72 * 3600,
        summary_title_provenance='server_minimum',
        summary_output_present=False,
        transcript_segments=[{'text': 'We agreed to ship the report on Friday.', 'start': 0, 'end': 9}],
    )
    assert conversations_db.is_visible_conversation(row, presentation=True, show_held=True)
    assert home_step.classify(row, show_held=True) == home_step.WRITING_NOTES


def test_a_go_upload_past_the_age_gate_is_ready_and_offers_its_summary():
    now = datetime.now(timezone.utc)
    row = _row(
        OLD_UPLOAD,
        now - timedelta(days=9),
        status='completed',
        has_content=True,
        arrival_at=now,
        processing_tier='historical',
        summary_blocked_reason='historical_on_open',
        structured={'title': 'We agreed to ship.', 'overview': '', 'title_provenance': 'historical_minimum'},
        transcript_segments=[{'text': 'We agreed to ship.', 'start': 0, 'end': 9}],
    )
    assert conversations_db.is_visible_conversation(row, presentation=True, show_held=True)
    assert home_step.classify(row, show_held=True) == home_step.READY
    assert historical_projection.summary_on_open(row)
