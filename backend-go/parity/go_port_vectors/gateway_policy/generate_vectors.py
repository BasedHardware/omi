"""Generate the Python-side expected values for the Go gateway policy plane.

Every expected value in ``backend-go/internal/gatewaypolicy/testdata/vectors``
comes from calling the real ``llm_gateway.gateway`` function named in that
file's ``python`` list. Nothing here re-implements a rule. Hermetic: no
network, no credentials, no clock (dates are pinned per vector).

Run from ``backend/``::

    .venv/bin/python ../backend-go/parity/go_port_vectors/gateway_policy/generate_vectors.py          # write
    .venv/bin/python ../backend-go/parity/go_port_vectors/gateway_policy/generate_vectors.py --check  # fail if stale
"""

from __future__ import annotations

import argparse
import contextlib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common  # noqa: E402
import cache_pt_vectors  # noqa: E402
import cost_vectors  # noqa: E402
import holdout  # noqa: E402
import request_vectors  # noqa: E402
import routing_vectors  # noqa: E402

MODULES = (routing_vectors, request_vectors, cost_vectors, cache_pt_vectors, holdout)
CREDENTIAL_ENV = ('GOOGLE_APPLICATION_CREDENTIALS', 'CLOUDSDK_CONFIG', 'CLOUDSDK_CORE_PROJECT', 'GCLOUD_PROJECT')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='fail when a committed vector file is stale')
    args = parser.parse_args()
    import os

    present = [name for name in CREDENTIAL_ENV if os.environ.get(name)]
    if present:
        print(f'refusing to run with cloud credentials in the environment: {present}', file=sys.stderr)
        return 2

    config = common.load_config()
    stale: list[str] = []
    total = 0
    for module in MODULES:
        for generator in module.GENERATORS:
            noise = io.StringIO()
            with contextlib.redirect_stderr(noise):  # the Python policy logs its own decisions
                rule, python, vectors, extra = generator(config)
            rendered = common.render(rule, python, vectors, **extra)
            path = common.VECTOR_DIR / f'{rule}.json'
            total += len(vectors)
            if args.check:
                if not path.exists() or path.read_text(encoding='utf-8') != rendered:
                    stale.append(rule)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(rendered, encoding='utf-8')
            print(f'{rule:22s} {len(vectors):5d}')
    print(f'{"total":22s} {total:5d}')
    if stale:
        print(f'stale vector files: {stale}: run generate_vectors.py', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
