"""Record first-message device provenance with a fixed browser platform."""
import asyncio

from live import main, record_cases


async def devices(db, url):
    hashes = ['ABCDe012', ' abcde012 ', 'abcde012', 'abcg1234', 'abcd', 12345678, [], '']
    await record_cases(db, url, [('speech', '{}')] * len(hashes), 'devices.json', devices=hashes)


asyncio.run(main(devices))
