"""Generate POST /v1/candidates inputs. Record each with port_goldens candidate-validation."""

import json
import sys
import tarfile
from pathlib import Path


def deadlines():
    for year in (0, 1, 99, 999, 1582, 1900, 2000, 2024, 2025, 9999, 10000):
        for suffix in ('01-01', '02-28', '02-29', '04-31', '12-31', '13-01', '00-00'):
            date = f'{year:04}-{suffix}'
            yield date
            yield date + 'T00:00:00Z'
    for separator in ('T', 't', ' ', '_', '  ', '/'):
        for hour in ('00:00', '09:35:12', '23:59:59.9999999', '24:00', '12:60', '01:03:60', '1:02'):
            for offset in ('', 'Z', '+05:30', '-0430', 'z', '+24:00', '+12:61', '+01'):
                yield '2026-03-04' + separator + hour + offset
    for v in (
        0,
        1,
        -1,
        0.1234567,
        -1.25,
        1700000000,
        1700000000000,
        20000000000,
        -20000000001,
        -62135596800000,
        -62135596801000,
        253402300799999,
        253402300800000,
        10**18,
        -(10**18),
    ):
        yield v
        yield str(v)
    yield from (
        None,
        True,
        False,
        {},
        [],
        [1],
        {'at': 'today'},
        '',
        ' ',
        'today',
        '2026-W01-1',
        '2026-W53-7T12:00Z',
        '20260304',
        '20260304T090000Z',
        '2026-001',
        '2026-01-01Z',
        ' 2026-01-01',
        '2026-01-01 ',
        '2026-01-01T12:00Z ',
        '2000-01-01T12:30:00,25Z',
        '1999-01-01T01:02:03.1-01:30',
        '9999-12-31T23:59:59Z',
        '0001-01-01T00:00:00Z',
        '0000-00-00',
        'abcd-01-01',
        '2024-01-xx',
        '2024/01/01',
        '10.0',
        '1e3',
        '+123',
        '-0.0000007',
        '2020-2-3',
        '2020-02-03T23:59:59+00:60',
    )


def generate(directory):
    archive = Path(__file__).resolve().parents[2] / 'cmd/apidreplay/testdata/candidate-fields.tar.gz'
    with tarfile.open(archive) as cases:
        case = json.load(cases.extractfile('candidate-validation-fields-due-1.json'))
    case['python'] = case['then'] = None
    case['rules'] = ['candidate.due']
    directory.mkdir(exist_ok=True)
    for i, value in enumerate(deadlines()):
        case['id'] = f'candidate-validation-time-{i:03}'
        task = {'description': 'Write'}
        if i % 2:
            task['due'] = {'kind': 'instant', 'timezone': 'UTC', 'instant': value}
        else:
            task['due_at'] = value
        case['when']['json']['task_change'] = task
        (directory / (case['id'] + '.json')).write_text(json.dumps(case))


if __name__ == '__main__':
    generate(Path(sys.argv[1]))
