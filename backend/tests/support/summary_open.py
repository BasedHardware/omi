"""A detail page that asks for its summary, with a model and a save made for the test."""

import asyncio
import base64
import json
from types import SimpleNamespace

import pytest

from routers import conversations as routes
from tests.unit.test_recording_reader_visibility import UID
from utils.conversations.v3 import policy, service, summary

NOTES = {'title': 'new title', 'overview': 'new overview', 'sections': [{'heading': 'H', 'body_markdown': 'new notes'}]}
DELETED = ('withdrawn words', 'full title', 'full overview')


@pytest.fixture
def opened(store, card, monkeypatch):
    """``open()`` streams the summary of the card. ``during`` runs while the model writes."""
    card.update(v3_derived=True, kind='conversation', v3_manual_intent=True)
    seen = SimpleNamespace(read=[], saved=[], failed=[], released=[], during=lambda: None, saving=lambda: None)
    seen.emit = seen.emit_title = None

    async def blocking(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def kept(uid, name, token, worker):
        await worker

    def write(uid, row, emit, emit_title=None):
        seen.read.append([line['text'] for line in row['transcript_segments']])
        seen.emit, seen.emit_title = emit, emit_title
        seen.during()
        return json.loads(json.dumps(NOTES))

    def save(uid, cid, token, revision, structured, covers, *, verify, **kwargs):
        seen.saving()
        verify(store, 'transaction')
        seen.saved.append(structured)
        return False

    for module in (summary, service):
        monkeypatch.setattr(module, 'run_blocking', blocking)
    # The stream asks once a second whether the model is done.
    quick = {**vars(asyncio), 'wait_for': lambda work, timeout: asyncio.wait_for(work, 0.01)}
    monkeypatch.setattr(summary, 'asyncio', SimpleNamespace(**quick))
    monkeypatch.setattr(service, 'renew_until_done', kept)
    monkeypatch.setattr(summary, 'write', write)
    monkeypatch.setattr(summary, 'summary_eligible', lambda row: True)
    monkeypatch.setattr(summary.store, 'get_firestore_client', lambda: store)
    monkeypatch.setattr(summary.writers, 'store_summary', save)
    monkeypatch.setattr(summary.writers, 'fail_processing', lambda *args, **kwargs: seen.failed.append(args))
    monkeypatch.setattr(summary.leases, 'release', lambda *args: seen.released.append(args))

    async def open_(live=False):
        row = routes._get_valid_conversation_by_id(UID, 'visible')
        return [frame async for frame in summary.stream(UID, row, token='token', live=live)]

    seen.open = open_
    return seen


def done(frames):
    assert frames[-1].startswith('done: ')
    return json.loads(base64.b64decode(frames[-1][6:].strip()))


def nothing_deleted_in(frames):
    text = ''.join(frames) + json.dumps([done([frame]) for frame in frames if frame.startswith('done: ')])
    assert not any(words in text for words in DELETED)


@pytest.fixture
def recaps(monkeypatch):
    """A recording that goes on. ``saved`` are its recaps, one for each read; the last one stays."""
    seen = SimpleNamespace(allowed=True, saved=[None], reads=0)

    def read(uid, row, exact):
        seen.reads += 1
        return seen.saved.pop(0) if len(seen.saved) > 1 else seen.saved[0]

    monkeypatch.setattr(summary, 'live_recap_enabled', lambda uid: seen.allowed)
    monkeypatch.setattr(policy, 'live_summary_target', lambda row: True)
    monkeypatch.setattr(summary.writers, 'read_live_summary', read)
    return seen
