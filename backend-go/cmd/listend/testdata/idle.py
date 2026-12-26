"""Allow a real heartbeat timeout after the first second of PCM."""
import asyncio

from live import main, record_cases


async def idle(db, url):
    await record_cases(db, url, [('idle', '{}')], 'idle.json')


asyncio.run(main(idle))
