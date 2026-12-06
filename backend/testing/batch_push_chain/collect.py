"""Reads what one world left in the database: one record per admitted unit, and the text in each account.

Times are the product's own stamps on the rows: ``enqueued_at`` (admitted), ``ready_at`` (result ready),
``committed_at`` (ordered commit), the receipt's ``persisted_at`` (text written into the conversation) and
``delivered_at`` (upload closed). ``phone`` is what the status route's read (``durable_status`` with
``poll=True``) answers for the unit's upload, the state a phone polls for.
"""

from collections import Counter
from contextlib import contextmanager
import os
import statistics
import threading
import time

from google.api_core.exceptions import Aborted
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import _client, conversations
from database.batch_pipeline_staging import artifact_id
from database.batch_pipeline_store import FirestoreStore
from testing.batch_push_chain.common import NAMESPACE, STAGE, cohort
from utils.batch_pipeline.intake import durable_status

FLAGS = ('head_wait_bypass', 'gone_head_skip', 'late_capture', 'fresh_first')
# One world at a time: the status read goes through the process-wide Firestore client.
_reading = threading.Lock()


@contextmanager
def stage():
    """The reading process names the worlds' stage, as every process of a world does."""
    previous = os.environ.get('OMI_ENV_STAGE')
    os.environ['OMI_ENV_STAGE'] = STAGE
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop('OMI_ENV_STAGE', None)
        else:
            os.environ['OMI_ENV_STAGE'] = previous


def client_for(project: str) -> firestore.Client:
    return firestore.Client(project=project, credentials=AnonymousCredentials())


def _written_at(row: dict) -> float | None:
    receipt = row.get('projection') or {}
    stamps = [receipt.get('persisted_at')]
    stamps += [part.get('persisted_at') for part in (row.get('projection_parts') or {}).values()]
    stamps = [stamp for stamp in stamps if isinstance(stamp, (int, float))]
    return min(stamps) if stamps else None


def progress(client: firestore.Client) -> dict:
    """Cheap poll while a world runs: how many new units exist, are committed, written and closed."""
    jobs = {doc.id: doc.to_dict() for doc in client.collection(f'{NAMESPACE}_jobs').stream() if doc.id.startswith('u-')}
    results = {
        doc.id: doc.to_dict() for doc in client.collection(f'{NAMESPACE}_results').stream() if doc.id.startswith('u-')
    }
    return {
        'units': len(jobs),
        'committed': len(results),
        'written': sum(1 for row in results.values() if _written_at(row) is not None),
        'closed': sum(1 for job in jobs.values() if isinstance(job.get('delivered_at'), (int, float))),
    }


def stock_written(client: firestore.Client) -> int:
    """Seeded stuck uploads whose finished first unit the writing instances have written."""
    return sum(
        1
        for doc in client.collection(f'{NAMESPACE}_results').stream()
        if doc.id.startswith('s-') and _written_at(doc.to_dict()) is not None
    )


def unit_rows(client: firestore.Client, sids: list[str]) -> dict[str, dict]:
    """The stamps of the named units only: batched reads by id, whatever else the world holds.

    For a world with thousands of old rows, where ``progress`` (two whole collections) would load the
    emulator on every poll."""
    jobs, results = client.collection(f'{NAMESPACE}_jobs'), client.collection(f'{NAMESPACE}_results')
    found: dict[str, dict] = {sid: {} for sid in sids}
    for start in range(0, len(sids), 200):
        chunk = sids[start : start + 200]
        for doc in client.get_all([jobs.document(sid) for sid in chunk]):
            if doc.exists:
                job = doc.to_dict()
                found[doc.id].update(admitted_at=job.get('enqueued_at'), closed_at=job.get('delivered_at'))
        for doc in client.get_all([results.document(sid) for sid in chunk]):
            if doc.exists:
                row = doc.to_dict()
                found[doc.id].update(
                    committed_at=row.get('committed_at'),
                    written_at=_written_at(row),
                    projection_state=row.get('projection_state'),
                    disposition=(row.get('projection') or {}).get('disposition'),
                    previous=row.get('previous_segment_id'),
                )
    return found


def stock(client: firestore.Client) -> Counter:
    """The finished units of the seeded stuck uploads by where they stand: ``unwritten`` or the row's state."""
    counts: Counter[str] = Counter()
    for doc in client.collection(f'{NAMESPACE}_results').stream():
        if doc.id.startswith('s-'):
            row = doc.to_dict()
            counts['unwritten' if _written_at(row) is None else str(row.get('projection_state'))] += 1
    return counts


def backdate_stock(client: firestore.Client, *, span: float, newest_age: float) -> int:
    """Spread the commit stamps of the seeded stuck uploads' rows over the last ``span`` seconds.

    The seed commits its whole stock in the minutes before a run, so every old row would carry a commit
    stamp of the same quarter hour. In production the unfinished rows are spread over days, and that is
    what the follow-up scan's cursor (ordered by commit stamp, each process starting at its own point
    of the range) and its read of recent commits both go by. Only ``committed_at`` is rewritten, in the
    order the rows were committed in; the newest ends ``newest_age`` seconds ago. Returns rows changed."""
    results = client.collection(f'{NAMESPACE}_results')
    rows = sorted(
        (float(doc.to_dict().get('committed_at') or 0.0), doc.id) for doc in results.stream() if doc.id.startswith('s-')
    )
    oldest = time.time() - span
    step = (span - newest_age) / max(1, len(rows))
    # The emulator locks a whole collection for a transaction that queried it, and keeps the lock of a
    # transaction whose process was stopped until that transaction expires: retry for minutes, not once.
    deadline = time.monotonic() + 600.0
    for start in range(0, len(rows), 50):
        while True:
            batch = client.batch()
            for index in range(start, min(start + 50, len(rows))):
                batch.update(results.document(rows[index][1]), {'committed_at': oldest + index * step})
            try:
                batch.commit()
                break
            except Aborted:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1.0)
    return len(rows)


def own_artifacts(client: firestore.Client, units: list[dict]) -> None:
    """The ownership records a staged upload and a GPU publication leave for a unit's audio and result.

    The scripted GPU stores nothing, so nothing writes them here; the copy of a duplicate unit's text
    from its source row checks them (the privacy check of ``project_alias``), for both units."""
    artifacts = client.collection(f'{NAMESPACE}_artifacts')
    for unit in units:
        sid = unit['sid']
        for kind, uri in (('audio', f'gs://synthetic/{sid}#1'), ('results', f'gs://synthetic/results/{sid}#1')):
            artifacts.document(artifact_id(sid, uri)).set(
                {'owner_id': unit['owner'], 'privacy_generation': 0, 'segment_id': sid, 'kind': kind, 'uri': uri}
            )


def collect(project: str, plan: dict, *, phone: bool = True) -> dict:
    """Every planned unit as a record, plus per-account text counts. ``plan`` is what the worker admitted from."""
    with _reading, stage():
        return _collect(project, plan, phone)


def _collect(project: str, plan: dict, phone: bool) -> dict:
    client = client_for(project)
    store = FirestoreStore(NAMESPACE, firestore_client=client)
    previous = _client._firestore_client
    _client._firestore_client = client
    try:
        jobs = {doc.id: doc.to_dict() for doc in client.collection(f'{NAMESPACE}_jobs').stream()}
        results = {doc.id: doc.to_dict() for doc in client.collection(f'{NAMESPACE}_results').stream()}
        planned = {unit['sid']: unit for unit in plan['units']}
        kinds = {owner['id']: owner['kind'] for owner in plan['owners']}
        units = []
        for sid, unit in planned.items():
            job, row = jobs.get(sid), results.get(sid) or {}
            record = {
                'sid': sid,
                'owner': unit['owner'],
                'kind': kinds[unit['owner']],
                'cohort': cohort(unit['owner']),
                'group': unit.get('group'),
                'role': unit.get('role', 'plain'),
                # Admitted only once the unit it names is parked (``plans._behind``): the one follower the
                # held class promises a gone head for, whatever the timing mode schedules after it.
                'gated': bool(unit.get('behind')),
                'capture': unit['capture'],
                'admitted': bool(job),
            }
            if job:
                binding = job.get('projection_binding') or {}
                record.update(
                    state=job.get('state'),
                    merge_pending=job.get('merge_pending'),
                    admitted_at=job.get('enqueued_at'),
                    ready_at=job.get('ready_at'),
                    committed_at=row.get('committed_at'),
                    written_at=_written_at(row),
                    closed_at=job.get('delivered_at'),
                    projection_state=row.get('projection_state'),
                    log_sequence=row.get('log_sequence'),
                    flags=sorted(flag for flag in FLAGS if row.get(flag) is True),
                )
                if phone:
                    answer = durable_status(store, unit['owner'], binding.get('job_id'), poll=True)
                    record['phone'] = None if answer is None else answer.get('status')
            units.append(record)
        text = {}
        for owner in kinds:
            scopes: Counter[str] = Counter()
            segments, revisions = 0, {}
            rows = client.collection('users').document(owner).collection('conversations').stream()
            for snapshot in rows:
                data = snapshot.to_dict() or {}
                if data.get('deleted'):
                    continue
                decoded = conversations.decode_transcript_segments_verified(
                    owner, data.get('transcript_segments'), bool(data.get('transcript_segments_compressed'))
                )
                segments += len(decoded)
                revisions[snapshot.id] = data.get('sync_content_revision')
                for segment in decoded:
                    scope = str(segment.get('speaker_id_scope') or '')
                    scopes[scope.rsplit(':', 1)[-1]] += 1
            text[owner] = {'segments': segments, 'by_unit': dict(scopes), 'revisions': revisions}
        old = [sid for sid in jobs if sid.startswith(('h-', 'n-'))]
        return {
            'units': units,
            'text': text,
            'old_units': len(old),
            'old_units_still_holding_place': sum(1 for sid in old if jobs[sid].get('merge_pending')),
            'old_units_with_a_result': sum(1 for sid in old if sid in results),
            'jobs': len(jobs),
            'results': len(results),
        }
    finally:
        _client._firestore_client = previous
        client.close()


def late_positions(units: list[dict]) -> dict[str, list[int]]:
    """Per account: positions (in capture order) of units committed after a later-captured unit."""
    by_owner: dict[str, list[dict]] = {}
    for unit in units:
        if unit.get('log_sequence') is not None:
            by_owner.setdefault(unit['owner'], []).append(unit)
    late = {}
    for owner, rows in by_owner.items():
        in_capture = [row['sid'] for row in sorted(rows, key=lambda row: (row['capture'], row['sid']))]
        seen, passed = -1, []
        for row in sorted(rows, key=lambda row: row['log_sequence']):
            position = in_capture.index(row['sid'])
            if position < seen:
                passed.append(position)
            seen = max(seen, position)
        late[owner] = sorted(passed)
    return late


def spans(units: list[dict], start: str, end: str) -> list[float]:
    return [
        unit[end] - unit[start]
        for unit in units
        if isinstance(unit.get(start), (int, float)) and isinstance(unit.get(end), (int, float))
    ]


def summary(values: list[float]) -> dict | None:
    if not values:
        return None
    ordered = sorted(values)
    pick = lambda share: round(ordered[min(len(ordered) - 1, int(share * len(ordered)))], 2)
    return {
        'n': len(ordered),
        'median': round(statistics.median(ordered), 2),
        'p90': pick(0.9),
        'max': round(ordered[-1], 2),
    }


def reads(snapshot: dict | None) -> dict[str, float]:
    """Billed Firestore reads of one process by origin, from a metrics snapshot."""
    by_origin: dict[str, float] = {}
    for name, labels, value in (snapshot or {}).get('samples', []):
        if name == 'omi_firestore_billed_reads_by_origin_total':
            origin = labels.get('origin', '')
            by_origin[origin] = by_origin.get(origin, 0.0) + value
    return by_origin


def counter(snapshot: dict | None, name: str, **labels) -> float:
    total = 0.0
    for sample, sample_labels, value in (snapshot or {}).get('samples', []):
        if sample == name and all(sample_labels.get(key) == wanted for key, wanted in labels.items()):
            total += value
    return total
