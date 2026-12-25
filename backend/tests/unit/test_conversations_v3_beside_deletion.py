"""A person deletes one conversation: what the living ones beside it keep, lose and write again.

The real ``release_claims``, then real builder passes. The outline and the notes are played by models that repeat a
deleted word whenever they can read it, so a word that is still readable anywhere shows up in a title or summary.
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import logging
from types import SimpleNamespace

from google.cloud import firestore
import pytest

from database import conversation_tombstones, conversations as conversations_db, conversations_v3 as store
from database import conversations_v3_leases as leases
from database.conversations_v3_fence import ProcessingPersistenceFenced
from database import conversations_v3_beside_deletion as beside
from database.conversation_disclosure import CLEAN_OF
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore, StrictFirestoreSnapshot
from tests.unit.test_conversations_v3_review import builder  # noqa: F401
from models.structured import Structured
from utils.conversations import media_disclosure, process_conversation
from utils.conversations.typesense_index import build_conversation_index_document
from utils.conversations.v3 import service, triggers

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
        'structured': {'title': title or f'About {cid}', 'overview': f'Summary of {cid}', 'emoji': '💬'},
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


def path(collection, cid):
    return 'users', 'u', collection, cid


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
        self.cards = {cid: decoded(cid) for cid in self.cards}

    def delete(self, cid, *, row=None, client=None):
        """The person deletes a conversation: intent, the release of its claims, and the row is gone."""
        self.gone.add(cid)
        client = client or self.firestore()
        client.rows[path('deleted_conversations', cid)] = {'conversation_id': cid}
        store.release_claims('u', row or self.cards[cid], firestore_client=client)
        self.reload(client)
        return self.cards.pop(cid, None)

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
        for card in self.cards.values():
            if not card.get('v3_process_pending'):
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


@pytest.fixture
def world(builder, monkeypatch):  # noqa: F811
    def outline(uid, prompt):
        said = SECRET if SECRET in str(prompt) else 'nothing deleted'
        return json.dumps(
            {'conversations': [{'first_line': 1, 'title': f'About {said}', 'line': said, 'kind': 'conversation'}]}
        )

    monkeypatch.setattr(service.models, 'outline', outline)
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', None, raising=False)
    made = World(builder[0], monkeypatch)
    monkeypatch.setattr(triggers, 'enqueue', lambda uid, *, source, **kw: made.wakes.append(source))
    monkeypatch.setattr(
        beside.conversations, 'sync_conversation_search_index_public', lambda uid, cid: made.indexed.append(cid)
    )
    return made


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
async def test_a_neighbour_the_deletion_does_not_reach_is_not_written_at_all(world, before):
    apart(world, before=before)
    client = world.firestore()
    before = deepcopy(client.rows[path('conversations', 'kept')])
    world.delete('gone', client=client)
    assert client.rows[path('conversations', 'kept')] == before
    assert world.shown() == ('About kept', 'Summary of kept') and not world.wakes
    await world.build()
    assert world.shown() == ('About kept', 'Summary of kept') and not world.leaks()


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
    results = []

    def model(uid, language, conversation, *, persistence_observer, **_kwargs):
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
    monkeypatch.setattr(conversations_db, 'invalidate_people_stats_cache', lambda *_: None)
    monkeypatch.setattr(conversations_db, '_sync_conversation_search_index', lambda *_: None)
    monkeypatch.setattr(service.summary_wake, 'publish', lambda *_: None)

    def run(client, row):
        monkeypatch.setattr(conversations_db, 'db', client)
        monkeypatch.setattr(store, 'get_firestore_client', lambda: client)
        until = datetime.now(timezone.utc) + timedelta(minutes=5)
        client.rows['users', 'u', leases.LEASE_COLLECTION, 'summary-kept'] = {'token': 'token', 'until': until}
        service._process('u', row, 'token')
        return results[-1]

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


async def test_notes_made_from_the_old_transcript_are_not_stored(world, stored_notes):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}', v3_process_pending=True)
    old, client = deepcopy(world.cards['kept']), world.firestore()
    world.delete('gone', client=client)
    with pytest.raises(ProcessingPersistenceFenced):
        stored_notes(client, old)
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


async def test_repeating_a_deletion_changes_nothing(world):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    row = world.delete('gone')
    world.notes()
    before = deepcopy((world.cards, world.recordings, world.wakes))
    world.delete('gone', row=row)
    assert (world.cards, world.recordings, world.wakes) == before


async def test_a_deletion_from_before_this_step_is_cleaned_when_it_is_repeated(world):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    with world.monkeypatch.context() as patch:
        patch.setattr(store, 'clean_neighbours', lambda *a: None)
        row = world.delete('gone')
    assert world.shown() == ('', ''), 'what production shows today'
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
    assert {cid: client.rows[path('conversations', cid)] for cid in stored} == stored
    assert world.shown() == ('', '') and not world.wakes


# ---- what stays hidden --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    'extra',
    [{'is_locked': True}, {'backfilled': True}, {'finalization_engine': 'go', 'finalization_owner_epoch': 1}],
)
async def test_a_neighbour_this_step_may_not_write_stays_hidden(world, extra):
    beside_each_other(world, 'before', title=f'The {SECRET}', **extra)
    world.delete('gone')
    assert world.shown() == ('', '') and world.cards['kept']['structured']['title'] == f'The {SECRET}'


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
        patch.setattr(store, 'clean_neighbours', lambda *a: None)
        world.delete('last')
    assert world.shown() == ('', '')


async def test_the_reader_hides_a_card_with_a_line_in_deleted_time(world):
    beside_each_other(world, 'before', shared=True, title=f'The {SECRET}')
    world.cards['kept'][CLEAN_OF] = ['gone']
    world.delete('gone')
    assert world.shown() == ('', '')
