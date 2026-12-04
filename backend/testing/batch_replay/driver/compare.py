"""A/A stream equality while the Go comparator is being integrated."""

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
