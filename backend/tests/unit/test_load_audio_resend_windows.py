"""The operator's script that writes which stretches a phone is asked for: only what is still allowed, and never half."""

from datetime import datetime, timezone
import hashlib
import json
import os
from threading import Barrier
import time
from unittest.mock import Mock

import pytest

from database import audio_resend
from scripts import load_audio_resend_windows as loader
from tests.unit.test_audio_resend import phone  # noqa: F401
from tests.unit.test_go_session_audio import CID, SESSION, START, UID, world  # noqa: F401
from utils.batch_pipeline import go_session_audio
from utils.sync import audio_resend_endpoint

LINES = loader.LINES  # Before a test replaces it.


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


def _key(number):
    return f'{number:064x}'


def _asked(*numbers, uid=UID, session=SESSION):
    return {'uid': uid, 'session': session, 'keys': [_key(i) for i in numbers]}


def _now(*numbers, seconds=10):
    return CID, [[_key(i), START + 1000 * i, START + 1000 * i + seconds] for i in numbers]


def _calls(**changes):
    calls = {
        'consent': Mock(return_value=0),
        'published': Mock(return_value=_now(1, 2, 3)),
        'in_place': Mock(return_value=True),
        'transient': go_session_audio.transient,
        'write': Mock(),
        'clear': Mock(),
        'sleep': Mock(),
    }
    return loader.Calls(**{**calls, **changes})


def test_the_list_holds_the_asked_pieces_that_the_answers_name(monkeypatch):
    monkeypatch.setattr(loader, 'PAGE_WINDOWS', 2)
    conversation, listed = _now(0, 1, 2, 3, 4, 5)
    listed.append([_key(7), START, START])  # No time at all. 3 was not asked for, and 8 is not in the answers.
    calls = _calls(published=lambda _uid, session: (conversation, listed) if session == SESSION else None)
    totals = loader.run([_asked(0, 1, 2, 4, 5, 7, 8), _asked(9, 10, session='gone')], calls)
    written = [(call.args[1], len(call.args[2]), *call.kwargs.values()) for call in calls.write.call_args_list]
    assert written == [(2, 1, True, 0), (1, 2, False, 0), (0, 2, False, 0)]  # The last page first.
    calls.clear.assert_called_once_with(UID, 3)  # Pages of a longer list written earlier.
    assert totals == {
        **{'owners': 1, 'pieces': 5, 'pages': 3, 'windows': 5},
        **{'left_out_sessions': 1, 'left_out_pieces': 4},
    }
    (window,) = calls.write.call_args_list[0].args[2].values()
    assert window == {
        **{'start': START + 5000, 'end': START + 5010, 'attempts': 0},
        'pieces': [
            {'key': _key(5), 'start': START + 5000, 'end': START + 5010}
            | {'session': SESSION, 'conversation_id': CID, 'segments': loader.LINES}
        ],
    }


def test_a_wrong_time_stores_nothing(phone):
    conversation, pieces = phone.answers[UID, SESSION]
    phone.answers[UID, SESSION] = conversation, [[key, start + 1, end] for key, start, end in pieces]
    phone.load(phone.recorded)
    assert phone.send() == 'unproven' and phone.world.stored == {}


def test_without_a_line_count_only_the_lines_that_are_left_are_stored(phone, monkeypatch):
    monkeypatch.setattr(loader, 'LINES', LINES)
    phone.load(phone.recorded)
    phone.world.row['transcript_segments'].pop()  # Nothing tells the server that this line was there.
    phone.send()
    assert phone.world.stored == {'1790000001.000': (1.0, 'standard')}  # Not the whole piece, and nothing of the other.


@pytest.mark.parametrize('version, listed', [(None, True), (0, True), (1, False), (7, False)])
def test_only_owners_who_never_switched_cloud_sync_get_a_list(phone, version, listed):
    phone.world.user.pop('speaker_auto_enroll_privacy_version', None)
    if version is not None:
        phone.world.user['speaker_auto_enroll_privacy_version'] = version
    totals = phone.load(phone.recorded)
    assert bool(phone.pages) == listed == bool(totals['owners'])  # A list written earlier is taken back.
    assert totals['switched_owners'] == (not listed)


@pytest.mark.parametrize('version', ['0', None, 0.0, False])
def test_a_consent_version_that_cannot_be_read_stops_the_whole_run(phone, version):
    phone.world.user['speaker_auto_enroll_privacy_version'] = version
    calls = _calls(consent=audio_resend.consent)
    totals = loader.run([_asked(1), *(_asked(1, uid=f'u{i}') for i in range(500))], calls)
    assert totals['stopped'] == 1 and totals['error_VersionUnread'] == totals['failed_owners'] == 1
    assert totals['left_alone_owners'] < 500
    calls.write.assert_not_called()
    calls.clear.assert_not_called()


def test_a_consent_version_that_stays_unreachable_stops_the_whole_run():
    calls = _calls(consent=Mock(side_effect=ConnectionError('down')))
    totals = loader.run([_asked(1, uid=f'u{i}') for i in range(500)], calls)
    assert totals['stopped'] == 1 and totals['failed_owners'] == totals['error_VersionUnread'] >= 1
    assert calls.consent.call_count < 500 * (len(loader.WAITS) + 1)  # Not everyone was tried.
    calls.write.assert_not_called()


def test_a_rerun_that_finds_nothing_takes_the_old_list_back(phone):
    phone.answers.clear()
    totals = phone.load(phone.recorded)
    assert totals == {'left_out_sessions': 1, 'left_out_pieces': 2, 'owners_without_pieces': 1} and phone.pages == {}


def test_owners_who_are_left_alone_or_left_out_get_no_list():
    rows, calls = [_asked(1)], _calls(consent=Mock(return_value=None))
    assert loader.run(rows, calls) == {'left_alone_owners': 1}
    calls.clear.assert_not_called()
    for done in ((), {0}):  # A newer leave-out file takes back what this very run wrote, too.
        calls = _calls()
        assert loader.run(rows, calls, leave_out={UID, 'stranger'}, done=done) == {'left_out_owners': 1}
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
    assert phone.load(phone.recorded) == {'moved_sessions': 1, 'left_out_pieces': 2, 'owners_without_pieces': 1}
    assert phone.pages == {}


def test_a_call_that_fails_is_tried_again_and_one_owner_never_ends_the_run():
    answers = {'a': 0, 'b': 0, 'c': 0}

    def in_place(uid, *_session):
        answers[uid] += 1
        if uid == 'b' or (uid == 'a' and answers[uid] < 3):
            raise ConnectionError('cut')
        return True

    calls, finished = _calls(in_place=in_place), []
    rows = [_asked(1, uid=uid) for uid in answers]
    totals = loader.run(rows, calls, finished=lambda *owner: finished.append(owner))
    assert answers == {'a': 3, 'b': len(loader.WAITS) + 1, 'c': 1}
    assert {name: totals[name] for name in ('owners', 'failed_owners', 'error_ConnectionError', 'stopped')} == {
        **{'owners': 2, 'failed_owners': 1, 'error_ConnectionError': 1},
        'stopped': 0,
    }
    assert sorted(finished) == [(0, True), (2, True)]
    broken = _calls(in_place=Mock(side_effect=KeyError('a bug')))
    assert loader.run([_asked(1)], broken)['error_KeyError'] == 1 == broken.in_place.call_count


def test_no_list_is_live_and_uncounted_because_the_pages_of_a_longer_one_stay():
    order = Mock()
    order.clear.side_effect = ConnectionError('down')
    totals = loader.run([_asked(1)], _calls(write=order.write, clear=order.clear))
    assert totals['failed_owners'] == 1 and order.write.call_count == 0
    order.clear.side_effect = None
    order.reset_mock()
    assert loader.run([_asked(1)], _calls(write=order.write, clear=order.clear))['owners'] == 1
    assert [name for name, _, _ in order.mock_calls] == ['clear', 'write']  # Nothing that can fail comes after.


def test_a_run_stops_when_everything_fails():
    calls = _calls(in_place=Mock(side_effect=ConnectionError('down')))
    totals = loader.run([_asked(1, uid=f'u{i}') for i in range(500)], calls)
    assert totals['stopped'] == 1 and totals['failed_owners'] >= loader.STOP_AFTER
    assert calls.in_place.call_count < 500 * (len(loader.WAITS) + 1)  # Not everyone was tried.


def test_a_run_that_stops_still_notes_the_lists_under_way():
    started, noted = Barrier(loader.WORKERS), []

    def consent(uid):
        if uid == 'unreadable':
            started.wait(5)
            raise ValueError
        return 0

    def published(*_args):
        started.wait(5)  # Everyone else is being looked at while the run stops.
        time.sleep(0.05)
        return _now(1)

    calls = _calls(consent=consent, published=published)
    owners = ['unreadable', *(f'u{i}' for i in range(40))]
    totals = loader.run([_asked(1, uid=uid) for uid in owners], calls, finished=lambda *owner: noted.append(owner))
    assert totals['stopped'] == 1 and calls.write.call_count == totals['owners'] == loader.WORKERS - 1
    assert sorted(noted) == [(number, True) for number in range(1, loader.WORKERS)]


@pytest.mark.parametrize('now, reason', [(None, 'left_alone_owners'), (1, 'switched_owners')])
@pytest.mark.parametrize('written', [0, 1])
def test_an_account_that_changes_before_a_page_is_written_gets_no_list(monkeypatch, now, reason, written):
    monkeypatch.setattr(loader, 'PAGE_WINDOWS', 1)
    calls = _calls(consent=Mock(side_effect=[0] * (1 + written) + [now]))
    noted = []
    totals = loader.run([_asked(1, 2)], calls, finished=lambda *owner: noted.append(owner))
    assert totals[reason] == 1 and totals['owners'] == 0 and noted == [(0, False)]
    assert [call.args[1] for call in calls.write.call_args_list] == [1][:written]  # Never the first page.
    taken_back = [call for call in calls.clear.call_args_list if call.args[1] == 0]
    assert len(taken_back) == (now is not None)  # A list that a hold may cover stays as it is.


def test_an_owner_with_more_pages_than_a_phone_reads_gets_none(monkeypatch):
    monkeypatch.setattr(loader, 'PAGE_WINDOWS', 1)
    monkeypatch.setattr(loader, 'PAGES', 2)
    calls = _calls()
    assert loader.run([_asked(1, 2, 3)], calls) == {'failed_owners': 1, 'error_ValueError': 1}
    calls.write.assert_not_called()


@pytest.fixture
def script(tmp_path, monkeypatch, capsys):
    """The command itself, over one owner's row and with every call to a server replaced."""
    files = {name: tmp_path / name for name in ('pieces', 'never', 'names', 'progress', 'answers')}
    files['pieces'].write_text(json.dumps(_asked(1)) + '\n')
    files['never'].write_text('uid,why\nstranger,x\nunresolved,x\n')
    files['names'].write_text('stranger\n')
    calls = _calls()
    for module, name, call in (
        (audio_resend, 'consent', calls.consent),
        (audio_resend, 'write', calls.write),
        (audio_resend, 'clear', calls.clear),
        (go_session_audio, 'in_place', calls.in_place),
    ):
        monkeypatch.setattr(module, name, call)

    def main(*options, answers=True, names=True, never=True):
        paths = ['--input', files['pieces'], *(['--leave-out', files['names']] if names else [])]
        paths += ['--never', files['never']] if never else []
        if answers:
            rows = [json.loads(line) for line in files['pieces'].read_text().splitlines()]
            head = {'input': main.digest(), 'asked': sum(len(row['keys']) for row in rows), 'at': time.time()}
            fields = [{name: row[name] for name in ('uid', 'session')} for row in rows]
            said = [{**row, 'conversation_id': CID, 'pieces': _now(1)[1]} for row in fields]
            files['answers'].write_text(''.join(json.dumps(line) + '\n' for line in [{**head, **main.head}, *said]))
            paths += ['--answers', files['answers']]
        monkeypatch.setattr('sys.argv', ['x', *map(str, [*paths, *options])])
        code = loader.main()
        return code, json.loads(capsys.readouterr().out)

    main.files, main.calls, main.head = files, calls, {}
    main.digest = lambda: hashlib.sha256(files['pieces'].read_bytes()).hexdigest()
    return main


def test_only_the_approved_input_is_written(script):
    counts = {'owners': 1, 'pages': 1, 'pieces': 1, 'windows': 1}
    approved, progress = script.digest(), ('--progress', script.files['progress'], '--per-day', 1, '--total', 1)
    assert script() == (0, {'mode': 'dry_run', 'input': approved, **counts})
    script.calls.write.assert_not_called()
    script.calls.clear.assert_not_called()
    for missing in ((0, 2), (2, 4), (4, 6)):  # Without a progress file or one of the limits.
        with pytest.raises(SystemExit):
            script(*progress[: missing[0]], *progress[missing[1] :], '--apply', approved)
    script.files['pieces'].write_text(json.dumps(_asked(1)) + ' \n')
    with pytest.raises(SystemExit):
        script(*progress, '--apply', approved)
    assert script(*progress, '--apply', script.digest())[1] == {'mode': 'apply', 'input': script.digest(), **counts}
    script.calls.write.assert_called_once()
    script.files['names'].write_text('')
    with pytest.raises(SystemExit):
        script()
    assert loader.PAGES == audio_resend.PAGES == audio_resend_endpoint.MAX_PAGE + 1


def test_a_run_goes_on_where_it_stopped(script):
    rows = [_asked(1, uid=uid) for uid in ('a', 'b', 'c')]
    script.files['pieces'].write_text(''.join(json.dumps(row) + '\n' for row in rows))
    options = ('--progress', script.files['progress'], '--per-day', 9, '--total', 9, '--apply', script.digest())
    script.calls.in_place.side_effect = lambda uid, *_session: uid != 'b' or {}['down']
    code, said = script(*options)
    assert (code, said['owners'], said['failed_owners']) == (1, 2, 1)
    progress = script.files['progress']
    assert (
        sorted(line.split()[0] for line in progress.read_text().splitlines()[1:]) == ['0', '2']
        and progress.stat().st_mode & 0o777 == 0o600
    )
    progress.write_text(progress.read_text() + '1')  # Cut off in the middle of a line.
    script.calls.in_place.side_effect = None
    code, said = script(*options)
    assert (code, said['owners'], said['done_before_owners']) == (0, 1, 2)
    assert [call.args[0] for call in script.calls.write.call_args_list].count('b') == 1
    assert sorted(line.split()[0] for line in progress.read_text().splitlines()[1:]) == ['0', '1', '2']
    script.files['pieces'].write_text(json.dumps(rows[0]) + '\n')
    with pytest.raises(SystemExit):
        script('--progress', progress, '--per-day', 9, '--total', 9, '--apply', script.digest())


def test_the_limits_count_what_earlier_runs_did(script, monkeypatch):
    script.files['pieces'].write_text(''.join(json.dumps(_asked(1, uid=f'u{i}')) + '\n' for i in range(7)))
    script.calls.consent.side_effect = lambda uid: int(uid == 'u0')  # Gets no list, so it doesn't count.
    clock = Mock(wraps=datetime)
    monkeypatch.setattr(loader, 'datetime', clock)

    def owners(day, per_day, total):
        clock.now.return_value = datetime(2026, 12, day, tzinfo=timezone.utc)
        limits = ('--per-day', per_day, '--total', total)
        code, said = script('--progress', script.files['progress'], *limits, '--apply', script.digest())
        assert code == 0
        return said.get('owners', 0), said.get('owners_not_reached', 0)

    assert owners(27, 1, 1) == (1, 5) and owners(27, 2, 9) == (1, 4) and owners(27, 2, 9) == (0, 4)
    assert owners(28, 2, 3) == (1, 3) and owners(29, 9, 3) == (0, 3) and owners(29, 9, 1) == (0, 3)
    assert [call.args[0] for call in script.calls.write.call_args_list] == ['u1', 'u2', 'u3']
    script.files['names'].write_text('stranger\nu1\nu5\n')  # Taking lists back is never put off.
    script.calls.clear.reset_mock()
    assert owners(29, 9, 3) == (0, 2)
    assert {call.args for call in script.calls.clear.call_args_list} == {('u1',), ('u5',)}


def test_more_owners_at_a_time_never_get_more_lists_than_allowed():
    calls = _calls(published=lambda *_owner: time.sleep(0.001) or _now(1))
    totals = loader.run([_asked(1, uid=f'u{i}') for i in range(60)], calls, limit=20)
    assert calls.write.call_count == totals['owners'] == 20 and totals['owners_not_reached'] == 40


@pytest.mark.parametrize(
    'head', [{'input': 'another'}, {'asked': 0}, {'at': 0}, {'at': time.time() + 9999}, {'at': time.time() - 7300}]
)
def test_answers_of_another_input_a_part_of_it_or_another_time_change_nothing(script, head):
    options = ('--progress', script.files['progress'], '--per-day', 1, '--total', 1, '--apply', script.digest())
    script.head.update(head)
    for some in ((), options):
        with pytest.raises(SystemExit, match='the answers'):
            script(*some)
    for missing in ('answers', 'names'):
        with pytest.raises(SystemExit):
            script(*options, **{missing: False})
    script.calls.write.assert_not_called()
    script.calls.clear.assert_not_called()


def test_nothing_starts_unless_the_leave_out_file_holds_everybody_who_must_not_get_a_list(script):
    names, never = script.files['names'], script.files['never']
    options = ('--progress', script.files['progress'], '--per-day', 1, '--total', 1, '--apply', script.digest())

    def refused(why, **given):
        for run in ((), options):
            with pytest.raises(SystemExit) as stopped:
                script(*run, **given)
            assert why in str(stopped.value)

    refused('2', never=False)  # argparse: it is required.
    os.utime(names, (1000, 1000))
    refused('older')
    os.utime(never, (1000, 1000))
    assert script()[0] == 0
    never.write_text('uid,why\nstranger,x\nsomebody-new,x\n')
    names.write_text('stranger\n')
    refused('1 accounts')
    for cut in ('uid,why\nstranger,x', 'uid,why\n', ''):
        never.write_text(cut)
        names.write_text('stranger\n')
        refused('empty or cut off')
    script.calls.write.assert_not_called()
    script.calls.clear.assert_not_called()


def test_lists_are_taken_back_without_answers(script):
    options = ('--progress', script.files['progress'], '--per-day', 1, '--total', 1, '--apply', script.digest())
    script.files['names'].write_text(f'stranger\n{UID}\n')
    assert script(*options, answers=False, never=False)[1]['left_out_owners'] == 1
    script.calls.clear.assert_called_once_with(UID)
    script.calls.write.assert_not_called()


def test_taking_a_list_back_removes_every_page(monkeypatch):
    client = Mock()
    monkeypatch.setattr(audio_resend, 'get_firestore_client', lambda: client)
    audio_resend.clear(UID)
    assert client.batch().delete.call_count == audio_resend.PAGES
    audio_resend.clear(UID, 98)
    assert client.batch().delete.call_count == audio_resend.PAGES + 2
    assert client.batch().commit.call_count == 2
