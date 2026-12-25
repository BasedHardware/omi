"""Late Go upload repair: dry by default, counts only, resumable, fenced. No cloud IO."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

from google.api_core.exceptions import FailedPrecondition, NotFound
import pytest

from scripts import repair_go_late_uploads as repair
from tests.unit.test_go_late_uploads import CASES, go_row
from utils.conversations import home_step
from utils.home_feed.projection import reveal_display

UID = 'synthetic-owner'
DUE_AFTER = 72 * 3600


class Reference:
    def __init__(self, client, path):
        self.client, self.path, self.id = client, path, path.rsplit('/', 1)[-1]

    @property
    def parent(self):
        if self.path.count('/') == 1:
            return None
        owner = SimpleNamespace(id=self.path.split('/')[1])
        prefix = self.path.rsplit('/', 1)[0] + '/'
        return SimpleNamespace(parent=owner, where=lambda *, filter: Query(self.client, prefix).where(filter=filter))

    def get(self):
        self.client.documents_read += 1
        return self.client.snapshot(self.path)

    def update(self, patch, *, option):
        if self.path not in self.client.rows:
            raise NotFound('synthetic removed row')
        if option._last_update_time != self.client.versions[self.path]:
            raise FailedPrecondition('synthetic changed row')
        self.client.writes += 1
        row = self.client.rows[self.path]
        for field, value in patch.items():
            base, _, nested = field.partition('.')
            if nested:
                row[base][nested] = value
            else:
                row[field] = value


class Query:
    def __init__(self, client, prefix=''):
        self.client, self.prefix, self.orders, self.cursor = client, prefix, [], None

    def where(self, *, filter):
        self.field, self.op, self.value = filter.field_path, filter.op_string, filter.value
        return self

    def order_by(self, field, direction='ASCENDING'):
        self.orders.append((field, direction))
        return self

    def select(self, fields):
        assert not {'transcript_segments', 'structured'} & set(fields)
        return self

    def limit(self, take):
        self.take = take
        return self

    def start_after(self, cursor):
        self.cursor = (cursor['summary_due_at'], cursor['__name__'].path)
        return self

    def stream(self):
        rows = [
            (row[self.field], path)
            for path, row in self.client.rows.items()
            if path.startswith(self.prefix)
            and row.get(self.field) is not None
            and (row[self.field] > self.value if self.op == '>' else row[self.field] <= self.value)
        ]
        rows.sort(reverse=self.orders[0][1] == 'DESCENDING')
        page = [path for due, path in rows if self.cursor is None or (due, path) > self.cursor][: self.take]
        self.client.documents_read += max(1, len(page))
        return [self.client.snapshot(path) for path in page]


class Client:
    project = 'synthetic'

    def __init__(self, rows):
        self.rows = {f'users/{UID}/conversations/{cid}': deepcopy(row) for cid, row in rows.items()}
        self.versions = {path: datetime(2026, 12, 1, tzinfo=timezone.utc) for path in self.rows}
        self.writes = self.documents_read = 0

    def collection_group(self, collection):
        assert collection == 'conversations'
        return Query(self)

    def document(self, path):
        return Reference(self, path)

    def snapshot(self, path):
        row = deepcopy(self.rows.get(path))
        reference = self.document(path)
        return SimpleNamespace(
            id=reference.id,
            reference=reference,
            exists=row is not None,
            update_time=self.versions.get(path),
            to_dict=lambda: deepcopy(row),
        )

    def row(self, cid):
        return self.rows[f'users/{UID}/conversations/{cid}']


def stored(cid='go', case='late', **changes):
    """The row as Go stored it before the mark."""
    row = go_row(case, id=cid, sync_batch_session_id=cid)
    pending = row['started_at'].timestamp() + CASES[case]['age_seconds']
    row.update(
        processing_tier=None,
        terminal_no_derived_effects=None,
        summary_blocked_reason=None,
        summary_title_provenance='server_minimum',
        summary_first_pending_at=pending,
        summary_due_at=pending + DUE_AFTER,
        home_sort_at=row['started_at'],
        structured={
            'title': 'Recording · 3:04 PM',
            'title_provenance': 'server_minimum',
            'overview': '',
            'emoji': '💬',
        },
    )
    return {**row, **changes}


def card(row, text):
    return {
        'status': 'completed',
        'started_at': row['started_at'] - timedelta(seconds=5),
        'finished_at': row['finished_at'] + timedelta(seconds=5),
        'structured': {'title': 'A card', 'overview': 'Notes'},
        'transcript_segments': [{'text': text, 'start': 5.0, 'end': 14.0}],
    }


def test_a_dry_run_counts_and_writes_nothing():
    client = Client({'go': stored()})
    before = deepcopy(client.rows)
    result = repair.run_repair(client)
    assert result == {'apply': False, 'scanned': 1, 'reads': client.documents_read, 'outcomes': {'would_show': 1}}
    assert client.rows == before and client.writes == 0


def test_apply_stores_the_row_go_now_stores_and_home_shows_it():
    client = Client({'go': stored()})
    before = deepcopy(client.row('go'))
    assert home_step.classify(before) == home_step.NOISE
    assert repair.run_repair(client, apply=True)['outcomes'] == {'shown': 1}
    row = client.row('go')
    for field, want in CASES['late']['row'].items():
        base, _, nested = field.partition('.')
        assert (row[base][nested] if nested else row.get(base)) == want or field == 'summary_output_present'
    assert home_step.classify(row) == home_step.READY
    assert row['home_sort_at'] == before['home_sort_at'] and row['started_at'] == before['started_at']
    assert reveal_display(UID, row['home_display'])['title'] == CASES['late']['row']['structured.title']
    assert repair.run_repair(client, apply=True)['scanned'] == 0


@pytest.mark.parametrize('name', sorted(name for name, case in CASES.items() if case['home_step']))
def test_the_repair_decides_as_go_does(name):
    rows = {'go': stored(case=name)}
    if text := CASES[name].get('card_text'):
        rows['card'] = card(rows['go'], text)
    client = Client(rows)
    outcomes = repair.run_repair(client, apply=True)['outcomes']
    assert (
        outcomes
        == {
            'ready': {'shown': 1},
            'noise': {'on_another_card' if name.startswith('on_another_card') else 'too_short': 1},
        }[CASES[name]['home_step']]
    )
    assert home_step.classify(client.row('go')) == CASES[name]['home_step']


def test_two_uploads_of_one_recording_become_one_card():
    client = Client({'a': stored('a'), 'b': stored('b')})
    assert repair.run_repair(client, apply=True)['outcomes'] == {'on_another_card': 1, 'shown': 1}


@pytest.mark.parametrize(
    'changes, outcome',
    [
        ({'deleted': True}, 'deleted'),
        ({'discarded': True}, 'deleted'),
        ({'sync_merged_into': 'other'}, 'deleted'),
        ({'recording': True}, 'not_go_upload'),
        ({'sync_batch_session_id': 'other'}, 'not_go_upload'),
        ({'status': 'processing'}, 'busy'),
        ({'finalization_status': 'queued'}, 'busy'),
        ({'user_title': 'Mine'}, 'settled'),
        ({'summary_output_present': True}, 'settled'),
        ({'summary_blocked_reason': 'blocked_byok'}, 'settled'),
        ({'processing_tier': 'historical'}, 'settled'),
        ({'capture_time_trust': 'untrusted'}, 'not_late'),
        ({'transcript_segments': 'not sealed'}, 'unreadable'),
    ],
)
def test_other_rows_are_left_alone(changes, outcome):
    client = Client({'go': stored(**changes)})
    before = deepcopy(client.rows)
    assert repair.run_repair(client, apply=True)['outcomes'] == {outcome: 1}
    assert client.rows == before


def test_a_recording_uploaded_in_time_is_left_alone():
    row = stored()
    row['summary_first_pending_at'] = row['started_at'].timestamp() + DUE_AFTER
    assert repair.run_repair(Client({'go': row}), apply=True)['outcomes'] == {'not_late': 1}


@pytest.mark.parametrize('change', ['edited', 'deleted between page and read', 'removed'])
def test_a_row_that_changes_after_the_scan_is_never_overwritten(monkeypatch, change):
    client = Client({'go': stored()})
    path = f'users/{UID}/conversations/go'
    if change == 'deleted between page and read':
        original = Reference.get

        def deleted(reference):
            client.rows[path]['deleted'] = True
            return original(reference)

        monkeypatch.setattr(Reference, 'get', deleted)
    else:
        original = repair.historical_update

        def changed(*args):
            if change == 'removed':
                del client.rows[path]
            else:
                client.versions[path] += timedelta(seconds=1)
            return original(*args)

        monkeypatch.setattr(repair, 'historical_update', changed)
    outcomes = repair.run_repair(client, apply=True)['outcomes']
    assert outcomes == ({'deleted': 1} if change.startswith('deleted') else {'conflict': 1})
    assert client.writes == 0 and (change != 'removed' or path not in client.rows)


@pytest.mark.parametrize('apply', [False, True])
def test_a_run_resumes_from_its_private_cursor(tmp_path, apply):
    rows = {f'go{i}': stored(f'go{i}') for i in range(5)}
    for i, row in enumerate(rows.values()):
        row['summary_due_at'] += i // 2  # ties order by path
        for field in ('started_at', 'finished_at'):
            row[field] -= timedelta(hours=i)  # five separate recordings
    client, cursor = Client(rows), tmp_path / 'cursor.json'
    first = repair.run_repair(client, apply=apply, page_size=2, limit=3, cursor_file=cursor)
    assert first['scanned'] == 3 and cursor.stat().st_mode & 0o777 == 0o600
    rest = repair.run_repair(
        client, apply=apply, page_size=2, cursor_file=cursor, start_after=json.loads(cursor.read_text())
    )
    assert rest['scanned'] == 2
    assert client.writes == (5 if apply else 0)


def test_the_command_prints_counts_and_never_ids_or_text(monkeypatch, capsys):
    from database import _client

    client = Client({'go-secret': stored('go-secret')})
    monkeypatch.setattr(_client, 'get_firestore_client', lambda: client)
    monkeypatch.setattr('sys.argv', ['repair'])
    repair.main()
    output = capsys.readouterr()
    assert json.loads(output.out)['outcomes'] == {'would_show': 1} and client.writes == 0
    assert json.loads(output.out)['reads'] == client.documents_read

    monkeypatch.setattr(client, 'collection_group', lambda _name: 1 / 0)
    with pytest.raises(SystemExit):
        repair.main()
    output_failed = capsys.readouterr()
    assert json.loads(output_failed.err) == {'failed': 1}
    for text in (output.out, output.err, output_failed.out, output_failed.err):
        assert 'secret' not in text and UID not in text and 'planning' not in text


def test_a_production_run_needs_the_project_named():
    client = SimpleNamespace(project='based-hardware')
    repair.guard_apply_project(client, False, None)
    repair.guard_apply_project(client, True, 'based-hardware')
    with pytest.raises(ValueError):
        repair.guard_apply_project(client, True, None)
