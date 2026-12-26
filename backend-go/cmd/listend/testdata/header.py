"""Observe header admission before and after upgrade on the pinned mobile profile."""
import asyncio

from admission import observe
from live import main, cid, compact, here, url_path


async def header(db, url):
    path = url_path.replace('/web/', '/')
    origin = url.removesuffix(url_path)
    cases = []
    inputs = [('', ''), ('malformed', ''), ('deleted', ''), ('tombstone', '&sample_rate=7')]
    inputs.extend((f'format{i}', '&' + query) for i, query in enumerate([
        'sample_rate=oops', 'channels=oops', 'include_speech_profile=oops', 'create_speakers=oops',
        'conversation_timeout=oops', 'codec=lc3', 'codec=opus&sample_rate=44100',
        'codec=opus_fs320&sample_rate=22050', 'sample_rate=-1', 'sample_rate=0',
        'sample_rate=16000&sample_rate=7', 'channels=2&sample_rate=0',
    ]))
    inputs.extend([('burst', '&sample_rate=7')] * 4)
    for user, query in inputs:
        uid = 'uid-test-' + user
        if user == 'deleted':
            db.document('account_deletions/' + uid).set({'wipe_status': 'pending_deletion'})
        if user == 'tombstone':
            db.document(f'users/{uid}/deleted_conversations/{cid}').set({'deleted': True})
        result = await observe(origin, path + query, user, None, device=True)
        assert not db.document(f'users/{uid}/recording_sessions/{cid}').get().exists
        assert not db.document(f'users/{uid}/conversations/{cid}').get().exists
        cases.append(dict(user=user, query=query, result=result))
    here.joinpath('header.json').write_bytes(compact(dict(path=path, cases=cases)) + b'\n')


asyncio.run(main(header))
