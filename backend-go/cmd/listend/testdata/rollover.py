"""Record a second generation after an ordered checkpoint."""
import asyncio
from copy import deepcopy
from live import main, record, cid, here, compact, url_path, normalize, replace


async def rollover(db, url):
    traces = []
    for i, mode in enumerate(['rollover', 'continue']):
        raw = await record(db, url, i, '{}', mode)
        uid = f'uid-test-live-{i}'
        next_state = raw.pop('successor')
        conversation = next_state['conversation']
        current, new = [d['owner_recognition_diagnostics']['live'][0] for d in (raw['end']['conversation'], conversation)]
        assert current['socket'] == new['socket']
        c, r = new['conversation'], new['recording']
        assert len({c, r, cid}) == 3
        first = deepcopy(raw["start"])
        raw = normalize(raw, uid)
        second = normalize(dict(start=first, end=next_state, frames=raw['frames']), uid)
        raw['successor'] = second['end']
        raw['frames'] = second['frames']
        raw = replace(replace(raw, c, 'next'), r, 'recording')
        for state in [raw['end'], raw['successor']]:
            state['links']['next'] = state['links'].pop(c)
        traces.append(raw)
    here.joinpath('rollover.json').write_bytes(compact(dict(path=url_path, traces=traces)) + b'\n')


asyncio.run(main(rollover))
