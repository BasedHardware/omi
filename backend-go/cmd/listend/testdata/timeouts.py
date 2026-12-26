"""Compare stored quiet deadlines for WebSocket timeout parameters."""
import asyncio

from live import main, record_cases


async def timeouts(db, url):
    values = [-2, -1, 0, 119, 120, 121, 900, 14400, 14401]
    await record_cases(db, url, [('speech', '{}')] * len(values), 'timeouts.json', timeouts=values)


asyncio.run(main(timeouts))
