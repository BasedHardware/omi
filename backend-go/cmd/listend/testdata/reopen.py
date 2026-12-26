"""Send new speech after the no-frames watchdog drains the first socket."""
import asyncio

from live import main, record_cases


async def reopen(db, url):
    await record_cases(db, url, [('reopen', '{}')], 'reopen.json')


asyncio.run(main(reopen))
