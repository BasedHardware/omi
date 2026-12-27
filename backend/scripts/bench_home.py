"""From backend with openapi-requirements.txt installed on Linux:
python -m scripts.bench_home [--mixed] [--seconds 5] [--segments 20]
Closed loop, one process including ASGI client and in-memory fakes. --mixed repeats with alternating
Home and health. Inject 40 ms/query, 5 ms/auth and 2 ms/Redis command. Compare identical fixtures, not fleet capacity.
"""

import argparse
import asyncio
import logging
import math
import os
import time
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI

from scripts import export_openapi as offline


def percentile(samples, p):
    return round(1000 * sorted(samples)[math.ceil(p * len(samples) / 100) - 1], 2)


async def run(client, concurrency, mixed):
    home, lag = [], []
    start = time.monotonic()
    cpu = time.process_time()
    count = 0

    async def worker():
        nonlocal count
        while time.monotonic() - start < args.seconds:
            health = mixed and count % 2
            count += 1
            before = time.monotonic()
            response = await client.get('/v1/health' if health else '/v1/conversations?limit=50')
            elapsed = time.monotonic() - before
            response.raise_for_status()
            if not health:
                if len(response.json()) != 50 or response.headers.get('X-Omi-List-Truncated') == 'true':
                    raise RuntimeError('Incomplete Home page')
                home.append(elapsed)

    async def monitor():
        while True:
            tick = time.monotonic()
            await asyncio.sleep(0.01)
            lag.append(max(0, time.monotonic() - tick - 0.01))

    probe = asyncio.create_task(monitor())
    try:
        await asyncio.gather(*(worker() for _ in range(concurrency)))
    finally:
        probe.cancel()
    wall = time.monotonic() - start
    used = 50 * (time.process_time() - cpu) / wall
    print(
        concurrency,
        len(home),
        round(count / wall, 2),
        round(len(home) / wall, 2),
        *(percentile(home, p) for p in (50, 95, 99)),
        round(used, 1),
        percentile(lag, 99) if lag else '-',
        sum(t > 10 for t in home),
        flush=True
    )


async def main():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://local') as client:
        (await client.get('/v1/conversations?limit=50')).raise_for_status()
        print('clients home_n total_rps home_rps home_p50_ms p95_ms p99_ms cpu_pct_2cores lag_p99_ms over10s')
        for mixed in ([False, True] if args.mixed else [False]):
            print('mixed' if mixed else 'Home only', flush=True)
            for concurrency in (1, 5, 10, 15, 20):
                await run(client, concurrency, mixed)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mixed', action='store_true')
    parser.add_argument('--seconds', type=float, default=5)
    parser.add_argument('--segments', type=int, default=20)
    args = parser.parse_args()
    cores = sorted(os.sched_getaffinity(0))[:2]
    if len(cores) != 2 or args.seconds <= 0 or args.segments < 0:
        parser.error('Requires two CPUs, positive seconds and nonnegative segments')
    os.sched_setaffinity(0, cores)
    logging.disable(logging.CRITICAL)
    offline.configure_hermetic_environment()
    offline._install_import_paths()
    with offline.record_and_block_outbound_network() as attempts:
        fixtures = offline.install_hermetic_dependency_patches()
        from fakes.firestore import FakeQuery
        from routers import conversations, other

        offline.relink_imported_service_singletons(*fixtures)
        db, cache = fixtures[:2]
        cache.set('session', 'fixture')
        rows = db.collection('users').document('fixture').collection('conversations')
        for i in range(50):
            stamp = datetime.now(timezone.utc) - timedelta(minutes=i)
            rows.document(str(i)).set(
                dict(
                    id=str(i),
                    created_at=stamp,
                    started_at=stamp,
                    finished_at=stamp + timedelta(seconds=30),
                    status='completed',
                    discarded=False,
                    structured={'title': 'Sample'},
                    data_protection_level='standard',
                    transcript_segments=[
                        dict(id=str(j), speaker_id=0, is_user=True, start=j, end=j + 1, text='Example sentence. ' * 5)
                        for j in range(args.segments)
                    ],
                )
            )

        stream = FakeQuery.stream

        def delayed(self, *a, **kw):
            time.sleep(0.04)
            yield from stream(self, *a, **kw)

        command = cache.execute_command

        def delayed_command(*a, **kw):
            time.sleep(0.002)
            return command(*a, **kw)

        def authenticate():
            time.sleep(0.005)
            return cache.get('session').decode()

        cache.execute_command = delayed_command

        FakeQuery.stream = delayed
        app = FastAPI()
        app.include_router(conversations.router)
        app.include_router(other.router)
        app.dependency_overrides[conversations.auth.get_current_user_uid] = authenticate
        asyncio.run(main())
        if attempts:
            raise RuntimeError('Unexpected network attempts')
