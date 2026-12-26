"""From backend-go with FastAPI, httpx and cached Go modules:
    python tools/replay/pusher.py --python-only
    python tools/replay/pusher.py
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

from verify import require

GO = Path(__file__).resolve().parents[2]
BACKEND = GO.parent / 'backend'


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
    namespace = dict(app=app, ReadinessGate=gate, Request=Request, Response=Response, JSONResponse=JSONResponse)
    exec(compile(tree, str(source), 'exec'), namespace)
    rows = []
    for name, method, path, peer in steps:
        transport = httpx.ASGITransport(app=app, client=(peer, 1234) if peer else None)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            response = await client.request(method, path)
        rows.append(dict(name=name, status=response.status_code, body=response.text, draining=not gate.is_serving()))
    return rows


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
    args = parser.parse_args()
    steps = json.loads((GO / 'cmd/pushd/testdata/routes.json').read_text())
    rows = asyncio.run(observe(steps))
    compare(rows, asyncio.run(observe(steps)))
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
