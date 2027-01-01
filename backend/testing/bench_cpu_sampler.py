"""Manual Linux sampler regression. Run python -m testing.bench_cpu_sampler outside the fast unit suite."""

import asyncio
import gzip
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from utils import cpu_sampler as cpu
from utils.batch_pipeline import projection_drain_diagnostics as diagnostics, repair_lineage
from utils.error_class_fingerprint import strip_identifiers


def burst(fn, *args):
    end = time.thread_time() + 0.028
    while time.thread_time() < end:
        fn(*args)


def shares(metric, label):
    values = {s.labels[label]: s.value for m in metric.collect() for s in m.samples if s.name.endswith('_total')}
    print(label, values)
    return {key: value / sum(values.values()) for key, value in values.items()}


async def main(seconds):
    run = cpu._Run()
    costs = []

    def sample():
        start = time.thread_time()
        run.run(SimpleNamespace(routes=[]))
        costs.append(time.thread_time() - start + run.extra_ns / 1e9)

    done = threading.Event()
    for _ in range(56):
        threading.Thread(target=done.wait, daemon=True).start()
    rng = random.Random(18)
    worker = threading.Thread(target=sample, daemon=True)
    loop = asyncio.get_running_loop()
    data = {'capture_evidence_claims': list(range(3000))}
    raw = rng.randbytes(16000)
    with ThreadPoolExecutor(1, thread_name_prefix='db') as db, ThreadPoolExecutor(1, thread_name_prefix='sync') as sync:
        start, process = time.monotonic(), time.process_time()
        worker.start()
        try:
            for i in range(seconds):
                order = list('JJJJJJGGGP')
                rng.shuffle(order)
                for j, kind in enumerate(order):
                    await asyncio.sleep(start + i + j / 10 + rng.uniform(0.005, 0.045) - time.monotonic())
                    if kind == 'J':
                        await loop.run_in_executor(db, burst, repair_lineage.lineage_record, data)
                    elif kind == 'G':
                        await loop.run_in_executor(sync, diagnostics.observe, 'gzip', burst, gzip.compress, raw)
                    else:
                        burst(strip_identifiers, 'hello world ' * 100)
            await asyncio.sleep(start + seconds + 0.05 - time.monotonic())
            assert not run.stop.is_set()
        finally:
            run.stop.set()
            worker.join()
            elapsed = time.process_time() - process
            done.set()
    print('cores', elapsed / (time.monotonic() - start), 'overhead', costs[0] / elapsed)
    groups = shares(cpu._GROUP, 'group')
    modules = shares(cpu._MODULE, 'module')
    for observed, labels in [
        (groups, ('json', 'compression', 'first_party')),
        (modules, (repair_lineage.__name__, diagnostics.__name__, 'utils.error_class_fingerprint')),
    ]:
        assert observed.get('none', 0) + observed.get('other', 0) < 0.15
        for key, target in zip(labels, (0.6, 0.3, 0.1)):
            assert abs(observed.get(key, 0) - target) < 0.10
    assert costs[0] / elapsed < 0.01


if __name__ == '__main__':
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 30))
