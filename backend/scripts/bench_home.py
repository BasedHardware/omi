"""Linux, backend directory, Python 3.11 with openapi-requirements.txt, uvicorn and uvloop.
python -m scripts.bench_home --pages 450 --segments 20  # repeat with --segments 1 --rates 5
Open loop requires three CPUs. Replay seeded Poisson arrivals, 20% Home, alternating
one and two server CPUs. Latency includes dispatch lateness. CPU includes final drain.
taskset -c 0 python -m scripts.bench_home --startup  # repeat with -c 0,1
Without either option, run the original closed loop (--mixed adds health requests).
Fakes inject 40 ms/query, 5 ms/auth and 2 ms/Redis command.
"""

import argparse
import asyncio
import gzip
import logging
import multiprocessing
import math
import os
import random
import time
from itertools import accumulate
from pathlib import Path
from datetime import datetime, timedelta, timezone

import httpx
import uvicorn
import uvloop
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
        flush=True,
    )


async def main():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://local') as client:
        (await client.get('/v1/conversations?limit=50')).raise_for_status()
        print('clients home_n total_rps home_rps home_p50_ms p95_ms p99_ms cpu_pct_2cores lag_p99_ms over10s')
        for mixed in ([False, True] if args.mixed else [False]):
            print('mixed' if mixed else 'Home only', flush=True)
            for concurrency in (1, 5, 10, 15, 20):
                await run(client, concurrency, mixed)


HOME = '/v1/conversations?limit=50'


def pin(cpus):
    # Linux affinity applies to individual threads. Include existing AnyIO and DB pools.
    for tid in os.listdir('/proc/self/task'):
        try:
            os.sched_setaffinity(int(tid), cpus)
        except ProcessLookupError:
            pass


def bootstrap(samples, seed):
    # Circular blocks preserve nearby bursts. Reuse identical indices for the paired CPU ratio.
    rng = random.Random(seed)
    size = len(samples)
    estimates = {p: [] for p in (50, 95, 99)}
    for _ in range(5000):
        starts = rng.choices(range(size), k=math.ceil(size / 10))
        draw = [samples[(j + k) % size] for j in starts for k in range(10)][:size]
        draw.sort()
        for p, values in estimates.items():
            values.append(draw[math.ceil(size * p / 100) - 1])
    return estimates


def interval(values):
    ordered = sorted(values)
    return ordered[124], ordered[4874]


async def drive(port, pages, seed, rates):
    async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}', trust_env=False, timeout=60) as client:

        async def fetch(path, due):
            response = await client.get(path)
            latency = time.monotonic() - due
            response.raise_for_status()
            if path == HOME:
                if len(response.json()) != 50 or response.headers.get('X-Omi-List-Truncated') == 'true':
                    raise RuntimeError('Incomplete Home page')
                return latency

        async def control(path, **params):
            response = await client.post(path, params=params)
            response.raise_for_status()
            return response.json()

        async def measure(n, burn, arrivals, lists):
            await control('/begin', n=n, burn=burn)
            start = time.monotonic()
            pending = []
            for j, offset in enumerate(arrivals):
                due = start + offset
                await asyncio.sleep(max(0, due - time.monotonic()))
                pending.append(asyncio.create_task(fetch(HOME if j in lists else '/small', due)))
            samples = [t for t in await asyncio.gather(*pending) if t is not None]
            return samples, await control('/end')

        # Measure the mixed baseline and correct once under load, then freeze both affinities.
        await fetch(HOME, 0)
        await fetch('/small', 0)
        burn = 0.0
        for spacing in (0.05, 0.2):
            _, pilot = await measure(2, burn, [i * spacing for i in range(100)], range(0, 100, 5))
            mean = pilot['cpu'] / 100
            burn = max(0, burn + (0.093 - mean) / 0.8)
            print(f'pilot_ms={mean*1000:.2f} small_added_ms={burn*1000:.2f}', flush=True)
        print(
            'rps cpus n_home realized_rps cpu_ms_per_req cpu_pct lag99_ms peak_MiB p50_ms[95%] p95_ms[95%] p99_ms[95%] >5_pct >10_pct',
            flush=True,
        )
        count = pages * 5
        for rate in rates:
            for attempt in range(3):
                rng = random.Random(seed + rate + 1000 * attempt)
                arrivals = list(accumulate(rng.expovariate(rate) for _ in range(count)))
                lists = set(rng.sample(range(count), pages))
                tails = {}
                for n in ((2, 1) if rate == 5 else (1, 2)):
                    samples, stats = await measure(n, burn, arrivals, lists)
                    achieved = count / stats['wall']
                    if abs(achieved / rate - 1) > 0.05:
                        print('discard pair', rate, n, achieved, flush=True)
                        break
                    estimates = bootstrap(samples, seed + rate)
                    tails[n] = estimates[99]
                    print(
                        rate,
                        n,
                        len(samples),
                        round(achieved, 3),
                        round(1000 * stats['cpu'] / count, 2),
                        round(100 * stats['cpu'] / stats['wall'] / n, 2),
                        stats['lag'],
                        stats['peak'],
                        *(
                            f'{percentile(samples,p)}[{lo*1000:.1f},{hi*1000:.1f}]'
                            for p, values in estimates.items()
                            for lo, hi in [interval(values)]
                        ),
                        *(round(100 * sum(t > cutoff for t in samples) / pages, 3) for cutoff in (5, 10)),
                        flush=True,
                    )
                else:
                    print('paired p99 ratio 95%', interval([a / b for a, b in zip(tails[1], tails[2])]), flush=True)
                    break
            else:
                raise RuntimeError(f'Unable to sustain {rate} requests/s')


def generator(client_cpu, port, pages, seed, rates):
    pin([client_cpu])
    asyncio.run(drive(port, pages, seed, rates))


async def serve():
    payload = random.Random(args.seed).randbytes(16384)
    budget = 0.0
    lag = []
    start = cpu = 0.0

    @app.get('/small')
    def small():
        # Assumption: a quarter of synthetic CPU is native compression that can release the GIL.
        begin = time.thread_time()
        while time.thread_time() - begin < budget * 0.25:
            gzip.compress(payload, compresslevel=1)
        while time.thread_time() - begin < budget:
            sum(i * i for i in range(500))
        return True

    @app.post('/begin')
    async def begin(n: int, burn: float = 0):
        nonlocal start, cpu, budget
        pin(cores[:n])
        budget = burn
        # Linux clear_refs mode 5 resets only this process's RSS high-water mark.
        Path('/proc/self/clear_refs').write_text('5')
        lag.clear()
        start, cpu = time.monotonic(), time.process_time()

    @app.post('/end')
    async def end():
        status = Path('/proc/self/status').read_text()
        peak = int(status.split('VmHWM:')[1].split()[0]) / 1024
        return dict(
            cpu=time.process_time() - cpu, wall=time.monotonic() - start, lag=percentile(lag, 99), peak=round(peak, 1)
        )

    config = uvicorn.Config(app, host='127.0.0.1', port=0, timeout_keep_alive=60, access_log=False, log_config=None)
    server = uvicorn.Server(config)
    with config.bind_socket() as sock:
        task = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            if task.done():
                await task
                raise RuntimeError('Server failed to start')
            await asyncio.sleep(0.01)
        child = multiprocessing.get_context('spawn').Process(
            target=generator, args=(cores[2], sock.getsockname()[1], args.pages, args.seed, args.rates)
        )
        child.start()
        try:
            while child.is_alive():
                tick = time.monotonic()
                await asyncio.sleep(0.01)
                lag.append(max(0, time.monotonic() - tick - 0.01))
            if child.exitcode:
                raise RuntimeError('Load generator failed')
        finally:
            server.should_exit = True
            await task


async def startup():
    # Linux /proc reports process start ticks since boot, including time suspended.
    launch = int(Path('/proc/self/stat').read_text().rsplit(')', 1)[1].split()[19]) / os.sysconf('SC_CLK_TCK')
    import main as backend

    print('launch_to_import_s', round(time.clock_gettime(time.CLOCK_BOOTTIME) - launch, 3), flush=True)
    offline.relink_imported_service_singletons(*fixtures)
    async with backend.app.router.lifespan_context(backend.app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=backend.app), base_url='http://local') as client:
            (await client.get('/v1/health')).raise_for_status()
            print('launch_to_health_s', round(time.clock_gettime(time.CLOCK_BOOTTIME) - launch, 3), flush=True)


def configure_offline():
    os.environ.clear()
    os.environ['PATH'] = os.defpath
    os.environ['SONIOX_API_KEY'] = 'synthetic'
    logging.disable(logging.CRITICAL)
    offline.configure_hermetic_environment()
    offline._install_import_paths()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--mixed', action='store_true')
    modes.add_argument('--pages', type=int)
    modes.add_argument('--startup', action='store_true')
    parser.add_argument('--rates', type=int, nargs='+', choices=(3, 5, 7), default=(3, 5, 7))
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--seconds', type=float, default=5)
    parser.add_argument('--segments', type=int, default=20)
    args = parser.parse_args()
    cores = sorted(os.sched_getaffinity(0))
    if not args.startup and len(cores) < (3 if args.pages else 2):
        parser.error('Requires two server CPUs and an additional client CPU for --pages')
    if args.seconds <= 0 or args.segments < 0 or (args.pages is not None and args.pages <= 0):
        parser.error('Requires positive seconds and pages and nonnegative segments')
    pin(cores[:2])
    configure_offline()
    with offline.record_and_block_outbound_network() as attempts:
        fixtures = offline.install_hermetic_dependency_patches()
        if args.startup:
            asyncio.run(startup())
            raise SystemExit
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
        if args.pages:
            uvloop.run(serve())
        else:
            asyncio.run(main())
        if attempts:
            raise RuntimeError('Unexpected network attempts')
