#!/usr/bin/env python3
"""Mark older Go Batch recordings as owing a save of their playable audio, so that workerd saves them like new ones.

A mark is ``sessions.audio_retry_at``. workerd asks Python for every recording whose mark is due, and empties it when
the save has settled every piece. The save, its checks and its erasure debt are the serving ones. Marks rise in the
order of the list, and only a published recording that owes nothing and still has an unsettled piece gets one, so a
rerun is safe. The statements are in ``backend-go/internal/adapters/sessionstore/audio_marks.sql``.

    list   writes the private list, soonest erasure first. Read-only.
    mark   dry run unless --apply: marks up to 200 recordings, waits until fewer than 100 are open, repeats.
    undo   dry run unless --apply: empties the marks in the journal that workerd has not taken.
    check  read-only: what became of every recording in the journal, and files written after a delete.

PRIVATE FILES: the list, the journal and the --leave-out file name people. They stay on the operator's machine with
mode 0600; delete them after the run. Output has counts only.

The list leaves out: people in --leave-out, under legal hold, without an account, with a deletion started or with cloud
storage off; conversations that are deleted, merging or unresolved; and recordings with a file that is gone from
staging while another copy exists, because a save would settle that file as ``staged_missing`` for good. ``mark``
repeats the checks of people and conversations for each step, and the save repeats its own for each recording.
A list or --leave-out file older than a day is refused: rebuild both and run again with the same journal.

New recordings go first: workerd asks for one when it is published, without the retry list that marks wait in. The most
that can be open is 299, below the 500 that workerd takes in one pass, and nothing is marked while more than
--others recordings of anybody else owe a save.

``mark --apply`` looks once a minute and ends by itself (``ended`` in the last line):

    done, limit       nothing left, or --limit recordings marked, and none open
    stop_file         the stop file exists
    list_old          the list is older than a day
    saving_off        GO_BATCH_SAVE_SESSION_AUDIO is off in the workerd deployment
    not_taken         workerd left a mark alone for 10 minutes: saving is off or it does not run
    ledger_cpu        the ledger's CPU was above 75% in every minute of the last 10. Above 75% now only pauses
    erasure_overdue   the expression of the alert omi-go-session-audio-purge-overdue is above its threshold
    after_delete      a stored file is newer than the deletion of its conversation
    conflicts         more than 1% of 1,000 files in a row ended as ``conflict``
    stalled           no recording finished in an hour although some are open
    blind             a check could not be read 10 times in a row. Nothing is marked meanwhile

Every end leaves the open marks as they are: workerd finishes them. ``undo`` takes back those it has not taken.

Run it on the operator's machine, from backend/. It needs gcloud and kubectl access to production, application default
credentials that read Firestore and the buckets, and this environment:

    GOOGLE_CLOUD_PROJECT=based-hardware FIRESTORE_DATABASE_ID=omi-uc1
    BUCKET_BATCH_PIPELINE=based-hardware-batch-pipeline-staging BUCKET_PRIVATE_CLOUD_SYNC=omi-private-cloud-sync

    python scripts/mark_go_session_audio.py list --leave-out P/leave-out.txt --copies-bucket B --output P/list.jsonl
    python scripts/mark_go_session_audio.py mark --leave-out P/leave-out.txt --input P/list.jsonl \\
        --journal P/journal.jsonl --stop-file P/STOP [--limit 10] [--apply]
"""

from __future__ import annotations

import argparse
import base64
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.batch_account_authority_schema import account_recording_policy_denies

SQL_FILE = Path(__file__).resolve().parents[2] / 'backend-go/internal/adapters/sessionstore/audio_marks.sql'
STEP = 200
OPEN = 100
STEP_FILES = 5_000
OTHERS = 500
CPU_LIMIT = 0.75
OVERDUE_PASSES = 10  # The alert's own threshold. It fires after 15 minutes above it; this does not wait.
FILES_IN_A_ROW = 1_000
CONFLICT_SHARE = 0.01
NOT_TAKEN_SECONDS = 600
STALLED_SECONDS = 3600
BLIND_ROUNDS = 10
MAX_AGE = 86_400
# A recording whose first staged file goes this soon may lose it between the mark and the save.
ERASE_MARGIN = 2 * 3600
STAGING_DAYS = 14  # The delete rule of the staging bucket.
FILES_PER_HOUR = 25_000
STAGED = 'batch-pipeline/batch_pipeline_prod/session-staging/owners/'
COPIES = 'session-staging/owners/'

KUBECTL = ('kubectl', '--context', 'gke_based-hardware_us-central1_prod-omi-gke', '-n', 'prod-omi-backend')
# The ledger has a private address, so a pod that already has a driver runs one statement at a time.
POD = 'deploy/prod-omi-backend-listen'
REMOTE = '''
import base64, json, sys, zlib
try:
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    dsn = conninfo_to_dict(base64.b64decode(sys.stdin.buffer.readline()).decode())
    request = json.loads(sys.stdin.buffer.read())
    options = '-c statement_timeout=25000 -c lock_timeout=500 -c timezone=UTC -c default_transaction_read_only='
    dsn.update(connect_timeout=5, application_name='session_audio_marks', options=options + request['read_only'])
    with psycopg.connect(**dsn, autocommit=True) as db:
        rows = psycopg.RawCursor(db).execute(request['sql'], request['args']).fetchall()
    sys.stdout.buffer.write(zlib.compress(json.dumps(rows).encode()))
except Exception as error:
    sys.exit(type(error).__name__)
'''

SAVING = 'GO_BATCH_SAVE_SESSION_AUDIO'
CPU = 'max(cloudsql_googleapis_com:database_cpu_utilization{database_id=~".*prod-jobs.*"})'
CPU_TEN_MINUTES = f'min_over_time({CPU}[10m:1m])'
PASSES = 'sum(increase(omi_go_session_audio_purge_passes_total[30m]))'
OVERDUE = 'sum(increase(omi_go_session_audio_purge_passes_total{result=~"overdue|error"}[30m])) or vector(0)'


class Unreadable(Exception):
    """A check has no answer, so nothing may be marked on it."""


def statements() -> dict[str, str]:
    parts = re.split(r'^-- name: (\w+)\n', SQL_FILE.read_text(), flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2]))


class Ledger:
    def __init__(self, call=subprocess.run):
        self.call, self.sql, self.dsn = call, statements(), b''

    def _out(self, command, stdin=None, timeout=60) -> bytes:
        try:
            done = self.call([*KUBECTL, *command], input=stdin, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Unreadable('kubectl timed out') from None
        if done.returncode:
            # Only the name of the exception: its message can name the database or a person.
            names = [line for line in done.stderr.decode().splitlines() if line.isidentifier()]
            raise Unreadable(names[-1] if names else 'kubectl failed')
        return done.stdout

    def run(self, name: str, *args, write: bool = False) -> list:
        if not self.dsn:
            secret = ('get', 'secret', 'prod-omi-workerd-runtime', '-o', 'jsonpath={.data.DATABASE_URL}')
            self.dsn = self._out(secret)
        request = {'sql': self.sql[name], 'args': [json.dumps(arg) for arg in args]}
        request['read_only'] = 'off' if write else 'on'
        stdin = self.dsn + b'\n' + json.dumps(request).encode()
        out = self._out(('exec', '-i', POD, '--', 'nice', 'python', '-B', '-c', REMOTE), stdin)
        return json.loads(zlib.decompress(out))

    def saving_on(self) -> bool:
        """The setting of the deployed workerd. Unset is on (cmd/workerd/README.md)."""
        spec = json.loads(self._out(('get', 'deployment', 'prod-omi-workerd', '-o', 'json')))
        containers = spec['spec']['template']['spec']['containers']
        values = [e.get('value') for c in containers for e in c.get('env') or [] if e['name'] == SAVING]
        return all(value in ('on', '', None) for value in values)


def prometheus(query: str) -> float:
    """One number from Managed Prometheus. An empty answer is no answer."""
    token = subprocess.run(['gcloud', 'auth', 'print-access-token', '--quiet'], capture_output=True, timeout=60)
    url = 'https://monitoring.googleapis.com/v1/projects/based-hardware/location/global/prometheus/api/v1/query?'
    headers = {'Authorization': 'Bearer ' + token.stdout.decode().strip()}
    request = urllib.request.Request(url + urllib.parse.urlencode({'query': query}), headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.load(response)['data']['result']
    if len(result) != 1:
        raise Unreadable('no metric')
    return float(result[0]['value'][1])


def trouble(saving_on, value) -> tuple[str | None, bool]:
    """Why the run must end, and whether it must pause."""
    if not saving_on():
        return 'saving_off', False
    if value(CPU_TEN_MINUTES) > CPU_LIMIT:
        return 'ledger_cpu', False
    if value(PASSES) <= 0:
        raise Unreadable('nobody looks for overdue erasures')
    if value(OVERDUE) > OVERDUE_PASSES:
        return 'erasure_overdue', False
    return None, value(CPU) > CPU_LIMIT


def owner_key(uid: str) -> str:
    return hashlib.sha256(uid.encode()).hexdigest()


def batches(items, size):
    items = list(items)
    return [items[i : i + size] for i in range(0, len(items), size)]


class Records:
    """What Firestore says about the people and conversations of the list. Reads of a few fields, no text."""

    def __init__(self, client, named: set[str]):
        self.client, self.named = client, named

    def _get(self, refs, fields) -> dict:
        found = {}
        for part in batches({ref.path: ref for ref in refs}.values(), 200):
            for snapshot in self.client.get_all(part, field_paths=fields, timeout=60):
                if snapshot.exists:
                    found[snapshot.reference.path] = snapshot
        return found

    def _conversation(self, uid, conversation):
        return self.client.collection('users').document(uid).collection('conversations').document(conversation)

    def _tombstone(self, uid, conversation):
        return self.client.collection('users').document(uid).collection('deleted_conversations').document(conversation)

    def people(self, uids) -> dict[str, str]:
        """uid -> why this person's recordings are left out."""
        records = (
            self.client.collection('users'),
            self.client.collection('account_deletions'),
            self.client.collection('legal_holds'),
        )
        refs = [record.document(uid) for uid in set(uids) for record in records]
        found = self._get(refs, ['private_cloud_sync_enabled', 'wipe_status', 'active'])
        out = {}
        for uid in set(uids):
            user, deletion, hold = (found.get(record.document(uid).path) for record in records)
            status = (deletion.to_dict() or {}).get('wipe_status') if deletion else None
            if uid in self.named or owner_key(uid) in self.named:
                out[uid] = 'named'
            elif hold and (hold.to_dict() or {}).get('active') is not False:
                out[uid] = 'legal_hold'
            elif account_deletion_marker_blocks_access(marker_exists=deletion is not None, raw_status=status):
                out[uid] = 'account_deletion'
            elif not user:
                out[uid] = 'no_account'
            elif account_recording_policy_denies(user.to_dict() or {}):
                out[uid] = 'cloud_storage_off'
        return out

    def left_out(self, rows) -> list[str | None]:
        """Why each recording is left out, or None. Adds the conversations it would be saved in to its row."""
        people = self.people({row['uid'] for row in rows})
        fields = ['deleted', 'sync_batch_session_id', 'sync_merged_into', 'status', 'merge_job_id']
        rest = [row for row in rows if row['uid'] not in people]
        # The same walk as ``go_session_audio._target``, a hop at a time for all recordings.
        why: dict[int, str | None] = {}
        for row in rest:
            row['conversations'] = [row['conversation']]
        going = rest
        for hop in range(17):
            refs = [self._conversation(row['uid'], row['conversations'][-1]) for row in going]
            gone = [self._tombstone(row['uid'], row['conversations'][-1]) for row in going]
            found, tombs = self._get(refs, fields), self._get(gone, ['deleted_at'])
            later = []
            for row, ref, tomb in zip(going, refs, gone):
                data = found[ref.path].to_dict() if ref.path in found else None
                target = (data or {}).get('sync_merged_into')
                if tomb.path in tombs or not data or (hop == 0 and data.get('sync_batch_session_id') != row['session']):
                    why[id(row)] = 'conversation_deleted'
                elif data.get('status') == 'merging' or data.get('merge_job_id'):
                    why[id(row)] = 'merging'
                elif not data.get('deleted'):
                    why[id(row)] = None
                elif not isinstance(target, str) or not target or '/' in target or target in row['conversations']:
                    why[id(row)] = 'conversation_deleted'
                else:
                    row['conversations'].append(target)
                    later.append(row)
            if not (going := later):
                break
        return [people.get(row['uid']) or why.get(id(row), 'unresolved') for row in rows]

    def after_delete(self, rows, bucket) -> int:
        """Stored files that are newer than the deletion of their conversation."""
        named = {(row['uid'], c) for row in rows for c in row.get('conversations') or [row['conversation']]}
        refs = {self._tombstone(u, c).path: (u, c) for u, c in named}
        tombs = self._get([self._tombstone(u, c) for u, c in named], ['deleted_at'])
        late = 0
        for path, tomb in tombs.items():
            uid, conversation = refs[path]
            blobs = bucket.list_blobs(prefix=f'chunks/{uid}/{conversation}/', timeout=60)
            late += sum(blob.time_created > tomb.create_time for blob in blobs)
        return late


def objects(bucket, prefix: str, uid: str) -> dict[str, tuple[int, datetime | None]]:
    """key -> generation and time of erasure (None while held) of one owner's audio objects."""
    base, found = f'{prefix}{owner_key(uid)}/', {}
    fields = 'items(name,generation,timeCreated,temporaryHold,eventBasedHold),nextPageToken'
    for blob in bucket.list_blobs(prefix=base, fields=fields, timeout=60):
        key, _, leaf = blob.name[len(base) :].partition('/')
        if leaf == 'audio':
            held = blob.temporary_hold or blob.event_based_hold
            found[key] = blob.generation, None if held else blob.time_created + timedelta(days=STAGING_DAYS)
    return found


def staged_state(pieces, staged, copies) -> tuple[str | None, int, float | None]:
    """Why a recording is left out, its files that can be saved, and when the first of them is erased."""
    files, erased, other_copy = 0, [], False
    for piece in pieces:
        key, _, generation = piece.partition('#')
        if key in staged and str(staged[key][0]) == generation:
            files += 1
            erased.append(staged[key][1])
        elif key in staged or key in copies():
            other_copy = True
    if not files:
        return ('copy_elsewhere' if other_copy else 'nothing_staged'), 0, None
    times = [at.timestamp() for at in erased if at]
    return ('copy_elsewhere' if other_copy else None), files, min(times) if times else None


def build(ledger, records, staging, copies, now) -> tuple[list[dict], Counter]:
    """The list, soonest erasure first, and the counts of what is in it and left out."""
    for bucket, prefix in ((staging, STAGED), (copies, COPIES)):
        if not list(bucket.list_blobs(prefix=prefix, max_results=1, timeout=60)):
            raise SystemExit('a bucket shows no audio: the wrong one would hide every other copy')

    def read(uids, counts):
        try:
            return ledger.run('list', uids)
        except Unreadable:  # Usually too many pieces for one statement.
            if len(uids) == 1:
                counts['owners_unread'] += 1
                return []
            return read(uids[::2], counts) + read(uids[1::2], counts)

    def group(uids):
        kept, counts, found = [], Counter(), []
        for uid, session, conversation, pieces in read(uids, counts):
            found.append(({'uid': uid, 'session': session, 'conversation': conversation}, pieces))
        staged = {uid: objects(staging, STAGED, uid) for uid in {row['uid'] for row, _ in found}}
        elsewhere: dict[str, dict] = {}

        def other(uid):
            if uid not in elsewhere:
                elsewhere[uid] = objects(copies, COPIES, uid)
            return elsewhere[uid]

        for (row, pieces), why in zip(found, records.left_out([row for row, _ in found]) if found else []):
            state, files, erase_at = staged_state(pieces, staged[row['uid']], lambda: other(row['uid']))
            why = why or state
            counts[f'left_out_{why}' if why else 'recordings'] += 1
            counts[f'files_left_out_{why}' if why else 'files'] += files
            if not why:
                counts['files_already_gone'] += len(pieces) - files
                row.pop('conversations', None)
                kept.append({**row, 'files': files, 'erase_at': erase_at, 'listed_at': now})
        return kept, counts

    owners = [uid for uid, in ledger.run('owners')]
    rows, totals = [], Counter()
    with ThreadPoolExecutor(4) as pool:
        for kept, counts in pool.map(group, batches(owners, 25)):
            rows += kept
            totals.update(counts)
    rows.sort(key=lambda row: (row['erase_at'] or float('inf'), row['uid'], row['session']))
    totals['people'] = len({row['uid'] for row in rows})
    return rows, totals


def identity(row) -> tuple[str, str]:
    return row['uid'], row['session']


def as_mark(row) -> dict:
    return {'uid': row['uid'], 'session': row['session'], 'at': row.get('at') or '1970-01-01T00:00:00Z'}


def poll(ledger, rows) -> dict[tuple[str, str], tuple[str, dict]]:
    found = {}
    for part in batches(map(as_mark, rows), 1000):
        found.update({(uid, session): (state, pieces) for uid, session, state, pieces in ledger.run('poll', part)})
    return found


class Run:
    """One ``mark --apply``. ``trouble``, ``late`` and ``others`` are its views of the world; tests replace them."""

    def __init__(self, ledger, records, journal, stop_file, *, trouble, late, limit=None, others=OTHERS, say=print):
        self.ledger, self.records, self.journal, self.stop_file = ledger, records, journal, stop_file
        self.trouble, self.late, self.limit, self.others, self.say = trouble, late, limit, others, say
        self.open: dict[tuple[str, str], dict] = {}
        self.totals: Counter = Counter()
        self.window: Counter = Counter()
        self.last_at = datetime.fromtimestamp(0, timezone.utc)
        self.progress = time.time()

    def finish(self) -> str | None:
        """Take what workerd finished out of the open marks, and say why the run must end."""
        states = poll(self.ledger, self.open.values()) if self.open else {}
        closed = [key for key, (state, _) in states.items() if state in ('settled', 'gone', 'unmarked')]
        if closed and self.late([self.open[key] for key in closed]):
            return 'after_delete'
        for key in closed:
            state, pieces = states[key]
            del self.open[key]
            self.totals[state] += 1
            if state == 'settled':
                self.totals.update({f'files_{name}': n for name, n in pieces.items()})
                self.window.update(pieces)
            # Tumbling windows, and no waiting for the end of one that is already over its share.
            files = self.window.total()
            if self.window['conflict'] > CONFLICT_SHARE * max(files, FILES_IN_A_ROW):
                return 'conflicts'
            if files >= FILES_IN_A_ROW:
                self.window.clear()
        if closed:
            self.progress = time.time()
        oldest = min((self.open[key]['at'] for key, (state, _) in states.items() if state == 'waiting'), default=None)
        if oldest and time.time() - datetime.fromisoformat(oldest).timestamp() > NOT_TAKEN_SECONDS:
            return 'not_taken'
        if self.open and time.time() - self.progress > STALLED_SECONDS:
            return 'stalled'
        return None

    def step(self, ahead: deque) -> None:
        """Mark the next recordings of the list."""
        rows, files = [], 0
        room = STEP if self.limit is None else min(STEP, self.limit - self.totals['marked'])
        while ahead and len(rows) < room and (not rows or files + ahead[0]['files'] <= STEP_FILES):
            row = ahead.popleft()
            if row['erase_at'] and row['erase_at'] < time.time() + ERASE_MARGIN:
                self.totals['left_out_expiring'] += 1
                continue
            rows.append(row)
            files += row['files']
        try:
            reasons = self.records.left_out(rows) if rows else []
        except Exception:
            ahead.extendleft(reversed(rows))
            raise
        good = []
        for row, why in zip(rows, reasons):
            if why:
                self.totals[f'left_out_{why}'] += 1
            else:
                self.last_at = max(self.last_at + timedelta(microseconds=1), datetime.now(timezone.utc))
                good.append({**row, 'at': self.last_at.isoformat()})
        if not good:
            return
        # Journal first: a mark that nobody wrote down could not be undone.
        self.journal.write(''.join(json.dumps(row) + '\n' for row in good))
        self.journal.flush()
        os.fsync(self.journal.fileno())
        self.open.update({identity(row): row for row in good})
        self.progress = time.time()
        # Counted before the answer, which may get lost: --limit is never exceeded.
        self.totals['marked'] += len(good)
        marked = {(uid, session) for uid, session in self.ledger.run('mark', list(map(as_mark, good)), write=True)}
        for row in good:
            if identity(row) not in marked:
                del self.open[identity(row)]
                self.totals['marked'] -= 1
                self.totals['not_markable'] += 1

    def round(self, ahead: deque) -> str | None:
        if self.stop_file.exists():
            return 'stop_file'
        end, pause = self.trouble()
        if end := end or self.finish():
            return end
        limited = self.limit is not None and self.totals['marked'] >= self.limit
        if (not ahead or limited) and not self.open:
            return 'limit' if limited else 'done'
        state = 'waiting'
        if pause:
            state = 'paused_ledger_cpu'
        elif ahead and not limited and len(self.open) < OPEN:
            if min(row['listed_at'] for row in ahead) < time.time() - MAX_AGE:
                return 'list_old'
            owed = self.ledger.run('others')[0][0] - len(self.open)
            self.totals['others_open'] = owed
            if owed > self.others:
                state = 'new_recordings_first'
            else:
                self.step(ahead)
                state = 'marked'
        self.report(state, ahead)
        return None

    def report(self, state, ahead) -> None:
        at = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        counts = {**dict(sorted(self.totals.items())), 'open': len(self.open), 'left_in_list': len(ahead)}
        self.say(json.dumps({'at': at, 'state': state, **counts}), flush=True)

    def go(self, ahead: deque, sleep=time.sleep) -> str:
        blind = 0
        while True:
            start = time.monotonic()
            try:
                end = self.round(ahead)
                blind = 0
            except Exception as error:  # Any check without an answer: mark nothing, look again.
                blind += 1
                end = 'blind' if blind >= BLIND_ROUNDS else None
                self.report(f'unreadable_{type(error).__name__}', ahead)
            if end:
                self.report('ended', ahead)
                return end
            sleep(max(60 - (time.monotonic() - start), 0))


def rows_of(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def journaled(path: Path) -> list[dict]:
    """The last mark of every recording. One that was undone and marked again has two lines."""
    return list({identity(row): row for row in rows_of(path)}.values())


def private(path: Path, mode: str):
    """A new or continued file that only its owner can read."""
    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if mode == 'x' else os.O_APPEND)
    return os.fdopen(os.open(path, flags, 0o600), 'w' if mode == 'x' else 'a')


def named_people(path: Path) -> set[str]:
    names = {line.strip() for line in path.read_text().splitlines() if line.strip()}
    if not names or time.time() - path.stat().st_mtime > MAX_AGE:
        raise SystemExit('--leave-out is empty or older than a day: rebuild it')
    return names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    listing, marking, undoing, checking = (commands.add_parser(name) for name in ('list', 'mark', 'undo', 'check'))
    for command in (listing, marking):
        command.add_argument('--leave-out', type=Path, required=True, help='a uid or its SHA-256 a line')
    listing.add_argument('--copies-bucket', required=True, help='the bucket with other copies of staged audio')
    listing.add_argument('--output', type=Path, required=True)
    marking.add_argument('--input', type=Path, required=True)
    marking.add_argument('--stop-file', type=Path, required=True)
    marking.add_argument('--limit', type=int, help='mark at most this many recordings')
    marking.add_argument('--others', type=int, default=OTHERS, help='mark only while at most this many others owe')
    for command in (marking, undoing, checking):
        command.add_argument('--journal', type=Path, required=True)
    for command in (marking, undoing):
        command.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    ledger = Ledger()

    if args.command == 'undo':
        marks = journaled(args.journal)
        if args.apply:
            undone = [ledger.run('undo', list(map(as_mark, part)), write=True) for part in batches(marks, 1000)]
            print(json.dumps({'mode': 'undo', 'undone': sum(map(len, undone))}))
        else:
            print(json.dumps({'mode': 'dry_run', **Counter(state for state, _ in poll(ledger, marks).values())}))
        return 0

    from google.cloud import storage

    from database._client import get_firestore_client

    buckets = storage.Client()
    bucket = buckets.bucket(os.environ['BUCKET_PRIVATE_CLOUD_SYNC'])
    if args.command == 'check':
        records, marks = Records(get_firestore_client(), set()), journaled(args.journal)
        counts: Counter = Counter()
        for state, pieces in poll(ledger, marks).values():
            counts[state] += 1
            counts.update({f'files_{name}': n for name, n in pieces.items()})
        late = records.after_delete(marks, bucket)
        print(json.dumps({'mode': 'check', **dict(sorted(counts.items())), 'files_after_delete': late}))
        return int(late > 0)

    records = Records(get_firestore_client(), named_people(args.leave_out))
    if args.command == 'list':
        staging, copies = buckets.bucket(os.environ['BUCKET_BATCH_PIPELINE']), buckets.bucket(args.copies_bucket)
        rows, counts = build(ledger, records, staging, copies, time.time())
        with private(args.output, 'x') as out:
            out.writelines(json.dumps(row) + '\n' for row in rows)
        print(json.dumps({'mode': 'list', **dict(sorted(counts.items()))}))
        return int(counts['owners_unread'] > 0)

    rows = rows_of(args.input)
    if not rows or min(row['listed_at'] for row in rows) < time.time() - MAX_AGE:
        raise SystemExit('the list is empty or older than a day: rebuild it')
    states = poll(ledger, rows)
    ahead = deque(row for row in rows if states[identity(row)][0] == 'unmarked')

    def checks():
        return trouble(ledger.saving_on, prometheus)

    if not args.apply:
        end, pause = checks()
        files = sum(row['files'] for row in ahead)
        plan = {'to_mark': len(ahead), 'files': files, 'hours': round(files / FILES_PER_HOUR, 1)}
        plan.update({'others_open': ledger.run('others')[0][0], 'would_end': end, 'would_pause': pause})
        soon = sum(bool(row['erase_at']) and row['erase_at'] < time.time() + ERASE_MARGIN for row in ahead)
        print(json.dumps({'mode': 'dry_run', 'listed': len(rows), **plan, 'expiring': soon}))
        return 0
    with private(args.journal, 'a') as journal:
        try:
            fcntl.flock(journal, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit('another run uses this journal') from None
        run = Run(
            ledger,
            records,
            journal,
            args.stop_file,
            trouble=checks,
            late=lambda closed: records.after_delete(closed, bucket),
            limit=args.limit,
            others=args.others,
        )
        # An earlier run's marks that workerd still holds count as open here.
        marks = journaled(args.journal)
        still = {key for key, (state, _) in poll(ledger, marks).items() if state in ('waiting', 'taken')}
        run.open = {identity(row): row for row in marks if identity(row) in still}
        end = run.go(ahead)
    print(json.dumps({'mode': 'apply', 'ended': end}))
    return 0 if end in ('done', 'limit', 'stop_file') else 1


if __name__ == '__main__':
    raise SystemExit(main())
