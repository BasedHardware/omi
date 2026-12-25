"""Late Go upload repair: dry by default, counts only, resumable, fenced. No cloud IO."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

from google.api_core.exceptions import Aborted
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

    def get(self, transaction=None):
        self.client.documents_read += 1
        if transaction is not None:
            transaction.saw(self.path)
        return self.client.snapshot(self.path)


class Transaction:
    """Commits only when no row it read has changed; the SDK's own decorator drives the hooks."""

    _read_only, _max_attempts, _id = False, 1, None

    def __init__(self, client):
        self.client = client

    def _clean_up(self):
        self.seen, self.patches = {}, []

    def _begin(self, retry_id=None):
        self._id = b'synthetic'

    def _rollback(self):
        self._clean_up()

    def saw(self, path):
        assert not self.patches, 'a read after the write'
        self.seen[path] = self.client.versions.get(path)

    def update(self, reference, patch):
        assert reference.path in self.seen, 'a write to a row this transaction did not read'
        self.patches.append((reference.path, patch))

    def _commit(self):
        if self.patches:
            self.client.before_commit()
        if any(self.client.versions.get(path) != version for path, version in self.seen.items()):
            raise Aborted('synthetic contention')
        for path, patch in self.patches:
            self.client.edit(path, patch)
            self.client.writes += 1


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

    def count(self):
        self.client.documents_read += 1
        rows = SimpleNamespace(value=len(self.paths()))
        return SimpleNamespace(get=lambda: [[rows]])

    def stream(self, transaction=None):
        page = self.paths()
        self.client.documents_read += max(1, len(page))
        if transaction is not None:
            for path in page:
                transaction.saw(path)
        return [self.client.snapshot(path) for path in page]

    def paths(self):
        rows = [
            (row[self.field], path)
            for path, row in self.client.rows.items()
            if path.startswith(self.prefix)
            and row.get(self.field) is not None
            and (row[self.field] > self.value if self.op == '>' else row[self.field] <= self.value)
        ]
        rows.sort(reverse=self.orders[0][1] == 'DESCENDING')
        return [path for due, path in rows if self.cursor is None or (due, path) > self.cursor][: self.take]


class Client:
    project = 'synthetic'

    def __init__(self, rows):
        self.rows = {f'users/{UID}/conversations/{cid}': deepcopy(row) for cid, row in rows.items()}
        self.versions = {path: datetime(2026, 12, 1, tzinfo=timezone.utc) for path in self.rows}
        self.writes = self.documents_read = 0
        self.before_commit = lambda: None

    def transaction(self, max_attempts=None):
        return Transaction(self)

    def edit(self, path, patch):
        self.versions[path] += timedelta(seconds=1)
        row = self.rows[path]
        for field, value in patch.items():
            base, _, nested = field.partition('.')
            if nested:
                row[base][nested] = value
            else:
                row[field] = value

    def remove(self, path):
        del self.rows[path], self.versions[path]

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


def run(client, max_reads=10_000, **options):
    return repair.run_repair(client, repair.Reads(max_reads), **options)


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
    result = run(client)
    assert result == {
        'apply': False,
        'scanned': 1,
        'reads': client.documents_read,
        'stopped': None,
        'outcomes': {'would_show': 1},
    }
    assert client.rows == before and client.writes == 0


def test_apply_stores_the_row_go_now_stores_and_home_shows_it():
    client = Client({'go': stored()})
    before = deepcopy(client.row('go'))
    assert home_step.classify(before) == home_step.NOISE
    assert run(client, apply=True)['outcomes'] == {'shown': 1}
    row = client.row('go')
    for field, want in CASES['late']['row'].items():
        base, _, nested = field.partition('.')
        assert (row[base][nested] if nested else row.get(base)) == want or field == 'summary_output_present'
    assert home_step.classify(row) == home_step.READY
    assert row['home_sort_at'] == before['home_sort_at'] and row['started_at'] == before['started_at']
    assert reveal_display(UID, row['home_display'])['title'] == CASES['late']['row']['structured.title']
    assert run(client, apply=True)['scanned'] == 0


@pytest.mark.parametrize('name', sorted(name for name, case in CASES.items() if case['home_step']))
def test_the_repair_decides_as_go_does(name):
    rows = {'go': stored(case=name)}
    if text := CASES[name].get('card_text'):
        rows['card'] = card(rows['go'], text)
    client = Client(rows)
    outcomes = run(client, apply=True)['outcomes']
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
    assert run(client, apply=True)['outcomes'] == {'on_another_card': 1, 'shown': 1}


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
    assert run(client, apply=True)['outcomes'] == {outcome: 1}
    assert client.rows == before


def test_a_recording_uploaded_in_time_is_left_alone():
    row = stored()
    row['summary_first_pending_at'] = row['started_at'].timestamp() + DUE_AFTER
    assert run(Client({'go': row}), apply=True)['outcomes'] == {'not_late': 1}


MEANWHILE = {
    'deleted': (lambda client, path: client.edit(path, {'deleted': True}), 'deleted'),
    'removed': (lambda client, path: client.remove(path), 'deleted'),
    'merged': (lambda client, path: client.edit(path, {'sync_merged_into': 'other'}), 'deleted'),
    'titled': (lambda client, path: client.edit(path, {'user_title': 'Mine'}), 'settled'),
}


@pytest.mark.parametrize('moment', ['before the transaction reads', 'between the read and the write'])
@pytest.mark.parametrize('change', sorted(MEANWHILE))
def test_a_row_that_changes_after_the_scan_is_judged_again(monkeypatch, change, moment):
    client = Client({'go': stored()})
    path = f'users/{UID}/conversations/go'
    act, outcome = MEANWHILE[change]
    pending = [lambda: act(client, path)]

    def once():
        if pending:
            pending.pop()()

    if moment.startswith('between'):
        client.before_commit = once
    else:
        original = Reference.get
        monkeypatch.setattr(Reference, 'get', lambda reference, **kwargs: (once(), original(reference, **kwargs))[1])
    result = run(client, apply=True)
    assert result['outcomes'] == {outcome: 1} and not pending
    assert client.writes == 0 and client.rows.get(path, {}).get('processing_tier') is None
    assert (path in client.rows) is (change != 'removed')
    assert result['reads'] == client.documents_read


def test_an_edit_that_leaves_the_row_hidden_is_kept_by_the_retry():
    client = Client({'go': stored()})
    edits = [{'starred': True}]
    client.before_commit = lambda: edits and client.edit(f'users/{UID}/conversations/go', edits.pop())
    assert run(client, apply=True)['outcomes'] == {'shown': 1}
    assert client.row('go')['starred'] is True and client.writes == 1


def test_a_row_that_never_settles_is_left_as_a_conflict(monkeypatch):
    client = Client({'go': stored()})
    monkeypatch.setattr('database.firestore_transaction_retry.time.sleep', lambda _seconds: None)
    client.before_commit = lambda: client.edit(f'users/{UID}/conversations/go', {'starred': True})
    assert run(client, apply=True)['outcomes'] == {'conflict': 1} and client.writes == 0


@pytest.mark.parametrize('apply', [False, True])
@pytest.mark.parametrize('max_reads', range(1, 24))
def test_a_run_never_passes_its_read_limit_and_resumes_where_it_stopped(tmp_path, apply, max_reads):
    rows = {f'go{i}': stored(f'go{i}') for i in range(3)}
    for i, row in enumerate(rows.values()):
        row['summary_due_at'] += i
        for field in ('started_at', 'finished_at'):
            row[field] -= timedelta(hours=i)
    client, cursor = Client(rows), tmp_path / 'cursor.json'
    result = run(client, max_reads=max_reads, apply=apply, cursor_file=cursor)
    assert client.documents_read == result['reads'] <= max_reads
    assert result['stopped'] == 'read_limit' and result['scanned'] < 3
    assert cursor.exists() is (result['scanned'] > 0)
    rest = run(client, apply=apply, start_after=json.loads(cursor.read_text()) if cursor.exists() else None)
    assert result['scanned'] + rest['scanned'] == 3 and rest['stopped'] is None
    assert client.writes == (3 if apply else 0)


def test_the_plan_counts_rows_and_reads_without_reading_a_row():
    client = Client({f'go{i}': stored(f'go{i}') for i in range(3)})
    reads = repair.Reads(5000)
    plan = repair.plan_reads(client, reads)
    assert plan == {'rows_to_scan': 3, 'reads_per_late_upload': 17, 'estimated_reads': 59, 'read_limit': 5000}
    assert reads.used == 5 and client.documents_read == 1
    assert repair.plan_reads(client, repair.Reads(2))['rows_to_scan'] == 2
    with pytest.raises(ValueError):
        repair.Reads(0)


@pytest.mark.parametrize('apply', [False, True])
def test_a_run_resumes_from_its_private_cursor(tmp_path, apply):
    rows = {f'go{i}': stored(f'go{i}') for i in range(5)}
    for i, row in enumerate(rows.values()):
        row['summary_due_at'] += i // 2  # ties order by path
        for field in ('started_at', 'finished_at'):
            row[field] -= timedelta(hours=i)  # five separate recordings
    client, cursor = Client(rows), tmp_path / 'cursor.json'
    first = run(client, apply=apply, page_size=2, limit=3, cursor_file=cursor)
    assert first['scanned'] == 3 and cursor.stat().st_mode & 0o777 == 0o600
    rest = run(client, apply=apply, page_size=2, cursor_file=cursor, start_after=json.loads(cursor.read_text()))
    assert rest['scanned'] == 2
    assert client.writes == (5 if apply else 0)


def test_the_command_prints_counts_and_never_ids_or_text(monkeypatch, capsys):
    client = Client({'go-secret': stored('go-secret')})
    monkeypatch.setattr(repair, 'get_firestore_client', lambda: client)
    monkeypatch.setattr('sys.argv', ['repair', '--max-reads', '900'])
    repair.main()
    output = capsys.readouterr()
    plan, result = (json.loads(line) for line in output.out.splitlines())
    assert plan['plan']['rows_to_scan'] == 1 and plan['plan']['read_limit'] == 900
    assert result['outcomes'] == {'would_show': 1} and client.writes == 0
    assert result['reads'] == client.documents_read

    monkeypatch.setattr(client, 'collection_group', lambda _name: 1 / 0)
    with pytest.raises(SystemExit):
        repair.main()
    output_failed = capsys.readouterr()
    assert json.loads(output_failed.err) == {'failed': 1}
    monkeypatch.setattr('sys.argv', ['repair'])
    with pytest.raises(SystemExit):  # No run without a read limit.
        repair.main()
    for text in (output.out, output.err, output_failed.out, output_failed.err):
        assert 'secret' not in text and UID not in text and 'planning' not in text


def test_a_production_run_needs_the_project_named():
    client = SimpleNamespace(project='based-hardware')
    repair.guard_apply_project(client, False, None)
    repair.guard_apply_project(client, True, 'based-hardware')
    with pytest.raises(ValueError):
        repair.guard_apply_project(client, True, None)
