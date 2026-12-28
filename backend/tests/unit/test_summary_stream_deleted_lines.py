"""A summary made while a person has the page open reads no line of a deleted conversation.

Such a line can stay stored in the conversation next to it: in text kept in parts, or until the next pass. The page
leaves it out. These two streams read the stored text themselves, so they have to leave it out too.
"""

import asyncio
import base64
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import logging
import zlib

import pytest

from database import conversations_v3_leases as leases
from database import conversations_v3_unread_lines as unread_lines
from database import transcript_pointer
from database.conversation_disclosure import UNMARKED
from routers import conversations as routes
from tests.unit.test_conversations_v3_transactions import strict  # noqa: F401
from utils.conversations import media_disclosure
from utils.conversations.v3 import policy, recap_telemetry, summary

pytestmark = pytest.mark.asyncio

AT = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
SECRET, OWN = 'zebra', 'discussion of the garden ' * 100
KEPT, LIVE = ('users', 'u', 'conversations', 'kept'), ('users', 'u', 'conversations', 'live')
WRITTEN = {'title': 'Garden', 'overview': 'What to plant', 'sections': [{'heading': 'Next', 'body_markdown': 'Buy it'}]}


def at(seconds):
    return AT + timedelta(seconds=seconds)


def lines():
    return [
        {'id': 'mac-0', 'text': OWN, 'is_user': True, 'start': 0.0, 'end': 40.0},
        {'id': 'mac-45', 'text': f'and the {SECRET} too', 'is_user': True, 'start': 45.0, 'end': 50.0},
    ]


def named_line():
    line = {'id': 'mac-45', 'start': at(45), 'end': at(50), 'text': f'and the {SECRET} too'}
    return unread_lines.beside('gone', [line])


STATES = {
    'a named line': lambda rows: rows[KEPT].update({UNMARKED: named_line()}),
    'a named time': lambda rows: rows[KEPT].update(
        {UNMARKED: [{'conversation_id': 'gone', 'start': at(44), 'end': at(51)}]}
    ),
    'a deleted time': lambda rows: rows[LIVE].update(
        deleted_spans=[{'conversation_id': 'gone', 'start': at(44), 'end': at(51)}]
    ),
}
FORMS = {
    'as lines': lambda row: None,
    'compressed': lambda row: row.update(
        transcript_segments=zlib.compress(json.dumps(row['transcript_segments']).encode()),
        transcript_segments_compressed=True,
    ),
    'kept elsewhere': lambda row: row.update(transcript_segments={'object': 'reference'}),
}
# The first reaches the conversation and no line of it. With the others its page shows nothing.
AROUND = {
    'a time between the lines': lambda rows: rows[LIVE].update(
        deleted_spans=[{'conversation_id': 'gone', 'start': at(41), 'end': at(44)}]
    ),
    'the whole time': lambda rows: rows[LIVE].update(
        deleted_spans=[{'conversation_id': 'gone', 'start': at(0), 'end': at(60)}]
    ),
    'a recording that cannot be one': lambda rows: rows[KEPT].update(v3_recording_ids=['kept']),
}
state = pytest.mark.parametrize('state', STATES)
live = pytest.mark.parametrize('live', [False, True], ids=['on open', 'live catch-up'])


class Page:
    """A conversation another device recorded, beside one that is deleted, and the person who opens it."""

    def __init__(self, client, monkeypatch):
        self.client, self.rows, self.read, self.meanwhile = client, client.rows, [], lambda rows: None
        monkeypatch.setenv('CONVERSATIONS_V3_LIVE_RECAP_COHORT', 'uid:u')
        monkeypatch.setattr(summary.store, 'get_firestore_client', lambda: client)
        monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: client)
        monkeypatch.setattr(summary, 'write', self.model)
        monkeypatch.setattr(transcript_pointer, 'resolve_pointer', lambda uid, pointer: lines())
        monkeypatch.setattr(routes, 'require_generated_compute', lambda *a: None)
        monkeypatch.setattr(routes, '_get_valid_conversation_by_id', self.stored)
        claims = [{'conversation_id': 'kept', 'start': at(0), 'end': at(60)}]
        self.rows[LIVE] = {
            'id': 'live',
            'recording': True,
            'started_at': at(0),
            'finished_at': at(60),
            'claims': claims,
        }
        self.rows[KEPT] = {
            'id': 'kept',
            'v3_derived': True,
            'status': 'completed',
            'kind': 'conversation',
            'visibility': 'private',
            'v3_recording_ids': ['live'],
            'started_at': at(0),
            'finished_at': at(60),
            'v3_notes_written': True,
            'structured': {'title': f'The {SECRET}', 'overview': f'All about the {SECRET}'},
            'transcript_segments': lines(),
        }

    def stored(self, uid, cid, **_kwargs):
        snapshot = summary.store.user_conversations(self.client, uid).document(cid).get()
        return summary.store.decode_row(uid, snapshot)

    def model(self, uid, row, emit, emit_title=None):
        self.read.append(' '.join(line['text'] for line in row['transcript_segments']))
        self.meanwhile(self.rows)
        return deepcopy(WRITTEN)

    async def open(self, live):
        if live:
            self.rows[KEPT]['status'] = 'in_progress'
        route = routes.conversation_live_catchup_stream if live else routes.conversation_summary_stream
        response = await route('kept', 'u')
        return [frame async for frame in response.body_iterator]

    def free(self):
        return bool(leases.acquire('u', 'summary-kept', firestore_client=self.client))


@pytest.fixture
def page(strict, monkeypatch):  # noqa: F811
    return Page(strict, monkeypatch)


def told(frames):
    assert frames[-1].startswith('done: '), frames[-1]
    return json.loads(base64.b64decode(frames[-1].removeprefix('done: ')))


@live
@state
@pytest.mark.parametrize('form', FORMS)
async def test_the_model_never_reads_a_line_of_the_deleted_conversation(page, live, state, form):
    STATES[state](page.rows)
    FORMS[form](page.rows[KEPT])
    page.rows[KEPT]['status'] = 'in_progress' if live else 'completed'
    before = deepcopy(page.rows)
    frames = await page.open(live)
    assert not page.read, 'the model was asked'
    if UNMARKED in before[KEPT] and not live:  # known before any reading, and answered like the page
        assert told(frames) == {'structured': {'title': '', 'overview': ''}, 'summary_covers_through': None}
    else:
        assert frames[-1].startswith('error: ') and SECRET not in ''.join(frames)
    assert page.rows[KEPT] == before[KEPT], 'nothing is stored, and the notes stay owed'
    assert page.free()


@live
@pytest.mark.parametrize('form', FORMS)
async def test_without_such_a_line_the_summary_is_written(page, live, form):
    FORMS[form](page.rows[KEPT])
    frames = await page.open(live)
    assert len(page.read) == 1 and told(frames)['structured']['title'] == 'Garden'
    assert page.free()


@live
@state
async def test_a_deletion_while_the_model_reads_stores_nothing(page, live, state):
    """Only the recording changes when the conversation itself is cleaned later."""

    def deleted(rows):
        STATES[state](rows)
        if UNMARKED in rows[KEPT]:  # a write of the row has a new version, and says which notes came too late
            rows[KEPT].update({'_test_revision': 2, policy.NOTES_VOID_BEFORE: 1})

    page.meanwhile = deleted
    frames = await page.open(live)
    assert len(page.read) == 1 and frames[-1].startswith('error: ') and 'done: ' not in ''.join(frames)
    row = page.rows[KEPT]
    assert row['structured']['title'] == f'The {SECRET}' and not row.get('summary_covers_through')
    assert policy.LIVE_SUMMARY_FIELD not in row and page.free()


@live
@pytest.mark.parametrize('broken', ['not a list', {'ids': ['mac-45']}, [{'conversation_id': 'gone'}]])
async def test_marks_that_cannot_be_read_do_not_stop_the_summary(page, live, broken):
    """They hide nothing, so the living conversation gets its summary."""
    page.rows[KEPT][UNMARKED] = broken
    assert told(await page.open(live))['structured']['title'] == 'Garden' and len(page.read) == 1


@live
@pytest.mark.parametrize('covers', [None, at(60)], ids=['no summary yet', 'finished notes'])
async def test_a_recording_that_cannot_be_read_stops_the_summary(page, live, covers, monkeypatch):
    def fails(*_args, **_kwargs):
        raise TimeoutError

    monkeypatch.setattr(media_disclosure, '_load', fails)
    page.rows[KEPT]['summary_covers_through'] = covers
    frames = await page.open(live)
    assert not page.read and frames[-1].startswith('error: ') and SECRET not in ''.join(frames)


@state
async def test_finished_notes_are_withheld_like_on_the_page(page, state):
    """Written before the deletion, so they can name what it took away."""
    STATES[state](page.rows)
    page.rows[KEPT]['summary_covers_through'] = at(60)
    done = told(await page.open(False))
    assert not page.read and SECRET not in json.dumps(done) and done['summary_covers_through'] == str(at(60))


@live
@pytest.mark.parametrize('covers', [None, at(60)], ids=['no summary yet', 'finished notes'])
@pytest.mark.parametrize('where', AROUND)
async def test_no_summary_is_made_or_shown_where_the_page_hides_it(page, live, covers, where, caplog):
    """The page hides every title of such a conversation, also one that its owner or an unlocked plan keeps."""
    caplog.set_level(logging.INFO, logger=recap_telemetry.logger.name)
    AROUND[where](page.rows)
    page.rows[KEPT].update(
        summary_covers_through=covers, title_locked=True, status='in_progress' if live else 'completed'
    )
    before = deepcopy(page.rows)
    frames = await page.open(live)
    assert not page.read and page.rows[KEPT] == before[KEPT] and page.free()
    if live or (covers is None and where != 'a time between the lines'):  # Its lines can hold a deleted one.
        assert frames[-1].startswith('error: ') and 'done: ' not in ''.join(frames)
    else:
        done = told(frames)
        assert not any(done['structured'].values()) and done['summary_covers_through'] == (covers and str(covers))
    outcomes = [json.loads(line.partition(' ')[2])['outcome'] for line in caplog.messages if 'live_recap_beta' in line]
    assert outcomes == (['request_received', 'admission_refused'] if live else [])


@pytest.mark.parametrize('end', [asyncio.CancelledError, RuntimeError])
async def test_another_reader_can_start_when_the_first_look_was_stopped(page, monkeypatch, end):
    def stopped(*_args, **_kwargs):
        raise end

    row = page.stored('u', 'kept')
    token = await summary.prepare('u', row)
    assert not page.free()
    monkeypatch.setattr(summary, 'as_shown', stopped)
    with pytest.raises(end):
        [frame async for frame in summary._frames('u', row, token=token)]
    assert page.free()


@pytest.mark.parametrize('why', ['only what is stored', 'no notes are paid for', 'finished meanwhile'])
async def test_a_stored_title_is_withheld_whatever_ends_the_stream_early(page, monkeypatch, why):
    STATES['a deleted time'](page.rows)
    if why == 'no notes are paid for':
        monkeypatch.setattr(summary, 'paid_notes_refused', lambda *_: True)
    frames = summary.stream('u', page.stored('u', 'kept'), allow_generation=why != 'only what is stored')
    if why == 'finished meanwhile':
        page.rows[KEPT]['summary_covers_through'] = at(60)
    shown = told([frame async for frame in frames])['structured']
    assert not page.read and shown == {'title': '', 'overview': ''}


async def test_a_finished_live_recap_is_withheld_too(page):
    assert told(await page.open(True))['structured']['title'] == 'Garden'
    assert told(await page.open(True)) and len(page.read) == 1, 'the second time it comes from the store'
    STATES['a deleted time'](page.rows)
    frames = await page.open(True)
    assert len(page.read) == 1 and frames[-1].startswith('error: ') and 'done: ' not in ''.join(frames)


async def test_a_deletion_between_the_two_reads_withholds_a_recap_stored_meanwhile(page, monkeypatch):
    """Another reader of the page can store one after this request found none."""
    await page.open(True)
    recap = page.rows[KEPT].pop(policy.LIVE_SUMMARY_FIELD)
    response = await routes.conversation_live_catchup_stream('kept', 'u')
    page.rows[KEPT][policy.LIVE_SUMMARY_FIELD] = recap
    real, reads = media_disclosure._load, []

    def load(*args, **kwargs):
        reads.append(1)
        if len(reads) == 2:
            STATES['a deleted time'](page.rows)
        return real(*args, **kwargs)

    monkeypatch.setattr(media_disclosure, '_load', load)
    frames = [frame async for frame in response.body_iterator]
    assert len(reads) == 2 and len(page.read) == 1
    assert frames[-1].startswith('error: ') and 'done: ' not in ''.join(frames) and page.free()
