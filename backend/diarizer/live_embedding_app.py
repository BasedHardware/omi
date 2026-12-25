"""Live speaker embedding (``/v2/embedding``) served from a batch L4 pod (SCA-5987).

The batch worker supervisor (``batch_pipeline_runtime``) starts this module as one
more client of the pod's MPS daemon, next to the pump processes, when
``BATCH_PIPELINE_LIVE_EMBEDDING_PORT`` is set. It serves the same route and the
same WeSpeaker v2 model revision as the T4 ``prod-omi-diarizer`` app (``main.py``),
and nothing else: no ``/v1`` model and no diarization pipeline, so its device
footprint stays inside the per-client cap. The dev L4 bench of 2026-12-17 (KB
``projects/compute-cost/evidence/2026-12-17-dev-l4-kernel-and-mps-bench.md``,
Bench B) ran exactly this shape: 2 stock pump processes plus this server, MPS
pinned limit and torch limit both 2,560 MiB.

The socket opens only after the model has loaded (uvicorn finishes lifespan
startup first), so the supervisor's ``/ready`` probe, and through it the pod's
Service endpoints, open only once this process can serve.
"""

import logging
import os
import re
from contextlib import asynccontextmanager
from typing import Dict, List

# FastAPI parses File() uploads with python-multipart. Import it here so a lock
# without it fails the image's dependency probe instead of the first request.
import python_multipart
import torch  # type: ignore[reportMissingImports]  # GPU runtime dependency
import uvicorn
from fastapi import FastAPI, File, UploadFile
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from omi_logging import TraceContextMiddleware, configure_logging

configure_logging('diarizer', access_policy='keep')

from diarizer.embedding import embedding_endpoint_v2, initialize_embeddings  # noqa: E402
from diarizer.request_metrics import RequestMetricsMiddleware  # noqa: E402

# Vendor imports may install handlers; reapply the process policy afterward.
configure_logging('diarizer', access_policy='keep')

# Set by the supervisor, e.g. 2560M: the same cap as this client's MPS pinned limit.
MEMORY_LIMIT_ENV = 'LIVE_EMBEDDING_MEMORY_LIMIT'
_MEMORY_LIMIT = re.compile(r'^([1-9][0-9]{0,4})([MG])$')
GRACEFUL_SHUTDOWN_SECONDS = 30
# Logged at startup; also keeps the dependency import above referenced.
MULTIPART_VERSION = python_multipart.__version__


def memory_limit_bytes(raw: str | None) -> int | None:
    match = _MEMORY_LIMIT.fullmatch((raw or '').strip().upper())
    if match is None:
        return None
    return int(match.group(1)) * (2**30 if match.group(2) == 'G' else 2**20)


def cap_torch_memory() -> None:
    """Bound the caching allocator below the MPS pinned limit; refuse an unbounded client."""
    limit = memory_limit_bytes(os.getenv(MEMORY_LIMIT_ENV))
    if limit is None:
        raise RuntimeError(f'{MEMORY_LIMIT_ENV} must be digits then M or G, like 2560M')
    if torch.cuda.is_available():
        total = torch.cuda.get_device_properties(0).total_memory
        torch.cuda.set_per_process_memory_fraction(min(1.0, limit / total), 0)


@asynccontextmanager
async def lifespan(_app):
    cap_torch_memory()
    # WeSpeaker v2 only; startup errors are fatal and the socket never opens.
    initialize_embeddings(batch_only=True)
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(TraceContextMiddleware)
app.add_middleware(RequestMetricsMiddleware)


@app.post('/v2/embedding')
def embedding_v2(file: UploadFile = File(...)) -> List[float]:
    return embedding_endpoint_v2(file)


@app.get('/health')
async def health_check() -> Dict[str, str]:
    return {'status': 'healthy'}


@app.get('/ready')
async def ready() -> Dict[str, str]:
    # Reachable only after lifespan startup loaded the model.
    return {'status': 'ready'}


@app.get('/metrics')
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def main() -> None:
    logging.getLogger(__name__).info('event=live_embedding outcome=starting python_multipart=%s', MULTIPART_VERSION)
    uvicorn.run(
        app,
        host='0.0.0.0',
        port=int(os.environ['PORT']),
        # Keep configure_logging's handlers; uvicorn's default dictConfig would replace them.
        log_config=None,
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
    )


if __name__ == '__main__':
    main()
