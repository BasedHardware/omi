"""The count of tasks stored by old zone rules: proof per task, totals only, bounded reads."""

import json
import zoneinfo
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from scripts import count_tasks_due_by_old_zone_rules as script

NOW = datetime(2026, 12, 25, 20, tzinfo=timezone.utc)
RIGHT = datetime(2027, 1, 10, 16, tzinfo=timezone.utc)  # 09:00 in Vancouver at UTC-7
STORED = RIGHT + timedelta(hours=1)  # the same words at UTC-8


@pytest.fixture
def old_files(tmp_path):
    """Zone files where Vancouver is UTC-8 in winter: Los Angeles still changes its clocks."""
    (tmp_path / 'America').mkdir()
    source = (script.NEW_ZONE_FILES / 'America/Los_Angeles').read_bytes()
    (tmp_path / 'America/Vancouver').write_bytes(source)
    return tmp_path


def _task(due_at=STORED, words='2027-01-10T09:00', zone='America/Vancouver', **fields):
    due = {'kind': 'instant', 'instant': due_at, 'timezone': zone, 'expression': words}
    return {'due': due, 'due_at': due_at, 'status': 'active', 'completed': False, **fields}


@pytest.mark.parametrize(
    ('task', 'expected'),
    [
        (_task(), 'an_hour_off'),
        (_task(due_at=RIGHT), 'not_reproduced'),
        (_task(due_at=STORED + timedelta(minutes=5)), 'not_reproduced'),
        (_task(words='2027-01-10T09:00-08:00'), 'not_reproduced'),
        (_task(words='2027-07-10T09:00', due_at=datetime(2027, 7, 10, 16, tzinfo=timezone.utc)), 'right'),
        (_task(due=None), 'no_stored_words'),
        (_task(due={'kind': 'date', 'date': '2027-01-10', 'timezone': 'America/Vancouver'}), 'no_stored_words'),
        (_task(exported=True), 'sent_to_another_app'),
        (_task(deleted=True), 'not_open'),
        (_task(status='cancelled'), 'not_open'),
    ],
)
def test_only_a_proven_task_counts(old_files, task, expected):
    before = zoneinfo.TZPATH
    assert script.classify(task, NOW, old_files) == expected
    assert zoneinfo.TZPATH == before


def test_new_rules_given_as_old_ones_are_refused(tmp_path):
    with pytest.raises(ValueError, match='already has the new rules'):
        script.check_old_rules(script.NEW_ZONE_FILES)
    with pytest.raises(ValueError, match='no zone files'):
        script.check_old_rules(tmp_path)


class _Query:
    """One collection read. Has no write method, so a write in the script fails."""

    def __init__(self, client, rows):
        self.client, self.rows, self.size, self.after = client, rows, None, None

    def _same(self, *_args, **_kwargs):
        return self

    where = order_by = select = _same

    def limit(self, size):
        self.size = size
        return self

    def start_after(self, row):
        self.after = row
        return self

    def stream(self):
        start = self.rows.index(self.after) + 1 if self.after is not None else 0
        rows = self.rows[start : start + self.size]
        self.client.reads += max(1, len(rows))
        return iter(rows)


class _Client:
    def __init__(self, *accounts):
        self.reads = 0
        self.users = [
            SimpleNamespace(reference=SimpleNamespace(collection=lambda _name, t=tasks: _Query(self, self._rows(t))))
            for tasks in accounts
        ]

    @staticmethod
    def _rows(tasks):
        return [SimpleNamespace(to_dict=lambda t=task: t) for task in tasks]

    def collection(self, name):
        assert name == 'users'
        return _Query(self, self.users)


def test_totals_only_and_every_page_is_read(old_files, monkeypatch, capsys):
    monkeypatch.setattr(script, 'USER_PAGE', 2)
    client = _Client([_task(), _task(due=None)], [], [_task()], [_task(exported=True)])
    script.main(['--project', 'demo', '--old-zone-files', str(old_files), '--max-reads', '100'], client=client)
    assert json.loads(capsys.readouterr().out) == {
        'accounts': 4,
        'future_tasks': 4,
        'an_hour_off': 2,
        'right': 0,
        'not_reproduced': 0,
        'no_stored_words': 1,
        'sent_to_another_app': 1,
        'not_open': 0,
        'reads': client.reads,
        'complete': True,
    }


@pytest.mark.parametrize('limit', range(1, 12))
def test_the_read_limit_holds_and_a_cut_count_says_so(old_files, monkeypatch, limit):
    monkeypatch.setattr(script, 'USER_PAGE', 2)
    client = _Client([_task()] * 3, [], [_task()])
    result = script.count(client, old_zone_files=old_files, max_reads=limit, now=NOW)
    assert client.reads == result['reads'] <= limit
    assert result['complete'] == (limit > 8)
    assert result['an_hour_off'] == 4 or not result['complete']


def test_a_read_limit_is_required_and_positive(old_files):
    for limit in ([], ['--max-reads', '0']):
        with pytest.raises(SystemExit):
            script.main(['--project', 'demo', '--old-zone-files', str(old_files), *limit], client=_Client())
