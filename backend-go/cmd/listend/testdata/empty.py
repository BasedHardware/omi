"""Expire receive before any client application frame follows authentication."""
import asyncio
from unittest.mock import patch

from live import main, record_cases
from routers.listen import runtime


async def empty(db, url):
    assert runtime.ListenLimits().ws_receive_timeout == 300
    with patch.object(runtime, 'ListenLimits', return_value=runtime.ListenLimits(ws_receive_timeout=2)):
        await record_cases(db, url, [('empty', '')], 'empty.json')


asyncio.run(main(empty))
