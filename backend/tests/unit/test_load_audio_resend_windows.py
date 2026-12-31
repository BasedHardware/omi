"""The operator's script that writes which stretches a phone is asked for: only what is still allowed, and never half."""

from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import io
import itertools
import json
import sys
from threading import Barrier, Event
from unittest.mock import Mock

import pytest

from database import audio_resend
from scripts import load_audio_resend_windows as loader
from tests.unit.test_audio_resend import phone  # noqa: F401
from tests.unit.test_go_session_audio import CID, SESSION, START, UID, world  # noqa: F401
from utils.batch_pipeline import go_session, go_session_audio
from utils.sync import audio_resend_endpoint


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


def _recorded(*numbers, uid=UID, session=SESSION, **fields):
    pieces = [{'key': f'{i:064x}', 'start': START + 1000 * i, 'end': START + 1000 * i + 10} for i in numbers]
    return {
        'uid': uid,
        'session': session,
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
            **{'uid': UID, 'session': SESSION},
            'pieces': [{name: piece[name] for name in ('key', 'start', 'end', 'segments')} for piece in phone.pieces],
        }
    ]


def test_recording_notes_every_session_once_and_goes_on_where_it_stopped():
    rows = [
        {'uid': UID, 'session': name, 'keys': [f'{i:064x}' for i in (1, 2)]} for name in ('a', 'gone', 'cut', 'old')
    ]

    def published(_uid, session):
        if session == 'cut':
            raise ConnectionError('cut')
        return (CID, [_listed(1, START), _listed(3, START)]) if session == 'a' else None

    out = io.StringIO()
    totals = loader.record(rows, {(UID, 'old')}, published, out)
    assert totals == {
        **{'sessions': 2, 'sessions_gone': 1, 'pieces': 1, 'not_listed_pieces': 1},
        **{'done_before_sessions': 1, 'failed_sessions': 1, 'error_ConnectionError': 1},
    }
    a, gone = map(json.loads, out.getvalue().splitlines())
    assert [piece['key'] for piece in a['pieces']] == [f'{1:064x}'] and a['session'] == 'a'
    assert gone == {'uid': UID, 'session': 'gone', 'pieces': []}
    down = Mock(side_effect=ConnectionError('down'))
    assert loader.record(rows * 9, set(), down, out)['stopped'] == 1 and down.call_count == loader.STOP_AFTER


def test_the_list_holds_the_recorded_pieces_that_are_still_the_sessions_own(monkeypatch):
    monkeypatch.setattr(loader, 'PAGE_WINDOWS', 2)
    listed = [_listed(i, START + 1000 * i) for i in range(4)] + [_listed(7, START, segments=0)]
    calls = _calls(
        published=lambda _uid, session: (CID, listed) if session == SESSION else None,
        owns=lambda _uid, _session, keys: f'{8:064x}' not in keys,  # Its staging entry is gone, or sync was off.
    )
    # 0 to 2 are listed, 3 was not recorded, 4 and 5 were settled by a save, 7 has no lines.
    rows = [_recorded(0, 1, 2, 4, 5, 7, 8), _recorded(9, session='gone'), _recorded(session='nothing recorded')]
    totals = loader.run(rows, calls)
    written = [(call.args[1], len(call.args[2]), *call.kwargs.values()) for call in calls.write.call_args_list]
    assert written == [(2, 1, True, 0), (1, 2, False, 0), (0, 2, False, 0)]  # The last page first.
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


@pytest.mark.parametrize('version, listed', [(None, True), (0, True), (1, False), (7, False)])
def test_only_owners_who_never_switched_cloud_sync_get_a_list(phone, version, listed):
    phone.world.user.pop('speaker_auto_enroll_privacy_version', None)
    if version is not None:
        phone.world.user['speaker_auto_enroll_privacy_version'] = version
    totals = phone.load(phone.recorded)
    assert bool(phone.pages) == listed == bool(totals['owners'])  # A list written earlier is taken back.
    assert totals['switched_owners'] == (not listed)


@pytest.fixture
def after_cancellation(monkeypatch):
    """Hold in-flight work until shutdown has cancelled the queue, before it joins the workers."""
    cancelled = Event()

    class Pool(loader.ThreadPoolExecutor):
        def shutdown(self, wait=True, *, cancel_futures=False):
            super().shutdown(wait=False, cancel_futures=cancel_futures)
            cancelled.set()
            if wait:
                super().shutdown()

    monkeypatch.setattr(loader, 'ThreadPoolExecutor', Pool)

    def wait():
        assert cancelled.wait(5), 'loader did not stop'

    return wait


@pytest.fixture
def run_with_queue(monkeypatch, after_cancellation):
    # One worker can finish the failing owners and start the blocker, but cannot reach the last owner.
    monkeypatch.setattr(loader, 'WORKERS', 1)

    def run(calls, failing):
        def consent(uid):
            if uid == 'blocker':
                after_cancellation()
                return None
            return calls.consent(uid)

        rows = [_recorded(1, uid=uid) for uid in [*failing, 'blocker', 'queued']]
        checked = Mock(side_effect=consent)
        totals = loader.run(rows, replace(calls, consent=checked))
        assert 'queued' not in [call.args[0] for call in checked.call_args_list]
        return totals

    return run


@pytest.mark.parametrize('version', ['0', None, 0.0, False])
def test_a_consent_version_that_cannot_be_read_stops_the_whole_run(phone, version, run_with_queue):
    phone.world.user['speaker_auto_enroll_privacy_version'] = version
    calls = _calls(consent=audio_resend.consent)
    totals = run_with_queue(calls, [UID])
    assert totals['stopped'] == 1 and totals['error_VersionUnread'] == totals['failed_owners'] == 1
    calls.write.assert_not_called()
    calls.clear.assert_not_called()


def test_a_consent_version_that_stays_unreachable_stops_the_whole_run(run_with_queue):
    calls = _calls(consent=Mock(side_effect=ConnectionError('down')))
    totals = run_with_queue(calls, [UID])
    assert totals['stopped'] == 1 and totals['failed_owners'] == totals['error_VersionUnread'] == 1
    assert calls.consent.call_count == len(loader.WAITS) + 1
    calls.write.assert_not_called()


def test_a_rerun_that_finds_nothing_takes_the_old_list_back(phone):
    phone.world.chunks = []
    totals = phone.load(phone.recorded)
    assert totals == {'left_out_pieces': 2, 'owners_without_pieces': 1} and phone.pages == {}


def test_owners_who_are_left_alone_or_left_out_get_no_list():
    rows, calls = [_recorded(1)], _calls(consent=Mock(return_value=None))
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
    assert phone.load(phone.recorded) == {'left_out_sessions': 1, 'owners_without_pieces': 1}
    assert phone.pages == {}


def test_a_call_that_fails_is_tried_again_and_one_owner_never_ends_the_run():
    answers = {'a': 0, 'b': 0, 'c': 0}

    def published(uid, _session):
        answers[uid] += 1
        if uid == 'b' or (uid == 'a' and answers[uid] < 3):
            raise ConnectionError('cut')
        return CID, [_listed(1, START)]

    calls, finished = _calls(published=published), []
    rows = [_recorded(1, uid=uid) for uid in answers]
    totals = loader.run(rows, calls, finished=lambda *owner: finished.append(owner))
    assert answers == {'a': 3, 'b': len(loader.WAITS) + 1, 'c': 1}
    assert {name: totals[name] for name in ('owners', 'failed_owners', 'error_ConnectionError', 'stopped')} == {
        **{'owners': 2, 'failed_owners': 1, 'error_ConnectionError': 1},
        'stopped': 0,
    }
    assert sorted(finished) == [(0, True), (2, True)]
    broken = _calls(published=Mock(side_effect=KeyError('a bug')))
    assert loader.run([_recorded(1)], broken)['error_KeyError'] == 1 == broken.published.call_count


def test_no_list_is_live_and_uncounted_because_the_pages_of_a_longer_one_stay():
    order = Mock()
    order.clear.side_effect = ConnectionError('down')
    totals = loader.run([_recorded(1)], _calls(write=order.write, clear=order.clear))
    assert totals['failed_owners'] == 1 and order.write.call_count == 0
    order.clear.side_effect = None
    order.reset_mock()
    assert loader.run([_recorded(1)], _calls(write=order.write, clear=order.clear))['owners'] == 1
    assert [name for name, _, _ in order.mock_calls] == ['clear', 'write']  # Nothing that can fail comes after.


def test_a_run_stops_when_everything_fails(run_with_queue):
    calls = _calls(published=Mock(side_effect=ConnectionError('down')))
    totals = run_with_queue(calls, [f'u{i}' for i in range(loader.STOP_AFTER)])
    assert totals['stopped'] == 1 and totals['failed_owners'] == loader.STOP_AFTER
    assert calls.published.call_count == loader.STOP_AFTER * (len(loader.WAITS) + 1)


def test_a_run_that_stops_still_notes_the_lists_under_way(after_cancellation):
    started, noted = Barrier(loader.WORKERS), []

    def consent(uid):
        if uid == 'unreadable':
            started.wait(5)
            raise ValueError
        return 0

    def published(*_args):
        started.wait(5)  # Everyone else is being looked at while the run stops.
        after_cancellation()
        return CID, []

    calls = _calls(consent=consent, published=published)
    owners = ['unreadable', *(f'u{i}' for i in range(loader.WORKERS - 1))]
    totals = loader.run([_recorded(1, uid=uid) for uid in owners], calls, finished=lambda *owner: noted.append(owner))
    assert totals['stopped'] == 1 and calls.write.call_count == totals['owners'] == loader.WORKERS - 1
    assert sorted(noted) == [(number, True) for number in range(1, loader.WORKERS)]


@pytest.mark.parametrize('now, reason', [(None, 'left_alone_owners'), (1, 'switched_owners')])
@pytest.mark.parametrize('written', [0, 1])
def test_an_account_that_changes_before_a_page_is_written_gets_no_list(monkeypatch, now, reason, written):
    monkeypatch.setattr(loader, 'PAGE_WINDOWS', 1)
    calls = _calls(consent=Mock(side_effect=[0] * (1 + written) + [now]))
    noted = []
    totals = loader.run([_recorded(1, 2)], calls, finished=lambda *owner: noted.append(owner))
    assert totals[reason] == 1 and totals['owners'] == 0 and noted == [(0, False)]
    assert [call.args[1] for call in calls.write.call_args_list] == [1][:written]  # Never the first page.
    taken_back = [call for call in calls.clear.call_args_list if call.args[1] == 0]
    assert len(taken_back) == (now is not None)  # A list that a hold may cover stays as it is.


def test_an_owner_with_more_pages_than_a_phone_reads_gets_none(monkeypatch):
    monkeypatch.setattr(loader, 'PAGE_WINDOWS', 1)
    monkeypatch.setattr(loader, 'PAGES', 2)
    calls = _calls()
    assert loader.run([_recorded(1, 2, 3)], calls) == {'failed_owners': 1, 'error_ValueError': 1}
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

    def main(*options, names=True):
        paths = ['--input', str(files['pieces']), *(['--leave-out', str(files['names'])] if names else [])]
        monkeypatch.setattr('sys.argv', ['x', *paths, *map(str, options)])
        code = loader.main()
        return code, json.loads(capsys.readouterr().out)

    main.files, main.calls = files, calls
    main.digest = lambda: hashlib.sha256(files['pieces'].read_bytes()).hexdigest()
    return main


def test_only_the_approved_input_is_written(script):
    counts = {'owners': 1, 'pages': 1, 'pieces': 1, 'recorded_pieces': 1, 'windows': 1}
    approved, progress = script.digest(), ('--progress', script.files['progress'], '--per-day', 1, '--total', 1)
    assert script() == (0, {'mode': 'dry_run', 'input': approved, **counts})
    script.calls.write.assert_not_called()
    script.calls.clear.assert_not_called()
    for missing in ((0, 2), (2, 4), (4, 6)):  # Without a progress file or one of the limits.
        with pytest.raises(SystemExit):
            script(*progress[: missing[0]], *progress[missing[1] :], '--apply', approved)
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
    options = ('--progress', script.files['progress'], '--per-day', 9, '--total', 9, '--apply', script.digest())
    script.calls.published.side_effect = lambda uid, _session: (CID, []) if uid != 'b' else {}['down']
    code, said = script(*options)
    assert (code, said['owners'], said['failed_owners']) == (1, 2, 1)
    progress = script.files['progress']
    assert (
        sorted(line.split()[0] for line in progress.read_text().splitlines()[1:]) == ['0', '2']
        and progress.stat().st_mode & 0o777 == 0o600
    )
    progress.write_text(progress.read_text() + '1')  # Cut off in the middle of a line.
    script.calls.published.side_effect = None
    code, said = script(*options)
    assert (code, said['owners'], said['done_before_owners']) == (0, 1, 2)
    assert [call.args[0] for call in script.calls.write.call_args_list].count('b') == 1
    assert sorted(line.split()[0] for line in progress.read_text().splitlines()[1:]) == ['0', '1', '2']
    script.files['pieces'].write_text(json.dumps(rows[0]) + '\n')
    with pytest.raises(SystemExit):
        script('--progress', progress, '--per-day', 9, '--total', 9, '--apply', script.digest())


def test_the_limits_count_what_earlier_runs_did(script, monkeypatch):
    script.files['pieces'].write_text(''.join(json.dumps(_recorded(1, uid=f'u{i}')) + '\n' for i in range(7)))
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
    script.files['names'].write_text('u1\nu5\n')  # Taking lists back is never put off.
    script.calls.clear.reset_mock()
    assert owners(29, 9, 3) == (0, 2)
    assert {call.args for call in script.calls.clear.call_args_list} == {('u1',), ('u5',)}


def test_more_owners_at_a_time_never_get_more_lists_than_allowed():
    started = Barrier(min(loader.WORKERS, 20))

    def published(uid, _session):
        if int(uid[1:]) < started.parties:
            started.wait(5)
        return CID, []

    calls = _calls(published=published)
    totals = loader.run([_recorded(1, uid=f'u{i}') for i in range(60)], calls, limit=20)
    assert calls.write.call_count == totals['owners'] == 20 and totals['owners_not_reached'] == 40


def test_the_command_records_a_private_input_for_the_next_step(script):
    script.calls.published.return_value = (CID, [_listed(1, START + 1000)])
    rows = [{'uid': UID, 'session': name, 'keys': [f'{1:064x}']} for name in (SESSION, 'second')]
    script.files['pieces'].write_text(''.join(json.dumps(row) + '\n' for row in rows))
    out = script.files['out']
    code, said = script('--record', out, names=False)
    assert code == 0 and said['output'] == hashlib.sha256(out.read_bytes()).hexdigest()
    whole = [_recorded(1), _recorded(1, session='second')]
    assert [json.loads(line) for line in out.read_text().splitlines()] == whole
    assert out.stat().st_mode & 0o777 == 0o600
    out.write_text(out.read_text()[:-9])  # Cut off in the middle of a line.
    code, said = script('--record', out, names=False)
    assert (code, said['sessions'], said['done_before_sessions']) == (0, 1, 1)
    assert [json.loads(line) for line in out.read_text().splitlines()] == whole
    with pytest.raises(SystemExit):
        script()  # Keys alone are no input for a list.
    script.files['pieces'].write_text(json.dumps(rows[0]) + '\n')
    with pytest.raises(SystemExit):
        script('--record', out, names=False)  # What another input recorded.


def test_recording_can_only_read_whatever_options_it_gets(tmp_path, monkeypatch, capsys):
    source, names, out = (tmp_path / name for name in ('keys', 'names', 'out'))
    source.write_text(json.dumps({'uid': UID, 'session': SESSION, 'keys': [f'{1:064x}']}) + '\n')
    names.write_text('stranger\n')
    for module in ('database.audio_resend', 'utils.batch_pipeline.go_session_audio'):
        monkeypatch.setitem(sys.modules, module, None)  # Whoever imports what can write fails.
    monkeypatch.delattr(sys.modules['database'], 'audio_resend')
    answer = {'version': 1, 'conversation_id': CID, 'chunks': [_listed(1, START)], 'more': False}
    workerd = Mock(return_value=answer)
    monkeypatch.setattr(go_session, '_call', workerd)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    others = [['--leave-out', names], ['--progress', tmp_path / 'progress'], ['--per-day', 1], ['--total', 1]]
    others += [['--apply', digest], ['--report']]
    for size in range(len(others) + 1):
        for some in itertools.combinations(others, size):
            for options in ([['--record', out], *some], [*some, ['--record', out]]):
                argv = ['x', '--input', source, *itertools.chain(*options)]
                monkeypatch.setattr('sys.argv', [str(word) for word in argv])
                if some:
                    with pytest.raises(SystemExit):
                        loader.main()
                    assert not out.exists() and not workerd.called
                else:
                    assert loader.main() == 0
                    out.unlink()
                    workerd.assert_called_once()
                    assert workerd.call_args.args[:2] == ('POST', go_session.AUDIO_PATH)
                    workerd.reset_mock()


def test_taking_a_list_back_removes_every_page(monkeypatch):
    client = Mock()
    monkeypatch.setattr(audio_resend, 'get_firestore_client', lambda: client)
    audio_resend.clear(UID)
    assert client.batch().delete.call_count == audio_resend.PAGES
    audio_resend.clear(UID, 98)
    assert client.batch().delete.call_count == audio_resend.PAGES + 2
    assert client.batch().commit.call_count == 2
