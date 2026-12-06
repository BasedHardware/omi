"""A/A stream equality and Firestore budget checks for paired replay."""

from collections import defaultdict
from copy import deepcopy
from datetime import datetime

from testing.batch_replay.emit.canonical import canonical, seconds


def _key(record):
    key = record['key']
    subject = key['subject']
    return key['owner'], subject['kind'], subject['id'], key['boundary'], key['seq']


def normalized(records):
    """Canonicalize issuance in append order before reordering for the join."""
    tokens = defaultdict(dict)
    result = {}
    latest_leases = {}
    upload_jobs = {}
    for original in sorted(records, key=lambda row: (*_key(row)[:3], _key(row)[4])):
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
                if boundary == 'lease' and record['disposition'] in {'leased', 'claimed'}:
                    if value in namespace:
                        raise ValueError('invalid_token_binding')
                    latest_leases[scope] = value
                elif latest_leases.get(scope) != value and record['disposition'] != 'refused_stale':
                    raise ValueError('invalid_token_binding')
                if boundary == 'lease' and instants:
                    issued = datetime.fromisoformat(instants['issued_at'])
                    expires = datetime.fromisoformat(instants['expires_at'])
                    if seconds((expires - issued).total_seconds()) != record['duration']['lease_s']:
                        raise ValueError('invalid_token_binding')
            if name == 'job' and kind == 'upload' and boundary in {'intake', 'status_view'}:
                upload = owner, subject
                if boundary == 'intake' and record['disposition'] == 'accepted':
                    upload_jobs[upload] = value
                elif upload_jobs.get(upload) != value:
                    raise ValueError('invalid_token_binding')
            if value not in namespace:
                namespace[value] = len(namespace) + 1
            record['issued'][name] = f'{name}#{namespace[value]}'
        result[key] = canonical(record)
    return result


def aa_differences(left, right):
    first, second = normalized(left), normalized(right)
    return sum(first.get(key) != second.get(key) for key in first.keys() | second.keys())


def firestore_budget_overages(python_cost, go_checkpoint):
    """Compare operations on the same input case, excluding harness overhead."""
    if python_cost.get('kind') != 'counting_simulator':
        raise ValueError('missing Python Firestore meter')
    operations = ('reads', 'writes')
    stages = [cost for name, cost in python_cost['stages'].items() if name != 'harness']
    go_cost = go_checkpoint.get('firestore')
    if not isinstance(go_cost, dict):
        raise ValueError('missing Go Firestore meter')
    overages = []
    for operation in operations:
        go_count = go_cost[operation]
        python_counts = [stage[operation] for stage in stages]
        if any(type(count) is not int or count < 0 for count in [go_count, *python_counts]):
            raise ValueError('invalid Firestore count')
        # Both sides use the same prepared inputs, so the denominator cancels.
        if go_count * 100 > sum(python_counts) * 105:
            overages.append(operation)
    return overages
