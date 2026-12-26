"""Record the receiver's next-frame claim after each synthetic client control."""

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parents[2]), str(here.parents[3] / 'backend')]
os.environ.update(
    ENCRYPTION_SECRET='synthetic' * 8,
    GOOGLE_CLOUD_PROJECT='demo-listend',
    FIRESTORE_EMULATOR_HOST='127.0.0.1:8085',
    REDIS_DB_HOST='127.0.0.1',
    OMI_ENV_STAGE='local',
)

from parity.port_goldens.snapshot import compact
from routers.listen.receiver import ListenReceiver


async def record():
    first = '{"type":"capture_evidence_frame","id":"first"}'
    second = '{"type":"capture_evidence_frame","id":"second"}'
    controls = [
        first,
        second,
        second.replace('_', r'\u005f'),
        second.replace('}', ',"extra":NaN}'),
        second.replace('}', ',"extra":Infinity}'),
        second.replace('}', ',"extra":-Infinity}'),
        '{"type":"other","extra":NaN}',
        '{"type":"other"}',
        '{"type":',
        '[]',
        second.replace('}', ',"type":"other"}'),
        second.replace('{', '{"type":"other",'),
    ]
    rows = []
    for text in controls:
        receiver = SimpleNamespace(_pending_source_frame=None)
        await ListenReceiver._handle_text(receiver, text)
        alone = receiver._pending_source_frame
        await ListenReceiver._handle_text(receiver, first)
        await ListenReceiver._handle_text(receiver, text)
        rows.append(dict(text=text, alone=alone and alone['id'], after_first=receiver._pending_source_frame['id']))
    here.joinpath('claims.json').write_bytes(compact(rows) + b'\n')


asyncio.run(record())
