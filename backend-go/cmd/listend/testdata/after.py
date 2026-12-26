"""Record failures after a delivered utterance. Start each case with fresh circuits."""
import asyncio
import sys

from live import main, record_cases


async def after(db, url):
    mode = sys.argv[2]
    assert mode in ('retry', 'switch', 'recover')
    await record_cases(db, url, [(mode, '{}')], 'after_' + mode + '.json', after_text=True)


asyncio.run(main(after))
