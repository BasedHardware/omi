"""Record streaming Parakeet from readiness through finalization."""
import asyncio

from live import main, record_cases


async def parakeet(db, url):
    choices = [(None, ''), (None, ''), (None, 'parakeet')]
    choices.extend(('ios', x) for x in ('', 'parakeet', 'PARAKEET', 'soniox', 'modulate', 'unknown'))
    inputs = [('parakeet', '{}')] + [('choice', '{}')] * (len(choices) - 1)
    await record_cases(db, url, inputs, 'parakeet.json', preferences=choices)


asyncio.run(main(parakeet))
