"""A phone sends a recording's sound again: it is stored only where it is proven, and never twice."""

from datetime import datetime, timedelta, timezone
import io
import json
import os
import struct
from unittest.mock import Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound, ServiceUnavailable
from google.cloud import firestore
import pytest
from starlette.requests import ClientDisconnect, Request

from database import audio_resend
from database.audio_timeline import parse_span_blob_metadata
from scripts import load_audio_resend_windows as loader
from tests.unit.test_go_session_audio import (  # noqa: F401
    CID,
    SESSION,
    START,
    UID,
    _segment,
    world,
)
from utils.batch_pipeline import go_session, go_session_audio, resent_audio
from utils.batch_pipeline.capture_decode import decode_units
from utils.other import endpoints as auth
from utils.other import storage
from utils.rate_limit_config import RATE_POLICIES
from utils.sync import audio_resend_endpoint

SECOND = 16000


def _sound(seconds, seed):
    return b''.join(struct.pack('<h', (i * 31 + seed * 997) % 20011 - 10000) for i in range(int(seconds * SECOND)))


def _file(folder, at, seconds, seed, device='omi'):
    """A phone's own file: length-prefixed frames under the name that carries its device and start."""
    path = folder / f'audio_{device}_pcm16_16000_1_fs160_{int(START) + at}.bin'
    pcm = _sound(seconds, seed)
    path.write_bytes(b''.join(struct.pack('<I', 320) + pcm[i : i + 320] for i in range(0, len(pcm), 320)))
    return str(path)


# Three files, a pause of two seconds between the last two.
FILES = ((0, 10, 1), (10, 8, 2), (20, 6, 3))


def _opus_file(folder, at, seconds, seed):
    """The same file as a pendant that records Opus leaves it on the phone, in the mode its firmware uses."""
    from opuslib import APPLICATION_RESTRICTED_LOWDELAY, Encoder

    path = folder / f'audio_omi_opus_16000_1_fs320_{int(START) + at}.bin'
    pcm, encoder = _sound(seconds, seed), Encoder(16000, 1, APPLICATION_RESTRICTED_LOWDELAY)
    packets = [encoder.encode(pcm[i : i + 640], 320) for i in range(0, len(pcm), 640)]
    path.write_bytes(b''.join(struct.pack('<I', len(packet)) + packet for packet in packets))
    return str(path)


def _files(folder, files=FILES, write=_file):
    folder.mkdir(exist_ok=True)
    return [write(folder, *file) for file in files]


class Phone:
    """The pieces the first upload was cut into, the server's list of them, and what the phone still has."""

    def __init__(self, world, tmp_path, monkeypatch, write_file=_file):
        self.write_file = write_file
        self.world, self.folder, self.monkeypatch, self.stored_chunks = world, tmp_path, monkeypatch, []
        # The first upload was cut every 15 seconds, so one piece starts inside a file and one spans the pause.
        first = list(decode_units(_files(tmp_path / 'first', write=write_file), max_seconds=15))
        self.pieces = [
            {
                'key': go_session.chunk_key(UID.encode(), unit.wav, unit.capture_at),
                'start': unit.capture_at,
                'end': unit.capture_at + unit.duration_seconds,
                'session': SESSION,
                'conversation_id': CID,
                'segments': 1,
            }
            for unit in first
        ]
        assert [(p['start'] - START, p['end'] - START) for p in self.pieces] == [(0, 15), (15, 26)]
        world.row['transcript_segments'] = [
            _segment(p['key'], f's{i}', p['start'] - START + 1, p['start'] - START + 2)
            for i, p in enumerate(self.pieces)
        ]
        world.chunks = [
            {'key': p['key'], 'capture_start': p['start'], 'capture_end': p['end'], 'segments': 1, 'audio_uri': 'gone'}
            for p in sorted(self.pieces, key=lambda piece: piece['key'])  # workerd's order.
        ]
        self.pages, self.others, self.day, self.listings, self.reads = {}, {}, '2026-12-28', [], []
        self.nearby, self.on = {}, True  # ``nearby``: the sound of the account's other conversations, by their id.
        for module, name, fake in (
            (audio_resend, 'account_deletion_firestore_client', lambda: world.client),
            (audio_resend, 'read', self._read),
            (audio_resend, '_change', self._change),
            (audio_resend, 'report', lambda _uid, page, counts: self.pages[page].update(phone=counts)),
            (resent_audio, '_today', lambda: self.day),
            (resent_audio, 'rows_touching', self._touching),
            (storage, 'list_audio_chunks', self._stored),
        ):
            monkeypatch.setattr(module, name, fake)
        keys = [{'uid': UID, 'session': SESSION, 'keys': [p['key'] for p in self.pieces]}]
        out = io.StringIO()
        loader.record(keys, set(), go_session.unsaved_audio, out)
        self.recorded = [json.loads(line) for line in out.getvalue().splitlines()]
        world.states = {p['key']: 'staged_missing' for p in self.pieces}  # A save came first and found nothing.
        self.load(self.recorded)

    def load(self, rows, **options):
        calls = loader.Calls(
            audio_resend.consent,
            go_session.unsaved_audio,
            go_session.owns_pieces,
            go_session_audio.in_place,
            go_session_audio.transient,
            write=self._write,
            clear=self._clear,
            sleep=lambda _seconds: None,
        )
        return loader.run(rows, calls, **options)

    def lists(self):
        return {UID: self.pages, **self.others}

    def _read(self, uid, page):
        self.reads.append((uid, page))
        return self.lists().get(uid, {}).get(page)

    def _write(self, uid, page, windows, *, last, consent):
        assert uid == UID
        self.pages[page] = {'windows': windows, 'last': last, 'consent': consent}

    def _clear(self, uid, first=0):
        assert uid == UID
        for page in [page for page in self.pages if page >= first]:
            self.pages.pop(page)

    def _stored(self, _uid, cid, **options):
        self.listings.append(options)
        return list(self.stored_chunks if cid == CID else self.nearby[cid])

    def _touching(self, client, uid, start, end):
        assert (client, uid) == (self.world.client, UID)
        self.looked_around = start.timestamp() - START, end.timestamp() - START
        return None if self.nearby is None else [{'id': cid} for cid in (CID, *self.nearby)]

    def _change(self, uid, page, window, fields):
        windows = self.lists()[uid][page]['windows']
        for path, value in fields.items():
            group, name, *field = path.split('.')
            if group == 'sent':
                sent = self.lists()[uid][page].setdefault('sent', {}).setdefault(name, {})
                sent[field[0]] = sent.get(field[0], 0) + value.value
                continue
            assert name == window
            if value is firestore.DELETE_FIELD:
                windows.pop(name)
            elif isinstance(value, firestore.Increment):
                windows[name][field[0]] = windows[name].get(field[0], 0) + value.value
            else:
                windows[name][field[0]] = value

    @property
    def window(self):
        ((name, _),) = self.pages[0]['windows'].items()
        return f'0.{name}'

    @property
    def asked(self):
        return len(self.pages[0]['windows'])

    def send(self, files=FILES, uid=UID, window=None):
        return self.receive(_files(self.folder / 'again', files, self.write_file), uid, window)

    def receive(self, paths, uid=UID, window=None):
        return resent_audio.receive(uid, window or self.window, paths, lambda: self.on)


@pytest.fixture
def phone(world, tmp_path, monkeypatch):  # noqa: F811
    return Phone(world, tmp_path, monkeypatch)


def test_the_phones_files_become_the_missing_playable_audio(phone):
    assert phone.send() == 'stored'
    assert phone.world.stored == {'1790000000.000': (15.0, 'standard'), '1790000015.000': (11.0, 'standard')}
    assert phone.world.states == {piece['key']: 'saved' for piece in phone.pieces}
    assert phone.world.projected == [(UID, CID)] and phone.asked == 0
    assert phone.world.finished == 0  # A save workerd asked for keeps its own turn.
    assert phone.world.fetches == []


def test_real_opus_files_prove_their_pieces_and_other_opus_sound_does_not(world, tmp_path, monkeypatch):  # noqa: F811
    phone = Phone(world, tmp_path, monkeypatch, _opus_file)
    assert phone.send(((0, 10, 7), *FILES[1:])) == 'unproven' and phone.world.stored.keys() == {'1790000015.000'}
    assert phone.send() == 'stored' and phone.asked == 0
    assert phone.world.stored == {'1790000000.000': (15.0, 'standard'), '1790000015.000': (11.0, 'standard')}


def test_a_piece_is_found_when_the_files_come_with_others_around_it(phone):
    assert phone.send(((-20, 5, 8), *FILES, (26, 9, 9))) == 'stored'
    assert len(phone.world.stored) == 2


def test_only_the_pieces_whose_whole_sound_arrived_are_stored(phone):
    assert phone.send(FILES[1:]) == 'unproven'  # The first file is gone from the phone.
    assert set(phone.world.stored) == {'1790000015.000'} and phone.asked == 1
    assert phone.world.states == {phone.pieces[0]['key']: 'staged_missing', phone.pieces[1]['key']: 'saved'}
    assert phone.send() == 'stored'
    assert set(phone.world.stored) == {'1790000000.000', '1790000015.000'} and phone.asked == 0


@pytest.mark.parametrize('files', [((0, 10, 7), (10, 8, 7), (20, 6, 7)), ((1, 10, 1), (11, 8, 2), (21, 6, 3))])
def test_other_sound_or_another_time_stores_nothing_and_is_not_asked_for_forever(phone, files):
    window = phone.window
    for left in (1, 1, 0):
        assert phone.send(files, window=window) == 'unproven' and phone.asked == left
    assert phone.world.stored == {} and phone.world.projected == []
    assert phone.send(window=window) == 'not_needed' and phone.world.stored == {}


def _two_pendants(phone, folder, device):
    """The phone's files with those of a second pendant worn at the same time."""
    mine = _files(phone.folder / folder)
    return mine + [_file(phone.folder / folder, *other, device) for other in ((3, 9, 40), (13, 6, 41))]


def test_two_pendants_in_one_upload_are_told_apart_by_their_names(phone):
    assert phone.receive(_two_pendants(phone, 'mixed', 'other')) == 'stored'
    assert set(phone.world.stored) == {'1790000000.000', '1790000015.000'} and phone.asked == 0


def test_a_broken_file_of_the_other_pendant_does_not_hide_the_sound(phone):
    paths = _two_pendants(phone, 'mixed', 'other')
    with open(paths[-1], 'ab') as out:
        out.write(b'\xff\xff')
    assert phone.receive(paths) == 'stored'


def test_two_pendants_that_cannot_be_told_apart_do_not_count_as_a_try(phone):
    window = phone.window
    for number in range(resent_audio.MAX_ATTEMPTS + 1):
        assert phone.receive(_two_pendants(phone, f'mixed{number}', 'omi'), window=window) == 'unproven'
    assert phone.world.stored == {} and phone.asked == 1
    assert phone.send() == 'stored'


def _failing(*_args):
    raise ServiceUnavailable('later')


@pytest.mark.parametrize('why', ['later', 'a passing failure', 'a bug'])
def test_a_stretch_is_not_asked_for_forever_whatever_goes_wrong(phone, monkeypatch, why):
    window = phone.window
    monkeypatch.setattr(resent_audio, 'MAX_DAYS', 3)
    if why == 'later':
        phone.world.row.update(deleted=True, sync_merged_into='survivor')  # The survivor is gone too.
    elif why == 'a passing failure':
        phone.world.bucket.before = _failing
    else:
        monkeypatch.setattr(go_session_audio, '_segments', Mock(side_effect=ValueError('undecodable')))
    for day in range(resent_audio.MAX_DAYS):
        phone.day = f'2026-12-{day + 10}'
        for _ in range(2):  # An outage of a few hours takes one day, not the stretch.
            assert [w['id'] for w in resent_audio.wanted(UID, 0)[0]] == [window]
            if why == 'later':
                assert phone.send(window=window) == 'later'
            else:
                with pytest.raises((ServiceUnavailable, ValueError)):
                    phone.send(window=window)
    phone.day = '2026-12-30'
    assert resent_audio.wanted(UID, 0) == ([], None) and phone.send(window=window) == 'not_needed'


def _sent(phone):
    ((_, window),) = phone.pages[0]['windows'].items()
    return window['attempts'], window.get('days', 0)


@pytest.mark.parametrize('limit, value', [('MAX_FRAMES', 2399), ('MAX_SECONDS', 23.9)])
def test_an_upload_that_is_too_long_costs_a_day_and_no_try(phone, monkeypatch, limit, value):
    monkeypatch.setattr(resent_audio, limit, value)  # The three files hold 24 seconds in frames of 10 ms.
    for _ in range(resent_audio.MAX_ATTEMPTS + 1):
        assert phone.send() == 'unproven' and _sent(phone) == (0, 1)


@pytest.mark.parametrize('kind', ['opus_16000_1_fs480', 'opus_16000_1_fs1600000000', 'pcm16_1_1_fs160', 'pcm8_1_1_fs1'])
def test_a_frame_size_or_rate_that_no_recorder_writes_is_never_decoded(phone, kind):
    path = phone.folder / f'audio_omi_{kind}_{int(START)}.bin'
    path.write_bytes(struct.pack('<I', 8) + b'\x59' * 8)
    assert resent_audio.prove(UID, [str(path)], phone.pieces) == ({}, False)


def test_the_length_of_an_upload_is_what_its_frames_can_play(tmp_path):
    names = ('opus_16000_1_fs320', 'opus_16000_1', 'pcm16_8000_1_fs160', 'pcm8_8000_1_fs160')
    paths = [tmp_path / f'audio_omi_{name}_{int(START)}.bin' for name in names]
    for path in paths:
        path.write_bytes((struct.pack('<I', 16) + b'x' * 16) * 100)
    assert [resent_audio._seconds(str(path), 100) for path in paths] == [2.0, 1.0, 0.1, 0.2]


def test_the_day_is_written_down_before_the_files_are_looked_at(phone, monkeypatch):
    monkeypatch.setattr(resent_audio, 'prove', Mock(side_effect=MemoryError))
    with pytest.raises(MemoryError):
        phone.send()
    assert _sent(phone) == (0, 1)


@pytest.mark.parametrize('status', [403, 503])
def test_a_failure_that_is_not_the_files_fault_is_no_try(phone, monkeypatch, status):
    monkeypatch.setattr(resent_audio, 'decode_units', Mock(side_effect=HTTPException(status_code=status)))
    with pytest.raises(HTTPException):
        phone.send()
    (window,) = phone.pages[0]['windows'].values()
    assert window['attempts'] == 0


def test_a_broken_file_is_unproven(phone):
    path = _files(phone.folder / 'again')[0]
    with open(path, 'ab') as out:
        out.write(b'\xff\xff')
    assert phone.receive([path]) == 'unproven'


def test_files_that_cannot_be_decoded_are_unproven(phone):
    path = phone.folder / f'audio_omi_opus_16000_1_fs320_{int(START)}.bin'
    path.write_bytes((struct.pack('<I', 5) + b'\xff' * 5) * 50)
    assert phone.receive([str(path)]) == 'unproven'


OTHER = 'another-owner'


@pytest.fixture
def next_account(phone):
    """The phone's second account after a sign-out: it wants stretches of the very same time."""
    phone.world.client.rows[('users', OTHER)] = {'private_cloud_sync_enabled': True}
    theirs = list(decode_units(_files(phone.folder / 'theirs', ((0, 10, 5), (10, 8, 6), (20, 6, 7))), max_seconds=15))
    pieces = [
        {**piece, 'key': go_session.chunk_key(OTHER.encode(), unit.wav, unit.capture_at)}
        for piece, unit in zip(phone.pieces, theirs)
    ]
    window = {'start': START, 'end': START + 26, 'attempts': 0, 'pieces': pieces}
    phone.others[OTHER] = {0: {'windows': {'wother': window}, 'last': True, 'consent': 0}}
    return phone.others[OTHER][0]


def test_the_last_accounts_files_prove_nothing_for_the_next_account(phone, next_account):
    assert phone.send(uid=OTHER, window='0.wother') == 'unproven'
    assert phone.world.stored == {} and phone.world.projected == []


def test_the_next_account_cannot_reach_the_last_accounts_list(phone, next_account):
    assert phone.send(uid=OTHER, window=phone.window) == 'not_needed'
    # Not even with the last account's own pieces on its list: the key names the account.
    next_account['windows']['wother']['pieces'] = phone.pieces
    assert phone.send(uid=OTHER, window='0.wother') == 'unproven'
    assert phone.world.stored == {} and phone.world.projected == []


@pytest.mark.parametrize('known_length', [True, False])
def test_sound_the_conversation_already_has_is_never_doubled(phone, known_length):
    chunk = {'timestamp': START + 14, 'path': 'chunks/x'}
    if known_length:
        chunk['span'] = {'start': START + 14, 'samples': 4 * SECOND, 'sample_rate': SECOND}
    phone.stored_chunks = [chunk]
    assert phone.send() == 'not_needed'
    assert phone.world.stored == {} and phone.asked == 0
    assert set(phone.world.states.values()) == {'staged_missing'}
    # Raw sound counts as well, and a listing that failed is never taken for an empty one.
    assert phone.listings == [{'require_archive': True, 'include_raw': True}]


def test_sound_beside_a_piece_does_not_keep_it_out(phone):
    span = {'start': START - 5, 'samples': 5 * SECOND, 'sample_rate': SECOND}
    phone.stored_chunks = [{'timestamp': START - 5, 'path': 'chunks/x', 'span': span}]
    assert phone.send() == 'stored' and len(phone.world.stored) == 2


def _heard(at, seconds):
    return {
        'timestamp': START + at,
        'span': {'start': START + at, 'samples': int(seconds * SECOND), 'sample_rate': SECOND},
    }


@pytest.mark.parametrize(
    'nearby, stored',
    [
        ({'a': [_heard(0, 26)]}, set()),
        ({'a': [_heard(3, 5), _heard(8, 5)], 'b': [_heard(18, 6)]}, set()),
        ({'a': [_heard(-20, 20 + 6)]}, {'1790000015.000'}),
        ({'a': [_heard(i, 0.5) for i in range(0, 15)]}, {'1790000015.000'}),  # Little by little is the same.
        ({'a': [{'timestamp': START - 60}]}, set()),  # Without a length it may last as long as any piece.
        ({'a': [_heard(-20, 21.5), _heard(-20, 21.5)], 'b': [_heard(25.5, 60)]}, {'1790000000.000', '1790000015.000'}),
        ({'a': []}, {'1790000000.000', '1790000015.000'}),
    ],
)
def test_sound_another_conversation_has_is_never_stored_a_second_time(phone, nearby, stored):
    phone.nearby = nearby
    assert phone.send() == ('stored' if stored else 'not_needed')
    assert set(phone.world.stored) == stored and phone.asked == 0
    assert phone.listings == [{'require_archive': True, 'include_raw': True}] * (1 + len(nearby))


@pytest.mark.parametrize('overlap, stored', [(2.0, True), (2.001, False)])
@pytest.mark.parametrize('piece', [0, 1])
def test_two_seconds_beside_another_conversation_are_the_limit(phone, piece, overlap, stored):
    phone.nearby = {'a': [_heard(-60, 60 + overlap) if piece == 0 else _heard(26 - overlap, 60)]}
    phone.send()
    assert (f'{START + 15 * piece:.3f}' in phone.world.stored) is stored and len(phone.world.stored) == 1 + stored


@pytest.mark.parametrize('overlap, stored', [(0.5, True), (0.501, False)])
def test_half_of_a_short_line_is_the_limit(phone, overlap, stored):
    phone.pages[0]['windows'][phone.window[2:]]['pieces'][0]['segments'] = 2  # One line of a second is left.
    phone.nearby = {'a': [_heard(-60, 61 + overlap)]}
    phone.send()
    assert ('1790000001.000' in phone.world.stored) is stored


def test_conversations_that_ended_a_whole_piece_earlier_are_looked_at_too(phone):
    phone.send()
    assert phone.looked_around == (-310, 26 + 310)  # Sound can go on that long after a conversation's last words.


def test_a_single_short_line_another_conversation_has_is_not_stored_again(phone):
    phone.pages[0]['windows'][phone.window[2:]]['pieces'][0]['segments'] = 2  # One line of a second is left.
    phone.nearby = {'a': [_heard(1, 1)]}
    assert phone.send() == 'stored' and set(phone.world.stored) == {'1790000015.000'}


def test_too_many_conversations_around_a_stretch_store_nothing_yet(phone):
    phone.nearby = None
    assert phone.send() == 'later' and phone.world.stored == {} and phone.asked == 1
    assert phone.world.projected == []


def test_two_wanted_pieces_over_the_same_time_store_one(phone):
    first = phone.pieces[0]
    pcm = _sound(10, 1)[SECOND * 2 * 2 :]  # The same sound again, cut two seconds later.
    from utils.batch_pipeline.audio import audio_unit

    key = go_session.chunk_key(UID.encode(), audio_unit(START + 2, pcm).wav, START + 2)
    phone.pages[0]['windows'][phone.window[2:]]['pieces'].append(
        {**first, 'key': key, 'start': START + 2, 'end': START + 10}
    )
    phone.world.chunks.append({'key': key})
    phone.world.row['transcript_segments'].append(_segment(key, 'twice', 3.0, 4.0))
    assert phone.send() == 'stored'
    assert set(phone.world.stored) == {'1790000000.000', '1790000015.000'}


def test_an_answer_that_never_arrived_is_repeated_without_a_second_copy(phone):
    pages = {0: {**phone.pages[0], 'windows': dict(phone.pages[0]['windows'])}}
    phone.send()
    names = set(phone.world.bucket.names)
    phone.pages = pages
    assert phone.send() == 'stored' and phone.world.bucket.names == names


@pytest.mark.parametrize(
    'refusal', ['tombstone', 'row_gone', 'other_session', 'session_gone', 'off_back_then', 'words_gone', 'merged']
)
def test_what_the_owner_deleted_or_switched_off_stays_away(phone, refusal):
    world = phone.world  # noqa: F811
    if refusal == 'tombstone':
        world.client.rows[('users', UID, 'deleted_conversations', CID)] = {'deleted': True}
    elif refusal == 'row_gone':
        world.client.rows.pop(('users', UID, 'conversations', CID))
    elif refusal == 'other_session':
        world.row['sync_batch_session_id'] = 'bss_' + 'b' * 64
    elif refusal == 'session_gone':
        world.chunks = []
    elif refusal == 'off_back_then':
        world.states = {piece['key']: 'sync_off' for piece in phone.pieces}
    elif refusal == 'merged':
        world.client.rows[('users', UID, 'conversations', 'survivor')] = {**world.row, 'id': 'survivor'}
        world.row.update(deleted=True, sync_merged_into='survivor')
    else:
        world.row['transcript_segments'] = []
    assert phone.send() == 'not_needed'
    assert world.stored == {} and phone.asked == 0


def _hold(active):
    return {'schema_version': 'legal_hold.v1', 'issuer': 'admin', 'active': active}


ALONE = {
    'sync off': {('users', UID): {'private_cloud_sync_enabled': False}},
    'sync off and on again': {('users', UID): {'speaker_auto_enroll_privacy_version': 1}},
    'a deletion request': {('users', UID): {'deletion_requested_at': 1}},
    'a deleted account': {('users', UID): {'deleted': True}},
    'a started deletion': {('account_deletions', UID): {'wipe_status': 'pending_deletion'}},
    'a deletion taken back': {('account_deletions', UID): {'wipe_status': 'cancelled'}},
    'a legal hold': {('legal_holds', UID): _hold(True)},
}


@pytest.mark.parametrize('when', ['before the upload', 'while it is proven'])
@pytest.mark.parametrize('why', ALONE)
def test_an_account_that_is_left_alone_stores_nothing_and_lists_nothing(phone, monkeypatch, why, when):
    def change():
        for path, fields in ALONE[why].items():
            phone.world.client.rows.setdefault(path, {}).update(fields)

    prove, decoded = resent_audio.prove, []

    def proving(*args):
        decoded.append(prove(*args))
        change()
        return decoded[0]

    monkeypatch.setattr(resent_audio, 'prove', proving)
    if when == 'before the upload':
        change()
    assert phone.send() == 'later'
    assert phone.world.stored == {} and phone.world.projected == [] and phone.asked == 1
    assert len(decoded) == (when == 'while it is proven')
    assert resent_audio.wanted(UID, 0) == ([], None)


def test_an_account_without_a_user_row_is_left_alone(phone):
    phone.world.client.rows.pop(('users', UID))
    assert audio_resend.consent(UID) is None and resent_audio.wanted(UID, 0) == ([], None)


@pytest.mark.parametrize(
    'why, result, left',  # ``left``: of the first piece, written before the change. What may be held is never erased.
    [('sync off', 'not_needed', 0), ('sync off and on again', 'not_needed', 0), ('a legal hold', 'later', 1)],
)
@pytest.mark.parametrize('piece', [0, 1])
def test_a_change_right_before_a_write_stores_nothing_more(phone, monkeypatch, why, result, left, piece):
    fetch, fetched = resent_audio._ResentSave.fetch, []

    def changed(save, item):
        if len(fetched) == piece:
            for path, fields in ALONE[why].items():
                phone.world.client.rows.setdefault(path, {}).update(fields)
        fetched.append(item)
        return fetch(save, item)

    monkeypatch.setattr(resent_audio._ResentSave, 'fetch', changed)
    assert phone.send() == result and len(phone.world.stored) == left * piece
    assert phone.world.projected == []


@pytest.mark.parametrize('why, left', [('sync off', 0), ('sync off and on again', 0), ('a legal hold', 1)])
def test_a_change_between_two_parts_of_one_piece_stores_nothing_more(phone, why, left):
    key = phone.pieces[0]['key']
    phone.world.row['transcript_segments'] = [_segment(key, 'a', 1.0, 2.0), _segment(key, 'b', 3.0, 4.0)]
    phone.pages[0]['windows'][phone.window[2:]]['pieces'][0]['segments'] = 3

    def change(*_args):
        for path, fields in ALONE[why].items():
            phone.world.client.rows.setdefault(path, {}).update(fields)

    phone.world.bucket.after = change
    assert phone.send() == 'later' and len(phone.world.stored) == left
    assert len(phone.world.bucket.metadata) == 1  # The second part was never written.
    assert phone.world.projected == []


def _merge(phone):
    phone.world.client.rows[('users', UID, 'conversations', 'survivor')] = {**phone.world.row, 'id': 'survivor'}
    phone.world.row.update(deleted=True, sync_merged_into='survivor')


HIDDEN = {'pre_pairing_quarantined': True, 'home_hidden_reason': 'pre_account_untrusted_capture'}
CHANGES = {  # What happens to the recording, and whether what was just written is taken back at once.
    'card deleted': (lambda phone: phone.world.row.update(deleted_spans=_deleted(0, 26)), True),
    'silent part deleted': (lambda phone: phone.world.row.update(deleted_spans=_deleted(9, 10)), True),
    'deletion under way': (lambda phone: phone.world.row.update(recording=True, claims=[{}]), True),
    'erasure under way': (lambda phone: phone.world.row.update(v3_audio_purge_pending=True), True),
    'hidden': (lambda phone: phone.world.row.update(HIDDEN), True),
    'cloud sync off': (lambda phone: phone.world.row.update(private_cloud_sync_enabled=False), True),
    'words deleted': (lambda phone: phone.world.row.update(transcript_segments=[]), True),
    'one line deleted': (lambda phone: phone.world.row['transcript_segments'].pop(), True),
    'words unreadable': (lambda phone: phone.world.row.update(transcript_segments='x'), True),
    # The erasure that every save owes decides: a merge may be copying this sound, and a hold may cover it.
    'deleted': (lambda phone: phone.world.client.rows.pop(('users', UID, 'conversations', CID)), False),
    'merging': (lambda phone: phone.world.row.update(status='merging'), False),
    'merged': (_merge, False),
    'hidden and held': (lambda phone: phone.world.row.update(HIDDEN, pre_pairing_quarantine_hold=True), False),
}


@pytest.mark.parametrize('written', ['a whole piece', 'the first of two lines', 'the last piece'])
@pytest.mark.parametrize('why', CHANGES)
def test_a_recording_that_changes_during_a_write_gets_nothing_more(phone, why, written):
    change, taken_back = CHANGES[why]
    writes, last = [], 2 if written == 'the last piece' else 1
    if written == 'the first of two lines':
        key = phone.pieces[0]['key']
        phone.world.row['transcript_segments'][:1] = [_segment(key, 'a', 1.0, 2.0), _segment(key, 'b', 3.0, 4.0)]
        phone.pages[0]['windows'][phone.window[2:]]['pieces'][0]['segments'] = 3

    def after(*_args):
        writes.append(1)
        if len(writes) == last:
            change(phone)

    phone.world.bucket.after = after
    assert phone.send() == 'later' and phone.asked == 1
    # What was written and looked at before the change stays, as all sound the recording had before it does. Only a
    # deletion also takes back what this upload wrote earlier: nobody recorded it yet, and it may be the deleted card's.
    left = 0 if why in ('card deleted', 'silent part deleted', 'erasure under way') else last - taken_back
    assert len(writes) == last and len(phone.world.stored) == left
    assert phone.world.projected == [] and set(phone.world.states.values()) == {'staged_missing'}
    assert [path for path in phone.world.client.rows if path[0] == 'session_audio_purge_jobs']


@pytest.mark.parametrize('listed', [False, True])
def test_what_a_stopped_upload_stored_goes_when_the_owner_is_on_the_leave_out_list_by_then(phone, listed):
    def after(*_args):
        if len(phone.world.bucket.metadata) == 2:
            CHANGES['cloud sync off'][0](phone)
            phone.world.listed = {CID} if listed else set()

    phone.world.bucket.after = after
    assert phone.send() == 'later' and len(phone.world.bucket.metadata) == 2
    assert len(phone.world.stored) == (0 if listed else 1)
    assert phone.world.projected == [] and set(phone.world.states.values()) == {'staged_missing'}


def test_only_what_this_upload_wrote_is_taken_back(phone):
    phone.send(FILES[:2])
    assert set(phone.world.stored) == {'1790000000.000'}  # Stored by an earlier upload.
    phone.world.states = dict.fromkeys(phone.world.states, 'staged_missing')
    phone.world.bucket.after = lambda *_args: CHANGES['card deleted'][0](phone)
    assert phone.send() == 'later' and set(phone.world.stored) == {'1790000000.000'}
    # Nobody recorded that sound, so the deleted card's goes when the piece is asked for again.
    assert phone.send() == 'not_needed' and phone.world.stored == {} and phone.asked == 0


def test_a_new_line_or_a_new_name_for_a_speaker_stops_nothing(phone):
    def after(*_args):
        lines = phone.world.row['transcript_segments']
        phone.world.row['transcript_segments'] = [
            *({**line, 'speaker': 'SPEAKER_07', 'text': 'better'} for line in lines),
            _segment(phone.pieces[1]['key'], 'new', 24.0, 25.0),
        ]

    phone.world.bucket.after = after
    assert phone.send() == 'stored' and len(phone.world.stored) == 2


def test_an_ended_hold_keeps_nobody_out(phone):
    phone.world.client.rows[('legal_holds', UID)] = _hold(False)
    assert phone.send() == 'stored'


def _deleted(first, last):
    start = datetime.fromtimestamp(START, timezone.utc)
    return [
        {'conversation_id': 'card', 'start': start + timedelta(seconds=first), 'end': start + timedelta(seconds=last)}
    ]


def test_a_card_the_owner_deleted_gets_no_sound_while_its_words_are_still_in_the_recording(phone):
    phone.world.row['deleted_spans'] = _deleted(14, 26)
    assert phone.send() == 'stored' and phone.asked == 0
    assert phone.world.stored == {'1790000000.000': (14.0, 'standard')}  # The other piece, up to the deleted card.


def test_a_line_split_later_does_not_bring_its_deleted_half_back(phone, monkeypatch):
    whole = [
        {'start': 1.0, 'end': 5.0, 'unit': f'final:batch:{phone.pieces[0]["key"]}', 'split_piece': False},
        {'start': 5.0, 'end': 9.0, 'unit': f'final:batch:{phone.pieces[0]["key"]}', 'split_piece': True},
    ]

    monkeypatch.setattr(go_session_audio, '_segments', lambda *_args: whole)
    phone.world.row['deleted_spans'] = _deleted(5, 26)
    assert phone.send() == 'stored'
    assert phone.world.stored == {'1790000000.000': (5.0, 'standard')}


def test_what_a_broken_off_send_left_of_a_deleted_card_does_not_stand_in_the_way(phone, monkeypatch):
    calls, bucket = iter([None, ServiceUnavailable('later')]), phone.world.bucket

    def settle():
        if error := next(calls, None):
            raise error

    phone.world.on_settle = settle
    with pytest.raises(ServiceUnavailable):
        phone.send()
    assert len(phone.world.stored) == 2
    listed = lambda *_args, **_options: [
        {
            'path': name,
            'timestamp': float(name.split('/')[3].split('.opus')[0]),
            'span': parse_span_blob_metadata(fields),
        }
        for name, fields in bucket.metadata.items()
        if name in bucket.names
    ]
    monkeypatch.setattr(storage, 'list_audio_chunks', listed)
    phone.world.row['deleted_spans'] = _deleted(15, 15.5)
    assert phone.send() == 'stored'
    assert phone.world.stored == {'1790000000.000': (15.0, 'standard'), '1790000015.500': (10.5, 'standard')}


def _broken_off(phone, monkeypatch):
    """A send that ended before workerd recorded anything. ``list_audio_chunks`` then answers what is stored."""
    calls, bucket = iter([None, ServiceUnavailable('later')]), phone.world.bucket

    def settle():
        if error := next(calls, None):
            raise error

    phone.world.on_settle = settle
    with pytest.raises(ServiceUnavailable):
        phone.send()

    def listed(_uid, cid, **_options):
        if cid != CID:
            return phone.nearby[cid]
        stored = [(name, bucket.metadata[name]) for name in bucket.names]
        time_in = lambda name: float(name.split('/')[3].split('.opus')[0])
        return [{'path': n, 'timestamp': time_in(n), 'span': parse_span_blob_metadata(fields)} for n, fields in stored]

    monkeypatch.setattr(storage, 'list_audio_chunks', listed)


def _of_another_device(phone, first, seconds):
    name = f'chunks/{UID}/{CID}/{START + first:.3f}.opus'
    phone.world.bucket.names.add(name)
    fields = {'v2_start': repr(START + first), 'v2_samples': str(seconds * SECOND), 'v2_sample_rate': '16000'}
    phone.world.bucket.metadata[name] = fields


def _of_another_conversation(phone, first, seconds):
    phone.nearby = {'other': [_heard(first, seconds)]}


@pytest.mark.parametrize('deleted', [(15, 15.5), (25, 26), (18, 19)])
@pytest.mark.parametrize('beside', [_of_another_device, _of_another_conversation])
def test_what_is_left_of_a_piece_stays_stored_beside_other_sound_of_the_same_time(phone, monkeypatch, beside, deleted):
    _broken_off(phone, monkeypatch)
    beside(phone, 20, 4)
    if beside is _of_another_device:
        _of_another_device(phone, 14.999, 2)  # And the name what is left would take, or nearly.
        _of_another_device(phone, 15.001, 2)
    others = {name for name in phone.world.bucket.names if 'sha256' not in phone.world.bucket.metadata[name]}
    phone.world.row['deleted_spans'] = _deleted(*deleted)
    assert phone.send() == 'stored' and phone.asked == 0
    assert others <= phone.world.bucket.names
    heard = set()
    for name in phone.world.bucket.names - others:
        fields = phone.world.bucket.metadata[name]
        first = round((float(fields['v2_start']) - START) * 1000) // 10 * 10  # Some milliseconds on count as none.
        heard |= set(range(first, first + int(fields['v2_samples']) // 16, 10))
    first, last = deleted
    assert heard == set(range(0, 26000, 10)) - set(range(int(first * 1000), int(last * 1000), 10))


def test_what_was_never_stored_stays_away_from_other_sound_of_the_same_time(phone, monkeypatch):
    """Only one line was there when the send broke off. What comes with the second one is new sound."""
    phone.pages[0]['windows'][phone.window[2:]]['pieces'][1]['segments'] = 2
    row = phone.world.row
    row['transcript_segments'][1].update(start=16.0, end=22.0)
    _broken_off(phone, monkeypatch)
    assert phone.world.stored['1790000016.000'] == (6.0, 'standard')
    _of_another_device(phone, 23, 2)
    row['deleted_spans'] = _deleted(15, 17)
    row['transcript_segments'][1].update(start=17.0)
    row['transcript_segments'].append(_segment(phone.pieces[1]['key'], 'late', 22.5, 25.5))
    assert phone.send() == 'stored' and phone.asked == 0  # The other piece.
    assert phone.world.states[phone.pieces[1]['key']] == 'conflict'
    assert phone.world.stored.keys() >= {'1790000017.000', '1790000023.000'}
    assert phone.world.stored['1790000017.000'] == (5.0, 'standard') and '1790000016.000' not in phone.world.stored


def test_a_deletion_under_way_is_waited_for(phone):
    phone.world.row.update(recording=True, claims=[{'conversation_id': 'card'}])
    phone.world.row['v3_audio_purge_pending'] = True
    assert phone.send() == 'later' and phone.world.stored == {} and phone.asked == 1


def test_a_recording_whose_cards_are_still_being_built_is_waited_for(phone):
    phone.world.row['v3_pending'] = True
    assert phone.send() == 'later' and phone.world.stored == {} and phone.asked == 1


def test_deleted_words_take_their_sound_with_them(phone):
    for piece in phone.pages[0]['windows'][phone.window[2:]]['pieces']:
        piece['segments'] = 2  # One of two lines is left of each piece.
    assert phone.send() == 'stored'
    assert phone.world.stored == {'1790000001.000': (1.0, 'standard'), '1790000016.000': (1.0, 'standard')}


def test_a_conversation_deleted_during_the_write_owes_its_erasure(phone):
    world = phone.world  # noqa: F811
    tombstone = {('users', UID, 'deleted_conversations', CID): {'deleted': True}}
    world.bucket.after = lambda _cid, _start: world.client.rows.update(tombstone)
    assert phone.send() == 'later' and phone.asked == 1
    assert [row for path, row in world.client.rows.items() if path[0] == 'session_audio_purge_jobs']
    assert world.projected == []


def test_an_older_workerd_is_asked_again_later(phone):
    phone.world.old_workerd = True
    assert phone.send() == 'later'
    assert phone.world.stored == {} and phone.asked == 1


def test_the_list_is_paged_in_time_order_and_empty_without_cloud_sync(phone):
    phone.pages = {
        0: {
            'windows': {'wb': {'start': 9.0, 'end': 10.0}, 'wa': {'start': 1.0, 'end': 2.0}},
            'last': False,
            'consent': 0,
        },
        1: {'windows': {}, 'last': True, 'consent': 0},
    }
    windows, following = resent_audio.wanted(UID, 0)
    assert [window['id'] for window in windows] == ['0.wa', '0.wb'] and following == 1
    assert resent_audio.wanted(UID, 1) == ([], None) == resent_audio.wanted(UID, 2)
    phone.world.user['private_cloud_sync_enabled'] = False
    assert resent_audio.wanted(UID, 0) == ([], None)


def test_a_change_never_brings_back_a_page_or_a_stretch_that_is_gone(world):  # noqa: F811
    page = ('users', UID, 'audio_resend', '0')
    changes = (
        audio_resend.finish,
        audio_resend.missed,
        lambda *at: audio_resend.begin(*at, '2026-12-28', first=True, size=7),
    )
    for left in (None, {'windows': {}, 'last': True}):
        if left:
            world.client.rows[page] = left
        for change in changes:
            change(UID, 0, 'wa')
        assert world.client.rows.get(page) == left
    world.client.rows[page] = {'windows': {'wa': {}}}
    for change in changes[::-1]:
        change(UID, 0, 'wa')
    begun, missed, done = [patch for transaction in world.client.transactions for _, patch in transaction.updates]
    assert begun['windows.wa.day'] == '2026-12-28' and begun['windows.wa.days'].value == 1
    assert (begun['sent.d20261228.uploads'].value, begun['sent.d20261228.bytes'].value) == (1, 7)
    assert missed['windows.wa.attempts'].value == 1 and done == {'windows.wa': firestore.DELETE_FIELD}


def test_what_a_phone_sent_is_added_up_by_day_on_the_page(phone):
    size = sum(map(os.path.getsize, _files(phone.folder / 'again')))
    assert phone.send(FILES[1:]) == 'unproven' and phone.send(FILES[1:]) == 'unproven'
    first = phone.pages[0]['sent'].pop('d20261228')
    assert first['uploads'] == 2 and 0 < first['bytes'] < 2 * size
    ((_, window),) = phone.pages[0]['windows'].items()
    assert window['days'] == 1
    phone.day = '2026-12-29'
    assert phone.send() == 'stored' and phone.asked == 0
    assert phone.pages[0]['sent'] == {'d20261229': {'uploads': 1, 'bytes': size}}
    phone.send(window='0.w' + '0' * 15)  # Not asked for: nothing is written.
    assert phone.pages[0]['sent'] == {'d20261229': {'uploads': 1, 'bytes': size}}


def test_a_report_never_recreates_a_page_the_account_wipe_removed(monkeypatch):
    client = Mock()
    page = client.collection().document().collection().document()
    page.update.side_effect = NotFound('wiped')
    monkeypatch.setattr(audio_resend, 'get_firestore_client', lambda: client)
    audio_resend.report(UID, 0, {'held': 1})
    page.update.assert_called_once_with({'phone': {'held': 1}})
    page.set.assert_not_called()


# The two paths.


@pytest.fixture
def http(phone, monkeypatch):
    app = FastAPI()
    app.include_router(audio_resend_endpoint.router)
    app.dependency_overrides[audio_resend_endpoint._owner] = lambda: UID
    monkeypatch.setattr(
        audio_resend_endpoint, 'enabled', lambda key, uid: phone.on and (key, uid) == ('audio_resend', UID)
    )
    return TestClient(app)


PATH = '/v2/sync-local-files/audio-resend'


def _parts(phone, files=FILES):
    return [('files', (path.rsplit('/', 1)[1], open(path, 'rb'))) for path in _files(phone.folder / 'again', files)]


def test_a_phone_lists_sends_and_is_done(http, phone):
    listed = http.get(PATH).json()
    assert listed == {'windows': [{'id': phone.window, 'start': START, 'end': START + 26}], 'next_page': None}
    answer = http.post(f'{PATH}/{phone.window}', files=_parts(phone))
    assert (answer.status_code, answer.json()) == (200, {'result': 'stored'})
    assert http.get(PATH).json() == {'windows': [], 'next_page': None}


def test_switched_off_nothing_is_listed_taken_or_read(http, phone):
    phone.on = False
    phone.reads.clear()
    assert http.get(PATH).status_code == 404
    assert http.post(f'{PATH}/0.w{"0" * 15}', files=_parts(phone)).status_code == 404
    assert http.post(f'{PATH}/0/held', json={'windows': 1, 'seconds': 1}).status_code == 404
    assert phone.world.stored == {} and phone.reads == []


def test_switched_off_during_an_upload_no_other_recording_is_stored(http, phone):
    other = {**phone.pieces[1], 'session': 'bss_' + 'c' * 64}
    phone.pages[0]['windows'][phone.window[2:]]['pieces'][1] = other
    phone.world.bucket.after = lambda *_args: setattr(phone, 'on', False)
    answer = http.post(f'{PATH}/{phone.window}', files=_parts(phone))
    assert (answer.status_code, answer.json()) == (200, {'result': 'later'})
    assert set(phone.world.stored) == {'1790000000.000'} and phone.asked == 1


@pytest.mark.parametrize('name', ['..', 'x.wav', 'audio.bin', 'a\\b_1790000000.bin', f'{"é" * 100}_1790000000.bin'])
def test_a_name_that_is_no_recording_is_refused(http, phone, name):
    assert http.post(f'{PATH}/{phone.window}', files=[('files', (name, b'x'))]).status_code == 400


def test_a_name_without_a_device_is_taken_like_any_other(http, phone):
    files = [('files', (f'{int(START)}.bin', struct.pack('<I', 5) + b'\xff' * 5))]
    answer = http.post(f'{PATH}/{phone.window}', files=files)
    assert (answer.status_code, answer.json()) == (200, {'result': 'unproven'})


def test_a_stretch_kept_in_many_short_files_is_taken_in_one_upload(http, phone):
    short = [(2 * i - 80, 1, 50 + i) for i in range(35)]
    answer = http.post(f'{PATH}/{phone.window}', files=_parts(phone, (*short, *FILES)))
    assert (answer.status_code, answer.json()) == (200, {'result': 'stored'}) and len(phone.world.stored) == 2


def test_two_long_files_around_a_stretch_fit_the_limits():
    assert resent_audio.MAX_FRAMES >= 2 * 900 * 100
    # One raw file. The app keeps a request below what Cloud Run refuses, 32 MiB with its headers.
    assert 900 * 100 * (320 + 4) <= audio_resend_endpoint.MAX_BODY <= 31 << 20


def test_the_same_name_twice_is_refused(http, phone):
    assert http.post(f'{PATH}/{phone.window}', files=_parts(phone) + _parts(phone, FILES[:1])).status_code == 400
    assert phone.world.stored == {}


@pytest.mark.parametrize(
    'count, size, name',
    [
        (audio_resend_endpoint.MAX_FILES + 1, 1, 'audio_omi_{}.bin'),
        (2, audio_resend_endpoint.MAX_BODY // 2 + 1, 'audio_omi_{}.bin'),
        (2, 1, 'audio_omi_{}.wav'),
    ],
)
def test_an_upload_that_is_refused_unread_costs_a_day_too(http, phone, count, size, name):
    files = [('files', (name.format(int(START) + i), b'x' * size)) for i in range(count)]
    window = phone.window
    for day in range(resent_audio.MAX_DAYS):
        phone.day = f'2026-12-{day + 10}'
        assert http.post(f'{PATH}/{window}', files=files).status_code == 400 and _sent(phone) == (0, day + 1)
    phone.day = '2026-12-30'
    assert http.get(PATH).json()['windows'] == []
    assert phone.pages[0]['sent']['d20261210'] == {'uploads': 1, 'bytes': 0}
    assert http.post(f'{PATH}/{window}', files=files).status_code == 400 and _sent(phone) == (0, day + 1)


def test_an_upload_that_breaks_off_costs_a_day_too(http, phone, monkeypatch):
    async def broken(_request):
        yield b'--x\r\nContent-Disposition: form-data; name="files"; filename="audio_omi_1.bin"\r\n\r\nabc'
        raise ClientDisconnect

    monkeypatch.setattr(Request, 'stream', broken)
    window, kind = phone.window, {'Content-Type': 'multipart/form-data; boundary=x'}
    for day in range(resent_audio.MAX_DAYS):
        phone.day = f'2026-12-{day + 10}'
        for _ in range(2):  # Twice on one day is one day.
            assert http.post(f'{PATH}/{window}', content=b'', headers=kind).status_code == 400
        assert _sent(phone) == (0, day + 1)
    phone.day = '2026-12-30'
    assert http.get(PATH).json()['windows'] == [] and phone.world.stored == {}


def test_a_refused_upload_of_an_account_that_is_left_alone_writes_nothing(http, phone):
    phone.world.user['private_cloud_sync_enabled'] = False
    assert http.post(f'{PATH}/{phone.window}', data=b'x', headers={'Content-Type': 'text/plain'}).status_code == 415
    assert _sent(phone) == (0, 0) and 'sent' not in phone.pages[0]


@pytest.mark.parametrize('window', ['0', 'x.w' + '0' * 15, '0.windows', '0.w' + '0' * 15 + '.pieces'])
def test_a_window_id_is_never_a_field_path(http, phone, window):
    assert http.post(f'{PATH}/{window}', files=_parts(phone)).status_code == 422


def test_a_temporary_failure_asks_the_phone_to_wait(http, phone):
    def later(*_args):
        raise ServiceUnavailable('later')

    phone.world.bucket.before = later
    answer = http.post(f'{PATH}/{phone.window}', files=_parts(phone))
    assert answer.status_code == 503 and answer.headers['Retry-After'] == '300' and phone.asked == 1


def test_the_paths_need_an_account_and_come_before_the_job_status_path():
    from routers import sync

    paths = [(route.path, method) for route in sync.router.routes for method in getattr(route, 'methods', ())]
    assert paths.index((PATH, 'GET')) < paths.index(('/v2/sync-local-files/{job_id}', 'GET'))
    app = FastAPI()
    app.include_router(audio_resend_endpoint.router)
    assert auth.get_current_user_uid not in app.dependency_overrides
    client = TestClient(app)
    assert client.get(PATH).status_code == 401 and client.post(f'{PATH}/0.w{"0" * 15}').status_code == 401


def test_one_account_gets_240_requests_an_hour(phone, monkeypatch):
    asked = []

    def limited(uid, policy, **_options):
        asked.append((uid, RATE_POLICIES[policy]))
        raise HTTPException(status_code=429)

    monkeypatch.setattr(auth, '_enforce_rate_limit', limited)
    app = FastAPI()
    app.include_router(audio_resend_endpoint.router)
    app.dependency_overrides[auth.get_current_user_uid] = lambda: UID
    client = TestClient(app)
    answers = [client.get(PATH), client.post(f'{PATH}/{phone.window}'), client.post(f'{PATH}/0/held', json={})]
    assert [answer.status_code for answer in answers] == [429] * 3
    assert asked == [(UID, (240, 3600))] * 3


def test_a_phone_says_how_much_it_still_has_and_nothing_else(http, phone):
    path = f'{PATH}/0/held'
    assert http.post(path, json={'windows': 0, 'seconds': 0}).status_code == 204
    assert phone.pages[0]['phone'] == {'wanted': 1, 'wanted_seconds': 26.0, 'held': 0, 'held_seconds': 0.0}
    http.post(path, json={'windows': 900, 'seconds': 90_000})  # Never more than was asked for.
    assert phone.pages[0]['phone'] == {'wanted': 1, 'wanted_seconds': 26.0, 'held': 1, 'held_seconds': 26.0}
    http.post(path, json={'windows': 0, 'seconds': 0})  # Another phone without the files changes nothing.
    assert phone.pages[0]['phone']['held'] == 1
    for extra in ({'file': 'x'}, {'windows': -1}, {'seconds': 'x'}):
        assert http.post(path, json={'windows': 1, 'seconds': 1, **extra}).status_code == 422
    assert loader.report([UID, UID], lambda _uid, page: phone.pages.get(page)) == {
        **{'owners': 1, 'owners_who_said': 1, 'wanted': 1, 'held': 1},
        **{'wanted_seconds': 26.0, 'held_seconds': 26.0},
    }
    phone.world.user['private_cloud_sync_enabled'] = False
    phone.pages[0].pop('phone')
    assert http.post(path, json={'windows': 1, 'seconds': 1}).status_code == 204 and 'phone' not in phone.pages[0]
