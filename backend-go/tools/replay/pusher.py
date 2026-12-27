"""From backend-go with FastAPI, httpx and cached Go modules:
    PYTHONPATH=.:../backend ../backend/.venv/bin/python tools/replay/pusher.py --python-only
    PYTHONPATH=.:../backend ../backend/.venv/bin/python tools/replay/pusher.py
"""

import argparse
import ast
import asyncio
import json
import os
from pathlib import Path
import runpy
import subprocess

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
import httpx

GO = Path(__file__).resolve().parents[2]
BACKEND = GO.parent / 'backend'


def require(condition, detail):
    if not condition:
        raise SystemExit(str(detail))


async def observe(steps):
    # Importing pusher.main initializes Firebase. Compile only its route definitions,
    # including their decorators, against a fresh gate and an in-memory ASGI app.
    gate = runpy.run_path(str(BACKEND / 'utils/readiness.py'))['ReadinessGate']
    gate._export_drain_gauges = lambda: None
    app = FastAPI()
    source = BACKEND / 'pusher/main.py'
    tree = ast.parse(source.read_text(), filename=str(source))
    tree.body = [
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name in {'health_check', 'ready', 'drain'}
    ]
    require(len(tree.body) == 3, 'expected health_check, ready and drain in pusher/main.py')
    from utils.ws_drain import PUSHER_DRAIN

    PUSHER_DRAIN.reset_for_test()
    PUSHER_DRAIN._sleep = lambda _: asyncio.sleep(0)
    namespace = dict(asyncio=asyncio, PUSHER_DRAIN=PUSHER_DRAIN, app=app, ReadinessGate=gate, Request=Request, Response=Response, JSONResponse=JSONResponse)
    exec(compile(tree, str(source), 'exec'), namespace)
    rows = []
    for name, method, path, peer in steps:
        transport = httpx.ASGITransport(app=app, client=(peer, 1234) if peer else None)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            response = await client.request(method, path)
        rows.append(dict(name=name, status=response.status_code, body=response.text,
                         media=response.headers.get('content-type', ''), length=int(response.headers['content-length']),
                         draining=not gate.is_serving()))
    return rows


async def scrapes():
    from unittest.mock import patch
    from routers import metrics

    app = FastAPI()
    app.include_router(metrics.router)
    rows = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        headers = [None, '', 'Basic trace', 'Bearer', 'Bearer wrong', 'Bearer  trace', 'Bearer trace',
                   'bEaReR trace', 'Bearer trace ', 'Bearer\ttrace']
        for secret, token in [*(('trace', h) for h in headers), ('', 'Bearer trace')]:
            with patch.dict(os.environ, METRICS_SECRET=secret):
                response = await client.get('/metrics', headers={} if token is None else {'Authorization': token})
            rows.append(dict(secret=secret, header=token, status=response.status_code,
                             media=response.headers['content-type'],
                             body=response.text if response.status_code != 200 else ''))
    return rows


async def schedule():
    from utils.ws_drain import PUSHER_DRAIN

    samples = [0.99, 0, 0.5]
    draws = iter(samples)
    elapsed = 0
    times = []

    async def advance(seconds):
        nonlocal elapsed
        elapsed += seconds

    async def close():
        times.append(round(elapsed * 1000))

    os.environ.pop(PUSHER_DRAIN.jitter_env, None)
    PUSHER_DRAIN.reset_for_test()
    PUSHER_DRAIN._sleep = advance
    PUSHER_DRAIN._uniform = lambda low, high: low + (high - low) * next(draws)
    for _ in samples:
        PUSHER_DRAIN.register(close)
    await PUSHER_DRAIN.begin()
    return dict(samples=samples, milliseconds=times)


def compare(reference, actual):
    require(len(reference) == len(actual), 'incomplete or duplicate trace')
    for left, right in zip(reference, actual):
        for field in left:
            a, b = left[field], right[field]
            if field == 'body' and a and b:
                a, b = (json.dumps(json.loads(body), sort_keys=True) for body in (a, b))
            require(a == b, f"{left['name']}/{field}: Python {a!r}, Go {b!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python-only', action='store_true')
    parser.add_argument('--record', action='store_true')
    args = parser.parse_args()
    steps = json.loads((GO / 'cmd/pushd/testdata/routes.json').read_text())
    rows = asyncio.run(observe(steps))
    compare(rows, asyncio.run(observe(steps)))
    if args.record:
        from parity.port_goldens.snapshot import compact

        (GO / 'cmd/pushd/testdata/scrapes.json').write_bytes(compact(asyncio.run(scrapes())) + b'\n')
        (GO / 'cmd/pushd/testdata/drain.json').write_bytes(compact(asyncio.run(schedule())) + b'\n')
        (GO / 'cmd/pushd/testdata/routes_python.json').write_bytes(compact(rows) + b'\n')
    mutant = [dict(row) for row in rows]
    retry = next(row for row in mutant if row['name'] == 'retry')
    retry['draining'] = not retry['draining']
    try:
        compare(rows, mutant)
    except SystemExit as error:
        require(str(error).startswith('retry/draining:'), error)
        print('Detected deliberate mismatch:', error)
    else:
        raise SystemExit('missed retry state change')
    if args.python_only:
        print(json.dumps(rows, indent=2))
        return
    result = subprocess.run(
        ['go', 'test', '-count=1', '-v', '-run', '^TestPusherRouteReplay$', './cmd/pushd'],
        cwd=GO,
        env=dict(os.environ, GOPROXY='off', GOTOOLCHAIN='local', GOWORK='off'),
        text=True,
        stdout=subprocess.PIPE,
    )
    require(result.returncode == 0, result.stdout or 'go test failed')
    compare(rows, [json.loads(line.partition('PUSHER ')[2]) for line in result.stdout.splitlines() if 'PUSHER ' in line])
    print(f'{len(rows)} pusher steps matched')


if __name__ == '__main__':
    main()
