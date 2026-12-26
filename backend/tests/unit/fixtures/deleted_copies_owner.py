"""An owner who deleted one of two recordings of the same minutes, and the builder over the strict Firestore."""

import json
import operator
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from itertools import islice
from types import SimpleNamespace

import pytest

from database import conversations_v3 as store, conversations_v3_leases as leases
from database.conversations import decode_transcript_segments_verified
from tests.unit.fixtures.card_cut import cut_card
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreCollection,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
)
from utils.conversations import media_disclosure
from utils.conversations.v3 import service

START = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
DEVICE = 'ios_0a1b2c3d'
OTHER = ('users', 'u', 'conversations', 'other')
FIRST = ('users', 'u', 'conversations', 'first')
MARK = ('users', 'u', 'deleted_conversations', 'gone')


def at(seconds):
    return START + timedelta(seconds=seconds)


def still_goes_on(monkeypatch):
    """It all began five minutes ago, so a conversation of it can still be open."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    monkeypatch.setitem(globals(), 'START', now - timedelta(seconds=300))


def words(begin, end):
    return {'text': f'Synthetic planning speech number {begin} for the test', 'start': begin, 'end': end}


def recording(*segments, **fields):
    """A recording of the same device as the deleted conversation, which was built from another one."""
    return {
        'recording': True,
        'status': 'completed',
        'v3_pending': True,
        'v3_pending_since': at(0),
        'created_at': at(0),
        'started_at': at(0),
        'finished_at': at(400),
        'client_device_id': DEVICE,
        'source': 'omi',
        'data_protection_level': 'standard',
        'audio_files': [
            {'id': 'sound', 'duration': 400.0, 'started_at': at(0), 'chunk_timestamps': [START.timestamp()]}
        ],
        'transcript_segments': [{'id': f's{n}', 'is_user': True, **line} for n, line in enumerate(segments)],
        **fields,
    }


def card(begin, end):
    """A conversation that exists."""
    span = {'created_at': at(begin), 'started_at': at(begin), 'finished_at': at(end)}
    return {'v3_derived': True, 'status': 'completed', 'client_device_id': DEVICE, **span}


class Query:
    """The queries of the loader over the strict fixture, which has equality only. The path of a group is its name."""

    OPS = {'==': operator.eq, '>=': operator.ge, '<=': operator.le, '>': operator.gt, '<': operator.lt}

    def __init__(self, database, path, filters=(), order=None, page=None):
        self.database, self.path, self.filters, self.order, self.page = database, path, filters, order, page

    def where(self, *, filter):
        return Query(self.database, self.path, (*self.filters, filter), self.order, self.page)

    def order_by(self, field, *, direction='ASCENDING'):
        newest, of_all_owners = direction == 'DESCENDING', isinstance(self.path, str)
        order = (field, newest) if newest or of_all_owners else None
        return Query(self.database, self.path, self.filters, order, self.page)

    def limit(self, page):
        return Query(self.database, self.path, self.filters, self.order, page)

    def select(self, *_args):
        return self

    start_after = select

    def stream(self, **_kwargs):
        return islice(self.found(), self.page if self.order else None)

    def found(self):
        rows = sorted(self.database.rows.items())
        if self.order:
            field, newest = self.order
            rows = sorted((r for r in rows if r[1].get(field)), key=lambda r: r[1][field], reverse=newest)
        for path, row in rows:
            if (path[-2] if isinstance(self.path, str) else path[:-1]) == self.path and all(
                row.get(f.field_path) is not None and self.OPS[f.op_string](row[f.field_path], f.value)
                for f in self.filters
            ):
                snapshot = StrictFirestoreSnapshot(row)
                snapshot.reference = StrictFirestoreDocument(self.database, path)
                if isinstance(self.path, str):
                    snapshot.reference = SimpleNamespace(path='/'.join(path))
                yield snapshot


class Masked:
    """The strict fixture with a masked batch read."""

    def __init__(self, database):
        self.collection = database.collection

    def get_all(self, references, *, field_paths, **_limits):
        for reference in references:
            snapshot = reference.get()
            fields = {key: value for key, value in (snapshot.to_dict() or {}).items() if key in field_paths}
            masked = StrictFirestoreSnapshot(fields if snapshot.exists else None)
            masked.reference = reference
            yield masked


@pytest.fixture
def owner(monkeypatch):
    """An owner who deleted the conversation of the first minute."""
    client = StrictFirestore()
    monkeypatch.setattr(leases, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(store, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(store.firestore, 'transactional', lambda body: body)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'id', property(lambda s: s.reference.id), raising=False)
    monkeypatch.setattr(
        StrictFirestoreSnapshot,
        'update_time',
        property(lambda s: (s.to_dict() or {}).get('_test_revision', 1)),
        raising=False,
    )
    monkeypatch.setattr(
        StrictFirestoreCollection, 'where', lambda self, *, filter: Query(self._database, self._path, (filter,))
    )
    read = StrictFirestoreDocument.get

    def get(self, *args, **kwargs):
        snapshot = read(self, *args, **kwargs)
        snapshot.reference = self
        return snapshot

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)

    def update(self, fields):
        """As in Firestore, a write that changes nothing gives the document no new version."""
        row = self._database.rows[self.path]
        if any(key not in row or row[key] != value for key, value in fields.items()):
            row.update(fields, _test_revision=row.get('_test_revision', 1) + 1)

    monkeypatch.setattr(StrictFirestoreDocument, 'update', update, raising=False)
    delete(client, 0, 60)
    return client


def delete(client, begin, end, **mark):
    """The mark of a deleted conversation, and the erased recording it was built from."""
    span = {'created_at': at(begin), 'started_at': at(begin), 'finished_at': at(end)}
    client.rows[MARK] = {
        **{'client_session_id': None, 'client_device_id': DEVICE, 'deleted_at': at(3600), **span},
        **mark,
    }
    cut = {'conversation_id': 'gone', 'start': at(begin), 'end': at(end)}
    client.rows[FIRST] = recording(v3_pending=False, deleted=True, v3_audio_erased=True, deleted_spans=[cut])


def delete_card(client, row):
    """The person deletes this conversation."""
    path = next(p for p, value in client.rows.items() if value is row)
    mark = {key: row.get(key) for key in ('created_at', 'started_at', 'finished_at', 'client_device_id')}
    client.rows[(*path[:2], 'deleted_conversations', path[3])] = {
        **{'client_session_id': None, 'deleted_at': at(3600)},
        **mark,
    }
    cut_card('u', row, firestore_client=client, cid=path[3])
    del client.rows[path]


def builder(monkeypatch):
    """The builder's passes without models and queues: one conversation of all lines."""

    async def direct(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def no_processing(uid):
        return None

    one = {'first_line': 1, 'kind': 'conversation', 'title': 'Planning', 'line': 'x', 'people': [], 'sections': []}
    monkeypatch.setattr(service, 'run_blocking', direct)
    monkeypatch.setattr(service, 'drain_processing', no_processing)
    monkeypatch.setattr(service, 'has_pending', lambda uid: False)
    monkeypatch.setattr(service, 'enqueue', lambda *a, **k: None)
    monkeypatch.setattr(
        service.models, 'outline', lambda *a, **k: json.dumps({'conversations': [{**one, 'emoji': '🌳'}]})
    )


async def cards_after(client, monkeypatch, held, passes=2, erased=False):
    """The conversations after the builder's passes, by begin and end in seconds. A later pass changes nothing."""
    client.rows[OTHER] = deepcopy(held)
    builder(monkeypatch)
    seen = []
    for _ in range(passes):
        client.rows[OTHER]['v3_pending'] = True
        await service.reconcile('u')
        kept = client.rows[OTHER]
        assert not kept['v3_pending'] and bool(kept.get('v3_audio_purge_pending')) is erased
        assert kept['transcript_segments'] == held['transcript_segments']
        assert kept.get('deleted_spans') == held.get('deleted_spans')
        seen.append(
            {
                (
                    int((row['started_at'] - START).total_seconds()),
                    int((row['finished_at'] - START).total_seconds()),
                ): row
                for path, row in sorted(client.rows.items())
                if path[-2] == 'conversations' and row.get('v3_derived') and not row.get('deleted')
            }
        )
    assert all(list(cards) == list(seen[0]) for cards in seen)
    return seen[-1]


def lines_of(cards):
    """What the conversations show: when each line was said, and its text."""
    return sorted(
        ((row['started_at'] - START).total_seconds() + line['start'], line['text'])
        for row in cards.values()
        for line in decode_transcript_segments_verified('u', row['transcript_segments'], True)
    )


def opens_whole(client, row, **who):
    """With its title and notes, or only with the lines that a reader may see."""
    lines = decode_transcript_segments_verified('u', row['transcript_segments'], True)
    whole = {**row, 'transcript_segments': lines}
    view = media_disclosure.project_card(
        'u', row['id'], whole, firestore_client=Masked(client), **(who or {'owner': True})
    )
    assert view is whole or view['structured'] == {'title': '', 'overview': ''}
    return view is whole


def an_app_gets(client, monkeypatch, row):
    """What an installed app gets of a conversation: as it is stored, less, or nothing."""
    lines = decode_transcript_segments_verified('u', row['transcript_segments'], True)
    whole = {**row, 'transcript_segments': lines}
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: Masked(client))
    found = media_disclosure.visible_cards('u', [whole])
    return 'whole' if found and found[0] is whole else 'less' if found else 'nothing'


def stored(client):
    """What the passes wrote on the recording, for a next one."""
    return {key: value for key, value in client.rows[OTHER].items() if key == 'claims' or key.startswith('v3_hid')}
