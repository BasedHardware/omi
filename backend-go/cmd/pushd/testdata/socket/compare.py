"""Record Python socket admission and compare a loopback pushd with live settings."""

import asyncio
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
from urllib.parse import urlparse
from urllib.request import urlopen

import psycopg
import uvicorn
from websockets.exceptions import ConnectionClosed, InvalidStatusCode
from websockets.legacy.client import connect

from parity.port_goldens.snapshot import Emulator

binary = Path(sys.argv[1]).resolve()
cases = Path(__file__).with_name('queries.json').resolve()
project = 'demo-pushd-query'
redis = urlparse('redis://' + os.environ['REDIS_TEST_ADDR'])
pg = os.environ['TEST_DATABASE_URL']
if redis.hostname != '127.0.0.1' or urlparse(pg).hostname != '127.0.0.1':
    raise RuntimeError('use the loopback store wrappers')
emulator = Emulator(os.environ['FIRESTORE_EMULATOR_HOST'], project)
stores = dict(REDIS_DB_HOST=redis.hostname, REDIS_DB_PORT=str(redis.port),
              REDIS_DB_PASSWORD=os.environ['REDIS_TEST_PASSWORD'],
              FIRESTORE_PROJECT=project, FIRESTORE_EMULATOR_HOST=os.environ['FIRESTORE_EMULATOR_HOST'])

os.chdir(Path(__file__).resolve().parents[5] / 'backend')
import conftest as hermetic

if socket.socket.connect is not hermetic._guarded_socket_connect:
    raise RuntimeError('network guard missing')
os.environ.update(stores, GOOGLE_CLOUD_PROJECT=project, FIREBASE_PROJECT_ID=project,
                  PUSHER_SHARED_SECRET='', PUSHER_SHARED_SECRET_REQUIRED='false')
import google.auth
import google.auth.credentials

google.auth.default = lambda *args, **kwargs: (google.auth.credentials.AnonymousCredentials(), project)
from fastapi import FastAPI
from database._client import db
from database.redis_db import r
from routers import pusher

app = FastAPI()
app.include_router(pusher.router)
idle = asyncio.Event()
idle.set()


async def tracked(scope, receive, send):
    idle.clear()
    try:
        await app(scope, receive, send)
    finally:
        idle.set()


async def probe(addr, query):
    replies = []
    try:
        async with connect(addr + '/v1/trigger/listen?uid=123' + query, compression=None) as ws:
            await ws.send(struct.pack('<I', 104) + b'{"conversation_id":"r","record_close_only":true,"request_id":"probe","phase":"prepare","watermark":0}')
            while True:
                data = await ws.recv()
                replies.append(data)
                if struct.unpack('<I', data[:4])[0] == 206:
                    break
            await ws.close()
            return ws.close_code, ws.close_reason, replies
    except ConnectionClosed as exc:
        return exc.code, exc.reason, replies
    except InvalidStatusCode as exc:
        return exc.status_code, '', replies


async def compare(python, go):
    if db.project != project or emulator.dump() or r.dbsize():
        raise RuntimeError('need fresh loopback stores')
    emulator.seed({'users/123': {'fields': {'private_cloud_sync_enabled': {'booleanValue': False}}}})
    rows = []
    metrics = go.replace("ws://", "http://") + "/metrics"
    with psycopg.connect(pg, autocommit=True) as conn:
        def state():
            tables = conn.execute("select schemaname,tablename from pg_tables where schemaname not in ('pg_catalog','information_schema')").fetchall()
            if tables:
                raise RuntimeError('expected empty disposable Postgres')
            return emulator.dump(), {k: r.dump(k) for k in r.scan_iter()}

        initial = state()
        for row in json.loads(cases.read_text()):
            query = row['query']
            async with asyncio.timeout(30):
                code, reason, replies = await probe(python, query)
                await idle.wait()
                if state() != initial:
                    raise RuntimeError(f'Python state changed for {query}')
                result = await probe(go, query)
                # A successful close handshake can precede the last worker.
                while True:
                    with urlopen(metrics, timeout=5) as response:
                        if b'omi_pushd_active_ws_connections 0' in response.read().splitlines():
                            break
                    await asyncio.sleep(0.02)
                if result != (code, reason, replies) or state() != initial:
                    raise RuntimeError(f'Go mismatch for {query}')
            rows.append(dict(query=query, code=code, reason=reason,
                             timeline=any(struct.unpack('<I', data[:4])[0] == 202 for data in replies)))
    if not rows:
        raise RuntimeError('no query cases')
    cases.write_text(json.dumps(rows, indent=1) + '\n')
    print(f'{len(rows)} admission traces and store snapshots matched')


async def main():
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    url = f'ws://127.0.0.1:{sock.getsockname()[1]}'
    config = uvicorn.Config(tracked, lifespan='off', ws='websockets', log_level='warning', proxy_headers=False)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if task.done():
            await task
        await asyncio.sleep(0.01)
    env = dict(stores, PUSHD_ADDR='127.0.0.1:0', PUSHD_SETTINGS='live')
    with subprocess.Popen([binary], env=env, stdout=subprocess.PIPE) as push:
        try:
            for line in push.stdout:
                info = json.loads(line)
                if info['msg'] == 'pushd serving':
                    await compare(url, 'ws://' + info['addr'])
                    break
            else:
                raise RuntimeError('pushd failed to start')
        finally:
            push.terminate()
            push.wait(timeout=15)
            server.should_exit = True
            await task
            r.close()
            db.close()


asyncio.run(main())
