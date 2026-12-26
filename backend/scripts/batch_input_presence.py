"""Aggregate-only metadata check. Use gcloud read-only credentials and a UTC PITR minute.

python3 backend/scripts/batch_input_presence.py --as-of YYYY-MM-DDTHH:MM:00Z

Reconstruct the admission and expiry samples in timestamp order at a consistent
snapshot. Probe current pinned generations, never audio bytes. Record jobs have
no object URI, so inventory canonical and chunk prefixes instead. A live object
does not establish completeness or permission to process it.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import random
import subprocess
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

ROOT = 'projects/based-hardware/databases/omi-uc1/documents'
JOBS = 'batch_pipeline_prod_jobs'
RESULTS = 'batch_pipeline_prod_results'
STAGING = 'based-hardware-batch-pipeline-staging'
ARCHIVES = ('omi-private-cloud-sync', 'omi-audio-canonical-uc1')
GCS = 'https://storage.googleapis.com/storage/v1/b/'


class Audit:
    def __init__(self, at):
        self.at = at
        self.end = datetime.strptime(at, '%Y-%m-%dT%H:%M:00Z').replace(tzinfo=timezone.utc).timestamp()
        self.token = subprocess.check_output(['gcloud', 'auth', 'print-access-token'], stderr=subprocess.DEVNULL).decode().strip()
        self.totals = Counter()

    def request(self, url, body=None):
        headers = {'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'}
        req = Request(url, data=json.dumps(body).encode() if body else None, headers=headers)
        with urlopen(req, timeout=120) as response:
            return json.load(response)

    def firestore(self, method, body):
        return self.request('https://firestore.googleapis.com/v1/' + ROOT + ':' + method, dict(body, readTime=self.at))

    def frame(self, collection, clock, limit, quarantine=False):
        filters = [
            dict(fieldFilter=dict(field=dict(fieldPath=clock), op=op, value=dict(doubleValue=value)))
            for op, value in [('GREATER_THAN_OR_EQUAL', self.end - 604800),
                              ('LESS_THAN_OR_EQUAL', self.end - (7200 if quarantine else 0))]
        ]
        if quarantine:
            filters.append(dict(fieldFilter=dict(field=dict(fieldPath='state'), op='EQUAL', value=dict(stringValue='quarantined'))))
        query = {
            'from': [{'collectionId': collection}],
            'where': {'compositeFilter': {'op': 'AND', 'filters': filters}},
            'orderBy': [{'field': {'fieldPath': clock}, 'direction': 'ASCENDING'}],
            'select': {'fields': [{'fieldPath': k} for k in (['capture_at', 'audio_uri'] if quarantine else [clock])]},
            'limit': limit,
        }
        rows = [r['document'] for r in self.firestore('runQuery', {'structuredQuery': query}) if 'document' in r]
        self.totals['rows_scanned'] += max(1, len(rows))
        if len(rows) == limit:
            raise ValueError('frame truncated')
        return rows

    def fetch(self, names, fields):
        rows = []
        for i in range(0, len(names), 50):
            part = names[i:i+50]
            result = self.firestore('batchGet', {'documents': part, 'mask': {'fieldPaths': fields}})
            self.totals['rows_scanned'] += len(part)
            if len(result) != len(part):
                raise ValueError('incomplete join')
            rows.extend(item.get('found', {}) for item in result)
        return rows

    def object_status(self, row):
        try:
            uri = urlsplit(row['fields']['audio_uri']['stringValue'])
            if uri.scheme != 'gs' or uri.netloc != STAGING or not uri.fragment.isdigit() or not uri.path.strip('/'):
                return 'unresolved'
            params = urlencode({'generation': uri.fragment, 'fields': 'generation'})
            self.request(GCS + STAGING + '/o/' + quote(uri.path[1:], safe='') + '?' + params)
            return 'present'
        except HTTPError as exc:
            return {403: 'denied', 404: 'missing'}.get(exc.code, 'error')
        except (KeyError, ValueError):
            return 'unresolved'
        except OSError:
            return 'error'

    def record_status(self, row):
        try:
            parts = [row['fields'][k]['stringValue'] for k in ('owner_id', 'conversation_id')]
            if any(not p or '/' in p for p in parts):
                return Counter(unresolved=1)
            counts = Counter()
            for bucket in (*ARCHIVES, 'omi-audio-derived-uc1'):
                for kind in (['chunks'] if bucket not in ARCHIVES else ['chunks', 'raw-live']):
                    query = {'prefix': '/'.join([kind, *parts, '']), 'fields': 'nextPageToken,items(generation)'}
                    for _ in range(20):
                        page = self.request(GCS + bucket + '/o?' + urlencode(query))
                        counts['objects'] += len(page.get('items', []))
                        if not page.get('nextPageToken'):
                            break
                        query['pageToken'] = page['nextPageToken']
                    else:
                        return Counter(truncated=1)
            counts['prefix_present' if counts['objects'] else 'prefix_empty'] += 1
            return counts
        except HTTPError as exc:
            return Counter(denied=1) if exc.code == 403 else Counter(error=1)
        except (KeyError, ValueError, OSError):
            return Counter(unresolved=1)

    def run(self):
        rng = random.Random(6639)
        quarantine = []
        for row in self.frame(JOBS, 'enqueued_at', 500, True):
            value = row['fields'].get('capture_at', {})
            if self.end - 604800 <= float(value.get('doubleValue', value.get('integerValue', 0))) <= self.end:
                quarantine.append(row)
        dead = rng.sample(self.frame(JOBS, 'record_dead_letter_at', 4500), 300)
        held = rng.sample(self.frame(RESULTS, 'held_expired_at', 13500), 300)
        records = self.fetch([r['name'] for r in dead], ['owner_id', 'conversation_id'])
        receipts = self.fetch([r['name'] for r in held], ['segment_id'])
        names = [ROOT + '/' + JOBS + '/' + r['fields']['segment_id']['stringValue'] for r in receipts]
        jobs = self.fetch(names, ['audio_uri'])
        with ThreadPoolExecutor(max_workers=6) as pool:
            for label, rows in [('quarantine', quarantine), ('held', jobs)]:
                self.totals[label] = dict(Counter(pool.map(self.object_status, rows)))
            counts = Counter()
            for result in pool.map(self.record_status, records):
                counts.update(result)
            self.totals['record'] = dict(counts)
        print(json.dumps(dict(self.totals), sort_keys=True))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--as-of', required=True)
    try:
        Audit(parser.parse_args().as_of).run()
    except Exception:
        raise SystemExit('Audit incomplete. Check PITR time, frame limits and credentials.') from None
