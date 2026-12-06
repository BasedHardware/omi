"""Replay the isolated synthetic ingress against a disposable Redis server."""

import asyncio
import shutil
import subprocess
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from redis import Redis
from redis.exceptions import ConnectionError

from testing.activity_shadow import QUEUE_DEPTH, ExpectedMarker, SyntheticShadow, create_app, pilot_redis


@pytest.fixture
def redis_socket():
    binary = shutil.which("redis-server")
    if not binary:
        pytest.skip("requires the local redis-server executable")
    with tempfile.TemporaryDirectory(prefix="activity-shadow-", dir="/tmp") as directory:
        yield from start_redis(binary, Path(directory) / "redis.sock")


def start_redis(binary, socket):
    process = subprocess.Popen(
        [
            binary,
            "--port",
            "0",
            "--unixsocket",
            str(socket),
            "--unixsocketperm",
            "700",
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        with Redis(unix_socket_path=str(socket)) as controller:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail(f"disposable Redis exited with {process.returncode}")
                try:
                    assert controller.ping()
                    break
                except ConnectionError:
                    time.sleep(0.01)
            else:
                pytest.fail("disposable Redis did not start")
            yield f"unix://{socket}", controller
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def fixture_marker(platform, source, occurred_at):
    return {
        "observation_id": str(uuid4()),
        "occurred_at": occurred_at.isoformat(),
        "platform": platform,
        "source": source,
    }


def pilot(redis, day, markers, *, enabled=False):
    return SyntheticShadow(
        day,
        {"phone": "synthetic-user", "desktop": "synthetic-user"},
        {
            UUID(marker["observation_id"]): ExpectedMarker("synthetic-user", marker["platform"], marker["source"])
            for marker in markers
        },
        redis,
        enabled=enabled,
        empty_sources=frozenset({("integrations", "interactive_mcp")}),
    )


async def post(client, marker, token="phone"):
    return await client.post("/synthetic-activity", json=marker, headers={"Authorization": f"Bearer {token}"})


async def receipt(shadow, redis, *, audit=True):
    rows = await redis.hkeys(shadow.key)
    ids = {UUID(key.removeprefix("obs:")) for key in rows if key.startswith("obs:")}
    return shadow.report(ids, audit_available=audit, now=shadow.cutoff)


@pytest.mark.asyncio
async def test_duplicate_and_second_device_count_one_user_and_late_input_invalidates(redis_socket):
    url, _ = redis_socket
    now = datetime.now(UTC)
    received_at = now
    phone = fixture_marker("ios", "saved_capture", now)
    desktop = fixture_marker("macos", "foreground", now)
    async with pilot_redis(url) as redis:
        shadow = pilot(redis, now.date(), [phone, desktop], enabled=True)
        app = create_app(shadow, clock=lambda: received_at)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
                assert (await post(client, phone, "invalid")).status_code == 401
                assert (await post(client, phone)).status_code == 202
                await shadow.queue.join()
                assert (await post(client, phone)).status_code == 202
                await shadow.queue.join()
                assert shadow.attempts == 1
                await asyncio.sleep(1.05)
                assert (await post(client, desktop, "desktop")).status_code == 202
                await shadow.queue.join()
                report = await receipt(shadow, redis)
                assert report["uid_days"] == 1
                assert all(row["complete"] for row in report["sources"])
                assert report["sources"][0]["expected"] == 0
                assert all(not row["complete"] for row in (await receipt(shadow, redis, audit=False))["sources"])
                received_at = shadow.cutoff + timedelta(seconds=1)
                assert (await post(client, phone)).status_code == 202
                assert shadow.attempts == 2
                assert not next(row for row in (await receipt(shadow, redis))["sources"] if row["platform"] == "ios")[
                    "complete"
                ]
        assert 0 < await redis.ttl(shadow.key) <= 4 * 86_400


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["rate_cap", "redis_failure", "disabled"])
async def test_failure_keeps_ingress_success_and_marks_source_incomplete(redis_socket, failure):
    url, controller = redis_socket
    now = datetime.now(UTC)
    first = fixture_marker("android", "foreground", now)
    second = fixture_marker("android", "foreground", now)
    async with pilot_redis(url) as redis:
        shadow = pilot(redis, now.date(), [first, second], enabled=failure != "disabled")
        app = create_app(shadow)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
                if failure == "redis_failure":
                    controller.execute_command("CLIENT", "PAUSE", 250, "ALL")
                assert (await post(client, first)).status_code == 202
                await shadow.queue.join()
                assert (await post(client, second)).status_code == 202
                await shadow.queue.join()
            if failure == "redis_failure":
                await asyncio.sleep(0.3)
            report = await receipt(shadow, redis)
            android = next(row for row in report["sources"] if row["platform"] == "android")
            assert not android["complete"]
            assert failure in android["faults"]
            assert shadow.attempts == (0 if failure == "disabled" else 1)
            assert not shadow.enabled


@pytest.mark.asyncio
async def test_disable_drains_pending_ingress_without_redis_attempts(redis_socket):
    url, _ = redis_socket
    now = datetime.now(UTC)
    marker = fixture_marker("ios", "saved_capture", now)
    async with pilot_redis(url) as redis:
        shadow = pilot(redis, now.date(), [marker], enabled=True)
        app = create_app(shadow)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
            assert (await post(client, marker)).status_code == 202
            assert shadow.queue.qsize() == 1
            shadow.disable()
            assert (await post(client, marker)).status_code == 202
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(shadow.queue.join(), timeout=1)
        assert shadow.attempts == 0
        assert not await redis.exists(shadow.key)
        ios = next(row for row in (await receipt(shadow, redis))["sources"] if row["platform"] == "ios")
        assert ios["faults"] == ["disabled"]
        assert not ios["complete"]


@pytest.mark.asyncio
async def test_queue_overflow_disables_writer_and_accounts_for_all_pending_markers(redis_socket):
    url, _ = redis_socket
    now = datetime.now(UTC)
    markers = [fixture_marker("ios", "saved_capture", now) for _ in range(QUEUE_DEPTH + 1)]
    async with pilot_redis(url) as redis:
        shadow = pilot(redis, now.date(), markers, enabled=True)
        app = create_app(shadow)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
            for marker in markers:
                assert (await post(client, marker)).status_code == 202
        await asyncio.wait_for(shadow.queue.join(), timeout=1)
        assert not shadow.enabled
        assert shadow.attempts == 0
        ios = next(row for row in (await receipt(shadow, redis))["sources"] if row["platform"] == "ios")
        assert ios["faults"] == ["disabled", "queue_full"]
        assert not ios["complete"]
