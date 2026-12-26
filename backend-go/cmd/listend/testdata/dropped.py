"""Drop the Parakeet stream after PCM and listen for a replacement."""
import asyncio

from live import main, record_cases


async def dropped(db, url):
    await record_cases(db, url, [('dropped', '{}')], 'dropped.json')


asyncio.run(main(dropped))
