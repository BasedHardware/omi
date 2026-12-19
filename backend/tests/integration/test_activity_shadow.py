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


IOS = ("ios", "saved_capture")
MAC = ("macos", "foreground")
MCP = ("integrations", "interactive_mcp")
ANDROID = ("android", "foreground")


def pilot(redis, day, markers, *, sources, zeros=(), enabled=False):
    return SyntheticShadow(
        day,
        {"phone": "synthetic-user", "desktop": "synthetic-user"},
        {
            UUID(marker["observation_id"]): ExpectedMarker("synthetic-user", marker["platform"], marker["source"])
            for marker in markers
        },
        redis,
        enabled=enabled,
        expected_sources=frozenset(sources),
        empty_sources=frozenset(zeros),
    )


async def post(client, marker, token="phone"):
    return await client.post("/synthetic-activity", json=marker, headers={"Authorization": f"Bearer {token}"})


@pytest.mark.asyncio
async def test_duplicate_and_second_device_count_one_user_and_late_input_invalidates(redis_socket):
    url, _ = redis_socket
    now = datetime.now(UTC)
    received_at = now
    phone = fixture_marker("ios", "saved_capture", now)
    desktop = fixture_marker("macos", "foreground", now)
    async with pilot_redis(url) as redis:
        shadow = pilot(redis, now.date(), [phone, desktop], sources=[IOS, MAC, MCP], zeros=[MCP], enabled=True)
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
                report = await shadow.report(now=shadow.cutoff)
                assert report["uid_days"] == 1
                assert all(row["complete"] for row in report["sources"])
                assert report["sources"][0]["expected"] == 0
                assert report["complete"]
                assert not (await shadow.report(now=shadow.cutoff - timedelta(seconds=1)))["complete"]
                received_at = shadow.cutoff + timedelta(seconds=1)
                assert (await post(client, phone)).status_code == 202
                assert shadow.attempts == 2
                late = await shadow.report(now=shadow.cutoff)
                ios = next(row for row in late["sources"] if row["platform"] == "ios")
                assert not ios["complete"] and "late" in ios["faults"]
                assert ios["max_lag_seconds"] == (received_at - now).total_seconds()
        assert 0 < await redis.ttl(shadow.key) <= 4 * 86_400


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["rate_cap", "redis_failure", "disabled"])
async def test_failure_keeps_ingress_success_and_marks_source_incomplete(redis_socket, failure):
    url, controller = redis_socket
    now = datetime.now(UTC)
    first = fixture_marker("android", "foreground", now)
    second = fixture_marker("android", "foreground", now)
    async with pilot_redis(url) as redis:
        shadow = pilot(redis, now.date(), [first, second], sources=[ANDROID], enabled=failure != "disabled")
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
            report = await shadow.report(now=shadow.cutoff)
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
        shadow = pilot(redis, now.date(), [marker], sources=[IOS], enabled=True)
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
        ios = (await shadow.report(now=shadow.cutoff))["sources"][0]
        assert ios["faults"] == ["disabled"]
        assert not ios["complete"]


@pytest.mark.asyncio
async def test_queue_overflow_disables_writer_and_accounts_for_all_pending_markers(redis_socket):
    url, _ = redis_socket
    now = datetime.now(UTC)
    markers = [fixture_marker("ios", "saved_capture", now) for _ in range(QUEUE_DEPTH + 1)]
    async with pilot_redis(url) as redis:
        shadow = pilot(redis, now.date(), markers, sources=[IOS], enabled=True)
        app = create_app(shadow)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
            for marker in markers:
                assert (await post(client, marker)).status_code == 202
        await asyncio.wait_for(shadow.queue.join(), timeout=1)
        assert not shadow.enabled
        assert shadow.attempts == 0
        ios = (await shadow.report(now=shadow.cutoff))["sources"][0]
        assert ios["faults"] == ["disabled", "queue_full"]
        assert not ios["complete"]


@pytest.mark.asyncio
async def test_audit_verifies_each_authenticated_user_without_exposing_identifiers(redis_socket):
    url, controller = redis_socket
    now = datetime.now(UTC)
    first = fixture_marker(*IOS, now)
    second = fixture_marker(*MAC, now)
    phone, desktop = "synthetic-first", "synthetic-second"
    async with pilot_redis(url) as redis:
        shadow = SyntheticShadow(
            now.date(),
            {"phone": phone, "desktop": desktop},
            {
                UUID(first["observation_id"]): ExpectedMarker(phone, *IOS),
                UUID(second["observation_id"]): ExpectedMarker(desktop, *MAC),
            },
            redis,
            expected_sources=frozenset({IOS, MAC}),
            enabled=True,
        )
        app = create_app(shadow)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
                assert (await post(client, first, "desktop")).status_code == 403
                assert (await post(client, first)).status_code == 202
                await shadow.queue.join()
                await asyncio.sleep(1.05)
                assert (await post(client, second, "desktop")).status_code == 202
                await shadow.queue.join()

        one = f"obs:{first['observation_id']}"
        two = f"obs:{second['observation_id']}"
        report = await shadow.report(now=shadow.cutoff)
        assert report["complete"] and report["uid_days"] == 2

        controller.hset(shadow.key, mapping={one: desktop, two: phone})
        report = await shadow.report(now=shadow.cutoff)
        assert not report["complete"] and report["uid_days"] == 0
        assert all(row["faults"] == ["uid_mismatch"] and not row["applied"] for row in report["sources"])
        for value in (phone, desktop, first["observation_id"], second["observation_id"]):
            assert value not in str(report)

        controller.hset(shadow.key, one, phone)
        controller.hdel(shadow.key, two)
        report = await shadow.report(now=shadow.cutoff)
        assert not report["complete"] and report["uid_days"] == 1
        assert report["sources"][0]["complete"]
        assert report["sources"][1]["faults"] == ["missing_observation"]

        controller.hset(shadow.key, mapping={two: desktop, f"obs:{uuid4()}": phone})
        report = await shadow.report(now=shadow.cutoff)
        assert not report["complete"] and report["uid_days"] == 2
        assert all(row["faults"] == ["unexpected_observation"] for row in report["sources"])

        controller.set(shadow.key, "wrong-type")
        report = await shadow.report(now=shadow.cutoff)
        assert not report["complete"] and report["uid_days"] == 0
        assert all(row["faults"] == ["audit_unavailable"] for row in report["sources"])


@pytest.mark.asyncio
async def test_source_roster_requires_explicit_consistent_zeros(redis_socket):
    url, _ = redis_socket
    now = datetime.now(UTC)
    async with pilot_redis(url) as redis:
        with pytest.raises(ValueError):
            pilot(redis, now.date(), [], sources=[])
        shadow = pilot(redis, now.date(), [], sources=[IOS, MCP], zeros=[MCP])
        report = await shadow.report(now=shadow.cutoff)
        assert not report["complete"]
        assert report["sources"][0]["complete"]
        assert report["sources"][1]["faults"] == ["missing_source"]

        shadow = pilot(redis, now.date(), [], sources=[IOS], zeros=[IOS])
        assert (await shadow.report(now=shadow.cutoff))["complete"]

        shadow = pilot(redis, now.date(), [], sources=[IOS], zeros=[IOS, MCP])
        report = await shadow.report(now=shadow.cutoff)
        assert not report["complete"]
        assert report["sources"][0]["faults"] == ["unexpected_source"]

        marker = fixture_marker(*IOS, now)
        shadow = pilot(redis, now.date(), [marker], sources=[IOS], zeros=[IOS], enabled=True)
        app = create_app(shadow)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
                assert (await post(client, marker)).status_code == 202
                await shadow.queue.join()
        report = await shadow.report(now=shadow.cutoff)
        assert not report["complete"] and report["sources"][0]["applied"] == 1
        assert report["sources"][0]["faults"] == ["inconsistent_zero"]
