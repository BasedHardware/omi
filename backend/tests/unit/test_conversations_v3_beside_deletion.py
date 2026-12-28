"""A person deletes one conversation: what the living ones beside it keep, lose and write again.

The real ``record_deletion``, then real builder passes. The outline and the notes are played by models that repeat a
deleted word whenever they can read it, so a word that is still readable anywhere shows up in a title or summary.
"""

from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import logging
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

from google.api_core.exceptions import FailedPrecondition, InvalidArgument
from google.cloud import firestore
import pytest

from database import conversation_batch_purge_jobs as jobs
from database import batch_pipeline_purge, conversation_tombstones, conversations as conversations_db
from database import conversations_v3 as store, from_segments_chunks, legal_holds, rpc_deadline
from database import conversations_v3_leases as leases
from database.conversations_v3_fence import ProcessingPersistenceFenced
from database.conversations_v3_unread_lines import RESERVE
from database import conversations_v3_beside_deletion as beside
from database import conversations_v3_processing as writers, conversations_v3_source_fence as source_fence
from database.conversation_disclosure import (
    CLEAN_OF,
    CLEANED_AT,
    UNCHECKED,
    UNMARKED,
    UNREAD,
    UNREAD_LINES,
    WAITING_NOTES,
)
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
    StrictFirestoreTransaction,
)
from tests.unit.test_conversation_batch_purge_resumable import owner  # noqa: F401
from tests.unit.test_conversation_delete_gate_wait import UID, armed, gate_client, tombstone_db  # noqa: F401
from tests.unit.test_conversations_v3_review import builder  # noqa: F401
from models.pre_pairing_quarantine import QUARANTINE_FIELD, QUARANTINE_HOLD_FIELD, QUARANTINE_REASON
from models.structured import Structured
from utils.conversations import media_disclosure, process_conversation
from utils.conversations.typesense_index import build_conversation_index_document
from utils.conversations.v3 import Conflict, policy, service, summary, triggers
from utils.conversations.v3 import beside as beside_pass

pytestmark = pytest.mark.asyncio

T0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=3)
SECRET = 'zebra'
GONE = f'the {SECRET} is what this first synthetic conversation was about for quite a while before it ended'
OWN = (
    'someone explains a completely different unrelated subject over several minutes and then sums up the open points '
    'again before everybody leaves for lunch'
)
MORE = (
    'the same people go on about garden furniture and paint colours until everybody has agreed on one of them at last'
)


def at(second):
    return T0 + timedelta(seconds=second)


def recording(rid, *words, device='pendant'):
    """``words``: (start, end, text)."""
    return {
        'id': rid,
        'recording': True,
        'status': 'completed',
        'source': 'omi',
        'client_device_id': device,
        'clock': 'device',
        'started_at': T0,
        'finished_at': at(max(b for _, b, _ in words)),
        'v3_pending': True,
        'claims': [],
        'transcript_segments': [
            {'id': f'{rid}-{a}', 'text': t, 'is_user': True, 'start': a, 'end': b} for a, b, t in words
        ],
    }


def conversation(cid, start, end, words, *, title=None, claims=None, **extra):
    """A finished conversation with notes. ``words``: (recording, start, end, text)."""
    spans = {}
    for rid, a, b, _ in words:
        first, last = spans.get(rid, (a, b))
        spans[rid] = min(first, a), max(last, b)
    return {
        'id': cid,
        'v3_derived': True,
        'status': 'completed',
        'visibility': 'private',
        'tile_state': 'done',
        'source': 'omi',
        'kind': 'conversation',
        'outline_kind': 'conversation',
        'home_hidden': False,
        'home_hidden_reason': 'conversation',
        'created_at': at(start),
        'started_at': at(start),
        'finished_at': at(end),
        'title_locked': True,
        'v3_notes_written': True,
        'v3_created_delivered_at': at(end),
        'sync_content_revision': 4,
        'summary_covers_through': at(end),
        'structured': {
            'title': title or f'About {cid}',
            'overview': f'Summary of {cid}',
            'sections': [],
            'emoji': '💬',
        },
        'transcript_segments': [
            {'id': f'{rid}-{a}', 'text': t, 'is_user': True, 'start': float(a - start), 'end': float(b - start)}
            for rid, a, b, t in words
        ],
        'v3_recording_ids': list(spans),
        'recording_pieces': [],
        'audio_files': [],
        'claims_': claims or {rid: [span] for rid, span in spans.items()},
        **extra,
    }


class Inline:
    """An executor that has finished when ``submit`` returns."""

    def submit(self, fn, *args, **kwargs):
        done = Future()
        try:
            done.set_result(fn(*args, **kwargs))
        except Exception as error:
            done.set_exception(error)
        return done


class Reads:
    """The batched reads of ``media_disclosure``."""

    def __init__(self, rows, gone, steps=()):
        self.rows, self.gone, self.steps = rows, gone, steps
        self.id, self.path = steps[-1] if steps else None, '/'.join(steps)

    def collection(self, name):
        return Reads(self.rows, self.gone, (*self.steps, name))

    document = collection

    def get_all(self, refs, **_kwargs):
        def row(ref):
            return self.rows.get(ref.id) if ref.steps[-2] == 'conversations' else ref.id in self.gone or None

        found = [(ref, row(ref)) for ref in refs]
        return [SimpleNamespace(reference=r, exists=d is not None, to_dict=lambda d=d: d) for r, d in found]


def reads_of(client):
    """``Reads`` of what ``client`` holds now."""
    rows = {
        key[-1]: {k: v for k, v in row.items() if v is not firestore.DELETE_FIELD}
        for key, row in client.rows.items()
        if key[-2] == 'conversations'
    }
    return Reads(rows, {key[-1] for key in client.rows if key[-2] == 'deleted_conversations'})


def path(collection, cid):
    return 'users', 'u', collection, cid


def apply_field_deletes(client):
    """The strict fixture stores the ``DELETE_FIELD`` it is given."""
    for row in client.rows.values():
        for key in [key for key, value in row.items() if value is firestore.DELETE_FIELD]:
            del row[key]


def overlapping(uid, left, right, *, limit, firestore_client):
    """What the one query of ``store.overlapping`` finds; the emulator test runs the query itself."""
    rows = [
        {**row, 'id': key[-1]}
        for key, row in firestore_client.rows.items()
        if key[:-1] == path('conversations', '')[:-1]
        and row.get('v3_derived')
        and row['finished_at'] >= left
        and row['started_at'] <= right
    ]
    return rows if len(rows) <= limit else None


class World:
    """The stored rows of one person, changed only by the real release of claims and the real builder pass."""

    def __init__(self, committed, monkeypatch):
        self.committed, self.monkeypatch = committed, monkeypatch
        self.recordings, self.cards, self.gone, self.wakes, self.indexed = {}, {}, set(), [], []

    def store(self, recordings, cards):
        self.recordings = {row['id']: row for row in recordings}
        for card in deepcopy(cards):
            for rid, spans in card.pop('claims_').items():
                self.recordings[rid]['claims'] += [
                    {'conversation_id': card['id'], 'start': at(a), 'end': at(b)} for a, b in spans
                ]
            self.cards[card['id']] = card

    def firestore(self):
        client = StrictFirestore(require_begun=True)
        for row in (*self.recordings.values(), *self.cards.values()):
            client.rows[path('conversations', row['id'])] = deepcopy(row)
        for cid in self.gone:
            client.rows[path('deleted_conversations', cid)] = {'conversation_id': cid}
        return client

    def reload(self, client):
        def decoded(cid):
            raw = {k: v for k, v in client.rows[path('conversations', cid)].items() if v is not firestore.DELETE_FIELD}
            snapshot = SimpleNamespace(exists=True, id=cid, update_time=None, to_dict=lambda: raw)
            return {k: v for k, v in store.decode_row('u', snapshot).items() if not k.startswith('_v3_')}

        self.recordings = {rid: client.rows[path('conversations', rid)] for rid in self.recordings}
        self.cards = {
            cid: decoded(cid) if path('conversations', cid) in client.rows else self.cards[cid] for cid in self.cards
        }

    def delete(self, cid, *, row=None, client=None, erase=True):
        """The person deletes a conversation: the deletion commits, and the row is gone.

        Without ``erase`` the request stops after the commit, as when it fails or another pass comes in between.
        ``row``: the deletion runs again on this row, because it was not erased.
        """
        client = client or self.firestore()
        if row:
            client.rows[path('conversations', cid)] = deepcopy(row)
        self.commit_deletion(cid, client)
        if erase:
            self.erase(cid, client)
        self.reload(client)
        return self.cards.pop(cid, None)

    def commit_deletion(self, cid, client, *, kept_by_merge=False, voices=False):
        """The real ``record_deletion``, without the purges of other collections that follow its commit."""
        with self.monkeypatch.context() as patch:
            patch.setattr(conversation_tombstones, 'db', client)
            patch.setattr(from_segments_chunks, 'purge_chunks', lambda *a, **kw: None)
            patch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda *a, **kw: None)
            conversation_tombstones.record_deletion('u', cid, voice_samples_too=voices, kept_by_merge=kept_by_merge)
        self.gone.add(cid)

    def erase(self, cid, client):
        """The end of ``delete_conversation_and_frame_evidence``."""
        client.rows.pop(path('conversations', cid), None)
        apply_field_deletes(client)
        woke = beside.wake_neighbours('u', [cid], firestore_client=client)
        apply_field_deletes(client)
        return woke

    async def build(self):
        """One builder pass, then what ``store.commit`` writes: the rows, and their claims on the recordings."""
        rows = deepcopy(self.recordings), deepcopy(self.cards), []
        self.monkeypatch.setattr(store, 'load', lambda *a, **kw: rows)
        self.committed.clear()
        assert await service.reconcile('u') == 'committed'
        written = self.committed[-1][4]
        replaced = {row['id'] for row in written} | {cid for row in written for cid in row.get('_v3_absorbed', ())}
        for rid, source in self.recordings.items():
            claims = [c for c in source['claims'] if c['conversation_id'] not in replaced]
            for row in written:
                if rid in row.get('v3_recording_ids', ()) and not row.get('deleted'):
                    whole = [{'start': row['started_at'], 'end': row['finished_at']}]
                    claims += [{'conversation_id': row['id'], **s} for s in row['_v3_claims'].get(rid, whole)]
            source['claims'] = claims
        for cid in replaced:
            self.cards.pop(cid, None)
        self.cards.update({r['id']: {k: v for k, v in r.items() if k != '_v3_claims'} for r in deepcopy(written)})

    def notes(self):
        """The notes pass: it reads the stored transcript of every conversation that owes notes."""
        reads = Reads({**self.recordings, **self.cards}, self.gone)
        for cid, card in self.cards.items():
            if not card.get('v3_process_pending') or not policy.processing_due(card, datetime.now(timezone.utc)):
                continue
            if media_disclosure.read_card('u', cid, card, firestore_client=reads, owner=True).holds_deleted:
                card['v3_process_pending'] = False  # what ``service._process`` does with deleted text
                continue
            said = ' '.join(line['text'] for line in card['transcript_segments'])
            title = card['structured'].get('title') if card.get('title_locked') else f'Notes {said}'
            card.update(
                structured={'title': title, 'overview': f'Notes {said}', 'sections': [{'heading': 'S', 'body': said}]},
                v3_process_pending=False,
                v3_notes_written=True,
                title_locked=True,
                tile_state='done',
                status='completed',
                summary_covers_through=card['finished_at'],
            )

    def merge(self, source, target):
        """The person joins two conversations: the real transfer of claims, then notes about the joined words."""
        client = self.firestore()
        store.transfer_claims('u', [self.cards[source]], self.cards[target], firestore_client=client)
        self.recordings = {rid: client.rows[path('conversations', rid)] for rid in self.recordings}
        joined, other = self.cards[target], self.cards.pop(source)
        shift = (other['started_at'] - joined['started_at']).total_seconds()
        joined['transcript_segments'] += [
            {**s, 'start': s['start'] + shift, 'end': s['end'] + shift} for s in other['transcript_segments']
        ]
        joined['finished_at'] = max(joined['finished_at'], other['finished_at'])
        joined['v3_recording_ids'] = list(dict.fromkeys([*joined['v3_recording_ids'], *other['v3_recording_ids']]))
        joined.update(v3_process_pending=True, title_locked=False)
        self.notes()

    def view(self, cid, *, owner=True):
        reads = Reads({**self.recordings, **self.cards}, self.gone)
        return media_disclosure.project_card('u', cid, self.cards[cid], firestore_client=reads, owner=owner) or {}

    def shown(self, cid='kept'):
        structured = self.view(cid).get('structured') or {}
        return structured.get('title'), structured.get('overview')

    def leaks(self):
        """Where a deleted word can be read by now."""
        found = []
        for cid, card in self.cards.items():
            places = {
                'title': card['structured'].get('title'),
                'stored notes': card['structured'],
                'stored transcript': card['transcript_segments'],
                'owner view': self.view(cid),
                'shared view': self.view(cid, owner=False),
                'search': build_conversation_index_document('u', card),
                'everything stored': {k: v for k, v in card.items() if k != 'recording_pieces'},
            }
            found += [(cid, place) for place, value in places.items() if SECRET in json.dumps(value, default=str)]
        return found


def promised(write, broken):
    """A write of a deletion, with what others rely on in each of them. The step itself survives an error, so what is
    ``broken`` is told at the end of the test.

    The change journal finds an open comparison by its deadline. A save of notes compares the content revision, to see that
    lines are gone since it read them.
    """

    def checked(self, *args):
        (kind, cid), patch = (args[0] if len(args) > 1 else self).path[-2:], args[-1]
        unchecked = patch.get(UNCHECKED)
        if kind == 'deleted_conversations' and unchecked and unchecked is not firestore.DELETE_FIELD:
            if not isinstance(unchecked.get('until'), datetime):
                broken.append(f'{cid}: a comparison without a deadline')
        lines = patch.get('transcript_segments', firestore.DELETE_FIELD)
        if kind == 'conversations' and not patch.get('deleted') and lines is not firestore.DELETE_FIELD:
            if 'sync_content_revision' not in patch:
                broken.append(f'{cid}: lines taken out under the old revision')
        return write(self, *args)

    return checked


@pytest.fixture
def world(builder, monkeypatch):  # noqa: F811
    def outline(uid, prompt):
        said = SECRET if SECRET in str(prompt) else 'nothing deleted'
        return json.dumps(
            {'conversations': [{'first_line': 1, 'title': f'About {said}', 'line': said, 'kind': 'conversation'}]}
        )

    monkeypatch.setattr(service.models, 'outline', outline)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', None, raising=False)
    broken = []
    writes = (
        (StrictFirestoreTransaction, 'update'),
        (StrictFirestoreTransaction, 'create'),
        (StrictFirestoreDocument, 'update'),
    )
    for writer, name in writes:
        monkeypatch.setattr(writer, name, promised(getattr(writer, name), broken))
    for pool in ('beside_deletion_executor', 'postprocess_executor'):
        monkeypatch.setattr(beside, pool, Inline())
    made = World(builder[0], monkeypatch)
    monkeypatch.setattr(triggers, 'enqueue', lambda uid, *, source, **kw: made.wakes.append(source))
    monkeypatch.setattr(store, 'overlapping', overlapping)
    monkeypatch.setattr(
        beside.conversations, 'sync_conversation_search_index_public', lambda uid, cid: made.indexed.append(cid)
    )
    yield made
    assert not broken


# ---- where the deletion lies --------------------------------------------------------------------------------


def apart(world, *, before=True, title=None, **extra):
    """One recording, one conversation after the other."""
    gone, kept = ((0, 50), (60, 90)) if before else ((60, 90), (0, 50))
    world.store(
        [recording('live', (*gone, GONE), (*kept, OWN))],
        [
            conversation('gone', *gone, [('live', *gone, GONE)]),
            conversation('kept', *kept, [('live', *kept, OWN)], title=title, **extra),
        ],
    )


def beside_each_other(world, layout, *, shared=False, **extra):
    """Two devices heard both. ``shared``: a line of the living conversation runs into the deleted time."""
    begin, end = {'before': (0, 50), 'after': (60, 110), 'inside': (30, 50)}[layout]
    straddling = {'before': (48, 56), 'after': (56, 62), 'inside': (44, 56)}[layout]
    mac = [(2, 8, MORE)] if layout == 'inside' else [(47, 47.5, 'well')] if layout == 'before' else [(64, 64.5, 'well')]
    if shared:
        mac.append((*straddling, f'and the {SECRET} too'))
    mac.append((57, 59, MORE) if layout != 'inside' else (60, 90, MORE))
    mac.sort()
    own = [('mac', *line) for line in mac]
    if layout == 'inside':
        own.append(('live', 70, 95, OWN))
    elif layout == 'before':
        own.append(('live', 50, 95, OWN))
    else:
        own.append(('live', 10, 60, OWN))
    start, finish = min(a for _, a, _, _ in own), max(b for _, _, b, _ in own)
    said = [('live', begin, end, GONE)]
    lines = [recording('live', *sorted([(begin, end, GONE), own[-1][1:]])), recording('mac', *mac, device='mac')]
    world.store(
        lines,
        [
            conversation('gone', begin, end, said),
            conversation('kept', start, finish, own, title=extra.pop('title', None), **extra),
        ],
    )


LAYOUTS = pytest.mark.parametrize('layout', ['before', 'inside', 'after'])
SHARED = pytest.mark.parametrize('shared', [False, True], ids=['own words', 'shared words'])


@pytest.mark.parametrize('before', [True, False], ids=['before', 'after'])
async def test_a_neighbour_the_deletion_does_not_reach_keeps_everything(world, before):
    """One that ends just before the deletion is only marked as compared: the change journal waits for that."""
    apart(world, before=before)
    client = world.firestore()
    stored = deepcopy(client.rows[path('conversations', 'kept')])
    world.delete('gone', client=client)
    row = client.rows[path('conversations', 'kept')]
    marks = {key: row.pop(key) for key in (CLEAN_OF, CLEANED_AT) if key in row}
    assert row == stored and marks.get(CLEAN_OF) == (None if before else ['gone']) and len(marks) in (0, 2)
    assert world.shown() == ('About kept', 'Summary of kept') and not world.wakes and not world.indexed
    await world.build()
    assert world.shown() == ('About kept', 'Summary of kept') and not world.leaks()


@pytest.mark.parametrize('gap, marked', [(0, True), (119, True), (120, False)])
async def test_a_deletion_this_soon_after_the_end_is_marked_as_compared(world, gap, marked):
    begin = 50 + gap
    world.store(
        [recording('live', (0, 50, OWN), (begin, begin + 40, GONE))],
        [
            conversation('kept', 0, 50, [('live', 0, 50, OWN)]),
            conversation('gone', begin, begin + 40, [('live', begin, begin + 40, GONE)]),
        ],
    )
    world.delete('gone')
    card = world.cards['kept']
    assert (card.get(CLEAN_OF) == ['gone'] and CLEANED_AT in card) is marked
    assert (CLEANED_AT in card) is marked and world.shown() == ('About kept', 'Summary of kept')


async def test_a_card_looked_at_for_another_reason_gets_no_mark_for_a_deletion_that_far_away(world):
    """Its last line runs past its end. The change journal reads no line, and asks for the mark by the end alone."""
    world.store(
        [recording('live', (0, 75, OWN), (170, 210, GONE))],
        [
            conversation('kept', 0, 50, [('live', 0, 75, OWN)], summary_covers_through=None),
            conversation('gone', 170, 210, [('live', 170, 210, GONE)]),
        ],
    )
    outcomes, clean = [], beside._clean
    world.monkeypatch.setattr(beside, '_clean', lambda *a: outcomes.append(clean(*a)) or outcomes[-1])
    world.delete('gone')
    assert outcomes == ['kept'] and not {CLEAN_OF, CLEANED_AT} & world.cards['kept'].keys()


@pytest.mark.parametrize('before', [True, False], ids=['before', 'after'])
async def test_a_title_of_the_shared_outline_that_names_the_deleted_words_is_made_again(world, before):
    apart(world, before=before, title=f'Paint and the {SECRET}')
    world.delete('gone')
    assert world.shown() == ('', '') and not world.leaks()
    world.notes()
    title, overview = world.shown()
    assert OWN in title and OWN in overview and not world.leaks()


async def test_a_title_in_a_script_without_spaces_is_checked_too(world):
    apart(world, title='来週の旅行計画と予算')
    world.recordings['live']['transcript_segments'][0]['text'] = '来週は旅行に行きます'
    world.cards['gone']['transcript_segments'][0]['text'] = '来週は旅行に行きます'
    world.delete('gone')
    assert world.shown() == ('', '') and world.cards['kept']['v3_process_pending']


@LAYOUTS
@SHARED
async def test_a_neighbour_beside_the_deletion_gets_title_and_summary_back(world, layout, shared):
    beside_each_other(world, layout, shared=shared, title=f'The {SECRET}')
    assert world.shown()[0] == f'The {SECRET}', 'shown before the deletion'
    world.delete('gone')
    assert world.shown() == ('', '') and not world.leaks()
    assert world.wakes == ['beside_deletion'] and world.indexed == ['kept']
    card = world.cards['kept']
    assert card['v3_process_pending'] and card['tile_state'] == 'writing' and card['sync_content_revision'] == 5
    world.notes()
    title, overview = world.shown()
    assert OWN in title and MORE in overview and not world.leaks()
    kept = world.shown()
    for _ in range(2):
        await world.build()
        world.notes()
        assert world.shown() == kept and not world.leaks()


@LAYOUTS
@SHARED
async def test_a_builder_pass_before_the_notes_brings_no_deleted_word_back(world, layout, shared):
    beside_each_other(world, layout, shared=shared, title=f'The {SECRET}')
    world.delete('gone')
    for _ in range(2):
        await world.build()
        assert not world.leaks()
    world.notes()
    assert OWN in world.shown()[1] and not world.leaks()


@SHARED
async def test_late_words_join_without_a_deleted_word(world, shared):
    beside_each_other(world, 'before', shared=shared, title=f'The {SECRET}')
    world.delete('gone')
    live = world.recordings['live']
    live['transcript_segments'].append({'id': 'late', 'text': MORE, 'start': 100, 'end': 130})
    live['finished_at'] = at(130)
    await world.build()
    world.notes()
    assert not world.leaks() and all(world.shown())


async def test_an_open_neighbour_is_named_by_the_next_pass(world):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}', status='in_progress', tile_state='live')
    world.delete('gone')
    assert not world.leaks() and not world.cards['kept'].get('v3_process_pending') and not world.wakes
    await world.build()
    assert world.cards['kept']['structured']['title'] == 'About nothing deleted' and not world.leaks()


@pytest.mark.parametrize('extra', [{'kind': 'media'}, {'home_hidden': True, 'v3_notes_written': False}])
async def test_a_neighbour_that_gets_no_notes_is_named_by_its_own_first_words(world, extra):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}', **extra)
    world.delete('gone')
    title, overview = world.shown()
    assert title and not overview and not world.leaks()
    assert world.cards['kept']['tile_state'] == 'done' and not world.wakes


async def test_a_title_the_person_typed_stays(world):
    beside_each_other(world, 'before', title='Typed', user_title='Typed')
    world.delete('gone')
    assert world.shown() == ('Typed', '')
    world.notes()
    assert world.shown()[0] == 'Typed' and OWN in world.shown()[1]


async def test_a_running_notes_pass_and_other_copies_of_the_text_are_cut_off(world):
    copies = {'apps_results': [{'content': SECRET}], 'v3_live_summary': {'x': SECRET}, 'client_processing': SECRET}
    beside_each_other(world, 'before', title=f'The {SECRET}', v3_process_pending=True, **copies)
    world.delete('gone')
    card = world.cards['kept']
    assert card['sync_content_revision'] == 5 and not any(card.get(key) for key in copies) and not world.leaks()


async def test_words_of_the_deleted_conversation_inside_the_time_the_neighbour_owns(world):
    """Two people talk at once: the deleted line lies inside a line of the neighbour on the same recording."""
    own, said = (10, 50, OWN), [(12, 20, f'a {SECRET} in between'), (55, 70, GONE)]
    world.store(
        [recording('live', own, *said)],
        [
            conversation('kept', 10, 50, [('live', *own)]),
            conversation('gone', 12, 70, [('live', *line) for line in said]),
        ],
    )
    world.delete('gone')
    for _ in range(2):
        await world.build()
        world.notes()
        assert not world.leaks()
    assert all(world.shown())


@pytest.fixture
def stored_notes(world, monkeypatch):
    """The real ``service._process``, with its real begin, store and settle steps; only the model is played."""
    results, meanwhile, woken = [], [], []

    def model(uid, language, conversation, *, persistence_observer, before_persist, **_kwargs):
        while meanwhile:
            meanwhile.pop()()
        before_persist(conversation)
        said = ' '.join(segment.text for segment in conversation.transcript_segments)
        structured = Structured(title=f'Notes {said}'[:60], overview=f'Notes {said}')
        stored = conversations_db.persist_processing_result_with_lifecycle(
            uid,
            {
                'id': conversation.id,
                'status': 'completed',
                'data_protection_level': 'standard',
                'sync_content_revision': conversation.sync_content_revision,
                'structured': structured.model_dump(),
            },
        )
        results.append(bool(stored))
        persistence_observer(bool(stored))
        return SimpleNamespace(status='completed' if stored else 'failed', structured=structured)

    monkeypatch.setattr(process_conversation, 'process_conversation', model)
    for module, name in (
        (conversations_db, 'invalidate_people_stats_cache'),
        (conversations_db, '_sync_conversation_search_index'),
        (service.summary_wake, 'publish'),
    ):
        monkeypatch.setattr(module, name, lambda *_: None)
    monkeypatch.setattr(service, 'enqueue_memory', woken.append)

    def run(client, row, *, during=()):
        meanwhile.extend(during)
        monkeypatch.setattr(conversations_db, 'db', client)
        monkeypatch.setattr(store, 'get_firestore_client', lambda: client)
        monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: reads_of(client))
        until = datetime.now(timezone.utc) + timedelta(minutes=5)
        client.rows['users', 'u', leases.LEASE_COLLECTION, 'summary-kept'] = {'token': 'token', 'until': until}
        service._process('u', row, 'token')
        return results[-1]

    run.woken = woken  # the owners whose memories were asked for
    return run


async def test_the_real_notes_pass_stores_the_new_title_and_summary(world, stored_notes):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    client = world.firestore()
    world.delete('gone', client=client)
    assert stored_notes(client, deepcopy(world.cards['kept']))
    world.reload(client)
    title, overview = world.shown()
    assert title.startswith('Notes') and OWN in overview and not world.leaks()
    card = world.cards['kept']
    assert card['tile_state'] == 'done' and not card['v3_process_pending'] and not card.get('v3_created_pending')


@pytest.mark.parametrize('first', [True, False])
async def test_pending_notes_outside_the_cut_must_restart(world, stored_notes, first):
    apart(world, v3_process_pending=True, v3_notes_written=not first, title_locked=False)
    if first:
        world.cards['kept'].update(structured={'title': '', 'overview': ''}, summary_covers_through=None)
    old, client = deepcopy(world.cards['kept']), world.firestore()
    with pytest.raises(ProcessingPersistenceFenced):
        stored_notes(client, old, during=[lambda: world.delete('gone', client=client)])
    apply_field_deletes(client)
    world.reload(client)
    card = world.cards['kept']
    assert card['structured'] == old['structured'] and card['v3_process_pending'] and world.wakes
    assert stored_notes(client, deepcopy(card))
    apply_field_deletes(client)
    world.reload(client)
    assert OWN in world.shown()[1] and not world.cards['kept']['v3_process_pending']


async def test_notes_made_from_the_old_transcript_are_not_stored(world, stored_notes):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}', v3_process_pending=True)
    old, client = deepcopy(world.cards['kept']), world.firestore()
    with pytest.raises(ProcessingPersistenceFenced):
        stored_notes(client, old, during=[lambda: world.delete('gone', client=client)])
    world.reload(client)
    assert world.shown() == ('', '') and not world.leaks()


# ---- merges, more deletions, repeats ------------------------------------------------------------------------


def three(world, **extra):
    """``kept`` lies between two conversations that both reach into its time."""
    own = [('mac', 47, 47.5, 'well'), ('live', 50, 95, OWN), ('mac', 101, 103, MORE)]
    world.store(
        [
            recording('live', (0, 50, GONE), (50, 95, OWN), (98, 140, f'another {SECRET} story that is long enough')),
            recording('mac', (47, 47.5, 'well'), (101, 103, MORE), device='mac'),
        ],
        [
            conversation('gone', 0, 50, [('live', 0, 50, GONE)]),
            conversation('kept', 47, 103, own, title=f'The {SECRET}', **extra),
            conversation('last', 98, 140, [('live', 98, 140, f'another {SECRET} story that is long enough')]),
        ],
    )


async def test_a_deletion_a_minute_later_does_not_vouch_for_the_old_title(world):
    """It only marks the conversation as compared. The title is as old as before, and the next deletion lies inside."""
    near = (163, 200, 'boats and harbours and sails were what this one was about')
    own = [('live', 50, 95, OWN), ('mac', 101, 103, MORE)]
    world.store(
        [
            recording('live', (0, 50, GONE), (50, 95, OWN), near),
            recording('mac', (20, 21, 'well'), (101, 103, MORE), device='mac'),
        ],
        [
            conversation('gone', 0, 50, [('live', 0, 50, GONE)]),
            conversation(
                'kept', 40, 103, own, title='Striped animals', claims={'live': [(50, 95)], 'mac': [(40, 103)]}
            ),
            conversation('near', near[0], near[1], [('live', *near)]),
        ],
    )
    world.delete('near')
    assert world.cards['kept'][CLEAN_OF] == ['near'] and world.shown()[0] == 'Striped animals'
    world.delete('gone')
    assert world.shown() == ('', '') and world.cards['kept']['v3_process_pending']


@pytest.mark.parametrize('notes_between', [True, False])
async def test_two_deletions_one_after_the_other(world, notes_between):
    three(world)
    world.delete('gone')
    if notes_between:
        world.notes()
        assert OWN in world.shown()[1]
    world.delete('last')
    assert not world.leaks()
    world.notes()
    assert OWN in world.shown()[1] and not world.leaks()
    assert set(world.cards['kept'][CLEAN_OF]) == {'gone', 'last'}
    await world.build()
    assert OWN in world.shown()[1] and not world.leaks()


async def test_a_second_deletion_that_takes_no_line_keeps_the_new_title(world):
    three(world)
    world.cards['kept']['transcript_segments'].pop()
    world.delete('gone')
    world.notes()
    kept = world.shown()
    world.delete('last')
    assert world.shown() == kept and OWN in kept[0] and not world.cards['kept']['v3_process_pending']


@pytest.mark.parametrize('waits', [True, False], ids=['its own check waits', 'from before this step'])
async def test_a_deletion_does_not_vouch_for_an_earlier_one_that_was_never_compared(world, waits):
    three(world)
    echo = {'id': 'mac-54', 'text': f'the {SECRET}', 'is_user': True, 'start': 54, 'end': 56}
    world.recordings['mac']['transcript_segments'].insert(1, echo)
    world.cards['kept']['transcript_segments'].insert(1, {**echo, 'start': 7.0, 'end': 9.0})
    client = world.firestore()
    with pytest.MonkeyPatch().context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        row = world.delete('gone', client=client)
    if not waits:
        del marker(client)[UNCHECKED]
    world.delete('last', client=client)
    assert world.cards['kept'][CLEAN_OF] == ['last'] and world.shown() == ('', '')
    if waits:
        world.delete('gone', client=client, row=row)
        assert set(world.cards['kept'][CLEAN_OF]) == {'gone', 'last'}
        world.notes()
        world.recordings['mac']['v3_pending'] = True
        await world.build()
        assert OWN in world.shown()[1] and not world.leaks()


async def test_repeating_a_deletion_changes_nothing(world, fallbacks):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    row = world.delete('gone')
    world.notes()
    before = deepcopy((world.cards, world.recordings, world.wakes))
    unreadable(world, 'gone')  # nothing is left to check, so this is no error
    world.delete('gone', row=row)
    assert (world.cards, world.recordings, world.wakes) == before and not fallbacks


async def test_a_deletion_from_before_this_step_is_cleaned_when_it_is_repeated(world):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        row = world.delete('gone')
    assert world.shown() == ('', '')
    world.delete('gone', row=row)
    world.notes()
    assert OWN in world.shown()[1] and not world.leaks()


@pytest.mark.parametrize('first', ['merge', 'deletion'])
async def test_a_merged_neighbour(world, first):
    three(world)
    world.cards['last']['transcript_segments'][0]['text'] = MORE
    world.recordings['live']['transcript_segments'][2]['text'] = MORE
    if first == 'merge':
        world.merge('last', 'kept')
        world.delete('gone')
    else:
        world.delete('gone')
        world.notes()
        world.merge('last', 'kept')
    world.notes()
    assert not world.leaks() and OWN in world.shown()[1]
    await world.build()
    assert not world.leaks() and OWN in world.shown()[1]


class Markers:
    """The deletion markers of one person, by what is left to do for each."""

    def __init__(self, **unchecked):
        self.unchecked = unchecked

    def document(self, cid):
        row = {UNCHECKED: self.unchecked[cid]} if cid in self.unchecked else {}
        return SimpleNamespace(get=lambda **kw: SimpleNamespace(to_dict=lambda: row), parent=self)

    @property
    def parent(self):
        """The person, whose other conversations are all there."""
        there = lambda cid: SimpleNamespace(exists=True, to_dict=dict, reference=SimpleNamespace(id=cid))
        rows = SimpleNamespace(document=lambda cid: SimpleNamespace(get=lambda **kw: there(cid)))
        return SimpleNamespace(collection=lambda name: rows)


def _clean_of(marks):
    """What a merge writes, less the time of the cleaning, which must go with it: the change journal needs it."""
    at_ = marks.pop(CLEANED_AT, None)
    assert (at_ is not None) == bool(marks.get(CLEAN_OF))
    assert at_ is None or timedelta() <= datetime.now(timezone.utc) - at_ < timedelta(minutes=1)
    return marks


def test_a_merged_conversation_that_is_not_clean_itself_does_not_become_clean():
    live = {'live': {'deleted_spans': [{'conversation_id': 'gone', 'start': at(30), 'end': at(40)}]}}
    row = {'started_at': at(0), 'finished_at': at(50), 'v3_recording_ids': ['live']}
    source, mark = {**row, CLEAN_OF: ['gone']}, {'conversation_id': 'gone', 'ids': ['x'], 'start': at(1), 'end': at(2)}
    merged = lambda target: _clean_of(beside.merged_marks(None, 'u', Markers(), target, [source], live))
    assert merged({**row, UNMARKED: [mark]}) == {}
    assert merged({**row, UNMARKED: [mark], CLEAN_OF: ['gone']}) == {}
    assert merged({**row, CLEAN_OF: ['other']}) == {}
    assert merged(row) == {CLEAN_OF: ['gone']}


@pytest.mark.parametrize(
    'unchecked, clean',
    [
        ({'left': ['mac card']}, False),
        ({'left': [], 'blind': ['mac card']}, False),
        ({'left': [], 'blind': ['joined before']}, False),
        ({'left': None}, False),  # nobody has looked for neighbours yet
        ({}, True),
        ({'left': ['someone else'], 'blind': ['another']}, True),
    ],
)
def test_a_merge_does_not_vouch_for_a_part_that_was_never_compared(unchecked, clean):
    """The part of another device can repeat a deleted line, and no deleted time on its recordings says so."""
    first = {
        'id': 'first',
        'started_at': at(0),
        'finished_at': at(50),
        'v3_recording_ids': ['live'],
        CLEAN_OF: ['gone'],
    }
    joined = {'merge_metadata': {'source_conversation_ids': ['joined before']}}
    second = {'id': 'mac card', 'started_at': at(0), 'finished_at': at(50), 'v3_recording_ids': ['mac']}
    second['external_data'] = joined
    markers = Markers(gone=unchecked) if unchecked else Markers()
    marks = _clean_of(beside.merged_marks(None, 'u', markers, {}, [first, second], {}))
    assert marks == ({CLEAN_OF: ['gone']} if clean else {})


@pytest.mark.parametrize(
    'source, clean',
    [
        ({}, ['gone']),
        ({'v3_recording_ids': ['live']}, None),
        ({'v3_recording_ids': ['live'], CLEAN_OF: ['gone']}, ['gone']),
    ],
)
async def test_a_new_merged_conversation_takes_the_marks_of_its_sources_over(world, source, clean):
    """``perform_merge_async`` merges into a new conversation, which starts without them."""
    marks = [{'conversation_id': 'gone', 'ids': ['x'], 'start': at(12), 'end': at(20), 'text': 'hash'}]
    first = conversation('first', 10, 50, [('live', 10, 50, OWN)], **{CLEAN_OF: ['gone'], UNMARKED: marks})
    second = {**conversation('second', 0, 60, [('mac', 0, 60, MORE)]), **source}
    live = {
        **recording('live', (10, 50, OWN)),
        'deleted_spans': [{'conversation_id': 'gone', 'start': at(30), 'end': at(40)}],
    }
    world.store([live, recording('mac', (0, 60, MORE), device='mac')], [first, second])
    world.cards.update(first=first, second=second)
    client = world.firestore()
    client.rows[path('conversations', 'merged')] = {'v3_derived': True, 'v3_recording_ids': ['live', 'mac']}
    # The caller read them before the deletion put its marks there.
    read = [{k: v for k, v in row.items() if k not in (CLEAN_OF, UNMARKED)} for row in (first, second)]
    for resumed in (False, True):  # a merge that is taken up again names nothing twice
        store.transfer_claims('u', read, {'id': 'merged'}, resumed=resumed, firestore_client=client)
        merged = client.rows[path('conversations', 'merged')]
        assert merged[UNMARKED] == marks and merged.get(CLEAN_OF) == clean and (CLEANED_AT in merged) is bool(clean)


async def test_a_merged_conversation_stops_being_clean_with_a_source_that_is_not(world):
    first = conversation('first', 10, 50, [('live', 10, 50, OWN)], **{CLEAN_OF: ['gone']})
    second = conversation('second', 20, 60, [('live', 20, 60, MORE)])
    live = {
        **recording('live', (10, 60, OWN)),
        'deleted_spans': [{'conversation_id': 'gone', 'start': at(30), 'end': at(40)}],
    }
    world.store([live], [first, second])
    client = world.firestore()
    store.transfer_claims('u', [second], first, firestore_client=client)
    assert client.rows[path('conversations', 'first')][CLEAN_OF] == []
    assert CLEANED_AT not in client.rows[path('conversations', 'first')]


@pytest.mark.parametrize('taken, clean', [(True, ['gone']), (False, [])])
async def test_a_resumed_merge_leaves_what_the_merged_conversation_was_cleaned_of_since(world, taken, clean):
    """The worker was lost after the transfer. The deletion came next: it cleans the merged one, not its sources."""
    first, second = conversation('first', 10, 50, [('live', 10, 50, OWN)]), conversation('second', 60, 90, [])
    world.store([recording('live', (10, 50, OWN))], [first, second])
    world.cards.update(first=first, second=second)
    client = world.firestore()
    merged = client.rows[path('conversations', 'merged')] = {'v3_derived': True, 'v3_recording_ids': ['live']}
    if taken:
        store.transfer_claims('u', [first, second], {'id': 'merged'}, firestore_client=client)
    merged = client.rows[path('conversations', 'merged')]
    merged.update({CLEAN_OF: ['gone'], CLEANED_AT: at(0)})
    spans = [{'conversation_id': 'gone', 'start': at(30), 'end': at(40)}]
    client.rows[path('conversations', 'live')]['deleted_spans'] = spans
    store.transfer_claims('u', [first, second], {'id': 'merged'}, resumed=True, firestore_client=client)
    assert client.rows[path('conversations', 'merged')][CLEAN_OF] == clean


@pytest.mark.parametrize('title', [None, f'The {SECRET}'])
async def test_a_live_summary_begun_before_the_deletion_is_not_stored(world, title):
    """It read the deleted title. The conversation only grew since, which alone would let the summary in."""
    apart(world, before=True, title=title, status='in_progress', tile_state='live', v3_notes_written=False)
    client = world.firestore()
    frozen = deepcopy(world.cards['kept'])
    world.delete('gone', client=client)
    key = path('conversations', 'kept')
    apply_field_deletes(client)
    row = client.rows[key]
    segments = [*world.cards['kept']['transcript_segments'], {'id': 'more', 'text': 'later', 'start': 31, 'end': 35}]
    row.update(transcript_segments=segments, finished_at=at(95))
    until = datetime.now(timezone.utc) + timedelta(minutes=1)
    client.rows[('users', 'u', leases.LEASE_COLLECTION, 'summary-kept')] = {'token': 't', 'until': until}
    store_live = lambda: writers.store_summary(
        'u',
        'kept',
        't',
        object(),
        {'title': f'The {SECRET}', 'overview': 'x'},
        at(90),
        live_input=frozen,
        firestore_client=client,
    )
    with pytest.raises(Conflict):
        store_live()
    assert policy.LIVE_SUMMARY_FIELD not in client.rows[key]
    row.pop(policy.NOTES_VOID_BEFORE)
    store_live()  # Nothing but the deletion kept it out.
    assert client.rows[key][policy.LIVE_SUMMARY_FIELD]


@pytest.mark.parametrize('title', [None, f'The {SECRET}'])
@pytest.mark.parametrize('grown', [False, True])
async def test_a_live_summary_stored_before_the_deletion_is_not_shown_after_it(world, title, grown):
    """It read the deleted conversation. Stored it is encrypted, so nobody can compare its words."""
    apart(world, title=title, status='in_progress', tile_state='live', v3_notes_written=False)
    client = world.firestore()
    key, until = path('conversations', 'kept'), datetime.now(timezone.utc) + timedelta(minutes=1)
    client.rows[('users', 'u', leases.LEASE_COLLECTION, 'summary-kept')] = {'token': 't', 'until': until}
    frozen, notes = deepcopy(world.cards['kept']), {'title': f'The {SECRET}', 'overview': 'x'}
    read = store.user_conversations(client, 'u').document('kept').get().update_time
    writers.store_summary('u', 'kept', 't', read, notes, at(90), live_input=frozen, firestore_client=client)
    world.cards['kept'][policy.LIVE_SUMMARY_FIELD] = client.rows[key][policy.LIVE_SUMMARY_FIELD]

    def shown():
        row = {**client.rows[key], 'transcript_segments': [*frozen['transcript_segments']]}
        if grown:
            row['transcript_segments'].append({'id': 'more', 'text': 'later', 'start': 31, 'end': 35})
            row['finished_at'] = at(95)
        return writers.read_live_summary('u', row)

    assert SECRET in shown()['structured']['title']
    world.delete('gone', client=client)
    apply_field_deletes(client)
    assert policy.LIVE_SUMMARY_FIELD not in client.rows[key] and shown() is None


async def test_every_line_without_room_is_hidden(world):
    lines = (41, 44, f'and the {SECRET}'), (45, 50, f'and the {SECRET} too'), (51, 95, OWN)
    two_devices(world, *lines, title=f'The {SECRET}')
    world.monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    world.delete('gone')
    assert named(world.cards['kept']) == ['mac-41', 'mac-45'] and not world.leaks()


async def test_of_two_deletions_at_one_time_both_must_be_checked(world):
    beside_each_other(world, 'before', shared=True)
    world.delete('gone')
    world.notes()
    assert OWN in world.shown()[1]
    (span,) = world.recordings['live']['deleted_spans']
    world.recordings['live']['deleted_spans'] = [span, {**span, 'conversation_id': 'second'}]
    assert world.shown() == ('', '')


async def test_merge_without_transfer_skips_neighbours(world):
    talk_at_once(world)
    world.cards['gone']['sync_merged_into'] = 'kept'
    world.cards['kept']['structured']['title'] = f'The {SECRET}'
    client = world.firestore()
    before = deepcopy(client.rows[path('conversations', 'kept')])
    world.commit_deletion('gone', client, kept_by_merge=True)
    assert marker(client)['kept_by_merge'] and UNCHECKED not in marker(client)
    assert UNREAD_LINES not in client.rows[path('conversations', 'live')]
    assert client.rows[path('conversations', 'kept')] == before


async def test_removing_the_source_of_a_merge_leaves_the_merged_conversation_alone(world):
    """The merged conversation owns the words now, and may be named after the title of its source."""
    three(world)
    world.cards['last']['structured']['title'] = 'Volcano'
    source = {**deepcopy(world.cards['last']), 'v3_claims_transferred_to': 'kept'}
    world.merge('last', 'kept')
    world.cards['kept']['structured']['title'] = 'Volcano story'
    client = world.firestore()
    before = deepcopy(client.rows[path('conversations', 'kept')])
    world.delete('last', row=source, client=client)
    assert client.rows[path('conversations', 'kept')] == before and not world.wakes


async def test_deleting_a_merged_conversation_cleans_the_neighbours_of_both_parts(world):
    three(world)
    world.merge('last', 'gone')
    world.delete('gone')
    assert not world.leaks()
    world.notes()
    assert OWN in world.shown()[1] and not world.leaks()


async def test_a_legal_hold_changes_no_neighbour(world):
    """A held deletion hides the conversation and keeps everything: no claim is released, no text is rewritten."""
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    client = world.firestore()
    stored = {cid: deepcopy(client.rows[path('conversations', cid)]) for cid in ('kept', 'live', 'mac')}
    conversation_tombstones.accept_deletion('u', 'gone', firestore_client=client, legal_hold_deferred=True)
    world.gone.add('gone')
    assert client.rows[path('conversations', 'gone')]['transcript_segments']
    client.rows[path('conversations', 'live')].pop('send_blocked_spans')  # keeps the interval from vendors only
    assert {cid: client.rows[path('conversations', cid)] for cid in stored} == stored
    assert world.shown() == ('', '') and not world.wakes


HOLD = {'schema_version': legal_holds.LEGAL_HOLD_SCHEMA_VERSION, 'issuer': 'admin', 'active': True}


@pytest.mark.parametrize('placed', ['before the deletion', 'right after its commit'])
async def test_a_hold_on_a_deletion_without_the_account_gate_changes_no_neighbour(world, placed):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    client = world.firestore()
    kept = deepcopy(client.rows[path('conversations', 'kept')])
    real = beside.clean_neighbours

    def clean(*args):
        client.rows[(legal_holds.LEGAL_HOLDS_COLLECTION, 'u')] = HOLD
        real(*args)
        done.append(1)

    done = []
    world.monkeypatch.setattr(beside, 'clean_neighbours', clean)
    if placed == 'before the deletion':
        client.rows[(legal_holds.LEGAL_HOLDS_COLLECTION, 'u')] = HOLD
    world.commit_deletion('gone', client)
    assert client.rows[path('conversations', 'kept')] == kept
    assert bool(done) is bool(client.rows[path('conversations', 'live')].get('deleted_spans'))
    assert bool(done) is (placed == 'right after its commit')


async def test_a_deletion_whose_cut_is_still_owed_changes_no_neighbour(world):
    """A full recording cannot take the cut: the mark commits alone, and the runner comes back for the rest."""
    beside_each_other(world, 'before', title=f'The {SECRET}')
    client = world.firestore()
    kept = deepcopy(client.rows[path('conversations', 'kept')])
    full = InvalidArgument('Document exceeds the maximum allowed size of 1,048,576 bytes')
    assert conversation_tombstones._is_full(full)
    write = conversation_tombstones._write_recordings

    def refuse(transaction, database, writes):
        if writes:
            del client.rows[path('deleted_conversations', 'gone')]  # nothing of a refused commit is stored
            raise full

    world.monkeypatch.setattr(conversation_tombstones, '_write_recordings', refuse)
    with pytest.raises(conversation_tombstones.RecordingCutOwed):
        world.commit_deletion('gone', client)
    assert client.rows[path('conversations', 'kept')] == kept and marker(client)
    world.monkeypatch.setattr(conversation_tombstones, '_write_recordings', write)
    world.delete('gone', client=client)
    world.notes()
    assert OWN in world.shown()[1] and not world.leaks()


# ---- what stays hidden --------------------------------------------------------------------------------------


@pytest.mark.parametrize('extra', [{'backfilled': True}, {'finalization_engine': 'go', 'finalization_owner_epoch': 1}])
async def test_a_neighbour_this_step_may_not_write_stays_hidden(world, extra):
    beside_each_other(world, 'before', title=f'The {SECRET}', **extra)
    world.delete('gone')
    assert world.shown() == ('', '') and world.cards['kept']['structured']['title'] == f'The {SECRET}'


async def test_a_locked_neighbour_loses_the_deleted_words_too(world):
    """No notes are written while it is locked. A payment opens it, and then nothing deleted may be in it."""
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}', is_locked=True)
    client = world.firestore()
    world.delete('gone', client=client)
    card = world.cards['kept']
    assert card[CLEAN_OF] == ['gone'] and UNCHECKED not in marker(client)
    assert timedelta() <= datetime.now(timezone.utc) - card[CLEANED_AT] < timedelta(minutes=1)
    assert not card['v3_process_pending'] and policy.NOTES_AFTER_ERASURE not in card and not world.wakes
    card['is_locked'] = False
    assert world.shown()[0] and OWN in str(world.view('kept')['transcript_segments']) and not world.leaks()


CLOSED_EARLY = {QUARANTINE_FIELD: True, 'home_hidden': True, 'home_hidden_reason': QUARANTINE_REASON}


@pytest.mark.parametrize('shared', [True, False], ids=['loses a line', 'only nearby'])
async def test_an_early_recording_under_its_hold_is_not_touched(world, shared):
    extra = {**CLOSED_EARLY, QUARANTINE_HOLD_FIELD: True}
    beside_each_other(world, 'before', shared=shared, title=f'The {SECRET}', **extra)
    client = world.firestore()
    before = deepcopy(client.rows[path('conversations', 'kept')])
    world.delete('gone', client=client)
    assert client.rows[path('conversations', 'kept')] == before
    assert marker(client)[UNCHECKED]['left'] == ['kept'], 'the hold can end, and nobody compared it'
    assert WAITING_NOTES not in marker(client) and not world.wakes


async def test_a_closed_early_neighbour_owes_no_notes_and_opens_with_a_title(world, stored_notes):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}', **CLOSED_EARLY)
    world.delete('gone')
    card = world.cards['kept']
    assert card['structured']['title'] and card['tile_state'] == 'done' and card['home_hidden'] is True
    assert not card['v3_process_pending'] and policy.NOTES_AFTER_ERASURE not in card and not world.wakes
    assert SECRET not in json.dumps([card['structured'], card['transcript_segments']])
    card.update({QUARANTINE_FIELD: False, 'home_hidden': False, 'home_hidden_reason': None})  # Support opens it
    assert world.shown()[0] and not world.leaks()


async def test_a_closed_early_neighbour_that_loses_every_line_stays_closed_as_early(world):
    beside_each_other(world, 'before', title=f'The {SECRET}', **CLOSED_EARLY)
    world.cards['kept'].update(
        finished_at=at(50), transcript_segments=[{'id': 'x', 'text': SECRET, 'start': 0, 'end': 2}]
    )
    world.delete('gone')
    card = world.cards['kept']
    assert card['home_hidden'] and card['home_hidden_reason'] == QUARANTINE_REASON and card[QUARANTINE_FIELD]
    assert SECRET not in json.dumps([card['structured'], card['transcript_segments']])


async def test_a_neighbour_without_a_line_of_its_own_left_leaves_home(world):
    beside_each_other(world, 'before', title=f'The {SECRET}')
    world.cards['kept'].update(
        finished_at=at(50), transcript_segments=[{'id': 'x', 'text': SECRET, 'start': 0, 'end': 2}]
    )
    world.delete('gone')
    card = world.cards['kept']
    assert card['home_hidden'] and not card['v3_process_pending'] and not world.wakes and not world.view('kept')


async def test_a_failed_write_leaves_the_neighbour_hidden_and_the_deletion_done(world, caplog):
    beside_each_other(world, 'before', title=f'The {SECRET}')

    def refuse(*_args, **_kwargs):
        raise RuntimeError(GONE)

    world.monkeypatch.setattr(beside, '_rewrite', refuse)
    with caplog.at_level(logging.DEBUG):
        world.delete('gone')
    assert world.shown() == ('', '') and world.recordings['live']['deleted_spans']
    assert SECRET not in caplog.text and 'kept' not in caplog.text


async def test_the_reader_shows_nothing_for_a_deletion_that_is_not_named(world):
    three(world)
    world.delete('gone')
    world.notes()
    assert OWN in world.shown()[1]
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.delete('last')
    assert world.shown() == ('', '')


async def test_the_reader_hides_a_card_with_a_line_in_deleted_time(world):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    world.cards['kept'][CLEAN_OF] = ['gone']
    world.delete('gone')
    assert world.shown() == ('', '')


# ---- the notes wait for the erasure -------------------------------------------------------------------------


def marker(client, cid='gone'):
    return client.rows[path('deleted_conversations', cid)]


async def test_new_notes_wait_until_the_conversation_is_erased(world):
    beside_each_other(world, 'before', title=f'The {SECRET}')
    world.monkeypatch.setattr(summary.visibility, 'MIN_HOME_WORDS', 5)
    client = world.firestore()
    world.delete('gone', client=client, erase=False)
    card = world.cards['kept']
    assert card['v3_process_pending'] and card['tile_state'] == 'done' and not world.wakes
    assert not policy.processing_due(card, datetime.now(timezone.utc)) and not summary.summary_eligible(card)
    assert marker(client)[WAITING_NOTES] == ['kept']
    world.notes()
    assert world.shown() == ('', '') and not world.leaks()
    client.rows[path('conversations', 'gone')] = {'id': 'gone'}
    beside.wake_neighbours('u', ['gone'], firestore_client=client)
    assert not world.wakes, 'the row still exists'
    world.erase('gone', client)
    world.reload(client)
    card = world.cards['kept']
    assert policy.processing_due(card, datetime.now(timezone.utc)) and summary.summary_eligible(card)
    assert card['tile_state'] == 'writing' and world.wakes == ['beside_deletion']
    assert WAITING_NOTES not in marker(client)
    beside.wake_neighbours('u', ['gone'], firestore_client=client)
    assert world.wakes == ['beside_deletion'], 'once'
    world.notes()
    assert OWN in world.shown()[1] and not world.leaks()


async def test_notes_wait_for_every_deletion_beside_them(world):
    three(world)
    client = world.firestore()
    world.delete('gone', client=client, erase=False)
    world.delete('last', client=client, erase=False)
    world.erase('last', client)
    world.reload(client)
    assert world.cards['kept'][policy.NOTES_AFTER_ERASURE] == ['gone'] and not world.wakes
    world.erase('gone', client)
    world.reload(client)
    assert policy.NOTES_AFTER_ERASURE not in world.cards['kept'] and world.wakes == ['beside_deletion']


async def test_an_open_neighbour_waits_too(world):
    beside_each_other(world, 'before', shared=True, status='in_progress', tile_state='live', v3_notes_written=False)
    client = world.firestore()
    world.delete('gone', client=client, erase=False)
    assert world.cards['kept'][policy.NOTES_AFTER_ERASURE] == ['gone']
    world.erase('gone', client)
    world.reload(client)
    card = world.cards['kept']
    assert policy.NOTES_AFTER_ERASURE not in card and card['tile_state'] == 'live' and not world.wakes


async def test_a_failed_wake_leaves_the_neighbour_waiting_for_the_purge(world, fallbacks):
    beside_each_other(world, 'before')
    client = world.firestore()
    world.delete('gone', client=client, erase=False)
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, '_wake', lambda *a: 1 / 0)
        assert world.erase('gone', client) is False
    assert fallbacks == ['hidden'] and marker(client)[WAITING_NOTES] == ['kept'] and not world.wakes
    assert beside.wake_neighbours('u', ['gone'], firestore_client=client) is True
    assert world.wakes == ['beside_deletion']


async def test_a_deletion_that_stopped_halfway_gives_the_notes_back_in_its_last_pass(world):
    """Nothing erased the row, and the owner did not try again. Its marker keeps its words out of the new notes."""
    beside_each_other(world, 'before', title=f'The {SECRET}')
    client = world.firestore()
    world.delete('gone', client=client, erase=False)
    assert path('conversations', 'gone') in client.rows
    assert beside.wake_neighbours('u', ['gone'], firestore_client=client) is True and not world.wakes
    assert beside.wake_neighbours('u', ['gone'], firestore_client=client, last=True) is True
    apply_field_deletes(client)
    assert WAITING_NOTES not in marker(client) and world.wakes == ['beside_deletion']
    world.reload(client)
    assert policy.processing_due(world.cards['kept'], datetime.now(timezone.utc))
    world.notes()
    assert OWN in world.shown()[1] and not [found for found in world.leaks() if found[0] == 'kept']


# ---- one commit, one fence ----------------------------------------------------------------------------------


def named(row, field=UNMARKED):
    return [key for mark in row.get(field) or [] for key in mark['ids']]


def no_room(world):
    """A recording that is full."""
    world.monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)


def line(start, end, text=f'a {SECRET} in between'):
    return {'id': f'live-{start}', 'text': text, 'is_user': True, 'start': start - 10.0, 'end': end - 10.0}


def talk_at_once(world):
    own, said = (10, 50, OWN), [(12, 20, f'a {SECRET} in between'), (55, 70, GONE)]
    world.store(
        [recording('live', own, *said)],
        [
            conversation('kept', 10, 50, [('live', *own)]),
            conversation('gone', 12, 70, [('live', *line) for line in said]),
        ],
    )


@pytest.mark.parametrize('odd', [float('inf'), 'not a time', 'plain section', 'bad notes'])
async def test_odd_stored_words_cannot_interrupt_erasure(world, odd):
    talk_at_once(world)
    gone = world.cards['gone']
    if odd == 'plain section':
        gone['structured']['sections'] = ['violet lantern']
        world.cards['kept']['structured']['title'] = 'Violet lantern'
    elif odd == 'bad notes':
        gone['structured'] = 42
    else:
        gone['transcript_segments'][0]['end'] = odd
    client = world.firestore()
    world.delete('gone', client=client)
    assert path('conversations', 'gone') not in client.rows and marker(client)
    assert world.recordings['live']['deleted_spans'] == [{'conversation_id': 'gone', 'start': at(50), 'end': at(70)}]
    if odd in ('plain section', 'bad notes'):
        assert world.shown() == ('', '')
    else:
        assert marker(client)[UNCHECKED]['recordings'] == ['live']
        later(client)
        assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True


@pytest.mark.parametrize('step', ['read_deleted', 'clean_neighbours'])
async def test_neighbour_failure_before_or_after_commit_leaves_purge_work(world, step):
    apart(world)
    client = world.firestore()
    with world.monkeypatch.context() as failed:
        failed.setattr(beside, step, lambda *a: 1 / 0)
        world.delete('gone', client=client)
    assert path('conversations', 'gone') not in client.rows
    assert world.recordings['live']['deleted_spans'] and marker(client)[UNCHECKED]['recordings'] == ['live']
    later(client)
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True


async def test_the_line_marks_are_written_with_the_claims(world):
    talk_at_once(world)
    client = world.firestore()
    world.delete('gone', client=client, erase=False)
    written = [patch for tx in client.transactions for ref, patch in tx.updates if ref == path('conversations', 'live')]
    assert len(written) == 1 and {'claims', 'deleted_spans', UNREAD_LINES} <= set(written[0])
    assert [mark['id'] for mark in written[0][UNREAD_LINES]] == ['live-12']
    assert SECRET not in json.dumps(written[0], default=str)


async def test_a_deletion_that_starts_over_reads_the_words_once_and_marks_the_newest_recording(world):
    talk_at_once(world)
    client = world.firestore()
    reads, lost = [], []
    decode, write = beside.decode_row, conversation_tombstones._write_recordings
    stored = deepcopy(client.rows[path('conversations', 'gone')])

    def counted(uid, snapshot, **kwargs):
        reads.append(snapshot.id)
        return decode(uid, snapshot, **kwargs)

    def lose_the_first(transaction, database, writes):
        if not lost:
            lost.append(1)
            del client.rows[path('deleted_conversations', 'gone')]
            client.rows[path('conversations', 'gone')] = stored  # Nothing of a lost commit is stored.
            client.rows[path('conversations', 'live')][UNREAD_LINES] = [{'id': 'of an earlier deletion'}]
            raise FailedPrecondition('the recording changed')
        write(transaction, database, writes)

    world.monkeypatch.setattr(beside, 'decode_row', counted)
    world.monkeypatch.setattr(conversation_tombstones, '_write_recordings', lose_the_first)
    world.commit_deletion('gone', client)
    marks = [mark['id'] for mark in client.rows[path('conversations', 'live')][UNREAD_LINES]]
    assert lost and reads.count('gone') == 1 and marks == ['of an earlier deletion', 'live-12']


@pytest.mark.parametrize('field', [UNREAD, UNREAD_LINES])
async def test_a_pass_that_read_the_lines_before_they_were_marked_cannot_store_them(world, field):
    talk_at_once(world)
    before = world.recordings['live']
    planned = {**before, '_v3_fence': source_fence.source_fence(before)}
    assert source_fence.speech_moved(planned, {**before, 'finished_at': at(500)})
    assert not source_fence.speech_moved(planned, {**before, field: [{'id': 'live-12'}]})


# ---- a rewrite is notes only --------------------------------------------------------------------------------

TASKS = [{'description': 'Buy paint', 'completed': True}, {'description': f'Feed the {SECRET}', 'completed': False}]


async def test_notes_written_again_repeat_no_side_effect(world, stored_notes):
    beside_each_other(world, 'before', shared=True)
    world.cards['kept']['structured']['action_items'] = deepcopy(TASKS)
    client = world.firestore()
    world.delete('gone', client=client)
    row = deepcopy(world.cards['kept'])
    assert row['v3_quiet_repair'] is True and row[policy.REWRITE_WAS_QUIET] is False
    assert row['structured']['action_items'] == TASKS
    assert stored_notes(client, row)
    apply_field_deletes(client)
    stored = client.rows[path('conversations', 'kept')]
    assert stored['structured']['action_items'] == TASKS and stored['structured']['title'].startswith('Notes')
    assert not stored.get('v3_memory_pending') and not stored.get('v3_created_pending') and not stored_notes.woken
    assert stored['v3_quiet_repair'] is False and policy.REWRITE_WAS_QUIET not in stored


async def test_store_summary_keeps_the_owners_task_lists_on_rewrite(world):
    beside_each_other(world, 'before', shared=True)
    events = [{'title': 'Meet the painter'}]
    world.cards['kept']['structured'].update(action_items=deepcopy(TASKS), events=events)
    client = world.firestore()
    world.delete('gone', client=client)
    until = datetime.now(timezone.utc) + timedelta(minutes=5)
    client.rows['users', 'u', leases.LEASE_COLLECTION, 'summary-kept'] = {'token': 'token', 'until': until}
    writers.store_summary(
        'u',
        'kept',
        'token',
        None,
        {'title': 'New notes', 'overview': OWN},
        world.cards['kept']['finished_at'],
        firestore_client=client,
    )
    saved = client.rows[path('conversations', 'kept')]['structured']
    assert saved['title'] == 'New notes' and saved['action_items'] == TASKS and saved['events'] == events


@pytest.mark.parametrize('owed', [False, True])
async def test_a_neighbour_that_was_quiet_before_stays_quiet(world, stored_notes, owed):
    """A repair that was owed still makes its memories."""
    beside_each_other(world, 'before', shared=True, v3_quiet_repair=True, v3_process_pending=owed)
    client = world.firestore()
    world.delete('gone', client=client)
    assert stored_notes(client, deepcopy(world.cards['kept']))
    apply_field_deletes(client)
    stored = client.rows[path('conversations', 'kept')]
    assert stored['v3_quiet_repair'] is True and policy.REWRITE_WAS_QUIET not in stored
    assert bool(stored.get('v3_memory_pending')) is bool(stored_notes.woken) is owed


@pytest.mark.parametrize('asked', [False, True], ids=['still owed', 'the owner asked for notes meanwhile'])
async def test_a_second_deletion_before_the_notes_keeps_the_first_answer(world, asked):
    """Notes the owner asks for are stored as no quiet ones, and refused again when the second deletion comes."""
    three(world)
    world.delete('gone')
    if asked:
        world.cards['kept']['v3_quiet_repair'] = False
    world.delete('last')
    card = world.cards['kept']
    assert card[policy.REWRITE_WAS_QUIET] is False and card['v3_quiet_repair'] is True


async def test_first_notes_are_no_rewrite(world):
    beside_each_other(world, 'before', v3_notes_written=False, summary_covers_through=None, v3_process_pending=True)
    world.delete('gone')
    card = world.cards['kept']
    assert card['v3_process_pending'] and policy.REWRITE_WAS_QUIET not in card and not card.get('v3_quiet_repair')


@pytest.mark.parametrize('opened', [False, True], ids=['late speech joined', 'its page was opened first'])
async def test_a_first_pass_that_is_still_owed_makes_tasks_and_memories(world, opened):
    """A rewrite is notes only. This pass is no rewrite, though the conversation has a summary already."""
    beside_each_other(world, 'before', shared=True, v3_process_pending=True, summary_covers_through=None)
    client = world.firestore()
    if opened:
        client.rows[path('conversations', 'kept')].update(v3_notes_written=False, structured={'title': ''})
        until = datetime.now(timezone.utc) + timedelta(minutes=5)
        client.rows['users', 'u', leases.LEASE_COLLECTION, 'summary-kept'] = {'token': 'token', 'until': until}
        notes, covers = {'title': 'On opening', 'overview': OWN, 'sections': []}, world.cards['kept']['finished_at']
        writers.store_summary('u', 'kept', 'token', None, notes, covers, firestore_client=client)
        apply_field_deletes(client)
        world.reload(client)
    assert world.cards['kept']['v3_notes_written'] and world.cards['kept']['v3_process_pending']
    world.delete('gone', client=client)
    card = world.cards['kept']
    assert card['v3_process_pending'] and world.shown() == ('', '')
    assert policy.REWRITE_WAS_QUIET not in card and not card.get('v3_quiet_repair')


async def test_a_delivery_still_owed_waits_for_the_new_notes(world, stored_notes):
    beside_each_other(world, 'before', shared=True, v3_created_pending=True, v3_created_delivered_at=None)
    client = world.firestore()
    world.delete('gone', client=client)
    assert writers.claim_created('u', 'kept', firestore_client=client) is None
    assert client.rows[path('conversations', 'kept')]['v3_created_pending'] is True
    assert stored_notes(client, deepcopy(world.cards['kept']))
    apply_field_deletes(client)
    assert writers.claim_created('u', 'kept', firestore_client=client) == 1


@pytest.mark.parametrize('how', ['user_overview', 'before the edit route named it'])
async def test_a_summary_the_owner_wrote_is_never_replaced(world, stored_notes, how):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    structured = world.cards['kept']['structured']
    structured['overview'] = 'My own summary'
    if how == 'user_overview':
        world.cards['kept']['user_overview'] = 'My own summary'
    else:
        del structured['sections']
    client = world.firestore()
    world.delete('gone', client=client)
    assert world.shown() == ('', 'My own summary')
    assert stored_notes(client, deepcopy(world.cards['kept']))
    apply_field_deletes(client)
    world.reload(client)
    assert world.shown()[0].startswith('Notes') and world.shown()[1] == 'My own summary'


# ---- words that come back -----------------------------------------------------------------------------------


async def test_next_identical_line_at_the_edge_stays_in_the_outline(world):
    talk_at_once(world)
    world.delete('gone')
    matches = beside.unread_lines.matcher(world.recordings['live'])
    again = {'id': 'new', 'text': f'a {SECRET} in between'}
    assert matches(again, at(19), at(21))
    assert not matches(again, at(20), at(21))
    assert not matches(again, at(10), at(12))


async def test_a_deleted_line_transcribed_again_under_a_new_id_stays_out(world):
    talk_at_once(world)
    world.delete('gone')
    lines = world.recordings['live']['transcript_segments']
    lines[1] = {**lines[1], 'id': 'new', 'start': 12.4, 'end': 20.3, 'text': f'A {SECRET.title()}, in between.'}
    lines.append({'id': 'late', 'text': f'{MORE} and a {SECRET} later', 'start': 21, 'end': 40, 'is_user': True})
    lines.append({'id': 'again', 'text': lines[1]['text'], 'start': 41, 'end': 45, 'is_user': True})
    await world.build()
    said = [line['id'] for card in world.cards.values() for line in card['transcript_segments']]
    assert 'new' not in said and {'late', 'again'} <= set(said), 'the same words at the same time only'


async def test_words_of_a_second_device_that_arrive_after_the_deletion_stay_out(world):
    beside_each_other(world, 'before', title=f'The {SECRET}')
    world.delete('gone')
    mac = world.recordings['mac']
    assert [(mark['start'], mark['end']) for mark in mac[UNREAD]] == [(at(0), at(50))]
    late = [{'id': 'late', 'text': f'so the {SECRET} is late', 'start': 20, 'end': 26, 'is_user': True}]
    mac['transcript_segments'] = late + mac['transcript_segments']
    mac['v3_pending'] = True
    await world.build()
    world.notes()
    assert not world.leaks() and OWN in world.shown()[1]


async def test_a_recording_without_room_for_the_deleted_time_is_counted_and_the_notes_stay_hidden(world, fallbacks):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    asked = []

    def full(row, name, reserve):
        asked.append((name, reserve))
        return UNREAD in row and bool(row.get('transcript_segments'))  # measured with everything that is stored

    world.monkeypatch.setattr('database.conversation_headroom.needs_space', full)
    client = world.firestore()
    world.delete('gone', client=client)
    assert UNREAD not in world.recordings['mac'] and ('mac', RESERVE) in asked and fallbacks == ['hidden']
    assert marker(client)[UNCHECKED]['left'] == ['kept'], 'another look may find room'
    world.notes()
    assert world.shown() == ('', '') and not world.leaks() and not world.cards['kept'][CLEAN_OF]
    assert CLEANED_AT not in world.cards['kept'], 'the change journal takes the time for a comparison'


async def test_the_marks_spare_the_time_of_another_living_conversation(world):
    beside_each_other(world, 'before')
    owner = {'conversation_id': 'other', 'start': at(10), 'end': at(20)}
    world.recordings['mac']['claims'].append(owner)
    world.delete('gone')
    assert [(m['start'], m['end']) for m in world.recordings['mac'][UNREAD]] == [(at(0), at(10)), (at(20), at(50))]


async def test_marks_leave_the_time_alone_that_a_claim_without_a_time_may_own(world):
    beside_each_other(world, 'before')
    world.recordings['mac']['claims'].append({'conversation_id': 'other'})
    world.delete('gone')
    assert UNREAD not in world.recordings['mac']


# ---- time and errors ----------------------------------------------------------------------------------------


@pytest.fixture
def fallbacks(monkeypatch):
    counted = []
    monkeypatch.setattr(beside, 'record_fallback', lambda **labels: counted.append(labels['to_mode']))
    return counted


@pytest.mark.parametrize('slow', ['words', 'neighbours', 'wake'])
async def test_a_deletion_waits_a_bounded_time_and_the_work_goes_on_without_it(world, fallbacks, slow):
    apart(world, title=f'The {SECRET}')
    worker, go_on, started_late, left = ThreadPoolExecutor(4), threading.Event(), threading.Event(), []
    world.monkeypatch.setattr(beside, 'beside_deletion_executor', worker)
    world.monkeypatch.setattr(beside, '_SECONDS', 0.4)
    world.monkeypatch.setattr(beside, '_WAKE_SECONDS', 0.2)
    name = {'words': 'decode_row', 'neighbours': '_clean', 'wake': '_wake'}[slow]
    real, client = getattr(beside, name), world.firestore()

    def late(*args, **kwargs):
        left.append(rpc_deadline.remaining())
        started_late.set()
        go_on.wait(3)
        return real(*args, **kwargs)

    world.monkeypatch.setattr(beside, name, late)
    started = time.monotonic()
    world.commit_deletion('gone', client)
    client.rows.pop(path('conversations', 'gone'))
    beside.wake_neighbours('u', ['gone'], firestore_client=client)
    assert time.monotonic() - started < 1.5 and started_late.is_set() and not world.wakes
    assert client.rows[path('conversations', 'live')]['deleted_spans']
    assert slow == 'words' or left[0] > 20, 'the wait of the request is not the end of the work'
    go_on.set()
    for _ in range(100):
        if world.wakes and client.rows[path('deleted_conversations', 'gone')].get(UNCHECKED) is firestore.DELETE_FIELD:
            break
        time.sleep(0.02)
    worker.shutdown()
    world.cards.pop('gone')
    world.reload(client)
    assert world.shown() == ('', '') and world.cards['kept']['v3_process_pending'] and world.wakes
    assert not fallbacks


async def test_the_budget_is_three_seconds():
    assert beside._SECONDS + beside._WAKE_SECONDS == 3


@pytest.mark.parametrize('last', [False, True], ids=['the request', 'the delayed purge'])
async def test_only_the_last_pass_does_the_whole_work_itself(world, last):
    """It is on a thread of the purge already, and nothing comes back for what it leaves."""
    waits, left = [], []
    world.monkeypatch.setattr(beside, '_go_on', lambda work, wait: waits.append(wait) or True)
    world.monkeypatch.setattr(
        beside, '_wake_all', lambda *args: left.append((args[-1], rpc_deadline.remaining())) or True
    )
    assert beside.wake_neighbours(UID, ['gone'], last=last)
    assert waits == ([] if last else [beside._WAKE_SECONDS])
    assert [(asked, round(seconds)) for asked, seconds in left] == ([(True, beside._WORK_SECONDS)] if last else [])


def look(world, client, cid='gone'):
    """The delayed purge of ``cid``, its last pass."""
    marker(client, cid)[UNCHECKED]['until'] = datetime(2020, 1, 1, tzinfo=timezone.utc)
    beside.finish_neighbours('u', [cid], firestore_client=client)
    apply_field_deletes(client)
    beside.wake_neighbours('u', [cid], firestore_client=client, last=True)
    apply_field_deletes(client)
    world.reload(client)


@pytest.mark.parametrize('left', [None, ['kept'], ['another one']], ids=['nobody yet', 'this one', 'only another'])
async def test_a_neighbour_waits_only_for_a_check_that_will_reach_it(world, left):
    three(world)
    client = world.firestore()
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.delete('gone', client=client)
    if left:
        marker(client)[UNCHECKED]['left'] = left
        client.rows.setdefault(path('conversations', 'another one'), {'id': 'another one'})
    world.delete('last', client=client)
    world.reload(client)
    reached = left != ['another one']
    assert set(world.cards['kept'][CLEAN_OF]) == ({'last'} if reached else {'gone', 'last'})
    if reached:
        world.notes()
        assert world.shown() == ('', '')
        look(world, client)
        assert set(world.cards['kept'][CLEAN_OF]) == {'gone', 'last'}
    world.notes()
    assert world.shown() != ('', '') and not world.leaks()


async def test_a_title_the_reader_would_go_on_showing_comes_first(world):
    three(world)
    world.cards['last'].update(started_at=at(200), finished_at=at(240))
    world.recordings['live']['claims'][-1].update(start=at(200), end=at(240))
    world.cards['last']['structured']['title'] = f'More {SECRET}'
    world.cards['last']['transcript_segments'][0]['text'] = MORE
    seen, real = [], beside._clean

    def clean(tx, uid, ref, *args):
        seen.append(ref.id)
        return real(tx, uid, ref, *args)

    world.monkeypatch.setattr(beside, '_clean', clean)
    world.delete('gone')
    assert seen == ['last', 'kept']


def unreadable(world, cid):
    real = beside.decode_row

    def decode(uid, snapshot, **kwargs):
        if snapshot.id == cid:
            raise ValueError('unreadable')
        return real(uid, snapshot, **kwargs)

    world.monkeypatch.setattr(beside, 'decode_row', decode)


async def test_deleted_words_that_cannot_be_read_are_an_error_and_prove_nothing(world, fallbacks):
    three(world)
    world.cards['kept']['transcript_segments'].pop()
    world.delete('gone')
    world.notes()
    assert not fallbacks and OWN in world.shown()[0]
    unreadable(world, 'last')
    world.delete('last')
    assert fallbacks == ['hidden'], 'counted once'
    assert world.shown() == ('', '') and world.cards['kept']['v3_process_pending'], 'made again'


async def test_an_untouched_neighbour_that_cannot_be_checked_gets_new_notes(world, fallbacks):
    apart(world)
    unreadable(world, 'gone')
    world.delete('gone')
    assert fallbacks == ['hidden'] and world.shown() == ('', '') and world.cards['kept']['v3_process_pending']


async def test_a_failed_write_is_counted(world, fallbacks):
    beside_each_other(world, 'before', title=f'The {SECRET}')
    world.monkeypatch.setattr(beside, '_rewrite', lambda *a: 1 / 0)
    world.delete('gone')
    assert fallbacks == ['hidden']


async def test_a_recording_without_room_for_the_marks_is_still_released(world, fallbacks):
    talk_at_once(world)
    world.monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    world.delete('gone')
    live = world.recordings['live']
    assert UNREAD_LINES not in live and {c['conversation_id'] for c in live['claims']} == {'kept'}
    assert set(fallbacks) == {'hidden'} and not world.leaks()
    assert named(world.cards['kept']) == ['live-12']


@pytest.mark.parametrize('again', [False, True])
@pytest.mark.parametrize('finished_later', [False, True])
async def test_a_line_without_room_on_its_own_recording_never_comes_back(world, finished_later, again):
    """The builder reads the full recording once more. It, not only the reader, has to leave the line out."""
    talk_at_once(world)
    world.monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    client = world.firestore()
    if finished_later:  # the request died after its commit: only the marker knows the lines now
        with world.monkeypatch.context() as patch:
            patch.setattr(beside, 'clean_neighbours', lambda *a: None)
            world.delete('gone', client=client)
        assert named(marker(client)[UNCHECKED], 'unmarked') == ['live-12']
        assert SECRET not in json.dumps(marker(client), default=str)
        later(client)
        assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
        beside.wake_neighbours('u', ['gone'], firestore_client=client, last=True)
        apply_field_deletes(client)
        world.reload(client)
    else:
        world.delete('gone', client=client)
    if again:  # transcribed again: the same words under a new id
        world.recordings['live']['transcript_segments'][1]['id'] = 'new'
    for _ in range(3):
        world.recordings['live']['v3_pending'] = True
        await world.build()
        world.notes()
        assert not world.leaks()
    assert OWN in [line['text'] for card in world.cards.values() for line in card['transcript_segments']]


def looks(world, client, times=3):
    """Builder passes over the recording as it is stored now."""

    async def run():
        world.reload(client)
        world.cards.pop('gone', None)
        for _ in range(times):
            world.recordings['live']['v3_pending'] = True
            await world.build()
            world.notes()
            assert not world.leaks()
        said = [s['text'] for card in world.cards.values() for s in card['transcript_segments']]
        assert OWN in said

    return run()


async def test_a_second_delete_still_knows_the_lines_without_a_mark(world):
    """The first one failed after its commit. Its recordings are cut already, so only its marker knows them."""
    talk_at_once(world)
    no_room(world)
    client = world.firestore()
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, '_look', lambda *a: False)
        world.commit_deletion('gone', client)
    first = deepcopy(marker(client)[UNCHECKED]['unmarked'])
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.commit_deletion('gone', client)
    assert marker(client)[UNCHECKED]['unmarked'] == first and first[0]['ids'] == ['live-12']
    world.commit_deletion('gone', client)
    world.erase('gone', client)
    assert named(client.rows[path('conversations', 'kept')]) == ['live-12']
    await looks(world, client)


@pytest.mark.parametrize('builder_first', [False, True])
@pytest.mark.parametrize('room', [True, False])
@pytest.mark.parametrize('slow', ['words', 'recording'])
async def test_words_read_too_late_are_still_kept_out(world, slow, room, builder_first):
    """The deletion does not wait for them. The work that goes on without the request reads them again."""
    talk_at_once(world)
    if not room:
        no_room(world)
    client, late = world.firestore(), []
    name, module = {'words': ('decode_row', beside), 'recording': ('marked', beside.unread_lines)}[slow]
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, '_go_on', lambda work, wait: late.append(work) or True)
        patch.setattr(module, name, Mock(side_effect=TimeoutError))
        world.commit_deletion('gone', client)
    assert UNREAD_LINES not in client.rows[path('conversations', 'live')]
    (entry,) = marker(client)[UNCHECKED]['unmarked']
    assert entry.get('ids') == (None if slow == 'words' else ['live-12'])
    if builder_first:  # nothing tells this pass yet that the line was deleted
        kept = client.rows[path('conversations', 'kept')]
        kept['transcript_segments'].append(line(12, 20))
        kept['structured']['title'] = f'The {SECRET}'
    late[0]()
    world.erase('gone', client)
    kept = client.rows[path('conversations', 'kept')]
    assert named(kept) == ['live-12'] and kept['v3_clean_of_deletions'] == ['gone']
    world.reload(client)
    world.cards.pop('gone', None)
    assert not world.leaks() and [s['text'] for s in world.view('kept')['transcript_segments']] == [OWN]
    await looks(world, client)


@pytest.mark.parametrize('request_ends', [False, True])
async def test_words_nobody_can_read_hide_their_whole_time(world, request_ends, fallbacks):
    talk_at_once(world)
    client = world.firestore()
    with world.monkeypatch.context() as patch:
        real = beside.decode_row
        fail = lambda uid, snapshot, **kw: 1 / 0 if snapshot.id == 'gone' else real(uid, snapshot, **kw)
        patch.setattr(beside, 'decode_row', fail)
        if request_ends:
            patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.commit_deletion('gone', client)
        world.erase('gone', client)
    if request_ends:
        later(client)
        assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
        apply_field_deletes(client)
    kept = client.rows[path('conversations', 'kept')]
    assert kept[UNMARKED] == [{'conversation_id': 'gone', 'start': at(12), 'end': at(70)}]
    assert [s['id'] for s in kept['transcript_segments']] == ['live-10'], 'its own words stay stored'
    world.reload(client)
    world.cards.pop('gone', None)
    assert not world.leaks() and not world.view('kept') and 'hidden' in fallbacks
    skip = beside.unread_lines.matcher({'id': 'live', beside.unread_lines.BESIDE: kept[UNMARKED]})
    assert skip({'id': 'any', 'text': 'x'}, at(69), at(71)) and not skip({'id': 'any', 'text': 'x'}, at(70), at(71))
    world.recordings['live']['v3_pending'] = True
    await world.build()
    assert not world.leaks()


def test_broken_notes_do_not_keep_the_lines_unknown(world):
    talk_at_once(world)
    no_room(world)
    world.cards['gone']['structured'] = 42
    world.delete('gone')
    assert named(world.cards['kept']) == ['live-12'] and world.view('kept')['transcript_segments']


async def test_a_living_line_beside_an_unmarked_one_stays(world):
    """Two conversations at one time on a full recording: every living line stays, and so does a new title."""
    said = [(10 * n, 10 * n + 9, f'{OWN} {n}' if n % 2 == 0 else f'{SECRET} {n}') for n in range(207)]
    own, gone = said[::2], said[1::2]
    world.store(
        [recording('live', *said)],
        [
            conversation('kept', 0, 2069, [('live', *line) for line in own]),
            conversation('gone', 10, 2059, [('live', *line) for line in gone]),
        ],
    )
    no_room(world)
    world.delete('gone')
    world.notes()
    assert len(named(world.cards['kept'])) == len(gone) == 103
    for _ in range(2):
        assert not world.leaks() and world.shown()[0]
        assert len(world.view('kept')['transcript_segments']) == len(own)
        assert len(world.cards['kept']['transcript_segments']) == len(own)
        world.recordings['live']['v3_pending'] = True
        await world.build()
        world.notes()


async def test_an_unmarked_line_inside_a_longer_living_one_takes_only_itself(world):
    talk_at_once(world)
    no_room(world)
    world.delete('gone')
    assert [s['text'] for s in world.view('kept')['transcript_segments']] == [OWN]
    assert world.shown() == ('About kept', 'Summary of kept') and not world.leaks()
    card = world.cards['kept']
    card['transcript_segments'].append(line(12, 20))  # as an older builder would store it
    assert [s['text'] for s in world.view('kept')['transcript_segments']] == [OWN] and world.shown() == ('', '')
    reads = Reads({**world.recordings, **world.cards}, world.gone)
    read = media_disclosure.read_card('u', 'kept', card, firestore_client=reads, owner=True)
    assert read.cut and read.holds_deleted
    card['transcript_segments'] = [line(12, 20)]
    assert not world.view('kept')


@pytest.mark.parametrize('owner', [True, False])
async def test_every_way_to_read_a_card_leaves_out_a_line_it_names(world, owner):
    """The named line lies outside of every deleted time the recording knows, so only its id tells."""
    talk_at_once(world)
    no_room(world)
    world.delete('gone')
    card = world.cards['kept']
    card['transcript_segments'].append(line(12, 20))  # as an older builder would store it
    card['updated_at'] = at(100)
    reads = Reads({**world.recordings, **world.cards}, world.gone)
    world.monkeypatch.setattr(media_disclosure, '_revision', lambda _doc: at(500))
    sources = media_disclosure._load(reads, reads.collection('users').document('u'), ['live'])
    for page in (None, (sources, {'users/u/deleted_conversations/gone': True}, None)):
        read = media_disclosure.read_card('u', 'kept', card, firestore_client=reads, owner=owner, page=page)
        assert [s['text'] for s in read.view['transcript_segments']] == [OWN] and read.cut and read.holds_deleted
        # An app that has the older card must see that this one is newer.
        assert owner is False and page or read.view['updated_at'] == at(500)

    sources['live'][0].pop('deleted_spans')
    listed = {key: value for key, value in card.items() if key != 'transcript_segments'}
    read = media_disclosure.read_card('u', 'kept', listed, firestore_client=reads, owner=owner, page=page, listed=True)
    assert read.view is None and read.needs_lines, 'without its lines nobody can tell'
    for unread in ({}, {'transcript_segments': b'compressed'}, {'transcript_segments': {'format': 'in parts'}}):
        read = media_disclosure.read_card(
            'u', 'kept', {**listed, **unread}, firestore_client=reads, owner=owner, page=page
        )
        assert read.holds_deleted and not ((read.view or {}).get('structured') or {}).get('title')


@pytest.mark.parametrize('erased', [False, True])
async def test_a_merge_before_the_check_ends_takes_the_check_along(world, erased):
    said = [(10, 50, OWN), (12, 20, f'a {SECRET} in between'), (55, 70, GONE), (100, 150, MORE)]
    world.store(
        [recording('live', *said)],
        [
            conversation('kept', 10, 50, [('live', *said[0])]),
            conversation('gone', 12, 70, [('live', *line) for line in said[1:3]]),
            conversation('joined', 100, 150, [('live', *said[3])]),
        ],
    )
    no_room(world)
    client = world.firestore()
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, '_clean', lambda *a: 1 / 0)
        world.delete('gone', client=client)
    assert marker(client)[UNCHECKED]['left'] == ['kept']
    store.transfer_claims('u', [world.cards['kept']], world.cards['joined'], firestore_client=client)
    joined = client.rows[path('conversations', 'joined')]
    joined.update(started_at=at(10), transcript_segments=[line(10, 50, OWN), line(100, 150, MORE)])
    if erased:
        client.rows.pop(path('conversations', 'kept'))
        client.rows[path('deleted_conversations', 'kept')] = {'sync_merged_into': 'joined'}
    else:
        client.rows[path('conversations', 'kept')]['deleted'] = True
    world.cards.pop('kept')
    later(client)
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
    beside.wake_neighbours('u', ['gone'], firestore_client=client, last=True)
    apply_field_deletes(client)
    assert named(client.rows[path('conversations', 'joined')]) == ['live-12']
    await looks(world, client)


async def test_a_conversation_made_before_the_check_ends_is_looked_at_too(world):
    """A builder pass can cut the time of one that is left into two."""
    talk_at_once(world)
    no_room(world)
    client = world.firestore()
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, '_clean', lambda *a: 1 / 0)
        world.delete('gone', client=client)
    kept = client.rows[path('conversations', 'kept')]
    client.rows[path('conversations', 'new')] = {**deepcopy(kept), 'id': 'new'}
    live = client.rows[path('conversations', 'live')]
    live['claims'] = [{**live['claims'][0], 'conversation_id': cid} for cid in ('kept', 'new')]
    later(client)
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
    assert named(client.rows[path('conversations', 'new')]) == ['live-12']


def test_where_a_conversation_went_is_followed_to_the_end():
    client = StrictFirestore()
    rows = {
        'here': {'id': 'here'},
        'moved': {'v3_claims_transferred_to': 'again'},
        'again': {'deleted': True, 'sync_merged_into': 'here'},
        'loop': {'sync_merged_into': 'loop'},
        'deleted': {'deleted': True},
    }
    marks = {
        'deleted': {'id': 'x'},
        'erased': {'id': 'x'},
        'joined': {'sync_merged_into': 'moved'},
        'kept': {'kept_by_merge': True},
    }
    client.rows.update({path('conversations', cid): row for cid, row in rows.items()})
    client.rows.update({path('deleted_conversations', cid): row for cid, row in marks.items()})
    user = client.collection('users').document('u')
    where = lambda *cids: beside._now_in(
        user.collection('deleted_conversations'), user.collection('conversations'), cids, client=client
    )
    assert where('here') == where('moved') == where('again', 'here') == where('joined') == ({'here'}, set())
    assert where('loop') == where('deleted') == where('erased') == where() == (set(), set())
    assert where('here', 'kept', 'nobody') == ({'here'}, {'kept', 'nobody'})


@pytest.mark.parametrize('change', [{'deleted': True}, {'v3_claims_transferred_to': 'joined'}])
async def test_a_conversation_deleted_during_the_check_is_asked_for_again(world, change):
    talk_at_once(world)
    client, real = world.firestore(), beside._clean

    def deleted_first(tx, uid, ref, *args):
        client.rows[path('conversations', 'kept')].update(change)
        return real(tx, uid, ref, *args)

    with world.monkeypatch.context() as patch:
        patch.setattr(beside, '_clean', deleted_first)
        patch.setattr(beside, '_MERGE_LOOKS', 0)
        world.commit_deletion('gone', client)
    assert marker(client)[UNCHECKED]['left'] == ['kept']
    client.rows[path('deleted_conversations', 'kept')] = {'id': 'kept'}
    later(client)  # one whose lines were moved is not looked at in its old place again
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True


async def test_the_next_pass_goes_on_where_the_time_was_up(world):
    names, client = crowd(world, 4), world.firestore()
    real, seen, written = beside._clean, [], []

    def clean(tx, uid, ref, *args):
        seen.append(ref.id)
        if len(seen) > 2:
            raise rpc_deadline.RpcDeadlineExceeded
        return real(tx, uid, ref, *args)

    update = StrictFirestoreDocument.update
    record = lambda ref, patch, *a, **kw: written.append((rpc_deadline.remaining(), patch)) or update(
        ref, patch, *a, **kw
    )
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.delete('gone', client=client)
        later(client)
        patch.setattr(beside, '_WORK_SECONDS', -1)
        patch.setattr(beside, '_clean', clean)
        patch.setattr(StrictFirestoreDocument, 'update', record)
        assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is False
    left, last = written[-1]
    assert left > 0 and last[UNCHECKED]['left'] == names[2:]
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, '_clean', lambda tx, uid, ref, *args: seen.append(ref.id) or real(tx, uid, ref, *args))
        marker(client)[UNCHECKED]['left'] = None  # a repeated delete lists them all again
        assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
    assert seen == [*names[:3], names[3], *names[2:]], 'those that name the deletion are not visited again'


def test_a_line_that_runs_past_the_end_counts_before_the_lines_are_read():
    entry = {'conversation_id': 'gone', 'ids': ['l'], 'start': at(130), 'end': at(140)}
    unchecked = {'recordings': ['live'], 'unmarked': [entry]}
    row = {'v3_recording_ids': ['live'], 'started_at': at(0), 'finished_at': at(100)}
    assert beside._meeting(row, unchecked) == [entry]
    assert beside._meeting({**row, 'finished_at': at(11)}, unchecked) == [entry]
    assert not beside._meeting({**row, 'finished_at': at(10)}, unchecked)
    assert not beside._meeting({**row, 'transcript_segments': [{'start': 0, 'end': 5}]}, unchecked)


async def test_a_line_without_room_is_named_only_where_it_was_said(world):
    """The deleted time itself is minutes away from ``kept``, which only holds one of the deleted lines."""
    own, between, said = (10, 50, OWN), (50, 250, MORE), [(12, 20, f'a {SECRET} in between'), (255, 300, GONE)]
    world.store(
        [recording('live', own, between, *said), recording('mac', (10, 50, 'quarterly budget numbers'), device='mac')],
        [
            conversation('kept', 10, 50, [('live', *own)]),
            conversation('later', 50, 250, [('live', *between)]),
            conversation('elsewhere', 10, 50, [('mac', 10, 50, 'quarterly budget numbers')]),
            conversation('gone', 12, 300, [('live', *line) for line in said]),
        ],
    )
    world.monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    world.delete('gone')
    assert {cid: named(card) for cid, card in world.cards.items()} == {
        'kept': ['live-12'],
        'later': [],
        'elsewhere': [],
    }


async def test_a_conversation_cut_off_the_marked_one_takes_the_mark_along(world):
    marks = [{'conversation_id': 'gone', 'ids': ['x'], 'start': at(12), 'end': at(20), 'text': 'hash'}]
    card = {'id': 'kept', 'v3_recording_ids': ['live'], UNMARKED: marks}
    row = lambda cid, a, b, rid='live', **extra: {
        'id': cid,
        'started_at': at(a),
        'finished_at': at(b),
        'v3_recording_ids': [rid],
        **extra,
    }
    rows = [
        row('new', 0, 15),
        row('other', 30, 50),
        row('elsewhere', 0, 15, 'mac'),
        row('gone too', 0, 15, deleted=True),
    ]
    beside_pass.carry(rows, {'kept': card, 'plain': {'id': 'plain', 'v3_recording_ids': ['live']}})
    beside_pass.carry(rows, {'kept': card})
    assert [r.get(UNMARKED) for r in rows] == [marks, None, None, None]


async def test_every_conversation_a_build_writes_is_offered_the_marks(world):
    talk_at_once(world)
    world.monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    world.delete('gone')
    offered = []

    def carry(rows, cards, retire):
        offered.extend(cid for cid, card in cards.items() if card.get(UNMARKED))
        for row in rows:
            row[UNMARKED] = [{'conversation_id': 'gone', 'start': at(1), 'end': at(2)}]

    world.monkeypatch.setattr(service.beside, 'carry', carry)
    world.recordings['live']['v3_pending'] = True
    await world.build()
    written = world.committed[-1][4]
    assert offered == ['kept'] and written and all(row[UNMARKED][0]['start'] == at(1) for row in written)


async def test_a_named_line_is_known_by_its_id_alone(world):
    """The same line can come back with corrected words at a corrected time."""
    live = {'id': 'live'}
    named = beside.unread_lines.beside('gone', [{'id': 'l', 'start': at(5), 'end': at(6), 'text': 'word'}])
    beside_pass.name({'live': live}, {'kept': {'v3_recording_ids': ['live'], UNMARKED: named}})
    skip = beside.unread_lines.matcher(live)
    assert skip({'id': 'l', 'text': 'other'}, at(50), at(51)) and not skip({'id': 'm', 'text': 'other'}, at(5), at(6))


def test_the_store_answers_up_to_the_bound_it_is_given():
    query = Mock()
    query.where.return_value = query.select.return_value = query.limit.return_value = query
    query.stream.side_effect = lambda: [SimpleNamespace(id=f'c{n}', to_dict=dict) for n in range(40)]
    client = Mock()
    client.collection.return_value.document.return_value.collection.return_value = query
    assert store.overlapping('u', at(0), at(9), firestore_client=client) is None
    assert len(store.overlapping('u', at(0), at(9), limit=40, firestore_client=client)) == 40
    query.limit.assert_called_with(41)
    assert store.overlapping('u', at(0), at(9), limit=39, firestore_client=client) is None


async def test_beyond_a_hundred_the_lines_are_named_by_their_ids(world):
    lines = [{'id': f'l{n}', 'start': at(2 * n), 'end': at(2 * n + 1), 'text': 'word'} for n in range(103)]
    assert len(beside.unread_lines.beside('gone', lines[:100])) == 100
    *_, first, rest = marks = beside.unread_lines.beside('gone', lines)
    assert len(marks) == 101 and first['ids'] == ['l99'] and first['text']
    assert rest == {'conversation_id': 'gone', 'ids': ['l100', 'l101', 'l102'], 'start': at(200), 'end': at(205)}
    live = {'id': 'live'}
    beside_pass.name({'live': live}, {'kept': {'v3_recording_ids': ['live'], UNMARKED: marks}})
    skip = beside.unread_lines.matcher(live)
    assert skip({'id': 'l101', 'text': 'x'}, at(202), at(203)) and skip({'id': 'new', 'text': 'word'}, at(2), at(3))
    assert not skip({'id': 'own', 'text': 'x'}, at(202), at(203)) and not skip({'id': 'own', 'text': 'x'}, at(2), at(3))


async def test_a_line_without_length_does_not_hide_the_whole_conversation(world):
    (mark,) = beside.unread_lines.beside('gone', [{'id': 'l', 'start': at(5), 'end': at(5), 'text': 'word'}])
    assert mark['start'] < mark['end']


async def test_only_so_many_marks_carry_time_and_words(world):
    talk_at_once(world)
    world.monkeypatch.setattr(beside.unread_lines, '_FULL_MARKS', 0)
    world.delete('gone')
    assert world.recordings['live'][UNREAD_LINES] == [{'id': 'live-12'}]
    await world.build()
    assert not world.leaks()


# ---- which words name the deleted conversation --------------------------------------------------------------


@pytest.mark.parametrize(
    'notes, again',
    [
        ({'title': f'Paint and the {SECRET}'}, True),
        ({'overview': f'It ends with the {SECRET}'}, True),
        ({'gist': f'the {SECRET}'}, True),
        ({'sections': [{'heading': 'More', 'body': f'a {SECRET}'}]}, True),
        ({'title': 'Plans for 2031'}, True),
        ({'title': 'Room b12'}, True),
        ({'title': 'Tomorrow about the summary'}, False),  # words of any summary
        ({'title': 'The fox'}, False),  # too short to name anything
        ({'title': 'Lunch and open points'}, False),  # its own words
    ],
)
async def test_which_words_make_an_untouched_neighbour_get_new_notes(world, notes, again):
    apart(world)
    world.cards['kept']['structured'].update(notes)
    said = f'{GONE} 2031 b12 fox tomorrow summary lunch points'
    world.cards['gone']['transcript_segments'][0]['text'] = said
    world.recordings['live']['transcript_segments'][0]['text'] = said
    world.delete('gone')
    assert bool(world.cards['kept'].get('v3_process_pending')) is again
    assert (world.shown() == ('', '')) is again


@pytest.mark.parametrize('field', ['title', 'overview'])
@pytest.mark.parametrize('title, again', [('Paint for giraffes and penguins', True), ('Paint and giraffes', False)])
async def test_words_only_the_notes_of_the_deleted_conversation_used_count_in_pairs(world, field, title, again):
    apart(world, title=title)
    world.cards['gone']['structured'][field] = 'Giraffes, penguins and volcanoes'
    world.delete('gone')
    assert (world.shown() == ('', '')) is again


async def test_words_the_owner_typed_are_not_questioned(world):
    apart(world, title=f'My {SECRET}', user_title=f'My {SECRET}', user_overview=f'{SECRET} again')
    world.cards['kept']['structured']['overview'] = f'{SECRET} again'
    world.delete('gone')
    assert world.shown() == (f'My {SECRET}', f'{SECRET} again') and not world.wakes


# ---- what the rewrite clears --------------------------------------------------------------------------------


@pytest.mark.parametrize('visibility', ['private', 'shared'])
async def test_nothing_of_the_old_notes_or_their_failures_stays(world, visibility):
    old = {
        'v3_process_attempts': 2,
        'v3_process_failed': True,
        'v3_process_failure_reason': 'attempts_exhausted',
        'v3_process_retry_after': at(9000),
        'summary_retryable': True,
        'open_loop_extractions': [SECRET],
        'open_loop_extractions_compressed': True,
        'live_summary': {'title': SECRET},
        'plugins_results': [{'content': SECRET}],
        'visibility': visibility,
    }
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}', **old)
    client = world.firestore()
    stored = client.rows[path('conversations', 'kept')]
    stored[beside.list_transcript.FIELD] = SECRET
    world.delete('gone', client=client)
    stored = client.rows[path('conversations', 'kept')]
    assert stored['summary_covers_through'] is None and stored['v3_process_attempts'] == 0
    assert stored['v3_process_failed'] is False and stored['v3_process_failure_reason'] is None
    assert stored['v3_process_retry_after'] is None and stored['summary_retryable'] is False
    assert stored['title_locked'] is False
    left = [key for key in ('open_loop_extractions', 'live_summary', 'plugins_results') if stored.get(key)]
    assert not left and stored.get(beside.list_transcript.FIELD) != SECRET


async def test_a_private_neighbour_stays_as_it_is(world):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    client = world.firestore()
    stored = client.rows[path('conversations', 'kept')]
    stored['data_protection_level'] = 'private'
    before = deepcopy(stored)
    world.commit_deletion('gone', client)
    assert client.rows[path('conversations', 'kept')] == before
    assert WAITING_NOTES not in marker(client)


@pytest.mark.parametrize('another_device', [False, True])
async def test_a_transcript_stored_in_parts_names_the_lines_it_cannot_lose(world, another_device):
    """It is not edited here, so the deleted line stays stored. Nobody is shown it, nor a title that can hold it."""
    if another_device:
        two_devices(world, (45, 50, f'and the {SECRET} too'), (51, 95, OWN), title='About the drawings')
        lost = 'mac-45'
    else:
        talk_at_once(world)
        world.cards['kept']['transcript_segments'] += [{**line(12, 20), 'id': 'live-12'}]
        no_room(world)
        lost = 'live-12'
    client = world.firestore()
    stored = client.rows[path('conversations', 'kept')]
    lines, real = stored['transcript_segments'], beside.decode_row
    stored.update(
        transcript_segments={'parts': 2}, apps_results=[{'app_id': 'notes', 'content': 'made from every line'}]
    )

    def decode(uid, snapshot, *, data=None, **kwargs):
        if data and isinstance(data.get('transcript_segments'), dict):
            data['transcript_segments'] = lines
        return real(uid, snapshot, data=data, **kwargs)

    world.monkeypatch.setattr(beside, 'decode_row', decode)
    world.commit_deletion('gone', client)
    apply_field_deletes(client)
    stored = client.rows[path('conversations', 'kept')]
    assert 'apps_results' not in stored
    assert stored['transcript_segments'] == {'parts': 2} and stored['structured']['title'] == ''
    assert named(stored) == [lost]
    world.cards['kept'] = {**stored, 'transcript_segments': lines, 'structured': {'title': f'The {SECRET}'}}
    world.recordings = {rid: client.rows[path('conversations', rid)] for rid in world.recordings}
    for owner in (True, False):
        view = world.view('kept', owner=owner)
        assert not view and not owner or [s['text'] for s in view['transcript_segments']] == [OWN]
        assert not (view.get('structured') or {}).get('title')


@pytest.mark.parametrize(
    'unproven', [{'v3_notes_written': False}, {'summary_covers_through': None}, {'v3_process_pending': True}, None]
)
async def test_only_notes_proven_new_survive_a_second_deletion(world, unproven):
    """``None``: they are; every other row lacks one of the proofs."""
    three(world)
    world.cards['kept']['transcript_segments'].pop()
    world.delete('gone')
    world.notes()
    world.cards['kept'].update(unproven or {})
    world.delete('last')
    assert (OWN in world.shown()[0]) is (unproven is None)


async def test_notes_older_than_an_earlier_deletion_are_not_proven_by_the_next(world):
    """``gone`` was deleted before this step existed, so nothing says the notes were made after it."""
    three(world)
    kept = world.cards['kept']
    kept['transcript_segments'] = kept['transcript_segments'][1:-1]  # neither deletion takes a line
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.delete('gone')
    world.cards['kept'][CLEAN_OF] = ['another']
    world.cards['kept']['structured']['title'] = 'Striped animals'  # retold in words nobody said
    world.delete('last')
    assert world.shown() == ('', '')


async def test_a_first_deletion_proves_no_title_even_when_it_takes_no_line(world):
    beside_each_other(world, 'before', title='Striped animals')
    world.cards['kept']['transcript_segments'].pop(0)
    world.delete('gone')
    assert world.shown() == ('', '') and world.cards['kept']['v3_process_pending']


# ---- a deletion while the notes of a neighbour are being finished --------------------------------------------


@pytest.mark.parametrize('first', [True, False], ids=['first notes', 'later notes'])
@pytest.mark.parametrize('where', ['untouched', 'touched', 'touched, with a line lost'])
@pytest.mark.parametrize('end', ['settle', 'fail'])
async def test_a_pass_whose_notes_a_deletion_took_away_leaves_new_ones_owed(world, stored_notes, where, first, end):
    """The deletion lands after the pass stored its notes, or has given up on them, and before it says so."""
    extra = {'v3_process_pending': True, 'title': f'The {SECRET}'}
    if first:
        extra.update(v3_notes_written=False, summary_covers_through=None)
    if where == 'untouched':
        apart(world, **extra)
    else:
        beside_each_other(world, 'before', shared='lost' in where, **extra)
        if 'lost' not in where:
            world.cards['kept']['transcript_segments'].pop(0)
    client, name = world.firestore(), f'{end}_processing'
    row, real = deepcopy(world.cards['kept']), getattr(writers, name)

    def late(*args, **kwargs):
        client.rows[path('conversations', 'kept')]['structured']['title'] = f'The {SECRET}'  # it had read the title
        world.delete('gone', client=client)
        return real(*args, **kwargs)

    world.monkeypatch.setattr(writers, name, late)
    if end == 'settle':
        with pytest.raises(Conflict):
            stored_notes(client, row)
    else:
        until = datetime.now(timezone.utc) + timedelta(minutes=5)
        client.rows['users', 'u', leases.LEASE_COLLECTION, 'summary-kept'] = {'token': 'token', 'until': until}
        with pytest.raises(Conflict):
            writers.fail_processing(
                'u',
                'kept',
                'token',
                row['sync_content_revision'],
                content_hash=writers.processing_hash(row),
                retryable=True,
                firestore_client=client,
            )
    world.monkeypatch.setattr(writers, name, real)
    apply_field_deletes(client)
    world.reload(client)
    card = world.cards['kept']
    assert card['v3_process_pending'] and not card.get('v3_process_failed') and not world.leaks()
    assert stored_notes(client, deepcopy(card))
    apply_field_deletes(client)
    world.reload(client)
    card = world.cards['kept']
    assert OWN in world.shown()[1] and not card['v3_process_pending'] and card['tile_state'] == 'done'


async def test_a_line_that_runs_past_the_end_into_deleted_time_goes_too(world):
    said = [(0, 50, OWN), (51, 62, f'and the {SECRET} too'), (60, 90, GONE)]
    world.store(
        [recording('live', *said)],
        [
            conversation('gone', 60, 90, [('live', *said[2])]),
            conversation('kept', 0, 55, [('live', *line) for line in said[:2]], claims={'live': [(0, 55)]}),
        ],
    )
    world.delete('gone')
    assert [line['text'] for line in world.cards['kept']['transcript_segments']] == [OWN]
    assert world.shown() == ('', '') and world.cards['kept']['v3_process_pending']
    world.notes()
    assert OWN in world.shown()[1] and not world.leaks()


# ---- the summary of a template ------------------------------------------------------------------------------


@pytest.mark.parametrize('live', ['Lunch', SECRET])
@pytest.mark.parametrize('title, again', [('About kept', False), (f'The {SECRET}', True)])
async def test_an_untouched_neighbour_loses_only_the_texts_that_hold_a_deleted_word(world, title, again, live):
    clean, named = {'app_id': SECRET, 'content': 'Lunch'}, {'app_id': 'b', 'content': f'Lunch and the {SECRET}'}
    apart(world, title=title, apps_results=[clean, named], plugins_results=[named], live_summary={'text': live})
    world.cards['kept']['structured']['action_items'] = deepcopy(TASKS)
    world.delete('gone')
    card = world.cards['kept']
    assert card['apps_results'] == [clean] and not card.get('plugins_results')
    assert card.get('live_summary') == ({'text': live} if live == 'Lunch' else None)
    assert card['structured']['action_items'] == TASKS
    assert bool(card.get('v3_process_pending')) is again and (world.shown() == (title, 'Summary of kept')) is not again


async def test_open_notes_are_refused_when_only_a_repeated_copy_was_removed(world):
    apart(world, title='About kept', live_summary={'text': SECRET})
    client = world.firestore()
    before = deepcopy(world.cards['kept'])
    world.delete('gone', client=client)
    card = world.cards['kept']
    assert card['sync_content_revision'] == before['sync_content_revision']
    assert card['transcript_segments'] == before['transcript_segments']
    assert card[CLEAN_OF] == ['gone'] and not card.get('live_summary')
    until = datetime.now(timezone.utc) + timedelta(minutes=5)
    client.rows['users', 'u', leases.LEASE_COLLECTION, 'summary-kept'] = {'token': 'token', 'until': until}
    with pytest.raises(Conflict, match='summary_source_changed'):
        writers.store_summary(
            'u',
            'kept',
            'token',
            'earlier',
            {'title': SECRET, 'overview': SECRET},
            card['finished_at'],
            firestore_client=client,
        )
    assert client.rows[path('conversations', 'kept')]['structured']['title'] == 'About kept'


async def test_the_open_loops_of_an_untouched_neighbour_are_compared_too(world):
    for said, stays in (('Lunch', True), (f'The {SECRET}', False)):
        apart(world)
        client = world.firestore()
        stored = client.rows[path('conversations', 'kept')]
        stored.update(
            conversations_db._prepare_conversation_for_write(
                {'open_loop_extractions': {'loops': [said]}}, 'u', 'standard'
            )
        )
        world.delete('gone', client=client)
        assert bool(world.cards['kept'].get('open_loop_extractions')) is stays, said


# ---- another device, with no recording in common -------------------------------------------------------------


def two_devices(world, *mac, gone=(0, 50, GONE), title=None, **extra):
    """The phone holds the deleted conversation, the computer the living one."""
    start, end = min(a for a, _, _ in mac), max(b for _, b, _ in mac)
    world.store(
        [recording('live', gone), recording('mac', *mac, device='mac')],
        [
            conversation('gone', *gone[:2], [('live', *gone)]),
            conversation('kept', start, end, [('mac', *line) for line in mac], title=title, **extra),
        ],
    )


@pytest.mark.parametrize(
    'spoken, separate, repeated',
    [
        (
            'The invoice is due on Friday, otherwise the plumber charges extra',
            'The invoice template is wrong',
            'the invoice is due',
        ),
        ('今天天气很好我们去散步', '明天散步去哪里', '天气很好我们去散步'),
    ],
)
async def test_simultaneous_speech_needs_words_in_order(world, spoken, separate, repeated):
    two_devices(world, (1, 5, separate), (7, 12, repeated), (51, 95, OWN), gone=(0, 50, spoken))
    world.delete('gone')
    assert [s['text'] for s in world.cards['kept']['transcript_segments']] == [separate, OWN]
    assert [m['id'] for m in world.recordings['mac'][UNREAD_LINES]] == ['mac-7']


@pytest.mark.parametrize('extra', [[], [(60, 65, 'also send the drawings')]])
async def test_another_device_keeps_its_own_copy(world, extra):
    two_devices(world, (1, 49, GONE), *extra, title='An independent copy')
    client = world.firestore()
    before = deepcopy(client.rows[path('conversations', 'kept')])
    world.delete('gone', client=client)
    assert client.rows[path('conversations', 'kept')] == before
    assert UNREAD_LINES not in world.recordings['mac'] and not world.wakes


async def test_exactly_half_the_words_on_another_device_still_go(world):
    two_devices(world, (1, 4, 'the oak cabinets'), (51, 60, 'our other topic'), gone=(0, 5, 'the oak cabinets'))
    world.delete('gone')
    assert [s['text'] for s in world.cards['kept']['transcript_segments']] == ['our other topic']


async def test_mixed_recordings_lose_only_the_other_devices_echo(world):
    first, second = (0, 15, GONE), (30, 36, f'the {SECRET} costs a fortune')
    own, echo, last = (18, 60, OWN), (30.2, 36.1, second[2]), (61, 80, MORE)
    world.store(
        [recording('live', first, own, second), recording('mac', echo, last, device='mac')],
        [
            conversation('gone', 0, 36, [('live', *first), ('live', *second)], claims={'live': [(0, 15), (30, 36)]}),
            conversation('kept', 18, 80, [('live', *own), ('mac', *echo), ('mac', *last)]),
        ],
    )
    world.delete('gone')
    assert [s['text'] for s in world.cards['kept']['transcript_segments']] == [OWN, MORE]
    assert [m['id'] for m in world.recordings['mac'][UNREAD_LINES]] == ['mac-30.2']
    assert [m['id'] for m in world.recordings['live'][UNREAD_LINES]] == ['live-30']
    assert not world.leaks()


@pytest.mark.parametrize('gap', [0, 1, 419, 420])
async def test_nearby_other_device_checks_notes_only_within_builder_gap(world, monkeypatch, gap):
    monkeypatch.setenv('CONVERSATIONS_V3_STRETCH_COHESION', 'on')
    monkeypatch.setenv('CONVERSATIONS_V3_SILENCE_GAP_SECONDS', '420')
    two_devices(
        world,
        (50 + gap, 52 + gap, 'the cabinet doors'),
        (60 + gap, 95 + gap, OWN),
        gone=(0, 50, f'the cabinet doors and the {SECRET}'),
        title=f'Paint and the {SECRET}',
    )
    before = deepcopy(world.cards['kept']['transcript_segments'])
    world.delete('gone')
    assert world.cards['kept']['transcript_segments'] == before and UNREAD_LINES not in world.recordings['mac']
    assert (world.shown() == ('', '')) is (gap < 420)


async def test_a_line_that_another_device_heard_of_the_deleted_conversation_goes(world):
    two_devices(world, (45, 50, f'and the {SECRET} too'), (51, 95, OWN), title=f'The {SECRET}')
    world.delete('gone')
    card = world.cards['kept']
    assert world.shown() == ('', '') and not world.leaks() and card['v3_process_pending']
    assert [line['text'] for line in card['transcript_segments']] == [OWN]
    assert [mark['id'] for mark in world.recordings['mac'][UNREAD_LINES]] == ['mac-45']
    assert SECRET not in json.dumps(world.recordings['mac'][UNREAD_LINES], default=str)
    for _ in range(2):
        await world.build()
        world.notes()
        assert OWN in world.shown()[1] and not world.leaks()


async def test_a_separate_conversation_at_the_same_time_keeps_everything(world):
    two_devices(world, (10, 40, MORE), (41, 44, 'yes'), (51, 95, OWN))
    client = world.firestore()
    before = deepcopy(client.rows[path('conversations', 'kept')])
    world.delete('gone', client=client)
    assert client.rows[path('conversations', 'kept')] == before and not world.wakes
    assert UNREAD_LINES not in world.recordings['mac']


async def test_a_line_right_after_the_deletion_on_the_same_recording_stays(world):
    said = [(0, 50, GONE), (51, 54, f'the {SECRET}'), (60, 95, OWN)]
    world.store(
        [recording('live', *said)],
        [
            conversation('gone', 0, 50, [('live', *said[0])]),
            conversation('kept', 51, 95, [('live', *line) for line in said[1:]], title=f'The {SECRET}'),
        ],
    )
    world.delete('gone')
    assert len(world.cards['kept']['transcript_segments']) == 2 and world.shown()[0] == f'The {SECRET}'


async def test_a_title_from_another_device_is_compared_without_a_common_line(world):
    two_devices(world, (10, 40, MORE), (51, 95, OWN), title=f'Paint and the {SECRET}')
    world.delete('gone')
    assert world.shown() == ('', '') and len(world.cards['kept']['transcript_segments']) == 2


@pytest.mark.parametrize(
    'start, end, text, own',
    [
        (54, 56, f'the {SECRET}', False),  # the clocks of two devices differ a little
        (30, 40, f'the {SECRET} garden', False),  # one word heard differently
        (58, 62, f'the {SECRET}', True),
        (49, 70, f'the {SECRET}', True),  # it only began while the deleted one was still going
        (30, 40, f'the {SECRET}, synthetic paint and garden colours', True),  # most of it is something else
    ],
)
async def test_only_the_same_words_at_the_same_time_are_one_line(world, start, end, text, own):
    two_devices(world, (40, 44, MORE), (start, end, text), (211, 240, OWN))
    world.delete('gone')
    assert (text in [line['text'] for line in world.cards['kept']['transcript_segments']]) is own


async def test_a_line_without_room_for_its_mark_still_goes_and_is_counted(world, fallbacks):
    earlier = {'conversation_id': 'earlier', 'start': at(60), 'end': at(61)}
    lines = (45, 50, f'and the {SECRET} too'), (51, 95, OWN)
    two_devices(world, *lines, title=f'The {SECRET}', **{UNMARKED: [earlier]})
    world.monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    client = world.firestore()
    world.delete('gone', client=client)
    assert not world.leaks() and fallbacks == ['hidden'] and world.indexed == ['kept']
    first, mark = world.cards['kept'][UNMARKED]
    assert first == earlier and mark.pop('text') and SECRET not in str(mark)
    assert mark == {'conversation_id': 'gone', 'ids': ['mac-45'], 'start': at(45), 'end': at(50)}
    assert UNCHECKED not in marker(client), 'without the words another look finds nothing'


def test_a_second_look_names_no_line_twice():
    first, second = ({'conversation_id': 'gone', 'ids': [key], 'start': at(1), 'end': at(2)} for key in 'ab')
    assert beside._once([first, second, dict(first)]) == [first, second]


async def test_a_line_without_room_is_woken_when_the_deletion_ended_first(world):
    two_devices(world, (45, 50, f'and the {SECRET} too'), (51, 95, OWN), title=f'The {SECRET}')
    world.monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    client, late = world.firestore(), []
    with world.monkeypatch.context() as patch:
        patch.setattr(beside, '_go_on', lambda work, wait: late.append(work) or True)
        world.commit_deletion('gone', client)
    world.erase('gone', client)
    assert not world.wakes
    late[0]()
    assert world.wakes == ['beside_deletion']


@pytest.mark.parametrize('looks', [0, 1, 5])
async def test_a_line_without_a_mark_stays_out_of_every_later_build(world, looks):
    two_devices(world, (45, 50, f'and the {SECRET} too'), (51, 95, OWN), title=f'The {SECRET}')
    world.monkeypatch.setattr('database.conversation_headroom.needs_space', lambda row, *_: UNREAD_LINES in row)
    client = world.firestore()
    world.delete('gone', client=client)
    beside.wake_neighbours('u', ['gone'], firestore_client=client, last=True)
    apply_field_deletes(client)
    world.reload(client)
    for _ in range(looks):
        world.notes()
        world.recordings['mac']['v3_pending'] = True
        await world.build()
        world.cards['kept']['v3_process_pending'] = True
    world.notes()
    assert not world.leaks()
    assert OWN in [line['text'] for line in world.view('kept')['transcript_segments']]


async def test_a_nearly_full_recording_is_marked_by_id_alone(world, fallbacks):
    two_devices(world, (45, 50, f'and the {SECRET} too'), (51, 95, OWN), title=f'The {SECRET}')
    asked = []

    def full(row, name, reserve):
        asked.append(reserve)
        return any(mark.get('text') for mark in row.get(UNREAD_LINES) or [])

    world.monkeypatch.setattr('database.conversation_headroom.needs_space', full)
    world.delete('gone')
    assert world.recordings['mac'][UNREAD_LINES] == [{'id': 'mac-45'}] and set(asked) == {RESERVE} and not fallbacks
    world.notes()
    world.recordings['mac']['v3_pending'] = True
    await world.build()
    assert OWN in world.shown()[1] and not world.leaks()


async def test_more_conversations_at_one_time_than_are_read_stay_unchecked(world, fallbacks):
    """Some may be missing from the answer, so the marker keeps the whole check until a pass has read them all."""
    apart(world, title=f'The {SECRET}')
    client = world.firestore()
    with world.monkeypatch.context() as full:
        full.setattr(store, 'overlapping', lambda *a, **kw: None)
        world.delete('gone', client=client)
        assert fallbacks == ['hidden'] and world.shown() == ('', '')
        assert 'left' not in marker(client)[UNCHECKED]
        later(client)
        assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is False
        assert 'left' not in marker(client)[UNCHECKED]
    late = conversation('late', 60, 95, [('mac', 60, 95, MORE)], title=f'The {SECRET}')
    client.rows[path('conversations', 'late')] = late
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
    apply_field_deletes(client)
    assert UNCHECKED not in marker(client)
    assert SECRET not in json.dumps(client.rows[path('conversations', 'late')]['structured'])


# ---- scripts that write vowels as marks ----------------------------------------------------------------------


@pytest.mark.parametrize(
    'word, said',
    [
        ('परीक्षा', 'अस्पताल में परीक्षा'),
        ('পরীক্ষা', 'হাসপাতালে পরীক্ষা'),
        ('பரிசோதனை', 'மருத்துவமனை பரிசோதனை'),
        ('ผลตรวจ', 'โรงพยาบาล ผลตรวจ'),
        ('مستشفى شكرا', 'شكراً'),
        ('סרטן', 'הוא אמר סַרְטָן'),
        ('больница', 'сегодня больница'),
    ],
    ids=['Hindi', 'Bengali', 'Tamil', 'Thai', 'Arabic', 'Hebrew', 'Russian'],
)
async def test_a_deleted_word_is_found_in_every_script(world, word, said):
    apart(world, title=word)
    world.cards['gone']['transcript_segments'][0]['text'] = said
    world.recordings['live']['transcript_segments'][0]['text'] = said
    world.delete('gone')
    assert world.shown() == ('', '') and world.cards['kept']['v3_process_pending']


# ---- which words count --------------------------------------------------------------------------------------

BUDGET = 'We are over budget by ten thousand. Can marketing wait until March? The vendor sent the invoice twice.'
SCHOOL = 'Her teacher says she reads well. The class goes to the museum in April and needs a form signed by both of us.'


@pytest.mark.parametrize(
    'title, overview, again',
    [
        # the usual words of any notes, one of them in the notes of the deleted conversation too
        ('Parent teacher update', 'The family reviewed school progress and agreed on next steps for the week.', False),
        ('Parent teacher update', 'The speakers focused on the plan and the timeline for the trip.', False),
        # named after the deleted conversation: by a word it said, in another form, or by two words of its notes
        ('Vendors and the museum trip', 'About the class.', True),
        ('Marketing budgets', 'About the class.', True),
        ('Quarterly spending review', 'About the class.', True),
    ],
)
async def test_everyday_words_leave_an_untouched_neighbour_alone(world, title, overview, again):
    apart(world, title=title)
    world.cards['kept']['structured']['overview'] = overview
    for cid, line, text in (('gone', 0, BUDGET), ('kept', 1, SCHOOL)):
        world.cards[cid]['transcript_segments'][0]['text'] = text
        world.recordings['live']['transcript_segments'][line]['text'] = text
    world.cards['gone']['structured'].update(
        title='Quarterly spending', overview='The team reviewed the timeline and agreed on next steps this week.'
    )
    world.delete('gone')
    assert (world.shown() == ('', '')) is again


# ---- what a deletion had no time for -------------------------------------------------------------------------


def crowd(world, size=4):
    """One recording: the deleted conversation, then ``size`` others, each named after it."""
    said = [(100 * n, 100 * n + 50, GONE if n == 0 else f'{OWN} {n}') for n in range(size + 1)]
    names = ['gone', *(f'kept{n}' for n in range(1, size + 1))]
    world.store(
        [recording('live', *said)],
        [conversation(cid, *line[:2], [('live', *line)], title=f'The {SECRET}') for cid, line in zip(names, said)],
    )
    return names[1:]


def stop_after(world, count):
    """The step dies on its way, like a process that ends."""
    real, seen = beside._clean, []

    def clean(tx, uid, ref, *args):
        seen.append(ref.id)
        if len(seen) > count:
            raise SystemExit
        return real(tx, uid, ref, *args)

    patch = pytest.MonkeyPatch()
    patch.setattr(beside, '_clean', clean)
    return patch


def later(client):
    """The marker of a deletion whose request is long over."""
    apply_field_deletes(client)
    marker(client)[UNCHECKED]['until'] = datetime.now(timezone.utc) - timedelta(seconds=1)


@pytest.mark.parametrize('attempt', [1, jobs.NEIGHBOUR_ATTEMPTS])
async def test_last_purge_retries_a_failed_wake_before_closing(monkeypatch, owner, tombstone_db, armed, attempt):
    owner.plane()
    mark = tombstone_db.docs[f'users/{UID}/deleted_conversations/c1']
    mark[WAITING_NOTES] = ['kept']
    key = f'{jobs.COLLECTION}/{armed}'
    tombstone_db.docs[key].update(post_window=True, generation=1, attempts=attempt)
    monkeypatch.setattr(jobs, 'owner_rows', lambda uid, *, firestore_client: [])
    wake = Mock(side_effect=[False, True])
    with monkeypatch.context() as busy:
        busy.setattr(beside, 'wake_neighbours', wake)
        if attempt == jobs.NEIGHBOUR_ATTEMPTS:
            assert jobs.run_job(armed, 1) == 'purged'
            assert key not in tombstone_db.docs and wake.call_count == 1
            return
        with pytest.raises(RuntimeError, match='still waiting'):
            jobs.run_job(armed, 1)
        assert tombstone_db.docs[key]['last_outcome'] == 'failed' and mark[WAITING_NOTES] == ['kept']
        tombstone_db.docs[key].update(generation=2, attempts=2)
        assert jobs.run_job(armed, 2) == 'purged'
    assert key not in tombstone_db.docs and wake.call_count == 2
    assert all(call.kwargs['last'] is True for call in wake.call_args_list)


async def test_neighbours_the_request_did_not_reach_are_finished_by_the_purge(world):
    names, client = crowd(world), world.firestore()
    patch = stop_after(world, 1)
    with pytest.raises(SystemExit):
        world.commit_deletion('gone', client)
    patch.undo()
    world.gone.add('gone')
    left = marker(client)[UNCHECKED]
    assert left['left'] == names and left['recordings'] == ['live'] and SECRET not in json.dumps(left, default=str)
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is None, 'the request may be at work'
    later(client)
    first = deepcopy(client.rows[path('conversations', names[0])])
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
    assert client.rows[path('conversations', names[0])] == first, 'once'
    world.erase('gone', client)
    world.reload(client)
    world.cards.pop('gone')
    assert UNCHECKED not in marker(client) and WAITING_NOTES not in marker(client) and world.wakes
    assert all(world.shown(cid) == ('', '') and world.cards[cid]['v3_process_pending'] for cid in names)
    world.notes()
    assert all(OWN in world.shown(cid)[1] for cid in names) and not world.leaks()


async def test_the_purge_leaves_those_alone_that_the_request_found_clean(world):
    names, client = crowd(world, 2), world.firestore()
    client.rows[path('conversations', names[0])]['structured']['title'] = 'About lunch'
    patch = stop_after(world, 0)
    with pytest.raises(SystemExit):
        world.commit_deletion('gone', client)
    patch.undo()
    later(client)
    assert marker(client)[UNCHECKED]['left'] == names[1:]
    before = deepcopy(client.rows[path('conversations', names[0])])
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
    assert client.rows[path('conversations', names[0])] == before


async def test_a_list_that_cannot_be_read_is_not_done(world, fallbacks):
    apart(world)
    client = world.firestore()
    with pytest.MonkeyPatch().context() as patch:
        patch.setattr(beside, '_concerned', lambda *a: 1 / 0)
        world.commit_deletion('gone', client)
        later(client)
        assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is False
    assert marker(client)[UNCHECKED] and fallbacks == ['hidden', 'hidden']


async def test_the_obligation_is_part_of_the_commit_of_the_deletion(world):
    apart(world)
    client = world.firestore()
    with pytest.MonkeyPatch().context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.commit_deletion('gone', client)
        first = deepcopy(marker(client)[UNCHECKED])
        del marker(client)[UNCHECKED]
        world.commit_deletion('gone', client)  # a retried deletion keeps the marker, and owes the look again
    assert first['recordings'] == ['live'] == marker(client)[UNCHECKED]['recordings']
    assert (first['start'], first['end']) == (at(0), at(50)) and first['until'] > datetime.now(timezone.utc)
    world.commit_deletion('gone', client)
    apply_field_deletes(client)
    assert UNCHECKED not in marker(client)


@pytest.mark.parametrize('first, again, left', [(False, True, True), (True, False, True), (False, False, False)])
async def test_a_retried_deletion_owes_the_look_and_the_voice_samples(world, first, again, left):
    apart(world)
    client = world.firestore()
    with pytest.MonkeyPatch().context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.commit_deletion('gone', client, voices=first)
        del marker(client)[UNCHECKED]
        world.commit_deletion('gone', client, voices=again)
    assert marker(client)[UNCHECKED]['recordings'] == ['live']
    assert marker(client).get(conversation_tombstones.ERASES_VOICE_SAMPLES, False) is left


@pytest.mark.parametrize('why', ['error', 'hold'])
async def test_a_neighbour_that_could_not_be_cleaned_stays_on_the_list(world, why):
    names, client = crowd(world, 2), world.firestore()
    hold = (legal_holds.LEGAL_HOLDS_COLLECTION, 'u')
    with pytest.MonkeyPatch().context() as patch:
        if why == 'error':
            patch.setattr(beside, '_rewrite', lambda *a: 1 / 0)
        else:
            real = beside.clean_neighbours
            patch.setattr(beside, 'clean_neighbours', lambda *a: (client.rows.update({hold: HOLD}), real(*a)))
        world.commit_deletion('gone', client)
        later(client)
        assert marker(client)[UNCHECKED]['left'] == names
        assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is False
    client.rows.pop(hold, None)
    later(client)
    assert beside.finish_neighbours('u', ['gone'], firestore_client=client) is True
    apply_field_deletes(client)
    assert UNCHECKED not in marker(client)


async def test_without_the_deleted_words_nothing_of_the_old_notes_is_trusted(world):
    apart(world, title='Lunch', apps_results=[{'app_id': 'a', 'content': 'Lunch'}])
    client = world.firestore()
    with pytest.MonkeyPatch().context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.delete('gone', client=client)
    later(client)
    assert beside.finish_neighbours('u', ['gone', 'never deleted'], firestore_client=client) is True
    beside.wake_neighbours('u', ['gone'], firestore_client=client)
    apply_field_deletes(client)
    world.reload(client)
    assert world.shown() == ('', '') and not world.cards['kept'].get('apps_results')
    assert world.wakes == ['beside_deletion'] and world.cards['kept']['tile_state'] == 'writing'


# ---- the reader ---------------------------------------------------------------------------------------------


async def test_the_reader_shows_no_other_field_of_the_notes(world):
    beside_each_other(world, 'before')
    world.delete('gone')
    world.notes()
    world.cards['kept']['structured'].update(emoji='x', category='work', action_items=TASKS, events=[{'title': 'x'}])
    shown = world.view('kept')['structured']
    assert set(shown) == {'title', 'overview', 'sections', 'emoji', 'category'}


async def test_the_reader_waits_for_the_step_even_when_every_line_may_be_shown(world):
    gone, mac = (30, 50, GONE), [(0, 20, MORE), (60, 90, OWN)]
    world.store(
        [recording('live', gone, (91, 95, OWN)), recording('mac', *mac, device='mac')],
        [
            conversation('gone', 30, 50, [('live', *gone)]),
            conversation('kept', 0, 95, [*(('mac', *line) for line in mac), ('live', 91, 95, OWN)], title=SECRET),
        ],
    )
    world.recordings['mac']['claims'] = [{'conversation_id': 'kept', 'start': at(0), 'end': at(95)}]
    with pytest.MonkeyPatch().context() as patch:
        patch.setattr(beside, 'clean_neighbours', lambda *a: None)
        world.delete('gone')
    assert len(world.view('kept')['transcript_segments']) == 3 and world.shown() == ('', '')
    world.cards['kept'][CLEAN_OF] = ['gone']
    assert world.shown()[0] == SECRET, 'only the mark was missing'


async def test_the_reader_withholds_the_notes_when_a_source_is_blocked(world):
    beside_each_other(world, 'before')
    world.delete('gone')
    world.notes()
    assert OWN in world.shown()[1]
    world.recordings['mac']['v3_audio_purge_pending'] = True
    # Its time then counts as deleted; named as clean, only the block itself is left to withhold the notes.
    world.recordings['mac'].update(started_at=at(200), finished_at=at(210))
    assert world.shown() == ('', '')
