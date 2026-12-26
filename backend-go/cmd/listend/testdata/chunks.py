"""Incomplete and rejected image uploads. No photo description is requested."""
import asyncio
import json

from live import main, record_cases


async def chunks(db, url):
    base = dict(type='image_chunk', id='part', total=3, index=0, data='a')
    cases = [
        ('image', dict(total=0)), ('image', dict(total=4097)), ('image', dict(index=3)),
        ('image', dict(index=-1)), ('image', dict(data='')), ('image', dict(id='')),
        ('image', dict(index=1.1)), ('image', dict(data=123)), ('image', dict(index=None)),
        ('speech', dict(index=2)), ('speech', dict(index='1', total='3')), ('speech', dict(index=True)),
        ('speech', dict(index=0, total=4096)), ('speech', dict(index=1.0, total=3.0)),
        ('image', dict(total=2)), ('silence', dict(data='duplicate')),
    ]
    inputs = [(mode, json.dumps(dict(base, **fields))) for mode, fields in cases]
    prelude = [[] for _ in inputs]
    prelude[-2:] = [[json.dumps(base)], [json.dumps(base)]]
    await record_cases(db, url, inputs, 'chunks.json', preludes=prelude)


asyncio.run(main(chunks))
