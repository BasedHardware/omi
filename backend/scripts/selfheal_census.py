#!/usr/bin/env python3
"""SCA-6701 read-only census of ``in_progress`` conversations (ro-prod, REST, no backend imports).

Answers the two questions the stuck-session fix needs before rollout:

  census      Sample N ``status == 'in_progress`` rows from random document-id cut points and
              classify each by the FIRST ``recovery_admission_refusal`` reason that would apply,
              plus the SCA-6701 clock fallback. Prints aggregates only — uids, conversation ids
              and row contents never leave memory. Reads ~= N + one page per random cut.
  deployment  Print the Cloud Run Job / Cloud Scheduler entries matching ``selfheal`` with their
              SELFHEAL_MODE / SELFHEAL_DRY_RUN / SELFHEAL_UID_ALLOWLIST env values, via gcloud.

Approximations (documented, not silent): ``structured`` is checked only for protected title /
overview / gist / sections / action_items / events fields as stored; an encrypted or non-map value
cannot prove protected content and is counted separately. ``raw_conversation_has_content`` decodes
``transcript_segments`` server-side; here a present blob counts as content (undecodable blobs count
as content in production too). ``listen_batch_producer`` drained-end grace and the phone-source
quiet-finalization lever are env-dependent and reported, not applied. ``photos`` presence is the
subcollection signal, not readable here — rows with audio_files or has_content or a transcript blob
already count as content, so the undercount is bounded to photo-only rows.

Usage:
    python3 backend/scripts/selfheal_census.py census --n 1000 [--cutoff-hours 2]
    python3 backend/scripts/selfheal_census.py deployment
"""

import argparse
import collections
import datetime as dt
import json
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request

P = 'based-hardware'
DOCS = f'projects/{P}/databases/(default)/documents'
BASE = f'https://firestore.googleapis.com/v1/{DOCS}'
COL = 'conversations'
_tok = [None, 0]

# Metadata-only projection: no transcript text, no photos, no user content is read.
FIELDS = [
    'status',
    'deleted',
    'discarded',
    'deferred',
    'is_locked',
    'processing_state',
    'source',
    'terminal_no_derived_effects',
    'finalization_engine',
    'finalization_owner_epoch',
    'finalization_job_id',
    'record_lane_owner',
    'listen_batch_producer',
    'finished_at',
    'recorded_start',
    'recorded_end',
    'last_speech_at',
    'arrival_at',
    'processing_admitted_at',
    'clock',
    'started_at',
    'sync_live_target',
    'audio_timeline',
    'sync_recorded_end_at',
    'sync_content_revision',
    'created_at',
    'updated_at',
    'audio_files',
    'has_content',
    'transcript_segments',
    'structured',
    'user_title',
]


def token():
    if _tok[0] is None or time.time() - _tok[1] > 1500:
        _tok[0] = subprocess.run(
            ['gcloud', 'auth', 'print-access-token'], check=True, capture_output=True, text=True
        ).stdout.strip()
        _tok[1] = time.time()
    return _tok[0]


def call(url, body=None, attempts=4):
    for i in range(attempts):
        req = urllib.request.Request(
            url,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Authorization': 'Bearer ' + token(), 'Content-Type': 'application/json'},
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code not in (429, 500, 502, 503, 504) or i + 1 == attempts:
                raise
        except (urllib.error.URLError, TimeoutError):
            if i + 1 == attempts:
                raise
        time.sleep(2**i)


def _unwrap(value):
    """One Firestore REST value to a plain Python scalar/container."""
    if not isinstance(value, dict):
        return value
    for key, out in (
        ('stringValue', str),
        ('integerValue', int),
        ('doubleValue', float),
        ('booleanValue', bool),
        ('timestampValue', str),
        ('referenceValue', str),
        ('nullValue', lambda _v: None),
    ):
        if key in value:
            raw = value[key]
            if key == 'integerValue':
                return int(raw)
            if key == 'timestampValue':
                return dt.datetime.fromisoformat(raw.replace('Z', '+00:00'))
            return None if key == 'nullValue' else raw
    if 'mapValue' in value:
        return {k: _unwrap(v) for k, v in (value['mapValue'].get('fields') or {}).items()}
    if 'arrayValue' in value:
        return [_unwrap(v) for v in value['arrayValue'].get('values') or []]
    if 'bytesValue' in value:
        return '<bytes>'
    return value


def fields(doc):
    return {k: _unwrap(v) for k, v in (doc.get('fields') or {}).items()}


def _is_dt(value):
    return isinstance(value, dt.datetime)


def python_owns_finalization(row):
    if 'finalization_engine' not in row:
        return 'finalization_owner_epoch' not in row
    epoch = row.get('finalization_owner_epoch')
    return row['finalization_engine'] == 'python' and type(epoch) is int and epoch > 0


def speech_clock_present(row):
    # Approximation of speech_clock(): a stored recorded_end implies a span read; the legacy
    # clock is last_speech_at or finished_at. Exactness only matters inside ±the cutoff window.
    return bool(_is_dt(row.get('recorded_end')) or _is_dt(row.get('last_speech_at')) or _is_dt(row.get('finished_at')))


def protected_content(row):
    structured = row.get('structured')
    if structured is not None and not isinstance(structured, dict):
        return 'unknown_encrypted'
    structured = structured or {}
    user_title = row.get('user_title')
    if (isinstance(user_title, str) and user_title.strip()) or (user_title and not isinstance(user_title, str)):
        return True
    for name in ('title', 'overview', 'gist'):
        value = structured.get(name)
        if isinstance(value, str) and value.strip() and value.strip().rstrip('.…').strip().lower() != 'transcribing':
            if name == 'title' and value.strip().lower() in {'discussion notes'}:
                continue
            return True
    return any(structured.get(name) for name in ('sections', 'action_items', 'events'))


def classify(row, doc, cutoff):
    """First refusal in recovery_admission_refusal order, with the SCA-6701 clock fallback."""
    if not python_owns_finalization(row):
        return 'finalization_owned_elsewhere'
    for key, reason in (
        ('deleted', 'tombstoned'),
        ('discarded', 'tombstoned'),
        ('deferred', 'deferred'),
        ('is_locked', 'locked'),
        ('terminal_no_derived_effects', 'terminal_no_derived'),
    ):
        if row.get(key):
            return reason
    if row.get('processing_state') == 'local_pending':
        return 'local_pending'
    source = row.get('source')
    if source != 'omi':
        return 'source_phone_quiet_gated' if source == 'phone' else 'source'
    protected = protected_content(row)
    if protected == 'unknown_encrypted':
        return 'protected_content_unknown'
    if protected:
        return 'protected_content'
    if row.get('finalization_job_id'):
        return 'has_job'
    clock = 'speech' if speech_clock_present(row) else None
    stamp = None
    if clock:
        stamp = next(
            (row.get(k) for k in ('recorded_end', 'last_speech_at', 'finished_at') if _is_dt(row.get(k))), None
        )
    else:
        # The SCA-6701 fallback: document updateTime is the freshest durable stamp,
        # then created_at (stored field, falling back to REST createTime).
        stamp = (
            (dt.datetime.fromisoformat(doc['updateTime'].replace('Z', '+00:00')) if doc.get('updateTime') else None)
            or row.get('updated_at')
            or row.get('created_at')
            or (dt.datetime.fromisoformat(doc['createTime'].replace('Z', '+00:00')) if doc.get('createTime') else None)
        )
        if not _is_dt(stamp):
            return 'no_clock_at_all'
    if not _is_dt(stamp) or stamp > cutoff:
        return f'not_stale({clock or "fallback"})'
    if row.get('audio_files'):
        return 'admissible_audio_files'
    if row.get('has_content') or row.get('transcript_segments'):
        return 'admissible_content'
    return 'no_content'


def census(n, per_cut, cutoff_hours):
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=cutoff_hours)
    rnd = random.Random(int(time.time()))
    docs = {}
    while len(docs) < n:
        cut = '%064x' % rnd.getrandbits(256)
        q = {
            'from': [{'collectionId': COL, 'allDescendants': True}],
            'where': {
                'fieldFilter': {
                    'field': {'fieldPath': 'status'},
                    'op': 'EQUAL',
                    'value': {'stringValue': 'in_progress'},
                }
            },
            'orderBy': [{'field': {'fieldPath': '__name__'}}],
            'startAt': {'values': [{'referenceValue': f'{DOCS}/users/-/conversations/{cut}'}], 'before': True},
            'select': {'fields': [{'fieldPath': f} for f in FIELDS]},
            'limit': per_cut,
        }
        for row in call(BASE + ':runQuery', {'structuredQuery': q}):
            if row.get('document'):
                docs[row['document']['name']] = row['document']
    c = collections.Counter()
    for d in list(docs.values())[:n]:
        c[classify(fields(d), d, cutoff)] += 1
    print(
        json.dumps(
            {
                'read_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                'sampled': min(n, len(docs)),
                'cutoff_hours': cutoff_hours,
                'histogram': dict(c.most_common()),
            },
            indent=1,
        )
    )


def deployment():
    """Locate selfheal Cloud Run Jobs and Scheduler triggers; print mode env only."""
    out = {'jobs': [], 'schedulers': [], 'errors': []}
    try:
        jobs = json.loads(
            subprocess.run(
                ['gcloud', 'run', 'jobs', 'list', '--project', P, '--format', 'json'],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )
    except (subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError) as e:
        out['errors'].append(f'run jobs list: {type(e).__name__}')
        jobs = []
    for j in jobs:
        name = (j.get('metadata') or {}).get('name', '')
        if 'selfheal' not in name:
            continue
        region = (j.get('metadata') or {}).get('labels', {}).get('cloud.googleapis.com/location', '')
        try:
            desc = json.loads(
                subprocess.run(
                    ['gcloud', 'run', 'jobs', 'describe', name, '--project', P, '--region', region, '--format', 'json'],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
        except (subprocess.CalledProcessError, json.JSONDecodeError) as e:
            out['errors'].append(f'describe {name}: {type(e).__name__}')
            continue
        env = {}
        containers = (
            ((desc.get('spec') or {}).get('template') or {}).get('spec', {}).get('template', {}).get('spec', {})
        ).get('containers') or []
        for container in containers:
            for var in container.get('env') or []:
                if var.get('name', '').startswith('SELFHEAL'):
                    env[var['name']] = var.get('value')
        out['jobs'].append({'name': name, 'region': region, 'selfheal_env': env})
    try:
        schedulers = json.loads(
            subprocess.run(
                ['gcloud', 'scheduler', 'jobs', 'list', '--project', P, '--format', 'json'],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        )
    except (subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError) as e:
        out['errors'].append(f'scheduler jobs list: {type(e).__name__}')
        schedulers = []
    for s in schedulers:
        name = (s.get('name') or '').rsplit('/', 1)[-1]
        if 'selfheal' in name:
            out['schedulers'].append({'name': name, 'schedule': s.get('schedule'), 'state': s.get('state')})
    out['read_at'] = dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
    if not out['jobs']:
        out['note'] = 'no Cloud Run Job named *selfheal* — the sweep ships unscheduled; SELFHEAL_MODE defaults off'
    print(json.dumps(out, indent=1))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode', choices=['census', 'deployment'])
    ap.add_argument('--n', type=int, default=1000)
    ap.add_argument('--per-cut', type=int, default=25)
    ap.add_argument('--cutoff-hours', type=float, default=2.0)
    a = ap.parse_args()
    census(a.n, a.per_cut, a.cutoff_hours) if a.mode == 'census' else deployment()
