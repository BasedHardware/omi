"""Record tied action-item pages through the Python HTTP app."""
import json
from pathlib import Path

from parity.port_goldens.__main__ import _record_one, loopback_emulator_host

here = Path(__file__).resolve().parent


def record(name, inputs, budget=None):
    cases = []
    for i, (size, offset) in enumerate(inputs):
        case = json.loads((here.parent / 'testdata/action-items-list-created-range.json').read_text())
        if budget:
            case['given']['env'] = {'OMI_LIST_READ_MAX_DOCUMENTS': str(budget)}
        case['when']['query'] = [['start_date', '2026-12-02T00:00:00Z'], ['completed', 'false'], ['limit', '2'], ['offset', str(offset)]]
        case['given']['firestore'] = {
            f'users/uid-test-1/action_items/task{j:04d}': {'fields': {
                'completed': {'booleanValue': False},
                'created_at': {'timestampValue': '2026-12-03T00:00:00Z'},
                'description': {'stringValue': 'Task'},
            }} for j in range(size)
        }
        result = _record_one(case, i, loopback_emulator_host())
        if result['errors']:
            raise ValueError(result['errors'])
        then = result['then']
        assert then['status'] == 200, then
        cases.append(dict(size=size, offset=offset, ids=[row['id'] for row in then['body']['action_items']], reads=then['cost']['firestore_reads']))
        if budget:
            cases[-1]['truncated'] = then['body']['truncated']
    (here / f'{name}.json').write_text(json.dumps(cases, indent=2) + '\n')


record('pages', [(0, 0), (4, 0), (4, 2), (500, 498), (503, 500)])
record('budget', [(4, 0), (4, 1), (40, 0)], budget=1)
