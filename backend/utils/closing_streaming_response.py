"""StreamingResponse wrapper and async-stream helpers that close iterators in the owning task on disconnect."""

import asyncio
import inspect
import logging
from contextlib import asynccontextmanager

import anyio
from starlette.responses import StreamingResponse
from starlette.types import Send

logger = logging.getLogger(__name__)
STREAM_CLOSE_TIMEOUT_SECONDS = 2.0


async def close_async_stream(stream) -> None:
    close = getattr(stream, 'aclose', None)
    if close is not None:
        result = close()
        if inspect.isawaitable(result):
            await result


@asynccontextmanager
async def closing_async_stream(stream):
    try:
        yield stream
    finally:
        await close_async_stream(stream)


class ClosingStreamingResponse(StreamingResponse):
    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            # Close in the iteration task: ASGI 2.0–2.3 uses an AnyIO child task,
            # and nested generators may own ContextVar tokens from that task.
            with anyio.CancelScope(shield=True):
                try:
                    async with asyncio.timeout(STREAM_CLOSE_TIMEOUT_SECONDS):
                        await close_async_stream(self.body_iterator)
                except Exception as error:
                    logger.warning('stream close error_type=%s', type(error).__name__[:64])
