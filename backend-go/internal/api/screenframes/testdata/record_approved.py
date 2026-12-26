"""Record owner requests using the GCS V4 formatter, local signer, Redis and Firestore."""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

from google.auth.credentials import AnonymousCredentials, Signing
from google.cloud.storage import Client, _signing
from parity.port_goldens import app as harness
from parity.port_goldens.snapshot import Emulator, changed_documents, loopback_emulator_host

UID = 'uid-test-w1'
CONV = 'users/' + UID + '/conversations/note'
BUCKET = 'test-screenshots'
CLOCK = '2026-01-02T03:04:05.125Z'
calls = []
deletes = []


class LocalSignature(AnonymousCredentials, Signing):
    signer_email = 'local@example.test'
    signer = None

    def sign_bytes(self, message):
        calls.append(message.decode().splitlines()[:3])
        return b'local'


class Objects(BaseHTTPRequestHandler):
    def do_DELETE(self):
        deletes.append(unquote(urlsplit(self.path).path))
        self.send_response(403 if 'deny' in self.path else 204)
        self.end_headers()


def scenarios():
    from datetime import datetime, timezone, timedelta

    now = datetime.now(timezone.utc)
    state = dict(revision=7, selection_fingerprint='v1', adjudicated_at=now)
    note = dict(id='note', screen_frames_env_state=dict(test_screenshots=state))
    data = {CONV: note}
    frame = dict(storage_bucket=BUCKET, captured_at=now, id='a', caption='First', width=480, height=240)

    def frames(*items):
        return {**data, **{CONV + '/screen_frames/' + f['id']: f for f in items}}

    one = frames(frame)
    banner = dict(
        frame,
        role='banner',
        id='b',
        labels=['ok'],
        source_badge='code',
        ground=dict(stops=['#000000', '#ffffff'], is_neutral=False),
    )
    yield 'empty', data, {}
    yield 'absent', {}, {}
    yield 'different', {CONV.replace(UID, 'other'): note}, {}
    yield 'deleted', {CONV: dict(note, deleted=True)}, {}
    marker = 'users/' + UID + '/deleted_conversations/note'
    for name, opts in [
        ('read', {}),
        ('share', dict(share=True)),
        ('remove', dict(remove='/a')),
        ('clear', dict(remove='')),
    ]:
        yield 'marked-' + name, {**one, marker: {}}, opts
        yield 'marked-other-' + name, {**one, marker.replace(UID, 'other'): {}}, opts
    yield 'auth', one, dict(auth=False)
    yield 'deleting', {**one, 'account_deletions/' + UID: dict(wipe_status='pending_deletion')}, {}
    yield 'off', {**one, 'users/' + UID: dict(meeting_note_screenshots_enabled=False)}, {}
    yield 'locked', {**one, CONV: dict(note, is_locked=True)}, {}
    yield 'window', {
        **one,
        CONV: dict(
            note,
            started_at=now,
            finished_at=now + timedelta(seconds=12),
            transcript_segments=[dict(start=1, end=12, text='Hello')],
        ),
    }, {}
    yield 'one', one, {}
    yield 'banner', frames(banner), {}
    yield 'many', frames(frame, banner, dict(frame, id='c', captured_at=now - timedelta(seconds=5))), {}
    yield 'limit', frames(*(dict(frame, id=str(i), captured_at=now - timedelta(seconds=i)) for i in range(7))), {}
    yield 'foreign', frames(dict(frame, storage_bucket='other')), {}
    yield 'unstamped', frames({k: v for k, v in frame.items() if k != 'storage_bucket'}), {}
    yield 'malformed', frames(dict(frame, rank=7), banner), {}
    yield 'bad-caption', frames(dict(frame, caption='x' * 161)), {}
    yield 'bad-role', frames(dict(frame, role='other')), {}
    yield 'bad-labels', frames(dict(frame, labels=['x'] * 9)), {}
    for ttl in [1200, 900, 899]:
        yield 'cached-' + str(ttl), one, dict(ttl=ttl)
    yield 'share-on', one, dict(share=True)
    yield 'share-off', one, dict(share=False)
    yield 'share-deleting', {**one, 'account_deletions/' + UID: dict(wipe_status='pending_deletion')}, dict(share=True)
    for ident in ['gone', 'deny']:
        receipt = dict(bucket=BUCKET, uid=UID, conversation_id='note', frame_id=ident)
        yield 'drain-' + ident, {**data, 'screen_frame_cleanup/test_screenshots__' + ident: receipt}, {}

    for prefix, suffix in [('remove', '/a'), ('clear', '')]:
        for title, seed in [
            ('empty', data),
            ('missing', {}),
            ('deleted', {CONV: dict(note, deleted=True)}),
            ('deleting', {**one, 'account_deletions/' + UID: dict(wipe_status='pending_deletion')}),
            ('one', one),
            ('many', frames(frame, banner)),
            ('foreign', frames(dict(frame, storage_bucket='other'))),
            ('deferred', frames(dict(frame, storage_bucket='deny-other'))),
            ('off', {**frames(frame, banner), 'users/' + UID: dict(meeting_note_screenshots_enabled=False)}),
        ]:
            yield prefix + '-' + title, seed, dict(remove=suffix, ttl=1500)
        yield prefix + '-auth', one, dict(remove=suffix, auth=False)
        yield prefix + '-deny', frames(dict(frame, id='deny')), dict(remove='/deny' if suffix else '')
    yield 'promote', frames(banner, dict(frame, banner_suitability=0.35)), dict(remove='/b')
    yield 'ties', frames(
        banner, dict(frame, banner_suitability=0.6), dict(frame, id='c', banner_suitability=0.6)
    ), dict(remove='/b')


def main():
    from redis import Redis

    host, port = os.environ['REDIS_TEST_ADDR'].split(':')
    assert host == '127.0.0.1' and os.environ['REDIS_TEST_PASSWORD'] == 'backend-go-test'
    redis = Redis(host=host, port=int(port), password='backend-go-test')
    assert redis.ping() and not redis.dbsize()
    project = 'demo-approved'
    emulator = Emulator(loopback_emulator_host(), project)
    harness.freeze_clock(harness.parse_instant(CLOCK))
    server = ThreadingHTTPServer(('127.0.0.1', 0), Objects)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    blocked = harness._Blocked()
    stub = harness.ProviderStub([])
    try:
        app, fake = harness._hermetic_app(project, stub, blocked, 'screen-frames', dict(BUCKET_SCREEN_FRAMES=BUCKET))
        from database import redis_db, batch_privacy_write_cache as privacy
        from datetime import datetime
        from fastapi.testclient import TestClient
        from google.cloud.firestore_v1._helpers import encode_dict
        from google.cloud.firestore_v1.types import Document
        from google.protobuf.json_format import MessageToDict
        from routers import screen_frames
        from utils.other import storage

        sdk = Client(project=project, credentials=LocalSignature())
        send = sdk._http.send

        def loopback(req, **kwargs):
            assert req.method == 'DELETE' and urlsplit(req.url).hostname == 'storage.googleapis.com'
            req.url = req.url.replace('https://storage.googleapis.com', 'http://127.0.0.1:' + str(server.server_port))
            return send(req, **kwargs)

        sdk._http.send = loopback
        client = TestClient(app, raise_server_exceptions=False)
        rows, documents, results = [], [], []

        def idx(pool, value):
            if value not in pool:
                pool.append(value)
            return pool.index(value)

        def record(name, seed, auth=True, ttl=0, share=None, remove=None):
            redis.flushdb()
            fake.flushdb()
            calls.clear()
            deletes.clear()
            emulator.clear()
            emulator.seed({k: MessageToDict(Document.pb(Document(fields=encode_dict(v)))) for k, v in seed.items()})
            before = emulator.dump()
            if ttl:
                redis.set('urls:' + UID + '/note/a.jpg', 'cache-content', ex=ttl)
                redis.set('urls:' + UID + '/note/a_thumb.jpg', 'cache-thumb', ex=1800)
            old = harness._redis_state(redis)
            started = time.time()
            headers = {'Authorization': 'Bearer ' + harness.TEST_ADMIN_KEY + UID} if auth else {}
            tasks = []
            submit = screen_frames.submit_with_context

            def track(*args, **kwargs):
                tasks.append(submit(*args, **kwargs))
                return tasks[-1]

            with patch.object(screen_frames, 'submit_with_context', track):
                if remove is not None:
                    response = client.delete('/v1/conversations/note/screenshots' + remove, headers=headers)
                elif share is None:
                    response = client.get('/v1/conversations/note/screenshots', headers=headers)
                else:
                    response = client.patch(
                        '/v1/conversations/note/screenshot-sharing', headers=headers, json=dict(enabled=share)
                    )
                for task in tasks:
                    task.result(timeout=5)
            assert not blocked.attempts and not stub.calls
            changes = harness.redis_changes(old, harness._redis_state(redis))
            changes = json.loads(json.dumps(changes).replace(project, harness.PROJECT))
            result = dict(
                status=response.status_code,
                headers=harness._response_headers(response),
                body=harness._response_body(response),
                firestore_after=changed_documents(before, emulator.dump()),
                redis_changed=harness._mask_server_time(changes, (started, time.time()), []),
                deletes=deletes.copy(),
                signs=calls.copy(),
            )
            print(name, response.status_code, len(calls), deletes, list(result['redis_changed']))
            rows.append(
                dict(
                    name=name,
                    docs={k: idx(documents, v) for k, v in before.items()},
                    auth=auth,
                    ttl=ttl,
                    share=share,
                    remove=remove,
                    result=idx(results, result),
                )
            )

        with patch.object(storage, '_get_storage_client', lambda: sdk), patch.object(
            _signing, '_NOW', datetime.now
        ), patch.object(redis_db, 'r', redis), patch.object(
            redis_db, '_REQUEST_DEADLINE_REDIS_CLIENT', redis
        ), patch.object(
            privacy, '_redis', lambda: redis
        ), patch.dict(
            os.environ, {'BPP_WRITE_REDIS_HOST': '127.0.0.1'}
        ):
            for name, seed, opts in scenarios():
                record(name, seed, **opts)
        urls = []

        def dedup(value):
            if isinstance(value, str) and value.startswith('https://storage.googleapis.com/'):
                return '$url-' + str(idx(urls, value))
            if isinstance(value, list):
                return [dedup(item) for item in value]
            if isinstance(value, dict):
                return {k: dedup(v) for k, v in sorted(value.items())}
            return value

        data = dict(rows=rows, documents=documents, results=dedup(results), urls=urls)
        Path(__file__).with_name('approved.json').write_text(
            json.dumps(data, separators=(',', ':'), sort_keys=True).replace('},{', '},\n{') + '\n'
        )
    finally:
        server.shutdown()
        server.server_close()
        stub.close()


if __name__ == '__main__':
    main()
