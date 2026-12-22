"""Exercise the streaming callback used by chat producers and consumers."""

import asyncio

import pytest

from utils.retrieval.agentic import AsyncStreamingCallback, next_stream_chunk


@pytest.mark.asyncio
async def test_stream_delivers_chunks_before_end():
    callback = AsyncStreamingCallback()
    await callback.put_data('Hello')
    assert callback.queue.get_nowait() == 'data: Hello'
    await callback.put_data(' world')
    await callback.end()
    assert callback.queue.get_nowait() == 'data:  world'
    assert callback.queue.get_nowait() is None


@pytest.mark.asyncio
async def test_worker_thread_delivers_data_before_end():
    callback = AsyncStreamingCallback()

    def produce():
        callback.put_data_nowait('chunk')
        callback.end_nowait()

    await asyncio.to_thread(produce)
    assert await asyncio.wait_for(callback.queue.get(), 1) == 'data: chunk'
    assert await asyncio.wait_for(callback.queue.get(), 1) is None


@pytest.mark.asyncio
async def test_stream_surfaces_producer_failure_without_end():
    callback = AsyncStreamingCallback()

    async def produce():
        raise ValueError('vision failed')

    task = asyncio.create_task(produce())
    with pytest.raises(ValueError, match='vision failed'):
        await next_stream_chunk(callback, task, timeout_seconds=1)
