#!/usr/bin/env python3
"""Mark older Go Batch recordings as owing a save of their playable audio, so that workerd saves them like new ones.

A mark is ``sessions.audio_retry_at`` with its place in ``audio_mark_at``, so workerd must have migration 024. workerd
asks Python for every recording whose mark is due, and empties it when the save has settled every piece. A mark that
was taken but not saved comes back to its place after 15 minutes (``returned``). The save, its checks and its erasure
debt are the serving ones. Marks rise in the order of the list, and only a published recording that owes nothing and
still has an unsettled piece gets one, so a rerun is safe. The statements are in
``backend-go/internal/adapters/sessionstore/audio_marks.sql``.

    list   writes the private list, soonest erasure first. Read-only. Goes on where it ended if run again.
    mark   dry run unless --apply: marks up to 200 recordings, waits until fewer than 100 are open, repeats.
    undo   dry run unless --apply: empties the marks in the journal whose save is not running.
    check  read-only: what became of every recording in the journal, and files written after a delete.

PRIVATE FILES: the list, the journal and the --leave-out file name people. They stay on the operator's machine with
mode 0600; delete them after the run. Output has counts only.

The list leaves out: people in --leave-out, under legal hold, without an account, with a deletion asked for or started
or with cloud storage off; conversations that are deleted, merging or unresolved, or hidden because they are from before
pairing (``before_pairing``); recordings with a file that is due for erasure or erased, whatever the person's setting is
now; and recordings with a file that is gone from staging while another copy exists, because a save would settle that
file as ``staged_missing`` for good. ``mark`` repeats the checks of people and conversations and reads --leave-out again
for each step, and the save repeats its own checks for each recording. ``undo --leave-out`` applies legal holds and that
file to marks already set. ``names_unmatched`` counts the names there that fit nobody with a recording. Replace that
file in one move, never in place. A list or --leave-out file older than a day is refused: rebuild both and run again
with the same journal.

``mark`` needs ``--leave-out-recordings FILE SHA256`` or ``--no-recordings-left-out``. The file names single recordings,
one {"uid", "session"} a line, and is read once, at the start. ``recordings_left_out`` were taken off the list,
``recordings_left_out_too_late`` are in the journal already, so an earlier run marked them, and
``recordings_left_out_unknown`` are in neither. The journal keeps every mark ever written, also those that were undone,
so ``too_late`` never goes back to 0. ``in_journal`` counts its recordings: 0 after the first run means that the name of
the file is wrong, and a run would start an empty one. ``mark`` also needs the checksum that --leave-out has at the start. A
file with another checksum is refused before the ledger is asked anything.

``list`` reads every piece in the ledger. So it, ``check`` and the start of ``mark`` ask one question at a time, rest as
long as each answer took, ask nothing while the ledger's CPU is at 65% or above, and end at 75%, after an hour of
waiting, or after 20 lost connections. Every five minutes they say what they do. The ledger itself answers only one
question of this script at a time, whoever asks: a second command gets ``LockNotAvailable`` and tries again. Only
``undo`` never waits for another. Run nothing else beside ``mark --apply``: it ends when it gets no answer 10 times.

What ``list`` has read is kept in ``<output>.part``, which is private too. Run it again with the same --output to go on.
It reads parts older than 12 hours again, and refuses parts made with another --leave-out file, other buckets, another
database or another version of itself. The list is written only when every owner was read. ``owners_unread`` says that
some could not be, because even their own question took too long. Run it again when the ledger is quieter. Owners in
--leave-out are not asked about at all (``owners_left_out``), so naming one who is always too slow lets the list end.
The last line of the list is the number of its recordings, and ``mark`` refuses a list without it.

New recordings go first: workerd asks for one when it is published, without the retry list that marks wait in. But
their saves and summaries share a queue with these. So marking is limited to --files-per-minute, at most 299 recordings
are open, and nothing is marked while more than --others recordings of anybody else owe a save, while that queue holds
more tasks than it runs at once, or while summaries take over 30 minutes.

A mark that is open for half an hour counts as ``stuck``. workerd goes on asking for it, but it no longer holds up the
run. When the staging bucket deletes a file is read from its rule for each step.

``mark --first`` is for the time before the playback saver starts: it marks while GO_BATCH_SAVE_SESSION_AUDIO is ``off``
or ``pull`` and refuses ``on``. Its marks lie in January 2026, before every other, in the order in which staging deletes
the recordings, whichever list or run they come from. The saver gives a quarter of each claim, and what the last day
leaves over, to the marks that are earliest. Nobody has to take a mark, so there is no limit on open ones: 500 recordings
a minute, each step with the same checks, and it only pauses or ends for the ledger's CPU (``saving_on`` is its other
reason to end). It needs ``--saver-starts TIME``, when saving is expected to begin: a recording with a file that staging
deletes before two hours after that is not marked (``expiring``, ``left_out_expiring``). If the start moves to a later
time, take the marks back and mark again.

The marks may wait for days. So right before the saver starts, and again after every change of the --leave-out file, run
``undo --leave-out FILE``: it takes back what must be left out by now. It says how many ``names`` the file has. Compare
that with the last time. It also takes back recordings with a file that is due for erasure or erased since the mark,
because storage was off, even if it is on again.

``mark --apply`` needs --limit. The dry run counts what a run with the same --limit would mark at most.

``mark --apply`` looks once a minute and ends by itself (``ended`` in the last line):

    done, limit       nothing left, or --limit recordings marked, and none open. Some may be stuck
    stop_file         the stop file exists
    list_old          the list is older than a day
    saving_off        GO_BATCH_SAVE_SESSION_AUDIO is not ``on`` in the workerd deployment
    saving_on         with --first: it is not ``off`` or ``pull``
    not_taken         workerd left a mark alone for 10 minutes: saving is off or it does not run
    ledger_cpu        the ledger's CPU was above 75% in every minute of the last 10. From 65% now it pauses
    summaries_slow    1 in 10 new recordings of the last 30 minutes waited over an hour for its summary
    erasure_overdue   the expression of the alert omi-go-session-audio-purge-overdue is above its threshold
    after_delete      a stored file is newer than the deletion of its conversation
    conflicts         more than 1% of 1,000 files in a row ended as ``conflict``
    files_missing     a save found fewer files in staging than the list did
    stuck             more than 500 marks are stuck
    stalled           no recording finished in an hour although some are open
    leave_out         the --leave-out file is empty, older than a day or lacks a name it had when it was last read
    unmarked          with --first: some recordings of this run have no mark at its end, see below
    blind             a check could not be read 10 times in a row. Nothing is marked meanwhile

``unmarked`` above 0 are recordings of this run that have no mark although it was sent: the connection was lost before
the ledger wrote it, or somebody ran ``undo``. The run does not try them again. Make another list and run it with the
same journal. ``mark --first`` looks for them once, when nothing is left to mark. Its same command marks them too.

Every end leaves the open marks as they are: workerd finishes them. ``undo`` takes back those whose save is not running,
the newest first, and says how many also when it is cut short. ``taken`` are marks whose save may be running: they end
as saved or come back within 15 minutes. It does not see a step that is still being marked. So wait for the ``ended``
line first and repeat ``undo --apply`` until it says ``"undone": 0, "taken": 0``. A recording that was published again
after its mark owes that save by itself (``renewed`` in ``check``), and ``undo`` leaves it.

Run it on the operator's machine, from backend/. It needs gcloud and kubectl access to production, application default
credentials that read Firestore and the buckets, and this environment:

    GOOGLE_CLOUD_PROJECT=based-hardware FIRESTORE_DATABASE_ID=omi-uc1
    BUCKET_BATCH_PIPELINE=based-hardware-batch-pipeline-staging BUCKET_PRIVATE_CLOUD_SYNC=omi-private-cloud-sync

    python scripts/mark_go_session_audio.py list --leave-out P/leave-out.txt --copies-bucket B --output P/list.jsonl
    python scripts/mark_go_session_audio.py mark --leave-out P/leave-out.txt --leave-out-sha256 SHA256 \\
        --leave-out-recordings P/recordings.jsonl SHA256 --input P/list.jsonl --journal P/journal.jsonl \\
        --stop-file P/STOP --limit 10 [--first --saver-starts 2026-12-30T06:00Z] [--apply]
    python scripts/mark_go_session_audio.py undo --journal P/journal.jsonl [--apply] \\
        [--leave-out P/leave-out.txt --leave-out-sha256 SHA256]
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
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.batch_account_authority_schema import account_recording_policy_denies
from models.pre_pairing_quarantine import is_pre_pairing_quarantined

SQL_FILE = Path(__file__).resolve().parents[2] / 'backend-go/internal/adapters/sessionstore/audio_marks.sql'
STEP = 200
OPEN = 100
FILES_PER_MINUTE = 500
OTHERS = 500
FIRST_STEP = 500  # Recordings a minute of ``mark --first``.
# Before every mark of workerd and of a run without --first. A mark of 2026-01 is one of ``mark --first``.
FRONT = datetime(2026, 1, 1, tzinfo=timezone.utc)
CPU_LIMIT = 0.75
STATEMENT_SECONDS = 30  # The server ends a statement after 25, and a connection may take 5.
CPU_PAUSE = 0.65  # From here on nothing is marked and ``list`` asks nothing. From CPU_LIMIT on ``list`` ends.
MOST_WAIT = 3600  # Seconds in a row in which the ledger is too busy for one question.
MOST_LOST = 20  # Lost connections of one command.
SAY_EVERY = 300
QUEUE_SLOTS = 300  # What the enrichment queue runs at once (deploy/ops/prod.yaml).
SUMMARY_PAUSE, SUMMARY_END = 1800, 3600
OVERDUE_PASSES = 10  # The alert's own threshold. It fires after 15 minutes above it; this does not wait.
FILES_IN_A_ROW = 1_000
CONFLICT_SHARE = 0.01
NOT_TAKEN_SECONDS = 600
STUCK_SECONDS = 1800  # workerd asks again after 15 minutes, so this is after two tries.
MOST_STUCK = 500
OPEN_STATES = 'waiting', 'taken', 'returned', 'renewed'  # Of ``poll``: the save is still owed.
STALLED_SECONDS = 3600
BLIND_ROUNDS = 10
MAX_AGE = 86_400
PART_AGE = MAX_AGE / 2  # The finished list must still be recent enough to mark from.
# A recording whose first staged file goes this soon may lose it between the mark and the save.
ERASE_MARGIN = 2 * 3600
ENVIRONMENT = 'GOOGLE_CLOUD_PROJECT', 'FIRESTORE_DATABASE_ID', 'BUCKET_BATCH_PIPELINE', 'BUCKET_PRIVATE_CLOUD_SYNC'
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
    options = '-c statement_timeout=25000 -c lock_timeout=500 -c timezone=UTC -c max_parallel_workers_per_gather=0'
    # The second ends a connection whose caller is gone before the question, and with it the lock below.
    options += ' -c idle_in_transaction_session_timeout=25000 -c default_transaction_read_only='
    dsn.update(connect_timeout=5, application_name='session_audio_marks', options=options + request['read_only'])
    with psycopg.connect(**dsn, autocommit=True) as db, db.transaction():
        # The server frees it when the question ends, also when the one who asked is long gone.
        if request['alone']:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('session_audio_marks', 0))")
        rows = psycopg.RawCursor(db).execute(request['sql'], request['args']).fetchall()
    sys.stdout.buffer.write(zlib.compress(json.dumps(rows).encode()))
except Exception as error:
    sys.exit(type(error).__name__)
'''

SAVING = 'GO_BATCH_SAVE_SESSION_AUDIO'
# A sample a minute, usually 1 to 2.5 minutes old when it can be read. An older one is no answer.
CPU_SAMPLE = 'cloudsql_googleapis_com:database_cpu_utilization{database_id=~".*prod-jobs.*"}'
CPU = f'max({CPU_SAMPLE} and timestamp({CPU_SAMPLE}) > time() - 180)'
CPU_TEN_MINUTES = f'min_over_time({CPU}[10m:1m])'
QUEUE = 'max(cloudtasks_googleapis_com:queue_depth{queue_id="enrichment"})'
SUMMARY = 'histogram_quantile(0.9, sum by (le) (rate(omi_accept_to_summary_seconds_bucket[30m])))'
PASSES = 'sum(increase(omi_go_session_audio_purge_passes_total[30m]))'
OVERDUE = 'sum(increase(omi_go_session_audio_purge_passes_total{result=~"overdue|error"}[30m])) or vector(0)'


TOO_LONG = 'QueryCanceled'  # The server itself ended the statement.
REFUSED = 'LockNotAvailable', TOO_LONG  # The server says that nothing was written.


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
        request['alone'] = name not in ('undo', 'erasing')  # The way back waits for nobody.
        stdin = self.dsn + b'\n' + json.dumps(request).encode()
        out = self._out(('exec', '-i', POD, '--', 'nice', 'python', '-B', '-c', REMOTE), stdin)
        return json.loads(zlib.decompress(out))

    def saving(self) -> str:
        """The setting of the deployed workerd. Unset is on (cmd/workerd/README.md)."""
        spec = json.loads(self._out(('get', 'deployment', 'prod-omi-workerd', '-o', 'json')))
        containers = spec['spec']['template']['spec']['containers']
        values = {e.get('value') or 'on' for c in containers for e in c.get('env') or [] if e['name'] == SAVING}
        return values.pop() if len(values) == 1 else 'mixed' if values else 'on'

    def saving_on(self) -> bool:
        return self.saving() == 'on'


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


class Ended(Exception):
    """The list ends here and can be continued."""


class Gently:
    """One question to the ledger at a time, however many threads ask, and none while it is busy."""

    def __init__(self, ledger, value=prometheus, sleep=None, say=print):
        self.ledger, self.value, self.say = ledger, value, say
        self.lock, self.ended, self.over = threading.Lock(), None, threading.Event()
        self.sleep = sleep or self.over.wait  # So the end also ends every rest.
        self.counts, self.said = Counter(), time.monotonic()

    def end(self, why: str) -> None:
        """From here on nobody asks. The first reason stays."""
        if self.ended is None:
            self.ended = why
            self.over.set()  # First, because nobody may be reading what it says.
            self._say(f'ending_{why}')

    def _say(self, state: str, **more) -> None:
        at = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.said = time.monotonic()
        self.say(json.dumps({'at': at, 'state': state, **more, **dict(sorted(self.counts.items()))}), flush=True)

    def _wait(self) -> None:
        blind, since = 0, time.monotonic()
        while self.ended is None:
            try:
                cpu = self.value(CPU)
            except Exception:
                cpu = math.nan
            if time.monotonic() - self.said >= SAY_EVERY:
                state = 'reading' if cpu < CPU_PAUSE else 'waiting_for_the_ledger'
                self._say(state, ledger_cpu=round(cpu, 3) if math.isfinite(cpu) else None)
            if cpu < CPU_PAUSE and self.ended is None:
                return
            blind = 0 if math.isfinite(cpu) else blind + 1  # No answer is no permission.
            if cpu >= CPU_LIMIT:
                self.end('ledger_cpu')
            elif blind == BLIND_ROUNDS:
                self.end('blind')
            elif time.monotonic() - since >= MOST_WAIT:
                self.end('ledger_busy')
            else:
                self.sleep(30)
        raise Ended(self.ended)

    def run(self, name: str, *args) -> list:
        with self.lock:
            for attempt in range(3):
                self._wait()
                start = time.monotonic()
                try:
                    rows = self.ledger.run(name, *args)
                except Unreadable as error:
                    if str(error) == TOO_LONG:
                        self.sleep(time.monotonic() - start)
                        raise
                    self.counts['connections_lost'] += 1
                    if attempt == 2 or self.counts['connections_lost'] >= MOST_LOST:
                        self.end('ledger_unreadable')
                        raise Ended(self.ended) from None
                    # The connection is gone, but the server may still work on the question.
                    self.sleep(max(STATEMENT_SECONDS, time.monotonic() - start))
                except BaseException:
                    self.end('interrupted')
                    raise
                else:
                    self.counts['answers'] += 1
                    self.counts['owners_read'] += len(args[0]) if name == 'list' else 0
                    self.sleep(time.monotonic() - start)
                    return rows
            raise AssertionError('the third attempt returns or raises')


def number_of(value, query) -> float:
    if not math.isfinite(number := value(query)):
        raise Unreadable('not a number')  # It would pass every comparison.
    return number


def trouble(saving_on, value) -> tuple[str | None, str | None]:
    """Why the run must end, or why it must pause."""

    def read(query) -> float:
        return number_of(value, query)

    if not saving_on():
        return 'saving_off', None
    if read(CPU_TEN_MINUTES) > CPU_LIMIT:
        return 'ledger_cpu', None
    if read(PASSES) <= 0:
        raise Unreadable('nobody looks for overdue erasures')
    if read(OVERDUE) > OVERDUE_PASSES:
        return 'erasure_overdue', None
    if (summary := read(SUMMARY)) > SUMMARY_END:
        return 'summaries_slow', None
    if summary > SUMMARY_PAUSE:
        return None, 'summaries_slow'
    if read(QUEUE) > QUEUE_SLOTS:
        return None, 'queue_full'
    return None, 'ledger_cpu' if read(CPU) >= CPU_PAUSE else None


def trouble_first(saving, value) -> tuple[str | None, str | None]:
    """The same for ``mark --first``. It saves nothing itself, so only the setting and the ledger matter."""
    if saving() not in ('off', 'pull'):
        return 'saving_on', None  # workerd would ask for everything at once, before all new recordings.
    if number_of(value, CPU_TEN_MINUTES) > CPU_LIMIT:
        return 'ledger_cpu', None
    return None, 'ledger_cpu' if number_of(value, CPU) >= CPU_PAUSE else None


def owner_key(uid: str) -> str:
    return hashlib.sha256(uid.encode()).hexdigest()


def hashed(names) -> set[str]:
    """The same people whether the file has their ids or the SHA-256 of them."""
    return {name if re.fullmatch('[0-9a-f]{64}', name) else owner_key(name) for name in names}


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
            self.client.collection('deletion_requests'),  # Asked for, set by Support, and not started yet.
        )
        refs = [record.document(uid) for uid in set(uids) for record in records]
        found = self._get(refs, ['private_cloud_sync_enabled', 'wipe_status', 'active'])
        out = {}
        for uid in set(uids):
            user, deletion, hold, request = (found.get(record.document(uid).path) for record in records)
            status = (deletion.to_dict() or {}).get('wipe_status') if deletion else None
            if uid in self.named or owner_key(uid) in self.named:
                out[uid] = 'named'
            elif hold and (hold.to_dict() or {}).get('active') is not False:
                out[uid] = 'legal_hold'
            elif account_deletion_marker_blocks_access(marker_exists=deletion is not None, raw_status=status):
                out[uid] = 'account_deletion'
            elif request and (request.to_dict() or {}).get('active') is not False:
                out[uid] = 'deletion_request'
            elif not user:
                out[uid] = 'no_account'
            elif account_recording_policy_denies(user.to_dict() or {}):
                out[uid] = 'cloud_storage_off'
        return out

    def left_out(self, rows) -> list[str | None]:
        """Why each recording is left out, or None. Adds the conversations it would be saved in to its row."""
        people = self.people({row['uid'] for row in rows})
        fields = ['deleted', 'sync_batch_session_id', 'sync_merged_into', 'status', 'merge_job_id']
        fields += ['pre_pairing_quarantined', 'home_hidden_reason']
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
                    why[id(row)] = 'before_pairing' if is_pre_pairing_quarantined(data) else None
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


def delete_after(bucket) -> float:
    """The age in seconds at which the bucket's own rule deletes staged audio. The rule changes, so read it each time."""
    bucket.reload(timeout=60)
    ages = []
    for rule in bucket.lifecycle_rules:
        condition = rule['condition']
        applies = any(STAGED.startswith(prefix) for prefix in condition.get('matchesPrefix') or [''])
        if rule['action']['type'] == 'Delete' and 'age' in condition and applies:
            ages.append(condition['age'])
    if not ages:
        raise Unreadable('the staging bucket has no delete rule for staged audio')
    return min(ages) * 86400.0


def objects(bucket, prefix: str, uid: str) -> dict[str, tuple[int, datetime | None]]:
    """key -> generation and time of arrival (None while held, when no rule deletes it) of one owner's audio objects."""
    base, found = f'{prefix}{owner_key(uid)}/', {}
    fields = 'items(name,generation,timeCreated,temporaryHold,eventBasedHold),nextPageToken'
    for blob in bucket.list_blobs(prefix=base, fields=fields, timeout=60):
        key, _, leaf = blob.name[len(base) :].partition('/')
        if leaf == 'audio':
            held = blob.temporary_hold or blob.event_based_hold
            found[key] = blob.generation, None if held else blob.time_created
    return found


def staged_state(pieces, staged, copies) -> tuple[str | None, int, float | None]:
    """Why a recording is left out, its files that can be saved, and when the first of them arrived."""
    files, arrived, other_copy = 0, [], False
    for piece in pieces:
        if piece is None:
            other_copy = True  # An object of a name this script does not know.
            continue
        key, _, generation = piece.partition('#')
        if key in staged and str(staged[key][0]) == generation:
            files += 1
            arrived.append(staged[key][1])
        elif key in staged or key in copies():
            other_copy = True
    if not files:
        return ('copy_elsewhere' if other_copy else 'nothing_staged'), 0, None
    times = [at.timestamp() for at in arrived if at]
    return ('copy_elsewhere' if other_copy else None), files, min(times) if times else None


def rules(staging: str, copies: str, named: set[str]) -> dict:
    """What decides who is listed. Parts of one list must agree in it."""
    code = hashlib.sha256(Path(__file__).read_bytes() + SQL_FILE.read_bytes()).hexdigest()
    names = hashlib.sha256('\n'.join(sorted(named)).encode()).hexdigest()
    database = [os.environ.get(name) for name in ENVIRONMENT[:2]]
    return {'staging': staging, 'copies': copies, 'database': database, 'leave_out': names, 'code': code}


def parts_read(path: Path, now: float, made_with: dict) -> list[dict]:
    """What an earlier ``list`` read in the last 12 hours. A line that was cut off is read again."""
    parts = []
    for line in path.read_text().splitlines():
        try:
            part = json.loads(line)
        except ValueError:
            continue
        if not now - PART_AGE < part['at'] <= now:
            continue
        if (rules_then := part.get('rules', {})) != made_with:
            changed = [name for name in made_with if rules_then.get(name) != made_with[name]]
            raise SystemExit(f'the .part file was made with another {", ".join(changed)}: delete it to start anew')
        parts.append(part)
    return parts


def build(ledger, records, staging, copies, now, parts=(), keep=lambda part: None) -> tuple[list[dict], Counter]:
    """The list, soonest erasure first, and the counts of what is in it and left out. ``keep`` gets each part read."""
    for bucket, prefix in ((staging, STAGED), (copies, COPIES)):
        if not list(bucket.list_blobs(prefix=prefix, max_results=1, timeout=60)):
            raise SystemExit('a bucket shows no audio: the wrong one would hide every other copy')

    def read(uids, counts):
        try:
            return ledger.run('list', uids)
        except Unreadable as error:
            if str(error) != TOO_LONG:
                raise
            if len(uids) == 1:
                counts['owners_unread'] += 1
                return []
            return read(uids[::2], counts) + read(uids[1::2], counts)

    def group(uids):
        kept, counts, found = [], Counter(), []
        for uid, session, conversation, erasing, pieces in read(uids, counts):
            if erasing:
                counts['left_out_erasure'] += 1
            else:
                found.append(({'uid': uid, 'session': session, 'conversation': conversation}, pieces))
        staged = {uid: objects(staging, STAGED, uid) for uid in {row['uid'] for row, _ in found}}
        elsewhere: dict[str, dict] = {}

        def other(uid):
            if uid not in elsewhere:
                elsewhere[uid] = objects(copies, COPIES, uid)
            return elsewhere[uid]

        for (row, pieces), why in zip(found, records.left_out([row for row, _ in found]) if found else []):
            state, files, staged_at = staged_state(pieces, staged[row['uid']], lambda: other(row['uid']))
            why = why or state
            counts[f'left_out_{why}' if why else 'recordings'] += 1
            counts[f'files_left_out_{why}' if why else 'files'] += files
            if not why:
                missing = len(pieces) - files
                counts['files_already_gone'] += missing
                row.pop('conversations', None)
                kept.append({**row, 'files': files, 'missing': missing, 'staged_at': staged_at, 'listed_at': now})
        return kept, counts

    owners = [uid for uid, in ledger.run('owners')]
    rows, totals = [], Counter(names=len(records.named), names_unmatched=unmatched(records.named, owners))
    for part in parts:
        rows += part['rows']
        totals.update(part['counts'])
    done = {uid for part in parts for uid in part['owners']}
    named = {uid for uid in owners if records.named & {uid, owner_key(uid)}}
    totals['owners_left_out'] = len(named)  # Not even asked about.
    writing = threading.Lock()

    def read_part(uids):
        kept, counts = group(uids)
        if not counts['owners_unread']:  # Otherwise the next run asks for these owners again.
            with writing:
                keep({'at': now, 'owners': uids, 'rows': kept, 'counts': counts})
        return kept, counts

    with ThreadPoolExecutor(4) as pool:
        try:
            for kept, counts in pool.map(read_part, batches([uid for uid in owners if uid not in done | named], 25)):
                rows += kept
                totals.update(counts)
        except BaseException:  # Also Ctrl-C: leaving the pool waits for its threads, and they must not ask on.
            ledger.end('interrupted')
            raise
    rows.sort(key=lambda row: (row['staged_at'] or float('inf'), row['uid'], row['session']))
    totals['people'] = len({row['uid'] for row in rows})
    return rows, totals


def unmatched(names: set[str], owners) -> int:
    """How many names fit none of these owners. All of them is a wrong file."""
    return len(names - {name for uid in owners for name in (uid, owner_key(uid))})


def identity(row) -> tuple[str, str]:
    return row['uid'], row['session']


def as_mark(row) -> dict:
    return {'uid': row['uid'], 'session': row['session'], 'at': row.get('at') or '1970-01-01T00:00:00Z'}


def poll(ledger, rows) -> dict[tuple[str, str], tuple[str, dict]]:
    found = {}
    for part in batches(map(as_mark, rows), 1000):
        found.update({(uid, session): (state, pieces) for uid, session, state, pieces in ledger.run('poll', part)})
    return found


def expires(row, erased_after: float, saved_from: float) -> bool:
    """Whether staging may delete a file of this recording before a save that can begin at ``saved_from``."""
    return bool(row['staged_at']) and row['staged_at'] + erased_after < saved_from + ERASE_MARGIN


def place(row) -> datetime:
    """The mark of ``mark --first``: before all others, and among themselves in the order in which staging deletes them,
    whichever list or run they come from. A recording that no rule deletes comes last."""
    return FRONT + timedelta(milliseconds=row['staged_at'] or 4e9)


class Run:
    """One ``mark --apply``. The keyword arguments up to ``delete_after`` are its views of the world."""

    most = STEP

    def __init__(
        self,
        ledger,
        records,
        journal,
        stop_file,
        *,
        trouble,
        late,
        names,
        delete_after,
        owners=(),
        limit=None,
        others=OTHERS,
        files_per_minute=FILES_PER_MINUTE,
        starts=0.0,
        say=print,
    ):
        self.ledger, self.records, self.journal, self.stop_file = ledger, records, journal, stop_file
        self.trouble, self.late, self.names, self.delete_after = trouble, late, names, delete_after
        self.owners, self.limit, self.others, self.say = owners, limit, others, say
        self.files_per_minute, self.starts = files_per_minute, starts
        self.open: dict[tuple[str, str], dict] = {}
        self.stuck: dict[tuple[str, str], dict] = {}
        self.totals: Counter = Counter()
        self.window: Counter = Counter()
        self.last_at = datetime.fromtimestamp(0, timezone.utc)
        self.progress = self.next_step = self.oldest_listing = 0.0

    def resume(self, marks, states) -> None:
        """An earlier run's marks that workerd still holds. One that waits starts anew: workerd may have been off."""
        rows = {identity(row): row for row in marks}
        for key, (state, _) in states.items():
            since = time.time() if state == 'waiting' else datetime.fromisoformat(rows[key]['at']).timestamp()
            if state in OPEN_STATES:
                self.open[key] = {**rows[key], 'since': since}

    def finish(self) -> str | None:
        """Take what workerd finished out of the open marks, and say why the run must end."""
        watched = {**self.stuck, **self.open}
        states = poll(self.ledger, watched.values()) if watched else {}
        closed = [key for key, (state, _) in states.items() if state in ('settled', 'gone', 'unmarked')]
        if closed and self.late([watched[key] for key in closed]):
            return 'after_delete'
        end = None
        for key in closed:
            state, pieces = states[key]
            self.open.pop(key, None)
            self.stuck.pop(key, None)
            self.totals[state] += 1
            if state == 'settled':
                self.totals.update({f'files_{name}': n for name, n in pieces.items()})
                self.window.update(pieces)
                if pieces.get('staged_missing', 0) > watched[key]['missing']:
                    end = 'files_missing'
            # Tumbling windows, and no waiting for the end of one that is already over its share.
            files = self.window.total()
            if self.window['conflict'] > CONFLICT_SHARE * max(files, FILES_IN_A_ROW):
                end = 'conflicts'
            if files >= FILES_IN_A_ROW:
                self.window.clear()
        if end:
            return end
        now = time.time()
        if closed:
            self.progress = now
        for key, row in list(self.open.items()):
            waited = now - row['since']
            if states[key][0] == 'waiting' and waited > NOT_TAKEN_SECONDS:
                return 'not_taken'
            if states[key][0] != 'waiting' and waited > STUCK_SECONDS:
                self.stuck[key] = self.open.pop(key)
        if len(self.stuck) > MOST_STUCK:
            return 'stuck'
        if self.open and now - self.progress > STALLED_SECONDS:
            return 'stalled'
        return None

    def mark_at(self, row, now: datetime) -> datetime:
        self.last_at = max(self.last_at + timedelta(microseconds=1), now)
        return self.last_at

    def step(self, ahead: deque, now: datetime) -> None:
        """Mark the next recordings of the list. ``now`` is the database's time."""
        rows, files, erased_after = [], 0, self.delete_after()
        room = self.most if self.limit is None else min(self.most, self.limit - self.totals['marked'])
        while ahead and len(rows) < room and (not rows or files + ahead[0]['files'] <= self.files_per_minute):
            row = ahead.popleft()
            if expires(row, erased_after, max(time.time(), self.starts)):
                self.totals['left_out_expiring'] += 1
                continue
            rows.append(row)
            files += row['files']
        good, left_out = [], Counter()
        try:
            for row, why in zip(rows, self.records.left_out(rows) if rows else []):
                if why:
                    left_out[f'left_out_{why}'] += 1
                else:
                    good.append({**row, 'at': self.mark_at(row, now).isoformat()})
            # Journal first: a mark that nobody wrote down could not be undone. Its line starts anew after a cut one.
            self.journal.write(''.join('\n' + json.dumps(row) for row in good))
            self.journal.flush()
            os.fsync(self.journal.fileno())
        except Exception:
            ahead.extendleft(reversed(rows))
            raise
        self.totals.update(left_out)
        if not good:
            return
        if not self.open:
            self.progress = time.time()
        # On a schedule, with a minute to catch up: the rounds are a minute apart too, and would miss every other one.
        spent = 60 * sum(row['files'] for row in good) / self.files_per_minute
        self.next_step = max(self.next_step, time.time() - 60) + spent
        self.open.update({identity(row): {**row, 'since': time.time()} for row in good})
        # Counted before the answer, which may get lost: --limit is never exceeded.
        self.totals['marked'] += len(good)
        try:
            answer = self.ledger.run('mark', list(map(as_mark, good)), write=True)
        except Unreadable as error:
            if str(error) in REFUSED:
                for row in good:
                    del self.open[identity(row)]
                self.totals['marked'] -= len(good)
                self.next_step -= spent
                ahead.extendleft(reversed(good))
            raise
        marked = {(uid, session) for uid, session in answer}
        for row in good:
            if identity(row) not in marked:
                del self.open[identity(row)]
                self.totals['marked'] -= 1
                self.totals['not_markable'] += 1

    def read_names(self) -> bool:
        try:
            names = self.names()
        except Unreadable:
            return False
        if hashed(self.records.named) - hashed(names):
            return False  # Cut or built by another rule. Taking somebody off the file needs a new start.
        self.records.named = names
        self.totals['names'] = len(self.records.named)
        self.totals['names_unmatched'] = unmatched(self.records.named, self.owners)
        return True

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
            state = f'paused_{pause}'
        elif ahead and not limited and len(self.open) < OPEN and time.time() >= self.next_step:
            if self.oldest_listing < time.time() - MAX_AGE:
                return 'list_old'
            if not self.read_names():
                return 'leave_out'
            [[owed, now]] = self.ledger.run('others')
            self.totals['others_open'] = owed - len(self.open) - len(self.stuck)
            if self.totals['others_open'] > self.others:
                state = 'new_recordings_first'
            else:
                self.step(ahead, datetime.fromisoformat(now))
                state = 'marked'
        self.report(state, ahead)
        return None

    def report(self, state, ahead) -> None:
        at = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        counts = {**dict(sorted(self.totals.items())), 'open': len(self.open), 'stuck': len(self.stuck)}
        self.say(json.dumps({'at': at, 'state': state, **counts, 'left_in_list': len(ahead)}), flush=True)

    def go(self, ahead: deque, sleep=time.sleep) -> str:
        blind = 0
        self.progress = time.time()
        self.oldest_listing = min((row['listed_at'] for row in ahead), default=0.0)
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


class First(Run):
    """One ``mark --first --apply``. Nothing is saved meanwhile, or only by the saver, which takes what it can. So this
    waits for nobody: every step has the same checks of people and conversations, and then the next one follows."""

    most = FIRST_STEP

    def __init__(self, *args, **options):
        super().__init__(*args, **{**options, 'files_per_minute': math.inf})

    def mark_at(self, row, now: datetime) -> datetime:
        return place(row)

    def round(self, ahead: deque) -> str | None:
        if self.stop_file.exists():
            return 'stop_file'
        end, pause = self.trouble()
        limited = self.limit is not None and self.totals['marked'] >= self.limit
        if end:
            return end
        if not pause and (limited or not ahead):
            states = poll(self.ledger, self.open.values())
            self.totals['unmarked'] = sum(state == 'unmarked' for state, _ in states.values())
            return 'unmarked' if self.totals['unmarked'] else 'limit' if limited else 'done'
        if not pause:
            if self.oldest_listing < time.time() - MAX_AGE:
                return 'list_old'
            if not self.read_names():
                return 'leave_out'
            self.step(ahead, FRONT)
        self.report(f'paused_{pause}' if pause else 'marked', ahead)
        return None


def journaled(path: Path) -> list[dict]:
    """The last mark of every recording, in the order of marking. One that was undone and marked again has two lines."""
    found = {}
    for line in path.read_text().splitlines():
        try:
            row = json.loads(line)
        except ValueError:  # Empty, or cut off by a full disk: the marks of an incomplete write are never sent.
            continue
        found.pop(identity(row), None)
        found[identity(row)] = row
    return list(found.values())


def write_list(path: Path, rows: list[dict]) -> None:
    """All of it or nothing. The last line says how many there are."""
    new = path.with_name(path.name + '.new')
    new.unlink(missing_ok=True)
    with private(new, 'x') as out:
        out.writelines(json.dumps(row) + '\n' for row in [*rows, {'recordings': len(rows)}])
        out.flush()
        os.fsync(out.fileno())
    os.replace(new, path)


def read_list(path: Path) -> list[dict]:
    try:
        *rows, last = map(json.loads, path.read_text().splitlines())
    except ValueError:  # Empty, or a line that is cut off.
        rows, last = [], None
    if last != {'recordings': len(rows)}:
        raise SystemExit('the list does not end with the number of its recordings: it is cut or from an older script')
    listed = [row['listed_at'] for row in rows]
    if not rows or min(listed) < time.time() - MAX_AGE or max(listed) > time.time():
        raise SystemExit('the list is empty, older than a day or from the future: rebuild it')
    return rows


def private(path: Path, mode: str):
    """A new or continued file that only its owner can read."""
    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if mode == 'x' else os.O_APPEND)
    descriptor = os.open(path, flags, 0o600)
    os.fchmod(descriptor, 0o600)
    return os.fdopen(descriptor, 'w' if mode == 'x' else 'a')


def with_checksum(option: str, path: Path, checksum: str) -> bytes:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise SystemExit(f'{option} is not the file with that checksum')
    return raw


def named_people(path: Path, checksum: str | None = None) -> set[str]:
    raw = with_checksum('--leave-out', path, checksum) if checksum is not None else path.read_bytes()
    names = {line.strip() for line in raw.decode().splitlines() if line.strip()}
    if not names or time.time() - path.stat().st_mtime > MAX_AGE:
        raise Unreadable('--leave-out is empty or older than a day: rebuild it')
    return names


def named_recordings(path: str, checksum: str) -> set[tuple[str, str]]:
    raw = with_checksum('--leave-out-recordings', Path(path), checksum)
    if not (named := {identity(json.loads(line)) for line in raw.splitlines() if line.strip()}):
        raise SystemExit('--leave-out-recordings is empty: use --no-recordings-left-out')
    return named


def moment(text: str) -> float:
    if (at := datetime.fromisoformat(text)).tzinfo is None:
        raise ValueError('a time without a time zone')
    return at.timestamp()


def at_least_one(text: str) -> int:
    if (number := int(text)) < 1:
        raise ValueError('less than 1')
    return number


def open_buckets():
    from google.cloud import storage

    return storage.Client()


def open_records(names: set[str]) -> Records:
    from database._client import get_firestore_client

    return Records(get_firestore_client(), names)


class World:
    """What the commands use outside their own files. Tests bring their own."""

    ledger, gently, run, buckets, records = Ledger, Gently, Run, open_buckets, open_records
    first, trouble, trouble_first, delete_after = First, trouble, trouble_first, delete_after


def main(arguments: list[str] | None = None, world=World) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    listing, marking, undoing, checking = (commands.add_parser(name) for name in ('list', 'mark', 'undo', 'check'))
    for command in (listing, marking):
        command.add_argument('--leave-out', type=Path, required=True, help='a uid or its SHA-256 a line')
    listing.add_argument('--copies-bucket', required=True, help='the bucket with other copies of staged audio')
    listing.add_argument('--output', type=Path, required=True)
    marking.add_argument('--input', type=Path, required=True)
    single = marking.add_mutually_exclusive_group(required=True)
    single.add_argument('--leave-out-recordings', nargs=2, metavar=('FILE', 'SHA256'), help='never mark these')
    single.add_argument('--no-recordings-left-out', action='store_true')
    marking.add_argument('--stop-file', type=Path, required=True)
    marking.add_argument('--first', action='store_true', help='while saving is off or pull: before all that is owed')
    marking.add_argument('--saver-starts', type=moment, metavar='TIME', help='with --first: when saving begins')
    undoing.add_argument('--leave-out', type=Path, help='take back only what must be left out by now')
    for command in (marking, undoing):
        command.add_argument(
            '--leave-out-sha256', required=command is marking, help='the checksum of --leave-out at the start'
        )
    marking.add_argument('--limit', type=at_least_one, help='mark at most this many recordings')
    marking.add_argument('--others', type=int, default=OTHERS, help='mark only while at most this many others owe')
    marking.add_argument('--files-per-minute', type=int, default=FILES_PER_MINUTE)
    for command in (marking, undoing, checking):
        command.add_argument('--journal', type=Path, required=True)
    for command in (marking, undoing):
        command.add_argument('--apply', action='store_true')
    args = parser.parse_args(arguments)
    if args.command == 'mark':
        if args.apply and not args.limit:
            parser.error('--apply needs --limit')
        if args.first != bool(args.saver_starts):
            parser.error('--first and --saver-starts need each other')
    ledger = world.ledger()

    unset = [name for name in ENVIRONMENT if not os.environ.get(name)]
    if unset and (args.command != 'undo' or args.leave_out):
        parser.error('not set: ' + ', '.join(unset))

    if args.command == 'undo':
        if bool(args.leave_out) != bool(args.leave_out_sha256):
            parser.error('--leave-out needs --leave-out-sha256')
        marks, read = journaled(args.journal), {}
        if args.leave_out:
            named = named_people(args.leave_out, args.leave_out_sha256)
            read = {'names': len(named)}
            why = world.records(named).left_out(marks)
            erasing = {
                (uid, session)
                for part in batches(map(as_mark, marks), 1000)
                for uid, session in ledger.run('erasing', part)
            }
            read['erasing'] = len(erasing)
            marks = [row for row, reason in zip(marks, why) if reason or identity(row) in erasing]
        if args.apply:
            found: Counter = Counter()
            try:
                for part in batches(marks[::-1], 1000):  # The newest first: they are the ones still open.
                    found.update(free for *_, free in ledger.run('undo', list(map(as_mark, part)), write=True))
            finally:
                print(json.dumps({'mode': 'undo', 'undone': found[True], 'taken': found[False], **read}), flush=True)
        else:
            print(
                json.dumps({'mode': 'dry_run', **read, **Counter(state for state, _ in poll(ledger, marks).values())})
            )
        return 0

    buckets, gently = world.buckets(), world.gently(ledger)
    bucket = buckets.bucket(os.environ['BUCKET_PRIVATE_CLOUD_SYNC'])
    if args.command == 'check':
        records, marks = world.records(set()), journaled(args.journal)
        counts: Counter = Counter()
        for state, pieces in poll(gently, marks).values():
            counts[state] += 1
            counts.update({f'files_{name}': n for name, n in pieces.items()})
        late = records.after_delete(marks, bucket)
        print(json.dumps({'mode': 'check', **dict(sorted(counts.items())), 'files_after_delete': late}))
        return int(late > 0)

    named = named_people(args.leave_out, args.leave_out_sha256 if args.command == 'mark' else None)
    records = world.records(named)
    if args.command == 'list':
        staging, copies = buckets.bucket(os.environ['BUCKET_BATCH_PIPELINE']), buckets.bucket(args.copies_bucket)
        now, partial = time.time(), args.output.with_name(args.output.name + '.part')
        made_with = rules(staging.name, copies.name, records.named)
        with private(partial, 'a') as kept:
            try:
                fcntl.flock(kept, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise SystemExit('another run writes this list') from None
            if args.output.exists():
                parser.error('--output exists')
            parts = parts_read(partial, now, made_with)

            def keep(part):
                # A line cut off by a crash must not swallow this one.
                kept.write('\n' + json.dumps({**part, 'rules': made_with}) + '\n')
                kept.flush()

            try:
                rows, counts = build(gently, records, staging, copies, now, parts, keep)
            except Ended as end:
                read = sum(len(part['owners']) for part in parts_read(partial, now, made_with))
                print(json.dumps({'mode': 'list', 'ended': str(end), 'owners_read': read}))
                return 1
            if counts['owners_unread']:  # ``mark`` could not tell a list with a gap from a whole one.
                gap = {'ended': 'owners_unread', 'owners_unread': counts['owners_unread']}
                print(json.dumps({'mode': 'list', **gap}))
                return 1
            write_list(args.output, rows)
            partial.unlink()
        print(json.dumps({'mode': 'list', **dict(sorted(counts.items()))}))
        return 0

    rows = read_list(args.input)
    single = named_recordings(*args.leave_out_recordings) if args.leave_out_recordings else set()
    listed = set(map(identity, rows))

    def from_journal():
        marked = set(map(identity, journaled(args.journal))) if args.journal.exists() else set()
        return {
            'in_journal': len(marked),
            'recordings_left_out': len(single & listed - marked),
            'recordings_left_out_too_late': len(single & marked),
            'recordings_left_out_unknown': len(single - listed - marked),
        }

    rows = [row for row in rows if identity(row) not in single]
    states = poll(gently, rows)
    # Files that an earlier save already found missing are expected too.
    ahead = deque(
        {**row, 'missing': row['missing'] + pieces.get('staged_missing', 0)}
        for row in rows
        for state, pieces in [states[identity(row)]]
        if state == 'unmarked'
    )
    staging = buckets.bucket(os.environ['BUCKET_BATCH_PIPELINE'])
    owners = [uid for uid, in gently.run('owners')]

    def checks():
        if args.first:
            return world.trouble_first(ledger.saving, prometheus)
        return world.trouble(ledger.saving_on, prometheus)

    if not args.apply:
        end, pause = checks()
        erased_after, saved_from = world.delete_after(staging), max(time.time(), args.saver_starts or 0)
        expiring = [row for row in ahead if expires(row, erased_after, saved_from)]
        gone = set(map(identity, expiring))
        marking_now = [row for row in ahead if identity(row) not in gone][: args.limit]
        files = sum(row['files'] for row in marking_now)
        minutes = len(marking_now) / FIRST_STEP if args.first else files / args.files_per_minute
        plan = {'to_mark': len(marking_now), 'files': files, 'hours_at_least': round(minutes / 60, 1)}
        plan.update({'expiring': len(expiring), 'files_expiring': sum(row['files'] for row in expiring)})
        plan.update({'others_open': gently.run('others')[0][0], 'would_end': end, 'would_pause': pause})
        plan.update({'names': len(records.named), 'names_unmatched': unmatched(records.named, owners)})
        print(json.dumps({'mode': 'dry_run', 'listed': len(listed), **plan, **from_journal()}))
        return 0
    with private(args.journal, 'a') as journal:
        try:
            fcntl.flock(journal, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit('another run uses this journal') from None
        start = {'mode': 'start', 'listed': len(listed), 'to_mark': min(len(ahead), args.limit), **from_journal()}
        print(json.dumps(start), flush=True)
        run = (world.first if args.first else world.run)(
            ledger,
            records,
            journal,
            args.stop_file,
            trouble=checks,
            late=lambda closed: records.after_delete(closed, bucket),
            names=lambda: named_people(args.leave_out),
            delete_after=lambda: world.delete_after(staging),
            owners=owners,
            limit=args.limit,
            others=args.others,
            files_per_minute=args.files_per_minute,
            starts=args.saver_starts or 0.0,
        )
        if not args.first:
            marks = journaled(args.journal)
            run.resume(marks, poll(gently, marks))
        end = run.go(ahead)
    print(json.dumps({'mode': 'apply', 'ended': end}))
    return 0 if end in ('done', 'limit', 'stop_file') and not run.stuck else 1


def quietly(command) -> int | str:
    """The exit code, or an error without its text: a path or a query in it can name a person."""
    try:
        return command()
    except (Unreadable, Ended) as error:
        return str(error)
    except Exception as error:
        return f'failed: {type(error).__name__}'


if __name__ == '__main__':
    raise SystemExit(quietly(main))
