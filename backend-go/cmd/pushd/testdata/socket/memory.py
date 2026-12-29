"""Linux peak RSS of a fresh shadow pushd with concurrent maximum-size audio messages."""

import argparse
import asyncio
import json
from pathlib import Path
import struct
import subprocess
from urllib.request import urlopen

from websockets.legacy.client import connect


def kib(pid, field):
    for line in Path(f'/proc/{pid}/status').read_text().splitlines():
        if line.startswith(field + ':'):
            return int(line.split()[1])
    raise RuntimeError(field)


async def measure(binary, mib, count, limit_mib):
    env = {'PUSHD_ADDR': '127.0.0.1:0'}
    if mib == 4:
        env['PUSHD_MAX_FRAME_BYTES'] = str(mib << 20)
    with subprocess.Popen([binary], env=env, stdout=subprocess.PIPE) as server:
        try:
            for line in server.stdout:
                info = json.loads(line)
                if info['msg'] == 'pushd serving':
                    break
            else:
                raise RuntimeError('server failed to start')
            addr = info['addr']
            baseline = kib(server.pid, 'VmRSS')
            barrier = asyncio.Barrier(count)
            block = bytes(65536)

            async def fragments(ws_for_peer):
                yield struct.pack('<Id', 101, 0) + block[12:]
                for _ in range(mib * 16 - 1):
                    yield block
                # A control Pong confirms the reader consumed this socket's
                # entire payload. Withhold the final empty continuation until
                # all sockets hold the full message simultaneously.
                await (await ws_for_peer.ping())
                await barrier.wait()

            async def peer(index):
                url = f'ws://{addr}/v1/trigger/listen?uid=peer{index}&sample_rate=16000'
                async with connect(url, compression=None, ping_interval=None) as ws:
                    await ws.send(fragments(ws))
                    await (await ws.ping())

            async with asyncio.timeout(240):
                await asyncio.gather(*(peer(i) for i in range(count)))
            with urlopen(f'http://{addr}/metrics', timeout=5) as response:
                metrics = response.read().decode().splitlines()
            key = 'omi_pushd_frames_total{opcode="101"}'
            received = next(float(line.split()[1]) for line in metrics if line.startswith(key))
            if received != count:
                raise RuntimeError(f'{received}/{count} audio messages')
            peak = kib(server.pid, 'VmHWM')
            print(f'{mib} MiB x {count}: baseline {baseline} KiB, peak {peak} KiB, '
                  f'{(peak - baseline) / count:.1f} KiB/session above baseline', flush=True)
            if peak > limit_mib * 1024:
                raise SystemExit(f'peak RSS {peak} KiB exceeds {limit_mib} MiB limit')
        finally:
            if server.poll() is None:
                server.terminate()
                server.wait(timeout=15)
        if server.returncode:
            raise RuntimeError(server.returncode)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary')
    parser.add_argument('--limit-mib', type=int, required=True, help='maximum total server peak RSS per run')
    parser.add_argument('--message-mib', type=int, choices=(4, 16))
    parser.add_argument('--sessions', type=int)
    args = parser.parse_args()
    if args.limit_mib <= 0 or (args.sessions is not None and args.sessions <= 0):
        parser.error('limit and session count must be positive')
    for size in (4, 16) if args.message_mib is None else (args.message_mib,):
        for sessions in (1, 200) if args.sessions is None else (args.sessions,):
            asyncio.run(measure(args.binary, size, sessions, args.limit_mib))
