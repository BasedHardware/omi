"""GPU-independent HTTP admission; injected inference supports hermetic tests."""

import asyncio

from fastapi import APIRouter, HTTPException, Query, Request

from admission import AdmissionQueue, CapacityExceeded
from metrics import DEPTH, OFFERED_AUDIO, OFFERED_UNSIZED, REQUESTS

MAX_AUDIO_SECONDS = 7200
PCM_BYTES_PER_SECOND = 32000
# A stalled upload holds an admission slot while the GPU worker idles; three
# such bodies would turn every later request into a 429. Bound the gap between
# body chunks, not the whole upload, so slow but progressing uploads still fit.
BODY_IDLE_SECONDS = 30.0


def offered_seconds(request: Request) -> float | None:
    """Audio seconds the caller declared, before any body is read."""
    try:
        size = int(request.headers.get('content-length', ''))
    except ValueError:
        return None
    return size / PCM_BYTES_PER_SECOND if size >= 0 else None


def record_offer(request: Request, outcome: str) -> None:
    seconds = offered_seconds(request)
    if seconds is None:
        OFFERED_UNSIZED.labels(outcome).inc()
    else:
        OFFERED_AUDIO.labels(outcome).inc(seconds)


def create_router(worker, queue=None, body_idle_seconds=BODY_IDLE_SECONDS):
    queue = queue or AdmissionQueue()
    router = APIRouter()

    async def diarization_v2(
        request: Request,
        min_speakers: int | None = Query(None, ge=1, le=100),
        max_speakers: int | None = Query(None, ge=1, le=100),
    ):
        if min_speakers and max_speakers and min_speakers > max_speakers:
            raise HTTPException(422, 'min_speakers exceeds max_speakers')
        admitted = False
        job = None
        try:
            queue.reserve()
            admitted = True
            record_offer(request, 'admitted')
            DEPTH.set(queue.depth)
            body = bytearray()
            while True:
                try:
                    message = await asyncio.wait_for(request.receive(), body_idle_seconds)
                except asyncio.TimeoutError:
                    raise HTTPException(408, 'upload stalled') from None
                if message['type'] == 'http.disconnect':
                    raise HTTPException(400, 'upload disconnected')
                chunk = message.get('body', b'')
                if len(body) + len(chunk) > MAX_AUDIO_SECONDS * 32000 + 65536:
                    raise HTTPException(413, 'audio exceeds two hours')
                body.extend(chunk)
                if not message.get('more_body', False):
                    break
            content_type = request.headers.get('content-type', '').split(';')[0]
            job = asyncio.get_running_loop().run_in_executor(
                queue.executor, worker, body, content_type, min_speakers, max_speakers
            )

            # Inference owns admission once submitted. Repeated client/task
            # cancellation cannot grow the executor's internal queue unboundedly.
            def completed(_future):
                queue.release()
                DEPTH.set(queue.depth)

            job.add_done_callback(completed)
            result = await asyncio.shield(job)
            REQUESTS.labels(outcome='ok').inc()
            return result
        except CapacityExceeded:
            record_offer(request, 'rejected')
            REQUESTS.labels(outcome='rejected').inc()
            raise HTTPException(429, 'diarization queue full', headers={'Retry-After': '30'}) from None
        except Exception:
            REQUESTS.labels(outcome='failed').inc()
            raise
        finally:
            if admitted and job is None:
                queue.release()
            DEPTH.set(queue.depth)

    router.add_api_route('/v2/diarization', diarization_v2, methods=['POST'])
    return router
