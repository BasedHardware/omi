"""A phone sends a recording's sound again: it is stored only where it is proven, and never twice."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import struct
from unittest.mock import Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from google.api_core.exceptions import NotFound, ServiceUnavailable
from google.cloud import firestore
import pytest

from database import audio_resend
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
    """The same file as a pendant that records Opus leaves it on the phone."""
    from opuslib import APPLICATION_VOIP, Encoder

    path = folder / f'audio_omi_opus_16000_1_fs320_{int(START) + at}.bin'
    pcm, encoder = _sound(seconds, seed), Encoder(16000, 1, APPLICATION_VOIP)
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
            for p in self.pieces
        ]
        self.pages, self.others, self.day, self.listings = {}, {}, '2026-12-28', []
        monkeypatch.setattr(audio_resend, 'account_deletion_firestore_client', lambda: world.client)
        monkeypatch.setattr(audio_resend, 'read', lambda uid, page: self.lists().get(uid, {}).get(page))
        monkeypatch.setattr(audio_resend, '_change', self._change)
        monkeypatch.setattr(audio_resend, 'report', lambda _uid, page, counts: self.pages[page].update(phone=counts))
        monkeypatch.setattr(resent_audio, '_today', lambda: self.day)
        monkeypatch.setattr(storage, 'list_audio_chunks', self._stored)
        keys = [{'uid': UID, 'session': SESSION, 'keys': [p['key'] for p in self.pieces]}]
        _, recorded = self.load(keys, step=loader.record)
        self.recorded = recorded[0]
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

    def _write(self, uid, page, windows, *, last, consent):
        assert uid == UID
        self.pages[page] = {'windows': windows, 'last': last, 'consent': consent}

    def _clear(self, uid, first=0):
        assert uid == UID
        for page in [page for page in self.pages if page >= first]:
            self.pages.pop(page)

    def _stored(self, _uid, _cid, **options):
        self.listings.append(options)
        return list(self.stored_chunks)

    def _change(self, uid, page, window, fields):
        windows = self.lists()[uid][page]['windows']
        for path, value in fields.items():
            _, name, *field = path.split('.')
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
        return resent_audio.receive(uid, window or self.window, _files(self.folder / 'again', files, self.write_file))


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
    assert resent_audio.receive(UID, phone.window, _two_pendants(phone, 'mixed', 'other')) == 'stored'
    assert set(phone.world.stored) == {'1790000000.000', '1790000015.000'} and phone.asked == 0


def test_a_broken_file_of_the_other_pendant_does_not_hide_the_sound(phone):
    paths = _two_pendants(phone, 'mixed', 'other')
    with open(paths[-1], 'ab') as out:
        out.write(b'\xff\xff')
    assert resent_audio.receive(UID, phone.window, paths) == 'stored'


def test_two_pendants_that_cannot_be_told_apart_do_not_count_as_a_try(phone):
    window = phone.window
    for number in range(resent_audio.MAX_ATTEMPTS + 1):
        assert resent_audio.receive(UID, window, _two_pendants(phone, f'mixed{number}', 'omi')) == 'unproven'
    assert phone.world.stored == {} and phone.asked == 1
    assert phone.send() == 'stored'


def _failing(*_args):
    raise ServiceUnavailable('later')


@pytest.mark.parametrize('why', ['later', 'a passing failure', 'a bug'])
def test_a_stretch_is_not_asked_for_forever_whatever_goes_wrong(phone, monkeypatch, why):
    window = phone.window
    if why == 'later':
        phone.world.row.update(deleted=True, sync_merged_into='survivor')  # The survivor is gone too.
    elif why == 'a passing failure':
        phone.world.bucket.before = _failing
    else:
        monkeypatch.setattr(go_session_audio, '_segments', Mock(side_effect=ValueError('undecodable')))
    for day in range(resent_audio.MAX_DAYS):
        phone.day = f'2026-12-{day + 10}'
        for _ in range(3):  # An outage of a few hours takes one day, not the stretch.
            assert [w['id'] for w in resent_audio.wanted(UID, 0)[0]] == [window]
            if why == 'later':
                assert phone.send(window=window) == 'later'
            else:
                with pytest.raises((ServiceUnavailable, ValueError)):
                    phone.send(window=window)
    phone.day = '2026-12-30'
    monkeypatch.setattr(resent_audio, 'prove', Mock(side_effect=AssertionError('taken again')))
    assert resent_audio.wanted(UID, 0) == ([], None) and phone.send(window=window) == 'not_needed'


def test_a_long_upload_is_refused_before_it_is_decoded(phone, monkeypatch):
    monkeypatch.setattr(resent_audio, 'MAX_FRAMES', 2399)  # The three files hold 24 seconds in frames of 10 ms.
    monkeypatch.setattr(resent_audio, 'decode_units', Mock(side_effect=AssertionError('decoded')))
    assert phone.send() == 'unproven'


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
    assert resent_audio.receive(UID, phone.window, [path]) == 'unproven'


def test_files_that_cannot_be_decoded_are_unproven(phone):
    path = phone.folder / f'audio_omi_opus_16000_1_fs320_{int(START)}.bin'
    path.write_bytes((struct.pack('<I', 5) + b'\xff' * 5) * 50)
    assert resent_audio.receive(UID, phone.window, [str(path)]) == 'unproven'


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


def test_cloud_sync_switched_off_right_before_the_write_stores_nothing(phone, monkeypatch):
    fetch = resent_audio._ResentSave.fetch

    def switched(save, item):
        phone.world.user['private_cloud_sync_enabled'] = False
        return fetch(save, item)

    monkeypatch.setattr(resent_audio._ResentSave, 'fetch', switched)
    assert phone.send() == 'not_needed' and phone.world.stored == {}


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
    assert set(phone.world.stored) == {'1790000001.000'}  # The other piece, cut to its line.


def test_a_line_split_later_does_not_bring_its_deleted_half_back(phone, monkeypatch):
    whole = [
        {'start': 1.0, 'end': 5.0, 'unit': f'final:batch:{phone.pieces[0]["key"]}', 'split_piece': False},
        {'start': 5.0, 'end': 9.0, 'unit': f'final:batch:{phone.pieces[0]["key"]}', 'split_piece': True},
    ]

    monkeypatch.setattr(go_session_audio, '_segments', lambda *_args: whole)
    phone.world.row['deleted_spans'] = _deleted(5, 26)
    assert phone.send() == 'stored'
    assert phone.world.stored == {'1790000001.000': (4.0, 'standard')}


def test_a_deletion_under_way_is_waited_for(phone):
    phone.world.row.update(recording=True, claims=[{'conversation_id': 'card'}])
    phone.world.row['v3_audio_purge_pending'] = True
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


def test_a_change_never_brings_back_a_page_or_a_stretch_that_is_gone(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(audio_resend, 'get_firestore_client', lambda: world.client)
    page = ('users', UID, 'audio_resend', '0')
    changes = (audio_resend.finish, audio_resend.missed, lambda *at: audio_resend.begin(*at, '2026-12-28'))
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
    assert missed['windows.wa.attempts'].value == 1 and done == {'windows.wa': firestore.DELETE_FIELD}


def test_a_report_never_recreates_a_page_the_account_wipe_removed(monkeypatch):
    page = Mock()
    page.update.side_effect = NotFound('wiped')
    monkeypatch.setattr(audio_resend, '_page', lambda *_args: page)
    monkeypatch.setattr(audio_resend, 'get_firestore_client', Mock())
    audio_resend.report(UID, 0, {'held': 1})
    page.update.assert_called_once_with({'phone': {'held': 1}})
    page.set.assert_not_called()


# The two paths.


@pytest.fixture
def http(phone, monkeypatch):
    app = FastAPI()
    app.include_router(audio_resend_endpoint.router)
    app.dependency_overrides[audio_resend_endpoint._owner] = lambda: UID
    phone.on = True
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


def test_switched_off_nothing_is_listed_taken_or_read(http, phone, monkeypatch):
    phone.on = False
    monkeypatch.setattr(audio_resend, 'read', Mock(side_effect=AssertionError('read while off')))
    assert http.get(PATH).status_code == 404
    assert http.post(f'{PATH}/0.w{"0" * 15}', files=_parts(phone)).status_code == 404
    assert http.post(f'{PATH}/0/held', json={'windows': 1, 'seconds': 1}).status_code == 404
    assert phone.world.stored == {}


@pytest.mark.parametrize('name', ['..', 'x.wav', 'audio.bin', 'a\\b_1790000000.bin'])
def test_a_name_that_is_no_recording_is_refused(http, phone, name):
    assert http.post(f'{PATH}/{phone.window}', files=[('files', (name, b'x'))]).status_code == 400


def test_a_name_without_a_device_is_taken_like_any_other(http, phone):
    files = [('files', (f'{int(START)}.bin', struct.pack('<I', 5) + b'\xff' * 5))]
    answer = http.post(f'{PATH}/{phone.window}', files=files)
    assert (answer.status_code, answer.json()) == (200, {'result': 'unproven'})


def test_the_same_name_twice_is_refused(http, phone):
    assert http.post(f'{PATH}/{phone.window}', files=_parts(phone) + _parts(phone, FILES[:1])).status_code == 400
    assert phone.world.stored == {}


@pytest.mark.parametrize(
    'count, size', [(audio_resend_endpoint.MAX_FILES + 1, 1), (2, audio_resend_endpoint.MAX_BODY // 2 + 1)]
)
def test_an_upload_over_the_limits_is_refused_before_it_is_read(http, phone, monkeypatch, count, size):
    monkeypatch.setattr(audio_resend_endpoint, '_receive', Mock(side_effect=AssertionError('taken')))
    files = [('files', (f'audio_omi_pcm16_16000_1_fs160_{int(START) + i}.bin', b'x' * size)) for i in range(count)]
    assert http.post(f'{PATH}/{phone.window}', files=files).status_code in (400, 413)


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
    assert TestClient(app).get(PATH).status_code == 401


# The operator's script.


def _piece(number, start, seconds=10.0):
    return {'key': f'{number:064x}', 'start': start, 'end': start + seconds, 'session': SESSION} | {
        'conversation_id': CID,
        'segments': 1,
    }


def test_stretches_hold_what_one_upload_can_carry():
    pieces = [_piece(i, START + 60 * i, 60.0) for i in range(7)] + [_piece(9, START + 460)]
    spans = [(w['start'] - START, w['end'] - START, len(w['pieces'])) for _, w in loader.windows(pieces)]
    assert spans == [(0, 300, 5), (300, 420, 2), (460, 470, 1)]
    assert loader.windows(pieces) == loader.windows(pieces[::-1])


def _listed(number, start, segments=1):
    return {'key': f'{number:064x}', 'capture_start': start, 'capture_end': start + 10, 'segments': segments}


def _recorded(*numbers, uid=UID, session=SESSION, consent=0, **fields):
    pieces = [{'key': f'{i:064x}', 'start': START + 1000 * i, 'end': START + 1000 * i + 10} for i in numbers]
    return {
        'uid': uid,
        'session': session,
        'consent': consent,
        'pieces': [{**p, 'segments': 1, **fields} for p in pieces],
    }


def _calls(**changes):
    calls = {
        'consent': Mock(return_value=0),
        'published': Mock(return_value=(CID, [])),
        'owns': Mock(return_value=True),
        'in_place': Mock(return_value=True),
        'transient': go_session_audio.transient,
        'write': Mock(),
        'clear': Mock(),
        'sleep': Mock(),
    }
    return loader.Calls(**{**calls, **changes})


def test_the_input_keeps_workerds_own_times_and_lines(phone):
    assert phone.recorded == [
        {
            **{'uid': UID, 'session': SESSION, 'consent': 0},
            'pieces': [{name: piece[name] for name in ('key', 'start', 'end', 'segments')} for piece in phone.pieces],
        }
    ]


def test_recording_leaves_out_who_and_what_gets_no_list():
    rows = [{'uid': UID, 'session': SESSION, 'keys': [f'{i:064x}' for i in (1, 2)]}]
    calls = _calls(published=Mock(return_value=(CID, [_listed(1, START), _listed(3, START)])))
    totals, recorded = loader.run(rows, calls, step=loader.record)
    assert totals == {'owners': 1, 'sessions': 1, 'pieces': 1, 'not_listed_pieces': 1}
    assert [piece['key'] for piece in recorded[0][0]['pieces']] == [f'{1:064x}']
    for nobody in ({'consent': Mock(return_value=None)}, {'published': Mock(return_value=None)}):
        assert loader.run(rows, _calls(**nobody), step=loader.record)[1] == {0: []}
    assert loader.run(rows, _calls(in_place=Mock(return_value=False)), step=loader.record)[1] == {0: []}


def test_the_list_holds_the_recorded_pieces_that_are_still_the_sessions_own(monkeypatch):
    monkeypatch.setattr(loader, 'PAGE_WINDOWS', 2)
    listed = [_listed(i, START + 1000 * i) for i in range(4)] + [_listed(7, START, segments=0)]
    calls = _calls(
        consent=Mock(return_value=7),
        published=lambda _uid, session: (CID, listed) if session == SESSION else None,
        owns=lambda _uid, _session, keys: f'{8:064x}' not in keys,  # Its staging entry is gone, or sync was off.
    )
    # 0 to 2 are listed, 3 was not recorded, 4 and 5 were settled by a save, 7 has no lines.
    rows = [_recorded(0, 1, 2, 4, 5, 7, 8, consent=7), _recorded(9, session='gone', consent=7)]
    totals, _ = loader.run(rows, calls)
    written = [(call.args[1], len(call.args[2]), *call.kwargs.values()) for call in calls.write.call_args_list]
    assert written == [(2, 1, True, 7), (1, 2, False, 7), (0, 2, False, 7)]  # The last page first.
    calls.clear.assert_called_once_with(UID, 3)  # Pages of a longer list written earlier.
    assert totals == {
        **{'owners': 1, 'pieces': 5, 'pages': 3, 'windows': 5, 'sessions_gone': 1},
        **{'recorded_pieces': 2, 'left_out_pieces': 2},
    }
    (window,) = calls.write.call_args_list[0].args[2].values()
    assert window == {
        **{'start': START + 5000, 'end': START + 5010, 'attempts': 0},
        'pieces': [
            {'key': f'{5:064x}', 'start': START + 5000, 'end': START + 5010}
            | {'session': SESSION, 'conversation_id': CID, 'segments': 1}
        ],
    }


def test_a_wrong_recorded_time_or_line_count_stores_nothing_it_should_not(phone):
    for piece in phone.recorded[0]['pieces']:
        piece['start'] += 1
    phone.load(phone.recorded)
    assert phone.send() == 'unproven' and phone.world.stored == {}


def test_an_owner_who_switched_cloud_sync_after_the_recording_gets_no_list(phone):
    phone.world.user['speaker_auto_enroll_privacy_version'] = 1  # Off and on again.
    totals, _ = phone.load(phone.recorded)
    assert totals == {'switched_owners': 1} and phone.pages == {}


def test_a_rerun_that_finds_nothing_takes_the_old_list_back(phone):
    phone.world.chunks = []
    totals, _ = phone.load(phone.recorded)
    assert totals == {'left_out_pieces': 2, 'owners_without_pieces': 1} and phone.pages == {}


def test_owners_who_are_left_alone_or_left_out_get_no_list():
    rows, calls = [_recorded(1)], _calls(consent=Mock(return_value=None))
    assert loader.run(rows, calls)[0] == {'left_alone_owners': 1}
    calls.clear.assert_not_called()
    for done in ((), {0}):  # A newer leave-out file takes back what this very run wrote, too.
        calls = _calls()
        assert loader.run(rows, calls, leave_out={UID, 'stranger'}, done=done)[0] == {'left_out_owners': 1}
        calls.clear.assert_called_once_with(UID)
        calls.write.assert_not_called()
        calls.published.assert_not_called()


@pytest.mark.parametrize('gone', ['deleted', 'tombstone', 'merged'])
def test_a_deleted_or_merged_recording_is_not_listed(phone, gone):
    rows = phone.world.client.rows
    if gone == 'tombstone':
        rows[('users', UID, 'deleted_conversations', CID)] = {'deleted': True}
    else:
        phone.world.row['deleted'] = True
    if gone == 'merged':
        rows[('users', UID, 'conversations', 'survivor')] = {'id': 'survivor', 'status': 'completed'}
        phone.world.row['sync_merged_into'] = 'survivor'
    assert phone.load(phone.recorded)[0] == {'left_out_sessions': 1, 'owners_without_pieces': 1}
    assert phone.pages == {}


def test_a_call_that_fails_is_tried_again_and_one_owner_never_ends_the_run():
    answers = {'a': 0, 'b': 0, 'c': 0}

    def published(uid, _session):
        answers[uid] += 1
        if uid == 'b' or (uid == 'a' and answers[uid] < 3):
            raise ConnectionError('cut')
        return CID, [_listed(1, START)]

    calls, finished = _calls(published=published), []
    totals, _ = loader.run([_recorded(1, uid=uid) for uid in answers], calls, finished=finished.append)
    assert answers == {'a': 3, 'b': len(loader.WAITS) + 1, 'c': 1}
    assert {name: totals[name] for name in ('owners', 'failed_owners', 'error_ConnectionError', 'stopped')} == {
        **{'owners': 2, 'failed_owners': 1, 'error_ConnectionError': 1},
        'stopped': 0,
    }
    assert sorted(finished) == [0, 2]
    broken = _calls(published=Mock(side_effect=KeyError('a bug')))
    assert loader.run([_recorded(1)], broken)[0]['error_KeyError'] == 1 == broken.published.call_count


def test_a_run_stops_when_everything_fails():
    calls = _calls(consent=Mock(side_effect=ConnectionError('down')))
    totals, _ = loader.run([_recorded(1, uid=f'u{i}') for i in range(500)], calls)
    assert totals['stopped'] == 1 and totals['failed_owners'] == loader.STOP_AFTER
    assert calls.consent.call_count < 500


def test_an_owner_with_more_pages_than_a_phone_reads_gets_none(monkeypatch):
    monkeypatch.setattr(loader, 'PAGE_WINDOWS', 1)
    monkeypatch.setattr(loader, 'PAGES', 2)
    calls = _calls()
    assert loader.run([_recorded(1, 2, 3)], calls)[0] == {'failed_owners': 1, 'error_ValueError': 1}
    calls.write.assert_not_called()


@pytest.fixture
def script(tmp_path, monkeypatch, capsys):
    """The command itself, over one owner's row and with every call to a server replaced."""
    files = {name: tmp_path / name for name in ('pieces', 'names', 'progress', 'out')}
    files['pieces'].write_text(json.dumps(_recorded(1)) + '\n')
    files['names'].write_text('stranger\n')
    calls = _calls()
    for module, name, call in (
        (audio_resend, 'consent', calls.consent),
        (audio_resend, 'write', calls.write),
        (audio_resend, 'clear', calls.clear),
        (go_session, 'unsaved_audio', calls.published),
        (go_session, 'owns_pieces', calls.owns),
        (go_session_audio, 'in_place', calls.in_place),
    ):
        monkeypatch.setattr(module, name, call)

    def main(*options):
        paths = ['--input', str(files['pieces']), '--leave-out', str(files['names'])]
        monkeypatch.setattr('sys.argv', ['x', *paths, *map(str, options)])
        code = loader.main()
        return code, json.loads(capsys.readouterr().out)

    main.files, main.calls = files, calls
    main.digest = lambda: hashlib.sha256(files['pieces'].read_bytes()).hexdigest()
    return main


def test_only_the_approved_input_is_written(script):
    counts = {'owners': 1, 'pages': 1, 'pieces': 1, 'recorded_pieces': 1, 'windows': 1}
    approved, progress = script.digest(), ('--progress', script.files['progress'])
    assert script() == (0, {'mode': 'dry_run', 'input': approved, **counts})
    script.calls.write.assert_not_called()
    script.calls.clear.assert_not_called()
    with pytest.raises(SystemExit):
        script('--apply', approved)  # Without a progress file.
    script.files['pieces'].write_text(json.dumps(_recorded(1)) + ' \n')
    with pytest.raises(SystemExit):
        script(*progress, '--apply', approved)
    assert script(*progress, '--apply', script.digest())[1] == {'mode': 'apply', 'input': script.digest(), **counts}
    script.calls.write.assert_called_once()
    script.files['names'].write_text('')
    with pytest.raises(SystemExit):
        script()
    assert loader.PAGES == audio_resend.PAGES == audio_resend_endpoint.MAX_PAGE + 1


def test_a_run_goes_on_where_it_stopped(script):
    rows = [_recorded(1, uid=uid) for uid in ('a', 'b', 'c')]
    script.files['pieces'].write_text(''.join(json.dumps(row) + '\n' for row in rows))
    options = ('--progress', script.files['progress'], '--apply', script.digest())
    script.calls.consent.side_effect = lambda uid: 0 if uid != 'b' else {}['down']
    code, said = script(*options)
    assert (code, said['owners'], said['failed_owners']) == (1, 2, 1)
    progress = script.files['progress']
    assert sorted(progress.read_text().splitlines()[1:]) == ['0', '2'] and progress.stat().st_mode & 0o777 == 0o600
    progress.write_text(progress.read_text() + '1')  # Cut off in the middle of a line.
    script.calls.consent.side_effect = None
    code, said = script(*options)
    assert (code, said['owners'], said['done_before_owners']) == (0, 1, 2)
    assert [call.args[0] for call in script.calls.write.call_args_list].count('b') == 1
    assert sorted(progress.read_text().splitlines()[1:]) == ['0', '1', '2']
    script.files['pieces'].write_text(json.dumps(rows[0]) + '\n')
    with pytest.raises(SystemExit):
        script('--progress', progress, '--apply', script.digest())


def test_the_command_records_a_private_input_for_the_next_step(script):
    script.calls.published.return_value = (CID, [_listed(1, START + 1000)])
    script.files['names'].write_text('')  # Made after this step, so it may not be there yet.
    script.files['pieces'].write_text(json.dumps({'uid': UID, 'session': SESSION, 'keys': [f'{1:064x}']}) + '\n')
    out = script.files['out']
    code, said = script('--record', out)
    assert code == 0 and said['output'] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert json.loads(out.read_text()) == _recorded(1) and out.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        script('--record', out)
    script.files['names'].write_text('stranger')
    with pytest.raises(SystemExit):
        script()  # Keys alone are no input for a list.
    script.calls.write.assert_not_called()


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


def test_taking_a_list_back_removes_every_page(monkeypatch):
    client = Mock()
    monkeypatch.setattr(audio_resend, 'get_firestore_client', lambda: client)
    audio_resend.clear(UID)
    assert client.batch().delete.call_count == audio_resend.PAGES
    audio_resend.clear(UID, 98)
    assert client.batch().delete.call_count == audio_resend.PAGES + 2
    assert client.batch().commit.call_count == 2
