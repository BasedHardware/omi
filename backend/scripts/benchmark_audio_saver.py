"""Offline CPU benchmark. Run under docker run --network none --cpus=1 (then 2), with backend mounted at /src.

Use python:3.12-slim with libopus0 and opuslib==3.0.1 installed. Run python /src/scripts/benchmark_audio_saver.py.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
import sys
from time import monotonic, process_time, sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.other.audio_opus import encode_pcm_to_opus

PCM = Random(42).randbytes(40 * 16000 * 2)


def piece(_):
    sleep(0.104)  # download
    sleep(0.012)  # owner settings
    encoded = encode_pcm_to_opus(PCM, complexity=5)
    sleep(0.026)  # name
    sleep(0.019)  # deletion gate
    sleep(0.135)  # upload
    return len(encoded)


if __name__ == '__main__':
    print('encoded bytes', piece(None), flush=True)
    for parallel in (1, 2, 4, 8):
        count = 32
        start, cpu = monotonic(), process_time()
        with ThreadPoolExecutor(parallel, thread_name_prefix='saver-bench') as pool:
            list(pool.map(piece, range(count)))
        elapsed, used = monotonic() - start, process_time() - cpu
        print(
            f'{parallel} threads {count/elapsed:.2f} pieces/s {used/elapsed:.2f} CPUs {used*1000/count:.1f} ms CPU/piece',
            flush=True,
        )
