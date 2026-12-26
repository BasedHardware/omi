"""Compare the language persisted by the session with provider hints."""
import asyncio

from live import main, record_cases


async def languages(db, url):
    cases = [('speech', '{}'), ('silence', '{}')]
    await record_cases(db, url, cases * 2, 'languages.json', languages=['multi', 'multi', 'auto', 'auto'])


asyncio.run(main(languages))
