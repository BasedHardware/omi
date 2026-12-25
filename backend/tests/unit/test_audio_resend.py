"""A phone sends a recording's sound again: it is stored only where it is proven, and never twice."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import struct
from unittest.mock import Mock

from fastapi import FastAPI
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
from utils.batch_pipeline import go_session, resent_audio
from utils.batch_pipeline.capture_decode import decode_units
from utils.other import endpoints as auth
from utils.other import storage
from utils.sync import audio_resend_endpoint

SECOND = 16000


def _sound(seconds, seed):
    return b''.join(struct.pack('<h', (i * 31 + seed * 997) % 20011 - 10000) for i in range(int(seconds * SECOND)))


def _file(folder, at, seconds, seed):
    """A phone's own file: length-prefixed frames under the name that carries its start."""
    path = folder / f'audio_omi_pcm16_16000_1_fs160_{int(START) + at}.bin'
    pcm = _sound(seconds, seed)
    path.write_bytes(b''.join(struct.pack('<I', 320) + pcm[i : i + 320] for i in range(0, len(pcm), 320)))
    return str(path)


# Three files, a pause of two seconds between the last two.
FILES = ((0, 10, 1), (10, 8, 2), (20, 6, 3))


def _files(folder, files=FILES):
    folder.mkdir(exist_ok=True)
    return [_file(folder, *file) for file in files]


class Phone:
    """The pieces the first upload was cut into, the server's list of them, and what the phone still has."""

    def __init__(self, world, tmp_path, monkeypatch):
        self.world, self.folder, self.monkeypatch, self.stored_chunks = world, tmp_path, monkeypatch, []
        # The first upload was cut every 15 seconds, so one piece starts inside a file and one spans the pause.
        first = list(decode_units(_files(tmp_path / 'first'), max_seconds=15))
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
        world.chunks = [{'key': p['key']} for p in self.pieces]
        world.states = {p['key']: 'staged_missing' for p in self.pieces}
        self.pages = {}
        listed = [
            {'key': p['key'], 'capture_start': p['start'], 'capture_end': p['end'], 'segments': 1} for p in self.pieces
        ]
        rows = [{'uid': UID, 'session': SESSION, 'keys': [p['key'] for p in self.pieces]}]
        loader.run(rows, lambda uid, session: (CID, listed), resent_audio.in_place, lambda _uid: 0, write=self._write)
        monkeypatch.setattr(audio_resend, 'account_deletion_firestore_client', lambda: world.client)
        monkeypatch.setattr(audio_resend, 'read', lambda uid, page: self.pages.get(page) if uid == UID else None)
        monkeypatch.setattr(audio_resend, '_update', self._update)
        monkeypatch.setattr(storage, 'list_audio_chunks', lambda uid, cid, **_options: list(self.stored_chunks))

    def _write(self, uid, page, windows, *, last, consent):
        assert uid == UID
        self.pages[page] = {'windows': windows, 'last': last, 'consent': consent}

    def _update(self, _uid, page, change):
        ((path, value),) = change.items()
        if path == 'phone':
            self.pages[page]['phone'] = value
            return
        _, name, *rest = path.split('.')
        if rest:
            self.pages[page]['windows'][name]['attempts'] += value.value
        else:
            assert value is firestore.DELETE_FIELD
            self.pages[page]['windows'].pop(name)

    @property
    def window(self):
        ((name, _),) = self.pages[0]['windows'].items()
        return f'0.{name}'

    @property
    def asked(self):
        return len(self.pages[0]['windows'])

    def send(self, files=FILES, uid=UID, window=None):
        return resent_audio.receive(uid, window or self.window, _files(self.folder / 'again', files))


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
def next_account(phone, monkeypatch):
    """The phone's second account after a sign-out: it wants stretches of the very same time."""
    phone.world.client.rows[('users', OTHER)] = {'private_cloud_sync_enabled': True}
    theirs = list(decode_units(_files(phone.folder / 'theirs', ((0, 10, 5), (10, 8, 6), (20, 6, 7))), max_seconds=15))
    pieces = [
        {**piece, 'key': go_session.chunk_key(OTHER.encode(), unit.wav, unit.capture_at)}
        for piece, unit in zip(phone.pieces, theirs)
    ]
    window = {'start': START, 'end': START + 26, 'attempts': 0, 'pieces': pieces}
    pages = {OTHER: {'windows': {'wother': window}, 'last': True, 'consent': 0}, UID: phone.pages[0]}
    monkeypatch.setattr(audio_resend, 'read', lambda uid, page: pages[uid] if page == 0 else None)
    monkeypatch.setattr(audio_resend, '_update', lambda *_args: None)
    monkeypatch.setattr(go_session, 'owns_pieces', Mock(side_effect=AssertionError('nothing was proven')))
    return pages[OTHER]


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

    prove = resent_audio.prove
    if when == 'before the upload':
        change()
        monkeypatch.setattr(resent_audio, 'prove', Mock(side_effect=AssertionError('decoded')))
    else:
        monkeypatch.setattr(resent_audio, 'prove', lambda *args: (prove(*args), change())[0])
    assert phone.send() == 'later'
    assert phone.world.stored == {} and phone.world.projected == [] and phone.asked == 1
    assert resent_audio.wanted(UID, 0) == ([], None)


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
    from utils.batch_pipeline import go_session_audio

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


def test_an_update_never_recreates_a_page_the_account_wipe_removed(monkeypatch):
    page = Mock()
    monkeypatch.setattr(audio_resend, '_page', lambda *_args: page)
    monkeypatch.setattr(audio_resend, 'get_firestore_client', Mock())
    audio_resend.finish(UID, 0, 'wa')
    audio_resend.missed(UID, 0, 'wa')
    done, missed = [call.args[0] for call in page.update.call_args_list]
    assert done == {'windows.wa': firestore.DELETE_FIELD} and missed['windows.wa.attempts'].value == 1
    page.update.side_effect = NotFound('wiped')
    audio_resend.finish(UID, 0, 'wa')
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


def test_the_list_holds_only_asked_pieces_workerd_still_lists(monkeypatch):
    monkeypatch.setattr(loader, 'PAGE_WINDOWS', 2)
    listed = [_listed(i, START + 1000 * i) for i in range(6)] + [_listed(7, START, segments=0)]
    written = []
    asked = [f'{i:064x}' for i in (0, 1, 2, 3, 4, 7, 8)]  # 5 is stored or not missing, 8 was settled by a save.
    totals = loader.run(
        [{'uid': UID, 'session': SESSION, 'keys': asked}, {'uid': UID, 'session': 'gone', 'keys': ['f' * 64]}],
        lambda _uid, session: (CID, listed) if session == SESSION else None,
        lambda _uid, _session, conversation_id: conversation_id == CID,
        lambda _uid: 7,
        write=lambda uid, page, windows, last, consent: written.append((page, windows, last, consent)),
    )
    assert [(page, len(windows), last, consent) for page, windows, last, consent in written] == [
        (2, 1, True, 7),
        (1, 2, False, 7),
        (0, 2, False, 7),
    ]
    assert totals == {
        **{'owners': 1, 'pieces': 5, 'pages': 3, 'windows': 5},
        **{'left_out_pieces': 1, 'not_listed_pieces': 2},
    }
    (window,) = written[0][1].values()
    assert window['pieces'][0]['conversation_id'] == CID and window['pieces'][0]['segments'] == 1


ROWS = [{'uid': UID, 'session': SESSION, 'keys': ['1' * 64]}]


def test_owners_who_are_left_alone_or_left_out_get_no_list():
    write, published, clear = Mock(), Mock(), Mock()
    assert loader.run(ROWS, published, None, lambda _uid: None, write=write, clear=clear) == {'left_alone_owners': 1}
    clear.assert_not_called()
    out = loader.run(ROWS, published, None, lambda _uid: 0, leave_out={UID, 'stranger'}, write=write, clear=clear)
    assert out == {'left_out_owners': 1}
    clear.assert_called_once_with(UID)  # A list written earlier is taken back.
    write.assert_not_called()
    published.assert_not_called()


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
    write = Mock()
    listed = lambda _uid, _session: (CID, [_listed(1, START)])
    totals = loader.run(ROWS, listed, resent_audio.in_place, lambda _uid: 0, write=write)
    assert totals == {'left_out_sessions': 1, 'owners_without_pieces': 1}
    write.assert_not_called()


def test_only_the_approved_input_is_written(tmp_path, monkeypatch, capsys):
    pieces, names = tmp_path / 'pieces.jsonl', tmp_path / 'names.txt'
    pieces.write_text(json.dumps(ROWS[0]))
    names.write_text('stranger\n')
    asked = []
    monkeypatch.setattr(loader, 'run', lambda *_args, write=None, **_options: asked.append(write) or loader.Counter())
    base = ['x', '--input', str(pieces), '--leave-out', str(names)]
    digest = hashlib.sha256(pieces.read_bytes()).hexdigest()
    monkeypatch.setattr('sys.argv', base)
    loader.main()
    assert json.loads(capsys.readouterr().out) == {'mode': 'dry_run', 'input': digest}
    monkeypatch.setattr('sys.argv', [*base, '--apply', digest])
    loader.main()
    assert asked == [None, audio_resend.write]
    pieces.write_text(json.dumps(ROWS[0]) + ' ')
    with pytest.raises(SystemExit):
        loader.main()
    names.write_text('')
    monkeypatch.setattr('sys.argv', base)
    with pytest.raises(SystemExit):
        loader.main()
    assert len(asked) == 2 and loader.PAGES == audio_resend.PAGES == audio_resend_endpoint.MAX_PAGE + 1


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
    client.batch().commit.assert_called_once_with()
