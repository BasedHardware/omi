"""Keyword search under load, with index writes, on a large local Typesense. No real user data.

``mcp_chat_search_eval`` measures what is found; this measures what finding it costs a shared
node. A slow search holds up index writes, so both are counted. From ``backend/``::

    docker run -d --cpus 2 -p 127.0.0.1:8108:8108 typesense/typesense:29.0 --data-dir /tmp --api-key local
    python -m testing.evals.mcp_chat_search_load --typesense-url http://127.0.0.1:8108

The first run loads ``--conversations`` synthetic records (300,000 take a few minutes); later
runs reuse them. Searches go through the real ``keyword_search_conversation_ids``. Compare
versions on one server: absolute times say nothing about a node of another size.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Dict, List
from urllib.parse import urlsplit

import numpy as np
import requests

from testing.evals.mcp_chat_search_blind_corpus import BLIND_CASES
from testing.evals.mcp_chat_search_corpus import CASES, CONVERSATIONS
from utils.retrieval.search_lexicon import GROUPS, STOPWORDS

OWNERS = 3000
NOW = 1_781_546_400
BACKEND = Path(__file__).resolve().parents[2]
WRITE_TIMEOUT_SECONDS = 5


def _vocabulary() -> Any:
    """About 500,000 words, most frequent first: stop words, words the cases use, then a long tail."""
    asked = [case.query for case in (*CASES, *BLIND_CASES)]
    text = [f'{conv.title} {conv.overview}' for conv in CONVERSATIONS] + asked + list(GROUPS)
    known = sorted({word for line in text for word in re.findall(r'\w+', line.lower())})
    dictionary = (BACKEND / 'utils/retrieval/search_thesaurus.txt').read_text().replace('*', '').lower().split()
    starts, ends = 'b c d f g k l m n p r s t v z ch sh tr'.split(), 'a e i o u ai en in or'.split()
    syllables = [start + end for start in starts for end in ends]
    tail = (''.join(random.choices(syllables, k=random.choice((3, 3, 4)))) for _ in range(500_000))
    random.shuffle(known)
    return np.array(list(dict.fromkeys([*sorted(STOPWORDS)[:150], *known, *dictionary, *tail])))


def _load(url: str, headers: Dict[str, str], count: int) -> None:
    schema = json.loads((BACKEND / 'typesense/conversations.schema').read_text())
    requests.post(f'{url}/collections', json=schema, headers=headers, timeout=30).raise_for_status()
    rng = np.random.default_rng(7)
    vocabulary = _vocabulary()
    weights = np.cumsum(1 / (np.arange(len(vocabulary)) + 3.7) ** 1.05)
    owner_weights = np.cumsum(1 / (np.arange(OWNERS) + 6) ** 0.8)
    for start in range(0, count, 5000):
        size = min(5000, count - start)
        lengths = np.clip(rng.lognormal(4.9, 0.7, size), 20, 700).astype(int)  # words; median 134
        owners = np.searchsorted(owner_weights, rng.random(size) * owner_weights[-1])
        picks = np.searchsorted(weights, rng.random(int(lengths.sum()) + 6 * size) * weights[-1])
        text, lines, at = vocabulary[picks], [], 0
        for i in range(size):
            stamp = NOW - int(rng.integers(0, 86_400 * 400))
            title, overview = text[at : at + 6], text[at + 6 : at + 6 + lengths[i]]
            at += 6 + int(lengths[i])
            document = {
                'id': f'c{start + i}',
                'userId': f'owner{owners[i]}',
                'discarded': i % 5 == 0,
                'created_at': stamp,
                'started_at': stamp,
                'finished_at': stamp + 600,
                'structured': {'title': ' '.join(title), 'overview': ' '.join(overview), 'category': 'other'},
            }
            lines.append(json.dumps(document))
        path = f'{url}/collections/conversations/documents/import?action=upsert'
        response = requests.post(path, data='\n'.join(lines).encode(), headers=headers, timeout=600)
        if response.status_code != 200 or '"success":false' in response.text:
            raise SystemExit(f'import failed: {response.text[:300]}')


def _drive(rate: float, seconds: float, seed: int, action: Callable[[random.Random], None]) -> Dict[str, Any]:
    """Open loop: calls start on schedule even while earlier ones are stuck, as real callers do."""
    clock, seeds = random.Random(seed), random.Random(seed + 1)
    waits: List[float] = []
    failures: List[str] = []

    def call(due: float, call_seed: int) -> None:
        try:
            action(random.Random(call_seed))
        except Exception as e:
            failures.append(type(e).__name__)
        waits.append(time.monotonic() - due)

    began = due = time.monotonic()
    with ThreadPoolExecutor(64) as pool:
        while (due := due + clock.expovariate(rate)) < began + seconds:
            time.sleep(max(0.0, due - time.monotonic()))
            pool.submit(call, due, seeds.getrandbits(32))
    waits.sort()
    p50, p95, longest = (round(1000 * waits[int(share * (len(waits) - 1))]) for share in (0.5, 0.95, 1))
    return {'calls': len(waits), 'p50_ms': p50, 'p95_ms': p95, 'max_ms': longest, 'failed': len(failures)}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or '').splitlines()[0])
    parser.add_argument('--typesense-url', required=True)
    parser.add_argument('--typesense-key', default='local')
    parser.add_argument('--conversations', type=int, default=300_000)
    parser.add_argument('--searches', type=float, default=10, help='per second')
    parser.add_argument('--writes', type=float, default=20, help='per second')
    parser.add_argument('--seconds', type=float, default=30)
    options = parser.parse_args()
    url = options.typesense_url
    parsed = urlsplit(url)
    if parsed.hostname not in ('127.0.0.1', 'localhost'):
        raise SystemExit('--typesense-url must be a local throwaway server')
    os.environ.setdefault('ENCRYPTION_SECRET', 'offline-eval-offline-eval-offline-eval')
    os.environ['TYPESENSE_HOST'] = parsed.hostname
    os.environ['TYPESENSE_HOST_PORT'] = str(parsed.port)
    os.environ['TYPESENSE_PROTOCOL'] = parsed.scheme
    os.environ['TYPESENSE_API_KEY'] = options.typesense_key
    logging.disable(logging.CRITICAL)
    from utils.conversations.search import keyword_search_conversation_ids

    random.seed(7)
    headers = {'X-TYPESENSE-API-KEY': options.typesense_key}
    if requests.get(f'{url}/collections/conversations', headers=headers, timeout=30).status_code == 404:
        _load(url, headers, options.conversations)
    path = f'{url}/collections/conversations/documents'
    page = requests.get(f'{path}/search?q=*&per_page=250', headers=headers, timeout=60).json()
    records = [hit['document'] for hit in page['hits']]
    queries = [case.query for case in (*CASES, *BLIND_CASES)]

    def search(rng: random.Random) -> None:
        owner = f'owner{int(rng.paretovariate(0.5)) % OWNERS}'
        keyword_search_conversation_ids(owner, rng.choice(queries), raise_on_error=True)

    def write(rng: random.Random) -> None:
        record = rng.choice(records)
        overview = f"{record['structured']['overview']} edit{rng.getrandbits(16)}"
        changed = {**record, 'structured': {**record['structured'], 'overview': overview}}
        response = requests.post(f'{path}?action=upsert', json=changed, headers=headers, timeout=WRITE_TIMEOUT_SECONDS)
        response.raise_for_status()

    print(f"{page['found']} conversations, {options.searches}/s searches, {options.writes}/s writes")
    for switch in ('true', 'false'):
        os.environ['OMI_LEXICAL_RECALL_ENABLED'] = switch
        writes: Dict[str, Any] = {}
        writer = threading.Thread(target=lambda: writes.update(_drive(options.writes, options.seconds, 1, write)))
        writer.start()
        searches = _drive(options.searches, options.seconds, 2, search)
        writer.join()
        print(f'OMI_LEXICAL_RECALL_ENABLED={switch}')
        print('  searches', json.dumps(searches))
        print('  writes  ', json.dumps(writes))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
