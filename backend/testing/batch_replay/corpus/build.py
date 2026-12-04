"""Compile the checked-in synthetic case scripts and SHA-256 pins."""

import argparse
import hashlib
import json
from pathlib import Path

from testing.batch_replay.fixtures.audio import pcm_digest

ROOT = Path(__file__).resolve().parent
BATCH_ROOT = ROOT.parent
EPOCH = '2026-01-02T12:00:00Z'
RULES = [f'B{i:02}' for i in range(1, 30)]


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()


def case_bytes(case):
    if case['tier'] != 'D':
        return json_bytes(case)
    compact = {'audio', 'uploads', 'owners', 'script'}
    lines = []
    for field, value in case.items():
        if field in compact:
            entries = ',\n'.join('    ' + json.dumps(entry, ensure_ascii=False, allow_nan=False) for entry in value)
            lines.append(f'  "{field}": [\n{entries}\n  ]')
        else:
            encoded = json_bytes(value).decode().rstrip().replace('\n', '\n  ')
            lines.append(f'  "{field}": {encoded}')
    return ('{\n' + ',\n'.join(lines) + '\n}\n').encode()


def step(action, **fields):
    return {'do': action, **fields}


def upload(ref='u1', at=None):
    return step('upload', upload=ref, **({'at': at} if at is not None else {}))


def advance(seconds):
    return step('advance', at=f'+{seconds}s')


def entitlement(owner, generation, exhausted=False):
    return step('entitlement', owner=owner, generation=generation, exhausted=exhausted)


def recording(ref='u1', owner='o1', capture=0, mode='sync_v2', **fields):
    return {
        'ref': ref,
        'owner': owner,
        'audio': [f'a-{ref}'],
        'mode': mode,
        'capture_at': f'{capture:+d}s',
        'conversation': f'c-{ref}',
        'device': 'd1',
        **fields,
    }


def make_case(
    name,
    tier,
    rules,
    script,
    *,
    uploads=None,
    owners=None,
    audio=None,
    faults=None,
    flags=None,
    timeline='public-libri-v1',
    **fields,
):
    uploads = [recording()] if uploads is None else uploads
    audio = {item['ref']: {} for item in uploads} if audio is None else audio
    audio_specs = []
    for index, (ref, recipe) in enumerate(audio.items()):
        spec = {'ref': f'a-{ref}', 'generator': 'public_libri', 'seconds': 35, 'seed': index, **recipe}
        spec['sha256'] = pcm_digest(spec)
        audio_specs.append(spec)
    owners = {'o1': {}} if owners is None else owners
    return {
        'version': 1,
        'name': name,
        'tier': tier,
        'rules': rules.split(),
        'clock': {'epoch': EPOCH, 'mode': 'virtual'},
        'policy': {
            'batch_unit_policy': {
                'schema_version': 1,
                'batch_enabled': True,
                'batch_percent': 100.0,
                'live_admission_enabled': True,
                'live_record_enabled': True,
            },
            'flags': {
                'max_unit_seconds': 35,
                'BATCH_SHARD_SPREAD_ENABLED': False,
                'lease_seconds': 120,
                **(flags or {}),
            },
        },
        'owners': [
            {
                'ref': ref,
                'id': f'replay-{name}-{ref}',
                'privacy_generation': 1,
                'funding': {'generation': 3, 'exhausted': False, 'own_key': False, **funding},
            }
            for ref, funding in owners.items()
        ],
        'audio': audio_specs,
        'uploads': [{**item, 'conversation': f'replay-{name}-{item["conversation"]}'} for item in uploads],
        'recognizer': {'timeline': timeline, 'faults': faults or {}},
        'script': [*script, step('drain'), step('checkpoint')],
        **fields,
    }


def smoke_cases():
    pair = [recording(), recording('u2', capture=40)]
    return [
        make_case('s01-three-units', 'S', 'B03 B11 B17', [upload(at='+0s')], audio={'u1': {'seconds': 105}}),
        make_case('s02-repeat-upload', 'S', 'B02 B03', [upload(), step('drain'), upload()]),
        make_case(
            's03-interleaved-owners',
            'S',
            'B09 B17',
            [upload(), upload('u2'), upload('u3')],
            owners={'o1': {}, 'o2': {}},
            uploads=[recording(), recording('u2', 'o2'), recording('u3', capture=40)],
        ),
        make_case(
            's04-out-of-order-compute',
            'S',
            'B17',
            [upload(), upload('u2')],
            uploads=pair,
            faults={'u1@0-35s': 'delay_once'},
        ),
        make_case(
            's05-retryable-provider',
            'S',
            'B12 B15',
            [upload(), step('drain'), advance(121)],
            faults={'u1@0-35s': 'fail_retryable_once'},
        ),
        make_case(
            's06-lost-provider-response',
            'S',
            'B14 B15',
            [upload(), step('drain'), advance(121)],
            faults={'u1@0-35s': 'lose_response_once'},
        ),
        make_case(
            's07-unfunded-no-generation', 'S', 'B08', [upload()], owners={'o1': {'generation': None, 'exhausted': True}}
        ),
        make_case(
            's08-grant-releases-hold',
            'S',
            'B08',
            [upload(), upload('u2'), step('drain'), step('checkpoint'), entitlement('o1', 4)],
            uploads=pair,
            owners={'o1': {'exhausted': True}},
        ),
        make_case(
            's09-unfunded-expiry',
            'S',
            'B08',
            [upload(), step('drain'), advance(46 * 86400)],
            owners={'o1': {'exhausted': True}},
        ),
        make_case(
            's10-owner-deleted-in-flight',
            'S',
            'B23',
            [
                upload(),
                step('pause', who='pump_a', at='before_provider_submit'),
                step('pump', who='pump_a'),
                step('privacy', owner='o1', op='purge'),
                step('resume', who='pump_a'),
            ],
            requires=['crash_hooks'],
        ),
        make_case(
            's11-own-key',
            'S',
            'B07 B08',
            [upload()],
            owners={'o1': {'generation': None, 'exhausted': True, 'own_key': True}},
        ),
        make_case(
            's12-strict-zero-vad', 'S', 'B13', [upload()], timeline='silence-v1', audio={'u1': {'generator': 'silence'}}
        ),
    ]


def write_corpus(root, cases, *, not_drivable=None, public=True, check=False):
    pins = {}
    index = {}
    outputs = {}
    for case in cases:
        name = case['name']
        relative = f'{case["tier"]}/{name}.json'
        data = case_bytes(case)
        outputs[root / relative] = data
        pins[relative] = hashlib.sha256(data).hexdigest()
        index[name] = case['rules']
    fixture_root = BATCH_ROOT / 'fixtures'
    fixtures = {
        f'fixtures/{path.name}': hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(fixture_root.glob('*.json'))
    }
    outputs[root / 'manifest.json'] = json_bytes({'version': 1, 'cases': pins, 'fixtures': fixtures})
    if public:
        outputs[BATCH_ROOT / 'case-map.json'] = json_bytes(
            {
                'version': 1,
                'cases': index,
                'not_drivable': not_drivable or {},
            }
        )
    existing = {path for tier in 'SCFD' for path in (root / tier).glob('*.json')}
    if existing - outputs.keys():
        raise ValueError('corpus contains cases absent from the source scripts')
    for path, data in outputs.items():
        if check:
            if not path.exists() or path.read_bytes() != data:
                raise SystemExit(f'corpus drift: {path.name}')
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    from testing.batch_replay.corpus.contracts import NOT_DRIVABLE, contract_cases

    from testing.batch_replay.corpus.days import day_cases
    from testing.batch_replay.corpus.faults import fault_cases

    write_corpus(
        ROOT,
        [*smoke_cases(), *contract_cases(), *fault_cases(), *day_cases()],
        not_drivable=NOT_DRIVABLE,
        check=args.check,
    )


if __name__ == '__main__':
    main()
