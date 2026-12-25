"""Marking older Go Batch recordings for workerd to save. The SQL itself runs in workerd's session_audio_marks_test.go."""

from collections import Counter, deque
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import zlib

import pytest

from scripts import mark_go_session_audio as marker
from tests.support.purge_dispatch import purge_tasks  # noqa: F401  (pytest fixture)
from tests.unit.test_go_session_audio import save, world  # noqa: F401
from tests.unit.test_go_session_audio_purge import FIRST, _at, _delete_with_cascade, _drain, bucket  # noqa: F401

DAY = datetime(2026, 12, 20, tzinfo=timezone.utc)


class Clock:
    def __init__(self, monkeypatch):
        self.now = 1_800_000_000.0
        clock = self

        class Now(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(clock.now, tz)

        monkeypatch.setattr(marker, 'datetime', Now)
        monkeypatch.setattr(marker, 'time', SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now))


class Ledger:
    """workerd's session log, and a workerd that finishes ``pace`` recordings a minute, in the order of their marks."""

    def __init__(self):
        self.pace, self.pieces, self.takes = 30, {'saved': 15}, True
        self.marks, self.done, self.order, self.most, self.others = {}, {}, [], 0, 0
        self.refuses, self.lost = set(), 0

    def run(self, name, *args, write=False):
        assert write == (name in ('mark', 'undo'))
        if name == 'others':
            return [[len(self.marks) + self.others]]
        rows = [(row['uid'], row['session'], row['at']) for row in args[0]]
        if name == 'mark':
            assert [at for *_, at in rows] == sorted({at for *_, at in rows})
            free = [row for row in rows if row[:2] not in {*self.marks, *self.done, *self.refuses}]
            self.marks.update({(uid, session): [at, 'waiting'] for uid, session, at in free})
            self.order += [row[:2] for row in free]
            self.most = max(self.most, len(self.marks))
            if self.lost:
                self.lost -= 1
                raise marker.Unreadable('answer lost')
            return [[uid, session] for uid, session, _ in free]
        if name == 'undo':
            mine = [(uid, session) for uid, session, at in rows if self.marks.get((uid, session)) == [at, 'waiting']]
            return [[*key] for key in mine if self.marks.pop(key)]
        return [[uid, session, *self._state((uid, session))] for uid, session, _ in rows]

    def _state(self, key):
        if key in self.done:
            return self.done[key]
        return self.marks.get(key, ['', 'unmarked'])[1], {'unsettled': 15}

    def minute(self):
        if not self.takes:
            return
        for key in list(self.marks)[: self.pace]:
            del self.marks[key]
            self.done[key] = ('settled', self.pieces)
        for mark in self.marks.values():
            mark[1] = 'taken'


def rows(n, clock, **fields):
    row = {'uid': 'owner', 'conversation': 'c', 'files': 15, 'erase_at': clock.now + 5 * 86400, 'listed_at': clock.now}
    return deque({**row, 'session': f's{i:05d}', **fields} for i in range(n))


class World:
    """A run whose clock moves a minute at each wait. ``at`` is a minute and what happens in it."""

    def __init__(self, monkeypatch, folder):
        self.clock, self.ledger, self.said, self.minutes = Clock(monkeypatch), Ledger(), [], 0
        self.trouble, self.late, self.out, self.at = (None, False), 0, {}, (0, None)
        self.stop_file, self.path = folder / 'STOP', folder / 'journal.jsonl'

    def left_out(self, found):
        if self.out == 'unreadable':
            raise marker.Unreadable('no answer')
        return [self.out.get(row['session']) for row in found]

    def look(self):
        if isinstance(self.trouble, Exception):
            raise self.trouble
        return self.trouble

    def sleep(self, seconds):
        self.clock.now += seconds
        self.ledger.minute()
        self.minutes += 1
        assert self.minutes < 5000
        if self.minutes == self.at[0]:
            self.at[1]()

    def begin(self, ahead, **options):
        options.update(trouble=self.look, late=lambda _closed: self.late)
        options['say'] = lambda line, **_options: self.said.append(json.loads(line))
        with marker.private(self.path, 'a') as journal:
            self.run = marker.Run(self.ledger, self, journal, self.stop_file, **options)
            return self.run.go(ahead, self.sleep)


@pytest.fixture
def start(monkeypatch, tmp_path):
    return World(monkeypatch, tmp_path)


def test_marks_in_the_order_of_the_list_and_never_more_than_299_at_once(start):
    assert start.begin(rows(1000, start.clock)) == 'done'
    assert start.ledger.order == [('owner', f's{i:05d}') for i in range(1000)]
    assert start.ledger.most <= marker.STEP + marker.OPEN - 1 == 299
    assert start.run.totals['marked'] == start.run.totals['settled'] == 1000
    assert start.run.totals['files_saved'] == 15_000
    assert 'owner' not in json.dumps(start.said) and 's00001' not in json.dumps(start.said)
    assert start.path.stat().st_mode & 0o777 == 0o600


def test_one_step_holds_at_most_5000_files_but_never_blocks_on_one_large_recording(start):
    ahead = rows(5, start.clock, files=2000)
    ahead.appendleft({**ahead[0], 'session': 'large', 'files': 9000})
    assert start.begin(ahead) == 'done'
    assert sorted({line['marked'] for line in start.said if line['state'] == 'marked'}) == [1, 3, 5, 6]


def test_the_limit_holds_even_when_the_answer_to_a_mark_is_lost(start):
    start.ledger.lost = 1
    assert start.begin(rows(50, start.clock), limit=10) == 'limit'
    assert len(start.ledger.order) == 10


def test_nothing_is_marked_while_new_recordings_wait(start):
    start.ledger.others = marker.OTHERS + 1
    start.at = (2000, lambda: setattr(start.ledger, 'others', 0))  # 33 hours: no other wait may last so long.
    assert start.begin(rows(10, start.clock, listed_at=start.clock.now + 2 * 86400)) == 'done'
    assert {(line['state'], line['open']) for line in start.said[:2000]} == {('new_recordings_first', 0)}


def test_a_busy_ledger_pauses_and_what_changed_since_the_list_is_left_out(start):
    start.trouble = (None, True)
    start.at = (30, lambda: setattr(start, 'trouble', (None, False)))
    start.out = {'s00001': 'conversation_deleted', 's00002': 'legal_hold'}
    start.ledger.refuses = {('owner', 's00003')}
    ahead = rows(6, start.clock)
    ahead[4]['erase_at'] = start.clock.now + 31 * 60
    assert start.begin(ahead) == 'done'
    assert {line['state'] for line in start.said[:30]} == {'paused_ledger_cpu'}
    names = ('settled', 'left_out_conversation_deleted', 'left_out_legal_hold', 'left_out_expiring', 'not_markable')
    assert [start.run.totals[name] for name in names] == [2, 1, 1, 1, 1]


@pytest.mark.parametrize(
    'change, reason, minutes',
    [
        (lambda s: s.stop_file.touch(), 'stop_file', 0),
        (lambda s: setattr(s, 'trouble', ('saving_off', False)), 'saving_off', 0),
        (lambda s: setattr(s, 'late', 1), 'after_delete', 0),
        (lambda s: setattr(s, 'trouble', marker.Unreadable('x')), 'blind', 9),
        (lambda s: setattr(s, 'trouble', OSError('x')), 'blind', 9),
    ],
)
def test_it_ends_by_itself_and_marks_nothing_more(start, change, reason, minutes):
    before = []
    start.at = (3, lambda: (change(start), before.append(len(start.ledger.order))))
    assert start.begin(rows(5000, start.clock)) == reason
    assert start.minutes == 3 + minutes
    assert len(start.ledger.order) == before[0]


def test_more_than_one_percent_conflicts_end_the_run_before_1000_files(start):
    start.ledger.pieces = {'conflict': 1, 'saved': 14}
    assert start.begin(rows(5000, start.clock)) == 'conflicts'
    assert start.minutes == 1 and start.run.totals['files_conflict'] == 11


def test_one_percent_conflicts_do_not(start):
    start.ledger.pieces = {'conflict': 1, 'saved': 99}
    assert start.begin(rows(300, start.clock)) == 'done'


def test_marks_that_workerd_does_not_take_or_finish_end_the_run(start):
    start.ledger.takes = False
    assert start.begin(rows(500, start.clock)) == 'not_taken'
    assert len(start.ledger.order) == 200 and start.minutes == 11
    start.ledger, start.minutes = Ledger(), 0
    start.ledger.pace = 0
    assert start.begin(rows(500, start.clock)) == 'stalled'
    assert len(start.ledger.order) == 200 and start.minutes == 61


def test_a_day_old_list_ends_the_run(start):
    assert start.begin(rows(60_000, start.clock)) == 'list_old'
    assert 1440 <= start.minutes < 1460


def test_a_check_that_fails_loses_no_recording(start):
    start.out = 'unreadable'
    start.at = (2, lambda: setattr(start, 'out', {}))
    assert start.begin(rows(30, start.clock)) == 'done'
    assert start.ledger.order == [('owner', f's{i:05d}') for i in range(30)]


@pytest.mark.parametrize(
    'values, saving, want',
    [
        ({}, True, (None, False)),
        ({}, False, ('saving_off', False)),
        ({marker.CPU: 0.8}, True, (None, True)),
        ({marker.CPU: 0.8, marker.CPU_TEN_MINUTES: 0.76}, True, ('ledger_cpu', False)),
        ({marker.OVERDUE: 10.4}, True, ('erasure_overdue', False)),
    ],
)
def test_what_monitoring_says(values, saving, want):
    normal = {marker.CPU: 0.6, marker.CPU_TEN_MINUTES: 0.55, marker.PASSES: 31.0, marker.OVERDUE: 0.0}
    assert marker.trouble(lambda: saving, {**normal, **values}.get) == want


def test_no_answer_about_erasures_is_not_good_news():
    with pytest.raises(marker.Unreadable):
        marker.trouble(lambda: True, {marker.CPU_TEN_MINUTES: 0.1, marker.PASSES: 0.0}.get)


def _rules(node):
    if isinstance(node, list):
        return [rule for item in node for rule in _rules(item)]
    if not isinstance(node, dict):
        return []
    return [node] if 'uid' in node and 'data' in node else _rules(list(node.values()))


def test_the_erasure_check_is_the_alerts_own():
    alerts = (Path(marker.__file__).parents[1] / 'charts/monitoring/alerts/go-batch.json').read_text()
    rule = next(rule for rule in _rules(json.loads(alerts)) if rule['uid'] == 'omi-go-session-audio-purge-overdue')
    query, condition = rule['data'][:2]
    assert query['model']['expr'] == marker.OVERDUE
    assert condition['model']['expression'] == f'$A > {marker.OVERDUE_PASSES}'


@pytest.mark.parametrize('settings, on', [([], True), (['on'], True), (['off'], False), (['on', 'off'], False)])
def test_saving_is_read_from_the_deployment(settings, on):
    other = {'name': 'OTHER', 'value': 'off'}
    containers = [{'env': [other, {'name': marker.SAVING, 'value': value}]} for value in settings]
    spec = {'spec': {'template': {'spec': {'containers': containers or [{}]}}}}
    ledger = marker.Ledger(lambda *_args, **_options: SimpleNamespace(returncode=0, stdout=json.dumps(spec).encode()))
    assert ledger.saving_on() is on


def test_the_ledger_is_read_only_unless_it_marks_and_errors_name_nobody():
    sent = []

    def call(command, *, input, **_options):
        if 'secret' in command:
            return SimpleNamespace(returncode=0, stdout=b'ZHNu')
        dsn, _, request = input.partition(b'\n')
        sent.append((dsn, json.loads(request)['read_only']))
        if len(sent) == 3:
            error = b'QueryCanceled\ncommand terminated: owner@example.com\n'
            return SimpleNamespace(returncode=1, stdout=b'', stderr=error)
        return SimpleNamespace(returncode=0, stdout=zlib.compress(b'[[1]]'))

    ledger = marker.Ledger(call)
    assert ledger.run('others') == [[1]] and ledger.run('mark', [], write=True) == [[1]]
    assert sent == [(b'ZHNu', 'on'), (b'ZHNu', 'off')]
    with pytest.raises(marker.Unreadable, match='^QueryCanceled$'):
        ledger.run('others')

    def slow(*_args, **_options):
        raise subprocess.TimeoutExpired('kubectl secret', 60)

    with pytest.raises(marker.Unreadable, match='^kubectl timed out$'):
        marker.Ledger(slow).run('others')


class Firestore:
    """Field-masked batch reads over ``rows``: path -> fields."""

    def __init__(self, rows, path=''):
        self.rows, self.path = rows, path

    def collection(self, name):
        return Firestore(self.rows, f'{self.path}/{name}'.lstrip('/'))

    document = collection

    def get_all(self, refs, field_paths, timeout):
        assert len(refs) <= 200 and timeout
        for ref in refs:
            row = self.rows.get(ref.path)
            fields = {k: v for k, v in (row or {}).items() if k in field_paths}
            yield SimpleNamespace(reference=ref, exists=row is not None, to_dict=lambda f=fields: f, create_time=DAY)


def _records(change=None, named=()):
    found = {f'users/{u}': {} for u in 'abcdefg'}
    for u in 'abcdefg':
        found[f'users/{u}/conversations/c'] = {'sync_batch_session_id': 's', 'status': 'completed'}
    found.update(change or {})
    return marker.Records(Firestore({path: row for path, row in found.items() if row is not None}), set(named))


def _row(uid):
    return {'uid': uid, 'session': 's', 'conversation': 'c'}


def test_people_whose_audio_may_not_be_saved_are_left_out():
    records = _records(
        {
            'users/b': None,
            'users/c': {'private_cloud_sync_enabled': False},
            'account_deletions/d': {'wipe_status': 'pending_deletion'},
            'legal_holds/e': {'active': True},
            'legal_holds/a': {'active': False},
        },
        named=['f', marker.owner_key('g')],
    )
    want = [None, 'no_account', 'cloud_storage_off', 'account_deletion', 'legal_hold', 'named', 'named']
    assert records.left_out([_row(uid) for uid in 'abcdefg']) == want


def test_only_live_conversations_are_listed_and_merges_are_followed():
    conversation = lambda uid, cid='c': f'users/{uid}/conversations/{cid}'
    merged = {'sync_batch_session_id': 's', 'deleted': True}
    records = _records(
        {
            'users/b/deleted_conversations/c': {'deleted_at': DAY},
            conversation('c'): merged,  # Deleted by its owner: no survivor.
            conversation('d'): {**merged, 'sync_merged_into': 'x'},
            conversation('d', 'x'): {'status': 'completed'},
            conversation('e'): {**merged, 'sync_merged_into': 'x'},  # The survivor is gone.
            conversation('f'): {'sync_batch_session_id': 's', 'status': 'merging'},
            conversation('g'): {'sync_batch_session_id': 'another'},
        }
    )
    found = [_row(uid) for uid in 'abcdefg']
    gone = 'conversation_deleted'
    assert records.left_out(found) == [None, gone, gone, None, gone, 'merging', gone]
    assert found[3]['conversations'] == ['c', 'x']


def test_a_file_written_after_the_delete_is_found_also_under_the_survivor():
    records = _records({'users/a/deleted_conversations/x': {}, 'users/b/deleted_conversations/c': {}})
    row = {**_row('a'), 'conversations': ['c', 'x']}
    stored = [('chunks/a/x/1.opus', 1), ('chunks/a/x/2.opus', -1), ('chunks/a/c/3.opus', 1)]
    blobs = [SimpleNamespace(name=name, time_created=DAY + timedelta(hours=late)) for name, late in stored]
    listing = lambda prefix, timeout: [blob for blob in blobs if blob.name.startswith(prefix)]
    assert records.after_delete([row, _row('b')], SimpleNamespace(list_blobs=listing)) == 1


@pytest.mark.parametrize('case', ['deleted before', 'deleted during', 'storage off during'])
def test_an_older_recording_leaves_no_audio_behind(world, bucket, case):  # noqa: F811
    """With the real save. Published before saving existed: no piece has a state and the row no cloud sync flag."""
    del world.row['private_cloud_sync_enabled']
    if case == 'deleted before':
        _delete_with_cascade(world)
    elif case == 'deleted during':
        bucket.before = _at(FIRST, lambda: _delete_with_cascade(world))
    else:
        world.on_fetch = lambda: world.user.update(private_cloud_sync_enabled=False)
    save()
    if case != 'storage off during':
        _drain(world)
    assert bucket.held_by() == set()
    assert 'saved' not in world.states.values()


class Bucket:
    def __init__(self, prefix, objects):
        self.blobs = [
            SimpleNamespace(
                name=f'{prefix}{marker.owner_key(uid)}/{key}/{leaf}',
                generation=generation,
                time_created=DAY + timedelta(hours=hour),
                temporary_hold=held,
                event_based_hold=False,
            )
            for uid, key, leaf, generation, hour, held in objects
        ]

    def list_blobs(self, prefix, **_options):
        return [blob for blob in self.blobs if blob.name.startswith(prefix)]


def test_the_list_keeps_what_can_be_saved_and_leaves_out_files_with_another_copy():
    pieces = {
        'late': ['k1#7'],
        'early': ['k2#7', 'gone#7'],  # Gone from both buckets: nothing to lose, so the rest is saved.
        'trap': ['k3#7', 'copied#7'],  # A save would settle the copied one as staged_missing for good.
        'other version': ['k4#8'],
        'nothing': ['gone2#7'],
        'held': ['k5#7'],
    }
    objects = [('a', key, 'audio', 7, hour, False) for key, hour in (('k1', 9), ('k2', 3), ('k3', 1), ('k4', 1))]
    objects += [('a', 'k5', 'audio', 7, 0, True), ('a', 'k1', 'results/x', 9, 0, False)]

    def answer(name, uids=None):
        if name == 'owners':
            return [['a'], ['b'], ['c']]
        if len(uids) > 1 or uids == ['c']:
            raise marker.Unreadable('QueryCanceled')
        return [['a', session, 'c', keys] for session, keys in pieces.items()] if uids == ['a'] else []

    ledger = SimpleNamespace(run=answer)
    records = SimpleNamespace(left_out=lambda found: [None] * len(found))
    staging = Bucket(marker.STAGED, objects)
    copies = Bucket(marker.COPIES, [('a', 'copied', 'audio', 1, 0, False)])
    listed, counts = marker.build(ledger, records, staging, copies, 5.0)
    assert [(row['session'], row['files']) for row in listed] == [('early', 1), ('late', 1), ('held', 1)]
    assert listed[0]['erase_at'] == (DAY + timedelta(hours=3, days=14)).timestamp() and listed[2]['erase_at'] is None
    assert set(listed[0]) == {'uid', 'session', 'conversation', 'files', 'erase_at', 'listed_at'}
    want = {'recordings': 3, 'files': 3, 'files_already_gone': 1, 'people': 1, 'owners_unread': 1}
    want.update({'left_out_copy_elsewhere': 2, 'files_left_out_copy_elsewhere': 1, 'left_out_nothing_staged': 1})
    assert +counts == Counter(want)
    with pytest.raises(SystemExit):
        marker.build(ledger, records, staging, Bucket('elsewhere/', objects), 5.0)


def test_private_files_are_new_and_the_named_people_recent(tmp_path, monkeypatch):
    with marker.private(tmp_path / 'list', 'x') as out:
        out.write('{}\n')
    assert (tmp_path / 'list').stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        marker.private(tmp_path / 'list', 'x')
    names = tmp_path / 'names'
    names.write_text('a\n\nb\n')
    assert marker.named_people(names) == {'a', 'b'}
    old = names.stat().st_mtime + marker.MAX_AGE + 1
    monkeypatch.setattr(marker, 'time', SimpleNamespace(time=lambda: old))
    with pytest.raises(SystemExit):
        marker.named_people(names)
    names.write_text('\n')
    monkeypatch.undo()
    with pytest.raises(SystemExit):
        marker.named_people(names)


def test_undo_takes_back_only_marks_that_wait(start, monkeypatch, capsys):
    start.at = (1, start.stop_file.touch)
    start.ledger.takes = False
    assert start.begin(rows(3, start.clock)) == 'stop_file'
    start.ledger.marks[('owner', 's00000')][1] = 'taken'
    monkeypatch.setattr(marker, 'Ledger', lambda: start.ledger)
    argv = ['mark', 'undo', '--journal', str(start.path)]
    for more, want in (
        ([], {'mode': 'dry_run', 'taken': 1, 'waiting': 2}),
        (['--apply'], {'mode': 'undo', 'undone': 2}),
    ):
        monkeypatch.setattr(marker.sys, 'argv', argv + more)
        assert marker.main() == 0
        assert json.loads(capsys.readouterr().out) == want
    assert list(start.ledger.marks) == [('owner', 's00000')]
