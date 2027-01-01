"""Private selection inputs. A plan has no database or storage writes."""

import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from google.cloud import firestore

from config.conversations_v3 import released_audio_purge_paused
from config.rollout_cohorts import valid_uid
from database import recording_purge_control as control, recording_purge_queries as queries
from database.conversation_sources import names_a_document
from database.recording_purge_proof import Refused, digest, precheck, require
from utils.conversations.v3 import purge_manifest


def exclusions(filename):
    """JSON array of exact Firestore paths or gs:// URLs. Reject even a single bad line."""
    try:
        items = json.loads(Path(filename).read_text())
        require(isinstance(items, list) and items, 'exclusions')
        result = set()
        for value in items:
            require(
                isinstance(value, str) and value.strip() == value and not any(ord(c) < 32 for c in value), 'exclusions'
            )
            parts = value.split('/')
            if value.startswith('gs://'):
                require(
                    len(parts) >= 6
                    and all(p and p not in ('.', '..') for p in parts[2:])
                    and parts[3] in purge_manifest.DIRECT + purge_manifest.UPLOADS
                    and not any(c in value for c in '*?#'),
                    'exclusions',
                )
            else:
                require(
                    len(parts) == 4
                    and parts[0] == 'users'
                    and valid_uid(parts[1])
                    and parts[2] == 'conversations'
                    and names_a_document(parts[3]),
                    'exclusions',
                )
            result.add(value)
        return result
    except (OSError, TypeError, ValueError, Refused):
        raise Refused('exclusions') from None


def candidates(client, cutoff, budget, denied, counts, tx=None, matched=None):
    cursor = None
    due = []
    oldest = None
    while budget > 0:
        size = min(1000, budget)
        page = queries.pending(client, cursor, size, tx)
        budget -= max(1, len(page))
        for doc in page:
            path = doc.reference.path
            require(cursor is None or path.split('/') > cursor.reference.path.split('/'), 'cursor')
            cursor = doc
            counts['scanned'] += 1
            fields = doc.to_dict()
            since = fields.get('finished_at') or fields.get('created_at')
            if isinstance(since, datetime):
                oldest = min(oldest or since, since)
            parts = path.split('/')
            if len(parts) != 4 or parts[0] != 'users' or parts[2] != 'conversations':
                counts['excluded_owner'] += 1
                continue
            if (fields.get('v3_audio_purge_retry_after') or cutoff) > cutoff or (since and since > cutoff):
                counts['deferred'] += 1
                continue
            counts['due'] += 1
            if path in denied:
                if matched is not None:
                    matched.add(path)
                counts['excluded_private'] += 1
                continue
            due.append((digest(['recording-release-v1', path]), parts[1], parts[3]))
        if len(page) < size:
            return sorted(due), oldest
    raise Refused('scan_budget')


def plan(client, *, filename, **options):
    counts = Counter(scanned=0, due=0, deferred=0, excluded_private=0, approved=0)
    matched = set()
    denied = exclusions(filename)
    try:
        return _plan(client, denied, counts, matched, **options)
    except Refused as error:
        totals(counts, denied, matched)
        error.counts = dict(counts)
        raise


def totals(counts, denied, matched):
    counts['private_total'] = len(denied)
    counts['private_matched'] = len(matched)
    counts['private_unmatched'] = len(denied - matched)
    counts['excluded'] = sum(v for k, v in counts.items() if k.startswith('excluded_'))
    counts['deferred'] += counts['excluded']


def _plan(
    client,
    denied,
    counts,
    matched,
    *,
    cutoff,
    revision,
    mode,
    limit,
    scan_budget,
    proof_budget,
    daily,
    half_hour,
    seconds,
):
    require(released_audio_purge_paused() and mode in ('pilot', 'daily') and revision)
    require(0 < limit <= (control.PILOT if mode == 'pilot' else control.MAX_BATCH))
    require(0 < scan_budget <= 100000 and limit <= proof_budget <= 200)
    require(0 < daily <= control.MAX_DAILY and 0 < half_hour <= control.MAX_PERIOD)
    require(0 < seconds <= (3600 if mode == 'pilot' else 86400))
    require(cutoff <= control.now() <= cutoff + timedelta(hours=1))
    row = control.state(client)
    require(row['stopped'] and not row.get('lease'))

    def reject(paths):
        hits = denied.intersection(paths)
        matched.update(hits)
        require(not hits, 'private')

    def exclude(owner, names):
        reject(f'users/{owner}/conversations/{name}' for name in names if name)

    @firestore.transactional
    def scan(tx):
        return candidates(client, cutoff, scan_budget, denied, counts, tx, matched)

    due, oldest = scan(client.transaction(read_only=True, max_attempts=1))
    selected = []
    owners = set()
    for _, uid, rid in due:
        if uid in owners:
            counts['excluded_owner_limit'] += 1
            continue
        if counts['screened'] >= proof_budget:
            raise Refused('proof_budget')
        counts['screened'] += 1
        try:
            proof = precheck(client, uid, rid, exclude=exclude)
            manifest = purge_manifest.inventory(client, uid, rid)
            require(manifest['objects'], 'empty')
            reject(f"gs://{o['bucket']}/{o['path']}" for o in manifest['objects'])
        except Refused as error:
            counts['excluded_' + str(error)] += 1
            continue
        owners.add(uid)
        selected.append(dict(uid=uid, rid=rid, proof=proof, manifest=manifest))
        if len(selected) == limit:
            break
    require(len(selected) == limit, 'coverage')
    totals(counts, denied, matched)
    counts['approved'] = len(selected)
    return dict(
        epoch=row['epoch'] + 1,
        cutoff=cutoff,
        revision=revision,
        mode=mode,
        entries=selected,
        oldest=oldest,
        counts=dict(counts),
        seconds=seconds,
        daily=daily,
        half_hour=half_hour,
        exclusions=digest(sorted(denied)),
    )
