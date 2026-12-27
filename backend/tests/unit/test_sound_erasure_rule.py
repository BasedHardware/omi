"""When the original of an upload that several conversations share may be erased. All data is made up."""

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from google.api_core.exceptions import NotFound, ServiceUnavailable

from database import archive_links, sound_erasure_rule as rule
from database.account_deletion_marker import account_deletion_blocks_user_work
from database.legal_holds import LEGAL_HOLD_SCHEMA_VERSION
from database.sound_erasure_rule import MAY_GO, MUST_STAY, UNKNOWN
from tests.unit.fixtures.strict_firestore_transaction import (
    StrictFirestore,
    StrictFirestoreDocument,
    StrictFirestoreSnapshot,
)
from utils.other import storage

START = datetime(2026, 12, 26, 9, tzinfo=timezone.utc)
MARK = {'deleted_at': START, 'erases_voice_samples': True}
PATH = 'raw-mobile-batch/u/audio.bin/abc.bin'


def at(seconds):
    return START + timedelta(seconds=seconds)


def line(start, end, text='words'):
    return {'start': start, 'end': end, 'text': text, 'speaker': 'SPEAKER_00', 'is_user': False}


def cut(conversation_id, start, end):
    return {'conversation_id': conversation_id, 'start': at(start), 'end': at(end)}


class World:
    """An original with words of ``old``, which is gone, and of the recording ``rec``. The owner deleted ``old`` and both
    conversations that were made of the recording, so the file may go."""

    def __init__(self):
        self.file = SimpleNamespace(
            name=PATH,
            metadata={'conversation_id': 'old', 'final_conversation_ids': '["old", "rec"]'},
            generation=17,
            metageneration=3,
            temporary_hold=None,
            event_based_hold=None,
            retention_expiration_time=None,
            reload=lambda **_: None,
        )
        self.recording = {
            'recording': True,
            'status': 'completed',
            'started_at': START,
            'claims': [],
            'deleted_spans': [cut('first', 0, 60), cut('second', 60, 120)],
            'transcript_segments': [line(1, 20), line(50, 70), line(100, 120)],
        }
        self.marks = {cid: dict(MARK, conversation_id=cid) for cid in ('old', 'first', 'second')}
        self.conversations = {'rec': self.recording}
        self.rest = {}
        self.by_hand = {}

    def client(self):
        rows = {('users', 'u', 'conversations', cid): row for cid, row in self.conversations.items()}
        rows |= {('users', 'u', 'deleted_conversations', cid): mark for cid, mark in self.marks.items()}
        return StrictFirestore(rows | self.rest)


@pytest.fixture
def world(monkeypatch):
    made = World()
    monkeypatch.setattr(StrictFirestoreSnapshot, 'update_time', START, raising=False)
    monkeypatch.setattr(archive_links, 'manual_target', lambda client, uid, cid, tx: made.by_hand.get(cid))
    monkeypatch.setattr(
        archive_links,
        'waits_for',
        lambda client, path: any(path in row.get('paths', []) for row in client.rows.values()),
    )
    return made


def ask(world):
    """The rule only reads."""
    client = world.client()
    before = deepcopy(client.rows)
    answer = rule.original(client, 'u', world.file)
    assert client.rows == before and not client.transactions
    assert (answer.generation, answer.metageneration) == ((17, 3) if answer.verdict == MAY_GO else (None, None))
    return answer[:2]


def test_it_may_go_when_every_conversation_was_deleted(world):
    assert ask(world) == (MAY_GO, 'all_deleted')


def meta(**fields):
    return lambda w: w.file.metadata.update(fields)


def rec(**fields):
    return lambda w: w.recording.update(fields)


def also(link):
    """One more conversation got words of the file."""
    return lambda w: w.file.metadata.update(final_conversation_ids=json.dumps(['old', 'rec', link]))


def do(*changes):
    return lambda w: [change(w) for change in changes]


LIVES = {'status': 'completed'}
NEEDED = {
    'one lives': (do(also('other'), lambda w: w.conversations.update(other=LIVES)), 'conversation_lives'),
    'one lives, by the older list': (
        do(meta(conversation_ids='["other"]'), lambda w: w.conversations.update(other=LIVES)),
        'conversation_lives',
    ),
    'the one it was sent to lives': (
        do(meta(conversation_id='other'), lambda w: w.conversations.update(other=LIVES)),
        'conversation_lives',
    ),
    'one lives, and another one is unknown': (
        do(
            meta(final_conversation_ids='["a lost one", "old", "other"]'),
            lambda w: w.conversations.update(other=LIVES),
        ),
        'conversation_lives',
    ),
    'merged into one that lives': (
        do(
            also('joined'),
            lambda w: w.conversations.update(joined={'deleted': True, 'sync_merged_into': 'other'}, other=LIVES),
        ),
        'conversation_lives',
    ),
    'merged by hand into one that lives': (
        do(also('joined'), lambda w: (w.by_hand.update(joined='other'), w.conversations.update(other=LIVES))),
        'conversation_lives',
    ),
    'the recording shows a conversation': (
        rec(claims=[{'conversation_id': 'card', 'start': at(200), 'end': at(260)}]),
        'conversation_lives',
    ),
    'the recording waits for the builder': (rec(v3_pending=True), 'recording_unfinished'),
    'the recording can be moved back': (rec(v3_backfill_run='run'), 'recording_unfinished'),
    'the recording still runs': (rec(status='in_progress'), 'recording_unfinished'),
    'words outside the deleted time': (
        lambda w: w.recording['transcript_segments'].append(line(130, 140)),
        'words_left',
    ),
    'words across its edge': (lambda w: w.recording['transcript_segments'].append(line(119, 121)), 'words_left'),
    'words in a hole of it': (rec(deleted_spans=[cut('first', 0, 60), cut('second', 61, 120)]), 'words_left'),
    'words without a time': (rec(started_at=None), 'words_left'),
    'an upload with it waits': (
        lambda w: w.rest.update({('sync_archive_links', 'x'): {'paths': ['another', PATH]}}),
        'upload_unfinished',
    ),
    'a legal hold': (
        lambda w: w.rest.update(
            {('legal_holds', 'u'): {'schema_version': LEGAL_HOLD_SCHEMA_VERSION, 'issuer': 'admin', 'active': True}}
        ),
        'legal_hold',
    ),
    'a deletion that a hold put off': (lambda w: w.marks['second'].update(legal_hold_deferred=True), 'legal_hold'),
    'the account is being deleted': (
        lambda w: w.rest.update({('account_deletions', 'u'): {'wipe_status': 'running'}}),
        'account_deleting',
    ),
    'a hold on the file': (lambda w: setattr(w.file, 'temporary_hold', True), 'file_held'),
    'an event hold on the file': (lambda w: setattr(w.file, 'event_based_hold', True), 'file_held'),
    'a retention of the file': (
        lambda w: setattr(w.file, 'retention_expiration_time', datetime.now(timezone.utc) + timedelta(days=1)),
        'file_held',
    ),
}


@pytest.mark.parametrize('change, reason', NEEDED.values(), ids=NEEDED.keys())
def test_it_stays_when_something_needs_it(world, change, reason):
    change(world)
    assert ask(world) == (MUST_STAY, reason)


NOT_PROVEN = {
    'no mark': (lambda w: w.marks.pop('old'), 'no_mark'),
    'hidden without a mark': (
        lambda w: (w.marks.pop('old'), w.conversations.update(old={'deleted': True})),
        'no_mark',
    ),
    'a merge removed it': (lambda w: w.marks['old'].update(kept_by_merge=True), 'no_mark'),
    'a merge left the mark': (lambda w: w.marks['old'].update(sync_merged_into='lost'), 'no_mark'),
    'no person deleted it': (lambda w: w.marks['old'].update(erases_voice_samples=False), 'mark_incomplete'),
    'a mark from before 25 December': (lambda w: w.marks['old'].pop('erases_voice_samples'), 'mark_incomplete'),
    'a mark without its time': (lambda w: w.marks['old'].update(deleted_at=None), 'mark_incomplete'),
    'no mark of a conversation of the recording': (lambda w: w.marks.pop('second'), 'no_mark'),
    'no person deleted that one': (
        lambda w: w.marks['second'].update(erases_voice_samples=False),
        'mark_incomplete',
    ),
    'a cut that names nobody': (lambda w: w.recording['deleted_spans'][0].pop('conversation_id'), 'no_mark'),
    'nothing of the recording was deleted': (rec(deleted_spans=[], transcript_segments=[]), 'no_mark'),
    'a cut without its end': (lambda w: w.recording['deleted_spans'][0].pop('end'), 'read_failed'),
    'text that cannot be decoded': (rec(transcript_segments='x', transcript_segments_compressed=True), 'read_failed'),
    'a circle of merges': (
        do(also('joined'), lambda w: w.conversations.update(joined={'sync_merged_into': 'joined'})),
        'merge_unresolved',
    ),
    'no final links': (lambda w: w.file.metadata.pop('final_conversation_ids'), 'no_final_links'),
    'links may be missing': (meta(final_conversation_ids_uncertain='incomplete'), 'links_incomplete'),
    'links of an older result': (meta(final_conversation_ids_uncertain='legacy'), 'links_incomplete'),
    'pieces of it went to Go': (meta(late_rollover_pieces='["p"]'), 'late_pieces'),
    'final links that are no list': (meta(final_conversation_ids='"old"'), 'links_unreadable'),
    'final links that are no text': (meta(final_conversation_ids='['), 'links_unreadable'),
    'links that are no list': (meta(conversation_ids='{"old": 1}'), 'links_unreadable'),
    'a link that is no ID': (meta(conversation_ids='[1]'), 'links_unreadable'),
    'no link at all': (meta(conversation_id='unknown', final_conversation_ids='[]'), 'no_links'),
    'a file of somebody else': (lambda w: setattr(w.file, 'name', PATH.replace('/u/', '/v/')), 'no_original'),
    'a hold that cannot be read': (lambda w: w.rest.update({('legal_holds', 'u'): {'active': 'yes'}}), 'read_failed'),
}


@pytest.mark.parametrize('change, reason', NOT_PROVEN.values(), ids=NOT_PROVEN.keys())
def test_it_stays_when_the_proof_is_missing(world, change, reason):
    change(world)
    assert ask(world) == (UNKNOWN, reason)


STILL_PROVEN = {
    'one of several, all of them listed': meta(final_conversation_ids_uncertain='true'),
    'sent to more than one': meta(conversation_id='multiple', conversation_ids='["old", "rec"]'),
    'merged into one that was deleted': do(
        also('joined'), lambda w: w.conversations.update(joined={'deleted': True, 'sync_merged_into': 'old'})
    ),
    'merged by hand into one that was deleted': do(also('joined'), lambda w: w.by_hand.update(joined='old')),
    'merged by hand, and the merge left a mark': do(
        also('joined'),
        lambda w: (w.by_hand.update(joined='old'), w.marks.update(joined={'kept_by_merge': True})),
    ),
    'a deleted time inside another one': lambda w: w.recording['deleted_spans'].append(cut('first', 5, 10)),
    'the recording is erased already': lambda w: (
        w.recording.update(deleted=True, v3_audio_erased=True, transcript_segments=[]),
        w.marks.update(rec={'conversation_id': 'rec', 'deleted_at': START}),
    ),
    'silence outside the deleted time': lambda w: w.recording['transcript_segments'].append(line(130, 140, ' ')),
    'a retention that is over': lambda w: setattr(w.file, 'retention_expiration_time', START - timedelta(days=99)),
    'an owner who kept the account': lambda w: w.rest.update(
        {('account_deletions', 'u'): {'wipe_status': 'cancelled'}}
    ),
    'an upload with another file waits': lambda w: w.rest.update({('sync_archive_links', 'x'): {'paths': ['another']}}),
}


@pytest.mark.parametrize('change', STILL_PROVEN.values(), ids=STILL_PROVEN.keys())
def test_it_may_go_all_the_same(world, change):
    change(world)
    assert ask(world) == (MAY_GO, 'all_deleted')


def test_a_read_that_fails_is_never_a_yes(world, monkeypatch):
    """Each read of the answer fails once."""
    read, count = StrictFirestoreDocument.get, []

    def get(self, *args, **kwargs):
        count.append(1)
        if len(count) == fails:
            raise ServiceUnavailable('down')
        return read(self, *args, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    fails = 0
    assert ask(world) == (MAY_GO, 'all_deleted')
    reads = len(count)
    assert reads >= 8
    for fails in range(1, reads + 1):
        count.clear()
        assert ask(world) == (UNKNOWN, 'read_failed')


@pytest.mark.parametrize('error, reason', [(NotFound('x'), 'gone'), (ServiceUnavailable('x'), 'read_failed')])
def test_a_file_that_cannot_be_read(world, error, reason):
    """Also the second time, when the first run erased it and broke off before it said so."""

    def reload(**_):
        raise error

    world.file.reload = reload
    assert ask(world) == (UNKNOWN, reason)


def test_the_answer_is_for_the_version_that_was_read(world):
    """Links that arrive between the list and the erasure change the answer, and the version with it."""
    client = world.client()
    assert rule.original(client, 'u', world.file) == (MAY_GO, 'all_deleted', 17, 3)

    def reload(**_):
        world.file.metageneration = 4
        world.file.metadata['final_conversation_ids'] = '["old", "other", "rec"]'

    world.file.reload = reload
    client.rows['users', 'u', 'conversations', 'other'] = LIVES
    assert rule.original(client, 'u', world.file) == (MUST_STAY, 'conversation_lives', None, None)


def test_an_account_deletion_that_began_after_the_first_question(world, monkeypatch):
    """The check of an account keeps "not being deleted" for 30 seconds. That is too old right before an erasure."""
    kept = {}

    def cached_read(kind, uid, variant, fetch, **_):
        return kept.setdefault((kind, uid), fetch())

    monkeypatch.setattr('database.fsr_read_cache.cached_read', cached_read)
    assert account_deletion_blocks_user_work('u', firestore_client=world.client()) is False
    assert kept == {('deletion_marker_cache', 'u'): None}
    world.rest['account_deletions', 'u'] = {'wipe_status': 'running'}
    assert ask(world) == (MUST_STAY, 'account_deleting')


def test_the_name_of_late_pieces_is_the_one_that_is_stored():
    assert rule.LATE_PIECES == storage.LATE_PIECES
