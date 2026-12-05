"""Synthetic write traffic for proving the CDC copy in dev. Refuses any prod database.

    python -m scripts.firestore_migration.cdc.loadgen --db based-hardware-dev/cdc-test-src \
        --rate 200 --seconds 600 --threads 32

The mix exercises what the copy must preserve and the races it must survive:
creates in nested subcollections, rapid updates to a small hot set (concurrent
events on one path), deletes, multi-document atomic commits, documents near the
1 MiB limit, and every Firestore value type, including NaN, -0.0, +/-inf, int64
extremes, nanosecond timestamps, bytes, geopoints, references and deep maps.
"""

from __future__ import annotations

import argparse
import math
import os
import random
import threading
import time
import uuid
from collections import Counter
from typing import Any, Optional

from .paths import Database, parse_database

PROD_PROJECTS = frozenset({'based-hardware'})
HOT_DOCS = 50


def guard(db: Database) -> None:
    if db.project in PROD_PROJECTS or not db.database.startswith('cdc-test'):
        raise SystemExit(f'loadgen only writes to dev databases named cdc-test*; refusing {db}')


class ValueFactory:
    def __init__(self, db: Database, rng: random.Random) -> None:
        from google.cloud.firestore_v1.types import document

        self.Value = document.Value.pb()
        self.db = db
        self.rng = rng

    def scalar(self, kind: Optional[str] = None) -> Any:
        r = self.rng
        v = self.Value()
        kind = kind or r.choice(
            ['null', 'bool', 'int', 'int_edge', 'double', 'double_edge', 'ts', 'str', 'bytes', 'geo', 'ref']
        )
        if kind == 'null':
            v.null_value = 0
        elif kind == 'bool':
            v.boolean_value = r.random() < 0.5
        elif kind == 'int':
            v.integer_value = r.randint(-(10**6), 10**6)
        elif kind == 'int_edge':
            v.integer_value = r.choice([2**63 - 1, -(2**63), 0, 1, -1, 2**53 + 1])
        elif kind == 'double':
            v.double_value = r.uniform(-1e6, 1e6)
        elif kind == 'double_edge':
            v.double_value = r.choice([math.nan, -0.0, math.inf, -math.inf, 5e-324, 1.7976931348623157e308, 1.0])
        elif kind == 'ts':
            v.timestamp_value.seconds = r.randint(0, 2**33)
            v.timestamp_value.nanos = r.randint(0, 999_999) * 1000  # Firestore stores microseconds
        elif kind == 'str':
            v.string_value = r.choice(['', 'plain', 'ünïcødé ✓ 漢字 🎧', 'x' * r.randint(1, 300)])
        elif kind == 'bytes':
            v.bytes_value = bytes(r.getrandbits(8) for _ in range(r.randint(0, 64)))
        elif kind == 'geo':
            v.geo_point_value.latitude = r.uniform(-90, 90)
            v.geo_point_value.longitude = r.uniform(-180, 180)
        elif kind == 'ref':
            v.reference_value = f'{self.db.documents_root}/cdc_load_users/u{r.randint(0, 99)}'
        return v

    def any(self, depth: int = 0) -> Any:
        r = self.rng
        roll = r.random()
        if depth < 3 and roll < 0.12:
            v = self.Value()
            v.map_value.SetInParent()  # an empty map is still a map
            for i in range(r.randint(0, 5)):
                v.map_value.fields[r.choice(['k', 'key.with.dots', 'ключ', '`tick`', f'f{i}'])].CopyFrom(
                    self.any(depth + 1)
                )
            return v
        if depth < 3 and roll < 0.22:
            v = self.Value()
            v.array_value.SetInParent()
            for _ in range(r.randint(0, 5)):
                item = self.any(depth + 1)
                if item.WhichOneof('value_type') == 'array_value':
                    continue  # arrays cannot directly contain arrays
                v.array_value.values.append(item)
            return v
        return self.scalar()

    def fields(self, n: int, filler_bytes: int = 0) -> dict[str, Any]:
        out = {f'f{i}': self.any() for i in range(n)}
        out['seq'] = self.scalar('int')
        out['wall'] = self.Value(
            timestamp_value={'seconds': int(time.time()), 'nanos': int((time.time() % 1) * 1e6) * 1000}
        )
        if filler_bytes:
            out['blob'] = self.Value(bytes_value=random.randbytes(filler_bytes))
        return out


class LoadGen:
    def __init__(
        self,
        db: Database,
        rate: float,
        seconds: float,
        threads: int,
        seed: int,
        hot_docs: int = HOT_DOCS,
        big_share: float = 0.05,
    ) -> None:
        from google.cloud.firestore_v1.services.firestore import FirestoreClient
        from google.cloud.firestore_v1.types import firestore, write

        guard(db)
        self.db = db
        self.rate = rate
        self.seconds = seconds
        self.threads = threads
        self.seed = seed
        self.hot_docs = hot_docs
        self.big_share = big_share
        self.client = FirestoreClient()
        self.Write = write.Write.pb()
        self.CommitRequest = firestore.CommitRequest
        self.stats: Counter[str] = Counter()
        self.lock = threading.Lock()
        self.created: list[str] = []

    def _commit(self, writes: list[Any]) -> None:
        req = self.CommitRequest.pb()(database=self.db.name)
        req.writes.extend(writes)
        self.client.commit(request=self.CommitRequest.wrap(req), timeout=60)

    def _upsert(self, path: str, fields: dict[str, Any]) -> Any:
        w = self.Write()
        w.update.name = self.db.document_name(path)
        for k, v in fields.items():
            w.update.fields[k].CopyFrom(v)
        return w

    def one(self, rng: random.Random, vf: ValueFactory) -> str:
        roll = rng.random()
        if roll < 0.40:
            path = f'cdc_load/hot/items/h{rng.randrange(self.hot_docs)}'
            self._commit([self._upsert(path, vf.fields(rng.randint(1, 6)))])
            return 'hot_update'
        if roll < 0.70:
            user = f'u{rng.randrange(100)}'
            path = f'cdc_load_users/{user}/convos/{uuid.uuid4().hex}'
            writes = [self._upsert(path, vf.fields(rng.randint(3, 12)))]
            if rng.random() < 0.3:
                writes.append(self._upsert(f'{path}/segments/{uuid.uuid4().hex[:8]}', vf.fields(4)))
            self._commit(writes)
            with self.lock:
                self.created.append(path)
            return 'create'
        if roll < 0.80:
            with self.lock:
                path = self.created.pop(rng.randrange(len(self.created))) if self.created else None
            if path is None:
                return 'skip'
            w = self.Write()
            w.delete = self.db.document_name(path)
            self._commit([w])
            return 'delete'
        if roll < 0.80 + self.big_share:
            path = f'cdc_load_big/b{rng.randrange(20)}'
            self._commit([self._upsert(path, vf.fields(3, filler_bytes=rng.randint(100_000, 1_000_000)))])
            return 'big'
        paths = [f'cdc_load/txn/items/t{rng.randrange(self.hot_docs)}' for _ in range(3)]
        self._commit([self._upsert(p, vf.fields(3)) for p in dict.fromkeys(paths)])
        return 'multi_doc_commit'

    def run(self) -> Counter[str]:
        deadline = time.monotonic() + self.seconds
        per_thread_interval = self.threads / self.rate if self.rate > 0 else 0.0

        def worker(index: int) -> None:
            rng = random.Random(self.seed * 1000 + index)
            vf = ValueFactory(self.db, rng)
            next_at = time.monotonic() + rng.random() * per_thread_interval
            while time.monotonic() < deadline:
                delay = next_at - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
                next_at += per_thread_interval
                try:
                    kind = self.one(rng, vf)
                except Exception as exc:  # noqa: BLE001 - counted, load keeps going
                    kind = f'error:{type(exc).__name__}'
                with self.lock:
                    self.stats[kind] += 1

        started = time.monotonic()
        threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(self.threads)]
        for t in threads:
            t.start()
        while any(t.is_alive() for t in threads):
            time.sleep(10)
            with self.lock:
                done = sum(v for k, v in self.stats.items() if not k.startswith('error') and k != 'skip')
            print(
                f'loadgen t={time.monotonic() - started:.0f}s ops={done} rate={done / (time.monotonic() - started):.1f}/s {dict(self.stats)}',
                flush=True,
            )
        return self.stats


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--db', required=True, help='project/database (must be a dev cdc-test* database)')
    p.add_argument('--rate', type=float, default=100.0, help='commits per second, all threads')
    p.add_argument('--seconds', type=float, default=300.0)
    p.add_argument('--threads', type=int, default=16)
    p.add_argument('--seed', type=int, default=1 + int(os.environ.get('CLOUD_RUN_TASK_INDEX', '0')))
    p.add_argument('--hot-docs', type=int, default=HOT_DOCS, help='size of the rapidly updated set')
    p.add_argument('--big-share', type=float, default=0.05, help='share of commits writing 0.1-1 MB documents')
    args = p.parse_args(argv)
    stats = LoadGen(
        parse_database(args.db), args.rate, args.seconds, args.threads, args.seed, args.hot_docs, args.big_share
    ).run()
    print(f'loadgen done: {dict(stats)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
