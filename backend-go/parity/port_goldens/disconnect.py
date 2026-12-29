"""Expose http.disconnect through ASGI during an exchange or a fenced write."""

import asyncio
from unittest.mock import patch


def disconnect_at(app, stub, phase):
    from google.cloud.firestore_v1.transaction import Transaction

    async def disconnected(scope, receive, send):
        loop = asyncio.get_running_loop()
        gone = asyncio.Event()
        consumed = False

        async def read():
            nonlocal consumed
            if consumed:
                await gone.wait()
                return {'type': 'http.disconnect'}
            message = await receive()
            consumed = not message.get('more_body', False)
            return message

        target, method = (Transaction, '_commit') if phase == 'store' else (stub, 'answer')
        original = getattr(target, method)

        def interrupt(*args, **kwargs):
            # Ignore transactions before the provider call, including auth activity.
            if phase == 'exchange' or (phase == 'retry' and len(stub.calls) == 1) or (phase == 'store' and stub.calls):
                disconnected.fired = True
                loop.call_soon_threadsafe(gone.set)
            return original(*args, **kwargs)

        with patch.object(target, method, interrupt):
            await app(scope, read, send)

    disconnected.fired = False
    return disconnected
