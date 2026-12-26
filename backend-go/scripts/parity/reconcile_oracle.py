"""Record Python's answers for desktop history and reconciliation (SCA-9288).

Seeds each case's messages into a Firestore emulator, serves the request through
routers/chat_sessions.py with only the auth dependency replaced, and counts the reads Python
bills the way docstore.Accounting counts Go's. Chat file thumbnail signing runs Python's own
code against a fake signed-URL cache and a fake signer (`signed:<bucket>/<path>`), and the
cache writes it makes are recorded. Writes the cases the Go store test replays.
Usage, from backend-go:
  scripts/with-firestore.sh env ENCRYPTION_SECRET=<32+ chars> ADMIN_KEY=<any> \
    GOOGLE_CLOUD_PROJECT=demo-reconcile-oracle ../backend/.venv/bin/python scripts/parity/reconcile_oracle.py
"""

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'backend'))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from google.cloud.firestore_v1 import client as fs_client  # noqa: E402
from google.cloud.firestore_v1 import document as fs_document  # noqa: E402
from google.cloud.firestore_v1 import query as fs_query  # noqa: E402

import routers.chat_sessions as router_module  # noqa: E402
import utils.other.storage as storage  # noqa: E402
from database._client import get_firestore_client  # noqa: E402
from utils import encryption  # noqa: E402

OWNER = 'uid-reconcile'
BUCKET = 'omi-chat-files-test'
OUT = Path(__file__).resolve().parents[2] / 'internal/adapters/chatsessionstore/testdata/reconcile.json'
NOW = datetime(2026, 12, 15, 12, 0, 0, 123456, tzinfo=timezone.utc)
READS = [0]
CACHE = {}
WRITES = []


def count_reads():
    stream, get, get_all = fs_query.Query.stream, fs_document.DocumentReference.get, fs_client.Client.get_all

    def counted_stream(self, *args, **kwargs):
        n = 0
        for snapshot in stream(self, *args, **kwargs):
            n += 1
            READS[0] += 1
            yield snapshot
        if n == 0:
            READS[0] += 1

    def counted_get(self, *args, **kwargs):
        READS[0] += 1
        return get(self, *args, **kwargs)

    def counted_get_all(self, references, *args, **kwargs):
        for snapshot in get_all(self, references, *args, **kwargs):
            READS[0] += 1
            yield snapshot

    fs_query.Query.stream, fs_document.DocumentReference.get = counted_stream, counted_get
    fs_client.Client.get_all = counted_get_all


def fake_storage():
    def blob(path):
        return SimpleNamespace(client=None, generate_signed_url=lambda **_: f'signed:{BUCKET}/{path}')

    storage.chat_files_bucket = BUCKET
    storage.get_cached_signed_url = lambda key: CACHE.get(key, ('', 0))[0]
    storage.get_cached_signed_url_ttl = lambda key: CACHE.get(key, ('', 0))[1]
    storage.cache_signed_url = lambda key, url, ttl: WRITES.append([key, url, ttl])
    storage.get_chat_files_bucket = lambda name=None: SimpleNamespace(blob=blob)
    storage.iam_signing_kwargs = lambda client: {}


def ts(seconds_ago):
    return {'$ts': (NOW - timedelta(seconds=seconds_ago)).isoformat().replace('+00:00', 'Z')}


def msg(mid, ago, **over):
    row = {'id': mid, 'text': f'text {mid}', 'created_at': ts(ago), 'sender': 'human', 'type': 'text',
           'plugin_id': None, 'app_id': None, 'memories_id': [], 'files_id': [], 'reported': False}
    row.update(over)
    return row


def file(fid, **over):
    row = {'id': fid, 'name': f'{fid}.png', 'thumbnail': f'{OWNER}/{fid}.png', 'mime_type': 'image/png',
           'openai_file_id': f'file-{fid}', 'created_at': ts(500), 'thumb_name': f'{fid}_thumb.png'}
    row.update(over)
    return row


def ref(rid, kind='conversation_summary', **over):
    row = {'id': rid, 'kind': kind, 'state': 'available', 'conversation_id': 'conv-1'}
    row.update(over)
    return row


CHART = {'chart_type': 'bar', 'title': 'Steps', 'datasets': [{'label': 'Mon', 'data_points': [{'label': 'a', 'value': 3}]}]}
KEY = f'chat_files/{BUCKET}'
CASES = [
    {'name': 'reported prefix fits the remaining scan budget', 'path': '/v2/desktop/messages?limit=3',
     'repeat': 1001, 'prefix': msg('reported', 1, reported=True), 'messages': [msg('a', 2), msg('b', 3), msg('c', 4)]},
    {'name': 'reported prefix exhausts the scan budget', 'path': '/v2/desktop/messages?limit=1',
     'repeat': 1001, 'prefix': msg('reported', 1, reported=True), 'messages': [msg('a', 2)]},
    {'name': 'automatic rows do not consume the scan budget', 'path': '/v2/desktop/messages?limit=1',
     'repeat': 1101, 'prefix': msg('automatic', 1, type='day_summary'), 'messages': [msg('a', 2)]},
    {'name': 'offset beyond one thousand visible rows', 'path': '/v2/desktop/messages?offset=1101&limit=1',
     'repeat': 1101, 'prefix': msg('visible', 1), 'messages': [msg('a', 2)]},
    {'name': 'file thumbnail signed on a cache miss', 'messages': [msg('m1', 10, files_id=['f1'], files=[file('f1')])]},
    {'name': 'file thumbnail reused with 48 h left', 'cache': {f'{KEY}/{OWNER}/f1.png': ['cached-url', 172800]},
     'messages': [msg('m1', 10, files=[file('f1')])]},
    {'name': 'file thumbnail re-signed under 48 h', 'cache': {f'{KEY}/{OWNER}/f1.png': ['cached-url', 172799]},
     'messages': [msg('m1', 10, files=[file('f1')])]},
    {'name': 'file thumbnails: external, cross-tenant, legacy public, signed URL, empty, none, traversal',
     'messages': [msg('m1', 10, files=[
         file('ext', thumbnail='https://example.com/a.png'), file('cross', thumbnail='other-uid/x.png'),
         file('legacy', thumbnail=f'https://storage.googleapis.com/{BUCKET}/{OWNER}/legacy%20one.png'),
         file('vhost', thumbnail=f'https://{BUCKET}.storage.googleapis.com/{OWNER}/v.png?X-Goog-Signature=old'),
         file('empty', thumbnail=''), file('none', thumbnail=None), file('dots', thumbnail=f'{OWNER}/../x.png'),
         file('ftp', thumbnail='ftp://host/x'), file('bare', thumbnail=f'{OWNER}/')])]},
    {'name': 'file thumbnail not a string skips the message', 'messages': [
        msg('m1', 10, files=[file('notstr', thumbnail=5)]), msg('m2', 20)]},
    {'name': 'file with video and string created_at', 'messages': [msg('m1', 10, files=[file(
        'vid', created_at='2026-12-01T10:00:00Z', video={'duration_seconds': 3, 'frame_times': [1, 2.5],
                                                          'strip_file_id': 's', 'transcript': 'said'})])]},
    {'name': 'file missing mime_type skips the message', 'messages': [
        msg('m1', 10, files=[file('bad', mime_type=None)]), msg('m2', 20)]},
    {'name': 'files not a list skips the message', 'messages': [msg('m1', 10, files={'a': 1}), msg('m2', 20)]},
    {'name': 'memories', 'messages': [msg('m1', 10, memories_id=['c1'], memories=[
        {'id': 'c1', 'structured': {'title': 'T', 'emoji': 'x', 'overview': 'drop'}, 'created_at': ts(900),
         'transcript': 'drop'},
        {'id': 'c2', 'structured': {'title': 'U', 'emoji': 'y'}, 'created_at': '2026-11-01T00:00:00+02:00'}])]},
    {'name': 'memory missing structured skips the message', 'messages': [
        msg('m1', 10, memories=[{'id': 'c1', 'created_at': ts(5)}]), msg('m2', 20)]},
    {'name': 'evidence normalised', 'messages': [msg('m1', 10, sender='ai', evidence={
        'request_id': '  req  ', 'references': [
            ref(' r1 ', title='  Title  ', summary='', kind='CONVERSATION_SUMMARY', state='Weird'),
            ref('r2', kind='screen', frame_id='f', start_ms=5, end_ms=9, metadata={'k': 1}),
            ref('r3', kind='mystery', conversation_id=None)]})]},
    {'name': 'evidence schema 2 masks kinds', 'messages': [msg('m1', 10, sender='ai', evidence={
        'schema_version': 2, 'references': [ref('r1')]})]},
    {'name': 'evidence invalid skips the message', 'messages': [
        msg('m1', 10, evidence={'references': [ref('r1'), ref('r1')]}),
        msg('m2', 20, evidence={'references': [ref('r1', kind='screen')]}),
        msg('m3', 30, evidence={'references': [ref('r1', start_ms=9, end_ms=5)]}),
        msg('m4', 40, evidence={'references': [ref('  ')]}),
        msg('m5', 50, evidence={'references': [ref('r1', metadata={str(i): i for i in range(17)})]}),
        msg('m6', 60, evidence={'schema_version': 0}), msg('m7', 70)]},
    {'name': 'chart data', 'messages': [
        msg('m1', 10, sender='ai', chart_data=CHART),
        msg('m2', 20, sender='ai', chart_data={'chart_type': 'pie', 'anything': [1, 'two', None]}),
        msg('m3', 30, sender='ai', chart_data={**CHART, 'x_label': 'day', 'extra': True})]},
    {'name': 'chart data not a dict skips the message', 'messages': [msg('m1', 10, chart_data=[1]), msg('m2', 20)]},
    {'name': 'metadata thumbnails', 'messages': [msg('m1', 10, metadata=json.dumps({
        'attachments': [{'thumbnail': f'{OWNER}/a.png', 'name': 'a'}, {'thumbnail': 'other/x.png'},
                        {'thumbnail': 'https://example.com/e.png'}, 'not-a-dict'],
        'resources': [{'thumbnailURL': f'{OWNER}/r.png'}, {'thumbnailUrl': f'{OWNER}/s.png', 'thumbnailURL': ''}],
        'content_blocks': [{'type': 'text'}]}))]},
    {'name': 'metadata mentions attachments but is not JSON', 'messages': [msg('m1', 10, metadata='attachments: {')]},
    {'name': 'metadata JSON with trailing text', 'messages': [msg('m1', 10, metadata=json.dumps({
        'attachments': [{'thumbnail': f'{OWNER}/a.png'}]}) + ' trailing')]},
    {'name': 'file created_at month 13 or year 0 skips the message', 'messages': [
        msg('m1', 10, files=[file('m13', created_at='2026-13-01T00:00:00Z')]),
        msg('m2', 20, memories=[{'id': 'c1', 'structured': {'title': 'T', 'emoji': 'x'}, 'created_at': '0000-01-01T00:00:00Z'}]),
        msg('m3', 30)]},
    {'name': 'enhanced text with a file', 'messages': [msg('m1', 10, data_protection_level='enhanced',
                                                         text='ENCRYPT:secret words', files=[file('f1')])]},
]


def to_firestore(value):
    if isinstance(value, dict):
        if set(value) == {'$ts'}:
            return datetime.fromisoformat(value['$ts'].replace('Z', '+00:00'))
        return {k: to_firestore(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_firestore(v) for v in value]
    if isinstance(value, str) and value.startswith('ENCRYPT:'):
        return encryption.encrypt(value.removeprefix('ENCRYPT:'), OWNER)
    return value


def seed(db, case):
    host, project = os.environ['FIRESTORE_EMULATOR_HOST'], os.environ['GOOGLE_CLOUD_PROJECT']
    wipe = urllib.request.Request(f'http://{host}/emulator/v1/projects/{project}/databases/(default)/documents',
                                  method='DELETE')
    urllib.request.urlopen(wipe).read()
    rows = [dict(case['prefix'], id=f'prefix-{i}') for i in range(case.get('repeat', 0))]
    rows.extend(case['messages'])
    collection = db.collection('users').document(OWNER).collection('messages')
    for offset in range(0, len(rows), 500):
        batch = db.batch()
        for row in rows[offset : offset + 500]:
            batch.set(collection.document(row['id']), to_firestore(row))
        batch.commit()


def main():
    app = FastAPI()
    app.include_router(router_module.router)
    route = next(r for r in router_module.router.routes if getattr(r, 'path', '') == '/v2/desktop/messages/reconcile')
    uid_dep = next(d.call for d in route.dependant.dependencies if d.name == 'uid')
    app.dependency_overrides[uid_dep] = lambda: OWNER
    http = TestClient(app, raise_server_exceptions=False)
    db = get_firestore_client()
    fake_storage()
    count_reads()
    out = []
    for case in CASES:
        seed(db, case)
        CACHE.clear()
        CACHE.update({k: tuple(v) for k, v in case.get('cache', {}).items()})
        WRITES.clear()
        READS[0] = 0
        reply = http.get(case.get('path', '/v2/desktop/messages/reconcile'))
        out.append({**case, 'status': reply.status_code, 'body': reply.json(), 'cache_writes': list(WRITES),
                    'python_reads': READS[0]})
        print(f"{case['name']}: {reply.status_code} reads={READS[0]} messages="
              f"{len(reply.json() if 'path' in case else reply.json().get('messages', [])) if reply.status_code == 200 else '-'}", file=sys.stderr)
    lines = ',\n'.join(json.dumps(c, ensure_ascii=False, sort_keys=True, separators=(',', ':')) for c in out)
    head = json.dumps({'now': NOW.isoformat().replace('+00:00', 'Z'), 'owner': OWNER, 'bucket': BUCKET})[:-1]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(f'{head}, "cases": [\n{lines}\n]}}\n')


if __name__ == '__main__':
    main()
