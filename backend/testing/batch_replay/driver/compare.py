"""A/A stream equality while the Go comparator is being integrated."""

from collections import defaultdict
from copy import deepcopy

from testing.batch_replay.emit.canonical import canonical


def _key(record):
    key = record['key']
    subject = key['subject']
    return key['owner'], subject['kind'], subject['id'], key['boundary'], key['seq']


def normalized(records):
    """Canonicalize issuance in append order before reordering for the join."""
    tokens = defaultdict(dict)
    issued_at = {}
    result = {}
    latest_leases = {}
    for original in records:
        record = deepcopy(original)
        owner, kind, subject, boundary, _ = key = _key(record)
        if key in result:
            raise ValueError('duplicate decision key')
        instants = record.pop('instant')
        record.pop('envelope')
        record.pop('evidence')
        for name, value in record['issued'].items():
            scope = (owner, name) if name == 'job' else (owner, kind, subject, name)
            namespace = tokens[scope]
            if name == 'lease':
                scope = scope[:-1]
                if boundary == 'lease':
                    latest_leases[scope] = value
                    issued_at[scope, value] = instants
                elif latest_leases.get(scope) != value:
                    raise ValueError('invalid_token_binding')
            if name == 'job' and boundary == 'intake' and record['disposition'] == 'cache_hit':
                if value not in namespace:
                    raise ValueError('invalid_token_binding')
            if value not in namespace:
                namespace[value] = len(namespace) + 1
            record['issued'][name] = f'{name}#{namespace[value]}'
        result[key] = canonical(record)
    return result


def aa_differences(left, right):
    first, second = normalized(left), normalized(right)
    return sum(first.get(key) != second.get(key) for key in first.keys() | second.keys())
