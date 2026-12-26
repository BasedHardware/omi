"""Record browser admission, including the session watcher, over loopback."""
import asyncio
import socket
from unittest.mock import patch

from admission import Emulator, app, cid, compact, here, loopback_emulator_host, observe, project, transcribe, uvicorn, web


async def record():
    db = Emulator(loopback_emulator_host(), project)
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    origin = 'ws://127.0.0.1:' + str(sock.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(app, lifespan='off', log_level='error', proxy_headers=False))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    rows = []
    path = web + '?language=en&source=phone&client_conversation_id=' + cid
    try:
        while not server.started:
            if task.done():
                await task
                raise RuntimeError('server exited')
            await asyncio.sleep(0.01)
        for message in [None, b'a', '{', '[]', 'null', '{}', '{"type":"auth"}',
                                     '{"type":"auth","token":""}', '{"type":"auth","token":false}',
                                     '{"type":"auth","token":[]}', '{"type":"auth","token":0}']:
            result = await observe(origin, path, '', message)
            rows.append(dict(first='binary' if isinstance(message, bytes) else message, result=result))
        for i, query in enumerate(['codec=lc3', 'codec=opus&sample_rate=44100', 'codec=opus_fs320&sample_rate=22050',
                                   'sample_rate=-1', 'sample_rate=0', 'sample_rate=16000&sample_rate=7']):
            result = await observe(origin, path + '&' + query, 'query' + str(i), None)
            rows.append(dict(query=query, result=result))
        for status in ['pending_deletion', 'cancelled', 'billing_failed', 'failed', 'unknown', '']:
            user = 'gate' + status
            db.seed({'account_deletions/uid-test-' + user: {'fields': {'wipe_status': {'stringValue': status}}}})
            result = await observe(origin, path + '&sample_rate=7', user, None)
            rows.append(dict(status=status, query='sample_rate=7', result=result))
        user = 'tombstone'
        db.seed({'users/uid-test-tombstone/deleted_conversations/' + cid: {'fields': {'deleted': {'booleanValue': True}}}})
        result = await observe(origin, path + '&sample_rate=7', user, None)
        rows.append(dict(tombstone=True, query='sample_rate=7', result=result))
        for _ in range(4):
            result = await observe(origin, path + '&sample_rate=7', 'burst', None)
            rows.append(dict(burst=True, query='sample_rate=7', result=result))

        changed = asyncio.Event()

        async def session(request):
            db.seed({'account_deletions/uid-test-watch': {'fields': {'wipe_status': {'stringValue': 'pending_deletion'}}}})
            changed.set()
            await asyncio.Event().wait()

        with patch.object(transcribe, 'run_listen_session', session), patch.object(
            transcribe, '_wait_for_account_deletion_recheck', changed.wait
        ):
            result = await observe(origin, path + '&sample_rate=16000&codec=pcm16', 'watch', None)
            rows.append(dict(watch=True, query='sample_rate=16000&codec=pcm16', result=result))
        here.joinpath('browser.json').write_bytes(compact(rows) + b'\n')
    finally:
        server.should_exit = True
        await task


asyncio.run(record())
