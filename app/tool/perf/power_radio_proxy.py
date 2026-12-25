#!/usr/bin/env python3
"""Loopback-only TCP measurement relay for the radio-tail model.

Listens on 127.0.0.1 and relays to a loopback upstream (a local backend or
fixture server), writing one JSONL event per socket read:
    {"t": <seconds since start>, "conn": N, "tx_bytes": B}   # client -> upstream
    {"t": ..., "conn": N, "rx_bytes": B}                     # upstream -> client
HTTP and WebSocket traffic both pass through unchanged because it relays bytes,
not requests. Refuses any non-loopback listen or upstream address so it can never
touch production hosts. `--sink` accepts and discards without an upstream.
"""
import argparse
import ipaddress
import json
from pathlib import Path
import selectors
import socket
import threading
import time

CHUNK = 65536


def loopback(host):
    """True only when every address `host` resolves to is loopback."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    return bool(infos) and all(ipaddress.ip_address(info[4][0].split('%')[0]).is_loopback for info in infos)


class EventLog:
    def __init__(self, stream, clock=time.monotonic):
        self._stream, self._clock, self._start = stream, clock, clock()
        self._lock = threading.Lock()
        self.count = 0

    def record(self, conn, direction, size):
        event = {'t': round(self._clock() - self._start, 6), 'conn': conn, direction: size}
        with self._lock:
            self._stream.write(json.dumps(event, sort_keys=True) + '\n')
            self._stream.flush()
            self.count += 1


def relay(client, upstream, conn, log):
    selector = selectors.DefaultSelector()
    peers = {client: (upstream, 'tx_bytes'), upstream: (client, 'rx_bytes')} if upstream else {client: (None, 'tx_bytes')}
    for sock in peers:
        selector.register(sock, selectors.EVENT_READ)
    try:
        while peers:
            for key, _ in selector.select(timeout=60):
                sock = key.fileobj
                data = sock.recv(CHUNK)
                if not data:
                    return
                target, direction = peers[sock]
                log.record(conn, direction, len(data))
                if target is not None:
                    target.sendall(data)
    except OSError:
        return
    finally:
        selector.close()
        for sock in (client, upstream):
            if sock is not None:
                sock.close()


def serve(listen_port, upstream_host, upstream_port, log, ready=None, stop=None, listen_host='127.0.0.1'):
    if not loopback(listen_host):
        raise ValueError(f'refusing non-loopback listen address {listen_host}')
    if upstream_host is not None and not loopback(upstream_host):
        raise ValueError(f'refusing non-loopback upstream {upstream_host}; this relay never touches remote hosts')
    server = socket.create_server((listen_host, listen_port))
    server.settimeout(0.2)
    if ready is not None:
        ready(server.getsockname()[1])
    conn = 0
    try:
        while stop is None or not stop.is_set():
            try:
                client, _ = server.accept()
            except socket.timeout:
                continue
            conn += 1
            upstream = socket.create_connection((upstream_host, upstream_port)) if upstream_host else None
            threading.Thread(target=relay, args=(client, upstream, conn, log), daemon=True).start()
    finally:
        server.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--listen-port', type=int, required=True)
    parser.add_argument('--upstream', help='loopback HOST:PORT to relay to')
    parser.add_argument('--sink', action='store_true', help='accept and discard; no upstream')
    parser.add_argument('--log', required=True, help='JSONL event log path (appended)')
    parser.add_argument('--duration', type=float, help='stop after this many seconds')
    parser.add_argument('--clock-file', type=Path, help='write the event log origin in Unix seconds at bind')
    args = parser.parse_args(argv)
    if bool(args.upstream) == args.sink:
        parser.error('pass exactly one of --upstream or --sink')
    host, port = (args.upstream.rsplit(':', 1) + [None])[:2] if args.upstream else (None, None)
    stop = threading.Event()
    if args.duration:
        timer = threading.Timer(args.duration, stop.set)
        timer.daemon = True
        timer.start()
    with open(args.log, 'w' if args.clock_file else 'a', encoding='utf-8') as stream:
        log = EventLog(stream)

        def ready(bound):
            if args.clock_file:
                epoch = time.time() - (time.monotonic() - log._start)
                args.clock_file.write_text(json.dumps({'epoch': epoch, 'port': bound}) + '\n')
            print(f'power radio proxy listening on 127.0.0.1:{bound}', flush=True)

        try:
            serve(args.listen_port, host, int(port) if port else None, log, stop=stop, ready=ready)
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except ValueError as error:
        raise SystemExit(f'power radio proxy: {error}')
