"""Replay cost evidence and normalized rates with explicit denominators."""

from dataclasses import asdict, dataclass
import re

OPERATIONS = ('reads', 'writes', 'deletes')
SIDES = ('python_frozen', 'python_base', 'go')


def require_sha(value, length):
    if not re.fullmatch(f'[a-f0-9]{{{length}}}', value):
        raise ValueError(f'expected a lowercase {length}-character digest')


@dataclass(frozen=True)
class Denominators:
    committed_units: int
    uploads: int
    unique_durable_samples: int

    def __post_init__(self):
        if any(type(value) is not int or value < 0 for value in asdict(self).values()):
            raise ValueError('cost report denominators must be nonnegative integers')

    def rates(self, count):
        return {
            'per_committed_unit': count / self.committed_units if self.committed_units else None,
            'per_upload': count / self.uploads if self.uploads else None,
            'per_unique_durable_audio_hour': (
                count * (3600 * 16000) / self.unique_durable_samples if self.unique_durable_samples else None
            ),
        }


def side_report(side, implementation_sha, denominators, firestore, postgres):
    if side not in SIDES:
        raise ValueError('unknown replay cost side')
    require_sha(implementation_sha, 40)
    by_caller = {
        caller: {
            **counts,
            'rates': {op: denominators.rates(counts[op]) for op in OPERATIONS},
        }
        for caller, counts in firestore.items()
    }
    totals = {op: sum(source[op] for source in firestore.values()) for op in OPERATIONS}
    return {
        'side': side,
        'implementation_sha': implementation_sha,
        'denominators': asdict(denominators),
        'firestore': {
            'totals': totals,
            'rates': {op: denominators.rates(count) for op, count in totals.items()},
            'callers': by_caller,
        },
        'postgres': {**postgres, 'statement_rates': denominators.rates(postgres['statements'])},
    }


def case_report(case, corpus_sha256, policy_sha256, *measurements, normal_path=True):
    require_sha(corpus_sha256, 64)
    require_sha(policy_sha256, 64)
    sides = {measurement['side']: measurement for measurement in measurements}
    if len(measurements) != len(sides) or not {'python_frozen', 'python_base'} <= sides.keys():
        raise ValueError('cost report requires separate frozen and base Python measurements')
    base = sides['python_frozen']['firestore']['totals']
    go = sides.get('go')
    gate = (
        None if go is None or not normal_path else {op: go['firestore']['totals'][op] <= base[op] for op in OPERATIONS}
    )
    return {
        'schema': 'batch-replay-cost/v1',
        'case': case,
        'corpus_sha256': corpus_sha256,
        'policy_sha256': policy_sha256,
        'sides': sides,
        'firestore_gate_against_frozen': gate,
    }
