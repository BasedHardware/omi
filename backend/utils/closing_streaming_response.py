import asyncio
import logging

import anyio
from starlette.responses import StreamingResponse
from starlette.types import Send

logger = logging.getLogger(__name__)
STREAM_CLOSE_TIMEOUT_SECONDS = 2.0


class ClosingStreamingResponse(StreamingResponse):
    async def stream_response(self, send: Send) -> None:
        try:
            await super().stream_response(send)
        finally:
            # Close in the iteration task: ASGI 2.0–2.3 uses an AnyIO child task,
            # and nested generators may own ContextVar tokens from that task.
            close = getattr(self.body_iterator, 'aclose', None)
            if close is not None:
                with anyio.CancelScope(shield=True):
                    try:
                        async with asyncio.timeout(STREAM_CLOSE_TIMEOUT_SECONDS):
                            await close()
                    except Exception as error:
                        logger.warning('stream close error_type=%s', type(error).__name__[:64])
