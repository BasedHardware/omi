"""Record one synthetic Soniox session at each receive-loop boundary."""

import asyncio
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parents[2]), str(here.parents[3] / 'backend')]
os.environ.update(OMI_ENV_STAGE='local', SONIOX_API_KEY='unused', ENCRYPTION_SECRET='synthetic' * 8)

from parity.port_goldens.snapshot import compact
from utils.stt import soniox


def word(text, start, end, **extra):
    return dict(text=text, start_ms=start, end_ms=end, is_final=True, **extra)


frames = [
    {},
    dict(tokens=[word('Hel', 0, 60, language='en'), dict(text='lo')]),
    '{"tokens":',
    dict(tokens=[word('lo', 65, 100, language='en'), dict(text=' next')]),
    dict(tokens=[word(' one', 200, 250), word(' two', 260, 300), word('!', 300, 400, speaker='2')]),
    dict(tokens=[word(' translated', 400, 500, translation_status='translation')], total_audio_proc_ms=1399),
    dict(total_audio_proc_ms=1400),
    dict(tokens=[None, 12, 'noise', dict(text='missing', is_final=True), word('more', 500, 600)]),
    dict(total_audio_proc_ms=True),
    dict(total_audio_proc_ms='1600'),
    dict(tokens=[word('over', 601, 650), dict(text='<fin>', is_final=False)]),
    dict(tokens=[dict(text='<fin>', is_final=True)]),
    dict(tokens=[word('un', 700, 750, language='en'), word('o', 755, 805, language='es')]),
    dict(tokens=[word('\u001ctwo\u001f', 805, 865)]),
    dict(tokens=[word('bad', 870, 860), word(' end', 880, 900), dict(text='<end>', is_final=True)]),
    dict(tokens=[word('tail', 910, 960)], finished=True),
]


class Transcriber:
    def __init__(self):
        self.sent = []
        self.started = asyncio.Event()
        self.steps = []

    async def send(self, data):
        self.sent.append(data.hex() if isinstance(data, bytes) else data)
        if len(self.sent) == 3:
            self.started.set()

    async def __aiter__(self):
        await self.started.wait()
        for frame in frames:
            raw = frame if isinstance(frame, str) else json.dumps(frame, separators=(',', ':'))
            self.steps.append(dict(raw=raw, batches=[]))
            acked = self.socket._finalizes_acked
            yield raw
            self.steps[-1]['ack'] = self.socket._finalizes_acked > acked

    async def close(self):
        pass


async def record(language):
    stub = Transcriber()

    async def connect(*args, **kwargs):
        return stub

    def emit(batch):
        stub.steps[-1]['batches'].append(batch)

    with patch.object(soniox, 'connect_soniox', connect), patch.object(soniox, 'idle_close_seconds', return_value=0):
        socket = await soniox.process_audio_soniox(emit, 16000, language)
        stub.socket = socket
        assert socket.send(bytes(32000))
        socket.finalize()
        await asyncio.wait_for(socket._recv_task, 5)
        assert socket._finalizes_acked == 1 and len(stub.steps) == len(frames)
        await asyncio.wait_for(socket.drain_and_close(), 5)
    config, pcm, finalize, end = stub.sent
    assert pcm == bytes(32000).hex() and end == '' and 'api_key' not in config
    return json.loads(config), finalize, stub.steps


async def main():
    config, finalize, steps = await record('en')
    multi, other, again = await record('multi')
    assert (finalize, steps) == (other, again)
    result = dict(config=config, multi=multi, finalize=finalize, steps=steps)
    here.joinpath('provider.json').write_bytes(compact(result) + b'\n')


asyncio.run(main())
