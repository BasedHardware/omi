"""Drive identical client messages through the Python and Go WebSockets."""

import asyncio
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[4]
BACKEND = ROOT.parent / "backend"
sys.path[:0] = [str(ROOT), str(BACKEND), str(BACKEND / "testing/e2e")]
from parity.port_goldens.snapshot import Emulator


def local(address):
    if address.hostname != "127.0.0.1":
        raise ValueError("Use the local store wrappers")
    return address


redis_addr = local(urlparse("redis://" + os.environ["REDIS_TEST_ADDR"]))
local(urlparse(os.environ["TEST_DATABASE_URL"]))
Emulator(os.environ["FIRESTORE_EMULATOR_HOST"], "demo-test")


class Peer:
    def __init__(self, name, upstream=None):
        self.proc = subprocess.Popen(
            [str(Path(sys.argv[1]).resolve() / (name + ".test")), "-test.run=^TestSocketPeer$"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            cwd=ROOT / "cmd" / name,
        )
        if upstream:
            self.send(upstream)
        line = self.proc.stdout.readline().split()
        if not line or line[0] != "READY":
            raise RuntimeError(line)
        self.url = line[1].replace("http:", "ws:")
        self.project = line[2] if len(line) == 3 else None

    def send(self, value):
        print(value, file=self.proc.stdin, flush=True)

    def wait(self, value="wait"):
        self.send(value)
        line = self.proc.stdout.readline()
        if line.strip() != "DONE":
            raise RuntimeError(line)

    def close(self):
        self.send("stop")
        if self.proc.wait(timeout=20):
            raise RuntimeError(self.proc.stdout.read())


local(urlparse(os.environ["STORAGE_EMULATOR_HOST"]))
push = Peer("pushd")
project = push.project
if not project.startswith("demo-"):
    raise ValueError(project)
os.chdir(BACKEND)
import conftest as hermetic

if socket.socket.connect is not hermetic._guarded_socket_connect:
    raise RuntimeError("network guard missing")
os.environ.update(
    GOOGLE_CLOUD_PROJECT=project,
    FIREBASE_PROJECT_ID=project,
    REDIS_DB_HOST=redis_addr.hostname,
    REDIS_DB_PORT=str(redis_addr.port),
    REDIS_DB_PASSWORD=os.environ["REDIS_TEST_PASSWORD"],
    BUCKET_PRIVATE_CLOUD_SYNC=project + "-python",
    PUSHER_SHARED_SECRET="",
    PUSHER_SHARED_SECRET_REQUIRED="false",
    MEMORY_ENABLED="on",
    LISTEN_EDGE_TRUSTED_CIDRS="127.0.0.1/32",
    STT_STREAMING_PARAKEET_SLOT_ENABLED="true",
)
import google.auth
import google.auth.credentials

google.auth.default = lambda *args, **kwargs: (google.auth.credentials.AnonymousCredentials(), project)
import uvicorn
import websockets
from fastapi import FastAPI
from database._client import db
from database.redis_db import get_async_redis_client, r
from routers import pusher, transcribe
from routers.listen import runtime
from utils.listen_reconnect_budget import ListenReconnectBudget
from fakes.listen_pusher_wire import ScriptedParakeetPeer
import utils.stt.streaming as streaming

if db.project != project or not r.ping():
    raise RuntimeError("unexpected stores")
emulator = Emulator(os.environ["FIRESTORE_EMULATOR_HOST"], project)
from google.cloud import storage

gcs = storage.Client(project=project)
for engine in ["python", "go"]:
    gcs.create_bucket(project + "-" + engine)
app = FastAPI()
app.include_router(pusher.router)
app.include_router(transcribe.router)
app.dependency_overrides[transcribe.auth.get_current_user_uid_ws_listen] = lambda: "123"
runtime.PUSHER_ENABLED = False
streaming.stt_service_models = ("parakeet",)
stt = ScriptedParakeetPeer()
stt.start()
os.environ["HOSTED_PARAKEET_API_URL"] = stt.api_url
idle = asyncio.Event()
idle.set()


async def tracked(scope, receive, send):
    idle.clear()
    try:
        await app(scope, receive, send)
    finally:
        idle.set()


async def main():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    url = f"ws://127.0.0.1:{sock.getsockname()[1]}"
    config = uvicorn.Config(tracked, lifespan="off", ws="websockets", log_level="warning", proxy_headers=False)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if task.done():
            await task
        await asyncio.sleep(0.01)
    relay = Peer("listend", url)
    try:
        await compare(url, relay, server)
    finally:
        relay.close()
        push.close()
        server.should_exit = True
        await task
        stt.close()
        async_cache = await get_async_redis_client()
        await async_cache.aclose()
        pg.close()
        cache.close()
        r.close()
        db.close()
        gcs.close()


from parity.port_goldens.app import seed_ids
from traffic import control, push_cases, listen_cases
import hashlib
import psycopg
from psycopg import sql
import redis

out = Path(sys.argv[1]).resolve() / "traces"
out.mkdir(exist_ok=True)
cache = redis.Redis(host=redis_addr.hostname, port=redis_addr.port, password=os.environ["REDIS_TEST_PASSWORD"])
if cache.dbsize():
    raise RuntimeError("use a fresh private Redis")
pg = psycopg.connect(os.environ["TEST_DATABASE_URL"], autocommit=True)
pg.execute("SET default_transaction_read_only = on")


def state():
    rows = {}
    for schema, table in pg.execute(
        "select schemaname,tablename from pg_tables where schemaname not in ('pg_catalog','information_schema')"
    ):
        stmt = sql.SQL("select to_jsonb(t)::text from {} t order by 1").format(sql.Identifier(schema, table))
        rows[schema + "." + table] = [row[0] for row in pg.execute(stmt)]
    keys = {key.hex(): raw.hex() for key in cache.scan_iter() if (raw := cache.dump(key)) is not None}
    return dict(documents=emulator.dump(), rows=rows, redis=keys)


def seed(c):
    emulator.clear()
    keys = list(cache.scan_iter())
    if keys:
        cache.delete(*keys)
    user = {
        "id": {"stringValue": "123"},
        "language": {"stringValue": "en"},
        "data_protection_level": {"stringValue": "standard"},
        "private_cloud_sync_enabled": {"booleanValue": c.custody},
        "transcription_preferences": {
            "mapValue": {
                "fields": {"uses_custom_stt": {"booleanValue": False}, "single_language_mode": {"booleanValue": True}}
            }
        },
    }
    docs = {"users/123": {"fields": user}}
    if c.custody:
        docs["users/123/conversations/r"] = {
            "fields": {"record_lane_owner": {"stringValue": "batch_live_v1"}, "id": {"stringValue": "r"}}
        }
    emulator.seed(docs)


barrier = control(request="end-of-test")
listen_path = "/v4/listen?language=en&sample_rate=8000&codec=pcm8&source=omi&stt_service=parakeet&vad_gate=disabled&include_speech_profile=false"


async def session(addr, c, packets, drop, relay, server):
    listen = c.mode != "push"
    path = listen_path if listen else "/v1/trigger/listen" + ("" if c.action == "missing" else "?uid=123")
    replies = []

    async def recv(ws):
        msg = await ws.recv()
        if isinstance(msg, bytes):
            msg = [struct.unpack("<I", msg[:4])[0], msg[4:].decode()]
        replies.append(msg)
        return msg

    try:
        async with websockets.connect(
            addr + path + c.query,
            extra_headers={"Authorization": "Bearer test.eyJzdWIiOiIxMjMifQ.fixture"},
            compression=None,
            open_timeout=10,
            close_timeout=2,
            max_size=None,
        ) as ws:
            if listen:
                async with asyncio.timeout(12):
                    while '"ready"' not in await recv(ws):
                        pass
            for data in packets:
                await ws.send(data)

            async def shutdown(command):
                if addr == relay.url:
                    await asyncio.to_thread(relay.wait, command)
                else:
                    for conn in tuple(server.server_state.connections):
                        conn.shutdown()

            if drop:
                ws.transport.abort()
                await ws.wait_closed()
            elif listen:
                if c.action == "drain":
                    await shutdown("drain")
                try:
                    async with asyncio.timeout(1.4):
                        while True:
                            await recv(ws)
                except TimeoutError:
                    await ws.close()
            else:
                if c.name in ("missing-job", "legacy"):
                    async with asyncio.timeout(5):
                        await recv(ws)
                await ws.send(barrier)
                async with asyncio.timeout(10):
                    while True:
                        op, body = await recv(ws)
                        if op == 206 and json.loads(body).get("request_id") == "end-of-test":
                            break
                if c.action == "restart":
                    await shutdown("restart")
                    await asyncio.wait_for(ws.wait_closed(), 10)
                await ws.close()
            return [ws.close_code, ws.close_reason, replies]
    except websockets.ConnectionClosed as exc:
        return [exc.code, exc.reason, replies]
    except websockets.InvalidStatusCode as exc:
        return [exc.status_code, "", replies]


async def run(addr, peer, case, server):
    seed(case)
    runtime.listen_reconnect_budget = ListenReconnectBudget()
    seed_ids(int.from_bytes(hashlib.sha256(case.name.encode()).digest()[:3]))
    if case.mode != "push" and addr == peer.url:
        peer.wait(case.mode)
    if case.action == "drain" and case.mode == "push":
        pusher.ReadinessGate.begin_drain()
        peer.wait("drain")
    results = []
    for i, packets in enumerate(case.legs):
        if i and case.action == "delete":
            emulator.seed({"account_deletions/123": {"fields": {"wipe_status": {"stringValue": "pending_deletion"}}}})
        start = len(stt.audio_chunks)
        wire = await session(addr, case, packets, i == 0 and case.action == "drop", peer, server)
        if addr == peer.url:
            await asyncio.to_thread(peer.wait)
        if "reconnect_budget" in str(wire):
            raise RuntimeError("case exhausted its reconnect budget")
        await asyncio.wait_for(idle.wait(), 30)
        results.append(
            dict(wire=wire, audio=[hashlib.sha256(x).hexdigest() for x in stt.audio_chunks[start:]], **state())
        )
    return results


async def compare(url, relay, server):
    selected = sys.argv[2:]
    queries = []
    counts = dict(pairs=0, identical=0, closes=0, replies=0, documents=0, rows=0, audio=0, redis=0)
    incomplete = []
    for cases in [push_cases, listen_cases]:
        for c in cases():
            if selected and not any(c.name.startswith(p) or c.mode == p for p in selected):
                continue
            peer = push if c.mode == "push" else relay
            print("RUN", c.name, flush=True)
            answers = []
            for addr in (url, peer.url):
                try:
                    answers.append(await asyncio.wait_for(run(addr, peer, c, server), 100))
                except TimeoutError:
                    incomplete.append(c.name)
                    print("TIMEOUT", c.name, addr)
                    await asyncio.wait_for(idle.wait(), 40)
                    break
            if len(answers) != 2:
                continue
            a, b = answers
            if c.mode == "push" and c.query and c.legs == ((),) and not c.action:
                code, reason, replies = a[0]["wire"]
                queries.append(
                    dict(query=c.query, code=code, reason=reason, timeline=any(op == 202 for op, _ in replies))
                )
            diffs = [k for k in a[0] if any(x[k] != y[k] for x, y in zip(a, b))]
            counts["pairs"] += 1
            counts["identical"] += not diffs
            for key in ("documents", "rows", "audio", "redis"):
                counts[key] += key not in diffs
            counts["closes"] += all(x["wire"][0] == y["wire"][0] for x, y in zip(a, b))
            counts["replies"] += all(x["wire"][2] == y["wire"][2] for x, y in zip(a, b))
            print("PAIR", c.name, [x["wire"][0] for x in a], [x["wire"][0] for x in b], diffs, flush=True)
            (out / (c.name + ".json")).write_text(json.dumps(answers, sort_keys=True, indent=1))

    print("MATCHES", counts)
    if incomplete or not counts["pairs"]:
        raise RuntimeError(f"incomplete comparison {incomplete}")
    if queries:
        (out / "queries.json").write_text(json.dumps(queries, indent=1) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
