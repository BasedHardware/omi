"""Transcript replacement and removal in one uninterrupted speaker stream."""
import asyncio

from live import main, record_cases


async def multiple(db, url):
    await record_cases(db, url, [('multiple', '{}')], 'multiple.json', after_text=True)


asyncio.run(main(multiple))
