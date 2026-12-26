"""Resume a drained recording after speech on the first connection."""
import asyncio

from live import main, record_cases


async def resume(db, url):
    await record_cases(db, url, [('speech', '{}'), ('resume', '{"type":"finalization_reason","reason":"user_stop"}')], 'resume.json')


asyncio.run(main(resume))
