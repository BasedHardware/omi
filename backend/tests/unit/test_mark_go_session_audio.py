"""Marking older Go Batch recordings for workerd to save. The SQL itself runs in workerd's session_audio_marks_test.go."""

import base64
from collections import Counter, deque
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import fcntl
import io
from itertools import chain, repeat
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import zlib

from google.cloud import storage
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
        self.refuses, self.lost, self.never, self.time, self.errors = set(), 0, set(), lambda: 0.0, []

    def run(self, name, *args, write=False):
        assert write == (name in ('mark', 'undo'))
        if name == 'others':
            return [[len(self.marks) + self.others, datetime.fromtimestamp(self.time(), timezone.utc).isoformat()]]
        rows = [(row['uid'], row['session'], row['at']) for row in args[0]]
        if name == 'mark':
            if self.errors:
                raise marker.Unreadable(self.errors.pop())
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
            mine = [(row[:2], self.marks[row[:2]][1]) for row in rows if row[:2] in self.marks]
            return [[*key, state != 'taken' and bool(self.marks.pop(key))] for key, state in mine]
        return [[uid, session, *self._state((uid, session))] for uid, session, _ in rows]

    def _state(self, key):
        if key in self.done:
            return self.done[key]
        return self.marks.get(key, ['', 'unmarked'])[1], {'unsettled': 15}

    def minute(self):
        if not self.takes:
            return
        for key in [key for key in self.marks if key not in self.never][: self.pace]:
            del self.marks[key]
            self.done[key] = ('settled', self.pieces)
        for mark in self.marks.values():
            mark[1] = 'taken'


def rows(n, clock, **fields):
    row = {
        'uid': 'owner',
        'conversation': 'c',
        'files': 1,
        'missing': 0,
        'staged_at': clock.now,
        'listed_at': clock.now,
    }
    return deque({**row, 'session': f's{i:05d}', **fields} for i in range(n))


class World:
    """A run whose clock moves a minute at each wait. ``at`` is a minute and what happens in it."""

    def __init__(self, monkeypatch, folder):
        self.clock, self.ledger, self.said, self.minutes = Clock(monkeypatch), Ledger(), [], 0
        self.trouble, self.late, self.out, self.at = (None, None), 0, {}, (0, None)
        self.names, self.named, self.keeps, self.ledger.time = set, set(), 14 * 86400, lambda: self.clock.now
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
        assert self.minutes < 500
        if self.minutes == self.at[0]:
            self.at[1]()

    def begin(self, ahead, marks=(), run=marker.Run, **options):
        options.update(trouble=self.look, late=lambda _closed: self.late)
        options.update(names=lambda: self.names(), delete_after=lambda: self.keeps)
        options['say'] = lambda line, **_options: self.said.append(json.loads(line))
        with marker.private(self.path, 'a') as journal:
            self.run = run(self.ledger, self, journal, self.stop_file, **options)
            self.run.resume(marks, marker.poll(self.ledger, marks))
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


def test_files_per_minute_hold_and_never_block_on_one_large_recording(start):
    ahead = rows(300, start.clock, files=15)
    ahead.appendleft({**ahead[0], 'session': 'large', 'files': 1200})
    start.ledger.pace = 1000
    assert start.begin(ahead) == 'done'
    marked = [line['marked'] for line in start.said]
    assert marked[:6] == [1, 1, 34, 67, 100, 133]
    # 33 recordings have 495 files, so the last step comes in minute 11 and not two minutes after each one.
    assert start.minutes == 12


def test_the_limit_holds_even_when_the_answer_to_a_mark_is_lost(start):
    start.ledger.lost = 1
    assert start.begin(rows(50, start.clock), limit=10) == 'limit'
    assert len(start.ledger.order) == 10


@pytest.mark.parametrize('error', ['LockNotAvailable', 'QueryCanceled'])
def test_marks_that_the_ledger_refused_are_tried_again_and_not_counted(start, error):
    start.ledger.errors = [error] * 3
    assert start.begin(rows(250, start.clock), limit=240) == 'limit'
    assert start.ledger.order == [('owner', f's{i:05d}') for i in range(240)]
    refused = [line for line in start.said if line['state'] == 'unreadable_Unreadable']
    assert [(line['open'], line['marked'], line['left_in_list']) for line in refused] == [(0, 0, 250)] * 3


def _oldest_first(n, clock):
    return deque({**row, 'staged_at': clock.now + i, 'files': 900} for i, row in enumerate(rows(n, clock)))


def test_the_older_ones_are_marked_before_all_others_while_nothing_is_saved(start):
    start.ledger.takes, start.ledger.others = False, 900_000  # Saving is off, and days of newer recordings wait.
    start.at = (2, lambda: start.out.update({'s01100': 'legal_hold'}))  # Every step looks again.
    ahead = _oldest_first(1200, start.clock)
    assert start.begin(ahead.copy(), run=marker.First) == 'done'
    assert len(start.ledger.marks) == 1199 and start.run.totals['left_out_legal_hold'] == 1 and start.minutes == 3
    marked = [datetime.fromisoformat(start.ledger.marks[key][0]) for key in start.ledger.order]
    assert marked == sorted(set(marked)) and datetime(2026, 1, 1, tzinfo=timezone.utc) < marked[0]
    assert marked[-1] < datetime(2026, 2, 1, tzinfo=timezone.utc)
    # Another list or run finds the same place, and what no rule deletes comes last.
    assert marker.place(ahead[7]) == marked[7] and marked[-1] < marker.place({'staged_at': None})
    journal = marker.journaled(start.path)
    assert len(start.ledger.run('undo', journal, write=True)) == 1199 and not start.ledger.marks


@pytest.mark.parametrize(
    'change, end, marked',
    [
        (lambda s: s.stop_file.touch(), 'stop_file', 500),
        (lambda s: setattr(s, 'trouble', ('saving_on', None)), 'saving_on', 500),
        (lambda s: setattr(s, 'trouble', (None, 'ledger_cpu')), 'list_old', 500),
        (lambda s: setattr(s, 'names', lambda: marker.named_people(Path('/dev/null'))), 'leave_out', 500),
        (lambda s: setattr(s.ledger, 'lost', 1), 'limit', 700),
        (lambda s: setattr(s.ledger, 'errors', ['LockNotAvailable']), 'limit', 700),
    ],
)
def test_marking_the_older_ones_first_ends_and_counts_like_the_other_way(start, change, end, marked):
    def happens():
        change(start)
        if start.trouble == (None, 'ledger_cpu'):  # Busy for longer than a list may be old.
            start.clock.now += marker.MAX_AGE
            start.at = (3, lambda: setattr(start, 'trouble', (None, None)))

    start.ledger.takes, start.at = False, (1, happens)
    assert start.begin(_oldest_first(1200, start.clock), run=marker.First, limit=700) == end
    assert len(start.ledger.marks) == start.run.totals['marked'] == marked


@pytest.mark.parametrize('limit, end', [(None, 'done'), (1200, 'limit')])
def test_the_older_ones_first_says_when_a_step_never_reached_the_ledger(start, limit, end):
    run, lost = start.ledger.run, [True]

    def answer(name, *args, write=False):
        if name == 'mark' and lost:
            lost.pop()
            raise marker.Unreadable('kubectl failed')
        return run(name, *args, write=write)

    start.ledger.run, start.ledger.takes = answer, False
    ahead = _oldest_first(1200, start.clock)
    assert start.begin(ahead.copy(), run=marker.First, limit=limit) == 'unmarked'
    assert (start.said[-1]['state'], start.said[-1]['unmarked'], len(start.ledger.marks)) == ('ended', 500, 700)
    # The same command again marks what has no mark, which are the ones that staging deletes first.
    states = marker.poll(start.ledger, ahead)
    ahead = deque(row for row in ahead if states[marker.identity(row)][0] == 'unmarked')
    assert start.begin(ahead, run=marker.First, limit=limit and 500) == end
    assert len(start.ledger.marks) == 1200 and start.said[-1]['unmarked'] == 0


def test_what_staging_deletes_before_the_saver_starts_is_not_marked(start):
    ahead = rows(4, start.clock)
    for days, row in enumerate(ahead, 1):  # Until staging deletes its first file.
        row['staged_at'] += days * 86400 - start.keeps
    starts = start.clock.now + 3 * 86400 - marker.ERASE_MARGIN
    assert start.begin(ahead, run=marker.First, starts=starts) == 'done'
    assert start.ledger.order == [('owner', 's00002'), ('owner', 's00003')]
    assert start.run.totals['left_out_expiring'] == 2


def test_nothing_is_marked_while_new_recordings_wait(start):
    start.ledger.others = marker.OTHERS + 1
    start.at = (200, lambda: setattr(start.ledger, 'others', 0))  # No other wait may last so long.
    assert start.begin(rows(10, start.clock)) == 'done'
    assert {(line['state'], line['open']) for line in start.said[:200]} == {('new_recordings_first', 0)}


def test_a_busy_ledger_pauses_and_what_changed_since_the_list_is_left_out(start):
    start.trouble = (None, 'ledger_cpu')
    start.at = (30, lambda: setattr(start, 'trouble', (None, None)))
    start.out = {'s00001': 'conversation_deleted', 's00002': 'legal_hold'}
    start.ledger.refuses = {('owner', 's00003')}
    ahead = rows(6, start.clock)
    ahead[4]['staged_at'] = start.clock.now + 31 * 60 - start.keeps
    assert start.begin(ahead) == 'done'
    assert {line['state'] for line in start.said[:30]} == {'paused_ledger_cpu'}
    names = ('settled', 'left_out_conversation_deleted', 'left_out_legal_hold', 'left_out_expiring', 'not_markable')
    assert [start.run.totals[name] for name in names] == [2, 1, 1, 1, 1]


@pytest.mark.parametrize(
    'change, reason, minutes',
    [
        (lambda s: s.stop_file.touch(), 'stop_file', 0),
        (lambda s: setattr(s, 'trouble', ('saving_off', None)), 'saving_off', 0),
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
    assert start.minutes == 1 and start.run.totals['files_conflict'] == 30


def test_one_percent_conflicts_do_not(start):
    start.ledger.pieces = {'conflict': 1, 'saved': 99}
    assert start.begin(rows(300, start.clock)) == 'done'


def test_a_mark_that_workerd_does_not_take_ends_the_run(start):
    start.ledger.takes = False
    assert start.begin(rows(500, start.clock)) == 'not_taken'
    assert len(start.ledger.order) == 200 and start.minutes == 11


@pytest.mark.parametrize('files, end, minutes', [(1, 'stuck', 93), (15, 'stalled', 61)])
def test_the_run_ends_when_nothing_finishes(start, files, end, minutes):
    start.ledger.pace = 0
    assert start.begin(rows(900, start.clock, files=files)) == end
    assert start.minutes == minutes


def test_a_hundred_stuck_marks_do_not_hold_up_the_rest_also_after_a_restart(start):
    start.ledger.never = {('owner', f's{i:05d}') for i in range(100)}
    assert start.begin(rows(400, start.clock)) == 'done'
    assert (start.said[-1]['settled'], start.said[-1]['open'], start.said[-1]['stuck']) == (300, 0, 100)
    start.minutes, more = 0, rows(200, start.clock)
    for row in more:
        row['session'] += 'b'
    assert start.begin(more, marker.journaled(start.path)) == 'done'
    assert (start.said[-1]['settled'], start.said[-1]['stuck']) == (200, 100)
    assert start.minutes < 15  # At once, not after another half hour.
    # One that finishes after all is counted. So is one that waited while no run looked.
    start.ledger.never = set()
    start.ledger.minute()
    start.ledger.marks[('owner', 's00099')][1] = 'waiting'
    start.clock.now += 3600
    assert start.begin(rows(1, start.clock, session='last'), marker.journaled(start.path)) == 'done'
    assert (start.said[-1]['stuck'], len(start.ledger.marks)) == (0, 0)


@pytest.mark.parametrize('known, end', [(0, 'files_missing'), (1, 'done')])
def test_a_file_that_was_there_when_listed_and_is_gone_ends_the_run(start, known, end):
    start.ledger.pieces = {'saved': 14, 'staged_missing': 1}
    assert start.begin(rows(300, start.clock, missing=known)) == end


def test_the_buckets_rule_is_read_for_each_step(start):
    start.at = (1, lambda: setattr(start, 'keeps', 3600))
    assert start.begin(rows(500, start.clock)) == 'done'
    assert (start.run.totals['marked'], start.run.totals['left_out_expiring']) == (200, 300)


def test_the_people_to_leave_out_are_read_again_for_each_step(start):
    def old():
        raise marker.Unreadable('old')

    start.names = lambda: {str(minute) for minute in range(start.minutes + 1)}
    start.at = (6, lambda: setattr(start, 'names', old))
    assert start.begin(rows(900, start.clock), owners=['4']) == 'leave_out'
    assert [(line['names'], line['names_unmatched']) for line in start.said][:5:4] == [(1, 1), (5, 4)]
    assert start.named == set('01234') and len(start.ledger.order) == 400


@pytest.mark.parametrize('later', [{'a'}, {'a', 'c'}, {'a', marker.owner_key('c'), 'd'}])
def test_a_list_of_people_to_leave_out_that_lacks_somebody_ends_the_run(start, later):
    start.names = lambda: {'a', 'b'}
    start.at = (6, lambda: setattr(start, 'names', lambda: later))
    assert start.begin(rows(900, start.clock)) == 'leave_out'
    assert start.named == {'a', 'b'} and len(start.ledger.order) == 400


def test_an_id_and_its_sha256_are_the_same_name(start):
    start.named, start.names = {'a', marker.owner_key('b')}, lambda: {marker.owner_key('a'), 'b'}
    assert start.begin(rows(10, start.clock)) == 'done' and len(start.ledger.order) == 10


def test_marks_have_the_time_of_the_database(start):
    behind = start.clock.now - 300
    start.ledger.time = lambda: behind
    start.at = (1, start.stop_file.touch)
    start.ledger.takes = False
    assert start.begin(rows(2, start.clock)) == 'stop_file'
    times = [datetime.fromisoformat(at).timestamp() for at, _ in start.ledger.marks.values()]
    assert times == pytest.approx([behind, behind + 1e-6], abs=1e-7)


def test_a_cut_line_in_the_journal_hides_no_mark(start):
    start.path.write_text('{"uid": "owner", "sess')
    start.path.chmod(0o644)
    assert start.begin(rows(2, start.clock)) == 'done'
    assert [row['session'] for row in marker.journaled(start.path)] == ['s00000', 's00001']
    assert start.path.stat().st_mode & 0o777 == 0o600


def test_a_day_old_list_ends_the_run(start):
    listed = start.clock.now - marker.MAX_AGE + 5 * 60
    assert start.begin(rows(2000, start.clock, listed_at=listed)) == 'list_old'
    assert 5 < start.minutes < 15  # At the first step after its age.


@pytest.mark.parametrize('run', [marker.Run, marker.First])
def test_a_check_that_fails_marks_nothing_and_loses_no_recording(start, run):
    start.out = 'unreadable'

    def answers():
        assert not start.ledger.order and not marker.journaled(start.path)  # Nothing is marked meanwhile.
        assert [line['state'] for line in start.said] == ['unreadable_Unreadable'] * 2
        start.out = {}

    start.at = (2, answers)
    assert start.begin(_oldest_first(30, start.clock), run=run) == 'done'
    assert start.ledger.order == [('owner', f's{i:05d}') for i in range(30)]


NORMAL = {marker.CPU: 0.6, marker.CPU_TEN_MINUTES: 0.55, marker.PASSES: 31.0, marker.OVERDUE: 0.0}
NORMAL.update({marker.QUEUE: 146.0, marker.SUMMARY: 548.0})


@pytest.mark.parametrize(
    'values, saving, want',
    [
        ({}, True, (None, None)),
        ({}, False, ('saving_off', None)),
        ({marker.CPU: 0.65}, True, (None, 'ledger_cpu')),
        ({marker.CPU: 0.8}, True, (None, 'ledger_cpu')),
        ({marker.CPU: 0.8, marker.CPU_TEN_MINUTES: 0.76}, True, ('ledger_cpu', None)),
        ({marker.OVERDUE: 10.4}, True, ('erasure_overdue', None)),
        ({marker.QUEUE: 301.0}, True, (None, 'queue_full')),
        ({marker.SUMMARY: 1801.0}, True, (None, 'summaries_slow')),
        ({marker.SUMMARY: 3601.0}, True, ('summaries_slow', None)),
    ],
)
def test_what_monitoring_says(values, saving, want):
    assert marker.trouble(lambda: saving, {**NORMAL, **values}.get) == want


@pytest.mark.parametrize('values', [{marker.PASSES: 0.0}, *({query: float('nan')} for query in NORMAL)])
def test_no_answer_is_not_good_news(values):
    with pytest.raises(marker.Unreadable):
        marker.trouble(lambda: True, {**NORMAL, **values}.get)


@pytest.mark.parametrize(
    'values, saving, want',
    [
        ({}, 'off', (None, None)),
        ({marker.QUEUE: 9_000.0, marker.SUMMARY: 9_000.0}, 'pull', (None, None)),  # It adds nothing to that queue.
        ({}, 'on', ('saving_on', None)),
        ({}, 'mixed', ('saving_on', None)),
        ({marker.CPU: 0.65}, 'off', (None, 'ledger_cpu')),
        ({marker.CPU_TEN_MINUTES: 0.76}, 'off', ('ledger_cpu', None)),
    ],
)
def test_what_stops_marking_the_older_ones_first(values, saving, want):
    assert marker.trouble_first(lambda: saving, {**NORMAL, **values}.get) == want


def test_a_cpu_sample_older_than_three_minutes_is_no_answer():
    sample = marker.CPU_SAMPLE
    assert marker.CPU == f'max({sample} and timestamp({sample}) > time() - 180)'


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


@pytest.mark.parametrize(
    'settings, want',
    [([], 'on'), (['on'], 'on'), ([''], 'on'), (['off'], 'off'), (['pull'], 'pull'), (['on', 'off'], 'mixed')],
)
def test_saving_is_read_from_the_deployment(settings, want):
    other = {'name': 'OTHER', 'value': 'off'}
    containers = [{'env': [other, {'name': marker.SAVING, 'value': value}]} for value in settings]
    spec = {'spec': {'template': {'spec': {'containers': containers or [{}]}}}}
    ledger = marker.Ledger(lambda *_args, **_options: SimpleNamespace(returncode=0, stdout=json.dumps(spec).encode()))
    assert (ledger.saving(), ledger.saving_on()) == (want, want == 'on')


def test_the_ledger_is_read_only_unless_it_marks_and_errors_name_nobody(monkeypatch):
    sent = []

    def call(command, *, input, **_options):
        if 'secret' in command:
            return SimpleNamespace(returncode=0, stdout=b'ZHNu')
        dsn, _, request = input.partition(b'\n')
        asked = json.loads(request)
        sent.append((dsn, asked['read_only'], asked['alone']))
        if len(sent) == 3:
            error = b'QueryCanceled\ncommand terminated: owner@example.com\n'
            return SimpleNamespace(returncode=1, stdout=b'', stderr=error)
        return SimpleNamespace(returncode=0, stdout=zlib.compress(b'[[1]]'))

    # What the pod does with it: one question at a time on the whole server, bounded and without helpers.
    done, dsn = [], base64.b64encode(b'dsn')
    db = SimpleNamespace(execute=lambda sql: done.append(sql), transaction=lambda: nullcontext(done.append('begin')))
    asks = SimpleNamespace(
        execute=lambda sql, args: done.append((sql, args)) or SimpleNamespace(fetchall=lambda: [[1]])
    )
    fake = SimpleNamespace(connect=lambda **given: nullcontext(done.append(given) or db), RawCursor=lambda _db: asks)
    fake.conninfo = SimpleNamespace(conninfo_to_dict=lambda text: {'text': text})

    def pod_does(alone):
        done.clear()
        request = {'sql': 'S', 'args': ['1'], 'read_only': 'on', 'alone': alone}
        stdin = io.BytesIO(dsn + b'\n' + json.dumps(request).encode())
        with monkeypatch.context() as pod:
            pod.setitem(sys.modules, 'psycopg', fake)
            pod.setitem(sys.modules, 'psycopg.conninfo', fake.conninfo)
            pod.setattr('sys.stdin', SimpleNamespace(buffer=stdin))
            pod.setattr('sys.stdout', SimpleNamespace(buffer=(out := io.BytesIO())))
            exec(marker.REMOTE, {})
        assert json.loads(zlib.decompress(out.getvalue())) == [[1]]
        return done[1:]

    assert pod_does(alone=False) == ['begin', ('S', ['1'])]
    begin, lock, *rest = pod_does(alone=True)
    assert begin == 'begin' and 'pg_advisory_xact_lock' in lock and rest == [('S', ['1'])]
    assert {'text': 'dsn', 'autocommit': True}.items() <= done[0].items()
    options = 'max_parallel_workers_per_gather=0', 'statement_timeout=25000', 'default_transaction_read_only=on'
    for option in (*options, 'idle_in_transaction_session_timeout=25000'):
        assert f'-c {option}' in done[0]['options']

    ledger = marker.Ledger(call)
    assert ledger.run('others') == [[1]] and ledger.run('mark', [], write=True) == [[1]]
    assert sent == [(b'ZHNu', 'on', True), (b'ZHNu', 'off', True)]
    with pytest.raises(marker.Unreadable, match='^QueryCanceled$'):
        ledger.run('others')

    def slow(*_args, **_options):
        raise subprocess.TimeoutExpired('kubectl secret', 60)

    with pytest.raises(marker.Unreadable, match='^kubectl timed out$'):
        marker.Ledger(slow).run('others')
    ledger.run('erasing', [])
    ledger.run('undo', [], write=True)
    # The way back never waits for another command.
    assert sent[-2:] == [(b'ZHNu', 'on', False), (b'ZHNu', 'off', False)]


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
            'deletion_requests/a': {'active': False},
        },
        named=['f', marker.owner_key('g')],
    )
    want = [None, 'no_account', 'cloud_storage_off', 'account_deletion', 'legal_hold', 'named', 'named']
    assert records.left_out([_row(uid) for uid in 'abcdefg']) == want


@pytest.mark.parametrize('kind, why', [('legal_holds', 'legal_hold'), ('deletion_requests', 'deletion_request')])
def test_a_hold_or_a_request_counts_until_it_says_that_it_is_over(kind, why):
    records = _records({f'{kind}/a': {'active': True}, f'{kind}/b': {}, f'{kind}/c': {'active': None}})
    assert records.left_out([_row(uid) for uid in 'abcd']) == [why, why, why, None]


READ = 'users', 'account_deletions', 'legal_holds', 'deletion_requests', 'conversations', 'deleted_conversations'


@pytest.mark.parametrize('unread', READ)
@pytest.mark.parametrize('run', [marker.Run, marker.First])
def test_a_collection_that_cannot_be_read_marks_nothing_and_ends_the_run(start, unread, run):
    records, asked = _records(), []

    class Broken(Firestore):
        def get_all(self, refs, field_paths, timeout):
            asked.extend(ref.path.split('/')[-2] for ref in refs)
            if any(ref.path.split('/')[-2] == unread for ref in refs):
                raise TimeoutError('firestore')
            return super().get_all(refs, field_paths, timeout)

    start.left_out = marker.Records(Broken(records.client.rows), set()).left_out
    assert start.begin(rows(5, start.clock, uid='a', session='s'), run=run) == 'blind'
    assert unread in asked and start.ledger.order == [] and marker.journaled(start.path) == []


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


def test_recordings_hidden_as_from_before_pairing_are_left_out():
    conversation = lambda uid, cid='c': f'users/{uid}/conversations/{cid}'
    live, reason = {'sync_batch_session_id': 's', 'status': 'completed'}, 'pre_account_untrusted_capture'
    records = _records(
        {
            conversation('b'): {**live, 'pre_pairing_quarantined': True, 'home_hidden_reason': reason},
            conversation('c'): {**live, 'pre_pairing_quarantined': True},
            conversation('d'): {**live, 'home_hidden_reason': reason},
            conversation('e'): {**live, 'pre_pairing_quarantined': False, 'home_hidden': True},
            conversation('f'): {**live, 'deleted': True, 'sync_merged_into': 'x'},
            conversation('f', 'x'): {'status': 'completed', 'pre_pairing_quarantined': True},
        }
    )
    hidden = 'before_pairing'
    assert records.left_out([_row(uid) for uid in 'abcdefg']) == [None, hidden, hidden, hidden, None, hidden, None]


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


def test_the_age_at_which_staged_audio_goes_is_the_buckets_own_rule():
    def rule(kind, **condition):
        return {'action': {'type': kind}, 'condition': condition}

    class Staging(storage.Bucket):
        def reload(self, timeout):
            self._properties = {'lifecycle': {'rule': rules}}

    ours = marker.STAGED[:20]
    rules = [rule('Delete', age=1, matchesPrefix=['other/']), rule('AbortIncompleteMultipartUpload', age=2)]
    rules.append(rule('Delete', age=30))
    staging = Staging(None, 'staging')
    assert marker.delete_after(staging) == 30 * 86400
    rules.append(rule('Delete', age=21, matchesPrefix=['other/', ours]))
    assert marker.delete_after(staging) == 21 * 86400
    del rules[2:]
    with pytest.raises(marker.Unreadable):
        marker.delete_after(staging)


def test_the_list_keeps_what_can_be_saved_and_leaves_out_files_with_another_copy():
    pieces = {
        'late': ['k1#7'],
        'early': ['k2#7', 'gone#7'],  # Gone from both buckets: nothing to lose, so the rest is saved.
        'trap': ['k3#7', 'copied#7'],  # A save would settle the copied one as staged_missing for good.
        'other version': ['k4#8'],
        'nothing': ['gone2#7'],
        'held': ['k5#7'],
        'unknown name': ['k1#7', None],
        'erasing': ['k1#7'],
        'on hold': ['k1#7'],  # The rows that the ledger lists are looked up in Firestore too.
    }
    objects = [('a', key, 'audio', 7, hour, False) for key, hour in (('k1', 9), ('k2', 3), ('k3', 1), ('k4', 1))]
    objects += [('a', 'k5', 'audio', 7, 0, True), ('a', 'k1', 'results/x', 9, 0, False)]

    def answer(name, uids=None):
        if name == 'owners':
            return [['a'], ['b'], ['c']]
        if len(uids) > 1 or uids == ['c']:
            raise marker.Unreadable('QueryCanceled')
        return [['a', name, 'c', name == 'erasing', keys] for name, keys in pieces.items()] if uids == ['a'] else []

    ledger = SimpleNamespace(run=answer)
    left_out = lambda found: ['legal_hold' if row['session'] == 'on hold' else None for row in found]
    records = SimpleNamespace(left_out=left_out, named={'b', marker.owner_key('c'), 'typo'})
    staging = Bucket(marker.STAGED, objects)
    copies = Bucket(marker.COPIES, [('a', 'copied', 'audio', 1, 0, False)])
    listed, counts = marker.build(ledger, records, staging, copies, 5.0)
    assert [(row['session'], row['files']) for row in listed] == [('early', 1), ('late', 1), ('held', 1)]
    assert listed[0]['staged_at'] == (DAY + timedelta(hours=3)).timestamp() and listed[2]['staged_at'] is None
    assert [row['missing'] for row in listed] == [1, 0, 0]
    assert set(listed[0]) == {'uid', 'session', 'conversation', 'files', 'missing', 'staged_at', 'listed_at'}
    want = {'recordings': 3, 'files': 3, 'files_already_gone': 1, 'people': 1, 'owners_left_out': 2}
    want.update({'left_out_copy_elsewhere': 3, 'files_left_out_copy_elsewhere': 2, 'left_out_nothing_staged': 1})
    want.update({'left_out_erasure': 1, 'names': 3, 'names_unmatched': 1})
    want.update({'left_out_legal_hold': 1, 'files_left_out_legal_hold': 1})
    assert +counts == Counter(want)
    with pytest.raises(SystemExit):
        marker.build(ledger, records, staging, Bucket('elsewhere/', objects), 5.0)


NO_ANSWER = marker.Unreadable('no metric')  # What the real check raises, also when the newest sample is too old.
MADE_WITH = {'staging': 's'}


def _asks(cpu=(), sleep=lambda _seconds: None, fail=lambda _uids: None):
    """A list of 60 owners on a ledger that notes who is asked and fails when two questions overlap."""
    owners, asked, busy = [f'owner-{n:02}' for n in range(60)], [], threading.Lock()
    values = chain(cpu, repeat(0.5))

    def answer(name, uids=None):
        assert busy.acquire(blocking=False), 'two questions at a time'
        try:
            if name == 'owners':
                return [[uid] for uid in owners]
            time.sleep(0.01)
            asked.append(tuple(uids))
            if error := fail(uids):
                raise error
            return [[uid, f's-{uid}', 'c', False, ['k#7']] for uid in uids]
        finally:
            busy.release()

    def value(query):
        assert query == marker.CPU
        if isinstance(found := next(values), Exception):
            raise found
        return found

    staging = Bucket(marker.STAGED, [(uid, 'k', 'audio', 7, 1, False) for uid in owners])
    records = SimpleNamespace(left_out=lambda found: [None] * len(found), named=set())
    copies = Bucket(marker.COPIES, [('x', 'k', 'audio', 1, 0, False)])
    return marker.Gently(SimpleNamespace(run=answer), value, sleep), records, staging, copies, asked


def _owners(asked):
    return [uid for uids in asked for uid in uids]


def test_the_list_asks_one_question_at_a_time_and_waits_while_the_ledger_is_busy_or_unread():
    slept = []
    *world, asked = _asks((0.5, 0.65, 0.74, NO_ANSWER, float('nan'), 0.64), slept.append)
    listed, counts = marker.build(*world, 5.0)
    assert slept.count(30) == 4 and len(listed) == counts['people'] == 60
    assert sorted(_owners(asked)) == sorted(set(_owners(asked))) and len(_owners(asked)) == 60


def test_it_rests_as_long_as_the_answer_took(monkeypatch):
    now, slept = [0.0], []
    monkeypatch.setattr(marker, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    ledger = SimpleNamespace(run=lambda _name: now.__setitem__(0, now[0] + 7))
    marker.Gently(ledger, lambda _query: 0.5, slept.append).run('owners')
    assert slept == [7]


def _simulated(monkeypatch, cpu, run):
    """A ledger with this CPU value, on a clock that only moves when somebody sleeps or asks."""
    now, said = [0.0], []
    monkeypatch.setattr(marker, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    sleep = lambda seconds: now.__setitem__(0, now[0] + seconds)  # noqa: E731
    ledger = SimpleNamespace(run=lambda *args: run(sleep, *args))
    return (
        marker.Gently(ledger, lambda _query: cpu, sleep, lambda line, flush: said.append(json.loads(line))),
        now,
        said,
    )


@pytest.mark.parametrize('cpu', [0.65, 0.74])
def test_a_ledger_that_stays_busy_is_reported_and_ends_the_command_after_an_hour(monkeypatch, cpu):
    gently, now, said = _simulated(monkeypatch, cpu, None)
    with pytest.raises(marker.Ended, match='^ledger_busy$'):
        gently.run('owners')
    assert now[0] == marker.MOST_WAIT and len(said) == 13 and said[-1]['state'] == 'ending_ledger_busy'
    assert {(line['state'], line['ledger_cpu']) for line in said[:-1]} == {('waiting_for_the_ledger', cpu)}


def test_connections_that_keep_getting_lost_are_reported_and_end_the_command(monkeypatch):
    tries = []

    def run(sleep, *_args):
        sleep(20)
        tries.append(1)
        if len(tries) % 3:
            raise marker.Unreadable('kubectl failed')
        return []

    gently, now, said = _simulated(monkeypatch, 0.5, run)
    with pytest.raises(marker.Ended, match='^ledger_unreadable$'):
        for _ in range(400):
            gently.run('list', ['a', 'b'])
    assert gently.counts == {'connections_lost': marker.MOST_LOST, 'answers': 9, 'owners_read': 18}
    assert now[0] < 1800 and {'reading', 'ending_ledger_unreadable'} == {line['state'] for line in said}
    assert said[0]['ledger_cpu'] == 0.5 and 0 < said[0]['owners_read'] < 18


def test_the_end_cuts_a_rest_short():
    gently = marker.Gently(SimpleNamespace(run=lambda _name: None), lambda _query: 0.7, say=lambda *_a, **_o: None)
    waiting = threading.Thread(target=lambda: pytest.raises(marker.Ended, gently.run, 'owners'))
    waiting.start()
    gently.end('interrupted')
    waiting.join(5)
    assert not waiting.is_alive()


def test_an_end_during_the_cpu_check_or_with_nobody_reading_still_ends():
    def say(*_args, **_options):
        raise BrokenPipeError

    def value(_query):
        with pytest.raises(BrokenPipeError):
            gently.end('interrupted')
        return 0.5

    gently = marker.Gently(SimpleNamespace(run=lambda _name: pytest.fail('asked')), value, say=say)
    with pytest.raises(marker.Ended):
        gently.run('owners')
    assert gently.over.is_set()


def test_a_lost_connection_is_waited_out_and_only_a_statement_that_was_too_long_is_split():
    slept, lost = [], [marker.Unreadable('kubectl failed'), marker.Unreadable(marker.TOO_LONG)]
    *world, asked = _asks((), slept.append, lambda _uids: lost.pop(0) if lost else None)
    listed, counts = marker.build(*world, 5.0)
    assert slept.count(marker.STATEMENT_SECONDS) == 1 and len(listed) == 60 and not counts['owners_unread']
    assert [len(uids) for uids in asked].count(25) == 3  # The lost question again as it was, then in halves.
    assert sorted(len(uids) for uids in asked) == [10, 12, 13, 25, 25, 25]


@pytest.mark.parametrize(
    'error, end, tries',
    [(marker.Unreadable('kubectl failed'), 'ledger_unreadable', 3), (KeyboardInterrupt(), 'interrupted', 1)],
)
def test_after_the_last_failure_or_ctrl_c_no_thread_asks_again(error, end, tries):
    slept = []
    *world, asked = _asks((), slept.append, lambda _uids: error)
    with pytest.raises((marker.Ended, KeyboardInterrupt)):
        marker.build(*world, 5.0)
    assert len(asked) == tries and world[0].ended == end and slept.count(marker.STATEMENT_SECONDS) == tries - 1


def test_ctrl_c_while_the_threads_work_ends_their_questions():
    *world, asked = _asks()
    world[1].left_out = lambda _found: (_ for _ in ()).throw(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        marker.build(*world, 5.0)
    assert world[0].ended == 'interrupted'
    with pytest.raises(marker.Ended):
        world[0].run('owners')


@pytest.mark.parametrize('cpu, end', [((0.5, 0.5, 0.75), 'ledger_cpu'), ((0.5, 0.5, *[NO_ANSWER] * 10), 'blind')])
def test_a_list_that_ends_goes_on_where_it_was_with_the_same_result(cpu, end, tmp_path):
    part, whole = tmp_path / 'list.part', marker.build(*_asks()[:4], 5.0)

    def keep(line):
        with marker.private(part, 'a') as out:
            out.write('\n' + json.dumps({**line, 'rules': MADE_WITH}) + '\n')

    *world, first = _asks(cpu)
    with pytest.raises(marker.Ended, match=f'^{end}$'):
        marker.build(*world, 5.0, keep=keep)
    assert len(_owners(first)) == 25  # Nothing is asked after the end, by no thread.
    with part.open('a') as out:
        out.write('{"at": 5.0, "own')  # The next line of a run that was killed.
    *world, second = _asks()
    assert marker.build(*world, 5.0, marker.parts_read(part, 5.0, MADE_WITH), keep) == whole
    asked = _owners(first + second)
    assert len(asked) == len(set(asked)) == 60
    assert sum(len(line['owners']) for line in marker.parts_read(part, 5.0, MADE_WITH)) == 60
    with pytest.raises(SystemExit, match='another staging'):
        marker.parts_read(part, 5.0, {'staging': 'other'})
    for another_time in (5.0 + marker.PART_AGE, 4.0):
        assert not marker.parts_read(part, another_time, {'staging': 'other'})
    assert part.stat().st_mode & 0o777 == 0o600


def test_a_part_with_an_owner_that_could_not_be_read_is_not_kept():
    kept = []
    world = _asks(fail=lambda uids: marker.Unreadable(marker.TOO_LONG) if 'owner-03' in uids else None)[:4]
    listed, counts = marker.build(*world, 5.0, keep=kept.append)
    assert counts['owners_unread'] == 1 and len(listed) == 59
    assert sorted(len(part['owners']) for part in kept) == [10, 25]


def test_parts_depend_on_the_buckets_the_people_left_out_and_the_code(monkeypatch, tmp_path):
    one = marker.rules('s', 'c', {'a', 'b'})
    assert one == marker.rules('s', 'c', {'b', 'a'})
    assert one != marker.rules('s2', 'c', {'a', 'b'}) and one != marker.rules('s', 'c2', {'a', 'b'})
    assert one != marker.rules('s', 'c', {'a'})
    (tmp_path / 'sql').write_text(marker.SQL_FILE.read_text() + ' ')
    (tmp_path / 'script').write_text(Path(marker.__file__).read_text() + ' ')
    for change in (
        lambda now: now.setattr(marker, 'SQL_FILE', tmp_path / 'sql'),
        lambda now: now.setattr(marker, '__file__', str(tmp_path / 'script')),
        lambda now: now.setenv('GOOGLE_CLOUD_PROJECT', 'other'),
        lambda now: now.setenv('FIRESTORE_DATABASE_ID', 'other'),
    ):
        with monkeypatch.context() as now:
            change(now)
            assert one != marker.rules('s', 'c', {'a', 'b'})
    (tmp_path / 'part').write_text('{"at": 5.0, "owners": [], "rows": [], "counts": {}}')  # Of the first version.
    with pytest.raises(SystemExit, match='another staging, copies, database, leave_out, code'):
        marker.parts_read(tmp_path / 'part', 5.0, one)


def _people(tmp_path):
    names = tmp_path / 'names'
    return '--leave-out', names, '--leave-out-sha256', hashlib.sha256(names.read_bytes()).hexdigest()


@pytest.fixture
def command(tmp_path, monkeypatch, capsys):
    """Runs the script's own ``main`` on a ledger with the given CPU values. Returns its code and its last line."""
    (tmp_path / 'names').write_text('a\n')
    for name in marker.ENVIRONMENT:
        monkeypatch.setenv(name, name)

    def run(cpu, ledger, *arguments, **own):
        asks, values = _asks(), _asks(cpu)[0].value
        buckets = {'BUCKET_BATCH_PIPELINE': asks[2], 'copies': asks[3], 'BUCKET_PRIVATE_CLOUD_SYNC': None}
        asks[2].name, asks[3].name = 'staging', 'copies'
        outside = {
            'ledger': lambda: ledger or asks[0].ledger,
            'gently': lambda asked: marker.Gently(asked, values, lambda _seconds: None),
            'buckets': lambda: SimpleNamespace(bucket=buckets.get),
            'records': lambda _names: asks[1],
            'trouble': lambda *_views: (None, None),
            'delete_after': lambda _bucket: 0,
            'run': marker.Run,
            'first': marker.First,
            'trouble_first': lambda *_views: (None, None),
        }
        code = marker.quietly(lambda: marker.main([*map(str, arguments)], SimpleNamespace(**{**outside, **own})))
        out = capsys.readouterr().out.splitlines()
        return code, json.loads(out[-1]) if out else None

    return run


def test_a_list_with_a_gap_is_not_written_and_goes_on_later(tmp_path, command, monkeypatch):
    output = tmp_path / 'list'
    arguments = 'list', '--leave-out', tmp_path / 'names', '--copies-bucket', 'copies', '--output', output
    slow = _asks(fail=lambda uids: marker.Unreadable(marker.TOO_LONG) if 'owner-03' in uids else None)[0].ledger
    good, *_, asked = _asks()
    want = {'mode': 'list', 'ended': 'owners_unread', 'owners_unread': 1}
    assert command((), slow, *arguments) == (1, want) and not output.exists()
    code, said = command((), good.ledger, *arguments)
    assert (code, said['recordings'], len(_owners(asked))) == (0, 60, 25)  # Only the part with the gap again.


def test_the_list_command_keeps_its_parts_until_the_list_is_written(tmp_path, command):
    output, part = tmp_path / 'list', tmp_path / 'list.part'
    arguments = 'list', '--leave-out', tmp_path / 'names', '--copies-bucket', 'copies', '--output', output
    assert command((0.5, 0.5, 0.8), None, *arguments) == (
        1,
        {'mode': 'list', 'ended': 'ledger_cpu', 'owners_read': 25},
    )
    assert not output.exists()
    with part.open('a') as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        with pytest.raises(SystemExit, match='another run'):
            command((), None, *arguments)
    code, said = command((), None, *arguments)
    assert (code, said['recordings'], len(output.read_text().splitlines())) == (0, 60, 61) and not part.exists()
    assert len(marker.read_list(output)) == 60
    with pytest.raises(SystemExit):
        command((), None, *arguments)


@pytest.mark.parametrize('cpu, end', [((0.75,), 'ledger_cpu'), ((NO_ANSWER,) * 10, 'blind')])
@pytest.mark.parametrize('what', ['check', 'mark', 'mark --apply', 'restart', 'dry run'])
def test_check_and_the_start_of_mark_ask_nothing_of_a_busy_ledger(tmp_path, command, cpu, end, what):
    asked = []
    ledger = SimpleNamespace(saving_on=None, run=lambda name, *_args, **_options: asked.append(name) or [])
    journal, listed = tmp_path / 'journal', tmp_path / 'listed'
    row = {'uid': 'u', 'session': 's', 'at': DAY.isoformat(), 'listed_at': time.time(), 'files': 1, 'missing': 0}
    row['staged_at'] = None
    journal.write_text(json.dumps(row) + '\n')
    marker.write_list(listed, [row])
    arguments = ['check', '--journal', journal]
    if what != 'check':
        arguments = ['mark', *_people(tmp_path), '--no-recordings-left-out', '--input', listed, '--journal', journal]
        arguments += ['--stop-file', tmp_path / 'STOP']
        arguments += ['--limit', 9, '--apply'] if what in ('mark --apply', 'restart') else []
    # Busy only once the list is polled and the owners are read: the journal's marks or the others come next.
    if what in ('restart', 'dry run'):
        cpu = 0.5, 0.5, *cpu
        states = [['u', 's', 'unmarked', {}]]
        ledger.run = lambda name, *_args, **_options: asked.append(name) or (states if name == 'poll' else [['u']])
    assert command(cpu, ledger, *arguments)[0] == end
    assert asked == (['poll', 'owners'] if what in ('restart', 'dry run') else [])


@pytest.fixture
def leaving_out(tmp_path, command):
    """Runs ``mark`` on recordings a, b and c. ``asked`` is what the ledger was asked, ``ahead`` what may be marked."""
    now, asked, ahead = time.time(), [], []
    listed, theirs, journal = (tmp_path / name for name in ('listed', 'theirs', 'journal'))
    rows = [{'uid': 'u', 'session': s, 'listed_at': now, 'files': 1, 'missing': 0, 'staged_at': None} for s in 'abc']
    marker.write_list(listed, rows)

    def answer(name, arguments=(), **_options):
        asked.append((name, [row['session'] for row in arguments] if name == 'poll' else None))
        states = [['u', row['session'], 'unmarked', {}] for row in arguments]
        return {'poll': states, 'others': [[0, '']]}.get(name, [['u']])

    class Run(marker.Run):
        def go(self, ahead_now):
            started()
            return ahead.extend(row['session'] for row in ahead_now) or 'done'

    started = lambda: None
    ledger = SimpleNamespace(run=answer, saving_on=lambda: True)

    def mark(*choice, people=None, apply=False, before_marking=lambda: None):
        nonlocal started
        started = before_marking
        arguments = ['mark', *(people or _people(tmp_path)), '--input', listed, '--journal', journal]
        arguments += ['--stop-file', tmp_path / 'STOP', *(['--limit', 9, '--apply'] if apply else []), *choice]
        return command((), ledger, *arguments, run=Run)

    def recordings(*pairs):
        theirs.write_text(''.join(json.dumps({'uid': uid, 'session': session}) + '\n' for uid, session in pairs))
        return '--leave-out-recordings', theirs, hashlib.sha256(theirs.read_bytes()).hexdigest()

    return SimpleNamespace(mark=mark, recordings=recordings, journal=journal, asked=asked, ahead=ahead)


@pytest.mark.parametrize('apply', [False, True])
def test_recordings_left_out_are_never_marked_and_their_file_is_checked_first(leaving_out, apply):
    # The same session of another person, and one that is not on the list, change nothing.
    choice = leaving_out.recordings(('u', 'b'), ('v', 'a'), ('u', 'z'))
    with pytest.raises(SystemExit, match='checksum'):
        leaving_out.mark(*choice[:2], 'f' * 64, apply=apply)
    assert not leaving_out.asked
    code, said = leaving_out.mark(*choice, apply=apply)
    assert code == 0 and leaving_out.asked[0] == ('poll', ['a', 'c'])
    if apply:
        assert leaving_out.ahead == ['a', 'c']
    else:
        assert (said['listed'], said['to_mark']) == (3, 2)
        assert _left_out(said) == (1, 0, 2)


def test_the_older_ones_first_is_a_choice_of_mark(tmp_path, command):
    now, sent = time.time(), []
    listed, journal = tmp_path / 'listed', tmp_path / 'journal'
    row = {'uid': 'u', 'listed_at': now, 'files': 900, 'missing': 0, 'staged_at': now, 'conversation': 'c'}
    marker.write_list(listed, [{**row, 'session': s} for s in 'ab'])

    def answer(name, arguments=(), **_options):
        sent.extend(arguments if name == 'mark' else ())
        marked = {row['session'] for row in sent}
        states = [['u', row['session'], 'waiting' if row['session'] in marked else 'unmarked', {}] for row in arguments]
        return {'poll': states, 'others': [[7, '']], 'mark': [['u', 'a'], ['u', 'b']]}.get(name, [['u']])

    ledger = SimpleNamespace(run=answer, saving_on=lambda: pytest.fail('asked'), saving=lambda: 'off')
    arguments = ['mark', '--first', *_people(tmp_path), '--no-recordings-left-out', '--input', listed]
    arguments += ['--journal', journal, '--stop-file', tmp_path / 'STOP']
    own = {'trouble': None, 'delete_after': lambda _bucket: 14 * 86400}
    for wrong in ([], ['--saver-starts', '2026-12-30T06:00']):  # Whose six o'clock?
        with pytest.raises(SystemExit):
            command((), ledger, *arguments, *wrong, **own)
    arguments += ['--saver-starts', datetime.fromtimestamp(now + 86400, timezone.utc).isoformat()]
    with pytest.raises(SystemExit):
        command((), ledger, *(argument for argument in arguments if argument != '--first'), **own)
    code, said = command((), ledger, *arguments, **own)
    assert (code, said['mode'], said['to_mark'], said['files'], said['expiring']) == (0, 'dry_run', 2, 1800, 0)
    said = command((), ledger, *arguments, '--limit', 1, **own)[1]
    assert (said['to_mark'], said['files'], said['expiring']) == (1, 900, 0)
    keeps_a_day = {**own, 'delete_after': lambda _bucket: 86400}  # Not gone yet, but gone when saving starts.
    said = command((), ledger, *arguments, **keeps_a_day)[1]
    assert (said['to_mark'], said['expiring'], said['files_expiring']) == (0, 2, 1800)
    for wrong in ([], ['--limit', 0]):
        with pytest.raises(SystemExit):
            command((), ledger, *arguments, *wrong, '--apply', **own)
    assert not sent and not journal.exists()

    class First(marker.First):
        def go(self, ahead):
            return super().go(ahead, lambda _seconds: None)

    arguments += ['--limit', 2, '--apply']
    assert command((), ledger, *arguments, first=First, **keeps_a_day) == (0, {'mode': 'apply', 'ended': 'done'})
    assert not sent
    assert command((), ledger, *arguments, first=First, **own) == (0, {'mode': 'apply', 'ended': 'limit'})
    assert [mark['at'] for mark in sent] == [marker.place(row).isoformat()] * 2


def test_undo_can_take_back_only_what_must_be_left_out_by_now(tmp_path, command):
    marks = [{'uid': uid, 'session': f's-{uid}', 'conversation': 'c', 'at': DAY.isoformat()} for uid in 'abc']
    (tmp_path / 'journal').write_text(''.join(json.dumps(mark) + '\n' for mark in marks))
    sent, answers = [], {'undo': [['b', 's-b', True], ['c', 's-c', False]], 'erasing': [['c', 's-c']]}
    ledger = SimpleNamespace(run=lambda name, rows, **_options: sent.append((name, rows)) or answers[name])
    records = SimpleNamespace(left_out=lambda found: ['named' if row['uid'] == 'b' else None for row in found])
    arguments = 'undo', '--journal', tmp_path / 'journal', '--apply', '--leave-out', tmp_path / 'names'
    checksum = hashlib.sha256((tmp_path / 'names').read_bytes()).hexdigest()
    for wrong in ((), ('--leave-out-sha256', 'another')):
        with pytest.raises(SystemExit):
            command((), ledger, *arguments, *wrong, records=lambda _names: records)
    assert not sent
    code, said = command((), ledger, *arguments, '--leave-out-sha256', checksum, records=lambda _names: records)
    # Only the ledger knows that the files of c are due for erasure: storage was off and is on again.
    assert (code, said) == (0, {'mode': 'undo', 'undone': 1, 'taken': 1, 'names': 1, 'erasing': 1})
    asked = [(name, [row['uid'] for row in rows]) for name, rows in sent]
    assert asked == [('erasing', ['a', 'b', 'c']), ('undo', ['c', 'b'])]


def _left_out(said):
    return tuple(said['recordings_left_out' + name] for name in ('', '_too_late', '_unknown'))


@pytest.mark.parametrize('apply', [False, True])
def test_mark_says_whether_recordings_are_left_out(leaving_out, apply):
    both = '--no-recordings-left-out', *leaving_out.recordings(('u', 'b'))
    for choice in ((), both):
        with pytest.raises(SystemExit):
            leaving_out.mark(*choice, apply=apply)
    with pytest.raises(SystemExit, match='empty'):
        leaving_out.mark(*leaving_out.recordings(), apply=apply)
    assert not leaving_out.asked
    assert leaving_out.mark('--no-recordings-left-out', apply=apply)[0] == 0
    assert leaving_out.asked[0] == ('poll', ['a', 'b', 'c'])


def test_a_recording_that_was_marked_before_it_was_left_out_is_counted_apart(leaving_out, capsys):
    marks = [{'uid': 'u', 'session': session, 'at': DAY.isoformat()} for session in 'bz']
    leaving_out.journal.write_text(''.join(json.dumps(mark) + '\n' for mark in marks))
    choice = leaving_out.recordings(('u', 'a'), ('u', 'b'), ('u', 'z'), ('u', 'y'))
    planned = leaving_out.mark(*choice)[1]
    assert _left_out(planned) == (1, 2, 1) and planned['in_journal'] == 2  # Undone or not, on the list or not.

    said = []  # A real run says it before its first mark.
    leaving_out.mark(*choice, apply=True, before_marking=lambda: said.append(json.loads(capsys.readouterr().out)))
    assert _left_out(said[0]) == (1, 2, 1) and (said[0]['to_mark'], said[0]['in_journal']) == (1, 2)


def test_the_journal_is_read_only_once_no_other_run_can_write_it(leaving_out, monkeypatch):
    def locked(_file, _how):
        leaving_out.journal.write_text(json.dumps({'uid': 'u', 'session': 'b', 'at': DAY.isoformat()}))

    said = []
    monkeypatch.setattr(marker.fcntl, 'flock', locked)
    monkeypatch.setattr(marker, 'print', lambda line, **_options: said.append(json.loads(line)), raising=False)
    leaving_out.mark(*leaving_out.recordings(('u', 'b')), apply=True)
    assert (said[0]['mode'], said[0]['in_journal'], _left_out(said[0])) == ('start', 1, (0, 1, 0))


@pytest.mark.parametrize('apply', [False, True])
def test_mark_starts_only_with_the_expected_people_left_out(tmp_path, leaving_out, apply):
    people = _people(tmp_path)
    (tmp_path / 'names').write_text('b\n')  # Newer, and not the file that was meant.
    with pytest.raises(SystemExit, match='--leave-out is not the file'):
        leaving_out.mark('--no-recordings-left-out', people=people, apply=apply)
    with pytest.raises(SystemExit):
        leaving_out.mark('--no-recordings-left-out', people=people[:2], apply=apply)
    assert not leaving_out.asked


def test_a_list_is_whole_or_not_there(tmp_path):
    path, row = tmp_path / 'list', {'uid': 'u', 'listed_at': time.time()}
    with pytest.raises(TypeError):
        marker.write_list(path, [row, object()])  # Ends while it writes, like Ctrl-C.
    assert not path.exists()
    marker.write_list(path, [row, row])
    assert marker.read_list(path) == [row, row] and [*tmp_path.iterdir()] == [path]
    assert path.stat().st_mode & 0o777 == 0o600
    whole = path.read_text()
    marker.write_list(path, [row, {**row, 'listed_at': time.time() + 60}])
    with pytest.raises(SystemExit, match='future'):
        marker.read_list(path)
    for cut in ('', whole[:-3], ''.join(whole.splitlines(True)[:2]), ''.join(whole.splitlines(True)[1:])):
        path.write_text(cut)
        with pytest.raises(SystemExit, match='does not end with'):
            marker.read_list(path)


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
    with pytest.raises(marker.Unreadable):
        marker.named_people(names)
    names.write_text('\n')
    monkeypatch.undo()
    with pytest.raises(marker.Unreadable):
        marker.named_people(names)


def test_undo_takes_back_only_marks_that_wait(start, capsys):
    start.at = (1, start.stop_file.touch)
    start.ledger.takes = False
    assert start.begin(rows(3, start.clock)) == 'stop_file'
    start.ledger.marks[('owner', 's00000')][1] = 'taken'
    world = SimpleNamespace(ledger=lambda: start.ledger)
    for more, want in (
        ([], {'mode': 'dry_run', 'taken': 1, 'waiting': 2}),
        (['--apply'], {'mode': 'undo', 'undone': 2, 'taken': 1}),
    ):
        assert marker.main(['undo', '--journal', str(start.path), *more], world) == 0
        assert json.loads(capsys.readouterr().out) == want
    assert list(start.ledger.marks) == [('owner', 's00000')]

    # The newest marks are the ones still open. What was undone is said also when the next question fails.
    start.path.write_text(''.join(json.dumps(row) + '\n' for row in rows(1200, start.clock)))
    answers = [lambda marks: [[row['uid'], row['session'], True] for row in marks]]
    start.ledger.run = lambda _name, marks, write: answers.pop()(marks) if answers else asked_again(marks)

    def asked_again(marks):
        assert [row['session'] for row in marks] == [f's{i:05d}' for i in range(199, -1, -1)]
        raise marker.Unreadable('kubectl failed')

    with pytest.raises(marker.Unreadable):
        marker.main(['undo', '--journal', str(start.path), '--apply'], world)
    assert json.loads(capsys.readouterr().out) == {'mode': 'undo', 'undone': 1000, 'taken': 0}


def test_errors_show_no_text_that_could_name_a_person():
    def fail(error):
        def command():
            raise error

        return command

    assert marker.quietly(fail(ValueError('users/owner/conversations/c'))) == 'failed: ValueError'
    assert marker.quietly(fail(marker.Unreadable('no metric'))) == 'no metric'
    assert marker.quietly(lambda: 1) == 1
