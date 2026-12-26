"""Check session vocabulary in the initial and replacement provider handshakes."""
import asyncio

from live import main, record_cases


async def terms(db, url):
    words = ['Pine', 'Omi', 'pine', 'Pine', ' café ', '', '   ', 'レイ', 'a"b']
    inputs = [('speech', '{}'), ('velma', '{}'), ('velma', '{}'), ('switch', '{}'),
              ('recover', '{}'), ('cooldown', '{}')]
    await record_cases(db, url, inputs, 'terms.json', vocabularies=[
        words, words, ['term' + str(i) for i in range(103)], words, words, words,
    ])


asyncio.run(main(terms))
