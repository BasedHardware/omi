"""Verify early title and stage emission for SectionEvents and v3 summary streams."""

import base64
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from models.structured import Structured
from tests.unit.test_conversations_v3_transactions import strict  # noqa: F401
from utils.conversations import process_conversation as processing
from utils.conversations.v3 import models, summary

AT = datetime(2026, 12, 23, tzinfo=timezone.utc)
ROW = dict(id='c', created_at=AT, started_at=AT, finished_at=AT, structured={'title': 'Original'})
SECTION = {'heading': 'Plan', 'body_markdown': 'One\nTwo'}
DATA = 'data: ## Plan__CRLF____CRLF__One__CRLF__Two'


def test_section_events_emit_only_complete_top_level_title_before_sections():
    titles, sections = [], []
    events = models.SectionEvents(sections.append, emit_title=titles.append)
    events.on_llm_new_token(r'{"other":{"title":"Nested"}, "title": "  A \"quote\"')
    assert titles == []
    events.on_llm_new_token(' ' + '\\')
    assert titles == []
    events.on_llm_new_token('\\' + '  "')
    assert titles == ['A "quote" ' + '\\']
    assert sections == []
    events.on_llm_new_token(', "sections": [' + json.dumps(SECTION) + ']}')
    assert titles == ['A "quote" ' + '\\']
    assert sections == ['## Plan\n\nOne\nTwo']


@pytest.mark.asyncio
@pytest.mark.parametrize('guard', ['title_locked', 'v3_unlocked', None])
async def test_summary_progress(strict, monkeypatch, guard):
    monkeypatch.setattr(models, 'require_current_generated_compute', lambda *a, **kw: None)
    model = SimpleNamespace(callbacks=None, model_copy=lambda update: SimpleNamespace(**update))
    monkeypatch.setattr(models, 'get_or_create_omi_gateway_llm', lambda *a, **kw: model)

    def write_notes():
        handler = models.notes_client().callbacks[-1]
        handler.on_llm_new_token('{"title":"Plans"')
        handler.on_llm_new_token(', "sections": [' + json.dumps(SECTION) + ']}')
        return Structured(title='Plans', overview='Summary', sections=[SECTION])

    row = dict(ROW)
    if guard:
        row[guard] = True
    strict.rows[('users', 'u', 'conversations', 'c')] = row
    monkeypatch.setattr(summary.store, 'get_firestore_client', lambda: strict)
    monkeypatch.setattr(
        summary.media_disclosure, 'read_card', lambda uid, cid, row, **kw: summary.media_disclosure.CardRead(row)
    )
    monkeypatch.setattr(summary.store, 'decode_row', lambda uid, snapshot: snapshot.to_dict())
    monkeypatch.setattr(summary.writers, 'store_summary', lambda *a, **kw: False)
    monkeypatch.setattr(summary.leases, 'release', lambda *a: None)
    monkeypatch.setattr(processing, '_get_structured', lambda *a, **kw: (write_notes(), False))

    frames = [f.rstrip('\n') async for f in summary.stream('u', row, token='t') if not f.startswith(':')]
    title = [] if guard else ['title: Plans']
    assert frames[:-1] == ['stage: reading', 'stage: writing', *title, DATA, 'stage: finalizing']
    done = json.loads(base64.b64decode(frames[-1].removeprefix('done: ')))
    assert set(done) == {'structured', 'summary_covers_through'}
    assert done['structured']['title'] == ('Original' if guard else 'Plans')
