"""Replay the isolated synthetic ingress against a disposable Redis server."""

import asyncio
import shutil
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
from redis import Redis
from redis.asyncio import Redis as AsyncRedis

from testing.activity_shadow import QUEUE_DEPTH, ExpectedMarker, SyntheticShadow, create_app, pilot_redis

RedisFixture = tuple[AsyncRedis, Redis]


@pytest.fixture
async def redis_socket():
    if not shutil.which("redis-server"):
        pytest.skip("requires the local redis-server executable")
    async with pilot_redis() as client:
        socket = Path(client.connection_pool.connection_kwargs["path"])
        with Redis(unix_socket_path=str(socket)) as controller:
            assert controller.ping()
            yield client, controller
    assert not socket.parent.exists()


def fixture_marker(platform: str, source: str, occurred_at: datetime):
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


def pilot(
    redis: AsyncRedis,
    day: date,
    markers: list[dict[str, str]],
    *,
    sources: Iterable[tuple[str, str]],
    zeros: Iterable[tuple[str, str]] = (),
    enabled: bool = False,
):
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


async def post(client: httpx.AsyncClient, marker: dict[str, str], token: str = "phone"):
    return await client.post("/synthetic-activity", json=marker, headers={"Authorization": f"Bearer {token}"})


@pytest.mark.asyncio
async def test_duplicate_and_second_device_count_one_user_and_late_input_invalidates(redis_socket: RedisFixture):
    redis, _ = redis_socket
    now = datetime.now(UTC)
    received_at = now
    phone = fixture_marker("ios", "saved_capture", now)
    desktop = fixture_marker("macos", "foreground", now)
    shadow = pilot(redis, now.date(), [phone, desktop], sources=[IOS, MAC, MCP], zeros=[MCP], enabled=True)
    app = create_app(shadow, clock=lambda: received_at)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
            assert (await post(client, phone, "invalid")).status_code == 401
            assert (await post(client, phone)).status_code == 202
            await shadow.queue.join()
            await asyncio.sleep(1.05)
            assert (await post(client, phone)).status_code == 202
            await shadow.queue.join()
            assert shadow.attempts == 1
            await asyncio.sleep(1.05)
            assert (await post(client, desktop, "desktop")).status_code == 202
            await shadow.queue.join()
            assert not (await shadow.report(now=shadow.cutoff))["complete"]
            received_at = shadow.cutoff
    report = shadow.shutdown_report
    assert report is not None and report["complete"]
    assert report["uid_days"] == 1
    assert all(row["complete"] for row in report["sources"])
    assert report["sources"][0]["expected"] == 0
    assert not (await shadow.report(now=shadow.cutoff - timedelta(seconds=1)))["complete"]
    received_at = shadow.cutoff + timedelta(seconds=1)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
        assert (await post(client, phone)).status_code == 202
    assert shadow.attempts == 2
    late = await shadow.report(now=shadow.cutoff)
    ios = next(row for row in late["sources"] if row["platform"] == "ios")
    assert not ios["complete"] and "late" in ios["faults"]
    assert ios["max_lag_seconds"] == (received_at - now).total_seconds()
    assert 0 < await redis.ttl(shadow.key) <= 4 * 86_400


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["rate_cap", "redis_failure", "disabled"])
async def test_failure_keeps_ingress_success_and_marks_source_incomplete(redis_socket: RedisFixture, failure: str):
    redis, controller = redis_socket
    now = datetime.now(UTC)
    first = fixture_marker("android", "foreground", now)
    second = fixture_marker("android", "foreground", now)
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
async def test_disable_drains_pending_ingress_without_redis_attempts(redis_socket: RedisFixture):
    redis, _ = redis_socket
    now = datetime.now(UTC)
    marker = fixture_marker("ios", "saved_capture", now)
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
async def test_queue_overflow_disables_writer_and_accounts_for_all_pending_markers(redis_socket: RedisFixture):
    redis, _ = redis_socket
    now = datetime.now(UTC)
    markers = [fixture_marker("ios", "saved_capture", now) for _ in range(QUEUE_DEPTH + 1)]
    shadow = pilot(redis, now.date(), markers, sources=[IOS], enabled=True)
    app = create_app(shadow)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
        for marker in markers:
            assert (await post(client, marker)).status_code == 202
    async with app.router.lifespan_context(app):
        await asyncio.wait_for(shadow.queue.join(), timeout=1)
    assert not shadow.enabled
    assert shadow.attempts == 0
    ios = (await shadow.report(now=shadow.cutoff))["sources"][0]
    assert ios["faults"] == ["disabled", "queue_full"]
    assert not ios["complete"]


@pytest.mark.asyncio
async def test_audit_verifies_each_authenticated_user_without_exposing_identifiers(redis_socket: RedisFixture):
    redis, controller = redis_socket
    now = datetime.now(UTC)
    first = fixture_marker(*IOS, now)
    second = fixture_marker(*MAC, now)
    phone, desktop = "synthetic-first", "synthetic-second"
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


async def stopped_report(shadow: SyntheticShadow):
    app = create_app(shadow, clock=lambda: shadow.cutoff)
    async with app.router.lifespan_context(app):
        pass
    assert shadow.shutdown_report is not None
    return shadow.shutdown_report


@pytest.mark.asyncio
async def test_source_roster_requires_explicit_consistent_zeros(redis_socket: RedisFixture):
    redis, _ = redis_socket
    now = datetime.now(UTC)
    with pytest.raises(ValueError):
        pilot(redis, now.date(), [], sources=[])
    shadow = pilot(redis, now.date(), [], sources=[IOS, MCP], zeros=[MCP])
    report = await stopped_report(shadow)
    assert not report["complete"]
    assert report["sources"][0]["complete"]
    assert report["sources"][1]["faults"] == ["missing_source"]

    shadow = pilot(redis, now.date(), [], sources=[IOS], zeros=[IOS])
    assert (await stopped_report(shadow))["complete"]

    shadow = pilot(redis, now.date(), [], sources=[IOS], zeros=[IOS, MCP])
    report = await stopped_report(shadow)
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


@pytest.mark.parametrize(
    "target", [None, "redis://localhost/15", "redis://pilot.invalid/0", "unix:///tmp/redis.sock", AsyncRedis()]
)
def test_unowned_targets_never_connect(target: Any):
    with patch("asyncio.open_connection") as tcp, patch("asyncio.open_unix_connection") as unix, patch(
        "asyncio.create_subprocess_exec"
    ) as spawn:
        with pytest.raises(ValueError, match="test-owned"):
            pilot(target, datetime.now(UTC).date(), [], sources=[IOS], enabled=True)
        with pytest.raises(TypeError):
            pilot_redis(target)  # pyright: ignore[reportCallIssue]  # exercise removed URL API
        tcp.assert_not_called()
        unix.assert_not_called()
        spawn.assert_not_called()


@pytest.mark.asyncio
async def test_shutdown_drains_before_receipt(redis_socket: RedisFixture):
    redis, _ = redis_socket
    now = datetime.now(UTC)
    marker = fixture_marker(*IOS, now)
    shadow = pilot(redis, now.date(), [marker], sources=[IOS], enabled=True)
    app = create_app(shadow, clock=lambda: now)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
            assert (await post(client, marker)).status_code == 202
            assert shadow.queue.qsize() == 1
    assert not shadow.enabled and shadow.queue.empty() and shadow.attempts == 0
    assert shadow.shutdown_report is not None
    assert shadow.shutdown_report["sources"][0]["faults"] == ["disabled"]
    assert not shadow.shutdown_report["complete"]


@pytest.mark.asyncio
async def test_restart_cannot_certify_previous_hash(redis_socket: RedisFixture):
    redis, _ = redis_socket
    now = datetime.now(UTC)
    marker = fixture_marker(*IOS, now)
    first = pilot(redis, now.date(), [marker], sources=[IOS], enabled=True)
    app = create_app(first, clock=lambda: now)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
            assert (await post(client, marker)).status_code == 202
            await first.queue.join()
    assert (await first.report(now=first.cutoff))["complete"]
    restarted = pilot(redis, now.date(), [marker], sources=[IOS], enabled=True)
    restarted.key = first.key
    report = await stopped_report(restarted)
    assert not report["complete"] and report["uid_days"] == 0
    assert report["sources"][0]["applied"] == 0


@pytest.mark.asyncio
async def test_shutdown_waits_for_inflight_write(redis_socket: RedisFixture):
    redis, _ = redis_socket
    now = datetime.now(UTC)
    marker = fixture_marker(*IOS, now)
    shadow = pilot(redis, now.date(), [marker], sources=[IOS], enabled=True)
    received_at = now
    app = create_app(shadow, clock=lambda: received_at)
    started = asyncio.Event()
    execute = redis.execute_command

    async def hold_write(command: str, *args: Any, **kwargs: Any) -> Any:
        if command == "EVAL":
            started.set()
            while shadow.enabled:
                await asyncio.sleep(0)
            assert shadow.shutdown_report is None
        return await execute(command, *args, **kwargs)

    with patch.object(redis, "execute_command", side_effect=hold_write):
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://pilot") as client:
                assert (await post(client, marker)).status_code == 202
                await asyncio.wait_for(started.wait(), timeout=1)
                received_at = shadow.cutoff
    assert shadow.shutdown_report is not None
    assert shadow.shutdown_report["complete"] and shadow.shutdown_report["uid_days"] == 1
    assert not shadow.enabled and shadow.attempts == 1


@pytest.mark.asyncio
async def test_failed_startup_never_connects():
    with patch("asyncio.create_subprocess_exec") as spawn, patch("asyncio.open_connection") as tcp, patch(
        "asyncio.open_unix_connection"
    ) as unix:
        spawn.return_value.returncode = 1
        with pytest.raises(RuntimeError, match="exited during startup"):
            async with pilot_redis():
                pytest.fail("unexpected client")
        tcp.assert_not_called()
        unix.assert_not_called()
        assert not Path(spawn.call_args.kwargs["cwd"]).exists()
