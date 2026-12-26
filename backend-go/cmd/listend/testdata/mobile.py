"""Record header-authenticated iOS and Android sessions through /v4/listen."""
import asyncio
import json

from live import record, normalize, main, write_cases, url_path


async def mobile(db, url):
    cases, examples, states = [], [], []
    path = url_path.replace('/web/', '/')
    for platform in ('ios', 'android'):
        for mode in ('speech', 'silence'):
            i = len(cases)
            control = json.dumps(dict(type='finalization_reason', reason='user_stop'))
            raw = await record(db, url.replace('/web/', '/'), i, control, mode, platform=platform)
            trace = normalize(raw, f'uid-test-live-{i}')
            reason = trace['end']['conversation']['external_data'].pop('conversation_finalization_reason', '')
            for phase in ('start', 'end'):
                if trace[phase] not in states:
                    states.append(trace[phase])
                trace[phase] = states.index(trace[phase])
            cases.append(dict(mode=mode, platform=platform, control=control, reason=reason, example=i))
            examples.append(trace)
    write_cases('mobile.json', path, cases, examples, states)


asyncio.run(main(mobile))
